"""Phase 5 Opening Range, Session VWAP, Same-Time Relative Volume & Intraday Entry Trigger Engine (Sections 3 & 4).

Non-negotiable rules:
- Opening range strictly 09:15:00–09:29:59 IST completed bars only (NEVER partial/future bars!).
- `entry_trigger = max(ORH + tick_size, breakout_level + tick_size)` (exact Decimal).
- Trigger requires a SUBSEQUENT completed 15-minute bar strictly after 09:30 IST and ending `<= 14:30 IST`.
- `bar.close >= entry_trigger` (intrabar spike above trigger with close below is NOT a trigger!).
- Price > session VWAP at decision timestamp (NO future/EOD VWAP!).
- `STOD_RVOL >= 1.20`: cumulative volume from open through `t` divided by median of prior 20 valid sessions
  strictly EXCLUDING today (requires `>= 15` valid prior observations; else `INSUFFICIENT_STOD_HISTORY` / UNKNOWN!).
- Post-trigger executable fill hierarchy:
  1. `POST_TRIGGER_TRADE_OR_TICK` -> 2. `POST_TRIGGER_1M_BAR` -> 3. `NEXT_15M_OPEN_APPROX`.
  NEVER fill at trigger-bar high/close without a later executable observation!
- No-chase checks evaluated on `simulated_fill_price`: `<= 2.00%` above breakout level AND `<= 3.00%` above prev close.
- Gap-up continuation runs through the exact same confirmation & risk gates (never bypasses!).
"""
from __future__ import annotations

import statistics
from datetime import date, datetime, time as dt_time, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.trading.config import Phase5Config
from app.trading.contracts import FillMethod, GateEvaluation, PlanStatus, sort_reason_codes_by_hierarchy
from app.trading.cost_model import CostScheduleSnapshot, apply_adverse_slippage_and_tick, q4, round_price_to_tick

IST = ZoneInfo("Asia/Kolkata")


def _to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).astimezone(IST)
    return dt.astimezone(IST)


def _dec(v: Any) -> Decimal:
    return Decimal(str(v))


def _parse_hhmm(s: str) -> dt_time:
    hh, mm = s.strip().split(":")
    return dt_time(int(hh), int(mm))


