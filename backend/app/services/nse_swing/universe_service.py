"""Canonical 10-Index Universe Registry, Deduplication, Provider Mapping & Benchmark Resolver.

Enforces non-negotiable Phase 1 & Section 0.2 rules:
- Exactly the 10 configured Nifty indices — never hard-coded symbol lists or counts.
- ISIN-first deduplication (controlled exchange+symbol+series fallback); never drops unresolved rows.
- Preserves EVERY index membership per stock across immutable dated snapshots.
- Zero-row or drastic implausible constituent drop enters REVIEW_REQUIRED without replacing active snapshot.
- Dynamic Upstox instrument-master mapping with audit history (never hard-coded instrument keys).
- Transparent comparator hierarchy:
  1. Official selected Sector Index (Bank, Financial Services, IT, Auto, Pharma, Metal)
  2. Equal-weight in-universe Synthetic Peer Basket (>=3 peers in the 10-index union by industry)
  3. Parent-Index Proxy clearly flagged `SECTOR_PROXY_USED` (category score capped at 8/15).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.services.nse_swing.adapters import (
    ConstituentFetchResult,
    IndexConstituentSource,
    InstrumentMasterSnapshot,
    NiftyIndicesConstituentAdapter,
    normalize_isin,
    normalize_symbol,
)
from app.services.nse_swing.config_loader import (
    ALLOWED_INDICES,
    INDEX_METADATA,
    SECTOR_INDEX_CODES,
    get_catalog_sector_index_codes,
    get_index_meta,
    load_index_catalog,
)
from app.services.nse_swing.models import (
    NseSwingDataQualityEvent,
    NseSwingIndexConstituent,
    NseSwingIndexDefinition,
    NseSwingIndexSnapshot,
    NseSwingInstrument,
    NseSwingProviderMapping,
    NseSwingSourceFile,
)

logger = logging.getLogger("market_lab.nse_swing.universe")

# Official NSE industry -> preferred selected sector index when a stock belongs to multiple sector indices
INDUSTRY_TO_SECTOR_INDEX: dict[str, str] = {
    "BANK": "NIFTY_BANK",
    "BANKS": "NIFTY_BANK",
    "FINANCIAL SERVICES": "NIFTY_FINANCIAL_SERVICES",
    "INFORMATION TECHNOLOGY": "NIFTY_IT",
    "AUTOMOBILE AND AUTO COMPONENTS": "NIFTY_AUTO",
    "HEALTHCARE": "NIFTY_PHARMA",
    "PHARMACEUTICALS": "NIFTY_PHARMA",
    "METALS & MINING": "NIFTY_METAL",
    "METALS": "NIFTY_METAL",
    "FAST MOVING CONSUMER GOODS": "NIFTY_FMCG",
    "FMCG": "NIFTY_FMCG",
    "POWER": "NIFTY_ENERGY",
    "OIL GAS & CONSUMABLE FUELS": "NIFTY_OIL_AND_GAS",
    "REALTY": "NIFTY_REALTY",
    "MEDIA ENTERTAINMENT & PUBLICATION": "NIFTY_MEDIA",
    "CONSUMER DURABLES": "NIFTY_CONSUMER_DURABLES",
    "CHEMICALS": "NIFTY_CHEMICALS",
}


def _norm_key(val: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(val or "").upper())


def _sort_index_codes(codes: list[str] | tuple[str, ...]) -> list[str]:
    core_order = {c: idx for idx, c in enumerate(ALLOWED_INDICES)}
    return sorted(codes, key=lambda c: (0, core_order[c]) if c in core_order else (1, c))


def ensure_index_definitions(session: Session) -> dict[str, NseSwingIndexDefinition]:
    """Ensure the 10 core Nifty indices exist and return ALL currently enabled index definitions.

    Preserves dynamically added indices (`is_enabled=True`) and respects user-disabled non-benchmark
    indices (`is_enabled=False`) without mutating historical snapshots.
    """
    existing = {
        row.code: row
        for row in session.scalars(select(NseSwingIndexDefinition)).all()
    }
    for code in ALLOWED_INDICES:
        meta = INDEX_METADATA[code]
        if code not in existing:
            rec = NseSwingIndexDefinition(
                code=code,
                display_name=str(meta["display_name"]),
                index_kind=str(meta["index_kind"]),
                exchange="NSE",
                csv_url=str(meta.get("csv_url") or ""),
                is_core=True,
                is_enabled=True,
            )
            session.add(rec)
            session.flush()
            existing[code] = rec
        else:
            rec = existing[code]
            rec.display_name = str(meta["display_name"])
            rec.index_kind = str(meta["index_kind"])
            rec.is_core = True
            if not rec.csv_url:
                rec.csv_url = str(meta.get("csv_url") or "")
            if code == "NIFTY_50":
                rec.is_enabled = True
    session.flush()
    enabled_codes = _sort_index_codes([code for code, rec in existing.items() if rec.is_enabled])
    return {k: existing[k] for k in enabled_codes}


def import_index_snapshot(
    session: Session,
    fetch_res: ConstituentFetchResult,
    *,
    ingestion_run_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently import one index constituent snapshot with diff & implausible-change protection."""
    idx_defs = ensure_index_definitions(session)
    if fetch_res.index_code not in idx_defs:
        raise ValueError(f"Unconfigured index code: {fetch_res.index_code}")
    idx_def = idx_defs[fetch_res.index_code]

    # Zero-row safeguard: never accept empty snapshot
    if not fetch_res.rows:
        session.add(
            NseSwingDataQualityEvent(
                run_id=ingestion_run_id,
                dataset="index_constituents",
                trade_date=fetch_res.as_of_date,
                severity="CRITICAL",
                quality_code="INDEX_MEMBERSHIP_PARSE_FAILED",
                message=f"Rejected zero-row constituent list for {fetch_res.index_code}; previous snapshot preserved.",
                source_name=fetch_res.source_name,
            )
        )
        return {"index_code": fetch_res.index_code, "status": "FAILED", "reason": "zero_rows"}

    from app.services.nse_swing.calendar_service import default_calendar, normalize_session_date, normalize_to_utc

    observed_at_utc = normalize_to_utc(fetch_res.observed_at)
    eff_as_of_date = (
        normalize_session_date(fetch_res.as_of_date)
        if fetch_res.as_of_date is not None
        else default_calendar.get_latest_completed_trading_day(observed_at_utc)
    )

    # Deduplicate identical checksum + index + as_of_date (idempotent!)
    existing_same = session.scalar(
        select(NseSwingIndexSnapshot).where(
            NseSwingIndexSnapshot.index_id == idx_def.id,
            NseSwingIndexSnapshot.source_checksum == fetch_res.checksum,
            NseSwingIndexSnapshot.as_of_date == eff_as_of_date,
        )
    )
    if existing_same is not None:
        # Resolve any historical INDEX_MEMBERSHIP_PARSE_FAILED events for this index since snapshot is verified
        if not dry_run:
            stale_errs = session.scalars(
                select(NseSwingDataQualityEvent).where(
                    NseSwingDataQualityEvent.dataset == "index_constituents",
                    NseSwingDataQualityEvent.quality_code == "INDEX_MEMBERSHIP_PARSE_FAILED",
                    NseSwingDataQualityEvent.resolved.is_(False),
                    NseSwingDataQualityEvent.message.contains(fetch_res.index_code),
                )
            ).all()
            for ev in stale_errs:
                ev.resolved = True
                ev.lifecycle_status = "RESOLVED"
                ev.diagnostic_category = "DATE_NORMALIZATION_FIXED"
                ev.resolved_at = observed_at_utc
                ev.superseded_by_run_id = ingestion_run_id
                ev.resolution_note = f"Resolved after verified {fetch_res.index_code} snapshot {existing_same.id[:12]} ({existing_same.row_count_accepted} rows, sha256={fetch_res.checksum[:12]})."
        return {
            "index_code": fetch_res.index_code,
            "snapshot_id": existing_same.id,
            "status": "UNCHANGED_CHECKSUM",
            "row_count_accepted": existing_same.row_count_accepted,
            "as_of_date": eff_as_of_date.isoformat(),
            "checksum": fetch_res.checksum[:16],
        }

    # Check active previous snapshot to compute membership diff & guard drastic drops
    prev_snap = session.scalar(
        select(NseSwingIndexSnapshot)
        .where(NseSwingIndexSnapshot.index_id == idx_def.id, NseSwingIndexSnapshot.is_active.is_(True))
        .order_by(NseSwingIndexSnapshot.observed_at.desc())
    )
    prev_symbols: set[str] = set()
    if prev_snap is not None:
        prev_rows = session.scalars(
            select(NseSwingIndexConstituent).where(NseSwingIndexConstituent.snapshot_id == prev_snap.id)
        ).all()
        prev_symbols = {normalize_symbol(r.source_symbol) for r in prev_rows}

    new_symbols = {r.normalized_symbol for r in fetch_res.rows}
    added = sorted(new_symbols - prev_symbols) if prev_symbols else sorted(new_symbols)
    removed = sorted(prev_symbols - new_symbols) if prev_symbols else []
    unchanged = sorted(new_symbols & prev_symbols) if prev_symbols else []

    # Guard against drastic/implausible drop (>40% sudden shrinkage vs active snapshot)
    review_required = False
    review_reason = ""
    if prev_symbols and len(new_symbols) < max(3, int(len(prev_symbols) * 0.60)):
        review_required = True
        review_reason = (
            f"Implausible constituent drop for {fetch_res.index_code}: {len(prev_symbols)} -> {len(new_symbols)}"
        )

    diff_summary = {
        "previous_count": len(prev_symbols),
        "new_count": len(new_symbols),
        "added": added[:50],
        "added_count": len(added),
        "removed": removed[:50],
        "removed_count": len(removed),
        "unchanged_count": len(unchanged),
        "review_reason": review_reason,
    }

    if dry_run:
        return {
            "index_code": fetch_res.index_code,
            "status": "DRY_RUN_REVIEW_REQUIRED" if review_required else "DRY_RUN_OK",
            "diff": diff_summary,
            "checksum": fetch_res.checksum,
        }

    # Record raw source provenance
    session.add(
        NseSwingSourceFile(
            source_name=fetch_res.source_name,
            dataset=f"index_constituents:{fetch_res.index_code}",
            source_uri=fetch_res.source_uri,
            parser_version=fetch_res.parser_version,
            checksum=fetch_res.checksum,
            file_size_bytes=fetch_res.file_size_bytes,
            row_count_received=len(fetch_res.rows) + fetch_res.rejected_rows,
            as_of_date=fetch_res.as_of_date,
            status="QUARANTINED" if review_required else "ACCEPTED",
            error_summary=review_reason or None,
        )
    )

    # Create new immutable snapshot (never overwrite prior snapshots!)
    snap = NseSwingIndexSnapshot(
        index_id=idx_def.id,
        as_of_date=eff_as_of_date,
        observed_at=observed_at_utc,
        source_name=fetch_res.source_name,
        source_uri=fetch_res.source_uri,
        source_checksum=fetch_res.checksum,
        parser_version=fetch_res.parser_version,
        row_count_received=len(fetch_res.rows) + fetch_res.rejected_rows,
        row_count_accepted=len(fetch_res.rows),
        row_count_rejected=fetch_res.rejected_rows,
        status="REVIEW_REQUIRED" if review_required else "IMPORTED",
        is_active=not review_required,
        validation_summary=json.dumps({
            "errors": fetch_res.errors[:25],
            "review_reason": review_reason,
            "as_of_date_source": "PUBLISHED_HEADER" if fetch_res.as_of_date else "OBSERVED_DATE_FALLBACK",
        }),
        diff_summary_json=json.dumps(diff_summary),
        ingestion_run_id=ingestion_run_id,
    )
    if not review_required and prev_snap is not None:
        prev_snap.is_active = False
    session.add(snap)
    session.flush()

    if not review_required:
        # Mark prior INDEX_MEMBERSHIP_PARSE_FAILED errors for this index as RESOLVED
        stale_errs = session.scalars(
            select(NseSwingDataQualityEvent).where(
                NseSwingDataQualityEvent.dataset == "index_constituents",
                NseSwingDataQualityEvent.quality_code == "INDEX_MEMBERSHIP_PARSE_FAILED",
                NseSwingDataQualityEvent.resolved.is_(False),
                NseSwingDataQualityEvent.message.contains(fetch_res.index_code),
            )
        ).all()
        for ev in stale_errs:
            ev.resolved = True
            ev.lifecycle_status = "RESOLVED"
            ev.diagnostic_category = "DATE_NORMALIZATION_FIXED"
            ev.resolved_at = observed_at_utc
            ev.superseded_by_run_id = ingestion_run_id
            ev.resolution_note = f"Resolved after verified {fetch_res.index_code} snapshot {snap.id[:12]} ({snap.row_count_accepted} rows, sha256={fetch_res.checksum[:12]})."

    if review_required:
        session.add(
            NseSwingDataQualityEvent(
                run_id=ingestion_run_id,
                dataset="index_constituents",
                trade_date=eff_as_of_date,
                severity="CRITICAL",
                quality_code="INDEX_MEMBERSHIP_PARSE_FAILED",
                lifecycle_status="BLOCKING",
                diagnostic_category="IMPLAUSIBLE_SNAPSHOT_DROP",
                message=review_reason,
                source_name=fetch_res.source_name,
            )
        )

    # Resolve & deduplicate canonical instruments (ISIN first, controlled exchange+symbol+series fallback)
    # Recognize official NSE mainboard equity series (EQ/BE/BZ) AND official non-equity trust series (RR=REIT, IV=InvIT)
    known_non_equity_series = {"RR", "IV"}
    unresolved_cnt = 0
    for row in fetch_res.rows:
        eligible_series = row.series in {"EQ", "BE", "BZ"}
        is_known_non_equity = row.series in known_non_equity_series
        instr: NseSwingInstrument | None = None
        res_status = "RESOLVED"

        if eligible_series or is_known_non_equity:
            if row.isin:
                instr = session.scalar(
                    select(NseSwingInstrument).where(NseSwingInstrument.isin == row.isin)
                )
            if instr is None:
                cand = session.scalar(
                    select(NseSwingInstrument).where(
                        NseSwingInstrument.exchange == "NSE",
                        NseSwingInstrument.trading_symbol == row.normalized_symbol,
                        NseSwingInstrument.series == row.series,
                    )
                )
                if cand is not None and (cand.isin is None or row.isin is None or cand.isin == row.isin):
                    instr = cand

            target_sec_type = (
                "MAINBOARD_EQUITY"
                if eligible_series
                else ("REIT_NON_EQUITY" if row.series == "RR" else "INVIT_NON_EQUITY")
            )
            target_inst_type = "EQ" if eligible_series else row.series
            target_status = "ACTIVE" if eligible_series else "UNSUPPORTED_ASSET_CLASS"
            res_status = "RESOLVED" if eligible_series else "RESOLVED_UNSUPPORTED_SERIES"

            if instr is None:
                instr = NseSwingInstrument(
                    exchange="NSE",
                    segment="NSE_EQ",
                    trading_symbol=row.normalized_symbol,
                    source_symbol=row.source_symbol,
                    company_name=row.company_name,
                    isin=row.isin,
                    series=row.series,
                    instrument_type=target_inst_type,
                    security_type=target_sec_type,
                    industry=row.industry,
                    active_from=eff_as_of_date,
                    instrument_status=target_status,
                )
                session.add(instr)
                session.flush()
            else:
                instr.company_name = row.company_name or instr.company_name
                if row.industry and not instr.industry:
                    instr.industry = row.industry
                if row.isin and not instr.isin:
                    instr.isin = row.isin
                instr.source_symbol = row.source_symbol
                instr.series = row.series
                instr.instrument_type = target_inst_type
                instr.security_type = target_sec_type
                if is_known_non_equity:
                    instr.instrument_status = "UNSUPPORTED_ASSET_CLASS"

            if is_known_non_equity:
                # Resolve any legacy UNKNOWN_SERIES warnings for this official REIT/InvIT series
                old_unk = session.scalars(
                    select(NseSwingDataQualityEvent).where(
                        NseSwingDataQualityEvent.symbol == row.normalized_symbol,
                        NseSwingDataQualityEvent.quality_code == "UNKNOWN_SERIES",
                        NseSwingDataQualityEvent.resolved.is_(False),
                    )
                ).all()
                for ev in old_unk:
                    ev.resolved = True
                    ev.lifecycle_status = "RESOLVED"
                    ev.diagnostic_category = "UNSUPPORTED_SERIES_REIT_RR"
                    ev.resolved_at = observed_at_utc
                    ev.superseded_by_run_id = ingestion_run_id
                    ev.resolution_note = (
                        f"Resolved {row.normalized_symbol} ({row.isin}) as official NSE series '{row.series}' "
                        f"({target_sec_type}); retained in 501-constituent union and explicitly excluded at ELIG-002."
                    )
        else:
            res_status = "UNRESOLVED_INSTRUMENT"
            unresolved_cnt += 1
            session.add(
                NseSwingDataQualityEvent(
                    run_id=ingestion_run_id,
                    dataset="index_constituents",
                    symbol=row.normalized_symbol,
                    trade_date=eff_as_of_date,
                    severity="WARNING",
                    quality_code="UNKNOWN_SERIES",
                    lifecycle_status="ACTIVE",
                    diagnostic_category="UNRECOGNIZED_SERIES",
                    message=f"Constituent {row.normalized_symbol} in {fetch_res.index_code} has unrecognized series '{row.series}'; retained as UNRESOLVED_INSTRUMENT.",
                    source_name=fetch_res.source_name,
                )
            )

        session.add(
            NseSwingIndexConstituent(
                snapshot_id=snap.id,
                index_id=idx_def.id,
                instrument_id=instr.id if instr else None,
                source_symbol=row.source_symbol,
                source_company_name=row.company_name,
                source_isin=row.isin,
                source_series=row.series,
                weight_pct=row.weight_pct,
                industry=row.industry,
                membership_resolution_status=res_status,
                effective_from=fetch_res.as_of_date,
                effective_date_confidence="SOURCE_CONFIRMED" if fetch_res.as_of_date else "OBSERVED_ONLY",
            )
        )

    session.flush()
    return {
        "index_code": fetch_res.index_code,
        "snapshot_id": snap.id,
        "status": snap.status,
        "row_count_accepted": snap.row_count_accepted,
        "unresolved_count": unresolved_cnt,
        "diff": diff_summary,
    }


