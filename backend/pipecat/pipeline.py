"""The voice bot: microphone -> speech to text -> LangGraph -> text to speech.

Run from the project root:
    python -m backend.pipecat.pipeline

It serves the WebRTC connection that the browser frontend talks to (port 7860).

Languages: speech to text detects the language of every sentence. The AI answers
in that language, and text to speech speaks the language of the reply text.

Greeting: a fixed line, synthesized once and played from a cached file when the
caller connects (see greeting.py), so it starts at once and costs nothing per call.
"""

import asyncio
import os
import secrets
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Header, HTTPException
from loguru import logger
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import EndFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frameworks.langchain import LangchainProcessor
from pipecat.runner.run import app as runner_app  # pipecat's web server (port 7860)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.livekit.transport import LiveKitParams
from pipecat.turns.user_start import (
    TranscriptionUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner
from pipecat_gnani import GnaniTTSService

from backend.db.connection import get_session, init_db
from backend.Graph.workflow import VoiceGraph
from backend.nodes.agent_runner import warm_up
from backend.pipecat.call_control import CallLifecycleMonitor
from backend.pipecat.greeting import (
    GREETING_TEXT,
    GreetingPlayer,
    load_greeting_audio,
    warm_filler_cache,
)
from backend.pipecat.idle_nudge import IDLE_SECONDS, IdleNudges
from backend.pipecat.language_tracker import CallLanguage, LanguageTracker
from backend.pipecat.session_cost import SessionCost, TTSUsageCounter
from backend.pipecat.speech_gate import GatedGnaniSTTService, build_deepgram_stt
from backend.pipecat.turn_end import ShortAnswerTurnStop
from backend.services.session_log_service import SessionLogService

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=True)

init_db()  # creates new tables (like voice_sessions) if they don't exist yet


@runner_app.on_event("startup")
async def _startup_warm_up():
    """Pre-load tools, models, and cached greeting before the first caller connects."""
    asyncio.create_task(warm_up())
    gnani_key = os.getenv("GNANI_API_KEY", "")
    if gnani_key:
        asyncio.create_task(
            asyncio.to_thread(load_greeting_audio, GREETING_TEXT, VOICE, AUDIO_OUT_SAMPLE_RATE, gnani_key)
        )
        asyncio.create_task(
            asyncio.to_thread(warm_filler_cache, VOICE, AUDIO_OUT_SAMPLE_RATE, gnani_key)
        )


# ---- Sessions view: read saved sessions (the frontend calls these) ----------
# The sessions hold every call's transcript (patient names, phone numbers). When the bot is on the
# internet, set SESSIONS_API_KEY: then only a request with "Authorization: Bearer <key>" gets them.
# Without it (local runs) they are open.
SESSIONS_API_KEY = os.getenv("SESSIONS_API_KEY", "")


def _check_sessions_key(authorization: str | None):
    if SESSIONS_API_KEY and not secrets.compare_digest(authorization or "", f"Bearer {SESSIONS_API_KEY}"):
        raise HTTPException(status_code=401, detail="A valid sessions key is needed")


@runner_app.get("/api/sessions")
def list_sessions(authorization: str | None = Header(default=None)):
    """The latest sessions, newest first, with their totals."""
    _check_sessions_key(authorization)
    with get_session() as db:
        return SessionLogService(db).list_sessions()


@runner_app.get("/api/sessions/{session_id}")
def session_details(session_id: int, authorization: str | None = Header(default=None)):
    """One session with every response: conversation, tools, latency and cost."""
    _check_sessions_key(authorization)
    with get_session() as db:
        details = SessionLogService(db).get_session(session_id)
    if details is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return details

# The languages callers are likely to speak. Gnani speech-to-text detects which one
# is used in every sentence (2 to 4 codes). The ORDER matters: with Telugu first,
# Gnani wrote English sentences in Telugu letters. English first was the most
# accurate in tests. Add more if you need them, for example "ta-IN" for Tamil.
LIKELY_LANGUAGES = ["en-IN", "hi-IN", "te-IN"]

VOICE = "Avinash"  # every timbre-v3.0 voice speaks all languages
AUDIO_OUT_SAMPLE_RATE = 24000  # the bot's audio; the cached greeting uses the same rate
COST_UPDATE_SECONDS = 2.5  # how often the browser gets the session cost
# Seconds of silence before the voice detector says the caller stopped speaking.
VAD_STOP_SECS = float(os.getenv("VAD_STOP_SECS", "0.35"))
# Lowered from defaults (0.7 confidence / 0.6 min_volume / 0.2 start_secs) so softer
# mobile and laptop mics are detected reliably and speech starts sooner.
VAD_START_SECS = 0.1
VAD_CONFIDENCE = 0.5
VAD_MIN_VOLUME = 0.3
# Backend noise cancellation filter ("rnnoise" requires `pip install "pipecat-ai[rnnoise]"`).
NOISE_CANCELLATION = os.getenv("NOISE_CANCELLATION", "").strip().lower()


