"""Phase 3 Screening Configuration Loader, Subweight Validator & Scope Guard Enforcement (Section 20)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from app.services.nse_swing.config_loader import ALLOWED_INDICES

PHASE3_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "phase3_screening_config.yaml"

REQUIRED_FALSE_SCOPE_FLAGS: tuple[str, ...] = (
    "pullback_enabled",
    "mean_reversion_enabled",
    "gap_fill_enabled",
    "candlestick_pattern_strategies_enabled",
    "atr_analysis_enabled",
    "volatility_analysis_enabled",
    "volatility_contraction_enabled",
    "standalone_support_resistance_strategy_enabled",
    "india_vix_enabled",
    "live_order_execution_enabled",
)


class Phase3ScopeViolationError(ValueError):
    """Raised when Phase 3 YAML violates subweight sum = 100 or scope locks."""


@dataclass(frozen=True)
class Phase3Config:
    raw: dict[str, Any]
    version: str
    model_name: str
    config_hash: str
    universe: dict[str, Any]
    hard_gates: dict[str, Any]
    freshness: dict[str, Any]
    setup_filters: dict[str, Any]
    market_score: dict[str, Any]
    sector_peer_score: dict[str, Any]
    stock_relative_strength_score: dict[str, Any]
    trend_breakout_score: dict[str, Any]
    volume_delivery_score: dict[str, Any]
    liquidity_risk_score: dict[str, Any]
    catalyst_positioning_score: dict[str, Any]
    provisional_ranking: dict[str, Any]
    final_score_bands: dict[str, Any]
    candidate_policy: dict[str, Any]
    run_policy: dict[str, Any]
    strategy_extensions: dict[str, Any]
    strategy_scope: dict[str, Any]
    subweight_validation: dict[str, Any]


def compute_phase3_config_hash(raw: dict[str, Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_phase3_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate Phase 3 YAML: exact 10 indices, subweight sums == 100, scope guards, experimental flags OFF."""
    if not isinstance(raw, dict):
        raise Phase3ScopeViolationError("Phase 3 config must deserialize to a mapping.")

    univ = raw.get("universe") or {}
    idx_codes = list(univ.get("index_codes") or [])
    if set(idx_codes) != set(ALLOWED_INDICES) or len(idx_codes) != len(ALLOWED_INDICES):
        raise Phase3ScopeViolationError(f"Universe must contain exact 10 configured indices; got {idx_codes}.")
    if univ.get("allow_universe_expansion") is not False:
        raise Phase3ScopeViolationError("universe.allow_universe_expansion must be false.")
    if int(univ.get("breakout_52w_required_observations", 0)) < 253:
        raise Phase3ScopeViolationError("universe.breakout_52w_required_observations must be >= 253.")

    scope = raw.get("strategy_scope") or {}
    if scope.get("long_only") is not True:
        raise Phase3ScopeViolationError("strategy_scope.long_only must be true.")
    for flag in REQUIRED_FALSE_SCOPE_FLAGS:
        if scope.get(flag) is not False:
            raise Phase3ScopeViolationError(f"Forbidden Phase 3 capability enabled: strategy_scope.{flag}")

    ext = raw.get("strategy_extensions") or {}
    if ext.get("shared_core_breakout_score_accepts_experimental_signals") is not False:
        raise Phase3ScopeViolationError("Experimental signals must not contaminate the core breakout score.")
    for exp_name in ("gap_fill", "mean_reversion"):
        ex_cfg = ext.get(exp_name) or {}
        if ex_cfg.get("registered") is not True:
            raise Phase3ScopeViolationError(f"Experimental module '{exp_name}' must be registered in strategy_extensions.")
        if ex_cfg.get("signal_generation_enabled") is not False:
            raise Phase3ScopeViolationError(f"Experimental module '{exp_name}' signal_generation_enabled must be false.")

    liq = raw.get("liquidity_risk_score") or {}
    if liq.get("use_atr") is not False:
        raise Phase3ScopeViolationError("liquidity_risk_score.use_atr must be false.")

    prov = raw.get("provisional_ranking") or {}
    if prov.get("normalize_to_100") is not False:
        raise Phase3ScopeViolationError("provisional_ranking.normalize_to_100 must be false (never fake-scale 90 to 100).")

    # Exact category & subweight sum validation using Decimal!
    def _d(x: Any) -> Decimal:
        return Decimal(str(x))

    cat_checks: list[tuple[str, Decimal, dict[str, Decimal]]] = [
        (
            "market_score",
            _d(raw["market_score"]["max_points"]),
            {
                "nifty50_trend": _d(raw["market_score"]["nifty50_trend"]["max_points"]),
                "breadth": _d(raw["market_score"]["breadth"]["max_points"]),
                "cross_index_confirmation": _d(raw["market_score"]["cross_index_confirmation"]["max_points"]),
            },
        ),
        (
            "sector_peer_score",
            _d(raw["sector_peer_score"]["max_points"]),
            {
                "benchmark_excess_5d": _d(raw["sector_peer_score"]["benchmark_excess_5d"]["max_points"]),
                "benchmark_trend": _d(raw["sector_peer_score"]["benchmark_trend"]["max_points"]),
                "peer_participation": _d(raw["sector_peer_score"]["peer_participation"]["max_points"]),
            },
        ),
        (
            "stock_relative_strength_score",
            _d(raw["stock_relative_strength_score"]["max_points"]),
            {
                "excess_5d_vs_nifty": _d(raw["stock_relative_strength_score"]["excess_5d_vs_nifty"]["max_points"]),
                "excess_5d_vs_primary_benchmark": _d(raw["stock_relative_strength_score"]["excess_5d_vs_primary_benchmark"]["max_points"]),
                "momentum_consistency_3d_10d": _d(raw["stock_relative_strength_score"]["momentum_consistency_3d_10d"]["max_points"]),
            },
        ),
        (
            "trend_breakout_score",
            _d(raw["trend_breakout_score"]["max_points"]),
            {
                "breakout_quality": _d(raw["trend_breakout_score"]["breakout_quality"]["max_points"]),
                "close_acceptance": _d(raw["trend_breakout_score"]["close_acceptance"]["max_points"]),
                "ema20": _d(raw["trend_breakout_score"]["ema20"]["max_points"]),
                "ema50": _d(raw["trend_breakout_score"]["ema50"]["max_points"]),
                "higher_high_higher_low": _d(raw["trend_breakout_score"]["higher_high_higher_low"]["max_points"]),
            },
        ),
        (
            "volume_delivery_score",
            _d(raw["volume_delivery_score"]["max_points"]),
            {
                "breakout_relative_volume": _d(raw["volume_delivery_score"]["breakout_relative_volume"]["max_points"]),
                "delivery_vs_prior_median": _d(raw["volume_delivery_score"]["delivery_vs_prior_median"]["max_points"]),
                "obv": _d(raw["volume_delivery_score"]["obv"]["max_points"]),
            },
        ),
        (
            "liquidity_risk_score",
            _d(raw["liquidity_risk_score"]["max_points"]),
            {
                "median_traded_value_20d": _d(raw["liquidity_risk_score"]["median_traded_value_20d"]["max_points"]),
                "spread": _d(raw["liquidity_risk_score"]["spread"]["max_points"]),
                "preliminary_structural_stop_distance": _d(raw["liquidity_risk_score"]["preliminary_structural_stop_distance"]["max_points"]),
                "preliminary_reward_risk": _d(raw["liquidity_risk_score"]["preliminary_reward_risk"]["max_points"]),
            },
        ),
        (
            "catalyst_positioning_score",
            _d(raw["catalyst_positioning_score"]["max_points"]),
            {
                k: _d(v["max_points"])
                for k, v in raw["catalyst_positioning_score"]["components"].items()
            },
        ),
    ]

    summary: dict[str, Any] = {"categories": {}}
    grand_total = Decimal("0")
    for cat_name, cat_max, subs in cat_checks:
        sub_sum = sum(subs.values(), Decimal("0"))
        if sub_sum != cat_max:
            raise Phase3ScopeViolationError(
                f"Subweights for {cat_name} sum to {sub_sum}, expected {cat_max}."
            )
        grand_total += cat_max
        summary["categories"][cat_name] = {
            "max_points": int(cat_max),
            "subweights": {k: int(v) for k, v in subs.items()},
            "subweight_sum": int(sub_sum),
            "valid": True,
        }

    if grand_total != Decimal("100"):
        raise Phase3ScopeViolationError(f"Category weights must sum to exactly 100; got {grand_total}.")

    summary["total_points"] = int(grand_total)
    summary["phase3_provisional_points_available"] = int(grand_total - _d(raw["catalyst_positioning_score"]["max_points"]))
    summary["valid"] = True
    return summary


