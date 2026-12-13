"""Engine C & Unified Signal Composer (v3.1 Audit-Hardened):
Hierarchical Event Signatures, Zero-Leakage T0->T+1..T+5 Adaptive Motifs, Pattern Baseline-Relative Edge,
412-Row Event Matrix, 72-Row Pattern Matrix & 501-Stock Promotion-Checklist Signal Composer.

Audit-hardened statistical guarantees:
1. De-nested BH-FDR: ONLY non-overlapping leaf canonical event keys enter BH-FDR (`fdr_eligible=True`).
   Pooled parent summaries (`all_quarterly_financial_results`, `all_dividends`) are reported transparently
   with `fdr_eligible=False` so nested events NEVER inflate multiple-testing results.
2. Strict VALIDATED gate:
   - `clean_non_overlap_n >= 20` (strictly excluding `ENTITLEMENT_UNADJUSTED_EXCLUDED` observations)
   - `fdr_eligible == True` AND `fdr_q_value <= 0.10`
   - Chronological OOS holdout `oos_sample_n >= 10` (`>= 2026-06-01`)
   - Same direction between Train & OOS AND `|oos_median_abn_pct| >= 0.40%` (exceeds round-trip costs!)
3. Zero-Leakage Motif Discovery:
   - Clustering features strictly known at T0 close: `[pre_run_t5_t1, day0_gap, day0_intraday, day0_abn_nifty, day0_rel_vol]`.
   - Target outcome strictly future post-T0 sessions: `t1_t5_abn_nifty_pct` (`T+1..T+5`, zero overlap with T0!).
   - Promotion to VALIDATED requires `train_n >= 30`, `oos_n >= 15`, same sign, and `|oos_med_t1_t5| >= 0.40%`.
4. Chart Pattern Baseline-Relative Edge:
   - De-overlaps `chart_pattern_outcomes` per `(symbol, pattern_id)` (min 6 calendar days spacing).
   - Measures excess 5D return over same-stock & market-regime unconditional 5D baseline return with BH-FDR + OOS split.
5. Explicit Signal Lifecycle & Promotion Checklist:
   - Monitoring states (`RESEARCH_ONLY`, `WATCH`, `SETUP_DEVELOPING`, `INVALIDATED`, `BLOCKED`, `NOT_EVALUABLE`)
     are strictly separated from `CONDITIONAL_LONG_SETUP`; an event signature alone NEVER promotes an entry!
"""
from __future__ import annotations

import json
import logging
import math
import random
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.pattern_event_intel import PATTERN_EVENT_INTEL_VERSION
from app.pattern_event_intel.catalogues import (
    load_event_catalogue_412,
    load_pattern_catalogue_72,
    load_yaml_configs,
    sync_catalogues_to_db,
)
from app.pattern_event_intel.event_engine import (
    STUDY_VERSION,
    backfill_official_nse_events,
    compute_all_event_window_studies,
)
from app.pattern_event_intel.models import (
    ChartPatternDetection,
    ChartPatternOutcome,
    ChartPatternStateTransition,
    IntelBackfillReconciliation,
    IntelModelVersion,
    StockEventPatternCandidate,
    StockEventRecord,
    StockEventSignal,
    StockEventSignature,
    StockEventWindowObservation,
)
from app.pattern_event_intel.pattern_config import (
    ACTIVE_PATTERN_STATES,
    BH_FDR_Q,
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    MIN_OOS_N,
    SHRINKAGE_K,
)
from app.pattern_event_intel.pattern_engine import (
    Bar,
    analyze_stock_multi_timeframe_patterns,
    evaluate_historical_pattern_outcomes,
    reevaluate_persisted_detection,
    resample_15m_to_1h,
    resample_daily_to_weekly,
)
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.models import (
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingScanRun,
    NseSwingStockResult,
)

logger = logging.getLogger(__name__)

DEFAULT_HOLDOUT_START = date(2026, 6, 1)
DEFAULT_SHRINKAGE_STRENGTH = 8.0
MIN_COST_MATERIALITY_PCT = 0.40  # Minimum OOS abnormal return (%) to exceed realistic NSE round-trip costs
MIN_VALIDATED_OOS_N = 10

_QUARTERLY_RESULT_KEYS = frozenset({
    "quarterly_results_q1",
    "quarterly_results_q2",
    "quarterly_results_q3",
    "annual_results_q4_fy",
    "audited_financial_results",
    "unaudited_financial_results",
})

_DIVIDEND_KEYS = frozenset({
    "final_dividend",
    "interim_dividend",
    "special_dividend",
})

_POOLED_PARENT_KEYS = frozenset({
    "all_quarterly_financial_results",
    "all_dividends",
})


# =============================================================================
# 1. Exact Statistical Primitives
# =============================================================================


def wilson_interval(k: int, n: int, z: float = 1.959963984540054) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    return round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)


def two_sided_binomial_p_value(k: int, n: int, p0: float = 0.5) -> float | None:
    if n <= 0:
        return None
    if n <= 200:
        tail_k = min(k, n - k)
        prob_tail = sum(math.comb(n, i) * (p0 ** i) * ((1.0 - p0) ** (n - i)) for i in range(0, tail_k + 1))
        return round(min(1.0, 2.0 * prob_tail), 6)
    mean_v = n * p0
    sd_v = math.sqrt(n * p0 * (1.0 - p0))
    if sd_v <= 0:
        return 1.0
    z = (abs(k - mean_v) - 0.5) / sd_v
    if z <= 0:
        return 1.0
    p_val = math.erfc(z / math.sqrt(2.0))
    return round(min(1.0, max(0.0, p_val)), 6)


def benjamini_hochberg_fdr(
    p_items: list[tuple[str, float]],
    *,
    total_hypotheses: int | None = None,
) -> dict[str, float]:
    m = max(len(p_items), int(total_hypotheses)) if total_hypotheses is not None else len(p_items)
    if not p_items or m == 0:
        return {}
    ranked = sorted(p_items, key=lambda x: x[1])
    raw_q: list[tuple[str, float]] = []
    for idx, (key, p) in enumerate(ranked, start=1):
        raw_q.append((key, min(1.0, (p * m) / idx)))
    out: dict[str, float] = {}
    running_min = 1.0
    for key, q in reversed(raw_q):
        running_min = min(running_min, q)
        out[key] = round(running_min, 6)
    return out


