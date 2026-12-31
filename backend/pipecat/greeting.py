"""The greeting, spoken from a cached audio file.

Before, every call asked the AI model to write the greeting and Gnani to speak
it: a few seconds of waiting and a text-to-speech charge on every call. The
greeting is always the same, so we now:

  1. synthesize it with Gnani once and save the audio in pipecat/cache/,
  2. on every call, play that audio and send its text to the chat right away.

The file name contains a hash of the text, voice and sample rate, so changing
any of them creates a new file automatically.
"""

import asyncio
import hashlib
import io
import wave
from pathlib import Path

from loguru import logger
from pipecat.frames.frames import TTSAudioRawFrame, TTSStartedFrame, TTSStoppedFrame, TTSTextFrame
from pipecat.processors.frame_processor import FrameProcessor

from backend.agents.prompts import ASSISTANT_NAME, HOSPITAL_NAME

GREETING_TEXT = f"Hello, I'm {ASSISTANT_NAME} from {HOSPITAL_NAME}. How can I help you today?"
# Common short English filler, thinking, and closing lines pre-cached as PCM (0 ms, ₹0 TTS per call).
CACHED_FILLER_TEXTS = (
    "Checking your record.",
    "Looking you up now.",
    "Let me find your details.",
    "One second, pulling up your file.",
    "Checking your appointments.",
    "Pulling up your bookings.",
    "Let me see your appointments.",
    "Let me see what's free.",
    "Checking the doctor's times.",
    "Looking at the schedule.",
    "Booking it now.",
    "Reserving that slot.",
    "Confirming your booking.",
    "Changing it now.",
    "Moving your appointment.",
    "Updating your booking.",
    "Cancelling it now.",
    "Cancelling that for you.",
    "Taking care of the cancellation.",
    "One moment.",
    "Just a second.",
    "Sure, one moment.",
    "Let me check.",
    "Your appointment is booked. Is there anything else?",
    "Your appointment is moved. Is there anything else?",
    "Your appointment is cancelled. Is there anything else?",
    "Hello! How can I help you today?",
    "Goodbye! Take care.",
    "You're welcome! Anything else I can help with?",
    "Good morning! How can I help you today?",
    "Good afternoon! How can I help you today?",
    "Good evening! How can I help you today?",
    "I'm doing well, thank you! How can I help you today?",
    "Is there anything else I can help you with?",
    "Sorry, I didn't catch that. Could you repeat?",
)
CACHE_DIR = Path(__file__).resolve().parent / "cache"
CHUNK_SECONDS = 0.1  # send the audio in small pieces, so an interruption stops it quickly


def cache_file(text: str, voice: str, sample_rate: int) -> Path:
    key = hashlib.sha1(f"{text}|{voice}|{sample_rate}".encode()).hexdigest()[:12]
    return CACHE_DIR / f"greeting-{key}.pcm"


def _synthesize(text: str, voice: str, sample_rate: int, api_key: str) -> bytes:
    """Ask Gnani for the audio once. Returns 16-bit mono PCM."""
    from gnani.tts import AudioConfig, GnaniTTSClient

    wav_bytes = GnaniTTSClient(api_key=api_key).synthesize(
        text,
        voice=voice,
        model="timbre-v3.0",
        language="en-IN",
        audio_config=AudioConfig(sample_rate=sample_rate, container="wav"),
    )
    with wave.open(io.BytesIO(bytes(wav_bytes))) as wav:
        if wav.getframerate() != sample_rate or wav.getnchannels() != 1:
            raise ValueError(f"unexpected audio format: {wav.getframerate()} Hz, {wav.getnchannels()} channels")
        return wav.readframes(wav.getnframes())


def load_greeting_audio(text: str, voice: str, sample_rate: int, api_key: str) -> bytes:
    """The greeting audio: from the cache file, or made once and saved."""
    path = cache_file(text, voice, sample_rate)
    if path.exists():
        return path.read_bytes()

    audio = _synthesize(text, voice, sample_rate, api_key)
    CACHE_DIR.mkdir(exist_ok=True)
    path.write_bytes(audio)
    logger.info("Saved the greeting audio to {} ({} bytes).", path.name, len(audio))
    return audio


def load_cached_audio_only(text: str, voice: str, sample_rate: int) -> bytes | None:
    """Return cached PCM bytes if already saved on disk, without making a TTS request."""
    path = cache_file(text, voice, sample_rate)
    return path.read_bytes() if path.exists() else None


def warm_audio_cache(greeting_text: str, voice: str, sample_rate: int, api_key: str):
    """Synthesize the greeting and common English fillers sequentially (Gnani allows 1 active request)."""
    try:
        load_greeting_audio(greeting_text, voice, sample_rate, api_key)
    except Exception as error:  # noqa: BLE001 - best-effort cache warm-up
        logger.warning("Could not cache greeting ({}).", error)
    for text in CACHED_FILLER_TEXTS:
        try:
            load_greeting_audio(text, voice, sample_rate, api_key)
        except Exception as error:  # noqa: BLE001 - best-effort cache warm-up
            logger.warning("Could not cache filler {!r} ({}).", text, error)


class GreetingPlayer(FrameProcessor):
    """Plays the cached greeting (and any pre-cached filler). Put it right after text to speech.

    Its frames then go only to the audio output (and the chat), never through
    text to speech, so cached lines are not synthesized again.
    """

    def __init__(self, *, voice: str, sample_rate: int, api_key: str, text: str = GREETING_TEXT):
        super().__init__()
        self.text = text
        self._voice = voice
        self._sample_rate = sample_rate
        self._api_key = api_key

    async def process_frame(self, frame, direction):
        # Pass every frame on. A pipecat processor that doesn't do this stops
        # the whole pipeline, starting with the StartFrame.
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)

    async def _play_pcm(self, text: str, audio: bytes):
        chunk_bytes = int(self._sample_rate * CHUNK_SECONDS) * 2  # 16-bit mono
        await self.push_frame(TTSStartedFrame())
        await self.push_frame(TTSTextFrame(text=text, aggregated_by="sentence"))  # shown in the chat
        for start in range(0, len(audio), chunk_bytes):
            piece = audio[start : start + chunk_bytes]
            await self.push_frame(TTSAudioRawFrame(audio=piece, sample_rate=self._sample_rate, num_channels=1))
        await self.push_frame(TTSStoppedFrame())

    async def play_cached(self, text: str) -> bool:
        """Play text immediately if it is already in the local PCM cache. Returns False otherwise."""
        audio = load_cached_audio_only(text, self._voice, self._sample_rate)
        if audio is None:
            return False
        await self._play_pcm(text, audio)
        return True

    async def play(self) -> bool:
        """Play the greeting. Returns False if the audio could not be loaded."""
        try:
            audio = await asyncio.to_thread(
                load_greeting_audio, self.text, self._voice, self._sample_rate, self._api_key
            )
        except Exception as error:  # noqa: BLE001 - the caller falls back to normal speech
            logger.warning("Could not load the greeting audio ({}).", error)
            return False

        await self._play_pcm(self.text, audio)
        return True
