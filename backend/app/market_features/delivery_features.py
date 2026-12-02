"""Official NSE Delivery Participation Features vs Own History (Phase 2 Section 14).

Rules:
- Compare delivery % strictly against the stock's OWN prior-20-session (and 60-session) median,
  strictly EXCLUDING current session `t`.
- Cross-check `delivery_pct_calculated = deliverable_qty / traded_qty * 100` against published
  `delivery_pct`; preserve BOTH and emit a quality warning when discrepancy exceeds rounding tolerance.
- Missing delivery is `None` + `MISSING_OFFICIAL_DELIVERY` — NEVER 0% and NEVER bullish!
- Never claim institutional accumulation.
"""
from __future__ import annotations

import statistics
from datetime import date
from typing import Any

from app.market_features.contracts import DeliveryState, FeatureStatus


def compute_delivery_features(
    delivery_records: list[dict[str, Any]] | None,
    *,
    session_date: date,
    baseline_sessions: int = 20,
    long_context_sessions: int = 60,
    near_median_relative_band: float = 0.05,
    discrepancy_tolerance_pp: float = 0.50,
    min_prior_sessions: int = 20,
) -> dict[str, Any]:
    """Calculate stock-specific delivery baseline comparisons with full provenance."""
    warnings: list[str] = []
    statuses: dict[str, str] = {}

    if not delivery_records:
        statuses["delivery_pct"] = FeatureStatus.SOURCE_MISSING.value
        statuses["delivery_ratio_20d"] = FeatureStatus.SOURCE_MISSING.value
        return {
            "delivery_pct": None,
            "delivery_pct_published": None,
            "delivery_pct_calculated": None,
            "deliverable_quantity": None,
            "total_traded_quantity": None,
            "prior_20d_median_pct": None,
            "prior_60d_median_pct": None,
            "delivery_ratio_20d": None,
            "delivery_delta_20d_pp": None,
            "delivery_qty_ratio_20d": None,
            "prior_sessions_used": 0,
            "delivery_state": DeliveryState.MISSING_OFFICIAL_DELIVERY.value,
            "source_id": None,
            "warnings": ["No official NSE delivery records found for security."],
            "statuses": statuses,
        }

    # Filter strictly <= session_date (NO LOOK-AHEAD!)
    eligible = sorted(
        [r for r in delivery_records if r["trade_date"] <= session_date],
        key=lambda x: x["trade_date"],
    )

    today_rec = next((r for r in reversed(eligible) if r["trade_date"] == session_date), None)
    if today_rec is None:
        statuses["delivery_pct"] = FeatureStatus.SOURCE_MISSING.value
        statuses["delivery_ratio_20d"] = FeatureStatus.SOURCE_MISSING.value
        return {
            "delivery_pct": None,
            "delivery_pct_published": None,
            "delivery_pct_calculated": None,
            "deliverable_quantity": None,
            "total_traded_quantity": None,
            "prior_20d_median_pct": None,
            "prior_60d_median_pct": None,
            "delivery_ratio_20d": None,
            "delivery_delta_20d_pp": None,
            "delivery_qty_ratio_20d": None,
            "prior_sessions_used": 0,
            "delivery_state": DeliveryState.MISSING_OFFICIAL_DELIVERY.value,
            "source_id": None,
            "warnings": [f"Official NSE delivery record missing for session {session_date.isoformat()}."],
            "statuses": statuses,
        }

    trd_qty = int(today_rec.get("total_traded_quantity") or 0)
    deliv_qty = int(today_rec.get("deliverable_quantity") or 0)
    pub_pct = today_rec.get("published_delivery_pct")
    if pub_pct is None:
        pub_pct = today_rec.get("delivery_pct")

    q_stat = str(today_rec.get("quality_status") or "VALID").upper()
    if q_stat in {"INVALID", "QUARANTINED"} or trd_qty <= 0 or deliv_qty < 0 or deliv_qty > trd_qty:
        statuses["delivery_pct"] = FeatureStatus.INVALID_INPUT.value
        statuses["delivery_ratio_20d"] = FeatureStatus.INVALID_INPUT.value
        return {
            "delivery_pct": None,
            "delivery_pct_published": float(pub_pct) if pub_pct is not None else None,
            "delivery_pct_calculated": None,
            "deliverable_quantity": deliv_qty,
            "total_traded_quantity": trd_qty,
            "prior_20d_median_pct": None,
            "prior_60d_median_pct": None,
            "delivery_ratio_20d": None,
            "delivery_delta_20d_pp": None,
            "delivery_qty_ratio_20d": None,
            "prior_sessions_used": 0,
            "delivery_state": DeliveryState.INVALID_DELIVERY_DATA.value,
            "source_id": today_rec.get("source_id"),
            "warnings": [f"Invalid delivery record on {session_date.isoformat()}: trd={trd_qty}, deliv={deliv_qty}, quality={q_stat}"],
            "statuses": statuses,
        }

    calc_pct = round((deliv_qty / float(trd_qty)) * 100.0, 4)
    pub_pct_f = round(float(pub_pct), 4) if pub_pct is not None else None

    if pub_pct_f is not None and abs(pub_pct_f - calc_pct) > discrepancy_tolerance_pp:
        warnings.append(
            f"Delivery % discrepancy on {session_date.isoformat()}: published={pub_pct_f:.2f}% vs calculated={calc_pct:.2f}% "
            f"(delta={abs(pub_pct_f - calc_pct):.2f}pp > {discrepancy_tolerance_pp}pp). Using calculated value per source contract."
        )

    # Canonical analytical delivery_pct uses calculated_delivery_pct when quantities are valid
    cur_pct = calc_pct
    statuses["delivery_pct"] = FeatureStatus.AVAILABLE.value

    # Gather valid PRIOR sessions strictly before session_date (NEVER include today!)
    prior_pcts: list[float] = []
    prior_qtys: list[int] = []
    seen_prior: set[date] = set()
    for r in eligible:
        td = r["trade_date"]
        if td >= session_date or td in seen_prior:
            continue
        tq = int(r.get("total_traded_quantity") or 0)
        dq = int(r.get("deliverable_quantity") or 0)
        qs = str(r.get("quality_status") or "VALID").upper()
        if qs in {"INVALID", "QUARANTINED"} or tq <= 0 or dq < 0 or dq > tq:
            continue
        seen_prior.add(td)
        prior_pcts.append((dq / float(tq)) * 100.0)
        prior_qtys.append(dq)

    p20_med: float | None = None
    p60_med: float | None = None
    ratio_20d: float | None = None
    delta_20d_pp: float | None = None
    qty_ratio_20d: float | None = None

    if len(prior_pcts) >= min_prior_sessions:
        w20 = prior_pcts[-baseline_sessions:]
        p20_med = round(float(statistics.median(w20)), 4)
        if p20_med > 0:
            ratio_20d = round(cur_pct / p20_med, 6)
            delta_20d_pp = round(cur_pct - p20_med, 4)
            statuses["delivery_ratio_20d"] = FeatureStatus.AVAILABLE.value
        else:
            statuses["delivery_ratio_20d"] = FeatureStatus.INVALID_INPUT.value

        w20_qty = prior_qtys[-baseline_sessions:]
        med_qty = float(statistics.median(w20_qty)) if w20_qty else 0.0
        if med_qty > 0:
            qty_ratio_20d = round(deliv_qty / med_qty, 6)
    else:
        statuses["delivery_ratio_20d"] = FeatureStatus.INSUFFICIENT_HISTORY.value

    if len(prior_pcts) >= long_context_sessions:
        p60_med = round(float(statistics.median(prior_pcts[-long_context_sessions:])), 4)

    # Delivery state classification
    if ratio_20d is None:
        d_state = (
            DeliveryState.INSUFFICIENT_HISTORY.value
            if len(prior_pcts) < min_prior_sessions
            else DeliveryState.INVALID_DELIVERY_DATA.value
        )
    elif ratio_20d > 1.0 + near_median_relative_band:
        d_state = DeliveryState.ABOVE_OWN_20D_MEDIAN.value
    elif ratio_20d < 1.0 - near_median_relative_band:
        d_state = DeliveryState.BELOW_OWN_20D_MEDIAN.value
    else:
        d_state = DeliveryState.NEAR_OWN_20D_MEDIAN.value

    return {
        "delivery_pct": cur_pct,
        "delivery_pct_published": pub_pct_f,
        "delivery_pct_calculated": calc_pct,
        "deliverable_quantity": deliv_qty,
        "total_traded_quantity": trd_qty,
        "prior_20d_median_pct": p20_med,
        "prior_60d_median_pct": p60_med,
        "delivery_ratio_20d": ratio_20d,
        "delivery_delta_20d_pp": delta_20d_pp,
        "delivery_qty_ratio_20d": qty_ratio_20d,
        "prior_sessions_used": min(len(prior_pcts), baseline_sessions),
        "delivery_state": d_state,
        "source_id": today_rec.get("source_id"),
        "disclaimer": "Delivery comparison measures cash-market participation relative to stock's own history; NOT proof of institutional accumulation.",
        "warnings": warnings,
        "statuses": statuses,
    }
