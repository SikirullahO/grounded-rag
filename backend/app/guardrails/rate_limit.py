import math
import time
from collections import deque
from collections.abc import Callable

from app.errors import RateLimited


class RateLimiter:
    """Sliding-window limiter held in process memory.

    Sufficient for a single application instance; a multi-instance deployment
    would need a shared store.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 50_000) -> None:
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str, limit: int, window_seconds: float) -> None:
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - window_seconds:
            hits.popleft()
        if len(hits) >= limit:
            retry_after = max(1, math.ceil(hits[0] + window_seconds - now))
            raise RateLimited(
                "Too many requests. Please wait a moment and try again.",
                headers={"Retry-After": str(retry_after)},
            )
        hits.append(now)
        if len(self._hits) > self._max_keys:
            self._evict(now, window_seconds)

    def _evict(self, now: float, window_seconds: float) -> None:
        stale = [k for k, v in self._hits.items() if not v or v[-1] <= now - window_seconds]
        for key in stale:
            del self._hits[key]

    def reset(self) -> None:
        self._hits.clear()
