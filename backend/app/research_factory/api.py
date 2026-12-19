"""FastAPI Router for the Swing-Only Quant Research Factory (`/api/nse-swing/research-factory`).

ABSOLUTE SCOPE LOCK (`SWING_CNC_1_TO_5_SESSIONS`):
- Active experiments strictly capped at 1–5 NSE trading sessions under CNC Delivery charges.
- MIS intraday and >5D positional runs are hard-rejected on active endpoints; historical off-scope
  records remain transparently archived under `POSITIONAL_OUT_OF_SCOPE` / `INTRADAY_OUT_OF_SCOPE`.
- Every result reports exact excess over matched-horizon random-entry placebo benchmarks.
- Strictly paper-only, zero live broker order routes, frozen v3.0 weights untouched.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from app.research_factory import RESEARCH_FACTORY_VERSION
from app.research_factory.backtest_engine import PortfolioSimConfig, run_multi_tranche_grid_backtest
from app.research_factory.cost_model import (
    SWING_CANONICAL_PROFILE,
    SwingScopeViolationError,
    enforce_swing_scope_lock,
    load_research_governance,
)
from app.research_factory.data_layer import (
    build_canonical_10_index_reconciliation,
    load_research_market_panel,
    run_data_layer_audit,
)
from app.research_factory.loss_diagnostics import (
    run_prioritized_swing_ai_researcher,
    verify_indian_broker_contract_notes,
)
from app.research_factory.models import (
    RfDataAuditSnapshot,
    RfExperimentEquity,
    RfExperimentRegistry,
    RfExperimentTrade,
    RfFeatureRegistry,
    RfIdeaBacklog,
    RfMacroSeriesDaily,
    RfSwingEntryStudy,
)
from app.research_factory.registry_service import (
    SealedHoldoutViolationError,
    compute_experiment_config_hash,
    compute_or_get_placebo_benchmarks,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
    reclassify_all_existing_trials,
)
from app.research_factory.sanity_tests import run_stage0_sanity_suite
from app.research_factory.signal_library import run_stage1_single_signal_batch, seed_feature_registry
from app.research_factory.strategy_zoo import (
    run_ai_researcher_idea_generator,
    run_orthogonal_combination_discovery,
    run_skeptic_audit,
    run_strategy_zoo_suite,
)
from app.storage.database import SessionLocal

router = APIRouter()


class RunBatchIn(BaseModel):
    broker_profile: str = Field(default="ZERODHA", pattern="^(ZERODHA|UPSTOX)$")
    horizon_override: int | None = Field(default=None, ge=1, le=5)
    feature_codes: list[str] | None = None


class CustomThresholdGridIn(BaseModel):
    buy_drop_pct: float = Field(default=5.0, ge=1.0, le=20.0)
    sell_rise_pct: float = Field(default=4.0, ge=1.0, le=20.0)
    anchor_mode: str = Field(default="LAST_FILL", pattern="^(LAST_FILL|ROLLING_HIGH_20D|FIXED_INITIAL)$")
    trend_filter: str = Field(default="ABOVE_200EMA", pattern="^(NONE|ABOVE_200EMA|BELOW_200EMA)$")
    max_tranches_per_symbol: int = Field(default=2, ge=1, le=4)
    max_total_tranches: int = Field(default=12, ge=3, le=24)
    max_hold_sessions: int = Field(default=5, ge=1, le=5)  # Strictly capped at <= 5 NSE sessions!
    stop_loss_pct: float | None = Field(default=6.0, ge=2.0, le=20.0)
    broker_profile: str = Field(default="ZERODHA", pattern="^(ZERODHA|UPSTOX)$")


class SubmitIdeaIn(BaseModel):
    title: str = Field(..., min_length=4, max_length=180)
    hypothesis_text: str = Field(..., min_length=10)
    economic_rationale: str = Field(default="")
    strategy_family: str = Field(default="USER_SWING_IDEA", max_length=48)
    intended_entry_rule: str = Field(default="")
    intended_exit_rule: str = Field(default="Mandatory <= 5 session EOD exit")
    max_holding_sessions: int = Field(default=5, ge=1, le=5)
    expected_effect: str = Field(default="")
    validation_method: str = Field(default="Purged walk-forward + 1-5D placebo excess + Cost x2 + Skeptic audit")
    spec: dict[str, Any] = Field(default_factory=dict)


@router.get("/overview")
def api_rf_overview() -> dict[str, Any]:
    """Command centre summary: Swing-Only scope lock, global trial counter, placebo benchmarks, Stage 0 & 501-stock recon."""
    gov = load_research_governance()
    with SessionLocal() as s:
        ledger = ensure_global_ledger_and_backfill_trials(s)
        seed_feature_registry(s)
        cls_summary = reclassify_all_existing_trials(s)
        latest_audit = s.scalar(select(RfDataAuditSnapshot).order_by(desc(RfDataAuditSnapshot.created_at)).limit(1))
        if latest_audit is None:
            audit_payload = run_data_layer_audit(s, persist=True)
        else:
            audit_payload = {
                "audit_id": latest_audit.audit_id,
                "dataset_version": latest_audit.dataset_version,
                "active_index_count": latest_audit.active_index_count,
                "active_instrument_count": latest_audit.active_instrument_count,
                "price_sessions": latest_audit.price_sessions,
                "price_min_date": latest_audit.price_min_date.isoformat() if latest_audit.price_min_date else None,
                "price_max_date": latest_audit.price_max_date.isoformat() if latest_audit.price_max_date else None,
                "delivery_sessions": latest_audit.delivery_sessions,
                "intraday_15m_rows": latest_audit.intraday_15m_rows,
                "intraday_15m_max_date": latest_audit.intraday_15m_max_date.isoformat() if latest_audit.intraday_15m_max_date else None,
                "event_records_count": latest_audit.event_records_count,
                "pit_membership_intervals": latest_audit.pit_membership_intervals,
                "checklist": json.loads(latest_audit.checklist_json or "[]"),
                "limitations": json.loads(latest_audit.limitations_json or "[]"),
                "created_at": latest_audit.created_at.isoformat(),
            }

        latest_stage0 = s.scalar(
            select(RfExperimentRegistry)
            .where(RfExperimentRegistry.experiment_kind == "STAGE0_SANITY")
            .order_by(desc(RfExperimentRegistry.created_at))
            .limit(1)
        )
        verdict_counts = dict(
            s.execute(
                select(RfExperimentRegistry.gate_verdict, func.count(RfExperimentRegistry.experiment_id))
                .group_by(RfExperimentRegistry.gate_verdict)
            ).all()
        )
        swing_passed = int(
            s.scalar(
                select(func.count(RfExperimentRegistry.experiment_id)).where(
                    RfExperimentRegistry.gate_verdict == "PASS_ALL_GATES",
                    RfExperimentRegistry.execution_profile == SWING_CANONICAL_PROFILE,
                    RfExperimentRegistry.scope_category.in_(["SWING_1_TO_5D", "EXPERIMENTAL_GRID_SWING"]),
                )
            )
            or 0
        )
        feat_count = int(s.scalar(select(func.count(RfFeatureRegistry.feature_id))) or 0)
        idea_count = int(s.scalar(select(func.count(RfIdeaBacklog.idea_id))) or 0)
        entry_study_count = int(s.scalar(select(func.count(RfSwingEntryStudy.study_id))) or 0)
        vix_sessions = int(
            s.scalar(select(func.count(RfMacroSeriesDaily.id)).where(RfMacroSeriesDaily.series_code == "INDIA_VIX")) or 0
        )
        recon_summary = build_canonical_10_index_reconciliation(
            s, discovery_start=ledger.discovery_start_date, discovery_end=ledger.discovery_end_date
        )
        # Keep overview compact (full 501-row matrix available via /universe-reconciliation)
        recon_compact = {k: v for k, v in recon_summary.items() if k != "symbol_matrix"}
        s.commit()

        stage0_summary = None
        if latest_stage0 is not None:
            m0 = json.loads(latest_stage0.metrics_json or "{}")
            stage0_summary = {
                "experiment_id": latest_stage0.experiment_id,
                "verdict": latest_stage0.gate_verdict,
                "all_passed": bool(m0.get("all_passed")),
                "checks": m0.get("checks") or [],
                "created_at": latest_stage0.created_at.isoformat(),
            }

        return {
            "research_factory_version": RESEARCH_FACTORY_VERSION,
            "canonical_profile": SWING_CANONICAL_PROFILE,
            "swing_scope_lock": gov.raw.get("swing_scope_lock") or {},
            "cost_model_version": gov.cost_model_version,
            "cost_config_sha256": gov.config_sha256,
            "gate_version": ledger.gate_version,
            "locked_gates": json.loads(ledger.gates_json or "{}"),
            "placebo_benchmarks": json.loads(ledger.placebo_benchmarks_json or "{}"),
            "multi_seed_placebo": json.loads(ledger.multi_seed_placebo_json or "{}"),
            "sealed_holdout": {
                "discovery_start": ledger.discovery_start_date.isoformat(),
                "discovery_end": ledger.discovery_end_date.isoformat(),
                "sealed_start": ledger.sealed_holdout_start.isoformat(),
                "sealed_end": ledger.sealed_holdout_end.isoformat(),
                "used_count": ledger.sealed_holdout_used_count,
                "voided": ledger.sealed_holdout_voided,
            },
            "global_trial_ledger": {
                "total_trials_count": ledger.total_trials_count,
                "backfilled_historical_trials": ledger.backfilled_historical_trials,
                "new_factory_trials": max(0, ledger.total_trials_count - ledger.backfilled_historical_trials),
                "backfill_breakdown": json.loads(ledger.backfill_summary_json or "{}"),
            },
            "trial_classification": {
                "records_by_category": cls_summary["records_by_category"],
                "trials_by_category": cls_summary["trials_by_category"],
            },
            "counts": {
                "registered_features": feat_count,
                "experiments_total": sum(int(v) for v in verdict_counts.values()),
                "passed_all_gates_swing": swing_passed,
                "passed_all_gates": swing_passed,
                "idea_backlog_total": idea_count,
                "e2_entry_studies_total": entry_study_count,
                "india_vix_sessions": vix_sessions,
                "by_verdict": {str(k): int(v) for k, v in verdict_counts.items()},
            },
            "trading_edge_verdict": (
                f"{swing_passed} SWING CANDIDATE(S) PASSED DISCOVERY — AWAITING 60-SESSION FORWARD PAPER"
                if swing_passed > 0
                else "NO_VALIDATED_SWING_TRADING_EDGE"
            ),
            "stage0_sanity": stage0_summary,
            "universe_reconciliation": recon_compact,
            "latest_data_audit": audit_payload,
        }


@router.get("/universe-reconciliation")
def api_rf_universe_reconciliation() -> dict[str, Any]:
    """Symbol-by-symbol accounting of the 501 canonical 10-index securities vs the 493 discovery panel."""
    with SessionLocal() as s:
        ledger = ensure_global_ledger_and_backfill_trials(s)
        res = build_canonical_10_index_reconciliation(
            s, discovery_start=ledger.discovery_start_date, discovery_end=ledger.discovery_end_date
        )
        s.commit()
    return res


@router.get("/trial-classification")
def api_rf_trial_classification() -> dict[str, Any]:
    """Transparent classification audit of all registered trials (SWING_1_TO_5D vs OUT_OF_SCOPE)."""
    with SessionLocal() as s:
        res = reclassify_all_existing_trials(s)
        s.commit()
    return res


@router.get("/e2/entry-studies")
def api_rf_e2_entry_studies() -> dict[str, Any]:
    """Phase E2.2 Intraday-Confirmed Swing Entry study comparison (Variants A..H, max 5D CNC)."""
    with SessionLocal() as s:
        rows = s.scalars(
            select(RfSwingEntryStudy).order_by(
                RfSwingEntryStudy.candidate_pool_name.asc(),
                RfSwingEntryStudy.entry_variant_code.asc(),
            )
        ).all()
        return {
            "canonical_profile": SWING_CANONICAL_PROFILE,
            "total": len(rows),
            "items": [
                {
                    "study_id": r.study_id,
                    "experiment_id": r.linked_experiment_id,
                    "candidate_pool_name": r.candidate_pool_name,
                    "entry_variant_code": r.entry_variant_code,
                    "entry_variant_name": r.entry_variant_name,
                    "broker_profile": r.broker_profile,
                    "pit_qualification": r.pit_qualification,
                    "date_start": r.date_start.isoformat() if r.date_start else None,
                    "date_end": r.date_end.isoformat() if r.date_end else None,
                    "total_candidates": r.total_candidates,
                    "filled_trades": r.filled_trades,
                    "partial_fills_count": r.partial_fills_count,
                    "unfilled_candidates": r.unfilled_candidates,
                    "fill_probability_pct": r.fill_probability_pct,
                    "avg_entry_delay_minutes": r.avg_entry_delay_minutes,
                    "entry_price_diff_bps": r.entry_price_diff_bps,
                    "total_slippage_inr": r.total_slippage_inr,
                    "total_cnc_charges_inr": r.total_cnc_charges_inr,
                    "ret_1d_net_pct": r.ret_1d_net_pct,
                    "ret_2d_net_pct": r.ret_2d_net_pct,
                    "ret_3d_net_pct": r.ret_3d_net_pct,
                    "ret_4d_net_pct": r.ret_4d_net_pct,
                    "ret_5d_net_pct": r.ret_5d_net_pct,
                    "avg_mfe_pct": r.avg_mfe_pct,
                    "avg_mae_pct": r.avg_mae_pct,
                    "net_expectancy_pct": r.net_expectancy_pct,
                    "excess_vs_matched_placebo_pct": r.excess_vs_matched_placebo_pct,
                    "cost_2x_net_pct": r.cost_2x_net_pct,
                    "net_profit_factor": r.net_profit_factor,
                    "win_rate_pct": r.win_rate_pct,
                    "payoff_ratio": r.payoff_ratio,
                    "portfolio_return_net_pct": r.portfolio_return_net_pct,
                    "max_drawdown_pct": r.max_drawdown_pct,
                    "skeptic_audit": json.loads(r.skeptic_audit_json or "{}"),
                }
                for r in rows
            ],
        }


@router.get("/e2/contract-note-audit")
def api_rf_e2_contract_note_audit() -> dict[str, Any]:
    """Verify exact Zerodha & Upstox CNC statutory charge schedules on representative trade sizes."""
    rows = verify_indian_broker_contract_notes()
    return {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "all_verified": all(r["contract_note_verified"] for r in rows),
        "cases": rows,
    }


@router.get("/e26/integrity-audit")
def api_rf_e26_integrity_audit() -> dict[str, Any]:
    """Phase E2.6 Research Integrity, Risk Envelope V1 & 200-Seed Multi-Control Audit summary."""
    from pathlib import Path

    summary_path = (
        Path(__file__).resolve().parents[3]
        / "artifacts"
        / "phase_e2_6_research_integrity"
        / "E2_6_UI_SUMMARY.json"
    )
    if summary_path.exists():
        try:
            return json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "research_integrity_verdict": "NOT_RUN",
        "trading_edge_verdict": "NO_VALIDATED_SWING_TRADING_EDGE",
        "checks": [],
        "reconciled_shortlist_v1": {},
    }


@router.get("/e30/readiness")
def api_rf_e30_readiness() -> dict[str, Any]:
    """Phase E3.0 Pre-Registered Replication, 15m Selection-Bias Audit, A-vs-B & Quarantined H3 summary."""
    from pathlib import Path

    summary_path = (
        Path(__file__).resolve().parents[3]
        / "artifacts"
        / "phase_e3_0_replication_readiness"
        / "E3_0_UI_SUMMARY.json"
    )
    if summary_path.exists():
        try:
            return json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "trading_edge_verdict": "NO_VALIDATED_SWING_TRADING_EDGE",
        "hypothesis_statuses": {},
        "ab_head_to_head": [],
        "h3_quarantined_results": {},
    }


@router.get("/backfill/15m-status")
def api_rf_unselected_15m_backfill_status() -> dict[str, Any]:
    """Read-only coverage & corporate-action basis status for the unselected 493-security 15m discovery backfill."""
    from pathlib import Path

    report_path = (
        Path(__file__).resolve().parents[3]
        / "artifacts"
        / "unselected_15m_backfill"
        / "BACKFILL_COVERAGE_REPORT.json"
    )
    if report_path.exists():
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
            return {k: v for k, v in data.items() if k != "per_symbol_coverage"}
        except Exception:
            pass
    return {
        "selection_policy": "UNSELECTED_FULL_493_DISCOVERY_UNIVERSE_ZERO_SIGNAL_FILTERING",
        "h1_replication_ready": False,
        "status": "NOT_STARTED",
    }


@router.get("/forward-shadow/report")
def api_rf_forward_shadow_report() -> dict[str, Any]:
    """Read-only Post-Holdout (>2026-12-18) Forward Execution Shadow Ledger completeness & broker cost report."""
    from app.research_factory.forward_shadow import build_forward_shadow_report

    with SessionLocal() as s:
        return build_forward_shadow_report(s)


@router.post("/audit")
def api_rf_run_audit() -> dict[str, Any]:
    with SessionLocal() as s:
        res = run_data_layer_audit(s, persist=True)
        s.commit()
    return res


@router.post("/stage0/run")
def api_rf_run_stage0() -> dict[str, Any]:
    with SessionLocal() as s:
        res = run_stage0_sanity_suite(s, persist=True)
        s.commit()
    return res


@router.get("/features")
def api_rf_list_features(
    family: str | None = Query(None),
    role: str | None = Query(None),
) -> dict[str, Any]:
    with SessionLocal() as s:
        seed_feature_registry(s)
        q = select(RfFeatureRegistry).order_by(RfFeatureRegistry.family.asc(), RfFeatureRegistry.feature_code.asc())
        if family and family != "ALL":
            q = q.where(RfFeatureRegistry.family == family.upper())
        if role and role != "ALL":
            q = q.where(RfFeatureRegistry.feature_role == role.upper())
        rows = s.scalars(q).all()
        s.commit()
        return {
            "total": len(rows),
            "canonical_profile": SWING_CANONICAL_PROFILE,
            "items": [
                {
                    "feature_id": r.feature_id,
                    "feature_code": r.feature_code,
                    "version": r.version,
                    "canonical_name": r.canonical_name,
                    "family": r.family,
                    "feature_role": r.feature_role,
                    "policy_lane": r.policy_lane,
                    "description": r.description,
                    "economic_hypothesis": r.economic_hypothesis,
                    "formula_spec": r.formula_spec,
                    "input_source": r.input_source,
                    "pit_timestamp_rule": r.pit_timestamp_rule,
                    "lookback_sessions": r.lookback_sessions,
                    "expected_direction": r.expected_direction,
                    "empirical_status": r.empirical_status,
                    "evidence_card": json.loads(r.evidence_card_json or "{}"),
                }
                for r in rows
            ],
        }


@router.post("/stage1/run")
def api_rf_run_stage1(payload: RunBatchIn) -> dict[str, Any]:
    try:
        if payload.horizon_override is not None:
            enforce_swing_scope_lock(max_hold_sessions=payload.horizon_override, settlement_mode="CNC_DELIVERY")
        with SessionLocal() as s:
            res = run_stage1_single_signal_batch(
                s,
                feature_codes=payload.feature_codes,
                broker_profile=payload.broker_profile,
                horizon_override=payload.horizon_override,
            )
            s.commit()
        return res
    except SwingScopeViolationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stage2/zoo/run")
def api_rf_run_zoo(payload: RunBatchIn) -> dict[str, Any]:
    with SessionLocal() as s:
        res = run_strategy_zoo_suite(s, broker_profile=payload.broker_profile)
        s.commit()
    return res


@router.post("/stage3/combinations/run")
def api_rf_run_combinations(payload: RunBatchIn) -> dict[str, Any]:
    with SessionLocal() as s:
        res = run_orthogonal_combination_discovery(s, broker_profile=payload.broker_profile)
        s.commit()
    return res


@router.post("/custom/threshold-grid/run")
def api_rf_run_custom_threshold_grid(payload: CustomThresholdGridIn) -> dict[str, Any]:
    """Run an interactive custom ±X% Buy / +Y% Sell Swing Grid strictly capped at <= 5 sessions CNC."""
    try:
        enforce_swing_scope_lock(max_hold_sessions=payload.max_hold_sessions, settlement_mode="CNC_DELIVERY")
    except SwingScopeViolationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    gov = load_research_governance()
    with SessionLocal() as s:
        ledger = ensure_global_ledger_and_backfill_trials(s)
        disc_start = ledger.discovery_start_date
        disc_end = ledger.discovery_end_date
        try:
            enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)
        except SealedHoldoutViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        mkt = load_research_market_panel(s, start_date=disc_start, end_date=disc_end)
        placebo_map = compute_or_get_placebo_benchmarks(s, mkt, broker_profile=payload.broker_profile)
        span_years = round(((disc_end - disc_start).days / 365.25), 2)
        cfg_dict = {
            "kind": "CUSTOM_SWING_THRESHOLD_GRID",
            "execution_profile": SWING_CANONICAL_PROFILE,
            **payload.model_dump(),
            "cost_model_version": gov.cost_model_version,
            "dataset_version": mkt.dataset_version,
            "discovery_window": [disc_start.isoformat(), disc_end.isoformat()],
        }
        chash = compute_experiment_config_hash(cfg_dict)
        existing = s.scalar(select(RfExperimentRegistry).where(RfExperimentRegistry.config_hash == chash))
        if existing is not None:
            return {
                "experiment_id": existing.experiment_id,
                "deduplicated_cached": True,
                "title": existing.title,
                "scope_category": existing.scope_category,
                "gate_verdict": existing.gate_verdict,
                "survivorship_flag": existing.survivorship_flag,
                "excess_vs_placebo_net_pct": existing.excess_vs_placebo_net_pct,
                "metrics": json.loads(existing.metrics_json or "{}"),
                "cost_decomposition": json.loads(existing.cost_decomposition_json or "{}"),
                "regime_breakdown": json.loads(existing.regime_breakdown_json or "{}"),
                "gate_checks": json.loads(existing.gate_checks_json or "[]"),
                "skeptic_audit": json.loads(existing.skeptic_audit_json or "{}"),
            }

        sim_cfg = PortfolioSimConfig(
            initial_capital_inr=300_000.0,
            cash_reserve_pct=0.05,
            max_positions=payload.max_total_tranches,
            max_position_pct=1.0 / max(1, payload.max_total_tranches),
            max_sector_pct=0.35,
            broker_profile=payload.broker_profile,
            settlement_mode="CNC_DELIVERY",
            max_hold_sessions=payload.max_hold_sessions,
            stop_pct=payload.stop_loss_pct,
            target_pct=payload.sell_rise_pct,
            enforce_pit_membership=False,
            enforce_swing_scope=True,
            allow_multiple_tranches_per_symbol=True,
            max_tranches_per_symbol=payload.max_tranches_per_symbol,
            start_date=disc_start,
            end_date=disc_end,
        )
        base_res = run_multi_tranche_grid_backtest(
            mkt,
            buy_drop_pct=payload.buy_drop_pct,
            sell_rise_pct=payload.sell_rise_pct,
            anchor_mode=payload.anchor_mode,
            trend_filter=payload.trend_filter,
            max_tranches_per_symbol=payload.max_tranches_per_symbol,
            max_total_tranches=payload.max_total_tranches,
            max_hold_sessions=payload.max_hold_sessions,
            stop_loss_pct=payload.stop_loss_pct,
            config=sim_cfg,
            total_trials_for_dsr=ledger.total_trials_count + 1,
        )
        stress_res = run_multi_tranche_grid_backtest(
            mkt,
            buy_drop_pct=payload.buy_drop_pct,
            sell_rise_pct=payload.sell_rise_pct,
            anchor_mode=payload.anchor_mode,
            trend_filter=payload.trend_filter,
            max_tranches_per_symbol=payload.max_tranches_per_symbol,
            max_total_tranches=payload.max_total_tranches,
            max_hold_sessions=payload.max_hold_sessions,
            stop_loss_pct=payload.stop_loss_pct,
            config=PortfolioSimConfig(**{**sim_cfg.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0}),
        )
        pl = placebo_map.get(f"{payload.max_hold_sessions}D") or {"gross_expectancy_pct": 0.0, "net_expectancy_pct": 0.0}
        metrics = dict(base_res["metrics"])
        exc_gross = round(float(metrics["gross_expectancy_pct"]) - float(pl["gross_expectancy_pct"]), 4)
        exc_net = round(float(metrics["net_expectancy_pct"]) - float(pl["net_expectancy_pct"]), 4)
        metrics["excess_vs_placebo_gross_pct"] = exc_gross
        metrics["excess_vs_placebo_net_pct"] = exc_net
        metrics["cost_2x_expectancy_pct"] = stress_res["metrics"]["net_expectancy_pct"]

        gate_eval = evaluate_locked_pass_gates(
            metrics, total_trials=ledger.total_trials_count + 1, settlement_mode="CNC_DELIVERY", history_years=span_years
        )
        skeptic = run_skeptic_audit(
            metrics=metrics,
            gate_eval=gate_eval,
            survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
            strategy_family="THRESHOLD_REEL_GRID",
            total_trials=ledger.total_trials_count + 1,
            history_years=span_years,
            holding_horizon_days=payload.max_hold_sessions,
            settlement_mode="CNC_DELIVERY",
        )
        title = (
            f"[Exp Grid {payload.max_hold_sessions}D] Buy -{payload.buy_drop_pct:.1f}% / Sell +{payload.sell_rise_pct:.1f}% "
            f"({payload.trend_filter}, {payload.anchor_mode}, {payload.broker_profile})"
        )
        rec = persist_experiment_run(
            s,
            config_hash=chash,
            experiment_kind="STAGE2_STRATEGY_ZOO",
            strategy_family="THRESHOLD_REEL_GRID",
            title=title,
            hypothesis_text=f"Custom swing grid test (<= {payload.max_hold_sessions}D CNC): buy -{payload.buy_drop_pct}%, sell +{payload.sell_rise_pct}%.",
            economic_rationale="Quarantined experimental threshold swing test (never bypasses production no-averaging-down rule).",
            policy_lane="SANDBOX_EXPERIMENTAL",
            scope_category="EXPERIMENTAL_GRID_SWING",
            execution_profile=SWING_CANONICAL_PROFILE,
            holding_horizon_days=payload.max_hold_sessions,
            excess_vs_placebo_gross_pct=exc_gross,
            excess_vs_placebo_net_pct=exc_net,
            source_origin="USER",
            dataset_version=mkt.dataset_version,
            cost_model_version=gov.cost_model_version,
            broker_profile=payload.broker_profile,
            settlement_mode="CNC_DELIVERY",
            universe_mode="CANONICAL_10_INDICES",
            survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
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
        s.commit()
        return {
            "experiment_id": rec.experiment_id,
            "deduplicated_cached": False,
            "title": rec.title,
            "scope_category": rec.scope_category,
            "gate_verdict": rec.gate_verdict,
            "survivorship_flag": rec.survivorship_flag,
            "excess_vs_placebo_net_pct": exc_net,
            "metrics": metrics,
            "cost_decomposition": base_res["cost_decomposition"],
            "regime_breakdown": base_res["regime_breakdown"],
            "gate_checks": gate_eval["checks"],
            "skeptic_audit": skeptic,
        }


@router.get("/experiments")
def api_rf_list_experiments(
    kind: str | None = Query(None),
    verdict: str | None = Query(None),
    family: str | None = Query(None),
    scope_category: str | None = Query(None),
    include_out_of_scope: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    """Paginated append-only Experiment Registry (defaults strictly to in-scope SWING_CNC_1_TO_5_SESSIONS)."""
    with SessionLocal() as s:
        ensure_global_ledger_and_backfill_trials(s)
        q = select(RfExperimentRegistry)
        if not include_out_of_scope and (not scope_category or scope_category == "ALL"):
            q = q.where(RfExperimentRegistry.scope_category.in_(["SWING_1_TO_5D", "EXPERIMENTAL_GRID_SWING", "FEATURE_LOOKBACK_ONLY"]))
        if scope_category and scope_category != "ALL":
            q = q.where(RfExperimentRegistry.scope_category == scope_category.upper())
        if kind and kind != "ALL":
            q = q.where(RfExperimentRegistry.experiment_kind == kind.upper())
        if verdict and verdict != "ALL":
            q = q.where(RfExperimentRegistry.gate_verdict == verdict.upper())
        if family and family != "ALL":
            q = q.where(RfExperimentRegistry.strategy_family == family.upper())
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(
            q.order_by(
                desc(RfExperimentRegistry.excess_vs_placebo_net_pct).nullslast(),
                desc(RfExperimentRegistry.net_expectancy_pct).nullslast(),
                desc(RfExperimentRegistry.created_at),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        s.commit()
        return {
            "canonical_profile": SWING_CANONICAL_PROFILE,
            "include_out_of_scope": include_out_of_scope,
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": [
                {
                    "experiment_id": r.experiment_id,
                    "config_hash": r.config_hash[:16],
                    "experiment_kind": r.experiment_kind,
                    "strategy_family": r.strategy_family,
                    "title": r.title,
                    "hypothesis_text": r.hypothesis_text,
                    "policy_lane": r.policy_lane,
                    "scope_category": r.scope_category,
                    "execution_profile": r.execution_profile,
                    "holding_horizon_days": r.holding_horizon_days,
                    "source_origin": r.source_origin,
                    "trial_number": r.trial_number,
                    "broker_profile": r.broker_profile,
                    "settlement_mode": r.settlement_mode,
                    "survivorship_flag": r.survivorship_flag,
                    "pit_qualification": r.pit_qualification,
                    "parent_experiment_id": r.parent_experiment_id,
                    "gate_verdict": r.gate_verdict,
                    "total_trades": r.total_trades,
                    "win_rate_pct": r.win_rate_pct,
                    "avg_win_pct": r.avg_win_pct,
                    "avg_loss_pct": r.avg_loss_pct,
                    "gross_expectancy_pct": r.gross_expectancy_pct,
                    "net_expectancy_pct": r.net_expectancy_pct,
                    "placebo_matched_net_pct": r.placebo_matched_net_pct,
                    "excess_vs_placebo_gross_pct": r.excess_vs_placebo_gross_pct,
                    "excess_vs_placebo_net_pct": r.excess_vs_placebo_net_pct,
                    "placebo_z_score": r.placebo_z_score,
                    "cost_2x_expectancy_pct": r.cost_2x_expectancy_pct,
                    "net_profit_factor": r.net_profit_factor,
                    "total_return_net_pct": r.total_return_net_pct,
                    "total_cost_drag_pct": r.total_cost_drag_pct,
                    "max_drawdown_pct": r.max_drawdown_pct,
                    "sharpe_ratio": r.sharpe_ratio,
                    "newey_west_t": r.newey_west_t,
                    "bh_fdr_q": r.bh_fdr_q,
                    "dsr_prob": r.dsr_prob,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
        }


@router.get("/experiments/{experiment_id}")
def api_rf_experiment_detail(experiment_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        r = s.get(RfExperimentRegistry, experiment_id)
        if r is None:
            raise HTTPException(status_code=404, detail="Experiment not found")
        trades = s.scalars(
            select(RfExperimentTrade)
            .where(RfExperimentTrade.experiment_id == experiment_id)
            .order_by(RfExperimentTrade.entry_date.desc())
            .limit(100)
        ).all()
        eq_pts = s.scalars(
            select(RfExperimentEquity)
            .where(RfExperimentEquity.experiment_id == experiment_id)
            .order_by(RfExperimentEquity.trade_date.asc())
        ).all()
        return {
            "experiment_id": r.experiment_id,
            "config_hash": r.config_hash,
            "result_hash": r.result_hash,
            "experiment_kind": r.experiment_kind,
            "strategy_family": r.strategy_family,
            "title": r.title,
            "hypothesis_text": r.hypothesis_text,
            "economic_rationale": r.economic_rationale,
            "policy_lane": r.policy_lane,
            "scope_category": r.scope_category,
            "execution_profile": r.execution_profile,
            "holding_horizon_days": r.holding_horizon_days,
            "source_origin": r.source_origin,
            "trial_number": r.trial_number,
            "dataset_version": r.dataset_version,
            "code_version": r.code_version,
            "cost_model_version": r.cost_model_version,
            "broker_profile": r.broker_profile,
            "settlement_mode": r.settlement_mode,
            "survivorship_flag": r.survivorship_flag,
            "pit_qualification": r.pit_qualification,
            "parent_experiment_id": r.parent_experiment_id,
            "random_seed": r.random_seed,
            "placebo_matched_net_pct": r.placebo_matched_net_pct,
            "placebo_z_score": r.placebo_z_score,
            "excess_vs_placebo_gross_pct": r.excess_vs_placebo_gross_pct,
            "excess_vs_placebo_net_pct": r.excess_vs_placebo_net_pct,
            "start_date": r.start_date.isoformat() if r.start_date else None,
            "end_date": r.end_date.isoformat() if r.end_date else None,
            "gate_verdict": r.gate_verdict,
            "config": json.loads(r.config_json or "{}"),
            "metrics": json.loads(r.metrics_json or "{}"),
            "cost_decomposition": json.loads(r.cost_decomposition_json or "{}"),
            "regime_breakdown": json.loads(r.regime_breakdown_json or "{}"),
            "gate_checks": json.loads(r.gate_checks_json or "[]"),
            "skeptic_audit": json.loads(r.skeptic_audit_json or "{}"),
            "entry_spec": json.loads(r.entry_spec_json or "{}"),
            "exit_spec": json.loads(r.exit_spec_json or "{}"),
            "loss_attribution": json.loads(r.loss_attribution_json or "{}"),
            "trades_sample": [
                {
                    "symbol": t.symbol,
                    "sector_bucket": t.sector_bucket,
                    "liquidity_bucket": t.liquidity_bucket,
                    "signal_date": t.signal_date.isoformat(),
                    "entry_date": t.entry_date.isoformat(),
                    "exit_date": t.exit_date.isoformat(),
                    "entry_price_fill": t.entry_price_fill,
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
                }
                for t in trades
            ],
            "equity_curve": [
                {
                    "trade_date": p.trade_date.isoformat(),
                    "equity_inr": p.equity_inr,
                    "cash_inr": p.cash_inr,
                    "unsettled_cash_inr": p.unsettled_cash_inr,
                    "deployed_inr": p.deployed_inr,
                    "open_positions": p.open_positions,
                    "drawdown_pct": p.drawdown_pct,
                    "benchmark_equity_inr": p.benchmark_equity_inr,
                }
                for p in eq_pts
            ],
        }


@router.get("/ideas")
def api_rf_list_ideas() -> dict[str, Any]:
    with SessionLocal() as s:
        rows = s.scalars(
            select(RfIdeaBacklog)
            .order_by(desc(RfIdeaBacklog.priority_score), desc(RfIdeaBacklog.created_at))
            .limit(100)
        ).all()
        return {
            "total": len(rows),
            "items": [
                {
                    "idea_id": r.idea_id,
                    "title": r.title,
                    "hypothesis_text": r.hypothesis_text,
                    "economic_rationale": r.economic_rationale,
                    "strategy_family": r.strategy_family,
                    "policy_lane": r.policy_lane,
                    "source_origin": r.source_origin,
                    "parent_experiment_id": r.parent_experiment_id,
                    "spec_hash": r.spec_hash[:16],
                    "status": r.status,
                    "linked_experiment_id": r.linked_experiment_id,
                    "skeptic_verdict": r.skeptic_verdict,
                    "skeptic_notes": r.skeptic_notes,
                    "learnings_summary": r.learnings_summary,
                    "intended_entry_rule": r.intended_entry_rule,
                    "intended_exit_rule": r.intended_exit_rule,
                    "max_holding_sessions": r.max_holding_sessions,
                    "cost_assumption": r.cost_assumption,
                    "expected_effect": r.expected_effect,
                    "validation_method": r.validation_method,
                    "priority_score": r.priority_score,
                    "data_readiness_status": r.data_readiness_status,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
        }


@router.post("/ideas")
def api_rf_submit_idea(payload: SubmitIdeaIn) -> dict[str, Any]:
    enforce_swing_scope_lock(max_hold_sessions=payload.max_holding_sessions, settlement_mode="CNC_DELIVERY")
    with SessionLocal() as s:
        spec_payload = {"title": payload.title.strip().lower(), "family": payload.strategy_family, "max_hold": payload.max_holding_sessions, "spec": payload.spec}
        shash = compute_experiment_config_hash(spec_payload)
        dup = s.scalar(select(RfIdeaBacklog).where(RfIdeaBacklog.spec_hash == shash))
        if dup is not None:
            return {"idea_id": dup.idea_id, "duplicate_skipped": True, "status": dup.status}
        idea = RfIdeaBacklog(
            title=payload.title.strip(),
            hypothesis_text=payload.hypothesis_text.strip(),
            economic_rationale=payload.economic_rationale.strip() or "User-submitted swing hypothesis.",
            strategy_family=payload.strategy_family.strip().upper(),
            policy_lane="CORE_5D_LONG_ONLY",
            source_origin="USER",
            spec_hash=shash,
            spec_json=json.dumps(payload.spec, sort_keys=True),
            status="PROPOSED",
            skeptic_verdict="PENDING",
            intended_entry_rule=payload.intended_entry_rule,
            intended_exit_rule=payload.intended_exit_rule,
            max_holding_sessions=payload.max_holding_sessions,
            cost_assumption=SWING_CANONICAL_PROFILE,
            expected_effect=payload.expected_effect,
            validation_method=payload.validation_method,
            learnings_summary="Pre-registered swing-only (<=5D CNC) hypothesis awaiting sandbox execution & Skeptic audit.",
        )
        s.add(idea)
        s.commit()
        return {"idea_id": idea.idea_id, "duplicate_skipped": False, "status": idea.status}


@router.post("/ai/research-cycle")
def api_rf_run_ai_cycle() -> dict[str, Any]:
    with SessionLocal() as s:
        res = run_prioritized_swing_ai_researcher(s, max_new_ideas=8)
        if res["ideas_proposed"] == 0:
            fb = run_ai_researcher_idea_generator(s)
            res["fallback_ideas_proposed"] = fb["ideas_proposed"]
        s.commit()
    return res
