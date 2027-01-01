"""Per-tenant rate limits so one tenant cannot starve shared provider quotas."""

from __future__ import annotations

import os
import time


class TenantRateLimiter:
    """Sliding-window per-tenant limiter (calls/hour and API requests/min)."""

    def __init__(self, max_per_window: int, window_seconds: float):
        self.max_per_window = max_per_window
        self.window_seconds = window_seconds
        self._events: dict[int | None, list[float]] = {}

    def allow(self, owner_id: int | None, now: float | None = None) -> bool:
        if self.max_per_window <= 0:
            return True
        now = time.monotonic() if now is None else now
        cutoff = now - self.window_seconds
        hits = [t for t in self._events.get(owner_id, []) if t > cutoff]
        if len(hits) >= self.max_per_window:
            self._events[owner_id] = hits
            return False
        hits.append(now)
        self._events[owner_id] = hits
        return True

    def reset(self, owner_id: int | None = None) -> None:
        if owner_id is None:
            self._events.clear()
        else:
            self._events.pop(owner_id, None)


tenant_call_limiter = TenantRateLimiter(
    max_per_window=int(os.getenv("TENANT_MAX_CALLS_PER_HOUR", "120")),
    window_seconds=3600.0,
)
tenant_api_limiter = TenantRateLimiter(
    max_per_window=int(os.getenv("TENANT_MAX_REQUESTS_PER_MIN", "180")),
    window_seconds=60.0,
)
