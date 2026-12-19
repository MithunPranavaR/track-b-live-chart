"""FastAPI Router for the Quant Research Factory (`/api/nse-swing/research-factory`).

Strictly paper-only, research-only, append-only. ZERO live broker order routes; NEVER mutates
frozen v3.0 production scoring weights or peeks into the sealed holdout during discovery runs.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from app.research_factory import RESEARCH_FACTORY_VERSION
from app.research_factory.backtest_engine import PortfolioSimConfig, run_multi_tranche_grid_backtest
from app.research_factory.cost_model import load_research_governance
from app.research_factory.data_layer import load_research_market_panel, run_data_layer_audit
from app.research_factory.models import (
    RfDataAuditSnapshot,
    RfExperimentEquity,
    RfExperimentRegistry,
    RfExperimentTrade,
    RfFeatureRegistry,
    RfIdeaBacklog,
)
from app.research_factory.registry_service import (
    DuplicateExperimentError,
    SealedHoldoutViolationError,
    compute_experiment_config_hash,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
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
    horizon_override: int | None = Field(default=None, ge=1, le=40)
    feature_codes: list[str] | None = None


class CustomThresholdGridIn(BaseModel):
    buy_drop_pct: float = Field(default=5.0, ge=1.0, le=25.0)
    sell_rise_pct: float = Field(default=5.0, ge=1.0, le=30.0)
    anchor_mode: str = Field(default="LAST_FILL", pattern="^(LAST_FILL|ROLLING_HIGH_20D|FIXED_INITIAL)$")
    trend_filter: str = Field(default="ABOVE_200EMA", pattern="^(NONE|ABOVE_200EMA|BELOW_200EMA)$")
    max_tranches_per_symbol: int = Field(default=3, ge=1, le=5)
    max_total_tranches: int = Field(default=15, ge=3, le=30)
    max_hold_sessions: int = Field(default=40, ge=5, le=90)
    stop_loss_pct: float | None = Field(default=10.0, ge=2.0, le=40.0)
    broker_profile: str = Field(default="ZERODHA", pattern="^(ZERODHA|UPSTOX)$")


class SubmitIdeaIn(BaseModel):
    title: str = Field(..., min_length=4, max_length=180)
    hypothesis_text: str = Field(..., min_length=10)
    economic_rationale: str = Field(default="")
    strategy_family: str = Field(default="USER_CUSTOM_IDEA", max_length=48)
    policy_lane: str = Field(default="SANDBOX_EXPERIMENTAL", pattern="^(CORE_5D_LONG_ONLY|SANDBOX_EXPERIMENTAL)$")
    spec: dict[str, Any] = Field(default_factory=dict)


@router.get("/overview")
def api_rf_overview() -> dict[str, Any]:
    """Command centre summary: global trial counter, locked gates, sealed holdout status, Stage 0 & data audit."""
    gov = load_research_governance()
    with SessionLocal() as s:
        ledger = ensure_global_ledger_and_backfill_trials(s)
        seed_feature_registry(s)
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
        kind_counts = dict(
            s.execute(
                select(RfExperimentRegistry.experiment_kind, func.count(RfExperimentRegistry.experiment_id))
                .group_by(RfExperimentRegistry.experiment_kind)
            ).all()
        )
        feat_count = int(s.scalar(select(func.count(RfFeatureRegistry.feature_id))) or 0)
        idea_count = int(s.scalar(select(func.count(RfIdeaBacklog.idea_id))) or 0)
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

        passed_strategies = int(verdict_counts.get("PASS_ALL_GATES") or 0)
        return {
            "research_factory_version": RESEARCH_FACTORY_VERSION,
            "cost_model_version": gov.cost_model_version,
            "cost_config_sha256": gov.config_sha256,
            "gate_version": ledger.gate_version,
            "locked_gates": json.loads(ledger.gates_json or "{}"),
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
            "counts": {
                "registered_features": feat_count,
                "experiments_total": sum(int(v) for v in verdict_counts.values()),
                "passed_all_gates": passed_strategies,
                "idea_backlog_total": idea_count,
                "by_verdict": {str(k): int(v) for k, v in verdict_counts.items()},
                "by_kind": {str(k): int(v) for k, v in kind_counts.items()},
            },
            "trading_edge_verdict": (
                f"{passed_strategies} CANDIDATE(S) PASSED DISCOVERY — AWAITING 60-SESSION FORWARD PAPER"
                if passed_strategies > 0
                else "NO_VALIDATED_TRADING_EDGE"
            ),
            "stage0_sanity": stage0_summary,
            "latest_data_audit": audit_payload,
        }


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
    with SessionLocal() as s:
        res = run_stage1_single_signal_batch(
            s,
            feature_codes=payload.feature_codes,
            broker_profile=payload.broker_profile,
            horizon_override=payload.horizon_override,
        )
        s.commit()
    return res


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
    """Run an interactive custom ±X% Buy / +Y% Sell Multi-Tranche Grid experiment inside discovery window."""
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
        span_years = round(((disc_end - disc_start).days / 365.25), 2)
        cfg_dict = {
            "kind": "CUSTOM_THRESHOLD_GRID",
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
                "gate_verdict": existing.gate_verdict,
                "survivorship_flag": existing.survivorship_flag,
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
        metrics = dict(base_res["metrics"])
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
        )
        title = (
            f"[Custom Grid] Buy -{payload.buy_drop_pct:.1f}% / Sell +{payload.sell_rise_pct:.1f}% "
            f"({payload.trend_filter}, {payload.anchor_mode}, {payload.broker_profile})"
        )
        rec = persist_experiment_run(
            s,
            config_hash=chash,
            experiment_kind="STAGE2_STRATEGY_ZOO",
            strategy_family="THRESHOLD_REEL_GRID",
            title=title,
            hypothesis_text=f"Custom threshold grid test: buy after -{payload.buy_drop_pct}% drop, sell at +{payload.sell_rise_pct}% rise with {payload.trend_filter} filter.",
            economic_rationale="User-initiated threshold/grid exploration under exact Indian CNC charges, T+1 settlement & inventory tracking.",
            policy_lane="SANDBOX_EXPERIMENTAL",
            source_origin="USER",
            dataset_version=mkt.dataset_version,
            cost_model_version=gov.cost_model_version,
            broker_profile=payload.broker_profile,
            settlement_mode="CNC_DELIVERY",
            universe_mode="ACTIVE_UNION",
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
            "gate_verdict": rec.gate_verdict,
            "survivorship_flag": rec.survivorship_flag,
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
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
) -> dict[str, Any]:
    """Paginated append-only Experiment Registry (Leaderboard + Graveyard + Backfilled Historical Trials)."""
    with SessionLocal() as s:
        ensure_global_ledger_and_backfill_trials(s)
        q = select(RfExperimentRegistry)
        if kind and kind != "ALL":
            q = q.where(RfExperimentRegistry.experiment_kind == kind.upper())
        if verdict and verdict != "ALL":
            q = q.where(RfExperimentRegistry.gate_verdict == verdict.upper())
        if family and family != "ALL":
            q = q.where(RfExperimentRegistry.strategy_family == family.upper())
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(
            q.order_by(desc(RfExperimentRegistry.net_expectancy_pct), desc(RfExperimentRegistry.created_at))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        s.commit()
        return {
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
                    "source_origin": r.source_origin,
                    "trial_number": r.trial_number,
                    "broker_profile": r.broker_profile,
                    "settlement_mode": r.settlement_mode,
                    "survivorship_flag": r.survivorship_flag,
                    "gate_verdict": r.gate_verdict,
                    "total_trades": r.total_trades,
                    "win_rate_pct": r.win_rate_pct,
                    "avg_win_pct": r.avg_win_pct,
                    "avg_loss_pct": r.avg_loss_pct,
                    "gross_expectancy_pct": r.gross_expectancy_pct,
                    "net_expectancy_pct": r.net_expectancy_pct,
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
            "source_origin": r.source_origin,
            "trial_number": r.trial_number,
            "dataset_version": r.dataset_version,
            "code_version": r.code_version,
            "cost_model_version": r.cost_model_version,
            "broker_profile": r.broker_profile,
            "settlement_mode": r.settlement_mode,
            "survivorship_flag": r.survivorship_flag,
            "start_date": r.start_date.isoformat() if r.start_date else None,
            "end_date": r.end_date.isoformat() if r.end_date else None,
            "gate_verdict": r.gate_verdict,
            "config": json.loads(r.config_json or "{}"),
            "metrics": json.loads(r.metrics_json or "{}"),
            "cost_decomposition": json.loads(r.cost_decomposition_json or "{}"),
            "regime_breakdown": json.loads(r.regime_breakdown_json or "{}"),
            "gate_checks": json.loads(r.gate_checks_json or "[]"),
            "skeptic_audit": json.loads(r.skeptic_audit_json or "{}"),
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
        rows = s.scalars(select(RfIdeaBacklog).order_by(desc(RfIdeaBacklog.created_at)).limit(100)).all()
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
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
        }


@router.post("/ideas")
def api_rf_submit_idea(payload: SubmitIdeaIn) -> dict[str, Any]:
    with SessionLocal() as s:
        spec_payload = {"title": payload.title.strip().lower(), "family": payload.strategy_family, "spec": payload.spec}
        shash = compute_experiment_config_hash(spec_payload)
        dup = s.scalar(select(RfIdeaBacklog).where(RfIdeaBacklog.spec_hash == shash))
        if dup is not None:
            return {"idea_id": dup.idea_id, "duplicate_skipped": True, "status": dup.status}
        idea = RfIdeaBacklog(
            title=payload.title.strip(),
            hypothesis_text=payload.hypothesis_text.strip(),
            economic_rationale=payload.economic_rationale.strip() or "User-submitted hypothesis.",
            strategy_family=payload.strategy_family.strip().upper(),
            policy_lane=payload.policy_lane,
            source_origin="USER",
            spec_hash=shash,
            spec_json=json.dumps(payload.spec, sort_keys=True),
            status="PROPOSED",
            skeptic_verdict="PENDING",
            learnings_summary="Pre-registered in permanent Idea Backlog awaiting sandbox execution & Skeptic audit.",
        )
        s.add(idea)
        s.commit()
        return {"idea_id": idea.idea_id, "duplicate_skipped": False, "status": idea.status}


@router.post("/ai/research-cycle")
def api_rf_run_ai_cycle() -> dict[str, Any]:
    with SessionLocal() as s:
        res = run_ai_researcher_idea_generator(s)
        s.commit()
    return res
