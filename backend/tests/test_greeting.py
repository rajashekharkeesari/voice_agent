"""Cached greeting: made once, read from disk afterwards, played after text to speech,
and remembered in the conversation so the model does not greet again."""

import asyncio
import uuid

import pytest
from pipecat.frames.frames import TTSAudioRawFrame, TTSStartedFrame, TTSStoppedFrame, TTSTextFrame
from pipecat.processors.frame_processor import FrameDirection

import backend.pipecat.greeting as greeting
from backend.pipecat.greeting import GREETING_TEXT, GreetingPlayer, cache_file, load_greeting_audio

RATE = 24000


@pytest.fixture()
def fake_gnani(monkeypatch, tmp_path):
    """Use a temporary cache folder, and count calls to Gnani."""
    calls = []

    def synthesize(text, voice, sample_rate, api_key):
        calls.append(text)
        return b"\x01\x00" * sample_rate  # 1 second of audio

    monkeypatch.setattr(greeting, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(greeting, "_synthesize", synthesize)
    return calls


def test_greeting_is_synthesized_only_once(fake_gnani):
    first = load_greeting_audio(GREETING_TEXT, "Avinash", RATE, "key")
    second = load_greeting_audio(GREETING_TEXT, "Avinash", RATE, "key")
    assert first == second
    assert len(fake_gnani) == 1  # the second call read the file


def test_new_text_or_voice_makes_a_new_file():
    assert cache_file("Hello", "Avinash", RATE) != cache_file("Hi", "Avinash", RATE)
    assert cache_file("Hello", "Avinash", RATE) != cache_file("Hello", "Shivani", RATE)
    assert cache_file("Hello", "Avinash", RATE) != cache_file("Hello", "Avinash", 16000)


def test_greeting_text_introduces_the_assistant():
    assert GREETING_TEXT.startswith("Hello, I'm ")
    assert len(GREETING_TEXT) < 120


def test_player_sends_text_then_audio(fake_gnani, monkeypatch):
    pushed = []

    async def record(self, frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    monkeypatch.setattr(GreetingPlayer, "push_frame", record)
    player = GreetingPlayer(voice="Avinash", sample_rate=RATE, api_key="key")
    assert asyncio.run(player.play()) is True

    assert isinstance(pushed[0], TTSStartedFrame)
    assert isinstance(pushed[1], TTSTextFrame) and pushed[1].text == GREETING_TEXT
    audio = [f for f in pushed if isinstance(f, TTSAudioRawFrame)]
    assert len(audio) == 10  # 1 s of audio in 0.1 s pieces
    assert all(f.sample_rate == RATE for f in audio)
    assert isinstance(pushed[-1], TTSStoppedFrame)


def test_player_reports_failure_so_the_bot_can_fall_back(monkeypatch, tmp_path):
    def broken(*args):
        raise ConnectionError("Gnani is down")

    monkeypatch.setattr(greeting, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(greeting, "_synthesize", broken)
    player = GreetingPlayer(voice="Avinash", sample_rate=RATE, api_key="key")
    assert asyncio.run(player.play()) is False


def test_model_sees_the_greeting_and_the_turn_runs_once(monkeypatch):
    import backend.nodes.supervisor_node as supervisor_mod
    from backend.Graph.workflow import VoiceGraph

    seen = []

    async def fake_run_turn(prompt, state, thread_id="default", **kwargs):
        seen.append(list(state.messages_list))
        return "Sure, which doctor?"

    async def supervisor_route(thread_id, state):
        return "supervisor"

    monkeypatch.setattr(supervisor_mod, "run_turn", fake_run_turn)
    monkeypatch.setattr(supervisor_mod, "choose_route", supervisor_route)

    caller = "greet-" + uuid.uuid4().hex[:6]
    graph = VoiceGraph()

    async def run():
        await graph.remember_greeting(caller, GREETING_TEXT)
        return await graph.ainvoke({"input": "I need an appointment"}, config={"configurable": {"session_id": caller}})

    reply = asyncio.run(run())
    assert reply == "Sure, which doctor?"
    assert len(seen) == 1  # the turn ran exactly once
    assert seen[0] == [{"role": "assistant", "content": GREETING_TEXT}]


def test_a_failing_tool_returns_a_message_instead_of_failing_the_turn():
    from langchain_core.tools import StructuredTool

    from backend.nodes.agent_runner import _with_auto_save

    async def list_available_slots(doctor_id: int, date: str):
        """List slots."""
        raise ExceptionGroup("unhandled errors in a TaskGroup", [ConnectionError("MCP server is down")])

    tool = StructuredTool.from_function(coroutine=list_available_slots, name="list_available_slots")
    wrapped = _with_auto_save(tool, "t1", "en-IN")
    result = asyncio.run(wrapped.ainvoke({"doctor_id": 3, "date": "2026-12-21"}))
    assert result == {"success": False, "message": "The hospital system is not reachable right now."}


def test_player_passes_all_other_frames_through():
    """Regression: the player once swallowed every frame, so the pipeline never started."""
    from pipecat.frames.frames import TextFrame
    from pipecat.tests.utils import run_test

    player = GreetingPlayer(voice="Avinash", sample_rate=RATE, api_key="key")
    frames = [TextFrame(text="hello"), TTSAudioRawFrame(audio=b"\x00\x00" * 240, sample_rate=RATE, num_channels=1)]
    down, _ = asyncio.run(run_test(player, frames_to_send=frames))
    assert [type(f) for f in down] == [TextFrame, TTSAudioRawFrame]
