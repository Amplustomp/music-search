from __future__ import annotations

from dataclasses import dataclass
import random
import time


@dataclass(slots=True)
class RetryPolicy:
    min_interval: float = 1.5
    max_retries: int = 4
    initial_backoff: float = 0.5
    max_backoff: float = 8.0
    jitter: float = 0.25


class RateLimiter:
    def __init__(self, min_interval: float, sleeper=time.sleep, clock=time.monotonic) -> None:
        self._min_interval = max(0.0, min_interval)
        self._sleep = sleeper
        self._clock = clock
        self._last_request = 0.0

    def wait(self) -> None:
        if self._min_interval <= 0:
            self._last_request = self._clock()
            return
        now = self._clock()
        elapsed = now - self._last_request
        delay = self._min_interval - elapsed
        if delay > 0:
            self._sleep(delay)
        self._last_request = self._clock()


def backoff_delay(attempt: int, policy: RetryPolicy) -> float:
    delay = min(policy.max_backoff, policy.initial_backoff * (2**attempt))
    if policy.jitter:
        delay += random.uniform(0.0, policy.jitter)
    return delay
