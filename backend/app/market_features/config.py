"""Phase 2 Configuration Loader, Validator, Scope Guard Enforcement & SHA-256 Fingerprinting."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PHASE2_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "phase2_feature_config.yaml"

REQUIRED_FALSE_SCOPE_GUARDS: tuple[str, ...] = (
    "atr_enabled",
    "volatility_analysis_enabled",
    "candlestick_pattern_detection_enabled",
    "pullback_signals_enabled",
    "mean_reversion_signals_enabled",
    "gap_fill_signals_enabled",
    "standalone_support_resistance_signals_enabled",
    "scoring_enabled",
    "ranking_enabled",
    "eligibility_filtering_enabled",
    "trade_entry_enabled",
    "stop_target_enabled",
    "paper_trading_enabled",
    "live_order_execution_enabled",
)

EXPECTED_REGIME_PRECEDENCE: tuple[str, ...] = (
    "DATA_INCOMPLETE",
    "RISK_OFF",
    "STRONG_UPTREND",
    "BROAD_RECOVERY",
    "WEAK_MARKET",
    "SIDEWAYS_MIXED",
)


class Phase2ScopeViolationError(ValueError):
    """Raised when Phase 2 configuration violates scope guards or history contracts."""


@dataclass(frozen=True)
class Phase2Config:
    raw: dict[str, Any]
    version: str
    config_hash: str
    timezone: str
    required_sessions_for_252d: int
    preferred_sessions: int
    fail_252d_feature_if_short: bool
    batch_size: int
    max_workers: int
    feature_engine: dict[str, Any]
    features: dict[str, Any]
    market_breadth: dict[str, Any]
    market_regime: dict[str, Any]
    scope_guards: dict[str, Any]


def compute_phase2_config_hash(raw: dict[str, Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_phase2_config(raw: dict[str, Any]) -> None:
    if not isinstance(raw, dict):
        raise Phase2ScopeViolationError("Phase 2 config must deserialize to a mapping.")

    fe = raw.get("feature_engine") or {}
    features = raw.get("features") or {}
    breadth = raw.get("market_breadth") or {}
    regime = raw.get("market_regime") or {}
    guards = raw.get("scope_guards") or {}

    if not fe.get("version"):
        raise Phase2ScopeViolationError("feature_engine.version is required.")
    if fe.get("timezone") != "Asia/Kolkata":
        raise Phase2ScopeViolationError("feature_engine.timezone must be 'Asia/Kolkata'.")
    if fe.get("no_lookahead_enforced") is not True:
        raise Phase2ScopeViolationError("feature_engine.no_lookahead_enforced must be true.")

    hist = fe.get("history") or {}
    req_252 = int(hist.get("required_sessions_for_252d", 0))
    pref = int(hist.get("preferred_sessions", 0))
    if req_252 < 253:
        raise Phase2ScopeViolationError(
            f"History depth correction requires required_sessions_for_252d >= 253 (252 prior + t); got {req_252}."
        )
    if pref < req_252:
        raise Phase2ScopeViolationError(
            f"preferred_sessions ({pref}) must be >= required_sessions_for_252d ({req_252})."
        )
    if hist.get("fail_252d_feature_if_short") is not True:
        raise Phase2ScopeViolationError("fail_252d_feature_if_short must be true.")

    intraday = fe.get("intraday") or {}
    if intraday.get("no_entry_signal_generation") is not True:
        raise Phase2ScopeViolationError("Phase 2 intraday observations must have no_entry_signal_generation=true.")

    # Scope guards: ALL forbidden / later-phase flags must be explicitly false
    for flag in REQUIRED_FALSE_SCOPE_GUARDS:
        if guards.get(flag) is not False:
            raise Phase2ScopeViolationError(
                f"Phase 2 scope guard violation: scope_guards.{flag} must be explicitly false (got {guards.get(flag)!r})."
            )

    # Validate breakout / volume / delivery no-lookahead switches
    bk = features.get("breakout") or {}
    if bk.get("exclude_current_session_from_prior_high") is not True:
        raise Phase2ScopeViolationError("breakout.exclude_current_session_from_prior_high must be true.")
    vol = features.get("volume") or {}
    if vol.get("exclude_current_session_from_baseline") is not True:
        raise Phase2ScopeViolationError("volume.exclude_current_session_from_baseline must be true.")
    deliv = features.get("delivery") or {}
    if deliv.get("exclude_current_session_from_baseline") is not True:
        raise Phase2ScopeViolationError("delivery.exclude_current_session_from_baseline must be true.")
    bench = features.get("benchmark") or {}
    if bench.get("exclude_subject_stock") is not True:
        raise Phase2ScopeViolationError("benchmark.exclude_subject_stock must be true.")
    if int(bench.get("minimum_valid_peer_count", 0)) < 3:
        raise Phase2ScopeViolationError("benchmark.minimum_valid_peer_count must be >= 3.")

    if breadth.get("scope") != "DEDUPLICATED_SELECTED_INDEX_UNION":
        raise Phase2ScopeViolationError("market_breadth.scope must be DEDUPLICATED_SELECTED_INDEX_UNION.")

    prec = tuple(regime.get("precedence") or [])
    if prec != EXPECTED_REGIME_PRECEDENCE:
        raise Phase2ScopeViolationError(
            f"market_regime.precedence must be {EXPECTED_REGIME_PRECEDENCE}; got {prec}."
        )


_CACHED_P2_CFG: Phase2Config | None = None


def load_phase2_config(path: Path | None = None, *, force_reload: bool = False) -> Phase2Config:
    global _CACHED_P2_CFG
    if _CACHED_P2_CFG is not None and path is None and not force_reload:
        return _CACHED_P2_CFG
    target = path or PHASE2_CONFIG_PATH
    with target.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    validate_phase2_config(raw)
    fe = raw["feature_engine"]
    hist = fe["history"]
    calc = fe.get("calculation") or {}
    cfg = Phase2Config(
        raw=raw,
        version=str(fe["version"]),
        config_hash=compute_phase2_config_hash(raw),
        timezone=str(fe["timezone"]),
        required_sessions_for_252d=int(hist["required_sessions_for_252d"]),
        preferred_sessions=int(hist["preferred_sessions"]),
        fail_252d_feature_if_short=bool(hist["fail_252d_feature_if_short"]),
        batch_size=int(calc.get("batch_size", 100)),
        max_workers=int(calc.get("max_workers", 4)),
        feature_engine=fe,
        features=raw["features"],
        market_breadth=raw["market_breadth"],
        market_regime=raw["market_regime"],
        scope_guards=raw["scope_guards"],
    )
    if path is None:
        _CACHED_P2_CFG = cfg
    return cfg
