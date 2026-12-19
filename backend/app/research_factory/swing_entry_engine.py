"""Phase E2.2 — Genuine Intraday-Confirmed Swing Entry Discovery Engine (Variants A through H).

STRICT SCOPE LOCK (`SWING_CNC_1_TO_5_SESSIONS`):
- Daily candidates are generated strictly at session T close.
- Intraday 15-minute bars on T+1 (loaded from genuine persisted `nse_swing_intraday_bars` strictly <= discovery_end)
  are used EXCLUSIVELY for swing entry confirmation and execution timing.
- ZERO LOOKAHEAD: Confirmation is evaluated on completed bar `k`; fill price is strictly `bar[k+1].open`
  plus liquidity-tier adverse slippage. Never fills on bar `k`'s close/low.
- ZERO MIS / ZERO SAME-DAY-ONLY: Every filled trade is a long-only overnight CNC delivery position held 1..5 NSE sessions.
"""
from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.quant_research.stats_math import deflated_sharpe_ratio_prob, newey_west_mean_tstat
from app.research_factory.cost_model import (
    SWING_CANONICAL_PROFILE,
    ResearchCostEngine,
    enforce_swing_scope_lock,
    load_research_governance,
)
from app.research_factory.data_layer import ResearchMarketPanel, SymbolSeries
from app.research_factory.models import RfExperimentRegistry, RfSwingEntryStudy
from app.research_factory.placebo_engine import score_strategy_against_placebo
from app.research_factory.registry_service import (
    compute_experiment_config_hash,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
)
from app.research_factory.signal_library import PrecomputedIndicators, generate_feature_signals
from app.research_factory.strategy_zoo import run_skeptic_audit
from app.services.nse_swing.models import NseSwingInstrument, NseSwingIntradayBar

IST = ZoneInfo("Asia/Kolkata")
CUTOFF_IST = time(14, 30)  # Leave at least 3 completed 15m bars before 15:30 close for fill


@dataclass(slots=True)
class IntradayBar15m:
    bar_time_ist: time
    minutes_from_open: int
    open: float
    high: float
    low: float
    close: float
    volume: int
    vwap: float | None


@dataclass
class Intraday15mStore:
    """In-memory map of genuine historical 15-minute bars strictly bounded by discovery_end."""

    bars_by_sym_date: dict[tuple[str, date], list[IntradayBar15m]]
    dates_by_sym: dict[str, list[date]]
    tod_median_vol: dict[tuple[str, date, time], float]  # Strictly causal trailing-20-session median volume!
    total_bars: int
    symbols_count: int
    sessions_count: int
    min_date: date | None
    max_date: date | None


def load_genuine_15m_discovery_store(
    session: Session,
    *,
    allowed_symbols: set[str],
    start_date: date,
    end_date: date,
) -> Intraday15mStore:
    """Load real persisted 15m bars strictly inside [start_date, end_date] (never touching sealed holdout)."""
    inst_map = {
        iid: sym
        for iid, sym in session.execute(select(NseSwingInstrument.id, NseSwingInstrument.trading_symbol)).all()
        if sym in allowed_symbols
    }
    if not inst_map:
        return Intraday15mStore({}, {}, {}, 0, 0, 0, None, None)

    sql_lo = datetime(start_date.year, start_date.month, start_date.day, tzinfo=IST) - timedelta(days=1)
    sql_hi = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=IST) + timedelta(days=1)
    rows = session.execute(
        select(
            NseSwingIntradayBar.instrument_id,
            NseSwingIntradayBar.bar_start,
            NseSwingIntradayBar.open,
            NseSwingIntradayBar.high,
            NseSwingIntradayBar.low,
            NseSwingIntradayBar.close,
            NseSwingIntradayBar.volume,
            NseSwingIntradayBar.vwap,
        )
        .where(
            NseSwingIntradayBar.interval == "15m",
            NseSwingIntradayBar.instrument_id.in_(list(inst_map.keys())),
            NseSwingIntradayBar.bar_start >= sql_lo,
            NseSwingIntradayBar.bar_start <= sql_hi,
        )
        .order_by(NseSwingIntradayBar.instrument_id.asc(), NseSwingIntradayBar.bar_start.asc())
    ).all()

    bars_by_sym_date: dict[tuple[str, date], list[IntradayBar15m]] = {}
    all_dates: set[date] = set()
    syms_seen: set[str] = set()
    total_bars = 0

    for iid, bstart, op, hi, lo, cl, vol, vw in rows:
        dt_ist = bstart.astimezone(IST)
        td = dt_ist.date()
        if td < start_date or td > end_date:
            continue
        t_ist = dt_ist.time()
        if t_ist < time(9, 15) or t_ist > time(15, 29):
            continue
        sym = inst_map[iid]
        mins = (t_ist.hour - 9) * 60 + (t_ist.minute - 15)
        bars_by_sym_date.setdefault((sym, td), []).append(
            IntradayBar15m(
                bar_time_ist=t_ist,
                minutes_from_open=max(0, mins),
                open=float(op),
                high=float(hi),
                low=float(lo),
                close=float(cl),
                volume=int(vol or 0),
                vwap=float(vw) if vw is not None else None,
            )
        )
        all_dates.add(td)
        syms_seen.add(sym)
        total_bars += 1

    # Organize per-symbol sorted dates & compute STRICTLY CAUSAL trailing-20-session TOD median volume
    dates_by_sym: dict[str, list[date]] = {}
    for sym, td in bars_by_sym_date.keys():
        dates_by_sym.setdefault(sym, []).append(td)
    for sym in dates_by_sym:
        dates_by_sym[sym].sort()

    tod_median_vol: dict[tuple[str, date, time], float] = {}
    for sym, d_list in dates_by_sym.items():
        hist_by_bucket: dict[time, list[int]] = {}
        for td in d_list:
            day_bars = bars_by_sym_date[(sym, td)]
            # First record causal trailing median from strictly PRIOR sessions (< td)
            for b in day_bars:
                prev_vols = hist_by_bucket.get(b.bar_time_ist)
                if prev_vols and len(prev_vols) >= 5:
                    tod_median_vol[(sym, td, b.bar_time_ist)] = float(statistics.median(prev_vols[-20:]))
            # Then append today's volumes for future dates ONLY
            for b in day_bars:
                hist_by_bucket.setdefault(b.bar_time_ist, []).append(b.volume)

    return Intraday15mStore(
        bars_by_sym_date=bars_by_sym_date,
        dates_by_sym=dates_by_sym,
        tod_median_vol=tod_median_vol,
        total_bars=total_bars,
        symbols_count=len(syms_seen),
        sessions_count=len(all_dates),
        min_date=min(all_dates) if all_dates else None,
        max_date=max(all_dates) if all_dates else None,
    )


ENTRY_VARIANT_SPECS: list[dict[str, str]] = [
    {"code": "A", "name": "T+1 Regular Opening Price (09:15 Open)", "rule": "Enter at T+1 09:15 15m bar open (baseline daily-close -> next-open fill)."},
    {"code": "B", "name": "Confirmed 15m VWAP Acceptance", "rule": "Completed 15m bar k closes > running intraday VWAP & close > open; fill strictly at bar k+1 open."},
    {"code": "C", "name": "Confirmed 15m Opening-Range High (ORH) Breakout", "rule": "Completed post-09:30 15m bar k closes > 09:15-09:30 ORH; fill strictly at bar k+1 open."},
    {"code": "D", "name": "First-Hour Breakout Confirmation (> 09:15-10:15 High)", "rule": "Completed post-10:15 15m bar k closes > first-hour high (bars 0..3); fill strictly at bar k+1 open."},
    {"code": "E", "name": "Confirmed 1-Hour Close Breakout (> Prior High & VWAP)", "rule": "Completed 1-hour candle closes > prior session high AND > running VWAP; fill at next 15m bar open."},
    {"code": "F", "name": "ORH Breakout + TOD-Adjusted Relative Volume (>= 1.5x)", "rule": "Completed 15m bar k closes > ORH AND bar volume >= 1.5x causal trailing 20D same-time median; fill at bar k+1 open."},
    {"code": "G", "name": "ORH Breakout + Top-3 Sector RS Confirmation", "rule": "Daily candidate in Top-3 20D sector at T close + completed 15m bar k closes > ORH; fill at bar k+1 open."},
    {"code": "H", "name": "ORH Breakout + Market Breadth Confirmation", "rule": "Universe breadth >= 55% or post-washout rebound at T close + completed 15m bar k closes > ORH; fill at bar k+1 open."},
]


