"""Acceptance Test Suite — Data-Quality Recovery, Lifecycle, RR REIT Handling,
Min-History Checks, Excluded Count Consistency, Historical Insight Reports & 5-Session Rules.

Tests strictly against isolated in-memory/temp SQLite databases (zero side effects on live PG).
"""
from __future__ import annotations

import dataclasses
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.screening.config import load_phase3_config
from app.screening.contracts import FilterStatus, OutcomeStatus
from app.screening.hard_gates import evaluate_hard_gates
from app.screening.ranking import classify_outcome_and_explain
from app.services.nse_swing.adapters import NiftyIndicesConstituentAdapter, NseDeliveryAdapter
from app.services.nse_swing.calendar_service import (
    IST,
    default_calendar,
    normalize_session_date,
    normalize_session_datetime,
    normalize_to_utc,
)
from app.services.nse_swing.config_loader import load_swing_config
from app.services.nse_swing.feature_engine import compute_stock_features
from app.services.nse_swing.ingestion_orchestrator import (
    classify_history_insufficiency,
    recover_quarantined_bar_from_nse_bhavdata,
)
from app.services.nse_swing.models import (
    NseSwingDailyStockBar,
    NseSwingDataQualityEvent,
    NseSwingInstrument,
    NseSwingRuleResult,
    NseSwingScanRun,
    NseSwingStockResult,
)
from app.services.nse_swing.screening_and_scoring import (
    compute_universe_percentiles,
    evaluate_stock_and_build_report,
)
from app.services.nse_swing.universe_service import (
    ensure_index_definitions,
    get_universe_summary,
    import_index_snapshot,
)
from app.storage.database import Base


@pytest.fixture()
def isolated_db(tmp_path: Path):
    db_file = tmp_path / "dq_acceptance.sqlite3"
    engine = create_engine(f"sqlite:///{db_file}", future=True)
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    try:
        yield SessionFactory
    finally:
        engine.dispose()


# =============================================================================
# 1. PART A4 — Date / Datetime Normalization (Zero `date.astimezone` Errors)
# =============================================================================


def test_date_normalization_handles_all_input_types_without_astimezone_error() -> None:
    d_plain = date(2026, 12, 1)
    dt_naive = datetime(2026, 12, 1, 16, 30, 0)
    dt_utc = datetime(2026, 12, 1, 11, 0, 0, tzinfo=timezone.utc)
    dt_ist = datetime(2026, 12, 1, 16, 30, 0, tzinfo=IST)

    for raw in (d_plain, dt_naive, dt_utc, dt_ist, "2026-12-01", "2026-12-01T11:00:00Z"):
        utc_dt = normalize_to_utc(raw)
        assert isinstance(utc_dt, datetime)
        assert utc_dt.tzinfo == timezone.utc

        ist_dt = normalize_session_datetime(raw)
        assert isinstance(ist_dt, datetime)
        assert ist_dt.tzinfo == IST

        norm_d = normalize_session_date(raw)
        assert norm_d == date(2026, 12, 1)

    # Calendar cutoff must accept date, naive datetime, UTC datetime, and IST datetime cleanly
    for raw_now in (
        date(2026, 12, 1),
        datetime(2026, 12, 1, 16, 0, 0),
        datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 1, 17, 30, 0, tzinfo=IST),
    ):
        latest = default_calendar.get_latest_completed_trading_day(raw_now)
        assert isinstance(latest, date)


