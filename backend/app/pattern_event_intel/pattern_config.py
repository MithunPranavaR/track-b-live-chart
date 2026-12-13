"""Centralized, zero-ATR, percent-based configuration for Chart Pattern Intelligence (P0–P4).

Hard policy invariants enforced here and across all detectors:
- Long-only cash-equity swing research (bearish patterns = risk warnings only, never short signals).
- ZERO ATR or volatility-based tolerances anywhere — all thresholds are pure price percentages.
- Candlesticks are strictly CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY.
- 100-point production scoring weights remain completely untouched.
"""
from __future__ import annotations

from dataclasses import dataclass

# Hard policy invariants
ATR_ENABLED: bool = False
PULLBACK_ENABLED: bool = False
LONG_ONLY: bool = True
TICK_SIZE_INR: float = 0.05

# =============================================================================
# P0: Pattern Lifecycle State Machine & Expiry Limits
# =============================================================================

ACTIVE_PATTERN_STATES: frozenset[str] = frozenset({"FORMING", "CONFIRMED"})
TERMINAL_PATTERN_STATES: frozenset[str] = frozenset({"TARGET_HIT", "FAILED", "EXPIRED"})
ALL_LIFECYCLE_STATES: frozenset[str] = ACTIVE_PATTERN_STATES | TERMINAL_PATTERN_STATES

# Max age in bars of the pattern's own timeframe since detection before auto-expiring
FORMING_MAX_AGE_BARS: dict[str, int] = {
    "15M": 25,
    "1H": 14,
    "1D": 15,
    "1W": 8,
    "1M": 6,
}

CONFIRMED_MAX_AGE_BARS: dict[str, int] = {
    "15M": 50,
    "1H": 35,
    "1D": 20,
    "1W": 12,
    "1M": 10,
}

# Approximate bars per NSE trading session (09:15–15:30 IST = 375 mins = 25 × 15m bars, 7 × 1h buckets)
BARS_PER_NSE_SESSION: dict[str, float] = {
    "15M": 25.0,
    "1H": 7.0,
    "1D": 1.0,
    "1W": 0.2,
    "1M": 1.0 / 21.0,
}

# Close-confirmation epsilon beyond trigger (0.1% to avoid single-tick noise)
CONFIRM_CLOSE_EPS: float = 0.001
# Strict close beyond invalidation level (0% epsilon — any close beyond invalidation fails)
INVALIDATION_CLOSE_EPS: float = 0.0

# =============================================================================
# P1: De-duplication & Net Read Weighting
# =============================================================================

PIVOT_CLUSTER_OVERLAP_MIN: float = 0.75

TIMEFRAME_PRIORITY: dict[str, int] = {
    "1M": 5,
    "1W": 4,
    "1D": 3,
    "1H": 2,
    "15M": 1,
}

# Specificity rank: named classical geometry beats generic trend/price structure
FAMILY_SPECIFICITY_RANK: dict[str, int] = {
    "reversal": 4,
    "continuation": 4,
    "harmonic": 3,
    "price_structure": 2,
    "candlestick": 1,
}

# Specific named structure patterns that beat generic HH/HL or LH/LL even within price_structure
GENERIC_STRUCTURE_IDS: frozenset[str] = frozenset({
    "higher_highs_higher_lows",
    "lower_highs_lower_lows",
    "higher_highs_and_higher_lows",
    "lower_highs_and_lower_lows",
    "inside_bar",
    "outside_bar",
    "compression_coil",
})

# =============================================================================
# P2: Statistical Learning Gate & Empirical-Bayes Shrinkage
# =============================================================================

MIN_OOS_N: int = 100
BH_FDR_Q: float = 0.10
SHRINKAGE_K: int = 30
MIN_HIT_RATE_DISPLAY_N: int = 30
BOOTSTRAP_RESAMPLES: int = 1000
BOOTSTRAP_SEED: int = 20261213