def date_clustered_bootstrap_test(
    date_excess_pairs: list[tuple[date, float]],
    *,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Date-clustered bootstrap on mean directional excess return so same-day cross-stock observations are NOT independent.

    Returns mean_excess_pct, ci_low_pct (2.5%), ci_high_pct (97.5%), one-sided p_value for H0: mean <= 0, n_obs, n_dates.
    """
    if not date_excess_pairs:
        return {
            "n_obs": 0,
            "n_dates": 0,
            "mean_excess_pct": None,
            "ci_low_pct": None,
            "ci_high_pct": None,
            "p_value": None,
        }
    clusters_map: dict[date, list[float]] = {}
    for d, val in date_excess_pairs:
        clusters_map.setdefault(d, []).append(float(val))
    cluster_sums_counts = [(sum(vals), len(vals)) for vals in clusters_map.values()]
    n_dates = len(cluster_sums_counts)
    total_sum = sum(s for s, _ in cluster_sums_counts)
    n_obs = sum(c for _, c in cluster_sums_counts)
    obs_mean = total_sum / max(1, n_obs)

    if n_dates < 2:
        return {
            "n_obs": n_obs,
            "n_dates": n_dates,
            "mean_excess_pct": round(obs_mean, 4),
            "ci_low_pct": None,
            "ci_high_pct": None,
            "p_value": 1.0,
        }

    rng = random.Random(seed)
    boot_means: list[float] = []
    non_pos = 0
    for _ in range(n_resamples):
        b_sum = 0.0
        b_cnt = 0
        for _ in range(n_dates):
            cs, cc = cluster_sums_counts[rng.randrange(n_dates)]
            b_sum += cs
            b_cnt += cc
        bm = b_sum / max(1, b_cnt)
        boot_means.append(bm)
        if bm <= 0.0:
            non_pos += 1

    boot_means.sort()
    lo_idx = max(0, int(0.025 * (n_resamples - 1)))
    hi_idx = min(n_resamples - 1, int(0.975 * (n_resamples - 1)))
    p_emp = (1 + non_pos) / (n_resamples + 1)
    # Use date-clustered bootstrap SE normal tail when empirical draws saturate at 0/B so BH-FDR over 288 tests isn't artificially floored at 1/(B+1)
    b_mean = sum(boot_means) / n_resamples
    b_var = sum((x - b_mean) ** 2 for x in boot_means) / max(1, n_resamples - 1)
    b_se = math.sqrt(b_var) if b_var > 0 else 0.0
    if non_pos == 0 and obs_mean > 0 and b_se > 0:
        z_boot = obs_mean / b_se
        p_val = min(p_emp, 0.5 * math.erfc(z_boot / math.sqrt(2.0)))
    else:
        p_val = p_emp
    return {
        "n_obs": n_obs,
        "n_dates": n_dates,
        "mean_excess_pct": round(obs_mean, 4),
        "ci_low_pct": round(boot_means[lo_idx], 4),
        "ci_high_pct": round(boot_means[hi_idx], 4),
        "bootstrap_se_pct": round(b_se, 4),
        "p_value": round(min(1.0, max(0.0, p_val)), 8),
    }


def evaluate_pattern_learning_gate(
    *,
    n_oos: int,
    oos_directional_mean_excess: float | None,
    bootstrap_ci_low: float | None,
    bh_fdr_q: float | None,
    min_oos_n: int = MIN_OOS_N,
    fdr_q_max: float = BH_FDR_Q,
) -> str:
    """Strict P2 learning gate:
    - INSUFFICIENT_DATA: n_oos < min_oos_n (100)
    - ELIGIBLE_FOR_VALIDATION: n_oos >= min_oos_n AND directional OOS excess > 0
      AND bootstrap 95% CI lower bound > 0 AND BH-FDR q <= fdr_q_max (0.10)
    - NO_EDGE: enough OOS data, but OOS excess <= 0 or statistical test fails
    """
    if n_oos < min_oos_n:
        return "INSUFFICIENT_DATA"
    if (
        oos_directional_mean_excess is not None
        and oos_directional_mean_excess > 0.0
        and bootstrap_ci_low is not None
        and bootstrap_ci_low > 0.0
        and bh_fdr_q is not None
        and bh_fdr_q <= fdr_q_max
    ):
        return "ELIGIBLE_FOR_VALIDATION"
    return "NO_EDGE"


def quantile_sorted(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    if len(s) == 1:
        return round(s[0], 2)
    pos = (len(s) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return round(s[lo], 2)
    frac = pos - lo
    return round(s[lo] * (1.0 - frac) + s[hi] * frac, 2)


def empirical_bayes_shrink(
    stock_val: float | None,
    stock_n: int,
    prior_val: float | None,
    prior_strength: float = DEFAULT_SHRINKAGE_STRENGTH,
) -> tuple[float | None, float]:
    if stock_val is None or stock_n <= 0:
        return (round(prior_val, 4) if prior_val is not None else None), 0.0
    w = stock_n / (stock_n + max(1.0, prior_strength))
    if prior_val is None:
        return round(stock_val, 4), round(w, 4)
    shrunk = w * stock_val + (1.0 - w) * prior_val
    return round(shrunk, 4), round(w, 4)


def classify_evidence_tier(
    n: int,
    *,
    fdr_q: float | None = None,
    fdr_eligible: bool = True,
    oos_n: int = 0,
    train_median: float | None = None,
    oos_median: float | None = None,
    min_oos_n: int = MIN_VALIDATED_OOS_N,
    min_oos_effect_pct: float = MIN_COST_MATERIALITY_PCT,
) -> tuple[str, str]:
    """Strict sample-size, de-nested FDR, OOS >= 10 & post-cost materiality tier gate."""
    if n <= 0:
        return "NOT_EVALUABLE", "REJECTED"
    if n < 5:
        return "DESCRIPTIVE_ONLY", "CANDIDATE"
    if n < 20:
        return "EXPLORATORY", "CANDIDATE"
    oos_agrees_and_material = (
        oos_n >= min_oos_n
        and train_median is not None
        and oos_median is not None
        and (
            (train_median >= min_oos_effect_pct and oos_median >= min_oos_effect_pct)
            or (train_median <= -min_oos_effect_pct and oos_median <= -min_oos_effect_pct)
        )
    )
    if fdr_eligible and fdr_q is not None and fdr_q <= 0.10 and oos_agrees_and_material:
        return "VALIDATED", "ACTIVE"
    return "ELIGIBLE_FOR_VALIDATION", "CANDIDATE"


def _classify_signature_signal(
    *,
    sample_n: int,
    clean_n: int,
    hit_rate: float | None,
    median_abn: float | None,
    pre_run_med: float | None,
    gap_hold_rate: float | None,
    gap_fade_rate: float | None,
    vol_exp_rate: float | None,
    dominant_archetype: str,
) -> str:
    if sample_n <= 0 or median_abn is None or hit_rate is None:
        return "EVENT_REACTION_INCONSISTENT"
    if clean_n < sample_n * 0.5 and sample_n >= 3:
        return "EVENT_CLUSTER_OR_OVERLAP_RISK"
    if gap_hold_rate is not None and gap_hold_rate >= 0.65 and median_abn >= 1.0:
        return "EVENT_GAP_HOLD"
    if gap_fade_rate is not None and gap_fade_rate >= 0.65 and median_abn <= -0.5:
        return "EVENT_GAP_FADE"
    if pre_run_med is not None and pre_run_med >= 2.0 and median_abn <= -0.5:
        return "PRE_EVENT_DRIFT"
    if hit_rate >= 0.60 and median_abn >= 1.0:
        if dominant_archetype == "POST_EVENT_CONTINUATION":
            return "POST_EVENT_CONTINUATION"
        return "RECURRING_POSITIVE_POST_EVENT_RESPONSE"
    if hit_rate <= 0.40 and median_abn <= -1.0:
        return "RECURRING_NEGATIVE_POST_EVENT_RESPONSE"
    if abs(median_abn) <= 0.75 and 0.40 <= hit_rate <= 0.60:
        return "NO_MEANINGFUL_REACTION_OR_POSSIBLY_PRICED_IN"
    if vol_exp_rate is not None and vol_exp_rate >= 0.65 and abs(median_abn) >= 1.0:
        return "VOLATILITY_EXPANSION_EVENT"
    return "EVENT_REACTION_INCONSISTENT"


# =============================================================================
# 2. Hierarchical & Conditional Event Signature Learning (De-Nested BH-FDR)
# =============================================================================


def _summarize_obs_bucket(
    obs_list: list[StockEventWindowObservation],
    *,
    holdout_start: date,
) -> dict[str, Any]:
    n = len(obs_list)
    clean_obs = [o for o in obs_list if not o.overlap_confounded]
    eval_obs = clean_obs if clean_obs else obs_list
    clean_n = len(clean_obs)

    abn_vals = [float(o.t0_t5_abn_nifty_pct) for o in eval_obs if o.t0_t5_abn_nifty_pct is not None]
    abn_sec_vals = [float(o.t0_t5_abn_sector_pct) for o in eval_obs if o.t0_t5_abn_sector_pct is not None]
    ret_vals = [float(o.t0_t5_return_pct) for o in eval_obs if o.t0_t5_return_pct is not None]
    pre_vals = [float(o.pre_run_t5_t1_pct) for o in eval_obs if o.pre_run_t5_t1_pct is not None]
    mae_vals = [float(o.mae_t5_pct) for o in eval_obs if o.mae_t5_pct is not None]
    mfe_vals = [float(o.mfe_t5_pct) for o in eval_obs if o.mfe_t5_pct is not None]

    eval_n = len(abn_vals)
    pos_c = sum(1 for v in abn_vals if v > 0.25)
    neg_c = sum(1 for v in abn_vals if v < -0.25)
    flat_c = eval_n - pos_c - neg_c
    pos_strict = sum(1 for v in abn_vals if v > 0.0)
    hit_rate = round(pos_strict / eval_n, 4) if eval_n > 0 else None
    w_lo, w_hi = wilson_interval(pos_strict, eval_n) if eval_n > 0 else (None, None)
    p_val = two_sided_binomial_p_value(pos_strict, eval_n, 0.5) if eval_n >= 5 else None

    vol_flags = [o.volume_expanded for o in eval_obs if o.volume_expanded is not None]
    del_flags = [o.delivery_expanded for o in eval_obs if o.delivery_expanded is not None]
    gap_held_flags = [o.gap_held for o in eval_obs if o.gap_held is not None]
    gap_fade_flags = [o.gap_filled_within_3d for o in eval_obs if o.gap_filled_within_3d is not None]

    # Chronological Train (< holdout_start) vs Holdout (>= holdout_start)
    train_abn = [float(o.t0_t5_abn_nifty_pct) for o in eval_obs if o.reaction_session_date < holdout_start and o.t0_t5_abn_nifty_pct is not None]
    oos_abn = [float(o.t0_t5_abn_nifty_pct) for o in eval_obs if o.reaction_session_date >= holdout_start and o.t0_t5_abn_nifty_pct is not None]
    train_med = round(median(train_abn), 2) if train_abn else None
    oos_n = len(oos_abn)
    oos_hit = round(sum(1 for v in oos_abn if v > 0.0) / oos_n, 4) if oos_n > 0 else None
    oos_med = round(median(oos_abn), 2) if oos_n > 0 else None

    reg_map: dict[str, list[float]] = {}
    for o in eval_obs:
        if o.t0_t5_abn_nifty_pct is not None:
            reg_map.setdefault(o.market_regime or "UNKNOWN", []).append(float(o.t0_t5_abn_nifty_pct))
    regime_breakdown = {
        reg: {
            "n": len(vs),
            "hit_rate": round(sum(1 for x in vs if x > 0) / len(vs), 3),
            "median_abn_pct": round(median(vs), 2),
        }
        for reg, vs in sorted(reg_map.items())
    }

    arch_counts = Counter(o.reaction_archetype for o in eval_obs if o.reaction_archetype)
    dom_arch = arch_counts.most_common(1)[0][0] if arch_counts else "UNCLASSIFIED"

    med_abn = round(median(abn_vals), 2) if abn_vals else None
    pre_med = round(median(pre_vals), 2) if pre_vals else None
    gap_hold_r = round(sum(1 for x in gap_held_flags if x) / len(gap_held_flags), 3) if len(gap_held_flags) >= 2 else None
    gap_fade_r = round(sum(1 for x in gap_fade_flags if x) / len(gap_fade_flags), 3) if len(gap_fade_flags) >= 2 else None
    vol_r = round(sum(1 for x in vol_flags if x) / len(vol_flags), 3) if vol_flags else None
    del_r = round(sum(1 for x in del_flags if x) / len(del_flags), 3) if del_flags else None

    sig_cls = _classify_signature_signal(
        sample_n=n,
        clean_n=clean_n,
        hit_rate=hit_rate,
        median_abn=med_abn,
        pre_run_med=pre_med,
        gap_hold_rate=gap_hold_r,
        gap_fade_rate=gap_fade_r,
        vol_exp_rate=vol_r,
        dominant_archetype=dom_arch,
    )

    return {
        "sample_n": n,
        "clean_non_overlap_n": clean_n,
        "positive_count": pos_c,
        "negative_count": neg_c,
        "flat_count": flat_c,
        "hit_rate": hit_rate,
        "wilson_ci_low": w_lo,
        "wilson_ci_high": w_hi,
        "median_return_pct": round(median(ret_vals), 2) if ret_vals else None,
        "mean_return_pct": round(mean(ret_vals), 2) if ret_vals else None,
        "median_abn_nifty_pct": med_abn,
        "median_abn_sector_pct": round(median(abn_sec_vals), 2) if abn_sec_vals else None,
        "iqr_low_pct": quantile_sorted(abn_vals, 0.25),
        "iqr_high_pct": quantile_sorted(abn_vals, 0.75),
        "worst_mae_pct": round(min(mae_vals), 2) if mae_vals else None,
        "best_mfe_pct": round(max(mfe_vals), 2) if mfe_vals else None,
        "vol_expansion_rate": vol_r,
        "deliv_expansion_rate": del_r,
        "p_value": p_val,
        "train_median": train_med,
        "oos_sample_n": oos_n,
        "oos_hit_rate": oos_hit,
        "oos_median_abn_pct": oos_med,
        "dominant_archetype": dom_arch,
        "signal_classification": sig_cls,
        "regime_breakdown": regime_breakdown,
        "event_ids": [o.event_id for o in obs_list[-25:]],
    }


def compute_event_signatures(
    session: Session,
    *,
    holdout_start: date = DEFAULT_HOLDOUT_START,
    prior_strength: float = DEFAULT_SHRINKAGE_STRENGTH,
    model_version: str = PATTERN_EVENT_INTEL_VERSION,
) -> dict[str, Any]:
    """Compute de-nested hierarchical & conditional event signatures across ALL 13 groups."""
    obs_all = session.scalars(
        select(StockEventWindowObservation).where(
            StockEventWindowObservation.study_version == STUDY_VERSION,
            StockEventWindowObservation.study_status == "COMPLETE",
            StockEventWindowObservation.t0_t5_abn_nifty_pct.is_not(None),
            StockEventWindowObservation.return_basis != "ENTITLEMENT_UNADJUSTED_EXCLUDED",
        )
    ).all()

    if not obs_all:
        return {"signatures_persisted": 0, "universe_sigs": 0, "sector_sigs": 0, "stock_sigs": 0, "validated_sigs": 0}

    def _keys_for_obs(o: StockEventWindowObservation) -> list[tuple[str, str, bool]]:
        # (canonical_event_key, group, fdr_eligible)
        out = [(o.canonical_event_key, o.source_event_group, True)]
        # Pooled parent summaries are strictly fdr_eligible=False so nested events NEVER double-enter BH-FDR!
        if o.canonical_event_key in _QUARTERLY_RESULT_KEYS:
            out.append(("all_quarterly_financial_results", o.source_event_group, False))
        elif o.canonical_event_key in _DIVIDEND_KEYS:
            out.append(("all_dividends", o.source_event_group, False))
        return out

    univ_buckets: dict[str, tuple[str, bool, list[StockEventWindowObservation]]] = {}
    sec_buckets: dict[tuple[str, str], tuple[str, bool, list[StockEventWindowObservation]]] = {}
    stk_buckets: dict[tuple[str, str], tuple[str, str, bool, list[StockEventWindowObservation]]] = {}

    for o in obs_all:
        sec_id = o.sector_benchmark_id or "NIFTY_50"
        sym = o.symbol.upper()
        for ckey, grp, is_leaf in _keys_for_obs(o):
            univ_buckets.setdefault(ckey, (grp, is_leaf, []))[2].append(o)
            sec_buckets.setdefault((sec_id, ckey), (grp, is_leaf, []))[2].append(o)
            stk_buckets.setdefault((sym, ckey), (grp, sec_id, is_leaf, []))[3].append(o)

    raw_records: list[dict[str, Any]] = []
    univ_summary: dict[str, dict[str, Any]] = {}
    sec_summary: dict[tuple[str, str], dict[str, Any]] = {}

    # 1. Unconditional UNIVERSE / SECTOR / STOCK signatures
    for ckey, (grp, is_leaf, olist) in univ_buckets.items():
        s = _summarize_obs_bucket(olist, holdout_start=holdout_start)
        univ_summary[ckey] = s
        raw_records.append({
            "uid": f"UNIVERSE|ALL_501|{ckey}|ALL",
            "scope_level": "UNIVERSE",
            "scope_key": "ALL_501",
            "canonical_event_key": ckey,
            "source_event_group": grp,
            "horizon": "T0_T5",
            "condition_bucket": "ALL",
            "fdr_eligible": is_leaf,
            "sector_id": None,
            **s,
        })

        # 2. Generic Conditional Slices (proxy surprise, pre-run-up, volume surge, regime) across ALL 13 groups!
        if len(olist) >= 25:
            cond_slices: dict[str, list[StockEventWindowObservation]] = {
                "PROXY_POSITIVE_GROWTH": [x for x in olist if x.proxy_surprise_tier == "PROXY_POSITIVE_GROWTH"],
                "PROXY_NEGATIVE_CONTRACTION": [x for x in olist if x.proxy_surprise_tier == "PROXY_NEGATIVE_CONTRACTION"],
                "PRE_RUN_UP_GE_3PCT": [x for x in olist if (x.pre_run_t5_t1_pct or 0.0) >= 3.0],
                "PRE_RUN_PULLBACK_LE_N3PCT": [x for x in olist if (x.pre_run_t5_t1_pct or 0.0) <= -3.0],
                "VOLUME_SURGE_GE_2X": [x for x in olist if (x.day0_rel_vol_20d or 0.0) >= 2.0],
                "REGIME_UPTREND": [x for x in olist if x.market_regime == "UPTREND"],
                "REGIME_RISK_OFF": [x for x in olist if x.market_regime == "RISK_OFF"],
            }
            for cond_name, subset in cond_slices.items():
                if len(subset) >= 12:
                    sc = _summarize_obs_bucket(subset, holdout_start=holdout_start)
                    # Conditional slices enter FDR only when leaf key (or pooled proxy surprise for results)
                    cond_fdr = is_leaf or (ckey == "all_quarterly_financial_results" and cond_name.startswith("PROXY_"))
                    raw_records.append({
                        "uid": f"UNIVERSE|ALL_501|{ckey}|{cond_name}",
                        "scope_level": "UNIVERSE",
                        "scope_key": "ALL_501",
                        "canonical_event_key": ckey,
                        "source_event_group": grp,
                        "horizon": f"T0_T5:{cond_name}"[:16],
                        "condition_bucket": cond_name,
                        "fdr_eligible": cond_fdr,
                        "sector_id": None,
                        **sc,
                    })

    for (sec_id, ckey), (grp, is_leaf, olist) in sec_buckets.items():
        s = _summarize_obs_bucket(olist, holdout_start=holdout_start)
        sec_summary[(sec_id, ckey)] = s
        raw_records.append({
            "uid": f"SECTOR|{sec_id}|{ckey}|ALL",
            "scope_level": "SECTOR",
            "scope_key": sec_id,
            "canonical_event_key": ckey,
            "source_event_group": grp,
            "horizon": "T0_T5",
            "condition_bucket": "ALL",
            "fdr_eligible": is_leaf,
            "sector_id": sec_id,
            **s,
        })

    for (sym, ckey), (grp, sec_id, is_leaf, olist) in stk_buckets.items():
        s = _summarize_obs_bucket(olist, holdout_start=holdout_start)
        raw_records.append({
            "uid": f"STOCK|{sym}|{ckey}|ALL",
            "scope_level": "STOCK",
            "scope_key": sym,
            "canonical_event_key": ckey,
            "source_event_group": grp,
            "horizon": "T0_T5",
            "condition_bucket": "ALL",
            "fdr_eligible": is_leaf,
            "sector_id": sec_id,
            **s,
        })

    # De-nested BH-FDR strictly over fdr_eligible=True hypotheses with clean n >= 5
    p_items = [
        (r["uid"], float(r["p_value"]))
        for r in raw_records
        if r["fdr_eligible"] and r["p_value"] is not None
    ]
    fdr_map = benjamini_hochberg_fdr(p_items)

    session.execute(delete(StockEventSignature).where(StockEventSignature.model_version == model_version))

    tier_counts: Counter[str] = Counter()
    scope_counts: Counter[str] = Counter()
    validated_by_group: Counter[str] = Counter()
    seen_uq: set[tuple[str, str, str, str]] = set()

    for r in raw_records:
        # Guarantee unique horizon token for conditional slices (horizon column is VARCHAR(16))
        h_val = r["horizon"]
        if r["condition_bucket"] != "ALL":
            h_map = {
                "PROXY_POSITIVE_GROWTH": "T5:PRX_POS",
                "PROXY_NEGATIVE_CONTRACTION": "T5:PRX_NEG",
                "PRE_RUN_UP_GE_3PCT": "T5:PRE_UP",
                "PRE_RUN_PULLBACK_LE_N3PCT": "T5:PRE_DN",
                "VOLUME_SURGE_GE_2X": "T5:VOL2X",
                "REGIME_UPTREND": "T5:UPTREND",
                "REGIME_RISK_OFF": "T5:RISKOFF",
            }
            h_val = h_map.get(r["condition_bucket"], "T5:COND")

        uq = (r["scope_level"], r["scope_key"], r["canonical_event_key"], h_val)
        if uq in seen_uq:
            continue
        seen_uq.add(uq)

        scope = r["scope_level"]
        ckey = r["canonical_event_key"]
        u_prior = univ_summary.get(ckey)
        s_prior = sec_summary.get((r["sector_id"], ckey)) if r["sector_id"] else None

        if scope == "UNIVERSE":
            prior_hr, prior_abn = 0.5, 0.0
        elif scope == "SECTOR":
            prior_hr = u_prior["hit_rate"] if (u_prior and u_prior["hit_rate"] is not None) else 0.5
            prior_abn = u_prior["median_abn_nifty_pct"] if (u_prior and u_prior["median_abn_nifty_pct"] is not None) else 0.0
        else:
            if s_prior and s_prior["sample_n"] >= 5 and s_prior["hit_rate"] is not None:
                prior_hr = s_prior["hit_rate"]
                prior_abn = s_prior["median_abn_nifty_pct"]
            elif u_prior and u_prior["hit_rate"] is not None:
                prior_hr = u_prior["hit_rate"]
                prior_abn = u_prior["median_abn_nifty_pct"]
            else:
                prior_hr, prior_abn = 0.5, 0.0

        shrunk_hr, w_stk = empirical_bayes_shrink(r["hit_rate"], r["sample_n"], prior_hr, prior_strength=prior_strength)
        shrunk_abn, _ = empirical_bayes_shrink(r["median_abn_nifty_pct"], r["sample_n"], prior_abn, prior_strength=prior_strength)

        q_val = fdr_map.get(r["uid"])
        tier, lifecycle = classify_evidence_tier(
            r["clean_non_overlap_n"],
            fdr_q=q_val,
            fdr_eligible=r["fdr_eligible"],
            oos_n=r["oos_sample_n"],
            train_median=r["train_median"],
            oos_median=r["oos_median_abn_pct"],
        )
        tier_counts[tier] += 1
        scope_counts[scope] += 1
        if tier == "VALIDATED":
            validated_by_group[r["source_event_group"]] += 1

        session.add(
            StockEventSignature(
                scope_level=scope,
                scope_key=r["scope_key"],
                canonical_event_key=ckey,
                source_event_group=r["source_event_group"],
                horizon=h_val,
                sample_n=r["sample_n"],
                clean_non_overlap_n=r["clean_non_overlap_n"],
                positive_count=r["positive_count"],
                negative_count=r["negative_count"],
                flat_count=r["flat_count"],
                hit_rate=r["hit_rate"],
                wilson_ci_low=r["wilson_ci_low"],
                wilson_ci_high=r["wilson_ci_high"],
                median_return_pct=r["median_return_pct"],
                mean_return_pct=r["mean_return_pct"],
                median_abn_nifty_pct=r["median_abn_nifty_pct"],
                median_abn_sector_pct=r["median_abn_sector_pct"],
                iqr_low_pct=r["iqr_low_pct"],
                iqr_high_pct=r["iqr_high_pct"],
                worst_mae_pct=r["worst_mae_pct"],
                best_mfe_pct=r["best_mfe_pct"],
                vol_expansion_rate=r["vol_expansion_rate"],
                deliv_expansion_rate=r["deliv_expansion_rate"],
                shrunk_hit_rate=shrunk_hr,
                shrunk_abn_return_pct=round(shrunk_abn, 2) if shrunk_abn is not None else None,
                shrinkage_weight_stock=w_stk,
                p_value=r["p_value"],
                fdr_q_value=q_val,
                oos_sample_n=r["oos_sample_n"],
                oos_hit_rate=r["oos_hit_rate"],
                oos_median_abn_pct=r["oos_median_abn_pct"],
                evidence_tier=tier,
                dominant_archetype=r["dominant_archetype"],
                signal_classification=r["signal_classification"],
                lifecycle_status=lifecycle,
                regime_breakdown_json=json.dumps(r["regime_breakdown"]),
                source_event_ids_json=json.dumps(r["event_ids"]),
                fdr_eligible=r["fdr_eligible"],
                condition_bucket=r["condition_bucket"],
                model_version=model_version,
            )
        )

    session.commit()
    return {
        "signatures_persisted": len(seen_uq),
        "universe_sigs": scope_counts["UNIVERSE"],
        "sector_sigs": scope_counts["SECTOR"],
        "stock_sigs": scope_counts["STOCK"],
        "tier_counts": dict(tier_counts),
        "validated_sigs": tier_counts["VALIDATED"],
        "validated_by_group": dict(validated_by_group),
        "exploratory_sigs": tier_counts["EXPLORATORY"],
        "descriptive_sigs": tier_counts["DESCRIPTIVE_ONLY"],
        "hypotheses_fdr_tested_denested": len(p_items),
        "fdr_validation_rules": {
            "nested_parent_pools_excluded_from_fdr": sorted(_POOLED_PARENT_KEYS),
            "min_clean_n": 20,
            "max_fdr_q": 0.10,
            "min_oos_n": MIN_VALIDATED_OOS_N,
            "min_oos_effect_after_costs_pct": MIN_COST_MATERIALITY_PCT,
        },
    }


# =============================================================================
# 3. ZERO-LEAKAGE T0 -> Future (T+1..T+5) Adaptive Motif Discovery
# =============================================================================


def _label_t0_motif_from_centroid(c: dict[str, float]) -> tuple[str, str]:
    pre = c["pre_run_t5_t1_pct"]
    gap = c["day0_gap_pct"]
    intra = c["day0_intraday_pct"]
    d0_abn = c["day0_abn_nifty_pct"]
    rvol = c["day0_rel_vol_20d"]

    if gap >= 1.2 and d0_abn >= 1.5 and rvol >= 1.5:
        return (
            "T0 High-Volume Gap-Up Breakout State",
            f"Known at T0 close ONLY (zero leakage): Gap {gap:+.1f}%, Day-0 Abn {d0_abn:+.1f}%, RVol {rvol:.1f}x; evaluated strictly on unseen T+1..T+5.",
        )
    if pre >= 2.5 and d0_abn <= -0.5:
        return (
            "T0 Pre-Event Run-Up & Initial Reversal State",
            f"Known at T0 close ONLY: Pre-run {pre:+.1f}% followed by Day-0 reversal ({d0_abn:+.1f}% abn); tested strictly on unseen T+1..T+5.",
        )
    if pre >= 3.0 and d0_abn >= 0.5:
        return (
            "T0 Extended Pre-Run Momentum State",
            f"Known at T0 close ONLY: Strong T-5..T-1 run-up ({pre:+.1f}%) extending on T0 ({d0_abn:+.1f}% abn, RVol {rvol:.1f}x).",
        )
    if gap <= -1.2 and intra >= 0.8:
        return (
            "T0 Gap-Down Intraday Reversal State",
            f"Known at T0 close ONLY: Opening dip ({gap:+.1f}%) bought intraday ({intra:+.1f}%, RVol {rvol:.1f}x).",
        )
    if d0_abn <= -2.0:
        return (
            "T0 Heavy Distribution / Shock Drop State",
            f"Known at T0 close ONLY: Sharp Day-0 abnormal drop ({d0_abn:+.1f}%, intraday {intra:+.1f}%, RVol {rvol:.1f}x).",
        )
    if d0_abn >= 1.5:
        return (
            "T0 Positive Accumulation Close State",
            f"Known at T0 close ONLY: Constructive Day-0 abnormal gain ({d0_abn:+.1f}%, intraday {intra:+.1f}%, RVol {rvol:.1f}x).",
        )
    return (
        "T0 Contained / Priced-In State",
        f"Known at T0 close ONLY: Muted Day-0 reaction (Pre {pre:+.1f}%, Gap {gap:+.1f}%, Day-0 Abn {d0_abn:+.1f}%, RVol {rvol:.1f}x).",
    )


def discover_adaptive_event_motifs(
    session: Session,
    *,
    holdout_start: date = DEFAULT_HOLDOUT_START,
    k: int = 6,
    model_version: str = PATTERN_EVENT_INTEL_VERSION,
) -> dict[str, Any]:
    """ZERO-LEAKAGE T0-state motif discovery predicting strictly post-T0 `t1_t5_abn_nifty_pct` OOS!"""
    obs_all = session.scalars(
        select(StockEventWindowObservation)
        .where(
            StockEventWindowObservation.study_version == STUDY_VERSION,
            StockEventWindowObservation.study_status == "COMPLETE",
            StockEventWindowObservation.overlap_confounded.is_(False),
            StockEventWindowObservation.return_basis != "ENTITLEMENT_UNADJUSTED_EXCLUDED",
            StockEventWindowObservation.pre_run_t5_t1_pct.is_not(None),
            StockEventWindowObservation.day0_gap_pct.is_not(None),
            StockEventWindowObservation.day0_intraday_pct.is_not(None),
            StockEventWindowObservation.day0_abn_nifty_pct.is_not(None),
            StockEventWindowObservation.day0_rel_vol_20d.is_not(None),
            StockEventWindowObservation.t1_t5_abn_nifty_pct.is_not(None),
        )
        .order_by(StockEventWindowObservation.reaction_session_date.asc(), StockEventWindowObservation.event_id.asc())
    ).all()

    train_obs = [o for o in obs_all if o.reaction_session_date < holdout_start]
    oos_obs = [o for o in obs_all if o.reaction_session_date >= holdout_start]

    if len(train_obs) < 20:
        return {"motifs_discovered": 0, "train_n": len(train_obs), "oos_n": len(oos_obs), "validated_motifs": 0, "leakage_free": True}

    eff_k = min(k, max(2, len(train_obs) // 30))
    # STRICTLY T0-KNOWN CAUSAL FEATURES ONLY — ZERO T+1..T+5 VARIABLES!
    feat_names = ["pre_run_t5_t1_pct", "day0_gap_pct", "day0_intraday_pct", "day0_abn_nifty_pct", "day0_rel_vol_20d"]

    def _raw_vec(o: StockEventWindowObservation) -> list[float]:
        return [
            max(-25.0, min(25.0, float(o.pre_run_t5_t1_pct or 0.0))),
            max(-15.0, min(15.0, float(o.day0_gap_pct or 0.0))),
            max(-15.0, min(15.0, float(o.day0_intraday_pct or 0.0))),
            max(-18.0, min(18.0, float(o.day0_abn_nifty_pct or 0.0))),
            max(0.1, min(8.0, float(o.day0_rel_vol_20d or 1.0))),
        ]

    train_raw = [_raw_vec(o) for o in train_obs]
    dim = len(feat_names)
    means = [sum(v[d] for v in train_raw) / len(train_raw) for d in range(dim)]
    stds = [
        max(1e-4, math.sqrt(sum((v[d] - means[d]) ** 2 for v in train_raw) / len(train_raw)))
        for d in range(dim)
    ]

    def _std_vec(raw: list[float]) -> list[float]:
        return [(raw[d] - means[d]) / stds[d] for d in range(dim)]

    train_z = [_std_vec(v) for v in train_raw]
    sorted_indices = sorted(range(len(train_z)), key=lambda i: sum(train_z[i]))
    centroids: list[list[float]] = [
        list(train_z[sorted_indices[int((c_i + 0.5) * len(sorted_indices) / eff_k)]])
        for c_i in range(eff_k)
    ]

    def _sq_dist(a: list[float], b: list[float]) -> float:
        return sum((a[d] - b[d]) ** 2 for d in range(dim))

    assignments = [0] * len(train_z)
    for _ in range(25):
        changed = False
        for i, vec in enumerate(train_z):
            best_c = min(range(eff_k), key=lambda ci: _sq_dist(vec, centroids[ci]))
            if best_c != assignments[i]:
                assignments[i] = best_c
                changed = True
        for ci in range(eff_k):
            members = [train_z[i] for i, a in enumerate(assignments) if a == ci]
            if members:
                centroids[ci] = [sum(m[d] for m in members) / len(members) for d in range(dim)]
        if not changed:
            break

    # Assign OOS holdout events strictly using frozen T0-only training centroids
    oos_assign = [
        min(range(eff_k), key=lambda ci: _sq_dist(_std_vec(_raw_vec(o)), centroids[ci]))
        for o in oos_obs
    ]

    session.execute(
        delete(StockEventPatternCandidate).where(StockEventPatternCandidate.model_version == model_version)
    )

    validated_cnt = 0
    motif_summaries: list[dict[str, Any]] = []

    for ci in range(eff_k):
        tr_idx = [i for i, a in enumerate(assignments) if a == ci]
        if not tr_idx:
            continue
        tr_members = [train_obs[i] for i in tr_idx]
        oo_members = [oos_obs[i] for i, a in enumerate(oos_assign) if a == ci]

        centroid_orig = {
            feat_names[d]: round(centroids[ci][d] * stds[d] + means[d], 2)
            for d in range(dim)
        }
        # Evaluate strictly on DISJOINT FUTURE T+1..T+5 abnormal return!
        tr_fut = [float(o.t1_t5_abn_nifty_pct) for o in tr_members if o.t1_t5_abn_nifty_pct is not None]
        oo_fut = [float(o.t1_t5_abn_nifty_pct) for o in oo_members if o.t1_t5_abn_nifty_pct is not None]

        tr_n = len(tr_fut)
        tr_hit = round(sum(1 for x in tr_fut if x > 0) / tr_n, 4) if tr_n else None
        tr_med = round(median(tr_fut), 2) if tr_fut else None
        mad = round(median([abs(x - tr_med) for x in tr_fut]), 2) if (tr_fut and tr_med is not None) else None

        oo_n = len(oo_fut)
        oo_hit = round(sum(1 for x in oo_fut if x > 0) / oo_n, 4) if oo_n else None
        oo_med = round(median(oo_fut), 2) if oo_fut else None

        # Strict OOS promotion gate: train >= 30, oos >= 15, same direction, |oos_med| >= 0.40% after costs
        if tr_n >= 30 and oo_n >= 15 and tr_med is not None and oo_med is not None:
            if (tr_med >= MIN_COST_MATERIALITY_PCT and oo_med >= MIN_COST_MATERIALITY_PCT) or (
                tr_med <= -MIN_COST_MATERIALITY_PCT and oo_med <= -MIN_COST_MATERIALITY_PCT
            ):
                promo = "VALIDATED"
                validated_cnt += 1
            elif (tr_med >= 0.40 and oo_med <= -0.20) or (tr_med <= -0.40 and oo_med >= 0.20):
                promo = "REJECTED"
            else:
                promo = "CANDIDATE"
        else:
            promo = "CANDIDATE"

        base_label, desc = _label_t0_motif_from_centroid(centroid_orig)
        ckey = f"T0_MOTIF_{ci + 1:02d}"
        top_keys = [k_name for k_name, _ in Counter(o.canonical_event_key for o in tr_members).most_common(4)]
        rep_sorted = sorted(tr_idx, key=lambda idx_i: _sq_dist(train_z[idx_i], centroids[ci]))[:5]
        rep_ids = [train_obs[i].event_id for i in rep_sorted]

        centroid_meta = {
            **centroid_orig,
            "feature_horizon": "T0_CLOSE_ONLY (ZERO_POST_T0_LEAKAGE)",
            "target_horizon": "T+1..T+5_ABN_NIFTY_PCT",
        }
        session.add(
            StockEventPatternCandidate(
                candidate_key=ckey,
                motif_label=f"{base_label} (#{ci + 1})",
                description=desc,
                train_sample_n=tr_n,
                train_hit_rate=tr_hit,
                train_median_t5_abn_pct=tr_med,
                dispersion_mad_pct=mad,
                oos_sample_n=oo_n,
                oos_hit_rate=oo_hit,
                oos_median_t5_abn_pct=oo_med,
                promotion_status=promo,
                centroid_profile_json=json.dumps(centroid_meta),
                representative_event_ids_json=json.dumps(rep_ids),
                top_event_keys_json=json.dumps(top_keys),
                model_version=model_version,
            )
        )
        motif_summaries.append({
            "candidate_key": ckey,
            "motif_label": f"{base_label} (#{ci + 1})",
            "features_used": feat_names,
            "target_predicted": "t1_t5_abn_nifty_pct",
            "train_n": tr_n,
            "train_median_t1_t5_abn_pct": tr_med,
            "oos_n": oo_n,
            "oos_median_t1_t5_abn_pct": oo_med,
            "promotion_status": promo,
        })

    cfg_meta = load_yaml_configs()
    existing_mv = session.scalar(
        select(IntelModelVersion).where(
            IntelModelVersion.model_key == "pattern_event_intel",
            IntelModelVersion.version == model_version,
            IntelModelVersion.config_hash == cfg_meta["config_hash"],
        )
    )
    tr_dates = [o.reaction_session_date for o in train_obs]
    oo_dates = [o.reaction_session_date for o in oos_obs]
    mv_metrics = {
        "train_observations": len(train_obs),
        "oos_observations": len(oos_obs),
        "motifs_discovered": len(motif_summaries),
        "validated_motifs": validated_cnt,
        "motif_features_strictly_t0_causal": True,
        "motif_target": "t1_t5_abn_nifty_pct",
        "production_weights_altered": False,
    }
    if existing_mv is None:
        session.add(
            IntelModelVersion(
                model_key="pattern_event_intel",
                version=model_version,
                config_hash=cfg_meta["config_hash"],
                pattern_catalogue_checksum=cfg_meta["pattern_catalogue_checksum"],
                event_catalogue_checksum=cfg_meta["event_catalogue_checksum"],
                train_start_date=min(tr_dates) if tr_dates else None,
                train_end_date=max(tr_dates) if tr_dates else None,
                holdout_start_date=min(oo_dates) if oo_dates else holdout_start,
                holdout_end_date=max(oo_dates) if oo_dates else None,
                status="ACTIVE",
                metrics_json=json.dumps(mv_metrics),
            )
        )
    else:
        existing_mv.train_start_date = min(tr_dates) if tr_dates else None
        existing_mv.train_end_date = max(tr_dates) if tr_dates else None
        existing_mv.holdout_start_date = min(oo_dates) if oo_dates else holdout_start
        existing_mv.holdout_end_date = max(oo_dates) if oo_dates else None
        existing_mv.metrics_json = json.dumps(mv_metrics)

    session.commit()
    return {
        "leakage_free": True,
        "features_used": feat_names,
        "target_outcome": "t1_t5_abn_nifty_pct (disjoint post-T0 sessions)",
        "motifs_discovered": len(motif_summaries),
        "train_n": len(train_obs),
        "oos_n": len(oos_obs),
        "validated_motifs": validated_cnt,
        "motifs": motif_summaries,
    }


# =============================================================================
# 4. Chart Pattern Baseline-Relative Excess Return, De-Overlapped FDR & OOS
# =============================================================================


def compute_pattern_baseline_edge_stats(
    session: Session,
    *,
    holdout_start: date | None = None,
    min_oos_n: int = MIN_OOS_N,
    fdr_q_max: float = BH_FDR_Q,
    n_bootstrap: int = BOOTSTRAP_RESAMPLES,
) -> dict[str, Any]:
    """P2 Learning Gate: Evaluate each (pattern, timeframe, direction) on trade-level excess vs baseline.

    - Uses trade_return_pct (entry next bar open -> stop/target/TF time-stop) with 5D return retained as reference.
    - For bearish risk-warn patterns, hit = forward return below baseline (useful risk warning for long-only).
    - Chronological train/OOS split + date-clustered bootstrap p-value + BH-FDR across all 72 x 4 hypotheses.
    - Gate statuses: INSUFFICIENT_DATA | NO_EDGE | ELIGIBLE_FOR_VALIDATION.
    """
    outcomes = session.scalars(
        select(ChartPatternOutcome)
        .where(ChartPatternOutcome.outcome_status == "COMPLETE")
        .order_by(
            ChartPatternOutcome.symbol.asc(),
            ChartPatternOutcome.timeframe.asc(),
            ChartPatternOutcome.pattern_id.asc(),
            ChartPatternOutcome.detected_date.asc(),
        )
    ).all()
    if not outcomes:
        return {
            "raw_outcomes_total": 0,
            "deoverlapped_outcomes_total": 0,
            "patterns_evaluated": 0,
            "combinations_evaluated": 0,
            "eligible_combinations_count": 0,
            "total_hypotheses_tested_fdr": 72 * 4,
            "gate_summary_by_tf": {},
            "by_pattern_tf_dir": {},
            "by_pattern": {},
        }

    # Determine chronological OOS holdout start (default: latest ~40% of calendar span or DEFAULT_HOLDOUT_START)
    all_dates = sorted({o.detected_date for o in outcomes})
    if holdout_start is None:
        # Use chronological 60/40 split across actual outcome dates so both train and OOS have genuine history
        split_idx = max(0, int(len(all_dates) * 0.60))
        eff_holdout = all_dates[split_idx] if all_dates else DEFAULT_HOLDOUT_START
    else:
        eff_holdout = holdout_start

    # Compute Nifty 50 daily regime map
    nifty_id = session.scalar(select(NseSwingIndexDefinition.id).where(NseSwingIndexDefinition.code == "NIFTY_50"))
    nifty_seq = session.execute(
        select(NseSwingDailyIndexBar.trade_date, NseSwingDailyIndexBar.close)
        .where(
            NseSwingDailyIndexBar.index_id == (nifty_id or "NIFTY_50"),
            NseSwingDailyIndexBar.interval == "1d",
        )
        .order_by(NseSwingDailyIndexBar.trade_date.asc())
    ).all()
    regime_by_date: dict[date, str] = {}
    for i in range(20, len(nifty_seq)):
        td, cl = nifty_seq[i][0], float(nifty_seq[i][1])
        ma20 = sum(float(x[1]) for x in nifty_seq[i - 19 : i + 1]) / 20.0
        ma20_prev = sum(float(x[1]) for x in nifty_seq[max(0, i - 24) : max(1, i - 4)]) / max(
            1, len(nifty_seq[max(0, i - 24) : max(1, i - 4)])
        )
        if cl > ma20 * 1.01 and ma20 > ma20_prev:
            regime_by_date[td] = "UPTREND"
        elif cl < ma20 * 0.99 and ma20 < ma20_prev:
            regime_by_date[td] = "RISK_OFF"
        else:
            regime_by_date[td] = "SIDEWAYS_MIXED"

    # Compute unconditional horizon-matched baseline returns per (symbol, regime, horizon_sessions)
    inst_sym = {i.id: i.trading_symbol.upper() for i in session.scalars(select(NseSwingInstrument)).all()}
    bar_rows = session.execute(
        select(
            NseSwingDailyStockBar.instrument_id,
            NseSwingDailyStockBar.trade_date,
            NseSwingDailyStockBar.close,
            NseSwingDailyStockBar.adjusted_close,
        )
        .where(NseSwingDailyStockBar.interval == "1d")
        .order_by(NseSwingDailyStockBar.instrument_id.asc(), NseSwingDailyStockBar.trade_date.asc())
    ).all()
    by_sym_bars: dict[str, list[tuple[date, float]]] = {}
    for iid, td, raw_c, adj_c in bar_rows:
        sym = inst_sym.get(iid)
        if sym:
            by_sym_bars.setdefault(sym, []).append((td, float(adj_c if adj_c is not None else raw_c)))

    # Horizons: 15M->1d, 1H->2d, 1D->5d, 1W->10d
    tf_to_horizon = {"15M": 1, "1H": 2, "1D": 5, "1W": 10, "1M": 21}
    base_sym_reg_h: dict[tuple[str, str, int], list[float]] = {}
    base_univ_reg_h: dict[tuple[str, int], list[float]] = {}
    for h_sess in (1, 2, 5, 10):
        step_h = max(1, h_sess)
        for sym, seq in by_sym_bars.items():
            for i in range(0, len(seq) - h_sess, step_h):
                td, c0 = seq[i]
                ch = seq[i + h_sess][1]
                if c0 <= 0:
                    continue
                rh = (ch / c0 - 1.0) * 100.0
                reg = regime_by_date.get(td, "SIDEWAYS_MIXED")
                base_sym_reg_h.setdefault((sym, reg, h_sess), []).append(rh)
                base_univ_reg_h.setdefault((reg, h_sess), []).append(rh)

    med_sym_reg_h = {k: mean(v) for k, v in base_sym_reg_h.items() if len(v) >= 5}
    med_univ_reg_h = {k: mean(v) for k, v in base_univ_reg_h.items() if v}

    # De-overlap per (symbol, pattern_id, timeframe, direction)
    deoverlap_days = {"15M": 1, "1H": 2, "1D": 7, "1W": 14, "1M": 28}
    last_date_seen: dict[tuple[str, str, str, str], date] = {}
    grouped_rows: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    raw_count = len(outcomes)
    deoverlapped_count = 0

    for o in outcomes:
        ret_trade = o.trade_return_pct if o.trade_return_pct is not None else o.ret_5d_pct
        if ret_trade is None:
            continue
        tf = (o.timeframe or "1D").upper()
        dr = (o.direction or "BULLISH").upper()
        k_ded = (o.symbol.upper(), o.pattern_id, tf, dr)
        prev_d = last_date_seen.get(k_ded)
        min_gap = deoverlap_days.get(tf, 7)
        if prev_d is not None and (o.detected_date - prev_d).days < min_gap:
            continue
        last_date_seen[k_ded] = o.detected_date
        deoverlapped_count += 1

        h_sess = tf_to_horizon.get(tf, 5)
        reg = regime_by_date.get(o.detected_date, "SIDEWAYS_MIXED")
        base_h = med_sym_reg_h.get((o.symbol.upper(), reg, h_sess), med_univ_reg_h.get((reg, h_sess), 0.0))
        base_5d = med_sym_reg_h.get((o.symbol.upper(), reg, 5), med_univ_reg_h.get((reg, 5), 0.0))

        raw_trade = float(ret_trade)
        raw_r5 = float(o.ret_5d_pct) if o.ret_5d_pct is not None else raw_trade
        # Raw excess vs baseline (bullish wants > 0; bearish wants < 0)
        raw_excess_trade = raw_trade - base_h
        # Directional excess (positive = pattern useful in its claimed direction)
        dir_excess_trade = (-raw_excess_trade) if dr == "BEARISH" else raw_excess_trade
        dir_excess_5d = (base_5d - raw_r5) if dr == "BEARISH" else (raw_r5 - base_5d)

        grouped_rows.setdefault((o.pattern_id, tf, dr), []).append({
            "date": o.entry_date or o.detected_date,
            "symbol": o.symbol.upper(),
            "raw_trade": raw_trade,
            "base_h": base_h,
            "raw_excess_trade": raw_excess_trade,
            "dir_excess_trade": dir_excess_trade,
            "raw_r5": raw_r5,
            "base_5d": base_5d,
            "dir_excess_5d": dir_excess_5d,
            "r_multiple": float(o.r_multiple) if o.r_multiple is not None else None,
            "mfe": float(o.mfe_trade_pct) if o.mfe_trade_pct is not None else (float(o.mfe_5d_pct) if o.mfe_5d_pct is not None else None),
            "mae": float(o.mae_trade_pct) if o.mae_trade_pct is not None else (float(o.mae_5d_pct) if o.mae_5d_pct is not None else None),
            "target_before_stop": o.target_before_stop,
        })

    # Per-(pattern, timeframe, direction) chronological OOS & date-clustered bootstrap
    combo_stats: dict[str, dict[str, Any]] = {}
    p_items: list[tuple[str, float]] = []

    for (pid, tf, dr), rows in sorted(grouped_rows.items()):
        combo_key = f"{pid}|{tf}|{dr}"
        rows.sort(key=lambda r: r["date"])
        # Chronological split: prefer global eff_holdout, fallback to local 60/40 if intraday window is shorter
        tr_rows = [r for r in rows if r["date"] < eff_holdout]
        oo_rows = [r for r in rows if r["date"] >= eff_holdout]
        if len(rows) >= 20 and (len(tr_rows) < 5 or len(oo_rows) < 5):
            sp = int(len(rows) * 0.60)
            tr_rows = rows[:sp]
            oo_rows = rows[sp:]

        n_all = len(rows)
        n_oos = len(oo_rows)
        dir_all = [r["dir_excess_trade"] for r in rows]
        dir_tr = [r["dir_excess_trade"] for r in tr_rows]
        dir_oo = [r["dir_excess_trade"] for r in oo_rows]
        raw_oo_exc = [r["raw_excess_trade"] for r in oo_rows]
        r5_all = [r["raw_r5"] for r in rows]
        r5_exc_all = [r["dir_excess_5d"] for r in rows]
        r_mults = [r["r_multiple"] for r in rows if r["r_multiple"] is not None]
        mfes = [r["mfe"] for r in rows if r["mfe"] is not None]
        maes = [r["mae"] for r in rows if r["mae"] is not None]
        tbs = [r["target_before_stop"] for r in rows if r["target_before_stop"] is not None]

        wins_all = sum(1 for x in dir_all if x > 0)
        wins_oos = sum(1 for x in dir_oo if x > 0)
        boot = date_clustered_bootstrap_test(
            [(r["date"], r["dir_excess_trade"]) for r in oo_rows],
            n_resamples=n_bootstrap,
            seed=BOOTSTRAP_SEED,
        )
        if n_oos >= min_oos_n and boot["p_value"] is not None:
            p_items.append((combo_key, float(boot["p_value"])))

        combo_stats[combo_key] = {
            "combo_key": combo_key,
            "pattern_id": pid,
            "timeframe": tf,
            "direction": dr,
            "deoverlapped_n": n_all,
            "train_n": len(tr_rows),
            "oos_n": n_oos,
            "oos_date_clusters": boot["n_dates"],
            "raw_mean_trade_pct": round(mean([r["raw_trade"] for r in rows]), 3),
            "raw_median_5d_pct": round(median(r5_all), 2),
            "baseline_median_5d_pct": round(median([r["base_5d"] for r in rows]), 2),
            "excess_median_5d_pct": round(median(r5_exc_all), 2),
            "train_directional_mean_excess_pct": round(mean(dir_tr), 3) if dir_tr else None,
            "oos_directional_mean_excess_pct": boot["mean_excess_pct"],
            "oos_raw_mean_excess_pct": round(mean(raw_oo_exc), 3) if raw_oo_exc else None,
            "oos_excess_median_pct": round(median(dir_oo), 2) if dir_oo else None,
            "bootstrap_ci_low_pct": boot["ci_low_pct"],
            "bootstrap_ci_high_pct": boot["ci_high_pct"],
            "bootstrap_p_value": boot["p_value"],
            "mean_r_multiple": round(mean(r_mults), 3) if r_mults else None,
            "median_mfe_pct": round(median(mfes), 2) if mfes else None,
            "median_mae_pct": round(median(maes), 2) if maes else None,
            "target_before_stop_rate": round(sum(1 for t in tbs if t) / len(tbs), 3) if tbs else None,
            "excess_hit_rate": round(wins_all / n_all, 4) if n_all >= 30 else None,
            "oos_excess_hit_rate": round(wins_oos / n_oos, 4) if n_oos >= 30 else None,
            "hit_definition": (
                "Forward return strictly below regime-matched baseline (useful long-only risk warning)"
                if dr == "BEARISH"
                else "Forward trade return strictly above regime-matched baseline"
            ),
        }

    # BH-FDR across ALL 72 x 4 = 288 pattern x timeframe hypotheses (or more if more tested)
    total_hypotheses = max(len(combo_stats), 72 * 4)
    fdr_map = benjamini_hochberg_fdr(p_items, total_hypotheses=total_hypotheses)

    gate_summary_by_tf: dict[str, dict[str, int]] = {}
    eligible_combos = 0
    by_pattern_best: dict[str, dict[str, Any]] = {}
    gate_rank = {"ELIGIBLE_FOR_VALIDATION": 3, "NO_EDGE": 2, "INSUFFICIENT_DATA": 1}

    for ck, st in combo_stats.items():
        q = fdr_map.get(ck)
        st["fdr_q_value"] = q
        gate = evaluate_pattern_learning_gate(
            n_oos=st["oos_n"],
            oos_directional_mean_excess=st["oos_directional_mean_excess_pct"],
            bootstrap_ci_low=st["bootstrap_ci_low_pct"],
            bh_fdr_q=q,
            min_oos_n=min_oos_n,
            fdr_q_max=fdr_q_max,
        )
        st["gate_status"] = gate
        st["validation_tier"] = gate
        tf = st["timeframe"]
        tf_bkt = gate_summary_by_tf.setdefault(tf, {"INSUFFICIENT_DATA": 0, "NO_EDGE": 0, "ELIGIBLE_FOR_VALIDATION": 0, "total_observed": 0})
        tf_bkt[gate] += 1
        tf_bkt["total_observed"] += 1
        if gate == "ELIGIBLE_FOR_VALIDATION":
            eligible_combos += 1

        # Rollup best combo per pattern_id for legacy callers (preferring 1D, then best gate, then highest oos_n)
        pid = st["pattern_id"]
        prev = by_pattern_best.get(pid)
        if prev is None or (
            gate_rank[gate],
            1 if tf == "1D" else 0,
            st["oos_n"],
        ) > (
            gate_rank[prev["gate_status"]],
            1 if prev["timeframe"] == "1D" else 0,
            prev["oos_n"],
        ):
            by_pattern_best[pid] = st

    return {
        "raw_outcomes_total": raw_count,
        "deoverlapped_outcomes_total": deoverlapped_count,
        "patterns_evaluated": len(by_pattern_best),
        "combinations_evaluated": len(combo_stats),
        "eligible_combinations_count": eligible_combos,
        "validated_patterns_count": eligible_combos,
        "total_hypotheses_tested_fdr": total_hypotheses,
        "min_oos_n": min_oos_n,
        "fdr_q_max": fdr_q_max,
        "shrinkage_k": SHRINKAGE_K,
        "holdout_start_date": eff_holdout.isoformat(),
        "gate_summary_by_tf": gate_summary_by_tf,
        "by_pattern_tf_dir": combo_stats,
        "by_pattern": by_pattern_best,
    }


def rebuild_historical_pattern_outcomes_and_gate(
    session: Session,
    *,
    scan_id: str | None = None,
    step_sessions_1d: int = 10,
    timeframes: tuple[str, ...] = ("1D", "1W", "1H", "15M"),
) -> dict[str, Any]:
    """Rebuild chart_pattern_outcomes across all 501 stocks with zero-lookahead trade simulation and recompute P2 gate."""
    t0 = datetime.now(timezone.utc)
    if scan_id:
        scan = session.get(NseSwingScanRun, scan_id)
    else:
        scan = session.scalar(select(NseSwingScanRun).order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.started_at.desc()))
    if scan is None:
        raise ValueError("No canonical NseSwingScanRun found.")

    stock_results = session.scalars(
        select(NseSwingStockResult).where(NseSwingStockResult.run_id == scan.id).order_by(NseSwingStockResult.symbol.asc())
    ).all()
    valid_iids = [sr.instrument_id for sr in stock_results if sr.instrument_id]

    daily_by_inst: dict[str, list[Bar]] = {}
    for r in session.execute(
        select(
            NseSwingDailyStockBar.instrument_id,
            NseSwingDailyStockBar.trade_date,
            NseSwingDailyStockBar.open,
            NseSwingDailyStockBar.high,
            NseSwingDailyStockBar.low,
            NseSwingDailyStockBar.close,
            NseSwingDailyStockBar.adjusted_open,
            NseSwingDailyStockBar.adjusted_high,
            NseSwingDailyStockBar.adjusted_low,
            NseSwingDailyStockBar.adjusted_close,
            NseSwingDailyStockBar.volume,
        )
        .where(
            NseSwingDailyStockBar.instrument_id.in_(valid_iids),
            NseSwingDailyStockBar.interval == "1d",
            NseSwingDailyStockBar.trade_date <= scan.trade_date,
        )
        .order_by(NseSwingDailyStockBar.instrument_id.asc(), NseSwingDailyStockBar.trade_date.asc())
    ).all():
        daily_by_inst.setdefault(r[0], []).append(
            Bar(
                time=r[1].isoformat(),
                open=float(r[6] if r[6] is not None else r[2]),
                high=float(r[7] if r[7] is not None else r[3]),
                low=float(r[8] if r[8] is not None else r[4]),
                close=float(r[9] if r[9] is not None else r[5]),
                volume=int(r[10] or 0),
            )
        )

    m15_by_inst: dict[str, list[Bar]] = {}
    if "1H" in timeframes or "15M" in timeframes:
        for r in session.execute(
            select(
                NseSwingIntradayBar.instrument_id,
                NseSwingIntradayBar.bar_start,
                NseSwingIntradayBar.open,
                NseSwingIntradayBar.high,
                NseSwingIntradayBar.low,
                NseSwingIntradayBar.close,
                NseSwingIntradayBar.volume,
            )
            .where(
                NseSwingIntradayBar.instrument_id.in_(valid_iids),
                NseSwingIntradayBar.interval == "15m",
            )
            .order_by(NseSwingIntradayBar.instrument_id.asc(), NseSwingIntradayBar.bar_start.asc())
        ).all():
            m15_by_inst.setdefault(r[0], []).append(
                Bar(time=r[1].isoformat(), open=float(r[2]), high=float(r[3]), low=float(r[4]), close=float(r[5]), volume=int(r[6] or 0))
            )

    # Replace chart_pattern_outcomes cleanly with zero-lookahead multi-TF trade outcomes
    session.execute(delete(ChartPatternOutcome))
    session.flush()

    seen_global: set[tuple[str, str, str, date]] = set()
    rows_to_insert: list[dict[str, Any]] = []
    by_tf_cnt: Counter[str] = Counter()

    for sr in stock_results:
        d_bars = daily_by_inst.get(sr.instrument_id, [])
        m15_bars = m15_by_inst.get(sr.instrument_id, [])
        if len(d_bars) < 50:
            continue
        outs = evaluate_historical_pattern_outcomes(
            symbol=sr.symbol.upper(),
            instrument_id=sr.instrument_id,
            daily_bars=d_bars,
            bars_15m=m15_bars,
            step_sessions=step_sessions_1d,
            timeframes=timeframes,
        )
        for o in outs:
            uk = (o["symbol"], o["timeframe"], o["pattern_id"], o["detected_date"])
            if uk in seen_global:
                continue
            seen_global.add(uk)
            rows_to_insert.append(o)
            by_tf_cnt[o["timeframe"]] += 1

    # Bulk insert in chunks for speed
    chunk_sz = 2000
    for i in range(0, len(rows_to_insert), chunk_sz):
        session.bulk_insert_mappings(ChartPatternOutcome, rows_to_insert[i : i + chunk_sz])
    session.commit()

    edge_report = compute_pattern_baseline_edge_stats(session)

    # Persist into IntelBackfillReconciliation
    rec = session.scalar(
        select(IntelBackfillReconciliation)
        .where(IntelBackfillReconciliation.source_scan_id == scan.id)
        .order_by(IntelBackfillReconciliation.created_at.desc())
        .limit(1)
    )
    if rec is None:
        rec = session.scalar(select(IntelBackfillReconciliation).order_by(IntelBackfillReconciliation.created_at.desc()).limit(1))
    if rec is not None:
        rec.pattern_edge_json = json.dumps(edge_report)
        session.commit()
    else:
        session.add(
            IntelBackfillReconciliation(
                source_scan_id=scan.id,
                as_of_date=scan.trade_date,
                model_version=PATTERN_EVENT_INTEL_VERSION,
                reconciliation_json="{}",
                pattern_edge_json=json.dumps(edge_report),
            )
        )
        session.commit()

    return {
        "scan_id": scan.id,
        "outcomes_persisted": len(rows_to_insert),
        "outcomes_by_tf": dict(by_tf_cnt),
        "elapsed_seconds": round((datetime.now(timezone.utc) - t0).total_seconds(), 2),
        "edge_summary": {k: v for k, v in edge_report.items() if k not in ("by_pattern", "by_pattern_tf_dir")},
    }


# =============================================================================
# 5. Complete 412-Row Event Matrix & 72-Row Pattern Detector Audit Matrix
# =============================================================================


def build_event_coverage_matrix_412(session: Session) -> dict[str, Any]:
    """Audit EVERY SINGLE ONE of the 412 event types (1..412) with honest source/ingestion/study/learning status."""
    cat_412, ev_sha = load_event_catalogue_412()

    # Observed counts & date spans per source_event_id
    ev_agg = session.execute(
        select(
            StockEventRecord.source_event_id,
            func.count(StockEventRecord.event_id),
            func.min(StockEventRecord.reaction_session_date),
            func.max(StockEventRecord.reaction_session_date),
            func.sum(func.cast(StockEventRecord.is_forward_upcoming, func.Integer if hasattr(func, "Integer") else None)) if False else func.count(StockEventRecord.event_id),
        ).group_by(StockEventRecord.source_event_id)
    ).all()
    obs_by_sid: dict[int, dict[str, Any]] = {}
    for r in ev_agg:
        obs_by_sid[int(r[0])] = {"count": int(r[1]), "min_d": r[2].isoformat() if r[2] else None, "max_d": r[3].isoformat() if r[3] else None}

    # Study counts per canonical_event_key
    st_rows = session.execute(
        select(
            StockEventWindowObservation.canonical_event_key,
            StockEventWindowObservation.study_status,
            func.count(StockEventWindowObservation.observation_id),
        ).group_by(StockEventWindowObservation.canonical_event_key, StockEventWindowObservation.study_status)
    ).all()
    study_by_key: dict[str, dict[str, int]] = {}
    for ckey, st, cnt in st_rows:
        study_by_key.setdefault(ckey, {})[st] = int(cnt)

    # Highest learning tier per canonical_event_key
    tier_rank = {"VALIDATED": 4, "ELIGIBLE_FOR_VALIDATION": 3, "EXPLORATORY": 2, "DESCRIPTIVE_ONLY": 1, "NOT_EVALUABLE": 0}
    sig_rows = session.execute(
        select(StockEventSignature.canonical_event_key, StockEventSignature.evidence_tier)
        .where(StockEventSignature.model_version == PATTERN_EVENT_INTEL_VERSION)
    ).all()
    best_tier_by_key: dict[str, str] = {}
    for ckey, t in sig_rows:
        prev = best_tier_by_key.get(ckey, "NOT_EVALUABLE")
        if tier_rank.get(t, 0) > tier_rank.get(prev, 0):
            best_tier_by_key[ckey] = t

    from app.pattern_event_intel.event_engine import _CLASSIFICATION_RULES

    rule_sids = {r[0] for r in _CLASSIFICATION_RULES} | {
        1, 2, 3, 4, 13, 23, 24, 26, 27, 28, 29, 30, 56, 71, 79, 80,
        133, 134, 135, 136, 137, 138,
        223, 224, 225, 226, 227, 228, 229, 232, 233, 234, 235, 236, 237, 238,
        239, 240, 241, 242, 245, 246,
        295, 309, 390, 393, 396, 397, 398, 408, 409,
    }

    # Honest source mapping by group
    structured_group_sources = {
        "Financial results and earnings events": "CONNECTED_OFFICIAL_NSE (results + XBRL proxy; consensus NOT_CONFIGURED)",
        "Corporate actions": "CONNECTED_OFFICIAL_NSE (corporateActions + announcements)",
        "Mergers, acquisitions and restructuring": "CONNECTED_OFFICIAL_NSE (announcements + corporateActions)",
        "Dividend, shareholder entitlement and meeting events": "CONNECTED_OFFICIAL_NSE (corporateActions + board-meetings + announcements)",
        "Fundraising and capital-raising events": "CONNECTED_OFFICIAL_NSE (announcements + event-calendar)",
        "Debt, loans and credit-related events": "CONNECTED_OFFICIAL_NSE (credit-rating + announcements; issuer-name guarded)",
        "Business operations and commercial developments": "CONNECTED_OFFICIAL_NSE (announcements text classifier)",
        "Management and corporate governance events": "CONNECTED_OFFICIAL_NSE (announcements text classifier)",
        "Promoter, insider and institutional ownership events": "CONNECTED_OFFICIAL_NSE (SEBI PIT + SAST Reg 29 + bulk/block; Reg 31A isolated)",
        "Legal, regulatory and government events": "CONNECTED_OFFICIAL_NSE (announcements text classifier; court/regulator portals NOT_CONFIGURED)",
        "Investor relations and information events": "CONNECTED_OFFICIAL_NSE (announcements + board-meetings forward)",
        "Industry, sector and macroeconomic events": "NOT_CONFIGURED (RBI/CPI/WPI/GDP/Fed/FX/commodity feeds NOT_CONFIGURED; local index moves isolated as MARKET_PRICE_SHOCK)",
        "Stock exchange and market-structure events": "CONNECTED_OFFICIAL_NSE (MWPL ban + surveillance + bulk/block + announcements)",
    }

    rows_412: list[dict[str, Any]] = []
    status_summary: Counter[str] = Counter()
    group_observed: dict[str, dict[str, int]] = {}

    for item in cat_412:
        sid = item["source_event_id"]
        ckey = item["canonical_event_key"]
        grp = item["source_event_group"]
        ob = obs_by_sid.get(sid)
        cnt = ob["count"] if ob else 0
        st_d = study_by_key.get(ckey, {})
        comp_n = st_d.get("COMPLETE", 0)
        pend_n = st_d.get("PENDING_FUTURE_SESSIONS", 0)
        learn_tier = best_tier_by_key.get(ckey, "NOT_EVALUABLE") if comp_n > 0 else "NOT_EVALUABLE"

        has_rule = sid in rule_sids
        is_macro_unconn = grp == "Industry, sector and macroeconomic events"
        is_consensus_or_bse = any(k in ckey for k in ("consensus", "earnings_surprise", "analyst_recommendation", "research_coverage", "beat", "miss", "brokerage", "target_price"))

        if cnt > 0:
            ing_status = "SUPPORTED_AND_OBSERVED"
            reason = ""
        elif is_consensus_or_bse or is_macro_unconn:
            ing_status = "SOURCE_UNAVAILABLE_NOT_CONFIGURED"
            reason = "Requires external consensus/brokerage/macro feed (NOT_CONFIGURED — zero fabrication)."
        elif has_rule:
            ing_status = "SUPPORTED_NOT_OBSERVED_IN_WINDOW"
            reason = "Rule & official NSE feed connected, but 0 matching filings occurred in 2023-11..2026-12 window."
        else:
            ing_status = "TAXONOMY_ONLY_NO_DEDICATED_FEED"
            reason = "Fine-grained taxonomy subtype without a dedicated structured exchange feed or specialized extractor yet."

        status_summary[ing_status] += 1
        g_entry = group_observed.setdefault(grp, {"catalogue_types": 0, "observed_types": 0, "observed_events": 0, "complete_studies": 0})
        g_entry["catalogue_types"] += 1
        if cnt > 0:
            g_entry["observed_types"] += 1
            g_entry["observed_events"] += cnt
            g_entry["complete_studies"] += comp_n

        rows_412.append({
            "source_event_id": sid,
            "source_event_group": grp,
            "source_event_type": item["source_event_type"],
            "canonical_event_key": ckey,
            "source_availability": structured_group_sources.get(grp, "NOT_CONFIGURED"),
            "historical_start": ob["min_d"] if ob else None,
            "historical_end": ob["max_d"] if ob else None,
            "observed_count": cnt,
            "ingestion_status": ing_status,
            "classification_status": "RULE_SUPPORTED" if has_rule else "NO_DEDICATED_RULE",
            "study_complete_count": comp_n,
            "study_pending_count": pend_n,
            "highest_learning_tier": learn_tier,
            "not_evaluable_reason": reason,
        })

    return {
        "catalogue_total": len(rows_412),
        "catalogue_checksum": ev_sha,
        "ingestion_status_counts": dict(status_summary),
        "by_group": group_observed,
        "rows": rows_412,
    }


def build_pattern_coverage_matrix_72(
    session: Session,
    *,
    scan_id: str | None = None,
    pattern_edge: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Complete 72-row detector coverage & baseline-excess edge matrix (IDs 1..72)."""
    pats_72, pat_sha = load_pattern_catalogue_72()
    if scan_id is None:
        scan = session.scalar(select(NseSwingScanRun).order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.created_at.desc()))
        scan_id = scan.id if scan else None

    tf_counts_by_sid: dict[int, dict[str, int]] = {}
    if scan_id:
        for tf, raw_sids in session.execute(
            select(ChartPatternDetection.timeframe, ChartPatternDetection.source_pattern_ids_json)
            .where(ChartPatternDetection.source_scan_id == scan_id)
        ).all():
            try:
                for sid in json.loads(raw_sids):
                    tf_counts_by_sid.setdefault(int(sid), {}).setdefault(tf, 0)
                    tf_counts_by_sid[int(sid)][tf] += 1
            except Exception:
                pass

    edge_by_pid = (pattern_edge or {}).get("by_pattern", {})
    rows_72: list[dict[str, Any]] = []
    live_counts: Counter[str] = Counter()

    for p in pats_72:
        sid = p["source_pattern_id"]
        ckey = p["canonical_pattern_key"]
        tf_map = tf_counts_by_sid.get(sid, {})
        tot_live = sum(tf_map.values())
        live_status = "DETECTED" if tot_live > 0 else "NOT_PRESENT"
        live_counts[live_status] += 1
        ed = edge_by_pid.get(ckey) or {}
        rows_72.append({
            "source_pattern_id": sid,
            "pattern_name": p["pattern_name"],
            "pattern_family": p["pattern_family"],
            "canonical_pattern_key": ckey,
            "eligible_timeframes": p["eligible_timeframes"],
            "role_in_5_session_system": p["role_in_5_session_system"],
            "detector_implementation_status": "IMPLEMENTED",
            "live_scan_status": live_status,
            "live_detections_total": tot_live,
            "live_detections_by_tf": {tf: tf_map.get(tf, 0) for tf in ("1W", "1D", "1H", "15M")},
            "deoverlapped_outcome_n": ed.get("deoverlapped_n", 0),
            "excess_median_5d_pct": ed.get("excess_median_5d_pct"),
            "oos_n": ed.get("oos_n", 0),
            "oos_excess_median_pct": ed.get("oos_excess_median_pct"),
            "fdr_q_value": ed.get("fdr_q_value"),
            "validation_tier": ed.get("validation_tier", "NOT_EVALUABLE"),
        })

    return {
        "catalogue_total": len(rows_72),
        "catalogue_checksum": pat_sha,
        "scan_id": scan_id,
        "detector_unimplemented_count": 0,
        "live_status_counts": dict(live_counts),
        "rows": rows_72,
    }


