"""Engine A: Deterministic Multi-Timeframe Chart Pattern Intelligence (All 72 Source Entries).

Hard constraints enforced by construction:
- ZERO ATR or volatility-based tolerances (tick-size-aware + fixed price-percentage tolerances only).
- Confirmed right-side pivots ONLY (zero repainting, zero look-ahead; detected_at >= confirmation bar).
- Corporate-action-adjusted completed bars only.
- Bearish patterns are strictly RISK_WARNING (long-only; never short entries).
- Pullback method DISABLED_BY_POLICY; ATR DISABLED_BY_POLICY; Support/Resistance CONTEXT_ONLY.
- Candlestick patterns (IDs 59..72) DETECT_AND_DISPLAY as CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY
  (zero standalone entries, zero score contribution).
- Overlap clustering prevents double-counting the same geometry under multiple names.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from app.pattern_event_intel import PATTERN_EVENT_INTEL_VERSION
from app.pattern_event_intel.catalogues import load_pattern_catalogue_72
from app.pattern_event_intel.pattern_config import (
    ACTIVE_PATTERN_STATES,
    CHANNEL_MAX_RESIDUAL_TO_HEIGHT,
    CHANNEL_MIN_TOTAL_TOUCHES,
    CONFIRM_CLOSE_EPS,
    FAMILY_SPECIFICITY_RANK,
    FLAG_MAX_CONS_TO_POLE,
    FLAG_MAX_RETRACE,
    FLAG_POLE_MIN_PCT,
    FLAT_DRIFT_TO_HEIGHT_MAX,
    GENERIC_STRUCTURE_IDS,
    HARMONIC_FIB_TOL,
    HS_HEAD_MIN_TO_HEIGHT,
    HS_SHOULDER_MAX_TO_HEIGHT,
    INSIDE_OUTSIDE_MIN_RANGE_PCT,
    INVALIDATION_CLOSE_EPS,
    MIN_BARS_REQUIRED,
    MIN_BOUNDARY_TOUCHES,
    MIN_DURATION_BARS,
    MIN_PATTERN_HEIGHT_PCT,
    MONTHLY_ELIGIBLE_SIDS,
    PIVOT_CLUSTER_OVERLAP_MIN,
    PRIOR_TREND_LOOKBACK_MULT,
    PRIOR_TREND_MIN_HEIGHT_MULT,
    SLOPED_DRIFT_TO_HEIGHT_MIN,
    SYMMETRY_MAX_TO_HEIGHT,
    TERMINAL_PATTERN_STATES,
    TICK_SIZE_INR,
    TIMEFRAME_PRIORITY,
    TIME_STOP_SESSIONS,
    ZIGZAG_MIN_SWING_PCT,
    get_lifecycle_limits,
)

# Fixed percentage zigzag thresholds by timeframe (NO ATR!) — sourced from pattern_config.py
TF_PIVOT_PCT: dict[str, float] = dict(ZIGZAG_MIN_SWING_PCT)
TF_MIN_BARS: dict[str, int] = dict(MIN_BARS_REQUIRED)


@dataclass(frozen=True)
class Bar:
    time: str  # ISO date or ISO datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    corp_action_flag: bool = False


@dataclass(frozen=True)
class Pivot:
    idx: int
    time: str
    price: float
    kind: str  # "HIGH" | "LOW"
    confirmed_idx: int
    confirmed_time: str


@dataclass
class PatternDetectionResult:
    pattern_id: str
    source_pattern_ids: list[int]
    pattern_name: str
    pattern_family: str
    timeframe: str
    state: str  # FORMING | COMPLETED_UNCONFIRMED | CONFIRMED | FAILED | EXPIRED | NOT_EVALUABLE
    direction: str  # BULLISH | BEARISH | NEUTRAL | MIXED
    policy_role: str
    trade_eligibility_impact: str
    evidence_grade: str  # A | B | C | INSUFFICIENT
    quality_score: float  # 0..1
    formation_started_at: str
    formation_ended_at: str
    detected_at: str
    confirmed_at: str | None
    trigger_level: float | None
    invalidation_level: float | None
    measured_target: float | None
    volume_ratio: float | None
    pivots: list[dict[str, Any]]
    overlay: dict[str, Any]
    tolerances: dict[str, Any]
    explanation: str
    contradictions: list[str] = field(default_factory=list)
    dq_flags: list[str] = field(default_factory=list)
    start_idx: int = 0
    end_idx: int = 0
    detected_idx: int = 0
    confirmed_on_detection_bar: bool = False
    volume_confirmed: float | None = None
    failed_at: str | None = None
    expired_at: str | None = None
    target_hit_at: str | None = None
    status_history: list[dict[str, Any]] = field(default_factory=list)
    overlap_cluster_id: str | None = None
    is_primary_in_cluster: bool = True
    aliases: list[str] = field(default_factory=list)


def _round_tick(px: float | None) -> float | None:
    if px is None or not math.isfinite(px):
        return None
    return round(round(px / TICK_SIZE_INR) * TICK_SIZE_INR, 2)


def _pct_diff(a: float, b: float) -> float:
    denom = max(abs(a), abs(b), TICK_SIZE_INR)
    return abs(a - b) / denom


def _rel_vol(bars: list[Bar], idx: int, lookback: int = 20) -> float | None:
    start = max(0, idx - lookback)
    prior = [b.volume for b in bars[start:idx] if b.volume > 0]
    if len(prior) < 5 or bars[idx].volume <= 0:
        return None
    avg = sum(prior) / len(prior)
    return round(bars[idx].volume / avg, 2) if avg > 0 else None


def _linreg_slope(points: list[tuple[int, float]]) -> tuple[float, float]:
    """Return (slope, intercept) in price-per-bar coordinates."""
    n = len(points)
    if n < 2:
        return 0.0, (points[0][1] if points else 0.0)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    num = sum((p[0] - mx) * (p[1] - my) for p in points)
    den = sum((p[0] - mx) ** 2 for p in points)
    if den == 0:
        return 0.0, my
    slope = num / den
    return slope, my - slope * mx


def resample_daily_to_weekly(daily_bars: list[Bar], *, drop_incomplete_last: bool = False) -> list[Bar]:
    """Deterministically aggregate daily NSE bars into ISO-week completed weekly bars."""
    if not daily_bars:
        return []
    buckets: dict[tuple[int, int], list[Bar]] = {}
    order: list[tuple[int, int]] = []
    for b in daily_bars:
        d = date.fromisoformat(b.time[:10])
        iso = d.isocalendar()
        key = (iso.year, iso.week)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(b)

    out: list[Bar] = []
    for i, key in enumerate(order):
        grp = buckets[key]
        if drop_incomplete_last and i == len(order) - 1:
            last_d = date.fromisoformat(grp[-1].time[:10])
            # Weekday 4 == Friday; keep if Friday or >= 4 sessions in holiday-shortened week
            if last_d.weekday() < 4 and len(grp) < 4:
                continue
        out.append(
            Bar(
                time=grp[-1].time[:10],
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
                corp_action_flag=any(x.corp_action_flag for x in grp),
            )
        )
    return out


def resample_daily_to_monthly(daily_bars: list[Bar]) -> list[Bar]:
    """Deterministically aggregate daily bars into calendar-month (YYYY-MM) candles."""
    if not daily_bars:
        return []
    buckets: dict[str, list[Bar]] = {}
    order: list[str] = []
    for b in daily_bars:
        ym = b.time[:7]
        if ym not in buckets:
            buckets[ym] = []
            order.append(ym)
        buckets[ym].append(b)
    out: list[Bar] = []
    for ym in order:
        grp = buckets[ym]
        out.append(
            Bar(
                time=grp[-1].time[:10],
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
                corp_action_flag=any(x.corp_action_flag for x in grp),
            )
        )
    return out


def resample_15m_to_1h(bars_15m: list[Bar]) -> list[Bar]:
    """Deterministically aggregate 15m NSE intraday bars into completed 60-minute session buckets."""
    if not bars_15m:
        return []
    buckets: dict[tuple[str, int], list[Bar]] = {}
    order: list[tuple[str, int]] = []
    for b in bars_15m:
        ts = b.time
        d_str = ts[:10]
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            # Group into 60m buckets anchored at market open minute offset
            mins = dt.hour * 60 + dt.minute
            bkt = mins // 60
        except Exception:
            bkt = 0
        key = (d_str, bkt)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(b)

    out: list[Bar] = []
    for key in order:
        grp = buckets[key]
        if len(grp) < 2:
            continue
        out.append(
            Bar(
                time=grp[-1].time,
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
            )
        )
    return out


def extract_confirmed_pivots(
    bars: list[Bar],
    *,
    pct_threshold: float,
    right_confirm: int = 2,
) -> list[Pivot]:
    """Shared zero-repaint confirmed zigzag pivot extractor (NO ATR!).

    A pivot at index `i` is ONLY confirmed once at least `right_confirm` completed bars
    after `i` exist (`i + right_confirm < len(bars)`) AND price reversed by `pct_threshold`.
    """
    n = len(bars)
    if n < right_confirm * 2 + 3:
        return []

    raw_swings: list[tuple[int, float, str]] = []
    # Local fractal extrema confirmed strictly by `right_confirm` right-side completed bars
    usable_end = n - right_confirm
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    rc = right_confirm
    for i in range(rc, usable_end):
        hi = highs[i]
        lo = lows[i]
        # Fast inline 2-bar check for default rc=2 (avoids generator overhead in hot loop)
        if rc == 2:
            lh = highs[i - 2] if highs[i - 2] > highs[i - 1] else highs[i - 1]
            rh = highs[i + 1] if highs[i + 1] > highs[i + 2] else highs[i + 2]
            ll = lows[i - 2] if lows[i - 2] < lows[i - 1] else lows[i - 1]
            rl = lows[i + 1] if lows[i + 1] < lows[i + 2] else lows[i + 2]
        else:
            lh = max(highs[i - rc : i])
            rh = max(highs[i + 1 : i + rc + 1])
            ll = min(lows[i - rc : i])
            rl = min(lows[i + 1 : i + rc + 1])

        if hi >= lh and hi >= rh and (hi > lh or hi > rh):
            raw_swings.append((i, hi, "HIGH"))
        if lo <= ll and lo <= rl and (lo < ll or lo < rl):
            raw_swings.append((i, lo, "LOW"))

    # Filter into alternating percentage-significant zigzag swings
    pivots: list[Pivot] = []
    for idx, px, kind in raw_swings:
        c_idx = idx + right_confirm
        c_time = bars[c_idx].time
        cand = Pivot(idx=idx, time=bars[idx].time, price=px, kind=kind, confirmed_idx=c_idx, confirmed_time=c_time)
        if not pivots:
            pivots.append(cand)
            continue
        last = pivots[-1]
        if last.kind == kind:
            if (kind == "HIGH" and px > last.price) or (kind == "LOW" and px < last.price):
                pivots[-1] = cand
        else:
            if _pct_diff(px, last.price) >= pct_threshold:
                pivots.append(cand)
    return pivots


def _make_policy_meta(role_in_cat: str, direction: str, family: str) -> tuple[str, str]:
    if family == "candlestick" or role_in_cat == "context_only_disabled_for_entries":
        return "CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY", "NONE_DISPLAY_ONLY"
    if direction == "BEARISH" or role_in_cat == "risk_context_only":
        return "RISK_WARNING_LONG_ONLY", "RISK_WARNING_OR_INVALIDATE_LONG"
    if role_in_cat == "context_and_setup":
        return "SETUP_CONTEXT_REQUIRES_BREAKOUT_GATES", "SETUP_CONTEXT_ONLY"
    return "CONTEXT_ONLY", "CONTEXT_ONLY"


def _grade_from_score(score: float) -> str:
    if score >= 0.78:
        return "A"
    if score >= 0.60:
        return "B"
    if score >= 0.42:
        return "C"
    return "INSUFFICIENT"


def _label_defining_pivots(sid: int, family: str, pivots: list[Pivot]) -> list[dict[str, Any]]:
    """Assign deterministic, range-invariant semantic labels to every defining pivot."""
    if not pivots:
        return []
    # Deduplicate by (idx, kind) preserving chronological order unless harmonic/explicit sequence
    if family == "harmonic":
        if sid == 49:
            h_lbls = ["A", "B", "C", "D"]
        elif sid == 58:
            h_lbls = ["P1", "D1", "R1", "D2", "R2", "D3"]
        else:
            h_lbls = ["X", "A", "B", "C", "D"]
        return [
            {
                "idx": p.idx,
                "time": p.time,
                "price": round(p.price, 2),
                "kind": p.kind,
                "label": h_lbls[i] if i < len(h_lbls) else f"P{i + 1}",
                "confirmed_time": p.confirmed_time,
            }
            for i, p in enumerate(pivots)
        ]

    # Sort chronologically & deduplicate identical (idx, kind) pivots
    seen: set[tuple[int, str]] = set()
    ordered: list[Pivot] = []
    for p in sorted(pivots, key=lambda x: (x.idx, 0 if x.kind == "LOW" else 1)):
        k = (p.idx, p.kind)
        if k not in seen:
            seen.add(k)
            ordered.append(p)

    fixed_map: dict[int, list[str]] = {
        1: ["L1", "N", "L2"],
        9: ["H1", "N", "H2"],
        2: ["LS", "N1", "H", "N2", "RS"],
        10: ["LS", "N1", "H", "N2", "RS"],
        3: ["L1", "N1", "L2", "N2", "L3"],
        11: ["H1", "N1", "H2", "N2", "H3"],
        40: ["1", "2", "3"],
    }
    if sid in fixed_map and len(ordered) == len(fixed_map[sid]):
        labels = fixed_map[sid]
        return [
            {
                "idx": p.idx,
                "time": p.time,
                "price": round(p.price, 2),
                "kind": p.kind,
                "label": labels[i],
                "confirmed_time": p.confirmed_time,
            }
            for i, p in enumerate(ordered)
        ]

    # Default chronological H1, H2... / L1, L2... stable across every chart zoom range!
    h_cnt = 0
    l_cnt = 0
    out: list[dict[str, Any]] = []
    for p in ordered:
        if p.kind == "HIGH":
            h_cnt += 1
            lbl = f"H{h_cnt}"
        else:
            l_cnt += 1
            lbl = f"L{l_cnt}"
        out.append({
            "idx": p.idx,
            "time": p.time,
            "price": round(p.price, 2),
            "kind": p.kind,
            "label": lbl,
            "confirmed_time": p.confirmed_time,
        })
    return out


def _mk_det(
    *,
    sid: int,
    cat_by_id: dict[int, dict[str, Any]],
    timeframe: str,
    bars: list[Bar],
    state: str,
    direction: str,
    quality_score: float,
    start_idx: int,
    end_idx: int,
    detected_idx: int,
    confirmed_idx: int | None,
    trigger: float | None,
    invalidation: float | None,
    target: float | None,
    pivots: list[Pivot],
    overlay: dict[str, Any],
    tolerances: dict[str, Any],
    explanation: str,
    extra_sids: list[int] | None = None,
    contradictions: list[str] | None = None,
    dq_flags: list[str] | None = None,
    name_override: str | None = None,
) -> PatternDetectionResult:
    meta = cat_by_id[sid]
    sids = sorted({sid, *(extra_sids or [])})
    pol_role, elig_imp = _make_policy_meta(meta["role_in_5_session_system"], direction, meta["pattern_family"])
    det_idx = min(max(detected_idx, end_idx), len(bars) - 1)
    conf_time = bars[min(confirmed_idx, len(bars) - 1)].time if confirmed_idx is not None else None
    vol_r = _rel_vol(bars, det_idx)
    labeled_pivots = _label_defining_pivots(sid, meta["pattern_family"], pivots)
    return PatternDetectionResult(
        pattern_id=meta["canonical_pattern_key"],
        source_pattern_ids=sids,
        pattern_name=name_override or meta["pattern_name"],
        pattern_family=meta["pattern_family"],
        timeframe=timeframe,
        state=state,
        direction=direction,
        policy_role=pol_role,
        trade_eligibility_impact=elig_imp,
        evidence_grade=_grade_from_score(quality_score),
        quality_score=round(min(1.0, max(0.0, quality_score)), 3),
        formation_started_at=bars[max(0, start_idx)].time,
        formation_ended_at=bars[min(end_idx, len(bars) - 1)].time,
        detected_at=bars[det_idx].time,
        confirmed_at=conf_time,
        trigger_level=_round_tick(trigger),
        invalidation_level=_round_tick(invalidation),
        measured_target=_round_tick(target),
        volume_ratio=vol_r,
        pivots=labeled_pivots,
        overlay=overlay,
        tolerances={**tolerances, "tick_size": TICK_SIZE_INR, "atr_used": False},
        explanation=explanation,
        contradictions=contradictions or [],
        dq_flags=dq_flags or [],
        start_idx=max(0, start_idx),
        end_idx=min(end_idx, len(bars) - 1),
        detected_idx=det_idx,
    )


def evaluate_detection_lifecycle(
    det: PatternDetectionResult,
    bars: list[Bar],
    *,
    as_of_date: date | None = None,
    latest_daily_close: float | None = None,
    trading_sessions_after_last_bar: int = 0,
    initial_history: list[dict[str, Any]] | None = None,
) -> PatternDetectionResult:
    """Deterministic P0 pattern lifecycle state machine (bar-by-bar, zero look-ahead).

    Transitions:
        FORMING -> CONFIRMED -> TARGET_HIT | FAILED | EXPIRED
        FORMING -> FAILED | EXPIRED
    Terminal states: TARGET_HIT, FAILED, EXPIRED.
    """
    if not bars:
        return det

    n = len(bars)
    det_idx = max(0, min(det.detected_idx, n - 1))
    det.detected_idx = det_idx
    det.detected_at = bars[det_idx].time
    limits = get_lifecycle_limits(det.timeframe)
    as_of_label = as_of_date.isoformat() if as_of_date else bars[-1].time
    extra_bars = int(round(max(0, trading_sessions_after_last_bar) * limits.bars_per_session))

    cat_by_id = _get_cat_map()
    primary_sid = det.source_pattern_ids[0] if det.source_pattern_ids else None
    cat_meta = cat_by_id.get(primary_sid) if primary_sid is not None else None

    def _sync_policy(direction_val: str) -> None:
        role_in_cat = cat_meta["role_in_5_session_system"] if cat_meta else "context_only"
        pol_role, elig_imp = _make_policy_meta(role_in_cat, direction_val, det.pattern_family)
        det.policy_role = pol_role
        det.trade_eligibility_impact = elig_imp

    # 1. Candlestick patterns are single/multi-bar context observations (CONTEXT_ONLY)
    if det.pattern_family == "candlestick":
        vol_c = _rel_vol(bars, det_idx)
        history: list[dict[str, Any]] = list(initial_history) if initial_history else [
            {"status": "CONFIRMED", "bar_time": bars[det_idx].time, "reason": "Candlestick bar completed (CONTEXT_ONLY)"}
        ]
        det.state = "CONFIRMED"
        det.confirmed_at = bars[det_idx].time
        det.confirmed_on_detection_bar = True
        det.volume_confirmed = vol_c
        det.failed_at = None
        det.expired_at = None
        det.target_hit_at = None

        total_age = (n - 1 - det_idx) + extra_bars
        if total_age >= limits.forming_max_age:
            exp_bar_idx = min(n - 1, det_idx + limits.forming_max_age)
            exp_time = bars[exp_bar_idx].time if (det_idx + limits.forming_max_age) < n else as_of_label
            det.state = "EXPIRED"
            det.expired_at = exp_time
            history.append({
                "status": "EXPIRED",
                "bar_time": exp_time,
                "reason": f"Context candlestick aged {total_age} {det.timeframe} bars (limit {limits.forming_max_age})",
            })
        det.status_history = history
        return det

    # 2. Structural & chart patterns: step bar-by-bar from detection bar forward
    history = list(initial_history) if initial_history else [
        {"status": "FORMING", "bar_time": bars[det_idx].time, "reason": "Formation detected on confirmed pivots/bars"}
    ]
    state = "FORMING"
    direction = det.direction
    trg = det.trigger_level
    inv = det.invalidation_level
    tgt = det.measured_target
    confirmed_at: str | None = None
    confirmed_on_det = False
    vol_confirmed: float | None = None
    failed_at: str | None = None
    expired_at: str | None = None
    target_hit_at: str | None = None

    def _inv_breached(close_px: float, dr: str, inv_lvl: float | None) -> bool:
        if inv_lvl is None:
            return False
        if dr == "BULLISH":
            return close_px < inv_lvl * (1.0 - INVALIDATION_CLOSE_EPS)
        if dr == "BEARISH":
            return close_px > inv_lvl * (1.0 + INVALIDATION_CLOSE_EPS)
        return False

    def _trg_crossed(close_px: float, dr: str, trg_lvl: float | None) -> bool:
        if trg_lvl is None:
            return False
        if dr == "BULLISH":
            return close_px > trg_lvl * (1.0 + CONFIRM_CLOSE_EPS)
        if dr == "BEARISH":
            return close_px < trg_lvl * (1.0 - CONFIRM_CLOSE_EPS)
        return False

    def _tgt_reached(bar_obj: Bar, dr: str, tgt_lvl: float | None) -> bool:
        if tgt_lvl is None:
            return False
        if dr == "BULLISH":
            return bar_obj.high >= tgt_lvl
        if dr == "BEARISH":
            return bar_obj.low <= tgt_lvl
        return False

    # Step A: Evaluate detection bar itself
    b0 = bars[det_idx]
    event_bar_confirmed = bool(det.tolerances.get("event_bar_confirmed"))
    if _inv_breached(b0.close, direction, inv):
        state = "FAILED"
        failed_at = b0.time
        history.append({"status": "FAILED", "bar_time": b0.time, "reason": f"Close ₹{b0.close:.2f} breached invalidation ₹{inv:.2f} on detection bar"})
    elif event_bar_confirmed:
        state = "CONFIRMED"
        confirmed_at = b0.time
        confirmed_on_det = True
        vol_confirmed = _rel_vol(bars, det_idx)
        history.append({"status": "CONFIRMED", "bar_time": b0.time, "reason": "Event/breakout bar confirmed on detection bar"})
    elif direction == "NEUTRAL":
        if trg is not None and b0.close > trg * (1.0 + CONFIRM_CLOSE_EPS):
            direction = "BULLISH"
            state = "CONFIRMED"
            confirmed_at = b0.time
            confirmed_on_det = True
            vol_confirmed = _rel_vol(bars, det_idx)
            _sync_policy(direction)
            history.append({"status": "CONFIRMED", "bar_time": b0.time, "reason": f"Neutral structure broke upside above ₹{trg:.2f} on detection bar"})
        elif inv is not None and b0.close < inv * (1.0 - CONFIRM_CLOSE_EPS):
            direction = "BEARISH"
            trg, inv = inv, trg
            state = "CONFIRMED"
            confirmed_at = b0.time
            confirmed_on_det = True
            vol_confirmed = _rel_vol(bars, det_idx)
            _sync_policy(direction)
            history.append({"status": "CONFIRMED", "bar_time": b0.time, "reason": f"Neutral structure broke downside below ₹{trg:.2f} on detection bar (bearish risk warning)"})
    elif _trg_crossed(b0.close, direction, trg):
        state = "CONFIRMED"
        confirmed_at = b0.time
        confirmed_on_det = True
        vol_confirmed = _rel_vol(bars, det_idx)
        history.append({"status": "CONFIRMED", "bar_time": b0.time, "reason": f"Close ₹{b0.close:.2f} already beyond trigger ₹{trg:.2f} on detection bar"})

    # Step B: Bar-by-bar walk through every subsequent bar up to latest available bar
    for i in range(det_idx + 1, n):
        if state in TERMINAL_PATTERN_STATES:
            break
        b = bars[i]
        age = i - det_idx
        if state == "FORMING":
            if _inv_breached(b.close, direction, inv):
                state = "FAILED"
                failed_at = b.time
                history.append({"status": "FAILED", "bar_time": b.time, "reason": f"Close ₹{b.close:.2f} breached invalidation ₹{inv:.2f} before confirmation"})
                break
            if direction == "NEUTRAL":
                if trg is not None and b.close > trg * (1.0 + CONFIRM_CLOSE_EPS):
                    direction = "BULLISH"
                    state = "CONFIRMED"
                    confirmed_at = b.time
                    confirmed_on_det = False
                    vol_confirmed = _rel_vol(bars, i)
                    _sync_policy(direction)
                    history.append({"status": "CONFIRMED", "bar_time": b.time, "reason": f"Close ₹{b.close:.2f} confirmed upside above ₹{trg:.2f}"})
                elif inv is not None and b.close < inv * (1.0 - CONFIRM_CLOSE_EPS):
                    direction = "BEARISH"
                    trg, inv = inv, trg
                    state = "CONFIRMED"
                    confirmed_at = b.time
                    confirmed_on_det = False
                    vol_confirmed = _rel_vol(bars, i)
                    _sync_policy(direction)
                    history.append({"status": "CONFIRMED", "bar_time": b.time, "reason": f"Close ₹{b.close:.2f} confirmed downside below ₹{trg:.2f} (bearish risk warning)"})
            elif _trg_crossed(b.close, direction, trg):
                state = "CONFIRMED"
                confirmed_at = b.time
                confirmed_on_det = False
                vol_confirmed = _rel_vol(bars, i)
                history.append({"status": "CONFIRMED", "bar_time": b.time, "reason": f"Close ₹{b.close:.2f} confirmed beyond trigger ₹{trg:.2f}"})
            if state == "FORMING" and age >= limits.forming_max_age:
                state = "EXPIRED"
                expired_at = b.time
                history.append({"status": "EXPIRED", "bar_time": b.time, "reason": f"Forming age reached {age} {det.timeframe} bars (max {limits.forming_max_age})"})
                break
        elif state == "CONFIRMED":
            # Conservative order on same-bar ambiguity: invalidation checked before target
            if _inv_breached(b.close, direction, inv):
                state = "FAILED"
                failed_at = b.time
                history.append({"status": "FAILED", "bar_time": b.time, "reason": f"Close ₹{b.close:.2f} crossed back through invalidation ₹{inv:.2f} after confirmation"})
                break
            if _tgt_reached(b, direction, tgt):
                state = "TARGET_HIT"
                target_hit_at = b.time
                history.append({"status": "TARGET_HIT", "bar_time": b.time, "reason": f"Reference target ₹{tgt:.2f} reached after confirmation"})
                break
            if age >= limits.confirmed_max_age:
                state = "EXPIRED"
                expired_at = b.time
                history.append({"status": "EXPIRED", "bar_time": b.time, "reason": f"Confirmed window reached {age} {det.timeframe} bars (max {limits.confirmed_max_age})"})
                break

    # Step C: Calendar staleness & latest daily close check when timeframe bars lag as_of_date
    if state in ACTIVE_PATTERN_STATES and extra_bars > 0:
        total_age = (n - 1 - det_idx) + extra_bars
        max_lim = limits.forming_max_age if state == "FORMING" else limits.confirmed_max_age
        if total_age >= max_lim:
            state = "EXPIRED"
            expired_at = as_of_label
            history.append({
                "status": "EXPIRED",
                "bar_time": as_of_label,
                "reason": (
                    f"{det.timeframe} data lags scan {as_of_label} by {trading_sessions_after_last_bar} NSE session(s) "
                    f"(effective age {total_age} bars >= max {max_lim})"
                ),
            })
        elif latest_daily_close is not None and _inv_breached(latest_daily_close, direction, inv):
            state = "FAILED"
            failed_at = as_of_label
            history.append({
                "status": "FAILED",
                "bar_time": as_of_label,
                "reason": f"Latest daily close ₹{latest_daily_close:.2f} breached invalidation ₹{inv:.2f}",
            })

    det.state = state
    det.direction = direction
    det.trigger_level = _round_tick(trg)
    det.invalidation_level = _round_tick(inv)
    det.measured_target = _round_tick(tgt)
    det.confirmed_at = confirmed_at
    det.confirmed_on_detection_bar = confirmed_on_det
    det.volume_confirmed = vol_confirmed
    det.failed_at = failed_at
    det.expired_at = expired_at
    det.target_hit_at = target_hit_at
    det.status_history = history
    if vol_confirmed is not None:
        det.volume_ratio = vol_confirmed
    # Never award Grade A purely on unconfirmed forming geometry
    if det.state == "FORMING" and det.evidence_grade == "A":
        det.evidence_grade = "B"
    return det


def reevaluate_persisted_detection(
    *,
    prior_row: Any,
    bars: list[Bar],
    as_of_date: date | None = None,
    latest_daily_close: float | None = None,
    trading_sessions_after_last_bar: int = 0,
) -> PatternDetectionResult | None:
    """Re-evaluate an open (FORMING/CONFIRMED) detection carried from an earlier scan against latest bars."""
    if not bars:
        return None
    det_time = str(prior_row.detected_at or "")
    det_idx: int | None = None
    for i, b in enumerate(bars):
        if b.time == det_time or b.time[:10] == det_time[:10]:
            det_idx = i
            break
    if det_idx is None:
        # Detection precedes available bar window — treat as index 0 so max-age expiry resolves it honestly
        det_idx = 0

    try:
        sids = json.loads(prior_row.source_pattern_ids_json or "[]")
    except Exception:
        sids = []
    try:
        pivs = json.loads(prior_row.pivots_json or "[]")
    except Exception:
        pivs = []
    try:
        ovl = json.loads(prior_row.overlay_json or "{}")
    except Exception:
        ovl = {}
    try:
        tols = json.loads(prior_row.tolerances_json or "{}")
    except Exception:
        tols = {}
    try:
        hist = json.loads(getattr(prior_row, "status_history_json", None) or "[]")
    except Exception:
        hist = []
    try:
        aliases = json.loads(prior_row.aliases_json or "[]")
    except Exception:
        aliases = []

    det = PatternDetectionResult(
        pattern_id=prior_row.pattern_id,
        source_pattern_ids=[int(x) for x in sids] if sids else [],
        pattern_name=prior_row.pattern_name,
        pattern_family=prior_row.pattern_family,
        timeframe=prior_row.timeframe,
        state=prior_row.state,
        direction=prior_row.direction,
        policy_role=prior_row.policy_role,
        trade_eligibility_impact=prior_row.trade_eligibility_impact,
        evidence_grade=prior_row.evidence_grade,
        quality_score=float(prior_row.quality_score or 0.0),
        formation_started_at=prior_row.formation_started_at or det_time,
        formation_ended_at=prior_row.formation_ended_at or det_time,
        detected_at=det_time,
        confirmed_at=prior_row.confirmed_at,
        trigger_level=prior_row.trigger_level,
        invalidation_level=prior_row.invalidation_level,
        measured_target=prior_row.measured_target,
        volume_ratio=prior_row.volume_ratio,
        pivots=pivs,
        overlay=ovl,
        tolerances=tols,
        explanation=prior_row.explanation or "",
        detected_idx=det_idx,
        overlap_cluster_id=prior_row.overlap_cluster_id,
        is_primary_in_cluster=bool(prior_row.is_primary_in_cluster),
        aliases=aliases,
    )
    return evaluate_detection_lifecycle(
        det,
        bars,
        as_of_date=as_of_date,
        latest_daily_close=latest_daily_close,
        trading_sessions_after_last_bar=trading_sessions_after_last_bar,
        initial_history=hist if isinstance(hist, list) and hist else None,
    )


def _has_prior_opposite_trend(
    bars: list[Bar],
    start_idx: int,
    duration: int,
    pattern_height: float,
    expect_prior_dir: str,
) -> tuple[bool, float]:
    """Verify a reversal formation was preceded by an opposite trend >= 1.0x pattern height within 2x duration."""
    if pattern_height <= TICK_SIZE_INR or start_idx < 3:
        return False, 0.0
    lb = max(0, start_idx - max(int(round(duration * PRIOR_TREND_LOOKBACK_MULT)), 10))
    prior_seg = bars[lb : start_idx + 1]
    if len(prior_seg) < 4:
        return False, 0.0
    if expect_prior_dir == "DOWN":
        # Bullish reversal needs prior downtrend into start_idx
        max_rel_i = max(range(len(prior_seg) - 1), key=lambda i: prior_seg[i].high)
        prior_hi = prior_seg[max_rel_i].high
        start_lo = bars[start_idx].low
        move = prior_hi - start_lo
        ratio = move / pattern_height
        fell_into_start = max_rel_i <= len(prior_seg) - 3 and bars[start_idx].close <= prior_hi - 0.65 * pattern_height
        return (ratio >= PRIOR_TREND_MIN_HEIGHT_MULT and fell_into_start), round(ratio, 2)
    # Bearish reversal needs prior uptrend into start_idx
    min_rel_i = min(range(len(prior_seg) - 1), key=lambda i: prior_seg[i].low)
    prior_lo = prior_seg[min_rel_i].low
    start_hi = bars[start_idx].high
    move = start_hi - prior_lo
    ratio = move / pattern_height
    rose_into_start = min_rel_i <= len(prior_seg) - 3 and bars[start_idx].close >= prior_lo + 0.65 * pattern_height
    return (ratio >= PRIOR_TREND_MIN_HEIGHT_MULT and rose_into_start), round(ratio, 2)


def _count_boundary_touches(pivs: list[Pivot], slope: float, intercept: float, height: float) -> tuple[int, float]:
    """Count how many pivots sit within 18% of pattern height from the fitted boundary line & return max residual ratio."""
    if not pivs or height <= TICK_SIZE_INR:
        return 0, 1.0
    tol = 0.18 * height
    touches = 0
    max_res = 0.0
    for p in pivs:
        line_px = slope * p.idx + intercept
        res = abs(p.price - line_px)
        max_res = max(max_res, res / height)
        if res <= tol:
            touches += 1
    return touches, round(max_res, 3)


def _detect_reversals_and_continuations(
    bars: list[Bar],
    pivots: list[Pivot],
    timeframe: str,
    cat_by_id: dict[int, dict[str, Any]],
) -> list[PatternDetectionResult]:
    """Deterministic geometric detectors covering Reversal (1..16) & Continuation (17..32) families (P3 ATR-free)."""
    out: list[PatternDetectionResult] = []
    n = len(bars)
    last_bar = bars[-1]
    last_idx = n - 1
    recent_floor = max(0, n - 75)
    rec_pivs = [p for p in pivots if p.idx >= recent_floor]
    min_h_pct = MIN_PATTERN_HEIGHT_PCT.get(timeframe, 0.04)
    min_dur = MIN_DURATION_BARS.get(timeframe, 15)
    min_dur_3piv = max(8, int(round(min_dur * 0.55)))

    # --- 1. Double Bottom (W) [ID 1] & 9. Double Top (M) [ID 9] ---
    if len(rec_pivs) >= 3:
        found_db = False
        found_dt = False
        for k in range(len(rec_pivs) - 3, max(-1, len(rec_pivs) - 6), -1):
            p1, p2, p3 = rec_pivs[k], rec_pivs[k + 1], rec_pivs[k + 2]
            span = p3.idx - p1.idx
            if span < min_dur or (p2.idx - p1.idx) < 3 or (p3.idx - p2.idx) < 3:
                continue
            if not found_db and p1.kind == "LOW" and p2.kind == "HIGH" and p3.kind == "LOW":
                lo_base = min(p1.price, p3.price)
                height = p2.price - lo_base
                h_pct = height / max(lo_base, TICK_SIZE_INR)
                sym_ok = _pct_diff(p1.price, p3.price) <= 0.03 and abs(p1.price - p3.price) <= SYMMETRY_MAX_TO_HEIGHT * height
                mid_contained = min(b.close for b in bars[p1.idx : p3.idx + 1]) >= lo_base * 0.99
                if sym_ok and h_pct >= min_h_pct and mid_contained:
                    ok_pt, pt_ratio = _has_prior_opposite_trend(bars, p1.idx, span, height, "DOWN")
                    if ok_pt:
                        neck = p2.price
                        inv = lo_base * 0.995
                        target = neck + height
                        q = 0.80 - _pct_diff(p1.price, p3.price) * 4.0
                        out.append(_mk_det(
                            sid=1, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                            quality_score=q, start_idx=p1.idx, end_idx=p3.idx, detected_idx=p3.confirmed_idx,
                            confirmed_idx=None, trigger=neck, invalidation=inv, target=target, pivots=[p1, p2, p3],
                            overlay={"type": "double_bottom", "neckline": round(neck, 2), "points": [{"time": p.time, "price": round(p.price, 2)} for p in (p1, p2, p3)]},
                            tolerances={"bottom_symmetry_pct": round(_pct_diff(p1.price, p3.price) * 100, 2), "height_pct": round(h_pct * 100, 2), "prior_trend_mult": pt_ratio},
                            explanation=f"Double Bottom (W) across {p1.time}..{p3.time} with lows ₹{p1.price:.1f}/₹{p3.price:.1f}, neckline ₹{neck:.1f}, prior downtrend {pt_ratio:.1f}x height.",
                        ))
                        found_db = True
            elif not found_dt and p1.kind == "HIGH" and p2.kind == "LOW" and p3.kind == "HIGH":
                hi_top = max(p1.price, p3.price)
                height = hi_top - p2.price
                h_pct = height / max(p2.price, TICK_SIZE_INR)
                sym_ok = _pct_diff(p1.price, p3.price) <= 0.03 and abs(p1.price - p3.price) <= SYMMETRY_MAX_TO_HEIGHT * height
                mid_contained = max(b.close for b in bars[p1.idx : p3.idx + 1]) <= hi_top * 1.01
                if sym_ok and h_pct >= min_h_pct and mid_contained:
                    ok_pt, pt_ratio = _has_prior_opposite_trend(bars, p1.idx, span, height, "UP")
                    if ok_pt:
                        neck = p2.price
                        inv = hi_top * 1.005
                        target = max(TICK_SIZE_INR, neck - height)
                        q = 0.78 - _pct_diff(p1.price, p3.price) * 4.0
                        out.append(_mk_det(
                            sid=9, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                            quality_score=q, start_idx=p1.idx, end_idx=p3.idx, detected_idx=p3.confirmed_idx,
                            confirmed_idx=None, trigger=neck, invalidation=inv, target=target, pivots=[p1, p2, p3],
                            overlay={"type": "double_top", "neckline": round(neck, 2), "points": [{"time": p.time, "price": round(p.price, 2)} for p in (p1, p2, p3)]},
                            tolerances={"top_symmetry_pct": round(_pct_diff(p1.price, p3.price) * 100, 2), "height_pct": round(h_pct * 100, 2), "prior_trend_mult": pt_ratio},
                            explanation=f"Bearish Double Top (M) risk warning across {p1.time}..{p3.time} with peaks ₹{p1.price:.1f}/₹{p3.price:.1f}, neckline ₹{neck:.1f}, prior uptrend {pt_ratio:.1f}x height.",
                        ))
                        found_dt = True
            if found_db and found_dt:
                break

    # --- 2. Inverse H&S [ID 2], 10. H&S [ID 10], 3. Triple Bottom [ID 3], 11. Triple Top [ID 11] ---
    if len(rec_pivs) >= 5:
        p1, p2, p3, p4, p5 = rec_pivs[-5:]
        span5 = p5.idx - p1.idx
        if span5 >= min_dur:
            if p1.kind == "LOW" and p3.kind == "LOW" and p5.kind == "LOW":
                neck = (p2.price + p4.price) / 2.0
                lo_all = min(p1.price, p3.price, p5.price)
                height = neck - lo_all
                h_pct = height / max(lo_all, TICK_SIZE_INR)
                if h_pct >= min_h_pct and abs(p2.price - p4.price) <= 0.35 * height:
                    ok_pt, pt_ratio = _has_prior_opposite_trend(bars, p1.idx, span5, height, "DOWN")
                    sh_diff = abs(p1.price - p5.price)
                    head_depth = min(p1.price, p5.price) - p3.price
                    trough_spread = max(p1.price, p3.price, p5.price) - lo_all
                    if (
                        ok_pt
                        and head_depth >= HS_HEAD_MIN_TO_HEIGHT * height
                        and sh_diff <= min(0.045 * lo_all, HS_SHOULDER_MAX_TO_HEIGHT * height)
                    ):
                        out.append(_mk_det(
                            sid=2, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                            quality_score=0.78, start_idx=p1.idx, end_idx=p5.idx,
                            detected_idx=p5.confirmed_idx, confirmed_idx=None,
                            trigger=neck, invalidation=p5.price * 0.995, target=neck + height,
                            pivots=[p1, p2, p3, p4, p5],
                            overlay={"type": "inverse_hs", "neckline_points": [{"time": p2.time, "price": round(p2.price, 2)}, {"time": p4.time, "price": round(p4.price, 2)}]},
                            tolerances={"shoulder_diff_pct": round(_pct_diff(p1.price, p5.price) * 100, 2), "height_pct": round(h_pct * 100, 2), "prior_trend_mult": pt_ratio},
                            explanation=f"Inverse Head & Shoulders (head ₹{p3.price:.1f}, shoulders ₹{p1.price:.1f}/₹{p5.price:.1f}, neckline ₹{neck:.1f}, prior downtrend {pt_ratio:.1f}x).",
                        ))
                    elif (
                        ok_pt
                        and max(_pct_diff(p1.price, p3.price), _pct_diff(p3.price, p5.price), _pct_diff(p1.price, p5.price)) <= 0.03
                        and trough_spread <= SYMMETRY_MAX_TO_HEIGHT * height
                    ):
                        out.append(_mk_det(
                            sid=3, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                            quality_score=0.76, start_idx=p1.idx, end_idx=p5.idx,
                            detected_idx=p5.confirmed_idx, confirmed_idx=None,
                            trigger=neck, invalidation=lo_all * 0.995, target=neck + height,
                            pivots=[p1, p2, p3, p4, p5],
                            overlay={"type": "triple_bottom", "support": round(lo_all, 2), "resistance": round(neck, 2)},
                            tolerances={"max_trough_spread_pct": round(trough_spread / max(lo_all, TICK_SIZE_INR) * 100, 2), "height_pct": round(h_pct * 100, 2), "prior_trend_mult": pt_ratio},
                            explanation=f"Triple Bottom support zone near ₹{p3.price:.1f} with neckline ₹{neck:.1f} (prior downtrend {pt_ratio:.1f}x).",
                        ))
            elif p1.kind == "HIGH" and p3.kind == "HIGH" and p5.kind == "HIGH":
                neck = (p2.price + p4.price) / 2.0
                hi_all = max(p1.price, p3.price, p5.price)
                height = hi_all - neck
                h_pct = height / max(neck, TICK_SIZE_INR)
                if h_pct >= min_h_pct and abs(p2.price - p4.price) <= 0.35 * height:
                    ok_pt, pt_ratio = _has_prior_opposite_trend(bars, p1.idx, span5, height, "UP")
                    sh_diff = abs(p1.price - p5.price)
                    head_prom = p3.price - max(p1.price, p5.price)
                    peak_spread = hi_all - min(p1.price, p3.price, p5.price)
                    if (
                        ok_pt
                        and head_prom >= HS_HEAD_MIN_TO_HEIGHT * height
                        and sh_diff <= min(0.045 * neck, HS_SHOULDER_MAX_TO_HEIGHT * height)
                    ):
                        out.append(_mk_det(
                            sid=10, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                            quality_score=0.78, start_idx=p1.idx, end_idx=p5.idx,
                            detected_idx=p5.confirmed_idx, confirmed_idx=None,
                            trigger=neck, invalidation=p5.price * 1.005, target=max(TICK_SIZE_INR, neck - height),
                            pivots=[p1, p2, p3, p4, p5],
                            overlay={"type": "head_and_shoulders", "neckline_points": [{"time": p2.time, "price": round(p2.price, 2)}, {"time": p4.time, "price": round(p4.price, 2)}]},
                            tolerances={"shoulder_diff_pct": round(_pct_diff(p1.price, p5.price) * 100, 2), "height_pct": round(h_pct * 100, 2), "prior_trend_mult": pt_ratio},
                            explanation=f"Bearish Head & Shoulders risk warning (head ₹{p3.price:.1f}, neckline ₹{neck:.1f}, prior uptrend {pt_ratio:.1f}x; never short).",
                        ))
                    elif (
                        ok_pt
                        and max(_pct_diff(p1.price, p3.price), _pct_diff(p3.price, p5.price), _pct_diff(p1.price, p5.price)) <= 0.03
                        and peak_spread <= SYMMETRY_MAX_TO_HEIGHT * height
                    ):
                        out.append(_mk_det(
                            sid=11, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                            quality_score=0.74, start_idx=p1.idx, end_idx=p5.idx,
                            detected_idx=p5.confirmed_idx, confirmed_idx=None,
                            trigger=neck, invalidation=hi_all * 1.005, target=max(TICK_SIZE_INR, neck - height),
                            pivots=[p1, p2, p3, p4, p5],
                            overlay={"type": "triple_top", "resistance": round(hi_all, 2), "support": round(neck, 2)},
                            tolerances={"max_peak_spread_pct": round(peak_spread / max(neck, TICK_SIZE_INR) * 100, 2), "height_pct": round(h_pct * 100, 2), "prior_trend_mult": pt_ratio},
                            explanation=f"Bearish Triple Top risk warning near ₹{p3.price:.1f} with neckline ₹{neck:.1f} (prior uptrend {pt_ratio:.1f}x).",
                        ))

    # --- 4. Rounding Bottom [ID 4], 12. Rounding Top [ID 12], 26/27 Cup & Handle [ID 26, 27] ---
    min_cup_bars = 14 if timeframe == "1M" else 35
    if n >= min_cup_bars and timeframe in {"1M", "1W", "1D", "1H"}:
        win_sz = min(n, 45 if timeframe != "1M" else 36)
        win = bars[-win_sz:]
        w_start = n - len(win)
        w_len = len(win)
        q1 = win[: w_len // 3]
        q2 = win[w_len // 3 : (2 * w_len) // 3]
        q3 = win[(2 * w_len) // 3 :]
        left_hi = max(b.high for b in q1)
        mid_lo = min(b.low for b in q2)
        right_hi = max(b.high for b in q3)
        cup_h = left_hi - mid_lo
        cup_depth = cup_h / max(left_hi, TICK_SIZE_INR)
        min_cup_depth = max(0.08, min_h_pct)
        if min_cup_depth <= cup_depth <= 0.40 and _pct_diff(left_hi, right_hi) <= 0.045 and mid_lo < min(b.low for b in q1[: max(2, len(q1) // 3)]) and mid_lo < min(b.low for b in q3[-max(2, len(q3) // 3) :]):
            # Check for handle in last ~15% of window
            h_len = max(3, min(7, w_len // 5))
            handle = win[-h_len:]
            h_low = min(b.low for b in handle)
            h_ret = (right_hi - h_low) / max(cup_h, TICK_SIZE_INR)
            rim = max(left_hi, right_hi)
            # Construct explicit defining rim/trough pivots
            q1_hi_i = w_start + max(range(len(q1)), key=lambda i: q1[i].high)
            q2_lo_i = w_start + len(q1) + min(range(len(q2)), key=lambda i: q2[i].low)
            q3_hi_i = w_start + len(q1) + len(q2) + max(range(len(q3)), key=lambda i: q3[i].high)
            cup_pivs = [
                Pivot(q1_hi_i, bars[q1_hi_i].time, bars[q1_hi_i].high, "HIGH", min(last_idx, q1_hi_i + 2), bars[min(last_idx, q1_hi_i + 2)].time),
                Pivot(q2_lo_i, bars[q2_lo_i].time, bars[q2_lo_i].low, "LOW", min(last_idx, q2_lo_i + 2), bars[min(last_idx, q2_lo_i + 2)].time),
                Pivot(q3_hi_i, bars[q3_hi_i].time, bars[q3_hi_i].high, "HIGH", min(last_idx, q3_hi_i + 2), bars[min(last_idx, q3_hi_i + 2)].time),
            ]
            if 0.05 <= h_ret <= 0.38:
                # Cup & Handle is a bullish continuation — check prior uptrend or consolidation
                det_i = max(w_start + 10, last_idx - 1) if last_bar.close > rim * 1.001 else last_idx
                out.append(_mk_det(
                    sid=26, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                    quality_score=0.74, start_idx=w_start, end_idx=last_idx,
                    detected_idx=det_i, confirmed_idx=None,
                    trigger=rim, invalidation=h_low * 0.995, target=rim + cup_h,
                    pivots=cup_pivs,
                    overlay={"type": "cup_and_handle", "rim": round(rim, 2), "cup_low": round(mid_lo, 2), "handle_low": round(h_low, 2)},
                    tolerances={"cup_depth_pct": round(cup_depth * 100, 1), "handle_retrace_pct": round(h_ret * 100, 1)},
                    explanation=f"Cup & Handle structure (depth {cup_depth*100:.1f}%, handle retrace {h_ret*100:.1f}%, rim ₹{rim:.1f}; no pullback entry during handle).",
                ))
            else:
                # Rounding Bottom is a reversal — require prior downtrend >= 1.0x height
                ok_pt, pt_ratio = _has_prior_opposite_trend(bars, w_start, w_len, cup_h, "DOWN")
                if ok_pt:
                    det_i = max(w_start + 10, last_idx - 1) if last_bar.close > rim * 1.001 else last_idx
                    out.append(_mk_det(
                        sid=4, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                        quality_score=0.66, start_idx=w_start, end_idx=last_idx, detected_idx=det_i,
                        confirmed_idx=None,
                        trigger=rim, invalidation=mid_lo, target=rim + cup_h, pivots=cup_pivs,
                        overlay={"type": "rounding_bottom", "rim": round(rim, 2), "trough": round(mid_lo, 2)},
                        tolerances={"cup_depth_pct": round(cup_depth * 100, 1), "prior_trend_mult": pt_ratio},
                        explanation=f"Rounding Bottom accumulation curvature (depth {cup_depth*100:.1f}%, rim ₹{rim:.1f}, prior downtrend {pt_ratio:.1f}x).",
                    ))
        else:
            left_lo = min(b.low for b in q1)
            mid_hi = max(b.high for b in q2)
            right_lo = min(b.low for b in q3)
            dom_h_px = mid_hi - left_lo
            dom_h = dom_h_px / max(left_lo, TICK_SIZE_INR)
            if min_cup_depth <= dom_h <= 0.40 and _pct_diff(left_lo, right_lo) <= 0.045 and mid_hi > max(b.high for b in q1[: max(2, len(q1) // 3)]) and mid_hi > max(b.high for b in q3[-max(2, len(q3) // 3) :]):
                rim = min(left_lo, right_lo)
                h_len = max(3, min(7, w_len // 5))
                h_high = max(b.high for b in win[-h_len:])
                h_ret = (h_high - right_lo) / max(dom_h_px, TICK_SIZE_INR)
                sid_top = 27 if 0.05 <= h_ret <= 0.38 else 12
                ok_pt, pt_ratio = _has_prior_opposite_trend(bars, w_start, w_len, dom_h_px, "UP")
                if sid_top == 27 or ok_pt:
                    q1_lo_i = w_start + min(range(len(q1)), key=lambda i: q1[i].low)
                    q2_hi_i = w_start + len(q1) + max(range(len(q2)), key=lambda i: q2[i].high)
                    q3_lo_i = w_start + len(q1) + len(q2) + min(range(len(q3)), key=lambda i: q3[i].low)
                    top_pivs = [
                        Pivot(q1_lo_i, bars[q1_lo_i].time, bars[q1_lo_i].low, "LOW", min(last_idx, q1_lo_i + 2), bars[min(last_idx, q1_lo_i + 2)].time),
                        Pivot(q2_hi_i, bars[q2_hi_i].time, bars[q2_hi_i].high, "HIGH", min(last_idx, q2_hi_i + 2), bars[min(last_idx, q2_hi_i + 2)].time),
                        Pivot(q3_lo_i, bars[q3_lo_i].time, bars[q3_lo_i].low, "LOW", min(last_idx, q3_lo_i + 2), bars[min(last_idx, q3_lo_i + 2)].time),
                    ]
                    det_i = max(w_start + 10, last_idx - 1) if last_bar.close < rim * 0.999 else last_idx
                    out.append(_mk_det(
                        sid=sid_top, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                        quality_score=0.66, start_idx=w_start, end_idx=last_idx, detected_idx=det_i,
                        confirmed_idx=None,
                        trigger=rim, invalidation=mid_hi, target=max(TICK_SIZE_INR, rim - dom_h_px), pivots=top_pivs,
                        overlay={"type": "rounding_top", "rim": round(rim, 2), "crown": round(mid_hi, 2)},
                        tolerances={"crown_height_pct": round(dom_h * 100, 1), "prior_trend_mult": pt_ratio},
                        explanation=f"Bearish {cat_by_id[sid_top]['pattern_name']} risk warning (crown ₹{mid_hi:.1f}, support rim ₹{rim:.1f}).",
                    ))

    # --- 5/13/37 Wedges, 21/22/23 Triangles, 24/25/28/29/30 Channels & Rectangles, 33/34/35/36 Broadening, 6/14 Diamonds ---
    hi_pivs = [p for p in rec_pivs if p.kind == "HIGH"][-4:]
    lo_pivs = [p for p in rec_pivs if p.kind == "LOW"][-4:]
    if len(hi_pivs) >= MIN_BOUNDARY_TOUCHES and len(lo_pivs) >= MIN_BOUNDARY_TOUCHES:
        u_slope, u_int = _linreg_slope([(p.idx, p.price) for p in hi_pivs])
        l_slope, l_int = _linreg_slope([(p.idx, p.price) for p in lo_pivs])
        s_idx = min(hi_pivs[0].idx, lo_pivs[0].idx)
        e_idx = max(hi_pivs[-1].idx, lo_pivs[-1].idx)
        span_bars = max(1, e_idx - s_idx)

        actual_hi = max(p.price for p in hi_pivs)
        actual_lo = min(p.price for p in lo_pivs)
        height = actual_hi - actual_lo
        height_pct = height / max(actual_lo, TICK_SIZE_INR)

        u_s = u_slope * s_idx + u_int
        u_e = u_slope * e_idx + u_int
        l_s = l_slope * s_idx + l_int
        l_e = l_slope * e_idx + l_int
        lines_valid = (u_s > l_s) and (u_e > l_e)

        u_touches, u_res = _count_boundary_touches(hi_pivs, u_slope, u_int, height)
        l_touches, l_res = _count_boundary_touches(lo_pivs, l_slope, l_int, height)

        if span_bars >= min_dur and height_pct >= min_h_pct and lines_valid:
            # Boundary slope classified STRICTLY relative to pattern height (P3 rule!)
            u_drift = u_e - u_s
            l_drift = l_e - l_s
            flat_u = abs(u_drift) <= FLAT_DRIFT_TO_HEIGHT_MAX * height
            flat_l = abs(l_drift) <= FLAT_DRIFT_TO_HEIGHT_MAX * height
            up_u = u_drift >= SLOPED_DRIFT_TO_HEIGHT_MIN * height
            dn_u = u_drift <= -SLOPED_DRIFT_TO_HEIGHT_MIN * height
            up_l = l_drift >= SLOPED_DRIFT_TO_HEIGHT_MIN * height
            dn_l = l_drift <= -SLOPED_DRIFT_TO_HEIGHT_MIN * height

            w_s = max(TICK_SIZE_INR, u_s - l_s)
            w_e = max(TICK_SIZE_INR, u_e - l_e)
            converging = w_e <= 0.78 * w_s
            expanding = w_e >= 1.28 * w_s
            # Evaluate boundary projections at formation end (not far-extrapolated future that could cross!)
            upper_ref = u_e
            lower_ref = l_e
            boundary_overlay = {
                "upper_line": [
                    {"time": bars[s_idx].time, "price": round(u_s, 2)},
                    {"time": bars[e_idx].time, "price": round(u_e, 2)},
                ],
                "lower_line": [
                    {"time": bars[s_idx].time, "price": round(l_s, 2)},
                    {"time": bars[e_idx].time, "price": round(l_e, 2)},
                ],
            }
            det_piv_idx = max(hi_pivs[-1].confirmed_idx, lo_pivs[-1].confirmed_idx)
            touches_ok = u_touches >= MIN_BOUNDARY_TOUCHES and l_touches >= MIN_BOUNDARY_TOUCHES

            # Diamond Bottom (6) / Top (14): first half expanding, second half converging + prior trend
            if len(hi_pivs) >= 3 and len(lo_pivs) >= 3 and span_bars >= max(14, min_dur):
                mid_i = (s_idx + e_idx) // 2
                q_span = max(2, span_bars // 4)
                w_first = max(b.high for b in bars[s_idx : s_idx + q_span + 1]) - min(b.low for b in bars[s_idx : s_idx + q_span + 1])
                w_mid = max(b.high for b in bars[max(s_idx, mid_i - q_span // 2) : min(n, mid_i + q_span // 2 + 1)]) - min(
                    b.low for b in bars[max(s_idx, mid_i - q_span // 2) : min(n, mid_i + q_span // 2 + 1)]
                )
                w_last = max(b.high for b in bars[max(s_idx, e_idx - q_span) : e_idx + 1]) - min(b.low for b in bars[max(s_idx, e_idx - q_span) : e_idx + 1])
                if w_mid >= 1.35 * max(w_first, TICK_SIZE_INR) and w_mid >= 1.35 * max(w_last, TICK_SIZE_INR):
                    ok_up, pt_up = _has_prior_opposite_trend(bars, s_idx, span_bars, height, "UP")
                    ok_dn, pt_dn = _has_prior_opposite_trend(bars, s_idx, span_bars, height, "DOWN")
                    if ok_up or ok_dn:
                        sid_d = 14 if (ok_up and pt_up >= pt_dn) else 6
                        dir_d = "BEARISH" if sid_d == 14 else "BULLISH"
                        pt_d = pt_up if sid_d == 14 else pt_dn
                        out.append(_mk_det(
                            sid=sid_d, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction=dir_d,
                            quality_score=0.62, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                            trigger=upper_ref if dir_d == "BULLISH" else lower_ref,
                            invalidation=lower_ref if dir_d == "BULLISH" else upper_ref,
                            target=(upper_ref + height) if dir_d == "BULLISH" else max(TICK_SIZE_INR, lower_ref - height),
                            pivots=hi_pivs + lo_pivs,
                            overlay={"type": "diamond", **boundary_overlay, "upper": round(upper_ref, 2), "lower": round(lower_ref, 2)},
                            tolerances={"mid_expansion_ratio": round(w_mid / max(w_last, TICK_SIZE_INR), 2), "prior_trend_mult": pt_d, "height_pct": round(height_pct * 100, 2)},
                            explanation=f"{cat_by_id[sid_d]['pattern_name']} geometry (mid expansion {w_mid/max(w_last, TICK_SIZE_INR):.2f}x, prior trend {pt_d:.1f}x).",
                        ))

            if touches_ok and converging:
                if dn_u and dn_l and abs(u_drift) > abs(l_drift):
                    # Falling Wedge [ID 5] (bullish reversal — requires prior downtrend!)
                    ok_pt, pt_ratio = _has_prior_opposite_trend(bars, s_idx, span_bars, height, "DOWN")
                    if ok_pt:
                        out.append(_mk_det(
                            sid=5, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                            quality_score=0.74, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                            trigger=upper_ref, invalidation=lower_ref, target=upper_ref + height,
                            pivots=hi_pivs + lo_pivs,
                            overlay={"type": "falling_wedge", **boundary_overlay},
                            tolerances={"width_ratio": round(w_e / w_s, 2), "upper_touches": u_touches, "lower_touches": l_touches, "prior_trend_mult": pt_ratio},
                            explanation=f"Falling Wedge converging descending boundaries (upper trigger ₹{upper_ref:.1f}, prior downtrend {pt_ratio:.1f}x).",
                        ))
                        if last_bar.close > upper_ref * (1.0 + CONFIRM_CLOSE_EPS):
                            out.append(_mk_det(
                                sid=37, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
                                quality_score=0.78, start_idx=s_idx, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                                trigger=upper_ref, invalidation=lower_ref, target=upper_ref + height, pivots=hi_pivs + lo_pivs,
                                overlay={"type": "wedge_breakout", "parent": "falling_wedge", **boundary_overlay, "trigger": round(upper_ref, 2)},
                                tolerances={"width_ratio": round(w_e / w_s, 2), "event_bar_confirmed": True},
                                explanation=f"Confirmed upside Wedge Breakout above Falling Wedge boundary ₹{upper_ref:.1f}.",
                            ))
                elif up_u and up_l and l_drift > u_drift:
                    # Rising Wedge [ID 13] (bearish reversal — requires prior uptrend!)
                    ok_pt, pt_ratio = _has_prior_opposite_trend(bars, s_idx, span_bars, height, "UP")
                    if ok_pt:
                        out.append(_mk_det(
                            sid=13, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                            quality_score=0.72, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                            trigger=lower_ref, invalidation=upper_ref, target=max(TICK_SIZE_INR, lower_ref - height),
                            pivots=hi_pivs + lo_pivs,
                            overlay={"type": "rising_wedge", **boundary_overlay},
                            tolerances={"width_ratio": round(w_e / w_s, 2), "upper_touches": u_touches, "lower_touches": l_touches, "prior_trend_mult": pt_ratio},
                            explanation=f"Bearish Rising Wedge warning (lower boundary ₹{lower_ref:.1f}, prior uptrend {pt_ratio:.1f}x; risk warning only).",
                        ))
                elif flat_u and up_l:
                    # Ascending Triangle [ID 21]: flat resistance + rising support
                    res = sum(p.price for p in hi_pivs) / len(hi_pivs)
                    out.append(_mk_det(
                        sid=21, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                        quality_score=0.76, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                        trigger=res, invalidation=lower_ref, target=res + height, pivots=hi_pivs + lo_pivs,
                        overlay={"type": "ascending_triangle", "resistance": round(res, 2), "upper_line": [{"time": bars[s_idx].time, "price": round(res, 2)}, {"time": bars[e_idx].time, "price": round(res, 2)}], "lower_line": boundary_overlay["lower_line"]},
                        tolerances={"u_drift_to_h": round(u_drift / height, 2), "l_drift_to_h": round(l_drift / height, 2), "upper_touches": u_touches, "lower_touches": l_touches},
                        explanation=f"Ascending Triangle: horizontal resistance ₹{res:.1f} ({u_touches} touches) with rising support.",
                    ))
                elif flat_l and dn_u:
                    # Descending Triangle [ID 22]: STRICTLY flat support + falling resistance (NEVER flat highs + falling lows!)
                    sup = sum(p.price for p in lo_pivs) / len(lo_pivs)
                    out.append(_mk_det(
                        sid=22, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                        quality_score=0.74, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                        trigger=sup, invalidation=upper_ref, target=max(TICK_SIZE_INR, sup - height), pivots=hi_pivs + lo_pivs,
                        overlay={"type": "descending_triangle", "support": round(sup, 2), "upper_line": boundary_overlay["upper_line"], "lower_line": [{"time": bars[s_idx].time, "price": round(sup, 2)}, {"time": bars[e_idx].time, "price": round(sup, 2)}]},
                        tolerances={"u_drift_to_h": round(u_drift / height, 2), "l_drift_to_h": round(l_drift / height, 2), "upper_touches": u_touches, "lower_touches": l_touches, "measured_height": round(height, 2)},
                        explanation=f"Bearish Descending Triangle: horizontal support ₹{sup:.1f} ({l_touches} touches) with falling resistance (height ₹{height:.1f}; long risk only).",
                    ))
                elif (
                    u_drift < -FLAT_DRIFT_TO_HEIGHT_MAX * height
                    and l_drift > FLAT_DRIFT_TO_HEIGHT_MAX * height
                    and (abs(u_drift) + abs(l_drift)) >= SLOPED_DRIFT_TO_HEIGHT_MIN * height
                ):
                    # Symmetrical Triangle [ID 23]: both boundaries meaningfully sloped opposite ways & converging without crossing
                    out.append(_mk_det(
                        sid=23, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="NEUTRAL",
                        quality_score=0.72, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                        trigger=upper_ref, invalidation=lower_ref, target=upper_ref + height, pivots=hi_pivs + lo_pivs,
                        overlay={"type": "symmetrical_triangle", **boundary_overlay, "upper": round(upper_ref, 2), "lower": round(lower_ref, 2)},
                        tolerances={"width_ratio": round(w_e / w_s, 2), "u_drift_to_h": round(u_drift / height, 2), "l_drift_to_h": round(l_drift / height, 2)},
                        explanation=f"Symmetrical Triangle apex contraction (upper ₹{upper_ref:.1f}, lower ₹{lower_ref:.1f}).",
                    ))

            elif touches_ok and expanding and (
                (u_drift > FLAT_DRIFT_TO_HEIGHT_MAX * height and l_drift < -FLAT_DRIFT_TO_HEIGHT_MAX * height)
                or up_u
                or dn_l
            ):
                # Broadening Formation [33], Top [34], Bottom [35], Megaphone [36]
                ok_up, _ = _has_prior_opposite_trend(bars, s_idx, span_bars, height, "UP")
                ok_dn, _ = _has_prior_opposite_trend(bars, s_idx, span_bars, height, "DOWN")
                both_div = u_drift > FLAT_DRIFT_TO_HEIGHT_MAX * height and l_drift < -FLAT_DRIFT_TO_HEIGHT_MAX * height
                if w_e >= 1.55 * w_s and both_div:
                    sid_b, dir_b = 36, "NEUTRAL"
                elif ok_up and not ok_dn:
                    sid_b, dir_b = 34, "BEARISH"
                elif ok_dn and not ok_up:
                    sid_b, dir_b = 35, "BULLISH"
                else:
                    sid_b, dir_b = 33, "NEUTRAL"
                out.append(_mk_det(
                    sid=sid_b, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction=dir_b,
                    quality_score=0.60, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                    trigger=upper_ref if dir_b != "BEARISH" else lower_ref,
                    invalidation=lower_ref if dir_b != "BEARISH" else upper_ref,
                    target=None, pivots=hi_pivs + lo_pivs,
                    overlay={"type": "broadening", **boundary_overlay, "upper": round(upper_ref, 2), "lower": round(lower_ref, 2)},
                    tolerances={"expansion_ratio": round(w_e / w_s, 2), "upper_touches": u_touches, "lower_touches": l_touches},
                    explanation=f"{cat_by_id[sid_b]['pattern_name']} diverging boundaries (expansion {w_e/w_s:.2f}x; descriptive context only, no ATR).",
                ))

            elif touches_ok and not converging and not expanding:
                if flat_u and flat_l:
                    # Rectangle [24/25] or Horizontal Channel [30]
                    res = sum(p.price for p in hi_pivs) / len(hi_pivs)
                    sup = sum(p.price for p in lo_pivs) / len(lo_pivs)
                    box_h = res - sup
                    rng_pct = box_h / max(sup, TICK_SIZE_INR)
                    if min_h_pct <= rng_pct <= 0.28:
                        prior_up = bars[s_idx].close >= bars[max(0, s_idx - min_dur)].close
                        if last_bar.close > res * (1.0 + CONFIRM_CLOSE_EPS):
                            sid_r, dr_r = 24, "BULLISH"
                        elif last_bar.close < sup * (1.0 - CONFIRM_CLOSE_EPS):
                            sid_r, dr_r = 25, "BEARISH"
                        else:
                            sid_r = 24 if prior_up else 30
                            dr_r = "BULLISH" if prior_up else "NEUTRAL"
                        rect_trg = sup if dr_r == "BEARISH" else res
                        rect_inv = res if dr_r == "BEARISH" else sup
                        rect_tgt = max(TICK_SIZE_INR, sup - box_h) if dr_r == "BEARISH" else res + box_h
                        out.append(_mk_det(
                            sid=sid_r, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction=dr_r,
                            quality_score=0.72, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                            trigger=rect_trg, invalidation=rect_inv, target=rect_tgt, pivots=hi_pivs + lo_pivs,
                            overlay={
                                "type": "rectangle",
                                "resistance": round(res, 2),
                                "support": round(sup, 2),
                                "upper_line": [{"time": bars[s_idx].time, "price": round(res, 2)}, {"time": bars[e_idx].time, "price": round(res, 2)}],
                                "lower_line": [{"time": bars[s_idx].time, "price": round(sup, 2)}, {"time": bars[e_idx].time, "price": round(sup, 2)}],
                            },
                            tolerances={"range_width_pct": round(rng_pct * 100, 2), "upper_touches": u_touches, "lower_touches": l_touches},
                            explanation=f"{cat_by_id[sid_r]['pattern_name']} between ₹{sup:.1f} and ₹{res:.1f} ({u_touches}H/{l_touches}L touches).",
                        ))
                elif (
                    up_u
                    and up_l
                    and (u_touches + l_touches) >= CHANNEL_MIN_TOTAL_TOUCHES
                    and max(u_res, l_res) <= CHANNEL_MAX_RESIDUAL_TO_HEIGHT
                    and abs(u_drift - l_drift) <= 0.25 * height
                ):
                    # Ascending Channel [28]
                    out.append(_mk_det(
                        sid=28, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                        quality_score=0.68, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                        trigger=upper_ref, invalidation=lower_ref, target=None, pivots=hi_pivs + lo_pivs,
                        overlay={"type": "ascending_channel", **boundary_overlay, "upper": round(upper_ref, 2), "lower": round(lower_ref, 2)},
                        tolerances={"u_drift_to_h": round(u_drift / height, 2), "l_drift_to_h": round(l_drift / height, 2), "upper_touches": u_touches, "lower_touches": l_touches},
                        explanation=f"Ascending Channel parallel rising boundaries (upper ₹{upper_ref:.1f}, lower ₹{lower_ref:.1f}; {u_touches}H/{l_touches}L touches; context only).",
                    ))
                elif (
                    dn_u
                    and dn_l
                    and (u_touches + l_touches) >= CHANNEL_MIN_TOTAL_TOUCHES
                    and max(u_res, l_res) <= CHANNEL_MAX_RESIDUAL_TO_HEIGHT
                    and abs(u_drift - l_drift) <= 0.25 * height
                ):
                    # Descending Channel [29]
                    out.append(_mk_det(
                        sid=29, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                        quality_score=0.68, start_idx=s_idx, end_idx=e_idx, detected_idx=det_piv_idx, confirmed_idx=None,
                        trigger=lower_ref, invalidation=upper_ref, target=None, pivots=hi_pivs + lo_pivs,
                        overlay={"type": "descending_channel", **boundary_overlay, "upper": round(upper_ref, 2), "lower": round(lower_ref, 2)},
                        tolerances={"u_drift_to_h": round(u_drift / height, 2), "l_drift_to_h": round(l_drift / height, 2), "upper_touches": u_touches, "lower_touches": l_touches},
                        explanation=f"Bearish Descending Channel parallel falling boundaries (upper ₹{upper_ref:.1f}, lower ₹{lower_ref:.1f}; {u_touches}H/{l_touches}L touches; risk warning).",
                    ))

    # --- 17/18 Bull & Bear Flag, 19/20 Bull & Bear Pennant (P3 impulse + tight channel rules) ---
    if n >= 22 and timeframe in {"1D", "1H", "15M"}:
        pole_thresh = FLAG_POLE_MIN_PCT.get(timeframe, 0.10)
        for cons_len in (6, 9, 12):
            if n < cons_len + 10:
                continue
            cons = bars[-cons_len:]
            pole = bars[-(cons_len + 8) : -cons_len]
            pole_ret = (pole[-1].close - pole[0].open) / max(pole[0].open, TICK_SIZE_INR)
            pole_hi = max(b.high for b in pole)
            pole_lo = min(b.low for b in pole)
            pole_rng = max(pole_hi - pole_lo, TICK_SIZE_INR)
            pole_eff = abs(pole[-1].close - pole[0].open) / pole_rng
            if pole_eff < 0.72:
                continue
            cons_body = cons[:-1]
            cons_hi = max(b.high for b in cons_body)
            cons_lo = min(b.low for b in cons_body)
            cons_w = (cons_hi - cons_lo) / max(cons_lo, TICK_SIZE_INR)
            first_half_w = max(b.high for b in cons_body[: max(2, len(cons_body) // 2)]) - min(b.low for b in cons_body[: max(2, len(cons_body) // 2)])
            second_half_w = max(b.high for b in cons_body[max(2, len(cons_body) // 2) :]) - min(b.low for b in cons_body[max(2, len(cons_body) // 2) :])
            is_pennant = second_half_w < 0.65 * max(first_half_w, TICK_SIZE_INR)

            if pole_ret >= pole_thresh and cons_w <= abs(pole_ret) * FLAG_MAX_CONS_TO_POLE:
                up_bars = sum(1 for b in pole if b.close >= b.open)
                retrace = (pole_hi - cons_lo) / pole_rng
                cons_drift_ok = cons_body[-1].close <= cons_body[0].high * 1.01
                if up_bars >= 5 and retrace <= FLAG_MAX_RETRACE and cons_hi <= pole_hi * 1.02 and cons_drift_ok:
                    sid_f = 19 if is_pennant else 17
                    st = "CONFIRMED" if last_bar.close > cons_hi * 1.001 else ("FAILED" if last_bar.close < cons_lo * 0.995 else "FORMING")
                    out.append(_mk_det(
                        sid=sid_f, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                        quality_score=0.83 if st == "CONFIRMED" else 0.70, start_idx=n - cons_len - 8, end_idx=last_idx - 1,
                        detected_idx=last_idx - 1, confirmed_idx=None,
                        trigger=cons_hi, invalidation=cons_lo, target=cons_hi + (pole[-1].close - pole[0].open),
                        pivots=rec_pivs[-3:],
                        overlay={
                            "type": "bull_pennant" if is_pennant else "bull_flag",
                            "upper": round(cons_hi, 2),
                            "lower": round(cons_lo, 2),
                            "upper_line": [{"time": cons[0].time, "price": round(cons_hi, 2)}, {"time": cons[-2].time, "price": round(cons_hi, 2)}],
                            "lower_line": [{"time": cons[0].time, "price": round(cons_lo, 2)}, {"time": cons[-2].time, "price": round(cons_lo, 2)}],
                        },
                        tolerances={"pole_return_pct": round(pole_ret * 100, 1), "retrace_pct": round(retrace * 100, 1), "pole_efficiency": round(pole_eff, 2)},
                        explanation=f"{cat_by_id[sid_f]['pattern_name']} (pole +{pole_ret*100:.1f}%, {cons_len}-bar tight consolidation, trigger ₹{cons_hi:.1f}; {st}; no pullback entry).",
                    ))
                    break
            elif pole_ret <= -pole_thresh and cons_w <= abs(pole_ret) * FLAG_MAX_CONS_TO_POLE:
                dn_bars = sum(1 for b in pole if b.close <= b.open)
                retrace = (cons_hi - pole_lo) / pole_rng
                cons_drift_ok = cons_body[-1].close >= cons_body[0].low * 0.99
                if dn_bars >= 5 and retrace <= FLAG_MAX_RETRACE and cons_lo >= pole_lo * 0.98 and cons_drift_ok:
                    sid_f = 20 if is_pennant else 18
                    st = "CONFIRMED" if last_bar.close < cons_lo * 0.999 else ("FAILED" if last_bar.close > cons_hi * 1.005 else "FORMING")
                    out.append(_mk_det(
                        sid=sid_f, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                        quality_score=0.76 if st == "CONFIRMED" else 0.64, start_idx=n - cons_len - 8, end_idx=last_idx - 1,
                        detected_idx=last_idx - 1, confirmed_idx=None,
                        trigger=cons_lo, invalidation=cons_hi, target=max(TICK_SIZE_INR, cons_lo - abs(pole[-1].close - pole[0].open)),
                        pivots=rec_pivs[-3:],
                        overlay={
                            "type": "bear_pennant" if is_pennant else "bear_flag",
                            "upper": round(cons_hi, 2),
                            "lower": round(cons_lo, 2),
                            "upper_line": [{"time": cons[0].time, "price": round(cons_hi, 2)}, {"time": cons[-2].time, "price": round(cons_hi, 2)}],
                            "lower_line": [{"time": cons[0].time, "price": round(cons_lo, 2)}, {"time": cons[-2].time, "price": round(cons_lo, 2)}],
                        },
                        tolerances={"pole_return_pct": round(pole_ret * 100, 1), "retrace_pct": round(retrace * 100, 1), "pole_efficiency": round(pole_eff, 2)},
                        explanation=f"Bearish {cat_by_id[sid_f]['pattern_name']} warning ({pole_ret*100:.1f}% impulse + tight consolidation; {st}; risk warning only).",
                    ))
                    break

    # --- 7. Island Bottom Reversal [ID 7] & 15. Island Top Reversal [ID 15] ---
    if n >= 12 and timeframe == "1D":
        for isle_len in range(1, 9):
            if n < isle_len + 3:
                continue
            pre = bars[-(isle_len + 2)]
            isle = bars[-(isle_len + 1) : -1]
            post = bars[-1]
            if any(b.corp_action_flag for b in [pre, *isle, post]):
                continue  # Strictly exclude corporate-action gaps
            isle_hi = max(b.high for b in isle)
            isle_lo = min(b.low for b in isle)
            if isle_hi < pre.low * 0.99 and post.low > isle_hi * 1.01:
                out.append(_mk_det(
                    sid=7, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
                    quality_score=0.80, start_idx=n - isle_len - 2, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=post.close, invalidation=isle_lo, target=post.close + (pre.low - isle_lo), pivots=[],
                    overlay={"type": "island_bottom", "gap_high": round(post.low, 2), "island_low": round(isle_lo, 2)},
                    tolerances={"island_bars": isle_len, "corp_action_excluded": True, "event_bar_confirmed": True},
                    explanation=f"Island Bottom Reversal ({isle_len}-session isolated low cluster with gap-up confirmation; corporate-action gaps excluded).",
                ))
                break
            if isle_lo > pre.high * 1.01 and post.high < isle_lo * 0.99:
                out.append(_mk_det(
                    sid=15, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
                    quality_score=0.78, start_idx=n - isle_len - 2, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=post.close, invalidation=isle_hi, target=max(TICK_SIZE_INR, post.close - (isle_hi - pre.high)), pivots=[],
                    overlay={"type": "island_top", "gap_low": round(post.high, 2), "island_high": round(isle_hi, 2)},
                    tolerances={"island_bars": isle_len, "corp_action_excluded": True, "event_bar_confirmed": True},
                    explanation=f"Bearish Island Top Reversal warning ({isle_len}-session isolated peak with gap-down; risk warning only).",
                ))
                break

    # --- 8. Bump-and-Run Bullish [ID 8] & 16. Bump-and-Run Bearish [ID 16] ---
    if n >= 30 and timeframe in {"1W", "1D"}:
        seg = bars[-30:]
        seg_hi = max(b.high for b in seg)
        seg_lo = min(b.low for b in seg)
        seg_h_pct = (seg_hi - seg_lo) / max(seg_lo, TICK_SIZE_INR)
        base_px = max(seg[0].close, TICK_SIZE_INR)
        lead_slope, lead_int = _linreg_slope([(i, seg[i].close) for i in range(0, 15)])
        bump_slope, _ = _linreg_slope([(i, seg[i].close) for i in range(15, 25)])
        lead_tl_now = lead_slope * 29 + lead_int
        lead_tl_prev = lead_slope * 28 + lead_int
        lead_move_pct = abs(lead_slope * 15) / base_px
        if seg_h_pct >= min_h_pct * 1.5 and lead_move_pct >= min_h_pct * 0.5:
            if lead_slope < 0 and bump_slope < lead_slope * 2.0 and seg[-2].close <= lead_tl_prev * 1.002 and seg[-1].close > lead_tl_now * 1.005:
                out.append(_mk_det(
                    sid=8, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
                    quality_score=0.65, start_idx=n - 30, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=lead_tl_now, invalidation=min(b.low for b in seg[15:]), target=None, pivots=[],
                    overlay={"type": "bump_and_run_bullish", "lead_trendline": round(lead_tl_now, 2)},
                    tolerances={"slope_accel_ratio": round(bump_slope / min(lead_slope, -1e-6), 2), "event_bar_confirmed": True},
                    explanation=f"Bullish Bump-and-Run Reversal broke above lead-in trendline ₹{lead_tl_now:.1f} (slow structural context).",
                ))
            elif lead_slope > 0 and bump_slope > lead_slope * 2.0 and seg[-2].close >= lead_tl_prev * 0.998 and seg[-1].close < lead_tl_now * 0.995:
                out.append(_mk_det(
                    sid=16, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
                    quality_score=0.65, start_idx=n - 30, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=lead_tl_now, invalidation=max(b.high for b in seg[15:]), target=None, pivots=[],
                    overlay={"type": "bump_and_run_bearish", "lead_trendline": round(lead_tl_now, 2)},
                    tolerances={"slope_accel_ratio": round(bump_slope / max(lead_slope, 1e-6), 2), "event_bar_confirmed": True},
                    explanation=f"Bearish Bump-and-Run Reversal broke below lead-in trendline ₹{lead_tl_now:.1f} (risk warning).",
                ))

    return out


def _detect_price_structures(
    bars: list[Bar],
    pivots: list[Pivot],
    timeframe: str,
    cat_by_id: dict[int, dict[str, Any]],
) -> list[PatternDetectionResult]:
    """Deterministic Price-Structure detectors (IDs 38..48) — pure price boundaries, ZERO ATR (P3 hardened)."""
    out: list[PatternDetectionResult] = []
    n = len(bars)
    if n < 10:
        return out
    last = bars[-1]
    prev = bars[-2]
    last_idx = n - 1
    rec_pivs = [p for p in pivots if p.idx >= max(0, n - 65)]
    hi_pivs = [p for p in rec_pivs if p.kind == "HIGH"]
    lo_pivs = [p for p in rec_pivs if p.kind == "LOW"]
    min_h_pct = MIN_PATTERN_HEIGHT_PCT.get(timeframe, 0.04)
    min_dur = MIN_DURATION_BARS.get(timeframe, 15)
    min_bar_rng_pct = INSIDE_OUTSIDE_MIN_RANGE_PCT.get(timeframe, 0.012)

    # --- 41. Higher Highs & Higher Lows [ID 41] / 42. Lower Highs & Lower Lows [ID 42] ---
    if len(hi_pivs) >= 2 and len(lo_pivs) >= 2:
        h1, h2 = hi_pivs[-2], hi_pivs[-1]
        l1, l2 = lo_pivs[-2], lo_pivs[-1]
        s_i = min(h1.idx, l1.idx)
        e_i = max(h2.idx, l2.idx)
        struct_h = max(h1.price, h2.price) - min(l1.price, l2.price)
        struct_h_pct = struct_h / max(min(l1.price, l2.price), TICK_SIZE_INR)
        step_min = min_h_pct * 0.25
        if (e_i - s_i) >= max(4, min_dur // 2) and struct_h_pct >= min_h_pct:
            if (h2.price - h1.price) / max(h1.price, TICK_SIZE_INR) >= step_min and (l2.price - l1.price) / max(l1.price, TICK_SIZE_INR) >= step_min:
                out.append(_mk_det(
                    sid=41, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                    quality_score=0.76, start_idx=s_i, end_idx=e_i,
                    detected_idx=max(h2.confirmed_idx, l2.confirmed_idx), confirmed_idx=None,
                    trigger=h2.price, invalidation=l2.price, target=None, pivots=[h1, l1, h2, l2],
                    overlay={"type": "hh_hl", "swing_high": round(h2.price, 2), "swing_low": round(l2.price, 2)},
                    tolerances={"pivots_confirmed": 4, "height_pct": round(struct_h_pct * 100, 2)},
                    explanation=f"Higher Highs (₹{h1.price:.1f}→₹{h2.price:.1f}) & Higher Lows (₹{l1.price:.1f}→₹{l2.price:.1f}) trend structure.",
                ))
            elif (h1.price - h2.price) / max(h1.price, TICK_SIZE_INR) >= step_min and (l1.price - l2.price) / max(l1.price, TICK_SIZE_INR) >= step_min:
                out.append(_mk_det(
                    sid=42, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BEARISH",
                    quality_score=0.74, start_idx=s_i, end_idx=e_i,
                    detected_idx=max(h2.confirmed_idx, l2.confirmed_idx), confirmed_idx=None,
                    trigger=l2.price, invalidation=h2.price, target=None, pivots=[h1, l1, h2, l2],
                    overlay={"type": "lh_ll", "swing_high": round(h2.price, 2), "swing_low": round(l2.price, 2)},
                    tolerances={"pivots_confirmed": 4, "height_pct": round(struct_h_pct * 100, 2)},
                    explanation=f"Weak downtrend structure: Lower Highs (₹{h1.price:.1f}→₹{h2.price:.1f}) & Lower Lows (₹{l1.price:.1f}→₹{l2.price:.1f}; long risk warning).",
                ))

    # --- 40. 1-2-3 Reversal [ID 40] (requires prior downtrend >= 1.0x height) ---
    if len(rec_pivs) >= 3:
        p1, p2, p3 = rec_pivs[-3:]
        span_123 = p3.idx - p1.idx
        h_123 = p2.price - p1.price
        if (
            p1.kind == "LOW" and p2.kind == "HIGH" and p3.kind == "LOW"
            and p3.price > p1.price * 1.01
            and span_123 >= max(6, min_dur // 2)
            and (h_123 / max(p1.price, TICK_SIZE_INR)) >= min_h_pct
        ):
            ok_pt, pt_ratio = _has_prior_opposite_trend(bars, p1.idx, span_123, h_123, "DOWN")
            if ok_pt:
                out.append(_mk_det(
                    sid=40, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="BULLISH",
                    quality_score=0.70, start_idx=p1.idx, end_idx=p3.idx,
                    detected_idx=p3.confirmed_idx, confirmed_idx=None,
                    trigger=p2.price, invalidation=p3.price, target=p2.price + h_123, pivots=[p1, p2, p3],
                    overlay={"type": "123_reversal", "pt2_trigger": round(p2.price, 2)},
                    tolerances={"higher_low_pct": round((p3.price - p1.price) / max(p1.price, TICK_SIZE_INR) * 100, 2), "prior_trend_mult": pt_ratio},
                    explanation=f"1-2-3 Bullish Reversal (1=₹{p1.price:.1f}, 2=₹{p2.price:.1f}, higher-low 3=₹{p3.price:.1f}, prior downtrend {pt_ratio:.1f}x).",
                ))

    # --- 38. V-Bottom [ID 38] & 39. Inverted V-Top [ID 39] ---
    if n >= 16:
        seg = bars[-14:]
        seg_start = n - 14
        low_i = min(range(len(seg)), key=lambda i: seg[i].low)
        min_v_drop = max(0.08, min_h_pct * 1.8)
        if 3 <= low_i <= 10:
            drop_px = seg[0].high - seg[low_i].low
            drop = drop_px / max(seg[0].high, TICK_SIZE_INR)
            recov = (seg[-1].close - seg[low_i].low) / max(drop_px, TICK_SIZE_INR)
            prev_recov = (seg[-2].close - seg[low_i].low) / max(drop_px, TICK_SIZE_INR)
            # Require genuine sharp decline entering the apex & fresh recovery completion on latest bar
            if drop >= min_v_drop and recov >= 0.78 and prev_recov < 0.78 and seg[low_i].low < min(b.low for b in seg[: max(2, low_i - 1)]):
                apex_idx = seg_start + low_i
                v_pivs = [
                    Pivot(seg_start, seg[0].time, seg[0].high, "HIGH", min(last_idx, seg_start + 2), bars[min(last_idx, seg_start + 2)].time),
                    Pivot(apex_idx, seg[low_i].time, seg[low_i].low, "LOW", min(last_idx, apex_idx + 2), bars[min(last_idx, apex_idx + 2)].time),
                    Pivot(last_idx, last.time, last.close, "HIGH", last_idx, last.time),
                ]
                out.append(_mk_det(
                    sid=38, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
                    quality_score=0.68, start_idx=seg_start, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=seg[0].high, invalidation=seg[low_i].low, target=None, pivots=v_pivs,
                    overlay={"type": "v_bottom", "apex": round(seg[low_i].low, 2)},
                    tolerances={"drop_pct": round(drop * 100, 1), "recovery_ratio": round(recov, 2), "event_bar_confirmed": True},
                    explanation=f"V-Bottom sharp recovery ({recov*100:.0f}% of -{drop*100:.1f}% drop reclaimed; context only).",
                ))
        hi_i = max(range(len(seg)), key=lambda i: seg[i].high)
        if 3 <= hi_i <= 10:
            surge_px = seg[hi_i].high - seg[0].low
            surge = surge_px / max(seg[0].low, TICK_SIZE_INR)
            giveback = (seg[hi_i].high - seg[-1].close) / max(surge_px, TICK_SIZE_INR)
            prev_giveback = (seg[hi_i].high - seg[-2].close) / max(surge_px, TICK_SIZE_INR)
            if surge >= min_v_drop and giveback >= 0.78 and prev_giveback < 0.78 and seg[hi_i].high > max(b.high for b in seg[: max(2, hi_i - 1)]):
                apex_idx = seg_start + hi_i
                iv_pivs = [
                    Pivot(seg_start, seg[0].time, seg[0].low, "LOW", min(last_idx, seg_start + 2), bars[min(last_idx, seg_start + 2)].time),
                    Pivot(apex_idx, seg[hi_i].time, seg[hi_i].high, "HIGH", min(last_idx, apex_idx + 2), bars[min(last_idx, apex_idx + 2)].time),
                    Pivot(last_idx, last.time, last.close, "LOW", last_idx, last.time),
                ]
                out.append(_mk_det(
                    sid=39, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
                    quality_score=0.68, start_idx=seg_start, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=seg[0].low, invalidation=seg[hi_i].high, target=None, pivots=iv_pivs,
                    overlay={"type": "inverted_v_top", "apex": round(seg[hi_i].high, 2)},
                    tolerances={"surge_pct": round(surge * 100, 1), "giveback_ratio": round(giveback, 2), "event_bar_confirmed": True},
                    explanation=f"Bearish Inverted V-Top rejection ({giveback*100:.0f}% of +{surge*100:.1f}% rally lost; downside risk warning).",
                ))

    # --- 43. Failed Breakout [ID 43] & 44. Failed Breakdown [ID 44] ---
    if n >= 25:
        ref_hi = max(b.high for b in bars[-25:-5])
        ref_lo = min(b.low for b in bars[-25:-5])
        ref_rng_pct = (ref_hi - ref_lo) / max(ref_lo, TICK_SIZE_INR)
        recent5 = bars[-5:]
        if ref_rng_pct >= min_h_pct:
            if any(b.high > ref_hi * 1.003 for b in recent5[:-1]) and last.close < ref_hi * 0.996:
                out.append(_mk_det(
                    sid=43, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
                    quality_score=0.78, start_idx=n - 5, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=ref_hi, invalidation=max(b.high for b in recent5), target=None, pivots=[],
                    overlay={"type": "failed_breakout", "level": round(ref_hi, 2)},
                    tolerances={"breakout_level": round(ref_hi, 2), "event_bar_confirmed": True},
                    explanation=f"Failed Breakout above ₹{ref_hi:.1f} closed back inside range at ₹{last.close:.1f} (invalidates long breakout thesis; never short).",
                ))
            if any(b.low < ref_lo * 0.997 for b in recent5[:-1]) and last.close > ref_lo * 1.004:
                out.append(_mk_det(
                    sid=44, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
                    quality_score=0.72, start_idx=n - 5, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
                    trigger=ref_lo, invalidation=min(b.low for b in recent5), target=None, pivots=[],
                    overlay={"type": "failed_breakdown", "level": round(ref_lo, 2)},
                    tolerances={"breakdown_level": round(ref_lo, 2), "event_bar_confirmed": True},
                    explanation=f"Failed Breakdown below ₹{ref_lo:.1f} reclaimed at ₹{last.close:.1f} (recovery context; requires separate breakout confirmation).",
                ))

    # --- 45. Swing Failure Pattern (SFP) [ID 45] ---
    if hi_pivs and last.high > hi_pivs[-1].price * 1.0015 and last.close < hi_pivs[-1].price * 0.999 and hi_pivs[-1].idx < last_idx - 3:
        out.append(_mk_det(
            sid=45, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.74, start_idx=hi_pivs[-1].idx, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
            trigger=hi_pivs[-1].price, invalidation=last.high, target=None, pivots=[hi_pivs[-1]],
            overlay={"type": "sfp_bearish", "swept_level": round(hi_pivs[-1].price, 2)},
            tolerances={"min_sweep_pct": 0.15, "event_bar_confirmed": True},
            explanation=f"Bearish Swing Failure Pattern: swept confirmed swing high ₹{hi_pivs[-1].price:.1f} and closed below at ₹{last.close:.1f}.",
        ))
    elif lo_pivs and last.low < lo_pivs[-1].price * 0.9985 and last.close > lo_pivs[-1].price * 1.001 and lo_pivs[-1].idx < last_idx - 3:
        out.append(_mk_det(
            sid=45, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.74, start_idx=lo_pivs[-1].idx, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=last_idx,
            trigger=lo_pivs[-1].price, invalidation=last.low, target=None, pivots=[lo_pivs[-1]],
            overlay={"type": "sfp_bullish", "swept_level": round(lo_pivs[-1].price, 2)},
            tolerances={"min_sweep_pct": 0.15, "event_bar_confirmed": True},
            explanation=f"Bullish Swing Failure Pattern: swept confirmed swing low ₹{lo_pivs[-1].price:.1f} and reclaimed ₹{last.close:.1f} (context only).",
        ))

    # --- 46. Inside Bar [ID 46] & 47. Outside Bar [ID 47] (STRICT P3 min range % by TF!) ---
    prev_rng_pct = (prev.high - prev.low) / max(prev.low, TICK_SIZE_INR)
    last_rng_pct = (last.high - last.low) / max(last.low, TICK_SIZE_INR)
    if last.high <= prev.high and last.low >= prev.low and prev_rng_pct >= min_bar_rng_pct and last_rng_pct >= 0.35 * min_bar_rng_pct:
        out.append(_mk_det(
            sid=46, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="NEUTRAL",
            quality_score=0.70, start_idx=last_idx - 1, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=None,
            trigger=prev.high, invalidation=prev.low, target=None, pivots=[],
            overlay={"type": "inside_bar", "mother_high": round(prev.high, 2), "mother_low": round(prev.low, 2)},
            tolerances={"compression_ratio": round((last.high - last.low) / max(prev.high - prev.low, TICK_SIZE_INR), 2), "mother_range_pct": round(prev_rng_pct * 100, 2)},
            explanation=f"Inside Bar compression inside mother range ₹{prev.low:.1f}–₹{prev.high:.1f} ({prev_rng_pct*100:.2f}% range; awaits close outside range).",
        ))
    elif last.high > prev.high and last.low < prev.low and last_rng_pct >= min_bar_rng_pct:
        dr_o = "BULLISH" if last.close > last.open else "BEARISH"
        out.append(_mk_det(
            sid=47, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction=dr_o,
            quality_score=0.68, start_idx=last_idx - 1, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=None,
            trigger=last.high if dr_o == "BULLISH" else last.low,
            invalidation=last.low if dr_o == "BULLISH" else last.high,
            target=None, pivots=[],
            overlay={"type": "outside_bar", "high": round(last.high, 2), "low": round(last.low, 2)},
            tolerances={"expansion_ratio": round((last.high - last.low) / max(prev.high - prev.low, TICK_SIZE_INR), 2), "bar_range_pct": round(last_rng_pct * 100, 2)},
            explanation=f"Outside Bar range expansion (₹{last.low:.1f}–₹{last.high:.1f}, {last_rng_pct*100:.2f}% range, close bias {dr_o}; awaits follow-through close).",
        ))

    # --- 48. Compression / Coil [ID 48] (PURE price range-width contraction — ZERO ATR!) ---
    if n >= 22:
        lo20 = min(b.low for b in bars[-22:-5])
        w20 = max(b.high for b in bars[-22:-5]) - lo20
        hi5 = max(b.high for b in bars[-5:])
        lo5 = min(b.low for b in bars[-5:])
        w5 = hi5 - lo5
        if (w20 / max(lo20, TICK_SIZE_INR)) >= min_h_pct and (w5 / max(w20, TICK_SIZE_INR)) <= 0.35 and (w5 / max(lo5, TICK_SIZE_INR)) <= min_h_pct * 1.1:
            out.append(_mk_det(
                sid=48, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction="NEUTRAL",
                quality_score=0.76, start_idx=n - 5, end_idx=last_idx, detected_idx=last_idx, confirmed_idx=None,
                trigger=hi5, invalidation=lo5, target=hi5 + w20 * 0.5, pivots=[],
                overlay={"type": "compression_coil", "upper": round(hi5, 2), "lower": round(lo5, 2)},
                tolerances={"range_5_to_20_ratio": round(w5 / max(w20, TICK_SIZE_INR), 2), "atr_used": False},
                explanation=f"Compression / Coil: 5-bar price range (₹{lo5:.1f}–₹{hi5:.1f}) contracted to {w5/max(w20, TICK_SIZE_INR)*100:.0f}% of prior 17-bar range (zero ATR).",
            ))

    return out


def _detect_harmonics(
    bars: list[Bar],
    pivots: list[Pivot],
    timeframe: str,
    cat_by_id: dict[int, dict[str, Any]],
) -> list[PatternDetectionResult]:
    """Deterministic Fibonacci ratio harmonic detectors (IDs 49..58) with strict ±3% tolerance."""
    if timeframe in {"15M", "1M"} or len(pivots) < 4:
        return []
    out: list[PatternDetectionResult] = []
    tol = HARMONIC_FIB_TOL  # ±0.03 configurable in pattern_config.py
    min_h_pct = MIN_PATTERN_HEIGHT_PCT.get(timeframe, 0.04)
    min_dur = MIN_DURATION_BARS.get(timeframe, 15)

    # Check AB=CD [ID 49] on last 4 pivots
    pA, pB, pC, pD = pivots[-4:]
    ab = abs(pB.price - pA.price)
    bc = abs(pC.price - pB.price)
    cd = abs(pD.price - pC.price)
    h4 = max(p.price for p in (pA, pB, pC, pD)) - min(p.price for p in (pA, pB, pC, pD))
    lo4 = min(p.price for p in (pA, pB, pC, pD))
    if ab > TICK_SIZE_INR and bc > TICK_SIZE_INR and (pD.idx - pA.idx) >= max(8, min_dur // 2) and (h4 / max(lo4, TICK_SIZE_INR)) >= min_h_pct:
        bc_ab = bc / ab
        cd_ab = cd / ab
        if (0.618 - tol <= bc_ab <= 0.786 + tol) and (1.0 - tol * 2.5 <= cd_ab <= 1.272 + tol):
            dr = "BULLISH" if pD.kind == "LOW" else "BEARISH"
            out.append(_mk_det(
                sid=49, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING", direction=dr,
                quality_score=0.66, start_idx=pA.idx, end_idx=pD.idx, detected_idx=pD.confirmed_idx, confirmed_idx=None,
                trigger=pC.price, invalidation=pD.price * (0.985 if dr == "BULLISH" else 1.015), target=pB.price,
                pivots=[pA, pB, pC, pD],
                overlay={"type": "harmonic_abcd", "points": [{"time": p.time, "price": round(p.price, 2)} for p in (pA, pB, pC, pD)]},
                tolerances={"bc_ab": round(bc_ab, 3), "cd_ab": round(cd_ab, 3), "fib_tol": tol},
                explanation=f"{dr} AB=CD harmonic (BC/AB={bc_ab:.2f}, CD/AB={cd_ab:.2f}, ±{tol*100:.0f}% tol; context only).",
            ))

    # 5-point X-A-B-C-D harmonics (Gartley 50, Bat 51, Butterfly 52, Crab 53, Deep Crab 54, Cypher 55, Shark 56, 5-0 57)
    if len(pivots) >= 5:
        pX, pA, pB, pC, pD = pivots[-5:]
        xa = abs(pA.price - pX.price)
        ab = abs(pB.price - pA.price)
        bc = abs(pC.price - pB.price)
        cd = abs(pD.price - pC.price)
        xd = abs(pD.price - pX.price)
        xc = abs(pC.price - pX.price)
        h5 = max(p.price for p in (pX, pA, pB, pC, pD)) - min(p.price for p in (pX, pA, pB, pC, pD))
        lo5 = min(p.price for p in (pX, pA, pB, pC, pD))
        if xa > TICK_SIZE_INR and ab > TICK_SIZE_INR and bc > TICK_SIZE_INR and (pD.idx - pX.idx) >= min_dur and (h5 / max(lo5, TICK_SIZE_INR)) >= min_h_pct:
            b_xa = ab / xa
            c_ab = bc / ab
            d_xa = abs(pD.price - pA.price) / xa
            d_xc = abs(pD.price - pC.price) / max(xc, TICK_SIZE_INR)
            d_bc = cd / bc
            dr = "BULLISH" if pD.kind == "LOW" else "BEARISH"
            harmonic_specs = [
                (50, (0.618 - tol <= b_xa <= 0.618 + tol) and (0.382 - tol <= c_ab <= 0.886 + tol) and (0.786 - tol <= d_xa <= 0.786 + tol)),
                (51, (0.382 - tol <= b_xa <= 0.500 + tol) and (0.382 - tol <= c_ab <= 0.886 + tol) and (0.886 - tol <= d_xa <= 0.886 + tol)),
                (52, (0.786 - tol <= b_xa <= 0.786 + tol) and (0.382 - tol <= c_ab <= 0.886 + tol) and (1.272 - tol <= d_xa <= 1.272 + tol)),
                (53, (0.382 - tol <= b_xa <= 0.618 + tol) and (0.382 - tol <= c_ab <= 0.886 + tol) and (1.618 - tol <= d_xa <= 1.618 + tol)),
                (54, (0.886 - tol <= b_xa <= 0.886 + tol) and (0.382 - tol <= c_ab <= 0.886 + tol) and (1.618 - tol <= d_xa <= 1.618 + tol)),
                (55, (0.382 - tol <= b_xa <= 0.618 + tol) and (1.272 - tol <= xc / xa <= 1.414 + tol) and (0.786 - tol <= d_xc <= 0.786 + tol)),
                (56, (1.130 - tol <= c_ab <= 1.618 + tol) and (0.886 - tol <= xd / xa <= 1.130 + tol)),
                (57, (1.130 - tol <= b_xa <= 1.618 + tol) and (1.618 - tol <= c_ab <= 2.240 + tol) and (0.500 - tol <= d_bc <= 0.500 + tol)),
            ]
            for sid_h, matched in harmonic_specs:
                if matched:
                    out.append(_mk_det(
                        sid=sid_h, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars,
                        state="FORMING", direction=dr, quality_score=0.66,
                        start_idx=pX.idx, end_idx=pD.idx, detected_idx=pD.confirmed_idx, confirmed_idx=None,
                        trigger=pC.price, invalidation=pD.price * (0.985 if dr == "BULLISH" else 1.015), target=pA.price,
                        pivots=[pX, pA, pB, pC, pD],
                        overlay={"type": f"harmonic_{sid_h}", "points": [{"time": p.time, "price": round(p.price, 2)} for p in (pX, pA, pB, pC, pD)]},
                        tolerances={"b_xa": round(b_xa, 3), "c_ab": round(c_ab, 3), "d_xa": round(d_xa, 3), "fib_tol": tol},
                        explanation=f"{dr} {cat_by_id[sid_h]['pattern_name']} harmonic PRZ near ₹{pD.price:.1f} (B/XA={b_xa:.2f}, D/XA={d_xa:.2f}, ±{tol*100:.0f}% tol).",
                    ))
                    break

    # Three Drives [ID 58] on 6 pivots
    if len(pivots) >= 6:
        p1, p2, p3, p4, p5, p6 = pivots[-6:]
        d1 = abs(p2.price - p1.price)
        d2 = abs(p4.price - p3.price)
        d3 = abs(p6.price - p5.price)
        r1 = abs(p3.price - p2.price)
        r2 = abs(p5.price - p4.price)
        h6 = max(p.price for p in (p1, p2, p3, p4, p5, p6)) - min(p.price for p in (p1, p2, p3, p4, p5, p6))
        lo6 = min(p.price for p in (p1, p2, p3, p4, p5, p6))
        if min(d1, d2, d3, r1, r2) > TICK_SIZE_INR and (p6.idx - p1.idx) >= min_dur and (h6 / max(lo6, TICK_SIZE_INR)) >= min_h_pct:
            ext1 = d2 / r1
            ext2 = d3 / r2
            if (1.272 - tol <= ext1 <= 1.618 + tol) and (1.272 - tol <= ext2 <= 1.618 + tol):
                dr = "BULLISH" if p6.kind == "LOW" else "BEARISH"
                out.append(_mk_det(
                    sid=58, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="FORMING",
                    direction=dr, quality_score=0.62, start_idx=p1.idx, end_idx=p6.idx, detected_idx=p6.confirmed_idx, confirmed_idx=None,
                    trigger=p5.price, invalidation=p6.price, target=p4.price, pivots=[p1, p2, p3, p4, p5, p6],
                    overlay={"type": "three_drives", "points": [{"time": p.time, "price": round(p.price, 2)} for p in (p1, p2, p3, p4, p5, p6)]},
                    tolerances={"ext1": round(ext1, 2), "ext2": round(ext2, 2), "fib_tol": tol},
                    explanation=f"{dr} Three Drives harmonic completion (ext {ext1:.2f}/{ext2:.2f}, ±{tol*100:.0f}% tol; context only).",
                ))
    return out


def _detect_candlesticks(
    bars: list[Bar],
    timeframe: str,
    cat_by_id: dict[int, dict[str, Any]],
) -> list[PatternDetectionResult]:
    """All 14 Candlestick Catalogue Groups (IDs 59..72 + canonicalized 31/32).

    STRICT POLICY: Always tagged CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY, score=0, never entry!
    """
    n = len(bars)
    if n < 5:
        return []
    out: list[PatternDetectionResult] = []
    b = bars[-1]
    p1 = bars[-2]
    p2 = bars[-3]
    idx = n - 1

    def _body(x: Bar) -> float:
        return abs(x.close - x.open)

    def _rng(x: Bar) -> float:
        return max(x.high - x.low, TICK_SIZE_INR)

    def _uwick(x: Bar) -> float:
        return x.high - max(x.open, x.close)

    def _lwick(x: Bar) -> float:
        return min(x.open, x.close) - x.low

    def _bull(x: Bar) -> bool:
        return x.close > x.open

    def _bear(x: Bar) -> bool:
        return x.close < x.open

    body = _body(b)
    rng = _rng(b)
    uw = _uwick(b)
    lw = _lwick(b)
    prior_down = bars[-2].close < bars[max(0, n - 7)].close
    prior_up = bars[-2].close > bars[max(0, n - 7)].close

    # 59. Doji family
    if body / rng <= 0.10:
        if lw >= 2.2 * max(uw, TICK_SIZE_INR) and lw / rng >= 0.60:
            sub, dr = "Dragonfly Doji", "BULLISH"
        elif uw >= 2.2 * max(lw, TICK_SIZE_INR) and uw / rng >= 0.60:
            sub, dr = "Gravestone Doji", "BEARISH"
        elif uw / rng >= 0.35 and lw / rng >= 0.35:
            sub, dr = "Long-Legged Doji", "NEUTRAL"
        else:
            sub, dr = "Doji", "NEUTRAL"
        out.append(_mk_det(
            sid=59, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction=dr,
            quality_score=0.65, start_idx=idx, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": sub, "time": b.time},
            tolerances={"body_to_range": round(body / rng, 3)},
            explanation=f"{sub} on completed {timeframe} bar ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override=sub,
        ))

    # 60. Hammer / Hanging Man / Inverted Hammer / Shooting Star
    elif 0.10 < body / rng <= 0.35:
        if lw >= 2.0 * body and uw <= 0.35 * body:
            sub, dr = ("Hammer", "BULLISH") if prior_down else ("Hanging Man", "BEARISH")
            out.append(_mk_det(
                sid=60, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction=dr,
                quality_score=0.68, start_idx=idx, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
                trigger=None, invalidation=None, target=None, pivots=[],
                overlay={"type": "candlestick", "subtype": sub, "time": b.time},
                tolerances={"lower_wick_to_body": round(lw / max(body, TICK_SIZE_INR), 2)},
                explanation=f"{sub} on completed {timeframe} bar ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
                name_override=sub,
            ))
        elif uw >= 2.0 * body and lw <= 0.35 * body:
            sub, dr = ("Inverted Hammer", "BULLISH") if prior_down else ("Shooting Star", "BEARISH")
            out.append(_mk_det(
                sid=60, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction=dr,
                quality_score=0.68, start_idx=idx, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
                trigger=None, invalidation=None, target=None, pivots=[],
                overlay={"type": "candlestick", "subtype": sub, "time": b.time},
                tolerances={"upper_wick_to_body": round(uw / max(body, TICK_SIZE_INR), 2)},
                explanation=f"{sub} on completed {timeframe} bar ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
                name_override=sub,
            ))

    # 61. Marubozu / Spinning Top
    if body / rng >= 0.88 and (body / max(b.open, TICK_SIZE_INR)) >= 0.012:
        dr = "BULLISH" if _bull(b) else "BEARISH"
        sub = f"{'Bullish' if dr == 'BULLISH' else 'Bearish'} Marubozu"
        out.append(_mk_det(
            sid=61, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction=dr,
            quality_score=0.72, start_idx=idx, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": sub, "time": b.time},
            tolerances={"body_to_range": round(body / rng, 3)},
            explanation=f"{sub} on completed {timeframe} bar ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override=sub,
        ))
    elif 0.10 < body / rng <= 0.28 and uw >= body and lw >= body:
        out.append(_mk_det(
            sid=61, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="NEUTRAL",
            quality_score=0.58, start_idx=idx, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Spinning Top", "time": b.time},
            tolerances={"body_to_range": round(body / rng, 3)},
            explanation=f"Spinning Top indecision candle ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Spinning Top",
        ))

    # 62. Bullish / Bearish Engulfing
    if _bear(p1) and _bull(b) and b.open <= p1.close and b.close >= p1.open and body > _body(p1) * 1.05:
        out.append(_mk_det(
            sid=62, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.74, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Bullish Engulfing", "time": b.time},
            tolerances={"engulf_ratio": round(body / max(_body(p1), TICK_SIZE_INR), 2)},
            explanation=f"Bullish Engulfing ({p1.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Bullish Engulfing",
        ))
    elif _bull(p1) and _bear(b) and b.open >= p1.close and b.close <= p1.open and body > _body(p1) * 1.05:
        out.append(_mk_det(
            sid=62, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.74, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Bearish Engulfing", "time": b.time},
            tolerances={"engulf_ratio": round(body / max(_body(p1), TICK_SIZE_INR), 2)},
            explanation=f"Bearish Engulfing ({p1.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Bearish Engulfing",
        ))

    # 63. Bullish / Bearish Harami
    if _bear(p1) and _bull(b) and b.open >= p1.close and b.close <= p1.open and body < _body(p1) * 0.65:
        out.append(_mk_det(
            sid=63, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.64, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Bullish Harami", "time": b.time},
            tolerances={"body_ratio": round(body / max(_body(p1), TICK_SIZE_INR), 2)},
            explanation=f"Bullish Harami ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Bullish Harami",
        ))
    elif _bull(p1) and _bear(b) and b.open <= p1.close and b.close >= p1.open and body < _body(p1) * 0.65:
        out.append(_mk_det(
            sid=63, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.64, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Bearish Harami", "time": b.time},
            tolerances={"body_ratio": round(body / max(_body(p1), TICK_SIZE_INR), 2)},
            explanation=f"Bearish Harami ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Bearish Harami",
        ))

    # 64. Piercing Line / Dark Cloud Cover
    mid_p1 = (p1.open + p1.close) / 2.0
    if _bear(p1) and _bull(b) and b.open < p1.low and b.close > mid_p1 and b.close < p1.open:
        out.append(_mk_det(
            sid=64, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.70, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Piercing Line", "time": b.time},
            tolerances={}, explanation=f"Piercing Line ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Piercing Line",
        ))
    elif _bull(p1) and _bear(b) and b.open > p1.high and b.close < mid_p1 and b.close > p1.open:
        out.append(_mk_det(
            sid=64, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.70, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Dark Cloud Cover", "time": b.time},
            tolerances={}, explanation=f"Dark Cloud Cover ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Dark Cloud Cover",
        ))

    # 65. Tweezer Bottom / Tweezer Top
    if prior_down and _pct_diff(b.low, p1.low) <= 0.0025 and _bear(p1) and _bull(b):
        out.append(_mk_det(
            sid=65, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.66, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Tweezer Bottom", "time": b.time},
            tolerances={"low_diff_pct": round(_pct_diff(b.low, p1.low) * 100, 3)},
            explanation=f"Tweezer Bottom matching lows near ₹{b.low:.1f} — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Tweezer Bottom",
        ))
    elif prior_up and _pct_diff(b.high, p1.high) <= 0.0025 and _bull(p1) and _bear(b):
        out.append(_mk_det(
            sid=65, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.66, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Tweezer Top", "time": b.time},
            tolerances={"high_diff_pct": round(_pct_diff(b.high, p1.high) * 100, 3)},
            explanation=f"Tweezer Top matching highs near ₹{b.high:.1f} — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Tweezer Top",
        ))

    # 66. Bullish / Bearish Kicker
    if not b.corp_action_flag and _bear(p1) and _bull(b) and b.open > p1.open * 1.006 and _body(p1) / _rng(p1) >= 0.55 and body / rng >= 0.55:
        out.append(_mk_det(
            sid=66, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.74, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Bullish Kicker", "time": b.time},
            tolerances={}, explanation=f"Bullish Kicker gap reversal ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Bullish Kicker",
        ))
    elif not b.corp_action_flag and _bull(p1) and _bear(b) and b.open < p1.open * 0.994 and _body(p1) / _rng(p1) >= 0.55 and body / rng >= 0.55:
        out.append(_mk_det(
            sid=66, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.74, start_idx=idx - 1, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Bearish Kicker", "time": b.time},
            tolerances={}, explanation=f"Bearish Kicker gap reversal ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Bearish Kicker",
        ))

    # 67/68. Morning Star / Evening Star & Morning/Evening Doji Star
    mid_is_small = _body(p1) / _rng(p1) <= 0.30
    mid_is_doji = _body(p1) / _rng(p1) <= 0.10
    if _bear(p2) and mid_is_small and _bull(b) and _body(p2) / _rng(p2) >= 0.45 and b.close > (p2.open + p2.close) / 2.0 and p1.close < p2.close:
        sid_s = 68 if mid_is_doji else 67
        sub = "Morning Doji Star" if mid_is_doji else "Morning Star"
        out.append(_mk_det(
            sid=sid_s, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.72, start_idx=idx - 2, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": sub, "time": b.time},
            tolerances={}, explanation=f"{sub} 3-bar reversal ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override=sub,
        ))
    elif _bull(p2) and mid_is_small and _bear(b) and _body(p2) / _rng(p2) >= 0.45 and b.close < (p2.open + p2.close) / 2.0 and p1.close > p2.close:
        sid_s = 68 if mid_is_doji else 67
        sub = "Evening Doji Star" if mid_is_doji else "Evening Star"
        out.append(_mk_det(
            sid=sid_s, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.72, start_idx=idx - 2, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": sub, "time": b.time},
            tolerances={}, explanation=f"{sub} 3-bar reversal ({b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override=sub,
        ))

    # 69. Three White Soldiers / Three Black Crows
    if _bull(p2) and _bull(p1) and _bull(b) and b.close > p1.close > p2.close and min(_body(p2) / _rng(p2), _body(p1) / _rng(p1), body / rng) >= 0.55:
        out.append(_mk_det(
            sid=69, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.74, start_idx=idx - 2, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Three White Soldiers", "time": b.time},
            tolerances={}, explanation=f"Three White Soldiers ({p2.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Three White Soldiers",
        ))
    elif _bear(p2) and _bear(p1) and _bear(b) and b.close < p1.close < p2.close and min(_body(p2) / _rng(p2), _body(p1) / _rng(p1), body / rng) >= 0.55:
        out.append(_mk_det(
            sid=69, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.74, start_idx=idx - 2, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Three Black Crows", "time": b.time},
            tolerances={}, explanation=f"Three Black Crows ({p2.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Three Black Crows",
        ))

    # 70. Three Inside Up / Three Inside Down
    if _bear(p2) and _bull(p1) and p1.open >= p2.close and p1.close <= p2.open and _bull(b) and b.close > p2.open:
        out.append(_mk_det(
            sid=70, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.70, start_idx=idx - 2, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Three Inside Up", "time": b.time},
            tolerances={}, explanation=f"Three Inside Up ({p2.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Three Inside Up",
        ))
    elif _bull(p2) and _bear(p1) and p1.open <= p2.close and p1.close >= p2.open and _bear(b) and b.close < p2.open:
        out.append(_mk_det(
            sid=70, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.70, start_idx=idx - 2, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Three Inside Down", "time": b.time},
            tolerances={}, explanation=f"Three Inside Down ({p2.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Three Inside Down",
        ))

    # 31/32 & 71. Rising Three Methods / Falling Three Methods (canonicalized preserving source IDs [31,71] / [32,71])
    b0 = bars[-5]
    mid3 = bars[-4:-1]
    if _bull(b0) and _body(b0) / _rng(b0) >= 0.55 and all(m.high <= b0.high and m.low >= b0.low for m in mid3) and _bull(b) and b.close > b0.close:
        out.append(_mk_det(
            sid=31, extra_sids=[71], cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.72, start_idx=idx - 4, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Rising Three Methods", "time": b.time},
            tolerances={}, explanation=f"Rising Three Methods (source IDs 31 & 71 canonicalized; {b0.time}–{b.time}; CONTEXT_ONLY).",
            name_override="Rising Three Methods",
        ))
    elif _bear(b0) and _body(b0) / _rng(b0) >= 0.55 and all(m.high <= b0.high and m.low >= b0.low for m in mid3) and _bear(b) and b.close < b0.close:
        out.append(_mk_det(
            sid=32, extra_sids=[71], cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BEARISH",
            quality_score=0.72, start_idx=idx - 4, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Falling Three Methods", "time": b.time},
            tolerances={}, explanation=f"Falling Three Methods (source IDs 32 & 71 canonicalized; {b0.time}–{b.time}; risk context only).",
            name_override="Falling Three Methods",
        ))

    # 72. Mat Hold / Tasuki Gap
    if not p1.corp_action_flag and _bull(p2) and _bull(p1) and p1.open > p2.close and _bear(b) and b.open > p1.open and b.close < p1.open and b.close > p2.close:
        out.append(_mk_det(
            sid=72, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.66, start_idx=idx - 2, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Upside Tasuki Gap", "time": b.time},
            tolerances={}, explanation=f"Upside Tasuki Gap ({p2.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Upside Tasuki Gap",
        ))
    elif _bull(b0) and mid3[0].open > b0.close and all(m.low > b0.open for m in mid3) and _bull(b) and b.close > max(m.high for m in mid3):
        out.append(_mk_det(
            sid=72, cat_by_id=cat_by_id, timeframe=timeframe, bars=bars, state="CONFIRMED", direction="BULLISH",
            quality_score=0.68, start_idx=idx - 4, end_idx=idx, detected_idx=idx, confirmed_idx=idx,
            trigger=None, invalidation=None, target=None, pivots=[],
            overlay={"type": "candlestick", "subtype": "Mat Hold", "time": b.time},
            tolerances={}, explanation=f"Mat Hold 5-bar continuation ({b0.time}–{b.time}) — CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.",
            name_override="Mat Hold",
        ))

    return out


def _cluster_overlapping_detections(
    detections: list[PatternDetectionResult],
    symbol: str,
    *,
    ignore_terminal_for_primary: bool = False,
) -> list[PatternDetectionResult]:
    """P1 Pivot-overlap clustering: collapse same-TF formations sharing >=75% defining pivots into 1 primary + aliases.

    Primary priority inside each cluster:
    1. Active state (FORMING/CONFIRMED) over terminal (FAILED/EXPIRED/TARGET_HIT)
    2. Named geometry (reversal/continuation > harmonic > named structure) over generic structure (HH/HL, LH/LL)
    3. Confirmed over Forming
    4. Higher quality_score, then deterministic pattern_id
    """
    if len(detections) <= 1:
        for d in detections:
            d.is_primary_in_cluster = True
        return detections

    # Distinct structures that must NEVER be falsely aliased into each other even on overlapping bars
    _FORBIDDEN_ALIAS_PAIRS = {
        frozenset({"compression_coil", "inside_bar"}),
        frozenset({"compression_coil", "outside_bar"}),
        frozenset({"v_bottom", "double_bottom_w"}),
        frozenset({"inverted_v_top", "double_top_m"}),
    }

    def _pivot_sig_set(d: PatternDetectionResult) -> set[tuple[str, str]]:
        return {
            (str(p.get("time", ""))[:16], str(p.get("kind", "")).upper())
            for p in (d.pivots or [])
            if p.get("time")
        }

    def _specificity_rank(d: PatternDetectionResult) -> int:
        if d.pattern_id in GENERIC_STRUCTURE_IDS:
            return 1
        return FAMILY_SPECIFICITY_RANK.get(d.pattern_family, 2)

    def _should_cluster(a: PatternDetectionResult, b: PatternDetectionResult) -> bool:
        if a.timeframe != b.timeframe:
            return False
        # Candlesticks only cluster with candlesticks on the same bar
        if (a.pattern_family == "candlestick") != (b.pattern_family == "candlestick"):
            return False
        if frozenset({a.pattern_id, b.pattern_id}) in _FORBIDDEN_ALIAS_PAIRS:
            return False
        if a.pattern_family == "candlestick":
            if a.direction != b.direction and a.direction != "NEUTRAL" and b.direction != "NEUTRAL":
                return False
            return a.end_idx == b.end_idx

        # Non-candlestick: require pivot overlap >= 75% when both have >=2 defining pivots
        pa = _pivot_sig_set(a)
        pb = _pivot_sig_set(b)
        if len(pa) >= 2 and len(pb) >= 2:
            shared = len(pa & pb)
            denom = min(len(pa), len(pb))
            if (shared / denom) >= PIVOT_CLUSTER_OVERLAP_MIN:
                # Only cluster compatible directions (same direction or neutral)
                if a.direction == b.direction or a.direction == "NEUTRAL" or b.direction == "NEUTRAL":
                    return True
            return False

        # Fallback for bar-based structures without pivots (only if identical family & high bar overlap)
        if a.pattern_family == b.pattern_family and (
            a.direction == b.direction or a.direction == "NEUTRAL" or b.direction == "NEUTRAL"
        ):
            inter = max(0, min(a.end_idx, b.end_idx) - max(a.start_idx, b.start_idx) + 1)
            union = max(1, max(a.end_idx, b.end_idx) - min(a.start_idx, b.start_idx) + 1)
            if (inter / union) >= PIVOT_CLUSTER_OVERLAP_MIN:
                return True
        return False

    # Union-Find for order-independent clustering
    n_det = len(detections)
    parent = list(range(n_det))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(x: int, y: int) -> None:
        rx, ry = _find(x), _find(y)
        if rx != ry:
            parent[ry] = rx

    for i in range(n_det):
        for j in range(i + 1, n_det):
            if _should_cluster(detections[i], detections[j]):
                _union(i, j)

    groups: dict[int, list[PatternDetectionResult]] = {}
    for i, det in enumerate(detections):
        groups.setdefault(_find(i), []).append(det)

    def _primary_sort_key(x: PatternDetectionResult) -> tuple[Any, ...]:
        is_active = 0 if (ignore_terminal_for_primary or x.state in ACTIVE_PATTERN_STATES) else 1
        spec = -_specificity_rank(x)
        is_conf = 0 if (x.confirmed_at is not None if ignore_terminal_for_primary else x.state == "CONFIRMED") else 1
        return (is_active, spec, is_conf, -x.quality_score, x.pattern_id)

    out: list[PatternDetectionResult] = []
    for cl in groups.values():
        cl.sort(key=_primary_sort_key)
        primary = cl[0]
        cid = hashlib.sha256(
            f"{symbol}:{primary.timeframe}:{primary.pattern_id}:{primary.formation_ended_at}".encode()
        ).hexdigest()[:16]
        alias_names = [d.pattern_name for d in cl[1:]]
        primary.overlap_cluster_id = cid
        primary.is_primary_in_cluster = True
        primary.aliases = alias_names
        if alias_names:
            primary.explanation += f" [Overlapping structure on shared pivots: {', '.join(alias_names)} — counted once as primary.]"
        out.append(primary)
        for sec in cl[1:]:
            sec.overlap_cluster_id = cid
            sec.is_primary_in_cluster = False
            sec.aliases = [primary.pattern_name]
            out.append(sec)
    return out


def compute_stock_net_read(
    *,
    symbol: str,
    detections: list[PatternDetectionResult],
    latest_close: float | None = None,
) -> dict[str, Any]:
    """Deterministic P1 Net Read computed strictly from ACTIVE (FORMING/CONFIRMED) primary patterns.

    Weighting: timeframe (1M > 1W > 1D > 1H > 15M), then status (CONFIRMED > FORMING),
    then freshness, then quality. Bearish patterns contribute risk warnings only (never shorts).
    Informational only — zero effect on 100-point production scoring.
    """
    active_primaries = [
        d for d in detections
        if d.is_primary_in_cluster and d.state in ACTIVE_PATTERN_STATES
    ]
    directional = [
        d for d in active_primaries
        if d.pattern_family != "candlestick" and d.direction in {"BULLISH", "BEARISH"}
    ]
    neutral_active = [
        d for d in active_primaries
        if d.pattern_family != "candlestick" and d.direction == "NEUTRAL"
    ]
    candlestick_ctx = [d for d in active_primaries if d.pattern_family == "candlestick"]

    def _weight(d: PatternDetectionResult) -> float:
        tf_rank = TIMEFRAME_PRIORITY.get(d.timeframe.upper(), 1)
        state_mult = 2.0 if d.state == "CONFIRMED" else 1.0
        # Freshness bonus: newly confirmed or recent formations score higher than older ones
        age_penalty = 0.0
        if d.end_idx >= 0 and d.detected_idx >= d.end_idx:
            age_penalty = min(0.35, 0.02 * (d.detected_idx - d.end_idx))
        fresh_mult = max(0.50, 1.0 - age_penalty)
        qual_mult = max(0.25, float(d.quality_score or 0.5))
        return round((tf_rank ** 2) * state_mult * fresh_mult * qual_mult, 3)

    scored = sorted(
        [(d, _weight(d)) for d in directional],
        key=lambda pair: (-pair[1], -TIMEFRAME_PRIORITY.get(pair[0].timeframe, 0), pair[0].pattern_id),
    )
    bulls = [(d, w) for d, w in scored if d.direction == "BULLISH"]
    bears = [(d, w) for d, w in scored if d.direction == "BEARISH"]
    bull_wt = round(sum(w for _, w in bulls), 3)
    bear_wt = round(sum(w for _, w in bears), 3)
    tot_wt = bull_wt + bear_wt

    resolved_conflicts: list[dict[str, Any]] = []
    if not scored:
        bias = "NEUTRAL"
        headline = (
            f"No active directional patterns ({len(neutral_active)} neutral structure(s), "
            f"{len(candlestick_ctx)} context-only candlestick(s))."
        )
    elif bulls and not bears:
        bias = "BULLISH"
        top_b = bulls[0][0]
        headline = f"Bullish alignment led by [{top_b.timeframe}] {top_b.pattern_name} ({top_b.state})."
    elif bears and not bulls:
        bias = "BEARISH"
        top_r = bears[0][0]
        headline = f"Bearish risk warning led by [{top_r.timeframe}] {top_r.pattern_name} ({top_r.state}; long-only caution, never short)."
    else:
        # Both bullish and bearish active primaries present — resolve deterministically!
        top_b, wb = bulls[0]
        top_r, wr = bears[0]
        dom_ratio = max(bull_wt, bear_wt) / max(tot_wt, 1e-6)
        same_top_tf_and_state = (top_b.timeframe == top_r.timeframe) and (top_b.state == top_r.state)
        if same_top_tf_and_state or dom_ratio < 0.65:
            bias = "MIXED"
            headline = (
                f"Mixed/conflicting read: [{top_b.timeframe}] {top_b.pattern_name} (BULLISH {top_b.state}) "
                f"vs [{top_r.timeframe}] {top_r.pattern_name} (BEARISH RISK WARN {top_r.state})."
            )
            resolved_conflicts.append({
                "winner": f"[{top_b.timeframe}] {top_b.pattern_name} ({top_b.state})" if wb >= wr else f"[{top_r.timeframe}] {top_r.pattern_name} ({top_r.state})",
                "loser": f"[{top_r.timeframe}] {top_r.pattern_name} ({top_r.state})" if wb >= wr else f"[{top_b.timeframe}] {top_b.pattern_name} ({top_b.state})",
                "status": "UNRESOLVED_MIXED",
                "reason": (
                    f"Comparable weight on {top_b.timeframe}/{top_r.timeframe} "
                    f"(bull wt {bull_wt:.1f} vs bear risk wt {bear_wt:.1f}) — await resolution beyond key levels."
                ),
            })
        elif bull_wt > bear_wt:
            bias = "BULLISH"
            headline = f"Net Bullish: [{top_b.timeframe}] {top_b.pattern_name} ({top_b.state}) outweighs lower-priority bearish warning."
            for rd, rwt in bears[:3]:
                why_parts: list[str] = []
                if TIMEFRAME_PRIORITY.get(top_b.timeframe, 0) > TIMEFRAME_PRIORITY.get(rd.timeframe, 0):
                    why_parts.append(f"higher timeframe ({top_b.timeframe} > {rd.timeframe})")
                if top_b.state == "CONFIRMED" and rd.state != "CONFIRMED":
                    why_parts.append("confirmed > forming")
                if not why_parts:
                    why_parts.append(f"higher aggregate weight ({bull_wt:.1f} vs {bear_wt:.1f})")
                resolved_conflicts.append({
                    "winner": f"[{top_b.timeframe}] {top_b.pattern_name} ({top_b.state}, BULLISH)",
                    "loser": f"[{rd.timeframe}] {rd.pattern_name} ({rd.state}, BEARISH RISK WARN)",
                    "status": "RESOLVED",
                    "reason": "; ".join(why_parts),
                })
        else:
            bias = "BEARISH"
            headline = f"Net Bearish Risk Warning: [{top_r.timeframe}] {top_r.pattern_name} ({top_r.state}) outweighs lower-priority bullish setup (long-only caution)."
            for bd, bwt in bulls[:3]:
                why_parts = []
                if TIMEFRAME_PRIORITY.get(top_r.timeframe, 0) > TIMEFRAME_PRIORITY.get(bd.timeframe, 0):
                    why_parts.append(f"higher timeframe ({top_r.timeframe} > {bd.timeframe})")
                if top_r.state == "CONFIRMED" and bd.state != "CONFIRMED":
                    why_parts.append("confirmed > forming")
                if not why_parts:
                    why_parts.append(f"higher aggregate weight ({bear_wt:.1f} vs {bull_wt:.1f})")
                resolved_conflicts.append({
                    "winner": f"[{top_r.timeframe}] {top_r.pattern_name} ({top_r.state}, BEARISH RISK WARN)",
                    "loser": f"[{bd.timeframe}] {bd.pattern_name} ({bd.state}, BULLISH)",
                    "status": "RESOLVED",
                    "reason": "; ".join(why_parts),
                })

    # Key Levels (up to 3): nearest confirmed/forming trigger above, nearest invalidation below, nearest risk-clear/support level
    key_levels: list[dict[str, Any]] = []
    ref_px = latest_close
    if ref_px is not None and ref_px > 0:
        trgs_above = [
            (d.trigger_level, d)
            for d in active_primaries
            if d.pattern_family != "candlestick" and d.trigger_level is not None and d.trigger_level >= ref_px * 0.995
        ]
        if trgs_above:
            trgs_above.sort(key=lambda x: (x[0] - ref_px, 0 if x[1].state == "CONFIRMED" else 1))
            lvl, src = trgs_above[0]
            key_levels.append({
                "kind": "TRIGGER_ABOVE",
                "label": f"Trigger ({src.timeframe} {src.pattern_name})",
                "price": round(float(lvl), 2),
                "distance_pct": round((lvl / ref_px - 1.0) * 100.0, 2),
            })
        else:
            # If price already broke above all triggers, show nearest confirmed breakout support below
            conf_trgs_below = [
                (d.trigger_level, d)
                for d, _ in bulls
                if d.state == "CONFIRMED" and d.trigger_level is not None and d.trigger_level < ref_px
            ]
            if conf_trgs_below:
                conf_trgs_below.sort(key=lambda x: ref_px - x[0])
                lvl, src = conf_trgs_below[0]
                key_levels.append({
                    "kind": "BREAKOUT_SUPPORT",
                    "label": f"Confirmed Trigger Held ({src.timeframe} {src.pattern_name})",
                    "price": round(float(lvl), 2),
                    "distance_pct": round((lvl / ref_px - 1.0) * 100.0, 2),
                })

        invs_below = [
            (d.invalidation_level, d)
            for d in active_primaries
            if d.pattern_family != "candlestick"
            and d.direction in {"BULLISH", "NEUTRAL"}
            and d.invalidation_level is not None
            and d.invalidation_level <= ref_px
        ]
        if invs_below:
            invs_below.sort(key=lambda x: ref_px - x[0])
            lvl, src = invs_below[0]
            key_levels.append({
                "kind": "INVALIDATION_BELOW",
                "label": f"Invalidation ({src.timeframe} {src.pattern_name})",
                "price": round(float(lvl), 2),
                "distance_pct": round((lvl / ref_px - 1.0) * 100.0, 2),
            })

        bear_invs_above = [
            (d.invalidation_level, d)
            for d, _ in bears
            if d.invalidation_level is not None and d.invalidation_level >= ref_px
        ]
        if bear_invs_above and len(key_levels) < 3:
            bear_invs_above.sort(key=lambda x: x[0] - ref_px)
            lvl, src = bear_invs_above[0]
            key_levels.append({
                "kind": "BEAR_RISK_INVALIDATION",
                "label": f"Clears Bearish Warn ({src.timeframe} {src.pattern_name})",
                "price": round(float(lvl), 2),
                "distance_pct": round((lvl / ref_px - 1.0) * 100.0, 2),
            })
        elif bears and len(key_levels) < 3:
            bear_trgs = [
                (d.trigger_level, d)
                for d, _ in bears
                if d.trigger_level is not None and d.trigger_level <= ref_px
            ]
            if bear_trgs:
                bear_trgs.sort(key=lambda x: ref_px - x[0])
                lvl, src = bear_trgs[0]
                key_levels.append({
                    "kind": "BEAR_BREAKDOWN_TRIGGER",
                    "label": f"Bearish Risk Level ({src.timeframe} {src.pattern_name})",
                    "price": round(float(lvl), 2),
                    "distance_pct": round((lvl / ref_px - 1.0) * 100.0, 2),
                })

    # What flips it
    if bias == "BULLISH" and bulls:
        top_b = bulls[0][0]
        inv_b = top_b.invalidation_level
        if inv_b is not None:
            what_flips = f"{top_b.timeframe} close below ₹{inv_b:.2f} invalidates {top_b.pattern_name} and flips Net Read away from BULLISH."
        else:
            what_flips = f"Loss of {top_b.timeframe} {top_b.pattern_name} structure flips Net Read to NEUTRAL."
    elif bias == "BEARISH" and bears:
        top_r = bears[0][0]
        inv_r = top_r.invalidation_level
        if inv_r is not None:
            what_flips = f"{top_r.timeframe} close above ₹{inv_r:.2f} invalidates {top_r.pattern_name} bearish risk warning."
        else:
            what_flips = f"Reclaiming higher-TF structure clears {top_r.timeframe} bearish risk warning."
    elif bias == "MIXED" and bulls and bears:
        top_b, top_r = bulls[0][0], bears[0][0]
        b_inv = f"₹{top_b.invalidation_level:.2f}" if top_b.invalidation_level else "bullish invalidation"
        r_inv = f"₹{top_r.invalidation_level:.2f}" if top_r.invalidation_level else "bearish invalidation"
        what_flips = f"Close above {r_inv} resolves conflict BULLISH; close below {b_inv} resolves conflict BEARISH (risk warn)."
    else:
        if neutral_active and neutral_active[0].trigger_level and neutral_active[0].invalidation_level:
            na = neutral_active[0]
            what_flips = f"Close above ₹{na.trigger_level:.2f} breaks {na.timeframe} {na.pattern_name} BULLISH; close below ₹{na.invalidation_level:.2f} triggers BEARISH risk warning."
        else:
            what_flips = "No active directional structure — await a confirmed breakout or base formation."

    return {
        "symbol": symbol.upper(),
        "bias": bias,
        "headline": headline,
        "latest_close": round(float(latest_close), 2) if latest_close is not None else None,
        "bullish_weight": bull_wt,
        "bearish_risk_weight": bear_wt,
        "active_primary_count": len(active_primaries),
        "active_directional_count": len(directional),
        "active_neutral_count": len(neutral_active),
        "active_candlestick_context_count": len(candlestick_ctx),
        "key_levels": key_levels[:3],
        "what_flips_it": what_flips,
        "resolved_conflicts": resolved_conflicts,
        "policy_note": "Informational only — zero effect on 100-point score; bearish items are long-only risk warnings.",
    }


_CAT_CACHE: dict[int, dict[str, Any]] | None = None


def _get_cat_map() -> dict[int, dict[str, Any]]:
    global _CAT_CACHE
    if _CAT_CACHE is None:
        entries, _ = load_pattern_catalogue_72()
        _CAT_CACHE = {e["source_pattern_id"]: e for e in entries}
    return _CAT_CACHE


def detect_monthly_chart_patterns(
    *,
    symbol: str,
    daily_bars: list[Bar],
    as_of_date: date | None = None,
) -> tuple[list[PatternDetectionResult], dict[str, Any]]:
    """Run P4 1M (monthly) detection for the chart-pattern family ONLY using deep daily history.

    Strictly restricted to `MONTHLY_ELIGIBLE_SIDS` (Cup & Handle, Rounding Bottom/Top, W/M, H&S,
    Triple Top/Bottom, Triangles, Rectangles, Channels, Wedges, Diamonds, Broadening).
    Zero candlesticks, zero harmonics, zero intraday/1-bar noise, zero ATR.
    """
    cat_by_id = _get_cat_map()
    cutoff = as_of_date.isoformat() if as_of_date else (daily_bars[-1].time[:10] if daily_bars else "9999-12-31")
    d_bars = [b for b in daily_bars if b.time[:10] <= cutoff]
    m_bars = resample_daily_to_monthly(d_bars)
    min_req = TF_MIN_BARS.get("1M", 14)
    if len(m_bars) < min_req:
        return [], {
            "status": "INSUFFICIENT_HISTORY" if len(m_bars) > 0 else "NOT_EVALUABLE",
            "bars_available": len(m_bars),
            "bars_required": min_req,
            "detected_count": 0,
            "active_count": 0,
            "primary_count": 0,
        }

    latest_daily_close = d_bars[-1].close if d_bars else m_bars[-1].close
    pivots = extract_confirmed_pivots(m_bars, pct_threshold=TF_PIVOT_PCT["1M"], right_confirm=2)
    raw_dets = _detect_reversals_and_continuations(m_bars, pivots, "1M", cat_by_id)
    dets = [
        d for d in raw_dets
        if d.source_pattern_ids and d.source_pattern_ids[0] in MONTHLY_ELIGIBLE_SIDS
    ]
    dets = [
        evaluate_detection_lifecycle(
            det,
            m_bars,
            as_of_date=as_of_date,
            latest_daily_close=latest_daily_close,
            trading_sessions_after_last_bar=0,
        )
        for det in dets
    ]
    dets = _cluster_overlapping_detections(dets, symbol)
    active_m = [d for d in dets if d.state in ACTIVE_PATTERN_STATES]
    status = {
        "status": "DETECTED" if active_m else ("HISTORICAL_ONLY" if dets else "NOT_PRESENT"),
        "bars_available": len(m_bars),
        "bars_required": min_req,
        "confirmed_pivots": len(pivots),
        "detected_count": len(dets),
        "active_count": len(active_m),
        "primary_count": sum(1 for d in active_m if d.is_primary_in_cluster),
        "latest_bar_at": m_bars[-1].time,
        "earliest_bar_at": m_bars[0].time,
        "lag_sessions": 0,
    }
    return dets, status


def analyze_stock_multi_timeframe_patterns(
    *,
    symbol: str,
    daily_bars: list[Bar],
    bars_15m: list[Bar] | None = None,
    deep_daily_bars_for_1m: list[Bar] | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Run all applicable deterministic detectors across 1M (if deep history provided), 1W, 1D, 1H, and 15M for one stock."""
    cat_by_id = _get_cat_map()
    cutoff = as_of_date.isoformat() if as_of_date else (daily_bars[-1].time[:10] if daily_bars else "9999-12-31")
    d_bars = [b for b in daily_bars if b.time[:10] <= cutoff]
    w_bars = resample_daily_to_weekly(d_bars, drop_incomplete_last=False)
    m15_bars = [b for b in (bars_15m or []) if b.time[:10] <= cutoff]
    h1_bars = resample_15m_to_1h(m15_bars)

    tf_bars: dict[str, list[Bar]] = {
        "1W": w_bars,
        "1D": d_bars,
        "1H": h1_bars,
        "15M": m15_bars,
    }

    timeframe_status: dict[str, dict[str, Any]] = {}
    all_detections: list[PatternDetectionResult] = []
    latest_daily_close = d_bars[-1].close if d_bars else None
    latest_daily_date = d_bars[-1].time[:10] if d_bars else None
    latest_15m_ts = m15_bars[-1].time if m15_bars else None
    latest_1h_ts = h1_bars[-1].time if h1_bars else None
    intraday_lag_sessions: int | None = None
    if d_bars and m15_bars:
        intraday_lag_sessions = sum(1 for db_bar in d_bars if db_bar.time[:10] > m15_bars[-1].time[:10])
    elif d_bars:
        intraday_lag_sessions = len(d_bars)

    intraday_is_stale = bool((intraday_lag_sessions is not None and intraday_lag_sessions > 0) or (d_bars and not m15_bars))
    intraday_warning = (
        f"Intraday 15M/1H bars stop at {latest_15m_ts[:16] if latest_15m_ts else 'N/A'} "
        f"({intraday_lag_sessions} NSE session(s) behind daily close {latest_daily_date}). "
        f"Stale intraday detections auto-expired; refresh 15M ingestion to restore live intraday setups."
        if intraday_is_stale
        else None
    )
    intraday_freshness = {
        "latest_15m_bar_at": latest_15m_ts,
        "latest_1h_bar_at": latest_1h_ts,
        "latest_daily_bar_date": latest_daily_date,
        "lag_sessions": intraday_lag_sessions,
        "is_stale": intraday_is_stale,
        "warning": intraday_warning,
    }

    if deep_daily_bars_for_1m:
        m_dets, m_status = detect_monthly_chart_patterns(
            symbol=symbol,
            daily_bars=deep_daily_bars_for_1m,
            as_of_date=as_of_date,
        )
        timeframe_status["1M"] = m_status
        all_detections.extend(m_dets)

    for tf in ("1W", "1D", "1H", "15M"):
        bars = tf_bars[tf]
        min_req = TF_MIN_BARS[tf]
        if len(bars) < min_req:
            timeframe_status[tf] = {
                "status": "INSUFFICIENT_HISTORY" if len(bars) > 0 else "NOT_EVALUABLE",
                "bars_available": len(bars),
                "bars_required": min_req,
                "detected_count": 0,
            }
            continue

        sessions_after = sum(1 for db_bar in d_bars if db_bar.time[:10] > bars[-1].time[:10]) if d_bars else 0
        pivots = extract_confirmed_pivots(bars, pct_threshold=TF_PIVOT_PCT[tf], right_confirm=2)
        dets: list[PatternDetectionResult] = []
        dets.extend(_detect_reversals_and_continuations(bars, pivots, tf, cat_by_id))
        dets.extend(_detect_price_structures(bars, pivots, tf, cat_by_id))
        dets.extend(_detect_harmonics(bars, pivots, tf, cat_by_id))
        dets.extend(_detect_candlesticks(bars, tf, cat_by_id))
        # P0 Lifecycle state machine evaluation (bar-by-bar, zero look-ahead)
        dets = [
            evaluate_detection_lifecycle(
                det,
                bars,
                as_of_date=as_of_date,
                latest_daily_close=latest_daily_close,
                trading_sessions_after_last_bar=sessions_after,
            )
            for det in dets
        ]
        dets = _cluster_overlapping_detections(dets, symbol)

        all_detections.extend(dets)
        active_tf = [d for d in dets if d.state in ACTIVE_PATTERN_STATES]
        timeframe_status[tf] = {
            "status": "DETECTED" if active_tf else ("HISTORICAL_ONLY" if dets else "NOT_PRESENT"),
            "bars_available": len(bars),
            "bars_required": min_req,
            "confirmed_pivots": len(pivots),
            "detected_count": len(dets),
            "active_count": len(active_tf),
            "primary_count": sum(1 for d in active_tf if d.is_primary_in_cluster),
            "latest_bar_at": bars[-1].time,
            "lag_sessions": sessions_after,
        }

    # Determine overall coverage & next timeframe to inspect (ACTIVE primaries only!)
    daily_st = timeframe_status["1D"]["status"]
    active_primary_dets = [d for d in all_detections if d.is_primary_in_cluster and d.state in ACTIVE_PATTERN_STATES]
    if daily_st in {"NOT_EVALUABLE", "INSUFFICIENT_HISTORY"}:
        coverage = daily_st
    elif active_primary_dets:
        coverage = "DETECTED"
    else:
        coverage = "NOT_PRESENT"

    # Family-capped non-double-counted summary + bearish conflict flag (ACTIVE primaries only)
    bull_daily = [d for d in active_primary_dets if d.timeframe == "1D" and d.direction == "BULLISH" and d.pattern_family != "candlestick"]
    bear_higher = [d for d in active_primary_dets if d.timeframe in {"1W", "1D"} and d.direction == "BEARISH" and d.pattern_family != "candlestick"]
    if bear_higher and bull_daily:
        alignment = "TIMEFRAME_OR_DIRECTION_CONFLICT"
        next_tf = "1D (Resolve higher-timeframe bearish warning before any long setup)"
    elif any(d.state == "CONFIRMED" for d in bull_daily):
        alignment = "BULLISH_DAILY_CONFIRMED"
        next_tf = "15M (Verify next-session 09:15–09:30 ORH + VWAP + STOD_RVOL)"
    elif bull_daily:
        alignment = "BULLISH_DAILY_FORMING"
        next_tf = "1H (Monitor boundary break; do NOT enter on pullback)"
    elif bear_higher:
        alignment = "BEARISH_RISK_CONTEXT"
        next_tf = "1D (Bearish risk warning active — no long setup)"
    else:
        alignment = "NEUTRAL_NO_ACTIVE_SETUP"
        next_tf = "1D (Await structural base or breakout)"

    net_read = compute_stock_net_read(
        symbol=symbol,
        detections=all_detections,
        latest_close=latest_daily_close,
    )

    return {
        "symbol": symbol,
        "as_of_date": cutoff,
        "algo_version": PATTERN_EVENT_INTEL_VERSION,
        "coverage_status": coverage,
        "timeframe_status": timeframe_status,
        "intraday_freshness": intraday_freshness,
        "net_read": net_read,
        "timeframe_alignment": alignment,
        "next_timeframe_to_inspect": next_tf,
        "policy_enforced": {
            "atr_method": "DISABLED_BY_POLICY",
            "pullback_method": "DISABLED_BY_POLICY",
            "support_resistance": "CONTEXT_ONLY",
            "candlestick_patterns": "CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY",
            "bearish_patterns": "RISK_WARNING_ONLY (LONG_ONLY)",
        },
        "detections": all_detections,
    }


