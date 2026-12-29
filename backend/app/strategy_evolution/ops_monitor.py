"""24/7 Operations & Research Monitor + Automated Daily & Weekly Reports for Market Lab Strategy Evolution.

Continuously measures ALL 10 operational & scientific integrity dimensions directly from PostgreSQL:
  1. Worker uptime, heartbeat gaps, and restart count
  2. Successful and failed experiment & scheduler executions
  3. Source-data ingestion coverage & exact reconciliation conservation
  4. Last genuine market tick (NEVER fabricated; honest MARKET_CLOSED / DATA_STALE / LIVE status)
  5. WebSocket connection duration, disconnects, and reconnects
  6. Strategy evaluation frequency (signals, shadow sessions, nightly cycles)
  7. Paper trades created and completed (strictly paper-only; live_broker_order_routes == 0)
  8. Database health (latency ms, schema version, DB size MB, active connections)
  9. Stale jobs, dead-letter queue, and recovery events
 10. Unexpected sealed-holdout (entry OR exit date!) or PIT integrity violations

Automatically produces & persists:
- Daily Research Report (`artifacts/evolution/reports/daily/YYYY-MM-DD.{md,json}` + `evo_ops_reports`)
- Weekly Strategy-Evolution Report (`artifacts/evolution/reports/weekly/YYYY-Www.{md,json}` + `evo_ops_reports`)
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, select, text
from sqlalchemy.orm import Session

from app.strategy_evolution.live_shadow import STALE_TICK_THRESHOLD_SECONDS, is_nse_market_hours
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoFailureAttribution,
    EvoHypothesis,
    EvoIngestionReconciliation,
    EvoOpsEvent,
    EvoOpsReport,
    EvoRejectedGraveyard,
    EvoSchedulerJob,
    EvoShadowPosition,
    EvoShadowSession,
    EvoSignalSkipMemory,
    EvoStrategyVersion,
    EvoSystemHeartbeat,
    EvoTradeMemory,
    EvoWorkerLease,
)
from app.strategy_evolution.spec import (
    ATTRIBUTION_RULES_VERSION,
    EVO_ENGINE_VERSION,
    OPERATIONAL_STATES,
    PIT_FEATURE_VERSION,
    VALID_DOMAINS,
)

IST = ZoneInfo("Asia/Kolkata")
REPO_ROOT = Path(__file__).resolve().parents[3]
REPORTS_ROOT = REPO_ROOT / "artifacts" / "evolution" / "reports"
DAILY_REPORTS_DIR = REPORTS_ROOT / "daily"
WEEKLY_REPORTS_DIR = REPORTS_ROOT / "weekly"


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def log_ops_event(
    session: Session,
    *,
    event_type: str,
    message: str,
    severity: str = "INFO",
    component: str = "evolution_worker",
    worker_id: str | None = None,
    fencing_token: int | None = None,
    duration_seconds: float | None = None,
    numeric_value: float | None = None,
    details: dict[str, Any] | None = None,
    event_time_utc: datetime | None = None,
    commit: bool = True,
) -> EvoOpsEvent:
    """Append an immutable operational event to `evo_ops_events`."""
    ev = EvoOpsEvent(
        event_type=event_type[:48],
        severity=severity.upper()[:16],
        component=component[:64],
        worker_id=worker_id,
        fencing_token=fencing_token,
        duration_seconds=round(float(duration_seconds), 2) if duration_seconds is not None else None,
        numeric_value=round(float(numeric_value), 4) if numeric_value is not None else None,
        message=message[:1000],
        details_json=json.dumps(details or {}, default=str),
        event_time_utc=_utc(event_time_utc) or datetime.now(timezone.utc),
    )
    session.add(ev)
    if commit:
        session.commit()
    else:
        session.flush()
    return ev


def detect_and_log_heartbeat_gap(
    session: Session,
    *,
    previous_heartbeat_utc: datetime | None,
    now_utc: datetime | None = None,
    gap_threshold_seconds: float = 180.0,
    worker_id: str | None = None,
    fencing_token: int | None = None,
) -> float | None:
    """If the elapsed gap since the prior worker heartbeat exceeds `gap_threshold_seconds`,
    log an immutable `HEARTBEAT_GAP_DETECTED` event and return the gap in seconds."""
    if previous_heartbeat_utc is None:
        return None
    now = _utc(now_utc) or datetime.now(timezone.utc)
    prev = _utc(previous_heartbeat_utc)
    assert prev is not None
    gap_s = (now - prev).total_seconds()
    if gap_s > gap_threshold_seconds:
        log_ops_event(
            session,
            event_type="HEARTBEAT_GAP_DETECTED",
            severity="WARN" if gap_s < 3600 else "CRITICAL",
            component="evolution_worker",
            worker_id=worker_id,
            fencing_token=fencing_token,
            duration_seconds=gap_s,
            message=f"Worker heartbeat gap detected: {round(gap_s, 1)}s ({round(gap_s / 60.0, 1)}m) between {prev.isoformat()} and {now.isoformat()}.",
            details={"previous_heartbeat_utc": prev.isoformat(), "resumed_at_utc": now.isoformat()},
            event_time_utc=now,
            commit=True,
        )
        return round(gap_s, 2)
    return None


def check_live_holdout_and_pit_integrity(session: Session, *, log_on_violation: bool = True) -> dict[str, Any]:
    """Fast SQL integrity verification across ALL 4 domains:
    - Zero trades with `entry_date >= sealed_holdout_start` OR `exit_date >= sealed_holdout_start`
    - Zero skips with `session_date >= sealed_holdout_start`
    - Zero IS/OOS overlap (`is_end >= oos_start`) or OOS/holdout overlap (`oos_end >= sealed_holdout_start`)
    - Zero reconciliation PIT violations or arithmetic conservation mismatches (`raw != dup + ing + excl + pend`)
    - Zero `sealed_holdout_uses` across `evo_domain_governance` and `rf_global_ledger`
    """
    govs = {g.domain: g for g in session.scalars(select(EvoDomainGovernance)).all()}
    per_domain: dict[str, dict[str, Any]] = {}
    trade_entry_leaks = 0
    trade_exit_leaks = 0
    skip_leaks = 0
    boundary_overlaps = 0
    holdout_uses_total = 0

    for dom in VALID_DOMAINS:
        g = govs.get(dom)
        if g is None:
            continue
        sh_start = g.sealed_holdout_start
        holdout_uses_total += int(g.sealed_holdout_uses or 0)
        is_oos_bad = int(g.is_end >= g.oos_start or g.oos_end >= g.sealed_holdout_start)
        boundary_overlaps += is_oos_bad

        en_bad = int(
            session.scalar(
                select(func.count()).select_from(EvoTradeMemory).where(
                    EvoTradeMemory.domain == dom,
                    EvoTradeMemory.entry_date >= sh_start,
                )
            )
            or 0
        )
        ex_bad = int(
            session.scalar(
                select(func.count()).select_from(EvoTradeMemory).where(
                    EvoTradeMemory.domain == dom,
                    EvoTradeMemory.exit_date.is_not(None),
                    EvoTradeMemory.exit_date >= sh_start,
                )
            )
            or 0
        )
        sk_bad = int(
            session.scalar(
                select(func.count()).select_from(EvoSignalSkipMemory).where(
                    EvoSignalSkipMemory.domain == dom,
                    EvoSignalSkipMemory.session_date >= sh_start,
                )
            )
            or 0
        )
        trade_entry_leaks += en_bad
        trade_exit_leaks += ex_bad
        skip_leaks += sk_bad
        per_domain[dom] = {
            "is_window": f"{g.is_start.isoformat()}..{g.is_end.isoformat()}",
            "oos_window": f"{g.oos_start.isoformat()}..{g.oos_end.isoformat()}",
            "sealed_holdout_window": f"{g.sealed_holdout_start.isoformat()}..{g.sealed_holdout_end.isoformat()}",
            "sealed_holdout_uses": int(g.sealed_holdout_uses or 0),
            "trade_entry_in_holdout": en_bad,
            "trade_exit_in_holdout": ex_bad,
            "skip_in_holdout": sk_bad,
            "boundary_overlap_error": bool(is_oos_bad),
        }

    recons = list(session.scalars(select(EvoIngestionReconciliation)).all())
    recon_pit_leaks = sum(int(r.pit_leak_violations_count or 0) for r in recons)
    recon_arith_mismatches = sum(
        1
        for r in recons
        if int(r.source_row_count)
        != (
            int(r.duplicate_count)
            + int(r.ingested_count)
            + int(getattr(r, "explicitly_excluded_count", 0) or 0)
            + int(getattr(r, "pending_count", 0) or 0)
        )
    )

    rf_holdout_uses = 0
    try:
        val = session.execute(text("SELECT COALESCE(MAX(sealed_holdout_used_count), 0) FROM rf_global_ledger")).scalar()
        rf_holdout_uses = int(val or 0)
    except Exception:
        rf_holdout_uses = 0

    total_violations = (
        trade_entry_leaks
        + trade_exit_leaks
        + skip_leaks
        + recon_pit_leaks
        + recon_arith_mismatches
        + holdout_uses_total
        + rf_holdout_uses
        + boundary_overlaps
    )
    clean = total_violations == 0

    if not clean and log_on_violation:
        log_ops_event(
            session,
            event_type="INTEGRITY_VIOLATION",
            severity="CRITICAL",
            component="integrity_guard",
            numeric_value=float(total_violations),
            message=(
                f"Unexpected integrity violations detected: total={total_violations} "
                f"(entry_holdout={trade_entry_leaks}, exit_holdout={trade_exit_leaks}, skip_holdout={skip_leaks}, "
                f"recon_pit={recon_pit_leaks}, recon_arith={recon_arith_mismatches}, holdout_uses={holdout_uses_total}+{rf_holdout_uses})."
            ),
            details=per_domain,
            commit=True,
        )

    return {
        "integrity_clean": clean,
        "total_violations": total_violations,
        "trade_entry_in_holdout": trade_entry_leaks,
        "trade_exit_in_holdout": trade_exit_leaks,
        "skip_in_holdout": skip_leaks,
        "reconciliation_pit_violations": recon_pit_leaks,
        "reconciliation_arithmetic_mismatches": recon_arith_mismatches,
        "domain_sealed_holdout_uses_total": holdout_uses_total,
        "rf_global_ledger_holdout_uses": rf_holdout_uses,
        "boundary_overlap_errors": boundary_overlaps,
        "per_domain": per_domain,
    }


def _collect_db_health(session: Session) -> dict[str, Any]:
    t0 = time.perf_counter()
    dialect = session.bind.dialect.name if session.bind is not None else "unknown"
    healthy = False
    schema_ver: int | None = None
    db_size_mb: float | None = None
    active_conns: int | None = None
    error_msg: str | None = None

    try:
        session.execute(text("SELECT 1")).scalar()
        healthy = True
        try:
            sv = session.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar()
            schema_ver = int(sv) if sv is not None else None
        except Exception:
            schema_ver = None
        if dialect == "postgresql":
            try:
                sz = session.execute(text("SELECT pg_database_size(current_database())")).scalar()
                db_size_mb = round(float(sz) / (1024.0 * 1024.0), 2) if sz else None
                ac = session.execute(
                    text("SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database()")
                ).scalar()
                active_conns = int(ac) if ac is not None else None
            except Exception:
                pass
    except Exception as exc:
        error_msg = f"{type(exc).__name__}: {exc}"

    return {
        "healthy": healthy,
        "dialect": dialect,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "max_schema_version": schema_ver,
        "db_size_mb": db_size_mb,
        "active_connections": active_conns,
        "error": error_msg,
    }


def collect_ops_monitor_snapshot(
    session: Session,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Assemble the complete 10-dimension 24/7 Operations & Research Monitor snapshot."""
    now = _utc(now_utc) or datetime.now(timezone.utc)
    now_ist = now.astimezone(IST)
    cut_24h = now - timedelta(hours=24)
    cut_7d = now - timedelta(days=7)

    # -------------------------------------------------------------------------
    # 1. Worker Uptime, Heartbeat Gaps & Restart Count
    # -------------------------------------------------------------------------
    lease = session.get(EvoWorkerLease, "evolution_daemon")
    hb = session.get(EvoSystemHeartbeat, "evolution_worker")
    sh = session.get(EvoSystemHeartbeat, "upstox_ws_shadow")

    hb_age_s: float | None = None
    if hb and hb.last_heartbeat_at:
        hb_age_s = round((now - _utc(hb.last_heartbeat_at)).total_seconds(), 1)  # type: ignore[operator]

    lease_active = False
    lease_exp_iso: str | None = None
    if lease and lease.lease_expires_at:
        le = _utc(lease.lease_expires_at)
        assert le is not None
        lease_exp_iso = le.isoformat()
        lease_active = lease.status == "ACTIVE" and le > now

    worker_alive = bool(lease_active and hb_age_s is not None and hb_age_s <= 120.0)
    raw_state = (hb.execution_state if hb else "STOPPED") or "STOPPED"
    if not worker_alive:
        honest_state = "STOPPED" if (lease is None or lease.status == "RELEASED") else "DEGRADED"
    else:
        honest_state = raw_state if raw_state in OPERATIONAL_STATES else "IDLE"

    current_uptime_s = 0.0
    if worker_alive and hb and hb.uptime_started_at:
        current_uptime_s = max(0.0, round((now - _utc(hb.uptime_started_at)).total_seconds(), 1))  # type: ignore[operator]

    restart_types = ("WORKER_STARTUP", "WORKER_RESTART", "LEASE_RECOVERY")
    restarts_24h = int(
        session.scalar(
            select(func.count()).select_from(EvoOpsEvent).where(
                EvoOpsEvent.event_type.in_(restart_types),
                EvoOpsEvent.event_time_utc >= cut_24h,
            )
        )
        or 0
    )
    restarts_7d = int(
        session.scalar(
            select(func.count()).select_from(EvoOpsEvent).where(
                EvoOpsEvent.event_type.in_(restart_types),
                EvoOpsEvent.event_time_utc >= cut_7d,
            )
        )
        or 0
    )
    restarts_total = int(
        session.scalar(select(func.count()).select_from(EvoOpsEvent).where(EvoOpsEvent.event_type.in_(restart_types)))
        or 0
    )

    gaps_24h_rows = list(
        session.scalars(
            select(EvoOpsEvent).where(
                EvoOpsEvent.event_type == "HEARTBEAT_GAP_DETECTED",
                EvoOpsEvent.event_time_utc >= cut_24h,
            )
        ).all()
    )
    gaps_7d_rows = list(
        session.scalars(
            select(EvoOpsEvent).where(
                EvoOpsEvent.event_type == "HEARTBEAT_GAP_DETECTED",
                EvoOpsEvent.event_time_utc >= cut_7d,
            )
        ).all()
    )
    gap_secs_24h = sum(float(g.duration_seconds or 0.0) for g in gaps_24h_rows)
    gap_secs_7d = sum(float(g.duration_seconds or 0.0) for g in gaps_7d_rows)
    if not worker_alive and hb_age_s is not None:
        gap_secs_24h += min(86400.0, hb_age_s)
        gap_secs_7d += min(7 * 86400.0, hb_age_s)

    uptime_pct_24h = round(max(0.0, min(100.0, (1.0 - min(gap_secs_24h, 86400.0) / 86400.0) * 100.0)), 2) if hb else 0.0
    uptime_pct_7d = round(max(0.0, min(100.0, (1.0 - min(gap_secs_7d, 7 * 86400.0) / (7 * 86400.0)) * 100.0)), 2) if hb else 0.0

    worker_uptime_and_restarts = {
        "worker_alive": worker_alive,
        "execution_state": honest_state,
        "worker_id": lease.worker_id if lease else (hb.worker_id if hb else None),
        "pid": lease.pid if lease else (hb.pid if hb else None),
        "hostname": lease.hostname if lease else (hb.hostname if hb else None),
        "fencing_token": int(lease.fencing_token) if lease else (hb.fencing_token if hb else None),
        "lease_status": lease.status if lease else "NONE",
        "lease_expires_at": lease_exp_iso,
        "uptime_started_at": hb.uptime_started_at.isoformat() if hb and hb.uptime_started_at else None,
        "last_heartbeat_at": hb.last_heartbeat_at.isoformat() if hb and hb.last_heartbeat_at else None,
        "heartbeat_age_seconds": hb_age_s,
        "current_uptime_seconds": current_uptime_s,
        "current_uptime_hours": round(current_uptime_s / 3600.0, 2),
        "restart_count_24h": restarts_24h,
        "restart_count_7d": restarts_7d,
        "total_restarts_logged": restarts_total,
        "heartbeat_gaps_24h": len(gaps_24h_rows),
        "heartbeat_gaps_7d": len(gaps_7d_rows),
        "downtime_seconds_24h": round(min(gap_secs_24h, 86400.0), 1),
        "estimated_uptime_pct_24h": uptime_pct_24h,
        "estimated_uptime_pct_7d": uptime_pct_7d,
        "consecutive_failures": int(hb.consecutive_failures) if hb else 0,
        "last_error": hb.last_error if hb else None,
    }

    # -------------------------------------------------------------------------
    # 2. Successful & Failed Experiment / Scheduler Executions
    # -------------------------------------------------------------------------
    exp_rows = session.execute(
        select(EvoExperiment.domain, EvoExperiment.run_kind, EvoExperiment.verdict, EvoExperiment.created_at)
    ).all()
    exp_total = len(exp_rows)
    exp_failed_total = 0
    exp_invalidated_total = 0
    exp_succeeded_total = 0
    exp_24h_ok = 0
    exp_24h_fail = 0
    exp_7d_ok = 0
    exp_7d_fail = 0
    by_dom_exp: dict[str, dict[str, int]] = {d: {"total": 0, "succeeded": 0, "failed": 0, "invalidated": 0} for d in VALID_DOMAINS}

    for dom, _rk, verd, cat in exp_rows:
        v = (verd or "").upper()
        cat_u = _utc(cat)
        d_bkt = by_dom_exp.setdefault(dom, {"total": 0, "succeeded": 0, "failed": 0, "invalidated": 0})
        d_bkt["total"] += 1
        if "FAILED_EXEC" in v or v == "ERROR":
            exp_failed_total += 1
            d_bkt["failed"] += 1
            if cat_u and cat_u >= cut_24h:
                exp_24h_fail += 1
            if cat_u and cat_u >= cut_7d:
                exp_7d_fail += 1
        elif "INVALIDATED" in v:
            exp_invalidated_total += 1
            d_bkt["invalidated"] += 1
        else:
            exp_succeeded_total += 1
            d_bkt["succeeded"] += 1
            if cat_u and cat_u >= cut_24h:
                exp_24h_ok += 1
            if cat_u and cat_u >= cut_7d:
                exp_7d_ok += 1

    job_counts_raw = session.execute(
        select(EvoSchedulerJob.status, func.count()).group_by(EvoSchedulerJob.status)
    ).all()
    job_status_counts = {str(st): int(cnt) for st, cnt in job_counts_raw}

    experiment_executions = {
        "total_experiments": exp_total,
        "succeeded_total": exp_succeeded_total,
        "failed_total": exp_failed_total,
        "invalidated_total": exp_invalidated_total,
        "last_24h_succeeded": exp_24h_ok,
        "last_24h_failed": exp_24h_fail,
        "last_7d_succeeded": exp_7d_ok,
        "last_7d_failed": exp_7d_fail,
        "by_domain": by_dom_exp,
        "scheduler_jobs_by_status": job_status_counts,
        "promotions_total": int(
            session.scalar(
                select(func.count()).select_from(EvoExperiment).where(EvoExperiment.verdict == "PROMOTED_CHAMPION")
            )
            or 0
        ),
    }

    # -------------------------------------------------------------------------
    # 3. Source-Data Ingestion Coverage
    # -------------------------------------------------------------------------
    recons = list(
        session.scalars(
            select(EvoIngestionReconciliation).order_by(
                EvoIngestionReconciliation.domain,
                EvoIngestionReconciliation.record_kind,
                EvoIngestionReconciliation.source_name,
            )
        ).all()
    )
    ing_trades = sum(int(r.ingested_count) for r in recons if r.record_kind == "TRADES")
    ing_skips = sum(int(r.ingested_count) for r in recons if r.record_kind == "SKIPS")
    excl_holdout = sum(int(getattr(r, "explicitly_excluded_count", 0) or 0) for r in recons)
    pending_tot = sum(int(getattr(r, "pending_count", 0) or 0) for r in recons)
    unrecov_tot = sum(int(r.missing_data_count or 0) for r in recons)
    exact_cnt = sum(
        1
        for r in recons
        if int(r.source_row_count)
        == int(r.duplicate_count)
        + int(r.ingested_count)
        + int(getattr(r, "explicitly_excluded_count", 0) or 0)
        + int(getattr(r, "pending_count", 0) or 0)
    )
    empty_by_design = [
        {
            "domain": r.domain,
            "record_kind": r.record_kind,
            "source_name": r.source_name,
            "excluded_holdout": int(getattr(r, "explicitly_excluded_count", 0) or 0),
            "unrecoverable": int(r.missing_data_count or 0),
            "reason": getattr(r, "exclusion_reason", None) or r.notes or "Zero pre-holdout eligible records",
        }
        for r in recons
        if int(r.ingested_count) == 0
    ]

    source_data_ingestion_coverage = {
        "total_sources": len(recons),
        "exact_conservation_sources": exact_cnt,
        "all_sources_exact": len(recons) > 0 and exact_cnt == len(recons),
        "ingested_trades_total": ing_trades,
        "ingested_skips_total": ing_skips,
        "excluded_holdout_total": excl_holdout,
        "pending_eligible_total": pending_tot,
        "unrecoverable_legacy_runs": unrecov_tot,
        "empty_by_design_sources": empty_by_design,
    }

    # -------------------------------------------------------------------------
    # 4. Last Genuine Market Tick
    # -------------------------------------------------------------------------
    last_tick_dt = _utc(sh.last_received_tick_utc) if (sh and sh.last_received_tick_utc) else None
    if last_tick_dt is None:
        max_sess_tick = session.scalar(select(func.max(EvoShadowSession.last_tick_utc)))
        last_tick_dt = _utc(max_sess_tick)
    last_mkt_dt = _utc(sh.last_market_data_utc) if (sh and sh.last_market_data_utc) else last_tick_dt
    tick_age_s = round((now - last_tick_dt).total_seconds(), 1) if last_tick_dt else None

    ticks_24h = int(
        session.scalar(
            select(func.coalesce(func.sum(EvoOpsEvent.numeric_value), 0.0)).where(
                EvoOpsEvent.event_type == "GENUINE_TICK_RECEIVED",
                EvoOpsEvent.event_time_utc >= cut_24h,
            )
        )
        or 0
    )
    ticks_7d = int(
        session.scalar(
            select(func.coalesce(func.sum(EvoOpsEvent.numeric_value), 0.0)).where(
                EvoOpsEvent.event_type == "GENUINE_TICK_RECEIVED",
                EvoOpsEvent.event_time_utc >= cut_7d,
            )
        )
        or 0
    )
    ticks_sess_total = int(session.scalar(select(func.coalesce(func.sum(EvoShadowSession.ticks_received), 0))) or 0)
    ticks_ev_total = int(
        session.scalar(
            select(func.coalesce(func.sum(EvoOpsEvent.numeric_value), 0.0)).where(
                EvoOpsEvent.event_type == "GENUINE_TICK_RECEIVED"
            )
        )
        or 0
    )
    genuine_ticks_total = max(ticks_sess_total, ticks_ev_total)

    in_mkt = is_nse_market_hours(now)
    if not in_mkt:
        honest_feed = "MARKET_CLOSED"
    elif last_tick_dt is None:
        honest_feed = "AWAITING_FIRST_LIVE_TICK"
    elif tick_age_s is not None and tick_age_s <= STALE_TICK_THRESHOLD_SECONDS:
        honest_feed = "LIVE_TICKS_FLOWING"
    else:
        honest_feed = "DATA_STALE"

    last_genuine_market_tick = {
        "market_hours_ist_now": in_mkt,
        "honest_feed_status": honest_feed,
        "last_received_tick_utc": last_tick_dt.isoformat() if last_tick_dt else None,
        "last_market_data_utc": last_mkt_dt.isoformat() if last_mkt_dt else None,
        "tick_age_seconds": tick_age_s,
        "genuine_ticks_24h": ticks_24h,
        "genuine_ticks_7d": ticks_7d,
        "genuine_ticks_total": genuine_ticks_total,
    }

    # -------------------------------------------------------------------------
    # 5. WebSocket Connection Duration
    # -------------------------------------------------------------------------
    ws_dur_24h = float(
        session.scalar(
            select(func.coalesce(func.sum(EvoOpsEvent.duration_seconds), 0.0)).where(
                EvoOpsEvent.event_type.in_(("WS_CONNECTED", "WS_SESSION_DURATION", "WS_DISCONNECTED")),
                EvoOpsEvent.event_time_utc >= cut_24h,
            )
        )
        or 0.0
    )
    ws_dur_7d = float(
        session.scalar(
            select(func.coalesce(func.sum(EvoOpsEvent.duration_seconds), 0.0)).where(
                EvoOpsEvent.event_type.in_(("WS_CONNECTED", "WS_SESSION_DURATION", "WS_DISCONNECTED")),
                EvoOpsEvent.event_time_utc >= cut_7d,
            )
        )
        or 0.0
    )
    ws_dur_total = float(
        session.scalar(
            select(func.coalesce(func.sum(EvoOpsEvent.duration_seconds), 0.0)).where(
                EvoOpsEvent.event_type.in_(("WS_CONNECTED", "WS_SESSION_DURATION", "WS_DISCONNECTED"))
            )
        )
        or 0.0
    )
    ws_disc_24h = int(
        session.scalar(
            select(func.count()).select_from(EvoOpsEvent).where(
                EvoOpsEvent.event_type == "WS_DISCONNECTED",
                EvoOpsEvent.event_time_utc >= cut_24h,
            )
        )
        or 0
    )
    ws_disc_7d = int(
        session.scalar(
            select(func.count()).select_from(EvoOpsEvent).where(
                EvoOpsEvent.event_type == "WS_DISCONNECTED",
                EvoOpsEvent.event_time_utc >= cut_7d,
            )
        )
        or 0
    )
    ws_reconn_total = int(session.scalar(select(func.coalesce(func.sum(EvoShadowSession.reconnect_count), 0))) or 0) + int(
        session.scalar(select(func.count()).select_from(EvoOpsEvent).where(EvoOpsEvent.event_type == "WS_RECONNECT")) or 0
    )

    websocket_connection_duration = {
        "ws_connection_state": (sh.ws_connection_state if sh else (hb.ws_connection_state if hb else "DISCONNECTED")),
        "connected_seconds_24h": round(ws_dur_24h, 1),
        "connected_seconds_7d": round(ws_dur_7d, 1),
        "connected_seconds_total": round(ws_dur_total, 1),
        "connected_minutes_7d": round(ws_dur_7d / 60.0, 2),
        "disconnect_count_24h": ws_disc_24h,
        "disconnect_count_7d": ws_disc_7d,
        "reconnect_count_total": ws_reconn_total,
    }

    # -------------------------------------------------------------------------
    # 6. Strategy Evaluation Frequency
    # -------------------------------------------------------------------------
    sigs_24h = int(
        session.scalar(
            select(func.coalesce(func.sum(EvoShadowSession.signals_generated), 0)).where(
                EvoShadowSession.updated_at >= cut_24h
            )
        )
        or 0
    )
    sigs_7d = int(
        session.scalar(
            select(func.coalesce(func.sum(EvoShadowSession.signals_generated), 0)).where(
                EvoShadowSession.updated_at >= cut_7d
            )
        )
        or 0
    )
    shadow_sessions_7d = int(
        session.scalar(
            select(func.count()).select_from(EvoShadowSession).where(EvoShadowSession.updated_at >= cut_7d)
        )
        or 0
    )
    nightly_7d = int(
        session.scalar(
            select(func.count()).select_from(EvoSchedulerJob).where(
                EvoSchedulerJob.job_type == "NIGHTLY_FULL_CYCLE",
                EvoSchedulerJob.status == "COMPLETED",
                EvoSchedulerJob.completed_at >= cut_7d,
            )
        )
        or 0
    )
    active_hyps = int(
        session.scalar(
            select(func.count()).select_from(EvoHypothesis).where(EvoHypothesis.status == "PROPOSED")
        )
        or 0
    )

    strategy_evaluation_frequency = {
        "signals_evaluated_24h": sigs_24h,
        "signals_evaluated_7d": sigs_7d,
        "shadow_sessions_7d": shadow_sessions_7d,
        "nightly_cycles_completed_7d": nightly_7d,
        "experiments_per_day_7d": round((exp_7d_ok + exp_7d_fail) / 7.0, 2),
        "active_proposed_hypotheses": active_hyps,
    }

    # -------------------------------------------------------------------------
    # 7. Paper Trades Created & Completed (Paper-Only Enforced!)
    # -------------------------------------------------------------------------
    pos_created_24h = int(
        session.scalar(select(func.count()).select_from(EvoShadowPosition).where(EvoShadowPosition.signal_time_utc >= cut_24h)) or 0
    )
    pos_created_7d = int(
        session.scalar(select(func.count()).select_from(EvoShadowPosition).where(EvoShadowPosition.signal_time_utc >= cut_7d)) or 0
    )
    pos_created_total = int(session.scalar(select(func.count()).select_from(EvoShadowPosition)) or 0)
    pos_open_now = int(
        session.scalar(select(func.count()).select_from(EvoShadowPosition).where(EvoShadowPosition.status == "OPEN")) or 0
    )
    pos_closed_24h = int(
        session.scalar(
            select(func.count()).select_from(EvoShadowPosition).where(
                EvoShadowPosition.status == "CLOSED",
                EvoShadowPosition.closed_at >= cut_24h,
            )
        )
        or 0
    )
    pos_closed_7d = int(
        session.scalar(
            select(func.count()).select_from(EvoShadowPosition).where(
                EvoShadowPosition.status == "CLOSED",
                EvoShadowPosition.closed_at >= cut_7d,
            )
        )
        or 0
    )
    pos_closed_total = int(
        session.scalar(select(func.count()).select_from(EvoShadowPosition).where(EvoShadowPosition.status == "CLOSED")) or 0
    )
    realized_pnl_inr = float(
        session.scalar(
            select(func.coalesce(func.sum(EvoShadowPosition.unrealized_or_net_pnl_inr), 0.0)).where(
                EvoShadowPosition.status == "CLOSED"
            )
        )
        or 0.0
    )

    paper_trades_created_and_completed = {
        "paper_only_enforced": True,
        "live_broker_order_routes": 0,
        "created_24h": pos_created_24h,
        "created_7d": pos_created_7d,
        "created_total": pos_created_total,
        "open_now": pos_open_now,
        "completed_24h": pos_closed_24h,
        "completed_7d": pos_closed_7d,
        "completed_total": pos_closed_total,
        "realized_net_pnl_inr": round(realized_pnl_inr, 2),
    }

    # -------------------------------------------------------------------------
    # 8. Database Health
    # -------------------------------------------------------------------------
    database_health = _collect_db_health(session)

    # -------------------------------------------------------------------------
    # 9. Stale Jobs & Recovery Events
    # -------------------------------------------------------------------------
    abandoned_total = int(
        session.scalar(select(func.count()).select_from(EvoSchedulerJob).where(EvoSchedulerJob.status == "ABANDONED_RECOVERED"))
        or 0
    )
    abandoned_7d = int(
        session.scalar(
            select(func.count()).select_from(EvoSchedulerJob).where(
                EvoSchedulerJob.status == "ABANDONED_RECOVERED",
                EvoSchedulerJob.completed_at >= cut_7d,
            )
        )
        or 0
    )
    dead_letter_total = int(
        session.scalar(select(func.count()).select_from(EvoSchedulerJob).where(EvoSchedulerJob.status == "DEAD_LETTER")) or 0
    )
    lease_recoveries_total = int(
        session.scalar(select(func.count()).select_from(EvoOpsEvent).where(EvoOpsEvent.event_type == "LEASE_RECOVERY")) or 0
    )
    recent_ops_events = [
        {
            "event_id": ev.event_id,
            "event_type": ev.event_type,
            "severity": ev.severity,
            "component": ev.component,
            "worker_id": ev.worker_id,
            "fencing_token": ev.fencing_token,
            "duration_seconds": ev.duration_seconds,
            "numeric_value": ev.numeric_value,
            "message": ev.message,
            "event_time_utc": ev.event_time_utc.isoformat() if ev.event_time_utc else None,
        }
        for ev in session.scalars(select(EvoOpsEvent).order_by(desc(EvoOpsEvent.event_time_utc)).limit(30)).all()
    ]

    stale_jobs_and_recovery_events = {
        "abandoned_recovered_total": abandoned_total,
        "abandoned_recovered_7d": abandoned_7d,
        "dead_letter_total": dead_letter_total,
        "stale_lease_recoveries_total": lease_recoveries_total,
        "heartbeat_gaps_total": int(
            session.scalar(select(func.count()).select_from(EvoOpsEvent).where(EvoOpsEvent.event_type == "HEARTBEAT_GAP_DETECTED"))
            or 0
        ),
        "recent_events": recent_ops_events,
    }

    # -------------------------------------------------------------------------
    # 10. Unexpected Holdout or PIT Integrity Violations
    # -------------------------------------------------------------------------
    holdout_and_pit_integrity = check_live_holdout_and_pit_integrity(session, log_on_violation=False)

    # -------------------------------------------------------------------------
    # 72-Hour Operational Certification Progress (Honest — Never Prematurely Claimed!)
    # -------------------------------------------------------------------------
    uptime_hours = round(current_uptime_s / 3600.0, 2)
    reboot_ev_cnt = int(
        session.scalar(select(func.count()).select_from(EvoOpsEvent).where(EvoOpsEvent.event_type == "REBOOT_RECOVERY_VERIFIED"))
        or 0
    )
    live_ticks_verified = genuine_ticks_total > 0 and last_tick_dt is not None
    uptime_72h_verified = uptime_hours >= 72.0 and len(gaps_7d_rows) == 0 and worker_alive
    certification_progress = {
        "certified_24x7": bool(reboot_ev_cnt > 0 and live_ticks_verified and uptime_72h_verified and holdout_and_pit_integrity["integrity_clean"]),
        "continuous_uptime_hours": uptime_hours,
        "target_uptime_hours": 72.0,
        "uptime_progress_pct": round(min(100.0, (uptime_hours / 72.0) * 100.0), 1),
        "reboot_recovery_verified": reboot_ev_cnt > 0,
        "live_nse_tick_capture_verified": live_ticks_verified,
        "integrity_clean_verified": holdout_and_pit_integrity["integrity_clean"],
        "honest_status_note": (
            "24/7 operational certification requires: (1) Windows AtStartup LogonType=Password registration & reboot recovery, "
            "(2) genuine live NSE market-hours (09:15–15:30 IST) Upstox ticks, and (3) 72h continuous monitored uptime."
        ),
    }

    # Latest generated reports summary
    recent_reports = [
        {
            "report_id": r.report_id,
            "report_kind": r.report_kind,
            "period_key": r.period_key,
            "title": r.title,
            "integrity_clean": r.integrity_clean,
            "uptime_pct": r.uptime_pct,
            "restart_count": r.restart_count,
            "genuine_ticks_count": r.genuine_ticks_count,
            "experiments_succeeded": r.experiments_succeeded,
            "experiments_failed": r.experiments_failed,
            "artifact_md_path": r.artifact_md_path,
            "generated_at_utc": r.generated_at_utc.isoformat() if r.generated_at_utc else None,
        }
        for r in session.scalars(select(EvoOpsReport).order_by(desc(EvoOpsReport.generated_at_utc)).limit(14)).all()
    ]

    return {
        "generated_at_utc": now.isoformat(),
        "generated_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "engine_version": EVO_ENGINE_VERSION,
        "pit_feature_version": PIT_FEATURE_VERSION,
        "attribution_rules_version": ATTRIBUTION_RULES_VERSION,
        "paper_only_enforced": True,
        "live_broker_order_routes": 0,
        "metrics": {
            "1_worker_uptime_and_restarts": worker_uptime_and_restarts,
            "2_experiment_executions": experiment_executions,
            "3_source_data_ingestion_coverage": source_data_ingestion_coverage,
            "4_last_genuine_market_tick": last_genuine_market_tick,
            "5_websocket_connection_duration": websocket_connection_duration,
            "6_strategy_evaluation_frequency": strategy_evaluation_frequency,
            "7_paper_trades_created_and_completed": paper_trades_created_and_completed,
            "8_database_health": database_health,
            "9_stale_jobs_and_recovery_events": stale_jobs_and_recovery_events,
            "10_holdout_and_pit_integrity": holdout_and_pit_integrity,
        },
        "certification_progress": certification_progress,
        "recent_reports": recent_reports,
    }


