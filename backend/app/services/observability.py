"""Centralized performance metrics and observability for Market Lab.

Provides structured instrumentation for:
- L1 (Memory) and L2 (PostgreSQL) cache hits/misses and query durations.
- Upstream Upstox API requests, latencies, 429 events, and rate-limit wait times.
- Historical data fetch and parallel backtest execution timings.
- Zero credential / sensitive header leakage.
"""
from __future__ import annotations

import logging
import threading
import time as monotonic_time
from typing import Any

logger = logging.getLogger("market_lab.observability")


class MarketDataMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.l1_hits = 0
            self.l1_misses = 0
            self.l2_hits = 0
            self.l2_misses = 0
            self.l2_query_total_ms = 0.0

            self.upstream_requests = 0
            self.upstream_errors = 0
            self.upstream_latency_total_ms = 0.0
            self.upstream_429_count = 0
            self.upstream_retries = 0

            self.rate_limit_wait_total_ms = 0.0

            self.backtest_runs_count = 0
            self.backtest_total_ms = 0.0

            self.cache_ranges_merged = 0
            self.cache_validation_failures = 0

    def record_l1_hit(self) -> None:
        with self._lock:
            self.l1_hits += 1

    def record_l1_miss(self) -> None:
        with self._lock:
            self.l1_misses += 1

    def record_l2_query(self, duration_ms: float, hit: bool) -> None:
        with self._lock:
            if hit:
                self.l2_hits += 1
            else:
                self.l2_misses += 1
            self.l2_query_total_ms += duration_ms

    def record_upstream_call(self, duration_ms: float, status_code: int = 200) -> None:
        with self._lock:
            self.upstream_requests += 1
            self.upstream_latency_total_ms += duration_ms
            if status_code == 429:
                self.upstream_429_count += 1
            elif status_code >= 400:
                self.upstream_errors += 1

    def record_rate_limit_wait(self, duration_ms: float) -> None:
        with self._lock:
            self.rate_limit_wait_total_ms += duration_ms

    def record_retry(self) -> None:
        with self._lock:
            self.upstream_retries += 1

    def record_backtest_run(self, duration_ms: float) -> None:
        with self._lock:
            self.backtest_runs_count += 1
            self.backtest_total_ms += duration_ms

    def record_cache_range_saved(self) -> None:
        with self._lock:
            self.cache_ranges_merged += 1

    def record_cache_validation_failure(self) -> None:
        with self._lock:
            self.cache_validation_failures += 1

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            l1_total = self.l1_hits + self.l1_misses
            l1_hit_rate = round((self.l1_hits / l1_total * 100), 2) if l1_total > 0 else 0.0

            l2_total = self.l2_hits + self.l2_misses
            l2_hit_rate = round((self.l2_hits / l2_total * 100), 2) if l2_total > 0 else 0.0
            avg_l2_ms = round((self.l2_query_total_ms / l2_total), 2) if l2_total > 0 else 0.0

            avg_upstream_ms = (
                round((self.upstream_latency_total_ms / self.upstream_requests), 2)
                if self.upstream_requests > 0
                else 0.0
            )

            avg_backtest_ms = (
                round((self.backtest_total_ms / self.backtest_runs_count), 2)
                if self.backtest_runs_count > 0
                else 0.0
            )

            return {
                "caching": {
                    "l1_hits": self.l1_hits,
                    "l1_misses": self.l1_misses,
                    "l1_hit_rate_pct": l1_hit_rate,
                    "l2_hits": self.l2_hits,
                    "l2_misses": self.l2_misses,
                    "l2_hit_rate_pct": l2_hit_rate,
                    "avg_l2_query_ms": avg_l2_ms,
                    "cache_ranges_recorded": self.cache_ranges_merged,
                    "cache_validation_failures": self.cache_validation_failures,
                },
                "upstream": {
                    "total_requests": self.upstream_requests,
                    "errors": self.upstream_errors,
                    "http_429_count": self.upstream_429_count,
                    "retries": self.upstream_retries,
                    "avg_latency_ms": avg_upstream_ms,
                    "total_rate_limit_wait_ms": round(self.rate_limit_wait_total_ms, 2),
                },
                "backtest": {
                    "total_executions": self.backtest_runs_count,
                    "avg_execution_ms": avg_backtest_ms,
                },
            }


# Process-wide singleton metrics recorder
metrics = MarketDataMetrics()

