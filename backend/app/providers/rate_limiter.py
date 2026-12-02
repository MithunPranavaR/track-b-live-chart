"""Centralized, in-process multi-window rate limiter for Upstox API.

Enforces sliding-window quotas within a single backend worker process:
- Per-second window: 10 req/s   (20% of official Upstox 50 req/s ceiling -> 80% headroom)
- Per-minute window: 250 req/m  (50% of official Upstox 500 req/m ceiling -> 50% headroom)
- Per-30-minute window: 1000 req/30m (50% of official Upstox 2000 req/30m ceiling -> 50% headroom)

Supported Deployment Configuration & Multi-Worker Budget Math:
- Supported mode: Single FastAPI/Uvicorn worker process (`uvicorn app.main:app --workers 1`).
- Because sliding-window deques and 429 cooldown timestamps reside in process memory, running
  W independent worker processes yields a worst-case aggregate ceiling of:
    (W * 10 req/s, W * 250 req/m, W * 1000 req/30m)
- At W = 2 workers, the combined ceiling reaches (20 req/s, 500 req/m, 2000 req/30m), which
  consumes 100% of the official 1-minute and 30-minute Upstox limits and leaves ZERO safety
  headroom (any clock skew, WebSocket auth request, or boundary burst can trigger HTTP 429).
  At W >= 3 workers, combined limits (750+/m, 3000+/30m) strictly exceed official quotas.
- Note on PostgreSQL advisory locks: Advisory locks (`pg_advisory_xact_lock`) provide mutual
  exclusion only and cannot track sliding-window request counts by themselves; a multi-worker
  shared limiter without Redis requires pairing short transaction-scoped `pg_advisory_xact_lock`
  critical sections with a compact shared PostgreSQL request-timestamp/cooldown table (releasing
  the DB transaction immediately before any backoff sleep or upstream HTTP I/O).

Features:
- Bounded exponential backoff with randomized jitter for HTTP 429 / UDAPI10005.
- Honors Retry-After headers.
- Native non-blocking `acquire_async()` with request timeout and task cancellation handling.
- Zero credential logging.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import random
import threading
import time as monotonic_time
from typing import Any

from app import config

logger = logging.getLogger("market_lab.rate_limiter")

# Default official Upstox limits with 50% safety headroom
DEFAULT_MAX_PER_SECOND = 10     # Official: 50
DEFAULT_MAX_PER_MINUTE = 250    # Official: 500
DEFAULT_MAX_PER_30_MIN = 1000   # Official: 2000
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_BACKOFF_SECONDS = 1.0
DEFAULT_MAX_BACKOFF_SECONDS = 60.0


class RateLimitExceededError(Exception):
    """Raised when rate limit wait times exceed caller timeout."""
    def __init__(self, message: str, retry_after: float = 0.0):
        super().__init__(message)
        self.retry_after = retry_after


class UpstoxRateLimiter:
    """In-process multi-window sliding rate limiter with 429 backoff (thread-safe and async-safe)."""

    def __init__(
        self,
        max_per_second: int = DEFAULT_MAX_PER_SECOND,
        max_per_minute: int = DEFAULT_MAX_PER_MINUTE,
        max_per_30_min: int = DEFAULT_MAX_PER_30_MIN,
        max_retries: int = DEFAULT_MAX_RETRIES,
        base_backoff: float = DEFAULT_BASE_BACKOFF_SECONDS,
        max_backoff: float = DEFAULT_MAX_BACKOFF_SECONDS,
    ) -> None:
        self.max_per_second = max_per_second
        self.max_per_minute = max_per_minute
        self.max_per_30_min = max_per_30_min
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self.max_backoff = max_backoff

        # In-memory sliding window history
        self._lock = threading.Lock()
        self._history_1s: collections.deque[float] = collections.deque()
        self._history_1m: collections.deque[float] = collections.deque()
        self._history_30m: collections.deque[float] = collections.deque()

        # Cooldown state (e.g. from upstream 429)
        self._cooldown_until: float = 0.0
        self._cooldown_lock = threading.Lock()

        # Metrics
        self._total_requests: int = 0
        self._total_wait_time_s: float = 0.0
        self._total_429_count: int = 0
        self._total_retries: int = 0

    @property
    def cooldown_remaining(self) -> float:
        with self._cooldown_lock:
            return max(0.0, self._cooldown_until - monotonic_time.monotonic())

    def record_429(self, retry_after: float | None = None) -> float:
        """Trigger global cooldown after receiving HTTP 429 or UDAPI10005."""
        with self._cooldown_lock:
            self._total_429_count += 1
            if retry_after is not None and retry_after > 0:
                duration = min(self.max_backoff, max(1.0, float(retry_after)))
            else:
                # Randomized exponential backoff
                duration = min(self.max_backoff, self.base_backoff * (2.0 ** min(self._total_429_count, 5)))
                duration += random.uniform(0.1, 0.5)

            self._cooldown_until = max(self._cooldown_until, monotonic_time.monotonic() + duration)
            logger.warning("Upstox 429 rate limit recorded; pausing requests for %.2fs", duration)
            return duration

    def _clean_windows(self, now: float) -> None:
        """Remove timestamps outside the sliding windows."""
        cutoff_1s = now - 1.0
        while self._history_1s and self._history_1s[0] <= cutoff_1s:
            self._history_1s.popleft()

        cutoff_1m = now - 60.0
        while self._history_1m and self._history_1m[0] <= cutoff_1m:
            self._history_1m.popleft()

        cutoff_30m = now - 1800.0
        while self._history_30m and self._history_30m[0] <= cutoff_30m:
            self._history_30m.popleft()

    def _calculate_delay(self, now: float) -> float:
        """Compute minimum delay required before next request slot is available."""
        self._clean_windows(now)

        delays = [0.0]

        # 1. Check upstream 429 cooldown
        with self._cooldown_lock:
            if self._cooldown_until > now:
                delays.append(self._cooldown_until - now)

        # 2. Check 1-second window
        if len(self._history_1s) >= self.max_per_second:
            delays.append(max(0.0, (self._history_1s[0] + 1.0) - now))

        # 3. Check 1-minute window
        if len(self._history_1m) >= self.max_per_minute:
            delays.append(max(0.0, (self._history_1m[0] + 60.0) - now))

        # 4. Check 30-minute window
        if len(self._history_30m) >= self.max_per_30_min:
            delays.append(max(0.0, (self._history_30m[0] + 1800.0) - now))

        return max(delays)

    def acquire(self, timeout: float = 30.0) -> float:
        """Synchronously acquire a request slot, sleeping if necessary up to timeout."""
        start_time = monotonic_time.monotonic()
        total_slept = 0.0

        while True:
            with self._lock:
                now = monotonic_time.monotonic()
                delay = self._calculate_delay(now)

                if delay <= 0.001:
                    # Slot granted
                    now_ts = monotonic_time.monotonic()
                    self._history_1s.append(now_ts)
                    self._history_1m.append(now_ts)
                    self._history_30m.append(now_ts)
                    self._total_requests += 1
                    self._total_wait_time_s += total_slept
                    return total_slept

            elapsed = monotonic_time.monotonic() - start_time
            if elapsed + delay > timeout:
                raise RateLimitExceededError(
                    f"Rate limiter timeout exceeded ({timeout:.1f}s). Required delay was {delay:.2f}s.",
                    retry_after=delay,
                )

            # Sleep in bounded chunks to remain responsive to cancellations/signals
            sleep_step = min(delay + random.uniform(0.01, 0.05), 1.0)
            monotonic_time.sleep(sleep_step)
            total_slept += sleep_step

    async def acquire_async(self, timeout: float = 30.0) -> float:
        """Asynchronously acquire a request slot with non-blocking sleep."""
        start_time = monotonic_time.monotonic()
        total_slept = 0.0

        while True:
            with self._lock:
                now = monotonic_time.monotonic()
                delay = self._calculate_delay(now)

                if delay <= 0.001:
                    now_ts = monotonic_time.monotonic()
                    self._history_1s.append(now_ts)
                    self._history_1m.append(now_ts)
                    self._history_30m.append(now_ts)
                    self._total_requests += 1
                    self._total_wait_time_s += total_slept
                    return total_slept

            elapsed = monotonic_time.monotonic() - start_time
            if elapsed + delay > timeout:
                raise RateLimitExceededError(
                    f"Rate limiter timeout exceeded ({timeout:.1f}s). Required delay was {delay:.2f}s.",
                    retry_after=delay,
                )

            sleep_step = min(delay + random.uniform(0.01, 0.05), 1.0)
            await asyncio.sleep(sleep_step)
            total_slept += sleep_step

    def get_stats(self) -> dict[str, Any]:
        """Return rate limiter operational metrics."""
        with self._lock:
            now = monotonic_time.monotonic()
            self._clean_windows(now)
            return {
                "total_requests": self._total_requests,
                "total_wait_time_seconds": round(self._total_wait_time_s, 3),
                "total_429_count": self._total_429_count,
                "total_retries": self._total_retries,
                "active_1s_count": len(self._history_1s),
                "max_1s": self.max_per_second,
                "active_1m_count": len(self._history_1m),
                "max_1m": self.max_per_minute,
                "active_30m_count": len(self._history_30m),
                "max_30m": self.max_per_30_min,
                "cooldown_remaining_seconds": round(self.cooldown_remaining, 2),
            }


# Singleton limiter shared across the process
default_rate_limiter = UpstoxRateLimiter()

