"""Phase 6 Resilience Primitives: Per-Provider Token Bucket, Bounded Retry with Jitter & Circuit Breaker."""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, TypeVar

T = TypeVar("T")


class ProviderRateLimitExceeded(RuntimeError):
    """Raised when a provider token bucket cannot grant a slot within max_wait_seconds."""


class ProviderCircuitOpenError(RuntimeError):
    """Raised when a provider circuit breaker is open to prevent hammering a degraded upstream."""


class ProviderTokenBucket:
    """Thread-safe per-provider token bucket rate limiter."""

    def __init__(self, *, provider_code: str, rate_per_second: float, capacity: float | None = None) -> None:
        if rate_per_second <= 0:
            raise ValueError("rate_per_second must be positive.")
        self.provider_code = provider_code
        self.rate = float(rate_per_second)
        self.capacity = float(capacity if capacity is not None else max(1.0, rate_per_second))
        self._tokens = self.capacity
        self._last_refill = time.monotonic()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = max(0.0, now - self._last_refill)
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._last_refill = now

    def try_acquire(self, tokens: float = 1.0) -> bool:
        with self._lock:
            self._refill()
            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False

    def acquire(self, tokens: float = 1.0, *, max_wait_seconds: float = 5.0) -> bool:
        deadline = time.monotonic() + max(0.0, max_wait_seconds)
        while True:
            if self.try_acquire(tokens):
                return True
            if time.monotonic() >= deadline:
                raise ProviderRateLimitExceeded(
                    f"Provider '{self.provider_code}' rate limit exhausted (rate={self.rate}/s)."
                )
            time.sleep(min(0.02, max(0.001, deadline - time.monotonic())))


@dataclass
class ProviderCircuitBreaker:
    """Thread-safe consecutive-failure circuit breaker for external providers."""

    provider_code: str
    failure_threshold: int = 3
    cooldown_seconds: float = 30.0
    _consecutive_failures: int = 0
    _open_until: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def check_allowed(self) -> None:
        with self._lock:
            now = time.monotonic()
            if self._open_until > now:
                remaining = round(self._open_until - now, 2)
                raise ProviderCircuitOpenError(
                    f"Circuit breaker OPEN for '{self.provider_code}' ({remaining}s remaining)."
                )

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._open_until = 0.0

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self.failure_threshold:
                self._open_until = time.monotonic() + self.cooldown_seconds

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._open_until > time.monotonic()


def execute_with_bounded_retry(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay_seconds: float = 0.05,
    max_delay_seconds: float = 2.0,
    retryable_exceptions: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError, RuntimeError),
    bucket: ProviderTokenBucket | None = None,
    breaker: ProviderCircuitBreaker | None = None,
    rng_seed: int | None = None,
) -> tuple[T, int]:
    """Execute `fn` with bounded exponential backoff + jitter, token bucket and circuit breaker.

    Returns `(result, attempts_used)`.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1.")
    rng = random.Random(rng_seed) if rng_seed is not None else random.Random()
    last_exc: BaseException | None = None

    for attempt in range(1, max_attempts + 1):
        if breaker is not None:
            breaker.check_allowed()
        if bucket is not None:
            bucket.acquire(1.0)
        try:
            res = fn()
            if breaker is not None:
                breaker.record_success()
            return res, attempt
        except retryable_exceptions as exc:
            last_exc = exc
            if breaker is not None:
                breaker.record_failure()
            if attempt >= max_attempts:
                break
            delay = min(max_delay_seconds, base_delay_seconds * (2 ** (attempt - 1)))
            jitter = rng.uniform(0.0, delay * 0.5)
            time.sleep(delay + jitter)

    assert last_exc is not None
    raise last_exc
