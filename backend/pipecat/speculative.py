"""Speculative interim transcript stability tracker and safety guards.

Starts read-only LLM speculation only after an interim transcript stays unchanged
for `stability_ms` (default 150 ms), never for phone/name collection, and never
with tools. Tracks the discard-rate canary (target < 15%).
"""

import os
import re
import time

_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACES = re.compile(r"\s+")
_UNSAFE_SPECULATION_TYPES = frozenset({"phone", "name"})


def _normalize(text: str) -> str:
    cleaned = _PUNCT.sub(" ", (text or "").lower())
    return _SPACES.sub(" ", cleaned).strip()


def speculative_enabled() -> bool:
    return os.getenv("SPECULATIVE_REPLY", "off").strip().lower() in ("on", "1", "true", "yes")


class SpeculativeTracker:
    """Tracks interim transcript stability and discarded-speculation canary rate."""

    def __init__(self, stability_ms: int | None = None, min_chars: int = 8, min_words: int = 2):
        default_ms = int(os.getenv("SPECULATIVE_STABILITY_MS", "150"))
        self.stability_ms = default_ms if stability_ms is None else stability_ms
        self.min_chars = min_chars
        self.min_words = min_words
        self._last_norm = ""
        self._last_text = ""
        self._stable_since: float | None = None
        self._active_norm: str | None = None
        self.started = 0
        self.accepted = 0
        self.discarded = 0

    def on_interim(self, text: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        norm = _normalize(text)
        if norm != self._last_norm:
            self._last_norm = norm
            self._last_text = (text or "").strip()
            self._stable_since = now

    def should_start(
        self,
        expected_answer_type: str = "",
        now: float | None = None,
        *,
        enabled: bool | None = None,
    ) -> str | None:
        """Return the stable interim text if safe to speculate, otherwise None."""
        is_on = speculative_enabled() if enabled is None else enabled
        if not is_on:
            return None
        if (expected_answer_type or "").strip().lower() in _UNSAFE_SPECULATION_TYPES:
            return None
        if not self._last_norm or self._stable_since is None:
            return None
        if self._active_norm == self._last_norm:
            return None
        if len(self._last_norm) < self.min_chars or len(self._last_norm.split()) < self.min_words:
            return None
        now = time.monotonic() if now is None else now
        if (now - self._stable_since) * 1000 < self.stability_ms:
            return None
        self._active_norm = self._last_norm
        self.started += 1
        return self._last_text

    def resolve_final(self, final_text: str) -> bool:
        """Compare the final transcript against the active speculation. Returns True if reusable."""
        if self._active_norm is None:
            return False
        matched = _normalize(final_text) == self._active_norm
        if matched:
            self.accepted += 1
        else:
            self.discarded += 1
        self._active_norm = None
        self._last_norm = ""
        self._last_text = ""
        self._stable_since = None
        return matched

    def stats(self) -> dict:
        resolved = self.accepted + self.discarded
        return {
            "started": self.started,
            "accepted": self.accepted,
            "discarded": self.discarded,
            "discard_rate_pct": round(100 * self.discarded / resolved, 1) if resolved else 0.0,
        }
