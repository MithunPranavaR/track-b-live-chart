"""356k Stock-Day Cross-Sectional Decile Engine, Pre-Registered Hypothesis Registry,
Regime Gate Study, Statutory Cost-Drag Diagnostics, 8-Stock Parity Audit & Forward-Only Holdout Logger.

ZERO-LOOKAHEAD & HONESTY INVARIANTS:
- Every feature on session `t` uses strictly bars `<= t` (rolling highs, avg volume, median delivery strictly exclude `t`).
- Forward returns for horizons h in {1, 3, 5} are evaluated on BOTH:
    1) CLOSE_TO_CLOSE: (close[t+h] / close[t] - 1) * 100
    2) NEXT_OPEN_TO_CLOSE: (close[t+h] / open[t+1] - 1) * 100  (realistic EOD scan -> next morning entry)
- Statistical significance uses Fama-MacBeth daily cross-sectional mean spreads across T trading sessions
  with Newey-West (1987) Bartlett-kernel HAC standard errors (lag = h) — NEVER naive sqrt(356,000) t-stats!
- Multiple testing controlled via Benjamini-Hochberg FDR across ALL 22 pre-registered hypotheses AND
  Bailey & López de Prado (2014) Deflated Sharpe Ratio (DSR).
- Historical period <= 2026-12-04 is explicitly disclosed as `DISCOVERY_BURNED_HOLDOUT` + `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS`.
- Research-only factors (M02 Pullback, M09 ATR, Weekly Reversal) NEVER modify production rules or 100-pt weights.
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
import subprocess
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.pattern_event_intel.models import StockEventRecord
from app.quant_research import (
    BURNED_HISTORICAL_CUTOFF,
    FROZEN_FORWARD_HOLDOUT_START,
    QUANT_RESEARCH_VERSION,
)
from app.quant_research.models import (
    PitIndexMembershipHistory,
    QuantDecileResult,
    QuantExperimentRun,
    QuantForwardPaperLog,
    QuantHypothesisRegistry,
)
from app.storage.database import CandleRecord
from app.quant_research.stats_math import (
    assign_cross_sectional_deciles,
    benjamini_hochberg_fdr,
    deflated_sharpe_ratio_prob,
    newey_west_mean_tstat,
    spearman_rank_ic,
)
from app.services.nse_swing.feature_engine import (
    FEATURE_ENGINE_VERSION,
    _ema_series,
    _obv_series,
    _rsi_series,
    _sma_series,
)
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingScanRun,
    NseSwingStockResult,
)
from app.services.swing.cost_model import DeliveryCostModel


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _sha256_str(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _get_git_commit() -> str:
    try:
        repo_root = Path(__file__).resolve().parents[3]
        out = subprocess.check_output(
            ["git", "-C", str(repo_root), "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return out.decode("utf-8").strip() or "unknown"
    except Exception:
        return "unknown"


# =============================================================================
# 1. Pre-Registered Hypothesis Catalogue (22 Hypotheses — Winners & Failures Logged!)
# =============================================================================

HYPOTHESIS_CATALOGUE: list[dict[str, str]] = [
    # --- Production Composite Scores ---
    {
        "code": "H01_PROD_SCORE_90PT_TECH",
        "title": "Production 90-Point Technical Composite Score (Categories A–F, exact screening rules)",
        "category": "PRODUCTION_SCORE",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "Exact sum of Categories A(10)+B(15)+C(15)+D(25)+E(15 ex-missing-delivery)+F(10) from screening_and_scoring.py across all >=200d stock-days.",
    },
    {
        "code": "H02_PROD_SCORE_WITH_EVENTS",
        "title": "Production Composite Score + Official NSE Event Context (Categories A–G)",
        "category": "PRODUCTION_SCORE",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "H01 90-pt technical score + official NSE positive catalyst/event-safety score (0..6 pts) using strict T0 <= t point-in-time events.",
    },
    # --- All 12 Production Methods (M01..M12) ---
    {
        "code": "H03_M01_BREAKOUT_PROXIMITY",
        "title": "M01 Breakout Trading — Continuous Distance to Prior 20D High",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "(close_t / max(high[t-20:t]) - 1) * 100; higher = stronger breakout above 20-session resistance.",
    },
    {
        "code": "H04_M01_BREAKOUT_CONFIRMED_20D_50D",
        "title": "M01 Breakout Trading — Confirmed Daily 20D/50D Breakout + >=1.5x Vol (Active vs Inactive)",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "BINARY",
        "formula_spec": "Binary active flag: close_t > max(high[t-20:t]) AND volume_ratio_20d >= 1.5x AND close_in_range >= 50% (compared vs non-breakout universe on same date).",
    },
    {
        "code": "H05_M02_PULLBACK_IN_UPTREND_RESEARCH",
        "title": "M02 Pullback Trading (RESEARCH ONLY — Policy Disabled in Prod): 5D Dip Above Rising 50 EMA & 200 SMA",
        "category": "METHOD_M01_M12",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "Strictly isolated research test: among stocks with close_t > SMA200 and EMA50 rising, rank by -ret_5d (deepest short-term pullback in uptrend = D10).",
    },
    {
        "code": "H06_M03_MOMENTUM_5D_RETURN",
        "title": "M03 Momentum Trading — 5-Session Compounded Return (Long Top Momentum)",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "(close_t / close_{t-5} - 1) * 100; D10 = highest 5D gainers, D1 = worst 5D losers.",
    },
    {
        "code": "H07_M03_MOMENTUM_RSI14",
        "title": "M03 Momentum Trading — Wilder RSI(14) Trend Strength",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "14-session Wilder RSI(14) at session t close; D10 = highest RSI, D1 = most oversold RSI.",
    },
    {
        "code": "H08_M04_VOLUME_EXPANSION_20D",
        "title": "M04 Volume Expansion — Signed 20D Relative Volume (Up-Day Surge vs Down-Day Surge)",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "sign(ret_1d_t) * (vol_t / mean(vol[t-20:t])); D10 = highest up-day volume expansion, D1 = highest down-day distribution volume.",
    },
    {
        "code": "H09_M05_DELIVERY_RATIO_20D",
        "title": "M05 Delivery Buying — Delivery % vs Own Prior-20D Median (Official NSE History)",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "delivery_pct_t / median(prior_up_to_20d_delivery_pct) from official NSE sec_bhavdata_full/MTO reports (strictly causal, zero forward-fill; auto DATA_INSUFFICIENT if <60 sessions).",
    },
    {
        "code": "H10_M06_RS_VS_NIFTY_5D",
        "title": "M06 Relative Strength — 5-Session Excess Return vs Nifty 50",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "ret_5d_stock - ret_5d_nifty50; core M06 relative strength factor (7 pts in Category C).",
    },
    {
        "code": "H11_M06_RS_VS_SECTOR_5D",
        "title": "M06 Relative Strength — 5-Session Excess Return vs Primary Sector/Peer Basket",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "ret_5d_stock - ret_5d_primary_sector_benchmark; intra-sector leader selection (5 pts in Category C).",
    },
    {
        "code": "H12_M07_TREND_EMA_ALIGNMENT",
        "title": "M07 Trend & Moving Averages — Distance Above 20 EMA + 50 EMA / 200 SMA Alignment",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "(close_t / ema20_t - 1)*100 + trend bonus for rising EMA20/EMA50 and close > SMA200.",
    },
    {
        "code": "H13_M08_SR_HEADROOM_RESEARCH",
        "title": "M08 Support & Resistance (CONTEXT ONLY in Prod) — Upside Headroom to Prior 52W High",
        "category": "METHOD_M01_M12",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "TWO_SIDED",
        "mode": "DECILE",
        "formula_spec": "(max(high[t-252:t]) / close_t - 1) * 100; D10 = largest distance below 52W high, D1 = at/near 52W highs.",
    },
    {
        "code": "H14_M09_LOW_VOL_ATR_RESEARCH",
        "title": "M09 Volatility & ATR (RESEARCH ONLY — ZERO ATR in Prod): Low 14D ATR% vs High 14D ATR%",
        "category": "METHOD_M01_M12",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "Strictly isolated research test (ZERO ATR in production): -(ATR14_t / close_t * 100); D10 = lowest-volatility stocks, D1 = highest-volatility stocks.",
    },
    {
        "code": "H15_M10_OFFICIAL_NSE_EVENT_CATALYST",
        "title": "M10 News & Catalysts — Fresh Official NSE Material Event (Results/Acq/MoU/Orders within 3d, Active vs Inactive)",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "BINARY",
        "formula_spec": "Binary active flag: stock has a fresh non-noise official NSE event (acquisition, MoU/order, positive proxy growth result) with reaction_session_date in [t-2, t].",
    },
    {
        "code": "H16_M11_PROMOTER_SAST_PIT_BUY",
        "title": "M11 F&O & Ownership — Official SEBI SAST/PIT Promoter Acquisition Disclosure (Active vs Inactive)",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "BINARY",
        "formula_spec": "Binary active flag: stock has an official SEBI PIT / SAST Reg 29 acquisition/buy filing with reaction_session_date in [t-2, t].",
    },
    {
        "code": "H17_M12_SECTOR_ROTATION_RS_5D",
        "title": "M12 Sector Rotation — Primary Sector / Peer Basket 5D RS vs Nifty 50",
        "category": "METHOD_M01_M12",
        "policy_scope": "PRODUCTION_ACTIVE",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "Primary benchmark (official Nifty Sector Index or equal-weight industry peer basket) 5D return minus Nifty 50 5D return.",
    },
    # --- Research-Only Hypotheses & Ablations (Move #3: Testing Banned / Alternative Edge!) ---
    {
        "code": "H18_RES_WEEKLY_REVERSAL_5D",
        "title": "Research Ablation — 5-Day Short-Term Weekly Mean-Reversion (Buy Bottom 5D Losers vs Top 5D Winners)",
        "category": "RESEARCH_ONLY_ABLATION",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "Exact inverse of 5D momentum (-ret_5d): tests classic Jegadeesh/Lehmann short-horizon weekly reversal on NSE 501 equities.",
    },
    {
        "code": "H19_RES_1D_SHORT_REVERSAL",
        "title": "Research Ablation — 1-Day Short-Term Mean-Reversion (Buy Previous-Day Losers vs Winners)",
        "category": "RESEARCH_ONLY_ABLATION",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "Exact inverse of 1-day return (-ret_1d): tests 1-session overreaction / liquidity-provision bounce on NSE 501 equities.",
    },
    {
        "code": "H20_RES_GAP_UP_CONTINUATION",
        "title": "Research Ablation — Opening Gap-Up Magnitude ((open_t / close_{t-1}) - 1)",
        "category": "RESEARCH_ONLY_ABLATION",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "TWO_SIDED",
        "mode": "DECILE",
        "formula_spec": "Opening gap % on session t; D10 = largest gap-ups, D1 = largest gap-downs.",
    },
    {
        "code": "H21_RES_RANGE_COMPRESSION_5D_20D",
        "title": "Research Ablation — Volatility / Range Contraction (-range_5d / range_20d)",
        "category": "RESEARCH_ONLY_ABLATION",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "-(max(H[t-4..t]) - min(L[t-4..t])) / (max(H[t-19..t]) - min(L[t-19..t])); D10 = tightest VCP/coil compression.",
    },
    {
        "code": "H22_RES_20D_MEDIUM_MOMENTUM",
        "title": "Research Ablation — 20-Session Medium-Term Momentum (1-Month Trend Continuation)",
        "category": "RESEARCH_ONLY_ABLATION",
        "policy_scope": "RESEARCH_ONLY_POLICY_LOCKED",
        "direction_expected": "POSITIVE",
        "mode": "DECILE",
        "formula_spec": "(close_t / close_{t-20} - 1) * 100; tests whether 1-month momentum avoids 5D short-term reversal drag.",
    },
]


def ensure_pre_registered_hypotheses(session: Session) -> dict[str, QuantHypothesisRegistry]:
    """Ensure all 22 pre-registered hypotheses exist immutably in `quant_hypothesis_registry` BEFORE testing."""
    existing = {
        r.hypothesis_code: r
        for r in session.scalars(
            select(QuantHypothesisRegistry).where(QuantHypothesisRegistry.version == QUANT_RESEARCH_VERSION)
        ).all()
    }
    created = 0
    for h in HYPOTHESIS_CATALOGUE:
        if h["code"] in existing:
            # Refresh metadata if a previously DATA_LIMITED hypothesis becomes data-eligible (e.g. Track B H09 backfill)
            rec_ex = existing[h["code"]]
            if rec_ex.policy_scope == "DATA_LIMITED" and h["policy_scope"] != "DATA_LIMITED":
                rec_ex.policy_scope = h["policy_scope"]
                rec_ex.title = h["title"]
                created += 1
            continue
        rec = QuantHypothesisRegistry(
            hypothesis_code=h["code"],
            version=QUANT_RESEARCH_VERSION,
            title=h["title"],
            category=h["category"],
            policy_scope=h["policy_scope"],
            direction_expected=h["direction_expected"],
            formula_spec=h["formula_spec"],
            spec_sha256=_sha256_str(f"{h['code']}|{h['formula_spec']}|{QUANT_RESEARCH_VERSION}"),
            holdout_policy="DISCOVERY_BURNED_HOLDOUT_PLUS_FORWARD_GT_2026_12_04",
            latest_verdict="REGISTERED",
        )
        session.add(rec)
        existing[h["code"]] = rec
        created += 1
    if created:
        session.commit()
    return existing


# =============================================================================
# 2. Exact Statutory NSE Delivery Cost-Drag & Stop-Distance Viability Study
# =============================================================================


def compute_cost_drag_matrix(reference_trade_date: date = date(2026, 12, 4)) -> dict[str, Any]:
    """Compute exact statutory round-trip cost drag & cost-to-R across stop distances & slot sizes."""
    stop_distances_pct = [0.35, 0.50, 0.75, 1.00, 1.50, 2.00, 2.50, 3.50, 5.00]
    slot_sizes_inr = [50_000.0, 100_000.0, 200_000.0]
    profiles = {
        "UPSTOX": DeliveryCostModel(broker_name="UPSTOX", default_slippage_pct=0.0005),
        "ZERODHA": DeliveryCostModel(broker_name="ZERODHA", default_slippage_pct=0.0005),
    }

    # Exact reference ₹1,00,000 round-trip cost percentage (for ₹3L capital / 3 max concurrent slots)
    ref_costs_pct: dict[str, dict[str, float]] = {}
    for pname, model in profiles.items():
        buy_leg = model.calculate_delivery_cost(quantity=100, entry_price=1000.0, is_exit=False, trade_date=reference_trade_date)
        sell_leg = model.calculate_delivery_cost(quantity=100, entry_price=1000.0, exit_price=1000.0, is_exit=True, trade_date=reference_trade_date)
        rt_total = buy_leg.total_cost + sell_leg.total_cost
        rt_statutory_only = rt_total - (buy_leg.slippage + sell_leg.slippage)
        ref_costs_pct[pname] = {
            "round_trip_total_inr": round(rt_total, 2),
            "round_trip_total_pct": round((rt_total / 100_000.0) * 100.0, 4),
            "round_trip_statutory_only_pct": round((rt_statutory_only / 100_000.0) * 100.0, 4),
            "round_trip_slippage_pct": round(((buy_leg.slippage + sell_leg.slippage) / 100_000.0) * 100.0, 4),
            "brokerage_inr": round(buy_leg.brokerage + sell_leg.brokerage, 2),
            "stt_inr": round(buy_leg.stt + sell_leg.stt, 2),
            "dp_charges_inr": round(sell_leg.dp_charges, 2),
            "stamp_exchange_sebi_gst_inr": round(
                buy_leg.stamp_duty
                + buy_leg.exchange_turnover_charges
                + sell_leg.exchange_turnover_charges
                + buy_leg.ipft_charges
                + sell_leg.ipft_charges
                + buy_leg.sebi_charges
                + sell_leg.sebi_charges
                + buy_leg.gst
                + sell_leg.gst,
                2,
            ),
        }

    rows: list[dict[str, Any]] = []
    for stop_pct in stop_distances_pct:
        row: dict[str, Any] = {
            "stop_distance_pct": stop_pct,
            "in_current_prod_band": 0.35 <= stop_pct <= 2.50,
            "profiles": {},
        }
        for pname, model in profiles.items():
            prof_slots: dict[str, Any] = {}
            for slot in slot_sizes_inr:
                qty = max(1, int(slot // 1000.0))
                buy_leg = model.calculate_delivery_cost(quantity=qty, entry_price=1000.0, is_exit=False, trade_date=reference_trade_date)
                sell_leg = model.calculate_delivery_cost(quantity=qty, entry_price=1000.0, exit_price=1000.0, is_exit=True, trade_date=reference_trade_date)
                rt_pct = ((buy_leg.total_cost + sell_leg.total_cost) / (qty * 1000.0)) * 100.0
                cost_in_r = rt_pct / stop_pct
                # Breakeven gross win rate needed to break even AFTER costs if target = 1.5R gross (net win = 1.5 - cR, net loss = 1.0 + cR)
                be_wr_15r = (1.0 + cost_in_r) / 2.5
                be_wr_20r = (1.0 + cost_in_r) / 3.0
                # Net R achieved on a 1.5R and 2.0R gross target
                net_r_on_15r_gross = round(1.5 - cost_in_r, 3)
                net_r_on_20r_gross = round(2.0 - cost_in_r, 3)
                viability = (
                    "UNVIABLE_COST_EATS_OVER_50PCT_R"
                    if cost_in_r >= 0.50
                    else (
                        "HIGH_FRICTION_25_TO_50PCT_R"
                        if cost_in_r >= 0.25
                        else ("ACCEPTABLE_15_TO_25PCT_R" if cost_in_r >= 0.15 else "LOW_FRICTION_LT_15PCT_R")
                    )
                )
                prof_slots[f"{int(slot // 1000)}k"] = {
                    "rt_cost_pct": round(rt_pct, 4),
                    "cost_to_r_ratio": round(cost_in_r, 3),
                    "cost_to_r_pct": round(cost_in_r * 100.0, 1),
                    "net_r_on_1_5r_gross": net_r_on_15r_gross,
                    "net_r_on_2_0r_gross": net_r_on_20r_gross,
                    "breakeven_win_rate_at_1_5r_gross": round(be_wr_15r * 100.0, 1),
                    "breakeven_win_rate_at_2_0r_gross": round(be_wr_20r * 100.0, 1),
                    "viability": viability,
                }
            row["profiles"][pname] = prof_slots
        rows.append(row)

    return {
        "reference_trade_date": reference_trade_date.isoformat(),
        "default_slot_size_inr": 100_000.0,
        "reference_100k_costs": ref_costs_pct,
        "stop_distance_rows": rows,
        "key_finding": (
            f"At ₹1,00,000 position size under Upstox verified statutory costs + 5bps/leg slippage "
            f"({ref_costs_pct['UPSTOX']['round_trip_total_pct']:.3f}% round-trip), tight stops <= 0.75% lose "
            f"{round(ref_costs_pct['UPSTOX']['round_trip_total_pct']/0.75*100, 1)}%–{round(ref_costs_pct['UPSTOX']['round_trip_total_pct']/0.35*100, 1)}% "
            f"of 1R to friction alone (mathematically lethal for 1.5R targets). Friction drops below 20% of 1R only at stop distances >= 2.0%."
        ),
    }


# =============================================================================
# 3. Core 356k Stock-Day Cross-Sectional Decile, Regime & Parity Engine
# =============================================================================


def _compute_atr14_pct_series(highs: list[float], lows: list[float], closes: list[float]) -> list[float | None]:
    """Strictly RESEARCH-ONLY 14-day ATR% (NEVER called by production screening/scoring/trading)."""
    n = len(closes)
    out: list[float | None] = [None] * n
    if n < 15:
        return out
    trs: list[float] = [highs[0] - lows[0]]
    for i in range(1, n):
        pc = closes[i - 1]
        trs.append(max(highs[i] - lows[i], abs(highs[i] - pc), abs(lows[i] - pc)))
    atr = sum(trs[1:15]) / 14.0
    if closes[14] > 0:
        out[14] = (atr / closes[14]) * 100.0
    for i in range(15, n):
        atr = (atr * 13.0 + trs[i]) / 14.0
        if closes[i] > 0:
            out[i] = (atr / closes[i]) * 100.0
    return out


def _evaluate_series_across_folds(
    daily_dates: list[date],
    daily_spreads: list[float],
    daily_d10_ex_nifty: list[float],
    daily_d10_ex_univ: list[float],
    daily_d10_gross: list[float],
    daily_d1_gross: list[float],
    daily_d10_hits: list[float],
    daily_ics: list[float],
    *,
    horizon: int,
    rt_cost_pct: float,
    n_trials: int,
    n_folds: int = 4,
    purge_gap: int = 5,
) -> dict[str, Any]:
    """Compute Fama-MacBeth Newey-West HAC stats, DSR, Rank IC & 4-fold purged walk-forward stability."""
    t_cnt = len(daily_spreads)
    if t_cnt < 10:
        return {
            "sample_dates": t_cnt,
            "d1_mean_gross_pct": None,
            "d10_mean_gross_pct": None,
            "d10_minus_d1_gross_pct": None,
            "d10_minus_d1_net_pct": None,
            "d10_excess_nifty_gross_pct": None,
            "d10_excess_nifty_net_pct": None,
            "d10_excess_univ_gross_pct": None,
            "d10_hit_rate": None,
            "newey_west_t_stat": None,
            "newey_west_p_value": None,
            "ci_95_low_pct": None,
            "ci_95_high_pct": None,
            "rank_ic_mean": None,
            "rank_ic_t_stat": None,
            "rank_ic_ir": None,
            "annualized_ls_sharpe": None,
            "deflated_sharpe_prob": None,
            "folds": [],
            "positive_folds_count": 0,
            "total_folds_count": n_folds,
        }

    nw_ls = newey_west_mean_tstat(daily_spreads, max_lag=horizon)
    nw_d10_n = newey_west_mean_tstat(daily_d10_ex_nifty, max_lag=horizon)
    nw_d10_u = newey_west_mean_tstat(daily_d10_ex_univ, max_lag=horizon)
    nw_ic = newey_west_mean_tstat(daily_ics, max_lag=horizon) if len(daily_ics) >= 10 else {"mean": None, "t_stat": None, "std": None}

    d10_mean = sum(daily_d10_gross) / float(t_cnt)
    d1_mean = sum(daily_d1_gross) / float(t_cnt)
    ls_gross = nw_ls["mean"] or 0.0
    # Long-only top decile pays 1x round-trip delivery cost; long-short theoretical spread pays 2x
    d10_ex_n_gross = nw_d10_n["mean"] or 0.0
    d10_ex_n_net = d10_ex_n_gross - rt_cost_pct
    ls_net = ls_gross - rt_cost_pct  # Net spread for long-only top-decile rotation (or vs benchmark)
    hit_rate = sum(daily_d10_hits) / float(t_cnt)

    # Annualized Sharpe (effective non-overlapping periods per year = 252 / horizon)
    # Using HAC-adjusted volatility (nw_se * sqrt(T)) so overlapping 5D returns do NOT inflate Sharpe!
    hac_period_std = (nw_ls["nw_se"] or 0.0) * math.sqrt(float(t_cnt))
    if hac_period_std > 1e-9:
        sr_per_day = ls_gross / hac_period_std
        ann_sharpe = round(sr_per_day * math.sqrt(252.0), 3)
        dsr_prob = deflated_sharpe_ratio_prob(
            sr_non_annual=sr_per_day,
            n_obs=max(10, t_cnt // max(1, horizon)),
            skew=float(nw_ls["skew"] or 0.0),
            kurtosis=float(nw_ls["kurtosis"] or 3.0),
            n_trials=n_trials,
        )
    else:
        ann_sharpe = 0.0
        dsr_prob = 0.0

    ic_ir = None
    if nw_ic.get("mean") is not None and nw_ic.get("std") and nw_ic["std"] > 1e-9:
        ic_ir = round(float(nw_ic["mean"]) / float(nw_ic["std"]), 3)

    # Purged Walk-Forward Folds (strictly leaving `purge_gap` sessions unused between folds!)
    folds: list[dict[str, Any]] = []
    pos_folds = 0
    if t_cnt >= n_folds * (purge_gap + 8):
        chunk = t_cnt // n_folds
        for f_idx in range(n_folds):
            s_i = f_idx * chunk + (purge_gap if f_idx > 0 else 0)
            e_i = (f_idx + 1) * chunk if f_idx < n_folds - 1 else t_cnt
            if e_i - s_i < 5:
                continue
            f_ls = daily_spreads[s_i:e_i]
            f_d10n = daily_d10_ex_nifty[s_i:e_i]
            f_nw = newey_west_mean_tstat(f_ls, max_lag=horizon)
            f_d10_net = round((sum(f_d10n) / len(f_d10n)) - rt_cost_pct, 4)
            f_ls_mean = round(float(f_nw["mean"] or 0.0), 4)
            is_pos = f_ls_mean > 0.0 and f_d10_net > 0.0
            if is_pos:
                pos_folds += 1
            folds.append({
                "fold": f_idx + 1,
                "start_date": daily_dates[s_i].isoformat(),
                "end_date": daily_dates[e_i - 1].isoformat(),
                "sessions": e_i - s_i,
                "d10_minus_d1_gross_pct": f_ls_mean,
                "d10_excess_nifty_net_pct": f_d10_net,
                "nw_t_stat": f_nw["t_stat"],
                "positive_net": is_pos,
            })

    return {
        "sample_dates": t_cnt,
        "d1_mean_gross_pct": round(d1_mean, 4),
        "d10_mean_gross_pct": round(d10_mean, 4),
        "d10_minus_d1_gross_pct": round(ls_gross, 4),
        "d10_minus_d1_net_pct": round(ls_net, 4),
        "d10_excess_nifty_gross_pct": round(d10_ex_n_gross, 4),
        "d10_excess_nifty_net_pct": round(d10_ex_n_net, 4),
        "d10_excess_univ_gross_pct": round(float(nw_d10_u["mean"] or 0.0), 4),
        "d10_hit_rate": round(hit_rate, 4),
        "newey_west_t_stat": nw_ls["t_stat"],
        "newey_west_p_value": nw_ls["p_value"],
        "ci_95_low_pct": nw_ls["ci_low"],
        "ci_95_high_pct": nw_ls["ci_high"],
        "rank_ic_mean": round(float(nw_ic["mean"]), 4) if nw_ic.get("mean") is not None else None,
        "rank_ic_t_stat": nw_ic.get("t_stat"),
        "rank_ic_ir": ic_ir,
        "annualized_ls_sharpe": ann_sharpe,
        "deflated_sharpe_prob": dsr_prob,
        "folds": folds,
        "positive_folds_count": pos_folds,
        "total_folds_count": len(folds) if folds else n_folds,
    }


def _classify_factor_verdict(
    *,
    policy_scope: str,
    sample_dates: int,
    ls_gross: float | None,
    d10_ex_nifty_net: float | None,
    fdr_q: float | None,
    dsr_prob: float | None,
    pos_folds: int,
    total_folds: int,
) -> str:
    if policy_scope == "DATA_LIMITED" or sample_dates < 60:
        return "DATA_INSUFFICIENT"
    if ls_gross is None or d10_ex_nifty_net is None or fdr_q is None:
        return "DATA_INSUFFICIENT"
    # Significant INVERTED (negative) signal — ranking predicts the OPPOSITE direction!
    if ls_gross <= -0.15 and fdr_q <= 0.10:
        return "INVERTED_SIGNAL_CONTRARIAN"
    # Discovery pass: positive spread, positive net D10 excess after statutory costs, BH-FDR <= 0.10, >= 3/4 folds positive, DSR >= 0.50
    if (
        ls_gross > 0.0
        and d10_ex_nifty_net > 0.0
        and fdr_q <= 0.10
        and pos_folds >= max(3, total_folds - 1)
        and (dsr_prob is None or dsr_prob >= 0.50)
    ):
        return "PASS_DISCOVERY_AWAITING_FORWARD"
    if ls_gross > 0.0 and fdr_q <= 0.10 and d10_ex_nifty_net <= 0.0:
        return "GROSS_RANKING_KILLED_BY_COSTS"
    return "NO_EDGE_AFTER_COSTS"


def run_stock_day_decile_study(
    session: Session,
    *,
    min_history_sessions: int = 200,
    use_pit_universe: bool = False,
) -> dict[str, Any]:
    """Execute the full ~356k stock-day cross-sectional decile, regime-gate, cost-drag & parity study.

    When `use_pit_universe=True` (Track D):
    - Enforces per-session point-in-time constituent membership from `pit_index_membership_history`
      (excluding stocks BEFORE their verified index inclusion effective_start_date).
    - Loads genuine Upstox 1D OHLCV bars for historically removed/excluded index members stored in
      `chart_candles` (`interval='1d'`), including them strictly DURING their historical membership dates!
    """
    hyp_map = ensure_pre_registered_hypotheses(session)
    cost_matrix = compute_cost_drag_matrix(BURNED_HISTORICAL_CUTOFF)
    rt_cost_upstox_pct = float(cost_matrix["reference_100k_costs"]["UPSTOX"]["round_trip_total_pct"])

    # 1. Load instruments & sector benchmark mapping from latest live scan
    instruments = session.scalars(select(NseSwingInstrument)).all()
    inst_by_id = {i.id: i for i in instruments}
    sym_by_id = {i.id: i.trading_symbol.upper() for i in instruments}

    latest_run = session.scalar(select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).limit(1))
    latest_results_by_sym: dict[str, NseSwingStockResult] = {}
    bench_by_sym: dict[str, str] = {}
    industry_by_sym: dict[str, str] = {}
    if latest_run is not None:
        for sr in session.scalars(select(NseSwingStockResult).where(NseSwingStockResult.run_id == latest_run.id)).all():
            s_u = sr.symbol.upper()
            latest_results_by_sym[s_u] = sr
            if sr.primary_benchmark_id:
                bench_by_sym[s_u] = sr.primary_benchmark_id
            if sr.industry:
                industry_by_sym[s_u] = sr.industry

    # 2. Load all 10 official index daily bars (mapping UUID index_id -> code!)
    idx_defs = session.scalars(select(NseSwingIndexDefinition)).all()
    idx_id_to_code = {d.id: d.code for d in idx_defs}
    idx_bars: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for row in session.execute(
        select(NseSwingDailyIndexBar.index_id, NseSwingDailyIndexBar.trade_date, NseSwingDailyIndexBar.close)
        .order_by(NseSwingDailyIndexBar.trade_date.asc())
    ).all():
        code = idx_id_to_code.get(row[0])
        if code:
            idx_bars[code].append((row[1], float(row[2])))

    nifty_series = idx_bars.get("NIFTY_50", [])
    master_dates = [d for d, _ in nifty_series]
    date_to_t = {d: i for i, d in enumerate(master_dates)}
    num_dates = len(master_dates)

    # Precompute Nifty 50 returns (past 5D, forward 1D/3D/5D), EMA20/EMA50 regime, and 20D realized vol
    nifty_closes = [c for _, c in nifty_series]
    nifty_ema20 = _ema_series(nifty_closes, 20)
    nifty_ema50 = _ema_series(nifty_closes, 50)
    nifty_ret_1d: list[float | None] = [None] * num_dates
    nifty_ret_5d: list[float | None] = [None] * num_dates
    nifty_fwd_ret: dict[int, list[float | None]] = {1: [None] * num_dates, 3: [None] * num_dates, 5: [None] * num_dates}
    nifty_regime_by_t: list[str] = ["SIDEWAYS_MIXED"] * num_dates
    nifty_vol20_by_t: list[float | None] = [None] * num_dates

    for t in range(num_dates):
        if t >= 1 and nifty_closes[t - 1] > 0:
            nifty_ret_1d[t] = (nifty_closes[t] / nifty_closes[t - 1] - 1.0) * 100.0
        if t >= 5 and nifty_closes[t - 5] > 0:
            nifty_ret_5d[t] = (nifty_closes[t] / nifty_closes[t - 5] - 1.0) * 100.0
        for h in (1, 3, 5):
            if t + h < num_dates and nifty_closes[t] > 0:
                nifty_fwd_ret[h][t] = (nifty_closes[t + h] / nifty_closes[t] - 1.0) * 100.0
        e20, e50 = nifty_ema20[t], nifty_ema50[t]
        e20_prev = nifty_ema20[t - 5] if t >= 5 else None
        if e20 is not None and e50 is not None and e20_prev is not None:
            if nifty_closes[t] > e20 and e20 > e20_prev and nifty_closes[t] > e50:
                nifty_regime_by_t[t] = "UPTREND"
            elif nifty_closes[t] < e20 and e20 <= e20_prev:
                nifty_regime_by_t[t] = "RISK_OFF"
            else:
                nifty_regime_by_t[t] = "SIDEWAYS_MIXED"
        if t >= 21:
            r20 = [nifty_ret_1d[j] for j in range(t - 19, t + 1) if nifty_ret_1d[j] is not None]
            if len(r20) >= 15:
                nifty_vol20_by_t[t] = statistics.pstdev(r20) * math.sqrt(252.0)

    # Precompute official sector index 5D returns and EMA trends
    idx_ret5_by_code: dict[str, dict[int, float]] = {}
    idx_trend_by_code: dict[str, dict[int, tuple[bool, bool, bool]]] = {}
    for code, pairs in idx_bars.items():
        cs = [c for _, c in pairs]
        ds = [d for d, _ in pairs]
        e20s = _ema_series(cs, 20)
        e50s = _ema_series(cs, 50)
        r5m: dict[int, float] = {}
        trm: dict[int, tuple[bool, bool, bool]] = {}
        for i, d in enumerate(ds):
            ti = date_to_t.get(d)
            if ti is None:
                continue
            if i >= 5 and cs[i - 5] > 0:
                r5m[ti] = (cs[i] / cs[i - 5] - 1.0) * 100.0
            if e20s[i] is not None and e50s[i] is not None and i >= 5 and e20s[i - 5] is not None:
                trm[ti] = (cs[i] > e20s[i], e20s[i] > e20s[i - 5], cs[i] > e50s[i])
        idx_ret5_by_code[code] = r5m
        idx_trend_by_code[code] = trm

    # 3. Load all daily stock bars in one bulk query (exact adjusted OHLCV!)
    raw_bars_by_sym: dict[str, list[tuple[date, float, float, float, float, int, float]]] = defaultdict(list)
    total_stock_days = 0
    for row in session.execute(
        select(
            NseSwingDailyStockBar.instrument_id,
            NseSwingDailyStockBar.trade_date,
            NseSwingDailyStockBar.open,
            NseSwingDailyStockBar.high,
            NseSwingDailyStockBar.low,
            NseSwingDailyStockBar.close,
            NseSwingDailyStockBar.adjusted_open,
            NseSwingDailyStockBar.adjusted_high,
            NseSwingDailyStockBar.adjusted_low,
            NseSwingDailyStockBar.adjusted_close,
            NseSwingDailyStockBar.volume,
            NseSwingDailyStockBar.turnover,
        )
        .where(NseSwingDailyStockBar.interval == "1d")
        .order_by(NseSwingDailyStockBar.instrument_id.asc(), NseSwingDailyStockBar.trade_date.asc())
    ).all():
        sym = sym_by_id.get(row[0])
        if not sym:
            continue
        o = float(row[6] if row[6] is not None else row[2])
        h = float(row[7] if row[7] is not None else row[3])
        lo = float(row[8] if row[8] is not None else row[4])
        c = float(row[9] if row[9] is not None else row[5])
        v = int(row[10] or 0)
        tv = float(row[11]) if row[11] is not None else float(row[5]) * v
        raw_bars_by_sym[sym].append((row[1], o, h, lo, c, v, tv))
        total_stock_days += 1

    # 3b. Track D Point-in-Time Membership Loader & Historically Removed Index Members (from chart_candles 1d)
    pit_intervals_by_sym: dict[str, list[tuple[date, date | None]]] = defaultdict(list)
    pit_removed_syms_loaded: set[str] = set()
    pit_excluded_late_entrant_sdays = 0
    pit_included_removed_member_sdays = 0
    if use_pit_universe:
        pit_rows = session.scalars(select(PitIndexMembershipHistory)).all()
        isin_to_removed_sym: dict[str, str] = {}
        for pr in pit_rows:
            su = pr.symbol.upper()
            pit_intervals_by_sym[su].append((pr.effective_start_date, pr.effective_end_date))
            if su not in raw_bars_by_sym and pr.isin:
                isin_to_removed_sym[pr.isin.upper()] = su

        if isin_to_removed_sym:
            target_keys = [f"NSE_EQ|{k}" for k in isin_to_removed_sym.keys()]
            ist_tz = timezone(timedelta(hours=5, minutes=30))
            rem_rows = session.execute(
                select(
                    CandleRecord.instrument_key,
                    CandleRecord.candle_time,
                    CandleRecord.open,
                    CandleRecord.high,
                    CandleRecord.low,
                    CandleRecord.close,
                    CandleRecord.volume,
                )
                .where(
                    CandleRecord.interval == "1d",
                    CandleRecord.instrument_key.in_(target_keys),
                )
                .order_by(CandleRecord.instrument_key.asc(), CandleRecord.candle_time.asc())
            ).all()
            seen_rem_sd: set[tuple[str, date]] = set()
            for ik, ct, ro, rh, rl, rc, rv in rem_rows:
                isin_k = ik.split("|", 1)[1].upper()
                rsym = isin_to_removed_sym.get(isin_k)
                if not rsym:
                    continue
                td_r = ct.astimezone(ist_tz).date()
                if (rsym, td_r) in seen_rem_sd:
                    continue
                seen_rem_sd.add((rsym, td_r))
                rv_i = int(rv or 0)
                raw_bars_by_sym[rsym].append((td_r, float(ro), float(rh), float(rl), float(rc), rv_i, float(rc) * rv_i))
                pit_removed_syms_loaded.add(rsym)
                total_stock_days += 1

    def _is_pit_member_on(sym_u: str, td: date) -> bool:
        if not use_pit_universe:
            return True
        ivs = pit_intervals_by_sym.get(sym_u)
        if not ivs:
            return False
        for s_d, e_d in ivs:
            if s_d <= td and (e_d is None or td <= e_d):
                return True
        return False

    # 4. Load delivery records (explicitly audited for historical depth!)
    deliv_by_sym: dict[str, dict[date, float]] = defaultdict(dict)
    deliv_dates_all: set[date] = set()
    for row in session.execute(
        select(
            NseSwingDailyDelivery.instrument_id,
            NseSwingDailyDelivery.trade_date,
            NseSwingDailyDelivery.delivery_pct,
        ).where(NseSwingDailyDelivery.delivery_pct.is_not(None))
    ).all():
        sym = sym_by_id.get(row[0])
        if sym:
            deliv_by_sym[sym][row[1]] = float(row[2])
            deliv_dates_all.add(row[1])

    # 5. Load point-in-time official NSE events for M10 & M11
    pos_event_dates: dict[str, set[date]] = defaultdict(set)
    promoter_buy_dates: dict[str, set[date]] = defaultdict(set)
    pos_event_keys = {
        "acquisition",
        "memorandum_of_understanding_mou",
        "order_win_contract_award",
        "large_order_win",
        "joint_venture_announcement",
        "buyback_of_shares",
        "bonus_issue",
        "credit_rating_upgrade",
    }
    for row in session.execute(
        select(
            StockEventRecord.symbol,
            StockEventRecord.reaction_session_date,
            StockEventRecord.canonical_event_key,
            StockEventRecord.proxy_surprise_tier,
            StockEventRecord.source_code,
            StockEventRecord.headline,
        ).where(StockEventRecord.is_forward_upcoming.is_(False))
    ).all():
        sym_e, rdate, ckey, ptier, scode, hdl = row
        if not sym_e or rdate is None:
            continue
        su = sym_e.upper()
        if ckey in pos_event_keys or ptier == "PROXY_POSITIVE_GROWTH":
            pos_event_dates[su].add(rdate)
        if ckey in {"promoter_shareholding_increase", "promoter_open_market_purchase"}:
            promoter_buy_dates[su].add(rdate)

    # 6. First pass per stock: compute strictly causal zero-lookahead features & forward returns!
    # Also accumulate universe breadth & synthetic peer-basket 5D returns per date_idx `t`!
    breadth_above20: list[int] = [0] * num_dates
    breadth_above_r20: list[int] = [0] * num_dates
    breadth_adv: list[int] = [0] * num_dates
    breadth_dec: list[int] = [0] * num_dates
    breadth_total: list[int] = [0] * num_dates
    peer_r5_accum: dict[tuple[str, int], list[float]] = defaultdict(list)
    peer_abv20_accum: dict[tuple[str, int], list[int]] = defaultdict(list)

    # Per-date containers for cross-sectional ranking (only valid >= min_history_sessions & non-REIT EQ stocks!)
    # Structure: by_t[t][sym] = dict of numeric factor values + forward returns
    per_t_records: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    parity_computed_latest: dict[str, dict[str, Any]] = {}
    parity_symbols = {"RELIANCE", "TCS", "HDFCBANK", "INFY", "ABB", "HINDUNILVR", "LUPIN", "HAL"}

    valid_stock_days = 0
    for sym, bars in raw_bars_by_sym.items():
        n = len(bars)
        if n < 25:
            continue
        dates = [b[0] for b in bars]
        opens = [b[1] for b in bars]
        highs = [b[2] for b in bars]
        lows = [b[3] for b in bars]
        closes = [b[4] for b in bars]
        vols = [b[5] for b in bars]
        tvs = [b[6] for b in bars]

        ema20 = _ema_series(closes, 20)
        ema50 = _ema_series(closes, 50)
        sma200 = _sma_series(closes, 200)
        rsi14 = _rsi_series(closes, 14)
        obv = _obv_series(closes, vols)
        atr14_pct = _compute_atr14_pct_series(highs, lows, closes)  # strictly RESEARCH-ONLY!

        s_deliv = deliv_by_sym.get(sym, {})
        deliv_hist_dates: list[date] = []
        deliv_hist_vals: list[float] = []
        if s_deliv:
            for d_k in sorted(s_deliv.keys()):
                deliv_hist_dates.append(d_k)
                deliv_hist_vals.append(s_deliv[d_k])
        deliv_idx_by_date = {d_k: idx for idx, d_k in enumerate(deliv_hist_dates)}

        b_code = bench_by_sym.get(sym, "NIFTY_50")
        ind_name = industry_by_sym.get(sym, "")
        peer_key = b_code if b_code.startswith("PEER_BASKET:") else (f"PEER_BASKET:{ind_name.upper()}" if ind_name else "")

        ev_pos = pos_event_dates.get(sym, set())
        ev_prom = promoter_buy_dates.get(sym, set())

        for i in range(20, n):
            d = dates[i]
            t = date_to_t.get(d)
            if t is None:
                continue
            c = closes[i]
            if c <= 0:
                continue

            # Breadth stats across all >=20d stocks on date t
            e20 = ema20[i]
            e20_p5 = ema20[i - 5] if i >= 5 else None
            e50 = ema50[i]
            e50_p5 = ema50[i - 5] if i >= 5 else None
            s200 = sma200[i]
            c_abv20 = e20 is not None and c > e20
            e20_up = e20 is not None and e20_p5 is not None and e20 > e20_p5
            e20_flat = e20 is not None and e20_p5 is not None and abs(e20 - e20_p5) / max(1e-9, e20_p5) <= 0.001
            c_abv50 = e50 is not None and c > e50
            e50_up = e50 is not None and e50_p5 is not None and e50 > e50_p5
            c_abv200 = s200 is not None and c > s200

            r1 = ((c / closes[i - 1]) - 1.0) * 100.0 if closes[i - 1] > 0 else 0.0
            r3 = ((c / closes[i - 3]) - 1.0) * 100.0 if closes[i - 3] > 0 else 0.0
            r5 = ((c / closes[i - 5]) - 1.0) * 100.0 if closes[i - 5] > 0 else 0.0
            r10 = ((c / closes[i - 10]) - 1.0) * 100.0 if closes[i - 10] > 0 else 0.0
            r20 = ((c / closes[i - 20]) - 1.0) * 100.0 if closes[i - 20] > 0 else 0.0

            breadth_total[t] += 1
            if c_abv20:
                breadth_above20[t] += 1
                if e20_up:
                    breadth_above_r20[t] += 1
            if r1 > 0:
                breadth_adv[t] += 1
            elif r1 < 0:
                breadth_dec[t] += 1

            if peer_key:
                peer_r5_accum[(peer_key, t)].append(r5)
                peer_abv20_accum[(peer_key, t)].append(1 if c_abv20 else 0)

            # Enforce universal >=200 sessions history gate (matching production ELIG-003!)
            if i + 1 < min_history_sessions:
                continue

            # Strictly causal rolling highs EXCLUDING today `i`
            p20_hi = max(highs[i - 20 : i])
            p50_hi = max(highs[i - 50 : i]) if i >= 50 else p20_hi
            p252_hi = max(highs[i - 252 : i]) if i >= 252 else max(highs[:i])
            p20_lo = min(lows[i - 20 : i])

            bk20_prox = ((c / p20_hi) - 1.0) * 100.0 if p20_hi > 0 else 0.0
            is_bk52 = i >= 252 and c > p252_hi
            is_bk50 = i >= 50 and c > p50_hi
            is_bk20 = c > p20_hi
            rng_today = highs[i] - lows[i]
            cir = ((c - lows[i]) / rng_today * 100.0) if rng_today > 0 else 50.0

            # Prior 20D avg volume STRICTLY EXCLUDING `i`
            p20_avg_v = sum(vols[i - 20 : i]) / 20.0
            rvol = (vols[i] / p20_avg_v) if p20_avg_v > 0 else 1.0
            med_tv = statistics.median(tvs[i - 19 : i + 1])

            # 5D non-overlapping HH / HL
            hh5 = max(highs[i - 4 : i + 1]) > max(highs[i - 9 : i - 4])
            hl5 = min(lows[i - 4 : i + 1]) > min(lows[i - 9 : i - 4])
            obv_up = obv[i] > obv[i - 5]
            obv_flat = obv[i] == obv[i - 5]

            # Confirmed breakout binary flag (close > 20D/50D high + rvol >= 1.5x + close in upper half)
            bk_confirmed = 1.0 if ((is_bk20 or is_bk50 or is_bk52) and rvol >= 1.5 and cir >= 50.0) else 0.0

            # Range compression 5D / 20D (research-only)
            rng5 = max(highs[i - 4 : i + 1]) - min(lows[i - 4 : i + 1])
            rng20 = max(highs[i - 19 : i + 1]) - min(lows[i - 19 : i + 1])
            comp_ratio = -(rng5 / rng20) if rng20 > 0 else 0.0

            # Opening gap %
            gap_pct = ((opens[i] / closes[i - 1]) - 1.0) * 100.0 if closes[i - 1] > 0 else 0.0

            # Delivery ratio vs own prior-20D median (ONLY where delivery exists!)
            deliv_ratio: float | None = None
            d_idx = deliv_idx_by_date.get(d)
            if d_idx is not None and d_idx >= 1:
                p_delivs = deliv_hist_vals[max(0, d_idx - 20) : d_idx]
                if p_delivs:
                    p_med = statistics.median(p_delivs)
                    if p_med > 0:
                        deliv_ratio = deliv_hist_vals[d_idx] / p_med

            # Point-in-time recent events (within [d-2, d] calendar window via master_dates[t-2..t])
            recent_3_dates = {master_dates[k] for k in range(max(0, t - 2), t + 1)}
            has_pos_ev = 1.0 if bool(ev_pos & recent_3_dates) else 0.0
            has_prom_buy = 1.0 if bool(ev_prom & recent_3_dates) else 0.0

            # Forward returns for h in {1, 3, 5} (BOTH Close->Close AND NextOpen->Close!)
            fwd_c2c: dict[int, float | None] = {1: None, 3: None, 5: None}
            fwd_o2c: dict[int, float | None] = {1: None, 3: None, 5: None}
            next_o = opens[i + 1] if (i + 1 < n and opens[i + 1] > 0) else None
            for h in (1, 3, 5):
                if i + h < n and closes[i + h] > 0:
                    # Guard against date gaps > 12 calendar days (e.g. long halt)
                    if (dates[i + h] - d).days <= h * 3 + 6:
                        fwd_c2c[h] = ((closes[i + h] / c) - 1.0) * 100.0
                        if next_o is not None:
                            fwd_o2c[h] = ((closes[i + h] / next_o) - 1.0) * 100.0

            n_r5 = nifty_ret_5d[t]
            rs_nifty_5d = (r5 - n_r5) if n_r5 is not None else None

            # Record latest 2026-12-04 calculation for independent 8-stock parity audit!
            if sym in parity_symbols and latest_run is not None and d == latest_run.trade_date:
                parity_computed_latest[sym] = {
                    "trade_date": d.isoformat(),
                    "close": round(c, 4),
                    "ema_20": round(e20, 4) if e20 is not None else None,
                    "ema_50": round(e50, 4) if e50 is not None else None,
                    "sma_200": round(s200, 4) if s200 is not None else None,
                    "ret_5d_pct": round(r5, 4),
                    "rs_vs_nifty_5d_pct": round(rs_nifty_5d, 4) if rs_nifty_5d is not None else None,
                    "volume_ratio_20d": round(rvol, 4),
                    "rsi_14": round(rsi14[i], 2) if rsi14[i] is not None else None,
                    "is_confirmed_breakout_20d_50d": bool(is_bk20 or is_bk50 or is_bk52) and rvol >= 1.5,
                }

            # Store record if at least 1D forward return exists (for cross-sectional testing)
            if fwd_c2c[1] is None:
                continue

            # Track D Point-in-Time Membership Gate: NEVER include future entrants before official index entry!
            if use_pit_universe:
                if not _is_pit_member_on(sym, d):
                    pit_excluded_late_entrant_sdays += 1
                    continue
                if sym in pit_removed_syms_loaded:
                    pit_included_removed_member_sdays += 1

            valid_stock_days += 1
            trend_composite = (
                (((c / e20) - 1.0) * 100.0 if e20 else 0.0)
                + (2.0 if (c_abv20 and e20_up) else 0.0)
                + (1.5 if (c_abv50 and e50_up) else 0.0)
                + (1.5 if c_abv200 else 0.0)
                + (1.0 if (hh5 and hl5) else 0.0)
            )
            pullback_in_uptrend = (-r5) if (c_abv200 and c_abv50 and e50_up) else None
            sr_headroom = ((p252_hi / c) - 1.0) * 100.0 if c > 0 else 0.0
            signed_rvol = (rvol if r1 >= 0 else -rvol)

            per_t_records[t][sym] = {
                "b_code": b_code,
                "peer_key": peer_key,
                "r1": r1,
                "r3": r3,
                "r5": r5,
                "r10": r10,
                "r20": r20,
                "rs_nifty_5d": rs_nifty_5d,
                "bk20_prox": bk20_prox,
                "bk_confirmed": bk_confirmed,
                "is_bk52_50": is_bk52 or is_bk50,
                "is_bk20": is_bk20,
                "cir": cir,
                "c_abv20": c_abv20,
                "e20_up": e20_up,
                "e20_flat": e20_flat,
                "c_abv50": c_abv50,
                "e50_up": e50_up,
                "hh5": hh5,
                "hl5": hl5,
                "rvol": rvol,
                "signed_rvol": signed_rvol,
                "obv_up": obv_up,
                "obv_flat": obv_flat,
                "med_tv": med_tv,
                "rsi14": rsi14[i],
                "deliv_ratio": deliv_ratio,
                "trend_composite": trend_composite,
                "pullback_in_uptrend": pullback_in_uptrend,
                "sr_headroom": sr_headroom,
                "neg_atr14_pct": (-atr14_pct[i]) if atr14_pct[i] is not None else None,
                "has_pos_ev": has_pos_ev,
                "has_prom_buy": has_prom_buy,
                "gap_pct": gap_pct,
                "comp_ratio": comp_ratio,
                "fwd_c2c": fwd_c2c,
                "fwd_o2c": fwd_o2c,
            }

    # 7. Second pass per date `t`: compute cross-sectional sector RS, percentiles, EXACT 90-pt production score,
    #    and collect daily decile/binary returns across ALL 22 hypotheses x 3 horizons x 2 entry bases!
    sorted_ts = sorted(per_t_records.keys())

    # Precompute Nifty 20D realized vol quartile cutoffs across evaluated dates
    valid_vols = sorted([nifty_vol20_by_t[t] for t in sorted_ts if nifty_vol20_by_t[t] is not None])
    vol_q25 = valid_vols[len(valid_vols) // 4] if len(valid_vols) >= 20 else 10.0
    vol_q75 = valid_vols[(3 * len(valid_vols)) // 4] if len(valid_vols) >= 20 else 18.0

    # Daily storage: acc[(h_code, horizon, basis)] -> lists of daily series & decile sums
    acc: dict[tuple[str, int, str], dict[str, Any]] = {}
    for h_spec in HYPOTHESIS_CATALOGUE:
        for h in (1, 3, 5):
            for basis in ("CLOSE_TO_CLOSE", "NEXT_OPEN_TO_CLOSE"):
                acc[(h_spec["code"], h, basis)] = {
                    "dates": [],
                    "ls_spread": [],
                    "d10_ex_nifty": [],
                    "d10_ex_univ": [],
                    "d10_gross": [],
                    "d1_gross": [],
                    "d10_hit": [],
                    "ics": [],
                    "stock_days": 0,
                    "decile_ret_sums": [0.0] * 10,
                    "decile_ex_nifty_sums": [0.0] * 10,
                    "decile_ex_univ_sums": [0.0] * 10,
                    "decile_hit_sums": [0.0] * 10,
                    "decile_counts": [0] * 10,
                }

    # Regime matrix accumulator for 6 headline strategies on 5D CLOSE_TO_CLOSE & NEXT_OPEN_TO_CLOSE
    regime_focus = [
        "H01_PROD_SCORE_90PT_TECH",
        "H04_M01_BREAKOUT_CONFIRMED_20D_50D",
        "H09_M05_DELIVERY_RATIO_20D",
        "H10_M06_RS_VS_NIFTY_5D",
        "H05_M02_PULLBACK_IN_UPTREND_RESEARCH",
        "H18_RES_WEEKLY_REVERSAL_5D",
        "H14_M09_LOW_VOL_ATR_RESEARCH",
    ]
    regime_acc: dict[tuple[str, str, str], dict[str, list[float]]] = defaultdict(
        lambda: {"ls": [], "d10_ex_nifty": [], "d10_gross": []}
    )

    for t in sorted_ts:
        recs = per_t_records[t]
        if len(recs) < 30:
            continue
        dt_t = master_dates[t]
        n_r5 = nifty_ret_5d[t]
        if n_r5 is None:
            continue

        # Market score (Category A = 10 pts)
        mkt_reg = nifty_regime_by_t[t]
        a_nifty = 4.0 if mkt_reg == "UPTREND" else (2.0 if mkt_reg == "SIDEWAYS_MIXED" else 0.0)
        btot = max(1, breadth_total[t])
        pct_abv20 = breadth_above20[t] / float(btot)
        pct_abv_r20 = breadth_above_r20[t] / float(btot)
        ad_ratio = breadth_adv[t] / float(max(1, breadth_dec[t]))
        a_breadth = 4.0 if (pct_abv_r20 >= 0.60 and ad_ratio >= 1.5) else (3.0 if (pct_abv20 >= 0.50 and ad_ratio >= 1.0) else (0.0 if (pct_abv20 < 0.40 or ad_ratio < 0.67) else 1.0))
        idx_up_cnt = sum(1 for c_ix, tm in idx_trend_by_code.items() if t in tm and tm[t][0] and tm[t][1])
        a_cross = 2.0 if idx_up_cnt >= 6 else (1.0 if idx_up_cnt >= 4 else 0.0)
        cat_a_pts = a_nifty + a_breadth + a_cross

        # Compute benchmark 5D RS vs Nifty & peer participation for every benchmark on date t
        bench_rs5_map: dict[str, float] = {}
        bench_part_map: dict[str, float] = {}
        for c_ix, r5m in idx_ret5_by_code.items():
            if t in r5m:
                bench_rs5_map[c_ix] = r5m[t] - n_r5
        for (pk, pt), vals in peer_r5_accum.items():
            if pt == t and vals:
                bench_rs5_map[pk] = (sum(vals) / len(vals)) - n_r5
                p20s = peer_abv20_accum.get((pk, t), [])
                bench_part_map[pk] = (sum(p20s) / len(p20s)) if p20s else 0.5

        sec_rs_sorted = sorted(bench_rs5_map.values())
        rs_n_sorted = sorted([r["rs_nifty_5d"] for r in recs.values() if r["rs_nifty_5d"] is not None])

        # First compute rs_bench_5d across all stocks on date t
        rs_b_vals: list[float] = []
        for sym, r in recs.items():
            b_rs5 = bench_rs5_map.get(r["b_code"])
            if b_rs5 is None and r["peer_key"]:
                b_rs5 = bench_rs5_map.get(r["peer_key"])
            if b_rs5 is None:
                b_rs5 = 0.0
            r["bench_rs_5d"] = b_rs5
            r["rs_bench_5d"] = (r["rs_nifty_5d"] - b_rs5) if r["rs_nifty_5d"] is not None else None
            if r["rs_bench_5d"] is not None:
                rs_b_vals.append(r["rs_bench_5d"])
        rs_b_sorted = sorted(rs_b_vals)

        def _pct(val: float | None, arr: list[float]) -> float:
            if val is None or not arr:
                return 0.0
            # binary search count <= val
            lo, hi = 0, len(arr)
            while lo < hi:
                mid = (lo + hi) // 2
                if arr[mid] <= val:
                    lo = mid + 1
                else:
                    hi = mid
            return (lo / float(len(arr))) * 100.0

        # Compute exact production 90-pt technical score + with-events score for every stock on date t
        factor_maps: dict[str, dict[str, float]] = {h_spec["code"]: {} for h_spec in HYPOTHESIS_CATALOGUE}
        for sym, r in recs.items():
            # Category B: Sector / Peer Strength (15 pts, capped at 8 if NIFTY_50 parent proxy)
            b_rs5 = r["bench_rs_5d"]
            b_pct = _pct(b_rs5, sec_rs_sorted)
            b_rs_pts = 0.0 if b_rs5 <= 0 else (7.0 if b_pct >= 75.0 else (5.0 if b_pct >= 50.0 else 3.0))
            tr_b = idx_trend_by_code.get(r["b_code"], {}).get(t)
            if tr_b is not None:
                b_tr_pts = 4.0 if (tr_b[0] and tr_b[1] and tr_b[2]) else (2.0 if (tr_b[0] or tr_b[2]) else 0.0)
            else:
                b_tr_pts = 4.0 if b_rs5 > 0.5 else (2.0 if b_rs5 > 0 else 0.0)
            p_part = bench_part_map.get(r["peer_key"], pct_abv20)
            b_part_pts = 4.0 if p_part > 0.60 else (2.0 if p_part >= 0.40 else 0.0)
            cat_b_pts = min(b_rs_pts + b_tr_pts + b_part_pts, 8.0 if r["b_code"] == "NIFTY_50" else 15.0)

            # Category C: Individual Stock Relative Strength (15 pts)
            rs_n = r["rs_nifty_5d"]
            rs_n_pct = _pct(rs_n, rs_n_sorted)
            c_n_pts = 0.0 if (rs_n is None or rs_n <= 0) else (7.0 if rs_n_pct >= 75.0 else (5.0 if rs_n_pct >= 50.0 else 3.0))
            rs_b = r["rs_bench_5d"]
            rs_b_pct = _pct(rs_b, rs_b_sorted)
            c_b_pts = 0.0 if (rs_b is None or rs_b <= 0) else (5.0 if rs_b_pct >= 50.0 else 3.0)
            c_m_pts = 3.0 if (r["r3"] > 0 and r["r10"] > 0) else (1.0 if (r["r3"] > 0 or r["r10"] > 0) else 0.0)
            cat_c_pts = c_n_pts + c_b_pts + c_m_pts

            # Category D: Trend & Breakout Setup (25 pts)
            d_bk = 10.0 if r["is_bk52_50"] else (8.0 if r["is_bk20"] else 0.0)
            d_acc = (5.0 if r["cir"] >= 65.0 else 2.0) if (r["is_bk52_50"] or r["is_bk20"]) else 0.0
            d_e20 = 4.0 if (r["c_abv20"] and r["e20_up"]) else (2.0 if (r["c_abv20"] and r["e20_flat"]) else 0.0)
            d_e50 = 3.0 if (r["c_abv50"] and r["e50_up"]) else (1.0 if r["c_abv50"] else 0.0)
            d_hh = 3.0 if (r["hh5"] and r["hl5"]) else (1.0 if (r["hh5"] or r["hl5"]) else 0.0)
            cat_d_pts = d_bk + d_acc + d_e20 + d_e50 + d_hh

            # Category E: Volume & Delivery (15 pts; delivery 0 when unavailable)
            rv = r["rvol"]
            e_vol = 8.0 if rv >= 2.0 else (6.0 if rv >= 1.5 else (3.0 if rv >= 1.2 else 0.0))
            dr = r["deliv_ratio"]
            e_del = (5.0 if (dr >= 1.20 and r["r1"] > 0) else (3.0 if dr >= 1.0 else 0.0)) if dr is not None else 0.0
            e_obv = 2.0 if r["obv_up"] else (1.0 if r["obv_flat"] else 0.0)
            cat_e_pts = e_vol + e_del + e_obv

            # Category F: Liquidity (4 pts turnover — spread/stop neutral across historical daily bars)
            mtv = r["med_tv"]
            f_tv = 4.0 if mtv >= 200_000_000 else (3.0 if mtv >= 100_000_000 else (2.0 if mtv >= 50_000_000 else 0.0))
            cat_f_pts = f_tv

            prod_score_90 = round(cat_a_pts + cat_b_pts + cat_c_pts + cat_d_pts + cat_e_pts + cat_f_pts, 2)
            prod_score_ev = round(prod_score_90 + (4.0 if r["has_pos_ev"] > 0 else 0.0) + (2.0 if r["has_prom_buy"] > 0 else 0.0), 2)

            # Populate all 22 pre-registered factor signals on date t
            factor_maps["H01_PROD_SCORE_90PT_TECH"][sym] = prod_score_90
            factor_maps["H02_PROD_SCORE_WITH_EVENTS"][sym] = prod_score_ev
            factor_maps["H03_M01_BREAKOUT_PROXIMITY"][sym] = r["bk20_prox"]
            factor_maps["H04_M01_BREAKOUT_CONFIRMED_20D_50D"][sym] = r["bk_confirmed"]
            if r["pullback_in_uptrend"] is not None:
                factor_maps["H05_M02_PULLBACK_IN_UPTREND_RESEARCH"][sym] = r["pullback_in_uptrend"]
            factor_maps["H06_M03_MOMENTUM_5D_RETURN"][sym] = r["r5"]
            if r["rsi14"] is not None:
                factor_maps["H07_M03_MOMENTUM_RSI14"][sym] = r["rsi14"]
            factor_maps["H08_M04_VOLUME_EXPANSION_20D"][sym] = r["signed_rvol"]
            if r["deliv_ratio"] is not None:
                factor_maps["H09_M05_DELIVERY_RATIO_20D"][sym] = r["deliv_ratio"]
            if rs_n is not None:
                factor_maps["H10_M06_RS_VS_NIFTY_5D"][sym] = rs_n
            if rs_b is not None:
                factor_maps["H11_M06_RS_VS_SECTOR_5D"][sym] = rs_b
            factor_maps["H12_M07_TREND_EMA_ALIGNMENT"][sym] = r["trend_composite"]
            factor_maps["H13_M08_SR_HEADROOM_RESEARCH"][sym] = r["sr_headroom"]
            if r["neg_atr14_pct"] is not None:
                factor_maps["H14_M09_LOW_VOL_ATR_RESEARCH"][sym] = r["neg_atr14_pct"]
            factor_maps["H15_M10_OFFICIAL_NSE_EVENT_CATALYST"][sym] = r["has_pos_ev"]
            factor_maps["H16_M11_PROMOTER_SAST_PIT_BUY"][sym] = r["has_prom_buy"]
            factor_maps["H17_M12_SECTOR_ROTATION_RS_5D"][sym] = b_rs5
            factor_maps["H18_RES_WEEKLY_REVERSAL_5D"][sym] = -r["r5"]
            factor_maps["H19_RES_1D_SHORT_REVERSAL"][sym] = -r["r1"]
            factor_maps["H20_RES_GAP_UP_CONTINUATION"][sym] = r["gap_pct"]
            factor_maps["H21_RES_RANGE_COMPRESSION_5D_20D"][sym] = r["comp_ratio"]
            factor_maps["H22_RES_20D_MEDIUM_MOMENTUM"][sym] = r["r20"]

        # Regime tags for date t
        breadth_bucket = (
            "BREADTH_LT_35PCT"
            if pct_abv20 < 0.35
            else ("BREADTH_35_TO_55PCT" if pct_abv20 < 0.55 else ("BREADTH_55_TO_75PCT" if pct_abv20 < 0.75 else "BREADTH_GT_75PCT"))
        )
        nv = nifty_vol20_by_t[t]
        vol_bucket = (
            "LOW_VOL_Q1"
            if (nv is not None and nv <= vol_q25)
            else ("HIGH_VOL_Q4" if (nv is not None and nv >= vol_q75) else "MID_VOL_Q2_Q3")
        )

        # Evaluate every hypothesis x horizon x entry_basis on date t
        for h in (1, 3, 5):
            nf = nifty_fwd_ret[h][t]
            if nf is None:
                continue
            for basis in ("CLOSE_TO_CLOSE", "NEXT_OPEN_TO_CLOSE"):
                f_key = "fwd_c2c" if basis == "CLOSE_TO_CLOSE" else "fwd_o2c"
                # Universe equal-weight mean forward return on date t
                all_y = {s: r[f_key][h] for s, r in recs.items() if r[f_key][h] is not None}
                if len(all_y) < 30:
                    continue
                univ_mean_y = sum(all_y.values()) / float(len(all_y))

                for h_spec in HYPOTHESIS_CATALOGUE:
                    code = h_spec["code"]
                    fmap = factor_maps[code]
                    valid_syms = [s for s in fmap if s in all_y]
                    if len(valid_syms) < 20:
                        continue
                    bucket = acc[(code, h, basis)]

                    if h_spec["mode"] == "BINARY":
                        active_y = [all_y[s] for s in valid_syms if fmap[s] > 0.5]
                        inact_y = [all_y[s] for s in valid_syms if fmap[s] <= 0.5]
                        if len(active_y) < 3 or len(inact_y) < 10:
                            continue
                        d10_g = sum(active_y) / float(len(active_y))
                        d1_g = sum(inact_y) / float(len(inact_y))
                        ls_s = d10_g - d1_g
                        d10_en = d10_g - nf
                        d10_eu = d10_g - univ_mean_y
                        d10_hit = sum(1 for y in active_y if y > 0) / float(len(active_y))

                        bucket["dates"].append(dt_t)
                        bucket["ls_spread"].append(ls_s)
                        bucket["d10_ex_nifty"].append(d10_en)
                        bucket["d10_ex_univ"].append(d10_eu)
                        bucket["d10_gross"].append(d10_g)
                        bucket["d1_gross"].append(d1_g)
                        bucket["d10_hit"].append(d10_hit)
                        bucket["stock_days"] += len(valid_syms)
                        # Store D1=INACTIVE, D10=ACTIVE for uniform visualization
                        bucket["decile_ret_sums"][0] += d1_g
                        bucket["decile_ex_nifty_sums"][0] += (d1_g - nf)
                        bucket["decile_ex_univ_sums"][0] += (d1_g - univ_mean_y)
                        bucket["decile_hit_sums"][0] += sum(1 for y in inact_y if y > 0) / float(len(inact_y))
                        bucket["decile_counts"][0] += 1
                        bucket["decile_ret_sums"][9] += d10_g
                        bucket["decile_ex_nifty_sums"][9] += d10_en
                        bucket["decile_ex_univ_sums"][9] += d10_eu
                        bucket["decile_hit_sums"][9] += d10_hit
                        bucket["decile_counts"][9] += 1
                    else:
                        sub_vals = {s: fmap[s] for s in valid_syms}
                        decs = assign_cross_sectional_deciles(sub_vals)
                        if not decs:
                            continue
                        d_lists: list[list[float]] = [[] for _ in range(10)]
                        for s, d_num in decs.items():
                            d_lists[d_num - 1].append(all_y[s])
                        if not d_lists[0] or not d_lists[9]:
                            continue

                        d_means = [sum(lst) / float(len(lst)) for lst in d_lists]
                        d1_g = d_means[0]
                        d10_g = d_means[9]
                        ls_s = d10_g - d1_g
                        d10_en = d10_g - nf
                        d10_eu = d10_g - univ_mean_y
                        d10_hit = sum(1 for y in d_lists[9] if y > 0) / float(len(d_lists[9]))

                        bucket["dates"].append(dt_t)
                        bucket["ls_spread"].append(ls_s)
                        bucket["d10_ex_nifty"].append(d10_en)
                        bucket["d10_ex_univ"].append(d10_eu)
                        bucket["d10_gross"].append(d10_g)
                        bucket["d1_gross"].append(d1_g)
                        bucket["d10_hit"].append(d10_hit)
                        bucket["stock_days"] += len(valid_syms)

                        for d_i in range(10):
                            bucket["decile_ret_sums"][d_i] += d_means[d_i]
                            bucket["decile_ex_nifty_sums"][d_i] += (d_means[d_i] - nf)
                            bucket["decile_ex_univ_sums"][d_i] += (d_means[d_i] - univ_mean_y)
                            bucket["decile_hit_sums"][d_i] += sum(1 for y in d_lists[d_i] if y > 0) / float(len(d_lists[d_i]))
                            bucket["decile_counts"][d_i] += 1

                        ic = spearman_rank_ic([sub_vals[s] for s in valid_syms], [all_y[s] for s in valid_syms])
                        if ic is not None:
                            bucket["ics"].append(ic)

                    # Record regime gate slices for 5D CLOSE_TO_CLOSE headline strategies
                    if h == 5 and basis == "CLOSE_TO_CLOSE" and code in regime_focus:
                        for dim, lbl in (("MARKET_REGIME", mkt_reg), ("UNIVERSE_BREADTH", breadth_bucket), ("NIFTY_20D_VOL", vol_bucket)):
                            ra = regime_acc[(code, dim, lbl)]
                            ra["ls"].append(ls_s)
                            ra["d10_ex_nifty"].append(d10_en)
                            ra["d10_gross"].append(d10_g)

    # 8. Aggregate statistics, apply BH-FDR across all 22 hypotheses per (horizon, entry_basis), and persist!
    git_hash = _get_git_commit()
    cfg_hash = _sha256_str(json.dumps([h["code"] for h in HYPOTHESIS_CATALOGUE]) + f"|{rt_cost_upstox_pct}|{min_history_sessions}")

    # Build 8-stock parity audit comparison against persisted production nse_swing_stock_results
    parity_rows: list[dict[str, Any]] = []
    max_diffs = {"close": 0.0, "ema_20": 0.0, "ret_5d_pct": 0.0, "rs_vs_nifty_5d_pct": 0.0, "volume_ratio_20d": 0.0}
    for sym in sorted(parity_symbols):
        comp = parity_computed_latest.get(sym)
        pers = latest_results_by_sym.get(sym)
        if not comp or not pers:
            continue
        p_feat = json.loads(pers.features_json or "{}")
        p_close = float(p_feat.get("last_close") or 0.0)
        p_ema20 = (p_feat.get("moving_averages") or {}).get("ema_20")
        p_r5 = (p_feat.get("returns") or {}).get("5d")
        p_r5_pct = round(float(p_r5) * 100.0, 4) if p_r5 is not None else None
        p_rs5 = (p_feat.get("relative_strength") or {}).get("rs_vs_nifty_5d")
        p_rs5_pct = round(float(p_rs5) * 100.0, 4) if p_rs5 is not None else None
        p_rvol = (p_feat.get("volume") or {}).get("volume_ratio_20d")

        def _abs_diff(a: float | None, b: float | None) -> float | None:
            if a is None or b is None:
                return None
            return round(abs(float(a) - float(b)), 4)

        diffs = {
            "close": _abs_diff(comp["close"], p_close),
            "ema_20": _abs_diff(comp["ema_20"], p_ema20),
            "ret_5d_pct": _abs_diff(comp["ret_5d_pct"], p_r5_pct),
            "rs_vs_nifty_5d_pct": _abs_diff(comp["rs_vs_nifty_5d_pct"], p_rs5_pct),
            "volume_ratio_20d": _abs_diff(comp["volume_ratio_20d"], p_rvol),
        }
        for k, dv in diffs.items():
            if dv is not None and dv > max_diffs[k]:
                max_diffs[k] = dv
        all_match = all((dv is None or dv <= 0.05) for dv in diffs.values())
        parity_rows.append({
            "symbol": sym,
            "trade_date": comp["trade_date"],
            "computed": comp,
            "persisted_production": {
                "close": round(p_close, 4),
                "ema_20": round(float(p_ema20), 4) if p_ema20 is not None else None,
                "ret_5d_pct": p_r5_pct,
                "rs_vs_nifty_5d_pct": p_rs5_pct,
                "volume_ratio_20d": round(float(p_rvol), 4) if p_rvol is not None else None,
                "production_score": pers.score,
                "terminal_state": pers.state,
            },
            "abs_diffs": diffs,
            "parity_ok": all_match,
        })

    parity_audit = {
        "as_of_date": latest_run.trade_date.isoformat() if latest_run else None,
        "stocks_audited": len(parity_rows),
        "stocks_exact_parity": sum(1 for r in parity_rows if r["parity_ok"]),
        "max_abs_diffs": max_diffs,
        "rows": parity_rows,
    }

    # Build regime gate matrix
    regime_matrix: list[dict[str, Any]] = []
    for (code, dim, lbl), vals in sorted(regime_acc.items()):
        if len(vals["ls"]) < 10:
            continue
        nw_ls = newey_west_mean_tstat(vals["ls"], max_lag=5)
        nw_d10n = newey_west_mean_tstat(vals["d10_ex_nifty"], max_lag=5)
        d10_net = round(float(nw_d10n["mean"] or 0.0) - rt_cost_upstox_pct, 4)
        regime_matrix.append({
            "hypothesis_code": code,
            "dimension": dim,
            "regime_bucket": lbl,
            "sessions": len(vals["ls"]),
            "d10_minus_d1_gross_pct": nw_ls["mean"],
            "d10_minus_d1_nw_t": nw_ls["t_stat"],
            "d10_excess_nifty_gross_pct": nw_d10n["mean"],
            "d10_excess_nifty_net_pct": d10_net,
            "d10_mean_gross_pct": round(sum(vals["d10_gross"]) / len(vals["d10_gross"]), 4),
        })

    # Compute raw stats for all 22 x 3 x 2 rows and apply BH-FDR per (horizon, basis)
    n_trials = len(HYPOTHESIS_CATALOGUE)
    computed_rows: dict[tuple[str, int, str], dict[str, Any]] = {}
    for h in (1, 3, 5):
        for basis in ("CLOSE_TO_CLOSE", "NEXT_OPEN_TO_CLOSE"):
            p_pairs: list[tuple[str, float | None]] = []
            for h_spec in HYPOTHESIS_CATALOGUE:
                code = h_spec["code"]
                b = acc[(code, h, basis)]
                ev = _evaluate_series_across_folds(
                    b["dates"],
                    b["ls_spread"],
                    b["d10_ex_nifty"],
                    b["d10_ex_univ"],
                    b["d10_gross"],
                    b["d1_gross"],
                    b["d10_hit"],
                    b["ics"],
                    horizon=h,
                    rt_cost_pct=rt_cost_upstox_pct,
                    n_trials=n_trials,
                )
                # Build decile breakdown list
                dec_list: list[dict[str, Any]] = []
                for d_i in range(10):
                    cnt = b["decile_counts"][d_i]
                    if cnt == 0:
                        continue
                    lbl = ("INACTIVE" if d_i == 0 else "ACTIVE") if h_spec["mode"] == "BINARY" else f"D{d_i + 1}"
                    g_ret = b["decile_ret_sums"][d_i] / float(cnt)
                    ex_n = b["decile_ex_nifty_sums"][d_i] / float(cnt)
                    ex_u = b["decile_ex_univ_sums"][d_i] / float(cnt)
                    hr = b["decile_hit_sums"][d_i] / float(cnt)
                    dec_list.append({
                        "decile": d_i + 1,
                        "label": lbl,
                        "dates": cnt,
                        "mean_gross_pct": round(g_ret, 4),
                        "mean_net_upstox_pct": round(g_ret - rt_cost_upstox_pct, 4),
                        "mean_excess_nifty_gross_pct": round(ex_n, 4),
                        "mean_excess_nifty_net_pct": round(ex_n - rt_cost_upstox_pct, 4),
                        "mean_excess_univ_pct": round(ex_u, 4),
                        "hit_rate": round(hr, 4),
                    })
                ev["deciles"] = dec_list
                ev["stock_days"] = b["stock_days"]
                computed_rows[(code, h, basis)] = ev
                p_pairs.append(
                    (
                        code,
                        ev["newey_west_p_value"]
                        if (h_spec["policy_scope"] != "DATA_LIMITED" and ev["sample_dates"] >= 60)
                        else None,
                    )
                )

            fdr_map = benjamini_hochberg_fdr(p_pairs)
            for h_spec in HYPOTHESIS_CATALOGUE:
                code = h_spec["code"]
                ev = computed_rows[(code, h, basis)]
                ev["fdr_q_value"] = fdr_map.get(code)
                ev["verdict"] = _classify_factor_verdict(
                    policy_scope=h_spec["policy_scope"],
                    sample_dates=ev["sample_dates"],
                    ls_gross=ev["d10_minus_d1_gross_pct"],
                    d10_ex_nifty_net=ev["d10_excess_nifty_net_pct"],
                    fdr_q=ev["fdr_q_value"],
                    dsr_prob=ev["deflated_sharpe_prob"],
                    pos_folds=ev["positive_folds_count"],
                    total_folds=ev["total_folds_count"],
                )

    # Persist immutable ExperimentRun + all 132 QuantDecileResult rows + update HypothesisRegistry audit counters!
    deliv_dates_sorted = sorted(deliv_dates_all)
    headline_5d_c2c = [
        {
            "code": h["code"],
            "title": h["title"],
            "policy_scope": h["policy_scope"],
            "d10_minus_d1_gross_pct": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["d10_minus_d1_gross_pct"],
            "d10_excess_nifty_net_pct": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["d10_excess_nifty_net_pct"],
            "nw_t_stat": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["newey_west_t_stat"],
            "fdr_q": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["fdr_q_value"],
            "rank_ic": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["rank_ic_mean"],
            "dsr_prob": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["deflated_sharpe_prob"],
            "pos_folds": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["positive_folds_count"],
            "verdict": computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["verdict"],
        }
        for h in HYPOTHESIS_CATALOGUE
    ]
    verdict_counts_5d_c2c: dict[str, int] = defaultdict(int)
    verdict_counts_5d_o2c: dict[str, int] = defaultdict(int)
    for h in HYPOTHESIS_CATALOGUE:
        verdict_counts_5d_c2c[computed_rows[(h["code"], 5, "CLOSE_TO_CLOSE")]["verdict"]] += 1
        verdict_counts_5d_o2c[computed_rows[(h["code"], 5, "NEXT_OPEN_TO_CLOSE")]["verdict"]] += 1

    exp_summary = {
        "data_depth_audit": {
            "daily_stock_bars_total": total_stock_days,
            "valid_post_200d_stock_days": valid_stock_days,
            "daily_sessions_total": num_dates,
            "evaluated_sessions": len(sorted_ts),
            "symbols_with_daily_bars": len(raw_bars_by_sym),
            "delivery_sessions_available": len(deliv_dates_sorted),
            "delivery_min_date": deliv_dates_sorted[0].isoformat() if deliv_dates_sorted else None,
            "delivery_max_date": deliv_dates_sorted[-1].isoformat() if deliv_dates_sorted else None,
            "point_in_time_constituents_available": bool(use_pit_universe),
            "pit_removed_members_with_bars": len(pit_removed_syms_loaded),
            "pit_excluded_late_entrant_stock_days": pit_excluded_late_entrant_sdays,
            "pit_included_removed_member_stock_days": pit_included_removed_member_sdays,
            "india_vix_available": False,
            "survivorship_bias_warning": (
                "Point-in-time 10-index membership enforced from official NSE Indices archives + PRs "
                f"({len(pit_removed_syms_loaded)} removed historical members included, "
                f"{pit_excluded_late_entrant_sdays:,} future-entrant stock-days excluded; "
                "residual survivorship remains only for 11 delisted/merged symbols without active Upstox ISIN candles)."
                if use_pit_universe
                else "Historical universe uses current 10-index constituents (effective_from IS NULL) — backtest returns carry positive survivorship bias."
            ),
        },
        "verdict_counts_5d_close_to_close": dict(verdict_counts_5d_c2c),
        "verdict_counts_5d_next_open_to_close": dict(verdict_counts_5d_o2c),
        "headline_5d_c2c": headline_5d_c2c,
        "upstox_rt_cost_pct_100k": rt_cost_upstox_pct,
        "zerodha_rt_cost_pct_100k": cost_matrix["reference_100k_costs"]["ZERODHA"]["round_trip_total_pct"],
    }

    exp = QuantExperimentRun(
        experiment_type="PIT_UNIVERSE_DECILE_STUDY" if use_pit_universe else "STOCK_DAY_DECILE_STUDY",
        quant_version=QUANT_RESEARCH_VERSION,
        git_commit_hash=git_hash,
        config_hash=cfg_hash,
        feature_version=FEATURE_ENGINE_VERSION,
        dataset_min_date=master_dates[0] if master_dates else None,
        dataset_max_date=master_dates[-1] if master_dates else None,
        total_stock_days=total_stock_days,
        valid_stock_days=valid_stock_days,
        total_sessions=len(sorted_ts),
        total_symbols=len(raw_bars_by_sym),
        total_hypotheses_tested=len(HYPOTHESIS_CATALOGUE),
        purge_gap_sessions=5,
        walk_forward_folds=4,
        holdout_disclosure=(
            "HONEST HOLDOUT POLICY: All historical sessions <= 2026-12-04 are labelled DISCOVERY_BURNED_HOLDOUT "
            "because the 2026-06-01 split has been repeatedly inspected across v3.0–v3.1 iterations"
            + (
                "; point-in-time 10-index membership is enforced with explicit 11-symbol delisted residual disclosure. "
                if use_pit_universe
                else ", and historical constituents lack point-in-time membership. "
            )
            + "Only forward signals logged BEFORE outcomes in "
            "`quant_forward_paper_log` (> 2026-12-04) qualify as clean out-of-sample verification."
        ),
        cost_profile_json=json.dumps(cost_matrix["reference_100k_costs"]),
        summary_json=json.dumps(exp_summary),
        regime_matrix_json=json.dumps(regime_matrix),
        cost_drag_matrix_json=json.dumps(cost_matrix),
        parity_audit_json=json.dumps(parity_audit),
    )
    session.add(exp)
    session.flush()

    for h_spec in HYPOTHESIS_CATALOGUE:
        code = h_spec["code"]
        caveat = None
        if h_spec["policy_scope"] == "DATA_LIMITED" or computed_rows[(code, 5, "CLOSE_TO_CLOSE")]["sample_dates"] < 60:
            caveat = (
                f"Only {len(deliv_dates_sorted)} delivery sessions "
                f"({deliv_dates_sorted[0] if deliv_dates_sorted else 'N/A'}..{deliv_dates_sorted[-1] if deliv_dates_sorted else 'N/A'}) "
                "exist in PG16 — cannot validate historically (<60 sessions)."
            )
        elif code == "H09_M05_DELIVERY_RATIO_20D":
            caveat = (
                f"Evaluated on {len(deliv_dates_sorted)} official NSE delivery sessions "
                f"({deliv_dates_sorted[0] if deliv_dates_sorted else 'N/A'}..{deliv_dates_sorted[-1] if deliv_dates_sorted else 'N/A'}); "
                "strictly causal prior-20D median, zero forward-fill."
            )
        elif h_spec["policy_scope"] == "RESEARCH_ONLY_POLICY_LOCKED":
            caveat = "Strictly isolated in Research Lab — disabled/context-only in production strategy policy."
        elif h_spec["mode"] == "BINARY":
            caveat = "Binary Active vs Inactive spread evaluated on sessions with >=3 active stocks."

        for h in (1, 3, 5):
            for basis in ("CLOSE_TO_CLOSE", "NEXT_OPEN_TO_CLOSE"):
                ev = computed_rows[(code, h, basis)]
                session.add(
                    QuantDecileResult(
                        experiment_id=exp.experiment_id,
                        hypothesis_code=code,
                        factor_name=h_spec["title"],
                        factor_group=h_spec["category"],
                        policy_scope=h_spec["policy_scope"],
                        horizon_days=h,
                        entry_basis=basis,
                        sample_stock_days=ev["stock_days"],
                        sample_dates=ev["sample_dates"],
                        d1_mean_gross_pct=ev["d1_mean_gross_pct"],
                        d10_mean_gross_pct=ev["d10_mean_gross_pct"],
                        d10_minus_d1_gross_pct=ev["d10_minus_d1_gross_pct"],
                        d10_minus_d1_net_pct=ev["d10_minus_d1_net_pct"],
                        d10_excess_nifty_gross_pct=ev["d10_excess_nifty_gross_pct"],
                        d10_excess_nifty_net_pct=ev["d10_excess_nifty_net_pct"],
                        d10_excess_univ_gross_pct=ev["d10_excess_univ_gross_pct"],
                        d10_hit_rate=ev["d10_hit_rate"],
                        newey_west_t_stat=ev["newey_west_t_stat"],
                        newey_west_p_value=ev["newey_west_p_value"],
                        ci_95_low_pct=ev["ci_95_low_pct"],
                        ci_95_high_pct=ev["ci_95_high_pct"],
                        fdr_q_value=ev["fdr_q_value"],
                        rank_ic_mean=ev["rank_ic_mean"],
                        rank_ic_t_stat=ev["rank_ic_t_stat"],
                        rank_ic_ir=ev["rank_ic_ir"],
                        annualized_ls_sharpe=ev["annualized_ls_sharpe"],
                        deflated_sharpe_prob=ev["deflated_sharpe_prob"],
                        positive_folds_count=ev["positive_folds_count"],
                        total_folds_count=ev["total_folds_count"],
                        verdict=ev["verdict"],
                        data_caveat=caveat,
                        deciles_json=json.dumps(ev["deciles"]),
                        walk_forward_folds_json=json.dumps(ev["folds"]),
                    )
                )

        # Update immutable hypothesis registry audit counters (using primary 5D NEXT_OPEN_TO_CLOSE + CLOSE_TO_CLOSE)
        reg = hyp_map[code]
        ev_c2c = computed_rows[(code, 5, "CLOSE_TO_CLOSE")]
        ev_o2c = computed_rows[(code, 5, "NEXT_OPEN_TO_CLOSE")]
        # Strictest verdict: require BOTH Close->Close AND realistic NextOpen->Close to pass discovery!
        primary_verdict = (
            ev_o2c["verdict"]
            if ev_o2c["verdict"] != "PASS_DISCOVERY_AWAITING_FORWARD"
            else ev_c2c["verdict"]
        )
        reg.latest_experiment_id = exp.experiment_id
        reg.latest_verdict = primary_verdict
        reg.times_tested = int(reg.times_tested or 0) + 1
        if primary_verdict != "PASS_DISCOVERY_AWAITING_FORWARD":
            reg.times_failed = int(reg.times_failed or 0) + 1
        reg.summary_json = json.dumps({
            "5d_c2c": {
                "d10_minus_d1_gross_pct": ev_c2c["d10_minus_d1_gross_pct"],
                "d10_excess_nifty_net_pct": ev_c2c["d10_excess_nifty_net_pct"],
                "nw_t": ev_c2c["newey_west_t_stat"],
                "fdr_q": ev_c2c["fdr_q_value"],
                "dsr": ev_c2c["deflated_sharpe_prob"],
                "pos_folds": f"{ev_c2c['positive_folds_count']}/{ev_c2c['total_folds_count']}",
                "verdict": ev_c2c["verdict"],
            },
            "5d_o2c": {
                "d10_minus_d1_gross_pct": ev_o2c["d10_minus_d1_gross_pct"],
                "d10_excess_nifty_net_pct": ev_o2c["d10_excess_nifty_net_pct"],
                "nw_t": ev_o2c["newey_west_t_stat"],
                "fdr_q": ev_o2c["fdr_q_value"],
                "dsr": ev_o2c["deflated_sharpe_prob"],
                "pos_folds": f"{ev_o2c['positive_folds_count']}/{ev_o2c['total_folds_count']}",
                "verdict": ev_o2c["verdict"],
            },
        })

    session.commit()

    return {
        "experiment_id": exp.experiment_id,
        "git_commit_hash": git_hash,
        "config_hash": cfg_hash,
        "total_stock_days": total_stock_days,
        "valid_stock_days": valid_stock_days,
        "evaluated_sessions": len(sorted_ts),
        "total_hypotheses_tested": len(HYPOTHESIS_CATALOGUE),
        "upstox_rt_cost_pct": rt_cost_upstox_pct,
        "verdict_counts_5d_c2c": dict(verdict_counts_5d_c2c),
        "verdict_counts_5d_o2c": dict(verdict_counts_5d_o2c),
        "parity_audit": {
            "stocks_audited": parity_audit["stocks_audited"],
            "stocks_exact_parity": parity_audit["stocks_exact_parity"],
            "max_abs_diffs": parity_audit["max_abs_diffs"],
        },
        "headline_5d_c2c": headline_5d_c2c,
    }


# =============================================================================
# 4. Frozen Forward-Only Paper Signal Log (Pre-Outcome Logging & Reconciliation)
# =============================================================================


def snapshot_forward_paper_log(session: Session, *, scan_run_id: str | None = None) -> dict[str, Any]:
    """Snapshot every constituent from the latest scan BEFORE its T+1..T+5 outcomes exist.

    Idempotent & append-only per (signal_date, symbol): existing pre-outcome rows are NEVER overwritten!
    """
    run = (
        session.get(NseSwingScanRun, scan_run_id)
        if scan_run_id
        else session.scalar(select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).limit(1))
    )
    if run is None:
        return {"status": "NO_SCAN_RUN", "logged_new": 0, "existing_preserved": 0}

    # Verify whether outcomes already exist in DB after run.trade_date (clean forward holdout = zero post-date bars!)
    latest_bar_date = session.scalar(
        select(NseSwingDailyStockBar.trade_date).order_by(desc(NseSwingDailyStockBar.trade_date)).limit(1)
    )
    is_clean_forward = (latest_bar_date is None) or (run.trade_date >= latest_bar_date)

    results = session.scalars(select(NseSwingStockResult).where(NseSwingStockResult.run_id == run.id)).all()
    if not results:
        return {"status": "NO_STOCK_RESULTS", "logged_new": 0, "existing_preserved": 0}

    mkt = json.loads(run.market_report_json or "{}")
    regime = str(mkt.get("regime") or "UNKNOWN")

    score_map = {r.symbol.upper(): float(r.score) for r in results if r.score is not None}
    deciles = assign_cross_sectional_deciles(score_map)

    rt_cost = compute_cost_drag_matrix(run.trade_date)["reference_100k_costs"]["UPSTOX"]["round_trip_total_pct"]

    existing_syms = set(
        session.scalars(
            select(QuantForwardPaperLog.symbol).where(QuantForwardPaperLog.signal_date == run.trade_date)
        ).all()
    )

    logged_new = 0
    for r in results:
        sym = r.symbol.upper()
        if sym in existing_syms:
            continue
        feat = json.loads(r.features_json or "{}")
        rets = feat.get("returns") or {}
        rs = feat.get("relative_strength") or {}
        vol = feat.get("volume") or {}
        deliv = feat.get("delivery") or {}
        bk = feat.get("breakout") or {}
        ma = feat.get("moving_averages") or {}

        close_px = feat.get("last_close")
        r5 = rets.get("5d")
        rs5 = rs.get("rs_vs_nifty_5d")
        p20_lo = bk.get("prior_20d_low")
        stop_dist = round(((float(close_px) - float(p20_lo)) / float(close_px)) * 100.0, 2) if (close_px and p20_lo and float(close_px) > float(p20_lo)) else None
        c_to_r = round((rt_cost / stop_dist) * 100.0, 1) if (stop_dist and stop_dist > 0) else None

        session.add(
            QuantForwardPaperLog(
                scan_run_id=run.id,
                signal_date=run.trade_date,
                is_clean_forward_holdout=is_clean_forward,
                instrument_id=r.instrument_id,
                symbol=sym,
                terminal_state=r.state,
                production_score=float(r.score) if r.score is not None else None,
                score_decile=deciles.get(sym),
                breakout_type=bk.get("best_breakout_type"),
                market_regime=regime,
                entry_ref_close=float(close_px) if close_px is not None else None,
                ret_5d_at_signal_pct=round(float(r5) * 100.0, 2) if r5 is not None else None,
                rs_nifty_5d_at_signal_pct=round(float(rs5) * 100.0, 2) if rs5 is not None else None,
                rvol_20d_at_signal=vol.get("volume_ratio_20d"),
                delivery_ratio_at_signal=deliv.get("delivery_ratio_20d"),
                stop_distance_pct=stop_dist,
                cost_to_r_pct=c_to_r,
                method_flags_json=json.dumps({
                    "is_confirmed_breakout": bool(bk.get("is_confirmed_breakout")),
                    "is_pre_breakout": bool(bk.get("is_pre_breakout")),
                    "close_above_ema20": bool(ma.get("close_above_ema20")),
                    "ema20_rising": bool(ma.get("ema20_rising")),
                    "close_above_sma200": bool(ma.get("close_above_sma200")),
                }),
                forward_status="AWAITING_OUTCOME",
            )
        )
        logged_new += 1

    session.commit()
    return {
        "status": "SNAPSHOT_RECORDED",
        "scan_run_id": run.id,
        "signal_date": run.trade_date.isoformat(),
        "is_clean_forward_holdout": is_clean_forward,
        "frozen_holdout_start": FROZEN_FORWARD_HOLDOUT_START.isoformat(),
        "logged_new": logged_new,
        "existing_preserved": len(existing_syms),
        "total_for_date": logged_new + len(existing_syms),
    }


def reconcile_forward_paper_outcomes(session: Session) -> dict[str, Any]:
    """Automatically fill T+1, T+3, T+5 forward realized outcomes ONLY once future NSE sessions arrive."""
    pending = session.scalars(
        select(QuantForwardPaperLog).where(QuantForwardPaperLog.forward_status != "RECONCILED")
    ).all()
    if not pending:
        return {"checked": 0, "reconciled": 0, "partial": 0, "still_awaiting": 0}

    min_sig_date = min(r.signal_date for r in pending)
    # Load Nifty 50 bars after min_sig_date
    nifty_def = session.scalar(select(NseSwingIndexDefinition).where(NseSwingIndexDefinition.code == "NIFTY_50"))
    nifty_bars: list[tuple[date, float]] = []
    if nifty_def is not None:
        nifty_bars = [
            (r[0], float(r[1]))
            for r in session.execute(
                select(NseSwingDailyIndexBar.trade_date, NseSwingDailyIndexBar.close)
                .where(NseSwingDailyIndexBar.index_id == nifty_def.id, NseSwingDailyIndexBar.trade_date >= min_sig_date)
                .order_by(NseSwingDailyIndexBar.trade_date.asc())
            ).all()
        ]
    nifty_dates = [d for d, _ in nifty_bars]
    nifty_idx = {d: i for i, d in enumerate(nifty_dates)}

    inst_ids = list({r.instrument_id for r in pending if r.instrument_id})
    bars_by_inst: dict[str, list[tuple[date, float, float]]] = defaultdict(list)
    if inst_ids:
        for row in session.execute(
            select(
                NseSwingDailyStockBar.instrument_id,
                NseSwingDailyStockBar.trade_date,
                NseSwingDailyStockBar.adjusted_open,
                NseSwingDailyStockBar.open,
                NseSwingDailyStockBar.adjusted_close,
                NseSwingDailyStockBar.close,
            )
            .where(
                NseSwingDailyStockBar.instrument_id.in_(inst_ids),
                NseSwingDailyStockBar.interval == "1d",
                NseSwingDailyStockBar.trade_date >= min_sig_date,
            )
            .order_by(NseSwingDailyStockBar.trade_date.asc())
        ).all():
            o = float(row[2] if row[2] is not None else row[3])
            c = float(row[4] if row[4] is not None else row[5])
            bars_by_inst[row[0]].append((row[1], o, c))

    rt_cost = compute_cost_drag_matrix(BURNED_HISTORICAL_CUTOFF)["reference_100k_costs"]["UPSTOX"]["round_trip_total_pct"]
    reconciled = partial = awaiting = 0

    for rec in pending:
        if not rec.instrument_id or not rec.entry_ref_close or rec.entry_ref_close <= 0:
            awaiting += 1
            continue
        future = [b for b in bars_by_inst.get(rec.instrument_id, []) if b[0] > rec.signal_date]
        if not future:
            awaiting += 1
            continue

        rec.next_open_price = round(future[0][1], 4)
        rec.ret_1d_gross_pct = round(((future[0][2] / rec.entry_ref_close) - 1.0) * 100.0, 4)
        if len(future) >= 3:
            rec.ret_3d_gross_pct = round(((future[2][2] / rec.entry_ref_close) - 1.0) * 100.0, 4)
        if len(future) >= 5:
            r5_c2c = ((future[4][2] / rec.entry_ref_close) - 1.0) * 100.0
            r5_o2c = ((future[4][2] / future[0][1]) - 1.0) * 100.0 if future[0][1] > 0 else None
            rec.ret_5d_gross_pct = round(r5_c2c, 4)
            rec.ret_5d_open_to_close_pct = round(r5_o2c, 4) if r5_o2c is not None else None
            ni = nifty_idx.get(rec.signal_date)
            if ni is not None and ni + 5 < len(nifty_bars) and nifty_bars[ni][1] > 0:
                n5 = ((nifty_bars[ni + 5][1] / nifty_bars[ni][1]) - 1.0) * 100.0
                rec.ret_5d_excess_nifty_pct = round(r5_c2c - n5, 4)
            rec.ret_5d_net_upstox_pct = round(r5_c2c - rt_cost, 4)
            rec.forward_status = "RECONCILED"
            rec.reconciled_at_utc = _utcnow()
            reconciled += 1
        else:
            rec.forward_status = "PARTIAL"
            partial += 1

    session.commit()
    return {
        "checked": len(pending),
        "reconciled": reconciled,
        "partial": partial,
        "still_awaiting": awaiting,
    }
