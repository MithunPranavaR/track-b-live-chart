"""FastAPI Router for Phase 4 News, Catalysts, F&O & Complete Stock Research (Section 14).

Mounted at `/api/research`. Every response exposes:
`as_of`, `source_freshness`, `status`, `coverage`, `model_version`, `config_hash`, `reason_codes`.
Never exposes provider secrets; all mutating/reviewer endpoints require explicit authorization.
"""
from __future__ import annotations

import json
import secrets
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import defer

from app import config
from app.services.nse_swing.cache_service import nse_swing_cache
from app.research.config import load_phase4_config
from app.research.contracts import SourceStatus
from app.research.models import (
    ResearchBulkBlockDeal,
    ResearchChartInsight,
    ResearchCorporateCalendar,
    ResearchEventCluster,
    ResearchEventClearance,
    ResearchEventEvidence,
    ResearchEventRevision,
    ResearchFnoContractObservation,
    ResearchMwplBanSnapshot,
    ResearchOptionChainSnapshot,
    ResearchParticipantDerivativesContext,
    ResearchReportSnapshot,
    ResearchRestrictionSnapshot,
    ResearchRun,
    ResearchSourceFetchRun,
    ResearchSourceItem,
    ResearchSourceRegistry,
    ScreeningCatalystPositioningComponent,
)
from app.research.service import ResearchOrchestratorService
from app.research.sources import UnconfiguredSourceAdapter, record_source_fetch_run, redact_secrets, sync_source_registry
from app.storage.database import SessionLocal

router = APIRouter()


def _f(v: Decimal | float | None) -> float | None:
    return float(v) if v is not None else None


def _require_admin_or_reviewer(
    x_admin_token: str | None,
    *,
    require_actor: bool = False,
    x_reviewer_actor: str | None = None,
) -> str:
    expected = (config.INGESTION_ADMIN_TOKEN or "").strip()
    if expected:
        if not x_admin_token or not secrets.compare_digest(x_admin_token.strip(), expected):
            raise HTTPException(status_code=403, detail="Authorized X-Admin-Token required for Phase 4 write/review operations.")
    elif require_actor and not (x_reviewer_actor or "").strip():
        raise HTTPException(status_code=401, detail="Authenticated X-Reviewer-Actor header required for event review.")
    return (x_reviewer_actor or "ADMIN").strip()


def _envelope(
    *,
    as_of: str | None,
    status: str,
    data: dict[str, Any],
    source_freshness: dict[str, Any] | None = None,
    coverage: dict[str, Any] | None = None,
    reason_codes: list[str] | None = None,
) -> dict[str, Any]:
    cfg = load_phase4_config()
    return {
        "as_of": as_of,
        "status": status,
        "source_freshness": source_freshness or {},
        "coverage": coverage or {},
        "model_version": cfg.version,
        "config_hash": cfg.config_hash,
        "reason_codes": reason_codes or [],
        **data,
    }


def _resolve_latest_run(session, session_date_str: str | None = None) -> ResearchRun | None:
    q = select(ResearchRun)
    if session_date_str:
        td = date.fromisoformat(session_date_str)
        q = q.where(ResearchRun.session_date == td)
    q = q.order_by(desc(ResearchRun.is_latest_for_session), desc(ResearchRun.session_date), desc(ResearchRun.created_at)).limit(1)
    return session.scalar(q)


# =============================================================================
# 1. Source Health Endpoints
# =============================================================================


