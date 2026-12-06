"""Comprehensive Phase 6 Acceptance, Point-in-Time Backtest, RBAC, Resilience, 2xU Load & Backup-Restore Suite.

Verifies REL-001 through REL-024:
1. Unified 6-config manifest, fail-closed scope guards, static security/secret/zero-live-order scan & OpenAPI check.
2. End-to-end daily orchestrator (calendar guard, WAITING_FOR_SOURCE, partition failure + secret redaction + retry,
   immutable completed snapshot protection, idempotency, terminal vs data-completeness coverage).
3. Point-in-time backtesting (DAILY_BAR_SELECTION_ONLY guard, PIT universe membership, PIT event timing,
   chronological walk-forward folds + >=5 session embargo + untouched holdout, slippage/cost sensitivity,
   Nifty 50 benchmark, COST_MODEL_UNVERIFIED label, experiment preservation, 60-session/100-trade paper gate).
4. Versioned `/api/v1` APIs, RBAC matrix (ANALYST/OPERATOR/APPROVER/ADMIN), secret-redacted audit log,
   config proposal & backtest-gated promotion, XSS sanitization, pagination bounds & CSV export.
5. Resilience primitives (token bucket, bounded retry with jitter, circuit breaker) & encrypted backup/restore drill.
6. 2x Universe Load Benchmark (1,200 unique securities) + measured API p95 latencies vs Section 6 targets.
"""
from __future__ import annotations

import copy
import json
import statistics
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import config as app_config
from app.main import app as fastapi_app
from app.platform import api_v1 as v1_mod
from app.platform.backtesting import (
    FillFidelityLevel,
    Phase6BacktestService,
    build_chronological_walk_forward_splits,
    filter_point_in_time_events,
    resolve_point_in_time_universe_symbols,
)
from app.platform.config import (
    FORBIDDEN_SCOPE_GUARDS,
    build_unified_config_manifest,
    load_phase6_config,
    validate_phase6_config,
)
from app.platform.models import (
    PlatformAuditEvent,
    PlatformBacktestExperiment,
    PlatformDailyRun,
    PlatformDailyRunPartition,
)
from app.platform.orchestrator import DailyPlatformOrchestrator, DailyRunStatus
from app.platform.resilience import (
    ProviderCircuitBreaker,
    ProviderCircuitOpenError,
    ProviderRateLimitExceeded,
    ProviderTokenBucket,
    execute_with_bounded_retry,
)
from app.research.sources import FixtureSourceAdapter
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexConstituent,
    NseSwingIndexSnapshot,
    NseSwingInstrument,
    NseSwingSurveillanceDaily,
)
from app.services.nse_swing.universe_service import ensure_index_definitions
from app.storage.database import Base, _run_schema_migrations
from app.trading.config import load_phase5_config
from app.trading.cost_model import ensure_default_cost_schedule
from app.trading.models import TradingPaperPosition, TradingPlanSnapshot
from app.trading.paper_simulator import record_paper_entry_fill

IST = ZoneInfo("Asia/Kolkata")


def _ist(d: date, h: int, m: int) -> datetime:
    return datetime(d.year, d.month, d.day, h, m, tzinfo=IST)


def _build_sqlite_sf(db_path: Path):
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    _run_schema_migrations(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False)


def _trading_dates(count: int, end_date: date = date(2026, 11, 20)) -> list[date]:
    days = default_calendar.get_trading_days(end_date - timedelta(days=int(count * 1.7) + 30), end_date)
    return days[-count:]


