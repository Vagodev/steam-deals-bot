"""Shared, conservative rate and time budget for Steam AppDetails requests."""
import asyncio
import time
from collections import deque


class AppDetailsBudgetExceeded(RuntimeError):
    """Raised when the current scan cannot safely start another AppDetails call."""


class SteamAppDetailsBlocked(RuntimeError):
    """Raised after Steam denies access for the remainder of the scan."""


class AppDetailsRequestBudget:
    def __init__(
        self, *, max_requests=120, window_seconds=300.0,
        min_interval_seconds=2.0, cycle_timeout_seconds=480.0,
        clock=time.monotonic, sleep=asyncio.sleep,
    ):
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(1.0, float(window_seconds))
        self.min_interval_seconds = max(0.0, float(min_interval_seconds))
        self.cycle_timeout_seconds = max(1.0, float(cycle_timeout_seconds))
        self._clock, self._sleep = clock, sleep
        self._lock = asyncio.Lock()
        self.inflight_lock = asyncio.Lock()
        self._request_times = deque()
        self._last_request_at = None
        self._started_at = self._clock()
        self._cooldown_until = 0.0
        self._blocked_reason = None
        self.total_requests = 0
        self.rate_limit_events = 0
        self.forbidden_events = 0
        self.exhaustion_reason = None
        self.exhaustion_blocker = None
        self.total_wait_seconds = 0.0
        self.window_wait_seconds = 0.0
        self.interval_wait_seconds = 0.0
        self.cooldown_wait_seconds = 0.0

    def reset_cycle(self):
        self._request_times.clear()
        self._last_request_at = None
        self._started_at = self._clock()
        self._cooldown_until = 0.0
        self._blocked_reason = None
        self.total_requests = 0
        self.rate_limit_events = 0
        self.forbidden_events = 0
        self.exhaustion_reason = None
        self.exhaustion_blocker = None
        self.total_wait_seconds = 0.0
        self.window_wait_seconds = 0.0
        self.interval_wait_seconds = 0.0
        self.cooldown_wait_seconds = 0.0

    @property
    def elapsed_seconds(self):
        return max(0.0, self._clock() - self._started_at)

    @property
    def remaining_seconds(self):
        return max(0.0, self.cycle_timeout_seconds - self.elapsed_seconds)

    @property
    def requests_in_window(self):
        now = self._clock()
        self._prune(now)
        return len(self._request_times)

    def _prune(self, now):
        cutoff = now - self.window_seconds
        while self._request_times and self._request_times[0] <= cutoff:
            self._request_times.popleft()

    def defer(self, seconds):
        self._cooldown_until = max(self._cooldown_until, self._clock() + max(0.0, float(seconds)))
        self.rate_limit_events += 1

    def block(self, reason="HTTP 403"):
        self._blocked_reason = str(reason)
        self.forbidden_events += 1

    async def acquire(self):
        async with self._lock:
            while True:
                if self._blocked_reason:
                    raise SteamAppDetailsBlocked(self._blocked_reason)
                now = self._clock()
                remaining = self.cycle_timeout_seconds - (now - self._started_at)
                if remaining <= 0:
                    self.exhaustion_reason = "cycle_timeout"
                    self.exhaustion_blocker = "deadline"
                    raise AppDetailsBudgetExceeded("time_budget_exhausted")
                self._prune(now)
                waits = [(max(0.0, self._cooldown_until - now), "retry_after_cooldown")]
                if self._last_request_at is not None:
                    waits.append((
                        max(0.0, self._last_request_at + self.min_interval_seconds - now),
                        "minimum_interval",
                    ))
                if len(self._request_times) >= self.max_requests:
                    waits.append((
                        max(0.0, self._request_times[0] + self.window_seconds - now),
                        "sliding_window",
                    ))
                wait, blocker = max(waits, key=lambda item: item[0])
                if wait <= 0:
                    started = self._clock()
                    self._request_times.append(started)
                    self._last_request_at = started
                    self.total_requests += 1
                    return
                if wait >= remaining:
                    self.exhaustion_reason = "cycle_timeout"
                    self.exhaustion_blocker = blocker
                    raise AppDetailsBudgetExceeded("time_budget_exhausted")
                self.total_wait_seconds += wait
                if blocker == "sliding_window":
                    self.window_wait_seconds += wait
                elif blocker == "minimum_interval":
                    self.interval_wait_seconds += wait
                elif blocker == "retry_after_cooldown":
                    self.cooldown_wait_seconds += wait
                await self._sleep(wait)