def _resolve_intraday_entry_fill(
    variant_code: str,
    day_bars: list[IntradayBar15m],
    *,
    prior_day_high: float,
    sym: str,
    entry_date: date,
    store: Intraday15mStore,
    in_top3_sector: bool,
    breadth_confirmed: bool,
) -> dict[str, Any] | None:
    """Strictly causal zero-lookahead intraday entry fill resolver.

    Returns dict(fill_price_raw, bar_traded_value_inr, delay_minutes, open_price_ref) or None if UNFILLED.
    """
    if len(day_bars) < 2:
        return None
    open_ref = day_bars[0].open
    if open_ref <= 0:
        return None

    if variant_code == "A":
        b0 = day_bars[0]
        return {
            "fill_price_raw": b0.open,
            "bar_traded_value_inr": max(1.0, b0.close * max(1, b0.volume)),
            "delay_minutes": 0,
            "open_price_ref": open_ref,
        }

    if variant_code == "G" and not in_top3_sector:
        return None
    if variant_code == "H" and not breadth_confirmed:
        return None

    orh = day_bars[0].high
    first_hour_high = max((b.high for b in day_bars[:4]), default=orh)

    cum_pv = 0.0
    cum_v = 0
    for k in range(len(day_bars) - 1):  # Must have k+1 available for next-bar execution!
        bk = day_bars[k]
        if bk.bar_time_ist > CUTOFF_IST:
            break
        tp = (bk.high + bk.low + bk.close) / 3.0
        cum_pv += tp * max(0, bk.volume)
        cum_v += max(0, bk.volume)
        running_vwap = (cum_pv / cum_v) if cum_v > 0 else (bk.vwap or tp)

        confirmed = False
        if variant_code == "B":
            # Confirmed 15m VWAP acceptance (bullish completed bar closing above running VWAP)
            confirmed = bk.close > running_vwap and bk.close > bk.open
        elif variant_code in ("C", "G", "H"):
            confirmed = k >= 1 and bk.close > orh
        elif variant_code == "D":
            confirmed = k >= 4 and bk.close > first_hour_high
        elif variant_code == "E":
            # Completed 1H candle boundary (k = 3 -> 10:15, k = 7 -> 11:15, k = 11 -> 12:15, k = 15 -> 13:15, k = 19 -> 14:15)
            confirmed = ((k + 1) % 4 == 0) and bk.close > prior_day_high and bk.close > running_vwap
        elif variant_code == "F":
            med_v = store.tod_median_vol.get((sym, entry_date, bk.bar_time_ist))
            tod_rvol = (bk.volume / med_v) if (med_v and med_v > 0) else 0.0
            confirmed = k >= 1 and bk.close > orh and tod_rvol >= 1.5

        if confirmed:
            nxt = day_bars[k + 1]
            if nxt.open <= 0:
                return None
            return {
                "fill_price_raw": nxt.open,
                "bar_traded_value_inr": max(1.0, nxt.close * max(1, nxt.volume)),
                "delay_minutes": nxt.minutes_from_open,
                "open_price_ref": open_ref,
            }
    return None


