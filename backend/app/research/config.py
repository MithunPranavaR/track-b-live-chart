"""Phase 4 Research Configuration Loader, Subweight Validator & Scope Guard Enforcement."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

PHASE4_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "phase4_research_config.yaml"


class Phase4ScopeViolationError(ValueError):
    """Raised when Phase 4 YAML violates 10-point score invariants, AI safety, or scope locks."""


@dataclass(frozen=True)
class Phase4Config:
    raw: dict[str, Any]
    version: str
    model_name: str
    config_hash: str
    timezone: str
    universe: dict[str, Any]
    sources: dict[str, Any]
    news_processing: dict[str, Any]
    calendar: dict[str, Any]
    catalyst_positioning_score: dict[str, Any]
    fno: dict[str, Any]
    bulk_block_deals: dict[str, Any]
    chart_insights: dict[str, Any]
    clearance: dict[str, Any]
    reports: dict[str, Any]
    run_policy: dict[str, Any]
    subweight_validation: dict[str, Any]


def compute_phase4_config_hash(raw: dict[str, Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_phase4_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate Phase 4 YAML: exact 10-point allocation (4+2+2+2), F&O N/A (5+2.5+2.5=10),
    strict AI/source/scope safeguards, zero ATR/candlestick/true-MBP claims.
    """
    if not isinstance(raw, dict):
        raise Phase4ScopeViolationError("Phase 4 config must deserialize to a mapping.")

    univ = raw.get("universe") or {}
    if univ.get("allow_universe_expansion") is not False:
        raise Phase4ScopeViolationError("universe.allow_universe_expansion must be false.")
    if univ.get("include_rejected_stocks_in_research") is not True:
        raise Phase4ScopeViolationError("universe.include_rejected_stocks_in_research must be true.")

    srcs = raw.get("sources") or {}
    social = srcs.get("social_unverified") or {}
    if social.get("ingestion_enabled") is not False or social.get("score_eligible") is not False or social.get("clearance_eligible") is not False:
        raise Phase4ScopeViolationError("Unverified social sources must have ingestion/score/clearance disabled.")

    np_cfg = raw.get("news_processing") or {}
    if np_cfg.get("ai_extraction_is_source_of_truth") is not False:
        raise Phase4ScopeViolationError("news_processing.ai_extraction_is_source_of_truth must be false.")
    if np_cfg.get("ai_can_write_scores") is not False:
        raise Phase4ScopeViolationError("news_processing.ai_can_write_scores must be false.")
    if np_cfg.get("ai_can_trigger_tools") is not False:
        raise Phase4ScopeViolationError("news_processing.ai_can_trigger_tools must be false.")
    if np_cfg.get("require_evidence_for_extracted_facts") is not True:
        raise Phase4ScopeViolationError("news_processing.require_evidence_for_extracted_facts must be true.")

    ci = raw.get("chart_insights") or {}
    if Decimal(str(ci.get("score_contribution", 0))) != Decimal("0"):
        raise Phase4ScopeViolationError("chart_insights.score_contribution must be strictly 0.")
    if ci.get("atr_enabled") is not False:
        raise Phase4ScopeViolationError("chart_insights.atr_enabled must be false.")
    if ci.get("candlestick_pattern_strategies_enabled") is not False:
        raise Phase4ScopeViolationError("chart_insights.candlestick_pattern_strategies_enabled must be false.")
    vp = ci.get("volume_profile") or {}
    if vp.get("true_market_by_price_claim_allowed") is not False:
        raise Phase4ScopeViolationError("chart_insights.volume_profile.true_market_by_price_claim_allowed must be false.")

    clr = raw.get("clearance") or {}
    if clr.get("high_score_overrides_block") is not False:
        raise Phase4ScopeViolationError("clearance.high_score_overrides_block must be false.")
    if clr.get("fno_ban_blocks_cash_equity") is not False:
        raise Phase4ScopeViolationError("clearance.fno_ban_blocks_cash_equity must be false.")

    fno_cfg = raw.get("fno") or {}
    part = fno_cfg.get("participant_reports") or {}
    if part.get("scope") != "MARKET_WIDE_ONLY" or part.get("can_add_stock_specific_points") is not False:
        raise Phase4ScopeViolationError("Market-wide participant/FII reports cannot attribute stock-specific points.")

    # Validate exact 10-point catalyst_positioning_score allocation (4 + 2 + 2 + 2 = 10)
    cps = raw.get("catalyst_positioning_score") or {}
    if Decimal(str(cps.get("max_points", 0))) != Decimal("10"):
        raise Phase4ScopeViolationError("catalyst_positioning_score.max_points must equal exactly 10.")
    if cps.get("do_not_assign_zero_for_unknown") is not True or cps.get("do_not_rescale_score") is not True:
        raise Phase4ScopeViolationError("do_not_assign_zero_for_unknown and do_not_rescale_score must be true.")

    comps = cps.get("components") or {}
    expected_maxes = {
        "verified_catalyst": Decimal("4"),
        "event_calendar": Decimal("2"),
        "fno_positioning": Decimal("2"),
        "bulk_block_deals": Decimal("2"),
    }
    comp_summary: dict[str, Any] = {}
    total_cat = Decimal("0")
    for k, exp_max in expected_maxes.items():
        c = comps.get(k) or {}
        c_max = Decimal(str(c.get("max_points", 0)))
        if c_max != exp_max:
            raise Phase4ScopeViolationError(f"Component {k} max_points must be {exp_max}, got {c_max}.")
        subs = c.get("subcomponents") or {}
        sub_sum = sum((Decimal(str(v)) for v in subs.values()), Decimal("0"))
        if sub_sum != c_max:
            raise Phase4ScopeViolationError(f"Component {k} subcomponents sum to {sub_sum}, expected {c_max}.")
        total_cat += c_max
        comp_summary[k] = {
            "max_points": float(c_max),
            "subcomponents": {sk: float(Decimal(str(sv))) for sk, sv in subs.items()},
            "subcomponent_sum": float(sub_sum),
            "valid": True,
        }

    if total_cat != Decimal("10"):
        raise Phase4ScopeViolationError(f"Total Phase 4 category points must be 10, got {total_cat}.")

    # Validate F&O N/A same-category redistribution (5.0 + 2.5 + 2.5 = 10.0)
    fno_c = comps.get("fno_positioning") or {}
    redist = fno_c.get("non_fno_redistribution") or {}
    if redist.get("scope") != "SAME_CATEGORY_ONLY":
        raise Phase4ScopeViolationError("F&O N/A redistribution scope must be SAME_CATEGORY_ONLY.")
    eff_w = redist.get("effective_weights") or {}
    eff_sum = sum((Decimal(str(v)) for v in eff_w.values()), Decimal("0"))
    if (
        Decimal(str(eff_w.get("verified_catalyst", 0))) != Decimal("5.0")
        or Decimal(str(eff_w.get("event_calendar", 0))) != Decimal("2.5")
        or Decimal(str(eff_w.get("bulk_block_deals", 0))) != Decimal("2.5")
        or eff_sum != Decimal("10")
    ):
        raise Phase4ScopeViolationError(
            f"F&O N/A redistribution effective_weights must be 5.0/2.5/2.5 summing to 10.0; got {eff_w}."
        )

    return {
        "total_points": 10,
        "components": comp_summary,
        "fno_na_redistribution": {
            "profile_id": redist.get("profile_id", "FNO_NA_REDISTRIBUTED_V1"),
            "effective_weights": {k: float(Decimal(str(v))) for k, v in eff_w.items()},
            "total_points": float(eff_sum),
        },
        "valid": True,
    }


def load_phase4_config(path: Path | None = None) -> Phase4Config:
    cfg_path = path or PHASE4_CONFIG_PATH
    with cfg_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    sub_val = validate_phase4_config(raw)
    return Phase4Config(
        raw=raw,
        version=str(raw["version"]),
        model_name=str(raw["model_name"]),
        config_hash=compute_phase4_config_hash(raw),
        timezone=str(raw.get("timezone", "Asia/Kolkata")),
        universe=dict(raw.get("universe") or {}),
        sources=dict(raw.get("sources") or {}),
        news_processing=dict(raw.get("news_processing") or {}),
        calendar=dict(raw.get("calendar") or {}),
        catalyst_positioning_score=dict(raw.get("catalyst_positioning_score") or {}),
        fno=dict(raw.get("fno") or {}),
        bulk_block_deals=dict(raw.get("bulk_block_deals") or {}),
        chart_insights=dict(raw.get("chart_insights") or {}),
        clearance=dict(raw.get("clearance") or {}),
        reports=dict(raw.get("reports") or {}),
        run_policy=dict(raw.get("run_policy") or {}),
        subweight_validation=sub_val,
    )
