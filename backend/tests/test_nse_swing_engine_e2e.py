"""End-to-End Automated Test Suite for NSE Swing-Trading Stock Selection Engine (Phases 2–6).

Validates every non-negotiable specification & Addendum 2.2 lock:
- Config validation & forbidden-method enforcement (NO ATR, NO pullbacks, NO candlestick patterns, NO India VIX, NO live orders)
- Zero-lookahead feature computation (prior highs/volumes/delivery strictly exclude day t)
- 10-index market regime, selected-universe breadth, and 3-tier sector benchmark resolution
- Fixed 100-point scoring sum, SECTOR_PROXY_USED cap at 8/15, F&O N/A same-category redistribution vs source outage 0-pt
- Core principle: "THE ENGINE MUST BE ABLE TO SAY NO" (events, T2T, RISK_OFF, low vol, stop bounds, <1.5R overhead)
- Structural stop (no ATR), 15m ORB/VWAP/no-chase trigger evaluator, paper trade entry & close with DeliveryCostModel
- Daily ScanOrchestrator persistence + Historical Parity Backtester + FastAPI API & CSV exports
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app as fastapi_app
from app.services.nse_swing.adapters import SyntheticFixtureProvider
from app.services.nse_swing.backtester import run_historical_parity_backtest
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import (
    ScopeContractViolationError,
    load_swing_config,
    validate_config_dict,
)
from app.services.nse_swing.feature_engine import (
    compute_stock_features,
    evaluate_intraday_orb_confirmation,
)
from app.services.nse_swing.ingestion_orchestrator import IngestionOrchestrator
from app.services.nse_swing.market_regime import compute_market_regime_and_breadth
from app.services.nse_swing.models import (
    NseSwingCorporateEvent,
    NseSwingPaperTrade,
    NseSwingRuleResult,
    NseSwingScanRun,
    NseSwingStockResult,
    NseSwingSurveillanceDaily,
    NseSwingTradePlan,
)
from app.services.nse_swing.scan_orchestrator import ScanOrchestrator
from app.services.nse_swing.screening_and_scoring import (
    compute_universe_percentiles,
    evaluate_stock_and_build_report,
)
from app.services.nse_swing.trade_plan_and_paper import (
    build_trade_plan_preview,
    close_paper_trade,
    record_paper_entry,
)
from app.services.nse_swing.universe_service import resolve_primary_benchmark
from app.storage.database import Base


@pytest.fixture()
def populated_db():
    """Create isolated DB populated via SyntheticFixtureProvider (30 stocks x 250 sessions)."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _sqlite_mem_temp(dbapi_conn, _conn_rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA temp_store = MEMORY")
        cur.close()
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    fx = SyntheticFixtureProvider(num_stocks=30, sessions=250, end_date=date(2026, 11, 27))
    orch = IngestionOrchestrator(
        session_factory=SessionFactory,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
        max_workers=2,
        batch_size=15,
    )
    run = orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=250)
    rep = orch.execute_run(run.id, delivery_days=25, include_auxiliary=False)
    assert rep["status"] == "COMPLETED"
    yield SessionFactory, fx
    engine.dispose()


def _make_clean_breakout_bars(end_date: date = date(2026, 11, 27), sessions: int = 230) -> list[dict[str, Any]]:
    """Build deterministic bars that form a clean uptrend + flat 18-day base + confirmed breakout on final bar."""
    days = default_calendar.get_last_n_trading_days(end_date, sessions)
    bars: list[dict[str, Any]] = []
    px = 760.0
    for i, d in enumerate(days):
        if i < sessions - 20:
            px = round(min(975.0, px * 1.0012), 2)
            o, h, l, c = round(px * 0.997, 2), round(min(982.0, px * 1.006), 2), round(px * 0.994, 2), px
            vol = 400_000
        elif i < sessions - 1:
            # Tight consolidation below 1000.00 ceiling with rising higher-lows in last 5 days
            base = 985.0 + (i - (sessions - 20)) * 0.6
            o, h, l, c = round(base - 2.0, 2), round(min(998.0, base + 4.0), 2), round(base - 4.0, 2), round(base + 1.0, 2)
            vol = 380_000
        else:
            # Confirmed breakout close at 1012.00 (> prior 20D/50D/52W high ~998) with 2.4x volume and strong close in top 90%
            o, h, l, c = 999.0, 1014.0, 998.0, 1012.0
            vol = 960_000
        bars.append({"trade_date": d, "open": o, "high": h, "low": l, "close": c, "volume": vol, "turnover": c * vol})
    return bars


