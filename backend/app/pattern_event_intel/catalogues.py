"""Deterministic loaders, SHA-256 verifiers & DB syncers for the 72-pattern & 412-event catalogues."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.pattern_event_intel.models import IntelEventCatalogue, IntelPatternCatalogue

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config" / "pattern_event_intel"
PATTERN_CSV_PATH = CONFIG_DIR / "chart_pattern_catalogue_72.csv"
EVENT_CSV_PATH = CONFIG_DIR / "stock_event_catalogue_412.csv"
PATTERN_YAML_PATH = CONFIG_DIR / "pattern_detection_config.yaml"
EVENT_YAML_PATH = CONFIG_DIR / "event_reaction_config.yaml"


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return s[:110]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_yaml_configs() -> dict[str, Any]:
    pat_cfg = yaml.safe_load(PATTERN_YAML_PATH.read_text(encoding="utf-8"))
    ev_cfg = yaml.safe_load(EVENT_YAML_PATH.read_text(encoding="utf-8"))
    combined_hash = hashlib.sha256(
        (PATTERN_YAML_PATH.read_text(encoding="utf-8") + "\n" + EVENT_YAML_PATH.read_text(encoding="utf-8")).encode("utf-8")
    ).hexdigest()
    return {
        "pattern_config": pat_cfg,
        "event_config": ev_cfg,
        "config_hash": combined_hash[:16],
        "pattern_catalogue_checksum": file_sha256(PATTERN_CSV_PATH),
        "event_catalogue_checksum": file_sha256(EVENT_CSV_PATH),
    }


def _parse_timeframes(text: str) -> list[str]:
    low = text.lower()
    tfs: list[str] = []
    if "weekly" in low:
        tfs.append("1W")
    if "daily" in low:
        tfs.append("1D")
    if "1h" in low or "60m" in low or "hourly" in low:
        tfs.append("1H")
    if "15m" in low:
        tfs.append("15M")
    return tfs or ["1D"]


def _infer_pattern_direction(name: str, role: str) -> str:
    low = name.lower()
    if role == "risk_context_only":
        return "BEARISH"
    if any(k in low for k in ("bear", "top", "head and shoulders", "descending", "falling three", "dark cloud", "evening", "black crows", "inside down", "failed breakout", "lower highs", "rising wedge")) and "inverse" not in low and "falling wedge" not in low:
        return "BEARISH"
    if any(k in low for k in ("bull", "bottom", "inverse head", "ascending", "falling wedge", "cup and handle", "piercing", "morning", "white soldiers", "inside up", "rising three", "higher highs", "failed breakdown", "v-bottom", "mat hold")) and "inverse cup" not in low:
        return "BULLISH"
    return "NEUTRAL"


def load_pattern_catalogue_72() -> tuple[list[dict[str, Any]], str]:
    """Load all 72 verbatim chart-pattern source entries, preserving IDs 1..72 and documenting aliases."""
    checksum = file_sha256(PATTERN_CSV_PATH)
    entries: list[dict[str, Any]] = []
    with PATTERN_CSV_PATH.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            sid = int(row["source_pattern_id"])
            name = str(row["pattern_name"]).strip()
            family = str(row["pattern_family"]).strip().lower()
            tfs_text = str(row["recommended_timeframes"]).strip()
            role = str(row["role_in_5_session_system"]).strip()
            notes = str(row["implementation_notes"]).strip()

            # Explicit canonicalization of source duplicate IDs 31/32 and 71 (Rising/Falling Three Methods)
            aliases: list[str] = []
            if sid == 31:
                canon = "rising_three_methods"
                aliases = ["source_id:71", "Rising Three Methods (continuation/candlestick)"]
            elif sid == 32:
                canon = "falling_three_methods"
                aliases = ["source_id:71", "Falling Three Methods (continuation/candlestick)"]
            elif sid == 71:
                canon = "three_methods_candlestick_group"
                aliases = ["source_id:31", "source_id:32", "Rising Three Methods", "Falling Three Methods"]
            else:
                canon = _slugify(name)
                if "," in name:
                    aliases = [p.strip() for p in name.split(",") if p.strip()]

            direction = _infer_pattern_direction(name, role)
            entries.append({
                "source_pattern_id": sid,
                "pattern_name": name,
                "pattern_family": family,
                "canonical_pattern_key": canon,
                "recommended_timeframes": tfs_text,
                "eligible_timeframes": _parse_timeframes(tfs_text),
                "role_in_5_session_system": role,
                "direction_bias": direction,
                "entry_allowed_standalone": False,  # No shape alone ever creates a standalone entry
                "aliases": aliases,
                "implementation_notes": notes,
                "catalogue_checksum": checksum,
            })
    assert len(entries) == 72, f"Expected 72 pattern entries, got {len(entries)}"
    return entries, checksum


def load_event_catalogue_412() -> tuple[list[dict[str, Any]], str]:
    """Load all 412 verbatim stock-event source entries across 13 groups, preserving IDs 1..412."""
    checksum = file_sha256(EVENT_CSV_PATH)
    raw_rows: list[dict[str, Any]] = []
    canon_to_sids: dict[str, list[int]] = {}
    with EVENT_CSV_PATH.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            sid = int(row["source_event_id"])
            ckey = str(row["canonical_event_key"]).strip()
            canon_to_sids.setdefault(ckey, []).append(sid)
            raw_rows.append({
                "source_event_id": sid,
                "source_event_group": str(row["source_event_group"]).strip(),
                "source_event_type": str(row["source_event_type"]).strip(),
                "canonical_event_key": ckey,
                "default_attention_tier": str(row["default_attention_tier"]).strip(),
                "event_study_enabled": str(row["event_study_enabled"]).strip().lower() == "true",
                "catalogue_checksum": checksum,
            })

    # Explicitly document source duplicate/lifecycle aliases (e.g. Rights Issue IDs 30 & 91, Auditor Qualification IDs 22 & 209)
    for item in raw_rows:
        peers = [s for s in canon_to_sids.get(item["canonical_event_key"], []) if s != item["source_event_id"]]
        item["aliases"] = [f"source_event_id:{p}" for p in peers]
    assert len(raw_rows) == 412, f"Expected 412 event entries, got {len(raw_rows)}"
    return raw_rows, checksum


def sync_catalogues_to_db(session: Session) -> dict[str, Any]:
    """Idempotently persist all 72 chart-pattern and 412 stock-event catalogue entries into DB."""
    pat_entries, pat_sha = load_pattern_catalogue_72()
    ev_entries, ev_sha = load_event_catalogue_412()

    existing_pats = {
        r.source_pattern_id: r for r in session.scalars(select(IntelPatternCatalogue)).all()
    }
    for e in pat_entries:
        rec = existing_pats.get(e["source_pattern_id"])
        if rec is None:
            session.add(
                IntelPatternCatalogue(
                    source_pattern_id=e["source_pattern_id"],
                    pattern_name=e["pattern_name"],
                    pattern_family=e["pattern_family"],
                    canonical_pattern_key=e["canonical_pattern_key"],
                    recommended_timeframes=e["recommended_timeframes"],
                    eligible_timeframes_json=json.dumps(e["eligible_timeframes"]),
                    role_in_5_session_system=e["role_in_5_session_system"],
                    direction_bias=e["direction_bias"],
                    entry_allowed_standalone=e["entry_allowed_standalone"],
                    aliases_json=json.dumps(e["aliases"]),
                    implementation_notes=e["implementation_notes"],
                    catalogue_checksum=pat_sha,
                )
            )
        else:
            rec.pattern_name = e["pattern_name"]
            rec.pattern_family = e["pattern_family"]
            rec.canonical_pattern_key = e["canonical_pattern_key"]
            rec.recommended_timeframes = e["recommended_timeframes"]
            rec.eligible_timeframes_json = json.dumps(e["eligible_timeframes"])
            rec.role_in_5_session_system = e["role_in_5_session_system"]
            rec.direction_bias = e["direction_bias"]
            rec.aliases_json = json.dumps(e["aliases"])
            rec.implementation_notes = e["implementation_notes"]
            rec.catalogue_checksum = pat_sha

    existing_evs = {
        r.source_event_id: r for r in session.scalars(select(IntelEventCatalogue)).all()
    }
    for e in ev_entries:
        rec = existing_evs.get(e["source_event_id"])
        if rec is None:
            session.add(
                IntelEventCatalogue(
                    source_event_id=e["source_event_id"],
                    source_event_group=e["source_event_group"],
                    source_event_type=e["source_event_type"],
                    canonical_event_key=e["canonical_event_key"],
                    default_attention_tier=e["default_attention_tier"],
                    event_study_enabled=e["event_study_enabled"],
                    aliases_json=json.dumps(e["aliases"]),
                    catalogue_checksum=ev_sha,
                )
            )
        else:
            rec.source_event_group = e["source_event_group"]
            rec.source_event_type = e["source_event_type"]
            rec.canonical_event_key = e["canonical_event_key"]
            rec.default_attention_tier = e["default_attention_tier"]
            rec.event_study_enabled = e["event_study_enabled"]
            rec.aliases_json = json.dumps(e["aliases"])
            rec.catalogue_checksum = ev_sha

    session.commit()
    groups = sorted({e["source_event_group"] for e in ev_entries})
    families = sorted({e["pattern_family"] for e in pat_entries})
    return {
        "patterns_loaded": len(pat_entries),
        "pattern_families": families,
        "pattern_catalogue_checksum": pat_sha,
        "events_loaded": len(ev_entries),
        "event_groups_count": len(groups),
        "event_groups": groups,
        "event_catalogue_checksum": ev_sha,
    }
