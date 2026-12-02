"""Zero-Lookahead Breakout & Consolidation Reference Calculations (Phase 2 Section 11).

Non-negotiable rules:
1. Prior breakout reference windows strictly EXCLUDE session `t` (`bars[:-1]`).
2. 252-session / 52-week high & low require strictly >= 252 prior completed sessions
   (i.e. >= 253 total observations ending on `t`). If 200-252 observations exist,
   set 252-session fields to None and emit `INSUFFICIENT_HISTORY_252`.
3. Confirmation formula (Section 11.2):
   `close[t] > reference_level[t] + max(tick_size, reference_level[t] * buffer_pct / 100)`.
4. Failed breakout (Section 11.4): ONLY triggered after a prior close-confirmed daily
   breakout closes below `reference_level - buffer` without being superseded.
   Descriptive invalidation warning ONLY — never generates short/reversal signals.
5. Consolidation width: purely descriptive percentage range (`UNCLASSIFIED_RANGE`),
   NEVER ATR or volatility contraction!
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.market_features.contracts import BreakoutState, BreakoutType, FeatureStatus


def _window_extremes(prior_bars: list[dict[str, Any]], window_len: int) -> dict[str, Any] | None:
    if len(prior_bars) < window_len:
        return None
    slc = prior_bars[-window_len:]
    max_bar = max(slc, key=lambda b: b["high"])
    min_bar = min(slc, key=lambda b: b["low"])
    return {
        "high": round(float(max_bar["high"]), 4),
        "raw_high": round(float(max_bar.get("raw_high", max_bar["high"])), 4),
        "high_date": max_bar["trade_date"].isoformat(),
        "low": round(float(min_bar["low"]), 4),
        "raw_low": round(float(min_bar.get("raw_low", min_bar["low"])), 4),
        "low_date": min_bar["trade_date"].isoformat(),
        "window_start": slc[0]["trade_date"].isoformat(),
        "window_end": slc[-1]["trade_date"].isoformat(),
    }


def _completed_prior_week_extremes(bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """High/low of the most recent COMPLETED ISO calendar week containing exchange sessions strictly before current week."""
    if not bars:
        return None
    cur_iso = bars[-1]["trade_date"].isocalendar()[:2]  # (year, week)
    prior_weeks: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for b in bars[:-1]:
        wk = b["trade_date"].isocalendar()[:2]
        if wk < cur_iso:
            prior_weeks.setdefault(wk, []).append(b)
    if not prior_weeks:
        return None
    latest_wk = max(prior_weeks.keys())
    slc = prior_weeks[latest_wk]
    max_b = max(slc, key=lambda b: b["high"])
    min_b = min(slc, key=lambda b: b["low"])
    return {
        "iso_week": f"{latest_wk[0]}-W{latest_wk[1]:02d}",
        "high": round(float(max_b["high"]), 4),
        "raw_high": round(float(max_b.get("raw_high", max_b["high"])), 4),
        "high_date": max_b["trade_date"].isoformat(),
        "low": round(float(min_b["low"]), 4),
        "raw_low": round(float(min_b.get("raw_low", min_b["low"])), 4),
        "low_date": min_b["trade_date"].isoformat(),
        "known_from_session": slc[-1]["trade_date"].isoformat(),
    }


def _completed_prior_month_extremes(bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """High/low of the most recent COMPLETED calendar month strictly before current month."""
    if not bars:
        return None
    cur_ym = (bars[-1]["trade_date"].year, bars[-1]["trade_date"].month)
    prior_months: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for b in bars[:-1]:
        ym = (b["trade_date"].year, b["trade_date"].month)
        if ym < cur_ym:
            prior_months.setdefault(ym, []).append(b)
    if not prior_months:
        return None
    latest_ym = max(prior_months.keys())
    slc = prior_months[latest_ym]
    max_b = max(slc, key=lambda b: b["high"])
    min_b = min(slc, key=lambda b: b["low"])
    return {
        "month": f"{latest_ym[0]}-{latest_ym[1]:02d}",
        "high": round(float(max_b["high"]), 4),
        "raw_high": round(float(max_b.get("raw_high", max_b["high"])), 4),
        "high_date": max_b["trade_date"].isoformat(),
        "low": round(float(min_b["low"]), 4),
        "raw_low": round(float(min_b.get("raw_low", min_b["low"])), 4),
        "low_date": min_b["trade_date"].isoformat(),
        "known_from_session": slc[-1]["trade_date"].isoformat(),
    }


def _buffer_amount(ref: float, tick_size: float, buffer_pct: float) -> float:
    return max(float(tick_size), ref * (float(buffer_pct) / 100.0))


def _detect_recent_failed_breakout(
    bars: list[dict[str, Any]],
    *,
    tick_size: float,
    buffer_pct: float,
    volume_ratio_min: float,
    lookback_scan: int = 10,
) -> dict[str, Any]:
    """Detect whether a prior CONFIRMED_DAILY_BREAKOUT within the last `lookback_scan` sessions
    subsequently closed below `breakout_level - buffer` (Section 11.4).
    """
    n = len(bars)
    if n < 22:
        return {"failed": False}

    # Scan backwards from t-1 up to lookback_scan sessions for the latest confirmed breakout
    start_idx = max(20, n - 1 - lookback_scan)
    last_confirmed: tuple[int, str, float, date] | None = None

    for idx in range(start_idx, n - 1):
        prior_20 = bars[idx - 20 : idx]
        ref_20 = max(b["high"] for b in prior_20)
        buf = _buffer_amount(ref_20, tick_size, buffer_pct)
        # Require volume confirmation on that prior breakout day too!
        prior_vols = [int(b["volume"]) for b in prior_20]
        mean_v = sum(prior_vols) / float(len(prior_vols)) if prior_vols else 0.0
        vol_ok = mean_v > 0 and (int(bars[idx]["volume"]) / mean_v) >= volume_ratio_min
        if float(bars[idx]["close"]) > ref_20 + buf and vol_ok:
            last_confirmed = (idx, BreakoutType.HIGH_20D.value, ref_20, bars[idx]["trade_date"])

    if last_confirmed is None:
        return {"failed": False}

    bk_idx, bk_type, bk_level, bk_date = last_confirmed
    inv_buf = _buffer_amount(bk_level, tick_size, buffer_pct)
    invalidation_price = bk_level - inv_buf

    # Check if any completed session AFTER bk_idx up to t closed below invalidation_price
    for check_idx in range(bk_idx + 1, n):
        c = float(bars[check_idx]["close"])
        if c < invalidation_price:
            return {
                "failed": True,
                "prior_breakout_type": bk_type,
                "prior_breakout_date": bk_date.isoformat(),
                "prior_breakout_level": round(bk_level, 4),
                "invalidation_threshold": round(invalidation_price, 4),
                "first_failure_date": bars[check_idx]["trade_date"].isoformat(),
                "failure_close": round(c, 4),
                "sessions_since_breakout": check_idx - bk_idx,
            }
    return {"failed": False}


def compute_breakout_features(
    bars: list[dict[str, Any]],
    *,
    volume_ratio_20d_mean: float | None,
    tick_size: float = 0.05,
    confirmation_buffer_pct: float = 0.10,
    near_level_max_distance_pct: float = 2.0,
    volume_ratio_min: float = 1.5,
    required_sessions_for_252d: int = 253,
    range_sessions_min: int = 5,
    range_sessions_max: int = 20,
) -> dict[str, Any]:
    """Compute all prior-session breakout references and descriptive breakout state."""
    n = len(bars)
    statuses: dict[str, str] = {}

    if n < 2:
        return {
            "breakout_type": None,
            "breakout_state": BreakoutState.DATA_INCOMPLETE.value,
            "reference_level": None,
            "distance_pct": None,
            "qualifying_breakouts": [],
            "references": {},
            "consolidation_range": {"status": FeatureStatus.INSUFFICIENT_HISTORY.value, "label": "UNCLASSIFIED_RANGE"},
            "failed_breakout": {"failed": False},
            "statuses": {
                "prior_5d_high": FeatureStatus.INSUFFICIENT_HISTORY.value,
                "prior_20d_high": FeatureStatus.INSUFFICIENT_HISTORY.value,
                "prior_50d_high": FeatureStatus.INSUFFICIENT_HISTORY.value,
                "prior_252d_high": FeatureStatus.INSUFFICIENT_HISTORY_252.value,
                "breakout_state": FeatureStatus.INSUFFICIENT_HISTORY.value,
            },
        }

    prior = bars[:-1]
    cur = bars[-1]
    cur_close = float(cur["close"])
    cur_high = float(cur["high"])
    cur_low = float(cur["low"])

    ref_5d = _window_extremes(prior, 5)
    # Range 5-20D: use prior min(len(prior), 10) when >= range_sessions_min (5..20 window)
    range_len = min(len(prior), max(range_sessions_min, min(10, range_sessions_max)))
    ref_range = _window_extremes(prior, range_len) if len(prior) >= range_sessions_min else None
    ref_20d = _window_extremes(prior, 20)
    ref_50d = _window_extremes(prior, 50)

    # STRICT 253-observation gate for 252-session high/low (252 prior completed sessions + session t)
    if n >= required_sessions_for_252d and len(prior) >= 252:
        ref_252d = _window_extremes(prior, 252)
        statuses["prior_252d_high"] = FeatureStatus.AVAILABLE.value
        statuses["prior_252d_low"] = FeatureStatus.AVAILABLE.value
    else:
        ref_252d = None
        statuses["prior_252d_high"] = FeatureStatus.INSUFFICIENT_HISTORY_252.value
        statuses["prior_252d_low"] = FeatureStatus.INSUFFICIENT_HISTORY_252.value

    ref_prev_week = _completed_prior_week_extremes(bars)
    ref_prev_month = _completed_prior_month_extremes(bars)

    statuses["prior_5d_high"] = FeatureStatus.AVAILABLE.value if ref_5d else FeatureStatus.INSUFFICIENT_HISTORY.value
    statuses["prior_20d_high"] = FeatureStatus.AVAILABLE.value if ref_20d else FeatureStatus.INSUFFICIENT_HISTORY.value
    statuses["prior_50d_high"] = FeatureStatus.AVAILABLE.value if ref_50d else FeatureStatus.INSUFFICIENT_HISTORY.value
    statuses["prior_week_high"] = FeatureStatus.AVAILABLE.value if ref_prev_week else FeatureStatus.INSUFFICIENT_HISTORY.value
    statuses["prior_month_high"] = FeatureStatus.AVAILABLE.value if ref_prev_month else FeatureStatus.INSUFFICIENT_HISTORY.value

    # Consolidation descriptive range width (NO ATR, NO volatility contraction!)
    consolidation_info: dict[str, Any]
    if ref_range and ref_range["low"] > 0:
        width_pct = round(((ref_range["high"] - ref_range["low"]) / ref_range["low"]) * 100.0, 4)
        consolidation_info = {
            "status": FeatureStatus.AVAILABLE.value,
            "window_sessions": range_len,
            "range_high": ref_range["high"],
            "range_low": ref_range["low"],
            "range_width_pct": width_pct,
            "label": "UNCLASSIFIED_RANGE",
        }
    else:
        consolidation_info = {
            "status": FeatureStatus.INSUFFICIENT_HISTORY.value,
            "window_sessions": 0,
            "range_high": None,
            "range_low": None,
            "range_width_pct": None,
            "label": "UNCLASSIFIED_RANGE",
        }

    # Evaluate each breakout type strictly: close[t] > ref + max(tick, ref * buffer_pct / 100)
    ordered_refs: list[tuple[str, dict[str, Any] | None]] = [
        (BreakoutType.HIGH_52W.value, ref_252d),
        (BreakoutType.HIGH_50D.value, ref_50d),
        (BreakoutType.HIGH_20D.value, ref_20d),
        (BreakoutType.RANGE_5_20D.value, ref_range),
    ]

    qualifying_close_above: list[dict[str, Any]] = []
    intraday_penetrations: list[dict[str, Any]] = []

    for btype, rinfo in ordered_refs:
        if rinfo is None:
            continue
        lvl = float(rinfo["high"])
        buf = _buffer_amount(lvl, tick_size, confirmation_buffer_pct)
        threshold = lvl + buf
        if cur_close > threshold:
            qualifying_close_above.append({
                "type": btype,
                "reference_level": lvl,
                "threshold": round(threshold, 4),
                "buffer": round(buf, 4),
                "level_date": rinfo["high_date"],
                "window_start": rinfo["window_start"],
                "window_end": rinfo["window_end"],
            })
        elif cur_high > lvl:
            intraday_penetrations.append({
                "type": btype,
                "reference_level": lvl,
                "level_date": rinfo["high_date"],
            })

    failed_info = _detect_recent_failed_breakout(
        bars,
        tick_size=tick_size,
        buffer_pct=confirmation_buffer_pct,
        volume_ratio_min=volume_ratio_min,
    )

    vol_confirmed = volume_ratio_20d_mean is not None and volume_ratio_20d_mean >= volume_ratio_min

    best_type: str | None = None
    active_ref_lvl: float | None = None
    active_ref_meta: dict[str, Any] | None = None
    intraday_touched = False
    daily_close_confirmed = False

    if qualifying_close_above:
        best = qualifying_close_above[0]
        best_type = best["type"]
        active_ref_lvl = best["reference_level"]
        active_ref_meta = best
        intraday_touched = True
        daily_close_confirmed = True
        if vol_confirmed:
            state = BreakoutState.CONFIRMED_DAILY_BREAKOUT.value
        else:
            state = BreakoutState.CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME.value
    elif failed_info.get("failed"):
        best_type = failed_info["prior_breakout_type"]
        active_ref_lvl = float(failed_info["prior_breakout_level"])
        state = BreakoutState.FAILED_BREAKOUT.value
    elif intraday_penetrations:
        pen = intraday_penetrations[0]
        best_type = pen["type"]
        active_ref_lvl = pen["reference_level"]
        active_ref_meta = pen
        intraday_touched = True
        state = BreakoutState.INTRADAY_PENETRATION_ONLY.value
    else:
        # Check approaching level (0% to near_level_max_distance_pct below valid prior reference)
        approaching_cand: tuple[str, float, float, dict[str, Any]] | None = None
        for btype, rinfo in ordered_refs:
            if rinfo is None:
                continue
            lvl = float(rinfo["high"])
            if lvl <= 0:
                continue
            signed_dist = ((cur_close - lvl) / lvl) * 100.0
            # Strictly below/at threshold (since not close-confirmed above) and within [-near_max, +buffer]
            if -near_level_max_distance_pct <= signed_dist <= confirmation_buffer_pct:
                approaching_cand = (btype, lvl, signed_dist, rinfo)
                break
        if approaching_cand is not None:
            best_type, active_ref_lvl, _, active_ref_meta = approaching_cand
            state = BreakoutState.APPROACHING_LEVEL.value
        else:
            # Default primary reference for distance display: 20D high if available else range high
            fallback = ref_20d or ref_range
            if fallback is not None:
                best_type = BreakoutType.HIGH_20D.value if ref_20d else BreakoutType.RANGE_5_20D.value
                active_ref_lvl = float(fallback["high"])
                active_ref_meta = fallback
                state = BreakoutState.NO_BREAKOUT.value
            else:
                state = BreakoutState.DATA_INCOMPLETE.value

    # Signed directional distance: positive = close above ref, negative = close below ref
    distance_pct: float | None = None
    if active_ref_lvl is not None and active_ref_lvl > 0:
        distance_pct = round(((cur_close - active_ref_lvl) / active_ref_lvl) * 100.0, 6)

    statuses["breakout_state"] = (
        FeatureStatus.AVAILABLE.value
        if state != BreakoutState.DATA_INCOMPLETE.value
        else FeatureStatus.INSUFFICIENT_HISTORY.value
    )

    return {
        "breakout_type": best_type,
        "breakout_state": state,
        "reference_level": round(active_ref_lvl, 4) if active_ref_lvl is not None else None,
        "distance_pct": distance_pct,
        "intraday_penetration": intraday_touched,
        "daily_close_confirmed": daily_close_confirmed,
        "volume_ratio_20d_mean": volume_ratio_20d_mean,
        "volume_confirmed": vol_confirmed,
        "qualifying_breakouts": qualifying_close_above,
        "active_reference_meta": active_ref_meta,
        "session_high": round(cur_high, 4),
        "session_low": round(cur_low, 4),
        "session_close": round(cur_close, 4),
        "references": {
            "prior_5d": ref_5d,
            "prior_range_5_20d": ref_range,
            "prior_20d": ref_20d,
            "prior_50d": ref_50d,
            "prior_252d": ref_252d,
            "prior_week": ref_prev_week,
            "prior_month": ref_prev_month,
        },
        "consolidation_range": consolidation_info,
        "failed_breakout": failed_info,
        "statuses": statuses,
    }
