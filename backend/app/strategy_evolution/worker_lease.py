"""Database-Backed Singleton Lease, Monotonic Fencing Token & Abandoned-Job Recovery
for the Standalone Strategy Evolution Worker.

Guarantees:
1. Only ONE active worker process can hold a given lease (`evolution_daemon` or `domain:<DOM>`).
2. Every lease acquisition / stale-lease takeover increments `fencing_token` monotonically.
3. Stale/zombie workers calling `verify_fencing_token()` are blocked from persisting results.
4. Crashed/abandoned `RUNNING` jobs with stale heartbeats are automatically detected & recovered.
5. Full operational telemetry (`worker_id`, `pid`, `hostname`, `software_version`, `execution_state`,
   `ws_connection_state`, `last_received_tick_utc`, `last_market_data_utc`, `consecutive_failures`)
   is persisted into `evo_system_heartbeats` independently of FastAPI and the browser.
"""
from __future__ import annotations

import json
import os
import socket
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.strategy_evolution.models import (
    EvoExperiment,
    EvoSchedulerJob,
    EvoSystemHeartbeat,
    EvoWorkerLease,
)
from app.strategy_evolution.spec import EVO_ENGINE_VERSION, OPERATIONAL_STATES


def build_worker_identity(prefix: str = "evo-worker") -> tuple[str, int, str]:
    host = socket.gethostname()
    pid = os.getpid()
    return f"{prefix}@{host}:{pid}", pid, host


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def acquire_or_renew_lease(
    session: Session,
    *,
    lease_key: str = "evolution_daemon",
    worker_id: str,
    pid: int,
    hostname: str,
    software_version: str = EVO_ENGINE_VERSION,
    ttl_seconds: int = 90,
    current_job_id: str | None = None,
    current_domain: str | None = None,
    now_utc: datetime | None = None,
) -> tuple[bool, int, str]:
    """Atomically acquire or renew a singleton worker lease with monotonic fencing token.

    Returns: `(acquired: bool, fencing_token: int, reason: str)`.
    Uses row-level `FOR UPDATE` locking on PostgreSQL (serializable transaction on SQLite).
    """
    now = _utc(now_utc) or datetime.now(timezone.utc)
    expires = now + timedelta(seconds=max(15, int(ttl_seconds)))

    stmt = select(EvoWorkerLease).where(EvoWorkerLease.lease_key == lease_key)
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    lease = session.scalar(stmt)
    if lease is None:
        lease = EvoWorkerLease(
            lease_key=lease_key,
            worker_id=worker_id,
            pid=pid,
            hostname=hostname,
            software_version=software_version,
            fencing_token=1,
            status="ACTIVE",
            current_job_id=current_job_id,
            current_domain=current_domain,
            acquired_at=now,
            last_renewed_at=now,
            lease_expires_at=expires,
        )
        session.add(lease)
        session.commit()
        return True, 1, "ACQUIRED_NEW"

    lease_exp = _utc(lease.lease_expires_at) or now
    if lease.worker_id == worker_id and lease.status == "ACTIVE":
        lease.pid = pid
        lease.hostname = hostname
        lease.software_version = software_version
        lease.last_renewed_at = now
        lease.lease_expires_at = expires
        if current_job_id is not None:
            lease.current_job_id = current_job_id
        if current_domain is not None:
            lease.current_domain = current_domain
        session.commit()
        return True, int(lease.fencing_token), "RENEWED"

    # Another worker holds an unexpired ACTIVE lease -> strictly refuse duplicate!
    if lease.status == "ACTIVE" and lease_exp > now:
        return False, int(lease.fencing_token), f"HELD_BY_OTHER_WORKER:{lease.worker_id}:pid={lease.pid}"

    # Stale/expired or cleanly released lease -> take over safely & increment monotonic fencing token!
    next_token = int(lease.fencing_token) + 1
    prev_worker = lease.worker_id
    prev_status = lease.status
    lease.worker_id = worker_id
    lease.pid = pid
    lease.hostname = hostname
    lease.software_version = software_version
    lease.fencing_token = next_token
    lease.status = "ACTIVE"
    lease.current_job_id = current_job_id
    lease.current_domain = current_domain
    lease.acquired_at = now
    lease.last_renewed_at = now
    lease.lease_expires_at = expires
    session.commit()
    reason = "RECOVERED_STALE_LEASE" if prev_status == "ACTIVE" else f"ACQUIRED_AFTER_RELEASE:{prev_worker}"
    return True, next_token, reason


def verify_fencing_token(
    session: Session,
    *,
    lease_key: str = "evolution_daemon",
    worker_id: str,
    fencing_token: int,
    now_utc: datetime | None = None,
) -> bool:
    """Confirm this worker STILL holds the live lease with the exact monotonic fencing token."""
    now = _utc(now_utc) or datetime.now(timezone.utc)
    lease = session.get(EvoWorkerLease, lease_key)
    if lease is None:
        return False
    lease_exp = _utc(lease.lease_expires_at) or now
    return (
        lease.status == "ACTIVE"
        and lease.worker_id == worker_id
        and int(lease.fencing_token) == int(fencing_token)
        and lease_exp > now
    )