# =============================================================================
# 1. SCOPE LOCKS & FORBIDDEN METHOD ENFORCEMENT
# =============================================================================


def test_config_scope_locks_and_forbidden_methods():
    cfg = load_swing_config(force_reload=True)
    assert cfg.strategy_id == "nse_index_union_breakout_momentum"
    assert len(cfg.indices) == 10
    assert sum(cfg.scoring_weights.values()) == 100
    assert cfg.raw["filters"]["gap_fill_signals_enabled"] is False
    assert cfg.raw["filters"]["mean_reversion_signals_enabled"] is False

    # Test every forbidden flag raises ScopeContractViolationError
    mutations = [
        ("filters", "atr_enabled", True),
        ("risk", "atr_based_stop_enabled", True),
        ("filters", "candlestick_pattern_signals_enabled", True),
        ("filters", "pullback_signals_enabled", True),
        ("filters", "volatility_contraction_signals_enabled", True),
        ("filters", "standalone_support_resistance_signals_enabled", True),
        ("universe", "india_vix_enabled", True),
        ("strategy", "live_order_execution_enabled", True),
        ("strategy", "direction", "long_short"),
        ("risk", "risk_per_trade_pct", 0.75),
        ("risk", "minimum_realistic_reward_r", 1.1),
        ("scoring", "market_condition", 20),  # Breaks 100-pt fixed sum
    ]
    for sec, key, val in mutations:
        bad = copy.deepcopy(cfg.raw)
        bad[sec][key] = val
        with pytest.raises(ScopeContractViolationError):
            validate_config_dict(bad)

    # Extra 11th index rejected
    bad_idx = copy.deepcopy(cfg.raw)
    bad_idx["universe"]["indices"].append("NIFTY_ENERGY")
    with pytest.raises(ScopeContractViolationError):
        validate_config_dict(bad_idx)


def test_zero_atr_and_disabled_experimental_in_features():
    bars = _make_clean_breakout_bars()
    feat = compute_stock_features(bars, nifty_returns={"5d": 0.01, "10d": 0.02})
    # Verify ZERO ATR keys anywhere in recursive feature output
    flat_keys = str(feat).lower()
    assert "'atr" not in flat_keys and '"atr' not in flat_keys
    assert feat["experimental_modules"]["gap_fill"]["enabled"] is False
    assert feat["experimental_modules"]["mean_reversion"]["enabled"] is False
    assert feat["contextual_insights"]["anchored_vwap"]["status"].startswith("CALCULATED")
    assert feat["contextual_insights"]["volume_profile"]["status"].startswith("CALCULATED")
    assert feat["contextual_insights"]["fibonacci_extensions"]["status"].startswith("CALCULATED")


# =============================================================================
# 2. ZERO-LOOKAHEAD STRICT VERIFICATION
# =============================================================================


def test_zero_lookahead_rolling_highs_volume_and_delivery():
    bars = _make_clean_breakout_bars()
    days = [b["trade_date"] for b in bars]
    delivs = [{"trade_date": d, "total_traded_quantity": 400_000, "deliverable_quantity": 180_000, "delivery_pct": 45.0} for d in days[:-1]]
    delivs.append({"trade_date": days[-1], "total_traded_quantity": 960_000, "deliverable_quantity": 672_000, "delivery_pct": 70.0})

    f1 = compute_stock_features(bars, delivery_records=delivs)

    # Perturb ONLY the final day's high, volume, and delivery drastically upward
    bars_mod = copy.deepcopy(bars)
    bars_mod[-1]["high"] = 2500.0
    bars_mod[-1]["close"] = 2400.0
    bars_mod[-1]["volume"] = 50_000_000
    delivs_mod = copy.deepcopy(delivs)
    delivs_mod[-1]["delivery_pct"] = 99.0

    f2 = compute_stock_features(bars_mod, delivery_records=delivs_mod)

    # Prior-bar references MUST be bit-for-bit identical (strictly excluding day t!)
    assert f1["breakout"]["prior_20d_high"] == f2["breakout"]["prior_20d_high"]
    assert f1["breakout"]["prior_50d_high"] == f2["breakout"]["prior_50d_high"]
    assert f1["breakout"]["prior_52w_high"] == f2["breakout"]["prior_52w_high"]
    assert f1["volume"]["prior_20d_avg_volume"] == f2["volume"]["prior_20d_avg_volume"]
    assert f1["delivery"]["prior_20d_median_pct"] == f2["delivery"]["prior_20d_median_pct"]


