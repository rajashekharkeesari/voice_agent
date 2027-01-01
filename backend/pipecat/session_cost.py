"""What one call (session) costs and what happened in it: Start to Stop.

Counted per session, and per response (turn):
  - LLM tokens, input and output, per model (Groq and the Gemini fallback)
  - text-to-speech characters (what Gnani is paid for)
  - speech-to-text audio seconds (what is sent to Gnani, and all audio heard)
  - time: session length, and per response the latency and the tool times

The voice bot sends the session totals to the browser every second, saves
every response in the database (Sessions view in the UI), and logs the total
when the caller hangs up.

Prices are list prices and can be changed below. On the Gemini free tier and
inside Gnani's free credits you are not charged, but the numbers show what the
same usage would cost on a paid plan.
"""

import asyncio
import json
import time
from contextvars import ContextVar

from langchain_core.callbacks import AsyncCallbackHandler
from loguru import logger
from pipecat.frames.frames import MetricsFrame, TTSAudioRawFrame
from pipecat.metrics.metrics import TTSUsageMetricsData
from pipecat.processors.frame_processor import FrameProcessor

from backend.db.connection import get_session
from backend.services.notifications import fire_post_call_webhook
from backend.services.session_log_service import SessionLogService

USD_TO_INR = 88.0  # change this to today's rate

# US dollars per 1 million tokens: (input, output).
LLM_PRICES_USD = {
    "gemini-3.5-flash-lite": (0.30, 2.50),  # Google list price, paid tier
    # Groq list prices (console.groq.com/docs/models); add the model you use if it is not here.
    "openai/gpt-oss-120b": (0.33, 0.71),
    "openai/gpt-oss-20b": (0.17, 0.36),
    "qwen/qwen3.8-27b": (0.80, 4.00),
}
DEFAULT_LLM_PRICE_USD = (0.30, 2.50)  # for a model not in the table
# Input tokens the model reads from its cache (a prompt start it saw recently)
# cost a tenth: Gemini 3.5 Flash-Lite $0.03 instead of $0.30 per 1M.
CACHED_INPUT_PRICE_FRACTION = 0.10

TTS_RUPEES_PER_CHARACTER = 18 / 10_000  # Gnani: Rs 18 per 10,000 characters
STT_RUPEES_PER_SECOND = 20 / 3600  # Gnani: Rs 20 per hour of audio

# How long a finished answer waits for its first audio before it is saved anyway.
AUDIO_WAIT_SECONDS = 5

# pipecat's text when a turn had no transcript ("could you repeat that?").
NOT_UNDERSTOOD_PREFIX = "The user may have said something"


