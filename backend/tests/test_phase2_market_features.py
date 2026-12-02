"""Comprehensive Verification Suite for Phase 2: Market Intelligence & Stock Feature Engine.

Covers Phase 2 Specification Sections 0.3, 2, 4, 7–15, 18, 19, and 22.1–22.11:
- Scope guards & 253-session history-depth dependency enforcement
- Returns & ROC across trading-session offsets + raw/adjusted separation
- EMA(9/20/50) SMA seed + incremental parity + SMA(200) + slopes
- Wilder RSI(14) & MACD(12,26,9)
- Deterministic benchmarks + subject-excluding compounded peer baskets (>=3 valid peers/day)
- Relative strength vs Nifty 50 & primary benchmark (Nifty 50 self-RS = NOT_APPLICABLE)
- Deduplicated 10-index universe & per-index breadth (zero declines cap, <90% low coverage)
- Exact 6-state Market Regime precedence & boundaries (zero VIX/ATR/Phase 3 score)
- Breakouts (prior excludes t, exact buffer, 250 vs 253 obs 52W gate, failed breakout only after confirmed)
- Non-candlestick HH/HL & strictly no-lookahead 3L/3R rolling swing pivots
- Volume baselines, zero-range close_location=None, OBV, delivery cross-check & missingness
- Observational intraday VWAP (exact vs bar-proxy), 09:15-09:30 ORB, same-time RVOL, scope exclusion
- Provenanced S/R reference levels
- End-to-end DB persistence, idempotency, source-correction replay (data_revision lineage),
  point-in-time membership, worker crash/resume, isolated error handling, read-only FastAPI routes
- 600-stock x 300-session scale & non-N+1 SQL query count benchmark
"""
from __future__ import annotations

import copy
import json
import math
import time
import tracemalloc
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.main import app as fastapi_app
from app.market_features import api as mf_api
from app.market_features.benchmarks import (
    compute_compounded_peer_basket_returns,
    resolve_primary_benchmark_p2,
)
from app.market_features.breadth import compute_all_breadth_snapshots
from app.market_features.breakouts import compute_breakout_features
from app.market_features.config import (
    REQUIRED_FALSE_SCOPE_GUARDS,
    Phase2ScopeViolationError,
    load_phase2_config,
    validate_phase2_config,
)
from app.market_features.contracts import (
    AdRatioStatus,
    BenchmarkType,
    BreadthStatus,
    BreakoutState,
    DeliveryState,
    FeatureStatus,
    IntradayStatus,
    MarketRegime,
    PriceBasis,
    PriceStructureState,
    VwapMethod,
)
from app.market_features.delivery_features import compute_delivery_features
from app.market_features.market_regime import classify_market_regime
from app.market_features.models import (
    FeatureCalculationRun,
    FeatureDefinitionRegistry,
    IndexDailyFeatureSnapshot,
    MarketBreadthSnapshot,
    MarketRegimeSnapshot,
    PeerBasketSnapshot,
    StockDailyFeatureSnapshot,
    SupportResistanceReferenceLevel,
)
from app.market_features.momentum import compute_momentum_indicators
from app.market_features.moving_averages import (
    compute_moving_averages,
    ema_incremental_step,
    ema_series,
    sma_series,
)
from app.market_features.price_structure import (
    compute_price_structure,
    find_confirmed_swing_pivots,
)
from app.market_features.quality import prepare_validated_price_series
from app.market_features.reference_levels import compute_reference_levels
from app.market_features.relative_strength import compute_relative_strength
from app.market_features.returns import compute_returns_and_roc
from app.market_features.service import MarketFeatureEngineService
from app.market_features.volume_features import compute_obv_series, compute_volume_features
from app.market_features.vwap_orb import compute_intraday_observations
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES, INDEX_METADATA
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexConstituent,
    NseSwingIndexSnapshot,
    NseSwingInstrument,
)
from app.services.nse_swing.universe_service import ensure_index_definitions
from app.storage.database import Base


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _trading_dates(count: int, end_date: date = date(2026, 11, 20)) -> list[date]:
    """Generate `count` chronological valid NSE trading days ending on or before `end_date`."""
    start_guess = end_date - timedelta(days=int(count * 1.7) + 30)
    days = default_calendar.get_trading_days(start_guess, end_date)
    assert len(days) >= count
    return days[-count:]


def _make_bars(
    dates: list[date],
    closes: list[float],
    *,
    volumes: list[int] | None = None,
    spread_pct: float = 0.01,
    raw_closes: list[float] | None = None,
    price_basis: str = PriceBasis.SPLIT_BONUS_ADJUSTED.value,
) -> list[dict]:
    bars = []
    for i, (d, c) in enumerate(zip(dates, closes)):
        rc = raw_closes[i] if raw_closes else c
        v = volumes[i] if volumes else 1_000_000
        h = round(c * (1.0 + spread_pct), 4)
        l = round(c * (1.0 - spread_pct), 4)
        bars.append({
            "trade_date": d,
            "open": round(c * 0.998, 4),
            "high": h,
            "low": l,
            "close": round(c, 4),
            "raw_open": round(rc * 0.998, 4),
            "raw_high": round(rc * (1.0 + spread_pct), 4),
            "raw_low": round(rc * (1.0 - spread_pct), 4),
            "raw_close": round(rc, 4),
            "volume": v,
            "turnover": round(rc * v, 2),
            "price_basis": price_basis,
            "quality_status": "VALID",
            "adjustment_status": "VERIFIED",
            "raw_record_hash": f"h_{i}_{c}",
        })
    return bars


def _build_sqlite_session_factory(db_path: Path):
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False)


# ---------------------------------------------------------------------------
# 1. Config & Scope Guards (Section 0.3 & 2.2)
# ---------------------------------------------------------------------------


def test_phase2_config_and_scope_guards():
    cfg = load_phase2_config()
    assert cfg.version == "2.0.0"
    assert len(cfg.config_hash) == 64
    assert cfg.required_sessions_for_252d >= 253
    assert cfg.preferred_sessions >= 300

    # Enabling ANY forbidden scope feature MUST raise Phase2ScopeViolationError
    assert len(REQUIRED_FALSE_SCOPE_GUARDS) >= 12
    for forbidden_key in REQUIRED_FALSE_SCOPE_GUARDS:
        bad = copy.deepcopy(cfg.raw)
        bad["scope_guards"][forbidden_key] = True
        with pytest.raises(Phase2ScopeViolationError):
            validate_phase2_config(bad)

    # Weakening 252-session history dependency below 253 MUST fail validation
    bad_hist = copy.deepcopy(cfg.raw)
    bad_hist["feature_engine"]["history"]["required_sessions_for_252d"] = 252
    with pytest.raises(Phase2ScopeViolationError, match="253"):
        validate_phase2_config(bad_hist)


# ---------------------------------------------------------------------------
# 2. Returns, ROC & Quality Gate (Section 4 & 7)
# ---------------------------------------------------------------------------


