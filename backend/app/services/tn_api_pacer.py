"""One pacer for the Tienda Nube API reads of THIS process: the worker's orders fetch and catalog sync, which share the
store token. It is per process (module level), not across processes: the API process (TN publisher) and manual
scripts are not paced by it and rely on their own 429 backoff.

TN rate-limits per store token with a leaky bucket: about 2 requests per second, 40 of burst. `wait()` keeps requests
at least `MIN_INTERVAL_SECONDS` apart; `observe()` reads TN's `x-rate-limit-remaining` / `x-rate-limit-reset` (ms)
and, when the bucket is nearly empty, holds the next request until TN says it refilled (capped, so a mangled header
can't park the worker). The 429 backoff of each caller stays as the last resort.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import httpx

MIN_INTERVAL_SECONDS = 0.5
LOW_REMAINING = 5
MAX_RESET_WAIT_SECONDS = 10.0


def _header_int(response: httpx.Response, name: str) -> int | None:
    try:
        return int(response.headers.get(name, ""))
    except ValueError:
        return None


class TnPacer:
    def __init__(
        self,
        *,
        min_interval: float = MIN_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._next_at = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        """Blocks until the next request may go out, and books the slot after it."""
        with self._lock:
            delay = self._next_at - self._clock()
            if delay > 0:
                self._sleep(delay)
            self._next_at = self._clock() + self._min_interval

    def observe(self, response: httpx.Response) -> None:
        """Pushes the next slot back when TN reports an almost empty bucket."""
        remaining = _header_int(response, "x-rate-limit-remaining")
        reset_ms = _header_int(response, "x-rate-limit-reset")
        if remaining is None or remaining > LOW_REMAINING or reset_ms is None:
            return
        wait = min(max(reset_ms, 0) / 1000, MAX_RESET_WAIT_SECONDS)
        with self._lock:
            self._next_at = max(self._next_at, self._clock() + wait)


pacer = TnPacer()
