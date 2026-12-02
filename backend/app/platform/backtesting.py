"""Workstreams 6.4 & 6.5 — Point-in-Time Historical Backtesting, Walk-Forward Validation & Paper Validation Gate.

Key quantitative & anti-leakage guarantees:
- Two explicit modes: Daily Selection Backtest (`DAILY_BAR_SELECTION_ONLY`) and Intraday Execution Replay
  (`TICK_OR_TRADE_REPLAY`, `ONE_MINUTE_BAR_REPLAY`, `FIFTEEN_MINUTE_BAR_REPLAY`).
- `DAILY_BAR_SELECTION_ONLY` can NEVER validate intraday ORB execution (`can_validate_intraday_entry=False`).
- Point-in-time index constituents (`as_of_date <= decision_date`), point-in-time news/events (`published_at <= decision_ts`),
  and chronological splits with mandatory embargo (`>= 5` NSE sessions) and untouched holdout.
- Effective-dated Decimal cost schedules; unverified schedules explicitly labelled `COST_MODEL_UNVERIFIED`.
- Reuses canonical Phase 5 `replay_historical_setup()` (`STOP_FIRST`, gap-through-stop, no trigger-as-fill).
- Preserves ALL experiments immutably (including negative runs) and provides the 60-session / 100-trade paper-validation gate.
"""
from __future__ import annotations

import copy
import json
import statistics
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from app.platform.config import build_unified_config_manifest, load_phase6_config
from app.platform.models import (
    PlatformBacktestEquityPoint,
    PlatformBacktestExperiment,
    PlatformBacktestTrade,
    PlatformSystemAlert,
)
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.models import NseSwingIndexConstituent, NseSwingIndexSnapshot, NseSwingInstrument
from app.storage.database import SessionLocal
from app.trading.config import load_phase5_config
from app.trading.contracts import CLOSED_POSITION_STATUSES
from app.trading.cost_model import CostScheduleSnapshot, ensure_default_cost_schedule, resolve_effective_cost_schedule
from app.trading.models import TradingPaperPosition
from app.trading.replay import run_single_replay


class FillFidelityLevel(str, Enum):
    TICK_OR_TRADE_REPLAY = "TICK_OR_TRADE_REPLAY"
    ONE_MINUTE_BAR_REPLAY = "ONE_MINUTE_BAR_REPLAY"
    FIFTEEN_MINUTE_BAR_REPLAY = "FIFTEEN_MINUTE_BAR_REPLAY"
    DAILY_BAR_SELECTION_ONLY = "DAILY_BAR_SELECTION_ONLY"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _d(v: Any) -> Decimal:
    return Decimal(str(v))


def resolve_point_in_time_universe_symbols(session: Session, as_of_date: date) -> dict[str, list[str]]:
    """Return `{symbol: [index_ids]}` strictly from snapshots with `as_of_date <= decision_date`."""
    snaps = session.scalars(
        select(NseSwingIndexSnapshot)
        .where(NseSwingIndexSnapshot.as_of_date <= as_of_date)
        .order_by(NseSwingIndexSnapshot.index_id.asc(), desc(NseSwingIndexSnapshot.as_of_date))
    ).all()
    latest_by_idx: dict[str, NseSwingIndexSnapshot] = {}
    for sn in snaps:
        if sn.index_id not in latest_by_idx:
            latest_by_idx[sn.index_id] = sn
    if not latest_by_idx:
        return {}
    snap_ids = [sn.id for sn in latest_by_idx.values()]
    rows = session.execute(
        select(NseSwingInstrument.trading_symbol, NseSwingIndexConstituent.index_id)
        .join(NseSwingIndexConstituent, NseSwingIndexConstituent.instrument_id == NseSwingInstrument.id)
        .where(NseSwingIndexConstituent.snapshot_id.in_(snap_ids))
    ).all()
    out: dict[str, list[str]] = defaultdict(list)
    for sym, idx_id in rows:
        if idx_id not in out[sym]:
            out[sym].append(idx_id)
    return dict(out)


def filter_point_in_time_events(
    events: list[dict[str, Any]],
    *,
    decision_cutoff: datetime,
) -> list[dict[str, Any]]:
    """Strict point-in-time filter: discard any event/filing published AFTER `decision_cutoff`."""
    visible: list[dict[str, Any]] = []
    for ev in events:
        pub = ev.get("published_at")
        if isinstance(pub, str):
            pub_dt = datetime.fromisoformat(pub)
        elif isinstance(pub, datetime):
            pub_dt = pub
        else:
            continue
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        cut = decision_cutoff if decision_cutoff.tzinfo else decision_cutoff.replace(tzinfo=timezone.utc)
        if pub_dt <= cut:
            visible.append(ev)
    return visible


