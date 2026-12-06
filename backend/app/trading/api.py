"""FastAPI Router for Phase 5 Conditional Trade Plans & Paper-Trading Engine (Section 12).

Mounted at `/api/trading`.
STRICT SAFETY INVARIANT:
- PAPER TRADING SIMULATION ONLY — ZERO live broker order submission, modification, cancellation, or fund endpoints!
- All mutating controls (cancel, manual paper close, global pause/resume) require explicit actor + reason + admin auth.
"""
from __future__ import annotations

import json
import secrets
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from app import config
from app.services.nse_swing.cache_service import nse_swing_cache
from app.storage.database import SessionLocal
from app.trading.config import load_phase5_config
from app.trading.contracts import CLOSED_POSITION_STATUSES, OPEN_POSITION_STATUSES
from app.trading.cost_model import resolve_effective_cost_schedule
from app.trading.models import (
    TradingOpeningRange,
    TradingPaperExit,
    TradingPaperFill,
    TradingPaperPosition,
    TradingPlanGateResult,
    TradingPlanSnapshot,
    TradingStateEvent,
    TradingTriggerEvaluation,
)
from app.trading.paper_simulator import close_paper_position_manually
from app.trading.service import Phase5TradingService

router = APIRouter()


def _f(v: Decimal | float | None) -> float | None:
    return float(v) if v is not None else None


def _require_control_auth(x_admin_token: str | None, x_actor: str | None) -> str:
    expected = (config.INGESTION_ADMIN_TOKEN or "").strip()
    if expected:
        if not x_admin_token or not secrets.compare_digest(x_admin_token.strip(), expected):
            raise HTTPException(status_code=403, detail="Authorized X-Admin-Token required for Phase 5 paper control actions.")
    if not (x_actor or "").strip():
        raise HTTPException(status_code=401, detail="Authenticated X-Paper-Actor header required.")
    return x_actor.strip()


def _p5_meta(payload: dict[str, Any]) -> dict[str, Any]:
    cfg = load_phase5_config()
    return {
        "paper_trading_only": True,
        "live_order_execution_enabled": False,
        "broker_order_api_enabled": False,
        "strategy_id": cfg.strategy_id,
        "strategy_version": cfg.version,
        "config_hash": cfg.config_hash,
        **payload,
    }


# =============================================================================
# 1. Conditional Plans Endpoints (Section 12.1)
# =============================================================================