_CACHED_P3_CFG: Phase3Config | None = None


def load_phase3_config(path: Path | None = None, *, force_reload: bool = False) -> Phase3Config:
    global _CACHED_P3_CFG
    if _CACHED_P3_CFG is not None and path is None and not force_reload:
        return _CACHED_P3_CFG
    target = path or PHASE3_CONFIG_PATH
    with target.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    sub_val = validate_phase3_config(raw)
    cfg = Phase3Config(
        raw=raw,
        version=str(raw["version"]),
        model_name=str(raw["model_name"]),
        config_hash=compute_phase3_config_hash(raw),
        universe=raw["universe"],
        hard_gates=raw["hard_gates"],
        freshness=raw["freshness"],
        setup_filters=raw["setup_filters"],
        market_score=raw["market_score"],
        sector_peer_score=raw["sector_peer_score"],
        stock_relative_strength_score=raw["stock_relative_strength_score"],
        trend_breakout_score=raw["trend_breakout_score"],
        volume_delivery_score=raw["volume_delivery_score"],
        liquidity_risk_score=raw["liquidity_risk_score"],
        catalyst_positioning_score=raw["catalyst_positioning_score"],
        provisional_ranking=raw["provisional_ranking"],
        final_score_bands=raw["final_score_bands"],
        candidate_policy=raw["candidate_policy"],
        run_policy=raw["run_policy"],
        strategy_extensions=raw["strategy_extensions"],
        strategy_scope=raw["strategy_scope"],
        subweight_validation=sub_val,
    )
    if path is None:
        _CACHED_P3_CFG = cfg
    return cfg
