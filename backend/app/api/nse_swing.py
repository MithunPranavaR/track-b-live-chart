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

from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from app import config
from app.services.nse_swing.adapters import UpstoxMarketDataAdapter
from app.services.nse_swing.backtester import run_historical_parity_backtest
from app.services.nse_swing.calendar_service import IST, REGULAR_CLOSE_IST, default_calendar
from app.services.nse_swing.config_loader import load_swing_config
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
from app.services.nse_swing.universe_service import get_active_universe_members, get_universe_summary
from app.services.nse_swing.workspace_service import (
    add_to_holding,
    add_to_watchlist,
    build_daily_action_plan,
    create_portfolio_holding,
    delete_portfolio_holding,
    delete_watchlist_item,
    evaluate_workspace_alerts,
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


class PaperEntryIn(BaseModel):
    plan_id: str
    observed_fill_price: float | None = Field(default=None, gt=0)
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


class PaperExitIn(BaseModel):
    exit_price: float = Field(..., gt=0)
    exit_reason: str = Field(default="MANUAL_PAPER_EXIT")


class BacktestRunIn(BaseModel):
    start_date: date = Field(default=date(2026, 7, 1))
    end_date: date = Field(default=date(2026, 11, 27))
    initial_capital: float = Field(default=300_000.0, ge=100_000.0, le=500_000.0)
    risk_per_trade_pct: float = Field(default=0.35, ge=0.05, le=0.50)
    exit_target_mode: str = Field(default="target_1", pattern="^(target_1|target_2)$")
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


# =============================================================================
# 1. Config & Phase 1 Universe / Ingestion Endpoints
# =============================================================================


@router.get("/config")
def get_engine_config() -> dict[str, Any]:
    """Return validated strategy configuration, fixed 100-pt weights, scope locks & config hash."""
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


@router.get("/universe/summary")
def api_universe_summary() -> dict[str, Any]:
    with SessionLocal() as s:
        summary = get_universe_summary(s)
        completeness = get_history_completeness_summary(s, min_sessions=config.INGESTION_MINIMUM_HISTORY_SESSIONS)
    return {
        **summary,
        "history_completeness": completeness,
        "session_freshness": completeness.get("session_freshness"),
    }


@router.get("/universe/indices")
def api_universe_indices() -> dict[str, Any]:
    with SessionLocal() as s:
        summary = get_universe_summary(s)
    return {"configured_index_count": summary["configured_index_count"], "indices": summary["indices"]}


@router.get("/universe/stocks")
def api_universe_stocks(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    index_code: str | None = Query(None),
    search: str | None = Query(None),
    unresolved_only: bool = Query(False),
) -> dict[str, Any]:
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


@router.get("/ingestion/health")
def api_ingestion_health() -> dict[str, Any]:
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


@router.get("/ingestion/runs")
def api_list_ingestion_runs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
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
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    severity: str | None = Query(None),
    quality_code: str | None = Query(None),
    lifecycle_status: str | None = Query(None),
    include_historical: bool = Query(True),
) -> dict[str, Any]:
    with SessionLocal() as s:
        # Compute full lifecycle summary counts across all persisted DQ audit events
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


# =============================================================================
# 2. Daily Scan Runs, All-Stock Scan Ledger, Stock Insight Detail & Rejection Ledger
# =============================================================================