# =============================================================================
# 3. MARKET REGIME, 3-TIER BENCHMARK & FIXED 100-PT SCORING RULES
# =============================================================================


def test_three_tier_benchmark_resolver():
    members = [
        {"instrument_id": "1", "symbol": "HDFCBANK", "industry": "Financial Services", "memberships": ["NIFTY_50", "NIFTY_BANK", "NIFTY_FINANCIAL_SERVICES"]},
        {"instrument_id": "2", "symbol": "CAPG1", "industry": "Capital Goods", "memberships": ["NIFTY_MIDCAP_150"]},
        {"instrument_id": "3", "symbol": "CAPG2", "industry": "Capital Goods", "memberships": ["NIFTY_MIDCAP_150"]},
        {"instrument_id": "4", "symbol": "CAPG3", "industry": "Capital Goods", "memberships": ["NIFTY_SMALLCAP_250"]},
        {"instrument_id": "5", "symbol": "CAPG4", "industry": "Capital Goods", "memberships": ["NIFTY_50"]},
        {"instrument_id": "6", "symbol": "RARE1", "industry": "Rare Niche Industry", "memberships": ["NIFTY_SMALLCAP_250"]},
    ]
    b_bank = resolve_primary_benchmark(members[0], members, min_peers=3)
    assert b_bank["benchmark_type"] == "SECTOR_INDEX"
    assert b_bank["primary_benchmark_id"] == "NIFTY_FINANCIAL_SERVICES"  # Tie-broken by official industry 'Financial Services'
    assert b_bank["is_proxy"] is False

    b_peer = resolve_primary_benchmark(members[1], members, min_peers=3)
    assert b_peer["benchmark_type"] == "SYNTHETIC_PEER_BASKET"
    assert len(b_peer["peer_symbols"]) == 3
    assert b_peer["is_proxy"] is False

    b_proxy = resolve_primary_benchmark(members[5], members, min_peers=3)
    assert b_proxy["benchmark_type"] == "PARENT_INDEX_PROXY"
    assert b_proxy["primary_benchmark_id"] == "NIFTY_SMALLCAP_250"
    assert b_proxy["is_proxy"] is True