def simulate_pattern_trade(
    *,
    direction: str,
    bars: list[Bar],
    conf_idx: int,
    invalidation_level: float | None,
    measured_target: float | None,
    timeframe: str,
) -> dict[str, Any] | None:
    """Zero-lookahead trade simulation starting strictly at bars[conf_idx + 1].open.

    - Stop = invalidation_level (if valid side of entry).
    - Target = measured_target (if valid side of entry).
    - Time-stop by timeframe: 15M = EOD same session; 1H = 2 sessions; 1D = 5 sessions; 1W = 10 sessions (2 bars).
    - Conservative stop-first tie-break if both stop and target touch in the same bar.
    """
    entry_idx = conf_idx + 1
    if entry_idx >= len(bars):
        return None
    entry_bar = bars[entry_idx]
    entry_px = float(entry_bar.open)
    if entry_px <= 0:
        return None

    tf = timeframe.upper()
    entry_day = entry_bar.time[:10]

    # Build slice of bars up to the timeframe-specific time-stop
    fut_bars: list[Bar] = []
    if tf == "15M":
        for b in bars[entry_idx:]:
            if b.time[:10] != entry_day:
                break
            fut_bars.append(b)
    elif tf == "1H":
        seen_days: list[str] = []
        for b in bars[entry_idx:]:
            d_s = b.time[:10]
            if not seen_days or seen_days[-1] != d_s:
                if len(seen_days) >= TIME_STOP_SESSIONS.get("1H", 2):
                    break
                seen_days.append(d_s)
            fut_bars.append(b)
    elif tf == "1W":
        # 10 NSE trading sessions = 2 weekly bars
        fut_bars = bars[entry_idx : min(len(bars), entry_idx + 2)]
    elif tf == "1M":
        fut_bars = bars[entry_idx : min(len(bars), entry_idx + 1)]
    else:
        # 1D: 5 NSE trading sessions
        fut_bars = bars[entry_idx : min(len(bars), entry_idx + TIME_STOP_SESSIONS.get("1D", 5))]

    if not fut_bars:
        return None

    is_bear = direction.upper() == "BEARISH"
    stop_px: float | None = None
    target_px: float | None = None
    if invalidation_level is not None:
        if (not is_bear and invalidation_level < entry_px) or (is_bear and invalidation_level > entry_px):
            stop_px = float(invalidation_level)
    if measured_target is not None:
        if (not is_bear and measured_target > entry_px) or (is_bear and measured_target < entry_px):
            target_px = float(measured_target)

    exit_px = float(fut_bars[-1].close)
    exit_date_str = fut_bars[-1].time[:10]
    exit_reason = "TIME_STOP"
    target_before_stop: bool | None = None
    bars_held = 0
    max_hi = entry_px
    min_lo = entry_px

    for b in fut_bars:
        bars_held += 1
        max_hi = max(max_hi, float(b.high))
        min_lo = min(min_lo, float(b.low))
        if not is_bear:
            if stop_px is not None and b.open <= stop_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = float(b.open), b.time[:10], "STOP", False
                break
            if stop_px is not None and b.low <= stop_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = stop_px, b.time[:10], "STOP", False
                break
            if target_px is not None and b.open >= target_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = float(b.open), b.time[:10], "TARGET", True
                break
            if target_px is not None and b.high >= target_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = target_px, b.time[:10], "TARGET", True
                break
        else:
            if stop_px is not None and b.open >= stop_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = float(b.open), b.time[:10], "STOP", False
                break
            if stop_px is not None and b.high >= stop_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = stop_px, b.time[:10], "STOP", False
                break
            if target_px is not None and b.open <= target_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = float(b.open), b.time[:10], "TARGET", True
                break
            if target_px is not None and b.low <= target_px:
                exit_px, exit_date_str, exit_reason, target_before_stop = target_px, b.time[:10], "TARGET", True
                break

    trade_ret_pct = round((exit_px / entry_px - 1.0) * 100.0, 2)
    if not is_bear:
        mfe_pct = round((max_hi / entry_px - 1.0) * 100.0, 2)
        mae_pct = round((min_lo / entry_px - 1.0) * 100.0, 2)
    else:
        # For bearish risk warning, favorable move is downside drop, adverse move is rally up
        mfe_pct = round((entry_px - min_lo) / entry_px * 100.0, 2)
        mae_pct = round((entry_px - max_hi) / entry_px * 100.0, 2)

    r_mult: float | None = None
    if stop_px is not None:
        risk = abs(entry_px - stop_px)
        if risk >= TICK_SIZE_INR:
            pnl = (entry_px - exit_px) if is_bear else (exit_px - entry_px)
            r_mult = round(pnl / risk, 3)

    return {
        "confirmed_date": date.fromisoformat(bars[conf_idx].time[:10]),
        "entry_date": date.fromisoformat(entry_day),
        "entry_price": round(entry_px, 2),
        "exit_date": date.fromisoformat(exit_date_str),
        "exit_price": round(exit_px, 2),
        "exit_reason": exit_reason,
        "trade_return_pct": trade_ret_pct,
        "r_multiple": r_mult,
        "mfe_trade_pct": mfe_pct,
        "mae_trade_pct": mae_pct,
        "target_before_stop": target_before_stop,
        "time_stop_bars": bars_held,
    }


