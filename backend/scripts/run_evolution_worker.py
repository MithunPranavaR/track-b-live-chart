"""Standalone Independent Background Worker & CLI for Market Lab's 4-Domain Strategy Evolution Lab.

Runs COMPLETELY INDEPENDENTLY of React and FastAPI/Uvicorn so API restarts never terminate it,
protected by a PostgreSQL singleton lease + monotonic fencing token (`evo_worker_leases`).

Usage:
  python backend/scripts/run_evolution_worker.py --mode daemon --poll-seconds 30
  python backend/scripts/run_evolution_worker.py --mode status
  python backend/scripts/run_evolution_worker.py --mode bootstrap
  python backend/scripts/run_evolution_worker.py --mode nightly
  python backend/scripts/run_evolution_worker.py --mode shadow-tick
  python backend/scripts/run_evolution_worker.py --mode mark-stopped
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from datetime import datetime, time as dt_time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import desc, select

from app.storage import database as db
from app.strategy_evolution.context_enricher import bootstrap_historical_memory
from app.strategy_evolution.intelligence import check_ollama_status, run_attribution_and_hypotheses
from app.strategy_evolution.live_shadow import (
    has_completed_nightly_for_ist_date,
    is_nse_market_hours,
    probe_upstox_readonly_availability,
    run_nightly_evolution_cycle,
    run_shadow_observation_tick,
)
from app.strategy_evolution.models import EvoSchedulerJob, EvoSystemHeartbeat, EvoWorkerLease
from app.strategy_evolution.spec import EVO_ENGINE_VERSION, VALID_DOMAINS
from app.strategy_evolution.worker_lease import (
    acquire_or_renew_lease,
    build_worker_identity,
    record_operational_heartbeat,
    recover_abandoned_jobs,
    release_lease,
)

IST = ZoneInfo("Asia/Kolkata")
REPO_ROOT = Path(__file__).resolve().parents[2]
EVO_ARTIFACT_DIR = REPO_ROOT / "artifacts" / "evolution"
PID_FILE = EVO_ARTIFACT_DIR / "worker.pid"
LIFECYCLE_LOG = EVO_ARTIFACT_DIR / "logs" / "worker_lifecycle.jsonl"


def _log_event(event_type: str, **payload: object) -> None:
    LIFECYCLE_LOG.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "ts_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S %Z"),
        "event": event_type,
        **payload,
    }
    with LIFECYCLE_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


def _run_daemon(poll_seconds: int, lease_ttl_seconds: int, max_loops: int | None = None) -> int:
    worker_id, pid, hostname = build_worker_identity()
    started_at = datetime.now(timezone.utc)
    stop_flag = {"stop": False}

    def _handle_sig(signum: int, _frame: object) -> None:
        stop_flag["stop"] = True
        _log_event("SIGNAL_RECEIVED", worker_id=worker_id, pid=pid, signum=signum)

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    db.initialize_database()
    _log_event("WORKER_STARTUP", worker_id=worker_id, pid=pid, hostname=hostname, software_version=EVO_ENGINE_VERSION)

    # 1. Acquire singleton DB lease (prevents duplicate workers!)
    with db.SessionLocal() as s:
        acquired, fencing_token, reason = acquire_or_renew_lease(
            s,
            lease_key="evolution_daemon",
            worker_id=worker_id,
            pid=pid,
            hostname=hostname,
            software_version=EVO_ENGINE_VERSION,
            ttl_seconds=lease_ttl_seconds,
        )
        if not acquired:
            _log_event("LEASE_DENIED_DUPLICATE", worker_id=worker_id, pid=pid, reason=reason, existing_token=fencing_token)
            print(json.dumps({"status": "LEASE_DENIED_DUPLICATE", "reason": reason, "fencing_token": fencing_token}, indent=2))
            return 2

        recovered_jobs = recover_abandoned_jobs(s, stale_seconds=max(180, lease_ttl_seconds * 2))
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(pid), encoding="ascii")
        _log_event(
            "LEASE_ACQUIRED",
            worker_id=worker_id,
            pid=pid,
            fencing_token=fencing_token,
            reason=reason,
            recovered_abandoned_jobs=recovered_jobs,
        )

    consecutive_failures = 0
    last_error: str | None = None
    loop_i = 0

    try:
        while not stop_flag["stop"]:
            loop_i += 1
            now_utc = datetime.now(timezone.utc)
            now_ist = now_utc.astimezone(IST)
            in_mkt = is_nse_market_hours(now_utc)
            upstox_probe = probe_upstox_readonly_availability()

            try:
                with db.SessionLocal() as s:
                    ok_lease, tok_now, l_reason = acquire_or_renew_lease(
                        s,
                        lease_key="evolution_daemon",
                        worker_id=worker_id,
                        pid=pid,
                        hostname=hostname,
                        software_version=EVO_ENGINE_VERSION,
                        ttl_seconds=lease_ttl_seconds,
                    )
                    if not ok_lease or tok_now != fencing_token:
                        _log_event("LEASE_LOST_ABORTING", worker_id=worker_id, expected_token=fencing_token, current_token=tok_now, reason=l_reason)
                        return 3

                    recovered = recover_abandoned_jobs(s, stale_seconds=max(180, lease_ttl_seconds * 2))
                    if recovered:
                        _log_event("ABANDONED_JOBS_RECOVERED", worker_id=worker_id, fencing_token=fencing_token, jobs=recovered)

                    # During market hours: run read-only shadow MTM & freshness tick
                    shadow_info: dict[str, object] = {}
                    if in_mkt:
                        shadow_info = run_shadow_observation_tick(
                            s, worker_id=worker_id, pid=pid, hostname=hostname, fencing_token=fencing_token
                        )
                        exec_state = str(shadow_info.get("status") or "DATA_STALE")
                        ws_state = str(shadow_info.get("ws_connection_state") or "STALE_AWAITING_TICKS")
                    else:
                        exec_state = "MARKET_CLOSED"
                        ws_state = upstox_probe["ws_state"]

                    # Record honest operational heartbeat (NEVER claims LIVE when market is closed or ticks are stale!)
                    record_operational_heartbeat(
                        s,
                        component="evolution_worker",
                        execution_state=exec_state,
                        worker_id=worker_id,
                        pid=pid,
                        hostname=hostname,
                        software_version=EVO_ENGINE_VERSION,
                        fencing_token=fencing_token,
                        last_error=last_error,
                        consecutive_failures=consecutive_failures,
                        ws_connection_state=ws_state,
                        started_at=started_at,
                        metrics={
                            "cadence_mode": "MARKET_SHADOW_AND_NIGHTLY",
                            "market_hours_ist": in_mkt,
                            "ist_time": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
                            "loop_count": loop_i,
                            "poll_seconds": poll_seconds,
                            "upstox_readonly": upstox_probe,
                            "ollama": check_ollama_status(timeout=0.6),
                        },
                        alert_message=None if in_mkt else upstox_probe["note"],
                    )
                    record_operational_heartbeat(
                        s,
                        component="postgres_memory",
                        execution_state="RUNNING",
                        worker_id=worker_id,
                        pid=pid,
                        hostname=hostname,
                        fencing_token=fencing_token,
                        metrics={"connected": True, "loop_count": loop_i},
                    )
                    if not in_mkt:
                        record_operational_heartbeat(
                            s,
                            component="upstox_ws_shadow",
                            execution_state="MARKET_CLOSED",
                            worker_id=worker_id,
                            pid=pid,
                            hostname=hostname,
                            fencing_token=fencing_token,
                            ws_connection_state=ws_state,
                            metrics=upstox_probe,
                            alert_message=upstox_probe["note"],
                        )

                    # Weekday post-close (>= 16:05 IST): run 1 idempotent nightly evolution cycle
                    if now_ist.weekday() < 5 and now_ist.time() >= dt_time(16, 5):
                        if not has_completed_nightly_for_ist_date(s, now_ist.date()):
                            _log_event("NIGHTLY_CYCLE_START", worker_id=worker_id, fencing_token=fencing_token, ist_date=now_ist.date().isoformat())
                            cyc = run_nightly_evolution_cycle(
                                s,
                                trigger_source="NIGHTLY_SCHEDULE",
                                use_ollama=False,
                                worker_id=worker_id,
                                pid=pid,
                                hostname=hostname,
                                fencing_token=fencing_token,
                            )
                            _log_event("NIGHTLY_CYCLE_DONE", worker_id=worker_id, fencing_token=fencing_token, status=cyc.get("status"), job_id=cyc.get("job_id"))

                consecutive_failures = 0
                last_error = None
            except Exception as exc:
                consecutive_failures += 1
                last_error = f"{type(exc).__name__}: {exc}"
                _log_event("LOOP_ERROR", worker_id=worker_id, fencing_token=fencing_token, consecutive_failures=consecutive_failures, error=last_error)
                try:
                    with db.SessionLocal() as se:
                        record_operational_heartbeat(
                            se,
                            component="evolution_worker",
                            execution_state="ERROR" if consecutive_failures >= 3 else "DEGRADED",
                            worker_id=worker_id,
                            pid=pid,
                            hostname=hostname,
                            fencing_token=fencing_token,
                            last_error=last_error[:500],
                            consecutive_failures=consecutive_failures,
                            alert_message=last_error[:300],
                        )
                except Exception:
                    pass

            if max_loops is not None and loop_i >= max_loops:
                break

            # Responsive sleep in 1s slices for crisp SIGINT/SIGTERM graceful shutdown
            for _ in range(max(1, poll_seconds)):
                if stop_flag["stop"]:
                    break
                time.sleep(1.0)
    finally:
        try:
            with db.SessionLocal() as s:
                release_lease(s, lease_key="evolution_daemon", worker_id=worker_id, fencing_token=fencing_token)
                record_operational_heartbeat(
                    s,
                    component="evolution_worker",
                    execution_state="STOPPED",
                    worker_id=worker_id,
                    pid=pid,
                    hostname=hostname,
                    fencing_token=fencing_token,
                    alert_message="Standalone evolution worker shut down gracefully.",
                )
        except Exception:
            pass
        _log_event("WORKER_SHUTDOWN", worker_id=worker_id, pid=pid, fencing_token=fencing_token, loops_completed=loop_i)
    return 0


def _print_status() -> None:
    db.initialize_database()
    with db.SessionLocal() as s:
        lease = s.get(EvoWorkerLease, "evolution_daemon")
        hb = s.get(EvoSystemHeartbeat, "evolution_worker")
        sh = s.get(EvoSystemHeartbeat, "upstox_ws_shadow")
        last_job = s.scalar(select(EvoSchedulerJob).order_by(desc(EvoSchedulerJob.created_at)).limit(1))
        now = datetime.now(timezone.utc)
        hb_age = None
        if hb and hb.last_heartbeat_at:
            lt = hb.last_heartbeat_at.astimezone(timezone.utc) if hb.last_heartbeat_at.tzinfo else hb.last_heartbeat_at.replace(tzinfo=timezone.utc)
            hb_age = round((now - lt).total_seconds(), 1)
        out = {
            "ist_now": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S %Z"),
            "lease": {
                "status": lease.status,
                "worker_id": lease.worker_id,
                "pid": lease.pid,
                "hostname": lease.hostname,
                "fencing_token": lease.fencing_token,
                "lease_expires_at": lease.lease_expires_at.isoformat() if lease.lease_expires_at else None,
            } if lease else None,
            "worker_heartbeat": {
                "execution_state": hb.execution_state,
                "worker_id": hb.worker_id,
                "pid": hb.pid,
                "fencing_token": hb.fencing_token,
                "heartbeat_age_seconds": hb_age,
                "ws_connection_state": hb.ws_connection_state,
                "last_received_tick_utc": hb.last_received_tick_utc.isoformat() if hb.last_received_tick_utc else None,
                "consecutive_failures": hb.consecutive_failures,
                "last_error": hb.last_error,
                "alert_message": hb.alert_message,
            } if hb else None,
            "shadow_heartbeat": {
                "execution_state": sh.execution_state,
                "ws_connection_state": sh.ws_connection_state,
                "last_received_tick_utc": sh.last_received_tick_utc.isoformat() if sh.last_received_tick_utc else None,
                "alert_message": sh.alert_message,
            } if sh else None,
            "last_job": {
                "job_id": last_job.job_id,
                "job_type": last_job.job_type,
                "status": last_job.status,
                "completed_at": last_job.completed_at.isoformat() if last_job.completed_at else None,
            } if last_job else None,
        }
        print(json.dumps(out, indent=2))


def _mark_stopped() -> None:
    db.initialize_database()
    with db.SessionLocal() as s:
        lease = s.get(EvoWorkerLease, "evolution_daemon")
        now = datetime.now(timezone.utc)
        if lease is not None:
            lease.status = "RELEASED"
            lease.lease_expires_at = now
        record_operational_heartbeat(
            s,
            component="evolution_worker",
            execution_state="STOPPED",
            alert_message="Stopped by evo_worker_ctl.ps1 stop.",
        )
        s.commit()
    _log_event("WORKER_STOPPED_BY_CTL")


def main() -> None:
    parser = argparse.ArgumentParser(description="Market Lab Standalone Strategy Evolution Worker")
    parser.add_argument(
        "--mode",
        choices=("daemon", "bootstrap", "nightly", "shadow-tick", "status", "mark-stopped"),
        default="daemon",
    )
    parser.add_argument("--domains", nargs="*", default=None)
    parser.add_argument("--max-trades", type=int, default=1200)
    parser.add_argument("--poll-seconds", type=int, default=30)
    parser.add_argument("--lease-ttl", type=int, default=90)
    parser.add_argument("--max-loops", type=int, default=None)
    parser.add_argument("--use-ollama", action="store_true")
    args = parser.parse_args()

    if args.mode == "daemon":
        sys.exit(_run_daemon(args.poll_seconds, args.lease_ttl, args.max_loops))
    if args.mode == "status":
        _print_status()
        return
    if args.mode == "mark-stopped":
        _mark_stopped()
        return

    t0 = time.time()
    db.initialize_database()
    with db.SessionLocal() as s:
        if args.mode == "bootstrap":
            ing = bootstrap_historical_memory(s, domains=args.domains, max_trades_per_domain=args.max_trades)
            attr = {}
            for dom in (args.domains or list(VALID_DOMAINS)):
                if dom in VALID_DOMAINS:
                    attr[dom] = run_attribution_and_hypotheses(s, domain=dom, use_ollama=args.use_ollama)
            print(json.dumps({"mode": "bootstrap", "elapsed_s": round(time.time() - t0, 1), "ingest": ing, "intelligence": attr}, indent=2))
        elif args.mode == "nightly":
            res = run_nightly_evolution_cycle(s, domains=args.domains, trigger_source="CLI_NIGHTLY", use_ollama=args.use_ollama)
            print(json.dumps({"mode": "nightly", "elapsed_s": round(time.time() - t0, 1), **res}, indent=2, default=str))
        elif args.mode == "shadow-tick":
            res = run_shadow_observation_tick(s)
            print(json.dumps({"mode": "shadow-tick", "elapsed_s": round(time.time() - t0, 1), **res}, indent=2))


if __name__ == "__main__":
    main()