def test_scoring_proxy_cap_fno_na_redistribution_vs_source_outage():
    cfg = load_swing_config()
    bars = _make_clean_breakout_bars()
    days = [b["trade_date"] for b in bars]
    delivs = [{"trade_date": d, "total_traded_quantity": 400_000, "deliverable_quantity": 180_000, "delivery_pct": 45.0} for d in days[:-1]]
    delivs.append({"trade_date": days[-1], "total_traded_quantity": 960_000, "deliverable_quantity": 620_000, "delivery_pct": 64.58})

    feat = compute_stock_features(bars, delivery_records=delivs, nifty_returns={"5d": 0.01, "10d": 0.015}, benchmark_returns={"5d": 0.015})
    market_ok = {
        "regime": "STRONG_UPTREND",
        "market_score": 10.0,
        "risk_off_block_active": False,
        "indices": {"NIFTY_50": {"returns": {"5d": 0.01, "10d": 0.015}}},
        "benchmark_performance": {
            "NIFTY_SMALLCAP_250": {"benchmark_type": "PARENT_INDEX_PROXY", "return_5d": 0.02, "rs_vs_nifty_5d": 0.01, "above_ema20": True, "above_ema50": True},
            "NIFTY_IT": {"benchmark_type": "SECTOR_INDEX", "return_5d": 0.03, "rs_vs_nifty_5d": 0.02, "above_ema20": True, "above_ema50": True},
        },
        "selected_universe_breadth": {"pct_above_ema20": 72.0, "ad_ratio": 2.1},
    }
    percentiles = {"rs_nifty_sorted": [0.0, 0.01, 0.02], "rs_bench_sorted": [0.0, 0.01], "sector_rs_sorted": [0.0, 0.01, 0.02], "pct_rank_fn": lambda v, arr: 90.0}
    member = {"instrument_id": "iid1", "symbol": "TESTIT", "company_name": "Test IT", "series": "EQ", "memberships": ["NIFTY_50", "NIFTY_IT"], "tick_size": 0.05}
    plan = build_trade_plan_preview(symbol="TESTIT", features=feat, cfg=cfg, trade_date=date(2026, 11, 27), primary_benchmark_id="NIFTY_IT")

    # Case A: Parent-index proxy caps sector_peer_strength strictly <= 8/15
    res_proxy = evaluate_stock_and_build_report(
        member=member,
        features=feat,
        benchmark_mapping={"benchmark_type": "PARENT_INDEX_PROXY", "primary_benchmark_id": "NIFTY_SMALLCAP_250", "is_proxy": True, "mapping_reason": "proxy"},
        market_report=market_ok,
        percentiles=percentiles,
        cfg=cfg,
        trade_date=date(2026, 11, 27),
        derivatives={"fno_applicable": False},
        trade_plan_preview=plan,
    )
    assert res_proxy["score_breakdown"]["categories"]["sector_peer_strength"]["earned"] <= 8.0
    assert res_proxy["score_breakdown"]["categories"]["sector_peer_strength"]["proxy_capped"] is True

    # Case B: F&O Not Applicable redistributes 2 pts inside Catalyst ONLY (never raises other categories or exceeds 10)
    res_fno_na = evaluate_stock_and_build_report(
        member=member,
        features=feat,
        benchmark_mapping={"benchmark_type": "SECTOR_INDEX", "primary_benchmark_id": "NIFTY_IT", "is_proxy": False, "mapping_reason": "sector"},
        market_report=market_ok,
        percentiles=percentiles,
        cfg=cfg,
        trade_date=date(2026, 11, 27),
        derivatives={"fno_applicable": False},
        deals=[{"side": "BUY", "quantity": 200_000, "price": 1000.0}],
        trade_plan_preview=plan,
    )
    assert res_fno_na["score_breakdown"]["categories"]["catalyst_positioning"]["earned"] <= 10.0
    assert res_fno_na["score_breakdown"]["categories"]["catalyst_positioning"]["redistribution_note"] is not None

    # Case C: Delivery source outage awards 0 delivery pts & reduces data_coverage_pct (NO silent rescaling!)
    feat_no_deliv = compute_stock_features(bars, delivery_records=[], nifty_returns={"5d": 0.01, "10d": 0.015}, benchmark_returns={"5d": 0.015})
    res_outage = evaluate_stock_and_build_report(
        member=member,
        features=feat_no_deliv,
        benchmark_mapping={"benchmark_type": "SECTOR_INDEX", "primary_benchmark_id": "NIFTY_IT", "is_proxy": False, "mapping_reason": "sector"},
        market_report=market_ok,
        percentiles=percentiles,
        cfg=cfg,
        trade_date=date(2026, 11, 27),
        derivatives=None,  # F&O feed unavailable too
        trade_plan_preview=plan,
    )
    assert res_outage["data_coverage_pct"] < res_fno_na["data_coverage_pct"]
    assert res_outage["score_breakdown"]["categories"]["volume_delivery"]["earned"] < res_fno_na["score_breakdown"]["categories"]["volume_delivery"]["earned"]


# =============================================================================
# 4. CORE PRINCIPLE: "THE ENGINE MUST BE ABLE TO SAY NO"
# =============================================================================


