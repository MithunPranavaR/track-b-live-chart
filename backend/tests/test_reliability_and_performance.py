from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.providers.rate_limiter import RateLimitExceededError, UpstoxRateLimiter
from app.providers.upstox import UpstoxClient, UpstoxProviderError
from app.schemas.market import BacktestConfig, InstrumentOut
from app.services.backtester import run_backtest_simulation
from app.services.market_data import (
    get_historical_candles,
    get_historical_candles_coalesced,
    invalidate_candle_cache,
)
from app.services.strategies import get_strategy_engine
from app.storage.database import (
    CandleCacheRangeRecord,
    CandleRecord,
    SessionLocal,
    _run_schema_migrations,
    engine,
    get_cached_candles,
    get_strategy,
    is_candle_range_cached,
    record_cached_candle_range,
    verify_database_schema,
)


@pytest.fixture(autouse=True)
def clean_env():
    invalidate_candle_cache()
    yield
    invalidate_candle_cache()


# -----------------------------------------------------------------------------
# 1. Multi-Window API Rate Limiter Tests
# -----------------------------------------------------------------------------

def test_rate_limiter_multi_window_enforcement() -> None:
    # 2 per second, 4 per minute, 6 per 30 minutes
    limiter = UpstoxRateLimiter(max_per_second=2, max_per_minute=4, max_per_30_min=6)

    # First 2 should be granted immediately
    assert limiter.acquire(timeout=1.0) == 0.0
    assert limiter.acquire(timeout=1.0) == 0.0

    # 3rd request in same second should require wait > 0
    wait_time = limiter.acquire(timeout=2.0)
    assert wait_time > 0.0

    stats = limiter.get_stats()
    assert stats["total_requests"] == 3
    assert stats["max_1s"] == 2
    assert stats["max_1m"] == 4


def test_rate_limiter_timeout_exceeded() -> None:
    limiter = UpstoxRateLimiter(max_per_second=1, max_per_minute=1, max_per_30_min=1)
    limiter.acquire(timeout=1.0)

    # Next call should timeout if timeout is smaller than required delay
    with pytest.raises(RateLimitExceededError) as exc_info:
        limiter.acquire(timeout=0.01)
    assert exc_info.value.retry_after > 0.0


def test_rate_limiter_429_backoff_and_retry_after() -> None:
    limiter = UpstoxRateLimiter()

    # Record 429 with Retry-After: 2
    duration = limiter.record_429(retry_after=2.0)
    assert duration == 2.0
    assert limiter.cooldown_remaining > 0.0

    # Record 429 without Retry-After (exponential backoff with jitter)
    duration_auto = limiter.record_429()
    assert duration_auto >= 1.0


def test_upstox_client_429_bounded_retries() -> None:
    attempts = 0

    def mock_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"status": "error", "message": "UDAPI10005"})
        return httpx.Response(200, json={"status": "success", "data": {"candles": []}})

    client = UpstoxClient(
        "test_token",
        api_base_url="https://api.test",
        transport=httpx.MockTransport(mock_handler),
        rate_limiter=UpstoxRateLimiter(max_retries=3),
    )

    # Should retry and succeed on attempt 3
    resp = client._get("https://api.test/v3/candles", auth=True)
    assert resp.status_code == 200
    assert attempts == 3


def test_upstox_client_429_exhausted_retries() -> None:
    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"status": "error"})

    client = UpstoxClient(
        "test_token",
        api_base_url="https://api.test",
        transport=httpx.MockTransport(mock_handler),
        rate_limiter=UpstoxRateLimiter(max_retries=2),
    )

    with pytest.raises(UpstoxProviderError) as exc_info:
        client._get("https://api.test/v3/candles", auth=True)
    assert exc_info.value.status_code == 429
    assert "rate limit reached" in exc_info.value.detail.lower()


# -----------------------------------------------------------------------------
# 2. Database Migrations & Index Verification Tests
# -----------------------------------------------------------------------------

def test_database_schema_and_index_verification() -> None:
    # Run migration explicitly
    _run_schema_migrations(engine)

    schema_info = verify_database_schema(engine)
    assert schema_info["tables"]["chart_candles"] is True
    assert schema_info["tables"]["candle_cache_ranges"] is True
    assert schema_info["indexes"]["ix_chart_candles_lookup"]["exists"] is True
    assert schema_info["indexes"]["ix_chart_candles_lookup"]["is_correct"] is True


# -----------------------------------------------------------------------------
# 3. Cache Correctness: Active vs Finalized Sessions & Range Merging
# -----------------------------------------------------------------------------

def test_active_session_short_ttl_and_no_permanent_range() -> None:
    test_key = "NSE_INDEX|TEST_ACTIVE_TTL"
    test_interval = "5m"
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()

    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    mock_client = MagicMock()
    mock_inst = InstrumentOut(
        instrument_key=test_key, symbol="TEST", name="Test", exchange="NSE",
        segment="INDEX", demo_only=False, has_meaningful_volume=False,
    )
    mock_client.resolve_instrument.return_value = mock_inst
    mock_client.fetch_date_range.return_value = [
        {"time": int(datetime.now(timezone.utc).timestamp()), "open": 100.0, "high": 105.0, "low": 99.0, "close": 102.0, "volume": None}
    ]

    # Fetch active day (today)
    candles, source = get_historical_candles(
        test_key, test_interval, today - timedelta(days=1), today, upstox_client=mock_client,
    )
    assert len(candles) == 1

    # Active session must NOT be permanently marked in candle_cache_ranges
    assert is_candle_range_cached(test_key, test_interval, today - timedelta(days=1), today) is False

    # Cleanup
    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()