def evaluate_historical_pattern_outcomes(
    *,
    symbol: str,
    instrument_id: str | None,
    daily_bars: list[Bar],
    bars_15m: list[Bar] | None = None,
    step_sessions: int = 12,
    timeframes: tuple[str, ...] = ("1D", "1W", "1H", "15M"),
) -> list[dict[str, Any]]:
    """Back-log historical confirmed pattern trades across 1W/1D/1H/15M with zero-lookahead next-bar-open entry.

    Retains 1D/3D/5D reference returns alongside trade-level return, R-multiple, MFE, MAE & target-before-stop.
    """
    cat_by_id = _get_cat_map()
    outcomes: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    # Build date->index map on daily_bars for 5D reference return column across all timeframes
    d_idx_by_date = {b.time[:10]: i for i, b in enumerate(daily_bars)}

    def _ref_5d_metrics(entry_day_iso: str) -> tuple[float | None, float | None, float | None, float | None, float | None]:
        idx_d = d_idx_by_date.get(entry_day_iso)
        if idx_d is None or idx_d + 5 >= len(daily_bars):
            return None, None, None, None, None
        ep = float(daily_bars[idx_d].open)
        if ep <= 0:
            return None, None, None, None, None
        fut5 = daily_bars[idx_d : idx_d + 5]
        r1 = round((fut5[0].close / ep - 1.0) * 100.0, 2)
        r3 = round((fut5[2].close / ep - 1.0) * 100.0, 2)
        r5 = round((fut5[4].close / ep - 1.0) * 100.0, 2)
        mfe5 = round((max(x.high for x in fut5) / ep - 1.0) * 100.0, 2)
        mae5 = round((min(x.low for x in fut5) / ep - 1.0) * 100.0, 2)
        return r1, r3, r5, mfe5, mae5

    w_bars = resample_daily_to_weekly(daily_bars, drop_incomplete_last=False) if "1W" in timeframes else []
    m15_bars = list(bars_15m or []) if ("15M" in timeframes or "1H" in timeframes) else []
    h1_bars = resample_15m_to_1h(m15_bars) if "1H" in timeframes else []

    tf_configs: list[tuple[str, list[Bar], int, int]] = [
        ("1D", daily_bars, 45, max(1, step_sessions)),
        ("1W", w_bars, 22, 1),
        ("1H", h1_bars, 35, 10),
        ("15M", m15_bars, 40, 25),
    ]

    for tf, bars, min_start, step in tf_configs:
        if tf not in timeframes or len(bars) < min_start + 3:
            continue
        n_b = len(bars)
        end_limit = n_b - (5 if tf == "1D" else 2)
        for end_i in range(min_start, end_limit, step):
            # Strict point-in-time causal window: ZERO bars > end_i ever exist in `sub`!
            win_start = max(0, end_i - 80)
            sub = bars[win_start : end_i + 1]
            cur_time = sub[-1].time
            pivs = extract_confirmed_pivots(sub, pct_threshold=TF_PIVOT_PCT[tf], right_confirm=2)
            dets = _detect_reversals_and_continuations(sub, pivs, tf, cat_by_id)
            dets.extend(_detect_price_structures(sub, pivs, tf, cat_by_id))
            dets.extend(_detect_harmonics(sub, pivs, tf, cat_by_id))
            dets = [evaluate_detection_lifecycle(d, sub) for d in dets]
            # IRONCLAD ZERO-LOOKAHEAD / ZERO-SURVIVORSHIP RULE:
            # Accept ONLY patterns whose confirmation occurred strictly ON `cur_time` (bars[end_i])!
            # No future bar after confirmation has been seen, so future failure/reversals CANNOT bias inclusion!
            dets = [
                d for d in _cluster_overlapping_detections(dets, symbol)
                if d.is_primary_in_cluster and d.state == "CONFIRMED" and d.confirmed_at == cur_time
            ]
            for d in dets:
                det_d_str = cur_time[:10]
                key = (tf, d.pattern_id, det_d_str)
                if key in seen:
                    continue
                sim = simulate_pattern_trade(
                    direction=d.direction,
                    bars=bars,
                    conf_idx=end_i,
                    invalidation_level=d.invalidation_level,
                    measured_target=d.measured_target,
                    timeframe=tf,
                )
                if sim is None:
                    continue
                seen.add(key)
                r1, r3, r5, mfe5, mae5 = _ref_5d_metrics(sim["entry_date"].isoformat())
                outcomes.append({
                    "instrument_id": instrument_id,
                    "symbol": symbol,
                    "timeframe": tf,
                    "pattern_id": d.pattern_id,
                    "direction": d.direction,
                    "detected_date": date.fromisoformat(det_d_str),
                    "entry_ref_price": sim["entry_price"],
                    "trigger_level": d.trigger_level,
                    "invalidation_level": d.invalidation_level,
                    "measured_target": d.measured_target,
                    "ret_1d_pct": r1,
                    "ret_3d_pct": r3,
                    "ret_5d_pct": r5 if r5 is not None else sim["trade_return_pct"],
                    "mfe_5d_pct": mfe5 if mfe5 is not None else sim["mfe_trade_pct"],
                    "mae_5d_pct": mae5 if mae5 is not None else sim["mae_trade_pct"],
                    "target_before_stop": sim["target_before_stop"],
                    "confirmed_date": sim["confirmed_date"],
                    "entry_date": sim["entry_date"],
                    "entry_price": sim["entry_price"],
                    "exit_date": sim["exit_date"],
                    "exit_price": sim["exit_price"],
                    "exit_reason": sim["exit_reason"],
                    "trade_return_pct": sim["trade_return_pct"],
                    "r_multiple": sim["r_multiple"],
                    "mfe_trade_pct": sim["mfe_trade_pct"],
                    "mae_trade_pct": sim["mae_trade_pct"],
                    "time_stop_bars": sim["time_stop_bars"],
                    "outcome_status": "COMPLETE",
                })
    return outcomes