def test_returns_split_adjustment_and_mixed_basis_rejection():
    dates = _trading_dates(25)
    # Smooth +1% daily adjusted series; raw close undergoes a 2:1 split at index 20
    adj_closes = [100.0 * (1.01 ** i) for i in range(25)]
    raw_closes = [c * 2.0 if i < 20 else c for i, c in enumerate(adj_closes)]
    bars = _make_bars(dates, adj_closes, raw_closes=raw_closes)

    res = compute_returns_and_roc(bars, price_basis=PriceBasis.SPLIT_BONUS_ADJUSTED.value)
    assert res["returns"]["1d"]["status"] == FeatureStatus.AVAILABLE.value
    assert math.isclose(res["returns"]["1d"]["value"], 0.01, rel_tol=1e-4)
    assert math.isclose(res["returns"]["5d"]["value"], (1.01 ** 5) - 1.0, rel_tol=1e-4)
    assert math.isclose(res["returns"]["20d"]["value"], (1.01 ** 20) - 1.0, rel_tol=1e-4)
    # Raw 10d return spans the unadjusted 2:1 split -> transparently differs (~-45%)
    assert res["raw_returns"]["10d"] < -0.40

    # Insufficient history (4 bars => 5d return MUST be None + INSUFFICIENT_HISTORY, NEVER 0)
    short = compute_returns_and_roc(bars[:4], price_basis=PriceBasis.SPLIT_BONUS_ADJUSTED.value)
    assert short["returns"]["3d"]["value"] is not None
    assert short["returns"]["5d"]["value"] is None
    assert short["returns"]["5d"]["status"] == FeatureStatus.INSUFFICIENT_HISTORY.value

    # Quality gate refuses to silently mix adjusted historical rows with unadjusted current close
    mixed_bars = _make_bars(dates, adj_closes)
    for b in mixed_bars[:-1]:
        b["adjusted_close"] = b["close"]
    mixed_bars[-1]["adjusted_close"] = None  # latest row missing adjusted factor!
    mixed_bars[-1]["adjustment_status"] = "UNVERIFIED"
    vs = prepare_validated_price_series(mixed_bars, session_date=dates[-1])
    assert vs.is_valid_for_session is False
    assert vs.input_status == FeatureStatus.ACTION_ADJUSTMENT_UNVERIFIED.value

    # OHLCV invariant failure on current session (high < close)
    bad_ohlc = _make_bars(dates, adj_closes)
    bad_ohlc[-1]["high"] = bad_ohlc[-1]["close"] * 0.90
    vs_bad = prepare_validated_price_series(bad_ohlc, session_date=dates[-1])
    assert vs_bad.is_valid_for_session is False
    assert vs_bad.input_status == FeatureStatus.INVALID_INPUT.value

    # Provisional / non-final bar on session date
    prov_bars = _make_bars(dates, adj_closes)
    prov_bars[-1]["quality_status"] = "PROVISIONAL"
    vs_prov = prepare_validated_price_series(prov_bars, session_date=dates[-1])
    assert vs_prov.is_valid_for_session is False
    assert vs_prov.input_status == FeatureStatus.SOURCE_NOT_FINAL.value


# ---------------------------------------------------------------------------
# 3. Moving Averages, Incremental EMA Parity & Momentum (Section 10)
# ---------------------------------------------------------------------------


def test_moving_averages_incremental_parity_and_momentum():
    closes = [100.0 + i * 0.75 + (2.0 if i % 4 == 0 else -0.5) for i in range(210)]

    # Verify EMA(20) SMA seed & incremental step parity with full-history ema_series
    full_e20 = ema_series(closes, 20)
    assert full_e20[18] is None
    assert math.isclose(full_e20[19], sum(closes[:20]) / 20.0, rel_tol=1e-12)
    step_e20 = ema_incremental_step(full_e20[-2], closes[-1], 20)
    assert math.isclose(step_e20, full_e20[-1], rel_tol=1e-12)

    # Verify SMA(200) requires strictly 200 observations
    ma_199 = compute_moving_averages(closes[:199])
    assert ma_199["sma_200"] is None
    assert ma_199["statuses"]["sma_200"] == FeatureStatus.INSUFFICIENT_HISTORY.value

    ma_200 = compute_moving_averages(closes[:200])
    assert ma_200["sma_200"] is not None
    assert math.isclose(ma_200["sma_200"], sum(closes[:200]) / 200.0, rel_tol=1e-6)
    assert ma_200["ema20_rising_5d"] is True
    assert ma_200["ema20_slope_5"] > 0
    assert ma_200["close_above_ema20"] is True

    # Reclaimed 20 EMA check
    reclaim_closes = [100.0] * 25 + [95.0, 96.0, 97.0, 108.0]
    ma_rec = compute_moving_averages(reclaim_closes)
    assert ma_rec["reclaimed_ema20"] is True

    # Momentum: Wilder RSI(14) & MACD(12,26,9)
    mom = compute_momentum_indicators(closes)
    assert 50.0 < mom["rsi_14"] <= 100.0
    assert mom["macd_line"] is not None
    assert mom["macd_signal"] is not None
    assert math.isclose(mom["macd_histogram"], mom["macd_line"] - mom["macd_signal"], abs_tol=1e-4)

    short_mom = compute_momentum_indicators(closes[:10])
    assert short_mom["rsi_14"] is None
    assert short_mom["macd_line"] is None


# ---------------------------------------------------------------------------
# 4. Benchmarks, Subject-Excluding Peer Baskets & RS (Section 8)
# ---------------------------------------------------------------------------


