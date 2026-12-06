"""Comprehensive Automated Tests for Part J: Data Freshness & Global Caching Correctness.

Covers all 11 Data Freshness scenarios and all 11 Cache Correctness / Isolation scenarios:
- Weekend, NSE holiday, Dec 4 2026 expected session & CALENDAR_UNKNOWN
- Upstox missing-candle (PROVIDER_DELAY), current-candle (CURRENT), missing constituent (PARTIAL)
- Provider transient failure & bounded retry, ingestion OK / scan failed (SCAN_NOT_RUN)
- Manual rescan with previously ingested data, duplicate concurrent run prevention
- All 11 tabs cache policies, ETag / 304 Not Modified, scan-ID isolation, historical immutability
- Cache-stampede prevention (20 concurrent threads -> 1 loader execution), selective mutation invalidation
- Redis unavailable safe fallback, strict user/account isolation, live vs historical news TTLs
- Dedicated Part G stop-loss monitoring BYPASS / no-store / STOP_MONITORING_IMPAIRED / restart recovery
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.services.nse_swing.adapters import RawDailyBar, RawDeliveryRow
from app.services.nse_swing.cache_service import (
    CACHE_POLICIES,
    NseSwingCacheService,
    build_cache_key,
    nse_swing_cache,
)
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES
from app.services.nse_swing.freshness_service import (
    FRESHNESS_STATUSES,
    MarketDataFreshnessService,
    _ACTIVE_PIPELINE_STATE,
    _PIPELINE_LOCK,
    run_freshness_aware_daily_pipeline,
)
from app.services.nse_swing.ingestion_orchestrator import IngestionOrchestrator
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexConstituent,
    NseSwingIndexDefinition,
    NseSwingIndexSnapshot,
    NseSwingIngestionRun,
    NseSwingInstrument,
    NseSwingPortfolioHolding,
    NseSwingScanRun,
)
from app.services.nse_swing.universe_service import ensure_index_definitions
from app.services.nse_swing.workspace_service import (
    create_portfolio_holding,
    get_live_stop_monitor_snapshot,
)
from app.storage.database import Base


@pytest.fixture()
def isolated_db(tmp_path):
    db_file = tmp_path / "freshness_cache_test.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    try:
        yield sf
    finally:
        eng.dispose()


def _seed_minimal_universe(sf, *, symbols: list[str], bar_dates: list[date], delivery_dates: list[date], missing_bar_on_last: set[str] | None = None):
    """Seed all 10 index definitions, active snapshots, eligible EQ stocks, bars & delivery rows."""
    missing_bar_on_last = missing_bar_on_last or set()
    with sf() as s:
        idx_defs = ensure_index_definitions(s)
        instrs: list[NseSwingInstrument] = []
        for i, sym in enumerate(symbols):
            ins = NseSwingInstrument(
                trading_symbol=sym,
                source_symbol=sym,
                company_name=f"{sym} Industries Ltd",
                isin=f"INE000A01{i:03d}",
                series="EQ",
                instrument_type="EQ",
                security_type="MAINBOARD_EQUITY",
                provider_instrument_key=f"NSE_EQ|INE000A01{i:03d}",
                instrument_status="ACTIVE",
            )
            s.add(ins)
            instrs.append(ins)
        s.flush()

        for code in ALLOWED_INDICES:
            idef = idx_defs[code]
            snap = NseSwingIndexSnapshot(
                index_id=idef.id,
                as_of_date=bar_dates[-1] if bar_dates else date(2026, 12, 1),
                source_name="test_fixture",
                source_uri="fixture://index",
                source_checksum=f"chk_{code}",
                parser_version="v1",
                row_count_received=len(instrs),
                row_count_accepted=len(instrs),
                status="IMPORTED",
                is_active=True,
            )
            s.add(snap)
            s.flush()
            if code == "NIFTY_50":
                for ins in instrs:
                    s.add(
                        NseSwingIndexConstituent(
                            snapshot_id=snap.id,
                            index_id=idef.id,
                            instrument_id=ins.id,
                            source_symbol=ins.trading_symbol,
                            source_isin=ins.isin,
                            source_series="EQ",
                        )
                    )
            for td in bar_dates:
                s.add(
                    NseSwingDailyIndexBar(
                        index_id=idef.id,
                        trade_date=td,
                        interval="1d",
                        open=Decimal("25000"),
                        high=Decimal("25200"),
                        low=Decimal("24900"),
                        close=Decimal("25100"),
                        volume=0,
                        source_id="upstox_v3_index",
                        raw_record_hash=f"idx_{code}_{td}",
                    )
                )

        last_d = bar_dates[-1] if bar_dates else None
        for ins in instrs:
            for td in bar_dates:
                if td == last_d and ins.trading_symbol in missing_bar_on_last:
                    continue
                s.add(
                    NseSwingDailyStockBar(
                        instrument_id=ins.id,
                        trade_date=td,
                        interval="1d",
                        open=Decimal("1000"),
                        high=Decimal("1025"),
                        low=Decimal("995"),
                        close=Decimal("1020"),
                        adjusted_open=Decimal("1000"),
                        adjusted_high=Decimal("1025"),
                        adjusted_low=Decimal("995"),
                        adjusted_close=Decimal("1020"),
                        volume=500_000,
                        turnover=Decimal("510000000"),
                        adjustment_status="ADJUSTED",
                        source_id="upstox_v3_daily",
                        raw_record_hash=f"stk_{ins.trading_symbol}_{td}",
                    )
                )
            for td in delivery_dates:
                s.add(
                    NseSwingDailyDelivery(
                        instrument_id=ins.id,
                        trade_date=td,
                        total_traded_quantity=500_000,
                        deliverable_quantity=260_000,
                        published_delivery_pct=52.0,
                        calculated_delivery_pct=52.0,
                        delivery_pct=52.0,
                        source_id="nse_sec_bhavdata_full",
                        raw_record_hash=f"del_{ins.trading_symbol}_{td}",
                    )
                )
        s.commit()
    return symbols


# =============================================================================
# PART J.1 — DATA FRESHNESS TESTS (11 Scenarios)
# =============================================================================


def test_f01_weekend_and_dec4_2026_expected_session(isolated_db):
    """Saturday Dec 5 & Sunday Dec 6, 2026 resolve expected session to Friday Dec 4, 2026."""
    svc = MarketDataFreshnessService(session_factory=isolated_db)
    sat_dec5_ist = datetime(2026, 12, 5, 23, 30, tzinfo=IST)
    sun_dec6_ist = datetime(2026, 12, 6, 12, 0, tzinfo=IST)
    fri_dec4_intraday = datetime(2026, 12, 4, 11, 30, tzinfo=IST)
    fri_dec4_post_close = datetime(2026, 12, 4, 16, 15, tzinfo=IST)

    assert svc.evaluate(now_utc=sat_dec5_ist.astimezone(timezone.utc))["expected_session_date"] == "2026-12-04"
    assert svc.evaluate(now_utc=sun_dec6_ist.astimezone(timezone.utc))["expected_session_date"] == "2026-12-04"
    assert svc.evaluate(now_utc=fri_dec4_intraday.astimezone(timezone.utc))["expected_session_date"] == "2026-12-03"
    assert svc.evaluate(now_utc=fri_dec4_post_close.astimezone(timezone.utc))["expected_session_date"] == "2026-12-04"


def test_f02_nse_holiday_and_calendar_unknown(isolated_db):
    """NSE exchange holidays skip to previous trading day; out-of-range years report CALENDAR_UNKNOWN."""
    svc = MarketDataFreshnessService(session_factory=isolated_db)
    # 2026-01-26 is Republic Day (Monday, NSE Equity Holiday) -> expected session is Friday 2026-01-23!
    rep_day_post = datetime(2026, 1, 26, 18, 0, tzinfo=IST)
    res_hol = svc.evaluate(now_utc=rep_day_post.astimezone(timezone.utc))
    assert res_hol["expected_session_date"] == "2026-01-23"

    # Uncovered year (e.g. 2030) -> CALENDAR_UNKNOWN (never assumes Mon-Fri blindly!)
    future_2030 = datetime(2030, 5, 10, 18, 0, tzinfo=IST)
    res_unk = svc.evaluate(now_utc=future_2030.astimezone(timezone.utc))
    assert res_unk["freshness_status"] == "CALENDAR_UNKNOWN"
    assert res_unk["expected_session_date"] is None


def test_f03_behind_and_current_states_with_all_12_fields(isolated_db):
    """Verify BEHIND (3 missing sessions Dec 2-4) transitions to SCAN_NOT_RUN and CURRENT cleanly."""
    _seed_minimal_universe(
        isolated_db,
        symbols=["RELIANCE", "LUPIN", "INFY"],
        bar_dates=[date(2026, 12, 1)],
        delivery_dates=[date(2026, 12, 1), date(2026, 12, 2)],
    )
    sat_dec5 = datetime(2026, 12, 5, 18, 0, tzinfo=IST).astimezone(timezone.utc)
    svc = MarketDataFreshnessService(session_factory=isolated_db)
    pre = svc.evaluate(now_utc=sat_dec5)

    # All 12 mandatory fields present
    for field in (
        "expected_session_date",
        "latest_index_data_session",
        "latest_stock_data_session",
        "latest_delivery_session",
        "latest_corporate_event_check",
        "latest_complete_data_session",
        "latest_completed_scan_session",
        "last_successful_ingestion_at",
        "last_successful_scan_at",
        "freshness_status",
        "missing_sessions",
        "freshness_reason",
    ):
        assert field in pre
    assert pre["freshness_status"] == "BEHIND"
    assert pre["expected_session_date"] == "2026-12-04"
    assert pre["latest_complete_data_session"] == "2026-12-01"
    assert pre["missing_sessions"] == ["2026-12-02", "2026-12-03", "2026-12-04"]

    # Now add Dec 2, 3, 4 bars + delivery WITHOUT running scan -> SCAN_NOT_RUN!
    with isolated_db() as s:
        idx_defs = ensure_index_definitions(s)
        instrs = s.scalars(select(NseSwingInstrument)).all()
        for td in [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]:
            for code, idef in idx_defs.items():
                s.add(NseSwingDailyIndexBar(index_id=idef.id, trade_date=td, interval="1d", open=Decimal("25000"), high=Decimal("25200"), low=Decimal("24900"), close=Decimal("25100"), volume=0, source_id="upstox_v3_index", raw_record_hash=f"i_{code}_{td}"))
            for ins in instrs:
                s.add(NseSwingDailyStockBar(instrument_id=ins.id, trade_date=td, interval="1d", open=Decimal("1000"), high=Decimal("1025"), low=Decimal("995"), close=Decimal("1020"), volume=500000, source_id="upstox_v3_daily", raw_record_hash=f"s_{ins.trading_symbol}_{td}"))
                if td != date(2026, 12, 2):
                    s.add(NseSwingDailyDelivery(instrument_id=ins.id, trade_date=td, total_traded_quantity=500000, deliverable_quantity=260000, delivery_pct=52.0, source_id="nse_sec_bhavdata_full", raw_record_hash=f"d_{ins.trading_symbol}_{td}"))
        s.commit()

    mid = svc.evaluate(now_utc=sat_dec5)
    assert mid["freshness_status"] == "SCAN_NOT_RUN"
    assert mid["latest_complete_data_session"] == "2026-12-04"
    assert mid["missing_sessions"] == []

    # Add failed scan on Dec 4 -> STILL SCAN_NOT_RUN (never CURRENT!)
    with isolated_db() as s:
        s.add(NseSwingScanRun(trade_date=date(2026, 12, 4), strategy_id="s", strategy_version="v1", config_hash="h", status="FAILED", expected_instruments=3, processed_instruments=0))
        s.commit()
    assert svc.evaluate(now_utc=sat_dec5)["freshness_status"] == "SCAN_NOT_RUN"

    # Add completed scan on Dec 4 -> CURRENT!
    with isolated_db() as s:
        s.add(NseSwingScanRun(trade_date=date(2026, 12, 4), strategy_id="s", strategy_version="v1", config_hash="h", status="COMPLETE", expected_instruments=3, processed_instruments=3))
        s.commit()
    done = svc.evaluate(now_utc=sat_dec5)
    assert done["freshness_status"] == "CURRENT"
    assert done["latest_completed_scan_session"] == "2026-12-04"


def test_f04_missing_individual_constituent_reports_partial(isolated_db):
    """If 1 constituent is missing its candle on Dec 4, status MUST be PARTIAL (never CURRENT)."""
    _seed_minimal_universe(
        isolated_db,
        symbols=["RELIANCE", "LUPIN", "INFY"],
        bar_dates=[date(2026, 12, 1), date(2026, 12, 4)],
        delivery_dates=[date(2026, 12, 1), date(2026, 12, 4)],
        missing_bar_on_last={"INFY"},
    )
    sat_dec5 = datetime(2026, 12, 5, 18, 0, tzinfo=IST).astimezone(timezone.utc)
    res = MarketDataFreshnessService(session_factory=isolated_db).evaluate(now_utc=sat_dec5)
    assert res["freshness_status"] == "PARTIAL"
    assert res["latest_complete_data_session"] == "2026-12-01"
    assert "INFY" in res["coverage_on_expected"]["missing_constituents_sample"]
    assert res["coverage_on_expected"]["missing_constituents_count"] == 1


def test_f05_provider_missing_candle_never_marks_completed_and_reports_provider_delay(isolated_db):
    """When Upstox returns HTTP 200 with candles only up to Dec 1 for target Dec 4, ingestion marks PROVIDER_DELAY (NOT COMPLETED!)."""
    _seed_minimal_universe(
        isolated_db,
        symbols=["RELIANCE", "LUPIN"],
        bar_dates=[date(2026, 12, 1)],
        delivery_dates=[date(2026, 12, 1)],
    )

    class _StaleProvider:
        def get_instrument_master(self, force_refresh: bool = False):
            raise RuntimeError("skip master refresh")

        def get_daily_candles(self, key: str, start_date: date, end_date: date):
            # Returns ONLY Dec 1 bar (missing target Dec 4!)
            return [
                RawDailyBar(
                    trade_date=date(2026, 12, 1),
                    open=Decimal("1000"),
                    high=Decimal("1010"),
                    low=Decimal("995"),
                    close=Decimal("1005"),
                    volume=100_000,
                    source_id="upstox_v3_daily",
                    source_as_of=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
                    raw_hash=f"stale_{key}",
                )
            ]

    class _NoDeliv:
        def fetch_delivery_report(self, d: date):
            return [], {"source_name": "nse_sec_bhavdata_full", "source_uri": f"nse://{d}", "checksum": "x"}

    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        market_provider=_StaleProvider(),
        delivery_source=_NoDeliv(),
        require_postgres=False,
    )
    run = orch.create_or_get_run("DAILY_INCREMENTAL", date(2026, 12, 4), force_new=True)
    rep = orch.execute_run(run.id, include_auxiliary=False)
    assert rep["status"] == "PROVIDER_DELAY"
    assert "UPSTOX_DAILY_CANDLE_NOT_AVAILABLE" in (rep.get("error_summary") or "")

    sat_dec5 = datetime(2026, 12, 5, 18, 0, tzinfo=IST).astimezone(timezone.utc)
    fr = MarketDataFreshnessService(session_factory=isolated_db).evaluate(now_utc=sat_dec5)
    assert fr["freshness_status"] == "PROVIDER_DELAY"


def test_f06_provider_failure_retry_and_duplicate_run_prevention(isolated_db):
    """Pipeline retries transient ingestion failure, blocks duplicate concurrent runs, and honors INGESTION_FAILED."""
    _seed_minimal_universe(
        isolated_db,
        symbols=["RELIANCE", "LUPIN"],
        bar_dates=[date(2026, 12, 1)],
        delivery_dates=[date(2026, 12, 1)],
    )

    attempts = {"n": 0}

    class _FlakyIngestOrch:
        def create_or_get_run(self, run_type: str, target_d: date, force_new: bool = False):
            class _R:
                id = f"ing_{attempts['n']}"
            return _R()

        def execute_run(self, rid: str):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("Transient 503 provider outage")
            # Attempt 2 fails gracefully with FAILED DB record
            with isolated_db() as s:
                s.add(NseSwingIngestionRun(idempotency_key=f"fail_{attempts['n']}", run_type="DAILY_INCREMENTAL", target_trade_date=default_calendar.get_latest_completed_trading_day(), status="FAILED", error_summary="Simulated permanent provider failure"))
                s.commit()
            return {"status": "FAILED", "error": "Simulated permanent provider failure"}

    res = run_freshness_aware_daily_pipeline(
        session_factory=isolated_db,
        auto_ingest_if_behind=True,
        sync_platform_phases=False,
        max_ingest_attempts=2,
        ingestion_orchestrator=_FlakyIngestOrch(),
    )
    assert attempts["n"] == 2
    assert res["scan_executed"] is False
    assert res["status"] in {"INGESTION_FAILED", "PROVIDER_DELAY"}
    assert res["freshness"]["freshness_status"] == "INGESTION_FAILED"

    # Duplicate-run prevention test
    with _PIPELINE_LOCK:
        _ACTIVE_PIPELINE_STATE["running"] = True
        _ACTIVE_PIPELINE_STATE["pipeline_id"] = "active-test-lock"
        _ACTIVE_PIPELINE_STATE["stage"] = "INGESTING_EOD"
    try:
        dup = run_freshness_aware_daily_pipeline(session_factory=isolated_db, sync_platform_phases=False)
        assert dup["status"] == "ALREADY_RUNNING"
        assert dup["duplicate_prevented"] is True
        assert dup["pipeline_id"] == "active-test-lock"
    finally:
        with _PIPELINE_LOCK:
            _ACTIVE_PIPELINE_STATE["running"] = False
            _ACTIVE_PIPELINE_STATE["stage"] = "IDLE"


def test_f07_manual_rescan_with_previously_ingested_data(isolated_db):
    """Manual rescan on already-ingested historical session executes cleanly without re-ingestion."""
    _seed_minimal_universe(
        isolated_db,
        symbols=["RELIANCE", "LUPIN"],
        bar_dates=[date(2026, 12, 1)],
        delivery_dates=[date(2026, 12, 1)],
    )

    class _FakeScanOrch:
        def create_scan_run(self, td: date, **kwargs):
            with isolated_db() as s:
                r = NseSwingScanRun(trade_date=td, strategy_id="s", strategy_version="v1", config_hash="h", status="QUEUED", expected_instruments=2)
                s.add(r)
                s.commit()
                s.refresh(r)
                return r

        def execute_scan(self, run_id: str, **kwargs):
            with isolated_db() as s:
                r = s.get(NseSwingScanRun, run_id)
                assert r is not None
                r.status = "COMPLETE"
                r.processed_instruments = 2
                r.completion_pct = 100.0
                s.commit()
            return {"run_id": run_id, "trade_date": "2026-12-01", "status": "COMPLETE", "processed_instruments": 2, "expected_instruments": 2}

    res = run_freshness_aware_daily_pipeline(
        session_factory=isolated_db,
        requested_trade_date=date(2026, 12, 1),
        auto_ingest_if_behind=True,
        sync_platform_phases=False,
        scan_orchestrator=_FakeScanOrch(),
    )
    assert res["scan_executed"] is True
    assert res["ingestion_executed"] is False
    assert res["target_trade_date"] == "2026-12-01"


# =============================================================================
# PART J.2 — CACHE CORRECTNESS, ISOLATION & STOP-LOSS BYPASS TESTS (11 Scenarios)
# =============================================================================


def test_c01_all_11_tab_policies_key_isolation_and_etag_304():
    """Verify all 11 tabs have policies, scan-ID isolation works, and ETag/If-None-Match yields 304."""
    required_policies = {
        "dashboard_summary",
        "screening_latest",
        "screening_results",
        "research_latest",
        "research_news",
        "research_sources",
        "paper_plans",
        "paper_portfolio",
        "system_health",
        "system_scans",
        "ledger_page",
        "rejections_page",
        "rejection_funnel",
        "ingestion_health",
        "backtests_list",
        "backtest_immutable",
        "workspace_watchlist",
        "workspace_portfolio",
        "workspace_alerts",
        "workspace_action_plan",
        "live_stop_monitor",
    }
    assert required_policies.issubset(set(CACHE_POLICIES.keys()))

    # Scan-ID isolation: distinct run_ids NEVER collide
    k_a = build_cache_key("ledger_page", {"run_id": "run_A", "page": 1, "sort_by": "score"})
    k_b = build_cache_key("ledger_page", {"run_id": "run_B", "page": 1, "sort_by": "score"})
    assert k_a != k_b

    cache = NseSwingCacheService(redis_url="")
    calls = {"n": 0}

    def _loader():
        calls["n"] += 1
        return {"run_id": "run_A", "total": 501}

    # Cold MISS
    resp1 = cache.build_http_response(None, "ledger_page", {"run_id": "run_A", "page": 1}, _loader, tags=["scan:run_A"])
    assert resp1.status_code == 200
    assert resp1.headers["X-Cache"] == "MISS"
    etag = resp1.headers["ETag"]
    assert calls["n"] == 1

    # Warm HIT
    resp2 = cache.build_http_response(None, "ledger_page", {"run_id": "run_A", "page": 1}, _loader, tags=["scan:run_A"])
    assert resp2.status_code == 200
    assert resp2.headers["X-Cache"] == "HIT"
    assert calls["n"] == 1

    # Conditional If-None-Match -> 304 Not Modified!
    class _FakeReq:
        headers = {"if-none-match": etag}

    resp3 = cache.build_http_response(_FakeReq(), "ledger_page", {"run_id": "run_A", "page": 1}, _loader, tags=["scan:run_A"])  # type: ignore[arg-type]
    assert resp3.status_code == 304
    assert "304" in resp3.headers["X-Cache"]
    assert calls["n"] == 1


def test_c02_historical_snapshot_immutability_and_selective_invalidation():
    """New scan invalidates latest summaries ONLY; immutable historical scans, backtests & other tabs survive."""
    cache = NseSwingCacheService(redis_url="")
    cache.get_or_compute("dashboard_summary", {"ep": "latest"}, lambda: {"v": 1}, tags=["latest_scan", "freshness"])
    cache.get_or_compute("scan_immutable", {"run_id": "hist_dec01"}, lambda: {"date": "2026-12-01"}, tags=["scan:hist_dec01"])
    cache.get_or_compute("backtest_immutable", {"bt_id": "bt_001"}, lambda: {"trades": 275}, tags=["backtest:bt_001"])
    cache.get_or_compute("workspace_watchlist", {"ep": "wl"}, lambda: {"items": ["LUPIN"]}, tags=["user:u1:watchlist"], user_scope="u1")

    # 1. Watchlist mutation invalidates ONLY u1's watchlist — dashboard & history untouched!
    cache.invalidate_watchlist("u1")
    _, _, st_wl, _, _ = cache.get_or_compute("workspace_watchlist", {"ep": "wl"}, lambda: {"items": ["LUPIN", "HAL"]}, tags=["user:u1:watchlist"], user_scope="u1")
    _, _, st_dash, _, _ = cache.get_or_compute("dashboard_summary", {"ep": "latest"}, lambda: {"v": 2}, tags=["latest_scan", "freshness"])
    assert st_wl == "MISS"
    assert st_dash == "HIT"

    # 2. New daily scan invalidates latest_scan — historical scan & backtest remain IMMUTABLE HITs!
    cache.invalidate_after_scan(run_id="new_dec04", trade_date="2026-12-04")
    _, _, st_dash2, _, _ = cache.get_or_compute("dashboard_summary", {"ep": "latest"}, lambda: {"v": 2}, tags=["latest_scan", "freshness"])
    _, _, st_hist, _, _ = cache.get_or_compute("scan_immutable", {"run_id": "hist_dec01"}, lambda: {"date": "CHANGED"}, tags=["scan:hist_dec01"])
    _, _, st_bt, _, _ = cache.get_or_compute("backtest_immutable", {"bt_id": "bt_001"}, lambda: {"trades": 0}, tags=["backtest:bt_001"])
    assert st_dash2 == "MISS"
    assert st_hist == "HIT"
    assert st_bt == "HIT"


def test_c03_cache_stampede_prevention_and_request_coalescing():
    """20 concurrent threads hitting the same cold key execute the underlying DB loader EXACTLY ONCE."""
    cache = NseSwingCacheService(redis_url="")
    loader_calls = {"count": 0}
    lock = threading.Lock()

    def _expensive_loader():
        with lock:
            loader_calls["count"] += 1
        time.sleep(0.08)
        return {"funnel": "computed", "stocks": 501}

    def _worker(_i: int):
        _, _, st, _, _ = cache.get_or_compute("rejection_funnel", {"run_id": "r_stampede"}, _expensive_loader, tags=["scan:r_stampede"])
        return st

    with ThreadPoolExecutor(max_workers=20) as pool:
        statuses = list(pool.map(_worker, range(20)))

    assert loader_calls["count"] == 1
    assert statuses.count("MISS") == 1
    assert statuses.count("COALESCED_HIT") + statuses.count("HIT") == 19


def test_c04_redis_unavailable_graceful_fallback():
    """Unreachable REDIS_URL degrades gracefully to bounded in-process LRU+TTL with zero errors."""
    cache = NseSwingCacheService(redis_url="redis://127.0.0.1:6399/0")
    assert cache.backend_mode == "memory_fallback"

    raw1, _, st1, _, _ = cache.get_or_compute("dashboard_summary", {"ep": "fallback_test"}, lambda: {"ok": True}, tags=["latest_scan"])
    raw2, _, st2, _, _ = cache.get_or_compute("dashboard_summary", {"ep": "fallback_test"}, lambda: {"ok": False}, tags=["latest_scan"])
    assert st1 == "MISS"
    assert st2 == "HIT"
    assert json.loads(raw1) == {"ok": True}
    assert json.loads(raw2) == {"ok": True}


def test_c05_strict_user_isolation_and_news_ttl_separation():
    """Private user portfolio/watchlist caches NEVER leak across users; live news uses short TTL vs immutable historical news."""
    cache = NseSwingCacheService(redis_url="")

    raw_a, _, st_a, _, key_a = cache.get_or_compute(
        "workspace_portfolio",
        {"ep": "ws_portfolio"},
        lambda: {"owner": "alice", "holdings": ["LUPIN"]},
        tags=["user:alice:portfolio"],
        user_scope="alice",
    )
    raw_b, _, st_b, _, key_b = cache.get_or_compute(
        "workspace_portfolio",
        {"ep": "ws_portfolio"},
        lambda: {"owner": "bob", "holdings": ["INFY"]},
        tags=["user:bob:portfolio"],
        user_scope="bob",
    )
    assert key_a != key_b
    assert st_a == "MISS" and st_b == "MISS"
    assert json.loads(raw_a)["owner"] == "alice"
    assert json.loads(raw_b)["owner"] == "bob"

    # Invalidating Alice's portfolio leaves Bob's intact
    cache.invalidate_portfolio("alice")
    _, _, st_a2, _, _ = cache.get_or_compute("workspace_portfolio", {"ep": "ws_portfolio"}, lambda: {"owner": "alice2"}, tags=["user:alice:portfolio"], user_scope="alice")
    _, _, st_b2, _, _ = cache.get_or_compute("workspace_portfolio", {"ep": "ws_portfolio"}, lambda: {"owner": "bob_changed"}, tags=["user:bob:portfolio"], user_scope="bob")
    assert st_a2 == "MISS"
    assert st_b2 == "HIT"

    # Live news vs historical news policy separation
    assert CACHE_POLICIES["research_news"].ttl_seconds <= 300
    assert CACHE_POLICIES["research_news"].immutable is False
    assert CACHE_POLICIES["research_snapshot_immutable"].immutable is True
    assert CACHE_POLICIES["research_snapshot_immutable"].ttl_seconds >= 3600


def test_c06_part_g_stop_loss_monitor_isolation_and_restart_recovery(isolated_db):
    """Part G: Stop-loss monitor NEVER caches (BYPASS/no-store), persists deduplicated breach alerts, survives restart, and discloses STOP_MONITORING_IMPAIRED."""
    _seed_minimal_universe(
        isolated_db,
        symbols=["LUPIN"],
        bar_dates=[date(2026, 12, 4)],
        delivery_dates=[date(2026, 12, 4)],
    )
    with isolated_db() as s:
        create_portfolio_holding(
            s,
            {
                "symbol": "LUPIN",
                "holding_type": "MANUALLY_RECORDED_EXTERNAL_HOLDING",
                "entry_price": 2100.0,
                "initial_qty": 10,
                "structural_stop": 2050.0,
                "target_1": 2175.0,
                "target_2": 2250.0,
                "entry_date": date(2026, 12, 4),
            },
        )
        # Breach simulated via isolated live monitor (price 2040 <= stop 2050)
        snap1 = get_live_stop_monitor_snapshot(
            s,
            allow_live_quotes=False,
            price_overrides={"LUPIN": 2040.0},
            persist_breach_alerts=True,
            as_of_date=date(2026, 12, 4),
        )
        assert snap1["cache_policy"] == "BYPASS_NO_STORE"
        assert snap1["eod_cache_isolated"] is True
        assert snap1["live_order_execution_enabled"] is False
        assert snap1["stop_monitoring_status"] == "STOP_MONITORING_IMPAIRED"
        assert snap1["breached_count"] == 1
        assert snap1["new_breach_alerts_persisted"] == 1
        assert snap1["monitoring_heartbeat_utc"] is not None

        # Second check after simulated worker restart: alert is deduplicated in DB (never spam-duplicated!)
        snap2 = get_live_stop_monitor_snapshot(
            s,
            allow_live_quotes=False,
            price_overrides={"LUPIN": 2038.0},
            persist_breach_alerts=True,
            as_of_date=date(2026, 12, 4),
        )
        assert snap2["breached_count"] == 1
        assert snap2["new_breach_alerts_persisted"] == 0
        assert snap2["deduplicated_breach_alerts"] == 1
        assert snap2["worker_restart_recovery"] == "POSTGRES_PERSISTENT_STATE"

    # Verify cache service ALWAYS bypasses live_stop_monitor policy
    cache = NseSwingCacheService(redis_url="")
    calls = {"n": 0}
    r1 = cache.build_http_response(None, "live_stop_monitor", {"ep": "stop"}, lambda: {"tick": (calls.__setitem__("n", calls["n"] + 1) or calls["n"])})
    r2 = cache.build_http_response(None, "live_stop_monitor", {"ep": "stop"}, lambda: {"tick": (calls.__setitem__("n", calls["n"] + 1) or calls["n"])})
    assert r1.headers["X-Cache"] == "BYPASS"
    assert r2.headers["X-Cache"] == "BYPASS"
    assert "no-store" in r1.headers["Cache-Control"]
    assert calls["n"] == 2


def test_c07_http_api_freshness_cache_headers_and_scoped_invalidation():
    """End-to-end FastAPI TestClient verification of /freshness, /cache/stats, /workspace/stop-monitor BYPASS & /cache/invalidate."""
    nse_swing_cache.clear_all()
    client = TestClient(app)

    # 1. /freshness returns MISS -> HIT -> 304
    r1 = client.get("/api/nse-swing/freshness")
    assert r1.status_code == 200
    assert r1.headers.get("X-Cache") == "MISS"
    etag = r1.headers.get("ETag")
    assert etag
    body = r1.json()
    assert body["freshness_status"] in FRESHNESS_STATUSES
    assert "expected_session_date" in body

    r2 = client.get("/api/nse-swing/freshness")
    assert r2.status_code == 200
    assert r2.headers.get("X-Cache") == "HIT"

    r3 = client.get("/api/nse-swing/freshness", headers={"If-None-Match": etag})
    assert r3.status_code == 304

    # 2. /workspace/stop-monitor is ALWAYS BYPASS + no-store
    sm1 = client.get("/api/nse-swing/workspace/stop-monitor?allow_live_quotes=false")
    assert sm1.status_code == 200
    assert sm1.headers.get("X-Cache") == "BYPASS"
    assert "no-store" in (sm1.headers.get("Cache-Control") or "")
    assert sm1.json()["live_order_execution_enabled"] is False

    # 3. Scoped cache invalidate refreshes cache WITHOUT triggering market-data re-ingestion
    inv = client.post("/api/nse-swing/cache/invalidate", json={"scope": "tab", "tab": "dashboard"})
    assert inv.status_code == 200
    assert inv.json()["reingestion_triggered"] is False

    # 4. /cache/stats exposes live telemetry
    st = client.get("/api/nse-swing/cache/stats")
    assert st.status_code == 200
    st_json = st.json()
    assert st_json["hits"] >= 1
    assert st_json["not_modified_304"] >= 1
    assert st_json["bypasses"] >= 1