def test_engine_says_no_despite_high_score():
    """Verify a high-scoring breakout stock is STILL blocked/rejected when any hard gate fails."""
    cfg = load_swing_config()
    bars = _make_clean_breakout_bars()
    days = [b["trade_date"] for b in bars]
    delivs = [{"trade_date": d, "total_traded_quantity": 400_000, "deliverable_quantity": 180_000, "delivery_pct": 45.0} for d in days[:-1]]
    delivs.append({"trade_date": days[-1], "total_traded_quantity": 960_000, "deliverable_quantity": 620_000, "delivery_pct": 64.58})

    feat = compute_stock_features(bars, delivery_records=delivs, nifty_returns={"5d": 0.01, "10d": 0.015}, benchmark_returns={"5d": 0.015})
    market_strong = {
        "regime": "STRONG_UPTREND",
        "market_score": 10.0,
        "risk_off_block_active": False,
        "indices": {"NIFTY_50": {"returns": {"5d": 0.01, "10d": 0.015}}},
        "benchmark_performance": {"NIFTY_IT": {"benchmark_type": "SECTOR_INDEX", "return_5d": 0.03, "rs_vs_nifty_5d": 0.02, "above_ema20": True, "above_ema50": True}},
        "selected_universe_breadth": {"pct_above_ema20": 75.0, "ad_ratio": 2.2},
    }
    percentiles = {"rs_nifty_sorted": [0.0, 0.01], "rs_bench_sorted": [0.0, 0.01], "sector_rs_sorted": [0.0, 0.01], "pct_rank_fn": lambda v, arr: 92.0}
    member = {"instrument_id": "iid1", "symbol": "STRONGCO", "company_name": "Strong Breakout Corp", "series": "EQ", "memberships": ["NIFTY_50", "NIFTY_IT"], "tick_size": 0.05}
    bench_map = {"benchmark_type": "SECTOR_INDEX", "primary_benchmark_id": "NIFTY_IT", "is_proxy": False, "mapping_reason": "sector"}
    plan_ok = build_trade_plan_preview(symbol="STRONGCO", features=feat, cfg=cfg, trade_date=date(2026, 11, 27), primary_benchmark_id="NIFTY_IT")

    # Baseline: passes as TRADE_CANDIDATE with high score
    base = evaluate_stock_and_build_report(
        member=member, features=feat, benchmark_mapping=bench_map, market_report=market_strong,
        percentiles=percentiles, cfg=cfg, trade_date=date(2026, 11, 27),
        derivatives={"fno_applicable": True, "oi_change": 500000, "ban_flag": False},
        trade_plan_preview=plan_ok,
    )
    assert base["score"] >= 80.0
    assert base["state"] == "TRADE_CANDIDATE"

    # 1. Results blackout next trading session (2026-11-30 Monday = 1 trading session after Fri 2026-11-27 -> ELIG-009) -> BLOCKED!
    blk_event = evaluate_stock_and_build_report(
        member=member, features=feat, benchmark_mapping=bench_map, market_report=market_strong,
        percentiles=percentiles, cfg=cfg, trade_date=date(2026, 11, 27),
        corporate_events=[{"event_type": "RESULTS", "event_date": date(2026, 11, 30), "title": "Q3 Board Meeting"}],
        trade_plan_preview=plan_ok,
    )
    assert blk_event["state"] == "BLOCKED"
    assert "ELIG-009" in [r["rule_id"] for r in blk_event["failed_rules"]]

    # 2. Trade-to-Trade surveillance (ELIG-006) -> BLOCKED!
    rej_t2t = evaluate_stock_and_build_report(
        member=member, features=feat, benchmark_mapping=bench_map, market_report=market_strong,
        percentiles=percentiles, cfg=cfg, trade_date=date(2026, 11, 27),
        surveillance={"trade_to_trade": True, "band_pct": 5.0},
        trade_plan_preview=plan_ok,
    )
    assert rej_t2t["state"] == "BLOCKED"
    assert "ELIG-006" in [r["rule_id"] for r in rej_t2t["failed_rules"]]

    # 3. Market RISK_OFF (MKT-001) -> BLOCKED regardless of score!
    market_risk_off = {**market_strong, "regime": "RISK_OFF", "market_score": 0.0, "risk_off_block_active": True}
    blk_mkt = evaluate_stock_and_build_report(
        member=member, features=feat, benchmark_mapping=bench_map, market_report=market_risk_off,
        percentiles=percentiles, cfg=cfg, trade_date=date(2026, 11, 27),
        trade_plan_preview=plan_ok,
    )
    assert blk_mkt["state"] == "BLOCKED"
    assert "MKT-001" in [r["rule_id"] for r in blk_mkt["failed_rules"]]

    # 4. Overhead resistance too close (< 1.5R realistic reward -> RISK-004) -> REJECTED!
    feat_overhead = copy.deepcopy(feat)
    feat_overhead["next_overhead_ref"] = 1018.0  # Tiny room above 1012.05 entry -> < 1.5R!
    plan_bad_rr = build_trade_plan_preview(symbol="STRONGCO", features=feat_overhead, cfg=cfg, trade_date=date(2026, 11, 27), primary_benchmark_id="NIFTY_IT")
    assert plan_bad_rr["valid"] is False
    rej_rr = evaluate_stock_and_build_report(
        member=member, features=feat_overhead, benchmark_mapping=bench_map, market_report=market_strong,
        percentiles=percentiles, cfg=cfg, trade_date=date(2026, 11, 27),
        trade_plan_preview=plan_bad_rr,
    )
    assert rej_rr["state"] == "REJECTED"
    assert "RISK-004" in [r["rule_id"] for r in rej_rr["failed_rules"]]


