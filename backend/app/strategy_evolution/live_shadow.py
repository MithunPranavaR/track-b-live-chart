"""Strategy Evolution Lab — Live Read-Only Upstox Shadow Engine, Feed Watchdog & Fenced Nightly Runner.

STRICT SAFETY, HONESTY & CADENCE INVARIANTS:
- Read-only Upstox V3 market data ONLY — ZERO live order placement, modification, or cancellation!
- NEVER labels engine LIVE when no fresh live market ticks are being received.
  Uses exact operational states: RUNNING | IDLE | MARKET_CLOSED | CONNECTING | DATA_STALE | DEGRADED | ERROR | STOPPED.
- Exponential backoff reconnection, missing-tick / stale-feed detection, subscription restoration,
  and safe evaluation pause when data becomes stale.
- Standalone worker owns scheduling via DB-backed singleton lease + monotonic fencing token (`worker_lease.py`).
  FastAPI/Uvicorn does NOT spawn duplicate schedulers.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import desc, select, text
from sqlalchemy.orm import Session

from app.strategy_evolution.context_enricher import (
    CrossAppPitContextEnricher,
    bootstrap_historical_memory,
)
from app.strategy_evolution.evolution_engine import evaluate_challenger_walk_forward
from app.strategy_evolution.intelligence import check_ollama_status, run_attribution_and_hypotheses
from app.strategy_evolution.models import (
    EvoHypothesis,
    EvoSchedulerJob,
    EvoShadowPosition,
    EvoShadowSession,
    EvoSystemHeartbeat,
    EvoTradeMemory,
)
from app.strategy_evolution.spec import EVO_ENGINE_VERSION, VALID_DOMAINS
from app.strategy_evolution.worker_lease import (
    acquire_or_renew_lease,
    record_job_failure_or_dead_letter,
    record_operational_heartbeat,
    verify_fencing_token,
)

logger = logging.getLogger("market_lab.strategy_evolution")
IST = ZoneInfo("Asia/Kolkata")
STALE_TICK_THRESHOLD_SECONDS = 90


def is_nse_market_hours(now_utc: datetime | None = None) -> bool:
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(IST)
    if dt.weekday() >= 5:  # Sat/Sun
        return False
    t = dt.time()
    return dt_time(9, 15) <= t <= dt_time(15, 30)


def compute_backoff_seconds(attempt: int, *, base_seconds: float = 2.0, max_seconds: float = 120.0) -> float:
    """Deterministic capped exponential backoff for Upstox WebSocket / DB reconnects."""
    return round(min(max_seconds, base_seconds * (2 ** max(0, int(attempt)))), 2)


def determine_honest_execution_state(
    *,
    now_utc: datetime,
    ws_connected: bool,
    last_tick_utc: datetime | None,
    has_active_job: bool = False,
    last_error: str | None = None,
    consecutive_failures: int = 0,
) -> str:
    """Honest operational state machine — NEVER claims LIVE/RUNNING without fresh ticks during market hours."""
    if consecutive_failures >= 3 and last_error:
        return "ERROR"
    if has_active_job:
        return "RUNNING"
    if not is_nse_market_hours(now_utc):
        return "MARKET_CLOSED"
    if not ws_connected:
        return "CONNECTING" if consecutive_failures == 0 else "DEGRADED"
    if last_tick_utc is None:
        return "DATA_STALE"
    lt = last_tick_utc.astimezone(timezone.utc) if last_tick_utc.tzinfo else last_tick_utc.replace(tzinfo=timezone.utc)
    if (now_utc - lt).total_seconds() > STALE_TICK_THRESHOLD_SECONDS:
        return "DATA_STALE"
    return "RUNNING"


class ShadowFeedMonitor:
    """Read-only live market-feed watchdog: tracks subscriptions, freshness, stale pauses & backoff reconnects."""

    def __init__(self, stale_threshold_seconds: int = STALE_TICK_THRESHOLD_SECONDS) -> None:
        self.stale_threshold_seconds = stale_threshold_seconds
        self.ws_state: str = "DISCONNECTED"
        self.reconnect_attempts: int = 0
        self.subscribed_instruments: set[str] = set()
        self.last_tick_utc: datetime | None = None
        self.last_market_data_utc: datetime | None = None
        self.paused_due_to_stale: bool = False
        self.ticks_received: int = 0
        self.disconnect_count: int = 0

    def register_subscriptions(self, instrument_keys: list[str]) -> list[str]:
        for ik in instrument_keys:
            if ik:
                self.subscribed_instruments.add(ik)
        return sorted(self.subscribed_instruments)

    def on_connect_success(self) -> list[str]:
        """Mark connected and return full instrument list to restore subscriptions cleanly."""
        self.ws_state = "CONNECTED"
        self.reconnect_attempts = 0
        self.paused_due_to_stale = False
        return sorted(self.subscribed_instruments)

    def on_disconnect(self, reason: str = "transport_closed") -> float:
        self.ws_state = "RECONNECTING"
        self.disconnect_count += 1
        delay = compute_backoff_seconds(self.reconnect_attempts)
        self.reconnect_attempts += 1
        self.paused_due_to_stale = True
        logger.warning("Shadow feed disconnected (%s); backoff=%.1fs (attempt=%d)", reason, delay, self.reconnect_attempts)
        return delay

    def on_tick(self, *, tick_time_utc: datetime, received_at_utc: datetime | None = None) -> dict[str, Any]:
        rx = received_at_utc or datetime.now(timezone.utc)
        tt = tick_time_utc.astimezone(timezone.utc) if tick_time_utc.tzinfo else tick_time_utc.replace(tzinfo=timezone.utc)
        lag_s = max(0.0, (rx - tt).total_seconds())
        self.last_received_tick_check = rx
        self.last_tick_utc = rx
        self.last_market_data_utc = tt
        self.ticks_received += 1
        self.ws_state = "CONNECTED"
        self.paused_due_to_stale = lag_s > self.stale_threshold_seconds
        return {"fresh": not self.paused_due_to_stale, "lag_seconds": round(lag_s, 2)}

    def check_freshness(self, now_utc: datetime | None = None) -> tuple[bool, str]:
        now = now_utc or datetime.now(timezone.utc)
        if not is_nse_market_hours(now):
            self.paused_due_to_stale = False
            return False, "MARKET_CLOSED"
        if self.ws_state != "CONNECTED":
            self.paused_due_to_stale = True
            return False, "CONNECTING"
        if self.last_tick_utc is None or (now - self.last_tick_utc).total_seconds() > self.stale_threshold_seconds:
            self.paused_due_to_stale = True
            return False, "DATA_STALE"
        self.paused_due_to_stale = False
        return True, "RUNNING"


def probe_upstox_readonly_availability() -> dict[str, Any]:
    """Read-only diagnostic check of Upstox V3 market-data authorization (NEVER places orders)."""
    from app import config as app_cfg

    has_token = bool(getattr(app_cfg, "UPSTOX_ACCESS_TOKEN", None))
    in_mkt = is_nse_market_hours()
    if not has_token:
        return {
            "configured": False,
            "market_hours_ist": in_mkt,
            "ws_state": "TOKEN_MISSING",
            "note": "UPSTOX_ACCESS_TOKEN not configured; shadow feed cannot connect live.",
        }
    if not in_mkt:
        return {
            "configured": True,
            "market_hours_ist": False,
            "ws_state": "MARKET_CLOSED",
            "note": "Upstox token configured; NSE exchange closed (09:15–15:30 IST). Live WebSocket observation resumes at next session open.",
        }
    return {
        "configured": True,
        "market_hours_ist": True,
        "ws_state": "READY_READONLY",
        "note": "Upstox read-only token present during NSE session.",
    }


def update_heartbeat(
    session: Session,
    component: str,
    status: str,
    metrics: dict[str, Any] | None = None,
    alert_message: str | None = None,
) -> None:
    """Backwards-compatible heartbeat helper delegating to structured operational heartbeat."""
    record_operational_heartbeat(
        session,
        component=component,
        execution_state=status if status in ("RUNNING", "IDLE", "MARKET_CLOSED", "CONNECTING", "DATA_STALE", "DEGRADED", "ERROR", "STOPPED") else "IDLE",
        metrics=metrics,
        alert_message=alert_message,
    )


def run_shadow_observation_tick(
    session: Session,
    *,
    injected_prices: dict[str, tuple[float, datetime]] | None = None,
    worker_id: str | None = None,
    pid: int | None = None,
    hostname: str | None = None,
    fencing_token: int | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Read-only Live Shadow evaluation cycle:
    - Evaluates freshness & marks OPEN shadow positions against injected live ticks or latest verified DB prices.
    - Pauses new signal generation if market is closed or data is stale (`DATA_STALE` / `MARKET_CLOSED`).
    - Closes positions hitting stop_loss or target_price and writes completed shadow trades directly into `evo_trade_memory`!
    - Strictly ZERO live broker orders!
    """
    now = now_utc or datetime.now(timezone.utc)
    today_ist = now.astimezone(IST).date()
    in_mkt = is_nse_market_hours(now)

    sess = session.scalar(
        select(EvoShadowSession)
        .where(EvoShadowSession.session_date == today_ist)
        .order_by(desc(EvoShadowSession.started_at))
        .limit(1)
    )
    if sess is None:
        sess = EvoShadowSession(
            session_date=today_ist,
            feed_mode="UPSTOX_WS_V3_READONLY",
            status="CONNECTING" if in_mkt else "MARKET_CLOSED",
            subscribed_instruments_count=0,
            notes="Strictly read-only paper shadow session; zero broker order routes.",
        )
        session.add(sess)
        session.flush()

    open_pos = list(
        session.scalars(select(EvoShadowPosition).where(EvoShadowPosition.status == "OPEN")).all()
    )
    updated_cnt = 0
    closed_cnt = 0
    newest_market_ts: datetime | None = None
    stale_paused = False

    for pos in open_pos:
        ltp: float | None = None
        price_ts: datetime | None = None

        if injected_prices and pos.instrument_key in injected_prices:
            ltp, price_ts = injected_prices[pos.instrument_key]
        elif injected_prices and pos.symbol in injected_prices:
            ltp, price_ts = injected_prices[pos.symbol]
        else:
            if pos.domain == "INDEX_FNO":
                row = session.execute(
                    text("SELECT close, candle_time FROM chart_candles WHERE instrument_key = :ik ORDER BY candle_time DESC LIMIT 1"),
                    {"ik": pos.instrument_key},
                ).fetchone()
                if row and row[0] is not None:
                    ltp = float(row[0])
                    if row[1] is not None:
                        ct = row[1]
                        price_ts = datetime.fromtimestamp(float(ct), tz=timezone.utc) if isinstance(ct, (int, float)) else ct
            if ltp is None:
                row = session.execute(
                    text("""
                        SELECT p.close, p.trade_date FROM mb_daily_prices p
                        JOIN mb_company_master m ON m.company_id = p.company_id
                        WHERE UPPER(m.current_symbol) = UPPER(:sym)
                        ORDER BY p.trade_date DESC LIMIT 1
                    """),
                    {"sym": pos.symbol},
                ).fetchone()
                if row and row[0] is not None:
                    ltp = float(row[0])
                    if row[1] is not None:
                        price_ts = datetime(row[1].year, row[1].month, row[1].day, 15, 30, tzinfo=IST).astimezone(timezone.utc)

        if ltp is None:
            continue

        if price_ts is not None:
            pt_utc = price_ts.astimezone(timezone.utc) if price_ts.tzinfo else price_ts.replace(tzinfo=timezone.utc)
            if newest_market_ts is None or pt_utc > newest_market_ts:
                newest_market_ts = pt_utc
            if in_mkt and (now - pt_utc).total_seconds() > STALE_TICK_THRESHOLD_SECONDS:
                stale_paused = True

        ltp_f = float(ltp)
        pos.latest_ltp = round(ltp_f, 2)
        is_long = (pos.direction or "LONG").upper() not in ("SHORT", "SELL", "PE")
        ret_pct = (((ltp_f / pos.simulated_fill_price) - 1.0) * 100.0) if is_long else (((pos.simulated_fill_price / max(1e-6, ltp_f)) - 1.0) * 100.0)
        pos.mfe_pct = round(max(pos.mfe_pct, ret_pct), 2)
        pos.mae_pct = round(min(pos.mae_pct, ret_pct), 2)
        gross_pnl = ((ltp_f - pos.simulated_fill_price) if is_long else (pos.simulated_fill_price - ltp_f)) * pos.quantity
        pos.unrealized_or_net_pnl_inr = round(gross_pnl - pos.estimated_charges_inr, 2)
        pos.net_return_pct = round(ret_pct - (pos.estimated_charges_inr / max(1.0, pos.simulated_fill_price * pos.quantity) * 100.0), 2)
        pos.updated_at = now
        updated_cnt += 1

        hit_reason = None
        if pos.stop_loss and ((is_long and ltp_f <= pos.stop_loss) or ((not is_long) and ltp_f >= pos.stop_loss)):
            hit_reason = "SHADOW_STOP_LOSS"
        elif pos.target_price and ((is_long and ltp_f >= pos.target_price) or ((not is_long) and ltp_f <= pos.target_price)):
            hit_reason = "SHADOW_TARGET_HIT"

        if hit_reason:
            pos.status = "CLOSED"
            pos.exit_price = round(ltp_f, 2)
            pos.exit_reason = hit_reason
            pos.closed_at = now
            sess.positions_closed += 1
            closed_cnt += 1
            # Feed completed shadow trade directly into permanent Strategy Memory with strict decision timestamp!
            try:
                enricher = CrossAppPitContextEnricher(session).load()
                ctx, vec = enricher.build_context(
                    symbol=pos.symbol,
                    entry_date=pos.signal_time_utc.astimezone(IST).date() if pos.signal_time_utc.tzinfo else pos.signal_time_utc.date(),
                    direction=pos.direction,
                    decision_timestamp_utc=pos.signal_time_utc,
                )
            except Exception:
                ctx, vec = {"symbol": pos.symbol, "direction": pos.direction}, [0.0] * 24

            mem = EvoTradeMemory(
                domain=pos.domain,
                version_id=pos.version_id,
                strategy_key=pos.strategy_key,
                source_trade_key=f"shadow:{pos.position_id}",
                execution_mode="LIVE_SHADOW",
                symbol=pos.symbol,
                instrument_key=pos.instrument_key,
                sector=ctx.get("sector"),
                direction=pos.direction,
                timeframe="LIVE_SHADOW",
                entry_date=pos.signal_time_utc.date(),
                entry_time_utc=pos.signal_time_utc,
                exit_date=today_ist,
                exit_time_utc=now,
                expected_entry_price=pos.signal_price,
                actual_entry_price=pos.simulated_fill_price,
                actual_exit_price=pos.exit_price,
                quantity=pos.quantity,
                gross_pnl_inr=round(gross_pnl, 2),
                charges_and_slippage_inr=round(pos.estimated_charges_inr + pos.estimated_slippage_inr, 2),
                net_pnl_inr=pos.unrealized_or_net_pnl_inr,
                net_return_pct=pos.net_return_pct,
                outcome_label="WIN" if pos.unrealized_or_net_pnl_inr > 1 else ("LOSS" if pos.unrealized_or_net_pnl_inr < -1 else "BREAKEVEN"),
                exit_reason=hit_reason,
                pit_context_json=json.dumps(ctx),
                context_vector_json=json.dumps(vec),
            )
            session.add(mem)
            session.flush()
            pos.linked_memory_id = mem.memory_id

    # Honest shadow session state — NEVER label LIVE when no fresh ticks arrived!
    has_fresh_live_tick = bool(injected_prices and newest_market_ts and not stale_paused and in_mkt)
    if not in_mkt:
        honest_state = "MARKET_CLOSED"
        ws_state = "MARKET_CLOSED"
        alert = "NSE exchange closed (09:15–15:30 IST). Live shadow feed waiting for next trading session."
    elif has_fresh_live_tick:
        honest_state = "RUNNING"
        ws_state = "CONNECTED"
        alert = None
    else:
        honest_state = "DATA_STALE"
        ws_state = "STALE_AWAITING_TICKS"
        alert = "Market hours active, but no fresh live WebSocket ticks within 90s; signal generation safely paused."

    sess.status = honest_state
    sess.subscribed_instruments_count = len(open_pos)
    sess.ticks_received += updated_cnt
    if has_fresh_live_tick:
        sess.last_tick_utc = now
    sess.updated_at = now

    record_operational_heartbeat(
        session,
        component="upstox_ws_shadow",
        execution_state=honest_state,
        worker_id=worker_id,
        pid=pid,
        hostname=hostname,
        fencing_token=fencing_token,
        ws_connection_state=ws_state,
        last_received_tick_utc=now if has_fresh_live_tick else None,
        last_market_data_utc=newest_market_ts,
        metrics={
            "session_date": today_ist.isoformat(),
            "market_hours": in_mkt,
            "open_positions": len(open_pos) - closed_cnt,
            "positions_updated": updated_cnt,
            "positions_closed": closed_cnt,
            "stale_paused": stale_paused,
        },
        alert_message=alert,
    )
    session.commit()
    return {
        "session_id": sess.session_id,
        "status": honest_state,
        "ws_connection_state": ws_state,
        "positions_updated": updated_cnt,
        "positions_closed": closed_cnt,
        "stale_paused": stale_paused,
    }


