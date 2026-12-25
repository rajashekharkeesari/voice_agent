""""Are you still there?" when the caller has been silent for a while.

Pipecat reports the silence (user_idle_timeout, counted from the moment the bot stops
speaking). The bot then says a fixed line in the caller's language. The line is not
written by the AI model: that is instant and costs only the voice, no model request.

At most MAX_NUDGES lines in a row; the count starts again when the caller speaks.
IDLE_NUDGE_SECONDS=0 turns this off.
"""
import os

IDLE_SECONDS = float(os.getenv("IDLE_NUDGE_SECONDS", "10"))
MAX_NUDGES = 2

LINES = {
    "en-IN": ["Hello, are you still there?", "I'm still here. Tell me when you're ready."],
    "hi-IN": ["हेलो, क्या आप वहाँ हैं?", "मैं यहीं हूँ। आप तैयार हों तो बताइए।"],
    "te-IN": ["హలో, మీరు ఉన్నారా?", "నేను ఇక్కడే ఉన్నాను. మీరు సిద్ధంగా ఉన్నప్పుడు చెప్పండి."],
}


class IdleNudges:
    """Counts the lines said during one silence and picks the next one."""

    def __init__(self):
        self.said = 0

    def next_line(self, language: str) -> str:
        """The next line, or "" when MAX_NUDGES were already said."""
        if self.said >= MAX_NUDGES:
            return ""
        lines = LINES.get(language, LINES["en-IN"])
        line = lines[self.said]
        self.said += 1
        return line

    def reset(self):
        """The caller spoke: the next silence starts again with the first line."""
        self.said = 0