def test_all_10_index_imports_handle_date_and_datetime_without_errors(isolated_db) -> None:
    sample_csv = (
        "Company Name,Industry,Symbol,Series,ISIN Code\n"
        "Alpha Corp Ltd.,IT,ALPHA,EQ,INE000A01011\n"
        "Brookfield India REIT,Realty,BIRET,RR,INE0FDU25010\n"
    ).encode("utf-8")

    # Import using plain date, naive datetime, UTC datetime, IST datetime
    inputs = [
        ("NIFTY_50", date(2026, 12, 1)),
        ("NIFTY_BANK", datetime(2026, 12, 1, 15, 0)),
        ("NIFTY_FINANCIAL_SERVICES", datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)),
        ("NIFTY_NEXT_50", datetime(2026, 12, 1, 15, 45, tzinfo=IST)),
        ("NIFTY_MIDCAP_150", date(2026, 12, 1)),
        ("NIFTY_SMALLCAP_250", date(2026, 12, 1)),
        ("NIFTY_IT", date(2026, 12, 1)),
        ("NIFTY_AUTO", date(2026, 12, 1)),
        ("NIFTY_PHARMA", date(2026, 12, 1)),
        ("NIFTY_METAL", date(2026, 12, 1)),
    ]

    adapter = NiftyIndicesConstituentAdapter()
    with isolated_db() as s:
        ensure_index_definitions(s)
        s.commit()

        for idx_code, as_of_val in inputs:
            fetch_res = adapter.parse_csv_bytes(
                index_code=idx_code,
                raw_bytes=sample_csv,
                source_uri=f"https://niftyindices.test/{idx_code}.csv",
                as_of_date=as_of_val if isinstance(as_of_val, date) and not isinstance(as_of_val, datetime) else as_of_val.date(),
            )
            # Explicitly test plain date, naive datetime, UTC datetime, and IST datetime on observed_at!
            fetch_res = dataclasses.replace(fetch_res, observed_at=as_of_val)  # type: ignore[arg-type]
            res = import_index_snapshot(s, fetch_res)
            assert res["status"] == "IMPORTED"
            assert res["row_count_accepted"] == 2

        summary = get_universe_summary(s)
        assert summary["active_snapshots_count"] == 10
        assert summary["deduplicated_unique_count"] == 2
        assert summary["unsupported_asset_class_count"] == 1  # BIRET RR REIT


# =============================================================================
# 2. PART A1 — History-Insufficiency Classification & Separate Min-History Rules
# =============================================================================


def test_history_insufficiency_distinguishes_genuine_vs_provider_missing_vs_mapping_error(isolated_db) -> None:
    with isolated_db() as s:
        # 1. Mapping error (no provider_instrument_key)
        inst_unmapped = NseSwingInstrument(
            trading_symbol="UNMAPPED1",
            source_symbol="UNMAPPED1",
            company_name="Unmapped Co",
            exchange="NSE",
            isin="INE111111111",
            series="EQ",
            security_type="MAINBOARD_EQUITY",
            instrument_status="ACTIVE",
            provider_instrument_key=None,
        )
        # 2. Genuine recent listing (5 consecutive NSE trading days, 0 gaps)
        inst_recent = NseSwingInstrument(
            trading_symbol="HEGRAPHITE",
            source_symbol="HEGRAPHITE",
            company_name="HEG Graphite Ltd",
            exchange="NSE",
            isin="INE222222222",
            series="EQ",
            security_type="MAINBOARD_EQUITY",
            instrument_status="ACTIVE",
            provider_instrument_key="NSE_EQ|INE222222222",
        )
        # 3. Provider data missing (internal session gaps after listing)
        inst_gapped = NseSwingInstrument(
            trading_symbol="GAPPED1",
            source_symbol="GAPPED1",
            company_name="Gapped Corp",
            exchange="NSE",
            isin="INE333333333",
            series="EQ",
            security_type="MAINBOARD_EQUITY",
            instrument_status="ACTIVE",
            provider_instrument_key="NSE_EQ|INE333333333",
        )
        s.add_all([inst_unmapped, inst_recent, inst_gapped])
        s.flush()

        # Add 5 consecutive NSE trading sessions ending 2026-12-01 for HEGRAPHITE
        sessions = default_calendar.get_trading_days(date(2026, 11, 20), date(2026, 12, 1))[-5:]
        for d in sessions:
            s.add(NseSwingDailyStockBar(
                instrument_id=inst_recent.id,
                trade_date=d,
                open=100.0, high=105.0, low=98.0, close=103.0, volume=100000,
                source_id="upstox_v3_daily", quality_status="VALID", raw_record_hash=f"h-rec-{d}",
            ))

        # Add gapped sessions (skip middle sessions!) for GAPPED1
        wide_sessions = default_calendar.get_trading_days(date(2026, 10, 1), date(2026, 12, 1))
        for idx, d in enumerate(wide_sessions):
            if idx in (5, 6, 7, 8, 9):  # 5 missing internal sessions!
                continue
            s.add(NseSwingDailyStockBar(
                instrument_id=inst_gapped.id,
                trade_date=d,
                open=200.0, high=210.0, low=195.0, close=205.0, volume=150000,
                source_id="upstox_v3_daily", quality_status="VALID", raw_record_hash=f"h-gap-{d}",
            ))
        s.commit()

        diag_map = classify_history_insufficiency(s, inst_unmapped.id, "UNMAPPED1", min_sessions=200)
        assert diag_map["diagnostic_category"] == "INSTRUMENT_MAPPING_ERROR"

        diag_recent = classify_history_insufficiency(s, inst_recent.id, "HEGRAPHITE", min_sessions=200)
        assert diag_recent["diagnostic_category"] == "GENUINE_INSUFFICIENT_LISTING_HISTORY"
        assert diag_recent["bar_count"] == 5
        assert len(diag_recent["missing_internal_sessions"]) == 0

        diag_gap = classify_history_insufficiency(s, inst_gapped.id, "GAPPED1", min_sessions=200)
        assert diag_gap["diagnostic_category"] == "PROVIDER_DATA_MISSING"
        assert len(diag_gap["missing_internal_sessions"]) >= 5


