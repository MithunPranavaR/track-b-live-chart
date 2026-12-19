"""Stage 2 Creative / Book / Reel Strategy Zoo, Stage 3 Orthogonal Combinations & AI Researcher/Skeptic Loop.

Includes:
- Full honest evaluation of the user's -X% Buy / +Y% Sell Threshold & Multi-Tranche Grid strategy across 4 variants:
  V1 Plain Dip Buy (-X% / +Y%), V2a Uptrend-Only (>200 EMA), V2b Downtrend-Only (<200 EMA),
  V3 True Multi-Tranche Last-Fill Grid Ladder (measuring realized vs stuck unrealized inventory & DP drag),
  V4 Opposite Momentum Threshold (+X% breakout / -Z% breakdown)
- Classic institutional systems (Connors RSI-2 + 5EMA Exit, Compression + Delivery, Promoter Buy + Liquidity,
  52W High Momentum, Dual-Momentum Regime Rotation)
- Orthogonal Pairwise Combination Discovery with fire-day correlation pruning & incremental value audit
- Two-Role AI Research Loop: Researcher (generates evidence-driven non-duplicate child hypotheses) +
  Independent Skeptic (actively tries to break promising results & blocks promotion on any defect).
"""
from __future__ import annotations

import json
import statistics
from datetime import date
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.research_factory.backtest_engine import (
    PortfolioSimConfig,
    run_event_driven_portfolio_backtest,
    run_multi_tranche_grid_backtest,
)
from app.research_factory.cost_model import load_research_governance
from app.research_factory.data_layer import ResearchMarketPanel, SymbolSeries, load_research_market_panel
from app.research_factory.models import RfExperimentRegistry, RfFeatureRegistry, RfIdeaBacklog
from app.research_factory.registry_service import (
    compute_experiment_config_hash,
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
) -> dict[str, Any]:
    """Independent Skeptic role: actively tries to falsify & expose traps in any candidate strategy."""
    challenges: list[str] = []
    win_rate = float(metrics.get("win_rate_pct") or 0.0)
    avg_win = float(metrics.get("avg_win_pct") or 0.0)
    avg_loss = float(metrics.get("avg_loss_pct") or 0.0)
    net_exp = float(metrics.get("net_expectancy_pct") or 0.0)
    gross_exp = float(metrics.get("gross_expectancy_pct") or 0.0)
    cost2x = metrics.get("cost_2x_expectancy_pct")
    max_dd = float(metrics.get("max_drawdown_pct") or 0.0)
    worst = float(metrics.get("worst_trade_pct") or 0.0)
    n_trades = int(metrics.get("total_trades") or 0)

    if survivorship_flag == "SURVIVORSHIP_UPPER_BOUND":
        challenges.append(
            "SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lack OHLCV; "
            "dip-buying / mean-reversion results overstate true live performance."
        )
    if win_rate >= 62.0 and abs(avg_loss) > max(0.01, avg_win * 1.6):
        challenges.append(
            f"HIGH_WIN_RATE_TAIL_TRAP: {win_rate:.1f}% win rate masks negative payoff skew "
            f"(avg win {avg_win:+.2f}% vs avg loss {avg_loss:+.2f}%, worst trade {worst:+.2f}%)."
        )
    if gross_exp > 0.15 and net_exp <= 0.0:
        challenges.append(
            f"COST_ELIMINATED_GROSS_EDGE: Gross expectancy {gross_exp:+.3f}% turned {net_exp:+.3f}% net after NSE charges & slippage."
        )
    if cost2x is not None and float(cost2x) <= 0.0 and net_exp > 0.0:
        challenges.append(
            f"FRAGILE_TO_COST_STRESS: Net expectancy flips to {float(cost2x):+.3f}% when costs & slippage are doubled."
        )
    if history_years < 5.0:
        challenges.append(
            f"LIMITED_REGIME_SPAN: Discovery history is {history_years:.2f}y (< 5y); PBO & multi-week statistical power remain low."
        )
    if n_trades < 100:
        challenges.append(f"LOW_SAMPLE_SIZE: Only {n_trades} closed trades (minimum 300 IS + 100 OOS required for promotion).")
    if max_dd > 18.0:
        challenges.append(f"EXCESSIVE_DRAWDOWN: Max drawdown {max_dd:.2f}% breaches locked 18.0% ceiling.")

    grid_inv = metrics.get("grid_inventory_audit")
    if isinstance(grid_inv, dict):
        stuck = int(grid_inv.get("open_stuck_tranches_at_end") or 0)
        unr = float(grid_inv.get("ending_unrealized_pnl_inr") or 0.0)
        opp = float(grid_inv.get("opportunity_cost_vs_nifty_pct") or 0.0)
        if stuck > 0 and unr < 0:
            challenges.append(
                f"GRID_INVENTORY_TRAP: {stuck} stuck open tranches carrying Rs {unr:,.0f} unrealized loss; "
                f"opportunity cost vs Nifty 50 = {opp:+.2f}%."
            )

    failed_gates = [c["gate"] for c in (gate_eval.get("checks") or []) if not c.get("passed")]
    if gate_eval.get("all_passed") and not any("TRAP" in c or "FRAGILE" in c for c in challenges):
        verdict = "APPROVED_FOR_SHADOW_PAPER"
    elif net_exp > 0.15 and len(failed_gates) <= 3:
        verdict = "CHALLENGED_NEEDS_FURTHER_PROOF"
    else:
        verdict = "REJECTED"

    return {
        "auditor": "RF_INDEPENDENT_SKEPTIC_V1",
        "verdict": verdict,
        "global_trials_considered": total_trials,
        "failed_gates": failed_gates,
        "challenges": challenges,
    }


