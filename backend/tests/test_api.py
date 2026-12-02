from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
import pytest

from app.main import app
from app.services.demo_data import build_history, validate_candles
from app.storage.database import CandleRecord, SessionLocal, engine, ping_database, upsert_candles


@pytest.fixture
def client(monkeypatch):
    """Run demo-contract tests in demo mode regardless of a developer's .env.

    The real local .env may intentionally select Upstox. Demo contract tests must
    isolate that setting; dedicated Upstox tests below explicitly opt into it.
    """
    from app import config

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "demo")
    with TestClient(app) as test_client:
        yield test_client


def test_health_is_explicitly_demo_and_has_no_secret_fields(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "demo"
    assert "token" not in str(payload).lower()
    assert "broker feed" in payload["note"]


def test_instruments_are_demo_aliases_not_broker_keys(client: TestClient) -> None:
    response = client.get("/api/instruments")
    assert response.status_code == 200
    instruments = response.json()
    assert instruments
    assert all(item["demo_only"] for item in instruments)
    assert instruments[0]["instrument_key"] == "DEMO:NIFTY50"
    assert instruments[0]["has_meaningful_volume"] is False


def test_history_is_sorted_valid_and_uses_epoch_seconds_at_ist_open(client: TestClient) -> None:
    response = client.get("/api/chart/history", params={"instrument_key": "DEMO:NIFTY50", "interval": "1m", "session_date": "2026-10-14"})
    assert response.status_code == 200
    result = response.json()
    assert result["demo_only"] is True
    assert result["source"] == "synthetic_fixture"
    assert result["candle_count"] == 375
    candles = result["candles"]
    validate_candles(candles)
    # Timestamp is fixed at 09:15 in Asia/Kolkata (offset +05:30).
    assert candles[0]["time"] == int(datetime(2026, 10, 14, 3, 45, tzinfo=timezone.utc).timestamp())
    assert candles[0]["volume"] is None


def test_interval_aggregation_does_not_duplicate_times() -> None:
    for interval, expected in (("3m", 125), ("5m", 75), ("15m", 25), ("30m", 13)):
        candles = build_history("DEMO:NIFTY50", interval, date(2026, 10, 14))
        assert len(candles) == expected
        validate_candles(candles)


def test_levels_are_explicitly_illustrative_and_include_opening_range(client: TestClient) -> None:
    response = client.get("/api/chart/levels", params={"instrument_key": "DEMO:NIFTY50", "session_date": "2026-10-14"})
    assert response.status_code == 200
    result = response.json()
    assert result["demo_only"] is True
    assert {item["id"] for item in result["levels"]} == {"pdh", "pdl", "prev-close", "pwh", "pwl", "orh", "orl"}
    assert all("Synthetic" in item["basis"] for item in result["levels"])
    assert result["opening_range_state"] == "complete"
    history = build_history("DEMO:NIFTY50", "1m", date(2026, 10, 14))
    opening = history[:15]  # first 15 interval-start timestamps are 09:15–09:29 IST
    by_id = {item["id"]: item for item in result["levels"]}
    assert by_id["orh"]["price"] == max(item["high"] for item in opening)
    assert by_id["orl"]["price"] == min(item["low"] for item in opening)


def test_unknown_instrument_and_weekend_fail_truthfully(client: TestClient) -> None:
    assert client.get("/api/chart/history", params={"instrument_key": "NSE_INDEX|Nifty 50"}).status_code == 404
    assert client.get("/api/chart/history", params={"session_date": "2026-10-17"}).status_code == 422


def test_demo_persistence_upsert_is_idempotent_when_database_is_available() -> None:
    if engine is None:
        pytest.skip("PostgreSQL driver is unavailable")
    try:
        ping_database()
    except SQLAlchemyError:
        pytest.skip("Database is not available in this environment")
    candles = build_history("DEMO:RELIANCE", "3m", date(2026, 10, 14))
    upsert_candles("DEMO:RELIANCE", "3m", candles)
    upsert_candles("DEMO:RELIANCE", "3m", candles)
    with SessionLocal() as session:
        count = session.scalar(
            select(func.count()).select_from(CandleRecord).where(
                CandleRecord.instrument_key == "DEMO:RELIANCE",
                CandleRecord.interval == "3m",
            )
        )
    assert count == len(candles)


def test_upstox_mode_returns_provider_data_without_demo_levels(monkeypatch) -> None:
    from app import config, main
    from app.schemas.market import InstrumentOut

    instrument = InstrumentOut(
        instrument_key="NSE_INDEX|KEY-FROM-MASTER", symbol="NIFTY 50", name="Nifty 50",
        exchange="NSE", segment="INDEX", demo_only=False, has_meaningful_volume=False,
    )

    class FakeUpstox:
        configured = True

        def list_instruments(self):
            return [instrument]

        def resolve_instrument(self, key):
            if key != instrument.instrument_key:
                raise ValueError("unexpected key")
            return instrument

        def fetch_history(self, selected, interval, requested_date):
            return date(2026, 10, 14), "upstox_historical", [
                {"time": 1791949500, "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": None}
            ], None

    fake = FakeUpstox()
    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    monkeypatch.setattr(main, "upstox_client", fake)
    with TestClient(app) as test_client:
        instrument_response = test_client.get("/api/instruments")
        history_response = test_client.get("/api/chart/history", params={"instrument_key": instrument.instrument_key, "interval": "1m"})
        levels_response = test_client.get("/api/chart/levels", params={"instrument_key": instrument.instrument_key})
    assert instrument_response.status_code == 200
    assert instrument_response.json()[0]["demo_only"] is False
    assert history_response.status_code == 200
    history = history_response.json()
    assert history["source"] == "upstox_historical"
    assert history["demo_only"] is False
    assert history["candles"][0]["volume"] is None
    assert levels_response.status_code == 200
    assert levels_response.json()["levels"] == []
    assert levels_response.json()["demo_only"] is False


def test_upstox_health_schema_accepts_upstox_mode(monkeypatch) -> None:
    from app import config, main

    class FakeUpstox:
        configured = True

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    monkeypatch.setattr(main, "upstox_client", FakeUpstox())
    monkeypatch.setattr(main, "initialize_database", lambda: None)
    monkeypatch.setattr(main, "ping_database", lambda: True)

    with TestClient(app) as test_client:
        response = test_client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "upstox"
    assert payload["provider_configured"] is True
    assert "token" not in str(payload).lower()


def test_parallel_batch_backtest_endpoint(client: TestClient) -> None:
    strats_res = client.get("/api/strategies")
    assert strats_res.status_code == 200
    strat_ids = [s["id"] for s in strats_res.json()]
    assert "strat_orb_baseline" in strat_ids

    batch_req = {
        "strategy_ids": ["strat_orb_baseline", "strat_india_orb_pdh_pdl"],
        "instrument_key": "DEMO:NIFTY50",
        "timeframe": "15m",
        "start_date": "2026-10-01",
        "end_date": "2026-10-20",
        "config": {
            "initial_capital": 1000000.0,
            "sizing_type": "risk_pct",
            "sizing_value": 1.0,
            "execution_model": "synthetic_index",
        },
        "parameters_override": {
            "risk_reward_ratio": 2.0,
        },
    }
    response = client.post("/api/backtest/parallel", json=batch_req)
    assert response.status_code == 200
    runs = response.json()
    assert len(runs) == 2
    assert runs[0]["strategy_id"] == "strat_orb_baseline"
    assert runs[1]["strategy_id"] == "strat_india_orb_pdh_pdl"
    assert "raw_breakout_candidates_count" in runs[0]["metrics"]
    assert "rejection_breakdown" in runs[0]["metrics"]
    for run in runs:
        assert run["timeframe"] == "15m"
        assert run["config_snapshot"]["timeframe"] == "15m"


def test_upstox_chart_history_range_days_handles_database_and_memory_cache_sources(monkeypatch) -> None:
    from app import config, main
    from app.schemas.market import InstrumentOut
    from app.services.market_data import invalidate_candle_cache
    from app.storage.database import CandleCacheRangeRecord

    test_key = "NSE_INDEX|TEST_RANGE_DAYS_CACHE_SRC"
    instrument = InstrumentOut(
        instrument_key=test_key,
        symbol="NIFTY 50",
        name="Nifty 50",
        exchange="NSE",
        segment="INDEX",
        demo_only=False,
        has_meaningful_volume=False,
    )
    bar_ts = int(datetime(2025, 2, 6, 3, 45, tzinfo=timezone.utc).timestamp())

    class FakeRangeUpstox:
        configured = True

        def list_instruments(self):
            return [instrument]

        def resolve_instrument(self, key):
            assert key == test_key
            return instrument

        def fetch_date_range(self, selected, interval, s_date, e_date):
            return [{"time": bar_ts, "open": 23500.0, "high": 23520.0, "low": 23490.0, "close": 23510.0, "volume": None}]

        def _fetch_date(self, selected, interval, d):
            return [{"time": bar_ts, "open": 23400.0, "high": 23450.0, "low": 23380.0, "close": 23425.0, "volume": None}], "upstox_historical"

    invalidate_candle_cache(test_key)
    with SessionLocal() as s:
        s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
        s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
        s.commit()

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    monkeypatch.setattr(main, "upstox_client", FakeRangeUpstox())

    try:
        with TestClient(app) as tc:
            params = {
                "instrument_key": test_key,
                "interval": "5m",
                "session_date": "2025-02-07",
                "range_days": 2,
            }
            # 1. Cold fetch -> upstox_historical
            r_cold = tc.get("/api/chart/history", params=params)
            assert r_cold.status_code == 200
            assert r_cold.json()["source"] == "upstox_historical"

            # 2. Warm L1 hit -> memory_cache (previously raised Pydantic ValidationError 500)
            r_l1 = tc.get("/api/chart/history", params=params)
            assert r_l1.status_code == 200
            assert r_l1.json()["source"] == "memory_cache"

            # 3. Evict L1 -> Warm PostgreSQL L2 hit -> database_cache (exact user traceback case)
            invalidate_candle_cache(test_key)
            r_l2 = tc.get("/api/chart/history", params=params)
            assert r_l2.status_code == 200
            assert r_l2.json()["source"] == "database_cache"
            assert r_l2.json()["candle_count"] == 1
    finally:
        invalidate_candle_cache(test_key)
        with SessionLocal() as s:
            s.query(CandleCacheRangeRecord).filter_by(instrument_key=test_key).delete()
            s.query(CandleRecord).filter_by(instrument_key=test_key).delete()
            s.commit()


def test_parallel_backtest_maps_upstox_provider_error_and_cancels_sibling_fetch(monkeypatch) -> None:
    import asyncio
    from app import config, main
    from app.providers.upstox import UpstoxProviderError
    from app.schemas.market import InstrumentOut

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")

    class FakeResolveUpstox:
        configured = True

        async def aresolve_instrument(self, key: str) -> InstrumentOut:
            return InstrumentOut(
                instrument_key=key,
                symbol="NIFTY 50",
                name="Nifty 50",
                exchange="NSE",
                segment="INDEX",
                demo_only=False,
                has_meaningful_volume=False,
            )

        async def aclose(self) -> None:
            return None

        def close(self) -> None:
            return None

    sibling_cancelled = False

    async def fake_coalesced(instrument_key, interval, start_date, end_date, *, upstox_client=None):
        nonlocal sibling_cancelled
        if interval == "15m":
            await asyncio.sleep(0.01)
            raise UpstoxProviderError(
                422,
                "Upstox rejected the request (HTTP 400, UDAPI1148: Invalid date range). Check the instrument and date range.",
            )
        try:
            await asyncio.sleep(5.0)
            return [], "upstox_historical"
        except asyncio.CancelledError:
            sibling_cancelled = True
            raise

    monkeypatch.setattr(main, "upstox_client", FakeResolveUpstox())
    monkeypatch.setattr(main, "get_historical_candles_coalesced", fake_coalesced)

    with TestClient(app) as tc:
        resp = tc.post(
            "/api/backtest/parallel",
            json={
                "strategy_ids": ["strat_orb_baseline", "strat_orb_version2"],
                "instrument_key": "NSE_INDEX|Nifty 50",
                "timeframe": "15m",
                "start_date": "2021-10-01",
                "end_date": "2026-11-01",
            },
        )
        assert resp.status_code == 422
        assert "UDAPI1148" in resp.json()["detail"]
        assert sibling_cancelled is True


def test_upstox_lookup_cached_instrument_resolves_symbol_fallback() -> None:
    from app.providers.upstox import UpstoxClient, UpstoxProviderError
    from app.schemas.market import InstrumentOut

    client_obj = UpstoxClient(access_token="")
    reliance = InstrumentOut(
        instrument_key="NSE_EQ|INE002A01018",
        symbol="RELIANCE",
        name="Reliance Industries Ltd",
        exchange="NSE",
        segment="EQUITY",
        demo_only=False,
        has_meaningful_volume=True,
    )
    client_obj._instruments_cache = [reliance]
    assert client_obj._lookup_cached_instrument("NSE_EQ|RELIANCE") == reliance
    assert client_obj._lookup_cached_instrument("NSE_EQ|INE002A01018") == reliance
    with pytest.raises(UpstoxProviderError):
        client_obj._lookup_cached_instrument("NSE_EQ|UNKNOWN")


def test_chart_history_daily_weekly_start_end_and_corporate_actions(monkeypatch) -> None:
    from zoneinfo import ZoneInfo
    from app import config, main
    from app.schemas.market import InstrumentOut

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    ist = ZoneInfo("Asia/Kolkata")

    reliance = InstrumentOut(
        instrument_key="NSE_EQ|INE002A01018",
        symbol="RELIANCE",
        name="Reliance Industries Ltd",
        exchange="NSE",
        segment="EQ",
        demo_only=False,
        has_meaningful_volume=True,
    )

    class FakeEquityUpstox:
        configured = True

        async def aresolve_instrument(self, key: str) -> InstrumentOut:
            return reliance

        async def aclose(self) -> None:
            return None

        def close(self) -> None:
            return None

    def make_daily_candle(d: date, price: float) -> dict[str, object]:
        ts = int(datetime(d.year, d.month, d.day, 0, 0, tzinfo=ist).timestamp())
        return {"time": ts, "open": price, "high": price + 10.0, "low": price - 10.0, "close": price + 2.0, "volume": 100000}

    # Pre-ex-date (2024-10-25, before 1:1 bonus on 2024-10-28) and post-ex-date week candles
    sample_daily = [
        make_daily_candle(date(2024, 10, 21), 2700.0),
        make_daily_candle(date(2024, 10, 22), 2720.0),
        make_daily_candle(date(2024, 10, 25), 2750.0),
        make_daily_candle(date(2024, 10, 28), 1375.0),
        make_daily_candle(date(2024, 10, 29), 1380.0),
    ]

    async def fake_coalesced(instrument_key, interval, start_date, end_date, *, upstox_client=None):
        assert interval == "1d"
        assert start_date <= date(2024, 10, 21)
        assert end_date >= date(2024, 10, 29)
        return list(sample_daily), "upstox_historical"

    monkeypatch.setattr(main, "upstox_client", FakeEquityUpstox())
    monkeypatch.setattr(main, "get_historical_candles_coalesced", fake_coalesced)

    with TestClient(app) as tc:
        # 1. Daily range with range_days > 30 and explicit start_date/end_date + CA adjustment
        resp_1d = tc.get(
            "/api/chart/history",
            params={
                "instrument_key": "NSE_EQ|RELIANCE",
                "interval": "1d",
                "range_days": 180,
                "start_date": "2024-10-21",
                "end_date": "2024-10-29",
                "adjust_corporate_actions": "true",
                "ca_as_of_date": "2024-10-29",
            },
        )
        assert resp_1d.status_code == 200
        body_1d = resp_1d.json()
        assert body_1d["instrument"]["symbol"] == "RELIANCE"
        assert body_1d["candle_count"] == 5
        # Pre-bonus candle (2024-10-21 open=2700) is halved to ~1350 after 1:1 bonus adjustment
        assert abs(body_1d["candles"][0]["open"] - 1350.0) < 1e-3
        # Post-bonus candle remains unscaled
        assert abs(body_1d["candles"][3]["open"] - 1375.0) < 1e-3

        # 2. Weekly (1w) aggregation across same range -> 2 weekly bars
        resp_1w = tc.get(
            "/api/chart/history",
            params={
                "instrument_key": "NSE_EQ|INE002A01018",
                "interval": "1w",
                "start_date": "2024-10-21",
                "end_date": "2024-10-29",
                "adjust_corporate_actions": "true",
                "ca_as_of_date": "2024-10-29",
            },
        )
        assert resp_1w.status_code == 200
        body_1w = resp_1w.json()
        assert body_1w["interval"] == "1w"
        assert body_1w["candle_count"] == 2