def _seed_universe_fast(
    sf,
    *,
    stocks_spec: list[dict],
    session_count: int = 265,
    scan_date: date = date(2026, 11, 20),
) -> tuple[dict[str, dict], dict[str, dict]]:
    """Fast batched Phase 1 universe seeder supporting 20 to 1,200+ securities."""
    days = _trading_dates(session_count, scan_date)
    quotes_by_key: dict[str, dict] = {}
    meta_by_sym: dict[str, dict] = {}

    with sf() as s:
        idx_defs = ensure_index_definitions(s)
        snap_by_code = {}
        for code in ALLOWED_INDICES:
            sn = NseSwingIndexSnapshot(
                index_id=idx_defs[code].id,
                as_of_date=scan_date,
                source_name="FIXTURE_P6",
                source_uri=f"https://fixture.local/{code}",
                source_checksum=f"chk_{code}_{scan_date.isoformat()}",
                parser_version="p6-v1",
                row_count_received=0,
                row_count_accepted=0,
                status="IMPORTED",
                is_active=True,
            )
            s.add(sn)
            s.flush()
            snap_by_code[code] = sn

        # Index daily bars
        idx_rows = []
        for code in ALLOWED_INDICES:
            idx_id = idx_defs[code].id
            slope = 0.0010 if code == "NIFTY_50" else 0.0014
            base = 20000.0 if code == "NIFTY_50" else 10000.0
            for i, d in enumerate(days):
                c = base * (1.0 + slope * i)
                idx_rows.append(
                    {
                        "index_id": idx_id,
                        "trade_date": d,
                        "interval": "1d",
                        "open": Decimal(f"{c * 0.998:.2f}"),
                        "high": Decimal(f"{c * 1.004:.2f}"),
                        "low": Decimal(f"{c * 0.996:.2f}"),
                        "close": Decimal(f"{c:.2f}"),
                        "volume": None,
                        "source_id": "FIXTURE_IDX",
                        "raw_record_hash": f"ix_{code}_{d.isoformat()}",
                    }
                )
        s.bulk_insert_mappings(NseSwingDailyIndexBar, idx_rows)

        # Instruments & Constituents
        inst_objs = []
        for idx_num, spec in enumerate(stocks_spec):
            sym = spec["symbol"]
            isin = spec.get("isin") or f"INE{idx_num:06d}019"
            inst = NseSwingInstrument(
                trading_symbol=sym,
                source_symbol=sym,
                company_name=spec.get("company_name") or f"{sym} Corp Ltd",
                exchange="NSE",
                isin=isin,
                series="EQ",
                security_type="EQUITY",
                industry=spec.get("industry") or "Information Technology",
                tick_size=Decimal("0.05"),
                lot_size=1,
                instrument_status="ACTIVE",
            )
            s.add(inst)
            inst_objs.append((inst, spec))
        s.flush()

        const_rows = []
        bar_rows = []
        deliv_rows = []
        surv_rows = []

        for inst, spec in inst_objs:
            sym = inst.trading_symbol
            memberships = spec.get("memberships") or ["NIFTY_50", "NIFTY_IT"]
            for code in memberships:
                const_rows.append(
                    {
                        "snapshot_id": snap_by_code[code].id,
                        "index_id": idx_defs[code].id,
                        "instrument_id": inst.id,
                        "source_symbol": sym,
                        "source_company_name": inst.company_name,
                        "source_isin": inst.isin,
                        "industry": inst.industry,
                    }
                )
                snap_by_code[code].row_count_received += 1
                snap_by_code[code].row_count_accepted += 1

            profile = spec.get("profile", "STRONG_LEADER")
            base_px = float(spec.get("base_price", 500.0))
            anchor = base_px * (1.0 + 0.0012 * (session_count - 25))
            last_close = base_px

            for i, d in enumerate(days):
                if profile == "STRONG_LEADER":
                    if session_count - 120 <= i <= session_count - 95:
                        bump = 1.0 + 0.095 * (1.0 - abs(i - (session_count - 107)) / 15.0)
                        c = anchor * bump
                        h, l, vol, dp = c * 1.008, c * 0.994, 350_000, 44.0
                    elif i < session_count - 25:
                        c = base_px * (1.0 + 0.0012 * i)
                        h, l, vol, dp = c * 1.006, c * 0.994, 350_000, 44.0
                    elif i < session_count - 1:
                        step = i - (session_count - 25)
                        c = anchor * (1.0 + 0.0018 * step)
                        h, l, vol, dp = c * 1.003, c * 0.996, 350_000, 45.0
                    else:
                        prev_hi = anchor * (1.0 + 0.0018 * 23) * 1.003
                        c = prev_hi * 1.009
                        h, l, vol, dp = c * 1.002, prev_hi * 0.998, 950_000, 64.0
                else:
                    c = base_px * (1.0 - 0.0008 * i)
                    h, l, vol, dp = c * 1.005, c * 0.995, 250_000, 35.0

                o = c * 0.997
                last_close = c
                bar_rows.append(
                    {
                        "instrument_id": inst.id,
                        "trade_date": d,
                        "interval": "1d",
                        "open": Decimal(f"{o:.2f}"),
                        "high": Decimal(f"{h:.2f}"),
                        "low": Decimal(f"{l:.2f}"),
                        "close": Decimal(f"{c:.2f}"),
                        "adjusted_open": Decimal(f"{o:.2f}"),
                        "adjusted_high": Decimal(f"{h:.2f}"),
                        "adjusted_low": Decimal(f"{l:.2f}"),
                        "adjusted_close": Decimal(f"{c:.2f}"),
                        "volume": vol,
                        "turnover": Decimal(f"{c * vol:.2f}"),
                        "adjustment_status": "ADJUSTED",
                        "source_id": "FIXTURE_EQ",
                        "raw_record_hash": f"eq_{sym}_{d.isoformat()}",
                    }
                )
                if i >= session_count - 26 and not spec.get("omit_delivery"):
                    deliv_rows.append(
                        {
                            "instrument_id": inst.id,
                            "trade_date": d,
                            "total_traded_quantity": vol,
                            "deliverable_quantity": int(vol * dp / 100.0),
                            "published_delivery_pct": dp,
                            "calculated_delivery_pct": dp,
                            "delivery_pct": dp,
                            "traded_value": Decimal(f"{c * vol:.2f}"),
                            "source_id": "FIXTURE_DELIV",
                            "raw_record_hash": f"dlv_{sym}_{d.isoformat()}",
                        }
                    )

            surv_rows.append(
                {
                    "instrument_id": inst.id,
                    "trade_date": scan_date,
                    "band_pct": 20.0,
                    "asm_stage": None,
                    "gsm_stage": None,
                    "esm_flag": False,
                    "trade_to_trade": False,
                    "periodic_call_auction": False,
                    "suspended": False,
                    "source_id": "FIXTURE_SURV",
                }
            )
            quotes_by_key[inst.id] = {
                "best_bid": round(last_close - 0.10, 2),
                "best_ask": round(last_close + 0.10, 2),
                "observed_at": datetime.now(timezone.utc),
            }
            meta_by_sym[sym] = {"instrument_id": inst.id, "isin": inst.isin, "last_close": round(last_close, 2)}

        s.bulk_insert_mappings(NseSwingIndexConstituent, const_rows)
        # Insert bars in chunks to stay memory-bounded
        for i in range(0, len(bar_rows), 5000):
            s.bulk_insert_mappings(NseSwingDailyStockBar, bar_rows[i : i + 5000])
        for i in range(0, len(deliv_rows), 5000):
            s.bulk_insert_mappings(NseSwingDailyDelivery, deliv_rows[i : i + 5000])
        s.bulk_insert_mappings(NseSwingSurveillanceDaily, surv_rows)
        s.commit()

    return quotes_by_key, meta_by_sym


# =============================================================================
# 1. Config Manifest, Scope Guards, Static Security Scan & Zero Live Orders
# =============================================================================