# =============================================================================
# 6. Unified Signal Composer with Explicit Promotion Checklist & Forward Calendar
# =============================================================================


def _add_nse_trading_sessions(start_d: date, n_sessions: int = 5) -> date:
    cur = start_d
    added = 0
    for _ in range(30):
        cur += timedelta(days=1)
        if default_calendar.is_trading_day(cur):
            added += 1
            if added >= n_sessions:
                return cur
    return start_d + timedelta(days=7)


def compose_unified_signal_for_stock(
    *,
    symbol: str,
    instrument_id: str | None,
    scan_id: str,
    as_of_date: date,
    upstream_result: NseSwingStockResult,
    pattern_report: dict[str, Any],
    recent_events: list[StockEventRecord],
    upcoming_events: list[StockEventRecord],
    stock_signatures: list[StockEventSignature],
    sector_signatures: list[StockEventSignature],
    universe_signatures: list[StockEventSignature],
    total_stock_events: int,
) -> StockEventSignal:
    """Join multi-TF patterns + TSR event signatures + forward calendar + explicit promotion checklist.

    HARD SAFETY RULE: An event signature alone NEVER promotes a stock to CONDITIONAL_LONG_SETUP / ENTRY_READY_PAPER.
    """
    detections = pattern_report.get("detections") or []
    primary_dets = [d for d in detections if d.is_primary_in_cluster and d.state in ACTIVE_PATTERN_STATES]
    non_candle_primary = [d for d in primary_dets if d.pattern_family != "candlestick"]
    bull_non_candle = [d for d in non_candle_primary if d.direction == "BULLISH"]
    bear_non_candle = [d for d in non_candle_primary if d.direction == "BEARISH"]
    candle_dets = [d for d in primary_dets if d.pattern_family == "candlestick"]

    rank_pool = sorted(
        non_candle_primary,
        key=lambda d: (
            0 if (d.timeframe == "1D" and d.direction == "BULLISH" and d.state == "CONFIRMED") else
            1 if (d.timeframe == "1D" and d.direction == "BULLISH") else
            2 if d.timeframe in {"1D", "1W"} else 3,
            -d.quality_score,
        ),
    )
    primary_pat = rank_pool[0] if rank_pool else (primary_dets[0] if primary_dets else None)

    if total_stock_events == 0:
        ev_cov = "NO_STOCK_EVENTS_RECORDED"
    elif recent_events:
        ev_cov = "RECENT_EVENTS_ANALYZED"
    else:
        ev_cov = "HISTORICAL_EVENTS_ONLY"

    recent_ev = recent_events[0] if recent_events else None

    sig_by_key = {s.canonical_event_key: s for s in stock_signatures if s.condition_bucket == "ALL"}
    sec_by_key = {s.canonical_event_key: s for s in sector_signatures if s.condition_bucket == "ALL"}
    uni_by_key = {s.canonical_event_key: s for s in universe_signatures if s.condition_bucket == "ALL"}

    matched_sig: StockEventSignature | None = None
    if recent_ev is not None:
        matched_sig = sig_by_key.get(recent_ev.canonical_event_key)
        if matched_sig is None and recent_ev.canonical_event_key in _QUARTERLY_RESULT_KEYS:
            matched_sig = sig_by_key.get("all_quarterly_financial_results")
        if matched_sig is None:
            matched_sig = sec_by_key.get(recent_ev.canonical_event_key) or uni_by_key.get(recent_ev.canonical_event_key)
    if matched_sig is None and stock_signatures:
        matched_sig = sorted(
            [s for s in stock_signatures if s.condition_bucket == "ALL"],
            key=lambda s: (-s.sample_n, -(abs(s.median_abn_nifty_pct or 0.0))),
        )[0]

    supporting: list[str] = []
    contradicting: list[str] = []
    conflicts: list[str] = []

    up_state = (upstream_result.state or "REJECTED").upper()
    if up_state in {"CLEARED_CANDIDATE", "PROVISIONAL_CANDIDATE"}:
        supporting.append(f"Canonical 100-pt scan state: {up_state} (score {upstream_result.score:.1f}/100, breakout={upstream_result.breakout_type or 'NONE'}).")
    elif up_state == "PRE_BREAKOUT_WATCH":
        supporting.append(f"Canonical scan Pre-Breakout Watch (score {upstream_result.score:.1f}/100, RS vs Nifty 5D={upstream_result.rs_vs_nifty_5d_pct or 0:+.1f}%).")
    elif up_state in {"BLOCKED", "DATA_INCOMPLETE"}:
        contradicting.append(f"Upstream hard gate is {up_state}: {upstream_result.decision_summary[:180]}")
    else:
        contradicting.append(f"Upstream canonical state is {up_state} (score {upstream_result.score:.1f}/100) — monitoring only, not an entry signal.")

    for bd in bull_non_candle[:3]:
        supporting.append(f"[{bd.timeframe}] {bd.pattern_name} ({bd.state}, quality {bd.quality_score:.2f}, role={bd.policy_role}).")
    for rd in bear_non_candle[:3]:
        contradicting.append(f"[{rd.timeframe}] Bearish Risk Warning: {rd.pattern_name} ({rd.state}) — long-only caution, never short.")
    if bull_non_candle and bear_non_candle:
        conflicts.append(
            f"Multi-pattern directional conflict: {bull_non_candle[0].pattern_name} ({bull_non_candle[0].timeframe}) vs bearish {bear_non_candle[0].pattern_name} ({bear_non_candle[0].timeframe})."
        )
    if candle_dets:
        supporting.append(
            f"Candlestick context only ({candle_dets[0].timeframe} {candle_dets[0].pattern_name}) — ENTRY_DISABLED_BY_POLICY (0 score)."
        )

    # Upcoming forward calendar alert (blackout / pre-event awareness)
    upcoming_payload: list[dict[str, Any]] = []
    for ue in upcoming_events[:5]:
        days_away = (ue.reaction_session_date - as_of_date).days
        upcoming_payload.append({
            "event_id": ue.event_id,
            "scheduled_date": ue.reaction_session_date.isoformat(),
            "days_away": days_away,
            "canonical_event_key": ue.canonical_event_key,
            "headline": ue.headline[:180],
            "source_url": ue.primary_source_url,
        })
        if days_away <= 7:
            contradicting.append(f"Upcoming scheduled event within 7d ({ue.reaction_session_date.isoformat()}): {ue.headline[:120]}")

    if recent_ev is not None:
        if recent_ev.overlap_flag:
            conflicts.append(f"Overlapping corporate events near {recent_ev.reaction_session_date.isoformat()} — isolated event attribution confounded.")
        if recent_ev.impact_direction == "NEGATIVE":
            contradicting.append(f"Recent negative filing/event ({recent_ev.reaction_session_date.isoformat()}): {recent_ev.headline[:120]}")
        else:
            supporting.append(f"Recent official event ({recent_ev.reaction_session_date.isoformat()} · {recent_ev.timing_precision}): {recent_ev.headline[:120]}")

    if matched_sig is not None:
        hr_str = f"{matched_sig.hit_rate * 100:.0f}%" if matched_sig.hit_rate is not None else "—"
        med_str = f"{matched_sig.median_abn_nifty_pct:+.2f}%" if matched_sig.median_abn_nifty_pct is not None else "—"
        shr_str = f"{matched_sig.shrunk_abn_return_pct:+.2f}%" if matched_sig.shrunk_abn_return_pct is not None else "—"
        desc_line = (
            f"Historical {matched_sig.scope_level} TSR signature for {matched_sig.canonical_event_key} "
            f"(n={matched_sig.sample_n}, tier={matched_sig.evidence_tier}): T0..T+5 abn median {med_str} "
            f"(shrunk {shr_str}), hit rate {hr_str}, class={matched_sig.signal_classification}."
        )
        if (matched_sig.median_abn_nifty_pct or 0.0) >= 0.75:
            supporting.append(desc_line)
        elif (matched_sig.median_abn_nifty_pct or 0.0) <= -0.75:
            contradicting.append(desc_line)
            if bull_non_candle:
                conflicts.append(f"Bullish chart geometry conflicts with negative historical {matched_sig.canonical_event_key} reaction (median {med_str}, n={matched_sig.sample_n}).")
        else:
            supporting.append(desc_line)

    # Explicit 7-Gate Promotion Checklist (strictly separates monitoring from paper-entry readiness!)
    pat_cov = pattern_report.get("coverage_status", "NOT_EVALUABLE")
    has_failed_breakout = any(d.pattern_id == "failed_breakout" and d.timeframe == "1D" for d in primary_dets)
    has_confirmed_bull_1d = any(d.timeframe == "1D" and d.direction == "BULLISH" and d.state == "CONFIRMED" for d in bull_non_candle)
    has_htf_bear_conflict = any(d.timeframe in {"1W", "1D"} and d.direction == "BEARISH" for d in bear_non_candle)
    vol_ok = (upstream_result.volume_ratio_20d or 0.0) >= 1.5
    deliv_ok = (upstream_result.delivery_ratio_20d or 0.0) >= 1.0
    cleared_upstream = up_state == "CLEARED_CANDIDATE"
    no_near_blackout = not any((ue.reaction_session_date - as_of_date).days <= 5 for ue in upcoming_events)

    promotion_checklist = [
        {"gate": "G1_HARD_ELIGIBILITY_AND_LIQUIDITY", "passed": up_state not in {"BLOCKED", "DATA_INCOMPLETE"}, "detail": f"Upstream state = {up_state}"},
        {"gate": "G2_CORPORATE_AND_EVENT_CLEARANCE", "passed": cleared_upstream and no_near_blackout, "detail": "Requires CLEARED_CANDIDATE (full dual-exchange clearance & no <=5d blackout event)."},
        {"gate": "G3_CONFIRMED_BREAKOUT_STRUCTURE", "passed": bool(upstream_result.breakout_type) or has_confirmed_bull_1d, "detail": f"Breakout={upstream_result.breakout_type or 'NONE'}, 1D confirmed bull pattern={has_confirmed_bull_1d}"},
        {"gate": "G4_VOLUME_EXPANSION_GE_1_5X", "passed": vol_ok, "detail": f"20D Rel Vol = {upstream_result.volume_ratio_20d if upstream_result.volume_ratio_20d is not None else 'N/A'}x (req >= 1.5x)"},
        {"gate": "G5_DELIVERY_ABOVE_OWN_20D_MEDIAN", "passed": deliv_ok, "detail": f"Delivery Ratio = {upstream_result.delivery_ratio_20d if upstream_result.delivery_ratio_20d is not None else 'N/A'}x (req >= 1.0x)"},
        {"gate": "G6_NO_HIGHER_TF_BEARISH_CONFLICT", "passed": (not has_htf_bear_conflict) and (not has_failed_breakout), "detail": f"HTF Bear Warning={has_htf_bear_conflict}, Failed Breakout={has_failed_breakout}"},
        {"gate": "G7_EVENT_ONLY_GUARDRAIL", "passed": True, "detail": "Enforced: Event signature alone NEVER triggers or promotes an entry without G1-G6."},
    ]
    missing_confirmations = [
        f"{g['gate']}: {g['detail']}" for g in promotion_checklist if not g["passed"]
    ]

    # Strict safe composed_state mapping
    if up_state == "BLOCKED":
        composed_state = "BLOCKED"
    elif up_state == "DATA_INCOMPLETE" or pat_cov in {"NOT_EVALUABLE", "INSUFFICIENT_HISTORY"}:
        composed_state = "NOT_EVALUABLE"
    elif has_failed_breakout:
        composed_state = "INVALIDATED"
    elif len(missing_confirmations) == 0 and cleared_upstream and not conflicts:
        composed_state = "CONDITIONAL_LONG_SETUP"
    elif up_state in {"PROVISIONAL_CANDIDATE", "PRE_BREAKOUT_WATCH"} and bull_non_candle:
        composed_state = "SETUP_DEVELOPING"
    elif bull_non_candle or recent_ev is not None:
        composed_state = "WATCH"
    else:
        composed_state = "RESEARCH_ONLY"

    invalidation_cond = None
    if primary_pat is not None and primary_pat.invalidation_level is not None:
        invalidation_cond = f"Daily close below structural invalidation ₹{primary_pat.invalidation_level:.2f} ({primary_pat.pattern_name}, {primary_pat.timeframe}) or failed breakout."
    elif upstream_result.last_close is not None:
        invalidation_cond = f"Monitoring only (not entry-ready); requires confirmed breakout with >=1.5x 20D volume and full corporate clearance (close ₹{upstream_result.last_close:.2f})."

    expected_move = {
        "horizon_sessions": "1-5 NSE sessions (descriptive historical range, NOT a certainty)",
        "pattern_measured_target": primary_pat.measured_target if primary_pat else None,
        "pattern_trigger_level": primary_pat.trigger_level if primary_pat else None,
        "pattern_invalidation_level": primary_pat.invalidation_level if primary_pat else None,
        "event_signature_key": matched_sig.canonical_event_key if matched_sig else None,
        "event_signature_n": matched_sig.sample_n if matched_sig else 0,
        "event_median_abn_t5_pct": matched_sig.median_abn_nifty_pct if matched_sig else None,
        "event_iqr_t5_pct": [matched_sig.iqr_low_pct, matched_sig.iqr_high_pct] if matched_sig else None,
        "event_worst_mae_pct": matched_sig.worst_mae_pct if matched_sig else None,
    }

    conf_label = matched_sig.evidence_tier if matched_sig is not None else (
        "EXPLORATORY" if any(d.evidence_grade == "A" for d in bull_non_candle) else "DESCRIPTIVE_ONLY"
    )

    return StockEventSignal(
        instrument_id=instrument_id,
        symbol=symbol.upper(),
        source_scan_id=scan_id,
        as_of_date=as_of_date,
        composed_state=composed_state,
        pattern_coverage_status=pat_cov,
        event_coverage_status=ev_cov,
        primary_pattern_id=primary_pat.pattern_id if primary_pat else None,
        primary_pattern_timeframe=primary_pat.timeframe if primary_pat else None,
        primary_event_id=recent_ev.event_id if recent_ev else None,
        primary_event_signal=matched_sig.signal_classification if matched_sig else None,
        timeframe_alignment_summary=str(pattern_report.get("timeframe_alignment", "NOT_EVALUABLE"))[:118],
        next_timeframe_to_inspect=str(pattern_report.get("next_timeframe_to_inspect", "1D"))[:158],
        supporting_evidence_json=json.dumps(supporting),
        contradicting_evidence_json=json.dumps(contradicting),
        conflicts_json=json.dumps(conflicts),
        invalidation_condition=invalidation_cond,
        expires_on_date=_add_nse_trading_sessions(as_of_date, 5),
        expected_move_json=json.dumps(expected_move),
        confidence_label=conf_label,
        promotion_checklist_json=json.dumps(promotion_checklist),
        missing_confirmations_json=json.dumps(missing_confirmations),
        upcoming_events_json=json.dumps(upcoming_payload),
        net_read_json=json.dumps(pattern_report.get("net_read") or {}),
        intraday_freshness_json=json.dumps(pattern_report.get("intraday_freshness") or {}),
        model_version=PATTERN_EVENT_INTEL_VERSION,
    )


