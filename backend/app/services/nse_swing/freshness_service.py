"""Central Market Data Freshness Service & Freshness-Aware Daily Pipeline Orchestrator.

Authoritative single source of truth for NSE Swing Engine session freshness across all 11 UI tabs
and backend orchestration endpoints.

Maintains 12 distinct fields:
  - expected_session_date
  - latest_index_data_session
  - latest_stock_data_session
  - latest_delivery_session
  - latest_corporate_event_check
  - latest_complete_data_session
  - latest_completed_scan_session
  - last_successful_ingestion_at
  - last_successful_scan_at
  - freshness_status
  - missing_sessions
  - freshness_reason

Allowed `freshness_status` values (exact contract):
  CURRENT | BEHIND | PARTIAL | PROVIDER_DELAY | INGESTION_FAILED | SCAN_NOT_RUN | CALENDAR_UNKNOWN

Hard Integrity Invariants:
  - Expected session is ALWAYS computed from the authoritative NSE calendar in Asia/Kolkata.
  - Never assumes Monday-Friday alone defines trading days.
  - Never labels stale or partial data as CURRENT.
  - Never fabricates missing trading sessions.
  - Prevents duplicate concurrent pipeline executions via durable DB lease + in-process lock.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.research.models import ResearchSourceFetchRun
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIngestionRun,
    NseSwingScanRun,
)
from app.services.nse_swing.universe_service import ensure_index_definitions, get_active_universe_members
from app.storage.database import SessionLocal

logger = logging.getLogger("market_lab.nse_swing.freshness")

FRESHNESS_STATUSES = frozenset({
    "CURRENT",
    "BEHIND",
    "PARTIAL",
    "PROVIDER_DELAY",
    "INGESTION_FAILED",
    "SCAN_NOT_RUN",
    "CALENDAR_UNKNOWN",
})

REQUIRED_CORPORATE_SOURCES = (
    "NSE_ANNOUNCEMENTS",
    "BSE_CORPORATE_FILINGS",
    "NSE_FINANCIAL_RESULTS",
    "NSE_BOARD_MEETINGS",
    "NSE_CORPORATE_ACTIONS",
)

SUPPORTED_CALENDAR_YEARS = frozenset({2024, 2025, 2026})

_PIPELINE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nse_swing_daily_pipeline")
_PIPELINE_LOCK = threading.RLock()
_ACTIVE_PIPELINE_STATE: dict[str, Any] = {
    "running": False,
    "pipeline_id": None,
    "started_at": None,
    "stage": "IDLE",
    "target_session": None,
    "last_result": None,
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def get_active_pipeline_status() -> dict[str, Any]:
    with _PIPELINE_LOCK:
        return dict(_ACTIVE_PIPELINE_STATE)


class MarketDataFreshnessService:
    """Computes authoritative market-data & scan freshness from PostgreSQL and NSE exchange calendar."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker | None = None,
        calendar: Any | None = None,
        supported_years: frozenset[int] | None = None,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._calendar = calendar or default_calendar
        self._supported_years = supported_years if supported_years is not None else SUPPORTED_CALENDAR_YEARS

    def evaluate(
        self,
        session: Session | None = None,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return self._evaluate_with_session(session, now_utc=now_utc)
        with self._session_factory() as s:
            return self._evaluate_with_session(s, now_utc=now_utc)

    def _evaluate_with_session(
        self,
        session: Session,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        ref_utc = now_utc or _utcnow()
        ref_ist = ref_utc.astimezone(IST)
        calendar_known = ref_ist.year in self._supported_years

        expected_session: date | None = (
            self._calendar.get_latest_completed_trading_day(ref_ist) if calendar_known else None
        )

        # Resolve active dynamic index universe eligible equity count (excluding REIT/InvIT RR/IV non-EQ series)
        idx_defs = ensure_index_definitions(session)
        members = get_active_universe_members(session)
        eligible_members = [
            m
            for m in members
            if m.get("instrument_id")
            and str(m.get("instrument_status") or "").upper() != "UNSUPPORTED_ASSET_CLASS"
            and str(m.get("series") or "").upper() not in {"RR", "IV"}
        ]
        eligible_ids = {m["instrument_id"] for m in eligible_members}
        eligible_id_to_sym = {m["instrument_id"]: m["symbol"] for m in eligible_members}
        eligible_count = len(eligible_ids)
        expected_index_count = max(1, len(idx_defs))

        # Raw latest session watermarks across datasets
        latest_index_date = session.scalar(
            select(func.max(NseSwingDailyIndexBar.trade_date)).where(NseSwingDailyIndexBar.interval == "1d")
        )
        latest_stock_date = session.scalar(
            select(func.max(NseSwingDailyStockBar.trade_date)).where(NseSwingDailyStockBar.interval == "1d")
        )
        latest_delivery_date = session.scalar(select(func.max(NseSwingDailyDelivery.trade_date)))

        # Corporate event feed check watermark
        latest_corp_check_at: datetime | None = None
        latest_corp_session: date | None = None
        corp_complete_on_expected = 0
        try:
            latest_corp_row = session.execute(
                select(ResearchSourceFetchRun.fetch_finished_at, ResearchSourceFetchRun.session_date)
                .where(
                    ResearchSourceFetchRun.source_code.in_(REQUIRED_CORPORATE_SOURCES),
                    ResearchSourceFetchRun.is_complete.is_(True),
                )
                .order_by(desc(ResearchSourceFetchRun.fetch_finished_at))
                .limit(1)
            ).first()
            if latest_corp_row is not None:
                latest_corp_check_at, latest_corp_session = latest_corp_row[0], latest_corp_row[1]
            if expected_session is not None:
                corp_complete_on_expected = int(
                    session.scalar(
                        select(func.count(func.distinct(ResearchSourceFetchRun.source_code))).where(
                            ResearchSourceFetchRun.session_date == expected_session,
                            ResearchSourceFetchRun.source_code.in_(REQUIRED_CORPORATE_SOURCES),
                            ResearchSourceFetchRun.is_complete.is_(True),
                        )
                    )
                    or 0
                )
        except Exception:
            latest_corp_check_at = None

        # Determine latest COMPLETE data session (all 10 indices + all eligible equities + delivery present)
        # Inspect recent dates efficiently via grouped counts over the last 30 calendar days from max available date
        anchor_date = expected_session or latest_stock_date or latest_index_date or ref_ist.date()
        window_start = anchor_date - timedelta(days=45)

        idx_counts_by_date: dict[date, int] = dict(
            session.execute(
                select(
                    NseSwingDailyIndexBar.trade_date,
                    func.count(func.distinct(NseSwingDailyIndexBar.index_id)),
                )
                .where(
                    NseSwingDailyIndexBar.interval == "1d",
                    NseSwingDailyIndexBar.trade_date >= window_start,
                )
                .group_by(NseSwingDailyIndexBar.trade_date)
            ).all()
        )
        stk_counts_by_date: dict[date, int] = dict(
            session.execute(
                select(
                    NseSwingDailyStockBar.trade_date,
                    func.count(func.distinct(NseSwingDailyStockBar.instrument_id)),
                )
                .where(
                    NseSwingDailyStockBar.interval == "1d",
                    NseSwingDailyStockBar.trade_date >= window_start,
                    NseSwingDailyStockBar.instrument_id.in_(eligible_ids) if eligible_ids else True,
                )
                .group_by(NseSwingDailyStockBar.trade_date)
            ).all()
        )
        deliv_counts_by_date: dict[date, int] = dict(
            session.execute(
                select(
                    NseSwingDailyDelivery.trade_date,
                    func.count(func.distinct(NseSwingDailyDelivery.instrument_id)),
                )
                .where(
                    NseSwingDailyDelivery.trade_date >= window_start,
                    NseSwingDailyDelivery.instrument_id.in_(eligible_ids) if eligible_ids else True,
                )
                .group_by(NseSwingDailyDelivery.trade_date)
            ).all()
        )

        # Delivery files from NSE cover ~99% of eligible EQ stocks (e.g. 495/498 on valid sessions);
        # require >= 90% eligible delivery coverage (or >=1 for tiny test fixtures) while requiring 100% indices & 100% eligible stocks!
        min_delivery_req = max(1, int(eligible_count * 0.90)) if eligible_count > 0 else 0
        candidate_dates = sorted(
            set(idx_counts_by_date.keys()) & set(stk_counts_by_date.keys()) & set(deliv_counts_by_date.keys()),
            reverse=True,
        )
        latest_complete_data_session: date | None = None
        for d in candidate_dates:
            if expected_session is not None and d > expected_session:
                continue
            idx_ok = int(idx_counts_by_date.get(d, 0)) >= expected_index_count
            stk_ok = eligible_count > 0 and int(stk_counts_by_date.get(d, 0)) >= eligible_count
            del_ok = int(deliv_counts_by_date.get(d, 0)) >= min_delivery_req
            if idx_ok and stk_ok and del_ok:
                latest_complete_data_session = d
                break

        # Fallback if universe is empty or older than 45 days
        if latest_complete_data_session is None and latest_index_date and latest_stock_date and latest_delivery_date:
            min_raw = min(latest_index_date, latest_stock_date, latest_delivery_date)
            if min_raw < window_start:
                latest_complete_data_session = min_raw

        # Coverage specifically on expected_session_date
        idx_on_expected = int(idx_counts_by_date.get(expected_session, 0)) if expected_session else 0
        stk_on_expected = int(stk_counts_by_date.get(expected_session, 0)) if expected_session else 0
        del_on_expected = int(deliv_counts_by_date.get(expected_session, 0)) if expected_session else 0

        missing_constituents_on_expected: list[str] = []
        if expected_session is not None and 0 < stk_on_expected < eligible_count and eligible_ids:
            present_iids = set(
                session.scalars(
                    select(NseSwingDailyStockBar.instrument_id).where(
                        NseSwingDailyStockBar.interval == "1d",
                        NseSwingDailyStockBar.trade_date == expected_session,
                        NseSwingDailyStockBar.instrument_id.in_(eligible_ids),
                    )
                ).all()
            )
            missing_constituents_on_expected = sorted(
                eligible_id_to_sym[iid] for iid in (eligible_ids - present_iids)
            )

        # Latest completed scan run & timestamps
        latest_scan = session.scalar(
            select(NseSwingScanRun)
            .where(
                NseSwingScanRun.status.in_(["COMPLETE", "PARTIAL"]),
                NseSwingScanRun.processed_instruments > 0,
            )
            .order_by(desc(NseSwingScanRun.trade_date), desc(NseSwingScanRun.created_at))
            .limit(1)
        )
        latest_scan_any = session.scalar(
            select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).limit(1)
        )
        latest_completed_scan_session: date | None = latest_scan.trade_date if latest_scan else None
        last_successful_scan_at: datetime | None = (
            (latest_scan.completed_at or latest_scan.created_at) if latest_scan else None
        )

        # Latest ingestion runs
        last_ok_ing = session.scalar(
            select(NseSwingIngestionRun)
            .where(NseSwingIngestionRun.status == "COMPLETED")
            .order_by(desc(NseSwingIngestionRun.finished_at), desc(NseSwingIngestionRun.started_at))
            .limit(1)
        )
        last_successful_ingestion_at: datetime | None = (
            (last_ok_ing.finished_at or last_ok_ing.started_at) if last_ok_ing else None
        )

        latest_ing_for_expected: NseSwingIngestionRun | None = None
        if expected_session is not None:
            latest_ing_for_expected = session.scalar(
                select(NseSwingIngestionRun)
                .where(NseSwingIngestionRun.target_trade_date == expected_session)
                .order_by(desc(NseSwingIngestionRun.started_at))
                .limit(1)
            )

        # Compute exact list of missing trading sessions between latest_complete_data_session and expected_session
        missing_sessions: list[str] = []
        if expected_session is not None:
            if latest_complete_data_session is None:
                missing_sessions = [expected_session.isoformat()]
            elif latest_complete_data_session < expected_session:
                gap_days = self._calendar.get_trading_days(
                    latest_complete_data_session + timedelta(days=1),
                    expected_session,
                )
                missing_sessions = [d.isoformat() for d in gap_days]

        # Resolve authoritative 7-state freshness_status & reason
        freshness_status = "BEHIND"
        freshness_reason = ""
        recommended_action = "RUN_DAILY_PIPELINE"

        if not calendar_known or expected_session is None:
            freshness_status = "CALENDAR_UNKNOWN"
            freshness_reason = (
                f"Authoritative NSE holiday calendar ({self._calendar.version}) does not cover year {ref_ist.year}."
            )
            recommended_action = "UPDATE_EXCHANGE_CALENDAR"
        else:
            data_complete_for_expected = (
                latest_complete_data_session is not None
                and latest_complete_data_session >= expected_session
                and idx_on_expected >= expected_index_count
                and (eligible_count == 0 or stk_on_expected >= eligible_count)
                and del_on_expected >= min_delivery_req
            )
            scan_complete_for_expected = (
                latest_completed_scan_session is not None
                and latest_completed_scan_session >= expected_session
            )
            has_partial_on_expected = (
                (0 < idx_on_expected < expected_index_count)
                or (0 < stk_on_expected < eligible_count)
                or (idx_on_expected > 0 and stk_on_expected == 0)
                or (stk_on_expected > 0 and idx_on_expected == 0)
                or (stk_on_expected >= eligible_count and idx_on_expected >= expected_index_count and del_on_expected < min_delivery_req)
            )

            ing_cov: dict[str, Any] = {}
            if latest_ing_for_expected and latest_ing_for_expected.source_coverage_json:
                try:
                    ing_cov = json.loads(latest_ing_for_expected.source_coverage_json)
                except Exception:
                    ing_cov = {}

            if data_complete_for_expected and scan_complete_for_expected:
                freshness_status = "CURRENT"
                freshness_reason = (
                    f"All {expected_index_count} indices, {stk_on_expected}/{eligible_count} eligible equities, "
                    f"{del_on_expected} delivery records, and canonical scan {latest_scan.id[:10] if latest_scan else ''} "
                    f"are reconciled for {expected_session.isoformat()}."
                )
                recommended_action = "NONE"
            elif data_complete_for_expected and not scan_complete_for_expected:
                freshness_status = "SCAN_NOT_RUN"
                if latest_scan_any and latest_scan_any.trade_date == expected_session and latest_scan_any.status == "FAILED":
                    freshness_reason = (
                        f"Market data for {expected_session.isoformat()} is complete, but the latest scan run "
                        f"({latest_scan_any.id[:10]}) FAILED."
                    )
                else:
                    freshness_reason = (
                        f"Market data for {expected_session.isoformat()} is complete, but no completed canonical scan "
                        f"exists for {expected_session.isoformat()} (latest scan: "
                        f"{latest_completed_scan_session.isoformat() if latest_completed_scan_session else 'NONE'})."
                    )
                recommended_action = "RUN_DAILY_SCAN"
            elif has_partial_on_expected:
                freshness_status = "PARTIAL"
                parts: list[str] = []
                if idx_on_expected < expected_index_count:
                    parts.append(f"indices {idx_on_expected}/{expected_index_count}")
                if stk_on_expected < eligible_count:
                    sample_miss = ", ".join(missing_constituents_on_expected[:5])
                    parts.append(
                        f"stocks {stk_on_expected}/{eligible_count}"
                        + (f" (missing e.g. {sample_miss})" if sample_miss else "")
                    )
                if del_on_expected < min_delivery_req:
                    parts.append(f"delivery {del_on_expected}/{eligible_count}")
                freshness_reason = (
                    f"Partial EOD coverage for {expected_session.isoformat()}: " + "; ".join(parts) + "."
                )
                recommended_action = "REINGEST_EXPECTED_SESSION"
            elif latest_ing_for_expected is not None and (
                latest_ing_for_expected.status == "PROVIDER_DELAY"
                or ing_cov.get("target_session_availability") == "UPSTOX_DAILY_CANDLE_NOT_AVAILABLE"
            ):
                freshness_status = "PROVIDER_DELAY"
                freshness_reason = (
                    f"UPSTOX_DAILY_CANDLE_NOT_AVAILABLE: Provider returned 0 daily candles for "
                    f"{expected_session.isoformat()} during run {latest_ing_for_expected.id[:10]}."
                )
                recommended_action = "RETRY_INGESTION"
            elif latest_ing_for_expected is not None and latest_ing_for_expected.status == "FAILED":
                freshness_status = "INGESTION_FAILED"
                freshness_reason = (
                    f"Latest ingestion run ({latest_ing_for_expected.id[:10]}) for {expected_session.isoformat()} "
                    f"FAILED: {latest_ing_for_expected.error_summary or 'Unknown ingestion error'}."
                )
                recommended_action = "RETRY_INGESTION"
            else:
                freshness_status = "BEHIND"
                gap_n = len(missing_sessions)
                freshness_reason = (
                    f"Stored market data ({latest_complete_data_session.isoformat() if latest_complete_data_session else 'EMPTY'}) "
                    f"is {gap_n} trading session{'s' if gap_n != 1 else ''} behind expected NSE session "
                    f"{expected_session.isoformat()}."
                )
                recommended_action = "RECOVER_MISSING_SESSIONS_AND_SCAN"

        assert freshness_status in FRESHNESS_STATUSES

        data_is_current = freshness_status in {"CURRENT", "SCAN_NOT_RUN"}
        scan_is_current = freshness_status == "CURRENT"

        return {
            # 12 Mandatory Part B fields
            "expected_session_date": expected_session.isoformat() if expected_session else None,
            "latest_index_data_session": latest_index_date.isoformat() if latest_index_date else None,
            "latest_stock_data_session": latest_stock_date.isoformat() if latest_stock_date else None,
            "latest_delivery_session": latest_delivery_date.isoformat() if latest_delivery_date else None,
            "latest_corporate_event_check": (
                latest_corp_check_at.isoformat()
                if latest_corp_check_at
                else (latest_corp_session.isoformat() if latest_corp_session else None)
            ),
            "latest_complete_data_session": (
                latest_complete_data_session.isoformat() if latest_complete_data_session else None
            ),
            "latest_completed_scan_session": (
                latest_completed_scan_session.isoformat() if latest_completed_scan_session else None
            ),
            "last_successful_ingestion_at": (
                last_successful_ingestion_at.isoformat() if last_successful_ingestion_at else None
            ),
            "last_successful_scan_at": (
                last_successful_scan_at.isoformat() if last_successful_scan_at else None
            ),
            "freshness_status": freshness_status,
            "missing_sessions": missing_sessions,
            "freshness_reason": freshness_reason,
            # Operational diagnostics & backward-compatible aliases
            "missing_sessions_count": len(missing_sessions),
            "data_is_current": data_is_current,
            "scan_is_current": scan_is_current,
            "is_current": freshness_status == "CURRENT",
            "recommended_action": recommended_action,
            "calendar_version": self._calendar.version,
            "evaluated_at_ist": ref_ist.isoformat(),
            "evaluated_at_utc": ref_utc.isoformat(),
            "latest_scan_run_id": latest_scan.id if latest_scan else None,
            "latest_scan_status": latest_scan.status if latest_scan else None,
            "coverage_on_expected": {
                "expected_index_count": expected_index_count,
                "index_bars_present": idx_on_expected,
                "eligible_stock_count": eligible_count,
                "universe_total_count": len(members),
                "stock_bars_present": stk_on_expected,
                "missing_constituents_count": len(missing_constituents_on_expected),
                "missing_constituents_sample": missing_constituents_on_expected[:20],
                "delivery_rows_present": del_on_expected,
                "corporate_feeds_complete_on_expected": corp_complete_on_expected,
                "corporate_feeds_required": len(REQUIRED_CORPORATE_SOURCES),
            },
            # Legacy field aliases consumed by older widgets/tests
            "latest_expected_trading_session": expected_session.isoformat() if expected_session else None,
            "latest_available_complete_data_session": (
                latest_complete_data_session.isoformat() if latest_complete_data_session else None
            ),
            "pipeline_state": get_active_pipeline_status(),
        }


def run_freshness_aware_daily_pipeline(
    *,
    session_factory: sessionmaker | None = None,
    requested_trade_date: date | None = None,
    auto_ingest_if_behind: bool = True,
    force_reingest: bool = False,
    reference_capital: float | None = 300_000.0,
    risk_per_trade_pct: float | None = 0.35,
    sync_platform_phases: bool = True,
    max_ingest_attempts: int = 2,
    ingestion_orchestrator: Any | None = None,
    scan_orchestrator: Any | None = None,
) -> dict[str, Any]:
    """End-to-end freshness-aware daily pipeline (Part C).

    1. Prevents duplicate concurrent runs via in-process lock + durable DB lease.
    2. Determines authoritative expected NSE session via MarketDataFreshnessService.
    3. If behind (or force_reingest), runs bounded-retry incremental ingestion covering ALL missing sessions.
    4. Refuses to silently rescore stale data and call it CURRENT when expected-session candles are unavailable.
    5. Executes canonical 501-stock ScanOrchestrator (and optionally syncs Phase 2-5 DailyPlatformOrchestrator).
    6. Selectively invalidates affected latest-data caches (preserving immutable historical runs).
    """
    from app.services.nse_swing.cache_service import nse_swing_cache
    from app.services.nse_swing.ingestion_orchestrator import (
        IngestionOrchestrator,
        acquire_scheduler_lease,
        release_scheduler_lease,
    )
    from app.services.nse_swing.scan_orchestrator import ScanOrchestrator

    sf = session_factory or SessionLocal
    freshness_svc = MarketDataFreshnessService(session_factory=sf)
    pipeline_id = uuid4().hex[:12]
    lease_key = "nse_swing_daily_pipeline:global"
    owner_id = f"pipeline-{pipeline_id}"

    # Fast in-process duplicate guard
    already_active_snap: dict[str, Any] | None = None
    with _PIPELINE_LOCK:
        if _ACTIVE_PIPELINE_STATE["running"]:
            already_active_snap = dict(_ACTIVE_PIPELINE_STATE)
        else:
            _ACTIVE_PIPELINE_STATE.update({
                "running": True,
                "pipeline_id": pipeline_id,
                "started_at": _utcnow().isoformat(),
                "stage": "CHECKING_FRESHNESS",
                "target_session": requested_trade_date.isoformat() if requested_trade_date else None,
            })
    if already_active_snap is not None:
        return {
            "pipeline_id": already_active_snap["pipeline_id"],
            "status": "ALREADY_RUNNING",
            "duplicate_prevented": True,
            "stage": already_active_snap["stage"],
            "target_session": already_active_snap["target_session"],
            "message": (
                f"Daily pipeline {already_active_snap['pipeline_id']} is already running "
                f"(stage={already_active_snap['stage']}). Duplicate run prevented."
            ),
            "freshness": freshness_svc.evaluate(),
        }

    # Durable DB lease guard across worker processes
    lease_acquired = False
    try:
        with sf() as s:
            lease_acquired = acquire_scheduler_lease(s, lease_key, owner_id, ttl_seconds=1800)
        if not lease_acquired:
            with _PIPELINE_LOCK:
                _ACTIVE_PIPELINE_STATE["running"] = False
                _ACTIVE_PIPELINE_STATE["stage"] = "IDLE"
            return {
                "pipeline_id": pipeline_id,
                "status": "ALREADY_RUNNING",
                "duplicate_prevented": True,
                "message": "Another worker holds the durable daily pipeline lease. Duplicate run prevented.",
                "freshness": freshness_svc.evaluate(),
            }

        pre_freshness = freshness_svc.evaluate()
        exp_str = pre_freshness.get("expected_session_date")
        if not exp_str and requested_trade_date is None:
            result = {
                "pipeline_id": pipeline_id,
                "status": "CALENDAR_UNKNOWN",
                "scan_executed": False,
                "ingestion_executed": False,
                "message": pre_freshness.get("freshness_reason"),
                "freshness": pre_freshness,
            }
            return result

        expected_d = date.fromisoformat(exp_str) if exp_str else requested_trade_date
        assert expected_d is not None
        is_explicit_historical = requested_trade_date is not None and requested_trade_date < expected_d
        target_d = requested_trade_date or expected_d

        with _PIPELINE_LOCK:
            _ACTIVE_PIPELINE_STATE["target_session"] = target_d.isoformat()

        ing_report: dict[str, Any] | None = None
        ingestion_executed = False
        ingest_attempts_used = 0

        # Trigger incremental ingestion automatically whenever target is current expected session and data is behind/partial
        needs_ingest = (
            not is_explicit_historical
            and (
                force_reingest
                or pre_freshness["freshness_status"] in {"BEHIND", "PARTIAL", "PROVIDER_DELAY", "INGESTION_FAILED"}
                or pre_freshness.get("latest_complete_data_session") != target_d.isoformat()
            )
        )

        if needs_ingest and auto_ingest_if_behind:
            with _PIPELINE_LOCK:
                _ACTIVE_PIPELINE_STATE["stage"] = "INGESTING_EOD"
            ing_orch = ingestion_orchestrator or IngestionOrchestrator(session_factory=sf)
            backoff_s = 1.0
            for attempt in range(1, max(1, max_ingest_attempts) + 1):
                ingest_attempts_used = attempt
                ingestion_executed = True
                try:
                    ing_run = ing_orch.create_or_get_run(
                        "DAILY_INCREMENTAL",
                        target_d,
                        force_new=True,
                    )
                    ing_report = ing_orch.execute_run(ing_run.id)
                    ing_status = str(ing_report.get("status") or "").upper()
                    if ing_status in {"COMPLETED", "PARTIAL"}:
                        break
                    # Bounded exponential backoff only for transient failures / provider delay
                    if attempt < max_ingest_attempts:
                        time.sleep(min(4.0, backoff_s))
                        backoff_s *= 2.0
                except Exception as exc:
                    logger.warning("Daily pipeline ingestion attempt %d failed: %s", attempt, exc)
                    ing_report = {"status": "FAILED", "error": str(exc)}
                    if attempt < max_ingest_attempts:
                        time.sleep(min(4.0, backoff_s))
                        backoff_s *= 2.0

            nse_swing_cache.invalidate_after_ingestion(target_d.isoformat())

        post_ing_freshness = freshness_svc.evaluate()

        # Guard: if targeting expected_session and STILL 0 bars exist for target_d, DO NOT silently rescore Dec 1!
        cov_exp = post_ing_freshness.get("coverage_on_expected") or {}
        if (
            not is_explicit_historical
            and int(cov_exp.get("stock_bars_present") or 0) == 0
            and int(cov_exp.get("index_bars_present") or 0) == 0
        ):
            status_out = (
                "INGESTION_FAILED"
                if post_ing_freshness["freshness_status"] == "INGESTION_FAILED"
                else "PROVIDER_DELAY"
            )
            result = {
                "pipeline_id": pipeline_id,
                "status": status_out,
                "target_trade_date": target_d.isoformat(),
                "scan_executed": False,
                "ingestion_executed": ingestion_executed,
                "ingest_attempts": ingest_attempts_used,
                "ingestion_report": ing_report,
                "scan_summary": None,
                "freshness": post_ing_freshness,
                "message": (
                    f"Cannot advance scan to {target_d.isoformat()}: "
                    f"{post_ing_freshness.get('freshness_reason')}. "
                    f"Refusing to rescore stale session {post_ing_freshness.get('latest_complete_data_session')} "
                    f"and claim CURRENT."
                ),
                "action_required": "RETRY_INGESTION",
            }
            return result

        # Run Phase 2/3/4/5/6 platform pipeline FIRST (when syncing) so official NSE corporate
        # feeds & research for target_d are persisted before the canonical 501-stock scan runs!
        platform_report: dict[str, Any] | None = None
        if sync_platform_phases and not is_explicit_historical:
            with _PIPELINE_LOCK:
                _ACTIVE_PIPELINE_STATE["stage"] = "SYNCING_PLATFORM_PHASES"
            try:
                from app.platform.orchestrator import DailyPlatformOrchestrator

                p_orch = DailyPlatformOrchestrator(session_factory=sf)
                platform_report = p_orch.run_daily_workflow(
                    target_d,
                    run_purpose="EOD_DAILY",
                    data_mode="LIVE_OFFICIAL",
                    generate_phase5_plans=True,
                    actor="FRESHNESS_PIPELINE",
                )
            except Exception as exc:
                logger.warning("Platform Phase 2-5 sync warning for %s: %s", target_d, exc)
                platform_report = {"status": "SYNC_WARNING", "error": str(exc)}

        # Execute canonical 501-stock scan on target_d
        with _PIPELINE_LOCK:
            _ACTIVE_PIPELINE_STATE["stage"] = "RUNNING_CANONICAL_SCAN"
        sc_orch = scan_orchestrator or ScanOrchestrator(session_factory=sf)
        scan_run = sc_orch.create_scan_run(
            target_d,
            reference_capital=reference_capital,
            risk_per_trade_pct=risk_per_trade_pct,
        )
        scan_summary = sc_orch.execute_scan(
            scan_run.id,
            reference_capital=reference_capital,
            risk_per_trade_pct=risk_per_trade_pct,
        )

        # Selective cache invalidation (ONLY latest-data caches; immutable historical runs untouched)
        with _PIPELINE_LOCK:
            _ACTIVE_PIPELINE_STATE["stage"] = "INVALIDATING_CACHES"
        inv_stats = nse_swing_cache.invalidate_after_scan(
            run_id=scan_summary.get("run_id", scan_run.id),
            trade_date=target_d.isoformat(),
        )

        final_freshness = freshness_svc.evaluate()
        final_status = (
            "COMPLETED"
            if final_freshness["freshness_status"] == "CURRENT"
            else ("PARTIAL" if scan_summary.get("status") in {"PARTIAL", "COMPLETE"} else "FAILED")
        )
        result = {
            "pipeline_id": pipeline_id,
            "status": final_status,
            "target_trade_date": target_d.isoformat(),
            "scan_executed": True,
            "ingestion_executed": ingestion_executed,
            "ingest_attempts": ingest_attempts_used,
            "ingestion_report": ing_report,
            "scan_summary": scan_summary,
            "run_id": scan_summary.get("run_id", scan_run.id),
            "trade_date": target_d.isoformat(),
            "platform_sync": (
                {
                    "daily_run_id": platform_report.get("daily_run_id") or platform_report.get("run_id"),
                    "status": platform_report.get("status"),
                }
                if isinstance(platform_report, dict)
                else None
            ),
            "cache_invalidation": inv_stats,
            "freshness": final_freshness,
            "message": (
                f"Daily pipeline finished for {target_d.isoformat()} "
                f"(freshness={final_freshness['freshness_status']}, scan={scan_summary.get('status')}, "
                f"reconciled={scan_summary.get('processed_instruments')}/{scan_summary.get('expected_instruments')})."
            ),
        }
        return result
    finally:
        if lease_acquired:
            try:
                with sf() as s:
                    release_scheduler_lease(s, lease_key, owner_id)
            except Exception:
                pass
        with _PIPELINE_LOCK:
            _ACTIVE_PIPELINE_STATE["running"] = False
            _ACTIVE_PIPELINE_STATE["stage"] = "IDLE"


def submit_background_daily_pipeline(
    *,
    session_factory: sessionmaker | None = None,
    requested_trade_date: date | None = None,
    auto_ingest_if_behind: bool = True,
    force_reingest: bool = False,
    reference_capital: float | None = 300_000.0,
    risk_per_trade_pct: float | None = 0.35,
    sync_platform_phases: bool = True,
) -> dict[str, Any]:
    """Non-blocking background submission of freshness-aware daily pipeline with duplicate prevention."""
    sf = session_factory or SessionLocal
    freshness = MarketDataFreshnessService(session_factory=sf).evaluate()
    with _PIPELINE_LOCK:
        if _ACTIVE_PIPELINE_STATE["running"]:
            return {
                "pipeline_id": _ACTIVE_PIPELINE_STATE["pipeline_id"],
                "status": "ALREADY_RUNNING",
                "duplicate_prevented": True,
                "stage": _ACTIVE_PIPELINE_STATE["stage"],
                "target_session": _ACTIVE_PIPELINE_STATE["target_session"],
                "freshness": freshness,
            }

    def _run() -> None:
        res = run_freshness_aware_daily_pipeline(
            session_factory=sf,
            requested_trade_date=requested_trade_date,
            auto_ingest_if_behind=auto_ingest_if_behind,
            force_reingest=force_reingest,
            reference_capital=reference_capital,
            risk_per_trade_pct=risk_per_trade_pct,
            sync_platform_phases=sync_platform_phases,
        )
        with _PIPELINE_LOCK:
            _ACTIVE_PIPELINE_STATE["last_result"] = {
                "pipeline_id": res.get("pipeline_id"),
                "status": res.get("status"),
                "target_trade_date": res.get("target_trade_date"),
                "run_id": res.get("run_id"),
                "finished_at": _utcnow().isoformat(),
                "message": res.get("message"),
            }

    _PIPELINE_EXECUTOR.submit(_run)
    # Give worker a tiny slice to mark running state so immediate polls see RUNNING
    time.sleep(0.05)
    return {
        "status": "QUEUED",
        "duplicate_prevented": False,
        "target_trade_date": (
            requested_trade_date.isoformat()
            if requested_trade_date
            else freshness.get("expected_session_date")
        ),
        "pipeline_state": get_active_pipeline_status(),
        "freshness": freshness,
    }
