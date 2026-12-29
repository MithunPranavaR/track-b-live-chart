"""Phase 2.4 Strategy Scorecard Classification & Independent-Episode Audit Utilities.

STRICT GOVERNANCE:
- Enforces explicit, non-overlapping strategy states:
  `KEEP | WATCH | DROP | UNTESTED | BLOCKED | INSUFFICIENT_SAMPLE | QUARANTINED`.
- Never misclassifies untested strategies (`n_trades == 0` and no skips/quarantine) or
  risk-budget-blocked strategies (`n_trades == 0` with `n_skips > 0`) as `DROP`.
- Fixes high-frequency `gap_days=5` episode chaining by reporting BOTH gap-connected clusters
  AND genuinely non-overlapping calendar-month blocks, Kish effective sample size (`N_eff`),
  and block-bootstrap 95% confidence intervals (resampling whole independent blocks, never raw trades).
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date
from typing import Any

import numpy as np

STRATEGY_CLASSIFICATION_STATES: tuple[str, ...] = (
    "KEEP",
    "WATCH",
    "DROP",
    "UNTESTED",
    "BLOCKED",
    "INSUFFICIENT_SAMPLE",
    "QUARANTINED",
)


def classify_strategy_state(
    *,
    n_clean_trades: int,
    n_skips: int = 0,
    n_quarantined_trades: int = 0,
    passed_strict_gates: bool = False,
    is_watch_candidate: bool = False,
    min_adequate_trades: int = 30,
    min_independent_blocks: int = 6,
    independent_blocks: int | None = None,
    has_selection_bias_or_quarantine: bool = False,
    non_entry_role: bool = False,
) -> tuple[str, str]:
    """Deterministic classification into the 7 canonical Phase 2.4 states."""
    if passed_strict_gates:
        return "KEEP", "Passed all pre-registered OOS, cost-stress, placebo, and multiple-testing gates."
    if has_selection_bias_or_quarantine and n_clean_trades == 0:
        return "QUARANTINED", "Excluded/quarantined due to sealed-holdout overlap or data integrity quarantine."
    if n_clean_trades == 0:
        if n_skips > 0:
            return (
                "BLOCKED",
                f"Zero executed clean trades due to {n_skips:,} sizing/risk-budget/entitlement skips (not an alpha test).",
            )
        if n_quarantined_trades > 0:
            return (
                "QUARANTINED",
                f"All {n_quarantined_trades:,} historical trades fell in sealed-holdout or quarantined windows; zero pre-holdout trades.",
            )
        if non_entry_role:
            return "UNTESTED", "Non-entry registry module (setup/filter/allocator/regime/research-only) not standalone-backtested."
        return "UNTESTED", "Zero clean pre-holdout backtest trades executed; no empirical evidence yet."
    if is_watch_candidate:
        return "WATCH", "Shows exploratory signal or structural lead but fails strict promotion gates; requires deeper OOS/data proof."
    if n_clean_trades < min_adequate_trades or (independent_blocks is not None and independent_blocks < min_independent_blocks):
        return (
            "INSUFFICIENT_SAMPLE",
            f"Only n={n_clean_trades} clean trades across {independent_blocks if independent_blocks is not None else '?'} independent blocks (< floor).",
        )
    return "DROP", "Adequately tested on clean pre-holdout data and failed after realistic costs/slippage."


def _gap_episodes(dates: list[date], gap_days: int = 5) -> list[list[int]]:
    if not dates:
        return []
    indexed = sorted(enumerate(dates), key=lambda x: x[1])
    eps: list[list[int]] = [[indexed[0][0]]]
    prev = indexed[0][1]
    for i, d in indexed[1:]:
        if (d - prev).days <= gap_days:
            eps[-1].append(i)
        else:
            eps.append([i])
        prev = d
    return eps


def _calendar_month_blocks(dates: list[date]) -> dict[str, list[int]]:
    blocks: dict[str, list[int]] = defaultdict(list)
    for i, d in enumerate(dates):
        blocks[f"{d.year:04d}-{d.month:02d}"].append(i)
    return dict(sorted(blocks.items()))


def _kish_neff(sizes: list[int]) -> float:
    tot = sum(sizes)
    if tot <= 0:
        return 0.0
    denom = sum(s * s for s in sizes)
    return round((tot * tot) / max(1, denom), 2)


def _length_dist(sizes: list[int]) -> dict[str, float | int]:
    if not sizes:
        return {"count": 0, "min": 0, "p25": 0, "median": 0, "p75": 0, "p90": 0, "max": 0}
    arr = np.array(sizes, dtype=float)
    return {
        "count": len(sizes),
        "min": int(np.min(arr)),
        "p25": round(float(np.percentile(arr, 25)), 1),
        "median": round(float(np.percentile(arr, 50)), 1),
        "p75": round(float(np.percentile(arr, 75)), 1),
        "p90": round(float(np.percentile(arr, 90)), 1),
        "max": int(np.max(arr)),
    }


def _block_bootstrap_mean_ci(
    returns: list[float],
    blocks: list[list[int]],
    *,
    n_boot: int = 600,
    seed: int = 20261229,
) -> dict[str, Any]:
    """Block-bootstrap 95% CI & block-clustered t-stat resampling whole independent blocks."""
    m = len(blocks)
    if m == 0 or not returns:
        return {"ci95_low_pct": None, "ci95_high_pct": None, "block_t_stat": None, "sampling_unit": "EMPTY"}
    if m < 2:
        return {
            "ci95_low_pct": None,
            "ci95_high_pct": None,
            "block_t_stat": None,
            "sampling_unit": "SINGLE_BLOCK_UNESTIMABLE",
        }
    arr = np.array(returns, dtype=float)
    block_sums = np.array([float(np.sum(arr[idxs])) for idxs in blocks], dtype=float)
    block_lens = np.array([len(idxs) for idxs in blocks], dtype=float)
    block_means = block_sums / np.maximum(1.0, block_lens)

    # Cluster-robust (ratio-estimator) SE across blocks
    mu_hat = float(np.sum(block_sums) / max(1.0, np.sum(block_lens)))
    n_bar = float(np.mean(block_lens))
    resid = block_sums - mu_hat * block_lens
    var_cluster = (m / max(1, m - 1)) * float(np.sum(resid * resid)) / max(1e-12, (m * n_bar) ** 2)
    se_cluster = math.sqrt(max(0.0, var_cluster))
    t_cluster = round(mu_hat / se_cluster, 3) if se_cluster > 1e-12 else 0.0

    # Equal-weight block mean t-stat (each calendar month = 1 observation)
    ew_sd = float(np.std(block_means, ddof=1))
    t_ew_block = round(float(np.mean(block_means)) / (ew_sd / math.sqrt(m)), 3) if ew_sd > 1e-12 else 0.0

    rng = np.random.default_rng(seed)
    boot = np.empty(n_boot, dtype=float)
    for b in range(n_boot):
        pick = rng.integers(0, m, size=m)
        denom = float(np.sum(block_lens[pick]))
        boot[b] = float(np.sum(block_sums[pick])) / denom if denom > 0 else 0.0
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return {
        "trade_weighted_mean_pct": round(mu_hat, 4),
        "block_equal_weighted_mean_pct": round(float(np.mean(block_means)), 4),
        "ci95_low_pct": round(float(lo), 4),
        "ci95_high_pct": round(float(hi), 4),
        "cluster_robust_t_stat": t_cluster,
        "monthly_block_ew_t_stat": t_ew_block,
        "sampling_unit": "NON_OVERLAPPING_CALENDAR_MONTH_BLOCKS",
    }


def audit_independent_episodes(
    *,
    dates: list[date],
    symbols: list[str],
    returns_pct: list[float],
    gap_days: int = 5,
) -> dict[str, Any]:
    """Full Phase 2.4 Item #2 independent-episode & effective-sample-size audit."""
    n = len(dates)
    if n == 0:
        return {
            "raw_trades": 0,
            "unique_instruments": 0,
            "unique_trading_dates": 0,
            "gap_episode_count": 0,
            "calendar_month_blocks": 0,
            "confidence_grade": "NO_DATA",
        }

    uniq_syms = len(set(symbols))
    uniq_dates = len(set(dates))

    # 1. Legacy gap_days=5 connected-component clustering (exposes weekday chaining on daily/intraday streams!)
    g_eps = _gap_episodes(dates, gap_days=gap_days)
    g_sizes = [len(ep) for ep in g_eps]
    g_neff = _kish_neff(g_sizes)

    # 2. Genuinely non-overlapping calendar-month blocks (recommended block unit for continuous strategies!)
    m_map = _calendar_month_blocks(dates)
    m_blocks = list(m_map.values())
    m_sizes = [len(b) for b in m_blocks]
    m_neff = _kish_neff(m_sizes)

    # Detect weekday chaining artifact
    date_span_days = (max(dates) - min(dates)).days
    chaining_detected = bool(date_span_days >= 180 and len(g_eps) <= 5 and len(m_blocks) >= 10)

    # Choose appropriate independent block unit for block-bootstrap CI:
    # - Sparse event strategies (gap episodes >= calendar months or not chained): use gap episodes if fewer than months, else months
    # - Continuous high-frequency strategies (chaining detected): use non-overlapping calendar-month blocks!
    if chaining_detected:
        chosen_blocks = m_blocks
        chosen_unit = "CALENDAR_MONTH_BLOCK (gap_days=5 chained consecutive weekdays)"
        chosen_neff = m_neff
        chosen_n_blocks = len(m_blocks)
    else:
        # Take the more conservative (smaller) independent count between gap-episodes and calendar months!
        if len(g_eps) <= len(m_blocks):
            chosen_blocks = g_eps
            chosen_unit = f"GAP_{gap_days}D_EPISODE"
            chosen_neff = g_neff
            chosen_n_blocks = len(g_eps)
        else:
            chosen_blocks = m_blocks
            chosen_unit = "CALENDAR_MONTH_BLOCK"
            chosen_neff = m_neff
            chosen_n_blocks = len(m_blocks)

    boot_stats = _block_bootstrap_mean_ci(returns_pct, chosen_blocks)

    # Confidence grading strictly based on independent blocks & Kish N_eff (NEVER raw trade count!)
    if chosen_n_blocks < 6 or chosen_neff < 6.0:
        conf_grade = "LOW_CONFIDENCE_FEW_INDEPENDENT_BLOCKS"
    elif chosen_n_blocks < 15 or chosen_neff < 15.0:
        conf_grade = "MODERATE_CONFIDENCE_LIMITED_BLOCKS"
    else:
        conf_grade = "ADEQUATE_INDEPENDENT_BLOCKS"

    return {
        "raw_trades": n,
        "unique_instruments": uniq_syms,
        "unique_trading_dates": uniq_dates,
        "date_range": f"{min(dates).isoformat()}..{max(dates).isoformat()}",
        "gap_5d_algorithm": {
            "episode_count": len(g_eps),
            "max_trades_per_episode": max(g_sizes),
            "kish_neff": g_neff,
            "length_distribution": _length_dist(g_sizes),
            "weekday_chaining_artifact_detected": chaining_detected,
        },
        "calendar_month_blocks": {
            "block_count": len(m_blocks),
            "max_trades_per_block": max(m_sizes),
            "kish_neff": m_neff,
            "length_distribution": _length_dist(m_sizes),
        },
        "active_bootstrap_unit": chosen_unit,
        "effective_independent_blocks": chosen_n_blocks,
        "effective_sample_size_kish_neff": chosen_neff,
        "block_bootstrap_ci": boot_stats,
        "confidence_grade": conf_grade,
    }
