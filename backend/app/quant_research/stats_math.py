"""Zero-dependency institutional econometric helpers for cross-sectional stock-day decile testing.

Includes:
- Newey-West (1987) Bartlett-kernel HAC standard errors & t-statistics for overlapping h-day returns
- Exact average-rank Spearman Rank IC (tie-safe)
- Benjamini-Hochberg step-up FDR q-values
- Bailey & López de Prado (2014) Deflated Sharpe Ratio (DSR) probability
- Exact deterministic cross-sectional decile assignment
"""
from __future__ import annotations

import math
from typing import Any


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def normal_two_sided_p(z: float) -> float:
    return min(1.0, max(0.0, math.erfc(abs(z) / math.sqrt(2.0))))


def inverse_normal_cdf(p: float) -> float:
    """Acklam's rational approximation for standard normal quantile (accurate to <1.15e-9)."""
    if p <= 0.0:
        return -8.0
    if p >= 1.0:
        return 8.0
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    )


def newey_west_mean_tstat(series: list[float], max_lag: int = 5) -> dict[str, float | None]:
    """Compute Fama-MacBeth time-series mean, Newey-West HAC standard error, t-stat, p-value & 95% CI.

    Crucial for overlapping h-day stock returns: daily cross-sectional mean spreads eliminate
    same-day cross-sectional correlation, while Bartlett-weighted HAC lags up to `max_lag`
    correct for serial autocorrelation induced by overlapping 3D/5D horizons.
    """
    n = len(series)
    if n < 5:
        return {
            "n": n,
            "mean": round(sum(series) / n, 4) if n > 0 else None,
            "std": None,
            "nw_se": None,
            "t_stat": None,
            "p_value": None,
            "ci_low": None,
            "ci_high": None,
            "skew": 0.0,
            "kurtosis": 3.0,
        }
    mu = sum(series) / float(n)
    diffs = [x - mu for x in series]
    gamma0 = sum(d * d for d in diffs) / float(n)
    eff_lag = min(max(0, max_lag), n - 2)
    long_run_var = gamma0
    for lag in range(1, eff_lag + 1):
        w = 1.0 - (lag / float(eff_lag + 1))
        cov_l = sum(diffs[t] * diffs[t - lag] for t in range(lag, n)) / float(n)
        long_run_var += 2.0 * w * cov_l

    # Guard against numerical edge where variance <= 0
    sample_var = sum(d * d for d in diffs) / float(max(1, n - 1))
    if long_run_var <= 1e-12:
        long_run_var = max(sample_var, 1e-12)

    nw_se = math.sqrt(long_run_var / float(n))
    t_stat = mu / nw_se if nw_se > 0 else 0.0
    p_val = normal_two_sided_p(t_stat)
    ci_lo = mu - 1.96 * nw_se
    ci_hi = mu + 1.96 * nw_se

    std = math.sqrt(max(sample_var, 1e-12))
    m3 = sum((d / std) ** 3 for d in diffs) / float(n) if std > 1e-9 else 0.0
    m4 = sum((d / std) ** 4 for d in diffs) / float(n) if std > 1e-9 else 3.0
    return {
        "n": n,
        "mean": round(mu, 4),
        "std": round(std, 4),
        "nw_se": round(nw_se, 4),
        "t_stat": round(t_stat, 3),
        "p_value": round(p_val, 6),
        "ci_low": round(ci_lo, 4),
        "ci_high": round(ci_hi, 4),
        "skew": round(m3, 4),
        "kurtosis": round(m4, 4),
    }


def _average_ranks(vals: list[float]) -> list[float]:
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg_r = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_r
        i = j + 1
    return ranks


def spearman_rank_ic(xs: list[float], ys: list[float]) -> float | None:
    """Exact tie-safe Spearman rank correlation."""
    n = len(xs)
    if n < 10 or len(ys) != n:
        return None
    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    mx = sum(rx) / float(n)
    my = sum(ry) / float(n)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    dy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if dx <= 1e-12 or dy <= 1e-12:
        return None
    return num / (dx * dy)


def benjamini_hochberg_fdr(items: list[tuple[str, float | None]]) -> dict[str, float | None]:
    """Step-up Benjamini-Hochberg FDR q-values across all valid hypotheses."""
    valid = [(k, float(p)) for k, p in items if p is not None]
    out: dict[str, float | None] = {k: None for k, _ in items}
    m = len(valid)
    if m == 0:
        return out
    valid.sort(key=lambda x: x[1])
    q_vals = [0.0] * m
    running_min = 1.0
    for idx in range(m - 1, -1, -1):
        rank = idx + 1
        raw_q = (valid[idx][1] * m) / float(rank)
        running_min = min(running_min, raw_q)
        q_vals[idx] = min(1.0, max(0.0, running_min))
    for (k, _), q in zip(valid, q_vals):
        out[k] = round(q, 6)
    return out


def deflated_sharpe_ratio_prob(
    *,
    sr_non_annual: float,
    n_obs: int,
    skew: float,
    kurtosis: float,
    n_trials: int,
) -> float | None:
    """Bailey & López de Prado (2014) Deflated Sharpe Ratio (DSR = PSR(SR*)).

    Estimates the probability that the observed Sharpe ratio exceeds the expected maximum
    Sharpe ratio under the null across `n_trials` independent hypothesis tests.
    """
    if n_obs < 10 or n_trials < 1:
        return None
    euler_gamma = 0.5772156649
    if n_trials == 1:
        sr_star = 0.0
    else:
        z1 = inverse_normal_cdf(1.0 - 1.0 / float(n_trials))
        z2 = inverse_normal_cdf(1.0 - 1.0 / (float(n_trials) * math.e))
        # Expected maximum standard-normal SR scaling by 1/sqrt(n_obs) per-period units
        sr_var_cross = 1.0 / float(max(1, n_obs - 1))
        sr_star = math.sqrt(sr_var_cross) * ((1.0 - euler_gamma) * z1 + euler_gamma * z2)

    denom_sq = 1.0 - skew * sr_non_annual + ((kurtosis - 1.0) / 4.0) * (sr_non_annual ** 2)
    if denom_sq <= 1e-9:
        denom_sq = 1.0
    z_dsr = ((sr_non_annual - sr_star) * math.sqrt(float(n_obs - 1))) / math.sqrt(denom_sq)
    return round(normal_cdf(z_dsr), 4)


def assign_cross_sectional_deciles(values_by_sym: dict[str, float]) -> dict[str, int]:
    """Assign deterministic 1..10 decile buckets (D1=lowest, D10=highest) across valid symbols."""
    n = len(values_by_sym)
    if n < 10:
        return {}
    ordered = sorted(values_by_sym.items(), key=lambda kv: (kv[1], kv[0]))
    out: dict[str, int] = {}
    for idx, (sym, _) in enumerate(ordered):
        dec = min(10, int((idx * 10) // n) + 1)
        out[sym] = dec
    return out