def compute_opening_range(
    *,
    session_date: date,
    bars: list[dict[str, Any]],
    tick_size: Decimal,
    cfg: Phase5Config,
) -> dict[str, Any]:
    """Compute completed 09:15–09:30 IST Opening Range High (ORH) & Low (ORL).

    Accepts either a single completed 15m bar starting at 09:15 IST OR 15 completed 1m bars
    covering 09:15..09:29 IST. Rejects partial, missing, negative-volume, or out-of-sequence bars.
    """
    open_t = _parse_hhmm(str(cfg.session.get("regular_open", "09:15")))
    orb_end_t = _parse_hhmm(str(cfg.session.get("opening_range_end", "09:30")))
    or_mins = int(cfg.session.get("opening_range_minutes", 15))

    in_window: list[dict[str, Any]] = []
    prev_start: datetime | None = None
    for b in bars:
        bs_raw = b.get("bar_start")
        bs = datetime.fromisoformat(bs_raw.replace("Z", "+00:00")) if isinstance(bs_raw, str) else bs_raw
        if not isinstance(bs, datetime):
            continue
        bs_ist = _to_ist(bs)
        if bs_ist.date() != session_date:
            continue
        if open_t <= bs_ist.time() < orb_end_t:
            if not b.get("is_complete", True):
                return {
                    "completeness_status": "INCOMPLETE",
                    "orh": None,
                    "orl": None,
                    "total_volume": 0,
                    "bar_count": 0,
                    "source_type": "PARTIAL_BAR_REJECTED",
                    "reason_code": "OPENING_RANGE_INCOMPLETE",
                    "explanation": "Opening-range bar is not yet completed; partial bars cannot define ORH/ORL.",
                }
            if prev_start is not None and bs_ist <= prev_start:
                return {
                    "completeness_status": "INVALID_SEQUENCE",
                    "orh": None,
                    "orl": None,
                    "total_volume": 0,
                    "bar_count": len(in_window),
                    "source_type": "INVALID_SEQUENCE",
                    "reason_code": "BAR_SEQUENCE_INVALID",
                    "explanation": "Duplicate or out-of-order opening-range bar timestamps detected.",
                }
            h = _dec(b["high"])
            l = _dec(b["low"])
            o = _dec(b["open"])
            c = _dec(b["close"])
            v = int(b.get("volume") or 0)
            if h < l or o <= 0 or c <= 0 or l <= 0 or h < max(o, c) or l > min(o, c) or v < 0:
                return {
                    "completeness_status": "INVALID_BAR",
                    "orh": None,
                    "orl": None,
                    "total_volume": 0,
                    "bar_count": len(in_window),
                    "source_type": "INVALID_OHLC",
                    "reason_code": "DATA_INCOMPLETE",
                    "explanation": "Invalid OHLCV invariants detected inside opening-range bar.",
                }
            prev_start = bs_ist
            in_window.append({**b, "_ist": bs_ist, "_h": h, "_l": l, "_v": v})

    if not in_window:
        return {
            "completeness_status": "INCOMPLETE",
            "orh": None,
            "orl": None,
            "total_volume": 0,
            "bar_count": 0,
            "source_type": "MISSING",
            "reason_code": "OPENING_RANGE_INCOMPLETE",
            "explanation": "No completed 09:15–09:30 IST opening-range bars available.",
        }

    interval = str(in_window[0].get("interval") or "15m").lower()
    if interval == "15m":
        if len(in_window) != 1 or in_window[0]["_ist"].time() != open_t:
            return {
                "completeness_status": "INCOMPLETE",
                "orh": None,
                "orl": None,
                "total_volume": 0,
                "bar_count": len(in_window),
                "source_type": "15M_BAR",
                "reason_code": "OPENING_RANGE_INCOMPLETE",
                "explanation": "Expected exactly one completed 09:15–09:30 IST 15m bar.",
            }
        src_type = "15M_BAR"
    elif interval == "1m":
        if len(in_window) < or_mins:
            return {
                "completeness_status": "INCOMPLETE",
                "orh": None,
                "orl": None,
                "total_volume": 0,
                "bar_count": len(in_window),
                "source_type": "1M_AGGREGATED",
                "reason_code": "OPENING_RANGE_INCOMPLETE",
                "explanation": f"Expected {or_mins} completed 1m bars for opening range, got {len(in_window)}.",
            }
        src_type = "1M_AGGREGATED"
    else:
        src_type = interval.upper()

    orh = max(b["_h"] for b in in_window)
    orl = min(b["_l"] for b in in_window)
    tot_vol = sum(b["_v"] for b in in_window)
    bar_ids = [str(b.get("bar_id") or b["_ist"].isoformat()) for b in in_window]

    return {
        "completeness_status": "COMPLETE",
        "orh": q4(orh),
        "orl": q4(orl),
        "total_volume": tot_vol,
        "bar_count": len(in_window),
        "source_type": src_type,
        "tick_size": tick_size,
        "constituent_bar_ids": bar_ids,
        "reason_code": None,
        "explanation": f"Completed 09:15–09:30 IST opening range ({src_type}): ORH=₹{q4(orh)}, ORL=₹{q4(orl)}.",
    }


