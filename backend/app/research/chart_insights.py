"""Phase 4 Contextual Chart Insights — AVWAP, Estimated Volume Profile, Fibonacci & OBV/RSI Divergence (Section 9).

STRICT SCOPE BOUNDARIES:
- `score_contribution` is ALWAYS strictly `Decimal("0")`.
- ZERO ATR, ZERO volatility contraction, ZERO candlestick-pattern recognition, ZERO standalone trade signals!
- Anchored VWAP: prefers 5m intraday bars; labels 15m bars `BAR_APPROXIMATION_15M`.
- Volume Profile: computed from OHLCV bars MUST be labelled `ESTIMATED_BAR_VOLUME_PROFILE`
  (`true_market_by_price = False`). If only daily bars or insufficient intraday coverage -> `NOT_AVAILABLE`!
- Fibonacci extensions (1.272, 1.618): strictly time-ordered completed Phase 2 anchors `A < B < C`; invalid -> `NOT_AVAILABLE`.
- OBV & RSI divergences: consume canonical Phase 2 OBV/RSI series (completed pivots only; warning/context only!).
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.market_features.momentum import rsi_wilder_series
from app.market_features.volume_features import compute_obv_series


def compute_anchored_vwap_insight(
    *,
    intraday_bars: list[dict[str, Any]] | None,
    anchor_type: str,
    anchor_timestamp: datetime | date | None,
    current_close: float | None,
    interval_label: str = "5m",
) -> dict[str, Any]:
    """Compute contextual Anchored VWAP from anchor timestamp through latest completed bar."""
    if not intraday_bars or anchor_timestamp is None or current_close is None or current_close <= 0:
        return {
            "insight_type": "AVWAP",
            "status": "NOT_AVAILABLE",
            "approximation_label": None,
            "calculation_method": "TYPICAL_PRICE_VOLUME_WEIGHTED",
            "score_contribution": Decimal("0"),
            "payload": {"anchor_type": anchor_type, "reason": "Insufficient intraday bars or anchor timestamp."},
        }

    anchor_date = anchor_timestamp.date() if isinstance(anchor_timestamp, datetime) else anchor_timestamp
    eligible = []
    for b in intraday_bars:
        bs = b.get("bar_start")
        if isinstance(bs, str):
            bs = datetime.fromisoformat(bs.replace("Z", "+00:00"))
        if isinstance(bs, datetime):
            if isinstance(anchor_timestamp, datetime):
                if bs >= anchor_timestamp:
                    eligible.append(b)
            elif bs.date() >= anchor_date:
                eligible.append(b)

    cum_pv = 0.0
    cum_v = 0
    for b in eligible:
        v = int(b.get("volume") or 0)
        if v <= 0:
            continue
        tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
        cum_pv += tp * v
        cum_v += v

    if cum_v <= 0:
        return {
            "insight_type": "AVWAP",
            "status": "INSUFFICIENT_DATA",
            "approximation_label": "BAR_APPROXIMATION_15M" if interval_label == "15m" else "BAR_APPROXIMATION_5M",
            "calculation_method": "TYPICAL_PRICE_VOLUME_WEIGHTED",
            "score_contribution": Decimal("0"),
            "payload": {"anchor_type": anchor_type, "reason": "Zero cumulative volume from anchor."},
        }

    avwap = round(cum_pv / float(cum_v), 4)
    dist_pct = round(((current_close - avwap) / avwap) * 100.0, 4)
    approx_lbl = "BAR_APPROXIMATION_15M" if interval_label == "15m" else f"BAR_APPROXIMATION_{interval_label.upper()}"

    return {
        "insight_type": "AVWAP",
        "status": "AVAILABLE",
        "approximation_label": approx_lbl,
        "calculation_method": "TYPICAL_PRICE_VOLUME_WEIGHTED",
        "score_contribution": Decimal("0"),
        "payload": {
            "anchor_type": anchor_type,
            "anchor_timestamp": anchor_timestamp.isoformat(),
            "interval": interval_label,
            "bars_used": len(eligible),
            "avwap_value": avwap,
            "current_close": round(current_close, 4),
            "price_above_avwap": current_close > avwap,
            "distance_pct": dist_pct,
            "contextual_only": True,
            "disclaimer": f"Bar-based AVWAP ({approx_lbl}) for chart context only — not a standalone entry signal.",
        },
    }


def compute_estimated_volume_profile_insight(
    *,
    intraday_bars: list[dict[str, Any]] | None,
    tick_size: float = 0.05,
    value_area_pct: float = 70.0,
    interval_label: str = "5m",
    min_bars_required: int = 10,
) -> dict[str, Any]:
    """Compute deterministic estimated Volume Profile (POC, VAH, VAL) from intraday OHLCV bars.

    STRICTLY labelled `ESTIMATED_BAR_VOLUME_PROFILE` (`true_market_by_price = False`).
    Returns `NOT_AVAILABLE` when only daily bars or fewer than `min_bars_required` intraday bars exist!
    """
    if not intraday_bars or interval_label == "1d" or len(intraday_bars) < min_bars_required:
        return {
            "insight_type": "VOLUME_PROFILE",
            "status": "NOT_AVAILABLE",
            "approximation_label": "ESTIMATED_BAR_VOLUME_PROFILE",
            "calculation_method": "TYPICAL_PRICE_BIN_ALLOCATION",
            "score_contribution": Decimal("0"),
            "payload": {
                "true_market_by_price": False,
                "reason": "Requires >= 10 intraday bars (5m preferred); daily-only bars cannot fabricate a Volume Profile.",
            },
        }

    tps_vols: list[tuple[float, int]] = []
    for b in intraday_bars:
        v = int(b.get("volume") or 0)
        if v <= 0:
            continue
        tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
        tps_vols.append((tp, v))

    if not tps_vols:
        return {
            "insight_type": "VOLUME_PROFILE",
            "status": "INSUFFICIENT_DATA",
            "approximation_label": "ESTIMATED_BAR_VOLUME_PROFILE",
            "calculation_method": "TYPICAL_PRICE_BIN_ALLOCATION",
            "score_contribution": Decimal("0"),
            "payload": {"true_market_by_price": False, "reason": "No positive intraday volume."},
        }

    min_p = min(p for p, _ in tps_vols)
    max_p = max(p for p, _ in tps_vols)
    span = max(max_p - min_p, tick_size)
    # Tick-size-aware deterministic bin width (~20 bins across observed range, rounded to tick_size)
    raw_bin = max(tick_size, span / 20.0)
    bin_width = round(max(tick_size, round(raw_bin / tick_size) * tick_size), 4)

    bins: dict[int, int] = {}
    for tp, v in tps_vols:
        b_idx = int((tp - min_p) // bin_width)
        bins[b_idx] = bins.get(b_idx, 0) + v

    sorted_idx = sorted(bins.keys())
    poc_idx = max(sorted_idx, key=lambda idx: (bins[idx], -idx))
    total_vol = sum(bins.values())
    target_va = total_vol * (value_area_pct / 100.0)

    # Contiguous 70% value-area expansion outward from POC
    pos = sorted_idx.index(poc_idx)
    lo_pos = pos
    hi_pos = pos
    acc_vol = bins[poc_idx]

    while acc_vol < target_va and (lo_pos > 0 or hi_pos < len(sorted_idx) - 1):
        left_v = bins[sorted_idx[lo_pos - 1]] if lo_pos > 0 else -1
        right_v = bins[sorted_idx[hi_pos + 1]] if hi_pos < len(sorted_idx) - 1 else -1
        if right_v >= left_v and hi_pos < len(sorted_idx) - 1:
            hi_pos += 1
            acc_vol += right_v
        elif lo_pos > 0:
            lo_pos -= 1
            acc_vol += left_v
        else:
            break

    poc_price = round(min_p + (poc_idx + 0.5) * bin_width, 4)
    val_price = round(min_p + sorted_idx[lo_pos] * bin_width, 4)
    vah_price = round(min_p + (sorted_idx[hi_pos] + 1.0) * bin_width, 4)

    return {
        "insight_type": "VOLUME_PROFILE",
        "status": "AVAILABLE",
        "approximation_label": "ESTIMATED_BAR_VOLUME_PROFILE",
        "calculation_method": "TYPICAL_PRICE_BIN_ALLOCATION_CONTIGUOUS_70PCT_VA",
        "score_contribution": Decimal("0"),
        "payload": {
            "true_market_by_price": False,
            "interval": interval_label,
            "bars_used": len(tps_vols),
            "bin_width": bin_width,
            "poc": poc_price,
            "val": val_price,
            "vah": vah_price,
            "value_area_pct_target": value_area_pct,
            "value_area_pct_actual": round((acc_vol / float(total_vol)) * 100.0, 2),
            "contextual_only": True,
            "disclaimer": "ESTIMATED_BAR_VOLUME_PROFILE derived from OHLCV bars — NOT true exchange market-by-price data. Context only.",
        },
    }


def compute_fibonacci_extensions_insight(
    *,
    anchor_a: dict[str, Any] | None,
    anchor_b: dict[str, Any] | None,
    anchor_c: dict[str, Any] | None,
    ratios: tuple[float, ...] = (1.272, 1.618),
) -> dict[str, Any]:
    """Compute contextual Fibonacci extension levels from strictly time-ordered completed anchors A < B < C."""
    if not anchor_a or not anchor_b or not anchor_c:
        return {
            "insight_type": "FIBONACCI",
            "status": "NOT_AVAILABLE",
            "approximation_label": None,
            "calculation_method": "STRUCTURAL_ABC_EXTENSION",
            "score_contribution": Decimal("0"),
            "payload": {"reason": "Three completed time-ordered structural anchors (A, B, C) are required."},
        }

    da = str(anchor_a.get("date") or "")
    db = str(anchor_b.get("date") or "")
    dc = str(anchor_c.get("date") or "")
    pa = float(anchor_a.get("price") or 0)
    pb = float(anchor_b.get("price") or 0)
    pc = float(anchor_c.get("price") or 0)

    if not (da < db < dc) or pa <= 0 or pb <= pa or pc <= 0 or pc >= pb:
        return {
            "insight_type": "FIBONACCI",
            "status": "NOT_AVAILABLE",
            "approximation_label": None,
            "calculation_method": "STRUCTURAL_ABC_EXTENSION",
            "score_contribution": Decimal("0"),
            "payload": {"reason": "Anchors failed strict time order (A < B < C) or bullish impulse validity (B > A and C < B)."},
        }

    impulse = pb - pa
    ext_levels = {f"ext_{r}": round(pc + r * impulse, 4) for r in ratios}
    return {
        "insight_type": "FIBONACCI",
        "status": "AVAILABLE",
        "approximation_label": None,
        "calculation_method": "STRUCTURAL_ABC_EXTENSION",
        "score_contribution": Decimal("0"),
        "payload": {
            "anchor_a": {"date": da, "price": pa},
            "anchor_b": {"date": db, "price": pb},
            "anchor_c": {"date": dc, "price": pc},
            "extensions": ext_levels,
            "contextual_only": True,
            "disclaimer": "Contextual Fibonacci reference levels only — do not predict price and are not standalone signals.",
        },
    }


def _find_completed_local_extrema(values: list[float], *, left: int = 2, right: int = 2) -> tuple[list[int], list[int]]:
    """Return completed pivot-high and pivot-low indices strictly excluding unconfirmed right edge."""
    n = len(values)
    highs: list[int] = []
    lows: list[int] = []
    if n < left + right + 1:
        return highs, lows
    for i in range(left, n - right):
        v = values[i]
        if all(v > values[j] for j in range(i - left, i)) and all(v >= values[j] for j in range(i + 1, i + right + 1)):
            highs.append(i)
        if all(v < values[j] for j in range(i - left, i)) and all(v <= values[j] for j in range(i + 1, i + right + 1)):
            lows.append(i)
    return highs, lows


def compute_obv_and_rsi_divergences(
    *,
    daily_bars: list[dict[str, Any]],
    lookback_sessions: int = 40,
    min_pivot_separation: int = 4,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Detect contextual OBV and RSI divergences on completed bars using canonical Phase 2 OBV/RSI formulas.

    Warning/context ONLY — never creates reversal/pullback entries or adds score points!
    """
    if len(daily_bars) < 30:
        empty = lambda typ: {
            "insight_type": typ,
            "status": "INSUFFICIENT_DATA",
            "approximation_label": None,
            "calculation_method": "COMPLETED_PIVOT_DIVERGENCE_V4",
            "score_contribution": Decimal("0"),
            "payload": {"divergence_state": "INSUFFICIENT_DATA", "contextual_only": True},
        }
        return empty("OBV_DIVERGENCE"), empty("RSI_DIVERGENCE")

    closes = [float(b["close"]) for b in daily_bars]
    volumes = [int(b.get("volume") or 0) for b in daily_bars]
    dates = [b["trade_date"].isoformat() if isinstance(b["trade_date"], date) else str(b["trade_date"]) for b in daily_bars]

    obv_full = compute_obv_series(closes, volumes)
    # Canonical Wilder RSI(14) series from Phase 2
    rsi_full = rsi_wilder_series(closes, period=14)

    sl_start = max(0, len(closes) - lookback_sessions)
    sub_closes = closes[sl_start:]
    sub_obv = obv_full[sl_start:]
    sub_rsi = rsi_full[sl_start:]
    sub_dates = dates[sl_start:]

    hi_idxs, lo_idxs = _find_completed_local_extrema(sub_closes, left=2, right=2)

    def _eval_div(indicator_name: str, ind_series: list[float | None]) -> dict[str, Any]:
        # Check bearish divergence on last 2 separated price swing highs
        if len(hi_idxs) >= 2:
            p2 = hi_idxs[-1]
            p1 = next((idx for idx in reversed(hi_idxs[:-1]) if (p2 - idx) >= min_pivot_separation), None)
            if p1 is not None and ind_series[p1] is not None and ind_series[p2] is not None:
                c1, c2 = sub_closes[p1], sub_closes[p2]
                i1, i2 = float(ind_series[p1]), float(ind_series[p2])
                if c2 > c1 * 1.005 and i2 < i1:
                    return {
                        "insight_type": f"{indicator_name}_DIVERGENCE",
                        "status": "AVAILABLE",
                        "approximation_label": None,
                        "calculation_method": "COMPLETED_PIVOT_DIVERGENCE_V4",
                        "score_contribution": Decimal("0"),
                        "payload": {
                            "divergence_state": "BEARISH_DIVERGENCE_CONTEXT",
                            "pivot_1": {"date": sub_dates[p1], "price": round(c1, 4), "indicator": round(i1, 4)},
                            "pivot_2": {"date": sub_dates[p2], "price": round(c2, 4), "indicator": round(i2, 4)},
                            "contextual_only": True,
                            "disclaimer": f"Contextual {indicator_name} bearish divergence warning only — not a short/reversal signal.",
                        },
                    }

        # Check bullish divergence on last 2 separated price swing lows
        if len(lo_idxs) >= 2:
            p2 = lo_idxs[-1]
            p1 = next((idx for idx in reversed(lo_idxs[:-1]) if (p2 - idx) >= min_pivot_separation), None)
            if p1 is not None and ind_series[p1] is not None and ind_series[p2] is not None:
                c1, c2 = sub_closes[p1], sub_closes[p2]
                i1, i2 = float(ind_series[p1]), float(ind_series[p2])
                if c2 < c1 * 0.995 and i2 > i1:
                    return {
                        "insight_type": f"{indicator_name}_DIVERGENCE",
                        "status": "AVAILABLE",
                        "approximation_label": None,
                        "calculation_method": "COMPLETED_PIVOT_DIVERGENCE_V4",
                        "score_contribution": Decimal("0"),
                        "payload": {
                            "divergence_state": "BULLISH_DIVERGENCE_CONTEXT",
                            "pivot_1": {"date": sub_dates[p1], "price": round(c1, 4), "indicator": round(i1, 4)},
                            "pivot_2": {"date": sub_dates[p2], "price": round(c2, 4), "indicator": round(i2, 4)},
                            "contextual_only": True,
                            "disclaimer": f"Contextual {indicator_name} bullish divergence only — not a pullback/reversal buy signal.",
                        },
                    }

        return {
            "insight_type": f"{indicator_name}_DIVERGENCE",
            "status": "AVAILABLE",
            "approximation_label": None,
            "calculation_method": "COMPLETED_PIVOT_DIVERGENCE_V4",
            "score_contribution": Decimal("0"),
            "payload": {"divergence_state": "NO_CLEAR_DIVERGENCE", "contextual_only": True},
        }

    return _eval_div("OBV", [float(x) for x in sub_obv]), _eval_div("RSI", sub_rsi)
