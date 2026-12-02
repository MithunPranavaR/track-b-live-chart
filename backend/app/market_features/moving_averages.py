"""Deterministic Moving Averages (9/20/50 EMA, 200 SMA) & Slopes (Phase 2 Section 10).

Conventions:
- EMA(n): alpha = 2 / (n + 1), seeded with SMA of first n valid observations.
- SMA(200): mean(close[t-199 : t+1]) inclusive of session t.
- Slopes: ema20_slope_k = ema20[t] / ema20[t-k] - 1 for k in (1, 3, 5).
- ema20_rising_5d is strictly True iff ema20[t] > ema20[t-5] (None / INSUFFICIENT_HISTORY if absent).
- Full-history and incremental EMA step share the exact same recurrence.
"""
from __future__ import annotations

from typing import Any

from app.market_features.contracts import FeatureStatus


def ema_series(closes: list[float], period: int) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if period <= 0 or n < period:
        return out
    alpha = 2.0 / (period + 1.0)
    seed = sum(closes[:period]) / float(period)
    out[period - 1] = seed
    prev = seed
    for i in range(period, n):
        cur = alpha * closes[i] + (1.0 - alpha) * prev
        out[i] = cur
        prev = cur
    return out


def ema_incremental_step(prev_ema: float, new_close: float, period: int) -> float:
    """Exact single-bar EMA recurrence guaranteed identical to full-history ema_series."""
    alpha = 2.0 / (period + 1.0)
    return alpha * new_close + (1.0 - alpha) * prev_ema


def sma_series(closes: list[float], period: int) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if period <= 0 or n < period:
        return out
    running = sum(closes[:period])
    out[period - 1] = running / float(period)
    for i in range(period, n):
        running += closes[i] - closes[i - period]
        out[i] = running / float(period)
    return out


def compute_moving_averages(
    closes: list[float],
    *,
    ema_periods: tuple[int, ...] = (9, 20, 50),
    sma_period: int = 200,
    slope_sessions: tuple[int, ...] = (1, 3, 5),
) -> dict[str, Any]:
    """Compute EMA 9/20/50, SMA 200, slopes, and alignment context with explicit field statuses."""
    n = len(closes)
    statuses: dict[str, str] = {}

    ema_maps: dict[int, list[float | None]] = {p: ema_series(closes, p) for p in ema_periods}
    sma200_s = sma_series(closes, sma_period)

    def _last(series: list[float | None], key: str) -> float | None:
        val = series[-1] if series else None
        if val is None:
            statuses[key] = FeatureStatus.INSUFFICIENT_HISTORY.value
            return None
        statuses[key] = FeatureStatus.AVAILABLE.value
        return round(val, 6)

    ema9 = _last(ema_maps.get(9, []), "ema_9")
    ema20 = _last(ema_maps.get(20, []), "ema_20")
    ema50 = _last(ema_maps.get(50, []), "ema_50")
    sma200 = _last(sma200_s, "sma_200")

    def _slope(series: list[float | None], k: int, key: str) -> float | None:
        if len(series) <= k or series[-1] is None or series[-1 - k] is None or series[-1 - k] == 0:
            statuses[key] = FeatureStatus.INSUFFICIENT_HISTORY.value
            return None
        statuses[key] = FeatureStatus.AVAILABLE.value
        return round((series[-1] / series[-1 - k]) - 1.0, 8)

    e20_s = ema_maps.get(20, [])
    e50_s = ema_maps.get(50, [])
    ema20_slope_1 = _slope(e20_s, 1, "ema20_slope_1")
    ema20_slope_3 = _slope(e20_s, 3, "ema20_slope_3")
    ema20_slope_5 = _slope(e20_s, 5, "ema20_slope_5")
    ema50_slope_5 = _slope(e50_s, 5, "ema50_slope_5")

    # Strict rising check: ema20[t] > ema20[t-5]
    if len(e20_s) > 5 and e20_s[-1] is not None and e20_s[-6] is not None:
        ema20_rising_5d: bool | None = e20_s[-1] > e20_s[-6]
        statuses["ema20_rising_5d"] = FeatureStatus.AVAILABLE.value
    else:
        ema20_rising_5d = None
        statuses["ema20_rising_5d"] = FeatureStatus.INSUFFICIENT_HISTORY.value

    if len(e50_s) > 5 and e50_s[-1] is not None and e50_s[-6] is not None:
        ema50_rising_5d: bool | None = e50_s[-1] > e50_s[-6]
        statuses["ema50_rising_5d"] = FeatureStatus.AVAILABLE.value
    else:
        ema50_rising_5d = None
        statuses["ema50_rising_5d"] = FeatureStatus.INSUFFICIENT_HISTORY.value

    last_close = closes[-1] if n > 0 else None

    def _gt(a: float | None, b: float | None) -> bool | None:
        if a is None or b is None:
            return None
        return a > b

    # Reclaimed 20 EMA on completed close: close[t] > ema20[t] AND close[t-1] <= ema20[t-1]
    reclaimed_ema20: bool | None = None
    if n >= 2 and len(e20_s) >= 2 and e20_s[-1] is not None and e20_s[-2] is not None:
        reclaimed_ema20 = (closes[-1] > e20_s[-1]) and (closes[-2] <= e20_s[-2])

    return {
        "ema_9": ema9,
        "ema_20": ema20,
        "ema_50": ema50,
        "sma_200": sma200,
        "ema20_slope_1": ema20_slope_1,
        "ema20_slope_3": ema20_slope_3,
        "ema20_slope_5": ema20_slope_5,
        "ema50_slope_5": ema50_slope_5,
        "ema20_rising_5d": ema20_rising_5d,
        "ema50_rising_5d": ema50_rising_5d,
        "close_above_ema9": _gt(last_close, ema9),
        "close_above_ema20": _gt(last_close, ema20),
        "close_above_ema50": _gt(last_close, ema50),
        "close_above_sma200": _gt(last_close, sma200),
        "ema9_above_ema20": _gt(ema9, ema20),
        "ema20_above_ema50": _gt(ema20, ema50),
        "ema50_above_sma200": _gt(ema50, sma200),
        "reclaimed_ema20": reclaimed_ema20,
        "ema20_series_tail": [round(x, 6) if x is not None else None for x in e20_s[-6:]],
        "statuses": statuses,
    }
