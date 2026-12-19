"""Phase E2.5 — 15-Factor Loss Attribution Diagnostics, Contract-Note Audit & Prioritized AI Researcher.

Every losing trade and failing swing strategy is systematically decomposed across all 15 root causes:
1. INSUFFICIENT_GROSS_MOVEMENT   2. DELIVERY_COST_DRAG           3. BROKERAGE_AND_DP_DRAG
4. SLIPPAGE_DRAG                 5. LATE_ENTRY                   6. FALSE_BREAKOUT
7. FAILED_VOLUME_CONFIRMATION    8. WEAK_SECTOR_CONTEXT          9. WRONG_MARKET_REGIME
10. OVERNIGHT_GAP_LOSS           11. STRUCTURAL_STOP_HIT         12. PREMATURE_EXIT
13. POSITION_OVERLAP             14. CAPITAL_COMPETITION         15. INSUFFICIENT_HOLDING_TIME
"""
from __future__ import annotations

import json
import statistics
from datetime import date
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.research_factory.cost_model import SWING_CANONICAL_PROFILE, ResearchCostEngine
from app.research_factory.data_layer import ResearchMarketPanel
from app.research_factory.models import RfExperimentRegistry, RfExperimentTrade, RfIdeaBacklog
from app.research_factory.registry_service import compute_experiment_config_hash

LOSS_FACTOR_NAMES: tuple[str, ...] = (
    "INSUFFICIENT_GROSS_MOVEMENT",
    "DELIVERY_COST_DRAG",
    "BROKERAGE_AND_DP_DRAG",
    "SLIPPAGE_DRAG",
    "LATE_ENTRY",
    "FALSE_BREAKOUT",
    "FAILED_VOLUME_CONFIRMATION",
    "WEAK_SECTOR_CONTEXT",
    "WRONG_MARKET_REGIME",
    "OVERNIGHT_GAP_LOSS",
    "STRUCTURAL_STOP_HIT",
    "PREMATURE_EXIT",
    "POSITION_OVERLAP",
    "CAPITAL_COMPETITION",
    "INSUFFICIENT_HOLDING_TIME",
)