def test_separate_indicator_minimum_history_rules() -> None:
    cfg = load_swing_config()
    base_d = date(2025, 1, 1)

    def _make_bars(n: int) -> list[dict[str, Any]]:
        bars = []
        d = base_d
        for i in range(n):
            d = d + timedelta(days=1)
            px = 100.0 + i * 0.5
            bars.append({
                "trade_date": d,
                "open": px - 0.5,
                "high": px + 1.0,
                "low": px - 1.0,
                "close": px,
                "volume": 500_000,
                "deliverable_qty": 250_000,
                "delivery_pct": 50.0,
            })
        return bars

    # 185 sessions (like CLEANMAX): 20/50 EMA ready, 200 SMA & 252D breakout NOT ready, universal >=200 NOT ready
    f185 = compute_stock_features(_make_bars(185), min_history_sessions=200)
    mh185 = f185["min_history_checks"]
    assert mh185["ema_20_ready"] is True
    assert mh185["ema_50_ready"] is True
    assert mh185["sma_200_ready"] is False
    assert mh185["breakout_252d_ready"] is False
    assert mh185["universal_eligibility_ready"] is False
    assert f185["moving_averages"]["ema_20"] is not None
    assert f185["moving_averages"]["ema_50"] is not None
    assert f185["moving_averages"]["sma_200"] is None

    # 220 sessions: 20/50 EMA + 200 SMA + universal >=200 ready, 252D breakout (>=253) still NOT ready!
    f220 = compute_stock_features(_make_bars(220), min_history_sessions=200)
    mh220 = f220["min_history_checks"]
    assert mh220["sma_200_ready"] is True
    assert mh220["universal_eligibility_ready"] is True
    assert mh220["breakout_252d_ready"] is False
    assert f220["moving_averages"]["sma_200"] is not None

    # 253 sessions: ALL indicator min-history checks ready including 252D breakout!
    f253 = compute_stock_features(_make_bars(253), min_history_sessions=200)
    mh253 = f253["min_history_checks"]
    assert mh253["breakout_252d_ready"] is True
    assert f253["breakout"]["prior_52w_high"] is not None


# =============================================================================
# 3. PART A2 — IDEA Negative-Volume Quarantine & Official NSE Recovery
# =============================================================================