@router.get("/sources")
def api_list_sources(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            reg_map = sync_source_registry(s, config_version=load_phase4_config().version)
            s.commit()
            items = []
            freshness: dict[str, Any] = {}
            for code, r in reg_map.items():
                last_run = s.scalar(
                    select(ResearchSourceFetchRun)
                    .where(ResearchSourceFetchRun.source_code == code)
                    .order_by(desc(ResearchSourceFetchRun.fetch_started_at))
                    .limit(1)
                )
                st = last_run.status if last_run else SourceStatus.NOT_CONFIGURED.value
                freshness[code] = {
                    "status": st,
                    "is_complete": bool(last_run.is_complete) if last_run else False,
                    "last_fetch_at": last_run.fetch_finished_at.isoformat() if (last_run and last_run.fetch_finished_at) else None,
                }
                items.append({
                    "source_id": r.id,
                    "source_code": r.source_code,
                    "source_name": r.source_name,
                    "source_tier": r.source_tier,
                    "source_owner": r.source_owner,
                    "source_kind": r.source_kind,
                    "official_base_url": r.official_base_url,
                    "access_method": r.access_method,
                    "license_status": r.license_status,
                    "redistribution_allowed": r.redistribution_allowed,
                    "freshness_sla_minutes": r.freshness_sla_minutes,
                    "rate_limit_rps": r.rate_limit_rps,
                    "is_enabled": r.is_enabled,
                    "required_for_clearance": r.required_for_clearance,
                    "coverage_notes": r.coverage_notes,
                    "latest_status": st,
                    "latest_complete": bool(last_run.is_complete) if last_run else False,
                    "latest_session": last_run.session_date.isoformat() if last_run else None,
                    "latest_error": redact_secrets(last_run.redacted_error_detail) if (last_run and last_run.redacted_error_detail) else None,
                })
        return _envelope(
            as_of=datetime.now(timezone.utc).date().isoformat(),
            status="OK",
            source_freshness=freshness,
            coverage={"registered_sources": len(items), "complete_sources": sum(1 for x in items if x["latest_complete"])},
            data={"sources": items},
        )

    return nse_swing_cache.build_http_response(
        request, "research_sources", {"ep": "research_sources"}, _load, tags=["research_sources"]
    )


@router.get("/sources/{source_id}/runs")
def api_source_runs(
    source_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    with SessionLocal() as s:
        reg = s.scalar(
            select(ResearchSourceRegistry).where(
                (ResearchSourceRegistry.source_code == source_id) | (ResearchSourceRegistry.id == source_id)
            )
        )
        if reg is None:
            raise HTTPException(status_code=404, detail=f"Research source '{source_id}' not found.")
        total = int(
            s.scalar(select(func.count(ResearchSourceFetchRun.id)).where(ResearchSourceFetchRun.source_code == reg.source_code)) or 0
        )
        rows = s.scalars(
            select(ResearchSourceFetchRun)
            .where(ResearchSourceFetchRun.source_code == reg.source_code)
            .order_by(desc(ResearchSourceFetchRun.fetch_started_at))
            .offset(offset)
            .limit(limit)
        ).all()
        items = [
            {
                "run_id": r.id,
                "source_code": r.source_code,
                "session_date": r.session_date.isoformat(),
                "status": r.status,
                "is_complete": r.is_complete,
                "expected_rows": r.expected_rows,
                "received_rows": r.received_rows,
                "quarantined_rows": r.quarantined_rows,
                "checksum": r.checksum,
                "parser_version": r.parser_version,
                "http_status": r.http_status,
                "retry_count": r.retry_count,
                "error_category": r.error_category,
                "error_detail": redact_secrets(r.redacted_error_detail),
                "coverage_pct": r.coverage_pct,
                "fetch_started_at": r.fetch_started_at.isoformat(),
                "fetch_finished_at": r.fetch_finished_at.isoformat() if r.fetch_finished_at else None,
            }
            for r in rows
        ]
    return _envelope(
        as_of=items[0]["session_date"] if items else None,
        status="OK",
        coverage={"total_runs": total, "returned": len(items)},
        data={"source_code": reg.source_code, "total": total, "limit": limit, "offset": offset, "runs": items},
    )


class SourceBackfillRequest(BaseModel):
    session_date: str
    reason: str = Field(default="Manual admin backfill request")


@router.post("/sources/{source_id}/backfill")
def api_source_backfill(
    source_id: str,
    body: SourceBackfillRequest,
    x_admin_token: str | None = Header(default=None),
    x_reviewer_actor: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_or_reviewer(x_admin_token, require_actor=True, x_reviewer_actor=x_reviewer_actor)
    td = date.fromisoformat(body.session_date)
    with SessionLocal() as s:
        reg = s.scalar(
            select(ResearchSourceRegistry).where(
                (ResearchSourceRegistry.source_code == source_id) | (ResearchSourceRegistry.id == source_id)
            )
        )
        if reg is None:
            raise HTTPException(status_code=404, detail=f"Research source '{source_id}' not found.")
        adapter = UnconfiguredSourceAdapter(
            reg.source_code,
            reason=f"Live adapter requires authorized credentials/feed registration ({reg.license_status}).",
        )
        res = adapter.fetch(td)
        f_run = record_source_fetch_run(s, res)
        s.commit()
        out = {
            "fetch_run_id": f_run.id,
            "source_code": reg.source_code,
            "session_date": td.isoformat(),
            "status": f_run.status,
            "error_detail": f_run.redacted_error_detail,
        }
    return _envelope(
        as_of=td.isoformat(),
        status=out["status"],
        reason_codes=[out["status"]],
        data=out,
    )


# =============================================================================
# 2. Events & News Endpoints
# =============================================================================


@router.get("/stocks/{symbol}/events")
def api_stock_events(
    symbol: str,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    event_type: str | None = Query(default=None, alias="type"),
) -> dict[str, Any]:
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        q = select(ResearchEventCluster).where(ResearchEventCluster.symbol == sym)
        if from_date:
            q = q.where(ResearchEventCluster.published_at >= datetime.combine(date.fromisoformat(from_date), datetime.min.time(), tzinfo=timezone.utc))
        if to_date:
            q = q.where(ResearchEventCluster.published_at <= datetime.combine(date.fromisoformat(to_date), datetime.max.time(), tzinfo=timezone.utc))
        if event_type:
            q = q.where(ResearchEventCluster.event_type == event_type.strip().upper())
        evts = s.scalars(q.order_by(desc(ResearchEventCluster.published_at)).limit(200)).all()
        evt_ids = [e.id for e in evts]
        evid_map: dict[str, list[dict[str, Any]]] = {}
        if evt_ids:
            for evi in s.scalars(select(ResearchEventEvidence).where(ResearchEventEvidence.event_id.in_(evt_ids))).all():
                evid_map.setdefault(evi.event_id, []).append({
                    "evidence_id": evi.id,
                    "source_tier": evi.source_tier,
                    "source_url": evi.source_url,
                    "document_pointer": evi.document_pointer,
                    "evidence_excerpt": evi.evidence_excerpt,
                    "verification_status": evi.verification_status,
                })
        items = [
            {
                "event_id": e.id,
                "symbol": e.symbol,
                "event_type": e.event_type,
                "headline": e.headline,
                "published_at": e.published_at.isoformat(),
                "direction": e.direction,
                "materiality": e.materiality,
                "impact_horizon": e.impact_horizon,
                "event_status": e.event_status,
                "procedural_status": e.procedural_status,
                "source_tier": e.source_tier,
                "corroborated_by_primary": e.corroborated_by_primary,
                "review_status": e.review_status,
                "risk_severity": e.risk_severity,
                "revision_number": e.revision_number,
                "evidence": evid_map.get(e.id, []),
            }
            for e in evts
        ]
    return _envelope(
        as_of=items[0]["published_at"][:10] if items else None,
        status="OK",
        coverage={"event_count": len(items)},
        data={"symbol": sym, "events": items},
    )


@router.get("/events/{event_id}")
def api_event_detail(event_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        e = s.get(ResearchEventCluster, event_id)
        if e is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        evid = s.scalars(select(ResearchEventEvidence).where(ResearchEventEvidence.event_id == e.id)).all()
        revs = s.scalars(
            select(ResearchEventRevision)
            .where(ResearchEventRevision.event_id == e.id)
            .order_by(ResearchEventRevision.revision_number.asc())
        ).all()
        payload = {
            "event_id": e.id,
            "security_id": e.security_id,
            "symbol": e.symbol,
            "event_type": e.event_type,
            "headline": e.headline,
            "published_at": e.published_at.isoformat(),
            "direction": e.direction,
            "materiality": e.materiality,
            "impact_horizon": e.impact_horizon,
            "event_status": e.event_status,
            "procedural_status": e.procedural_status,
            "source_tier": e.source_tier,
            "corroborated_by_primary": e.corroborated_by_primary,
            "review_status": e.review_status,
            "risk_severity": e.risk_severity,
            "revision_number": e.revision_number,
            "normalized_facts": json.loads(e.normalized_facts_json or "{}"),
            "ai_metadata": json.loads(e.ai_metadata_json or "{}"),
            "evidence": [
                {
                    "evidence_id": x.id,
                    "source_item_id": x.source_item_id,
                    "source_tier": x.source_tier,
                    "source_url": x.source_url,
                    "document_pointer": x.document_pointer,
                    "evidence_excerpt": x.evidence_excerpt,
                    "verification_status": x.verification_status,
                    "checksum": x.checksum,
                }
                for x in evid
            ],
            "revisions": [
                {
                    "revision_number": r.revision_number,
                    "prior_status": r.prior_status,
                    "new_status": r.new_status,
                    "changed_fields": json.loads(r.changed_fields_json or "{}"),
                    "reason": r.reason,
                    "actor": r.actor,
                    "created_at": r.created_at.isoformat(),
                }
                for r in revs
            ],
        }
    return _envelope(
        as_of=e.published_at.date().isoformat(),
        status="OK",
        coverage={"evidence_count": len(payload["evidence"]), "revision_count": len(payload["revisions"])},
        data={"event": payload},
    )


@router.get("/stocks/{symbol}/news")
def api_stock_news(
    request: Request,
    symbol: str,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
) -> Response:
    """Return source-linked announcements/news strictly honoring license display policy.

    Short TTL (`research_news`, 180s) for live/unbounded news queries; immutable policy for bounded historical date windows.
    """
    sym = symbol.strip().upper()
    is_historical = bool(to_date and date.fromisoformat(to_date) < datetime.now(timezone.utc).date())

    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            q = select(ResearchSourceItem).where(ResearchSourceItem.symbol == sym)
            if from_date:
                q = q.where(ResearchSourceItem.exchange_broadcast_at >= datetime.combine(date.fromisoformat(from_date), datetime.min.time(), tzinfo=timezone.utc))
            if to_date:
                q = q.where(ResearchSourceItem.exchange_broadcast_at <= datetime.combine(date.fromisoformat(to_date), datetime.max.time(), tzinfo=timezone.utc))
            rows = s.scalars(q.order_by(desc(ResearchSourceItem.exchange_broadcast_at)).limit(200)).all()
            items = [
                {
                    "source_item_id": x.id,
                    "source_code": x.source_code,
                    "source_tier": x.source_tier,
                    "source_external_id": x.source_external_id,
                    "title": x.title,
                    "source_url": x.source_url,
                    "attachment_url": x.attachment_url,
                    "concise_excerpt": x.concise_excerpt if x.license_display_allowed else "[Excerpt restricted by source license — view original URL]",
                    "license_display_allowed": x.license_display_allowed,
                    "exchange_broadcast_at": x.exchange_broadcast_at.isoformat() if x.exchange_broadcast_at else None,
                    "source_published_at": x.source_published_at.isoformat() if x.source_published_at else None,
                    "extraction_status": x.extraction_status,
                    "dedupe_cluster_id": x.dedupe_cluster_id,
                }
                for x in rows
            ]
        return _envelope(
            as_of=items[0]["exchange_broadcast_at"][:10] if (items and items[0]["exchange_broadcast_at"]) else None,
            status="OK",
            coverage={"item_count": len(items)},
            data={"symbol": sym, "news_items": items},
        )

    return nse_swing_cache.build_http_response(
        request,
        "research_snapshot_immutable" if is_historical else "research_news",
        {"ep": "stock_news", "symbol": sym, "from": from_date, "to": to_date},
        _load,
        tags=[f"research_hist_news:{sym}:{to_date}"] if is_historical else ["research_news", "research_latest"],
    )


class EventReviewRequest(BaseModel):
    review_status: str = Field(..., description="VERIFIED | OVERRIDDEN | REJECTED_EXTRACTION | NEEDS_REVIEW")
    rationale: str = Field(..., min_length=5)
    event_status: str | None = None
    risk_severity: str | None = None


@router.post("/events/{event_id}/review")
def api_review_event(
    event_id: str,
    body: EventReviewRequest,
    x_admin_token: str | None = Header(default=None),
    x_reviewer_actor: str | None = Header(default=None),
) -> dict[str, Any]:
    actor = _require_admin_or_reviewer(x_admin_token, require_actor=True, x_reviewer_actor=x_reviewer_actor)
    svc = ResearchOrchestratorService(session_factory=SessionLocal)
    try:
        res = svc.review_event(
            event_id,
            actor=actor,
            new_review_status=body.review_status,
            rationale=body.rationale,
            new_event_status=body.event_status,
            new_risk_severity=body.risk_severity,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail=str(exc))
    nse_swing_cache.invalidate_after_research()
    return _envelope(as_of=res["reviewed_at"][:10], status="REVIEW_RECORDED", data={"review": res})


# =============================================================================
# 3. Calendar & Clearance Endpoints
# =============================================================================


@router.get("/stocks/{symbol}/calendar")
def api_stock_calendar(
    symbol: str,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
) -> dict[str, Any]:
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        q = select(ResearchCorporateCalendar).where(ResearchCorporateCalendar.symbol == sym)
        if from_date:
            q = q.where(ResearchCorporateCalendar.effective_exposed_session >= date.fromisoformat(from_date))
        if to_date:
            q = q.where(ResearchCorporateCalendar.effective_exposed_session <= date.fromisoformat(to_date))
        rows = s.scalars(q.order_by(ResearchCorporateCalendar.effective_exposed_session.asc())).all()
        items = [
            {
                "calendar_id": r.id,
                "source_code": r.source_code,
                "event_type": r.event_type,
                "purpose": r.purpose,
                "scheduled_date": r.scheduled_date.isoformat(),
                "scheduled_time_ist": r.scheduled_time_ist,
                "effective_exposed_session": r.effective_exposed_session.isoformat(),
                "precision": r.precision,
                "calendar_status": r.calendar_status,
                "superseded_by_id": r.superseded_by_id,
                "source_url": r.source_url,
            }
            for r in rows
        ]
    return _envelope(
        as_of=items[0]["effective_exposed_session"] if items else None,
        status="OK",
        coverage={"calendar_event_count": len(items)},
        data={"symbol": sym, "calendar": items},
    )


@router.get("/stocks/{symbol}/clearance")
def api_stock_clearance(symbol: str, session_str: str | None = Query(default=None, alias="session")) -> dict[str, Any]:
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        run = _resolve_latest_run(s, session_str)
        if run is None:
            raise HTTPException(status_code=404, detail="No Phase 4 research run found for requested session.")
        clr = s.scalar(
            select(ResearchEventClearance).where(
                ResearchEventClearance.research_run_id == run.id,
                ResearchEventClearance.symbol == sym,
            )
        )
        if clr is None:
            raise HTTPException(status_code=404, detail=f"No clearance record found for '{sym}' in run {run.id}.")
        rcodes = json.loads(clr.reason_codes_json or "[]")
        out = {
            "symbol": clr.symbol,
            "session_date": clr.session_date.isoformat(),
            "holding_window_start": clr.holding_window_start.isoformat(),
            "holding_window_end": clr.holding_window_end.isoformat(),
            "calendar_coverage_status": clr.calendar_coverage_status,
            "clearance_state": clr.clearance_state,
            "results_blackout_triggered": clr.results_blackout_triggered,
            "risk_severity": clr.risk_severity,
            "upcoming_events": json.loads(clr.upcoming_events_json or "[]"),
        }
        src_cov = json.loads(run.source_coverage_json or "{}")
    return _envelope(
        as_of=clr.session_date.isoformat(),
        status=clr.clearance_state,
        source_freshness=src_cov,
        reason_codes=rcodes,
        data={"clearance": out},
    )


# =============================================================================
# 4. F&O, Participant Positioning, Deals & Restrictions Endpoints
# =============================================================================


@router.get("/stocks/{symbol}/fno")
def api_stock_fno(symbol: str, session_str: str | None = Query(default=None, alias="session")) -> dict[str, Any]:
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        run = _resolve_latest_run(s, session_str)
        if run is None:
            raise HTTPException(status_code=404, detail="No Phase 4 research run found.")
        rep = s.scalar(
            select(ResearchReportSnapshot).where(
                ResearchReportSnapshot.research_run_id == run.id,
                ResearchReportSnapshot.symbol == sym,
            )
        )
        if rep is None:
            raise HTTPException(status_code=404, detail=f"Symbol '{sym}' not found in research run {run.id}.")
        body = json.loads(rep.report_json or "{}")
        fno = body.get("11_fno_positioning") or {}
        src_cov = json.loads(run.source_coverage_json or "{}")
    return _envelope(
        as_of=rep.session_date.isoformat(),
        status=str(fno.get("status") or "UNKNOWN"),
        source_freshness=src_cov,
        reason_codes=list(fno.get("reason_codes") or []),
        data={"symbol": sym, "fno": fno},
    )


@router.get("/market/participant-oi")
@router.get("/market/participant-positioning")
def api_market_participant_positioning(session_str: str | None = Query(default=None, alias="session")) -> dict[str, Any]:
    with SessionLocal() as s:
        if session_str:
            td = date.fromisoformat(session_str)
        else:
            td = s.scalar(select(func.max(ResearchParticipantDerivativesContext.session_date)))
        rows = (
            s.scalars(
                select(ResearchParticipantDerivativesContext).where(
                    ResearchParticipantDerivativesContext.session_date == td
                )
            ).all()
            if td is not None
            else []
        )
        entries = [
            {
                "participant_category": r.participant_category,
                "product_family": r.product_family,
                "long_contracts": r.long_contracts,
                "short_contracts": r.short_contracts,
                "net_contracts": r.net_contracts,
                "net_change_dod": r.net_change_dod,
                "source_code": r.source_code,
            }
            for r in rows
        ]
    return _envelope(
        as_of=td.isoformat() if td else None,
        status="AVAILABLE" if entries else "NOT_AVAILABLE",
        coverage={"row_count": len(entries)},
        data={
            "scope": "MARKET_WIDE_ONLY",
            "disclaimer": "Market-wide participant derivatives statistics ONLY. Never attributed to any individual stock; adds 0 stock score points.",
            "entries": entries,
        },
    )


@router.get("/stocks/{symbol}/deals")
def api_stock_deals(
    symbol: str,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    include_superseded: bool = Query(default=False),
) -> dict[str, Any]:
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        q = select(ResearchBulkBlockDeal).where(ResearchBulkBlockDeal.symbol == sym)
        if not include_superseded:
            q = q.where(ResearchBulkBlockDeal.is_current.is_(True))
        if from_date:
            q = q.where(ResearchBulkBlockDeal.trade_date >= date.fromisoformat(from_date))
        if to_date:
            q = q.where(ResearchBulkBlockDeal.trade_date <= date.fromisoformat(to_date))
        rows = s.scalars(q.order_by(desc(ResearchBulkBlockDeal.trade_date), desc(ResearchBulkBlockDeal.revision_number)).limit(200)).all()
        items = [
            {
                "deal_external_id": r.deal_external_id,
                "revision_number": r.revision_number,
                "is_current": r.is_current,
                "trade_date": r.trade_date.isoformat(),
                "deal_type": r.deal_type,
                "client_name_exact": r.client_name_exact,
                "side": r.side,
                "quantity": r.quantity,
                "price": float(r.price),
                "turnover_inr": float(r.turnover_inr),
                "remarks": r.remarks,
                "source_code": r.source_code,
            }
            for r in rows
        ]
    return _envelope(
        as_of=items[0]["trade_date"] if items else None,
        status="OK",
        coverage={"deal_count": len(items)},
        data={
            "symbol": sym,
            "disclaimer": "Exact exchange-published counterparty names preserved verbatim; beneficial ownership/institutional class is NOT inferred.",
            "deals": items,
        },
    )


@router.get("/stocks/{symbol}/restrictions")
def api_stock_restrictions(symbol: str, session_str: str | None = Query(default=None, alias="session")) -> dict[str, Any]:
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        run = _resolve_latest_run(s, session_str)
        td = date.fromisoformat(session_str) if session_str else (run.session_date if run else None)
        q = select(ResearchRestrictionSnapshot).where(ResearchRestrictionSnapshot.symbol == sym)
        if td is not None:
            q = q.where(ResearchRestrictionSnapshot.effective_session == td)
        rows = s.scalars(q.order_by(desc(ResearchRestrictionSnapshot.created_at)).limit(50)).all()

        mwpl = (
            s.scalar(
                select(ResearchMwplBanSnapshot).where(
                    ResearchMwplBanSnapshot.symbol == sym,
                    ResearchMwplBanSnapshot.effective_session == td,
                )
            )
            if td is not None
            else None
        )
        cash_restrictions = [
            {
                "restriction_type": r.restriction_type,
                "stage_or_category": r.stage_or_category,
                "segment_scope": r.segment_scope,
                "governance_level": r.governance_level,
                "procedural_status": r.procedural_status,
                "evidence_summary": r.evidence_summary,
            }
            for r in rows
            if r.segment_scope != "DERIVATIVES_ONLY"
        ]
        derivatives_restrictions = [
            {
                "restriction_type": r.restriction_type,
                "stage_or_category": r.stage_or_category,
                "segment_scope": r.segment_scope,
                "governance_level": r.governance_level,
                "cash_equity_blocked": False,
                "evidence_summary": r.evidence_summary,
            }
            for r in rows
            if r.segment_scope == "DERIVATIVES_ONLY"
        ]
        mwpl_out = (
            {
                "in_fno_ban": mwpl.in_fno_ban,
                "mwpl_utilization_pct": _f(mwpl.mwpl_utilization_pct),
                "segment_scope": "DERIVATIVES_ONLY",
                "cash_equity_blocked": False,
                "report_date": mwpl.report_date.isoformat(),
                "effective_session": mwpl.effective_session.isoformat(),
            }
            if mwpl
            else None
        )
    return _envelope(
        as_of=td.isoformat() if td else None,
        status="OK",
        data={
            "symbol": sym,
            "cash_equity_restrictions": cash_restrictions,
            "derivatives_only_restrictions": derivatives_restrictions,
            "mwpl_ban": mwpl_out,
        },
    )


# =============================================================================
# 5. Complete 17-Section Stock Reports, Full-Universe Ledger & Run Coverage
# =============================================================================


@router.get("/stocks/{symbol}/report")
def api_stock_report(symbol: str, session_str: str | None = Query(default=None, alias="session")) -> dict[str, Any]:
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        run = _resolve_latest_run(s, session_str)
        if run is None:
            raise HTTPException(status_code=404, detail="No Phase 4 research run found.")
        snap = s.scalar(
            select(ResearchReportSnapshot).where(
                ResearchReportSnapshot.research_run_id == run.id,
                ResearchReportSnapshot.symbol == sym,
            )
        )
        if snap is None:
            raise HTTPException(status_code=404, detail=f"Research report not found for '{sym}' in run {run.id}.")
        comps = s.scalars(
            select(ScreeningCatalystPositioningComponent).where(
                ScreeningCatalystPositioningComponent.research_report_id == snap.id
            )
        ).all()
        report_obj = json.loads(snap.report_json or "{}")
        p5_payload = json.loads(snap.phase5_payload_json or "{}")
        src_cov = json.loads(run.source_coverage_json or "{}")
        out = {
            "report_id": snap.id,
            "research_run_id": snap.research_run_id,
            "symbol": snap.symbol,
            "company_name": snap.company_name,
            "session_date": snap.session_date.isoformat(),
            "phase3_technical_state": snap.phase3_technical_state,
            "provisional_score_90": _f(snap.provisional_score_90),
            "catalyst_points_earned": _f(snap.catalyst_points_earned),
            "catalyst_points_available": _f(snap.catalyst_points_available),
            "final_score_100": _f(snap.final_score_100),
            "final_score_band": snap.final_score_band,
            "final_outcome_status": snap.final_outcome_status,
            "weight_profile_id": snap.weight_profile_id,
            "clearance_state": snap.clearance_state,
            "phase5_handoff_action": snap.phase5_handoff_action,
            "fno_applicability": snap.fno_applicability,
            "fno_quadrant": snap.fno_quadrant,
            "in_fno_ban": snap.in_fno_ban,
            "source_coverage_pct": snap.source_coverage_pct,
            "primary_reason_code": snap.primary_reason_code,
            "components": [
                {
                    "component_code": c.component_code,
                    "points_earned": _f(c.points_earned),
                    "raw_max_points": _f(c.raw_max_points),
                    "effective_max_points": _f(c.effective_max_points),
                    "status": c.status,
                    "weight_profile_id": c.weight_profile_id,
                    "subcomponents": json.loads(c.subcomponents_json or "{}"),
                    "reason_codes": json.loads(c.reason_codes_json or "[]"),
                }
                for c in comps
            ],
            "sections": report_obj,
            "phase5_eligibility_payload": p5_payload,
        }
    return _envelope(
        as_of=snap.session_date.isoformat(),
        status=snap.clearance_state,
        source_freshness=src_cov,
        coverage={"source_coverage_pct": snap.source_coverage_pct},
        reason_codes=p5_payload.get("reason_codes") or [],
        data={"report": out},
    )


@router.get("/reports")
def api_list_reports(
    request: Request,
    session_str: str | None = Query(default=None, alias="session"),
    status: str | None = Query(default=None),
    clearance_state: str | None = Query(default=None),
    score_min: float | None = Query(default=None),
    score_max: float | None = Query(default=None),
    index_code: str | None = Query(default=None, alias="index"),
    fno_applicability: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=600),
    offset: int = Query(default=0, ge=0),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            run = _resolve_latest_run(s, session_str)
            if run is None:
                return _envelope(
                    as_of=session_str,
                    status="NO_RUN",
                    coverage={"total": 0, "returned": 0},
                    data={"run_id": None, "total": 0, "limit": limit, "offset": offset, "items": []},
                )
            q = (
                select(ResearchReportSnapshot)
                .options(
                    defer(ResearchReportSnapshot.report_json),
                    defer(ResearchReportSnapshot.phase5_payload_json),
                )
                .where(ResearchReportSnapshot.research_run_id == run.id)
            )
            if status:
                q = q.where(ResearchReportSnapshot.final_outcome_status == status.strip().upper())
            if clearance_state:
                q = q.where(ResearchReportSnapshot.clearance_state == clearance_state.strip().upper())
            if fno_applicability:
                q = q.where(ResearchReportSnapshot.fno_applicability == fno_applicability.strip().upper())
            if score_min is not None:
                q = q.where(ResearchReportSnapshot.final_score_100 >= Decimal(str(score_min)))
            if score_max is not None:
                q = q.where(ResearchReportSnapshot.final_score_100 <= Decimal(str(score_max)))

            rows = s.scalars(q.order_by(desc(ResearchReportSnapshot.final_score_100), ResearchReportSnapshot.symbol.asc())).all()
            filtered = []
            for r in rows:
                idx_list = json.loads(r.index_memberships_json or "[]")
                if index_code and index_code.strip().upper() not in idx_list:
                    continue
                if search:
                    needle = search.strip().lower()
                    if needle not in r.symbol.lower() and needle not in r.company_name.lower():
                        continue
                filtered.append({
                    "report_id": r.id,
                    "security_id": r.security_id,
                    "symbol": r.symbol,
                    "company_name": r.company_name,
                    "index_memberships": idx_list,
                    "session_date": r.session_date.isoformat(),
                    "phase3_technical_state": r.phase3_technical_state,
                    "provisional_score_90": _f(r.provisional_score_90),
                    "catalyst_points_earned": _f(r.catalyst_points_earned),
                    "catalyst_points_available": _f(r.catalyst_points_available),
                    "final_score_100": _f(r.final_score_100),
                    "final_score_band": r.final_score_band,
                    "final_outcome_status": r.final_outcome_status,
                    "weight_profile_id": r.weight_profile_id,
                    "clearance_state": r.clearance_state,
                    "phase5_handoff_action": r.phase5_handoff_action,
                    "fno_applicability": r.fno_applicability,
                    "fno_quadrant": r.fno_quadrant,
                    "in_fno_ban": r.in_fno_ban,
                    "next_event_date": r.next_event_date.isoformat() if r.next_event_date else None,
                    "next_event_type": r.next_event_type,
                    "source_coverage_pct": r.source_coverage_pct,
                    "primary_reason_code": r.primary_reason_code,
                })

            total = len(filtered)
            page = filtered[offset : offset + limit]
            src_cov = json.loads(run.source_coverage_json or "{}")
        return _envelope(
            as_of=run.session_date.isoformat(),
            status=run.status,
            source_freshness=src_cov,
            coverage={"expected_securities": run.expected_securities, "processed_securities": run.processed_securities, "filtered_total": total},
            data={"run_id": run.id, "total": total, "limit": limit, "offset": offset, "items": page},
        )

    is_hist = bool(session_str)
    return nse_swing_cache.build_http_response(
        request,
        "research_snapshot_immutable" if is_hist else "research_latest",
        {
            "ep": "research_reports",
            "session": session_str or "latest",
            "status": status,
            "clearance_state": clearance_state,
            "score_min": score_min,
            "score_max": score_max,
            "index": index_code,
            "fno_applicability": fno_applicability,
            "search": search,
            "limit": limit,
            "offset": offset,
        },
        _load,
        tags=[f"research_hist:{session_str}"] if is_hist else ["research_latest"],
    )


@router.get("/runs/latest")
def api_latest_research_run(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            run = _resolve_latest_run(s)
            if run is None:
                raise HTTPException(status_code=404, detail="No Phase 4 research runs available yet.")
            run_id = run.id
        svc = ResearchOrchestratorService(session_factory=SessionLocal)
        return svc.get_run_coverage(run_id)

    return nse_swing_cache.build_http_response(
        request, "research_latest", {"ep": "research_latest_run"}, _load, tags=["research_latest"]
    )


@router.get("/runs/{run_id}/coverage")
def api_run_coverage(request: Request, run_id: str) -> Response:
    def _load() -> dict[str, Any]:
        svc = ResearchOrchestratorService(session_factory=SessionLocal)
        try:
            return svc.get_run_coverage(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    return nse_swing_cache.build_http_response(
        request, "research_snapshot_immutable", {"ep": "research_run_cov", "run_id": run_id}, _load, tags=[f"research_hist:{run_id}"]
    )


class RecomputeRequest(BaseModel):
    force_new: bool = True
    reason: str = Field(default="Authorized Phase 4 recomputation after correction/update")


@router.post("/runs/{run_id}/recompute")
def api_recompute_run(
    run_id: str,
    body: RecomputeRequest,
    x_admin_token: str | None = Header(default=None),
    x_reviewer_actor: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_or_reviewer(x_admin_token, require_actor=True, x_reviewer_actor=x_reviewer_actor)
    with SessionLocal() as s:
        orig = s.get(ResearchRun, run_id)
        if orig is None:
            raise HTTPException(status_code=404, detail=f"ResearchRun '{run_id}' not found.")
        session_dt = orig.session_date
        p2_id = orig.phase2_run_id
        p3_id = orig.phase3_provisional_run_id
        d_mode = orig.data_mode

    svc = ResearchOrchestratorService(session_factory=SessionLocal)
    res = svc.run_research_for_session(
        session_dt,
        phase2_run_id=p2_id,
        phase3_provisional_run_id=p3_id,
        data_mode=d_mode,
        force_new=body.force_new,
        skip_source_ingestion=True,
    )
    return res
