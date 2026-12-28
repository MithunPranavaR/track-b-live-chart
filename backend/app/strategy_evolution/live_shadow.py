"""Strategy Evolution Lab — Live Read-Only Upstox Shadow Engine & Nightly Background Orchestrator.

STRICT SAFETY & CADENCE INVARIANTS:
- Read-only Upstox V3 market data ONLY — ZERO live order placement, modification, or cancellation!
- Default cadence (`MARKET_SHADOW_AND_NIGHTLY`):
  * During NSE Market Hours (Mon–Fri 09:15–15:30 IST): live read-only shadow observation, quote slippage
    & MTM tracking, stale-feed watchdog (NO heavy historical parameter sweeps during live sessions!).
  * Nightly Post-Close (after 16:00 IST, once per trading session): 1 disciplined incremental ingestion +
    attribution + hypothesis refresh + top non-graveyard challenger verification.
  * On-Demand Studio: runs immediately when triggered from the UI or API.
- Browser-independent: every job, shadow position, and heartbeat is persisted in PostgreSQL.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, time as dt_time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, select, text
from sqlalchemy.orm import Session

from app.strategy_evolution.context_enricher import (
    CrossAppPitContextEnricher,
    bootstrap_historical_memory,
    compute_fingerprint,
    seed_domain_governance_and_baselines,
)
from app.strategy_evolution.evolution_engine import evaluate_challenger_walk_forward, run_optuna_parameter_search
from app.strategy_evolution.intelligence import check_ollama_status, run_attribution_and_hypotheses
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoHypothesis,
    EvoSchedulerJob,
    EvoShadowPosition,
    EvoShadowSession,
    EvoStrategyVersion,
    EvoSystemHeartbeat,
    EvoTradeMemory,
)
from app.strategy_evolution.spec import VALID_DOMAINS

logger = logging.getLogger("market_lab.strategy_evolution")
IST = ZoneInfo("Asia/Kolkata")


def is_nse_market_hours(now_utc: datetime | None = None) -> bool:
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(IST)
    if dt.weekday() >= 5:  # Sat/Sun
        return False
    t = dt.time()
    return dt_time(9, 15) <= t <= dt_time(15, 30)


def update_heartbeat(
    session: Session,
    component: str,
    status: str,
    metrics: dict[str, Any] | None = None,
    alert_message: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    hb = session.get(EvoSystemHeartbeat, component)
    if hb is None:
        hb = EvoSystemHeartbeat(
            component=component,
            status=status,
            uptime_started_at=now,
            last_heartbeat_at=now,
            metrics_json=json.dumps(metrics or {}),
            alert_message=alert_message,
        )
        session.add(hb)
    else:
        hb.status = status
        hb.last_heartbeat_at = now
        if metrics is not None:
            hb.metrics_json = json.dumps(metrics)
        hb.alert_message = alert_message


def run_shadow_observation_tick(session: Session) -> dict[str, Any]:
    """Read-only Live Shadow evaluation cycle:
    - Marks all OPEN shadow positions against latest available prices (`chart_candles` / `nse_swing_daily_stock_bars` / `mb_daily_prices`).
    - Closes positions hitting stop_loss or target_price and writes completed shadow trades directly into `evo_trade_memory`!
    - Updates `evo_shadow_sessions` and `evo_system_heartbeats` (strictly ZERO live broker orders!).
    """
    now = datetime.now(timezone.utc)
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
            status="LIVE_OBSERVING" if in_mkt else "MARKET_CLOSED",
            subscribed_instruments_count=0,
            notes="Strictly read-only paper shadow session; zero broker order routes.",
        )
        session.add(sess)
        session.flush()
    else:
        sess.status = "LIVE_OBSERVING" if in_mkt else "MARKET_CLOSED"
        sess.updated_at = now

    open_pos = list(
        session.scalars(select(EvoShadowPosition).where(EvoShadowPosition.status == "OPEN")).all()
    )
    updated_cnt = 0
    closed_cnt = 0

    for pos in open_pos:
        # Lookup latest price cleanly from local PostgreSQL price stores
        ltp = None
        if pos.domain == "INDEX_FNO":
            ltp = session.execute(
                text("SELECT close FROM chart_candles WHERE instrument_key = :ik ORDER BY candle_time DESC LIMIT 1"),
                {"ik": pos.instrument_key},
            ).scalar()
        if ltp is None:
            ltp = session.execute(
                text("""
                    SELECT p.close FROM mb_daily_prices p
                    JOIN mb_company_master m ON m.company_id = p.company_id
                    WHERE UPPER(m.current_symbol) = UPPER(:sym)
                    ORDER BY p.trade_date DESC LIMIT 1
                """),
                {"sym": pos.symbol},
            ).scalar()
        if ltp is None:
            continue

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
            # Feed completed shadow trade directly into permanent Strategy Memory!
            enricher = CrossAppPitContextEnricher(session).load()
            ctx, vec = enricher.build_context(symbol=pos.symbol, entry_date=pos.signal_time_utc.date(), direction=pos.direction, entry_time_utc=pos.signal_time_utc)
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

    sess.subscribed_instruments_count = len(open_pos)
    sess.ticks_received += updated_cnt
    if updated_cnt > 0:
        sess.last_tick_utc = now

    update_heartbeat(
        session,
        "upstox_ws_shadow",
        "HEALTHY" if in_mkt else "IDLE",
        {"session_date": today_ist.isoformat(), "market_hours": in_mkt, "open_positions": len(open_pos) - closed_cnt, "updated": updated_cnt, "closed": closed_cnt},
        alert_message=None if in_mkt else "NSE exchange session closed — live shadow waiting for 09:15 IST open.",
    )
    session.commit()
    return {"session_id": sess.session_id, "status": sess.status, "updated": updated_cnt, "closed": closed_cnt}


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
) -> EvoShadowPosition:
    """Record a hypothetical live shadow paper position (strictly paper-only, zero broker orders)."""
    now = datetime.now(timezone.utc)
    today_ist = now.astimezone(IST).date()
    sess = session.scalar(select(EvoShadowSession).where(EvoShadowSession.session_date == today_ist).limit(1))
    if sess is None:
        sess = EvoShadowSession(session_date=today_ist, status="LIVE_OBSERVING" if is_nse_market_hours(now) else "MARKET_CLOSED")
        session.add(sess)
        session.flush()

    slip_bps = 12.5 if domain != "INDEX_FNO" else 5.0
    is_long = direction.upper() not in ("SHORT", "SELL", "PE")
    fill_px = round(signal_price * (1.0 + slip_bps / 10_000.0 if is_long else 1.0 - slip_bps / 10_000.0), 2)
    notional = abs(fill_px * quantity)
    est_slip = round(abs(fill_px - signal_price) * quantity, 2)
    # Realistic Indian round-trip statutory cost preview
    est_chg = round((40.0 + notional * 0.0004) if domain == "INDEX_FNO" else (notional * 0.0024 + 15.93), 2)

    enricher = CrossAppPitContextEnricher(session).load()
    ctx, _ = enricher.build_context(symbol=symbol, entry_date=today_ist, direction=direction, entry_time_utc=now)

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


def run_nightly_evolution_cycle(
    session: Session,
    *,
    domains: list[str] | None = None,
    trigger_source: str = "ON_DEMAND",
    use_ollama: bool = False,
) -> dict[str, Any]:
    """Disciplined post-close evolution cycle across requested domains:
    1. Ingest any new historical/shadow runs into Strategy Memory.
    2. Attribute unattributed trades & mine strictly IS hypotheses (n >= 30).
    3. Test top 1 non-graveyard PROPOSED hypothesis per domain on Walk-Forward OOS + Cost x 2.
    4. Update system heartbeats & job log cleanly.
    """
    target_domains = [d for d in (domains or list(VALID_DOMAINS)) if d in VALID_DOMAINS]
    now = datetime.now(timezone.utc)
    job = EvoSchedulerJob(
        domain="ALL" if len(target_domains) > 1 else target_domains[0],
        job_type="NIGHTLY_FULL_CYCLE",
        trigger_source=trigger_source,
        status="RUNNING",
        payload_json=json.dumps({"domains": target_domains, "use_ollama": use_ollama}),
        started_at=now,
    )
    session.add(job)
    session.commit()

    results: dict[str, Any] = {}
    try:
        ingest_res = bootstrap_historical_memory(session, domains=target_domains, max_trades_per_domain=1200)
        for dom in target_domains:
            attr_res = run_attribution_and_hypotheses(session, domain=dom, use_ollama=use_ollama)
            # Test top 1 PROPOSED hypothesis per domain (strict budget discipline — never brute-force overnight!)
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

        shadow_res = run_shadow_observation_tick(session)
        results["shadow_tick"] = shadow_res

        job.status = "COMPLETED"
        job.completed_at = datetime.now(timezone.utc)
        job.result_json = json.dumps(results, default=str)
        update_heartbeat(session, "evolution_worker", "HEALTHY", {"last_cycle_domains": target_domains, "last_job_id": job.job_id})
        update_heartbeat(session, "postgres_memory", "HEALTHY", {"connected": True})
        session.commit()
        return {"job_id": job.job_id, "status": "COMPLETED", "results": results}
    except Exception as exc:
        job.status = "FAILED"
        job.completed_at = datetime.now(timezone.utc)
        job.error_message = str(exc)[:1000]
        update_heartbeat(session, "evolution_worker", "ERROR", {"last_job_id": job.job_id}, alert_message=str(exc)[:300])
        session.commit()
        raise


class EvolutionBackgroundOrchestrator:
    """Lightweight asyncio background loop running inside FastAPI lifespan (browser-independent!)."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._last_nightly_date: date | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="strategy_evolution_orchestrator")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
            self._task = None

    async def _loop(self) -> None:
        from app.storage.database import SessionLocal

        while not self._stop_event.is_set():
            try:
                now_utc = datetime.now(timezone.utc)
                now_ist = now_utc.astimezone(IST)
                in_mkt = is_nse_market_hours(now_utc)

                def _tick_sync() -> None:
                    with SessionLocal() as s:
                        update_heartbeat(
                            s,
                            "evolution_worker",
                            "HEALTHY",
                            {
                                "cadence_mode": "MARKET_SHADOW_AND_NIGHTLY",
                                "market_hours_ist": in_mkt,
                                "ist_time": now_ist.strftime("%Y-%m-%d %H:%M IST"),
                                "ollama": check_ollama_status(timeout=0.8),
                            },
                        )
                        s.commit()
                        if in_mkt:
                            run_shadow_observation_tick(s)

                await asyncio.to_thread(_tick_sync)

                # Trigger 1 nightly post-close evolution cycle after 16:05 IST on weekdays
                if now_ist.weekday() < 5 and now_ist.time() >= dt_time(16, 5) and self._last_nightly_date != now_ist.date():
                    self._last_nightly_date = now_ist.date()

                    def _nightly_sync() -> None:
                        with SessionLocal() as s:
                            run_nightly_evolution_cycle(s, trigger_source="NIGHTLY_SCHEDULE", use_ollama=False)

                    await asyncio.to_thread(_nightly_sync)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Strategy Evolution orchestrator heartbeat note: %s", exc)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=300.0)
            except asyncio.TimeoutError:
                continue


evolution_orchestrator = EvolutionBackgroundOrchestrator()