def test_negative_volume_quarantined_and_recovered_from_nse_bhavdata_never_silently_zeroed(isolated_db) -> None:
    # Exact signed-32-bit overflow math for IDEA 2024-08-30:
    true_nse_vol = 4_213_707_883
    corrupted_int32_vol = true_nse_vol - (2 ** 32)
    assert corrupted_int32_vol == -81_259_413

    sample_nse_csv = (
        "SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, "
        "CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
        "IDEA, EQ, 30-Aug-2024, 16.34, 16.44, 16.44, 15.39, 15.65, 15.64, 15.83, 4213707883, 667000.00, 1250000, 1450000000, 34.41\n"
    ).encode("utf-8")

    parsed, parsed_meta = NseDeliveryAdapter().parse_sec_bhavdata_ohlcv_bytes(
        sample_nse_csv,
        date(2024, 8, 30),
        source_uri="https://archives.nseindia.com/products/content/sec_bhavdata_full_30082024.csv",
    )
    assert "IDEA" in parsed
    assert parsed["IDEA"].volume == 4_213_707_883
    assert parsed["IDEA"].close == Decimal("15.64")

    class _StubNseAdapter(NseDeliveryAdapter):
        def fetch_bhavdata_ohlcv(self, trade_date: date):
            return parsed, parsed_meta

    with isolated_db() as s:
        idea = NseSwingInstrument(
            trading_symbol="IDEA",
            source_symbol="IDEA",
            company_name="Vodafone Idea Limited",
            exchange="NSE",
            isin="INE669E01016",
            series="EQ",
            security_type="MAINBOARD_EQUITY",
            instrument_status="ACTIVE",
            provider_instrument_key="NSE_EQ|INE669E01016",
        )
        s.add(idea)
        s.flush()

        # Pre-existing active NEGATIVE_VOLUME DQ event
        s.add(NseSwingDataQualityEvent(
            severity="ERROR",
            dataset="DAILY_STOCK_BARS",
            symbol="IDEA",
            trade_date=date(2024, 8, 30),
            quality_code="NEGATIVE_VOLUME",
            lifecycle_status="ACTIVE",
            message=f"Negative volume {corrupted_int32_vol} from Upstox V3.",
            source_name="upstox_v3_daily",
        ))
        s.commit()

        res = recover_quarantined_bar_from_nse_bhavdata(
            s,
            idea.id,
            "IDEA",
            date(2024, 8, 30),
            delivery_adapter=_StubNseAdapter(),
            raw_provider_volume=corrupted_int32_vol,
        )
        assert res["recovered_volume"] == 4_213_707_883
        assert "2^32" in res["overflow_proof"]

        # Verify persisted bar has exact positive 64-bit volume (NEVER zeroed!)
        bar = s.scalar(
            select(NseSwingDailyStockBar).where(
                NseSwingDailyStockBar.instrument_id == idea.id,
                NseSwingDailyStockBar.trade_date == date(2024, 8, 30),
            )
        )
        assert bar is not None
        assert bar.volume == 4_213_707_883
        assert bar.quality_status == "VALID"
        assert bar.source_id == "nse_sec_bhavdata_full_recovery"

        # Verify DQ lifecycle: old NEGATIVE_VOLUME -> RESOLVED, raw overflow provenance -> QUARANTINED
        events = s.scalars(select(NseSwingDataQualityEvent).where(NseSwingDataQualityEvent.symbol == "IDEA")).all()
        statuses = {ev.quality_code: ev.lifecycle_status for ev in events}
        assert statuses.get("NEGATIVE_VOLUME") == "RESOLVED"
        assert "QUARANTINED" in {ev.lifecycle_status for ev in events}


# =============================================================================
# 4. PART A3 — RR Series REITs (BIRET / BAGMANE / EMBASSY) Excluded as BLOCKED
# =============================================================================


