"""Comprehensive Acceptance Suite (17 Mandatory Assertions) for Complete Stock Intelligence
(12 Methods, Patterns, Multi-Timeframe), Rejection-Funnel Audit, and My Swing Workspace.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app as fastapi_app
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES, load_swing_config
from app.services.nse_swing.feature_engine import compute_stock_features
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexConstituent,
    NseSwingIndexDefinition,
    NseSwingIndexSnapshot,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingPortfolioHolding,
    NseSwingScanRun,
    NseSwingStockResult,
    NseSwingWatchlistItem,
    NseSwingWorkspaceAlert,
)
from app.services.nse_swing.rejection_funnel import (
    compute_rejection_funnel,
    run_threshold_sensitivity_diagnostic,
)
from app.services.nse_swing.scan_orchestrator import ScanOrchestrator
from app.services.nse_swing.stock_intelligence import build_complete_stock_intelligence
from app.services.nse_swing.workspace_service import (
    add_to_holding,
    add_to_watchlist,
    build_daily_action_plan,
    compute_nse_holding_sessions,
    create_portfolio_holding,
    evaluate_workspace_alerts,
    get_portfolio_intelligence,
    list_watchlist,
    promote_watchlist_to_portfolio,
    record_partial_exit,
    update_holding_stop,
)
from app.storage.database import Base


def _build_fixture_db():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SF = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, future=True)

    # Create 220 NSE trading days ending 2026-12-01 + 1 future day 2026-12-02 to test zero look-ahead
    tdays = default_calendar.get_last_n_trading_days(date(2026, 12, 1), 260)
    future_d = date(2026, 12, 2)
    all_days = tdays + [future_d]

    with SF() as s:
        # Define all 10 indices
        for idx_code in ALLOWED_INDICES:
            kind = "BROAD_MARKET" if idx_code in {"NIFTY_50", "NIFTY_NEXT_50", "NIFTY_MIDCAP_150", "NIFTY_SMALLCAP_250"} else "SECTOR"
            s.add(NseSwingIndexDefinition(id=idx_code, code=idx_code, display_name=idx_code, index_kind=kind))
            s.add(NseSwingIndexSnapshot(
                id=f"snap_{idx_code}",
                index_id=idx_code,
                as_of_date=tdays[-1],
                source_name="test_csv",
                source_uri=f"https://example.local/{idx_code}.csv",
                source_checksum=f"abc_{idx_code}",
                parser_version="1.0",
                row_count_received=1 if idx_code != "NIFTY_50" else 3,
                row_count_accepted=1 if idx_code != "NIFTY_50" else 3,
                is_active=True,
            ))
            # Index bars including future_d to prove <= trade_date filter holds
            for i, d in enumerate(all_days):
                px = Decimal(str(round(20000.0 + i * 18.0, 2)))
                s.add(NseSwingDailyIndexBar(
                    index_id=idx_code, trade_date=d, interval="1d",
                    open=px, high=px + Decimal("40"), low=px - Decimal("30"), close=px + Decimal("15"),
                    volume=1000000, source_id="test_idx", raw_record_hash=f"h_{idx_code}_{d}",
                ))

        # Stock A: LUPIN (Breakout + Delivery + Intraday 15m up to 2026-12-01 + future 2026-12-02 trap)
        # Stock B: NO_DELIV (Missing delivery on latest date -> NOT_EVALUABLE, never 0)
        # Stock C: BIRET (Series RR REIT -> BLOCKED)
        stocks = [
            ("IID_LUPIN", "LUPIN", "Lupin Ltd", "EQ", "MAINBOARD_EQUITY", "Pharmaceuticals", "NIFTY_PHARMA", True),
            ("IID_NODEL", "NODELIV", "No Delivery Co", "EQ", "MAINBOARD_EQUITY", "Chemicals", "NIFTY_50", False),
            ("IID_BIRET", "BIRET-RR", "Brookfield India REIT", "RR", "REIT", "Realty", "NIFTY_50", False),
        ]
        for iid, sym, comp, ser, stype, ind, idx_c, has_deliv in stocks:
            s.add(NseSwingInstrument(
                id=iid, trading_symbol=sym, source_symbol=sym, company_name=comp,
                series=ser, security_type=stype, industry=ind, provider_instrument_key=f"NSE_EQ|{iid}",
            ))
            s.add(NseSwingIndexConstituent(snapshot_id=f"snap_{idx_c}", index_id=idx_c, instrument_id=iid, source_symbol=sym, source_series=ser, industry=ind))
            if ser != "RR":
                # 260 days ending 2026-12-01 + future day 2026-12-02 trap
                for i, d in enumerate(all_days):
                    base = 1000.0 + i * 1.2
                    if sym == "LUPIN" and d == tdays[-1]:
                        # Confirmed breakout on 2026-12-01!
                        o, h, l, c, v = 1320.0, 1370.0, 1318.0, 1365.0, 3_200_000
                    elif sym == "LUPIN" and d == future_d:
                        # Future trap bar (must NEVER appear when scanning 2026-12-01!)
                        o, h, l, c, v = 1500.0, 1550.0, 1490.0, 1545.0, 9_999_999
                    else:
                        o, h, l, c, v = base - 2.0, base + 6.0, base - 5.0, base + 2.0, 1_000_000
                    s.add(NseSwingDailyStockBar(
                        instrument_id=iid, trade_date=d, interval="1d",
                        open=Decimal(str(round(o, 2))), high=Decimal(str(round(h, 2))),
                        low=Decimal(str(round(l, 2))), close=Decimal(str(round(c, 2))),
                        volume=v, turnover=Decimal(str(round(c * v, 2))),
                        source_id="test_upstox", raw_record_hash=f"bar_{iid}_{d}",
                    ))
                    if has_deliv and d <= tdays[-1] and i >= 220:
                        dp = 62.0 if d == tdays[-1] else 42.0
                        s.add(NseSwingDailyDelivery(
                            instrument_id=iid, trade_date=d,
                            total_traded_quantity=v, deliverable_quantity=int(v * dp / 100.0),
                            delivery_pct=dp, source_id="test_nse", raw_record_hash=f"dl_{iid}_{d}",
                        ))

        # Intraday 15m bars for LUPIN across last 2 days + future 2026-12-02 trap bar
        for day_d in (tdays[-2], tdays[-1], future_d):
            for slot in range(10):
                dt_ist = datetime.combine(day_d, time(9, 15), tzinfo=IST) + timedelta(minutes=15 * slot)
                px = 1325.0 + slot * 4.0 if day_d != future_d else 1520.0
                s.add(NseSwingIntradayBar(
                    instrument_id="IID_LUPIN",
                    interval="15m",
                    bar_start=dt_ist.astimezone(),
                    open=Decimal(str(px - 2)), high=Decimal(str(px + 4)),
                    low=Decimal(str(px - 4)), close=Decimal(str(px + 2)),
                    volume=120000, vwap=Decimal(str(px - 1)), source_id="test_upstox",
                ))

        s.commit()
    return SF, tdays[-1], future_d


def test_stock_intelligence_12_methods_patterns_mtf_and_zero_lookahead():
    SF, scan_date, future_d = _build_fixture_db()
    orch = ScanOrchestrator(session_factory=SF, batch_size=10)
    run = orch.create_scan_run(scan_date, data_mode="LIVE_OFFICIAL")
    summary = orch.execute_scan(run.id)
    assert summary["processed_instruments"] == 3

    with SF() as s:
        res_lupin = s.scalar(select(NseSwingStockResult).where(NseSwingStockResult.run_id == run.id, NseSwingStockResult.symbol == "LUPIN"))
        res_nodel = s.scalar(select(NseSwingStockResult).where(NseSwingStockResult.run_id == run.id, NseSwingStockResult.symbol == "NODELIV"))
        res_biret = s.scalar(select(NseSwingStockResult).where(NseSwingStockResult.run_id == run.id, NseSwingStockResult.symbol == "BIRET-RR"))
        assert res_lupin and res_nodel and res_biret

        ins_lupin = json.loads(res_lupin.insight_report_json)
        ins_nodel = json.loads(res_nodel.insight_report_json)
        ins_biret = json.loads(res_biret.insight_report_json)

        # Assertion 1: All evaluated stocks carry v2.0.0 intelligence + 12 methods
        for ins in (ins_lupin, ins_nodel, ins_biret):
            assert ins["intelligence_version"] == "2.0.0"
            tm = ins["twelve_method_matrix"]
            assert tm["total_methods"] == 12
            assert len(tm["methods"]) == 12
            assert {m["category"] for m in tm["methods"]} == {"Price Action", "Volume & Flows", "Technical Analysis", "Market Intelligence"}

            # Assertions 2 & 3: M02/M09 DISABLED_BY_POLICY & M08 CONTEXT_ONLY
            by_id = {m["method_id"]: m for m in tm["methods"]}
            assert by_id["M02"]["policy_status"] == "DISABLED_BY_POLICY" and by_id["M02"]["score_contribution"] == 0.0
            assert by_id["M09"]["policy_status"] == "DISABLED_BY_POLICY" and by_id["M09"]["score_contribution"] == 0.0
            assert by_id["M08"]["policy_status"] == "CONTEXT_ONLY" and by_id["M08"]["score_contribution"] == 0.0

            # Assertion 4: Zero candlestick patterns
            pat = ins["pattern_recognition"]
            assert pat["candlestick_patterns_disabled"] is True
            txt = json.dumps(pat).lower()
            for forbidden in ("doji", "hammer", "engulfing", "marubozu", "harami"):
                assert forbidden not in txt

            # Assertion 5: M11 separates stock-specific F&O from market-wide FII/DII
            m11 = by_id["M11"]["key_metrics"]
            assert "stock_specific_fno" in m11 and "market_wide_fii_dii_context" in m11
            assert "never individual stock ownership" in m11["attribution_disclaimer"].lower()

        lupin_by_id = {m["method_id"]: m for m in ins_lupin["twelve_method_matrix"]["methods"]}
        assert lupin_by_id["M01"]["score_contribution"] > 0.0
        assert lupin_by_id["M06"]["score_contribution"] > 0.0

        # Assertion 6: 5-session prior 20D avg excludes today, missing delivery = NOT_EVALUABLE (never 0)
        rows_lupin = ins_lupin["five_session_activity"]["rows"]
        assert len(rows_lupin) == 5
        assert rows_lupin[-1]["trade_date"] == scan_date.isoformat()
        assert rows_lupin[-1]["prior_20d_avg_volume"] == 1_000_000.0  # excl today's 3.2M!
        assert rows_lupin[-1]["relative_volume"] == 3.2
        rows_nodel = ins_nodel["five_session_activity"]["rows"]
        assert all(r["delivery_status"] == "NOT_EVALUABLE" and r["delivery_pct"] is None for r in rows_nodel)

        # Assertion 7: MTF zero look-ahead (future 2026-12-02 trap MUST NOT be included) + execution warning
        mtf = ins_lupin["multi_timeframe_analysis"]
        assert mtf["trade_date"] == scan_date.isoformat()
        assert mtf["intraday_15m"]["last_15m_close"] < 1400.0  # Future 1520 bar excluded!
        assert "does not automatically imply an intraday entry" in mtf["execution_warning"].lower()

        # Assertion 8: News & source coverage honesty (BSE_CORPORATE_FILINGS NOT_CONFIGURED)
        news_i = ins_lupin["news_and_corporate_intelligence"]
        cov = {c["source_code"]: c["status"] for c in news_i["source_coverage_matrix"]}
        assert cov["BSE_CORPORATE_FILINGS"] == "NOT_CONFIGURED"

        # Assertion 9 & 10: Rejection funnel + non-destructive sensitivity audit
        funnel = compute_rejection_funnel(s, run.id)
        assert funnel["universe_total_stocks"] == 3
        assert len(funnel["failure_buckets"]) == 15
        assert len(funnel["waterfall_stages"]) == 11
        wf_counts = [st["passing_count"] for st in funnel["waterfall_stages"]]
        assert wf_counts == sorted(wf_counts, reverse=True)  # Monotonic non-increasing

        cfg_before = load_swing_config().config_hash
        sens = run_threshold_sensitivity_diagnostic(s, run.id)
        assert sens["mode"] == "DIAGNOSTIC_ONLY_PRODUCTION_CONFIG_UNCHANGED"
        assert sens["holdout_status"] == "HOLDOUT_UNTOUCHED"
        assert load_swing_config().config_hash == cfg_before


def test_workspace_watchlist_portfolio_guards_calendar_and_alerts():
    SF, scan_date, _ = _build_fixture_db()
    with SF() as s:
        # Assertion 11: Watchlist CRUD persists & promotes cleanly
        wl = add_to_watchlist(s, {"symbol": "LUPIN", "priority": "HIGH", "user_notes": "Breakout watch"})
        assert wl["symbol"] == "LUPIN"
        assert list_watchlist(s)["total"] == 1

        # Assertion 12 & 13: Holding types separation + NSE calendar skipping weekend & holiday (2026-11-24 is Gurunanak Jayanti holiday!)
        # Enter Tue 2026-11-23: sessions -> 11/23 (1), [11/24 holiday skipped], 11/25 (2), 11/26 (3), 11/27 (4), [11/28-29 wknd skipped], 11/30 (5)
        held_nov30, rem_nov30 = compute_nse_holding_sessions(date(2026, 11, 23), date(2026, 11, 30))
        assert (held_nov30, rem_nov30) == (5, 0)

        promo = promote_watchlist_to_portfolio(s, wl["id"], {
            "holding_type": "MANUALLY_RECORDED_EXTERNAL_HOLDING",
            "entry_price": 1365.0,
            "initial_qty": 20,
            "structural_stop": 1340.0,
            "target_1": 1410.0,
            "target_2": 1440.0,
            "entry_date": "2026-11-23",
        })
        holding = promo["holding"]
        hid = holding["id"]
        assert holding["holding_type"] == "MANUALLY_RECORDED_EXTERNAL_HOLDING"
        assert holding["tracking_only"] is True
        assert holding["max_hold_date"] == "2026-11-30"

        # Assertion 14: Hard block averaging down
        with pytest.raises(ValueError, match="AVERAGING_DOWN_BLOCKED"):
            add_to_holding(s, hid, {"add_qty": 5, "add_price": 1350.0})

        # Assertion 15: Hard block stop widening
        with pytest.raises(ValueError, match="STOP_WIDENING_BLOCKED"):
            update_holding_stop(s, hid, 1330.0)
        # Valid trailing UP works
        trailed = update_holding_stop(s, hid, 1345.0)
        assert trailed["structural_stop"] == 1345.0

        # Assertion 16: Partial exit exact gross & net P&L after statutory charges
        after_partial = record_partial_exit(s, hid, {"exit_qty": 10, "exit_price": 1410.0, "exit_date": "2026-11-27"})
        assert after_partial["status"] == "PARTIALLY_CLOSED"
        assert after_partial["remaining_qty"] == 10
        assert after_partial["realized_gross_pnl"] == 450.0  # (1410 - 1365) * 10
        assert 0 < after_partial["realized_net_pnl"] < 450.0

        # Assertion 17: Alert evaluator triggers STOP_BREACHED & TIME_EXIT_DUE, deduplicates on repeat, surfaces STOP_MONITORING_IMPAIRED
        res1 = evaluate_workspace_alerts(s, allow_live_quotes=False, price_overrides={"LUPIN": 1335.0}, as_of_date=date(2026, 11, 30))
        types1 = {a["alert_type"] for a in res1["items"]}
        assert "STOP_BREACHED" in types1
        assert "TIME_EXIT_DUE" in types1
        assert res1["stop_monitoring_status"] == "STOP_MONITORING_IMPAIRED"
        assert all(a["delivery_channels"].get("live_broker_order_sent") is False for a in res1["items"])
        cnt1 = res1["total"]

        # Repeat evaluation on same date must deduplicate 100% (0 new rows!)
        res2 = evaluate_workspace_alerts(s, allow_live_quotes=False, price_overrides={"LUPIN": 1335.0}, as_of_date=date(2026, 11, 30))
        assert res2["created_count"] == 0
        assert res2["total"] == cnt1

        # Daily Action Plan cleanly partitions signals/holdings
        ap = build_daily_action_plan(s, allow_live_quotes=False)
        assert ap["stop_monitoring_status"] == "STOP_MONITORING_IMPAIRED"
        assert len(ap["phases"]) == 6
