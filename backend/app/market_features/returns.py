"""Deterministic Return & Rate-of-Change (ROC) Calculations (Phase 2 Section 7)."""
from __future__ import annotations

from typing import Any

from app.market_features.contracts import FeatureStatus

DEFAULT_RETURN_HORIZONS: tuple[int, ...] = (1, 3, 5, 10, 20)
DEFAULT_ROC_HORIZONS: tuple[int, ...] = (5, 10, 20)


def compute_returns_and_roc(
    bars: list[dict[str, Any]],
    *,
    price_basis: str,
    horizons: tuple[int, ...] = DEFAULT_RETURN_HORIZONS,
    roc_horizons: tuple[int, ...] = DEFAULT_ROC_HORIZONS,
) -> dict[str, Any]:
    """Calculate trading-session returns on declared price basis plus raw returns for transparency.

    Formula: return_n[t] = close[t] / close[t-n] - 1 (strictly trading-session index offsets).
    If n previous completed sessions do not exist, returns None with status INSUFFICIENT_HISTORY.
    """
    n = len(bars)
    adj_closes = [float(b["close"]) for b in bars]
    raw_closes = [float(b.get("raw_close", b["close"])) for b in bars]

    returns: dict[str, dict[str, Any]] = {}
    raw_returns: dict[str, float | None] = {}
    statuses: dict[str, str] = {}

    for k in horizons:
        key = f"{k}d"
        if n <= k:
            returns[key] = {"value": None, "status": FeatureStatus.INSUFFICIENT_HISTORY.value}
            raw_returns[key] = None
            statuses[f"return_{key}"] = FeatureStatus.INSUFFICIENT_HISTORY.value
            continue
        prev_adj = adj_closes[-1 - k]
        cur_adj = adj_closes[-1]
        prev_raw = raw_closes[-1 - k]
        cur_raw = raw_closes[-1]
        if prev_adj <= 0 or cur_adj <= 0:
            returns[key] = {"value": None, "status": FeatureStatus.INVALID_INPUT.value}
            raw_returns[key] = None
            statuses[f"return_{key}"] = FeatureStatus.INVALID_INPUT.value
            continue
        val = round((cur_adj / prev_adj) - 1.0, 8)
        raw_val = round((cur_raw / prev_raw) - 1.0, 8) if (prev_raw > 0 and cur_raw > 0) else None
        returns[key] = {"value": val, "status": FeatureStatus.AVAILABLE.value}
        raw_returns[key] = raw_val
        statuses[f"return_{key}"] = FeatureStatus.AVAILABLE.value

    roc: dict[str, dict[str, Any]] = {}
    for k in roc_horizons:
        key = f"roc_{k}"
        rk = f"{k}d"
        if rk in returns:
            roc[key] = dict(returns[rk])
            statuses[key] = returns[rk]["status"]
        elif n <= k:
            roc[key] = {"value": None, "status": FeatureStatus.INSUFFICIENT_HISTORY.value}
            statuses[key] = FeatureStatus.INSUFFICIENT_HISTORY.value
        else:
            prev_adj = adj_closes[-1 - k]
            val = round((adj_closes[-1] / prev_adj) - 1.0, 8) if prev_adj > 0 else None
            st = FeatureStatus.AVAILABLE.value if val is not None else FeatureStatus.INVALID_INPUT.value
            roc[key] = {"value": val, "status": st}
            statuses[key] = st

    return {
        "price_basis": price_basis,
        "returns": returns,
        "raw_returns": raw_returns,
        "roc": roc,
        "statuses": statuses,
    }
