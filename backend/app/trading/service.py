"""Phase 5 Trade Planning, Pre-Open Revalidation, Intraday Monitor & Paper-Trading Orchestrator.

Strictly PAPER TRADING ONLY (`live_order_execution_enabled = False`, `broker_order_api_enabled = False`).
Consumes persisted Phase 3 (`TRADE_CANDIDATE`, final `/100 >= 75`) & Phase 4 (`CLEARED` / `CLEARED_WITH_WARNINGS`
/ `NOT_APPLICABLE_WITH_REDISTRIBUTION`) snapshots cleanly, persists immutable plans/gates/triggers/fills/exits/events,
enforces atomic reservations, supports global kill-switch pause/resume, and recovers from mid-flight worker crashes
with ZERO duplicate fills or exits!
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, time as dt_time, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.market_features.models import (
    MarketRegimeSnapshot,
    StockDailyFeatureSnapshot,
    SupportResistanceReferenceLevel,
)
from app.research.models import ResearchReportSnapshot, ResearchRun
from app.screening.contracts import OutcomeStatus
from app.screening.models import ScreeningRun, StockScreeningResult
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.models import NseSwingInstrument, NseSwingSurveillanceDaily
from app.storage.database import SessionLocal
from app.trading.config import Phase5Config, load_phase5_config
from app.trading.contracts import (
    CLOSED_POSITION_STATUSES,
    GateEvaluation,
    MonitorMode,
    OPEN_POSITION_STATUSES,
    PlanStatus,
    TERMINAL_PLAN_STATUSES,
    sort_reason_codes_by_hierarchy,
    validate_plan_transition,
)
from app.trading.cost_model import ensure_default_cost_schedule, q2, q4, resolve_effective_cost_schedule
from app.trading.entry_engine import compute_opening_range, evaluate_intraday_trigger_bar
from app.trading.models import (
    TradingMonitorControl,
    TradingOpeningRange,
    TradingPaperExit,
    TradingPaperFill,
    TradingPaperPosition,
    TradingPlanGateResult,
    TradingPlanSnapshot,
    TradingPortfolioReservation,
    TradingPortfolioSnapshot,
    TradingStateEvent,
    TradingTriggerEvaluation,
)
from app.trading.paper_simulator import (
    _append_state_event,
    close_paper_position_manually,
    evaluate_position_bar_and_exit,
    record_paper_entry_fill,
)
from app.trading.portfolio_allocator import (
    PortfolioDatabaseUnavailableError,
    acquire_atomic_portfolio_reservation,
    compute_portfolio_state,
)
from app.trading.risk_engine import compute_position_sizing, compute_structural_stop_and_targets

logger = logging.getLogger("market_lab.trading")
IST = ZoneInfo("Asia/Kolkata")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _dec(v: Any) -> Decimal:
    return Decimal(str(v))


def _f(v: Decimal | float | None) -> float | None:
    return float(v) if v is not None else None


def _ensure_control_row(session: Session, cfg: Phase5Config) -> TradingMonitorControl:
    ctrl = session.get(TradingMonitorControl, "GLOBAL")
    if ctrl is None:
        ctrl = TradingMonitorControl(
            id="GLOBAL",
            mode=MonitorMode.RUNNING.value,
            reference_capital_inr=Decimal(str(cfg.capital_and_risk.get("reference_capital_inr", 300000))),
            risk_per_trade_pct=Decimal(str(cfg.capital_and_risk.get("risk_per_trade_pct", "0.35"))),
            reason="Initial paper-trading active state",
            updated_by="SYSTEM",
        )
        session.add(ctrl)
        session.flush()
    return ctrl


class Phase5TradingService:
    """Orchestrates Phase 5 conditional plan generation, revalidation, trigger/fill simulation, & paper portfolio."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker | None = None,
        cfg: Phase5Config | None = None,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._cfg = cfg or load_phase5_config()

    # =========================================================================
    # 1. Conditional Plan Generation from Verified Phase 3 & Phase 4 Snapshots
    # =========================================================================

    def generate_plans_for_session(
        self,
        source_scan_session: date,
        *,
        target_session_date: date | None = None,
        include_ineligible_audit: bool = True,
        actor: str = "SYSTEM",
    ) -> dict[str, Any]:
        """Generate immutable conditional trade plans from persisted Phase 3 & Phase 4 snapshots.

        - Consumes ONLY latest completed Phase 4 `ResearchRun` + linked Phase 3 final `/100` `ScreeningRun`.
        - Eligible plan (`WAITING_FOR_SESSION`) created ONLY for `TRADE_CANDIDATE` (`final_score_100 >= 75`)
          + Phase 4 `CLEARED | CLEARED_WITH_WARNINGS | NOT_APPLICABLE_WITH_REDISTRIBUTION` + confirmed daily breakout
          + market regime not `RISK_OFF`.
        - If an upstream snapshot changed for the same `(security_id, target_session_date)`, automatically cancels
          the prior non-terminal plan with `CANCELLED_UPSTREAM_CHANGE` and creates a new immutable plan!
        - Strictly idempotent on `(security_id, session_date, strategy_id, strategy_version, input_snapshot_hash)`.
        """
        cfg = self._cfg
        next_session = target_session_date or default_calendar.add_trading_sessions(source_scan_session, 1)
        min_score = Decimal(str(cfg.upstream.get("minimum_final_score_points", 75)))
        allowed_clr = set(cfg.upstream.get("phase4_allowed_clearance_states") or [])

        with self._session_factory() as s:
            _ensure_control_row(s, cfg)
            ensure_default_cost_schedule(s)

            p4_run = s.scalar(
                select(ResearchRun)
                .where(
                    ResearchRun.session_date == source_scan_session,
                    ResearchRun.is_latest_for_session.is_(True),
                )
                .order_by(desc(ResearchRun.created_at))
                .limit(1)
            )
            if p4_run is None or not p4_run.phase3_final_run_id:
                raise ValueError(f"No completed Phase 4 & final Phase 3 run found for {source_scan_session.isoformat()}.")

            p3_run = s.get(ScreeningRun, p4_run.phase3_final_run_id)
            if p3_run is None:
                raise ValueError(f"Linked Phase 3 final run {p4_run.phase3_final_run_id} not found.")

            # Market regime from Phase 2
            regime_row = (
                s.scalar(select(MarketRegimeSnapshot).where(MarketRegimeSnapshot.calculation_run_id == p4_run.phase2_run_id).limit(1))
                if p4_run.phase2_run_id
                else None
            )
            market_regime = regime_row.regime if regime_row else "UNKNOWN"

            p4_reports = s.scalars(
                select(ResearchReportSnapshot).where(ResearchReportSnapshot.research_run_id == p4_run.id)
            ).all()
            p3_results = {
                r.security_id: r
                for r in s.scalars(
                    select(StockScreeningResult).where(StockScreeningResult.screening_run_id == p3_run.id)
                ).all()
            }
            p2_snaps = (
                {
                    r.security_id: r
                    for r in s.scalars(
                        select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.calculation_run_id == p4_run.phase2_run_id)
                    ).all()
                }
                if p4_run.phase2_run_id
                else {}
            )
            sr_by_sec: dict[str, list[Decimal]] = {}
            if p4_run.phase2_run_id:
                for lv in s.scalars(
                    select(SupportResistanceReferenceLevel).where(
                        SupportResistanceReferenceLevel.calculation_run_id == p4_run.phase2_run_id
                    )
                ).all():
                    px = lv.raw_price if lv.raw_price is not None else lv.adjusted_price
                    if px is not None:
                        sr_by_sec.setdefault(lv.security_id, []).append(px)

            instr_map = {
                i.id: i
                for i in s.scalars(
                    select(NseSwingInstrument).where(NseSwingInstrument.id.in_([r.security_id for r in p4_reports]))
                ).all()
            }

            created_plans: list[dict[str, Any]] = []
            reused_count = 0
            cancelled_upstream_count = 0
            eligible_count = 0
            ineligible_count = 0

            for rep in sorted(p4_reports, key=lambda x: x.symbol):
                sid = rep.security_id
                p3_r = p3_results.get(sid)
                p2_s = p2_snaps.get(sid)
                inst = instr_map.get(sid)

                gates: list[GateEvaluation] = []
                reasons: list[str] = []

                # Gate 1: Phase 3 strictly TRADE_CANDIDATE
                p3_state = p3_r.outcome_status if p3_r else rep.final_outcome_status
                if p3_state != OutcomeStatus.TRADE_CANDIDATE.value:
                    reasons.append("UPSTREAM_NOT_TRADE_CANDIDATE")
                    gates.append(GateEvaluation("PLAN-001", "FAIL", "BLOCK", "UPSTREAM_NOT_TRADE_CANDIDATE", p3_state, "TRADE_CANDIDATE", "state", f"Phase 3 outcome is {p3_state}, not TRADE_CANDIDATE."))
                else:
                    gates.append(GateEvaluation("PLAN-001", "PASS", "INFO", None, p3_state, "TRADE_CANDIDATE", "state", "Phase 3 outcome is TRADE_CANDIDATE."))

                # Gate 2: Final resolved 100-point score >= 75/100
                final_score = p3_r.final_score_out_of_100 if p3_r else rep.final_score_100
                if final_score is None or final_score < min_score:
                    reasons.append("PHASE3_SCORE_INCOMPLETE")
                    gates.append(GateEvaluation("PLAN-002", "FAIL", "BLOCK", "PHASE3_SCORE_INCOMPLETE", _f(final_score), float(min_score), "points", f"Final /100 score ({final_score}) is unresolved or below {min_score}."))
                else:
                    gates.append(GateEvaluation("PLAN-002", "PASS", "INFO", None, float(final_score), float(min_score), "points", f"Final resolved score {float(final_score):.2f}/100 >= {min_score}."))

                # Gate 3: Phase 4 clearance strictly in allowed list
                clr = rep.clearance_state
                if clr not in allowed_clr:
                    rc = "UNRESOLVED_CRITICAL_EVENT" if clr == "BLOCKED_NEW_LONG" else "PHASE4_NOT_CLEARED"
                    reasons.append(rc)
                    gates.append(GateEvaluation("PLAN-003", "FAIL", "BLOCK", rc, clr, sorted(allowed_clr), "clearance", f"Phase 4 clearance is {clr}; plan creation refused regardless of score."))
                else:
                    gates.append(GateEvaluation("PLAN-003", "PASS", "INFO", None, clr, sorted(allowed_clr), "clearance", f"Phase 4 clearance {clr} permits conditional plan creation."))

                # Gate 4: Confirmed daily breakout + valid raw breakout level & prior close
                bk_level = p2_s.breakout_reference_level if p2_s else None
                prior_close = (p2_s.raw_close or p2_s.adjusted_close) if p2_s else None
                bk_state = p2_s.breakout_state if p2_s else None
                if bk_state != "CONFIRMED_DAILY_BREAKOUT" or bk_level is None or prior_close is None:
                    reasons.append("BREAKOUT_NOT_CONFIRMED_DAILY")
                    gates.append(GateEvaluation("PLAN-004", "FAIL", "BLOCK", "BREAKOUT_NOT_CONFIRMED_DAILY", bk_state, "CONFIRMED_DAILY_BREAKOUT", "state", f"Confirmed daily breakout required (observed={bk_state})."))
                else:
                    gates.append(GateEvaluation("PLAN-004", "PASS", "INFO", None, float(bk_level), "CONFIRMED_DAILY_BREAKOUT", "INR", f"Confirmed daily breakout reference ₹{bk_level} ({p2_s.breakout_type})."))

                # Gate 5: Market regime permits new longs
                if market_regime in {"RISK_OFF", "WEAK_MARKET", "UNKNOWN"}:
                    rc = "MARKET_RISK_OFF" if market_regime in {"RISK_OFF", "WEAK_MARKET"} else "DATA_INCOMPLETE"
                    reasons.append(rc)
                    gates.append(GateEvaluation("PLAN-005", "FAIL", "BLOCK", rc, market_regime, "RISK_ON|NEUTRAL", "regime", f"Market regime {market_regime} suppresses new long entries."))
                else:
                    gates.append(GateEvaluation("PLAN-005", "PASS", "INFO", None, market_regime, "RISK_ON|NEUTRAL", "regime", f"Market regime {market_regime} permits new long plan."))

                # Gate 6: Valid NSE cash equity instrument & tick size
                tick_sz = (inst.tick_size if (inst and inst.tick_size and inst.tick_size > 0) else None) or (p2_s.tick_size if p2_s else None)
                if inst is None or inst.instrument_status != "ACTIVE" or tick_sz is None or tick_sz <= 0:
                    reasons.append("TICK_SIZE_UNKNOWN" if (tick_sz is None or tick_sz <= 0) else "SECURITY_RESTRICTED")
                    gates.append(GateEvaluation("PLAN-006", "FAIL", "BLOCK", reasons[-1], getattr(inst, "instrument_status", None), "ACTIVE", "status", "Active NSE cash equity and valid tick size required."))
                else:
                    gates.append(GateEvaluation("PLAN-006", "PASS", "INFO", None, float(tick_sz), ">0", "INR", f"Active NSE cash equity (series={inst.series}, tick=₹{tick_sz})."))

                ordered_reasons = sort_reason_codes_by_hierarchy(reasons)
                is_eligible = len(ordered_reasons) == 0

                if not is_eligible and not include_ineligible_audit:
                    ineligible_count += 1
                    continue

                # Determine lowest valid overhead resistance strictly above prior_close
                ovh_ref: Decimal | None = None
                if prior_close is not None:
                    above_levels = sorted(lv for lv in sr_by_sec.get(sid, []) if lv > prior_close * Decimal("1.005"))
                    if above_levels:
                        ovh_ref = above_levels[0]

                # Estimate 20D median daily volume from median_traded_value_20d_inr / prior_close
                med_vol_20: int | None = None
                if p2_s and p2_s.median_traded_value_20d_inr and prior_close and prior_close > 0:
                    med_vol_20 = int(p2_s.median_traded_value_20d_inr / prior_close)

                # Deterministic input snapshot hash (Section 13.1 idempotency key!)
                snap_fingerprint = {
                    "security_id": sid,
                    "source_scan_session": source_scan_session.isoformat(),
                    "session_date": next_session.isoformat(),
                    "p3_result_id": p3_r.id if p3_r else None,
                    "p4_report_id": rep.id,
                    "final_score": str(final_score),
                    "p3_state": p3_state,
                    "p4_clearance": clr,
                    "breakout_level": str(bk_level),
                    "prior_close": str(prior_close),
                    "market_regime": market_regime,
                    "config_hash": cfg.config_hash,
                    "status_schema": "v2_explicit_refusal",
                }
                input_hash = hashlib.sha256(json.dumps(snap_fingerprint, sort_keys=True).encode()).hexdigest()[:32]

                # Idempotency check: exact same inputs already produced a plan?
                existing = s.scalar(
                    select(TradingPlanSnapshot).where(
                        TradingPlanSnapshot.security_id == sid,
                        TradingPlanSnapshot.session_date == next_session,
                        TradingPlanSnapshot.strategy_id == cfg.strategy_id,
                        TradingPlanSnapshot.strategy_version == cfg.version,
                        TradingPlanSnapshot.input_snapshot_hash == input_hash,
                    )
                )
                if existing is not None:
                    reused_count += 1
                    created_plans.append(self._serialize_plan_row(existing))
                    continue

                # Upstream-change invalidation (Section 2.2): cancel any earlier active plan for same security & session!
                prior_active = s.scalars(
                    select(TradingPlanSnapshot).where(
                        TradingPlanSnapshot.security_id == sid,
                        TradingPlanSnapshot.session_date == next_session,
                        TradingPlanSnapshot.plan_status.notin_(TERMINAL_PLAN_STATUSES),
                    )
                ).all()

                if is_eligible:
                    init_status = PlanStatus.WAITING_FOR_SESSION.value
                elif p3_state == "DATA_INCOMPLETE":
                    init_status = PlanStatus.NO_TRADE_DATA.value
                elif p3_state == "BLOCKED" or clr == "BLOCKED_NEW_LONG":
                    init_status = PlanStatus.BLOCKED_UPSTREAM.value
                elif p3_state in {"PROVISIONAL_CANDIDATE", "PRE_BREAKOUT_WATCHLIST", "WATCHLIST"} or (
                    p3_state == "TRADE_CANDIDATE" and clr not in allowed_clr
                ):
                    init_status = PlanStatus.PROVISIONAL_PENDING_RESEARCH.value
                elif p3_state in {"REJECTED", "NO_SETUP"}:
                    init_status = PlanStatus.REJECTED_UPSTREAM.value
                else:
                    init_status = PlanStatus.INELIGIBLE_UPSTREAM.value
                primary_rc = ordered_reasons[0] if ordered_reasons else None
                sector_grp = (inst.industry if (inst and inst.industry) else None) or (p2_s.benchmark_code if p2_s else None) or "UNCLASSIFIED"
                expl = (
                    f"{rep.symbol}: Conditional paper plan ready for {next_session.isoformat()} (Score {float(final_score):.1f}/100, {clr}, breakout ₹{bk_level}). Not a trade fill."
                    if is_eligible
                    else f"{rep.symbol}: Refused plan creation ({primary_rc}). {gates[0].explanation if not ordered_reasons else next((g.explanation for g in gates if g.reason_code == primary_rc), '')}"
                )

                expiry_dt = datetime.combine(next_session, dt_time(15, 30), tzinfo=IST).astimezone(timezone.utc)
                plan = TradingPlanSnapshot(
                    security_id=sid,
                    symbol=rep.symbol,
                    company_name=rep.company_name,
                    index_memberships_json=rep.index_memberships_json,
                    sector_group=sector_grp,
                    source_scan_session=source_scan_session,
                    session_date=next_session,
                    strategy_id=cfg.strategy_id,
                    strategy_version=cfg.version,
                    input_snapshot_hash=input_hash,
                    phase3_run_id=p3_run.id,
                    phase3_screen_snapshot_id=p3_r.id if p3_r else None,
                    phase4_run_id=p4_run.id,
                    phase4_research_snapshot_id=rep.id,
                    phase3_score=final_score,
                    phase3_rank=p3_r.rank if p3_r else None,
                    phase3_state=p3_state,
                    phase4_clearance=clr,
                    breakout_type=p2_s.breakout_type if p2_s else None,
                    breakout_level=bk_level,
                    prior_close=prior_close,
                    tick_size=tick_sz or Decimal("0.05"),
                    breakout_source_watermark=p4_run.source_watermark_hash,
                    overhead_reference_price=ovh_ref,
                    median_20d_daily_volume=med_vol_20,
                    plan_status=init_status,
                    primary_reason_code=primary_rc,
                    reason_codes_json=json.dumps(ordered_reasons),
                    explanation=expl,
                    plan_expiry_at=expiry_dt,
                    config_hash=cfg.config_hash,
                    model_versions_json=json.dumps({"p3": p3_run.model_version, "p4": p4_run.model_version, "p5": cfg.version}),
                    snapshot_payload_json=json.dumps(snap_fingerprint, default=str),
                )
                s.add(plan)
                s.flush()

                # Persist ALL gates (both PASS and FAIL!)
                for g in gates:
                    s.add(
                        TradingPlanGateResult(
                            plan_id=plan.id,
                            gate_code=g.gate_code,
                            status=g.status,
                            severity=g.severity,
                            reason_code=g.reason_code,
                            measured_value_json=json.dumps(g.measured_value, default=str),
                            expected_threshold_json=json.dumps(g.expected_threshold, default=str),
                            unit=g.unit,
                            source_id=g.source_id,
                            rule_version=cfg.version,
                            explanation=g.explanation,
                        )
                    )

                _append_state_event(
                    s,
                    idempotency_key=f"plan_init:{plan.id}",
                    entity_type="PLAN",
                    entity_id=plan.id,
                    prior_state=None,
                    new_state=init_status,
                    reason_code=primary_rc or "PLAN_CREATED",
                    actor=actor,
                    observed_values={"score": _f(final_score), "clearance": clr, "breakout_level": _f(bk_level)},
                    strategy_version=cfg.version,
                    config_hash=cfg.config_hash,
                )

                # Cancel any superseded earlier active plans with immutable lineage
                for old_p in prior_active:
                    validate_plan_transition(old_p.plan_status, PlanStatus.CANCELLED_UPSTREAM_CHANGE.value)
                    prior_st = old_p.plan_status
                    old_p.plan_status = PlanStatus.CANCELLED_UPSTREAM_CHANGE.value
                    old_p.primary_reason_code = "CANCELLED_UPSTREAM_CHANGE"
                    old_p.superseded_by_plan_id = plan.id
                    _append_state_event(
                        s,
                        idempotency_key=f"plan_superseded:{old_p.id}:{plan.id}",
                        entity_type="PLAN",
                        entity_id=old_p.id,
                        prior_state=prior_st,
                        new_state=PlanStatus.CANCELLED_UPSTREAM_CHANGE.value,
                        reason_code="CANCELLED_UPSTREAM_CHANGE",
                        actor=actor,
                        observed_values={"superseded_by": plan.id},
                        strategy_version=cfg.version,
                        config_hash=cfg.config_hash,
                    )
                    cancelled_upstream_count += 1

                if is_eligible:
                    eligible_count += 1
                else:
                    ineligible_count += 1
                created_plans.append(self._serialize_plan_row(plan))

            s.commit()

        return {
            "source_scan_session": source_scan_session.isoformat(),
            "session_date": next_session.isoformat(),
            "market_regime": market_regime,
            "eligible_plans_created": eligible_count,
            "ineligible_audit_records": ineligible_count,
            "idempotent_reused": reused_count,
            "cancelled_upstream_changes": cancelled_upstream_count,
            "plans": created_plans,
        }

    # =========================================================================
    # 2. Pre-Open Revalidation & Cancellation
    # =========================================================================

    def revalidate_plan(
        self,
        plan_id: str,
        *,
        market_regime: str = "RISK_ON",
        feed_healthy: bool = True,
        overnight_phase4_clearance: str | None = None,
        security_restricted: bool = False,
        price_band_blocked: bool = False,
        actor: str = "SYSTEM",
    ) -> dict[str, Any]:
        """Re-check pre-open safety gates (cannot skip checks); transitions to `WAITING_FOR_OPENING_RANGE` or cancels."""
        cfg = self._cfg
        with self._session_factory() as s:
            plan = s.get(TradingPlanSnapshot, plan_id)
            if plan is None:
                raise ValueError(f"Plan '{plan_id}' not found.")
            if plan.plan_status in TERMINAL_PLAN_STATUSES:
                return {"plan_id": plan.id, "plan_status": plan.plan_status, "revalidated": False, "note": "Plan already terminal."}

            ctrl = _ensure_control_row(s, cfg)
            reasons: list[str] = []
            if ctrl.mode != MonitorMode.RUNNING.value:
                reasons.append("MANUAL_ENTRY_PAUSE")
            if not feed_healthy:
                reasons.append("INTRADAY_FEED_UNAVAILABLE")
            if str(market_regime).upper() in {"RISK_OFF", "WEAK_MARKET"}:
                reasons.append("MARKET_RISK_OFF")
            if overnight_phase4_clearance and overnight_phase4_clearance not in set(cfg.upstream.get("phase4_allowed_clearance_states") or []):
                reasons.append("UNRESOLVED_CRITICAL_EVENT" if overnight_phase4_clearance == "BLOCKED_NEW_LONG" else "PHASE4_NOT_CLEARED")
            if security_restricted:
                reasons.append("SECURITY_RESTRICTED")
            if price_band_blocked:
                reasons.append("NO_TRADE_PRICE_BAND")

            ordered = sort_reason_codes_by_hierarchy(reasons)
            prior_st = plan.plan_status

            if not ordered:
                new_st = PlanStatus.WAITING_FOR_OPENING_RANGE.value
                validate_plan_transition(prior_st, new_st)
                plan.plan_status = new_st
                rc = "PREOPEN_REVALIDATION_PASSED"
            else:
                primary = ordered[0]
                if primary == "MANUAL_ENTRY_PAUSE":
                    new_st = PlanStatus.NO_TRADE_MANUAL_PAUSE.value
                elif primary == "MARKET_RISK_OFF":
                    new_st = PlanStatus.CANCELLED_MARKET_RISK_OFF.value
                elif primary in {"UNRESOLVED_CRITICAL_EVENT", "PHASE4_NOT_CLEARED", "SECURITY_RESTRICTED"}:
                    new_st = PlanStatus.CANCELLED_EVENT_OR_RESTRICTION.value
                elif primary == "NO_TRADE_PRICE_BAND":
                    new_st = PlanStatus.NO_TRADE_PRICE_BAND.value
                else:
                    new_st = PlanStatus.NO_TRADE_DATA.value
                validate_plan_transition(prior_st, new_st)
                plan.plan_status = new_st
                plan.primary_reason_code = primary
                plan.reason_codes_json = json.dumps(ordered)
                rc = primary

            _append_state_event(
                s,
                idempotency_key=f"reval:{plan.id}:{new_st}:{rc}",
                entity_type="PLAN",
                entity_id=plan.id,
                prior_state=prior_st,
                new_state=new_st,
                reason_code=rc,
                actor=actor,
                observed_values={"market_regime": market_regime, "feed_healthy": feed_healthy, "overnight_clearance": overnight_phase4_clearance},
                strategy_version=cfg.version,
                config_hash=cfg.config_hash,
            )
            s.commit()
            return {"plan_id": plan.id, "plan_status": plan.plan_status, "reason_codes": ordered, "revalidated": len(ordered) == 0}

    def cancel_plan(self, plan_id: str, *, actor: str, reason: str) -> dict[str, Any]:
        if not actor.strip() or not reason.strip():
            raise ValueError("Actor and non-empty reason are required to cancel a plan.")
        with self._session_factory() as s:
            plan = s.get(TradingPlanSnapshot, plan_id)
            if plan is None:
                raise ValueError(f"Plan '{plan_id}' not found.")
            prior = plan.plan_status
            validate_plan_transition(prior, PlanStatus.NO_TRADE_MANUAL_PAUSE.value)
            plan.plan_status = PlanStatus.NO_TRADE_MANUAL_PAUSE.value
            plan.primary_reason_code = "MANUAL_ENTRY_PAUSE"
            plan.explanation = f"Cancelled by {actor}: {reason}"
            _append_state_event(
                s,
                idempotency_key=f"cancel:{plan.id}:{int(_utcnow().timestamp())}",
                entity_type="PLAN",
                entity_id=plan.id,
                prior_state=prior,
                new_state=PlanStatus.NO_TRADE_MANUAL_PAUSE.value,
                reason_code="MANUAL_ENTRY_PAUSE",
                actor=actor,
                observed_values={"reason": reason},
                strategy_version=self._cfg.version,
                config_hash=self._cfg.config_hash,
            )
            s.commit()
            return self._serialize_plan_row(plan)

    # =========================================================================
    # 3. Intraday ORB, Trigger Evaluation, Atomic Reservation & Paper Entry Fill
    # =========================================================================

    def process_plan_trigger_and_fill(
        self,
        plan_id: str,
        *,
        session_bars: list[dict[str, Any]],
        trigger_bar_index: int,
        prior_same_slot_volumes: list[dict[str, Any]],
        post_trigger_tick: dict[str, Any] | None = None,
        post_trigger_1m_bar: dict[str, Any] | None = None,
        next_15m_bar: dict[str, Any] | None = None,
        trade_ticks_up_to_trigger: list[dict[str, Any]] | None = None,
        quote_spread_pct: Decimal | None = None,
        market_regime: str = "RISK_ON",
        worker_id: str = "worker-default",
        close_series_override: dict[str, dict[date, Decimal]] | None = None,
        simulate_crash_after_trigger: bool = False,
        slippage_multiplier: Decimal = Decimal("1.0"),
        costs_enabled: bool = True,
    ) -> dict[str, Any]:
        """End-to-end deterministic ORB -> Trigger -> Risk/Stop/Targets -> Atomic Reservation -> Paper Entry Fill."""
        cfg = self._cfg

        # Phase A: Load plan, check global pause, persist Opening Range & evaluate Trigger
        try:
            with self._session_factory() as s:
                ctrl = _ensure_control_row(s, cfg)
                if ctrl.mode != MonitorMode.RUNNING.value:
                    return {"filled": False, "plan_status": PlanStatus.NO_TRADE_MANUAL_PAUSE.value, "reason_codes": ["MANUAL_ENTRY_PAUSE"]}

                plan = s.get(TradingPlanSnapshot, plan_id)
                if plan is None:
                    raise ValueError(f"Plan '{plan_id}' not found.")

                # Recovery check: already filled? Idempotently return existing position!
                existing_pos = s.scalar(select(TradingPaperPosition).where(TradingPaperPosition.source_plan_id == plan.id))
                if existing_pos is not None:
                    return {"filled": True, "idempotent_reused": True, "position_id": existing_pos.id, "plan_status": plan.plan_status}

                if plan.plan_status in TERMINAL_PLAN_STATUSES:
                    return {"filled": False, "plan_status": plan.plan_status, "reason_codes": json.loads(plan.reason_codes_json or "[]")}

                schedule = resolve_effective_cost_schedule(s, trade_date=plan.session_date)

                # Compute & persist Opening Range (idempotent on plan_id!)
                orb = compute_opening_range(session_date=plan.session_date, bars=session_bars, tick_size=plan.tick_size, cfg=cfg)
                existing_orb = s.scalar(select(TradingOpeningRange).where(TradingOpeningRange.plan_id == plan.id))
                if existing_orb is None:
                    s.add(
                        TradingOpeningRange(
                            plan_id=plan.id,
                            security_id=plan.security_id,
                            symbol=plan.symbol,
                            session_date=plan.session_date,
                            orh=orb["orh"],
                            orl=orb["orl"],
                            total_volume=orb["total_volume"],
                            bar_count=orb["bar_count"],
                            source_type=orb["source_type"],
                            completeness_status=orb["completeness_status"],
                            tick_size=plan.tick_size,
                            constituent_bar_ids_json=json.dumps(orb.get("constituent_bar_ids") or []),
                        )
                    )
                    s.flush()

                if plan.plan_status in {PlanStatus.WAITING_FOR_SESSION.value, PlanStatus.PREOPEN_REVALIDATION.value}:
                    validate_plan_transition(plan.plan_status, PlanStatus.WAITING_FOR_OPENING_RANGE.value)
                    plan.plan_status = PlanStatus.WAITING_FOR_OPENING_RANGE.value
                if plan.plan_status == PlanStatus.WAITING_FOR_OPENING_RANGE.value and orb["completeness_status"] == "COMPLETE":
                    validate_plan_transition(plan.plan_status, PlanStatus.WAITING_FOR_TRIGGER.value)
                    plan.plan_status = PlanStatus.WAITING_FOR_TRIGGER.value

                trig_bar = session_bars[trigger_bar_index]
                trig_eval = evaluate_intraday_trigger_bar(
                    session_date=plan.session_date,
                    breakout_level=plan.breakout_level or Decimal("0"),
                    prior_close=plan.prior_close or Decimal("0"),
                    tick_size=plan.tick_size,
                    opening_range=orb,
                    trigger_bar=trig_bar,
                    session_bars_up_to_trigger=session_bars[: trigger_bar_index + 1],
                    prior_same_slot_volumes=prior_same_slot_volumes,
                    post_trigger_tick=post_trigger_tick,
                    post_trigger_1m_bar=post_trigger_1m_bar,
                    next_15m_bar=next_15m_bar,
                    schedule=schedule,
                    cfg=cfg,
                    trade_ticks_up_to_trigger=trade_ticks_up_to_trigger,
                    quote_spread_pct=quote_spread_pct,
                    market_regime=market_regime,
                    slippage_multiplier=slippage_multiplier,
                )

                obs_id = str(trig_bar.get("bar_id") or trig_bar["bar_end"])
                obs_ts_raw = trig_bar["bar_end"]
                obs_ts = datetime.fromisoformat(obs_ts_raw.replace("Z", "+00:00")) if isinstance(obs_ts_raw, str) else obs_ts_raw

                # Persist trigger evaluation idempotently
                if s.scalar(
                    select(TradingTriggerEvaluation.id).where(
                        TradingTriggerEvaluation.plan_id == plan.id,
                        TradingTriggerEvaluation.observation_id == obs_id,
                        TradingTriggerEvaluation.evaluator_version == cfg.version,
                    )
                ) is None:
                    vw = trig_eval.get("vwap") or {}
                    sr = trig_eval.get("stod_rvol") or {}
                    fl = trig_eval.get("fill") or {}
                    s.add(
                        TradingTriggerEvaluation(
                            plan_id=plan.id,
                            observation_id=obs_id,
                            observation_timestamp=obs_ts,
                            entry_trigger=trig_eval["entry_trigger"],
                            trigger_bar_close=trig_eval.get("trigger_bar_close"),
                            executable_reference_price=fl.get("paper_fill_reference"),
                            session_vwap=vw.get("vwap"),
                            vwap_provenance=vw.get("provenance", "VWAP_UNKNOWN"),
                            stod_rvol=sr.get("stod_rvol"),
                            stod_baseline_median_vol=sr.get("baseline_median"),
                            stod_sample_count=int(sr.get("sample_count") or 0),
                            gap_from_prev_close_pct=trig_eval.get("gap_from_prev_close_pct"),
                            pct_above_breakout=trig_eval.get("pct_above_breakout"),
                            trigger_outcome=trig_eval["recommended_plan_status"],
                            reason_codes_json=json.dumps(trig_eval["reason_codes"]),
                            gate_results_json=json.dumps(trig_eval["gates"], default=str),
                            evaluator_version=cfg.version,
                        )
                    )

                if not trig_eval["triggered"]:
                    rec_st = trig_eval["recommended_plan_status"]
                    if rec_st != plan.plan_status:
                        validate_plan_transition(plan.plan_status, rec_st)
                        prior_s = plan.plan_status
                        plan.plan_status = rec_st
                        plan.primary_reason_code = trig_eval["reason_codes"][0] if trig_eval["reason_codes"] else None
                        plan.reason_codes_json = json.dumps(trig_eval["reason_codes"])
                        _append_state_event(
                            s,
                            idempotency_key=f"plan_notrig:{plan.id}:{obs_id}:{rec_st}",
                            entity_type="PLAN",
                            entity_id=plan.id,
                            prior_state=prior_s,
                            new_state=rec_st,
                            reason_code=plan.primary_reason_code or rec_st,
                            source_timestamp=obs_ts,
                            strategy_version=cfg.version,
                            config_hash=cfg.config_hash,
                        )
                    s.commit()
                    return {"filled": False, "plan_status": plan.plan_status, "reason_codes": trig_eval["reason_codes"], "trigger_eval": trig_eval}

                # Trigger CONFIRMED! Transition plan -> TRIGGER_CONFIRMED (still NOT a fill!)
                if plan.plan_status != PlanStatus.TRIGGER_CONFIRMED.value:
                    validate_plan_transition(plan.plan_status, PlanStatus.TRIGGER_CONFIRMED.value)
                    prior_s = plan.plan_status
                    plan.plan_status = PlanStatus.TRIGGER_CONFIRMED.value
                    plan.entry_trigger_price = trig_eval["entry_trigger"]
                    _append_state_event(
                        s,
                        idempotency_key=f"plan_trig_ok:{plan.id}",
                        entity_type="PLAN",
                        entity_id=plan.id,
                        prior_state=prior_s,
                        new_state=PlanStatus.TRIGGER_CONFIRMED.value,
                        reason_code="TRIGGER_CONFIRMED",
                        source_timestamp=obs_ts,
                        observed_values={"entry_trigger": float(trig_eval["entry_trigger"])},
                        strategy_version=cfg.version,
                        config_hash=cfg.config_hash,
                    )
                s.commit()

                # Capture plain data needed for Risk/Sizing & Atomic Reservation
                fill_info = trig_eval["fill"]
                fill_px = _dec(fill_info["simulated_fill_price"])
                p_sec_id = plan.security_id
                p_sym = plan.symbol
                p_sec_grp = plan.sector_group
                p_sess = plan.session_date
                p_bk = plan.breakout_level or fill_px
                p_tick = plan.tick_size
                p_ovh = plan.overhead_reference_price
                p_med_vol = plan.median_20d_daily_volume
                p_orl = _dec(orb["orl"])
                ctrl_risk_pct = ctrl.risk_per_trade_pct
                pstate_pre = compute_portfolio_state(s, cfg=cfg)
        except SQLAlchemyError as exc:
            raise PortfolioDatabaseUnavailableError(f"Database unavailable; new paper fill blocked: {type(exc).__name__}") from exc

        # Crash simulation hook (Section 19.2: worker crashes AFTER TRIGGER_CONFIRMED and BEFORE fill!)
        if simulate_crash_after_trigger:
            raise RuntimeError(f"Simulated worker crash after TRIGGER_CONFIRMED before fill (plan_id={plan_id})")

        # Phase B: Structural Stop, Targets & Exact Integer Sizing
        risk_res = compute_structural_stop_and_targets(
            entry_price=fill_px,
            breakout_level=p_bk,
            orl=p_orl,
            tick_size=p_tick,
            overhead_resistance_price=p_ovh,
            schedule=schedule,
            cfg=cfg,
            costs_enabled=costs_enabled,
            slippage_multiplier=slippage_multiplier,
        )
        if not risk_res["valid"]:
            with self._session_factory() as s:
                pl = s.get(TradingPlanSnapshot, plan_id)
                assert pl is not None
                new_st = risk_res["recommended_plan_status"]
                validate_plan_transition(pl.plan_status, new_st)
                pl.plan_status = new_st
                pl.primary_reason_code = risk_res["reason_codes"][0]
                pl.reason_codes_json = json.dumps(risk_res["reason_codes"])
                pl.planned_stop_price = risk_res["stop_price"]
                pl.stop_driver = risk_res["stop_driver"]
                pl.stop_distance_pct = risk_res["stop_distance_pct"]
                pl.realistic_net_r = risk_res["realistic_net_r"]
                s.commit()
            return {"filled": False, "plan_status": new_st, "reason_codes": risk_res["reason_codes"], "risk": risk_res}

        entry_iv_vol = int(session_bars[trigger_bar_index].get("volume") or 0)
        size_res = compute_position_sizing(
            equity_inr=pstate_pre["equity_inr"],
            available_cash_inr=pstate_pre["cash_inr"],
            current_deployed_inr=pstate_pre["total_deployed_inr"],
            current_open_and_reserved_risk_inr=pstate_pre["total_risk_inr"],
            entry_price=fill_px,
            stop_price=risk_res["stop_price"],
            median_20d_daily_volume=p_med_vol,
            entry_interval_volume=entry_iv_vol,
            schedule=schedule,
            cfg=cfg,
            configured_risk_pct=ctrl_risk_pct,
            costs_enabled=costs_enabled,
        )
        if not size_res["approved"]:
            with self._session_factory() as s:
                pl = s.get(TradingPlanSnapshot, plan_id)
                assert pl is not None
                new_st = PlanStatus.NO_TRADE_LIQUIDITY.value if "NO_TRADE_LIQUIDITY" in size_res["reason_codes"] else PlanStatus.NO_TRADE_PORTFOLIO_LIMIT.value
                validate_plan_transition(pl.plan_status, new_st)
                pl.plan_status = new_st
                pl.primary_reason_code = size_res["reason_codes"][0]
                pl.reason_codes_json = json.dumps(size_res["reason_codes"])
                s.commit()
            return {"filled": False, "plan_status": new_st, "reason_codes": size_res["reason_codes"], "sizing": size_res}

        # Phase C: Atomic Portfolio Reservation (Prevents Concurrent Double Allocation Across Parallel Workers!)
        resv = acquire_atomic_portfolio_reservation(
            self._session_factory,
            plan_id=plan_id,
            security_id=p_sec_id,
            symbol=p_sym,
            sector_group=p_sec_grp,
            session_date=p_sess,
            planned_qty=size_res["planned_qty"],
            planned_capital_inr=size_res["planned_capital_inr"],
            planned_risk_inr=size_res["planned_risk_inr"],
            cfg=cfg,
            worker_id=worker_id,
            close_series_override=close_series_override,
        )
        if not resv["approved"]:
            with self._session_factory() as s:
                pl = s.get(TradingPlanSnapshot, plan_id)
                assert pl is not None
                if pl.plan_status not in TERMINAL_PLAN_STATUSES:
                    validate_plan_transition(pl.plan_status, PlanStatus.NO_TRADE_PORTFOLIO_LIMIT.value)
                    pl.plan_status = PlanStatus.NO_TRADE_PORTFOLIO_LIMIT.value
                    pl.primary_reason_code = resv["reason_codes"][0]
                    pl.reason_codes_json = json.dumps(resv["reason_codes"])
                    _append_state_event(
                        s,
                        idempotency_key=f"plan_port_rej:{pl.id}:{resv['reason_codes'][0]}",
                        entity_type="PLAN",
                        entity_id=pl.id,
                        prior_state=PlanStatus.TRIGGER_CONFIRMED.value,
                        new_state=PlanStatus.NO_TRADE_PORTFOLIO_LIMIT.value,
                        reason_code=resv["reason_codes"][0],
                        observed_values=resv,
                        strategy_version=cfg.version,
                        config_hash=cfg.config_hash,
                    )
                    s.commit()
            return {"filled": False, "plan_status": PlanStatus.NO_TRADE_PORTFOLIO_LIMIT.value, "reason_codes": resv["reason_codes"], "reservation": resv}

        # Phase D: Persist Simulated Entry Fill & Open Paper Position
        with self._session_factory() as s:
            pl = s.get(TradingPlanSnapshot, plan_id)
            assert pl is not None
            pl.stop_driver = risk_res["stop_driver"]
            pl.stop_distance_pct = risk_res["stop_distance_pct"]
            pl.realistic_net_r = risk_res["realistic_net_r"]
            pl.estimated_round_trip_cost_inr = size_res["estimated_round_trip_cost_inr"]
            pstate_now = compute_portfolio_state(s, cfg=cfg)
            rec = record_paper_entry_fill(
                s,
                plan=pl,
                fill_info=fill_info,
                stop_price=risk_res["stop_price"],
                quantity=size_res["planned_qty"],
                equity_at_entry_inr=pstate_now["equity_inr"],
                schedule=schedule,
                cfg=cfg,
                correlation_snapshot=resv.get("correlations"),
                costs_enabled=costs_enabled,
            )
            self._capture_portfolio_snapshot(s, p_sess)
            s.commit()
            pos = rec["position"]
            return {
                "filled": True,
                "idempotent_reused": rec["idempotent_reused"],
                "plan_id": pl.id,
                "plan_status": pl.plan_status,
                "position_id": pos.id,
                "symbol": pos.symbol,
                "qty": pos.original_qty,
                "fill_price": float(pos.avg_fill_price),
                "stop_price": float(pos.active_stop),
                "target_1": float(pos.target_1),
                "target_2": _f(pos.target_2),
                "entry_risk_inr": float(pos.entry_risk_inr),
                "entry_charges_inr": float(pos.entry_charges_inr),
            }

    # =========================================================================
    # 4. Global Pause / Kill-Switch & Operational Health (Section 15.3)
    # =========================================================================

    def set_monitor_mode(
        self,
        mode: str,
        *,
        actor: str,
        reason: str,
        feed_healthy: bool = True,
    ) -> dict[str, Any]:
        """Authenticated global paper pause/resume control with mandatory health verification on resume."""
        if mode not in {m.value for m in MonitorMode}:
            raise ValueError(f"Unsupported monitor mode '{mode}'.")
        if not actor.strip() or not reason.strip():
            raise ValueError("Authenticated actor and non-empty reason are required.")

        with self._session_factory() as s:
            ctrl = _ensure_control_row(s, self._cfg)
            prior = ctrl.mode
            health = {
                "database": "CONNECTED",
                "market_feed": "HEALTHY" if feed_healthy else "DEGRADED",
                "clock_utc": _utcnow().isoformat(),
            }
            if mode == MonitorMode.RUNNING.value and not feed_healthy:
                raise ValueError("Cannot resume to RUNNING while market feed health check is degraded.")

            ctrl.mode = mode
            ctrl.reason = reason
            ctrl.updated_by = actor
            ctrl.last_health_check_json = json.dumps(health)

            # If DATA_DEGRADED, mark open positions' valuation as STALE (Section 9.1 & 15.3)!
            if mode in {MonitorMode.DATA_DEGRADED.value, MonitorMode.PAUSE_ALL_SIMULATION.value}:
                for p in s.scalars(select(TradingPaperPosition).where(TradingPaperPosition.status.in_(OPEN_POSITION_STATUSES))).all():
                    p.mark_freshness_status = "STALE"

            _append_state_event(
                s,
                idempotency_key=f"ctrl:{mode}:{int(_utcnow().timestamp() * 1000)}",
                entity_type="CONTROL",
                entity_id="GLOBAL",
                prior_state=prior,
                new_state=mode,
                reason_code="MANUAL_ENTRY_PAUSE" if mode != MonitorMode.RUNNING.value else "MONITOR_RESUMED",
                actor=actor,
                observed_values={"reason": reason, "health": health},
                strategy_version=self._cfg.version,
                config_hash=self._cfg.config_hash,
            )
            s.commit()
            return {
                "mode": ctrl.mode,
                "prior_mode": prior,
                "updated_by": actor,
                "reason": reason,
                "health": health,
                "updated_at": ctrl.updated_at.isoformat(),
            }

    def start_or_recover_session_monitor(self, session_date: date, *, actor: str = "SYSTEM") -> dict[str, Any]:
        """Idempotent monitor start/recovery checking unfinished TRIGGER_CONFIRMED plans and open positions."""
        with self._session_factory() as s:
            ctrl = _ensure_control_row(s, self._cfg)
            ensure_default_cost_schedule(s)
            plans = s.scalars(select(TradingPlanSnapshot).where(TradingPlanSnapshot.session_date == session_date)).all()
            pending_triggers = [p.id for p in plans if p.plan_status == PlanStatus.TRIGGER_CONFIRMED.value]
            active_plans = [p.id for p in plans if p.plan_status not in TERMINAL_PLAN_STATUSES]
            open_pos = s.scalars(select(TradingPaperPosition).where(TradingPaperPosition.status.in_(OPEN_POSITION_STATUSES))).all()
            ctrl.last_bar_watermark = _utcnow()
            mode_val = ctrl.mode
            total_plans_cnt = len(plans)
            open_pos_cnt = len(open_pos)
            s.commit()
        return {
            "session_date": session_date.isoformat(),
            "monitor_mode": mode_val,
            "paper_trading_only": True,
            "live_order_execution_enabled": False,
            "total_plans_for_session": total_plans_cnt,
            "active_plans_count": len(active_plans),
            "pending_recovery_trigger_plans": pending_triggers,
            "open_paper_positions_count": open_pos_cnt,
        }

    def get_session_health(self, session_date: date) -> dict[str, Any]:
        with self._session_factory() as s:
            ctrl = _ensure_control_row(s, self._cfg)
            plans = s.scalars(select(TradingPlanSnapshot).where(TradingPlanSnapshot.session_date == session_date)).all()
            counts: dict[str, int] = {}
            for p in plans:
                counts[p.plan_status] = counts.get(p.plan_status, 0) + 1
            return {
                "session_date": session_date.isoformat(),
                "monitor_mode": ctrl.mode,
                "paper_trading_only": True,
                "live_order_execution_enabled": False,
                "feed_health": "DEGRADED" if ctrl.mode == MonitorMode.DATA_DEGRADED.value else "HEALTHY",
                "candidate_plan_count": len(plans),
                "plan_status_counts": counts,
                "last_bar_watermark": ctrl.last_bar_watermark.isoformat() if ctrl.last_bar_watermark else None,
                "config_hash": self._cfg.config_hash,
                "strategy_version": self._cfg.version,
            }

    # =========================================================================
    # 5. Read Queries, Portfolio Snapshots, Trade Journal & Performance
    # =========================================================================

    def _capture_portfolio_snapshot(self, session: Session, session_date: date) -> TradingPortfolioSnapshot:
        ps = compute_portfolio_state(session, cfg=self._cfg)
        snap = TradingPortfolioSnapshot(
            session_date=session_date,
            reference_capital_inr=ps["reference_capital_inr"],
            equity_inr=ps["equity_inr"],
            cash_inr=ps["cash_inr"],
            deployed_capital_inr=ps["total_deployed_inr"],
            deployed_pct=ps["deployed_pct"],
            cash_reserve_pct=ps["cash_reserve_pct"],
            open_risk_inr=ps["open_risk_inr"],
            reserved_risk_inr=ps["reserved_risk_inr"],
            open_risk_pct=ps["open_risk_pct"],
            open_position_count=ps["open_position_count"],
            sector_exposure_json=json.dumps(ps["sector_counts"]),
            risk_limit_breached=ps["risk_limit_breached"],
        )
        session.add(snap)
        session.flush()
        return snap

    def get_portfolio_summary(self) -> dict[str, Any]:
        with self._session_factory() as s:
            ctrl = _ensure_control_row(s, self._cfg)
            sched = resolve_effective_cost_schedule(s, trade_date=date.today())
            ps = compute_portfolio_state(s, cfg=self._cfg)
            return {
                "paper_trading_only": True,
                "live_order_execution_enabled": False,
                "monitor_mode": ctrl.mode,
                "reference_capital_inr": float(ps["reference_capital_inr"]),
                "equity_inr": float(ps["equity_inr"]),
                "cash_inr": float(ps["cash_inr"]),
                "deployed_capital_inr": float(ps["total_deployed_inr"]),
                "deployed_pct": float(ps["deployed_pct"]),
                "cash_reserve_pct": float(ps["cash_reserve_pct"]),
                "open_risk_inr": float(ps["open_risk_inr"]),
                "reserved_risk_inr": float(ps["reserved_risk_inr"]),
                "total_risk_inr": float(ps["total_risk_inr"]),
                "open_risk_pct": float(ps["open_risk_pct"]),
                "realized_net_pnl_inr": float(ps["realized_net_pnl_inr"]),
                "unrealized_net_pnl_inr": float(ps["unrealized_net_pnl_inr"]),
                "open_position_count": ps["open_position_count"],
                "active_reservation_count": ps["active_reservation_count"],
                "max_concurrent_positions": int(self._cfg.capital_and_risk.get("max_concurrent_positions", 3)),
                "max_open_risk_pct": float(self._cfg.capital_and_risk.get("max_open_portfolio_risk_pct", 1.0)),
                "max_deployed_pct": float(self._cfg.capital_and_risk.get("max_capital_deployed_pct", 75.0)),
                "min_cash_reserve_pct": float(self._cfg.capital_and_risk.get("minimum_cash_reserve_pct", 25.0)),
                "sector_exposure": ps["sector_counts"],
                "risk_limit_breached": ps["risk_limit_breached"],
                "exit_blocked_symbols": ps["exit_blocked_symbols"],
                "cost_schedule": {
                    "schedule_id": sched.schedule_id,
                    "schedule_version": sched.schedule_version,
                    "cost_label": sched.cost_label,
                    "verification_status": sched.verification_status,
                },
                "data_freshness": "STALE" if ctrl.mode in {MonitorMode.DATA_DEGRADED.value, MonitorMode.PAUSE_ALL_SIMULATION.value} else "FRESH",
            }

    def _serialize_plan_row(self, p: TradingPlanSnapshot) -> dict[str, Any]:
        return {
            "plan_id": p.id,
            "security_id": p.security_id,
            "symbol": p.symbol,
            "company_name": p.company_name,
            "index_memberships": json.loads(p.index_memberships_json or "[]"),
            "sector_group": p.sector_group,
            "source_scan_session": p.source_scan_session.isoformat(),
            "session_date": p.session_date.isoformat(),
            "strategy_id": p.strategy_id,
            "strategy_version": p.strategy_version,
            "phase3_score": _f(p.phase3_score),
            "phase3_rank": p.phase3_rank,
            "phase3_state": p.phase3_state,
            "phase4_clearance": p.phase4_clearance,
            "breakout_type": p.breakout_type,
            "breakout_level": _f(p.breakout_level),
            "prior_close": _f(p.prior_close),
            "tick_size": float(p.tick_size),
            "overhead_reference_price": _f(p.overhead_reference_price),
            "plan_status": p.plan_status,
            "primary_reason_code": p.primary_reason_code,
            "reason_codes": json.loads(p.reason_codes_json or "[]"),
            "explanation": p.explanation,
            "entry_trigger_price": _f(p.entry_trigger_price),
            "planned_entry_price": _f(p.planned_entry_price),
            "planned_stop_price": _f(p.planned_stop_price),
            "stop_driver": p.stop_driver,
            "stop_distance_pct": _f(p.stop_distance_pct),
            "planned_target_1": _f(p.planned_target_1),
            "planned_target_2": _f(p.planned_target_2),
            "realistic_net_r": _f(p.realistic_net_r),
            "planned_qty": p.planned_qty,
            "planned_risk_inr": _f(p.planned_risk_inr),
            "planned_capital_inr": _f(p.planned_capital_inr),
            "estimated_round_trip_cost_inr": _f(p.estimated_round_trip_cost_inr),
            "superseded_by_plan_id": p.superseded_by_plan_id,
            "config_hash": p.config_hash,
            "created_at": p.created_at.isoformat(),
        }

    def _serialize_position_row(self, p: TradingPaperPosition) -> dict[str, Any]:
        return {
            "position_id": p.id,
            "source_plan_id": p.source_plan_id,
            "security_id": p.security_id,
            "symbol": p.symbol,
            "sector_group": p.sector_group,
            "entry_session": p.entry_session.isoformat(),
            "entry_timestamp": p.entry_timestamp.isoformat(),
            "status": p.status,
            "original_qty": p.original_qty,
            "open_qty": p.open_qty,
            "avg_fill_price": float(p.avg_fill_price),
            "breakout_level": float(p.breakout_level),
            "active_stop": float(p.active_stop),
            "target_1": float(p.target_1),
            "target_2": _f(p.target_2),
            "target_1_hit": p.target_1_hit,
            "entry_risk_inr": float(p.entry_risk_inr),
            "current_open_risk_inr": float(p.current_open_risk_inr),
            "entry_capital_inr": float(p.entry_capital_inr),
            "entry_charges_inr": float(p.entry_charges_inr),
            "entry_slippage_inr": float(p.entry_slippage_inr),
            "holding_session_count": p.holding_session_count,
            "max_exit_session": p.max_exit_session.isoformat(),
            "last_mark_price": _f(p.last_mark_price),
            "last_mark_timestamp": p.last_mark_timestamp.isoformat() if p.last_mark_timestamp else None,
            "mark_freshness_status": p.mark_freshness_status,
            "exitability_status": p.exitability_status,
            "realized_gross_pnl_inr": float(p.realized_gross_pnl_inr),
            "realized_costs_inr": float(p.realized_costs_inr),
            "realized_slippage_inr": float(p.realized_slippage_inr),
            "realized_net_pnl_inr": float(p.realized_net_pnl_inr),
            "unrealized_gross_pnl_inr": _f(p.unrealized_gross_pnl_inr),
            "unrealized_net_pnl_inr": _f(p.unrealized_net_pnl_inr),
            "cost_schedule_version": p.cost_schedule_version,
            "closed_at": p.closed_at.isoformat() if p.closed_at else None,
        }
