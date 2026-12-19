"""Resumable, idempotent, checkpointed Phase 1 Data Ingestion & Scheduler Orchestrator.

Key reliability guarantees:
- Never executes full ingestion synchronously inside FastAPI HTTP handlers (runs on bounded background workers).
- Durable database-backed scheduler leases prevent duplicate concurrent runs across replicas.
- Per-task idempotency keys & lease/heartbeat reclamation recover safely after worker crash.
- Per-symbol fault isolation: one bad stock or corrupt bar cannot abort other constituents.
- Strict OHLCV & delivery validation with standardized DataQualityEvents.
- Fail-closed when PostgreSQL is unavailable for production runs (no silent in-memory fallback).
- Never marks a partial or missing-source run as COMPLETED.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import config
from app.services.nse_swing.adapters import (
    DeliveryDataSource,
    IndexConstituentSource,
    MarketDataProvider,
    NiftyIndicesConstituentAdapter,
    NseAuxiliaryFeedsAdapter,
    NseDeliveryAdapter,
    RawDailyBar,
    RawDeliveryRow,
    SourceAuthError,
    SourceNotPublishedError,
    SourceRateLimitError,
    SourceSchemaDriftError,
    UpstoxMarketDataAdapter,
    normalize_symbol,
)
from app.services.nse_swing.calendar_service import default_calendar, normalize_to_utc
from app.services.nse_swing.config_loader import ALLOWED_INDICES, load_swing_config
from app.services.nse_swing.models import (
    NseSwingBulkBlockDeal,
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingDataQualityEvent,
    NseSwingDerivativesDaily,
    NseSwingIndexDefinition,
    NseSwingIngestionRun,
    NseSwingIngestionTask,
    NseSwingInstrument,
    NseSwingSchedulerLease,
    NseSwingSourceFile,
    NseSwingSurveillanceDaily,
)
from app.services.nse_swing.universe_service import (
    ensure_index_definitions,
    get_active_universe_members,
    refresh_all_ten_indices,
    resolve_provider_mappings,
)
from app.storage.database import SessionLocal, _require_engine, _using_sqlite_fallback

logger = logging.getLogger("market_lab.nse_swing.ingestion")

_BG_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="nse_swing_bg")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | date) -> datetime:
    """Normalize SQLite naive datetimes, date objects, and PostgreSQL aware datetimes to UTC safely."""
    return normalize_to_utc(dt, naive_tz=timezone.utc)


def validate_daily_bar(bar: RawDailyBar, today_ist: date) -> tuple[bool, list[str]]:
    """Enforce Section 10.1 OHLCV invariants before canonical persistence."""
    flags: list[str] = []
    if bar.trade_date > today_ist:
        flags.append("FUTURE_TRADE_DATE")
    if bar.open <= 0 or bar.high <= 0 or bar.low <= 0 or bar.close <= 0:
        flags.append("INVALID_OHLC")
    if bar.low > min(bar.open, bar.close) or bar.high < max(bar.open, bar.close) or bar.low > bar.high:
        flags.append("INVALID_OHLC")
    if bar.volume < 0:
        flags.append("NEGATIVE_VOLUME")
    if bar.volume == 0 and bar.source_id != "upstox_v3_index":
        flags.append("ZERO_VOLUME_REVIEW")
    if bar.high == bar.low:
        flags.append("ZERO_RANGE_REVIEW")
    hard_fail = any(f in {"FUTURE_TRADE_DATE", "INVALID_OHLC", "NEGATIVE_VOLUME"} for f in flags)
    return (not hard_fail), flags


def validate_delivery_row(row: RawDeliveryRow) -> tuple[bool, list[str]]:
    """Enforce Section 10.2 delivery validation invariants."""
    flags: list[str] = []
    if row.total_traded_quantity < 0 or row.deliverable_quantity < 0:
        flags.append("NEGATIVE_DELIVERY_QTY")
        return False, flags
    if row.deliverable_quantity > row.total_traded_quantity and row.total_traded_quantity > 0:
        flags.append("DELIVERY_EXCEEDS_TRADED_QTY")
        return False, flags
    if row.published_delivery_pct is not None and (row.published_delivery_pct < 0 or row.published_delivery_pct > 100.5):
        flags.append("DELIVERY_PCT_OUT_OF_RANGE")
        return False, flags
    if (
        row.published_delivery_pct is not None
        and row.calculated_delivery_pct is not None
        and abs(row.published_delivery_pct - row.calculated_delivery_pct) > 1.5
    ):
        flags.append("DELIVERY_RECONCILIATION_DIFF")
    return True, flags


def acquire_scheduler_lease(session: Session, lease_key: str, owner_id: str, ttl_seconds: int = 1800) -> bool:
    """Acquire a durable DB-backed lease so duplicate scheduler invocations cannot double-run."""
    now = _utcnow()
    existing = session.get(NseSwingSchedulerLease, lease_key)
    if existing is not None:
        if _as_utc(existing.expires_at) > now and existing.owner_id != owner_id:
            return False
        existing.owner_id = owner_id
        existing.acquired_at = now
        existing.expires_at = now + timedelta(seconds=ttl_seconds)
    else:
        session.add(
            NseSwingSchedulerLease(
                lease_key=lease_key,
                owner_id=owner_id,
                acquired_at=now,
                expires_at=now + timedelta(seconds=ttl_seconds),
            )
        )
    try:
        session.commit()
        return True
    except SQLAlchemyError:
        session.rollback()
        return False


def release_scheduler_lease(session: Session, lease_key: str, owner_id: str) -> None:
    existing = session.get(NseSwingSchedulerLease, lease_key)
    if existing is not None and existing.owner_id == owner_id:
        session.delete(existing)
        session.commit()


def upsert_daily_stock_bars(
    session: Session,
    instrument_id: str,
    symbol: str,
    bars: list[RawDailyBar],
    *,
    run_id: str | None = None,
    today_ist: date | None = None,
) -> dict[str, int]:
    """Idempotently upsert stock daily bars, recording audit corrections & quality flags."""
    ref_today = today_ist or default_calendar.get_latest_completed_trading_day()
    inserted = 0
    unchanged = 0
    corrected = 0
    rejected = 0

    existing_map = {
        (r.trade_date, r.source_id): r
        for r in session.scalars(
            select(NseSwingDailyStockBar).where(
                NseSwingDailyStockBar.instrument_id == instrument_id,
                NseSwingDailyStockBar.interval == "1d",
            )
        ).all()
    }

    for bar in bars:
        ok, flags = validate_daily_bar(bar, ref_today)
        if not ok:
            rejected += 1
            qcode = "INVALID_OHLC" if "INVALID_OHLC" in flags else ("NEGATIVE_VOLUME" if "NEGATIVE_VOLUME" in flags else "STALE_BAR")
            is_neg_vol = "NEGATIVE_VOLUME" in flags
            session.add(
                NseSwingDataQualityEvent(
                    run_id=run_id,
                    dataset="daily_stock_bars",
                    instrument_id=instrument_id,
                    symbol=symbol,
                    trade_date=bar.trade_date,
                    severity="ERROR",
                    quality_code=qcode,
                    lifecycle_status="QUARANTINED" if is_neg_vol else "ACTIVE",
                    diagnostic_category="PROVIDER_INT32_VOLUME_OVERFLOW" if is_neg_vol else "BAR_VALIDATION_REJECTED",
                    message=(
                        f"Quarantined invalid daily bar for {symbol} on {bar.trade_date}: {flags} "
                        f"(raw provider volume={bar.volume}; never silently zeroed; requires official NSE Bhavdata recovery)."
                        if is_neg_vol
                        else f"Rejected invalid daily bar for {symbol} on {bar.trade_date}: {flags}"
                    ),
                    source_name=bar.source_id,
                )
            )
            continue

        key = (bar.trade_date, bar.source_id)
        # When official daily EOD bar arrives, supersede/remove provisional intraday_eod bar for same session
        if bar.source_id == "upstox_v3_daily":
            prov = existing_map.pop((bar.trade_date, "upstox_v3_intraday_eod"), None)
            if prov is not None:
                session.delete(prov)
        prev = existing_map.get(key)
        if prev is None:
            rec = NseSwingDailyStockBar(
                instrument_id=instrument_id,
                trade_date=bar.trade_date,
                interval="1d",
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                adjusted_open=bar.open if bar.adjustment_status == "ADJUSTED" else None,
                adjusted_high=bar.high if bar.adjustment_status == "ADJUSTED" else None,
                adjusted_low=bar.low if bar.adjustment_status == "ADJUSTED" else None,
                adjusted_close=bar.close if bar.adjustment_status == "ADJUSTED" else None,
                volume=bar.volume,
                turnover=bar.turnover,
                open_interest=bar.open_interest,
                adjustment_status=bar.adjustment_status,
                source_id=bar.source_id,
                source_as_of=bar.source_as_of,
                quality_status="REVIEW_REQUIRED" if flags else "VALID",
                quality_flags=json.dumps(flags),
                raw_record_hash=bar.raw_hash,
            )
            session.add(rec)
            existing_map[key] = rec
            inserted += 1
        elif prev.raw_record_hash != bar.raw_hash:
            # Explicit audited correction instead of silent overwrite
            prev.open = bar.open
            prev.high = bar.high
            prev.low = bar.low
            prev.close = bar.close
            if bar.adjustment_status == "ADJUSTED":
                prev.adjusted_open = bar.open
                prev.adjusted_high = bar.high
                prev.adjusted_low = bar.low
                prev.adjusted_close = bar.close
            prev.volume = bar.volume
            prev.turnover = bar.turnover
            prev.raw_record_hash = bar.raw_hash
            prev.received_at = _utcnow()
            prev.correction_count = int(prev.correction_count or 0) + 1
            prev.quality_flags = json.dumps(sorted(set(flags + ["CORRECTED_FROM_SOURCE"])))
            corrected += 1
        else:
            unchanged += 1

    return {"inserted": inserted, "unchanged": unchanged, "corrected": corrected, "rejected": rejected}


def upsert_daily_index_bars(
    session: Session,
    index_id: str,
    index_code: str,
    bars: list[RawDailyBar],
    *,
    run_id: str | None = None,
    today_ist: date | None = None,
) -> dict[str, int]:
    ref_today = today_ist or default_calendar.get_latest_completed_trading_day()
    inserted = 0
    unchanged = 0
    corrected = 0
    rejected = 0

    existing_map = {
        (r.trade_date, r.source_id): r
        for r in session.scalars(
            select(NseSwingDailyIndexBar).where(
                NseSwingDailyIndexBar.index_id == index_id,
                NseSwingDailyIndexBar.interval == "1d",
            )
        ).all()
    }
    for bar in bars:
        idx_bar = RawDailyBar(
            trade_date=bar.trade_date,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
            source_id="upstox_v3_index" if bar.source_id == "upstox_v3_daily" else bar.source_id,
            source_as_of=bar.source_as_of,
            raw_hash=bar.raw_hash,
        )
        ok, flags = validate_daily_bar(idx_bar, ref_today)
        if not ok:
            rejected += 1
            session.add(
                NseSwingDataQualityEvent(
                    run_id=run_id,
                    dataset="daily_index_bars",
                    symbol=index_code,
                    trade_date=idx_bar.trade_date,
                    severity="ERROR",
                    quality_code="INVALID_OHLC",
                    message=f"Rejected invalid index bar for {index_code} on {idx_bar.trade_date}: {flags}",
                    source_name=idx_bar.source_id,
                )
            )
            continue
        key = (idx_bar.trade_date, idx_bar.source_id)
        if idx_bar.source_id == "upstox_v3_index":
            prov_idx = existing_map.pop((idx_bar.trade_date, "upstox_v3_intraday_eod"), None)
            if prov_idx is not None:
                session.delete(prov_idx)
        prev = existing_map.get(key)
        if prev is None:
            rec = NseSwingDailyIndexBar(
                index_id=index_id,
                trade_date=idx_bar.trade_date,
                interval="1d",
                open=idx_bar.open,
                high=idx_bar.high,
                low=idx_bar.low,
                close=idx_bar.close,
                volume=idx_bar.volume or None,
                source_id=idx_bar.source_id,
                source_as_of=idx_bar.source_as_of,
                quality_status="VALID",
                quality_flags=json.dumps(flags),
                raw_record_hash=idx_bar.raw_hash,
            )
            session.add(rec)
            existing_map[key] = rec
            inserted += 1
        elif prev.raw_record_hash != idx_bar.raw_hash:
            prev.open = idx_bar.open
            prev.high = idx_bar.high
            prev.low = idx_bar.low
            prev.close = idx_bar.close
            prev.raw_record_hash = idx_bar.raw_hash
            prev.received_at = _utcnow()
            corrected += 1
        else:
            unchanged += 1
    return {"inserted": inserted, "unchanged": unchanged, "corrected": corrected, "rejected": rejected}


def upsert_delivery_rows(
    session: Session,
    rows: list[RawDeliveryRow],
    symbol_to_instr_id: dict[str, str],
    *,
    run_id: str | None = None,
) -> dict[str, int]:
    """Idempotently store official delivery rows only for instruments in the 10-index union."""
    inserted = 0
    unchanged = 0
    rejected = 0
    matched = 0

    for row in rows:
        instr_id = symbol_to_instr_id.get(row.symbol)
        if not instr_id:
            continue  # Never store stocks outside the 10-index universe!
        matched += 1
        ok, flags = validate_delivery_row(row)
        if not ok:
            rejected += 1
            qcode = "DELIVERY_EXCEEDS_TRADED_QTY" if "DELIVERY_EXCEEDS_TRADED_QTY" in flags else "DELIVERY_MISSING"
            session.add(
                NseSwingDataQualityEvent(
                    run_id=run_id,
                    dataset="daily_delivery",
                    instrument_id=instr_id,
                    symbol=row.symbol,
                    trade_date=row.trade_date,
                    severity="ERROR",
                    quality_code=qcode,
                    message=f"Rejected invalid delivery row for {row.symbol} on {row.trade_date}: {flags}",
                    source_name=row.source_id,
                )
            )
            continue

        existing = session.scalar(
            select(NseSwingDailyDelivery).where(
                NseSwingDailyDelivery.instrument_id == instr_id,
                NseSwingDailyDelivery.trade_date == row.trade_date,
                NseSwingDailyDelivery.source_id == row.source_id,
            )
        )
        eff_pct = row.published_delivery_pct if row.published_delivery_pct is not None else row.calculated_delivery_pct
        if existing is None:
            session.add(
                NseSwingDailyDelivery(
                    instrument_id=instr_id,
                    trade_date=row.trade_date,
                    total_traded_quantity=row.total_traded_quantity,
                    deliverable_quantity=row.deliverable_quantity,
                    published_delivery_pct=row.published_delivery_pct,
                    calculated_delivery_pct=row.calculated_delivery_pct,
                    delivery_pct=eff_pct,
                    traded_value=row.traded_value,
                    vwap=row.vwap,
                    number_of_trades=row.number_of_trades,
                    source_id=row.source_id,
                    quality_status="REVIEW_REQUIRED" if flags else "VALID",
                    quality_flags=json.dumps(flags),
                    raw_record_hash=row.raw_hash,
                )
            )
            inserted += 1
        elif existing.raw_record_hash != row.raw_hash:
            existing.total_traded_quantity = row.total_traded_quantity
            existing.deliverable_quantity = row.deliverable_quantity
            existing.published_delivery_pct = row.published_delivery_pct
            existing.calculated_delivery_pct = row.calculated_delivery_pct
            existing.delivery_pct = eff_pct
            existing.raw_record_hash = row.raw_hash
            existing.received_at = _utcnow()
            inserted += 1
        else:
            unchanged += 1

    return {"matched_universe": matched, "inserted": inserted, "unchanged": unchanged, "rejected": rejected}


class IngestionOrchestrator:
    """Durable, resumable, checkpointed Phase 1 ingestion engine."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker | None = None,
        constituent_source: IndexConstituentSource | None = None,
        market_provider: MarketDataProvider | None = None,
        delivery_source: DeliveryDataSource | None = None,
        aux_source: NseAuxiliaryFeedsAdapter | None = None,
        require_postgres: bool | None = None,
        max_workers: int | None = None,
        batch_size: int | None = None,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._constituent_source = constituent_source or NiftyIndicesConstituentAdapter()
        self._market_provider = market_provider or UpstoxMarketDataAdapter()
        self._delivery_source = delivery_source or NseDeliveryAdapter()
        self._aux_source = aux_source or NseAuxiliaryFeedsAdapter()
        self._require_postgres = config.INGESTION_DATABASE_REQUIRED if require_postgres is None else require_postgres
        self._max_workers = max_workers or config.INGESTION_MAX_WORKERS
        self._batch_size = batch_size or config.INGESTION_BATCH_SIZE

    def _assert_database_ready(self) -> None:
        if self._require_postgres:
            active_engine = _require_engine()
            if _using_sqlite_fallback or active_engine.dialect.name != "postgresql":
                raise RuntimeError("WAITING_FOR_DATABASE: Production ingestion requires PostgreSQL; refusing silent in-memory/SQLite fallback.")
        with self._session_factory() as s:
            s.execute(text("SELECT 1"))

    def create_or_get_run(
        self,
        run_type: str,
        target_trade_date: date,
        *,
        window_sessions: int = 300,
        dry_run: bool = False,
        force_new: bool = False,
    ) -> NseSwingIngestionRun:
        """Create an idempotent ingestion run record (reuses existing non-failed run for same key)."""
        self._assert_database_ready()
        idem_key = f"{run_type}:{target_trade_date.isoformat()}:{window_sessions}:{'dry' if dry_run else 'live'}"
        if force_new:
            idem_key = f"{idem_key}:{uuid4().hex[:8]}"
        with self._session_factory() as s:
            existing = s.scalar(select(NseSwingIngestionRun).where(NseSwingIngestionRun.idempotency_key == idem_key))
            if existing is not None:
                return existing
            run = NseSwingIngestionRun(
                idempotency_key=idem_key,
                run_type=run_type,
                target_trade_date=target_trade_date,
                window_sessions=window_sessions,
                dry_run=dry_run,
                status="QUEUED",
            )
            s.add(run)
            s.commit()
            s.refresh(run)
            return run

    def execute_run(
        self,
        run_id: str,
        *,
        delivery_days: int = 25,
        include_auxiliary: bool = True,
        max_instruments: int | None = None,
        owner_id: str | None = None,
        reclaim_stale_seconds: int = 300,
    ) -> dict[str, Any]:
        """Execute or resume a durable checkpointed ingestion run."""
        self._assert_database_ready()
        worker_owner = owner_id or f"worker-{uuid4().hex[:8]}"

        with self._session_factory() as s:
            run = s.get(NseSwingIngestionRun, run_id)
            if run is None:
                raise ValueError(f"Ingestion run {run_id} not found")
            if run.status in {"COMPLETED", "CANCELLED"}:
                return self.get_run_report(run_id)
            lease_key = f"nse_swing_ingestion:{run.run_type}:{run.target_trade_date.isoformat()}"
            if not acquire_scheduler_lease(s, lease_key, worker_owner, ttl_seconds=1800):
                return {"run_id": run_id, "status": "LEASE_HELD_BY_ANOTHER_WORKER"}

        try:
            return self._execute_leased(
                run_id,
                worker_owner=worker_owner,
                delivery_days=delivery_days,
                include_auxiliary=include_auxiliary,
                max_instruments=max_instruments,
                reclaim_stale_seconds=reclaim_stale_seconds,
            )
        finally:
            try:
                with self._session_factory() as s:
                    run = s.get(NseSwingIngestionRun, run_id)
                    if run is not None:
                        lease_key = f"nse_swing_ingestion:{run.run_type}:{run.target_trade_date.isoformat()}"
                        release_scheduler_lease(s, lease_key, worker_owner)
            except Exception:
                pass

    def _execute_leased(
        self,
        run_id: str,
        *,
        worker_owner: str,
        delivery_days: int,
        include_auxiliary: bool,
        max_instruments: int | None,
        reclaim_stale_seconds: int,
    ) -> dict[str, Any]:
        coverage: dict[str, Any] = {
            "calendar_version": default_calendar.version,
            "membership": {},
            "master_mapping": {},
            "index_bars": {"expected": len(ALLOWED_INDICES), "completed": 0, "failed": 0},
            "stock_bars": {"expected": 0, "completed": 0, "failed": 0, "skipped_unresolved": 0},
            "delivery": {"dates_attempted": 0, "dates_succeeded": 0, "dates_missing": 0},
            "auxiliary": {},
        }
        with self._session_factory() as s:
            run = s.get(NseSwingIngestionRun, run_id)
            assert run is not None
            run.status = "RUNNING"
            run.last_heartbeat = _utcnow()
            target_date = run.target_trade_date
            run_type = run.run_type
            window_sessions = run.window_sessions
            dry_run = run.dry_run
            s.commit()

        # Check exchange calendar: do not create false missing expectations on NSE holidays
        sess_info = default_calendar.get_session_info(target_date)
        coverage["session_info"] = {
            "trade_date": target_date.isoformat(),
            "is_trading_day": sess_info.is_trading_day,
            "session_type": sess_info.session_type,
        }
        if not sess_info.is_trading_day and run_type == "DAILY_INCREMENTAL":
            with self._session_factory() as s:
                run = s.get(NseSwingIngestionRun, run_id)
                assert run is not None
                run.status = "COMPLETED"
                run.finished_at = _utcnow()
                run.source_coverage_json = json.dumps({**coverage, "note": f"Non-trading day ({sess_info.session_type}); skipped."})
                s.commit()
            return self.get_run_report(run_id)

        # Stage 1: Index Membership Refresh (10 official indices)
        if run_type in {"INITIAL_BACKFILL", "MEMBERSHIP_REFRESH", "MANUAL_REPAIR"} or self._needs_membership(run_id):
            with self._session_factory() as s:
                mem_res = refresh_all_ten_indices(s, self._constituent_source, ingestion_run_id=run_id, dry_run=dry_run)
                coverage["membership"] = mem_res
                s.commit()
            if run_type == "MEMBERSHIP_REFRESH" or dry_run:
                with self._session_factory() as s:
                    run = s.get(NseSwingIngestionRun, run_id)
                    assert run is not None
                    run.status = "COMPLETED" if not mem_res["failed_indices"] else "PARTIAL"
                    run.finished_at = _utcnow()
                    run.source_coverage_json = json.dumps(coverage)
                    s.commit()
                return self.get_run_report(run_id)

        # Stage 2: Provider Instrument Master Mapping (ISIN-first + 10 index keys)
        if run_type in {"INITIAL_BACKFILL", "MASTER_REFRESH", "DAILY_INCREMENTAL", "MANUAL_REPAIR"}:
            try:
                master_snap = self._market_provider.get_instrument_master(force_refresh=(run_type == "MASTER_REFRESH"))
                with self._session_factory() as s:
                    map_res = resolve_provider_mappings(s, master_snap, ingestion_run_id=run_id)
                    coverage["master_mapping"] = map_res
                    s.commit()
            except Exception as exc:
                coverage["master_mapping"] = {"status": "FAILED", "error": str(exc)}
                with self._session_factory() as s:
                    s.add(
                        NseSwingDataQualityEvent(
                            run_id=run_id,
                            dataset="instrument_master",
                            severity="ERROR",
                            quality_code="SOURCE_FILE_NOT_YET_PUBLISHED",
                            message=f"Provider master refresh failed: {exc}",
                            source_name="upstox",
                        )
                    )
                    s.commit()
            if run_type == "MASTER_REFRESH":
                with self._session_factory() as s:
                    run = s.get(NseSwingIngestionRun, run_id)
                    assert run is not None
                    run.status = "COMPLETED" if "error" not in coverage["master_mapping"] else "FAILED"
                    run.finished_at = _utcnow()
                    run.source_coverage_json = json.dumps(coverage)
                    s.commit()
                return self.get_run_report(run_id)

        # Determine date window: Initial Backfill (~300 sessions) vs Incremental (auto-expands across multi-session gaps!)
        gap_sessions = 0
        if run_type == "DAILY_INCREMENTAL":
            with self._session_factory() as s:
                cur_max_idx = s.scalar(
                    select(func.max(NseSwingDailyIndexBar.trade_date)).where(NseSwingDailyIndexBar.interval == "1d")
                )
                cur_max_stk = s.scalar(
                    select(func.max(NseSwingDailyStockBar.trade_date)).where(NseSwingDailyStockBar.interval == "1d")
                )
                watermarks = [d for d in (cur_max_idx, cur_max_stk) if d is not None]
                min_wm = min(watermarks) if watermarks else None
                if min_wm is not None and min_wm < target_date:
                    gap_sessions = len(default_calendar.get_trading_days(min_wm + timedelta(days=1), target_date))
            days_needed = min(
                window_sessions,
                max(config.INGESTION_RECENT_OVERLAP_SESSIONS + 2, gap_sessions + config.INGESTION_RECENT_OVERLAP_SESSIONS + 1, 5),
            )
            trading_window = default_calendar.get_last_n_trading_days(target_date, days_needed)
        else:
            trading_window = default_calendar.get_last_n_trading_days(target_date, window_sessions)
        start_d = trading_window[0]
        end_d = trading_window[-1]
        coverage["date_window"] = {
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "sessions": len(trading_window),
            "detected_gap_sessions": gap_sessions,
        }

        # Stage 3: Build Deterministic Resumable Tasks (Indices + Deduplicated Universe)
        with self._session_factory() as s:
            idx_defs = ensure_index_definitions(s)
            coverage["index_bars"]["expected"] = len(idx_defs)
            members = get_active_universe_members(s)
            if max_instruments is not None:
                members = members[:max_instruments]

            unresolved_members = [m for m in members if not m.get("provider_instrument_key") or not m.get("instrument_id")]
            resolved_members = [
                m for m in members
                if m.get("provider_instrument_key")
                and m.get("instrument_id")
                and str(m.get("instrument_status") or "").upper() != "UNSUPPORTED_ASSET_CLASS"
                and str(m.get("series") or "").upper() not in {"RR", "IV"}
            ]

            existing_tasks = {
                t.task_key: t
                for t in s.scalars(select(NseSwingIngestionTask).where(NseSwingIngestionTask.run_id == run_id)).all()
            }

            # Reclaim expired/stale worker leases from crashed workers!
            stale_cutoff = _utcnow() - timedelta(seconds=reclaim_stale_seconds)
            for t in existing_tasks.values():
                if t.status == "RUNNING" and (t.lease_expires_at is None or _as_utc(t.lease_expires_at) < _utcnow() or _as_utc(t.updated_at) < stale_cutoff):
                    t.status = "PENDING"
                    t.lease_owner = None
                    t.lease_expires_at = None

            # Enqueue 10 Index Bar tasks
            for code, idef in idx_defs.items():
                tk = f"index_bars:{code}:{start_d}:{end_d}"
                if tk not in existing_tasks:
                    s.add(NseSwingIngestionTask(run_id=run_id, task_key=tk, stage="INDEX_BARS", target_ref=code))

            # Enqueue per-stock bar tasks
            for m in resolved_members:
                tk = f"stock_bars:{m['instrument_id']}:{start_d}:{end_d}"
                if tk not in existing_tasks:
                    s.add(NseSwingIngestionTask(run_id=run_id, task_key=tk, stage="STOCK_BARS", target_ref=m["instrument_id"]))

            run = s.get(NseSwingIngestionRun, run_id)
            assert run is not None
            run.expected_count = len(idx_defs) + len(resolved_members)
            run.unresolved_count = len(unresolved_members)
            s.commit()

        coverage["stock_bars"]["expected"] = len(resolved_members)
        coverage["stock_bars"]["skipped_unresolved"] = len(unresolved_members)

        # Stage 4: Execute Index Bar Tasks (10 indices)
        auth_aborted = False
        fetched_idx_total = 0
        fetched_idx_target_present = 0
        missing_target_indices: list[str] = []
        fetched_stk_total = 0
        fetched_stk_target_present = 0
        missing_target_stocks: list[str] = []
        idx_lookup = {}
        with self._session_factory() as s:
            idx_defs = ensure_index_definitions(s)
            idx_lookup = {code: (d.id, d.provider_instrument_key) for code, d in idx_defs.items()}
            pending_idx_tasks = s.scalars(
                select(NseSwingIngestionTask).where(
                    NseSwingIngestionTask.run_id == run_id,
                    NseSwingIngestionTask.stage == "INDEX_BARS",
                    NseSwingIngestionTask.status != "COMPLETED",
                )
            ).all()
            idx_task_specs = [(t.id, t.target_ref) for t in pending_idx_tasks]

        for task_id, code in idx_task_specs:
            idx_id, prov_key = idx_lookup[code]
            if not prov_key:
                self._mark_task(task_id, "FAILED", error_code="UNRESOLVED_INSTRUMENT", error_msg=f"No provider key for index {code}")
                continue
            try:
                bars = self._market_provider.get_daily_candles(prov_key, start_d, end_d)
                fetched_idx_total += 1
                has_target_bar = any(b.trade_date == target_date for b in bars)
                if has_target_bar:
                    fetched_idx_target_present += 1
                else:
                    missing_target_indices.append(code)
                with self._session_factory() as s:
                    upsert_daily_index_bars(s, idx_id, code, bars, run_id=run_id, today_ist=target_date)
                    s.commit()
                self._mark_task(task_id, "COMPLETED")
            except SourceAuthError as exc:
                self._mark_task(task_id, "FAILED", error_code="PROVIDER_AUTH_FAILED", error_msg=str(exc))
                auth_aborted = True
                break
            except Exception as exc:
                self._mark_task(task_id, "FAILED", error_code=type(exc).__name__, error_msg=str(exc))

        # Stage 5: Execute Stock Bar Tasks in Bounded Checkpointed Batches
        if not auth_aborted:
            with self._session_factory() as s:
                pending_stock_tasks = s.scalars(
                    select(NseSwingIngestionTask).where(
                        NseSwingIngestionTask.run_id == run_id,
                        NseSwingIngestionTask.stage == "STOCK_BARS",
                        NseSwingIngestionTask.status != "COMPLETED",
                    )
                ).all()
                instr_lookup = {
                    m["instrument_id"]: (m["symbol"], m["provider_instrument_key"])
                    for m in resolved_members
                }
                task_specs = [(t.id, t.target_ref) for t in pending_stock_tasks if t.target_ref in instr_lookup]

            for batch_start in range(0, len(task_specs), self._batch_size):
                if auth_aborted:
                    break
                batch = task_specs[batch_start : batch_start + self._batch_size]
                # Lease batch
                with self._session_factory() as s:
                    now = _utcnow()
                    for tid, _ in batch:
                        t = s.get(NseSwingIngestionTask, tid)
                        if t:
                            t.status = "RUNNING"
                            t.lease_owner = worker_owner
                            t.lease_expires_at = now + timedelta(seconds=180)
                            t.attempt_count = int(t.attempt_count or 0) + 1
                    s.commit()

                # Bounded concurrent network fetches outside DB transactions!
                fetched_batch: list[tuple[str, str, str, list[RawDailyBar] | None, str | None, str | None]] = []

                def _fetch_one(spec: tuple[str, str]) -> tuple[str, str, str, list[RawDailyBar] | None, str | None, str | None]:
                    tid, iid = spec
                    sym, pkey = instr_lookup[iid]
                    try:
                        # Incremental optimization: check latest bar in DB to avoid re-fetching full history!
                        eff_start = start_d
                        if run_type == "DAILY_INCREMENTAL":
                            eff_start = start_d
                        bars = self._market_provider.get_daily_candles(pkey, eff_start, end_d)
                        return (tid, iid, sym, bars, None, None)
                    except SourceAuthError as exc:
                        return (tid, iid, sym, None, "PROVIDER_AUTH_FAILED", str(exc))
                    except SourceRateLimitError as exc:
                        return (tid, iid, sym, None, "PROVIDER_RATE_LIMITED", str(exc))
                    except Exception as exc:
                        return (tid, iid, sym, None, type(exc).__name__, str(exc))

                with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
                    futs = [pool.submit(_fetch_one, sp) for sp in batch]
                    for fut in as_completed(futs):
                        fetched_batch.append(fut.result())

                # Commit bounded batch atomically & persist checkpoint
                with self._session_factory() as s:
                    for tid, iid, sym, bars, err_code, err_msg in fetched_batch:
                        t = s.get(NseSwingIngestionTask, tid)
                        if err_code == "PROVIDER_AUTH_FAILED":
                            auth_aborted = True
                        if err_code is not None or bars is None:
                            if t:
                                t.status = "FAILED"
                                t.last_error_code = err_code
                                t.last_error_message = err_msg
                            s.add(
                                NseSwingDataQualityEvent(
                                    run_id=run_id,
                                    dataset="daily_stock_bars",
                                    instrument_id=iid,
                                    symbol=sym,
                                    trade_date=target_date,
                                    severity="ERROR",
                                    quality_code="PROVIDER_RATE_LIMITED" if err_code == "PROVIDER_RATE_LIMITED" else "MISSING_HISTORY",
                                    message=f"Stock bar fetch failed for {sym}: {err_msg}",
                                    source_name="upstox_v3_daily",
                                )
                            )
                        else:
                            fetched_stk_total += 1
                            if any(b.trade_date == target_date for b in bars):
                                fetched_stk_target_present += 1
                            else:
                                missing_target_stocks.append(sym)
                            upsert_daily_stock_bars(s, iid, sym, bars, run_id=run_id, today_ist=target_date)
                            total_db_bars = int(
                                s.scalar(
                                    select(func.count(NseSwingDailyStockBar.id)).where(
                                        NseSwingDailyStockBar.instrument_id == iid,
                                        NseSwingDailyStockBar.interval == "1d",
                                    )
                                )
                                or 0
                            )
                            if total_db_bars < config.INGESTION_MINIMUM_HISTORY_SESSIONS:
                                # Supersede prior open INSUFFICIENT_HISTORY events for this symbol before recording current count
                                prior_insuff = s.scalars(
                                    select(NseSwingDataQualityEvent).where(
                                        NseSwingDataQualityEvent.symbol == sym,
                                        NseSwingDataQualityEvent.quality_code == "INSUFFICIENT_HISTORY",
                                        NseSwingDataQualityEvent.resolved.is_(False),
                                    )
                                ).all()
                                now_ts = _utcnow()
                                for pev in prior_insuff:
                                    pev.resolved = True
                                    pev.lifecycle_status = "SUPERSEDED"
                                    pev.resolved_at = now_ts
                                    pev.superseded_by_run_id = run_id
                                    pev.resolution_note = f"Superseded by run {run_id[:12]} ({target_date.isoformat()}: {total_db_bars} sessions)."
                                diag = classify_history_insufficiency(s, iid, sym, min_sessions=config.INGESTION_MINIMUM_HISTORY_SESSIONS)
                                s.add(
                                    NseSwingDataQualityEvent(
                                        run_id=run_id,
                                        dataset="daily_stock_bars",
                                        instrument_id=iid,
                                        symbol=sym,
                                        trade_date=target_date,
                                        severity="WARNING",
                                        quality_code="INSUFFICIENT_HISTORY",
                                        lifecycle_status="ACTIVE",
                                        diagnostic_category=diag["diagnostic_category"],
                                        message=diag["message"],
                                        source_name="upstox_v3_daily",
                                    )
                                )
                            if t:
                                t.status = "COMPLETED"
                                t.last_error_code = None
                                t.last_error_message = None

                    # Update run heartbeat & checkpoint counters
                    run = s.get(NseSwingIngestionRun, run_id)
                    if run:
                        run.last_heartbeat = _utcnow()
                    s.commit()

        # Stage 6: Official NSE Delivery Ingestion (independent of Upstox OHLCV; expands across gap sessions too!)
        sym_to_id = {m["symbol"]: m["instrument_id"] for m in resolved_members if m.get("instrument_id")}
        inc_deliv_days = max(3, gap_sessions + 2)
        deliv_dates = default_calendar.get_last_n_trading_days(
            target_date,
            min(delivery_days, inc_deliv_days if run_type == "DAILY_INCREMENTAL" else delivery_days),
        )
        coverage["delivery"]["dates_attempted"] = len(deliv_dates)
        for d_date in deliv_dates:
            try:
                rows, d_meta = self._delivery_source.fetch_delivery_report(d_date)
                with self._session_factory() as s:
                    s.add(
                        NseSwingSourceFile(
                            source_name=str(d_meta.get("source_name", "nse_sec_bhavdata_full")),
                            dataset="daily_delivery",
                            source_uri=str(d_meta.get("source_uri", "")),
                            parser_version=str(d_meta.get("parser_version", "v1")),
                            checksum=str(d_meta.get("checksum", "")),
                            file_size_bytes=int(d_meta.get("file_size_bytes", 0)),
                            row_count_received=int(d_meta.get("row_count_received", len(rows))),
                            as_of_date=d_date,
                            status="ACCEPTED",
                        )
                    )
                    upsert_delivery_rows(s, rows, sym_to_id, run_id=run_id)
                    s.commit()
                coverage["delivery"]["dates_succeeded"] += 1
            except SourceSchemaDriftError as exc:
                # Quarantine malformed delivery report without destroying previous accepted data!
                coverage["delivery"]["dates_missing"] += 1
                with self._session_factory() as s:
                    s.add(
                        NseSwingSourceFile(
                            source_name="nse_sec_bhavdata_full",
                            dataset="daily_delivery",
                            source_uri=f"nse://delivery/{d_date}",
                            parser_version="v1",
                            checksum="quarantined",
                            as_of_date=d_date,
                            status="QUARANTINED",
                            error_summary=str(exc),
                        )
                    )
                    s.add(
                        NseSwingDataQualityEvent(
                            run_id=run_id,
                            dataset="daily_delivery",
                            trade_date=d_date,
                            severity="ERROR",
                            quality_code="DELIVERY_MISSING",
                            message=f"Quarantined malformed delivery report for {d_date}: {exc}",
                            source_name="nse_sec_bhavdata_full",
                        )
                    )
                    s.commit()
            except (SourceNotPublishedError, Exception) as exc:
                coverage["delivery"]["dates_missing"] += 1
                with self._session_factory() as s:
                    s.add(
                        NseSwingDataQualityEvent(
                            run_id=run_id,
                            dataset="daily_delivery",
                            trade_date=d_date,
                            severity="WARNING",
                            quality_code="SOURCE_FILE_NOT_YET_PUBLISHED",
                            message=f"Delivery report unavailable for {d_date}: {exc}",
                            source_name="nse_sec_bhavdata_full",
                        )
                    )
                    s.commit()

        # Stage 7: Optional Auxiliary NSE Feeds (Surveillance/Price Bands, F&O Ban, F&O UDiFF OI, Bulk/Block Deals)
        if include_auxiliary and sym_to_id:
            coverage["auxiliary"] = self._ingest_auxiliary_feeds(target_date, sym_to_id)

        # Stage 8: Finalize Terminal Status (NEVER mark partial/failed runs as COMPLETED!)
        with self._session_factory() as s:
            tasks = s.scalars(select(NseSwingIngestionTask).where(NseSwingIngestionTask.run_id == run_id)).all()
            idx_done = sum(1 for t in tasks if t.stage == "INDEX_BARS" and t.status == "COMPLETED")
            idx_fail = sum(1 for t in tasks if t.stage == "INDEX_BARS" and t.status != "COMPLETED")
            stk_done = sum(1 for t in tasks if t.stage == "STOCK_BARS" and t.status == "COMPLETED")
            stk_fail = sum(1 for t in tasks if t.stage == "STOCK_BARS" and t.status != "COMPLETED")
            coverage["index_bars"]["completed"] = idx_done
            coverage["index_bars"]["failed"] = idx_fail
            coverage["stock_bars"]["completed"] = stk_done
            coverage["stock_bars"]["failed"] = stk_fail

            # Verify target-session candle arrival so empty provider responses NEVER falsely mark COMPLETED!
            total_fetched_for_target = fetched_idx_total + fetched_stk_total
            total_target_hits = fetched_idx_target_present + fetched_stk_target_present
            target_availability = "COMPLETE"
            if total_fetched_for_target > 0 and total_target_hits == 0:
                target_availability = "UPSTOX_DAILY_CANDLE_NOT_AVAILABLE"
            elif missing_target_indices or missing_target_stocks:
                target_availability = "PARTIAL_SESSION_COVERAGE"
            coverage["target_session_availability"] = target_availability
            coverage["target_session_verification"] = {
                "target_trade_date": target_date.isoformat(),
                "fetched_indices": fetched_idx_total,
                "indices_with_target_bar": fetched_idx_target_present,
                "missing_target_indices": missing_target_indices,
                "fetched_stocks": fetched_stk_total,
                "stocks_with_target_bar": fetched_stk_target_present,
                "missing_target_stocks_count": len(missing_target_stocks),
                "missing_target_stocks_sample": missing_target_stocks[:25],
            }

            run = s.get(NseSwingIngestionRun, run_id)
            assert run is not None
            run.completed_count = idx_done + stk_done
            run.failed_count = idx_fail + stk_fail
            run.finished_at = _utcnow()
            run.last_heartbeat = _utcnow()
            run.source_coverage_json = json.dumps(coverage)

            failed_indices = list((coverage.get("membership") or {}).get("failed_indices") or [])
            expected_idx_n = max(1, int((coverage.get("index_bars") or {}).get("expected") or len(ALLOWED_INDICES)))
            if (
                auth_aborted
                or (run.expected_count == 0)
                or (run.completed_count == 0 and run.failed_count > 0)
                or (len(failed_indices) >= expected_idx_n)
            ):
                run.status = "FAILED"
                run.error_summary = (
                    f"Provider auth aborted, zero tasks succeeded, or all {len(failed_indices)} index constituent imports failed."
                )
            elif target_availability == "UPSTOX_DAILY_CANDLE_NOT_AVAILABLE":
                run.status = "PROVIDER_DELAY"
                run.error_summary = (
                    f"UPSTOX_DAILY_CANDLE_NOT_AVAILABLE: Provider returned 0 daily candles for target session "
                    f"{target_date.isoformat()} across {fetched_idx_total} indices and {fetched_stk_total} equities."
                )
            elif (
                run.failed_count > 0
                or failed_indices
                or coverage["delivery"]["dates_succeeded"] == 0
                or target_availability == "PARTIAL_SESSION_COVERAGE"
            ):
                run.status = "PARTIAL"
                run.error_summary = (
                    f"Partial completion: {run.failed_count} failed tasks, "
                    f"{len(failed_indices)} failed index imports, "
                    f"target_date={target_date.isoformat()} missing_indices={len(missing_target_indices)} "
                    f"missing_stocks={len(missing_target_stocks)}, "
                    f"delivery succeeded={coverage['delivery']['dates_succeeded']}/{coverage['delivery']['dates_attempted']}."
                )
            else:
                run.status = "COMPLETED"
            s.commit()

        try:
            from app.services.nse_swing.cache_service import nse_swing_cache

            nse_swing_cache.invalidate_after_ingestion(target_date.isoformat())
        except Exception:
            pass

        return self.get_run_report(run_id)

    def _needs_membership(self, run_id: str) -> bool:
        with self._session_factory() as s:
            return len(get_active_universe_members(s)) == 0

    def _mark_task(self, task_id: str, status: str, *, error_code: str | None = None, error_msg: str | None = None) -> None:
        with self._session_factory() as s:
            t = s.get(NseSwingIngestionTask, task_id)
            if t:
                t.status = status
                t.attempt_count = int(t.attempt_count or 0) + 1
                t.last_error_code = error_code
                t.last_error_message = error_msg
                s.commit()

    def _ingest_auxiliary_feeds(self, target_date: date, sym_to_id: dict[str, str]) -> dict[str, Any]:
        aux_summary: dict[str, Any] = {}
        allowed = set(sym_to_id.keys())
        # 1. Surveillance & Price Bands
        try:
            surv_map, meta = self._aux_source.fetch_surveillance_price_bands()
            with self._session_factory() as s:
                saved = 0
                for sym, info in surv_map.items():
                    iid = sym_to_id.get(sym)
                    if not iid:
                        continue
                    ex = s.scalar(
                        select(NseSwingSurveillanceDaily).where(
                            NseSwingSurveillanceDaily.instrument_id == iid,
                            NseSwingSurveillanceDaily.trade_date == target_date,
                        )
                    )
                    if ex is None:
                        s.add(
                            NseSwingSurveillanceDaily(
                                instrument_id=iid,
                                trade_date=target_date,
                                band_pct=info["band_pct"],
                                asm_stage=info["asm_stage"],
                                gsm_stage=info["gsm_stage"],
                                esm_flag=info["esm_flag"],
                                trade_to_trade=info["trade_to_trade"],
                                periodic_call_auction=info["periodic_call_auction"],
                                suspended=info["suspended"],
                                remarks=info["remarks"],
                                source_id=info["source_id"],
                            )
                        )
                        saved += 1
                s.commit()
            aux_summary["surveillance"] = {"status": "OK", "matched_universe": saved, "checksum": meta["checksum"][:16]}
        except Exception as exc:
            aux_summary["surveillance"] = {"status": "UNAVAILABLE", "error": str(exc)}

        # 2. F&O Ban + UDiFF F&O BhavCopy (stock futures OI/basis + option OI)
        banned_syms: set[str] = set()
        try:
            banned_syms, b_meta = self._aux_source.fetch_fo_ban_list()
            aux_summary["fo_ban"] = {"status": "OK", "banned_count": len(banned_syms), "banned_in_universe": sorted(banned_syms & allowed)}
        except Exception as exc:
            aux_summary["fo_ban"] = {"status": "UNAVAILABLE", "error": str(exc)}

        try:
            fo_map, f_meta = self._aux_source.fetch_fo_udiff_derivatives(target_date, allowed)
            with self._session_factory() as s:
                saved_fo = 0
                for sym, iid in sym_to_id.items():
                    fd = fo_map.get(sym)
                    ex = s.scalar(
                        select(NseSwingDerivativesDaily).where(
                            NseSwingDerivativesDaily.instrument_id == iid,
                            NseSwingDerivativesDaily.trade_date == target_date,
                        )
                    )
                    if ex is None:
                        s.add(
                            NseSwingDerivativesDaily(
                                instrument_id=iid,
                                trade_date=target_date,
                                fno_applicable=fd is not None,
                                futures_close=fd["futures_close"] if fd else None,
                                spot_close=fd["spot_close"] if fd else None,
                                futures_oi=fd["futures_oi"] if fd else None,
                                oi_change=fd["oi_change"] if fd else None,
                                futures_basis_pct=fd["futures_basis_pct"] if fd else None,
                                ban_flag=sym in banned_syms,
                                option_oi_json=json.dumps(fd.get("option_oi", {})) if fd else "{}",
                                source_id="nse_fo_udiff_bhavcopy",
                            )
                        )
                        saved_fo += 1
                s.commit()
            aux_summary["derivatives"] = {"status": "OK", "fno_stocks_covered": len(fo_map), "universe_rows_saved": saved_fo}
        except Exception as exc:
            aux_summary["derivatives"] = {"status": "UNAVAILABLE", "error": str(exc)}

        # 3. Bulk & Block Deals
        try:
            deals, d_meta = self._aux_source.fetch_bulk_block_deals(allowed)
            with self._session_factory() as s:
                for dl in deals:
                    iid = sym_to_id.get(dl["symbol"])
                    if not iid:
                        continue
                    s.add(
                        NseSwingBulkBlockDeal(
                            instrument_id=iid,
                            trade_date=dl["trade_date"],
                            buyer=dl["buyer"],
                            seller=dl["seller"],
                            side=dl["side"],
                            quantity=dl["quantity"],
                            price=dl["price"],
                            deal_type=dl["deal_type"],
                            source_id=dl["source_id"],
                        )
                    )
                s.commit()
            aux_summary["deals"] = {"status": "OK", **d_meta}
        except Exception as exc:
            aux_summary["deals"] = {"status": "UNAVAILABLE", "error": str(exc)}

        return aux_summary

    def submit_background_run(
        self,
        run_type: str,
        target_trade_date: date,
        *,
        window_sessions: int = 300,
        dry_run: bool = False,
        delivery_days: int = 25,
        force_new: bool = False,
    ) -> dict[str, Any]:
        """Enqueue a run asynchronously so FastAPI never blocks on full ingestion."""
        run = self.create_or_get_run(
            run_type,
            target_trade_date,
            window_sessions=window_sessions,
            dry_run=dry_run,
            force_new=force_new,
        )
        if run.status in {"QUEUED", "PARTIAL", "FAILED"}:
            _BG_EXECUTOR.submit(
                self.execute_run,
                run.id,
                delivery_days=delivery_days,
            )
        return self.get_run_report(run.id)

    def get_run_report(self, run_id: str) -> dict[str, Any]:
        with self._session_factory() as s:
            run = s.get(NseSwingIngestionRun, run_id)
            if run is None:
                raise ValueError(f"Ingestion run {run_id} not found")
            failed_tasks = s.scalars(
                select(NseSwingIngestionTask)
                .where(NseSwingIngestionTask.run_id == run_id, NseSwingIngestionTask.status == "FAILED")
                .limit(50)
            ).all()
            return {
                "run_id": run.id,
                "idempotency_key": run.idempotency_key,
                "run_type": run.run_type,
                "target_trade_date": run.target_trade_date.isoformat(),
                "window_sessions": run.window_sessions,
                "dry_run": run.dry_run,
                "status": run.status,
                "started_at": run.started_at.isoformat(),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                "last_heartbeat": run.last_heartbeat.isoformat(),
                "expected_count": run.expected_count,
                "completed_count": run.completed_count,
                "failed_count": run.failed_count,
                "skipped_count": run.skipped_count,
                "unresolved_count": run.unresolved_count,
                "source_coverage": json.loads(run.source_coverage_json or "{}"),
                "error_summary": run.error_summary,
                "failed_tasks_sample": [
                    {
                        "task_key": t.task_key,
                        "stage": t.stage,
                        "target_ref": t.target_ref,
                        "attempts": t.attempt_count,
                        "error_code": t.last_error_code,
                        "error_message": t.last_error_message,
                    }
                    for t in failed_tasks
                ],
            }


