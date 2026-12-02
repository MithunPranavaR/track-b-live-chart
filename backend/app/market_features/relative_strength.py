"""Relative Strength Calculations vs Nifty 50 & Primary Benchmark (Phase 2 Section 8.3).

Rules:
- Excess return is strictly percentage-point subtraction: `stock_return_n - benchmark_return_n`.
- Never ratio of percentages.
- Nifty 50 self-relative comparison is explicitly marked `NOT_APPLICABLE`.
- Missing benchmark data yields `None` + explicit status, never 0.0.
"""
from __future__ import annotations

from typing import Any

from app.market_features.contracts import FeatureStatus

RS_HORIZONS: tuple[int, ...] = (1, 3, 5, 10, 20)


def _ols_slope(values: list[float]) -> float | None:
    """Deterministic ordinary least squares slope over equally spaced session indices 0..m-1."""
    m = len(values)
    if m < 2:
        return None
    x_mean = (m - 1) / 2.0
    y_mean = sum(values) / float(m)
    num = sum((i - x_mean) * (values[i] - y_mean) for i in range(m))
    den = sum((i - x_mean) ** 2 for i in range(m))
    if den == 0.0:
        return None
    return num / den


def compute_relative_strength(
    *,
    stock_returns: dict[str, dict[str, Any]],
    stock_closes_tail: list[float],
    nifty_returns: dict[str, dict[str, Any]] | None,
    nifty_closes_tail: list[float] | None,
    benchmark_returns: dict[str, dict[str, Any]] | None,
    benchmark_level_now: float | None,
    benchmark_level_5d_ago: float | None,
    is_nifty50_self: bool = False,
) -> dict[str, Any]:
    """Calculate excess returns and relative-strength ratios vs Nifty 50 and primary benchmark."""
    statuses: dict[str, str] = {}
    nifty_excess: dict[str, dict[str, Any]] = {}
    bench_excess: dict[str, dict[str, Any]] = {}

    # 1. Relative strength vs Nifty 50
    for k in RS_HORIZONS:
        key = f"{k}d"
        if is_nifty50_self:
            nifty_excess[key] = {"value": None, "status": FeatureStatus.NOT_APPLICABLE.value}
            statuses[f"rs_excess_nifty_{key}"] = FeatureStatus.NOT_APPLICABLE.value
            continue
        s_item = (stock_returns or {}).get(key) or {}
        n_item = (nifty_returns or {}).get(key) or {}
        s_val = s_item.get("value")
        n_val = n_item.get("value")
        if s_val is None:
            st = s_item.get("status") or FeatureStatus.INSUFFICIENT_HISTORY.value
            nifty_excess[key] = {"value": None, "status": st}
            statuses[f"rs_excess_nifty_{key}"] = st
        elif n_val is None:
            st = n_item.get("status") or FeatureStatus.SOURCE_MISSING.value
            nifty_excess[key] = {"value": None, "status": st}
            statuses[f"rs_excess_nifty_{key}"] = st
        else:
            diff = round(float(s_val) - float(n_val), 8)
            nifty_excess[key] = {"value": diff, "status": FeatureStatus.AVAILABLE.value}
            statuses[f"rs_excess_nifty_{key}"] = FeatureStatus.AVAILABLE.value

    # RS Ratio vs Nifty 50 & 5D change / slope
    rs_ratio_nifty: float | None = None
    rs_ratio_nifty_change_5d: float | None = None
    rs_ratio_nifty_slope_5d: float | None = None
    if is_nifty50_self:
        statuses["rs_ratio_nifty"] = FeatureStatus.NOT_APPLICABLE.value
        statuses["rs_ratio_nifty_change_5d"] = FeatureStatus.NOT_APPLICABLE.value
        statuses["rs_ratio_nifty_slope_5d"] = FeatureStatus.NOT_APPLICABLE.value
    elif stock_closes_tail and nifty_closes_tail and nifty_closes_tail[-1] > 0:
        rs_ratio_nifty = round(stock_closes_tail[-1] / nifty_closes_tail[-1], 8)
        statuses["rs_ratio_nifty"] = FeatureStatus.AVAILABLE.value
        if len(stock_closes_tail) >= 6 and len(nifty_closes_tail) >= 6:
            ratios = [
                stock_closes_tail[-6 + i] / nifty_closes_tail[-6 + i]
                for i in range(6)
                if nifty_closes_tail[-6 + i] > 0
            ]
            if len(ratios) == 6 and ratios[0] > 0:
                rs_ratio_nifty_change_5d = round((ratios[-1] / ratios[0]) - 1.0, 8)
                slope = _ols_slope(ratios[1:])  # 5-session OLS slope
                rs_ratio_nifty_slope_5d = round(slope / ratios[0], 8) if slope is not None else None
                statuses["rs_ratio_nifty_change_5d"] = FeatureStatus.AVAILABLE.value
                statuses["rs_ratio_nifty_slope_5d"] = FeatureStatus.AVAILABLE.value
            else:
                statuses["rs_ratio_nifty_change_5d"] = FeatureStatus.INVALID_INPUT.value
                statuses["rs_ratio_nifty_slope_5d"] = FeatureStatus.INVALID_INPUT.value
        else:
            statuses["rs_ratio_nifty_change_5d"] = FeatureStatus.INSUFFICIENT_HISTORY.value
            statuses["rs_ratio_nifty_slope_5d"] = FeatureStatus.INSUFFICIENT_HISTORY.value
    else:
        statuses["rs_ratio_nifty"] = FeatureStatus.SOURCE_MISSING.value
        statuses["rs_ratio_nifty_change_5d"] = FeatureStatus.SOURCE_MISSING.value
        statuses["rs_ratio_nifty_slope_5d"] = FeatureStatus.SOURCE_MISSING.value

    # 2. Relative strength vs Primary Benchmark
    for k in RS_HORIZONS:
        key = f"{k}d"
        s_item = (stock_returns or {}).get(key) or {}
        b_item = (benchmark_returns or {}).get(key) or {}
        s_val = s_item.get("value")
        b_val = b_item.get("value")
        if s_val is None:
            st = s_item.get("status") or FeatureStatus.INSUFFICIENT_HISTORY.value
            bench_excess[key] = {"value": None, "status": st}
            statuses[f"rs_excess_benchmark_{key}"] = st
        elif b_val is None:
            st = b_item.get("status") or FeatureStatus.SOURCE_MISSING.value
            bench_excess[key] = {"value": None, "status": st}
            statuses[f"rs_excess_benchmark_{key}"] = st
        else:
            diff = round(float(s_val) - float(b_val), 8)
            bench_excess[key] = {"value": diff, "status": FeatureStatus.AVAILABLE.value}
            statuses[f"rs_excess_benchmark_{key}"] = FeatureStatus.AVAILABLE.value

    rs_ratio_bench: float | None = None
    rs_ratio_bench_change_5d: float | None = None
    if stock_closes_tail and benchmark_level_now and benchmark_level_now > 0:
        rs_ratio_bench = round(stock_closes_tail[-1] / benchmark_level_now, 8)
        statuses["rs_ratio_benchmark"] = FeatureStatus.AVAILABLE.value
        if len(stock_closes_tail) >= 6 and benchmark_level_5d_ago and benchmark_level_5d_ago > 0:
            prev_ratio = stock_closes_tail[-6] / benchmark_level_5d_ago
            if prev_ratio > 0:
                rs_ratio_bench_change_5d = round((rs_ratio_bench / prev_ratio) - 1.0, 8)
                statuses["rs_ratio_benchmark_change_5d"] = FeatureStatus.AVAILABLE.value
            else:
                statuses["rs_ratio_benchmark_change_5d"] = FeatureStatus.INVALID_INPUT.value
        else:
            statuses["rs_ratio_benchmark_change_5d"] = FeatureStatus.INSUFFICIENT_HISTORY.value
    else:
        statuses["rs_ratio_benchmark"] = FeatureStatus.SOURCE_MISSING.value
        statuses["rs_ratio_benchmark_change_5d"] = FeatureStatus.SOURCE_MISSING.value

    return {
        "nifty_excess": nifty_excess,
        "rs_ratio_nifty": rs_ratio_nifty,
        "rs_ratio_nifty_change_5d": rs_ratio_nifty_change_5d,
        "rs_ratio_nifty_slope_5d": rs_ratio_nifty_slope_5d,
        "benchmark_excess": bench_excess,
        "rs_ratio_benchmark": rs_ratio_bench,
        "rs_ratio_benchmark_change_5d": rs_ratio_bench_change_5d,
        "statuses": statuses,
    }