def _build_audio_in_filter():
    """Return the configured backend audio input filter, or None if disabled/unavailable."""
    if not NOISE_CANCELLATION:
        return None
    if NOISE_CANCELLATION == "rnnoise":
        try:
            import pyrnnoise  # noqa: F401
            from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter

            logger.info("Enabling RNNoise backend audio input filter")
            return RNNoiseFilter()
        except ImportError:
            logger.warning(
                "NOISE_CANCELLATION=rnnoise requested, but pyrnnoise is not installed "
                '(install with `pip install "pipecat-ai[rnnoise]"`). Continuing without it.'
            )
            return None
    logger.warning("Unknown NOISE_CANCELLATION=%r; continuing without a backend audio filter.", NOISE_CANCELLATION)
    return None


def log_session_cost(summary: dict):
    """One log line with the total of a finished session."""
    llm, tts, stt = summary["llm"], summary["tts"], summary["stt"]
    logger.info(
        "Session cost: Rs {:.4f} in {}s | LLM Rs {:.4f} ({} input / {} output tokens) | "
        "TTS Rs {:.4f} ({} characters) | STT Rs {:.4f} ({}s sent of {}s heard)",
        summary["total_rupees"], summary["seconds"],
        llm["rupees"], llm["input_tokens"], llm["output_tokens"],
        tts["rupees"], tts["characters"],
        stt["rupees"], stt["seconds_sent"], stt["seconds_heard"],
    )


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    """Build the voice pipeline and run it until the caller leaves."""
    gnani_key = os.environ["GNANI_API_KEY"]
    deepgram_key = os.getenv("DEEPGRAM_API_KEY", "").strip()
    stt_provider = os.getenv("STT_PROVIDER", "deepgram" if deepgram_key else "gnani").strip().lower()

    if stt_provider == "deepgram" and deepgram_key:
        logger.info("Using Deepgram STT ({})", os.getenv("DEEPGRAM_MODEL", "nova-3"))
        stt = build_deepgram_stt(
            api_key=deepgram_key,
            model=os.getenv("DEEPGRAM_MODEL", "nova-3"),
            language=os.getenv("DEEPGRAM_LANGUAGE", "multi"),
            endpointing_ms=int(os.getenv("DEEPGRAM_ENDPOINTING_MS", "250")),
        )
    else:
        # Only sends audio while the caller speaks (speech-to-text is billed per second).
        stt = GatedGnaniSTTService(
            api_key=gnani_key,
            settings=GatedGnaniSTTService.Settings(
                model="prisma-v3.0",
                language="indic-auto",  # detect the language of each sentence
                language_candidates=LIKELY_LANGUAGES,
                # English words stay in English letters. Without it, short English like
                # "Yes, please" came back in Hindi letters and the bot answered in Hindi.
                format="codemix",
            ),
        )
    tts = GnaniTTSService(
        api_key=gnani_key,
        settings=GnaniTTSService.Settings(
            model="timbre-v3.0",
            voice=VOICE,
            language="auto",  # speak the language the reply text is written in
        ),
    )

    # Counts what this session costs (shown in the browser, logged at the end).
    session = SessionCost(stt=stt)
    tts_counter = TTSUsageCounter(session)

    # Plays the cached greeting. It sits after text to speech, so the greeting
    # is not synthesized again on every call.
    greeting = GreetingPlayer(voice=VOICE, sample_rate=AUDIO_OUT_SAMPLE_RATE, api_key=gnani_key)

    # Remembers the language of the caller's latest sentence. The graph reads it,
    # so the AI model answers in the same language.
    call_language = CallLanguage()
    language_tracker = LanguageTracker(call_language)

    # Sends the caller's sentence to the graph as {"input": text} and passes the
    # reply on to text to speech.
    graph = VoiceGraph(get_language=lambda: call_language.code, session=session)
    graph_processor = LangchainProcessor(chain=graph, transcript_key="input")
    # Filler lines ("Let me see what's free.") play from the local PCM cache at 0 ms / ₹0 when
    # cached, otherwise they are spoken at once as their own utterance.
    async def speak_filler(text: str):
        if await greeting.play_cached(text):
            return
        await graph_processor.push_frame(TTSSpeakFrame(text))

    graph.speak = speak_filler

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        # stop_secs: silence before the caller counts as finished. Lower answers
        # sooner; too low cuts a caller off when they pause mid-sentence.
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(
                params=VADParams(
                    confidence=VAD_CONFIDENCE,
                    start_secs=VAD_START_SECS,
                    stop_secs=VAD_STOP_SECS,
                    min_volume=VAD_MIN_VOLUME,
                )
            ),
            # Explicit barge-in (VAD + transcript start) and Smart Turn v3 endpointing
            # with fast completion for short answers (see turn_end.py).
            user_turn_strategies=UserTurnStrategies(
                start=[VADUserTurnStartStrategy(), TranscriptionUserTurnStartStrategy()],
                stop=[ShortAnswerTurnStop(turn_analyzer=LocalSmartTurnAnalyzerV3())],
            ),
            # Silence after the bot stopped speaking: see on_user_turn_idle below.
            user_idle_timeout=IDLE_SECONDS,
        ),
    )

    # Tracks bot speaking state (prevents idle nudges while speaking) and hangs up after "bye".
    call_monitor = CallLifecycleMonitor()
    graph.on_farewell = call_monitor.request_hangup_after_reply

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            language_tracker,
            user_aggregator,
            graph_processor,
            tts,
            tts_counter,
            greeting,
            transport.output(),
            call_monitor,
            assistant_aggregator,
        ]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_out_sample_rate=AUDIO_OUT_SAMPLE_RATE,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    caller = {"id": f"web-client-{uuid.uuid4().hex[:10]}"}  # unique per call; updated on connect
    cost_updates = []  # the task that sends the cost to the browser

    async def send_costs():
        """Send the session cost to the browser every second until the call ends."""
        while True:
            await worker.rtvi.send_server_message(session.summary())
            await asyncio.sleep(COST_UPDATE_SECONDS)

    # "Are you still there?" when the caller says nothing for IDLE_SECONDS.
    nudges = IdleNudges()

    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        nudges.reset()

    async def hang_up_after_goodbye():
        logger.info("Caller said goodbye — ending call after farewell reply")
        await asyncio.sleep(0.4)  # let the tail of the goodbye audio finish playing
        await worker.queue_frames([EndFrame()])

    call_monitor._on_hangup = hang_up_after_goodbye

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        if graph.busy or call_monitor.bot_speaking:
            return  # the bot is still thinking or speaking; the caller is not silent
        line = nudges.next_line(call_language.code)
        if line:
            # Once the line is spoken, the bot stops speaking again and the silence timer restarts.
            await worker.queue_frames([TTSSpeakFrame(line)])

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        # The browser is ready to show messages, so the greeting reaches the chat.
        logger.info("Client ready - playing the greeting")
        if not await greeting.play():
            # No cached audio and Gnani could not make it: speak the text normally.
            await worker.queue_frames([TTSSpeakFrame(greeting.text)])
        # Tell the graph the greeting was said, so the model doesn't greet again.
        await graph.remember_greeting(caller["id"], greeting.text)
        cost_updates.append(asyncio.create_task(send_costs()))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        # Append a unique suffix per call so closing and reopening the app never reuses a
        # previous call's LangGraph thread_id (name, phone number, conversation history).
        raw_id = getattr(client, "id", None) or getattr(client, "participant_id", None) or "web-client"
        caller["id"] = f"{raw_id}-{uuid.uuid4().hex[:10]}"
        await session.start(caller["id"])  # the session starts when Start is clicked
        graph_processor.set_participant_id(caller["id"])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        for task in cost_updates:
            task.cancel()
        log_session_cost(session.summary())
        await session.end()
        await graph.save_record(caller["id"])  # the record of the call goes to the database once
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Entry point called by the Pipecat runner for every browser connection."""
    audio_in_filter = _build_audio_in_filter()
    transport_params = {
        # The voice detector runs once in the user aggregator (see run_bot); adding a
        # second SileroVADAnalyzer here wastes CPU and memory on small containers.
        "livekit": lambda: LiveKitParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_filter=audio_in_filter,
        ),
        # "webrtc" is the browser connection (SmallWebRTC).
        # The voice detector is in the user aggregator (see run_bot); TransportParams
        # has no vad_analyzer setting in this pipecat version.
        "webrtc": lambda: TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_filter=audio_in_filter,
        ),
    }
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
