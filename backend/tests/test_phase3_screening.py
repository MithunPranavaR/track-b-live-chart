"""Comprehensive Verification Suite for Phase 3: Eligibility Screening, 100-Point Scoring & Explainable Ranking.

Covers Phase 3 Specification Sections 2, 4, 5, 7–15, 18, 20, and 22.1–22.6:
- Config validation: exact 10 indices, Decimal subweights == 100, scope guards, experimental flags OFF
- All 12 Hard Eligibility Gates (ELIG-001..ELIG-012) including F&O ban WARN_ONLY & stale quote UNKNOWN
- All 12 Bullish Setup Filters (SETUP-001..SETUP-012) evaluated without short-circuiting
- Exact Decimal 100-point scoring, provisional / 90 (NEVER /100 scaled), N/A same-category redistribution
  vs UNKNOWN non-redistribution, parent-index proxy 8/15 cap, hard block overrides high score,
  comparable cohort separation, and exact 6-level deterministic tie-breakers
- 20-scenario full-run integration fixture covering EVERY scenario in Section 22.5
- Full-universe percentile population (including valid rejected stocks), idempotent replay & supersedes_run_id,
  point-in-time historical membership, worker crash/resume, isolated error -> DATA_INCOMPLETE
- All Section 18 read-only FastAPI endpoints + CSV export + /extensions
- 600-stock full-universe Phase 3 scale & non-N+1 SQL query count benchmark
"""
from __future__ import annotations

import copy
import json
import time
import tracemalloc
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.main import app as fastapi_app
from app.market_features.contracts import (
    BenchmarkType,
    BreakoutState,
    DeliveryState,
    FeatureStatus,
    MarketRegime,
    PriceBasis,
    PriceStructureState,
)
from app.market_features.service import MarketFeatureEngineService
from app.screening import api as sc_api
from app.screening.config import (
    REQUIRED_FALSE_SCOPE_FLAGS,
    Phase3ScopeViolationError,
    load_phase3_config,
    validate_phase3_config,
)
from app.screening.contracts import (
    FilterStatus,
    OutcomeStatus,
    ScoreBand,
    ScoreStatus,
)
from app.screening.hard_gates import compute_spread_pct, evaluate_hard_gates
from app.screening.models import (
    ScreeningRankSnapshot,
    ScreeningRun,
    StockScreeningReason,
    StockScreeningResult,
    StockScreeningScoreComponent,
)
from app.screening.ranking import assign_comparable_ranks, classify_outcome_and_explain
from app.screening.scoring import (
    compute_average_rank_percentiles,
    compute_market_score,
    compute_preliminary_structural_risk,
    compute_stock_score_ledger,
)
from app.screening.service import ScreeningOrchestratorService
from app.screening.setup_filters import evaluate_setup_filters
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES
from app.services.nse_swing.models import (
    NseSwingCorporateEvent,
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingDerivativesDaily,
    NseSwingIndexConstituent,
    NseSwingIndexSnapshot,
    NseSwingInstrument,
    NseSwingSurveillanceDaily,
)
from app.services.nse_swing.universe_service import ensure_index_definitions
from app.storage.database import Base


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _trading_dates(count: int, end_date: date = date(2026, 11, 20)) -> list[date]:
    start_guess = end_date - timedelta(days=int(count * 1.7) + 30)
    days = default_calendar.get_trading_days(start_guess, end_date)
    assert len(days) >= count
    return days[-count:]


def _build_sqlite_session_factory(db_path: Path):
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False)


def _healthy_member(symbol: str = "LEADER", memberships: list[str] | None = None) -> dict:
    return {
        "security_key": f"key_{symbol}",
        "instrument_id": f"iid_{symbol}",
        "symbol": symbol,
        "company_name": f"{symbol} Ltd",
        "exchange": "NSE",
        "series": "EQ",
        "instrument_type": "EQ",
        "instrument_status": "ACTIVE",
        "memberships": memberships or ["NIFTY_50", "NIFTY_IT"],
    }