def test_phase6_config_manifest_scope_guards_and_static_security_scan():
    cfg = load_phase6_config()
    assert cfg.version == "6.0.0"
    manifest = build_unified_config_manifest()
    assert manifest["all_present"] is True
    assert manifest["config_count"] == 6

    # Every single forbidden scope guard MUST fail closed if set True
    for flag in FORBIDDEN_SCOPE_GUARDS:
        bad = copy.deepcopy(cfg.raw)
        bad["scope_guards"][flag] = True
        with pytest.raises(ValueError, match=flag):
            validate_phase6_config(bad)

    # Embargo < 5, daily_bar_only validating intraday, and in_memory_fallback MUST fail closed
    for mut in (
        lambda r: r["backtesting"].__setitem__("embargo_sessions_minimum", 3),
        lambda r: r["backtesting"].__setitem__("daily_bar_only_can_validate_intraday_entry", True),
        lambda r: r["resilience"].__setitem__("in_memory_fallback_for_paper_ledger", True),
        lambda r: r["release"].__setitem__("go_live_order_execution", True),
    ):
        bad = copy.deepcopy(cfg.raw)
        mut(bad)
        with pytest.raises(ValueError):
            validate_phase6_config(bad)

    # Run static security & zero-live-order scanner across real repository + frontend
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from security_and_scope_scan import run_security_and_scope_scan

    scan = run_security_and_scope_scan(frontend_only=False)
    assert scan["scan_passed"] is True, f"Security scan found issues: {scan['findings']}"
    assert scan["scanned_files"] >= 40

    # Verify all `/api/v1` routes mounted cleanly with zero live broker order endpoints
    paths = sorted(fastapi_app.openapi()["paths"].keys())
    v1_paths = [p for p in paths if p.startswith("/api/v1/")]
    assert len(v1_paths) >= 24
    forbidden = [p for p in v1_paths if any(tok in p.lower() for tok in ("broker", "place_order", "modify_order", "buy", "sell"))]
    assert forbidden == []


# =============================================================================
# 2. End-to-End Daily Orchestrator: Calendar, Waiting, Failure/Retry & Idempotency
# =============================================================================


def test_phase6_end_to_end_orchestrator_coverage_idempotency_waiting_and_partition_retry(tmp_path: Path):
    _, sf = _build_sqlite_sf(tmp_path / "p6_orch.db")
    scan_dt = date(2026, 11, 20)
    prev_dt = default_calendar.add_trading_sessions(scan_dt, -1)
    exp_dt = date(2026, 11, 26)

    stocks = [
        {"symbol": "ORCH_LEAD1", "memberships": ["NIFTY_50", "NIFTY_IT", "NIFTY_NEXT_50"], "industry": "IT"},
        {"symbol": "ORCH_LEAD2", "memberships": ["NIFTY_50", "NIFTY_AUTO"], "industry": "Auto"},
        {"symbol": "ORCH_LEAD3", "memberships": ["NIFTY_50", "NIFTY_PHARMA"], "industry": "Pharma"},
        {"symbol": "ORCH_LEAD4", "memberships": ["NIFTY_50", "NIFTY_METAL"], "industry": "Metals"},
        {"symbol": "ORCH_BLK01", "memberships": ["NIFTY_50", "NIFTY_BANK"], "industry": "Banking"},
        {"symbol": "ORCH_WEAK1", "memberships": ["NIFTY_SMALLCAP_250"], "industry": "Auto", "profile": "WEAK_LAGGARD"},
        {"symbol": "ORCH_INC01", "memberships": ["NIFTY_MIDCAP_150"], "industry": "Pharma", "omit_delivery": True},
    ]
    quotes, meta = _seed_universe_fast(sf, stocks_spec=stocks, scan_date=scan_dt)
    now_iso = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc).isoformat()

    p4_adapters = {
        "NSE_ANNOUNCEMENTS": FixtureSourceAdapter("NSE_ANNOUNCEMENTS", records=[
            {"external_id": "A1", "symbol": "ORCH_LEAD1", "title": "Major Order Win Rs 1500 Cr", "body": "Won Rs 1500 Cr contract.", "published_at": now_iso, "source_url": "https://nseindia.com/a1"},
            {"external_id": "A2", "symbol": "ORCH_BLK01", "title": "<script>alert('xss')</script>Resignation of Statutory Auditor", "body": "Auditor resigned immediately.", "published_at": now_iso, "source_url": "https://nseindia.com/a2"},
        ]),
        "BSE_CORPORATE_FILINGS": FixtureSourceAdapter("BSE_CORPORATE_FILINGS", records=[]),
        "NSE_FINANCIAL_RESULTS": FixtureSourceAdapter("NSE_FINANCIAL_RESULTS", records=[]),
        "NSE_BOARD_MEETINGS": FixtureSourceAdapter("NSE_BOARD_MEETINGS", records=[]),
        "NSE_CORPORATE_ACTIONS": FixtureSourceAdapter("NSE_CORPORATE_ACTIONS", records=[]),
        "NSE_FO_UDIFF_BHAVCOPY": FixtureSourceAdapter("NSE_FO_UDIFF_BHAVCOPY", records=[
            {"symbol": "ORCH_LEAD1", "session_date": prev_dt, "expiry_date": exp_dt, "futures_close": meta["ORCH_LEAD1"]["last_close"] * 0.985, "open_interest_units": 500000, "lot_size": 500, "spot_close": meta["ORCH_LEAD1"]["last_close"]},
            {"symbol": "ORCH_LEAD1", "session_date": scan_dt, "expiry_date": exp_dt, "futures_close": meta["ORCH_LEAD1"]["last_close"] * 1.006, "open_interest_units": 590000, "lot_size": 500, "spot_close": meta["ORCH_LEAD1"]["last_close"]},
        ]),
        "NSE_FO_PARTICIPANT_OI": FixtureSourceAdapter("NSE_FO_PARTICIPANT_OI", records=[]),
        "NSE_MWPL_BAN_LIST": FixtureSourceAdapter("NSE_MWPL_BAN_LIST", records=[]),
        "NSE_BULK_BLOCK_DEALS": FixtureSourceAdapter("NSE_BULK_BLOCK_DEALS", records=[]),
    }

    orch = DailyPlatformOrchestrator(session_factory=sf)

    # 1. Non-trading holiday rejected cleanly
    with pytest.raises(ValueError, match="not a valid NSE trading session"):
        orch.run_daily_workflow(date(2026, 11, 24))

    # 2. Source finality not yet met -> WAITING_FOR_SOURCE (never COMPLETED!)
    w_res = orch.run_daily_workflow(
        scan_dt,
        mandatory_sources_final=False,
        source_wait_seconds=12.5,
        quotes_by_security_key=quotes,
    )
    assert w_res["status"] == DailyRunStatus.WAITING_FOR_SOURCE.value
    assert w_res["source_wait_seconds"] == 12.5
    assert w_res["processing_seconds"] == 0.0

    # 3. Injected retryable Phase 2 failure -> FAILED_RETRYABLE with secret redacted; never COMPLETED!
    f_res = orch.run_daily_workflow(
        scan_dt,
        quotes_by_security_key=quotes,
        phase4_adapters=p4_adapters,
        fno_eligible_symbols={"ORCH_LEAD1"},
        inject_phase_failure="PHASE2_FEATURES",
    )
    assert f_res["status"] == DailyRunStatus.FAILED_RETRYABLE.value
    p2_part = next(p for p in f_res["partitions"] if p["phase_name"] == "PHASE2_FEATURES")
    assert p2_part["status"] == "FAILED_RETRYABLE"
    assert "SECRET_TEST_123" not in (p2_part["last_error"] or "")
    assert "[REDACTED]" in (p2_part["last_error"] or "")

    # 4. Retry failed partition -> completes full Phases 1->2->3->4->5 cleanly!
    ok_res = orch.retry_failed_partitions(
        f_res["run_id"],
        actor="OPS_USER",
        quotes_by_security_key=quotes,
        phase4_adapters=p4_adapters,
        fno_eligible_symbols={"ORCH_LEAD1"},
    )
    assert ok_res["status"] in {DailyRunStatus.COMPLETED.value, DailyRunStatus.COMPLETED_WITH_WARNINGS.value}
    assert ok_res["expected_unique_securities"] == 7
    assert ok_res["terminal_security_count"] == 7
    assert ok_res["terminal_coverage_pct"] == 100.0
    # Data completeness is tracked separately from terminal coverage!
    assert ok_res["data_completeness_pct"] <= 100.0
    assert ok_res["state_counts"]["TRADE_CANDIDATE"] >= 1
    assert ok_res["state_counts"]["BLOCKED"] == 1
    assert ok_res["phase5_plan_count"] >= 1  # Cleared candidates get eligible conditional plans; BLOCKED never does!

    # 5. Re-running identical session/config is strictly idempotent & immutable snapshot cannot be retried
    idem_res = orch.run_daily_workflow(scan_dt, quotes_by_security_key=quotes, phase4_adapters=p4_adapters, fno_eligible_symbols={"ORCH_LEAD1"})
    assert idem_res["idempotent_reused"] is True
    assert idem_res["run_id"] == ok_res["run_id"]

    with pytest.raises(ValueError, match="already immutable"):
        orch.retry_failed_partitions(ok_res["run_id"], actor="OPS_USER")