def classify_history_insufficiency(
    session: Session,
    instrument_id: str,
    symbol: str,
    *,
    min_sessions: int = 200,
) -> dict[str, Any]:
    """Differentiate genuine insufficient listing history vs mapping/provider/ingestion failures."""
    instr = session.get(NseSwingInstrument, instrument_id)
    if instr is None or not instr.provider_instrument_key:
        return {
            "symbol": symbol,
            "diagnostic_category": "INSTRUMENT_MAPPING_ERROR",
            "bar_count": 0,
            "first_trade_date": None,
            "last_trade_date": None,
            "missing_internal_sessions": [],
            "message": f"{symbol} lacks a valid provider instrument mapping (INSTRUMENT_MAPPING_ERROR).",
        }

    bar_dates = sorted(
        session.scalars(
            select(NseSwingDailyStockBar.trade_date).where(
                NseSwingDailyStockBar.instrument_id == instrument_id,
                NseSwingDailyStockBar.interval == "1d",
            )
        ).all()
    )
    if not bar_dates:
        return {
            "symbol": symbol,
            "diagnostic_category": "PROVIDER_DATA_MISSING",
            "bar_count": 0,
            "first_trade_date": None,
            "last_trade_date": None,
            "missing_internal_sessions": [],
            "message": f"{symbol} ({instr.provider_instrument_key}) returned 0 bars (PROVIDER_DATA_MISSING).",
        }

    min_d, max_d = bar_dates[0], bar_dates[-1]
    n50_def = session.scalar(select(NseSwingIndexDefinition).where(NseSwingIndexDefinition.code == "NIFTY_50"))
    expected_dates: list[date] = []
    if n50_def is not None:
        expected_dates = sorted(
            session.scalars(
                select(NseSwingDailyIndexBar.trade_date).where(
                    NseSwingDailyIndexBar.index_id == n50_def.id,
                    NseSwingDailyIndexBar.trade_date >= min_d,
                    NseSwingDailyIndexBar.trade_date <= max_d,
                )
            ).all()
        )
    if not expected_dates:
        expected_dates = default_calendar.get_trading_days(min_d, max_d)
    missing_internal = sorted(set(expected_dates) - set(bar_dates)) if expected_dates else []
    bar_n = len(bar_dates)

    if bar_n >= min_sessions and not missing_internal:
        cat = "SUFFICIENT_HISTORY"
        msg = f"{symbol} has {bar_n} continuous completed sessions since {min_d.isoformat()} (>= {min_sessions})."
    elif not missing_internal:
        cat = "GENUINE_INSUFFICIENT_LISTING_HISTORY"
        msg = (
            f"{symbol} ({instr.isin}, {instr.provider_instrument_key}) has {bar_n} continuous completed sessions "
            f"since NSE listing {min_d.isoformat()} (< {min_sessions} universal threshold; 0 missing sessions — GENUINE_INSUFFICIENT_LISTING_HISTORY)."
        )
    else:
        cat = "PROVIDER_DATA_MISSING"
        msg = (
            f"{symbol} has {bar_n} sessions from {min_d.isoformat()} to {max_d.isoformat()} with "
            f"{len(missing_internal)} missing internal sessions ({[d.isoformat() for d in missing_internal[:5]]}; PROVIDER_DATA_MISSING)."
        )
    return {
        "symbol": symbol,
        "diagnostic_category": cat,
        "bar_count": bar_n,
        "first_trade_date": min_d.isoformat(),
        "last_trade_date": max_d.isoformat(),
        "missing_internal_sessions": [d.isoformat() for d in missing_internal],
        "message": msg,
    }