# =============================================================================
# 5. STRUCTURAL STOP & 15M ORB / VWAP / NO-CHASE INTRADAY TRIGGER
# =============================================================================


def test_intraday_orb_vwap_and_no_chase_rules():
    d = date(2026, 11, 30)
    t_915 = datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST)
    t_930 = datetime(d.year, d.month, d.day, 9, 30, tzinfo=IST)
    t_945 = datetime(d.year, d.month, d.day, 9, 45, tzinfo=IST)

    # Clean valid trigger above ORH and VWAP with >=1.0x ToD volume
    bars_ok = [
        {"bar_start": t_915, "open": 1002.0, "high": 1006.0, "low": 999.0, "close": 1005.0, "volume": 100_000, "vwap": 1003.0},
        {"bar_start": t_930, "open": 1005.0, "high": 1011.0, "low": 1004.0, "close": 1009.5, "volume": 120_000, "vwap": 1005.5},
    ]
    res_ok = evaluate_intraday_orb_confirmation(bars_ok, breakout_level=1000.0, prior_close=1001.0)
    assert res_ok["status"] == "ENTRY_READY"
    assert res_ok["triggered"] is True

    # Gap > 3% -> SKIP_NO_CHASE_GAP
    bars_gap = [{"bar_start": t_915, "open": 1040.0, "high": 1045.0, "low": 1035.0, "close": 1042.0, "volume": 150_000, "vwap": 1040.0}]
    res_gap = evaluate_intraday_orb_confirmation(bars_gap, breakout_level=1000.0, prior_close=1000.0)
    assert res_gap["status"] == "SKIP_NO_CHASE_GAP"
    assert res_gap["triggered"] is False

    # Close back below breakout level -> CANCELLED_FAILED_BREAKOUT
    bars_fail = [
        {"bar_start": t_915, "open": 1002.0, "high": 1006.0, "low": 999.0, "close": 1004.0, "volume": 100_000, "vwap": 1003.0},
        {"bar_start": t_930, "open": 1004.0, "high": 1005.0, "low": 996.0, "close": 998.0, "volume": 120_000, "vwap": 1001.0},
        {"bar_start": t_945, "open": 998.0, "high": 1012.0, "low": 998.0, "close": 1010.0, "volume": 150_000, "vwap": 1004.0},
    ]
    res_fail = evaluate_intraday_orb_confirmation(bars_fail, breakout_level=1000.0, prior_close=1000.0)
    assert res_fail["status"] == "CANCELLED_FAILED_BREAKOUT"
    assert res_fail["triggered"] is False


# =============================================================================
# 6. FULL SCAN ORCHESTRATOR, PAPER JOURNAL, BACKTESTER & API E2E
# =============================================================================