def refresh_all_ten_indices(
    session: Session,
    constituent_source: IndexConstituentSource | None = None,
    *,
    ingestion_run_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Fetch and import constituent snapshots for all enabled Nifty indices with fault isolation."""
    src = constituent_source or NiftyIndicesConstituentAdapter()
    idx_defs = ensure_index_definitions(session)
    active_codes = list(idx_defs.keys())
    results: dict[str, Any] = {}
    failed_indices: list[str] = []

    for code in active_codes:
        idef = idx_defs[code]
        try:
            if isinstance(src, NiftyIndicesConstituentAdapter):
                fetched = src.fetch_constituents(
                    code,
                    csv_url=idef.csv_url or None,
                    allow_dynamic=not idef.is_core,
                )
            else:
                fetched = src.fetch_constituents(code)
            results[code] = import_index_snapshot(
                session,
                fetched,
                ingestion_run_id=ingestion_run_id,
                dry_run=dry_run,
            )
        except Exception as exc:
            failed_indices.append(code)
            results[code] = {"index_code": code, "status": "FAILED", "error": str(exc)}
            if not dry_run:
                session.add(
                    NseSwingDataQualityEvent(
                        run_id=ingestion_run_id,
                        dataset="index_constituents",
                        severity="ERROR",
                        quality_code="INDEX_MEMBERSHIP_PARSE_FAILED",
                        message=f"Failed refreshing {code}: {exc}. Previous verified snapshot preserved.",
                        source_name="niftyindices_official_csv",
                    )
                )

    session.flush()
    return {
        "configured_index_count": len(active_codes),
        "succeeded_count": len(active_codes) - len(failed_indices),
        "failed_indices": failed_indices,
        "dry_run": dry_run,
        "results": results,
    }


def resolve_provider_mappings(
    session: Session,
    master: InstrumentMasterSnapshot,
    *,
    ingestion_run_id: str | None = None,
) -> dict[str, Any]:
    """Dynamically map all enabled indices and canonical NSE_EQ universe to provider keys (ISIN-first)."""
    idx_defs = ensure_index_definitions(session)
    now_utc = datetime.now(timezone.utc)

    # 1. Index lookup tables from Upstox master
    index_records = [
        r for r in master.records
        if r.get("segment") == "NSE_INDEX" and r.get("instrument_type") == "INDEX"
    ]
    indices_mapped = 0
    for code, idx_def in idx_defs.items():
        meta = get_index_meta(code, idx_def)
        targets = {_norm_key(n) for n in (meta.get("master_match_names") or (idx_def.display_name, code))}
        matched_key = None
        for r in index_records:
            if _norm_key(r.get("name")) in targets or _norm_key(r.get("trading_symbol")) in targets:
                matched_key = str(r.get("instrument_key"))
                break
        if matched_key:
            idx_def.provider_instrument_key = matched_key
            indices_mapped += 1

    # 2. NSE_EQ equity + recognized non-equity trust lookup tables: ISIN-first, then controlled symbol+series
    eq_by_isin: dict[str, list[dict[str, Any]]] = {}
    eq_by_sym: dict[str, list[dict[str, Any]]] = {}
    for r in master.records:
        if r.get("segment") != "NSE_EQ":
            continue
        inst_type = str(r.get("instrument_type") or "").upper()
        if inst_type not in {"EQ", "BE", "BZ", "RR", "IV"}:
            continue
        isin = normalize_isin(r.get("isin"))
        sym = normalize_symbol(r.get("trading_symbol"))
        if isin:
            eq_by_isin.setdefault(isin, []).append(r)
        if sym:
            eq_by_sym.setdefault(sym, []).append(r)

    # Resolve every canonical instrument currently belonging to the active 10-index union
    active_members = get_active_universe_members(session)
    resolved_cnt = 0
    ambiguous_cnt = 0
    unresolved_cnt = 0

    for item in active_members:
        instr = session.get(NseSwingInstrument, item["instrument_id"])
        if instr is None:
            continue

        matches: list[dict[str, Any]] = []
        if instr.isin and instr.isin in eq_by_isin:
            matches = eq_by_isin[instr.isin]
        elif instr.trading_symbol in eq_by_sym:
            matches = [
                m for m in eq_by_sym[instr.trading_symbol]
                if not instr.isin or not normalize_isin(m.get("isin")) or normalize_isin(m.get("isin")) == instr.isin
            ]

        # Prefer exact EQ instrument_type if multiple series match same ISIN
        if len(matches) > 1:
            eq_only = [m for m in matches if str(m.get("instrument_type", "")).upper() == "EQ"]
            if len(eq_only) == 1:
                matches = eq_only

        if len(matches) == 1:
            m = matches[0]
            new_key = str(m.get("instrument_key"))
            old_key = instr.provider_instrument_key
            instr.provider_instrument_key = new_key
            instr.exchange_token = str(m.get("exchange_token") or "") or None
            if m.get("tick_size") is not None:
                try:
                    # Upstox master sometimes expresses tick_size in paise (e.g. 5.0 -> 0.05) or rupees
                    raw_tick = float(m["tick_size"])
                    tick_rs = raw_tick / 100.0 if raw_tick >= 1.0 else raw_tick
                    instr.tick_size = Decimal(str(round(max(0.01, tick_rs), 4)))
                except Exception:
                    instr.tick_size = Decimal("0.0500")
            if m.get("lot_size") is not None:
                try:
                    instr.lot_size = int(m["lot_size"])
                except Exception:
                    instr.lot_size = 1
            instr.last_master_seen_at = now_utc
            if str(instr.series or "").upper() in {"RR", "IV"}:
                instr.instrument_status = "UNSUPPORTED_ASSET_CLASS"
            else:
                instr.instrument_status = "ACTIVE"

            # Keep provider mapping audit trail when key changes or is new
            cur_map = session.scalar(
                select(NseSwingProviderMapping).where(
                    NseSwingProviderMapping.instrument_id == instr.id,
                    NseSwingProviderMapping.provider == master.provider,
                    NseSwingProviderMapping.valid_to.is_(None),
                )
            )
            if cur_map is None or cur_map.provider_instrument_key != new_key:
                if cur_map is not None:
                    cur_map.valid_to = now_utc
                session.add(
                    NseSwingProviderMapping(
                        instrument_id=instr.id,
                        provider=master.provider,
                        provider_instrument_key=new_key,
                        provider_segment=str(m.get("segment") or "NSE_EQ"),
                        provider_instrument_type=str(m.get("instrument_type") or "EQ"),
                        provider_symbol=str(m.get("trading_symbol") or instr.trading_symbol),
                        provider_isin=normalize_isin(m.get("isin")),
                        valid_from=now_utc,
                        last_verified_at=now_utc,
                        mapping_status="VERIFIED",
                        raw_master_version=master.checksum[:16],
                    )
                )
            else:
                cur_map.last_verified_at = now_utc
                cur_map.mapping_status = "VERIFIED"
            resolved_cnt += 1
        elif len(matches) > 1:
            ambiguous_cnt += 1
            instr.instrument_status = "REVIEW_REQUIRED"
            session.add(
                NseSwingProviderMapping(
                    instrument_id=instr.id,
                    provider=master.provider,
                    mapping_status="AMBIGUOUS",
                    raw_master_version=master.checksum[:16],
                )
            )
            session.add(
                NseSwingDataQualityEvent(
                    run_id=ingestion_run_id,
                    dataset="instrument_mapping",
                    instrument_id=instr.id,
                    symbol=instr.trading_symbol,
                    severity="WARNING",
                    quality_code="AMBIGUOUS_PROVIDER_MAPPING",
                    message=f"Multiple provider records ({len(matches)}) matched {instr.trading_symbol} / {instr.isin}.",
                    source_name=master.provider,
                )
            )
        else:
            unresolved_cnt += 1
            instr.instrument_status = "UNRESOLVED"
            session.add(
                NseSwingDataQualityEvent(
                    run_id=ingestion_run_id,
                    dataset="instrument_mapping",
                    instrument_id=instr.id,
                    symbol=instr.trading_symbol,
                    severity="WARNING",
                    quality_code="UNRESOLVED_INSTRUMENT",
                    message=f"Could not resolve provider key for {instr.trading_symbol} (ISIN={instr.isin}).",
                    source_name=master.provider,
                )
            )

    session.flush()
    return {
        "provider": master.provider,
        "master_checksum": master.checksum[:16],
        "indices_mapped": indices_mapped,
        "indices_total": len(idx_defs),
        "stocks_resolved": resolved_cnt,
        "stocks_ambiguous": ambiguous_cnt,
        "stocks_unresolved": unresolved_cnt,
    }


def get_active_universe_members(session: Session) -> list[dict[str, Any]]:
    """Return the deduplicated union of the 10 active index snapshots, preserving ALL memberships per stock."""
    idx_defs = ensure_index_definitions(session)
    id_to_code = {v.id: k for k, v in idx_defs.items()}

    active_snaps = session.scalars(
        select(NseSwingIndexSnapshot).where(
            NseSwingIndexSnapshot.index_id.in_(list(id_to_code.keys())),
            NseSwingIndexSnapshot.is_active.is_(True),
        )
    ).all()
    if not active_snaps:
        return []

    snap_ids = [s.id for s in active_snaps]
    const_rows = session.scalars(
        select(NseSwingIndexConstituent).where(NseSwingIndexConstituent.snapshot_id.in_(snap_ids))
    ).all()

    instr_ids = {r.instrument_id for r in const_rows if r.instrument_id}
    instr_map = {
        i.id: i
        for i in session.scalars(select(NseSwingInstrument).where(NseSwingInstrument.id.in_(instr_ids))).all()
    } if instr_ids else {}

    dedup: dict[str, dict[str, Any]] = {}
    for row in const_rows:
        code = id_to_code.get(row.index_id, "")
        if not code:
            continue
        if row.instrument_id and row.instrument_id in instr_map:
            instr = instr_map[row.instrument_id]
            entry = dedup.get(instr.id)
            if entry is None:
                entry = {
                    "instrument_id": instr.id,
                    "symbol": instr.trading_symbol,
                    "source_symbol": instr.source_symbol or row.source_symbol,
                    "company_name": instr.company_name,
                    "isin": instr.isin,
                    "series": instr.series,
                    "security_type": instr.security_type or "MAINBOARD_EQUITY",
                    "industry": instr.industry or row.industry,
                    "provider_instrument_key": instr.provider_instrument_key,
                    "tick_size": float(instr.tick_size) if instr.tick_size else 0.05,
                    "lot_size": instr.lot_size or 1,
                    "instrument_status": instr.instrument_status,
                    "memberships": [],
                }
                dedup[instr.id] = entry
            if code not in entry["memberships"]:
                entry["memberships"].append(code)
            if not entry["industry"] and row.industry:
                entry["industry"] = row.industry

    # Also retain unresolved constituent rows so zero members vanish silently!
    for row in const_rows:
        if row.instrument_id is None:
            code = id_to_code.get(row.index_id, "")
            ukey = f"UNRESOLVED:{normalize_symbol(row.source_symbol)}:{row.source_isin or ''}"
            entry = dedup.get(ukey)
            if entry is None:
                entry = {
                    "instrument_id": None,
                    "symbol": normalize_symbol(row.source_symbol),
                    "source_symbol": row.source_symbol,
                    "company_name": row.source_company_name or row.source_symbol,
                    "isin": row.source_isin,
                    "series": row.source_series or "UNKNOWN",
                    "industry": row.industry,
                    "provider_instrument_key": None,
                    "tick_size": 0.05,
                    "lot_size": 1,
                    "instrument_status": "UNRESOLVED_INSTRUMENT",
                    "memberships": [],
                }
                dedup[ukey] = entry
            if code and code not in entry["memberships"]:
                entry["memberships"].append(code)

    out = list(dedup.values())
    for item in out:
        item["memberships"] = _sort_index_codes(item["memberships"])
    out.sort(key=lambda x: x["symbol"])
    return out


def resolve_primary_benchmark(
    member: dict[str, Any],
    all_members: list[dict[str, Any]],
    *,
    min_peers: int = 3,
) -> dict[str, Any]:
    """Resolve primary sector/peer benchmark following Section 0.2 comparator hierarchy:
    1. Selected Sector Index (if member of 1+ sector indices, tie-broken by official industry)
    2. Equal-weight in-universe Synthetic Peer Basket (>=3 valid peers in same industry inside the 10-index union)
    3. Broad Parent-Index Proxy clearly marked `PARENT_INDEX_PROXY` (caps sector score at 8/15).
    """
    memberships: list[str] = list(member.get("memberships") or [])
    industry = (member.get("industry") or "").strip()
    ind_upper = industry.upper()

    all_sector_codes = SECTOR_INDEX_CODES | get_catalog_sector_index_codes()
    sector_memberships = [m for m in memberships if m in all_sector_codes]
    if len(sector_memberships) == 1:
        return {
            "primary_benchmark_id": sector_memberships[0],
            "benchmark_type": "SECTOR_INDEX",
            "secondary_benchmarks": [m for m in memberships if m != sector_memberships[0]],
            "peer_symbols": [],
            "mapping_reason": f"Member of official selected sector index {sector_memberships[0]}",
            "is_proxy": False,
        }
    if len(sector_memberships) > 1:
        preferred = INDUSTRY_TO_SECTOR_INDEX.get(ind_upper)
        chosen = preferred if preferred in sector_memberships else sector_memberships[0]
        return {
            "primary_benchmark_id": chosen,
            "benchmark_type": "SECTOR_INDEX",
            "secondary_benchmarks": [m for m in memberships if m != chosen],
            "peer_symbols": [],
            "mapping_reason": f"Resolved multi-sector membership ({', '.join(sector_memberships)}) via industry '{industry or 'default'}'",
            "is_proxy": False,
        }

    # Tier 2: In-universe Synthetic Peer Basket by industry (strictly within the 10-index union!)
    if industry:
        peers = [
            m["symbol"]
            for m in all_members
            if m.get("instrument_id") and (m.get("industry") or "").strip().upper() == ind_upper and m["symbol"] != member["symbol"]
        ]
        if len(peers) >= min_peers:
            basket_id = f"PEER_BASKET:{re.sub(r'[^A-Z0-9]+', '_', ind_upper).strip('_')}"
            return {
                "primary_benchmark_id": basket_id,
                "benchmark_type": "SYNTHETIC_PEER_BASKET",
                "secondary_benchmarks": memberships,
                "peer_symbols": sorted(peers),
                "mapping_reason": f"Equal-weight in-universe synthetic peer basket for industry '{industry}' ({len(peers)} valid peers)",
                "is_proxy": False,
            }

    # Tier 3: Parent-Index Proxy (broad-market index clearly disclosed as proxy, NOT sector outperformance!)
    broad_priority = ("NIFTY_50", "NIFTY_NEXT_50", "NIFTY_MIDCAP_150", "NIFTY_SMALLCAP_250")
    parent = next((b for b in broad_priority if b in memberships), memberships[0] if memberships else "NIFTY_50")
    return {
        "primary_benchmark_id": parent,
        "benchmark_type": "PARENT_INDEX_PROXY",
        "secondary_benchmarks": [m for m in memberships if m != parent],
        "peer_symbols": [],
        "mapping_reason": f"Fewer than {min_peers} in-universe industry peers for '{industry or 'Unclassified'}'; using broad parent index {parent} as proxy (sector score capped at 8/15).",
        "is_proxy": True,
    }


def get_universe_summary(session: Session) -> dict[str, Any]:
    """Return Phase 1 universe summary: all enabled indices, snapshots, deduplicated total, unresolved count."""
    idx_defs = ensure_index_definitions(session)
    members = get_active_universe_members(session)
    per_index: list[dict[str, Any]] = []
    raw_membership_rows = 0

    for code, idef in idx_defs.items():
        snap = session.scalar(
            select(NseSwingIndexSnapshot)
            .where(NseSwingIndexSnapshot.index_id == idef.id, NseSwingIndexSnapshot.is_active.is_(True))
            .order_by(NseSwingIndexSnapshot.observed_at.desc())
        )
        accepted = snap.row_count_accepted if snap else 0
        raw_membership_rows += accepted
        meta = get_index_meta(code, idef)
        per_index.append({
            "index_code": code,
            "display_name": idef.display_name,
            "index_kind": idef.index_kind,
            "is_core": bool(idef.is_core),
            "is_benchmark_locked": code == "NIFTY_50",
            "is_enabled": bool(idef.is_enabled),
            "csv_url": idef.csv_url or meta.get("csv_url") or None,
            "onboarded_date": idef.onboarded_date.isoformat() if idef.onboarded_date else None,
            "provider_instrument_key": idef.provider_instrument_key,
            "has_active_snapshot": snap is not None,
            "snapshot_id": snap.id if snap else None,
            "as_of_date": snap.as_of_date.isoformat() if snap and snap.as_of_date else None,
            "observed_at": snap.observed_at.isoformat() if snap else None,
            "source_name": snap.source_name if snap else None,
            "checksum": snap.source_checksum[:16] if snap else None,
            "constituent_count": accepted,
            "status": snap.status if snap else "MISSING",
        })

    resolved_count = sum(1 for m in members if m.get("provider_instrument_key"))
    unresolved_count = sum(1 for m in members if not m.get("provider_instrument_key"))
    unsupported_asset_class_count = sum(
        1 for m in members if str(m.get("instrument_status") or "").upper() == "UNSUPPORTED_ASSET_CLASS" or str(m.get("series") or "").upper() in {"RR", "IV"}
    )
    multi_index_overlap = sum(1 for m in members if len(m.get("memberships") or []) > 1)

    return {
        "configured_index_count": len(idx_defs),
        "active_snapshots_count": sum(1 for i in per_index if i["has_active_snapshot"]),
        "raw_membership_rows": raw_membership_rows,
        "deduplicated_unique_count": len(members),
        "resolved_provider_count": resolved_count,
        "unresolved_count": unresolved_count,
        "unsupported_asset_class_count": unsupported_asset_class_count,
        "multi_index_overlap_count": multi_index_overlap,
        "indices": per_index,
    }


def list_index_catalog_with_status(
    session: Session,
    *,
    search: str | None = None,
    index_kind: str | None = None,
) -> list[dict[str, Any]]:
    """Return searchable official Nifty Index catalog merged with current DB enabled/snapshot status."""
    ensure_index_definitions(session)
    db_defs = {
        row.code: row
        for row in session.scalars(select(NseSwingIndexDefinition)).all()
    }
    snap_counts: dict[str, int] = {}
    for idef in db_defs.values():
        snap = session.scalar(
            select(NseSwingIndexSnapshot)
            .where(NseSwingIndexSnapshot.index_id == idef.id, NseSwingIndexSnapshot.is_active.is_(True))
            .order_by(NseSwingIndexSnapshot.observed_at.desc())
        )
        if snap is not None:
            snap_counts[idef.code] = int(snap.row_count_accepted or 0)

    catalog = load_index_catalog()
    all_codes = _sort_index_codes(list(set(catalog.keys()) | set(db_defs.keys())))
    q = (search or "").strip().lower()
    kind_f = (index_kind or "").strip().upper()

    out: list[dict[str, Any]] = []
    for code in all_codes:
        idef = db_defs.get(code)
        meta = get_index_meta(code, idef)
        kind_val = str(meta["index_kind"]).upper()
        if kind_f and kind_f != "ALL" and kind_val != kind_f:
            continue
        haystack = f"{code} {meta['display_name']} {kind_val} {meta.get('description', '')}".lower()
        if q and q not in haystack:
            continue
        out.append({
            "index_code": code,
            "display_name": meta["display_name"],
            "index_kind": kind_val,
            "description": meta.get("description") or "",
            "csv_url": (idef.csv_url if idef and idef.csv_url else meta.get("csv_url")) or "",
            "is_core": bool(meta.get("is_core", False)),
            "is_benchmark_locked": code == "NIFTY_50",
            "is_added": idef is not None,
            "is_enabled": bool(idef.is_enabled) if idef is not None else False,
            "constituent_count": snap_counts.get(code, 0),
            "provider_instrument_key": idef.provider_instrument_key if idef else None,
            "onboarded_date": idef.onboarded_date.isoformat() if idef and idef.onboarded_date else None,
        })
    return out


def _try_resolve_master_from_local_cache(session: Session) -> dict[str, Any] | None:
    """Resolve index & net-new stock provider keys from local Upstox NSE.json.gz cache without rate-limit hits."""
    from pathlib import Path
    import gzip
    import hashlib

    cache_path = Path(__file__).resolve().parents[3] / ".cache" / "NSE.json.gz"
    if not cache_path.exists():
        return None
    raw = cache_path.read_bytes()
    records = json.loads(gzip.decompress(raw).decode("utf-8"))
    if not isinstance(records, list):
        return None
    snap = InstrumentMasterSnapshot(
        provider="upstox",
        source_uri=str(cache_path),
        observed_at=datetime.now(timezone.utc),
        checksum=hashlib.sha256(raw).hexdigest(),
        records=records,
    )
    return resolve_provider_mappings(session, snap)


def add_or_enable_index(
    session: Session,
    *,
    index_code: str,
    display_name: str | None = None,
    index_kind: str | None = None,
    csv_url: str | None = None,
    fetch_constituents_now: bool = True,
    constituent_source: IndexConstituentSource | None = None,
    experimental_opt_in: bool = False,
) -> dict[str, Any]:
    """Add or re-enable an official NSE Nifty index (from catalog or validated niftyindices.com CSV URL).

    Performs live CSV dry-run validation BEFORE mutating the active universe so broken URLs never
    corrupt the database, resolves Upstox instrument keys from cached master, and returns exact
    overlap & net-new stock counts.
    """
    code = re.sub(r"[^A-Z0-9_]+", "_", str(index_code or "").strip().upper()).strip("_")
    if not re.match(r"^[A-Z0-9_]{3,48}$", code):
        raise ValueError("index_code must be 3–48 uppercase alphanumeric/underscore characters.")

    if code not in ALLOWED_INDICES and not experimental_opt_in:
        raise ValueError(
            f"Canonical 10-index universe lock active: '{code}' is outside the 10 core Nifty indices. "
            f"Pass experimental_opt_in=True to explicitly opt in as an experimental universe addition."
        )

    catalog = load_index_catalog()
    in_catalog = code in catalog
    cat_meta = catalog.get(code) or {}

    eff_display = (display_name or cat_meta.get("display_name") or code.replace("_", " ").title()).strip()
    eff_kind = (index_kind or cat_meta.get("index_kind") or "BROAD_MARKET").strip().upper()
    if eff_kind not in {"BROAD_MARKET", "SECTOR", "THEMATIC", "STRATEGY"}:
        raise ValueError("index_kind must be one of BROAD_MARKET, SECTOR, THEMATIC, STRATEGY.")
    eff_url = (csv_url or cat_meta.get("csv_url") or "").strip()

    if not in_catalog and not eff_url:
        raise ValueError(f"Index '{code}' is not in the built-in catalog; supply a valid official niftyindices.com CSV URL.")
    if eff_url and not eff_url.lower().startswith("https://"):
        raise ValueError("Custom csv_url must use https://")
    if not in_catalog and "niftyindices.com" not in eff_url.lower():
        raise ValueError("Custom index csv_url must point to official niftyindices.com constituent CSV.")

    # Capture existing active universe ISINs before import to compute exact overlap & net-new count
    before_members = get_active_universe_members(session)
    before_isins = {m.get("isin") or m.get("symbol") for m in before_members}

    # Live fetch & schema validation BEFORE inserting/enabling definition
    fetched: ConstituentFetchResult | None = None
    if fetch_constituents_now:
        src = constituent_source or NiftyIndicesConstituentAdapter()
        if isinstance(src, NiftyIndicesConstituentAdapter):
            fetched = src.fetch_constituents(code, csv_url=eff_url or None, allow_dynamic=True)
        else:
            fetched = src.fetch_constituents(code)
        if not fetched.rows:
            raise ValueError(f"Official CSV for {code} returned zero valid constituent rows.")

    ensure_index_definitions(session)
    rec = session.scalar(select(NseSwingIndexDefinition).where(NseSwingIndexDefinition.code == code))
    today_d = date.today()
    if rec is None:
        rec = NseSwingIndexDefinition(
            code=code,
            display_name=eff_display,
            index_kind=eff_kind,
            exchange="NSE",
            csv_url=eff_url or None,
            is_core=(code in ALLOWED_INDICES),
            onboarded_date=today_d,
            is_enabled=True,
        )
        session.add(rec)
    else:
        rec.display_name = eff_display
        rec.index_kind = eff_kind
        if eff_url:
            rec.csv_url = eff_url
        if rec.onboarded_date is None:
            rec.onboarded_date = today_d
        rec.is_enabled = True
    session.flush()

    import_res: dict[str, Any] | None = None
    if fetched is not None:
        import_res = import_index_snapshot(session, fetched)

    master_res: dict[str, Any] | None = None
    try:
        master_res = _try_resolve_master_from_local_cache(session)
    except Exception as exc:
        logger.debug("Local master cache resolution note for %s: %s", code, exc)

    after_members = get_active_universe_members(session)
    after_isins = {m.get("isin") or m.get("symbol") for m in after_members}
    net_new_count = len(after_isins - before_isins)
    constituents_in_index = len(fetched.rows) if fetched is not None else int((import_res or {}).get("row_count_accepted") or 0)
    overlap_count = max(0, constituents_in_index - net_new_count)
    summary = get_universe_summary(session)

    return {
        "index_code": code,
        "display_name": rec.display_name,
        "index_kind": rec.index_kind,
        "is_enabled": True,
        "onboarded_date": rec.onboarded_date.isoformat() if rec.onboarded_date else None,
        "provider_instrument_key": rec.provider_instrument_key,
        "constituents_imported": constituents_in_index,
        "overlap_with_existing_universe": overlap_count,
        "net_new_instruments_added": net_new_count,
        "import_result": import_res,
        "master_mapping_result": master_res,
        "configured_index_count": summary["configured_index_count"],
        "deduplicated_unique_count": summary["deduplicated_unique_count"],
        "pit_honesty_note": (
            f"Onboarded {today_d.isoformat()}. Historical PIT backtests prior to verified snapshot history "
            f"continue to enforce Track D PIT rules and never back-apply newly added constituents."
        ),
    }


def disable_or_remove_index(session: Session, index_code: str) -> dict[str, Any]:
    """Soft-disable/remove a non-benchmark index while preserving all historical snapshots and scans."""
    code = str(index_code or "").strip().upper()
    if code == "NIFTY_50":
        raise ValueError("NIFTY_50 is the core market-regime benchmark and cannot be removed.")
    ensure_index_definitions(session)
    rec = session.scalar(select(NseSwingIndexDefinition).where(NseSwingIndexDefinition.code == code))
    if rec is None:
        raise ValueError(f"Index '{code}' not found in registry.")
    rec.is_enabled = False
    session.flush()
    summary = get_universe_summary(session)
    return {
        "index_code": code,
        "display_name": rec.display_name,
        "is_enabled": False,
        "historical_snapshots_preserved": True,
        "configured_index_count": summary["configured_index_count"],
        "deduplicated_unique_count": summary["deduplicated_unique_count"],
    }
