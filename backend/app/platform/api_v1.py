"""Workstream 6.3 — Versioned Unified Application APIs (`/api/v1`) with RBAC, Pagination & Audit Log.

STRICT V1 GUARANTEES:
- Strictly paper-only: ZERO live broker order placement, modification, cancellation, or fund routes!
- Server-side pagination (`limit <= 200`) across all collection routes.
- ISO 8601 UTC timestamps, explicit currency/unit metadata, config manifest checksums & correlation IDs.
- All mutations require RBAC authorization (`ANALYST` / `OPERATOR` / `APPROVER` / `ADMIN`) and write
  secret-redacted immutable audit rows to `platform_audit_events`.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from app import config as app_config
from app.services.nse_swing.cache_service import nse_swing_cache
from app.services.nse_swing.freshness_service import MarketDataFreshnessService
from app.market_features.models import (
    FeatureCalculationRun,
    IndexDailyFeatureSnapshot,
    MarketBreadthSnapshot,
    MarketRegimeSnapshot,
)
from app.platform.backtesting import FillFidelityLevel, Phase6BacktestService
from app.platform.config import build_unified_config_manifest, load_phase6_config
from app.platform.models import (
    PlatformAuditEvent,
    PlatformBacktestEquityPoint,
    PlatformBacktestExperiment,
    PlatformConfigProposal,
    PlatformDailyRun,
    PlatformDailyRunPartition,
    PlatformSystemAlert,
)
from app.platform.orchestrator import DailyPlatformOrchestrator
from app.platform.security import (
    Permission,
    record_audit_event,
    redact_secrets,
    resolve_actor_and_authorize,
    sanitize_untrusted_text,
)
from app.research.models import (
    ResearchBulkBlockDeal,
    ResearchEventCluster,
    ResearchReportSnapshot,
    ResearchRestrictionSnapshot,
    ResearchRun,
    ResearchSourceFetchRun,
    ResearchSourceRegistry,
)
from app.research.sources import sync_source_registry
from app.screening.models import ScreeningRun, StockScreeningResult
from app.services.nse_swing.models import NseSwingDailyStockBar, NseSwingInstrument
from app.storage.database import SessionLocal, ping_database
from app.trading.contracts import CLOSED_POSITION_STATUSES, OPEN_POSITION_STATUSES
from app.trading.models import TradingPaperPosition, TradingPlanSnapshot
from app.trading.service import Phase5TradingService

router = APIRouter()


def _meta(payload: dict[str, Any], *, correlation_id: str | None = None) -> dict[str, Any]:
    manifest = build_unified_config_manifest()
    p6 = load_phase6_config()
    return {
        "api_version": "v1",
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "timezone": "Asia/Kolkata",
        "currency": "INR",
        "paper_trading_only": True,
        "live_order_execution_enabled": False,
        "config_manifest_hash": manifest["manifest_hash"],
        "release_config_version": p6.version,
        "app_build_id": app_config.APP_BUILD_ID,
        "correlation_id": correlation_id,
        **payload,
    }


def _f(v: Decimal | float | None) -> float | None:
    return float(v) if v is not None else None


# =============================================================================
# 1. System Health, Data Health & Configurations (Section 3.1)
# =============================================================================


@router.get("/system/health")
def v1_system_health(request: Request) -> Response:
    """Readiness & health summary distinguishing app-alive from DB/pipeline readiness; zero secrets."""
    def _load() -> dict[str, Any]:
        db_ok = False
        try:
            db_ok = bool(ping_database())
        except Exception:
            db_ok = False

        with SessionLocal() as s:
            latest_run = s.scalar(
                select(PlatformDailyRun).order_by(desc(PlatformDailyRun.session_date), desc(PlatformDailyRun.started_at)).limit(1)
            )
            open_crit = int(
                s.scalar(
                    select(func.count(PlatformSystemAlert.id)).where(
                        PlatformSystemAlert.severity == "CRITICAL",
                        PlatformSystemAlert.resolved_at.is_(None),
                    )
                )
                or 0
            )
            dlq_cnt = int(
                s.scalar(
                    select(func.count(PlatformDailyRunPartition.id)).where(
                        PlatformDailyRunPartition.status == "DEAD_LETTER"
                    )
                )
                or 0
            )
            freshness = MarketDataFreshnessService(session_factory=SessionLocal).evaluate(s) if db_ok else None

        p5_port = Phase5TradingService(session_factory=SessionLocal).get_portfolio_summary()
        pipeline_ready = db_ok and open_crit == 0
        return _meta(
            {
                "app_alive": True,
                "database_ready": db_ok,
                "pipeline_ready": pipeline_ready,
                "environment": app_config.APP_ENV,
                "market_data_mode": app_config.MARKET_DATA_MODE,
                "monitor_mode": p5_port.get("monitor_mode"),
                "open_critical_alerts": open_crit,
                "dead_letter_partitions": dlq_cnt,
                "freshness": freshness,
                "cache": {
                    "backend_mode": nse_swing_cache.backend_mode,
                    "hit_ratio_pct": nse_swing_cache.get_stats().get("hit_ratio_pct", 0.0),
                },
                "latest_daily_run": (
                    {
                        "run_id": latest_run.id,
                        "session_date": latest_run.session_date.isoformat(),
                        "status": latest_run.status,
                        "terminal_coverage_pct": latest_run.terminal_coverage_pct,
                        "data_completeness_pct": latest_run.data_completeness_pct,
                    }
                    if latest_run
                    else None
                ),
            }
        )

    return nse_swing_cache.build_http_response(
        request, "system_health", {"ep": "v1_system_health"}, _load, tags=["system_health", "freshness"]
    )


@router.get("/data/health")
def v1_data_health(request: Request) -> Response:
    """Source freshness, licensing register, dead-letter partitions, market-data freshness & operational alerts."""
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            reg_map = sync_source_registry(s, config_version="4.0.0")
            s.commit()
            sources = []
            for code, r in reg_map.items():
                last = s.scalar(
                    select(ResearchSourceFetchRun)
                    .where(ResearchSourceFetchRun.source_code == code)
                    .order_by(desc(ResearchSourceFetchRun.fetch_started_at))
                    .limit(1)
                )
                sources.append(
                    {
                        "source_code": r.source_code,
                        "source_name": r.source_name,
                        "source_tier": r.source_tier,
                        "source_owner": r.source_owner,
                        "license_status": r.license_status,
                        "redistribution_allowed": r.redistribution_allowed,
                        "freshness_sla_minutes": r.freshness_sla_minutes,
                        "rate_limit_rps": r.rate_limit_rps,
                        "required_for_clearance": r.required_for_clearance,
                        "latest_status": last.status if last else "NOT_CONFIGURED",
                        "latest_complete": bool(last.is_complete) if last else False,
                        "latest_session": last.session_date.isoformat() if last else None,
                        "latest_error": redact_secrets(last.redacted_error_detail) if last else None,
                    }
                )
            failed_parts = s.scalars(
                select(PlatformDailyRunPartition)
                .where(PlatformDailyRunPartition.status.in_(["FAILED_RETRYABLE", "DEAD_LETTER"]))
                .order_by(desc(PlatformDailyRunPartition.updated_at))
                .limit(100)
            ).all()
            alerts = s.scalars(
                select(PlatformSystemAlert)
                .order_by(desc(PlatformSystemAlert.last_seen_at))
                .limit(100)
            ).all()
            freshness = MarketDataFreshnessService(session_factory=SessionLocal).evaluate(s)

        return _meta(
            {
                "freshness": freshness,
                "sources": sources,
                "failed_or_dead_letter_partitions": [
                    {
                        "partition_id": p.id,
                        "daily_run_id": p.daily_run_id,
                        "phase_name": p.phase_name,
                        "partition_key": p.partition_key,
                        "status": p.status,
                        "attempt_count": p.attempt_count,
                        "max_attempts": p.max_attempts,
                        "last_error": redact_secrets(p.last_error_redacted),
                        "updated_at": p.updated_at.isoformat(),
                    }
                    for p in failed_parts
                ],
                "alerts": [
                    {
                        "alert_id": a.id,
                        "severity": a.severity,
                        "alert_code": a.alert_code,
                        "run_id": a.run_id,
                        "provider": a.provider,
                        "affected_count": a.affected_count,
                        "message": redact_secrets(a.message),
                        "operator_action": a.operator_action,
                        "first_seen_at": a.first_seen_at.isoformat(),
                        "last_seen_at": a.last_seen_at.isoformat(),
                        "resolved_at": a.resolved_at.isoformat() if a.resolved_at else None,
                    }
                    for a in alerts
                ],
            }
        )

    return nse_swing_cache.build_http_response(
        request, "system_data_health", {"ep": "v1_data_health"}, _load, tags=["system_data_health", "freshness", "research_sources"]
    )


@router.get("/configurations")
def v1_configurations(request: Request) -> Response:
    """Read-only active 6-config manifest with checksums + staged change proposals."""
    def _load() -> dict[str, Any]:
        manifest = build_unified_config_manifest()
        p6 = load_phase6_config()
        with SessionLocal() as s:
            props = s.scalars(select(PlatformConfigProposal).order_by(desc(PlatformConfigProposal.created_at)).limit(100)).all()
        return _meta(
            {
                "manifest": manifest,
                "scope_guards": p6.scope_guards,
                "paper_validation_policy": p6.paper_validation,
                "performance_targets": p6.performance_targets,
                "proposals": [
                    {
                        "proposal_id": pr.id,
                        "config_id": pr.config_id,
                        "current_version": pr.current_version,
                        "proposed_version": pr.proposed_version,
                        "current_checksum": pr.current_checksum,
                        "proposed_checksum": pr.proposed_checksum,
                        "diff_summary": pr.diff_summary,
                        "proposed_by": pr.proposed_by,
                        "reason": pr.reason,
                        "status": pr.status,
                        "approved_by": pr.approved_by,
                        "promoted_at": pr.promoted_at.isoformat() if pr.promoted_at else None,
                        "created_at": pr.created_at.isoformat(),
                    }
                    for pr in props
                ],
            }
        )

    return nse_swing_cache.build_http_response(
        request, "system_config", {"ep": "v1_configurations"}, _load, tags=["system_config"]
    )


# =============================================================================
# 2. Daily Scans, Market Overview, Screener, Candidates, Rejections & CSV Export
# =============================================================================


@router.get("/scans")
def v1_list_scans(
    request: Request,
    session_date: str | None = Query(default=None),
    status: str | None = Query(default=None),
    config_hash: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Response:
    def _load() -> dict[str, Any]:
        orch = DailyPlatformOrchestrator(session_factory=SessionLocal)
        with SessionLocal() as s:
            q = select(PlatformDailyRun)
            if session_date:
                q = q.where(PlatformDailyRun.session_date == date.fromisoformat(session_date))
            if status:
                q = q.where(PlatformDailyRun.status == status.strip().upper())
            if config_hash:
                q = q.where(PlatformDailyRun.config_manifest_hash.startswith(config_hash.strip()))
            total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
            rows = s.scalars(
                q.order_by(desc(PlatformDailyRun.session_date), desc(PlatformDailyRun.started_at)).offset(offset).limit(limit)
            ).all()
            items = [orch._serialize_run(s, r) for r in rows]
        return _meta({"total": total, "limit": limit, "offset": offset, "items": items})

    return nse_swing_cache.build_http_response(
        request,
        "system_scans",
        {"ep": "v1_scans", "session_date": session_date, "status": status, "config_hash": config_hash, "limit": limit, "offset": offset},
        _load,
        tags=["system_scans", "latest_scan"],
    )


@router.get("/scans/{run_id}")
def v1_scan_detail(run_id: str) -> dict[str, Any]:
    orch = DailyPlatformOrchestrator(session_factory=SessionLocal)
    with SessionLocal() as s:
        r = s.get(PlatformDailyRun, run_id)
        if r is None:
            raise HTTPException(status_code=404, detail=f"Daily scan run '{run_id}' not found.")
        return _meta({"scan": orch._serialize_run(s, r)})


@router.get("/scans/{run_id}/securities")
def v1_scan_securities(
    run_id: str,
    status: str | None = Query(default=None),
    index_code: str | None = Query(default=None, alias="index"),
    clearance: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Full terminal-state ledger for a daily run (candidates, watchlist, rejected, blocked, incomplete)."""
    with SessionLocal() as s:
        run = s.get(PlatformDailyRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Daily scan run '{run_id}' not found.")
        p3_id = run.phase3_final_run_id or run.phase3_provisional_run_id
        if not p3_id:
            return _meta({"run_id": run_id, "total": 0, "limit": limit, "offset": offset, "items": []})

        q = select(StockScreeningResult).where(StockScreeningResult.screening_run_id == p3_id)
        if status:
            q = q.where(StockScreeningResult.outcome_status == status.strip().upper())
        rows = s.scalars(
            q.order_by(
                StockScreeningResult.rank.asc().nulls_last(),
                desc(StockScreeningResult.final_score_out_of_100),
                StockScreeningResult.symbol.asc(),
            )
        ).all()

        # Attach Phase 4 clearance map in O(1)
        p4_map: dict[str, ResearchReportSnapshot] = {}
        if run.phase4_run_id:
            for snap in s.scalars(
                select(ResearchReportSnapshot).where(ResearchReportSnapshot.research_run_id == run.phase4_run_id)
            ).all():
                p4_map[snap.security_id] = snap

        items = []
        for r in rows:
            idx_list = json.loads(r.index_memberships_json or "[]")
            if index_code and index_code.strip().upper() not in idx_list:
                continue
            p4 = p4_map.get(r.security_id)
            clr = p4.clearance_state if p4 else "UNRESOLVED"
            if clearance and clr != clearance.strip().upper():
                continue
            if search:
                needle = search.strip().lower()
                if needle not in r.symbol.lower() and needle not in (r.company_name or "").lower():
                    continue
            items.append(
                {
                    "security_id": r.security_id,
                    "symbol": r.symbol,
                    "company_name": r.company_name,
                    "index_memberships": idx_list,
                    "outcome_status": r.outcome_status,
                    "rank": r.rank,
                    "provisional_score_90": _f(r.provisional_score_points),
                    "final_score_100": _f(r.final_score_out_of_100),
                    "score_band": r.score_band,
                    "clearance_state": clr,
                    "fno_applicability": p4.fno_applicability if p4 else "UNKNOWN",
                    "source_coverage_pct": p4.source_coverage_pct if p4 else None,
                    "primary_reason_code": r.primary_reason_code,
                    "decision_summary": r.decision_summary,
                }
            )
        total = len(items)
        page = items[offset : offset + limit]
    return _meta({"run_id": run_id, "session_date": run.session_date.isoformat(), "total": total, "limit": limit, "offset": offset, "items": page})


@router.get("/scans/{run_id}/export.csv", response_class=PlainTextResponse)
def v1_export_scan_csv(
    run_id: str,
    status: str | None = Query(default=None),
) -> PlainTextResponse:
    """Reproducible CSV export containing run_id, as_of, config_hash, units, states and reason codes."""
    data = v1_scan_securities(
        run_id,
        status=status,
        index_code=None,
        clearance=None,
        search=None,
        limit=200,
        offset=0,
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "run_id", "session_date", "as_of_utc", "config_manifest_hash", "symbol", "company_name",
        "indices", "outcome_status", "rank", "provisional_score_90", "final_score_100",
        "clearance_state", "fno_applicability", "primary_reason_code", "decision_summary",
    ])
    for item in data["items"]:
        w.writerow([
            run_id,
            data.get("session_date"),
            data.get("as_of_utc"),
            data.get("config_manifest_hash"),
            item["symbol"],
            item["company_name"],
            "|".join(item["index_memberships"]),
            item["outcome_status"],
            item["rank"] if item["rank"] is not None else "",
            item["provisional_score_90"] if item["provisional_score_90"] is not None else "",
            item["final_score_100"] if item["final_score_100"] is not None else "",
            item["clearance_state"],
            item["fno_applicability"],
            item["primary_reason_code"] or "",
            item["decision_summary"] or "",
        ])
    return PlainTextResponse(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="nse_swing_scan_{run_id[:10]}.csv"'},
    )


