"""Non-Candlestick Price Structure (HH/HL) & Confirmed Rolling Swing Pivots (Phase 2 Section 12).

Non-negotiable rules:
1. HH/HL windows are strictly non-overlapping 5-session windows:
   - Recent window: t-4 through t (5 sessions)
   - Previous window: t-9 through t-5 (5 sessions)
2. Rolling swing pivots (3 left + 3 right sessions):
   - A pivot centered at index `p` is knowable ONLY AFTER `p + right_sessions` has completed!
   - `confirmed_at_session = bars[p + right_sessions]["trade_date"]`.
   - NEVER publish a backdated pivot before its confirmation session (`confirmed_at_session <= t`).
3. ZERO candlestick-pattern recognition or pattern labels.
"""
from __future__ import annotations

from typing import Any

from app.market_features.contracts import FeatureStatus, PriceStructureState


def find_confirmed_swing_pivots(
    bars: list[dict[str, Any]],
    *,
    left_sessions: int = 3,
    right_sessions: int = 3,
) -> dict[str, list[dict[str, Any]]]:
    """Find rolling swing highs and lows whose right-side confirmation bars have completed by `bars[-1]`."""
    n = len(bars)
    swing_highs: list[dict[str, Any]] = []
    swing_lows: list[dict[str, Any]] = []

    if n < left_sessions + right_sessions + 1:
        return {"swing_highs": swing_highs, "swing_lows": swing_lows}

    # Pivot index p can be confirmed only up to p = n - 1 - right_sessions!
    for p in range(left_sessions, n - right_sessions):
        p_high = float(bars[p]["high"])
        p_low = float(bars[p]["low"])
        left_slice = bars[p - left_sessions : p]
        right_slice = bars[p + 1 : p + right_sessions + 1]
        confirmed_date = bars[p + right_sessions]["trade_date"]

        if all(p_high > float(b["high"]) for b in left_slice) and all(p_high >= float(b["high"]) for b in right_slice):
            swing_highs.append({
                "pivot_date": bars[p]["trade_date"].isoformat(),
                "confirmed_at_session": confirmed_date.isoformat(),
                "price": round(p_high, 4),
                "raw_price": round(float(bars[p].get("raw_high", p_high)), 4),
                "method": f"ROLLING_SWING_HIGH_{left_sessions}L_{right_sessions}R",
            })

        if all(p_low < float(b["low"]) for b in left_slice) and all(p_low <= float(b["low"]) for b in right_slice):
            swing_lows.append({
                "pivot_date": bars[p]["trade_date"].isoformat(),
                "confirmed_at_session": confirmed_date.isoformat(),
                "price": round(p_low, 4),
                "raw_price": round(float(bars[p].get("raw_low", p_low)), 4),
                "method": f"ROLLING_SWING_LOW_{left_sessions}L_{right_sessions}R",
            })

    return {"swing_highs": swing_highs, "swing_lows": swing_lows}


def compute_price_structure(
    bars: list[dict[str, Any]],
    *,
    recent_window: int = 5,
    previous_window: int = 5,
    pivot_left: int = 3,
    pivot_right: int = 3,
) -> dict[str, Any]:
    """Compute non-overlapping 5-session HH/HL structure and confirmed rolling swing pivots."""
    n = len(bars)
    statuses: dict[str, str] = {}
    pivots = find_confirmed_swing_pivots(bars, left_sessions=pivot_left, right_sessions=pivot_right)

    needed = recent_window + previous_window
    if n < needed:
        statuses["price_structure_state"] = FeatureStatus.INSUFFICIENT_HISTORY.value
        return {
            "state": PriceStructureState.INSUFFICIENT_HISTORY.value,
            "higher_high": None,
            "higher_low": None,
            "recent_window": None,
            "previous_window": None,
            "confirmed_swing_high": pivots["swing_highs"][-1] if pivots["swing_highs"] else None,
            "confirmed_swing_low": pivots["swing_lows"][-1] if pivots["swing_lows"] else None,
            "all_confirmed_pivots_count": len(pivots["swing_highs"]) + len(pivots["swing_lows"]),
            "statuses": statuses,
        }

    recent = bars[-recent_window:]
    prev = bars[-needed:-recent_window]

    rec_high = max(float(b["high"]) for b in recent)
    rec_low = min(float(b["low"]) for b in recent)
    prev_high = max(float(b["high"]) for b in prev)
    prev_low = min(float(b["low"]) for b in prev)

    hh = rec_high > prev_high
    hl = rec_low > prev_low
    lh = rec_high < prev_high
    ll = rec_low < prev_low

    if hh and hl:
        state = PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value
    elif hh and not hl:
        state = PriceStructureState.HIGHER_HIGH_ONLY.value
    elif hl and not hh:
        state = PriceStructureState.HIGHER_LOW_ONLY.value
    elif lh and ll:
        state = PriceStructureState.LOWER_HIGH_AND_LOWER_LOW.value
    else:
        state = PriceStructureState.MIXED_STRUCTURE.value

    statuses["price_structure_state"] = FeatureStatus.AVAILABLE.value

    return {
        "state": state,
        "higher_high": hh,
        "higher_low": hl,
        "recent_window": {
            "start_date": recent[0]["trade_date"].isoformat(),
            "end_date": recent[-1]["trade_date"].isoformat(),
            "high": round(rec_high, 4),
            "low": round(rec_low, 4),
        },
        "previous_window": {
            "start_date": prev[0]["trade_date"].isoformat(),
            "end_date": prev[-1]["trade_date"].isoformat(),
            "high": round(prev_high, 4),
            "low": round(prev_low, 4),
        },
        "confirmed_swing_high": pivots["swing_highs"][-1] if pivots["swing_highs"] else None,
        "confirmed_swing_low": pivots["swing_lows"][-1] if pivots["swing_lows"] else None,
        "all_confirmed_pivots_count": len(pivots["swing_highs"]) + len(pivots["swing_lows"]),
        "statuses": statuses,
    }
