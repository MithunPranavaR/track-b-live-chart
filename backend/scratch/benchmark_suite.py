"""Statistical, isolated-cache benchmark suite for Market Lab (Final Reliability Audit).

Methodology:
1. Warms instrument master lookup once upfront so one-time 20MB gzip parsing does not skew iteration 1.
2. Resets L1 and L2 caches explicitly before EVERY cold-cache iteration (preserving non-benchmarked data).
3. Records exact date ranges, candle counts, and upstream HTTP request counts per iteration.
4. Runs repeated measurements (N=5 for live upstream cold tests, N=20 for warm L1/L2 tiers, N=10 for warm batch)
   and reports min, median (p50), and p95 latency in milliseconds.
5. Separates cold-vs-cold code optimization gains (range chunking + cross-strategy deduplication) from
   warm-cache tier lookup latencies (PostgreSQL L2 and in-memory L1).
6. Cleans up benchmark-generated BacktestRunRecord rows on exit so user backtest history is untouched.
"""
from __future__ import annotations

import asyncio
import math
import statistics
import time
from datetime import date, datetime, time as dt_time, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app import config
from app.main import run_parallel_backtest_endpoint, upstox_client
from app.schemas.market import BacktestConfig, BatchBacktestRequest
from app.services.backtester import run_backtest_simulation
from app.services.market_data import (
    get_historical_candles_coalesced,
    invalidate_candle_cache,
    shutdown_market_data,
)
from app.services.observability import metrics
from app.services.strategies import get_strategy_engine
from app.storage.database import (
    BacktestRunRecord,
    CandleCacheRangeRecord,
    CandleRecord,
    SessionLocal,
    dispose_database_engine,
    get_strategy,
)

IST = ZoneInfo("Asia/Kolkata")


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return sorted_vals[lo]
    weight = rank - lo
    return sorted_vals[lo] * (1.0 - weight) + sorted_vals[hi] * weight


def _summarize_ms(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        "min": ordered[0],
        "p50": statistics.median(ordered),
        "p95": _percentile(ordered, 95.0),
        "mean": statistics.fmean(ordered),
    }


def _ist_utc_window(start_d: date, end_d: date) -> tuple[datetime, datetime]:
    s = datetime.combine(start_d, dt_time.min, tzinfo=IST).astimezone(timezone.utc)
    e = datetime.combine(end_d, dt_time.max, tzinfo=IST).astimezone(timezone.utc)
    return s, e


def _purge_cache_window(instrument_key: str, interval: str, start_d: date, end_d: date) -> None:
    """Purge L1 and L2 (candles + covering range metadata, splitting any superset range safely)."""
    invalidate_candle_cache(instrument_key, interval)
    s_utc, e_utc = _ist_utc_window(start_d, end_d)
    from datetime import timedelta

    with SessionLocal.begin() as session:
        overlapping = list(
            session.scalars(
                select(CandleCacheRangeRecord).where(
                    CandleCacheRangeRecord.instrument_key == instrument_key,
                    CandleCacheRangeRecord.interval == interval,
                    CandleCacheRangeRecord.end_date >= start_d,
                    CandleCacheRangeRecord.start_date <= end_d,
                )
            ).all()
        )
        fragments: list[tuple[date, date]] = []
        for rec in overlapping:
            if rec.start_date < start_d:
                fragments.append((rec.start_date, start_d - timedelta(days=1)))
            if rec.end_date > end_d:
                fragments.append((end_d + timedelta(days=1), rec.end_date))
            session.delete(rec)
        session.flush()

        session.query(CandleRecord).filter(
            CandleRecord.instrument_key == instrument_key,
            CandleRecord.interval == interval,
            CandleRecord.candle_time >= s_utc,
            CandleRecord.candle_time <= e_utc,
        ).delete(synchronize_session=False)
        session.flush()

        for f_start, f_end in fragments:
            fs_utc, fe_utc = _ist_utc_window(f_start, f_end)
            cnt = (
                session.query(CandleRecord)
                .filter(
                    CandleRecord.instrument_key == instrument_key,
                    CandleRecord.interval == interval,
                    CandleRecord.candle_time >= fs_utc,
                    CandleRecord.candle_time <= fe_utc,
                )
                .count()
            )
            session.add(
                CandleCacheRangeRecord(
                    instrument_key=instrument_key,
                    interval=interval,
                    start_date=f_start,
                    end_date=f_end,
                    candle_count=cnt,
                    last_fetched_at=datetime.now(timezone.utc),
                )
            )


