"""Append-Only Experiment Registry, Historical Trial Backfill, Config Hashing & Strict Gate Evaluator."""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.pattern_event_intel.models import ChartPatternOutcome, StockEventSignature
from app.quant_research.models import (
    PitIntradayExecutionRun,
    QuantExperimentRun,
    QuantHypothesisRegistry,
    TrackESwingExperiment,
)
from app.quant_research.stats_math import deflated_sharpe_ratio_prob
from app.research_factory.cost_model import SWING_CANONICAL_PROFILE, load_research_governance
from app.research_factory.models import (
    RfExperimentEquity,
    RfExperimentRegistry,
    RfExperimentTrade,
    RfGlobalLedger,
)


def get_current_git_commit() -> str:
    try:
        repo_root = Path(__file__).resolve().parents[3]
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_root),
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return out.decode("utf-8").strip() or "unknown"
    except Exception:
        return "unknown"


def compute_experiment_config_hash(config_payload: dict[str, Any]) -> str:
    """Deterministic SHA-256 fingerprint over signals, params, universe, dates, cost version, data & code version."""
    canonical = json.dumps(config_payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def ensure_global_ledger_and_backfill_trials(session: Session) -> RfGlobalLedger:
    """Ensure singleton RfGlobalLedger exists and idempotently backfills ALL prior historical trials.

    Backfills (Pre-Build Fix #5):
    - Tracks A–D Quant Research Lab (`quant_experiment_runs` × `total_hypotheses_tested`, plus decile rows)
    - Track D 15m Intraday ORB Parity runs (`pit_intraday_execution_runs`)
    - Track E Multi-Day Swing experiments (`track_e_swing_experiments`)
    - Pattern Intelligence P2 Learning Gate (`72 × 4 = 288` pattern × TF evaluations)
    - Event Intelligence Signature Families (`stock_event_signatures` distinct canonical keys)
    """
    gov = load_research_governance()
    sh = gov.sealed_holdout
    ledger = session.get(RfGlobalLedger, "PRIMARY")

    # Inspect real PostgreSQL prior trial counts
    q_runs = session.scalars(select(QuantExperimentRun)).all()
    q_trials = sum(int(r.total_hypotheses_tested or 0) for r in q_runs)
    if q_trials == 0:
        q_trials = int(session.scalar(select(func.sum(QuantHypothesisRegistry.times_tested))) or 0)
    orb_runs = int(session.scalar(select(func.count(PitIntradayExecutionRun.run_id))) or 0)
    track_e_runs = int(session.scalar(select(func.count(TrackESwingExperiment.experiment_id))) or 0)
    pat_outcomes_cnt = int(session.scalar(select(func.count(ChartPatternOutcome.id))) or 0)
    # P2 evaluated all 72 catalog patterns x 4 timeframes = 288 hypotheses when pattern outcomes exist
    pat_p2_trials = 288 if pat_outcomes_cnt > 0 else 0
    ev_sig_families = int(
        session.scalar(select(func.count(func.distinct(StockEventSignature.canonical_event_key)))) or 0
    )

    backfill_map = {
        "tracks_a_to_d_quant_lab_hypotheses": q_trials,
        "track_d_15m_orb_parity_runs": orb_runs,
        "track_e_multiday_swing_runs": track_e_runs,
        "pattern_intel_p2_72x4_gate_trials": pat_p2_trials,
        "event_intel_v32_signature_families": ev_sig_families,
    }
    backfilled_total = sum(backfill_map.values())

    if ledger is None:
        ledger = RfGlobalLedger(
            ledger_id="PRIMARY",
            gate_version=str(gov.locked_gates["gate_version"]),
            cost_model_version=gov.cost_model_version,
            gates_json=json.dumps(gov.locked_gates, sort_keys=True),
            discovery_start_date=date.fromisoformat(str(sh["discovery_start_date"])),
            discovery_end_date=date.fromisoformat(str(sh["discovery_end_date"])),
            sealed_holdout_start=date.fromisoformat(str(sh["sealed_holdout_start_date"])),
            sealed_holdout_end=date.fromisoformat(str(sh["sealed_holdout_end_date"])),
            sealed_holdout_used_count=0,
            sealed_holdout_voided=False,
            backfilled_historical_trials=backfilled_total,
            total_trials_count=backfilled_total,
            backfill_summary_json=json.dumps(backfill_map, sort_keys=True),
        )
        session.add(ledger)
        session.flush()
    else:
        # If prior runs grew since initial seed, adjust monotonically upward (never decrease!)
        if backfilled_total > ledger.backfilled_historical_trials:
            delta = backfilled_total - ledger.backfilled_historical_trials
            ledger.backfilled_historical_trials = backfilled_total
            ledger.total_trials_count = max(ledger.total_trials_count + delta, backfilled_total)
            ledger.backfill_summary_json = json.dumps(backfill_map, sort_keys=True)
            session.flush()

    # Idempotently insert auditable summary rows into rf_experiment_registry for backfilled tracks
    backfill_entries = [
        (
            "BACKFILL_TRACKS_AD_DECILE_LAB",
            "TRACK_A_D_DECILE_HYPOTHESES",
            f"Backfilled Tracks A–D Quant Lab ({len(q_runs)} runs × 22 hypotheses = {q_trials} trials)",
            "Prior pre-registered 22-factor stock-day decile & PIT studies (0/22 cleared net-of-cost validation).",
            q_trials,
            "CORE_5D_LONG_ONLY",
        ),
        (
            "BACKFILL_TRACK_D_15M_ORB",
            "TRACK_D_INTRADAY_ORB",
            f"Backfilled Track D Genuine 15m ORB/VWAP Parity ({orb_runs} run)",
            "Genuine 15m intraday ORB execution returned -0.1888% net/trade vs +0.2964% daily approx (48.52 bps bias).",
            orb_runs,
            "CORE_5D_LONG_ONLY",
        ),
        (
            "BACKFILL_TRACK_E_SWING",
            "TRACK_E_1_5D_SWING",
            f"Backfilled Track E Multi-Day 1–5D Swing Portfolio Validation ({track_e_runs} runs)",
            "Multi-day 1–5 session capital-constrained portfolio runs across coverage tiers & cost scenarios.",
            track_e_runs,
            "CORE_5D_LONG_ONLY",
        ),
        (
            "BACKFILL_PATTERN_P2_288",
            "PATTERN_INTELLIGENCE_72X4",
            f"Backfilled Pattern Intelligence P2 Learning Gate ({pat_p2_trials} pattern×TF trials)",
            "72 zero-ATR chart patterns × 4 timeframes evaluated on zero-lookahead trade outcomes (0/288 passed OOS BH-FDR).",
            pat_p2_trials,
            "CORE_5D_LONG_ONLY",
        ),
        (
            "BACKFILL_EVENT_INTEL_SIGS",
            "EVENT_INTELLIGENCE_SIGNATURES",
            f"Backfilled Event Intelligence v3.2 Signatures ({ev_sig_families} canonical event families)",
            "107k+ canonical NSE official events across 13 groups; 0 validated after strict TSR + chronological OOS correction.",
            ev_sig_families,
            "CORE_5D_LONG_ONLY",
        ),
    ]
    for code_key, fam, title, hyp, n_trials, lane in backfill_entries:
        if n_trials <= 0:
            continue
        chash = compute_experiment_config_hash({"backfill_key": code_key, "version": "1.0"})
        exists = session.scalar(select(RfExperimentRegistry.experiment_id).where(RfExperimentRegistry.config_hash == chash))
        if exists is None:
            session.add(
                RfExperimentRegistry(
                    config_hash=chash,
                    experiment_kind="BACKFILLED_HISTORICAL",
                    strategy_family=fam,
                    title=title,
                    hypothesis_text=hyp,
                    economic_rationale="Historical trial accounting backfill so global DSR & BH-FDR remain mathematically honest.",
                    policy_lane=lane,
                    source_origin="BACKFILLED_HISTORICAL",
                    trial_number=n_trials,
                    trials_in_batch=n_trials,
                    dataset_version="HISTORICAL_PRE_V22",
                    code_version="9b9a922",
                    cost_model_version=gov.cost_model_version,
                    broker_profile="UPSTOX",
                    settlement_mode="CNC_DELIVERY",
                    universe_mode="CORE_10_INDICES",
                    survivorship_flag="PIT_ENFORCED",
                    status="COMPLETED",
                    gate_verdict="BACKFILLED_HISTORICAL",
                    config_json=json.dumps({"backfill_key": code_key, "trials_counted": n_trials}),
                    metrics_json=json.dumps({"backfilled_trials": n_trials}),
                    result_hash=chash[:16],
                )
            )
    session.flush()
    return ledger


class DuplicateExperimentError(ValueError):
    """Raised when attempting to re-execute an already-persisted config_hash."""

    def __init__(self, config_hash: str, existing_experiment_id: str) -> None:
        super().__init__(f"Experiment config_hash {config_hash[:16]} already exists ({existing_experiment_id}).")
        self.config_hash = config_hash
        self.existing_experiment_id = existing_experiment_id


class SealedHoldoutViolationError(PermissionError):
    """Raised when an exploratory run attempts to touch the sealed historical holdout window."""


def enforce_sealed_holdout_guard(
    ledger: RfGlobalLedger,
    *,
    end_date: date,
    allow_sealed_holdout: bool = False,
) -> bool:
    """Prevent exploratory research from peeking into the sealed holdout window (`>= sealed_holdout_start`)."""
    touches_holdout = end_date >= ledger.sealed_holdout_start
    if touches_holdout and not allow_sealed_holdout:
        raise SealedHoldoutViolationError(
            f"BLOCKED: Requested end_date {end_date.isoformat()} overlaps the sealed historical holdout "
            f"({ledger.sealed_holdout_start.isoformat()} to {ledger.sealed_holdout_end.isoformat()}). "
            f"Exploratory discovery runs must end on or before {ledger.discovery_end_date.isoformat()}."
        )
    if touches_holdout and allow_sealed_holdout and ledger.sealed_holdout_used_count >= 1:
        ledger.sealed_holdout_voided = True
    return touches_holdout


def evaluate_locked_pass_gates(
    metrics: dict[str, Any],
    *,
    total_trials: int,
    settlement_mode: str = "CNC_DELIVERY",
    history_years: float = 3.1,
) -> dict[str, Any]:
    """Evaluate an experiment strictly against the single locked gate set `RF_GATES_V1_STRICT`."""
    gov = load_research_governance()
    g = gov.locked_gates

    is_trades = int(metrics.get("trades_is") or metrics.get("total_trades") or 0)
    oos_trades = int(metrics.get("trades_oos") or 0)
    net_exp = float(metrics.get("net_expectancy_pct") or 0.0)
    gross_exp = float(metrics.get("gross_expectancy_pct") or 0.0)
    pf = float(metrics.get("net_profit_factor") or 0.0)
    oos_ratio = metrics.get("oos_to_is_ratio")
    pos_years_pct = float(metrics.get("positive_years_pct") or 0.0)
    pos_wf_pct = float(metrics.get("positive_wf_folds_pct") or 0.0)
    cost2x_exp = metrics.get("cost_2x_expectancy_pct")
    plateau = metrics.get("plateau_retention")
    max_dd = float(metrics.get("max_drawdown_pct") or 100.0)
    nw_t = float(metrics.get("newey_west_t") or 0.0)
    bh_q = metrics.get("bh_fdr_q")
    dsr = metrics.get("dsr_prob")
    pbo = metrics.get("pbo_prob")

    min_exp = (
        float(g["min_net_expectancy_pct_delivery"])
        if settlement_mode == "CNC_DELIVERY"
        else float(g["min_net_expectancy_pct_intraday"])
    )

    checks: list[dict[str, Any]] = [
        {
            "gate": "MIN_TRADE_COUNT",
            "requirement": f"IS >= {g['min_trades_is']} & OOS >= {g['min_trades_oos']}",
            "observed": f"IS={is_trades}, OOS={oos_trades}",
            "passed": is_trades >= int(g["min_trades_is"]) and oos_trades >= int(g["min_trades_oos"]),
        },
        {
            "gate": "NET_EXPECTANCY",
            "requirement": f">= +{min_exp:.2f}% / trade after costs",
            "observed": f"{net_exp:+.3f}%",
            "passed": net_exp >= min_exp,
        },
        {
            "gate": "NET_PROFIT_FACTOR",
            "requirement": f">= {g['min_net_profit_factor']}",
            "observed": f"{pf:.2f}",
            "passed": pf >= float(g["min_net_profit_factor"]),
        },
        {
            "gate": "OOS_TO_IS_STABILITY",
            "requirement": f"OOS/IS >= {g['min_oos_to_is_ratio']:.2f} (no sign flip)",
            "observed": f"{oos_ratio:.2f}" if oos_ratio is not None else "N/A",
            "passed": oos_ratio is not None and float(oos_ratio) >= float(g["min_oos_to_is_ratio"]),
        },
        {
            "gate": "CALENDAR_AND_WF_CONSISTENCY",
            "requirement": f">= {g['min_positive_calendar_years_pct']:.0f}% years & >= {g['min_positive_wf_folds_pct']:.0f}% WF folds",
            "observed": f"Years={pos_years_pct:.0f}%, WF={pos_wf_pct:.0f}%",
            "passed": (
                pos_years_pct >= float(g["min_positive_calendar_years_pct"])
                and pos_wf_pct >= float(g["min_positive_wf_folds_pct"])
            ),
        },
        {
            "gate": "COST_AND_SLIPPAGE_2X_STRESS",
            "requirement": "Net expectancy > 0% at 2x costs & 2x slippage",
            "observed": f"{float(cost2x_exp):+.3f}%" if cost2x_exp is not None else "NOT_RUN",
            "passed": cost2x_exp is not None and float(cost2x_exp) > 0.0,
        },
        {
            "gate": "PARAMETER_PLATEAU",
            "requirement": f"Neighbours +/-20% retain >= {g['min_plateau_retention']:.0%} peak Sharpe",
            "observed": f"{float(plateau):.0%}" if plateau is not None else "NOT_RUN",
            "passed": plateau is not None and float(plateau) >= float(g["min_plateau_retention"]),
        },
        {
            "gate": "MAX_DRAWDOWN",
            "requirement": f"<= {g['max_drawdown_pct']:.1f}%",
            "observed": f"{max_dd:.2f}%",
            "passed": max_dd <= float(g["max_drawdown_pct"]),
        },
        {
            "gate": "MULTIPLE_TESTING_T_AND_FDR",
            "requirement": f"NW t >= {g['min_newey_west_t']:.1f} & BH-FDR q <= {g['max_bh_fdr_q']:.2f} (N_trials={total_trials})",
            "observed": f"t={nw_t:.2f}, q={bh_q if bh_q is not None else 'N/A'}",
            "passed": nw_t >= float(g["min_newey_west_t"]) and (bh_q is not None and float(bh_q) <= float(g["max_bh_fdr_q"])),
        },
        {
            "gate": "DEFLATED_SHARPE_RATIO",
            "requirement": f"DSR >= {g['min_dsr']:.2f} (N_trials={total_trials})",
            "observed": f"{float(dsr):.3f}" if dsr is not None else "N/A",
            "passed": dsr is not None and float(dsr) >= float(g["min_dsr"]),
        },
        {
            "gate": "PBO_LIMIT",
            "requirement": f"PBO <= {g['max_pbo']:.2f} (note: noisy when < {g['pbo_min_years_for_reliability']:.0f}y)",
            "observed": f"{float(pbo):.3f}" if pbo is not None else "LOW_POWER_3Y",
            "passed": pbo is not None and float(pbo) <= float(g["max_pbo"]),
        },
    ]

    passed_count = sum(1 for c in checks if c["passed"])
    all_passed = passed_count == len(checks)
    if all_passed:
        verdict = "PASS_ALL_GATES"
    elif gross_exp > 0.15 and net_exp <= 0.0:
        verdict = "REJECTED_KILLED_BY_COSTS"
    elif net_exp > 0.0 and not all_passed:
        verdict = "REJECTED_OVERFIT_OR_FRAGILE"
    else:
        verdict = "REJECTED_NO_EDGE"

    warnings: list[str] = []
    if history_years < float(g["pbo_min_years_for_reliability"]):
        warnings.append(
            f"Data span is {history_years:.2f}y (< {g['pbo_min_years_for_reliability']:.0f}y): PBO & multi-week statistical power are limited."
        )
    return {
        "gate_version": g["gate_version"],
        "verdict": verdict,
        "passed_gates": passed_count,
        "total_gates": len(checks),
        "all_passed": all_passed,
        "checks": checks,
        "warnings": warnings,
    }


def persist_experiment_run(
    session: Session,
    *,
    config_hash: str,
    experiment_kind: str,
    strategy_family: str,
    title: str,
    hypothesis_text: str,
    economic_rationale: str,
    policy_lane: str,
    source_origin: str,
    dataset_version: str,
    cost_model_version: str,
    broker_profile: str,
    settlement_mode: str,
    universe_mode: str,
    survivorship_flag: str,
    start_date: date | None,
    end_date: date | None,
    uses_sealed_holdout: bool,
    config_dict: dict[str, Any],
    metrics: dict[str, Any],
    cost_decomposition: dict[str, Any],
    regime_breakdown: dict[str, Any],
    gate_eval: dict[str, Any],
    skeptic_audit: dict[str, Any],
    trades: list[dict[str, Any]] | None = None,
    equity_curve: list[dict[str, Any]] | None = None,
    parent_experiment_id: str | None = None,
    trials_in_batch: int = 1,
    override_verdict: str | None = None,
    scope_category: str = "SWING_1_TO_5D",
    execution_profile: str = SWING_CANONICAL_PROFILE,
    holding_horizon_days: int | None = None,
    excess_vs_placebo_gross_pct: float | None = None,
    excess_vs_placebo_net_pct: float | None = None,
    pit_qualification: str | None = None,
    random_seed: int | None = None,
    placebo_matched_net_pct: float | None = None,
    placebo_z_score: float | None = None,
    entry_spec: dict[str, Any] | None = None,
    exit_spec: dict[str, Any] | None = None,
    loss_attribution: dict[str, Any] | None = None,
) -> RfExperimentRegistry:
    """Append-only insert of an experiment, incrementing the global trial counter atomically."""
    existing = session.scalar(select(RfExperimentRegistry).where(RfExperimentRegistry.config_hash == config_hash))
    if existing is not None:
        raise DuplicateExperimentError(config_hash, existing.experiment_id)

    ledger = ensure_global_ledger_and_backfill_trials(session)
    if experiment_kind != "STAGE0_SANITY":
        ledger.total_trials_count += max(1, int(trials_in_batch))
    if uses_sealed_holdout:
        ledger.sealed_holdout_used_count += 1
        if ledger.sealed_holdout_used_count > 1:
            ledger.sealed_holdout_voided = True

    res_blob = json.dumps(metrics, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    result_hash = hashlib.sha256(res_blob).hexdigest()[:16]

    rec = RfExperimentRegistry(
        config_hash=config_hash,
        experiment_kind=experiment_kind,
        strategy_family=strategy_family,
        title=title[:180],
        hypothesis_text=hypothesis_text,
        economic_rationale=economic_rationale,
        policy_lane=policy_lane,
        scope_category=scope_category,
        execution_profile=execution_profile,
        holding_horizon_days=holding_horizon_days,
        source_origin=source_origin,
        parent_experiment_id=parent_experiment_id,
        trial_number=ledger.total_trials_count,
        trials_in_batch=trials_in_batch,
        dataset_version=dataset_version,
        code_version=get_current_git_commit(),
        cost_model_version=cost_model_version,
        broker_profile=broker_profile,
        settlement_mode=settlement_mode,
        universe_mode=universe_mode,
        survivorship_flag=survivorship_flag,
        pit_qualification=pit_qualification or survivorship_flag,
        random_seed=random_seed,
        placebo_matched_net_pct=placebo_matched_net_pct,
        placebo_z_score=placebo_z_score,
        start_date=start_date,
        end_date=end_date,
        uses_sealed_holdout=uses_sealed_holdout,
        status="COMPLETED",
        gate_verdict=override_verdict or gate_eval["verdict"],
        total_trades=int(metrics.get("total_trades") or 0),
        win_rate_pct=metrics.get("win_rate_pct"),
        avg_win_pct=metrics.get("avg_win_pct"),
        avg_loss_pct=metrics.get("avg_loss_pct"),
        gross_expectancy_pct=metrics.get("gross_expectancy_pct"),
        net_expectancy_pct=metrics.get("net_expectancy_pct"),
        excess_vs_placebo_gross_pct=excess_vs_placebo_gross_pct if excess_vs_placebo_gross_pct is not None else metrics.get("excess_vs_placebo_gross_pct"),
        excess_vs_placebo_net_pct=excess_vs_placebo_net_pct if excess_vs_placebo_net_pct is not None else metrics.get("excess_vs_placebo_net_pct"),
        net_profit_factor=metrics.get("net_profit_factor"),
        total_return_gross_pct=metrics.get("total_return_gross_pct"),
        total_return_net_pct=metrics.get("total_return_net_pct"),
        total_cost_drag_pct=metrics.get("total_cost_drag_pct"),
        max_drawdown_pct=metrics.get("max_drawdown_pct"),
        worst_trade_pct=metrics.get("worst_trade_pct"),
        sharpe_ratio=metrics.get("sharpe_ratio"),
        sortino_ratio=metrics.get("sortino_ratio"),
        newey_west_t=metrics.get("newey_west_t"),
        newey_west_p=metrics.get("newey_west_p"),
        bh_fdr_q=metrics.get("bh_fdr_q"),
        dsr_prob=metrics.get("dsr_prob"),
        pbo_prob=metrics.get("pbo_prob"),
        cost_2x_expectancy_pct=metrics.get("cost_2x_expectancy_pct"),
        oos_to_is_ratio=metrics.get("oos_to_is_ratio"),
        positive_years_pct=metrics.get("positive_years_pct"),
        plateau_retention=metrics.get("plateau_retention"),
        config_json=json.dumps(config_dict, sort_keys=True, default=str),
        metrics_json=json.dumps(metrics, default=str),
        cost_decomposition_json=json.dumps(cost_decomposition, default=str),
        regime_breakdown_json=json.dumps(regime_breakdown, default=str),
        gate_checks_json=json.dumps(gate_eval.get("checks") or [], default=str),
        skeptic_audit_json=json.dumps(skeptic_audit, default=str),
        entry_spec_json=json.dumps(entry_spec or {}, sort_keys=True, default=str),
        exit_spec_json=json.dumps(exit_spec or {}, sort_keys=True, default=str),
        loss_attribution_json=json.dumps(loss_attribution or {}, sort_keys=True, default=str),
        result_hash=result_hash,
    )
    session.add(rec)
    session.flush()

    if trades:
        for t in trades[:2000]:  # cap persisted per-trade detail for DB ergonomics while full metrics use 100% of trades
            session.add(
                RfExperimentTrade(
                    experiment_id=rec.experiment_id,
                    symbol=str(t["symbol"]),
                    sector_bucket=str(t.get("sector_bucket") or "UNCLASSIFIED"),
                    liquidity_bucket=str(t.get("liquidity_bucket") or "MID_CAP"),
                    signal_date=t["signal_date"],
                    entry_date=t["entry_date"],
                    exit_date=t["exit_date"],
                    entry_price_raw=float(t["entry_price_raw"]),
                    entry_price_fill=float(t["entry_price_fill"]),
                    exit_price_raw=float(t["exit_price_raw"]),
                    exit_price_fill=float(t["exit_price_fill"]),
                    quantity=int(t["quantity"]),
                    holding_sessions=int(t["holding_sessions"]),
                    exit_reason=str(t["exit_reason"]),
                    gross_pnl_inr=float(t["gross_pnl_inr"]),
                    total_cost_inr=float(t["total_cost_inr"]),
                    net_pnl_inr=float(t["net_pnl_inr"]),
                    gross_ret_pct=float(t["gross_ret_pct"]),
                    net_ret_pct=float(t["net_ret_pct"]),
                    regime_at_entry=str(t.get("regime_at_entry") or "UNKNOWN"),
                    cost_breakdown_json=json.dumps(t.get("cost_breakdown") or {}),
                )
            )

    if equity_curve:
        for pt in equity_curve:
            session.add(
                RfExperimentEquity(
                    experiment_id=rec.experiment_id,
                    trade_date=pt["trade_date"],
                    equity_inr=float(pt["equity_inr"]),
                    cash_inr=float(pt["cash_inr"]),
                    unsettled_cash_inr=float(pt.get("unsettled_cash_inr") or 0.0),
                    deployed_inr=float(pt["deployed_inr"]),
                    open_positions=int(pt["open_positions"]),
                    realized_pnl_cum_inr=float(pt.get("realized_pnl_cum_inr") or 0.0),
                    unrealized_pnl_inr=float(pt.get("unrealized_pnl_inr") or 0.0),
                    drawdown_pct=float(pt["drawdown_pct"]),
                    benchmark_equity_inr=float(pt["benchmark_equity_inr"]),
                )
            )
    session.flush()
    return rec


def reclassify_all_existing_trials(session: Session) -> dict[str, Any]:
    """Audit and transparently classify ALL existing trials in `rf_experiment_registry` without deleting or rewriting results.

    Categories:
    - SWING_1_TO_5D: 1–5 session CNC cash-equity swing research & Stage 0 sanity & core Tracks A–E 1–5D backfills
    - EXPERIMENTAL_GRID_SWING: quarantined 1–5 session grid / percentage-threshold experiments
    - POSITIONAL_OUT_OF_SCOPE: prior 10D, 15D, 20D, 60D holding-period experiments (quarantined off active swing leaderboard)
    - INTRADAY_OUT_OF_SCOPE: Track D same-day ORB parity backfill or MIS runs
    - FEATURE_LOOKBACK_ONLY: pure predictor diagnostics without holding simulation
    - UNCLASSIFIED_REQUIRES_REVIEW: fallback
    """
    rows = session.scalars(select(RfExperimentRegistry).order_by(RfExperimentRegistry.created_at.asc())).all()
    counts_by_cat: dict[str, int] = {}
    trials_by_cat: dict[str, int] = {}
    details: list[dict[str, Any]] = []

    for r in rows:
        cfg = json.loads(r.config_json or "{}")
        hold_d = (
            cfg.get("hold_sessions")
            or cfg.get("max_hold_sessions")
            or cfg.get("hold")
            or cfg.get("max_hold")
            or cfg.get("rebal")
            or r.holding_horizon_days
        )
        if hold_d is None and "60" in str(r.title) and "Grid" in str(r.title):
            hold_d = 60
        if hold_d is None and r.experiment_kind == "STAGE0_SANITY":
            hold_d = 5

        try:
            hold_int = int(hold_d) if hold_d is not None else None
        except Exception:
            hold_int = None

        if r.experiment_kind == "BACKFILLED_HISTORICAL":
            bkey = str(cfg.get("backfill_key") or "")
            if "ORB" in bkey:
                cat = "INTRADAY_OUT_OF_SCOPE"
                prof = "OUT_OF_SCOPE_HISTORICAL"
                hold_int = 0
            else:
                cat = "SWING_1_TO_5D"
                prof = SWING_CANONICAL_PROFILE
                hold_int = 5
        elif r.settlement_mode == "MIS_INTRADAY":
            cat = "INTRADAY_OUT_OF_SCOPE"
            prof = "OUT_OF_SCOPE_HISTORICAL"
            hold_int = 0
        elif hold_int is not None and hold_int > 5:
            cat = "POSITIONAL_OUT_OF_SCOPE"
            prof = "OUT_OF_SCOPE_HISTORICAL"
        elif r.strategy_family in {"THRESHOLD_REEL_GRID"} or "GRID" in str(r.title).upper() or "REEL" in str(r.title).upper():
            if hold_int is not None and hold_int <= 5:
                cat = "EXPERIMENTAL_GRID_SWING"
                prof = SWING_CANONICAL_PROFILE
            else:
                cat = "POSITIONAL_OUT_OF_SCOPE"
                prof = "OUT_OF_SCOPE_HISTORICAL"
        elif hold_int is not None and 1 <= hold_int <= 5:
            cat = "SWING_1_TO_5D"
            prof = SWING_CANONICAL_PROFILE
        elif r.experiment_kind == "STAGE0_SANITY":
            cat = "SWING_1_TO_5D"
            prof = SWING_CANONICAL_PROFILE
            hold_int = 5
        else:
            cat = "UNCLASSIFIED_REQUIRES_REVIEW"
            prof = "OUT_OF_SCOPE_HISTORICAL"

        r.scope_category = cat
        r.execution_profile = prof
        r.holding_horizon_days = hold_int

        t_cnt = max(1, int(r.trials_in_batch or 1)) if r.experiment_kind != "STAGE0_SANITY" else 0
        counts_by_cat[cat] = counts_by_cat.get(cat, 0) + 1
        trials_by_cat[cat] = trials_by_cat.get(cat, 0) + t_cnt
        details.append({
            "experiment_id": r.experiment_id,
            "experiment_kind": r.experiment_kind,
            "title": r.title,
            "strategy_family": r.strategy_family,
            "holding_horizon_days": hold_int,
            "settlement_mode": r.settlement_mode,
            "broker_profile": r.broker_profile,
            "scope_category": cat,
            "execution_profile": prof,
            "trials_counted": t_cnt,
            "gate_verdict": r.gate_verdict,
            "net_expectancy_pct": r.net_expectancy_pct,
        })

    session.flush()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    return {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "total_registry_records": len(rows),
        "global_total_trials": ledger.total_trials_count,
        "records_by_category": counts_by_cat,
        "trials_by_category": trials_by_cat,
        "classified_records": details,
    }


def compute_or_get_placebo_benchmarks(
    session: Session,
    panel: Any,
    *,
    broker_profile: str = "ZERODHA",
    force_recompute: bool = False,
) -> dict[str, dict[str, float]]:
    """Compute matched-horizon (1D..5D) random-entry CNC placebo gross & net expectancy on the discovery panel.

    Crucial anti-drift control: because the 2023–26 NSE universe drifts upward (+bull window + survivorship),
    every signal's true edge is its EXCESS over the matched-horizon random-entry placebo, NOT raw return over 0%!
    """
    import random
    import statistics as _stats
    from app.research_factory.backtest_engine import PortfolioSimConfig, run_event_driven_portfolio_backtest

    ledger = ensure_global_ledger_and_backfill_trials(session)
    bp = broker_profile.upper()
    cache_key = f"{panel.dataset_version}:{bp}"
    stored = json.loads(ledger.placebo_benchmarks_json or "{}")
    if not force_recompute and cache_key in stored and len(stored[cache_key]) >= 5:
        return stored[cache_key]

    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    sim_dates = [d for d in panel.trading_dates if disc_start <= d <= disc_end]
    all_syms = sorted(panel.symbols.keys())

    out: dict[str, dict[str, float]] = {}
    for h in (1, 2, 3, 4, 5):
        rng = random.Random(20261219 + h * 97)
        rand_sigs: dict[date, list[tuple[str, float]]] = {}
        step = max(1, h)
        for i in range(25, len(sim_dates) - h - 1, step):
            td = sim_dates[i]
            pool = [s for s in all_syms if td in panel.symbols[s].date_to_idx]
            if len(pool) >= 2:
                picks = rng.sample(pool, min(6, len(pool)))
                rand_sigs[td] = [(s, float(6 - k)) for k, s in enumerate(picks)]
        cfg = PortfolioSimConfig(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.20,
            max_positions=6,
            max_position_pct=0.15,
            max_hold_sessions=h,
            broker_profile=bp,
            settlement_mode="CNC_DELIVERY",
            enforce_pit_membership=False,
            enforce_swing_scope=True,
            start_date=sim_dates[20],
            end_date=sim_dates[-1],
        )
        res = run_event_driven_portfolio_backtest(panel, rand_sigs, cfg)
        m = res["metrics"]
        out[f"{h}D"] = {
            "horizon_days": h,
            "trades": int(m["total_trades"]),
            "gross_expectancy_pct": float(m["gross_expectancy_pct"]),
            "net_expectancy_pct": float(m["net_expectancy_pct"]),
            "avg_cost_per_trade_pct": float(m["avg_cost_per_trade_pct"]),
            "win_rate_pct": float(m["win_rate_pct"]),
        }

    stored[cache_key] = out
    stored[bp] = out  # Convenient broker-keyed alias for UI & API consumers
    ledger.placebo_benchmarks_json = json.dumps(stored, sort_keys=True)
    session.flush()
    return out