@router.get("/market/overview")
def v1_market_overview(session_date: str | None = Query(default=None)) -> dict[str, Any]:
    """Market regime, all 10 configured Nifty indices, breadth & latest daily run summary."""
    with SessionLocal() as s:
        q = select(FeatureCalculationRun)
        if session_date:
            q = q.where(FeatureCalculationRun.session_date == date.fromisoformat(session_date))
        p2_run = s.scalar(q.order_by(desc(FeatureCalculationRun.session_date), desc(FeatureCalculationRun.created_at)).limit(1))
        latest_daily = s.scalar(
            select(PlatformDailyRun).order_by(desc(PlatformDailyRun.session_date), desc(PlatformDailyRun.started_at)).limit(1)
        )
        if p2_run is None:
            return _meta({"has_market_data": False, "regime": None, "indices": [], "latest_daily_run": None})

        regime = s.scalar(select(MarketRegimeSnapshot).where(MarketRegimeSnapshot.calculation_run_id == p2_run.id))
        breadth = s.scalar(
            select(MarketBreadthSnapshot).where(
                MarketBreadthSnapshot.calculation_run_id == p2_run.id,
                MarketBreadthSnapshot.scope == "SELECTED_UNIVERSE",
            )
        )
        idx_rows = s.scalars(
            select(IndexDailyFeatureSnapshot)
            .where(IndexDailyFeatureSnapshot.calculation_run_id == p2_run.id)
            .order_by(desc(IndexDailyFeatureSnapshot.return_5d), IndexDailyFeatureSnapshot.index_code.asc())
        ).all()

        return _meta(
            {
                "has_market_data": True,
                "session_date": p2_run.session_date.isoformat(),
                "phase2_run_id": p2_run.id,
                "india_vix_used": False,
                "regime": (
                    {
                        "market_regime": regime.regime,
                        "pct_above_ema20": _f(breadth.pct_above_ema20) if breadth else None,
                        "advance_count": breadth.advances if breadth else None,
                        "decline_count": breadth.declines if breadth else None,
                        "advance_decline_ratio": _f(breadth.advance_decline_ratio) if breadth else None,
                        "breadth_denominator": breadth.valid_constituent_count if breadth else None,
                        "breadth_coverage_pct": breadth.coverage_pct if breadth else None,
                        "explanation": regime.evidence_text,
                    }
                    if regime
                    else None
                ),
                "indices": [
                    {
                        "index_code": ix.index_code,
                        "display_name": ix.display_name,
                        "index_kind": ix.index_kind,
                        "leadership_rank": idx_pos + 1,
                        "close": _f(ix.close),
                        "return_1d": _f(ix.return_1d),
                        "return_5d": _f(ix.return_5d),
                        "rs_vs_nifty_5d": _f(ix.rs_vs_nifty_5d),
                        "close_above_ema20": ix.close_above_ema20,
                        "overall_status": ix.overall_status,
                        "feature_coverage_pct": ix.feature_coverage_pct,
                    }
                    for idx_pos, ix in enumerate(idx_rows)
                ],
                "latest_daily_run": (
                    {
                        "run_id": latest_daily.id,
                        "session_date": latest_daily.session_date.isoformat(),
                        "status": latest_daily.status,
                        "expected_unique_securities": latest_daily.expected_unique_securities,
                        "terminal_security_count": latest_daily.terminal_security_count,
                        "terminal_coverage_pct": latest_daily.terminal_coverage_pct,
                        "data_complete_security_count": latest_daily.data_complete_security_count,
                        "data_completeness_pct": latest_daily.data_completeness_pct,
                        "state_counts": {
                            "TRADE_CANDIDATE": latest_daily.candidate_count,
                            "WATCHLIST": latest_daily.watchlist_count,
                            "NO_SETUP": latest_daily.no_setup_count,
                            "REJECTED": latest_daily.rejected_count,
                            "BLOCKED": latest_daily.blocked_count,
                            "DATA_INCOMPLETE": latest_daily.data_incomplete_count,
                        },
                    }
                    if latest_daily
                    else None
                ),
            }
        )