def test_benchmarks_subject_excluding_compounded_peers_and_rs():
    members = [
        {"instrument_id": "id_bank", "symbol": "HDFCBANK", "industry": "BANKS", "memberships": ["NIFTY_50", "NIFTY_BANK", "NIFTY_FINANCIAL_SERVICES"]},
        {"instrument_id": "id_chem_subj", "symbol": "CHEM_SUBJ", "industry": "Specialty Chemicals", "memberships": ["NIFTY_MIDCAP_150"]},
        {"instrument_id": "id_chem_1", "symbol": "CHEM_1", "industry": "Specialty Chemicals", "memberships": ["NIFTY_MIDCAP_150"]},
        {"instrument_id": "id_chem_2", "symbol": "CHEM_2", "industry": "Specialty Chemicals", "memberships": ["NIFTY_SMALLCAP_250"]},
        {"instrument_id": "id_chem_3", "symbol": "CHEM_3", "industry": "Specialty Chemicals", "memberships": ["NIFTY_SMALLCAP_250"]},
        {"instrument_id": "id_lone", "symbol": "LONE_CONG", "industry": "Space Rockets", "memberships": ["NIFTY_SMALLCAP_250"]},
    ]

    # Tier 1: Deterministic multi-sector resolution via official industry mapping
    res_bank = resolve_primary_benchmark_p2(members[0], members)
    assert res_bank["benchmark_type"] == BenchmarkType.SECTOR_INDEX.value
    assert res_bank["benchmark_code"] == "NIFTY_BANK"
    assert res_bank["is_proxy"] is False

    # Tier 2: Synthetic peer basket strictly excludes subject stock
    res_chem = resolve_primary_benchmark_p2(members[1], members)
    assert res_chem["benchmark_type"] == BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value
    assert res_chem["is_proxy"] is False
    assert "id_chem_subj" not in res_chem["peer_security_ids"]
    assert res_chem["peer_count"] == 3

    # Tier 3: Fewer than 3 industry peers -> Parent-Index Proxy (explicitly is_proxy=True)
    res_lone = resolve_primary_benchmark_p2(members[5], members)
    assert res_lone["benchmark_type"] == BenchmarkType.PARENT_INDEX_PROXY.value
    assert res_lone["benchmark_code"] == "NIFTY_SMALLCAP_250"
    assert res_lone["is_proxy"] is True

    # Compounded peer basket calculation: subject stock deliberately passed in peer_bars_by_id MUST still be excluded!
    dates = _trading_dates(10)
    # 3 valid peers each return +2% per day for 5 days; subject returns +50%/day (must NOT pollute peer basket!)
    peer_bars = {
        "id_chem_subj": _make_bars(dates, [100.0 * (1.50 ** i) for i in range(10)]),
        "id_chem_1": _make_bars(dates, [100.0 * (1.02 ** i) for i in range(10)]),
        "id_chem_2": _make_bars(dates, [200.0 * (1.02 ** i) for i in range(10)]),
        "id_chem_3": _make_bars(dates, [300.0 * (1.02 ** i) for i in range(10)]),
    }
    pb = compute_compounded_peer_basket_returns(
        peer_bars_by_id=peer_bars,
        trading_dates=dates,
        min_valid_peers=3,
        horizons=(1, 3, 5),
        subject_security_id="id_chem_subj",
    )
    expected_5d = (1.02 ** 5) - 1.0
    assert pb["returns"]["5d"]["status"] == FeatureStatus.AVAILABLE.value
    assert math.isclose(pb["returns"]["5d"]["value"], expected_5d, rel_tol=1e-5)
    assert pb["valid_member_count"] == 3

    # If one peer drops out on 1 day inside the 5D window (leaving only 2 peers), 5D MUST be None + SOURCE_MISSING!
    peer_bars_gap = copy.deepcopy(peer_bars)
    peer_bars_gap["id_chem_3"] = [b for b in peer_bars_gap["id_chem_3"] if b["trade_date"] != dates[-3]]
    pb_gap = compute_compounded_peer_basket_returns(
        peer_bars_by_id=peer_bars_gap,
        trading_dates=dates,
        min_valid_peers=3,
        horizons=(1, 5),
        subject_security_id="id_chem_subj",
    )
    assert pb_gap["returns"]["1d"]["status"] == FeatureStatus.AVAILABLE.value
    assert pb_gap["returns"]["5d"]["value"] is None
    assert pb_gap["returns"]["5d"]["status"] == FeatureStatus.SOURCE_MISSING.value

    # Relative strength excess return = exact percentage-point subtraction
    stock_rets = {"1d": {"value": 0.03}, "3d": {"value": 0.06}, "5d": {"value": 0.10}, "10d": {"value": 0.14}, "20d": {"value": 0.20}}
    nifty_rets = {"1d": {"value": 0.01}, "3d": {"value": 0.02}, "5d": {"value": 0.04}, "10d": {"value": 0.05}, "20d": {"value": 0.08}}
    bench_rets = {"5d": {"value": 0.07}}
    rs = compute_relative_strength(
        stock_returns=stock_rets,
        stock_closes_tail=[100.0, 101.0, 102.0, 105.0, 108.0, 110.0],
        nifty_returns=nifty_rets,
        nifty_closes_tail=[20000.0, 20100.0, 20200.0, 20400.0, 20600.0, 20800.0],
        benchmark_returns=bench_rets,
        benchmark_level_now=107.0,
        benchmark_level_5d_ago=100.0,
        is_nifty50_self=False,
    )
    assert math.isclose(rs["nifty_excess"]["5d"]["value"], 0.06, abs_tol=1e-6)
    assert math.isclose(rs["benchmark_excess"]["5d"]["value"], 0.03, abs_tol=1e-6)
    assert rs["rs_ratio_nifty_change_5d"] is not None

    # Nifty 50 self-RS MUST be NOT_APPLICABLE
    rs_self = compute_relative_strength(
        stock_returns=nifty_rets,
        stock_closes_tail=[20000.0, 20100.0, 20200.0, 20400.0, 20600.0, 20800.0],
        nifty_returns=nifty_rets,
        nifty_closes_tail=[20000.0, 20100.0, 20200.0, 20400.0, 20600.0, 20800.0],
        benchmark_returns=None,
        benchmark_level_now=None,
        benchmark_level_5d_ago=None,
        is_nifty50_self=True,
    )
    assert rs_self["nifty_excess"]["5d"]["value"] is None
    assert rs_self["nifty_excess"]["5d"]["status"] == FeatureStatus.NOT_APPLICABLE.value


# ---------------------------------------------------------------------------
# 5. Breadth & 6-State Market Regime Precedence (Section 9)
# ---------------------------------------------------------------------------


