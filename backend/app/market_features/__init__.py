"""Phase 2 — Market Intelligence & Deterministic Stock Feature Engine.

Read-only analytical feature computation over Phase 1 normalized NSE data.
Produces versioned, immutable, zero-lookahead snapshots for all ten configured
Nifty indices and every stock in their deduplicated union.

Scope lock: NO eligibility filtering, NO 100-point scoring, NO candidate ranking,
NO trade plans, NO ATR, NO candlestick pattern detection, NO live orders.
"""
from app.market_features.config import Phase2Config, Phase2ScopeViolationError, load_phase2_config
from app.market_features.contracts import (
    BenchmarkType,
    BreakoutState,
    BreakoutType,
    DeliveryState,
    FeatureRunStatus,
    FeatureRunType,
    FeatureStatus,
    IntradayStatus,
    MarketRegime,
    PriceBasis,
    PriceStructureState,
    StockOutcomeStatus,
    VolumeBand,
    VwapMethod,
)

__all__ = [
    "BenchmarkType",
    "BreakoutState",
    "BreakoutType",
    "DeliveryState",
    "FeatureRunStatus",
    "FeatureRunType",
    "FeatureStatus",
    "IntradayStatus",
    "MarketRegime",
    "Phase2Config",
    "Phase2ScopeViolationError",
    "PriceBasis",
    "PriceStructureState",
    "StockOutcomeStatus",
    "VolumeBand",
    "VwapMethod",
    "load_phase2_config",
]
