"""Sends microphone audio to speech-to-text only while the caller is speaking.

Gnani bills speech-to-text per hour of audio, and it also counts silence as
idle time (a silent session is closed after 60 seconds anyway). So we follow
the pipeline's voice detector and only send:

  - PRE_ROLL_SECS of audio from just before the caller starts speaking. The
    detector notices speech about 0.2 s late, so this keeps the first word, then
  - everything while the caller speaks, then
  - TAIL_SECS of silence after they stop. Gnani needs this silence to know the
    sentence has ended (tested: 0.3 s is too short, 1 s works best).

The rest of the pipeline still gets ALL audio, so turn detection and
interruptions work exactly as before.
"""

import os
import time
from collections import deque

from loguru import logger
from pipecat.frames.frames import (
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat_gnani import GnaniSTTService

PRE_ROLL_SECS = float(os.getenv("STT_PRE_ROLL_SECS", "0.25"))  # VAD_START_SECS is now 0.08 s
# Configurable silence tail after speech stops (env-tunable for Gnani finalization vs. latency).
TAIL_SECS = float(os.getenv("STT_TAIL_SECS", "0.70"))
NO_VOICE_DETECTOR_SECONDS = 30.0  # see GatedGnaniSTTService
# A pause shorter than this is inside one sentence ("My number is ... 9392..."),
# so speaking again does not start a new sentence for the latency.
SAME_SENTENCE_PAUSE_SECS = 3.0

# Seconds from the end of speech to Gnani's transcript, worst case. Call #54 averaged 0.7 s.
GNANI_TTFS_P99 = float(os.getenv("GNANI_TTFS_P99", "1.6"))


class SpeechGate:
    """Decides which audio chunks are sent. It knows nothing about pipecat.

    Call feed() for every chunk with its length and whether it contains voice.
    It returns the chunks to send now (possibly several, when speech starts).
    """

    def __init__(self, pre_roll_secs: float = PRE_ROLL_SECS, tail_secs: float = TAIL_SECS):
        self.pre_roll_secs = pre_roll_secs
        self.tail_secs = tail_secs
        self.is_open = False
        self._tail_left = 0.0
        self._pre_roll = deque()  # (chunk, seconds) from the last pre_roll_secs
        self._pre_roll_secs_stored = 0.0

    def feed(self, chunk, seconds: float, has_voice: bool) -> list:
        if has_voice:
            self._tail_left = self.tail_secs
            if not self.is_open:
                self.is_open = True
                return self._take_pre_roll() + [chunk]
            return [chunk]

        if self.is_open:
            self._tail_left -= seconds
            if self._tail_left <= 0:
                self.is_open = False  # this was the last chunk of the tail
            return [chunk]

        self._remember(chunk, seconds)
        return []

    def _remember(self, chunk, seconds: float):
        """Keep only the most recent pre_roll_secs of audio."""
        self._pre_roll.append((chunk, seconds))
        self._pre_roll_secs_stored += seconds
        while self._pre_roll and self._pre_roll_secs_stored - self._pre_roll[0][1] >= self.pre_roll_secs:
            _, old_seconds = self._pre_roll.popleft()
            self._pre_roll_secs_stored -= old_seconds

    def _take_pre_roll(self) -> list:
        chunks = [chunk for chunk, _ in self._pre_roll]
        self._pre_roll.clear()
        self._pre_roll_secs_stored = 0.0
        return chunks


def audio_seconds(frame) -> float:
    """Length of a 16-bit PCM audio frame in seconds."""
    return len(frame.audio) / (2 * frame.num_channels * frame.sample_rate)


class GatedGnaniSTTService(GnaniSTTService):
    """Gnani speech-to-text, tuned for this bot.

    1. Only sends audio while the caller speaks. It uses the pipeline's own
       voice detector: the user aggregator sends VADUserStartedSpeakingFrame /
       VADUserStoppedSpeakingFrame upstream, and they pass through this
       service. So audio is sent exactly when the rest of the pipeline thinks
       the caller is speaking. There is no second detector that could disagree.
    2. Marks transcripts as final. Gnani only sends final transcripts, but the
       plugin does not say so, so pipecat always waited a fixed time after the
       caller stopped. Now the turn continues as soon as the transcript arrives.
    3. Tells pipecat how long Gnani can take (GNANI_TTFS_P99), so a slow
       transcript is not dropped as "the user said nothing".
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("ttfs_p99_latency", GNANI_TTFS_P99)
        super().__init__(**kwargs)
        self._gate = SpeechGate()
        self._caller_speaking = False
        # Gated from the start: the greeting and the silence before the caller's
        # first word are not sent. Only if no voice event arrives for
        # NO_VOICE_DETECTOR_SECONDS (the pipeline has no voice detector) is
        # everything sent, so speech-to-text still works.
        self._voice_events_seen = False
        self._send_everything = False
        self.seconds_heard = 0.0  # all microphone audio
        self.seconds_sent = 0.0  # audio sent to Gnani (what we pay for)
        # For the latency of each response (time.perf_counter() values):
        self.last_speech_end = None  # when the caller last stopped speaking
        self.last_transcript_at = None  # when the last transcript arrived
        # When the caller started the sentence that will be answered next.
        # SessionCost takes it (and sets it back to None) when the answer starts.
        self.sentence_start = None
        self.transcript_characters = 0  # length of all transcripts so far

    def _remember_sentence_start(self, frame):
        now = time.perf_counter()
        long_pause = self.last_speech_end is not None and now - self.last_speech_end > SAME_SENTENCE_PAUSE_SECS
        # A long pause means a new sentence (the earlier sound may have been a cough).
        if self.sentence_start is None or long_pause:
            # The detector notices speech start_secs late, so go back by that much.
            self.sentence_start = now - (getattr(frame, "start_secs", 0) or 0)

    async def process_frame(self, frame, direction):
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._caller_speaking = True
            self._voice_events_seen = True
            self._remember_sentence_start(frame)
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._caller_speaking = False
            self._voice_events_seen = True
            # The detector notices the end stop_secs late, so go back by that much.
            self.last_speech_end = time.perf_counter() - (getattr(frame, "stop_secs", 0) or 0)
        await super().process_frame(frame, direction)

    async def push_frame(self, frame, direction=FrameDirection.DOWNSTREAM):
        if isinstance(frame, TranscriptionFrame):
            frame.finalized = True  # Gnani sends one final transcript per sentence
            self.last_transcript_at = time.perf_counter()
            self.transcript_characters += len(frame.text or "")
        await super().push_frame(frame, direction)

    async def process_audio_frame(self, frame, direction):
        seconds = audio_seconds(frame)
        self.seconds_heard += seconds

        if not self._voice_events_seen and self.seconds_heard > NO_VOICE_DETECTOR_SECONDS:
            if not self._send_everything:
                logger.warning("No voice events from the pipeline; sending all audio to speech-to-text.")
            self._send_everything = True
        if self._send_everything:
            self.seconds_sent += seconds
            await super().process_audio_frame(frame, direction)
            return

        was_open = self._gate.is_open
        for chunk in self._gate.feed(frame, seconds, has_voice=self._caller_speaking):
            self.seconds_sent += audio_seconds(chunk)
            await super().process_audio_frame(chunk, direction)

        if was_open and not self._gate.is_open:
            logger.info(
                "speech-to-text: sent {:.1f}s of {:.1f}s audio so far ({:.0f}% saved)",
                self.seconds_sent,
                self.seconds_heard,
                100 * (1 - self.seconds_sent / self.seconds_heard),
            )


def build_agent_keyterms(
    owner_id: int | None = None,
    business_name: str = "",
    business_type: str = "hospital",
) -> list[str]:
    """Build tenant-scoped Deepgram nova-3 keyterm hints from this agent's own data."""
    terms: list[str] = []
    if business_name:
        terms.append(business_name.strip())
    btype = (business_type or "hospital").strip().lower()
    if btype in ("", "hospital", "clinic"):
        from backend.agents.directory import doctor_names

        hospital = business_name or os.getenv("HOSPITAL_NAME", "").strip()
        if hospital and hospital not in terms:
            terms.append(hospital)
        terms.extend(["Cardiology", "Dermatology", "ENT", "General Medicine", "Orthopedics", "Pediatrics", "appointment"])
        for name in doctor_names(owner_id=owner_id)[:20]:
            clean = name.replace("Dr. ", "").replace("Dr.", "").strip()
            if clean:
                terms.append(clean)
        return terms

    try:
        from backend.db.connection import get_session
        from backend.models.business import Category, Resource
        from backend.services.template_service import get_template

        tpl = get_template(btype)
        terms.extend(tpl.get("starter_categories") or [])
        if owner_id is not None:
            with get_session() as db:
                cats = db.query(Category).filter(Category.owner_id == owner_id).limit(10).all()
                res = db.query(Resource).filter(Resource.owner_id == owner_id).limit(20).all()
                terms.extend(c.name for c in cats if c.name)
                terms.extend(r.name for r in res if r.name)
    except Exception:  # noqa: BLE001
        pass
    seen: set[str] = set()
    return [t for t in terms if t and not (t.lower() in seen or seen.add(t.lower()))][:30]


def build_deepgram_stt(
    api_key: str,
    model: str = "nova-3",
    language: str = "multi",
    endpointing_ms: int = 250,
    *,
    owner_id: int | None = None,
    business_name: str = "",
    business_type: str = "hospital",
):
    """Deepgram streaming STT with the same latency/usage attributes as GatedGnaniSTTService."""
    from pipecat.services.deepgram.stt import DeepgramSTTService

    class TrackedDeepgramSTTService(DeepgramSTTService):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self._gate = SpeechGate(pre_roll_secs=PRE_ROLL_SECS, tail_secs=0.35)
            self._caller_speaking = False
            self._voice_events_seen = False
            self._send_everything = False
            self.seconds_heard = 0.0
            self.seconds_sent = 0.0
            self.last_speech_end = None
            self.last_transcript_at = None
            self.sentence_start = None
            self.transcript_characters = 0

        async def process_frame(self, frame, direction):
            if isinstance(frame, VADUserStartedSpeakingFrame):
                self._caller_speaking = True
                self._voice_events_seen = True
                now = time.perf_counter()
                long_pause = self.last_speech_end is not None and now - self.last_speech_end > SAME_SENTENCE_PAUSE_SECS
                if self.sentence_start is None or long_pause:
                    self.sentence_start = now - (getattr(frame, "start_secs", 0) or 0)
            elif isinstance(frame, VADUserStoppedSpeakingFrame):
                self._caller_speaking = False
                self._voice_events_seen = True
                self.last_speech_end = time.perf_counter() - (getattr(frame, "stop_secs", 0) or 0)
            await super().process_frame(frame, direction)

        async def push_frame(self, frame, direction=FrameDirection.DOWNSTREAM):
            if isinstance(frame, TranscriptionFrame):
                self.last_transcript_at = time.perf_counter()
                self.transcript_characters += len(frame.text or "")
            await super().push_frame(frame, direction)

        async def process_audio_frame(self, frame, direction):
            seconds = audio_seconds(frame)
            self.seconds_heard += seconds

            if not self._voice_events_seen and self.seconds_heard > NO_VOICE_DETECTOR_SECONDS:
                self._send_everything = True
            if self._send_everything:
                self.seconds_sent += seconds
                await super().process_audio_frame(frame, direction)
                return

            for chunk in self._gate.feed(frame, seconds, has_voice=self._caller_speaking):
                self.seconds_sent += audio_seconds(chunk)
                await super().process_audio_frame(chunk, direction)

    # Pass tenant-scoped Deepgram nova-3 keyterm hints for names and categories when supported.
    try:
        keyterms = build_agent_keyterms(owner_id=owner_id, business_name=business_name, business_type=business_type)
    except Exception:  # noqa: BLE001 - hints are best-effort
        keyterms = []

    settings_kwargs = dict(
        model=model,
        language=language,
        smart_format=True,
        interim_results=True,
        endpointing=endpointing_ms,
    )
    if keyterms and "nova-3" in (model or ""):
        settings_kwargs["keyterm"] = keyterms

    try:
        stt_settings = DeepgramSTTService.Settings(**settings_kwargs)
    except TypeError:
        settings_kwargs.pop("keyterm", None)
        stt_settings = DeepgramSTTService.Settings(**settings_kwargs)

    return TrackedDeepgramSTTService(
        api_key=api_key,
        ttfs_p99_latency=0.8,
        settings=stt_settings,
    )