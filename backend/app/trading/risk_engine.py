"""Phase 5 Structural Stop-Loss (NO ATR), Targets, Overhead Net-R Feasibility & Position Sizing (Sections 5, 6 & 8).

Non-negotiable rules:
- ZERO ATR! Structural invalidation stop ONLY:
  `breakout_buffer = max(0.20% * breakout_level, 2 * tick_size)`
  `level_stop = breakout_level - breakout_buffer`
  `or_stop = ORL - tick_size`
  `stop_price = round_down_to_tick(max(level_stop, or_stop))`
- Stop must be strictly `< entry_price` (`NO_TRADE_STOP_INVALID`) and stop distance strictly in `[0.35%, 2.50%]`
  (`NO_TRADE_STOP_DISTANCE`). NEVER widen stop!
- `T1 = round_down_to_tick(entry + 1.5 * R)`, `T2 = round_down_to_tick(entry + 2.0 * R)`.
- Overhead resistance feasibility cap: if an overhead level sits below T1, cap realistic target at
  `overhead_level - tick_size`; require realistic **net** reward after estimated round-trip charges & slippage `>= 1.50R`!
- Exact integer sizing obeying ALL 5 caps:
  (1) Risk budget (`min(0.35%, 0.50% hard cap)` and remaining `1.00%` portfolio open risk)
  (2) 30% max per-position capital
  (3) Deployable cash preserving >= 25% cash reserve & <= 75% total deployment (including buy charges!)
  (4) <= 1.0% of 20-session median daily volume
  (5) <= 5.0% of entry-interval volume
  If `planned_qty < 1` -> `NO_TRADE_SIZE_TOO_SMALL` + exact binding cap (NEVER round up to 1!).
"""
from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR
from typing import Any

from app.trading.config import Phase5Config
from app.trading.contracts import GateEvaluation, PlanStatus, sort_reason_codes_by_hierarchy
from app.trading.cost_model import (
    CostScheduleSnapshot,
    apply_adverse_slippage_and_tick,
    calculate_order_charges,
    estimate_round_trip_cost_per_share,
    q2,
    q4,
    round_price_to_tick,
)


def _dec(v: Any) -> Decimal:
    return Decimal(str(v))


def _floor_int(v: Decimal) -> int:
    if v <= Decimal("0"):
        return 0
    return int(v.to_integral_value(rounding=ROUND_FLOOR))