def test_full_scan_paper_journal_backtest_and_api_e2e(populated_db, monkeypatch):
    import app.api.nse_swing as api_mod

    SessionFactory, fx = populated_db
    monkeypatch.setattr(api_mod, "SessionLocal", SessionFactory)
    monkeypatch.setattr(api_mod, "ping_database", lambda: True)

    # 1. Execute full-universe Daily Scan
    scan_orch = ScanOrchestrator(session_factory=SessionFactory, batch_size=10)
    scan_run = scan_orch.create_scan_run(fx.end_date, data_mode="SYNTHETIC_FIXTURE")
    summary = scan_orch.execute_scan(scan_run.id)

    assert summary["status"] == "COMPLETE"
    assert summary["expected_instruments"] == 30
    assert summary["processed_instruments"] == 30
    assert summary["completion_pct"] == 100.0
    assert summary["market_regime"] in {"STRONG_UPTREND", "BROAD_RECOVERY", "SIDEWAYS_MIXED", "WEAK_MARKET", "RISK_OFF"}
    sc = summary["state_counts"]
    assert sc.get("TRADE_CANDIDATE", 0) + sc.get("ENTRY_READY", 0) >= 1
    assert sc.get("REJECTED", 0) + sc.get("NO_SETUP", 0) + sc.get("BLOCKED", 0) >= 1

    # Verify EVERY single stock has a persisted StockResult & Section 9 Insight Report + RuleResults
    with SessionFactory() as s:
        all_res = s.scalars(select(NseSwingStockResult).where(NseSwingStockResult.run_id == scan_run.id)).all()
        assert len(all_res) == 30
        for r in all_res:
            assert r.insight_report_json and "header_and_decision" in r.insight_report_json
        rules_cnt = len(s.scalars(select(NseSwingRuleResult).where(NseSwingRuleResult.run_id == scan_run.id)).all())
        assert rules_cnt >= 30 * 15  # Detailed rule audit persisted for every stock!

        # 2. Paper Trade Entry & Close with real DeliveryCostModel
        plan = s.scalar(select(NseSwingTradePlan).where(NseSwingTradePlan.run_id == scan_run.id))
        assert plan is not None
        pt_open = record_paper_entry(s, plan.id, entry_date=fx.end_date)
        assert pt_open["status"] == "OPEN"
        assert pt_open["qty"] == plan.planned_qty

        pt_closed = close_paper_trade(s, pt_open["paper_trade_id"], exit_price=plan.target_1, exit_reason="TARGET_HIT", exit_date=fx.end_date)
        assert pt_closed["status"] == "CLOSED"
        assert pt_closed["fees"]["total_costs"] > 0
        assert pt_closed["net_pnl"] < pt_closed["gross_pnl"]

        # 3. Historical Parity & Walk-Forward Backtest
        bt = run_historical_parity_backtest(
            s,
            start_date=fx.trading_days[-35],
            end_date=fx.end_date,
            initial_capital=300_000.0,
            risk_per_trade_pct=0.35,
            data_source_label="SYNTHETIC_FIXTURE",
            persist=True,
        )
        assert bt["status"] == "COMPLETED"
        assert "metrics" in bt and "walk_forward" in bt
        assert len(bt["equity_curve"]) >= 10

    # 4. FastAPI Endpoints & CSV Exports E2E
    client = TestClient(fastapi_app)
    r_cfg = client.get("/api/nse-swing/config")
    assert r_cfg.status_code == 200
    assert r_cfg.json()["scoring_weights"]["trend_breakout_setup"] == 25

    r_latest = client.get("/api/nse-swing/scans/latest")
    assert r_latest.status_code == 200
    assert r_latest.json()["run_id"] == scan_run.id

    r_stocks = client.get(f"/api/nse-swing/scans/{scan_run.id}/stocks?page=1&page_size=50")
    assert r_stocks.status_code == 200
    assert r_stocks.json()["total"] == 30

    first_sym = r_stocks.json()["items"][0]["symbol"]
    r_detail = client.get(f"/api/nse-swing/scans/{scan_run.id}/stocks/{first_sym}")
    assert r_detail.status_code == 200
    assert r_detail.json()["insight_report"]["header_and_decision"]["symbol"] == first_sym

    r_rej = client.get(f"/api/nse-swing/scans/{scan_run.id}/rejections")
    assert r_rej.status_code == 200
    assert r_rej.json()["total"] >= 1

    r_csv = client.get(f"/api/nse-swing/scans/{scan_run.id}/export.csv")
    assert r_csv.status_code == 200
    assert "symbol" in r_csv.text and "state" in r_csv.text and "score" in r_csv.text

    r_paper = client.get("/api/nse-swing/paper-trades")
    assert r_paper.status_code == 200
    assert len(r_paper.json()["items"]) == 1

    r_bts = client.get("/api/nse-swing/backtests")
    assert r_bts.status_code == 200
    assert len(r_bts.json()["items"]) == 1