def _evaluate_and_persist_zoo_candidate(
    session: Session,
    *,
    mkt: ResearchMarketPanel,
    ledger: Any,
    cfg_dict: dict[str, Any],
    strategy_family: str,
    title: str,
    hypothesis_text: str,
    economic_rationale: str,
    policy_lane: str,
    broker_profile: str,
    sim_fn: Any,
    stress_fn: Any,
    plateau_fn: Any | None = None,
    source_origin: str = "LIBRARY",
    parent_experiment_id: str | None = None,
) -> dict[str, Any]:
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
            "policy_lane": existing.policy_lane,
            "deduplicated_cached": True,
            "gate_verdict": existing.gate_verdict,
            "total_trades": existing.total_trades,
            "win_rate_pct": existing.win_rate_pct,
            "avg_win_pct": existing.avg_win_pct,
            "avg_loss_pct": existing.avg_loss_pct,
            "gross_expectancy_pct": existing.gross_expectancy_pct,
            "net_expectancy_pct": existing.net_expectancy_pct,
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
    metrics = dict(base_res["metrics"])
    metrics["cost_2x_expectancy_pct"] = stress_res["metrics"]["net_expectancy_pct"]
    metrics["cost_2x_total_return_pct"] = stress_res["metrics"]["total_return_net_pct"]
    if plateau_fn is not None:
        metrics["plateau_retention"] = plateau_fn(float(metrics.get("sharpe_ratio") or 0.0))

    gate_eval = evaluate_locked_pass_gates(
        metrics,
        total_trials=ledger.total_trials_count + 1,
        settlement_mode=str(cfg_dict.get("settlement_mode") or "CNC_DELIVERY"),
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
    )
    rec = persist_experiment_run(
        session,
        config_hash=chash,
        experiment_kind="STAGE2_STRATEGY_ZOO",
        strategy_family=strategy_family,
        title=title,
        hypothesis_text=hypothesis_text,
        economic_rationale=economic_rationale,
        policy_lane=policy_lane,
        source_origin=source_origin,
        parent_experiment_id=parent_experiment_id,
        dataset_version=mkt.dataset_version,
        cost_model_version=gov.cost_model_version,
        broker_profile=broker_profile.upper(),
        settlement_mode=str(cfg_dict.get("settlement_mode") or "CNC_DELIVERY"),
        universe_mode="ACTIVE_UNION",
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
        "policy_lane": rec.policy_lane,
        "deduplicated_cached": False,
        "gate_verdict": rec.gate_verdict,
        "total_trades": rec.total_trades,
        "win_rate_pct": rec.win_rate_pct,
        "avg_win_pct": rec.avg_win_pct,
        "avg_loss_pct": rec.avg_loss_pct,
        "gross_expectancy_pct": rec.gross_expectancy_pct,
        "net_expectancy_pct": rec.net_expectancy_pct,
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


def run_strategy_zoo_suite(
    session: Session,
    *,
    broker_profile: str = "ZERODHA",
    panel: ResearchMarketPanel | None = None,
) -> dict[str, Any]:
    """Run all 10 Strategy Zoo competitors (including all 4 ±X% Threshold/Grid variants + Classic Systems)."""
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    seed_feature_registry(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    mkt = panel or load_research_market_panel(session, start_date=disc_start, end_date=disc_end)
    ind = PrecomputedIndicators(mkt)
    bp = broker_profile.upper()
    out_rows: list[dict[str, Any]] = []

    def _base_cfg(**kw: Any) -> PortfolioSimConfig:
        defaults = dict(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.20,
            max_positions=6,
            max_position_pct=0.15,
            max_sector_pct=0.40,
            broker_profile=bp,
            settlement_mode="CNC_DELIVERY",
            enforce_pit_membership=False,
            start_date=disc_start,
            end_date=disc_end,
        )
        defaults.update(kw)
        return PortfolioSimConfig(**defaults)

    # -------------------------------------------------------------------------
    # 1. ±X% THRESHOLD HARVESTER V1 (Plain Dip -5% from 20D High / +5% Target / -8% Stop / 15D Time)
    # -------------------------------------------------------------------------
    sig_dip5 = generate_feature_signals(ind, "MR_DROP_5PCT_FROM_20D_HIGH", start_date=disc_start, end_date=disc_end)
    c_v1 = _base_cfg(max_positions=10, max_position_pct=0.10, cash_reserve_pct=0.05, max_hold_sessions=15, target_pct=5.0, stop_pct=8.0)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "THRESHOLD_V1_PLAIN_5_5", "buy_drop": -5, "target": 5, "stop": -8, "hold": 15, "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="THRESHOLD_REEL_GRID",
        title=f"[Reel V1] Plain -5% Dip Buy / +5% Sell (10 slots, {bp})",
        hypothesis_text="Buy liquid stocks dropping -5% from 20D high; sell at +5% target, -8% stop, or 15D time stop.",
        economic_rationale="Tests viral/book mechanical dip-buying without trend filter to expose falling-knife tail risk honestly.",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dip5, c_v1, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dip5, PortfolioSimConfig(**{**c_v1.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 2. ±X% THRESHOLD HARVESTER V2a (Uptrend-Gated Close > 200 EMA, -8% Dip / +6% Target / -8% Stop)
    # -------------------------------------------------------------------------
    sig_dip8_up = generate_feature_signals(ind, "MR_DROP_8PCT_UPTREND", start_date=disc_start, end_date=disc_end)
    c_v2a = _base_cfg(max_positions=8, max_position_pct=0.12, cash_reserve_pct=0.10, max_hold_sessions=15, target_pct=6.0, stop_pct=8.0)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "THRESHOLD_V2A_UPTREND_8_6", "buy_drop": -8, "target": 6, "stop": -8, "hold": 15, "trend": "ABOVE_200EMA", "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="THRESHOLD_REEL_GRID",
        title=f"[Reel V2a] Uptrend-Only (>200 EMA) -8% Dip / +6% Sell ({bp})",
        hypothesis_text="Restrict -8% dip buys strictly to stocks above 200 EMA to filter structural downtrends while capturing larger rebound vs NSE costs.",
        economic_rationale="Tests whether trend gating removes falling-knife tail losses from mechanical dip harvesting.",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dip8_up, c_v2a, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dip8_up, PortfolioSimConfig(**{**c_v2a.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 3. ±X% THRESHOLD HARVESTER V2b (Downtrend-Only Ablation < 200 EMA — Proves where risk lives!)
    # -------------------------------------------------------------------------
    sig_dip8_dn: dict[date, list[tuple[str, float]]] = {}
    for sym, ser in mkt.symbols.items():
        e200 = ind.ema200[sym]
        for i in range(100, len(ser.dates)):
            td = ser.dates[i]
            if disc_start <= td <= disc_end and ser.close[i] < e200[i]:
                h20 = max(ser.high[i - 19 : i + 1])
                drop = ((ser.close[i] / h20) - 1.0) * 100.0 if h20 > 0 else 0.0
                if drop <= -8.0:
                    sig_dip8_dn.setdefault(td, []).append((sym, -drop))
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "THRESHOLD_V2B_DOWNTREND_8_6", "buy_drop": -8, "target": 6, "stop": -8, "hold": 15, "trend": "BELOW_200EMA", "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="THRESHOLD_REEL_GRID",
        title=f"[Reel V2b] Downtrend-Only (<200 EMA) -8% Dip Ablation ({bp})",
        hypothesis_text="Ablation control: test -8% dip / +6% sell strictly below 200 EMA to quantify falling-knife damage.",
        economic_rationale="Scientific control comparing uptrend vs downtrend regimes for identical threshold logic.",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dip8_dn, c_v2a, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dip8_dn, PortfolioSimConfig(**{**c_v2a.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 4. ±X% TRUE MULTI-TRANCHE GRID LADDER V3 (Last-Fill Anchored -5% / +5%, Max 3/Stock, 15 Total)
    # -------------------------------------------------------------------------
    g_cfg = _base_cfg(max_positions=15, max_position_pct=1.0 / 15.0, cash_reserve_pct=0.05, max_hold_sessions=60, allow_multiple_tranches_per_symbol=True, max_tranches_per_symbol=3)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "THRESHOLD_V3_TRUE_GRID_5_5", "buy_drop": 5.0, "sell_rise": 5.0, "anchor": "LAST_FILL", "trend": "ABOVE_200EMA", "tranches": [3, 15], "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="THRESHOLD_REEL_GRID",
        title=f"[Grid V3] Multi-Tranche Last-Fill Ladder -5%/+5% (>200 EMA, {bp})",
        hypothesis_text="True multi-tranche grid ladder buying -5% dips up to 3 tranches/stock (15 max total) & selling each tranche at +5%.",
        economic_rationale="Measures realized bounce profit vs unrealized stuck inventory & DP drag explicitly (quarantined from production).",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_multi_tranche_grid_backtest(mkt, buy_drop_pct=5.0, sell_rise_pct=5.0, anchor_mode="LAST_FILL", trend_filter="ABOVE_200EMA", max_tranches_per_symbol=3, max_total_tranches=15, max_hold_sessions=60, config=g_cfg, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_multi_tranche_grid_backtest(mkt, buy_drop_pct=5.0, sell_rise_pct=5.0, anchor_mode="LAST_FILL", trend_filter="ABOVE_200EMA", max_tranches_per_symbol=3, max_total_tranches=15, max_hold_sessions=60, config=PortfolioSimConfig(**{**g_cfg.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 5. ±X% OPPOSITE MOMENTUM THRESHOLD V4 (+5% 20D Breakout / -4% Stop / +10% Target / 15D)
    # -------------------------------------------------------------------------
    sig_brk20 = generate_feature_signals(ind, "BRK_20D_HIGH_CLOSE", start_date=disc_start, end_date=disc_end)
    c_v4 = _base_cfg(max_positions=6, max_position_pct=0.15, max_hold_sessions=15, target_pct=10.0, stop_pct=4.0)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "THRESHOLD_V4_MOMENTUM_BRK", "target": 10, "stop": -4, "hold": 15, "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="THRESHOLD_REEL_GRID",
        title=f"[Reel V4] Momentum Opposite: 20D Breakout (+10% / -4%, {bp})",
        hypothesis_text="Opposite of dip-buying: buy fresh 20D high breakouts with +10% target and -4% hard stop.",
        economic_rationale="Tests positive-skew momentum payoff asymmetry directly against dip-buying variants on identical universe.",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_brk20, c_v4, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_brk20, PortfolioSimConfig(**{**c_v4.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 6. CLASSIC CONNORS RSI(2) PULLBACK IN UPTREND (Exit Close > 5 EMA or 7D Stop)
    # -------------------------------------------------------------------------
    sig_rsi2 = generate_feature_signals(ind, "MR_RSI2_BELOW_10_UPTREND", start_date=disc_start, end_date=disc_end)
    c_rsi2 = _base_cfg(max_positions=6, max_position_pct=0.15, max_hold_sessions=7, stop_pct=6.0)
    exit_above_ema5 = lambda ser, s_idx: ser.close[s_idx] > ind.ema5[ser.symbol][s_idx]
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "CLASSIC_CONNORS_RSI2_EMA5", "rsi2_lt": 10, "ema200": True, "exit": "CLOSE_GT_EMA5", "stop": -6, "max_hold": 7, "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="CLASSIC_MEAN_REVERSION",
        title=f"[Classic] Connors RSI(2)<10 Above 200 EMA -> Exit >5 EMA ({bp})",
        hypothesis_text="Buy sharp 2-day RSI oversold stocks in structural uptrends; exit next open after close reclaims 5 EMA.",
        economic_rationale="Classic Larry Connors mean-reversion rule evaluated net of exact NSE delivery costs & T+1 settlement.",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_rsi2, c_rsi2, total_trials_for_dsr=ledger.total_trials_count + 1, exit_signal_fn=exit_above_ema5),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_rsi2, PortfolioSimConfig(**{**c_rsi2.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0}), exit_signal_fn=exit_above_ema5),
    ))

    # -------------------------------------------------------------------------
    # 7. COMPRESSION + DELIVERY ACCUMULATION (Track A #1 + Track B #1 on 15D Hold)
    # -------------------------------------------------------------------------
    sig_comp = generate_feature_signals(ind, "COMP_5D_20D_RANGE", start_date=disc_start, end_date=disc_end)
    sig_deliv = generate_feature_signals(ind, "DELIV_RATIO_1_5X", start_date=disc_start, end_date=disc_end)
    sig_comp_deliv: dict[date, list[tuple[str, float]]] = {}
    for td, clist in sig_comp.items():
        d_map = {s: sc for s, sc in (sig_deliv.get(td) or [])}
        merged = [(s, sc + d_map[s]) for s, sc in clist if s in d_map]
        if merged:
            sig_comp_deliv[td] = merged
    c_cd = _base_cfg(max_positions=6, max_position_pct=0.15, max_hold_sessions=15, target_pct=12.0, stop_pct=6.0)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "HYP_COMPRESSION_PLUS_DELIVERY_15D", "hold": 15, "target": 12, "stop": -6, "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="DELIVERY_COMPRESSION",
        title=f"[Combo] 5D/20D Compression + Delivery >=1.5x (15D Hold, {bp})",
        hypothesis_text="Hypothesis: Combining tight range compression with institutional delivery expansion over 15D overcomes 5D delivery friction.",
        economic_rationale="Unites Track A #1 raw factor and Track B H09 (t=+6.48 gross) with extended holding window (pre-registered hypothesis, not assumed!).",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_comp_deliv, c_cd, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_comp_deliv, PortfolioSimConfig(**{**c_cd.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 8. PROMOTER OPEN-MARKET BUY + LIQUIDITY + NO NEGATIVE EVENT (15D Hold)
    # -------------------------------------------------------------------------
    sig_prom = generate_feature_signals(ind, "EV_PROMOTER_OPEN_MKT_BUY", start_date=disc_start, end_date=disc_end)
    sig_prom_clean: dict[date, list[tuple[str, float]]] = {}
    for td, plist in sig_prom.items():
        kept = [(s, sc) for s, sc in plist if td not in mkt.symbols[s].negative_event_dates]
        if kept:
            sig_prom_clean[td] = kept
    c_prom = _base_cfg(max_positions=6, max_position_pct=0.15, max_hold_sessions=15, stop_pct=7.0)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "HYP_PROMOTER_BUY_15D_LIQUID", "hold": 15, "stop": -7, "min_adv": 5e7, "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="EVENT_DRIFT",
        title=f"[Event] Promoter Open-Market Buy + ADV>=5Cr (15D Hold, {bp})",
        hypothesis_text="Hypothesis: Official SAST promoter open-market purchases in liquid stocks drift positively over 15 sessions.",
        economic_rationale="Tests Track C H16 insider-flow signal with liquidity guard, zero negative-event overlap, and 15D horizon.",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_prom_clean, c_prom, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_prom_clean, PortfolioSimConfig(**{**c_prom.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 9. POST-EARNINGS DRIFT (PEAD) + VOLUME SURGE (15D Hold)
    # -------------------------------------------------------------------------
    sig_pead = generate_feature_signals(ind, "EV_PEAD_RESULTS_SURGE", start_date=disc_start, end_date=disc_end)
    c_pead = _base_cfg(max_positions=6, max_position_pct=0.15, max_hold_sessions=15, stop_pct=7.0)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "CLASSIC_PEAD_15D", "hold": 15, "stop": -7, "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="EVENT_DRIFT",
        title=f"[Event] Post-Earnings Drift (Results >=+3% & RVol>=1.8x, 15D, {bp})",
        hypothesis_text="Hypothesis: Market-implied positive quarterly earnings surprises experience 15-session institutional drift.",
        economic_rationale="Classic PEAD anomaly anchored strictly to official NSE reaction_session_date (zero lookahead).",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_pead, c_pead, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_pead, PortfolioSimConfig(**{**c_pead.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    # -------------------------------------------------------------------------
    # 10. DUAL-MOMENTUM MONTHLY ROTATION (Top 6 60D Leaders, Gated by Nifty != RISK_OFF, 20D Hold)
    # -------------------------------------------------------------------------
    sim_dates = [d for d in mkt.trading_dates if disc_start <= d <= disc_end]
    sig_dual: dict[date, list[tuple[str, float]]] = {}
    for idx_d in range(65, len(sim_dates) - 1, 20):
        td = sim_dates[idx_d]
        if mkt.nifty_regime.get(td) == "RISK_OFF":
            continue
        ranked: list[tuple[str, float]] = []
        for sym, ser in mkt.symbols.items():
            si = ser.date_to_idx.get(td)
            if si is None or si < 60 or ser.close[si - 60] <= 0:
                continue
            r60 = (ser.close[si] / ser.close[si - 60]) - 1.0
            if r60 > 0.05 and ser.close[si] > ind.ema50[sym][si]:
                ranked.append((sym, r60 * 100.0))
        ranked.sort(key=lambda x: -x[1])
        if ranked:
            sig_dual[td] = ranked[:8]
    c_dual = _base_cfg(max_positions=6, max_position_pct=0.15, cash_reserve_pct=0.10, max_hold_sessions=20, stop_pct=10.0)
    out_rows.append(_evaluate_and_persist_zoo_candidate(
        session, mkt=mkt, ledger=ledger, broker_profile=bp,
        cfg_dict={"zoo": "CLASSIC_DUAL_MOMENTUM_20D", "rebal": 20, "stop": -10, "regime_gate": "NOT_RISK_OFF", "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
        strategy_family="PORTFOLIO_ROTATION",
        title=f"[Rotation] Dual-Momentum 60D Top Leaders (20D Rebal, Regime Gate, {bp})",
        hypothesis_text="Hypothesis: Rotating monthly into top 60D trend leaders while moving to cash in RISK_OFF lowers turnover and overcomes delivery friction.",
        economic_rationale="Low-turnover portfolio rotation testing cost-efficiency vs short-term 1–5D trading.",
        policy_lane="SANDBOX_EXPERIMENTAL",
        sim_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dual, c_dual, total_trials_for_dsr=ledger.total_trials_count + 1),
        stress_fn=lambda: run_event_driven_portfolio_backtest(mkt, sig_dual, PortfolioSimConfig(**{**c_dual.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
    ))

    session.flush()
    out_rows.sort(key=lambda r: float(r.get("net_expectancy_pct") if r.get("net_expectancy_pct") is not None else -999.0), reverse=True)
    return {
        "zoo_count": len(out_rows),
        "global_total_trials": ledger.total_trials_count,
        "broker_profile": bp,
        "dataset_version": mkt.dataset_version,
        "rows": out_rows,
    }


def run_orthogonal_combination_discovery(
    session: Session,
    *,
    broker_profile: str = "ZERODHA",
    panel: ResearchMarketPanel | None = None,
) -> dict[str, Any]:
    """Stage 3: Prune correlated signals (>75% fire overlap) and test disciplined cross-family pairs."""
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    mkt = panel or load_research_market_panel(session, start_date=disc_start, end_date=disc_end)
    ind = PrecomputedIndicators(mkt)
    bp = broker_profile.upper()

    # Cross-family orthogonal pairs: (Entry Signal, Filter/Confirm Signal, Hold Days, Stop %, Target %, Rationale)
    pair_specs = [
        ("MR_RSI2_BELOW_10_UPTREND", "DELIV_RATIO_1_5X", 10, 7.0, 8.0, "Short-term oversold pullback in uptrend confirmed by institutional delivery surge."),
        ("MR_DROP_5PCT_FROM_20D_HIGH", "DELIV_STEALTH_ABSORPTION", 10, 8.0, 7.0, "Mechanical -5% dip buy filtered strictly for stealth institutional delivery absorption."),
        ("COMP_5D_20D_RANGE", "RS_NIFTY_20D_OUTPERF", 15, 6.0, 12.0, "Tight 5D/20D price coil inside a 20D Nifty relative-strength leader."),
        ("BRK_52W_HIGH_PROXIMITY", "DELIV_HIGH_ABS_65PCT", 15, 6.0, 12.0, "Near 52-week high leadership backed by >=65% absolute cash delivery."),
        ("MR_IBS_LOW_REVERSAL", "REGIME_BREADTH_STRONG_60", 5, 5.0, None, "Closing-bell IBS exhaustion buy strictly inside healthy broad-market uptrends (Core 5D)."),
        ("MOM_RET_60D_LEADER", "VOL_DRYUP_IN_UPTREND", 15, 7.0, 14.0, "60D momentum leader experiencing quiet low-volume pullback/consolidation."),
    ]

    sig_cache: dict[str, dict[date, list[tuple[str, float]]]] = {}

    def _get_sig(code: str) -> dict[date, list[tuple[str, float]]]:
        if code not in sig_cache:
            sig_cache[code] = generate_feature_signals(ind, code, start_date=disc_start, end_date=disc_end)
        return sig_cache[code]

    combo_rows: list[dict[str, Any]] = []
    for f1, f2, hold_d, stop_p, targ_p, rationale in pair_specs:
        s1 = _get_sig(f1)
        s2 = _get_sig(f2)
        # Measure fire-day overlap Jaccard similarity (redundancy check!)
        keys1 = {(td, sym) for td, lst in s1.items() for sym, _ in lst}
        keys2 = {(td, sym) for td, lst in s2.items() for sym, _ in lst}
        inter = keys1 & keys2
        union = keys1 | keys2
        jaccard = round(len(inter) / max(1, len(union)), 4)

        if jaccard > 0.75:
            combo_rows.append({
                "pair": f"{f1} + {f2}",
                "status": "SKIPPED_REDUNDANT",
                "overlap_jaccard": jaccard,
                "note": "Fire-day overlap > 75% (redundant signals).",
            })
            continue

        merged_sigs: dict[date, list[tuple[str, float]]] = {}
        for td, lst1 in s1.items():
            m2 = {sym: sc for sym, sc in (s2.get(td) or [])}
            both = [(sym, sc + m2[sym]) for sym, sc in lst1 if sym in m2]
            if both:
                merged_sigs[td] = both

        cfg = PortfolioSimConfig(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.20,
            max_positions=6,
            max_position_pct=0.15,
            max_hold_sessions=hold_d,
            stop_pct=stop_p,
            target_pct=targ_p,
            broker_profile=bp,
            settlement_mode="CNC_DELIVERY",
            enforce_pit_membership=False,
            start_date=disc_start,
            end_date=disc_end,
        )
        res = _evaluate_and_persist_zoo_candidate(
            session, mkt=mkt, ledger=ledger, broker_profile=bp,
            cfg_dict={"combo_pair": [f1, f2], "hold": hold_d, "stop": stop_p, "target": targ_p, "bp": bp, "cost_v": gov.cost_model_version, "data_v": mkt.dataset_version, "w": [disc_start.isoformat(), disc_end.isoformat()]},
            strategy_family="ORTHOGONAL_PAIR_COMBO",
            title=f"[Pair] {f1} + {f2} ({hold_d}D, {bp})",
            hypothesis_text=rationale,
            economic_rationale=f"Cross-family combination (fire-day Jaccard overlap = {jaccard:.3f} <= 0.75 redundancy ceiling).",
            policy_lane="CORE_5D_LONG_ONLY" if hold_d <= 5 else "SANDBOX_EXPERIMENTAL",
            sim_fn=lambda ms=merged_sigs, c=cfg: run_event_driven_portfolio_backtest(mkt, ms, c, total_trials_for_dsr=ledger.total_trials_count + 1),
            stress_fn=lambda ms=merged_sigs, c=cfg: run_event_driven_portfolio_backtest(mkt, ms, PortfolioSimConfig(**{**c.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})),
        )
        res["overlap_jaccard"] = jaccard
        res["pair"] = f"{f1} + {f2}"
        # Mark experiment_kind cleanly if newly inserted
        er = session.get(RfExperimentRegistry, res["experiment_id"])
        if er is not None and er.experiment_kind == "STAGE2_STRATEGY_ZOO":
            er.experiment_kind = "STAGE3_COMBINATION"
        combo_rows.append(res)

    session.flush()
    return {
        "combinations_tested": len(combo_rows),
        "global_total_trials": ledger.total_trials_count,
        "rows": combo_rows,
    }


def run_ai_researcher_idea_generator(session: Session) -> dict[str, Any]:
    """AI Researcher Role: Reads permanent experiment registry (NEVER sealed holdout), diagnoses failures,
    checks for duplicates via spec_hash, and proposes evidence-backed non-duplicate follow-up ideas."""
    exps = session.scalars(
        select(RfExperimentRegistry)
        .where(RfExperimentRegistry.experiment_kind.in_(["STAGE1_SINGLE_SIGNAL", "STAGE2_STRATEGY_ZOO", "STAGE3_COMBINATION"]))
        .order_by(desc(RfExperimentRegistry.created_at))
        .limit(120)
    ).all()
    existing_hashes = {
        h for h in session.scalars(select(RfIdeaBacklog.spec_hash)).all()
    }
    created: list[dict[str, Any]] = []
    skipped_dupes = 0

    for exp in exps:
        gross = float(exp.gross_expectancy_pct or 0.0)
        net = float(exp.net_expectancy_pct or 0.0)
        wr = float(exp.win_rate_pct or 0.0)
        avg_w = float(exp.avg_win_pct or 0.0)
        avg_l = float(exp.avg_loss_pct or 0.0)
        reg = json.loads(exp.regime_breakdown_json or "{}")

        proposals: list[tuple[str, str, str, str, dict[str, Any]]] = []

        # Diagnosis 1: Cost-Killed Gross Signal -> propose longer holding horizon or lower-turnover variant
        if gross >= 0.25 and net <= 0.10 and exp.total_trades >= 40:
            proposals.append((
                f"Extend Horizon / Cut Turnover: {exp.title[:80]}",
                f"Parent experiment ({exp.experiment_id[:8]}) showed +{gross:.2f}% gross expectancy reduced to {net:+.2f}% net by NSE delivery costs. Testing 20D hold & stricter top-3 rank buffer should expand payoff vs fixed ~0.40% cost.",
                "Cost-kill diagnosis from persistent registry: fixed NSE statutory/DP friction scales per trade, not per day.",
                "COST_OPTIMIZED_FOLLOWUP",
                {"parent_exp": exp.experiment_id, "diagnosis": "COST_KILLED", "proposed_hold": 20, "broker": "ZERODHA"},
            ))

        # Diagnosis 2: Regime-Split Alpha -> works in STRONG_UPTREND but loses in WEAK_MARKET/RISK_OFF
        su = reg.get("STRONG_UPTREND") or {}
        wm = reg.get("WEAK_MARKET") or {}
        ro = reg.get("RISK_OFF") or {}
        if (
            int(su.get("trades") or 0) >= 15
            and float(su.get("net_expectancy_pct") or 0.0) >= 0.35
            and (float(wm.get("net_expectancy_pct") or 0.0) < -0.15 or float(ro.get("net_expectancy_pct") or 0.0) < -0.25)
        ):
            proposals.append((
                f"Regime-Gate (Breadth>=60%): {exp.title[:80]}",
                f"Parent ({exp.experiment_id[:8]}) earned {float(su['net_expectancy_pct']):+.2f}%/trade in STRONG_UPTREND ({su['trades']} trades) but bled in WEAK/RISK_OFF. Gating entries strictly to STRONG_UPTREND tests regime-conditioned expectancy.",
                "Regime-split failure diagnosis from persistent experiment ledger.",
                "REGIME_GATED_FOLLOWUP",
                {"parent_exp": exp.experiment_id, "diagnosis": "REGIME_SPLIT", "required_regime": "STRONG_UPTREND"},
            ))

        # Diagnosis 3: High Win-Rate Tail-Loss Trap -> add No-Negative-Event Shield + Tighter Stop / Trend Filter
        if wr >= 60.0 and abs(avg_l) > max(0.01, avg_w * 1.5) and exp.total_trades >= 30:
            proposals.append((
                f"Tail-Risk Shield (No-Neg-Event + Hard Stop): {exp.title[:70]}",
                f"Parent ({exp.experiment_id[:8]}) had {wr:.1f}% win rate but avg loss {avg_l:+.2f}% dwarfed avg win {avg_w:+.2f}%. Adding 5D negative-corporate-event exclusion + tighter 5% stop tests tail truncation.",
                "Payoff-asymmetry diagnosis: high win % is unprofitable unless left-tail blowups are truncated.",
                "TAIL_SHIELD_FOLLOWUP",
                {"parent_exp": exp.experiment_id, "diagnosis": "TAIL_TRAP", "exclude_neg_events": True, "stop_pct": 5.0},
            ))

        for title, hyp, rat, fam, spec_d in proposals:
            shash = compute_experiment_config_hash(spec_d)
            if shash in existing_hashes:
                skipped_dupes += 1
                continue
            existing_hashes.add(shash)
            idea = RfIdeaBacklog(
                title=title[:180],
                hypothesis_text=hyp,
                economic_rationale=rat,
                strategy_family=fam,
                policy_lane="SANDBOX_EXPERIMENTAL",
                source_origin="AI_AGENT",
                parent_experiment_id=exp.experiment_id,
                spec_hash=shash,
                spec_json=json.dumps(spec_d, sort_keys=True),
                status="PROPOSED",
                skeptic_verdict="PENDING",
                learnings_summary=f"Auto-generated from diagnosis `{spec_d['diagnosis']}` of experiment {exp.experiment_id[:8]}.",
            )
            session.add(idea)
            session.flush()
            created.append({
                "idea_id": idea.idea_id,
                "title": idea.title,
                "diagnosis": spec_d["diagnosis"],
                "parent_experiment_id": exp.experiment_id,
            })
            if len(created) >= 12:
                break
        if len(created) >= 12:
            break

    session.flush()
    return {
        "ideas_proposed": len(created),
        "duplicates_skipped": skipped_dupes,
        "ideas": created,
    }