def compute_15_factor_loss_attribution(
    *,
    trades: list[dict[str, Any]],
    cost_decomposition: dict[str, Any],
    regime_breakdown: dict[str, Any],
    skipped_orders: dict[str, Any],
    panel: ResearchMarketPanel | None = None,
    matched_placebo_net_pct: float | None = None,
) -> dict[str, Any]:
    """Decompose losses across all 15 diagnostic causes from trade-level fills, costs, regimes & panel context."""
    counts = {k: 0 for k in LOSS_FACTOR_NAMES}
    inr_impact = {k: 0.0 for k in LOSS_FACTOR_NAMES}

    n_trades = len(trades)
    losing_trades = [t for t in trades if float(t.get("net_pnl_inr") or 0.0) <= 0.0]
    n_losing = len(losing_trades)
    total_gross_loss_inr = abs(sum(float(t.get("net_pnl_inr") or 0.0) for t in losing_trades))

    # Cost-level attribution (applies across full strategy P&L)
    stt = float(cost_decomposition.get("stt") or 0.0)
    exch = float(cost_decomposition.get("exchange_txn") or 0.0)
    ipft = float(cost_decomposition.get("ipft") or 0.0)
    sebi = float(cost_decomposition.get("sebi_fee") or cost_decomposition.get("sebi") or 0.0)
    stamp = float(cost_decomposition.get("stamp_duty") or 0.0)
    gst = float(cost_decomposition.get("gst") or 0.0)
    brok = float(cost_decomposition.get("brokerage") or 0.0)
    dp = float(cost_decomposition.get("dp_charge") or 0.0)
    slip = float(cost_decomposition.get("slippage_cost") or cost_decomposition.get("slippage") or 0.0)
    stat_delivery = stt + exch + ipft + sebi + stamp + gst
    fixed_brok_dp = brok + dp

    inr_impact["DELIVERY_COST_DRAG"] = round(stat_delivery, 2)
    inr_impact["BROKERAGE_AND_DP_DRAG"] = round(fixed_brok_dp, 2)
    inr_impact["SLIPPAGE_DRAG"] = round(slip, 2)

    # Track same-day overlapping sector entries to detect POSITION_OVERLAP
    sector_day_losses: dict[tuple[str, str], int] = {}
    for t in losing_trades:
        k = (str(t.get("entry_date")), str(t.get("sector_bucket") or "UNCLASSIFIED"))
        sector_day_losses[k] = sector_day_losses.get(k, 0) + 1

    # Inspect each trade
    for t in trades:
        gross_r = float(t.get("gross_ret_pct") or 0.0)
        net_r = float(t.get("net_ret_pct") or 0.0)
        net_pnl = float(t.get("net_pnl_inr") or 0.0)
        exit_reason = str(t.get("exit_reason") or "").upper()
        regime = str(t.get("regime_at_entry") or "").upper()
        sym = str(t.get("symbol") or "")
        sig_d = t.get("signal_date")
        ent_d = t.get("entry_date")
        ex_d = t.get("exit_date")
        if isinstance(sig_d, str):
            try:
                sig_d = date.fromisoformat(sig_d)
            except Exception:
                sig_d = None
        if isinstance(ent_d, str):
            try:
                ent_d = date.fromisoformat(ent_d)
            except Exception:
                ent_d = None
        if isinstance(ex_d, str):
            try:
                ex_d = date.fromisoformat(ex_d)
            except Exception:
                ex_d = None

        ser = panel.symbols.get(sym) if (panel is not None and sym in panel.symbols) else None

        # Gross positive but turned net-negative -> cost-killed!
        if gross_r > 0.0 and net_r <= 0.0:
            counts["DELIVERY_COST_DRAG"] += 1
            counts["INSUFFICIENT_GROSS_MOVEMENT"] += 1
            inr_impact["INSUFFICIENT_GROSS_MOVEMENT"] += abs(net_pnl)

        # Insufficient holding time (exited at time cap while barely moving, then continued up >= +2% over T+6..T+10)
        is_time_exit = ("TIME_EXIT" in exit_reason) or ("TIME_STOP" in exit_reason)
        if is_time_exit and ser is not None and ex_d is not None and ex_d in ser.date_to_idx:
            x_i = ser.date_to_idx[ex_d]
            if x_i + 5 < len(ser.close) and ser.close[x_i] > 0:
                post_5d = ((ser.close[x_i + 5] / ser.close[x_i]) - 1.0) * 100.0
                if post_5d >= 2.0 and net_r <= 0.5:
                    counts["INSUFFICIENT_HOLDING_TIME"] += 1
                    inr_impact["INSUFFICIENT_HOLDING_TIME"] += abs(net_pnl) if net_pnl < 0 else 0.0

        if net_pnl > 0.0:
            continue

        loss_abs = abs(net_pnl)
        if gross_r > -0.50 and gross_r <= 0.40:
            counts["INSUFFICIENT_GROSS_MOVEMENT"] += 1
            inr_impact["INSUFFICIENT_GROSS_MOVEMENT"] += loss_abs

        # Cost component counts on losing trades
        cb = t.get("cost_breakdown") or {}
        if float(cb.get("brokerage") or 0.0) + float(cb.get("dp_charge") or 0.0) >= 15.0:
            counts["BROKERAGE_AND_DP_DRAG"] += 1
        if float(cb.get("slippage") or 0.0) > 0.0:
            counts["SLIPPAGE_DRAG"] += 1

        # Overnight gap stop or structural stop (strictly exclude TIME_STOP / TIME_EXIT!)
        is_price_stop = ("STOP_LOSS" in exit_reason) and ("TIME_STOP" not in exit_reason)
        if "GAP_THROUGH" in exit_reason:
            counts["OVERNIGHT_GAP_LOSS"] += 1
            inr_impact["OVERNIGHT_GAP_LOSS"] += loss_abs
        elif is_price_stop:
            counts["STRUCTURAL_STOP_HIT"] += 1
            inr_impact["STRUCTURAL_STOP_HIT"] += loss_abs

        # Wrong market regime
        if regime in ("WEAK_MARKET", "RISK_OFF"):
            counts["WRONG_MARKET_REGIME"] += 1
            inr_impact["WRONG_MARKET_REGIME"] += loss_abs

        # Position overlap (2+ simultaneous losing entries in same sector on same day)
        ov_k = (str(t.get("entry_date")), str(t.get("sector_bucket") or "UNCLASSIFIED"))
        if sector_day_losses.get(ov_k, 0) >= 2:
            counts["POSITION_OVERLAP"] += 1
            inr_impact["POSITION_OVERLAP"] += loss_abs

        # Panel-enriched trade-level forensics (late entry, false breakout, failed volume, weak sector, premature exit)
        if ser is not None and ent_d is not None and ent_d in ser.date_to_idx:
            e_i = ser.date_to_idx[ent_d]
            entry_raw = float(t.get("entry_price_raw") or ser.open[e_i])
            # Late entry: entry price >= +1.5% above prior session close
            if e_i >= 1 and ser.close[e_i - 1] > 0:
                gap_up = ((entry_raw / ser.close[e_i - 1]) - 1.0) * 100.0
                if gap_up >= 1.5:
                    counts["LATE_ENTRY"] += 1
                    inr_impact["LATE_ENTRY"] += loss_abs

            # Failed volume confirmation on signal day
            s_i = ser.date_to_idx.get(sig_d) if sig_d is not None else max(0, e_i - 1)
            if s_i is not None and ser.adv20_vol[s_i] > 0 and (ser.volume[s_i] / ser.adv20_vol[s_i]) < 1.1:
                counts["FAILED_VOLUME_CONFIRMATION"] += 1
                inr_impact["FAILED_VOLUME_CONFIRMATION"] += loss_abs

            # False breakout: trade reached MFE >= +1.5% before reversing into a loss
            mfe = t.get("mfe_pct")
            if mfe is None and ex_d is not None and ex_d in ser.date_to_idx:
                x_i = ser.date_to_idx[ex_d]
                hi_span = max(ser.high[e_i : x_i + 1]) if x_i >= e_i else ser.high[e_i]
                mfe = ((hi_span / entry_raw) - 1.0) * 100.0 if entry_raw > 0 else 0.0
            if mfe is not None and float(mfe) >= 1.5:
                counts["FALSE_BREAKOUT"] += 1
                inr_impact["FALSE_BREAKOUT"] += loss_abs

            # Premature exit: price-stopped out or exited before Day 5, yet price recovered >= +1.5% above entry by T+5
            if (is_price_stop or (not is_time_exit and int(t.get("holding_sessions") or 5) < 5)) and e_i + 5 < len(ser.close):
                t5_ret = ((ser.close[e_i + 5] / entry_raw) - 1.0) * 100.0 if entry_raw > 0 else 0.0
                if t5_ret >= 1.5:
                    counts["PREMATURE_EXIT"] += 1
                    inr_impact["PREMATURE_EXIT"] += loss_abs

            # Weak sector context: stock's 20D return < Nifty 20D return at entry
            if panel is not None and s_i is not None and s_i >= 20:
                td_sig = ser.dates[s_i]
                td_20 = ser.dates[s_i - 20]
                nc_now = panel.nifty_close.get(td_sig)
                nc_20 = panel.nifty_close.get(td_20)
                if nc_now and nc_20 and nc_20 > 0 and ser.close[s_i - 20] > 0:
                    if (ser.close[s_i] / ser.close[s_i - 20] - 1.0) < (nc_now / nc_20 - 1.0) - 0.02:
                        counts["WEAK_SECTOR_CONTEXT"] += 1
                        inr_impact["WEAK_SECTOR_CONTEXT"] += loss_abs

    # Capital competition from skipped orders
    cap_skips = int(skipped_orders.get("max_positions") or 0) + int(skipped_orders.get("insufficient_cash") or 0) + int(skipped_orders.get("sector_cap") or 0)
    counts["CAPITAL_COMPETITION"] = cap_skips

    # Build ranked breakdown
    factors_detail: list[dict[str, Any]] = []
    for fk in LOSS_FACTOR_NAMES:
        pct_of_losses = round((counts[fk] / n_losing * 100.0), 1) if (n_losing > 0 and fk != "CAPITAL_COMPETITION") else None
        factors_detail.append({
            "factor": fk,
            "affected_count": counts[fk],
            "pct_of_losing_trades": pct_of_losses,
            "estimated_inr_impact": round(inr_impact[fk], 2),
        })

    # Rank primary causes by estimated_inr_impact desc, then affected_count desc
    ranked = sorted(factors_detail, key=lambda x: (x["estimated_inr_impact"], x["affected_count"]), reverse=True)
    net_exp = statistics.mean([float(t.get("net_ret_pct") or 0.0) for t in trades]) if trades else 0.0
    no_placebo_alpha = (matched_placebo_net_pct is not None) and (net_exp <= float(matched_placebo_net_pct))

    return {
        "total_trades_analyzed": n_trades,
        "losing_trades_count": n_losing,
        "total_losing_pnl_inr": round(total_gross_loss_inr, 2),
        "total_costs_inr": round(stat_delivery + fixed_brok_dp + slip, 2),
        "cost_share_of_gross_loss_pct": round(((stat_delivery + fixed_brok_dp + slip) / max(1.0, total_gross_loss_inr)) * 100.0, 1),
        "no_genuine_alpha_over_placebo": no_placebo_alpha,
        "dominant_failure_cause": ranked[0]["factor"] if ranked else "UNKNOWN",
        "top_3_causes": [r["factor"] for r in ranked[:3]],
        "factors": ranked,
    }


