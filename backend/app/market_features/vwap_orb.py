"""Observational Intraday VWAP, Opening Range (09:15-09:30 IST) & Same-Time RVOL (Phase 2 Section 15).

STRICT SCOPE BOUNDARY:
- Observational features ONLY.
- NEVER emits BUY, ENTER, ORDER_READY, or entry trigger signals (Phase 5 owns entry triggers).
- Non-candidate stocks (outside POTENTIAL_BREAKOUT_ONLY scope) receive
  `NOT_EVALUATED_NOT_INTRADAY_CANDIDATE`, NEVER a fake/neutral VWAP result.
- Distinguishes `TRADE_LEVEL_EXACT` vs `BAR_PROXY_TYPICAL_PRICE` vs `UNAVAILABLE`.
- Opening range strictly uses bars within [09:15:00, 09:30:00) IST; NEVER bars starting >= 09:30.
- Same-time-of-day RVOL compares bucket volume ONLY against the exact same time bucket across
  prior completed sessions, excluding the current session.
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from app.market_features.contracts import BreakoutState, IntradayStatus, VwapMethod
from app.services.nse_swing.calendar_service import IST, ORB_15M_CLOSE_IST, REGULAR_CLOSE_IST, REGULAR_OPEN_IST

INTRADAY_ELIGIBLE_BREAKOUT_STATES: frozenset[str] = frozenset({
    BreakoutState.APPROACHING_LEVEL.value,
    BreakoutState.INTRADAY_PENETRATION_ONLY.value,
    BreakoutState.CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME.value,
    BreakoutState.CONFIRMED_DAILY_BREAKOUT.value,
})


def is_intraday_observation_candidate(
    breakout_state: str,
    *,
    scope: str = "POTENTIAL_BREAKOUT_ONLY",
    in_manual_watchlist: bool = False,
) -> bool:
    if scope == "ALL_UNIVERSE":
        return True
    if in_manual_watchlist:
        return True
    return breakout_state in INTRADAY_ELIGIBLE_BREAKOUT_STATES


def _normalize_bar_start_ist(
    bar: dict[str, Any],
    *,
    interval_minutes: int = 15,
    timestamp_convention: str = "BAR_START",
) -> datetime:
    """Normalize provider bar timestamp to IST bar-start datetime."""
    ts = bar["bar_start"]
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    dt_ist = ts.astimezone(IST) if ts.tzinfo else ts.replace(tzinfo=IST)
    if timestamp_convention == "BAR_END":
        from datetime import timedelta
        dt_ist = dt_ist - timedelta(minutes=interval_minutes)
    return dt_ist


def compute_intraday_observations(
    *,
    session_date: date,
    as_of_timestamp_ist: datetime,
    breakout_state: str,
    current_session_bars: list[dict[str, Any]] | None,
    prior_session_bars_by_date: dict[date, list[dict[str, Any]]] | None = None,
    trade_level_ticks: list[dict[str, Any]] | None = None,
    scope: str = "POTENTIAL_BREAKOUT_ONLY",
    in_manual_watchlist: bool = False,
    interval_minutes: int = 15,
    timestamp_convention: str = "BAR_START",
    provider_status: str | None = None,
) -> dict[str, Any]:
    """Compute observational VWAP, 09:15-09:30 Opening Range, and same-time-of-day RVOL."""
    as_of_ist = as_of_timestamp_ist.astimezone(IST) if as_of_timestamp_ist.tzinfo else as_of_timestamp_ist.replace(tzinfo=IST)

    # 1. Scope check (bounded provider scan)
    if not is_intraday_observation_candidate(
        breakout_state,
        scope=scope,
        in_manual_watchlist=in_manual_watchlist,
    ):
        return {
            "data_status": IntradayStatus.NOT_EVALUATED_NOT_INTRADAY_CANDIDATE.value,
            "vwap_value": None,
            "vwap_method": VwapMethod.UNAVAILABLE.value,
            "last_bar_close": None,
            "close_above_vwap": None,
            "distance_from_vwap_pct": None,
            "orb_status": "NOT_EVALUATED",
            "orb_high": None,
            "orb_low": None,
            "orb_midpoint": None,
            "close_above_orb_high": None,
            "tod_bucket": None,
            "tod_bucket_volume": None,
            "tod_baseline_mean_volume": None,
            "tod_baseline_sessions": 0,
            "intraday_rvol_bucket": None,
            "source_bar_ids": [],
            "quality_notes": ["Excluded from intraday fetch by POTENTIAL_BREAKOUT_ONLY scope."],
        }

    # Explicit provider state pass-through (rate-limit deferred / provider unavailable / stale)
    if provider_status in {
        IntradayStatus.PROVIDER_UNAVAILABLE.value,
        IntradayStatus.RATE_LIMIT_DEFERRED.value,
        IntradayStatus.SOURCE_STALE.value,
    }:
        return {
            "data_status": provider_status,
            "vwap_value": None,
            "vwap_method": VwapMethod.UNAVAILABLE.value,
            "last_bar_close": None,
            "close_above_vwap": None,
            "distance_from_vwap_pct": None,
            "orb_status": provider_status,
            "orb_high": None,
            "orb_low": None,
            "orb_midpoint": None,
            "close_above_orb_high": None,
            "tod_bucket": None,
            "tod_bucket_volume": None,
            "tod_baseline_mean_volume": None,
            "tod_baseline_sessions": 0,
            "intraday_rvol_bucket": None,
            "source_bar_ids": [],
            "quality_notes": [f"Intraday observation deferred/unavailable: {provider_status}"],
        }

    # 2. Filter & validate regular-session bars strictly at or before as_of_ist (NO LOOK-AHEAD!)
    if as_of_ist.date() == session_date and as_of_ist.time() < REGULAR_OPEN_IST:
        return {
            "data_status": IntradayStatus.PENDING_SESSION.value,
            "vwap_value": None,
            "vwap_method": VwapMethod.UNAVAILABLE.value,
            "last_bar_close": None,
            "close_above_vwap": None,
            "distance_from_vwap_pct": None,
            "orb_status": "PENDING",
            "orb_high": None,
            "orb_low": None,
            "orb_midpoint": None,
            "close_above_orb_high": None,
            "tod_bucket": None,
            "tod_bucket_volume": None,
            "tod_baseline_mean_volume": None,
            "tod_baseline_sessions": 0,
            "intraday_rvol_bucket": None,
            "source_bar_ids": [],
            "quality_notes": ["Session has not opened yet (before 09:15 IST)."],
        }

    if not current_session_bars:
        return {
            "data_status": IntradayStatus.INSUFFICIENT_INTRADAY_HISTORY.value,
            "vwap_value": None,
            "vwap_method": VwapMethod.UNAVAILABLE.value,
            "last_bar_close": None,
            "close_above_vwap": None,
            "distance_from_vwap_pct": None,
            "orb_status": "PENDING" if as_of_ist.time() < ORB_15M_CLOSE_IST else "UNAVAILABLE",
            "orb_high": None,
            "orb_low": None,
            "orb_midpoint": None,
            "close_above_orb_high": None,
            "tod_bucket": None,
            "tod_bucket_volume": None,
            "tod_baseline_mean_volume": None,
            "tod_baseline_sessions": 0,
            "intraday_rvol_bucket": None,
            "source_bar_ids": [],
            "quality_notes": ["No intraday bars available for session."],
        }

    valid_bars: list[tuple[datetime, dict[str, Any]]] = []
    seen_starts: set[datetime] = set()
    quality_notes: list[str] = []

    for b in current_session_bars:
        dt_start = _normalize_bar_start_ist(
            b, interval_minutes=interval_minutes, timestamp_convention=timestamp_convention
        )
        if dt_start.date() != session_date:
            continue
        if dt_start > as_of_ist:
            continue  # Zero look-ahead!
        if dt_start.time() < REGULAR_OPEN_IST or dt_start.time() >= REGULAR_CLOSE_IST:
            quality_notes.append(f"Excluded bar outside regular NSE hours: {dt_start.isoformat()}")
            continue
        if dt_start in seen_starts:
            quality_notes.append(f"Excluded duplicate intraday interval: {dt_start.isoformat()}")
            continue
        try:
            o, h, l, c = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
            v = int(b.get("volume") or 0)
        except (KeyError, TypeError, ValueError):
            quality_notes.append("Excluded malformed intraday bar.")
            continue
        if c <= 0 or h < max(o, c, l) - 1e-6 or l > min(o, c, h) + 1e-6 or v < 0:
            quality_notes.append(f"Invalid OHLCV on intraday bar {dt_start.isoformat()}")
            continue
        seen_starts.add(dt_start)
        valid_bars.append((dt_start, b))

    if not valid_bars:
        return {
            "data_status": IntradayStatus.INVALID_INTRADAY_BARS.value,
            "vwap_value": None,
            "vwap_method": VwapMethod.UNAVAILABLE.value,
            "last_bar_close": None,
            "close_above_vwap": None,
            "distance_from_vwap_pct": None,
            "orb_status": "UNAVAILABLE",
            "orb_high": None,
            "orb_low": None,
            "orb_midpoint": None,
            "close_above_orb_high": None,
            "tod_bucket": None,
            "tod_bucket_volume": None,
            "tod_baseline_mean_volume": None,
            "tod_baseline_sessions": 0,
            "intraday_rvol_bucket": None,
            "source_bar_ids": [],
            "quality_notes": quality_notes or ["All intraday bars failed validation."],
        }

    valid_bars.sort(key=lambda x: x[0])
    last_dt, last_bar = valid_bars[-1]
    last_close = round(float(last_bar["close"]), 4)
    source_bar_ids = [str(b.get("id") or dt.isoformat()) for dt, b in valid_bars]

    # 3. Session VWAP (prefer exact trade-level if provided; else visibly labelled bar proxy)
    vwap_val: float | None = None
    vwap_method = VwapMethod.UNAVAILABLE.value
    if trade_level_ticks:
        cum_pq = 0.0
        cum_q = 0
        for tk in trade_level_ticks:
            tk_ts = tk.get("timestamp")
            if isinstance(tk_ts, datetime):
                tk_ist = tk_ts.astimezone(IST) if tk_ts.tzinfo else tk_ts.replace(tzinfo=IST)
                if tk_ist > as_of_ist or tk_ist.date() != session_date:
                    continue
            q = int(tk.get("quantity") or tk.get("volume") or 0)
            p = float(tk.get("price") or 0.0)
            if q > 0 and p > 0:
                cum_pq += p * q
                cum_q += q
        if cum_q > 0:
            vwap_val = round(cum_pq / float(cum_q), 4)
            vwap_method = VwapMethod.TRADE_LEVEL_EXACT.value

    if vwap_val is None:
        cum_pv = 0.0
        cum_v = 0
        for _, b in valid_bars:
            tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
            vol = int(b.get("volume") or 0)
            if vol > 0:
                cum_pv += tp * vol
                cum_v += vol
        if cum_v > 0:
            vwap_val = round(cum_pv / float(cum_v), 4)
            vwap_method = VwapMethod.BAR_PROXY_TYPICAL_PRICE.value

    close_above_vwap = (last_close > vwap_val) if vwap_val is not None else None
    dist_vwap_pct = (
        round(((last_close - vwap_val) / vwap_val) * 100.0, 6)
        if (vwap_val is not None and vwap_val > 0)
        else None
    )

    # 4. Opening Range (09:15:00 - 09:30:00 IST — strictly bars with start in [09:15, 09:30))
    if as_of_ist.date() == session_date and as_of_ist.time() < ORB_15M_CLOSE_IST:
        orb_status = "PENDING"
        orb_high = orb_low = orb_mid = None
        close_above_orb = None
    else:
        orb_bars = [
            b for dt, b in valid_bars
            if REGULAR_OPEN_IST <= dt.time() < ORB_15M_CLOSE_IST
        ]
        if orb_bars:
            orb_high = round(max(float(b["high"]) for b in orb_bars), 4)
            orb_low = round(min(float(b["low"]) for b in orb_bars), 4)
            orb_mid = round((orb_high + orb_low) / 2.0, 4)
            orb_status = "AVAILABLE"
            close_above_orb = last_close > orb_high
        else:
            orb_status = "UNAVAILABLE"
            orb_high = orb_low = orb_mid = None
            close_above_orb = None

    # 5. Same-Time-of-Day Relative Volume (bucket vs prior completed sessions' EXACT SAME bucket!)
    cur_bucket = last_dt.strftime("%H:%M")
    cur_bucket_vol = int(last_bar.get("volume") or 0)
    prior_same_bucket_vols: list[int] = []

    if prior_session_bars_by_date:
        for p_date, p_bars in sorted(prior_session_bars_by_date.items()):
            if p_date >= session_date:
                continue  # Strictly exclude current & future sessions!
            for pb in p_bars:
                p_dt = _normalize_bar_start_ist(
                    pb, interval_minutes=interval_minutes, timestamp_convention=timestamp_convention
                )
                if p_dt.strftime("%H:%M") == cur_bucket:
                    pv = int(pb.get("volume") or 0)
                    if pv >= 0:
                        prior_same_bucket_vols.append(pv)
                    break

    tod_mean: float | None = None
    tod_rvol: float | None = None
    if prior_same_bucket_vols:
        tod_mean = round(sum(prior_same_bucket_vols) / float(len(prior_same_bucket_vols)), 4)
        if tod_mean > 0:
            tod_rvol = round(cur_bucket_vol / tod_mean, 6)

    return {
        "data_status": IntradayStatus.AVAILABLE.value,
        "vwap_value": vwap_val,
        "vwap_method": vwap_method,
        "last_bar_close": last_close,
        "close_above_vwap": close_above_vwap,
        "distance_from_vwap_pct": dist_vwap_pct,
        "orb_status": orb_status,
        "orb_high": orb_high,
        "orb_low": orb_low,
        "orb_midpoint": orb_mid,
        "close_above_orb_high": close_above_orb,
        "tod_bucket": cur_bucket,
        "tod_bucket_volume": cur_bucket_vol,
        "tod_baseline_mean_volume": tod_mean,
        "tod_baseline_sessions": len(prior_same_bucket_vols),
        "intraday_rvol_bucket": tod_rvol,
        "source_bar_ids": source_bar_ids,
        "quality_notes": quality_notes,
    }
