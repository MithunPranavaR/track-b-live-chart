"""Phase 2.5 — Clean Reruns of Wyckoff Spring & Volume Liquidity Sweep (Post CA/Dust-Order Fixes),
Multibagger V2 Exact Same-Cohort 5x Winner Retention Trace (All 5 Individual Windows),
and Reconciled Full Monthly-Block Research Scorecard (Consistent Units).

STRICT GOVERNANCE:
- Strictly PRE-HOLDOUT ONLY: Equity Swing <= 2026-06-30; Multibagger <= 2026-12-23.
- Locked `v2_spec.py` untouched; WF4 explicitly flagged ALREADY_SEEN_IN_V1.
- Zero live broker orders; paper-only research.
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import text

from app.multibagger.v2_spec import WALK_FORWARD_WINDOWS
from app.services.swing.backtester import SwingBacktester
from app.services.swing.corporate_actions import CorporateActionManager
from app.storage.database import SessionLocal
from app.strategy_evolution.scorecard_audit import audit_independent_episodes

# Reuse verified Phase 2.4 MB_V2 simulator helpers (strictly read-only, locked v2_spec untouched!)
from scripts.run_phase24_mb_v2_gate_and_exits import (
    load_multibagger_universe_data,
    make_helpers,
    simulate_mb_window,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EVO_ARTIFACT_DIR = REPO_ROOT / "artifacts" / "evolution"
OUT_JSON = EVO_ARTIFACT_DIR / "PHASE25_RERUNS_MB_COHORT_AND_SCORECARD.json"


async def run_clean_wyckoff_and_vls_reruns() -> dict[str, Any]:
    """Items 3 & 4: Reconstruct Reliance Oct-2024 1:1 bonus + rerun Wyckoff Spring & Volume Liquidity Sweep cleanly!"""
    print("=== [Part A] Rerunning Wyckoff Spring & Volume Liquidity Sweep Post-Repair (2022-01-03..2026-06-30) ===", flush=True)
    bt_upstox = SwingBacktester(broker_name="UPSTOX")
    bt_zerodha = SwingBacktester(broker_name="ZERODHA")

    # 1. Reliance Oct-2024 1:1 Bonus Reconstruction Proof on LIVE DB chart_candles!
    ca_mgr = CorporateActionManager()
    rel_candles = await bt_upstox.data_service.get_stock_daily_candles("NSE_EQ|INE002A01018", lookback_days=1500)
    rel_window = [c for c in rel_candles if "2024-10-22" <= str(c.get("date") or "")[:10] <= "2024-11-01" or (1729555200 <= int(c.get("time") or 0) <= 1730505600)]
    rel_adj, was_adj = ca_mgr.adjust_candle_series("RELIANCE", rel_window, as_of_date="2024-11-01")
    rel_discs = ca_mgr.detect_unexplained_discontinuities("RELIANCE", rel_adj)
    reliance_proof = {
        "bars_checked": len(rel_window),
        "already_provider_adjusted_detected_skipped_double_adj": not was_adj,
        "unexplained_discontinuities_after_fix": len(rel_discs),
        "oct25_close": rel_adj[3]["close"] if len(rel_adj) > 3 else None,
        "oct28_open": rel_adj[4]["open"] if len(rel_adj) > 4 else None,
        "oct28_close": rel_adj[4]["close"] if len(rel_adj) > 4 else None,
    }

    # 2. Clean Rerun: PRICE_ACTION_WYCKOFF_SPRING (Single-stock RELIANCE + Full NIFTY_50 Portfolio, strictly <= 2026-06-30!)
    wyk_rel_upstox = await bt_upstox.run_backtest(
        strategy_id="PRICE_ACTION_WYCKOFF_SPRING",
        symbol="RELIANCE",
        start_date="2022-01-03",
        end_date="2026-06-30",
        initial_capital=100_000.0,
        sizing_mode="fixed_capital",
        sizing_value=100_000.0,
        max_open_positions=1,
        broker_profile="UPSTOX",
        min_order_notional_inr=10_000.0,
        max_round_trip_cost_pct=1.5,
    )
    wyk_n50_zerodha = await bt_zerodha.run_backtest(
        strategy_id="PRICE_ACTION_WYCKOFF_SPRING",
        universe_key="NIFTY_50",
        start_date="2022-01-03",
        end_date="2026-06-30",
        initial_capital=500_000.0,
        sizing_mode="fixed_capital",
        sizing_value=100_000.0,
        max_open_positions=5,
        broker_profile="ZERODHA",
        min_order_notional_inr=10_000.0,
        max_round_trip_cost_pct=1.5,
    )
    wyk_n50_upstox = await bt_upstox.run_backtest(
        strategy_id="PRICE_ACTION_WYCKOFF_SPRING",
        universe_key="NIFTY_50",
        start_date="2022-01-03",
        end_date="2026-06-30",
        initial_capital=500_000.0,
        sizing_mode="fixed_capital",
        sizing_value=100_000.0,
        max_open_positions=5,
        broker_profile="UPSTOX",
        min_order_notional_inr=10_000.0,
        max_round_trip_cost_pct=1.5,
    )

    # 3. Clean Rerun: VOLUME_LIQUIDITY_SWEEP (Full NIFTY_50 Portfolio, strictly <= 2026-06-30, ZERODHA & UPSTOX, zero dust orders!)
    vls_n50_zerodha = await bt_zerodha.run_backtest(
        strategy_id="VOLUME_LIQUIDITY_SWEEP",
        universe_key="NIFTY_50",
        start_date="2022-01-03",
        end_date="2026-06-30",
        initial_capital=500_000.0,
        sizing_mode="fixed_capital",
        sizing_value=100_000.0,
        max_open_positions=5,
        broker_profile="ZERODHA",
        min_order_notional_inr=10_000.0,
        max_round_trip_cost_pct=1.5,
    )
    vls_n50_upstox = await bt_upstox.run_backtest(
        strategy_id="VOLUME_LIQUIDITY_SWEEP",
        universe_key="NIFTY_50",
        start_date="2022-01-03",
        end_date="2026-06-30",
        initial_capital=500_000.0,
        sizing_mode="fixed_capital",
        sizing_value=100_000.0,
        max_open_positions=5,
        broker_profile="UPSTOX",
        min_order_notional_inr=10_000.0,
        max_round_trip_cost_pct=1.5,
    )

    def _summarize_bt(label: str, res: Any) -> dict[str, Any]:
        trs = res.trades or []
        rets = [float(t["return_pct"]) for t in trs]
        qtys = [int(t["quantity"]) for t in trs]
        notls = [float(t["entry_price"]) * int(t["quantity"]) for t in trs]
        yrs = (date(2026, 6, 30) - date(2022, 1, 3)).days / 365.25
        end_mult = res.ending_capital / max(1.0, res.initial_capital)
        cagr = round(((end_mult ** (1.0 / yrs)) - 1.0) * 100.0, 2) if end_mult > 0 else -100.0
        ep = audit_independent_episodes(
            dates=[date.fromisoformat(t["entry_date"][:10]) for t in trs],
            symbols=[t["symbol"] for t in trs],
            returns_pct=rets,
        ) if trs else {}
        dust_skips = sum(1 for s in (res.skipped_candidates or []) if s.get("skip_reason") in ("DUST_ORDER_BELOW_MIN_NOTIONAL", "ECONOMIC_COST_RATIO_EXCEEDED"))
        seam_skips = sum(1 for s in (res.skipped_candidates or []) if s.get("skip_reason") == "UNADJUSTED_CORPORATE_ACTION_SEAM")
        dup_skips = sum(1 for s in (res.skipped_candidates or []) if s.get("skip_reason") == "DUPLICATE_OPEN_POSITION_BLOCKED")
        max_single_ret = round(max(rets), 2) if rets else None
        min_single_ret = round(min(rets), 2) if rets else None
        return {
            "label": label,
            "strategy_id": res.strategy_id,
            "broker": res.disclosures.get("broker_profile"),
            "initial_capital_inr": res.initial_capital,
            "ending_capital_inr": round(res.ending_capital, 2),
            "total_portfolio_return_pct": round(res.return_pct, 2),
            "portfolio_cagr_pct": cagr,
            "total_trades": res.total_trades,
            "win_rate_pct": round(res.win_rate, 2),
            "profit_factor": round(res.profit_factor, 3),
            "avg_trade_net_return_pct": round(float(np.mean(rets)), 3) if rets else None,
            "median_trade_net_return_pct": round(float(np.median(rets)), 3) if rets else None,
            "max_trade_return_pct": max_single_ret,
            "min_trade_return_pct": min_single_ret,
            "min_trade_qty": min(qtys) if qtys else None,
            "min_trade_notional_inr": round(min(notls), 2) if notls else None,
            "max_drawdown_pct": round(res.max_drawdown_pct, 2),
            "total_costs_inr": round(res.total_costs, 2),
            "monthly_blocks": ep.get("calendar_month_blocks", {}).get("block_count") if ep else 0,
            "kish_neff": ep.get("effective_sample_size_kish_neff") if ep else 0.0,
            "block_boot_95ci": [ep.get("block_bootstrap_ci", {}).get("ci95_low_pct"), ep.get("block_bootstrap_ci", {}).get("ci95_high_pct")] if ep else None,
            "dust_or_cost_ratio_skips": dust_skips,
            "ca_seam_skips": seam_skips,
            "dup_pos_skips": dup_skips,
            "ca_discontinuities_detected": res.disclosures.get("corporate_action_discontinuities_detected"),
        }

    out = {
        "reliance_oct2024_bonus_proof": reliance_proof,
        "wyckoff_spring_reruns": {
            "legacy_contaminated_baseline": {
                "avg_trade_net_ret_pct": 5.927,
                "n_trades": 31,
                "artifact": "Two duplicate RELIANCE trades across 2024-10-28 1:1 bonus seam (672.09 -> 1336.33 = +98.28% / +96.96%).",
            },
            "clean_reliance_upstox": _summarize_bt("WYCKOFF_RELIANCE_UPSTOX_CLEAN", wyk_rel_upstox),
            "clean_nifty50_zerodha": _summarize_bt("WYCKOFF_NIFTY50_ZERODHA_CLEAN", wyk_n50_zerodha),
            "clean_nifty50_upstox": _summarize_bt("WYCKOFF_NIFTY50_UPSTOX_CLEAN", wyk_n50_upstox),
        },
        "volume_liquidity_sweep_reruns": {
            "legacy_dust_order_baseline": {
                "avg_trade_net_ret_pct": -5.743,
                "profit_factor": 0.21,
                "n_trades": 281,
                "artifact": "1-share residual-cash dust orders (e.g. TATASTEEL ₹106.70 hit +9.94% TARGET_HIT -> -56.75% net after ₹65 fees).",
            },
            "clean_nifty50_zerodha": _summarize_bt("VLS_NIFTY50_ZERODHA_CLEAN", vls_n50_zerodha),
            "clean_nifty50_upstox": _summarize_bt("VLS_NIFTY50_UPSTOX_CLEAN", vls_n50_upstox),
        },
    }
    for k, v in [
        ("WYK_REL_U", out["wyckoff_spring_reruns"]["clean_reliance_upstox"]),
        ("WYK_N50_Z", out["wyckoff_spring_reruns"]["clean_nifty50_zerodha"]),
        ("WYK_N50_U", out["wyckoff_spring_reruns"]["clean_nifty50_upstox"]),
        ("VLS_N50_Z", out["volume_liquidity_sweep_reruns"]["clean_nifty50_zerodha"]),
        ("VLS_N50_U", out["volume_liquidity_sweep_reruns"]["clean_nifty50_upstox"]),
    ]:
        print(
            f"  [{k:9s}] N={v['total_trades']:3d} | AvgTrade={v['avg_trade_net_return_pct']}% Med={v['median_trade_net_return_pct']}% | "
            f"WR={v['win_rate_pct']}% PF={v['profit_factor']} | PortRet={v['total_portfolio_return_pct']}% CAGR={v['portfolio_cagr_pct']}% DD=-{v['max_drawdown_pct']}% | "
            f"MinNotl=Rs{v['min_trade_notional_inr']} MaxRet={v['max_trade_return_pct']}% DustSkips={v['dust_or_cost_ratio_skips']}",
            flush=True,
        )
    return out


def run_mb_v2_same_cohort_winner_retention() -> dict[str, Any]:
    """Item 5: Exact Same-Cohort 5x Winner Retention Trace across ALL 5 exit methods and ALL 5 individual windows!"""
    print("\n=== [Part B] Multibagger V2 Exact Same-Cohort 5x Winner Retention (All 5 Individual Windows) ===", flush=True)
    data = load_multibagger_universe_data()
    helpers = make_helpers(data)
    px_on_or_before = helpers["px_on_or_before"]

    variants = [
        "EXIT_V1_LOCKED_1Q",
        "EXIT_V2_2Q_CONFIRM",
        "EXIT_V3_3Q_CONFIRM",
        "EXIT_V4_FUNDAMENTAL_COMPOSITE",
        "EXIT_V5_THESIS_INVAL_ONLY",
    ]

    # Run all 5 variants across all 5 windows to capture exact trade-by-trade history
    sims: dict[tuple[str, str], dict[str, Any]] = {}
    for wdef in WALK_FORWARD_WINDOWS:
        wid = wdef["window_id"]
        for var in variants:
            sims[(wid, var)] = simulate_mb_window(wdef=wdef, data=data, helpers=helpers, exit_variant=var)

    # Also load pre-computed benchmark metrics from MB_V2_LOCKED_PASS_FAIL_GATE_TEST.json
    gate_json = json.loads((EVO_ARTIFACT_DIR / "MB_V2_LOCKED_PASS_FAIL_GATE_TEST.json").read_text(encoding="utf-8"))
    bench_by_wid = {w["window_id"]: w["benchmarks"] for w in gate_json["windows"]}

    per_window_cohort_reports: list[dict[str, Any]] = []
    agg_common_unseen_retained = {v: 0 for v in variants}
    agg_common_unseen_total = 0
    agg_v1_orig_unseen_entered = {v: 0 for v in variants}
    agg_v1_orig_unseen_retained = {v: 0 for v in variants}
    agg_v1_orig_unseen_total = 0

    for wdef in WALK_FORWARD_WINDOWS:
        wid = wdef["window_id"]
        ed: date = wdef["end_date"]
        is_seen = wdef["already_seen_warning"]
        bm = bench_by_wid[wid]
        n500_cagr = bm["NIFTY_500"]["tri_post_tax_net_ter_cagr_pct"]
        ms400_cagr = bm["NIFTY_MIDSML_400"]["tri_post_tax_net_ter_cagr_pct"]
        ms400_dd = bm["NIFTY_MIDSML_400"]["tri_post_tax_max_dd_pct"]

        # Map per variant: cid -> list of trades in this window
        trades_by_var_cid: dict[str, dict[str, list[dict[str, Any]]]] = {v: defaultdict(list) for v in variants}
        pot5_cids_by_var: dict[str, dict[str, dict[str, Any]]] = {v: {} for v in variants}

        for v in variants:
            for tr in sims[(wid, v)]["closed_trades"]:
                cid = tr["company_id"]
                trades_by_var_cid[v][cid].append(tr)
                _, p_ed = px_on_or_before(cid, ed)
                e_raw = tr.get("entry_raw_price") or tr["entry_price"]
                if p_ed and e_raw and e_raw > 0:
                    bh_m = p_ed / e_raw
                    if bh_m >= 5.0 and cid not in pot5_cids_by_var[v]:
                        pot5_cids_by_var[v][cid] = {
                            "company_id": cid,
                            "symbol": tr["symbol"],
                            "entry_date": tr["entry_date"].isoformat(),
                            "buy_hold_to_end_mult": round(bh_m, 2),
                        }

        # Cohort 1: EXACT COMMON INTERSECTION of 5x-capable stocks entered by ALL 5 variants in this window!
        common_5x_cids = sorted(set.intersection(*(set(pot5_cids_by_var[v].keys()) for v in variants)))
        # Cohort 2: FIXED BASELINE V1's ORIGINAL 5x-capable winner cohort (traced under every exit rule!)
        v1_orig_5x_cids = sorted(pot5_cids_by_var["EXIT_V1_LOCKED_1Q"].keys())

        stock_by_stock_common = []
        for cid in common_5x_cids:
            info = pot5_cids_by_var["EXIT_V1_LOCKED_1Q"][cid]
            row = {
                "symbol": info["symbol"],
                "entry_date_v1": info["entry_date"],
                "buy_hold_mult_to_window_end": info["buy_hold_to_end_mult"],
                "by_variant": {},
            }
            for v in variants:
                trs = trades_by_var_cid[v][cid]
                best_tr = max(trs, key=lambda x: x["net_multiple"])
                retained = bool(best_tr["net_multiple"] >= 5.0)
                row["by_variant"][v] = {
                    "realized_mult": best_tr["net_multiple"],
                    "retained_5x": retained,
                    "exit_date": best_tr["exit_date"].isoformat(),
                    "exit_reason": best_tr["exit_reason"][:65],
                }
                if not is_seen and retained:
                    agg_common_unseen_retained[v] += 1
            stock_by_stock_common.append(row)
        if not is_seen:
            agg_common_unseen_total += len(common_5x_cids)

        # Trace V1's full original 5x cohort across all 5 variants (noting which ones other variants also entered vs never needed a slot for!)
        v1_cohort_trace = []
        for cid in v1_orig_5x_cids:
            info = pot5_cids_by_var["EXIT_V1_LOCKED_1Q"][cid]
            row = {
                "symbol": info["symbol"],
                "v1_entry_date": info["entry_date"],
                "buy_hold_mult": info["buy_hold_to_end_mult"],
                "by_variant": {},
            }
            for v in variants:
                trs = trades_by_var_cid[v].get(cid, [])
                if not trs:
                    row["by_variant"][v] = {"entered": False, "retained_5x": False, "realized_mult": None, "note": "NOT_ENTERED_SLOTS_FULL"}
                else:
                    best_tr = max(trs, key=lambda x: x["net_multiple"])
                    ret = bool(best_tr["net_multiple"] >= 5.0)
                    row["by_variant"][v] = {
                        "entered": True,
                        "retained_5x": ret,
                        "realized_mult": best_tr["net_multiple"],
                        "exit_reason": best_tr["exit_reason"][:60],
                    }
                    if not is_seen:
                        agg_v1_orig_unseen_entered[v] += 1
                        if ret:
                            agg_v1_orig_unseen_retained[v] += 1
            v1_cohort_trace.append(row)
        if not is_seen:
            agg_v1_orig_unseen_total += len(v1_orig_5x_cids)

        # Individual window summary across all 5 variants (Item 5 explicitly requires ALL 5 individual windows!)
        var_window_summary = {}
        for v in variants:
            sm = sims[(wid, v)]
            common_ret = sum(1 for r in stock_by_stock_common if r["by_variant"][v]["retained_5x"])
            v1_ent = sum(1 for r in v1_cohort_trace if r["by_variant"][v]["entered"])
            v1_ret = sum(1 for r in v1_cohort_trace if r["by_variant"][v]["retained_5x"])
            var_window_summary[v] = {
                "positions_entered": sm["total_positions_entered"],
                "post_tax_cagr_pct": sm["post_tax_cagr_pct"],
                "excess_vs_n500_tri_pp": round(sm["post_tax_cagr_pct"] - n500_cagr, 2),
                "excess_vs_midsml400_tri_pp": round(sm["post_tax_cagr_pct"] - ms400_cagr, 2),
                "max_dd_pct": sm["max_dd_pct"],
                "dd_diff_vs_ms400_pp": round(sm["max_dd_pct"] - ms400_dd, 2),
                "own_denom_5x_retained": f"{sm['retained_5x_winners']}/{sm['potential_5x_entered']}",
                "own_denom_5x_pct": sm["winner_5x_retention_pct"],
                "common_cohort_5x_retained": f"{common_ret}/{len(common_5x_cids)}",
                "common_cohort_5x_pct": round(common_ret / len(common_5x_cids) * 100.0, 1) if common_5x_cids else None,
                "v1_orig_cohort_entered_and_retained": f"{v1_ret}/{v1_ent} (of {len(v1_orig_5x_cids)} V1 orig)",
            }

        per_window_cohort_reports.append({
            "window_id": wid,
            "already_seen_warning": is_seen,
            "common_intersection_5x_count": len(common_5x_cids),
            "v1_original_5x_count": len(v1_orig_5x_cids),
            "benchmarks": {"n500_tri_cagr_pct": n500_cagr, "ms400_tri_cagr_pct": ms400_cagr, "ms400_tri_max_dd_pct": ms400_dd},
            "by_variant_window_metrics": var_window_summary,
            "common_cohort_stock_by_stock": stock_by_stock_common,
            "v1_original_cohort_trace": v1_cohort_trace,
        })
        print(f"  [{wid}] Common 5x cohort={len(common_5x_cids)} | V1 orig 5x={len(v1_orig_5x_cids)} | "
              f"V1 common ret={var_window_summary['EXIT_V1_LOCKED_1Q']['common_cohort_5x_retained']} vs "
              f"V5 common ret={var_window_summary['EXIT_V5_THESIS_INVAL_ONLY']['common_cohort_5x_retained']}", flush=True)

    same_cohort_summary = {
        "common_intersection_unseen_4_windows_total": agg_common_unseen_total,
        "common_intersection_unseen_4_windows_retention": {
            v: {
                "retained": agg_common_unseen_retained[v],
                "total": agg_common_unseen_total,
                "retention_pct": round(agg_common_unseen_retained[v] / max(1, agg_common_unseen_total) * 100.0, 1),
            }
            for v in variants
        },
        "v1_original_unseen_4_windows_total": agg_v1_orig_unseen_total,
        "v1_original_unseen_4_windows_retention_conditional_on_entry": {
            v: {
                "entered_of_v1_orig": agg_v1_orig_unseen_entered[v],
                "retained_5x": agg_v1_orig_unseen_retained[v],
                "retention_pct_if_entered": round(agg_v1_orig_unseen_retained[v] / max(1, agg_v1_orig_unseen_entered[v]) * 100.0, 1),
                "capture_pct_of_all_v1_orig": round(agg_v1_orig_unseen_retained[v] / max(1, agg_v1_orig_unseen_total) * 100.0, 1),
            }
            for v in variants
        },
        "per_window_reports": per_window_cohort_reports,
    }
    print("\n  [SAME-COHORT UNSEEN-4 SUMMARY] Common intersection (identical stocks across ALL 5 exits, N="
          f"{agg_common_unseen_total}):", flush=True)
    for v in variants:
        r = same_cohort_summary["common_intersection_unseen_4_windows_retention"][v]
        print(f"    {v:30s}: {r['retained']:2d}/{r['total']:2d} ({r['retention_pct']:5.1f}%)", flush=True)
    return same_cohort_summary


def build_reconciled_full_scorecard() -> dict[str, Any]:
    """Item 6: Full reconciled scorecard with corrected monthly-block N (Ep), old vs updated CIs, and explicit consistent units."""
    print("\n=== [Part C] Reconciling Full 4-Domain Scorecard (Monthly Blocks + Consistent Units) ===", flush=True)
    p24 = json.loads((EVO_ARTIFACT_DIR / "PHASE24_AUDIT_AND_SWING_RESEARCH.json").read_text(encoding="utf-8"))
    ep_map = {(e["domain"], e["strategy_key"]): e for e in p24["parts_1_to_3_audits"]["episode_audit"]}

    reconciled_rows = []
    for r in p24["parts_1_to_3_audits"]["classified_strategies"]:
        dom = r["domain"]
        skey = r["strategy_key"]
        m = r.get("metrics") or {}
        ep = ep_map.get((dom, skey))
        avg_trade = m.get("avg_net_ret_pct")
        n_tr = m.get("n_clean_trades", 0)
        gap_ep = ep["gap_5d_algorithm"]["episode_count"] if ep else 0
        mo_blk = ep["calendar_month_blocks"]["block_count"] if ep else 0
        neff = ep["effective_sample_size_kish_neff"] if ep else 0.0
        ci = ep["block_bootstrap_ci"] if ep else {}
        # Approximate annualized simple return = avg_trade_ret * (trades / span_years) ONLY as explicitly labelled diagnostic
        span_yrs = None
        ann_simple_diag = None
        if ep and ep.get("date_range") and ".." in ep["date_range"] and avg_trade is not None:
            d0, d1 = ep["date_range"].split("..")
            span_yrs = max(0.25, (date.fromisoformat(d1) - date.fromisoformat(d0)).days / 365.25)
            # Clarify unit explicitly: per-trade avg != portfolio CAGR!
            ann_simple_diag = round(avg_trade * (n_tr / span_yrs), 2) if dom in ("EQUITY_SWING", "MULTIBAGGER") else None

        reconciled_rows.append({
            "domain": dom,
            "strategy_key": skey,
            "name": r.get("name"),
            "classification": r["classification"],
            "n_clean_trades": n_tr,
            "stale_gap5d_episodes": gap_ep,
            "corrected_calendar_month_blocks": mo_blk,
            "effective_kish_neff": neff,
            "weekday_chaining_fixed": bool(ep and ep["gap_5d_algorithm"]["weekday_chaining_artifact_detected"]),
            "unit_avg_trade_net_return_pct": avg_trade,
            "unit_block_boot_95ci_trade_return_pct": [ci.get("ci95_low_pct"), ci.get("ci95_high_pct")] if ci else None,
            "cluster_robust_t": ci.get("cluster_robust_t_stat") if ci else None,
            "monthly_ew_t": ci.get("monthly_block_ew_t_stat") if ci else None,
            "confidence_grade": ep.get("confidence_grade") if ep else "NO_DATA",
        })

    return {
        "unit_definitions_locked": {
            "unit_avg_trade_net_return_pct": "Mean per-trade net return (%) across closed trades after realistic brokerage, statutory charges & slippage (NOT annualised, NOT portfolio CAGR).",
            "unit_portfolio_cagr_pct": "Compounded annual growth rate (%) of initial capital (e.g. ₹10L) including idle cash drag, capital recycling, costs & Indian capital gains tax.",
            "unit_benchmark_excess_pct": "Strategy return minus matched benchmark (20-seed random placebo or Nifty 500 TRI / MidSmallcap 400 TRI) over IDENTICAL entry/exit dates and identical unit.",
        },
        "total_strategies_reconciled": len(reconciled_rows),
        "strategies_with_weekday_chaining_repaired": sum(1 for x in reconciled_rows if x["weekday_chaining_fixed"]),
        "rows": reconciled_rows,
    }


def main() -> None:
    t0 = time.perf_counter()
    part_a = asyncio.run(run_clean_wyckoff_and_vls_reruns())
    part_b = run_mb_v2_same_cohort_winner_retention()
    part_c = build_reconciled_full_scorecard()

    out = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "sealed_holdout_uses": 0,
        "part_a_ca_and_sizing_reruns": part_a,
        "part_b_mb_v2_same_cohort_retention": part_b,
        "part_c_reconciled_full_scorecard": part_c,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"\nALL PARTS A, B, C DONE in {time.perf_counter()-t0:.1f}s -> {OUT_JSON}", flush=True)


if __name__ == "__main__":
    main()