def test_rr_reit_retains_membership_and_is_blocked_at_elig002_never_data_incomplete() -> None:
    cfg = load_swing_config()
    p3_cfg = load_phase3_config()
    td = date(2026, 12, 1)

    biret_member = {
        "security_key": "reit-biret",
        "instrument_id": "reit-biret",
        "symbol": "BIRET",
        "company_name": "Brookfield India Real Estate Trust",
        "isin": "INE0FDU25010",
        "series": "RR",
        "security_type": "REIT_NON_EQUITY",
        "instrument_status": "UNSUPPORTED_ASSET_CLASS",
        "provider_instrument_key": "NSE_EQ|INE0FDU25010",
        "memberships": ["NIFTY_SMALLCAP_250"],
        "industry": "Realty",
    }

    # 1. ScanOrchestrator evaluator (`evaluate_stock_and_build_report`) must classify BIRET as BLOCKED (ELIG-002), NOT DATA_INCOMPLETE!
    ev = evaluate_stock_and_build_report(
        member=biret_member,
        features=compute_stock_features([], min_history_sessions=200),
        benchmark_mapping={
            "primary_benchmark_id": "NIFTY_SMALLCAP_250",
            "benchmark_type": "PARENT_INDEX_PROXY",
            "is_proxy": True,
            "mapping_reason": "Fallback",
        },
        market_report={
            "as_of_date": td.isoformat(),
            "market_regime": "STRONG_UPTREND",
            "market_score": 10.0,
            "indices": [],
        },
        percentiles=compute_universe_percentiles({}, {}),
        cfg=cfg,
        trade_date=td,
        surveillance=None,
        derivatives=None,
        corporate_events=[],
        deals=[],
        corporate_events_feed_verified=False,
    )
    assert ev["state"] == "BLOCKED"
    failed_ids = {r["rule_id"] for r in ev["failed_rules"]}
    assert "ELIG-002" in failed_ids
    assert ev["insight_report"]["header_and_decision"]["series"] == "RR"
    assert ev["insight_report"]["header_and_decision"]["security_type"] == "REIT_NON_EQUITY"

    # 2. Phase 3 (`evaluate_hard_gates` + `classify_outcome_and_explain`) must ALSO classify BIRET as BLOCKED!
    hg = evaluate_hard_gates(
        member=biret_member,
        feature_snap=None,
        scan_session=td,
        cfg=p3_cfg,
    )
    assert hg["gates"]["ELIG-002"]["status"] == FilterStatus.FAIL.value
    outcome = classify_outcome_and_explain(
        symbol="BIRET",
        hard_gate_res=hg,
        setup_res={
            "filters": {f"SETUP-{i:03d}": {"status": FilterStatus.UNKNOWN.value} for i in range(1, 13)},
            "reasons": [],
            "all_12_passed": False,
            "is_pre_breakout_proximity": False,
            "market_incomplete": False,
            "market_suppressed": False,
            "delivery_missing": True,
            "proxy_blocked_sector": False,
        },
        score_res={
            "provisional_score_points": Decimal("0"),
            "provisional_score_available_points": Decimal("0"),
            "final_score_out_of_100": None,
            "phase4_resolved": False,
            "score_band": None,
            "extra_reasons": [],
        },
        preliminary_risk={"stop_distance_feasible": False, "reward_feasible": False},
        cfg=p3_cfg,
        scan_session_iso=td.isoformat(),
        feature_snapshot_id=None,
    )
    assert outcome["outcome_status"] == OutcomeStatus.BLOCKED.value
    assert outcome["primary_reason_code"] in {"SECURITY_TYPE_NOT_ALLOWED", "SECURITY_SERIES_NOT_ALLOWED"}


# =============================================================================
# 5. PARTS D & E — Excluded Count Separation (Never 501!) & Historical Scan Replay
# =============================================================================