def test_overlapping_and_adjacent_range_merging() -> None:
    test_key = "NSE_INDEX|TEST_MERGE"
    test_interval = "15m"

    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    # Range 1: Jan 1 to Jan 10
    record_cached_candle_range(test_key, test_interval, date(2025, 1, 1), date(2025, 1, 10), 100)
    assert is_candle_range_cached(test_key, test_interval, date(2025, 1, 1), date(2025, 1, 10)) is True
    assert is_candle_range_cached(test_key, test_interval, date(2025, 1, 1), date(2025, 1, 20)) is False

    # Range 2: Jan 11 to Jan 20 (adjacent) -> should merge into Jan 1 to Jan 20
    record_cached_candle_range(test_key, test_interval, date(2025, 1, 11), date(2025, 1, 20), 100)
    assert is_candle_range_cached(test_key, test_interval, date(2025, 1, 1), date(2025, 1, 20)) is True

    # Range 3: Jan 15 to Jan 31 (overlapping) -> should merge into Jan 1 to Jan 31
    record_cached_candle_range(test_key, test_interval, date(2025, 1, 15), date(2025, 1, 31), 100)
    assert is_candle_range_cached(test_key, test_interval, date(2025, 1, 5), date(2025, 1, 28)) is True

    # Cleanup
    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.commit()


# -----------------------------------------------------------------------------
# 4. Single-Flight Coalescing, Cancellation Safety & Data Immutability
# -----------------------------------------------------------------------------

@pytest.mark.anyio
async def test_single_flight_caller_cancellation_safety() -> None:
    test_key = "DEMO:CANCEL_SAFETY"
    test_interval = "15m"
    start_d = date(2026, 10, 1)
    end_d = date(2026, 10, 5)

    # Launch Caller 1 and cancel it quickly
    caller1_task = asyncio.create_task(
        get_historical_candles_coalesced(test_key, test_interval, start_d, end_d)
    )
    # Launch Caller 2 concurrently for same key
    caller2_task = asyncio.create_task(
        get_historical_candles_coalesced(test_key, test_interval, start_d, end_d)
    )

    # Cancel Caller 1 immediately
    caller1_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller1_task

    # Caller 2 MUST still complete successfully!
    res2 = await caller2_task
    assert len(res2[0]) > 0
    assert res2[1] in ("demo", "memory_cache", "database_cache")


@pytest.mark.anyio
async def test_shared_candle_data_mutation_safety() -> None:
    test_key = "DEMO:NIFTY50"
    test_interval = "15m"
    start_d = date(2026, 10, 1)
    end_d = date(2026, 10, 5)

    # Call 1
    candles1, _ = await get_historical_candles_coalesced(test_key, test_interval, start_d, end_d)
    original_close = candles1[0]["close"]

    # Mutate caller 1's copy
    candles1[0]["close"] = 999999.99
    candles1[0]["mutated_field"] = "polluted"

    # Call 2
    candles2, _ = await get_historical_candles_coalesced(test_key, test_interval, start_d, end_d)

    # Call 2 must NOT have the mutation
    assert candles2[0]["close"] == original_close
    assert "mutated_field" not in candles2[0]


# -----------------------------------------------------------------------------
# 5. Parallel Backtest Consistency
# -----------------------------------------------------------------------------

def test_backtest_output_consistency_with_cached_data() -> None:
    strat = get_strategy("strat_orb_baseline")
    assert strat is not None

    cfg = BacktestConfig(initial_capital=1000000.0, sizing_value=1.0)
    candles, _ = get_historical_candles("DEMO:NIFTY50", "15m", date(2026, 10, 1), date(2026, 10, 20))
    eng = get_strategy_engine(strat["strategy_type"], strat["parameters"])

    # Run 1
    res1 = run_backtest_simulation(
        strategy=eng,
        strategy_id=strat["id"],
        strategy_name=strat["name"],
        strategy_version=strat["version"],
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 20),
        candles=candles,
        config=cfg,
    )

    # Run 2 on fresh defensive copies
    eng2 = get_strategy_engine(strat["strategy_type"], strat["parameters"])
    res2 = run_backtest_simulation(
        strategy=eng2,
        strategy_id=strat["id"],
        strategy_name=strat["name"],
        strategy_version=strat["version"],
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 20),
        candles=[dict(c) for c in candles],
        config=cfg,
    )

    # Results must be strictly identical
    assert res1.metrics.net_pnl == res2.metrics.net_pnl
    assert res1.metrics.total_trades == res2.metrics.total_trades
    assert res1.metrics.win_rate_pct == res2.metrics.win_rate_pct
    assert res1.metrics.profit_factor == res2.metrics.profit_factor
    assert len(res1.trades) == len(res2.trades)


# -----------------------------------------------------------------------------
# 6. Audit Item 2: Versioned Migrations & Misconfigured Index Detection/Repair
# -----------------------------------------------------------------------------

def test_versioned_migrations_and_full_schema_verification() -> None:
    _run_schema_migrations(engine)
    schema_info = verify_database_schema(engine)

    assert schema_info["healthy"] is True
    applied_versions = schema_info["migrations"]["applied_versions"]
    assert {1, 2, 3, 4}.issubset(set(applied_versions))
    assert applied_versions == list(range(1, max(applied_versions) + 1))
    assert schema_info["column_mismatches"] == {}
    assert schema_info["constraints"]["uq_chart_candle_key_interval_time"] is True
    assert schema_info["constraints"]["uq_candle_cache_ranges_key_int_dates"] is True
    for idx_name in ("ix_chart_candles_lookup", "ix_candle_cache_ranges_lookup"):
        idx = schema_info["indexes"][idx_name]
        assert idx["exists"] is True
        assert idx["is_correct"] is True
        assert idx["is_valid"] is True
        assert idx["issues"] == []


