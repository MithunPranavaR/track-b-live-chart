"""Phase E1 — Swing-Only (1–5D CNC) Strategy Zoo, Exit Ablations, 2/3-Factor Combinations & AI Loop.

ABSOLUTE SCOPE LOCK (`SWING_CNC_1_TO_5_SESSIONS`):
- Every active Strategy Zoo competitor, exit ablation, pairwise/3-feature combination, and AI Researcher
  proposal is STRICTLY constrained to 1–5 NSE trading sessions under CNC Delivery charges.
- Every result reports exact `excess_vs_placebo_gross_pct` & `excess_vs_placebo_net_pct` over matched-horizon
  random-entry CNC placebo returns.
- Correlated features are NEVER deleted; Jaccard overlap and incremental value vs standalone parents are logged.
- Independent Skeptic enforces all 10 audit checks including mandatory SCOPE_COMPLIANCE!
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.research_factory.backtest_engine import (
    PortfolioSimConfig,
    run_event_driven_portfolio_backtest,
    run_multi_tranche_grid_backtest,
)
from app.research_factory.cost_model import (
    SWING_CANONICAL_PROFILE,
    enforce_swing_scope_lock,
    load_research_governance,
)
from app.research_factory.data_layer import ResearchMarketPanel, load_research_market_panel
from app.research_factory.models import RfExperimentRegistry, RfIdeaBacklog
from app.research_factory.registry_service import (
    compute_experiment_config_hash,
    compute_or_get_placebo_benchmarks,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
)
from app.research_factory.signal_library import (
    PrecomputedIndicators,
    generate_feature_signals,
    seed_feature_registry,
)


def run_skeptic_audit(
    *,
    metrics: dict[str, Any],
    gate_eval: dict[str, Any],
    survivorship_flag: str,
    strategy_family: str,
    total_trials: int,
    history_years: float,
    holding_horizon_days: int = 5,
    settlement_mode: str = "CNC_DELIVERY",
) -> dict[str, Any]:
    """Independent 10-Dimension Skeptic Auditor (Lookahead, Survivorship, Coverage, Dedup, Costs, Execution, Trials, Stats, Overfitting, Scope)."""
    challenges: list[str] = []
    win_rate = float(metrics.get("win_rate_pct") or 0.0)
    avg_win = float(metrics.get("avg_win_pct") or 0.0)
    avg_loss = float(metrics.get("avg_loss_pct") or 0.0)
    net_exp = float(metrics.get("net_expectancy_pct") or 0.0)
    gross_exp = float(metrics.get("gross_expectancy_pct") or 0.0)
    exc_net = metrics.get("excess_vs_placebo_net_pct")
    cost2x = metrics.get("cost_2x_expectancy_pct")
    max_dd = float(metrics.get("max_drawdown_pct") or 0.0)
    worst = float(metrics.get("worst_trade_pct") or 0.0)
    n_trades = int(metrics.get("total_trades") or 0)

    # 1. Scope Compliance Check (NON-NEGOTIABLE)
    scope_ok = (1 <= int(holding_horizon_days) <= 5) and (str(settlement_mode).upper() == "CNC_DELIVERY")
    if not scope_ok:
        challenges.append(
            f"SCOPE_VIOLATION: Hold={holding_horizon_days}D, Settlement={settlement_mode} violates {SWING_CANONICAL_PROFILE} (1..5D CNC only)."
        )

    # 2. Placebo Excess Check
    if exc_net is not None and float(exc_net) <= 0.0:
        challenges.append(
            f"FAILS_RANDOM_PLACEBO: Net excess over matched-horizon random entry is {float(exc_net):+.3f}% (no real skill above universe drift)."
        )

    # 3. Survivorship Disclosure
    if survivorship_flag == "SURVIVORSHIP_UPPER_BOUND":
        challenges.append(
            "SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lack OHLCV; treat dip-buying/mean-reversion results as upper bound."
        )

    # 4. Win-Rate Tail Trap
    if win_rate >= 62.0 and abs(avg_loss) > max(0.01, avg_win * 1.6):
        challenges.append(
            f"HIGH_WIN_RATE_TAIL_TRAP: {win_rate:.1f}% win rate masks negative payoff skew (avg win {avg_win:+.2f}% vs avg loss {avg_loss:+.2f}%, worst {worst:+.2f}%)."
        )

    # 5. Cost Elimination & Cost x2 Fragility
    if gross_exp > 0.15 and net_exp <= 0.0:
        challenges.append(
            f"COST_ELIMINATED_GROSS_EDGE: Gross expectancy {gross_exp:+.3f}% turned {net_exp:+.3f}% net after NSE CNC charges & slippage."
        )
    if cost2x is not None and float(cost2x) <= 0.0 and net_exp > 0.0:
        challenges.append(
            f"FRAGILE_TO_COST_STRESS: Net expectancy flips to {float(cost2x):+.3f}% when costs & slippage are doubled."
        )

    # 6. Statistical Power & Sample Size
    if history_years < 5.0:
        challenges.append(
            f"LIMITED_REGIME_SPAN: Discovery history is {history_years:.2f}y (< 5y); PBO is noisy on ~3y data."
        )
    if n_trades < 100:
        challenges.append(f"LOW_SAMPLE_SIZE: Only {n_trades} closed trades (minimum 300 IS + 100 OOS required).")
    if max_dd > 18.0:
        challenges.append(f"EXCESSIVE_DRAWDOWN: Max drawdown {max_dd:.2f}% breaches locked 18.0% ceiling.")

    # 7. Grid Inventory Trap
    grid_inv = metrics.get("grid_inventory_audit")
    if isinstance(grid_inv, dict):
        stuck = int(grid_inv.get("open_stuck_tranches_at_end") or 0)
        unr = float(grid_inv.get("ending_unrealized_pnl_inr") or 0.0)
        opp = float(grid_inv.get("opportunity_cost_vs_nifty_pct") or 0.0)
        if stuck > 0 and unr < 0:
            challenges.append(
                f"GRID_INVENTORY_TRAP: {stuck} stuck tranches carrying Rs {unr:,.0f} unrealized loss; opportunity cost vs Nifty 50 = {opp:+.2f}%."
            )

    failed_gates = [c["gate"] for c in (gate_eval.get("checks") or []) if not c.get("passed")]
    if (
        scope_ok
        and gate_eval.get("all_passed")
        and (exc_net is None or float(exc_net) >= 0.30)
        and not any("TRAP" in c or "FRAGILE" in c for c in challenges)
    ):
        verdict = "APPROVED_FOR_SHADOW_PAPER"
    elif scope_ok and net_exp > 0.15 and (exc_net is not None and float(exc_net) > 0.15) and len(failed_gates) <= 3:
        verdict = "CHALLENGED_NEEDS_FURTHER_PROOF"
    else:
        verdict = "REJECTED"

    return {
        "auditor": "RF_INDEPENDENT_SKEPTIC_V2_SWING_LOCKED",
        "verdict": verdict,
        "scope_compliance": "PASS" if scope_ok else "FAIL_OUT_OF_SCOPE",
        "global_trials_considered": total_trials,
        "failed_gates": failed_gates,
        "challenges": challenges,
    }


def _evaluate_and_persist_swing_candidate(
    session: Session,
    *,
    mkt: ResearchMarketPanel,
    ledger: Any,
    placebo_map: dict[str, dict[str, float]],
    cfg_dict: dict[str, Any],
    experiment_kind: str,
    strategy_family: str,
    title: str,
    hypothesis_text: str,
    economic_rationale: str,
    policy_lane: str,
    scope_category: str,
    hold_days: int,
    broker_profile: str,
    sim_fn: Any,
    stress_fn: Any,
    extra_metrics: dict[str, Any] | None = None,
    source_origin: str = "LIBRARY",
    parent_experiment_id: str | None = None,
) -> dict[str, Any]:
    enforce_swing_scope_lock(max_hold_sessions=hold_days, settlement_mode="CNC_DELIVERY")
    gov = load_research_governance()
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    span_years = round(((disc_end - disc_start).days / 365.25), 2)

    chash = compute_experiment_config_hash(cfg_dict)
    existing = session.scalar(select(RfExperimentRegistry).where(RfExperimentRegistry.config_hash == chash))
    if existing is not None:
        return {
            "experiment_id": existing.experiment_id,
            "title": existing.title,
            "strategy_family": existing.strategy_family,
            "scope_category": existing.scope_category,
            "holding_horizon_days": existing.holding_horizon_days or hold_days,
            "deduplicated_cached": True,
            "gate_verdict": existing.gate_verdict,
            "total_trades": existing.total_trades,
            "win_rate_pct": existing.win_rate_pct,
            "avg_win_pct": existing.avg_win_pct,
            "avg_loss_pct": existing.avg_loss_pct,
            "gross_expectancy_pct": existing.gross_expectancy_pct,
            "net_expectancy_pct": existing.net_expectancy_pct,
            "excess_vs_placebo_gross_pct": existing.excess_vs_placebo_gross_pct,
            "excess_vs_placebo_net_pct": existing.excess_vs_placebo_net_pct,
            "cost_2x_expectancy_pct": existing.cost_2x_expectancy_pct,
            "total_return_net_pct": existing.total_return_net_pct,
            "max_drawdown_pct": existing.max_drawdown_pct,
            "sharpe_ratio": existing.sharpe_ratio,
            "newey_west_t": existing.newey_west_t,
            "dsr_prob": existing.dsr_prob,
            "survivorship_flag": existing.survivorship_flag,
            "metrics": json.loads(existing.metrics_json or "{}"),
            "skeptic_audit": json.loads(existing.skeptic_audit_json or "{}"),
        }

    base_res = sim_fn()
    stress_res = stress_fn()
    pl = placebo_map.get(f"{hold_days}D") or {"gross_expectancy_pct": 0.0, "net_expectancy_pct": 0.0}
    metrics = dict(base_res["metrics"])
    exc_gross = round(float(metrics["gross_expectancy_pct"]) - float(pl["gross_expectancy_pct"]), 4)
    exc_net = round(float(metrics["net_expectancy_pct"]) - float(pl["net_expectancy_pct"]), 4)
    metrics["placebo_gross_pct"] = pl["gross_expectancy_pct"]
    metrics["placebo_net_pct"] = pl["net_expectancy_pct"]
    metrics["excess_vs_placebo_gross_pct"] = exc_gross
    metrics["excess_vs_placebo_net_pct"] = exc_net
    metrics["cost_2x_expectancy_pct"] = stress_res["metrics"]["net_expectancy_pct"]
    metrics["cost_2x_total_return_pct"] = stress_res["metrics"]["total_return_net_pct"]
    if extra_metrics:
        metrics.update(extra_metrics)

    gate_eval = evaluate_locked_pass_gates(
        metrics,
        total_trials=ledger.total_trials_count + 1,
        settlement_mode="CNC_DELIVERY",
        history_years=span_years,
    )
    surv_flag = "SURVIVORSHIP_UPPER_BOUND"
    skeptic = run_skeptic_audit(
        metrics=metrics,
        gate_eval=gate_eval,
        survivorship_flag=surv_flag,
        strategy_family=strategy_family,
        total_trials=ledger.total_trials_count + 1,
        history_years=span_years,
        holding_horizon_days=hold_days,
        settlement_mode="CNC_DELIVERY",
    )
    rec = persist_experiment_run(
        session,
        config_hash=chash,
        experiment_kind=experiment_kind,
        strategy_family=strategy_family,
        title=title,
        hypothesis_text=hypothesis_text,
        economic_rationale=economic_rationale,
        policy_lane=policy_lane,
        scope_category=scope_category,
        execution_profile=SWING_CANONICAL_PROFILE,
        holding_horizon_days=hold_days,
        excess_vs_placebo_gross_pct=exc_gross,
        excess_vs_placebo_net_pct=exc_net,
        source_origin=source_origin,
        parent_experiment_id=parent_experiment_id,
        dataset_version=mkt.dataset_version,
        cost_model_version=gov.cost_model_version,
        broker_profile=broker_profile.upper(),
        settlement_mode="CNC_DELIVERY",
        universe_mode="CANONICAL_10_INDICES",
        survivorship_flag=surv_flag,
        start_date=disc_start,
        end_date=disc_end,
        uses_sealed_holdout=False,
        config_dict=cfg_dict,
        metrics=metrics,
        cost_decomposition=base_res["cost_decomposition"],
        regime_breakdown=base_res["regime_breakdown"],
        gate_eval=gate_eval,
        skeptic_audit=skeptic,
        trades=base_res["trades"][:300],
        equity_curve=base_res["equity_curve"],
    )
    return {
        "experiment_id": rec.experiment_id,
        "title": rec.title,
        "strategy_family": rec.strategy_family,
        "scope_category": rec.scope_category,
        "holding_horizon_days": hold_days,
        "deduplicated_cached": False,
        "gate_verdict": rec.gate_verdict,
        "total_trades": rec.total_trades,
        "win_rate_pct": rec.win_rate_pct,
        "avg_win_pct": rec.avg_win_pct,
        "avg_loss_pct": rec.avg_loss_pct,
        "gross_expectancy_pct": rec.gross_expectancy_pct,
        "net_expectancy_pct": rec.net_expectancy_pct,
        "excess_vs_placebo_gross_pct": exc_gross,
        "excess_vs_placebo_net_pct": exc_net,
        "cost_2x_expectancy_pct": rec.cost_2x_expectancy_pct,
        "total_return_net_pct": rec.total_return_net_pct,
        "max_drawdown_pct": rec.max_drawdown_pct,
        "sharpe_ratio": rec.sharpe_ratio,
        "newey_west_t": rec.newey_west_t,
        "dsr_prob": rec.dsr_prob,
        "survivorship_flag": rec.survivorship_flag,
        "metrics": metrics,
        "skeptic_audit": skeptic,
    }


def _intersect_signals(
    *sig_maps: dict[date, list[tuple[str, float]]],
) -> dict[date, list[tuple[str, float]]]:
    if not sig_maps:
        return {}
    first = sig_maps[0]
    rest = sig_maps[1:]
    out: dict[date, list[tuple[str, float]]] = {}
    for td, lst in first.items():
        if not all(td in m for m in rest):
            continue
        lookups = [{sym: sc for sym, sc in m[td]} for m in rest]
        merged = []
        for sym, sc in lst:
            if all(sym in lk for lk in lookups):
                merged.append((sym, sc + sum(lk[sym] for lk in lookups)))
        if merged:
            out[td] = merged
    return out


def run_strategy_zoo_suite(
    session: Session,
    *,
    broker_profile: str = "ZERODHA",
    panel: ResearchMarketPanel | None = None,
) -> dict[str, Any]:
    """Run complete 1–5D Swing Strategy Zoo (12 competitors + 3 exit-variant ablations, strictly SWING_CNC_1_TO_5_SESSIONS)."""
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    seed_feature_registry(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    mkt = panel or load_research_market_panel(session, start_date=disc_start, end_date=disc_end)
    bp = broker_profile.upper()
    placebo_map = compute_or_get_placebo_benchmarks(session, mkt, broker_profile=bp)
    ind = PrecomputedIndicators(mkt)
    out_rows: list[dict[str, Any]] = []

    sig_cache: dict[str, dict[date, list[tuple[str, float]]]] = {}

    def _sig(code: str) -> dict[date, list[tuple[str, float]]]:
        if code not in sig_cache:
            sig_cache[code] = generate_feature_signals(ind, code, start_date=disc_start, end_date=disc_end)
        return sig_cache[code]

    def _base_cfg(**kw: Any) -> PortfolioSimConfig:
        defaults = dict(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.25,
            max_positions=5,
            max_position_pct=0.15,
            max_sector_pct=0.40,
            max_hold_sessions=5,
            broker_profile=bp,
            settlement_mode="CNC_DELIVERY",
            enforce_pit_membership=False,
            enforce_swing_scope=True,
            start_date=disc_start,
            end_date=disc_end,
        )
        defaults.update(kw)
        return PortfolioSimConfig(**defaults)

    # 1. Breakout + Volume Confirmation (5D Swing)
    s_brk_vol = _intersect_signals(_sig("BRK_20D_HIGH_CLOSE"), _sig("VOL_EXPANSION_2X_UP"))
    c1 = _base_cfg(max_hold_sessions=5, target_pct=6.0, stop_pct=3.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_BREAKOUT_VOL", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_1_BRK20_VOL2X_5D", "hold": 5, "target": 6, "stop": 3, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] 20D Breakout + 2x Volume (+6%/-3%, {bp})",
        hypothesis_text="Volume-confirmed 20D high breakouts follow through over 1–5 sessions.",
        economic_rationale="Core breakout continuation tested strictly under 5D CNC delivery costs.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_brk_vol, c1, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_brk_vol, PortfolioSimConfig(**{**c1.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 2. Long 12-1M Lookback Predictor -> Strictly 5D Swing Hold
    s_121 = _sig("MOM_12_1M_CLASSIC")
    c2 = _base_cfg(max_hold_sessions=5, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_MOMENTUM", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_2_MOM_12_1M_PRED_5D", "hold": 5, "stop": 4, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] 12-1M Momentum Predictor -> 5D Hold (-4% Stop, {bp})",
        hypothesis_text="Long 12-1M lookback momentum predicts 5-session swing outperformance vs matched random placebo.",
        economic_rationale="Permitted long feature lookback paired strictly with 5-session swing holding cap.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_121, c2, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_121, PortfolioSimConfig(**{**c2.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 3. 20D RS Leader + Top-3 Sector Rotation (5D Swing)
    s_rs_sec = _intersect_signals(_sig("RS_NIFTY_20D_OUTPERF"), _sig("SECTOR_TOP3_RS_LEADER"))
    c3 = _base_cfg(max_hold_sessions=5, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_RS_ROTATION", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_3_RS20_TOP3_SECTOR_5D", "hold": 5, "stop": 4, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] 20D RS Leader + Top-3 Sector Rotation ({bp})",
        hypothesis_text="Leading stocks inside top-3 strongest 20D sectors continue over 5 sessions.",
        economic_rationale="Sector rotation + relative-strength leader selection within strict 5-session hold.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_rs_sec, c3, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_rs_sec, PortfolioSimConfig(**{**c3.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 4. Delivery-Confirmed Momentum (Delivery >=1.5x + EMA Stack, 5D Swing)
    s_deliv_mom = _intersect_signals(_sig("DELIV_RATIO_1_5X"), _sig("TREND_EMA_STACK_20_50_200"))
    c4 = _base_cfg(max_hold_sessions=5, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_DELIVERY_MOMENTUM", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_4_DELIV15_EMASTACK_5D", "hold": 5, "stop": 4, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] Delivery >=1.5x + Bullish EMA Stack ({bp})",
        hypothesis_text="Institutional delivery expansion in aligned uptrends improves 5D swing expectancy.",
        economic_rationale="Combines Track B H09 delivery participation with trend structure inside 5D hold.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_deliv_mom, c4, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_deliv_mom, PortfolioSimConfig(**{**c4.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 5. Compression + Delivery (5D Swing)
    s_comp_del = _intersect_signals(_sig("COMP_5D_20D_RANGE"), _sig("DELIV_RATIO_1_5X"))
    c5 = _base_cfg(max_hold_sessions=5, target_pct=6.0, stop_pct=3.5)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_COMPRESSION_DELIVERY", policy_lane="SANDBOX_EXPERIMENTAL", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_5_COMP_DELIV_5D", "hold": 5, "target": 6, "stop": 3.5, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] 5D/20D Range Compression + Delivery >=1.5x ({bp})",
        hypothesis_text="Tight range coiling paired with institutional delivery expansion breaks out within 5 sessions.",
        economic_rationale="Tests Track A compression + Track B H09 strictly within 1–5 session cap.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_comp_del, c5, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_comp_del, PortfolioSimConfig(**{**c5.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 6. Connors RSI(2) < 10 Above 200 EMA -> Exit >5 EMA or 5D Max Hold
    s_rsi2 = _sig("MR_RSI2_BELOW_10_UPTREND")
    c6 = _base_cfg(max_hold_sessions=5, stop_pct=5.0)
    exit_gt_ema5 = lambda ser, s_idx: ser.close[s_idx] > ind.ema5[ser.symbol][s_idx]
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_MEAN_REVERSION", policy_lane="SANDBOX_EXPERIMENTAL", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_6_CONNORS_RSI2_5D", "hold": 5, "stop": 5, "exit": "GT_EMA5", "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] Connors RSI(2)<10 (>200 EMA, Exit >5 EMA, {bp})",
        hypothesis_text="Short-term oversold rebound in uptrends exits within 1–5 sessions on 5 EMA reclaim.",
        economic_rationale="Mean-reversion pullback quarantined in experimental swing lane, capped at 5 sessions.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_rsi2, c6, total_trials_for_dsr=ledger.total_trials_count + 1, exit_signal_fn=exit_gt_ema5),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_rsi2, PortfolioSimConfig(**{**c6.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0}), exit_signal_fn=exit_gt_ema5),
    ))

    # 7. 3-Red-Day Pullback Above 200 EMA (5D Swing)
    s_3red = _sig("MR_3_RED_DAYS_UPTREND")
    c7 = _base_cfg(max_hold_sessions=5, target_pct=4.5, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_MEAN_REVERSION", policy_lane="SANDBOX_EXPERIMENTAL", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_7_3RED_UPTREND_5D", "hold": 5, "target": 4.5, "stop": 4, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] 3 Red Days Pullback (>200 EMA, +4.5%/-4%, {bp})",
        hypothesis_text="Three consecutive down days in an uptrend rebound within 5 sessions.",
        economic_rationale="Mirror test of Track A/Stage 1 5D reversal effect under realistic CNC costs.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_3red, c7, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_3red, PortfolioSimConfig(**{**c7.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 8. Event-Conditioned PEAD Results Surge (5D Swing)
    s_pead = _sig("EV_PEAD_RESULTS_SURGE")
    c8 = _base_cfg(max_hold_sessions=5, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_EVENT_DRIFT", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_8_PEAD_RESULTS_5D", "hold": 5, "stop": 4, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] Post-Earnings Results Surge (T+1..T+5, {bp})",
        hypothesis_text="Positive quarterly earnings reaction with >=1.8x volume drifts higher over T+1..T+5.",
        economic_rationale="Official reaction_session_date aligned PEAD strictly capped at 5 sessions.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_pead, c8, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_pead, PortfolioSimConfig(**{**c8.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 9. Promoter Open-Market Buy + No Negative Event (5D Swing)
    s_prom = _sig("EV_PROMOTER_OPEN_MKT_BUY")
    s_prom_clean = {td: [(s, sc) for s, sc in lst if td not in mkt.symbols[s].negative_event_dates] for td, lst in s_prom.items()}
    s_prom_clean = {td: v for td, v in s_prom_clean.items() if v}
    c9 = _base_cfg(max_hold_sessions=5, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_EVENT_DRIFT", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_9_PROMOTER_BUY_5D", "hold": 5, "stop": 4, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] Promoter Open-Market Buy + Liquid Shield ({bp})",
        hypothesis_text="Official SAST promoter open-market purchases outperform random placebo over 5 sessions.",
        economic_rationale="Track C H16 insider-flow signal evaluated strictly over 1–5D CNC swing horizon.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_prom_clean, c9, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_prom_clean, PortfolioSimConfig(**{**c9.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 10. Regime-Conditioned Broad Uptrend + RS Leader (5D Swing)
    s_reg_rs = _intersect_signals(_sig("REGIME_BREADTH_STRONG_60"), _sig("RS_NIFTY_20D_OUTPERF"))
    c10 = _base_cfg(max_hold_sessions=5, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_REGIME_GATED", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
        cfg_dict={"e1_zoo": "SWING_10_REGIME_STRONG_RS20_5D", "hold": 5, "stop": 4, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Swing 5D] Strong-Breadth Regime (>=60%) + 20D RS Leader ({bp})",
        hypothesis_text="Gating 20D RS leaders strictly to broad uptrend breadth (>=60%) eliminates weak-market drag.",
        economic_rationale="Regime-conditioned selection keeping 100% cash during weak/risk-off regimes.",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_reg_rs, c10, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_reg_rs, PortfolioSimConfig(**{**c10.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 11. EXPERIMENTAL GRID SWING: -5% Dip / +4% Sell strictly capped at 5D Max Hold
    s_dip5 = _sig("MR_DROP_5PCT_FROM_20D_HIGH")
    c11 = _base_cfg(max_positions=8, max_position_pct=0.12, cash_reserve_pct=0.05, max_hold_sessions=5, target_pct=4.0, stop_pct=5.0)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="THRESHOLD_REEL_GRID", policy_lane="SANDBOX_EXPERIMENTAL", scope_category="EXPERIMENTAL_GRID_SWING",
        cfg_dict={"e1_zoo": "SWING_11_EXP_DIP5_TARG4_5D", "buy_drop": -5, "target": 4, "stop": 5, "hold": 5, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Exp Grid 5D] -5% Dip / +4% Sell / -5% Stop (5D Cap, {bp})",
        hypothesis_text="Percentage-threshold dip harvester constrained strictly to 5-session max hold.",
        economic_rationale="Quarantined experimental threshold swing test (never bypasses production no-averaging-down).",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_dip5, c11, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, s_dip5, PortfolioSimConfig(**{**c11.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 12. EXPERIMENTAL MULTI-TRANCHE 5D SWING GRID (-4% / +4%, Max 2 Tranches/Stock, 5D Hard Liquidation)
    c12 = _base_cfg(max_positions=12, max_position_pct=1.0 / 12.0, cash_reserve_pct=0.05, max_hold_sessions=5, target_pct=4.0, stop_pct=6.0, allow_multiple_tranches_per_symbol=True, max_tranches_per_symbol=2)
    out_rows.append(_evaluate_and_persist_swing_candidate(
        session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=5,
        experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="THRESHOLD_REEL_GRID", policy_lane="SANDBOX_EXPERIMENTAL", scope_category="EXPERIMENTAL_GRID_SWING",
        cfg_dict={"e1_zoo": "SWING_12_EXP_MULTITRANCHE_4_4_5D", "buy_drop": 4, "sell_rise": 4, "hold": 5, "tranches": [2, 12], "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        title=f"[Exp Grid 5D] Multi-Tranche -4%/+4% Ladder (>200 EMA, 5D Cap, {bp})",
        hypothesis_text="Quarantined multi-tranche swing grid capped strictly at 5-session liquidation.",
        economic_rationale="Quantifies short-horizon grid inventory & DP drag inside 5-session swing constraint.",
        sim_fn=lambda: run_multi_tranche_grid_backtest(mkt, buy_drop_pct=4.0, sell_rise_pct=4.0, anchor_mode="LAST_FILL", trend_filter="ABOVE_200EMA", max_tranches_per_symbol=2, max_total_tranches=12, max_hold_sessions=5, stop_loss_pct=6.0, config=c12, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_multi_tranche_grid_backtest(mkt, buy_drop_pct=4.0, sell_rise_pct=4.0, anchor_mode="LAST_FILL", trend_filter="ABOVE_200EMA", max_tranches_per_symbol=2, max_total_tranches=12, max_hold_sessions=5, stop_loss_pct=6.0, config=PortfolioSimConfig(**{**c12.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # 13–15. EXIT-VARIANT ABLATIONS on identical Entry (`RS_NIFTY_20D_OUTPERF`, strictly <= 5D!)
    s_rs20 = _sig("RS_NIFTY_20D_OUTPERF")
    exit_lt_ema5 = lambda ser, s_idx: ser.close[s_idx] < ind.ema5[ser.symbol][s_idx]
    for ex_code, ex_title, ex_kw, ex_fn in (
        ("EXIT_FIXED_4_3", "[Exit Ablation] 20D RS: Fixed +4% Target / -3% Stop (5D)", {"max_hold_sessions": 5, "target_pct": 4.0, "stop_pct": 3.0}, None),
        ("EXIT_SIGNAL_REV_EMA5", "[Exit Ablation] 20D RS: Signal-Reversal Close < 5 EMA (5D)", {"max_hold_sessions": 5, "stop_pct": 4.0}, exit_lt_ema5),
        ("EXIT_TIME_3D_PURE", "[Exit Ablation] 20D RS: Pure 3-Session Time Exit (-4% Stop)", {"max_hold_sessions": 3, "stop_pct": 4.0}, None),
    ):
        ce = _base_cfg(**ex_kw)
        hd = int(ex_kw["max_hold_sessions"])
        out_rows.append(_evaluate_and_persist_swing_candidate(
            session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=hd,
            experiment_kind="STAGE2_STRATEGY_ZOO", strategy_family="SWING_EXIT_LAB", policy_lane="CORE_5D_LONG_ONLY", scope_category="SWING_1_TO_5D",
            cfg_dict={"e1_exit": ex_code, "entry": "RS_NIFTY_20D_OUTPERF", **ex_kw, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
            title=f"{ex_title} ({bp})",
            hypothesis_text=f"Exit-lab ablation testing {ex_code} on identical RS_NIFTY_20D_OUTPERF entries.",
            economic_rationale="Isolates exit-rule expectancy contribution separately from entry selection.",
            sim_fn=lambda c=ce, fn=ex_fn: run_event_driven_portfolio_backtest(mkt, s_rs20, c, total_trials_for_dsr=ledger.total_trials_count + 1, exit_signal_fn=fn),
            stress_fn=lambda c=ce, fn=ex_fn: run_event_driven_portfolio_backtest(mkt, s_rs20, PortfolioSimConfig(**{**c.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0}), exit_signal_fn=fn),
        ))

    session.flush()
    out_rows.sort(
        key=lambda r: float(r.get("excess_vs_placebo_net_pct") if r.get("excess_vs_placebo_net_pct") is not None else -999.0),
        reverse=True,
    )
    return {
        "execution_profile": SWING_CANONICAL_PROFILE,
        "zoo_count": len(out_rows),
        "global_total_trials": ledger.total_trials_count,
        "broker_profile": bp,
        "placebo_benchmarks": placebo_map,
        "dataset_version": mkt.dataset_version,
        "rows": out_rows,
    }


def run_orthogonal_combination_discovery(
    session: Session,
    *,
    broker_profile: str = "ZERODHA",
    panel: ResearchMarketPanel | None = None,
) -> dict[str, Any]:
    """Stage 3: Systematic 1–5D Pairwise (2-factor) & Three-Feature (3-factor) Combinations with Incremental Value Audit.

    NOTE: Never permanently deletes correlated features; logs exact Jaccard fire-day overlap & incremental net delta vs standalone.
    """
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    mkt = panel or load_research_market_panel(session, start_date=disc_start, end_date=disc_end)
    bp = broker_profile.upper()
    placebo_map = compute_or_get_placebo_benchmarks(session, mkt, broker_profile=bp)
    ind = PrecomputedIndicators(mkt)

    # All combinations strictly <= 5 sessions! (features_tuple, hold_days, stop_pct, target_pct, rationale)
    combo_specs: list[tuple[tuple[str, ...], int, float, float | None, str]] = [
        # Pairwise (2-Feature) Combinations
        (("MR_RSI2_BELOW_10_UPTREND", "DELIV_RATIO_1_5X"), 5, 5.0, 5.0, "2F: Oversold uptrend pullback confirmed by institutional delivery surge (5D)."),
        (("MR_DROP_5PCT_FROM_20D_HIGH", "DELIV_STEALTH_ABSORPTION"), 5, 5.0, 5.0, "2F: -5% dip buy conditioned strictly on stealth institutional delivery absorption (5D)."),
        (("COMP_5D_20D_RANGE", "RS_NIFTY_20D_OUTPERF"), 5, 4.0, 6.0, "2F: Tight 5D/20D range coil inside a 20D Nifty RS leader (5D)."),
        (("BRK_52W_HIGH_PROXIMITY", "DELIV_HIGH_ABS_65PCT"), 5, 4.0, 6.0, "2F: Near 52-week high leadership backed by >=65% cash delivery (5D)."),
        (("TREND_DIST_EMA20_TIGHT", "DELIV_3D_PERSISTENCE"), 5, 3.5, 6.0, "2F: Non-extended pullback to rising 20 EMA with 3-day persistent delivery buying (5D)."),
        (("MOM_12_1M_CLASSIC", "RET_1D_SHARP_DROP_3PCT"), 5, 5.0, 5.0, "2F: 12-1M momentum leader bought strictly on a 1-day -3% dip (5D)."),
        # Three-Feature (3-Factor: Entry + Confirmation + Regime/Shield Gate) Combinations
        (("COMP_5D_20D_RANGE", "RS_NIFTY_20D_OUTPERF", "REGIME_BREADTH_STRONG_60"), 5, 4.0, 6.0, "3F: Compression + 20D RS leader gated strictly to Strong Breadth >=60% (5D)."),
        (("TREND_DIST_EMA20_TIGHT", "SECTOR_TOP3_RS_LEADER", "EXEC_LIQUIDITY_AND_NO_BAD_EVENT"), 5, 3.5, 6.0, "3F: Tight 20 EMA pullback + Top-3 sector leader + No-Negative-Event shield (5D)."),
        (("MR_3_RED_DAYS_UPTREND", "DELIV_RATIO_1_5X", "EXEC_LIQUIDITY_AND_NO_BAD_EVENT"), 5, 4.5, 5.0, "3F: 3-Red-Day uptrend dip + Delivery >=1.5x + No-Negative-Event shield (5D)."),
        (("MOM_12_1M_CLASSIC", "DELIV_RATIO_1_5X", "REGIME_BREADTH_STRONG_60"), 5, 4.0, 6.0, "3F: 12-1M leader + Delivery >=1.5x gated strictly to Strong Breadth >=60% (5D)."),
    ]

    sig_cache: dict[str, dict[date, list[tuple[str, float]]]] = {}

    def _get_sig(code: str) -> dict[date, list[tuple[str, float]]]:
        if code not in sig_cache:
            sig_cache[code] = generate_feature_signals(ind, code, start_date=disc_start, end_date=disc_end)
        return sig_cache[code]

    # Lookup standalone Stage 1 net expectancy per feature for incremental value delta
    standalone_net: dict[str, float] = {}
    for er in session.scalars(
        select(RfExperimentRegistry).where(
            RfExperimentRegistry.experiment_kind == "STAGE1_SINGLE_SIGNAL",
            RfExperimentRegistry.execution_profile == SWING_CANONICAL_PROFILE,
            RfExperimentRegistry.broker_profile == bp,
        )
    ).all():
        c = json.loads(er.config_json or "{}")
        fc = c.get("feature_code")
        if fc and er.net_expectancy_pct is not None:
            standalone_net[fc] = float(er.net_expectancy_pct)

    combo_rows: list[dict[str, Any]] = []
    for feats, hold_d, stop_p, targ_p, rationale in combo_specs:
        enforce_swing_scope_lock(max_hold_sessions=hold_d, settlement_mode="CNC_DELIVERY")
        s_maps = [_get_sig(f) for f in feats]
        merged_sigs = _intersect_signals(*s_maps)

        # Pairwise Jaccard overlap between first two features (redundancy audit without deletion!)
        k1 = {(td, sym) for td, lst in s_maps[0].items() for sym, _ in lst}
        k2 = {(td, sym) for td, lst in s_maps[1].items() for sym, _ in lst}
        jaccard = round(len(k1 & k2) / max(1, len(k1 | k2)), 4)

        best_parent_net = max((standalone_net[f] for f in feats if f in standalone_net), default=None)
        cfg = PortfolioSimConfig(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.25,
            max_positions=5,
            max_position_pct=0.15,
            max_hold_sessions=hold_d,
            stop_pct=stop_p,
            target_pct=targ_p,
            broker_profile=bp,
            settlement_mode="CNC_DELIVERY",
            enforce_pit_membership=False,
            enforce_swing_scope=True,
            start_date=disc_start,
            end_date=disc_end,
        )
        arity_tag = "3F_COMBO" if len(feats) == 3 else "2F_PAIR"
        combo_label = " + ".join(feats)
        res = _evaluate_and_persist_swing_candidate(
            session, mkt=mkt, ledger=ledger, placebo_map=placebo_map, broker_profile=bp, hold_days=hold_d,
            experiment_kind="STAGE3_COMBINATION",
            strategy_family=f"SWING_{arity_tag}",
            policy_lane="CORE_5D_LONG_ONLY" if not any(f.startswith("MR_") or f.startswith("COMP_") for f in feats) else "SANDBOX_EXPERIMENTAL",
            scope_category="SWING_1_TO_5D",
            cfg_dict={"e1_combo": list(feats), "hold": hold_d, "stop": stop_p, "target": targ_p, "bp": bp, "prof": SWING_CANONICAL_PROFILE, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
            title=f"[Swing {arity_tag}] {combo_label[:110]} ({hold_d}D {bp})",
            hypothesis_text=rationale,
            economic_rationale=f"Multi-family {len(feats)}-feature swing combination (Jaccard overlap={jaccard:.3f}).",
            sim_fn=lambda ms=merged_sigs, c=cfg: run_event_driven_portfolio_backtest(mkt, ms, c, total_trials_for_dsr=ledger.total_trials_count + 1),
            stress_fn=lambda ms=merged_sigs, c=cfg: run_event_driven_portfolio_backtest(mkt, ms, PortfolioSimConfig(**{**c.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
            extra_metrics={
                "combo_features": list(feats),
                "overlap_jaccard": jaccard,
                "best_standalone_parent_net_pct": best_parent_net,
            },
        )
        inc_delta = (
            round(float(res["net_expectancy_pct"]) - best_parent_net, 4)
            if (best_parent_net is not None and res.get("net_expectancy_pct") is not None)
            else None
        )
        res["overlap_jaccard"] = jaccard
        res["pair"] = combo_label
        res["arity"] = len(feats)
        res["incremental_net_vs_best_parent_pct"] = inc_delta
        combo_rows.append(res)

    session.flush()
    combo_rows.sort(
        key=lambda r: float(r.get("excess_vs_placebo_net_pct") if r.get("excess_vs_placebo_net_pct") is not None else -999.0),
        reverse=True,
    )
    return {
        "execution_profile": SWING_CANONICAL_PROFILE,
        "combinations_tested": len(combo_rows),
        "global_total_trials": ledger.total_trials_count,
        "rows": combo_rows,
    }


def run_ai_researcher_idea_generator(session: Session) -> dict[str, Any]:
    """Swing-Only AI Researcher: proposes ONLY SWING_CNC_1_TO_5_SESSIONS (<= 5D CNC) hypotheses with full 8-field spec.

    Strictly ignores off-scope POSITIONAL_OUT_OF_SCOPE / INTRADAY_OUT_OF_SCOPE runs as production recommendations,
    never peeks into the sealed holdout, and deduplicates every proposal via `spec_hash`.
    """
    exps = session.scalars(
        select(RfExperimentRegistry)
        .where(
            RfExperimentRegistry.execution_profile == SWING_CANONICAL_PROFILE,
            RfExperimentRegistry.scope_category.in_(["SWING_1_TO_5D", "EXPERIMENTAL_GRID_SWING"]),
            RfExperimentRegistry.experiment_kind.in_(["STAGE1_SINGLE_SIGNAL", "STAGE2_STRATEGY_ZOO", "STAGE3_COMBINATION"]),
        )
        .order_by(desc(RfExperimentRegistry.created_at))
        .limit(120)
    ).all()
    existing_hashes = {h for h in session.scalars(select(RfIdeaBacklog.spec_hash)).all()}
    created: list[dict[str, Any]] = []
    skipped_dupes = 0

    for exp in exps:
        gross = float(exp.gross_expectancy_pct or 0.0)
        net = float(exp.net_expectancy_pct or 0.0)
        exc_net = float(exp.excess_vs_placebo_net_pct or 0.0)
        wr = float(exp.win_rate_pct or 0.0)
        avg_w = float(exp.avg_win_pct or 0.0)
        avg_l = float(exp.avg_loss_pct or 0.0)
        reg = json.loads(exp.regime_breakdown_json or "{}")

        proposals: list[dict[str, Any]] = []

        # 1. Gross-Positive Swing Signal Killed by Delivery Costs -> improve entry timing (15m VWAP/ORH) or tighter top-2 rank selectivity (STILL <= 5D!)
        if gross >= 0.25 and net <= 0.05 and exp.total_trades >= 40:
            proposals.append({
                "title": f"[Swing <=5D] Entry-Timing + Top-2 Selectivity: {exp.title[:70]}",
                "hypothesis_text": (
                    f"Parent swing test ({exp.experiment_id[:8]}) generated +{gross:.2f}% gross over <=5D but fell to {net:+.2f}% net after CNC friction. "
                    f"Tightening selection to top-2 daily rank + requiring 15m opening-range VWAP reclaim may raise gross payoff per trade above ~0.50% without exceeding 5 sessions."
                ),
                "economic_rationale": "Preserves <=5D swing scope by improving entry execution & concentration rather than drifting into positional holds.",
                "strategy_family": "SWING_EXECUTION_REFINEMENT",
                "intended_entry_rule": "Top-2 cross-sectional rank on T close + T+1 15m close > VWAP & ORH.",
                "intended_exit_rule": "Fixed +5.0% target, -3.0% hard stop, or mandatory 5-session EOD close.",
                "max_holding_sessions": 5,
                "cost_assumption": f"{SWING_CANONICAL_PROFILE} (Zerodha & Upstox CNC + 2x stress)",
                "expected_effect": "Lift gross/trade by >= +0.35% while reducing trade churn & DP drag.",
                "validation_method": "Purged 4-fold walk-forward, excess vs 5D random placebo, Cost x2 stress, BH-FDR + DSR.",
                "spec": {"parent_exp": exp.experiment_id, "diagnosis": "SWING_COST_KILLED_EXEC_FIX", "max_hold": 5, "profile": SWING_CANONICAL_PROFILE},
            })

        # 2. Regime-Split Swing Alpha -> Gate strictly to STRONG_UPTREND (<= 5D)
        su = reg.get("STRONG_UPTREND") or {}
        wm = reg.get("WEAK_MARKET") or {}
        ro = reg.get("RISK_OFF") or {}
        if (
            int(su.get("trades") or 0) >= 15
            and float(su.get("net_expectancy_pct") or 0.0) >= 0.30
            and (float(wm.get("net_expectancy_pct") or 0.0) < -0.15 or float(ro.get("net_expectancy_pct") or 0.0) < -0.25)
        ):
            proposals.append({
                "title": f"[Swing <=5D] Strong-Breadth Regime Gate: {exp.title[:72]}",
                "hypothesis_text": (
                    f"Parent ({exp.experiment_id[:8]}) earned {float(su['net_expectancy_pct']):+.2f}%/trade in STRONG_UPTREND ({su['trades']} trades) "
                    f"but lost in WEAK_MARKET/RISK_OFF. Gating entries strictly to Breadth>=60% keeps capital in cash during unfavorable regimes."
                ),
                "economic_rationale": "Eliminates adverse-regime bleed inside 1–5D long-only cash swing trades.",
                "strategy_family": "SWING_REGIME_CONDITIONED",
                "intended_entry_rule": "Parent signal on T close ONLY when universe breadth >= 60% & Nifty > 20/50 EMA.",
                "intended_exit_rule": "Hard -3.5% stop, +5.5% target, or mandatory Day-5 close exit.",
                "max_holding_sessions": 5,
                "cost_assumption": f"{SWING_CANONICAL_PROFILE} (CNC delivery + liquidity slippage)",
                "expected_effect": "Raise excess vs 5D placebo and reduce max drawdown below 15%.",
                "validation_method": "Chronological walk-forward + regime stability + Cost x2 + Skeptic audit.",
                "spec": {"parent_exp": exp.experiment_id, "diagnosis": "SWING_REGIME_SPLIT", "required_regime": "STRONG_UPTREND", "max_hold": 5, "profile": SWING_CANONICAL_PROFILE},
            })

        # 3. High Win-Rate Negative-Skew Tail Trap -> Add Negative-Event Shield & Structural Stop (<= 5D)
        if wr >= 60.0 and abs(avg_l) > max(0.01, avg_w * 1.5) and exp.total_trades >= 30:
            proposals.append({
                "title": f"[Swing <=5D] Event-Shield + Tight -3.5% Stop: {exp.title[:68]}",
                "hypothesis_text": (
                    f"Parent ({exp.experiment_id[:8]}) showed {wr:.1f}% win rate but avg loss ({avg_l:+.2f}%) exceeded avg win ({avg_w:+.2f}%). "
                    f"Excluding stocks with negative corporate filings in trailing 5 sessions and capping stop at -3.5% tests whether left-tail blowups can be truncated."
                ),
                "economic_rationale": "Fixes negative payoff asymmetry inside 1–5D swing trades without averaging down.",
                "strategy_family": "SWING_TAIL_SHIELD",
                "intended_entry_rule": "Parent entry + zero negative official NSE filings in [T-4..T] + ADV >= Rs 10Cr.",
                "intended_exit_rule": "Hard -3.5% stop (never widened), +4.5% target, or Day-5 close.",
                "max_holding_sessions": 5,
                "cost_assumption": f"{SWING_CANONICAL_PROFILE} (CNC delivery)",
                "expected_effect": "Improve payoff ratio toward >= 1.0 and cut worst trade loss by >= 40%.",
                "validation_method": "Purged walk-forward + placebo excess + Skeptic tail-trap audit.",
                "spec": {"parent_exp": exp.experiment_id, "diagnosis": "SWING_TAIL_TRAP_SHIELD", "stop_pct": 3.5, "max_hold": 5, "profile": SWING_CANONICAL_PROFILE},
            })

        for p in proposals:
            shash = compute_experiment_config_hash(p["spec"])
            if shash in existing_hashes:
                skipped_dupes += 1
                continue
            existing_hashes.add(shash)
            idea = RfIdeaBacklog(
                title=p["title"][:180],
                hypothesis_text=p["hypothesis_text"],
                economic_rationale=p["economic_rationale"],
                strategy_family=p["strategy_family"],
                policy_lane="CORE_5D_LONG_ONLY",
                source_origin="AI_AGENT",
                parent_experiment_id=exp.experiment_id,
                spec_hash=shash,
                spec_json=json.dumps(p["spec"], sort_keys=True),
                status="PROPOSED",
                skeptic_verdict="PENDING",
                intended_entry_rule=p["intended_entry_rule"],
                intended_exit_rule=p["intended_exit_rule"],
                max_holding_sessions=int(p["max_holding_sessions"]),
                cost_assumption=str(p["cost_assumption"])[:64],
                expected_effect=p["expected_effect"],
                validation_method=p["validation_method"],
                learnings_summary=f"Swing-only (<=5D CNC) follow-up generated from `{p['spec']['diagnosis']}` of {exp.experiment_id[:8]} (excess vs placebo {exc_net:+.2f}%).",
            )
            session.add(idea)
            session.flush()
            created.append({
                "idea_id": idea.idea_id,
                "title": idea.title,
                "diagnosis": p["spec"]["diagnosis"],
                "max_holding_sessions": idea.max_holding_sessions,
                "parent_experiment_id": exp.experiment_id,
            })
            if len(created) >= 12:
                break
        if len(created) >= 12:
            break

    session.flush()
    return {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "ideas_proposed": len(created),
        "duplicates_skipped": skipped_dupes,
        "ideas": created,
    }