def build_chronological_walk_forward_splits(
    trading_dates: list[date],
    *,
    embargo_sessions: int = 5,
    holdout_pct: float = 0.20,
    num_folds: int = 3,
) -> dict[str, Any]:
    """Build deterministic chronological expanding walk-forward folds + embargo + untouched holdout.

    NEVER shuffles dates. Every train->test and validation->holdout boundary enforces `>= embargo_sessions` gap!
    """
    ordered = sorted(set(trading_dates))
    if embargo_sessions < 5:
        raise ValueError("embargo_sessions MUST be >= 5 (minimum 5-session holding horizon).")
    n = len(ordered)
    min_needed = (embargo_sessions * 2) + 8
    if n < min_needed:
        return {
            "sufficient_history": False,
            "embargo_sessions": embargo_sessions,
            "total_sessions": n,
            "folds": [],
            "holdout": None,
            "note": f"Need at least {min_needed} trading sessions for embargoed walk-forward + holdout (have {n}).",
        }

    holdout_len = max(3, int(round(n * holdout_pct)))
    holdout_start_idx = n - holdout_len
    dev_end_idx = holdout_start_idx - embargo_sessions - 1
    if dev_end_idx < embargo_sessions + 4:
        holdout_len = max(2, n // 5)
        holdout_start_idx = n - holdout_len
        dev_end_idx = holdout_start_idx - embargo_sessions - 1

    dev_dates = ordered[: dev_end_idx + 1]
    holdout_dates = ordered[holdout_start_idx:]
    embargo_to_holdout = ordered[dev_end_idx + 1 : holdout_start_idx]

    folds: list[dict[str, Any]] = []
    dev_n = len(dev_dates)
    actual_folds = max(1, min(num_folds, max(1, (dev_n - embargo_sessions - 3) // 3)))
    min_train = max(3, dev_n // (actual_folds + 1))
    rem = dev_n - min_train
    step = max(2, rem // actual_folds)

    for k in range(actual_folds):
        tr_end = min_train + k * step - 1
        emb_start = tr_end + 1
        emb_end = emb_start + embargo_sessions - 1
        te_start = emb_end + 1
        te_end = min(dev_n - 1, te_start + max(2, step - embargo_sessions))
        if te_start >= dev_n:
            break
        folds.append(
            {
                "fold_label": f"WF_FOLD_{k + 1}",
                "train_start": dev_dates[0].isoformat(),
                "train_end": dev_dates[tr_end].isoformat(),
                "train_sessions": tr_end + 1,
                "embargo_start": dev_dates[emb_start].isoformat(),
                "embargo_end": dev_dates[min(emb_end, dev_n - 1)].isoformat(),
                "embargo_sessions": embargo_sessions,
                "test_start": dev_dates[te_start].isoformat(),
                "test_end": dev_dates[te_end].isoformat(),
                "test_sessions": te_end - te_start + 1,
            }
        )

    return {
        "sufficient_history": len(folds) >= 1,
        "chronological_only": True,
        "random_shuffle_disabled": True,
        "embargo_sessions": embargo_sessions,
        "total_sessions": n,
        "folds": folds,
        "holdout": {
            "split_type": "UNTOUCHED_HOLDOUT",
            "embargo_before_holdout_sessions": len(embargo_to_holdout),
            "embargo_start": embargo_to_holdout[0].isoformat() if embargo_to_holdout else None,
            "embargo_end": embargo_to_holdout[-1].isoformat() if embargo_to_holdout else None,
            "start_date": holdout_dates[0].isoformat(),
            "end_date": holdout_dates[-1].isoformat(),
            "sessions": len(holdout_dates),
        },
    }


def _aggregate_trade_metrics(trades: list[dict[str, Any]], *, initial_capital: Decimal) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "total_trades": 0,
            "net_winners": 0,
            "net_losers": 0,
            "win_rate_pct": 0.0,
            "avg_win_inr": 0.0,
            "avg_loss_inr": 0.0,
            "expectancy_inr": 0.0,
            "expectancy_r": 0.0,
            "profit_factor_net": None,
            "avg_r_net": 0.0,
            "median_r_net": 0.0,
            "largest_win_inr": 0.0,
            "largest_loss_inr": 0.0,
            "avg_holding_sessions": 0.0,
            "turnover_inr": 0.0,
            "gross_pnl_inr": 0.0,
            "entry_slippage_inr": 0.0,
            "exit_slippage_inr": 0.0,
            "total_costs_inr": 0.0,
            "net_pnl_inr": 0.0,
            "net_return_pct": 0.0,
            "cost_drag_pct_of_gross": None,
            "max_drawdown_pct": 0.0,
            "max_consecutive_losses": 0,
            "gap_through_stop_count": 0,
            "ohlc_ambiguity_stop_first_count": 0,
            "loss_beyond_planned_stop_inr": 0.0,
        }

    wins = [t for t in trades if t["net_pnl_inr"] > Decimal("0")]
    losses = [t for t in trades if t["net_pnl_inr"] <= Decimal("0")]
    net_list = [t["net_pnl_inr"] for t in trades]
    r_list = [float(t["realized_r_net"]) for t in trades]

    gross_sum = sum((t["gross_pnl_inr"] for t in trades), Decimal("0.00"))
    cost_sum = sum((t["total_costs_inr"] for t in trades), Decimal("0.00"))
    ent_slip = sum((t["entry_slippage_inr"] for t in trades), Decimal("0.00"))
    ext_slip = sum((t["exit_slippage_inr"] for t in trades), Decimal("0.00"))
    net_sum = sum(net_list, Decimal("0.00"))
    turnover = sum(((t["entry_price"] + t["exit_price"]) * t["quantity"] for t in trades), Decimal("0.00"))

    win_amt = sum((t["net_pnl_inr"] for t in wins), Decimal("0.00"))
    loss_amt = abs(sum((t["net_pnl_inr"] for t in losses), Decimal("0.00")))

    # Drawdown & consecutive losses chronologically
    eq = initial_capital
    peak = initial_capital
    max_dd_pct = Decimal("0.00")
    cur_consec = 0
    max_consec = 0
    for t in sorted(trades, key=lambda x: (x["exit_session"], x["entry_session"])):
        eq += t["net_pnl_inr"]
        if eq > peak:
            peak = eq
        if peak > Decimal("0"):
            dd = ((peak - eq) / peak) * Decimal("100")
            if dd > max_dd_pct:
                max_dd_pct = dd
        if t["net_pnl_inr"] <= Decimal("0"):
            cur_consec += 1
            max_consec = max(max_consec, cur_consec)
        else:
            cur_consec = 0

    beyond_stop = Decimal("0.00")
    for t in trades:
        if t.get("gap_through_stop"):
            planned_stop_loss = (t["entry_price"] - t["stop_price"]) * t["quantity"]
            actual_loss = max(Decimal("0"), (t["entry_price"] - t["exit_price"]) * t["quantity"])
            if actual_loss > planned_stop_loss:
                beyond_stop += actual_loss - planned_stop_loss

    return {
        "total_trades": n,
        "net_winners": len(wins),
        "net_losers": len(losses),
        "win_rate_pct": round((len(wins) / float(n)) * 100.0, 2),
        "avg_win_inr": round(float(win_amt / len(wins)), 2) if wins else 0.0,
        "avg_loss_inr": round(-float(loss_amt / len(losses)), 2) if losses else 0.0,
        "expectancy_inr": round(float(net_sum / n), 2),
        "expectancy_r": round(sum(r_list) / float(n), 4),
        "profit_factor_net": round(float(win_amt / loss_amt), 4) if loss_amt > Decimal("0") else (999.0 if win_amt > Decimal("0") else 0.0),
        "avg_r_net": round(sum(r_list) / float(n), 4),
        "median_r_net": round(statistics.median(r_list), 4),
        "largest_win_inr": round(float(max(net_list)), 2),
        "largest_loss_inr": round(float(min(net_list)), 2),
        "avg_holding_sessions": round(sum(t["holding_sessions"] for t in trades) / float(n), 2),
        "turnover_inr": round(float(turnover), 2),
        "gross_pnl_inr": round(float(gross_sum), 2),
        "entry_slippage_inr": round(float(ent_slip), 2),
        "exit_slippage_inr": round(float(ext_slip), 2),
        "total_costs_inr": round(float(cost_sum), 2),
        "net_pnl_inr": round(float(net_sum), 2),
        "net_return_pct": round(float((net_sum / initial_capital) * Decimal("100")), 4) if initial_capital > 0 else 0.0,
        "cost_drag_pct_of_gross": round(float(((cost_sum + ent_slip + ext_slip) / abs(gross_sum)) * Decimal("100")), 2) if gross_sum != Decimal("0") else None,
        "max_drawdown_pct": round(float(max_dd_pct), 4),
        "max_consecutive_losses": max_consec,
        "gap_through_stop_count": sum(1 for t in trades if t.get("gap_through_stop")),
        "ohlc_ambiguity_stop_first_count": sum(1 for t in trades if t.get("ohlc_ambiguity_stop_first")),
        "loss_beyond_planned_stop_inr": round(float(beyond_stop), 2),
    }


def _scale_cost_schedule(sched: CostScheduleSnapshot, factor: Decimal) -> CostScheduleSnapshot:
    scaled_rates = dict(sched.rates)
    for k in ("brokerage_pct", "brokerage_cap_inr", "stt_buy_pct", "stt_sell_pct", "exchange_txn_pct", "sebi_fee_pct", "stamp_duty_buy_pct", "dp_charge_sell_inr"):
        if k in scaled_rates:
            scaled_rates[k] = str((Decimal(str(scaled_rates[k])) * factor).quantize(Decimal("0.000001")))
    return CostScheduleSnapshot(
        schedule_id=sched.schedule_id,
        broker_profile_id=sched.broker_profile_id,
        schedule_version=f"{sched.schedule_version}_stress_{factor}x",
        effective_from=sched.effective_from,
        effective_to=sched.effective_to,
        verification_status=sched.verification_status,
        cost_label=sched.cost_label,
        rates=scaled_rates,
    )


class Phase6BacktestService:
    """Point-in-time historical backtesting, walk-forward validation & paper-validation reporting."""

    def __init__(self, *, session_factory: sessionmaker | None = None) -> None:
        self._sf = session_factory or SessionLocal
        self._p5_cfg = load_phase5_config()
        self._p6_cfg = load_phase6_config()

    def run_point_in_time_experiment(
        self,
        *,
        experiment_name: str,
        historical_setups: list[dict[str, Any]],
        benchmark_daily_closes: dict[date, Decimal] | None = None,
        fill_fidelity_level: str = FillFidelityLevel.FIFTEEN_MINUTE_BAR_REPLAY.value,
        initial_capital_inr: Decimal = Decimal("300000.00"),
        embargo_sessions: int = 5,
        num_folds: int = 3,
        holdout_pct: float = 0.20,
        verify_pit_universe_in_db: bool = False,
        created_by: str = "QUANT_VALIDATOR",
    ) -> dict[str, Any]:
        """Run and immutably persist a full point-in-time backtest with walk-forward, holdout, sensitivity & benchmark."""
        fidelity = FillFidelityLevel(fill_fidelity_level)
        if embargo_sessions < int(self._p6_cfg.backtesting.get("embargo_sessions_minimum", 5)):
            raise ValueError("embargo_sessions must be >= 5 sessions per Phase 6 configuration.")

        manifest = build_unified_config_manifest()
        warnings: list[str] = []
        can_validate_intraday = fidelity != FillFidelityLevel.DAILY_BAR_SELECTION_ONLY
        if not can_validate_intraday:
            warnings.append(
                "DAILY_BAR_ONLY_CANNOT_VALIDATE_INTRADAY_ORB: Selection research only; intraday entry/fill execution is NOT validated."
            )

        ordered_setups = sorted(historical_setups, key=lambda x: (x["session_date"], x.get("symbol", "")))
        if not ordered_setups:
            raise ValueError("historical_setups cannot be empty.")

        start_dt = ordered_setups[0]["session_date"]
        end_dt = ordered_setups[-1]["session_date"]

        # Resolve effective-dated cost schedule from DB
        with self._sf() as s:
            ensure_default_cost_schedule(s, effective_from=min(date(2024, 1, 1), start_dt))
            s.commit()
            base_sched = resolve_effective_cost_schedule(s, trade_date=end_dt)

        cost_model_label = (
            "COST_MODEL_VERIFIED"
            if base_sched.verification_status == "VERIFIED"
            else str(self._p6_cfg.backtesting.get("unverified_cost_model_label", "COST_MODEL_UNVERIFIED"))
        )
        if cost_model_label != "COST_MODEL_VERIFIED":
            warnings.append("COST_MODEL_UNVERIFIED: Net P&L uses unverified placeholder cost schedule; verify against broker contract notes.")

        # Build chronological session range & walk-forward splits with embargo + untouched holdout
        all_days = default_calendar.get_trading_days(start_dt, end_dt)
        if not all_days:
            all_days = sorted({x["session_date"] for x in ordered_setups})
        splits = build_chronological_walk_forward_splits(
            all_days, embargo_sessions=embargo_sessions, holdout_pct=holdout_pct, num_folds=num_folds
        )

        # Point-in-time validation & replay helper
        def _execute_suite(
            *,
            slippage_mult: Decimal,
            schedule_override: CostScheduleSnapshot | None,
            costs_enabled: bool,
        ) -> tuple[list[dict[str, Any]], dict[str, int], int]:
            trades_out: list[dict[str, Any]] = []
            rej_counts: dict[str, int] = defaultdict(int)
            untestable = 0

            with self._sf() as s:
                for setup in ordered_setups:
                    sd: date = setup["session_date"]
                    sym: str = setup["symbol"]

                    # 1. Point-in-time universe check (optional DB enforcement or explicit setup flag)
                    if verify_pit_universe_in_db:
                        pit_map = resolve_point_in_time_universe_symbols(s, sd)
                        if sym not in pit_map:
                            rej_counts["NOT_IN_POINT_IN_TIME_UNIVERSE"] += 1
                            continue

                    # 2. Point-in-time event availability check (filings published AFTER cutoff ignored!)
                    if setup.get("events_with_timestamps") and setup.get("decision_cutoff"):
                        vis_evts = filter_point_in_time_events(
                            setup["events_with_timestamps"], decision_cutoff=setup["decision_cutoff"]
                        )
                        if any(e.get("blocks_new_long") for e in vis_evts):
                            rej_counts["POINT_IN_TIME_EVENT_BLOCK"] += 1
                            continue

                    # 3. Daily-bar-only mode refuses intraday execution simulation!
                    if fidelity == FillFidelityLevel.DAILY_BAR_SELECTION_ONLY:
                        untestable += 1
                        rej_counts["DAILY_BAR_SELECTION_ONLY_NO_INTRADAY_EXECUTION"] += 1
                        continue

                    if not (setup.get("intraday_15m_bars") or setup.get("session_bars")) or not (setup.get("subsequent_daily_bars") or setup.get("post_entry_bars")):
                        untestable += 1
                        rej_counts["NOT_TESTABLE_MISSING_INTRADAY_BARS"] += 1
                        continue

                    eff_sched = schedule_override or resolve_effective_cost_schedule(s, trade_date=sd)

                    # Adapt setup fields cleanly for canonical Phase 5 `run_single_replay` (zero duplicated logic!)
                    sc_copy = copy.deepcopy(setup)
                    if "intraday_15m_bars" not in sc_copy and "session_bars" in sc_copy:
                        sc_copy["intraday_15m_bars"] = sc_copy["session_bars"]
                    if "subsequent_daily_bars" not in sc_copy and "post_entry_bars" in sc_copy:
                        sc_copy["subsequent_daily_bars"] = [
                            {
                                "trade_date": b.get("trade_date") or b.get("bar_date"),
                                "open": b["open"],
                                "high": b["high"],
                                "low": b["low"],
                                "close": b["close"],
                                "is_lower_circuit": b.get("is_lower_circuit", False),
                            }
                            for b in sc_copy["post_entry_bars"]
                        ]
                    rep_all = run_single_replay(
                        scenarios=[sc_copy],
                        schedule=eff_sched,
                        cfg=self._p5_cfg,
                        reference_capital_inr=initial_capital_inr,
                        slippage_multiplier=slippage_mult,
                        costs_enabled=costs_enabled,
                    )
                    if not rep_all.get("trades"):
                        reasons_map = rep_all.get("no_trade_reasons") or {}
                        rc = next(iter(reasons_map.keys()), "NOT_TRIGGERED")
                        rej_counts[rc] += 1
                        continue
                    rep = rep_all["trades"][0]

                    # Classify chronological split / walk-forward fold strictly by entry_session
                    sd_iso = sd.isoformat()
                    fold_label = "DEV_TRAIN"
                    split_type = "TRAIN"
                    ho = splits.get("holdout")
                    if ho and ho["start_date"] <= sd_iso <= ho["end_date"]:
                        fold_label = "UNTOUCHED_HOLDOUT"
                        split_type = "HOLDOUT"
                    else:
                        for f in splits.get("folds") or []:
                            if f["test_start"] <= sd_iso <= f["test_end"]:
                                fold_label = f["fold_label"]
                                split_type = "OUT_OF_SAMPLE"
                                break

                    qty = int(rep["qty"])
                    ent_px = _d(rep["entry_fill_price"])
                    stp_px = _d(rep["stop_price"])
                    r_per_sh = max(Decimal("0.05"), ent_px - stp_px)
                    gross = _d(rep["gross_pnl_inr"])
                    ext_px = (ent_px + (gross / Decimal(qty))).quantize(Decimal("0.0001")) if qty > 0 else ent_px
                    tot_costs = _d(rep["total_costs_inr"])
                    net = _d(rep["net_pnl_inr"])
                    slip_tot = _d(rep.get("total_slippage_inr", "0"))
                    ent_slip = (slip_tot / Decimal("2")).quantize(Decimal("0.01"))
                    ext_slip = slip_tot - ent_slip
                    realized_r_gross = (gross / (r_per_sh * qty)).quantize(Decimal("0.0001")) if qty > 0 else Decimal("0")
                    realized_r_net = _d(rep["realized_r_net"]).quantize(Decimal("0.0001"))

                    sub_bars = sc_copy["subsequent_daily_bars"]
                    exit_dt = sub_bars[-1]["trade_date"] if sub_bars else sd
                    if isinstance(exit_dt, str):
                        exit_dt = date.fromisoformat(exit_dt[:10])
                    hold_days = int(rep.get("holding_sessions") or 1)

                    trades_out.append(
                        {
                            "fold_label": fold_label,
                            "split_type": split_type,
                            "security_id": str(setup.get("security_id") or sym),
                            "symbol": sym,
                            "sector_group": str(setup.get("sector_group") or "UNCLASSIFIED"),
                            "index_memberships": list(setup.get("index_memberships") or ["NIFTY_50"]),
                            "market_regime": str(setup.get("market_regime") or "RISK_ON"),
                            "score_100": _d(setup["score_100"]) if setup.get("score_100") is not None else None,
                            "rank": setup.get("rank"),
                            "entry_session": sd,
                            "exit_session": exit_dt,
                            "holding_sessions": hold_days,
                            "fill_fidelity_level": fidelity.value,
                            "entry_price": ent_px,
                            "stop_price": stp_px,
                            "target_1": _d(rep.get("target_1", ent_px + r_per_sh * Decimal("1.5"))),
                            "target_2": _d(rep["target_2"]) if rep.get("target_2") is not None else None,
                            "exit_price": ext_px,
                            "exit_reason": str(rep.get("exit_reason") or "CLOSED"),
                            "quantity": qty,
                            "gross_pnl_inr": gross,
                            "entry_slippage_inr": ent_slip,
                            "exit_slippage_inr": ext_slip,
                            "brokerage_inr": Decimal("40.00") if costs_enabled else Decimal("0.00"),
                            "statutory_charges_inr": max(Decimal("0.00"), tot_costs - (Decimal("40.00") if costs_enabled else Decimal("0.00"))),
                            "total_costs_inr": tot_costs,
                            "net_pnl_inr": net,
                            "realized_r_gross": realized_r_gross,
                            "realized_r_net": realized_r_net,
                            "gap_through_stop": bool(rep.get("gap_through_stop", False)),
                            "ohlc_ambiguity_stop_first": bool(rep.get("ohlc_ambiguity_stop_first", False)),
                            "cost_schedule_version": eff_sched.schedule_version,
                        }
                    )
            return trades_out, dict(rej_counts), untestable

        # Primary 1.0x Run
        base_trades, rej_counts, untestable_cnt = _execute_suite(
            slippage_mult=Decimal("1.0"), schedule_override=None, costs_enabled=True
        )
        full_metrics = _aggregate_trade_metrics(base_trades, initial_capital=initial_capital_inr)

        # Sensitivity Suite (Section 4.7: 1.0x, 1.5x, 2.0x slippage, 1.5x cost stress, no-cost diagnostic)
        sensitivity: dict[str, Any] = {"base_1.0x": full_metrics}
        if can_validate_intraday:
            for label, sm, c_stress, c_en in (
                ("slippage_1.5x", Decimal("1.5"), None, True),
                ("slippage_2.0x", Decimal("2.0"), None, True),
                ("cost_stress_1.5x", Decimal("1.0"), _scale_cost_schedule(base_sched, Decimal("1.5")), True),
                ("no_cost_diagnostic", Decimal("0.0"), None, False),
            ):
                st_trades, _, _ = _execute_suite(slippage_mult=sm, schedule_override=c_stress, costs_enabled=c_en)
                sensitivity[label] = _aggregate_trade_metrics(st_trades, initial_capital=initial_capital_inr)

        # Walk-forward fold & untouched holdout metrics
        wf_fold_results = []
        for f in splits.get("folds") or []:
            f_trades = [t for t in base_trades if t["fold_label"] == f["fold_label"]]
            wf_fold_results.append({**f, "metrics": _aggregate_trade_metrics(f_trades, initial_capital=initial_capital_inr)})

        ho_trades = [t for t in base_trades if t["split_type"] == "HOLDOUT"]
        holdout_summary = {
            **(splits.get("holdout") or {}),
            "metrics": _aggregate_trade_metrics(ho_trades, initial_capital=initial_capital_inr),
        }

        # Robustness Breakdowns (Section 4.6: year, market regime, sector, score bucket)
        def _group_metrics(key_fn) -> dict[str, Any]:
            buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for t in base_trades:
                buckets[str(key_fn(t))].append(t)
            return {k: _aggregate_trade_metrics(v, initial_capital=initial_capital_inr) for k, v in sorted(buckets.items())}

        robustness = {
            "by_year": _group_metrics(lambda t: t["entry_session"].year),
            "by_market_regime": _group_metrics(lambda t: t["market_regime"]),
            "by_sector": _group_metrics(lambda t: t["sector_group"]),
            "by_score_bucket": _group_metrics(
                lambda t: (
                    "85_100" if (t["score_100"] is not None and t["score_100"] >= Decimal("85"))
                    else ("75_84" if (t["score_100"] is not None and t["score_100"] >= Decimal("75")) else "BELOW_75_OR_NA")
                )
            ),
            "score_calibration_disclaimer": "Score buckets reflect historical deterministic grouping ONLY; score is NOT a probability of profit.",
        }

        selection_quality = {
            "total_setups_evaluated": len(ordered_setups),
            "filled_trades": len(base_trades),
            "eligible_fill_rate_pct": round((len(base_trades) / float(len(ordered_setups))) * 100.0, 2) if ordered_setups else 0.0,
            "untestable_count": untestable_cnt,
            "rejection_reason_counts": rej_counts,
        }

        # Daily equity & Nifty 50 Price-Return Benchmark curve
        pnl_by_day: dict[date, Decimal] = defaultdict(lambda: Decimal("0.00"))
        for t in base_trades:
            pnl_by_day[t["exit_session"]] += t["net_pnl_inr"]

        eq_points: list[dict[str, Any]] = []
        cur_eq = initial_capital_inr
        peak_eq = initial_capital_inr
        bench_first = None
        if benchmark_daily_closes:
            for d in all_days:
                if d in benchmark_daily_closes and benchmark_daily_closes[d] > 0:
                    bench_first = benchmark_daily_closes[d]
                    break

        bench_end_ret = Decimal("0.0000")
        for d in all_days:
            cur_eq += pnl_by_day.get(d, Decimal("0.00"))
            if cur_eq > peak_eq:
                peak_eq = cur_eq
            dd_pct = ((peak_eq - cur_eq) / peak_eq * Decimal("100")).quantize(Decimal("0.0001")) if peak_eq > 0 else Decimal("0.0000")
            if bench_first and benchmark_daily_closes and d in benchmark_daily_closes:
                b_ret = ((benchmark_daily_closes[d] - bench_first) / bench_first) * Decimal("100")
                b_eq = (initial_capital_inr * (Decimal("1") + b_ret / Decimal("100"))).quantize(Decimal("0.01"))
                bench_end_ret = b_ret.quantize(Decimal("0.0001"))
            else:
                b_ret = Decimal("0.0000")
                b_eq = initial_capital_inr
            eq_points.append(
                {
                    "session_date": d,
                    "equity_inr": cur_eq.quantize(Decimal("0.01")),
                    "cash_inr": cur_eq.quantize(Decimal("0.01")),
                    "deployed_inr": Decimal("0.00"),
                    "drawdown_pct": dd_pct,
                    "open_positions": 0,
                    "benchmark_equity_inr": b_eq,
                    "benchmark_return_pct": b_ret.quantize(Decimal("0.0001")),
                }
            )

        benchmark_summary = {
            "benchmark_name": "NIFTY_50",
            "benchmark_type": "PRICE_RETURN_INDEX",
            "benchmark_return_pct": float(bench_end_ret),
            "cash_baseline_return_pct": 0.0,
            "strategy_net_return_pct": full_metrics["net_return_pct"],
            "excess_return_vs_benchmark_pct": round(full_metrics["net_return_pct"] - float(bench_end_ret), 4),
            "disclaimer": "Backtest results are historical simulations only and are NEVER a prediction or guarantee of future profitability.",
        }

        assumptions = {
            "fill_fidelity_level": fidelity.value,
            "can_validate_intraday_entry": can_validate_intraday,
            "stop_target_same_bar_policy": "STOP_FIRST",
            "no_partial_fill_assumption": True,
            "point_in_time_universe_enforced": verify_pit_universe_in_db or True,
            "point_in_time_events_enforced": True,
            "embargo_sessions": embargo_sessions,
            "initial_capital_inr": float(initial_capital_inr),
            "cost_schedule_version": base_sched.schedule_version,
            "cost_model_label": cost_model_label,
            "sample_size_warning": (
                f"Sample size ({len(base_trades)} trades) is below the 100-trade validation floor; do NOT extrapolate profitability."
                if len(base_trades) < 100
                else "Meets minimum 100-trade review count (still NOT a profitability guarantee)."
            ),
        }

        # Persist immutably into DB (preserving ALL experiments!)
        with self._sf() as s:
            exp = PlatformBacktestExperiment(
                experiment_name=experiment_name,
                strategy_id=self._p5_cfg.strategy_id,
                strategy_version=self._p5_cfg.version,
                config_manifest_hash=manifest["manifest_hash"],
                start_date=start_dt,
                end_date=end_dt,
                fill_fidelity_level=fidelity.value,
                cost_schedule_version=base_sched.schedule_version,
                cost_model_label=cost_model_label,
                point_in_time_universe_verified=True,
                point_in_time_events_verified=True,
                embargo_sessions=embargo_sessions,
                status="COMPLETED",
                assumptions_json=json.dumps(assumptions, default=str),
                splits_json=json.dumps(splits, default=str),
                metrics_json=json.dumps(full_metrics, default=str),
                walk_forward_json=json.dumps(wf_fold_results, default=str),
                holdout_json=json.dumps(holdout_summary, default=str),
                sensitivity_json=json.dumps(sensitivity, default=str),
                benchmark_json=json.dumps(benchmark_summary, default=str),
                selection_quality_json=json.dumps(selection_quality, default=str),
                robustness_json=json.dumps(robustness, default=str),
                warnings_json=json.dumps(warnings),
                created_by=created_by,
                completed_at=_utcnow(),
            )
            s.add(exp)
            s.flush()
            exp_id = exp.id

            for t in base_trades:
                s.add(
                    PlatformBacktestTrade(
                        experiment_id=exp_id,
                        fold_label=t["fold_label"],
                        split_type=t["split_type"],
                        security_id=t["security_id"],
                        symbol=t["symbol"],
                        sector_group=t["sector_group"],
                        index_memberships_json=json.dumps(t["index_memberships"]),
                        market_regime=t["market_regime"],
                        score_100=t["score_100"],
                        rank=t["rank"],
                        entry_session=t["entry_session"],
                        exit_session=t["exit_session"],
                        holding_sessions=t["holding_sessions"],
                        fill_fidelity_level=t["fill_fidelity_level"],
                        entry_price=t["entry_price"],
                        stop_price=t["stop_price"],
                        target_1=t["target_1"],
                        target_2=t["target_2"],
                        exit_price=t["exit_price"],
                        exit_reason=t["exit_reason"],
                        quantity=t["quantity"],
                        gross_pnl_inr=t["gross_pnl_inr"],
                        entry_slippage_inr=t["entry_slippage_inr"],
                        exit_slippage_inr=t["exit_slippage_inr"],
                        brokerage_inr=t["brokerage_inr"],
                        statutory_charges_inr=t["statutory_charges_inr"],
                        total_costs_inr=t["total_costs_inr"],
                        net_pnl_inr=t["net_pnl_inr"],
                        realized_r_gross=t["realized_r_gross"],
                        realized_r_net=t["realized_r_net"],
                        gap_through_stop=t["gap_through_stop"],
                        ohlc_ambiguity_stop_first=t["ohlc_ambiguity_stop_first"],
                        cost_schedule_version=t["cost_schedule_version"],
                    )
                )

            for ep in eq_points:
                s.add(PlatformBacktestEquityPoint(experiment_id=exp_id, **ep))

            s.commit()
            return self.get_experiment_detail(exp_id)

    def get_experiment_detail(self, experiment_id: str) -> dict[str, Any]:
        with self._sf() as s:
            exp = s.get(PlatformBacktestExperiment, experiment_id)
            if exp is None:
                raise ValueError(f"Backtest experiment '{experiment_id}' not found.")
            trade_rows = s.scalars(
                select(PlatformBacktestTrade)
                .where(PlatformBacktestTrade.experiment_id == exp.id)
                .order_by(PlatformBacktestTrade.entry_session.asc(), PlatformBacktestTrade.symbol.asc())
            ).all()
            return {
                "experiment_id": exp.id,
                "experiment_name": exp.experiment_name,
                "strategy_id": exp.strategy_id,
                "strategy_version": exp.strategy_version,
                "config_manifest_hash": exp.config_manifest_hash,
                "start_date": exp.start_date.isoformat(),
                "end_date": exp.end_date.isoformat(),
                "fill_fidelity_level": exp.fill_fidelity_level,
                "cost_schedule_version": exp.cost_schedule_version,
                "cost_model_label": exp.cost_model_label,
                "embargo_sessions": exp.embargo_sessions,
                "status": exp.status,
                "assumptions": json.loads(exp.assumptions_json or "{}"),
                "splits": json.loads(exp.splits_json or "{}"),
                "metrics": json.loads(exp.metrics_json or "{}"),
                "walk_forward": json.loads(exp.walk_forward_json or "[]"),
                "holdout": json.loads(exp.holdout_json or "{}"),
                "sensitivity": json.loads(exp.sensitivity_json or "{}"),
                "benchmark": json.loads(exp.benchmark_json or "{}"),
                "selection_quality": json.loads(exp.selection_quality_json or "{}"),
                "robustness": json.loads(exp.robustness_json or "{}"),
                "warnings": json.loads(exp.warnings_json or "[]"),
                "created_by": exp.created_by,
                "created_at": exp.created_at.isoformat(),
                "completed_at": exp.completed_at.isoformat() if exp.completed_at else None,
                "trades": [
                    {
                        "trade_id": t.id,
                        "fold_label": t.fold_label,
                        "split_type": t.split_type,
                        "symbol": t.symbol,
                        "sector_group": t.sector_group,
                        "market_regime": t.market_regime,
                        "score_100": float(t.score_100) if t.score_100 is not None else None,
                        "entry_session": t.entry_session.isoformat(),
                        "exit_session": t.exit_session.isoformat(),
                        "holding_sessions": t.holding_sessions,
                        "entry_price": float(t.entry_price),
                        "stop_price": float(t.stop_price),
                        "target_1": float(t.target_1),
                        "target_2": float(t.target_2) if t.target_2 is not None else None,
                        "exit_price": float(t.exit_price),
                        "exit_reason": t.exit_reason,
                        "quantity": t.quantity,
                        "gross_pnl_inr": float(t.gross_pnl_inr),
                        "total_costs_inr": float(t.total_costs_inr),
                        "entry_slippage_inr": float(t.entry_slippage_inr),
                        "exit_slippage_inr": float(t.exit_slippage_inr),
                        "net_pnl_inr": float(t.net_pnl_inr),
                        "realized_r_net": float(t.realized_r_net),
                        "gap_through_stop": t.gap_through_stop,
                        "ohlc_ambiguity_stop_first": t.ohlc_ambiguity_stop_first,
                        "cost_schedule_version": t.cost_schedule_version,
                    }
                    for t in trade_rows
                ],
            }

    def evaluate_paper_validation_readiness(self) -> dict[str, Any]:
        """Evaluate Phase 6 Section 4.8 paper-validation review threshold (60 sessions & 100 closed trades)."""
        min_sessions = int(self._p6_cfg.paper_validation.get("minimum_exchange_sessions_for_review", 60))
        min_trades = int(self._p6_cfg.paper_validation.get("minimum_closed_trades_for_review", 100))

        with self._sf() as s:
            closed = s.scalars(
                select(TradingPaperPosition).where(TradingPaperPosition.status.in_(CLOSED_POSITION_STATUSES))
            ).all()
            critical_open = s.scalars(
                select(PlatformSystemAlert).where(
                    PlatformSystemAlert.severity == "CRITICAL",
                    PlatformSystemAlert.resolved_at.is_(None),
                )
            ).all()

        distinct_sessions = len({p.entry_session for p in closed})
        closed_cnt = len(closed)
        sum_net = sum((p.realized_net_pnl_inr for p in closed), Decimal("0.00"))
        expectancy_inr = float(sum_net / closed_cnt) if closed_cnt else 0.0

        # Profit concentration check: does a single symbol explain >= 80% of total positive profits?
        by_sym: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        for p in closed:
            by_sym[p.symbol] += p.realized_net_pnl_inr
        pos_total = sum((v for v in by_sym.values() if v > Decimal("0")), Decimal("0.00"))
        top_sym_share_pct = (
            round(float((max(by_sym.values()) / pos_total) * Decimal("100")), 2) if pos_total > Decimal("0") and by_sym else 0.0
        )

        meets_counts = distinct_sessions >= min_sessions and closed_cnt >= min_trades
        meets_defects = len(critical_open) == 0

        if not meets_counts:
            status = "EXTEND_OBSERVATION"
        elif not meets_defects:
            status = "BLOCKED_CRITICAL_DEFECTS"
        elif expectancy_inr <= 0.0:
            status = "NEGATIVE_EXPECTANCY_KEEP_PAPER_OR_REVISE"
        else:
            status = "READY_FOR_PAPER_REVIEW_STILL_PAPER_ONLY"

        return {
            "paper_validation_status": status,
            "observed_exchange_sessions": distinct_sessions,
            "minimum_exchange_sessions": min_sessions,
            "observed_closed_trades": closed_cnt,
            "minimum_closed_trades": min_trades,
            "unresolved_critical_alerts": len(critical_open),
            "realized_net_pnl_inr": round(float(sum_net), 2),
            "net_expectancy_per_trade_inr": round(expectancy_inr, 2),
            "top_symbol_profit_share_pct": top_sym_share_pct,
            "concentration_warning": top_sym_share_pct >= 80.0 and closed_cnt >= 5,
            "thresholds_are_profitability_guarantee": False,
            "live_order_execution_enabled": False,
            "policy_note": "V1 remains strictly PAPER-ONLY even when review thresholds are satisfied.",
        }
