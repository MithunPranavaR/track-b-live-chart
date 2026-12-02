"""Deterministic Supporting Momentum Indicators: RSI(14) Wilder & MACD(12,26,9) (Phase 2 Section 7.2).

Supporting context ONLY — never converted into overbought/oversold trade signals or rejections.
"""
from __future__ import annotations

from typing import Any

from app.market_features.contracts import FeatureStatus
from app.market_features.moving_averages import ema_series


def rsi_wilder_series(closes: list[float], period: int = 14) -> list[float | None]:
    """Wilder's smoothed RSI seeded with simple average of the first `period` gains and losses."""
    n = len(closes)
    out: list[float | None] = [None] * n
    if period <= 0 or n <= period:
        return out
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(0.0, diff))
        losses.append(max(0.0, -diff))

    avg_gain = sum(gains[:period]) / float(period)
    avg_loss = sum(losses[:period]) / float(period)
    if avg_loss == 0.0:
        out[period] = 100.0 if avg_gain > 0.0 else 50.0
    else:
        rs = avg_gain / avg_loss
        out[period] = 100.0 - (100.0 / (1.0 + rs))

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / float(period)
        avg_loss = (avg_loss * (period - 1) + losses[i]) / float(period)
        if avg_loss == 0.0:
            out[i + 1] = 100.0 if avg_gain > 0.0 else 50.0
        else:
            rs = avg_gain / avg_loss
            out[i + 1] = 100.0 - (100.0 / (1.0 + rs))
    return out


def compute_momentum_indicators(
    closes: list[float],
    *,
    rsi_period: int = 14,
    macd_fast: int = 12,
    macd_slow: int = 26,
    macd_signal: int = 9,
) -> dict[str, Any]:
    """Compute RSI(14) and MACD(12, 26, 9) with explicit missing-data statuses."""
    statuses: dict[str, str] = {}

    rsi_s = rsi_wilder_series(closes, rsi_period)
    rsi_val = round(rsi_s[-1], 6) if (rsi_s and rsi_s[-1] is not None) else None
    statuses["rsi_14"] = FeatureStatus.AVAILABLE.value if rsi_val is not None else FeatureStatus.INSUFFICIENT_HISTORY.value

    ema_f = ema_series(closes, macd_fast)
    ema_s = ema_series(closes, macd_slow)
    macd_series: list[float] = [
        f - s for f, s in zip(ema_f, ema_s) if f is not None and s is not None
    ]

    if not macd_series:
        macd_line = None
        signal_line = None
        histogram = None
        statuses["macd_line"] = FeatureStatus.INSUFFICIENT_HISTORY.value
        statuses["macd_signal"] = FeatureStatus.INSUFFICIENT_HISTORY.value
        statuses["macd_histogram"] = FeatureStatus.INSUFFICIENT_HISTORY.value
    elif len(macd_series) < macd_signal:
        macd_line = round(macd_series[-1], 6)
        signal_line = None
        histogram = None
        statuses["macd_line"] = FeatureStatus.AVAILABLE.value
        statuses["macd_signal"] = FeatureStatus.INSUFFICIENT_HISTORY.value
        statuses["macd_histogram"] = FeatureStatus.INSUFFICIENT_HISTORY.value
    else:
        sig_s = ema_series(macd_series, macd_signal)
        macd_line = round(macd_series[-1], 6)
        signal_line = round(sig_s[-1], 6) if sig_s[-1] is not None else None
        histogram = round(macd_series[-1] - sig_s[-1], 6) if sig_s[-1] is not None else None
        statuses["macd_line"] = FeatureStatus.AVAILABLE.value
        statuses["macd_signal"] = FeatureStatus.AVAILABLE.value
        statuses["macd_histogram"] = FeatureStatus.AVAILABLE.value

    return {
        "rsi_14": rsi_val,
        "macd_line": macd_line,
        "macd_signal": signal_line,
        "macd_histogram": histogram,
        "interpretation_note": (
            "Supporting momentum context only; RSI > 70 is not an automatic sell, "
            "RSI < 30 is not an automatic buy, and MACD histogram does not predict future returns."
        ),
        "statuses": statuses,
    }
