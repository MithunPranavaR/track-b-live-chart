"""Configuration loader, scope-lock validator, and deterministic config fingerprinting."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "nse_swing_strategy_config.yaml"
INDEX_CATALOG_PATH = Path(__file__).resolve().parents[3] / "config" / "nifty_index_catalog.yaml"

ALLOWED_INDICES: tuple[str, ...] = (
    "NIFTY_50",
    "NIFTY_BANK",
    "NIFTY_FINANCIAL_SERVICES",
    "NIFTY_NEXT_50",
    "NIFTY_MIDCAP_150",
    "NIFTY_SMALLCAP_250",
    "NIFTY_IT",
    "NIFTY_AUTO",
    "NIFTY_PHARMA",
    "NIFTY_METAL",
)

INDEX_METADATA: dict[str, dict[str, Any]] = {
    "NIFTY_50": {
        "display_name": "Nifty 50",
        "index_kind": "BROAD_MARKET",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
        "master_match_names": ("NIFTY 50", "NIFTY50", "NIFTY"),
    },
    "NIFTY_BANK": {
        "display_name": "Nifty Bank",
        "index_kind": "SECTOR",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftybanklist.csv",
        "master_match_names": ("NIFTY BANK", "BANKNIFTY"),
    },
    "NIFTY_FINANCIAL_SERVICES": {
        "display_name": "Nifty Financial Services",
        "index_kind": "SECTOR",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftyfinancelist.csv",
        "master_match_names": ("NIFTY FIN SERVICE", "NIFTY FINANCIAL SERVICES", "FINNIFTY"),
    },
    "NIFTY_NEXT_50": {
        "display_name": "Nifty Next 50",
        "index_kind": "BROAD_MARKET",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftynext50list.csv",
        "master_match_names": ("NIFTY NEXT 50", "NIFTYNXT50"),
    },
    "NIFTY_MIDCAP_150": {
        "display_name": "Nifty Midcap 150",
        "index_kind": "BROAD_MARKET",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftymidcap150list.csv",
        "master_match_names": ("NIFTY MIDCAP 150", "NIFTYMIDCAP150"),
    },
    "NIFTY_SMALLCAP_250": {
        "display_name": "Nifty Smallcap 250",
        "index_kind": "BROAD_MARKET",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftysmallcap250list.csv",
        "master_match_names": ("NIFTY SMLCAP 250", "NIFTY SMALLCAP 250", "NIFTYSMLCAP250"),
    },
    "NIFTY_IT": {
        "display_name": "Nifty IT",
        "index_kind": "SECTOR",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftyitlist.csv",
        "master_match_names": ("NIFTY IT", "NIFTYIT"),
    },
    "NIFTY_AUTO": {
        "display_name": "Nifty Auto",
        "index_kind": "SECTOR",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftyautolist.csv",
        "master_match_names": ("NIFTY AUTO", "NIFTYAUTO"),
    },
    "NIFTY_PHARMA": {
        "display_name": "Nifty Pharma",
        "index_kind": "SECTOR",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftypharmalist.csv",
        "master_match_names": ("NIFTY PHARMA", "NIFTYPHARMA"),
    },
    "NIFTY_METAL": {
        "display_name": "Nifty Metal",
        "index_kind": "SECTOR",
        "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_niftymetallist.csv",
        "master_match_names": ("NIFTY METAL", "NIFTYMETAL"),
    },
}

SECTOR_INDEX_CODES: frozenset[str] = frozenset(
    k for k, v in INDEX_METADATA.items() if v["index_kind"] == "SECTOR"
)
BROAD_INDEX_CODES: frozenset[str] = frozenset(
    k for k, v in INDEX_METADATA.items() if v["index_kind"] == "BROAD_MARKET"
)


class ScopeContractViolationError(ValueError):
    """Raised when configuration violates non-negotiable v1 product safety or scope locks."""


@dataclass(frozen=True)
class LoadedSwingConfig:
    raw: dict[str, Any]
    config_hash: str
    strategy_id: str
    strategy_version: str
    indices: tuple[str, ...]
    scoring_weights: dict[str, int]


def validate_config_dict(raw: dict[str, Any]) -> None:
    """Enforce non-negotiable contract invariants on loaded configuration."""
    strategy = raw.get("strategy") or {}
    universe = raw.get("universe") or {}
    market = raw.get("market") or {}
    filters = raw.get("filters") or {}
    scoring = raw.get("scoring") or {}
    risk = raw.get("risk") or {}

    if strategy.get("direction") != "long_only":
        raise ScopeContractViolationError("Strategy direction must remain 'long_only' in v1.")
    if strategy.get("live_order_execution_enabled") is True or risk.get("live_orders_enabled") is True:
        raise ScopeContractViolationError("Live order execution is strictly forbidden in v1.")

    # Universe boundary lock: exact 10 indices, no India VIX
    cfg_indices = list(universe.get("indices") or [])
    if set(cfg_indices) != set(ALLOWED_INDICES) or len(cfg_indices) != len(ALLOWED_INDICES):
        raise ScopeContractViolationError(
            f"Universe must contain exactly the 10 configured indices; got {cfg_indices}"
        )
    if universe.get("india_vix_enabled") is True or market.get("india_vix_enabled") is True:
        raise ScopeContractViolationError("India VIX is excluded from the v1 dataset and score.")

    # Explicitly forbidden methods in v1
    forbidden_flags = (
        ("filters.atr_enabled", filters.get("atr_enabled")),
        ("risk.atr_based_stop_enabled", risk.get("atr_based_stop_enabled")),
        ("filters.candlestick_pattern_signals_enabled", filters.get("candlestick_pattern_signals_enabled")),
        ("filters.pullback_signals_enabled", filters.get("pullback_signals_enabled")),
        ("filters.volatility_contraction_signals_enabled", filters.get("volatility_contraction_signals_enabled")),
        ("filters.standalone_support_resistance_signals_enabled", filters.get("standalone_support_resistance_signals_enabled")),
        ("risk.averaging_down_enabled", risk.get("averaging_down_enabled")),
        ("risk.widen_stop_enabled", risk.get("widen_stop_enabled")),
    )
    for key, val in forbidden_flags:
        if val is True:
            raise ScopeContractViolationError(f"Forbidden v1 capability enabled: {key}")

    # Fixed 100-point scoring weights
    weight_keys = (
        "market_condition",
        "sector_peer_strength",
        "individual_relative_strength",
        "trend_breakout_setup",
        "volume_delivery",
        "liquidity_risk",
        "catalyst_positioning",
    )
    total = sum(int(scoring.get(k, 0)) for k in weight_keys)
    if total != 100 or int(scoring.get("total_points", 0)) != 100:
        raise ScopeContractViolationError(f"Scoring weights must sum to exactly 100; got {total}")

    # Risk bounds
    risk_pct = float(risk.get("risk_per_trade_pct", 0.35))
    hard_max = float(risk.get("hard_max_risk_per_trade_pct", 0.50))
    if risk_pct <= 0 or risk_pct > hard_max or hard_max > 0.50:
        raise ScopeContractViolationError(
            f"Invalid risk_per_trade_pct={risk_pct} / hard_max={hard_max} (max allowed 0.50%)."
        )
    if float(risk.get("minimum_realistic_reward_r", 1.5)) < 1.5:
        raise ScopeContractViolationError("minimum_realistic_reward_r must be >= 1.5R.")


def compute_config_hash(raw: dict[str, Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:16]


_CACHED_CONFIG: LoadedSwingConfig | None = None


def load_swing_config(path: Path | None = None, *, force_reload: bool = False) -> LoadedSwingConfig:
    global _CACHED_CONFIG
    if _CACHED_CONFIG is not None and path is None and not force_reload:
        return _CACHED_CONFIG
    target = path or CONFIG_PATH
    with target.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ScopeContractViolationError("Strategy YAML must deserialize to a mapping.")
    validate_config_dict(raw)
    scoring = raw["scoring"]
    weights = {
        "market_condition": int(scoring["market_condition"]),
        "sector_peer_strength": int(scoring["sector_peer_strength"]),
        "individual_relative_strength": int(scoring["individual_relative_strength"]),
        "trend_breakout_setup": int(scoring["trend_breakout_setup"]),
        "volume_delivery": int(scoring["volume_delivery"]),
        "liquidity_risk": int(scoring["liquidity_risk"]),
        "catalyst_positioning": int(scoring["catalyst_positioning"]),
    }
    loaded = LoadedSwingConfig(
        raw=raw,
        config_hash=compute_config_hash(raw),
        strategy_id=str(raw["strategy"]["id"]),
        strategy_version=str(raw["strategy"]["version"]),
        indices=tuple(raw["universe"]["indices"]),
        scoring_weights=weights,
    )
    if path is None:
        _CACHED_CONFIG = loaded
    return loaded


_CACHED_INDEX_CATALOG: dict[str, dict[str, Any]] | None = None


def load_index_catalog(*, force_reload: bool = False) -> dict[str, dict[str, Any]]:
    """Load the official 40+ NSE Nifty Index catalog (always guaranteed to include the 10 core indices)."""
    global _CACHED_INDEX_CATALOG
    if _CACHED_INDEX_CATALOG is not None and not force_reload:
        return _CACHED_INDEX_CATALOG

    merged: dict[str, dict[str, Any]] = {}
    for code, meta in INDEX_METADATA.items():
        merged[code] = {
            **meta,
            "code": code,
            "is_core": True,
            "is_benchmark_locked": code == "NIFTY_50",
            "industry_aliases": (),
            "description": meta["display_name"],
        }

    if INDEX_CATALOG_PATH.exists():
        with INDEX_CATALOG_PATH.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        entries = raw.get("indices") or {}
        if isinstance(entries, dict):
            for raw_code, item in entries.items():
                code = str(raw_code).strip().upper()
                if not code or not isinstance(item, dict):
                    continue
                merged[code] = {
                    "code": code,
                    "display_name": str(item.get("display_name") or code.replace("_", " ").title()),
                    "index_kind": str(item.get("index_kind") or "BROAD_MARKET").upper(),
                    "csv_url": str(item.get("csv_url") or ""),
                    "master_match_names": tuple(item.get("master_match_names") or (str(item.get("display_name") or code),)),
                    "industry_aliases": tuple(str(a).upper() for a in (item.get("industry_aliases") or ())),
                    "is_core": bool(item.get("is_core", code in ALLOWED_INDICES)),
                    "is_benchmark_locked": bool(item.get("is_benchmark_locked", code == "NIFTY_50")),
                    "description": str(item.get("description") or ""),
                }

    _CACHED_INDEX_CATALOG = merged
    return merged


def get_index_meta(code: str, idef: Any | None = None) -> dict[str, Any]:
    """Return metadata for any core, catalog, or custom NSE index code."""
    c = str(code or "").strip().upper()
    catalog = load_index_catalog()
    if c in catalog:
        base = dict(catalog[c])
        if idef is not None:
            if getattr(idef, "display_name", None):
                base["display_name"] = str(idef.display_name)
            if getattr(idef, "index_kind", None):
                base["index_kind"] = str(idef.index_kind)
            if getattr(idef, "csv_url", None):
                base["csv_url"] = str(idef.csv_url)
        return base
    display = str(getattr(idef, "display_name", None) or c.replace("_", " ").title())
    kind = str(getattr(idef, "index_kind", None) or "BROAD_MARKET").upper()
    csv_url = str(getattr(idef, "csv_url", None) or "")
    return {
        "code": c,
        "display_name": display,
        "index_kind": kind,
        "csv_url": csv_url,
        "master_match_names": (display, c.replace("_", " ")),
        "industry_aliases": (),
        "is_core": c in ALLOWED_INDICES,
        "is_benchmark_locked": c == "NIFTY_50",
        "description": display,
    }


def get_catalog_sector_index_codes() -> frozenset[str]:
    """Return all SECTOR index codes across the full official Nifty catalog."""
    return frozenset(k for k, v in load_index_catalog().items() if str(v.get("index_kind")).upper() == "SECTOR")

