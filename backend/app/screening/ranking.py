"""Phase 3 Outcome Classifier (Section 2.2), Deterministic Explanations (Section 15) & Comparable Ranking (Section 13.4–13.5).

Non-negotiable rules:
1. Primary-state precedence:
   NOT_IN_UNIVERSE -> NOT_EVALUATED -> DATA_INCOMPLETE -> BLOCKED -> REJECTED ->
   PRE_BREAKOUT_WATCHLIST -> (PROVISIONAL_CANDIDATE | TRADE_CANDIDATE) -> WATCHLIST.
2. Score NEVER rescues a hard block, data-incomplete failure, or core filter failure.
3. Comparable cohort ranking: only records with identical available-point profile & essential
   technical completeness share a rank cohort; mismatched profiles are separated or marked
   `NOT_COMPARABLE`.
4. Exact 6-level deterministic tie-breakers (NEVER DB row order):
   (1) 5D excess return vs Nifty 50 (desc)
   (2) 5D excess return vs primary sector/peer benchmark (desc)
   (3) breakout relative volume (desc)
   (4) delivery ratio vs own 20-session median (desc)
   (5) 20D median traded value (desc)
   (6) canonical security_id / security_key (asc).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.screening.config import Phase3Config
from app.screening.contracts import (
    FilterStatus,
    OutcomeStatus,
    REASON_CATALOG,
    ReasonRecord,
    ReasonSeverity,
    ScoreStatus,
    make_reason,
)

SEVERITY_PRIORITY: dict[str, int] = {
    ReasonSeverity.BLOCK.value: 1,
    ReasonSeverity.UNKNOWN.value: 2,
    ReasonSeverity.FAIL.value: 3,
    ReasonSeverity.WARN.value: 4,
    ReasonSeverity.INFO.value: 5,
    ReasonSeverity.PASS.value: 6,
}


def classify_outcome_and_explain(
    *,
    symbol: str,
    hard_gate_res: dict[str, Any],
    setup_res: dict[str, Any],
    score_res: dict[str, Any],
    preliminary_risk: dict[str, Any],
    cfg: Phase3Config,
    scan_session_iso: str,
    feature_snapshot_id: str | None,
) -> dict[str, Any]:
    """Classify canonical outcome state following exact Section 2.2 precedence and build deterministic explanation."""
    all_reasons: list[ReasonRecord] = []
    seen_pairs: set[tuple[str, str]] = set()
    for r in (
        list(hard_gate_res.get("reasons") or [])
        + list(setup_res.get("reasons") or [])
        + list(score_res.get("extra_reasons") or [])
    ):
        key = (r.reason_code, r.source_feature)
        if key not in seen_pairs:
            seen_pairs.add(key)
            all_reasons.append(r)

    gates = hard_gate_res["gates"]
    filters = setup_res["filters"]
    prov_pts = score_res["provisional_score_points"]
    prov_avail = score_res["provisional_score_available_points"]
    final_100 = score_res["final_score_out_of_100"]
    phase4_resolved = bool(score_res["phase4_resolved"])

    disc_thresh = Decimal(str(cfg.provisional_ranking.get("technical_discovery_threshold_points", 60)))
    good_100_min = Decimal(str(cfg.final_score_bands.get("good_candidate_min", 75)))
    strict_req_deliv = bool(cfg.freshness.get("strict_candidate_requires_delivery", True))
    strict_req_spread = bool(cfg.hard_gates.get("spread_required_for_strict_candidate", True))

    # Determine core setup failures (excluding SETUP-009 when stock is in pre-breakout proximity!)
    core_setup_fails = [
        fid for fid in ("SETUP-001", "SETUP-002", "SETUP-003", "SETUP-004", "SETUP-005", "SETUP-006", "SETUP-007", "SETUP-008", "SETUP-010")
        if filters[fid]["status"] == FilterStatus.FAIL.value
    ]
    pre_bk_core_pass = (
        setup_res["is_pre_breakout_proximity"]
        and filters["SETUP-001"]["status"] == FilterStatus.PASS.value
        and filters["SETUP-002"]["status"] == FilterStatus.PASS.value
        and filters["SETUP-004"]["status"] == FilterStatus.PASS.value
        and filters["SETUP-005"]["status"] == FilterStatus.PASS.value
        and filters["SETUP-008"]["status"] == FilterStatus.PASS.value
        and filters["SETUP-010"]["status"] == FilterStatus.PASS.value
    )

    # Check spread missingness / staleness
    spread_stale_or_invalid = hard_gate_res["spread_status"] in {"STALE", "INVALID"}
    spread_missing = hard_gate_res["spread_status"] == "MISSING"

    # Risk geometry checks
    stop_ok = bool(preliminary_risk.get("stop_distance_feasible"))
    reward_ok = bool(preliminary_risk.get("reward_feasible"))
    risk_explicit_fail = (
        (preliminary_risk.get("stop_distance_pct") is not None and not stop_ok)
        or (preliminary_risk.get("preliminary_r") is not None and not reward_ok)
    )

    # -------------------------------------------------------------------------
    # Exact Section 2.2 Precedence Resolution
    # 1. NOT_IN_UNIVERSE
    # 2. NOT_EVALUATED (handled at session level)
    # 3. DATA_INCOMPLETE (essential data failure or missing delivery for strict candidate)
    # 4. BLOCKED (hard safety / exchange / event / market restriction)
    # 5. REJECTED (failed core bullish setup / liquidity / risk geometry / score floor)
    # 6. PRE_BREAKOUT_WATCHLIST
    # 7. PROVISIONAL_CANDIDATE | TRADE_CANDIDATE
    # 8. WATCHLIST
    # -------------------------------------------------------------------------
    elig_002_failed = (gates.get("ELIG-002") or {}).get("status") == FilterStatus.FAIL.value

    if hard_gate_res["not_in_universe"]:
        outcome = OutcomeStatus.NOT_IN_UNIVERSE.value
    elif elig_002_failed:
        # Unsupported asset class / non-EQ series (e.g. NSE 'RR' REITs) is structurally BLOCKED
        # by ELIG-002 rather than DATA_INCOMPLETE when equity OHLCV is intentionally omitted.
        outcome = OutcomeStatus.BLOCKED.value
    elif hard_gate_res["essential_incomplete"] or setup_res["market_incomplete"] or spread_stale_or_invalid:
        outcome = OutcomeStatus.DATA_INCOMPLETE.value
    elif hard_gate_res["blocked"]:
        outcome = OutcomeStatus.BLOCKED.value
    elif hard_gate_res["hard_rejected"]:
        outcome = OutcomeStatus.REJECTED.value
    elif setup_res["delivery_missing"] and strict_req_deliv and not core_setup_fails and filters["SETUP-009"]["status"] == FilterStatus.PASS.value:
        # Section 3.2: Missing official delivery prevents strict candidate promotion -> DATA_INCOMPLETE!
        outcome = OutcomeStatus.DATA_INCOMPLETE.value
    elif setup_res["delivery_missing"] and strict_req_deliv and len(core_setup_fails) == 0 and not pre_bk_core_pass:
        outcome = OutcomeStatus.DATA_INCOMPLETE.value
    elif setup_res["market_suppressed"]:
        # Section 6.2: RISK_OFF/WEAK_MARKET suppresses otherwise-strong candidates to WATCHLIST (never TRADE_CANDIDATE)
        if filters["SETUP-001"]["status"] == FilterStatus.PASS.value and filters["SETUP-004"]["status"] == FilterStatus.PASS.value and not core_setup_fails:
            outcome = OutcomeStatus.WATCHLIST.value
        else:
            outcome = OutcomeStatus.REJECTED.value
    elif pre_bk_core_pass and not setup_res["proxy_blocked_sector"]:
        # Pre-breakout stock sits 0-2% below resistance (which IS the pending breakout level,
        # so preliminary post-breakout R/R is not evaluated against that level yet).
        outcome = OutcomeStatus.PRE_BREAKOUT_WATCHLIST.value
    elif setup_res["proxy_blocked_sector"]:
        # Section 7.2 & 14.1: Parent-index proxy cannot become strict candidate; eligible stocks remain WATCHLIST if core trend/RS ok
        non_sector_fails = [f for f in core_setup_fails if f != "SETUP-003"]
        if not non_sector_fails and (filters["SETUP-009"]["status"] == FilterStatus.PASS.value or pre_bk_core_pass) and not risk_explicit_fail:
            outcome = OutcomeStatus.WATCHLIST.value
        else:
            outcome = OutcomeStatus.REJECTED.value
    elif core_setup_fails or risk_explicit_fail or filters["SETUP-009"]["status"] == FilterStatus.FAIL.value:
        outcome = OutcomeStatus.REJECTED.value
    elif setup_res["all_12_passed"]:
        # All hard gates & 12 setup filters passed! Verify risk geometry, spread, & score threshold
        if not (stop_ok and reward_ok):
            outcome = OutcomeStatus.WATCHLIST.value if preliminary_risk.get("preliminary_r") is None else OutcomeStatus.REJECTED.value
        elif strict_req_spread and spread_missing:
            # Strict candidate requires spread if configured; otherwise WATCHLIST with QUOTE_STALE_OR_INVALID
            outcome = OutcomeStatus.WATCHLIST.value
        elif phase4_resolved and final_100 is not None:
            if final_100 >= good_100_min:
                outcome = OutcomeStatus.TRADE_CANDIDATE.value
            else:
                outcome = OutcomeStatus.REJECTED.value
                all_reasons.append(make_reason(
                    "SCORE_BELOW_DISCOVERY_THRESHOLD",
                    message=f"Final 100-point score {float(final_100):.2f}/100 is below candidate threshold {float(good_100_min):.0f}/100.",
                    observed_value=float(final_100),
                    observed_unit="points",
                    threshold_operator=">=",
                    threshold_value=float(good_100_min),
                    source_feature="final_score_out_of_100",
                    source_snapshot_id=feature_snapshot_id,
                    as_of_session=scan_session_iso,
                    blocking=True,
                    method_version=cfg.version,
                ))
        else:
            # Pre-Phase 4 mode -> PROVISIONAL_CANDIDATE if provisional technical score >= 60/90!
            if prov_pts >= disc_thresh:
                outcome = OutcomeStatus.PROVISIONAL_CANDIDATE.value
            else:
                outcome = OutcomeStatus.REJECTED.value
                all_reasons.append(make_reason(
                    "SCORE_BELOW_DISCOVERY_THRESHOLD",
                    message=f"Provisional technical score {float(prov_pts):.2f}/{int(prov_avail)} is below configured Phase 3 discovery threshold ({float(disc_thresh):.0f}/90).",
                    observed_value=float(prov_pts),
                    observed_unit="points",
                    threshold_operator=">=",
                    threshold_value=float(disc_thresh),
                    source_feature="provisional_score_points",
                    source_snapshot_id=feature_snapshot_id,
                    as_of_session=scan_session_iso,
                    blocking=True,
                    method_version=cfg.version,
                    reconsider_when=f"Reconsider if technical strength reaches at least {float(disc_thresh):.0f}/{int(prov_avail)}.",
                ))
    else:
        # Remaining UNKNOWN setup filters (e.g. missing delivery when other filters unknown)
        if any(filters[fid]["status"] == FilterStatus.UNKNOWN.value for fid in ("SETUP-001", "SETUP-002", "SETUP-004", "SETUP-007", "SETUP-009")):
            outcome = OutcomeStatus.DATA_INCOMPLETE.value
        else:
            outcome = OutcomeStatus.WATCHLIST.value

    # Select primary_reason deterministically matching the outcome
    def _reason_sort_key(r: ReasonRecord) -> tuple[int, int, str]:
        # Prioritize reasons directly explaining the final outcome
        if outcome == OutcomeStatus.DATA_INCOMPLETE.value and r.severity == ReasonSeverity.UNKNOWN.value:
            return (0, 0, r.reason_code)
        if outcome == OutcomeStatus.BLOCKED.value and r.severity == ReasonSeverity.BLOCK.value:
            return (0, 0, r.reason_code)
        if outcome == OutcomeStatus.REJECTED.value and r.severity == ReasonSeverity.FAIL.value:
            return (0, 0, r.reason_code)
        if outcome in {OutcomeStatus.PROVISIONAL_CANDIDATE.value, OutcomeStatus.TRADE_CANDIDATE.value} and r.severity == ReasonSeverity.PASS.value:
            return (0, 0, r.reason_code)
        return (1 if r.blocking else 2, SEVERITY_PRIORITY.get(r.severity, 9), r.reason_code)

    all_reasons.sort(key=_reason_sort_key)
    primary_reason: ReasonRecord | None = all_reasons[0] if all_reasons else None
    if primary_reason is not None:
        primary_reason.primary = True

    # Build deterministic plain-language decision summary (NO LLM, NO certainty language!)
    score_display = (
        f"{float(final_100):.1f} / 100 ({score_res['score_band']})"
        if final_100 is not None
        else f"provisional {float(prov_pts):.1f} / {int(prov_avail)}"
    )
    if outcome in {OutcomeStatus.PROVISIONAL_CANDIDATE.value, OutcomeStatus.TRADE_CANDIDATE.value}:
        pos_msgs = [r.message for r in all_reasons if r.severity == ReasonSeverity.PASS.value][:3]
        pending_note = (
            " Awaits Phase 4 catalyst/event/F&O clearance before Trade Candidate promotion."
            if outcome == OutcomeStatus.PROVISIONAL_CANDIDATE.value
            else " Eligible for Phase 5 next-session entry validation (not a buy instruction)."
        )
        summary = f"{symbol}: {outcome} ({score_display}). {' '.join(pos_msgs)}{pending_note}"
    elif outcome == OutcomeStatus.PRE_BREAKOUT_WATCHLIST.value:
        info_msg = next((r.message for r in all_reasons if r.reason_code == "INFO_PRE_BREAKOUT_PROXIMITY"), "Near valid prior resistance.")
        summary = f"{symbol}: PRE_BREAKOUT_WATCHLIST ({score_display}). {info_msg} No entry plan until daily breakout confirms."
    else:
        primary_txt = primary_reason.message if primary_reason else "Did not satisfy strict screening criteria."
        meta = REASON_CATALOG.get(primary_reason.reason_code, {}) if primary_reason else {}
        f_type = meta.get("failure_type", "STRATEGY")
        reconsider = primary_reason.reconsider_when if (primary_reason and primary_reason.reconsider_when) else ""
        summary = f"{symbol}: {outcome} ({score_display}, failure_type={f_type}). {primary_txt} {reconsider}".strip()

    return {
        "outcome_status": outcome,
        "primary_reason_code": primary_reason.reason_code if primary_reason else None,
        "primary_reason": primary_reason.to_dict() if primary_reason else None,
        "all_reasons": all_reasons,
        "decision_summary": summary,
    }


def assign_comparable_ranks(evaluated_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Assign deterministic comparable-cohort ranks using exact Section 13.4 & 13.5 tie-breakers.

    Rules:
    - Rank ONLY records with `outcome_status` in comparable rankable states AND identical
      `available_profile_key` (never directly compare 71/90 against 68/82 as same cohort!).
    - Blocked, Rejected, Data Incomplete, and Not In Universe records are NOT promoted into
      candidate ranks (`rank = None`, `rank_comparability_status = NOT_RANKED_BY_OUTCOME`).
    - Exact 6-level deterministic tie-breakers (Section 13.5):
      1. 5D excess return vs Nifty 50 (desc)
      2. 5D excess return vs primary benchmark (desc)
      3. breakout relative volume (desc)
      4. delivery ratio vs own 20-session median (desc)
      5. 20D median traded value (desc)
      6. canonical security_key (asc).
    """
    rankable_outcomes = {
        OutcomeStatus.TRADE_CANDIDATE.value,
        OutcomeStatus.PROVISIONAL_CANDIDATE.value,
        OutcomeStatus.PRE_BREAKOUT_WATCHLIST.value,
        OutcomeStatus.WATCHLIST.value,
    }

    cohorts: dict[str, list[dict[str, Any]]] = {}
    for rec in evaluated_records:
        out = rec["outcome_status"]
        s_status = rec["score"]["score_status"]
        if out not in rankable_outcomes or s_status in {ScoreStatus.INVALID.value}:
            rec["rank"] = None
            rec["rank_cohort_id"] = None
            rec["rank_comparability_status"] = "NOT_RANKED_BY_OUTCOME"
            rec["tie_break_evidence"] = {}
            continue

        # Cohort keyed by outcome tier + exact score available-point profile!
        tier = "CANDIDATE" if out in {OutcomeStatus.TRADE_CANDIDATE.value, OutcomeStatus.PROVISIONAL_CANDIDATE.value} else "WATCHLIST"
        cohort_id = f"{tier}:{rec['score']['available_profile_key']}"
        rec["rank_cohort_id"] = cohort_id
        cohorts.setdefault(cohort_id, []).append(rec)

    rank_snapshots: list[dict[str, Any]] = []

    for cohort_id, items in cohorts.items():
        def _sort_key(r: dict[str, Any]) -> tuple[Any, ...]:
            sc = r["score"]
            f = r.get("feature_snap") or {}
            main_pts = sc["final_score_out_of_100"] if sc["final_score_out_of_100"] is not None else sc["provisional_score_points"]
            rs_n5 = Decimal(str(f.get("rs_excess_nifty_5d"))) if f.get("rs_excess_nifty_5d") is not None else Decimal("-999")
            rs_b5 = Decimal(str(f.get("rs_excess_benchmark_5d"))) if f.get("rs_excess_benchmark_5d") is not None else Decimal("-999")
            rvol = Decimal(str(f.get("volume_ratio_20d_mean"))) if f.get("volume_ratio_20d_mean") is not None else Decimal("-999")
            deliv = Decimal(str(f.get("delivery_ratio_20d"))) if f.get("delivery_ratio_20d") is not None else Decimal("-999")
            tv = Decimal(str(f.get("median_traded_value_20d_inr"))) if f.get("median_traded_value_20d_inr") is not None else Decimal("-999")
            # Descending numeric, ascending canonical security_key
            return (-main_pts, -rs_n5, -rs_b5, -rvol, -deliv, -tv, str(r["member"]["security_key"]))

        items.sort(key=_sort_key)
        is_standard = ("FULL_90" in cohort_id) or ("FINAL_100_CLEARED" in cohort_id)
        for rk, r in enumerate(items, start=1):
            sc = r["score"]
            f = r.get("feature_snap") or {}
            main_pts = sc["final_score_out_of_100"] if sc["final_score_out_of_100"] is not None else sc["provisional_score_points"]
            avail_pts = Decimal("100") if sc["final_score_out_of_100"] is not None else sc["provisional_score_available_points"]
            r["rank"] = rk
            r["rank_comparability_status"] = "COMPARABLE" if is_standard else "SEPARATE_COHORT_REDUCED_COVERAGE"
            tb = {
                "score_points": float(main_pts),
                "available_points": float(avail_pts),
                "rs_excess_nifty_5d": f.get("rs_excess_nifty_5d"),
                "rs_excess_benchmark_5d": f.get("rs_excess_benchmark_5d"),
                "volume_ratio_20d_mean": f.get("volume_ratio_20d_mean"),
                "delivery_ratio_20d": f.get("delivery_ratio_20d"),
                "median_traded_value_20d_inr": f.get("median_traded_value_20d_inr"),
                "canonical_security_key": r["member"]["security_key"],
            }
            r["tie_break_evidence"] = tb
            rank_snapshots.append({
                "rank_cohort_id": cohort_id,
                "security_id": r["member"].get("instrument_id"),
                "security_key": r["member"]["security_key"],
                "symbol": r["member"]["symbol"],
                "rank": rk,
                "rank_score_points": main_pts,
                "rank_available_points": avail_pts,
                "rank_method": "FINAL_100_FIXED_WEIGHT_V3" if sc["final_score_out_of_100"] is not None else "PROVISIONAL_90_FIXED_WEIGHT_V3",
                "tie_break_evidence": tb,
            })

    return rank_snapshots