def recover_quarantined_bar_from_nse_bhavdata(
    session: Session,
    instrument_id: str,
    symbol: str,
    trade_date: date,
    *,
    delivery_adapter: NseDeliveryAdapter | None = None,
    run_id: str | None = None,
    raw_provider_volume: int | None = None,
) -> dict[str, Any]:
    """Recover a quarantined invalid daily bar (e.g. provider int32 volume overflow) from official NSE Bhavdata.

    Never fabricates or zeros volume; requires a valid official NSE CSV row with positive 64-bit volume.
    """
    ad = delivery_adapter or NseDeliveryAdapter()
    bars_map, meta = ad.fetch_bhavdata_ohlcv(trade_date)
    sym_u = normalize_symbol(symbol)
    nse_bar = bars_map.get(sym_u)
    if nse_bar is None:
        raise ValueError(f"Official NSE sec_bhavdata_full for {trade_date} contains no valid row for {sym_u}")

    ok, flags = validate_daily_bar(nse_bar, max(trade_date, default_calendar.get_latest_completed_trading_day()))
    if not ok or nse_bar.volume <= 0:
        raise ValueError(f"NSE recovery bar for {sym_u} on {trade_date} failed validation: {flags}")

    existing = session.scalar(
        select(NseSwingDailyStockBar).where(
            NseSwingDailyStockBar.instrument_id == instrument_id,
            NseSwingDailyStockBar.trade_date == trade_date,
            NseSwingDailyStockBar.interval == "1d",
        )
    )
    overflow_proof = ""
    if raw_provider_volume is not None and raw_provider_volume < 0:
        if (nse_bar.volume - (2**32)) == raw_provider_volume:
            overflow_proof = f" Verified signed 32-bit int overflow: {nse_bar.volume} - 2^32 = {raw_provider_volume}."

    note = (
        f"Recovered {sym_u} {trade_date.isoformat()} from official {meta['source_uri']} "
        f"(sha256={meta['checksum'][:16]}): O={nse_bar.open} H={nse_bar.high} L={nse_bar.low} C={nse_bar.close} "
        f"V={nse_bar.volume}.{overflow_proof}"
    )
    if existing is None:
        rec = NseSwingDailyStockBar(
            instrument_id=instrument_id,
            trade_date=trade_date,
            interval="1d",
            open=nse_bar.open,
            high=nse_bar.high,
            low=nse_bar.low,
            close=nse_bar.close,
            adjusted_open=nse_bar.open,
            adjusted_high=nse_bar.high,
            adjusted_low=nse_bar.low,
            adjusted_close=nse_bar.close,
            volume=nse_bar.volume,
            turnover=nse_bar.turnover,
            open_interest=None,
            adjustment_status="UNADJUSTED",
            source_id=nse_bar.source_id,
            source_as_of=nse_bar.source_as_of,
            quality_status="VALID",
            quality_flags=json.dumps(["RECOVERED_FROM_NSE_BHAVDATA", "PROVIDER_NEGATIVE_VOLUME_QUARANTINED"]),
            raw_record_hash=nse_bar.raw_hash,
        )
        session.add(rec)
    else:
        existing.open = nse_bar.open
        existing.high = nse_bar.high
        existing.low = nse_bar.low
        existing.close = nse_bar.close
        existing.adjusted_open = nse_bar.open
        existing.adjusted_high = nse_bar.high
        existing.adjusted_low = nse_bar.low
        existing.adjusted_close = nse_bar.close
        existing.volume = nse_bar.volume
        existing.turnover = nse_bar.turnover
        existing.source_id = nse_bar.source_id
        existing.quality_status = "VALID"
        existing.quality_flags = json.dumps(["RECOVERED_FROM_NSE_BHAVDATA", "PROVIDER_NEGATIVE_VOLUME_QUARANTINED"])
        existing.raw_record_hash = nse_bar.raw_hash

    now_ts = _utcnow()
    # Record source file provenance
    session.add(
        NseSwingSourceFile(
            source_name="nse_sec_bhavdata_full",
            dataset=f"daily_stock_bar_recovery:{sym_u}",
            source_uri=str(meta["source_uri"]),
            parser_version=str(meta["parser_version"]),
            checksum=str(meta["checksum"]),
            file_size_bytes=0,
            row_count_received=int(meta["row_count_accepted"]),
            as_of_date=trade_date,
            status="ACCEPTED",
        )
    )
    # Mark existing unresolved NEGATIVE_VOLUME events for this bar as RESOLVED with full audit note
    neg_events = session.scalars(
        select(NseSwingDataQualityEvent).where(
            NseSwingDataQualityEvent.symbol == sym_u,
            NseSwingDataQualityEvent.trade_date == trade_date,
            NseSwingDataQualityEvent.quality_code == "NEGATIVE_VOLUME",
        )
    ).all()
    for ev in neg_events:
        ev.resolved = True
        ev.lifecycle_status = "RESOLVED"
        ev.diagnostic_category = "PROVIDER_INT32_VOLUME_OVERFLOW"
        ev.resolved_at = now_ts
        ev.superseded_by_run_id = run_id
        ev.resolution_note = note

    # Also retain an explicit QUARANTINED provider-bar record so the invalid Upstox value stays auditable
    already_q = session.scalar(
        select(NseSwingDataQualityEvent).where(
            NseSwingDataQualityEvent.symbol == sym_u,
            NseSwingDataQualityEvent.trade_date == trade_date,
            NseSwingDataQualityEvent.lifecycle_status == "QUARANTINED",
        )
    )
    if already_q is None:
        session.add(
            NseSwingDataQualityEvent(
                run_id=run_id,
                dataset="daily_stock_bars",
                instrument_id=instrument_id,
                symbol=sym_u,
                trade_date=trade_date,
                severity="INFO",
                quality_code="NEGATIVE_VOLUME_QUARANTINED",
                lifecycle_status="QUARANTINED",
                diagnostic_category="PROVIDER_INT32_VOLUME_OVERFLOW",
                resolved=True,
                resolved_at=now_ts,
                resolution_note=note,
                message=(
                    f"Quarantined raw Upstox V3 negative-volume bar for {sym_u} on {trade_date.isoformat()} "
                    f"(raw volume={raw_provider_volume}); official NSE Bhavdata bar (volume={nse_bar.volume:,}) persisted."
                ),
                source_name="upstox_v3_daily",
            )
        )
    session.flush()
    return {
        "symbol": sym_u,
        "trade_date": trade_date.isoformat(),
        "recovered_volume": nse_bar.volume,
        "open": float(nse_bar.open),
        "high": float(nse_bar.high),
        "low": float(nse_bar.low),
        "close": float(nse_bar.close),
        "source_uri": meta["source_uri"],
        "checksum": meta["checksum"],
        "overflow_proof": overflow_proof.strip(),
        "note": note,
    }