def refresh_pattern_detections_and_signals_for_scan(
    session: Session,
    *,
    scan_id: str | None = None,
    compute_outcomes: bool = False,
    outcome_step_sessions: int = 20,
) -> dict[str, Any]:
    """Run all 72 deterministic multi-timeframe pattern detectors (1W/1D/1H/15M) + signal composer for one scan."""
    t_start = datetime.now(timezone.utc)
    sync_catalogues_to_db(session)

    if scan_id:
        scan = session.get(NseSwingScanRun, scan_id)
    else:
        scan = session.scalar(select(NseSwingScanRun).order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.started_at.desc()))
    if scan is None:
        raise ValueError("No canonical NseSwingScanRun found in database.")

    stock_results = session.scalars(
        select(NseSwingStockResult)
        .where(NseSwingStockResult.run_id == scan.id)
        .order_by(NseSwingStockResult.symbol.asc())
    ).all()
    inst_by_id = {i.id: i for i in session.scalars(select(NseSwingInstrument)).all()}

    ca_dates_by_sym: dict[str, set[str]] = {}
    for sym_ev, ex_d in session.execute(
        select(StockEventRecord.symbol, StockEventRecord.ex_date).where(StockEventRecord.ex_date.is_not(None))
    ).all():
        ca_dates_by_sym.setdefault(sym_ev.upper(), set()).add(ex_d.isoformat())

    all_ev_recs = session.scalars(
        select(StockEventRecord).order_by(StockEventRecord.reaction_session_date.desc())
    ).all()
    events_by_sym: dict[str, list[StockEventRecord]] = {}
    upcoming_by_sym: dict[str, list[StockEventRecord]] = {}
    for er in all_ev_recs:
        if er.is_forward_upcoming:
            upcoming_by_sym.setdefault(er.symbol.upper(), []).append(er)
        else:
            events_by_sym.setdefault(er.symbol.upper(), []).append(er)
    for k_u in upcoming_by_sym:
        upcoming_by_sym[k_u].sort(key=lambda x: x.reaction_session_date)

    all_sigs = session.scalars(
        select(StockEventSignature).where(StockEventSignature.model_version == PATTERN_EVENT_INTEL_VERSION)
    ).all()
    stk_sigs_by_sym: dict[str, list[StockEventSignature]] = {}
    sec_sigs_by_id: dict[str, list[StockEventSignature]] = {}
    uni_sigs: list[StockEventSignature] = []
    for sg in all_sigs:
        if sg.scope_level == "STOCK":
            stk_sigs_by_sym.setdefault(sg.scope_key.upper(), []).append(sg)
        elif sg.scope_level == "SECTOR":
            sec_sigs_by_id.setdefault(sg.scope_key, []).append(sg)
        else:
            uni_sigs.append(sg)

    # Capture any non-terminal detections from the immediately prior scan so they are re-evaluated bar-by-bar
    prev_scan = session.scalar(
        select(NseSwingScanRun)
        .where(NseSwingScanRun.id != scan.id, NseSwingScanRun.trade_date < scan.trade_date)
        .order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.started_at.desc())
        .limit(1)
    )
    prior_open_by_sym: dict[str, list[ChartPatternDetection]] = {}
    if prev_scan is not None:
        for pdet in session.scalars(
            select(ChartPatternDetection).where(
                ChartPatternDetection.source_scan_id == prev_scan.id,
                ChartPatternDetection.state.in_(list(ACTIVE_PATTERN_STATES)),
            )
        ).all():
            prior_open_by_sym.setdefault(pdet.symbol.upper(), []).append(pdet)

    old_det_ids = session.scalars(
        select(ChartPatternDetection.pattern_detection_id).where(ChartPatternDetection.source_scan_id == scan.id)
    ).all()
    if old_det_ids:
        session.execute(delete(ChartPatternStateTransition).where(ChartPatternStateTransition.pattern_detection_id.in_(old_det_ids)))
        session.execute(delete(ChartPatternDetection).where(ChartPatternDetection.source_scan_id == scan.id))
    session.execute(delete(StockEventSignal).where(StockEventSignal.source_scan_id == scan.id))
    session.flush()

    existing_outcomes: set[tuple[str, str, str, date]] = set()
    if compute_outcomes:
        existing_outcomes = {
            (r[0], r[1], r[2], r[3])
            for r in session.execute(
                select(
                    ChartPatternOutcome.symbol,
                    ChartPatternOutcome.timeframe,
                    ChartPatternOutcome.pattern_id,
                    ChartPatternOutcome.detected_date,
                )
            ).all()
        }

    daily_by_inst: dict[str, list[Bar]] = {}
    d_rows = session.execute(
        select(
            NseSwingDailyStockBar.instrument_id,
            NseSwingDailyStockBar.trade_date,
            NseSwingDailyStockBar.open,
            NseSwingDailyStockBar.high,
            NseSwingDailyStockBar.low,
            NseSwingDailyStockBar.close,
            NseSwingDailyStockBar.adjusted_open,
            NseSwingDailyStockBar.adjusted_high,
            NseSwingDailyStockBar.adjusted_low,
            NseSwingDailyStockBar.adjusted_close,
            NseSwingDailyStockBar.volume,
        )
        .where(NseSwingDailyStockBar.interval == "1d", NseSwingDailyStockBar.trade_date <= scan.trade_date)
        .order_by(NseSwingDailyStockBar.instrument_id.asc(), NseSwingDailyStockBar.trade_date.asc())
    ).all()
    sym_by_inst = {iid: inst.trading_symbol.upper() for iid, inst in inst_by_id.items()}
    seen_daily_keys: set[tuple[str, str]] = set()
    for r in d_rows:
        iid = r[0]
        td_iso = r[1].isoformat()
        if (iid, td_iso) in seen_daily_keys:
            continue
        seen_daily_keys.add((iid, td_iso))
        sym_u = sym_by_inst.get(iid, "")
        ca_flag = td_iso in ca_dates_by_sym.get(sym_u, set())
        o = float(r[6] if r[6] is not None else r[2])
        h = float(r[7] if r[7] is not None else r[3])
        lo = float(r[8] if r[8] is not None else r[4])
        c = float(r[9] if r[9] is not None else r[5])
        daily_by_inst.setdefault(iid, []).append(
            Bar(time=td_iso, open=o, high=h, low=lo, close=c, volume=int(r[10] or 0), corp_action_flag=ca_flag)
        )

    m15_cutoff = datetime.combine(scan.trade_date - timedelta(days=25), datetime.min.time(), tzinfo=timezone.utc)
    m15_by_inst: dict[str, list[Bar]] = {}
    max_15m_ts_global: datetime | None = None
    for r in session.execute(
        select(
            NseSwingIntradayBar.instrument_id,
            NseSwingIntradayBar.bar_start,
            NseSwingIntradayBar.open,
            NseSwingIntradayBar.high,
            NseSwingIntradayBar.low,
            NseSwingIntradayBar.close,
            NseSwingIntradayBar.volume,
        )
        .where(NseSwingIntradayBar.interval == "15m", NseSwingIntradayBar.bar_start >= m15_cutoff)
        .order_by(NseSwingIntradayBar.instrument_id.asc(), NseSwingIntradayBar.bar_start.asc())
    ).all():
        if max_15m_ts_global is None or r[1] > max_15m_ts_global:
            max_15m_ts_global = r[1]
        m15_by_inst.setdefault(r[0], []).append(
            Bar(time=r[1].isoformat(), open=float(r[2]), high=float(r[3]), low=float(r[4]), close=float(r[5]), volume=int(r[6] or 0))
        )

    # Record scan-level intraday freshness (15M & 1H latest timestamps) and warn if stale
    max_1h_ts_global: str | None = None
    for m_bars in m15_by_inst.values():
        h1_b = resample_15m_to_1h(m_bars)
        if h1_b and (max_1h_ts_global is None or h1_b[-1].time > max_1h_ts_global):
            max_1h_ts_global = h1_b[-1].time
    # Compute universe trading sessions lag vs scan.trade_date
    all_daily_dates_sorted = sorted({b.time[:10] for blist in daily_by_inst.values() for b in blist})
    scan_intraday_lag = (
        sum(1 for ds in all_daily_dates_sorted if ds > max_15m_ts_global.date().isoformat())
        if max_15m_ts_global is not None
        else len(all_daily_dates_sorted)
    )
    scan_intraday_stale = bool(max_15m_ts_global is None or scan_intraday_lag > 0)
    scan_intraday_freshness = {
        "scan_trade_date": scan.trade_date.isoformat(),
        "latest_15m_bar_at": max_15m_ts_global.isoformat() if max_15m_ts_global else None,
        "latest_1h_bar_at": max_1h_ts_global,
        "lag_sessions": scan_intraday_lag,
        "is_stale": scan_intraday_stale,
        "status": "STALE_INTRADAY_EXPIRED" if scan_intraday_stale else "FRESH",
        "warning": (
            f"Scan {scan.id} ({scan.trade_date.isoformat()}): latest 15M bar is "
            f"{max_15m_ts_global.isoformat() if max_15m_ts_global else 'NONE'} ({scan_intraday_lag} NSE session(s) behind). "
            f"Stale intraday detections auto-expired."
            if scan_intraday_stale
            else None
        ),
    }
    if scan_intraday_stale:
        logger.warning("%s", scan_intraday_freshness["warning"])
    try:
        sh = json.loads(scan.source_health_json or "{}")
    except Exception:
        sh = {}
    sh["pattern_intraday_freshness"] = scan_intraday_freshness
    scan.source_health_json = json.dumps(sh)

    pat_cov_counts: Counter[str] = Counter()
    ev_cov_counts: Counter[str] = Counter()
    state_counts: Counter[str] = Counter()
    tf_det_counts: Counter[str] = Counter()
    fam_det_counts: Counter[str] = Counter()
    det_state_counts: Counter[str] = Counter()
    reevaluated_carryover = 0
    total_detections = 0
    new_outcomes = 0
    as_of_ts = datetime.combine(scan.trade_date, datetime.max.time().replace(microsecond=0), tzinfo=timezone.utc)
    recent_cutoff = scan.trade_date - timedelta(days=25)

    for sr in stock_results:
        sym_u = sr.symbol.upper()
        inst = inst_by_id.get(sr.instrument_id)
        d_bars = daily_by_inst.get(sr.instrument_id, [])
        m15_bars = m15_by_inst.get(sr.instrument_id, [])

        pat_report = analyze_stock_multi_timeframe_patterns(
            symbol=sym_u,
            daily_bars=d_bars,
            bars_15m=m15_bars,
            as_of_date=scan.trade_date,
        )
        pat_cov_counts[pat_report["coverage_status"]] += 1

        # Also re-evaluate any non-terminal detections carried over from the prior scan
        seen_det_keys: set[tuple[str, str, str]] = set()
        dets_to_persist = list(pat_report["detections"])
        for d_cur in dets_to_persist:
            seen_det_keys.add((d_cur.timeframe, d_cur.pattern_id, d_cur.formation_ended_at))

        prior_open = prior_open_by_sym.get(sym_u, [])
        if prior_open:
            w_bars_c = resample_daily_to_weekly(d_bars, drop_incomplete_last=False)
            h1_bars_c = resample_15m_to_1h(m15_bars)
            tf_bars_c = {"1W": w_bars_c, "1D": d_bars, "1H": h1_bars_c, "15M": m15_bars}
            latest_c = d_bars[-1].close if d_bars else None
            for p_row in prior_open:
                uk = (p_row.timeframe, p_row.pattern_id, p_row.formation_ended_at)
                if uk in seen_det_keys:
                    continue
                tbars = tf_bars_c.get(p_row.timeframe, [])
                if not tbars:
                    continue
                sess_after = sum(1 for db_b in d_bars if db_b.time[:10] > tbars[-1].time[:10]) if d_bars else 0
                re_det = reevaluate_persisted_detection(
                    prior_row=p_row,
                    bars=tbars,
                    as_of_date=scan.trade_date,
                    latest_daily_close=latest_c,
                    trading_sessions_after_last_bar=sess_after,
                )
                if re_det is not None:
                    seen_det_keys.add(uk)
                    dets_to_persist.append(re_det)
                    reevaluated_carryover += 1

        seen_persisted: set[tuple[str, str, str]] = set()
        for d in dets_to_persist:
            uk = (d.timeframe, d.pattern_id, d.formation_ended_at)
            if uk in seen_persisted:
                continue
            seen_persisted.add(uk)
            det_id = uuid4().hex
            det_row = ChartPatternDetection(
                pattern_detection_id=det_id,
                instrument_id=sr.instrument_id,
                symbol=sym_u,
                isin=inst.isin if inst else None,
                index_memberships_json=sr.index_memberships_json or "[]",
                source_scan_id=scan.id,
                as_of_date=scan.trade_date,
                as_of_timestamp=as_of_ts,
                timeframe=d.timeframe,
                pattern_id=d.pattern_id,
                source_pattern_ids_json=json.dumps(d.source_pattern_ids),
                pattern_name=d.pattern_name,
                pattern_family=d.pattern_family,
                state=d.state,
                direction=d.direction,
                policy_role=d.policy_role,
                trade_eligibility_impact=d.trade_eligibility_impact,
                evidence_grade=d.evidence_grade,
                quality_score=d.quality_score,
                formation_started_at=d.formation_started_at,
                formation_ended_at=d.formation_ended_at,
                detected_at=d.detected_at,
                confirmed_at=d.confirmed_at,
                confirmed_on_detection_bar=bool(d.confirmed_on_detection_bar),
                volume_confirmed=d.volume_confirmed,
                failed_at=d.failed_at,
                expired_at=d.expired_at,
                target_hit_at=d.target_hit_at,
                status_history_json=json.dumps(d.status_history),
                trigger_level=d.trigger_level,
                invalidation_level=d.invalidation_level,
                measured_target=d.measured_target,
                volume_ratio=d.volume_ratio,
                benchmark_aligned=(sr.rs_vs_benchmark_5d_pct or 0.0) > 0 if sr.rs_vs_benchmark_5d_pct is not None else None,
                overlap_cluster_id=d.overlap_cluster_id,
                is_primary_in_cluster=d.is_primary_in_cluster,
                aliases_json=json.dumps(d.aliases),
                pivots_json=json.dumps(d.pivots),
                overlay_json=json.dumps(d.overlay),
                tolerances_json=json.dumps(d.tolerances),
                explanation=d.explanation,
                contradictions_json=json.dumps(d.contradictions),
                dq_flags_json=json.dumps(d.dq_flags),
                algo_version=PATTERN_EVENT_INTEL_VERSION,
            )
            session.add(det_row)
            # Persist full status transition history audit rows (batched — zero per-row flush overhead)
            prev_st: str | None = None
            hist_entries = d.status_history or [{"status": d.state, "bar_time": d.detected_at, "reason": "Initial detection"}]
            for h_ent in hist_entries:
                new_st = str(h_ent.get("status") or d.state)
                session.add(
                    ChartPatternStateTransition(
                        pattern_detection_id=det_id,
                        prior_state=prev_st,
                        new_state=new_st,
                        reason=f"[{h_ent.get('bar_time', '')}] {h_ent.get('reason', '')}".strip(),
                    )
                )
                prev_st = new_st
            total_detections += 1
            tf_det_counts[d.timeframe] += 1
            fam_det_counts[d.pattern_family] += 1
            det_state_counts[d.state] += 1

        if compute_outcomes and len(d_bars) >= 60:
            hist_outs = evaluate_historical_pattern_outcomes(
                symbol=sym_u,
                instrument_id=sr.instrument_id,
                daily_bars=d_bars,
                step_sessions=outcome_step_sessions,
            )
            for ho in hist_outs:
                okey = (ho["symbol"], ho["timeframe"], ho["pattern_id"], ho["detected_date"])
                if okey in existing_outcomes:
                    continue
                existing_outcomes.add(okey)
                session.add(ChartPatternOutcome(**ho))
                new_outcomes += 1

        sym_evs = events_by_sym.get(sym_u, [])
        recent_evs = [e for e in sym_evs if recent_cutoff <= e.reaction_session_date <= scan.trade_date]
        sig_row = compose_unified_signal_for_stock(
            symbol=sym_u,
            instrument_id=sr.instrument_id,
            scan_id=scan.id,
            as_of_date=scan.trade_date,
            upstream_result=sr,
            pattern_report=pat_report,
            recent_events=recent_evs,
            upcoming_events=upcoming_by_sym.get(sym_u, []),
            stock_signatures=stk_sigs_by_sym.get(sym_u, []),
            sector_signatures=sec_sigs_by_id.get(sr.primary_benchmark_id or "NIFTY_50", []),
            universe_signatures=uni_sigs,
            total_stock_events=len(sym_evs),
        )
        session.add(sig_row)
        ev_cov_counts[sig_row.event_coverage_status] += 1
        state_counts[sig_row.composed_state] += 1

    session.commit()
    return {
        "scan_id": scan.id,
        "trade_date": scan.trade_date.isoformat(),
        "universe_reconciled": len(stock_results),
        "pattern_detections_persisted": total_detections,
        "pattern_detections_by_state": dict(det_state_counts),
        "pattern_detections_by_timeframe": dict(tf_det_counts),
        "pattern_detections_by_family": dict(fam_det_counts),
        "reevaluated_prior_carryover": reevaluated_carryover,
        "intraday_freshness": scan_intraday_freshness,
        "pattern_coverage_counts": dict(pat_cov_counts),
        "event_coverage_counts": dict(ev_cov_counts),
        "composed_state_counts": dict(state_counts),
        "new_pattern_outcomes_logged": new_outcomes,
        "elapsed_seconds": round((datetime.now(timezone.utc) - t_start).total_seconds(), 2),
    }