def llm_rupees(model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
    """Cost of LLM tokens. cached_tokens are part of input_tokens and cost less."""
    input_price, output_price = LLM_PRICES_USD.get(model, DEFAULT_LLM_PRICE_USD)
    full_price_input = input_tokens - cached_tokens
    dollars = (
        full_price_input * input_price
        + cached_tokens * input_price * CACHED_INPUT_PRICE_FRACTION
        + output_tokens * output_price
    ) / 1_000_000
    return dollars * USD_TO_INR


def _models_with_cost(usage_by_model: dict) -> list[dict]:
    return [
        {
            "model": model,
            **usage,
            "rupees": round(llm_rupees(model, usage["input_tokens"], usage["output_tokens"], usage["cached_tokens"]), 4),
        }
        for model, usage in usage_by_model.items()
    ]


def _add_usage(usage_by_model: dict, model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0):
    usage = usage_by_model.setdefault(
        model, {"requests": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0}
    )
    usage["requests"] += 1
    usage["input_tokens"] += input_tokens
    usage["cached_tokens"] += cached_tokens
    usage["output_tokens"] += output_tokens


def _ms_between(start, end):
    """Milliseconds from start to end (perf_counter values), or None if one is missing."""
    if start is None or end is None or end < start:
        return None
    return round((end - start) * 1000)


# A caller's "stopped speaking" or transcript older than this is from an earlier
# sentence, not from the one this response answers.
MAX_STEP_SECONDS = 30
# Same for "started speaking"; a sentence itself can take a while to say.
MAX_SENTENCE_SECONDS = 60


class TurnRecord:
    """One response of the bot, with the time of every step:

        caller starts speaking -> ... -> caller stops speaking -> [STT] -> transcript
        -> [turn detection] -> agent starts -> [LLM + tools] -> first text
        -> [TTS] -> first audio

    end-to-end = caller stops speaking -> first audio.
    speech start to audio = caller starts speaking -> first audio (includes
    the time the caller spends speaking).
    LLM TTFT = first model request of the answer -> its first streamed token.
    """

    def __init__(
        self,
        number: int,
        user_text: str,
        language: str,
        stt_seconds: float,
        kind: str = "answer",
        speech_end_at=None,
        transcript_at=None,
        stt_characters: int = 0,
        speech_start_at=None,
    ):
        self.number = number
        self.kind = kind
        self.user_text = user_text
        self.language = language
        self.stt_seconds = stt_seconds  # audio sent to speech-to-text for this sentence
        self.stt_characters = stt_characters  # length of the transcript
        self.started = time.perf_counter()  # the agent got the sentence
        self.speech_start_at = self._recent(speech_start_at, MAX_SENTENCE_SECONDS)  # the caller started speaking
        self.speech_end_at = self._recent(speech_end_at)  # the caller stopped speaking
        self.transcript_at = self._recent(transcript_at)  # the transcript arrived
        self.first_text_at = None  # the first words went to text to speech
        self.first_audio_at = None  # text to speech sent the first audio
        self.audio_arrived = asyncio.Event()
        self.total_ms = 0
        self.llm_ms = 0
        self.prev_turn_wait_ms = None  # time spent waiting behind an interrupted previous turn
        self.classifier_ms = None
        self.classifier_tokens = None
        self.fallback_reason = ""
        self.llm_ttft_ms = None  # time to first token of the first model request
        self.llm = {}  # model -> {"requests", "input_tokens", "output_tokens"}
        self.tools = []  # [{"name", "ms", "ok", "arguments"}]
        self.filler = ""
        self.reply = ""

    def _recent(self, moment, max_seconds=MAX_STEP_SECONDS):
        """Keep a timestamp only if it belongs to this sentence."""
        if moment is None or self.started - moment > max_seconds:
            return None
        return moment

    def mark_first_response(self):
        if self.first_text_at is None:  # only the first time
            self.first_text_at = time.perf_counter()

    def mark_first_audio(self):
        if self.first_audio_at is None:
            self.first_audio_at = time.perf_counter()
            self.audio_arrived.set()

    def finish(self, reply: str, filler: str = ""):
        self.reply = reply
        self.filler = filler
        self.total_ms = _ms_between(self.started, time.perf_counter())

    def latency(self) -> dict:
        """Milliseconds for each step (None when a step was not measured)."""
        tools_ms = sum(tool["ms"] for tool in self.tools)
        if self.kind == "greeting":
            not_measured = (
                "end_to_end_ms", "speech_start_to_audio_ms", "stt_ms", "turn_wait_ms",
                "prev_turn_wait_ms", "classifier_ms", "classifier_tokens", "llm_ttft_ms", "tts_ms",
            )
            return {name: None for name in not_measured} | {
                "fallback_reason": None,
                "first_response_ms": 0, "total_ms": 0, "llm_ms": 0, "tools_ms": 0,
            }
        return {
            "end_to_end_ms": _ms_between(self.speech_end_at, self.first_audio_at),
            "speech_start_to_audio_ms": _ms_between(self.speech_start_at, self.first_audio_at),
            "llm_ttft_ms": self.llm_ttft_ms,
            "stt_ms": _ms_between(self.speech_end_at, self.transcript_at),
            "turn_wait_ms": _ms_between(self.transcript_at, self.started),
            "prev_turn_wait_ms": self.prev_turn_wait_ms,
            "classifier_ms": self.classifier_ms,
            "classifier_tokens": self.classifier_tokens,
            "fallback_reason": self.fallback_reason or None,
            "first_response_ms": _ms_between(self.started, self.first_text_at) or 0,
            "total_ms": self.total_ms,
            "llm_ms": self.llm_ms,
            "tools_ms": tools_ms,
            "tts_ms": _ms_between(self.first_text_at, self.first_audio_at),
        }

    def to_dict(self) -> dict:
        models = _models_with_cost(self.llm)
        llm_cost = sum(m["rupees"] for m in models)
        is_greeting = self.kind == "greeting"  # played from the cached file: free
        tts_characters = 0 if is_greeting else len(self.filler) + len(self.reply)
        tts_cost = tts_characters * TTS_RUPEES_PER_CHARACTER
        stt_cost = self.stt_seconds * STT_RUPEES_PER_SECOND
        user_text = self.user_text
        if user_text.startswith(NOT_UNDERSTOOD_PREFIX):
            user_text = "(speech not recognized)"
        return {
            "number": self.number,
            "kind": self.kind,
            "user_text": user_text,
            "language": self.language,
            "filler": self.filler,
            "reply": self.reply,
            **self.latency(),
            "llm_requests": sum(m["requests"] for m in models),
            "llm_input_tokens": sum(m["input_tokens"] for m in models),
            "llm_cached_tokens": sum(m["cached_tokens"] for m in models),
            "llm_output_tokens": sum(m["output_tokens"] for m in models),
            "llm_rupees": round(llm_cost, 4),
            "tts_characters": tts_characters,
            "tts_rupees": round(tts_cost, 4),
            "stt_seconds": round(self.stt_seconds, 1),
            "stt_characters": self.stt_characters,
            "stt_rupees": round(stt_cost, 4),
            "total_rupees": round(llm_cost + tts_cost + stt_cost, 4),
            "tools": self.tools,
            "models": models,
        }

class SessionCost:
    """Counts the usage of one session and saves its responses."""

    def __init__(self, stt=None):
        self.started_at = time.monotonic()
        self.llm = {}  # model -> {"requests", "input_tokens", "output_tokens"}
        self.tts_characters = 0
        self._stt = stt  # GatedGnaniSTTService: it counts the audio seconds itself
        self._stt_seconds_counted = 0.0
        self.session_id = None  # the database row, set by start()
        self.turn_count = 0
        self._recording = False  # True once start() was called
        self._row_created = asyncio.Event()
        self._stt_characters_counted = 0
        self._waiting_for_audio = None  # the response whose first audio is due
        self._saving = set()  # background save tasks (kept so they aren't garbage collected)

    # ---- totals -----------------------------------------------------------
    def add_llm(self, model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0):
        _add_usage(self.llm, model, input_tokens, output_tokens, cached_tokens)

    def add_tts(self, characters: int):
        self.tts_characters += characters

    def summary(self) -> dict:
        """Everything the live cost panel shows, with costs in rupees."""
        models = _models_with_cost(self.llm)
        stt_sent = getattr(self._stt, "seconds_sent", 0.0)
        stt_heard = getattr(self._stt, "seconds_heard", 0.0)

        llm_cost = sum(m["rupees"] for m in models)
        tts_cost = self.tts_characters * TTS_RUPEES_PER_CHARACTER
        stt_cost = stt_sent * STT_RUPEES_PER_SECOND
        return {
            "type": "session-cost",
            "session_id": self.session_id,
            "seconds": round(time.monotonic() - self.started_at, 1),
            "llm": {
                "models": models,
                "input_tokens": sum(m["input_tokens"] for m in models),
                "cached_tokens": sum(m["cached_tokens"] for m in models),
                "output_tokens": sum(m["output_tokens"] for m in models),
                "rupees": round(llm_cost, 4),
            },
            "tts": {"characters": self.tts_characters, "rupees": round(tts_cost, 4)},
            "stt": {
                "seconds_sent": round(stt_sent, 1),
                "seconds_heard": round(stt_heard, 1),
                "rupees": round(stt_cost, 4),
            },
            "total_rupees": round(llm_cost + tts_cost + stt_cost, 4),
        }

    # ---- responses ----------------------------------------------------------
    def new_turn(self, user_text: str, language: str, kind: str = "answer") -> TurnRecord:
        """Start recording a response. The speech-to-text audio and transcript
        since the last response belong to this one."""
        stt_now = getattr(self._stt, "seconds_sent", 0.0)
        stt_seconds = stt_now - self._stt_seconds_counted
        self._stt_seconds_counted = stt_now

        characters_now = getattr(self._stt, "transcript_characters", 0)
        stt_characters = characters_now - self._stt_characters_counted
        self._stt_characters_counted = characters_now

        is_greeting = kind == "greeting"
        speech_start_at = None
        if not is_greeting and self._stt is not None:
            # Taken, so the caller's next sentence gets its own start time.
            speech_start_at = getattr(self._stt, "sentence_start", None)
            self._stt.sentence_start = None
        turn = TurnRecord(
            self.turn_count,
            user_text,
            language,
            stt_seconds,
            kind,
            speech_end_at=None if is_greeting else getattr(self._stt, "last_speech_end", None),
            transcript_at=None if is_greeting else getattr(self._stt, "last_transcript_at", None),
            stt_characters=stt_characters,
            speech_start_at=speech_start_at,
        )
        self.turn_count += 1
        return turn

    def first_text_sent(self, turn: TurnRecord):
        """The response sent its first words to text to speech; its first audio is next."""
        turn.mark_first_response()
        self._waiting_for_audio = turn

    def first_audio_out(self):
        """Text to speech sent audio (called by TTSUsageCounter)."""
        turn, self._waiting_for_audio = self._waiting_for_audio, None
        if turn is not None:
            turn.mark_first_audio()

    def finish_turn(self, turn: TurnRecord):
        """Save the response in the background, once its first audio has arrived."""
        task = asyncio.create_task(self.save_turn(turn))
        self._saving.add(task)
        task.add_done_callback(self._saving.discard)

    async def start(self, caller_id: str, owner_id: int | None = None, agent_id: int | None = None):
        """Create the session row, so its responses can be saved."""
        self.started_at = time.monotonic()
        self._recording = True
        try:
            self.session_id = await asyncio.to_thread(_db_start_session, caller_id, owner_id, agent_id)
        except Exception as error:  # noqa: BLE001 - the call works without the log
            logger.warning("Could not create the session row ({}).", error)
        finally:
            self._row_created.set()

    async def save_turn(self, turn: TurnRecord):
        """Save one finished response and the new session totals. Never raises."""
        if not self._recording:
            return
        await self._row_created.wait()  # the greeting can finish before start() does
        if self.session_id is None:
            return
        if turn.first_text_at is not None:
            # The answer text is ready before its audio; wait so the TTS and
            # end-to-end times can be measured (an interrupted answer may never play).
            try:
                await asyncio.wait_for(turn.audio_arrived.wait(), timeout=AUDIO_WAIT_SECONDS)
            except asyncio.TimeoutError:
                pass
        try:
            await asyncio.to_thread(_db_save_turn, self.session_id, turn.to_dict(), self.summary(), self.turn_count)
        except Exception as error:  # noqa: BLE001 - logging must never break the call
            logger.warning("Could not save response {} ({}).", turn.number, error)

    async def wait_for_saves(self):
        """Wait until every response that is being saved is in the database."""
        if self._saving:
            await asyncio.gather(*list(self._saving), return_exceptions=True)

    async def end(self):
        """Save the final totals when the caller hangs up."""
        self._waiting_for_audio = None
        await self.wait_for_saves()  # the last answer may still be waiting for its audio
        if self.session_id is None:
            return
        try:
            await asyncio.to_thread(_db_end_session, self.session_id, self.summary(), self.turn_count)
        except Exception as error:  # noqa: BLE001
            logger.warning("Could not save the session totals ({}).", error)


# ---- database helpers (run in a thread) ---------------------------------------
def _db_start_session(caller_id: str, owner_id: int | None = None, agent_id: int | None = None) -> int:
    with get_session() as db:
        return SessionLogService(db).start_session(caller_id, owner_id=owner_id, agent_id=agent_id)


def _db_save_turn(session_id: int, turn: dict, summary: dict, turn_count: int):
    with get_session() as db:
        service = SessionLogService(db)
        service.add_turn(session_id, turn)
        service.update_totals(session_id, summary, turn_count)


def _db_end_session(session_id: int, summary: dict, turn_count: int):
    with get_session() as db:
        service = SessionLogService(db)
        service.update_totals(session_id, summary, turn_count, ended=True)
        details = service.get_session(session_id)
    if details is not None:
        fire_post_call_webhook(
            {
                "event": "call_ended",
                "session_id": details["id"],
                "caller_id": details["caller_id"],
                "started_at": details["started_at"],
                "ended_at": details["ended_at"],
                "seconds": details["seconds"],
                "turn_count": details["turn_count"],
                "outcome": details["outcome"],
                "summary": details["summary"],
                "sentiment": details["sentiment"],
                "total_rupees": details["total_rupees"],
            }
        )


# ---- counters -------------------------------------------------------------------
# The session and the response that are running, so the agent can count into them.
current_session: ContextVar[SessionCost | None] = ContextVar("current_session", default=None)
current_turn: ContextVar[TurnRecord | None] = ContextVar("current_turn", default=None)


class LLMUsageCounter(AsyncCallbackHandler):
    """A LangChain callback: adds the tokens and the time of every model request,
    and the time to first token (TTFT) of the answer's first request.

    TTFT needs a streaming model: on_llm_new_token only fires while streaming.
    """

    def __init__(self, session: SessionCost | None, turn: TurnRecord | None):
        self._session = session
        self._turn = turn
        self._started = {}  # run_id -> start time
        self._got_first_token = set()  # run_ids whose first token arrived

    async def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self._started[run_id] = time.perf_counter()

    async def on_llm_new_token(self, token, *, run_id=None, **kwargs):
        started = self._started.get(run_id)
        if started is None or run_id in self._got_first_token:
            return
        self._got_first_token.add(run_id)
        if self._turn is not None and self._turn.llm_ttft_ms is None:  # first request only
            self._turn.llm_ttft_ms = round((time.perf_counter() - started) * 1000)

    async def on_llm_end(self, response, *, run_id=None, **kwargs):
        self._got_first_token.discard(run_id)
        started = self._started.pop(run_id, None)
        if started is not None and self._turn is not None:
            self._turn.llm_ms += round((time.perf_counter() - started) * 1000)

        for generations in response.generations:
            for generation in generations:
                message = getattr(generation, "message", None)
                usage = getattr(message, "usage_metadata", None)
                if not usage:
                    continue
                metadata = getattr(message, "response_metadata", {}) or {}
                model = metadata.get("model_name") or metadata.get("model") or "unknown"
                model = model.split("/")[-1]  # Gemini may say "models/gemini-..."
                tokens_in, tokens_out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
                cached = (usage.get("input_token_details") or {}).get("cache_read", 0) or 0
                if self._session is not None:
                    self._session.add_llm(model, tokens_in, tokens_out, cached)
                if self._turn is not None:
                    _add_usage(self._turn.llm, model, tokens_in, tokens_out, cached)


def llm_callbacks() -> list:
    """Callbacks to pass to the model for this turn ([] outside a session)."""
    session, turn = current_session.get(), current_turn.get()
    if session is None and turn is None:
        return []
    return [LLMUsageCounter(session, turn)]


def record_tool(name: str, ms: int, ok: bool, arguments: dict):
    """Add a tool call to the running response (if one is being recorded)."""
    turn = current_turn.get()
    if turn is not None:
        short_arguments = json.dumps(arguments, ensure_ascii=False)[:200]
        turn.tools.append({"name": name, "ms": ms, "ok": ok, "arguments": short_arguments})


class TTSUsageCounter(FrameProcessor):
    """Put it right after text to speech (before the greeting player): counts the
    characters Gnani synthesizes, and tells the session when the first audio of
    an answer comes out."""

    def __init__(self, session: SessionCost):
        super().__init__()
        self._session = session

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, MetricsFrame):
            for data in frame.data:
                if isinstance(data, TTSUsageMetricsData):
                    self._session.add_tts(data.value)
        elif isinstance(frame, TTSAudioRawFrame):
            self._session.first_audio_out()  # for the TTS and end-to-end latency
        await self.push_frame(frame, direction)
