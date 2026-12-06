"""Quantitative Research Laboratory — Stock-Day Factor Decile Studies, Pre-Registered
Hypothesis Registry, Regime Gate Analysis, Cost-Drag Diagnostics & Frozen Forward-Only Holdout.

STRICT ISOLATION GUARANTEES:
- Read-only with respect to production strategy rules and 100-point scoring weights (NEVER mutates production weights).
- Research-only tests of policy-locked factors (pullback, ATR, weekly mean-reversion) live strictly
  inside this research module and NEVER leak into live screening or paper trade plan generation.
- Every pre-registered hypothesis (including failures) is permanently recorded in `quant_hypothesis_registry`.
- Historical data <= 2026-12-04 is transparently labelled `DISCOVERY_BURNED_HOLDOUT`;
  only signals logged BEFORE their outcomes occur (`quant_forward_paper_log`) qualify as clean forward holdout.
"""
from __future__ import annotations

from datetime import date

QUANT_RESEARCH_VERSION = "1.0.0"
FROZEN_FORWARD_HOLDOUT_START = date(2026, 12, 5)
BURNED_HISTORICAL_CUTOFF = date(2026, 12, 4)

__all__ = [
    "QUANT_RESEARCH_VERSION",
    "FROZEN_FORWARD_HOLDOUT_START",
    "BURNED_HISTORICAL_CUTOFF",
]