def _print_stats(
    title: str,
    *,
    samples_ms: list[float],
    candles_desc: str,
    upstream_reqs_per_iter: list[int],
    source: str,
    extra: str = "",
) -> dict[str, float]:
    st = _summarize_ms(samples_ms)
    print(f"\n[{title}]")
    print(f"  Iterations (N)       : {len(samples_ms)}")
    print(f"  Source               : {source}")
    print(f"  Candles              : {candles_desc}")
    print(f"  Upstream HTTP / iter : {upstream_reqs_per_iter} (total={sum(upstream_reqs_per_iter)})")
    print(
        f"  Latency (ms)         : min={st['min']:.2f} | median(p50)={st['p50']:.2f} | "
        f"p95={st['p95']:.2f} | mean={st['mean']:.2f}"
    )
    if extra:
        print(f"  Notes                : {extra}")
    return st


async def run_benchmark() -> None:
    test_key = "NSE_INDEX|Nifty 50"
    start_d = date(2025, 2, 3)
    end_d = date(2025, 2, 7)
    trading_days = [date(2025, 2, d) for d in (3, 4, 5, 6, 7)]

    diff_ranges = [
        (date(2025, 2, 3), date(2025, 2, 7)),
        (date(2025, 2, 10), date(2025, 2, 14)),
        (date(2025, 2, 17), date(2025, 2, 21)),
        (date(2025, 2, 24), date(2025, 2, 28)),  # Includes 2025-02-26 Mahashivratri NSE holiday (4 sessions)
    ]

    strat_ids = [
        "strat_india_orb_pdh_pdl",
        "strat_orb_version1",
        "strat_orb_baseline",
        "strat_orb_version2",
    ]
    created_run_ids: list[str] = []

    print("=========================================================================")
    print("  MARKET LAB STATISTICAL BENCHMARK SUITE (ISOLATED CACHE VERIFICATION)   ")
    print("=========================================================================")
    print(f"  Mode                 : {config.MARKET_DATA_MODE}")
    print(f"  Instrument           : {test_key}")
    print(f"  Primary Window       : {start_d} -> {end_d} (5 NSE trading days)")

    try:
        # Warm instrument master lookup & DB connection once before timed iterations
        instrument = await upstox_client.aresolve_instrument(test_key)

        # ---------------------------------------------------------------------
        # Baseline A1: Original Day-by-Day Sequential Cold Fetch (5 days, 15m)
        # ---------------------------------------------------------------------
        base1_samples: list[float] = []
        base1_reqs: list[int] = []
        base1_count = 0
        for _ in range(5):
            metrics.reset()
            t0 = time.perf_counter()
            day_bars = []
            for d in trading_days:
                bars, _ = await upstox_client._afetch_date(instrument, "15m", d)
                day_bars.extend(bars)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            base1_samples.append(elapsed_ms)
            base1_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            base1_count = len(day_bars)

        st_base1 = _print_stats(
            "Baseline A1 (Pre-Optimization): Sequential Day-by-Day Cold Fetch (15m, 2025-02-03..2025-02-07)",
            samples_ms=base1_samples,
            candles_desc=f"{base1_count} candles (5 x 25 bars)",
            upstream_reqs_per_iter=base1_reqs,
            source="upstox_historical (day-by-day)",
            extra="Reproduces pre-chunking 1-request-per-session fetch loop without DB write.",
        )

        # ---------------------------------------------------------------------
        # Scenario 1: Optimized Cold Cache (No L1, No L2 before EVERY iteration)
        # ---------------------------------------------------------------------
        s1_samples: list[float] = []
        s1_reqs: list[int] = []
        s1_count = 0
        s1_src = ""
        for _ in range(5):
            _purge_cache_window(test_key, "15m", start_d, end_d)
            metrics.reset()
            t0 = time.perf_counter()
            candles, s1_src = await get_historical_candles_coalesced(
                test_key, "15m", start_d, end_d, upstox_client=upstox_client
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s1_samples.append(elapsed_ms)
            s1_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            s1_count = len(candles)

        st_s1 = _print_stats(
            "Scenario 1: Cold Cache Range Fetch + Atomic L2 Persistence (15m, 2025-02-03..2025-02-07)",
            samples_ms=s1_samples,
            candles_desc=f"{s1_count} candles",
            upstream_reqs_per_iter=s1_reqs,
            source=s1_src,
            extra=(
                f"Cold-vs-Cold median speedup vs Baseline A1: {st_base1['p50'] / st_s1_p50:.2f}x "
                if (st_s1_p50 := statistics.median(s1_samples)) > 0
                else ""
            )
            + "(5 upstream calls reduced to 1 call, including PostgreSQL upsert).",
        )

        # ---------------------------------------------------------------------
        # Scenario 2: Warm PostgreSQL L2 Cache (L1 cleared before EVERY iteration)
        # ---------------------------------------------------------------------
        s2_samples: list[float] = []
        s2_reqs: list[int] = []
        s2_count = 0
        s2_src = ""
        for _ in range(20):
            invalidate_candle_cache(test_key, "15m")
            metrics.reset()
            t0 = time.perf_counter()
            candles, s2_src = await get_historical_candles_coalesced(
                test_key, "15m", start_d, end_d, upstox_client=upstox_client
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s2_samples.append(elapsed_ms)
            s2_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            s2_count = len(candles)

        _print_stats(
            "Scenario 2: Warm PostgreSQL L2 Cache Tier (L1 Cleared Every Run, 15m, 2025-02-03..2025-02-07)",
            samples_ms=s2_samples,
            candles_desc=f"{s2_count} candles",
            upstream_reqs_per_iter=s2_reqs,
            source=s2_src,
            extra="Cache-tier latency (not a cold code-optimization ratio); 0 upstream HTTP requests.",
        )

        # ---------------------------------------------------------------------
        # Scenario 3: Warm In-Memory L1 Cache
        # ---------------------------------------------------------------------
        s3_samples: list[float] = []
        s3_reqs: list[int] = []
        s3_count = 0
        s3_src = ""
        for _ in range(20):
            metrics.reset()
            t0 = time.perf_counter()
            candles, s3_src = await get_historical_candles_coalesced(
                test_key, "15m", start_d, end_d, upstox_client=upstox_client
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s3_samples.append(elapsed_ms)
            s3_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            s3_count = len(candles)

        _print_stats(
            "Scenario 3: Warm In-Memory L1 Cache Tier (TTL Hit + Defensive Copy, 15m, 2025-02-03..2025-02-07)",
            samples_ms=s3_samples,
            candles_desc=f"{s3_count} candles",
            upstream_reqs_per_iter=s3_reqs,
            source=s3_src,
            extra="O(1) memory lookup with per-caller shallow dict copy; 0 DB queries, 0 upstream HTTP requests.",
        )

        # ---------------------------------------------------------------------
        # Scenario 4: Concurrent Identical Cold Requests (10 callers, Cold Cache)
        # ---------------------------------------------------------------------
        s4_samples: list[float] = []
        s4_reqs: list[int] = []
        s4_counts: list[int] = []
        for _ in range(5):
            _purge_cache_window(test_key, "15m", start_d, end_d)
            metrics.reset()
            t0 = time.perf_counter()
            batch_res = await asyncio.gather(
                *(
                    get_historical_candles_coalesced(
                        test_key, "15m", start_d, end_d, upstox_client=upstox_client
                    )
                    for _ in range(10)
                )
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s4_samples.append(elapsed_ms)
            s4_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            s4_counts = [len(c) for c, _ in batch_res]
            assert len(set(s4_counts)) == 1 and s4_counts[0] == 125

        _print_stats(
            "Scenario 4: 10 Concurrent Identical Cold Requests (Single-Flight Coalescing, 15m)",
            samples_ms=s4_samples,
            candles_desc=f"10 callers x {s4_counts[0]} candles",
            upstream_reqs_per_iter=s4_reqs,
            source="upstox_historical (coalesced)",
            extra="10 simultaneous cold misses deduplicated into exactly 1 upstream HTTP call per iteration.",
        )

        # ---------------------------------------------------------------------
        # Scenario 5: Concurrent Different-Range Cold Requests (4 disjoint weeks)
        # ---------------------------------------------------------------------
        s5_samples: list[float] = []
        s5_reqs: list[int] = []
        s5_per_range_counts: list[int] = []
        for _ in range(5):
            for r_start, r_end in diff_ranges:
                _purge_cache_window(test_key, "15m", r_start, r_end)
            metrics.reset()
            t0 = time.perf_counter()
            diff_res = await asyncio.gather(
                *(
                    get_historical_candles_coalesced(
                        test_key, "15m", r_start, r_end, upstox_client=upstox_client
                    )
                    for r_start, r_end in diff_ranges
                )
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s5_samples.append(elapsed_ms)
            s5_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            s5_per_range_counts = [len(c) for c, _ in diff_res]

        _print_stats(
            "Scenario 5: 4 Concurrent Disjoint Cold Ranges (Feb 2025 Weeks 1-4, 15m, L1+L2 Purged)",
            samples_ms=s5_samples,
            candles_desc=f"per-week={s5_per_range_counts} (total={sum(s5_per_range_counts)} candles; Feb 26 holiday=0 fabricated)",
            upstream_reqs_per_iter=s5_reqs,
            source="upstox_historical (parallel async)",
            extra="4 genuine concurrent async HTTP fetches bounded by semaphore(4) & rate limiter (not warm hits).",
        )

        # ---------------------------------------------------------------------
        # Scenario 6: 4 Strategies Sharing Market Data (Baseline vs Cold vs Warm)
        # ---------------------------------------------------------------------
        # Baseline 6-Orig: Pre-optimization unshared day-by-day fetches + sequential simulation (N=3)
        b6_samples: list[float] = []
        b6_reqs: list[int] = []
        cfg = BacktestConfig(initial_capital=1000000.0, sizing_value=1.0)
        strats = [get_strategy(sid) for sid in strat_ids]
        for _ in range(3):
            metrics.reset()
            t0 = time.perf_counter()
            for st in strats:
                assert st is not None
                params = dict(st["parameters"])
                if st["strategy_type"] == "orb_version2":
                    params["setup_timeframe"] = "15m"
                    params["entry_timeframe"] = "5m"
                    htf_bars = []
                    ltf_bars = []
                    for d in trading_days:
                        b15, _ = await upstox_client._afetch_date(instrument, "15m", d)
                        htf_bars.extend(b15)
                        b5, _ = await upstox_client._afetch_date(instrument, "5m", d)
                        ltf_bars.extend(b5)
                    eng = get_strategy_engine(st["strategy_type"], params)
                    await asyncio.to_thread(
                        run_backtest_simulation,
                        strategy=eng,
                        strategy_id=st["id"],
                        strategy_name=st["name"],
                        strategy_version=st["version"],
                        instrument_key=test_key,
                        symbol=instrument.symbol,
                        timeframe="5m",
                        start_date=start_d,
                        end_date=end_d,
                        candles=ltf_bars,
                        setup_candles=htf_bars,
                        config=cfg,
                    )
                else:
                    bars_15 = []
                    for d in trading_days:
                        b15, _ = await upstox_client._afetch_date(instrument, "15m", d)
                        bars_15.extend(b15)
                    eng = get_strategy_engine(st["strategy_type"], params)
                    await asyncio.to_thread(
                        run_backtest_simulation,
                        strategy=eng,
                        strategy_id=st["id"],
                        strategy_name=st["name"],
                        strategy_version=st["version"],
                        instrument_key=test_key,
                        symbol=instrument.symbol,
                        timeframe="15m",
                        start_date=start_d,
                        end_date=end_d,
                        candles=bars_15,
                        config=cfg,
                    )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            b6_samples.append(elapsed_ms)
            b6_reqs.append(metrics.get_summary()["upstream"]["total_requests"])

        st_b6 = _print_stats(
            "Baseline 6-Orig (Pre-Optimization): 4 Strategies Unshared Day-by-Day Fetch + Sequential Sim",
            samples_ms=b6_samples,
            candles_desc="15m (125 bars) x 4 + 5m (375 bars) x 1 fetched redundantly per day",
            upstream_reqs_per_iter=b6_reqs,
            source="upstox_historical (unshared day-by-day)",
            extra="25 upstream calls per batch (throttled across 10 req/s rate-limit window), without DB save.",
        )

        # Scenario 6A: Optimized Cold Cache (L1 + L2 purged for 15m and 5m before EVERY iteration, N=5)
        batch_req = BatchBacktestRequest(
            strategy_ids=strat_ids,
            instrument_key=test_key,
            timeframe="15m",
            start_date=start_d,
            end_date=end_d,
            config=cfg,
        )
        s6_cold_samples: list[float] = []
        s6_cold_reqs: list[int] = []
        last_runs = []
        for _ in range(5):
            _purge_cache_window(test_key, "15m", start_d, end_d)
            _purge_cache_window(test_key, "5m", start_d, end_d)
            metrics.reset()
            t0 = time.perf_counter()
            runs = await run_parallel_backtest_endpoint(batch_req)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s6_cold_samples.append(elapsed_ms)
            s6_cold_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            created_run_ids.extend(r.id for r in runs)
            last_runs = runs

        st_s6_cold = _print_stats(
            "Scenario 6A: 4 Parallel Strategies Sharing Market Data - ISOLATED COLD CACHE (15m + 5m)",
            samples_ms=s6_cold_samples,
            candles_desc="125 (15m) + 375 (5m) candles shared across 4 strategies + 4 PostgreSQL run saves",
            upstream_reqs_per_iter=s6_cold_reqs,
            source="upstox_historical (concurrent 15m+5m range fetch)",
            extra=(
                f"Cold-vs-Cold median speedup vs Baseline 6-Orig: {st_b6['p50'] / st_s6_cold_p50:.2f}x "
                if (st_s6_cold_p50 := statistics.median(s6_cold_samples)) > 0
                else ""
            )
            + "(25 upstream calls reduced to 2 concurrent calls, plus full DB run persistence).",
        )

        # Scenario 6B: Warm PostgreSQL L2 Cache (L1 cleared before EVERY iteration, N=10)
        s6_l2_samples: list[float] = []
        s6_l2_reqs: list[int] = []
        for _ in range(10):
            invalidate_candle_cache(test_key, "15m")
            invalidate_candle_cache(test_key, "5m")
            metrics.reset()
            t0 = time.perf_counter()
            runs = await run_parallel_backtest_endpoint(batch_req)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s6_l2_samples.append(elapsed_ms)
            s6_l2_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            created_run_ids.extend(r.id for r in runs)

        _print_stats(
            "Scenario 6B: 4 Parallel Strategies Sharing Market Data - WARM POSTGRESQL L2 CACHE",
            samples_ms=s6_l2_samples,
            candles_desc="125 (15m) + 375 (5m) candles from PostgreSQL L2 + 4 parallel simulations + 4 DB saves",
            upstream_reqs_per_iter=s6_l2_reqs,
            source="database_cache",
            extra="0 upstream HTTP calls; reflects L2 read + 4-thread simulation + normalized PostgreSQL writes.",
        )

        # Scenario 6C: Warm In-Memory L1 Cache (N=10)
        s6_l1_samples: list[float] = []
        s6_l1_reqs: list[int] = []
        for _ in range(10):
            metrics.reset()
            t0 = time.perf_counter()
            runs = await run_parallel_backtest_endpoint(batch_req)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            s6_l1_samples.append(elapsed_ms)
            s6_l1_reqs.append(metrics.get_summary()["upstream"]["total_requests"])
            created_run_ids.extend(r.id for r in runs)

        _print_stats(
            "Scenario 6C: 4 Parallel Strategies Sharing Market Data - WARM IN-MEMORY L1 CACHE",
            samples_ms=s6_l1_samples,
            candles_desc="125 (15m) + 375 (5m) candles from L1 + 4 parallel simulations + 4 DB saves",
            upstream_reqs_per_iter=s6_l1_reqs,
            source="memory_cache",
            extra="0 upstream HTTP calls, 0 candle DB reads; dominated by 4 simulation workers & PostgreSQL run writes.",
        )

        print("\n[Strategy Simulation Verification (2025-02-03 -> 2025-02-07)]")
        for r in last_runs:
            print(
                f"  - {r.strategy_name} ({r.timeframe}): Net PnL = INR {r.metrics.net_pnl:,.2f}, "
                f"Trades = {r.metrics.total_trades}, WinRate = {r.metrics.win_rate_pct:.2f}%"
            )

    finally:
        if created_run_ids:
            with SessionLocal.begin() as s:
                s.query(BacktestRunRecord).filter(
                    BacktestRunRecord.id.in_(created_run_ids)
                ).delete(synchronize_session=False)
        await shutdown_market_data()
        await upstox_client.aclose()
        upstox_client.close()
        dispose_database_engine()

    print("\n=========================================================================")
    print("               STATISTICAL BENCHMARK COMPLETED CLEANLY                   ")
    print("=========================================================================")


if __name__ == "__main__":
    asyncio.run(run_benchmark())