def test_schema_verification_detects_and_repairs_wrong_index_definitions() -> None:
    from sqlalchemy import func, select, text

    with SessionLocal() as s:
        before_rows = int(s.scalar(select(func.count()).select_from(CandleCacheRangeRecord)) or 0)

    is_pg = engine.dialect.name == "postgresql"
    try:
        # 1. Wrong column list / missing columns
        if is_pg:
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text("DROP INDEX CONCURRENTLY IF EXISTS ix_candle_cache_ranges_lookup"))
                conn.execute(
                    text("CREATE INDEX CONCURRENTLY ix_candle_cache_ranges_lookup ON candle_cache_ranges (instrument_key, start_date)")
                )
        else:
            with engine.begin() as conn:
                conn.execute(text("DROP INDEX IF EXISTS ix_candle_cache_ranges_lookup"))
                conn.execute(
                    text("CREATE INDEX ix_candle_cache_ranges_lookup ON candle_cache_ranges (instrument_key, start_date)")
                )

        bad_cols_report = verify_database_schema(engine)["indexes"]["ix_candle_cache_ranges_lookup"]
        assert bad_cols_report["exists"] is True
        assert bad_cols_report["is_correct"] is False
        assert any("columns_mismatch" in issue for issue in bad_cols_report["issues"])

        if is_pg:
            # 2. Wrong sort order (DESC on end_date instead of ASC)
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text("DROP INDEX CONCURRENTLY IF EXISTS ix_candle_cache_ranges_lookup"))
                conn.execute(
                    text(
                        'CREATE INDEX CONCURRENTLY ix_candle_cache_ranges_lookup '
                        'ON candle_cache_ranges (instrument_key, "interval", start_date, end_date DESC)'
                    )
                )
            bad_dir_report = verify_database_schema(engine)["indexes"]["ix_candle_cache_ranges_lookup"]
            assert bad_dir_report["exists"] is True
            assert bad_dir_report["is_correct"] is False
            assert any("sort_order_mismatch" in issue for issue in bad_dir_report["issues"])

            # 3. Partial index predicate (WHERE candle_count > 0)
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text("DROP INDEX CONCURRENTLY IF EXISTS ix_candle_cache_ranges_lookup"))
                conn.execute(
                    text(
                        'CREATE INDEX CONCURRENTLY ix_candle_cache_ranges_lookup '
                        'ON candle_cache_ranges (instrument_key, "interval", start_date, end_date) '
                        "WHERE candle_count > 0"
                    )
                )
            bad_partial_report = verify_database_schema(engine)["indexes"]["ix_candle_cache_ranges_lookup"]
            assert bad_partial_report["exists"] is True
            assert bad_partial_report["is_correct"] is False
            assert any("unexpected_partial_predicate" in issue for issue in bad_partial_report["issues"])
    finally:
        # Repair automatically via non-blocking migration
        _run_schema_migrations(engine)

    repaired = verify_database_schema(engine)["indexes"]["ix_candle_cache_ranges_lookup"]
    assert repaired["exists"] is True
    assert repaired["is_correct"] is True
    assert repaired["issues"] == []

    with SessionLocal() as s:
        after_rows = int(s.scalar(select(func.count()).select_from(CandleCacheRangeRecord)) or 0)
    assert after_rows == before_rows


# -----------------------------------------------------------------------------
# 7. Audit Item 3: Cache Completeness (Failed Chunks, Partial Data, Overlaps)
# -----------------------------------------------------------------------------

class _AsyncHandlerTransport(httpx.AsyncBaseTransport):
    def __init__(self, handler):
        self._handler = handler

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._handler(request)


@pytest.mark.anyio
async def test_failed_second_chunk_never_caches_partial_range_and_recovers(monkeypatch) -> None:
    from app import config
    from app.services.market_data import aget_historical_candles

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")

    test_key = "NSE_INDEX|TEST_CHUNK_FAIL"
    test_interval = "5m"  # 30-day max chunk size -> 45-day window splits into 2 chunks
    start_d = date(2025, 1, 1)
    end_d = date(2025, 2, 14)

    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    fail_second_chunk = True
    upstream_calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal upstream_calls
        upstream_calls += 1
        url_str = str(request.url)
        if url_str.endswith("/2025-01-01"):
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"candles": [["2025-01-02T09:15:00+05:30", 24000.0, 24050.0, 23980.0, 24020.0, 0]]},
                },
            )
        if fail_second_chunk:
            # Previously 422 was silently converted into [] in _fetch_chunk!
            return httpx.Response(422, json={"status": "error", "errors": [{"message": "Chunk failure"}]})
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {"candles": [["2025-02-03T09:15:00+05:30", 24100.0, 24150.0, 24080.0, 24120.0, 0]]},
            },
        )

    client = UpstoxClient(
        "test_token",
        api_base_url="https://api.test",
        transport=_AsyncHandlerTransport(handler),
        rate_limiter=UpstoxRateLimiter(max_retries=1),
    )
    inst = InstrumentOut(
        instrument_key=test_key, symbol="TEST", name="Test", exchange="NSE",
        segment="INDEX", demo_only=False, has_meaningful_volume=False,
    )
    async def _aresolve(_k: str) -> InstrumentOut:
        return inst

    client.aresolve_instrument = _aresolve  # type: ignore[method-assign]

    try:
        with pytest.raises(UpstoxProviderError) as exc_info:
            await aget_historical_candles(test_key, test_interval, start_d, end_d, upstox_client=client)
        assert exc_info.value.status_code == 422
        assert upstream_calls == 2  # Chunk 1 succeeded (200), Chunk 2 failed (422)

        # Neither the full range nor the partial first chunk may be marked complete
        assert is_candle_range_cached(test_key, test_interval, start_d, end_d) is False
        assert is_candle_range_cached(test_key, test_interval, date(2025, 1, 1), date(2025, 1, 31)) is False
        cached_rows = get_cached_candles(
            test_key, test_interval,
            datetime(2025, 1, 1, tzinfo=timezone.utc),
            datetime(2025, 2, 15, tzinfo=timezone.utc),
        )
        assert cached_rows == []

        # Recovery: chunk 2 succeeds on retry
        fail_second_chunk = False
        upstream_calls = 0
        candles, source = await aget_historical_candles(test_key, test_interval, start_d, end_d, upstox_client=client)
        assert source == "upstox_historical"
        assert len(candles) == 2
        assert upstream_calls == 2
        assert is_candle_range_cached(test_key, test_interval, start_d, end_d) is True

        # Subsequent call hits cache with zero upstream calls
        invalidate_candle_cache(test_key, test_interval)  # clear L1 to force L2 verification
        upstream_calls = 0
        candles_l2, source_l2 = await aget_historical_candles(test_key, test_interval, start_d, end_d, upstox_client=client)
        assert source_l2 == "database_cache"
        assert len(candles_l2) == 2
        assert upstream_calls == 0
    finally:
        await client.aclose()
        with SessionLocal() as s:
            s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
            s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
            s.commit()


