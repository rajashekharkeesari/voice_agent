"""Tests for GatedGnaniSTTService (no network: the parent Gnani class is patched)."""

import asyncio
import math

import pytest
from pipecat.frames.frames import (
    InputAudioRawFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat_gnani import GnaniSTTService

from backend.pipecat.speech_gate import GNANI_TTFS_P99, PRE_ROLL_SECS, TAIL_SECS, GatedGnaniSTTService

RATE = 16000
CHUNK_BYTES = 1024  # 512 samples = 32 ms


@pytest.fixture()
def stt(monkeypatch):
    """The service, with the parent class recording what it would send to Gnani."""
    sent, pushed = [], []

    async def record_audio(self, frame, direction):
        sent.append(frame)

    async def ignore_frame(self, frame, direction):
        return None

    async def record_push(self, frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    monkeypatch.setattr(GnaniSTTService, "process_audio_frame", record_audio)
    monkeypatch.setattr(GnaniSTTService, "process_frame", ignore_frame)
    monkeypatch.setattr(GnaniSTTService, "push_frame", record_push)

    service = GatedGnaniSTTService(
        api_key="test",
        settings=GatedGnaniSTTService.Settings(
            model="prisma-v3.0",
            language="indic-auto",
            language_candidates=["en-IN", "hi-IN", "te-IN"],
            format="codemix",
        ),
    )
    service.sent, service.pushed = sent, pushed
    return service


def audio_frame():
    return InputAudioRawFrame(audio=b"\x00" * CHUNK_BYTES, sample_rate=RATE, num_channels=1)


async def hear(stt, count):
    for _ in range(count):
        await stt.process_audio_frame(audio_frame(), FrameDirection.DOWNSTREAM)


def test_settings_used_by_the_pipeline_are_accepted(stt):
    assert stt._settings.format == "codemix"
    assert stt._ttfs_p99_latency == GNANI_TTFS_P99


def test_nothing_is_sent_before_the_caller_speaks(stt):
    asyncio.run(hear(stt, 200))  # 6.4 s: the greeting plays, the caller hasn't spoken yet
    assert stt.sent == []


def test_everything_is_sent_if_the_pipeline_has_no_voice_detector(stt, monkeypatch):
    monkeypatch.setattr("backend.pipecat.speech_gate.NO_VOICE_DETECTOR_SECONDS", 1.0)
    asyncio.run(hear(stt, 50))  # 1.6 s without a single voice event
    assert 0 < len(stt.sent) < 50  # from 1 s on, all audio goes to speech-to-text


def test_after_voice_events_only_speech_is_sent(stt):
    async def call():
        await stt.process_frame(VADUserStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
        await hear(stt, 100)  # 3.2 s of silence: nothing sent
        silent_sent = len(stt.sent)
        await stt.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.UPSTREAM)
        await hear(stt, 30)  # speech
        await stt.process_frame(VADUserStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
        await hear(stt, 100)  # silence again
        return silent_sent

    silent_sent = asyncio.run(call())
    assert silent_sent == 0
    # PRE_ROLL_SECS before speech + 30 speech chunks + TAIL_SECS after (32 ms chunks)
    pre_roll = math.ceil(PRE_ROLL_SECS / 0.032)
    tail = math.ceil(TAIL_SECS / 0.032)
    assert len(stt.sent) == pre_roll + 30 + tail
    assert stt.seconds_sent < stt.seconds_heard


def test_transcripts_are_marked_final(stt):
    frame = TranscriptionFrame(text="hello", user_id="", timestamp="now")
    asyncio.run(stt.push_frame(frame))
    assert stt.pushed[-1].finalized is True


def test_sentence_start_survives_a_short_pause(stt, monkeypatch):
    """"My number is ... 9392..." is one sentence; a cough long before is not."""
    clock = {"now": 10.0}
    monkeypatch.setattr("backend.pipecat.speech_gate.time.perf_counter", lambda: clock["now"])

    async def speak(start, stop):
        clock["now"] = start
        await stt.process_frame(VADUserStartedSpeakingFrame(start_secs=0.2), FrameDirection.UPSTREAM)
        clock["now"] = stop
        await stt.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.0), FrameDirection.UPSTREAM)

    async def call():
        await speak(10.0, 10.3)  # a cough
        await speak(20.0, 21.0)  # 9.7 s later: a new sentence
        await speak(22.0, 24.0)  # 1 s pause: the same sentence

    asyncio.run(call())
    assert stt.sentence_start == pytest.approx(19.8)  # 20.0 minus the detector's 0.2 s delay
