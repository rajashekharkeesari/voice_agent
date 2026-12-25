"""Keeps the primary model (Gemini) under its rate limit.

The Gemini free tier allows a fixed number of requests per minute (15 for
gemini-3.5-flash-lite). Going over it returns a 429 error and Gemini asks us to
wait about 30 seconds. RateLimitGuard watches the primary model and says when
it should not be used right now:

  - when we already sent GEMINI_REQUESTS_PER_MINUTE requests in the last minute,
  - or after a 429 error, until the wait time Gemini asked for has passed.

While the primary model is not available, the agent uses the fallback model
directly, instead of sending a request that would fail.
"""

import re
import time
from collections import deque

from langchain_core.callbacks import BaseCallbackHandler
from loguru import logger

DEFAULT_WAIT_SECONDS = 60.0


def is_rate_limit_error(error) -> bool:
    text = str(error)
    return "429" in text or "RESOURCE_EXHAUSTED" in text


def wait_seconds(error) -> float:
    """How long Gemini asked us to wait, from text like "Please retry in 30.4s"."""
    match = re.search(r"retry in ([\d.]+)\s*s", str(error))
    return float(match.group(1)) if match else DEFAULT_WAIT_SECONDS


class RateLimitGuard(BaseCallbackHandler):
    """Attached to the primary model as a callback, so it sees every request."""

    def __init__(self, requests_per_minute: int = 0):
        """requests_per_minute=0 means no limit (for example a paid Gemini key)."""
        self.requests_per_minute = requests_per_minute
        self._request_times = deque()
        self._blocked_until = 0.0

    def on_chat_model_start(self, serialized, messages, **kwargs):
        self._request_times.append(time.monotonic())

    def on_llm_error(self, error, **kwargs):
        if is_rate_limit_error(error):
            seconds = wait_seconds(error)
            self._blocked_until = time.monotonic() + seconds
            logger.warning("Primary model hit its rate limit; using the fallback for {:.0f}s.", seconds)

    def is_available(self) -> bool:
        now = time.monotonic()
        if now < self._blocked_until:
            return False

        # Forget requests older than one minute.
        while self._request_times and now - self._request_times[0] >= 60:
            self._request_times.popleft()

        if self.requests_per_minute and len(self._request_times) >= self.requests_per_minute:
            return False
        return True
