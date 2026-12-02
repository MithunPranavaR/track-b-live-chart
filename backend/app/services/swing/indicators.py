"""Authoritative Swing Indicator & Quantitative Feature Calculation Engine.

Computes technical, momentum, volatility, and volume indicators strictly from
past completed bars with full mathematical causality and zero look-ahead bias.

Includes:
- Moving Averages (SMA, EMA, 20/50/100/200)
- Oscillators (RSI 14, RSI 2, MACD 12/26/9, ROC 20/63/126)
- Volatility (ATR 14, Bollinger Bands, Bollinger %B, Bollinger BandWidth, Realized Volatility)
- Trend & Directional Movement (ADX 14, +DI, -DI, Donchian Channels 20/55)
- Volume & Liquidity (Volume SMA 20, OBV, Anchored VWAP, Volume Profile)
- Relative Strength vs Benchmark (RS63, RS126)
- Market Structure (Support/Resistance Pivots, Swing Highs/Lows)
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple


def calculate_sma(closes: list[float], period: int) -> list[float | None]:
    """Calculate Simple Moving Average."""
    n = len(closes)
    result: list[float | None] = [None] * n
    if period <= 0 or n < period:
        return result
    rolling_sum = sum(closes[:period])
    result[period - 1] = round(rolling_sum / period, 4)
    for i in range(period, n):
        rolling_sum += closes[i] - closes[i - period]
        result[i] = round(rolling_sum / period, 4)
    return result


def calculate_ema(closes: list[float], period: int) -> list[float | None]:
    """Calculate Exponential Moving Average using alpha = 2 / (period + 1)."""
    n = len(closes)
    result: list[float | None] = [None] * n
    if period <= 0 or n < period:
        return result
    seed_sma = sum(closes[:period]) / period
    result[period - 1] = round(seed_sma, 4)
    alpha = 2.0 / (period + 1.0)
    current_ema = seed_sma
    for i in range(period, n):
        current_ema = (closes[i] * alpha) + (current_ema * (1.0 - alpha))
        result[i] = round(current_ema, 4)
    return result


def calculate_atr(candles: list[dict[str, Any]], period: int = 14) -> list[float | None]:
    """Calculate Average True Range using Wilder's smoothing."""
    n = len(candles)
    result: list[float | None] = [None] * n
    if period <= 0 or n <= period:
        return result

    tr_list: list[float] = [float(candles[0]["high"]) - float(candles[0]["low"])]
    for i in range(1, n):
        h = float(candles[i]["high"])
        l = float(candles[i]["low"])
        prev_c = float(candles[i - 1]["close"])
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        tr_list.append(tr)

    initial_atr = sum(tr_list[1 : period + 1]) / period
    result[period] = round(initial_atr, 4)
    current_atr = initial_atr

    for i in range(period + 1, n):
        current_atr = ((current_atr * (period - 1)) + tr_list[i]) / period
        result[i] = round(current_atr, 4)

    return result


