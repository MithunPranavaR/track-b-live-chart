"""FastAPI Router for Strategy Evolution Lab (`/api/evolution/*`).

Strictly paper-only & research-only across all 4 isolated domains:
`INDEX_FNO` | `EQUITY_SWING` | `NSE_SWING_ENGINE` | `MULTIBAGGER`.
ZERO live broker order placement, modification, or cancellation routes.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select, text

from app.storage.database import SessionLocal
from app.strategy_evolution.context_enricher import bootstrap_historical_memory, seed_domain_governance_and_baselines
from app.strategy_evolution.evolution_engine import evaluate_challenger_walk_forward, run_optuna_parameter_search
from app.strategy_evolution.intelligence import PatternMemoryEngine, check_ollama_status, run_attribution_and_hypotheses
from app.strategy_evolution.live_shadow import (
    is_nse_market_hours,
    open_shadow_paper_signal,
    run_nightly_evolution_cycle,
    run_shadow_observation_tick,
)
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoFailureAttribution,
    EvoHypothesis,
    EvoIngestionReconciliation,
    EvoOpsEvent,
    EvoOpsReport,
    EvoRejectedGraveyard,
    EvoSchedulerJob,
    EvoShadowPosition,
    EvoShadowSession,
    EvoSignalSkipMemory,
    EvoStrategyVersion,
    EvoSystemHeartbeat,
    EvoTradeMemory,
    EvoWorkerLease,
)
from app.strategy_evolution.ops_monitor import (
    collect_ops_monitor_snapshot,
    generate_ops_report,
)
from app.strategy_evolution.spec import (
    ATTRIBUTION_RULES_VERSION,
    DOMAIN_SPECS,
    EVO_ENGINE_VERSION,
    FAILURE_TAXONOMY,
    OPERATIONAL_STATES,
    PIT_FEATURE_SCHEMA,
    PIT_FEATURE_VERSION,
    VALID_DOMAINS,
)

router = APIRouter(prefix="/api/evolution", tags=["strategy-evolution"])


def _safe_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def _validate_domain(domain: str) -> str:
    d = (domain or "").strip().upper()
    if d not in VALID_DOMAINS:
        raise HTTPException(status_code=400, detail=f"Invalid domain '{domain}'. Valid: {list(VALID_DOMAINS)}")
    return d


class BootstrapRequest(BaseModel):
    domains: list[str] | None = None
    max_trades_per_domain: int = Field(default=1200, ge=100, le=5000)
    use_ollama: bool = False


class ChallengerRunRequest(BaseModel):
    domain: str
    strategy_key: str
    patch: dict[str, Any] = Field(default_factory=dict)
    hypothesis_id: str | None = None


class OptunaSearchRequest(BaseModel):
    domain: str
    strategy_key: str
    n_trials: int = Field(default=12, ge=4, le=30)


class NightlyCycleRequest(BaseModel):
    domains: list[str] | None = None
    use_ollama: bool = False


class ShadowSignalRequest(BaseModel):
    domain: str
    strategy_key: str
    symbol: str
    instrument_key: str
    direction: str = "LONG"
    signal_price: float = Field(gt=0)
    stop_loss: float | None = None
    target_price: float | None = None
    quantity: float = Field(default=1.0, gt=0)
    version_id: str | None = None


@router.get("/overview")
def get_evolution_overview() -> dict[str, Any]:
    """Autonomous operations overview across all 4 isolated domains + cross-app intelligence telemetry."""
    with SessionLocal() as s:
        govs = list(s.scalars(select(EvoDomainGovernance)).all())
        if len(govs) < len(VALID_DOMAINS):
            seed_domain_governance_and_baselines(s)
            govs = list(s.scalars(select(EvoDomainGovernance)).all())

        gov_by_dom = {g.domain: g for g in govs}
        domain_cards = []
        total_experiments = 0
        total_memory_trades = 0
        total_skips = 0
        total_hypotheses = 0
        total_graveyard = 0
        total_shadow_open = 0

        for dom in VALID_DOMAINS:
            g = gov_by_dom[dom]
            exp_cnt = int(s.scalar(select(func.count()).select_from(EvoExperiment).where(EvoExperiment.domain == dom)) or 0)
            mem_cnt = int(s.scalar(select(func.count()).select_from(EvoTradeMemory).where(EvoTradeMemory.domain == dom)) or 0)
            sk_cnt = int(s.scalar(select(func.count()).select_from(EvoSignalSkipMemory).where(EvoSignalSkipMemory.domain == dom)) or 0)
            hyp_cnt = int(s.scalar(select(func.count()).select_from(EvoHypothesis).where(EvoHypothesis.domain == dom)) or 0)
            prop_cnt = int(s.scalar(select(func.count()).select_from(EvoHypothesis).where(EvoHypothesis.domain == dom, EvoHypothesis.status == "PROPOSED")) or 0)
            grv_cnt = int(s.scalar(select(func.count()).select_from(EvoRejectedGraveyard).where(EvoRejectedGraveyard.domain == dom)) or 0)
            ver_cnt = int(s.scalar(select(func.count()).select_from(EvoStrategyVersion).where(EvoStrategyVersion.domain == dom)) or 0)
            sh_open = int(s.scalar(select(func.count()).select_from(EvoShadowPosition).where(EvoShadowPosition.domain == dom, EvoShadowPosition.status == "OPEN")) or 0)
            champ = s.get(EvoStrategyVersion, g.active_champion_version_id) if g.active_champion_version_id else None

            total_experiments += exp_cnt
            total_memory_trades += mem_cnt
            total_skips += sk_cnt
            total_hypotheses += hyp_cnt
            total_graveyard += grv_cnt
            total_shadow_open += sh_open

            domain_cards.append({
                "domain": dom,
                "label": DOMAIN_SPECS[dom]["label"],
                "short_label": DOMAIN_SPECS[dom]["short_label"],
                "description": DOMAIN_SPECS[dom]["description"],
                "cost_model_label": DOMAIN_SPECS[dom]["cost_model_label"],
                "is_window": [g.is_start.isoformat(), g.is_end.isoformat()],
                "oos_window": [g.oos_start.isoformat(), g.oos_end.isoformat()],
                "sealed_holdout": [g.sealed_holdout_start.isoformat(), g.sealed_holdout_end.isoformat()],
                "sealed_holdout_uses": g.sealed_holdout_uses,
                "total_trials_logged": g.total_trials_logged,
                "ingested_historical_trials": g.ingested_historical_trials,
                "experiments_stored": exp_cnt,
                "memory_trades": mem_cnt,
                "skipped_signals": sk_cnt,
                "strategy_versions": ver_cnt,
                "hypotheses_total": hyp_cnt,
                "hypotheses_proposed": prop_cnt,
                "graveyard_count": grv_cnt,
                "shadow_open_positions": sh_open,
                "active_champion": {
                    "version_id": champ.version_id,
                    "strategy_key": champ.strategy_key,
                    "display_name": champ.display_name,
                    "version_num": champ.version_num,
                    "status": champ.status,
                } if champ else None,
                "gates": _safe_json(g.gates_json, DOMAIN_SPECS[dom]["gates"]),
            })

        hbs = [
            {
                "component": h.component,
                "status": h.status,
                "execution_state": getattr(h, "execution_state", h.status),
                "worker_id": getattr(h, "worker_id", None),
                "pid": getattr(h, "pid", None),
                "hostname": getattr(h, "hostname", None),
                "software_version": getattr(h, "software_version", EVO_ENGINE_VERSION),
                "current_job": getattr(h, "current_job", None),
                "current_domain": getattr(h, "current_domain", None),
                "last_successful_experiment_id": getattr(h, "last_successful_experiment_id", None),
                "last_error": getattr(h, "last_error", None),
                "consecutive_failures": getattr(h, "consecutive_failures", 0),
                "ws_connection_state": getattr(h, "ws_connection_state", "DISCONNECTED"),
                "last_received_tick_utc": h.last_received_tick_utc.isoformat() if getattr(h, "last_received_tick_utc", None) else None,
                "last_market_data_utc": h.last_market_data_utc.isoformat() if getattr(h, "last_market_data_utc", None) else None,
                "fencing_token": getattr(h, "fencing_token", None),
                "uptime_started_at": h.uptime_started_at.isoformat(),
                "last_heartbeat_at": h.last_heartbeat_at.isoformat(),
                "metrics": _safe_json(h.metrics_json, {}),
                "alert_message": h.alert_message,
            }
            for h in s.scalars(select(EvoSystemHeartbeat)).all()
        ]
        recent_jobs = [
            {
                "job_id": j.job_id,
                "domain": j.domain,
                "job_type": j.job_type,
                "trigger_source": j.trigger_source,
                "status": j.status,
                "started_at": j.started_at.isoformat() if j.started_at else None,
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
                "error_message": j.error_message,
            }
            for j in s.scalars(select(EvoSchedulerJob).order_by(desc(EvoSchedulerJob.created_at)).limit(10)).all()
        ]

        # Cross-app intelligence warehouse counts (proves live integration across all Market Lab modules)
        intel_sources = {
            "chart_pattern_detections": int(s.execute(text("SELECT COUNT(*) FROM chart_pattern_detections")).scalar() or 0),
            "stock_event_records": int(s.execute(text("SELECT COUNT(*) FROM stock_event_records")).scalar() or 0),
            "stock_event_signatures": int(s.execute(text("SELECT COUNT(*) FROM stock_event_signatures")).scalar() or 0),
            "nse_daily_delivery_rows": int(s.execute(text("SELECT COUNT(*) FROM nse_swing_daily_delivery")).scalar() or 0),
            "fii_dii_derivatives_rows": int(s.execute(text("SELECT COUNT(*) FROM research_participant_derivatives_context")).scalar() or 0),
            "sr_reference_levels": int(s.execute(text("SELECT COUNT(*) FROM support_resistance_reference_levels")).scalar() or 0),
            "mb_pit_financial_rows": int(s.execute(text("SELECT COUNT(*) FROM mb_pit_financials")).scalar() or 0),
            "intraday_15m_bars": int(s.execute(text("SELECT COUNT(*) FROM nse_swing_intraday_bars")).scalar() or 0),
        }

        return {
            "engine_version": EVO_ENGINE_VERSION,
            "paper_only_enforced": True,
            "live_broker_order_routes": 0,
            "cadence_mode": "MARKET_SHADOW_AND_NIGHTLY",
            "market_hours_ist_now": is_nse_market_hours(),
            "ollama_status": check_ollama_status(timeout=0.8),
            "totals": {
                "domains": len(VALID_DOMAINS),
                "experiments_stored": total_experiments,
                "memory_trades": total_memory_trades,
                "skipped_signals": total_skips,
                "hypotheses": total_hypotheses,
                "graveyard_dead_ends": total_graveyard,
                "live_shadow_open": total_shadow_open,
            },
            "domains": domain_cards,
            "heartbeats": hbs,
            "recent_jobs": recent_jobs,
            "cross_app_intelligence_sources": intel_sources,
        }


@router.get("/health")
def get_evolution_operational_health() -> dict[str, Any]:
    """Honest operational health API for the standalone Strategy Evolution worker & read-only shadow feed.

    NEVER labels engine LIVE unless fresh ticks are actively flowing during NSE market hours.
    Distinguishes: RUNNING | IDLE | MARKET_CLOSED | CONNECTING | DATA_STALE | DEGRADED | ERROR | STOPPED.
    """
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        lease = s.get(EvoWorkerLease, "evolution_daemon")
        hb = s.get(EvoSystemHeartbeat, "evolution_worker")
        sh = s.get(EvoSystemHeartbeat, "upstox_ws_shadow")

        hb_age_s: float | None = None
        if hb and hb.last_heartbeat_at:
            lt = hb.last_heartbeat_at.astimezone(timezone.utc) if hb.last_heartbeat_at.tzinfo else hb.last_heartbeat_at.replace(tzinfo=timezone.utc)
            hb_age_s = round((now - lt).total_seconds(), 1)

        lease_active = False
        lease_exp_iso = None
        if lease and lease.lease_expires_at:
            le = lease.lease_expires_at.astimezone(timezone.utc) if lease.lease_expires_at.tzinfo else lease.lease_expires_at.replace(tzinfo=timezone.utc)
            lease_exp_iso = le.isoformat()
            lease_active = (lease.status == "ACTIVE" and le > now)

        raw_state = (hb.execution_state if hb else "STOPPED") or "STOPPED"
        if not lease_active or (hb_age_s is not None and hb_age_s > 120):
            honest_state = "STOPPED" if (lease is None or lease.status == "RELEASED") else "DEGRADED"
        else:
            honest_state = raw_state if raw_state in OPERATIONAL_STATES else "IDLE"

        return {
            "paper_only_enforced": True,
            "live_broker_order_routes": 0,
            "worker_alive": bool(lease_active and hb_age_s is not None and hb_age_s <= 120),
            "execution_state": honest_state,
            "valid_states": list(OPERATIONAL_STATES),
            "market_hours_ist_now": is_nse_market_hours(now),
            "worker_id": lease.worker_id if lease else (hb.worker_id if hb else None),
            "pid": lease.pid if lease else (hb.pid if hb else None),
            "hostname": lease.hostname if lease else (hb.hostname if hb else None),
            "software_version": (hb.software_version if hb and hb.software_version else EVO_ENGINE_VERSION),
            "fencing_token": lease.fencing_token if lease else (hb.fencing_token if hb else None),
            "lease_status": lease.status if lease else "NONE",
            "lease_expires_at": lease_exp_iso,
            "started_at": hb.uptime_started_at.isoformat() if hb else None,
            "last_heartbeat_at": hb.last_heartbeat_at.isoformat() if hb else None,
            "heartbeat_age_seconds": hb_age_s,
            "current_job": hb.current_job if hb else None,
            "current_domain": hb.current_domain if hb else None,
            "last_successful_experiment_id": hb.last_successful_experiment_id if hb else None,
            "last_error": hb.last_error if hb else None,
            "consecutive_failures": hb.consecutive_failures if hb else 0,
            "ws_connection_state": (sh.ws_connection_state if sh else (hb.ws_connection_state if hb else "DISCONNECTED")),
            "last_received_tick_utc": (sh.last_received_tick_utc.isoformat() if sh and sh.last_received_tick_utc else None),
            "last_market_data_utc": (sh.last_market_data_utc.isoformat() if sh and sh.last_market_data_utc else None),
            "alert_message": (hb.alert_message if hb else "Standalone worker not started yet."),
            "pit_feature_version": PIT_FEATURE_VERSION,
            "attribution_rules_version": ATTRIBUTION_RULES_VERSION,
            "pit_feature_schema": list(PIT_FEATURE_SCHEMA),
        }


@router.get("/reconciliation")
def get_ingestion_reconciliation(domain: str | None = Query(None)) -> dict[str, Any]:
    """Per-domain & per-source ingestion reconciliation, provenance, deduplication & PIT zero-leak accounting."""
    with SessionLocal() as s:
        stmt = select(EvoIngestionReconciliation)
        if domain and domain != "ALL":
            stmt = stmt.where(EvoIngestionReconciliation.domain == _validate_domain(domain))
        rows = list(s.scalars(stmt.order_by(EvoIngestionReconciliation.domain, EvoIngestionReconciliation.record_kind, EvoIngestionReconciliation.source_name)).all())
        return {
            "total_sources": len(rows),
            "items": [
                {
                    "reconciliation_id": r.reconciliation_id,
                    "domain": r.domain,
                    "source_name": r.source_name,
                    "record_kind": r.record_kind,
                    "source_row_count": r.source_row_count,
                    "deduplicated_available_count": r.deduplicated_available_count,
                    "ingested_count": r.ingested_count,
                    "skipped_count": r.skipped_count,
                    "explicitly_excluded_count": getattr(r, "explicitly_excluded_count", 0),
                    "pending_count": getattr(r, "pending_count", 0),
                    "duplicate_count": r.duplicate_count,
                    "missing_data_count": r.missing_data_count,
                    "pit_leak_violations_count": r.pit_leak_violations_count,
                    "exclusion_reason": getattr(r, "exclusion_reason", None),
                    "arithmetic_exact_check": (
                        r.source_row_count
                        == r.duplicate_count
                        + r.ingested_count
                        + getattr(r, "explicitly_excluded_count", 0)
                        + getattr(r, "pending_count", 0)
                    ),
                    "earliest_ts": r.earliest_ts,
                    "latest_ts": r.latest_ts,
                    "last_successful_ingestion_utc": r.last_successful_ingestion_utc.isoformat() if r.last_successful_ingestion_utc else None,
                    "checkpoint_cursor": r.checkpoint_cursor,
                    "source_provenance": r.source_provenance,
                    "notes": r.notes,
                }
                for r in rows
            ],
        }


@router.get("/badge-summary")
def get_domain_badge_summary() -> dict[str, Any]:
    """Ultra-lightweight summary for compact Evolution Badges inside Backtesting, Options, NSE Swing & Multibagger tabs."""
    with SessionLocal() as s:
        govs = list(s.scalars(select(EvoDomainGovernance)).all())
        if len(govs) < len(VALID_DOMAINS):
            seed_domain_governance_and_baselines(s)
            govs = list(s.scalars(select(EvoDomainGovernance)).all())
        out = {}
        for g in govs:
            mem_cnt = int(s.scalar(select(func.count()).select_from(EvoTradeMemory).where(EvoTradeMemory.domain == g.domain)) or 0)
            prop_cnt = int(s.scalar(select(func.count()).select_from(EvoHypothesis).where(EvoHypothesis.domain == g.domain, EvoHypothesis.status == "PROPOSED")) or 0)
            grv_cnt = int(s.scalar(select(func.count()).select_from(EvoRejectedGraveyard).where(EvoRejectedGraveyard.domain == g.domain)) or 0)
            out[g.domain] = {
                "domain": g.domain,
                "short_label": DOMAIN_SPECS[g.domain]["short_label"],
                "total_trials": g.total_trials_logged,
                "memory_trades": mem_cnt,
                "proposed_hypotheses": prop_cnt,
                "graveyard_blocked": grv_cnt,
                "sealed_holdout_uses": g.sealed_holdout_uses,
            }
        return {"badges": out}


@router.get("/experiments")
def list_evolution_experiments(
    domain: str = Query("INDEX_FNO"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=5, le=100),
    verdict: str | None = Query(None),
) -> dict[str, Any]:
    dom = _validate_domain(domain)
    with SessionLocal() as s:
        stmt = select(EvoExperiment).where(EvoExperiment.domain == dom)
        if verdict and verdict != "ALL":
            stmt = stmt.where(EvoExperiment.verdict == verdict)
        total = int(s.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = list(
            s.scalars(stmt.order_by(desc(EvoExperiment.created_at)).offset((page - 1) * page_size).limit(page_size)).all()
        )
        items = [
            {
                "experiment_id": r.experiment_id,
                "domain": r.domain,
                "strategy_key": r.strategy_key,
                "run_kind": r.run_kind,
                "instrument_scope": r.instrument_scope,
                "timeframe": r.timeframe,
                "start_date": r.start_date.isoformat() if r.start_date else None,
                "end_date": r.end_date.isoformat() if r.end_date else None,
                "split_tag": r.split_tag,
                "total_trades": r.total_trades,
                "skipped_signals": r.skipped_signals,
                "win_rate_pct": r.win_rate_pct,
                "net_return_pct": r.net_return_pct,
                "net_expectancy_pct": r.net_expectancy_pct,
                "cost_2x_expectancy_pct": r.cost_2x_expectancy_pct,
                "placebo_excess_pct": r.placebo_excess_pct,
                "profit_factor": r.profit_factor,
                "max_drawdown_pct": r.max_drawdown_pct,
                "sharpe_ratio": r.sharpe_ratio,
                "oos_to_is_ratio": r.oos_to_is_ratio,
                "positive_wf_folds_pct": r.positive_wf_folds_pct,
                "dsr_score": r.dsr_score,
                "bh_fdr_q": r.bh_fdr_q,
                "pbo_score": r.pbo_score,
                "trial_number_at_eval": r.trial_number_at_eval,
                "verdict": r.verdict,
                "gate_failures": _safe_json(r.gate_failures_json, []),
                "params": _safe_json(r.params_json, {}),
                "duration_ms": r.duration_ms,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
        # Available strategies in this domain for the Experiment Studio dropdown
        strats = [
            {"strategy_key": v.strategy_key, "display_name": v.display_name, "version_num": v.version_num, "status": v.status}
            for v in s.scalars(
                select(EvoStrategyVersion)
                .where(EvoStrategyVersion.domain == dom, EvoStrategyVersion.version_num == 1)
                .order_by(EvoStrategyVersion.strategy_key)
            ).all()
        ]
        return {"domain": dom, "total": total, "page": page, "page_size": page_size, "items": items, "strategies": strats}


@router.get("/memory")
def list_strategy_memory(
    domain: str = Query("INDEX_FNO"),
    outcome: str | None = Query(None),
    cause: str | None = Query(None),
    search: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=5, le=100),
) -> dict[str, Any]:
    dom = _validate_domain(domain)
    with SessionLocal() as s:
        stmt = select(EvoTradeMemory).where(EvoTradeMemory.domain == dom)
        if outcome and outcome != "ALL":
            stmt = stmt.where(EvoTradeMemory.outcome_label == outcome)
        if cause and cause != "ALL":
            stmt = stmt.where(EvoTradeMemory.primary_attribution_code == cause)
        if search and search.strip():
            q = f"%{search.strip().upper()}%"
            stmt = stmt.where(
                (func.upper(EvoTradeMemory.symbol).like(q)) | (func.upper(EvoTradeMemory.strategy_key).like(q))
            )
        total = int(s.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = list(
            s.scalars(stmt.order_by(desc(EvoTradeMemory.entry_date)).offset((page - 1) * page_size).limit(page_size)).all()
        )
        mem_ids = [r.memory_id for r in rows]
        attrs = {
            a.memory_id: a
            for a in s.scalars(select(EvoFailureAttribution).where(EvoFailureAttribution.memory_id.in_(mem_ids))).all()
        } if mem_ids else {}

        trades = []
        for r in rows:
            a = attrs.get(r.memory_id)
            trades.append({
                "memory_id": r.memory_id,
                "domain": r.domain,
                "strategy_key": r.strategy_key,
                "execution_mode": r.execution_mode,
                "symbol": r.symbol,
                "sector": r.sector,
                "direction": r.direction,
                "timeframe": r.timeframe,
                "entry_date": r.entry_date.isoformat(),
                "exit_date": r.exit_date.isoformat() if r.exit_date else None,
                "actual_entry_price": r.actual_entry_price,
                "actual_exit_price": r.actual_exit_price,
                "gross_pnl_inr": r.gross_pnl_inr,
                "charges_and_slippage_inr": r.charges_and_slippage_inr,
                "net_pnl_inr": r.net_pnl_inr,
                "net_return_pct": r.net_return_pct,
                "r_multiple": r.r_multiple,
                "mfe_r": r.mfe_r,
                "mae_r": r.mae_r,
                "holding_bars": r.holding_bars,
                "outcome_label": r.outcome_label,
                "exit_reason": r.exit_reason,
                "primary_cause": r.primary_attribution_code,
                "secondary_causes": _safe_json(a.secondary_causes_json, []) if a else [],
                "cause_evidence": _safe_json(a.evidence_json, {}).get("cause_evidence", {}) if a else {},
                "attribution_confidence": getattr(a, "attribution_confidence", 0.5) if a else 0.5,
                "confidence_tier": getattr(a, "confidence_tier", "MEDIUM") if a else "MEDIUM",
                "rules_version": getattr(a, "rules_version", ATTRIBUTION_RULES_VERSION) if a else ATTRIBUTION_RULES_VERSION,
                "similar_count": a.similar_count if a else 0,
                "independent_episodes": getattr(a, "independent_episodes", 0) if a else 0,
                "effective_sample_size": getattr(a, "effective_sample_size", 0.0) if a else 0.0,
                "similar_loss_rate_pct": a.similar_loss_rate_pct if a else None,
                "sample_reliability": a.sample_reliability if a else "SMALL_SAMPLE_UNRELIABLE",
                "ai_explanation": a.ai_explanation if a else None,
                "pit_context": _safe_json(r.pit_context_json, {}),
            })

        # Also return rejected graveyard + skipped signal summary for this domain
        graveyard = [
            {
                "graveyard_id": g.graveyard_id,
                "strategy_key": g.strategy_key,
                "fingerprint_hash": g.fingerprint_hash,
                "summary": g.summary,
                "failure_reasons": _safe_json(g.failure_reasons_json, []),
                "times_blocked": g.times_blocked,
                "created_at": g.created_at.isoformat(),
            }
            for g in s.scalars(
                select(EvoRejectedGraveyard).where(EvoRejectedGraveyard.domain == dom).order_by(desc(EvoRejectedGraveyard.created_at)).limit(40)
            ).all()
        ]
        skip_reasons = [
            {"skip_reason": r[0], "count": int(r[1])}
            for r in s.execute(
                select(EvoSignalSkipMemory.skip_reason, func.count())
                .where(EvoSignalSkipMemory.domain == dom)
                .group_by(EvoSignalSkipMemory.skip_reason)
                .order_by(desc(func.count()))
                .limit(12)
            ).all()
        ]
        return {
            "domain": dom,
            "total": total,
            "page": page,
            "page_size": page_size,
            "trades": trades,
            "graveyard": graveyard,
            "skip_reasons": skip_reasons,
        }


@router.get("/memory/{memory_id}/similar")
def get_similar_historical_scenarios(memory_id: str, top_k: int = Query(35, ge=5, le=100)) -> dict[str, Any]:
    """Pattern Memory k-NN lookup for any stored trade (returns Wilson CI & n>=30 sample guard)."""
    with SessionLocal() as s:
        rec = s.get(EvoTradeMemory, memory_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Trade memory record not found.")
        vec = _safe_json(rec.context_vector_json, [])
        pm = PatternMemoryEngine(s, rec.domain).fit(max_records=4000)
        sim = pm.query_similar(vec, exclude_memory_id=rec.memory_id, top_k=top_k)
        return {
            "memory_id": rec.memory_id,
            "domain": rec.domain,
            "symbol": rec.symbol,
            "strategy_key": rec.strategy_key,
            "entry_date": rec.entry_date.isoformat(),
            "outcome_label": rec.outcome_label,
            "net_return_pct": rec.net_return_pct,
            "pit_context": _safe_json(rec.pit_context_json, {}),
            "pattern_memory": sim,
        }


@router.get("/failure-intelligence")
def get_failure_intelligence(domain: str = Query("INDEX_FNO")) -> dict[str, Any]:
    """18-Cause Failure/Success Attribution breakdown + IS-mined Hypotheses queue."""
    dom = _validate_domain(domain)
    with SessionLocal() as s:
        cause_rows = s.execute(
            select(
                EvoTradeMemory.primary_attribution_code,
                EvoTradeMemory.outcome_label,
                func.count(),
                func.avg(EvoTradeMemory.net_return_pct),
                func.avg(EvoTradeMemory.mfe_r),
                func.avg(EvoTradeMemory.mae_r),
            )
            .where(EvoTradeMemory.domain == dom)
            .group_by(EvoTradeMemory.primary_attribution_code, EvoTradeMemory.outcome_label)
            .order_by(desc(func.count()))
        ).all()

        causes_summary = []
        for code, outc, cnt, avg_ret, avg_mfe, avg_mae in cause_rows:
            meta = FAILURE_TAXONOMY.get(code or "", {"label": code or "Unattributed", "category": "OTHER", "description": ""})
            causes_summary.append({
                "cause_code": code or "UNATTRIBUTED",
                "label": meta["label"],
                "category": meta["category"],
                "description": meta["description"],
                "outcome_label": outc,
                "count": int(cnt),
                "avg_net_return_pct": round(float(avg_ret or 0.0), 2),
                "avg_mfe_r": round(float(avg_mfe), 2) if avg_mfe is not None else None,
                "avg_mae_r": round(float(avg_mae), 2) if avg_mae is not None else None,
            })

        hyps = [
            {
                "hypothesis_id": h.hypothesis_id,
                "domain": h.domain,
                "strategy_key": h.strategy_key,
                "title": h.title,
                "rationale": h.rationale,
                "target_cause_code": h.target_cause_code,
                "proposed_mutation_type": h.proposed_mutation_type,
                "proposed_patch": _safe_json(h.proposed_patch_json, {}),
                "supporting_sample_n": h.supporting_sample_n,
                "cluster_loss_rate_pct": h.cluster_loss_rate_pct,
                "baseline_loss_rate_pct": h.baseline_loss_rate_pct,
                "p_value_is": h.p_value_is,
                "priority_score": h.priority_score,
                "status": h.status,
                "linked_experiment_id": h.linked_experiment_id,
                "ollama_notes": h.ollama_notes,
                "created_at": h.created_at.isoformat(),
            }
            for h in s.scalars(
                select(EvoHypothesis).where(EvoHypothesis.domain == dom).order_by(desc(EvoHypothesis.priority_score)).limit(50)
            ).all()
        ]
        return {"domain": dom, "causes_breakdown": causes_summary, "hypotheses": hyps}


@router.get("/evolution-lineage")
def get_evolution_lineage(domain: str = Query("INDEX_FNO")) -> dict[str, Any]:
    """Champion-Challenger version history & side-by-side comparison per domain."""
    dom = _validate_domain(domain)
    with SessionLocal() as s:
        gov = s.get(EvoDomainGovernance, dom)
        versions = list(
            s.scalars(
                select(EvoStrategyVersion)
                .where(EvoStrategyVersion.domain == dom)
                .order_by(desc(EvoStrategyVersion.version_num), desc(EvoStrategyVersion.created_at))
                .limit(100)
            ).all()
        )
        v_ids = [v.version_id for v in versions]
        exps = {}
        if v_ids:
            for e in s.scalars(select(EvoExperiment).where(EvoExperiment.version_id.in_(v_ids)).order_by(desc(EvoExperiment.created_at))).all():
                if e.version_id not in exps:
                    exps[e.version_id] = e
        items = []
        for v in versions:
            e = exps.get(v.version_id)
            items.append({
                "version_id": v.version_id,
                "strategy_key": v.strategy_key,
                "display_name": v.display_name,
                "version_num": v.version_num,
                "parent_version_id": v.parent_version_id,
                "status": v.status,
                "is_active_champion": bool(gov and gov.active_champion_version_id == v.version_id),
                "rule_patch": _safe_json(v.rule_patch_json, {}),
                "promotion_reason": v.promotion_reason,
                "created_at": v.created_at.isoformat(),
                "latest_eval": {
                    "experiment_id": e.experiment_id,
                    "verdict": e.verdict,
                    "total_trades": e.total_trades,
                    "win_rate_pct": e.win_rate_pct,
                    "net_expectancy_pct": e.net_expectancy_pct,
                    "cost_2x_expectancy_pct": e.cost_2x_expectancy_pct,
                    "max_drawdown_pct": e.max_drawdown_pct,
                    "dsr_score": e.dsr_score,
                    "bh_fdr_q": e.bh_fdr_q,
                    "pbo_score": e.pbo_score,
                    "gate_failures": _safe_json(e.gate_failures_json, []),
                } if e else None,
            })
        return {
            "domain": dom,
            "active_champion_version_id": gov.active_champion_version_id if gov else None,
            "total_trials_logged": gov.total_trials_logged if gov else 0,
            "sealed_holdout": [gov.sealed_holdout_start.isoformat(), gov.sealed_holdout_end.isoformat()] if gov else None,
            "sealed_holdout_uses": gov.sealed_holdout_uses if gov else 0,
            "versions": items,
        }


@router.get("/shadow")
def get_live_shadow_state(domain: str | None = Query(None)) -> dict[str, Any]:
    """Read-only Live Shadow Trading state, simulated positions & scheduler job history."""
    with SessionLocal() as s:
        sessions = [
            {
                "session_id": x.session_id,
                "session_date": x.session_date.isoformat(),
                "feed_mode": x.feed_mode,
                "status": x.status,
                "subscribed_instruments_count": x.subscribed_instruments_count,
                "ticks_received": x.ticks_received,
                "signals_generated": x.signals_generated,
                "positions_opened": x.positions_opened,
                "positions_closed": x.positions_closed,
                "reconnect_count": x.reconnect_count,
                "last_tick_utc": x.last_tick_utc.isoformat() if x.last_tick_utc else None,
                "notes": x.notes,
            }
            for x in s.scalars(select(EvoShadowSession).order_by(desc(EvoShadowSession.started_at)).limit(10)).all()
        ]
        p_stmt = select(EvoShadowPosition)
        if domain and domain != "ALL":
            p_stmt = p_stmt.where(EvoShadowPosition.domain == _validate_domain(domain))
        positions = [
            {
                "position_id": p.position_id,
                "domain": p.domain,
                "strategy_key": p.strategy_key,
                "symbol": p.symbol,
                "instrument_key": p.instrument_key,
                "direction": p.direction,
                "status": p.status,
                "signal_time_utc": p.signal_time_utc.isoformat(),
                "signal_price": p.signal_price,
                "simulated_fill_price": p.simulated_fill_price,
                "stop_loss": p.stop_loss,
                "target_price": p.target_price,
                "quantity": p.quantity,
                "latest_ltp": p.latest_ltp,
                "mfe_pct": p.mfe_pct,
                "mae_pct": p.mae_pct,
                "estimated_slippage_inr": p.estimated_slippage_inr,
                "estimated_charges_inr": p.estimated_charges_inr,
                "unrealized_or_net_pnl_inr": p.unrealized_or_net_pnl_inr,
                "net_return_pct": p.net_return_pct,
                "exit_price": p.exit_price,
                "exit_reason": p.exit_reason,
                "linked_memory_id": p.linked_memory_id,
            }
            for p in s.scalars(p_stmt.order_by(desc(EvoShadowPosition.signal_time_utc)).limit(80)).all()
        ]
        return {
            "paper_only_enforced": True,
            "market_hours_ist_now": is_nse_market_hours(),
            "sessions": sessions,
            "positions": positions,
        }


@router.post("/bootstrap")
def trigger_memory_bootstrap(req: BootstrapRequest) -> dict[str, Any]:
    """Ingest existing historical runs across domains into `evo_*` + run attribution & hypothesis mining."""
    with SessionLocal() as s:
        ing = bootstrap_historical_memory(s, domains=req.domains, max_trades_per_domain=req.max_trades_per_domain)
        attr = {}
        for dom in (req.domains or list(VALID_DOMAINS)):
            if dom in VALID_DOMAINS:
                attr[dom] = run_attribution_and_hypotheses(s, domain=dom, use_ollama=req.use_ollama)
        return {"status": "COMPLETED", "ingest": ing, "intelligence": attr}


@router.post("/run-challenger")
def trigger_challenger_eval(req: ChallengerRunRequest) -> dict[str, Any]:
    dom = _validate_domain(req.domain)
    with SessionLocal() as s:
        return evaluate_challenger_walk_forward(
            s,
            domain=dom,
            strategy_key=req.strategy_key,
            patch=req.patch,
            hypothesis_id=req.hypothesis_id,
        )


@router.post("/run-optuna")
def trigger_optuna_search(req: OptunaSearchRequest) -> dict[str, Any]:
    dom = _validate_domain(req.domain)
    with SessionLocal() as s:
        return run_optuna_parameter_search(s, domain=dom, strategy_key=req.strategy_key, n_trials=req.n_trials)


@router.post("/run-nightly-cycle")
def trigger_nightly_cycle(req: NightlyCycleRequest) -> dict[str, Any]:
    with SessionLocal() as s:
        return run_nightly_evolution_cycle(s, domains=req.domains, trigger_source="ON_DEMAND", use_ollama=req.use_ollama)


@router.post("/shadow/tick")
def trigger_shadow_tick() -> dict[str, Any]:
    with SessionLocal() as s:
        return run_shadow_observation_tick(s)


@router.post("/shadow/signal")
def create_shadow_signal(req: ShadowSignalRequest) -> dict[str, Any]:
    dom = _validate_domain(req.domain)
    with SessionLocal() as s:
        pos = open_shadow_paper_signal(
            s,
            domain=dom,
            strategy_key=req.strategy_key,
            symbol=req.symbol,
            instrument_key=req.instrument_key,
            direction=req.direction,
            signal_price=req.signal_price,
            stop_loss=req.stop_loss,
            target_price=req.target_price,
            quantity=req.quantity,
            version_id=req.version_id,
        )
        return {"status": "OPENED_PAPER_SHADOW", "position_id": pos.position_id, "simulated_fill_price": pos.simulated_fill_price}


@router.get("/ops/monitor")
def get_ops_research_monitor() -> dict[str, Any]:
    """24/7 Operations & Research Monitor measuring all 10 operational & integrity dimensions."""
    with SessionLocal() as s:
        return collect_ops_monitor_snapshot(s)


@router.get("/ops/reports")
def list_ops_reports(
    report_kind: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    include_markdown: bool = Query(False),
) -> dict[str, Any]:
    """List automated Daily Research Reports & Weekly Strategy-Evolution Reports."""
    with SessionLocal() as s:
        stmt = select(EvoOpsReport)
        if report_kind and report_kind.upper() in ("DAILY", "WEEKLY"):
            stmt = stmt.where(EvoOpsReport.report_kind == report_kind.upper())
        rows = list(s.scalars(stmt.order_by(desc(EvoOpsReport.generated_at_utc)).limit(limit)).all())
        return {
            "total": len(rows),
            "items": [
                {
                    "report_id": r.report_id,
                    "report_kind": r.report_kind,
                    "period_key": r.period_key,
                    "title": r.title,
                    "window_start_utc": r.window_start_utc.isoformat() if r.window_start_utc else None,
                    "window_end_utc": r.window_end_utc.isoformat() if r.window_end_utc else None,
                    "integrity_clean": r.integrity_clean,
                    "uptime_pct": r.uptime_pct,
                    "restart_count": r.restart_count,
                    "genuine_ticks_count": r.genuine_ticks_count,
                    "experiments_succeeded": r.experiments_succeeded,
                    "experiments_failed": r.experiments_failed,
                    "artifact_md_path": r.artifact_md_path,
                    "artifact_json_path": r.artifact_json_path,
                    "generated_by_worker": r.generated_by_worker,
                    "generated_at_utc": r.generated_at_utc.isoformat() if r.generated_at_utc else None,
                    **({"markdown_body": r.markdown_body} if include_markdown else {}),
                }
                for r in rows
            ],
        }


@router.post("/ops/reports/generate")
def trigger_ops_report_generation(
    report_kind: str = Query("DAILY"),
    force: bool = Query(True),
) -> dict[str, Any]:
    """Generate/refresh a Daily Research Report or Weekly Strategy-Evolution Report on demand."""
    kind = report_kind.strip().upper()
    if kind not in ("DAILY", "WEEKLY"):
        raise HTTPException(status_code=400, detail="report_kind must be DAILY or WEEKLY")
    with SessionLocal() as s:
        return generate_ops_report(s, report_kind=kind, force=force, worker_id="api_on_demand")