# =============================================================================
# 3. Point-in-Time Backtesting, Walk-Forward, Embargo, Holdout & Paper Gate
# =============================================================================


def test_phase6_point_in_time_backtesting_walk_forward_embargo_holdout_sensitivity_and_fidelity(tmp_path: Path):
    _, sf = _build_sqlite_sf(tmp_path / "p6_bt.db")

    # 1. Verify Point-in-Time Universe Membership (stock added on 2026-11-10 NOT visible on 2026-10-15!)
    with sf() as s:
        idx_defs = ensure_index_definitions(s)
        inst_old = NseSwingInstrument(trading_symbol="OLDMEM", source_symbol="OLDMEM", company_name="Old Co", exchange="NSE", isin="INE000001011", series="EQ", security_type="EQUITY", instrument_status="ACTIVE")
        inst_new = NseSwingInstrument(trading_symbol="NEWMEM", source_symbol="NEWMEM", company_name="New Co", exchange="NSE", isin="INE000002011", series="EQ", security_type="EQUITY", instrument_status="ACTIVE")
        s.add_all([inst_old, inst_new])
        s.flush()
        sn1 = NseSwingIndexSnapshot(index_id=idx_defs["NIFTY_50"].id, as_of_date=date(2026, 10, 1), source_name="PIT", source_uri="x", source_checksum="c1", parser_version="1", row_count_received=1, row_count_accepted=1, status="IMPORTED", is_active=False)
        sn2 = NseSwingIndexSnapshot(index_id=idx_defs["NIFTY_50"].id, as_of_date=date(2026, 11, 10), source_name="PIT", source_uri="x", source_checksum="c2", parser_version="1", row_count_received=2, row_count_accepted=2, status="IMPORTED", is_active=True)
        s.add_all([sn1, sn2])
        s.flush()
        s.add(NseSwingIndexConstituent(snapshot_id=sn1.id, index_id=idx_defs["NIFTY_50"].id, instrument_id=inst_old.id, source_symbol="OLDMEM", source_company_name="Old Co"))
        s.add(NseSwingIndexConstituent(snapshot_id=sn2.id, index_id=idx_defs["NIFTY_50"].id, instrument_id=inst_old.id, source_symbol="OLDMEM", source_company_name="Old Co"))
        s.add(NseSwingIndexConstituent(snapshot_id=sn2.id, index_id=idx_defs["NIFTY_50"].id, instrument_id=inst_new.id, source_symbol="NEWMEM", source_company_name="New Co"))
        s.commit()

        pit_oct = resolve_point_in_time_universe_symbols(s, date(2026, 10, 15))
        pit_nov = resolve_point_in_time_universe_symbols(s, date(2026, 11, 15))
        assert "OLDMEM" in pit_oct and "NEWMEM" not in pit_oct
        assert "OLDMEM" in pit_nov and "NEWMEM" in pit_nov

    # 2. Verify Point-in-Time Event Filter (future filing invisible before decision cutoff!)
    cutoff = datetime(2026, 10, 15, 10, 0, tzinfo=timezone.utc)
    evts = [
        {"id": "past", "published_at": datetime(2026, 10, 15, 9, 0, tzinfo=timezone.utc), "blocks_new_long": False},
        {"id": "future", "published_at": datetime(2026, 10, 15, 14, 0, tzinfo=timezone.utc), "blocks_new_long": True},
    ]
    vis = filter_point_in_time_events(evts, decision_cutoff=cutoff)
    assert [v["id"] for v in vis] == ["past"]

    # 3. Verify Chronological Walk-Forward Splits + >=5 Session Embargo + Untouched Holdout
    days = _trading_dates(45, date(2026, 11, 20))
    splits = build_chronological_walk_forward_splits(days, embargo_sessions=5, holdout_pct=0.20, num_folds=3)
    assert splits["sufficient_history"] is True
    assert splits["chronological_only"] is True and splits["random_shuffle_disabled"] is True
    assert len(splits["folds"]) >= 2
    assert splits["holdout"]["embargo_before_holdout_sessions"] >= 5
    for f in splits["folds"]:
        assert f["train_end"] < f["embargo_start"] <= f["embargo_end"] < f["test_start"]

    # 4. Build 10 realistic chronological historical setups across the 45-day span (including winners, stop-loss, gap-stop, future event)
    setups = []
    bench = {d: Decimal(f"{24000 + i * 25:.2f}") for i, d in enumerate(days)}
    sample_indices = [4, 10, 15, 20, 24, 28, 32, 36, 39, 41]
    for k, idx in enumerate(sample_indices):
        sd = days[idx]
        nxt = days[min(len(days) - 1, idx + 1)]
        outcome_win = (k % 3 != 0)
        is_gap = (k == 6)
        b0 = {"bar_id": "b0", "bar_start": _ist(sd, 9, 15), "bar_end": _ist(sd, 9, 30), "interval": "15m", "open": 500.0, "high": 503.0, "low": 498.0, "close": 502.0, "volume": 70000, "is_complete": True}
        b1 = {"bar_id": "b1", "bar_start": _ist(sd, 9, 30), "bar_end": _ist(sd, 9, 45), "interval": "15m", "open": 502.0, "high": 504.0, "low": 501.8, "close": 503.20, "volume": 85000, "is_complete": True}
        b2 = {"bar_id": "b2", "bar_start": _ist(sd, 9, 45), "bar_end": _ist(sd, 10, 0), "interval": "15m", "open": 503.40, "high": 505.0, "low": 503.0, "close": 504.5, "volume": 60000, "is_complete": True}
        prior_stod = [{"session_date": days[max(0, idx - j - 1)], "cumulative_volume": 100_000} for j in range(18)]

        if is_gap:
            post_bars = [{"observation_id": f"p_{k}", "bar_date": nxt, "bar_timestamp": _ist(nxt, 9, 30), "open": 490.0, "high": 493.0, "low": 489.0, "close": 491.0, "is_session_close": False}]
        elif outcome_win:
            post_bars = [{"observation_id": f"p_{k}", "bar_date": nxt, "bar_timestamp": _ist(nxt, 11, 0), "open": 506.0, "high": 516.0, "low": 505.0, "close": 515.0, "is_session_close": False}]
        else:
            post_bars = [{"observation_id": f"p_{k}", "bar_date": nxt, "bar_timestamp": _ist(nxt, 11, 0), "open": 503.0, "high": 504.0, "low": 497.0, "close": 498.0, "is_session_close": False}]

        setups.append(
            {
                "symbol": f"BT_SYM_{k:02d}",
                "sector_group": "IT" if k % 2 == 0 else "Banking",
                "market_regime": "RISK_ON",
                "score_100": 86.0 if k % 2 == 0 else 78.0,
                "session_date": sd,
                "decision_cutoff": _ist(sd, 9, 45).astimezone(timezone.utc),
                "events_with_timestamps": [
                    {"id": "after_cut", "published_at": _ist(sd, 14, 0).astimezone(timezone.utc), "blocks_new_long": True},
                ],
                "breakout_level": Decimal("500.00"),
                "prior_close": Decimal("498.00"),
                "tick_size": Decimal("0.05"),
                "overhead_resistance_price": Decimal("535.00"),
                "median_20d_daily_volume": 200_000,
                "equity_inr": Decimal("300000.00"),
                "session_bars": [b0, b1, b2],
                "trigger_bar_index": 1,
                "prior_same_slot_volumes": prior_stod,
                "next_15m_bar": b2,
                "post_entry_bars": post_bars,
            }
        )

    bt_svc = Phase6BacktestService(session_factory=sf)

    # A. Daily-bar-only mode MUST refuse intraday validation & emit warning
    res_daily = bt_svc.run_point_in_time_experiment(
        experiment_name="Daily Selection Only Check",
        historical_setups=setups,
        benchmark_daily_closes=bench,
        fill_fidelity_level=FillFidelityLevel.DAILY_BAR_SELECTION_ONLY.value,
    )
    assert res_daily["assumptions"]["can_validate_intraday_entry"] is False
    assert any("DAILY_BAR_ONLY_CANNOT_VALIDATE_INTRADAY_ORB" in w for w in res_daily["warnings"])
    assert res_daily["metrics"]["total_trades"] == 0

    # B. 15m Replay with Walk-Forward, Untouched Holdout, Benchmark & Slippage/Cost Stress
    res_15m = bt_svc.run_point_in_time_experiment(
        experiment_name="15m ORB Walk-Forward Validation",
        historical_setups=setups,
        benchmark_daily_closes=bench,
        fill_fidelity_level=FillFidelityLevel.FIFTEEN_MINUTE_BAR_REPLAY.value,
        embargo_sessions=5,
        num_folds=3,
        holdout_pct=0.20,
    )
    assert res_15m["status"] == "COMPLETED"
    assert res_15m["cost_model_label"] == "COST_MODEL_UNVERIFIED"
    assert res_15m["metrics"]["total_trades"] == 10  # Future post-14:00 blocking event did NOT leak!
    assert res_15m["metrics"]["gap_through_stop_count"] == 1
    assert len(res_15m["walk_forward"]) >= 2
    assert res_15m["holdout"]["start_date"] is not None
    sens = res_15m["sensitivity"]
    assert sens["no_cost_diagnostic"]["net_pnl_inr"] > sens["base_1.0x"]["net_pnl_inr"]
    assert sens["base_1.0x"]["net_pnl_inr"] > sens["slippage_1.5x"]["net_pnl_inr"] > sens["slippage_2.0x"]["net_pnl_inr"]
    assert sens["base_1.0x"]["net_pnl_inr"] > sens["cost_stress_1.5x"]["net_pnl_inr"]

    # Both experiments preserved immutably!
    with sf() as s:
        assert len(s.scalars(select(PlatformBacktestExperiment)).all()) == 2

    # Paper validation gate returns EXTEND_OBSERVATION when <60 sessions / <100 trades
    pv = bt_svc.evaluate_paper_validation_readiness()
    assert pv["paper_validation_status"] == "EXTEND_OBSERVATION"
    assert pv["minimum_exchange_sessions"] == 60
    assert pv["minimum_closed_trades"] == 100
    assert pv["thresholds_are_profitability_guarantee"] is False
    assert pv["live_order_execution_enabled"] is False


