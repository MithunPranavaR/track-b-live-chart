"""Permanent Versioned Swing Feature Catalogue (46 Features, Families A–O) & Stage 1 1–5D Discovery Engine.

ABSOLUTE SCOPE LOCK (`SWING_CNC_1_TO_5_SESSIONS`):
- Longer historical lookbacks (10D, 20D, 60D, 12-1M, 200 EMA, 52W High) are permitted as PREDICTORS.
- Forward return studies and simulated holding periods are STRICTLY restricted to 1, 2, 3, 4, or 5 NSE sessions
  under exact Indian CNC Delivery charges (NEVER MIS, NEVER >5D positional holds).
- Every executable feature is benchmarked against matched-horizon random-entry CNC placebo returns
  (`excess_vs_placebo_gross_pct` and `excess_vs_placebo_net_pct`).
- Features whose historical feeds are unavailable (India VIX, FII/DII Cash, PIT Fundamentals, multi-year Stock F&O)
  are explicitly registered with honest `DATA_UNAVAILABLE_*` status — ZERO fabricated values.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.quant_research.stats_math import benjamini_hochberg_fdr, newey_west_mean_tstat
from app.research_factory.backtest_engine import PortfolioSimConfig, run_event_driven_portfolio_backtest
from app.research_factory.cost_model import (
    SWING_CANONICAL_PROFILE,
    SWING_SUPPORTED_HORIZONS,
    enforce_swing_scope_lock,
    load_research_governance,
)
from app.research_factory.data_layer import ResearchMarketPanel, load_research_market_panel
from app.research_factory.models import RfExperimentRegistry, RfFeatureRegistry
from app.research_factory.registry_service import (
    compute_experiment_config_hash,
    compute_or_get_placebo_benchmarks,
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


def _sma_series(vals: list[float], period: int) -> list[float | None]:
    n = len(vals)
    out: list[float | None] = [None] * n
    if n < period:
        return out
    acc = sum(vals[:period])
    out[period - 1] = acc / period
    for i in range(period, n):
        acc += vals[i] - vals[i - period]
        out[i] = acc / period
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


def _obv_series(closes: list[float], volumes: list[int]) -> list[float]:
    if not closes:
        return []
    out = [0.0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            out.append(out[-1] + float(volumes[i]))
        elif closes[i] < closes[i - 1]:
            out.append(out[-1] - float(volumes[i]))
        else:
            out.append(out[-1])
    return out


@dataclass(frozen=True)
class FeatureSpec:
    feature_code: str
    canonical_name: str
    family: str
    charter_group: str  # A..O
    feature_role: str   # ALPHA_PREDICTOR | CONDITIONAL_FILTER | EXECUTION_RISK
    policy_lane: str    # CORE_5D_LONG_ONLY | SANDBOX_EXPERIMENTAL
    description: str
    economic_hypothesis: str
    formula_spec: str
    input_source: str
    pit_timestamp_rule: str
    lookback_sessions: int
    expected_direction: str
    default_horizon: int = 5  # STRICTLY 1..5 NSE sessions!
    data_status: str = "EXECUTABLE"  # EXECUTABLE | DATA_UNAVAILABLE_PENDING_BACKFILL | EXECUTION_SUBSYSTEM_PARTIAL
    version: str = "1.0.0"


FEATURE_CATALOG: tuple[FeatureSpec, ...] = (
    # --- A. Price Returns (Short & Long Lookbacks Predicting 1–5D Swing Returns) ---
    FeatureSpec(
        "RET_1D_SHARP_DROP_3PCT", "1D Sharp Pullback <= -3% (>200 EMA)", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Single-session drop <= -3% inside a structural uptrend (Close > 200 EMA).",
        "Hypothesis: One-day overreaction in uptrending stocks mean-reverts over 1–5 sessions.",
        "ret_1d <= -3% and close[t] > ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 3,
    ),
    FeatureSpec(
        "RET_2D_PULLBACK", "2-Session Pullback <= -4% (>50 EMA)", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Two-session cumulative pullback <= -4% while holding above 50 EMA.",
        "Hypothesis: Short 2-day shakeout in trend stocks rebounds within 3–5 sessions.",
        "close[t]/close[t-2] - 1 <= -4% and close[t] > ema50[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 4,
    ),
    FeatureSpec(
        "MR_3_RED_DAYS_UPTREND", "3+ Consecutive Down Sessions Above 200 EMA", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Three consecutive lower closes in an uptrending stock (cumulative drop >= 3%).",
        "Hypothesis: Multi-day pullback exhaustion rebounds within 3–5 sessions.",
        "c[t]<c[t-1]<c[t-2]<c[t-3] and (c[t]/c[t-3]-1)<=-3% and c[t]>ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RET_5D", "5-Session Return Momentum (5D Swing)", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Trailing 5-session close-to-close return >= +4%.",
        "Hypothesis: Test short-term continuation vs reversal over next 1–5 sessions.",
        "close[t]/close[t-5] - 1 >= +4%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 5, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RET_10D_LOOKBACK", "10-Session Momentum Predictor -> 5D Hold", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "2-week trailing return >= +6% above 20 EMA predicting next 5-session swing.",
        "Hypothesis: Bi-weekly price strength carries into the next 5 trading sessions.",
        "close[t]/close[t-10] - 1 >= 6% and close[t] > ema20[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RET_20D", "20-Session Momentum Predictor -> 5D Hold", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "1-month trailing return >= +8% above 20 EMA predicting next 5-session swing.",
        "Hypothesis: Monthly momentum continuation persists over 5-session swing horizon.",
        "close[t]/close[t-20] - 1 >= 8% and close[t] > ema20[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RET_60D_LEADER", "60-Session Trend Leader Predictor -> 5D Hold", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Quarterly return >= +15% with intact 50 EMA evaluated strictly over 5-session swing hold.",
        "Hypothesis: Longer 60D leadership lookback predicts positive 1–5 session drift.",
        "close[t]/close[t-60] - 1 >= 15% and close[t] > ema50[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 60, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_12_1M_CLASSIC", "12-1M Lookback Predictor -> 5D Swing Hold", "PRICE_RETURNS", "A", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Classic 12-month minus 1-month lookback momentum evaluated strictly on 5-session swing horizon.",
        "Hypothesis: Academic 12-1M lookback ranks positive 1–5D swing drift above random placebo.",
        "close[t-21]/close[t-252] - 1 >= 25% and close[t] > ema50[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 252, "POSITIVE", 5,
    ),
    # --- B. Trend & Moving-Average Structure ---
    FeatureSpec(
        "TREND_EMA_9_20_CROSS", "Fresh Bullish 9 EMA / 20 EMA Crossover", "TREND_STRUCTURE", "B", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "9 EMA crosses above 20 EMA today with close above 50 EMA.",
        "Hypothesis: Fresh short-term trend inflection initiates 3–5 session follow-through.",
        "ema9[t] > ema20[t] and ema9[t-1] <= ema20[t-1] and close[t] > ema50[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 5,
    ),
    FeatureSpec(
        "TREND_EMA_STACK_20_50_200", "Bullish EMA Stack (20 > 50 > 200)", "TREND_STRUCTURE", "B", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Full trend alignment: Close > EMA20 > EMA50 > EMA200.",
        "Hypothesis: Structural uptrend alignment improves 1–5D expectancy and avoids falling knives.",
        "close > ema20 > ema50 > ema200", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "TREND_EMA20_SLOPE_RISING", "Rising 20 EMA Slope (>= +1.5% over 5D)", "TREND_STRUCTURE", "B", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "20 EMA rising at least +1.5% over 5 sessions with close > 20 EMA.",
        "Hypothesis: Steep rising 20 EMA trend slope sustains 1–5D continuation.",
        "ema20[t]/ema20[t-5] - 1 >= 1.5% and close[t] > ema20[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 25, "POSITIVE", 5,
    ),
    FeatureSpec(
        "TREND_DIST_EMA20_TIGHT", "Tight Pullback Within 0..2% of Rising 20 EMA", "TREND_STRUCTURE", "B", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Close sits between 0% and +2% above rising 20 EMA while EMA20 > EMA50.",
        "Hypothesis: Non-extended entries near rising 20 EMA offer superior 5D risk/reward vs chased highs.",
        "0 <= (close/ema20 - 1) <= 2% and ema20 > ema20[t-5] and ema20 > ema50", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 5,
    ),
    FeatureSpec(
        "TREND_SMA50_PERSISTENCE", "20+ Consecutive Sessions Above 50 SMA", "TREND_STRUCTURE", "B", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Price held strictly above 50 SMA for all 20 trailing sessions.",
        "Hypothesis: Persistent institutional trend stability improves 5D swing hit quality.",
        "all(close[t-19..t] > sma50[t-19..t])", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 70, "POSITIVE", 5,
    ),
    # --- C. Breakouts & Price Structure ---
    FeatureSpec(
        "BRK_PREV_DAY_HIGH_VOL", "Previous-Day High Breakout + RVol >= 1.5x", "BREAKOUT_STRUCTURE", "C", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Close breaks prior session high with >= 1.5x 20D median volume above 20 EMA.",
        "Hypothesis: Fresh daily range breakout with volume triggers 2–5 session expansion.",
        "close[t] > high[t-1] and rvol20 >= 1.5 and close[t] > ema20[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 3,
    ),
    FeatureSpec(
        "BRK_5D_HIGH_CLOSE", "5-Session (Weekly) High Breakout Close", "BREAKOUT_STRUCTURE", "C", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Daily close clears prior 5-session highest high while above 20 EMA.",
        "Hypothesis: Fresh weekly high close initiates 3–5 session momentum.",
        "close[t] > max(high[t-5..t-1]) and close[t-1] <= max(high[t-5..t-1]) and close[t] > ema20[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "BRK_10D_HIGH_CLOSE", "10-Session High Breakout Close", "BREAKOUT_STRUCTURE", "C", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Daily close clears prior 10-session highest high above 20 EMA.",
        "Hypothesis: Bi-weekly range breakout generates 5-session follow-through.",
        "close[t] > max(high[t-10..t-1]) and close[t-1] <= max(high[t-10..t-1])", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "BRK_20D_HIGH_CLOSE", "20-Session High Breakout Close", "BREAKOUT_STRUCTURE", "C", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Daily close clears prior 20-session highest high.",
        "Hypothesis: Monthly range breakout initiates 5-session trend expansion (compare vs placebo).",
        "close[t] > max(high[t-20..t-1]) and close[t-1] <= max(high[t-20..t-1])", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "BRK_52W_HIGH_PROXIMITY", "Near 52-Week High (Within 3%) -> 5D Hold", "BREAKOUT_STRUCTURE", "C", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Trading within 3% of trailing 252-session high above 50 EMA (5D swing target).",
        "Hypothesis: 52-week high anchoring bias lifts 1–5 session forward swing returns.",
        "close[t] >= 0.97 * max(high[t-252..t]) and close[t] > ema50[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 252, "POSITIVE", 5,
    ),
    # --- D. Momentum & Oscillators ---
    FeatureSpec(
        "MR_RSI2_BELOW_10", "Connors RSI(2) < 10 Oversold (3D Swing)", "MOMENTUM_OSCILLATORS", "D", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Extreme 2-period RSI exhaustion below 10.",
        "Hypothesis: Short-term panic liquidation snaps back over 1–5 sessions.",
        "RSI(close, 2) < 10", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 14, "POSITIVE", 3,
    ),
    FeatureSpec(
        "MR_RSI2_BELOW_10_UPTREND", "Connors RSI(2) < 10 Above 200 EMA (5D Swing)", "MOMENTUM_OSCILLATORS", "D", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Extreme 2-period RSI < 10 strictly inside a long-term uptrend (Close > 200 EMA).",
        "Hypothesis: Dip-buying temporary panic in structural uptrends avoids falling-knife tail risk.",
        "RSI(close, 2) < 10 and close[t] > ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RSI7_OVERSOLD_30", "RSI(7) < 30 Oversold Above 200 EMA (5D Swing)", "MOMENTUM_OSCILLATORS", "D", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "7-period RSI deeply oversold (< 30) in a long-term uptrend.",
        "Hypothesis: Multi-day oversold momentum in quality uptrends mean-reverts over 3–5 sessions.",
        "RSI(close, 7) < 30 and close[t] > ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_RSI14_BULL_ZONE_55_70", "RSI(14) Bullish Regime (55..70) + Rising", "MOMENTUM_OSCILLATORS", "D", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "14-period RSI in healthy bullish momentum zone 55–70 and higher than 3 days ago.",
        "Hypothesis: Avoiding extreme overbought (>75) while holding bullish momentum improves 5D swing survival.",
        "55 <= RSI(14)[t] <= 70 and RSI(14)[t] > RSI(14)[t-3]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MOM_MACD_HIST_ACCEL", "MACD Histogram Positive Turn & Acceleration", "MOMENTUM_OSCILLATORS", "D", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "MACD(12,26,9) histogram turns positive or accelerates upward for 2 consecutive days above 50 EMA.",
        "Hypothesis: Accelerating momentum impulse produces 3–5 session follow-through.",
        "hist[t] > 0 and hist[t] > hist[t-1] > hist[t-2] and close > ema50", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MR_IBS_LOW_REVERSAL", "Internal Bar Strength (IBS < 0.15, 3D Swing)", "MOMENTUM_OSCILLATORS", "D", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Close in bottom 15% of daily range on a down day above 200 EMA.",
        "Hypothesis: Closing-bell forced selling rebounds over 1–3 sessions.",
        "(close-low)/(high-low) < 0.15 and close < close[t-1] and close > ema200", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 3,
    ),
    # --- E. Volume, Compression & Price-Volume Structure ---
    FeatureSpec(
        "VOL_EXPANSION_2X_UP", "Volume Surge >= 2.0x 20D Median on Up Close", "VOLUME_ACTIVITY", "E", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Traded volume >= 2x 20-day median with close in top 30% of daily range.",
        "Hypothesis: Test whether 2x volume breakouts continue or mean-revert over 1–5 sessions.",
        "vol[t] >= 2.0 * med_vol20 and (close-low)/(high-low) >= 0.70 and close > close[t-1]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "VOL_DRYUP_IN_UPTREND", "Volume Dry-Up (< 0.6x 20D) Above 50 EMA", "VOLUME_ACTIVITY", "E", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "Quiet selling exhaustion (< 60% of 20D median volume) holding above 50 EMA.",
        "Hypothesis: Low-volume consolidations reduce overhead supply before 5D expansion.",
        "vol[t] <= 0.60 * med_vol20 and close > ema50 and abs(ret_1d) <= 1.5%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 5,
    ),
    FeatureSpec(
        "VOL_OBV_20D_BREAKOUT", "On-Balance Volume (OBV) 20D High Breakout", "VOLUME_ACTIVITY", "E", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Cumulative OBV breaks above its prior 20-session high while price sits above 20 EMA.",
        "Hypothesis: Volume accumulation leading price breakout lifts 5D swing returns.",
        "obv[t] > max(obv[t-20..t-1]) and close[t] > ema20[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 25, "POSITIVE", 5,
    ),
    FeatureSpec(
        "COMP_5D_20D_RANGE", "5D / 20D Range Compression (< 0.45, 5D Swing)", "COMPRESSION", "E", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "5-session high-low % range compressed < 45% of 20D range above 50 EMA (pure %, zero ATR).",
        "Hypothesis: Tight price coiling precedes directional 5-session breakout.",
        "range_pct(5d) / range_pct(20d) < 0.45 and close > ema50", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 5,
    ),
    FeatureSpec(
        "COMP_NR7_TIGHT_BAR", "NR7 Narrowest Range of 7 Sessions (5D Swing)", "COMPRESSION", "E", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Today's high-low % range is narrowest of last 7 sessions above 50 EMA.",
        "Hypothesis: Volatility contraction (percent-based, zero ATR) sets up 1–5D expansion.",
        "bar_range_pct[t] == min(bar_range_pct[t-6..t]) and close > ema50", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 50, "POSITIVE", 5,
    ),
    # --- F. Delivery & Institutional Ownership Flow ---
    FeatureSpec(
        "DELIV_RATIO_1_5X", "Delivery % Expansion >= 1.5x 20D Median (5D)", "DELIVERY_FLOW", "F", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Official NSE delivery % >= 1.5x stock's own 20D median (Track B H09 t=+6.48 gross).",
        "Hypothesis: Institutional delivery surge predicts positive 1–5D excess return vs placebo.",
        "delivery_pct[t] >= 1.5 * median(delivery_pct[t-20..t-1]) and delivery_pct[t] >= 45%", "nse_swing_daily_delivery", "Published EOD; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "DELIV_HIGH_ABS_65PCT", "High Absolute Delivery >= 65% + Up Close (5D)", "DELIVERY_FLOW", "F", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Delivery % >= 65% on a positive close with volume >= 1.2x median.",
        "Hypothesis: High-conviction cash accumulation resists speculative 5D fade.",
        "delivery_pct[t] >= 65% and close[t] > close[t-1] and rvol20 >= 1.2", "nse_swing_daily_delivery", "Published EOD; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "DELIV_STEALTH_ABSORPTION", "Stealth Delivery Absorption (Red Close + High Delivery, 5D)", "DELIVERY_FLOW", "F", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Price drops <= -1.5% while delivery % >= 1.4x and deliverable qty >= 1.5x 20D median.",
        "Hypothesis: Institutions absorbing panic selling drives 3–5 session rebounds.",
        "ret_1d <= -1.5% and deliv_ratio >= 1.4 and deliv_qty_ratio >= 1.5", "nse_swing_daily_delivery", "Published EOD; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "DELIV_3D_PERSISTENCE", "3-Session Persistent Above-Baseline Delivery (5D)", "DELIVERY_FLOW", "F", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Three consecutive sessions with delivery % >= 1.15x stock's trailing 20D median above 50 EMA.",
        "Hypothesis: Multi-day sustained institutional cash buying outperforms one-day spikes.",
        "all(deliv[t-2..t] >= 1.15 * med_deliv20[t-2..t]) and close > ema50", "nse_swing_daily_delivery", "Published EOD; trade T+1 open", 50, "POSITIVE", 5,
    ),
    # --- H & J. Relative Strength & Sector Rotation ---
    FeatureSpec(
        "RS_NIFTY_5D_OUTPERF", "5D Relative Strength vs Nifty >= +3%", "RELATIVE_STRENGTH", "H", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Stock outperformed Nifty 50 by >= +3% over trailing 5 sessions.",
        "Hypothesis: Test whether 5D RS continues or mean-reverts over next 5 sessions.",
        "ret5_stock - ret5_nifty >= +3% and close > ema20", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "RS_NIFTY_20D_OUTPERF", "20D Relative Strength vs Nifty >= +5% (5D Hold)", "RELATIVE_STRENGTH", "H", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Stock outperformed Nifty 50 by >= +5% over 20 sessions above 20 EMA (5D swing hold).",
        "Hypothesis: Intermediate 20D market leaders outperform random placebo over 1–5 sessions.",
        "ret20_stock - ret20_nifty >= +5% and close > ema20", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "RS_DOWN_MARKET_RESILIENCE", "Positive Return on Red Nifty Day (RS Resilience)", "RELATIVE_STRENGTH", "H", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Stock closes >= +1.5% when Nifty 50 drops <= -0.75%.",
        "Hypothesis: Resilience on weak market days reflects institutional accumulation.",
        "ret1_nifty <= -0.75% and ret1_stock >= +1.5%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "SECTOR_TOP3_RS_LEADER", "Top-3 Leading Sector Peer Leader (5D Swing)", "SECTOR_ROTATION", "J", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        "Stock belongs to top-3 strongest 20D equal-weight industry groups and beats its sector over 20D.",
        "Hypothesis: Sector tailwind + stock leadership enhances 1–5D swing expectancy.",
        "sector_20d_rank <= 3 and stock_ret20 > sector_ret20 and close > ema20", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    # --- I. Market Regime ---
    FeatureSpec(
        "REGIME_BREADTH_STRONG_60", "Market Regime Gate: Universe Breadth >= 60%", "MARKET_REGIME", "I", "CONDITIONAL_FILTER", "CORE_5D_LONG_ONLY",
        ">= 60% of eligible stocks above 20 EMA and Nifty in STRONG_UPTREND.",
        "Hypothesis: Long swing trades earn higher excess over placebo in strong-breadth regimes.",
        "breadth_above_ema20[T] >= 0.60 and nifty_regime[T] == STRONG_UPTREND", "nse_swing_daily_index_bars", "Computed T close; applied T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "REGIME_BREADTH_WASHOUT_25", "Market Regime Gate: Oversold Breadth Washout (<= 30%)", "MARKET_REGIME", "I", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "Extreme market washout where <= 30% of stocks sit above 20 EMA (5D rebound).",
        "Hypothesis: Broad breadth washouts create sharp 3–5 session snapback bounces.",
        "breadth_above_ema20[T] <= 0.30 and close > ema200", "nse_swing_daily_index_bars", "Computed T close; applied T+1 open", 200, "POSITIVE", 5,
    ),
    # --- K & M. Corporate Events & Ownership ---
    FeatureSpec(
        "EV_PROMOTER_OPEN_MKT_BUY", "Official Promoter Open-Market Buying (H16, 5D)", "CORPORATE_EVENTS", "M", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Official NSE/SAST promoter open-market purchase on PIT reaction session date (5D hold).",
        "Hypothesis: Informed insider open-market purchases produce positive 1–5D drift.",
        "reaction_session_date == T for PROMOTER_OPEN_MARKET_BUY", "stock_event_records", "Strictly aligned to reaction_session_date; trade T+1 open", 5, "POSITIVE", 5,
    ),
    FeatureSpec(
        "EV_PEAD_RESULTS_SURGE", "Post-Earnings Drift (Results >=+3% + RVol >=1.8x, 5D)", "CORPORATE_EVENTS", "K", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Official quarterly results reaction session closing >= +3% on >= 1.8x volume (5D hold).",
        "Hypothesis: Post-Earnings Announcement Drift continues across sessions T+1..T+5.",
        "results_reaction_date == T and ret1 >= +3% and rvol20 >= 1.8", "stock_event_records", "Strictly aligned to reaction_session_date; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "EV_POSITIVE_CATALYST_VOL", "Positive Catalyst (Order/Buyback/Upgrade) + Vol (5D)", "CORPORATE_EVENTS", "K", "ALPHA_PREDICTOR", "CORE_5D_LONG_ONLY",
        "Verified positive corporate catalyst accompanied by up close and RVol >= 1.5x (5D hold).",
        "Hypothesis: Material order wins/buybacks/upgrades trigger 1–5D institutional repricing.",
        "positive_catalyst_date == T and ret1 > 0 and rvol20 >= 1.5", "stock_event_records", "Strictly aligned to reaction_session_date; trade T+1 open", 20, "POSITIVE", 5,
    ),
    # --- Experimental Threshold Triggers (Strictly Capped <= 5D!) & Calendar / Execution ---
    FeatureSpec(
        "MR_DROP_5PCT_FROM_20D_HIGH", "Threshold Dip: -5% Below 20D High (5D Swing)", "EXPERIMENTAL_GRID", "D", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Close pulled back >= 5% from trailing 20D high evaluated strictly over 5D swing hold.",
        "Hypothesis: Mechanical -5% dip buying tested strictly inside 5-session swing cap.",
        "close[t] / max(high[t-19..t]) - 1 <= -5%", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 20, "POSITIVE", 5,
    ),
    FeatureSpec(
        "MR_DROP_8PCT_UPTREND", "Threshold Dip: -8% Below 20D High (>200 EMA, 5D)", "EXPERIMENTAL_GRID", "D", "ALPHA_PREDICTOR", "SANDBOX_EXPERIMENTAL",
        "Deeper -8% pullback from 20D high gated strictly above 200 EMA (5D swing hold).",
        "Hypothesis: Deeper -8% dip in uptrend tested strictly over 5-session swing hold.",
        "close[t] / max(high[t-19..t]) - 1 <= -8% and close[t] > ema200[t]", "nse_swing_daily_stock_bars", "Available T close; trade T+1 open", 200, "POSITIVE", 5,
    ),
    FeatureSpec(
        "CAL_TURN_OF_MONTH_SWING", "Turn-of-Month Seasonal Window (>50 EMA, 5D)", "CALENDAR_MACRO", "O", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "Entry on last 2 trading days of month into first 3 sessions of next month (SIP/payroll inflow effect).",
        "Hypothesis: Institutional monthly SIP inflows lift Indian equity returns across turn-of-month (treat skeptically for overfitting).",
        "day_of_month >= 27 and close > ema50", "nse_swing_daily_stock_bars", "Calendar deterministic; trade T+1 open", 50, "POSITIVE", 5,
    ),
    FeatureSpec(
        "EXEC_LIQUIDITY_AND_NO_BAD_EVENT", "Execution Shield: ADV>=5Cr + No Negative Event", "EXECUTION_RISK", "G", "EXECUTION_RISK", "CORE_5D_LONG_ONLY",
        "Liquidity >= Rs 5Cr 20D median turnover, non-circuit day, zero negative corporate event.",
        "Hypothesis: Eliminates unexecutable circuit traps and adverse-news falling knives.",
        "adv20_inr >= 5Cr and not is_circuit and no negative_event", "nse_swing_daily_stock_bars", "Strictly causal T close", 20, "POSITIVE", 5,
    ),
    # --- Explicitly Documented Missing / Partial-Feed Features (G, I, L, N — ZERO Fabrication!) ---
    FeatureSpec(
        "INTRADAY_VWAP_ORB_EXECUTION_SUBSYSTEM", "15m/1H VWAP & ORB Swing Execution Timing", "INTRADAY_EXECUTION", "G", "EXECUTION_RISK", "CORE_5D_LONG_ONLY",
        "Genuine 15m/1H intraday candle subsystem for swing entry timing & fill verification (NOT standalone MIS).",
        "Hypothesis: Confirming daily swing entries above intraday VWAP/ORH reduces adverse fill slippage.",
        "close_15m > vwap_15m and close_15m > opening_range_high", "nse_swing_intraday_bars", "Intraday 15m close; next 15m open", 5, "POSITIVE", 5,
        data_status="EXECUTION_SUBSYSTEM_PARTIAL",
    ),
    FeatureSpec(
        "REGIME_INDIA_VIX_FII_CASH", "India VIX Tier & Daily FII/DII Cash Net Flow", "MARKET_REGIME", "I", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "India VIX volatility regime & daily FII/DII cash equity flow filter.",
        "Hypothesis (untested): India VIX + FII cash net flows condition 1–5D swing payoff.",
        "india_vix_close & fii_cash_net_inr_5d", "NOT_YET_INGESTED_UPSTOX_VIX_AND_NSE_FII_CASH", "EOD published; trade T+1 open", 5, "POSITIVE", 5,
        data_status="DATA_UNAVAILABLE_PENDING_BACKFILL",
    ),
    FeatureSpec(
        "FUND_PIT_EARNINGS_ACCEL_ROCE", "Point-in-Time Earnings Acceleration & ROCE", "FUNDAMENTALS_PIT", "L", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "Quarterly YoY/QoQ PAT & sales acceleration plus ROCE anchored strictly to filing announcement timestamp.",
        "Hypothesis (untested): PIT fundamental quality filters weak 1–5D swing setups.",
        "pat_yoy_accel > 0 and roce >= 15% (strictly as-of filing timestamp)", "NOT_YET_INGESTED_PIT_XBRL_FUNDAMENTALS", "Strictly post-filing timestamp", 60, "POSITIVE", 5,
        data_status="DATA_UNAVAILABLE_PENDING_BACKFILL",
    ),
    FeatureSpec(
        "FNO_STOCK_OI_BUILDUP_BASIS", "Stock-Level Futures OI Buildup & Basis (Contextual)", "DERIVATIVES_CONTEXT", "N", "CONDITIONAL_FILTER", "SANDBOX_EXPERIMENTAL",
        "Per-stock futures OI buildup (Long Buildup / Short Covering) as contextual filter for cash swing trades.",
        "Hypothesis (untested): Short covering / long buildup in liquid F&O names strengthens 1–5D cash swing follow-through.",
        "oi_chg_1d > 5% and price_chg_1d > 1% (cash equity long-only context)", "nse_swing_derivatives_daily (starts 2026-11-30 only)", "EOD NSE F&O bhavcopy; trade T+1 open", 5, "POSITIVE", 5,
        data_status="DATA_UNAVAILABLE_PENDING_BACKFILL",
    ),
)


def seed_feature_registry(session: Session) -> list[RfFeatureRegistry]:
    """Idempotently register/sync all 50 permanent versioned features in `rf_feature_registry`."""
    existing = {
        (r.feature_code, r.version): r
        for r in session.scalars(select(RfFeatureRegistry)).all()
    }
    out: list[RfFeatureRegistry] = []
    for spec in FEATURE_CATALOG:
        key = (spec.feature_code, spec.version)
        if key in existing:
            rec = existing[key]
            rec.canonical_name = spec.canonical_name
            rec.family = spec.family
            rec.feature_role = spec.feature_role
            rec.policy_lane = spec.policy_lane
            rec.description = spec.description
            rec.economic_hypothesis = spec.economic_hypothesis
            rec.formula_spec = spec.formula_spec
            rec.input_source = spec.input_source
            if spec.data_status != "EXECUTABLE" and rec.empirical_status == "UNTESTED":
                rec.empirical_status = spec.data_status
            out.append(rec)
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
            empirical_status=spec.data_status if spec.data_status != "EXECUTABLE" else "UNTESTED",
        )
        session.add(rec)
        out.append(rec)
    session.flush()
    return out


class PrecomputedIndicators:
    """Fast strictly-causal indicator cache over ResearchMarketPanel (computed once per batch)."""

    def __init__(self, panel: ResearchMarketPanel) -> None:
        self.panel = panel
        self.ema5: dict[str, list[float]] = {}
        self.ema9: dict[str, list[float]] = {}
        self.ema12: dict[str, list[float]] = {}
        self.ema20: dict[str, list[float]] = {}
        self.ema26: dict[str, list[float]] = {}
        self.ema50: dict[str, list[float]] = {}
        self.ema200: dict[str, list[float]] = {}
        self.sma50: dict[str, list[float | None]] = {}
        self.macd_hist: dict[str, list[float]] = {}
        self.rsi2: dict[str, list[float | None]] = {}
        self.rsi7: dict[str, list[float | None]] = {}
        self.rsi14: dict[str, list[float | None]] = {}
        self.obv: dict[str, list[float]] = {}
        self.med_deliv20: dict[str, list[float | None]] = {}
        self.med_dqty20: dict[str, list[float | None]] = {}
        self.nifty_ret1: dict[date, float] = {}
        self.nifty_ret5: dict[date, float] = {}
        self.nifty_ret20: dict[date, float] = {}
        self.sector_ret20: dict[tuple[date, str], float] = {}
        self.top3_sectors_by_date: dict[date, set[str]] = {}

        nd = [d for d in panel.trading_dates if d in panel.nifty_close and panel.nifty_close[d] > 0]
        for i, d in enumerate(nd):
            if i >= 1:
                self.nifty_ret1[d] = (panel.nifty_close[d] / panel.nifty_close[nd[i - 1]]) - 1.0
            if i >= 5:
                self.nifty_ret5[d] = (panel.nifty_close[d] / panel.nifty_close[nd[i - 5]]) - 1.0
            if i >= 20:
                self.nifty_ret20[d] = (panel.nifty_close[d] / panel.nifty_close[nd[i - 20]]) - 1.0

        sec_acc: dict[tuple[date, str], list[float]] = {}
        for sym, ser in panel.symbols.items():
            self.ema5[sym] = _ema_series(ser.close, 5)
            self.ema9[sym] = _ema_series(ser.close, 9)
            e12 = _ema_series(ser.close, 12)
            e26 = _ema_series(ser.close, 26)
            self.ema12[sym] = e12
            self.ema26[sym] = e26
            macd_line = [e12[i] - e26[i] for i in range(len(ser.close))]
            sig_line = _ema_series(macd_line, 9)
            self.macd_hist[sym] = [macd_line[i] - sig_line[i] for i in range(len(ser.close))]
            self.ema20[sym] = _ema_series(ser.close, 20)
            self.ema50[sym] = _ema_series(ser.close, 50)
            self.ema200[sym] = _ema_series(ser.close, 200)
            self.sma50[sym] = _sma_series(ser.close, 50)
            self.rsi2[sym] = _rsi_series(ser.close, 2)
            self.rsi7[sym] = _rsi_series(ser.close, 7)
            self.rsi14[sym] = _rsi_series(ser.close, 14)
            self.obv[sym] = _obv_series(ser.close, ser.volume)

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
                if i >= 20 and ser.close[i - 20] > 0:
                    r20 = (ser.close[i] / ser.close[i - 20]) - 1.0
                    sec_acc.setdefault((ser.dates[i], ser.sector_bucket), []).append(r20)
            self.med_deliv20[sym] = md_pct
            self.med_dqty20[sym] = md_qty

        by_date_secs: dict[date, list[tuple[str, float]]] = {}
        for (td, sec), vals in sec_acc.items():
            if len(vals) >= 3:
                mu = statistics.mean(vals)
                self.sector_ret20[(td, sec)] = mu
                by_date_secs.setdefault(td, []).append((sec, mu))
        for td, lst in by_date_secs.items():
            lst.sort(key=lambda x: -x[1])
            self.top3_sectors_by_date[td] = {s for s, _ in lst[:3]}


def generate_feature_signals(
    ind: PrecomputedIndicators,
    feature_code: str,
    *,
    start_date: date,
    end_date: date,
) -> dict[date, list[tuple[str, float]]]:
    """Evaluate a single registered feature strictly on close of session T (zero lookahead)."""
    panel = ind.panel
    signals: dict[date, list[tuple[str, float]]] = {}

    for sym, ser in panel.symbols.items():
        n = len(ser.dates)
        e9 = ind.ema9[sym]
        e20 = ind.ema20[sym]
        e50 = ind.ema50[sym]
        e200 = ind.ema200[sym]
        s50 = ind.sma50[sym]
        mhist = ind.macd_hist[sym]
        rsi2 = ind.rsi2[sym]
        rsi7 = ind.rsi7[sym]
        rsi14 = ind.rsi14[sym]
        obv = ind.obv[sym]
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

            if feature_code == "RET_1D_SHARP_DROP_3PCT":
                if i >= 100 and ret1 <= -0.03 and cl > e200[i]:
                    fired, score = True, -ret1 * 100.0
            elif feature_code == "RET_2D_PULLBACK":
                r2 = (cl / ser.close[i - 2]) - 1.0
                if i >= 50 and r2 <= -0.04 and cl > e50[i]:
                    fired, score = True, -r2 * 100.0
            elif feature_code == "MR_3_RED_DAYS_UPTREND":
                if i >= 100 and cl > e200[i] and cl < ser.close[i - 1] < ser.close[i - 2] < ser.close[i - 3]:
                    drop3 = ((cl / ser.close[i - 3]) - 1.0) * 100.0
                    if drop3 <= -3.0:
                        fired, score = True, -drop3
            elif feature_code == "MOM_RET_5D":
                r5 = (cl / ser.close[i - 5]) - 1.0
                if r5 >= 0.04:
                    fired, score = True, r5 * 100.0
            elif feature_code == "MOM_RET_10D_LOOKBACK":
                r10 = (cl / ser.close[i - 10]) - 1.0
                if r10 >= 0.06 and cl > e20[i]:
                    fired, score = True, r10 * 100.0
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
            elif feature_code == "TREND_EMA_9_20_CROSS":
                if i >= 50 and e9[i] > e20[i] and e9[i - 1] <= e20[i - 1] and cl > e50[i]:
                    fired, score = True, ((e9[i] / e20[i]) - 1.0) * 100.0 + rvol
            elif feature_code == "TREND_EMA_STACK_20_50_200":
                if i >= 120 and cl > e20[i] > e50[i] > e200[i]:
                    fired, score = True, ((cl / e200[i]) - 1.0) * 100.0
            elif feature_code == "TREND_EMA20_SLOPE_RISING":
                if e20[i - 5] > 0:
                    sl = (e20[i] / e20[i - 5]) - 1.0
                    if sl >= 0.015 and cl > e20[i]:
                        fired, score = True, sl * 100.0
            elif feature_code == "TREND_DIST_EMA20_TIGHT":
                if i >= 50 and e20[i] > 0 and e20[i] > e20[i - 5] and e20[i] > e50[i]:
                    dist = (cl / e20[i]) - 1.0
                    if 0.0 <= dist <= 0.02:
                        fired, score = True, (0.02 - dist) * 100.0 + ((e20[i] / e50[i]) - 1.0) * 50.0
            elif feature_code == "TREND_SMA50_PERSISTENCE":
                if i >= 70 and all(s50[k] is not None and ser.close[k] > float(s50[k]) for k in range(i - 19, i + 1)):
                    fired, score = True, ((cl / float(s50[i])) - 1.0) * 100.0
            elif feature_code == "BRK_PREV_DAY_HIGH_VOL":
                if cl > ser.high[i - 1] and rvol >= 1.5 and cl > e20[i]:
                    fired, score = True, rvol + ret1 * 100.0
            elif feature_code == "BRK_5D_HIGH_CLOSE":
                p5h = max(ser.high[i - 5 : i])
                if cl > p5h and ser.close[i - 1] <= p5h and cl > e20[i]:
                    fired, score = True, ((cl / p5h) - 1.0) * 100.0 + rvol
            elif feature_code == "BRK_10D_HIGH_CLOSE":
                p10h = max(ser.high[i - 10 : i])
                if cl > p10h and ser.close[i - 1] <= p10h and cl > e20[i]:
                    fired, score = True, ((cl / p10h) - 1.0) * 100.0 + rvol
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
            elif feature_code == "MOM_RSI7_OVERSOLD_30":
                r = rsi7[i]
                if r is not None and r < 30.0 and i >= 100 and cl > e200[i]:
                    fired, score = True, 30.0 - r
            elif feature_code == "MOM_RSI14_BULL_ZONE_55_70":
                r = rsi14[i]
                rp = rsi14[i - 3]
                if r is not None and rp is not None and 55.0 <= r <= 70.0 and r > rp:
                    fired, score = True, r - rp
            elif feature_code == "MOM_MACD_HIST_ACCEL":
                if i >= 50 and mhist[i] > 0 and mhist[i] > mhist[i - 1] > mhist[i - 2] and cl > e50[i]:
                    fired, score = True, (mhist[i] / cl) * 1000.0
            elif feature_code == "MR_IBS_LOW_REVERSAL":
                rng = hi - lo
                if i >= 100 and cl > e200[i] and rng > 0 and ret1 < 0:
                    ibs = (cl - lo) / rng
                    if ibs < 0.15:
                        fired, score = True, 1.0 - ibs
            elif feature_code == "VOL_EXPANSION_2X_UP":
                rng = hi - lo
                if rvol >= 2.0 and ret1 > 0 and rng > 0 and ((cl - lo) / rng) >= 0.70:
                    fired, score = True, rvol
            elif feature_code == "VOL_DRYUP_IN_UPTREND":
                if i >= 50 and cl > e50[i] and 0 < rvol <= 0.60 and abs(ret1) <= 0.015:
                    fired, score = True, 1.0 - rvol
            elif feature_code == "VOL_OBV_20D_BREAKOUT":
                if obv[i] > max(obv[i - 20 : i]) and cl > e20[i]:
                    fired, score = True, rvol + ret1 * 50.0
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
            elif feature_code == "DELIV_3D_PERSISTENCE":
                if i >= 50 and cl > e50[i]:
                    ok = True
                    ratios = []
                    for k in (i - 2, i - 1, i):
                        dpk, mpk = ser.delivery_pct[k], md20[k]
                        if dpk is None or mpk is None or mpk <= 0 or (dpk / mpk) < 1.15:
                            ok = False
                            break
                        ratios.append(dpk / mpk)
                    if ok:
                        fired, score = True, sum(ratios)
            elif feature_code == "RS_NIFTY_5D_OUTPERF":
                nr5 = ind.nifty_ret5.get(td)
                if nr5 is not None:
                    r5 = (cl / ser.close[i - 5]) - 1.0
                    rs = r5 - nr5
                    if rs >= 0.03 and cl > e20[i]:
                        fired, score = True, rs * 100.0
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
            elif feature_code == "SECTOR_TOP3_RS_LEADER":
                top3 = ind.top3_sectors_by_date.get(td)
                sec_r = ind.sector_ret20.get((td, ser.sector_bucket))
                if top3 and ser.sector_bucket in top3 and sec_r is not None:
                    r20 = (cl / ser.close[i - 20]) - 1.0
                    if r20 > sec_r and cl > e20[i]:
                        fired, score = True, (r20 - sec_r) * 100.0
            elif feature_code == "REGIME_BREADTH_STRONG_60":
                if panel.breadth_above_ema20.get(td, 0.0) >= 0.60 and panel.nifty_regime.get(td) == "STRONG_UPTREND":
                    r20 = (cl / ser.close[i - 20]) - 1.0
                    if cl > e20[i] and r20 > 0:
                        fired, score = True, r20 * 100.0
            elif feature_code == "REGIME_BREADTH_WASHOUT_25":
                if i >= 100 and panel.breadth_above_ema20.get(td, 1.0) <= 0.30 and cl > e200[i]:
                    r5 = (cl / ser.close[i - 5]) - 1.0
                    fired, score = True, -r5 * 100.0
            elif feature_code == "EV_PROMOTER_OPEN_MKT_BUY":
                if td in ser.promoter_buy_dates:
                    fired, score = True, 10.0 + rvol
            elif feature_code == "EV_PEAD_RESULTS_SURGE":
                if td in ser.results_dates and ret1 >= 0.03 and rvol >= 1.8:
                    fired, score = True, ret1 * 100.0 + rvol
            elif feature_code == "EV_POSITIVE_CATALYST_VOL":
                if td in ser.positive_catalyst_dates and ret1 > 0 and rvol >= 1.5:
                    fired, score = True, ret1 * 100.0 + rvol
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
            elif feature_code == "CAL_TURN_OF_MONTH_SWING":
                if i >= 50 and td.day >= 27 and cl > e50[i]:
                    r20 = (cl / ser.close[i - 20]) - 1.0
                    fired, score = True, r20 * 100.0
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
    horizons: tuple[int, ...] = SWING_SUPPORTED_HORIZONS,
) -> dict[str, Any]:
    """Stage 1 single-signal next-open event study strictly across 1, 2, 3, 4, 5 NSE swing sessions."""
    # Enforce <= 5 sessions
    safe_h = tuple(h for h in horizons if 1 <= h <= 5)
    date_baselines: dict[tuple[date, int], float] = {}
    all_sig_dates = sorted(signals_by_date.keys())
    for td in all_sig_dates:
        for h in safe_h:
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
    for h in safe_h:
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
        nw = newey_west_mean_tstat(daily_excess, max_lag=max(1, min(5, h)))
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
    exc_net = float(metrics.get("excess_vs_placebo_net_pct") or 0.0)
    nw_t = float(metrics.get("newey_west_t") or 0.0)
    oos_r = metrics.get("oos_to_is_ratio")
    ev_h = event_study.get(f"{default_h}D") or {}
    ev_exc = float(ev_h.get("mean_excess_vs_matched_baseline_pct") or 0.0)

    if net >= 0.30 and exc_net >= 0.30 and nw_t >= 2.5 and (oos_r is not None and oos_r >= 0.60):
        return "REPLICATED_OUT_OF_SAMPLE"
    if gross >= 0.25 and ev_exc >= 0.15 and net <= 0.05:
        return "GROSS_EDGE_KILLED_BY_COSTS"
    if ev_exc >= 0.15 and nw_t >= 1.5:
        return "STRONG_GROSS_SIGNAL"
    if exc_net > 0.05 and net > 0.0:
        return "WEAK_POSITIVE_INFORMATION"
    if ev_exc <= -0.15 and nw_t <= -1.5:
        return "WEAK_NEGATIVE_INFORMATION"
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
    """Execute Stage 1 standalone 1–5D swing tests across all executable features under SWING_CNC_1_TO_5_SESSIONS."""
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    seed_feature_registry(session)

    if horizon_override is not None:
        enforce_swing_scope_lock(max_hold_sessions=horizon_override, settlement_mode="CNC_DELIVERY")

    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    mkt = panel or load_research_market_panel(session, start_date=disc_start, end_date=disc_end)
    placebo_map = compute_or_get_placebo_benchmarks(session, mkt, broker_profile=broker_profile.upper())
    ind = PrecomputedIndicators(mkt)
    span_years = round(((disc_end - disc_start).days / 365.25), 2)

    specs = [
        s for s in FEATURE_CATALOG
        if s.data_status == "EXECUTABLE" and (feature_codes is None or s.feature_code in set(feature_codes))
    ]
    batch_rows: list[dict[str, Any]] = []
    p_items: list[tuple[str, float | None]] = []

    for spec in specs:
        hold_d = int(horizon_override or spec.default_horizon)
        enforce_swing_scope_lock(max_hold_sessions=hold_d, settlement_mode="CNC_DELIVERY")
        scope_cat = "EXPERIMENTAL_GRID_SWING" if spec.family == "EXPERIMENTAL_GRID" else "SWING_1_TO_5D"
        lane = spec.policy_lane

        cfg_dict = {
            "kind": "STAGE1_SINGLE_SIGNAL",
            "execution_profile": SWING_CANONICAL_PROFILE,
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
                "charter_group": spec.charter_group,
                "feature_role": spec.feature_role,
                "scope_category": existing.scope_category,
                "holding_horizon_days": existing.holding_horizon_days or hold_d,
                "experiment_id": existing.experiment_id,
                "deduplicated_cached": True,
                "gate_verdict": existing.gate_verdict,
                "total_trades": existing.total_trades,
                "win_rate_pct": existing.win_rate_pct,
                "gross_expectancy_pct": existing.gross_expectancy_pct,
                "net_expectancy_pct": existing.net_expectancy_pct,
                "excess_vs_placebo_gross_pct": existing.excess_vs_placebo_gross_pct,
                "excess_vs_placebo_net_pct": existing.excess_vs_placebo_net_pct,
                "cost_2x_expectancy_pct": existing.cost_2x_expectancy_pct,
                "newey_west_t": existing.newey_west_t,
                "dsr_prob": existing.dsr_prob,
                "max_drawdown_pct": existing.max_drawdown_pct,
            })
            continue

        sigs = generate_feature_signals(ind, spec.feature_code, start_date=disc_start, end_date=disc_end)
        ev_study = compute_multi_horizon_event_study(mkt, sigs, horizons=SWING_SUPPORTED_HORIZONS)

        sim_cfg = PortfolioSimConfig(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.25,
            max_positions=5,
            max_position_pct=0.15,
            max_sector_pct=0.40,
            max_hold_sessions=hold_d,
            broker_profile=broker_profile.upper(),
            settlement_mode="CNC_DELIVERY",
            enforce_pit_membership=False,
            enforce_swing_scope=True,
            start_date=disc_start,
            end_date=disc_end,
        )
        base_res = run_event_driven_portfolio_backtest(
            mkt, sigs, sim_cfg, total_trials_for_dsr=ledger.total_trials_count + 1
        )
        stress_cfg = PortfolioSimConfig(**{**sim_cfg.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})
        stress_res = run_event_driven_portfolio_backtest(mkt, sigs, stress_cfg)

        pl = placebo_map.get(f"{hold_d}D") or {"gross_expectancy_pct": 0.0, "net_expectancy_pct": 0.0}
        metrics = dict(base_res["metrics"])
        exc_gross = round(float(metrics["gross_expectancy_pct"]) - float(pl["gross_expectancy_pct"]), 4)
        exc_net = round(float(metrics["net_expectancy_pct"]) - float(pl["net_expectancy_pct"]), 4)
        metrics["placebo_gross_pct"] = pl["gross_expectancy_pct"]
        metrics["placebo_net_pct"] = pl["net_expectancy_pct"]
        metrics["excess_vs_placebo_gross_pct"] = exc_gross
        metrics["excess_vs_placebo_net_pct"] = exc_net
        metrics["cost_2x_expectancy_pct"] = stress_res["metrics"]["net_expectancy_pct"]
        metrics["cost_2x_total_return_pct"] = stress_res["metrics"]["total_return_net_pct"]
        metrics["event_study"] = ev_study
        metrics["regime_breakdown"] = base_res["regime_breakdown"]

        gate_eval = evaluate_locked_pass_gates(
            metrics,
            total_trials=ledger.total_trials_count + 1,
            settlement_mode="CNC_DELIVERY",
            history_years=span_years,
        )
        emp_status = _classify_empirical_feature(metrics, ev_study, hold_d)
        surv_flag = "SURVIVORSHIP_UPPER_BOUND"

        skeptic = {
            "auditor": "RF_INDEPENDENT_SKEPTIC_V2_SWING_LOCKED",
            "scope_compliance": f"PASS ({SWING_CANONICAL_PROFILE}, hold={hold_d}D, CNC_DELIVERY)",
            "placebo_excess_net_pct": exc_net,
            "survivorship_warning": "11 historical removed members lack OHLCV; treat excess vs matched placebo as primary truth.",
            "history_power_warning": f"{span_years}y span -> verify stability across additional cycles.",
            "verdict": "APPROVED" if (gate_eval["all_passed"] and exc_net >= 0.30) else "REJECTED",
            "failed_gates": [c["gate"] for c in gate_eval["checks"] if not c["passed"]],
        }

        rec = persist_experiment_run(
            session,
            config_hash=chash,
            experiment_kind="STAGE1_SINGLE_SIGNAL",
            strategy_family=spec.family,
            title=f"[Swing S1] {spec.canonical_name} ({hold_d}D {broker_profile.upper()})",
            hypothesis_text=spec.economic_hypothesis,
            economic_rationale=spec.description,
            policy_lane=lane,
            scope_category=scope_cat,
            execution_profile=SWING_CANONICAL_PROFILE,
            holding_horizon_days=hold_d,
            excess_vs_placebo_gross_pct=exc_gross,
            excess_vs_placebo_net_pct=exc_net,
            source_origin="LIBRARY",
            dataset_version=mkt.dataset_version,
            cost_model_version=gov.cost_model_version,
            broker_profile=broker_profile.upper(),
            settlement_mode="CNC_DELIVERY",
            universe_mode="CANONICAL_10_INDICES",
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
                "execution_profile": SWING_CANONICAL_PROFILE,
                "hold_sessions": hold_d,
                "broker_profile": broker_profile.upper(),
                "total_trades": metrics["total_trades"],
                "win_rate_pct": metrics["win_rate_pct"],
                "avg_win_pct": metrics["avg_win_pct"],
                "avg_loss_pct": metrics["avg_loss_pct"],
                "gross_expectancy_pct": metrics["gross_expectancy_pct"],
                "net_expectancy_pct": metrics["net_expectancy_pct"],
                "placebo_gross_pct": pl["gross_expectancy_pct"],
                "placebo_net_pct": pl["net_expectancy_pct"],
                "excess_vs_placebo_gross_pct": exc_gross,
                "excess_vs_placebo_net_pct": exc_net,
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
            "charter_group": spec.charter_group,
            "feature_role": spec.feature_role,
            "scope_category": scope_cat,
            "holding_horizon_days": hold_d,
            "empirical_status": emp_status,
            "experiment_id": rec.experiment_id,
            "deduplicated_cached": False,
            "gate_verdict": rec.gate_verdict,
            "total_trades": rec.total_trades,
            "win_rate_pct": rec.win_rate_pct,
            "gross_expectancy_pct": rec.gross_expectancy_pct,
            "net_expectancy_pct": rec.net_expectancy_pct,
            "excess_vs_placebo_gross_pct": exc_gross,
            "excess_vs_placebo_net_pct": exc_net,
            "cost_2x_expectancy_pct": rec.cost_2x_expectancy_pct,
            "newey_west_t": rec.newey_west_t,
            "dsr_prob": rec.dsr_prob,
            "max_drawdown_pct": rec.max_drawdown_pct,
        })

    q_map = benjamini_hochberg_fdr(p_items)
    for exp_id, qv in q_map.items():
        if qv is not None:
            er = session.get(RfExperimentRegistry, exp_id)
            if er is not None and er.bh_fdr_q is None:
                er.bh_fdr_q = qv
    session.flush()

    batch_rows.sort(
        key=lambda r: float(r.get("excess_vs_placebo_net_pct") if r.get("excess_vs_placebo_net_pct") is not None else -999.0),
        reverse=True,
    )
    return {
        "execution_profile": SWING_CANONICAL_PROFILE,
        "batch_count": len(batch_rows),
        "global_total_trials": ledger.total_trials_count,
        "dataset_version": mkt.dataset_version,
        "broker_profile": broker_profile.upper(),
        "placebo_benchmarks": placebo_map,
        "discovery_window": [disc_start.isoformat(), disc_end.isoformat()],
        "rows": batch_rows,
    }
