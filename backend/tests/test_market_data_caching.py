from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.providers.upstox import UpstoxClient, _add_calendar_months, _build_date_chunks
from app.schemas.market import InstrumentOut
from app.services.market_data import (
    get_historical_candles,
    get_historical_candles_coalesced,
    invalidate_candle_cache,
)
from app.storage.database import (
    CandleCacheRangeRecord,
    CandleRecord,
    SessionLocal,
    is_candle_range_cached,
    record_cached_candle_range,
    upsert_candles,
)


@pytest.fixture(autouse=True)
def clean_cache():
    invalidate_candle_cache()
    yield
    invalidate_candle_cache()


def test_chunking_logic_for_intervals() -> None:
    client = UpstoxClient("dummy_token")
    mock_inst = InstrumentOut(
        instrument_key="NSE_INDEX|TEST_CHUNK",
        symbol="NIFTY 50",
        name="Nifty 50",
        exchange="NSE",
        segment="INDEX",
        demo_only=False,
        has_meaningful_volume=False,
    )

    recorded_chunks: list[tuple[date, date]] = []

    def mock_fetch_chunk(inst, interval, c_from, c_to):
        recorded_chunks.append((c_from, c_to))
        return []

    client._fetch_chunk = mock_fetch_chunk  # type: ignore

    # Test 1d: 1 year (2025-01-01 to 2025-12-31) should be 1 chunk (max_months=120)
    client.fetch_date_range(mock_inst, "1d", date(2025, 1, 1), date(2025, 12, 31))
    assert len(recorded_chunks) == 1
    assert recorded_chunks[0] == (date(2025, 1, 1), date(2025, 12, 31))

    # Test 30m: 1 year should be 4 quarterly chunks (max_months=3)
    recorded_chunks.clear()
    client.fetch_date_range(mock_inst, "30m", date(2025, 1, 1), date(2025, 12, 31))
    assert len(recorded_chunks) == 4

    # Test 5m: 60 days should be 2 calendar-month chunks (max_months=1)
    recorded_chunks.clear()
    client.fetch_date_range(mock_inst, "5m", date(2025, 1, 1), date(2025, 3, 1))
    assert len(recorded_chunks) == 2

    # Regression for February & multi-year ranges (2021-10-01 -> 2026-11-01):
    # Every chunk must stay within Upstox V3 calendar-month bounds and cover [start, end] contiguously.
    feb_chunks = _build_date_chunks("15m", date(2023, 2, 23), date(2023, 4, 5))
    assert feb_chunks[0] == (date(2023, 2, 23), date(2023, 3, 23))
    assert feb_chunks[1] == (date(2023, 3, 24), date(2023, 4, 5))

    eom_non_leap = _build_date_chunks("5m", date(2023, 1, 31), date(2023, 3, 15))
    assert eom_non_leap[0] == (date(2023, 1, 31), date(2023, 2, 28))
    assert eom_non_leap[1] == (date(2023, 3, 1), date(2023, 3, 15))

    eom_leap = _build_date_chunks("5m", date(2024, 1, 31), date(2024, 3, 15))
    assert eom_leap[0] == (date(2024, 1, 31), date(2024, 2, 29))
    assert eom_leap[1] == (date(2024, 3, 1), date(2024, 3, 15))

    for interval, max_months in (("5m", 1), ("15m", 1), ("30m", 3), ("1h", 3), ("1d", 120)):
        chunks = _build_date_chunks(interval, date(2021, 10, 1), date(2026, 11, 1))
        assert chunks[0][0] == date(2021, 10, 1)
        assert chunks[-1][1] == date(2026, 11, 1)
        for idx, (c_from, c_to) in enumerate(chunks):
            assert c_from <= c_to
            assert c_to <= _add_calendar_months(c_from, max_months)
            if idx > 0:
                assert c_from == chunks[idx - 1][1] + timedelta(days=1)


def test_database_first_caching_and_persistence() -> None:
    test_key = "NSE_INDEX|TEST_CACHE_UNIT"
    test_interval = "15m"
    start_d = date(2025, 5, 1)
    end_d = date(2025, 5, 15)

    # Clean any preexisting range and candles for test key
    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    mock_client = MagicMock()
    mock_inst = InstrumentOut(
        instrument_key=test_key,
        symbol="TEST",
        name="Test",
        exchange="NSE",
        segment="INDEX",
        demo_only=False,
        has_meaningful_volume=False,
    )
    mock_client.resolve_instrument.return_value = mock_inst
    sample_candles = [
        {
            "time": int(datetime(2025, 5, day, 10, 0, tzinfo=timezone.utc).timestamp()),
            "open": 24000.0,
            "high": 24100.0,
            "low": 23900.0,
            "close": 24050.0,
            "volume": None,
        }
        for day in range(1, 16)
    ]
    mock_client.fetch_date_range.return_value = sample_candles

    # First call: Cache miss -> calls mock_client.fetch_date_range
    candles_1, source_1 = get_historical_candles(
        test_key, test_interval, start_d, end_d, upstox_client=mock_client,
    )
    assert source_1 == "upstox_historical"
    assert len(candles_1) == 15
    assert mock_client.fetch_date_range.call_count == 1

    # Second call (with L1 cleared): Cache hit -> loads from PostgreSQL, 0 provider calls!
    invalidate_candle_cache()
    candles_2, source_2 = get_historical_candles(
        test_key, test_interval, start_d, end_d, upstox_client=mock_client,
    )
    assert source_2 == "database_cache"
    assert len(candles_2) == 15
    assert mock_client.fetch_date_range.call_count == 1  # Still 1! Never called again!

    # Cleanup
    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()


@pytest.mark.anyio
async def test_concurrent_request_coalescing() -> None:
    test_key = "DEMO:COALESCE_TEST"
    test_interval = "5m"
    start_d = date(2026, 10, 1)
    end_d = date(2026, 10, 10)

    # Launch 5 concurrent calls simultaneously
    tasks = [
        get_historical_candles_coalesced(test_key, test_interval, start_d, end_d)
        for _ in range(5)
    ]
    results = await asyncio.gather(*tasks)

    assert len(results) == 5
    # All tasks should have received identical candles
    lens = [len(r[0]) for r in results]
    assert len(set(lens)) == 1
    assert lens[0] > 0
