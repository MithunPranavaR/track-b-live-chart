"""Phase 5 Conservative Paper Fill, Exit & Position Lifecycle Simulator (Sections 4, 5.3, 6.3, 9).

Non-negotiable rules:
- PAPER TRADING SIMULATION ONLY — ZERO live broker order paths!
- Append-only `TradingPaperFill`, `TradingPaperExit`, and `TradingStateEvent` with strict idempotency keys
  so crash/restart replay NEVER duplicates fills or exits!
- Same-bar stop & target OHLC collision -> conservative `STOP_FIRST` (`ohlc_ambiguity_stop_first = True`).
- Gap-through-stop -> fills at first executable price (`bar.open`) less adverse exit slippage, NEVER nominal stop!
- Lower circuit / halt -> marks `EXIT_BLOCKED_MARKET` and retains position OPEN (NEVER fabricates exit fill!).
- Partial exit at Target 1: `floor(qty * 0.50)` shares (or 100% if `qty < 2`), does NOT move stop to breakeven in V1.
- Failed daily breakout -> exit ONLY (NEVER short signal!).
- 5-completed-NSE-trading-session holding clock skipping weekends & official NSE holidays via `default_calendar`.
- Win/loss status strictly evaluated on NET realized P&L after modeled costs & slippage.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_FLOOR
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.nse_swing.calendar_service import default_calendar
from app.trading.config import Phase5Config
from app.trading.contracts import (
    CLOSED_POSITION_STATUSES,
    OPEN_POSITION_STATUSES,
    PaperPositionStatus,
    PlanStatus,
    validate_plan_transition,
    validate_position_transition,
)
from app.trading.cost_model import (
    CostScheduleSnapshot,
    apply_adverse_slippage_and_tick,
    calculate_order_charges,
    estimate_round_trip_cost_per_share,
    q2,
    q4,
    round_price_to_tick,
)
from app.trading.models import (
    TradingPaperExit,
    TradingPaperFill,
    TradingPaperPosition,
    TradingPlanSnapshot,
    TradingPortfolioReservation,
    TradingStateEvent,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _dec(v: Any) -> Decimal:
    return Decimal(str(v))


def _append_state_event(
    session: Session,
    *,
    idempotency_key: str,
    entity_type: str,
    entity_id: str,
    prior_state: str | None,
    new_state: str,
    reason_code: str,
    actor: str = "SYSTEM",
    source_timestamp: datetime | None = None,
    observed_values: dict[str, Any] | None = None,
    strategy_version: str = "5.0.0",
    config_hash: str = "",
) -> TradingStateEvent:
    existing = session.scalar(
        select(TradingStateEvent).where(TradingStateEvent.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing
    ev = TradingStateEvent(
        idempotency_key=idempotency_key,
        entity_type=entity_type,
        entity_id=entity_id,
        prior_state=prior_state,
        new_state=new_state,
        reason_code=reason_code,
        actor=actor,
        source_timestamp=source_timestamp or _utcnow(),
        observed_values_json=json.dumps(observed_values or {}, default=str),
        strategy_version=strategy_version,
        config_hash=config_hash,
    )
    session.add(ev)
    session.flush()
    return ev


def compute_max_exit_session(entry_session: date, max_holding_sessions: int = 5) -> date:
    """Entry day is holding session 1 -> 5th completed NSE trading session is entry + 4 NSE sessions."""
    return default_calendar.add_trading_sessions(entry_session, max(0, max_holding_sessions - 1))


def count_completed_holding_sessions(entry_session: date, current_session: date) -> int:
    """Count NSE trading sessions elapsed inclusively (entry session = 1), skipping weekends & NSE holidays."""
    if current_session < entry_session:
        return 0
    days = default_calendar.get_trading_days(entry_session, current_session)
    return len(days)


def record_paper_entry_fill(
    session: Session,
    *,
    plan: TradingPlanSnapshot,
    fill_info: dict[str, Any],
    stop_price: Decimal,
    quantity: int,
    equity_at_entry_inr: Decimal,
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    correlation_snapshot: dict[str, Any] | None = None,
    actor: str = "SYSTEM",
    costs_enabled: bool = True,
) -> dict[str, Any]:
    """Idempotently record simulated BUY fill, create `TradingPaperPosition`, and transition plan -> `ENTRY_SIMULATED`."""
    # Idempotency guard: a position is unique to a plan (`uq_p5_pos_source_plan`)!
    existing_pos = session.scalar(
        select(TradingPaperPosition).where(TradingPaperPosition.source_plan_id == plan.id)
    )
    if existing_pos is not None:
        return {"position": existing_pos, "idempotent_reused": True}

    if plan.plan_status != PlanStatus.TRIGGER_CONFIRMED.value:
        validate_plan_transition(plan.plan_status, PlanStatus.TRIGGER_CONFIRMED.value)
        prior_p = plan.plan_status
        plan.plan_status = PlanStatus.TRIGGER_CONFIRMED.value
        _append_state_event(
            session,
            idempotency_key=f"plan_trig:{plan.id}",
            entity_type="PLAN",
            entity_id=plan.id,
            prior_state=prior_p,
            new_state=PlanStatus.TRIGGER_CONFIRMED.value,
            reason_code="TRIGGER_CONFIRMED",
            actor=actor,
            source_timestamp=fill_info["simulated_fill_timestamp"],
            strategy_version=cfg.version,
            config_hash=cfg.config_hash,
        )

    validate_plan_transition(plan.plan_status, PlanStatus.ENTRY_SIMULATED.value)

    fill_px = _dec(fill_info["simulated_fill_price"])
    ref_px = _dec(fill_info["paper_fill_reference"])
    slip_ps = _dec(fill_info["slippage_per_share"])
    tick_delta = _dec(fill_info.get("tick_rounding_delta", "0"))
    fill_ts = fill_info["simulated_fill_timestamp"]
    tick_size = plan.tick_size

    # Recompute final T1 (1.5R) & T2 (2.0R) from actual simulated fill & same structural stop (Section 6.1)!
    r_ps = q4(fill_px - stop_price)
    t1_r = _dec(cfg.targets.get("target_1_r", "1.50"))
    t2_r = _dec(cfg.targets.get("target_2_r", "2.00"))
    target_1 = round_price_to_tick(fill_px + (t1_r * r_ps), tick_size, direction="DOWN")
    # Section 6.3: If qty < 2, exit 100% at Target 1 and mark Target 2 N/A (None)!
    target_2 = round_price_to_tick(fill_px + (t2_r * r_ps), tick_size, direction="DOWN") if quantity >= 2 else None

    buy_charges = calculate_order_charges(
        side="BUY", quantity=quantity, fill_price=fill_px, schedule=schedule, costs_enabled=costs_enabled
    )
    rt_est = estimate_round_trip_cost_per_share(
        entry_price=fill_px, exit_price=stop_price, quantity=quantity, schedule=schedule, costs_enabled=costs_enabled
    )
    entry_risk = q2(r_ps * Decimal(quantity) + rt_est["total_round_trip_charges_inr"])
    entry_cap = q2(fill_px * Decimal(quantity))
    tot_slip = q2(slip_ps * Decimal(quantity))

    max_hold = int(cfg.session.get("maximum_holding_sessions", 5))
    max_exit_dt = compute_max_exit_session(plan.session_date, max_hold)

    pos = TradingPaperPosition(
        source_plan_id=plan.id,
        security_id=plan.security_id,
        symbol=plan.symbol,
        sector_group=plan.sector_group,
        entry_session=plan.session_date,
        entry_timestamp=fill_ts,
        status=PaperPositionStatus.OPEN.value,
        original_qty=int(quantity),
        open_qty=int(quantity),
        avg_fill_price=fill_px,
        breakout_level=plan.breakout_level or fill_px,
        active_stop=stop_price,
        target_1=target_1,
        target_2=target_2,
        target_1_hit=False,
        entry_risk_inr=entry_risk,
        current_open_risk_inr=entry_risk,
        entry_capital_inr=entry_cap,
        equity_at_entry_inr=q2(equity_at_entry_inr),
        entry_charges_inr=buy_charges["total_charges_inr"],
        entry_slippage_inr=tot_slip,
        holding_session_count=1,
        max_exit_session=max_exit_dt,
        last_mark_price=fill_px,
        last_mark_timestamp=fill_ts,
        mark_freshness_status="FRESH",
        exitability_status="NORMAL",
        unrealized_gross_pnl_inr=Decimal("0.00"),
        unrealized_net_pnl_inr=q2(-buy_charges["total_charges_inr"]),
        cost_schedule_id=schedule.schedule_id,
        cost_schedule_version=schedule.schedule_version,
        correlation_snapshot_json=json.dumps(correlation_snapshot or {}, default=str),
    )
    session.add(pos)
    session.flush()

    fill_row = TradingPaperFill(
        idempotency_key=f"entry_fill:{plan.id}",
        position_id=pos.id,
        plan_id=plan.id,
        side="BUY",
        quantity=int(quantity),
        reference_price=ref_px,
        slippage_per_share=slip_ps,
        tick_rounding_delta=tick_delta,
        fill_price=fill_px,
        gross_turnover_inr=buy_charges["gross_turnover_inr"],
        brokerage_inr=buy_charges["brokerage_inr"],
        stt_inr=buy_charges["stt_inr"],
        exchange_txn_inr=buy_charges["exchange_txn_inr"],
        sebi_fee_inr=buy_charges["sebi_fee_inr"],
        gst_inr=buy_charges["gst_inr"],
        stamp_duty_inr=buy_charges["stamp_duty_inr"],
        dp_other_inr=buy_charges["dp_other_inr"],
        total_charges_inr=buy_charges["total_charges_inr"],
        total_slippage_inr=tot_slip,
        fill_method=fill_info["fill_method"],
        fill_quality_label=fill_info["fill_quality_label"],
        cost_schedule_id=schedule.schedule_id,
        cost_schedule_version=schedule.schedule_version,
        cost_verification_status=schedule.verification_status,
        observation_source_id=str(fill_info.get("observation_source_id") or ""),
        fill_timestamp=fill_ts,
    )
    session.add(fill_row)

    # Consume active portfolio reservation cleanly
    resv = session.scalar(
        select(TradingPortfolioReservation).where(TradingPortfolioReservation.plan_id == plan.id)
    )
    if resv is not None:
        resv.status = "CONSUMED"

    # Transition plan -> ENTRY_SIMULATED & lock values
    plan.plan_status = PlanStatus.ENTRY_SIMULATED.value
    plan.trigger_consumed = True
    plan.planned_entry_price = fill_px
    plan.planned_stop_price = stop_price
    plan.planned_target_1 = target_1
    plan.planned_target_2 = target_2
    plan.planned_qty = int(quantity)
    plan.planned_risk_inr = entry_risk
    plan.planned_capital_inr = entry_cap

    _append_state_event(
        session,
        idempotency_key=f"plan_entry:{plan.id}",
        entity_type="PLAN",
        entity_id=plan.id,
        prior_state=PlanStatus.TRIGGER_CONFIRMED.value,
        new_state=PlanStatus.ENTRY_SIMULATED.value,
        reason_code="ENTRY_SIMULATED",
        actor=actor,
        source_timestamp=fill_ts,
        observed_values={"fill_price": float(fill_px), "qty": quantity, "stop": float(stop_price), "t1": float(target_1), "t2": float(target_2) if target_2 else None},
        strategy_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    _append_state_event(
        session,
        idempotency_key=f"pos_open:{pos.id}",
        entity_type="POSITION",
        entity_id=pos.id,
        prior_state=None,
        new_state=PaperPositionStatus.OPEN.value,
        reason_code="PAPER_POSITION_OPENED",
        actor=actor,
        source_timestamp=fill_ts,
        observed_values={"fill_price": float(fill_px), "qty": quantity, "position_id": pos.id},
        strategy_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    session.flush()
    return {"position": pos, "fill": fill_row, "idempotent_reused": False}


def _execute_paper_exit_slice(
    session: Session,
    *,
    pos: TradingPaperPosition,
    idempotency_key: str,
    exit_qty: int,
    reference_price: Decimal,
    trigger_level: Decimal | None,
    exit_reason: str,
    new_pos_status: str,
    exit_timestamp: datetime,
    tick_size: Decimal,
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    fill_method: str = "OHLC_BAR_CONSERVATIVE",
    fill_quality_label: str = "OHLC_SIMULATED_EXIT",
    ohlc_ambiguity: bool = False,
    gap_through_stop: bool = False,
    actor: str = "SYSTEM",
    notes: str = "",
    slippage_multiplier: Decimal = Decimal("1.0"),
    costs_enabled: bool = True,
) -> dict[str, Any]:
    """Append an idempotent SELL fill + `TradingPaperExit` and update position realized P&L & open risk."""
    existing_exit = session.scalar(
        select(TradingPaperExit).where(TradingPaperExit.idempotency_key == idempotency_key)
    )
    if existing_exit is not None:
        return {"executed": True, "idempotent_reused": True, "exit": existing_exit}

    if pos.status in CLOSED_POSITION_STATUSES or pos.open_qty <= 0:
        return {"executed": False, "idempotent_reused": False, "reason": "Position already closed."}

    qty = min(int(exit_qty), pos.open_qty)
    is_partial = qty < pos.open_qty
    prior_status = pos.status
    validate_position_transition(prior_status, new_pos_status)

    slip = apply_adverse_slippage_and_tick(
        reference_price,
        side="SELL",
        tick_size=tick_size,
        schedule=schedule,
        slippage_multiplier=slippage_multiplier,
    )
    exit_fill_px = slip["fill_price"]
    sell_charges = calculate_order_charges(
        side="SELL", quantity=qty, fill_price=exit_fill_px, schedule=schedule, costs_enabled=costs_enabled
    )

    # Pro-rata allocation of original entry charges & slippage for this exited slice
    frac = Decimal(qty) / Decimal(pos.original_qty)
    alloc_entry_ch = q2(pos.entry_charges_inr * frac)
    alloc_entry_slip = q2(pos.entry_slippage_inr * frac)
    exit_slip_inr = q2(slip["effective_slippage_per_share"] * Decimal(qty))

    gross_pnl = q2((exit_fill_px - pos.avg_fill_price) * Decimal(qty))
    total_costs = q2(alloc_entry_ch + sell_charges["total_charges_inr"])
    total_slip = q2(alloc_entry_slip + exit_slip_inr)
    net_pnl = q2(gross_pnl - total_costs)

    slice_risk_denom = q2(pos.entry_risk_inr * frac)
    r_gross = q4(gross_pnl / slice_risk_denom) if slice_risk_denom > 0 else Decimal("0")
    r_net = q4(net_pnl / slice_risk_denom) if slice_risk_denom > 0 else Decimal("0")

    sell_fill = TradingPaperFill(
        idempotency_key=f"fill:{idempotency_key}",
        position_id=pos.id,
        plan_id=pos.source_plan_id,
        side="SELL",
        quantity=qty,
        reference_price=slip["reference_price"],
        slippage_per_share=slip["effective_slippage_per_share"],
        tick_rounding_delta=slip["tick_rounding_delta"],
        fill_price=exit_fill_px,
        gross_turnover_inr=sell_charges["gross_turnover_inr"],
        brokerage_inr=sell_charges["brokerage_inr"],
        stt_inr=sell_charges["stt_inr"],
        exchange_txn_inr=sell_charges["exchange_txn_inr"],
        sebi_fee_inr=sell_charges["sebi_fee_inr"],
        gst_inr=sell_charges["gst_inr"],
        stamp_duty_inr=sell_charges["stamp_duty_inr"],
        dp_other_inr=sell_charges["dp_other_inr"],
        total_charges_inr=sell_charges["total_charges_inr"],
        total_slippage_inr=exit_slip_inr,
        fill_method=fill_method,
        fill_quality_label=fill_quality_label,
        cost_schedule_id=schedule.schedule_id,
        cost_schedule_version=schedule.schedule_version,
        cost_verification_status=schedule.verification_status,
        fill_timestamp=exit_timestamp,
    )
    session.add(sell_fill)
    session.flush()

    exit_rec = TradingPaperExit(
        idempotency_key=idempotency_key,
        position_id=pos.id,
        fill_id=sell_fill.id,
        exit_reason=exit_reason,
        is_partial=is_partial,
        quantity=qty,
        trigger_level=trigger_level,
        exit_reference_price=slip["reference_price"],
        exit_fill_price=exit_fill_px,
        gross_pnl_inr=gross_pnl,
        allocated_entry_charges_inr=alloc_entry_ch,
        exit_charges_inr=sell_charges["total_charges_inr"],
        total_costs_inr=total_costs,
        total_slippage_inr=total_slip,
        net_pnl_inr=net_pnl,
        realized_r_gross=r_gross,
        realized_r_net=r_net,
        ohlc_ambiguity_stop_first=ohlc_ambiguity,
        gap_through_stop=gap_through_stop,
        exitability_status="EXECUTED",
        actor=actor,
        notes=notes,
        exit_timestamp=exit_timestamp,
    )
    session.add(exit_rec)

    pos.open_qty -= qty
    pos.status = new_pos_status
    pos.realized_gross_pnl_inr = q2(pos.realized_gross_pnl_inr + gross_pnl)
    pos.realized_costs_inr = q2(pos.realized_costs_inr + total_costs)
    pos.realized_slippage_inr = q2(pos.realized_slippage_inr + total_slip)
    pos.realized_net_pnl_inr = q2(pos.realized_net_pnl_inr + net_pnl)
    pos.last_mark_price = exit_fill_px
    pos.last_mark_timestamp = exit_timestamp
    pos.exitability_status = "NORMAL"

    if pos.open_qty == 0:
        pos.current_open_risk_inr = Decimal("0.00")
        pos.unrealized_gross_pnl_inr = Decimal("0.00")
        pos.unrealized_net_pnl_inr = Decimal("0.00")
        pos.closed_at = exit_timestamp
    else:
        # Recompute remaining open risk strictly on remaining shares against unchanged structural stop (Section 8.5)!
        rem_r_ps = max(Decimal("0"), q4(pos.avg_fill_price - pos.active_stop))
        rem_exit_ch = calculate_order_charges(
            side="SELL", quantity=pos.open_qty, fill_price=pos.active_stop, schedule=schedule, costs_enabled=costs_enabled
        )
        pos.current_open_risk_inr = q2(rem_r_ps * Decimal(pos.open_qty) + rem_exit_ch["total_charges_inr"])

    _append_state_event(
        session,
        idempotency_key=f"evt:{idempotency_key}",
        entity_type="POSITION",
        entity_id=pos.id,
        prior_state=prior_status,
        new_state=new_pos_status,
        reason_code=exit_reason,
        actor=actor,
        source_timestamp=exit_timestamp,
        observed_values={
            "exit_qty": qty,
            "exit_fill_price": float(exit_fill_px),
            "gross_pnl": float(gross_pnl),
            "net_pnl": float(net_pnl),
            "ohlc_ambiguity_stop_first": ohlc_ambiguity,
            "gap_through_stop": gap_through_stop,
        },
        strategy_version=cfg.version,
        config_hash=cfg.config_hash,
    )
    session.flush()
    return {"executed": True, "idempotent_reused": False, "exit": exit_rec, "fill": sell_fill}


def evaluate_position_bar_and_exit(
    session: Session,
    *,
    pos: TradingPaperPosition,
    observation_id: str,
    bar_date: date,
    bar_timestamp: datetime,
    bar_open: Decimal,
    bar_high: Decimal,
    bar_low: Decimal,
    bar_close: Decimal,
    tick_size: Decimal,
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    is_session_close: bool = False,
    is_lower_circuit_or_halted: bool = False,
    negative_event_exit_triggered: bool = False,
    market_regime: str = "RISK_ON",
    slippage_multiplier: Decimal = Decimal("1.0"),
    costs_enabled: bool = True,
    actor: str = "SYSTEM",
) -> dict[str, Any]:
    """Evaluate an open paper position on one completed bar following exact Section 9.2 exit hierarchy."""
    if pos.status in CLOSED_POSITION_STATUSES or pos.open_qty <= 0:
        return {"action": "ALREADY_CLOSED"}

    # Update NSE trading-session holding clock (skipping weekends & holidays!)
    pos.holding_session_count = max(1, count_completed_holding_sessions(pos.entry_session, bar_date))

    # 2. Lower circuit / halt -> NEVER fabricate a fill! Retain position OPEN with EXIT_BLOCKED_MARKET!
    if is_lower_circuit_or_halted:
        pos.exitability_status = "EXIT_BLOCKED_MARKET"
        pos.last_mark_price = bar_close
        pos.last_mark_timestamp = bar_timestamp
        _append_state_event(
            session,
            idempotency_key=f"blocked_exit:{pos.id}:{observation_id}",
            entity_type="POSITION",
            entity_id=pos.id,
            prior_state=pos.status,
            new_state=pos.status,
            reason_code="EXIT_BLOCKED_MARKET",
            actor=actor,
            source_timestamp=bar_timestamp,
            observed_values={"bar_close": float(bar_close), "open_qty": pos.open_qty},
            strategy_version=cfg.version,
            config_hash=cfg.config_hash,
        )
        session.flush()
        return {"action": "EXIT_BLOCKED_MARKET", "position_status": pos.status, "open_qty": pos.open_qty}

    # 1. Stop-loss hit OR Gap-through-stop (ALWAYS evaluated BEFORE targets — STOP_FIRST!)
    stop = pos.active_stop
    active_target = pos.target_2 if (pos.target_1_hit and pos.target_2 is not None) else pos.target_1
    both_touched = (bar_low <= stop) and (active_target is not None and bar_high >= active_target)

    if bar_open <= stop:
        # Gap-through-stop: fill conservatively at bar_open less exit slippage (NEVER nominal stop!)
        res = _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_stop_gap:{pos.id}:{observation_id}",
            exit_qty=pos.open_qty,
            reference_price=bar_open,
            trigger_level=stop,
            exit_reason="STOP_GAP_THROUGH",
            new_pos_status=PaperPositionStatus.CLOSED_STOP_LOSS.value,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            ohlc_ambiguity=both_touched,
            gap_through_stop=True,
            actor=actor,
            notes=f"Opened at ₹{bar_open} <= structural stop ₹{stop}; exited at first executable price less slippage.",
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        return {"action": "CLOSED_STOP_LOSS", "gap_through_stop": True, **res}

    if bar_low <= stop:
        # Stop touched intrabar (if target also touched on same OHLC bar -> STOP_FIRST wins!)
        res = _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_stop:{pos.id}:{observation_id}",
            exit_qty=pos.open_qty,
            reference_price=stop,
            trigger_level=stop,
            exit_reason="CLOSED_STOP_LOSS",
            new_pos_status=PaperPositionStatus.CLOSED_STOP_LOSS.value,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            ohlc_ambiguity=both_touched,
            gap_through_stop=False,
            actor=actor,
            notes="Structural stop hit" + (" (same-bar OHLC ambiguity resolved STOP_FIRST)." if both_touched else "."),
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        return {"action": "CLOSED_STOP_LOSS", "ohlc_ambiguity_stop_first": both_touched, **res}

    # 3. Verified material negative Phase 4 event exit
    if negative_event_exit_triggered and cfg.trade_management.get("negative_event_recheck_enabled", True):
        res = _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_evt:{pos.id}:{observation_id}",
            exit_qty=pos.open_qty,
            reference_price=bar_open,
            trigger_level=None,
            exit_reason="UNRESOLVED_CRITICAL_EVENT",
            new_pos_status=PaperPositionStatus.CLOSED_EVENT_RISK.value,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            actor=actor,
            notes="Exited paper position on first executable observation following critical negative Phase 4 event.",
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        return {"action": "CLOSED_EVENT_RISK", **res}

    # 4. Failed daily breakout exit (completed daily close < breakout_level — EXIT ONLY, NEVER short!)
    if is_session_close and cfg.trade_management.get("failed_daily_breakout_exit_enabled", True) and bar_close < pos.breakout_level:
        res = _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_failed_bk:{pos.id}:{bar_date.isoformat()}",
            exit_qty=pos.open_qty,
            reference_price=bar_close,
            trigger_level=pos.breakout_level,
            exit_reason="FAILED_BREAKOUT",
            new_pos_status=PaperPositionStatus.CLOSED_FAILED_BREAKOUT.value,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            actor=actor,
            notes=f"Daily close ₹{bar_close} fell below breakout reference ₹{pos.breakout_level} (failed breakout exit only; no short signal).",
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        return {"action": "CLOSED_FAILED_BREAKOUT", **res}

    # 5. Market regime turns RISK_OFF
    if str(market_regime).upper() == "RISK_OFF" and cfg.trade_management.get("existing_position_risk_off_action") == "REVIEW_AND_CONFIGURED_PAPER_EXIT":
        res = _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_risk_off:{pos.id}:{observation_id}",
            exit_qty=pos.open_qty,
            reference_price=bar_close,
            trigger_level=None,
            exit_reason="MARKET_RISK_OFF",
            new_pos_status=PaperPositionStatus.CLOSED_MARKET_RISK_OFF.value,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            actor=actor,
            notes="Market regime switched to RISK_OFF; closed existing long per configured paper exit policy.",
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        return {"action": "CLOSED_MARKET_RISK_OFF", **res}

    # 6. Target 1 & Target 2 execution (Section 6.3: 50% at T1 [100% if qty < 2], remainder at T2; stop NOT moved!)
    t1_frac = _dec(cfg.targets.get("target_1_exit_fraction", "0.50"))
    actions_taken: list[str] = []

    if not pos.target_1_hit and bar_high >= pos.target_1:
        pos.target_1_hit = True
        if pos.open_qty < 2 or pos.target_2 is None:
            t1_qty = pos.open_qty
            next_st = PaperPositionStatus.CLOSED_TARGET_1.value
            reason_t1 = "CLOSED_TARGET_1"
        else:
            t1_qty = int((Decimal(pos.open_qty) * t1_frac).to_integral_value(rounding=ROUND_FLOOR))
            if t1_qty < 1:
                t1_qty = pos.open_qty
                next_st = PaperPositionStatus.CLOSED_TARGET_1.value
                reason_t1 = "CLOSED_TARGET_1"
            else:
                next_st = PaperPositionStatus.PARTIALLY_EXITED.value
                reason_t1 = "TARGET_PARTIAL_EXIT"
        t1_ref = min(bar_open, pos.target_1) if bar_open >= pos.target_1 else pos.target_1
        _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_t1:{pos.id}:{observation_id}",
            exit_qty=t1_qty,
            reference_price=t1_ref,
            trigger_level=pos.target_1,
            exit_reason=reason_t1,
            new_pos_status=next_st,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            actor=actor,
            notes=f"Target 1 (1.5R = ₹{pos.target_1}) hit; exited {t1_qty} shares.",
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        actions_taken.append(next_st)

    if pos.open_qty > 0 and pos.target_2 is not None and bar_high >= pos.target_2:
        t2_ref = min(bar_open, pos.target_2) if bar_open >= pos.target_2 else pos.target_2
        _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_t2:{pos.id}:{observation_id}",
            exit_qty=pos.open_qty,
            reference_price=t2_ref,
            trigger_level=pos.target_2,
            exit_reason="CLOSED_TARGET_2",
            new_pos_status=PaperPositionStatus.CLOSED_TARGET_2.value,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            actor=actor,
            notes=f"Target 2 (2.0R = ₹{pos.target_2}) hit; closed remaining shares.",
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        actions_taken.append(PaperPositionStatus.CLOSED_TARGET_2.value)

    if actions_taken and pos.open_qty == 0:
        return {"action": actions_taken[-1], "actions": actions_taken}

    # 7. Maximum 5-completed-NSE-trading-session time exit (Section 9.3)
    max_hold = int(cfg.trade_management.get("time_exit_after_completed_sessions", 5))
    if is_session_close and pos.open_qty > 0 and (bar_date >= pos.max_exit_session or pos.holding_session_count >= max_hold):
        res = _execute_paper_exit_slice(
            session,
            pos=pos,
            idempotency_key=f"exit_time5:{pos.id}:{bar_date.isoformat()}",
            exit_qty=pos.open_qty,
            reference_price=bar_close,
            trigger_level=None,
            exit_reason="TIME_EXIT_FIVE_SESSIONS",
            new_pos_status=PaperPositionStatus.CLOSED_TIME_EXIT.value,
            exit_timestamp=bar_timestamp,
            tick_size=tick_size,
            schedule=schedule,
            cfg=cfg,
            actor=actor,
            notes=f"Reached maximum {max_hold} completed NSE trading sessions (entry={pos.entry_session.isoformat()}, exit={bar_date.isoformat()}).",
            slippage_multiplier=slippage_multiplier,
            costs_enabled=costs_enabled,
        )
        return {"action": "CLOSED_TIME_EXIT", **res}

    # Update live mark-to-market unrealized P&L while open
    pos.last_mark_price = bar_close
    pos.last_mark_timestamp = bar_timestamp
    pos.mark_freshness_status = "FRESH"
    u_gross = q2((bar_close - pos.avg_fill_price) * Decimal(pos.open_qty))
    est_exit_ch = calculate_order_charges(
        side="SELL", quantity=pos.open_qty, fill_price=bar_close, schedule=schedule, costs_enabled=costs_enabled
    )
    rem_entry_ch = q2(pos.entry_charges_inr * (Decimal(pos.open_qty) / Decimal(pos.original_qty)))
    pos.unrealized_gross_pnl_inr = u_gross
    pos.unrealized_net_pnl_inr = q2(u_gross - rem_entry_ch - est_exit_ch["total_charges_inr"])
    session.flush()
    return {"action": actions_taken[-1] if actions_taken else "HOLD", "open_qty": pos.open_qty, "holding_session_count": pos.holding_session_count}


def close_paper_position_manually(
    session: Session,
    *,
    pos: TradingPaperPosition,
    mark_price: Decimal,
    actor: str,
    reason: str,
    tick_size: Decimal,
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
) -> dict[str, Any]:
    """Manual paper close ONLY (zero broker action!), requiring authenticated actor & non-empty reason."""
    if not actor.strip() or not reason.strip():
        raise ValueError("Manual paper close requires authenticated actor and non-empty reason.")
    now = _utcnow()
    return _execute_paper_exit_slice(
        session,
        pos=pos,
        idempotency_key=f"manual_close:{pos.id}:{int(now.timestamp())}",
        exit_qty=pos.open_qty,
        reference_price=mark_price,
        trigger_level=None,
        exit_reason="CLOSED_MANUAL_PAPER_ACTION",
        new_pos_status=PaperPositionStatus.CLOSED_MANUAL_PAPER_ACTION.value,
        exit_timestamp=now,
        tick_size=tick_size,
        schedule=schedule,
        cfg=cfg,
        fill_method="MANUAL_PAPER_CLOSE",
        fill_quality_label="USER_PAPER_CONTROL",
        actor=actor,
        notes=reason,
    )