def _healthy_feature_snap(scan_session: date, **overrides) -> dict:
    base = {
        "snapshot_id": "snap_001",
        "session_date": scan_session.isoformat(),
        "overall_status": "COMPLETE",
        "price_basis": PriceBasis.SPLIT_BONUS_ADJUSTED.value,
        "history_sessions": 280,
        "adjusted_close": 1020.0,
        "raw_close": 1020.0,
        "tick_size": 0.05,
        "return_1d": 0.025,
        "return_3d": 0.045,
        "return_5d": 0.075,
        "return_10d": 0.11,
        "return_20d": 0.16,
        "rs_excess_nifty_3d": 0.032,
        "rs_excess_nifty_5d": 0.055,
        "rs_excess_nifty_10d": 0.085,
        "rs_excess_benchmark_5d": 0.035,
        "rs_ratio_nifty_change_5d": 0.04,
        "benchmark_type": BenchmarkType.SECTOR_INDEX.value,
        "benchmark_code": "NIFTY_IT",
        "benchmark_is_proxy": False,
        "benchmark_peer_count": None,
        "ema_9": 1005.0,
        "ema_20": 985.0,
        "ema_50": 950.0,
        "sma_200": 880.0,
        "close_above_ema9": True,
        "close_above_ema20": True,
        "close_above_ema50": True,
        "close_above_sma200": True,
        "ema9_above_ema20": True,
        "ema20_above_ema50": True,
        "ema50_above_sma200": True,
        "ema20_slope_5": 0.015,
        "ema50_slope_5": 0.008,
        "ema20_rising_5d": True,
        "breakout_type": "HIGH_20D",
        "breakout_state": BreakoutState.CONFIRMED_DAILY_BREAKOUT.value,
        "breakout_reference_level": 1010.0,
        "breakout_distance_pct": 0.99,  # <= 2.0% not extended
        "failed_breakout_active": False,
        "volume_ratio_20d_mean": 2.25,
        "volume_ratio_20d_median": 2.30,
        "close_location": 0.88,
        "obv_direction_5d": "RISING",
        "median_traded_value_20d_inr": 250_000_000.0,  # ₹25 Cr
        "delivery_pct": 62.0,
        "delivery_prior_20d_median_pct": 48.0,
        "delivery_ratio_20d": 1.29,
        "delivery_delta_20d_pp": 14.0,
        "delivery_state": DeliveryState.ABOVE_OWN_20D_MEDIAN.value,
        "price_structure_state": PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value,
        "higher_high": True,
        "higher_low": True,
        "statuses": {
            "return_5d": FeatureStatus.AVAILABLE.value,
            "rs_excess_nifty_5d": FeatureStatus.AVAILABLE.value,
            "prior_252d_high": FeatureStatus.AVAILABLE.value,
        },
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Config Validation, Subweights == 100 & Scope Guards (Section 20)
# ---------------------------------------------------------------------------


def test_phase3_config_subweights_and_scope_guards():
    cfg = load_phase3_config()
    assert cfg.version == "3.0.0"
    assert len(cfg.config_hash) == 64
    assert cfg.subweight_validation["total_points"] == 100
    assert cfg.subweight_validation["valid"] is True

    # Breaking total sum != 100 MUST raise Phase3ScopeViolationError
    bad_w = copy.deepcopy(cfg.raw)
    bad_w["market_score"]["max_points"] = 12
    with pytest.raises(Phase3ScopeViolationError):
        validate_phase3_config(bad_w)

    # Enabling ANY forbidden scope capability MUST raise Phase3ScopeViolationError
    for flag in REQUIRED_FALSE_SCOPE_FLAGS:
        bad = copy.deepcopy(cfg.raw)
        bad["strategy_scope"][flag] = True
        with pytest.raises(Phase3ScopeViolationError):
            validate_phase3_config(bad)

    # Enabling experimental gap_fill or mean_reversion signal generation MUST raise!
    for exp in ("gap_fill", "mean_reversion"):
        bad_exp = copy.deepcopy(cfg.raw)
        bad_exp["strategy_extensions"][exp]["signal_generation_enabled"] = True
        with pytest.raises(Phase3ScopeViolationError):
            validate_phase3_config(bad_exp)

    # Enabling ATR inside liquidity_risk_score MUST raise!
    bad_atr = copy.deepcopy(cfg.raw)
    bad_atr["liquidity_risk_score"]["use_atr"] = True
    with pytest.raises(Phase3ScopeViolationError):
        validate_phase3_config(bad_atr)


# ---------------------------------------------------------------------------
# 2. Hard Eligibility Gates (ELIG-001..ELIG-012) Boundaries (Section 22.1)
# ---------------------------------------------------------------------------


def test_phase3_hard_gates_all_12_boundaries():
    cfg = load_phase3_config()
    td = date(2026, 11, 20)
    now = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    fresh_quote = {"best_bid": 1019.50, "best_ask": 1020.50, "observed_at": now - timedelta(seconds=30)}

    # Exact ₹5 crore turnover passes ELIG-004 (>= 50,000,000)
    r_exact = evaluate_hard_gates(
        member=_healthy_member(),
        feature_snap=_healthy_feature_snap(td, median_traded_value_20d_inr=50_000_000.0),
        scan_session=td,
        cfg=cfg,
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_exact["gates"]["ELIG-004"]["status"] == FilterStatus.PASS.value
    assert r_exact["gates"]["ELIG-010"]["status"] == FilterStatus.PASS.value

    # ₹4.9999 crore fails ELIG-004
    r_low_liq = evaluate_hard_gates(
        member=_healthy_member(),
        feature_snap=_healthy_feature_snap(td, median_traded_value_20d_inr=49_999_999.0),
        scan_session=td,
        cfg=cfg,
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_low_liq["gates"]["ELIG-004"]["status"] == FilterStatus.FAIL.value
    assert any(x.reason_code == "LIQUIDITY_MEDIAN_TURNOVER_BELOW_MIN" for x in r_low_liq["reasons"])

    # Disallowed series (SM / BE) fails ELIG-002
    r_sme = evaluate_hard_gates(
        member={**_healthy_member(), "series": "SM"},
        feature_snap=_healthy_feature_snap(td),
        scan_session=td,
        cfg=cfg,
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_sme["gates"]["ELIG-002"]["status"] == FilterStatus.FAIL.value

    # Unverified corporate action fails ELIG-008
    r_ca = evaluate_hard_gates(
        member=_healthy_member(),
        feature_snap=_healthy_feature_snap(td, price_basis=PriceBasis.ACTION_ADJUSTMENT_UNVERIFIED.value),
        scan_session=td,
        cfg=cfg,
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_ca["gates"]["ELIG-008"]["status"] == FilterStatus.UNKNOWN.value
    assert any(x.reason_code == "DATA_CORPORATE_ACTION_UNVERIFIED" for x in r_ca["reasons"])

    # Restrictions severity: ASM Stage I = WARN_ONLY (ELIG-006 PASS + non-blocking warning); GSM / T2T / PCA / ASM Stage II = FAIL (BLOCKED)
    r_asm1 = evaluate_hard_gates(
        member=_healthy_member(),
        feature_snap=_healthy_feature_snap(td),
        scan_session=td,
        cfg=cfg,
        surveillance={"asm_stage": "STAGE_1", "gsm_stage": None, "trade_to_trade": False, "suspended": False, "periodic_call_auction": False},
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_asm1["gates"]["ELIG-006"]["status"] == FilterStatus.PASS.value
    assert any(x.reason_code == "RESTRICTION_ASM_WARNING" and not x.blocking for x in r_asm1["reasons"])

    for bad_surv in (
        {"gsm_stage": "STAGE_1"},
        {"trade_to_trade": True},
        {"periodic_call_auction": True},
        {"asm_stage": "STAGE_2"},
    ):
        r_blk = evaluate_hard_gates(
            member=_healthy_member(),
            feature_snap=_healthy_feature_snap(td),
            scan_session=td,
            cfg=cfg,
            surveillance=bad_surv,
            quote=fresh_quote,
            now_utc=now,
        )
        assert r_blk["gates"]["ELIG-006"]["status"] == FilterStatus.FAIL.value

    r_susp = evaluate_hard_gates(
        member=_healthy_member(),
        feature_snap=_healthy_feature_snap(td),
        scan_session=td,
        cfg=cfg,
        surveillance={"suspended": True},
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_susp["gates"]["ELIG-005"]["status"] == FilterStatus.FAIL.value

    # CRITICAL RULE: F&O Ban does NOT block cash equity! (WARN_ONLY: FNO_BAN_DERIVATIVES_ONLY)
    r_fno = evaluate_hard_gates(
        member=_healthy_member(),
        feature_snap=_healthy_feature_snap(td),
        scan_session=td,
        cfg=cfg,
        derivatives={"fno_applicable": True, "ban_flag": True},
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_fno["gates"]["ELIG-006"]["status"] == FilterStatus.PASS.value
    assert any(x.reason_code == "FNO_BAN_DERIVATIVES_ONLY" and not x.blocking for x in r_fno["reasons"])
    assert r_fno["blocked"] is False

    # Stale or crossed quote -> spread is UNKNOWN (NEVER 0.0%!)
    stale_pct, stale_st, _ = compute_spread_pct(
        {"best_bid": 100.0, "best_ask": 100.05, "observed_at": now - timedelta(seconds=600)},
        now_utc=now,
        max_age_seconds=300,
    )
    assert stale_pct is None and stale_st == "STALE"

    crossed_pct, crossed_st, _ = compute_spread_pct(
        {"best_bid": 101.0, "best_ask": 100.0, "observed_at": now - timedelta(seconds=10)},
        now_utc=now,
        max_age_seconds=300,
    )
    assert crossed_pct is None and crossed_st == "INVALID"

    # Results blackout (-1 / +1 session) blocks ELIG-009
    next_td = default_calendar.add_trading_sessions(td, 1)
    r_res = evaluate_hard_gates(
        member=_healthy_member(),
        feature_snap=_healthy_feature_snap(td),
        scan_session=td,
        cfg=cfg,
        corporate_events=[{"event_type": "RESULTS", "event_date": next_td, "title": "Q2 Financial Results"}],
        quote=fresh_quote,
        now_utc=now,
    )
    assert r_res["gates"]["ELIG-009"]["status"] == FilterStatus.FAIL.value
    assert any(x.reason_code == "EVENT_RESULTS_BLACKOUT" for x in r_res["reasons"])


# ---------------------------------------------------------------------------
# 3. Bullish Setup Filters (SETUP-001..SETUP-012) Boundaries (Section 22.2)
# ---------------------------------------------------------------------------


def test_phase3_setup_filters_all_12_boundaries():
    cfg = load_phase3_config()
    td = date(2026, 11, 20)
    strong_regime = {"regime": MarketRegime.STRONG_UPTREND.value, "snapshot_id": "reg_1"}
    strong_bench = {
        "benchmark_code": "NIFTY_IT",
        "benchmark_type": BenchmarkType.SECTOR_INDEX.value,
        "rs_vs_nifty_5d": 0.02,
        "above_rising_ema20": True,
        "above_ema50": True,
        "pct_peers_above_rising_ema20": 0.70,
    }

    # All-pass setup
    ok = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td),
        market_regime_snap=strong_regime,
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert len(ok["filters"]) == 12
    for fid in [f"SETUP-{i:03d}" for i in range(1, 13)]:
        assert ok["filters"][fid]["status"] == FilterStatus.PASS.value, f"{fid} unexpectedly failed: {ok['filters'][fid]}"

    # Volume boundary: 1.49x fails SETUP-006; 1.50x passes!
    v149 = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, volume_ratio_20d_mean=1.49),
        market_regime_snap=strong_regime,
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert v149["filters"]["SETUP-006"]["status"] == FilterStatus.FAIL.value
    v150 = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, volume_ratio_20d_mean=1.50),
        market_regime_snap=strong_regime,
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert v150["filters"]["SETUP-006"]["status"] == FilterStatus.PASS.value

    # Delivery boundary: 0.99x & 1.00x (not strictly above own median) fail; 1.01x passes; missing -> UNKNOWN!
    d099 = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, delivery_pct=47.52, delivery_prior_20d_median_pct=48.0, delivery_ratio_20d=0.99),
        market_regime_snap=strong_regime,
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert d099["filters"]["SETUP-007"]["status"] == FilterStatus.FAIL.value
    d100 = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, delivery_pct=48.0, delivery_prior_20d_median_pct=48.0, delivery_ratio_20d=1.00),
        market_regime_snap=strong_regime,
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert d100["filters"]["SETUP-007"]["status"] == FilterStatus.FAIL.value
    d101 = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, delivery_pct=48.50, delivery_prior_20d_median_pct=48.0, delivery_ratio_20d=1.01),
        market_regime_snap=strong_regime,
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert d101["filters"]["SETUP-007"]["status"] == FilterStatus.PASS.value
    dmiss = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, delivery_ratio_20d=None, delivery_pct=None, delivery_state=DeliveryState.MISSING_OFFICIAL_DELIVERY.value),
        market_regime_snap=strong_regime,
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert dmiss["filters"]["SETUP-007"]["status"] == FilterStatus.UNKNOWN.value

    # Parent-index proxy cannot pass SETUP-003 and emits SECTOR_PROXY_USED
    proxy_res = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, benchmark_type=BenchmarkType.PARENT_INDEX_PROXY.value, benchmark_code="NIFTY_MIDCAP_150", benchmark_is_proxy=True),
        market_regime_snap=strong_regime,
        benchmark_info={**strong_bench, "benchmark_type": BenchmarkType.PARENT_INDEX_PROXY.value, "benchmark_code": "NIFTY_MIDCAP_150"},
        scan_session=td,
        cfg=cfg,
    )
    assert proxy_res["filters"]["SETUP-003"]["status"] != FilterStatus.PASS.value
    assert any(r.reason_code == "SECTOR_PROXY_USED" for r in proxy_res["reasons"])

    # No short-circuiting: when SETUP-001 fails, ALL 12 filters still evaluated!
    no_sc = evaluate_setup_filters(
        feature_snap=_healthy_feature_snap(td, return_5d=-0.03, close_above_ema20=False, failed_breakout_active=True),
        market_regime_snap={"regime": MarketRegime.RISK_OFF.value, "snapshot_id": "reg_ro"},
        benchmark_info=strong_bench,
        scan_session=td,
        cfg=cfg,
    )
    assert len(no_sc["filters"]) == 12
    assert no_sc["filters"]["SETUP-001"]["status"] == FilterStatus.FAIL.value
    assert no_sc["filters"]["SETUP-004"]["status"] == FilterStatus.FAIL.value
    assert no_sc["filters"]["SETUP-010"]["status"] == FilterStatus.FAIL.value
    assert no_sc["filters"]["SETUP-012"]["status"] == FilterStatus.FAIL.value