@pytest.mark.anyio
async def test_malformed_payload_rejected_while_holiday_empty_list_not_fabricated(monkeypatch) -> None:
    from app import config
    from app.services.market_data import aget_historical_candles

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")

    test_key = "NSE_INDEX|TEST_HOLIDAY_PAYLOAD"
    test_interval = "15m"
    holiday_d = date(2025, 1, 26)  # Republic Day / Sunday

    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    mode = "malformed"

    async def handler(request: httpx.Request) -> httpx.Response:
        if mode == "malformed":
            # Missing "candles" list -> must NOT be interpreted as 0-candle holiday
            return httpx.Response(200, json={"status": "success", "data": {}})
        return httpx.Response(200, json={"status": "success", "data": {"candles": []}})

    client = UpstoxClient(
        "test_token",
        api_base_url="https://api.test",
        transport=_AsyncHandlerTransport(handler),
        rate_limiter=UpstoxRateLimiter(max_retries=1),
    )
    inst = InstrumentOut(
        instrument_key=test_key, symbol="TEST", name="Test", exchange="NSE",
        segment="INDEX", demo_only=False, has_meaningful_volume=False,
    )
    async def _aresolve(_k: str) -> InstrumentOut:
        return inst

    client.aresolve_instrument = _aresolve  # type: ignore[method-assign]

    try:
        with pytest.raises(UpstoxProviderError) as exc_info:
            await aget_historical_candles(test_key, test_interval, holiday_d, holiday_d, upstox_client=client)
        assert exc_info.value.status_code == 502
        assert is_candle_range_cached(test_key, test_interval, holiday_d, holiday_d) is False

        # Genuine empty holiday/weekend list -> 0 fabricated candles, range recorded cleanly
        mode = "valid_empty"
        candles, source = await aget_historical_candles(test_key, test_interval, holiday_d, holiday_d, upstox_client=client)
        assert candles == []
        assert source == "upstox_historical"
        assert is_candle_range_cached(test_key, test_interval, holiday_d, holiday_d) is True
    finally:
        await client.aclose()
        with SessionLocal() as s:
            s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
            s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
            s.commit()


@pytest.mark.anyio
async def test_partial_rows_and_unfetched_weekday_gap_resolved_accurately(monkeypatch) -> None:
    from app import config
    from app.services.market_data import aget_historical_candles
    from app.storage.database import get_missing_candle_ranges, save_candles_and_record_range, upsert_candles

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")

    test_key = "NSE_INDEX|TEST_GAP_RESOLUTION"
    test_interval = "15m"
    mon, tue, wed, thu, fri = (
        date(2025, 2, 3),
        date(2025, 2, 4),
        date(2025, 2, 5),
        date(2025, 2, 6),
        date(2025, 2, 7),
    )

    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    def _bar_for(d: date, price: float) -> dict:
        ts = int(datetime(d.year, d.month, d.day, 3, 45, tzinfo=timezone.utc).timestamp())
        return {"time": ts, "open": price, "high": price + 10.0, "low": price - 10.0, "close": price + 5.0, "volume": None}

    try:
        # 1. Insert unverified single-day chart_candles rows for Mon, Tue, Thu, Fri (80% of weekdays, missing Wed).
        # Must NOT be promoted to complete cache coverage without candle_cache_ranges proof!
        upsert_candles(test_key, test_interval, [_bar_for(d, 23000.0 + i * 10) for i, d in enumerate((mon, tue, thu, fri))])
        assert is_candle_range_cached(test_key, test_interval, mon, fri) is False

        # 2. Record [Mon..Tue] and [Thu..Fri] as verified ranges.
        # Strict 1-day adjacency MUST NOT bridge across unfetched Wednesday!
        save_candles_and_record_range(test_key, test_interval, [_bar_for(mon, 23000.0), _bar_for(tue, 23010.0)], mon, tue)
        save_candles_and_record_range(test_key, test_interval, [_bar_for(thu, 23020.0), _bar_for(fri, 23030.0)], thu, fri)

        missing = get_missing_candle_ranges(test_key, test_interval, mon, fri)
        assert missing == [(wed, wed)]

        # 3. Fetching [Mon..Fri] must request ONLY the missing Wednesday gap upstream
        fetched_ranges: list[tuple[date, date]] = []

        async def fake_afetch_date_range(inst, interval, s_d, e_d):
            fetched_ranges.append((s_d, e_d))
            return [_bar_for(wed, 23500.0)]

        mock_client = MagicMock()
        mock_inst = InstrumentOut(
            instrument_key=test_key, symbol="TEST", name="Test", exchange="NSE",
            segment="INDEX", demo_only=False, has_meaningful_volume=False,
        )
        async def _aresolve_gap(_k: str) -> InstrumentOut:
            return mock_inst

        mock_client.aresolve_instrument = _aresolve_gap
        mock_client.afetch_date_range = fake_afetch_date_range

        candles, source = await aget_historical_candles(test_key, test_interval, mon, fri, upstox_client=mock_client)
        assert fetched_ranges == [(wed, wed)]
        assert len(candles) == 5
        assert source == "upstox_historical"
        assert is_candle_range_cached(test_key, test_interval, mon, fri) is True
    finally:
        with SessionLocal() as s:
            s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
            s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
            s.commit()


