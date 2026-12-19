"""Permanent Versioned Feature Catalogue & Stage 1 Single-Signal Discovery Engine.

Registers 28 strictly causal, point-in-time features across 8 families, classified into:
- ALPHA_PREDICTOR (direct directional/ranking hypotheses)
- CONDITIONAL_FILTER (regime/eligibility gates that condition other signals)
- EXECUTION_RISK (liquidity/circuit/cost feasibility controls)

Every feature is tested standalone (never arbitrary weights!) across discovery dates with:
- Event-study forward returns (1D, 3D, 5D Core + 10D, 20D Sandbox) vs matched-regime baseline
- Capital-constrained next-open portfolio backtest under realistic Indian costs + 2x cost stress
- Empirical Evidence Card persisted permanently in `rf_feature_registry` & `rf_experiment_registry`.
"""
from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.quant_research.stats_math import benjamini_hochberg_fdr, newey_west_mean_tstat
from app.research_factory.backtest_engine import PortfolioSimConfig, run_event_driven_portfolio_backtest
from app.research_factory.cost_model import load_research_governance
from app.research_factory.data_layer import ResearchMarketPanel, SymbolSeries, load_research_market_panel
from app.research_factory.models import RfExperimentRegistry, RfFeatureRegistry
from app.research_factory.registry_service import (
    compute_experiment_config_hash,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
)


def _ema_series(vals: list[float], period: int) -> list[float]:
    if not vals:
        return []
    k = 2.0 / (period + 1.0)
    out = [vals[0]]
    for i in range(1, len(vals)):
        out.append(vals[i] * k + out[i - 1] * (1.0 - k))
    return out


def _rsi_series(closes: list[float], period: int) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    gains = [0.0] * n
    losses = [0.0] * n
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        if diff > 0:
            gains[i] = diff
        else:
            losses[i] = -diff
    avg_g = sum(gains[1 : period + 1]) / period
    avg_l = sum(losses[1 : period + 1]) / period
    out[period] = 100.0 if avg_l <= 1e-12 else 100.0 - (100.0 / (1.0 + avg_g / avg_l))
    for i in range(period + 1, n):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        out[i] = 100.0 if avg_l <= 1e-12 else 100.0 - (100.0 / (1.0 + avg_g / avg_l))
    return out


@dataclass(frozen=True)
class FeatureSpec:
    feature_code: str
    canonical_name: str
    family: str
    feature_role: str  # ALPHA_PREDICTOR | CONDITIONAL_FILTER | EXECUTION_RISK
    policy_lane: str   # CORE_5D_LONG_ONLY | SANDBOX_EXPERIMENTAL
    description: str
    economic_hypothesis: str
    formula_spec: str
    input_source: str
    pit_timestamp_rule: str
    lookback_sessions: int
    expected_direction: str
    default_horizon: int = 5
    version: str = "1.0.0"