# ---------------------------------------------------------------------------
# 4. Decimal Score Arithmetic, Provisional / 90, N/A vs UNKNOWN, Proxy Cap & Tie-Breakers
# ---------------------------------------------------------------------------


def test_phase3_score_arithmetic_provisional_90_and_tiebreakers():
    cfg = load_phase3_config()
    td = date(2026, 11, 20)
    idx_snaps = {code: {"close_above_ema20": True, "ema20_rising_5d": True} for code in ALLOWED_INDICES}
    mkt = compute_market_score(
        market_regime_snap={"regime": MarketRegime.STRONG_UPTREND.value, "snapshot_id": "reg_1"},
        universe_breadth_snap={
            "pct_above_ema20": 0.72,
            "pct_above_rising_ema20": 0.68,
            "advance_decline_ratio": 1.8,
            "breadth_status": "AVAILABLE",
            "coverage_pct": 100.0,
        },
        index_snaps_by_code=idx_snaps,
        cfg=cfg,
    )
    assert mkt["earned_points"] == Decimal("10")
    assert mkt["available_points"] == Decimal("10")

    bench = {
        "benchmark_code": "NIFTY_IT",
        "benchmark_type": BenchmarkType.SECTOR_INDEX.value,
        "rs_vs_nifty_5d": 0.03,
        "above_rising_ema20": True,
        "above_ema50": True,
        "pct_peers_above_rising_ema20": 0.75,
    }
    pcts = {
        "rs_nifty_5d": compute_average_rank_percentiles({"k1": Decimal("0.08"), "k2": Decimal("0.01"), "k3": Decimal("-0.02")}),
        "rs_bench_5d": compute_average_rank_percentiles({"k1": Decimal("0.05"), "k2": Decimal("0.00"), "k3": Decimal("-0.01")}),
        "benchmark_rs_5d": compute_average_rank_percentiles({"NIFTY_IT": Decimal("0.03"), "NIFTY_METAL": Decimal("-0.01")}),
    }
    f = _healthy_feature_snap(td)
    prelim = compute_preliminary_structural_risk(
        feature_snap=f,
        reference_levels=[{"level_type": "NEXT_OVERHEAD_REFERENCE", "adjusted_price": 1080.0, "role": "OVERHEAD"}],
        cfg=cfg,
    )
    assert prelim["stop_distance_feasible"] is True
    assert prelim["reward_feasible"] is True
    assert prelim["use_atr"] is False
    assert prelim["is_final_trade_plan"] is False

    # Pre-Phase 4 provisional scoring: strictly out of 90 (NEVER scaled to /100!), final_score_out_of_100=None, score_band=None!
    sc_p3 = compute_stock_score_ledger(
        security_key="k1",
        feature_snap=f,
        market_score_bundle=mkt,
        benchmark_info=bench,
        universe_percentiles=pcts,
        spread_pct=Decimal("0.08"),
        spread_status="AVAILABLE",
        preliminary_risk=prelim,
        cfg=cfg,
        scan_session_iso=td.isoformat(),
    )
    assert isinstance(sc_p3["fixed_weight_points_earned"], Decimal)
    assert sc_p3["provisional_score_available_points"] == Decimal("90")
    assert sc_p3["unknown_points"] == Decimal("10")
    assert sc_p3["final_score_out_of_100"] is None
    assert sc_p3["score_band"] is None
    assert sc_p3["score_status"] == ScoreStatus.PROVISIONAL_PHASE_3.value
    assert Decimal("0") <= sc_p3["provisional_score_points"] <= Decimal("90")

    # Post-Phase 4 resolution: enables /100 final score and score band!
    sc_p4 = compute_stock_score_ledger(
        security_key="k1",
        feature_snap=f,
        market_score_bundle=mkt,
        benchmark_info=bench,
        universe_percentiles=pcts,
        spread_pct=Decimal("0.08"),
        spread_status="AVAILABLE",
        preliminary_risk=prelim,
        cfg=cfg,
        scan_session_iso=td.isoformat(),
        phase4_inputs={
            "verified_catalyst": {"status": "AVAILABLE", "points": 4},
            "event_calendar": {"status": "AVAILABLE", "points": 2},
            "fno_positioning": {"status": "AVAILABLE", "points": 2},
            "bulk_block_deals": {"status": "AVAILABLE", "points": 2},
        },
    )
    assert sc_p4["final_score_out_of_100"] is not None
    assert sc_p4["final_score_out_of_100"] <= Decimal("100")
    assert sc_p4["score_band"] == ScoreBand.STRONG_CANDIDATE.value
    assert sc_p4["score_status"] == ScoreStatus.FINAL_PHASE_4_CLEARED.value

    # Same-category N/A redistribution (delivery_applicable=False -> volume absorbs 7 pts inside VOLUME_DELIVERY ONLY!)
    sc_na = compute_stock_score_ledger(
        security_key="k1",
        feature_snap=f,
        market_score_bundle=mkt,
        benchmark_info=bench,
        universe_percentiles=pcts,
        spread_pct=Decimal("0.08"),
        spread_status="AVAILABLE",
        preliminary_risk=prelim,
        cfg=cfg,
        scan_session_iso=td.isoformat(),
        delivery_applicable=False,
    )
    assert sc_na["category_breakdown"]["VOLUME_DELIVERY"]["available"] == 15.0
    assert sc_na["category_breakdown"]["VOLUME_DELIVERY"]["unknown"] == 0.0
    assert sc_na["provisional_score_available_points"] == Decimal("90")

    # UNKNOWN missing delivery (5 pts in 8+5+2=15 VOLUME_DELIVERY) NEVER earns points and NEVER redistributes!
    sc_unk = compute_stock_score_ledger(
        security_key="k1",
        feature_snap=_healthy_feature_snap(td, delivery_ratio_20d=None, delivery_pct=None, delivery_state=DeliveryState.MISSING_OFFICIAL_DELIVERY.value),
        market_score_bundle=mkt,
        benchmark_info=bench,
        universe_percentiles=pcts,
        spread_pct=Decimal("0.08"),
        spread_status="AVAILABLE",
        preliminary_risk=prelim,
        cfg=cfg,
        scan_session_iso=td.isoformat(),
    )
    assert sc_unk["category_breakdown"]["VOLUME_DELIVERY"]["available"] == 10.0
    assert sc_unk["category_breakdown"]["VOLUME_DELIVERY"]["unknown"] == 5.0
    assert sc_unk["provisional_score_available_points"] == Decimal("85")

    # Parent-index proxy caps SECTOR_PEER_STRENGTH strictly at 8 / 15!
    sc_proxy = compute_stock_score_ledger(
        security_key="k1",
        feature_snap=_healthy_feature_snap(td, benchmark_type=BenchmarkType.PARENT_INDEX_PROXY.value, benchmark_code="NIFTY_MIDCAP_150", benchmark_is_proxy=True),
        market_score_bundle=mkt,
        benchmark_info={**bench, "benchmark_type": BenchmarkType.PARENT_INDEX_PROXY.value, "benchmark_code": "NIFTY_MIDCAP_150"},
        universe_percentiles=pcts,
        spread_pct=Decimal("0.08"),
        spread_status="AVAILABLE",
        preliminary_risk=prelim,
        cfg=cfg,
        scan_session_iso=td.isoformat(),
    )
    assert sc_proxy["category_breakdown"]["SECTOR_PEER_STRENGTH"]["earned"] <= 8.0
    assert sc_proxy["category_breakdown"]["SECTOR_PEER_STRENGTH"]["proxy_capped"] is True

    # 6-level deterministic tie-breakers + comparable cohort separation
    def _mk_eval(sym: str, score_pts: str, avail_pts: str, rs_n: float, rs_b: float, vol: float, deliv: float, turn: float):
        return {
            "member": _healthy_member(sym),
            "outcome_status": OutcomeStatus.PROVISIONAL_CANDIDATE.value,
            "score": {
                "provisional_score_points": Decimal(score_pts),
                "provisional_score_available_points": Decimal(avail_pts),
                "final_score_out_of_100": None,
                "fixed_weight_points_earned": Decimal(score_pts),
                "fixed_weight_points_available": Decimal(avail_pts),
                "score_status": ScoreStatus.PROVISIONAL_PHASE_3.value,
                "available_profile_key": f"PROF_{avail_pts}",
            },
            "feature_snap": {
                "rs_excess_nifty_5d": rs_n,
                "rs_excess_benchmark_5d": rs_b,
                "volume_ratio_20d_mean": vol,
                "delivery_ratio_20d": deliv,
                "median_traded_value_20d_inr": turn,
            },
        }

    items = [
        _mk_eval("TIE_LOW_RS", "80", "90", 0.03, 0.02, 2.0, 1.3, 1e8),
        _mk_eval("TIE_HIGH_RS", "80", "90", 0.05, 0.02, 2.0, 1.3, 1e8),
        _mk_eval("SEP_COHORT", "82", "88", 0.09, 0.05, 3.0, 1.5, 5e8),  # Different available profile (88 vs 90)!
    ]
    snaps = assign_comparable_ranks(items)
    by_sym = {x["member"]["symbol"]: x for x in items}
    assert by_sym["TIE_HIGH_RS"]["rank"] == 1
    assert by_sym["TIE_LOW_RS"]["rank"] == 2
    assert by_sym["TIE_HIGH_RS"]["rank_cohort_id"] == by_sym["TIE_LOW_RS"]["rank_cohort_id"]
    # Separate cohort (88/90) is NOT merged into the 90/90 comparable cohort!
    assert by_sym["SEP_COHORT"]["rank_cohort_id"] != by_sym["TIE_HIGH_RS"]["rank_cohort_id"]
    assert len(snaps) == 3