def test_overlapping_range_deduplicated_candle_count_and_stale_eviction() -> None:
    from sqlalchemy import select
    from app.storage.database import save_candles_and_record_range

    test_key = "NSE_INDEX|TEST_OVERLAP_COUNT"
    test_interval = "15m"
    d1, d2, d3, d4 = date(2025, 3, 3), date(2025, 3, 4), date(2025, 3, 5), date(2025, 3, 6)

    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    def _bar(d: date) -> dict:
        ts = int(datetime(d.year, d.month, d.day, 3, 45, tzinfo=timezone.utc).timestamp())
        return {"time": ts, "open": 100.0, "high": 105.0, "low": 95.0, "close": 102.0, "volume": None}

    try:
        # Save [d1..d3] (3 candles) then overlapping [d2..d4] (3 candles, sharing d2 and d3 -> 4 unique total)
        save_candles_and_record_range(test_key, test_interval, [_bar(d1), _bar(d2), _bar(d3)], d1, d3)
        save_candles_and_record_range(test_key, test_interval, [_bar(d2), _bar(d3), _bar(d4)], d2, d4)

        with SessionLocal() as s:
            recs = list(s.scalars(select(CandleCacheRangeRecord).filter_by(instrument_key=test_key)).all())
            assert len(recs) == 1
            assert recs[0].start_date == d1
            assert recs[0].end_date == d4
            assert recs[0].candle_count == 4  # Exact deduplicated count, not 3 + 3 = 6

        assert is_candle_range_cached(test_key, test_interval, d1, d4) is True

        # Delete 1 underlying candle row -> stale range record must be evicted automatically
        with SessionLocal() as s:
            first_row = s.scalars(select(CandleRecord).filter_by(instrument_key=test_key)).first()
            assert first_row is not None
            s.delete(first_row)
            s.commit()

        assert is_candle_range_cached(test_key, test_interval, d1, d4) is False
    finally:
        with SessionLocal() as s:
            s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
            s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
            s.commit()


# -----------------------------------------------------------------------------
# 8. Audit Item 4: True Async Execution, Last-Waiter Cancellation & Shutdown
# -----------------------------------------------------------------------------

@pytest.mark.anyio
async def test_async_upstox_client_non_blocking_and_cancellation_cleanup(monkeypatch) -> None:
    from app import config
    from app.services.market_data import shutdown_market_data

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    cancel_keys = ("NSE_INDEX|TEST_ASYNC_CANCEL", "NSE_INDEX|TEST_ASYNC_SHUTDOWN")
    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter(CandleCacheRangeRecord.instrument_key.in_(cancel_keys)).delete(synchronize_session=False)
        s.query(CandleRecord).filter(CandleRecord.instrument_key.in_(cancel_keys)).delete(synchronize_session=False)
        s.commit()

    heartbeat_ticks = 0
    transport_cancelled = False

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        nonlocal transport_cancelled
        try:
            await asyncio.sleep(0.12)
            return httpx.Response(200, json={"status": "success", "data": {"candles": []}})
        except asyncio.CancelledError:
            transport_cancelled = True
            raise

    client = UpstoxClient(
        "test_token",
        api_base_url="https://api.test",
        transport=_AsyncHandlerTransport(slow_handler),
        rate_limiter=UpstoxRateLimiter(max_retries=1),
    )

    async def heartbeat() -> None:
        nonlocal heartbeat_ticks
        for _ in range(6):
            await asyncio.sleep(0.015)
            heartbeat_ticks += 1

    try:
        resp, _ = await asyncio.gather(client._aget("https://api.test/v3/candles", auth=True), heartbeat())
        assert resp.status_code == 200
        # Proves event loop continued ticking freely while HTTP request awaited response
        assert heartbeat_ticks >= 4

        # Now test sole-waiter cancellation cancels underlying transport task promptly
        very_slow_started = asyncio.Event()

        async def very_slow_fetch(inst, interval, s_d, e_d):
            nonlocal transport_cancelled
            very_slow_started.set()
            try:
                await asyncio.sleep(5.0)
                return []
            except asyncio.CancelledError:
                transport_cancelled = True
                raise

        mock_client = MagicMock()
        mock_inst = InstrumentOut(
            instrument_key="NSE_INDEX|TEST_ASYNC_CANCEL", symbol="TEST", name="Test",
            exchange="NSE", segment="INDEX", demo_only=False, has_meaningful_volume=False,
        )
        async def _aresolve_cancel(_k: str) -> InstrumentOut:
            return mock_inst

        mock_client.aresolve_instrument = _aresolve_cancel
        mock_client.afetch_date_range = very_slow_fetch

        transport_cancelled = False
        task = asyncio.create_task(
            get_historical_candles_coalesced(
                "NSE_INDEX|TEST_ASYNC_CANCEL", "15m", date(2024, 6, 3), date(2024, 6, 5), upstox_client=mock_client,
            )
        )
        await asyncio.wait_for(very_slow_started.wait(), timeout=1.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.02)
        assert transport_cancelled is True

        # Also verify shutdown_market_data cancels active background fetches cleanly
        very_slow_started.clear()
        transport_cancelled = False
        bg_task = asyncio.create_task(
            get_historical_candles_coalesced(
                "NSE_INDEX|TEST_ASYNC_SHUTDOWN", "15m", date(2024, 6, 3), date(2024, 6, 5), upstox_client=mock_client,
            )
        )
        await asyncio.wait_for(very_slow_started.wait(), timeout=1.0)
        await shutdown_market_data()
        with pytest.raises(asyncio.CancelledError):
            await bg_task
        assert transport_cancelled is True
    finally:
        await client.aclose()
        with SessionLocal() as s:
            s.query(CandleCacheRangeRecord).filter(CandleCacheRangeRecord.instrument_key.in_(cancel_keys)).delete(synchronize_session=False)
            s.query(CandleRecord).filter(CandleRecord.instrument_key.in_(cancel_keys)).delete(synchronize_session=False)
            s.commit()


# -----------------------------------------------------------------------------
# 9. Audit Item 5: PostgreSQL Connection Pool Under Controlled Concurrency
# -----------------------------------------------------------------------------

