"""Deterministic 6-State Market Regime Classifier & Evidence Payload (Phase 2 Section 9.3–9.5).

STRICT PRECEDENCE ORDER (cannot overlap):
1. DATA_INCOMPLETE
2. RISK_OFF
3. STRONG_UPTREND
4. BROAD_RECOVERY
5. WEAK_MARKET
6. SIDEWAYS_MIXED

ZERO India VIX, ZERO ATR, ZERO Phase 3 market score points in Phase 2!
"""
from __future__ import annotations

from typing import Any

from app.market_features.contracts import AdRatioStatus, BreadthStatus, MarketRegime
from app.services.nse_swing.config_loader import ALLOWED_INDICES, BROAD_INDEX_CODES, SECTOR_INDEX_CODES


def _effective_ad_ratio(breadth: dict[str, Any]) -> tuple[float | None, bool]:
    """Return numeric A/D ratio and whether declines==0 bullish cap applies."""
    if breadth.get("ad_ratio_status") == AdRatioStatus.NO_DECLINES_CAPPED.value:
        return None, True
    val = breadth.get("advance_decline_ratio")
    return (float(val) if val is not None else None), False


def classify_market_regime(
    *,
    index_features_by_code: dict[str, dict[str, Any]],
    universe_breadth: dict[str, Any],
    index_breadth_by_code: dict[str, dict[str, Any]],
    regime_config: dict[str, Any],
    breadth_config: dict[str, Any],
    feature_set_version: str,
    config_hash: str,
) -> dict[str, Any]:
    """Evaluate exact Section 9.3 regime precedence and return factual deterministic evidence."""
    missing_inputs: list[str] = []
    caveats: list[str] = []

    nifty = index_features_by_code.get("NIFTY_50") or {}
    nifty_valid = bool(nifty.get("input_valid"))
    nifty_ma = nifty.get("moving_averages") or {}
    nifty_rets = nifty.get("returns") or {}

    n_close_gt_20 = nifty_ma.get("close_above_ema20")
    n_close_gt_50 = nifty_ma.get("close_above_ema50")
    n_ema20_rising = nifty_ma.get("ema20_rising_5d")
    n_reclaimed_20 = nifty_ma.get("reclaimed_ema20")
    n_ret_5d = (nifty_rets.get("5d") or {}).get("value")

    if not nifty_valid:
        missing_inputs.append("NIFTY_50_DAILY_SERIES_UNAVAILABLE_OR_NOT_FINAL")
    if n_close_gt_20 is None or n_ema20_rising is None:
        missing_inputs.append("NIFTY_50_EMA20_HISTORY_INCOMPLETE")
    if n_close_gt_50 is None:
        missing_inputs.append("NIFTY_50_EMA50_HISTORY_INCOMPLETE")

    min_cov = float(breadth_config.get("minimum_coverage_pct", 90.0))
    b_cov = float(universe_breadth.get("coverage_pct") or 0.0)
    b_status = universe_breadth.get("breadth_status")
    b_pct20 = universe_breadth.get("pct_above_ema20")
    b_change_3d = universe_breadth.get("breadth_change_3d_pp")
    ad_val, ad_no_declines_bullish = _effective_ad_ratio(universe_breadth)

    breadth_adequate = (b_status == BreadthStatus.AVAILABLE.value) and (b_cov >= min_cov) and (b_pct20 is not None)
    if not breadth_adequate:
        missing_inputs.append(f"SELECTED_UNIVERSE_BREADTH_COVERAGE_BELOW_MIN({b_cov:.1f}%<{min_cov:.1f}%)")
        caveats.append(f"Breadth status is {b_status} ({b_cov:.1f}% coverage vs {min_cov:.1f}% minimum).")

    # Cross-index diagnostics across all 10 configured indices
    indices_below_falling_ema20: list[str] = []
    indices_recovery_confirmed: dict[str, list[str]] = {}
    missing_indices: list[str] = []

    for code in ALLOWED_INDICES:
        idx = index_features_by_code.get(code) or {}
        if not idx.get("input_valid"):
            missing_indices.append(code)
            continue
        ima = idx.get("moving_averages") or {}
        ir5 = ((idx.get("returns") or {}).get("5d") or {}).get("value")
        c_abv20 = ima.get("close_above_ema20")
        e20_up = ima.get("ema20_rising_5d")

        if c_abv20 is False and e20_up is False:
            indices_below_falling_ema20.append(code)

        tests_passed: list[str] = []
        if ir5 is not None and float(ir5) > 0:
            tests_passed.append("POSITIVE_5D_RETURN")
        if c_abv20 is True and e20_up is True:
            tests_passed.append("ABOVE_RISING_EMA20")
        if tests_passed:
            indices_recovery_confirmed[code] = tests_passed

    if missing_indices:
        caveats.append(f"Missing/incomplete index series: {', '.join(missing_indices)}")

    # Thresholds from config
    ro_cfg = regime_config.get("risk_off") or {}
    su_cfg = regime_config.get("strong_uptrend") or {}
    br_cfg = regime_config.get("broad_recovery") or {}
    wk_cfg = regime_config.get("weak_market") or {}

    ro_b_max = float(ro_cfg.get("breadth_above_ema20_max_pct", 0.30))
    ro_ad_max = float(ro_cfg.get("advance_decline_ratio_max", 0.67))
    ro_alt_idx = int(ro_cfg.get("alternate_indices_below_falling_ema20_min_count", 7))
    ro_alt_b_max = float(ro_cfg.get("alternate_breadth_above_ema20_max_pct", 0.35))
    ro_alt_ad_max = float(ro_cfg.get("alternate_advance_decline_ratio_max", 0.75))

    su_b_min = float(su_cfg.get("breadth_above_ema20_min_pct", 0.60))
    su_ad_min = float(su_cfg.get("advance_decline_ratio_min", 1.50))

    br_b_min = float(br_cfg.get("breadth_above_ema20_min_pct", 0.50))
    br_idx_min = int(br_cfg.get("cross_index_confirmation_min_count", 6))

    wk_b_max = float(wk_cfg.get("breadth_above_ema20_max_pct", 0.45))
    wk_ad_max = float(wk_cfg.get("advance_decline_ratio_max", 1.0))

    # Helper checks for A/D comparisons (zero declines = infinitely bullish!)
    def _ad_le(thresh: float) -> bool:
        if ad_no_declines_bullish:
            return False
        return ad_val is not None and ad_val <= thresh

    def _ad_lt(thresh: float) -> bool:
        if ad_no_declines_bullish:
            return False
        return ad_val is not None and ad_val < thresh

    def _ad_ge(thresh: float) -> bool:
        if ad_no_declines_bullish:
            return True
        return ad_val is not None and ad_val >= thresh

    # --- A. DATA_INCOMPLETE ---
    is_data_incomplete = (
        not nifty_valid
        or n_close_gt_20 is None
        or n_close_gt_50 is None
        or n_ema20_rising is None
        or not breadth_adequate
    )

    # --- B. RISK_OFF ---
    ro_cond_1 = (
        (n_close_gt_20 is False)
        and (n_ema20_rising is False)
        and (b_pct20 is not None and b_pct20 <= ro_b_max)
        and _ad_le(ro_ad_max)
    )
    ro_cond_2 = (
        len(indices_below_falling_ema20) >= ro_alt_idx
        and (b_pct20 is not None and b_pct20 <= ro_alt_b_max)
        and _ad_le(ro_alt_ad_max)
    )
    is_risk_off = (not is_data_incomplete) and (ro_cond_1 or ro_cond_2)

    # --- C. STRONG_UPTREND ---
    is_strong_uptrend = (
        (not is_data_incomplete)
        and (not is_risk_off)
        and (n_close_gt_20 is True)
        and (n_close_gt_50 is True)
        and (n_ema20_rising is True)
        and (b_pct20 is not None and b_pct20 >= su_b_min)
        and _ad_ge(su_ad_min)
        and breadth_adequate
    )

    # --- D. BROAD_RECOVERY ---
    nifty_rec_trigger = (n_ret_5d is not None and float(n_ret_5d) > 0) or (n_reclaimed_20 is True)
    breadth_improved_3d = b_change_3d is not None and float(b_change_3d) > 0
    is_broad_recovery = (
        (not is_data_incomplete)
        and (not is_risk_off)
        and (not is_strong_uptrend)
        and nifty_rec_trigger
        and (b_pct20 is not None and b_pct20 >= br_b_min)
        and breadth_improved_3d
        and len(indices_recovery_confirmed) >= br_idx_min
    )

    # --- E. WEAK_MARKET ---
    is_weak_market = (
        (not is_data_incomplete)
        and (not is_risk_off)
        and (not is_strong_uptrend)
        and (not is_broad_recovery)
        and (n_close_gt_20 is False)
        and (n_close_gt_50 is False)
        and (n_ema20_rising is False)
        and ((b_pct20 is not None and b_pct20 < wk_b_max) or _ad_lt(wk_ad_max))
    )

    # Final precedence resolution
    if is_data_incomplete:
        regime = MarketRegime.DATA_INCOMPLETE.value
    elif is_risk_off:
        regime = MarketRegime.RISK_OFF.value
    elif is_strong_uptrend:
        regime = MarketRegime.STRONG_UPTREND.value
    elif is_broad_recovery:
        regime = MarketRegime.BROAD_RECOVERY.value
    elif is_weak_market:
        regime = MarketRegime.WEAK_MARKET.value
    else:
        regime = MarketRegime.SIDEWAYS_MIXED.value

    boolean_tests = {
        "data_incomplete": is_data_incomplete,
        "risk_off_primary": ro_cond_1,
        "risk_off_alternate": ro_cond_2,
        "strong_uptrend": is_strong_uptrend,
        "broad_recovery": is_broad_recovery,
        "broad_recovery_nifty_trigger": nifty_rec_trigger,
        "broad_recovery_breadth_improved_3d": breadth_improved_3d,
        "broad_recovery_indices_confirmed": indices_recovery_confirmed,
        "weak_market": is_weak_market,
        "india_vix_used": False,
        "atr_used": False,
    }

    input_values = {
        "nifty50_close": nifty.get("close"),
        "nifty50_return_5d": n_ret_5d,
        "nifty50_close_above_ema20": n_close_gt_20,
        "nifty50_close_above_ema50": n_close_gt_50,
        "nifty50_ema20_rising_5d": n_ema20_rising,
        "nifty50_reclaimed_ema20": n_reclaimed_20,
        "universe_pct_above_ema20": b_pct20,
        "universe_breadth_change_3d_pp": b_change_3d,
        "universe_ad_ratio": ad_val,
        "universe_ad_status": universe_breadth.get("ad_ratio_status"),
        "universe_coverage_pct": b_cov,
        "indices_below_falling_ema20_count": len(indices_below_falling_ema20),
        "indices_below_falling_ema20": indices_below_falling_ema20,
        "indices_recovery_confirmed_count": len(indices_recovery_confirmed),
    }

    # Deterministic factual evidence summary (NO LLM!)
    ad_display = (
        "NO_DECLINES_CAPPED"
        if ad_no_declines_bullish
        else (f"{ad_val:.2f}" if ad_val is not None else "UNAVAILABLE")
    )
    pct20_display = f"{b_pct20 * 100:.1f}%" if b_pct20 is not None else "UNAVAILABLE"
    evidence_text = (
        f"Market regime classified as {regime} (feature_set={feature_set_version}). "
        f"Nifty 50 close={nifty.get('close')}, above_EMA20={n_close_gt_20}, above_EMA50={n_close_gt_50}, "
        f"EMA20_rising_5d={n_ema20_rising}. Selected 10-index universe breadth: {pct20_display} above 20 EMA, "
        f"A/D={ad_display}, coverage={b_cov:.1f}% ({universe_breadth.get('valid_constituent_count')}/"
        f"{universe_breadth.get('expected_constituent_count')}). "
        f"Indices below falling 20 EMA: {len(indices_below_falling_ema20)}/10; "
        f"indices meeting recovery criteria: {len(indices_recovery_confirmed)}/10."
    )

    # Cross-index leadership ordering strictly by 5-session return
    index_summary_rows: list[dict[str, Any]] = []
    for code in ALLOWED_INDICES:
        idx = index_features_by_code.get(code) or {}
        ib = index_breadth_by_code.get(code) or {}
        r5 = ((idx.get("returns") or {}).get("5d") or {}).get("value")
        index_summary_rows.append({
            "index_code": code,
            "display_name": idx.get("display_name", code),
            "index_kind": "SECTOR" if code in SECTOR_INDEX_CODES else "BROAD_MARKET",
            "close": idx.get("close"),
            "return_1d": ((idx.get("returns") or {}).get("1d") or {}).get("value"),
            "return_5d": r5,
            "return_20d": ((idx.get("returns") or {}).get("20d") or {}).get("value"),
            "rs_vs_nifty_5d": idx.get("rs_vs_nifty_5d"),
            "rs_vs_nifty_status": idx.get("rs_vs_nifty_status"),
            "close_above_ema20": (idx.get("moving_averages") or {}).get("close_above_ema20"),
            "ema20_rising_5d": (idx.get("moving_averages") or {}).get("ema20_rising_5d"),
            "close_above_ema50": (idx.get("moving_averages") or {}).get("close_above_ema50"),
            "pct_above_ema20": ib.get("pct_above_ema20"),
            "coverage_pct": ib.get("coverage_pct"),
            "overall_status": idx.get("overall_status", "SOURCE_MISSING"),
        })

    leadership = sorted(
        index_summary_rows,
        key=lambda x: (x["return_5d"] is not None, x["return_5d"] if x["return_5d"] is not None else -999.0),
        reverse=True,
    )
    for rk, row in enumerate(leadership, start=1):
        row["leadership_rank_by_5d_return"] = rk if row["return_5d"] is not None else None

    market_insight = {
        "regime": regime,
        "feature_set_version": feature_set_version,
        "config_hash": config_hash,
        "leadership_metric": "return_5d",
        "nifty50": {
            "close": nifty.get("close"),
            "returns": nifty.get("returns"),
            "moving_averages": nifty.get("moving_averages"),
        },
        "selected_universe_breadth": universe_breadth,
        "ten_indices_leadership": leadership,
        "sector_indices": [r for r in leadership if r["index_kind"] == "SECTOR"],
        "broad_indices": [r for r in leadership if r["index_kind"] == "BROAD_MARKET"],
        "data_quality_caveats": caveats,
        "missing_inputs": missing_inputs,
        "phase2_scope_note": "Read-only market intelligence; Phase 3 owns the 10-point market score and trade suppression policy.",
    }

    return {
        "regime": regime,
        "boolean_tests": boolean_tests,
        "input_values": input_values,
        "missing_inputs": missing_inputs,
        "evidence_text": evidence_text,
        "market_insight": market_insight,
    }