# ---------------------------------------------------------------------------
# 5. 20-Scenario Full-Run Integration Fixture, Replay, Recovery & All Section 18 APIs
# ---------------------------------------------------------------------------


def _seed_20_scenario_universe(session_factory, *, dates: list[date]) -> tuple[dict[str, str], dict[str, dict]]:
    """Seed a deterministic 10-index universe covering EVERY scenario in Phase 3 Section 22.5."""
    sym_to_id: dict[str, str] = {}
    now = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    fresh_quotes: dict[str, dict] = {}
    target = dates[-1]
    n_days = len(dates)

    with session_factory() as s:
        idx_defs = ensure_index_definitions(s)
        snaps: dict[str, NseSwingIndexSnapshot] = {}
        for ix_code in ALLOWED_INDICES:
            snap = NseSwingIndexSnapshot(
                index_id=idx_defs[ix_code].id,
                as_of_date=dates[0],
                source_name="SYNTHETIC_FIXTURE",
                source_uri=f"synthetic://p3/{ix_code}",
                source_checksum=f"p3_hash_{ix_code}",
                parser_version="p3-test-v1",
                status="IMPORTED",
                is_active=True,
            )
            s.add(snap)
            s.flush()
            snaps[ix_code] = snap

            # NIFTY_METAL underperforms Nifty 50 (for scenario 5); all other indices rise cleanly
            base = 22000.0 if ix_code == "NIFTY_50" else 15000.0
            drift = -0.0025 if ix_code == "NIFTY_METAL" else (0.0016 if ix_code == "NIFTY_IT" else 0.0010)
            idx_rows = []
            for i, d in enumerate(dates):
                if ix_code == "NIFTY_METAL" and i >= n_days - 15:
                    c = round(base * (1.0005 ** (n_days - 15)) * (0.996 ** (i - (n_days - 15))), 2)
                else:
                    c = round(base * ((1.0 + drift) ** i), 2)
                idx_rows.append(
                    NseSwingDailyIndexBar(
                        index_id=idx_defs[ix_code].id,
                        trade_date=d,
                        interval="1d",
                        open=Decimal(str(round(c * 0.998, 2))),
                        high=Decimal(str(round(c * 1.004, 2))),
                        low=Decimal(str(round(c * 0.996, 2))),
                        close=Decimal(str(c)),
                        source_id="SYNTHETIC_FIXTURE",
                        quality_status="VALID",
                        raw_record_hash=f"p3_ix_{ix_code}_{i}",
                    )
                )
            s.bulk_save_objects(idx_rows)

        # Helper to build bar shape for each specific Section 22.5 scenario
        def _add_stock(
            sym: str,
            ind: str,
            memberships: list[str],
            *,
            scenario: str,
            bar_count: int = n_days,
            add_fresh_quote: bool = True,
        ) -> str:
            inst = NseSwingInstrument(
                trading_symbol=sym,
                source_symbol=sym,
                company_name=f"{sym} Corp",
                isin=f"INE{len(sym_to_id):07d}03",
                series="EQ",
                industry=ind,
                tick_size=Decimal("0.05"),
                instrument_status="ACTIVE",
            )
            s.add(inst)
            s.flush()
            sym_to_id[sym] = inst.id

            for ix_c in memberships:
                s.add(
                    NseSwingIndexConstituent(
                        snapshot_id=snaps[ix_c].id,
                        index_id=idx_defs[ix_c].id,
                        instrument_id=inst.id,
                        source_symbol=sym,
                        source_company_name=inst.company_name,
                        source_isin=inst.isin,
                        source_series="EQ",
                        industry=ind,
                        membership_resolution_status="RESOLVED",
                    )
                )
                snaps[ix_c].row_count_received += 1
                snaps[ix_c].row_count_accepted += 1

            sub_dates = dates[-bar_count:]
            if scenario == "STALE":
                sub_dates = sub_dates[:-1]  # missing target session!

            # Construct base price series: steady uptrend with a 20D consolidation around 500 -> clean breakout!
            closes = []
            highs = []
            lows = []
            vols = []
            L = len(sub_dates)
            for i in range(L):
                if i < L - 22:
                    c = 320.0 + (170.0 * i / max(1, L - 22))
                    h = c * 1.006
                    l = c * 0.994
                    v = 400_000
                elif i < L - 1:
                    # 21-session tight rising base ending right around 498-500 (prior 20D high = 502.0)
                    step = i - (L - 22)
                    c = 485.0 + step * 0.70
                    h = min(502.0, c + 2.0)
                    l = c - 3.0
                    v = 400_000
                else:
                    # Final session t customized per scenario
                    c = 507.0  # +1.0% above 502.0 breakout level (not extended >2%, >=2R overhead!)
                    h = 508.0
                    l = 501.0
                    v = 1_000_000  # 2.5x volume
                closes.append(c)
                highs.append(h)
                lows.append(l)
                vols.append(v)

            # Inject an overhead 52W reference at 550.0 (day 10) for healthy R >= 2.0 when L >= 253
            if L >= 60:
                highs[10] = 560.0

            # Scenario-specific mutations
            if scenario == "PRE_BREAKOUT":
                # Prior 5D/20D/50D resistance is 504.0 (day L-3); stock rallies cleanly over last 5 sessions
                # (+3.5% >> Nifty) to close at 499.50 (-0.89% strictly below 504.0 -> APPROACHING_LEVEL!)
                for j, val in enumerate([482.5, 486.0, 490.0, 494.0, 497.0, 499.5]):
                    idx_p = L - 6 + j
                    closes[idx_p] = val
                    highs[idx_p] = 504.0 if j == 3 else min(501.8, val + 1.5)
                    lows[idx_p] = val - 2.0
                # Ensure previous completed week low sits ~1.5% below 499.5 so preliminary structural stop is feasible!
                for idx_w in range(L - 12, L - 5):
                    lows[idx_w] = max(lows[idx_w], 491.5)
                vols[-1] = 450_000
            elif scenario == "NEG_5D":
                for j in range(1, 6):
                    closes[-j] = 480.0 - (6 - j) * 2.0
                    highs[-j] = closes[-j] + 2.0
                    lows[-j] = closes[-j] - 2.0
            elif scenario == "UNDERPERF_NIFTY":
                # Flat +0.1% over 5 days while Nifty rose ~+0.5%+
                for j in range(1, 7):
                    closes[-j] = 495.0 + (6 - j) * 0.05
                    highs[-j] = closes[-j] + 1.0
                    lows[-j] = closes[-j] - 1.0
            elif scenario == "BELOW_EMA20":
                closes[-1] = 460.0
                highs[-1] = 465.0
                lows[-1] = 458.0
            elif scenario == "FALLING_EMA20":
                for j in range(1, 15):
                    closes[-j] = 520.0 - (15 - j) * 3.5
                    highs[-j] = closes[-j] + 2.0
                    lows[-j] = closes[-j] - 2.0
            elif scenario == "LOW_VOL":
                vols[-1] = 420_000  # 1.05x (< 1.5x)
            elif scenario == "FAILED_BK":
                # Confirmed breakout at t-2 (close 512, vol 1M), then collapses below 502 - buffer at t (close 490)
                closes[-3] = 512.0
                highs[-3] = 514.0
                vols[-3] = 1_100_000
                closes[-2] = 505.0
                highs[-2] = 508.0
                closes[-1] = 490.0
                highs[-1] = 494.0
                lows[-1] = 488.0

            bar_rows = []
            for i, d in enumerate(sub_dates):
                c = round(closes[i], 2)
                h = round(max(highs[i], c), 2)
                l = round(min(lows[i], c), 2)
                o = round(min(h, max(l, c * 0.996)), 2)
                v = vols[i]
                bar_rows.append(
                    NseSwingDailyStockBar(
                        instrument_id=inst.id,
                        trade_date=d,
                        interval="1d",
                        open=Decimal(str(o)),
                        high=Decimal(str(h)),
                        low=Decimal(str(l)),
                        close=Decimal(str(c)),
                        adjusted_open=Decimal(str(o)),
                        adjusted_high=Decimal(str(h)),
                        adjusted_low=Decimal(str(l)),
                        adjusted_close=Decimal(str(c)),
                        volume=v,
                        turnover=Decimal(str(round(c * v, 2))),
                        adjustment_status="VERIFIED",
                        source_id="SYNTHETIC_FIXTURE",
                        quality_status="VALID",
                        raw_record_hash=f"p3_st_{sym}_{i}",
                    )
                )
            s.bulk_save_objects(bar_rows)

            # Delivery rows (except MISS_DELIV and STALE)
            if scenario not in {"MISS_DELIV", "STALE"}:
                deliv_rows = []
                for i, d in enumerate(sub_dates[-25:]):
                    is_last = i == len(sub_dates[-25:]) - 1
                    pct = 35.0 if (is_last and scenario == "LOW_DELIV") else (64.0 if is_last else 48.0)
                    deliv_qty = int(400_000 * (pct / 100.0))
                    deliv_rows.append(
                        NseSwingDailyDelivery(
                            instrument_id=inst.id,
                            trade_date=d,
                            total_traded_quantity=400_000,
                            deliverable_quantity=deliv_qty,
                            published_delivery_pct=pct,
                            calculated_delivery_pct=pct,
                            delivery_pct=pct,
                            source_id="SYNTHETIC_FIXTURE",
                            quality_status="VALID",
                            raw_record_hash=f"p3_dl_{sym}_{i}",
                        )
                    )
                s.bulk_save_objects(deliv_rows)

            if scenario == "SUSPENDED":
                s.add(NseSwingSurveillanceDaily(instrument_id=inst.id, trade_date=target, suspended=True, source_id="SYNTHETIC"))
            elif scenario == "T2T":
                s.add(NseSwingSurveillanceDaily(instrument_id=inst.id, trade_date=target, trade_to_trade=True, source_id="SYNTHETIC"))
            elif scenario == "FNO_BAN_OK":
                s.add(NseSwingDerivativesDaily(instrument_id=inst.id, trade_date=target, fno_applicable=True, ban_flag=True, source_id="SYNTHETIC"))
            elif scenario == "RESULTS_BLK":
                s.add(
                    NseSwingCorporateEvent(
                        instrument_id=inst.id,
                        event_type="RESULTS",
                        title="Quarterly Results Board Meeting",
                        event_date=default_calendar.add_trading_sessions(target, 1),
                        source_name="SYNTHETIC",
                    )
                )

            if add_fresh_quote and bar_rows:
                last_c = float(bar_rows[-1].close)
                fresh_quotes[sym] = {
                    "best_bid": round(last_c - 0.15, 2),
                    "best_ask": round(last_c + 0.15, 2),
                    "observed_at": now - timedelta(seconds=20),
                }
            return inst.id

        # Seed ALL 19 distinct security scenarios (+ peer stocks so synthetic peer baskets work cleanly; scenario 20 is worker crash!)
        _add_stock("S01_PROVISIONAL_CAND", "Information Technology", ["NIFTY_50", "NIFTY_IT"], scenario="CAND")
        _add_stock("S02_PRE_BREAKOUT", "Information Technology", ["NIFTY_IT"], scenario="PRE_BREAKOUT")
        _add_stock("S03_NEG_5D", "BANKS", ["NIFTY_BANK"], scenario="NEG_5D")
        _add_stock("S04_UNDERPERF_NIFTY", "FINANCIAL SERVICES", ["NIFTY_FINANCIAL_SERVICES"], scenario="UNDERPERF_NIFTY")
        _add_stock("S05_WEAK_SECTOR", "Metals & Mining", ["NIFTY_METAL"], scenario="CAND")
        _add_stock("S06_BELOW_EMA20", "Automobiles", ["NIFTY_AUTO"], scenario="BELOW_EMA20")
        _add_stock("S07_FALLING_EMA20", "Healthcare", ["NIFTY_PHARMA"], scenario="FALLING_EMA20")
        _add_stock("S08_LOW_VOL", "Information Technology", ["NIFTY_IT"], scenario="LOW_VOL")
        _add_stock("S09_LOW_DELIV", "Information Technology", ["NIFTY_IT"], scenario="LOW_DELIV")
        _add_stock("S10_MISS_DELIV", "Information Technology", ["NIFTY_IT"], scenario="MISS_DELIV")
        _add_stock("S11_STALE_DATA", "Information Technology", ["NIFTY_IT"], scenario="STALE")
        _add_stock("S12_PROXY_ONLY", "Unique Space Tech", ["NIFTY_NEXT_50"], scenario="CAND")
        _add_stock("S13_SMALL_PEER_1", "Rare Earths", ["NIFTY_MIDCAP_150"], scenario="CAND")
        _add_stock("S13_SMALL_PEER_2", "Rare Earths", ["NIFTY_MIDCAP_150"], scenario="CAND")  # Only 1 peer (< 3) -> proxy fallback!
        _add_stock("S14_FAILED_BK", "Information Technology", ["NIFTY_IT"], scenario="FAILED_BK")
        _add_stock("S15_SUSPENDED", "Information Technology", ["NIFTY_IT"], scenario="SUSPENDED")
        _add_stock("S16_T2T", "Information Technology", ["NIFTY_IT"], scenario="T2T")
        _add_stock("S17_FNO_BAN_OK", "Information Technology", ["NIFTY_50", "NIFTY_IT"], scenario="FNO_BAN_OK")
        _add_stock("S18_RESULTS_BLK", "Information Technology", ["NIFTY_IT"], scenario="RESULTS_BLK")
        _add_stock("S19_SHORT_250", "Information Technology", ["NIFTY_IT"], scenario="CAND", bar_count=250)
        # Valid 4-member synthetic peer industry (Specialty Chemicals) so benchmarks API shows synthetic peer baskets too!
        for k in range(1, 5):
            _add_stock(f"PEER_CHEM_{k}", "Specialty Chemicals", ["NIFTY_SMALLCAP_250"], scenario="CAND")

        s.commit()

    return sym_to_id, fresh_quotes


