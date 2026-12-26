"""Tracks bot speaking state and hangs up cleanly after a goodbye reply.

Sits right after transport.output() so it sees real BotStartedSpeakingFrame /
BotStoppedSpeakingFrame events emitted when TTS audio actually starts and stops:
  - Prevents idle nudges ("Are you still there?") while the bot is still speaking.
  - When a farewell turn was detected, waits until the bot finishes speaking its
    goodbye line, then calls the hangup callback to close the call cleanly.
"""
import asyncio

from pipecat.frames.frames import BotStartedSpeakingFrame, BotStoppedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class CallLifecycleMonitor(FrameProcessor):
    def __init__(self, on_hangup=None, **kwargs):
        super().__init__(**kwargs)
        self.bot_speaking = False
        self.hangup_pending = False
        self._on_hangup = on_hangup
        self._hangup_scheduled = False

    def request_hangup_after_reply(self):
        """Mark the call to end once the bot finishes speaking its current reply."""
        self.hangup_pending = True

    def cancel_hangup(self):
        """Cancel a pending auto-hangup if a non-farewell turn starts."""
        self.hangup_pending = False

    async def process_frame(self, frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, BotStartedSpeakingFrame):
            self.bot_speaking = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.bot_speaking = False
            if self.hangup_pending and not self._hangup_scheduled and self._on_hangup:
                self._hangup_scheduled = True
                self.hangup_pending = False
                asyncio.create_task(self._on_hangup())

        await self.push_frame(frame, direction)
