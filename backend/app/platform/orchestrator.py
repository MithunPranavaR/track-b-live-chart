"""Workstream 6.1 — End-to-End Daily Run Orchestrator (Phases 1 -> 2 -> 3 -> 4 -> 5).

Coordinates existing phase services without duplicating any calculation logic:
- Validates NSE exchange calendar.
- Resolves active point-in-time 10-index universe snapshot & deduplicated expected security count.
- Tracks source finality wait separately from processing time (`WAITING_FOR_SOURCE` never becomes zero/complete).
- Runs Phase 2 -> Phase 3 Provisional (/90) -> Phase 4 Research & Finalizer (/100) -> Phase 5 Conditional Paper Plans.
- Persists durable per-phase partition checkpoints, bounded retry / dead-letter queue, exact terminal vs data-completeness
  coverage equations, config manifest checksums, and operational alerts.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any

from sqlalchemy import desc, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app import config as app_config
from app.market_features.data_access import load_point_in_time_universe
from app.market_features.service import MarketFeatureEngineService
from app.platform.config import build_unified_config_manifest, load_phase6_config
from app.platform.models import PlatformDailyRun, PlatformDailyRunPartition, PlatformSystemAlert
from app.platform.security import redact_secrets
from app.research.models import ResearchReportSnapshot, ResearchRun
from app.research.service import ResearchOrchestratorService
from app.screening.models import ScreeningRun, StockScreeningResult
from app.screening.service import ScreeningOrchestratorService
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.models import NseSwingIndexConstituent, NseSwingIndexSnapshot
from app.storage.database import SessionLocal
from app.trading.service import Phase5TradingService


class DailyRunStatus(str, Enum):
    SCHEDULED = "SCHEDULED"
    RUNNING = "RUNNING"
    WAITING_FOR_SOURCE = "WAITING_FOR_SOURCE"
    PARTIALLY_COMPLETE = "PARTIALLY_COMPLETE"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_WARNINGS = "COMPLETED_WITH_WARNINGS"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_FINAL = "FAILED_FINAL"
    CANCELLED = "CANCELLED"


class PartitionStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    DEAD_LETTER = "DEAD_LETTER"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _resolve_universe_snapshot(session: Session, session_date: date) -> tuple[str, int, int]:
    """Return `(universe_snapshot_id, active_index_count, expected_unique_securities)` point-in-time."""
    snaps = session.scalars(
        select(NseSwingIndexSnapshot)
        .where(
            NseSwingIndexSnapshot.is_active.is_(True),
            or_(NseSwingIndexSnapshot.as_of_date.is_(None), NseSwingIndexSnapshot.as_of_date <= session_date),
        )
        .order_by(NseSwingIndexSnapshot.index_id.asc(), desc(NseSwingIndexSnapshot.as_of_date))
    ).all()

    if not snaps:
        # Fallback to latest active snapshots (matches Phase 2/3/4 load_point_in_time_universe when constituent CSVs were observed after session_date)
        snaps = session.scalars(
            select(NseSwingIndexSnapshot)
            .where(NseSwingIndexSnapshot.is_active.is_(True))
            .order_by(NseSwingIndexSnapshot.index_id.asc(), desc(NseSwingIndexSnapshot.observed_at))
        ).all()

    latest_by_idx: dict[str, NseSwingIndexSnapshot] = {}
    for sn in snaps:
        if sn.index_id not in latest_by_idx:
            latest_by_idx[sn.index_id] = sn

    snap_ids = [sn.id for sn in latest_by_idx.values()]
    if not snap_ids:
        return "NO_UNIVERSE_SNAPSHOT", 0, 0

    members, _ = load_point_in_time_universe(session, session_date)
    unique_sec_count = len(members)
    parts = [
        f"{sn.index_id}:{sn.as_of_date.isoformat() if sn.as_of_date else 'OBSERVED'}:{sn.source_checksum}"
        for sn in sorted(latest_by_idx.values(), key=lambda x: x.index_id)
    ]
    snap_digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]
    return f"univ_{snap_digest}", len(latest_by_idx), unique_sec_count


def _upsert_partition(
    session: Session,
    *,
    daily_run_id: str,
    phase_name: str,
    partition_key: str,
    status: str,
    error_detail: str | None = None,
    payload_checksum: str | None = None,
    increment_attempt: bool = False,
    max_attempts: int = 3,
) -> PlatformDailyRunPartition:
    part = session.scalar(
        select(PlatformDailyRunPartition).where(
            PlatformDailyRunPartition.daily_run_id == daily_run_id,
            PlatformDailyRunPartition.phase_name == phase_name,
            PlatformDailyRunPartition.partition_key == partition_key,
        )
    )
    if part is None:
        part = PlatformDailyRunPartition(
            daily_run_id=daily_run_id,
            phase_name=phase_name,
            partition_key=partition_key,
            status=status,
            attempt_count=1 if increment_attempt else 0,
            max_attempts=max_attempts,
            payload_checksum=payload_checksum,
            last_error_redacted=redact_secrets(error_detail),
            updated_at=_utcnow(),
        )
        session.add(part)
    else:
        if increment_attempt:
            part.attempt_count += 1
        if status == PartitionStatus.FAILED_RETRYABLE.value and part.attempt_count >= part.max_attempts:
            part.status = PartitionStatus.DEAD_LETTER.value
        else:
            part.status = status
        if payload_checksum:
            part.payload_checksum = payload_checksum
        if error_detail is not None:
            part.last_error_redacted = redact_secrets(error_detail)
        part.updated_at = _utcnow()
    session.flush()
    return part


def _emit_alert(
    session: Session,
    *,
    severity: str,
    alert_code: str,
    message: str,
    operator_action: str,
    run_id: str | None = None,
    provider: str | None = None,
    affected_count: int = 0,
) -> None:
    session.add(
        PlatformSystemAlert(
            severity=severity,
            alert_code=alert_code,
            run_id=run_id,
            provider=provider,
            affected_count=affected_count,
            message=redact_secrets(message) or message,
            operator_action=operator_action,
            first_seen_at=_utcnow(),
            last_seen_at=_utcnow(),
        )
    )
    session.flush()


class DailyPlatformOrchestrator:
    """Single durable end-to-end daily workflow coordinator for Phases 1–5."""

    def __init__(self, *, session_factory: sessionmaker | None = None) -> None:
        self._sf = session_factory or SessionLocal
        self._cfg = load_phase6_config()

    def run_daily_workflow(
        self,
        session_date: date,
        *,
        run_purpose: str = "EOD_DAILY",
        data_mode: str = "FIXTURE_OR_ARCHIVE",
        quotes_by_security_key: dict[str, dict[str, Any]] | None = None,
        phase4_adapters: dict[str, Any] | None = None,
        fno_eligible_symbols: set[str] | None = None,
        mandatory_sources_final: bool = True,
        source_finality_detail: dict[str, Any] | None = None,
        source_wait_seconds: float = 0.0,
        generate_phase5_plans: bool = True,
        force_new: bool = False,
        actor: str = "DAILY_ORCHESTRATOR",
        inject_phase_failure: str | None = None,
    ) -> dict[str, Any]:
        """Execute deterministic E2E Phases 1->2->3->4->5 workflow with idempotency & checkpoints."""
        if not default_calendar.is_trading_day(session_date):
            raise ValueError(f"{session_date.isoformat()} is not a valid NSE trading session (weekend or exchange holiday).")

        manifest = build_unified_config_manifest()
        manifest_hash = manifest["manifest_hash"]

        # Step 1: Resolve universe snapshot & check idempotency in a short atomic transaction
        with self._sf() as s:
            univ_snap_id, idx_count, expected_u = _resolve_universe_snapshot(s, session_date)
            if expected_u == 0:
                raise ValueError(f"No active Phase 1 universe constituents found on or before {session_date.isoformat()}.")

            idem_key = f"NSE_CASH:{session_date.isoformat()}:{univ_snap_id}:{manifest_hash[:16]}:{run_purpose}"
            if force_new:
                idem_key = f"{idem_key}:rerun:{int(_utcnow().timestamp() * 1000)}"

            existing = s.scalar(select(PlatformDailyRun).where(PlatformDailyRun.idempotency_key == idem_key))
            if existing is not None and existing.status in {
                DailyRunStatus.COMPLETED.value,
                DailyRunStatus.COMPLETED_WITH_WARNINGS.value,
            }:
                out = self._serialize_run(s, existing)
                out["idempotent_reused"] = True
                return out

            if existing is None:
                run = PlatformDailyRun(
                    idempotency_key=idem_key,
                    market="NSE_CASH",
                    session_date=session_date,
                    run_purpose=run_purpose,
                    status=DailyRunStatus.RUNNING.value,
                    data_mode=data_mode,
                    universe_snapshot_id=univ_snap_id,
                    expected_unique_securities=expected_u,
                    source_wait_seconds=round(float(source_wait_seconds), 3),
                    source_finality_json=json.dumps(source_finality_detail or {"mandatory_final": mandatory_sources_final, "index_snapshots": idx_count}),
                    config_manifest_hash=manifest_hash,
                    config_manifest_json=json.dumps(manifest),
                    app_build_id=app_config.APP_BUILD_ID,
                    schema_version=10,
                    started_at=_utcnow(),
                )
                s.add(run)
                s.flush()
                run_id = run.id
                for ph in ("PHASE1_UNIVERSE", "PHASE2_FEATURES", "PHASE3_PROVISIONAL", "PHASE4_RESEARCH_FINAL", "PHASE5_PLANS"):
                    _upsert_partition(s, daily_run_id=run_id, phase_name=ph, partition_key="FULL", status=PartitionStatus.PENDING.value)
                _upsert_partition(
                    s,
                    daily_run_id=run_id,
                    phase_name="PHASE1_UNIVERSE",
                    partition_key="FULL",
                    status=PartitionStatus.COMPLETED.value,
                    payload_checksum=univ_snap_id,
                    increment_attempt=True,
                )
                s.commit()
            else:
                run_id = existing.id
                existing.status = DailyRunStatus.RUNNING.value
                s.commit()

        # Source finality gate: never confuse waiting-for-source with completed or zero!
        if not mandatory_sources_final:
            with self._sf() as s:
                run = s.get(PlatformDailyRun, run_id)
                assert run is not None
                run.status = DailyRunStatus.WAITING_FOR_SOURCE.value
                run.warnings_json = json.dumps(["WAITING_FOR_MANDATORY_SOURCE_FINALITY"])
                _emit_alert(
                    s,
                    severity="HIGH",
                    alert_code="WAITING_FOR_SOURCE_FINALITY",
                    run_id=run_id,
                    message=f"Session {session_date.isoformat()} waiting for mandatory source finality.",
                    operator_action="Verify official exchange/provider publication finality before retrying daily run.",
                )
                s.commit()
                out = self._serialize_run(s, run)
                out["idempotent_reused"] = False
                return out

        t_proc_start = time.perf_counter()
        watermarks: dict[str, Any] = {"phase1_universe_snapshot": univ_snap_id, "index_count": idx_count}
        warnings: list[str] = []
        alerts: list[str] = []
        if idx_count < 10:
            warnings.append(f"INDEX_SNAPSHOT_COUNT_BELOW_10:{idx_count}/10")

        p2_run_id: str | None = None
        p3_prov_id: str | None = None
        p3_final_id: str | None = None
        p4_run_id: str | None = None
        p4_status: str = "UNKNOWN"
        p5_plan_count: int = 0
        failed_phase = False

        # Step 2: Phase 2 Market Intelligence & Stock Feature Engine
        try:
            if inject_phase_failure == "PHASE2_FEATURES":
                raise RuntimeError("Injected retryable Phase 2 failure (token=SECRET_TEST_123)")
            p2_res = MarketFeatureEngineService(session_factory=self._sf).run_for_session(session_date)
            p2_run_id = p2_res.get("run_id")
            watermarks["phase2"] = {"run_id": p2_run_id, "status": p2_res.get("status")}
            with self._sf() as s:
                _upsert_partition(
                    s,
                    daily_run_id=run_id,
                    phase_name="PHASE2_FEATURES",
                    partition_key="FULL",
                    status=PartitionStatus.COMPLETED.value,
                    payload_checksum=p2_run_id,
                    increment_attempt=True,
                )
                s.commit()
        except Exception as exc:
            failed_phase = True
            alerts.append(f"PHASE2_FAILED:{redact_secrets(str(exc))}")
            with self._sf() as s:
                _upsert_partition(
                    s,
                    daily_run_id=run_id,
                    phase_name="PHASE2_FEATURES",
                    partition_key="FULL",
                    status=PartitionStatus.FAILED_RETRYABLE.value,
                    error_detail=str(exc),
                    increment_attempt=True,
                )
                _emit_alert(
                    s,
                    severity="HIGH",
                    alert_code="PHASE2_PARTITION_FAILED",
                    run_id=run_id,
                    message=str(exc),
                    operator_action="Inspect Phase 2 daily bars/index inputs and trigger retry-failed-partitions.",
                )
                s.commit()

        # Step 3: Phase 3 Provisional Screening (/90)
        if not failed_phase:
            try:
                if inject_phase_failure == "PHASE3_PROVISIONAL":
                    raise RuntimeError("Injected retryable Phase 3 failure")
                p3_prov = ScreeningOrchestratorService(session_factory=self._sf).run_screening_for_session(
                    session_date,
                    phase2_run_id=p2_run_id,
                    quotes_by_security_key=quotes_by_security_key,
                )
                p3_prov_id = p3_prov.get("run_id")
                watermarks["phase3_provisional"] = {"run_id": p3_prov_id, "status": p3_prov.get("status")}
                with self._sf() as s:
                    _upsert_partition(
                        s,
                        daily_run_id=run_id,
                        phase_name="PHASE3_PROVISIONAL",
                        partition_key="FULL",
                        status=PartitionStatus.COMPLETED.value,
                        payload_checksum=p3_prov_id,
                        increment_attempt=True,
                    )
                    s.commit()
            except Exception as exc:
                failed_phase = True
                alerts.append(f"PHASE3_FAILED:{redact_secrets(str(exc))}")
                with self._sf() as s:
                    _upsert_partition(
                        s,
                        daily_run_id=run_id,
                        phase_name="PHASE3_PROVISIONAL",
                        partition_key="FULL",
                        status=PartitionStatus.FAILED_RETRYABLE.value,
                        error_detail=str(exc),
                        increment_attempt=True,
                    )
                    _emit_alert(
                        s,
                        severity="HIGH",
                        alert_code="PHASE3_PARTITION_FAILED",
                        run_id=run_id,
                        message=str(exc),
                        operator_action="Inspect Phase 3 screening logs and retry failed partitions.",
                    )
                    s.commit()

        # Step 4: Phase 4 Research & 100-Point Finalizer
        if not failed_phase:
            try:
                if inject_phase_failure == "PHASE4_RESEARCH_FINAL":
                    raise RuntimeError("Injected retryable Phase 4 failure")
                p4_res = ResearchOrchestratorService(session_factory=self._sf).run_research_for_session(
                    session_date,
                    phase2_run_id=p2_run_id,
                    phase3_provisional_run_id=p3_prov_id,
                    adapters=phase4_adapters,
                    fno_eligible_symbols=fno_eligible_symbols,
                    quotes_by_security_key=quotes_by_security_key,
                    data_mode=data_mode,
                )
                p4_run_id = p4_res.get("run_id")
                p3_final_id = p4_res.get("phase3_final_run_id")
                p4_status = str(p4_res.get("status") or "PARTIAL")
                watermarks["phase4"] = {"run_id": p4_run_id, "status": p4_status, "phase3_final_run_id": p3_final_id}
                for a in p4_res.get("alerts") or []:
                    warnings.append(str(a))
                with self._sf() as s:
                    _upsert_partition(
                        s,
                        daily_run_id=run_id,
                        phase_name="PHASE4_RESEARCH_FINAL",
                        partition_key="FULL",
                        status=PartitionStatus.COMPLETED.value,
                        payload_checksum=p4_run_id,
                        increment_attempt=True,
                    )
                    s.commit()
            except Exception as exc:
                failed_phase = True
                alerts.append(f"PHASE4_FAILED:{redact_secrets(str(exc))}")
                with self._sf() as s:
                    _upsert_partition(
                        s,
                        daily_run_id=run_id,
                        phase_name="PHASE4_RESEARCH_FINAL",
                        partition_key="FULL",
                        status=PartitionStatus.FAILED_RETRYABLE.value,
                        error_detail=str(exc),
                        increment_attempt=True,
                    )
                    _emit_alert(
                        s,
                        severity="HIGH",
                        alert_code="PHASE4_PARTITION_FAILED",
                        run_id=run_id,
                        message=str(exc),
                        operator_action="Inspect Phase 4 source adapters and retry failed partitions.",
                    )
                    s.commit()

        # Step 5: Phase 5 Conditional Paper Trade Plan Generation (ONLY from persisted Phase 3/4 outputs)
        if not failed_phase and generate_phase5_plans and p3_final_id and p4_run_id:
            try:
                p5_res = Phase5TradingService(session_factory=self._sf).generate_plans_for_session(
                    session_date,
                    include_ineligible_audit=True,
                    actor=actor,
                )
                p5_plan_count = int(p5_res.get("eligible_plans_created", 0))
                watermarks["phase5"] = {
                    "target_session_date": p5_res.get("target_session_date"),
                    "eligible_plans_created": p5_plan_count,
                    "ineligible_audit_count": p5_res.get("ineligible_audit_count", 0),
                }
                with self._sf() as s:
                    _upsert_partition(
                        s,
                        daily_run_id=run_id,
                        phase_name="PHASE5_PLANS",
                        partition_key="FULL",
                        status=PartitionStatus.COMPLETED.value,
                        payload_checksum=str(p5_plan_count),
                        increment_attempt=True,
                    )
                    s.commit()
            except Exception as exc:
                warnings.append(f"PHASE5_PLAN_GEN_WARNING:{redact_secrets(str(exc))}")
                with self._sf() as s:
                    _upsert_partition(
                        s,
                        daily_run_id=run_id,
                        phase_name="PHASE5_PLANS",
                        partition_key="FULL",
                        status=PartitionStatus.FAILED_RETRYABLE.value,
                        error_detail=str(exc),
                        increment_attempt=True,
                    )
                    s.commit()

        # Step 6: Final Barrier — Reconcile Terminal Coverage vs Data Completeness Separately
        proc_elapsed = round(time.perf_counter() - t_proc_start, 3)
        with self._sf() as s:
            run = s.get(PlatformDailyRun, run_id)
            assert run is not None
            run.phase2_run_id = p2_run_id
            run.phase3_provisional_run_id = p3_prov_id
            run.phase3_final_run_id = p3_final_id
            run.phase4_run_id = p4_run_id
            run.phase5_plan_count = p5_plan_count
            run.processing_seconds = proc_elapsed
            run.phase_watermarks_json = json.dumps(watermarks, default=str)

            # Reconcile exact terminal states from finalized Phase 3 run (or provisional if Phase 4 failed)
            target_p3_id = p3_final_id or p3_prov_id
            counts = {
                "TRADE_CANDIDATE": 0,
                "PROVISIONAL_CANDIDATE": 0,
                "PRE_BREAKOUT_WATCHLIST": 0,
                "WATCHLIST": 0,
                "NO_SETUP": 0,
                "REJECTED": 0,
                "BLOCKED": 0,
                "DATA_INCOMPLETE": 0,
            }
            terminal_cnt = 0
            data_complete_cnt = 0
            full_100pt_resolved_cnt = 0

            if target_p3_id:
                rows = s.scalars(
                    select(StockScreeningResult).where(StockScreeningResult.screening_run_id == target_p3_id)
                ).all()
                terminal_cnt = len(rows)
                for r in rows:
                    st = r.outcome_status
                    if st in counts:
                        counts[st] += 1
                    # EOD data completeness: constituent has complete >=200d price & feature history (not DATA_INCOMPLETE)
                    if st != "DATA_INCOMPLETE":
                        data_complete_cnt += 1
                    # Full 100-pt resolution additionally requires live intraday bid/ask quote spread (2/100 pts)
                    if st != "DATA_INCOMPLETE" and r.final_score_out_of_100 is not None:
                        full_100pt_resolved_cnt += 1

            term_pct = round((terminal_cnt / float(expected_u)) * 100.0, 2) if expected_u else 0.0
            comp_pct = round((data_complete_cnt / float(expected_u)) * 100.0, 2) if expected_u else 0.0
            full_100_pct = round((full_100pt_resolved_cnt / float(expected_u)) * 100.0, 2) if expected_u else 0.0

            watermarks["completeness_breakdown"] = {
                "expected_universe": expected_u,
                "terminal_count": terminal_cnt,
                "terminal_coverage_pct": term_pct,
                "eod_data_complete_count": data_complete_cnt,
                "eod_data_completeness_pct": comp_pct,
                "full_100pt_score_resolved_count": full_100pt_resolved_cnt,
                "full_100pt_score_resolved_pct": full_100_pct,
                "watchlist_breakdown": {
                    "pre_breakout_watchlist": counts["PRE_BREAKOUT_WATCHLIST"],
                    "watchlist": counts["WATCHLIST"],
                    "provisional_candidate": counts["PROVISIONAL_CANDIDATE"],
                },
                "note": (
                    "EOD data completeness counts constituents with complete >=200d price/feature history "
                    "(excluding DATA_INCOMPLETE). Full 100-pt score resolution additionally requires live intraday "
                    "bid/ask quote spread (2/100 pts)."
                ),
            }

            run.terminal_security_count = terminal_cnt
            run.terminal_coverage_pct = term_pct
            run.data_complete_security_count = data_complete_cnt
            run.data_completeness_pct = comp_pct
            run.candidate_count = counts["TRADE_CANDIDATE"]
            run.watchlist_count = counts["PRE_BREAKOUT_WATCHLIST"] + counts["WATCHLIST"] + counts["PROVISIONAL_CANDIDATE"]
            run.no_setup_count = counts["NO_SETUP"]
            run.rejected_count = counts["REJECTED"]
            run.blocked_count = counts["BLOCKED"]
            run.data_incomplete_count = counts["DATA_INCOMPLETE"]

            # Strict completion rule: partial or unresolved mandatory sources NEVER marked COMPLETED!
            parts = s.scalars(
                select(PlatformDailyRunPartition).where(PlatformDailyRunPartition.daily_run_id == run_id)
            ).all()
            has_dead = any(p.status == PartitionStatus.DEAD_LETTER.value for p in parts)
            has_retry = any(p.status == PartitionStatus.FAILED_RETRYABLE.value for p in parts)

            if has_dead:
                run.status = DailyRunStatus.FAILED_FINAL.value
            elif failed_phase or has_retry:
                run.status = DailyRunStatus.FAILED_RETRYABLE.value if terminal_cnt == 0 else DailyRunStatus.PARTIALLY_COMPLETE.value
            elif terminal_cnt < expected_u or p4_status != "COMPLETED" or p3_final_id is None:
                run.status = DailyRunStatus.PARTIALLY_COMPLETE.value
                warnings.append(f"TERMINAL_OR_PHASE4_INCOMPLETE:term={terminal_cnt}/{expected_u},p4={p4_status}")
            elif warnings or counts["DATA_INCOMPLETE"] > 0:
                run.status = DailyRunStatus.COMPLETED_WITH_WARNINGS.value
            else:
                run.status = DailyRunStatus.COMPLETED.value

            run.warnings_json = json.dumps(sorted(set(warnings)))
            run.alerts_json = json.dumps(sorted(set(alerts)))
            run.completed_at = _utcnow()

            # Mark latest for session while preserving older immutable runs
            s.execute(
                update(PlatformDailyRun)
                .where(PlatformDailyRun.session_date == session_date, PlatformDailyRun.id != run_id)
                .values(is_latest_for_session=False)
            )
            run.is_latest_for_session = True
            s.commit()

            out = self._serialize_run(s, run)
            out["idempotent_reused"] = False
            return out

    def retry_failed_partitions(
        self,
        run_id: str,
        *,
        actor: str,
        quotes_by_security_key: dict[str, dict[str, Any]] | None = None,
        phase4_adapters: dict[str, Any] | None = None,
        fno_eligible_symbols: set[str] | None = None,
    ) -> dict[str, Any]:
        """Retry ONLY `FAILED_RETRYABLE` partitions on an incomplete run; NEVER rewrite completed snapshots."""
        with self._sf() as s:
            run = s.get(PlatformDailyRun, run_id)
            if run is None:
                raise ValueError(f"Daily run '{run_id}' not found.")
            if run.status in {DailyRunStatus.COMPLETED.value, DailyRunStatus.COMPLETED_WITH_WARNINGS.value}:
                raise ValueError(f"Run '{run_id}' is already immutable ({run.status}); completed snapshots cannot be rewritten.")
            failed_parts = s.scalars(
                select(PlatformDailyRunPartition).where(
                    PlatformDailyRunPartition.daily_run_id == run_id,
                    PlatformDailyRunPartition.status == PartitionStatus.FAILED_RETRYABLE.value,
                )
            ).all()
            if not failed_parts:
                raise ValueError(f"Run '{run_id}' has no retryable failed partitions.")
            sd = run.session_date
            rp = run.run_purpose
            dm = run.data_mode

        # Re-execute cleanly on the same idempotency key (updates incomplete run in place via durable checkpoints)
        return self.run_daily_workflow(
            sd,
            run_purpose=rp,
            data_mode=dm,
            quotes_by_security_key=quotes_by_security_key,
            phase4_adapters=phase4_adapters,
            fno_eligible_symbols=fno_eligible_symbols,
            actor=actor,
        )

    def _serialize_run(self, session: Session, r: PlatformDailyRun) -> dict[str, Any]:
        parts = session.scalars(
            select(PlatformDailyRunPartition)
            .where(PlatformDailyRunPartition.daily_run_id == r.id)
            .order_by(PlatformDailyRunPartition.phase_name.asc())
        ).all()
        return {
            "run_id": r.id,
            "idempotency_key": r.idempotency_key,
            "market": r.market,
            "session_date": r.session_date.isoformat(),
            "run_purpose": r.run_purpose,
            "status": r.status,
            "data_mode": r.data_mode,
            "universe_snapshot_id": r.universe_snapshot_id,
            "phase2_run_id": r.phase2_run_id,
            "phase3_provisional_run_id": r.phase3_provisional_run_id,
            "phase3_final_run_id": r.phase3_final_run_id,
            "phase4_run_id": r.phase4_run_id,
            "phase5_plan_count": r.phase5_plan_count,
            "expected_unique_securities": r.expected_unique_securities,
            "terminal_security_count": r.terminal_security_count,
            "terminal_coverage_pct": r.terminal_coverage_pct,
            "data_complete_security_count": r.data_complete_security_count,
            "data_completeness_pct": r.data_completeness_pct,
            "state_counts": {
                "TRADE_CANDIDATE": r.candidate_count,
                "WATCHLIST": r.watchlist_count,
                "NO_SETUP": r.no_setup_count,
                "REJECTED": r.rejected_count,
                "BLOCKED": r.blocked_count,
                "DATA_INCOMPLETE": r.data_incomplete_count,
            },
            "source_wait_seconds": r.source_wait_seconds,
            "processing_seconds": r.processing_seconds,
            "phase_watermarks": json.loads(r.phase_watermarks_json or "{}"),
            "source_finality": json.loads(r.source_finality_json or "{}"),
            "config_manifest_hash": r.config_manifest_hash,
            "config_manifest": json.loads(r.config_manifest_json or "{}"),
            "app_build_id": r.app_build_id,
            "schema_version": r.schema_version,
            "warnings": json.loads(r.warnings_json or "[]"),
            "alerts": json.loads(r.alerts_json or "[]"),
            "is_latest_for_session": r.is_latest_for_session,
            "started_at": r.started_at.isoformat(),
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "partitions": [
                {
                    "phase_name": p.phase_name,
                    "partition_key": p.partition_key,
                    "status": p.status,
                    "attempt_count": p.attempt_count,
                    "max_attempts": p.max_attempts,
                    "payload_checksum": p.payload_checksum,
                    "last_error": p.last_error_redacted,
                    "updated_at": p.updated_at.isoformat(),
                }
                for p in parts
            ],
        }