@pytest.mark.anyio
async def test_connection_pool_bounded_concurrency_no_leaks(monkeypatch) -> None:
    from app import config
    from app.main import app
    from app.storage.database import BacktestRunRecord, get_pool_status

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "demo")

    pool_before = get_pool_status(engine)
    if engine.dialect.name == "postgresql":
        assert pool_before["pool_class"] == "QueuePool"
        assert pool_before["pool_size"] == config.DB_POOL_SIZE
        assert pool_before["max_overflow"] == config.DB_MAX_OVERFLOW

    batch_payload = {
        "strategy_ids": ["strat_orb_baseline", "strat_india_orb_pdh_pdl", "strat_ema_trend_pullback"],
        "instrument_key": "DEMO:NIFTY50",
        "timeframe": "15m",
        "start_date": "2026-10-01",
        "end_date": "2026-10-09",
        "config": {
            "initial_capital": 1000000.0,
            "sizing_type": "risk_pct",
            "sizing_value": 1.0,
            "execution_model": "synthetic_index",
        },
    }

    created_run_ids: list[str] = []
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            # Fire 6 concurrent batch requests x 3 strategies = 18 simultaneous strategy runs (> 8 worker cap)
            responses = await asyncio.gather(*(ac.post("/api/backtest/parallel", json=batch_payload) for _ in range(6)))

        for resp in responses:
            assert resp.status_code == 200
            runs = resp.json()
            assert len(runs) == 3
            created_run_ids.extend(r["id"] for r in runs)

        pool_after = get_pool_status(engine)
        assert pool_after.get("checked_out", 0) == 0
    finally:
        if created_run_ids:
            with SessionLocal.begin() as s:
                s.query(BacktestRunRecord).filter(BacktestRunRecord.id.in_(created_run_ids)).delete(synchronize_session=False)


# -----------------------------------------------------------------------------
# 10. Audit Item 7: Diagnostics Endpoint Access Control & Sanitization
# -----------------------------------------------------------------------------

