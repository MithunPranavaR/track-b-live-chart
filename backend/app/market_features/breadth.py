"""Selected-Universe & Per-Index Breadth Engine (Phase 2 Section 9.2).

Non-negotiable rules:
- Scope is strictly the deduplicated union of the 10 configured Nifty indices (NEVER "all NSE breadth").
- Each multi-index stock is counted ONCE in `SELECTED_UNIVERSE` breadth and ONCE in each
  index it belongs to for `INDEX_MEMBERSHIP` breadth.
- Missing/invalid stocks are EXCLUDED from advance/decline/EMA denominators and reported explicitly
  in `excluded_or_missing_count` and `coverage_pct`.
- When `declines == 0`, A/D ratio returns `None` with `ad_ratio_status = NO_DECLINES_CAPPED` (NEVER infinity!).
- When `coverage_pct < minimum_coverage_pct` (default 90.0%), mark `breadth_status = LOW_COVERAGE`.
- Uses 50 EMA (NOT 50 SMA) consistently.
"""
from __future__ import annotations

import statistics
from typing import Any

from app.market_features.contracts import AdRatioStatus, BreadthStatus
from app.services.nse_swing.config_loader import ALLOWED_INDICES


def _compute_breadth_for_subset(
    *,
    scope: str,
    index_code: str | None,
    subset_members: list[dict[str, Any]],
    stock_features_by_key: dict[str, dict[str, Any]],
    min_coverage_pct: float = 90.0,
    ad_precision: float = 1e-8,
    prior_pct_above_ema20: dict[int, float | None] | None = None,
) -> dict[str, Any]:
    expected = len(subset_members)
    valid_n = 0
    advances = 0
    declines = 0
    unchanged = 0
    above_ema20 = 0
    above_rising_ema20 = 0
    above_ema50 = 0
    ema20_denom = 0
    ema50_denom = 0
    new_20d_h = 0
    new_20d_l = 0
    new_52w_h = 0
    new_52w_l = 0
    eligible_52w = 0
    r1_list: list[float] = []
    r3_list: list[float] = []
    r5_list: list[float] = []

    for m in subset_members:
        skey = m["security_key"]
        feat = stock_features_by_key.get(skey)
        if not feat or not feat.get("input_valid"):
            continue
        valid_n += 1

        rets = feat.get("returns") or {}
        r1 = (rets.get("1d") or {}).get("value")
        r3 = (rets.get("3d") or {}).get("value")
        r5 = (rets.get("5d") or {}).get("value")

        if r1 is not None:
            r1_list.append(float(r1))
            if float(r1) > ad_precision:
                advances += 1
            elif float(r1) < -ad_precision:
                declines += 1
            else:
                unchanged += 1
        if r3 is not None:
            r3_list.append(float(r3))
        if r5 is not None:
            r5_list.append(float(r5))

        ma = feat.get("moving_averages") or {}
        if ma.get("close_above_ema20") is not None:
            ema20_denom += 1
            if ma["close_above_ema20"]:
                above_ema20 += 1
                if ma.get("ema20_rising_5d") is True:
                    above_rising_ema20 += 1
        if ma.get("close_above_ema50") is not None:
            ema50_denom += 1
            if ma["close_above_ema50"]:
                above_ema50 += 1

        bk = feat.get("breakout") or {}
        refs = bk.get("references") or {}
        cur_close = feat.get("adjusted_close")
        if cur_close is not None:
            p20 = refs.get("prior_20d")
            if p20:
                if cur_close > p20["high"]:
                    new_20d_h += 1
                if cur_close < p20["low"]:
                    new_20d_l += 1
            p252 = refs.get("prior_252d")
            if p252:
                eligible_52w += 1
                if cur_close > p252["high"]:
                    new_52w_h += 1
                if cur_close < p252["low"]:
                    new_52w_l += 1

    excluded = expected - valid_n
    coverage_pct = round((valid_n / float(expected)) * 100.0, 2) if expected > 0 else 0.0

    if expected == 0 or valid_n == 0:
        b_status = BreadthStatus.DATA_INCOMPLETE.value
    elif coverage_pct < min_coverage_pct:
        b_status = BreadthStatus.LOW_COVERAGE.value
    else:
        b_status = BreadthStatus.AVAILABLE.value

    if valid_n == 0 or (advances == 0 and declines == 0 and unchanged == 0):
        ad_ratio: float | None = None
        ad_status = AdRatioStatus.NO_VALID_CONSTITUENTS.value
    elif declines == 0:
        ad_ratio = None
        ad_status = AdRatioStatus.NO_DECLINES_CAPPED.value
    else:
        ad_ratio = round(advances / float(declines), 6)
        ad_status = AdRatioStatus.AVAILABLE.value

    pct_abv20 = round(above_ema20 / float(ema20_denom), 6) if ema20_denom > 0 else None
    pct_abv_r20 = round(above_rising_ema20 / float(ema20_denom), 6) if ema20_denom > 0 else None
    pct_abv50 = round(above_ema50 / float(ema50_denom), 6) if ema50_denom > 0 else None

    priors = prior_pct_above_ema20 or {}
    ch_1d = round(pct_abv20 - priors[1], 6) if (pct_abv20 is not None and priors.get(1) is not None) else None
    ch_3d = round(pct_abv20 - priors[3], 6) if (pct_abv20 is not None and priors.get(3) is not None) else None
    ch_5d = round(pct_abv20 - priors[5], 6) if (pct_abv20 is not None and priors.get(5) is not None) else None

    return {
        "scope": scope,
        "index_code": index_code,
        "index_code_key": index_code or "ALL",
        "scope_disclaimer": (
            "Breadth calculated strictly over the deduplicated union of the 10 selected Nifty indices (NOT all NSE stocks)."
            if scope == "SELECTED_UNIVERSE"
            else f"Breadth calculated over current point-in-time constituents of {index_code}."
        ),
        "expected_constituent_count": expected,
        "valid_constituent_count": valid_n,
        "excluded_or_missing_count": excluded,
        "coverage_pct": coverage_pct,
        "breadth_status": b_status,
        "advances": advances,
        "declines": declines,
        "unchanged": unchanged,
        "advance_decline_ratio": ad_ratio,
        "ad_ratio_status": ad_status,
        "above_ema20_count": above_ema20,
        "ema20_valid_denominator": ema20_denom,
        "pct_above_ema20": pct_abv20,
        "above_rising_ema20_count": above_rising_ema20,
        "pct_above_rising_ema20": pct_abv_r20,
        "above_ema50_count": above_ema50,
        "ema50_valid_denominator": ema50_denom,
        "pct_above_ema50": pct_abv50,
        "new_20d_high_close_count": new_20d_h,
        "new_20d_low_close_count": new_20d_l,
        "new_52w_high_close_count": new_52w_h,
        "new_52w_low_close_count": new_52w_l,
        "new_52w_eligible_count": eligible_52w,
        "equal_weight_return_1d": round(statistics.mean(r1_list), 8) if r1_list else None,
        "equal_weight_return_3d": round(statistics.mean(r3_list), 8) if r3_list else None,
        "equal_weight_return_5d": round(statistics.mean(r5_list), 8) if r5_list else None,
        "breadth_change_1d_pp": ch_1d,
        "breadth_change_3d_pp": ch_3d,
        "breadth_change_5d_pp": ch_5d,
    }


