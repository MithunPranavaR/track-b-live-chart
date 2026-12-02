"""Volume Participation, Relative Volume, Close Location & OBV Features (Phase 2 Section 13).

Rules:
- Prior 20D/60D volume baselines strictly EXCLUDE current session `t`.
- Zero or invalid baseline yields None + explicit status; NEVER divide by zero.
- `close_location = (close - low) / (high - low)` when `high > low`; None + NOT_APPLICABLE when `high == low`.
- ZERO candlestick-pattern names or labels.
- OBV convention: close[t] > close[t-1] => +vol; close[t] < close[t-1] => -vol; equal => unchanged.
"""
from __future__ import annotations

import statistics
from typing import Any

from app.market_features.contracts import FeatureStatus, VolumeBand


def compute_obv_series(closes: list[float], volumes: list[int]) -> list[int]:
    if not closes:
        return []
    obv = [0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            obv.append(obv[-1] + int(volumes[i]))
        elif closes[i] < closes[i - 1]:
            obv.append(obv[-1] - int(volumes[i]))
        else:
            obv.append(obv[-1])
    return obv


def classify_volume_band(ratio: float | None) -> str:
    if ratio is None:
        return VolumeBand.UNKNOWN.value
    if ratio >= 2.0:
        return VolumeBand.VERY_HIGH.value
    if ratio >= 1.5:
        return VolumeBand.HIGH.value
    if ratio >= 1.0:
        return VolumeBand.NORMAL.value
    return VolumeBand.LOW.value


def compute_volume_features(
    bars: list[dict[str, Any]],
    *,
    baseline_sessions: int = 20,
    long_context_sessions: int = 60,
) -> dict[str, Any]:
    """Calculate volume baselines (excluding t), ratios, close location, median turnover, and OBV."""
    n = len(bars)
    statuses: dict[str, str] = {}
    if n == 0:
        return {
            "today_volume": None,
            "prior_20d_vol_mean": None,
            "prior_20d_vol_median": None,
            "prior_60d_vol_mean": None,
            "prior_60d_vol_median": None,
            "volume_ratio_20d_mean": None,
            "volume_ratio_20d_median": None,
            "volume_band": VolumeBand.UNKNOWN.value,
            "median_traded_value_20d_inr": None,
            "close_location": None,
            "obv": None,
            "obv_slope_5d": None,
            "obv_slope_10d": None,
            "obv_direction_5d": None,
            "statuses": {"volume_ratio_20d_mean": FeatureStatus.SOURCE_MISSING.value},
        }

    closes = [float(b["close"]) for b in bars]
    volumes = [int(b["volume"]) for b in bars]
    turnovers = [
        float(b["turnover"]) if b.get("turnover") is not None else float(b.get("raw_close", b["close"])) * int(b["volume"])
        for b in bars
    ]

    cur = bars[-1]
    today_vol = volumes[-1]
    prior_vols = volumes[:-1]  # STRICTLY excludes session t!

    p20_mean: float | None = None
    p20_med: float | None = None
    r_mean: float | None = None
    r_med: float | None = None

    if len(prior_vols) >= baseline_sessions:
        w20 = prior_vols[-baseline_sessions:]
        p20_mean = round(sum(w20) / float(len(w20)), 4)
        p20_med = round(float(statistics.median(w20)), 4)
        if p20_mean > 0:
            r_mean = round(today_vol / p20_mean, 6)
            statuses["volume_ratio_20d_mean"] = FeatureStatus.AVAILABLE.value
        else:
            statuses["volume_ratio_20d_mean"] = FeatureStatus.INVALID_INPUT.value
        if p20_med > 0:
            r_med = round(today_vol / p20_med, 6)
            statuses["volume_ratio_20d_median"] = FeatureStatus.AVAILABLE.value
        else:
            statuses["volume_ratio_20d_median"] = FeatureStatus.INVALID_INPUT.value
    else:
        statuses["volume_ratio_20d_mean"] = FeatureStatus.INSUFFICIENT_HISTORY.value
        statuses["volume_ratio_20d_median"] = FeatureStatus.INSUFFICIENT_HISTORY.value

    p60_mean: float | None = None
    p60_med: float | None = None
    if len(prior_vols) >= long_context_sessions:
        w60 = prior_vols[-long_context_sessions:]
        p60_mean = round(sum(w60) / float(len(w60)), 4)
        p60_med = round(float(statistics.median(w60)), 4)
        statuses["prior_60d_vol_mean"] = FeatureStatus.AVAILABLE.value
    else:
        statuses["prior_60d_vol_mean"] = FeatureStatus.INSUFFICIENT_HISTORY.value

    # Prior 20 completed sessions median traded value (Phase 3 Section 4.2 uses prior 20 completed sessions!)
    prior_tvs = turnovers[:-1]
    if len(prior_tvs) >= baseline_sessions:
        med_tv_20d = round(float(statistics.median(prior_tvs[-baseline_sessions:])), 2)
        statuses["median_traded_value_20d_inr"] = FeatureStatus.AVAILABLE.value
    else:
        med_tv_20d = None
        statuses["median_traded_value_20d_inr"] = FeatureStatus.INSUFFICIENT_HISTORY.value

    # Close location in daily range: (close - low) / (high - low), null if high == low
    cur_h = float(cur["high"])
    cur_l = float(cur["low"])
    cur_c = float(cur["close"])
    rng = cur_h - cur_l
    if rng > 0:
        close_loc: float | None = round((cur_c - cur_l) / rng, 6)
        statuses["close_location"] = FeatureStatus.AVAILABLE.value
    else:
        close_loc = None
        statuses["close_location"] = FeatureStatus.NOT_APPLICABLE.value

    # OBV
    obv_s = compute_obv_series(closes, volumes)
    obv_now = obv_s[-1] if n >= 2 else None
    statuses["obv"] = FeatureStatus.AVAILABLE.value if obv_now is not None else FeatureStatus.INSUFFICIENT_HISTORY.value

    obv_slope_5d: float | None = None
    obv_dir_5d: str | None = None
    if len(obv_s) >= 6:
        delta5 = obv_s[-1] - obv_s[-6]
        obv_slope_5d = round(delta5 / 5.0, 4)
        if delta5 > 0:
            obv_dir_5d = "RISING"
        elif delta5 < 0:
            obv_dir_5d = "FALLING"
        else:
            obv_dir_5d = "FLAT"
        statuses["obv_direction_5d"] = FeatureStatus.AVAILABLE.value
    else:
        statuses["obv_direction_5d"] = FeatureStatus.INSUFFICIENT_HISTORY.value

    obv_slope_10d: float | None = None
    if len(obv_s) >= 11:
        obv_slope_10d = round((obv_s[-1] - obv_s[-11]) / 10.0, 4)

    return {
        "today_volume": today_vol,
        "prior_20d_vol_mean": p20_mean,
        "prior_20d_vol_median": p20_med,
        "prior_60d_vol_mean": p60_mean,
        "prior_60d_vol_median": p60_med,
        "volume_ratio_20d_mean": r_mean,
        "volume_ratio_20d_median": r_med,
        "volume_band": classify_volume_band(r_mean),
        "median_traded_value_20d_inr": med_tv_20d,
        "close_location": close_loc,
        "obv": obv_now,
        "obv_slope_5d": obv_slope_5d,
        "obv_slope_10d": obv_slope_10d,
        "obv_direction_5d": obv_dir_5d,
        "obv_init_method": "ZERO_INITIALIZED_FROM_AVAILABLE_HISTORY",
        "obv_history_sessions": n,
        "statuses": statuses,
    }