# Time-stop horizon in NSE trading sessions by timeframe for trade-level pattern evaluation
TIME_STOP_SESSIONS: dict[str, int] = {
    "15M": 0,   # End of entry session (same day)
    "1H": 2,    # 2 NSE sessions
    "1D": 5,    # 5 NSE sessions
    "1W": 10,   # 10 NSE sessions (2 weeks)
    "1M": 21,   # 21 NSE sessions (~1 month)
}

# =============================================================================
# P3: Percent-Based Zero-ATR Detector Geometry Thresholds
# =============================================================================

ZIGZAG_MIN_SWING_PCT: dict[str, float] = {
    "15M": 0.005,
    "1H": 0.010,
    "1D": 0.030,
    "1W": 0.060,
    "1M": 0.100,
}

MIN_PATTERN_HEIGHT_PCT: dict[str, float] = {
    "15M": 0.007,
    "1H": 0.015,
    "1D": 0.040,
    "1W": 0.080,
    "1M": 0.150,
}

MIN_DURATION_BARS: dict[str, int] = {
    "15M": 12,
    "1H": 10,
    "1D": 15,
    "1W": 8,
    "1M": 8,
}

MIN_BARS_REQUIRED: dict[str, int] = {
    "15M": 25,
    "1H": 25,
    "1D": 30,
    "1W": 16,
    "1M": 14,
}

MIN_BOUNDARY_TOUCHES: int = 2
FLAT_DRIFT_TO_HEIGHT_MAX: float = 0.25
SLOPED_DRIFT_TO_HEIGHT_MIN: float = 0.50

PRIOR_TREND_MIN_HEIGHT_MULT: float = 1.0
PRIOR_TREND_LOOKBACK_MULT: float = 2.0

INSIDE_OUTSIDE_MIN_RANGE_PCT: dict[str, float] = {
    "15M": 0.003,
    "1H": 0.006,
    "1D": 0.012,
    "1W": 0.025,
    "1M": 0.050,
}

# Height-relative pivot symmetry cap for Double/Triple Bottoms & Tops (prevents 3% mismatch on 0.7% 15M height)
SYMMETRY_MAX_TO_HEIGHT: float = 0.20
HS_SHOULDER_MAX_TO_HEIGHT: float = 0.25
HS_HEAD_MIN_TO_HEIGHT: float = 0.22

# Flagpole minimum impulse return (%) by timeframe & max consolidation width as fraction of pole
FLAG_POLE_MIN_PCT: dict[str, float] = {
    "15M": 0.024,
    "1H": 0.048,
    "1D": 0.100,
    "1W": 0.180,
    "1M": 0.250,
}
FLAG_MAX_CONS_TO_POLE: float = 0.45
FLAG_MAX_RETRACE: float = 0.38

# Parallel channels require >= 5 total touches across upper + lower rails (cannot trivially fit 2+2 random points)
CHANNEL_MIN_TOTAL_TOUCHES: int = 5
CHANNEL_MAX_RESIDUAL_TO_HEIGHT: float = 0.15

HARMONIC_FIB_TOL: float = 0.03

# P3 false-positive benchmark guardrails
GBM_RANDOM_WALKS: int = 1000
GBM_BARS_PER_WALK: int = 500
GBM_FP_FLAG_PER_1000_BARS: float = 10.0

# P4: Chart & Seam Audit Constants
MIN_OVERLAY_WIDTH_PX: float = 40.0
UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT: float = 0.50

# Monthly (1M) timeframe eligible chart-pattern source IDs (chart-pattern family only)
MONTHLY_ELIGIBLE_SIDS: frozenset[int] = frozenset({
    1, 2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14,
    21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 33, 34, 35, 36, 37,
})


@dataclass(frozen=True)
class LifecycleLimits:
    forming_max_age: int
    confirmed_max_age: int
    bars_per_session: float


def get_lifecycle_limits(timeframe: str) -> LifecycleLimits:
    tf = timeframe.upper()
    return LifecycleLimits(
        forming_max_age=FORMING_MAX_AGE_BARS.get(tf, 15),
        confirmed_max_age=CONFIRMED_MAX_AGE_BARS.get(tf, 20),
        bars_per_session=BARS_PER_NSE_SESSION.get(tf, 1.0),
    )
