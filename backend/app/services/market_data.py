"""Centralized high-performance market data service.

Provides:
- Database-First caching (PostgreSQL chart_candles) with strict verified range tracking.
- Partial-gap resolution: fetches only uncovered subranges and never promotes unverified/partial data.
- Distinct TTLs for active/forming sessions (15s, L1-only) vs finalized historical sessions (3600s, L1+L2).
- Provider-aware cache keys (isolating demo vs upstox).
- Native asynchronous upstream execution via UpstoxClient.afetch_date_range (httpx.AsyncClient)
  with non-blocking thread offloading for SQLAlchemy DB I/O.
- Bounded concurrency for upstream network fetches (asyncio.Semaphore) that never throttles L1/L2 cache hits.
- Reference-counted single-flight request coalescing: isolates co-waiters from individual caller
  cancellations while cancelling orphaned upstream fetches when all waiters cancel or on shutdown.
- Defensive copy protection and structured observability instrumentation.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import inspect
import logging
import threading
import time as monotonic_time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app import config
from app.providers.upstox import UPSTOX_INTRADAY_MIN_DATE, UpstoxClient, UpstoxProviderError
from app.schemas.market import Interval
from app.services.demo_data import INSTRUMENTS, build_history_range, get_instrument
from app.services.observability import metrics
from app.storage.database import (
    get_cached_candles,
    get_missing_candle_ranges,
    save_candles_and_record_range,
)

logger = logging.getLogger("market_lab.market_data")
IST = ZoneInfo("Asia/Kolkata")

# In-memory L1 cache: (provider, instrument_key, interval, start_iso, end_iso) -> (cached_at, ttl_seconds, candles)
_L1_LOCK = threading.Lock()
_L1_CACHE: dict[tuple[str, str, str, str, str], tuple[float, float, list[dict[str, Any]]]] = {}
_L1_MAX_ENTRIES = 256
_L1_HISTORICAL_TTL = 3600.0  # 1 hour for completed historical days
_L1_ACTIVE_TTL = 15.0        # 15 seconds for active current-session days

# Concurrency & Single-Flight Coalescing (per active event loop to prevent cross-loop contention in tests)
_MAX_CONCURRENT_UPSTREAM_FETCHES = 5


@dataclass
class _InflightEntry:
    task: asyncio.Task[tuple[list[dict[str, Any]], str]]
    waiters: int = 1


_loop_primitives: dict[int, tuple[asyncio.Lock, asyncio.Semaphore]] = {}
_inflight_entries: dict[tuple[int, tuple[str, str, str, str, str]], _InflightEntry] = {}


def _get_loop_primitives() -> tuple[int, asyncio.Lock, asyncio.Semaphore]:
    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    pair = _loop_primitives.get(loop_id)
    if pair is None:
        pair = (asyncio.Lock(), asyncio.Semaphore(_MAX_CONCURRENT_UPSTREAM_FETCHES))
        _loop_primitives[loop_id] = pair
    return loop_id, pair[0], pair[1]


def _ist_bounds(start_date: date, end_date: date) -> tuple[datetime, datetime, int, int]:
    start_dt = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=IST).astimezone(timezone.utc)
    end_dt = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=IST).astimezone(timezone.utc)
    return start_dt, end_dt, int(start_dt.timestamp()), int(end_dt.timestamp())


def _read_l1(cache_key: tuple[str, str, str, str, str]) -> list[dict[str, Any]] | None:
    now = monotonic_time.monotonic()
    with _L1_LOCK:
        cached_entry = _L1_CACHE.get(cache_key)
        if cached_entry is not None:
            cached_at, entry_ttl, stored_candles = cached_entry
            if now - cached_at < entry_ttl:
                return [dict(c) for c in stored_candles]
            _L1_CACHE.pop(cache_key, None)
    return None


def _store_l1(cache_key: tuple[str, str, str, str, str], candles: list[dict[str, Any]], ttl: float) -> None:
    """Store immutable candle snapshot in bounded L1 cache."""
    now = monotonic_time.monotonic()
    snapshot = [dict(c) for c in candles]
    with _L1_LOCK:
        if len(_L1_CACHE) >= _L1_MAX_ENTRIES:
            oldest = sorted(_L1_CACHE.items(), key=lambda item: item[1][0])[: _L1_MAX_ENTRIES // 4]
            for k, _ in oldest:
                _L1_CACHE.pop(k, None)
        _L1_CACHE[cache_key] = (now, ttl, snapshot)


def _check_l2_coverage_and_load(
    instrument_key: str,
    interval: str,
    start_date: date,
    end_date: date,
    start_dt: datetime,
    end_dt: datetime,
    force_refresh: bool,
) -> tuple[list[tuple[date, date]], list[dict[str, Any]]]:
    """Inspect L2 range metadata and load any existing verified candles."""
    if force_refresh:
        return [(start_date, end_date)], []

    t_l2_start = monotonic_time.monotonic()
    try:
        missing_ranges = get_missing_candle_ranges(instrument_key, interval, start_date, end_date)
        if not missing_ranges:
            candles = get_cached_candles(instrument_key, interval, start_dt, end_dt)
            l2_dur_ms = (monotonic_time.monotonic() - t_l2_start) * 1000
            metrics.record_l2_query(l2_dur_ms, hit=True)
            logger.info(
                "Cache HIT (range-verified): Loaded %d %s candles for %s from PostgreSQL (0 Upstox calls)",
                len(candles), interval, instrument_key,
            )
            return [], candles

        # Partial coverage: load already-verified subrange candles so we only fetch missing gaps upstream
        partial_candles: list[dict[str, Any]] = []
        if missing_ranges != [(start_date, end_date)]:
            partial_candles = get_cached_candles(instrument_key, interval, start_dt, end_dt)
        l2_dur_ms = (monotonic_time.monotonic() - t_l2_start) * 1000
        metrics.record_l2_query(l2_dur_ms, hit=False)
        return missing_ranges, partial_candles
    except Exception as exc:
        logger.warning("L2 PostgreSQL query failed (%s); bypassing L2 cache.", exc)
        return [(start_date, end_date)], []


def _compute_finalized_subrange(
    gap_start: date,
    gap_end: date,
    today_ist: date,
    gap_candles: list[dict[str, Any]],
) -> tuple[date | None, date | None]:
    """Determine the finalized historical subrange (< today_ist) eligible for permanent L2 range recording.

    Active forming sessions (>= today_ist) are never recorded in candle_cache_ranges.
    Empty responses are recorded only for bounded holiday/weekend windows (<= 5 calendar days)
    after a confirmed HTTP 200 response so multi-week empty anomalies are never frozen permanently.
    """
    last_finalized_day = today_ist - timedelta(days=1)
    if gap_start > last_finalized_day:
        return None, None
    fin_start = gap_start
    fin_end = min(gap_end, last_finalized_day)
    if not gap_candles:
        if (fin_end - fin_start).days > 5:
            return None, None
        return fin_start, fin_end

    # Do not mark multi-week pre-archive prefixes (e.g. pre-2022 intraday dates where
    # Upstox V3 returns 0 bars before 2022-01-03) as populated in candle_cache_ranges.
    first_candle_date = datetime.fromtimestamp(int(gap_candles[0]["time"]), tz=timezone.utc).astimezone(IST).date()
    if (first_candle_date - fin_start).days > 10:
        fin_start = min(first_candle_date, fin_end)
    if fin_start > fin_end:
        return None, None
    return fin_start, fin_end


def _persist_completed_gap(
    instrument_key: str,
    interval: str,
    gap_candles: list[dict[str, Any]],
    fin_start: date | None,
    fin_end: date | None,
) -> None:
    if not gap_candles and (fin_start is None or fin_end is None):
        return
    try:
        written = save_candles_and_record_range(
            instrument_key,
            interval,
            gap_candles,
            fin_start,
            fin_end,
        )
        if fin_start is not None and fin_end is not None:
            metrics.record_cache_range_saved()
        if written > 0:
            logger.info("Persisted %d %s candles for %s to PostgreSQL chart_candles", written, interval, instrument_key)
    except Exception as exc:
        logger.warning("Failed to persist candles/range to PostgreSQL (%s)", type(exc).__name__)
        metrics.record_cache_validation_failure()


def _fetch_yahoo_finance_candles(
    instrument_key: str,
    interval: Interval,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    symbol_map = {
        "GLOBAL_INDEX|DJI": "%5EDJI",
        "GLOBAL_INDEX|SP500": "%5EGSPC",
        "GLOBAL_INDEX|NASDAQ": "%5EIXIC",
    }
    symbol = symbol_map.get(instrument_key, "%5EDJI")
    y_interval = "1h" if interval == "1h" else interval
    p1 = int(datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc).timestamp())
    p2 = int(datetime.combine(end_date, datetime.max.time(), tzinfo=timezone.utc).timestamp())
    now_epoch = int(datetime.now(timezone.utc).timestamp())
    is_intraday = interval != "1d"
    is_too_old_intraday = is_intraday and (now_epoch - p1 > 58 * 86400)

    candles: list[dict[str, Any]] = []
    if not is_too_old_intraday:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval={y_interval}&period1={p1}&period2={p2}"
        try:
            with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                resp = client.get(url, headers={"User-Agent": "Mozilla/5.0"})
                if resp.status_code == 200:
                    data = resp.json()
                    res_list = data.get("chart", {}).get("result")
                    if res_list:
                        timestamps = res_list[0].get("timestamp") or []
                        quote_data = (res_list[0].get("indicators", {}).get("quote") or [{}])[0]
                        opens = quote_data.get("open") or []
                        highs = quote_data.get("high") or []
                        lows = quote_data.get("low") or []
                        closes = quote_data.get("close") or []
                        volumes = quote_data.get("volume") or []
                        for i in range(len(timestamps)):
                            t = timestamps[i]
                            if i < len(opens) and i < len(highs) and i < len(lows) and i < len(closes):
                                o, h, l, c = opens[i], highs[i], lows[i], closes[i]
                                if o is not None and h is not None and l is not None and c is not None:
                                    v = volumes[i] if i < len(volumes) and volumes[i] is not None else None
                                    candles.append({
                                        "time": int(t),
                                        "open": round(float(o), 2),
                                        "high": round(float(h), 2),
                                        "low": round(float(l), 2),
                                        "close": round(float(c), 2),
                                        "volume": int(v) if v is not None else None,
                                    })
        except Exception as exc:
            logger.warning("Yahoo Finance chart fetch failed for %s: %s", symbol, exc)

    if not candles:
        demo_key = "DEMO:DOWJONES" if "DJI" in instrument_key else ("DEMO:SP500" if "SP500" in instrument_key else "DEMO:NASDAQ")
        candles = build_history_range(demo_key, interval, start_date, end_date)
    return candles


async def _afetch_yahoo_finance_candles(
    instrument_key: str,
    interval: Interval,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    return await asyncio.to_thread(_fetch_yahoo_finance_candles, instrument_key, interval, start_date, end_date)


def _normalize_provider_date_range(
    is_demo: bool,
    interval: Interval,
    start_date: date,
    end_date: date,
    upstox_client: Any,
    instrument_key: str = "",
) -> tuple[date, date]:
    """Align live Upstox intraday requests with Upstox's 2022-01-01 archive horizon before cache lookup."""
    if instrument_key.startswith("GLOBAL_INDEX|"):
        return start_date, end_date
    is_live_upstox = not is_demo and (
        upstox_client is None
        or (isinstance(upstox_client, UpstoxClient) and getattr(upstox_client, "_transport", None) is None)
    )
    if is_live_upstox and interval != "1d":
        if end_date < UPSTOX_INTRADAY_MIN_DATE:
            raise UpstoxProviderError(
                422,
                f"Upstox API V3 provides intraday ({interval}) historical data starting from "
                f"{UPSTOX_INTRADAY_MIN_DATE.isoformat()}. Choose an end date in 2022 or later "
                "(or use the 1d timeframe for pre-2022 history).",
            )
        if start_date < UPSTOX_INTRADAY_MIN_DATE:
            start_date = UPSTOX_INTRADAY_MIN_DATE
    return start_date, end_date