def compute_session_vwap(
    *,
    session_date: date,
    decision_time: datetime,
    bars_up_to_decision: list[dict[str, Any]],
    trade_ticks_up_to_decision: list[dict[str, Any]] | None = None,
    open_time_ist: dt_time = dt_time(9, 15),
) -> dict[str, Any]:
    """Compute session VWAP strictly reset at 09:15 IST using ONLY observations timestamped `<= decision_time`.

    Prefers trade/tick-weighted VWAP (`TRADE_OR_TICK_WEIGHTED`); otherwise bar approximation
    (`VWAP_APPROX_15M` / `VWAP_APPROX_1M`) explicitly labelled as approximation!
    """
    dec_ist = _to_ist(decision_time)

    # 1. Preferred: Trade/tick-weighted VWAP (strictly <= decision_time!)
    if trade_ticks_up_to_decision:
        cum_pv = Decimal("0")
        cum_v = 0
        latest_ts: datetime | None = None
        for t in trade_ticks_up_to_decision:
            ts_raw = t.get("timestamp")
            ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00")) if isinstance(ts_raw, str) else ts_raw
            if not isinstance(ts, datetime):
                continue
            ts_ist = _to_ist(ts)
            if ts_ist.date() != session_date or ts_ist.time() < open_time_ist:
                continue
            if ts_ist > dec_ist:
                # Strictly forbid future/post-decision ticks!
                continue
            vol = int(t.get("volume") or t.get("quantity") or 0)
            px = _dec(t["price"])
            if vol > 0 and px > 0:
                cum_pv += px * Decimal(vol)
                cum_v += vol
                if latest_ts is None or ts_ist > latest_ts:
                    latest_ts = ts_ist
        if cum_v > 0 and latest_ts is not None:
            return {
                "status": "AVAILABLE",
                "vwap": q4(cum_pv / Decimal(cum_v)),
                "provenance": "TRADE_OR_TICK_WEIGHTED",
                "vwap_timestamp": latest_ts.isoformat(),
                "volume_used": cum_v,
            }

    # 2. Fallback: Bar typical-price approximation (strictly bar_end <= decision_time!)
    cum_pv = Decimal("0")
    cum_v = 0
    latest_ts = None
    interval_seen: str | None = None
    for b in bars_up_to_decision:
        be_raw = b.get("bar_end") or b.get("bar_start")
        be = datetime.fromisoformat(be_raw.replace("Z", "+00:00")) if isinstance(be_raw, str) else be_raw
        if not isinstance(be, datetime):
            continue
        be_ist = _to_ist(be)
        if be_ist.date() != session_date or be_ist.time() < open_time_ist:
            continue
        if be_ist > dec_ist:
            # Strictly refuse future or EOD bars!
            continue
        vol = int(b.get("volume") or 0)
        if vol <= 0:
            continue
        tp = (_dec(b["high"]) + _dec(b["low"]) + _dec(b["close"])) / Decimal("3")
        cum_pv += tp * Decimal(vol)
        cum_v += vol
        if latest_ts is None or be_ist > latest_ts:
            latest_ts = be_ist
        interval_seen = str(b.get("interval") or "15m").upper()

    if cum_v <= 0 or latest_ts is None:
        return {
            "status": "UNKNOWN",
            "vwap": None,
            "provenance": "VWAP_UNKNOWN",
            "vwap_timestamp": None,
            "volume_used": 0,
        }

    return {
        "status": "AVAILABLE",
        "vwap": q4(cum_pv / Decimal(cum_v)),
        "provenance": f"VWAP_APPROX_{interval_seen or '15M'}",
        "vwap_timestamp": latest_ts.isoformat(),
        "volume_used": cum_v,
    }


def compute_stod_rvol(
    *,
    current_session_date: date,
    current_cumulative_volume: int,
    prior_same_slot_observations: list[dict[str, Any]],
    cfg: Phase5Config,
) -> dict[str, Any]:
    """Compute cumulative Same-Time-Of-Day Relative Volume (STOD_RVOL) strictly excluding today's session.

    Formula: `current_session_volume_from_open_through_t / median(previous_20_sessions_volume_from_open_through_t)`
    Requires `>= 15` valid prior observations; otherwise returns `UNKNOWN` / `INSUFFICIENT_STOD_HISTORY`.
    """
    st_cfg = cfg.entry.get("same_time_relative_volume") or {}
    lookback = int(st_cfg.get("lookback_sessions", 20))
    min_obs = int(st_cfg.get("minimum_valid_observations", 15))
    min_ratio = _dec(st_cfg.get("minimum_ratio", "1.20"))

    # Strictly filter out current session, invalid/zero volumes, and special/incomplete sessions!
    valid_vols: list[int] = []
    for obs in sorted(
        prior_same_slot_observations,
        key=lambda x: str(x.get("session_date") or ""),
        reverse=True,
    ):
        sd_raw = obs.get("session_date")
        sd = date.fromisoformat(str(sd_raw)[:10]) if isinstance(sd_raw, str) else sd_raw
        if sd is None or sd >= current_session_date:
            continue  # Strictly EXCLUDE current & any future session!
        if obs.get("is_special_session") or obs.get("is_incomplete"):
            continue
        v = int(obs.get("cumulative_volume") or 0)
        if v <= 0:
            continue
        valid_vols.append(v)
        if len(valid_vols) >= lookback:
            break

    if len(valid_vols) < min_obs:
        return {
            "status": "UNKNOWN",
            "stod_rvol": None,
            "baseline_median": None,
            "sample_count": len(valid_vols),
            "threshold": min_ratio,
            "passed": False,
            "reason_code": "INSUFFICIENT_STOD_HISTORY",
            "explanation": f"Only {len(valid_vols)} valid prior same-slot observations (minimum {min_obs} required).",
        }

    med = _dec(statistics.median(valid_vols))
    if med <= Decimal("0") or current_cumulative_volume < 0:
        return {
            "status": "UNKNOWN",
            "stod_rvol": None,
            "baseline_median": med,
            "sample_count": len(valid_vols),
            "threshold": min_ratio,
            "passed": False,
            "reason_code": "STOD_RVOL_UNKNOWN",
            "explanation": "Invalid STOD_RVOL baseline or observed volume.",
        }

    ratio = q4(Decimal(int(current_cumulative_volume)) / med)
    passed = ratio >= min_ratio
    return {
        "status": "AVAILABLE",
        "stod_rvol": ratio,
        "baseline_median": q4(med),
        "sample_count": len(valid_vols),
        "threshold": min_ratio,
        "passed": passed,
        "reason_code": None if passed else "STOD_RVOL_BELOW_THRESHOLD",
        "explanation": (
            f"Cumulative STOD_RVOL {ratio:.2f}x ({current_cumulative_volume:,} vs {int(med):,} {len(valid_vols)}-session median) "
            f"{'>=' if passed else '<'} {min_ratio:.2f}x."
        ),
    }