def calculate_rsi(closes: list[float], period: int = 14) -> list[float | None]:
    """Calculate Relative Strength Index using Wilder's smoothing."""
    n = len(closes)
    result: list[float | None] = [None] * n
    if period <= 0 or n <= period:
        return result

    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(0.0, diff))
        losses.append(max(0.0, -diff))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    if avg_loss == 0:
        result[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        result[period] = round(100.0 - (100.0 / (1.0 + rs)), 2)

    for i in range(period, len(gains)):
        avg_gain = ((avg_gain * (period - 1)) + gains[i]) / period
        avg_loss = ((avg_loss * (period - 1)) + losses[i]) / period
        if avg_loss == 0:
            result[i + 1] = 100.0
        else:
            rs = avg_gain / avg_loss
            result[i + 1] = round(100.0 - (100.0 / (1.0 + rs)), 2)

    return result


def calculate_bollinger_bands(
    closes: list[float], period: int = 20, std_dev: float = 2.0
) -> tuple[list[float | None], list[float | None], list[float | None], list[float | None]]:
    """Calculate middle, upper, lower Bollinger Bands, and BandWidth."""
    n = len(closes)
    mid = calculate_sma(closes, period)
    upper: list[float | None] = [None] * n
    lower: list[float | None] = [None] * n
    width: list[float | None] = [None] * n

    for i in range(period - 1, n):
        if mid[i] is None:
            continue
        window = closes[i - period + 1 : i + 1]
        mean = mid[i]
        variance = sum((x - mean) ** 2 for x in window) / period
        sd = math.sqrt(variance)
        u = mean + (std_dev * sd)
        l = mean - (std_dev * sd)
        upper[i] = round(u, 4)
        lower[i] = round(l, 4)
        if mean > 0:
            width[i] = round((u - l) / mean, 4)

    return mid, upper, lower, width


def calculate_bollinger_percent_b(
    closes: list[float], period: int = 20, std_dev: float = 2.0
) -> list[float | None]:
    """Calculate Bollinger %B: (Close - Lower) / (Upper - Lower)."""
    _, upper, lower, _ = calculate_bollinger_bands(closes, period, std_dev)
    n = len(closes)
    result: list[float | None] = [None] * n
    for i in range(n):
        u = upper[i]
        l = lower[i]
        if u is not None and l is not None and (u - l) > 0:
            result[i] = round((closes[i] - l) / (u - l), 4)
    return result


def calculate_macd(
    closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Calculate MACD Line, Signal Line, and Histogram."""
    n = len(closes)
    fast_ema = calculate_ema(closes, fast)
    slow_ema = calculate_ema(closes, slow)

    macd_line: list[float | None] = [None] * n
    valid_macd_vals: list[float] = []
    valid_indices: list[int] = []

    for i in range(n):
        if fast_ema[i] is not None and slow_ema[i] is not None:
            val = fast_ema[i] - slow_ema[i]
            macd_line[i] = round(val, 4)
            valid_macd_vals.append(val)
            valid_indices.append(i)

    signal_line: list[float | None] = [None] * n
    histogram: list[float | None] = [None] * n

    if len(valid_macd_vals) >= signal:
        sig_ema = calculate_ema(valid_macd_vals, signal)
        for idx_pos, orig_idx in enumerate(valid_indices):
            s_val = sig_ema[idx_pos]
            if s_val is not None:
                signal_line[orig_idx] = round(s_val, 4)
                if macd_line[orig_idx] is not None:
                    histogram[orig_idx] = round(macd_line[orig_idx] - s_val, 4)

    return macd_line, signal_line, histogram


def calculate_donchian_channel(
    candles: list[dict[str, Any]], period: int = 20
) -> tuple[list[float | None], list[float | None]]:
    """Calculate Upper and Lower Donchian Channels strictly from past completed bars."""
    n = len(candles)
    upper: list[float | None] = [None] * n
    lower: list[float | None] = [None] * n
    if period <= 0 or n <= period:
        return upper, lower

    for i in range(period, n):
        past_window = candles[i - period : i]
        upper[i] = round(max(float(c["high"]) for c in past_window), 2)
        lower[i] = round(min(float(c["low"]) for c in past_window), 2)

    return upper, lower


def calculate_adx(
    candles: list[dict[str, Any]], period: int = 14
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Calculate +DI, -DI, and ADX using Wilder's smoothing."""
    n = len(candles)
    plus_di: list[float | None] = [None] * n
    minus_di: list[float | None] = [None] * n
    adx: list[float | None] = [None] * n
    if period <= 0 or n < (period * 2):
        return plus_di, minus_di, adx

    plus_dm: list[float] = [0.0]
    minus_dm: list[float] = [0.0]
    tr: list[float] = [float(candles[0]["high"]) - float(candles[0]["low"])]

    for i in range(1, n):
        curr_h = float(candles[i]["high"])
        curr_l = float(candles[i]["low"])
        prev_h = float(candles[i - 1]["high"])
        prev_l = float(candles[i - 1]["low"])
        prev_c = float(candles[i - 1]["close"])

        up_move = curr_h - prev_h
        down_move = prev_l - curr_l

        p_dm = up_move if (up_move > down_move and up_move > 0) else 0.0
        m_dm = down_move if (down_move > up_move and down_move > 0) else 0.0
        t_r = max(curr_h - curr_l, abs(curr_h - prev_c), abs(curr_l - prev_c))

        plus_dm.append(p_dm)
        minus_dm.append(m_dm)
        tr.append(t_r)

    smooth_tr = sum(tr[1 : period + 1])
    smooth_pdm = sum(plus_dm[1 : period + 1])
    smooth_mdm = sum(minus_dm[1 : period + 1])

    dx_list: list[float] = []
    dx_indices: list[int] = []

    for i in range(period, n):
        if i > period:
            smooth_tr = smooth_tr - (smooth_tr / period) + tr[i]
            smooth_pdm = smooth_pdm - (smooth_pdm / period) + plus_dm[i]
            smooth_mdm = smooth_mdm - (smooth_mdm / period) + minus_dm[i]

        p_di = (smooth_pdm / smooth_tr * 100.0) if smooth_tr > 0 else 0.0
        m_di = (smooth_mdm / smooth_tr * 100.0) if smooth_tr > 0 else 0.0
        plus_di[i] = round(p_di, 2)
        minus_di[i] = round(m_di, 2)

        di_sum = p_di + m_di
        dx = (abs(p_di - m_di) / di_sum * 100.0) if di_sum > 0 else 0.0
        dx_list.append(dx)
        dx_indices.append(i)

    if len(dx_list) >= period:
        adx_val = sum(dx_list[:period]) / period
        adx[dx_indices[period - 1]] = round(adx_val, 2)
        for j in range(period, len(dx_list)):
            adx_val = ((adx_val * (period - 1)) + dx_list[j]) / period
            adx[dx_indices[j]] = round(adx_val, 2)

    return plus_di, minus_di, adx


def calculate_roc(closes: list[float], period: int = 20) -> list[float | None]:
    """Calculate Rate of Change: ((Close_t / Close_{t-n}) - 1) * 100."""
    n = len(closes)
    result: list[float | None] = [None] * n
    if period <= 0 or n <= period:
        return result
    for i in range(period, n):
        past_c = closes[i - period]
        if past_c > 0:
            result[i] = round(((closes[i] / past_c) - 1.0) * 100.0, 2)
    return result


def calculate_obv(candles: list[dict[str, Any]]) -> list[float]:
    """Calculate On-Balance Volume (OBV)."""
    n = len(candles)
    if n == 0:
        return []
    obv = [0.0] * n
    obv[0] = float(candles[0].get("volume") or 0)
    for i in range(1, n):
        c_prev = float(candles[i - 1]["close"])
        c_curr = float(candles[i]["close"])
        vol = float(candles[i].get("volume") or 0)
        if c_curr > c_prev:
            obv[i] = obv[i - 1] + vol
        elif c_curr < c_prev:
            obv[i] = obv[i - 1] - vol
        else:
            obv[i] = obv[i - 1]
    return obv


def calculate_anchored_vwap(candles: list[dict[str, Any]], anchor_idx: int = 0) -> list[float | None]:
    """Calculate Anchored VWAP starting from anchor_idx."""
    n = len(candles)
    result: list[float | None] = [None] * n
    if anchor_idx >= n:
        return result
    cum_vol = 0.0
    cum_pv = 0.0
    for i in range(anchor_idx, n):
        typical_price = (float(candles[i]["high"]) + float(candles[i]["low"]) + float(candles[i]["close"])) / 3.0
        vol = float(candles[i].get("volume") or 0)
        cum_vol += vol
        cum_pv += typical_price * vol
        if cum_vol > 0:
            result[i] = round(cum_pv / cum_vol, 2)
    return result


def calculate_realized_volatility(closes: list[float], lookback: int = 20) -> list[float | None]:
    """Calculate annualized realized volatility from daily log returns."""
    n = len(closes)
    result: list[float | None] = [None] * n
    if lookback <= 1 or n <= lookback:
        return result

    returns = [math.log(closes[i] / closes[i - 1]) if closes[i - 1] > 0 else 0.0 for i in range(1, n)]
    for i in range(lookback, len(returns) + 1):
        window = returns[i - lookback : i]
        mean_ret = sum(window) / lookback
        var = sum((r - mean_ret) ** 2 for r in window) / (lookback - 1)
        annualized_vol = math.sqrt(var) * math.sqrt(252) * 100.0
        result[i] = round(annualized_vol, 2)
    return result


def calculate_support_resistance_zones(candles: list[dict[str, Any]], lookback: int = 50) -> dict[str, list[float]]:
    """Identify structural support and resistance levels from pivot swing points."""
    if len(candles) < lookback:
        return {"supports": [], "resistances": []}

    window = candles[-lookback:]
    highs = [float(c["high"]) for c in window]
    lows = [float(c["low"]) for c in window]

    resistances = []
    supports = []

    # 3-bar local pivots
    for i in range(2, len(window) - 2):
        if highs[i] > highs[i - 1] and highs[i] > highs[i - 2] and highs[i] > highs[i + 1] and highs[i] > highs[i + 2]:
            resistances.append(round(highs[i], 2))
        if lows[i] < lows[i - 1] and lows[i] < lows[i - 2] and lows[i] < lows[i + 1] and lows[i] < lows[i + 2]:
            supports.append(round(lows[i], 2))

    return {
        "supports": sorted(list(set(supports))),
        "resistances": sorted(list(set(resistances))),
    }


def compute_all_swing_indicators(
    candles: list[dict[str, Any]], benchmark_candles: list[dict[str, Any]] | None = None
) -> dict[str, list[Any]]:
    """Compute complete feature suite for daily swing stock analysis."""
    closes = [float(c["close"]) for c in candles]
    volumes = [float(c.get("volume") or 0) for c in candles]

    ema20 = calculate_ema(closes, 20)
    ema50 = calculate_ema(closes, 50)
    sma50 = calculate_sma(closes, 50)
    sma100 = calculate_sma(closes, 100)
    sma200 = calculate_sma(closes, 200)

    rsi14 = calculate_rsi(closes, 14)
    rsi2 = calculate_rsi(closes, 2)
    atr14 = calculate_atr(candles, 14)
    vol_sma20 = calculate_sma(volumes, 20)

    plus_di, minus_di, adx14 = calculate_adx(candles, 14)
    bb_mid, bb_upper, bb_lower, bb_width = calculate_bollinger_bands(closes, 20, 2.0)
    bb_percent_b = calculate_bollinger_percent_b(closes, 20, 2.0)
    macd_line, macd_sig, macd_hist = calculate_macd(closes, 12, 26, 9)

    donchian_up20, donchian_low20 = calculate_donchian_channel(candles, 20)
    donchian_up55, donchian_low55 = calculate_donchian_channel(candles, 55)

    roc20 = calculate_roc(closes, 20)
    roc63 = calculate_roc(closes, 63)
    roc126 = calculate_roc(closes, 126)
    obv = calculate_obv(candles)
    realized_vol = calculate_realized_volatility(closes, 20)

    # Relative strength vs benchmark (NIFTY 50)
    rs63: list[float | None] = [None] * len(candles)
    rs126: list[float | None] = [None] * len(candles)

    if benchmark_candles:
        bench_by_time = {int(b["time"]): float(b["close"]) for b in benchmark_candles}
        for i in range(len(candles)):
            t = int(candles[i]["time"])
            if i >= 63:
                past_t = int(candles[i - 63]["time"])
                if t in bench_by_time and past_t in bench_by_time:
                    b_ret = (bench_by_time[t] / bench_by_time[past_t]) - 1.0
                    s_ret = (closes[i] / closes[i - 63]) - 1.0
                    rs63[i] = round((s_ret - b_ret) * 100.0, 2)
            if i >= 126:
                past_t = int(candles[i - 126]["time"])
                if t in bench_by_time and past_t in bench_by_time:
                    b_ret = (bench_by_time[t] / bench_by_time[past_t]) - 1.0
                    s_ret = (closes[i] / closes[i - 126]) - 1.0
                    rs126[i] = round((s_ret - b_ret) * 100.0, 2)

    return {
        "ema20": ema20,
        "ema50": ema50,
        "sma20": bb_mid,
        "sma50": sma50,
        "sma100": sma100,
        "sma200": sma200,
        "rsi14": rsi14,
        "rsi2": rsi2,
        "atr14": atr14,
        "vol_sma20": vol_sma20,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "adx14": adx14,
        "bb_middle": bb_mid,
        "bb_upper": bb_upper,
        "bb_lower": bb_lower,
        "bollinger_upper": bb_upper,
        "bollinger_lower": bb_lower,
        "bollinger_middle": bb_mid,
        "bb_bandwidth": bb_width,
        "bollinger_bandwidth": bb_width,
        "bb_percent_b": bb_percent_b,
        "macd_line": macd_line,
        "macd_signal": macd_sig,
        "macd_hist": macd_hist,
        "donchian_upper_20": donchian_up20,
        "donchian_lower_20": donchian_low20,
        "donchian_upper_55": donchian_up55,
        "donchian_lower_55": donchian_low55,
        "roc20": roc20,
        "roc63": roc63,
        "roc126": roc126,
        "obv": obv,
        "realized_volatility": realized_vol,
        "realized_vol_20": realized_vol,
        "rs63": rs63,
        "rs126": rs126,
        "rs_benchmark_63": rs63,
        "rs_benchmark_126": rs126,
    }
