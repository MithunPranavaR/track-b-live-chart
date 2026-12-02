"""Mechanical Entry Trigger, Structural Stop-Loss (NO ATR!), Targets, Position Sizing & Paper Trading Journal.

STRICT CONTRACTS (Section 8):
- ZERO ATR calculations or ATR-based stops/sizing.
- Structural stop derived purely from breakout invalidation & opening range:
    breakout_buffer = max(0.20% * breakout_level, 2 * tick_size)
    level_stop = breakout_level - breakout_buffer
    opening_range_stop = ORL - tick_size (when ORB is available)
    stop_price = max(level_stop, opening_range_stop)
- Permissible stop distance: 0.35% to 2.50% (reject outside bounds — NEVER arbitrarily widen!).
- Realistic reward >= 1.5R after overhead reference and effective-dated delivery transaction costs!
- Reference capital: ₹3,00,000 (configurable ₹1L–₹5L), risk per trade 0.35% (hard cap 0.50%).
- Portfolio constraints: max 3 concurrent positions, max 1.00% open portfolio risk,
  max 75% deployed / >=25% cash reserve, max 30% single position, max 1 per sector, max 5 trading sessions hold.
- PAPER TRADING ONLY — zero live broker order endpoints or calls.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import LoadedSwingConfig
from app.services.nse_swing.models import NseSwingPaperTrade, NseSwingTradePlan
from app.services.swing.cost_model import DeliveryCostModel


def _round_to_tick(price: float, tick_size: float, *, direction: str = "nearest") -> float:
    t = max(0.01, float(tick_size or 0.05))
    units = price / t
    if direction == "up":
        return round(math.ceil(units - 1e-9) * t, 4)
    if direction == "down":
        return round(math.floor(units + 1e-9) * t, 4)
    return round(round(units) * t, 4)


def solve_post_cost_targets(
    *,
    raw_entry: float,
    stop_price: float,
    qty: int,
    trade_date: date,
    tick_size: float = 0.05,
    slippage_bps: float = 10.0,
    broker_profile: str = "upstox",
    min_net_r: float = 1.5,
    t2_net_r: float = 2.0,
    next_overhead_ref: float | None = None,
    max_realistic_target_pct: float = 15.0,
    cost_model: DeliveryCostModel | None = None,
) -> dict[str, Any]:
    """Exact post-cost fixed-point target solver with resistance & realism validation.

    Guarantees:
    - Slippage and statutory/brokerage/DP charges are strictly separated (ZERO double-counting, ZERO omission).
    - Net Risk includes adverse entry slippage + adverse stop exit slippage + stop-exit statutory charges.
    - Required Gross Target `T_req` is solved iteratively (tick-aligned UP) so Net Reward / Net Risk >= min_net_r (1.5R).
    - NEVER lowers the 1.5R floor; rejects setups when `T_req` breaches next meaningful overhead resistance
      or requires an unrealistic >`max_realistic_target_pct` move for a 1-5 session NSE cash swing.
    """
    cm = cost_model or DeliveryCostModel(broker_name=str(broker_profile).upper(), default_slippage_pct=0.0)
    q = max(1, int(qty))
    slip_rate = max(0.0, float(slippage_bps)) / 10_000.0
    adj_entry = round(float(raw_entry) * (1.0 + slip_rate), 4)
    adj_stop = round(float(stop_price) * (1.0 - slip_rate), 4)
    gross_risk_per_share = float(raw_entry) - float(stop_price)
    if gross_risk_per_share <= 0 or adj_entry <= adj_stop:
        return {
            "feasible": False,
            "rejection_code": "INVALID_STOP_GEOMETRY",
            "target_1": float(raw_entry),
            "target_2": float(raw_entry),
            "gross_r": 0.0,
            "realistic_r": 0.0,
            "net_r_at_t1": 0.0,
            "net_risk_inr": 0.0,
            "gross_risk_inr": 0.0,
            "required_move_pct": 0.0,
            "estimated_costs": 0.0,
            "estimated_slippage_inr": 0.0,
            "target_reason": "Stop price is not strictly below entry price.",
            "tgt_rt": cm.compute_trade_costs(q, adj_entry, adj_entry, entry_date=trade_date, exit_date=trade_date),
        }

    stop_rt = cm.compute_trade_costs(q, adj_entry, adj_stop, entry_date=trade_date, exit_date=trade_date)
    gross_risk_inr = gross_risk_per_share * q
    net_risk_inr = (adj_entry - adj_stop) * q + stop_rt.total_costs
    net_risk_per_share = net_risk_inr / q

    def _solve_for_multiple(target_mult: float) -> tuple[float, float, Any, float]:
        # Initial analytical seed accounting for entry/exit slip + stop costs
        t_guess = _round_to_tick(
            (adj_entry + target_mult * net_risk_per_share + stop_rt.total_costs / q) / max(1.0 - slip_rate, 0.5),
            tick_size,
            direction="up",
        )
        t_guess = max(t_guess, _round_to_tick(raw_entry + tick_size, tick_size, direction="up"))
        rt_obj = cm.compute_trade_costs(q, adj_entry, round(t_guess * (1.0 - slip_rate), 4), entry_date=trade_date, exit_date=trade_date)
        net_r_val = 0.0
        slip_tot = 0.0
        for _ in range(10):
            adj_t = round(t_guess * (1.0 - slip_rate), 4)
            rt_obj = cm.compute_trade_costs(q, adj_entry, adj_t, entry_date=trade_date, exit_date=trade_date)
            net_rew = (adj_t - adj_entry) * q - rt_obj.total_costs
            net_r_val = net_rew / max(net_risk_inr, 1e-6)
            slip_tot = ((adj_entry - raw_entry) + (t_guess - adj_t)) * q
            if net_r_val >= target_mult:
                break
            shortfall = (target_mult * net_risk_inr) - net_rew
            step_px = max(tick_size, shortfall / max(q * (1.0 - slip_rate), 1e-6))
            t_guess = _round_to_tick(t_guess + step_px, tick_size, direction="up")
        return t_guess, net_r_val, rt_obj, slip_tot

    req_t1, t1_net_r, t1_rt, t1_slip = _solve_for_multiple(min_net_r)
    req_t2, t2_net_r, _, _ = _solve_for_multiple(t2_net_r)
    req_move_pct = round(((req_t1 - raw_entry) / raw_entry) * 100.0, 4)

    # Validate overhead resistance & 5-session move realism (NEVER weaken min_net_r!)
    feasible = True
    rejection_code: str | None = None
    effective_target = req_t1
    achievable_net_r = t1_net_r
    achievable_rt = t1_rt
    achievable_slip = t1_slip
    target_reason = (
        f"Clear room to post-cost {min_net_r:.1f}R target ₹{req_t1:.2f} "
        f"(+{req_move_pct:.2f}%, net {t1_net_r:.2f}R; next overhead: "
        f"{f'₹{next_overhead_ref:.2f}' if next_overhead_ref else 'Open / 52W High'})."
    )

    if next_overhead_ref is not None and next_overhead_ref > raw_entry:
        usable_overhead = _round_to_tick(next_overhead_ref * (1.0 - 0.001), tick_size, direction="down")
        if req_t1 > usable_overhead:
            effective_target = max(raw_entry, usable_overhead)
            adj_ov = round(effective_target * (1.0 - slip_rate), 4)
            achievable_rt = cm.compute_trade_costs(q, adj_entry, adj_ov, entry_date=trade_date, exit_date=trade_date)
            achievable_slip = ((adj_entry - raw_entry) + (effective_target - adj_ov)) * q
            achievable_net_r = ((adj_ov - adj_entry) * q - achievable_rt.total_costs) / max(net_risk_inr, 1e-6)
            feasible = False
            rejection_code = "POST_COST_TARGET_BLOCKED_BY_RESISTANCE"
            target_reason = (
                f"Required post-cost {min_net_r:.1f}R target ₹{req_t1:.2f} exceeds overhead resistance "
                f"₹{next_overhead_ref:.2f} (usable ₹{usable_overhead:.2f} yields only {achievable_net_r:.2f}R net)."
            )

    if feasible and req_move_pct > max_realistic_target_pct:
        feasible = False
        rejection_code = "UNREALISTIC_POST_COST_TARGET_DISTANCE"
        target_reason = (
            f"Required post-cost {min_net_r:.1f}R target ₹{req_t1:.2f} requires +{req_move_pct:.2f}% move, "
            f"exceeding realistic 5-session cap {max_realistic_target_pct:.1f}%."
        )

    if feasible and achievable_net_r < min_net_r:
        feasible = False
        rejection_code = "POST_COST_NET_R_BELOW_MIN"
        target_reason = f"Achievable post-cost net reward {achievable_net_r:.2f}R is below {min_net_r:.1f}R floor."

    gross_r = round((effective_target - raw_entry) / gross_risk_per_share, 3)
    return {
        "feasible": feasible,
        "rejection_code": rejection_code,
        "target_1": round(req_t1, 2),
        "target_2": round(req_t2, 2),
        "effective_target": round(effective_target, 2),
        "gross_r": gross_r,
        "realistic_r": round(achievable_net_r, 3),
        "net_r_at_t1": round(t1_net_r, 3),
        "net_r_at_t2": round(t2_net_r, 3),
        "gross_risk_inr": round(gross_risk_inr, 2),
        "net_risk_inr": round(net_risk_inr, 2),
        "required_move_pct": req_move_pct,
        "estimated_costs": round(achievable_rt.total_costs, 2),
        "estimated_slippage_inr": round(achievable_slip, 2),
        "estimated_stop_costs": round(stop_rt.total_costs, 2),
        "target_reason": target_reason,
        "tgt_rt": achievable_rt,
        "stop_rt": stop_rt,
    }


def build_trade_plan_preview(
    *,
    symbol: str,
    features: dict[str, Any],
    cfg: LoadedSwingConfig,
    trade_date: date,
    tick_size: float = 0.05,
    primary_benchmark_id: str | None = None,
    intraday_orb_result: dict[str, Any] | None = None,
    reference_capital: float | None = None,
    risk_per_trade_pct: float | None = None,
    open_positions: list[dict[str, Any]] | None = None,
    surveillance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute structural entry/stop/targets/sizing & evaluate RISK-001..RISK-008."""
    r_cfg = cfg.raw["risk"]
    e_cfg = cfg.raw["entry"]
    bk = features.get("breakout") or {}
    last_close = float(features.get("last_close") or 0.0)
    breakout_level = bk.get("active_breakout_ref")
    breakout_type = bk.get("best_breakout_type") or "NONE"
    next_overhead = features.get("next_overhead_ref")

    capital = float(reference_capital if reference_capital is not None else r_cfg["reference_capital_inr"])
    cap_min = float(r_cfg.get("configurable_capital_min_inr", 100_000))
    cap_max = float(r_cfg.get("configurable_capital_max_inr", 500_000))
    capital = max(cap_min, min(cap_max, capital))

    risk_pct = float(risk_per_trade_pct if risk_per_trade_pct is not None else r_cfg["risk_per_trade_pct"])
    hard_max_risk_pct = float(r_cfg.get("hard_max_risk_per_trade_pct", 0.50))
    risk_pct = min(max(0.05, risk_pct), hard_max_risk_pct)

    risk_rules: list[dict[str, Any]] = []

    if not breakout_level or last_close <= 0:
        return {"valid": False, "risk_rules": [], "reason": "No breakout level or last close available."}

    # Entry trigger: if ORB available use max(ORH + tick, breakout_level + tick); else conditional EOD plan
    orb = intraday_orb_result or {}
    orh = orb.get("orb_high")
    orl = orb.get("orb_low")
    intraday_triggered = bool(orb.get("triggered"))

    if orh is not None:
        raw_trigger = max(float(orh) + tick_size, float(breakout_level) + tick_size)
    else:
        # Conditional EOD plan uses max(last_close, breakout_level) + 1 tick as reference trigger until next session ORB completes
        raw_trigger = max(last_close, float(breakout_level)) + tick_size

    entry_trigger = _round_to_tick(raw_trigger, tick_size, direction="up")
    planned_entry = entry_trigger

    # Structural Stop-Loss (ZERO ATR!)
    buf_pct = float(r_cfg.get("stop_buffer_pct", 0.20))
    buf_min_ticks = int(r_cfg.get("stop_buffer_min_ticks", 2))
    breakout_buffer = max(float(breakout_level) * (buf_pct / 100.0), buf_min_ticks * tick_size)
    level_stop = _round_to_tick(float(breakout_level) - breakout_buffer, tick_size, direction="down")

    if orl is not None:
        opening_range_stop = _round_to_tick(float(orl) - tick_size, tick_size, direction="down")
        if opening_range_stop > level_stop:
            stop_price = opening_range_stop
            stop_source = "OPENING_RANGE_INVALIDATION"
        elif opening_range_stop == level_stop:
            stop_price = level_stop
            stop_source = "BREAKOUT_AND_OPENING_RANGE_INVALIDATION"
        else:
            stop_price = level_stop
            stop_source = "BREAKOUT_LEVEL_INVALIDATION"
    else:
        stop_price = level_stop
        stop_source = "BREAKOUT_LEVEL_INVALIDATION_PRE_ORB"

    # RISK-001: stop strictly below entry
    r001_ok = stop_price < planned_entry
    risk_rules.append({
        "rule_id": "RISK-001", "severity": "REJECT", "passed": r001_ok,
        "observed_value": stop_price, "threshold": f"< {planned_entry}", "unit": "inr",
        "message": f"Structural stop ₹{stop_price:.2f} is strictly below entry ₹{planned_entry:.2f}." if r001_ok else f"Invalid stop geometry: stop ₹{stop_price:.2f} is not below entry ₹{planned_entry:.2f}.",
        "reconsider_when": "Wait for a valid breakout structure where invalidation sits strictly below entry.",
    })
    if not r001_ok:
        return {"valid": False, "stop_price": stop_price, "planned_entry": planned_entry, "risk_rules": risk_rules}

    risk_per_share_raw = planned_entry - stop_price
    stop_dist_pct = round((risk_per_share_raw / planned_entry) * 100.0, 4)

    # RISK-002 & RISK-003: permissible stop distance [0.35%, 2.50%]
    min_stop_pct = float(r_cfg.get("min_stop_distance_pct", 0.35))
    max_stop_pct = float(r_cfg.get("max_stop_distance_pct", 2.50))
    r002_ok = stop_dist_pct >= min_stop_pct
    r003_ok = stop_dist_pct <= max_stop_pct
    risk_rules.append({
        "rule_id": "RISK-002", "severity": "REJECT", "passed": r002_ok,
        "observed_value": stop_dist_pct, "threshold": f">= {min_stop_pct}%", "unit": "percent",
        "message": f"Stop distance {stop_dist_pct:.2f}% >= {min_stop_pct:.2f}% noise floor." if r002_ok else f"NO_TRADE_STOP_DISTANCE: stop distance {stop_dist_pct:.2f}% is tighter than {min_stop_pct:.2f}% minimum.",
        "reconsider_when": f"Reconsider when structural stop distance is at least {min_stop_pct:.2f}%.",
    })
    risk_rules.append({
        "rule_id": "RISK-003", "severity": "REJECT", "passed": r003_ok,
        "observed_value": stop_dist_pct, "threshold": f"<= {max_stop_pct}%", "unit": "percent",
        "message": f"Stop distance {stop_dist_pct:.2f}% <= {max_stop_pct:.2f}% risk cap." if r003_ok else f"NO_TRADE_STOP_DISTANCE: stop distance {stop_dist_pct:.2f}% exceeds {max_stop_pct:.2f}% cap (never widen stops arbitrarily).",
        "reconsider_when": f"Reconsider when a tighter base yields structural stop <= {max_stop_pct:.2f}%.",
    })

    # RISK-005: no-chase check on planned entry
    max_chase_pct = float(e_cfg.get("no_chase_max_pct_above_breakout_reference", 2.0))
    entry_ext_pct = round(((planned_entry - float(breakout_level)) / float(breakout_level)) * 100.0, 4)
    r005_ok = (entry_ext_pct <= max_chase_pct) and (orb.get("reason_code") != "RISK-005")
    risk_rules.append({
        "rule_id": "RISK-005", "severity": "REJECT", "passed": r005_ok,
        "observed_value": entry_ext_pct, "threshold": f"<= {max_chase_pct}%", "unit": "percent",
        "message": f"Entry extension {entry_ext_pct:.2f}% within no-chase limit." if r005_ok else f"SKIP_NO_CHASE: entry trigger ₹{planned_entry:.2f} is extended {entry_ext_pct:.2f}% above breakout reference ₹{breakout_level:.2f}.",
        "reconsider_when": f"Do not chase; wait for entry trigger within {max_chase_pct:.1f}% of breakout level.",
    })

    # Targets & Realistic Post-Cost Reward-to-Risk (RISK-004) — Exact Fixed-Point Post-Cost Solver
    t1_mult = float(r_cfg.get("target_1_r", 1.5))
    t2_mult = float(r_cfg.get("target_2_r", 2.0))
    min_real_r = float(r_cfg.get("minimum_realistic_reward_r", 1.5))
    max_target_move_pct = float(r_cfg.get("max_realistic_target_move_pct", 15.0))
    slippage_bps = float(r_cfg.get("slippage_bps", 10.0))
    broker_prof = str(r_cfg.get("broker_profile", "upstox")).upper()

    # Keep statutory cost model strictly zero-slippage so slippage is accounted cleanly without double-counting
    cost_model = DeliveryCostModel(broker_name=broker_prof, default_slippage_pct=0.0)
    risk_budget = round(capital * (risk_pct / 100.0), 2)
    max_pos_cap = capital * (float(r_cfg.get("max_position_capital_pct", 30.0)) / 100.0)

    # Initial approximate qty to compute realistic per-share stop-side statutory + slippage cost
    approx_qty = max(1, min(int(risk_budget / risk_per_share_raw), int(max_pos_cap / planned_entry)))
    slip_rate = slippage_bps / 10_000.0
    adj_entry_est = round(planned_entry * (1.0 + slip_rate), 4)
    adj_stop_est = round(stop_price * (1.0 - slip_rate), 4)
    stop_rt_est = cost_model.compute_trade_costs(
        approx_qty, adj_entry_est, adj_stop_est, entry_date=trade_date, exit_date=trade_date
    )
    stop_cost_per_share = ((adj_entry_est - planned_entry) + (stop_price - adj_stop_est)) + (
        stop_rt_est.total_costs / max(1, approx_qty)
    )

    # Final position sizing incorporating stop-side friction & liquidity cap
    risk_per_share_net = risk_per_share_raw + stop_cost_per_share
    qty_by_risk = int(math.floor(risk_budget / max(risk_per_share_net, 0.01)))
    qty_by_capital = int(math.floor(max_pos_cap / planned_entry))
    # Liquidity cap: never exceed 1% of 20D average daily share volume
    avg_vol = float((features.get("volume") or {}).get("prior_20d_avg_volume") or 100_000)
    qty_by_liq = max(1, int(avg_vol * 0.01))
    planned_qty = max(0, min(qty_by_risk, qty_by_capital, qty_by_liq))

    # Solve exact tick-aligned post-cost targets (>= 1.5R / 2.0R net after slippage + statutory + brokerage + DP)
    solved = solve_post_cost_targets(
        raw_entry=planned_entry,
        stop_price=stop_price,
        qty=max(1, planned_qty),
        trade_date=trade_date,
        tick_size=tick_size,
        slippage_bps=slippage_bps,
        broker_profile=broker_prof,
        min_net_r=min_real_r,
        t2_net_r=t2_mult,
        next_overhead_ref=next_overhead,
        max_realistic_target_pct=max_target_move_pct,
        cost_model=cost_model,
    )
    target_1 = solved["target_1"]
    target_2 = solved["target_2"]
    exact_rt_cost = solved["tgt_rt"]
    exact_cost_total = solved["estimated_costs"]
    exact_slippage_total = solved["estimated_slippage_inr"]
    target_reason = solved["target_reason"]
    gross_r = solved["gross_r"]
    realistic_r = solved["realistic_r"]

    r004_ok = bool(solved["feasible"]) and (realistic_r >= min_real_r) and (planned_qty >= 1)
    risk_rules.append({
        "rule_id": "RISK-004", "severity": "REJECT", "passed": r004_ok,
        "observed_value": realistic_r, "threshold": f">= {min_real_r}R", "unit": "R_multiple",
        "message": f"Realistic post-cost reward {realistic_r:.2f}R meets >= {min_real_r:.1f}R minimum (gross {gross_r:.2f}R; +{solved['required_move_pct']:.2f}% move)."
        if r004_ok else f"{solved.get('rejection_code') or 'INSUFFICIENT_REWARD_TO_RESISTANCE'}: realistic post-cost reward {realistic_r:.2f}R is below {min_real_r:.1f}R minimum ({target_reason}).",
        "reconsider_when": f"Reconsider when overhead resistance clears to provide >= {min_real_r:.1f}R net after all execution costs.",
    })

    # Portfolio Constraints: RISK-006 (max concurrent positions=3, max open portfolio risk=1.0%, cash reserve >=25%)
    open_list = open_positions or []
    max_pos = int(r_cfg.get("max_concurrent_positions", 3))
    max_port_risk_pct = float(r_cfg.get("max_open_portfolio_risk_pct", 1.00))
    min_cash_pct = float(r_cfg.get("min_cash_reserve_pct", 25.0))
    open_risk_inr = sum(float(p.get("risk_budget") or 0.0) for p in open_list)
    open_cap_used = sum(float(p.get("entry_price") or 0.0) * int(p.get("qty") or 0) for p in open_list)
    this_cap_used = round(planned_qty * planned_entry, 2)
    projected_risk_pct = round(((open_risk_inr + risk_budget) / capital) * 100.0, 3)
    cash_remaining = round(capital - open_cap_used - this_cap_used, 2)
    cash_remaining_pct = round((cash_remaining / capital) * 100.0, 2)

    r006_ok = (
        len(open_list) < max_pos
        and projected_risk_pct <= max_port_risk_pct + 1e-6
        and cash_remaining_pct >= min_cash_pct - 1e-6
    )
    risk_rules.append({
        "rule_id": "RISK-006", "severity": "BLOCK", "passed": r006_ok,
        "observed_value": f"pos={len(open_list)}/{max_pos}, risk={projected_risk_pct:.2f}%, cash={cash_remaining_pct:.1f}%",
        "threshold": f"pos<{max_pos}, risk<={max_port_risk_pct}%, cash>={min_cash_pct}%", "unit": "portfolio",
        "message": "Open portfolio risk, slot count, and 25% cash reserve satisfied." if r006_ok else f"Portfolio risk/capacity limit reached ({len(open_list)}/{max_pos} positions, projected risk {projected_risk_pct:.2f}%, cash {cash_remaining_pct:.1f}%).",
        "reconsider_when": "Reconsider after an existing position closes and frees risk budget / cash reserve.",
    })

    # RISK-007: Same-sector concentration limit (default max 1 new position per sector/peer group)
    max_same_sec = int(r_cfg.get("same_sector_new_positions_max", 1))
    same_sec_cnt = sum(1 for p in open_list if primary_benchmark_id and p.get("sector_benchmark") == primary_benchmark_id)
    r007_ok = same_sec_cnt < max_same_sec
    risk_rules.append({
        "rule_id": "RISK-007", "severity": "BLOCK", "passed": r007_ok,
        "observed_value": same_sec_cnt, "threshold": f"< {max_same_sec}", "unit": "sector_positions",
        "message": f"Sector exposure within limit ({same_sec_cnt}/{max_same_sec} in {primary_benchmark_id})." if r007_ok else f"Sector concentration cap reached ({same_sec_cnt} open position in {primary_benchmark_id}).",
        "reconsider_when": f"Reconsider once existing {primary_benchmark_id} position exits.",
    })

    # RISK-008: Circuit / tight price band warning or block
    band_pct = (surveillance or {}).get("band_pct")
    r008_ok = band_pct is None or float(band_pct) >= 5.0
    risk_rules.append({
        "rule_id": "RISK-008", "severity": "BLOCK", "passed": r008_ok,
        "observed_value": band_pct, "threshold": ">= 5.0%", "unit": "price_band_pct",
        "message": "Price band permits orderly exit." if r008_ok else f"Tight circuit band ({band_pct}%) makes stop-loss exit unreliable.",
        "reconsider_when": "Reconsider when exchange widens price band to >= 5%.",
    })

    max_hold_sessions = int(r_cfg.get("holding_period_sessions", 5))
    next_session = default_calendar.add_trading_sessions(trade_date, 1)
    max_hold_date = default_calendar.add_trading_sessions(next_session, max_hold_sessions - 1)
    expires_at = datetime.combine(next_session, time(14, 30), tzinfo=IST).astimezone(timezone.utc)

    invalidation_conditions = [
        f"Cancel plan if next session opens with gap > {e_cfg.get('no_chase_max_gap_pct', 3.0)}% from prior close.",
        f"Cancel plan if 15m trigger closes > {max_chase_pct}% above breakout reference ₹{breakout_level:.2f}.",
        f"Cancel plan if price closes back below breakout level ₹{breakout_level:.2f} or below session VWAP.",
        f"Expire untriggered plan at {e_cfg.get('entry_cutoff_ist', '14:30')} IST on {next_session.isoformat()}.",
        f"Mandatory time exit at session close on {max_hold_date.isoformat()} (max {max_hold_sessions} trading sessions).",
        "No averaging down. No widening stops. Paper trading only — no live broker orders.",
    ]

    all_ok = all(r["passed"] for r in risk_rules)
    return {
        "valid": all_ok,
        "plan_state": "ENTRY_READY" if (all_ok and intraday_triggered) else ("CONDITIONAL_EOD_PLAN" if all_ok else "REJECTED_BY_RISK"),
        "intraday_triggered": intraday_triggered,
        "breakout_type": breakout_type,
        "breakout_level": round(float(breakout_level), 2),
        "orb_high": orh,
        "orb_low": orl,
        "vwap_at_trigger": orb.get("vwap_at_trigger"),
        "entry_trigger": entry_trigger,
        "planned_entry": planned_entry,
        "stop_price": stop_price,
        "stop_source": stop_source,
        "stop_distance_inr": round(risk_per_share_raw, 2),
        "stop_distance_pct": stop_dist_pct,
        "target_1": target_1,
        "target_2": target_2,
        "next_overhead_ref": next_overhead,
        "target_reason": target_reason,
        "planned_qty": planned_qty,
        "reference_capital": capital,
        "risk_per_trade_pct": risk_pct,
        "risk_budget": risk_budget,
        "max_rupee_loss_estimate": round(solved["net_risk_inr"], 2),
        "estimated_costs": exact_cost_total,
        "estimated_slippage_inr": exact_slippage_total,
        "cost_breakdown": {
            "brokerage": round(exact_rt_cost.brokerage, 2),
            "stt": round(exact_rt_cost.stt, 2),
            "exchange_charges": round(exact_rt_cost.exchange_charges, 2),
            "ipft_charges": round(exact_rt_cost.ipft_charges, 2),
            "sebi_charges": round(exact_rt_cost.sebi_charges, 2),
            "gst": round(exact_rt_cost.gst, 2),
            "sebi_and_ipft": round(exact_rt_cost.sebi_charges + exact_rt_cost.ipft_charges, 2),
            "stamp_duty": round(exact_rt_cost.stamp_duty, 2),
            "dp_charges": round(exact_rt_cost.dp_charges, 2),
            "slippage": round(exact_slippage_total, 2),
        },
        "gross_r": gross_r,
        "realistic_r": realistic_r,
        "capital_used": this_cap_used,
        "cash_remaining": cash_remaining,
        "max_hold_date": max_hold_date.isoformat(),
        "expires_at": expires_at.isoformat(),
        "invalidation_conditions": invalidation_conditions,
        "risk_rules": risk_rules,
        "execution_mode_notice": "RESEARCH & PAPER-TRADING PLAN ONLY — NO LIVE ORDER EXECUTION.",
    }