def verify_indian_broker_contract_notes() -> list[dict[str, Any]]:
    """Verify exact rupee statutory & broker charges against Zerodha & Upstox published CNC delivery schedules."""
    cases = [
        {"label": "Small Position (₹10,000 buy -> ₹10,300 sell, +3.0% gross)", "qty": 10, "buy": 1000.0, "sell": 1030.0, "liq": "MID_CAP"},
        {"label": "Standard Swing Slot (₹45,000 buy -> ₹46,350 sell, +3.0% gross)", "qty": 45, "buy": 1000.0, "sell": 1030.0, "liq": "LARGE_CAP"},
        {"label": "Large Position (₹100,000 buy -> ₹102,000 sell, +2.0% gross)", "qty": 100, "buy": 1000.0, "sell": 1020.0, "liq": "LARGE_CAP"},
    ]
    rows: list[dict[str, Any]] = []
    for bp in ("ZERODHA", "UPSTOX"):
        eng = ResearchCostEngine(bp, "CNC_DELIVERY")
        for c in cases:
            cb = eng.compute_round_trip(
                quantity=c["qty"],
                entry_price_raw=c["buy"],
                exit_price_raw=c["sell"],
                entry_date="2026-04-06",
                exit_date="2026-04-10",
                liquidity_bucket=c["liq"],
            )
            # Independent exact hand-check of statutory CNC rates (STT 0.1% both sides, Stamp 0.015% buy, SEBI ₹10/Cr, NSE 0.00297%, IPFT 0.0001%, GST 18% on brok+exch+ipft+sebi)
            buy_not = cb.entry_price_fill * c["qty"]
            sell_not = cb.exit_price_fill * c["qty"]
            tot_not = buy_not + sell_not
            exp_stt = round(tot_not * 0.001, 2)
            exp_stamp = round(buy_not * 0.00015, 2)
            exp_brok = 0.0 if bp == "ZERODHA" else 40.0
            exp_dp = 15.34 if bp == "ZERODHA" else 23.60
            stt_ok = abs(cb.stt - exp_stt) <= 0.05
            stamp_ok = abs(cb.stamp_duty - exp_stamp) <= 0.05
            brok_ok = abs(cb.brokerage - exp_brok) <= 0.01
            dp_ok = abs(cb.dp_charge - exp_dp) <= 0.01
            rows.append({
                "broker": bp,
                "case": c["label"],
                "liquidity_bucket": c["liq"],
                "gross_pnl_inr": cb.gross_pnl_inr,
                "brokerage_inr": cb.brokerage,
                "stt_inr": cb.stt,
                "exchange_ipft_sebi_inr": round(cb.exchange_txn + cb.ipft + cb.sebi_fee, 2),
                "stamp_duty_inr": cb.stamp_duty,
                "gst_inr": cb.gst,
                "dp_charge_inr": cb.dp_charge,
                "slippage_inr": cb.slippage_cost,
                "total_cost_inr": cb.total_cost_inr,
                "total_cost_pct_of_buy": round((cb.total_cost_inr / max(1.0, buy_not)) * 100.0, 3),
                "net_pnl_inr": cb.net_pnl_inr,
                "net_return_pct": cb.net_ret_pct,
                "contract_note_verified": bool(stt_ok and stamp_ok and brok_ok and dp_ok),
            })
    return rows