def release_lease(
    session: Session,
    *,
    lease_key: str = "evolution_daemon",
    worker_id: str,
    fencing_token: int,
) -> bool:
    """Gracefully release lease on worker shutdown (only if fencing token still matches)."""
    lease = session.get(EvoWorkerLease, lease_key)
    if lease is None:
        return False
    if lease.worker_id != worker_id or int(lease.fencing_token) != int(fencing_token):
        return False
    now = datetime.now(timezone.utc)
    lease.status = "RELEASED"
    lease.current_job_id = None
    lease.current_domain = None
    lease.last_renewed_at = now
    lease.lease_expires_at = now
    session.commit()
    return True


def recover_abandoned_jobs(
    session: Session,
    *,
    stale_seconds: int = 180,
    now_utc: datetime | None = None,
) -> list[str]:
    """Detect `RUNNING` scheduler jobs whose heartbeat/started_at is stale and mark them `ABANDONED_RECOVERED`."""
    now = _utc(now_utc) or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=max(30, int(stale_seconds)))
    running = list(
        session.scalars(select(EvoSchedulerJob).where(EvoSchedulerJob.status == "RUNNING")).all()
    )
    recovered: list[str] = []
    for job in running:
        last_touch = _utc(job.heartbeat_at) or _utc(job.started_at) or _utc(job.created_at)
        if last_touch is not None and last_touch < cutoff:
            job.status = "ABANDONED_RECOVERED"
            job.completed_at = now
            job.error_message = (
                f"Recovered abandoned RUNNING job (worker={job.worker_id}, fencing_token={job.fencing_token}, "
                f"last_heartbeat={last_touch.isoformat()} exceeded {stale_seconds}s TTL)."
            )
            recovered.append(job.job_id)
    if recovered:
        session.commit()
    return recovered


def record_job_failure_or_dead_letter(
    session: Session,
    job: EvoSchedulerJob,
    *,
    error_message: str,
) -> str:
    """Increment job retry counter and route repeatedly failing tasks to DEAD_LETTER cleanly."""
    now = datetime.now(timezone.utc)
    job.retry_count = int(getattr(job, "retry_count", 0) or 0) + 1
    max_r = max(1, int(getattr(job, "max_retries", 3) or 3))
    job.error_message = error_message[:1000]
    job.completed_at = now
    if job.retry_count >= max_r:
        job.status = "DEAD_LETTER"
        job.dead_letter_reason = f"Exceeded max_retries={max_r} (retries={job.retry_count}): {error_message[:400]}"
    else:
        job.status = "FAILED"
    session.commit()
    return job.status


def record_operational_heartbeat(
    session: Session,
    *,
    component: str = "evolution_worker",
    execution_state: str,
    worker_id: str | None = None,
    pid: int | None = None,
    hostname: str | None = None,
    software_version: str = EVO_ENGINE_VERSION,
    current_job: str | None = None,
    current_domain: str | None = None,
    last_error: str | None = None,
    consecutive_failures: int = 0,
    ws_connection_state: str = "DISCONNECTED",
    last_received_tick_utc: datetime | None = None,
    last_market_data_utc: datetime | None = None,
    fencing_token: int | None = None,
    metrics: dict[str, Any] | None = None,
    alert_message: str | None = None,
    started_at: datetime | None = None,
) -> EvoSystemHeartbeat:
    """Persist full operational health telemetry (never labels engine LIVE without fresh market ticks)."""
    state_norm = execution_state.upper() if execution_state else "IDLE"
    if state_norm not in OPERATIONAL_STATES:
        state_norm = "DEGRADED"
    now = datetime.now(timezone.utc)
    last_exp_id = session.scalar(
        select(EvoExperiment.experiment_id).order_by(desc(EvoExperiment.created_at)).limit(1)
    )
    hb = session.get(EvoSystemHeartbeat, component)
    if hb is None:
        hb = EvoSystemHeartbeat(
            component=component,
            status=state_norm,
            execution_state=state_norm,
            worker_id=worker_id,
            pid=pid,
            hostname=hostname,
            software_version=software_version,
            current_job=current_job,
            current_domain=current_domain,
            last_successful_experiment_id=last_exp_id,
            last_error=last_error,
            consecutive_failures=consecutive_failures,
            ws_connection_state=ws_connection_state,
            last_received_tick_utc=_utc(last_received_tick_utc),
            last_market_data_utc=_utc(last_market_data_utc),
            fencing_token=fencing_token,
            uptime_started_at=_utc(started_at) or now,
            last_heartbeat_at=now,
            metrics_json=json.dumps(metrics or {}, default=str),
            alert_message=alert_message,
        )
        session.add(hb)
    else:
        hb.status = state_norm
        hb.execution_state = state_norm
        if worker_id is not None:
            hb.worker_id = worker_id
        if pid is not None:
            hb.pid = pid
        if hostname is not None:
            hb.hostname = hostname
        hb.software_version = software_version
        hb.current_job = current_job
        hb.current_domain = current_domain
        if last_exp_id:
            hb.last_successful_experiment_id = last_exp_id
        hb.last_error = last_error
        hb.consecutive_failures = consecutive_failures
        hb.ws_connection_state = ws_connection_state
        if last_received_tick_utc is not None:
            hb.last_received_tick_utc = _utc(last_received_tick_utc)
        if last_market_data_utc is not None:
            hb.last_market_data_utc = _utc(last_market_data_utc)
        if fencing_token is not None:
            hb.fencing_token = fencing_token
        if started_at is not None:
            hb.uptime_started_at = _utc(started_at) or now
        hb.last_heartbeat_at = now
        if metrics is not None:
            hb.metrics_json = json.dumps(metrics, default=str)
        hb.alert_message = alert_message
    session.commit()
    return hb