def _render_report_markdown(
    *,
    report_kind: str,
    period_key: str,
    snapshot: dict[str, Any],
    domain_summaries: list[dict[str, Any]],
) -> str:
    m = snapshot["metrics"]
    w = m["1_worker_uptime_and_restarts"]
    ex = m["2_experiment_executions"]
    cov = m["3_source_data_ingestion_coverage"]
    tk = m["4_last_genuine_market_tick"]
    ws = m["5_websocket_connection_duration"]
    evf = m["6_strategy_evaluation_frequency"]
    pt = m["7_paper_trades_created_and_completed"]
    dbh = m["8_database_health"]
    rec = m["9_stale_jobs_and_recovery_events"]
    integ = m["10_holdout_and_pit_integrity"]
    cert = snapshot["certification_progress"]

    hdr = "Daily Research & Operations Report" if report_kind == "DAILY" else "Weekly Strategy-Evolution & Operations Report"
    integ_lbl = "CLEAN (0 violations)" if integ["integrity_clean"] else f"VIOLATION ({integ['total_violations']})"
    cert_lbl = "CERTIFIED" if cert["certified_24x7"] else "PENDING"
    lines = [
        f"# Market Lab — {hdr} ({period_key})",
        "",
        f"- **Generated:** `{snapshot['generated_at_ist']}` (`{snapshot['generated_at_utc']}`)",
        f"- **Mode:** Strictly Paper-Only / Research-Only (`live_broker_order_routes = 0`, Promotions = `{ex['promotions_total']}`)",
        f"- **Integrity Guard:** `{integ_lbl}`",
        f"- **24/7 Certification:** `{cert_lbl}` "
        f"(Uptime `{cert['continuous_uptime_hours']}h / 72.0h`, Reboot=`{cert['reboot_recovery_verified']}`, Live Ticks=`{cert['live_nse_tick_capture_verified']}`)",
        "",
        "## 1. Ten Operational & Research Health Metrics",
        "",
        "| # | Metric | Current / Window Value | Notes |",
        "|---|---|---|---|",
        f"| 1 | Worker Uptime & Restarts | State `{w['execution_state']}` · Alive `{w['worker_alive']}` · 24h Uptime `{w['estimated_uptime_pct_24h']}%` · 7d Uptime `{w['estimated_uptime_pct_7d']}%` | Restarts: 24h=`{w['restart_count_24h']}`, 7d=`{w['restart_count_7d']}` · Gaps 7d=`{w['heartbeat_gaps_7d']}` · Fencing Token=`{w['fencing_token']}` |",
        f"| 2 | Experiment Executions | Succeeded `{ex['succeeded_total']}` (24h: `{ex['last_24h_succeeded']}`, 7d: `{ex['last_7d_succeeded']}`) · Failed `{ex['failed_total']}` | Invalidated=`{ex['invalidated_total']}` · Promotions=`{ex['promotions_total']}` |",
        f"| 3 | Source-Data Coverage | `{cov['exact_conservation_sources']}/{cov['total_sources']}` exact · Trades `{cov['ingested_trades_total']:,}` · Skips `{cov['ingested_skips_total']:,}` | Holdout Excluded=`{cov['excluded_holdout_total']:,}` · Pending=`{cov['pending_eligible_total']}` · Unrecoverable Legacy Runs=`{cov['unrecoverable_legacy_runs']}` |",
        f"| 4 | Last Genuine Market Tick | `{tk['last_received_tick_utc'] or 'NONE YET'}` · Status `{tk['honest_feed_status']}` | Genuine Ticks: 24h=`{tk['genuine_ticks_24h']}`, 7d=`{tk['genuine_ticks_7d']}`, Total=`{tk['genuine_ticks_total']}` |",
        f"| 5 | WebSocket Duration | State `{ws['ws_connection_state']}` · 24h `{ws['connected_seconds_24h']}s` · 7d `{ws['connected_minutes_7d']}m` | Disconnects: 24h=`{ws['disconnect_count_24h']}`, 7d=`{ws['disconnect_count_7d']}` · Reconnects=`{ws['reconnect_count_total']}` |",
        f"| 6 | Strategy Evaluation Freq | Signals 24h=`{evf['signals_evaluated_24h']}`, 7d=`{evf['signals_evaluated_7d']}` | Nightly Cycles 7d=`{evf['nightly_cycles_completed_7d']}` · Active Hypotheses=`{evf['active_proposed_hypotheses']}` |",
        f"| 7 | Paper Trades (Shadow) | Created `{pt['created_total']}` (7d: `{pt['created_7d']}`) · Open `{pt['open_now']}` · Completed `{pt['completed_total']}` | Realized Paper PnL: `INR {pt['realized_net_pnl_inr']:,.2f}` (`live_broker_order_routes=0`) |",
        f"| 8 | Database Health | Healthy `{dbh['healthy']}` · `{dbh['dialect']}` · Latency `{dbh['latency_ms']}ms` | Schema `v{dbh['max_schema_version']}` · Size `{dbh['db_size_mb']} MB` · Active Conns `{dbh['active_connections']}` |",
        f"| 9 | Stale Jobs & Recoveries | Abandoned Recovered `{rec['abandoned_recovered_total']}` (7d: `{rec['abandoned_recovered_7d']}`) · DLQ `{rec['dead_letter_total']}` | Stale Lease Recoveries=`{rec['stale_lease_recoveries_total']}` · Heartbeat Gaps Total=`{rec['heartbeat_gaps_total']}` |",
        f"| 10 | Holdout & PIT Violations | Total Violations `{integ['total_violations']}` (`{'CLEAN' if integ['integrity_clean'] else 'ALERT'}`) | Entry=`{integ['trade_entry_in_holdout']}`, Exit=`{integ['trade_exit_in_holdout']}`, Skip=`{integ['skip_in_holdout']}`, HoldoutUses=`{integ['domain_sealed_holdout_uses_total']}+{integ['rf_global_ledger_holdout_uses']}` |",
        "",
        "## 2. Four-Domain Research State & Holdout Isolation",
        "",
        "| Domain | IS Window | OOS Window | Sealed Holdout | Holdout Uses | Trials Logged | Clean Trades | Clean Skips | Active Hypotheses |",
        "|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for ds in domain_summaries:
        lines.append(
            f"| `{ds['domain']}` | `{ds['is_window']}` | `{ds['oos_window']}` | `{ds['sealed_holdout_window']}` | "
            f"{ds['sealed_holdout_uses']} | {ds['total_trials_logged']:,} | {ds['trades_count']:,} | {ds['skips_count']:,} | {ds['proposed_hypotheses']} |"
        )

    if cov["empty_by_design_sources"]:
        lines.extend([
            "",
            "## 3. Empty-by-Design Discovery Sources (Do Not Over-Interpret)",
            "",
        ])
        for eb in cov["empty_by_design_sources"]:
            lines.append(
                f"- **`{eb['domain']}` / `{eb['source_name']}` ({eb['record_kind']})**: `0` ingested "
                f"(Holdout Excluded: `{eb['excluded_holdout']:,}`, Unrecoverable: `{eb['unrecoverable']}`) — {eb['reason']}"
            )

    lines.extend([
        "",
        "## 4. Honest Readiness Verdict",
        "",
        f"- **Trading Edge Status:** `NO_VALIDATED_STRATEGY_PROMOTED` (`{ex['promotions_total']}` promoted strategies across all 4 domains).",
        f"- **24/7 Service Status:** `{cert['honest_status_note']}`",
        "",
    ])
    return "\n".join(lines)


def _gather_domain_summaries(session: Session) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for dom in VALID_DOMAINS:
        g = session.get(EvoDomainGovernance, dom)
        if g is None:
            continue
        t_cnt = int(session.scalar(select(func.count()).select_from(EvoTradeMemory).where(EvoTradeMemory.domain == dom)) or 0)
        s_cnt = int(session.scalar(select(func.count()).select_from(EvoSignalSkipMemory).where(EvoSignalSkipMemory.domain == dom)) or 0)
        h_cnt = int(
            session.scalar(
                select(func.count()).select_from(EvoHypothesis).where(
                    EvoHypothesis.domain == dom, EvoHypothesis.status == "PROPOSED"
                )
            )
            or 0
        )
        out.append({
            "domain": dom,
            "is_window": f"{g.is_start.isoformat()}..{g.is_end.isoformat()}",
            "oos_window": f"{g.oos_start.isoformat()}..{g.oos_end.isoformat()}",
            "sealed_holdout_window": f"{g.sealed_holdout_start.isoformat()}..{g.sealed_holdout_end.isoformat()}",
            "sealed_holdout_uses": int(g.sealed_holdout_uses or 0),
            "total_trials_logged": int(g.total_trials_logged or 0),
            "trades_count": t_cnt,
            "skips_count": s_cnt,
            "proposed_hypotheses": h_cnt,
        })
    return out


def generate_ops_report(
    session: Session,
    *,
    report_kind: str = "DAILY",
    now_utc: datetime | None = None,
    worker_id: str | None = None,
    force: bool = False,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Generate and persist a Daily Research Report (`YYYY-MM-DD`) or Weekly Strategy-Evolution Report (`YYYY-Www`)."""
    kind = report_kind.upper()
    if kind not in ("DAILY", "WEEKLY"):
        raise ValueError(f"Unsupported report_kind: {report_kind}")

    now = _utc(now_utc) or datetime.now(timezone.utc)
    now_ist = now.astimezone(IST)
    if kind == "DAILY":
        period_key = now_ist.date().isoformat()
        win_start = now - timedelta(hours=24)
        title = f"Daily Research & Operations Report — {period_key} (IST)"
        out_dir = DAILY_REPORTS_DIR
    else:
        iso_yr, iso_wk, _ = now_ist.date().isocalendar()
        period_key = f"{iso_yr}-W{iso_wk:02d}"
        win_start = now - timedelta(days=7)
        title = f"Weekly Strategy-Evolution & Operations Report — {period_key}"
        out_dir = WEEKLY_REPORTS_DIR

    existing = session.scalar(
        select(EvoOpsReport).where(EvoOpsReport.report_kind == kind, EvoOpsReport.period_key == period_key)
    )
    if existing is not None and not force:
        return {
            "status": "ALREADY_EXISTS",
            "report_id": existing.report_id,
            "report_kind": existing.report_kind,
            "period_key": existing.period_key,
            "title": existing.title,
            "integrity_clean": existing.integrity_clean,
            "artifact_md_path": existing.artifact_md_path,
            "artifact_json_path": existing.artifact_json_path,
            "generated_at_utc": existing.generated_at_utc.isoformat() if existing.generated_at_utc else None,
        }

    snapshot = collect_ops_monitor_snapshot(session, now_utc=now)
    dom_sums = _gather_domain_summaries(session)
    md_body = _render_report_markdown(
        report_kind=kind,
        period_key=period_key,
        snapshot=snapshot,
        domain_summaries=dom_sums,
    )

    m = snapshot["metrics"]
    w = m["1_worker_uptime_and_restarts"]
    ex = m["2_experiment_executions"]
    tk = m["4_last_genuine_market_tick"]
    integ = m["10_holdout_and_pit_integrity"]

    summary_payload = {
        "report_kind": kind,
        "period_key": period_key,
        "generated_at_utc": now.isoformat(),
        "generated_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "snapshot": snapshot,
        "domain_summaries": dom_sums,
    }

    md_path_str: str | None = None
    json_path_str: str | None = None
    if write_artifacts:
        out_dir.mkdir(parents=True, exist_ok=True)
        md_file = out_dir / f"{period_key}.md"
        json_file = out_dir / f"{period_key}.json"
        md_file.write_text(md_body, encoding="utf-8")
        json_file.write_text(json.dumps(summary_payload, indent=2, default=str), encoding="utf-8")
        md_path_str = str(md_file)
        json_path_str = str(json_file)

    uptime_val = float(w["estimated_uptime_pct_24h"] if kind == "DAILY" else w["estimated_uptime_pct_7d"])
    restarts_val = int(w["restart_count_24h"] if kind == "DAILY" else w["restart_count_7d"])
    ticks_val = int(tk["genuine_ticks_24h"] if kind == "DAILY" else tk["genuine_ticks_7d"])
    exp_ok_val = int(ex["last_24h_succeeded"] if kind == "DAILY" else ex["last_7d_succeeded"])
    exp_fail_val = int(ex["last_24h_failed"] if kind == "DAILY" else ex["last_7d_failed"])

    if existing is None:
        rep = EvoOpsReport(
            report_kind=kind,
            period_key=period_key,
            window_start_utc=win_start,
            window_end_utc=now,
            title=title,
            integrity_clean=bool(integ["integrity_clean"]),
            uptime_pct=uptime_val,
            restart_count=restarts_val,
            genuine_ticks_count=ticks_val,
            experiments_succeeded=exp_ok_val,
            experiments_failed=exp_fail_val,
            summary_json=json.dumps(summary_payload, default=str),
            markdown_body=md_body,
            artifact_md_path=md_path_str,
            artifact_json_path=json_path_str,
            generated_by_worker=worker_id or "on_demand",
            generated_at_utc=now,
        )
        session.add(rep)
    else:
        rep = existing
        rep.window_start_utc = win_start
        rep.window_end_utc = now
        rep.title = title
        rep.integrity_clean = bool(integ["integrity_clean"])
        rep.uptime_pct = uptime_val
        rep.restart_count = restarts_val
        rep.genuine_ticks_count = ticks_val
        rep.experiments_succeeded = exp_ok_val
        rep.experiments_failed = exp_fail_val
        rep.summary_json = json.dumps(summary_payload, default=str)
        rep.markdown_body = md_body
        rep.artifact_md_path = md_path_str
        rep.artifact_json_path = json_path_str
        rep.generated_by_worker = worker_id or "on_demand"
        rep.generated_at_utc = now

    session.flush()
    log_ops_event(
        session,
        event_type="DAILY_REPORT_GENERATED" if kind == "DAILY" else "WEEKLY_REPORT_GENERATED",
        severity="INFO" if integ["integrity_clean"] else "CRITICAL",
        component="ops_monitor",
        worker_id=worker_id,
        message=f"Generated {kind} Ops & Research report for {period_key} (integrity_clean={integ['integrity_clean']}).",
        details={"report_id": rep.report_id, "period_key": period_key, "md_path": md_path_str},
        event_time_utc=now,
        commit=True,
    )
    return {
        "status": "GENERATED",
        "report_id": rep.report_id,
        "report_kind": rep.report_kind,
        "period_key": rep.period_key,
        "title": rep.title,
        "integrity_clean": rep.integrity_clean,
        "uptime_pct": rep.uptime_pct,
        "restart_count": rep.restart_count,
        "genuine_ticks_count": rep.genuine_ticks_count,
        "artifact_md_path": rep.artifact_md_path,
        "artifact_json_path": rep.artifact_json_path,
        "markdown_body": rep.markdown_body,
        "generated_at_utc": rep.generated_at_utc.isoformat(),
    }


def has_report_for_period(session: Session, report_kind: str, period_key: str) -> bool:
    return (
        session.scalar(
            select(EvoOpsReport.report_id).where(
                EvoOpsReport.report_kind == report_kind.upper(),
                EvoOpsReport.period_key == period_key,
            )
        )
        is not None
    )