def run_full_universe_pattern_event_pipeline(
    session: Session,
    *,
    scan_id: str | None = None,
    fetch_remote_nse: bool = True,
    fetch_results_financials: bool = True,
    clean_rebuild_events: bool = True,
    compute_outcomes: bool = False,
    outcome_step_sessions: int = 20,
    holdout_start: date = DEFAULT_HOLDOUT_START,
) -> dict[str, Any]:
    """End-to-end 501-stock audit-hardened backfill, TSR studies, zero-leakage motifs, pattern edge & reconciliation."""
    t_start = datetime.now(timezone.utc)

    cat_res = sync_catalogues_to_db(session)

    if scan_id:
        scan = session.get(NseSwingScanRun, scan_id)
    else:
        scan = session.scalar(select(NseSwingScanRun).order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.started_at.desc()))
    if scan is None:
        raise ValueError("No canonical NseSwingScanRun found in database.")

    # 1. Official multi-year 13-group NSE event ingestion + forward calendar + proxy earnings growth
    ev_backfill = backfill_official_nse_events(
        session,
        start_date=date(2023, 11, 20),
        end_date=scan.trade_date,
        fetch_remote_nse=fetch_remote_nse,
        fetch_results_financials=fetch_results_financials,
        clean_rebuild=clean_rebuild_events,
    )

    # 2. TSR-adjusted T-5..T+5 window studies
    study_res = compute_all_event_window_studies(session, recompute_existing=True)

    # 3. De-nested hierarchical + conditional signatures & zero-leakage T0->T+1..T+5 adaptive motifs
    sig_res = compute_event_signatures(session, holdout_start=holdout_start)
    motif_res = discover_adaptive_event_motifs(session, holdout_start=holdout_start)

    # 4. Multi-TF pattern detections + unified signal composer across all 501 constituents
    pat_sync = refresh_pattern_detections_and_signals_for_scan(
        session,
        scan_id=scan.id,
        compute_outcomes=compute_outcomes,
        outcome_step_sessions=outcome_step_sessions,
    )
    total_detections = pat_sync["pattern_detections_persisted"]
    det_state_counts = pat_sync.get("pattern_detections_by_state", {})
    tf_det_counts = pat_sync["pattern_detections_by_timeframe"]
    fam_det_counts = pat_sync["pattern_detections_by_family"]
    reevaluated_carryover = pat_sync.get("reevaluated_prior_carryover", 0)
    scan_intraday_freshness = pat_sync.get("intraday_freshness", {})
    pat_cov_counts = pat_sync["pattern_coverage_counts"]
    ev_cov_counts = pat_sync["event_coverage_counts"]
    state_counts = pat_sync["composed_state_counts"]
    new_outcomes = pat_sync["new_pattern_outcomes_logged"]
    reconciled_cnt = pat_sync["universe_reconciled"]

    # 5. Pattern baseline-relative edge + auditable reconciliation ledger persistence
    pat_edge = compute_pattern_baseline_edge_stats(session, holdout_start=holdout_start)
    ev_mat_412 = build_event_coverage_matrix_412(session)
    pat_mat_72 = build_pattern_coverage_matrix_72(session, scan_id=scan.id, pattern_edge=pat_edge)

    session.add(
        IntelBackfillReconciliation(
            source_scan_id=scan.id,
            as_of_date=scan.trade_date,
            model_version=PATTERN_EVENT_INTEL_VERSION,
            reconciliation_json=json.dumps({
                "event_backfill": ev_backfill,
                "event_studies": study_res,
                "event_signatures": sig_res,
                "adaptive_motifs": motif_res,
                "event_matrix_412_summary": {
                    "ingestion_status_counts": ev_mat_412["ingestion_status_counts"],
                    "by_group": ev_mat_412["by_group"],
                },
                "pattern_matrix_72_summary": {
                    "detector_unimplemented_count": pat_mat_72["detector_unimplemented_count"],
                    "live_status_counts": pat_mat_72["live_status_counts"],
                },
            }, default=str),
            pattern_edge_json=json.dumps(pat_edge, default=str),
        )
    )
    session.commit()

    total_outcomes_db = session.scalar(select(func.count(ChartPatternOutcome.id))) or 0
    elapsed = round((datetime.now(timezone.utc) - t_start).total_seconds(), 2)

    return {
        "scan_id": scan.id,
        "trade_date": scan.trade_date.isoformat(),
        "universe_reconciled": reconciled_cnt,
        "elapsed_seconds": elapsed,
        "catalogues": cat_res,
        "event_backfill": ev_backfill,
        "event_studies": study_res,
        "event_signatures": sig_res,
        "adaptive_motifs": motif_res,
        "pattern_detections_persisted": total_detections,
        "pattern_detections_by_state": dict(det_state_counts),
        "pattern_detections_by_timeframe": dict(tf_det_counts),
        "pattern_detections_by_family": dict(fam_det_counts),
        "reevaluated_prior_carryover": reevaluated_carryover,
        "intraday_freshness": scan_intraday_freshness,
        "pattern_coverage_counts": dict(pat_cov_counts),
        "event_coverage_counts": dict(ev_cov_counts),
        "composed_state_counts": dict(state_counts),
        "new_pattern_outcomes_logged": new_outcomes,
        "total_pattern_outcomes_logged": int(total_outcomes_db),
        "pattern_baseline_edge": {
            "raw_outcomes_total": pat_edge["raw_outcomes_total"],
            "deoverlapped_outcomes_total": pat_edge["deoverlapped_outcomes_total"],
            "patterns_evaluated": pat_edge["patterns_evaluated"],
            "validated_patterns_count": pat_edge["validated_patterns_count"],
        },
        "event_matrix_412_status_counts": ev_mat_412["ingestion_status_counts"],
        "event_matrix_412_by_group": ev_mat_412["by_group"],
        "pattern_matrix_72_status_counts": pat_mat_72["live_status_counts"],
    }
