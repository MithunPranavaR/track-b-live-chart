"""Phase 4 Exact 10-Point Catalyst & Positioning Scoring Engine & Clearance Resolver (Sections 10 & 11).

Non-negotiable Decimal arithmetic rules:
- Standard allocation: 4.0 (verified_catalyst) + 2.0 (event_calendar) + 2.0 (fno_positioning) + 2.0 (bulk_block_deals) = 10.0.
- Confirmed non-F&O stock ONLY: F&O = `NOT_APPLICABLE`, redistributed strictly within Category 7 ->
  5.0 (verified_catalyst) + 2.5 (event_calendar) + 2.5 (bulk_block_deals) = 10.0 (`FNO_NA_REDISTRIBUTED_V1`).
- F&O-eligible stock with missing/stale data -> `UNKNOWN` (NO redistribution, keeps final /100 score unresolved!).
- Complete source check with no relevant material catalyst -> exact `2.0 / 4.0` neutral (scaled to `2.5 / 5.0` if F&O N/A).
- Complete deal check with no reported bulk/block deals -> exact `1.0 / 2.0` neutral (scaled to `1.25 / 2.5` if F&O N/A).
- Missing/outage source -> `UNKNOWN` (NEVER 0, NEVER neutral!).
- Hard blocks (results in 5-session holding window, verified critical negative catalyst, governance block)
  ALWAYS produce `BLOCKED_NEW_LONG` regardless of how high the score is!
- F&O ban is `FNO_BAN_DERIVATIVES_ONLY` warning ONLY — NEVER blocks cash-equity purchase!
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.research.config import Phase4Config
from app.research.contracts import (
    ClearanceState,
    EventDirection,
    EventNovelty,
    EventStatus,
    EventType,
    ImpactHorizon,
    Materiality,
    Phase5HandoffAction,
    ReviewStatus,
    RiskSeverity,
    SourceTier,
)


def _q4(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.0001"))


def score_verified_catalyst(
    *,
    events: list[dict[str, Any]],
    news_sources_complete: bool,
    cfg: Phase4Config,
) -> dict[str, Any]:
    """Score Component 7A: Verified Catalyst Quality (4.0 raw points = 1 + 1 + 1 + 1)."""
    reasons: list[str] = []
    evidence_ids: list[str] = []

    if not news_sources_complete:
        return {
            "component_code": "verified_catalyst",
            "raw_max": Decimal("4.0000"),
            "raw_earned": None,
            "status": "UNKNOWN",
            "subcomponents": {},
            "evidence_ids": [],
            "reason_codes": ["CATALYST_SOURCE_INCOMPLETE"],
            "has_critical_negative_block": False,
            "has_review_required": False,
            "template": "CATALYST_SOURCE_INCOMPLETE",
        }

    # Filter out cancelled, superseded, unverified social rumours (Tier C)
    active_events: list[dict[str, Any]] = []
    saw_unverified_rumour = False
    for ev in events:
        if ev.get("event_status") in {EventStatus.CANCELLED.value, EventStatus.SUPERSEDED.value}:
            continue
        if ev.get("source_tier") == SourceTier.C.value or ev.get("event_type") == EventType.MEDIA_RUMOUR_UNVERIFIED.value:
            saw_unverified_rumour = True
            continue
        active_events.append(ev)

    if saw_unverified_rumour:
        reasons.append("UNVERIFIED_RUMOUR_IGNORED")

    # Separate calendar-only items (board meeting notice, results date notice) from material business/financial catalysts
    calendar_only_types = {
        EventType.BOARD_MEETING_SCHEDULED.value,
        EventType.RESULTS_DATE_SCHEDULED.value,
        EventType.AGM_OR_EGM_OR_SHAREHOLDER_MEETING.value,
        EventType.INVESTOR_OR_ANALYST_MEETING.value,
        EventType.RECORD_DATE_OR_BOOK_CLOSURE.value,
    }
    material_events = [
        e for e in active_events
        if e.get("event_type") not in calendar_only_types
        and e.get("materiality") not in {Materiality.NOT_MATERIAL.value, Materiality.LOW.value}
    ]

    # Check for critical/high negative blockers and review-required items across ALL active events
    has_neg_block = False
    has_review_req = False
    for ev in material_events:
        if ev.get("id"):
            evidence_ids.append(str(ev["id"]))
        if ev.get("direction") == EventDirection.NEGATIVE.value and ev.get("risk_severity") in {
            RiskSeverity.CRITICAL.value,
            RiskSeverity.HIGH.value,
        }:
            if ev.get("risk_severity") == RiskSeverity.CRITICAL.value or ev.get("event_type") in {
                EventType.ORDER_CANCELLATION_OR_LOSS.value,
                EventType.INSOLVENCY_OR_LIQUIDATION_OR_CIRP.value,
                EventType.DEBT_DEFAULT_OR_RESTRUCTURING.value,
            }:
                has_neg_block = True
                reasons.append("CATALYST_VERIFIED_NEGATIVE_BLOCK")
            else:
                has_review_req = True
                reasons.append("CATALYST_REVIEW_REQUIRED")
        elif ev.get("review_status") == ReviewStatus.NEEDS_REVIEW.value:
            has_review_req = True
            reasons.append("CATALYST_REVIEW_REQUIRED")

    if not material_events:
        # Complete authoritative source check with NO relevant material catalyst -> exact 2.0 / 4.0 neutral!
        reasons.append("CATALYST_NO_RELEVANT_EVENT_NEUTRAL")
        return {
            "component_code": "verified_catalyst",
            "raw_max": Decimal("4.0000"),
            "raw_earned": Decimal("2.0000"),
            "status": "AVAILABLE_NEUTRAL",
            "subcomponents": {
                "source_verification": 0.5,
                "materiality": 0.5,
                "direction_and_horizon": 0.5,
                "novelty_and_corroboration": 0.5,
            },
            "evidence_ids": [],
            "reason_codes": sorted(set(reasons)),
            "has_critical_negative_block": False,
            "has_review_required": False,
            "template": "CATALYST_NO_RELEVANT_EVENT_NEUTRAL",
        }

    # Select dominant event (negative critical/high takes precedence over positive!)
    def _ev_priority(e: dict[str, Any]) -> tuple[int, int]:
        is_neg = 0 if e.get("direction") == EventDirection.NEGATIVE.value else 1
        mat_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}.get(str(e.get("materiality")), 3)
        return (is_neg, mat_rank)

    dom = sorted(material_events, key=_ev_priority)[0]
    tier = dom.get("source_tier")
    mat = dom.get("materiality")
    direction = dom.get("direction")
    horizon = dom.get("impact_horizon")
    novelty = dom.get("novelty")
    corroborated = bool(dom.get("corroborated_by_primary"))

    # 1. Source verification (1.0 / 0.5 / 0.0)
    if tier in {SourceTier.A1.value, SourceTier.A2.value, SourceTier.A3.value}:
        p_src = Decimal("1.0")
    elif tier == SourceTier.B.value:
        p_src = Decimal(str(cfg.news_processing.get("secondary_source_score_points_allowed", 0.5)))
    else:
        p_src = Decimal("0.0")

    # 2. Materiality (1.0 / 0.5 / 0.0)
    if mat == Materiality.HIGH.value:
        p_mat = Decimal("1.0") if direction != EventDirection.NEGATIVE.value else Decimal("0.0")
    elif mat == Materiality.MEDIUM.value:
        p_mat = Decimal("0.5") if direction != EventDirection.NEGATIVE.value else Decimal("0.0")
    else:
        p_mat = Decimal("0.0")

    # 3. Direction & 1-5 session horizon (1.0 / 0.5 / 0.0)
    if direction == EventDirection.POSITIVE.value and horizon in {ImpactHorizon.ONE_TO_FIVE_SESSIONS.value, ImpactHorizon.INTRADAY.value}:
        p_dir = Decimal("1.0")
        reasons.append("CATALYST_VERIFIED_POSITIVE")
    elif direction == EventDirection.POSITIVE.value:
        p_dir = Decimal("0.5")
    elif direction in {EventDirection.MIXED.value, EventDirection.NEUTRAL.value}:
        p_dir = Decimal("0.5")
    else:
        p_dir = Decimal("0.0")

    # 4. Novelty & corroboration (1.0 / 0.5 / 0.0)
    if direction == EventDirection.NEGATIVE.value:
        p_nov = Decimal("0.0")
    elif novelty == EventNovelty.NEW.value and corroborated:
        p_nov = Decimal("1.0")
    elif novelty in {EventNovelty.UPDATE.value, EventNovelty.NEW.value}:
        p_nov = Decimal("0.5")
    else:
        p_nov = Decimal("0.0")

    # Check if price already extended post-announcement
    prx = dom.get("price_reaction") or {}
    if prx.get("move_extended"):
        reasons.append("CATALYST_MOVE_EXTENDED")

    earned = _q4(p_src + p_mat + p_dir + p_nov)
    return {
        "component_code": "verified_catalyst",
        "raw_max": Decimal("4.0000"),
        "raw_earned": earned,
        "status": "BLOCKED" if has_neg_block else ("REVIEW_REQUIRED" if has_review_req else "AVAILABLE"),
        "subcomponents": {
            "source_verification": float(p_src),
            "materiality": float(p_mat),
            "direction_and_horizon": float(p_dir),
            "novelty_and_corroboration": float(p_nov),
        },
        "evidence_ids": evidence_ids,
        "reason_codes": sorted(set(reasons)),
        "has_critical_negative_block": has_neg_block,
        "has_review_required": has_review_req,
        "template": "CATALYST_NEGATIVE_BLOCK" if has_neg_block else ("CATALYST_VERIFIED_POSITIVE" if earned >= Decimal("3.0") else "CATALYST_MIXED_OR_MODERATE"),
    }


def score_event_calendar(cal_res: dict[str, Any]) -> dict[str, Any]:
    """Score Component 7B: Event-Calendar Safety (2.0 raw points = 1.0 completeness + 1.0 holding-window safety)."""
    if not cal_res["calendar_sources_complete"]:
        return {
            "component_code": "event_calendar",
            "raw_max": Decimal("2.0000"),
            "raw_earned": None,
            "status": "UNKNOWN",
            "subcomponents": {"source_and_calendar_completeness": None, "holding_window_safety": None},
            "evidence_ids": [],
            "reason_codes": list(cal_res["reason_codes"]),
            "template": "EVENT_CALENDAR_INCOMPLETE",
        }

    if cal_res["results_blackout_triggered"]:
        return {
            "component_code": "event_calendar",
            "raw_max": Decimal("2.0000"),
            "raw_earned": Decimal("1.0000"),  # Completeness=1.0, holding_window_safety=0.0 -> BLOCKED_NEW_LONG!
            "status": "BLOCKED",
            "subcomponents": {"source_and_calendar_completeness": 1.0, "holding_window_safety": 0.0},
            "evidence_ids": [],
            "reason_codes": list(cal_res["reason_codes"]),
            "template": "EVENT_RESULTS_WITHIN_HOLDING_WINDOW",
        }

    if cal_res["uncertain_date"] or cal_res["clearance_state"] == ClearanceState.REVIEW_REQUIRED.value:
        return {
            "component_code": "event_calendar",
            "raw_max": Decimal("2.0000"),
            "raw_earned": None,  # Uncertain event date is UNKNOWN — prevents final clearance!
            "status": "REVIEW_REQUIRED",
            "subcomponents": {"source_and_calendar_completeness": 1.0, "holding_window_safety": None},
            "evidence_ids": [],
            "reason_codes": list(cal_res["reason_codes"]),
            "template": "EVENT_DATE_UNCERTAIN",
        }

    if cal_res["clearance_state"] == ClearanceState.DATA_INCOMPLETE.value:
        return {
            "component_code": "event_calendar",
            "raw_max": Decimal("2.0000"),
            "raw_earned": None,
            "status": "UNKNOWN",
            "subcomponents": {"source_and_calendar_completeness": 1.0, "holding_window_safety": None},
            "evidence_ids": [],
            "reason_codes": list(cal_res["reason_codes"]),
            "template": "ACTION_ADJUSTMENT_UNVERIFIED",
        }

    if cal_res["board_meeting_warn"]:
        # Informational non-results board meeting -> partial 0.5 safety + WARN (NOT blocked!)
        return {
            "component_code": "event_calendar",
            "raw_max": Decimal("2.0000"),
            "raw_earned": Decimal("1.5000"),
            "status": "AVAILABLE",
            "subcomponents": {"source_and_calendar_completeness": 1.0, "holding_window_safety": 0.5},
            "evidence_ids": [],
            "reason_codes": list(cal_res["reason_codes"]),
            "template": "BOARD_MEETING_WARNING",
        }

    return {
        "component_code": "event_calendar",
        "raw_max": Decimal("2.0000"),
        "raw_earned": Decimal("2.0000"),
        "status": "AVAILABLE",
        "subcomponents": {"source_and_calendar_completeness": 1.0, "holding_window_safety": 1.0},
        "evidence_ids": [],
        "reason_codes": list(cal_res["reason_codes"]),
        "template": "EVENT_CALENDAR_CLEAR",
    }


def score_fno_positioning(fno_res: dict[str, Any], cfg: Phase4Config) -> dict[str, Any]:
    """Score Component 7C: F&O Positioning (2.0 raw points = 1.2 same-contract quadrant + 0.8 basis/options)."""
    if fno_res["applicability"] == "NOT_APPLICABLE" and fno_res["status"] == "NOT_APPLICABLE":
        return {
            "component_code": "fno_positioning",
            "raw_max": Decimal("2.0000"),
            "raw_earned": None,
            "status": "NOT_APPLICABLE",
            "subcomponents": {},
            "evidence_ids": [],
            "reason_codes": list(fno_res["reason_codes"]),
            "template": "FNO_NOT_APPLICABLE_REDISTRIBUTED",
        }

    if fno_res["status"] != "AVAILABLE":
        # Eligible stock with missing/stale data -> UNKNOWN (NEVER NOT_APPLICABLE, NO redistribution!)
        return {
            "component_code": "fno_positioning",
            "raw_max": Decimal("2.0000"),
            "raw_earned": None,
            "status": "UNKNOWN",
            "subcomponents": {},
            "evidence_ids": [],
            "reason_codes": list(fno_res["reason_codes"]),
            "template": "FNO_DATA_MISSING",
        }

    q_pts_map = cfg.catalyst_positioning_score["components"]["fno_positioning"]["quadrant_points"]
    quad = fno_res["quadrant"]
    p_quad = Decimal(str(q_pts_map.get(quad, 0.6)))

    bv = fno_res.get("basis_option_verdict", "NEUTRAL")
    if bv == "SUPPORTIVE":
        p_basis = Decimal("0.8")
    elif bv == "ADVERSE":
        p_basis = Decimal("0.0")
    else:
        p_basis = Decimal("0.4")

    return {
        "component_code": "fno_positioning",
        "raw_max": Decimal("2.0000"),
        "raw_earned": _q4(p_quad + p_basis),
        "status": "AVAILABLE",
        "subcomponents": {
            "same_contract_futures_positioning": float(p_quad),
            "basis_and_option_context": float(p_basis),
        },
        "evidence_ids": [],
        "reason_codes": list(fno_res["reason_codes"]),
        "template": f"FNO_{quad}",
    }


def score_bulk_block_deals(deal_res: dict[str, Any]) -> dict[str, Any]:
    """Score Component 7D: Bulk/Block Deal Context (2.0 raw points = 1.0 direction + 1.0 significance)."""
    if not deal_res["deal_source_complete"] or deal_res["status"] == "DEAL_SOURCE_INCOMPLETE":
        return {
            "component_code": "bulk_block_deals",
            "raw_max": Decimal("2.0000"),
            "raw_earned": None,
            "status": "UNKNOWN",
            "subcomponents": {},
            "evidence_ids": [],
            "reason_codes": list(deal_res["reason_codes"]),
            "template": "DEAL_SOURCE_INCOMPLETE",
        }

    if deal_res["status"] == "NO_REPORTED_BULK_BLOCK_DEAL":
        return {
            "component_code": "bulk_block_deals",
            "raw_max": Decimal("2.0000"),
            "raw_earned": Decimal("1.0000"),  # Complete feed, no deals -> exact 0.5 + 0.5 = 1.0 neutral!
            "status": "AVAILABLE_NEUTRAL",
            "subcomponents": {"disclosed_net_deal_direction": 0.5, "deal_significance_and_quality": 0.5},
            "evidence_ids": [],
            "reason_codes": list(deal_res["reason_codes"]),
            "template": "NO_REPORTED_BULK_BLOCK_DEAL",
        }

    dv = deal_res["direction_verdict"]
    sv = deal_res["significance_verdict"]
    p_dir = Decimal("1.0") if dv == "NET_BUY" else (Decimal("0.5") if dv == "MIXED" else Decimal("0.0"))
    if sv == "UNKNOWN_DENOMINATOR":
        return {
            "component_code": "bulk_block_deals",
            "raw_max": Decimal("2.0000"),
            "raw_earned": None,
            "status": "UNKNOWN",
            "subcomponents": {"disclosed_net_deal_direction": float(p_dir), "deal_significance_and_quality": None},
            "evidence_ids": [],
            "reason_codes": list(deal_res["reason_codes"]),
            "template": "DEAL_DENOMINATOR_UNKNOWN",
        }
    p_sig = Decimal("1.0") if (sv == "MATERIAL" and dv != "NET_SELL") else (Decimal("0.5") if sv == "MODERATE" else Decimal("0.0"))

    return {
        "component_code": "bulk_block_deals",
        "raw_max": Decimal("2.0000"),
        "raw_earned": _q4(p_dir + p_sig),
        "status": "AVAILABLE",
        "subcomponents": {"disclosed_net_deal_direction": float(p_dir), "deal_significance_and_quality": float(p_sig)},
        "evidence_ids": [str(d.get("deal_external_id") or "") for d in deal_res.get("window_5d_deals", []) if d.get("deal_external_id")],
        "reason_codes": list(deal_res["reason_codes"]),
        "template": f"DEALS_{dv}_{sv}",
    }


def compute_phase4_category_and_clearance(
    *,
    events: list[dict[str, Any]],
    news_sources_complete: bool,
    calendar_res: dict[str, Any],
    fno_res: dict[str, Any],
    deal_res: dict[str, Any],
    governance_res: dict[str, Any],
    cfg: Phase4Config,
) -> dict[str, Any]:
    """Compute exact 10-point Category 7 score (with F&O N/A 5/2.5/2.5 redistribution) & final ClearanceState."""
    c_cat = score_verified_catalyst(events=events, news_sources_complete=news_sources_complete, cfg=cfg)
    c_cal = score_event_calendar(calendar_res)
    c_fno = score_fno_positioning(fno_res, cfg)
    c_deal = score_bulk_block_deals(deal_res)

    raw_comps = [c_cat, c_cal, c_fno, c_deal]
    is_fno_na = c_fno["status"] == "NOT_APPLICABLE"
    weight_profile_id = "FNO_NA_REDISTRIBUTED_V1" if is_fno_na else "STANDARD_10_PT_V1"
    scale_fac = Decimal("1.25") if is_fno_na else Decimal("1.00")

    effective_comps: list[dict[str, Any]] = []
    total_earned = Decimal("0")
    total_available = Decimal("0")
    total_unknown = Decimal("0")
    all_reasons: list[str] = []

    for c in raw_comps:
        all_reasons.extend(c["reason_codes"])
        if c["status"] == "NOT_APPLICABLE":
            eff_max = Decimal("0.0000")
            eff_earned = None
        else:
            eff_max = _q4(c["raw_max"] * scale_fac)
            eff_earned = _q4(c["raw_earned"] * scale_fac) if c["raw_earned"] is not None else None
            if eff_earned is not None:
                total_earned += eff_earned
                total_available += eff_max
            else:
                total_unknown += eff_max

        effective_comps.append({
            **c,
            "effective_max": eff_max,
            "effective_earned": eff_earned,
            "weight_profile_id": weight_profile_id,
        })

    all_reasons.extend(governance_res.get("reason_codes") or [])
    all_reasons = sorted(set(all_reasons))

    # Strict clearance precedence (Section 11.1 & 11.3):
    # High score NEVER overrides hard block, review_required, or data_incomplete!
    has_block = (
        c_cat["has_critical_negative_block"]
        or calendar_res["results_blackout_triggered"]
        or governance_res["has_governance_block"]
    )
    has_review = (
        c_cat["has_review_required"]
        or calendar_res["uncertain_date"]
        or calendar_res["clearance_state"] == ClearanceState.REVIEW_REQUIRED.value
        or governance_res["has_governance_review"]
    )
    has_incomplete = total_unknown > Decimal("0") or calendar_res["clearance_state"] == ClearanceState.DATA_INCOMPLETE.value
    has_warnings = (
        calendar_res["board_meeting_warn"]
        or bool(fno_res.get("in_fno_ban"))
        or "CATALYST_MOVE_EXTENDED" in all_reasons
        or "CONTRACT_ROLL_COMPARISON_LIMITED" in all_reasons
        or fno_res.get("quadrant") == "SHORT_BUILDUP"
        or "DEAL_NET_SELL_REPORTED" in all_reasons
    )

    if has_block:
        clearance_state = ClearanceState.BLOCKED_NEW_LONG.value
    elif has_review:
        clearance_state = ClearanceState.REVIEW_REQUIRED.value
    elif has_incomplete:
        clearance_state = ClearanceState.DATA_INCOMPLETE.value
    elif is_fno_na:
        clearance_state = ClearanceState.NOT_APPLICABLE_WITH_REDISTRIBUTION.value
    elif has_warnings:
        clearance_state = ClearanceState.CLEARED_WITH_WARNINGS.value
    else:
        clearance_state = ClearanceState.CLEARED.value

    # Build Phase 3 `phase4_inputs` contract (exact keys matching Phase 3 scoring.py!)
    phase3_p4_inputs: dict[str, dict[str, Any]] = {}
    for c in raw_comps:
        code = c["component_code"]
        st = c["status"]
        if st == "NOT_APPLICABLE":
            phase3_p4_inputs[code] = {"status": "NOT_APPLICABLE", "points": None, "template": c["template"]}
        elif c["raw_earned"] is not None and st in {"AVAILABLE", "AVAILABLE_NEUTRAL", "BLOCKED"}:
            # Note: even when BLOCKED (e.g. results blackout=1.0/2.0), preserve factual points while hard_gates blocks!
            phase3_p4_inputs[code] = {
                "status": "AVAILABLE",
                "points": float(c["raw_earned"]),
                "template": c["template"],
                "evidence": c["subcomponents"],
            }
        else:
            phase3_p4_inputs[code] = {"status": "UNKNOWN", "points": None, "template": c["template"]}

    phase3_clearance_payload = {
        "clearance_state": clearance_state,
        "weight_profile_id": weight_profile_id,
        "negative_event_block": has_block,
        "review_required": has_review,
        "data_incomplete": has_incomplete,
        "block_reason": (
            "EVENT_RESULTS_WITHIN_HOLDING_WINDOW"
            if calendar_res["results_blackout_triggered"]
            else ("CATALYST_VERIFIED_NEGATIVE_BLOCK" if c_cat["has_critical_negative_block"] else ("GOVERNANCE_CRITICAL_BLOCK" if governance_res["has_governance_block"] else None))
        ),
        "reason_codes": all_reasons,
    }

    return {
        "weight_profile_id": weight_profile_id,
        "category_earned": _q4(total_earned) if total_available > Decimal("0") else None,
        "category_available": _q4(total_available),
        "category_unknown": _q4(total_unknown),
        "all_resolved": total_unknown == Decimal("0") and total_available == Decimal("10.0000"),
        "clearance_state": clearance_state,
        "has_block": has_block,
        "has_review": has_review,
        "has_incomplete": has_incomplete,
        "has_warnings": has_warnings,
        "components": effective_comps,
        "reason_codes": all_reasons,
        "phase3_p4_inputs": phase3_p4_inputs,
        "phase3_clearance_payload": phase3_clearance_payload,
    }


def resolve_phase5_handoff_action(
    *,
    phase3_final_outcome: str,
    clearance_state: str,
    final_score_100: Decimal | None,
) -> str:
    """Map final Phase 3 + Phase 4 state to exact Section 21 Phase 5 handoff action."""
    if clearance_state == ClearanceState.BLOCKED_NEW_LONG.value or phase3_final_outcome == "BLOCKED":
        return Phase5HandoffAction.BLOCKED.value
    if clearance_state == ClearanceState.REVIEW_REQUIRED.value:
        return Phase5HandoffAction.REVIEW_REQUIRED.value
    if clearance_state == ClearanceState.DATA_INCOMPLETE.value or phase3_final_outcome == "DATA_INCOMPLETE" or final_score_100 is None:
        return Phase5HandoffAction.DATA_INCOMPLETE.value
    if phase3_final_outcome == "TRADE_CANDIDATE" and clearance_state in {
        ClearanceState.CLEARED.value,
        ClearanceState.CLEARED_WITH_WARNINGS.value,
        ClearanceState.NOT_APPLICABLE_WITH_REDISTRIBUTION.value,
    }:
        return Phase5HandoffAction.REVIEW_FOR_PHASE5.value
    return Phase5HandoffAction.WATCHLIST_ONLY.value