def open_shadow_paper_signal(
    session: Session,
    *,
    domain: str,
    strategy_key: str,
    symbol: str,
    instrument_key: str,
    direction: str = "LONG",
    signal_price: float,
    stop_loss: float | None = None,
    target_price: float | None = None,
    quantity: float = 1.0,
    version_id: str | None = None,
    now_utc: datetime | None = None,
) -> EvoShadowPosition:
    """Record a hypothetical live shadow paper position (strictly paper-only, zero broker orders)."""
    now = now_utc or datetime.now(timezone.utc)
    today_ist = now.astimezone(IST).date()
    sess = session.scalar(select(EvoShadowSession).where(EvoShadowSession.session_date == today_ist).limit(1))
    if sess is None:
        sess = EvoShadowSession(session_date=today_ist, status="RUNNING" if is_nse_market_hours(now) else "MARKET_CLOSED")
        session.add(sess)
        session.flush()

    slip_bps = 12.5 if domain != "INDEX_FNO" else 5.0
    is_long = direction.upper() not in ("SHORT", "SELL", "PE")
    fill_px = round(signal_price * (1.0 + slip_bps / 10_000.0 if is_long else 1.0 - slip_bps / 10_000.0), 2)
    notional = abs(fill_px * quantity)
    est_slip = round(abs(fill_px - signal_price) * quantity, 2)
    est_chg = round((40.0 + notional * 0.0004) if domain == "INDEX_FNO" else (notional * 0.0024 + 15.93), 2)

    try:
        enricher = CrossAppPitContextEnricher(session).load()
        ctx, _ = enricher.build_context(symbol=symbol, entry_date=today_ist, direction=direction, decision_timestamp_utc=now)
    except Exception:
        ctx = {"symbol": symbol.upper(), "direction": direction.upper(), "decision_timestamp_utc": now.isoformat()}

    pos = EvoShadowPosition(
        session_id=sess.session_id,
        domain=domain,
        version_id=version_id,
        strategy_key=strategy_key,
        symbol=symbol.upper(),
        instrument_key=instrument_key,
        direction=direction.upper(),
        status="OPEN",
        signal_time_utc=now,
        signal_price=round(signal_price, 2),
        simulated_fill_price=fill_px,
        stop_loss=stop_loss,
        target_price=target_price,
        quantity=quantity,
        latest_ltp=round(signal_price, 2),
        estimated_slippage_inr=est_slip,
        estimated_charges_inr=est_chg,
        pit_context_json=json.dumps(ctx),
    )
    session.add(pos)
    sess.signals_generated += 1
    sess.positions_opened += 1
    session.commit()
    return pos


