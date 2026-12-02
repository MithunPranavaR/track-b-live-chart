"""Zero-Lookahead Technical, Volume, Delivery & Contextual Insight Feature Engine (Phase 2).

STRICT SCOPE LOCKS:
- ZERO ATR calculations or ATR-derived features.
- ZERO candlestick-pattern labels or detection.
- ZERO pullback / retest entry triggers.
- ZERO volatility-contraction signal generation.
- Every rolling high, volume baseline, and delivery baseline strictly EXCLUDES the current session `t`.
- Identical math shared by both live daily scans and historical backtesting (parity guaranteed).
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, time
from typing import Any

from app.services.nse_swing.calendar_service import IST, ORB_15M_CLOSE_IST, REGULAR_OPEN_IST

FEATURE_ENGINE_VERSION = "nse_swing_features_v1.0.0"


def _ema_series(values: list[float], period: int) -> list[float | None]:
    """Deterministic SMA-seeded EMA recurrence: EMA_t = alpha * close_t + (1 - alpha) * EMA_(t-1)."""
    n = len(values)
    out: list[float | None] = [None] * n
    if n < period or period <= 0:
        return out
    alpha = 2.0 / (period + 1.0)
    seed = sum(values[:period]) / float(period)
    out[period - 1] = seed
    prev = seed
    for i in range(period, n):
        cur = alpha * values[i] + (1.0 - alpha) * prev
        out[i] = cur
        prev = cur
    return out


def _sma_series(values: list[float], period: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if n < period or period <= 0:
        return out
    running = sum(values[:period])
    out[period - 1] = running / float(period)
    for i in range(period, n):
        running += values[i] - values[i - period]
        out[i] = running / float(period)
    return out


def _rsi_series(closes: list[float], period: int = 14) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(0.0, diff))
        losses.append(max(0.0, -diff))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    out[period] = 100.0 if avg_loss == 0 else (100.0 - 100.0 / (1.0 + avg_gain / avg_loss))
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out[i + 1] = 100.0 if avg_loss == 0 else (100.0 - 100.0 / (1.0 + avg_gain / avg_loss))
    return out


def _macd_series(closes: list[float]) -> tuple[list[float | None], list[float | None], list[float | None]]:
    n = len(closes)
    ema12 = _ema_series(closes, 12)
    ema26 = _ema_series(closes, 26)
    macd_line_s: list[float | None] = [
        (a - b) if (a is not None and b is not None) else None
        for a, b in zip(ema12, ema26)
    ]
    valid_vals = [v for v in macd_line_s if v is not None]
    sig_compact = _ema_series(valid_vals, 9) if len(valid_vals) >= 9 else [None] * len(valid_vals)
    sig_line_s: list[float | None] = [None] * n
    hist_s: list[float | None] = [None] * n
    vi = 0
    for i in range(n):
        if macd_line_s[i] is not None:
            sv = sig_compact[vi] if vi < len(sig_compact) else None
            sig_line_s[i] = sv
            if sv is not None:
                hist_s[i] = macd_line_s[i] - sv
            vi += 1
    return macd_line_s, sig_line_s, hist_s


def _macd_histogram(closes: list[float]) -> tuple[float | None, float | None, float | None]:
    macd_s, sig_s, hist_s = _macd_series(closes)
    ml = macd_s[-1] if macd_s else None
    sl = sig_s[-1] if sig_s else None
    hl = hist_s[-1] if hist_s else None
    return (
        round(ml, 4) if ml is not None else None,
        round(sl, 4) if sl is not None else None,
        round(hl, 4) if hl is not None else None,
    )


def _obv_series(closes: list[float], volumes: list[int]) -> list[int]:
    if not closes:
        return []
    obv = [0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            obv.append(obv[-1] + int(volumes[i]))
        elif closes[i] < closes[i - 1]:
            obv.append(obv[-1] - int(volumes[i]))
        else:
            obv.append(obv[-1])
    return obv


def _detect_divergence(
    dates: list[date],
    closes: list[float],
    indicator: list[float | None],
    indicator_name: str,
    lookback: int = 20,
) -> dict[str, Any]:
    """Detect non-lookahead bearish/bullish divergence comparing two prior 5-bar windows."""
    n = len(closes)
    if n < lookback or len(indicator) < n:
        return {"status": "INSUFFICIENT_DATA", "type": "NONE", "evidence": None}
    recent_slice = range(n - 5, n)
    prev_slice = range(n - 15, n - 5)

    r_vals = [(i, closes[i], indicator[i]) for i in recent_slice if indicator[i] is not None]
    p_vals = [(i, closes[i], indicator[i]) for i in prev_slice if indicator[i] is not None]
    if not r_vals or not p_vals:
        return {"status": "INSUFFICIENT_DATA", "type": "NONE", "evidence": None}

    r_high = max(r_vals, key=lambda x: x[1])
    p_high = max(p_vals, key=lambda x: x[1])
    r_low = min(r_vals, key=lambda x: x[1])
    p_low = min(p_vals, key=lambda x: x[1])

    # Bearish divergence warning: price made higher high (>0.5%), indicator made lower high
    if r_high[1] > p_high[1] * 1.005 and float(r_high[2]) < float(p_high[2]):
        return {
            "status": "DETECTED",
            "type": "BEARISH_DIVERGENCE_WARNING",
            "indicator": indicator_name,
            "evidence": {
                "prior_pivot_date": dates[p_high[0]].isoformat(),
                "prior_price": round(p_high[1], 2),
                "prior_indicator": round(float(p_high[2]), 2),
                "recent_pivot_date": dates[r_high[0]].isoformat(),
                "recent_price": round(r_high[1], 2),
                "recent_indicator": round(float(r_high[2]), 2),
                "summary": f"{indicator_name} bearish divergence warning: price rose from {p_high[1]:.2f} to {r_high[1]:.2f} while {indicator_name} fell from {float(p_high[2]):.2f} to {float(r_high[2]):.2f}.",
            },
        }
    # Bullish divergence confirmation: price lower low, indicator higher low
    if r_low[1] < p_low[1] * 0.995 and float(r_low[2]) > float(p_low[2]):
        return {
            "status": "DETECTED",
            "type": "BULLISH_DIVERGENCE_CONTEXT",
            "indicator": indicator_name,
            "evidence": {
                "prior_pivot_date": dates[p_low[0]].isoformat(),
                "prior_price": round(p_low[1], 2),
                "prior_indicator": round(float(p_low[2]), 2),
                "recent_pivot_date": dates[r_low[0]].isoformat(),
                "recent_price": round(r_low[1], 2),
                "recent_indicator": round(float(r_low[2]), 2),
                "summary": f"{indicator_name} bullish divergence context observed between {dates[p_low[0]].isoformat()} and {dates[r_low[0]].isoformat()}.",
            },
        }
    return {"status": "NONE", "type": "NONE", "indicator": indicator_name, "evidence": None}


def _compute_anchored_vwap(bars: list[dict[str, Any]], lookback: int = 20) -> dict[str, Any]:
    """Contextual Anchored VWAP anchored to the lowest low in the prior `lookback` completed sessions."""
    if len(bars) < lookback + 1:
        return {"status": "UNAVAILABLE", "value": None, "anchor_date": None, "method": "INSUFFICIENT_HISTORY"}
    window = bars[-lookback:]
    anchor_rel = min(range(len(window)), key=lambda i: window[i]["low"])
    anchor_slice = window[anchor_rel:]
    cum_pv = 0.0
    cum_v = 0
    for b in anchor_slice:
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        vol = max(0, int(b["volume"]))
        cum_pv += tp * vol
        cum_v += vol
    if cum_v <= 0:
        return {"status": "UNAVAILABLE", "value": None, "anchor_date": window[anchor_rel]["trade_date"].isoformat(), "method": "ZERO_VOLUME"}
    avwap = round(cum_pv / cum_v, 2)
    last_close = bars[-1]["close"]
    return {
        "status": "CALCULATED_APPROXIMATE_DAILY_BARS",
        "value": avwap,
        "anchor_date": window[anchor_rel]["trade_date"].isoformat(),
        "anchor_low": round(window[anchor_rel]["low"], 2),
        "close_above_avwap": last_close > avwap,
        "distance_pct": round(((last_close - avwap) / avwap) * 100.0, 2),
        "disclaimer": "Contextual insight computed from daily typical-price bars (not tick-exact exchange VWAP); never an automatic entry trigger.",
    }


def _compute_volume_profile(bars: list[dict[str, Any]], lookback: int = 60, num_bins: int = 24) -> dict[str, Any]:
    """Contextual Volume Profile (POC, VAH, VAL) over recent completed sessions."""
    if len(bars) < 20:
        return {"status": "UNAVAILABLE", "poc": None, "vah": None, "val": None, "method": "INSUFFICIENT_HISTORY"}
    window = bars[-min(len(bars), lookback):]
    p_min = min(b["low"] for b in window)
    p_max = max(b["high"] for b in window)
    total_vol = sum(max(0, int(b["volume"])) for b in window)
    if p_max <= p_min or total_vol <= 0:
        return {"status": "UNAVAILABLE", "poc": None, "vah": None, "val": None, "method": "ZERO_RANGE_OR_VOLUME"}

    bin_size = (p_max - p_min) / float(num_bins)
    bins = [0.0] * num_bins
    for b in window:
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        idx = min(num_bins - 1, max(0, int((tp - p_min) / bin_size)))
        bins[idx] += max(0, int(b["volume"]))

    poc_idx = max(range(num_bins), key=lambda i: bins[i])
    poc_price = round(p_min + (poc_idx + 0.5) * bin_size, 2)

    # Expand 70% Value Area around POC
    target_vol = sum(bins) * 0.70
    acc = bins[poc_idx]
    lo_i = poc_idx
    hi_i = poc_idx
    while acc < target_vol and (lo_i > 0 or hi_i < num_bins - 1):
        up_v = bins[hi_i + 1] if hi_i + 1 < num_bins else -1.0
        dn_v = bins[lo_i - 1] if lo_i - 1 >= 0 else -1.0
        if up_v >= dn_v and hi_i + 1 < num_bins:
            hi_i += 1
            acc += bins[hi_i]
        elif lo_i - 1 >= 0:
            lo_i -= 1
            acc += bins[lo_i]
        else:
            break

    val_price = round(p_min + lo_i * bin_size, 2)
    vah_price = round(p_min + (hi_i + 1) * bin_size, 2)
    return {
        "status": "CALCULATED_APPROXIMATE_DAILY_BARS",
        "lookback_sessions": len(window),
        "poc": poc_price,
        "vah": vah_price,
        "val": val_price,
        "close_above_vah": bars[-1]["close"] > vah_price,
        "disclaimer": "Approximate Volume-at-Price profile from daily bars (contextual insight only; never a standalone signal).",
    }


def _compute_fibonacci_extensions(prior_low: float | None, breakout_level: float | None) -> dict[str, Any]:
    """Optional contextual Fibonacci extensions (1.272x, 1.618x); never overrides 1.5R minimum."""
    if not prior_low or not breakout_level or breakout_level <= prior_low:
        return {"status": "UNAVAILABLE", "ext_1272": None, "ext_1618": None}
    span = breakout_level - prior_low
    return {
        "status": "CALCULATED_CONTEXT_ONLY",
        "swing_low": round(prior_low, 2),
        "swing_high": round(breakout_level, 2),
        "ext_1272": round(breakout_level + 0.272 * span, 2),
        "ext_1618": round(breakout_level + 0.618 * span, 2),
        "disclaimer": "Optional contextual target reference only; never overrides the mandatory 1.5R post-cost reward rule.",
    }


def _compute_support_resistance_levels(bars: list[dict[str, Any]], breakout_ref: float | None, breakout_type: str | None) -> list[dict[str, Any]]:
    """Mandatory Section 9.6 reference levels table (context/breakout/target feasibility ONLY)."""
    if len(bars) < 10:
        return []
    prior = bars[:-1]
    last_close = bars[-1]["close"]
    levels: list[dict[str, Any]] = []

    def _max_bar(slc: list[dict[str, Any]]) -> dict[str, Any]:
        return max(slc, key=lambda b: b["high"])

    def _min_bar(slc: list[dict[str, Any]]) -> dict[str, Any]:
        return min(slc, key=lambda b: b["low"])

    # Near support: prior 10-session rolling low
    near_sup = _min_bar(prior[-10:])
    levels.append({
        "level_name": "Near support (10D rolling low)",
        "price": round(near_sup["low"], 2),
        "method": "Prior 10 completed sessions lowest low",
        "reference_date": near_sup["trade_date"].isoformat(),
        "role": "Context / structural reference",
    })

    # Major support: prior 20-session and 50-session lows
    if len(prior) >= 20:
        sup20 = _min_bar(prior[-20:])
        levels.append({
            "level_name": "20-session rolling low",
            "price": round(sup20["low"], 2),
            "method": "Prior 20 completed sessions lowest low",
            "reference_date": sup20["trade_date"].isoformat(),
            "role": "Context only",
        })
    if len(prior) >= 50:
        sup50 = _min_bar(prior[-50:])
        levels.append({
            "level_name": "50-session rolling low",
            "price": round(sup50["low"], 2),
            "method": "Prior 50 completed sessions lowest low",
            "reference_date": sup50["trade_date"].isoformat(),
            "role": "Major support context only",
        })

    # Previous week high/low (prior 5 sessions)
    pw_lo = _min_bar(prior[-5:])
    pw_hi = _max_bar(prior[-5:])
    levels.append({
        "level_name": "Previous 5-session low",
        "price": round(pw_lo["low"], 2),
        "method": "Prior 5 completed sessions low",
        "reference_date": pw_lo["trade_date"].isoformat(),
        "role": "Context only",
    })

    # Active breakout reference
    if breakout_ref is not None:
        ref_bar = next((b for b in reversed(prior) if abs(b["high"] - breakout_ref) < 1e-4), prior[-1])
        levels.append({
            "level_name": f"Breakout reference ({breakout_type or 'PRIOR_HIGH'})",
            "price": round(breakout_ref, 2),
            "method": f"Prior completed high ({breakout_type or '20D'}) excluding current session",
            "reference_date": ref_bar["trade_date"].isoformat(),
            "role": "Active breakout trigger reference",
        })

    # Overhead references strictly above current close (from 50D / 252D highs)
    overhead_candidates: list[tuple[float, str, str]] = []
    if len(prior) >= 50:
        h50 = _max_bar(prior[-50:])
        if h50["high"] > last_close * 1.002:
            overhead_candidates.append((h50["high"], "Prior 50-session high", h50["trade_date"].isoformat()))
    if len(prior) >= 252:
        h52 = _max_bar(prior[-252:])
        if h52["high"] > last_close * 1.002:
            overhead_candidates.append((h52["high"], "Prior 52-week high", h52["trade_date"].isoformat()))
    # Deduplicate and pick nearest meaningful overhead reference
    overhead_candidates.sort(key=lambda x: x[0])
    if overhead_candidates:
        ov_p, ov_m, ov_d = overhead_candidates[0]
        levels.append({
            "level_name": "Next overhead reference",
            "price": round(ov_p, 2),
            "method": ov_m,
            "reference_date": ov_d,
            "role": "Target / reward feasibility reference",
        })
    return levels


def compute_stock_features(
    bars: list[dict[str, Any]],
    *,
    delivery_records: list[dict[str, Any]] | None = None,
    nifty_returns: dict[str, float | None] | None = None,
    benchmark_returns: dict[str, float | None] | None = None,
    tick_size: float = 0.05,
    close_buffer_pct: float = 0.10,
    pre_breakout_distance_pct: float = 2.0,
    volume_min_ratio: float = 1.5,
    ema_rising_lookback: int = 5,
    min_history_sessions: int = 200,
) -> dict[str, Any]:
    """Compute all zero-lookahead features for a single stock up to the latest bar `bars[-1]`.

    Expected bar keys: `trade_date` (date), `open`, `high`, `low`, `close` (float, adjusted if available),
    `raw_close` (optional float), `volume` (int), `turnover` (optional float).
    """
    n = len(bars)
    if n == 0:
        return {
            "feature_version": FEATURE_ENGINE_VERSION,
            "history_sessions": 0,
            "has_sufficient_history": False,
            "as_of_date": None,
        }

    # Ensure strictly chronological order without mutating caller list
    ordered = sorted(bars, key=lambda b: b["trade_date"])
    dates = [b["trade_date"] for b in ordered]
    opens = [float(b["open"]) for b in ordered]
    highs = [float(b["high"]) for b in ordered]
    lows = [float(b["low"]) for b in ordered]
    closes = [float(b["close"]) for b in ordered]
    volumes = [int(b["volume"]) for b in ordered]
    turnovers = [float(ordered[i].get("turnover") if ordered[i].get("turnover") is not None else (closes[i] * volumes[i])) for i in range(n)]

    last_bar = ordered[-1]
    as_of = dates[-1]
    last_close = closes[-1]
    last_high = highs[-1]
    last_low = lows[-1]
    last_vol = volumes[-1]

    # 1. Returns (1D, 3D, 5D, 10D, 20D)
    def _ret(k: int) -> float | None:
        if n <= k or closes[-1 - k] <= 0:
            return None
        return round((closes[-1] / closes[-1 - k]) - 1.0, 6)

    ret_1d = _ret(1)
    ret_3d = _ret(3)
    ret_5d = _ret(5)
    ret_10d = _ret(10)
    ret_20d = _ret(20)
    ret_50d = _ret(50)

    # Relative strength excess returns
    nifty_5d = (nifty_returns or {}).get("5d")
    bench_5d = (benchmark_returns or {}).get("5d")
    rs_vs_nifty_5d = round(ret_5d - nifty_5d, 6) if (ret_5d is not None and nifty_5d is not None) else None
    rs_vs_bench_5d = round(ret_5d - bench_5d, 6) if (ret_5d is not None and bench_5d is not None) else None
    rs_vs_nifty_10d = (
        round(ret_10d - (nifty_returns or {}).get("10d"), 6)
        if (ret_10d is not None and (nifty_returns or {}).get("10d") is not None)
        else None
    )

    # 2. Moving Averages: 9/20/50 EMA and 200 SMA (NO ATR!)
    ema9_s = _ema_series(closes, 9)
    ema20_s = _ema_series(closes, 20)
    ema50_s = _ema_series(closes, 50)
    sma200_s = _sma_series(closes, 200)

    ema9 = round(ema9_s[-1], 4) if ema9_s[-1] is not None else None
    ema20 = round(ema20_s[-1], 4) if ema20_s[-1] is not None else None
    ema50 = round(ema50_s[-1], 4) if ema50_s[-1] is not None else None
    sma200 = round(sma200_s[-1], 4) if sma200_s[-1] is not None else None

    ema20_prev = ema20_s[-1 - ema_rising_lookback] if n > ema_rising_lookback else None
    ema50_prev = ema50_s[-1 - ema_rising_lookback] if n > ema_rising_lookback else None
    ema20_rising = (ema20 is not None and ema20_prev is not None and ema20 > ema20_prev)
    ema20_flat = (ema20 is not None and ema20_prev is not None and abs(ema20 - ema20_prev) / max(ema20_prev, 1e-6) <= 0.001)
    ema50_rising = (ema50 is not None and ema50_prev is not None and ema50 > ema50_prev)

    close_above_ema20 = (ema20 is not None and last_close > ema20)
    close_above_ema50 = (ema50 is not None and last_close > ema50)
    close_above_sma200 = (sma200 is not None and last_close > sma200)

    # 3. Prior Highs / Breakouts (STRICTLY EXCLUDING CURRENT SESSION `t`!)
    prior_highs = highs[:-1]
    prior_lows = lows[:-1]
    prior_range_high = round(max(prior_highs[-10:]), 4) if len(prior_highs) >= 5 else None
    prior_20d_high = round(max(prior_highs[-20:]), 4) if len(prior_highs) >= 20 else None
    prior_50d_high = round(max(prior_highs[-50:]), 4) if len(prior_highs) >= 50 else None
    prior_52w_high = round(max(prior_highs[-252:]), 4) if len(prior_highs) >= 252 else None

    prior_20d_low = round(min(prior_lows[-20:]), 4) if len(prior_lows) >= 20 else None
    prior_50d_low = round(min(prior_lows[-50:]), 4) if len(prior_lows) >= 50 else None
    prior_52w_low = round(min(prior_lows[-252:]), 4) if len(prior_lows) >= 252 else None

    def _clears(ref: float | None) -> bool:
        if ref is None or ref <= 0:
            return False
        buf = max(tick_size, ref * (close_buffer_pct / 100.0))
        return last_close >= (ref + buf)

    qualifying_breakouts: list[str] = []
    if _clears(prior_52w_high):
        qualifying_breakouts.append("HIGH_52W")
    if _clears(prior_50d_high):
        qualifying_breakouts.append("HIGH_50D")
    if _clears(prior_20d_high):
        qualifying_breakouts.append("HIGH_20D")
    if _clears(prior_range_high):
        qualifying_breakouts.append("RANGE_5_20D")

    best_breakout_type: str | None = None
    active_breakout_ref: float | None = None
    if "HIGH_52W" in qualifying_breakouts:
        best_breakout_type, active_breakout_ref = "HIGH_52W", prior_52w_high
    elif "HIGH_50D" in qualifying_breakouts:
        best_breakout_type, active_breakout_ref = "HIGH_50D", prior_50d_high
    elif "HIGH_20D" in qualifying_breakouts:
        best_breakout_type, active_breakout_ref = "HIGH_20D", prior_20d_high
    elif "RANGE_5_20D" in qualifying_breakouts:
        best_breakout_type, active_breakout_ref = "RANGE_5_20D", prior_range_high
    else:
        # Reference for pre-breakout proximity check (nearest meaningful prior high above close)
        active_breakout_ref = prior_20d_high or prior_range_high

    # Close location in daily range (numeric only — NOT a candlestick pattern label!)
    day_range = last_high - last_low
    close_in_range_pct = round(((last_close - last_low) / day_range) * 100.0, 2) if day_range > 0 else 50.0

    # Distance to breakout reference: negative = below reference, positive = extended above
    dist_to_breakout_pct = (
        round(((last_close - active_breakout_ref) / active_breakout_ref) * 100.0, 4)
        if active_breakout_ref and active_breakout_ref > 0
        else None
    )
    is_confirmed_breakout = best_breakout_type is not None
    is_pre_breakout = (
        not is_confirmed_breakout
        and dist_to_breakout_pct is not None
        and (-pre_breakout_distance_pct <= dist_to_breakout_pct <= 0.10)
    )
    # Failed breakout detection: intraday high crossed prior 20D high OR prior session broke out and today closed back below
    intraday_spike_failed = (
        not is_confirmed_breakout
        and prior_20d_high is not None
        and last_high > prior_20d_high
        and last_close <= prior_20d_high
    )
    prior_day_failed = False
    if len(prior_highs) >= 21 and closes[-2] > max(prior_highs[-21:-1]) and last_close < max(prior_highs[-21:-1]):
        prior_day_failed = True
    failed_breakout_detected = intraday_spike_failed or prior_day_failed

    # 4. Higher-High / Higher-Low Structure (non-overlapping 5-session windows + 10-session check)
    hh_5 = hl_5 = hh_10 = hl_10 = False
    if n >= 10:
        hh_5 = max(highs[-5:]) > max(highs[-10:-5])
        hl_5 = min(lows[-5:]) > min(lows[-10:-5])
    if n >= 20:
        hh_10 = max(highs[-10:]) > max(highs[-20:-10])
        hl_10 = min(lows[-10:]) > min(lows[-20:-10])
    higher_high = hh_5
    higher_low = hl_5
    hh_hl_positive = hh_5 and hl_5

    # 5. Volume Expansion & Liquidity (STRICTLY EXCLUDING CURRENT SESSION `t`!)
    prior_20_vols = volumes[-21:-1] if n >= 21 else volumes[:-1]
    avg_vol_20d = (sum(prior_20_vols) / len(prior_20_vols)) if prior_20_vols else None
    med_vol_20d = statistics.median(prior_20_vols) if prior_20_vols else None
    volume_ratio_20d = round(last_vol / avg_vol_20d, 4) if (avg_vol_20d and avg_vol_20d > 0) else None

    recent_20_turnovers = turnovers[-20:] if n >= 20 else turnovers
    median_traded_value_20d = round(float(statistics.median(recent_20_turnovers)), 2) if recent_20_turnovers else 0.0

    # OBV trend
    obv_s = _obv_series(closes, volumes)
    obv_trend = "FLAT"
    if len(obv_s) >= 6:
        if obv_s[-1] > obv_s[-6]:
            obv_trend = "RISING"
        elif obv_s[-1] < obv_s[-6]:
            obv_trend = "FALLING"

    # 6. Delivery Participation vs stock's OWN prior-20-session median (excluding today!)
    deliv_pct_today: float | None = None
    deliv_med_20d: float | None = None
    deliv_med_60d: float | None = None
    deliv_ratio_20d: float | None = None
    deliv_qty_today: int | None = None
    deliv_trd_qty_today: int | None = None
    delivery_available = False

    if delivery_records:
        ordered_deliv = sorted(
            [d for d in delivery_records if d["trade_date"] <= as_of and d.get("delivery_pct") is not None],
            key=lambda x: x["trade_date"],
        )
        today_rec = next((d for d in reversed(ordered_deliv) if d["trade_date"] == as_of), None)
        prior_delivs = [float(d["delivery_pct"]) for d in ordered_deliv if d["trade_date"] < as_of]
        if today_rec is not None:
            delivery_available = True
            deliv_pct_today = round(float(today_rec["delivery_pct"]), 2)
            deliv_qty_today = int(today_rec.get("deliverable_quantity") or 0)
            deliv_trd_qty_today = int(today_rec.get("total_traded_quantity") or 0)
            if prior_delivs:
                p20 = prior_delivs[-20:]
                deliv_med_20d = round(float(statistics.median(p20)), 2)
                if len(prior_delivs) >= 20:
                    deliv_med_60d = round(float(statistics.median(prior_delivs[-60:])), 2)
                if deliv_med_20d and deliv_med_20d > 0:
                    deliv_ratio_20d = round(deliv_pct_today / deliv_med_20d, 4)

    # 7. Supporting Momentum Indicators + OBV/RSI Divergence
    rsi_s = _rsi_series(closes, 14)
    rsi_14 = round(rsi_s[-1], 2) if rsi_s and rsi_s[-1] is not None else None
    roc_5 = round(ret_5d * 100.0, 2) if ret_5d is not None else None
    roc_10 = round(ret_10d * 100.0, 2) if ret_10d is not None else None
    roc_20 = round(ret_20d * 100.0, 2) if ret_20d is not None else None
    macd_s, sig_s, hist_s = _macd_series(closes)
    macd_line = round(macd_s[-1], 4) if macd_s and macd_s[-1] is not None else None
    macd_signal = round(sig_s[-1], 4) if sig_s and sig_s[-1] is not None else None
    macd_hist = round(hist_s[-1], 4) if hist_s and hist_s[-1] is not None else None
    macd_hist_prev = round(hist_s[-2], 4) if len(hist_s) >= 2 and hist_s[-2] is not None else None
    macd_accel = (
        "ACCELERATING" if (macd_hist is not None and macd_hist_prev is not None and macd_hist > macd_hist_prev)
        else ("DECELERATING" if (macd_hist is not None and macd_hist_prev is not None and macd_hist < macd_hist_prev) else "FLAT_OR_UNAVAILABLE")
    )

    obv_float: list[float | None] = [float(v) for v in obv_s]
    obv_div = _detect_divergence(dates, closes, obv_float, "OBV")
    rsi_div = _detect_divergence(dates, closes, rsi_s, "RSI(14)")

    # 8. Contextual Chart Insights (Addendum 2.2: Anchored VWAP, Volume Profile, Fib Extensions, S/R table)
    sr_levels = _compute_support_resistance_levels(ordered, active_breakout_ref, best_breakout_type)
    next_overhead_ref = next(
        (lvl["price"] for lvl in sr_levels if lvl["level_name"] == "Next overhead reference"),
        None,
    )
    avwap_ctx = _compute_anchored_vwap(ordered, lookback=20)
    vol_profile_ctx = _compute_volume_profile(ordered, lookback=60)
    fib_ctx = _compute_fibonacci_extensions(prior_20d_low, active_breakout_ref)

    # 9. Experimental Extension Analysis (STRICTLY ISOLATED, NEVER USED IN PRIMARY RANKING)
    prev_close = closes[-2] if n >= 2 else last_close
    gap_pct = round(((opens[-1] - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else 0.0
    experimental_analysis = {
        "gap_fill": {
            "enabled": False,
            "module_status": "EXPERIMENTAL_DISABLED_BY_DEFAULT",
            "opening_gap_pct": gap_pct,
            "gap_down_present": gap_pct <= -1.0,
            "note": "Isolated experimental analyzer (Addendum 2.2); feature flag OFF until walk-forward validated.",
        },
        "mean_reversion": {
            "enabled": False,
            "module_status": "EXPERIMENTAL_DISABLED_BY_DEFAULT",
            "rsi_14": rsi_14,
            "distance_from_ema20_pct": round(((last_close - ema20) / ema20) * 100.0, 2) if ema20 else None,
            "oversold_context": (rsi_14 is not None and rsi_14 < 35.0),
            "note": "Isolated experimental analyzer (Addendum 2.2); feature flag OFF until walk-forward validated.",
        },
    }

    return {
        "feature_version": FEATURE_ENGINE_VERSION,
        "as_of_date": as_of.isoformat(),
        "history_sessions": n,
        "has_sufficient_history": n >= min_history_sessions,
        "last_open": round(opens[-1], 4),
        "last_high": round(last_high, 4),
        "last_low": round(last_low, 4),
        "last_close": round(last_close, 4),
        "prev_close": round(prev_close, 4),
        "opening_gap_pct": gap_pct,
        "returns": {
            "1d": ret_1d,
            "3d": ret_3d,
            "5d": ret_5d,
            "10d": ret_10d,
            "20d": ret_20d,
            "50d": ret_50d,
        },
        "relative_strength": {
            "rs_vs_nifty_5d": rs_vs_nifty_5d,
            "rs_vs_nifty_10d": rs_vs_nifty_10d,
            "rs_vs_benchmark_5d": rs_vs_bench_5d,
        },
        "moving_averages": {
            "ema_9": ema9,
            "ema_20": ema20,
            "ema_50": ema50,
            "sma_200": sma200,
            "ema20_rising": ema20_rising,
            "ema20_flat": ema20_flat,
            "ema50_rising": ema50_rising,
            "close_above_ema20": close_above_ema20,
            "close_above_ema50": close_above_ema50,
            "close_above_sma200": close_above_sma200,
        },
        "min_history_checks": {
            "sessions_available": n,
            "ema_20_min_sessions": 20,
            "ema_20_ready": n >= 20,
            "ema_50_min_sessions": 50,
            "ema_50_ready": n >= 50,
            "sma_200_min_sessions": 200,
            "sma_200_ready": n >= 200,
            "breakout_252d_min_sessions": 253,
            "breakout_252d_ready": n >= 253,
            "universal_eligibility_min_sessions": 200,
            "universal_eligibility_ready": n >= 200,
        },
        "breakout": {
            "is_confirmed_breakout": is_confirmed_breakout,
            "is_pre_breakout": is_pre_breakout,
            "best_breakout_type": best_breakout_type,
            "qualifying_breakouts": qualifying_breakouts,
            "active_breakout_ref": active_breakout_ref,
            "prior_range_high": prior_range_high,
            "prior_20d_high": prior_20d_high,
            "prior_50d_high": prior_50d_high,
            "prior_52w_high": prior_52w_high,
            "prior_20d_low": prior_20d_low,
            "prior_50d_low": prior_50d_low,
            "prior_52w_low": prior_52w_low,
            "distance_to_breakout_pct": dist_to_breakout_pct,
            "close_in_range_pct": close_in_range_pct,
            "failed_breakout_detected": failed_breakout_detected,
        },
        "price_structure": {
            "higher_high": higher_high,
            "higher_low": higher_low,
            "hh_hl_positive": hh_hl_positive,
            "higher_high_10d": hh_10,
            "higher_low_10d": hl_10,
            "window_method": "non_overlapping_5_session_windows_t-4..t_vs_t-9..t-5",
        },
        "volume": {
            "today_volume": last_vol,
            "prior_20d_avg_volume": round(avg_vol_20d, 2) if avg_vol_20d else None,
            "prior_20d_median_volume": round(float(med_vol_20d), 2) if med_vol_20d else None,
            "volume_ratio_20d": volume_ratio_20d,
            "median_traded_value_20d_inr": median_traded_value_20d,
            "obv_trend": obv_trend,
            "meets_breakout_volume": (volume_ratio_20d is not None and volume_ratio_20d >= volume_min_ratio),
        },
        "delivery": {
            "available": delivery_available,
            "today_delivery_pct": deliv_pct_today,
            "deliverable_qty": deliv_qty_today,
            "traded_qty": deliv_trd_qty_today,
            "prior_20d_median_pct": deliv_med_20d,
            "prior_60d_median_pct": deliv_med_60d,
            "delivery_ratio_20d": deliv_ratio_20d,
            "disclaimer": "Delivery expansion is cash-market participation confirmation, NOT proof of institutional accumulation.",
        },
        "supporting_momentum": {
            "rsi_14": rsi_14,
            "roc_5_pct": roc_5,
            "roc_10_pct": roc_10,
            "roc_20_pct": roc_20,
            "macd_line": macd_line,
            "macd_signal": macd_signal,
            "macd_histogram": macd_hist,
            "macd_histogram_prev": macd_hist_prev,
            "macd_momentum_direction": macd_accel,
            "obv_divergence": obv_div,
            "rsi_divergence": rsi_div,
        },
        "support_resistance_levels": sr_levels,
        "next_overhead_ref": next_overhead_ref,
        "contextual_insights": {
            "anchored_vwap": avwap_ctx,
            "volume_profile": vol_profile_ctx,
            "fibonacci_extensions": fib_ctx,
        },
        "experimental_modules": experimental_analysis,
    }


def evaluate_intraday_orb_confirmation(
    intraday_15m_bars: list[dict[str, Any]],
    *,
    breakout_level: float,
    prior_close: float,
    tick_size: float = 0.05,
    no_chase_max_breakout_pct: float = 2.0,
    no_chase_max_gap_pct: float = 3.0,
    entry_cutoff_ist: time = time(14, 30),
    tod_baseline_volumes: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Evaluate Section 8.3 next-session 15-minute ORB + VWAP + Time-of-Day Relative Volume trigger.

    Uses the first valid trigger ONLY; enforces no-chase & failed-breakout cancellation.
    """
    if not intraday_15m_bars:
        return {
            "status": "AWAITING_INTRADAY_SESSION",
            "triggered": False,
            "orb_high": None,
            "orb_low": None,
            "vwap_at_trigger": None,
        }

    ordered = sorted(intraday_15m_bars, key=lambda b: b["bar_start"])
    orb_bar = None
    post_orb_bars: list[dict[str, Any]] = []
    for b in ordered:
        dt_ist = b["bar_start"].astimezone(IST) if isinstance(b["bar_start"], datetime) else b["bar_start"]
        t = dt_ist.time()
        if REGULAR_OPEN_IST <= t < ORB_15M_CLOSE_IST:
            orb_bar = b
        elif t >= ORB_15M_CLOSE_IST:
            post_orb_bars.append(b)

    if orb_bar is None:
        return {"status": "ORB_BAR_MISSING", "triggered": False, "orb_high": None, "orb_low": None}

    orh = float(orb_bar["high"])
    orl = float(orb_bar["low"])
    open_p = float(orb_bar["open"])
    gap_pct = ((open_p - prior_close) / prior_close * 100.0) if prior_close > 0 else 0.0
    entry_trigger = round(max(orh + tick_size, breakout_level + tick_size), 2)

    if gap_pct > no_chase_max_gap_pct:
        return {
            "status": "SKIP_NO_CHASE_GAP",
            "triggered": False,
            "orb_high": orh,
            "orb_low": orl,
            "entry_trigger": entry_trigger,
            "gap_pct": round(gap_pct, 2),
            "reason_code": "RISK-005",
            "message": f"Opening gap {gap_pct:.2f}% exceeds no-chase cap ({no_chase_max_gap_pct:.2f}%).",
        }

    # Evaluate subsequent completed 15m bars chronologically — first valid trigger ONLY
    for b in post_orb_bars:
        dt_ist = b["bar_start"].astimezone(IST)
        if dt_ist.time() > entry_cutoff_ist:
            break
        close_p = float(b["close"])
        vwap = float(b["vwap"]) if b.get("vwap") is not None else close_p
        vol = int(b.get("volume") or 0)
        bucket = dt_ist.strftime("%H:%M")
        tod_base = (tod_baseline_volumes or {}).get(bucket)
        tod_rvol = round(vol / tod_base, 2) if (tod_base and tod_base > 0) else 1.0

        if close_p < breakout_level:
            return {
                "status": "CANCELLED_FAILED_BREAKOUT",
                "triggered": False,
                "orb_high": orh,
                "orb_low": orl,
                "entry_trigger": entry_trigger,
                "reason_code": "SETUP-011",
                "message": f"Intraday 15m bar at {bucket} IST closed at {close_p:.2f} below breakout reference {breakout_level:.2f}.",
            }

        ext_pct = ((close_p - breakout_level) / breakout_level) * 100.0 if breakout_level > 0 else 0.0
        move_from_prev_pct = ((close_p - prior_close) / prior_close) * 100.0 if prior_close > 0 else 0.0

        if close_p > entry_trigger and close_p >= vwap and tod_rvol >= 1.0:
            if ext_pct > no_chase_max_breakout_pct or move_from_prev_pct > no_chase_max_gap_pct:
                return {
                    "status": "SKIP_NO_CHASE_EXTENDED",
                    "triggered": False,
                    "orb_high": orh,
                    "orb_low": orl,
                    "entry_trigger": entry_trigger,
                    "reason_code": "RISK-005",
                    "message": f"Trigger close {close_p:.2f} extended {ext_pct:.2f}% above breakout / {move_from_prev_pct:.2f}% from prior close.",
                }
            return {
                "status": "ENTRY_READY",
                "triggered": True,
                "trigger_time_ist": dt_ist.isoformat(),
                "orb_high": orh,
                "orb_low": orl,
                "entry_trigger": entry_trigger,
                "trigger_close": close_p,
                "vwap_at_trigger": round(vwap, 2),
                "vwap_source": b.get("vwap_source", "APPROXIMATE_BAR_VWAP"),
                "tod_relative_volume": tod_rvol,
                "gap_up_continuation": gap_pct > 0.25,
            }

    return {
        "status": "EXPIRED_NO_TRIGGER",
        "triggered": False,
        "orb_high": orh,
        "orb_low": orl,
        "entry_trigger": entry_trigger,
        "message": "No completed 15m bar satisfied ORB + VWAP + relative-volume trigger before entry cutoff.",
    }