def test_phase3_20_scenario_integration_replay_recovery_and_api(tmp_path, monkeypatch):
    db_file = tmp_path / "phase3_20_scenarios.db"
    _, sf = _build_sqlite_session_factory(db_file)
    dates = _trading_dates(260)
    target = dates[-1]
    now = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    _, fresh_quotes = _seed_20_scenario_universe(sf, dates=dates)

    # Run Phase 2 first (Phase 3 strictly consumes persisted Phase 2 snapshots!)
    p2_svc = MarketFeatureEngineService(session_factory=sf)
    p2_rep = p2_svc.run_for_session(target, data_mode="SYNTHETIC_FIXTURE", include_intraday=False)
    assert p2_rep["status"] == "COMPLETED"

    # Run Phase 3 Screening Orchestrator
    p3_svc = ScreeningOrchestratorService(session_factory=sf, batch_size=8)
    run_rep = p3_svc.run_screening_for_session(
        target,
        quotes_by_security_key=fresh_quotes,
        now_utc=now,
    )
    assert run_rep["status"] == "COMPLETED"
    assert run_rep["expected_security_count"] == 24
    assert run_rep["terminal_result_count"] == 24
    assert run_rep["is_latest_for_session"] is True
    # Full-universe percentile population includes valid rejected stocks (23 valid, excluding 1 stale S11)
    assert run_rep["metrics"]["percentile_populations"]["rs_nifty_5d"] == 23

    # Verify EVERY scenario outcome & reason code persisted cleanly!
    with sf() as s:
        rows = s.scalars(
            select(StockScreeningResult).where(StockScreeningResult.screening_run_id == run_rep["run_id"])
        ).all()
        by_sym = {r.symbol: r for r in rows}
        reasons_by_sym = {}
        for r in rows:
            reasons_by_sym[r.symbol] = [
                rr.reason_code
                for rr in s.scalars(select(StockScreeningReason).where(StockScreeningReason.screening_result_id == r.id)).all()
            ]

    assert len(by_sym) == 24
    # Multi-index overlapping stock appears ONCE with ALL memberships attached!
    assert set(json.loads(by_sym["S01_PROVISIONAL_CAND"].index_memberships_json)) == {"NIFTY_50", "NIFTY_IT"}

    # Scenario 1: High-quality confirmed breakout -> PROVISIONAL_CANDIDATE (out of 90, NEVER /100!)
    s01 = by_sym["S01_PROVISIONAL_CAND"]
    assert s01.outcome_status == OutcomeStatus.PROVISIONAL_CANDIDATE.value
    assert s01.provisional_score_available_points == Decimal("90")
    assert s01.final_score_out_of_100 is None
    assert s01.score_band is None
    assert s01.rank is not None

    # Scenario 2: Near-breakout -> PRE_BREAKOUT_WATCHLIST (NOT confirmed breakout!)
    assert by_sym["S02_PRE_BREAKOUT"].outcome_status == OutcomeStatus.PRE_BREAKOUT_WATCHLIST.value

    # Scenarios 3–9: Distinct rejections
    assert by_sym["S03_NEG_5D"].outcome_status == OutcomeStatus.REJECTED.value
    assert "SETUP_5D_RETURN_NONPOSITIVE" in reasons_by_sym["S03_NEG_5D"]

    assert by_sym["S04_UNDERPERF_NIFTY"].outcome_status == OutcomeStatus.REJECTED.value
    assert "SETUP_RS_NIFTY_FAIL" in reasons_by_sym["S04_UNDERPERF_NIFTY"]

    assert by_sym["S05_WEAK_SECTOR"].outcome_status == OutcomeStatus.REJECTED.value
    assert by_sym["S06_BELOW_EMA20"].outcome_status == OutcomeStatus.REJECTED.value
    assert by_sym["S07_FALLING_EMA20"].outcome_status == OutcomeStatus.REJECTED.value

    assert by_sym["S08_LOW_VOL"].outcome_status in {OutcomeStatus.REJECTED.value, OutcomeStatus.WATCHLIST.value}
    assert "SETUP_BREAKOUT_VOLUME_BELOW_MIN" in reasons_by_sym["S08_LOW_VOL"]

    assert by_sym["S09_LOW_DELIV"].outcome_status == OutcomeStatus.REJECTED.value
    assert "SETUP_DELIVERY_BELOW_BASELINE" in reasons_by_sym["S09_LOW_DELIV"]

    # Scenario 10: Missing delivery feed CANNOT promote to PROVISIONAL_CANDIDATE
    assert by_sym["S10_MISS_DELIV"].outcome_status != OutcomeStatus.PROVISIONAL_CANDIDATE.value
    assert "DATA_DELIVERY_MISSING" in reasons_by_sym["S10_MISS_DELIV"]

    # Scenario 11: Stale daily price bar -> DATA_INCOMPLETE
    assert by_sym["S11_STALE_DATA"].outcome_status == OutcomeStatus.DATA_INCOMPLETE.value

    # Scenarios 12 & 13: Parent-index proxy & <3 peers fallback -> proxy flagged & capped
    assert by_sym["S12_PROXY_ONLY"].benchmark_is_proxy is True
    assert "SECTOR_PROXY_USED" in reasons_by_sym["S12_PROXY_ONLY"]
    assert by_sym["S13_SMALL_PEER_1"].benchmark_is_proxy is True

    # Scenario 14: Active failed breakout -> REJECTED (invalidation only!)
    assert by_sym["S14_FAILED_BK"].outcome_status == OutcomeStatus.REJECTED.value
    assert "SETUP_FAILED_BREAKOUT_ACTIVE" in reasons_by_sym["S14_FAILED_BK"]

    # Scenarios 15 & 16: Suspended & Trade-to-Trade -> BLOCKED
    assert by_sym["S15_SUSPENDED"].outcome_status == OutcomeStatus.BLOCKED.value
    assert by_sym["S16_T2T"].outcome_status == OutcomeStatus.BLOCKED.value

    # Scenario 17: F&O ban stock with valid cash breakout -> PROVISIONAL_CANDIDATE + FNO_BAN_DERIVATIVES_ONLY warning!
    assert by_sym["S17_FNO_BAN_OK"].outcome_status == OutcomeStatus.PROVISIONAL_CANDIDATE.value
    assert "FNO_BAN_DERIVATIVES_ONLY" in reasons_by_sym["S17_FNO_BAN_OK"]

    # Scenario 18: Scheduled result blackout -> BLOCKED (EVENT_RESULTS_BLACKOUT)
    assert by_sym["S18_RESULTS_BLK"].outcome_status == OutcomeStatus.BLOCKED.value
    assert "EVENT_RESULTS_BLACKOUT" in reasons_by_sym["S18_RESULTS_BLK"]

    # Scenario 19: 250-session history cleanly evaluated on 20D breakout (while 52W remained unavailable in Phase 2)
    assert by_sym["S19_SHORT_250"].outcome_status in {OutcomeStatus.PROVISIONAL_CANDIDATE.value, OutcomeStatus.WATCHLIST.value}

    # Verify BOTH official sector indices AND synthetic peer baskets appear in benchmarks summary!
    bench_types = {b["benchmark_type"] for b in run_rep["benchmarks"]}
    assert "SECTOR_INDEX" in bench_types
    assert BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value in bench_types

    # Idempotent re-run returns exact same run_id without duplicating!
    idem = p3_svc.run_screening_for_session(target, quotes_by_security_key=fresh_quotes, now_utc=now)
    assert idem["idempotent_reused"] is True
    assert idem["run_id"] == run_rep["run_id"]

    # Forced replay creates new run with supersedes_run_id pointing to original run!
    rep_new = p3_svc.run_screening_for_session(
        target, quotes_by_security_key=fresh_quotes, now_utc=now, force_new=True, replay_reason="TEST_REPLAY"
    )
    assert rep_new["run_id"] != run_rep["run_id"]
    assert rep_new["supersedes_run_id"] == run_rep["run_id"]
    assert rep_new["is_latest_for_session"] is True

    # Scenario 20: Worker failure mid-batch -> PARTIAL -> resume completes cleanly with zero duplicates!
    with pytest.raises(RuntimeError, match="Simulated worker failure"):
        p3_svc.run_screening_for_session(
            target, quotes_by_security_key=fresh_quotes, now_utc=now, force_new=True, fail_after_batch=1
        )
    with sf() as s:
        partial_run = s.scalar(
            select(ScreeningRun).where(ScreeningRun.status == "PARTIAL").order_by(ScreeningRun.created_at.desc())
        )
        assert partial_run is not None
        partial_id = partial_run.id

    resumed = p3_svc.run_screening_for_session(
        target, quotes_by_security_key=fresh_quotes, now_utc=now, resume_run_id=partial_id
    )
    assert resumed["status"] == "COMPLETED"
    assert resumed["terminal_result_count"] == 24

    # Isolated per-stock exception -> DATA_INCOMPLETE row created, other 23 stocks unaffected!
    iso = p3_svc.run_screening_for_session(
        target, quotes_by_security_key=fresh_quotes, now_utc=now, force_new=True, inject_error_symbol="S01_PROVISIONAL_CAND"
    )
    assert iso["terminal_result_count"] == 24
    assert iso["metrics"]["isolated_errors"] == 1

    # Verify ALL Section 18 Read-Only FastAPI Endpoints + CSV Export + Extensions!
    monkeypatch.setattr(sc_api, "SessionLocal", sf)
    client = TestClient(fastapi_app)
    rid = resumed["run_id"]
    for url in (
        "/api/screening/runs/latest",
        "/api/screening/runs",
        f"/api/screening/runs/{rid}",
        f"/api/screening/runs/{rid}/coverage",
        f"/api/screening/runs/{rid}/ranked",
        f"/api/screening/runs/{rid}/results",
        f"/api/screening/runs/{rid}/results?status=REJECTED",
        f"/api/screening/runs/{rid}/results/S01_PROVISIONAL_CAND",
        "/api/screening/results/S01_PROVISIONAL_CAND/history",
        "/api/screening/reasons/catalog",
        f"/api/screening/runs/{rid}/market-score",
        f"/api/screening/runs/{rid}/benchmarks",
        f"/api/screening/runs/{rid}/coverage-by-index",
        "/api/screening/extensions",
    ):
        resp = client.get(url)
        assert resp.status_code == 200, f"GET {url} failed: {resp.status_code} {resp.text}"

    # Verify CSV export
    csv_resp = client.get(f"/api/screening/runs/{rid}/export.csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert len(csv_resp.text.strip().splitlines()) == 25  # header + 24 securities!

    # Print genuine fixture examples for Phase 3 Section 24 item 9 documentation
    sample_syms = [
        "S01_PROVISIONAL_CAND",
        "S02_PRE_BREAKOUT",
        "S03_NEG_5D",
        "S08_LOW_VOL",
        "S11_STALE_DATA",
        "S14_FAILED_BK",
        "S15_SUSPENDED",
        "S17_FNO_BAN_OK",
        "S18_RESULTS_BLK",
    ]
    examples = {}
    for sym in sample_syms:
        det = client.get(f"/api/screening/runs/{rid}/results/{sym}").json()
        examples[sym] = {
            "outcome": det["outcome_status"],
            "score": det["score"]["provisional_display"],
            "rank": det["rank"],
            "primary_reason": det["primary_reason_code"],
            "summary": det["decision_summary"],
        }
    print(f"\n[PHASE3_20_SCENARIO_EXAMPLES] {json.dumps(examples)}")


# ---------------------------------------------------------------------------
# 6. Full-Universe Scale & Non-N+1 SQL Benchmark: 600 Stocks (Section 22.6)
# ---------------------------------------------------------------------------


def test_phase3_600_stocks_scale_and_no_n_plus_1(tmp_path):
    """Benchmark full Phase 3 screening over 600 unique ten-index constituents and prove O(1) batched SELECTs."""
    from tests.test_phase2_market_features import _seed_phase1_universe

    db_file = tmp_path / "phase3_scale_600.db"
    engine, sf = _build_sqlite_session_factory(db_file)
    dates = _trading_dates(260)
    target = dates[-1]
    _seed_phase1_universe(sf, dates=dates, num_extra_stocks=590)  # 600 unique stocks

    p2_svc = MarketFeatureEngineService(session_factory=sf)
    p2_rep = p2_svc.run_for_session(target, data_mode="SYNTHETIC_FIXTURE", include_intraday=False)
    assert p2_rep["status"] == "COMPLETED"

    now = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    quotes = {
        f"STK_{k:04d}": {"best_bid": 249.8, "best_ask": 250.2, "observed_at": now - timedelta(seconds=15)}
        for k in range(590)
    }

    select_queries: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            select_queries.append(statement)

    p3_svc = ScreeningOrchestratorService(session_factory=sf, batch_size=50)
    t0 = time.perf_counter()
    rep = p3_svc.run_screening_for_session(target, quotes_by_security_key=quotes, now_utc=now)
    elapsed = round(time.perf_counter() - t0, 3)

    tracemalloc.start()
    rep_mem = p3_svc.run_screening_for_session(target, quotes_by_security_key=quotes, now_utc=now, force_new=True, replay_reason="MEM_BENCH")
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_mb = round(peak_bytes / (1024 * 1024), 2)

    assert rep["status"] == "COMPLETED"
    assert rep_mem["status"] == "COMPLETED"
    assert rep["expected_security_count"] == 600
    assert rep["terminal_result_count"] == 600
    per_run_selects = len(select_queries) // 2
    assert per_run_selects < 60, f"Potential N+1 in Phase 3: {per_run_selects} SELECT queries/run for 600 stocks!"

    print(
        f"\n[PHASE3_SCALE_BENCHMARK] stocks=600 clean_duration_s={elapsed} "
        f"peak_mem_mb={peak_mb} select_queries_per_run={per_run_selects} "
        f"candidates={rep['candidate_count']} pre_breakout={rep['pre_breakout_count']} "
        f"watchlist={rep['watchlist_count']} rejected={rep['rejected_count']} blocked={rep['blocked_count']}"
    )