def resolve_post_trigger_fill(
    *,
    trigger_decision_time: datetime,
    post_trigger_tick: dict[str, Any] | None,
    post_trigger_1m_bar: dict[str, Any] | None,
    next_15m_bar: dict[str, Any] | None,
    tick_size: Decimal,
    schedule: CostScheduleSnapshot,
    slippage_multiplier: Decimal = Decimal("1.0"),
    force_fill_source: str | None = None,
) -> dict[str, Any]:
    """Resolve simulated entry fill strictly from a POST-TRIGGER observation (Section 4.2).

    Hierarchy:
    1. `POST_TRIGGER_TRADE_OR_TICK` (observed strictly after `trigger_decision_time`)
    2. `POST_TRIGGER_1M_BAR` (bar_start >= `trigger_decision_time`, conservative open price)
    3. `NEXT_15M_OPEN_APPROX` (next 15m bar open after trigger close, explicitly labelled!)
    NEVER fills at trigger-bar high/close without a later executable observation!
    """
    dec_ist = _to_ist(trigger_decision_time)

    def _valid_after(ts_raw: Any, *, allow_equal_bar_start: bool = False) -> datetime | None:
        if ts_raw is None:
            return None
        ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00")) if isinstance(ts_raw, str) else ts_raw
        if not isinstance(ts, datetime):
            return None
        ts_ist = _to_ist(ts)
        if allow_equal_bar_start:
            return ts_ist if ts_ist >= dec_ist else None
        return ts_ist if ts_ist > dec_ist else None

    chosen_ref: Decimal | None = None
    chosen_ts: datetime | None = None
    chosen_method: str | None = None
    chosen_label: str | None = None
    obs_id: str = ""

    # 1. Tick / trade quote strictly after decision time
    if force_fill_source in (None, FillMethod.POST_TRIGGER_TRADE_OR_TICK.value) and post_trigger_tick:
        ts = _valid_after(post_trigger_tick.get("timestamp"), allow_equal_bar_start=False)
        px_val = post_trigger_tick.get("ask") or post_trigger_tick.get("price")
        if ts is not None and px_val is not None and _dec(px_val) > 0:
            chosen_ref = _dec(px_val)
            chosen_ts = ts
            chosen_method = FillMethod.POST_TRIGGER_TRADE_OR_TICK.value
            chosen_label = "POST_TRIGGER_TICK_EXACT"
            obs_id = str(post_trigger_tick.get("tick_id") or ts.isoformat())

    # 2. Next 1m bar starting at or after trigger close
    if chosen_ref is None and force_fill_source in (None, FillMethod.POST_TRIGGER_1M_BAR.value) and post_trigger_1m_bar:
        ts = _valid_after(post_trigger_1m_bar.get("bar_start"), allow_equal_bar_start=True)
        px_val = post_trigger_1m_bar.get("open")
        if ts is not None and px_val is not None and _dec(px_val) > 0:
            chosen_ref = _dec(px_val)
            chosen_ts = ts
            chosen_method = FillMethod.POST_TRIGGER_1M_BAR.value
            chosen_label = "POST_TRIGGER_1M_OPEN"
            obs_id = str(post_trigger_1m_bar.get("bar_id") or ts.isoformat())

    # 3. Next 15m bar open after trigger close (explicit NEXT_15M_OPEN_APPROX label!)
    if chosen_ref is None and force_fill_source in (None, FillMethod.NEXT_15M_OPEN_APPROX.value) and next_15m_bar:
        ts = _valid_after(next_15m_bar.get("bar_start"), allow_equal_bar_start=True)
        px_val = next_15m_bar.get("open")
        if ts is not None and px_val is not None and _dec(px_val) > 0:
            chosen_ref = _dec(px_val)
            chosen_ts = ts
            chosen_method = FillMethod.NEXT_15M_OPEN_APPROX.value
            chosen_label = "NEXT_15M_OPEN_APPROX"
            obs_id = str(next_15m_bar.get("bar_id") or ts.isoformat())

    if chosen_ref is None or chosen_ts is None or chosen_method is None:
        return {
            "executable": False,
            "reason_code": "PAPER_FILL_NOT_EXECUTABLE",
            "explanation": "No valid post-trigger tick, 1m bar, or next 15m open exists after trigger close; trigger-bar close/high is never assumed fillable.",
        }

    slip = apply_adverse_slippage_and_tick(
        chosen_ref,
        side="BUY",
        tick_size=tick_size,
        schedule=schedule,
        slippage_multiplier=slippage_multiplier,
    )
    return {
        "executable": True,
        "paper_fill_reference": slip["reference_price"],
        "slippage_per_share": slip["effective_slippage_per_share"],
        "tick_rounding_delta": slip["tick_rounding_delta"],
        "simulated_fill_price": slip["fill_price"],
        "simulated_fill_timestamp": chosen_ts,
        "fill_method": chosen_method,
        "fill_quality_label": chosen_label,
        "observation_source_id": obs_id,
    }