def test_diagnostics_security_loopback_proxy_prod_and_admin_token(monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from app import config
    from app.main import app

    diag_paths = ("/api/diagnostics/metrics", "/api/diagnostics/schema", "/api/diagnostics/rate-limiter")

    with TestClient(app) as tc:
        # A. Local development loopback (default test environment, no proxy headers) -> 200 OK
        monkeypatch.setattr(config, "APP_ENV", "development")
        monkeypatch.setattr(config, "DIAGNOSTICS_ENABLED", True)
        monkeypatch.setattr(config, "DIAGNOSTICS_ADMIN_TOKEN", "")
        for p in diag_paths:
            res = tc.get(p)
            assert res.status_code == 200
            raw = res.text.lower()
            assert "upstox_access_token" not in raw
            assert "postgresql+psycopg://" not in raw
            assert "password" not in raw

        # B. External reverse-proxy header without admin token -> 403 Forbidden
        for p in diag_paths:
            assert tc.get(p, headers={"X-Forwarded-For": "203.0.113.42"}).status_code == 403
            assert tc.get(p, headers={"Forwarded": "for=198.51.100.12;proto=https"}).status_code == 403

        # C. Explicitly disabled diagnostics -> 403 Forbidden even on loopback
        monkeypatch.setattr(config, "DIAGNOSTICS_ENABLED", False)
        for p in diag_paths:
            assert tc.get(p).status_code == 403

        # D. Production environment without admin token -> 403 Forbidden
        monkeypatch.setattr(config, "APP_ENV", "production")
        monkeypatch.setattr(config, "DIAGNOSTICS_ENABLED", True)
        monkeypatch.setattr(config, "DIAGNOSTICS_ADMIN_TOKEN", "")
        for p in diag_paths:
            assert tc.get(p).status_code == 403

        # E. Production environment WITH admin token ->
        #    explicitly verify missing token (401), wrong token (401), disabled diagnostics (403),
        #    and valid token (200) from BOTH loopback AND PROXIED external requests (X-Forwarded-For & Forwarded).
        monkeypatch.setattr(config, "DIAGNOSTICS_ADMIN_TOKEN", "admin-diag-secret-token")
        proxied_variants = (
            {"X-Forwarded-For": "203.0.113.42"},
            {"Forwarded": "for=198.51.100.12;proto=https"},
            {"X-Forwarded-For": "203.0.113.42", "Forwarded": "for=198.51.100.12;proto=https"},
        )
        for p in diag_paths:
            # Loopback missing / wrong token -> 401
            assert tc.get(p).status_code == 401
            assert tc.get(p, headers={"X-Diagnostics-Token": "wrong-token"}).status_code == 401

            # Proxied external requests: missing -> 401, wrong -> 401, valid -> 200
            for proxy_hdrs in proxied_variants:
                assert tc.get(p, headers=dict(proxy_hdrs)).status_code == 401
                assert tc.get(p, headers={**proxy_hdrs, "X-Diagnostics-Token": "wrong-token"}).status_code == 401
                ok_res = tc.get(p, headers={**proxy_hdrs, "X-Diagnostics-Token": "admin-diag-secret-token"})
                assert ok_res.status_code == 200

        # F. Explicitly disabled diagnostics -> 403 even from proxied external request WITH valid admin token
        monkeypatch.setattr(config, "DIAGNOSTICS_ENABLED", False)
        for p in diag_paths:
            for proxy_hdrs in proxied_variants:
                assert tc.get(p, headers={**proxy_hdrs, "X-Diagnostics-Token": "admin-diag-secret-token"}).status_code == 403

        # G. Verify DIAGNOSTICS_ADMIN_TOKEN NEVER opens non-diagnostics /api/* routes to proxied external requests
        monkeypatch.setattr(config, "DIAGNOSTICS_ENABLED", True)
        assert tc.get(
            "/api/evolution/health",
            headers={"X-Forwarded-For": "203.0.113.42", "X-Diagnostics-Token": "admin-diag-secret-token"},
        ).status_code == 403


# -----------------------------------------------------------------------------
# 11. Multi-Year Bulk Upsert (>65,535 PG Params) & Session Coverage Transparency
# -----------------------------------------------------------------------------

def test_bulk_upsert_exceeding_65535_pg_bind_params_succeeds_atomically() -> None:
    from sqlalchemy import select
    from app.storage.database import save_candles_and_record_range

    test_key = "NSE_INDEX|TEST_BULK_PG_65K_LIMIT"
    test_interval = "5m"
    base_ts = int(datetime(2024, 1, 2, 3, 45, tzinfo=timezone.utc).timestamp())

    # 10,500 rows * 8 columns = 84,000 bind parameters (> PostgreSQL's 65,535 wire-protocol limit)
    # plus an intentional duplicate timestamp to verify in-batch deduplication.
    candles = [
        {
            "time": base_ts + i * 300,
            "open": 22000.0 + (i % 50),
            "high": 22020.0 + (i % 50),
            "low": 21990.0 + (i % 50),
            "close": 22010.0 + (i % 50),
            "volume": None,
        }
        for i in range(10500)
    ]
    candles.append({**candles[0], "close": 22015.0})

    start_d = datetime.fromtimestamp(candles[0]["time"], tz=timezone.utc).date()
    end_d = datetime.fromtimestamp(candles[-2]["time"], tz=timezone.utc).date()

    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    try:
        written = save_candles_and_record_range(test_key, test_interval, candles, start_d, end_d)
        assert written == 10500
        assert is_candle_range_cached(test_key, test_interval, start_d, end_d) is True
        with SessionLocal() as s:
            rec = s.scalar(
                select(CandleCacheRangeRecord).where(
                    CandleCacheRangeRecord.instrument_key == test_key,
                    CandleCacheRangeRecord.interval == test_interval,
                )
            )
            assert rec is not None
            assert rec.candle_count == 10500
    finally:
        with SessionLocal() as s:
            s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
            s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
            s.commit()


def test_pre_archive_empty_prefix_not_marked_cached_and_backtest_tracks_session_coverage() -> None:
    from app.services.market_data import _compute_finalized_subrange

    first_2022_ts = int(datetime(2022, 1, 3, 3, 45, tzinfo=timezone.utc).timestamp())
    sample_bars = [
        {"time": first_2022_ts, "open": 17387.0, "high": 17410.0, "low": 17380.0, "close": 17405.0, "volume": None}
    ]

    # Pre-archive prefix (2021-10-01 -> 2022-01-03 = 94 days empty prefix) clamps fin_start to 2022-01-03
    fin_s, fin_e = _compute_finalized_subrange(
        date(2021, 10, 1), date(2025, 2, 2), date(2026, 11, 1), sample_bars
    )
    assert fin_s == date(2022, 1, 3)
    assert fin_e == date(2025, 2, 2)

    # Normal weekend/holiday prefix (e.g. Saturday 2022-01-01 -> Monday 2022-01-03 = 2 days) preserves gap_start
    fin_s_wknd, _ = _compute_finalized_subrange(
        date(2022, 1, 1), date(2022, 1, 31), date(2026, 11, 1), sample_bars
    )
    assert fin_s_wknd == date(2022, 1, 1)

    # Backtest config_snapshot records exact evaluated session coverage
    strat = get_strategy("strat_orb_baseline")
    assert strat is not None
    candles, _ = get_historical_candles("DEMO:NIFTY50", "15m", date(2026, 10, 1), date(2026, 10, 20))
    eng = get_strategy_engine(strat["strategy_type"], strat["parameters"])
    res = run_backtest_simulation(
        strategy=eng,
        strategy_id=strat["id"],
        strategy_name=strat["name"],
        strategy_version=strat["version"],
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 20),
        candles=candles,
        config=BacktestConfig(),
    )
    assert res.config_snapshot["evaluated_sessions_count"] == 14
    assert res.config_snapshot["evaluated_candles_count"] == len(candles)
    assert res.config_snapshot["actual_start_date"] == "2026-10-01"
    assert res.config_snapshot["actual_end_date"] == "2026-10-20"


def test_india_orb_lookahead_safeguard_and_range_candles_support() -> None:
    """IndiaOrbPdhPdlStrategy must reject >15m bars without range_candles and execute causally with 15m range_candles."""
    from app.services.strategies import IndiaOrbPdhPdlStrategy

    candles_30m, _ = get_historical_candles("DEMO:NIFTY50", "30m", date(2026, 10, 1), date(2026, 10, 20))
    candles_15m, _ = get_historical_candles("DEMO:NIFTY50", "15m", date(2026, 10, 1), date(2026, 10, 20))

    strat_no_range = IndiaOrbPdhPdlStrategy()
    sigs_blocked = strat_no_range.generate_signals(candles_30m, symbol="NIFTY 50")
    assert len(sigs_blocked) == 0
    assert any(s.reason == "TIMEFRAME_EXCEEDS_ORB_WINDOW" for s in strat_no_range.skipped_setups)

    strat_with_range = IndiaOrbPdhPdlStrategy()
    sigs_valid = strat_with_range.generate_signals(candles_30m, symbol="NIFTY 50", range_candles=candles_15m)
    assert not any(s.reason == "TIMEFRAME_EXCEEDS_ORB_WINDOW" for s in strat_with_range.skipped_setups)
    assert len(sigs_valid) > 0


