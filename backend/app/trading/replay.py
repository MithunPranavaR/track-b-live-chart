"""Phase 5 Point-in-Time Historical Replay & Execution Sensitivity Engine (Section 16).

Non-negotiable rules:
- Strictly ZERO look-ahead:
  - Prior session EOD Phase 3/4 candidate snapshot -> next trading session intraday bars only.
  - Opening range strictly 09:15–09:30 IST.
  - Trigger strictly on subsequent completed 15m bar `<= 14:30 IST` with VWAP & STOD_RVOL `<= decision_time`.
  - Fill strictly from post-trigger observation (tick -> 1m -> next 15m open).
- Mandatory sensitivity suite (Section 16.2):
  - Baseline 1.0x slippage, 1.5x slippage, 2.0x slippage
  - Fill source sensitivity (`POST_TRIGGER_1M_BAR` vs `NEXT_15M_OPEN_APPROX`)
  - Costs enabled vs no-cost diagnostic (no-cost explicitly marked diagnostic-only!)
- Reports ALL Section 16.3 metrics + explicit sample-size caution (< 100 setups never claimed validated!).
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.trading.config import Phase5Config
from app.trading.contracts import FillMethod, PlanStatus
from app.trading.cost_model import (
    CostScheduleSnapshot,
    apply_adverse_slippage_and_tick,
    calculate_order_charges,
    q2,
    q4,
)
from app.trading.entry_engine import compute_opening_range, evaluate_intraday_trigger_bar
from app.trading.paper_simulator import compute_max_exit_session, count_completed_holding_sessions
from app.trading.risk_engine import compute_position_sizing, compute_structural_stop_and_targets


def _dec(v: Any) -> Decimal:
    return Decimal(str(v))


def run_single_replay(
    *,
    scenarios: list[dict[str, Any]],
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    reference_capital_inr: Decimal = Decimal("300000.00"),
    slippage_multiplier: Decimal = Decimal("1.0"),
    costs_enabled: bool = True,
    force_fill_source: str | None = None,
) -> dict[str, Any]:
    """Deterministically replay a chronological list of point-in-time Phase 3/4 qualified next-session setups.

    Each scenario dict provides:
      - `symbol`, `sector_group`, `breakout_type`, `score_band`, `market_regime`
      - `session_date` (date), `breakout_level`, `prior_close`, `tick_size`, `overhead_resistance_price`
      - `median_20d_daily_volume`, `prior_same_slot_volumes`
      - `intraday_15m_bars` (completed bars for `session_date` ordered by time, each with `bar_start`, `bar_end`, `open`, `high`, `low`, `close`, `volume`, optional `post_1m_bar` / `post_tick`)
      - `subsequent_daily_bars` (completed daily bars for holding sessions 1..6 for exit simulation, each with `trade_date`, `open`, `high`, `low`, `close`, optional `is_lower_circuit`)
    """
    equity = q2(reference_capital_inr)
    peak_equity = equity
    max_dd_pct = Decimal("0.0000")
    max_dd_inr = Decimal("0.00")

    trades: list[dict[str, Any]] = []
    no_trade_reasons: Counter[str] = Counter()
    sector_pnl: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    regime_pnl: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    bk_type_pnl: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    score_band_pnl: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))

    eligible_plans = len(scenarios)
    triggered_count = 0
    filled_count = 0
    skipped_no_chase_or_portfolio = 0
    gap_through_stop_count = 0

    for sc in scenarios:
        sd: date = sc["session_date"] if isinstance(sc["session_date"], date) else date.fromisoformat(str(sc["session_date"])[:10])
        bk = _dec(sc["breakout_level"])
        prev_c = _dec(sc["prior_close"])
        tick = _dec(sc.get("tick_size", "0.05"))
        ovh = _dec(sc["overhead_resistance_price"]) if sc.get("overhead_resistance_price") is not None else None
        med_vol = int(sc.get("median_20d_daily_volume") or 0)
        bars_15m = list(sc.get("intraday_15m_bars") or [])
        prior_stod = list(sc.get("prior_same_slot_volumes") or [])
        regime = str(sc.get("market_regime", "RISK_ON"))

        orb = compute_opening_range(session_date=sd, bars=bars_15m, tick_size=tick, cfg=cfg)
        if orb["completeness_status"] != "COMPLETE":
            no_trade_reasons[orb.get("reason_code") or "OPENING_RANGE_INCOMPLETE"] += 1
            continue

        # Scan subsequent 15m bars chronologically for AT MOST ONE first valid trigger!
        triggered_eval: dict[str, Any] | None = None
        last_reasons: list[str] = ["PLAN_EXPIRED"]
        entry_bar_idx = -1

        for idx, b in enumerate(bars_15m):
            if idx == 0:
                continue  # Bar 0 is 09:15-09:30 opening range; cannot trigger!
            next_b = bars_15m[idx + 1] if idx + 1 < len(bars_15m) else None
            ev = evaluate_intraday_trigger_bar(
                session_date=sd,
                breakout_level=bk,
                prior_close=prev_c,
                tick_size=tick,
                opening_range=orb,
                trigger_bar=b,
                session_bars_up_to_trigger=bars_15m[: idx + 1],
                prior_same_slot_volumes=prior_stod,
                post_trigger_tick=b.get("post_tick"),
                post_trigger_1m_bar=b.get("post_1m_bar"),
                next_15m_bar=next_b,
                schedule=schedule,
                cfg=cfg,
                market_regime=regime,
                slippage_multiplier=slippage_multiplier,
                force_fill_source=force_fill_source,
            )
            if ev["triggered"]:
                triggered_eval = ev
                entry_bar_idx = idx
                break
            last_reasons = ev["reason_codes"] or ["ORH_NOT_BROKEN"]
            # One-trigger / non-rearm: if hard skip occurred (no-chase / risk-off / cutoff), stop scanning!
            if ev["recommended_plan_status"] in {
                PlanStatus.SKIP_NO_CHASE.value,
                PlanStatus.CANCELLED_MARKET_RISK_OFF.value,
                PlanStatus.EXPIRED_NO_TRIGGER.value,
                PlanStatus.NO_TRADE_DATA.value,
            }:
                if ev["recommended_plan_status"] == PlanStatus.SKIP_NO_CHASE.value:
                    skipped_no_chase_or_portfolio += 1
                break

        if triggered_eval is None:
            no_trade_reasons[last_reasons[0]] += 1
            continue

        triggered_count += 1
        fill = triggered_eval["fill"]
        fill_px = _dec(fill["simulated_fill_price"])

        # Structural stop, targets & overhead net-R check
        risk_res = compute_structural_stop_and_targets(
            entry_price=fill_px,
            breakout_level=bk,
            orl=_dec(orb["orl"]),
            tick_size=tick,
            overhead_resistance_price=ovh,
            schedule=schedule,
            cfg=cfg,
            costs_enabled=costs_enabled,
            slippage_multiplier=slippage_multiplier,
        )
        if not risk_res["valid"]:
            no_trade_reasons[risk_res["reason_codes"][0]] += 1
            continue

        stop_px = risk_res["stop_price"]
        t1_px = risk_res["target_1"]
        t2_px = risk_res["target_2"]

        # Exact integer sizing
        entry_iv_vol = int(bars_15m[entry_bar_idx].get("volume") or 0)
        sz = compute_position_sizing(
            equity_inr=equity,
            available_cash_inr=equity,
            current_deployed_inr=Decimal("0.00"),
            current_open_and_reserved_risk_inr=Decimal("0.00"),
            entry_price=fill_px,
            stop_price=stop_px,
            median_20d_daily_volume=med_vol,
            entry_interval_volume=entry_iv_vol,
            schedule=schedule,
            cfg=cfg,
            costs_enabled=costs_enabled,
        )
        if not sz["approved"]:
            skipped_no_chase_or_portfolio += 1
            no_trade_reasons[sz["reason_codes"][0]] += 1
            continue

        qty = sz["planned_qty"]
        filled_count += 1
        buy_ch = calculate_order_charges(side="BUY", quantity=qty, fill_price=fill_px, schedule=schedule, costs_enabled=costs_enabled)
        entry_slip_inr = q2(_dec(fill["slippage_per_share"]) * Decimal(qty))
        entry_risk_inr = sz["planned_risk_inr"]

        # Simulate exits chronologically over subsequent daily bars (stop-first, gap-through-stop, partial T1, T2, failed bk, 5-session exit)
        open_qty = qty
        t1_hit = False
        max_exit_dt = compute_max_exit_session(sd, int(cfg.session.get("maximum_holding_sessions", 5)))
        gross_pnl_total = Decimal("0.00")
        exit_charges_total = Decimal("0.00")
        exit_slip_total = Decimal("0.00")
        exit_reason_final = "TIME_EXIT_FIVE_SESSIONS"
        sessions_held = 1
        had_gap_stop = False

        daily_seq = list(sc.get("subsequent_daily_bars") or [])
        for db in daily_seq:
            if open_qty <= 0:
                break
            d_dt = db["trade_date"] if isinstance(db["trade_date"], date) else date.fromisoformat(str(db["trade_date"])[:10])
            if d_dt < sd:
                continue
            sessions_held = max(1, count_completed_holding_sessions(sd, d_dt))
            if db.get("is_lower_circuit"):
                continue  # Lower circuit -> retain open, never fabricate fill!

            bo, bh, bl, bc = _dec(db["open"]), _dec(db["high"]), _dec(db["low"]), _dec(db["close"])

            # 1. Stop-first & gap-through-stop!
            if bo <= stop_px or bl <= stop_px:
                is_gap = bo <= stop_px
                ref = bo if is_gap else stop_px
                sl = apply_adverse_slippage_and_tick(ref, side="SELL", tick_size=tick, schedule=schedule, slippage_multiplier=slippage_multiplier)
                sc_ch = calculate_order_charges(side="SELL", quantity=open_qty, fill_price=sl["fill_price"], schedule=schedule, costs_enabled=costs_enabled)
                gross_pnl_total += q2((sl["fill_price"] - fill_px) * Decimal(open_qty))
                exit_charges_total += sc_ch["total_charges_inr"]
                exit_slip_total += q2(sl["effective_slippage_per_share"] * Decimal(open_qty))
                open_qty = 0
                had_gap_stop = is_gap
                exit_reason_final = "STOP_GAP_THROUGH" if is_gap else "CLOSED_STOP_LOSS"
                if is_gap:
                    gap_through_stop_count += 1
                break

            # 2. Failed daily breakout (close < breakout)
            if bc < bk:
                sl = apply_adverse_slippage_and_tick(bc, side="SELL", tick_size=tick, schedule=schedule, slippage_multiplier=slippage_multiplier)
                sc_ch = calculate_order_charges(side="SELL", quantity=open_qty, fill_price=sl["fill_price"], schedule=schedule, costs_enabled=costs_enabled)
                gross_pnl_total += q2((sl["fill_price"] - fill_px) * Decimal(open_qty))
                exit_charges_total += sc_ch["total_charges_inr"]
                exit_slip_total += q2(sl["effective_slippage_per_share"] * Decimal(open_qty))
                open_qty = 0
                exit_reason_final = "FAILED_BREAKOUT"
                break

            # 3. Target 1 (50% or 100% if qty < 2)
            if not t1_hit and bh >= t1_px:
                t1_hit = True
                t1_q = open_qty if open_qty < 2 else (open_qty // 2)
                sl = apply_adverse_slippage_and_tick(t1_px, side="SELL", tick_size=tick, schedule=schedule, slippage_multiplier=slippage_multiplier)
                sc_ch = calculate_order_charges(side="SELL", quantity=t1_q, fill_price=sl["fill_price"], schedule=schedule, costs_enabled=costs_enabled)
                gross_pnl_total += q2((sl["fill_price"] - fill_px) * Decimal(t1_q))
                exit_charges_total += sc_ch["total_charges_inr"]
                exit_slip_total += q2(sl["effective_slippage_per_share"] * Decimal(t1_q))
                open_qty -= t1_q
                if open_qty == 0:
                    exit_reason_final = "CLOSED_TARGET_1"
                    break

            # 4. Target 2 (remainder)
            if open_qty > 0 and bh >= t2_px:
                sl = apply_adverse_slippage_and_tick(t2_px, side="SELL", tick_size=tick, schedule=schedule, slippage_multiplier=slippage_multiplier)
                sc_ch = calculate_order_charges(side="SELL", quantity=open_qty, fill_price=sl["fill_price"], schedule=schedule, costs_enabled=costs_enabled)
                gross_pnl_total += q2((sl["fill_price"] - fill_px) * Decimal(open_qty))
                exit_charges_total += sc_ch["total_charges_inr"]
                exit_slip_total += q2(sl["effective_slippage_per_share"] * Decimal(open_qty))
                open_qty = 0
                exit_reason_final = "CLOSED_TARGET_2"
                break

            # 5. 5-completed-session time exit
            if d_dt >= max_exit_dt or sessions_held >= 5:
                sl = apply_adverse_slippage_and_tick(bc, side="SELL", tick_size=tick, schedule=schedule, slippage_multiplier=slippage_multiplier)
                sc_ch = calculate_order_charges(side="SELL", quantity=open_qty, fill_price=sl["fill_price"], schedule=schedule, costs_enabled=costs_enabled)
                gross_pnl_total += q2((sl["fill_price"] - fill_px) * Decimal(open_qty))
                exit_charges_total += sc_ch["total_charges_inr"]
                exit_slip_total += q2(sl["effective_slippage_per_share"] * Decimal(open_qty))
                open_qty = 0
                exit_reason_final = "TIME_EXIT_FIVE_SESSIONS"
                break

        total_costs = q2(buy_ch["total_charges_inr"] + exit_charges_total)
        total_slip = q2(entry_slip_inr + exit_slip_total)
        net_pnl = q2(gross_pnl_total - total_costs)
        realized_r_net = q4(net_pnl / entry_risk_inr) if entry_risk_inr > 0 else Decimal("0")

        equity = q2(equity + net_pnl)
        if equity > peak_equity:
            peak_equity = equity
        dd_inr = q2(peak_equity - equity)
        dd_pct = q4((dd_inr / peak_equity) * Decimal("100")) if peak_equity > 0 else Decimal("0")
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
            max_dd_inr = dd_inr

        trades.append({
            "symbol": sc["symbol"],
            "session_date": sd.isoformat(),
            "qty": qty,
            "entry_fill_price": float(fill_px),
            "fill_method": fill["fill_method"],
            "stop_price": float(stop_px),
            "exit_reason": exit_reason_final,
            "gap_through_stop": had_gap_stop,
            "holding_sessions": sessions_held,
            "gross_pnl_inr": float(gross_pnl_total),
            "total_costs_inr": float(total_costs),
            "total_slippage_inr": float(total_slip),
            "net_pnl_inr": float(net_pnl),
            "realized_r_net": float(realized_r_net),
            "is_net_winner": net_pnl > Decimal("0"),
        })
        sector_pnl[str(sc.get("sector_group", "UNCLASSIFIED"))] += net_pnl
        regime_pnl[regime] += net_pnl
        bk_type_pnl[str(sc.get("breakout_type", "HIGH_20D"))] += net_pnl
        score_band_pnl[str(sc.get("score_band", "GOOD_CANDIDATE"))] += net_pnl

    n_trades = len(trades)
    wins = [t for t in trades if t["is_net_winner"]]
    losses = [t for t in trades if not t["is_net_winner"]]
    gross_wins = sum(Decimal(str(t["net_pnl_inr"])) for t in wins)
    gross_losses = abs(sum(Decimal(str(t["net_pnl_inr"])) for t in losses))
    pf = float(q4(gross_wins / gross_losses)) if gross_losses > 0 else (None if n_trades == 0 else 999.0)
    win_rate = round((len(wins) / float(n_trades)) * 100.0, 2) if n_trades else 0.0
    avg_win = float(q2(gross_wins / Decimal(len(wins)))) if wins else 0.0
    avg_loss = float(q2(-gross_losses / Decimal(len(losses)))) if losses else 0.0
    tot_net = q2(sum((Decimal(str(t["net_pnl_inr"])) for t in trades), Decimal("0.00")))
    exp_inr = float(q2(tot_net / Decimal(n_trades))) if n_trades else 0.0
    exp_r = round(sum(t["realized_r_net"] for t in trades) / float(n_trades), 4) if n_trades else 0.0
    holds = [t["holding_sessions"] for t in trades]

    return {
        "parameters": {
            "slippage_multiplier": float(slippage_multiplier),
            "costs_enabled": costs_enabled,
            "diagnostic_no_cost_only": not costs_enabled,
            "fill_source_override": force_fill_source or "PREFERRED_HIERARCHY",
            "cost_schedule_version": schedule.schedule_version,
            "cost_verification_status": schedule.verification_status,
        },
        "metrics": {
            "eligible_plans": eligible_plans,
            "triggered_count": triggered_count,
            "filled_trades": n_trades,
            "trigger_rate_pct": round((triggered_count / float(eligible_plans)) * 100.0, 2) if eligible_plans else 0.0,
            "fill_rate_pct": round((filled_count / float(triggered_count)) * 100.0, 2) if triggered_count else 0.0,
            "net_win_rate_pct": win_rate,
            "avg_net_win_inr": avg_win,
            "avg_net_loss_inr": avg_loss,
            "profit_factor_net": pf,
            "expectancy_inr": exp_inr,
            "expectancy_r": exp_r,
            "mean_holding_sessions": round(sum(holds) / float(len(holds)), 2) if holds else 0.0,
            "median_holding_sessions": float(statistics.median(holds)) if holds else 0.0,
            "max_drawdown_pct": float(max_dd_pct),
            "max_drawdown_inr": float(max_dd_inr),
            "largest_loss_inr": min((t["net_pnl_inr"] for t in trades), default=0.0),
            "gap_through_stop_count": gap_through_stop_count,
            "avg_slippage_inr": round(sum(t["total_slippage_inr"] for t in trades) / float(n_trades), 2) if n_trades else 0.0,
            "avg_fees_inr": round(sum(t["total_costs_inr"] for t in trades) / float(n_trades), 2) if n_trades else 0.0,
            "total_net_pnl_inr": float(tot_net),
            "ending_equity_inr": float(equity),
            "skipped_no_chase_or_portfolio": skipped_no_chase_or_portfolio,
            "sample_size_warning": (
                "PRELIMINARY_SAMPLE_ONLY (<100 eligible setups — do NOT make profitability claims!)"
                if eligible_plans < 100
                else "SAMPLE_GE_100_REQUIRES_OUT_OF_SAMPLE_VALIDATION"
            ),
        },
        "breakdowns": {
            "no_trade_reasons": dict(no_trade_reasons),
            "by_sector_net_pnl": {k: float(q2(v)) for k, v in sector_pnl.items()},
            "by_regime_net_pnl": {k: float(q2(v)) for k, v in regime_pnl.items()},
            "by_breakout_type_net_pnl": {k: float(q2(v)) for k, v in bk_type_pnl.items()},
            "by_score_band_net_pnl": {k: float(q2(v)) for k, v in score_band_pnl.items()},
        },
        "trades": trades,
    }


def run_execution_sensitivity_suite(
    *,
    scenarios: list[dict[str, Any]],
    schedule: CostScheduleSnapshot,
    cfg: Phase5Config,
    reference_capital_inr: Decimal = Decimal("300000.00"),
) -> dict[str, Any]:
    """Run all mandatory Section 16.2 sensitivity variants: 1.0x/1.5x/2.0x slippage, fill source & diagnostic no-cost."""
    return {
        "baseline_1_0x_slippage": run_single_replay(
            scenarios=scenarios, schedule=schedule, cfg=cfg, reference_capital_inr=reference_capital_inr,
            slippage_multiplier=Decimal("1.0"), costs_enabled=True,
        ),
        "stress_1_5x_slippage": run_single_replay(
            scenarios=scenarios, schedule=schedule, cfg=cfg, reference_capital_inr=reference_capital_inr,
            slippage_multiplier=Decimal("1.5"), costs_enabled=True,
        ),
        "stress_2_0x_slippage": run_single_replay(
            scenarios=scenarios, schedule=schedule, cfg=cfg, reference_capital_inr=reference_capital_inr,
            slippage_multiplier=Decimal("2.0"), costs_enabled=True,
        ),
        "fill_next_15m_open_approx": run_single_replay(
            scenarios=scenarios, schedule=schedule, cfg=cfg, reference_capital_inr=reference_capital_inr,
            slippage_multiplier=Decimal("1.0"), costs_enabled=True,
            force_fill_source=FillMethod.NEXT_15M_OPEN_APPROX.value,
        ),
        "diagnostic_no_cost_not_for_claims": run_single_replay(
            scenarios=scenarios, schedule=schedule, cfg=cfg, reference_capital_inr=reference_capital_inr,
            slippage_multiplier=Decimal("1.0"), costs_enabled=False,
        ),
    }
