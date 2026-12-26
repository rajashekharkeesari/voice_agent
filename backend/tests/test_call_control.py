"""Auto-hangup on farewell and speaking-safe idle nudges."""
import asyncio

import pytest
from pipecat.frames.frames import BotStartedSpeakingFrame, BotStoppedSpeakingFrame

from backend.nodes.filler import is_farewell, should_skip_filler
from backend.pipecat.call_control import CallLifecycleMonitor


@pytest.mark.parametrize(
    "text",
    ["bye", "Good bye!", "ok bye", "thanks bye", "अलविदा", "బై"],
)
def test_farewell_detected(text):
    assert is_farewell(text)


@pytest.mark.parametrize(
    "text",
    ["hello", "thanks", "I want to book an appointment", "hi book appointment"],
)
def test_non_farewell_not_detected(text):
    assert not is_farewell(text)


def test_should_skip_filler():
    assert should_skip_filler("thank you")
    assert should_skip_filler("goodbye")
    assert not should_skip_filler("hi book appointment")


def test_call_monitor_tracks_speaking_and_hangs_up_after_reply():
    hung_up = []

    async def on_hangup():
        hung_up.append(True)

    monitor = CallLifecycleMonitor(on_hangup=on_hangup)

    async def noop_push(frame, direction):
        return None

    monitor.push_frame = noop_push

    async def run():
        await monitor.process_frame(BotStartedSpeakingFrame(), None)
        assert monitor.bot_speaking is True
        monitor.request_hangup_after_reply()
        await monitor.process_frame(BotStoppedSpeakingFrame(), None)
        assert monitor.bot_speaking is False
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert hung_up == [True]