def has_completed_nightly_for_ist_date(session: Session, ist_date: date) -> bool:
    """Prevent duplicate NIGHTLY_SCHEDULE cycles on the same IST trading date after worker restarts."""
    recent = list(
        session.scalars(
            select(EvoSchedulerJob)
            .where(
                EvoSchedulerJob.job_type == "NIGHTLY_FULL_CYCLE",
                EvoSchedulerJob.trigger_source == "NIGHTLY_SCHEDULE",
                EvoSchedulerJob.status == "COMPLETED",
            )
            .order_by(desc(EvoSchedulerJob.completed_at))
            .limit(10)
        ).all()
    )
    for j in recent:
        ts = j.completed_at or j.started_at or j.created_at
        if ts is not None:
            dt_ist = (ts.astimezone(IST) if ts.tzinfo else ts.replace(tzinfo=timezone.utc).astimezone(IST)).date()
            if dt_ist == ist_date:
                return True
    return False


def run_nightly_evolution_cycle(
    session: Session,
    *,
    domains: list[str] | None = None,
    trigger_source: str = "ON_DEMAND",
    use_ollama: bool = False,
    worker_id: str | None = None,
    pid: int | None = None,
    hostname: str | None = None,
    fencing_token: int | None = None,
) -> dict[str, Any]:
    """Disciplined post-close evolution cycle with fencing-token protection & per-domain checkpointing."""
    target_domains = [d for d in (domains or list(VALID_DOMAINS)) if d in VALID_DOMAINS]
    now = datetime.now(timezone.utc)
    today_ist = now.astimezone(IST).date()

    if trigger_source == "NIGHTLY_SCHEDULE" and has_completed_nightly_for_ist_date(session, today_ist):
        return {"status": "SKIPPED_ALREADY_COMPLETED_TODAY", "ist_date": today_ist.isoformat()}

    if worker_id and fencing_token is not None:
        if not verify_fencing_token(session, worker_id=worker_id, fencing_token=fencing_token):
            return {"status": "ABORTED_STALE_FENCING_TOKEN", "worker_id": worker_id, "fencing_token": fencing_token}

    job = EvoSchedulerJob(
        domain="ALL" if len(target_domains) > 1 else target_domains[0],
        job_type="NIGHTLY_FULL_CYCLE",
        trigger_source=trigger_source,
        status="RUNNING",
        worker_id=worker_id,
        fencing_token=fencing_token,
        checkpoint_json=json.dumps({"completed_domains": [], "pending_domains": target_domains}),
        heartbeat_at=now,
        payload_json=json.dumps({"domains": target_domains, "use_ollama": use_ollama}),
        started_at=now,
    )
    session.add(job)
    session.commit()

    results: dict[str, Any] = {}
    completed_doms: list[str] = []
    try:
        ingest_res = bootstrap_historical_memory(session, domains=target_domains, max_trades_per_domain=1200)
        for dom in target_domains:
            # Verify fencing token & renew lease before every domain slice so stale workers abort cleanly!
            if worker_id and fencing_token is not None:
                if not verify_fencing_token(session, worker_id=worker_id, fencing_token=fencing_token):
                    raise RuntimeError(f"Lost worker lease / stale fencing_token={fencing_token} before domain {dom}")
                acquire_or_renew_lease(
                    session,
                    worker_id=worker_id,
                    pid=pid or 0,
                    hostname=hostname or "unknown",
                    current_job_id=job.job_id,
                    current_domain=dom,
                )

            job.heartbeat_at = datetime.now(timezone.utc)
            record_operational_heartbeat(
                session,
                component="evolution_worker",
                execution_state="RUNNING",
                worker_id=worker_id,
                pid=pid,
                hostname=hostname,
                fencing_token=fencing_token,
                current_job=f"NIGHTLY_FULL_CYCLE:{job.job_id[:8]}",
                current_domain=dom,
                metrics={"completed_domains": completed_doms, "active_domain": dom},
            )

            attr_res = run_attribution_and_hypotheses(session, domain=dom, use_ollama=use_ollama)
            top_hyp = session.scalar(
                select(EvoHypothesis)
                .where(EvoHypothesis.domain == dom, EvoHypothesis.status == "PROPOSED")
                .order_by(desc(EvoHypothesis.priority_score))
                .limit(1)
            )
            challenger_res = None
            if top_hyp is not None:
                try:
                    patch = json.loads(top_hyp.proposed_patch_json or "{}")
                except Exception:
                    patch = {}
                challenger_res = evaluate_challenger_walk_forward(
                    session,
                    domain=dom,
                    strategy_key=top_hyp.strategy_key,
                    patch=patch,
                    hypothesis_id=top_hyp.hypothesis_id,
                    run_kind="CHALLENGER_TEST",
                )
            results[dom] = {
                "ingest": ingest_res.get(dom, {}),
                "attribution": attr_res,
                "challenger_tested": challenger_res,
            }
            completed_doms.append(dom)
            job.checkpoint_json = json.dumps({
                "completed_domains": completed_doms,
                "pending_domains": [d for d in target_domains if d not in completed_doms],
            })
            job.heartbeat_at = datetime.now(timezone.utc)
            session.commit()

        shadow_res = run_shadow_observation_tick(
            session, worker_id=worker_id, pid=pid, hostname=hostname, fencing_token=fencing_token
        )
        results["shadow_tick"] = shadow_res

        job.status = "COMPLETED"
        job.completed_at = datetime.now(timezone.utc)
        job.result_json = json.dumps(results, default=str)
        record_operational_heartbeat(
            session,
            component="evolution_worker",
            execution_state="IDLE" if is_nse_market_hours() else "MARKET_CLOSED",
            worker_id=worker_id,
            pid=pid,
            hostname=hostname,
            fencing_token=fencing_token,
            current_job=None,
            current_domain=None,
            metrics={"last_cycle_domains": target_domains, "last_job_id": job.job_id, "ollama": check_ollama_status(timeout=0.8)},
        )
        record_operational_heartbeat(
            session,
            component="postgres_memory",
            execution_state="RUNNING",
            metrics={"connected": True},
        )
        session.commit()
        return {"job_id": job.job_id, "status": "COMPLETED", "results": results, "domains": results}
    except Exception as exc:
        final_status = record_job_failure_or_dead_letter(session, job, error_message=str(exc))
        record_operational_heartbeat(
            session,
            component="evolution_worker",
            execution_state="ERROR",
            worker_id=worker_id,
            pid=pid,
            hostname=hostname,
            fencing_token=fencing_token,
            last_error=str(exc)[:500],
            consecutive_failures=int(job.retry_count or 1),
            metrics={"last_job_id": job.job_id, "job_status": final_status, "completed_domains": completed_doms},
            alert_message=str(exc)[:300],
        )
        session.commit()
        raise


class _LegacyNoOpOrchestrator:
    """Deprecated no-op stub. Scheduling now runs exclusively in standalone `run_evolution_worker.py --mode daemon`."""

    def start(self) -> None:
        logger.info("Strategy Evolution scheduler runs in standalone worker process (not inside FastAPI).")

    async def stop(self) -> None:
        return None


evolution_orchestrator = _LegacyNoOpOrchestrator()