def test_excluded_count_excludes_provisional_and_historical_scans_reproduce_insight_reports(isolated_db, monkeypatch) -> None:
    from app.api import nse_swing as api_mod

    monkeypatch.setattr(api_mod, "SessionLocal", isolated_db)

    with isolated_db() as s:
        # Seed 4 stocks across all key terminal states
        stocks = [
            NseSwingInstrument(trading_symbol="LUPIN", source_symbol="LUPIN", company_name="Lupin Ltd", exchange="NSE", isin="INE326A01037", series="EQ", security_type="MAINBOARD_EQUITY", instrument_status="ACTIVE", provider_instrument_key="NSE_EQ|INE326A01037"),
            NseSwingInstrument(trading_symbol="INFY", source_symbol="INFY", company_name="Infosys Ltd", exchange="NSE", isin="INE009A01021", series="EQ", security_type="MAINBOARD_EQUITY", instrument_status="ACTIVE", provider_instrument_key="NSE_EQ|INE009A01021"),
            NseSwingInstrument(trading_symbol="BIRET", source_symbol="BIRET", company_name="Brookfield REIT", exchange="NSE", isin="INE0FDU25010", series="RR", security_type="REIT_NON_EQUITY", instrument_status="UNSUPPORTED_ASSET_CLASS", provider_instrument_key="NSE_EQ|INE0FDU25010"),
            NseSwingInstrument(trading_symbol="FRACTAL", source_symbol="FRACTAL", company_name="Fractal Analytics", exchange="NSE", isin="INE999A01010", series="EQ", security_type="MAINBOARD_EQUITY", instrument_status="ACTIVE", provider_instrument_key="NSE_EQ|INE999A01010"),
        ]
        s.add_all(stocks)
        s.flush()
        by_sym = {x.trading_symbol: x for x in stocks}

        # Create TWO distinct historical scan runs (Nov 30 vs Dec 1)
        run_old = NseSwingScanRun(
            id="scan-run-2026-11-30",
            trade_date=date(2026, 11, 30),
            strategy_id="nse_swing_v1",
            strategy_version="1.0.0",
            config_hash="hash_old",
            status="PARTIAL",
            expected_instruments=4,
            processed_instruments=4,
            failed_instruments=0,
            completion_pct=100.0,
            market_regime="SIDEWAYS_MIXED",
            market_score=6.0,
            state_counts_json=json.dumps({"REJECTED": 2, "BLOCKED": 1, "DATA_INCOMPLETE": 1}),
        )
        run_new = NseSwingScanRun(
            id="scan-run-2026-12-01",
            trade_date=date(2026, 12, 1),
            strategy_id="nse_swing_v1",
            strategy_version="1.0.0",
            config_hash="hash_new",
            status="PARTIAL",
            expected_instruments=4,
            processed_instruments=4,
            failed_instruments=0,
            completion_pct=100.0,
            market_regime="STRONG_UPTREND",
            market_score=10.0,
            state_counts_json=json.dumps({"PROVISIONAL_CANDIDATE": 1, "REJECTED": 1, "BLOCKED": 1, "DATA_INCOMPLETE": 1}),
        )
        s.add_all([run_old, run_new])
        s.flush()

        def _add_eval(run_id: str, sym: str, state: str, score: float, failed: list[dict[str, Any]], summary: str) -> None:
            inst = by_sym[sym]
            s.add(NseSwingStockResult(
                run_id=run_id,
                instrument_id=inst.id,
                symbol=sym,
                company_name=inst.company_name,
                index_memberships_json=json.dumps(["NIFTY_50"]),
                primary_benchmark_id="NIFTY_50",
                benchmark_type="BROAD_MARKET",
                state=state,
                score=score,
                raw_score=score,
                score_band="Provisional" if state == "PROVISIONAL_CANDIDATE" else "Weak",
                data_coverage_pct=100.0 if state != "DATA_INCOMPLETE" else 60.0,
                essential_data_complete=(state != "DATA_INCOMPLETE"),
                last_close=1000.0,
                return_5d_pct=3.5,
                rs_vs_nifty_5d_pct=2.1,
                volume_ratio_20d=2.2,
                delivery_ratio_20d=1.4,
                score_breakdown_json=json.dumps({"categories": {}}),
                decision_summary=summary,
                insight_report_json=json.dumps({
                    "header_and_decision": {
                        "symbol": sym,
                        "series": inst.series,
                        "security_type": inst.security_type,
                        "state": state,
                        "score": score,
                    },
                    "data_lineage_and_versions": {"run_id": run_id},
                }),
            ))
            for fr in failed:
                s.add(NseSwingRuleResult(
                    run_id=run_id,
                    instrument_id=inst.id,
                    symbol=sym,
                    rule_id=fr["rule_id"],
                    category="ELIGIBILITY" if fr["rule_id"].startswith("ELIG") else "SETUP",
                    passed=False,
                    severity=fr["severity"],
                    message=fr["message"],
                    reconsider_when="Reconsider when rule passes.",
                ))

        # Run 1 (Nov 30): LUPIN was REJECTED (score 52.0)
        _add_eval("scan-run-2026-11-30", "LUPIN", "REJECTED", 52.0, [{"rule_id": "SETUP-009", "severity": "REJECT", "message": "No breakout"}], "Nov 30 rejected")
        _add_eval("scan-run-2026-11-30", "INFY", "REJECTED", 48.0, [{"rule_id": "SETUP-009", "severity": "REJECT", "message": "No breakout"}], "Nov 30 rejected")
        _add_eval("scan-run-2026-11-30", "BIRET", "BLOCKED", 0.0, [{"rule_id": "ELIG-002", "severity": "BLOCK", "message": "RR REIT"}], "RR REIT blocked")
        _add_eval("scan-run-2026-11-30", "FRACTAL", "DATA_INCOMPLETE", 0.0, [{"rule_id": "ELIG-003", "severity": "DATA_INCOMPLETE", "message": "195 < 200"}], "<200d")

        # Run 2 (Dec 1): LUPIN promoted to PROVISIONAL_CANDIDATE (score 79.5)
        _add_eval("scan-run-2026-12-01", "LUPIN", "PROVISIONAL_CANDIDATE", 79.5, [], "Dec 1 provisional breakout")
        _add_eval("scan-run-2026-12-01", "INFY", "REJECTED", 55.0, [{"rule_id": "SETUP-009", "severity": "REJECT", "message": "No breakout"}], "Dec 1 rejected")
        _add_eval("scan-run-2026-12-01", "BIRET", "BLOCKED", 0.0, [{"rule_id": "ELIG-002", "severity": "BLOCK", "message": "RR REIT"}], "RR REIT blocked")
        _add_eval("scan-run-2026-12-01", "FRACTAL", "DATA_INCOMPLETE", 0.0, [{"rule_id": "ELIG-003", "severity": "DATA_INCOMPLETE", "message": "195 < 200"}], "<200d")
        s.commit()

    client = TestClient(app)

    # Verify Excluded count on Dec 1 is strictly 3 (NOT 4!) because LUPIN is PROVISIONAL_CANDIDATE
    rej_resp = client.get("/api/nse-swing/scans/scan-run-2026-12-01/rejections")
    assert rej_resp.status_code == 200
    rej = rej_resp.json()
    assert rej["universe_total_stocks"] == 4
    assert rej["unique_excluded_stocks"] == 3  # 1 REJECTED + 1 BLOCKED + 1 DATA_INCOMPLETE (excludes LUPIN!)
    assert rej["unique_rejected_stocks"] == 1
    assert rej["unique_blocked_stocks"] == 1
    assert rej["unique_data_incomplete_stocks"] == 1
    assert rej["provisional_pending_research_count"] == 1
    assert "LUPIN" not in {x["symbol"] for x in rej["items"]}

    # Verify historical scan replay: LUPIN returns distinct immutable point-in-time Insight Reports per run_id!
    old_det = client.get("/api/nse-swing/scans/scan-run-2026-11-30/stock/LUPIN").json()
    new_det = client.get("/api/nse-swing/scans/scan-run-2026-12-01/stock/LUPIN").json()
    assert old_det["state"] == "REJECTED"
    assert old_det["score"] == 52.0
    assert old_det["trade_date"] == "2026-11-30"
    assert new_det["state"] == "PROVISIONAL_CANDIDATE"
    assert new_det["score"] == 79.5
    assert new_det["trade_date"] == "2026-12-01"

    # Verify rejected, blocked REIT, and data-incomplete stocks ALL have complete Insight Reports
    for sym, expected_state in [("INFY", "REJECTED"), ("BIRET", "BLOCKED"), ("FRACTAL", "DATA_INCOMPLETE")]:
        det = client.get(f"/api/nse-swing/scans/scan-run-2026-12-01/stock/{sym}").json()
        assert det["state"] == expected_state
        assert det["insight_report"]["header_and_decision"]["symbol"] == sym


# =============================================================================
# 6. PART F — Max 5 NSE Trading Sessions (Not Calendar Days) & Paper-Only Scope
# =============================================================================


def test_five_trading_session_exit_uses_nse_trading_days_and_no_live_order_routes() -> None:
    # Friday 2026-11-27 entry (Session 1) + 4 more NSE trading sessions = Thursday 2026-12-03 (skips Sat/Sun!)
    entry_session = date(2026, 11, 27)  # Friday
    session_5_exit = default_calendar.add_trading_sessions(entry_session, 4)
    assert session_5_exit == date(2026, 12, 3)
    assert (session_5_exit - entry_session).days == 6  # 6 calendar days == 5 NSE trading sessions!
    sessions_held = default_calendar.get_trading_days(entry_session, session_5_exit)
    assert len(sessions_held) == 5

    # Verify ZERO live broker order routes exist in FastAPI app
    paths = [getattr(r, "path", "") for r in app.routes]
    for p in paths:
        lower_p = p.lower()
        assert "/live-order" not in lower_p
        assert "/place-order" not in lower_p
        assert "/broker/order" not in lower_p
