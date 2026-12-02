"""Phase 4 News, Catalysts, F&O Positioning & Complete Stock Research Orchestrator (Sections 11–16).

Guarantees:
- Evaluates EVERY unique constituent of the locked 10-index NSE union (including rejected/blocked/incomplete stocks).
- Isolated per-source ingestion with secret redaction, quarantine, checksums, and honest `NOT_CONFIGURED` reporting.
- Batched O(1) SQL reads (zero N+1 queries) across Phase 1, Phase 2, Phase 3, and Phase 4 tables.
- Checkpointed batch commits with idempotent worker crash/resume recovery (zero duplicate events/deals/reports).
- Preserves original Phase 3 provisional `/90` ScreeningRun untouched and creates a new superseding final `/100` run.
- Persists immutable 17-section `ResearchReportSnapshot` + Section 21 Phase 5 handoff payload for every stock.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.market_features.contracts import FeatureRunStatus
from app.market_features.data_access import load_point_in_time_universe
from app.market_features.models import (
    FeatureCalculationRun,
    IndexDailyFeatureSnapshot,
    MarketBreadthSnapshot,
    MarketRegimeSnapshot,
    StockDailyFeatureSnapshot,
    SupportResistanceReferenceLevel,
)
from app.research.calendar_clearance import compute_exposed_session, evaluate_event_calendar_clearance
from app.research.chart_insights import (
    compute_anchored_vwap_insight,
    compute_estimated_volume_profile_insight,
    compute_fibonacci_extensions_insight,
    compute_obv_and_rsi_divergences,
)
from app.research.config import Phase4Config, load_phase4_config
from app.research.contracts import (
    ClearanceState,
    DEFAULT_SOURCE_REGISTRY_SPECS,
    EventStatus,
    FnoQuadrant,
    Phase5HandoffAction,
    ResearchRunStatus,
    ReviewStatus,
    SourceStatus,
    SourceTier,
)
from app.research.deals_governance import (
    analyze_stock_deals,
    evaluate_governance_and_restrictions,
    ingest_bulk_block_deals,
)
from app.research.fno_positioning import evaluate_stock_fno_positioning
from app.research.models import (
    ResearchBulkBlockDeal,
    ResearchChartInsight,
    ResearchCorporateCalendar,
    ResearchEventClearance,
    ResearchEventCluster,
    ResearchEventEvidence,
    ResearchEventRevision,
    ResearchFnoContractObservation,
    ResearchMwplBanSnapshot,
    ResearchOptionChainSnapshot,
    ResearchOptionChainStrike,
    ResearchParticipantDerivativesContext,
    ResearchReportSnapshot,
    ResearchRestrictionSnapshot,
    ResearchRun,
    ResearchRunCheckpoint,
    ResearchSourceFetchRun,
    ResearchSourceItem,
    ResearchSourceRegistry,
    ScreeningCatalystPositioningComponent,
)
from app.research.news_events import ingest_announcement_items
from app.research.scoring import compute_phase4_category_and_clearance, resolve_phase5_handoff_action
from app.research.sources import (
    ResearchSourceAdapter,
    SourceFetchResult,
    UnconfiguredSourceAdapter,
    build_official_nse_archive_adapters,
    compute_content_hash,
    parse_nse_udiff_fo_bhavcopy_rows,
    record_source_fetch_run,
    redact_secrets,
    sync_source_registry,
)
from app.screening.contracts import ScreeningRunStatus
from app.screening.models import (
    ScreeningRun,
    StockScreeningReason,
    StockScreeningResult,
    StockScreeningScoreComponent,
)
from app.screening.service import ScreeningOrchestratorService
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.models import (
    NseSwingDailyStockBar,
    NseSwingDerivativesDaily,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingSurveillanceDaily,
)
from app.storage.database import SessionLocal

logger = logging.getLogger("market_lab.research")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _f(v: Decimal | float | None) -> float | None:
    return float(v) if v is not None else None


def _dec(v: Any) -> Decimal | None:
    if v is None:
        return None
    return Decimal(str(v))


class ResearchOrchestratorService:
    """Orchestrates full-universe Phase 4 source ingestion, catalyst/F&O/deal analysis, 17-section reports & /100 scoring."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker | None = None,
        cfg: Phase4Config | None = None,
        batch_size: int = 100,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._cfg = cfg or load_phase4_config()
        self._batch_size = max(10, batch_size)

    def _ingest_sources_isolated(
        self,
        session: Session,
        *,
        session_date: date,
        adapters: dict[str, ResearchSourceAdapter],
        universe_by_symbol: dict[str, dict[str, Any]],
        universe_by_isin: dict[str, dict[str, Any]],
        universe_by_alias: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Run every registered source independently with failure isolation and honest status reporting."""
        registry = sync_source_registry(session, config_version=self._cfg.version)
        source_summary: dict[str, dict[str, Any]] = {}
        ingestion_stats: dict[str, int] = {
            "source_items_ingested": 0,
            "events_clusters_created": 0,
            "events_revisions_created": 0,
            "events_deduped": 0,
            "quarantined_items": 0,
            "injection_hits": 0,
            "calendar_rows_ingested": 0,
            "fno_contracts_ingested": 0,
            "option_chains_ingested": 0,
            "participant_rows_ingested": 0,
            "mwpl_rows_ingested": 0,
            "deals_ingested": 0,
            "deals_revisions": 0,
        }

        for code, reg in registry.items():
            adapter = adapters.get(code)
            if adapter is None:
                adapter = UnconfiguredSourceAdapter(
                    code,
                    status=SourceStatus.NOT_CONFIGURED.value,
                    reason=f"{reg.source_name} ({reg.license_status}) is not configured in this environment.",
                )
            try:
                fetch_res = adapter.fetch(session_date)
            except Exception as exc:
                # Source outage / parser crash is strictly isolated to this feed!
                safe_err = redact_secrets(f"{type(exc).__name__}: {exc}")
                logger.warning("Phase 4 source %s failed cleanly: %s", code, safe_err)
                fetch_res = SourceFetchResult(
                    source_code=code,
                    session_date=session_date,
                    status=SourceStatus.PARSE_FAILED.value,
                    records=[],
                    is_complete=False,
                    error_category=type(exc).__name__,
                    error_detail=safe_err,
                )

            # Parse/ingest payload by source code
            if fetch_res.records:
                try:
                    if code in {"NSE_ANNOUNCEMENTS", "BSE_CORPORATE_FILINGS", "ISSUER_INVESTOR_RELATIONS", "LICENSED_SECONDARY_NEWS"}:
                        fetch_run = record_source_fetch_run(session, fetch_res)
                        st = ingest_announcement_items(
                            session,
                            source_code=code,
                            source_tier=reg.source_tier,
                            fetch_run_id=fetch_run.id,
                            raw_items=fetch_res.records,
                            universe_by_symbol=universe_by_symbol,
                            universe_by_isin=universe_by_isin,
                            alias_to_symbol={k.upper(): v["symbol"] for k, v in universe_by_alias.items()},
                            cfg=self._cfg,
                        )
                        fetch_run.quarantined_rows += st["quarantined"]
                        ingestion_stats["source_items_ingested"] += st["ingested"]
                        ingestion_stats["events_clusters_created"] += st["clusters_created"]
                        ingestion_stats["events_revisions_created"] += st["revisions_created"]
                        ingestion_stats["events_deduped"] += st["deduped"]
                        ingestion_stats["quarantined_items"] += st["quarantined"]
                        ingestion_stats["injection_hits"] += st["injection_hits"]
                    elif code in {"NSE_FINANCIAL_RESULTS", "BSE_FINANCIAL_RESULTS", "NSE_BOARD_MEETINGS", "NSE_CORPORATE_ACTIONS"}:
                        fetch_run = record_source_fetch_run(session, fetch_res)
                        cal_cnt = self._persist_calendar_records(
                            session, source_code=code, records=fetch_res.records, universe_by_symbol=universe_by_symbol
                        )
                        ingestion_stats["calendar_rows_ingested"] += cal_cnt
                    elif code == "NSE_FO_UDIFF_BHAVCOPY":
                        valid_rows, bad_rows = parse_nse_udiff_fo_bhavcopy_rows(fetch_res.records)
                        fetch_res.quarantined_records.extend(bad_rows)
                        fetch_res.records = valid_rows
                        fetch_run = record_source_fetch_run(session, fetch_res)
                        fno_cnt = self._persist_fno_observations(
                            session,
                            session_date=session_date,
                            source_code=code,
                            source_checksum=fetch_res.checksum,
                            rows=valid_rows,
                            universe_by_symbol=universe_by_symbol,
                        )
                        ingestion_stats["fno_contracts_ingested"] += fno_cnt
                        ingestion_stats["quarantined_items"] += len(bad_rows)
                    elif code == "NSE_OPTION_CHAIN":
                        fetch_run = record_source_fetch_run(session, fetch_res)
                        oc_cnt = self._persist_option_chains(
                            session,
                            session_date=session_date,
                            source_code=code,
                            records=fetch_res.records,
                            universe_by_symbol=universe_by_symbol,
                        )
                        ingestion_stats["option_chains_ingested"] += oc_cnt
                    elif code == "NSE_FO_PARTICIPANT_OI":
                        fetch_run = record_source_fetch_run(session, fetch_res)
                        p_cnt = self._persist_participant_oi(
                            session,
                            session_date=session_date,
                            source_code=code,
                            source_checksum=fetch_res.checksum,
                            records=fetch_res.records,
                            published_at=fetch_res.published_at,
                        )
                        ingestion_stats["participant_rows_ingested"] += p_cnt
                    elif code == "NSE_MWPL_BAN_LIST":
                        fetch_run = record_source_fetch_run(session, fetch_res)
                        m_cnt = self._persist_mwpl_ban(
                            session,
                            session_date=session_date,
                            source_code=code,
                            source_checksum=fetch_res.checksum,
                            parser_version=fetch_res.parser_version,
                            records=fetch_res.records,
                            universe_by_symbol=universe_by_symbol,
                        )
                        ingestion_stats["mwpl_rows_ingested"] += m_cnt
                    elif code == "NSE_BULK_BLOCK_DEALS":
                        fetch_run = record_source_fetch_run(session, fetch_res)
                        dst = ingest_bulk_block_deals(
                            session,
                            source_code=code,
                            raw_deals=fetch_res.records,
                            universe_by_symbol=universe_by_symbol,
                            source_checksum=fetch_res.checksum,
                        )
                        fetch_run.quarantined_rows += dst["quarantined"]
                        ingestion_stats["deals_ingested"] += dst["inserted"]
                        ingestion_stats["deals_revisions"] += dst["revisions"]
                        ingestion_stats["quarantined_items"] += dst["quarantined"]
                    else:
                        fetch_run = record_source_fetch_run(session, fetch_res)
                except Exception as parse_exc:
                    safe_err = redact_secrets(f"PARSE_ERROR: {type(parse_exc).__name__}: {parse_exc}")
                    logger.warning("Phase 4 parser failed for %s: %s", code, safe_err)
                    fetch_res.status = SourceStatus.PARSE_FAILED.value
                    fetch_res.is_complete = False
                    fetch_res.error_category = "PARSE_FAILED"
                    fetch_res.error_detail = safe_err
                    fetch_run = record_source_fetch_run(session, fetch_res)
            else:
                fetch_run = record_source_fetch_run(session, fetch_res)

            source_summary[code] = {
                "fetch_run_id": fetch_run.id,
                "source_name": reg.source_name,
                "source_tier": reg.source_tier,
                "source_kind": reg.source_kind,
                "required_for_clearance": reg.required_for_clearance,
                "license_status": reg.license_status,
                "status": fetch_run.status,
                "is_complete": fetch_run.is_complete,
                "received_rows": fetch_run.received_rows,
                "quarantined_rows": fetch_run.quarantined_rows,
                "checksum": fetch_run.checksum,
                "parser_version": fetch_run.parser_version,
                "error_detail": fetch_run.redacted_error_detail,
                "freshness_sla_minutes": reg.freshness_sla_minutes,
                "fetched_at": fetch_run.fetch_finished_at.isoformat() if fetch_run.fetch_finished_at else None,
            }

        session.flush()
        return {"sources": source_summary, "stats": ingestion_stats}

    def _persist_calendar_records(
        self,
        session: Session,
        *,
        source_code: str,
        records: list[dict[str, Any]],
        universe_by_symbol: dict[str, dict[str, Any]],
    ) -> int:
        count = 0
        for r in records:
            sym = str(r.get("symbol") or "").strip().upper()
            member = universe_by_symbol.get(sym)
            if member is None:
                continue
            s_raw = r["scheduled_date"]
            s_dt = s_raw if isinstance(s_raw, date) else date.fromisoformat(str(s_raw)[:10])
            t_ist = r.get("scheduled_time_ist")
            exposed = compute_exposed_session(s_dt, t_ist)
            etype = str(r.get("event_type") or "BOARD_MEETING_SCHEDULED").upper()
            purpose = str(r.get("purpose") or "")
            precision = str(r.get("precision") or "DATE_ONLY").upper()
            cal_status = str(r.get("calendar_status") or "SCHEDULED").upper()

            # Check existing calendar event for idempotency or revision/cancellation lineage
            existing = session.scalar(
                select(ResearchCorporateCalendar).where(
                    ResearchCorporateCalendar.security_id == member["instrument_id"],
                    ResearchCorporateCalendar.source_code == source_code,
                    ResearchCorporateCalendar.event_type == etype,
                    ResearchCorporateCalendar.scheduled_date == s_dt,
                    ResearchCorporateCalendar.calendar_status == cal_status,
                )
            )
            if existing is not None:
                continue

            # If this is a revision or cancellation of an earlier active date for the same security+event_type:
            if cal_status in {"CANCELLED", "REVISED"} or r.get("supersedes_date"):
                prior_q = select(ResearchCorporateCalendar).where(
                    ResearchCorporateCalendar.security_id == member["instrument_id"],
                    ResearchCorporateCalendar.event_type == etype,
                    ResearchCorporateCalendar.calendar_status.in_(["SCHEDULED", "REVISED"]),
                )
                if r.get("supersedes_date"):
                    sup_d = r["supersedes_date"]
                    if isinstance(sup_d, str):
                        sup_d = date.fromisoformat(sup_d[:10])
                    prior_q = prior_q.where(ResearchCorporateCalendar.scheduled_date == sup_d)
                priors = session.scalars(prior_q).all()
            else:
                priors = []

            new_rec = ResearchCorporateCalendar(
                security_id=member["instrument_id"],
                symbol=sym,
                source_code=source_code,
                event_type=etype,
                purpose=purpose[:512],
                scheduled_date=s_dt,
                scheduled_time_ist=t_ist,
                effective_exposed_session=exposed,
                precision=precision,
                calendar_status=cal_status,
                source_url=r.get("source_url"),
                confidence=float(r.get("confidence", 1.0)),
            )
            session.add(new_rec)
            session.flush()
            for p in priors:
                p.calendar_status = "CANCELLED" if cal_status == "CANCELLED" else "SUPERSEDED"
                p.superseded_by_id = new_rec.id
            count += 1
        session.flush()
        return count

    def _persist_fno_observations(
        self,
        session: Session,
        *,
        session_date: date,
        source_code: str,
        source_checksum: str | None,
        rows: list[dict[str, Any]],
        universe_by_symbol: dict[str, dict[str, Any]],
    ) -> int:
        count = 0
        obs_dates = set()
        for row in rows:
            od = row.get("session_date")
            if isinstance(od, str):
                obs_dates.add(date.fromisoformat(od[:10]))
            elif isinstance(od, date):
                obs_dates.add(od)
            else:
                obs_dates.add(session_date)
        existing_keys = set(
            session.execute(
                select(
                    ResearchFnoContractObservation.security_id,
                    ResearchFnoContractObservation.session_date,
                    ResearchFnoContractObservation.expiry_date,
                    ResearchFnoContractObservation.contract_type,
                ).where(ResearchFnoContractObservation.session_date.in_(obs_dates))
            ).all()
        ) if obs_dates else set()

        for row in rows:
            sym = row["symbol"]
            member = universe_by_symbol.get(sym)
            if member is None:
                continue
            exp_dt = row["expiry_date"]
            ctype = row.get("contract_type", "FUTSTK")
            obs_date = row.get("session_date")
            if isinstance(obs_date, str):
                obs_date = date.fromisoformat(obs_date[:10])
            elif not isinstance(obs_date, date):
                obs_date = session_date

            k = (member["instrument_id"], obs_date, exp_dt, ctype)
            if k in existing_keys:
                continue
            existing_keys.add(k)

            spot_c = _dec(row.get("spot_close")) or _dec(row["futures_close"])
            fut_c = _dec(row["futures_close"])
            assert spot_c is not None and fut_c is not None
            oi_u = int(row["open_interest_units"])
            lot = int(row["lot_size"])
            dte = (exp_dt - obs_date).days
            session.add(
                ResearchFnoContractObservation(
                    security_id=member["instrument_id"],
                    symbol=sym,
                    session_date=obs_date,
                    contract_id=row["contract_id"],
                    contract_type=ctype,
                    expiry_date=exp_dt,
                    expiry_tier="NEAR_MONTH" if dte <= 35 else "NEXT_MONTH",
                    days_to_expiry=dte,
                    lot_size=lot,
                    lot_size_version=row.get("lot_size_version", "effective_dated"),
                    spot_close=spot_c.quantize(Decimal("0.0001")),
                    futures_open=_dec(row.get("futures_open")),
                    futures_high=_dec(row.get("futures_high")),
                    futures_low=_dec(row.get("futures_low")),
                    futures_close=fut_c.quantize(Decimal("0.0001")),
                    open_interest_units=oi_u,
                    open_interest_contracts=oi_u // lot,
                    futures_volume=int(row.get("futures_volume") or 0),
                    quadrant=FnoQuadrant.NEUTRAL_OR_AMBIGUOUS.value,
                    source_code=source_code,
                    source_checksum=source_checksum,
                )
            )
            count += 1
        session.flush()
        return count

    def _persist_option_chains(
        self,
        session: Session,
        *,
        session_date: date,
        source_code: str,
        records: list[dict[str, Any]],
        universe_by_symbol: dict[str, dict[str, Any]],
    ) -> int:
        count = 0
        for r in records:
            sym = str(r.get("symbol") or "").strip().upper()
            member = universe_by_symbol.get(sym)
            if member is None:
                continue
            exp_raw = r["expiry_date"]
            exp_dt = exp_raw if isinstance(exp_raw, date) else date.fromisoformat(str(exp_raw)[:10])
            snap_dt = r.get("snapshot_at")
            if isinstance(snap_dt, str):
                snap_dt = datetime.fromisoformat(snap_dt.replace("Z", "+00:00"))
            elif not isinstance(snap_dt, datetime):
                snap_dt = _utcnow()

            snap = ResearchOptionChainSnapshot(
                security_id=member["instrument_id"],
                symbol=sym,
                session_date=session_date,
                expiry_date=exp_dt,
                snapshot_at=snap_dt,
                spot_price=Decimal(str(r["spot_price"])).quantize(Decimal("0.0001")),
                atm_strike=Decimal(str(r.get("atm_strike") or r["spot_price"])).quantize(Decimal("0.0001")),
                strike_window_each_side=int(r.get("strike_window_each_side") or 5),
                valid_strike_count=len(r.get("strikes") or []),
                source_code=source_code,
                summary_json=json.dumps({"strikes_count": len(r.get("strikes") or [])}),
            )
            session.add(snap)
            session.flush()
            for st in r.get("strikes") or []:
                session.add(
                    ResearchOptionChainStrike(
                        snapshot_id=snap.id,
                        strike_price=Decimal(str(st["strike"])).quantize(Decimal("0.0001")),
                        option_type=str(st.get("option_type") or "CE").upper(),
                        ltp=_dec(st.get("ltp")),
                        open_interest=int(st.get("open_interest") or 0),
                        oi_change=int(st["oi_change"]) if st.get("oi_change") is not None else None,
                        volume=int(st.get("volume") or 0),
                    )
                )
            count += 1
        session.flush()
        return count

    def _persist_participant_oi(
        self,
        session: Session,
        *,
        session_date: date,
        source_code: str,
        source_checksum: str | None,
        records: list[dict[str, Any]],
        published_at: datetime | None,
    ) -> int:
        count = 0
        for r in records:
            cat = str(r["participant_category"]).strip().upper()
            fam = str(r["product_family"]).strip().upper()
            exists = session.scalar(
                select(ResearchParticipantDerivativesContext).where(
                    ResearchParticipantDerivativesContext.session_date == session_date,
                    ResearchParticipantDerivativesContext.participant_category == cat,
                    ResearchParticipantDerivativesContext.product_family == fam,
                )
            )
            long_c = int(r.get("long_contracts") or 0)
            short_c = int(r.get("short_contracts") or 0)
            net_c = long_c - short_c
            if exists is None:
                session.add(
                    ResearchParticipantDerivativesContext(
                        session_date=session_date,
                        participant_category=cat,
                        product_family=fam,
                        long_contracts=long_c,
                        short_contracts=short_c,
                        net_contracts=net_c,
                        net_change_dod=int(r["net_change_dod"]) if r.get("net_change_dod") is not None else None,
                        scope="MARKET_WIDE_ONLY",
                        source_code=source_code,
                        source_checksum=source_checksum,
                        published_at=published_at,
                    )
                )
                count += 1
            else:
                exists.long_contracts = long_c
                exists.short_contracts = short_c
                exists.net_contracts = net_c
        session.flush()
        return count

    def _persist_mwpl_ban(
        self,
        session: Session,
        *,
        session_date: date,
        source_code: str,
        source_checksum: str | None,
        parser_version: str,
        records: list[dict[str, Any]],
        universe_by_symbol: dict[str, dict[str, Any]],
    ) -> int:
        count = 0
        for r in records:
            sym = str(r.get("symbol") or "").strip().upper()
            member = universe_by_symbol.get(sym)
            if member is None:
                continue
            eff_raw = r.get("effective_session") or session_date
            eff_dt = eff_raw if isinstance(eff_raw, date) else date.fromisoformat(str(eff_raw)[:10])
            rep_raw = r.get("report_date") or session_date
            rep_dt = rep_raw if isinstance(rep_raw, date) else date.fromisoformat(str(rep_raw)[:10])

            exists = session.scalar(
                select(ResearchMwplBanSnapshot).where(
                    ResearchMwplBanSnapshot.security_id == member["instrument_id"],
                    ResearchMwplBanSnapshot.effective_session == eff_dt,
                )
            )
            if exists is None:
                session.add(
                    ResearchMwplBanSnapshot(
                        security_id=member["instrument_id"],
                        symbol=sym,
                        report_date=rep_dt,
                        effective_session=eff_dt,
                        mwpl_limit=int(r["mwpl_limit"]) if r.get("mwpl_limit") is not None else None,
                        combined_oi=int(r["combined_oi"]) if r.get("combined_oi") is not None else None,
                        mwpl_utilization_pct=_dec(r.get("mwpl_utilization_pct")),
                        in_fno_ban=bool(r.get("in_fno_ban", True)),
                        segment_scope="DERIVATIVES_ONLY",
                        cash_equity_blocked=False,  # F&O ban NEVER blocks cash-equity purchase!
                        source_code=source_code,
                        source_checksum=source_checksum,
                        parser_version=parser_version,
                    )
                )
                count += 1
        session.flush()
        return count

    def run_research_for_session(
        self,
        session_date: date,
        *,
        adapters: dict[str, ResearchSourceAdapter] | None = None,
        fno_eligible_symbols: set[str] | None = None,
        contract_master_verified: bool | None = None,
        quotes_by_security_key: dict[str, dict[str, Any]] | None = None,
        delivery_applicable_by_key: dict[str, bool] | None = None,
        phase2_run_id: str | None = None,
        phase3_provisional_run_id: str | None = None,
        data_mode: str = "LIVE_OFFICIAL",
        force_new: bool = False,
        resume_run_id: str | None = None,
        fail_after_batch: int | None = None,
        skip_source_ingestion: bool = False,
    ) -> dict[str, Any]:
        """Execute full-universe Phase 4 research, reports, and Phase 3 final /100 recomputation."""
        t0 = time.perf_counter()
        cfg = self._cfg

        s_info = default_calendar.get_session_info(session_date)
        if not s_info.is_trading_day:
            return {
                "status": "NOT_EVALUATED",
                "session_date": session_date.isoformat(),
                "message": f"{session_date.isoformat()} is a non-trading day ({s_info.session_type}).",
            }

        # Stage 1: Load point-in-time universe, upstream Phase 2/3 runs, and ingest isolated sources
        with self._session_factory() as s:
            members, snap_id_map = load_point_in_time_universe(s, session_date)
            if not members:
                raise ValueError(f"No 10-index universe snapshot available for {session_date.isoformat()}.")

            # Ensure unmapped 10-index constituents (e.g. newly listed/REIT symbols not in Upstox master)
            # have an honest UNRESOLVED NseSwingInstrument identity row so PostgreSQL FKs hold cleanly
            # while still keeping provider_instrument_key=None and DATA_INCOMPLETE status.
            added_stub = False
            for m in members:
                if m.get("instrument_id"):
                    continue
                skey = str(m["security_key"])[:64]
                existing_stub = s.get(NseSwingInstrument, skey)
                if existing_stub is None and m.get("isin"):
                    existing_stub = s.scalar(select(NseSwingInstrument).where(NseSwingInstrument.isin == m["isin"]))
                if existing_stub is None:
                    existing_stub = NseSwingInstrument(
                        id=skey,
                        trading_symbol=str(m["symbol"]).upper(),
                        source_symbol=str(m["symbol"]).upper(),
                        company_name=str(m.get("company_name") or m["symbol"])[:256],
                        isin=m.get("isin") or None,
                        series=str(m.get("series") or "EQ")[:16],
                        industry=m.get("industry"),
                        provider_instrument_key=None,
                        instrument_status="UNRESOLVED",
                    )
                    s.add(existing_stub)
                    added_stub = True
                m["instrument_id"] = existing_stub.id
            if added_stub:
                s.flush()

            universe_by_symbol: dict[str, dict[str, Any]] = {}
            universe_by_isin: dict[str, dict[str, Any]] = {}
            universe_by_alias: dict[str, dict[str, Any]] = {}
            for m in members:
                universe_by_symbol[str(m["symbol"]).upper()] = m
                if m.get("isin"):
                    universe_by_isin[str(m["isin"]).upper()] = m
                if m.get("company_name"):
                    universe_by_alias[str(m["company_name"]).lower().strip()] = m

            if phase2_run_id:
                p2_run = s.get(FeatureCalculationRun, phase2_run_id)
            else:
                p2_run = s.scalar(
                    select(FeatureCalculationRun)
                    .where(
                        FeatureCalculationRun.session_date == session_date,
                        FeatureCalculationRun.status.in_([FeatureRunStatus.COMPLETED.value, FeatureRunStatus.PARTIAL.value]),
                    )
                    .order_by(desc(FeatureCalculationRun.data_revision), desc(FeatureCalculationRun.created_at))
                    .limit(1)
                )
            if p2_run is None:
                raise ValueError(f"No Phase 2 feature run available for {session_date.isoformat()}.")

            if phase3_provisional_run_id:
                p3_prov_run = s.get(ScreeningRun, phase3_provisional_run_id)
            else:
                p3_prov_run = s.scalar(
                    select(ScreeningRun)
                    .where(
                        ScreeningRun.scan_session == session_date,
                        ScreeningRun.status.in_([ScreeningRunStatus.COMPLETED.value, ScreeningRunStatus.PARTIAL.value]),
                    )
                    .order_by(desc(ScreeningRun.is_latest_for_session), desc(ScreeningRun.created_at))
                    .limit(1)
                )
            if p3_prov_run is None:
                raise ValueError(f"No Phase 3 screening run available for {session_date.isoformat()}.")

            p2_run_id_val = p2_run.id
            p3_prov_id_val = p3_prov_run.id

            # Ingest sources unless resuming an already-ingested run
            if not skip_source_ingestion and not resume_run_id:
                eff_adapters = (
                    build_official_nse_archive_adapters(set(universe_by_symbol.keys()))
                    if (adapters is None and data_mode == "LIVE_OFFICIAL")
                    else (adapters or {})
                )
                ingest_res = self._ingest_sources_isolated(
                    s,
                    session_date=session_date,
                    adapters=eff_adapters,
                    universe_by_symbol=universe_by_symbol,
                    universe_by_isin=universe_by_isin,
                    universe_by_alias=universe_by_alias,
                )
                source_summary = ingest_res["sources"]
                ingest_stats = ingest_res["stats"]
                s.commit()
            else:
                # Reconstruct latest source_summary for this session from DB
                registry = sync_source_registry(s, config_version=cfg.version)
                source_summary = {}
                for code, reg in registry.items():
                    last_f = s.scalar(
                        select(ResearchSourceFetchRun)
                        .where(
                            ResearchSourceFetchRun.source_code == code,
                            ResearchSourceFetchRun.session_date == session_date,
                        )
                        .order_by(desc(ResearchSourceFetchRun.fetch_started_at))
                        .limit(1)
                    )
                    source_summary[code] = {
                        "fetch_run_id": last_f.id if last_f else None,
                        "source_name": reg.source_name,
                        "source_tier": reg.source_tier,
                        "source_kind": reg.source_kind,
                        "required_for_clearance": reg.required_for_clearance,
                        "license_status": reg.license_status,
                        "status": last_f.status if last_f else SourceStatus.NOT_CONFIGURED.value,
                        "is_complete": bool(last_f.is_complete) if last_f else False,
                        "received_rows": last_f.received_rows if last_f else 0,
                        "quarantined_rows": last_f.quarantined_rows if last_f else 0,
                        "checksum": last_f.checksum if last_f else None,
                        "parser_version": last_f.parser_version if last_f else None,
                        "error_detail": last_f.redacted_error_detail if last_f else None,
                        "freshness_sla_minutes": reg.freshness_sla_minutes,
                        "fetched_at": last_f.fetch_finished_at.isoformat() if (last_f and last_f.fetch_finished_at) else None,
                    }
                ingest_stats = {}

            watermark_hash = compute_content_hash({
                "session_date": session_date.isoformat(),
                "p2_run_id": p2_run_id_val,
                "p3_prov_run_id": p3_prov_id_val,
                "sources": {k: (v["status"], v["checksum"], v["is_complete"]) for k, v in source_summary.items()},
                "config_hash": cfg.config_hash,
            })[:32]

            prev_latest = s.scalar(
                select(ResearchRun)
                .where(
                    ResearchRun.session_date == session_date,
                    ResearchRun.is_latest_for_session.is_(True),
                )
                .order_by(desc(ResearchRun.created_at))
                .limit(1)
            )

            if (
                not resume_run_id
                and not force_new
                and prev_latest is not None
                and prev_latest.status == ResearchRunStatus.COMPLETED.value
                and prev_latest.source_watermark_hash == watermark_hash
                and prev_latest.config_hash == cfg.config_hash
            ):
                rep = self.get_run_coverage(prev_latest.id)
                rep["idempotent_reused"] = True
                return rep

            if resume_run_id:
                run = s.get(ResearchRun, resume_run_id)
                if run is None:
                    raise ValueError(f"ResearchRun {resume_run_id} not found for resume.")
                if run.phase3_provisional_run_id:
                    p3_prov_id_val = run.phase3_provisional_run_id
                run.status = ResearchRunStatus.RUNNING.value
                run_id = run.id
                s.commit()
            else:
                run = ResearchRun(
                    session_date=session_date,
                    status=ResearchRunStatus.RUNNING.value,
                    is_latest_for_session=False,
                    phase2_run_id=p2_run_id_val,
                    phase3_provisional_run_id=p3_prov_id_val,
                    source_watermark_hash=watermark_hash,
                    model_version=cfg.version,
                    config_hash=cfg.config_hash,
                    data_mode=data_mode,
                    expected_securities=len(members),
                    source_coverage_json=json.dumps(source_summary, default=str),
                    supersedes_run_id=prev_latest.id if prev_latest else None,
                )
                s.add(run)
                s.commit()
                run_id = run.id

            # Stage 2: O(1) Batched SQL Load of ALL Phase 1, Phase 2, Phase 3 & Phase 4 data (ZERO N+1!)
            valid_iids = [m["instrument_id"] for m in members if m.get("instrument_id")]
            p2_snaps = {
                r.security_id: r
                for r in s.scalars(
                    select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.calculation_run_id == p2_run_id_val)
                ).all()
            }
            p2_regime = s.scalar(
                select(MarketRegimeSnapshot).where(MarketRegimeSnapshot.calculation_run_id == p2_run_id_val).limit(1)
            )
            p2_breadth = s.scalar(
                select(MarketBreadthSnapshot)
                .where(
                    MarketBreadthSnapshot.calculation_run_id == p2_run_id_val,
                    MarketBreadthSnapshot.scope == "SELECTED_UNIVERSE",
                )
                .limit(1)
            )
            p2_sr_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for lv in s.scalars(
                select(SupportResistanceReferenceLevel).where(SupportResistanceReferenceLevel.calculation_run_id == p2_run_id_val)
            ).all():
                p2_sr_by_sec[lv.security_id].append({
                    "level_type": lv.level_type,
                    "adjusted_price": _f(lv.adjusted_price),
                    "raw_price": _f(lv.raw_price),
                    "source_window": lv.source_window,
                    "reference_date": lv.reference_date.isoformat() if lv.reference_date else None,
                })

            p3_prov_by_sec = {
                r.security_id: r
                for r in s.scalars(
                    select(StockScreeningResult).where(StockScreeningResult.screening_run_id == p3_prov_id_val)
                ).all()
            }

            # Participant OI (market-wide ONLY!)
            part_rows = s.scalars(
                select(ResearchParticipantDerivativesContext).where(
                    ResearchParticipantDerivativesContext.session_date == session_date
                )
            ).all()
            market_participant_context = {
                "scope": "MARKET_WIDE_ONLY",
                "session_date": session_date.isoformat(),
                "disclaimer": "Market-wide participant derivatives statistics ONLY. Never attributed to any individual stock; adds 0 stock score points.",
                "status": "AVAILABLE" if part_rows else "NOT_AVAILABLE",
                "entries": [
                    {
                        "participant_category": p.participant_category,
                        "product_family": p.product_family,
                        "long_contracts": p.long_contracts,
                        "short_contracts": p.short_contracts,
                        "net_contracts": p.net_contracts,
                        "net_change_dod": p.net_change_dod,
                    }
                    for p in part_rows
                ],
            }

            # Load per-security Phase 4 & Phase 1 collections in chunked IN batches
            events_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
            evidence_by_evt: dict[str, list[dict[str, Any]]] = defaultdict(list)
            revisions_by_evt: dict[str, list[dict[str, Any]]] = defaultdict(list)
            calendar_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
            fno_curr_by_sec: dict[str, dict[str, Any]] = {}
            fno_prev_by_sec: dict[str, dict[str, Any]] = {}
            opt_chain_by_sec: dict[str, dict[str, Any]] = {}
            mwpl_by_sec: dict[str, dict[str, Any]] = {}
            deals_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
            surv_by_sec: dict[str, dict[str, Any]] = {}
            deriv_p1_by_sec: dict[str, dict[str, Any]] = {}
            daily_bars_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
            intraday_bars_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)

            lookback_ev_dt = datetime.combine(session_date - timedelta(days=30), datetime.min.time(), tzinfo=timezone.utc)
            prior_session = default_calendar.add_trading_sessions(session_date, -1)
            daily_start = session_date - timedelta(days=90)
            intra_start = datetime.combine(session_date - timedelta(days=10), datetime.min.time(), tzinfo=timezone.utc)

            for i in range(0, len(valid_iids), 400):
                chunk = valid_iids[i : i + 400]
                evt_rows = s.scalars(
                    select(ResearchEventCluster)
                    .where(
                        ResearchEventCluster.security_id.in_(chunk),
                        ResearchEventCluster.published_at >= lookback_ev_dt,
                    )
                    .order_by(desc(ResearchEventCluster.published_at))
                ).all()
                evt_ids = [e.id for e in evt_rows]
                if evt_ids:
                    for evi in s.scalars(select(ResearchEventEvidence).where(ResearchEventEvidence.event_id.in_(evt_ids))).all():
                        evidence_by_evt[evi.event_id].append({
                            "evidence_id": evi.id,
                            "source_item_id": evi.source_item_id,
                            "source_tier": evi.source_tier,
                            "source_url": evi.source_url,
                            "document_pointer": evi.document_pointer,
                            "evidence_excerpt": evi.evidence_excerpt,
                            "verification_status": evi.verification_status,
                            "checksum": evi.checksum,
                        })
                    for rev in s.scalars(
                        select(ResearchEventRevision)
                        .where(ResearchEventRevision.event_id.in_(evt_ids))
                        .order_by(ResearchEventRevision.revision_number.asc())
                    ).all():
                        revisions_by_evt[rev.event_id].append({
                            "revision_number": rev.revision_number,
                            "prior_status": rev.prior_status,
                            "new_status": rev.new_status,
                            "reason": rev.reason,
                            "actor": rev.actor,
                            "created_at": rev.created_at.isoformat(),
                        })

                for e in evt_rows:
                    events_by_sec[e.security_id].append({
                        "id": e.id,
                        "event_type": e.event_type,
                        "raw_category": e.raw_category,
                        "headline": e.headline,
                        "published_at": e.published_at.isoformat(),
                        "direction": e.direction,
                        "materiality": e.materiality,
                        "impact_horizon": e.impact_horizon,
                        "event_status": e.event_status,
                        "procedural_status": e.procedural_status,
                        "source_tier": e.source_tier,
                        "corroborated_by_primary": e.corroborated_by_primary,
                        "novelty": e.novelty,
                        "confidence": e.confidence,
                        "review_status": e.review_status,
                        "risk_severity": e.risk_severity,
                        "revision_number": e.revision_number,
                        "normalized_facts": json.loads(e.normalized_facts_json or "{}"),
                        "price_reaction": json.loads(e.price_reaction_json or "{}"),
                        "evidence": evidence_by_evt.get(e.id, []),
                        "revisions": revisions_by_evt.get(e.id, []),
                    })

                for c_row in s.scalars(
                    select(ResearchCorporateCalendar).where(ResearchCorporateCalendar.security_id.in_(chunk))
                ).all():
                    calendar_by_sec[c_row.security_id].append({
                        "id": c_row.id,
                        "source_code": c_row.source_code,
                        "event_type": c_row.event_type,
                        "purpose": c_row.purpose,
                        "scheduled_date": c_row.scheduled_date,
                        "scheduled_time_ist": c_row.scheduled_time_ist,
                        "effective_exposed_session": c_row.effective_exposed_session,
                        "precision": c_row.precision,
                        "calendar_status": c_row.calendar_status,
                        "superseded_by_id": c_row.superseded_by_id,
                    })

                # Current and prior near-month futures observations
                for f_row in s.scalars(
                    select(ResearchFnoContractObservation)
                    .where(
                        ResearchFnoContractObservation.security_id.in_(chunk),
                        ResearchFnoContractObservation.session_date.in_([session_date, prior_session]),
                    )
                    .order_by(ResearchFnoContractObservation.expiry_date.asc())
                ).all():
                    fd = {
                        "id": f_row.id,
                        "contract_id": f_row.contract_id,
                        "contract_type": f_row.contract_type,
                        "expiry_date": f_row.expiry_date,
                        "lot_size": f_row.lot_size,
                        "lot_size_version": f_row.lot_size_version,
                        "spot_close": _f(f_row.spot_close),
                        "futures_close": _f(f_row.futures_close),
                        "open_interest_units": f_row.open_interest_units,
                    }
                    if f_row.session_date == session_date and f_row.security_id not in fno_curr_by_sec:
                        fno_curr_by_sec[f_row.security_id] = fd
                    elif f_row.session_date == prior_session and f_row.security_id not in fno_prev_by_sec:
                        fno_prev_by_sec[f_row.security_id] = fd

                oc_snaps = s.scalars(
                    select(ResearchOptionChainSnapshot)
                    .where(
                        ResearchOptionChainSnapshot.security_id.in_(chunk),
                        ResearchOptionChainSnapshot.session_date == session_date,
                    )
                ).all()
                oc_ids = [o.id for o in oc_snaps]
                strikes_by_oc: dict[str, list[dict[str, Any]]] = defaultdict(list)
                if oc_ids:
                    for st in s.scalars(select(ResearchOptionChainStrike).where(ResearchOptionChainStrike.snapshot_id.in_(oc_ids))).all():
                        strikes_by_oc[st.snapshot_id].append({
                            "strike_price": float(st.strike_price),
                            "option_type": st.option_type,
                            "ltp": _f(st.ltp),
                            "open_interest": st.open_interest,
                            "oi_change": st.oi_change,
                            "volume": st.volume,
                        })
                for o in oc_snaps:
                    opt_chain_by_sec[o.security_id] = {
                        "expiry_date": o.expiry_date,
                        "snapshot_at": o.snapshot_at.isoformat(),
                        "strikes": strikes_by_oc.get(o.id, []),
                    }

                for m_row in s.scalars(
                    select(ResearchMwplBanSnapshot).where(
                        ResearchMwplBanSnapshot.security_id.in_(chunk),
                        ResearchMwplBanSnapshot.effective_session == session_date,
                    )
                ).all():
                    mwpl_by_sec[m_row.security_id] = {
                        "report_date": m_row.report_date.isoformat(),
                        "effective_session": m_row.effective_session.isoformat(),
                        "mwpl_utilization_pct": _f(m_row.mwpl_utilization_pct),
                        "in_fno_ban": m_row.in_fno_ban,
                        "parser_version": m_row.parser_version,
                    }

                for d_row in s.scalars(
                    select(ResearchBulkBlockDeal)
                    .where(
                        ResearchBulkBlockDeal.security_id.in_(chunk),
                        ResearchBulkBlockDeal.trade_date >= session_date - timedelta(days=40),
                    )
                    .order_by(desc(ResearchBulkBlockDeal.trade_date), desc(ResearchBulkBlockDeal.revision_number))
                ).all():
                    deals_by_sec[d_row.security_id].append({
                        "deal_external_id": d_row.deal_external_id,
                        "revision_number": d_row.revision_number,
                        "is_current": d_row.is_current,
                        "trade_date": d_row.trade_date,
                        "deal_type": d_row.deal_type,
                        "client_name_exact": d_row.client_name_exact,
                        "side": d_row.side,
                        "quantity": d_row.quantity,
                        "price": float(d_row.price),
                        "turnover_inr": float(d_row.turnover_inr),
                        "remarks": d_row.remarks,
                        "source_code": d_row.source_code,
                    })

                for sv in s.scalars(
                    select(NseSwingSurveillanceDaily)
                    .where(
                        NseSwingSurveillanceDaily.instrument_id.in_(chunk),
                        NseSwingSurveillanceDaily.trade_date <= session_date,
                    )
                    .order_by(NseSwingSurveillanceDaily.trade_date.asc())
                ).all():
                    surv_by_sec[sv.instrument_id] = {
                        "band_pct": sv.band_pct,
                        "asm_stage": sv.asm_stage,
                        "gsm_stage": sv.gsm_stage,
                        "esm_flag": sv.esm_flag,
                        "trade_to_trade": sv.trade_to_trade,
                        "periodic_call_auction": sv.periodic_call_auction,
                        "suspended": sv.suspended,
                    }

                for dp in s.scalars(
                    select(NseSwingDerivativesDaily)
                    .where(
                        NseSwingDerivativesDaily.instrument_id.in_(chunk),
                        NseSwingDerivativesDaily.trade_date <= session_date,
                    )
                    .order_by(NseSwingDerivativesDaily.trade_date.asc())
                ).all():
                    deriv_p1_by_sec[dp.instrument_id] = {
                        "fno_applicable": dp.fno_applicable,
                        "ban_flag": dp.ban_flag,
                    }

                for inst_id, td, o_v, h_v, l_v, c_v, vol_v in s.execute(
                    select(
                        NseSwingDailyStockBar.instrument_id,
                        NseSwingDailyStockBar.trade_date,
                        NseSwingDailyStockBar.open,
                        NseSwingDailyStockBar.high,
                        NseSwingDailyStockBar.low,
                        NseSwingDailyStockBar.close,
                        NseSwingDailyStockBar.volume,
                    )
                    .where(
                        NseSwingDailyStockBar.instrument_id.in_(chunk),
                        NseSwingDailyStockBar.trade_date >= daily_start,
                        NseSwingDailyStockBar.trade_date <= session_date,
                    )
                    .order_by(NseSwingDailyStockBar.trade_date.asc())
                ).all():
                    daily_bars_by_sec[inst_id].append({
                        "trade_date": td,
                        "open": float(o_v),
                        "high": float(h_v),
                        "low": float(l_v),
                        "close": float(c_v),
                        "volume": int(vol_v),
                    })

                for ib in s.scalars(
                    select(NseSwingIntradayBar)
                    .where(
                        NseSwingIntradayBar.instrument_id.in_(chunk),
                        NseSwingIntradayBar.bar_start >= intra_start,
                    )
                    .order_by(NseSwingIntradayBar.bar_start.asc())
                ).all():
                    intraday_bars_by_sec[ib.instrument_id].append({
                        "bar_start": ib.bar_start,
                        "interval": ib.interval,
                        "open": float(ib.open),
                        "high": float(ib.high),
                        "low": float(ib.low),
                        "close": float(ib.close),
                        "volume": int(ib.volume),
                    })

            # Extract pure dicts from Phase 2 & Phase 3 provisional snapshots before closing session
            p2_dict_by_sec: dict[str, dict[str, Any]] = {}
            for sid, r in p2_snaps.items():
                p2_dict_by_sec[sid] = {
                    "snapshot_id": r.id,
                    "price_basis": r.price_basis,
                    "raw_close": _f(r.raw_close),
                    "adjusted_close": _f(r.adjusted_close),
                    "tick_size": _f(r.tick_size) or 0.05,
                    "return_1d": _f(r.return_1d),
                    "return_3d": _f(r.return_3d),
                    "return_5d": _f(r.return_5d),
                    "return_10d": _f(r.return_10d),
                    "return_20d": _f(r.return_20d),
                    "ema_20": _f(r.ema_20),
                    "ema_50": _f(r.ema_50),
                    "sma_200": _f(r.sma_200),
                    "rs_excess_nifty_5d": _f(r.rs_excess_nifty_5d),
                    "rs_excess_benchmark_5d": _f(r.rs_excess_benchmark_5d),
                    "benchmark_code": r.benchmark_code,
                    "benchmark_type": r.benchmark_type,
                    "breakout_type": r.breakout_type,
                    "breakout_state": r.breakout_state,
                    "breakout_reference_level": _f(r.breakout_reference_level),
                    "breakout_distance_pct": _f(r.breakout_distance_pct),
                    "failed_breakout_active": r.failed_breakout_active,
                    "volume_ratio_20d_mean": _f(r.volume_ratio_20d_mean),
                    "median_traded_value_20d_inr": _f(r.median_traded_value_20d_inr),
                    "delivery_pct": _f(r.delivery_pct),
                    "delivery_prior_20d_median_pct": _f(r.delivery_prior_20d_median_pct),
                    "delivery_ratio_20d": _f(r.delivery_ratio_20d),
                    "delivery_state": r.delivery_state,
                    "obv_direction_5d": r.obv_direction_5d,
                    "price_structure_state": r.price_structure_state,
                }

            p3_prov_dict_by_sec: dict[str, dict[str, Any]] = {}
            for sid, r in p3_prov_by_sec.items():
                p3_prov_dict_by_sec[sid] = {
                    "result_id": r.id,
                    "outcome_status": r.outcome_status,
                    "provisional_score_points": _f(r.provisional_score_points),
                    "provisional_score_available_points": _f(r.provisional_score_available_points),
                    "primary_reason_code": r.primary_reason_code,
                    "decision_summary": r.decision_summary,
                }

            market_context_dict = {
                "regime": p2_regime.regime if p2_regime else "UNKNOWN",
                "regime_evidence": p2_regime.evidence_text if p2_regime else "",
                "universe_breadth_pct_above_ema20": _f(p2_breadth.pct_above_ema20) if p2_breadth else None,
                "universe_ad_ratio": _f(p2_breadth.advance_decline_ratio) if p2_breadth else None,
            }

            existing_checkpoints = set(
                s.scalars(
                    select(ResearchRunCheckpoint.partition_key).where(
                        ResearchRunCheckpoint.research_run_id == run_id,
                        ResearchRunCheckpoint.status == "COMPLETED",
                    )
                ).all()
            )

        # Determine source completeness flags cleanly (NEVER assume missing source = complete!)
        news_src_complete = bool(source_summary.get("NSE_ANNOUNCEMENTS", {}).get("is_complete"))
        cal_src_complete = bool(
            source_summary.get("NSE_FINANCIAL_RESULTS", {}).get("is_complete")
            and source_summary.get("NSE_BOARD_MEETINGS", {}).get("is_complete")
        )
        fno_src_complete = bool(source_summary.get("NSE_FO_UDIFF_BHAVCOPY", {}).get("is_complete"))
        deal_src_complete = bool(source_summary.get("NSE_BULK_BLOCK_DEALS", {}).get("is_complete"))
        cm_verified = (
            contract_master_verified
            if contract_master_verified is not None
            else (fno_src_complete or fno_eligible_symbols is not None)
        )

        # Stage 3: Deterministic Per-Security Phase 4 Analysis (in-memory across ALL constituents)
        p4_eval_by_sec: dict[str, dict[str, Any]] = {}
        phase3_inputs_by_key: dict[str, dict[str, Any]] = {}
        phase3_clearance_by_key: dict[str, dict[str, Any]] = {}

        for m in members:
            sid = m.get("instrument_id") or m["security_key"]
            sym = str(m["symbol"]).upper()
            skey = m["security_key"]
            p2 = p2_dict_by_sec.get(sid) or {}
            evts = events_by_sec.get(sid, [])
            cals = calendar_by_sec.get(sid, [])
            deals = deals_by_sec.get(sid, [])
            surv = surv_by_sec.get(sid)
            dp1 = deriv_p1_by_sec.get(sid) or {}

            # Determine confirmed F&O eligibility: explicit set -> current/prior futures obs -> Phase 1 deriv flag
            if fno_eligible_symbols is not None:
                is_fno_elig = sym in fno_eligible_symbols
            elif sid in fno_curr_by_sec or sid in fno_prev_by_sec:
                is_fno_elig = True
            elif dp1.get("fno_applicable") is not None:
                is_fno_elig = bool(dp1["fno_applicable"])
            else:
                is_fno_elig = False

            cal_res = evaluate_event_calendar_clearance(
                session_date=session_date,
                calendar_events=cals,
                calendar_sources_complete=cal_src_complete,
                price_basis=p2.get("price_basis"),
                cfg=cfg,
            )

            spot_px = _dec(p2.get("raw_close") or p2.get("adjusted_close"))
            fno_res = evaluate_stock_fno_positioning(
                session_date=session_date,
                is_fno_eligible=is_fno_elig,
                contract_master_verified=cm_verified,
                current_contract=fno_curr_by_sec.get(sid) if fno_src_complete else None,
                prior_same_contract=fno_prev_by_sec.get(sid),
                spot_close=spot_px,
                option_chain=opt_chain_by_sec.get(sid),
                mwpl_ban=mwpl_by_sec.get(sid),
                cfg=cfg,
            )

            # Estimate 20D median volume from daily bars for deal significance ratio
            dbars = daily_bars_by_sec.get(sid, [])
            vols_20 = sorted(int(b["volume"]) for b in dbars[-21:-1] if b.get("volume") is not None)
            med_vol_20 = float(vols_20[len(vols_20) // 2]) if vols_20 else None

            deal_res = analyze_stock_deals(
                session_date=session_date,
                deals=deals,
                deal_source_complete=deal_src_complete,
                prior_20d_median_volume=med_vol_20,
                cfg=cfg,
            )

            gov_res = evaluate_governance_and_restrictions(
                events=evts,
                surveillance=surv,
                in_fno_ban=bool(fno_res.get("in_fno_ban")),
            )

            # Contextual Chart Insights (ALL strictly 0 score contribution!)
            ibars = intraday_bars_by_sec.get(sid, [])
            i_label = ibars[0]["interval"] if ibars else "1d"
            avwap_anchor = dbars[-5]["trade_date"] if len(dbars) >= 5 else session_date
            ci_avwap = compute_anchored_vwap_insight(
                intraday_bars=ibars if ibars else None,
                anchor_type="RECENT_SWING_5D",
                anchor_timestamp=avwap_anchor,
                current_close=p2.get("raw_close"),
                interval_label=i_label,
            )
            ci_vp = compute_estimated_volume_profile_insight(
                intraday_bars=ibars if ibars else None,
                tick_size=float(p2.get("tick_size") or 0.05),
                interval_label=i_label,
            )
            # Build strictly time-ordered A < B < C structural anchors from completed daily bars
            fib_a = fib_b = fib_c = None
            if len(dbars) >= 15:
                seg = dbars[-25:]
                low_idx = min(range(len(seg) - 6), key=lambda k: seg[k]["low"])
                hi_idx = max(range(low_idx + 1, len(seg) - 2), key=lambda k: seg[k]["high"])
                pb_idx = min(range(hi_idx + 1, len(seg)), key=lambda k: seg[k]["low"])
                fib_a = {"date": seg[low_idx]["trade_date"].isoformat(), "price": seg[low_idx]["low"]}
                fib_b = {"date": seg[hi_idx]["trade_date"].isoformat(), "price": seg[hi_idx]["high"]}
                fib_c = {"date": seg[pb_idx]["trade_date"].isoformat(), "price": seg[pb_idx]["low"]}
            ci_fib = compute_fibonacci_extensions_insight(anchor_a=fib_a, anchor_b=fib_b, anchor_c=fib_c)
            ci_obv_div, ci_rsi_div = compute_obv_and_rsi_divergences(daily_bars=dbars)
            chart_insights = [ci_avwap, ci_vp, ci_fib, ci_obv_div, ci_rsi_div]

            cat_res = compute_phase4_category_and_clearance(
                events=evts,
                news_sources_complete=news_src_complete,
                calendar_res=cal_res,
                fno_res=fno_res,
                deal_res=deal_res,
                governance_res=gov_res,
                cfg=cfg,
            )

            p4_eval_by_sec[sid] = {
                "member": m,
                "events": evts,
                "calendar": cal_res,
                "fno": fno_res,
                "deals": deal_res,
                "governance": gov_res,
                "chart_insights": chart_insights,
                "category": cat_res,
            }
            phase3_inputs_by_key[skey] = cat_res["phase3_p4_inputs"]
            phase3_clearance_by_key[skey] = cat_res["phase3_clearance_payload"]

        # Stage 4: Trigger Non-Destructive Phase 3 Final `/100` Recomputation (Preserves Provisional `/90` Run!)
        p3_svc = ScreeningOrchestratorService(session_factory=self._session_factory, batch_size=self._batch_size)
        p3_final_summary = p3_svc.run_screening_for_session(
            session_date,
            phase2_run_id=p2_run_id_val,
            quotes_by_security_key=quotes_by_security_key,
            phase4_inputs_by_security_key=phase3_inputs_by_key,
            phase4_clearance_by_security_key=phase3_clearance_by_key,
            delivery_applicable_by_key=delivery_applicable_by_key,
            force_new=False,
            replay_reason=f"PHASE4_FINAL_100_INTEGRATION:{run_id}",
        )
        p3_final_run_id = p3_final_summary["run_id"]

        # Load final Phase 3 results & reasons in O(1) batched queries
        with self._session_factory() as s:
            final_res_rows = s.scalars(
                select(StockScreeningResult).where(StockScreeningResult.screening_run_id == p3_final_run_id)
            ).all()
            final_res_by_sec = {r.security_id: r for r in final_res_rows}
            final_res_ids = [r.id for r in final_res_rows]
            final_reasons_by_rid: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for i in range(0, len(final_res_ids), 400):
                chunk = final_res_ids[i : i + 400]
                for rr in s.scalars(select(StockScreeningReason).where(StockScreeningReason.screening_result_id.in_(chunk))).all():
                    final_reasons_by_rid[rr.screening_result_id].append({
                        "reason_code": rr.reason_code,
                        "severity": rr.severity,
                        "category": rr.category,
                        "title": rr.title,
                        "message": rr.message,
                        "blocking": rr.blocking,
                        "is_primary": rr.is_primary,
                        "reconsider_when": rr.reconsider_when,
                    })

            p3_final_dict_by_sec: dict[str, dict[str, Any]] = {}
            for sid, r in final_res_by_sec.items():
                ev_sum = json.loads(r.evidence_summary_json or "{}")
                p3_final_dict_by_sec[sid] = {
                    "result_id": r.id,
                    "outcome_status": r.outcome_status,
                    "provisional_score_points": _f(r.provisional_score_points),
                    "provisional_score_available_points": _f(r.provisional_score_available_points),
                    "final_score_out_of_100": r.final_score_out_of_100,
                    "score_band": r.score_band,
                    "score_status": r.score_status,
                    "rank": r.rank,
                    "rank_cohort_id": r.rank_cohort_id,
                    "primary_reason_code": r.primary_reason_code,
                    "decision_summary": r.decision_summary,
                    "category_breakdown": ev_sum.get("category_breakdown") or {},
                    "hard_gates": json.loads(r.hard_gate_summary_json or "{}"),
                    "setup_filters": json.loads(r.setup_filter_summary_json or "{}"),
                    "preliminary_risk": json.loads(r.preliminary_risk_json or "{}"),
                    "reasons": final_reasons_by_rid.get(r.id, []),
                }

        # Stage 5: Checkpointed Batch Persistence of 17-Section Reports, Clearances, Restrictions, Insights & Components
        ordered_members = sorted(members, key=lambda x: x["security_key"])
        batches = [ordered_members[i : i + self._batch_size] for i in range(0, len(ordered_members), self._batch_size)]

        for b_idx, batch in enumerate(batches):
            pkey = f"batch_{b_idx:04d}"
            if pkey in existing_checkpoints:
                continue

            if fail_after_batch is not None and b_idx >= fail_after_batch:
                with self._session_factory() as s:
                    r_fail = s.get(ResearchRun, run_id)
                    if r_fail:
                        r_fail.status = ResearchRunStatus.PARTIAL.value
                        r_fail.error_summary = f"Simulated worker interruption before {pkey}"
                        s.commit()
                raise RuntimeError(f"Simulated worker crash before {pkey} (run_id={run_id})")

            with self._session_factory() as s:
                batch_sids = [m.get("instrument_id") or m["security_key"] for m in batch]
                existing_batch_sids = set(
                    s.scalars(
                        select(ResearchReportSnapshot.security_id).where(
                            ResearchReportSnapshot.research_run_id == run_id,
                            ResearchReportSnapshot.security_id.in_(batch_sids),
                        )
                    ).all()
                )
                for m in batch:
                    sid = m.get("instrument_id") or m["security_key"]
                    if sid in existing_batch_sids:
                        continue
                    ev = p4_eval_by_sec[sid]
                    cat_res = ev["category"]
                    cal_res = ev["calendar"]
                    fno_res = ev["fno"]
                    deal_res = ev["deals"]
                    gov_res = ev["governance"]
                    p2 = p2_dict_by_sec.get(sid) or {}
                    p3_prov = p3_prov_dict_by_sec.get(sid) or {}
                    p3_fin = p3_final_dict_by_sec.get(sid) or {}

                    # 1. Persist Event Clearance
                    s.add(
                        ResearchEventClearance(
                            research_run_id=run_id,
                            security_id=sid,
                            symbol=m["symbol"],
                            session_date=session_date,
                            holding_window_start=cal_res["holding_window_start"],
                            holding_window_end=cal_res["holding_window_end"],
                            calendar_coverage_status=cal_res["calendar_coverage_status"],
                            clearance_state=cat_res["clearance_state"],
                            results_blackout_triggered=cal_res["results_blackout_triggered"],
                            risk_severity=cal_res["risk_severity"],
                            reason_codes_json=json.dumps(cat_res["reason_codes"]),
                            upcoming_events_json=json.dumps(cal_res["upcoming_events"]),
                            policy_version=cfg.version,
                        )
                    )

                    # 2. Persist Governance & Restriction Snapshots
                    for fl in gov_res["flags"]:
                        s.add(
                            ResearchRestrictionSnapshot(
                                security_id=sid,
                                symbol=m["symbol"],
                                effective_session=session_date,
                                restriction_type=fl["restriction_type"],
                                stage_or_category=fl["stage_or_category"],
                                segment_scope=fl["segment_scope"],
                                governance_level=fl["governance_level"],
                                procedural_status=fl["procedural_status"],
                                source_code="PHASE4_GOVERNANCE_ENGINE",
                                evidence_summary=fl["evidence_summary"],
                                config_version=cfg.version,
                            )
                        )

                    # 3. Persist Chart Insights (ALL 0 score contribution!)
                    for ci in ev["chart_insights"]:
                        s.add(
                            ResearchChartInsight(
                                research_run_id=run_id,
                                security_id=sid,
                                symbol=m["symbol"],
                                session_date=session_date,
                                insight_type=ci["insight_type"],
                                status=ci["status"],
                                approximation_label=ci["approximation_label"],
                                calculation_method=ci["calculation_method"],
                                score_contribution=Decimal("0"),
                                payload_json=json.dumps(ci["payload"], default=str),
                            )
                        )

                    # 4. Build Exact 17-Section Complete Stock Research Report (Section 12.1 & 12.3)
                    final_score_dec = p3_fin.get("final_score_out_of_100")
                    final_outcome = str(p3_fin.get("outcome_status") or p3_prov.get("outcome_status") or "DATA_INCOMPLETE")
                    handoff_action = resolve_phase5_handoff_action(
                        phase3_final_outcome=final_outcome,
                        clearance_state=cat_res["clearance_state"],
                        final_score_100=final_score_dec,
                    )

                    required_feed_flags = [news_src_complete, cal_src_complete, deal_src_complete]
                    if fno_res["applicability"] == "APPLICABLE":
                        required_feed_flags.append(fno_res["status"] == "AVAILABLE")
                    src_cov_pct = round((sum(1 for x in required_feed_flags if x) / float(len(required_feed_flags))) * 100.0, 2)

                    next_ev = cal_res.get("next_event")
                    next_ev_date = date.fromisoformat(next_ev["effective_exposed_session"]) if next_ev else None
                    next_ev_type = next_ev.get("event_type") if next_ev else None

                    # Explicit Section 12.3 rejected/blocked/incomplete audit explanation
                    p3_primary = next((x for x in (p3_fin.get("reasons") or []) if x.get("is_primary")), None)
                    rejection_diagnosis = {
                        "is_rejected_or_blocked": final_outcome in {"REJECTED", "BLOCKED", "DATA_INCOMPLETE", "NOT_IN_UNIVERSE"},
                        "outcome_status": final_outcome,
                        "clearance_state": cat_res["clearance_state"],
                        "cause_domain": (
                            "PHASE4_EVENT_OR_GOVERNANCE"
                            if cat_res["has_block"] or cat_res["has_review"]
                            else ("PHASE4_SOURCE_INCOMPLETE" if cat_res["has_incomplete"] else (p3_primary["category"] if p3_primary else "PHASE3_RULES"))
                        ),
                        "exact_cause": p3_fin.get("decision_summary") or p3_prov.get("decision_summary") or "",
                        "sources_complete_and_current": src_cov_pct == 100.0,
                        "temporary_vs_rule_failure": "TEMPORARY_DATA" if final_outcome == "DATA_INCOMPLETE" else "RULE_OR_EVENT_GATE",
                        "reconsider_when": (p3_primary.get("reconsider_when") if p3_primary else None)
                        or "Reconsider when blocking conditions or missing source feeds resolve.",
                    }

                    report_17 = {
                        "1_security_identity": {
                            "security_id": sid,
                            "security_key": m["security_key"],
                            "symbol": m["symbol"],
                            "company_name": m.get("company_name", m["symbol"]),
                            "isin": m.get("isin"),
                            "index_memberships": m.get("memberships", []),
                            "as_of_session": session_date.isoformat(),
                            "fno_applicability": fno_res["applicability"],
                        },
                        "2_decision_summary": {
                            "phase3_provisional_state": p3_prov.get("outcome_status"),
                            "phase3_provisional_score_90": p3_prov.get("provisional_score_points"),
                            "phase4_clearance_state": cat_res["clearance_state"],
                            "final_outcome_status": final_outcome,
                            "final_score_100": _f(final_score_dec),
                            "final_score_band": p3_fin.get("score_band"),
                            "weight_profile_id": cat_res["weight_profile_id"],
                            "rank": p3_fin.get("rank"),
                            "rank_cohort_id": p3_fin.get("rank_cohort_id"),
                            "summary_text": p3_fin.get("decision_summary") or p3_prov.get("decision_summary"),
                            "rejection_diagnosis": rejection_diagnosis,
                        },
                        "3_market_and_sector_context": {
                            **market_context_dict,
                            "benchmark_code": p2.get("benchmark_code"),
                            "benchmark_type": p2.get("benchmark_type"),
                            "rs_excess_benchmark_5d": p2.get("rs_excess_benchmark_5d"),
                        },
                        "4_momentum_and_relative_strength": {
                            "return_1d": p2.get("return_1d"),
                            "return_3d": p2.get("return_3d"),
                            "return_5d": p2.get("return_5d"),
                            "return_10d": p2.get("return_10d"),
                            "return_20d": p2.get("return_20d"),
                            "rs_excess_nifty_5d": p2.get("rs_excess_nifty_5d"),
                        },
                        "5_trend_and_breakout": {
                            "raw_close": p2.get("raw_close"),
                            "ema_20": p2.get("ema_20"),
                            "ema_50": p2.get("ema_50"),
                            "sma_200": p2.get("sma_200"),
                            "price_structure_state": p2.get("price_structure_state"),
                            "breakout_type": p2.get("breakout_type"),
                            "breakout_state": p2.get("breakout_state"),
                            "breakout_reference_level": p2.get("breakout_reference_level"),
                            "breakout_distance_pct": p2.get("breakout_distance_pct"),
                            "failed_breakout_active": p2.get("failed_breakout_active"),
                        },
                        "6_volume_and_delivery": {
                            "volume_ratio_20d_mean": p2.get("volume_ratio_20d_mean"),
                            "median_traded_value_20d_inr": p2.get("median_traded_value_20d_inr"),
                            "obv_direction_5d": p2.get("obv_direction_5d"),
                            "delivery_pct": p2.get("delivery_pct"),
                            "delivery_prior_20d_median_pct": p2.get("delivery_prior_20d_median_pct"),
                            "delivery_ratio_20d": p2.get("delivery_ratio_20d"),
                            "delivery_state": p2.get("delivery_state"),
                        },
                        "7_key_price_levels": {
                            "contextual_only": True,
                            "levels": p2_sr_by_sec.get(sid, []),
                            "preliminary_risk": p3_fin.get("preliminary_risk") or {},
                        },
                        "8_advanced_chart_context": {
                            "score_contribution": 0,
                            "insights": [
                                {
                                    "insight_type": ci["insight_type"],
                                    "status": ci["status"],
                                    "approximation_label": ci["approximation_label"],
                                    "calculation_method": ci["calculation_method"],
                                    "payload": ci["payload"],
                                }
                                for ci in ev["chart_insights"]
                            ],
                        },
                        "9_news_and_announcements": {
                            "source_complete": news_src_complete,
                            "event_count": len(ev["events"]),
                            "events": ev["events"],
                        },
                        "10_corporate_event_calendar": {
                            "holding_window_start": cal_res["holding_window_start"].isoformat(),
                            "holding_window_end": cal_res["holding_window_end"].isoformat(),
                            "calendar_coverage_status": cal_res["calendar_coverage_status"],
                            "results_blackout_triggered": cal_res["results_blackout_triggered"],
                            "next_event": next_ev,
                            "upcoming_events": cal_res["upcoming_events"],
                            "recent_history_events": cal_res["recent_history_events"],
                        },
                        "11_fno_positioning": fno_res,
                        "12_market_wide_institutional_context": market_participant_context,
                        "13_bulk_block_deals": deal_res,
                        "14_restrictions_and_governance": gov_res,
                        "15_hundred_point_scorecard": {
                            "provisional_90": p3_fin.get("provisional_score_points"),
                            "catalyst_earned": _f(cat_res["category_earned"]),
                            "catalyst_available": _f(cat_res["category_available"]),
                            "catalyst_unknown": _f(cat_res["category_unknown"]),
                            "final_score_100": _f(final_score_dec),
                            "score_status": p3_fin.get("score_status"),
                            "score_band": p3_fin.get("score_band"),
                            "weight_profile_id": cat_res["weight_profile_id"],
                            "category_breakdown": p3_fin.get("category_breakdown") or {},
                            "phase4_components": [
                                {
                                    "component_code": c["component_code"],
                                    "raw_max": float(c["raw_max"]),
                                    "effective_max": float(c["effective_max"]),
                                    "raw_earned": _f(c["raw_earned"]),
                                    "effective_earned": _f(c["effective_earned"]),
                                    "status": c["status"],
                                    "subcomponents": c["subcomponents"],
                                    "reason_codes": c["reason_codes"],
                                }
                                for c in cat_res["components"]
                            ],
                        },
                        "16_reasons_and_caveats": {
                            "phase3_reasons": p3_fin.get("reasons") or [],
                            "phase4_reason_codes": cat_res["reason_codes"],
                            "source_coverage_pct": src_cov_pct,
                        },
                        "17_phase5_handoff": {
                            "allowed_next_action": handoff_action,
                            "note": "Phase 4 does NOT calculate live entry, stop-loss, or targets. Phase 5 independently validates execution & risk.",
                        },
                    }

                    phase5_payload = {
                        "security_id": sid,
                        "security_key": m["security_key"],
                        "symbol": m["symbol"],
                        "session_date": session_date.isoformat(),
                        "research_run_id": run_id,
                        "phase3_final_run_id": p3_final_run_id,
                        "phase3_screening_result_id": p3_fin.get("result_id"),
                        "final_score_100": _f(final_score_dec),
                        "score_band": p3_fin.get("score_band"),
                        "weight_profile_id": cat_res["weight_profile_id"],
                        "phase3_outcome_status": final_outcome,
                        "phase4_clearance_state": cat_res["clearance_state"],
                        "breakout_reference_level": p2.get("breakout_reference_level"),
                        "breakout_state": p2.get("breakout_state"),
                        "failed_breakout_active": p2.get("failed_breakout_active"),
                        "results_blackout_triggered": cal_res["results_blackout_triggered"],
                        "next_five_session_events": cal_res["upcoming_events"],
                        "fno_summary": {"applicability": fno_res["applicability"], "quadrant": fno_res["quadrant"], "in_fno_ban": fno_res["in_fno_ban"]},
                        "deal_summary": {"status": deal_res["status"], "direction_verdict": deal_res["direction_verdict"]},
                        "reason_codes": sorted(set(cat_res["reason_codes"] + [r["reason_code"] for r in (p3_fin.get("reasons") or [])])),
                        "allowed_next_action": handoff_action,
                    }

                    primary_rc = (
                        cat_res["reason_codes"][0]
                        if (cat_res["has_block"] or cat_res["has_review"] or cat_res["has_incomplete"]) and cat_res["reason_codes"]
                        else p3_fin.get("primary_reason_code")
                    )

                    snap_id = uuid4().hex
                    snap = ResearchReportSnapshot(
                        id=snap_id,
                        research_run_id=run_id,
                        security_id=sid,
                        symbol=m["symbol"],
                        company_name=m.get("company_name", m["symbol"]),
                        index_memberships_json=json.dumps(m.get("memberships", [])),
                        session_date=session_date,
                        phase3_screening_result_id=p3_fin.get("result_id"),
                        phase3_technical_state=str(p3_prov.get("outcome_status") or final_outcome),
                        provisional_score_90=_dec(p3_prov.get("provisional_score_points")),
                        catalyst_points_earned=cat_res["category_earned"],
                        catalyst_points_available=cat_res["category_available"],
                        final_score_100=final_score_dec,
                        final_score_band=p3_fin.get("score_band"),
                        final_outcome_status=final_outcome,
                        weight_profile_id=cat_res["weight_profile_id"],
                        clearance_state=cat_res["clearance_state"],
                        phase5_handoff_action=handoff_action,
                        fno_applicability=fno_res["applicability"],
                        fno_quadrant=fno_res["quadrant"],
                        in_fno_ban=bool(fno_res.get("in_fno_ban")),
                        next_event_date=next_ev_date,
                        next_event_type=next_ev_type,
                        source_coverage_pct=src_cov_pct,
                        primary_reason_code=primary_rc,
                        report_json=json.dumps(report_17, default=str),
                        phase5_payload_json=json.dumps(phase5_payload, default=str),
                        source_watermark_hash=watermark_hash,
                        model_version=cfg.version,
                        config_hash=cfg.config_hash,
                    )
                    s.add(snap)

                    # 5. Persist 4 Category-7 Components (`screening_catalyst_positioning_components`)
                    for c in cat_res["components"]:
                        s.add(
                            ScreeningCatalystPositioningComponent(
                                research_report_id=snap_id,
                                screening_result_id=p3_fin.get("result_id"),
                                component_code=c["component_code"],
                                points_earned=c["effective_earned"],
                                raw_max_points=c["raw_max"],
                                effective_max_points=c["effective_max"],
                                status=c["status"],
                                weight_profile_id=c["weight_profile_id"],
                                subcomponents_json=json.dumps(c["subcomponents"], default=str),
                                evidence_ids_json=json.dumps(c["evidence_ids"]),
                                reason_codes_json=json.dumps(c["reason_codes"]),
                                calculation_version=cfg.version,
                            )
                        )

                # Commit batch checkpoint atomically
                s.add(
                    ResearchRunCheckpoint(
                        research_run_id=run_id,
                        partition_key=pkey,
                        status="COMPLETED",
                        processed_count=len(batch),
                    )
                )
                s.commit()

        # Stage 6: Finalize Run Counts, Alerts & Atomic Latest Promotion
        duration = round(time.perf_counter() - t0, 4)
        with self._session_factory() as s:
            snaps_all = s.scalars(
                select(ResearchReportSnapshot).where(ResearchReportSnapshot.research_run_id == run_id)
            ).all()
            processed = len(snaps_all)
            cleared_cnt = sum(
                1 for x in snaps_all
                if x.clearance_state in {
                    ClearanceState.CLEARED.value,
                    ClearanceState.CLEARED_WITH_WARNINGS.value,
                    ClearanceState.NOT_APPLICABLE_WITH_REDISTRIBUTION.value,
                }
            )
            blocked_cnt = sum(1 for x in snaps_all if x.clearance_state == ClearanceState.BLOCKED_NEW_LONG.value)
            review_cnt = sum(1 for x in snaps_all if x.clearance_state == ClearanceState.REVIEW_REQUIRED.value)
            incomp_cnt = sum(1 for x in snaps_all if x.clearance_state == ClearanceState.DATA_INCOMPLETE.value)
            fno_elig_cnt = sum(1 for x in snaps_all if x.fno_applicability == "APPLICABLE")
            fno_na_cnt = sum(1 for x in snaps_all if x.fno_applicability == "NOT_APPLICABLE")
            final_resolved_cnt = sum(1 for x in snaps_all if x.final_score_100 is not None)
            trade_cand_cnt = sum(1 for x in snaps_all if x.phase5_handoff_action == Phase5HandoffAction.REVIEW_FOR_PHASE5.value)

            alerts: list[str] = []
            missing_req_sources = [
                code for code, info in source_summary.items()
                if info.get("required_for_clearance") and not info.get("is_complete")
            ]
            if missing_req_sources:
                alerts.append(f"INCOMPLETE_REQUIRED_SOURCES: {','.join(sorted(missing_req_sources))}")
            if processed < len(members):
                alerts.append(f"INCOMPLETE_UNIVERSE_COVERAGE: {processed}/{len(members)}")

            run_status = (
                ResearchRunStatus.COMPLETED.value
                if (processed == len(members) and not missing_req_sources)
                else ResearchRunStatus.PARTIAL.value
            )

            # Demote previous latest for this session & mark current latest
            s.execute(
                update(ResearchRun)
                .where(ResearchRun.session_date == session_date, ResearchRun.id != run_id)
                .values(is_latest_for_session=False)
            )
            run_row = s.get(ResearchRun, run_id)
            assert run_row is not None
            run_row.status = run_status
            run_row.is_latest_for_session = True
            run_row.phase3_final_run_id = p3_final_run_id
            run_row.processed_securities = processed
            run_row.cleared_count = cleared_cnt
            run_row.blocked_count = blocked_cnt
            run_row.review_required_count = review_cnt
            run_row.data_incomplete_count = incomp_cnt
            run_row.fno_eligible_count = fno_elig_cnt
            run_row.fno_na_count = fno_na_cnt
            run_row.alerts_json = json.dumps(alerts)
            run_row.metrics_json = json.dumps({
                "final_100_resolved_count": final_resolved_cnt,
                "phase5_eligible_count": trade_cand_cnt,
                "ingestion_stats": ingest_stats,
            })
            run_row.completed_at = _utcnow()
            run_row.duration_seconds = duration
            s.commit()

        return self.get_run_coverage(run_id)

    def review_event(
        self,
        event_id: str,
        *,
        actor: str,
        new_review_status: str,
        rationale: str,
        new_event_status: str | None = None,
        new_risk_severity: str | None = None,
    ) -> dict[str, Any]:
        """Authorized, audited reviewer override on a canonical ResearchEventCluster (Section 14 & 17)."""
        if not actor or not rationale.strip():
            raise ValueError("Reviewer actor ID and non-empty rationale are strictly required.")
        with self._session_factory() as s:
            evt = s.get(ResearchEventCluster, event_id)
            if evt is None:
                raise ValueError(f"Event {event_id} not found.")
            prior_state = f"{evt.review_status}/{evt.event_status}/{evt.risk_severity}"
            changed: dict[str, Any] = {"review_status": {"from": evt.review_status, "to": new_review_status}}
            evt.review_status = new_review_status
            if new_event_status:
                changed["event_status"] = {"from": evt.event_status, "to": new_event_status}
                evt.event_status = new_event_status
            if new_risk_severity:
                changed["risk_severity"] = {"from": evt.risk_severity, "to": new_risk_severity}
                evt.risk_severity = new_risk_severity
            evt.revision_number += 1
            new_state = f"{evt.review_status}/{evt.event_status}/{evt.risk_severity}"

            rev = ResearchEventRevision(
                event_id=evt.id,
                revision_number=evt.revision_number,
                prior_status=prior_state,
                new_status=new_state,
                changed_fields_json=json.dumps(changed),
                reason=redact_secrets(rationale),
                actor=actor,
                source_timestamp=_utcnow(),
            )
            s.add(rev)
            s.commit()
            return {
                "event_id": evt.id,
                "symbol": evt.symbol,
                "revision_number": evt.revision_number,
                "prior_status": prior_state,
                "new_status": new_state,
                "actor": actor,
                "rationale": rev.reason,
                "reviewed_at": rev.created_at.isoformat(),
            }

    def get_run_coverage(self, run_id: str) -> dict[str, Any]:
        """Return full Section 14/15 coverage manifest & source-health summary for a Phase 4 run."""
        with self._session_factory() as s:
            r = s.get(ResearchRun, run_id)
            if r is None:
                raise ValueError(f"ResearchRun {run_id} not found.")
            src_cov = json.loads(r.source_coverage_json or "{}")
            metrics = json.loads(r.metrics_json or "{}")
            alerts = json.loads(r.alerts_json or "[]")
            incomplete_syms = [
                row.symbol
                for row in s.scalars(
                    select(ResearchReportSnapshot)
                    .where(
                        ResearchReportSnapshot.research_run_id == run_id,
                        ResearchReportSnapshot.clearance_state == ClearanceState.DATA_INCOMPLETE.value,
                    )
                    .limit(100)
                ).all()
            ]
            return {
                "run_id": r.id,
                "as_of": r.session_date.isoformat(),
                "session_date": r.session_date.isoformat(),
                "status": r.status,
                "is_latest_for_session": r.is_latest_for_session,
                "phase2_run_id": r.phase2_run_id,
                "phase3_provisional_run_id": r.phase3_provisional_run_id,
                "phase3_final_run_id": r.phase3_final_run_id,
                "model_version": r.model_version,
                "config_hash": r.config_hash,
                "source_watermark_hash": r.source_watermark_hash,
                "data_mode": r.data_mode,
                "coverage": {
                    "expected_securities": r.expected_securities,
                    "processed_securities": r.processed_securities,
                    "coverage_pct": round((r.processed_securities / float(r.expected_securities)) * 100.0, 2) if r.expected_securities else 0.0,
                    "cleared_count": r.cleared_count,
                    "blocked_count": r.blocked_count,
                    "review_required_count": r.review_required_count,
                    "data_incomplete_count": r.data_incomplete_count,
                    "fno_eligible_count": r.fno_eligible_count,
                    "fno_na_count": r.fno_na_count,
                    "final_100_resolved_count": metrics.get("final_100_resolved_count", 0),
                    "phase5_eligible_count": metrics.get("phase5_eligible_count", 0),
                    "incomplete_symbols_sample": incomplete_syms,
                },
                "source_freshness": src_cov,
                "metrics": metrics,
                "alerts": alerts,
                "reason_codes": alerts,
                "duration_seconds": r.duration_seconds,
                "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            }
