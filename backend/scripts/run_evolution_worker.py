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
from app.strategy_evolution.models import EvoOpsReport, EvoSchedulerJob, EvoShadowPosition, EvoSystemHeartbeat, EvoWorkerLease
from app.strategy_evolution.ops_monitor import (
    check_live_holdout_and_pit_integrity,
    collect_ops_monitor_snapshot,
    detect_and_log_heartbeat_gap,
    generate_ops_report,
    has_report_for_period,
    log_ops_event,
)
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


def _sample_upstox_live_market_tick_readonly(instrument_keys: list[str]) -> dict[str, object]:
    """Strictly READ-ONLY Upstox V3 WebSocket + LTP quote sample called ONLY during NSE market hours (09:15-15:30 IST).
    Measures genuine WebSocket connection duration and returns real instrument prices + tick timestamp.
    NEVER fabricates ticks and NEVER calls any broker order endpoint."""
    import asyncio
    import httpx
    from websockets.asyncio.client import connect as ws_connect
    from app import config as app_cfg

    token = (getattr(app_cfg, "UPSTOX_ACCESS_TOKEN", None) or "").strip()
    if not token:
        return {"connected": False, "ws_duration_s": 0.0, "ticks_count": 0, "prices": {}, "error": "TOKEN_MISSING"}

    keys = sorted({k for k in instrument_keys if k} | {"NSE_INDEX|Nifty 50", "NSE_INDEX|Nifty Bank"})
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    async def _probe() -> dict[str, object]:
        ws_dur = 0.0
        ws_connected = False
        ticks_cnt = 0
        ws_err: str | None = None
        prices: dict[str, tuple[float, datetime]] = {}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                auth_r = await client.get("https://api.upstox.com/v3/feed/market-data-feed/authorize", headers=headers)
                if auth_r.status_code != 200:
                    return {"connected": False, "ws_duration_s": 0.0, "ticks_count": 0, "prices": {}, "error": f"AUTH_HTTP_{auth_r.status_code}"}
                data = auth_r.json().get("data") or {}
                wss_uri = data.get("authorizedRedirectUri") or data.get("authorized_redirect_uri")
                if not wss_uri:
                    return {"connected": False, "ws_duration_s": 0.0, "ticks_count": 0, "prices": {}, "error": "NO_WSS_URI"}

                t_conn = time.monotonic()
                async with ws_connect(wss_uri, open_timeout=10.0, close_timeout=4.0) as ws:
                    ws_connected = True
                    sub_payload = json.dumps({
                        "guid": "marketlab-ops-monitor-readonly",
                        "method": "sub",
                        "data": {"mode": "ltpc", "instrumentKeys": keys[:25]},
                    }).encode("utf-8")
                    await ws.send(sub_payload)
                    try:
                        frame = await asyncio.wait_for(ws.recv(), timeout=4.5)
                        if frame:
                            ticks_cnt += 1
                    except asyncio.TimeoutError:
                        pass
                    await ws.close()
                ws_dur = round(max(0.0, time.monotonic() - t_conn), 2)

                # Read-only LTP quote lookup for live shadow MTM prices (zero order endpoints!)
                q_r = await client.get(
                    "https://api.upstox.com/v2/market-quote/ltp",
                    params={"instrument_key": ",".join(keys[:25])},
                    headers=headers,
                )
                now_rx = datetime.now(timezone.utc)
                if q_r.status_code == 200:
                    q_data = q_r.json().get("data") or {}
                    for _k, v in q_data.items():
                        if isinstance(v, dict) and v.get("last_price") is not None:
                            ik = str(v.get("instrument_token") or _k)
                            prices[ik] = (float(v["last_price"]), now_rx)
                            if ticks_cnt == 0:
                                ticks_cnt = len(prices)
        except Exception as exc:
            ws_err = f"{type(exc).__name__}: {exc}"
        return {
            "connected": ws_connected,
            "ws_duration_s": ws_dur,
            "ticks_count": ticks_cnt,
            "prices": prices,
            "error": ws_err,
        }

    return asyncio.run(_probe())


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
        prev_hb = s.get(EvoSystemHeartbeat, "evolution_worker")
        gap_s = detect_and_log_heartbeat_gap(
            s,
            previous_heartbeat_utc=prev_hb.last_heartbeat_at if prev_hb else None,
            now_utc=started_at,
            gap_threshold_seconds=max(180.0, float(poll_seconds) * 3.0),
            worker_id=worker_id,
            fencing_token=fencing_token,
        )
        log_ops_event(
            s,
            event_type="LEASE_RECOVERY" if reason == "RECOVERED_STALE_LEASE" else "WORKER_STARTUP",
            severity="WARN" if reason == "RECOVERED_STALE_LEASE" else "INFO",
            component="evolution_worker",
            worker_id=worker_id,
            fencing_token=fencing_token,
            duration_seconds=gap_s,
            message=f"Standalone worker started (reason={reason}, recovered_jobs={len(recovered_jobs)}, prior_gap_s={gap_s}).",
            details={"pid": pid, "hostname": hostname, "reason": reason, "recovered_jobs": recovered_jobs},
            event_time_utc=started_at,
            commit=True,
        )
        if recovered_jobs:
            log_ops_event(
                s,
                event_type="STALE_JOB_RECOVERED",
                severity="WARN",
                component="scheduler",
                worker_id=worker_id,
                fencing_token=fencing_token,
                numeric_value=float(len(recovered_jobs)),
                message=f"Recovered {len(recovered_jobs)} abandoned job(s) on startup.",
                details={"job_ids": recovered_jobs},
                commit=True,
            )
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(pid), encoding="ascii")
        _log_event(
            "LEASE_ACQUIRED",
            worker_id=worker_id,
            pid=pid,
            fencing_token=fencing_token,
            reason=reason,
            recovered_abandoned_jobs=recovered_jobs,
            prior_heartbeat_gap_s=gap_s,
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
                        log_ops_event(
                            s,
                            event_type="STALE_JOB_RECOVERED",
                            severity="WARN",
                            component="scheduler",
                            worker_id=worker_id,
                            fencing_token=fencing_token,
                            numeric_value=float(len(recovered)),
                            message=f"Recovered {len(recovered)} stale RUNNING job(s) during poll loop.",
                            details={"job_ids": recovered},
                            commit=True,
                        )

                    # During market hours: sample genuine read-only Upstox V3 WebSocket/LTP tick & run shadow MTM
                    shadow_info: dict[str, object] = {}
                    if in_mkt:
                        open_keys = [
                            p.instrument_key
                            for p in s.scalars(select(EvoShadowPosition).where(EvoShadowPosition.status == "OPEN")).all()
                            if p.instrument_key
                        ]
                        live_sample = _sample_upstox_live_market_tick_readonly(open_keys)
                        if live_sample.get("connected"):
                            log_ops_event(
                                s,
                                event_type="WS_SESSION_DURATION",
                                severity="INFO",
                                component="upstox_ws_shadow",
                                worker_id=worker_id,
                                fencing_token=fencing_token,
                                duration_seconds=float(live_sample.get("ws_duration_s") or 0.0),
                                message=f"Read-only Upstox V3 WS session healthy ({live_sample.get('ws_duration_s')}s, ticks={live_sample.get('ticks_count')}).",
                                commit=True,
                            )
                            if int(live_sample.get("ticks_count") or 0) > 0:
                                log_ops_event(
                                    s,
                                    event_type="GENUINE_TICK_RECEIVED",
                                    severity="INFO",
                                    component="upstox_ws_shadow",
                                    worker_id=worker_id,
                                    fencing_token=fencing_token,
                                    numeric_value=float(live_sample.get("ticks_count") or 0),
                                    message=f"Captured {live_sample.get('ticks_count')} genuine read-only NSE market tick(s).",
                                    commit=True,
                                )
                        elif live_sample.get("error"):
                            log_ops_event(
                                s,
                                event_type="WS_DISCONNECTED",
                                severity="WARN",
                                component="upstox_ws_shadow",
                                worker_id=worker_id,
                                fencing_token=fencing_token,
                                message=f"Upstox V3 read-only feed disconnect/error: {live_sample.get('error')}",
                                commit=True,
                            )
                        injected = live_sample.get("prices") if isinstance(live_sample.get("prices"), dict) and live_sample.get("prices") else None
                        shadow_info = run_shadow_observation_tick(
                            s,
                            injected_prices=injected,
                            worker_id=worker_id,
                            pid=pid,
                            hostname=hostname,
                            fencing_token=fencing_token,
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

                    # Periodic continuous holdout & PIT integrity guard (startup loop 1 + every 30 loops ~= 15 min)
                    if loop_i == 1 or (loop_i % 30 == 0):
                        check_live_holdout_and_pit_integrity(s, log_on_violation=True)

                    # Automated Daily Research Report (post-close >= 16:15 IST, idempotent per IST date)
                    today_iso = now_ist.date().isoformat()
                    if now_ist.time() >= dt_time(16, 15) and not has_report_for_period(s, "DAILY", today_iso):
                        d_rep = generate_ops_report(s, report_kind="DAILY", now_utc=now_utc, worker_id=worker_id)
                        _log_event("DAILY_REPORT_AUTO", period_key=today_iso, status=d_rep.get("status"))

                    # Automated Weekly Strategy-Evolution Report (Friday >= 16:30 IST or Sat/Sun, idempotent per ISO week)
                    iso_yr, iso_wk, _ = now_ist.date().isocalendar()
                    wk_key = f"{iso_yr}-W{iso_wk:02d}"
                    if (now_ist.weekday() == 4 and now_ist.time() >= dt_time(16, 30)) or now_ist.weekday() >= 5:
                        if not has_report_for_period(s, "WEEKLY", wk_key):
                            w_rep = generate_ops_report(s, report_kind="WEEKLY", now_utc=now_utc, worker_id=worker_id)
                            _log_event("WEEKLY_REPORT_AUTO", period_key=wk_key, status=w_rep.get("status"))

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
                sess_dur = max(0.0, (datetime.now(timezone.utc) - started_at).total_seconds())
                log_ops_event(
                    s,
                    event_type="WORKER_SHUTDOWN",
                    severity="INFO",
                    component="evolution_worker",
                    worker_id=worker_id,
                    fencing_token=fencing_token,
                    duration_seconds=sess_dur,
                    message=f"Standalone evolution worker shut down gracefully after {round(sess_dur, 1)}s ({loop_i} loops).",
                    commit=True,
                )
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
        choices=("daemon", "bootstrap", "nightly", "shadow-tick", "status", "mark-stopped", "ops-status", "daily-report", "weekly-report"),
        default="daemon",
    )
    parser.add_argument("--force", action="store_true")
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
        elif args.mode == "ops-status":
            snap = collect_ops_monitor_snapshot(s)
            print(json.dumps(snap, indent=2, default=str))
        elif args.mode == "daily-report":
            rep = generate_ops_report(s, report_kind="DAILY", force=args.force, worker_id="cli")
            print(json.dumps({k: v for k, v in rep.items() if k != "markdown_body"}, indent=2, default=str))
        elif args.mode == "weekly-report":
            rep = generate_ops_report(s, report_kind="WEEKLY", force=args.force, worker_id="cli")
            print(json.dumps({k: v for k, v in rep.items() if k != "markdown_body"}, indent=2, default=str))


if __name__ == "__main__":
    main()