def simulate_intraday_entry_variant(
    panel: ResearchMarketPanel,
    ind: PrecomputedIndicators,
    store: Intraday15mStore,
    candidates_by_signal_date: dict[date, list[tuple[str, float]]],
    *,
    variant_code: str,
    broker_profile: str = "ZERODHA",
    max_hold_sessions: int = 5,
    stop_pct: float | None = 3.5,
    target_pct: float | None = 5.5,
    cost_multiplier: float = 1.0,
    slippage_multiplier: float = 1.0,
    total_trials_for_dsr: int = 1,
    enforce_risk_envelope_v1: bool = False,
    allowed_symbols: set[str] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Run a realistic portfolio + per-fill 1D..5D execution simulation for one intraday entry variant (A..H)."""
    enforce_swing_scope_lock(max_hold_sessions=max_hold_sessions, settlement_mode="CNC_DELIVERY")
    cost_engine = ResearchCostEngine(
        broker_profile=broker_profile.upper(),
        settlement_mode="CNC_DELIVERY",
        cost_multiplier=cost_multiplier,
        slippage_multiplier=slippage_multiplier,
    )

    lo_d = max(store.min_date, start_date) if (store.min_date and start_date) else (start_date or store.min_date)
    hi_d = min(store.max_date, end_date) if (store.max_date and end_date) else (end_date or store.max_date)
    sim_dates = [d for d in panel.trading_dates if lo_d and hi_d and lo_d <= d <= hi_d]
    if len(sim_dates) < 10:
        return {"trades": [], "metrics": {"total_trades": 0}, "cost_decomposition": {}, "regime_breakdown": {}, "equity_curve": []}

    # Build quick next-date map
    next_date_map = {sim_dates[i]: sim_dates[i + 1] for i in range(len(sim_dates) - 1)}
    prev_breadth_map: dict[date, float] = {}
    for i in range(1, len(sim_dates)):
        prev_breadth_map[sim_dates[i]] = panel.breadth_above_ema20.get(sim_dates[i - 1], 0.5)

    # 1. Measure ALL candidate fill execution analytics + subsequent 1D..5D net returns (unconstrained by portfolio slots)
    total_candidates = 0
    cand_filled = 0
    cand_unfilled = 0
    open_basis_mismatch_excluded: list[dict[str, Any]] = []
    delay_list: list[float] = []
    price_diff_bps_list: list[float] = []
    fwd_net_by_h: dict[int, list[float]] = {h: [] for h in (1, 2, 3, 4, 5)}

    # Also build resolved entry fills per entry_date for the constrained portfolio simulation
    resolved_by_entry_date: dict[date, list[dict[str, Any]]] = {}

    for sig_d in sorted(candidates_by_signal_date.keys()):
        ent_d = next_date_map.get(sig_d)
        if ent_d is None:
            continue
        top3_sec = ind.top3_sectors_by_date.get(sig_d) or set()
        br_today = panel.breadth_above_ema20.get(sig_d, 0.5)
        br_prev = prev_breadth_map.get(sig_d, 0.5)
        breadth_ok = (br_today >= 0.55) or (br_prev < 0.35 and br_today > br_prev)

        for sym, score in candidates_by_signal_date[sig_d]:
            if allowed_symbols is not None and sym not in allowed_symbols:
                continue
            day_bars = store.bars_by_sym_date.get((sym, ent_d))
            ser = panel.symbols.get(sym)
            if not day_bars or ser is None:
                continue
            s_idx = ser.date_to_idx.get(sig_d)
            e_idx = ser.date_to_idx.get(ent_d)
            if s_idx is None or e_idx is None or ser.is_circuit_day[e_idx]:
                continue
            # Defensive corporate-action price-basis parity guard: skip >2% split/demerger basis drift vs daily bar
            d_open_ref = ser.open[e_idx]
            if d_open_ref > 0 and abs(day_bars[0].open - d_open_ref) / d_open_ref > 0.02:
                open_basis_mismatch_excluded.append({
                    "symbol": sym,
                    "entry_date": ent_d.isoformat(),
                    "daily_adj_open": round(d_open_ref, 2),
                    "intraday_15m_open": round(day_bars[0].open, 2),
                    "diff_pct": round(abs(day_bars[0].open - d_open_ref) / d_open_ref * 100.0, 2),
                    "reason": "CORPORATE_ACTION_15M_DAILY_BASIS_DRIFT_GT_2PCT",
                })
                continue

            total_candidates += 1
            fill = _resolve_intraday_entry_fill(
                variant_code,
                day_bars,
                prior_day_high=ser.high[s_idx],
                sym=sym,
                entry_date=ent_d,
                store=store,
                in_top3_sector=(ser.sector_bucket in top3_sec),
                breadth_confirmed=breadth_ok,
            )
            if fill is None:
                cand_unfilled += 1
                continue

            cand_filled += 1
            delay_list.append(float(fill["delay_minutes"]))
            diff_bps = ((fill["fill_price_raw"] / fill["open_price_ref"]) - 1.0) * 10_000.0
            price_diff_bps_list.append(diff_bps)

            # Compute subsequent 1D, 2D, 3D, 4D, 5D overnight CNC net returns from actual intraday fill price
            liq = ser.liquidity_bucket[e_idx]
            qty_ref = max(1, int(45_000.0 // fill["fill_price_raw"]))
            for h in (1, 2, 3, 4, 5):
                x_idx = e_idx + h
                if x_idx < len(ser.dates):
                    cb = cost_engine.compute_round_trip(
                        quantity=qty_ref,
                        entry_price_raw=fill["fill_price_raw"],
                        exit_price_raw=ser.close[x_idx],
                        entry_date=ent_d,
                        exit_date=ser.dates[x_idx],
                        liquidity_bucket=liq,
                    )
                    fwd_net_by_h[h].append(cb.net_ret_pct)

            resolved_by_entry_date.setdefault(ent_d, []).append({
                "symbol": sym,
                "score": score,
                "signal_date": sig_d,
                "entry_date": ent_d,
                "fill_price_raw": fill["fill_price_raw"],
                "bar_traded_value_inr": fill["bar_traded_value_inr"],
                "delay_minutes": fill["delay_minutes"],
                "open_price_ref": fill["open_price_ref"],
            })

    # 2. Portfolio-Level CNC Swing Simulation (Exploratory 5pos/15% OR Enforced Risk Envelope V1)
    initial_capital = 300_000.0
    max_pos_limit = 3 if enforce_risk_envelope_v1 else 5
    max_pos_wt = 0.25 if enforce_risk_envelope_v1 else 0.15
    min_notional_floor = 10_000.0 if enforce_risk_envelope_v1 else 5_000.0
    target_risk_pct = 0.35 if enforce_risk_envelope_v1 else None
    hard_risk_pct = 0.50 if enforce_risk_envelope_v1 else None
    agg_risk_pct = 1.00 if enforce_risk_envelope_v1 else None
    eff_stop_pct = float(stop_pct) if stop_pct else 3.5

    cash = initial_capital
    unsettled_cash: dict[date, float] = {}
    open_positions: list[dict[str, Any]] = []
    closed_trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    partial_fills_count = 0
    skipped = {
        "max_positions": 0,
        "sector_cap": 0,
        "insufficient_cash": 0,
        "duplicate_symbol": 0,
        "max_aggregate_open_risk_cap": 0,
        "below_min_order_notional": 0,
    }
    cost_totals = {k: 0.0 for k in ("brokerage", "stt", "exchange_txn", "ipft", "sebi_fee", "stamp_duty", "gst", "dp_charge", "slippage_cost", "total_cost_inr")}

    obs_max_concurrent_pos = 0
    obs_max_single_stop_risk_pct = 0.0
    obs_max_agg_stop_risk_pct = 0.0
    obs_max_entry_cb_deployed_pct = 0.0
    obs_max_eod_mtm_deployed_pct = 0.0
    obs_min_cash_plus_unsettled_pct = 100.0
    gap_risk_exceedances_count = 0
    trades_exceeding_hard_cap_count = 0
    realized_eq_losses_pct: list[float] = []
    worst_realized_eq_loss_pct = 0.0
    unfilled_exit_events: list[dict[str, Any]] = []

    peak_eq = initial_capital
    max_dd = 0.0
    n0 = panel.nifty_close.get(sim_dates[0]) or 1.0
    realized_cum = 0.0

    for d_idx, td in enumerate(sim_dates):
        # T+1 settlement cash release
        if td in unsettled_cash:
            cash += unsettled_cash.pop(td)

        # Mark-to-market & exit open positions (NEVER fabricate synthetic circuit fills!)
        still_open: list[dict[str, Any]] = []
        for pos in open_positions:
            ser = panel.symbols[pos["symbol"]]
            idx = ser.date_to_idx.get(td)
            exch_held = d_idx - int(pos["entry_d_idx"])  # 1 on T+2, ..., 5 on T+6
            if idx is None:
                if exch_held >= max_hold_sessions:
                    pos["exit_attempted_unfilled"] = True
                    pos["unfilled_exit_days"] = int(pos.get("unfilled_exit_days") or 0) + 1
                    unfilled_exit_events.append({
                        "symbol": pos["symbol"],
                        "trade_date": td.isoformat(),
                        "hold_days": exch_held,
                        "mark_price_actual": round(float(pos.get("last_observed_price") or pos["entry_price_raw"]), 2),
                        "reason": "MISSING_BAR_EXIT_UNFILLED",
                    })
                still_open.append(pos)
                continue

            pos["held"] = exch_held
            op, hi, lo, cl = ser.open[idx], ser.high[idx], ser.low[idx], ser.close[idx]
            pos["last_observed_price"] = cl
            pos["last_observed_date"] = td
            pos["max_high"] = max(pos["max_high"], hi)
            pos["min_low"] = min(pos["min_low"], lo)

            exit_price = None
            exit_reason = None
            stop_p = pos["entry_price_raw"] * (1.0 - eff_stop_pct / 100.0) if stop_pct else None
            targ_p = pos["entry_price_raw"] * (1.0 + target_pct / 100.0) if target_pct else None

            if ser.is_circuit_day[idx]:
                if exch_held >= max_hold_sessions or (stop_p is not None and lo <= stop_p):
                    pos["exit_attempted_unfilled"] = True
                    pos["unfilled_exit_days"] = int(pos.get("unfilled_exit_days") or 0) + 1
                    unfilled_exit_events.append({
                        "symbol": pos["symbol"],
                        "trade_date": td.isoformat(),
                        "hold_days": exch_held,
                        "mark_price_actual": round(cl, 2),
                        "reason": "CIRCUIT_LOCKED_ORDER_UNFILLED",
                    })
            elif pos.get("exit_attempted_unfilled"):
                exit_price, exit_reason = op, "CIRCUIT_DELAYED_ACTUAL_OPEN_EXIT"
            elif stop_p is not None and op <= stop_p:
                exit_price, exit_reason = op, "GAP_THROUGH_STOP"
            elif stop_p is not None and lo <= stop_p:
                exit_price, exit_reason = stop_p, "STOP_LOSS_AMBIGUOUS_CONSERVATIVE" if (targ_p and hi >= targ_p) else "STOP_LOSS"
            elif targ_p is not None and hi >= targ_p:
                exit_price, exit_reason = targ_p, "TARGET_HIT"
            elif exch_held >= max_hold_sessions:
                exit_price, exit_reason = cl, "TIME_EXIT_MAX_HOLD"

            if exit_price is not None:
                cb = cost_engine.compute_round_trip(
                    quantity=pos["qty"],
                    entry_price_raw=pos["entry_price_raw"],
                    exit_price_raw=exit_price,
                    entry_date=pos["entry_date"],
                    exit_date=td,
                    liquidity_bucket=pos["liquidity_bucket"],
                )
                proceeds_net = (cb.exit_price_fill * pos["qty"]) - (cb.total_cost_inr - cb.slippage_cost)
                settle_d = sim_dates[d_idx + 1] if d_idx + 1 < len(sim_dates) else td
                unsettled_cash[settle_d] = unsettled_cash.get(settle_d, 0.0) + max(0.0, proceeds_net)
                realized_cum += cb.net_pnl_inr

                for ck in cost_totals:
                    cost_totals[ck] += float(getattr(cb, ck))

                eq_loss_pct = (abs(cb.net_pnl_inr) / max(1.0, float(pos["equity_at_entry_inr"]))) * 100.0 if cb.net_pnl_inr < 0 else 0.0
                if eq_loss_pct > 0:
                    realized_eq_losses_pct.append(eq_loss_pct)
                if eq_loss_pct > worst_realized_eq_loss_pct:
                    worst_realized_eq_loss_pct = eq_loss_pct
                if eq_loss_pct > (hard_risk_pct or 0.50):
                    trades_exceeding_hard_cap_count += 1
                gap_ex = bool(cb.net_pnl_inr < 0 and pos["nom_stop_risk_inr"] > 0 and abs(cb.net_pnl_inr) > pos["nom_stop_risk_inr"] * 1.05 and ("GAP" in str(exit_reason) or "CIRCUIT" in str(exit_reason)))
                if gap_ex:
                    gap_risk_exceedances_count += 1

                is_circ_delayed = bool(pos.get("exit_attempted_unfilled") or int(pos.get("unfilled_exit_days") or 0) > 0)
                mfe_pct = ((pos["max_high"] / pos["entry_price_raw"]) - 1.0) * 100.0
                mae_pct = ((pos["min_low"] / pos["entry_price_raw"]) - 1.0) * 100.0
                closed_trades.append({
                    "symbol": pos["symbol"],
                    "sector_bucket": pos["sector_bucket"],
                    "liquidity_bucket": pos["liquidity_bucket"],
                    "signal_date": pos["signal_date"],
                    "entry_date": pos["entry_date"],
                    "exit_date": td,
                    "entry_price_raw": pos["entry_price_raw"],
                    "entry_price_fill": cb.entry_price_fill,
                    "exit_price_raw": exit_price,
                    "exit_price_fill": cb.exit_price_fill,
                    "quantity": pos["qty"],
                    "holding_sessions": max(1, int(exch_held)),
                    "actual_exposure_sessions": max(1, int(exch_held)),
                    "circuit_exit_delayed": is_circ_delayed,
                    "unfilled_exit_days": int(pos.get("unfilled_exit_days") or 0),
                    "excluded_from_pass_fail_hold_metric": is_circ_delayed,
                    "exit_reason": exit_reason,
                    "gross_pnl_inr": cb.gross_pnl_inr,
                    "total_cost_inr": cb.total_cost_inr,
                    "net_pnl_inr": cb.net_pnl_inr,
                    "gross_ret_pct": cb.gross_ret_pct,
                    "net_ret_pct": cb.net_ret_pct,
                    "nominal_stop_risk_inr": round(pos["nom_stop_risk_inr"], 2),
                    "nominal_stop_risk_pct": round(pos["nom_stop_risk_pct"], 4),
                    "realized_equity_loss_pct": round(eq_loss_pct, 4),
                    "gap_risk_exceeded_stop": gap_ex,
                    "mfe_pct": round(mfe_pct, 3),
                    "mae_pct": round(mae_pct, 3),
                    "delay_minutes": pos["delay_minutes"],
                    "open_price_ref": pos["open_price_ref"],
                    "regime_at_entry": pos["regime_at_entry"],
                    "cost_breakdown": {
                        "brokerage": cb.brokerage, "stt": cb.stt, "exchange_txn": cb.exchange_txn,
                        "ipft": cb.ipft, "sebi": cb.sebi_fee, "stamp_duty": cb.stamp_duty,
                        "gst": cb.gst, "dp_charge": cb.dp_charge, "slippage": cb.slippage_cost,
                    },
                })
            else:
                still_open.append(pos)
        open_positions = still_open

        # Open new confirmed entries for today (sorted by score desc, respecting risk limits + 2% bar volume partial fill cap)
        todays_fills = sorted(resolved_by_entry_date.get(td) or [], key=lambda x: x["score"], reverse=True)
        for cand in todays_fills:
            if len(open_positions) >= max_pos_limit:
                skipped["max_positions"] += 1
                continue
            sym = cand["symbol"]
            if any(p["symbol"] == sym for p in open_positions):
                skipped["duplicate_symbol"] += 1
                continue
            ser = panel.symbols[sym]
            idx = ser.date_to_idx.get(td)
            if idx is None:
                continue

            cur_eq = cash + sum(unsettled_cash.values()) + sum(
                p["qty"] * panel.symbols[p["symbol"]].close[panel.symbols[p["symbol"]].date_to_idx[td]]
                for p in open_positions
                if td in panel.symbols[p["symbol"]].date_to_idx
            )
            deployed_cb = sum(p["cost_basis_inr"] for p in open_positions)
            open_stop_risk = sum(p["nom_stop_risk_inr"] for p in open_positions)
            sec_val = sum(
                p["qty"] * p["entry_price_raw"]
                for p in open_positions
                if p["sector_bucket"] == ser.sector_bucket
            )
            if cur_eq > 0 and (sec_val / cur_eq) >= 0.40:
                skipped["sector_cap"] += 1
                continue

            avail_cash = max(0.0, cash - cur_eq * 0.25)
            deploy_room = max(0.0, cur_eq * 0.75 - deployed_cb)
            target_notional = min(cur_eq * max_pos_wt, avail_cash, deploy_room)

            if enforce_risk_envelope_v1 and target_risk_pct and agg_risk_pct:
                agg_room_inr = (cur_eq * (agg_risk_pct / 100.0)) - open_stop_risk
                if agg_room_inr <= 0.0:
                    skipped["max_aggregate_open_risk_cap"] += 1
                    continue
                trade_risk_budget = min(cur_eq * (target_risk_pct / 100.0), agg_room_inr)
                risk_notional_cap = trade_risk_budget / (eff_stop_pct / 100.0)
                target_notional = min(target_notional, risk_notional_cap)

            if target_notional < min_notional_floor:
                skipped["below_min_order_notional" if enforce_risk_envelope_v1 else "insufficient_cash"] += 1
                continue

            # Partial-fill liquidity cap: max 2% of entry 15m bar traded value
            bar_cap_inr = cand["bar_traded_value_inr"] * 0.02
            if bar_cap_inr < target_notional and bar_cap_inr >= min_notional_floor:
                eff_notional = bar_cap_inr
                partial_fills_count += 1
            elif bar_cap_inr < min_notional_floor:
                if enforce_risk_envelope_v1:
                    skipped["below_min_order_notional"] += 1
                    continue
                eff_notional = min(target_notional, max(2_500.0, bar_cap_inr))
                partial_fills_count += 1
            else:
                eff_notional = target_notional

            entry_raw = cand["fill_price_raw"]
            qty = int(eff_notional // entry_raw)
            if qty <= 0 or (qty * entry_raw) < min_notional_floor:
                skipped["below_min_order_notional" if enforce_risk_envelope_v1 else "insufficient_cash"] += 1
                continue

            # Deduct realistic entry outlay (with slippage estimate)
            liq = ser.liquidity_bucket[idx]
            entry_fill_est = entry_raw * (1.0 + cost_engine.slippage_rate(liq))
            outlay = entry_fill_est * qty
            if outlay > cash or (deployed_cb + outlay) > cur_eq * 0.7501:
                qty = int(min(cash * 0.98, max(0.0, cur_eq * 0.75 - deployed_cb)) // entry_fill_est)
                if qty <= 0 or (qty * entry_raw) < min_notional_floor:
                    skipped["insufficient_cash"] += 1
                    continue
                outlay = entry_fill_est * qty

            nom_stop_risk_inr = (entry_raw * (eff_stop_pct / 100.0)) * qty
            nom_stop_risk_pct = (nom_stop_risk_inr / max(1.0, cur_eq)) * 100.0
            if enforce_risk_envelope_v1 and hard_risk_pct and agg_risk_pct:
                if nom_stop_risk_pct > hard_risk_pct + 1e-6 or ((open_stop_risk + nom_stop_risk_inr) / max(1.0, cur_eq)) * 100.0 > agg_risk_pct + 1e-6:
                    skipped["max_aggregate_open_risk_cap"] += 1
                    continue

            cash -= outlay
            open_positions.append({
                "symbol": sym,
                "sector_bucket": ser.sector_bucket,
                "liquidity_bucket": liq,
                "signal_date": cand["signal_date"],
                "entry_date": td,
                "entry_d_idx": d_idx,
                "entry_price_raw": entry_raw,
                "qty": qty,
                "cost_basis_inr": outlay,
                "nom_stop_risk_inr": nom_stop_risk_inr,
                "nom_stop_risk_pct": nom_stop_risk_pct,
                "equity_at_entry_inr": cur_eq,
                "held": 0,
                "max_high": max(entry_raw, ser.high[idx]),
                "min_low": min(entry_raw, ser.low[idx]),
                "delay_minutes": cand["delay_minutes"],
                "open_price_ref": cand["open_price_ref"],
                "regime_at_entry": panel.nifty_regime.get(cand["signal_date"], "UNKNOWN"),
            })
            obs_max_concurrent_pos = max(obs_max_concurrent_pos, len(open_positions))
            obs_max_single_stop_risk_pct = max(obs_max_single_stop_risk_pct, nom_stop_risk_pct)
            obs_max_agg_stop_risk_pct = max(obs_max_agg_stop_risk_pct, ((open_stop_risk + nom_stop_risk_inr) / max(1.0, cur_eq)) * 100.0)
            obs_max_entry_cb_deployed_pct = max(obs_max_entry_cb_deployed_pct, ((deployed_cb + outlay) / max(1.0, cur_eq)) * 100.0)

        # Daily equity point
        deployed = sum(
            p["qty"] * panel.symbols[p["symbol"]].close[panel.symbols[p["symbol"]].date_to_idx[td]]
            for p in open_positions
            if td in panel.symbols[p["symbol"]].date_to_idx
        )
        unsettled_tot = sum(unsettled_cash.values())
        eq = cash + unsettled_tot + deployed
        peak_eq = max(peak_eq, eq)
        dd = ((peak_eq - eq) / peak_eq * 100.0) if peak_eq > 0 else 0.0
        max_dd = max(max_dd, dd)
        if eq > 0:
            obs_max_eod_mtm_deployed_pct = max(obs_max_eod_mtm_deployed_pct, (deployed / eq) * 100.0)
            obs_min_cash_plus_unsettled_pct = min(obs_min_cash_plus_unsettled_pct, ((cash + unsettled_tot) / eq) * 100.0)
        nc = panel.nifty_close.get(td) or n0
        equity_curve.append({
            "trade_date": td,
            "equity_inr": round(eq, 2),
            "cash_inr": round(cash, 2),
            "unsettled_cash_inr": round(unsettled_tot, 2),
            "deployed_inr": round(deployed, 2),
            "open_positions": len(open_positions),
            "drawdown_pct": round(dd, 3),
            "benchmark_equity_inr": round(initial_capital * (nc / n0), 2),
        })

    # Compute full summary metrics (including exact date-clustered NW HAC, IS/Purge/OOS partition, hold histogram & risk audit)
    n_tr = len(closed_trades)
    net_rets = [t["net_ret_pct"] for t in closed_trades]
    gross_rets = [t["gross_ret_pct"] for t in closed_trades]
    wins = [r for r in net_rets if r > 0]
    losses = [r for r in net_rets if r <= 0]
    avg_win = round(statistics.mean(wins), 4) if wins else 0.0
    avg_loss = round(statistics.mean(losses), 4) if losses else 0.0
    payoff_ratio = round(avg_win / abs(avg_loss), 3) if avg_loss < 0 else 0.0
    gross_win_inr = sum(t["net_pnl_inr"] for t in closed_trades if t["net_pnl_inr"] > 0)
    gross_loss_inr = abs(sum(t["net_pnl_inr"] for t in closed_trades if t["net_pnl_inr"] < 0))
    pf = round(gross_win_inr / gross_loss_inr, 3) if gross_loss_inr > 0 else (9.99 if gross_win_inr > 0 else 0.0)
    net_exp = round(statistics.mean(net_rets), 4) if net_rets else 0.0
    gross_exp = round(statistics.mean(gross_rets), 4) if gross_rets else 0.0
    end_eq = equity_curve[-1]["equity_inr"] if equity_curve else initial_capital
    tot_net_ret = round(((end_eq / initial_capital) - 1.0) * 100.0, 3)
    tot_gross_pnl = sum(t["gross_pnl_inr"] for t in closed_trades)
    tot_gross_ret = round((tot_gross_pnl / initial_capital) * 100.0, 3)

    # Exact date-clustered IS / Purge Embargo (5 dates) / OOS split (aligned with backtest_engine.py!)
    by_ed: dict[date, list[float]] = {}
    for t in closed_trades:
        by_ed.setdefault(t["entry_date"], []).append(float(t["net_ret_pct"]))
    ordered_ed = sorted(by_ed.keys())
    daily_means = [statistics.mean(by_ed[d]) for d in ordered_ed]
    nw = newey_west_mean_tstat(daily_means, max_lag=5) if len(daily_means) >= 5 else {"t_stat": 0.0, "p_value": 1.0}

    trades_is = n_tr
    trades_purge = 0
    trades_oos = 0
    oos_ratio = None
    if len(ordered_ed) >= 20:
        sp_i = int(len(ordered_ed) * 0.65)
        pe_i = min(len(ordered_ed) - 1, sp_i + 5)
        is_cut = ordered_ed[sp_i]
        oos_start = ordered_ed[pe_i]
        is_rets = [float(t["net_ret_pct"]) for t in closed_trades if t["entry_date"] <= is_cut]
        purge_rets = [float(t["net_ret_pct"]) for t in closed_trades if is_cut < t["entry_date"] < oos_start]
        oos_rets = [float(t["net_ret_pct"]) for t in closed_trades if t["entry_date"] >= oos_start]
        trades_is, trades_purge, trades_oos = len(is_rets), len(purge_rets), len(oos_rets)
        if is_rets and oos_rets:
            is_mean = statistics.mean(is_rets)
            oos_mean = statistics.mean(oos_rets)
            oos_ratio = round(oos_mean / is_mean, 3) if abs(is_mean) > 1e-6 else None

    # Document unresolved open positions at window end (marked strictly at actual last observed price!)
    unresolved_positions: list[dict[str, Any]] = []
    for pos in open_positions:
        mark_px = float(pos.get("last_observed_price") or pos["entry_price_raw"])
        unresolved_positions.append({
            "symbol": pos["symbol"],
            "entry_date": pos["entry_date"].isoformat(),
            "last_observed_date": pos["last_observed_date"].isoformat() if pos.get("last_observed_date") else sim_dates[-1].isoformat(),
            "entry_price_raw": round(float(pos["entry_price_raw"]), 4),
            "mark_price_actual": round(mark_px, 4),
            "quantity": int(pos["qty"]),
            "unrealized_pnl_inr": round((mark_px - float(pos["entry_price_raw"])) * int(pos["qty"]), 2),
            "actual_exposure_sessions": (len(sim_dates) - 1) - int(pos["entry_d_idx"]),
            "unfilled_exit_days": int(pos.get("unfilled_exit_days") or 0),
            "circuit_locked_unresolved": bool(pos.get("exit_attempted_unfilled")),
            "status": "UNRESOLVED_CIRCUIT_LOCKED_MARK_AT_ACTUAL" if pos.get("exit_attempted_unfilled") else "OPEN_CENSORED_AT_WINDOW_END",
        })

    # Calendar-year & 4-fold WF stability
    by_yr: dict[int, list[float]] = {}
    for t in closed_trades:
        by_yr.setdefault(t["entry_date"].year, []).append(float(t["net_ret_pct"]))
    cal_years = {str(yr): {"trades": len(v), "net_expectancy_pct": round(statistics.mean(v), 3)} for yr, v in sorted(by_yr.items())}
    pos_years_pct = round(sum(1 for v in by_yr.values() if statistics.mean(v) > 0) / max(1, len(by_yr)) * 100.0, 1) if by_yr else 0.0
    pos_wf_pct = 0.0
    if len(ordered_ed) >= 20:
        f_sz = max(1, len(ordered_ed) // 4)
        pf_cnt = vf_cnt = 0
        for fi in range(4):
            f_lo = ordered_ed[fi * f_sz]
            f_hi = ordered_ed[min(len(ordered_ed) - 1, (fi + 1) * f_sz - 1)] if fi < 3 else ordered_ed[-1]
            fr = [float(t["net_ret_pct"]) for t in closed_trades if f_lo <= t["entry_date"] <= f_hi]
            if len(fr) >= 5:
                vf_cnt += 1
                if statistics.mean(fr) > 0:
                    pf_cnt += 1
        pos_wf_pct = round((pf_cnt / vf_cnt) * 100.0, 1) if vf_cnt else 0.0

    hs_vals = sorted([int(t["holding_sessions"]) for t in closed_trades])
    exec_hs = sorted([int(t["holding_sessions"]) for t in closed_trades if not t.get("circuit_exit_delayed")])
    circ_delayed = [
        {
            "symbol": t["symbol"],
            "entry_date": t["entry_date"].isoformat(),
            "exit_date": t["exit_date"].isoformat(),
            "actual_exposure_sessions": int(t["holding_sessions"]),
            "unfilled_exit_days": int(t.get("unfilled_exit_days") or 0),
            "net_ret_pct": float(t["net_ret_pct"]),
            "exit_reason": t["exit_reason"],
            "excluded_from_pass_fail_hold_metric": True,
        }
        for t in closed_trades
        if t.get("circuit_exit_delayed")
    ]
    hs_hist = {f"{k}D": sum(1 for h in exec_hs if h == k) for k in range(1, 6)}
    holding_period_audit = {
        "counting_convention": "OVERNIGHT_NSE_TRADING_SESSIONS_1_TO_5_HONEST_CIRCUIT_EXPOSURE",
        "executable_trades_count": len(exec_hs),
        "min": exec_hs[0] if exec_hs else 0,
        "avg": round(statistics.mean(exec_hs), 2) if exec_hs else 0.0,
        "median": round(statistics.median(exec_hs), 2) if exec_hs else 0.0,
        "p95": exec_hs[min(len(exec_hs) - 1, int(len(exec_hs) * 0.95))] if exec_hs else 0,
        "max": exec_hs[-1] if exec_hs else 0,
        "max_actual_exposure_incl_circuits": hs_vals[-1] if hs_vals else 0,
        "histogram": hs_hist,
        "gt_5_sessions_count": sum(1 for h in exec_hs if h > 5),
        "circuit_delayed_trades_count": len(circ_delayed),
        "circuit_delayed_trades_detail": circ_delayed[:25],
        "unfilled_exit_attempts_count": len(unfilled_exit_events),
        "unresolved_circuit_locked_count": sum(1 for u in unresolved_positions if u["circuit_locked_unresolved"]),
        "unresolved_positions_detail": unresolved_positions[:25],
        "synthetic_day5_circuit_fills_count": 0,
    }
    realized_eq_losses_pct.sort()
    def _elp(arr: list[float], q: float) -> float:
        return round(arr[min(len(arr) - 1, int(len(arr) * q))], 4) if arr else 0.0

    breaches: list[str] = []
    if obs_max_concurrent_pos > max_pos_limit:
        breaches.append(f"max_positions:{obs_max_concurrent_pos}>{max_pos_limit}")
    if enforce_risk_envelope_v1 and hard_risk_pct and obs_max_single_stop_risk_pct > hard_risk_pct + 1e-4:
        breaches.append(f"single_stop_risk:{obs_max_single_stop_risk_pct:.3f}%>{hard_risk_pct}%")
    if enforce_risk_envelope_v1 and agg_risk_pct and obs_max_agg_stop_risk_pct > agg_risk_pct + 1e-4:
        breaches.append(f"agg_stop_risk:{obs_max_agg_stop_risk_pct:.3f}%>{agg_risk_pct}%")
    if obs_max_entry_cb_deployed_pct > 75.05:
        breaches.append(f"entry_cost_basis_deployed:{obs_max_entry_cb_deployed_pct:.2f}%>75.0%")

    risk_envelope_audit = {
        "risk_profile_name": "ENFORCED_SWING_RISK_ENVELOPE_V1" if enforce_risk_envelope_v1 else "RISK_PROFILE_EXPLORATORY_5POS_15PCT",
        "planned_stop_distance_risk": {
            "disclosure": "Controls planned position size x stop distance at entry ONLY — NOT a guaranteed realized-loss ceiling after overnight gaps or circuit locks.",
            "max_concurrent_positions_limit": max_pos_limit,
            "observed_max_concurrent_positions": obs_max_concurrent_pos,
            "target_risk_per_trade_pct": target_risk_pct,
            "hard_max_nominal_stop_risk_per_trade_pct": hard_risk_pct,
            "observed_max_single_trade_nominal_stop_risk_pct": round(obs_max_single_stop_risk_pct, 4),
            "max_aggregate_nominal_open_risk_pct": agg_risk_pct,
            "observed_max_aggregate_nominal_open_risk_pct": round(obs_max_agg_stop_risk_pct, 4),
            "max_deployed_capital_limit_pct": 75.0,
            "observed_max_entry_cost_basis_deployed_pct": round(obs_max_entry_cb_deployed_pct, 2),
            "planned_envelope_zero_breaches": len(breaches) == 0,
        },
        "realized_tail_and_gap_risk": {
            "disclosure": "Actual account-equity impact after overnight gaps, slippage, statutory charges & executable circuit constraints.",
            "gap_risk_exceedances_count": gap_risk_exceedances_count,
            "trades_exceeding_hard_0_50pct_equity_loss_count": trades_exceeding_hard_cap_count,
            "p95_realized_equity_loss_pct": _elp(realized_eq_losses_pct, 0.95),
            "p99_realized_equity_loss_pct": _elp(realized_eq_losses_pct, 0.99),
            "worst_realized_single_trade_equity_loss_pct": round(worst_realized_eq_loss_pct, 4),
            "unfilled_circuit_exit_attempts_count": len(unfilled_exit_events),
            "unresolved_circuit_locked_positions_count": sum(1 for u in unresolved_positions if u["circuit_locked_unresolved"]),
        },
        "max_concurrent_positions_limit": max_pos_limit,
        "observed_max_concurrent_positions": obs_max_concurrent_pos,
        "target_risk_per_trade_pct": target_risk_pct,
        "hard_max_risk_per_trade_pct": hard_risk_pct,
        "observed_max_single_trade_stop_risk_pct": round(obs_max_single_stop_risk_pct, 4),
        "max_aggregate_open_risk_pct": agg_risk_pct,
        "observed_max_aggregate_open_risk_pct": round(obs_max_agg_stop_risk_pct, 4),
        "max_deployed_capital_limit_pct": 75.0,
        "observed_max_entry_cost_basis_deployed_pct": round(obs_max_entry_cb_deployed_pct, 2),
        "observed_max_eod_mtm_deployed_pct": round(obs_max_eod_mtm_deployed_pct, 2),
        "observed_min_cash_plus_unsettled_pct": round(obs_min_cash_plus_unsettled_pct, 2),
        "min_order_notional_inr": min_notional_floor,
        "gap_risk_exceedances_count": gap_risk_exceedances_count,
        "trades_exceeding_hard_0_50pct_equity_loss_count": trades_exceeding_hard_cap_count,
        "worst_realized_single_trade_equity_loss_pct": round(worst_realized_eq_loss_pct, 4),
        "breaches": breaches,
        "zero_unexplained_breaches": len(breaches) == 0,
    }
    partition_audit = {
        "total_closed_trades": n_tr,
        "trades_is": trades_is,
        "trades_purge_embargo": trades_purge,
        "trades_oos": trades_oos,
        "trades_open_censored_at_end": len(open_positions),
        "trades_excluded_other": 0,
        "partition_reconciles_100_pct": (trades_is + trades_purge + trades_oos) == n_tr,
        "unique_entry_dates": len(ordered_ed),
        "unique_symbols": len({t["symbol"] for t in closed_trades}),
    }

    daily_eq_rets = [
        (equity_curve[i]["equity_inr"] / equity_curve[i - 1]["equity_inr"]) - 1.0
        for i in range(1, len(equity_curve))
        if equity_curve[i - 1]["equity_inr"] > 0
    ]
    sharpe = 0.0
    dsr: float | None = None
    if len(daily_eq_rets) >= 20:
        mu_d = statistics.mean(daily_eq_rets)
        sd = statistics.stdev(daily_eq_rets)
        if sd > 1e-9:
            sr_non_ann = mu_d / sd
            sharpe = round(sr_non_ann * math.sqrt(252.0), 3)
            diffs = [r - mu_d for r in daily_eq_rets]
            skew = sum((d / sd) ** 3 for d in diffs) / len(daily_eq_rets)
            kurt = sum((d / sd) ** 4 for d in diffs) / len(daily_eq_rets)
            dsr = deflated_sharpe_ratio_prob(
                sr_non_annual=sr_non_ann,
                n_obs=len(daily_eq_rets),
                skew=skew,
                kurtosis=kurt,
                n_trials=max(1, total_trials_for_dsr),
            )

    # Regime breakdown
    reg_map: dict[str, list[float]] = {}
    for t in closed_trades:
        reg_map.setdefault(t["regime_at_entry"], []).append(t["net_ret_pct"])
    regime_breakdown = {
        rk: {
            "trades": len(vals),
            "net_expectancy_pct": round(statistics.mean(vals), 4),
            "win_rate_pct": round(sum(1 for v in vals if v > 0) / len(vals) * 100.0, 2),
        }
        for rk, vals in sorted(reg_map.items())
    }

    metrics = {
        "total_candidates": total_candidates,
        "candidates_filled": cand_filled,
        "candidates_unfilled": cand_unfilled,
        "open_basis_mismatch_excluded_count": len(open_basis_mismatch_excluded),
        "open_basis_mismatch_excluded": open_basis_mismatch_excluded[:50],
        "fill_probability_pct": round((cand_filled / total_candidates * 100.0), 2) if total_candidates else 0.0,
        "partial_fills_count": partial_fills_count,
        "avg_entry_delay_minutes": round(statistics.mean(delay_list), 1) if delay_list else 0.0,
        "entry_price_diff_bps": round(statistics.mean(price_diff_bps_list), 2) if price_diff_bps_list else 0.0,
        "ret_1d_net_pct": round(statistics.mean(fwd_net_by_h[1]), 4) if fwd_net_by_h[1] else None,
        "ret_2d_net_pct": round(statistics.mean(fwd_net_by_h[2]), 4) if fwd_net_by_h[2] else None,
        "ret_3d_net_pct": round(statistics.mean(fwd_net_by_h[3]), 4) if fwd_net_by_h[3] else None,
        "ret_4d_net_pct": round(statistics.mean(fwd_net_by_h[4]), 4) if fwd_net_by_h[4] else None,
        "ret_5d_net_pct": round(statistics.mean(fwd_net_by_h[5]), 4) if fwd_net_by_h[5] else None,
        "avg_mfe_pct": round(statistics.mean([t["mfe_pct"] for t in closed_trades]), 3) if closed_trades else 0.0,
        "avg_mae_pct": round(statistics.mean([t["mae_pct"] for t in closed_trades]), 3) if closed_trades else 0.0,
        "total_trades": n_tr,
        "trades_is": trades_is,
        "trades_purge_embargo": trades_purge,
        "trades_oos": trades_oos,
        "unique_entry_dates": len(ordered_ed),
        "win_rate_pct": round((len(wins) / n_tr * 100.0), 2) if n_tr else 0.0,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "payoff_ratio": payoff_ratio,
        "gross_expectancy_pct": gross_exp,
        "net_expectancy_pct": net_exp,
        "avg_cost_per_trade_pct": round(gross_exp - net_exp, 4),
        "net_profit_factor": pf,
        "total_return_gross_pct": tot_gross_ret,
        "total_return_net_pct": tot_net_ret,
        "total_cost_drag_pct": round((cost_totals["total_cost_inr"] / initial_capital) * 100.0, 3),
        "max_drawdown_pct": round(max_dd, 2),
        "worst_trade_pct": round(min(net_rets), 3) if net_rets else 0.0,
        "sharpe_ratio": sharpe,
        "newey_west_t": nw["t_stat"],
        "newey_west_p": nw["p_value"],
        "dsr_prob": dsr,
        "oos_to_is_ratio": oos_ratio,
        "positive_years_pct": pos_years_pct,
        "positive_wf_folds_pct": pos_wf_pct,
        "calendar_years": cal_years,
        "avg_holding_sessions": holding_period_audit["avg"],
        "holding_period_audit": holding_period_audit,
        "partition_audit": partition_audit,
        "risk_envelope_audit": risk_envelope_audit,
        "skipped_orders": skipped,
    }
    return {
        "trades": closed_trades,
        "metrics": metrics,
        "cost_decomposition": {k: round(v, 2) for k, v in cost_totals.items()},
        "regime_breakdown": regime_breakdown,
        "equity_curve": equity_curve,
    }


def run_e2_swing_entry_discovery_suite(
    session: Session,
    *,
    panel: ResearchMarketPanel,
    multi_seed_placebo: dict[str, Any],
    broker_profile: str = "ZERODHA",
    candidate_pool_name: str = "SWING_RS_COMP_MOM_POOL",
    loss_attr_fn: Any = None,
) -> dict[str, Any]:
    """Run all 8 intraday-confirmed swing entry variants (A..H) on identical daily candidates & persist immutably."""
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    store = load_genuine_15m_discovery_store(
        session,
        allowed_symbols=set(panel.symbols.keys()),
        start_date=disc_start,
        end_date=disc_end,
    )
    ind = PrecomputedIndicators(panel)

    # Generate a clean, deterministic daily swing candidate pool strictly at session T close
    # Union of our primary swing leads (RS_NIFTY_20D_OUTPERF, COMP_5D_20D_RANGE, DELIV_RATIO_1_5X, REGIME_BREADTH_WASHOUT_25)
    pool_sigs: dict[date, dict[str, float]] = {}
    for fcode, wt in [
        ("RS_NIFTY_20D_OUTPERF", 1.2),
        ("COMP_5D_20D_RANGE", 1.0),
        ("DELIV_RATIO_1_5X", 1.0),
        ("REGIME_BREADTH_WASHOUT_25", 1.5),
    ]:
        smap = generate_feature_signals(ind, fcode, start_date=disc_start, end_date=disc_end)
        for td, items in smap.items():
            dmap = pool_sigs.setdefault(td, {})
            for sym, sc in items:
                dmap[sym] = dmap.get(sym, 0.0) + wt * max(0.5, min(10.0, float(sc)))
    candidates: dict[date, list[tuple[str, float]]] = {
        td: sorted(dmap.items(), key=lambda x: x[1], reverse=True)
        for td, dmap in pool_sigs.items()
    }

    bp = broker_profile.upper()
    span_years = round(((store.max_date - store.min_date).days / 365.25), 2) if (store.min_date and store.max_date) else 1.8
    pit_qual = "PARTIAL_INTRADAY_15M_SUBSET"
    results: list[dict[str, Any]] = []

    for vspec in ENTRY_VARIANT_SPECS:
        vcode = vspec["code"]
        vname = vspec["name"]
        cfg_dict = {
            "kind": "E2_SWING_ENTRY_EXECUTION",
            "candidate_pool": candidate_pool_name,
            "entry_variant": vcode,
            "entry_rule": vspec["rule"],
            "exit_rule": "CNC Delivery max 5D, -3.5% stop, +5.5% target",
            "broker_profile": bp,
            "profile": SWING_CANONICAL_PROFILE,
            "cost_model_version": gov.cost_model_version,
            "dataset_version": panel.dataset_version,
            "intraday_window": [store.min_date.isoformat() if store.min_date else None, store.max_date.isoformat() if store.max_date else None],
        }
        chash = compute_experiment_config_hash(cfg_dict)
        existing_study = session.scalar(select(RfSwingEntryStudy).where(RfSwingEntryStudy.config_hash == chash))
        if existing_study is not None:
            results.append({
                "study_id": existing_study.study_id,
                "experiment_id": existing_study.linked_experiment_id,
                "variant_code": existing_study.entry_variant_code,
                "variant_name": existing_study.entry_variant_name,
                "deduplicated_cached": True,
                "total_candidates": existing_study.total_candidates,
                "filled_trades": existing_study.filled_trades,
                "partial_fills_count": existing_study.partial_fills_count,
                "unfilled_candidates": existing_study.unfilled_candidates,
                "fill_probability_pct": existing_study.fill_probability_pct,
                "avg_entry_delay_minutes": existing_study.avg_entry_delay_minutes,
                "entry_price_diff_bps": existing_study.entry_price_diff_bps,
                "total_slippage_inr": existing_study.total_slippage_inr,
                "total_cnc_charges_inr": existing_study.total_cnc_charges_inr,
                "ret_1d_net_pct": existing_study.ret_1d_net_pct,
                "ret_2d_net_pct": existing_study.ret_2d_net_pct,
                "ret_3d_net_pct": existing_study.ret_3d_net_pct,
                "ret_4d_net_pct": existing_study.ret_4d_net_pct,
                "ret_5d_net_pct": existing_study.ret_5d_net_pct,
                "avg_mfe_pct": existing_study.avg_mfe_pct,
                "avg_mae_pct": existing_study.avg_mae_pct,
                "net_expectancy_pct": existing_study.net_expectancy_pct,
                "excess_vs_matched_placebo_pct": existing_study.excess_vs_matched_placebo_pct,
                "cost_2x_net_pct": existing_study.cost_2x_net_pct,
                "net_profit_factor": existing_study.net_profit_factor,
                "win_rate_pct": existing_study.win_rate_pct,
                "payoff_ratio": existing_study.payoff_ratio,
                "portfolio_return_net_pct": existing_study.portfolio_return_net_pct,
                "max_drawdown_pct": existing_study.max_drawdown_pct,
                "metrics": json.loads(existing_study.metrics_json or "{}"),
                "skeptic_audit": json.loads(existing_study.skeptic_audit_json or "{}"),
            })
            continue

        base = simulate_intraday_entry_variant(
            panel, ind, store, candidates,
            variant_code=vcode, broker_profile=bp, max_hold_sessions=5, stop_pct=3.5, target_pct=5.5,
            total_trials_for_dsr=ledger.total_trials_count + 1,
        )
        stress = simulate_intraday_entry_variant(
            panel, ind, store, candidates,
            variant_code=vcode, broker_profile=bp, max_hold_sessions=5, stop_pct=3.5, target_pct=5.5,
            cost_multiplier=2.0, slippage_multiplier=2.0,
        )
        m = dict(base["metrics"])
        m["cost_2x_expectancy_pct"] = stress["metrics"]["net_expectancy_pct"]

        pl_score = score_strategy_against_placebo(
            gross_expectancy_pct=float(m["gross_expectancy_pct"]),
            net_expectancy_pct=float(m["net_expectancy_pct"]),
            trades=base["trades"],
            multi_seed_dist=multi_seed_placebo,
            fallback_horizon=5,
        )
        m["placebo_matched"] = pl_score
        m["excess_vs_placebo_gross_pct"] = pl_score["excess_vs_placebo_gross_pct"]
        m["excess_vs_placebo_net_pct"] = pl_score["excess_vs_placebo_net_pct"]
        m["placebo_z_score"] = pl_score["placebo_z_score"]

        loss_attr = (
            loss_attr_fn(
                trades=base["trades"],
                cost_decomposition=base["cost_decomposition"],
                regime_breakdown=base["regime_breakdown"],
                skipped_orders=m.get("skipped_orders") or {},
                panel=panel,
                matched_placebo_net_pct=pl_score["matched_net_mean_pct"],
            )
            if callable(loss_attr_fn)
            else {}
        )
        gate_eval = evaluate_locked_pass_gates(
            m, total_trials=ledger.total_trials_count + 1, settlement_mode="CNC_DELIVERY", history_years=span_years
        )
        skeptic = run_skeptic_audit(
            metrics=m,
            gate_eval=gate_eval,
            survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
            strategy_family="E2_INTRADAY_SWING_ENTRY",
            total_trials=ledger.total_trials_count + 1,
            history_years=span_years,
            holding_horizon_days=5,
            settlement_mode="CNC_DELIVERY",
        )

        # Persist immutable experiment record
        exp = session.scalar(select(RfExperimentRegistry).where(RfExperimentRegistry.config_hash == chash))
        if exp is None:
            exp = persist_experiment_run(
                session,
                config_hash=chash,
                experiment_kind="E2_SWING_ENTRY_EXECUTION",
                strategy_family="E2_INTRADAY_SWING_ENTRY",
                title=f"[E2.2 Entry {vcode}] {vname} (<=5D {bp})",
                hypothesis_text=f"Test whether {vname} improves entry fill quality & 1-5D CNC swing net expectancy over T+1 open baseline.",
                economic_rationale=vspec["rule"],
                policy_lane="CORE_5D_LONG_ONLY",
                scope_category="SWING_1_TO_5D",
                execution_profile=SWING_CANONICAL_PROFILE,
                holding_horizon_days=5,
                excess_vs_placebo_gross_pct=pl_score["excess_vs_placebo_gross_pct"],
                excess_vs_placebo_net_pct=pl_score["excess_vs_placebo_net_pct"],
                pit_qualification=pit_qual,
                placebo_matched_net_pct=pl_score["matched_net_mean_pct"],
                placebo_z_score=pl_score["placebo_z_score"],
                entry_spec={"variant_code": vcode, "variant_name": vname, "rule": vspec["rule"], "cutoff_ist": "14:30", "execution_bar": "k+1 open"},
                exit_spec={"max_hold_sessions": 5, "stop_pct": 3.5, "target_pct": 5.5, "settlement": "CNC_DELIVERY"},
                loss_attribution=loss_attr,
                source_origin="LIBRARY",
                dataset_version=panel.dataset_version,
                cost_model_version=gov.cost_model_version,
                broker_profile=bp,
                settlement_mode="CNC_DELIVERY",
                universe_mode="CANONICAL_10_INDICES_15M_SUBSET",
                survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
                start_date=store.min_date,
                end_date=store.max_date,
                uses_sealed_holdout=False,
                config_dict=cfg_dict,
                metrics=m,
                cost_decomposition=base["cost_decomposition"],
                regime_breakdown=base["regime_breakdown"],
                gate_eval=gate_eval,
                skeptic_audit=skeptic,
                trades=base["trades"][:5000],
                equity_curve=base["equity_curve"],
            )

        cnc_non_slip = round(
            float(base["cost_decomposition"].get("total_cost_inr") or 0.0)
            - float(base["cost_decomposition"].get("slippage_cost") or 0.0),
            2,
        )
        study = RfSwingEntryStudy(
            config_hash=chash,
            linked_experiment_id=exp.experiment_id,
            candidate_pool_name=candidate_pool_name,
            entry_variant_code=vcode,
            entry_variant_name=vname,
            broker_profile=bp,
            pit_qualification=pit_qual,
            date_start=store.min_date,
            date_end=store.max_date,
            total_candidates=m["total_candidates"],
            filled_trades=m["total_trades"],
            partial_fills_count=m["partial_fills_count"],
            unfilled_candidates=m["candidates_unfilled"],
            fill_probability_pct=m["fill_probability_pct"],
            avg_entry_delay_minutes=m["avg_entry_delay_minutes"],
            entry_price_diff_bps=m["entry_price_diff_bps"],
            total_slippage_inr=float(base["cost_decomposition"].get("slippage_cost") or 0.0),
            total_cnc_charges_inr=cnc_non_slip,
            ret_1d_net_pct=m["ret_1d_net_pct"],
            ret_2d_net_pct=m["ret_2d_net_pct"],
            ret_3d_net_pct=m["ret_3d_net_pct"],
            ret_4d_net_pct=m["ret_4d_net_pct"],
            ret_5d_net_pct=m["ret_5d_net_pct"],
            avg_mfe_pct=m["avg_mfe_pct"],
            avg_mae_pct=m["avg_mae_pct"],
            net_expectancy_pct=m["net_expectancy_pct"],
            excess_vs_matched_placebo_pct=pl_score["excess_vs_placebo_net_pct"],
            cost_2x_net_pct=m["cost_2x_expectancy_pct"],
            net_profit_factor=m["net_profit_factor"],
            win_rate_pct=m["win_rate_pct"],
            payoff_ratio=m["payoff_ratio"],
            portfolio_return_net_pct=m["total_return_net_pct"],
            max_drawdown_pct=m["max_drawdown_pct"],
            skeptic_audit_json=json.dumps(skeptic, default=str),
            metrics_json=json.dumps(m, default=str),
        )
        session.add(study)
        session.flush()
        results.append({
            "study_id": study.study_id,
            "experiment_id": exp.experiment_id,
            "variant_code": vcode,
            "variant_name": vname,
            "deduplicated_cached": False,
            "total_candidates": study.total_candidates,
            "filled_trades": study.filled_trades,
            "partial_fills_count": study.partial_fills_count,
            "unfilled_candidates": study.unfilled_candidates,
            "fill_probability_pct": study.fill_probability_pct,
            "avg_entry_delay_minutes": study.avg_entry_delay_minutes,
            "entry_price_diff_bps": study.entry_price_diff_bps,
            "total_slippage_inr": study.total_slippage_inr,
            "total_cnc_charges_inr": study.total_cnc_charges_inr,
            "ret_1d_net_pct": study.ret_1d_net_pct,
            "ret_2d_net_pct": study.ret_2d_net_pct,
            "ret_3d_net_pct": study.ret_3d_net_pct,
            "ret_4d_net_pct": study.ret_4d_net_pct,
            "ret_5d_net_pct": study.ret_5d_net_pct,
            "avg_mfe_pct": study.avg_mfe_pct,
            "avg_mae_pct": study.avg_mae_pct,
            "net_expectancy_pct": study.net_expectancy_pct,
            "excess_vs_matched_placebo_pct": study.excess_vs_matched_placebo_pct,
            "cost_2x_net_pct": study.cost_2x_net_pct,
            "net_profit_factor": study.net_profit_factor,
            "win_rate_pct": study.win_rate_pct,
            "payoff_ratio": study.payoff_ratio,
            "portfolio_return_net_pct": study.portfolio_return_net_pct,
            "max_drawdown_pct": study.max_drawdown_pct,
            "gate_verdict": exp.gate_verdict,
            "metrics": m,
            "skeptic_audit": skeptic,
            "loss_attribution": loss_attr,
        })

    return {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "candidate_pool_name": candidate_pool_name,
        "broker_profile": bp,
        "intraday_15m_coverage": {
            "total_bars": store.total_bars,
            "symbols_count": store.symbols_count,
            "sessions_count": store.sessions_count,
            "min_date": store.min_date.isoformat() if store.min_date else None,
            "max_date": store.max_date.isoformat() if store.max_date else None,
            "pit_qualification": pit_qual,
        },
        "global_total_trials": ledger.total_trials_count,
        "variants": results,
    }
