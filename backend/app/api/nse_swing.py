"""FastAPI Router for the Isolated NSE Index-Union Swing-Trading Stock Selection Engine (`/api/nse-swing`).

Security & Operational Rules:
- Zero live broker order endpoints (research & paper-trading plans ONLY).
- Full ingestion and daily scans execute asynchronously on background workers (never blocking HTTP handlers).
- All list endpoints are paginated; UTC ISO timestamps returned; zero secrets ever exposed.
- Manual trigger/repair endpoints check optional `X-Admin-Token` when `INGESTION_ADMIN_TOKEN` is configured.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import defer

from app import config
from app.services.nse_swing.adapters import UpstoxMarketDataAdapter
from app.services.nse_swing.backtester import run_historical_parity_backtest
from app.services.nse_swing.cache_service import nse_swing_cache, resolve_user_scope
from app.services.nse_swing.calendar_service import IST, REGULAR_CLOSE_IST, default_calendar
from app.services.nse_swing.config_loader import load_swing_config
from app.services.nse_swing.freshness_service import (
    MarketDataFreshnessService,
    get_active_pipeline_status,
    run_freshness_aware_daily_pipeline,
    submit_background_daily_pipeline,
)
from app.services.nse_swing.ingestion_orchestrator import (
    IngestionOrchestrator,
    get_history_completeness_summary,
)
from app.services.nse_swing.models import (
    NseSwingBacktestRun,
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingDataQualityEvent,
    NseSwingIndexDefinition,
    NseSwingIngestionRun,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingPaperTrade,
    NseSwingRuleResult,
    NseSwingScanRun,
    NseSwingStockResult,
    NseSwingTradePlan,
)
from app.services.nse_swing.rejection_funnel import (
    compute_rejection_funnel,
    run_threshold_sensitivity_diagnostic,
)
from app.services.nse_swing.scan_orchestrator import (
    ScanOrchestrator,
    _load_delivery_bulk,
    _load_index_bars,
    _load_intraday_15m_bulk,
    _load_phase4_research_bulk,
    _load_stock_bars_bulk,
)
from app.services.nse_swing.stock_intelligence import (
    STOCK_INTELLIGENCE_VERSION,
    build_complete_stock_intelligence,
)
from app.services.nse_swing.trade_plan_and_paper import (
    _serialize_paper_trade,
    close_paper_trade,
    record_paper_entry,
)
from app.services.nse_swing.universe_service import (
    add_or_enable_index,
    disable_or_remove_index,
    get_active_universe_members,
    get_universe_summary,
    list_index_catalog_with_status,
)
from app.services.nse_swing.workspace_service import (
    add_to_holding,
    add_to_watchlist,
    build_daily_action_plan,
    create_portfolio_holding,
    delete_portfolio_holding,
    delete_watchlist_item,
    evaluate_workspace_alerts,
    get_live_stop_monitor_snapshot,
    get_portfolio_intelligence,
    list_watchlist,
    list_workspace_alerts,
    promote_watchlist_to_portfolio,
    record_partial_exit,
    update_alert_status,
    update_holding_stop,
    update_watchlist_item,
)
from app.storage.database import SessionLocal, ping_database

router = APIRouter()


def _check_admin_auth(x_admin_token: str | None) -> None:
    expected = config.INGESTION_ADMIN_TOKEN
    if expected and (x_admin_token or "").strip() != expected:
        raise HTTPException(status_code=403, detail="Admin token required for manual ingestion/repair triggers.")


# =============================================================================
# Request Models
# =============================================================================


class IngestionRunRequestIn(BaseModel):
    run_type: str = Field(default="DAILY_INCREMENTAL", pattern="^(INITIAL_BACKFILL|DAILY_INCREMENTAL|MASTER_REFRESH|MEMBERSHIP_REFRESH|MANUAL_REPAIR)$")
    target_trade_date: date | None = None
    window_sessions: int = Field(default=300, ge=20, le=500)
    delivery_days: int = Field(default=25, ge=1, le=90)
    dry_run: bool = False
    force_new: bool = False


class ScanTriggerRequestIn(BaseModel):
    trade_date: date | None = None
    reference_capital: float | None = Field(default=300_000.0, ge=100_000.0, le=500_000.0)
    risk_per_trade_pct: float | None = Field(default=0.35, ge=0.05, le=0.50)
    sync_execute: bool = False
    auto_ingest_if_behind: bool = True
    force_reingest: bool = False
    sync_platform_phases: bool = True


class CacheInvalidateIn(BaseModel):
    scope: str = Field(default="tab", pattern="^(tab|summaries|all)$")
    tab: str | None = None


class PaperEntryIn(BaseModel):
    plan_id: str
    observed_fill_price: float | None = Field(default=None, gt=0)
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


class PaperExitIn(BaseModel):
    exit_price: float = Field(..., gt=0)
    exit_reason: str = Field(default="MANUAL_PAPER_EXIT")


class UniverseIndexAddIn(BaseModel):
    index_code: str = Field(..., min_length=3, max_length=48)
    display_name: str | None = Field(default=None, max_length=128)
    index_kind: str | None = Field(default=None, pattern="^(BROAD_MARKET|SECTOR|THEMATIC|STRATEGY)$")
    csv_url: str | None = Field(default=None, max_length=512)
    fetch_constituents_now: bool = True
    experimental_opt_in: bool = False


class BacktestRunIn(BaseModel):
    start_date: date = Field(default=date(2026, 7, 1))
    end_date: date = Field(default=date(2026, 11, 27))
    initial_capital: float = Field(default=300_000.0, ge=100_000.0, le=500_000.0)
    risk_per_trade_pct: float = Field(default=0.35, ge=0.05, le=0.50)
    exit_target_mode: str = Field(default="target_1", pattern="^(target_1|target_2)$")
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


# =============================================================================
# 0. Central Market Data Freshness, Pipeline Status & Cache Observability
# =============================================================================


@router.get("/freshness")
def api_market_data_freshness(request: Request) -> Response:
    """Authoritative 12-field, 7-status MarketDataFreshnessService snapshot shared by all 11 tabs."""
    def _load() -> dict[str, Any]:
        return MarketDataFreshnessService(session_factory=SessionLocal).evaluate()

    return nse_swing_cache.build_http_response(
        request,
        "freshness",
        {"ep": "freshness"},
        _load,
        tags=["freshness"],
    )


@router.get("/pipeline/status")
def api_pipeline_status() -> Response:
    """Live non-cached status of background freshness-aware ingestion + scan pipeline."""
    payload = {
        "pipeline": get_active_pipeline_status(),
        "freshness": MarketDataFreshnessService(session_factory=SessionLocal).evaluate(),
    }
    return Response(
        content=json.dumps(payload, default=str),
        media_type="application/json",
        headers={"Cache-Control": "no-store, max-age=0", "X-Cache": "BYPASS"},
    )


@router.get("/cache/stats")
def api_cache_stats() -> Response:
    """Live shared cache health, hit ratio, Redis/fallback status, memory & per-policy counters."""
    stats = nse_swing_cache.get_stats()
    return Response(
        content=json.dumps(stats, default=str),
        media_type="application/json",
        headers={"Cache-Control": "no-store, max-age=0", "X-Cache": "BYPASS"},
    )


@router.post("/cache/invalidate")
def api_cache_invalidate(request: Request, payload: CacheInvalidateIn) -> dict[str, Any]:
    """Scoped cache invalidation for UI refresh controls (NEVER triggers market-data re-ingestion)."""
    user_scope = resolve_user_scope(request)
    if payload.scope == "all":
        res = nse_swing_cache.clear_all()
        return {"scope": "all", "reingestion_triggered": False, **res}
    if payload.scope == "summaries":
        res = nse_swing_cache.invalidate_tags([
            "freshness",
            "latest_scan",
            "screening_latest",
            "research_latest",
            "research_sources",
            "paper_trading",
            "system_health",
            "system_data_health",
            "system_scans",
            "ingestion",
            "universe",
            "backtests_list",
            f"user:{user_scope}:watchlist",
            f"user:{user_scope}:portfolio",
            f"user:{user_scope}:alerts",
            f"user:{user_scope}:action_plan",
        ])
        return {"scope": "summaries", "reingestion_triggered": False, **res}

    tab = (payload.tab or "").strip().lower()
    tab_tag_map: dict[str, list[str]] = {
        "dashboard": ["freshness", "latest_scan", "universe"],
        "phase23": ["freshness", "screening_latest", "screening_results"],
        "phase4_research": ["freshness", "research_latest", "research_news", "research_sources"],
        "phase5_paper": ["freshness", "paper_trading"],
        "phase6_hub": ["freshness", "system_health", "system_data_health", "system_scans", "system_config"],
        "ledger": ["freshness", "latest_scan"],
        "rejections": ["freshness", "latest_scan"],
        "plans_paper": ["freshness", "paper_trading", "latest_scan"],
        "ingestion": ["freshness", "ingestion", "universe"],
        "backtest": ["backtests_list"],
        "my_workspace": [
            "freshness",
            f"user:{user_scope}:watchlist",
            f"user:{user_scope}:portfolio",
            f"user:{user_scope}:alerts",
            f"user:{user_scope}:action_plan",
        ],
    }
    tags = tab_tag_map.get(tab, ["freshness", "latest_scan"])
    res = nse_swing_cache.invalidate_tags(tags)
    return {"scope": "tab", "tab": tab, "reingestion_triggered": False, **res}


# =============================================================================
# 1. Config & Phase 1 Universe / Ingestion Endpoints
# =============================================================================


@router.get("/config")
def get_engine_config(request: Request) -> Response:
    """Return validated strategy configuration, fixed 100-pt weights, scope locks & config hash."""
    def _load() -> dict[str, Any]:
        cfg = load_swing_config()
        return {
            "strategy_id": cfg.strategy_id,
            "strategy_version": cfg.strategy_version,
            "config_hash": cfg.config_hash,
            "indices": list(cfg.indices),
            "scoring_weights": cfg.scoring_weights,
            "config": cfg.raw,
            "calendar_version": default_calendar.version,
        }

    return nse_swing_cache.build_http_response(
        request, "reference_universe", {"ep": "config"}, _load, tags=["universe"]
    )


@router.get("/universe/summary")
def api_universe_summary(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            summary = get_universe_summary(s)
            completeness = get_history_completeness_summary(s, min_sessions=config.INGESTION_MINIMUM_HISTORY_SESSIONS)
        return {
            **summary,
            "history_completeness": completeness,
            "session_freshness": completeness.get("session_freshness"),
        }

    return nse_swing_cache.build_http_response(
        request,
        "ingestion_health",
        {"ep": "universe_summary"},
        _load,
        tags=["universe", "freshness", "ingestion"],
    )


@router.get("/universe/indices")
def api_universe_indices(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            summary = get_universe_summary(s)
        return {"configured_index_count": summary["configured_index_count"], "indices": summary["indices"]}

    return nse_swing_cache.build_http_response(
        request, "reference_universe", {"ep": "universe_indices"}, _load, tags=["universe"]
    )


@router.get("/universe/index-catalog")
def api_universe_index_catalog(
    request: Request,
    search: str | None = Query(None),
    index_kind: str | None = Query(None),
) -> Response:
    """Searchable catalog of 40+ official NSE Nifty indices with live added/enabled status."""
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            items = list_index_catalog_with_status(s, search=search, index_kind=index_kind)
        return {
            "total": len(items),
            "enabled_count": sum(1 for i in items if i["is_enabled"]),
            "items": items,
        }

    return nse_swing_cache.build_http_response(
        request,
        "reference_universe",
        {"ep": "universe_index_catalog", "search": search, "index_kind": index_kind},
        _load,
        tags=["universe"],
    )


_UNIVERSE_MUTATION_CACHE_TAGS = [
    "universe",
    "freshness",
    "ingestion",
    "latest_scan",
    "screening_latest",
    "screening_results",
    "research_latest",
    "paper_trading",
    "system_health",
    "system_data_health",
]


@router.post("/universe/indices/add")
def api_universe_index_add(
    payload: UniverseIndexAddIn,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Add or re-enable an official NSE Nifty index, validate live CSV, resolve keys, and propagate across all tabs."""
    _check_admin_auth(x_admin_token)
    try:
        with SessionLocal() as s:
            res = add_or_enable_index(
                s,
                index_code=payload.index_code,
                display_name=payload.display_name,
                index_kind=payload.index_kind,
                csv_url=payload.csv_url,
                fetch_constituents_now=payload.fetch_constituents_now,
                experimental_opt_in=payload.experimental_opt_in,
            )
            s.commit()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed validating or onboarding index {payload.index_code}: {exc}") from exc

    nse_swing_cache.invalidate_tags(_UNIVERSE_MUTATION_CACHE_TAGS)
    return res


