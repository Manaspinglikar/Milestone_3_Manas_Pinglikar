"""In-memory sliding-window rate limiting for the demo API.

A single process is enough for the demo (no Redis, no shared state). Uvicorn
runs synchronous endpoints in a thread pool, so the hit store is guarded by a
lock. ``RATE_LIMIT_PER_MINUTE=0`` disables limiting for local experiments.
"""

from __future__ import annotations

import time
from collections import deque
from threading import Lock
from typing import Deque

from backend.config import get_settings

RATE_LIMIT_MESSAGE = (
    "Too many questions in a short time. Please wait a moment and try again."
)


class SlidingWindowLimiter:
    """Allow at most ``limit`` calls per ``window_seconds`` for each key."""

    def __init__(self, limit: int | None = None, window_seconds: float = 60.0) -> None:
        self._limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, Deque[float]] = {}
        self._lock = Lock()

    @property
    def limit(self) -> int:
        """Configured limit; ``None`` means read the settings singleton."""
        if self._limit is not None:
            return self._limit
        return get_settings().rate_limit_per_minute

    def _prune(self, hits: Deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while hits and hits[0] <= cutoff:
            hits.popleft()

    def allow(self, key: str, *, now: float | None = None) -> bool:
        """Record one hit for ``key`` and return whether it fits in the window."""
        limit = self.limit
        if limit <= 0:
            return True
        current = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            self._prune(hits, current)
            if len(hits) >= limit:
                return False
            hits.append(current)
            return True

    def retry_after(self, key: str, *, now: float | None = None) -> int:
        """Whole seconds until the oldest hit leaves the window (minimum 1)."""
        current = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return 1
            self._prune(hits, current)
            if not hits:
                return 1
            remaining = self.window_seconds - (current - hits[0])
        return max(1, int(remaining + 0.999))

    def reset(self) -> None:
        """Drop every recorded hit; used by tests and process restarts."""
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()

__all__ = ["RATE_LIMIT_MESSAGE", "SlidingWindowLimiter", "limiter"]
