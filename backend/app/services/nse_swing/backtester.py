"""Zero-Lookahead Historical Parity & Walk-Forward Backtester for NSE Swing Engine (Section 14).

Guarantees:
- Uses the EXACT SAME market_regime, feature_engine, screening_and_scoring, and trade_plan math as live scans.
- Strictly point-in-time: at session `t`, only bars with `trade_date <= t` are visible.
- Conservative fills: enters on `t+1` open + slippage ONLY if no-chase gap <= 3% and next bar confirms above breakout level.
- Conservative stop gaps: if a session opens below stop_price, exits at open - slippage (stop is NEVER guaranteed!).
- Exits on structural stop, target (1.5R / 2.0R), failed breakout close below reference, or 5-session time exit.
- Full effective-dated DeliveryCostModel (brokerage, STT, NSE txn, IPFT, SEBI, stamp duty, DP, 18% GST).
- Produces all Section 14.2 metrics + walk-forward In-Sample / Out-of-Sample split.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import date, datetime, time as dt_time, timedelta, timezone
import json
import math
import statistics
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.nse_swing.adapters import IST
from app.services.nse_swing.config_loader import ALLOWED_INDICES, load_swing_config
from app.services.nse_swing.feature_engine import compute_stock_features
from app.services.nse_swing.market_regime import compute_market_regime_and_breadth
from app.services.nse_swing.models import NseSwingBacktestRun, NseSwingDailyStockBar, NseSwingIntradayBar
from app.services.nse_swing.scan_orchestrator import _load_delivery_bulk, _load_index_bars, _load_stock_bars_bulk
from app.services.nse_swing.screening_and_scoring import (
    compute_universe_percentiles,
    evaluate_stock_and_build_report,
)
from app.services.nse_swing.trade_plan_and_paper import (
    _round_to_tick,
    build_trade_plan_preview,
    solve_post_cost_targets,
)
from app.services.nse_swing.universe_service import get_active_universe_members, resolve_primary_benchmark
from app.services.swing.cost_model import DeliveryCostModel


def _extract_demerger_exdates(stock_bars_all: dict[str, list[dict[str, Any]]]) -> dict[str, set[date]]:
    demerger_exdates_by_iid: dict[str, set[date]] = {}
    for iid_k, bars_k in stock_bars_all.items():
        for i_b in range(1, len(bars_k)):
            prev_st = str(bars_k[i_b - 1].get("adjustment_status") or "")
            curr_st = str(bars_k[i_b].get("adjustment_status") or "")
            if prev_st == "SPOS_ADJUSTED" and curr_st != "SPOS_ADJUSTED":
                demerger_exdates_by_iid.setdefault(iid_k, set()).add(bars_k[i_b]["trade_date"])
    return demerger_exdates_by_iid


def collect_historical_daily_signals(
    session: Session,
    *,
    start_date: date,
    end_date: date,
    max_symbols: int | None = None,
    reference_capital: float = 300_000.0,
    risk_per_trade_pct: float = 0.35,
) -> dict[str, Any]:
    """Scan all 501 constituents point-in-time across `[start_date, end_date]` with frozen rules and return all qualifying setups."""
    cfg = load_swing_config()
    u_cfg = cfg.raw["universe"]
    members = get_active_universe_members(session)
    if max_symbols is not None:
        members = members[:max_symbols]
    valid_iids = [m["instrument_id"] for m in members if m.get("instrument_id")]
    if not valid_iids:
        raise ValueError("No resolved universe instruments available.")

    index_bars_all = _load_index_bars(session, end_date)
    stock_bars_all = _load_stock_bars_bulk(session, valid_iids, end_date)
    delivery_all = _load_delivery_bulk(session, valid_iids, end_date)
    demerger_exdates_by_iid = _extract_demerger_exdates(stock_bars_all)

    n50_dates = sorted({b["trade_date"] for b in index_bars_all.get("NIFTY_50", [])})
    if not n50_dates:
        n50_dates = sorted({b["trade_date"] for bars in stock_bars_all.values() for b in bars})
    sim_dates = [d for d in n50_dates if start_date <= d <= end_date]
    if len(sim_dates) < 2:
        raise ValueError(f"Insufficient historical sessions in [{start_date}, {end_date}] ({len(sim_dates)} found).")

    index_dates_map = {c: [b["trade_date"] for b in bars] for c, bars in index_bars_all.items()}
    stock_dates_map = {iid: [b["trade_date"] for b in bars] for iid, bars in stock_bars_all.items()}
    deliv_dates_map = {iid: [d["trade_date"] for d in rows] for iid, rows in delivery_all.items()}
    stock_bar_by_iid_date = {iid: {b["trade_date"]: b for b in bars} for iid, bars in stock_bars_all.items()}

    min_peers = int(u_cfg["peer_basket"].get("minimum_peers", 3))
    bench_by_sym = {m["symbol"]: resolve_primary_benchmark(m, members, min_peers=min_peers) for m in members}

    signals_by_date: dict[date, list[dict[str, Any]]] = {}
    all_signals_flat: list[dict[str, Any]] = []

    for day_idx, td in enumerate(sim_dates[:-1]):
        idx_slice: dict[str, list[dict[str, Any]]] = {}
        for c, bars in index_bars_all.items():
            pos = bisect_right(index_dates_map[c], td)
            idx_slice[c] = bars[max(0, pos - 300) : pos]
        n50_s = [b["close"] for b in idx_slice.get("NIFTY_50", [])]
        n_rets = {
            "5d": round(n50_s[-1] / n50_s[-6] - 1.0, 6) if len(n50_s) >= 6 else None,
            "10d": round(n50_s[-1] / n50_s[-11] - 1.0, 6) if len(n50_s) >= 11 else None,
        }
        feats_t: dict[str, dict[str, Any]] = {}
        for m in members:
            iid = m.get("instrument_id")
            if iid:
                s_bars = stock_bars_all.get(iid, [])
                s_pos = bisect_right(stock_dates_map.get(iid, []), td)
                bars_t = s_bars[max(0, s_pos - 300) : s_pos]
                d_rows = delivery_all.get(iid, [])
                d_pos = bisect_right(deliv_dates_map.get(iid, []), td)
                deliv_t = d_rows[max(0, d_pos - 30) : d_pos]
            else:
                bars_t, deliv_t = [], []
            feats_t[m["symbol"]] = compute_stock_features(
                bars_t,
                delivery_records=deliv_t,
                nifty_returns=n_rets,
                tick_size=m.get("tick_size", 0.05),
                min_history_sessions=min(int(u_cfg.get("minimum_history_sessions", 200)), max(60, len(bars_t))),
            )

        mkt_t = compute_market_regime_and_breadth(idx_slice, feats_t, members)
        bp = mkt_t["benchmark_performance"]
        for m in members:
            sym = m["symbol"]
            bid = bench_by_sym[sym]["primary_benchmark_id"]
            b5 = (bp.get(bid) or {}).get("return_5d")
            r5 = (feats_t[sym].get("returns") or {}).get("5d")
            if feats_t[sym].get("relative_strength") is not None:
                feats_t[sym]["relative_strength"]["rs_vs_benchmark_5d"] = round(r5 - b5, 6) if (r5 is not None and b5 is not None) else None

        pcts_t = compute_universe_percentiles(feats_t, bp)
        day_cands: list[dict[str, Any]] = []
        for m in members:
            sym = m["symbol"]
            iid = m.get("instrument_id")
            if not iid:
                continue
            feat = feats_t[sym]
            if not (feat.get("breakout") or {}).get("is_confirmed_breakout"):
                continue
            bmap = bench_by_sym[sym]
            plan_prev = build_trade_plan_preview(
                symbol=sym,
                features=feat,
                cfg=cfg,
                trade_date=td,
                tick_size=m.get("tick_size", 0.05),
                primary_benchmark_id=bmap["primary_benchmark_id"],
                reference_capital=reference_capital,
                risk_per_trade_pct=risk_per_trade_pct,
                open_positions=[],
            )
            ev = evaluate_stock_and_build_report(
                member=m,
                features=feat,
                benchmark_mapping=bmap,
                market_report=mkt_t,
                percentiles=pcts_t,
                cfg=cfg,
                trade_date=td,
                trade_plan_preview=plan_prev,
            )
            if ev["state"] in {"TRADE_CANDIDATE", "ENTRY_READY"} and plan_prev.get("valid"):
                bar_t = stock_bar_by_iid_date.get(iid, {}).get(td)
                raw_scale = (
                    (float(bar_t["raw_close"]) / float(bar_t["close"]))
                    if (bar_t and bar_t.get("raw_close") and bar_t.get("close") and float(bar_t["close"]) > 0)
                    else 1.0
                )
                med_tv = float((feat.get("volume") or {}).get("median_traded_value_20d_inr") or 0.0)
                raw_c = float(bar_t["raw_close"]) if (bar_t and bar_t.get("raw_close")) else float(feat["last_close"])
                cand = {
                    "instrument_id": iid,
                    "symbol": sym,
                    "provider_instrument_key": m.get("provider_instrument_key"),
                    "signal_date": td,
                    "memberships": m["memberships"],
                    "sector_benchmark": bmap["primary_benchmark_id"],
                    "market_regime": mkt_t["regime"],
                    "breakout_type": plan_prev["breakout_type"],
                    "breakout_level": round(float(plan_prev["breakout_level"]) * raw_scale, 4),
                    "entry_trigger": round(float(plan_prev["entry_trigger"]) * raw_scale, 4),
                    "stop_price": round(float(plan_prev["stop_price"]) * raw_scale, 4),
                    "target_1": round(float(plan_prev["target_1"]) * raw_scale, 4),
                    "target_2": round(float(plan_prev["target_2"]) * raw_scale, 4),
                    "next_overhead_ref": (round(float(plan_prev["next_overhead_ref"]) * raw_scale, 4) if plan_prev.get("next_overhead_ref") is not None else None),
                    "tick_size": m.get("tick_size", 0.05),
                    "planned_qty": plan_prev["planned_qty"],
                    "risk_budget": plan_prev["risk_budget"],
                    "prior_close": round(raw_c, 4),
                    "median_20d_daily_volume": int(med_tv / max(raw_c, 0.01)) if med_tv > 0 else None,
                    "volume_ratio_20d": (feat.get("volume") or {}).get("volume_ratio_20d"),
                    "delivery_pct": (feat.get("delivery") or {}).get("latest_delivery_pct"),
                    "rs_vs_nifty_5d": (feat.get("relative_strength") or {}).get("rs_vs_nifty_5d"),
                    "rs_vs_benchmark_5d": (feat.get("relative_strength") or {}).get("rs_vs_benchmark_5d"),
                    "score": ev["score"],
                    "score_band": ev["score_band"],
                }
                day_cands.append(cand)
        day_cands.sort(key=lambda x: (-x["score"], x["symbol"]))
        signals_by_date[td] = day_cands
        all_signals_flat.extend(day_cands)

    return {
        "cfg": cfg,
        "sim_dates": sim_dates,
        "signals_by_date": signals_by_date,
        "all_signals": all_signals_flat,
        "stock_bar_by_iid_date": stock_bar_by_iid_date,
        "demerger_exdates_by_iid": demerger_exdates_by_iid,
    }


def run_historical_parity_backtest(
    session: Session,
    *,
    start_date: date,
    end_date: date,
    initial_capital: float = 300_000.0,
    risk_per_trade_pct: float = 0.35,
    exit_target_mode: str = "target_1",  # target_1 (1.5R) | target_2 (2.0R)
    slippage_bps: float = 10.0,
    data_source_label: str = "LIVE_OFFICIAL_HISTORY",
    persist: bool = True,
    max_symbols: int | None = None,
    target_model_version: str = "v2_post_cost_recalc",  # v2_post_cost_recalc | v1_frozen_eod
) -> dict[str, Any]:
    """Execute strict zero-lookahead historical backtest using production feature & scoring code."""
    cfg = load_swing_config()
    f_cfg = cfg.raw["filters"]
    u_cfg = cfg.raw["universe"]
    m_cfg = cfg.raw["market"]
    r_cfg = cfg.raw["risk"]

    members = get_active_universe_members(session)
    if max_symbols is not None:
        members = members[:max_symbols]
    valid_iids = [m["instrument_id"] for m in members if m.get("instrument_id")]
    if not valid_iids:
        raise ValueError("No resolved universe instruments available for backtesting.")

    index_bars_all = _load_index_bars(session, end_date)
    stock_bars_all = _load_stock_bars_bulk(session, valid_iids, end_date)
    delivery_all = _load_delivery_bulk(session, valid_iids, end_date)
    demerger_exdates_by_iid = _extract_demerger_exdates(stock_bars_all)

    # Determine unique trading dates present in NIFTY_50 (or stock bars fallback) within [start_date, end_date]
    n50_dates = sorted({b["trade_date"] for b in index_bars_all.get("NIFTY_50", [])})
    if not n50_dates:
        n50_dates = sorted({b["trade_date"] for bars in stock_bars_all.values() for b in bars})
    sim_dates = [d for d in n50_dates if start_date <= d <= end_date]
    if len(sim_dates) < 2:
        raise ValueError(f"Insufficient historical sessions in [{start_date}, {end_date}] ({len(sim_dates)} found).")

    # Index bars & stock bars by date for fast O(1)/O(log N) lookup strictly without lookahead
    stock_bar_by_iid_date: dict[str, dict[date, dict[str, Any]]] = {
        iid: {b["trade_date"]: b for b in bars} for iid, bars in stock_bars_all.items()
    }
    index_dates_map: dict[str, list[date]] = {
        c: [b["trade_date"] for b in bars] for c, bars in index_bars_all.items()
    }
    stock_dates_map: dict[str, list[date]] = {
        iid: [b["trade_date"] for b in bars] for iid, bars in stock_bars_all.items()
    }
    deliv_dates_map: dict[str, list[date]] = {
        iid: [d["trade_date"] for d in rows] for iid, rows in delivery_all.items()
    }
    min_peers = int(u_cfg["peer_basket"].get("minimum_peers", 3))
    bench_by_sym = {m["symbol"]: resolve_primary_benchmark(m, members, min_peers=min_peers) for m in members}
    cost_model = DeliveryCostModel(broker_name=str(r_cfg.get("broker_profile", "upstox")).upper(), default_slippage_pct=0.0)

    capital = float(initial_capital)
    peak_capital = capital
    max_dd_pct = 0.0
    max_dd_inr = 0.0
    dd_start_idx: int | None = None
    max_recovery_sessions = 0

    open_positions: list[dict[str, Any]] = []
    closed_trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = [{"trade_date": sim_dates[0].isoformat(), "equity": round(capital, 2), "drawdown_pct": 0.0}]
    daily_candidates_counts: list[int] = []
    total_signals = 0
    exposure_days = 0
    pending_plans: list[dict[str, Any]] = []

    max_hold = int(r_cfg.get("holding_period_sessions", 5))
    max_gap_pct = float(cfg.raw["entry"].get("no_chase_max_gap_pct", 3.0))
    min_stop_dist_pct = float(r_cfg.get("min_stop_distance_pct", 0.35))
    max_stop_dist_pct = float(r_cfg.get("max_stop_distance_pct", 2.50))
    min_realistic_r = float(r_cfg.get("minimum_realistic_reward_r", 1.5))
    cash_reserve_pct = float(r_cfg.get("cash_reserve_pct", 25.0)) / 100.0
    max_single_pos_pct = float(r_cfg.get("max_single_position_pct", 25.0)) / 100.0
    max_realistic_target_pct = float(r_cfg.get("max_realistic_target_move_pct", 15.0))
    skipped_execution_gates: dict[str, int] = {
        "missing_next_bar": 0,
        "gap_exceeded": 0,
        "trigger_not_reached": 0,
        "entry_above_target": 0,
        "stop_distance_out_of_bounds": 0,
        "rr_compressed_below_min": 0,
        "target_blocked_by_resistance": 0,
        "unrealistic_target_distance": 0,
        "zero_qty_after_resize": 0,
        "max_concurrent_positions": 0,
        "sector_exposure_limit": 0,
        "corporate_action_exdate": 0,
    }

    for day_idx, td in enumerate(sim_dates):
        next_td = sim_dates[day_idx + 1] if (day_idx + 1) < len(sim_dates) else None
        # 1. Manage Existing Open Positions (conservative gap-through-stop, stop-first, target, failed breakout, 5-day time exit, CA pre-exdate exit)
        still_open: list[dict[str, Any]] = []
        for pos in open_positions:
            bar = stock_bar_by_iid_date.get(pos["instrument_id"], {}).get(td)
            if bar is None:
                still_open.append(pos)
                continue
            pos["sessions_held"] += 1
            o = float(bar.get("raw_open", bar["open"]))
            h = float(bar.get("raw_high", bar["high"]))
            l = float(bar.get("raw_low", bar["low"]))
            c = float(bar.get("raw_close", bar["close"]))
            # Track MFE / MAE in R multiples
            risk_r = max(pos["entry_price"] - pos["stop_price"], 0.01)
            pos["mfe_r"] = max(pos["mfe_r"], (h - pos["entry_price"]) / risk_r)
            pos["mae_r"] = min(pos["mae_r"], (l - pos["entry_price"]) / risk_r)

            exit_px: float | None = None
            exit_reason: str | None = None
            if o <= pos["stop_price"]:
                # Gap down through stop -> conservative fill at open (NOT stop price!)
                exit_px = o
                exit_reason = "GAP_THROUGH_STOP"
            elif l <= pos["stop_price"]:
                exit_px = pos["stop_price"]
                exit_reason = "STRUCTURAL_STOP"
            elif h >= pos["active_target"]:
                exit_px = pos["active_target"]
                exit_reason = "TARGET_HIT"
            elif next_td is not None and next_td in demerger_exdates_by_iid.get(pos["instrument_id"], set()):
                exit_px = c
                exit_reason = "EXIT_CORPORATE_ACTION_PRE_EXDATE"
            elif c < pos["breakout_level"]:
                exit_px = c
                exit_reason = "FAILED_BREAKOUT_CLOSE"
            elif pos["sessions_held"] >= max_hold:
                exit_px = c
                exit_reason = "TIME_EXIT_5_SESSIONS"

            if exit_px is not None and exit_reason is not None:
                raw_exit = float(exit_px)
                adj_exit = round(raw_exit * (1.0 - slippage_bps / 10_000.0), 4)
                exit_slip = (raw_exit - adj_exit) * pos["qty"]
                rt = cost_model.compute_trade_costs(pos["qty"], pos["entry_price"], adj_exit, entry_date=pos["entry_date"], exit_date=td)
                raw_gross_pnl = (raw_exit - pos["raw_entry_price"]) * pos["qty"]
                total_slip = pos["entry_slip"] + exit_slip
                post_slip_gross_pnl = (adj_exit - pos["entry_price"]) * pos["qty"]
                net_pnl = post_slip_gross_pnl - rt.total_costs
                capital += net_pnl
                realized_r = round(net_pnl / max(pos["risk_budget"], 1.0), 3)
                acct_ok = abs((raw_gross_pnl - total_slip - rt.total_costs) - net_pnl) <= 0.05
                closed_trades.append({
                    "symbol": pos["symbol"],
                    "signal_date": pos["signal_date"].isoformat(),
                    "memberships": pos["memberships"],
                    "sector_benchmark": pos["sector_benchmark"],
                    "market_regime": pos["market_regime"],
                    "breakout_type": pos["breakout_type"],
                    "score": pos["score"],
                    "score_band": pos["score_band"],
                    "entry_date": pos["entry_date"].isoformat(),
                    "exit_date": td.isoformat(),
                    "year": td.year,
                    "raw_entry_price": round(pos["raw_entry_price"], 4),
                    "entry_price": round(pos["entry_price"], 4),
                    "raw_exit_price": round(raw_exit, 4),
                    "exit_price": round(adj_exit, 4),
                    "stop_price": round(pos["stop_price"], 2),
                    "active_target": round(pos["active_target"], 2),
                    "next_overhead_ref": pos.get("next_overhead_ref"),
                    "qty": pos["qty"],
                    "holding_sessions": pos["sessions_held"],
                    "exit_reason": exit_reason,
                    "entry_gap_pct": round(pos["entry_gap_pct"], 3),
                    "stop_distance_pct": round(pos["stop_distance_pct"], 3),
                    "planned_net_r": round(pos["planned_net_r"], 3),
                    "gross_target_move_pct": round(pos["gross_target_move_pct"], 3),
                    "volume_ratio_20d": pos.get("volume_ratio_20d"),
                    "delivery_pct": pos.get("delivery_pct"),
                    "rs_vs_nifty_5d": pos.get("rs_vs_nifty_5d"),
                    "rs_vs_benchmark_5d": pos.get("rs_vs_benchmark_5d"),
                    "raw_gross_pnl": round(raw_gross_pnl, 2),
                    "entry_slippage_inr": round(pos["entry_slip"], 2),
                    "exit_slippage_inr": round(exit_slip, 2),
                    "slippage_inr": round(total_slip, 2),
                    "post_slippage_gross_pnl": round(post_slip_gross_pnl, 2),
                    "gross_pnl": round(post_slip_gross_pnl, 2),
                    "statutory_costs": round(rt.total_costs, 2),
                    "total_costs": round(rt.total_costs, 2),
                    "cost_breakdown": {
                        "brokerage": round(rt.brokerage, 2),
                        "stt": round(rt.stt, 2),
                        "exchange_charges": round(rt.exchange_charges, 2),
                        "ipft_charges": round(rt.ipft_charges, 2),
                        "sebi_charges": round(rt.sebi_charges, 2),
                        "stamp_duty": round(rt.stamp_duty, 2),
                        "dp_charges": round(rt.dp_charges, 2),
                        "gst": round(rt.gst, 2),
                    },
                    "total_all_in_friction": round(total_slip + rt.total_costs, 2),
                    "net_pnl": round(net_pnl, 2),
                    "accounting_identity_ok": acct_ok,
                    "realized_r": realized_r,
                    "mfe_r": round(pos["mfe_r"], 3),
                    "mae_r": round(pos["mae_r"], 3),
                })
            else:
                still_open.append(pos)
        open_positions = still_open

        # 2. Execute Yesterday's Conditional EOD Plans conservatively on today's session open/high
        # Re-validate ALL execution & risk invariants at the ACTUAL t+1 fill price (never blindly enter above target or exceed 0.35% risk!)
        for plan in pending_plans:
            bar = stock_bar_by_iid_date.get(plan["instrument_id"], {}).get(td)
            if bar is None:
                skipped_execution_gates["missing_next_bar"] += 1
                continue
            if td in demerger_exdates_by_iid.get(plan["instrument_id"], set()):
                skipped_execution_gates["corporate_action_exdate"] += 1
                continue
            o = float(bar.get("raw_open", bar["open"]))
            h = float(bar.get("raw_high", bar["high"]))
            l = float(bar.get("raw_low", bar["low"]))
            c = float(bar.get("raw_close", bar["close"]))
            gap_pct = ((o - plan["prior_close"]) / plan["prior_close"] * 100.0) if plan["prior_close"] > 0 else 0.0
            # No-chase gap check + trigger confirmation
            if gap_pct > max_gap_pct:
                skipped_execution_gates["gap_exceeded"] += 1
                continue
            if h < plan["entry_trigger"]:
                skipped_execution_gates["trigger_not_reached"] += 1
                continue
            # Check portfolio constraints dynamically
            if len(open_positions) >= int(r_cfg.get("max_concurrent_positions", 3)):
                skipped_execution_gates["max_concurrent_positions"] += 1
                continue
            if any(p["sector_benchmark"] == plan["sector_benchmark"] for p in open_positions):
                skipped_execution_gates["sector_exposure_limit"] += 1
                continue

            raw_fill = max(o, plan["entry_trigger"])
            adj_entry = round(raw_fill * (1.0 + slippage_bps / 10_000.0), 4)

            # Execution Gate B: Re-verify actual stop distance at actual t+1 fill price (prevents gap-stretched stops > 2.5%)
            risk_per_share = adj_entry - plan["stop_price"]
            actual_stop_dist_pct = (risk_per_share / adj_entry) * 100.0 if adj_entry > 0 else 0.0
            if risk_per_share <= 0 or actual_stop_dist_pct < min_stop_dist_pct or actual_stop_dist_pct > max_stop_dist_pct:
                skipped_execution_gates["stop_distance_out_of_bounds"] += 1
                continue

            # Execution Gate C: Dynamically re-size quantity at actual fill price so realized stop risk NEVER exceeds risk_per_trade_pct!
            actual_risk_budget = capital * (risk_per_trade_pct / 100.0)
            open_notional = sum(p["entry_price"] * p["qty"] for p in open_positions)
            deployable_cash = max(0.0, capital * (1.0 - cash_reserve_pct) - open_notional)
            max_pos_notional = min(deployable_cash, capital * max_single_pos_pct)
            qty_by_cap = int(max_pos_notional // adj_entry) if adj_entry > 0 else 0

            if target_model_version == "v1_frozen_eod":
                active_tgt = plan["target_2"] if exit_target_mode == "target_2" else plan["target_1"]
                if adj_entry >= active_tgt:
                    skipped_execution_gates["entry_above_target"] += 1
                    continue
                qty_by_risk = int(actual_risk_budget // risk_per_share)
                actual_qty = min(qty_by_risk, qty_by_cap)
                if actual_qty <= 0:
                    skipped_execution_gates["zero_qty_after_resize"] += 1
                    continue
                est_rt = cost_model.compute_trade_costs(actual_qty, adj_entry, active_tgt, entry_date=td, exit_date=td)
                actual_net_reward = ((active_tgt - adj_entry) * actual_qty) - est_rt.total_costs
                actual_net_r = actual_net_reward / max(actual_qty * risk_per_share, 1.0)
                if actual_net_r < min_realistic_r:
                    skipped_execution_gates["rr_compressed_below_min"] += 1
                    continue
                pos_risk_budget = round(actual_qty * risk_per_share, 2)
                req_move_pct = ((active_tgt - raw_fill) / raw_fill) * 100.0
            else:
                # v2_post_cost_recalc: Re-size using true stop-side net risk & solve exact tick-aligned post-cost >= 1.5R target
                # at actual t+1 conditional fill price, validated against next meaningful overhead resistance (NEVER weakens 1.5R!)
                adj_stop = round(plan["stop_price"] * (1.0 - slippage_bps / 10_000.0), 4)
                prelim_qty = max(1, min(int(actual_risk_budget // risk_per_share), qty_by_cap))
                stop_rt_est = cost_model.compute_trade_costs(prelim_qty, adj_entry, adj_stop, entry_date=td, exit_date=td)
                net_stop_risk_ps = (adj_entry - adj_stop) + (stop_rt_est.total_costs / max(1, prelim_qty))
                qty_by_risk = int(actual_risk_budget // max(net_stop_risk_ps, 0.01))
                actual_qty = min(qty_by_risk, qty_by_cap)
                if actual_qty <= 0:
                    skipped_execution_gates["zero_qty_after_resize"] += 1
                    continue

                solved = solve_post_cost_targets(
                    raw_entry=raw_fill,
                    stop_price=plan["stop_price"],
                    qty=actual_qty,
                    trade_date=td,
                    tick_size=float(plan.get("tick_size") or 0.05),
                    slippage_bps=slippage_bps,
                    broker_profile=str(r_cfg.get("broker_profile", "upstox")),
                    min_net_r=min_realistic_r,
                    t2_net_r=2.0,
                    next_overhead_ref=plan.get("next_overhead_ref"),
                    max_realistic_target_pct=max_realistic_target_pct,
                    cost_model=cost_model,
                )
                if not solved["feasible"]:
                    rc = solved.get("rejection_code")
                    if rc == "POST_COST_TARGET_BLOCKED_BY_RESISTANCE":
                        skipped_execution_gates["target_blocked_by_resistance"] += 1
                    elif rc == "UNREALISTIC_POST_COST_TARGET_DISTANCE":
                        skipped_execution_gates["unrealistic_target_distance"] += 1
                    else:
                        skipped_execution_gates["rr_compressed_below_min"] += 1
                    continue
                active_tgt = solved["target_2"] if exit_target_mode == "target_2" else solved["target_1"]
                if adj_entry >= active_tgt:
                    skipped_execution_gates["entry_above_target"] += 1
                    continue
                actual_net_r = solved["net_r_at_t2"] if exit_target_mode == "target_2" else solved["net_r_at_t1"]
                pos_risk_budget = round(solved["net_risk_inr"], 2)
                req_move_pct = solved["required_move_pct"]

            entry_slip = (adj_entry - raw_fill) * actual_qty
            open_positions.append({
                **plan,
                "entry_date": td,
                "raw_entry_price": raw_fill,
                "entry_price": adj_entry,
                "entry_slip": entry_slip,
                "entry_gap_pct": gap_pct,
                "stop_distance_pct": actual_stop_dist_pct,
                "planned_net_r": actual_net_r,
                "gross_target_move_pct": req_move_pct,
                "qty": actual_qty,
                "risk_budget": pos_risk_budget,
                "active_target": active_tgt,
                "sessions_held": 0,
                "mfe_r": 0.0,
                "mae_r": 0.0,
            })
        pending_plans = []

        if open_positions:
            exposure_days += 1

        # Update equity & drawdown tracking
        if capital > peak_capital:
            peak_capital = capital
            if dd_start_idx is not None:
                max_recovery_sessions = max(max_recovery_sessions, day_idx - dd_start_idx)
                dd_start_idx = None
        else:
            dd_inr = peak_capital - capital
            dd_pct = (dd_inr / peak_capital) * 100.0 if peak_capital > 0 else 0.0
            if dd_inr > 0 and dd_start_idx is None:
                dd_start_idx = day_idx
            max_dd_inr = max(max_dd_inr, dd_inr)
            max_dd_pct = max(max_dd_pct, dd_pct)
        equity_curve.append({
            "trade_date": td.isoformat(),
            "equity": round(capital, 2),
            "drawdown_pct": round(((peak_capital - capital) / peak_capital) * 100.0, 3) if peak_capital > 0 else 0.0,
        })

        # Skip generating new plans on the final session (no t+1 available)
        if day_idx == len(sim_dates) - 1:
            break

        # 3. Point-in-Time EOD Screening at `td` (STRICTLY bars <= td via bisect_right; 300-bar rolling slice covers 252D high + 200 SMA + 50 EMA!)
        idx_slice: dict[str, list[dict[str, Any]]] = {}
        for c, bars in index_bars_all.items():
            pos = bisect_right(index_dates_map[c], td)
            idx_slice[c] = bars[max(0, pos - 300) : pos]
        n50_s = [b["close"] for b in idx_slice.get("NIFTY_50", [])]
        n_rets = {
            "5d": round(n50_s[-1] / n50_s[-6] - 1.0, 6) if len(n50_s) >= 6 else None,
            "10d": round(n50_s[-1] / n50_s[-11] - 1.0, 6) if len(n50_s) >= 11 else None,
        }
        feats_t: dict[str, dict[str, Any]] = {}
        for m in members:
            iid = m.get("instrument_id")
            if iid:
                s_bars = stock_bars_all.get(iid, [])
                s_pos = bisect_right(stock_dates_map.get(iid, []), td)
                bars_t = s_bars[max(0, s_pos - 300) : s_pos]
                d_rows = delivery_all.get(iid, [])
                d_pos = bisect_right(deliv_dates_map.get(iid, []), td)
                deliv_t = d_rows[max(0, d_pos - 30) : d_pos]
            else:
                bars_t = []
                deliv_t = []
            feats_t[m["symbol"]] = compute_stock_features(
                bars_t,
                delivery_records=deliv_t,
                nifty_returns=n_rets,
                tick_size=m.get("tick_size", 0.05),
                min_history_sessions=min(int(u_cfg.get("minimum_history_sessions", 200)), max(60, len(bars_t))),
            )

        mkt_t = compute_market_regime_and_breadth(idx_slice, feats_t, members)
        bp = mkt_t["benchmark_performance"]
        for m in members:
            sym = m["symbol"]
            bid = bench_by_sym[sym]["primary_benchmark_id"]
            b5 = (bp.get(bid) or {}).get("return_5d")
            r5 = (feats_t[sym].get("returns") or {}).get("5d")
            if feats_t[sym].get("relative_strength") is not None:
                feats_t[sym]["relative_strength"]["rs_vs_benchmark_5d"] = round(r5 - b5, 6) if (r5 is not None and b5 is not None) else None

        pcts_t = compute_universe_percentiles(feats_t, bp)
        day_cands: list[dict[str, Any]] = []
        for m in members:
            sym = m["symbol"]
            iid = m.get("instrument_id")
            if not iid or any(p["symbol"] == sym for p in open_positions):
                continue
            feat = feats_t[sym]
            if not (feat.get("breakout") or {}).get("is_confirmed_breakout"):
                continue  # Fast-path skip non-breakouts after market breadth computed
            bmap = bench_by_sym[sym]
            plan_prev = build_trade_plan_preview(
                symbol=sym,
                features=feat,
                cfg=cfg,
                trade_date=td,
                tick_size=m.get("tick_size", 0.05),
                primary_benchmark_id=bmap["primary_benchmark_id"],
                reference_capital=capital,
                risk_per_trade_pct=risk_per_trade_pct,
                open_positions=open_positions,
            )
            ev = evaluate_stock_and_build_report(
                member=m,
                features=feat,
                benchmark_mapping=bmap,
                market_report=mkt_t,
                percentiles=pcts_t,
                cfg=cfg,
                trade_date=td,
                trade_plan_preview=plan_prev,
            )
            if ev["state"] in {"TRADE_CANDIDATE", "ENTRY_READY"} and plan_prev.get("valid"):
                bar_t = stock_bar_by_iid_date.get(iid, {}).get(td)
                raw_scale = (
                    (float(bar_t["raw_close"]) / float(bar_t["close"]))
                    if (bar_t and bar_t.get("raw_close") and bar_t.get("close") and float(bar_t["close"]) > 0)
                    else 1.0
                )
                day_cands.append({
                    "instrument_id": iid,
                    "symbol": sym,
                    "signal_date": td,
                    "memberships": m["memberships"],
                    "sector_benchmark": bmap["primary_benchmark_id"],
                    "market_regime": mkt_t["regime"],
                    "breakout_type": plan_prev["breakout_type"],
                    "breakout_level": round(float(plan_prev["breakout_level"]) * raw_scale, 4),
                    "entry_trigger": round(float(plan_prev["entry_trigger"]) * raw_scale, 4),
                    "stop_price": round(float(plan_prev["stop_price"]) * raw_scale, 4),
                    "target_1": round(float(plan_prev["target_1"]) * raw_scale, 4),
                    "target_2": round(float(plan_prev["target_2"]) * raw_scale, 4),
                    "next_overhead_ref": (round(float(plan_prev["next_overhead_ref"]) * raw_scale, 4) if plan_prev.get("next_overhead_ref") is not None else None),
                    "tick_size": m.get("tick_size", 0.05),
                    "planned_qty": plan_prev["planned_qty"],
                    "risk_budget": plan_prev["risk_budget"],
                    "prior_close": round(float(bar_t["raw_close"]) if (bar_t and bar_t.get("raw_close")) else float(feat["last_close"]), 4),
                    "volume_ratio_20d": (feat.get("volume") or {}).get("volume_ratio_20d"),
                    "delivery_pct": (feat.get("delivery") or {}).get("latest_delivery_pct"),
                    "rs_vs_nifty_5d": (feat.get("relative_strength") or {}).get("rs_vs_nifty_5d"),
                    "rs_vs_benchmark_5d": (feat.get("relative_strength") or {}).get("rs_vs_benchmark_5d"),
                    "score": ev["score"],
                    "score_band": ev["score_band"],
                })

        day_cands.sort(key=lambda x: x["score"], reverse=True)
        total_signals += len(day_cands)
        daily_candidates_counts.append(len(day_cands))
        pending_plans = day_cands[:3]

    # 4. Aggregate Section 14.2 Performance & Walk-Forward Metrics
    n_trades = len(closed_trades)
    wins = [t for t in closed_trades if t["net_pnl"] > 0]
    losses = [t for t in closed_trades if t["net_pnl"] <= 0]
    gross_profit = sum(t["net_pnl"] for t in wins)
    gross_loss = abs(sum(t["net_pnl"] for t in losses))
    total_raw_gross_pnl = round(sum(t["raw_gross_pnl"] for t in closed_trades), 2)
    total_gross_pnl = round(sum(t["gross_pnl"] for t in closed_trades), 2)
    total_net_pnl = round(sum(t["net_pnl"] for t in closed_trades), 2)
    total_costs = round(sum(t["total_costs"] for t in closed_trades), 2)
    total_slippage_inr = round(sum(t["slippage_inr"] for t in closed_trades), 2)
    stat_comp_totals = {
        k: round(sum(t["cost_breakdown"][k] for t in closed_trades), 2)
        for k in ("brokerage", "stt", "exchange_charges", "ipft_charges", "sebi_charges", "stamp_duty", "dp_charges", "gst")
    }
    accounting_residual = round((total_raw_gross_pnl - total_slippage_inr - total_costs) - total_net_pnl, 4)
    all_trade_identities_ok = all(bool(t["accounting_identity_ok"]) for t in closed_trades)
    win_rate = round((len(wins) / n_trades) * 100.0, 2) if n_trades else 0.0
    pf = round(gross_profit / gross_loss, 3) if gross_loss > 0 else (round(gross_profit, 2) if gross_profit > 0 else 0.0)
    avg_win_inr = round(sum(t["net_pnl"] for t in wins) / len(wins), 2) if wins else 0.0
    avg_loss_inr = round(sum(t["net_pnl"] for t in losses) / len(losses), 2) if losses else 0.0
    avg_win_r = round(sum(t["realized_r"] for t in wins) / len(wins), 3) if wins else 0.0
    avg_loss_r = round(sum(t["realized_r"] for t in losses) / len(losses), 3) if losses else 0.0
    exp_inr = round(total_net_pnl / n_trades, 2) if n_trades else 0.0
    exp_r = round(sum(t["realized_r"] for t in closed_trades) / n_trades, 3) if n_trades else 0.0
    holds = [t["holding_sessions"] for t in closed_trades]
    slips = [t["slippage_inr"] for t in closed_trades]

    def _group_stats(key_fn) -> dict[str, Any]:
        buckets: dict[str, list[dict[str, Any]]] = {}
        for t in closed_trades:
            ks = key_fn(t)
            for k in (ks if isinstance(ks, list) else [ks]):
                buckets.setdefault(str(k), []).append(t)
        return {
            k: {
                "trades": len(v),
                "win_rate_pct": round(sum(1 for x in v if x["net_pnl"] > 0) / len(v) * 100.0, 2),
                "net_pnl": round(sum(x["net_pnl"] for x in v), 2),
                "avg_r": round(sum(x["realized_r"] for x in v) / len(v), 3),
            }
            for k, v in sorted(buckets.items())
        }

    # Multi-Fold Chronological Walk-Forward + 5-Session Embargo + Untouched 20% Out-of-Sample Holdout
    split_idx = max(1, int(len(sim_dates) * 0.60))
    split_date = sim_dates[min(split_idx, len(sim_dates) - 1)].isoformat()
    is_trades = [t for t in closed_trades if t["entry_date"] < split_date]
    oos_trades = [t for t in closed_trades if t["entry_date"] >= split_date]

    def _slice_summary(arr: list[dict[str, Any]]) -> dict[str, Any]:
        if not arr:
            return {"trades": 0, "win_rate_pct": 0.0, "net_pnl": 0.0, "expectancy_r": 0.0}
        return {
            "trades": len(arr),
            "win_rate_pct": round(sum(1 for x in arr if x["net_pnl"] > 0) / len(arr) * 100.0, 2),
            "net_pnl": round(sum(x["net_pnl"] for x in arr), 2),
            "expectancy_r": round(sum(x["realized_r"] for x in arr) / len(arr), 3),
        }

    # Build chronological folds + untouched 20% holdout with 5-session embargo
    embargo = 5
    holdout_n = max(1, int(len(sim_dates) * 0.20))
    holdout_start_idx = max(1, len(sim_dates) - holdout_n)
    dev_end_idx = max(1, holdout_start_idx - embargo)
    dev_dates = sim_dates[:dev_end_idx]
    holdout_dates = sim_dates[holdout_start_idx:]
    holdout_start_s = holdout_dates[0].isoformat()
    holdout_end_s = holdout_dates[-1].isoformat()
    holdout_trades = [t for t in closed_trades if holdout_start_s <= t["entry_date"] <= holdout_end_s]

    folds: list[dict[str, Any]] = []
    if len(dev_dates) >= 30:
        fold_step = max(10, len(dev_dates) // 4)
        for k in range(3):
            tr_end = min(len(dev_dates) - 1, fold_step * (k + 1) - 1)
            te_start = tr_end + embargo + 1
            te_end = min(len(dev_dates) - 1, te_start + fold_step - 1)
            if te_start >= len(dev_dates) or te_end < te_start:
                break
            fs, fe = dev_dates[te_start].isoformat(), dev_dates[te_end].isoformat()
            f_trades = [t for t in closed_trades if fs <= t["entry_date"] <= fe]
            folds.append({
                "fold": f"WF_FOLD_{k + 1}",
                "train_start": dev_dates[0].isoformat(),
                "train_end": dev_dates[tr_end].isoformat(),
                "embargo_sessions": embargo,
                "test_start": fs,
                "test_end": fe,
                "test_sessions": te_end - te_start + 1,
                **_slice_summary(f_trades),
            })

    gap_through_count = sum(1 for t in closed_trades if t["exit_reason"] == "GAP_THROUGH_STOP")
    caveats = [
        "SURVIVORSHIP_BIAS_WARNING: Active 10-index constituent membership snapshot is applied retroactively across historical dates because official historical point-in-time constituent archives are unavailable from niftyindices.com.",
        "UNVERIFIED_CORPORATE_EVENTS_HISTORICAL: Historical corporate announcements, quarterly results blackouts, and board-meeting calendars are not configured; event-risk filtering was inactive in this simulation.",
        "DAILY_BAR_ONLY_INTRABAR_APPROXIMATION: Daily OHLC bars cannot verify 15-minute ORB, VWAP, or intraday volume triggers; entries use max(open, entry_trigger) + slippage with strict t+1 risk/target re-validation.",
    ]

    report = {
        "status": "COMPLETED",
        "strategy_id": cfg.strategy_id,
        "strategy_version": cfg.strategy_version,
        "target_model_version": target_model_version,
        "execution_granularity": "DAILY_BAR_APPROXIMATION",
        "config_hash": cfg.config_hash,
        "data_source_label": data_source_label,
        "start_date": sim_dates[0].isoformat(),
        "end_date": sim_dates[-1].isoformat(),
        "sessions_simulated": len(sim_dates),
        "initial_capital": round(initial_capital, 2),
        "ending_capital": round(capital, 2),
        "total_return_pct": round(((capital - initial_capital) / initial_capital) * 100.0, 2),
        "total_signals": total_signals,
        "total_trades": n_trades,
        "signal_to_entry_conversion_pct": round((n_trades / total_signals) * 100.0, 2) if total_signals else 0.0,
        "avg_candidates_per_day": round(sum(daily_candidates_counts) / max(1, len(daily_candidates_counts)), 2),
        "exposure_days": exposure_days,
        "exposure_pct": round((exposure_days / len(sim_dates)) * 100.0, 2),
        "win_rate_pct": win_rate,
        "avg_win_inr": avg_win_inr,
        "avg_loss_inr": avg_loss_inr,
        "avg_win_r": avg_win_r,
        "avg_loss_r": avg_loss_r,
        "expectancy_inr": exp_inr,
        "expectancy_r": exp_r,
        "profit_factor": pf,
        "median_holding_sessions": round(float(statistics.median(holds)), 2) if holds else 0.0,
        "mean_holding_sessions": round(float(statistics.mean(holds)), 2) if holds else 0.0,
        "max_drawdown_inr": round(max_dd_inr, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "max_recovery_sessions": max_recovery_sessions,
        "avg_mfe_r": round(statistics.mean([t["mfe_r"] for t in closed_trades]), 3) if closed_trades else 0.0,
        "avg_mae_r": round(statistics.mean([t["mae_r"] for t in closed_trades]), 3) if closed_trades else 0.0,
        "gross_pnl": total_gross_pnl,
        "raw_gross_pnl": total_raw_gross_pnl,
        "total_costs": total_costs,
        "net_pnl": total_net_pnl,
        "cost_reconciliation": {
            "pre_slippage_raw_gross_pnl": total_raw_gross_pnl,
            "execution_slippage_inr": total_slippage_inr,
            "post_slippage_gross_pnl": total_gross_pnl,
            "statutory_and_brokerage_costs": total_costs,
            "statutory_breakdown": stat_comp_totals,
            "total_all_in_friction": round(total_slippage_inr + total_costs, 2),
            "net_pnl": total_net_pnl,
            "identity_formula": "pre_slippage_raw_gross_pnl - execution_slippage_inr - statutory_and_brokerage_costs == net_pnl",
            "identity_residual_inr": accounting_residual,
            "all_trades_reconciled": all_trade_identities_ok,
            "slippage_embedded_in_fill_prices": True,
            "slippage_double_counted": False,
        },
        "metrics": {
            "initial_capital": round(initial_capital, 2),
            "ending_capital": round(capital, 2),
            "total_return_pct": round(((capital - initial_capital) / initial_capital) * 100.0, 2),
            "total_signals": total_signals,
            "total_trades": n_trades,
            "win_rate_pct": win_rate,
            "expectancy_r": exp_r,
            "profit_factor": pf,
            "max_drawdown_pct": round(max_dd_pct, 2),
            "gross_pnl": total_gross_pnl,
            "net_pnl": total_net_pnl,
            "total_costs": total_costs,
            "avg_win_r": avg_win_r,
            "avg_loss_r": avg_loss_r,
        },
        "slippage_distribution": {
            "total_slippage_inr": round(sum(slips), 2),
            "median_slippage_inr": round(float(statistics.median(slips)), 2) if slips else 0.0,
            "max_slippage_inr": round(max(slips), 2) if slips else 0.0,
        },
        "walk_forward_split": {
            "split_date": split_date,
            "in_sample": _slice_summary(is_trades),
            "out_of_sample": _slice_summary(oos_trades),
        },
        "walk_forward": {
            "split_date": split_date,
            "in_sample": _slice_summary(is_trades),
            "out_of_sample": _slice_summary(oos_trades),
            "chronological_folds": folds,
            "untouched_holdout": {
                "start_date": holdout_start_s,
                "end_date": holdout_end_s,
                "sessions": len(holdout_dates),
                "embargo_sessions": embargo,
                **_slice_summary(holdout_trades),
            },
        },
        "skipped_execution_gates": skipped_execution_gates,
        "gap_through_stop_count": gap_through_count,
        "caveats": caveats,
        "breakdowns": {
            "by_index_membership": _group_stats(lambda t: t["memberships"]),
            "by_market_regime": _group_stats(lambda t: t["market_regime"]),
            "by_sector_benchmark": _group_stats(lambda t: t["sector_benchmark"]),
            "by_breakout_type": _group_stats(lambda t: t["breakout_type"]),
            "by_score_band": _group_stats(lambda t: t["score_band"]),
            "by_year": _group_stats(lambda t: t["year"]),
            "by_volume_expansion": _group_stats(
                lambda t: "UNKNOWN" if t.get("volume_ratio_20d") is None else (
                    "1.5x_to_2.5x" if t["volume_ratio_20d"] < 2.5 else ("2.5x_to_4.0x" if t["volume_ratio_20d"] < 4.0 else "GE_4.0x")
                )
            ),
            "by_delivery_participation": _group_stats(
                lambda t: "UNAVAILABLE_HISTORICAL" if t.get("delivery_pct") is None else (
                    "LT_40pct" if t["delivery_pct"] < 40.0 else ("40_to_60pct" if t["delivery_pct"] < 60.0 else "GE_60pct")
                )
            ),
            "by_relative_strength_5d": _group_stats(
                lambda t: "UNKNOWN" if t.get("rs_vs_nifty_5d") is None else (
                    "RS_LT_2pct" if t["rs_vs_nifty_5d"] < 0.02 else ("RS_2_to_6pct" if t["rs_vs_nifty_5d"] < 0.06 else "RS_GE_6pct")
                )
            ),
            "by_entry_gap_pct": _group_stats(
                lambda t: "NEG_OR_FLAT" if t["entry_gap_pct"] <= 0.0 else (
                    "GAP_0_to_0.5pct" if t["entry_gap_pct"] <= 0.5 else ("GAP_0.5_to_1.5pct" if t["entry_gap_pct"] <= 1.5 else "GAP_1.5_to_3.0pct")
                )
            ),
            "by_planned_net_r": _group_stats(
                lambda t: "1.5R_to_1.75R" if t["planned_net_r"] < 1.75 else ("1.75R_to_2.0R" if t["planned_net_r"] < 2.0 else "GE_2.0R")
            ),
        },
        "sample_size_warning": (
            "Sample size below 100 trades — treat strictly as an initial sanity check; do not call strategy profitable without larger out-of-sample & paper-trading validation."
            if n_trades < 100 else "Evaluate walk-forward out-of-sample stability and paper-trading slippage before capital deployment."
        ),
        "experimental_modules_status": {
            "gap_fill_enabled": False,
            "mean_reversion_enabled": False,
            "note": "Experimental modules isolated and OFF by default per Addendum Section 2.2.",
        },
        "equity_curve": equity_curve,
        "trades": closed_trades,
    }

    if persist:
        rec = NseSwingBacktestRun(
            strategy_id=cfg.strategy_id,
            strategy_version=cfg.strategy_version,
            config_hash=cfg.config_hash,
            start_date=sim_dates[0],
            end_date=sim_dates[-1],
            initial_capital=initial_capital,
            ending_capital=capital,
            total_signals=total_signals,
            total_trades=n_trades,
            win_rate_pct=win_rate,
            expectancy_r=exp_r,
            profit_factor=pf,
            max_drawdown_pct=round(max_dd_pct, 2),
            gross_pnl=total_gross_pnl,
            net_pnl=total_net_pnl,
            data_source_label=data_source_label,
            report_json=json.dumps(report, default=str),
        )
        session.add(rec)
        session.commit()
        report["backtest_id"] = rec.id

    return report


def run_intraday_15m_orb_vwap_backtest(
    session: Session,
    *,
    start_date: date,
    end_date: date,
    initial_capital: float = 300_000.0,
    risk_per_trade_pct: float = 0.35,
    exit_target_mode: str = "target_1",
    slippage_bps: float = 10.0,
    stod_rvol_min: float = 1.20,
    max_chase_above_breakout_pct: float = 2.0,
    data_source_label: str = "LIVE_OFFICIAL_15M_INTRADAY",
    persist: bool = True,
    precomputed_signals: dict[str, Any] | None = None,
    intraday_bars_cache: dict[str, dict[date, list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """V3 Full-Universe Historical Backtest using genuine 15-minute ORB + Session VWAP + STOD_RVOL execution."""
    sig_ctx = precomputed_signals or collect_historical_daily_signals(
        session,
        start_date=start_date,
        end_date=end_date,
        reference_capital=initial_capital,
        risk_per_trade_pct=risk_per_trade_pct,
    )
    cfg = sig_ctx["cfg"]
    r_cfg = cfg.raw["risk"]
    sim_dates: list[date] = sig_ctx["sim_dates"]
    signals_by_date: dict[date, list[dict[str, Any]]] = sig_ctx["signals_by_date"]
    stock_bar_by_iid_date: dict[str, dict[date, dict[str, Any]]] = sig_ctx["stock_bar_by_iid_date"]
    demerger_exdates_by_iid: dict[str, set[date]] = sig_ctx["demerger_exdates_by_iid"]

    sig_iids = sorted({str(s["instrument_id"]) for s in sig_ctx["all_signals"] if s.get("instrument_id")})
    if intraday_bars_cache is None:
        bars_by_iid_date: dict[str, dict[date, list[dict[str, Any]]]] = {iid: {} for iid in sig_iids}
        if sig_iids:
            win_lo = datetime.combine(sim_dates[0] - timedelta(days=15), dt_time(0, 0), tzinfo=timezone.utc)
            win_hi = datetime.combine(sim_dates[-1] + timedelta(days=15), dt_time(23, 59), tzinfo=timezone.utc)
            for i in range(0, len(sig_iids), 300):
                chunk = sig_iids[i : i + 300]
                rows = session.scalars(
                    select(NseSwingIntradayBar)
                    .where(
                        NseSwingIntradayBar.instrument_id.in_(chunk),
                        NseSwingIntradayBar.interval == "15m",
                        NseSwingIntradayBar.bar_start >= win_lo,
                        NseSwingIntradayBar.bar_start <= win_hi,
                    )
                    .order_by(NseSwingIntradayBar.instrument_id.asc(), NseSwingIntradayBar.bar_start.asc())
                ).all()
                for r in rows:
                    ist_dt = r.bar_start.astimezone(IST)
                    ist_d = ist_dt.date()
                    bars_by_iid_date.setdefault(r.instrument_id, {}).setdefault(ist_d, []).append({
                        "bar_start": r.bar_start,
                        "ist_time": ist_dt.time().replace(tzinfo=None),
                        "open": float(r.open),
                        "high": float(r.high),
                        "low": float(r.low),
                        "close": float(r.close),
                        "volume": int(r.volume),
                        "vwap": float(r.vwap) if r.vwap is not None else float(r.close),
                    })
    else:
        bars_by_iid_date = intraday_bars_cache

    sorted_15m_dates_by_iid = {
        iid: sorted(dmap.keys()) for iid, dmap in bars_by_iid_date.items()
    }

    cost_model = DeliveryCostModel(broker_name=str(r_cfg.get("broker_profile", "upstox")).upper(), default_slippage_pct=0.0)
    max_hold = int(r_cfg.get("holding_period_sessions", 5))
    max_gap_pct = float(cfg.raw["entry"].get("no_chase_max_gap_pct", 3.0))
    min_stop_dist_pct = float(r_cfg.get("min_stop_distance_pct", 0.35))
    max_stop_dist_pct = float(r_cfg.get("max_stop_distance_pct", 2.50))
    min_realistic_r = float(r_cfg.get("minimum_realistic_reward_r", 1.5))
    max_concurrent = int(r_cfg.get("max_concurrent_positions", 3))
    max_open_risk_pct = float(r_cfg.get("max_open_portfolio_risk_pct", 1.0)) / 100.0
    cash_reserve_pct = float(r_cfg.get("cash_reserve_pct", 25.0)) / 100.0
    max_single_pos_pct = float(r_cfg.get("max_single_position_pct", 25.0)) / 100.0
    max_realistic_target_pct = float(r_cfg.get("max_realistic_target_move_pct", 15.0))
    cutoff_bar_start = dt_time(14, 15)  # 14:15-14:30 bar is the final bar closing <= 14:30 IST

    capital = float(initial_capital)
    peak_capital = capital
    max_dd_pct = 0.0
    max_dd_inr = 0.0
    dd_start_idx: int | None = None
    max_recovery_sessions = 0

    open_positions: list[dict[str, Any]] = []
    closed_trades: list[dict[str, Any]] = []
    signal_outcomes: list[dict[str, Any]] = []
    outcome_counts: dict[str, int] = {}
    equity_curve: list[dict[str, Any]] = [{"trade_date": sim_dates[0].isoformat(), "equity": round(capital, 2), "drawdown_pct": 0.0}]
    daily_candidates_counts: list[int] = []
    total_signals = 0
    exposure_days = 0
    exit_daily_fallback_count = 0

    def _record_outcome(sig: dict[str, Any], outcome: str, detail: str = "") -> None:
        outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
        signal_outcomes.append({
            "symbol": sig["symbol"],
            "signal_date": sig["signal_date"].isoformat(),
            "score": sig["score"],
            "market_regime": sig["market_regime"],
            "outcome": outcome,
            "detail": detail,
        })

    def _finalize_trade(pos: dict[str, Any], exit_dt: date, raw_exit: float, exit_reason: str, exit_bar_ts: str | None) -> None:
        nonlocal capital
        adj_exit = round(raw_exit * (1.0 - slippage_bps / 10_000.0), 4)
        exit_slip = (raw_exit - adj_exit) * pos["qty"]
        rt = cost_model.compute_trade_costs(pos["qty"], pos["entry_price"], adj_exit, entry_date=pos["entry_date"], exit_date=exit_dt)
        raw_gross_pnl = (raw_exit - pos["raw_entry_price"]) * pos["qty"]
        total_slip = pos["entry_slip"] + exit_slip
        post_slip_gross_pnl = (adj_exit - pos["entry_price"]) * pos["qty"]
        net_pnl = post_slip_gross_pnl - rt.total_costs
        capital += net_pnl
        realized_r = round(net_pnl / max(pos["risk_budget"], 1.0), 3)
        acct_ok = abs((raw_gross_pnl - total_slip - rt.total_costs) - net_pnl) <= 0.05
        closed_trades.append({
            "symbol": pos["symbol"],
            "signal_date": pos["signal_date"].isoformat(),
            "memberships": pos["memberships"],
            "sector_benchmark": pos["sector_benchmark"],
            "market_regime": pos["market_regime"],
            "breakout_type": pos["breakout_type"],
            "score": pos["score"],
            "score_band": pos["score_band"],
            "entry_date": pos["entry_date"].isoformat(),
            "entry_bar_time": pos["entry_bar_time"],
            "exit_date": exit_dt.isoformat(),
            "exit_bar_time": exit_bar_ts,
            "year": exit_dt.year,
            "raw_entry_price": round(pos["raw_entry_price"], 4),
            "entry_price": round(pos["entry_price"], 4),
            "raw_exit_price": round(raw_exit, 4),
            "exit_price": round(adj_exit, 4),
            "stop_price": round(pos["stop_price"], 4),
            "stop_source": pos["stop_source"],
            "active_target": round(pos["active_target"], 4),
            "next_overhead_ref": pos.get("next_overhead_ref"),
            "qty": pos["qty"],
            "holding_sessions": pos["sessions_held"],
            "exit_reason": exit_reason,
            "entry_gap_pct": round(pos["entry_gap_pct"], 3),
            "stop_distance_pct": round(pos["stop_distance_pct"], 3),
            "planned_net_r": round(pos["planned_net_r"], 3),
            "gross_target_move_pct": round(pos["gross_target_move_pct"], 3),
            "orh": pos["orh"],
            "orl": pos["orl"],
            "trigger_vwap": pos["trigger_vwap"],
            "stod_rvol": pos["stod_rvol"],
            "rvol_source": pos["rvol_source"],
            "volume_ratio_20d": pos.get("volume_ratio_20d"),
            "delivery_pct": pos.get("delivery_pct"),
            "rs_vs_nifty_5d": pos.get("rs_vs_nifty_5d"),
            "rs_vs_benchmark_5d": pos.get("rs_vs_benchmark_5d"),
            "raw_gross_pnl": round(raw_gross_pnl, 2),
            "entry_slippage_inr": round(pos["entry_slip"], 2),
            "exit_slippage_inr": round(exit_slip, 2),
            "slippage_inr": round(total_slip, 2),
            "post_slippage_gross_pnl": round(post_slip_gross_pnl, 2),
            "gross_pnl": round(post_slip_gross_pnl, 2),
            "statutory_costs": round(rt.total_costs, 2),
            "total_costs": round(rt.total_costs, 2),
            "cost_breakdown": {
                "brokerage": round(rt.brokerage, 2),
                "stt": round(rt.stt, 2),
                "exchange_charges": round(rt.exchange_charges, 2),
                "ipft_charges": round(rt.ipft_charges, 2),
                "sebi_charges": round(rt.sebi_charges, 2),
                "stamp_duty": round(rt.stamp_duty, 2),
                "dp_charges": round(rt.dp_charges, 2),
                "gst": round(rt.gst, 2),
            },
            "total_all_in_friction": round(total_slip + rt.total_costs, 2),
            "net_pnl": round(net_pnl, 2),
            "accounting_identity_ok": acct_ok,
            "realized_r": realized_r,
            "mfe_r": round(pos["mfe_r"], 3),
            "mae_r": round(pos["mae_r"], 3),
        })

    def _simulate_bars_on_session(
        pos: dict[str, Any],
        td: date,
        next_td: date | None,
        bars_15m: list[dict[str, Any]],
        is_entry_day: bool,
    ) -> bool:
        nonlocal exit_daily_fallback_count
        pos["sessions_held"] += 1
        risk_r = max(pos["entry_price"] - pos["stop_price"], 0.01)

        if bars_15m:
            # Overnight gap-through-stop check at 09:15 bar open (subsequent sessions only)
            if not is_entry_day and bars_15m[0]["open"] <= pos["stop_price"]:
                _finalize_trade(pos, td, bars_15m[0]["open"], "GAP_THROUGH_STOP", bars_15m[0]["bar_start"].isoformat())
                return True
            for b in bars_15m:
                pos["mfe_r"] = max(pos["mfe_r"], (b["high"] - pos["entry_price"]) / risk_r)
                pos["mae_r"] = min(pos["mae_r"], (b["low"] - pos["entry_price"]) / risk_r)
                # Conservative STOP_FIRST same-15m-bar policy
                if b["low"] <= pos["stop_price"]:
                    _finalize_trade(pos, td, pos["stop_price"], "STRUCTURAL_STOP", b["bar_start"].isoformat())
                    return True
                if b["high"] >= pos["active_target"]:
                    _finalize_trade(pos, td, pos["active_target"], "TARGET_HIT", b["bar_start"].isoformat())
                    return True
            last_c = bars_15m[-1]["close"]
            last_ts = bars_15m[-1]["bar_start"].isoformat()
        else:
            d_bar = stock_bar_by_iid_date.get(pos["instrument_id"], {}).get(td)
            if d_bar is None:
                return False
            exit_daily_fallback_count += 1
            o = float(d_bar.get("raw_open", d_bar["open"]))
            h = float(d_bar.get("raw_high", d_bar["high"]))
            l = float(d_bar.get("raw_low", d_bar["low"]))
            c = float(d_bar.get("raw_close", d_bar["close"]))
            pos["mfe_r"] = max(pos["mfe_r"], (h - pos["entry_price"]) / risk_r)
            pos["mae_r"] = min(pos["mae_r"], (l - pos["entry_price"]) / risk_r)
            if not is_entry_day and o <= pos["stop_price"]:
                _finalize_trade(pos, td, o, "GAP_THROUGH_STOP", None)
                return True
            if l <= pos["stop_price"]:
                _finalize_trade(pos, td, pos["stop_price"], "STRUCTURAL_STOP", None)
                return True
            if h >= pos["active_target"]:
                _finalize_trade(pos, td, pos["active_target"], "TARGET_HIT", None)
                return True
            last_c = c
            last_ts = None

        if next_td is not None and next_td in demerger_exdates_by_iid.get(pos["instrument_id"], set()):
            _finalize_trade(pos, td, last_c, "EXIT_CORPORATE_ACTION_PRE_EXDATE", last_ts)
            return True
        if last_c < pos["breakout_level"]:
            _finalize_trade(pos, td, last_c, "FAILED_BREAKOUT_CLOSE", last_ts)
            return True
        if pos["sessions_held"] >= max_hold:
            _finalize_trade(pos, td, last_c, "TIME_EXIT_5_SESSIONS", last_ts)
            return True
        return False

    for day_idx, td in enumerate(sim_dates):
        next_td = sim_dates[day_idx + 1] if (day_idx + 1) < len(sim_dates) else None

        # Step A: Manage already-open positions chronologically on 15m bars of day `td`
        still_open: list[dict[str, Any]] = []
        for pos in open_positions:
            td_bars = bars_by_iid_date.get(pos["instrument_id"], {}).get(td, [])
            closed_now = _simulate_bars_on_session(pos, td, next_td, td_bars, is_entry_day=False)
            if not closed_now:
                still_open.append(pos)
        open_positions = still_open

        # Step B: Evaluate previous day's qualifying daily signals on today's 15m bars (09:15..14:30 IST)
        if day_idx > 0:
            prev_td = sim_dates[day_idx - 1]
            cands = signals_by_date.get(prev_td, [])
            daily_candidates_counts.append(len(cands))
            total_signals += len(cands)

            for sig in cands:
                iid = sig["instrument_id"]
                sym = sig["symbol"]
                if td in demerger_exdates_by_iid.get(iid, set()):
                    _record_outcome(sig, "CORPORATE_ACTION_EXDATE", "Entry blocked on verified demerger ex-date.")
                    continue
                if any(p["symbol"] == sym for p in open_positions):
                    _record_outcome(sig, "DUPLICATE_OPEN_POSITION", "Symbol already open in portfolio.")
                    continue

                td_bars = bars_by_iid_date.get(iid, {}).get(td, [])
                if len(td_bars) < 3 or td_bars[0]["ist_time"] != dt_time(9, 15) or td_bars[0]["volume"] <= 0:
                    _record_outcome(sig, "DATA_INCOMPLETE_INTRADAY", "Missing 09:15-09:30 opening range 15m bar.")
                    continue

                bar0 = td_bars[0]
                orh = bar0["high"]
                orl = bar0["low"]
                gap_pct = ((bar0["open"] - sig["prior_close"]) / sig["prior_close"] * 100.0) if sig["prior_close"] > 0 else 0.0
                if gap_pct > max_gap_pct:
                    _record_outcome(sig, "SKIP_NO_CHASE_GAP", f"Opening gap {gap_pct:.2f}% > {max_gap_pct:.1f}% limit.")
                    continue

                # Build prior 5-session cumulative volume baseline for STOD_RVOL
                all_d = sorted_15m_dates_by_iid.get(iid, [])
                p_idx = bisect_right(all_d, td) - 1
                prior_dates = all_d[max(0, p_idx - 5) : max(0, p_idx)]
                prior_cum_by_time: dict[dt_time, list[int]] = {}
                for pd in prior_dates:
                    pbars = bars_by_iid_date[iid].get(pd, [])
                    cvol = 0
                    for pb in pbars:
                        cvol += pb["volume"]
                        prior_cum_by_time.setdefault(pb["ist_time"], []).append(cvol)

                cum_vol_today = bar0["volume"]
                confirm_idx: int | None = None
                confirm_stod_rvol = 0.0
                confirm_rvol_src = ""
                confirm_vwap = bar0["vwap"]
                saw_breakout_over_chase = False
                fail_reasons_seen: dict[str, int] = {}

                for b_idx in range(1, len(td_bars)):
                    b = td_bars[b_idx]
                    cum_vol_today += b["volume"]
                    bt = b["ist_time"]
                    if bt > cutoff_bar_start or (b_idx + 1) >= len(td_bars):
                        break

                    prior_list = prior_cum_by_time.get(bt, [])
                    if len(prior_list) >= 3:
                        base_vol = float(statistics.median(prior_list))
                        rvol_src = "STOD_RVOL_5D_MEDIAN"
                    else:
                        med_20d = float(sig.get("median_20d_daily_volume") or 0)
                        base_vol = med_20d * ((b_idx + 1) / 25.0)
                        rvol_src = "DAILY_PROPORTIONAL_FALLBACK"
                    stod_rvol = (cum_vol_today / base_vol) if base_vol > 0 else 0.0

                    pass_orh = b["close"] > orh
                    pass_brk = b["close"] > sig["breakout_level"]
                    pass_vwap = b["close"] >= b["vwap"]
                    pass_rvol = stod_rvol >= stod_rvol_min
                    chase_pct = ((b["close"] - sig["breakout_level"]) / sig["breakout_level"] * 100.0) if sig["breakout_level"] > 0 else 0.0
                    pass_chase = chase_pct <= max_chase_above_breakout_pct

                    if pass_orh and pass_brk and pass_vwap and pass_rvol and pass_chase:
                        confirm_idx = b_idx
                        confirm_stod_rvol = round(stod_rvol, 3)
                        confirm_rvol_src = rvol_src
                        confirm_vwap = b["vwap"]
                        break

                    if pass_orh and pass_brk and pass_vwap and pass_rvol and not pass_chase:
                        saw_breakout_over_chase = True
                    if not pass_brk:
                        fail_reasons_seen["BREAKOUT_NOT_BROKEN"] = fail_reasons_seen.get("BREAKOUT_NOT_BROKEN", 0) + 1
                    elif not pass_orh:
                        fail_reasons_seen["ORH_NOT_BROKEN"] = fail_reasons_seen.get("ORH_NOT_BROKEN", 0) + 1
                    elif not pass_vwap:
                        fail_reasons_seen["VWAP_FAILED"] = fail_reasons_seen.get("VWAP_FAILED", 0) + 1
                    elif not pass_rvol:
                        fail_reasons_seen["STOD_RVOL_FAILED"] = fail_reasons_seen.get("STOD_RVOL_FAILED", 0) + 1

                if confirm_idx is None:
                    if saw_breakout_over_chase:
                        _record_outcome(sig, "SKIP_NO_CHASE_TRIGGER", f"15m trigger close exceeded +{max_chase_above_breakout_pct:.1f}% above breakout level.")
                    else:
                        top_fail = max(fail_reasons_seen.items(), key=lambda x: x[1])[0] if fail_reasons_seen else "NO_BARS_BEFORE_CUTOFF"
                        _record_outcome(sig, f"EXPIRED_NO_TRIGGER:{top_fail}", "No 15m bar <=14:30 satisfied ORB+Breakout+VWAP+RVOL.")
                    continue

                # Portfolio limits
                if len(open_positions) >= max_concurrent or any(p["sector_benchmark"] == sig["sector_benchmark"] for p in open_positions):
                    _record_outcome(sig, "NO_TRADE_PORTFOLIO_LIMIT", "Max concurrent positions (3) or sector cap reached.")
                    continue

                # Post-trigger bar open fill (strictly ZERO lookahead)
                fill_bar = td_bars[confirm_idx + 1]
                raw_fill = fill_bar["open"]
                tick_sz = float(sig.get("tick_size") or 0.05)
                adj_entry = _round_to_tick(raw_fill * (1.0 + slippage_bps / 10_000.0), tick_sz, direction="up")

                orl_stop = _round_to_tick(orl - tick_sz, tick_sz, direction="down")
                if orl_stop > sig["stop_price"]:
                    eff_stop = orl_stop
                    stop_src = "OPENING_RANGE_LOW"
                else:
                    eff_stop = sig["stop_price"]
                    stop_src = "BREAKOUT_LEVEL_INVALIDATION"

                risk_ps = adj_entry - eff_stop
                stop_dist_pct = (risk_ps / adj_entry) * 100.0 if adj_entry > 0 else 0.0
                if risk_ps <= 0 or stop_dist_pct < min_stop_dist_pct or stop_dist_pct > max_stop_dist_pct:
                    _record_outcome(sig, "NO_TRADE_STOP_DISTANCE", f"Stop distance {stop_dist_pct:.2f}% outside [{min_stop_dist_pct}, {max_stop_dist_pct}]%.")
                    continue

                # Check open portfolio risk <= 1.00% + cash reserve >= 25% + single pos <= 25%
                curr_open_risk = sum(p["risk_budget"] for p in open_positions)
                avail_risk = max(0.0, capital * max_open_risk_pct - curr_open_risk)
                actual_risk_budget = min(capital * (risk_per_trade_pct / 100.0), avail_risk)
                open_notional = sum(p["entry_price"] * p["qty"] for p in open_positions)
                deployable_cash = max(0.0, capital * (1.0 - cash_reserve_pct) - open_notional)
                max_pos_notional = min(deployable_cash, capital * max_single_pos_pct)
                qty_by_cap = int(max_pos_notional // adj_entry) if adj_entry > 0 else 0

                adj_stop = round(eff_stop * (1.0 - slippage_bps / 10_000.0), 4)
                prelim_qty = max(1, min(int(actual_risk_budget // max(risk_ps, 0.01)), qty_by_cap))
                stop_rt_est = cost_model.compute_trade_costs(prelim_qty, adj_entry, adj_stop, entry_date=td, exit_date=td)
                net_stop_risk_ps = (adj_entry - adj_stop) + (stop_rt_est.total_costs / max(1, prelim_qty))
                actual_qty = min(int(actual_risk_budget // max(net_stop_risk_ps, 0.01)), qty_by_cap)
                if actual_qty <= 0:
                    _record_outcome(sig, "NO_TRADE_PORTFOLIO_LIMIT", "Quantity became 0 after capital/risk/cost sizing.")
                    continue

                solved = solve_post_cost_targets(
                    raw_entry=raw_fill,
                    stop_price=eff_stop,
                    qty=actual_qty,
                    trade_date=td,
                    tick_size=tick_sz,
                    slippage_bps=slippage_bps,
                    broker_profile=str(r_cfg.get("broker_profile", "upstox")),
                    min_net_r=min_realistic_r,
                    t2_net_r=2.0,
                    next_overhead_ref=sig.get("next_overhead_ref"),
                    max_realistic_target_pct=max_realistic_target_pct,
                    cost_model=cost_model,
                )
                if not solved["feasible"]:
                    _record_outcome(sig, f"NO_TRADE_REWARD_RISK:{solved.get('rejection_code')}", solved.get("target_reason", ""))
                    continue

                active_tgt = solved["target_2"] if exit_target_mode == "target_2" else solved["target_1"]
                if adj_entry >= active_tgt:
                    _record_outcome(sig, "NO_TRADE_REWARD_RISK:ENTRY_ABOVE_TARGET", "Slippage-adjusted entry >= active target.")
                    continue
                actual_net_r = solved["net_r_at_t2"] if exit_target_mode == "target_2" else solved["net_r_at_t1"]

                entry_slip = (adj_entry - raw_fill) * actual_qty
                pos = {
                    **sig,
                    "entry_date": td,
                    "entry_bar_time": fill_bar["bar_start"].isoformat(),
                    "raw_entry_price": raw_fill,
                    "entry_price": adj_entry,
                    "entry_slip": entry_slip,
                    "entry_gap_pct": gap_pct,
                    "stop_price": eff_stop,
                    "stop_source": stop_src,
                    "stop_distance_pct": stop_dist_pct,
                    "planned_net_r": actual_net_r,
                    "gross_target_move_pct": solved["required_move_pct"],
                    "qty": actual_qty,
                    "risk_budget": round(solved["net_risk_inr"], 2),
                    "active_target": active_tgt,
                    "orh": orh,
                    "orl": orl,
                    "trigger_vwap": round(confirm_vwap, 4),
                    "stod_rvol": confirm_stod_rvol,
                    "rvol_source": confirm_rvol_src,
                    "sessions_held": 0,
                    "mfe_r": 0.0,
                    "mae_r": 0.0,
                }
                _record_outcome(sig, "TRIGGERED_EXECUTED", f"Filled {actual_qty} sh @ Rs {raw_fill:.2f} ({fill_bar['ist_time']}).")
                closed_same_day = _simulate_bars_on_session(pos, td, next_td, td_bars[confirm_idx + 1 :], is_entry_day=True)
                if not closed_same_day:
                    open_positions.append(pos)

        if open_positions:
            exposure_days += 1

        if capital > peak_capital:
            peak_capital = capital
            if dd_start_idx is not None:
                max_recovery_sessions = max(max_recovery_sessions, day_idx - dd_start_idx)
                dd_start_idx = None
        else:
            dd_inr = peak_capital - capital
            dd_pct = (dd_inr / peak_capital) * 100.0 if peak_capital > 0 else 0.0
            if dd_inr > 0 and dd_start_idx is None:
                dd_start_idx = day_idx
            max_dd_inr = max(max_dd_inr, dd_inr)
            max_dd_pct = max(max_dd_pct, dd_pct)
        equity_curve.append({
            "trade_date": td.isoformat(),
            "equity": round(capital, 2),
            "drawdown_pct": round(((peak_capital - capital) / peak_capital) * 100.0, 3) if peak_capital > 0 else 0.0,
        })

    n_trades = len(closed_trades)
    wins = [t for t in closed_trades if t["net_pnl"] > 0]
    losses = [t for t in closed_trades if t["net_pnl"] <= 0]
    gross_profit = sum(t["net_pnl"] for t in wins)
    gross_loss = abs(sum(t["net_pnl"] for t in losses))
    total_raw_gross_pnl = round(sum(t["raw_gross_pnl"] for t in closed_trades), 2)
    total_gross_pnl = round(sum(t["gross_pnl"] for t in closed_trades), 2)
    total_net_pnl = round(sum(t["net_pnl"] for t in closed_trades), 2)
    total_costs = round(sum(t["total_costs"] for t in closed_trades), 2)
    total_slippage_inr = round(sum(t["slippage_inr"] for t in closed_trades), 2)
    stat_comp_totals = {
        k: round(sum(t["cost_breakdown"][k] for t in closed_trades), 2)
        for k in ("brokerage", "stt", "exchange_charges", "ipft_charges", "sebi_charges", "stamp_duty", "dp_charges", "gst")
    }
    accounting_residual = round((total_raw_gross_pnl - total_slippage_inr - total_costs) - total_net_pnl, 4)
    all_trade_identities_ok = all(bool(t["accounting_identity_ok"]) for t in closed_trades)
    win_rate = round((len(wins) / n_trades) * 100.0, 2) if n_trades else 0.0
    pf = round(gross_profit / gross_loss, 3) if gross_loss > 0 else (round(gross_profit, 2) if gross_profit > 0 else 0.0)
    avg_win_inr = round(sum(t["net_pnl"] for t in wins) / len(wins), 2) if wins else 0.0
    avg_loss_inr = round(sum(t["net_pnl"] for t in losses) / len(losses), 2) if losses else 0.0
    avg_win_r = round(sum(t["realized_r"] for t in wins) / len(wins), 3) if wins else 0.0
    avg_loss_r = round(sum(t["realized_r"] for t in losses) / len(losses), 3) if losses else 0.0
    exp_inr = round(total_net_pnl / n_trades, 2) if n_trades else 0.0
    exp_r = round(sum(t["realized_r"] for t in closed_trades) / n_trades, 3) if n_trades else 0.0
    holds = [t["holding_sessions"] for t in closed_trades]
    slips = [t["slippage_inr"] for t in closed_trades]

    def _slice_summary(arr: list[dict[str, Any]]) -> dict[str, Any]:
        if not arr:
            return {"trades": 0, "win_rate_pct": 0.0, "net_pnl": 0.0, "expectancy_r": 0.0}
        return {
            "trades": len(arr),
            "win_rate_pct": round(sum(1 for x in arr if x["net_pnl"] > 0) / len(arr) * 100.0, 2),
            "net_pnl": round(sum(x["net_pnl"] for x in arr), 2),
            "expectancy_r": round(sum(x["realized_r"] for x in arr) / len(arr), 3),
        }

    def _group_stats(key_fn) -> dict[str, Any]:
        buckets: dict[str, list[dict[str, Any]]] = {}
        for t in closed_trades:
            ks = key_fn(t)
            for k in (ks if isinstance(ks, list) else [ks]):
                buckets.setdefault(str(k), []).append(t)
        return {
            k: {
                "trades": len(v),
                "win_rate_pct": round(sum(1 for x in v if x["net_pnl"] > 0) / len(v) * 100.0, 2),
                "net_pnl": round(sum(x["net_pnl"] for x in v), 2),
                "avg_r": round(sum(x["realized_r"] for x in v) / len(v), 3),
            }
            for k, v in sorted(buckets.items())
        }

    split_idx = max(1, int(len(sim_dates) * 0.60))
    split_date = sim_dates[min(split_idx, len(sim_dates) - 1)].isoformat()
    is_trades = [t for t in closed_trades if t["entry_date"] < split_date]
    oos_trades = [t for t in closed_trades if t["entry_date"] >= split_date]

    embargo = 5
    holdout_n = max(1, int(len(sim_dates) * 0.20))
    holdout_start_idx = max(1, len(sim_dates) - holdout_n)
    dev_end_idx = max(1, holdout_start_idx - embargo)
    dev_dates = sim_dates[:dev_end_idx]
    holdout_dates = sim_dates[holdout_start_idx:]
    holdout_start_s = holdout_dates[0].isoformat()
    holdout_end_s = holdout_dates[-1].isoformat()
    holdout_trades = [t for t in closed_trades if holdout_start_s <= t["entry_date"] <= holdout_end_s]
    in_sample_dev_trades = [t for t in closed_trades if t["entry_date"] < holdout_start_s]

    folds: list[dict[str, Any]] = []
    if len(dev_dates) >= 30:
        fold_step = max(10, len(dev_dates) // 4)
        for k in range(3):
            tr_end = min(len(dev_dates) - 1, fold_step * (k + 1) - 1)
            te_start = tr_end + embargo + 1
            te_end = min(len(dev_dates) - 1, te_start + fold_step - 1)
            if te_start >= len(dev_dates) or te_end < te_start:
                break
            fs, fe = dev_dates[te_start].isoformat(), dev_dates[te_end].isoformat()
            f_trades = [t for t in closed_trades if fs <= t["entry_date"] <= fe]
            folds.append({
                "fold": f"WF_FOLD_{k + 1}",
                "train_start": dev_dates[0].isoformat(),
                "train_end": dev_dates[tr_end].isoformat(),
                "embargo_sessions": embargo,
                "test_start": fs,
                "test_end": fe,
                "test_sessions": te_end - te_start + 1,
                **_slice_summary(f_trades),
            })

    report = {
        "status": "COMPLETED",
        "strategy_id": cfg.strategy_id,
        "strategy_version": cfg.strategy_version,
        "target_model_version": "v3_intraday_15m_orb_vwap",
        "execution_granularity": "INTRADAY_15M_VALIDATED",
        "config_hash": cfg.config_hash,
        "data_source_label": data_source_label,
        "start_date": sim_dates[0].isoformat(),
        "end_date": sim_dates[-1].isoformat(),
        "sessions_simulated": len(sim_dates),
        "initial_capital": round(initial_capital, 2),
        "ending_capital": round(capital, 2),
        "total_return_pct": round(((capital - initial_capital) / initial_capital) * 100.0, 2),
        "total_signals": total_signals,
        "total_trades": n_trades,
        "signal_to_entry_conversion_pct": round((n_trades / total_signals) * 100.0, 2) if total_signals else 0.0,
        "avg_candidates_per_day": round(sum(daily_candidates_counts) / max(1, len(daily_candidates_counts)), 2),
        "exposure_days": exposure_days,
        "exposure_pct": round((exposure_days / len(sim_dates)) * 100.0, 2),
        "win_rate_pct": win_rate,
        "avg_win_inr": avg_win_inr,
        "avg_loss_inr": avg_loss_inr,
        "avg_win_r": avg_win_r,
        "avg_loss_r": avg_loss_r,
        "expectancy_inr": exp_inr,
        "expectancy_r": exp_r,
        "profit_factor": pf,
        "median_holding_sessions": round(float(statistics.median(holds)), 2) if holds else 0.0,
        "mean_holding_sessions": round(float(statistics.mean(holds)), 2) if holds else 0.0,
        "max_drawdown_inr": round(max_dd_inr, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "max_recovery_sessions": max_recovery_sessions,
        "avg_mfe_r": round(statistics.mean([t["mfe_r"] for t in closed_trades]), 3) if closed_trades else 0.0,
        "avg_mae_r": round(statistics.mean([t["mae_r"] for t in closed_trades]), 3) if closed_trades else 0.0,
        "gross_pnl": total_gross_pnl,
        "raw_gross_pnl": total_raw_gross_pnl,
        "total_costs": total_costs,
        "net_pnl": total_net_pnl,
        "exit_daily_fallback_count": exit_daily_fallback_count,
        "signal_outcome_funnel": dict(sorted(outcome_counts.items(), key=lambda x: x[1], reverse=True)),
        "cost_reconciliation": {
            "pre_slippage_raw_gross_pnl": total_raw_gross_pnl,
            "execution_slippage_inr": total_slippage_inr,
            "post_slippage_gross_pnl": total_gross_pnl,
            "statutory_and_brokerage_costs": total_costs,
            "statutory_breakdown": stat_comp_totals,
            "total_all_in_friction": round(total_slippage_inr + total_costs, 2),
            "net_pnl": total_net_pnl,
            "identity_formula": "pre_slippage_raw_gross_pnl - execution_slippage_inr - statutory_and_brokerage_costs == net_pnl",
            "identity_residual_inr": accounting_residual,
            "all_trades_reconciled": all_trade_identities_ok,
            "slippage_embedded_in_fill_prices": True,
            "slippage_double_counted": False,
        },
        "metrics": {
            "initial_capital": round(initial_capital, 2),
            "ending_capital": round(capital, 2),
            "total_return_pct": round(((capital - initial_capital) / initial_capital) * 100.0, 2),
            "total_signals": total_signals,
            "total_trades": n_trades,
            "win_rate_pct": win_rate,
            "expectancy_r": exp_r,
            "profit_factor": pf,
            "max_drawdown_pct": round(max_dd_pct, 2),
            "gross_pnl": total_gross_pnl,
            "net_pnl": total_net_pnl,
            "total_costs": total_costs,
            "avg_win_r": avg_win_r,
            "avg_loss_r": avg_loss_r,
        },
        "slippage_distribution": {
            "total_slippage_inr": round(sum(slips), 2),
            "median_slippage_inr": round(float(statistics.median(slips)), 2) if slips else 0.0,
            "max_slippage_inr": round(max(slips), 2) if slips else 0.0,
        },
        "walk_forward_split": {
            "split_date": split_date,
            "in_sample": _slice_summary(is_trades),
            "out_of_sample": _slice_summary(oos_trades),
        },
        "walk_forward": {
            "split_date": split_date,
            "in_sample": _slice_summary(is_trades),
            "out_of_sample": _slice_summary(oos_trades),
            "chronological_folds": folds,
            "dev_pre_holdout": _slice_summary(in_sample_dev_trades),
            "untouched_holdout": {
                "start_date": holdout_start_s,
                "end_date": holdout_end_s,
                "sessions": len(holdout_dates),
                "embargo_sessions": embargo,
                **_slice_summary(holdout_trades),
            },
        },
        "gap_through_stop_count": sum(1 for t in closed_trades if t["exit_reason"] == "GAP_THROUGH_STOP"),
        "caveats": [
            "SURVIVORSHIP_BIAS_WARNING: Active 10-index constituent membership snapshot is applied retroactively across historical dates because historical constituent archives are unavailable.",
            "UNVERIFIED_CORPORATE_EVENTS_HISTORICAL: Historical corporate announcements & quarterly results blackouts are not configured across full 2024-2026 history (only verified demergers isolated).",
            "INTRADAY_15M_VALIDATED: Executed on genuine Upstox V3 15-minute candles with 09:15-09:30 ORH/ORL, cumulative session typical VWAP, STOD_RVOL, next-15m-bar open fills, and STOP_FIRST same-bar ordering.",
        ],
        "breakdowns": {
            "by_market_regime": _group_stats(lambda t: t["market_regime"]),
            "by_sector_benchmark": _group_stats(lambda t: t["sector_benchmark"]),
            "by_breakout_type": _group_stats(lambda t: t["breakout_type"]),
            "by_exit_reason": _group_stats(lambda t: t["exit_reason"]),
            "by_rvol_source": _group_stats(lambda t: t["rvol_source"]),
            "by_stop_source": _group_stats(lambda t: t["stop_source"]),
            "by_year": _group_stats(lambda t: t["year"]),
        },
        "sample_size_warning": (
            "Evaluated using genuine Upstox V3 15m intraday ORB+VWAP+STOD_RVOL triggers across full 501-stock universe."
            + (" Sample size < 100 trades." if n_trades < 100 else "")
        ),
        "equity_curve": equity_curve,
        "trades": closed_trades,
    }

    if persist:
        rec = NseSwingBacktestRun(
            strategy_id=cfg.strategy_id,
            strategy_version=cfg.strategy_version,
            config_hash=cfg.config_hash,
            start_date=sim_dates[0],
            end_date=sim_dates[-1],
            initial_capital=initial_capital,
            ending_capital=capital,
            total_signals=total_signals,
            total_trades=n_trades,
            win_rate_pct=win_rate,
            expectancy_r=exp_r,
            profit_factor=pf,
            max_drawdown_pct=round(max_dd_pct, 2),
            gross_pnl=total_gross_pnl,
            net_pnl=total_net_pnl,
            data_source_label=data_source_label,
            report_json=json.dumps(report, default=str),
        )
        session.add(rec)
        session.commit()
        report["backtest_id"] = rec.id

    return report