@router.post("/scans/run")
def api_trigger_daily_scan(
    payload: ScanTriggerRequestIn,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_admin_auth(x_admin_token)
    with SessionLocal() as s:
        latest_bar = s.scalar(select(func.max(NseSwingDailyStockBar.trade_date)))
    target_d = payload.trade_date or latest_bar or default_calendar.get_latest_completed_trading_day()
    orch = ScanOrchestrator(session_factory=SessionLocal)
    if payload.sync_execute:
        run = orch.create_scan_run(target_d)
        return orch.execute_scan(
            run.id,
            reference_capital=payload.reference_capital,
            risk_per_trade_pct=payload.risk_per_trade_pct,
        )
    return orch.submit_background_scan(
        target_d,
        reference_capital=payload.reference_capital,
        risk_per_trade_pct=payload.risk_per_trade_pct,
    )


@router.get("/scans")
def api_list_scans(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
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


@router.get("/scans/latest")
def api_latest_scan() -> dict[str, Any]:
    with SessionLocal() as s:
        latest = s.scalar(select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).limit(1))
        if latest is None:
            return {"has_scan": False, "scan": None, "run_id": None}
        orch = ScanOrchestrator(session_factory=SessionLocal)
        summary = orch.get_scan_summary(latest.id)
        return {"has_scan": True, "run_id": latest.id, "scan": summary, **summary}


@router.get("/scans/{run_id}")
def api_get_scan(run_id: str) -> dict[str, Any]:
    orch = ScanOrchestrator(session_factory=SessionLocal)
    try:
        return orch.get_scan_summary(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/scans/{run_id}/ledger")
@router.get("/scans/{run_id}/stocks")
def api_scan_stock_ledger(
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
) -> dict[str, Any]:
    """Complete paginated all-stock scan ledger including every rejected, blocked & data-incomplete constituent."""
    with SessionLocal() as s:
        rows = s.scalars(
            select(NseSwingStockResult)
            .where(NseSwingStockResult.run_id == run_id)
            .order_by(desc(NseSwingStockResult.score), NseSwingStockResult.symbol.asc())
        ).all()
        failed_rules_rows = s.scalars(
            select(NseSwingRuleResult).where(
                NseSwingRuleResult.run_id == run_id,
                NseSwingRuleResult.passed.is_(False),
            )
        ).all()

    failed_by_iid: dict[str, list[dict[str, Any]]] = {}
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
        if state and r.state != state:
            continue
        if index_code and index_code not in memberships:
            continue
        if benchmark_id and r.primary_benchmark_id != benchmark_id:
            continue
        if breakout_type and r.breakout_type != breakout_type:
            continue
        if min_score is not None and r.score < min_score:
            continue
        if rule_id and not any(fr["rule_id"] == rule_id for fr in f_rules):
            continue
        if search:
            q = search.strip().upper()
            if q not in r.symbol.upper() and q not in r.company_name.upper():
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


@router.get("/scans/{run_id}/stock/{symbol}")
@router.get("/scans/{run_id}/stocks/{symbol}")
def api_stock_insight_detail(run_id: str, symbol: str) -> dict[str, Any]:
    """Mandatory Section 9 Stock-Specific Insight Report + daily/intraday chart candles (for ANY stock, including rejected!)."""
    sym_u = symbol.strip().upper()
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


@router.get("/scans/{run_id}/rejections")
def api_rejection_ledger(
    run_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    rule_id: str | None = Query(None),
    state: str | None = Query(None),
) -> dict[str, Any]:
    """Dedicated Rejection & Exclusion Audit Ledger showing strictly excluded securities (REJECTED, BLOCKED, DATA_INCOMPLETE, NO_SETUP).

    Strictly separates PROVISIONAL_CANDIDATE and PRE_BREAKOUT_WATCHLIST so Excluded count never equals the full 501-stock ledger
    when provisional or watchlist candidates exist.
    """
    excluded_states = ["REJECTED", "BLOCKED", "DATA_INCOMPLETE", "NO_SETUP"]
    with SessionLocal() as s:
        all_scan_rows = s.scalars(
            select(NseSwingStockResult)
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


@router.get("/scans/{run_id}/rejection-funnel")
def api_rejection_funnel(run_id: str) -> dict[str, Any]:
    """15-bucket failure breakdown, 11-stage waterfall, pairwise intersections, and near-miss diagnostics."""
    with SessionLocal() as s:
        try:
            return compute_rejection_funnel(s, run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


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
def api_list_trade_plans(run_id: str | None = Query(None), limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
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


@router.get("/paper/trades", operation_id="nse_swing_list_paper_trades")
@router.get("/paper-trades", operation_id="nse_swing_list_paper_trades_legacy")
def api_list_paper_trades() -> dict[str, Any]:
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


@router.post("/paper/enter")
def api_enter_paper_trade(payload: PaperEntryIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return record_paper_entry(
                s,
                payload.plan_id,
                observed_fill_price=payload.observed_fill_price,
                slippage_bps=payload.slippage_bps,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/paper/trades/{paper_trade_id}/close")
def api_close_paper_trade(paper_trade_id: str, payload: PaperExitIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return close_paper_trade(
                s,
                paper_trade_id,
                exit_price=payload.exit_price,
                exit_reason=payload.exit_reason,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


# =============================================================================
# 4. Backtesting & Calibration Endpoints
# =============================================================================


@router.post("/backtests/run")
def api_run_backtest(payload: BacktestRunIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return run_historical_parity_backtest(
                s,
                start_date=payload.start_date,
                end_date=payload.end_date,
                initial_capital=payload.initial_capital,
                risk_per_trade_pct=payload.risk_per_trade_pct,
                exit_target_mode=payload.exit_target_mode,
                slippage_bps=payload.slippage_bps,
                persist=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/backtests")
def api_list_backtests(limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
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
    return {
        "count": len(items),
        "items": items,
    }


@router.get("/backtests/{backtest_id}")
def api_get_backtest(backtest_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        rec = s.get(NseSwingBacktestRun, backtest_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Backtest {backtest_id} not found")
        return json.loads(rec.report_json or "{}")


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
    status: str | None = Query(None),
    priority: str | None = Query(None),
    search: str | None = Query(None),
    allow_live_quotes: bool = Query(False),
) -> dict[str, Any]:
    with SessionLocal() as s:
        return list_watchlist(s, status=status, priority=priority, search=search, allow_live_quotes=allow_live_quotes)


@router.post("/workspace/watchlist")
def api_ws_add_watchlist(payload: WatchlistCreateIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return add_to_watchlist(s, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/workspace/watchlist/{item_id}")
def api_ws_patch_watchlist(item_id: str, payload: WatchlistPatchIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return update_watchlist_item(s, item_id, payload.model_dump(exclude_unset=True))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/workspace/watchlist/{item_id}")
def api_ws_delete_watchlist(item_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return delete_watchlist_item(s, item_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workspace/watchlist/{item_id}/promote")
def api_ws_promote_watchlist(item_id: str, payload: PromoteWatchlistIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return promote_watchlist_to_portfolio(s, item_id, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/workspace/portfolio")
def api_ws_get_portfolio(
    allow_live_quotes: bool = Query(False),
    symbol: str | None = Query(None),
    as_of_date: date | None = Query(None),
) -> dict[str, Any]:
    with SessionLocal() as s:
        return get_portfolio_intelligence(s, allow_live_quotes=allow_live_quotes, symbol_filter=symbol, as_of_date=as_of_date)


@router.post("/workspace/portfolio/holdings")
def api_ws_create_holding(payload: PortfolioHoldingCreateIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return create_portfolio_holding(s, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/workspace/portfolio/holdings/{holding_id}/partial-exit")
def api_ws_partial_exit(holding_id: str, payload: PortfolioPartialExitIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return record_partial_exit(s, holding_id, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/workspace/portfolio/holdings/{holding_id}/add")
def api_ws_add_to_holding(holding_id: str, payload: PortfolioAddIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return add_to_holding(s, holding_id, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/workspace/portfolio/holdings/{holding_id}/stop")
def api_ws_update_stop(holding_id: str, payload: PortfolioStopUpdateIn) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return update_holding_stop(s, holding_id, payload.new_stop, payload.reason)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/workspace/portfolio/holdings/{holding_id}")
def api_ws_delete_holding(holding_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return delete_portfolio_holding(s, holding_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/workspace/alerts")
def api_ws_list_alerts(status: str | None = Query(None)) -> dict[str, Any]:
    with SessionLocal() as s:
        return list_workspace_alerts(s, status=status)


@router.post("/workspace/alerts/evaluate")
def api_ws_evaluate_alerts(payload: WorkspaceAlertsEvaluateIn) -> dict[str, Any]:
    with SessionLocal() as s:
        return evaluate_workspace_alerts(
            s,
            allow_live_quotes=payload.allow_live_quotes,
            price_overrides=payload.price_overrides,
            as_of_date=payload.as_of_date,
        )


@router.post("/workspace/alerts/{alert_id}/acknowledge")
def api_ws_ack_alert(alert_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return update_alert_status(s, alert_id, "ACKNOWLEDGED")
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workspace/alerts/{alert_id}/resolve")
def api_ws_resolve_alert(alert_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        try:
            return update_alert_status(s, alert_id, "RESOLVED")
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/workspace/daily-action-plan")
def api_ws_daily_action_plan(allow_live_quotes: bool = Query(False)) -> dict[str, Any]:
    with SessionLocal() as s:
        return build_daily_action_plan(s, allow_live_quotes=allow_live_quotes)