def compute_all_breadth_snapshots(
    *,
    universe_members: list[dict[str, Any]],
    stock_features_by_key: dict[str, dict[str, Any]],
    min_coverage_pct: float = 90.0,
    ad_precision: float = 1e-8,
    prior_universe_pct_above_ema20: dict[int, float | None] | None = None,
) -> dict[str, Any]:
    """Compute overall deduplicated SELECTED_UNIVERSE breadth + per-index breadth for all 10 indices."""
    overall = _compute_breadth_for_subset(
        scope="SELECTED_UNIVERSE",
        index_code=None,
        subset_members=universe_members,
        stock_features_by_key=stock_features_by_key,
        min_coverage_pct=min_coverage_pct,
        ad_precision=ad_precision,
        prior_pct_above_ema20=prior_universe_pct_above_ema20,
    )

    by_index: dict[str, dict[str, Any]] = {}
    for code in ALLOWED_INDICES:
        idx_members = [m for m in universe_members if code in (m.get("memberships") or [])]
        by_index[code] = _compute_breadth_for_subset(
            scope="INDEX_MEMBERSHIP",
            index_code=code,
            subset_members=idx_members,
            stock_features_by_key=stock_features_by_key,
            min_coverage_pct=min_coverage_pct,
            ad_precision=ad_precision,
        )

    return {
        "selected_universe": overall,
        "by_index": by_index,
    }