# =============================================================================
# 4. Versioned `/api/v1` Endpoints, RBAC Matrix, Audit Log, XSS & CSV Export
# =============================================================================


def test_phase6_v1_apis_rbac_audit_config_promotion_xss_sanitization_and_csv_export(tmp_path: Path, monkeypatch):
    _, sf = _build_sqlite_sf(tmp_path / "p6_api.db")
    monkeypatch.setattr(v1_mod, "SessionLocal", sf)
    monkeypatch.setattr(app_config, "RBAC_ADMIN_TOKEN", "tok_admin")
    monkeypatch.setattr(app_config, "RBAC_APPROVER_TOKEN", "tok_approver")
    monkeypatch.setattr(app_config, "RBAC_OPERATOR_TOKEN", "tok_operator")
    monkeypatch.setattr(app_config, "RBAC_ANALYST_TOKEN", "tok_analyst")

    scan_dt = date(2026, 11, 20)
    quotes, _ = _seed_universe_fast(sf, stocks_spec=[
        {"symbol": "API_LEAD", "memberships": ["NIFTY_50", "NIFTY_IT"]},
        {"symbol": "API_XSS", "memberships": ["NIFTY_50", "NIFTY_BANK"]},
    ], scan_date=scan_dt)
    now_iso = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc).isoformat()
    adapters = {
        "NSE_ANNOUNCEMENTS": FixtureSourceAdapter("NSE_ANNOUNCEMENTS", records=[
            {"external_id": "X1", "symbol": "API_XSS", "title": "<script>evil()</script><b>Promoter</b> notice", "body": "Text", "published_at": now_iso, "source_url": "https://nseindia.com/x1"},
        ]),
        "BSE_CORPORATE_FILINGS": FixtureSourceAdapter("BSE_CORPORATE_FILINGS", records=[]),
        "NSE_FINANCIAL_RESULTS": FixtureSourceAdapter("NSE_FINANCIAL_RESULTS", records=[]),
        "NSE_BOARD_MEETINGS": FixtureSourceAdapter("NSE_BOARD_MEETINGS", records=[]),
        "NSE_CORPORATE_ACTIONS": FixtureSourceAdapter("NSE_CORPORATE_ACTIONS", records=[]),
        "NSE_FO_UDIFF_BHAVCOPY": FixtureSourceAdapter("NSE_FO_UDIFF_BHAVCOPY", records=[]),
        "NSE_FO_PARTICIPANT_OI": FixtureSourceAdapter("NSE_FO_PARTICIPANT_OI", records=[]),
        "NSE_MWPL_BAN_LIST": FixtureSourceAdapter("NSE_MWPL_BAN_LIST", records=[]),
        "NSE_BULK_BLOCK_DEALS": FixtureSourceAdapter("NSE_BULK_BLOCK_DEALS", records=[]),
    }
    daily = DailyPlatformOrchestrator(session_factory=sf).run_daily_workflow(
        scan_dt, quotes_by_security_key=quotes, phase4_adapters=adapters, fno_eligible_symbols=set()
    )

    # Seed one completed backtest experiment for config promotion gating
    bt_svc = Phase6BacktestService(session_factory=sf)
    exp = bt_svc.run_point_in_time_experiment(
        experiment_name="Promo Gate Exp",
        historical_setups=[{
            "symbol": "API_LEAD", "session_date": scan_dt, "breakout_level": Decimal("500"),
            "prior_close": Decimal("498"), "tick_size": Decimal("0.05"),
        }],
        fill_fidelity_level=FillFidelityLevel.DAILY_BAR_SELECTION_ONLY.value,
    )

    client = TestClient(fastapi_app)

    # Read endpoints succeed & expose standard v1 envelope
    r_hlth = client.get("/api/v1/system/health")
    assert r_hlth.status_code == 200 and r_hlth.json()["paper_trading_only"] is True
    assert client.get("/api/v1/data/health").status_code == 200
    assert client.get("/api/v1/configurations").status_code == 200
    assert client.get("/api/v1/market/overview").status_code == 200
    assert client.get("/api/v1/scans").status_code == 200
    assert client.get(f"/api/v1/scans/{daily['run_id']}").status_code == 200
    assert client.get(f"/api/v1/scans/{daily['run_id']}/securities?limit=50").status_code == 200
    assert client.get(f"/api/v1/scans/{daily['run_id']}/securities?limit=500").status_code == 422  # Max page size 200 enforced!
    assert client.get("/api/v1/candidates").status_code == 200
    assert client.get("/api/v1/rejections").status_code == 200
    assert client.get("/api/v1/paper/plans").status_code == 200
    assert client.get("/api/v1/paper/positions").status_code == 200
    assert client.get("/api/v1/paper/trades").status_code == 200
    assert client.get("/api/v1/paper/portfolio").status_code == 200
    assert client.get("/api/v1/backtests").status_code == 200
    assert client.get(f"/api/v1/backtests/{exp['experiment_id']}").status_code == 200
    assert client.get(f"/api/v1/backtests/{exp['experiment_id']}/equity").status_code == 200
    assert client.get("/api/v1/securities/API_LEAD/research").status_code == 200
    assert client.get("/api/v1/securities/API_LEAD/history").status_code == 200

    # XSS Sanitization check on untrusted news headline
    r_ev = client.get("/api/v1/securities/API_XSS/evidence")
    assert r_ev.status_code == 200
    hl = r_ev.json()["events"][0]["headline"]
    assert "<script>" not in hl and "evil()" not in hl

    # CSV export includes run_id, as_of_utc, config_manifest_hash & reason codes
    r_csv = client.get(f"/api/v1/scans/{daily['run_id']}/export.csv")
    assert r_csv.status_code == 200
    assert daily["run_id"] in r_csv.text and "config_manifest_hash" in r_csv.text

    # RBAC Enforcement on Mutations:
    # 1. Unauthenticated pause -> 401
    assert client.post("/api/v1/paper/control/pause", json={"reason": "test"}).status_code == 401
    # 2. Analyst cannot pause paper monitor -> 403
    assert client.post(
        "/api/v1/paper/control/pause",
        headers={"X-Role-Token": "tok_analyst", "X-Actor": "alice"},
        json={"reason": "analyst attempt"},
    ).status_code == 403
    # 3. Operator CAN pause and resume paper monitor -> 200
    assert client.post(
        "/api/v1/paper/control/pause",
        headers={"X-Role-Token": "tok_operator", "X-Actor": "ops_bob"},
        json={"reason": "operator check Bearer secret_leak_999"},
    ).status_code == 200
    assert client.post(
        "/api/v1/paper/control/resume",
        headers={"X-Role-Token": "tok_operator", "X-Actor": "ops_bob"},
        json={"reason": "feed verified healthy", "feed_healthy": True},
    ).status_code == 200

    # 4. Operator can PROPOSE config change, CANNOT PROMOTE (403); Approver CAN PROMOTE (200)!
    r_prop = client.post(
        "/api/v1/configurations/phase6_release/propose",
        headers={"X-Role-Token": "tok_operator", "X-Actor": "ops_bob"},
        json={"proposed_version": "6.0.1", "proposed_checksum": "abcdef1234567890", "diff_summary": "Update review note", "reason": "Scheduled governance review"},
    )
    assert r_prop.status_code == 200
    prop_id = r_prop.json()["proposal_id"]

    assert client.post(
        "/api/v1/configurations/phase6_release/promote",
        headers={"X-Role-Token": "tok_operator", "X-Actor": "ops_bob"},
        json={"proposal_id": prop_id, "backtest_experiment_id": exp["experiment_id"], "reason": "operator self-approve"},
    ).status_code == 403

    assert client.post(
        "/api/v1/configurations/phase6_release/promote",
        headers={"X-Role-Token": "tok_approver", "X-Actor": "approver_carol"},
        json={"proposal_id": prop_id, "backtest_experiment_id": exp["experiment_id"], "reason": "Verified backtest evidence"},
    ).status_code == 200

    # 5. Audit log records redacted mutations (never exposes Bearer secret!)
    r_aud = client.get("/api/v1/audit", headers={"X-Role-Token": "tok_operator", "X-Actor": "ops_bob"})
    assert r_aud.status_code == 200
    aud_txt = json.dumps(r_aud.json())
    assert "PROMOTE_CONFIG_CHANGE" in aud_txt
    assert "secret_leak_999" not in aud_txt and "[REDACTED]" in aud_txt