@router.post("/universe/indices/{index_code}/enable")
def api_universe_index_enable(
    index_code: str,
    fetch_constituents_now: bool = Query(True),
    experimental_opt_in: bool = Query(False),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Re-enable an existing or catalog NSE index."""
    _check_admin_auth(x_admin_token)
    try:
        with SessionLocal() as s:
            res = add_or_enable_index(
                s,
                index_code=index_code,
                fetch_constituents_now=fetch_constituents_now,
                experimental_opt_in=experimental_opt_in,
            )
            s.commit()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed enabling index {index_code}: {exc}") from exc

    nse_swing_cache.invalidate_tags(_UNIVERSE_MUTATION_CACHE_TAGS)
    return res


@router.delete("/universe/indices/{index_code}")
def api_universe_index_remove(
    index_code: str,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Soft-disable/remove a non-benchmark NSE index while preserving all historical snapshots and scans."""
    _check_admin_auth(x_admin_token)
    try:
        with SessionLocal() as s:
            res = disable_or_remove_index(s, index_code)
            s.commit()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    nse_swing_cache.invalidate_tags(_UNIVERSE_MUTATION_CACHE_TAGS)
    return res


@router.get("/universe/stocks")
def api_universe_stocks(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    index_code: str | None = Query(None),
    search: str | None = Query(None),
    unresolved_only: bool = Query(False),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            members = get_active_universe_members(s)
        if index_code:
            members = [m for m in members if index_code in (m.get("memberships") or [])]
        if search:
            q = search.strip().upper()
            members = [m for m in members if q in m["symbol"].upper() or q in m["company_name"].upper()]
        if unresolved_only:
            members = [m for m in members if not m.get("provider_instrument_key")]

        total = len(members)
        start = (page - 1) * page_size
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": members[start : start + page_size],
        }

    return nse_swing_cache.build_http_response(
        request,
        "reference_universe",
        {
            "ep": "universe_stocks",
            "page": page,
            "page_size": page_size,
            "index_code": index_code,
            "search": search,
            "unresolved_only": unresolved_only,
        },
        _load,
        tags=["universe"],
    )


@router.get("/ingestion/health")
def api_ingestion_health(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        db_ok = ping_database()
        adapter = UpstoxMarketDataAdapter()
        with SessionLocal() as s:
            completeness = get_history_completeness_summary(s, min_sessions=config.INGESTION_MINIMUM_HISTORY_SESSIONS) if db_ok else {}
            latest_run = s.scalar(select(NseSwingIngestionRun).order_by(desc(NseSwingIngestionRun.started_at)).limit(1)) if db_ok else None
            open_dq_errors = int(
                s.scalar(
                    select(func.count(NseSwingDataQualityEvent.id)).where(
                        NseSwingDataQualityEvent.resolved.is_(False),
                        NseSwingDataQualityEvent.lifecycle_status.in_(["ACTIVE", "BLOCKING"]),
                        NseSwingDataQualityEvent.severity.in_(["ERROR", "CRITICAL"]),
                    )
                )
                or 0
            ) if db_ok else 0

        return {
            "database_connected": db_ok,
            "database_required": config.INGESTION_DATABASE_REQUIRED,
            "ingestion_enabled": config.INGESTION_ENABLED,
            "provider_credentials_configured": adapter.configured,
            "provider_rate_limiter": adapter.rate_limiter_stats,
            "calendar_version": default_calendar.version,
            "latest_completed_trading_day": default_calendar.get_latest_completed_trading_day().isoformat(),
            "history_completeness": completeness,
            "session_freshness": completeness.get("session_freshness") if isinstance(completeness, dict) else None,
            "open_critical_quality_events": open_dq_errors,
            "latest_run": {
                "run_id": latest_run.id,
                "run_type": latest_run.run_type,
                "status": latest_run.status,
                "target_trade_date": latest_run.target_trade_date.isoformat(),
                "completed_count": latest_run.completed_count,
                "expected_count": latest_run.expected_count,
                "failed_count": latest_run.failed_count,
            } if latest_run else None,
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
        }

    return nse_swing_cache.build_http_response(
        request,
        "ingestion_health",
        {"ep": "ingestion_health"},
        _load,
        tags=["ingestion", "freshness"],
    )


@router.get("/ingestion/runs")
def api_list_ingestion_runs(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            total = int(s.scalar(select(func.count(NseSwingIngestionRun.id))) or 0)
            rows = s.scalars(
                select(NseSwingIngestionRun)
                .order_by(desc(NseSwingIngestionRun.started_at))
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
            items = [
                {
                    "run_id": r.id,
                    "idempotency_key": r.idempotency_key,
                    "run_type": r.run_type,
                    "target_trade_date": r.target_trade_date.isoformat(),
                    "status": r.status,
                    "dry_run": r.dry_run,
                    "expected_count": r.expected_count,
                    "completed_count": r.completed_count,
                    "failed_count": r.failed_count,
                    "unresolved_count": r.unresolved_count,
                    "started_at": r.started_at.isoformat(),
                    "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                    "error_summary": r.error_summary,
                }
                for r in rows
            ]
        return {"total": total, "page": page, "page_size": page_size, "items": items}

    return nse_swing_cache.build_http_response(
        request,
        "ingestion_runs",
        {"ep": "ingestion_runs", "page": page, "page_size": page_size},
        _load,
        tags=["ingestion"],
    )


@router.get("/ingestion/runs/{run_id}")
def api_get_ingestion_run(run_id: str) -> dict[str, Any]:
    orch = IngestionOrchestrator(session_factory=SessionLocal)
    try:
        return orch.get_run_report(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/ingestion/runs")
def api_trigger_ingestion_run(
    payload: IngestionRunRequestIn,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_admin_auth(x_admin_token)
    target_d = payload.target_trade_date or default_calendar.get_latest_completed_trading_day()
    orch = IngestionOrchestrator(session_factory=SessionLocal)
    try:
        return orch.submit_background_run(
            payload.run_type,
            target_d,
            window_sessions=payload.window_sessions,
            dry_run=payload.dry_run,
            delivery_days=payload.delivery_days,
            force_new=payload.force_new,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/ingestion/membership/refresh")
def api_refresh_membership(
    dry_run: bool = Query(False),
    x_admin_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_admin_auth(x_admin_token)
    target_d = default_calendar.get_latest_completed_trading_day()
    orch = IngestionOrchestrator(session_factory=SessionLocal)
    return orch.submit_background_run("MEMBERSHIP_REFRESH", target_d, dry_run=dry_run, force_new=True)


@router.get("/ingestion/data-quality")
def api_data_quality_events(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    severity: str | None = Query(None),
    quality_code: str | None = Query(None),
    lifecycle_status: str | None = Query(None),
    include_historical: bool = Query(True),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            lc_rows = s.execute(
                select(NseSwingDataQualityEvent.lifecycle_status, func.count(NseSwingDataQualityEvent.id))
                .group_by(NseSwingDataQualityEvent.lifecycle_status)
            ).all()
            lifecycle_counts: dict[str, int] = {
                "ACTIVE": 0,
                "BLOCKING": 0,
                "QUARANTINED": 0,
                "RESOLVED": 0,
                "SUPERSEDED": 0,
            }
            for st, cnt in lc_rows:
                lifecycle_counts[str(st or "ACTIVE").upper()] = int(cnt or 0)

            q = select(NseSwingDataQualityEvent)
            if severity:
                q = q.where(NseSwingDataQualityEvent.severity == severity.upper())
            if quality_code:
                q = q.where(NseSwingDataQualityEvent.quality_code == quality_code.upper())
            if lifecycle_status:
                q = q.where(NseSwingDataQualityEvent.lifecycle_status == lifecycle_status.upper())
            elif not include_historical:
                q = q.where(NseSwingDataQualityEvent.lifecycle_status.in_(["ACTIVE", "BLOCKING", "QUARANTINED"]))

            total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
            rows = s.scalars(q.order_by(desc(NseSwingDataQualityEvent.created_at)).offset((page - 1) * page_size).limit(page_size)).all()
            items = [
                {
                    "id": r.id,
                    "run_id": r.run_id,
                    "dataset": r.dataset,
                    "symbol": r.symbol,
                    "trade_date": r.trade_date.isoformat() if r.trade_date else None,
                    "severity": r.severity,
                    "quality_code": r.quality_code,
                    "message": r.message,
                    "source_name": r.source_name,
                    "resolved": r.resolved,
                    "lifecycle_status": r.lifecycle_status,
                    "diagnostic_category": r.diagnostic_category,
                    "resolution_note": r.resolution_note,
                    "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
                    "superseded_by_run_id": r.superseded_by_run_id,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]
        current_unresolved = lifecycle_counts["ACTIVE"] + lifecycle_counts["BLOCKING"]
        historical_count = lifecycle_counts["RESOLVED"] + lifecycle_counts["SUPERSEDED"]
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "lifecycle_counts": lifecycle_counts,
            "current_unresolved_count": current_unresolved,
            "active_count": lifecycle_counts["ACTIVE"],
            "blocking_count": lifecycle_counts["BLOCKING"],
            "quarantined_count": lifecycle_counts["QUARANTINED"],
            "historical_count": historical_count,
            "items": items,
        }

    return nse_swing_cache.build_http_response(
        request,
        "data_quality",
        {
            "ep": "data_quality",
            "page": page,
            "page_size": page_size,
            "severity": severity,
            "quality_code": quality_code,
            "lifecycle_status": lifecycle_status,
            "include_historical": include_historical,
        },
        _load,
        tags=["ingestion"],
    )


# =============================================================================
# 2. Daily Scan Runs, All-Stock Scan Ledger, Stock Insight Detail & Rejection Ledger
# =============================================================================


@router.post("/scans/run")
def api_trigger_daily_scan(
    payload: ScanTriggerRequestIn,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Freshness-aware daily ingestion + canonical 501-stock scan trigger (Part C).

    NEVER blindly rescores stale persisted bars when behind expected NSE session:
    checks MarketDataFreshnessService first, triggers bounded-retry incremental ingestion
    when behind, prevents duplicate concurrent runs, and selectively invalidates latest caches.
    """
    _check_admin_auth(x_admin_token)
    if payload.sync_execute:
        return run_freshness_aware_daily_pipeline(
            session_factory=SessionLocal,
            requested_trade_date=payload.trade_date,
            auto_ingest_if_behind=payload.auto_ingest_if_behind,
            force_reingest=payload.force_reingest,
            reference_capital=payload.reference_capital,
            risk_per_trade_pct=payload.risk_per_trade_pct,
            sync_platform_phases=payload.sync_platform_phases,
        )
    return submit_background_daily_pipeline(
        session_factory=SessionLocal,
        requested_trade_date=payload.trade_date,
        auto_ingest_if_behind=payload.auto_ingest_if_behind,
        force_reingest=payload.force_reingest,
        reference_capital=payload.reference_capital,
        risk_per_trade_pct=payload.risk_per_trade_pct,
        sync_platform_phases=payload.sync_platform_phases,
    )


@router.get("/scans")
def api_list_scans(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            total = int(s.scalar(select(func.count(NseSwingScanRun.id))) or 0)
            rows = s.scalars(
                select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).offset((page - 1) * page_size).limit(page_size)
            ).all()
            items = [
                {
                    "run_id": r.id,
                    "trade_date": r.trade_date.isoformat(),
                    "strategy_version": r.strategy_version,
                    "config_hash": r.config_hash,
                    "data_mode": r.data_mode,
                    "status": r.status,
                    "expected_instruments": r.expected_instruments,
                    "processed_instruments": r.processed_instruments,
                    "failed_instruments": r.failed_instruments,
                    "completion_pct": r.completion_pct,
                    "market_regime": r.market_regime,
                    "market_score": r.market_score,
                    "state_counts": json.loads(r.state_counts_json or "{}"),
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]
        return {"total": total, "page": page, "page_size": page_size, "items": items}

    return nse_swing_cache.build_http_response(
        request,
        "scan_history",
        {"ep": "scans", "page": page, "page_size": page_size},
        _load,
        tags=["latest_scan"],
    )


@router.get("/scans/latest")
def api_latest_scan(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            latest = s.scalar(
                select(NseSwingScanRun)
                .where(NseSwingScanRun.status.in_(["COMPLETE", "PARTIAL"]))
                .order_by(desc(NseSwingScanRun.trade_date), desc(NseSwingScanRun.created_at))
                .limit(1)
            )
            if latest is None:
                latest = s.scalar(select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).limit(1))
            freshness = MarketDataFreshnessService(session_factory=SessionLocal).evaluate(s)
            if latest is None:
                return {"has_scan": False, "scan": None, "run_id": None, "freshness": freshness}
            orch = ScanOrchestrator(session_factory=SessionLocal)
            summary = orch.get_scan_summary(latest.id)
            return {"has_scan": True, "run_id": latest.id, "scan": summary, "freshness": freshness, **summary}

    return nse_swing_cache.build_http_response(
        request,
        "dashboard_summary",
        {"ep": "scans_latest"},
        _load,
        tags=["latest_scan", "freshness"],
        should_cache=lambda p: not p.get("has_scan") or p.get("status") in {"COMPLETE", "PARTIAL"},
    )


@router.get("/scans/{run_id}")
def api_get_scan(request: Request, run_id: str) -> Response:
    def _load() -> dict[str, Any]:
        orch = ScanOrchestrator(session_factory=SessionLocal)
        try:
            return orch.get_scan_summary(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return nse_swing_cache.build_http_response(
        request,
        "scan_immutable",
        {"ep": "scan_by_id", "run_id": run_id},
        _load,
        tags=[f"scan:{run_id}"],
        should_cache=lambda p: p.get("status") in {"COMPLETE", "PARTIAL"},
    )


@router.get("/scans/{run_id}/dashboard-highlights")
def api_scan_dashboard_highlights(request: Request, run_id: str) -> Response:
    """Lean Dashboard highlights payload (~10 KB vs 1.6 MB) — eliminates 4 heavy queries on Tab 1 load."""
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            scan_run = s.get(NseSwingScanRun, run_id)
            if scan_run is None:
                raise HTTPException(status_code=404, detail=f"Scan run {run_id} not found")
            highlight_states = ["ENTRY_READY", "TRADE_CANDIDATE", "PROVISIONAL_CANDIDATE", "PRE_BREAKOUT_WATCHLIST"]
            rows = s.scalars(
                select(NseSwingStockResult)
                .options(
                    defer(NseSwingStockResult.insight_report_json),
                    defer(NseSwingStockResult.features_json),
                )
                .where(
                    NseSwingStockResult.run_id == run_id,
                    NseSwingStockResult.state.in_(highlight_states),
                )
                .order_by(desc(NseSwingStockResult.score), NseSwingStockResult.symbol.asc())
            ).all()
            iids = [r.instrument_id for r in rows if r.instrument_id]
            failed_by_iid: dict[str, list[dict[str, Any]]] = {}
            if iids:
                for rr in s.scalars(
                    select(NseSwingRuleResult).where(
                        NseSwingRuleResult.run_id == run_id,
                        NseSwingRuleResult.instrument_id.in_(iids),
                        NseSwingRuleResult.passed.is_(False),
                    )
                ).all():
                    failed_by_iid.setdefault(rr.instrument_id, []).append({
                        "rule_id": rr.rule_id,
                        "category": rr.category,
                        "severity": rr.severity,
                        "observed_value": rr.observed_value,
                        "threshold_value": rr.threshold_value,
                        "unit": rr.unit,
                        "message": rr.message,
                        "reconsider_when": rr.reconsider_when,
                    })

            def _ser(r: NseSwingStockResult) -> dict[str, Any]:
                return {
                    "instrument_id": r.instrument_id,
                    "rank": r.rank,
                    "symbol": r.symbol,
                    "company_name": r.company_name,
                    "index_memberships": json.loads(r.index_memberships_json or "[]"),
                    "industry": r.industry,
                    "primary_benchmark_id": r.primary_benchmark_id,
                    "benchmark_type": r.benchmark_type,
                    "last_close": r.last_close,
                    "return_1d_pct": r.return_1d_pct,
                    "return_5d_pct": r.return_5d_pct,
                    "rs_vs_nifty_5d_pct": r.rs_vs_nifty_5d_pct,
                    "rs_vs_benchmark_5d_pct": r.rs_vs_benchmark_5d_pct,
                    "volume_ratio_20d": r.volume_ratio_20d,
                    "delivery_ratio_20d": r.delivery_ratio_20d,
                    "breakout_type": r.breakout_type,
                    "score": r.score,
                    "score_band": r.score_band,
                    "state": r.state,
                    "data_coverage_pct": r.data_coverage_pct,
                    "essential_data_complete": r.essential_data_complete,
                    "decision_summary": r.decision_summary,
                    "score_breakdown": json.loads(r.score_breakdown_json or "{}"),
                    "failed_rules": failed_by_iid.get(r.instrument_id, []),
                }

            serialized = [_ser(r) for r in rows]
            state_counts = json.loads(scan_run.state_counts_json or "{}")
            return {
                "run_id": run_id,
                "trade_date": scan_run.trade_date.isoformat(),
                "status": scan_run.status,
                "state_counts": state_counts,
                "cleared_candidates": [x for x in serialized if x["state"] in {"ENTRY_READY", "TRADE_CANDIDATE"}],
                "provisional_candidates": [x for x in serialized if x["state"] == "PROVISIONAL_CANDIDATE"],
                "pre_breakout_watchlist": [x for x in serialized if x["state"] == "PRE_BREAKOUT_WATCHLIST"],
            }

    return nse_swing_cache.build_http_response(
        request,
        "scan_immutable",
        {"ep": "dashboard_highlights", "run_id": run_id},
        _load,
        tags=[f"scan:{run_id}"],
        should_cache=lambda p: p.get("status") in {"COMPLETE", "PARTIAL"},
    )


@router.get("/scans/{run_id}/ledger")
@router.get("/scans/{run_id}/stocks")
def api_scan_stock_ledger(
    request: Request,
    run_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    state: str | None = Query(None),
    index_code: str | None = Query(None),
    benchmark_id: str | None = Query(None),
    breakout_type: str | None = Query(None),
    min_score: float | None = Query(None),
    rule_id: str | None = Query(None),
    search: str | None = Query(None),
    sort_by: str = Query("score"),
    sort_dir: str = Query("desc"),
) -> Response:
    """Complete paginated all-stock scan ledger including every rejected, blocked & data-incomplete constituent."""
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            q = (
                select(NseSwingStockResult)
                .options(
                    defer(NseSwingStockResult.insight_report_json),
                    defer(NseSwingStockResult.features_json),
                )
                .where(NseSwingStockResult.run_id == run_id)
            )
            if state:
                q = q.where(NseSwingStockResult.state == state)
            if benchmark_id:
                q = q.where(NseSwingStockResult.primary_benchmark_id == benchmark_id)
            if breakout_type:
                q = q.where(NseSwingStockResult.breakout_type == breakout_type)
            if min_score is not None:
                q = q.where(NseSwingStockResult.score >= min_score)

            rows = s.scalars(q.order_by(desc(NseSwingStockResult.score), NseSwingStockResult.symbol.asc())).all()
            row_iids = [r.instrument_id for r in rows if r.instrument_id]
            failed_by_iid: dict[str, list[dict[str, Any]]] = {}
            if row_iids:
                failed_rules_rows = s.scalars(
                    select(NseSwingRuleResult).where(
                        NseSwingRuleResult.run_id == run_id,
                        NseSwingRuleResult.instrument_id.in_(row_iids),
                        NseSwingRuleResult.passed.is_(False),
                    )
                ).all()
                for rr in failed_rules_rows:
                    failed_by_iid.setdefault(rr.instrument_id, []).append({
                        "rule_id": rr.rule_id,
                        "category": rr.category,
                        "severity": rr.severity,
                        "observed_value": rr.observed_value,
                        "threshold_value": rr.threshold_value,
                        "unit": rr.unit,
                        "message": rr.message,
                        "reconsider_when": rr.reconsider_when,
                    })

        items: list[dict[str, Any]] = []
        for r in rows:
            memberships = json.loads(r.index_memberships_json or "[]")
            f_rules = failed_by_iid.get(r.instrument_id, [])
            if index_code and index_code not in memberships:
                continue
            if rule_id and not any(fr["rule_id"] == rule_id for fr in f_rules):
                continue
            if search:
                q_s = search.strip().upper()
                if q_s not in r.symbol.upper() and q_s not in r.company_name.upper():
                    continue

            items.append({
                "instrument_id": r.instrument_id,
                "rank": r.rank,
                "symbol": r.symbol,
                "company_name": r.company_name,
                "index_memberships": memberships,
                "industry": r.industry,
                "primary_benchmark_id": r.primary_benchmark_id,
                "benchmark_type": r.benchmark_type,
                "last_close": r.last_close,
                "return_1d_pct": r.return_1d_pct,
                "return_5d_pct": r.return_5d_pct,
                "rs_vs_nifty_5d_pct": r.rs_vs_nifty_5d_pct,
                "rs_vs_benchmark_5d_pct": r.rs_vs_benchmark_5d_pct,
                "volume_ratio_20d": r.volume_ratio_20d,
                "delivery_ratio_20d": r.delivery_ratio_20d,
                "breakout_type": r.breakout_type,
                "score": r.score,
                "score_band": r.score_band,
                "state": r.state,
                "data_coverage_pct": r.data_coverage_pct,
                "essential_data_complete": r.essential_data_complete,
                "decision_summary": r.decision_summary,
                "score_breakdown": json.loads(r.score_breakdown_json or "{}"),
                "failed_rules": f_rules,
            })

        sort_reverse = str(sort_dir or "desc").lower() != "asc"
        sort_key_map = {
            "score": lambda x: (x["score"] is not None, float(x["score"] or 0.0)),
            "return_5d_pct": lambda x: (x["return_5d_pct"] is not None, float(x["return_5d_pct"] if x["return_5d_pct"] is not None else -9999.0)),
            "return_1d_pct": lambda x: (x["return_1d_pct"] is not None, float(x["return_1d_pct"] if x["return_1d_pct"] is not None else -9999.0)),
            "rs_vs_nifty_5d_pct": lambda x: (x["rs_vs_nifty_5d_pct"] is not None, float(x["rs_vs_nifty_5d_pct"] if x["rs_vs_nifty_5d_pct"] is not None else -9999.0)),
            "rs_vs_benchmark_5d_pct": lambda x: (x["rs_vs_benchmark_5d_pct"] is not None, float(x["rs_vs_benchmark_5d_pct"] if x["rs_vs_benchmark_5d_pct"] is not None else -9999.0)),
            "volume_ratio_20d": lambda x: (x["volume_ratio_20d"] is not None, float(x["volume_ratio_20d"] if x["volume_ratio_20d"] is not None else -1.0)),
            "symbol": lambda x: (True, str(x["symbol"] or "")),
        }
        if sort_by in sort_key_map:
            items.sort(key=sort_key_map[sort_by], reverse=sort_reverse if sort_by != "symbol" else (not sort_reverse))

        total = len(items)
        start = (page - 1) * page_size
        return {"run_id": run_id, "total": total, "page": page, "page_size": page_size, "sort_by": sort_by, "sort_dir": sort_dir, "items": items[start : start + page_size]}

    return nse_swing_cache.build_http_response(
        request,
        "ledger_page_historical",
        {
            "ep": "ledger",
            "run_id": run_id,
            "page": page,
            "page_size": page_size,
            "state": state,
            "index_code": index_code,
            "benchmark_id": benchmark_id,
            "breakout_type": breakout_type,
            "min_score": min_score,
            "rule_id": rule_id,
            "search": search,
            "sort_by": sort_by,
            "sort_dir": sort_dir,
        },
        _load,
        tags=[f"scan:{run_id}", f"ledger:{run_id}"],
        should_cache=lambda p: int(p.get("total") or 0) > 0 or bool(state or search or rule_id or index_code or breakout_type or min_score),
    )


@router.get("/scans/{run_id}/stock/{symbol}")
@router.get("/scans/{run_id}/stocks/{symbol}")
def api_stock_insight_detail(request: Request, run_id: str, symbol: str) -> Response:
    """Mandatory Section 9 Stock-Specific Insight Report + daily/intraday chart candles (for ANY stock, including rejected!)."""
    sym_u = symbol.strip().upper()
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            scan_run = s.get(NseSwingScanRun, run_id)
            rec = s.scalar(
                select(NseSwingStockResult).where(
                    NseSwingStockResult.run_id == run_id,
                    NseSwingStockResult.symbol == sym_u,
                )
            )
            if rec is None:
                raise HTTPException(status_code=404, detail=f"Stock {sym_u} not found in scan run {run_id}")
            instr = s.get(NseSwingInstrument, rec.instrument_id) if rec.instrument_id else None
            rules = s.scalars(
                select(NseSwingRuleResult).where(
                    NseSwingRuleResult.run_id == run_id,
                    NseSwingRuleResult.instrument_id == rec.instrument_id,
                )
            ).all()
            bar_q = select(NseSwingDailyStockBar).where(
                NseSwingDailyStockBar.instrument_id == rec.instrument_id,
                NseSwingDailyStockBar.interval == "1d",
            )
            if scan_run is not None:
                bar_q = bar_q.where(NseSwingDailyStockBar.trade_date <= scan_run.trade_date)
            bars = s.scalars(bar_q.order_by(NseSwingDailyStockBar.trade_date.desc()).limit(120)).all()
            bars = list(reversed(bars))
            plan = s.scalar(
                select(NseSwingTradePlan).where(
                    NseSwingTradePlan.run_id == run_id,
                    NseSwingTradePlan.instrument_id == rec.instrument_id,
                )
            )

            insight_rep = json.loads(rec.insight_report_json or "{}")
            if "twelve_method_matrix" not in insight_rep and scan_run is not None:
                td = scan_run.trade_date
                iid = rec.instrument_id
                idx_bars = _load_index_bars(s, td)
                s_bars = _load_stock_bars_bulk(s, [iid], td) if iid else {}
                delivs = _load_delivery_bulk(s, [iid], td) if iid else {}
                m15 = _load_intraday_15m_bulk(s, [iid], td) if iid else {}
                p4 = _load_phase4_research_bulk(s, [iid], td) if iid else {
                    "source_items": {}, "event_clusters": {}, "calendar": {}, "deals": {}, "fno": {}, "participant_context": []
                }
                feat = json.loads(rec.features_json or "{}")
                sb_obj = json.loads(rec.score_breakdown_json or "{}")
                mkt_rep = json.loads(scan_run.market_report_json or "{}")
                src_h = json.loads(scan_run.source_health_json or "{}")
                intel_v2 = build_complete_stock_intelligence(
                    member={
                        "symbol": rec.symbol,
                        "company_name": rec.company_name,
                        "isin": instr.isin if instr else None,
                        "series": instr.series if instr else "EQ",
                        "security_type": instr.security_type if instr else "MAINBOARD_EQUITY",
                        "memberships": json.loads(rec.index_memberships_json or "[]"),
                        "industry": rec.industry,
                    },
                    bars=s_bars.get(iid, []),
                    delivery_records=delivs.get(iid, []),
                    intraday_bars=m15.get(iid, []),
                    nifty_bars=idx_bars.get("NIFTY_50", []),
                    features=feat,
                    benchmark_mapping={
                        "primary_benchmark_id": rec.primary_benchmark_id,
                        "benchmark_type": rec.benchmark_type,
                    },
                    market_report=mkt_rep,
                    score_breakdown=sb_obj,
                    rules=[
                        {
                            "rule_id": rr.rule_id,
                            "category": rr.category,
                            "severity": rr.severity,
                            "passed": rr.passed,
                            "observed_value": rr.observed_value,
                            "threshold": rr.threshold_value,
                            "unit": rr.unit,
                            "message": rr.message,
                            "reconsider_when": rr.reconsider_when,
                        }
                        for rr in rules
                    ],
                    state=rec.state,
                    decision_summary=rec.decision_summary,
                    trade_date=td,
                    source_items=p4["source_items"].get(iid, []),
                    event_clusters=p4["event_clusters"].get(iid, []),
                    calendar_events=p4["calendar"].get(iid, []),
                    legacy_events=(insight_rep.get("news_and_corporate_catalysts") or {}).get("events") or [],
                    deals=p4["deals"].get(iid, []) or (insight_rep.get("fno_and_institutional_context") or {}).get("bulk_block_deals") or [],
                    derivatives=p4["fno"].get(iid) or insight_rep.get("fno_and_institutional_context"),
                    participant_context=p4["participant_context"],
                    trade_plan_preview=insight_rep.get("risk_plan_and_entry") if plan else None,
                    verified_corp_feeds=src_h.get("verified_corporate_feeds") or [],
                    missing_corp_feeds=src_h.get("missing_corporate_feeds") or [],
                    feed_run_ids=src_h.get("corporate_feed_run_ids") or {},
                )
                insight_rep.update(intel_v2)
                insight_rep.setdefault("data_lineage_and_versions", {})["stock_intelligence_version"] = STOCK_INTELLIGENCE_VERSION

            # Always ensure 2-week (10 NSE business days) price/volume/delivery/event-linked activity & insight is populated
            if scan_run is not None and rec.instrument_id and (
                "two_week_activity" not in insight_rep
                or not (insight_rep.get("two_week_activity") or {}).get("rows")
            ):
                from app.pattern_event_intel.models import StockEventRecord
                from app.services.nse_swing.stock_intelligence import build_two_week_activity

                td_2w = scan_run.trade_date
                bars_dicts_2w = [
                    {
                        "trade_date": b.trade_date,
                        "open": float(b.adjusted_open or b.open),
                        "high": float(b.adjusted_high or b.high),
                        "low": float(b.adjusted_low or b.low),
                        "close": float(b.adjusted_close or b.close),
                        "volume": int(b.volume or 0),
                        "turnover": float(b.turnover) if b.turnover is not None else None,
                    }
                    for b in bars
                ]
                delivs_2w = _load_delivery_bulk(s, [rec.instrument_id], td_2w).get(rec.instrument_id, [])
                nifty_2w = _load_index_bars(s, td_2w).get("NIFTY_50", [])
                min_win_d = bars[max(0, len(bars) - 12)].trade_date if bars else td_2w
                ev_2w_rows = s.scalars(
                    select(StockEventRecord).where(
                        StockEventRecord.symbol == rec.symbol.upper(),
                        StockEventRecord.reaction_session_date >= min_win_d,
                        StockEventRecord.reaction_session_date <= td_2w,
                    )
                ).all()
                ev_2w_dicts = [
                    {
                        "reaction_session_date": e.reaction_session_date.isoformat(),
                        "announcement_date": e.announcement_date.isoformat(),
                        "canonical_event_key": e.canonical_event_key,
                        "source_event_group": e.source_event_group,
                        "headline": e.headline,
                    }
                    for e in ev_2w_rows
                ]
                insight_rep["two_week_activity"] = build_two_week_activity(
                    bars=bars_dicts_2w,
                    delivery_records=delivs_2w,
                    nifty_bars=nifty_2w,
                    benchmark_5d_return=None,
                    trade_date=td_2w,
                    events_in_window=ev_2w_dicts,
                    window_sessions=10,
                )
        hdr = insight_rep.setdefault("header_and_decision", {})
        hdr.setdefault("run_id", run_id)
        if scan_run is not None:
            hdr.setdefault("trade_date", scan_run.trade_date.isoformat())
            hdr.setdefault("market_regime", scan_run.market_regime)
        if instr is not None:
            hdr.setdefault("isin", instr.isin)
            hdr.setdefault("series", instr.series)
            hdr.setdefault("security_type", instr.security_type or "MAINBOARD_EQUITY")
            hdr.setdefault("provider_instrument_key", instr.provider_instrument_key)
            hdr.setdefault("instrument_status", instr.instrument_status)
        src_health = json.loads(scan_run.source_health_json or "{}") if scan_run else {}
        lineage = insight_rep.setdefault("data_lineage_and_versions", {})
        lineage.setdefault("run_id", run_id)
        lineage.setdefault("trade_date", scan_run.trade_date.isoformat() if scan_run else hdr.get("as_of_date"))
        lineage.setdefault("evidence_lineage", src_health.get("evidence_lineage") or {})

        return {
            "run_id": run_id,
            "trade_date": scan_run.trade_date.isoformat() if scan_run else hdr.get("as_of_date"),
            "market_regime": scan_run.market_regime if scan_run else None,
            "symbol": rec.symbol,
            "instrument_id": rec.instrument_id,
            "isin": instr.isin if instr else hdr.get("isin"),
            "series": instr.series if instr else hdr.get("series"),
            "security_type": instr.security_type if instr else hdr.get("security_type"),
            "state": rec.state,
            "score": rec.score,
            "rank": rec.rank,
            "score_breakdown": json.loads(rec.score_breakdown_json or "{}"),
            "insight_report": insight_rep,
            "rules": [
                {
                    "rule_id": rr.rule_id,
                    "category": rr.category,
                    "severity": rr.severity,
                    "passed": rr.passed,
                    "observed_value": rr.observed_value,
                    "threshold_value": rr.threshold_value,
                    "unit": rr.unit,
                    "message": rr.message,
                    "source_refs": json.loads(rr.source_refs_json or "[]"),
                    "reconsider_when": rr.reconsider_when,
                }
                for rr in rules
            ],
            "trade_plan": {
                "plan_id": plan.id,
                "plan_state": plan.plan_state,
                "breakout_type": plan.breakout_type,
                "breakout_level": plan.breakout_level,
                "entry_trigger": plan.entry_trigger,
                "planned_entry": plan.planned_entry,
                "stop_price": plan.stop_price,
                "stop_source": plan.stop_source,
                "stop_distance_pct": plan.stop_distance_pct,
                "target_1": plan.target_1,
                "target_2": plan.target_2,
                "planned_qty": plan.planned_qty,
                "risk_budget": plan.risk_budget,
                "estimated_costs": plan.estimated_costs,
                "gross_r": plan.gross_r,
                "realistic_r": plan.realistic_r,
                "capital_used": plan.capital_used,
                "cash_remaining": plan.cash_remaining,
                "max_hold_date": plan.max_hold_date.isoformat(),
                "expires_at": plan.expires_at.isoformat(),
                "invalidation_conditions": json.loads(plan.invalidation_json or "[]"),
            } if plan else None,
            "daily_candles": [
                {
                    "time": b.trade_date.isoformat(),
                    "open": float(b.adjusted_open or b.open),
                    "high": float(b.adjusted_high or b.high),
                    "low": float(b.adjusted_low or b.low),
                    "close": float(b.adjusted_close or b.close),
                    "volume": int(b.volume),
                }
                for b in bars
            ],
        }

    return nse_swing_cache.build_http_response(
        request,
        "stock_insight_immutable",
        {
            "ep": "stock_detail",
            "run_id": run_id,
            "symbol": sym_u,
            "intel_version": STOCK_INTELLIGENCE_VERSION,
        },
        _load,
        tags=[f"scan:{run_id}"],
    )


@router.get("/scans/{run_id}/rejections")
def api_rejection_ledger(
    request: Request,
    run_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    rule_id: str | None = Query(None),
    state: str | None = Query(None),
    search: str | None = Query(None),
) -> Response:
    """Dedicated Rejection & Exclusion Audit Ledger showing strictly excluded securities."""
    def _load() -> dict[str, Any]:
        excluded_states = ["REJECTED", "BLOCKED", "DATA_INCOMPLETE", "NO_SETUP"]
        with SessionLocal() as s:
            all_scan_rows = s.scalars(
                select(NseSwingStockResult)
                .options(
                    defer(NseSwingStockResult.insight_report_json),
                    defer(NseSwingStockResult.features_json),
                    defer(NseSwingStockResult.score_breakdown_json),
                )
                .where(NseSwingStockResult.run_id == run_id)
                .order_by(desc(NseSwingStockResult.score))
            ).all()
            rr_rows = s.scalars(
                select(NseSwingRuleResult).where(
                    NseSwingRuleResult.run_id == run_id,
                    NseSwingRuleResult.passed.is_(False),
                )
            ).all()

        full_state_counts: dict[str, int] = {}
        for r in all_scan_rows:
            full_state_counts[r.state] = full_state_counts.get(r.state, 0) + 1
        res_rows = [r for r in all_scan_rows if r.state in excluded_states]

        by_iid: dict[str, list[dict[str, Any]]] = {}
        rule_freq: dict[str, int] = {}
        excluded_iids = {r.instrument_id for r in res_rows}
        for rr in rr_rows:
            if rr.instrument_id in excluded_iids:
                rule_freq[rr.rule_id] = rule_freq.get(rr.rule_id, 0) + 1
            by_iid.setdefault(rr.instrument_id, []).append({
                "rule_id": rr.rule_id,
                "category": rr.category,
                "severity": rr.severity,
                "observed_value": rr.observed_value,
                "threshold_value": rr.threshold_value,
                "unit": rr.unit,
                "message": rr.message,
                "source_refs": json.loads(rr.source_refs_json or "[]"),
                "reconsider_when": rr.reconsider_when,
            })

        state_breakdown: dict[str, int] = {}
        items: list[dict[str, Any]] = []
        for r in res_rows:
            state_breakdown[r.state] = state_breakdown.get(r.state, 0) + 1
            reasons = by_iid.get(r.instrument_id, [])
            if state and r.state != state:
                continue
            if rule_id and not any(x["rule_id"] == rule_id for x in reasons):
                continue
            if search:
                q_s = search.strip().upper()
                if q_s and q_s not in (r.symbol or "").upper() and q_s not in (r.company_name or "").upper():
                    continue
            items.append({
                "symbol": r.symbol,
                "company_name": r.company_name,
                "index_memberships": json.loads(r.index_memberships_json or "[]"),
                "state": r.state,
                "score": r.score,
                "data_coverage_pct": r.data_coverage_pct,
                "decision_summary": r.decision_summary,
                "reasons": reasons,
            })

        total = len(items)
        start = (page - 1) * page_size
        excluded_failed_rules = sum(len(it["reasons"]) for it in items)
        return {
            "run_id": run_id,
            "total": total,
            "universe_total_stocks": len(all_scan_rows),
            "unique_excluded_stocks": len(res_rows),
            "unique_rejected_stocks": state_breakdown.get("REJECTED", 0),
            "unique_blocked_stocks": state_breakdown.get("BLOCKED", 0),
            "unique_data_incomplete_stocks": state_breakdown.get("DATA_INCOMPLETE", 0),
            "unique_no_setup_stocks": state_breakdown.get("NO_SETUP", 0),
            "provisional_pending_research_count": full_state_counts.get("PROVISIONAL_CANDIDATE", 0),
            "watchlist_count": full_state_counts.get("WATCHLIST", 0) + full_state_counts.get("PRE_BREAKOUT_WATCHLIST", 0),
            "cleared_candidate_count": full_state_counts.get("TRADE_CANDIDATE", 0) + full_state_counts.get("ENTRY_READY", 0),
            "state_breakdown": state_breakdown,
            "full_universe_state_counts": full_state_counts,
            "total_failed_rule_evaluations": excluded_failed_rules,
            "universe_failed_rule_evaluations": len(rr_rows),
            "page": page,
            "page_size": page_size,
            "rule_frequency": dict(sorted(rule_freq.items(), key=lambda x: x[1], reverse=True)),
            "items": items[start : start + page_size],
        }

    return nse_swing_cache.build_http_response(
        request,
        "rejections_page",
        {
            "ep": "rejections",
            "run_id": run_id,
            "page": page,
            "page_size": page_size,
            "rule_id": rule_id,
            "state": state,
            "search": search,
        },
        _load,
        tags=[f"scan:{run_id}", f"rejections:{run_id}"],
    )


@router.get("/scans/{run_id}/rejection-funnel")
def api_rejection_funnel(request: Request, run_id: str) -> Response:
    """15-bucket failure breakdown, 11-stage waterfall, pairwise intersections, and near-miss diagnostics."""
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            try:
                return compute_rejection_funnel(s, run_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    return nse_swing_cache.build_http_response(
        request,
        "rejection_funnel_historical",
        {"ep": "rejection_funnel", "run_id": run_id},
        _load,
        tags=[f"scan:{run_id}", f"rejections:{run_id}"],
    )


@router.post("/scans/{run_id}/sensitivity-audit")
def api_sensitivity_audit(run_id: str) -> dict[str, Any]:
    """Non-destructive counterfactual gate-threshold diagnostic (production config & holdout untouched)."""
    with SessionLocal() as s:
        try:
            return run_threshold_sensitivity_diagnostic(s, run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/scans/{run_id}/export.csv")
def api_export_scan_csv(run_id: str, rejections_only: bool = Query(False)) -> Response:
    """CSV export for full scan ledger or rejection audit ledger."""
    with SessionLocal() as s:
        q = select(NseSwingStockResult).where(NseSwingStockResult.run_id == run_id)
        if rejections_only:
            q = q.where(NseSwingStockResult.state.in_(["REJECTED", "BLOCKED", "DATA_INCOMPLETE"]))
        rows = s.scalars(q.order_by(desc(NseSwingStockResult.score))).all()
        rr_rows = s.scalars(
            select(NseSwingRuleResult).where(NseSwingRuleResult.run_id == run_id, NseSwingRuleResult.passed.is_(False))
        ).all()
    reasons_by_iid: dict[str, list[str]] = {}
    for rr in rr_rows:
        reasons_by_iid.setdefault(rr.instrument_id, []).append(f"{rr.rule_id}: {rr.message}")

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "rank", "symbol", "company_name", "index_memberships", "primary_benchmark", "benchmark_type",
        "state", "score", "score_band", "last_close", "return_1d_pct", "return_5d_pct",
        "rs_vs_nifty_5d_pct", "rs_vs_benchmark_5d_pct", "volume_ratio_20d", "delivery_ratio_20d",
        "breakout_type", "data_coverage_pct", "failed_rules", "decision_summary",
    ])
    for r in rows:
        w.writerow([
            r.rank or "", r.symbol, r.company_name, "|".join(json.loads(r.index_memberships_json or "[]")),
            r.primary_benchmark_id or "", r.benchmark_type, r.state, r.score, r.score_band,
            r.last_close or "", r.return_1d_pct if r.return_1d_pct is not None else "",
            r.return_5d_pct if r.return_5d_pct is not None else "",
            r.rs_vs_nifty_5d_pct if r.rs_vs_nifty_5d_pct is not None else "",
            r.rs_vs_benchmark_5d_pct if r.rs_vs_benchmark_5d_pct is not None else "",
            r.volume_ratio_20d if r.volume_ratio_20d is not None else "",
            r.delivery_ratio_20d if r.delivery_ratio_20d is not None else "",
            r.breakout_type or "", r.data_coverage_pct,
            " ; ".join(reasons_by_iid.get(r.instrument_id, [])), r.decision_summary,
        ])
    fname = f"nse_swing_{'rejections' if rejections_only else 'ledger'}_{run_id[:8]}.csv"
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# =============================================================================
# 3. Trade Plans & Paper Trading Journal (PAPER ONLY — ZERO LIVE ORDERS)
# =============================================================================


@router.get("/plans")
def api_list_trade_plans(
    request: Request,
    run_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            eff_run_id = run_id
            if not eff_run_id:
                latest_run = s.scalar(select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).limit(1))
                eff_run_id = latest_run.id if latest_run else None
            if not eff_run_id:
                return {"execution_mode": "PAPER_ONLY_NO_LIVE_ORDERS", "run_id": None, "count": 0, "items": []}
            q = select(NseSwingTradePlan).where(NseSwingTradePlan.run_id == eff_run_id)
            rows = s.scalars(q.order_by(desc(NseSwingTradePlan.created_at)).limit(limit)).all()
            items = [
                {
                    "plan_id": p.id,
                    "run_id": p.run_id,
                    "symbol": p.symbol,
                    "plan_state": p.plan_state,
                    "breakout_type": p.breakout_type,
                    "breakout_level": p.breakout_level,
                    "entry_trigger": p.entry_trigger,
                    "planned_entry": p.planned_entry,
                    "stop_price": p.stop_price,
                    "stop_source": p.stop_source,
                    "stop_distance_pct": p.stop_distance_pct,
                    "target_1": p.target_1,
                    "target_2": p.target_2,
                    "next_overhead_ref": p.next_overhead_ref,
                    "planned_qty": p.planned_qty,
                    "reference_capital": p.reference_capital,
                    "risk_budget": p.risk_budget,
                    "estimated_costs": p.estimated_costs,
                    "gross_r": p.gross_r,
                    "realistic_r": p.realistic_r,
                    "capital_used": p.capital_used,
                    "cash_remaining": p.cash_remaining,
                    "max_hold_date": p.max_hold_date.isoformat(),
                    "expires_at": p.expires_at.isoformat(),
                    "invalidation_conditions": json.loads(p.invalidation_json or "[]"),
                }
                for p in rows
            ]
        return {"execution_mode": "PAPER_ONLY_NO_LIVE_ORDERS", "count": len(items), "items": items}

    return nse_swing_cache.build_http_response(
        request,
        "paper_plans",
        {"ep": "plans", "run_id": run_id or "latest", "limit": limit},
        _load,
        tags=["paper_trading", "latest_scan"],
    )


@router.get("/paper/trades", operation_id="nse_swing_list_paper_trades")
@router.get("/paper-trades", operation_id="nse_swing_list_paper_trades_legacy")
def api_list_paper_trades(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            rows = s.scalars(select(NseSwingPaperTrade).order_by(desc(NseSwingPaperTrade.entry_time)).limit(200)).all()
        items = [_serialize_paper_trade(r) for r in rows]
        open_items = [x for x in items if x["status"] == "OPEN"]
        closed_items = [x for x in items if x["status"] == "CLOSED"]
        return {
            "execution_mode": "PAPER_ONLY_NO_LIVE_ORDERS",
            "open_count": len(open_items),
            "max_concurrent_positions": 3,
            "open_risk_inr": round(sum(x["risk_budget"] for x in open_items), 2),
            "realized_net_pnl_inr": round(sum(x["net_pnl"] for x in closed_items), 2),
            "items": items,
        }

    return nse_swing_cache.build_http_response(
        request, "paper_portfolio", {"ep": "paper_trades"}, _load, tags=["paper_trading"]
    )


@router.post("/paper/enter")
def api_enter_paper_trade(payload: PaperEntryIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            res = record_paper_entry(
                s,
                payload.plan_id,
                observed_fill_price=payload.observed_fill_price,
                slippage_bps=payload.slippage_bps,
            )
            nse_swing_cache.invalidate_paper_trading()
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/paper/trades/{paper_trade_id}/close")
def api_close_paper_trade(paper_trade_id: str, payload: PaperExitIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            res = close_paper_trade(
                s,
                paper_trade_id,
                exit_price=payload.exit_price,
                exit_reason=payload.exit_reason,
            )
            nse_swing_cache.invalidate_paper_trading()
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


# =============================================================================
# 4. Backtesting & Calibration Endpoints
# =============================================================================


@router.post("/backtests/run")
def api_run_backtest(payload: BacktestRunIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            res = run_historical_parity_backtest(
                s,
                start_date=payload.start_date,
                end_date=payload.end_date,
                initial_capital=payload.initial_capital,
                risk_per_trade_pct=payload.risk_per_trade_pct,
                exit_target_mode=payload.exit_target_mode,
                slippage_bps=payload.slippage_bps,
                persist=True,
            )
            nse_swing_cache.invalidate_backtests()
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/backtests")
def api_list_backtests(request: Request, limit: int = Query(20, ge=1, le=100)) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            rows = s.scalars(select(NseSwingBacktestRun).order_by(desc(NseSwingBacktestRun.created_at)).limit(limit)).all()
        items = []
        for r in rows:
            rep: dict[str, Any] = {}
            try:
                rep = json.loads(r.report_json or "{}")
            except Exception:
                rep = {}
            items.append({
                "backtest_id": r.id,
                "strategy_id": r.strategy_id,
                "strategy_version": r.strategy_version,
                "config_hash": r.config_hash,
                "start_date": r.start_date.isoformat(),
                "end_date": r.end_date.isoformat(),
                "initial_capital": r.initial_capital,
                "ending_capital": r.ending_capital,
                "total_signals": r.total_signals,
                "total_trades": r.total_trades,
                "win_rate_pct": r.win_rate_pct,
                "expectancy_r": r.expectancy_r,
                "profit_factor": r.profit_factor,
                "max_drawdown_pct": r.max_drawdown_pct,
                "gross_pnl": r.gross_pnl,
                "total_costs": rep.get("total_costs"),
                "net_pnl": r.net_pnl,
                "conversion_pct": round((r.total_trades / float(r.total_signals)) * 100.0, 2) if r.total_signals else 0.0,
                "target_model_version": rep.get("target_model_version", "V1_LEGACY"),
                "execution_granularity": rep.get("execution_granularity", "DAILY_PROXY"),
                "sample_size_warning": rep.get("sample_size_warning"),
                "data_source_label": r.data_source_label,
                "created_at": r.created_at.isoformat(),
            })
        return {"count": len(items), "items": items}

    return nse_swing_cache.build_http_response(
        request, "backtests_list", {"ep": "backtests", "limit": limit}, _load, tags=["backtests_list"]
    )


@router.get("/backtests/{backtest_id}")
def api_get_backtest(request: Request, backtest_id: str) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            rec = s.get(NseSwingBacktestRun, backtest_id)
            if rec is None:
                raise HTTPException(status_code=404, detail=f"Backtest {backtest_id} not found")
            return json.loads(rec.report_json or "{}")

    return nse_swing_cache.build_http_response(
        request,
        "backtest_immutable",
        {"ep": "backtest_detail", "backtest_id": backtest_id},
        _load,
        tags=[f"backtest:{backtest_id}"],
    )


# =============================================================================
# 5. My Swing Workspace (Watchlist, Paper/Manual External Portfolio & Alerts)
# =============================================================================


class WatchlistCreateIn(BaseModel):
    symbol: str
    scan_run_id: str | None = None
    research_run_id: str | None = None
    intended_entry_trigger: float | None = Field(default=None, gt=0)
    invalidation_level: float | None = Field(default=None, gt=0)
    priority: str = Field(default="MEDIUM")
    status: str = Field(default="WATCHING")
    user_notes: str = Field(default="")


class WatchlistPatchIn(BaseModel):
    status: str | None = None
    priority: str | None = None
    user_notes: str | None = None
    intended_entry_trigger: float | None = Field(default=None, gt=0)
    invalidation_level: float | None = Field(default=None, gt=0)


class PortfolioHoldingCreateIn(BaseModel):
    symbol: str
    holding_type: str = Field(default="MANUALLY_RECORDED_EXTERNAL_HOLDING")
    entry_price: float = Field(..., gt=0)
    initial_qty: int = Field(..., ge=1)
    structural_stop: float = Field(..., gt=0)
    target_1: float = Field(..., gt=0)
    target_2: float = Field(..., gt=0)
    entry_date: date | None = None
    entry_charges_inr: float | None = Field(default=None, ge=0)
    breakout_type: str | None = None
    breakout_level: float | None = None
    strategy_thesis: str | None = None
    scan_run_id: str | None = None
    notes: str = Field(default="")


class PromoteWatchlistIn(BaseModel):
    holding_type: str = Field(default="MANUALLY_RECORDED_EXTERNAL_HOLDING")
    entry_price: float = Field(..., gt=0)
    initial_qty: int = Field(..., ge=1)
    structural_stop: float = Field(..., gt=0)
    target_1: float = Field(..., gt=0)
    target_2: float = Field(..., gt=0)
    entry_date: date | None = None
    entry_charges_inr: float | None = Field(default=None, ge=0)
    notes: str = Field(default="")


class PortfolioPartialExitIn(BaseModel):
    exit_qty: int = Field(..., ge=1)
    exit_price: float = Field(..., gt=0)
    exit_date: date | None = None
    exit_charges_inr: float | None = Field(default=None, ge=0)
    reason: str = Field(default="MANUAL_PARTIAL_EXIT")


class PortfolioAddIn(BaseModel):
    add_qty: int = Field(..., ge=1)
    add_price: float = Field(..., gt=0)
    add_date: date | None = None
    charges_inr: float | None = Field(default=None, ge=0)
    reason: str = Field(default="SCALE_IN_WINNER")


class PortfolioStopUpdateIn(BaseModel):
    new_stop: float = Field(..., gt=0)
    reason: str = Field(default="TRAIL_STOP")


class WorkspaceAlertsEvaluateIn(BaseModel):
    allow_live_quotes: bool = True
    price_overrides: dict[str, float] | None = None
    as_of_date: date | None = None


@router.get("/workspace/watchlist")
def api_ws_list_watchlist(
    request: Request,
    status: str | None = Query(None),
    priority: str | None = Query(None),
    search: str | None = Query(None),
    allow_live_quotes: bool = Query(False),
) -> Response:
    user_scope = resolve_user_scope(request)

    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            return list_watchlist(s, status=status, priority=priority, search=search, allow_live_quotes=allow_live_quotes)

    return nse_swing_cache.build_http_response(
        request,
        "workspace_watchlist",
        {"ep": "ws_watchlist", "status": status, "priority": priority, "search": search, "live": allow_live_quotes},
        _load,
        tags=[f"user:{user_scope}:watchlist"],
        user_scope=user_scope,
        bypass=allow_live_quotes,
    )


@router.post("/workspace/watchlist")
def api_ws_add_watchlist(request: Request, payload: WatchlistCreateIn) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = add_to_watchlist(s, payload.model_dump())
            nse_swing_cache.invalidate_watchlist(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/workspace/watchlist/{item_id}")
def api_ws_patch_watchlist(request: Request, item_id: str, payload: WatchlistPatchIn) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = update_watchlist_item(s, item_id, payload.model_dump(exclude_unset=True))
            nse_swing_cache.invalidate_watchlist(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/workspace/watchlist/{item_id}")
def api_ws_delete_watchlist(request: Request, item_id: str) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = delete_watchlist_item(s, item_id)
            nse_swing_cache.invalidate_watchlist(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workspace/watchlist/{item_id}/promote")
def api_ws_promote_watchlist(request: Request, item_id: str, payload: PromoteWatchlistIn) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = promote_watchlist_to_portfolio(s, item_id, payload.model_dump())
            nse_swing_cache.invalidate_watchlist(user_scope)
            nse_swing_cache.invalidate_portfolio(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/workspace/portfolio")
def api_ws_get_portfolio(
    request: Request,
    allow_live_quotes: bool = Query(False),
    symbol: str | None = Query(None),
    as_of_date: date | None = Query(None),
) -> Response:
    user_scope = resolve_user_scope(request)

    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            return get_portfolio_intelligence(s, allow_live_quotes=allow_live_quotes, symbol_filter=symbol, as_of_date=as_of_date)

    # Strictly bypass cache whenever live intraday quotes are requested!
    return nse_swing_cache.build_http_response(
        request,
        "live_stop_monitor" if allow_live_quotes else "workspace_portfolio",
        {"ep": "ws_portfolio", "symbol": symbol, "as_of": as_of_date.isoformat() if as_of_date else None, "live": allow_live_quotes},
        _load,
        tags=[f"user:{user_scope}:portfolio"],
        user_scope=user_scope,
        bypass=allow_live_quotes,
    )


@router.get("/workspace/stop-monitor")
def api_ws_live_stop_monitor(
    request: Request,
    allow_live_quotes: bool = Query(True),
    persist_breach_alerts: bool = Query(True),
) -> Response:
    """Dedicated Part G Near-Real-Time Stop-Loss Position Monitor — STRICTLY NEVER CACHED (no-store / BYPASS)."""
    user_scope = resolve_user_scope(request)

    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            return get_live_stop_monitor_snapshot(
                s,
                allow_live_quotes=allow_live_quotes,
                persist_breach_alerts=persist_breach_alerts,
            )

    return nse_swing_cache.build_http_response(
        request,
        "live_stop_monitor",
        {"ep": "ws_stop_monitor", "live": allow_live_quotes},
        _load,
        user_scope=user_scope,
        bypass=True,
    )


@router.post("/workspace/portfolio/holdings")
def api_ws_create_holding(request: Request, payload: PortfolioHoldingCreateIn) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = create_portfolio_holding(s, payload.model_dump())
            nse_swing_cache.invalidate_portfolio(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/workspace/portfolio/holdings/{holding_id}/partial-exit")
def api_ws_partial_exit(request: Request, holding_id: str, payload: PortfolioPartialExitIn) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = record_partial_exit(s, holding_id, payload.model_dump())
            nse_swing_cache.invalidate_portfolio(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/workspace/portfolio/holdings/{holding_id}/add")
def api_ws_add_to_holding(request: Request, holding_id: str, payload: PortfolioAddIn) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = add_to_holding(s, holding_id, payload.model_dump())
            nse_swing_cache.invalidate_portfolio(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/workspace/portfolio/holdings/{holding_id}/stop")
def api_ws_update_stop(request: Request, holding_id: str, payload: PortfolioStopUpdateIn) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = update_holding_stop(s, holding_id, payload.new_stop, payload.reason)
            nse_swing_cache.invalidate_portfolio(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/workspace/portfolio/holdings/{holding_id}")
def api_ws_delete_holding(request: Request, holding_id: str) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = delete_portfolio_holding(s, holding_id)
            nse_swing_cache.invalidate_portfolio(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/workspace/alerts")
def api_ws_list_alerts(request: Request, status: str | None = Query(None)) -> Response:
    user_scope = resolve_user_scope(request)

    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            return list_workspace_alerts(s, status=status)

    return nse_swing_cache.build_http_response(
        request,
        "workspace_alerts",
        {"ep": "ws_alerts", "status": status},
        _load,
        tags=[f"user:{user_scope}:alerts"],
        user_scope=user_scope,
    )


@router.post("/workspace/alerts/evaluate")
def api_ws_evaluate_alerts(request: Request, payload: WorkspaceAlertsEvaluateIn) -> Response:
    """Strictly un-cached stop-loss & alert evaluation; immediately invalidates user alerts cache on new breaches."""
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        res = evaluate_workspace_alerts(
            s,
            allow_live_quotes=payload.allow_live_quotes,
            price_overrides=payload.price_overrides,
            as_of_date=payload.as_of_date,
        )
    nse_swing_cache.invalidate_alerts(user_scope)
    return Response(
        content=json.dumps(res, default=str),
        media_type="application/json",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "X-Cache": "BYPASS"},
    )


@router.post("/workspace/alerts/{alert_id}/acknowledge")
def api_ws_ack_alert(request: Request, alert_id: str) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = update_alert_status(s, alert_id, "ACKNOWLEDGED")
            nse_swing_cache.invalidate_alerts(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workspace/alerts/{alert_id}/resolve")
def api_ws_resolve_alert(request: Request, alert_id: str) -> dict[str, Any]:
    user_scope = resolve_user_scope(request)
    with SessionLocal() as s:
        try:
            res = update_alert_status(s, alert_id, "RESOLVED")
            nse_swing_cache.invalidate_alerts(user_scope)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/workspace/daily-action-plan")
def api_ws_daily_action_plan(request: Request, allow_live_quotes: bool = Query(False)) -> Response:
    user_scope = resolve_user_scope(request)

    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            return build_daily_action_plan(s, allow_live_quotes=allow_live_quotes)

    return nse_swing_cache.build_http_response(
        request,
        "live_stop_monitor" if allow_live_quotes else "workspace_action_plan",
        {"ep": "ws_daily_action_plan", "live": allow_live_quotes},
        _load,
        tags=[f"user:{user_scope}:action_plan", "workspace_action_plan_all"],
        user_scope=user_scope,
        bypass=allow_live_quotes,
    )
