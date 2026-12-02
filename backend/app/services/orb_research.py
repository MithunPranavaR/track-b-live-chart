"""Quantitative ORB Research & Counterfactual Evaluation Layer.

Provides shared, zero-look-ahead research analytics across all five ORB v2 research strategies:
1. Rejected-signal counterfactual replay simulator (exact execution, sizing, collision & cost parity).
2. Pair-wise ablation counterfactual comparison (removed entries + modified exits on shared entries).
3. MFE >= 0.40R profit-giveback & reversal analyzer (ChartReveals / Stage C evaluation).
4. Chronological walk-forward split evaluator (2022-2023 discovery, 2024 val1, 2025 val2, 2026 holdout).
5. Standardized Phase 6 benchmark & failure-mechanism scorecard builder.
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.schemas.market import BacktestConfig, BacktestRunOut, TradeOut
from app.services.backtester import INTRADAY_EXIT_TIME, SimulatedTrade
from app.services.strategies import BaseStrategy

IST = ZoneInfo("Asia/Kolkata")


def simulate_counterfactual_candidate(
    candidate: dict[str, Any],
    candles: list[dict[str, Any]],
    date_end_idx: dict[date, int],
    config: BacktestConfig,
    strategy_parameters: dict[str, Any] | None = None,
    bar_sec: int = 900,
) -> dict[str, Any]:
    """Replay a single rejected signal candidate from bar `candle_index + 1` using exact backtester rules."""
    params = strategy_parameters or {}
    c_idx = int(candidate["candle_index"])
    next_idx = c_idx + 1
    s_date: date = candidate["session_date"]
    session_last_idx = date_end_idx.get(s_date, -1)

    base_record: dict[str, Any] = {
        "strategy": candidate.get("strategy", ""),
        "strategy_version": candidate.get("strategy_version", ""),
        "stage": candidate.get("stage", "strategy_signal"),
        "rejection_reason": candidate.get("rejection_reason", "UNKNOWN"),
        "session_date": str(s_date),
        "direction": candidate.get("direction", "LONG"),
        "confirmation_time_ist": candidate.get("confirmation_time_ist", ""),
        "confirmation_close": round(float(candidate.get("confirmation_close", 0.0)), 2),
        "body_to_range_ratio": round(float(candidate.get("body_to_range_ratio", 0.0)), 3),
        "close_position": round(float(candidate.get("close_position", 0.0)), 3),
        "orb_high": round(float(candidate.get("orb_high", 0.0)), 2),
        "orb_low": round(float(candidate.get("orb_low", 0.0)), 2),
        "orb_width": round(float(candidate.get("orb_width", 0.0)), 2),
        "atr_value": round(float(candidate.get("atr_value", 0.0)), 2),
        "next_bar_open": None,
        "counterfactual_executable": False,
        "non_executable_reason": None,
        "counterfactual_fill": None,
        "counterfactual_stop_loss": round(float(candidate.get("stop_loss", 0.0)), 2),
        "counterfactual_target": None,
        "counterfactual_qty": 0,
        "counterfactual_exit_price": None,
        "counterfactual_exit_reason": None,
        "counterfactual_entry_time": None,
        "counterfactual_exit_time": None,
        "counterfactual_holding_bars": 0,
        "counterfactual_net_pnl": 0.0,
        "counterfactual_realized_r": 0.0,
        "counterfactual_mfe_points": 0.0,
        "counterfactual_mfe_r": 0.0,
        "counterfactual_mae_points": 0.0,
        "counterfactual_mae_r": 0.0,
        "reached_1r_mfe": False,
        "reached_target_1_5r": False,
    }

    if next_idx >= len(candles) or next_idx > session_last_idx:
        base_record["non_executable_reason"] = "NO_NEXT_BAR_IN_SESSION"
        return base_record

    entry_bar = candles[next_idx]
    eb_time = int(entry_bar["time"])
    eb_dt = datetime.fromtimestamp(eb_time, tz=timezone.utc).astimezone(IST)
    if eb_dt.date() != s_date or (config.intraday_squareoff and eb_dt.time() >= INTRADAY_EXIT_TIME):
        base_record["non_executable_reason"] = "AT_OR_PAST_INTRADAY_SQUAREOFF"
        return base_record

    nb_open = float(entry_bar["open"])
    base_record["next_bar_open"] = round(nb_open, 2)
    direction = str(candidate.get("direction", "LONG"))
    fill_price = round(
        nb_open + config.slippage_points if direction == "LONG" else nb_open - config.slippage_points,
        2,
    )
    initial_sl = round(float(candidate.get("stop_loss", 0.0)), 2)
    rr = float(params.get("risk_reward_ratio", candidate.get("risk_reward_ratio", 1.5)) or 1.5)
    if rr <= 0:
        rr = 1.5

    if direction == "LONG":
        if nb_open <= initial_sl or fill_price <= initial_sl:
            base_record["non_executable_reason"] = "INVALID_STOP_AT_FILL"
            return base_record
        risk_dist = round(fill_price - initial_sl, 2)
        target_dist = round(rr * risk_dist, 2)
        target_price = round(fill_price + target_dist, 2)
    else:
        if nb_open >= initial_sl or fill_price >= initial_sl:
            base_record["non_executable_reason"] = "INVALID_STOP_AT_FILL"
            return base_record
        risk_dist = round(initial_sl - fill_price, 2)
        target_dist = round(rr * risk_dist, 2)
        target_price = round(fill_price - target_dist, 2)

    point_value = config.point_value if config.execution_model == "synthetic_index" else 1.0
    lot_step = max(1, config.lot_size)
    applicable_equity = float(config.initial_capital)

    if config.sizing_type == "risk_pct":
        risk_budget = round(applicable_equity * (config.sizing_value / 100.0), 2)
        est_brokerage = round(config.cost_model.brokerage_per_order * 2.0, 2)
        avail_risk = max(0.0, risk_budget - est_brokerage)
        per_unit_risk = max(0.01, (risk_dist + 2.0 * config.slippage_points) * point_value)
        raw_lots = int(avail_risk / per_unit_risk) // lot_step
        if raw_lots >= 1:
            qty = raw_lots * lot_step
        elif config.skip_if_exceeds_risk_budget:
            base_record["non_executable_reason"] = "RISK_BUDGET_BELOW_MINIMUM_LOT"
            return base_record
        else:
            qty = lot_step
    elif config.sizing_type == "capital_pct":
        alloc = applicable_equity * (config.sizing_value / 100.0)
        risk_budget = round(alloc, 2)
        raw_lots = (int(alloc / (fill_price * point_value)) if fill_price > 0 else lot_step) // lot_step
        qty = max(lot_step, raw_lots * lot_step)
    else:
        raw_lots = int(config.sizing_value) // lot_step
        qty = max(lot_step, raw_lots * lot_step)
        risk_budget = round(qty * risk_dist * point_value, 2)

    pos = SimulatedTrade(
        trade_number=1,
        symbol=str(candidate.get("symbol", "NIFTY 50")),
        direction="LONG" if direction == "LONG" else "SHORT",
        entry_time=eb_time,
        entry_price=fill_price,
        quantity=qty,
        stop_loss=initial_sl,
        target=target_price,
        entry_bar_idx=next_idx,
        session_date=s_date,
        planned_risk_points=risk_dist,
        planned_reward_points=target_dist,
        planned_rr=round(target_dist / max(0.01, risk_dist), 2),
        risk_budget=risk_budget,
        orb_high=float(candidate.get("orb_high") or 0.0) or None,
        orb_low=float(candidate.get("orb_low") or 0.0) or None,
        breakout_buffer=float(candidate.get("breakout_buffer") or 1.0),
        point_value=point_value,
        execution_model=config.execution_model,
        signal_price=float(candidate.get("confirmation_close") or fill_price),
    )

    for j in range(next_idx, session_last_idx + 1):
        bar = candles[j]
        c_time = int(bar["time"])
        c_open = float(bar["open"])
        c_high = float(bar["high"])
        c_low = float(bar["low"])
        c_close = float(bar["close"])

        dt_ist = datetime.fromtimestamp(c_time, tz=timezone.utc).astimezone(IST)
        c_tod = dt_ist.time()
        c_close_ts = c_time + bar_sec
        dt_close_ist = datetime.fromtimestamp(c_close_ts, tz=timezone.utc).astimezone(IST)
        c_close_tod = dt_close_ist.time() if dt_close_ist.date() == s_date else time(23, 59, 59)

        holding_bars = j - next_idx + 1
        is_entry_bar = j == next_idx

        if config.intraday_squareoff and c_tod >= INTRADAY_EXIT_TIME:
            exit_p = c_open - config.slippage_points if pos.direction == "LONG" else c_open + config.slippage_points
            pos.close(c_time, exit_p, "END_OF_DAY", holding_bars, config.cost_model, slippage_points=config.slippage_points)
        else:
            if pos.direction == "LONG":
                stop_exit_reason = (
                    "BREAKEVEN"
                    if pos.stop_loss >= pos.entry_price and (pos.stop_loss - pos.entry_price) <= 5.0
                    else ("TRAILING_STOP" if pos.stop_loss > pos.initial_stop_loss else "STOP_LOSS")
                )
                hit_target = c_high >= pos.target
                hit_stop = c_low <= pos.stop_loss
                stop_base = pos.stop_loss if is_entry_bar else min(c_open, pos.stop_loss)
                if hit_target and hit_stop:
                    if config.collision_policy == "conservative_stop_first" or c_close < c_open:
                        pos.close(c_time, stop_base - config.slippage_points, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    else:
                        pos.close(c_time, min(c_high, pos.target) - config.slippage_points, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                elif hit_stop:
                    pos.close(c_time, stop_base - config.slippage_points, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                elif hit_target:
                    pos.close(c_time, min(c_high, pos.target) - config.slippage_points, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)
            else:
                stop_exit_reason = (
                    "BREAKEVEN"
                    if pos.stop_loss <= pos.entry_price and (pos.entry_price - pos.stop_loss) <= 5.0
                    else ("TRAILING_STOP" if pos.stop_loss < pos.initial_stop_loss else "STOP_LOSS")
                )
                hit_target = c_low <= pos.target
                hit_stop = c_high >= pos.stop_loss
                stop_base = pos.stop_loss if is_entry_bar else max(c_open, pos.stop_loss)
                if hit_target and hit_stop:
                    if config.collision_policy == "conservative_stop_first" or c_close > c_open:
                        pos.close(c_time, stop_base + config.slippage_points, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    else:
                        pos.close(c_time, max(c_low, pos.target) + config.slippage_points, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                elif hit_stop:
                    pos.close(c_time, stop_base + config.slippage_points, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                elif hit_target:
                    pos.close(c_time, max(c_low, pos.target) + config.slippage_points, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)

            if pos.direction == "LONG":
                if pos.exit_reason in ("STOP_LOSS", "BREAKEVEN", "TRAILING_STOP"):
                    fav = 0.0 if is_entry_bar else max(0.0, c_open - pos.entry_price)
                    adv = max(0.0, pos.entry_price - stop_base)
                elif pos.exit_reason == "TARGET":
                    fav = max(0.0, min(c_high, pos.target) - pos.entry_price)
                    adv = max(0.0, pos.entry_price - c_low)
                else:
                    fav = max(0.0, c_high - pos.entry_price)
                    adv = max(0.0, pos.entry_price - c_low)
            else:
                if pos.exit_reason in ("STOP_LOSS", "BREAKEVEN", "TRAILING_STOP"):
                    fav = 0.0 if is_entry_bar else max(0.0, pos.entry_price - c_open)
                    adv = max(0.0, stop_base - pos.entry_price)
                elif pos.exit_reason == "TARGET":
                    fav = max(0.0, pos.entry_price - max(c_low, pos.target))
                    adv = max(0.0, c_high - pos.entry_price)
                else:
                    fav = max(0.0, pos.entry_price - c_low)
                    adv = max(0.0, c_high - pos.entry_price)

            pos.mfe_points = max(pos.mfe_points, fav)
            pos.mae_points = max(pos.mae_points, adv)
            pos.mfe_r = round(pos.mfe_points / max(0.01, pos.planned_risk_points), 2)
            pos.mae_r = round(pos.mae_points / max(0.01, pos.planned_risk_points), 2)

            if pos.exit_time is None:
                if bool(params.get("enable_profit_protection", False)):
                    en_risk_cut = bool(params.get("enable_protect_stage_risk_cut", True))
                    en_be = bool(params.get("enable_protect_stage_breakeven", True))
                    en_swing = bool(params.get("enable_protect_stage_swing_trail", True))
                    en_lock = bool(params.get("enable_protect_stage_profit_lock", True))

                    protect_act_r = float(params.get("profit_protect_activation_r", 0.40))
                    protect_stop_r = float(params.get("profit_protect_stop_r", -0.45))
                    be_r = float(params.get("profit_protect_breakeven_r", 0.75))
                    be_offset_pts = float(params.get("profit_protect_be_offset_points", 2.0))
                    swing_r = float(params.get("swing_trail_activation_r", 0.90))
                    swing_floor_r = float(params.get("swing_trail_floor_r", 0.25))
                    lock_1r = float(params.get("profit_lock_1r_trigger", 1.00))
                    lock_1r_floor = float(params.get("profit_lock_1r_floor", 0.50))
                    use_swing_trail = bool(params.get("enable_ltf_swing_trail", False))
                    risk_pts = pos.planned_risk_points

                    if pos.direction == "LONG":
                        if en_lock and pos.mfe_r >= lock_1r:
                            pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + lock_1r_floor * risk_pts, 2))
                            if use_swing_trail:
                                pos.stop_loss = max(pos.stop_loss, round(c_low - 2.0, 2))
                        elif en_swing and pos.mfe_r >= swing_r:
                            pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + swing_floor_r * risk_pts, 2))
                            if use_swing_trail:
                                pos.stop_loss = max(pos.stop_loss, round(c_low - 2.0, 2))
                        elif en_be and pos.mfe_r >= be_r:
                            pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + be_offset_pts, 2))
                        elif en_risk_cut and pos.mfe_r >= protect_act_r:
                            pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + protect_stop_r * risk_pts, 2))
                    else:
                        if en_lock and pos.mfe_r >= lock_1r:
                            pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - lock_1r_floor * risk_pts, 2))
                            if use_swing_trail:
                                pos.stop_loss = min(pos.stop_loss, round(c_high + 2.0, 2))
                        elif en_swing and pos.mfe_r >= swing_r:
                            pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - swing_floor_r * risk_pts, 2))
                            if use_swing_trail:
                                pos.stop_loss = min(pos.stop_loss, round(c_high + 2.0, 2))
                        elif en_be and pos.mfe_r >= be_r:
                            pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - be_offset_pts, 2))
                        elif en_risk_cut and pos.mfe_r >= protect_act_r:
                            pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - protect_stop_r * risk_pts, 2))

                if config.intraday_squareoff and c_close_tod >= INTRADAY_EXIT_TIME:
                    exit_p = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                    pos.close(c_close_ts, exit_p, "END_OF_DAY", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                elif holding_bars >= config.max_holding_bars:
                    exit_p = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                    pos.close(c_close_ts, exit_p, "TIME_STOP", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                elif config.enable_no_follow_through_exit and holding_bars >= config.no_follow_through_bars and pos.mfe_r < config.no_follow_through_min_r:
                    exit_p = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                    pos.close(c_close_ts, exit_p, "NO_FOLLOW_THROUGH", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                elif (
                    config.enable_failed_breakout_exit
                    and pos.orb_high is not None
                    and pos.orb_low is not None
                    and pos.orb_high > 0
                    and pos.orb_low > 0
                ):
                    buf = pos.breakout_buffer
                    inside_orb = (c_close < pos.orb_high - buf) if pos.direction == "LONG" else (c_close > pos.orb_low + buf)
                    if inside_orb:
                        pos.failed_breakout_closes += 1
                        if pos.failed_breakout_closes >= config.failed_breakout_confirmation_bars:
                            exit_p = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                            pos.close(c_close_ts, exit_p, "FAILED_BREAKOUT", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    else:
                        pos.failed_breakout_closes = 0

        if pos.exit_time is not None:
            break

    if pos.exit_time is None:
        last_bar = candles[session_last_idx]
        last_close = float(last_bar["close"])
        exit_p = last_close - config.slippage_points if pos.direction == "LONG" else last_close + config.slippage_points
        pos.close(int(last_bar["time"]) + bar_sec, exit_p, "END_OF_DAY", session_last_idx - next_idx + 1, config.cost_model, slippage_points=config.slippage_points)

    base_record.update({
        "counterfactual_executable": True,
        "counterfactual_fill": pos.entry_price,
        "counterfactual_stop_loss": pos.initial_stop_loss,
        "counterfactual_target": pos.target,
        "counterfactual_qty": pos.quantity,
        "counterfactual_exit_price": pos.exit_price,
        "counterfactual_exit_reason": pos.exit_reason,
        "counterfactual_entry_time": pos.entry_time,
        "counterfactual_exit_time": pos.exit_time,
        "counterfactual_holding_bars": pos.holding_duration_bars,
        "counterfactual_net_pnl": round(pos.net_pnl, 2),
        "counterfactual_realized_r": round(pos.realized_r, 2),
        "counterfactual_mfe_points": round(pos.mfe_points, 2),
        "counterfactual_mfe_r": round(pos.mfe_r, 2),
        "counterfactual_mae_points": round(pos.mae_points, 2),
        "counterfactual_mae_r": round(pos.mae_r, 2),
        "reached_1r_mfe": pos.mfe_r >= 1.0,
        "reached_target_1_5r": pos.exit_reason == "TARGET" or pos.mfe_r >= 1.5,
    })
    return base_record


def evaluate_run_counterfactuals(
    strategy: BaseStrategy,
    candles: list[dict[str, Any]],
    config: BacktestConfig,
    executed_session_dates: set[date] | None = None,
    bar_sec: int = 900,
    executed_trades: list[TradeOut] | None = None,
) -> dict[str, Any]:
    """Simulate strategy-stage and execution-stage rejected signals and decompose into:

    - Population 2 (`unconstrained`): All standalone hypothetical rejected setups replayed in isolation.
    - Population 3 (`portfolio_constrained`): Non-conflicting rejected opportunities that could actually
      have been executed in chronological order alongside `executed_trades` while respecting:
        * Single open position occupancy (`[entry_time, exit_time]` non-overlap),
        * Daily trade budget (`config.max_trades_per_day`, e.g., 1 trade/session),
        * Daily loss cap (`strategy.parameters["max_daily_loss"]`), and
        * Valid fill & risk-budget sizing (`counterfactual_executable == True`).
      (Population 1 — baseline executed trades removed by a candidate filter — is computed via `compare_ablation_pair`.)
    """
    date_end_idx: dict[date, int] = {}
    for idx, c in enumerate(candles):
        d = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST).date()
        date_end_idx[d] = idx

    if executed_session_dates is None and executed_trades is not None:
        executed_session_dates = {t.session_date for t in executed_trades}

    raw_strategy_rej = list(getattr(strategy, "rejected_candidates", []) or [])
    raw_exec_rej = list(getattr(strategy, "_last_execution_rejections", []) or [])

    # Deduplicate per (session_date, rejection_reason, setup_confirmed_time) so multi-bar setups don't double-count
    seen_keys: set[tuple[Any, ...]] = set()
    all_candidates: list[dict[str, Any]] = []
    for cand in raw_strategy_rej + raw_exec_rej:
        s_date = cand.get("session_date")
        if executed_session_dates and s_date in executed_session_dates and cand.get("stage") == "strategy_signal":
            # Setup later confirmed on subsequent bar of the same session; skip duplicate bar-1 failure
            continue
        dedup_key = (
            str(s_date),
            str(cand.get("rejection_reason")),
            cand.get("setup_confirmed_time") or cand.get("candle_index"),
        )
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        all_candidates.append(cand)

    records: list[dict[str, Any]] = []
    by_reason: dict[str, list[dict[str, Any]]] = {}
    for cand in all_candidates:
        sim = simulate_counterfactual_candidate(
            cand,
            candles=candles,
            date_end_idx=date_end_idx,
            config=config,
            strategy_parameters=strategy.parameters,
            bar_sec=bar_sec,
        )
        records.append(sim)
        by_reason.setdefault(sim["rejection_reason"], []).append(sim)

    # Chronological Portfolio-Constrained Replay (Population 3)
    raw_max_td = getattr(config, "max_trades_per_day", None) or (strategy.parameters or {}).get("max_trades_per_day", 1)
    max_trades_day = max(1, int(raw_max_td or 1))
    raw_daily_loss_cap = (strategy.parameters or {}).get("max_daily_loss")
    daily_loss_cap = float(raw_daily_loss_cap) if raw_daily_loss_cap is not None and float(raw_daily_loss_cap) > 0 else None

    exec_by_date: dict[str, list[TradeOut]] = {}
    if executed_trades:
        for et in executed_trades:
            exec_by_date.setdefault(str(et.session_date), []).append(et)

    # Sort rejected records strictly by entry timestamp / candle index within each session
    chronological_records = sorted(
        records,
        key=lambda r: (
            str(r.get("session_date") or ""),
            int(r.get("counterfactual_entry_time") or r.get("candle_time") or 0),
            int(r.get("candle_index") or 0),
        ),
    )

    accepted_intervals_by_date: dict[str, list[tuple[int, int, float, str]]] = {}
    for s_key, et_list in exec_by_date.items():
        for et in sorted(et_list, key=lambda x: int(x.entry_time)):
            accepted_intervals_by_date.setdefault(s_key, []).append(
                (int(et.entry_time), int(et.exit_time), float(et.net_pnl), "EXECUTED_TRADE")
            )

    conflict_counts: dict[str, int] = {
        "NON_EXECUTABLE_FILL_OR_RISK": 0,
        "CONFLICTS_WITH_EXECUTED_TRADE": 0,
        "CONFLICTS_WITH_EARLIER_REJECTED_SETUP": 0,
        "POSITION_ALREADY_OPEN": 0,
        "DAILY_LOSS_LIMIT_REACHED": 0,
    }

    for rec in chronological_records:
        if not rec.get("counterfactual_executable"):
            rec["portfolio_executable"] = False
            rec["portfolio_conflict_reason"] = "NON_EXECUTABLE_FILL_OR_RISK"
            conflict_counts["NON_EXECUTABLE_FILL_OR_RISK"] += 1
            continue

        s_key = str(rec.get("session_date") or "")
        day_slots = accepted_intervals_by_date.setdefault(s_key, [])
        c_entry = int(rec.get("counterfactual_entry_time") or 0)
        c_exit = int(rec.get("counterfactual_exit_time") or c_entry)

        has_executed_on_day = any(kind == "EXECUTED_TRADE" for _, _, _, kind in day_slots)
        if len(day_slots) >= max_trades_day:
            rec["portfolio_executable"] = False
            if has_executed_on_day:
                rec["portfolio_conflict_reason"] = "CONFLICTS_WITH_EXECUTED_TRADE"
                conflict_counts["CONFLICTS_WITH_EXECUTED_TRADE"] += 1
            else:
                rec["portfolio_conflict_reason"] = "CONFLICTS_WITH_EARLIER_REJECTED_SETUP"
                conflict_counts["CONFLICTS_WITH_EARLIER_REJECTED_SETUP"] += 1
            continue

        # Check open-position time overlap [entry_time, exit_time)
        overlaps_exec = any(
            not (c_exit <= iv_start or c_entry >= iv_end) and kind == "EXECUTED_TRADE"
            for iv_start, iv_end, _, kind in day_slots
        )
        overlaps_cf = any(
            not (c_exit <= iv_start or c_entry >= iv_end) and kind != "EXECUTED_TRADE"
            for iv_start, iv_end, _, kind in day_slots
        )
        if overlaps_exec or overlaps_cf:
            rec["portfolio_executable"] = False
            if overlaps_exec:
                rec["portfolio_conflict_reason"] = "CONFLICTS_WITH_EXECUTED_TRADE"
                conflict_counts["CONFLICTS_WITH_EXECUTED_TRADE"] += 1
            else:
                rec["portfolio_conflict_reason"] = "POSITION_ALREADY_OPEN"
                conflict_counts["POSITION_ALREADY_OPEN"] += 1
            continue

        # Check cumulative realised daily loss prior to c_entry
        if daily_loss_cap is not None:
            realised_day_pnl = sum(pnl for _, iv_end, pnl, _ in day_slots if iv_end <= c_entry)
            if realised_day_pnl <= -daily_loss_cap:
                rec["portfolio_executable"] = False
                rec["portfolio_conflict_reason"] = "DAILY_LOSS_LIMIT_REACHED"
                conflict_counts["DAILY_LOSS_LIMIT_REACHED"] += 1
                continue

        rec["portfolio_executable"] = True
        rec["portfolio_conflict_reason"] = None
        day_slots.append((c_entry, c_exit, float(rec["counterfactual_net_pnl"]), "ACCEPTED_COUNTERFACTUAL"))

    summary_by_reason: dict[str, dict[str, Any]] = {}
    for reason, items in sorted(by_reason.items()):
        exec_items = [x for x in items if x["counterfactual_executable"]]
        wins = [x for x in exec_items if x["counterfactual_net_pnl"] > 0]
        losses = [x for x in exec_items if x["counterfactual_net_pnl"] <= 0]
        cf_net = round(sum(x["counterfactual_net_pnl"] for x in exec_items), 2)
        avg_r = round(sum(x["counterfactual_realized_r"] for x in exec_items) / len(exec_items), 3) if exec_items else 0.0
        avg_mfe = round(sum(x["counterfactual_mfe_r"] for x in exec_items) / len(exec_items), 3) if exec_items else 0.0
        avg_mae = round(sum(x["counterfactual_mae_r"] for x in exec_items) / len(exec_items), 3) if exec_items else 0.0

        port_items = [x for x in items if x.get("portfolio_executable")]
        port_wins = [x for x in port_items if x["counterfactual_net_pnl"] > 0]
        port_losses = [x for x in port_items if x["counterfactual_net_pnl"] <= 0]
        port_net = round(sum(x["counterfactual_net_pnl"] for x in port_items), 2)
        port_avg_r = (
            round(sum(x["counterfactual_realized_r"] for x in port_items) / len(port_items), 3)
            if port_items else 0.0
        )

        summary_by_reason[reason] = {
            "rejected_opportunities": len(items),
            "executable_counterfactuals": len(exec_items),
            "winners_removed": len(wins),
            "losers_avoided": len(losses),
            "target_1_5r_removed": sum(1 for x in exec_items if x["reached_target_1_5r"]),
            "mfe_1r_removed": sum(1 for x in exec_items if x["reached_1r_mfe"]),
            "counterfactual_net_pnl": cf_net,
            "net_value_saved_inr": round(-cf_net, 2),
            "avg_counterfactual_mfe_r": avg_mfe,
            "avg_counterfactual_mae_r": avg_mae,
            "filter_counterfactual_expectancy_r": avg_r,
            "portfolio_executable_count": len(port_items),
            "portfolio_winners_removed": len(port_wins),
            "portfolio_losers_avoided": len(port_losses),
            "portfolio_target_1_5r_removed": sum(1 for x in port_items if x["reached_target_1_5r"]),
            "portfolio_mfe_1r_removed": sum(1 for x in port_items if x["reached_1r_mfe"]),
            "portfolio_counterfactual_net_pnl": port_net,
            "portfolio_expectancy_r": port_avg_r,
        }

    exec_all = [x for x in records if x["counterfactual_executable"]]
    total_cf_net = round(sum(x["counterfactual_net_pnl"] for x in exec_all), 2)

    port_all = [x for x in records if x.get("portfolio_executable")]
    total_port_net = round(sum(x["counterfactual_net_pnl"] for x in port_all), 2)
    port_exp_r = (
        round(sum(x["counterfactual_realized_r"] for x in port_all) / len(port_all), 3)
        if port_all else 0.0
    )

    return {
        "total_rejected_opportunities": len(records),
        "total_executable_counterfactuals": len(exec_all),
        "total_winners_removed": sum(1 for x in exec_all if x["counterfactual_net_pnl"] > 0),
        "total_losers_avoided": sum(1 for x in exec_all if x["counterfactual_net_pnl"] <= 0),
        "total_target_1_5r_removed": sum(1 for x in exec_all if x["reached_target_1_5r"]),
        "total_mfe_1r_removed": sum(1 for x in exec_all if x["reached_1r_mfe"]),
        "total_counterfactual_net_pnl": total_cf_net,
        "total_net_value_saved_inr": round(-total_cf_net, 2),
        "overall_rejected_expectancy_r": (
            round(sum(x["counterfactual_realized_r"] for x in exec_all) / len(exec_all), 3) if exec_all else 0.0
        ),
        "portfolio_constrained": {
            "executable_opportunities": len(port_all),
            "winners_removed": sum(1 for x in port_all if x["counterfactual_net_pnl"] > 0),
            "losers_avoided": sum(1 for x in port_all if x["counterfactual_net_pnl"] <= 0),
            "target_1_5r_removed": sum(1 for x in port_all if x["reached_target_1_5r"]),
            "mfe_1r_removed": sum(1 for x in port_all if x["reached_1r_mfe"]),
            "counterfactual_net_pnl": total_port_net,
            "net_value_saved_inr": round(-total_port_net, 2),
            "expectancy_r": port_exp_r,
            "conflict_breakdown": conflict_counts,
        },
        "by_reason": summary_by_reason,
        "records": records,
    }


def compare_ablation_pair(
    reference_run: BacktestRunOut,
    candidate_run: BacktestRunOut,
) -> dict[str, Any]:
    """Exact trade-level counterfactual comparison between a reference run and a candidate ablation run.

    Measures:
    1. Sessions/entries removed by the candidate filter (winners sacrificed vs losers avoided, 1R/1.5R targets lost).
    2. Shared entries whose exits were modified (crucial for FTF post-entry continuation & Stage C profit protection).
    """
    ref_by_session: dict[date, TradeOut] = {t.session_date: t for t in reference_run.trades}
    cand_by_session: dict[date, TradeOut] = {t.session_date: t for t in candidate_run.trades}

    removed_sessions = sorted(set(ref_by_session.keys()) - set(cand_by_session.keys()))
    added_sessions = sorted(set(cand_by_session.keys()) - set(ref_by_session.keys()))
    shared_sessions = sorted(set(ref_by_session.keys()) & set(cand_by_session.keys()))

    removed_trades = [ref_by_session[d] for d in removed_sessions]
    removed_wins = [t for t in removed_trades if t.net_pnl > 0]
    removed_losses = [t for t in removed_trades if t.net_pnl <= 0]
    removed_targets = [t for t in removed_trades if t.exit_reason == "TARGET"]
    removed_1r_mfe = [t for t in removed_trades if t.mfe_r >= 1.0]
    removed_net_pnl = round(sum(t.net_pnl for t in removed_trades), 2)

    modified_shared = 0
    shared_targets_sacrificed = 0
    shared_1r_mfe_cut_early = 0
    shared_losers_improved = 0
    shared_pnl_delta = 0.0
    for d in shared_sessions:
        rt = ref_by_session[d]
        ct = cand_by_session[d]
        delta = ct.net_pnl - rt.net_pnl
        shared_pnl_delta += delta
        if rt.exit_time != ct.exit_time or rt.exit_reason != ct.exit_reason or abs(delta) > 0.01:
            modified_shared += 1
            if rt.exit_reason == "TARGET" and ct.exit_reason != "TARGET":
                shared_targets_sacrificed += 1
            if rt.mfe_r >= 1.0 and ct.exit_time < rt.exit_time and ct.net_pnl < rt.net_pnl:
                shared_1r_mfe_cut_early += 1
            if rt.net_pnl < 0 and delta > 0:
                shared_losers_improved += 1

    return {
        "ref_trades": len(reference_run.trades),
        "cand_trades": len(candidate_run.trades),
        "removed_entries_count": len(removed_trades),
        "added_entries_count": len(added_sessions),
        "removed_winners": len(removed_wins),
        "removed_losers_avoided": len(removed_losses),
        "removed_target_1_5r_hits": len(removed_targets),
        "removed_1r_mfe_trades": len(removed_1r_mfe),
        "removed_counterfactual_net_pnl": removed_net_pnl,
        "removed_avg_realized_r": (
            round(sum(t.realized_r for t in removed_trades) / len(removed_trades), 3) if removed_trades else 0.0
        ),
        "shared_entries_count": len(shared_sessions),
        "modified_shared_exits_count": modified_shared,
        "shared_target_1_5r_sacrificed": shared_targets_sacrificed,
        "shared_1r_mfe_cut_early": shared_1r_mfe_cut_early,
        "shared_losers_improved": shared_losers_improved,
        "shared_net_pnl_delta": round(shared_pnl_delta, 2),
        "total_net_pnl_delta": round(candidate_run.metrics.net_pnl - reference_run.metrics.net_pnl, 2),
    }


def analyze_mfe_040r_reversals(run: BacktestRunOut) -> dict[str, Any]:
    """Special ChartReveals report: analyze every trade that reached MFE >= 0.40R."""
    qualifying = [t for t in run.trades if t.mfe_r >= 0.40]
    if not qualifying:
        return {
            "mfe_040r_trades_count": 0,
            "turned_negative_count": 0,
            "turned_negative_pct": 0.0,
            "peak_unrealised_inr": 0.0,
            "realised_net_pnl_inr": 0.0,
            "unrealised_profit_returned_inr": 0.0,
            "reached_1_0r_mfe_count": 0,
            "reached_1_5r_target_count": 0,
            "exit_reason_breakdown": {},
        }

    turned_neg = [t for t in qualifying if t.net_pnl <= 0]
    peak_inr = sum(t.mfe_points * t.quantity * t.point_value for t in qualifying)
    realised_inr = sum(t.net_pnl for t in qualifying)
    giveback_inr = sum(
        max(0.0, (t.mfe_points * t.quantity * t.point_value) - t.net_pnl)
        for t in qualifying
    )
    by_exit: dict[str, dict[str, float]] = {}
    for t in qualifying:
        slot = by_exit.setdefault(t.exit_reason, {"count": 0, "net_pnl": 0.0})
        slot["count"] += 1
        slot["net_pnl"] = round(slot["net_pnl"] + t.net_pnl, 2)

    return {
        "mfe_040r_trades_count": len(qualifying),
        "turned_negative_count": len(turned_neg),
        "turned_negative_pct": round((len(turned_neg) / len(qualifying)) * 100.0, 2),
        "negative_trades_net_pnl_inr": round(sum(t.net_pnl for t in turned_neg), 2),
        "peak_unrealised_inr": round(peak_inr, 2),
        "realised_net_pnl_inr": round(realised_inr, 2),
        "unrealised_profit_returned_inr": round(giveback_inr, 2),
        "reached_1_0r_mfe_count": sum(1 for t in qualifying if t.mfe_r >= 1.0),
        "reached_1_5r_target_count": sum(1 for t in qualifying if t.exit_reason == "TARGET" or t.mfe_r >= 1.5),
        "exit_reason_breakdown": by_exit,
    }


def _subset_metrics(trades: list[TradeOut]) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "trades": 0,
            "net_pnl": 0.0,
            "win_rate_pct": 0.0,
            "profit_factor": 0.0,
            "expectancy_inr": 0.0,
            "expectancy_r": 0.0,
            "fb_plus_nft_pct": 0.0,
            "mfe_under_025r_pct": 0.0,
            "target_rate_pct": 0.0,
            "max_dd_inr": 0.0,
        }
    wins = [t for t in trades if t.net_pnl > 0]
    losses = [t for t in trades if t.net_pnl < 0]
    gross_win = sum(t.net_pnl for t in wins)
    gross_loss = abs(sum(t.net_pnl for t in losses))
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.99 if gross_win > 0 else 0.0)
    net = round(sum(t.net_pnl for t in trades), 2)
    fb_nft = sum(1 for t in trades if t.exit_reason in ("FAILED_BREAKOUT", "NO_FOLLOW_THROUGH"))
    low_mfe = sum(1 for t in trades if t.mfe_r < 0.25)
    targets = sum(1 for t in trades if t.exit_reason == "TARGET")

    cum = 0.0
    peak = 0.0
    max_dd_inr = 0.0
    for t in trades:
        cum += t.net_pnl
        peak = max(peak, cum)
        max_dd_inr = max(max_dd_inr, peak - cum)

    return {
        "trades": n,
        "net_pnl": net,
        "win_rate_pct": round((len(wins) / n) * 100.0, 2),
        "profit_factor": pf,
        "expectancy_inr": round(net / n, 2),
        "expectancy_r": round(sum(t.realized_r for t in trades) / n, 3),
        "fb_plus_nft_pct": round((fb_nft / n) * 100.0, 2),
        "mfe_under_025r_pct": round((low_mfe / n) * 100.0, 2),
        "target_rate_pct": round((targets / n) * 100.0, 2),
        "max_dd_inr": round(max_dd_inr, 2),
    }


def evaluate_walk_forward_splits(run: BacktestRunOut) -> dict[str, Any]:
    """Compute chronological walk-forward splits (2022-23 discovery, 2024 val1, 2025 val2, 2026 holdout),
    annual breakdown, entry-time window breakdown, and directional breakdown."""
    disc = [t for t in run.trades if 2022 <= t.session_date.year <= 2023]
    val1 = [t for t in run.trades if t.session_date.year == 2024]
    val2 = [t for t in run.trades if t.session_date.year == 2025]
    holdout = [t for t in run.trades if t.session_date.year == 2026]
    oos_all = [t for t in run.trades if t.session_date.year >= 2024]

    by_year: dict[str, dict[str, Any]] = {}
    for yr in (2022, 2023, 2024, 2025, 2026):
        by_year[str(yr)] = _subset_metrics([t for t in run.trades if t.session_date.year == yr])

    by_window: dict[str, dict[str, Any]] = {}
    window_buckets: dict[str, list[TradeOut]] = {}
    for t in run.trades:
        w = (
            (t.diagnostics or {}).get("entry_time_window_ist")
            or datetime.fromtimestamp(t.entry_time, tz=timezone.utc).astimezone(IST).strftime("%H:%M")
        )
        window_buckets.setdefault(str(w), []).append(t)
    for w_key in sorted(window_buckets.keys()):
        by_window[w_key] = _subset_metrics(window_buckets[w_key])

    by_direction = {
        "LONG": _subset_metrics([t for t in run.trades if t.direction == "LONG"]),
        "SHORT": _subset_metrics([t for t in run.trades if t.direction == "SHORT"]),
    }

    return {
        "discovery_2022_2023": _subset_metrics(disc),
        "val1_2024": _subset_metrics(val1),
        "val2_2025": _subset_metrics(val2),
        "holdout_2026": _subset_metrics(holdout),
        "combined_oos_2024_2026": _subset_metrics(oos_all),
        "by_year": by_year,
        "by_entry_window": by_window,
        "by_direction": by_direction,
    }


def summarize_orb_run(
    run: BacktestRunOut,
    label: str,
    tier: str = "experimental",
) -> dict[str, Any]:
    """Build complete Phase 2.3 & Phase 6 scorecard metrics for a backtest run."""
    trades = run.trades
    n = len(trades)
    m = run.metrics

    fb_trades = [t for t in trades if t.exit_reason == "FAILED_BREAKOUT"]
    nft_trades = [t for t in trades if t.exit_reason == "NO_FOLLOW_THROUGH"]
    sl_trades = [t for t in trades if t.exit_reason == "STOP_LOSS"]
    be_trades = [t for t in trades if t.exit_reason == "BREAKEVEN"]
    tr_trades = [t for t in trades if t.exit_reason == "TRAILING_STOP"]
    tgt_trades = [t for t in trades if t.exit_reason == "TARGET"]
    eod_trades = [t for t in trades if t.exit_reason == "END_OF_DAY"]

    all_losing_pnl = abs(sum(t.net_pnl for t in trades if t.net_pnl < 0))
    fb_nft_losing_pnl = abs(
        sum(t.net_pnl for t in trades if t.net_pnl < 0 and t.exit_reason in ("FAILED_BREAKOUT", "NO_FOLLOW_THROUGH"))
    )
    fb_nft_loss_share_pct = round((fb_nft_losing_pnl / all_losing_pnl) * 100.0, 2) if all_losing_pnl > 0 else 0.0

    mfe_under_025 = [t for t in trades if t.mfe_r < 0.25]
    class_counts: dict[str, int] = {}
    lifecycle_counts: dict[str, int] = {}
    delay_counts: dict[str, int] = {"bar_1": 0, "bar_2": 0, "bar_3_plus": 0}
    exts: list[float] = []

    for t in trades:
        diag = t.diagnostics or {}
        fc = str(diag.get("trade_failure_classification") or "")
        if fc:
            class_counts[fc] = class_counts.get(fc, 0) + 1
        lc = str(diag.get("continuation_lifecycle_state") or "")
        if lc:
            lifecycle_counts[lc] = lifecycle_counts.get(lc, 0) + 1
        d_bars = int(diag.get("setup_to_entry_delay_bars") or 1)
        if d_bars <= 1:
            delay_counts["bar_1"] += 1
        elif d_bars == 2:
            delay_counts["bar_2"] += 1
        else:
            delay_counts["bar_3_plus"] += 1
        if diag.get("extension_points") is not None:
            exts.append(float(diag["extension_points"]))

    exec_rej_reasons = {
        "NEXT_BAR_OPEN_INSIDE_OR",
        "EXCESSIVE_ENTRY_GAP",
        "OVEREXTENDED_AT_ENTRY_OPEN",
        "INVALID_STOP_AT_FILL",
        "EXCEEDS_MAX_STOP_DISTANCE",
        "BELOW_MIN_STOP_DISTANCE",
    }
    exec_rej_count = sum(v for k, v in (run.rejection_breakdown or {}).items() if k in exec_rej_reasons)
    ltf_confirmations = n + exec_rej_count

    wf = evaluate_walk_forward_splits(run)

    return {
        "label": label,
        "tier": tier,
        "strategy_id": run.strategy_id,
        "strategy_name": run.strategy_name,
        "htf_setups": run.htf_setups_count,
        "ltf_confirmations": ltf_confirmations,
        "trades": n,
        "net_pnl": round(m.net_pnl, 2),
        "win_rate_pct": round(m.win_rate_pct, 2),
        "profit_factor": round(m.profit_factor, 2),
        "expectancy_inr": round(m.expectancy_per_trade, 2),
        "expectancy_r": round(m.expectancy_r, 3),
        "max_drawdown_pct": round(m.max_drawdown_pct, 2),
        "max_drawdown_inr": round(m.max_drawdown_amount, 2),
        "max_consecutive_losses": m.max_consecutive_losses,
        "failed_breakout_exits": len(fb_trades),
        "failed_breakout_rate_pct": round((len(fb_trades) / n) * 100.0, 2) if n else 0.0,
        "no_follow_through_exits": len(nft_trades),
        "no_follow_through_rate_pct": round((len(nft_trades) / n) * 100.0, 2) if n else 0.0,
        "fb_plus_nft_exits": len(fb_trades) + len(nft_trades),
        "fb_plus_nft_rate_pct": round(((len(fb_trades) + len(nft_trades)) / n) * 100.0, 2) if n else 0.0,
        "fb_plus_nft_share_of_losing_pnl_pct": fb_nft_loss_share_pct,
        "mfe_under_025r_count": len(mfe_under_025),
        "mfe_under_025r_pct": round((len(mfe_under_025) / n) * 100.0, 2) if n else 0.0,
        "target_hits": len(tgt_trades),
        "target_hit_rate_pct": round((len(tgt_trades) / n) * 100.0, 2) if n else 0.0,
        "stop_loss_exits": len(sl_trades),
        "breakeven_exits": len(be_trades),
        "trailing_stop_exits": len(tr_trades),
        "end_of_day_exits": len(eod_trades),
        "immediate_bar1_reversals": class_counts.get("FAILED_IMMEDIATE_BAR1_REVERSAL", 0),
        "no_follow_through_under_025r": class_counts.get("FAILED_NO_FOLLOW_THROUGH_UNDER_0.25R", 0),
        "gave_back_mfe_over_040r": class_counts.get("FAILED_GAVE_BACK_INITIAL_MFE_OVER_0.4R", 0),
        "weak_confirmation_body_losses": class_counts.get("FAILED_WEAK_CONFIRMATION_BODY", 0),
        "avg_stop_distance_pts": round(sum(t.planned_risk_points for t in trades) / n, 2) if n else 0.0,
        "avg_quantity": round(sum(t.quantity for t in trades) / n, 1) if n else 0.0,
        "avg_planned_risk_inr": round(sum(t.planned_risk_amount for t in trades) / n, 2) if n else 0.0,
        "avg_entry_extension_pts": round(sum(exts) / len(exts), 2) if exts else 0.0,
        "avg_mfe_r": round(m.avg_favorable_excursion_r, 3),
        "avg_mae_r": round(m.avg_adverse_excursion_r, 3),
        "avg_win_r": round(m.avg_win_r, 3),
        "avg_loss_r": round(m.avg_loss_r, 3),
        "confirm_delay_distribution": delay_counts,
        "failure_classifications": class_counts,
        "lifecycle_states": lifecycle_counts,
        "walk_forward": wf,
    }
