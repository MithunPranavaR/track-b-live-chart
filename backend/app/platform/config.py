"""Phase 6 Release Configuration Loader, Unified 6-File Config Manifest & Strict Scope Guards."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
DEFAULT_PHASE6_CONFIG_PATH = CONFIG_DIR / "phase6_release_config.yaml"

ALL_STRATEGY_CONFIG_FILES = (
    ("phase1_strategy", "nse_swing_strategy_config.yaml"),
    ("phase2_features", "phase2_feature_config.yaml"),
    ("phase3_screening", "phase3_screening_config.yaml"),
    ("phase4_research", "phase4_research_config.yaml"),
    ("phase5_trading", "phase5_trade_config.yaml"),
    ("phase6_release", "phase6_release_config.yaml"),
)

FORBIDDEN_SCOPE_GUARDS = (
    "pullback_strategy_enabled",
    "retest_entry_enabled",
    "atr_enabled",
    "volatility_analysis_enabled",
    "candlestick_pattern_signals_enabled",
    "standalone_support_resistance_strategy_enabled",
    "gap_fill_strategy_enabled",
    "mean_reversion_strategy_enabled",
    "derivatives_trading_enabled",
    "short_selling_enabled",
    "leverage_enabled",
    "live_order_execution_enabled",
)


@dataclass(frozen=True)
class Phase6ReleaseConfig:
    version: str
    config_hash: str
    raw: dict[str, Any]
    universe: dict[str, Any]
    orchestration: dict[str, Any]
    ui: dict[str, Any]
    api: dict[str, Any]
    backtesting: dict[str, Any]
    paper_validation: dict[str, Any]
    performance_targets: dict[str, Any]
    resilience: dict[str, Any]
    security: dict[str, Any]
    licensing: dict[str, Any]
    backup_recovery: dict[str, Any]
    release: dict[str, Any]
    scope_guards: dict[str, Any]


def validate_phase6_config(raw: dict[str, Any]) -> None:
    """Fail-closed validation of Phase 6 release configuration & mandatory safety locks."""
    if raw.get("market") != "NSE_CASH":
        raise ValueError("Phase 6 market MUST be NSE_CASH.")
    if raw.get("timezone") != "Asia/Kolkata":
        raise ValueError("Phase 6 timezone MUST be Asia/Kolkata.")

    univ = raw.get("universe") or {}
    if univ.get("allow_expansion") is not False:
        raise ValueError("Phase 6 universe.allow_expansion MUST remain false (locked 10-index NSE union).")
    if univ.get("inherit_configured_ten_index_union") is not True:
        raise ValueError("Phase 6 must inherit the configured ten-index union.")

    guards = raw.get("scope_guards") or {}
    for flag in FORBIDDEN_SCOPE_GUARDS:
        if guards.get(flag) is not False:
            raise ValueError(f"Phase 6 forbidden scope guard '{flag}' MUST be explicitly false.")

    ui = raw.get("ui") or {}
    if ui.get("live_order_controls") is not False or ui.get("paper_only_banner") is not True:
        raise ValueError("Phase 6 UI MUST show paper_only_banner=true and live_order_controls=false.")

    sec = raw.get("security") or {}
    if sec.get("live_order_api_enabled") is not False or sec.get("live_order_credentials_required") is not False:
        raise ValueError("Phase 6 security MUST disable live_order_api_enabled and live_order_credentials_required.")
    if sec.get("secrets_in_frontend") is not False:
        raise ValueError("Phase 6 security.secrets_in_frontend MUST be false.")

    rel = raw.get("release") or {}
    if rel.get("go_live_order_execution") is not False:
        raise ValueError("Phase 6 release.go_live_order_execution MUST be false (V1 is strictly paper-only).")

    pv = raw.get("paper_validation") or {}
    if pv.get("live_order_execution_enabled") is not False:
        raise ValueError("Phase 6 paper_validation.live_order_execution_enabled MUST be false.")

    res = raw.get("resilience") or {}
    if res.get("in_memory_fallback_for_paper_ledger") is not False:
        raise ValueError("Phase 6 resilience.in_memory_fallback_for_paper_ledger MUST be false.")
    if res.get("database_down_blocks_new_paper_fills") is not True:
        raise ValueError("Phase 6 resilience.database_down_blocks_new_paper_fills MUST be true.")

    bt = raw.get("backtesting") or {}
    if bt.get("daily_bar_only_can_validate_intraday_entry") is not False:
        raise ValueError("Daily bar-only replay CANNOT validate intraday ORB execution.")
    if int(bt.get("embargo_sessions_minimum", 0)) < 5:
        raise ValueError("Phase 6 backtesting.embargo_sessions_minimum MUST be >= 5 sessions.")
    if bt.get("stop_target_same_bar_policy") != "STOP_FIRST":
        raise ValueError("Phase 6 backtesting.stop_target_same_bar_policy MUST be STOP_FIRST.")


@lru_cache(maxsize=4)
def load_phase6_config(path: str | None = None) -> Phase6ReleaseConfig:
    cfg_path = Path(path) if path else DEFAULT_PHASE6_CONFIG_PATH
    content = cfg_path.read_bytes()
    raw = yaml.safe_load(content.decode("utf-8")) or {}
    validate_phase6_config(raw)
    digest = hashlib.sha256(content).hexdigest()
    return Phase6ReleaseConfig(
        version=str(raw.get("version", "6.0.0")),
        config_hash=digest,
        raw=raw,
        universe=dict(raw.get("universe") or {}),
        orchestration=dict(raw.get("orchestration") or {}),
        ui=dict(raw.get("ui") or {}),
        api=dict(raw.get("api") or {}),
        backtesting=dict(raw.get("backtesting") or {}),
        paper_validation=dict(raw.get("paper_validation") or {}),
        performance_targets=dict(raw.get("performance_targets") or {}),
        resilience=dict(raw.get("resilience") or {}),
        security=dict(raw.get("security") or {}),
        licensing=dict(raw.get("licensing") or {}),
        backup_recovery=dict(raw.get("backup_recovery") or {}),
        release=dict(raw.get("release") or {}),
        scope_guards=dict(raw.get("scope_guards") or {}),
    )


def build_unified_config_manifest(config_dir: Path | None = None) -> dict[str, Any]:
    """Compute versions & SHA-256 checksums across all six versioned strategy/release YAML files."""
    base = config_dir or CONFIG_DIR
    entries: list[dict[str, Any]] = []
    combined_parts: list[str] = []
    for config_id, filename in ALL_STRATEGY_CONFIG_FILES:
        fp = base / filename
        if not fp.exists():
            entries.append(
                {
                    "config_id": config_id,
                    "filename": filename,
                    "present": False,
                    "version": None,
                    "sha256": None,
                }
            )
            combined_parts.append(f"{config_id}:MISSING")
            continue
        raw_bytes = fp.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        parsed = yaml.safe_load(raw_bytes.decode("utf-8")) or {}
        ver = str(parsed.get("version") or parsed.get("strategy_version") or "1.0.0")
        entries.append(
            {
                "config_id": config_id,
                "filename": filename,
                "present": True,
                "version": ver,
                "sha256": sha,
                "sha256_short": sha[:16],
                "bytes": len(raw_bytes),
            }
        )
        combined_parts.append(f"{config_id}:{ver}:{sha}")

    manifest_hash = hashlib.sha256("|".join(combined_parts).encode("utf-8")).hexdigest()
    return {
        "manifest_hash": manifest_hash,
        "manifest_hash_short": manifest_hash[:16],
        "config_count": len(entries),
        "all_present": all(e["present"] for e in entries),
        "configs": entries,
    }
