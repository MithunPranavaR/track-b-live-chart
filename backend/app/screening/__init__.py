"""Phase 3 — Eligibility Screening, 100-Point Ranking & Explainable Decisions.

Consumes versioned Phase 1 & Phase 2 snapshots (never recalculating Phase 2 features independently).
Enforces hard eligibility gates before scoring, evaluates all 12 bullish setup filters,
computes exact Decimal fixed-weight scores (provisional /90 before Phase 4 clearance,
never falsely normalized to /100), classifies canonical outcomes, ranks only comparable
cohorts with deterministic 6-level tie-breakers, and persists a complete scan ledger
for every unique constituent of the ten configured Nifty indices.
"""
from app.screening.config import Phase3Config, Phase3ScopeViolationError, load_phase3_config
from app.screening.contracts import (
    REASON_CATALOG,
    STRATEGY_EXTENSIONS_REGISTRY,
    ComponentStatus,
    FilterStatus,
    OutcomeStatus,
    ReasonSeverity,
    ScoreBand,
    ScoreStatus,
)

__all__ = [
    "ComponentStatus",
    "FilterStatus",
    "OutcomeStatus",
    "Phase3Config",
    "Phase3ScopeViolationError",
    "REASON_CATALOG",
    "ReasonSeverity",
    "STRATEGY_EXTENSIONS_REGISTRY",
    "ScoreBand",
    "ScoreStatus",
    "load_phase3_config",
]