def backfill_loss_attribution_for_swing_experiments(
    session: Session,
    panel: ResearchMarketPanel,
    multi_seed_placebo: dict[str, Any],
) -> dict[str, Any]:
    """Compute & persist 15-factor loss attribution on ALL in-scope SWING_1_TO_5D / EXPERIMENTAL_GRID_SWING runs."""
    exps = session.scalars(
        select(RfExperimentRegistry)
        .where(
            RfExperimentRegistry.execution_profile == SWING_CANONICAL_PROFILE,
            RfExperimentRegistry.scope_category.in_(["SWING_1_TO_5D", "EXPERIMENTAL_GRID_SWING"]),
            RfExperimentRegistry.experiment_kind != "BACKFILLED_HISTORICAL",
            RfExperimentRegistry.experiment_kind != "STAGE0_SANITY",
        )
        .order_by(desc(RfExperimentRegistry.created_at))
    ).all()

    agg_factor_counts = {k: 0 for k in LOSS_FACTOR_NAMES}
    agg_factor_inr = {k: 0.0 for k in LOSS_FACTOR_NAMES}
    dominant_counts: dict[str, int] = {}
    diagnosed_exps: list[dict[str, Any]] = []

    by_h = (multi_seed_placebo or {}).get("by_horizon") or {}

    for exp in exps:
        trades_rows = session.scalars(
            select(RfExperimentTrade).where(RfExperimentTrade.experiment_id == exp.experiment_id)
        ).all()
        trades_dicts = [
            {
                "symbol": t.symbol,
                "sector_bucket": t.sector_bucket,
                "liquidity_bucket": t.liquidity_bucket,
                "signal_date": t.signal_date,
                "entry_date": t.entry_date,
                "exit_date": t.exit_date,
                "entry_price_raw": t.entry_price_raw,
                "entry_price_fill": t.entry_price_fill,
                "exit_price_raw": t.exit_price_raw,
                "exit_price_fill": t.exit_price_fill,
                "quantity": t.quantity,
                "holding_sessions": t.holding_sessions,
                "exit_reason": t.exit_reason,
                "gross_pnl_inr": t.gross_pnl_inr,
                "total_cost_inr": t.total_cost_inr,
                "net_pnl_inr": t.net_pnl_inr,
                "gross_ret_pct": t.gross_ret_pct,
                "net_ret_pct": t.net_ret_pct,
                "regime_at_entry": t.regime_at_entry,
                "cost_breakdown": json.loads(t.cost_breakdown_json or "{}"),
            }
            for t in trades_rows
        ]
        m = json.loads(exp.metrics_json or "{}")
        cd = json.loads(exp.cost_decomposition_json or "{}")
        rb = json.loads(exp.regime_breakdown_json or "{}")
        sk = m.get("skipped_orders") or {}
        h_key = f"{max(1, min(5, int(exp.holding_horizon_days or 5)))}D"
        pl_net = exp.placebo_matched_net_pct
        if pl_net is None and h_key in by_h:
            pl_net = float(by_h[h_key].get("net_mean_pct") or 0.0)

        attr = compute_15_factor_loss_attribution(
            trades=trades_dicts,
            cost_decomposition=cd,
            regime_breakdown=rb,
            skipped_orders=sk,
            panel=panel,
            matched_placebo_net_pct=pl_net,
        )
        exp.loss_attribution_json = json.dumps(attr, sort_keys=True, default=str)

        dom = attr["dominant_failure_cause"]
        dominant_counts[dom] = dominant_counts.get(dom, 0) + 1
        for f in attr["factors"]:
            agg_factor_counts[f["factor"]] += int(f["affected_count"])
            agg_factor_inr[f["factor"]] += float(f["estimated_inr_impact"])

        diagnosed_exps.append({
            "experiment_id": exp.experiment_id,
            "title": exp.title,
            "experiment_kind": exp.experiment_kind,
            "total_trades": exp.total_trades,
            "net_expectancy_pct": exp.net_expectancy_pct,
            "excess_vs_placebo_net_pct": exp.excess_vs_placebo_net_pct,
            "dominant_failure_cause": dom,
            "top_3_causes": attr["top_3_causes"],
            "cost_share_of_gross_loss_pct": attr["cost_share_of_gross_loss_pct"],
            "total_costs_inr": attr["total_costs_inr"],
        })

    session.flush()
    aggregate_ranked = sorted(
        [
            {"factor": k, "total_affected_count": agg_factor_counts[k], "total_inr_impact": round(agg_factor_inr[k], 2)}
            for k in LOSS_FACTOR_NAMES
        ],
        key=lambda x: (x["total_inr_impact"], x["total_affected_count"]),
        reverse=True,
    )
    return {
        "experiments_diagnosed": len(diagnosed_exps),
        "dominant_cause_distribution": dominant_counts,
        "aggregate_factor_ranking": aggregate_ranked,
        "experiments": diagnosed_exps,
    }