# =============================================================================
# 5. Resilience Primitives & Encrypted Backup / Restore Reconciliation Drill
# =============================================================================


def test_phase6_resilience_token_bucket_retry_breaker_and_encrypted_backup_restore_drill(tmp_path: Path):
    # Token bucket & bounded retry + circuit breaker
    bucket = ProviderTokenBucket(provider_code="NSE_TEST", rate_per_second=100.0, capacity=2.0)
    assert bucket.try_acquire(1.0) is True
    assert bucket.try_acquire(1.0) is True
    with pytest.raises(ProviderRateLimitExceeded):
        bucket.acquire(5.0, max_wait_seconds=0.01)

    attempts_seen = {"n": 0}
    def _flaky():
        attempts_seen["n"] += 1
        if attempts_seen["n"] < 3:
            raise ConnectionError("HTTP 429 transient")
        return "OK"

    val, used = execute_with_bounded_retry(_flaky, max_attempts=3, base_delay_seconds=0.005, rng_seed=42)
    assert val == "OK" and used == 3

    breaker = ProviderCircuitBreaker(provider_code="DOWN_PROV", failure_threshold=2, cooldown_seconds=5.0)
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.is_open is True
    with pytest.raises(ProviderCircuitOpenError):
        breaker.check_allowed()

    # Encrypted Backup, Tamper Detection & Full Ledger Restore Drill on Populated DB
    db_file = tmp_path / "p6_prod_like.db"
    eng, sf = _build_sqlite_sf(db_file)
    with sf() as s:
        sched = ensure_default_cost_schedule(s)
        inst = NseSwingInstrument(trading_symbol="REST01", source_symbol="REST01", company_name="Restore Co", exchange="NSE", isin="INE888888011", series="EQ", security_type="EQUITY", instrument_status="ACTIVE")
        s.add(inst)
        s.flush()
        plan = TradingPlanSnapshot(
            security_id=inst.id, symbol="REST01", company_name="Restore Co",
            source_scan_session=date(2026, 11, 19), session_date=date(2026, 11, 20),
            strategy_id="NSE_SWING_BREAKOUT_LONG_V1", strategy_version="5.0.0", input_snapshot_hash="h_rest",
            phase3_state="TRADE_CANDIDATE", phase4_clearance="CLEARED",
            breakout_level=Decimal("500.00"), prior_close=Decimal("498.00"), tick_size=Decimal("0.05"),
            plan_status="TRIGGER_CONFIRMED", config_hash="cfg_h",
        )
        s.add(plan)
        s.flush()
        record_paper_entry_fill(
            s, plan=plan,
            fill_info={"simulated_fill_price": Decimal("504.00"), "paper_fill_reference": Decimal("503.75"), "slippage_per_share": Decimal("0.25"), "simulated_fill_timestamp": _ist(date(2026, 11, 20), 9, 45), "fill_method": "NEXT_15M_OPEN_APPROX", "fill_quality_label": "NEXT_15M_OPEN_APPROX"},
            stop_price=Decimal("499.00"), quantity=50, equity_at_entry_inr=Decimal("300000"),
            schedule=sched, cfg=load_phase5_config(),
        )
        s.add(PlatformAuditEvent(correlation_id="c1", actor="ops", actor_role="OPERATOR", action="DRILL_SEED", resource_type="DB", status="SUCCESS"))
        s.commit()
    eng.dispose()

    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from backup_restore_drill import run_encrypted_backup_restore_drill

    drill = run_encrypted_backup_restore_drill(db_file, tmp_path / "drill_work", passphrase="strong_test_backup_key_2026")
    print(f"\n[Phase 6 Backup/Restore Drill] passed={drill['drill_passed']} elapsed={drill['elapsed_seconds']}s tamper_caught={drill['tamper_detection_verified']} schema_v={drill['restored_ledger']['max_schema_version']}")
    assert drill["drill_passed"] is True
    assert drill["tamper_detection_verified"] is True
    assert drill["restored_ledger"]["max_schema_version"] == 19
    assert drill["restored_ledger"]["table_counts"]["trading_paper_positions"] == 1
    assert drill["restored_ledger"]["table_counts"]["trading_paper_fills"] == 1
    assert drill["restored_ledger"]["table_counts"]["platform_audit_events"] == 1