def test_breadth_deduplication_zero_declines_and_all_six_regimes():
    # Stock A belongs to BOTH NIFTY_50 and NIFTY_IT -> counted ONCE in SELECTED_UNIVERSE!
    members = [
        {"security_key": "K1", "symbol": "S1", "memberships": ["NIFTY_50", "NIFTY_IT"]},
        {"security_key": "K2", "symbol": "S2", "memberships": ["NIFTY_50"]},
        {"security_key": "K3", "symbol": "S3", "memberships": ["NIFTY_IT"]},
    ]
    feats = {
        "K1": {"input_valid": True, "adjusted_close": 110.0, "returns": {"1d": {"value": 0.02}, "3d": {"value": 0.03}, "5d": {"value": 0.05}}, "moving_averages": {"close_above_ema20": True, "ema20_rising_5d": True, "close_above_ema50": True}, "breakout": {"references": {}}},
        "K2": {"input_valid": True, "adjusted_close": 210.0, "returns": {"1d": {"value": 0.01}, "3d": {"value": 0.02}, "5d": {"value": 0.03}}, "moving_averages": {"close_above_ema20": True, "ema20_rising_5d": True, "close_above_ema50": True}, "breakout": {"references": {}}},
        "K3": {"input_valid": True, "adjusted_close": 310.0, "returns": {"1d": {"value": 0.015}, "3d": {"value": 0.02}, "5d": {"value": 0.04}}, "moving_averages": {"close_above_ema20": True, "ema20_rising_5d": True, "close_above_ema50": True}, "breakout": {"references": {}}},
    }
    b_all = compute_all_breadth_snapshots(universe_members=members, stock_features_by_key=feats)
    su = b_all["selected_universe"]
    assert su["expected_constituent_count"] == 3
    assert su["valid_constituent_count"] == 3
    assert su["advances"] == 3
    assert su["declines"] == 0
    # Zero declines MUST NOT produce infinity!
    assert su["advance_decline_ratio"] is None
    assert su["ad_ratio_status"] == AdRatioStatus.NO_DECLINES_CAPPED.value
    # Per-index breadth counts S1 in BOTH NIFTY_50 (2) and NIFTY_IT (2)
    assert b_all["by_index"]["NIFTY_50"]["expected_constituent_count"] == 2
    assert b_all["by_index"]["NIFTY_IT"]["expected_constituent_count"] == 2

    # Low coverage (<90%) test
    feats_low = dict(feats)
    feats_low["K3"] = {"input_valid": False}
    b_low = compute_all_breadth_snapshots(universe_members=members, stock_features_by_key=feats_low)
    assert b_low["selected_universe"]["breadth_status"] == BreadthStatus.LOW_COVERAGE.value
    assert b_low["selected_universe"]["excluded_or_missing_count"] == 1

    # Verify ALL 6 Market Regimes in strict precedence order (Section 9.3)
    cfg = load_phase2_config()

    def _mk_idx(c20, e20_up, c50, r5, reclaimed=False, valid=True):
        return {
            "input_valid": valid,
            "returns": {"5d": {"value": r5}},
            "moving_averages": {
                "close_above_ema20": c20,
                "ema20_rising_5d": e20_up,
                "close_above_ema50": c50,
                "reclaimed_ema20": reclaimed,
            },
        }

    def _all_idx(c20, e20_up, c50, r5, overrides=None):
        out = {code: _mk_idx(c20, e20_up, c50, r5) for code in ALLOWED_INDICES}
        if overrides:
            out.update(overrides)
        return out

    # 1. DATA_INCOMPLETE (breadth coverage below 90%)
    r_inc = classify_market_regime(
        index_features_by_code=_all_idx(True, True, True, 0.03),
        universe_breadth={"coverage_pct": 85.0, "breadth_status": BreadthStatus.LOW_COVERAGE.value, "pct_above_ema20": 0.70, "advance_decline_ratio": 2.0, "breadth_change_3d_pp": 5.0},
        index_breadth_by_code={},
        regime_config=cfg.market_regime,
        breadth_config=cfg.market_breadth,
        feature_set_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    assert r_inc["regime"] == MarketRegime.DATA_INCOMPLETE.value

    # 2. RISK_OFF (Nifty < 20 & < 50 EMA, falling 20 EMA, breadth < 35%)
    r_ro = classify_market_regime(
        index_features_by_code=_all_idx(False, False, False, -0.04),
        universe_breadth={"coverage_pct": 98.0, "breadth_status": BreadthStatus.AVAILABLE.value, "pct_above_ema20": 0.25, "advance_decline_ratio": 0.4, "breadth_change_3d_pp": -10.0},
        index_breadth_by_code={},
        regime_config=cfg.market_regime,
        breadth_config=cfg.market_breadth,
        feature_set_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    assert r_ro["regime"] == MarketRegime.RISK_OFF.value

    # 3. STRONG_UPTREND (Nifty > rising 20 EMA & > 50 EMA, breadth >= 60%, A/D >= 1.2)
    r_su = classify_market_regime(
        index_features_by_code=_all_idx(True, True, True, 0.03),
        universe_breadth={"coverage_pct": 98.0, "breadth_status": BreadthStatus.AVAILABLE.value, "pct_above_ema20": 0.65, "advance_decline_ratio": 1.6, "breadth_change_3d_pp": 4.0},
        index_breadth_by_code={},
        regime_config=cfg.market_regime,
        breadth_config=cfg.market_breadth,
        feature_set_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    assert r_su["regime"] == MarketRegime.STRONG_UPTREND.value
    # Ensure India VIX / ATR / Phase 3 score are strictly unused (false or absent)
    assert r_su["boolean_tests"].get("india_vix_used", False) is False
    assert r_su["boolean_tests"].get("atr_used", False) is False
    assert "vix" not in json.dumps(r_su["input_values"]).lower()
    assert "atr" not in json.dumps(r_su["input_values"]).lower()
    assert "market_score" not in json.dumps(r_su).lower()

    # 4. BROAD_RECOVERY (Nifty > 20 EMA or reclaimed 20 EMA, breadth 45-65% improving, >=6 indices confirmed)
    r_br = classify_market_regime(
        index_features_by_code=_all_idx(True, True, False, 0.02, overrides={"NIFTY_50": _mk_idx(True, False, False, 0.015, reclaimed=True)}),
        universe_breadth={"coverage_pct": 98.0, "breadth_status": BreadthStatus.AVAILABLE.value, "pct_above_ema20": 0.52, "advance_decline_ratio": 1.3, "breadth_change_3d_pp": 6.5},
        index_breadth_by_code={},
        regime_config=cfg.market_regime,
        breadth_config=cfg.market_breadth,
        feature_set_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    assert r_br["regime"] == MarketRegime.BROAD_RECOVERY.value

    # 5. WEAK_MARKET (Nifty < 20 & < 50 EMA, falling 20 EMA, breadth 40% < 45% — not severe enough for RISK_OFF)
    r_wk = classify_market_regime(
        index_features_by_code=_all_idx(False, False, False, -0.01),
        universe_breadth={"coverage_pct": 98.0, "breadth_status": BreadthStatus.AVAILABLE.value, "pct_above_ema20": 0.40, "advance_decline_ratio": 0.85, "breadth_change_3d_pp": -2.0},
        index_breadth_by_code={},
        regime_config=cfg.market_regime,
        breadth_config=cfg.market_breadth,
        feature_set_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    assert r_wk["regime"] == MarketRegime.WEAK_MARKET.value

    # 6. SIDEWAYS_MIXED (Nifty > 20 EMA, mixed breadth ~50%, flat/negative 3d change, not strong uptrend)
    r_sw = classify_market_regime(
        index_features_by_code=_all_idx(True, False, True, 0.002),
        universe_breadth={"coverage_pct": 98.0, "breadth_status": BreadthStatus.AVAILABLE.value, "pct_above_ema20": 0.50, "advance_decline_ratio": 1.0, "breadth_change_3d_pp": -1.0},
        index_breadth_by_code={},
        regime_config=cfg.market_regime,
        breadth_config=cfg.market_breadth,
        feature_set_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    assert r_sw["regime"] == MarketRegime.SIDEWAYS_MIXED.value


# ---------------------------------------------------------------------------
# 6. Breakouts, 253-Session 52W Gate & Failed Breakouts (Section 0.3 & 11)
# ---------------------------------------------------------------------------


def test_breakouts_253_session_gate_buffer_and_failed_breakout():
    # 250 observations -> prior_252d MUST be None with INSUFFICIENT_HISTORY_252!
    d250 = _trading_dates(250)
    b250 = _make_bars(d250, [100.0] * 250, spread_pct=0.005)
    bk_250 = compute_breakout_features(b250, volume_ratio_20d_mean=1.2)
    assert bk_250["references"]["prior_252d"] is None
    assert bk_250["statuses"]["prior_252d_high"] == FeatureStatus.INSUFFICIENT_HISTORY_252.value
    assert bk_250["references"]["prior_20d"] is not None

    # 253 observations -> prior_252d high MUST be computed strictly over prior 252 bars (excluding t)!
    d253 = _trading_dates(253)
    closes_253 = [100.0] * 252 + [120.0]
    b253 = _make_bars(d253, closes_253, spread_pct=0.0)
    b253[10]["high"] = 115.0  # prior 252d peak
    b253[-1]["high"] = 125.0  # current session high MUST NOT pollute prior_252d_high
    bk_253 = compute_breakout_features(b253, volume_ratio_20d_mean=2.0)
    assert bk_253["references"]["prior_252d"]["high"] == 115.0
    assert bk_253["statuses"]["prior_252d_high"] == FeatureStatus.AVAILABLE.value
    assert bk_253["breakout_state"] == BreakoutState.CONFIRMED_DAILY_BREAKOUT.value

    # Exact buffer test: ref = 100.0, confirmation_buffer_pct = 0.10% -> buf = max(0.05, 0.10) = 0.10
    d30 = _trading_dates(30)
    b_buf = _make_bars(d30, [100.0] * 30, spread_pct=0.0)
    # Intraday touch above 100.10, close at 100.05 (<= 100.10) -> INTRADAY_PENETRATION_ONLY
    b_buf[-1]["high"] = 101.0
    b_buf[-1]["close"] = 100.05
    bk_touch = compute_breakout_features(b_buf, volume_ratio_20d_mean=2.0, tick_size=0.05, confirmation_buffer_pct=0.10)
    assert bk_touch["breakout_state"] == BreakoutState.INTRADAY_PENETRATION_ONLY.value

    # Close at 100.15 (> 100.10) with low volume (1.2x < 1.5x) -> CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME
    b_buf[-1]["close"] = 100.15
    bk_unconf = compute_breakout_features(b_buf, volume_ratio_20d_mean=1.2, tick_size=0.05, confirmation_buffer_pct=0.10)
    assert bk_unconf["breakout_state"] == BreakoutState.CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME.value

    # Failed breakout: ONLY after a prior confirmed breakout closes below ref - buffer!
    d35 = _trading_dates(35)
    b_fail = _make_bars(d35, [100.0] * 35, volumes=[1_000_000] * 35, spread_pct=0.0)
    # Day 32: confirmed 20D breakout (close 103 > 100 + 0.10, vol 2.5x)
    b_fail[32]["close"] = 103.0
    b_fail[32]["high"] = 103.5
    b_fail[32]["volume"] = 2_500_000
    # Day 34 (t): closes at 98.0 (< 100 - 0.10 = 99.90)
    b_fail[34]["close"] = 98.0
    b_fail[34]["low"] = 97.5
    bk_fail = compute_breakout_features(b_fail, volume_ratio_20d_mean=1.1, tick_size=0.05, confirmation_buffer_pct=0.10)
    assert bk_fail["failed_breakout"]["failed"] is True
    assert bk_fail["breakout_state"] == BreakoutState.FAILED_BREAKOUT.value

    # Stock that never broke out dropping to 98.0 MUST NOT be marked FAILED_BREAKOUT
    b_nofail = _make_bars(d35, [100.0] * 34 + [98.0], volumes=[1_000_000] * 35, spread_pct=0.0)
    bk_nofail = compute_breakout_features(b_nofail, volume_ratio_20d_mean=1.1)
    assert bk_nofail["failed_breakout"]["failed"] is False
    assert bk_nofail["breakout_state"] != BreakoutState.FAILED_BREAKOUT.value


# ---------------------------------------------------------------------------
# 7. Price Structure & Strictly No-Lookahead 3L/3R Swing Pivots (Section 12)
# ---------------------------------------------------------------------------


def test_price_structure_and_no_lookahead_swing_pivots():
    dates = _trading_dates(15)
    # Construct a clear swing high at index 6 (high=120), flanked by lower highs on left (3,4,5) and right (7,8,9)
    highs = [100, 102, 104, 105, 108, 112, 120, 115, 110, 107, 106, 108, 109, 111, 113]
    bars = []
    for d, h in zip(dates, highs):
        bars.append({"trade_date": d, "open": h - 2, "high": float(h), "low": float(h - 4), "close": float(h - 1), "raw_high": float(h), "raw_low": float(h - 4)})

    # At index 8 (only 2 right bars after pivot 6): pivot at index 6 MUST NOT be visible!
    piv_before = find_confirmed_swing_pivots(bars[:9], left_sessions=3, right_sessions=3)
    assert not any(p["pivot_date"] == dates[6].isoformat() for p in piv_before["swing_highs"])

    # At index 9 (exactly 3 right bars completed): pivot at index 6 becomes visible with confirmed_at_session == dates[9]!
    piv_at = find_confirmed_swing_pivots(bars[:10], left_sessions=3, right_sessions=3)
    matched = [p for p in piv_at["swing_highs"] if p["pivot_date"] == dates[6].isoformat()]
    assert len(matched) == 1
    assert matched[0]["confirmed_at_session"] == dates[9].isoformat()
    assert matched[0]["price"] == 120.0

    # Non-overlapping 5-session HH/HL structure
    up_bars = _make_bars(_trading_dates(12), [100 + i * 2.0 for i in range(12)], spread_pct=0.01)
    ps = compute_price_structure(up_bars)
    assert ps["state"] == PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value
    assert ps["higher_high"] is True
    assert ps["higher_low"] is True


# ---------------------------------------------------------------------------
# 8. Volume, Zero-Range Close Location, OBV & Official Delivery (Sections 13 & 14)
# ---------------------------------------------------------------------------


def test_volume_zero_range_close_location_obv_and_delivery():
    dates = _trading_dates(25)
    vols = [100_000] * 24 + [250_000]  # today = 2.5x prior 20D mean
    bars = _make_bars(dates, [100.0 + i for i in range(25)], volumes=vols, spread_pct=0.01)
    # Set today high == low (locked circuit / flat bar) -> close_location MUST be None + NOT_APPLICABLE
    bars[-1]["open"] = bars[-1]["high"] = bars[-1]["low"] = bars[-1]["close"] = 124.0
    vf = compute_volume_features(bars)
    assert vf["prior_20d_vol_mean"] == 100_000.0  # strictly excludes today's 250k!
    assert math.isclose(vf["volume_ratio_20d_mean"], 2.5, rel_tol=1e-6)
    assert vf["volume_band"] == "VERY_HIGH"
    assert vf["close_location"] is None
    assert vf["statuses"]["close_location"] == FeatureStatus.NOT_APPLICABLE.value

    # OBV convention check
    obv = compute_obv_series([100.0, 102.0, 101.0, 101.0, 105.0], [500, 1000, 400, 999, 600])
    assert obv == [0, 1000, 600, 600, 1200]

    # Delivery cross-check discrepancy warning + missing delivery != 0
    deliv_recs = [
        {"trade_date": d, "total_traded_quantity": 100_000, "deliverable_quantity": 40_000, "delivery_pct": 40.0, "quality_status": "VALID"}
        for d in dates[:-1]
    ]
    # Today: calculated = 60.0%, published = 55.0% (5pp discrepancy > 0.50pp tolerance!)
    deliv_recs.append({"trade_date": dates[-1], "total_traded_quantity": 100_000, "deliverable_quantity": 60_000, "delivery_pct": 55.0, "quality_status": "VALID"})
    df = compute_delivery_features(deliv_recs, session_date=dates[-1])
    assert math.isclose(df["delivery_pct_calculated"], 60.0, abs_tol=1e-4)
    assert math.isclose(df["delivery_pct_published"], 55.0, abs_tol=1e-4)
    assert any("discrepancy" in w.lower() for w in df["warnings"])
    assert math.isclose(df["delivery_ratio_20d"], 1.5, abs_tol=1e-3)  # canonical calculated 60 / 40 = 1.5
    assert df["delivery_state"] == DeliveryState.ABOVE_OWN_20D_MEDIAN.value

    # Missing official delivery -> None + MISSING_OFFICIAL_DELIVERY (NEVER 0%!)
    df_miss = compute_delivery_features(deliv_recs[:-1], session_date=dates[-1])
    assert df_miss["delivery_pct"] is None
    assert df_miss["delivery_state"] == DeliveryState.MISSING_OFFICIAL_DELIVERY.value


# ---------------------------------------------------------------------------
# 9. Observational Intraday VWAP, 09:15-09:30 ORB & Same-Time RVOL (Section 15)
# ---------------------------------------------------------------------------


def test_intraday_vwap_orb_same_time_rvol_and_scope():
    td = date(2026, 11, 20)
    # Non-candidate stock outside POTENTIAL_BREAKOUT_ONLY -> NOT_EVALUATED_NOT_INTRADAY_CANDIDATE
    nc = compute_intraday_observations(
        session_date=td,
        as_of_timestamp_ist=datetime(2026, 11, 20, 10, 0, tzinfo=IST),
        breakout_state=BreakoutState.NO_BREAKOUT.value,
        current_session_bars=[],
        scope="POTENTIAL_BREAKOUT_ONLY",
    )
    assert nc["data_status"] == IntradayStatus.NOT_EVALUATED_NOT_INTRADAY_CANDIDATE.value
    assert nc["vwap_value"] is None
    assert "entry_signal" not in nc and "order_ready" not in nc

    # Bar-proxy VWAP + ORB (09:15-09:30 strictly excludes >=09:30!) + same-time RVOL
    cur_bars = [
        {"bar_start": datetime(2026, 11, 20, 9, 15, tzinfo=IST), "open": 100, "high": 104, "low": 99, "close": 103, "volume": 20_000},
        {"bar_start": datetime(2026, 11, 20, 9, 30, tzinfo=IST), "open": 103, "high": 108, "low": 102, "close": 107, "volume": 30_000},
    ]
    prior_map = {
        date(2026, 11, 18): [
            {"bar_start": datetime(2026, 11, 18, 9, 15, tzinfo=IST), "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10_000},
            {"bar_start": datetime(2026, 11, 18, 9, 30, tzinfo=IST), "open": 100, "high": 102, "low": 99, "close": 101, "volume": 15_000},
        ],
        date(2026, 11, 19): [
            {"bar_start": datetime(2026, 11, 19, 9, 15, tzinfo=IST), "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10_000},
            {"bar_start": datetime(2026, 11, 19, 9, 30, tzinfo=IST), "open": 100, "high": 102, "low": 99, "close": 101, "volume": 15_000},
        ],
    }
    obs = compute_intraday_observations(
        session_date=td,
        as_of_timestamp_ist=datetime(2026, 11, 20, 9, 45, tzinfo=IST),
        breakout_state=BreakoutState.APPROACHING_LEVEL.value,
        current_session_bars=cur_bars,
        prior_session_bars_by_date=prior_map,
    )
    assert obs["vwap_method"] == VwapMethod.BAR_PROXY_TYPICAL_PRICE.value
    assert obs["orb_high"] == 104.0  # strictly 09:15 bar ONLY, NOT 09:30's 108!
    assert obs["orb_low"] == 99.0
    assert obs["close_above_orb_high"] is True
    assert obs["tod_bucket"] == "09:30"
    assert math.isclose(obs["intraday_rvol_bucket"], 2.0, rel_tol=1e-4)  # 30,000 / 15,000

    # Before 09:30 -> ORB must be PENDING
    obs_early = compute_intraday_observations(
        session_date=td,
        as_of_timestamp_ist=datetime(2026, 11, 20, 9, 25, tzinfo=IST),
        breakout_state=BreakoutState.APPROACHING_LEVEL.value,
        current_session_bars=[cur_bars[0]],
    )
    assert obs_early["orb_status"] == "PENDING"
    assert obs_early["orb_high"] is None

    # Exact trade-level ticks -> TRADE_LEVEL_EXACT
    obs_exact = compute_intraday_observations(
        session_date=td,
        as_of_timestamp_ist=datetime(2026, 11, 20, 9, 45, tzinfo=IST),
        breakout_state=BreakoutState.CONFIRMED_DAILY_BREAKOUT.value,
        current_session_bars=cur_bars,
        trade_level_ticks=[{"price": 100.0, "quantity": 100}, {"price": 106.0, "quantity": 300}],
    )
    assert obs_exact["vwap_method"] == VwapMethod.TRADE_LEVEL_EXACT.value
    assert math.isclose(obs_exact["vwap_value"], 104.5, rel_tol=1e-5)

    # S/R provenanced reference levels: verify zero fabricated strength labels
    d260 = _trading_dates(260)
    b260 = _make_bars(d260, [100.0 + i * 0.2 for i in range(260)], spread_pct=0.01)
    bk = compute_breakout_features(b260, volume_ratio_20d_mean=1.8)
    ps = compute_price_structure(b260)
    sr = compute_reference_levels(
        session_date=d260[-1],
        current_close=b260[-1]["close"],
        current_raw_close=b260[-1]["raw_close"],
        price_basis=PriceBasis.SPLIT_BONUS_ADJUSTED.value,
        breakout_features=bk,
        price_structure=ps,
        source_ids=["SYNTHETIC_FIXTURE"],
    )
    assert len(sr["levels"]) >= 4
    for lv in sr["levels"]:
        assert lv["known_from_session"] is not None
        assert "strength_score" not in lv and "strong_support" not in json.dumps(lv).lower()


# ---------------------------------------------------------------------------
# 10. End-to-End Orchestrator, Replay, Worker Recovery & FastAPI Routes
# ---------------------------------------------------------------------------


def _seed_phase1_universe(
    session_factory,
    *,
    dates: list[date],
    num_extra_stocks: int = 0,
) -> dict[str, str]:
    """Seed realistic Phase 1 normalized tables across all 10 configured indices."""
    symbol_to_id: dict[str, str] = {}
    with session_factory() as s:
        idx_defs = ensure_index_definitions(s)
        # Create snapshots for all 10 configured indices
        snaps: dict[str, NseSwingIndexSnapshot] = {}
        for idx_code in ALLOWED_INDICES:
            idx_def = idx_defs[idx_code]
            snap = NseSwingIndexSnapshot(
                index_id=idx_def.id,
                as_of_date=dates[0],
                source_name="SYNTHETIC_FIXTURE",
                source_uri=f"synthetic://phase2-test/{idx_code}",
                source_checksum=f"hash_{idx_code}",
                parser_version="test-v1",
                status="IMPORTED",
                is_active=True,
            )
            s.add(snap)
            s.flush()
            snaps[idx_code] = snap

            # Index daily bars
            idx_rows = []
            base = 22000.0 if idx_code == "NIFTY_50" else 15000.0
            drift = 0.0008 if idx_code != "NIFTY_METAL" else 0.0002
            for i, d in enumerate(dates):
                c = round(base * ((1.0 + drift) ** i), 2)
                idx_rows.append(
                    NseSwingDailyIndexBar(
                        index_id=idx_def.id,
                        trade_date=d,
                        interval="1d",
                        open=Decimal(str(round(c * 0.998, 2))),
                        high=Decimal(str(round(c * 1.005, 2))),
                        low=Decimal(str(round(c * 0.995, 2))),
                        close=Decimal(str(c)),
                        source_id="SYNTHETIC_FIXTURE",
                        quality_status="VALID",
                        raw_record_hash=f"ix_{idx_code}_{i}",
                    )
                )
            s.bulk_save_objects(idx_rows)

        # Named core stocks covering multi-index overlap, sector index, 4 synthetic peers, parent proxy, and 250-bar stock
        stock_specs = [
            ("TCS", "Information Technology", ["NIFTY_50", "NIFTY_IT"], len(dates), 0.0014, True),
            ("HDFCBANK", "BANKS", ["NIFTY_50", "NIFTY_BANK", "NIFTY_FINANCIAL_SERVICES"], len(dates), 0.0011, True),
            ("CHEM_A", "Specialty Chemicals", ["NIFTY_MIDCAP_150"], len(dates), 0.0016, True),
            ("CHEM_B", "Specialty Chemicals", ["NIFTY_MIDCAP_150"], len(dates), 0.0012, True),
            ("CHEM_C", "Specialty Chemicals", ["NIFTY_SMALLCAP_250"], len(dates), 0.0010, True),
            ("CHEM_D", "Specialty Chemicals", ["NIFTY_SMALLCAP_250"], len(dates), 0.0009, True),
            ("PROXY_1", "Unique Aerospace", ["NIFTY_NEXT_50"], len(dates), 0.0012, True),
            ("SHORT_250", "Automobiles", ["NIFTY_AUTO"], min(250, len(dates)), 0.0010, False),  # 250 bars + no delivery!
            ("PHARMA_1", "Healthcare", ["NIFTY_PHARMA"], len(dates), 0.0013, True),
            ("METAL_1", "Metals & Mining", ["NIFTY_METAL"], len(dates), 0.0005, True),
        ]

        # Optional scale-test extra stocks
        for k in range(num_extra_stocks):
            ix_c = ALLOWED_INDICES[k % len(ALLOWED_INDICES)]
            ind = ["Information Technology", "Specialty Chemicals", "BANKS", "Healthcare", "Capital Goods"][k % 5]
            stock_specs.append((f"STK_{k:04d}", ind, [ix_c], len(dates), 0.0006 + (k % 7) * 0.00015, True))

        bar_batch = []
        deliv_batch = []
        const_batch = []
        for idx_num, (sym, ind, memberships, bar_len, drift, has_deliv) in enumerate(stock_specs):
            inst = NseSwingInstrument(
                trading_symbol=sym,
                source_symbol=sym,
                company_name=f"{sym} Ltd",
                isin=f"INE{idx_num:07d}01",
                series="EQ",
                industry=ind,
                tick_size=Decimal("0.05"),
                instrument_status="ACTIVE",
            )
            s.add(inst)
            s.flush()
            symbol_to_id[sym] = inst.id

            for ix_c in memberships:
                const_batch.append(
                    NseSwingIndexConstituent(
                        snapshot_id=snaps[ix_c].id,
                        index_id=idx_defs[ix_c].id,
                        instrument_id=inst.id,
                        source_symbol=sym,
                        source_company_name=f"{sym} Ltd",
                        source_isin=inst.isin,
                        source_series="EQ",
                        industry=ind,
                        membership_resolution_status="RESOLVED",
                    )
                )
                snaps[ix_c].row_count_received += 1
                snaps[ix_c].row_count_accepted += 1

            sub_dates = dates[-bar_len:]
            for i, d in enumerate(sub_dates):
                c = round(200.0 * ((1.0 + drift) ** i), 2)
                vol = 200_000 if i < len(sub_dates) - 1 else 450_000
                bar_batch.append(
                    NseSwingDailyStockBar(
                        instrument_id=inst.id,
                        trade_date=d,
                        interval="1d",
                        open=Decimal(str(round(c * 0.996, 2))),
                        high=Decimal(str(round(c * 1.008, 2))),
                        low=Decimal(str(round(c * 0.992, 2))),
                        close=Decimal(str(c)),
                        adjusted_open=Decimal(str(round(c * 0.996, 2))),
                        adjusted_high=Decimal(str(round(c * 1.008, 2))),
                        adjusted_low=Decimal(str(round(c * 0.992, 2))),
                        adjusted_close=Decimal(str(c)),
                        volume=vol,
                        turnover=Decimal(str(round(c * vol, 2))),
                        adjustment_status="VERIFIED",
                        source_id="SYNTHETIC_FIXTURE",
                        quality_status="VALID",
                        raw_record_hash=f"st_{sym}_{i}",
                    )
                )
            if has_deliv:
                for i, d in enumerate(sub_dates[-25:]):
                    deliv_batch.append(
                        NseSwingDailyDelivery(
                            instrument_id=inst.id,
                            trade_date=d,
                            total_traded_quantity=200_000,
                            deliverable_quantity=100_000 if i < 24 else 130_000,
                            published_delivery_pct=50.0 if i < 24 else 65.0,
                            calculated_delivery_pct=50.0 if i < 24 else 65.0,
                            delivery_pct=50.0 if i < 24 else 65.0,
                            source_id="SYNTHETIC_FIXTURE",
                            quality_status="VALID",
                            raw_record_hash=f"dl_{sym}_{i}",
                        )
                    )

        s.bulk_save_objects(const_batch)
        s.bulk_save_objects(bar_batch)
        s.bulk_save_objects(deliv_batch)
        s.commit()

    return symbol_to_id


def test_phase2_end_to_end_persistence_replay_recovery_and_api(tmp_path, monkeypatch):
    db_file = tmp_path / "phase2_e2e.db"
    _, sf = _build_sqlite_session_factory(db_file)
    dates = _trading_dates(260)
    sym_ids = _seed_phase1_universe(sf, dates=dates)
    target_session = dates[-1]

    svc = MarketFeatureEngineService(session_factory=sf)

    # 1. Weekend/holiday must NOT fabricate snapshots
    weekend = date(2026, 11, 21)  # Saturday
    wk_res = svc.run_for_session(weekend, data_mode="SYNTHETIC_FIXTURE")
    assert wk_res["status"] == "NO_TRADING_SESSION"

    # 2. Full EOD feature run
    rep = svc.run_for_session(target_session, data_mode="SYNTHETIC_FIXTURE")
    assert rep["status"] == "COMPLETED"
    assert rep["expected_securities"] == 10
    assert rep["processed_securities"] == 10
    assert rep["processed_indices"] == 10
    assert rep["data_revision"] == 1
    assert rep["coverage"]["market_regime"] in {r.value for r in MarketRegime}

    with sf() as s:
        # Registry synced
        assert len(s.scalars(select(FeatureDefinitionRegistry)).all()) >= 20
        # 250-bar stock has prior_252d_high=None + INSUFFICIENT_HISTORY_252, while 260-bar TCS has valid prior_252d_high
        short_snap = s.scalar(select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.symbol == "SHORT_250"))
        assert short_snap.prior_252d_high is None
        assert json.loads(short_snap.feature_status_map_json)["prior_252d_high"] == FeatureStatus.INSUFFICIENT_HISTORY_252.value
        assert short_snap.delivery_state == DeliveryState.MISSING_OFFICIAL_DELIVERY.value

        tcs_snap = s.scalar(select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.symbol == "TCS"))
        assert tcs_snap.prior_252d_high is not None
        assert tcs_snap.benchmark_type == BenchmarkType.SECTOR_INDEX.value
        assert tcs_snap.benchmark_code == "NIFTY_IT"

        chem_snap = s.scalar(select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.symbol == "CHEM_A"))
        assert chem_snap.benchmark_type == BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value
        assert chem_snap.benchmark_peer_count == 3

        proxy_snap = s.scalar(select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.symbol == "PROXY_1"))
        assert proxy_snap.benchmark_type == BenchmarkType.PARENT_INDEX_PROXY.value
        assert proxy_snap.benchmark_is_proxy is True

        # Nifty 50 self-RS == NOT_APPLICABLE
        n50 = s.scalar(select(IndexDailyFeatureSnapshot).where(IndexDailyFeatureSnapshot.index_code == "NIFTY_50"))
        assert n50.rs_vs_nifty_5d is None
        assert n50.rs_vs_nifty_status == FeatureStatus.NOT_APPLICABLE.value

        # Breadth persisted: 1 SELECTED_UNIVERSE + 10 INDEX_MEMBERSHIP = 11 rows
        b_rows = s.scalars(select(MarketBreadthSnapshot)).all()
        assert len(b_rows) == 11
        # Peer baskets & S/R levels persisted
        assert len(s.scalars(select(PeerBasketSnapshot)).all()) >= 4
        assert len(s.scalars(select(SupportResistanceReferenceLevel)).all()) >= 20

    # 3. Idempotent re-run reuses completed run without duplicating rows
    rep2 = svc.run_for_session(target_session, data_mode="SYNTHETIC_FIXTURE")
    assert rep2["idempotent_reused"] is True
    assert rep2["calculation_run_id"] == rep["calculation_run_id"]

    # 4. Source correction replay increments data_revision -> 2 while preserving revision 1!
    with sf() as s:
        bar = s.scalar(
            select(NseSwingDailyStockBar).where(
                NseSwingDailyStockBar.instrument_id == sym_ids["TCS"],
                NseSwingDailyStockBar.trade_date == target_session,
            )
        )
        bar.close = Decimal(str(float(bar.close) + 1.50))
        bar.adjusted_close = bar.close
        bar.high = Decimal(str(max(float(bar.high), float(bar.close))))
        bar.raw_record_hash = "corrected_hash_v2"
        s.commit()

    replay_res = svc.replay_from_correction(target_session, target_session, replay_reason="CLOSE_CORRECTION", data_mode="SYNTHETIC_FIXTURE")
    assert len(replay_res) == 1
    assert replay_res[0]["data_revision"] == 2
    assert replay_res[0]["status"] == "COMPLETED"
    with sf() as s:
        tcs_revs = s.scalars(
            select(StockDailyFeatureSnapshot)
            .where(StockDailyFeatureSnapshot.symbol == "TCS", StockDailyFeatureSnapshot.session_date == target_session)
            .order_by(StockDailyFeatureSnapshot.data_revision)
        ).all()
        assert [r.data_revision for r in tcs_revs] == [1, 2]
        assert tcs_revs[0].is_active is False
        assert tcs_revs[1].is_active is True

    # 5. Worker crash mid-batch -> PARTIAL (never COMPLETED) -> resume completes with zero duplicates!
    with pytest.raises(RuntimeError, match="Simulated worker interruption"):
        svc.run_for_session(dates[-2], data_mode="SYNTHETIC_FIXTURE", fail_after_batch=0)

    with sf() as s:
        crashed = s.scalar(
            select(FeatureCalculationRun).where(FeatureCalculationRun.session_date == dates[-2])
        )
        assert crashed is not None
        assert crashed.status == "PARTIAL"
        crashed_id = crashed.id

    resumed = svc.run_for_session(dates[-2], data_mode="SYNTHETIC_FIXTURE", resume_run_id=crashed_id)
    assert resumed["status"] == "COMPLETED"
    assert resumed["processed_securities"] == 10

    # 6. Isolated stock exception -> run becomes PARTIAL (not COMPLETED), remaining 9 stocks succeed!
    iso = svc.run_for_session(dates[-3], data_mode="SYNTHETIC_FIXTURE", inject_error_symbol="TCS")
    assert iso["status"] == "PARTIAL"
    assert iso["failed_securities"] == 1
    assert iso["processed_securities"] == 10

    # 7. FastAPI Read-Only Endpoints (Section 19)
    monkeypatch.setattr(mf_api, "SessionLocal", sf)
    client = TestClient(fastapi_app)
    for url in (
        "/api/market-features/latest",
        f"/api/market-features/{target_session.isoformat()}",
        "/api/market-breadth/latest",
        "/api/market-regime/latest",
        "/api/index-features/NIFTY_50/latest",
        "/api/stocks/TCS/features/latest",
        "/api/stocks/TCS/levels/latest",
        "/api/feature-runs/latest",
        f"/api/feature-runs/{replay_res[0]['calculation_run_id']}/coverage",
        "/api/feature-registry",
    ):
        r = client.get(url)
        assert r.status_code == 200, f"GET {url} failed: {r.status_code} {r.text}"
        body = r.json()
        assert body is not None


# ---------------------------------------------------------------------------
# 11. Scale & Non-N+1 SQL Benchmark: 600 Stocks x 300 Sessions (Section 22.11)
# ---------------------------------------------------------------------------


def test_phase2_600_stocks_300_sessions_scale_and_no_n_plus_1(tmp_path):
    """Benchmark full Phase 2 universe run over 600 stocks x 300 sessions (180,000+ daily bars)
    and prove read SQL query count is strictly O(1) batched (zero N+1 queries!).
    """
    db_file = tmp_path / "phase2_scale_600x300.db"
    engine, sf = _build_sqlite_session_factory(db_file)
    dates = _trading_dates(300)
    _seed_phase1_universe(sf, dates=dates, num_extra_stocks=590)  # 10 named + 590 extra = 600 unique stocks!

    select_queries: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            select_queries.append(statement)

    svc = MarketFeatureEngineService(session_factory=sf)
    # Measure clean wall-clock time without tracemalloc slowdown
    t0 = time.perf_counter()
    rep = svc.run_for_session(dates[-1], data_mode="SYNTHETIC_FIXTURE", include_intraday=False)
    elapsed = round(time.perf_counter() - t0, 3)

    # Also measure peak Python heap memory on a replay run
    tracemalloc.start()
    rep_mem = svc.run_for_session(dates[-2], data_mode="SYNTHETIC_FIXTURE", include_intraday=False)
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_mb = round(peak_bytes / (1024 * 1024), 2)

    assert rep["status"] == "COMPLETED"
    assert rep_mem["status"] == "COMPLETED"
    assert rep["expected_securities"] == 600
    assert rep["processed_securities"] == 600
    assert rep["processed_indices"] == 10
    # Batched O(1) reads across BOTH runs (<120 SELECTs total => <60 per 600-stock run!)
    per_run_selects = len(select_queries) // 2
    assert per_run_selects < 60, f"Potential N+1 detected: {per_run_selects} SELECT queries/run for 600 stocks!"

    print(
        f"\n[PHASE2_SCALE_BENCHMARK] stocks=600 sessions=300 bars=180000+ "
        f"clean_duration_s={elapsed} peak_mem_mb={peak_mb} select_queries_per_run={per_run_selects} "
        f"regime={rep['coverage']['market_regime']} coverage_252d={rep['coverage']['prior_252d_coverage_pct']}%"
    )