FEATURE_CATALOG: tuple[FeatureSpec, ...] = (
    # --- A. Trend & Momentum ---
    FeatureSpec(
        "MOM_RET_5D", "5-Session Return Momentum", "TREND_MOMENTUM", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Trailing 5-session close-to-close return in top cross-sectional quintile.",
        "Hypothesis: Short-term momentum continuation (test empirically — Track A found negative/contrarian tendency on 5D).",
        "close[t]/close[t-5] - 1 > +4%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 5, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RET_20D", "20-Session Momentum Continuation", "TREND_MOMENTUM", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Strong 1-month return > +8% while closing above 20 EMA.",
        "Hypothesis: Intermediate 1-month price strength persists over next 5–10 sessions.",
        "close[t]/close[t-20] - 1 >= 8% and close[t] > ema20[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RET_60D_LEADER", "60-Session Trend Leader", "TREND_MOMENTUM", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Quarterly return >= +15% with intact 50 EMA trend.",
        "Hypothesis: Medium-term institutional trend leaders outperform over 10–20 sessions.",
        "close[t]/close[t-60] - 1 >= 15% and close[t] > ema50[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 60, "POSITIVE", 15,
    ),
    FeatureSpec(
        "MOM_12_1M_CLASSIC", "12-1 Month Jegadeesh-Titman Momentum", "TREND_MOMENTUM", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Classic 12-month return excluding the most recent 21 trading sessions.",
        "Hypothesis: Academic 12-1M cross-sectional momentum survives Indian delivery costs on 20D hold.",
        "close[t-21]/close[t-252] - 1 >= 25%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 252, "POSITIVE", 20,
    ),
    FeatureSpec(
        "TREND_EMA_STACK_20_50_200", "Bullish EMA Stack (20 > 50 > 200)", "TREND_MOMENTUM", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Price above aligned rising EMA20 > EMA50 > EMA200.",
        "Hypothesis: Structural uptrend alignment improves win-rate and filters falling knives.",
        "close > ema20 > ema50 > ema200", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "BRK_20D_HIGH_CLOSE", "20-Session High Breakout Close", "BREAKOUT_STRUCTURE", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Daily close clears prior 20-session highest high.",
        "Hypothesis: Fresh 20D range breakout initiates multi-session trend expansion.",
        "close[t] > max(high[t-20..t-1])", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "BRK_52W_HIGH_PROXIMITY", "Near 52-Week High (Within 3%)", "BREAKOUT_STRUCTURE", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Stock trading within 3% of its trailing 252-session high with rising 50 EMA.",
        "Hypothesis: George-Hwang 52-week high anchoring bias creates post-breakout drift.",
        "close[t] >= 0.97 * max(high[t-252..t]) and close[t] > ema50[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 252, "POSITIVE", 15,
    ),
    # --- B. Mean Reversion & Overreaction (Quarantined Sandbox) ---
    FeatureSpec(
        "MR_RSI2_BELOW_10", "Connors RSI(2) < 10 Oversold", "MEAN_REVERSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Extreme 2-period RSI exhaustion below 10.",
        "Hypothesis: Short-term panic liquidation snaps back over 3–5 sessions.",
        "RSI(close, 2) < 10", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 14, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MR_RSI2_BELOW_10_UPTREND", "Connors RSI(2) < 10 Above 200 EMA", "MEAN_REVERSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Extreme 2-period RSI < 10 strictly inside a long-term uptrend (Close > 200 EMA).",
        "Hypothesis: Dip-buying temporary panic in structural uptrends avoids falling-knife tail risk.",
        "RSI(close, 2) < 10 and close[t] > ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MR_3_RED_DAYS_UPTREND", "3+ Consecutive Down Sessions Above 200 EMA", "MEAN_REVERSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Three consecutive lower closes in an uptrending stock (cumulative drop >= 3%).",
        "Hypothesis: Multi-day pullback exhaustion rebounds once short-term sellers clear.",
        "c[t]<c[t-1]<c[t-2]<c[t-3] and (c[t]/c[t-3]-1)<=-3% and c[t]>ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MR_DROP_5PCT_FROM_20D_HIGH", "Threshold Dip: -5% Below 20D High", "MEAN_REVERSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Close pulled back >= 5% from trailing 20-session high (Reel/Book threshold trigger).",
        "Hypothesis: Mechanical -5% dip buying captures mean-reversion bounces (test honestly for falling-knife tail risk!).",
        "close[t] / max(high[t-19..t]) - 1 <= -5%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 10,
    ),
    FeatureSpec(
        "MR_DROP_8PCT_UPTREND", "Threshold Dip: -8% Below 20D High (>200 EMA)", "MEAN_REVERSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Deeper -8% pullback from 20D high gated strictly above 200 EMA.",
        "Hypothesis: Larger -8% dislocation provides enough gross rebound to overcome Indian delivery costs (~0.40%).",
        "close[t] / max(high[t-19..t]) - 1 <= -8% and close[t] > ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 10,
    ),
    FeatureSpec(
        "MR_IBS_LOW_REVERSAL", "Internal Bar Strength (IBS < 0.15)", "MEAN_REVERSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Close in the bottom 15% of today's high-low range on a down day above 200 EMA.",
        "Hypothesis: Closing-bell forced selling rebounds over the next 2–5 sessions.",
        "(close-low)/(high-low) < 0.15 and close < close[t-1] and close > ema200", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 3,
    ),
    # --- C. Range Compression & Squeeze (Percent-Based, Zero ATR) ---
    FeatureSpec(
        "COMP_5D_20D_RANGE", "5D / 20D Range Compression (< 0.45)", "COMPRESSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "5-session high-low % range compressed below 45% of trailing 20-session range (Track A #1 gross raw factor).",
        "Hypothesis: Tight price coiling precedes directional expansion; test across 5D & 15D horizons.",
        "range_pct(5d) / range_pct(20d) < 0.45 and close > ema50", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 10,
    ),
    FeatureSpec(
        "COMP_NR7_TIGHT_BAR", "NR7 Narrowest Range of 7 Sessions", "COMPRESSION", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Today's high-low % range is the narrowest of the last 7 sessions above 50 EMA.",
        "Hypothesis: Volatility contraction (pure %, zero ATR) sets up asymmetric expansion.",
        "bar_range_pct[t] == min(bar_range_pct[t-6..t]) and close > ema50", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 5,
    ),
    # --- D. Delivery & Institutional Volume ---
    FeatureSpec(
        "DELIV_RATIO_1_5X", "Delivery % Expansion >= 1.5x 20D Median", "DELIVERY_FLOW", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Official NSE delivery % >= 1.5x stock's own trailing 20-session median (Track B H09 t=+6.48 gross).",
        "Hypothesis: Institutional delivery absorption forecasts multi-week outperformance when hold horizon exceeds delivery friction.",
        "delivery_pct[t] >= 1.5 * median(delivery_pct[t-20..t-1]) and delivery_pct[t] >= 45%", "nse_swing_daily_delivery", "Published EOD; trade T+1 open", 20, "POSITIVE", 10,
    ),
    FeatureSpec(
        "DELIV_HIGH_ABS_65PCT", "High Absolute Delivery >= 65% + Up Close", "DELIVERY_FLOW", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Delivery percentage >= 65% on a positive close with volume expansion >= 1.2x.",
        "Hypothesis: High-conviction cash accumulation resists speculative intraday mean-reversion.",
        "delivery_pct[t] >= 65% and close[t] > close[t-1] and rvol20 >= 1.2", "nse_swing_daily_delivery", "Published EOD; trade T+1 open", 20, "POSITIVE", 10,
    ),
    FeatureSpec(
        "DELIV_STEALTH_ABSORPTION", "Stealth Delivery Absorption (Red Close + High Delivery)", "DELIVERY_FLOW", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Price drops >= 1.5% while delivery % jumps >= 1.4x 20D median and deliverable qty >= 1.5x.",
        "Hypothesis: Institutions quietly absorbing panic selling creates sharp 5–15D rebounds.",
        "ret_1d <= -1.5% and deliv_ratio >= 1.4 and deliv_qty_ratio >= 1.5", "nse_swing_daily_delivery", "Published EOD; trade T+1 open", 20, "POSITIVE", 10,
    ),
    FeatureSpec(
        "VOL_EXPANSION_2X_UP", "Volume Surge >= 2.0x 20D Median on Up Close", "VOLUME_ACTIVITY", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Traded volume >= 2x 20-day median with close in top 30% of daily range.",
        "Hypothesis: Strong volume expansion marks institutional demand (Track A found standalone 5D negative — test with filters).",
        "vol[t] >= 2.0 * med_vol20 and (close-low)/(high-low) >= 0.70 and close > close[t-1]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "VOL_DRYUP_IN_UPTREND", "Volume Dry-Up (< 0.6x 20D) Above 50 EMA", "VOLUME_ACTIVITY", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "Selling exhaustion marked by quiet volume < 60% of 20D median while holding above 50 EMA.",
        "Hypothesis: Low-volume consolidations above rising moving averages reduce overhead supply.",
        "vol[t] <= 0.60 * med_vol20 and close > ema50 and abs(ret_1d) <= 1.5%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 10,
    ),
    # --- E. Relative Strength ---
    FeatureSpec(
        "RS_NIFTY_20D_OUTPERF", "20D Relative Strength vs Nifty >= +5%", "RELATIVE_STRENGTH", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Stock outperformed Nifty 50 by >= +5% over trailing 20 sessions while holding above 20 EMA.",
        "Hypothesis: Persistent market-relative leaders attract momentum flows over 5–15 sessions.",
        "ret20_stock - ret20_nifty >= +5% and close > ema20", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 10,
    ),
    FeatureSpec(
        "RS_DOWN_MARKET_RESILIENCE", "Positive Return on Red Nifty Day (RS Resilience)", "RELATIVE_STRENGTH", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Stock closes >= +1.5% on a session when Nifty 50 drops <= -0.75%.",
        "Hypothesis: Relative strength during broad market selloffs signals institutional sponsorship.",
        "ret1_nifty <= -0.75% and ret1_stock >= +1.5%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    # --- F. Official Corporate Events (Zero-Lookahead reaction_session_date) ---
    FeatureSpec(
        "EV_PROMOTER_OPEN_MKT_BUY", "Official Promoter Open-Market Buying (H16)", "CORPORATE_EVENTS", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Official NSE/SAST promoter open-market purchase on PIT reaction session date.",
        "Hypothesis: Informed insider purchases signal undervaluation (Track C H16 gross +0.506%, t=2.82).",
        "reaction_session_date == T for PROMOTER_OPEN_MARKET_BUY", "stock_event_records", "Strictly aligned to reaction_session_date; trade T+1 open", 5, "POSITIVE", 15,
    ),
    FeatureSpec(
        "EV_PEAD_RESULTS_SURGE", "Post-Earnings Drift (Results + Up Close + RVol >= 1.8x)", "CORPORATE_EVENTS", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Official quarterly results reaction session closing >= +3% on >= 1.8x volume.",
        "Hypothesis: Post-Earnings Announcement Drift (PEAD) continues for 10–20 sessions after market-implied surprise.",
        "results_reaction_date == T and ret1 >= +3% and rvol20 >= 1.8", "stock_event_records", "Strictly aligned to reaction_session_date; trade T+1 open", 20, "POSITIVE", 15,
    ),
    FeatureSpec(
        "EV_POSITIVE_CATALYST_VOL", "Positive Catalyst (Order/Buyback/Upgrade) + Volume", "CORPORATE_EVENTS", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Verified positive corporate catalyst accompanied by positive close and volume >= 1.5x.",
        "Hypothesis: Material order wins/buybacks/upgrades induce multi-day institutional repricing.",
        "positive_catalyst_date == T and ret1 > 0 and rvol20 >= 1.5", "stock_event_records", "Strictly aligned to reaction_session_date; trade T+1 open", 20, "POSITIVE", 10,
    ),
    # --- G. Market Regime & Execution Filters ---
    FeatureSpec(
        "REGIME_BREADTH_STRONG_60", "Market Regime Gate: Universe Breadth >= 60%", "MARKET_REGIME", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Broad universe participation: >= 60% of eligible stocks above 20 EMA and Nifty > 20 EMA.",
        "Hypothesis: Long swing signals perform materially better when broad market participation is healthy.",
        "breadth_above_ema20[T] >= 0.60 and nifty_regime[T] == STRONG_UPTREND", "nse_swing_daily_index_bars", "Computed T close; applied T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "REGIME_BREADTH_WASHOUT_25", "Market Regime Gate: Oversold Breadth Washout (< 30%)", "MARKET_REGIME", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "Extreme market washout where < 30% of stocks sit above 20 EMA.",
        "Hypothesis: Broad market capitulation creates high-payoff mean-reversion windows for liquid leaders.",
        "breadth_above_ema20[T] <= 0.30", "nse_swing_daily_index_bars", "Computed T close; applied T+1 open", 20, "POSITIVE", 10,
    ),
    FeatureSpec(
        "EXEC_LIQUIDITY_AND_NO_BAD_EVENT", "Execution & Risk Shield: ADV >= Rs 5Cr + No Negative Event", "EXECUTION_RISK", "EXECUTION_RISK", "CORE_5D_LONG_ONLY",
        "Liquidity >= Rs 5Cr 20D median turnover, non-circuit day, zero negative corporate event in trailing 5 sessions.",
        "Hypothesis: Eliminates unexecutable circuit traps and adverse-news falling knives.",
        "adv20_inr >= 5Cr and not is_circuit and no negative_event in [T-4..T]", "nse_swing_daily_stock_bars", "Strictly causal T close", 20, "POSITIVE", 5,
    ),
)


def seed_feature_registry(session: Session) -> list[RfFeatureRegistry]:
    """Idempotently register all permanent versioned features in `rf_feature_registry`."""
    existing = {
        (r.feature_code, r.version): r
        for r in session.scalars(select(RfFeatureRegistry)).all()
    }
    out: list[RfFeatureRegistry] = []
    for spec in FEATURE_CATALOG:
        key = (spec.feature_code, spec.version)
        if key in existing:
            out.append(existing[key])
            continue
        rec = RfFeatureRegistry(
            feature_code=spec.feature_code,
            version=spec.version,
            canonical_name=spec.canonical_name,
            family=spec.family,
            feature_role=spec.feature_role,
            policy_lane=spec.policy_lane,
            description=spec.description,
            economic_hypothesis=spec.economic_hypothesis,
            formula_spec=spec.formula_spec,
            input_source=spec.input_source,
            pit_timestamp_rule=spec.pit_timestamp_rule,
            lookback_sessions=spec.lookback_sessions,
            expected_direction=spec.expected_direction,
        )
        session.add(rec)
        out.append(rec)
    session.flush()
    return out


class PrecomputedIndicators:
    """Fast strictly-causal indicator cache over ResearchMarketPanel (computed once per batch!)."""

    def __init__(self, panel: ResearchMarketPanel) -> None:
        self.panel = panel
        self.ema5: dict[str, list[float]] = {}
        self.ema20: dict[str, list[float]] = {}
        self.ema50: dict[str, list[float]] = {}
        self.ema200: dict[str, list[float]] = {}
        self.rsi2: dict[str, list[float | None]] = {}
        self.med_deliv20: dict[str, list[float | None]] = {}
        self.med_dqty20: dict[str, list[float | None]] = {}
        self.nifty_ret1: dict[date, float] = {}
        self.nifty_ret20: dict[date, float] = {}

        # Nifty returns
        nd = [d for d in panel.trading_dates if d in panel.nifty_close and panel.nifty_close[d] > 0]
        for i, d in enumerate(nd):
            if i >= 1:
                self.nifty_ret1[d] = (panel.nifty_close[d] / panel.nifty_close[nd[i - 1]]) - 1.0
            if i >= 20:
                self.nifty_ret20[d] = (panel.nifty_close[d] / panel.nifty_close[nd[i - 20]]) - 1.0

        for sym, ser in panel.symbols.items():
            self.ema5[sym] = _ema_series(ser.close, 5)
            self.ema20[sym] = _ema_series(ser.close, 20)
            self.ema50[sym] = _ema_series(ser.close, 50)
            self.ema200[sym] = _ema_series(ser.close, 200)
            self.rsi2[sym] = _rsi_series(ser.close, 2)

            # Rolling strictly-prior 20D median delivery % and delivery qty (window [i-20 .. i-1])
            n = len(ser.dates)
            md_pct: list[float | None] = [None] * n
            md_qty: list[float | None] = [None] * n
            for i in range(10, n):
                lo_i = max(0, i - 20)
                w_p = [x for x in ser.delivery_pct[lo_i:i] if x is not None and x > 0]
                if len(w_p) >= 5:
                    md_pct[i] = statistics.median(w_p)
                w_q = [float(x) for x in ser.delivery_qty[lo_i:i] if x is not None and x > 0]
                if len(w_q) >= 5:
                    md_qty[i] = statistics.median(w_q)
            self.med_deliv20[sym] = md_pct
            self.med_dqty20[sym] = md_qty


def generate_feature_signals(
    ind: PrecomputedIndicators,
    feature_code: str,
    *,
    start_date: date,
    end_date: date,
) -> dict[date, list[tuple[str, float]]]:
    """Evaluate a single registered feature across every symbol & session strictly on close of day T."""
    panel = ind.panel
    signals: dict[date, list[tuple[str, float]]] = {}

    for sym, ser in panel.symbols.items():
        n = len(ser.dates)
        e20 = ind.ema20[sym]
        e50 = ind.ema50[sym]
        e200 = ind.ema200[sym]
        rsi2 = ind.rsi2[sym]
        md20 = ind.med_deliv20[sym]
        mq20 = ind.med_dqty20[sym]

        for i in range(21, n):
            td = ser.dates[i]
            if td < start_date or td > end_date:
                continue
            cl = ser.close[i]
            hi = ser.high[i]
            lo = ser.low[i]
            prev_cl = ser.close[i - 1]
            if cl <= 0 or prev_cl <= 0:
                continue
            ret1 = (cl / prev_cl) - 1.0
            rvol = (ser.volume[i] / ser.adv20_vol[i - 1]) if ser.adv20_vol[i - 1] > 0 else 0.0
            fired = False
            score = 0.0

            if feature_code == "MOM_RET_5D":
                r5 = (cl / ser.close[i - 5]) - 1.0
                if r5 >= 0.04:
                    fired, score = True, r5 * 100.0
            elif feature_code == "MOM_RET_20D":
                r20 = (cl / ser.close[i - 20]) - 1.0
                if r20 >= 0.08 and cl > e20[i]:
                    fired, score = True, r20 * 100.0
            elif feature_code == "MOM_RET_60D_LEADER":
                if i >= 60 and ser.close[i - 60] > 0:
                    r60 = (cl / ser.close[i - 60]) - 1.0
                    if r60 >= 0.15 and cl > e50[i]:
                        fired, score = True, r60 * 100.0
            elif feature_code == "MOM_12_1M_CLASSIC":
                if i >= 252 and ser.close[i - 252] > 0:
                    m121 = (ser.close[i - 21] / ser.close[i - 252]) - 1.0
                    if m121 >= 0.25 and cl > e50[i]:
                        fired, score = True, m121 * 100.0
            elif feature_code == "TREND_EMA_STACK_20_50_200":
                if i >= 120 and cl > e20[i] > e50[i] > e200[i]:
                    fired, score = True, ((cl / e200[i]) - 1.0) * 100.0
            elif feature_code == "BRK_20D_HIGH_CLOSE":
                p20h = max(ser.high[i - 20 : i])
                if cl > p20h and ser.close[i - 1] <= p20h:
                    fired, score = True, ((cl / p20h) - 1.0) * 100.0 + rvol
            elif feature_code == "BRK_52W_HIGH_PROXIMITY":
                if i >= 200:
                    h52 = max(ser.high[max(0, i - 252) : i + 1])
                    if h52 > 0 and cl >= 0.97 * h52 and cl > e50[i]:
                        fired, score = True, (cl / h52) * 100.0
            elif feature_code == "MR_RSI2_BELOW_10":
                r = rsi2[i]
                if r is not None and r < 10.0:
                    fired, score = True, 10.0 - r
            elif feature_code == "MR_RSI2_BELOW_10_UPTREND":
                r = rsi2[i]
                if r is not None and r < 10.0 and i >= 100 and cl > e200[i]:
                    fired, score = True, 10.0 - r
            elif feature_code == "MR_3_RED_DAYS_UPTREND":
                if i >= 100 and cl > e200[i] and cl < ser.close[i - 1] < ser.close[i - 2] < ser.close[i - 3]:
                    drop3 = ((cl / ser.close[i - 3]) - 1.0) * 100.0
                    if drop3 <= -3.0:
                        fired, score = True, -drop3
            elif feature_code == "MR_DROP_5PCT_FROM_20D_HIGH":
                h20 = max(ser.high[i - 19 : i + 1])
                drop = ((cl / h20) - 1.0) * 100.0 if h20 > 0 else 0.0
                if drop <= -5.0:
                    fired, score = True, -drop
            elif feature_code == "MR_DROP_8PCT_UPTREND":
                if i >= 100 and cl > e200[i]:
                    h20 = max(ser.high[i - 19 : i + 1])
                    drop = ((cl / h20) - 1.0) * 100.0 if h20 > 0 else 0.0
                    if drop <= -8.0:
                        fired, score = True, -drop
            elif feature_code == "MR_IBS_LOW_REVERSAL":
                rng = hi - lo
                if i >= 100 and cl > e200[i] and rng > 0 and ret1 < 0:
                    ibs = (cl - lo) / rng
                    if ibs < 0.15:
                        fired, score = True, 1.0 - ibs
            elif feature_code == "COMP_5D_20D_RANGE":
                r5_pct = (max(ser.high[i - 4 : i + 1]) - min(ser.low[i - 4 : i + 1])) / cl
                r20_pct = (max(ser.high[i - 19 : i + 1]) - min(ser.low[i - 19 : i + 1])) / cl
                if r20_pct > 0.04 and (r5_pct / r20_pct) < 0.45 and cl > e50[i]:
                    fired, score = True, 1.0 - (r5_pct / r20_pct)
            elif feature_code == "COMP_NR7_TIGHT_BAR":
                if i >= 50 and cl > e50[i]:
                    rngs = [(ser.high[k] - ser.low[k]) / max(0.01, ser.close[k]) for k in range(i - 6, i + 1)]
                    if rngs[-1] > 0 and rngs[-1] <= min(rngs):
                        fired, score = True, 1.0 / (rngs[-1] + 0.01)
            elif feature_code == "DELIV_RATIO_1_5X":
                dp = ser.delivery_pct[i]
                mp = md20[i]
                if dp is not None and mp is not None and mp > 0 and dp >= 45.0 and (dp / mp) >= 1.5:
                    fired, score = True, dp / mp
            elif feature_code == "DELIV_HIGH_ABS_65PCT":
                dp = ser.delivery_pct[i]
                if dp is not None and dp >= 65.0 and ret1 > 0 and rvol >= 1.2:
                    fired, score = True, dp + rvol * 5.0
            elif feature_code == "DELIV_STEALTH_ABSORPTION":
                dp = ser.delivery_pct[i]
                dq = ser.delivery_qty[i]
                mp = md20[i]
                mq = mq20[i]
                if (
                    ret1 <= -0.015
                    and dp is not None
                    and mp is not None
                    and mp > 0
                    and dq is not None
                    and mq is not None
                    and mq > 0
                    and (dp / mp) >= 1.4
                    and (dq / mq) >= 1.5
                ):
                    fired, score = True, (dp / mp) + (dq / mq)
            elif feature_code == "VOL_EXPANSION_2X_UP":
                rng = hi - lo
                if rvol >= 2.0 and ret1 > 0 and rng > 0 and ((cl - lo) / rng) >= 0.70:
                    fired, score = True, rvol
            elif feature_code == "VOL_DRYUP_IN_UPTREND":
                if i >= 50 and cl > e50[i] and 0 < rvol <= 0.60 and abs(ret1) <= 0.015:
                    fired, score = True, 1.0 - rvol
            elif feature_code == "RS_NIFTY_20D_OUTPERF":
                nr20 = ind.nifty_ret20.get(td)
                if nr20 is not None:
                    r20 = (cl / ser.close[i - 20]) - 1.0
                    rs = r20 - nr20
                    if rs >= 0.05 and cl > e20[i]:
                        fired, score = True, rs * 100.0
            elif feature_code == "RS_DOWN_MARKET_RESILIENCE":
                nr1 = ind.nifty_ret1.get(td)
                if nr1 is not None and nr1 <= -0.0075 and ret1 >= 0.015:
                    fired, score = True, (ret1 - nr1) * 100.0
            elif feature_code == "EV_PROMOTER_OPEN_MKT_BUY":
                if td in ser.promoter_buy_dates:
                    fired, score = True, 10.0 + rvol
            elif feature_code == "EV_PEAD_RESULTS_SURGE":
                if td in ser.results_dates and ret1 >= 0.03 and rvol >= 1.8:
                    fired, score = True, ret1 * 100.0 + rvol
            elif feature_code == "EV_POSITIVE_CATALYST_VOL":
                if td in ser.positive_catalyst_dates and ret1 > 0 and rvol >= 1.5:
                    fired, score = True, ret1 * 100.0 + rvol
            elif feature_code == "REGIME_BREADTH_STRONG_60":
                if panel.breadth_above_ema20.get(td, 0.0) >= 0.60 and panel.nifty_regime.get(td) == "STRONG_UPTREND":
                    r20 = (cl / ser.close[i - 20]) - 1.0
                    if cl > e20[i] and r20 > 0:
                        fired, score = True, r20 * 100.0
            elif feature_code == "REGIME_BREADTH_WASHOUT_25":
                if panel.breadth_above_ema20.get(td, 1.0) <= 0.30 and cl > e200[i] if i >= 100 else False:
                    r5 = (cl / ser.close[i - 5]) - 1.0
                    fired, score = True, -r5 * 100.0
            elif feature_code == "EXEC_LIQUIDITY_AND_NO_BAD_EVENT":
                if ser.adv20_inr[i] >= 50_000_000.0 and not ser.is_circuit_day[i] and td not in ser.negative_event_dates:
                    r20 = (cl / ser.close[i - 20]) - 1.0
                    if cl > e50[i] and r20 > 0.02:
                        fired, score = True, r20 * 100.0

            if fired:
                signals.setdefault(td, []).append((sym, score))
    return signals


def compute_multi_horizon_event_study(
    panel: ResearchMarketPanel,
    signals_by_date: dict[date, list[tuple[str, float]]],
    *,
    horizons: tuple[int, ...] = (1, 3, 5, 10, 20),
) -> dict[str, Any]:
    """Stage 1 single-signal next-open event study vs matched-date universe baseline across horizons."""
    # Precompute unconditional next-open-to-close return per date & horizon across all symbols
    date_baselines: dict[tuple[date, int], float] = {}
    all_sig_dates = sorted(signals_by_date.keys())
    for td in all_sig_dates:
        for h in horizons:
            rets: list[float] = []
            for ser in panel.symbols.values():
                idx = ser.date_to_idx.get(td)
                if idx is None or idx + 1 + h >= len(ser.dates):
                    continue
                p_in = ser.open[idx + 1]
                p_out = ser.close[idx + h]
                if p_in > 0 and p_out > 0:
                    rets.append(((p_out / p_in) - 1.0) * 100.0)
            if rets:
                date_baselines[(td, h)] = statistics.mean(rets)

    by_horizon: dict[str, Any] = {}
    for h in horizons:
        daily_raw: list[float] = []
        daily_excess: list[float] = []
        obs_cnt = 0
        for td in all_sig_dates:
            base = date_baselines.get((td, h))
            if base is None:
                continue
            day_rets: list[float] = []
            for sym, _sc in signals_by_date[td]:
                ser = panel.symbols.get(sym)
                if ser is None:
                    continue
                idx = ser.date_to_idx.get(td)
                if idx is None or idx + 1 + h >= len(ser.dates):
                    continue
                p_in = ser.open[idx + 1]
                p_out = ser.close[idx + h]
                if p_in > 0 and p_out > 0:
                    day_rets.append(((p_out / p_in) - 1.0) * 100.0)
            if day_rets:
                obs_cnt += len(day_rets)
                mu = statistics.mean(day_rets)
                daily_raw.append(mu)
                daily_excess.append(mu - base)
        nw = newey_west_mean_tstat(daily_excess, max_lag=max(1, min(10, h)))
        by_horizon[f"{h}D"] = {
            "horizon_sessions": h,
            "signal_events": obs_cnt,
            "active_dates": len(daily_excess),
            "mean_gross_pct": round(statistics.mean(daily_raw), 4) if daily_raw else None,
            "mean_excess_vs_matched_baseline_pct": nw["mean"],
            "newey_west_t": nw["t_stat"],
            "newey_west_p": nw["p_value"],
        }
    return by_horizon


def _classify_empirical_feature(metrics: dict[str, Any], event_study: dict[str, Any], default_h: int) -> str:
    n_trades = int(metrics.get("total_trades") or 0)
    if n_trades < 30:
        return "INSUFFICIENT_DATA"
    gross = float(metrics.get("gross_expectancy_pct") or 0.0)
    net = float(metrics.get("net_expectancy_pct") or 0.0)
    nw_t = float(metrics.get("newey_west_t") or 0.0)
    oos_r = metrics.get("oos_to_is_ratio")
    ev_h = event_study.get(f"{default_h}D") or {}
    ev_exc = float(ev_h.get("mean_excess_vs_matched_baseline_pct") or 0.0)

    if net >= 0.30 and nw_t >= 2.5 and (oos_r is not None and oos_r >= 0.60):
        return "REPLICATED_OUT_OF_SAMPLE"
    if gross >= 0.25 and net <= 0.05:
        return "GROSS_EDGE_KILLED_BY_COSTS"
    if ev_exc >= 0.15 and nw_t >= 1.5:
        return "STRONG_GROSS_SIGNAL"
    if net > 0.0 and nw_t >= 1.0:
        return "WEAK_POSITIVE_INFORMATION"
    if gross < -0.15 and nw_t <= -1.5:
        return "WEAK_NEGATIVE_INFORMATION"
    # Check regime dependence
    reg = metrics.get("regime_breakdown") or {}
    if reg:
        reg_exps = [v.get("net_expectancy_pct", 0.0) for v in reg.values() if v.get("trades", 0) >= 15]
        if reg_exps and max(reg_exps) > 0.35 and min(reg_exps) < -0.35:
            return "REGIME_DEPENDENT"
    return "NO_PREDICTIVE_INFORMATION"


def run_stage1_single_signal_batch(
    session: Session,
    *,
    feature_codes: list[str] | None = None,
    broker_profile: str = "ZERODHA",
    horizon_override: int | None = None,
    panel: ResearchMarketPanel | None = None,
) -> dict[str, Any]:
    """Execute Stage 1 standalone tests across registered features (discovery window ONLY, never sealed holdout)."""
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    seed_feature_registry(session)

    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    mkt = panel or load_research_market_panel(session, start_date=disc_start, end_date=disc_end)
    ind = PrecomputedIndicators(mkt)
    span_years = round(((disc_end - disc_start).days / 365.25), 2)

    specs = [s for s in FEATURE_CATALOG if feature_codes is None or s.feature_code in set(feature_codes)]
    batch_rows: list[dict[str, Any]] = []
    p_items: list[tuple[str, float | None]] = []

    for spec in specs:
        hold_d = int(horizon_override or spec.default_horizon)
        lane = "CORE_5D_LONG_ONLY" if (hold_d <= 5 and spec.policy_lane == "CORE_5D_LONG_ONLY") else "SANDBOX_EXPERIMENTAL"
        cfg_dict = {
            "kind": "STAGE1_SINGLE_SIGNAL",
            "feature_code": spec.feature_code,
            "feature_version": spec.version,
            "hold_sessions": hold_d,
            "broker_profile": broker_profile.upper(),
            "settlement_mode": "CNC_DELIVERY",
            "cost_model_version": gov.cost_model_version,
            "dataset_version": mkt.dataset_version,
            "start_date": disc_start.isoformat(),
            "end_date": disc_end.isoformat(),
        }
        chash = compute_experiment_config_hash(cfg_dict)
        existing = session.scalar(select(RfExperimentRegistry).where(RfExperimentRegistry.config_hash == chash))
        if existing is not None:
            p_items.append((existing.experiment_id, existing.newey_west_p))
            batch_rows.append({
                "feature_code": spec.feature_code,
                "canonical_name": spec.canonical_name,
                "family": spec.family,
                "feature_role": spec.feature_role,
                "policy_lane": existing.policy_lane,
                "experiment_id": existing.experiment_id,
                "deduplicated_cached": True,
                "gate_verdict": existing.gate_verdict,
                "total_trades": existing.total_trades,
                "win_rate_pct": existing.win_rate_pct,
                "gross_expectancy_pct": existing.gross_expectancy_pct,
                "net_expectancy_pct": existing.net_expectancy_pct,
                "cost_2x_expectancy_pct": existing.cost_2x_expectancy_pct,
                "newey_west_t": existing.newey_west_t,
                "dsr_prob": existing.dsr_prob,
                "max_drawdown_pct": existing.max_drawdown_pct,
            })
            continue

        sigs = generate_feature_signals(ind, spec.feature_code, start_date=disc_start, end_date=disc_end)
        ev_study = compute_multi_horizon_event_study(mkt, sigs, horizons=(1, 3, 5, 10, 20))

        sim_cfg = PortfolioSimConfig(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.25,
            max_positions=5,
            max_position_pct=0.15,
            max_sector_pct=0.40,
            max_hold_sessions=hold_d,
            broker_profile=broker_profile.upper(),
            settlement_mode="CNC_DELIVERY",
            enforce_pit_membership=False,  # active union discovery; explicitly tagged SURVIVORSHIP_UPPER_BOUND below!
            start_date=disc_start,
            end_date=disc_end,
        )
        base_res = run_event_driven_portfolio_backtest(
            mkt, sigs, sim_cfg, total_trials_for_dsr=ledger.total_trials_count + 1
        )
        # Mandatory Cost x2 & Slippage x2 stress test!
        stress_cfg = PortfolioSimConfig(**{**sim_cfg.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})
        stress_res = run_event_driven_portfolio_backtest(mkt, sigs, stress_cfg)

        metrics = dict(base_res["metrics"])
        metrics["cost_2x_expectancy_pct"] = stress_res["metrics"]["net_expectancy_pct"]
        metrics["cost_2x_total_return_pct"] = stress_res["metrics"]["total_return_net_pct"]
        metrics["event_study"] = ev_study
        metrics["regime_breakdown"] = base_res["regime_breakdown"]

        # Preliminary BH-FDR updated across batch right after loop
        gate_eval = evaluate_locked_pass_gates(
            metrics,
            total_trials=ledger.total_trials_count + 1,
            settlement_mode="CNC_DELIVERY",
            history_years=span_years,
        )
        emp_status = _classify_empirical_feature(metrics, ev_study, hold_d)
        surv_flag = "SURVIVORSHIP_UPPER_BOUND"

        skeptic = {
            "auditor": "RF_AUTOMATED_SKEPTIC_V1",
            "survivorship_warning": "11 historical removed members lack OHLCV; treat dip/reversion alpha as upper bound.",
            "history_power_warning": f"{span_years}y span -> limited power on horizons >= 15D.",
            "verdict": "APPROVED" if gate_eval["all_passed"] else "REJECTED",
            "failed_gates": [c["gate"] for c in gate_eval["checks"] if not c["passed"]],
        }

        rec = persist_experiment_run(
            session,
            config_hash=chash,
            experiment_kind="STAGE1_SINGLE_SIGNAL",
            strategy_family=spec.family,
            title=f"[S1] {spec.canonical_name} ({hold_d}D {broker_profile.upper()})",
            hypothesis_text=spec.economic_hypothesis,
            economic_rationale=spec.description,
            policy_lane=lane,
            source_origin="LIBRARY",
            dataset_version=mkt.dataset_version,
            cost_model_version=gov.cost_model_version,
            broker_profile=broker_profile.upper(),
            settlement_mode="CNC_DELIVERY",
            universe_mode="ACTIVE_UNION",
            survivorship_flag=surv_flag,
            start_date=disc_start,
            end_date=disc_end,
            uses_sealed_holdout=False,
            config_dict=cfg_dict,
            metrics=metrics,
            cost_decomposition=base_res["cost_decomposition"],
            regime_breakdown=base_res["regime_breakdown"],
            gate_eval=gate_eval,
            skeptic_audit=skeptic,
            trades=base_res["trades"][:250],
            equity_curve=base_res["equity_curve"],
        )

        # Update Feature Evidence Card permanently
        f_row = session.scalar(
            select(RfFeatureRegistry).where(
                RfFeatureRegistry.feature_code == spec.feature_code,
                RfFeatureRegistry.version == spec.version,
            )
        )
        if f_row is not None:
            f_row.empirical_status = emp_status
            f_row.evidence_card_json = json.dumps({
                "latest_experiment_id": rec.experiment_id,
                "hold_sessions": hold_d,
                "broker_profile": broker_profile.upper(),
                "total_trades": metrics["total_trades"],
                "win_rate_pct": metrics["win_rate_pct"],
                "avg_win_pct": metrics["avg_win_pct"],
                "avg_loss_pct": metrics["avg_loss_pct"],
                "gross_expectancy_pct": metrics["gross_expectancy_pct"],
                "net_expectancy_pct": metrics["net_expectancy_pct"],
                "cost_2x_expectancy_pct": metrics["cost_2x_expectancy_pct"],
                "net_profit_factor": metrics["net_profit_factor"],
                "max_drawdown_pct": metrics["max_drawdown_pct"],
                "newey_west_t": metrics["newey_west_t"],
                "dsr_prob": metrics["dsr_prob"],
                "oos_to_is_ratio": metrics["oos_to_is_ratio"],
                "event_study": ev_study,
                "regime_breakdown": base_res["regime_breakdown"],
                "survivorship_flag": surv_flag,
                "conclusion": emp_status,
            })

        p_items.append((rec.experiment_id, rec.newey_west_p))
        batch_rows.append({
            "feature_code": spec.feature_code,
            "canonical_name": spec.canonical_name,
            "family": spec.family,
            "feature_role": spec.feature_role,
            "policy_lane": lane,
            "empirical_status": emp_status,
            "experiment_id": rec.experiment_id,
            "deduplicated_cached": False,
            "gate_verdict": rec.gate_verdict,
            "total_trades": rec.total_trades,
            "win_rate_pct": rec.win_rate_pct,
            "gross_expectancy_pct": rec.gross_expectancy_pct,
            "net_expectancy_pct": rec.net_expectancy_pct,
            "cost_2x_expectancy_pct": rec.cost_2x_expectancy_pct,
            "newey_west_t": rec.newey_west_t,
            "dsr_prob": rec.dsr_prob,
            "max_drawdown_pct": rec.max_drawdown_pct,
        })

    # Apply BH-FDR across batch and write back q-values cleanly
    q_map = benjamini_hochberg_fdr(p_items)
    for exp_id, qv in q_map.items():
        if qv is not None:
            er = session.get(RfExperimentRegistry, exp_id)
            if er is not None and er.bh_fdr_q is None:
                er.bh_fdr_q = qv
    session.flush()

    batch_rows.sort(key=lambda r: float(r.get("net_expectancy_pct") if r.get("net_expectancy_pct") is not None else -999.0), reverse=True)
    return {
        "batch_count": len(batch_rows),
        "global_total_trials": ledger.total_trials_count,
        "dataset_version": mkt.dataset_version,
        "broker_profile": broker_profile.upper(),
        "discovery_window": [disc_start.isoformat(), disc_end.isoformat()],
        "rows": batch_rows,
    }