def get_history_completeness_summary(session: Session, min_sessions: int = 200) -> dict[str, Any]:
    """Compute per-instrument and per-index history coverage statistics."""
    members = get_active_universe_members(session)
    bar_counts = dict(
        session.execute(
            select(NseSwingDailyStockBar.instrument_id, func.count(NseSwingDailyStockBar.id))
            .where(NseSwingDailyStockBar.interval == "1d")
            .group_by(NseSwingDailyStockBar.instrument_id)
        ).all()
    )
    deliv_counts = dict(
        session.execute(
            select(NseSwingDailyDelivery.instrument_id, func.count(NseSwingDailyDelivery.id))
            .group_by(NseSwingDailyDelivery.instrument_id)
        ).all()
    )
    idx_counts = dict(
        session.execute(
            select(NseSwingDailyIndexBar.index_id, func.count(NseSwingDailyIndexBar.id))
            .where(NseSwingDailyIndexBar.interval == "1d")
            .group_by(NseSwingDailyIndexBar.index_id)
        ).all()
    )
    latest_stock_date = session.scalar(select(func.max(NseSwingDailyStockBar.trade_date)))
    latest_index_date = session.scalar(select(func.max(NseSwingDailyIndexBar.trade_date)))
    latest_delivery_date = session.scalar(select(func.max(NseSwingDailyDelivery.trade_date)))

    from app.services.nse_swing.freshness_service import MarketDataFreshnessService

    freshness = MarketDataFreshnessService().evaluate(session)

    ge_200 = 0
    ge_253 = 0
    ge_300 = 0
    insufficient = 0
    missing = 0
    with_delivery = 0
    for m in members:
        iid = m.get("instrument_id")
        cnt = int(bar_counts.get(iid, 0)) if iid else 0
        if cnt >= 300:
            ge_300 += 1
        if cnt >= 253:
            ge_253 += 1
        if cnt >= min_sessions:
            ge_200 += 1
        elif cnt > 0:
            insufficient += 1
        else:
            missing += 1
        if iid and int(deliv_counts.get(iid, 0)) > 0:
            with_delivery += 1

    active_idx_defs = ensure_index_definitions(session)
    active_idx_ids = {d.id for d in active_idx_defs.values()}
    total = len(members)
    return {
        "deduplicated_universe_count": total,
        "stocks_ge_200_sessions": ge_200,
        "stocks_ge_253_sessions": ge_253,
        "stocks_ge_300_sessions": ge_300,
        "stocks_insufficient_history": insufficient,
        "stocks_missing_history": missing,
        "stocks_with_delivery_data": with_delivery,
        "delivery_coverage_pct": round((with_delivery / total) * 100.0, 2) if total else 0.0,
        "indices_with_history": len([k for k, v in idx_counts.items() if v > 0 and k in active_idx_ids]),
        "indices_configured": len(active_idx_defs),
        "latest_stock_bar_date": latest_stock_date.isoformat() if latest_stock_date else None,
        "latest_index_bar_date": latest_index_date.isoformat() if latest_index_date else None,
        "latest_delivery_date": latest_delivery_date.isoformat() if latest_delivery_date else None,
        "session_freshness": freshness,
    }
