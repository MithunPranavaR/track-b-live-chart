"""Phase 4 Five-Session Corporate Event Calendar & Entry Clearance Policy (Section 5)."""
from __future__ import annotations

from datetime import date
from typing import Any

from app.market_features.contracts import PriceBasis
from app.research.config import Phase4Config
from app.research.contracts import ClearanceState, EventType, RiskSeverity
from app.services.nse_swing.calendar_service import default_calendar


def compute_exposed_session(scheduled_date: date, scheduled_time_ist: str | None) -> date:
    """Map an after-market-close (>= 15:30 IST) or non-trading-day event to the next tradable NSE session."""
    d = scheduled_date
    if not default_calendar.get_session_info(d).is_trading_day:
        return default_calendar.add_trading_sessions(d, 1)
    if scheduled_time_ist:
        try:
            parts = scheduled_time_ist.strip().split(":")
            hh = int(parts[0])
            mm = int(parts[1]) if len(parts) > 1 else 0
            if (hh, mm) >= (15, 30):
                return default_calendar.add_trading_sessions(d, 1)
        except (ValueError, IndexError):
            pass
    return d


def evaluate_event_calendar_clearance(
    *,
    session_date: date,
    calendar_events: list[dict[str, Any]],
    calendar_sources_complete: bool,
    price_basis: str | None,
    cfg: Phase4Config,
) -> dict[str, Any]:
    """Evaluate backward/forward 5 NSE trading-session calendar & holding-window risk policy.

    Rules (Section 5.3 & 10.2):
    - Uses official NSE trading calendar (weekends & NSE holidays do NOT count as holding sessions!).
    - Verified quarterly/annual results within holding window (+1/-1 session buffer) -> BLOCK_NEW_LONG!
    - After-market-close results map to the next tradable session so overnight gap risk is caught.
    - Tentative / uncertain material event date -> REVIEW_REQUIRED (`EVENT_DATE_UNCERTAIN`), NOT safe!
    - Board meeting without results or high-risk agenda -> WARN (`BOARD_MEETING_WITHIN_HOLDING_WINDOW`).
    - Cancelled / superseded calendar dates are preserved for history but do NOT trigger active blocks!
    - Missing/stale authoritative calendar source -> DATA_INCOMPLETE (`EVENT_CALENDAR_SOURCE_INCOMPLETE`).
    - Unverified corporate action price basis -> DATA_INCOMPLETE (`ACTION_ADJUSTMENT_UNVERIFIED`).
    """
    cal_cfg = cfg.calendar
    fwd = int(cal_cfg.get("forward_trading_sessions", 5))
    bwd = int(cal_cfg.get("backward_trading_sessions", 5))
    res_cfg = cal_cfg.get("results_within_holding_window") or {}
    buf_before = int(res_cfg.get("buffer_sessions_before", 1))
    buf_after = int(res_cfg.get("buffer_sessions_after", 1))

    # Next 5 NSE trading sessions (holding window) + backward 5 sessions
    window_start = default_calendar.add_trading_sessions(session_date, -bwd)
    holding_start = session_date
    holding_end = default_calendar.add_trading_sessions(session_date, fwd)
    results_block_start = default_calendar.add_trading_sessions(session_date, -buf_after)
    results_block_end = default_calendar.add_trading_sessions(holding_end, buf_before)

    reasons: list[str] = []
    upcoming_active: list[dict[str, Any]] = []
    history_events: list[dict[str, Any]] = []
    results_blackout = False
    uncertain_date = False
    board_meeting_warn = False
    high_corp_action_review = False

    results_types = {
        EventType.RESULTS_DATE_SCHEDULED.value,
        EventType.QUARTERLY_OR_ANNUAL_RESULTS.value,
        "RESULTS",
        "QUARTERLY_RESULTS",
    }
    high_risk_agenda_keywords = ("result", "merger", "demerger", "delisting", "insolvency", "open offer", "qip", "preferential", "restructuring")

    for ev in calendar_events:
        st = str(ev.get("calendar_status") or "SCHEDULED").upper()
        s_date = ev["scheduled_date"]
        if isinstance(s_date, str):
            s_date = date.fromisoformat(s_date[:10])
        exposed = ev.get("effective_exposed_session")
        if isinstance(exposed, str):
            exposed = date.fromisoformat(exposed[:10])
        elif not isinstance(exposed, date):
            exposed = compute_exposed_session(s_date, ev.get("scheduled_time_ist"))

        rec_out = {
            "event_type": ev.get("event_type"),
            "purpose": ev.get("purpose", ""),
            "scheduled_date": s_date.isoformat(),
            "scheduled_time_ist": ev.get("scheduled_time_ist"),
            "effective_exposed_session": exposed.isoformat(),
            "precision": ev.get("precision", "DATE_ONLY"),
            "calendar_status": st,
            "source_code": ev.get("source_code"),
        }

        if exposed < holding_start and exposed >= window_start:
            history_events.append(rec_out)
        if st in {"CANCELLED", "SUPERSEDED"}:
            # Preserved in timeline/audit, does NOT trigger active entry block!
            continue

        if exposed >= holding_start:
            upcoming_active.append(rec_out)

        etype = str(ev.get("event_type") or "").upper()
        purpose_low = str(ev.get("purpose") or "").lower()
        precision = str(ev.get("precision") or "DATE_ONLY").upper()

        is_results = (etype in results_types) or ("result" in purpose_low and etype == EventType.BOARD_MEETING_SCHEDULED.value)

        if is_results and (results_block_start <= exposed <= results_block_end):
            if precision == "TENTATIVE":
                uncertain_date = True
                if "EVENT_DATE_UNCERTAIN" not in reasons:
                    reasons.append("EVENT_DATE_UNCERTAIN")
            else:
                results_blackout = True
                if "EVENT_RESULTS_WITHIN_HOLDING_WINDOW" not in reasons:
                    reasons.append("EVENT_RESULTS_WITHIN_HOLDING_WINDOW")
        elif etype == EventType.BOARD_MEETING_SCHEDULED.value and (holding_start <= exposed <= holding_end):
            if any(k in purpose_low for k in high_risk_agenda_keywords):
                high_corp_action_review = True
                if "EVENT_DATE_UNCERTAIN" not in reasons:
                    reasons.append("EVENT_DATE_UNCERTAIN")
            else:
                board_meeting_warn = True
                if "BOARD_MEETING_WITHIN_HOLDING_WINDOW" not in reasons:
                    reasons.append("BOARD_MEETING_WITHIN_HOLDING_WINDOW")
        elif etype in {
            EventType.ACQUISITION_OR_MERGER_OR_DEMERGER.value,
            EventType.SCHEME_OR_COURT_APPROVAL_DATE.value,
        } and (holding_start <= exposed <= holding_end):
            high_corp_action_review = True
            if "EVENT_DATE_UNCERTAIN" not in reasons:
                reasons.append("EVENT_DATE_UNCERTAIN")

    upcoming_active.sort(key=lambda x: x["effective_exposed_session"])
    next_ev = upcoming_active[0] if upcoming_active else None

    # Resolve calendar clearance status
    ca_unverified = price_basis == PriceBasis.ACTION_ADJUSTMENT_UNVERIFIED.value
    if ca_unverified:
        reasons.append("ACTION_ADJUSTMENT_UNVERIFIED")

    if not calendar_sources_complete:
        reasons.append("EVENT_CALENDAR_SOURCE_INCOMPLETE")
        cal_cov_status = "INCOMPLETE"
        clearance = ClearanceState.DATA_INCOMPLETE.value
        risk_sev = RiskSeverity.MEDIUM.value
    elif ca_unverified:
        cal_cov_status = "COMPLETE"
        clearance = ClearanceState.DATA_INCOMPLETE.value
        risk_sev = RiskSeverity.HIGH.value
    elif results_blackout:
        cal_cov_status = "COMPLETE"
        clearance = ClearanceState.BLOCKED_NEW_LONG.value
        risk_sev = RiskSeverity.CRITICAL.value
    elif uncertain_date or high_corp_action_review:
        cal_cov_status = "COMPLETE"
        clearance = ClearanceState.REVIEW_REQUIRED.value
        risk_sev = RiskSeverity.HIGH.value
    elif board_meeting_warn:
        cal_cov_status = "COMPLETE"
        clearance = ClearanceState.CLEARED_WITH_WARNINGS.value
        risk_sev = RiskSeverity.LOW.value
    else:
        cal_cov_status = "COMPLETE"
        clearance = ClearanceState.CLEARED.value
        risk_sev = RiskSeverity.NONE.value

    return {
        "holding_window_start": holding_start,
        "holding_window_end": holding_end,
        "calendar_coverage_status": cal_cov_status,
        "calendar_sources_complete": calendar_sources_complete,
        "clearance_state": clearance,
        "results_blackout_triggered": results_blackout,
        "uncertain_date": uncertain_date,
        "board_meeting_warn": board_meeting_warn,
        "risk_severity": risk_sev,
        "reason_codes": reasons,
        "upcoming_events": upcoming_active,
        "recent_history_events": history_events,
        "next_event": next_ev,
    }