# =============================================================================
# 6. 2x Universe Load Benchmark (1,200 Unique Securities) & API p95 Latencies
# =============================================================================


def test_phase6_2x_universe_load_and_api_p95_latency_benchmark(tmp_path: Path, monkeypatch):
    _, sf = _build_sqlite_sf(tmp_path / "p6_load_2x.db")
    monkeypatch.setattr(v1_mod, "SessionLocal", sf)
    scan_dt = date(2026, 11, 20)

    # 1,200 unique securities (= 2.0x typical ~500-600 unique 10-index universe!)
    u2_count = 1200
    stocks = [
        {
            "symbol": f"LOAD{i:04d}",
            "memberships": [ALLOWED_INDICES[i % len(ALLOWED_INDICES)]],
            "industry": "Information Technology" if i % 2 == 0 else "Financial Services",
            "profile": "STRONG_LEADER" if i < 20 else "WEAK_LAGGARD",
        }
        for i in range(u2_count)
    ]
    quotes, _ = _seed_universe_fast(sf, stocks_spec=stocks, session_count=260, scan_date=scan_dt)
    empty_adapters = {
        k: FixtureSourceAdapter(k, records=[])
        for k in (
            "NSE_ANNOUNCEMENTS", "BSE_CORPORATE_FILINGS", "NSE_FINANCIAL_RESULTS",
            "NSE_BOARD_MEETINGS", "NSE_CORPORATE_ACTIONS", "NSE_FO_UDIFF_BHAVCOPY",
            "NSE_FO_PARTICIPANT_OI", "NSE_MWPL_BAN_LIST", "NSE_BULK_BLOCK_DEALS",
        )
    }

    t0 = time.perf_counter()
    res = DailyPlatformOrchestrator(session_factory=sf).run_daily_workflow(
        scan_dt,
        quotes_by_security_key=quotes,
        phase4_adapters=empty_adapters,
        fno_eligible_symbols=set(),
        data_mode="LOAD_BENCHMARK_2XU",
    )
    eod_seconds = round(time.perf_counter() - t0, 3)

    assert res["expected_unique_securities"] == u2_count
    assert res["terminal_security_count"] == u2_count
    assert res["terminal_coverage_pct"] == 100.0
    assert res["status"] in {DailyRunStatus.COMPLETED.value, DailyRunStatus.COMPLETED_WITH_WARNINGS.value}
    # Well within 30 minutes (1800s) target even at 2xU!
    assert eod_seconds < 300.0

    # Measure API p95 latencies over 15 iterations each against the 1,200-stock persisted DB!
    client = TestClient(fastapi_app)
    def _measure_p95(url: str, n: int = 15) -> float:
        times_ms = []
        for _ in range(n):
            ts = time.perf_counter()
            r = client.get(url)
            assert r.status_code == 200
            times_ms.append((time.perf_counter() - ts) * 1000.0)
        times_ms.sort()
        return round(times_ms[int(0.95 * (n - 1))], 2)

    p95_health = _measure_p95("/api/v1/system/health")
    p95_screener = _measure_p95(f"/api/v1/scans/{res['run_id']}/securities?limit=200&offset=0")
    p95_research = _measure_p95("/api/v1/securities/LOAD0001/research")

    print(
        f"\n[Phase 6 2xU Load Benchmark] U2={u2_count} eod_processing={eod_seconds}s "
        f"api_p95_ms(health={p95_health}, screener_200={p95_screener}, stock_research={p95_research})"
    )
    assert p95_health < 500.0
    assert p95_screener < 1000.0
    assert p95_research < 1000.0