@router.get("/candidates")
def v1_candidates(
    session_date: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Resolved `/ 100` TRADE_CANDIDATE rankings only (never provisional/unresolved!)."""
    with SessionLocal() as s:
        q_run = select(ScreeningRun).where(ScreeningRun.is_latest_for_session.is_(True))
        if session_date:
            q_run = q_run.where(ScreeningRun.scan_session == date.fromisoformat(session_date))
        run = s.scalar(q_run.order_by(desc(ScreeningRun.scan_session), desc(ScreeningRun.created_at)).limit(1))
        if run is None:
            return _meta({"run_id": None, "total": 0, "limit": limit, "offset": offset, "items": []})
        q = select(StockScreeningResult).where(
            StockScreeningResult.screening_run_id == run.id,
            StockScreeningResult.outcome_status == "TRADE_CANDIDATE",
            StockScreeningResult.final_score_out_of_100.is_not(None),
        )
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(
            q.order_by(StockScreeningResult.rank.asc().nulls_last(), desc(StockScreeningResult.final_score_out_of_100))
            .offset(offset)
            .limit(limit)
        ).all()
        items = [
            {
                "security_id": r.security_id,
                "symbol": r.symbol,
                "company_name": r.company_name,
                "rank": r.rank,
                "rank_cohort_id": r.rank_cohort_id,
                "final_score_100": _f(r.final_score_out_of_100),
                "score_band": r.score_band,
                "index_memberships": json.loads(r.index_memberships_json or "[]"),
                "decision_summary": r.decision_summary,
            }
            for r in rows
        ]
    return _meta({"run_id": run.id, "session_date": run.scan_session.isoformat(), "total": total, "limit": limit, "offset": offset, "items": items})


@router.get("/rejections")
def v1_rejections(
    session_date: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Paginated rejected/blocked/data-incomplete ledger with primary reason & evidence."""
    with SessionLocal() as s:
        q_run = select(ScreeningRun)
        if session_date:
            q_run = q_run.where(ScreeningRun.scan_session == date.fromisoformat(session_date))
        run = s.scalar(q_run.order_by(desc(ScreeningRun.scan_session), desc(ScreeningRun.created_at)).limit(1))
        if run is None:
            return _meta({"run_id": None, "total": 0, "limit": limit, "offset": offset, "items": []})
        q = select(StockScreeningResult).where(
            StockScreeningResult.screening_run_id == run.id,
            StockScreeningResult.outcome_status.in_(["REJECTED", "BLOCKED", "DATA_INCOMPLETE"]),
        )
        if reason_code:
            q = q.where(StockScreeningResult.primary_reason_code == reason_code.strip().upper())
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(q.order_by(StockScreeningResult.symbol.asc()).offset(offset).limit(limit)).all()
        items = [
            {
                "security_id": r.security_id,
                "symbol": r.symbol,
                "company_name": r.company_name,
                "outcome_status": r.outcome_status,
                "primary_reason_code": r.primary_reason_code,
                "decision_summary": r.decision_summary,
                "provisional_score_90": _f(r.provisional_score_points),
                "final_score_100": _f(r.final_score_out_of_100),
            }
            for r in rows
        ]
    return _meta({"run_id": run.id, "session_date": run.scan_session.isoformat(), "total": total, "limit": limit, "offset": offset, "items": items})


# =============================================================================
# 3. Individual Security Research, History & Sanitized Evidence
# =============================================================================


def _resolve_security(session, security_id_or_symbol: str) -> NseSwingInstrument:
    key = security_id_or_symbol.strip()
    inst = session.get(NseSwingInstrument, key)
    if inst is None:
        inst = session.scalar(select(NseSwingInstrument).where(NseSwingInstrument.trading_symbol == key.upper()))
    if inst is None:
        raise HTTPException(status_code=404, detail=f"Security '{security_id_or_symbol}' not found.")
    return inst


@router.get("/securities/{security_id}/research")
def v1_security_research(security_id: str, session_date: str | None = Query(default=None)) -> dict[str, Any]:
    with SessionLocal() as s:
        inst = _resolve_security(s, security_id)
        q = select(ResearchReportSnapshot).where(ResearchReportSnapshot.security_id == inst.id)
        if session_date:
            q = q.where(ResearchReportSnapshot.session_date == date.fromisoformat(session_date))
        snap = s.scalar(q.order_by(desc(ResearchReportSnapshot.session_date), desc(ResearchReportSnapshot.generated_at)).limit(1))
        if snap is None:
            raise HTTPException(status_code=404, detail=f"No research snapshot found for '{inst.trading_symbol}'.")
        return _meta(
            {
                "security_id": inst.id,
                "symbol": inst.trading_symbol,
                "session_date": snap.session_date.isoformat(),
                "final_outcome_status": snap.final_outcome_status,
                "clearance_state": snap.clearance_state,
                "final_score_100": _f(snap.final_score_100),
                "sections": json.loads(snap.report_json or "{}"),
                "phase5_handoff": json.loads(snap.phase5_payload_json or "{}"),
            }
        )


@router.get("/securities/{security_id}/history")
def v1_security_history(
    security_id: str,
    limit: int = Query(default=120, ge=1, le=200),
) -> dict[str, Any]:
    with SessionLocal() as s:
        inst = _resolve_security(s, security_id)
        bars = s.scalars(
            select(NseSwingDailyStockBar)
            .where(NseSwingDailyStockBar.instrument_id == inst.id)
            .order_by(desc(NseSwingDailyStockBar.trade_date))
            .limit(limit)
        ).all()
        items = [
            {
                "trade_date": b.trade_date.isoformat(),
                "raw_open": float(b.open),
                "raw_high": float(b.high),
                "raw_low": float(b.low),
                "raw_close": float(b.close),
                "adjusted_close": _f(b.adjusted_close),
                "volume": b.volume,
                "adjustment_status": b.adjustment_status,
                "source_id": b.source_id,
            }
            for b in reversed(bars)
        ]
    return _meta({"security_id": inst.id, "symbol": inst.trading_symbol, "price_basis_disclosed": True, "bars": items})


@router.get("/securities/{security_id}/evidence")
def v1_security_evidence(security_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        inst = _resolve_security(s, security_id)
        evts = s.scalars(
            select(ResearchEventCluster)
            .where(ResearchEventCluster.security_id == inst.id)
            .order_by(desc(ResearchEventCluster.published_at))
            .limit(100)
        ).all()
        deals = s.scalars(
            select(ResearchBulkBlockDeal)
            .where(ResearchBulkBlockDeal.security_id == inst.id, ResearchBulkBlockDeal.is_current.is_(True))
            .order_by(desc(ResearchBulkBlockDeal.trade_date))
            .limit(50)
        ).all()
        restr = s.scalars(
            select(ResearchRestrictionSnapshot)
            .where(ResearchRestrictionSnapshot.security_id == inst.id)
            .order_by(desc(ResearchRestrictionSnapshot.effective_session))
            .limit(50)
        ).all()
    return _meta(
        {
            "security_id": inst.id,
            "symbol": inst.trading_symbol,
            "events": [
                {
                    "event_id": e.id,
                    "event_type": e.event_type,
                    "headline": sanitize_untrusted_text(e.headline),
                    "published_at": e.published_at.isoformat(),
                    "direction": e.direction,
                    "source_tier": e.source_tier,
                    "event_status": e.event_status,
                    "procedural_status": e.procedural_status,
                    "revision_number": e.revision_number,
                }
                for e in evts
            ],
            "deals": [
                {
                    "trade_date": d.trade_date.isoformat(),
                    "deal_type": d.deal_type,
                    "client_name_exact": sanitize_untrusted_text(d.client_name_exact),
                    "side": d.side,
                    "quantity": d.quantity,
                    "price": float(d.price),
                    "revision_number": d.revision_number,
                }
                for d in deals
            ],
            "restrictions": [
                {
                    "effective_session": r.effective_session.isoformat(),
                    "restriction_type": r.restriction_type,
                    "segment_scope": r.segment_scope,
                    "governance_level": r.governance_level,
                    "evidence_summary": sanitize_untrusted_text(r.evidence_summary),
                }
                for r in restr
            ],
        }
    )


# =============================================================================
# 4. Paper Trading v1 Endpoints (Delegating Cleanly to Phase 5 Service)
# =============================================================================


@router.get("/paper/plans")
def v1_paper_plans(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    svc = Phase5TradingService(session_factory=SessionLocal)
    with SessionLocal() as s:
        q = select(TradingPlanSnapshot)
        if status:
            q = q.where(TradingPlanSnapshot.plan_status == status.strip().upper())
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(q.order_by(desc(TradingPlanSnapshot.session_date), TradingPlanSnapshot.symbol.asc()).offset(offset).limit(limit)).all()
        items = [svc._serialize_plan_row(r) for r in rows]
    return _meta({"total": total, "limit": limit, "offset": offset, "items": items})


@router.get("/paper/positions")
def v1_paper_positions(
    status: str = Query(default="OPEN"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    svc = Phase5TradingService(session_factory=SessionLocal)
    with SessionLocal() as s:
        q = select(TradingPaperPosition)
        st_u = status.strip().upper()
        if st_u == "OPEN":
            q = q.where(TradingPaperPosition.status.in_(OPEN_POSITION_STATUSES))
        elif st_u == "CLOSED":
            q = q.where(TradingPaperPosition.status.in_(CLOSED_POSITION_STATUSES))
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(q.order_by(desc(TradingPaperPosition.entry_timestamp)).offset(offset).limit(limit)).all()
        items = [svc._serialize_position_row(r) for r in rows]
    return _meta({"total": total, "limit": limit, "offset": offset, "positions": items})


@router.get("/paper/trades")
def v1_paper_trades(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    svc = Phase5TradingService(session_factory=SessionLocal)
    with SessionLocal() as s:
        q = select(TradingPaperPosition).where(TradingPaperPosition.status.in_(CLOSED_POSITION_STATUSES))
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(q.order_by(desc(TradingPaperPosition.closed_at)).offset(offset).limit(limit)).all()
        items = [svc._serialize_position_row(r) for r in rows]
    return _meta({"total": total, "limit": limit, "offset": offset, "trades": items})


@router.get("/paper/portfolio")
def v1_paper_portfolio() -> dict[str, Any]:
    port = Phase5TradingService(session_factory=SessionLocal).get_portfolio_summary()
    val = Phase6BacktestService(session_factory=SessionLocal).evaluate_paper_validation_readiness()
    return _meta({"portfolio": port, "paper_validation": val})


# =============================================================================
# 5. Historical Backtest & Walk-Forward Experiments (Section 3.1 & 4)
# =============================================================================


@router.get("/backtests")
def v1_list_backtests(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    with SessionLocal() as s:
        total = int(s.scalar(select(func.count(PlatformBacktestExperiment.id))) or 0)
        rows = s.scalars(
            select(PlatformBacktestExperiment)
            .order_by(desc(PlatformBacktestExperiment.created_at))
            .offset(offset)
            .limit(limit)
        ).all()
        items = [
            {
                "experiment_id": r.id,
                "experiment_name": r.experiment_name,
                "strategy_id": r.strategy_id,
                "strategy_version": r.strategy_version,
                "config_manifest_hash": r.config_manifest_hash,
                "start_date": r.start_date.isoformat(),
                "end_date": r.end_date.isoformat(),
                "fill_fidelity_level": r.fill_fidelity_level,
                "cost_schedule_version": r.cost_schedule_version,
                "cost_model_label": r.cost_model_label,
                "embargo_sessions": r.embargo_sessions,
                "status": r.status,
                "metrics": json.loads(r.metrics_json or "{}"),
                "warnings": json.loads(r.warnings_json or "[]"),
                "created_by": r.created_by,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    return _meta({"total": total, "limit": limit, "offset": offset, "items": items})


@router.get("/backtests/{run_id}")
def v1_backtest_detail(run_id: str) -> dict[str, Any]:
    svc = Phase6BacktestService(session_factory=SessionLocal)
    try:
        return _meta({"experiment": svc.get_experiment_detail(run_id)})
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/backtests/{run_id}/equity")
def v1_backtest_equity(run_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        exp = s.get(PlatformBacktestExperiment, run_id)
        if exp is None:
            raise HTTPException(status_code=404, detail=f"Backtest experiment '{run_id}' not found.")
        pts = s.scalars(
            select(PlatformBacktestEquityPoint)
            .where(PlatformBacktestEquityPoint.experiment_id == run_id)
            .order_by(PlatformBacktestEquityPoint.session_date.asc())
        ).all()
    return _meta(
        {
            "experiment_id": run_id,
            "points": [
                {
                    "session_date": p.session_date.isoformat(),
                    "equity_inr": float(p.equity_inr),
                    "cash_inr": float(p.cash_inr),
                    "deployed_inr": float(p.deployed_inr),
                    "drawdown_pct": float(p.drawdown_pct),
                    "open_positions": p.open_positions,
                    "benchmark_equity_inr": float(p.benchmark_equity_inr),
                    "benchmark_return_pct": float(p.benchmark_return_pct),
                }
                for p in pts
            ],
        }
    )


# =============================================================================
# 6. Audit Log & Scoped RBAC-Protected Mutations (Section 3.2 & 6.2)
# =============================================================================


@router.get("/audit")
def v1_audit_log(
    action: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default="OPERATOR"),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = resolve_actor_and_authorize(
        Permission.VIEW_AUDIT,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
        is_mutation=False,
    )
    with SessionLocal() as s:
        q = select(PlatformAuditEvent)
        if action:
            q = q.where(PlatformAuditEvent.action == action.strip().upper())
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        rows = s.scalars(q.order_by(desc(PlatformAuditEvent.created_at)).offset(offset).limit(limit)).all()
        items = [
            {
                "audit_id": r.id,
                "correlation_id": r.correlation_id,
                "actor": r.actor,
                "actor_role": r.actor_role,
                "action": r.action,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "before": json.loads(r.before_json) if r.before_json else None,
                "after": json.loads(r.after_json) if r.after_json else None,
                "reason": r.reason,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    return _meta({"total": total, "limit": limit, "offset": offset, "items": items}, correlation_id=ctx.correlation_id)


class DailyRunRequest(BaseModel):
    session_date: str
    run_purpose: str = "EOD_DAILY"
    data_mode: str = "FIXTURE_OR_ARCHIVE"
    mandatory_sources_final: bool = True
    generate_phase5_plans: bool = True
    force_new: bool = False
    reason: str = Field(default="Operator-triggered daily run", min_length=3)


@router.post("/scans/run")
def v1_run_daily_scan(
    body: DailyRunRequest,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = resolve_actor_and_authorize(
        Permission.RUN_ORCHESTRATOR,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    orch = DailyPlatformOrchestrator(session_factory=SessionLocal)
    try:
        res = orch.run_daily_workflow(
            date.fromisoformat(body.session_date),
            run_purpose=body.run_purpose,
            data_mode=body.data_mode,
            mandatory_sources_final=body.mandatory_sources_final,
            generate_phase5_plans=body.generate_phase5_plans,
            force_new=body.force_new,
            actor=ctx.actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with SessionLocal() as s:
        record_audit_event(
            s,
            ctx=ctx,
            action="RUN_DAILY_ORCHESTRATOR",
            resource_type="PlatformDailyRun",
            resource_id=res["run_id"],
            after={"session_date": body.session_date, "status": res["status"]},
            reason=body.reason,
        )
        s.commit()
    return _meta({"scan": res}, correlation_id=ctx.correlation_id)


class RetryPartitionsRequest(BaseModel):
    reason: str = Field(..., min_length=3)


@router.post("/scans/{run_id}/retry-failed-partitions")
def v1_retry_failed_partitions(
    run_id: str,
    body: RetryPartitionsRequest,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = resolve_actor_and_authorize(
        Permission.RETRY_PARTITION,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    orch = DailyPlatformOrchestrator(session_factory=SessionLocal)
    try:
        res = orch.retry_failed_partitions(run_id, actor=ctx.actor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with SessionLocal() as s:
        record_audit_event(
            s,
            ctx=ctx,
            action="RETRY_FAILED_PARTITIONS",
            resource_type="PlatformDailyRun",
            resource_id=run_id,
            after={"status": res["status"]},
            reason=body.reason,
        )
        s.commit()
    return _meta({"scan": res}, correlation_id=ctx.correlation_id)


class ReasonBody(BaseModel):
    reason: str = Field(..., min_length=3)
    mode: str | None = None
    feed_healthy: bool = True


@router.post("/paper/plans/{plan_id}/cancel")
def v1_cancel_paper_plan(
    plan_id: str,
    body: ReasonBody,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = resolve_actor_and_authorize(
        Permission.PAPER_CONTROL,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    svc = Phase5TradingService(session_factory=SessionLocal)
    try:
        res = svc.cancel_plan(plan_id, actor=ctx.actor, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with SessionLocal() as s:
        record_audit_event(
            s,
            ctx=ctx,
            action="CANCEL_PAPER_PLAN",
            resource_type="TradingPlanSnapshot",
            resource_id=plan_id,
            after={"plan_status": res["plan_status"]},
            reason=body.reason,
        )
        s.commit()
    return _meta({"plan": res}, correlation_id=ctx.correlation_id)


@router.post("/paper/control/pause")
def v1_paper_pause(
    body: ReasonBody,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = resolve_actor_and_authorize(
        Permission.PAPER_CONTROL,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    target = (body.mode or "PAUSE_NEW_ENTRIES").strip().upper()
    if target not in {"PAUSE_NEW_ENTRIES", "PAUSE_ALL_SIMULATION", "DATA_DEGRADED"}:
        raise HTTPException(status_code=400, detail="Pause mode must be PAUSE_NEW_ENTRIES, PAUSE_ALL_SIMULATION, or DATA_DEGRADED.")
    svc = Phase5TradingService(session_factory=SessionLocal)
    res = svc.set_monitor_mode(target, actor=ctx.actor, reason=body.reason, feed_healthy=body.feed_healthy)
    with SessionLocal() as s:
        record_audit_event(
            s,
            ctx=ctx,
            action="PAPER_MONITOR_PAUSE",
            resource_type="TradingMonitorControl",
            resource_id="GLOBAL",
            after=res,
            reason=body.reason,
        )
        s.commit()
    return _meta({"control": res}, correlation_id=ctx.correlation_id)


@router.post("/paper/control/resume")
def v1_paper_resume(
    body: ReasonBody,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = resolve_actor_and_authorize(
        Permission.PAPER_CONTROL,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    svc = Phase5TradingService(session_factory=SessionLocal)
    try:
        res = svc.set_monitor_mode("RUNNING", actor=ctx.actor, reason=body.reason, feed_healthy=body.feed_healthy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with SessionLocal() as s:
        record_audit_event(
            s,
            ctx=ctx,
            action="PAPER_MONITOR_RESUME",
            resource_type="TradingMonitorControl",
            resource_id="GLOBAL",
            after=res,
            reason=body.reason,
        )
        s.commit()
    return _meta({"control": res}, correlation_id=ctx.correlation_id)


class CreateBacktestRequest(BaseModel):
    experiment_name: str = Field(..., min_length=3)
    fill_fidelity_level: str = FillFidelityLevel.FIFTEEN_MINUTE_BAR_REPLAY.value
    initial_capital_inr: float = Field(default=300000.0, gt=0)
    embargo_sessions: int = Field(default=5, ge=5)
    num_folds: int = Field(default=3, ge=1, le=10)
    holdout_pct: float = Field(default=0.20, ge=0.05, le=0.40)
    historical_setups: list[dict[str, Any]]
    benchmark_daily_closes: dict[str, float] | None = None


@router.post("/backtests")
def v1_create_backtest(
    body: CreateBacktestRequest,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = resolve_actor_and_authorize(
        Permission.RUN_BACKTEST,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    parsed_setups = []
    for st in body.historical_setups:
        item = dict(st)
        if isinstance(item.get("session_date"), str):
            item["session_date"] = date.fromisoformat(item["session_date"])
        for b in item.get("post_entry_bars") or []:
            if isinstance(b.get("bar_date"), str):
                b["bar_date"] = date.fromisoformat(b["bar_date"])
        parsed_setups.append(item)
    bench = (
        {date.fromisoformat(k): Decimal(str(v)) for k, v in body.benchmark_daily_closes.items()}
        if body.benchmark_daily_closes
        else None
    )
    svc = Phase6BacktestService(session_factory=SessionLocal)
    try:
        res = svc.run_point_in_time_experiment(
            experiment_name=body.experiment_name,
            historical_setups=parsed_setups,
            benchmark_daily_closes=bench,
            fill_fidelity_level=body.fill_fidelity_level,
            initial_capital_inr=Decimal(str(body.initial_capital_inr)),
            embargo_sessions=body.embargo_sessions,
            num_folds=body.num_folds,
            holdout_pct=body.holdout_pct,
            created_by=ctx.actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    with SessionLocal() as s:
        record_audit_event(
            s,
            ctx=ctx,
            action="CREATE_BACKTEST_EXPERIMENT",
            resource_type="PlatformBacktestExperiment",
            resource_id=res["experiment_id"],
            after={"experiment_name": body.experiment_name, "fill_fidelity_level": body.fill_fidelity_level},
            reason=f"Point-in-time backtest {body.experiment_name}",
        )
        s.commit()
    return _meta({"experiment": res}, correlation_id=ctx.correlation_id)


class ProposeConfigRequest(BaseModel):
    proposed_version: str = Field(..., min_length=3)
    proposed_checksum: str = Field(..., min_length=8)
    diff_summary: str = Field(..., min_length=5)
    reason: str = Field(..., min_length=5)


@router.post("/configurations/{config_id}/propose")
def v1_propose_config(
    config_id: str,
    body: ProposeConfigRequest,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    """Stage a configuration change proposal without activating it."""
    ctx = resolve_actor_and_authorize(
        Permission.PROPOSE_CONFIG,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    manifest = build_unified_config_manifest()
    cur = next((c for c in manifest["configs"] if c["config_id"] == config_id), None)
    if cur is None:
        raise HTTPException(status_code=404, detail=f"Configuration '{config_id}' not found in active manifest.")
    with SessionLocal() as s:
        prop = PlatformConfigProposal(
            config_id=config_id,
            current_version=str(cur["version"]),
            proposed_version=body.proposed_version,
            current_checksum=str(cur["sha256"]),
            proposed_checksum=body.proposed_checksum,
            diff_summary=body.diff_summary,
            proposed_by=ctx.actor,
            reason=body.reason,
            status="PROPOSED",
        )
        s.add(prop)
        s.flush()
        record_audit_event(
            s,
            ctx=ctx,
            action="PROPOSE_CONFIG_CHANGE",
            resource_type="PlatformConfigProposal",
            resource_id=prop.id,
            before={"version": cur["version"], "checksum": cur["sha256"]},
            after={"proposed_version": body.proposed_version, "proposed_checksum": body.proposed_checksum, "status": "PROPOSED"},
            reason=body.reason,
        )
        s.commit()
        pid = prop.id
    return _meta({"proposal_id": pid, "config_id": config_id, "status": "PROPOSED"}, correlation_id=ctx.correlation_id)


class PromoteConfigRequest(BaseModel):
    proposal_id: str
    backtest_experiment_id: str = Field(..., min_length=4)
    reason: str = Field(..., min_length=5)


@router.post("/configurations/{config_id}/promote")
def v1_promote_config(
    config_id: str,
    body: PromoteConfigRequest,
    x_role_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    """Promote a staged configuration proposal — strictly requires APPROVER/ADMIN + linked backtest validation."""
    ctx = resolve_actor_and_authorize(
        Permission.PROMOTE_CONFIG,
        x_role_token=x_role_token,
        x_admin_token=x_admin_token,
        x_actor=x_actor,
        x_actor_role=x_actor_role,
        x_correlation_id=x_correlation_id,
    )
    with SessionLocal() as s:
        prop = s.get(PlatformConfigProposal, body.proposal_id)
        if prop is None or prop.config_id != config_id:
            raise HTTPException(status_code=404, detail=f"Config proposal '{body.proposal_id}' not found for '{config_id}'.")
        if prop.status != "PROPOSED":
            raise HTTPException(status_code=400, detail=f"Proposal '{prop.id}' is not in PROPOSED state ({prop.status}).")
        exp = s.get(PlatformBacktestExperiment, body.backtest_experiment_id)
        if exp is None or exp.status != "COMPLETED":
            raise HTTPException(status_code=400, detail="A completed historical backtest experiment ID is mandatory before promotion.")
        prop.status = "PROMOTED"
        prop.approved_by = ctx.actor
        prop.promoted_at = datetime.now(timezone.utc)
        prop.validation_report_json = json.dumps({"backtest_experiment_id": exp.id, "cost_model_label": exp.cost_model_label})
        record_audit_event(
            s,
            ctx=ctx,
            action="PROMOTE_CONFIG_CHANGE",
            resource_type="PlatformConfigProposal",
            resource_id=prop.id,
            before={"status": "PROPOSED"},
            after={"status": "PROMOTED", "approved_by": ctx.actor, "backtest_experiment_id": exp.id},
            reason=body.reason,
        )
        s.commit()
    return _meta({"proposal_id": body.proposal_id, "config_id": config_id, "status": "PROMOTED", "approved_by": ctx.actor}, correlation_id=ctx.correlation_id)