@router.post("/plans/generate")
def api_generate_plans(
    session_date: str = Query(..., description="Source EOD Phase 3/4 scan session date YYYY-MM-DD"),
    target_session_date: str | None = Query(default=None),
    include_ineligible_audit: bool = Query(default=True),
    x_admin_token: str | None = Header(default=None),
    x_paper_actor: str | None = Header(default="SYSTEM"),
) -> dict[str, Any]:
    actor = _require_control_auth(x_admin_token, x_paper_actor)
    svc = Phase5TradingService(session_factory=SessionLocal)
    try:
        res = svc.generate_plans_for_session(
            date.fromisoformat(session_date),
            target_session_date=date.fromisoformat(target_session_date) if target_session_date else None,
            include_ineligible_audit=include_ineligible_audit,
            actor=actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    nse_swing_cache.invalidate_paper_trading()
    return _p5_meta(res)


@router.get("/plans")
def api_list_plans(
    request: Request,
    session_date: str | None = Query(default=None),
    phase3_run_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    index_code: str | None = Query(default=None, alias="index"),
    sector: str | None = Query(default=None),
    score_min: float | None = Query(default=None),
    score_max: float | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Response:
    def _load() -> dict[str, Any]:
        svc = Phase5TradingService(session_factory=SessionLocal)
        with SessionLocal() as s:
            eff_session: date | None = date.fromisoformat(session_date) if session_date else None
            eff_p3_id: str | None = phase3_run_id
            if eff_session is None and eff_p3_id is None:
                latest_row = s.execute(
                    select(TradingPlanSnapshot.session_date, TradingPlanSnapshot.phase3_run_id)
                    .order_by(desc(TradingPlanSnapshot.session_date), desc(TradingPlanSnapshot.created_at))
                    .limit(1)
                ).first()
                if latest_row is not None:
                    eff_session, eff_p3_id = latest_row[0], latest_row[1]

            base_q = select(TradingPlanSnapshot)
            if eff_session is not None:
                base_q = base_q.where(TradingPlanSnapshot.session_date == eff_session)
            if eff_p3_id is not None:
                base_q = base_q.where(TradingPlanSnapshot.phase3_run_id == eff_p3_id)

            all_canon_rows = s.scalars(base_q).all()
            status_counts: dict[str, int] = {}
            for cr in all_canon_rows:
                status_counts[cr.plan_status] = status_counts.get(cr.plan_status, 0) + 1

            q = base_q
            if status:
                q = q.where(TradingPlanSnapshot.plan_status == status.strip().upper())
            if sector:
                q = q.where(TradingPlanSnapshot.sector_group == sector.strip())
            if score_min is not None:
                q = q.where(TradingPlanSnapshot.phase3_score >= Decimal(str(score_min)))
            if score_max is not None:
                q = q.where(TradingPlanSnapshot.phase3_score <= Decimal(str(score_max)))

            rows = s.scalars(q.order_by(desc(TradingPlanSnapshot.session_date), desc(TradingPlanSnapshot.phase3_score), TradingPlanSnapshot.symbol.asc())).all()
            items = []
            for r in rows:
                idx_list = json.loads(r.index_memberships_json or "[]")
                if index_code and index_code.strip().upper() not in idx_list:
                    continue
                items.append(svc._serialize_plan_row(r))
        total = len(items)
        return _p5_meta({
            "canonical_session_date": eff_session.isoformat() if eff_session else None,
            "canonical_phase3_run_id": eff_p3_id,
            "status_counts": status_counts,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": items[offset : offset + limit],
        })

    return nse_swing_cache.build_http_response(
        request,
        "paper_plans",
        {
            "ep": "trading_plans",
            "session_date": session_date,
            "phase3_run_id": phase3_run_id,
            "status": status,
            "index": index_code,
            "sector": sector,
            "score_min": score_min,
            "score_max": score_max,
            "limit": limit,
            "offset": offset,
        },
        _load,
        tags=["paper_trading"],
    )


@router.get("/plans/{plan_id}")
def api_plan_detail(plan_id: str) -> dict[str, Any]:
    svc = Phase5TradingService(session_factory=SessionLocal)
    with SessionLocal() as s:
        p = s.get(TradingPlanSnapshot, plan_id)
        if p is None:
            raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")
        gates = s.scalars(select(TradingPlanGateResult).where(TradingPlanGateResult.plan_id == p.id)).all()
        orb = s.scalar(select(TradingOpeningRange).where(TradingOpeningRange.plan_id == p.id))
        trigs = s.scalars(
            select(TradingTriggerEvaluation)
            .where(TradingTriggerEvaluation.plan_id == p.id)
            .order_by(TradingTriggerEvaluation.observation_timestamp.asc())
        ).all()
        evts = s.scalars(
            select(TradingStateEvent)
            .where(TradingStateEvent.entity_type == "PLAN", TradingStateEvent.entity_id == p.id)
            .order_by(TradingStateEvent.created_at.asc())
        ).all()
        out = {
            "plan": svc._serialize_plan_row(p),
            "gates": [
                {
                    "gate_code": g.gate_code,
                    "status": g.status,
                    "severity": g.severity,
                    "reason_code": g.reason_code,
                    "measured_value": json.loads(g.measured_value_json or "null"),
                    "expected_threshold": json.loads(g.expected_threshold_json or "null"),
                    "unit": g.unit,
                    "explanation": g.explanation,
                }
                for g in gates
            ],
            "opening_range": (
                {
                    "orh": _f(orb.orh),
                    "orl": _f(orb.orl),
                    "total_volume": orb.total_volume,
                    "bar_count": orb.bar_count,
                    "source_type": orb.source_type,
                    "completeness_status": orb.completeness_status,
                }
                if orb
                else None
            ),
            "trigger_evaluations": [
                {
                    "observation_id": t.observation_id,
                    "observation_timestamp": t.observation_timestamp.isoformat(),
                    "entry_trigger": _f(t.entry_trigger),
                    "trigger_bar_close": _f(t.trigger_bar_close),
                    "session_vwap": _f(t.session_vwap),
                    "vwap_provenance": t.vwap_provenance,
                    "stod_rvol": _f(t.stod_rvol),
                    "stod_sample_count": t.stod_sample_count,
                    "trigger_outcome": t.trigger_outcome,
                    "reason_codes": json.loads(t.reason_codes_json or "[]"),
                }
                for t in trigs
            ],
            "state_events": [
                {
                    "prior_state": e.prior_state,
                    "new_state": e.new_state,
                    "reason_code": e.reason_code,
                    "actor": e.actor,
                    "created_at": e.created_at.isoformat(),
                }
                for e in evts
            ],
        }
    return _p5_meta(out)


class CancelPlanRequest(BaseModel):
    reason: str = Field(..., min_length=3)


@router.post("/plans/{plan_id}/cancel")
def api_cancel_plan(
    plan_id: str,
    body: CancelPlanRequest,
    x_admin_token: str | None = Header(default=None),
    x_paper_actor: str | None = Header(default=None),
) -> dict[str, Any]:
    actor = _require_control_auth(x_admin_token, x_paper_actor)
    svc = Phase5TradingService(session_factory=SessionLocal)
    try:
        res = svc.cancel_plan(plan_id, actor=actor, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    nse_swing_cache.invalidate_paper_trading()
    return _p5_meta({"plan": res})


class RevalidatePlanRequest(BaseModel):
    market_regime: str = "RISK_ON"
    feed_healthy: bool = True
    overnight_phase4_clearance: str | None = None
    security_restricted: bool = False
    price_band_blocked: bool = False


@router.post("/plans/{plan_id}/revalidate")
def api_revalidate_plan(
    plan_id: str,
    body: RevalidatePlanRequest,
    x_admin_token: str | None = Header(default=None),
    x_paper_actor: str | None = Header(default="SYSTEM"),
) -> dict[str, Any]:
    actor = _require_control_auth(x_admin_token, x_paper_actor)
    svc = Phase5TradingService(session_factory=SessionLocal)
    try:
        res = svc.revalidate_plan(
            plan_id,
            market_regime=body.market_regime,
            feed_healthy=body.feed_healthy,
            overnight_phase4_clearance=body.overnight_phase4_clearance,
            security_restricted=body.security_restricted,
            price_band_blocked=body.price_band_blocked,
            actor=actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail=str(exc))
    return _p5_meta(res)


# =============================================================================
# 2. Intraday Monitoring & Control Endpoints (Section 12.2 & 15.3)
# =============================================================================


@router.post("/sessions/{session_date}/start-monitor")
def api_start_monitor(
    session_date: str,
    x_admin_token: str | None = Header(default=None),
    x_paper_actor: str | None = Header(default="SYSTEM"),
) -> dict[str, Any]:
    actor = _require_control_auth(x_admin_token, x_paper_actor)
    svc = Phase5TradingService(session_factory=SessionLocal)
    res = svc.start_or_recover_session_monitor(date.fromisoformat(session_date), actor=actor)
    return _p5_meta(res)


@router.get("/sessions/{session_date}/health")
def api_session_health(session_date: str) -> dict[str, Any]:
    svc = Phase5TradingService(session_factory=SessionLocal)
    return _p5_meta(svc.get_session_health(date.fromisoformat(session_date)))


@router.get("/plans/{plan_id}/trigger-evaluations")
def api_plan_trigger_evaluations(plan_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        rows = s.scalars(
            select(TradingTriggerEvaluation)
            .where(TradingTriggerEvaluation.plan_id == plan_id)
            .order_by(TradingTriggerEvaluation.observation_timestamp.asc())
        ).all()
        items = [
            {
                "evaluation_id": r.id,
                "observation_id": r.observation_id,
                "observation_timestamp": r.observation_timestamp.isoformat(),
                "entry_trigger": _f(r.entry_trigger),
                "trigger_bar_close": _f(r.trigger_bar_close),
                "executable_reference_price": _f(r.executable_reference_price),
                "session_vwap": _f(r.session_vwap),
                "vwap_provenance": r.vwap_provenance,
                "stod_rvol": _f(r.stod_rvol),
                "stod_baseline_median_vol": _f(r.stod_baseline_median_vol),
                "stod_sample_count": r.stod_sample_count,
                "gap_from_prev_close_pct": _f(r.gap_from_prev_close_pct),
                "pct_above_breakout": _f(r.pct_above_breakout),
                "trigger_outcome": r.trigger_outcome,
                "reason_codes": json.loads(r.reason_codes_json or "[]"),
                "gates": json.loads(r.gate_results_json or "[]"),
            }
            for r in rows
        ]
    return _p5_meta({"plan_id": plan_id, "count": len(items), "evaluations": items})


class MonitorModeRequest(BaseModel):
    mode: str = Field(..., description="RUNNING | PAUSE_NEW_ENTRIES | PAUSE_ALL_SIMULATION | DATA_DEGRADED | RESUME_PENDING")
    reason: str = Field(..., min_length=3)
    feed_healthy: bool = True


@router.post("/control/mode")
def api_set_monitor_mode(
    body: MonitorModeRequest,
    x_admin_token: str | None = Header(default=None),
    x_paper_actor: str | None = Header(default=None),
) -> dict[str, Any]:
    actor = _require_control_auth(x_admin_token, x_paper_actor)
    svc = Phase5TradingService(session_factory=SessionLocal)
    try:
        res = svc.set_monitor_mode(body.mode, actor=actor, reason=body.reason, feed_healthy=body.feed_healthy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _p5_meta(res)


# =============================================================================
# 3. Portfolio, Paper Positions, Manual Paper Close & Immutable Trade Journal (12.3)
# =============================================================================


@router.get("/portfolio")
def api_portfolio(request: Request) -> Response:
    def _load() -> dict[str, Any]:
        svc = Phase5TradingService(session_factory=SessionLocal)
        return _p5_meta(svc.get_portfolio_summary())

    return nse_swing_cache.build_http_response(
        request, "paper_portfolio", {"ep": "trading_portfolio"}, _load, tags=["paper_trading"]
    )


@router.get("/paper/positions")
def api_list_paper_positions(
    request: Request,
    status: str | None = Query(default=None, description="OPEN | PARTIALLY_EXITED | CLOSED | ALL"),
) -> Response:
    def _load() -> dict[str, Any]:
        svc = Phase5TradingService(session_factory=SessionLocal)
        with SessionLocal() as s:
            q = select(TradingPaperPosition)
            if status:
                st_u = status.strip().upper()
                if st_u == "OPEN":
                    q = q.where(TradingPaperPosition.status.in_(OPEN_POSITION_STATUSES))
                elif st_u == "CLOSED":
                    q = q.where(TradingPaperPosition.status.in_(CLOSED_POSITION_STATUSES))
                elif st_u != "ALL":
                    q = q.where(TradingPaperPosition.status == st_u)
            rows = s.scalars(q.order_by(desc(TradingPaperPosition.entry_timestamp))).all()
            items = [svc._serialize_position_row(r) for r in rows]
        return _p5_meta({"count": len(items), "positions": items})

    return nse_swing_cache.build_http_response(
        request, "paper_portfolio", {"ep": "trading_positions", "status": status}, _load, tags=["paper_trading"]
    )


@router.get("/paper/positions/{position_id}")
def api_paper_position_detail(position_id: str) -> dict[str, Any]:
    svc = Phase5TradingService(session_factory=SessionLocal)
    with SessionLocal() as s:
        pos = s.get(TradingPaperPosition, position_id)
        if pos is None:
            raise HTTPException(status_code=404, detail=f"Paper position '{position_id}' not found.")
        fills = s.scalars(
            select(TradingPaperFill).where(TradingPaperFill.position_id == pos.id).order_by(TradingPaperFill.fill_timestamp.asc())
        ).all()
        exits = s.scalars(
            select(TradingPaperExit).where(TradingPaperExit.position_id == pos.id).order_by(TradingPaperExit.exit_timestamp.asc())
        ).all()
        evts = s.scalars(
            select(TradingStateEvent)
            .where(TradingStateEvent.entity_type == "POSITION", TradingStateEvent.entity_id == pos.id)
            .order_by(TradingStateEvent.created_at.asc())
        ).all()
        out = {
            "position": svc._serialize_position_row(pos),
            "fills": [
                {
                    "fill_id": fl.id,
                    "side": fl.side,
                    "quantity": fl.quantity,
                    "reference_price": float(fl.reference_price),
                    "fill_price": float(fl.fill_price),
                    "slippage_per_share": float(fl.slippage_per_share),
                    "total_charges_inr": float(fl.total_charges_inr),
                    "brokerage_inr": float(fl.brokerage_inr),
                    "stt_inr": float(fl.stt_inr),
                    "exchange_txn_inr": float(fl.exchange_txn_inr),
                    "sebi_fee_inr": float(fl.sebi_fee_inr),
                    "gst_inr": float(fl.gst_inr),
                    "stamp_duty_inr": float(fl.stamp_duty_inr),
                    "dp_other_inr": float(fl.dp_other_inr),
                    "fill_method": fl.fill_method,
                    "fill_quality_label": fl.fill_quality_label,
                    "cost_schedule_version": fl.cost_schedule_version,
                    "cost_verification_status": fl.cost_verification_status,
                    "fill_timestamp": fl.fill_timestamp.isoformat(),
                }
                for fl in fills
            ],
            "exits": [
                {
                    "exit_id": ex.id,
                    "exit_reason": ex.exit_reason,
                    "is_partial": ex.is_partial,
                    "quantity": ex.quantity,
                    "exit_fill_price": float(ex.exit_fill_price),
                    "gross_pnl_inr": float(ex.gross_pnl_inr),
                    "total_costs_inr": float(ex.total_costs_inr),
                    "total_slippage_inr": float(ex.total_slippage_inr),
                    "net_pnl_inr": float(ex.net_pnl_inr),
                    "realized_r_gross": float(ex.realized_r_gross),
                    "realized_r_net": float(ex.realized_r_net),
                    "ohlc_ambiguity_stop_first": ex.ohlc_ambiguity_stop_first,
                    "gap_through_stop": ex.gap_through_stop,
                    "actor": ex.actor,
                    "notes": ex.notes,
                    "exit_timestamp": ex.exit_timestamp.isoformat(),
                }
                for ex in exits
            ],
            "state_events": [
                {
                    "prior_state": e.prior_state,
                    "new_state": e.new_state,
                    "reason_code": e.reason_code,
                    "actor": e.actor,
                    "created_at": e.created_at.isoformat(),
                }
                for e in evts
            ],
        }
    return _p5_meta(out)


class ManualCloseRequest(BaseModel):
    mark_price: float = Field(..., gt=0)
    reason: str = Field(..., min_length=3)


@router.post("/paper/positions/{position_id}/close")
def api_close_paper_position(
    position_id: str,
    body: ManualCloseRequest,
    x_admin_token: str | None = Header(default=None),
    x_paper_actor: str | None = Header(default=None),
) -> dict[str, Any]:
    """Close paper position ONLY — ZERO broker action; requires authenticated actor & reason."""
    actor = _require_control_auth(x_admin_token, x_paper_actor)
    cfg = load_phase5_config()
    with SessionLocal() as s:
        pos = s.get(TradingPaperPosition, position_id)
        if pos is None:
            raise HTTPException(status_code=404, detail=f"Paper position '{position_id}' not found.")
        plan = s.get(TradingPlanSnapshot, pos.source_plan_id)
        tick = plan.tick_size if plan else Decimal("0.05")
        sched = resolve_effective_cost_schedule(s, trade_date=pos.entry_session)
        try:
            res = close_paper_position_manually(
                s,
                pos=pos,
                mark_price=Decimal(str(body.mark_price)),
                actor=actor,
                reason=body.reason,
                tick_size=tick,
                schedule=sched,
                cfg=cfg,
            )
            s.commit()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        svc = Phase5TradingService(session_factory=SessionLocal)
        out = {"executed": res["executed"], "position": svc._serialize_position_row(pos)}
    nse_swing_cache.invalidate_paper_trading()
    return _p5_meta(out)


@router.get("/paper/trades")
def api_paper_trades(
    request: Request,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    result: str | None = Query(default=None, description="WIN | LOSS"),
    strategy_version: str | None = Query(default=None),
) -> Response:
    """Immutable trade journal of closed & partially exited paper positions (net P&L win/loss)."""
    def _load() -> dict[str, Any]:
        svc = Phase5TradingService(session_factory=SessionLocal)
        with SessionLocal() as s:
            q = select(TradingPaperPosition).where(TradingPaperPosition.status.in_(CLOSED_POSITION_STATUSES))
            if from_date:
                q = q.where(TradingPaperPosition.entry_session >= date.fromisoformat(from_date))
            if to_date:
                q = q.where(TradingPaperPosition.entry_session <= date.fromisoformat(to_date))
            rows = s.scalars(q.order_by(desc(TradingPaperPosition.closed_at))).all()
            items = []
            for r in rows:
                is_win = r.realized_net_pnl_inr > Decimal("0")
                if result and result.strip().upper() == "WIN" and not is_win:
                    continue
                if result and result.strip().upper() == "LOSS" and is_win:
                    continue
                d = svc._serialize_position_row(r)
                d["net_result"] = "WIN" if is_win else "LOSS"
                items.append(d)
        return _p5_meta({"count": len(items), "trades": items})

    return nse_swing_cache.build_http_response(
        request,
        "paper_portfolio",
        {"ep": "trading_paper_trades", "from": from_date, "to": to_date, "result": result, "v": strategy_version},
        _load,
        tags=["paper_trading"],
    )


@router.get("/paper/performance")
def api_paper_performance(
    request: Request,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    group_by: str | None = Query(default=None),
) -> Response:
    def _load() -> dict[str, Any]:
        with SessionLocal() as s:
            q = select(TradingPaperPosition).where(TradingPaperPosition.status.in_(CLOSED_POSITION_STATUSES))
            if from_date:
                q = q.where(TradingPaperPosition.entry_session >= date.fromisoformat(from_date))
            if to_date:
                q = q.where(TradingPaperPosition.entry_session <= date.fromisoformat(to_date))
            rows = s.scalars(q.order_by(TradingPaperPosition.closed_at.asc())).all()

        n = len(rows)
        wins = [r for r in rows if r.realized_net_pnl_inr > Decimal("0")]
        losses = [r for r in rows if r.realized_net_pnl_inr <= Decimal("0")]
        sum_net = sum((r.realized_net_pnl_inr for r in rows), Decimal("0.00"))
        sum_gross = sum((r.realized_gross_pnl_inr for r in rows), Decimal("0.00"))
        sum_costs = sum((r.realized_costs_inr for r in rows), Decimal("0.00"))
        sum_slip = sum((r.realized_slippage_inr for r in rows), Decimal("0.00"))
        win_amt = sum((r.realized_net_pnl_inr for r in wins), Decimal("0.00"))
        loss_amt = abs(sum((r.realized_net_pnl_inr for r in losses), Decimal("0.00")))

        grouped: dict[str, dict[str, Any]] = {}
        if group_by == "sector":
            for r in rows:
                g = grouped.setdefault(r.sector_group, {"trades": 0, "net_pnl_inr": 0.0})
                g["trades"] += 1
                g["net_pnl_inr"] = round(g["net_pnl_inr"] + float(r.realized_net_pnl_inr), 2)

        return _p5_meta({
            "closed_trades": n,
            "net_winners": len(wins),
            "net_losers": len(losses),
            "net_win_rate_pct": round((len(wins) / float(n)) * 100.0, 2) if n else 0.0,
            "total_gross_pnl_inr": float(sum_gross),
            "total_costs_inr": float(sum_costs),
            "total_slippage_inr": float(sum_slip),
            "total_net_pnl_inr": float(sum_net),
            "profit_factor_net": round(float(win_amt / loss_amt), 4) if loss_amt > 0 else (None if n == 0 else 999.0),
            "avg_holding_sessions": round(sum(r.holding_session_count for r in rows) / float(n), 2) if n else 0.0,
            "grouped": grouped,
            "sample_size_note": "Simulated paper-trading results only; <100 setups cannot validate profitability.",
        })

    return nse_swing_cache.build_http_response(
        request,
        "paper_portfolio",
        {"ep": "trading_paper_perf", "from": from_date, "to": to_date, "group_by": group_by},
        _load,
        tags=["paper_trading"],
    )
