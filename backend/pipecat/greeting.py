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


class GreetingPlayer(FrameProcessor):
    """Plays the cached greeting. Put it right after text to speech.

    Its frames then go only to the audio output (and the chat), never through
    text to speech, so the greeting is not synthesized again.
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

    async def play(self) -> bool:
        """Play the greeting. Returns False if the audio could not be loaded."""
        try:
            audio = await asyncio.to_thread(
                load_greeting_audio, self.text, self._voice, self._sample_rate, self._api_key
            )
        except Exception as error:  # noqa: BLE001 - the caller falls back to normal speech
            logger.warning("Could not load the greeting audio ({}).", error)
            return False

        chunk_bytes = int(self._sample_rate * CHUNK_SECONDS) * 2  # 16-bit mono
        await self.push_frame(TTSStartedFrame())
        await self.push_frame(TTSTextFrame(text=self.text, aggregated_by="sentence"))  # shown in the chat
        for start in range(0, len(audio), chunk_bytes):
            piece = audio[start : start + chunk_bytes]
            await self.push_frame(TTSAudioRawFrame(audio=piece, sample_rate=self._sample_rate, num_channels=1))
        await self.push_frame(TTSStoppedFrame())
        return True