def record_paper_entry(
    session: Session,
    plan_id: str,
    *,
    observed_fill_price: float | None = None,
    slippage_bps: float = 10.0,
    entry_date: date | None = None,
    tick_size: float = 0.05,
    broker_profile: str = "upstox",
) -> dict[str, Any]:
    """Convert an approved trade plan into a simulated paper-trading position with full execution re-validation."""
    plan = session.get(NseSwingTradePlan, plan_id)
    if plan is None:
        raise ValueError(f"Trade plan {plan_id} not found")
    if plan.plan_state not in {"CONDITIONAL_EOD_PLAN", "ENTRY_READY"}:
        raise ValueError(f"Plan {plan_id} cannot be entered in state {plan.plan_state}")

    # Duplicate fill guard
    existing_pt = session.scalar(select(NseSwingPaperTrade).where(NseSwingPaperTrade.plan_id == plan.id))
    if existing_pt is not None:
        raise ValueError(f"Duplicate paper fill prevented: plan {plan_id} already has paper trade {existing_pt.id}")

    # Portfolio concurrent-position and aggregate open-risk guard
    open_pts = session.scalars(select(NseSwingPaperTrade).where(NseSwingPaperTrade.status == "OPEN")).all()
    if len(open_pts) >= 3:
        raise ValueError("Portfolio limit reached: max 3 concurrent open paper positions")

    base_px = float(observed_fill_price if observed_fill_price is not None else plan.planned_entry)
    fill_px = round(base_px * (1.0 + slippage_bps / 10_000.0), 2)
    if fill_px <= plan.stop_price:
        raise ValueError(f"Invalid fill: entry ₹{fill_px:.2f} is at or below stop ₹{plan.stop_price:.2f}")

    stop_dist_pct = ((fill_px - plan.stop_price) / fill_px) * 100.0
    if stop_dist_pct < 0.35 or stop_dist_pct > 2.50:
        raise ValueError(f"Execution rejected: actual stop distance {stop_dist_pct:.2f}% outside [0.35%, 2.50%]")

    ed = entry_date or default_calendar.get_latest_completed_trading_day()

    # Dynamic position re-sizing at actual fill price so true net risk (incl. fixed brokerage + DP + slip)
    # NEVER exceeds plan.risk_budget by even ₹0.01!
    actual_qty = int(plan.planned_qty)
    if observed_fill_price is not None:
        cm = DeliveryCostModel(broker_name=broker_profile.upper(), default_slippage_pct=0.0)
        adj_stop = round(plan.stop_price * (1.0 - slippage_bps / 10_000.0), 4)
        est_stop_rt = cm.compute_trade_costs(max(1, actual_qty), fill_px, adj_stop, entry_date=ed, exit_date=ed)
        net_risk_per_share = (fill_px - adj_stop) + (est_stop_rt.total_costs / max(1, actual_qty))
        resized = int(math.floor(float(plan.risk_budget) / max(net_risk_per_share, 0.01)))
        actual_qty = min(actual_qty, resized)
        while actual_qty > 0:
            chk_rt = cm.compute_trade_costs(actual_qty, fill_px, adj_stop, entry_date=ed, exit_date=ed)
            chk_net_risk = (fill_px - adj_stop) * actual_qty + chk_rt.total_costs
            if chk_net_risk <= float(plan.risk_budget) + 1e-6:
                break
            actual_qty -= 1
        if actual_qty <= 0:
            raise ValueError("Execution rejected: resized quantity is 0 at observed fill price")

    # Recalculate post-cost targets from actual conditional fill price & validate >= 1.5R net
    solved = solve_post_cost_targets(
        raw_entry=base_px,
        stop_price=plan.stop_price,
        qty=actual_qty,
        trade_date=ed,
        tick_size=tick_size,
        slippage_bps=slippage_bps,
        broker_profile=broker_profile,
        min_net_r=1.5,
        t2_net_r=2.0,
    )
    if not solved["feasible"]:
        raise ValueError(f"Execution rejected ({solved['rejection_code']}): {solved['target_reason']}")

    # Aggregate portfolio open risk cap (<= 1.00% of reference capital)
    ref_cap = float(plan.reference_capital or 300_000.0)
    open_risk = sum(float(p.risk_budget or 0.0) for p in open_pts)
    if ((open_risk + solved["net_risk_inr"]) / max(ref_cap, 1.0)) * 100.0 > 1.00 + 1e-6:
        raise ValueError("Portfolio limit reached: aggregate open portfolio risk would exceed 1.00% hard cap")

    slip_inr = round((fill_px - base_px) * actual_qty, 2)

    pt = NseSwingPaperTrade(
        plan_id=plan.id,
        instrument_id=plan.instrument_id,
        symbol=plan.symbol,
        entry_date=ed,
        entry_price=fill_px,
        qty=actual_qty,
        stop_price=plan.stop_price,
        breakout_level=plan.breakout_level,
        target_1=solved["target_1"],
        target_2=solved["target_2"],
        max_hold_date=plan.max_hold_date,
        risk_budget=round(solved["net_risk_inr"], 2),
        slippage=slip_inr,
        status="OPEN",
    )
    plan.plan_state = "FILLED_PAPER"
    session.add(pt)
    session.commit()
    session.refresh(pt)
    return _serialize_paper_trade(pt)