def compute_structural_stop_and_targets(
    *,
    entry_price: Decimal,
    breakout_level: Decimal,
    orl: Decimal,
    tick_size: Decimal,
    overhead_resistance_price: Decimal | None,
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    reference_qty_for_cost: int = 100,
    costs_enabled: bool = True,
    slippage_multiplier: Decimal = Decimal("1.0"),
) -> dict[str, Any]:
    """Compute structural invalidation stop (NO ATR), T1/T2 targets, and overhead net-R feasibility."""
    gates: list[GateEvaluation] = []
    reasons: list[str] = []

    st_cfg = cfg.stop
    tgt_cfg = cfg.targets
    buf_pct = _dec(st_cfg.get("breakout_buffer_pct", "0.20")) / Decimal("100")
    min_ticks = Decimal(int(st_cfg.get("minimum_buffer_ticks", 2)))
    min_sd_pct = _dec(st_cfg.get("minimum_stop_distance_pct", "0.35"))
    max_sd_pct = _dec(st_cfg.get("maximum_stop_distance_pct", "2.50"))
    t1_r = _dec(tgt_cfg.get("target_1_r", "1.50"))
    t2_r = _dec(tgt_cfg.get("target_2_r", "2.00"))
    min_net_r = _dec(tgt_cfg.get("minimum_realistic_net_reward_r", "1.50"))

    # 1. Exact structural stop (Section 5.1)
    breakout_buffer = max(q4(breakout_level * buf_pct), q4(min_ticks * tick_size))
    level_stop = q4(breakout_level - breakout_buffer)
    or_stop = q4(orl - tick_size)
    raw_stop = max(level_stop, or_stop)
    stop_driver = "BREAKOUT_LEVEL_BUFFER" if level_stop >= or_stop else "OPENING_RANGE_LOW"
    stop_price = round_price_to_tick(raw_stop, tick_size, direction="DOWN")

    if stop_price >= entry_price or stop_price <= Decimal("0"):
        reasons.append("NO_TRADE_STOP_INVALID")
        gates.append(GateEvaluation("RISK-001", "FAIL", "BLOCK", "NO_TRADE_STOP_INVALID", float(stop_price), f"< {float(entry_price)}", "INR", f"Structural stop ₹{stop_price} is not strictly below entry ₹{entry_price}."))
        return {
            "valid": False,
            "recommended_plan_status": PlanStatus.NO_TRADE_STOP_DISTANCE.value,
            "breakout_buffer": breakout_buffer,
            "level_stop": level_stop,
            "or_stop": or_stop,
            "stop_price": stop_price,
            "stop_driver": stop_driver,
            "stop_distance_pct": None,
            "r_per_share": None,
            "target_1": None,
            "target_2": None,
            "realistic_net_r": None,
            "gates": [g.to_dict() for g in gates],
            "reason_codes": sort_reason_codes_by_hierarchy(reasons),
        }

    r_per_share = q4(entry_price - stop_price)
    stop_dist_pct = q4((r_per_share / entry_price) * Decimal("100"))

    # 2. Strict Stop-Distance Gate [0.35%, 2.50%] — NEVER widen!
    if stop_dist_pct < min_sd_pct or stop_dist_pct > max_sd_pct:
        reasons.append("NO_TRADE_STOP_DISTANCE")
        gates.append(GateEvaluation("RISK-002", "FAIL", "BLOCK", "NO_TRADE_STOP_DISTANCE", float(stop_dist_pct), f"[{float(min_sd_pct)}%, {float(max_sd_pct)}%]", "percent", f"Structural stop distance {stop_dist_pct:.4f}% is outside permitted [{min_sd_pct:.2f}%, {max_sd_pct:.2f}%] range (stop never widened)."))
    else:
        gates.append(GateEvaluation("RISK-002", "PASS", "INFO", None, float(stop_dist_pct), f"[{float(min_sd_pct)}%, {float(max_sd_pct)}%]", "percent", f"Structural stop ₹{stop_price} ({stop_driver}) distance {stop_dist_pct:.4f}% is within range."))

    # 3. Mathematical targets T1 (1.5R) and T2 (2.0R), rounded DOWN to valid sell tick!
    target_1 = round_price_to_tick(entry_price + (t1_r * r_per_share), tick_size, direction="DOWN")
    target_2 = round_price_to_tick(entry_price + (t2_r * r_per_share), tick_size, direction="DOWN")

    # 4. Overhead resistance feasibility cap & realistic NET reward-to-risk check!
    # Realistic reward uses the minimum of target_2 (full upside) and overhead cap if overhead sits below target_2.
    # Specifically per Section 6.2: if a meaningful overhead reference sits below Target 1 (or caps realistic upside),
    # cap realistic exit reference at `overhead_resistance_price - tick_size` and subtract modeled exit slippage & round-trip charges!
    capped_by_overhead = False
    realistic_gross_exit = target_2
    if overhead_resistance_price is not None and overhead_resistance_price > Decimal("0"):
        overhead_cap = round_price_to_tick(overhead_resistance_price - tick_size, tick_size, direction="DOWN")
        if overhead_cap < target_2:
            realistic_gross_exit = overhead_cap
            capped_by_overhead = True

    # Modeled adverse exit slippage + round-trip charges for net R check
    exit_slip = apply_adverse_slippage_and_tick(
        max(tick_size, realistic_gross_exit),
        side="SELL",
        tick_size=tick_size,
        schedule=schedule,
        slippage_multiplier=slippage_multiplier,
    )
    rt_costs = estimate_round_trip_cost_per_share(
        entry_price=entry_price,
        exit_price=exit_slip["fill_price"],
        quantity=max(1, reference_qty_for_cost),
        schedule=schedule,
        costs_enabled=costs_enabled,
    )
    net_reward_per_share = q4((exit_slip["fill_price"] - entry_price) - rt_costs["round_trip_cost_per_share"])
    # Express realistic net reward in multiples of structural price risk R (costs already deducted in numerator!)
    realistic_net_r = q4(net_reward_per_share / r_per_share) if r_per_share > 0 else Decimal("0")

    if realistic_net_r < min_net_r:
        rc = "INSUFFICIENT_REWARD_TO_RESISTANCE" if capped_by_overhead else "NO_TRADE_REWARD_RISK"
        reasons.append("NO_TRADE_REWARD_RISK")
        if capped_by_overhead:
            reasons.append("INSUFFICIENT_REWARD_TO_RESISTANCE")
        gates.append(GateEvaluation(
            "RISK-003", "FAIL", "BLOCK", rc,
            float(realistic_net_r), float(min_net_r), "R",
            f"Realistic net reward-to-risk {realistic_net_r:.2f}R (after modeled costs/slippage"
            + (f" and overhead resistance cap ₹{overhead_resistance_price}" if capped_by_overhead else "")
            + f") is below {min_net_r:.2f}R minimum.",
        ))
    else:
        gates.append(GateEvaluation(
            "RISK-003", "PASS", "INFO", None,
            float(realistic_net_r), float(min_net_r), "R",
            f"Realistic net reward-to-risk {realistic_net_r:.2f}R >= {min_net_r:.2f}R (T1=₹{target_1}, T2=₹{target_2}).",
        ))

    if schedule.verification_status != "VERIFIED":
        gates.append(GateEvaluation(
            "RISK-004", "INFO", "INFO", "COST_SCHEDULE_UNVERIFIED",
            schedule.verification_status, "VERIFIED", "status",
            f"Cost schedule {schedule.schedule_version} is labelled {schedule.cost_label} ({schedule.verification_status}).",
        ))

    ordered = sort_reason_codes_by_hierarchy(reasons)
    valid = len(ordered) == 0
    if valid:
        rec_status = PlanStatus.TRIGGER_CONFIRMED.value
    elif "NO_TRADE_STOP_DISTANCE" in ordered or "NO_TRADE_STOP_INVALID" in ordered:
        rec_status = PlanStatus.NO_TRADE_STOP_DISTANCE.value
    else:
        rec_status = PlanStatus.NO_TRADE_REWARD_RISK.value

    return {
        "valid": valid,
        "recommended_plan_status": rec_status,
        "breakout_buffer": breakout_buffer,
        "level_stop": level_stop,
        "or_stop": or_stop,
        "stop_price": stop_price,
        "stop_driver": stop_driver,
        "stop_distance_pct": stop_dist_pct,
        "r_per_share": r_per_share,
        "target_1": target_1,
        "target_2": target_2,
        "overhead_capped": capped_by_overhead,
        "realistic_net_r": realistic_net_r,
        "round_trip_cost_per_share": rt_costs["round_trip_cost_per_share"],
        "gates": [g.to_dict() for g in gates],
        "reason_codes": ordered,
    }