def test_audit_unmapped_constituent_reconciliation_and_unconfigured_corporate_feeds(populated_db):
    """Audit regression:
    1. Unmapped constituents (e.g., series RR REITs with instrument_id=None) MUST still persist DATA_INCOMPLETE rows in nse_swing_stock_results.
    2. When corporate_events_feed_verified=False, ELIG-009 fails DATA_INCOMPLETE, event_calendar_safety==0, high-scoring setups become PROVISIONAL_CANDIDATE (never TRADE_CANDIDATE), and 0 cleared trade plans are created.
    """
    import json
    from app.services.nse_swing.models import NseSwingIndexConstituent, NseSwingIndexSnapshot

    SessionFactory, fx = populated_db
    with SessionFactory() as s:
        snap = s.scalar(select(NseSwingIndexSnapshot).where(NseSwingIndexSnapshot.is_active.is_(True)).limit(1))
        assert snap is not None
        s.add(
            NseSwingIndexConstituent(
                snapshot_id=snap.id,
                index_id=snap.index_id,
                instrument_id=None,
                source_symbol="TESTREIT",
                source_company_name="Test Office REIT",
                source_isin="INE999Z25011",
                source_series="RR",
                industry="Realty",
                membership_resolution_status="UNRESOLVED",
            )
        )
        s.commit()

    # LIVE_OFFICIAL mode without configured corporate feeds -> 31/31 persisted, 0 cleared plans!
    scan_orch = ScanOrchestrator(session_factory=SessionFactory, batch_size=10)
    run = scan_orch.create_scan_run(fx.end_date, data_mode="LIVE_OFFICIAL")
    summary = scan_orch.execute_scan(run.id)

    assert summary["expected_instruments"] == 31
    assert summary["processed_instruments"] == 31
    assert summary["source_health"]["persisted_stock_results"] == 31
    assert summary["source_health"]["reconciled_100_pct"] is True
    assert summary["source_health"]["corporate_events_feed_verified"] is False
    assert summary["source_health"]["cleared_candidate_count"] == 0
    assert summary["source_health"]["cleared_trade_plans_created"] == 0
    assert summary["state_counts"].get("TRADE_CANDIDATE", 0) == 0
    assert summary["state_counts"].get("PROVISIONAL_CANDIDATE", 0) >= 1

    with SessionFactory() as s:
        all_rows = s.scalars(select(NseSwingStockResult).where(NseSwingStockResult.run_id == run.id)).all()
        assert len(all_rows) == 31
        reit = next((r for r in all_rows if r.symbol == "TESTREIT"), None)
        assert reit is not None and reit.state == "BLOCKED"
        prov = next((r for r in all_rows if r.state == "PROVISIONAL_CANDIDATE"), None)
        assert prov is not None
        sb = json.loads(prov.score_breakdown_json)
        assert sb["corporate_events_feed_verified"] is False
        assert sb["categories"]["catalyst_positioning"]["subfeatures"]["event_calendar_safety"]["earned"] == 0.0
        plans = s.scalars(select(NseSwingTradePlan).where(NseSwingTradePlan.run_id == run.id)).all()
        assert len(plans) == 0


def test_audit_backtester_rejects_gap_above_target_and_emits_caveats(populated_db):
    """Audit regression: backtester MUST expose honest caveats, signal_date < entry_date, and execution gate counters."""
    SessionFactory, fx = populated_db
    with SessionFactory() as s:
        bt = run_historical_parity_backtest(
            s,
            start_date=fx.trading_days[-35],
            end_date=fx.end_date,
            initial_capital=300_000.0,
            risk_per_trade_pct=0.35,
            data_source_label="SYNTHETIC_FIXTURE",
            persist=False,
        )
    assert any("SURVIVORSHIP_BIAS_WARNING" in c for c in bt["caveats"])
    assert any("UNVERIFIED_CORPORATE_EVENTS_HISTORICAL" in c for c in bt["caveats"])
    assert "skipped_execution_gates" in bt and "entry_above_target" in bt["skipped_execution_gates"]
    assert "untouched_holdout" in bt["walk_forward"]
    for t in bt["trades"]:
        assert t["signal_date"] < t["entry_date"] <= t["exit_date"]
        assert not (t["exit_reason"] == "TARGET_HIT" and t["gross_pnl"] <= 0)