def test_parallel_30m_and_1h_orb_range_candles_and_clean_timeframe_labels() -> None:
    """30m and 1h parallel runs must auto-supply 15m range_candles (including 1h -> 30m) and keep MTF labels clean."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.storage.database import BacktestRunRecord, get_backtest_run, list_backtest_runs

    strategy_ids = [
        "strat_orb_baseline",
        "strat_orb_version1",
        "strat_india_orb_pdh_pdl",
        "strat_orb_version2",
    ]
    created_run_ids: list[str] = []

    try:
        with TestClient(app) as tc:
            # 1. 30m parallel batch (ORB v0.2: 30m -> 15m; single-TF strategies: pure 30m with 15m range_candles)
            resp_30m = tc.post(
                "/api/backtest/parallel",
                json={
                    "strategy_ids": strategy_ids,
                    "instrument_key": "DEMO:NIFTY50",
                    "timeframe": "30m",
                    "start_date": "2026-10-01",
                    "end_date": "2026-10-29",
                    "parameters_override": {"entry_timeframe": "15m"},
                },
            )
            assert resp_30m.status_code == 200
            runs_30m = resp_30m.json()
            assert len(runs_30m) == 4
            created_run_ids.extend(r["id"] for r in runs_30m)

            for r in runs_30m:
                reasons = r.get("rejection_breakdown") or {}
                assert "TIMEFRAME_EXCEEDS_ORB_WINDOW" not in reasons, f"{r['strategy_id']} had ORB window skip on 30m"
                if r["strategy_id"] == "strat_orb_version2":
                    assert r["timeframe"] == "15m"
                    assert r["setup_timeframe"] == "30m"
                    assert r["confirmation_timeframe"] == "15m"
                else:
                    assert r["timeframe"] == "30m"
                    assert r["setup_timeframe"] is None
                    assert r["confirmation_timeframe"] is None

            # 2. 1h parallel batch with entry_timeframe="30m" (regression for 1h -> 30m 100%-skipped bug)
            resp_1h = tc.post(
                "/api/backtest/parallel",
                json={
                    "strategy_ids": strategy_ids,
                    "instrument_key": "DEMO:NIFTY50",
                    "timeframe": "1h",
                    "start_date": "2026-10-01",
                    "end_date": "2026-10-29",
                    "parameters_override": {"entry_timeframe": "30m"},
                },
            )
            assert resp_1h.status_code == 200
            runs_1h = resp_1h.json()
            assert len(runs_1h) == 4
            created_run_ids.extend(r["id"] for r in runs_1h)

            for r in runs_1h:
                reasons = r.get("rejection_breakdown") or {}
                assert "TIMEFRAME_EXCEEDS_ORB_WINDOW" not in reasons, f"{r['strategy_id']} had ORB window skip on 1h"
                if r["strategy_id"] == "strat_orb_version2":
                    assert r["timeframe"] == "30m"
                    assert r["setup_timeframe"] == "1h"
                    assert r["confirmation_timeframe"] == "30m"
                    assert r["htf_setups_count"] > 0
                else:
                    assert r["timeframe"] == "1h"
                    assert r["setup_timeframe"] is None
                    assert r["confirmation_timeframe"] is None

            # 3. Verify list_backtest_runs and get_backtest_run preserve MTF timeframes and clean single-TF labels
            summaries = {s["id"]: s for s in list_backtest_runs(limit=50)}
            v2_1h_id = next(r["id"] for r in runs_1h if r["strategy_id"] == "strat_orb_version2")
            v1_1h_id = next(r["id"] for r in runs_1h if r["strategy_id"] == "strat_orb_version1")

            assert summaries[v2_1h_id]["setup_timeframe"] == "1h"
            assert summaries[v2_1h_id]["confirmation_timeframe"] == "30m"
            assert summaries[v1_1h_id]["setup_timeframe"] is None
            assert summaries[v1_1h_id]["confirmation_timeframe"] is None

            loaded_v2 = get_backtest_run(v2_1h_id)
            assert loaded_v2 is not None
            assert loaded_v2["setup_timeframe"] == "1h"
            assert loaded_v2["confirmation_timeframe"] == "30m"
    finally:
        if created_run_ids:
            with SessionLocal() as s:
                for rid in created_run_ids:
                    rec = s.get(BacktestRunRecord, rid)
                    if rec is not None:
                        s.delete(rec)
                s.commit()


def test_pre_2022_archive_clamping_and_effective_backtest_start_date() -> None:
    """Pre-2022 Upstox intraday requests clamp to 2022-01-01 and record effective start_date on BacktestRunOut."""
    from app.services.market_data import _normalize_provider_date_range

    # Live Upstox intraday clamps start_date < 2022-01-01 to 2022-01-01
    s_date, e_date = _normalize_provider_date_range(
        is_demo=False,
        interval="15m",
        start_date=date(2015, 10, 1),
        end_date=date(2026, 11, 1),
        upstox_client=None,
    )
    assert s_date == date(2022, 1, 1)
    assert e_date == date(2026, 11, 1)

    # 1d daily history is NOT clamped pre-2022
    s_1d, _ = _normalize_provider_date_range(
        is_demo=False,
        interval="1d",
        start_date=date(2015, 10, 1),
        end_date=date(2026, 11, 1),
        upstox_client=None,
    )
    assert s_1d == date(2015, 10, 1)

    # Intraday request ending strictly before 2022-01-01 raises 422 UpstoxProviderError
    with pytest.raises(UpstoxProviderError) as exc_info:
        _normalize_provider_date_range(
            is_demo=False,
            interval="15m",
            start_date=date(2019, 1, 1),
            end_date=date(2021, 12, 31),
            upstox_client=None,
        )
    assert exc_info.value.status_code == 422

    # Backtest simulation records effective start_date when archive starts years after requested start_date
    strat = get_strategy("strat_orb_baseline")
    assert strat is not None
    candles, _ = get_historical_candles("DEMO:NIFTY50", "15m", date(2026, 10, 1), date(2026, 10, 20))
    eng = get_strategy_engine(strat["strategy_type"], strat["parameters"])
    res = run_backtest_simulation(
        strategy=eng,
        strategy_id=strat["id"],
        strategy_name=strat["name"],
        strategy_version=strat["version"],
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2015, 10, 1),
        end_date=date(2026, 10, 20),
        candles=candles,
        config=BacktestConfig(),
    )
    assert res.start_date == date(2026, 10, 1)
    assert res.config_snapshot["requested_start_date"] == "2015-10-01"
    assert res.config_snapshot["actual_start_date"] == "2026-10-01"