def compute_position_sizing(
    *,
    equity_inr: Decimal,
    available_cash_inr: Decimal,
    current_deployed_inr: Decimal,
    current_open_and_reserved_risk_inr: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    median_20d_daily_volume: int | None,
    entry_interval_volume: int | None,
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    configured_risk_pct: Decimal | None = None,
    costs_enabled: bool = True,
) -> dict[str, Any]:
    """Compute exact integer share quantity across ALL 5 risk, capital & liquidity caps (Section 8.2–8.3)."""
    gates: list[GateEvaluation] = []
    reasons: list[str] = []

    cr = cfg.capital_and_risk
    req_risk_pct = configured_risk_pct if configured_risk_pct is not None else _dec(cr.get("risk_per_trade_pct", "0.35"))
    hard_risk_cap = _dec(cr.get("hard_max_risk_per_trade_pct", "0.50"))
    eff_risk_pct = min(req_risk_pct, hard_risk_cap)

    max_open_risk_pct = _dec(cr.get("max_open_portfolio_risk_pct", "1.00"))
    max_pos_cap_pct = _dec(cr.get("max_position_capital_pct", "30.00")) / Decimal("100")
    max_deployed_pct = _dec(cr.get("max_capital_deployed_pct", "75.00")) / Decimal("100")
    min_cash_res_pct = _dec(cr.get("minimum_cash_reserve_pct", "25.00")) / Decimal("100")
    max_daily_part = _dec(cr.get("max_daily_volume_participation_pct", "1.00")) / Decimal("100")
    max_entry_part = _dec(cr.get("max_entry_interval_volume_participation_pct", "5.00")) / Decimal("100")

    price_risk = q4(entry_price - stop_price)
    if price_risk <= Decimal("0"):
        return {
            "approved": False,
            "planned_qty": 0,
            "binding_cap": "STOP_INVALID",
            "reason_codes": ["NO_TRADE_STOP_INVALID"],
            "gates": [GateEvaluation("SIZE-000", "FAIL", "BLOCK", "NO_TRADE_STOP_INVALID", float(price_risk), ">0", "INR", "Entry must exceed stop.").to_dict()],
        }

    # 1. Risk budget & remaining portfolio open-risk headroom
    risk_budget_inr = q2(equity_inr * (eff_risk_pct / Decimal("100")))
    portfolio_risk_cap_inr = q2(equity_inr * (max_open_risk_pct / Decimal("100")))
    remaining_port_risk_inr = max(Decimal("0.00"), q2(portfolio_risk_cap_inr - current_open_and_reserved_risk_inr))
    available_trade_risk_inr = min(risk_budget_inr, remaining_port_risk_inr)

    # First-pass estimate of round-trip cost per share using rough qty, then refine iteratively to exact order-scoped cost!
    rough_qty = max(1, _floor_int(available_trade_risk_inr / price_risk))
    rt = estimate_round_trip_cost_per_share(
        entry_price=entry_price, exit_price=stop_price, quantity=rough_qty, schedule=schedule, costs_enabled=costs_enabled
    )
    risk_per_share = q4(price_risk + rt["round_trip_cost_per_share"])
    qty_by_risk = _floor_int(available_trade_risk_inr / risk_per_share) if available_trade_risk_inr > 0 else 0

    # 2. Single-position 30% capital cap
    max_pos_inr = q2(equity_inr * max_pos_cap_pct)
    qty_by_position_cap = _floor_int(max_pos_inr / entry_price)

    # 3. Deployable cash preserving >= 25% cash reserve AND <= 75% total deployment (including buy charges!)
    min_reserve_inr = q2(equity_inr * min_cash_res_pct)
    max_deployed_inr = q2(equity_inr * max_deployed_pct)
    headroom_by_deploy = max(Decimal("0.00"), q2(max_deployed_inr - current_deployed_inr))
    headroom_by_cash = max(Decimal("0.00"), q2(available_cash_inr - min_reserve_inr))
    deployable_inr = min(headroom_by_deploy, headroom_by_cash)
    qty_by_cash = _floor_int(deployable_inr / entry_price)
    # Reduce by 1 share if buy-side charges push total debit past deployable_inr!
    while qty_by_cash > 0:
        buy_ch = calculate_order_charges(side="BUY", quantity=qty_by_cash, fill_price=entry_price, schedule=schedule, costs_enabled=costs_enabled)
        if q2(entry_price * Decimal(qty_by_cash) + buy_ch["total_charges_inr"]) <= deployable_inr:
            break
        qty_by_cash -= 1

    # 4 & 5. Daily & Entry-interval volume participation caps (missing/zero volume -> NEVER claim passed!)
    if median_20d_daily_volume is None or median_20d_daily_volume <= 0:
        qty_by_daily_vol = 0
        reasons.append("NO_TRADE_LIQUIDITY")
        gates.append(GateEvaluation("SIZE-004", "UNKNOWN", "BLOCK", "NO_TRADE_LIQUIDITY", median_20d_daily_volume, ">0", "shares", "20D median daily volume missing or zero; cannot validate 1.0% participation cap."))
    else:
        qty_by_daily_vol = _floor_int(Decimal(int(median_20d_daily_volume)) * max_daily_part)
        gates.append(GateEvaluation("SIZE-004", "PASS" if qty_by_daily_vol >= 1 else "FAIL", "INFO" if qty_by_daily_vol >= 1 else "BLOCK", None if qty_by_daily_vol >= 1 else "NO_TRADE_LIQUIDITY", qty_by_daily_vol, ">=1", "shares", f"Daily volume 1.0% cap permits up to {qty_by_daily_vol} shares."))

    if entry_interval_volume is None or entry_interval_volume <= 0:
        qty_by_entry_vol = 0
        reasons.append("NO_TRADE_LIQUIDITY")
        gates.append(GateEvaluation("SIZE-005", "UNKNOWN", "BLOCK", "NO_TRADE_LIQUIDITY", entry_interval_volume, ">0", "shares", "Entry-interval volume missing or zero; cannot validate 5.0% participation cap."))
    else:
        qty_by_entry_vol = _floor_int(Decimal(int(entry_interval_volume)) * max_entry_part)
        gates.append(GateEvaluation("SIZE-005", "PASS" if qty_by_entry_vol >= 1 else "FAIL", "INFO" if qty_by_entry_vol >= 1 else "BLOCK", None if qty_by_entry_vol >= 1 else "NO_TRADE_LIQUIDITY", qty_by_entry_vol, ">=1", "shares", f"Entry-interval 5.0% cap permits up to {qty_by_entry_vol} shares."))

    caps = {
        "RISK_BUDGET": qty_by_risk,
        "POSITION_30PCT_CAP": qty_by_position_cap,
        "DEPLOYABLE_CASH_75_25": qty_by_cash,
        "DAILY_VOL_1PCT": qty_by_daily_vol,
        "ENTRY_INTERVAL_VOL_5PCT": qty_by_entry_vol,
    }
    binding_cap = min(caps, key=lambda k: caps[k])
    planned_qty = caps[binding_cap]

    # Exact verification loop: verify actual order-scoped round-trip risk <= available_trade_risk_inr!
    while planned_qty > 0:
        rt_exact = estimate_round_trip_cost_per_share(
            entry_price=entry_price, exit_price=stop_price, quantity=planned_qty, schedule=schedule, costs_enabled=costs_enabled
        )
        exact_total_risk = q2(price_risk * Decimal(planned_qty) + rt_exact["total_round_trip_charges_inr"])
        if exact_total_risk <= available_trade_risk_inr:
            break
        planned_qty -= 1

    if planned_qty < 1:
        reasons.append("NO_TRADE_SIZE_TOO_SMALL")
        if remaining_port_risk_inr <= Decimal("0") or qty_by_risk < 1 and remaining_port_risk_inr < risk_budget_inr:
            reasons.append("PORTFOLIO_OPEN_RISK_LIMIT")
        if headroom_by_deploy <= Decimal("0"):
            reasons.append("PORTFOLIO_DEPLOYMENT_LIMIT")
        if headroom_by_cash <= Decimal("0"):
            reasons.append("PORTFOLIO_CASH_RESERVE_LIMIT")
        if qty_by_position_cap < 1:
            reasons.append("POSITION_CAPITAL_LIMIT")
        gates.append(GateEvaluation(
            "SIZE-FINAL", "FAIL", "BLOCK", "NO_TRADE_SIZE_TOO_SMALL", 0, ">=1", "shares",
            f"Computed integer quantity is 0 (binding cap: {binding_cap}); never rounded up to 1 share.",
        ))
        return {
            "approved": False,
            "planned_qty": 0,
            "binding_cap": binding_cap,
            "caps": caps,
            "planned_capital_inr": Decimal("0.00"),
            "planned_risk_inr": Decimal("0.00"),
            "estimated_round_trip_cost_inr": Decimal("0.00"),
            "available_trade_risk_inr": available_trade_risk_inr,
            "effective_risk_pct": eff_risk_pct,
            "gates": [g.to_dict() for g in gates],
            "reason_codes": sort_reason_codes_by_hierarchy(reasons),
        }

    rt_final = estimate_round_trip_cost_per_share(
        entry_price=entry_price, exit_price=stop_price, quantity=planned_qty, schedule=schedule, costs_enabled=costs_enabled
    )
    planned_capital = q2(entry_price * Decimal(planned_qty))
    planned_risk = q2(price_risk * Decimal(planned_qty) + rt_final["total_round_trip_charges_inr"])

    gates.append(GateEvaluation(
        "SIZE-FINAL", "PASS", "INFO", None, planned_qty, ">=1", "shares",
        f"Approved integer qty={planned_qty} shares (binding={binding_cap}), capital=₹{planned_capital}, planned risk=₹{planned_risk} ({eff_risk_pct}% max).",
    ))

    return {
        "approved": True,
        "planned_qty": planned_qty,
        "binding_cap": binding_cap,
        "caps": caps,
        "planned_capital_inr": planned_capital,
        "planned_risk_inr": planned_risk,
        "estimated_round_trip_cost_inr": rt_final["total_round_trip_charges_inr"],
        "entry_charges_est_inr": rt_final["entry_charges_inr"],
        "available_trade_risk_inr": available_trade_risk_inr,
        "effective_risk_pct": eff_risk_pct,
        "gates": [g.to_dict() for g in gates],
        "reason_codes": sort_reason_codes_by_hierarchy(reasons),
    }