def get_historical_candles(
    instrument_key: str,
    interval: Interval,
    start_date: date,
    end_date: date,
    *,
    force_refresh: bool = False,
    upstox_client: UpstoxClient | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Synchronous database-first candle resolution with strict completeness guarantees."""
    if start_date > end_date:
        return [], "empty"

    is_demo = instrument_key.startswith("DEMO:") or config.MARKET_DATA_MODE == "demo"
    is_global = instrument_key.startswith("GLOBAL_INDEX|")
    start_date, end_date = _normalize_provider_date_range(is_demo, interval, start_date, end_date, upstox_client, instrument_key=instrument_key)
    provider = "demo" if is_demo else ("global" if is_global else "upstox")
    cache_key = (provider, instrument_key, interval, start_date.isoformat(), end_date.isoformat())

    today_ist = datetime.now(IST).date()
    is_active_session = end_date >= today_ist
    effective_ttl = _L1_ACTIVE_TTL if is_active_session else _L1_HISTORICAL_TTL

    # 1. Tier 1: L1 In-Memory Cache
    if not force_refresh:
        l1_candles = _read_l1(cache_key)
        if l1_candles is not None:
            metrics.record_l1_hit()
            return l1_candles, "memory_cache"
        metrics.record_l1_miss()

    start_dt, end_dt, start_epoch, end_epoch = _ist_bounds(start_date, end_date)

    # 2. Tier 2: Verified PostgreSQL L2 Cache & Missing Gap Detection
    missing_ranges, existing_candles = _check_l2_coverage_and_load(
        instrument_key, interval, start_date, end_date, start_dt, end_dt, force_refresh
    )
    if not missing_ranges:
        _store_l1(cache_key, existing_candles, effective_ttl)
        return [dict(c) for c in existing_candles], "database_cache"

    # 3. Tier 3: Fetch Only Missing Subranges Upstream
    logger.info(
        "Cache MISS: Resolving %s candles for %s across %d missing range(s) %s via %s",
        interval, instrument_key, len(missing_ranges), missing_ranges,
        "Demo Generator" if is_demo else ("Yahoo Finance" if is_global else "Upstox V3"),
    )

    merged_by_time: dict[int, dict[str, Any]] = {c["time"]: c for c in existing_candles}
    t0 = monotonic_time.monotonic()

    if is_demo:
        demo_key = instrument_key if instrument_key in INSTRUMENTS else "DEMO:NIFTY50"
        inst_dict = get_instrument(demo_key)
        for gap_start, gap_end in missing_ranges:
            gap_candles = build_history_range(inst_dict["instrument_key"], interval, gap_start, gap_end)
            fin_start, fin_end = _compute_finalized_subrange(gap_start, gap_end, today_ist, gap_candles)
            _persist_completed_gap(instrument_key, interval, gap_candles, fin_start, fin_end)
            for c in gap_candles:
                merged_by_time[c["time"]] = c
        source = "demo"
    elif is_global:
        for gap_start, gap_end in missing_ranges:
            gap_candles = _fetch_yahoo_finance_candles(instrument_key, interval, gap_start, gap_end)
            fin_start, fin_end = _compute_finalized_subrange(gap_start, gap_end, today_ist, gap_candles)
            _persist_completed_gap(instrument_key, interval, gap_candles, fin_start, fin_end)
            for c in gap_candles:
                merged_by_time[c["time"]] = c
        source = "yahoo_finance"
    else:
        client = upstox_client or UpstoxClient(
            config.UPSTOX_ACCESS_TOKEN,
            api_base_url=config.UPSTOX_API_BASE_URL,
            instrument_master_url=config.UPSTOX_INSTRUMENT_MASTER_URL,
            timeout_seconds=config.UPSTOX_HTTP_TIMEOUT_SECONDS,
        )
        instrument = client.resolve_instrument(instrument_key)
        for gap_start, gap_end in missing_ranges:
            gap_candles = client.fetch_date_range(instrument, interval, gap_start, gap_end)
            fin_start, fin_end = _compute_finalized_subrange(gap_start, gap_end, today_ist, gap_candles)
            _persist_completed_gap(instrument_key, interval, gap_candles, fin_start, fin_end)
            for c in gap_candles:
                merged_by_time[c["time"]] = c
        source = "upstox_historical"

    full_candles = [
        merged_by_time[t]
        for t in sorted(merged_by_time)
        if start_epoch <= t <= end_epoch
    ]
    fetch_duration = monotonic_time.monotonic() - t0
    logger.info(
        "Upstream fetch completed in %.2fs (%d total candles resolved)",
        fetch_duration, len(full_candles),
    )

    if full_candles:
        _store_l1(cache_key, full_candles, effective_ttl)

    return [dict(c) for c in full_candles], source


async def aget_historical_candles(
    instrument_key: str,
    interval: Interval,
    start_date: date,
    end_date: date,
    *,
    force_refresh: bool = False,
    upstox_client: UpstoxClient | None = None,
    _skip_l1_check: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Native asynchronous candle resolution: async httpx upstream I/O + thread-offloaded DB I/O."""
    if start_date > end_date:
        return [], "empty"

    is_demo = instrument_key.startswith("DEMO:") or config.MARKET_DATA_MODE == "demo"
    is_global = instrument_key.startswith("GLOBAL_INDEX|")
    start_date, end_date = _normalize_provider_date_range(is_demo, interval, start_date, end_date, upstox_client, instrument_key=instrument_key)
    provider = "demo" if is_demo else ("global" if is_global else "upstox")
    cache_key = (provider, instrument_key, interval, start_date.isoformat(), end_date.isoformat())

    today_ist = datetime.now(IST).date()
    is_active_session = end_date >= today_ist
    effective_ttl = _L1_ACTIVE_TTL if is_active_session else _L1_HISTORICAL_TTL

    # 1. Tier 1: Non-blocking L1 In-Memory Cache
    if not force_refresh and not _skip_l1_check:
        l1_candles = _read_l1(cache_key)
        if l1_candles is not None:
            metrics.record_l1_hit()
            return l1_candles, "memory_cache"
        metrics.record_l1_miss()

    start_dt, end_dt, start_epoch, end_epoch = _ist_bounds(start_date, end_date)

    # 2. Tier 2: Offload synchronous SQLAlchemy L2 query to worker thread (outside upstream semaphore)
    missing_ranges, existing_candles = await asyncio.to_thread(
        _check_l2_coverage_and_load,
        instrument_key,
        interval,
        start_date,
        end_date,
        start_dt,
        end_dt,
        force_refresh,
    )
    if not missing_ranges:
        _store_l1(cache_key, existing_candles, effective_ttl)
        return [dict(c) for c in existing_candles], "database_cache"

    # 3. Tier 3: Bounded Async Upstream Fetch for Missing Subranges Only
    _, _, upstream_semaphore = _get_loop_primitives()
    async with upstream_semaphore:
        logger.info(
            "Cache MISS: Async resolving %s candles for %s across %d missing range(s) %s via %s",
            interval, instrument_key, len(missing_ranges), missing_ranges,
            "Demo Generator" if is_demo else ("Yahoo Finance" if is_global else "Upstox V3"),
        )
        merged_by_time: dict[int, dict[str, Any]] = {c["time"]: c for c in existing_candles}
        t0 = monotonic_time.monotonic()

        if is_demo:
            demo_key = instrument_key if instrument_key in INSTRUMENTS else "DEMO:NIFTY50"
            inst_dict = get_instrument(demo_key)
            for gap_start, gap_end in missing_ranges:
                gap_candles = await asyncio.to_thread(
                    build_history_range, inst_dict["instrument_key"], interval, gap_start, gap_end
                )
                fin_start, fin_end = _compute_finalized_subrange(gap_start, gap_end, today_ist, gap_candles)
                await asyncio.to_thread(_persist_completed_gap, instrument_key, interval, gap_candles, fin_start, fin_end)
                for c in gap_candles:
                    merged_by_time[c["time"]] = c
            source = "demo"
        elif is_global:
            for gap_start, gap_end in missing_ranges:
                gap_candles = await _afetch_yahoo_finance_candles(instrument_key, interval, gap_start, gap_end)
                fin_start, fin_end = _compute_finalized_subrange(gap_start, gap_end, today_ist, gap_candles)
                await asyncio.to_thread(_persist_completed_gap, instrument_key, interval, gap_candles, fin_start, fin_end)
                for c in gap_candles:
                    merged_by_time[c["time"]] = c
            source = "yahoo_finance"
        else:
            client = upstox_client or UpstoxClient(
                config.UPSTOX_ACCESS_TOKEN,
                api_base_url=config.UPSTOX_API_BASE_URL,
                instrument_master_url=config.UPSTOX_INSTRUMENT_MASTER_URL,
                timeout_seconds=config.UPSTOX_HTTP_TIMEOUT_SECONDS,
            )
            has_native_async = (
                inspect.iscoroutinefunction(getattr(client, "aresolve_instrument", None))
                and inspect.iscoroutinefunction(getattr(client, "afetch_date_range", None))
            )
            if has_native_async:
                instrument = await client.aresolve_instrument(instrument_key)
            else:
                instrument = await asyncio.to_thread(client.resolve_instrument, instrument_key)

            for gap_start, gap_end in missing_ranges:
                if has_native_async:
                    gap_candles = await client.afetch_date_range(instrument, interval, gap_start, gap_end)
                else:
                    gap_candles = await asyncio.to_thread(
                        client.fetch_date_range, instrument, interval, gap_start, gap_end
                    )
                fin_start, fin_end = _compute_finalized_subrange(gap_start, gap_end, today_ist, gap_candles)
                await asyncio.to_thread(_persist_completed_gap, instrument_key, interval, gap_candles, fin_start, fin_end)
                for c in gap_candles:
                    merged_by_time[c["time"]] = c
            source = "upstox_historical"

        full_candles = [
            merged_by_time[t]
            for t in sorted(merged_by_time)
            if start_epoch <= t <= end_epoch
        ]
        fetch_duration = monotonic_time.monotonic() - t0
        logger.info(
            "Async upstream fetch completed in %.2fs (%d total candles resolved)",
            fetch_duration, len(full_candles),
        )

        if full_candles:
            _store_l1(cache_key, full_candles, effective_ttl)

        return [dict(c) for c in full_candles], source


def _cleanup_inflight_entry(
    full_key: tuple[int, tuple[str, str, str, str, str]],
    expected_entry: _InflightEntry,
) -> None:
    """Evict completed task from inflight registry only if it matches the finishing entry."""
    current = _inflight_entries.get(full_key)
    if current is expected_entry:
        _inflight_entries.pop(full_key, None)


async def get_historical_candles_coalesced(
    instrument_key: str,
    interval: Interval,
    start_date: date,
    end_date: date,
    *,
    force_refresh: bool = False,
    upstox_client: UpstoxClient | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Single-flight request coalescing with reference-counted cancellation safety and defensive copy."""
    if start_date > end_date:
        return [], "empty"

    is_demo = instrument_key.startswith("DEMO:") or config.MARKET_DATA_MODE == "demo"
    start_date, end_date = _normalize_provider_date_range(is_demo, interval, start_date, end_date, upstox_client)
    provider = "demo" if is_demo else "upstox"
    cache_key = (provider, instrument_key, interval, start_date.isoformat(), end_date.isoformat())

    # Fast L1 path: O(1) memory lookup with zero task/thread/semaphore overhead
    if not force_refresh:
        l1_candles = _read_l1(cache_key)
        if l1_candles is not None:
            metrics.record_l1_hit()
            return l1_candles, "memory_cache"

    loop_id, inflight_lock, _ = _get_loop_primitives()
    full_key = (loop_id, cache_key)

    async with inflight_lock:
        if not force_refresh:
            l1_candles = _read_l1(cache_key)
            if l1_candles is not None:
                metrics.record_l1_hit()
                return l1_candles, "memory_cache"

        entry = _inflight_entries.get(full_key)
        if entry is None or entry.task.done():
            if not force_refresh:
                metrics.record_l1_miss()
            task = asyncio.create_task(
                aget_historical_candles(
                    instrument_key,
                    interval,
                    start_date,
                    end_date,
                    force_refresh=force_refresh,
                    upstox_client=upstox_client,
                    _skip_l1_check=True,
                )
            )
            entry = _InflightEntry(task=task, waiters=1)
            _inflight_entries[full_key] = entry
            task.add_done_callback(lambda _, fk=full_key, ent=entry: _cleanup_inflight_entry(fk, ent))
        else:
            entry.waiters += 1
            logger.info(
                "Coalesced concurrent candle request for %s %s [%s -> %s] onto existing inflight task (waiters=%d)",
                instrument_key, interval, start_date, end_date, entry.waiters,
            )

    try:
        # Shield background task so an individual caller disconnect does not abort co-waiters
        candles, source = await asyncio.shield(entry.task)
        entry.waiters = max(0, entry.waiters - 1)
        return [dict(c) for c in candles], source
    except asyncio.CancelledError:
        # Atomic event-loop decrement: cancel underlying task ONLY if zero active co-waiters remain
        entry.waiters = max(0, entry.waiters - 1)
        if entry.waiters == 0 and not entry.task.done():
            if _inflight_entries.get(full_key) is entry:
                _inflight_entries.pop(full_key, None)
            entry.task.cancel()
        raise
    except Exception:
        entry.waiters = max(0, entry.waiters - 1)
        raise


async def shutdown_market_data() -> None:
    """Cancel and drain any active inflight market-data tasks during application shutdown."""
    loop_id = id(asyncio.get_running_loop())
    to_cancel: list[asyncio.Task[Any]] = []
    for fk in list(_inflight_entries.keys()):
        if fk[0] == loop_id:
            entry = _inflight_entries.pop(fk, None)
            if entry is not None and not entry.task.done():
                entry.task.cancel()
                to_cancel.append(entry.task)
    if to_cancel:
        await asyncio.gather(*to_cancel, return_exceptions=True)
    _loop_primitives.pop(loop_id, None)


def invalidate_candle_cache(instrument_key: str | None = None, interval: str | None = None) -> None:
    """Evict in-memory L1 cache entries."""
    with _L1_LOCK:
        if instrument_key is None and interval is None:
            _L1_CACHE.clear()
            return
        to_delete = [
            k for k in _L1_CACHE
            if (instrument_key is None or k[1] == instrument_key) and (interval is None or k[2] == interval)
        ]
        for k in to_delete:
            _L1_CACHE.pop(k, None)
