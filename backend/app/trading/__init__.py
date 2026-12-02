"""Phase 5: Entry Confirmation, Structural Risk, Portfolio Allocation & Paper-Trading Engine.

STRICT SAFETY INVARIANT:
- NSE cash equities only, long-only, maximum 5 completed trading sessions.
- PAPER TRADING SIMULATION ONLY (`live_order_execution_enabled = False`, `broker_order_api_enabled = False`).
- ZERO live broker order submission, modification, cancellation, or fund/holding mutation paths.
"""
from __future__ import annotations

from app.trading.config import Phase5Config, Phase5ScopeViolationError, load_phase5_config

__all__ = [
    "Phase5Config",
    "Phase5ScopeViolationError",
    "load_phase5_config",
]
