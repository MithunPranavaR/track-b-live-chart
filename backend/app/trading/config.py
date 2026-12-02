"""Phase 5 Trade Planning & Paper-Trading Configuration Loader & Scope Guard Validator (Section 0.2 & 17)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

PHASE5_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "phase5_trade_config.yaml"


class Phase5ScopeViolationError(ValueError):
    """Raised when Phase 5 configuration violates paper-only, long-only, or excluded-strategy guards."""


@dataclass(frozen=True)
class Phase5Config:
    raw: dict[str, Any]
    version: str
    strategy_id: str
    config_hash: str
    timezone: str
    upstream: dict[str, Any]
    session: dict[str, Any]
    entry: dict[str, Any]
    stop: dict[str, Any]
    targets: dict[str, Any]
    capital_and_risk: dict[str, Any]
    portfolio: dict[str, Any]
    cost_model: dict[str, Any]
    trade_management: dict[str, Any]
    operations: dict[str, Any]
    scope: dict[str, Any]


def compute_phase5_config_hash(raw: dict[str, Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_phase5_config(raw: dict[str, Any]) -> None:
    """Strictly validate all Phase 5 paper-only, no-ATR, long-only, and risk-boundary invariants."""
    if not isinstance(raw, dict):
        raise Phase5ScopeViolationError("Phase 5 config must be a YAML mapping.")

    if raw.get("live_order_execution_enabled") is not False:
        raise Phase5ScopeViolationError("live_order_execution_enabled MUST be false in Phase 5.")
    if raw.get("broker_order_api_enabled") is not False:
        raise Phase5ScopeViolationError("broker_order_api_enabled MUST be false in Phase 5.")
    if raw.get("paper_trading_enabled") is not True:
        raise Phase5ScopeViolationError("paper_trading_enabled must be true.")
    if raw.get("market") != "NSE_CASH":
        raise Phase5ScopeViolationError("market must be locked to NSE_CASH.")
    if raw.get("direction") != "LONG_ONLY":
        raise Phase5ScopeViolationError("direction must be locked to LONG_ONLY.")

    univ = raw.get("universe") or {}
    if univ.get("allow_universe_expansion") is not False:
        raise Phase5ScopeViolationError("universe.allow_universe_expansion must be false.")

    stop = raw.get("stop") or {}
    if stop.get("atr_enabled") is not False:
        raise Phase5ScopeViolationError("stop.atr_enabled MUST be false (ATR is prohibited).")
    if stop.get("widen_stop_enabled") is not False:
        raise Phase5ScopeViolationError("stop.widen_stop_enabled MUST be false.")
    min_sd = Decimal(str(stop.get("minimum_stop_distance_pct", 0)))
    max_sd = Decimal(str(stop.get("maximum_stop_distance_pct", 0)))
    if min_sd <= Decimal("0") or max_sd <= min_sd or max_sd > Decimal("2.50"):
        raise Phase5ScopeViolationError(f"Invalid structural stop distance bounds: [{min_sd}%, {max_sd}%].")

    cr = raw.get("capital_and_risk") or {}
    for forbidden_flag in ("averaging_down_enabled", "leverage_enabled", "short_selling_enabled", "derivatives_trading_enabled"):
        if cr.get(forbidden_flag) is not False:
            raise Phase5ScopeViolationError(f"capital_and_risk.{forbidden_flag} MUST be false.")
    risk_pct = Decimal(str(cr.get("risk_per_trade_pct", 0)))
    hard_risk = Decimal(str(cr.get("hard_max_risk_per_trade_pct", 0)))
    open_risk = Decimal(str(cr.get("max_open_portfolio_risk_pct", 0)))
    if hard_risk > Decimal("0.50") or risk_pct > hard_risk or risk_pct <= Decimal("0"):
        raise Phase5ScopeViolationError(f"Invalid per-trade risk limits: risk={risk_pct}%, hard_max={hard_risk}%.")
    if open_risk > Decimal("1.00") or open_risk <= Decimal("0"):
        raise Phase5ScopeViolationError(f"Invalid max_open_portfolio_risk_pct: {open_risk}%.")
    dep = Decimal(str(cr.get("max_capital_deployed_pct", 0)))
    res = Decimal(str(cr.get("minimum_cash_reserve_pct", 0)))
    if dep + res != Decimal("100"):
        raise Phase5ScopeViolationError(f"max_capital_deployed_pct ({dep}) + minimum_cash_reserve_pct ({res}) must equal 100.")
    if int(cr.get("max_holding_sessions", 0)) != 5:
        raise Phase5ScopeViolationError("max_holding_sessions must be 5 completed NSE trading sessions.")

    ops = raw.get("operations") or {}
    if ops.get("database_down_blocks_new_fills") is not True or ops.get("in_memory_fallback_for_positions") is not False:
        raise Phase5ScopeViolationError("DB-unavailable must strictly block new fills with zero in-memory fallback.")

    cm = raw.get("cost_model") or {}
    if cm.get("arithmetic") != "DECIMAL" or cm.get("effective_dated_schedules_required") is not True or cm.get("do_not_hardcode_statutory_rates") is not True:
        raise Phase5ScopeViolationError("Cost model must enforce DECIMAL arithmetic and effective-dated schedules without hardcoded statutory rates.")

    scope = raw.get("scope") or {}
    for must_be_false in (
        "pullback_strategy_enabled",
        "retest_entry_enabled",
        "atr_enabled",
        "volatility_analysis_enabled",
        "candlestick_pattern_signals_enabled",
        "standalone_support_resistance_strategy_enabled",
        "gap_fill_strategy_enabled",
        "mean_reversion_strategy_enabled",
        "live_order_execution_enabled",
    ):
        if scope.get(must_be_false) is not False:
            raise Phase5ScopeViolationError(f"scope.{must_be_false} MUST be false.")


_CACHED_P5_CONFIG: Phase5Config | None = None


def load_phase5_config(config_path: Path | None = None, *, force_reload: bool = False) -> Phase5Config:
    global _CACHED_P5_CONFIG
    if _CACHED_P5_CONFIG is not None and config_path is None and not force_reload:
        return _CACHED_P5_CONFIG

    path = config_path or PHASE5_CONFIG_PATH
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_phase5_config(raw)
    cfg = Phase5Config(
        raw=raw,
        version=str(raw.get("version", "5.0.0")),
        strategy_id=str(raw.get("strategy_id", "nse_index_union_breakout_momentum")),
        config_hash=compute_phase5_config_hash(raw),
        timezone=str(raw.get("timezone", "Asia/Kolkata")),
        upstream=dict(raw.get("upstream") or {}),
        session=dict(raw.get("session") or {}),
        entry=dict(raw.get("entry") or {}),
        stop=dict(raw.get("stop") or {}),
        targets=dict(raw.get("targets") or {}),
        capital_and_risk=dict(raw.get("capital_and_risk") or {}),
        portfolio=dict(raw.get("portfolio") or {}),
        cost_model=dict(raw.get("cost_model") or {}),
        trade_management=dict(raw.get("trade_management") or {}),
        operations=dict(raw.get("operations") or {}),
        scope=dict(raw.get("scope") or {}),
    )
    if config_path is None:
        _CACHED_P5_CONFIG = cfg
    return cfg