def close_paper_trade(
    session: Session,
    paper_trade_id: str,
    *,
    exit_price: float,
    exit_reason: str = "MANUAL_PAPER_EXIT",
    exit_date: date | None = None,
    broker_profile: str = "upstox",
    slippage_bps: float = 10.0,
) -> dict[str, Any]:
    """Close an open simulated paper position with full effective-dated delivery transaction charges."""
    pt = session.get(NseSwingPaperTrade, paper_trade_id)
    if pt is None:
        raise ValueError(f"Paper trade {paper_trade_id} not found")
    if pt.status != "OPEN":
        raise ValueError(f"Paper trade {paper_trade_id} is already {pt.status}")

    adj_exit = round(float(exit_price) * (1.0 - slippage_bps / 10_000.0), 2)
    exit_slip = round((float(exit_price) - adj_exit) * pt.qty, 2)
    xd = exit_date or default_calendar.get_latest_completed_trading_day()
    cost_model = DeliveryCostModel(broker_name=broker_profile.upper(), default_slippage_pct=0.0)
    rt = cost_model.compute_trade_costs(pt.qty, pt.entry_price, adj_exit, entry_date=pt.entry_date, exit_date=xd)

    gross_pnl = round((adj_exit - pt.entry_price) * pt.qty, 2)
    net_pnl = round(gross_pnl - rt.total_costs, 2)
    hold_days = len(default_calendar.get_trading_days(pt.entry_date, xd))

    pt.exit_time = datetime.now(timezone.utc)
    pt.exit_price = adj_exit
    pt.exit_reason = exit_reason
    pt.gross_pnl = gross_pnl
    pt.net_pnl = net_pnl
    pt.slippage = round(pt.slippage + exit_slip, 2)
    pt.holding_sessions = max(1, hold_days)
    pt.fees_json = json.dumps({
        "total_costs": round(rt.total_costs, 2),
        "brokerage": round(rt.brokerage, 2),
        "stt": round(rt.stt, 2),
        "exchange_charges": round(rt.exchange_charges, 2),
        "ipft_charges": round(rt.ipft_charges, 2),
        "sebi_charges": round(rt.sebi_charges, 2),
        "gst": round(rt.gst, 2),
        "stamp_duty": round(rt.stamp_duty, 2),
        "dp_charges": round(rt.dp_charges, 2),
    })
    pt.status = "CLOSED"
    session.commit()
    return _serialize_paper_trade(pt)


def _serialize_paper_trade(pt: NseSwingPaperTrade) -> dict[str, Any]:
    return {
        "paper_trade_id": pt.id,
        "plan_id": pt.plan_id,
        "instrument_id": pt.instrument_id,
        "symbol": pt.symbol,
        "entry_time": pt.entry_time.isoformat(),
        "entry_date": pt.entry_date.isoformat(),
        "entry_price": pt.entry_price,
        "qty": pt.qty,
        "stop_price": pt.stop_price,
        "breakout_level": pt.breakout_level,
        "target_1": pt.target_1,
        "target_2": pt.target_2,
        "max_hold_date": pt.max_hold_date.isoformat(),
        "risk_budget": pt.risk_budget,
        "exit_time": pt.exit_time.isoformat() if pt.exit_time else None,
        "exit_price": pt.exit_price,
        "exit_reason": pt.exit_reason,
        "gross_pnl": pt.gross_pnl,
        "net_pnl": pt.net_pnl,
        "slippage": pt.slippage,
        "fees": json.loads(pt.fees_json or "{}"),
        "holding_sessions": pt.holding_sessions,
        "status": pt.status,
    }