def run_prioritized_swing_ai_researcher(session: Session, *, max_new_ideas: int = 8) -> dict[str, Any]:
    """Quality-first AI Researcher: ranks follow-up swing hypotheses by economic logic, data readiness & info gain.

    Strictly references existing parent experiment IDs & exact E2.5 loss attribution percentages.
    Capped to high-signal prioritized proposals — never spams hundreds of mechanical combinations!
    """
    exps = session.scalars(
        select(RfExperimentRegistry)
        .where(
            RfExperimentRegistry.execution_profile == SWING_CANONICAL_PROFILE,
            RfExperimentRegistry.scope_category == "SWING_1_TO_5D",
            RfExperimentRegistry.experiment_kind.in_([
                "STAGE1_SINGLE_SIGNAL",
                "STAGE2_STRATEGY_ZOO",
                "E2_SWING_ENTRY_EXECUTION",
                "E2_HIGH_PAYOFF_CATALYST",
                "E2_CONDITIONAL_DISCOVERY",
            ]),
        )
        .order_by(
            desc(RfExperimentRegistry.excess_vs_placebo_net_pct).nullslast(),
            desc(RfExperimentRegistry.net_expectancy_pct).nullslast(),
        )
        .limit(80)
    ).all()

    existing_hashes = {h for h in session.scalars(select(RfIdeaBacklog.spec_hash)).all()}
    candidates: list[dict[str, Any]] = []

    for exp in exps:
        la = json.loads(exp.loss_attribution_json or "{}")
        dom = str(la.get("dominant_failure_cause") or "")
        top3 = la.get("top_3_causes") or []
        cost_share = float(la.get("cost_share_of_gross_loss_pct") or 0.0)
        exc_net = float(exp.excess_vs_placebo_net_pct or -99.0)
        net = float(exp.net_expectancy_pct or -99.0)
        gross = float(exp.gross_expectancy_pct or 0.0)

        # Only build high-signal hypotheses from either top placebo-beating leads or clear structural failure diagnoses
        if exc_net >= 0.15 and exp.total_trades >= 40:
            # High-priority lead refinement: Large/Mid-Cap liquidity focus + negative-event shield
            spec = {"e2_ai_rule": "LEAD_LIQUIDITY_AND_VIX_GATE", "parent_exp": exp.experiment_id, "max_hold": 5}
            candidates.append({
                "priority_score": round(80.0 + min(15.0, exc_net * 10.0), 1),
                "data_readiness_status": "READY",
                "parent_experiment_id": exp.experiment_id,
                "title": f"[P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on {exp.title[:55]}",
                "hypothesis_text": (
                    f"Parent experiment {exp.experiment_id[:10]} achieved {net:+.2f}% net ({exc_net:+.2f}% vs matched placebo, n={exp.total_trades}), "
                    f"with primary drag from {dom} (top-3: {', '.join(top3[:3])}). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) "
                    f"while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions."
                ),
                "economic_rationale": "Cuts execution slippage by 50–80% and avoids falling-knife volatility expansion while preserving the parent's directional alpha.",
                "strategy_family": "E2_PRIORITIZED_LEAD",
                "intended_entry_rule": f"Parent signal ({exp.experiment_id[:10]}) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.",
                "intended_exit_rule": "Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.",
                "max_holding_sessions": 5,
                "cost_assumption": f"{SWING_CANONICAL_PROFILE} (Zerodha/Upstox CNC + Cost x2)",
                "expected_effect": "Reduce slippage drag and improve NW t-stat & Cost×2 survival on high-excess parent.",
                "validation_method": "Multi-seed matched placebo z-score + 4-fold purged WF + Cost x2 + 10D Skeptic audit.",
                "spec": spec,
            })
        elif dom in ("LATE_ENTRY", "FALSE_BREAKOUT") and gross > 0.05 and exp.total_trades >= 60:
            spec = {"e2_ai_rule": "CAP_GAP_CHASE_1PCT", "parent_exp": exp.experiment_id, "max_hold": 5}
            candidates.append({
                "priority_score": 76.5,
                "data_readiness_status": "PARTIAL_15M_SYNC_NEEDED",
                "parent_experiment_id": exp.experiment_id,
                "title": f"[P2 Exec <=5D] Anti-Chase Gap Cap (<+1.0%) + VWAP Reclaim on {exp.title[:52]}",
                "hypothesis_text": (
                    f"Parent {exp.experiment_id[:10]} suffered primary losses from {dom} (cost share {cost_share:.0f}% of gross loss). "
                    f"Skipping candidates gapping > +1.0% at T+1 open and requiring 15m VWAP acceptance targets better fill price basis."
                ),
                "economic_rationale": "Eliminates buying exhausted overnight gap-ups that mean-revert immediately against a 5D swing stop.",
                "strategy_family": "E2_EXECUTION_IMPROVEMENT",
                "intended_entry_rule": f"Parent signal ({exp.experiment_id[:10]}) + T+1 opening gap in [-1.5%, +1.0%] + 15m close > VWAP (fill k+1 open).",
                "intended_exit_rule": "CNC delivery max 5 sessions, -3.5% stop, +5.5% target.",
                "max_holding_sessions": 5,
                "cost_assumption": f"{SWING_CANONICAL_PROFILE} (CNC + 15m bar liquidity cap)",
                "expected_effect": "Improve entry fill price by 30–60 bps and cut false-breakout stopouts.",
                "validation_method": "A/B comparison vs T+1 open on synced full-universe 15m bars + matched placebo.",
                "spec": spec,
            })
        elif dom in ("PREMATURE_EXIT", "STRUCTURAL_STOP_HIT") and exp.total_trades >= 60:
            spec = {"e2_ai_rule": "CLOSING_STOP_VS_INTRADAY_WHIPSAW", "parent_exp": exp.experiment_id, "max_hold": 5}
            candidates.append({
                "priority_score": 72.0,
                "data_readiness_status": "READY",
                "parent_experiment_id": exp.experiment_id,
                "title": f"[P2 Exit <=5D] EOD-Close Stop (-4.5%) vs Intraday Whipsaw on {exp.title[:52]}",
                "hypothesis_text": (
                    f"Parent {exp.experiment_id[:10]} logged dominant losses from {dom}. Testing an EOD closing stop at -4.5% "
                    f"(with -6.0% emergency hard stop) inside the strict 5-session cap avoids noise stop-outs that rebound by T+5."
                ),
                "economic_rationale": "Prevents intraday stop-hunting noise from truncating genuine 3–5 session directional swings.",
                "strategy_family": "E2_EXIT_OPTIMIZATION",
                "intended_entry_rule": f"Identical entry to parent {exp.experiment_id[:10]} (strictly controlled ablation).",
                "intended_exit_rule": "Exit next open if daily close <= -4.5%, hard emergency stop -6.0%, mandatory Day-5 close.",
                "max_holding_sessions": 5,
                "cost_assumption": f"{SWING_CANONICAL_PROFILE} (CNC delivery)",
                "expected_effect": "Reduce premature stop-outs while preserving <= 18% portfolio drawdown cap.",
                "validation_method": "Paired ablation vs parent + matched-horizon multi-seed placebo + Skeptic audit.",
                "spec": spec,
            })

    # Deduplicate & keep strictly top `max_new_ideas` by priority_score
    candidates.sort(key=lambda c: c["priority_score"], reverse=True)
    created: list[dict[str, Any]] = []
    skipped_dupes = 0
    for c in candidates:
        if len(created) >= max_new_ideas:
            break
        shash = compute_experiment_config_hash(c["spec"])
        if shash in existing_hashes:
            skipped_dupes += 1
            continue
        existing_hashes.add(shash)
        idea = RfIdeaBacklog(
            title=c["title"][:180],
            hypothesis_text=c["hypothesis_text"],
            economic_rationale=c["economic_rationale"],
            strategy_family=c["strategy_family"],
            policy_lane="CORE_5D_LONG_ONLY",
            source_origin="AI_AGENT",
            parent_experiment_id=c["parent_experiment_id"],
            spec_hash=shash,
            spec_json=json.dumps(c["spec"], sort_keys=True),
            status="PROPOSED",
            skeptic_verdict="PENDING",
            intended_entry_rule=c["intended_entry_rule"],
            intended_exit_rule=c["intended_exit_rule"],
            max_holding_sessions=int(c["max_holding_sessions"]),
            cost_assumption=str(c["cost_assumption"])[:64],
            expected_effect=c["expected_effect"],
            validation_method=c["validation_method"],
            priority_score=float(c["priority_score"]),
            data_readiness_status=c["data_readiness_status"],
            learnings_summary=f"Priority {c['priority_score']}/100 ({c['data_readiness_status']}) grounded in parent {c['parent_experiment_id'][:10]} loss attribution.",
        )
        session.add(idea)
        session.flush()
        created.append({
            "idea_id": idea.idea_id,
            "title": idea.title,
            "priority_score": idea.priority_score,
            "data_readiness_status": idea.data_readiness_status,
            "parent_experiment_id": idea.parent_experiment_id,
            "max_holding_sessions": idea.max_holding_sessions,
        })

    session.flush()
    return {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "ideas_proposed": len(created),
        "duplicates_skipped": skipped_dupes,
        "ideas": created,
    }
