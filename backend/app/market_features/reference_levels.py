"""Support/Resistance Context Reference Levels (Phase 2 Section 16).

Rules:
- Context chart references ONLY — NEVER standalone trading signals, NEVER guaranteed support/resistance.
- NEVER fabricate 'strong' or 'weak' support labels in Phase 2.
- Every level records exact calculation window/date, `known_from_session`, raw & adjusted price,
  distance from current close (INR and %), and provenance.
- Confirmed rolling swing pivots only appear when `confirmed_at_session <= session_date`.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.market_features.contracts import FeatureStatus

SR_FORMULA_VERSION = "sr_levels_v2.0.0"


def compute_reference_levels(
    *,
    session_date: date,
    current_close: float,
    current_raw_close: float,
    price_basis: str,
    breakout_features: dict[str, Any],
    price_structure: dict[str, Any],
    source_ids: list[str],
) -> dict[str, Any]:
    """Generate sorted, provenanced support/resistance reference levels for context only."""
    levels: list[dict[str, Any]] = []
    refs = breakout_features.get("references") or {}

    def _add(
        level_type: str,
        adj_price: float | None,
        raw_price: float | None,
        source_window: str,
        ref_date: str | None,
        known_from: str | None,
        method: str,
        role: str = "CONTEXT_ONLY",
    ) -> None:
        if adj_price is None or adj_price <= 0:
            return
        dist_inr = round(adj_price - current_close, 4)
        dist_pct = round(((adj_price - current_close) / current_close) * 100.0, 6) if current_close > 0 else None
        levels.append({
            "level_type": level_type,
            "adjusted_price": round(adj_price, 4),
            "raw_price": round(raw_price, 4) if raw_price is not None else round(adj_price, 4),
            "source_window": source_window,
            "reference_date": ref_date,
            "known_from_session": known_from or ref_date or session_date.isoformat(),
            "calculation_method": method,
            "formula_version": SR_FORMULA_VERSION,
            "price_basis": price_basis,
            "source_ids": source_ids,
            "distance_inr": dist_inr,
            "distance_pct": dist_pct,
            "role": role,
            "status": FeatureStatus.AVAILABLE.value,
        })

    # Prior 20D / 50D / 252D highs & lows (known strictly before session t)
    for label, key, win in (
        ("PRIOR_20D", "prior_20d", "prior_20_sessions"),
        ("PRIOR_50D", "prior_50d", "prior_50_sessions"),
        ("PRIOR_252D", "prior_252d", "prior_252_sessions"),
    ):
        r = refs.get(key)
        if r:
            _add(
                f"{label}_HIGH",
                r["high"],
                r.get("raw_high"),
                win,
                r["high_date"],
                r["window_end"],
                f"Maximum daily high across {win} excluding session t",
            )
            _add(
                f"{label}_LOW",
                r["low"],
                r.get("raw_low"),
                win,
                r["low_date"],
                r["window_end"],
                f"Minimum daily low across {win} excluding session t",
            )

    # Previous completed week high/low
    pw = refs.get("prior_week")
    if pw:
        _add(
            "PREV_WEEK_HIGH",
            pw["high"],
            pw.get("raw_high"),
            f"completed_week:{pw['iso_week']}",
            pw["high_date"],
            pw["known_from_session"],
            "Previous completed ISO exchange week high",
        )
        _add(
            "PREV_WEEK_LOW",
            pw["low"],
            pw.get("raw_low"),
            f"completed_week:{pw['iso_week']}",
            pw["low_date"],
            pw["known_from_session"],
            "Previous completed ISO exchange week low",
        )

    # Previous completed month high/low
    pm = refs.get("prior_month")
    if pm:
        _add(
            "PREV_MONTH_HIGH",
            pm["high"],
            pm.get("raw_high"),
            f"completed_month:{pm['month']}",
            pm["high_date"],
            pm["known_from_session"],
            "Previous completed calendar month high",
        )
        _add(
            "PREV_MONTH_LOW",
            pm["low"],
            pm.get("raw_low"),
            f"completed_month:{pm['month']}",
            pm["low_date"],
            pm["known_from_session"],
            "Previous completed calendar month low",
        )

    # Confirmed rolling swing high & low (ONLY when confirmed_at_session <= session_date!)
    sh = price_structure.get("confirmed_swing_high")
    if sh and sh.get("confirmed_at_session") and sh["confirmed_at_session"] <= session_date.isoformat():
        _add(
            "CONFIRMED_SWING_HIGH",
            sh["price"],
            sh.get("raw_price"),
            sh["method"],
            sh["pivot_date"],
            sh["confirmed_at_session"],
            "Confirmed 3L/3R rolling swing high (published only after right-side confirmation)",
        )
    sl = price_structure.get("confirmed_swing_low")
    if sl and sl.get("confirmed_at_session") and sl["confirmed_at_session"] <= session_date.isoformat():
        _add(
            "CONFIRMED_SWING_LOW",
            sl["price"],
            sl.get("raw_price"),
            sl["method"],
            sl["pivot_date"],
            sl["confirmed_at_session"],
            "Confirmed 3L/3R rolling swing low (published only after right-side confirmation)",
        )

    # Active daily breakout reference
    bk_lvl = breakout_features.get("reference_level")
    bk_type = breakout_features.get("breakout_type")
    if bk_lvl is not None:
        meta = breakout_features.get("active_reference_meta") or {}
        _add(
            "ACTIVE_BREAKOUT_REFERENCE",
            float(bk_lvl),
            float(bk_lvl) * (current_raw_close / current_close) if current_close > 0 else float(bk_lvl),
            f"breakout_ref:{bk_type or 'PRIOR_HIGH'}",
            meta.get("level_date") or meta.get("high_date"),
            meta.get("window_end") or session_date.isoformat(),
            f"Prior completed high reference ({bk_type}) excluding session t",
            role="BREAKOUT_REFERENCE",
        )

    # Next overhead reference strictly above current close (+0.1% minimum separation)
    above = sorted(
        [lv for lv in levels if lv["adjusted_price"] > current_close * 1.001],
        key=lambda x: x["adjusted_price"],
    )
    next_overhead = above[0] if above else None
    if next_overhead is not None:
        _add(
            "NEXT_OVERHEAD_REFERENCE",
            next_overhead["adjusted_price"],
            next_overhead["raw_price"],
            f"derived_from:{next_overhead['level_type']}",
            next_overhead["reference_date"],
            next_overhead["known_from_session"],
            f"Nearest overhead reference strictly above current close ({next_overhead['level_type']})",
            role="OVERHEAD_CONTEXT",
        )

    # Nearest lower reference strictly below current close (-0.1% minimum separation)
    below = sorted(
        [lv for lv in levels if lv["adjusted_price"] < current_close * 0.999],
        key=lambda x: x["adjusted_price"],
        reverse=True,
    )
    nearest_lower = below[0] if below else None
    if nearest_lower is not None:
        _add(
            "NEAREST_LOWER_REFERENCE",
            nearest_lower["adjusted_price"],
            nearest_lower["raw_price"],
            f"derived_from:{nearest_lower['level_type']}",
            nearest_lower["reference_date"],
            nearest_lower["known_from_session"],
            f"Nearest lower reference strictly below current close ({nearest_lower['level_type']})",
            role="DOWNSIDE_CONTEXT",
        )

    levels.sort(key=lambda x: x["adjusted_price"], reverse=True)
    return {
        "levels": levels,
        "next_overhead_reference": next_overhead,
        "nearest_lower_reference": nearest_lower,
        "context_disclaimer": (
            "Approximate historical reference levels for chart context only. "
            "Never treated as guaranteed support/resistance or standalone trading signals."
        ),
    }
