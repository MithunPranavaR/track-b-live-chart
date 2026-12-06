"""Read-Only FastAPI Router for Phase 3 Eligibility Screening & 100-Point Ranking (Section 18).

Endpoints mounted at `/api/screening`:
- GET  /api/screening/runs/latest
- GET  /api/screening/runs
- GET  /api/screening/runs/{run_id}
- GET  /api/screening/runs/{run_id}/coverage
- POST /api/screening/runs/{session_date}/replay   (admin-protected, async background execution)
- GET  /api/screening/runs/{run_id}/ranked
- GET  /api/screening/runs/{run_id}/results
- GET  /api/screening/runs/{run_id}/results/{security_id}
- GET  /api/screening/results/{security_id}/history?from=YYYY-MM-DD&to=YYYY-MM-DD
- GET  /api/screening/reasons/catalog
- GET  /api/screening/runs/{run_id}/market-score
- GET  /api/screening/runs/{run_id}/benchmarks
- GET  /api/screening/runs/{run_id}/coverage-by-index
- GET  /api/screening/runs/{run_id}/export.csv
- GET  /api/screening/extensions
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, func, or_, select

from app import config
from app.screening.config import load_phase3_config
from app.screening.contracts import REASON_CATALOG, STRATEGY_EXTENSIONS_REGISTRY
from app.screening.models import (
    ScreeningRun,
    StockScreeningReason,
    StockScreeningResult,
    StockScreeningScoreComponent,
)
from app.screening.service import ScreeningOrchestratorService
from app.services.nse_swing.cache_service import nse_swing_cache
from app.storage.database import SessionLocal

router = APIRouter()


def _f(v: Decimal | float | None) -> float | None:
    return float(v) if v is not None else None


def _check_admin(x_admin_token: str | None) -> None:
    expected = config.INGESTION_ADMIN_TOKEN
    if expected and (x_admin_token or "").strip() != expected:
        raise HTTPException(status_code=403, detail="Admin token required for screening replay operations.")


def _serialize_result(
    r: StockScreeningResult,
    *,
    components: list[StockScreeningScoreComponent] | None = None,
    reasons: list[StockScreeningReason] | None = None,
) -> dict[str, Any]:
    ev = json.loads(r.evidence_summary_json or "{}")
    bench_res = json.loads(r.benchmark_resolution_json or "{}")
    prelim_risk = json.loads(r.preliminary_risk_json or "{}")
    hard_gates = json.loads(r.hard_gate_summary_json or "{}")
    setup_filters = json.loads(r.setup_filter_summary_json or "{}")

    all_reasons_out = [
        {
            "reason_code": rr.reason_code,
            "severity": rr.severity,
            "category": rr.category,
            "title": rr.title,
            "message": rr.message,
            "observed_value": json.loads(rr.observed_value_json or "null"),
            "threshold": json.loads(rr.threshold_json or "{}"),
            "source_feature": rr.source_feature,
            "source_snapshot_id": rr.source_snapshot_id,
            "blocking": rr.blocking,
            "is_primary": rr.is_primary,
            "reconsider_when": rr.reconsider_when,
        }
        for rr in (reasons or [])
    ]
    primary_reason = next((x for x in all_reasons_out if x["is_primary"]), all_reasons_out[0] if all_reasons_out else None)

    return {
        "result_id": r.id,
        "run_id": r.screening_run_id,
        "scan_session": r.scan_session.isoformat(),
        "security": {
            "security_id": r.security_id,
            "security_key": r.security_key,
            "symbol": r.symbol,
            "company_name": r.company_name,
            "exchange": r.exchange,
            "series": r.series,
        },
        "index_memberships": json.loads(r.index_memberships_json or "[]"),
        "outcome_status": r.outcome_status,
        "primary_reason_code": r.primary_reason_code,
        "primary_reason": primary_reason,
        "decision_summary": r.decision_summary,
        "all_reasons": all_reasons_out,
        "score": {
            "fixed_weight_points_earned": _f(r.fixed_weight_points_earned),
            "fixed_weight_points_available": _f(r.fixed_weight_points_available),
            "unknown_points": _f(r.unknown_points),
            "score_coverage_pct": _f(r.score_coverage_pct),
            "provisional_score_points": _f(r.provisional_score_points),
            "provisional_score_available_points": _f(r.provisional_score_available_points),
            "provisional_display": (
                f"{float(r.provisional_score_points):.1f} / {int(r.provisional_score_available_points)}"
                if (r.provisional_score_points is not None and r.provisional_score_available_points is not None)
                else None
            ),
            "final_score_out_of_100": _f(r.final_score_out_of_100),
            "score_status": r.score_status,
            "score_band": r.score_band,
            "category_breakdown": ev.get("category_breakdown") or {},
            "components": [
                {
                    "category_code": c.category_code,
                    "component_code": c.component_code,
                    "max_points": _f(c.max_points),
                    "awarded_points": _f(c.awarded_points),
                    "available_points": _f(c.available_points),
                    "unknown_points": _f(c.unknown_points),
                    "input_value": json.loads(c.input_value_json or "null"),
                    "threshold": json.loads(c.threshold_json or "{}"),
                    "component_status": c.component_status,
                    "explanation_template_code": c.explanation_template_code,
                }
                for c in (components or [])
            ],
        },
        "rank": r.rank,
        "rank_cohort_id": r.rank_cohort_id,
        "rank_comparability_status": r.rank_comparability_status,
        "tie_break_evidence": ev.get("tie_break_evidence") or {},
        "benchmark": {
            "benchmark_type": r.benchmark_type,
            "benchmark_code": r.benchmark_code,
            "is_proxy": r.benchmark_is_proxy,
            **bench_res,
        },
        "hard_gates": hard_gates,
        "setup_filters": setup_filters,
        "preliminary_risk": prelim_risk,
        "feature_summary": ev.get("feature_snapshot_summary") or {},
        "lineage": {
            "feature_snapshot_id": r.feature_snapshot_id,
            "phase1_snapshot_bundle_id": r.phase1_snapshot_bundle_id,
            "feature_set_version": r.feature_set_version,
            "model_version": r.model_version,
            "config_hash": r.config_hash,
        },
        "calculated_at": r.calculated_at.isoformat(),
    }


@router.get("/runs/latest")
def api_screening_runs_latest(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            latest = s.scalar(
                select(ScreeningRun)
                .where(ScreeningRun.is_latest_for_session.is_(True))
                .order_by(desc(ScreeningRun.scan_session), desc(ScreeningRun.created_at))
                .limit(1)
            )
            if latest is None:
                latest = s.scalar(select(ScreeningRun).order_by(desc(ScreeningRun.created_at)).limit(1))
            if latest is None:
                raise HTTPException(status_code=404, detail="No Phase 3 screening runs available yet.")
            svc = ScreeningOrchestratorService(session_factory=SessionLocal)
            return svc.get_run_summary(latest.id)

    return nse_swing_cache.build_http_response(
        request, "screening_latest", {"ep": "screening_latest"}, _load, tags=["screening_latest", "latest_scan"]
    )


@router.get("/runs")
def api_list_screening_runs(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            total = int(s.scalar(select(func.count(ScreeningRun.id))) or 0)
            rows = s.scalars(
                select(ScreeningRun).order_by(desc(ScreeningRun.scan_session), desc(ScreeningRun.created_at)).offset(offset).limit(limit)
            ).all()
        svc = ScreeningOrchestratorService(session_factory=SessionLocal)
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [svc.get_run_summary(r.id) for r in rows],
        }

    return nse_swing_cache.build_http_response(
        request, "screening_latest", {"ep": "screening_runs", "limit": limit, "offset": offset}, _load, tags=["screening_latest"]
    )


@router.get("/runs/{run_id}")
def api_get_screening_run(request: Request, run_id: str) -> Response:
    def _load() -> dict[str, Any]:
        svc = ScreeningOrchestratorService(session_factory=SessionLocal)
        try:
            return svc.get_run_summary(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return nse_swing_cache.build_http_response(
        request, "screening_run", {"ep": "screening_run", "run_id": run_id}, _load, tags=[f"screening_run:{run_id}"]
    )


@router.get("/runs/{run_id}/coverage")
def api_get_screening_run_coverage(run_id: str) -> dict[str, Any]:
    svc = ScreeningOrchestratorService(session_factory=SessionLocal)
    try:
        rep = svc.get_run_summary(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "run_id": rep["run_id"],
        "scan_session": rep["scan_session"],
        "status": rep["status"],
        "expected_security_count": rep["expected_security_count"],
        "terminal_result_count": rep["terminal_result_count"],
        "completeness_invariant_passed": rep["terminal_result_count"] == rep["expected_security_count"] and rep["expected_security_count"] > 0,
        "outcome_counts": (rep["metrics"] or {}).get("outcome_counts", {}),
        "coverage_by_index": rep["coverage_by_index"],
        "alerts": rep["alerts"],
    }


class ScreeningReplayIn(BaseModel):
    replay_reason: str = Field(default="ADMIN_SCREENING_REPLAY", max_length=200)


@router.post("/runs/{session_date}/replay")
def api_replay_screening_run(
    session_date: date,
    payload: ScreeningReplayIn | None = None,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_admin(x_admin_token)
    svc = ScreeningOrchestratorService(session_factory=SessionLocal)
    reason = payload.replay_reason if payload else "ADMIN_SCREENING_REPLAY"
    return svc.submit_background_replay(session_date, replay_reason=reason)


def _query_results_paginated(
    *,
    run_id: str,
    status: str | None,
    reason_code: str | None,
    index_code: str | None,
    benchmark: str | None,
    score_band: str | None,
    rs_sign: str | None,
    search: str | None,
    ranked_only: bool,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    with SessionLocal() as s:
        run = s.get(ScreeningRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Screening run {run_id} not found.")

        q = select(StockScreeningResult).where(StockScreeningResult.screening_run_id == run_id)
        if ranked_only:
            q = q.where(StockScreeningResult.rank.is_not(None))
        if status:
            q = q.where(StockScreeningResult.outcome_status == status.strip().upper())
        if score_band:
            q = q.where(StockScreeningResult.score_band == score_band.strip().upper())
        if benchmark:
            q = q.where(StockScreeningResult.benchmark_code == benchmark.strip().upper())
        if rs_sign == "positive":
            q = q.where(StockScreeningResult.rs_excess_nifty_5d > 0)
        elif rs_sign == "negative":
            q = q.where(StockScreeningResult.rs_excess_nifty_5d <= 0)
        if search:
            pat = f"%{search.strip().upper()}%"
            q = q.where(or_(StockScreeningResult.symbol.ilike(pat), StockScreeningResult.company_name.ilike(pat)))
        if index_code:
            q = q.where(StockScreeningResult.index_memberships_json.contains(f'"{index_code.strip().upper()}"'))
        if reason_code:
            subq = select(StockScreeningReason.screening_result_id).where(
                StockScreeningReason.reason_code == reason_code.strip().upper()
            )
            q = q.where(StockScreeningResult.id.in_(subq))

        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        order_cols = (
            [asc(StockScreeningResult.rank), desc(StockScreeningResult.provisional_score_points), asc(StockScreeningResult.symbol)]
            if ranked_only
            else [asc(StockScreeningResult.rank.is_(None)), asc(StockScreeningResult.rank), desc(StockScreeningResult.fixed_weight_points_earned), asc(StockScreeningResult.symbol)]
        )
        rows = s.scalars(q.order_by(*order_cols).offset(offset).limit(limit)).all()
        res_ids = [r.id for r in rows]

        reasons_by_rid: dict[str, list[StockScreeningReason]] = {}
        if res_ids:
            for rr in s.scalars(select(StockScreeningReason).where(StockScreeningReason.screening_result_id.in_(res_ids))).all():
                reasons_by_rid.setdefault(rr.screening_result_id, []).append(rr)

        # Reason-code facet frequencies across the full run (for ledger filtering!)
        facet_rows = s.execute(
            select(StockScreeningReason.reason_code, func.count(StockScreeningReason.id))
            .join(StockScreeningResult, StockScreeningResult.id == StockScreeningReason.screening_result_id)
            .where(StockScreeningResult.screening_run_id == run_id, StockScreeningReason.blocking.is_(True))
            .group_by(StockScreeningReason.reason_code)
            .order_by(desc(func.count(StockScreeningReason.id)))
            .limit(30)
        ).all()

        return {
            "run_id": run_id,
            "scan_session": run.scan_session.isoformat(),
            "status": run.status,
            "model_version": run.model_version,
            "config_hash": run.config_hash,
            "total": total,
            "limit": limit,
            "offset": offset,
            "reason_facets": {code: int(cnt) for code, cnt in facet_rows},
            "items": [_serialize_result(r, reasons=reasons_by_rid.get(r.id, [])) for r in rows],
        }


@router.get("/runs/{run_id}/ranked")
def api_screening_ranked(
    request: Request,
    run_id: str,
    status: str | None = Query(default=None),
    index_code: str | None = Query(default=None),
    benchmark: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    rs_sign: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Response:
    cfg = load_phase3_config()
    return nse_swing_cache.build_http_response(
        request,
        "screening_results",
        {
            "ep": "screening_ranked",
            "run_id": run_id,
            "model_version": cfg.version,
            "config_hash": cfg.config_hash,
            "status": status,
            "index_code": index_code,
            "benchmark": benchmark,
            "reason_code": reason_code,
            "rs_sign": rs_sign,
            "limit": limit,
            "offset": offset,
        },
        lambda: _query_results_paginated(
            run_id=run_id,
            status=status,
            reason_code=reason_code,
            index_code=index_code,
            benchmark=benchmark,
            score_band=None,
            rs_sign=rs_sign,
            search=None,
            ranked_only=True,
            limit=limit,
            offset=offset,
        ),
        tags=[f"screening_run:{run_id}", "screening_results"],
    )


@router.get("/runs/{run_id}/results")
def api_screening_results(
    request: Request,
    run_id: str,
    status: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    index_code: str | None = Query(default=None),
    benchmark: str | None = Query(default=None),
    score_band: str | None = Query(default=None),
    rs_sign: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Response:
    cfg = load_phase3_config()
    return nse_swing_cache.build_http_response(
        request,
        "screening_results",
        {
            "ep": "screening_results",
            "run_id": run_id,
            "model_version": cfg.version,
            "config_hash": cfg.config_hash,
            "status": status,
            "reason_code": reason_code,
            "index_code": index_code,
            "benchmark": benchmark,
            "score_band": score_band,
            "rs_sign": rs_sign,
            "search": search,
            "limit": limit,
            "offset": offset,
        },
        lambda: _query_results_paginated(
            run_id=run_id,
            status=status,
            reason_code=reason_code,
            index_code=index_code,
            benchmark=benchmark,
            score_band=score_band,
            rs_sign=rs_sign,
            search=search,
            ranked_only=False,
            limit=limit,
            offset=offset,
        ),
        tags=[f"screening_run:{run_id}", "screening_results"],
    )


@router.get("/runs/{run_id}/results/{security_id}")
def api_screening_result_detail(run_id: str, security_id: str) -> dict[str, Any]:
    ident = security_id.strip()
    ident_u = ident.upper()
    with SessionLocal() as s:
        rec = s.scalar(
            select(StockScreeningResult).where(
                StockScreeningResult.screening_run_id == run_id,
                or_(
                    StockScreeningResult.security_id == ident,
                    StockScreeningResult.security_key == ident,
                    StockScreeningResult.symbol == ident_u,
                ),
            )
        )
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Screening result for {security_id} not found in run {run_id}.")
        comps = s.scalars(
            select(StockScreeningScoreComponent).where(StockScreeningScoreComponent.screening_result_id == rec.id)
        ).all()
        reasons = s.scalars(
            select(StockScreeningReason).where(StockScreeningReason.screening_result_id == rec.id)
        ).all()
        return _serialize_result(rec, components=comps, reasons=reasons)


@router.get("/results/{security_id}/history")
def api_screening_result_history(
    security_id: str,
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    ident = security_id.strip()
    ident_u = ident.upper()
    with SessionLocal() as s:
        q = (
            select(StockScreeningResult)
            .join(ScreeningRun, ScreeningRun.id == StockScreeningResult.screening_run_id)
            .where(
                ScreeningRun.is_latest_for_session.is_(True),
                or_(
                    StockScreeningResult.security_id == ident,
                    StockScreeningResult.security_key == ident,
                    StockScreeningResult.symbol == ident_u,
                ),
            )
        )
        if from_date:
            q = q.where(StockScreeningResult.scan_session >= from_date)
        if to_date:
            q = q.where(StockScreeningResult.scan_session <= to_date)
        rows = s.scalars(q.order_by(desc(StockScreeningResult.scan_session)).limit(limit)).all()
        return {
            "security_id": security_id,
            "count": len(rows),
            "items": [_serialize_result(r) for r in rows],
        }


@router.get("/reasons/catalog")
def api_reasons_catalog() -> dict[str, Any]:
    cfg = load_phase3_config()
    return {
        "model_version": cfg.version,
        "count": len(REASON_CATALOG),
        "reasons": REASON_CATALOG,
    }


@router.get("/runs/{run_id}/market-score")
def api_screening_market_score(run_id: str) -> dict[str, Any]:
    svc = ScreeningOrchestratorService(session_factory=SessionLocal)
    try:
        rep = svc.get_run_summary(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "run_id": rep["run_id"],
        "scan_session": rep["scan_session"],
        "model_version": rep["model_version"],
        "market_score": rep["market_score"],
    }


@router.get("/runs/{run_id}/benchmarks")
def api_screening_benchmarks(run_id: str) -> dict[str, Any]:
    svc = ScreeningOrchestratorService(session_factory=SessionLocal)
    try:
        rep = svc.get_run_summary(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "run_id": rep["run_id"],
        "scan_session": rep["scan_session"],
        "count": len(rep["benchmarks"]),
        "items": rep["benchmarks"],
    }


@router.get("/runs/{run_id}/coverage-by-index")
def api_screening_coverage_by_index(run_id: str) -> dict[str, Any]:
    svc = ScreeningOrchestratorService(session_factory=SessionLocal)
    try:
        rep = svc.get_run_summary(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "run_id": rep["run_id"],
        "scan_session": rep["scan_session"],
        "expected_security_count": rep["expected_security_count"],
        "terminal_result_count": rep["terminal_result_count"],
        "overlap_note": "Index counts may overlap because securities belonging to multiple indices appear in each member index while counted once in deduplicated totals.",
        "items": rep["coverage_by_index"],
    }


@router.get("/runs/{run_id}/export.csv")
def api_screening_export_csv(run_id: str, status: str | None = Query(default=None)) -> Response:
    with SessionLocal() as s:
        run = s.get(ScreeningRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Screening run {run_id} not found.")
        q = select(StockScreeningResult).where(StockScreeningResult.screening_run_id == run_id)
        if status:
            q = q.where(StockScreeningResult.outcome_status == status.strip().upper())
        rows = s.scalars(
            q.order_by(asc(StockScreeningResult.rank.is_(None)), asc(StockScreeningResult.rank), asc(StockScreeningResult.symbol))
        ).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "rank", "symbol", "company_name", "index_memberships", "outcome_status",
        "score_earned", "score_available", "unknown_points", "score_status", "score_band",
        "rank_cohort_id", "comparability", "benchmark_code", "benchmark_type", "is_proxy",
        "rs_excess_nifty_5d", "primary_reason_code", "decision_summary",
    ])
    for r in rows:
        writer.writerow([
            r.rank if r.rank is not None else "",
            r.symbol,
            r.company_name,
            "|".join(json.loads(r.index_memberships_json or "[]")),
            r.outcome_status,
            float(r.fixed_weight_points_earned),
            float(r.fixed_weight_points_available),
            float(r.unknown_points),
            r.score_status,
            r.score_band or "",
            r.rank_cohort_id or "",
            r.rank_comparability_status,
            r.benchmark_code or "",
            r.benchmark_type,
            r.benchmark_is_proxy,
            float(r.rs_excess_nifty_5d) if r.rs_excess_nifty_5d is not None else "",
            r.primary_reason_code or "",
            r.decision_summary,
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="phase3_screening_{run_id}.csv"'},
    )


@router.get("/extensions")
def api_screening_extensions(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        cfg = load_phase3_config()
        return {
            "model_version": cfg.version,
            "shared_core_breakout_score_accepts_experimental_signals": False,
            "subweight_validation": cfg.subweight_validation,
            "extensions": list(STRATEGY_EXTENSIONS_REGISTRY),
        }

    return nse_swing_cache.build_http_response(
        request, "screening_static", {"ep": "screening_extensions"}, _load, tags=["screening_static"]
    )