def evaluate_intraday_trigger_bar(
    *,
    session_date: date,
    breakout_level: Decimal,
    prior_close: Decimal,
    tick_size: Decimal,
    opening_range: dict[str, Any],
    trigger_bar: dict[str, Any],
    session_bars_up_to_trigger: list[dict[str, Any]],
    prior_same_slot_volumes: list[dict[str, Any]],
    post_trigger_tick: dict[str, Any] | None,
    post_trigger_1m_bar: dict[str, Any] | None,
    next_15m_bar: dict[str, Any] | None,
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    trade_ticks_up_to_trigger: list[dict[str, Any]] | None = None,
    quote_spread_pct: Decimal | None = None,
    max_spread_pct: Decimal = Decimal("0.20"),
    is_upper_circuit_or_halted: bool = False,
    market_regime: str = "RISK_ON",
    slippage_multiplier: Decimal = Decimal("1.0"),
    force_fill_source: str | None = None,
) -> dict[str, Any]:
    """Evaluate ALL entry confirmation, VWAP, STOD_RVOL, no-chase & post-trigger fill rules on one 15m bar.

    Never short-circuits: records EVERY pass and fail gate in `gates` and orders reasons by Section 2.4 hierarchy.
    """
    gates: list[GateEvaluation] = []
    reasons: list[str] = []

    orb_end_t = _parse_hhmm(str(cfg.session.get("opening_range_end", "09:30")))
    cutoff_t = _parse_hhmm(str(cfg.session.get("entry_cutoff", "14:30")))
    nc_cfg = cfg.entry.get("no_chase") or {}
    max_above_bk = _dec(nc_cfg.get("max_pct_above_breakout_reference", "2.00"))
    max_gap_pct = _dec(nc_cfg.get("max_gap_from_previous_close_pct", "3.00"))

    # 0. Market regime & circuit/band guard
    if str(market_regime).upper() in {"RISK_OFF", "WEAK_MARKET"}:
        reasons.append("MARKET_RISK_OFF")
        gates.append(GateEvaluation("TRIG-000", "BLOCK", "BLOCK", "MARKET_RISK_OFF", market_regime, "RISK_ON|NEUTRAL", "regime", f"Market regime {market_regime} blocks new long entries."))
    else:
        gates.append(GateEvaluation("TRIG-000", "PASS", "INFO", None, market_regime, "PERMITTED", "regime", f"Market regime {market_regime} permits long trigger evaluation."))

    if is_upper_circuit_or_halted:
        reasons.append("NO_TRADE_PRICE_BAND")
        gates.append(GateEvaluation("TRIG-001", "BLOCK", "BLOCK", "NO_TRADE_PRICE_BAND", True, False, "flag", "Security at upper circuit or halted; entry blocked."))

    # 1. Opening range completeness
    if opening_range.get("completeness_status") != "COMPLETE" or opening_range.get("orh") is None:
        rc = opening_range.get("reason_code") or "OPENING_RANGE_INCOMPLETE"
        reasons.append(rc)
        gates.append(GateEvaluation("TRIG-002", "UNKNOWN", "UNKNOWN", rc, opening_range.get("completeness_status"), "COMPLETE", "status", opening_range.get("explanation", "Opening range incomplete.")))
        return {
            "triggered": False,
            "recommended_plan_status": PlanStatus.NO_TRADE_DATA.value,
            "entry_trigger": None,
            "vwap": None,
            "stod_rvol": None,
            "fill": None,
            "gates": [g.to_dict() for g in gates],
            "reason_codes": sort_reason_codes_by_hierarchy(reasons),
        }

    orh = _dec(opening_range["orh"])
    entry_trigger = round_price_to_tick(max(orh + tick_size, breakout_level + tick_size), tick_size, direction="UP")

    # 2. Trigger bar completion, subsequent-after-ORB & 14:30 IST cutoff
    bs_raw = trigger_bar["bar_start"]
    be_raw = trigger_bar["bar_end"]
    bs = _to_ist(datetime.fromisoformat(bs_raw.replace("Z", "+00:00")) if isinstance(bs_raw, str) else bs_raw)
    be = _to_ist(datetime.fromisoformat(be_raw.replace("Z", "+00:00")) if isinstance(be_raw, str) else be_raw)

    bar_complete = bool(trigger_bar.get("is_complete", True))
    if not bar_complete:
        reasons.append("TRIGGER_BAR_NOT_CLOSED")
        gates.append(GateEvaluation("TRIG-003", "FAIL", "BLOCK", "TRIGGER_BAR_NOT_CLOSED", False, True, "bool", "Trigger bar has not completed yet; partial bar cannot trigger."))
    elif bs.time() < orb_end_t:
        reasons.append("OPENING_RANGE_INCOMPLETE")
        gates.append(GateEvaluation("TRIG-003", "FAIL", "BLOCK", "OPENING_RANGE_INCOMPLETE", bs.strftime("%H:%M"), ">=09:30", "IST", "Cannot trigger inside the 09:15–09:30 opening range."))
    elif be.time() > cutoff_t:
        reasons.append("ENTRY_CUTOFF_PASSED")
        gates.append(GateEvaluation("TRIG-003", "FAIL", "BLOCK", "ENTRY_CUTOFF_PASSED", be.strftime("%H:%M"), f"<={cutoff_t.strftime('%H:%M')}", "IST", f"Trigger bar end {be.strftime('%H:%M')} IST is past 14:30 IST entry cutoff."))
    else:
        gates.append(GateEvaluation("TRIG-003", "PASS", "INFO", None, be.strftime("%H:%M"), f"09:30..{cutoff_t.strftime('%H:%M')}", "IST", f"Completed subsequent 15m bar ended at {be.strftime('%H:%M')} IST."))

    bar_close = _dec(trigger_bar["close"])
    bar_high = _dec(trigger_bar["high"])

    # 3. Trigger price break check (`bar.close >= entry_trigger`, NEVER intrabar high alone!)
    if bar_close < breakout_level:
        reasons.append("BREAKOUT_LEVEL_NOT_BROKEN")
        gates.append(GateEvaluation("TRIG-004", "FAIL", "FAIL", "BREAKOUT_LEVEL_NOT_BROKEN", float(bar_close), float(breakout_level), "INR", f"Bar close ₹{bar_close} is below daily breakout reference ₹{breakout_level}."))
    elif bar_close < entry_trigger:
        reasons.append("ORH_NOT_BROKEN")
        extra = " (intrabar high touched trigger, but bar closed below)" if bar_high >= entry_trigger else ""
        gates.append(GateEvaluation("TRIG-004", "FAIL", "FAIL", "ORH_NOT_BROKEN", float(bar_close), float(entry_trigger), "INR", f"Completed 15m bar close ₹{bar_close} < entry trigger ₹{entry_trigger}{extra}."))
    else:
        gates.append(GateEvaluation("TRIG-004", "PASS", "INFO", None, float(bar_close), float(entry_trigger), "INR", f"Completed 15m bar close ₹{bar_close} >= entry trigger ₹{entry_trigger}."))

    # 4. Session VWAP confirmation (strictly <= decision timestamp!)
    vwap_res = compute_session_vwap(
        session_date=session_date,
        decision_time=be,
        bars_up_to_decision=session_bars_up_to_trigger,
        trade_ticks_up_to_decision=trade_ticks_up_to_trigger,
    )
    if vwap_res["status"] != "AVAILABLE" or vwap_res["vwap"] is None:
        reasons.append("VWAP_UNKNOWN")
        gates.append(GateEvaluation("TRIG-005", "UNKNOWN", "UNKNOWN", "VWAP_UNKNOWN", None, "AVAILABLE", "INR", "Session VWAP unavailable at trigger timestamp."))
    elif bar_close <= vwap_res["vwap"]:
        reasons.append("VWAP_CONFIRMATION_FAILED")
        gates.append(GateEvaluation("TRIG-005", "FAIL", "FAIL", "VWAP_CONFIRMATION_FAILED", float(bar_close), float(vwap_res["vwap"]), "INR", f"Trigger bar close ₹{bar_close} is not above session VWAP ₹{vwap_res['vwap']} ({vwap_res['provenance']})."))
    else:
        gates.append(GateEvaluation("TRIG-005", "PASS", "INFO", None, float(bar_close), float(vwap_res["vwap"]), "INR", f"Trigger bar close ₹{bar_close} > session VWAP ₹{vwap_res['vwap']} ({vwap_res['provenance']})."))

    # 5. Cumulative Same-Time-Of-Day Relative Volume (STOD_RVOL >= 1.20)
    cum_vol = sum(
        int(b.get("volume") or 0)
        for b in session_bars_up_to_trigger
        if _to_ist(datetime.fromisoformat(b["bar_end"].replace("Z", "+00:00")) if isinstance(b["bar_end"], str) else b["bar_end"]) <= be
    )
    stod_res = compute_stod_rvol(
        current_session_date=session_date,
        current_cumulative_volume=cum_vol,
        prior_same_slot_observations=prior_same_slot_volumes,
        cfg=cfg,
    )
    if stod_res["status"] != "AVAILABLE":
        reasons.append(stod_res["reason_code"] or "STOD_RVOL_UNKNOWN")
        gates.append(GateEvaluation("TRIG-006", "UNKNOWN", "UNKNOWN", stod_res["reason_code"], stod_res["sample_count"], 15, "sessions", stod_res["explanation"]))
    elif not stod_res["passed"]:
        reasons.append("STOD_RVOL_BELOW_THRESHOLD")
        gates.append(GateEvaluation("TRIG-006", "FAIL", "FAIL", "STOD_RVOL_BELOW_THRESHOLD", float(stod_res["stod_rvol"]), float(stod_res["threshold"]), "ratio", stod_res["explanation"]))
    else:
        gates.append(GateEvaluation("TRIG-006", "PASS", "INFO", None, float(stod_res["stod_rvol"]), float(stod_res["threshold"]), "ratio", stod_res["explanation"]))

    # 6. Quote spread check (if quote provided)
    if quote_spread_pct is not None and quote_spread_pct > max_spread_pct:
        reasons.append("NO_TRADE_LIQUIDITY")
        gates.append(GateEvaluation("TRIG-007", "FAIL", "BLOCK", "NO_TRADE_LIQUIDITY", float(quote_spread_pct), float(max_spread_pct), "percent", f"Quote spread {quote_spread_pct:.4f}% exceeds {max_spread_pct:.2f}% max."))

    # 7. Resolve post-trigger executable fill & run No-Chase checks on `simulated_fill_price`!
    fill_res = resolve_post_trigger_fill(
        trigger_decision_time=be,
        post_trigger_tick=post_trigger_tick,
        post_trigger_1m_bar=post_trigger_1m_bar,
        next_15m_bar=next_15m_bar,
        tick_size=tick_size,
        schedule=schedule,
        slippage_multiplier=slippage_multiplier,
        force_fill_source=force_fill_source,
    )

    eval_price = fill_res["simulated_fill_price"] if fill_res["executable"] else bar_close
    pct_above_bk = q4(((eval_price - breakout_level) / breakout_level) * Decimal("100")) if breakout_level > 0 else Decimal("0")
    gap_from_prev_pct = q4(((eval_price - prior_close) / prior_close) * Decimal("100")) if prior_close > 0 else Decimal("0")

    if not fill_res["executable"]:
        reasons.append("PAPER_FILL_NOT_EXECUTABLE")
        gates.append(GateEvaluation("TRIG-008", "UNKNOWN", "UNKNOWN", "PAPER_FILL_NOT_EXECUTABLE", None, "POST_TRIGGER_OBS", "fill", fill_res["explanation"]))
    else:
        # Also verify post-trigger executable fill still stays above VWAP and above breakout!
        if vwap_res["vwap"] is not None and fill_res["paper_fill_reference"] <= vwap_res["vwap"]:
            reasons.append("VWAP_CONFIRMATION_FAILED")
            gates.append(GateEvaluation("TRIG-008B", "FAIL", "FAIL", "VWAP_CONFIRMATION_FAILED", float(fill_res["paper_fill_reference"]), float(vwap_res["vwap"]), "INR", "Post-trigger executable price fell back at or below session VWAP."))
        else:
            gates.append(GateEvaluation("TRIG-008", "PASS", "INFO", None, float(fill_res["simulated_fill_price"]), fill_res["fill_method"], "INR", f"Executable fill ₹{fill_res['simulated_fill_price']} via {fill_res['fill_quality_label']}."))

    # No-chase boundaries: <= 2.00% above breakout reference AND <= 3.00% move/gap from prior close!
    no_chase_failed = False
    if pct_above_bk > max_above_bk:
        no_chase_failed = True
        reasons.append("ENTRY_TOO_FAR_ABOVE_BREAKOUT")
        reasons.append("SKIP_NO_CHASE")
        gates.append(GateEvaluation("TRIG-009", "FAIL", "BLOCK", "ENTRY_TOO_FAR_ABOVE_BREAKOUT", float(pct_above_bk), float(max_above_bk), "percent", f"Expected executable entry ₹{eval_price} is +{pct_above_bk:.2f}% above breakout ₹{breakout_level} (max {max_above_bk:.2f}%)."))
    else:
        gates.append(GateEvaluation("TRIG-009", "PASS", "INFO", None, float(pct_above_bk), float(max_above_bk), "percent", f"Breakout chase distance +{pct_above_bk:.2f}% <= {max_above_bk:.2f}%."))

    if gap_from_prev_pct > max_gap_pct:
        no_chase_failed = True
        reasons.append("GAP_ABOVE_MAX")
        reasons.append("SKIP_NO_CHASE")
        gates.append(GateEvaluation("TRIG-010", "FAIL", "BLOCK", "GAP_ABOVE_MAX", float(gap_from_prev_pct), float(max_gap_pct), "percent", f"Move/gap from previous close ₹{prior_close} is +{gap_from_prev_pct:.2f}% (max {max_gap_pct:.2f}%)."))
    else:
        gates.append(GateEvaluation("TRIG-010", "PASS", "INFO", None, float(gap_from_prev_pct), float(max_gap_pct), "percent", f"Move/gap from prior close +{gap_from_prev_pct:.2f}% <= {max_gap_pct:.2f}%."))

    ordered_reasons = sort_reason_codes_by_hierarchy(reasons)
    triggered = len(ordered_reasons) == 0

    if triggered:
        rec_status = PlanStatus.TRIGGER_CONFIRMED.value
    elif "MARKET_RISK_OFF" in ordered_reasons:
        rec_status = PlanStatus.CANCELLED_MARKET_RISK_OFF.value
    elif "NO_TRADE_PRICE_BAND" in ordered_reasons:
        rec_status = PlanStatus.NO_TRADE_PRICE_BAND.value
    elif "NO_TRADE_LIQUIDITY" in ordered_reasons:
        rec_status = PlanStatus.NO_TRADE_LIQUIDITY.value
    elif no_chase_failed:
        rec_status = PlanStatus.SKIP_NO_CHASE.value
    elif any(c in ordered_reasons for c in ("VWAP_UNKNOWN", "STOD_RVOL_UNKNOWN", "INSUFFICIENT_STOD_HISTORY", "PAPER_FILL_NOT_EXECUTABLE", "OPENING_RANGE_INCOMPLETE")):
        rec_status = PlanStatus.NO_TRADE_DATA.value
    elif "ENTRY_CUTOFF_PASSED" in ordered_reasons:
        rec_status = PlanStatus.EXPIRED_NO_TRIGGER.value
    else:
        rec_status = PlanStatus.WAITING_FOR_TRIGGER.value

    return {
        "triggered": triggered,
        "recommended_plan_status": rec_status,
        "entry_trigger": entry_trigger,
        "trigger_bar_close": q4(bar_close),
        "vwap": vwap_res,
        "stod_rvol": stod_res,
        "fill": fill_res,
        "pct_above_breakout": pct_above_bk,
        "gap_from_prev_close_pct": gap_from_prev_pct,
        "gates": [g.to_dict() for g in gates],
        "reason_codes": ordered_reasons,
    }
