"""My Swing Workspace Service: Watchlist, Portfolio (Paper & Manual External Tracking),
Daily Portfolio Intelligence (Max 5 NSE Trading Sessions), Daily Action Plan & Deduplicated Alerts.

STRICT CONTRACTS:
- Strictly separates `PAPER_POSITION` vs `MANUALLY_RECORDED_EXTERNAL_HOLDING` (tracking-only).
- ZERO live broker order submission anywhere.
- HARD BLOCKS averaging down into a losing or thesis-invalidated holding.
- HARD BLOCKS stop widening below original structural stop (or trailing stop).
- 5-session counter uses official NSE trading calendar (`default_calendar`), skipping weekends & holidays.
- Discloses `STOP_MONITORING_IMPAIRED` whenever live intraday quotes are unavailable/stale/market-closed.
"""
from __future__ import annotations

import json
import os
import threading
import time as _time_mod
from datetime import date, datetime, time, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.research.models import ResearchCorporateCalendar, ResearchEventCluster
from app.services.nse_swing.adapters import UpstoxMarketDataAdapter
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.models import (
    NseSwingDailyStockBar,
    NseSwingInstrument,
    NseSwingPortfolioEvent,
    NseSwingPortfolioHolding,
    NseSwingScanRun,
    NseSwingStockResult,
    NseSwingWatchlistItem,
    NseSwingWorkspaceAlert,
)
from app.services.swing.cost_model import DeliveryCostModel

ALLOWED_WATCHLIST_STATUSES = {
    "WATCHING",
    "APPROACHING_TRIGGER",
    "SETUP_CONFIRMED",
    "EVENT_RISK",
    "INVALIDATED",
    "PROMOTED_TO_PORTFOLIO",
    "EXPIRED",
}
ALLOWED_PRIORITIES = {"HIGH", "MEDIUM", "LOW"}
ALLOWED_HOLDING_TYPES = {"PAPER_POSITION", "MANUALLY_RECORDED_EXTERNAL_HOLDING"}
OPEN_HOLDING_STATUSES = {"OPEN", "PARTIALLY_CLOSED"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _latest_scan_run(session: Session, scan_run_id: str | None = None) -> NseSwingScanRun | None:
    if scan_run_id:
        return session.get(NseSwingScanRun, scan_run_id)
    return session.scalar(select(NseSwingScanRun).order_by(desc(NseSwingScanRun.created_at)).limit(1))


def _latest_stock_result(session: Session, symbol: str, scan_run_id: str | None = None) -> NseSwingStockResult | None:
    sym_u = symbol.strip().upper()
    run = _latest_scan_run(session, scan_run_id)
    if run is not None:
        rec = session.scalar(
            select(NseSwingStockResult).where(
                NseSwingStockResult.run_id == run.id,
                NseSwingStockResult.symbol == sym_u,
            )
        )
        if rec is not None:
            return rec
    return session.scalar(
        select(NseSwingStockResult)
        .where(NseSwingStockResult.symbol == sym_u)
        .order_by(desc(NseSwingStockResult.created_at))
        .limit(1)
    )


def _latest_eod_closes(session: Session, symbols: list[str]) -> dict[str, tuple[date, float]]:
    """Return latest persisted EOD close (adjusted_close or close) & date for symbols."""
    if not symbols:
        return {}
    syms = sorted({s.strip().upper() for s in symbols if s})
    inst_rows = session.scalars(select(NseSwingInstrument).where(NseSwingInstrument.trading_symbol.in_(syms))).all()
    id_to_sym = {i.id: i.trading_symbol for i in inst_rows}
    if not id_to_sym:
        return {}
    rows = session.scalars(
        select(NseSwingDailyStockBar)
        .where(
            NseSwingDailyStockBar.instrument_id.in_(list(id_to_sym.keys())),
            NseSwingDailyStockBar.interval == "1d",
        )
        .order_by(NseSwingDailyStockBar.trade_date.desc())
        .limit(max(len(syms) * 5, 50))
    ).all()
    out: dict[str, tuple[date, float]] = {}
    for r in rows:
        sym = id_to_sym.get(r.instrument_id)
        if sym and sym not in out:
            out[sym] = (r.trade_date, round(float(r.close), 2))
    return out


def resolve_monitored_prices(
    session: Session,
    symbols: list[str],
    *,
    allow_live_quotes: bool = True,
    price_overrides: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Resolve current monitoring prices strictly honoring fallback & impairment disclosure.

    Never fabricates live ticks; discloses `STOP_MONITORING_IMPAIRED` when live quotes are absent/stale.
    """
    syms = sorted({s.strip().upper() for s in symbols if s})
    eod_map = _latest_eod_closes(session, syms)
    inst_map = {
        i.trading_symbol: i
        for i in session.scalars(select(NseSwingInstrument).where(NseSwingInstrument.trading_symbol.in_(syms))).all()
    } if syms else {}

    live_quotes: dict[str, tuple[float, datetime]] = {}
    live_attempted = False
    if allow_live_quotes and syms:
        keys = [inst_map[s].provider_instrument_key for s in syms if s in inst_map and inst_map[s].provider_instrument_key]
        if keys:
            adapter = UpstoxMarketDataAdapter()
            if adapter.configured:
                live_attempted = True
                try:
                    snaps = adapter.get_batch_quotes(keys)
                    now_utc = _utcnow()
                    for s in syms:
                        k = inst_map[s].provider_instrument_key if s in inst_map else None
                        if k and k in snaps:
                            snap = snaps[k]
                            # Consider fresh if timestamp is within 20 minutes and market open
                            age_sec = abs((now_utc - snap.as_of).total_seconds())
                            as_of_ist = snap.as_of.astimezone(IST)
                            in_market = (
                                default_calendar.is_trading_day(as_of_ist.date())
                                and time(9, 15) <= as_of_ist.time() <= time(15, 35)
                            )
                            if snap.last_price > 0 and age_sec <= 1200 and in_market:
                                live_quotes[s] = (round(float(snap.last_price), 2), snap.as_of)
                except Exception:
                    live_quotes = {}

    prices: dict[str, dict[str, Any]] = {}
    all_live = bool(syms)
    for s in syms:
        ov = (price_overrides or {}).get(s)
        if ov is not None:
            prices[s] = {
                "price": round(float(ov), 2),
                "price_source": "SIMULATED_PRICE_OVERRIDE",
                "as_of": _utcnow().isoformat(),
                "is_live": False,
            }
            all_live = False
        elif s in live_quotes:
            px, ts = live_quotes[s]
            prices[s] = {
                "price": px,
                "price_source": "UPSTOX_LIVE_QUOTE",
                "as_of": ts.isoformat(),
                "is_live": True,
            }
        elif s in eod_map:
            td, px = eod_map[s]
            prices[s] = {
                "price": px,
                "price_source": "EOD_CLOSE_FALLBACK",
                "as_of": td.isoformat(),
                "is_live": False,
            }
            all_live = False
        else:
            prices[s] = {
                "price": None,
                "price_source": "NO_PRICE_DATA",
                "as_of": None,
                "is_live": False,
            }
            all_live = False

    if syms and all_live:
        mon_status = "LIVE_INTRADAY_ACTIVE"
        mon_warning = None
    elif not syms:
        mon_status = "STOP_MONITORING_IMPAIRED" if not allow_live_quotes else "IDLE_NO_OPEN_HOLDINGS"
        mon_warning = (
            "Zero active open holdings; stop monitoring stands by (live intraday feed checked on active positions)."
            if allow_live_quotes
            else "Live intraday feed unavailable; stop-loss checks fall back to latest persisted EOD closes."
        )
    else:
        mon_status = "STOP_MONITORING_IMPAIRED"
        mon_warning = (
            "STOP_MONITORING_IMPAIRED: Live intraday quote feed is unavailable, outside NSE market hours, or running on EOD fallback. "
            "Verify real-time prices & protective stops directly in your broker terminal (NO live broker orders placed here)."
        )

    return {
        "prices": prices,
        "live_attempted": live_attempted,
        "stop_monitoring_status": mon_status,
        "monitoring_warning": mon_warning,
        "evaluated_at_utc": _utcnow().isoformat(),
    }


# =============================================================================
# Dedicated Near-Real-Time Stop-Loss Position Monitor (Part G — STRICTLY UN-CACHED)
# =============================================================================

_STOP_MONITOR_LOCK = threading.Lock()
_STOP_MONITOR_STATE: dict[str, Any] = {
    "worker_started_at_utc": _utcnow().isoformat(),
    "last_heartbeat_utc": None,
    "last_tick_timestamp_utc": None,
    "last_feed_status": "INITIALIZING",
    "consecutive_feed_failures": 0,
    "evaluations_completed": 0,
    "recovered_from_restart": True,
    "eod_cache_isolated": True,
}


def get_live_stop_monitor_snapshot(
    session: Session,
    *,
    allow_live_quotes: bool = True,
    price_overrides: dict[str, float] | None = None,
    persist_breach_alerts: bool = True,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Isolated near-real-time server-side stop-loss position monitor (Part G).

    STRICT INVARIANTS:
    - NEVER reads from or writes to the long-lived tab/EOD response cache (`X-Cache: BYPASS`, `no-store`).
    - Maintains dedicated monitoring heartbeat, last tick timestamp, and feed freshness metrics.
    - Reconstructs open holdings & deduplicated alert state directly from PostgreSQL on every worker restart.
    - Immediately persists deduplicated `STOP_BREACHED` alerts into `nse_swing_workspace_alerts` on breach.
    - Explicitly reports `STOP_MONITORING_IMPAIRED` whenever live intraday ticks are unavailable or stale.
    - ZERO live broker orders (tracking & alert-only).
    """
    now_utc = _utcnow()
    eff_date = as_of_date or default_calendar.get_latest_completed_trading_day()

    open_holdings = list(
        session.scalars(
            select(NseSwingPortfolioHolding)
            .where(
                NseSwingPortfolioHolding.status.in_(OPEN_HOLDING_STATUSES),
                NseSwingPortfolioHolding.remaining_qty > 0,
            )
            .order_by(desc(NseSwingPortfolioHolding.created_at))
        ).all()
    )
    open_symbols = [h.symbol for h in open_holdings]

    # Live quote fetch is strictly isolated from EOD cache
    px_res = resolve_monitored_prices(
        session,
        open_symbols,
        allow_live_quotes=allow_live_quotes,
        price_overrides=price_overrides,
    )

    latest_live_tick: datetime | None = None
    live_symbol_count = 0
    for pinfo in (px_res.get("prices") or {}).values():
        if pinfo.get("is_live") and pinfo.get("as_of"):
            live_symbol_count += 1
            try:
                dt = datetime.fromisoformat(str(pinfo["as_of"]).replace("Z", "+00:00"))
                if latest_live_tick is None or dt > latest_live_tick:
                    latest_live_tick = dt
            except Exception:
                pass

    mon_status = px_res["stop_monitoring_status"]
    feed_healthy = mon_status == "LIVE_INTRADAY_ACTIVE"
    feed_freshness_seconds = (
        round(max(0.0, (now_utc - latest_live_tick).total_seconds()), 1)
        if latest_live_tick is not None
        else None
    )

    breaches: list[dict[str, Any]] = []
    approaching: list[dict[str, Any]] = []
    monitored_positions: list[dict[str, Any]] = []
    created_alerts = 0
    deduped_alerts = 0

    for h in open_holdings:
        pinfo = (px_res.get("prices") or {}).get(h.symbol) or {}
        px = pinfo.get("price")
        src = str(pinfo.get("price_source") or "NO_PRICE_DATA")
        dist_stop_pct = (
            round(((px - h.structural_stop) / px) * 100.0, 2)
            if (px is not None and px > 0)
            else None
        )
        stop_state = "OK"
        if px is not None and px <= h.structural_stop:
            stop_state = "STOP_BREACHED"
        elif dist_stop_pct is not None and dist_stop_pct <= 0.75:
            stop_state = "STOP_APPROACHING"

        pos_row = {
            "holding_id": h.id,
            "symbol": h.symbol,
            "holding_type": h.holding_type,
            "remaining_qty": h.remaining_qty,
            "entry_price": h.entry_price,
            "structural_stop": h.structural_stop,
            "current_price": px,
            "price_source": src,
            "price_is_live": bool(pinfo.get("is_live")),
            "price_as_of": pinfo.get("as_of"),
            "distance_to_stop_pct": dist_stop_pct,
            "stop_state": stop_state,
        }
        monitored_positions.append(pos_row)

        if stop_state == "STOP_BREACHED":
            breaches.append(pos_row)
            if persist_breach_alerts:
                _, created = _upsert_alert(
                    session,
                    dedupe_key=f"STOP_BREACHED:HOLDING:{h.id}:{eff_date.isoformat()}",
                    target_type="HOLDING",
                    target_id=h.id,
                    symbol=h.symbol,
                    alert_type="STOP_BREACHED",
                    severity="URGENT",
                    title=f"URGENT STOP BREACHED: {h.symbol}",
                    message=(
                        f"{h.symbol} ({h.holding_type}) monitored price ₹{px:.2f} breached structural stop "
                        f"₹{h.structural_stop:.2f} via {src}. Review exit immediately in broker/paper journal "
                        f"(NO live broker order placed)."
                    ),
                    reference_price=px,
                    trigger_level=h.structural_stop,
                    feed_source=src,
                )
                if created:
                    created_alerts += 1
                else:
                    deduped_alerts += 1
        elif stop_state == "STOP_APPROACHING":
            approaching.append(pos_row)

    if persist_breach_alerts and created_alerts > 0:
        session.commit()

    # Update server-side monitor heartbeat & outage counters
    with _STOP_MONITOR_LOCK:
        _STOP_MONITOR_STATE["last_heartbeat_utc"] = now_utc.isoformat()
        if latest_live_tick is not None:
            _STOP_MONITOR_STATE["last_tick_timestamp_utc"] = latest_live_tick.isoformat()
        _STOP_MONITOR_STATE["last_feed_status"] = mon_status
        _STOP_MONITOR_STATE["evaluations_completed"] += 1
        if open_symbols and not feed_healthy:
            _STOP_MONITOR_STATE["consecutive_feed_failures"] += 1
        elif feed_healthy:
            _STOP_MONITOR_STATE["consecutive_feed_failures"] = 0
        hb_snap = dict(_STOP_MONITOR_STATE)

    active_stop_alerts = list_workspace_alerts(session, status="ACTIVE")

    return {
        "execution_mode": "PAPER_AND_MANUAL_TRACKING_ONLY_NO_LIVE_ORDERS",
        "live_order_execution_enabled": False,
        "cache_policy": "BYPASS_NO_STORE",
        "eod_cache_isolated": True,
        "separate_live_quote_path": True,
        "stop_monitoring_status": mon_status,
        "monitoring_impaired": mon_status == "STOP_MONITORING_IMPAIRED",
        "monitoring_warning": px_res["monitoring_warning"],
        "feed_healthy": feed_healthy,
        "live_quotes_received": live_symbol_count,
        "open_holdings_monitored": len(open_holdings),
        "last_tick_timestamp": hb_snap["last_tick_timestamp_utc"],
        "monitoring_heartbeat_utc": hb_snap["last_heartbeat_utc"],
        "worker_started_at_utc": hb_snap["worker_started_at_utc"],
        "worker_restart_recovery": "POSTGRES_PERSISTENT_STATE",
        "feed_freshness_seconds": feed_freshness_seconds,
        "consecutive_feed_failures": hb_snap["consecutive_feed_failures"],
        "evaluations_completed": hb_snap["evaluations_completed"],
        "breached_count": len(breaches),
        "approaching_count": len(approaching),
        "new_breach_alerts_persisted": created_alerts,
        "deduplicated_breach_alerts": deduped_alerts,
        "breaches": breaches,
        "approaching": approaching,
        "positions": monitored_positions,
        "active_urgent_alerts": active_stop_alerts["urgent_active_count"],
        "evaluated_at_utc": now_utc.isoformat(),
    }


# =============================================================================
# 1. Watchlist Management
# =============================================================================


def _serialize_watchlist_item(item: NseSwingWatchlistItem, price_info: dict[str, Any] | None = None) -> dict[str, Any]:
    cur_px = (price_info or {}).get("price")
    trig = item.intended_entry_trigger
    inv = item.invalidation_level
    dist_trig_pct = round(((trig - cur_px) / cur_px) * 100.0, 2) if (cur_px and trig and cur_px > 0) else None
    dist_inv_pct = round(((cur_px - inv) / cur_px) * 100.0, 2) if (cur_px and inv and cur_px > 0) else None
    return {
        "id": item.id,
        "instrument_id": item.instrument_id,
        "symbol": item.symbol,
        "company_name": item.company_name,
        "isin": item.isin,
        "index_memberships": json.loads(item.index_memberships_json or "[]"),
        "scan_run_id": item.scan_run_id,
        "research_run_id": item.research_run_id,
        "score": round(float(item.score or 0.0), 2),
        "detected_strategies": json.loads(item.detected_strategies_json or "[]"),
        "breakout_type": item.breakout_type,
        "breakout_level": item.breakout_level,
        "intended_entry_trigger": trig,
        "invalidation_level": inv,
        "current_price": cur_px,
        "price_source": (price_info or {}).get("price_source"),
        "distance_to_trigger_pct": dist_trig_pct,
        "distance_to_invalidation_pct": dist_inv_pct,
        "relevant_news_summary": item.relevant_news_summary,
        "user_notes": item.user_notes,
        "priority": item.priority,
        "alert_conditions": json.loads(item.alert_conditions_json or "{}"),
        "status": item.status,
        "added_at": item.added_at.isoformat(),
        "expires_at": item.expires_at.isoformat() if item.expires_at else None,
        "updated_at": item.updated_at.isoformat(),
    }


def add_to_watchlist(session: Session, payload: dict[str, Any]) -> dict[str, Any]:
    sym = str(payload.get("symbol") or "").strip().upper()
    if not sym:
        raise ValueError("symbol is required")
    priority = str(payload.get("priority") or "MEDIUM").upper()
    if priority not in ALLOWED_PRIORITIES:
        raise ValueError(f"Invalid priority {priority}")
    status = str(payload.get("status") or "WATCHING").upper()
    if status not in ALLOWED_WATCHLIST_STATUSES:
        raise ValueError(f"Invalid watchlist status {status}")

    scan_run_id = payload.get("scan_run_id")
    res = _latest_stock_result(session, sym, scan_run_id)
    run = _latest_scan_run(session, res.run_id if res else scan_run_id)
    instr = session.scalar(select(NseSwingInstrument).where(NseSwingInstrument.trading_symbol == sym))

    insight: dict[str, Any] = {}
    if res:
        try:
            insight = json.loads(res.insight_report_json or "{}")
        except Exception:
            insight = {}

    bk = insight.get("setup_and_breakout") or {}
    pat = insight.get("pattern_recognition") or {}
    news_i = insight.get("news_and_corporate_intelligence") or {}
    ma = (insight.get("price_and_momentum") or {}).get("moving_averages") or {}

    bk_level = payload.get("breakout_level")
    if bk_level is None:
        bk_level = bk.get("active_breakout_ref") or res.last_close if res else None
    trigger_px = payload.get("intended_entry_trigger")
    if trigger_px is None and bk_level:
        trigger_px = round(float(bk_level) * 1.001, 2)
    inv_px = payload.get("invalidation_level")
    if inv_px is None:
        inv_px = ma.get("ema_20") or (round(float(bk_level) * 0.985, 2) if bk_level else None)

    strategies = payload.get("detected_strategies")
    if strategies is None:
        strategies = [
            m["method_name"]
            for m in ((insight.get("twelve_method_matrix") or {}).get("methods") or [])
            if m.get("policy_status") == "ACTIVE" and m.get("signal_direction") == "BULLISH"
        ]
        if pat.get("primary_pattern"):
            strategies.insert(0, str(pat["primary_pattern"]))

    news_sum = payload.get("relevant_news_summary")
    if news_sum is None:
        news_sum = str(news_i.get("honesty_disclosure") or "Official exchange disclosures tracked; BSE_CORPORATE_FILINGS NOT_CONFIGURED.")

    base_d = run.trade_date if run else default_calendar.get_latest_completed_trading_day()
    expires_at = payload.get("expires_at")
    if isinstance(expires_at, str) and expires_at:
        expires_at = date.fromisoformat(expires_at[:10])
    elif expires_at is None:
        expires_at = default_calendar.add_trading_sessions(base_d, 5)

    item = NseSwingWatchlistItem(
        instrument_id=(res.instrument_id if res else (instr.id if instr else None)),
        symbol=sym,
        company_name=str(payload.get("company_name") or (res.company_name if res else (instr.company_name if instr else sym))),
        isin=instr.isin if instr else None,
        index_memberships_json=res.index_memberships_json if res else "[]",
        scan_run_id=(res.run_id if res else (run.id if run else "MANUAL")),
        research_run_id=payload.get("research_run_id"),
        score=float(payload.get("score") if payload.get("score") is not None else (res.score if res else 0.0)),
        detected_strategies_json=json.dumps(strategies),
        breakout_type=payload.get("breakout_type") or (res.breakout_type if res else pat.get("primary_pattern")),
        breakout_level=float(bk_level) if bk_level is not None else None,
        intended_entry_trigger=float(trigger_px) if trigger_px is not None else None,
        invalidation_level=float(inv_px) if inv_px is not None else None,
        relevant_news_summary=news_sum,
        user_notes=str(payload.get("user_notes") or ""),
        priority=priority,
        alert_conditions_json=json.dumps(payload.get("alert_conditions") or {"trigger_alert": True, "invalidation_alert": True}),
        status=status,
        expires_at=expires_at,
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    px_res = resolve_monitored_prices(session, [sym], allow_live_quotes=False)
    return _serialize_watchlist_item(item, px_res["prices"].get(sym))


def list_watchlist(
    session: Session,
    *,
    status: str | None = None,
    priority: str | None = None,
    search: str | None = None,
    allow_live_quotes: bool = False,
) -> dict[str, Any]:
    q = select(NseSwingWatchlistItem).order_by(desc(NseSwingWatchlistItem.added_at))
    if status:
        q = q.where(NseSwingWatchlistItem.status == status.strip().upper())
    if priority:
        q = q.where(NseSwingWatchlistItem.priority == priority.strip().upper())
    rows = list(session.scalars(q).all())
    if search:
        s_u = search.strip().upper()
        rows = [r for r in rows if s_u in r.symbol.upper() or s_u in r.company_name.upper()]
    px_res = resolve_monitored_prices(session, [r.symbol for r in rows], allow_live_quotes=allow_live_quotes)
    items = [_serialize_watchlist_item(r, px_res["prices"].get(r.symbol)) for r in rows]
    return {
        "total": len(items),
        "stop_monitoring_status": px_res["stop_monitoring_status"],
        "items": items,
    }


def update_watchlist_item(session: Session, item_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    item = session.get(NseSwingWatchlistItem, item_id)
    if item is None:
        raise ValueError(f"Watchlist item {item_id} not found")
    if "status" in payload and payload["status"] is not None:
        st = str(payload["status"]).upper()
        if st not in ALLOWED_WATCHLIST_STATUSES:
            raise ValueError(f"Invalid status {st}")
        item.status = st
    if "priority" in payload and payload["priority"] is not None:
        pr = str(payload["priority"]).upper()
        if pr not in ALLOWED_PRIORITIES:
            raise ValueError(f"Invalid priority {pr}")
        item.priority = pr
    if "user_notes" in payload and payload["user_notes"] is not None:
        item.user_notes = str(payload["user_notes"])
    if "intended_entry_trigger" in payload and payload["intended_entry_trigger"] is not None:
        item.intended_entry_trigger = float(payload["intended_entry_trigger"])
    if "invalidation_level" in payload and payload["invalidation_level"] is not None:
        item.invalidation_level = float(payload["invalidation_level"])
    session.commit()
    session.refresh(item)
    px_res = resolve_monitored_prices(session, [item.symbol], allow_live_quotes=False)
    return _serialize_watchlist_item(item, px_res["prices"].get(item.symbol))


def delete_watchlist_item(session: Session, item_id: str) -> dict[str, Any]:
    item = session.get(NseSwingWatchlistItem, item_id)
    if item is None:
        raise ValueError(f"Watchlist item {item_id} not found")
    sym = item.symbol
    session.delete(item)
    session.commit()
    return {"deleted": True, "id": item_id, "symbol": sym}


# =============================================================================
# 2. Portfolio Holdings, Statutory Costs, Risk Guards & 5-Session Counter
# =============================================================================


def _compute_buy_charges(qty: int, price: float, trade_date: date, broker: str = "UPSTOX") -> float:
    cm = DeliveryCostModel(broker_name=broker, default_slippage_pct=0.0)
    leg = cm.calculate_delivery_cost(qty, price, is_exit=False, trade_date=trade_date)
    return round(float(leg.total_cost), 2)


def _compute_sell_charges(qty: int, entry_price: float, exit_price: float, trade_date: date, broker: str = "UPSTOX") -> float:
    cm = DeliveryCostModel(broker_name=broker, default_slippage_pct=0.0)
    leg = cm.calculate_delivery_cost(qty, entry_price, exit_price=exit_price, is_exit=True, trade_date=trade_date)
    return round(float(leg.total_cost), 2)


def compute_nse_holding_sessions(entry_date: date, as_of_date: date) -> tuple[int, int]:
    """Compute exact NSE trading sessions held & remaining out of the 5-session hard cap."""
    if as_of_date <= entry_date:
        held = 1 if default_calendar.is_trading_day(entry_date) else 0
    else:
        held = len(default_calendar.get_trading_days(entry_date, as_of_date))
    held = max(1, held)
    remaining = max(0, 5 - held)
    return held, remaining


def create_portfolio_holding(session: Session, payload: dict[str, Any]) -> dict[str, Any]:
    sym = str(payload.get("symbol") or "").strip().upper()
    if not sym:
        raise ValueError("symbol is required")
    h_type = str(payload.get("holding_type") or "MANUALLY_RECORDED_EXTERNAL_HOLDING").upper()
    if h_type not in ALLOWED_HOLDING_TYPES:
        raise ValueError(f"holding_type must be one of {sorted(ALLOWED_HOLDING_TYPES)}")

    entry_price = float(payload["entry_price"])
    initial_qty = int(payload["initial_qty"])
    structural_stop = float(payload["structural_stop"])
    target_1 = float(payload["target_1"])
    target_2 = float(payload["target_2"])
    if entry_price <= 0 or initial_qty <= 0 or structural_stop <= 0:
        raise ValueError("entry_price, initial_qty, and structural_stop must be > 0")
    if structural_stop >= entry_price:
        raise ValueError("structural_stop must be strictly below entry_price for long-only swing holdings")
    if target_1 <= entry_price or target_2 < target_1:
        raise ValueError("target_1 must exceed entry_price and target_2 >= target_1")

    ed_raw = payload.get("entry_date")
    entry_date = date.fromisoformat(ed_raw[:10]) if isinstance(ed_raw, str) and ed_raw else (
        ed_raw if isinstance(ed_raw, date) else default_calendar.get_latest_completed_trading_day()
    )
    # Entry session = Session 1, so max Session 5 = +4 NSE trading sessions
    max_hold_date = default_calendar.add_trading_sessions(entry_date, 4)

    res = _latest_stock_result(session, sym, payload.get("scan_run_id"))
    instr = session.scalar(select(NseSwingInstrument).where(NseSwingInstrument.trading_symbol == sym))

    entry_charges = payload.get("entry_charges_inr")
    if entry_charges is None:
        entry_charges = _compute_buy_charges(initial_qty, entry_price, entry_date)
    else:
        entry_charges = round(float(entry_charges), 2)

    planned_risk = round((entry_price - structural_stop) * initial_qty + entry_charges, 2)

    holding = NseSwingPortfolioHolding(
        holding_type=h_type,
        paper_trade_id=payload.get("paper_trade_id"),
        instrument_id=(res.instrument_id if res else (instr.id if instr else None)),
        symbol=sym,
        company_name=str(payload.get("company_name") or (res.company_name if res else (instr.company_name if instr else sym))),
        isin=instr.isin if instr else None,
        index_memberships_json=res.index_memberships_json if res else "[]",
        sector_benchmark=payload.get("sector_benchmark") or (res.primary_benchmark_id if res else None),
        scan_run_id=(res.run_id if res else payload.get("scan_run_id")),
        research_run_id=payload.get("research_run_id"),
        strategy_thesis=str(payload.get("strategy_thesis") or (res.decision_summary if res else "Long-only 5-session NSE breakout swing")),
        breakout_type=payload.get("breakout_type") or (res.breakout_type if res else None),
        breakout_level=float(payload["breakout_level"]) if payload.get("breakout_level") is not None else None,
        entry_date=entry_date,
        entry_price=round(entry_price, 4),
        initial_qty=initial_qty,
        remaining_qty=initial_qty,
        entry_charges_inr=entry_charges,
        exit_charges_inr=0.0,
        structural_stop=round(structural_stop, 4),
        original_structural_stop=round(structural_stop, 4),
        target_1=round(target_1, 4),
        target_2=round(target_2, 4),
        max_hold_date=max_hold_date,
        planned_risk_inr=planned_risk,
        status="OPEN",
        thesis_invalidated=False,
        notes=str(payload.get("notes") or ""),
    )
    session.add(holding)
    session.flush()
    session.add(
        NseSwingPortfolioEvent(
            holding_id=holding.id,
            event_type="OPEN",
            event_date=entry_date,
            qty=initial_qty,
            price=round(entry_price, 4),
            charges_inr=entry_charges,
            realized_pnl_inr=0.0,
            reason=f"Recorded {h_type} ({initial_qty} sh @ ₹{entry_price:.2f})",
            metadata_json=json.dumps({"tracking_only": h_type == "MANUALLY_RECORDED_EXTERNAL_HOLDING"}),
        )
    )
    session.commit()
    session.refresh(holding)
    return get_portfolio_intelligence(session, allow_live_quotes=False, symbol_filter=sym, holding_id_filter=holding.id)["items"][0]


def promote_watchlist_to_portfolio(session: Session, item_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    item = session.get(NseSwingWatchlistItem, item_id)
    if item is None:
        raise ValueError(f"Watchlist item {item_id} not found")
    merged = {
        "symbol": item.symbol,
        "company_name": item.company_name,
        "scan_run_id": item.scan_run_id,
        "research_run_id": item.research_run_id,
        "breakout_type": item.breakout_type,
        "breakout_level": item.breakout_level,
        **payload,
    }
    holding_intel = create_portfolio_holding(session, merged)
    item.status = "PROMOTED_TO_PORTFOLIO"
    session.commit()
    return {"watchlist_item_id": item.id, "holding": holding_intel}


def record_partial_exit(session: Session, holding_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    holding = session.get(NseSwingPortfolioHolding, holding_id)
    if holding is None:
        raise ValueError(f"Holding {holding_id} not found")
    if holding.status not in OPEN_HOLDING_STATUSES or holding.remaining_qty <= 0:
        raise ValueError(f"Holding {holding_id} is already closed")

    exit_qty = int(payload["exit_qty"])
    exit_price = float(payload["exit_price"])
    if exit_qty <= 0 or exit_qty > holding.remaining_qty:
        raise ValueError(f"exit_qty must be between 1 and remaining_qty ({holding.remaining_qty})")
    if exit_price <= 0:
        raise ValueError("exit_price must be > 0")

    ed_raw = payload.get("exit_date")
    exit_date = date.fromisoformat(ed_raw[:10]) if isinstance(ed_raw, str) and ed_raw else (
        ed_raw if isinstance(ed_raw, date) else default_calendar.get_latest_completed_trading_day()
    )
    exit_charges = payload.get("exit_charges_inr")
    if exit_charges is None:
        exit_charges = _compute_sell_charges(exit_qty, holding.entry_price, exit_price, exit_date)
    else:
        exit_charges = round(float(exit_charges), 2)

    prop_entry_charges = round(holding.entry_charges_inr * (exit_qty / max(1, holding.initial_qty)), 2)
    gross_pnl = round((exit_price - holding.entry_price) * exit_qty, 2)
    net_pnl = round(gross_pnl - exit_charges - prop_entry_charges, 2)

    holding.remaining_qty -= exit_qty
    holding.exit_charges_inr = round(holding.exit_charges_inr + exit_charges, 2)
    holding.realized_gross_pnl = round(holding.realized_gross_pnl + gross_pnl, 2)
    holding.realized_net_pnl = round(holding.realized_net_pnl + net_pnl, 2)

    reason = str(payload.get("reason") or "MANUAL_EXIT")
    if holding.remaining_qty > 0:
        holding.status = "PARTIALLY_CLOSED"
        ev_type = "PARTIAL_EXIT"
    else:
        ev_type = "FULL_EXIT"
        r_up = reason.upper()
        if "STOP" in r_up:
            holding.status = "STOPPED_OUT"
        elif "TIME" in r_up:
            holding.status = "TIME_EXITED"
        else:
            holding.status = "CLOSED"

    session.add(
        NseSwingPortfolioEvent(
            holding_id=holding.id,
            event_type=ev_type,
            event_date=exit_date,
            qty=exit_qty,
            price=round(exit_price, 4),
            charges_inr=exit_charges,
            realized_pnl_inr=net_pnl,
            reason=reason,
            metadata_json=json.dumps({"gross_pnl": gross_pnl, "prop_entry_charges": prop_entry_charges}),
        )
    )
    session.commit()
    return get_portfolio_intelligence(session, allow_live_quotes=False, holding_id_filter=holding.id)["items"][0]


def add_to_holding(session: Session, holding_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Scale into an intact winning position; HARD-BLOCKS averaging down into a losing or invalidated thesis."""
    holding = session.get(NseSwingPortfolioHolding, holding_id)
    if holding is None:
        raise ValueError(f"Holding {holding_id} not found")
    if holding.status not in OPEN_HOLDING_STATUSES:
        raise ValueError(f"Cannot add to closed holding ({holding.status})")
    if holding.thesis_invalidated:
        raise ValueError("AVERAGING_DOWN_BLOCKED: Position thesis is invalidated — scaling/averaging down is strictly forbidden.")

    add_qty = int(payload["add_qty"])
    add_price = float(payload["add_price"])
    if add_qty <= 0 or add_price <= 0:
        raise ValueError("add_qty and add_price must be > 0")
    if add_price < holding.entry_price:
        raise ValueError(
            f"AVERAGING_DOWN_BLOCKED: Add price ₹{add_price:.2f} is below existing entry ₹{holding.entry_price:.2f}. "
            "Averaging down into a losing swing position is strictly forbidden."
        )
    if add_price <= holding.structural_stop:
        raise ValueError(
            f"AVERAGING_DOWN_BLOCKED: Add price ₹{add_price:.2f} is at/below structural stop ₹{holding.structural_stop:.2f}."
        )

    ad_raw = payload.get("add_date")
    add_date = date.fromisoformat(ad_raw[:10]) if isinstance(ad_raw, str) and ad_raw else (
        ad_raw if isinstance(ad_raw, date) else default_calendar.get_latest_completed_trading_day()
    )
    add_charges = payload.get("charges_inr")
    if add_charges is None:
        add_charges = _compute_buy_charges(add_qty, add_price, add_date)
    else:
        add_charges = round(float(add_charges), 2)

    old_val = holding.remaining_qty * holding.entry_price
    new_val = add_qty * add_price
    tot_qty = holding.remaining_qty + add_qty
    holding.entry_price = round((old_val + new_val) / tot_qty, 4)
    holding.initial_qty += add_qty
    holding.remaining_qty = tot_qty
    holding.entry_charges_inr = round(holding.entry_charges_inr + add_charges, 2)
    holding.planned_risk_inr = round((holding.entry_price - holding.structural_stop) * tot_qty + holding.entry_charges_inr, 2)

    session.add(
        NseSwingPortfolioEvent(
            holding_id=holding.id,
            event_type="ADD",
            event_date=add_date,
            qty=add_qty,
            price=round(add_price, 4),
            charges_inr=add_charges,
            realized_pnl_inr=0.0,
            reason=str(payload.get("reason") or f"Added +{add_qty} sh @ ₹{add_price:.2f} (thesis intact)"),
        )
    )
    session.commit()
    return get_portfolio_intelligence(session, allow_live_quotes=False, holding_id_filter=holding.id)["items"][0]


def update_holding_stop(session: Session, holding_id: str, new_stop: float, reason: str = "") -> dict[str, Any]:
    """Trail structural stop upward ONLY; HARD-BLOCKS widening below original/current stop."""
    holding = session.get(NseSwingPortfolioHolding, holding_id)
    if holding is None:
        raise ValueError(f"Holding {holding_id} not found")
    ns = round(float(new_stop), 4)
    if ns < holding.original_structural_stop:
        raise ValueError(
            f"STOP_WIDENING_BLOCKED: New stop ₹{ns:.2f} is below original structural stop ₹{holding.original_structural_stop:.2f}. "
            "Widening stops is strictly forbidden."
        )
    if ns < holding.structural_stop:
        raise ValueError(
            f"STOP_WIDENING_BLOCKED: New stop ₹{ns:.2f} is below current trailed stop ₹{holding.structural_stop:.2f}. "
            "Stops may only hold steady or trail upward."
        )
    prev = holding.structural_stop
    holding.structural_stop = ns
    session.add(
        NseSwingPortfolioEvent(
            holding_id=holding.id,
            event_type="STOP_UPDATE",
            event_date=default_calendar.get_latest_completed_trading_day(),
            qty=holding.remaining_qty,
            price=ns,
            charges_inr=0.0,
            realized_pnl_inr=0.0,
            reason=reason or f"Trailed stop from ₹{prev:.2f} to ₹{ns:.2f}",
        )
    )
    session.commit()
    return get_portfolio_intelligence(session, allow_live_quotes=False, holding_id_filter=holding.id)["items"][0]


def delete_portfolio_holding(session: Session, holding_id: str) -> dict[str, Any]:
    holding = session.get(NseSwingPortfolioHolding, holding_id)
    if holding is None:
        raise ValueError(f"Holding {holding_id} not found")
    sym = holding.symbol
    session.delete(holding)
    session.commit()
    return {"deleted": True, "id": holding_id, "symbol": sym}


# =============================================================================
# 3. Daily Portfolio Intelligence (All 11 Mandatory Statuses)
# =============================================================================


def _evaluate_holding_status(
    holding: NseSwingPortfolioHolding,
    current_price: float | None,
    price_as_of: str | None,
    as_of_date: date,
    latest_scan_res: NseSwingStockResult | None,
    has_upcoming_event: bool,
    has_negative_disclosure: bool,
) -> tuple[str, list[str], str]:
    sessions_held, sessions_rem = compute_nse_holding_sessions(holding.entry_date, as_of_date)
    if holding.status not in OPEN_HOLDING_STATUSES or holding.remaining_qty <= 0:
        return holding.status, [], f"Position {holding.status}."

    # Stale data check (>3 NSE sessions behind)
    if current_price is None:
        return "DATA_STALE", ["No market price data resolved for this security."], "Refresh Phase 1 bars immediately."
    if price_as_of and len(price_as_of) == 10:
        try:
            px_d = date.fromisoformat(price_as_of)
            gap_sess = len(default_calendar.get_trading_days(px_d, as_of_date))
            if gap_sess > 3:
                return "DATA_STALE", [f"Latest bar date {price_as_of} is >2 sessions behind {as_of_date.isoformat()}."], "Ingest latest EOD bars before deciding."
        except Exception:
            pass

    if current_price <= holding.structural_stop:
        return (
            "STOP_BREACHED",
            [f"Current price ₹{current_price:.2f} breached structural stop ₹{holding.structural_stop:.2f}."],
            "Review exit IMMEDIATELY — thesis risk limit hit (external broker action if live holding).",
        )

    if sessions_held >= 5 or as_of_date >= holding.max_hold_date:
        return (
            "TIME_EXIT_DUE",
            [f"Session {sessions_held}/5 reached (max hold date {holding.max_hold_date.isoformat()})."],
            "MANDATORY 5-SESSION EXIT DUE: close remaining shares before session close (no rollovers into loser).",
        )

    bk_failed = False
    if latest_scan_res:
        try:
            ins = json.loads(latest_scan_res.insight_report_json or "{}")
            bk_failed = bool((ins.get("setup_and_breakout") or {}).get("failed_breakout_detected"))
        except Exception:
            bk_failed = False

    if holding.thesis_invalidated or bk_failed or (holding.breakout_level and current_price < holding.breakout_level * 0.992):
        return (
            "THESIS_INVALIDATED",
            ["Failed breakout invalidation detected or close fell >0.8% below breakout reference."],
            "Do NOT average down. Exit on discipline or tighten stop immediately.",
        )

    if has_negative_disclosure or has_upcoming_event:
        return (
            "NEWS_EVENT_RISK",
            ["Material upcoming corporate calendar event or negative disclosure detected in hold window."],
            "Inspect News & Catalysts before market open; consider trimming risk ahead of announcement.",
        )

    if current_price >= holding.target_2 or current_price >= holding.target_1:
        hit_lbl = "Target 2 (2.0R)" if current_price >= holding.target_2 else "Target 1 (1.5R)"
        return (
            "TARGET_REACHED",
            [f"{hit_lbl} reached (₹{current_price:.2f})."],
            "Take partial/full profit and trail stop to breakeven or higher on remaining shares.",
        )

    dist_stop_pct = ((current_price - holding.structural_stop) / current_price) * 100.0
    if 0 < dist_stop_pct <= 0.75:
        return (
            "STOP_APPROACHING",
            [f"Price ₹{current_price:.2f} is within {dist_stop_pct:.2f}% of structural stop ₹{holding.structural_stop:.2f}."],
            "Prepare exit order; DO NOT widen structural stop.",
        )

    dist_t1_pct = ((holding.target_1 - current_price) / current_price) * 100.0
    if 0 < dist_t1_pct <= 1.0:
        return (
            "TARGET_APPROACHING",
            [f"Within {dist_t1_pct:.2f}% of Target 1 ₹{holding.target_1:.2f}."],
            "Prepare limit profit-taking / stop trail once T1 hits.",
        )

    if holding.breakout_level and current_price <= holding.breakout_level * 1.005:
        return (
            "MONITOR_BREAKOUT",
            [f"Price ₹{current_price:.2f} hovering near breakout reference ₹{holding.breakout_level:.2f}."],
            "Watch daily close above breakout level; exit if close rejects cleanly back inside range.",
        )

    if latest_scan_res and (latest_scan_res.return_1d_pct or 0) < 0 and (latest_scan_res.volume_ratio_20d or 0) >= 1.5:
        return (
            "MONITOR_VOLUME",
            [f"High-volume red session ({latest_scan_res.return_1d_pct:+.2f}% on {latest_scan_res.volume_ratio_20d:.2f}x volume)."],
            "Watch closely for supply absorption vs distribution failure.",
        )

    sess_guidance = (
        "Session 1: verify ORB/VWAP hold above breakout."
        if sessions_held == 1 else (
            f"Session {sessions_held}/5: hold while stop & breakout hold; {sessions_rem} session(s) left."
            if sessions_held < 4 else
            "Session 4/5: tighten trailing stop if in profit; prepare mandatory Session 5 exit."
        )
    )
    return "HOLD_SETUP_INTACT", ["Price, trend, and structural stop remain intact."], sess_guidance


def get_portfolio_intelligence(
    session: Session,
    *,
    allow_live_quotes: bool = False,
    price_overrides: dict[str, float] | None = None,
    symbol_filter: str | None = None,
    holding_id_filter: str | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    q = select(NseSwingPortfolioHolding).order_by(desc(NseSwingPortfolioHolding.created_at))
    if symbol_filter:
        q = q.where(NseSwingPortfolioHolding.symbol == symbol_filter.strip().upper())
    if holding_id_filter:
        q = q.where(NseSwingPortfolioHolding.id == holding_id_filter)
    holdings = list(session.scalars(q).all())

    events_by_hid: dict[str, list[dict[str, Any]]] = {}
    if holdings:
        hids = [h.id for h in holdings]
        for ev in session.scalars(
            select(NseSwingPortfolioEvent)
            .where(NseSwingPortfolioEvent.holding_id.in_(hids))
            .order_by(desc(NseSwingPortfolioEvent.event_time))
        ).all():
            events_by_hid.setdefault(ev.holding_id, []).append({
                "id": ev.id,
                "event_type": ev.event_type,
                "event_date": ev.event_date.isoformat(),
                "qty": ev.qty,
                "price": ev.price,
                "charges_inr": ev.charges_inr,
                "realized_pnl_inr": ev.realized_pnl_inr,
                "reason": ev.reason,
            })

    syms = list({h.symbol for h in holdings})
    px_res = resolve_monitored_prices(session, syms, allow_live_quotes=allow_live_quotes, price_overrides=price_overrides)
    eff_date = as_of_date or default_calendar.get_latest_completed_trading_day()

    latest_run = _latest_scan_run(session)
    scan_res_map: dict[str, NseSwingStockResult] = {}
    if latest_run and syms:
        for r in session.scalars(
            select(NseSwingStockResult).where(
                NseSwingStockResult.run_id == latest_run.id,
                NseSwingStockResult.symbol.in_(syms),
            )
        ).all():
            scan_res_map[r.symbol] = r

    # Check upcoming calendar or negative Phase 4 disclosures per symbol
    upcoming_cal_syms: set[str] = set()
    neg_disc_syms: set[str] = set()
    if syms:
        try:
            for c in session.scalars(
                select(ResearchCorporateCalendar).where(
                    ResearchCorporateCalendar.symbol.in_(syms),
                    ResearchCorporateCalendar.scheduled_date >= eff_date,
                    ResearchCorporateCalendar.scheduled_date <= default_calendar.add_trading_sessions(eff_date, 5),
                    ResearchCorporateCalendar.calendar_status == "SCHEDULED",
                )
            ).all():
                upcoming_cal_syms.add(c.symbol)
        except Exception:
            pass
        try:
            for ec in session.scalars(
                select(ResearchEventCluster).where(
                    ResearchEventCluster.symbol.in_(syms),
                    ResearchEventCluster.direction == "NEGATIVE",
                    ResearchEventCluster.materiality.in_(["HIGH", "CRITICAL"]),
                )
            ).all():
                neg_disc_syms.add(ec.symbol)
        except Exception:
            pass

    items: list[dict[str, Any]] = []
    tot_open_exposure = 0.0
    tot_open_risk = 0.0
    tot_unrl_net = 0.0
    tot_real_net = 0.0

    for h in holdings:
        pinfo = px_res["prices"].get(h.symbol) or {}
        cur_px = pinfo.get("price")
        is_open = h.status in OPEN_HOLDING_STATUSES and h.remaining_qty > 0
        sessions_held, sessions_rem = compute_nse_holding_sessions(h.entry_date, eff_date)

        if cur_px is not None and is_open:
            unrl_gross = round((cur_px - h.entry_price) * h.remaining_qty, 2)
            est_exit_chg = _compute_sell_charges(h.remaining_qty, h.entry_price, cur_px, eff_date)
            rem_entry_chg = round(h.entry_charges_inr * (h.remaining_qty / max(1, h.initial_qty)), 2)
            unrl_net = round(unrl_gross - est_exit_chg - rem_entry_chg, 2)
            unrl_pct = round(((cur_px - h.entry_price) / h.entry_price) * 100.0, 2)
            risk_per_sh = max(0.01, h.entry_price - h.structural_stop)
            r_mult = round((cur_px - h.entry_price) / risk_per_sh, 2)
            dist_stop_pct = round(((cur_px - h.structural_stop) / cur_px) * 100.0, 2)
            dist_t1_pct = round(((h.target_1 - cur_px) / cur_px) * 100.0, 2)
            dist_t2_pct = round(((h.target_2 - cur_px) / cur_px) * 100.0, 2)
            cur_val = round(cur_px * h.remaining_qty, 2)
            cur_risk = round(max(0.0, cur_px - h.structural_stop) * h.remaining_qty, 2)
            tot_open_exposure += cur_val
            tot_open_risk += cur_risk
            tot_unrl_net += unrl_net
        else:
            unrl_gross = unrl_net = unrl_pct = r_mult = dist_stop_pct = dist_t1_pct = dist_t2_pct = est_exit_chg = 0.0

        tot_real_net += h.realized_net_pnl
        sres = scan_res_map.get(h.symbol)
        intel_status, status_reasons, guidance = _evaluate_holding_status(
            h, cur_px, pinfo.get("as_of"), eff_date, sres,
            h.symbol in upcoming_cal_syms, h.symbol in neg_disc_syms,
        )

        items.append({
            "id": h.id,
            "holding_type": h.holding_type,
            "tracking_only": h.holding_type == "MANUALLY_RECORDED_EXTERNAL_HOLDING",
            "symbol": h.symbol,
            "company_name": h.company_name,
            "sector_benchmark": h.sector_benchmark,
            "strategy_thesis": h.strategy_thesis,
            "breakout_type": h.breakout_type,
            "breakout_level": h.breakout_level,
            "entry_date": h.entry_date.isoformat(),
            "entry_price": h.entry_price,
            "initial_qty": h.initial_qty,
            "remaining_qty": h.remaining_qty,
            "entry_charges_inr": h.entry_charges_inr,
            "exit_charges_inr": h.exit_charges_inr,
            "structural_stop": h.structural_stop,
            "original_structural_stop": h.original_structural_stop,
            "target_1": h.target_1,
            "target_2": h.target_2,
            "max_hold_date": h.max_hold_date.isoformat(),
            "sessions_held": sessions_held,
            "sessions_remaining": sessions_rem,
            "session_label": f"Session {sessions_held} / 5",
            "status": h.status,
            "thesis_invalidated": h.thesis_invalidated,
            "intelligence_status": intel_status,
            "status_reasons": status_reasons,
            "guidance": guidance,
            "current_price": cur_px,
            "price_source": pinfo.get("price_source"),
            "price_as_of": pinfo.get("as_of"),
            "unrealized_gross_pnl": unrl_gross,
            "estimated_exit_charges": est_exit_chg,
            "unrealized_net_pnl": unrl_net,
            "unrealized_pnl_pct": unrl_pct,
            "realized_gross_pnl": h.realized_gross_pnl,
            "realized_net_pnl": h.realized_net_pnl,
            "r_multiple": r_mult,
            "distance_to_stop_pct": dist_stop_pct,
            "distance_to_t1_pct": dist_t1_pct,
            "distance_to_t2_pct": dist_t2_pct,
            "scan_deltas": {
                "latest_scan_date": latest_run.trade_date.isoformat() if latest_run else None,
                "latest_score": sres.score if sres else None,
                "rs_vs_nifty_5d_pct": sres.rs_vs_nifty_5d_pct if sres else None,
                "volume_ratio_20d": sres.volume_ratio_20d if sres else None,
                "delivery_ratio_20d": sres.delivery_ratio_20d if sres else None,
            },
            "notes": h.notes,
            "events": events_by_hid.get(h.id, []),
        })

    open_cnt = sum(1 for it in items if it["status"] in OPEN_HOLDING_STATUSES and it["remaining_qty"] > 0)
    return {
        "as_of_date": eff_date.isoformat(),
        "execution_mode": "PAPER_AND_MANUAL_TRACKING_ONLY_NO_LIVE_ORDERS",
        "stop_monitoring_status": px_res["stop_monitoring_status"],
        "monitoring_warning": px_res["monitoring_warning"],
        "summary": {
            "open_holdings_count": open_cnt,
            "total_holdings_count": len(items),
            "paper_count": sum(1 for it in items if it["holding_type"] == "PAPER_POSITION"),
            "external_tracking_count": sum(1 for it in items if it["holding_type"] == "MANUALLY_RECORDED_EXTERNAL_HOLDING"),
            "open_exposure_inr": round(tot_open_exposure, 2),
            "open_stop_risk_inr": round(tot_open_risk, 2),
            "unrealized_net_pnl_inr": round(tot_unrl_net, 2),
            "realized_net_pnl_inr": round(tot_real_net, 2),
        },
        "items": items,
    }


# =============================================================================
# 4. Event-Driven Stop-Loss & Workspace Alert Evaluator (Deduplicated!)
# =============================================================================


def _upsert_alert(
    session: Session,
    *,
    dedupe_key: str,
    target_type: str,
    target_id: str | None,
    symbol: str | None,
    alert_type: str,
    severity: str,
    title: str,
    message: str,
    reference_price: float | None,
    trigger_level: float | None,
    feed_source: str,
) -> tuple[NseSwingWorkspaceAlert, bool]:
    existing = session.scalar(select(NseSwingWorkspaceAlert).where(NseSwingWorkspaceAlert.dedupe_key == dedupe_key))
    if existing is not None:
        return existing, False

    channels = {
        "in_app": {"delivered": True, "at": _utcnow().isoformat()},
        "desktop_browser": {"eligible": severity == "URGENT"},
        "email_smtp": {"configured": bool(os.getenv("SMTP_HOST")), "status": "QUEUED" if os.getenv("SMTP_HOST") else "NOT_CONFIGURED"},
        "live_broker_order_sent": False,
    }
    rec = NseSwingWorkspaceAlert(
        dedupe_key=dedupe_key,
        target_type=target_type,
        target_id=target_id,
        symbol=symbol,
        alert_type=alert_type,
        severity=severity,
        title=title,
        message=message,
        reference_price=reference_price,
        trigger_level=trigger_level,
        feed_source=feed_source,
        feed_timestamp=_utcnow(),
        status="ACTIVE",
        delivery_channels_json=json.dumps(channels),
    )
    session.add(rec)
    return rec, True


def _serialize_alert(a: NseSwingWorkspaceAlert) -> dict[str, Any]:
    return {
        "id": a.id,
        "dedupe_key": a.dedupe_key,
        "target_type": a.target_type,
        "target_id": a.target_id,
        "symbol": a.symbol,
        "alert_type": a.alert_type,
        "severity": a.severity,
        "title": a.title,
        "message": a.message,
        "reference_price": a.reference_price,
        "trigger_level": a.trigger_level,
        "feed_source": a.feed_source,
        "feed_timestamp": a.feed_timestamp.isoformat() if a.feed_timestamp else None,
        "status": a.status,
        "delivery_channels": json.loads(a.delivery_channels_json or "{}"),
        "acknowledged_at": a.acknowledged_at.isoformat() if a.acknowledged_at else None,
        "resolved_at": a.resolved_at.isoformat() if a.resolved_at else None,
        "created_at": a.created_at.isoformat(),
    }


def evaluate_workspace_alerts(
    session: Session,
    *,
    allow_live_quotes: bool = True,
    price_overrides: dict[str, float] | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Evaluate all open holdings & active watchlist items and emit strictly deduplicated alerts."""
    eff_date = as_of_date or default_calendar.get_latest_completed_trading_day()
    port = get_portfolio_intelligence(
        session,
        allow_live_quotes=allow_live_quotes,
        price_overrides=price_overrides,
        as_of_date=eff_date,
    )
    wl_rows = list(
        session.scalars(
            select(NseSwingWatchlistItem).where(
                NseSwingWatchlistItem.status.in_(["WATCHING", "APPROACHING_TRIGGER", "SETUP_CONFIRMED", "EVENT_RISK"])
            )
        ).all()
    )
    wl_px = resolve_monitored_prices(session, [w.symbol for w in wl_rows], allow_live_quotes=allow_live_quotes, price_overrides=price_overrides)

    created_cnt = 0
    deduped_cnt = 0

    def _emit(**kw: Any) -> None:
        nonlocal created_cnt, deduped_cnt
        _, created = _upsert_alert(session, **kw)
        if created:
            created_cnt += 1
        else:
            deduped_cnt += 1

    # 1. System-level monitoring impairment warning when open holdings rely on fallback
    if port["summary"]["open_holdings_count"] > 0 and port["stop_monitoring_status"] == "STOP_MONITORING_IMPAIRED":
        _emit(
            dedupe_key=f"DATA_PROVIDER_STALE:SYSTEM:IMPAIRED:{eff_date.isoformat()}",
            target_type="SYSTEM",
            target_id="MONITOR",
            symbol=None,
            alert_type="DATA_PROVIDER_STALE",
            severity="WARNING",
            title="STOP_MONITORING_IMPAIRED — EOD Close Fallback Active",
            message=str(port["monitoring_warning"]),
            reference_price=None,
            trigger_level=None,
            feed_source="EOD_CLOSE_FALLBACK",
        )

    # 2. Holding-level alerts
    for it in port["items"]:
        if it["status"] not in OPEN_HOLDING_STATUSES or it["remaining_qty"] <= 0:
            continue
        sym = it["symbol"]
        hid = it["id"]
        px = it["current_price"]
        src = it.get("price_source") or "EOD_CLOSE_FALLBACK"
        st_lbl = it["intelligence_status"]

        if st_lbl == "STOP_BREACHED":
            _emit(
                dedupe_key=f"STOP_BREACHED:HOLDING:{hid}:{eff_date.isoformat()}",
                target_type="HOLDING",
                target_id=hid,
                symbol=sym,
                alert_type="STOP_BREACHED",
                severity="URGENT",
                title=f"URGENT STOP BREACHED: {sym}",
                message=f"{sym} ({it['holding_type']}) price ₹{px:.2f} breached structural stop ₹{it['structural_stop']:.2f}. Review exit in broker/paper journal immediately (NO live order placed).",
                reference_price=px,
                trigger_level=it["structural_stop"],
                feed_source=src,
            )
        elif st_lbl == "STOP_APPROACHING":
            _emit(
                dedupe_key=f"STOP_APPROACHING:HOLDING:{hid}:{eff_date.isoformat()}",
                target_type="HOLDING",
                target_id=hid,
                symbol=sym,
                alert_type="STOP_APPROACHING",
                severity="WARNING",
                title=f"Stop Approaching: {sym} ({it['distance_to_stop_pct']:.2f}% away)",
                message=f"{sym} at ₹{px:.2f} is within 0.75% of structural stop ₹{it['structural_stop']:.2f}.",
                reference_price=px,
                trigger_level=it["structural_stop"],
                feed_source=src,
            )

        if it["sessions_held"] >= 5 or st_lbl == "TIME_EXIT_DUE":
            _emit(
                dedupe_key=f"TIME_EXIT_DUE:HOLDING:{hid}:{eff_date.isoformat()}",
                target_type="HOLDING",
                target_id=hid,
                symbol=sym,
                alert_type="TIME_EXIT_DUE",
                severity="URGENT",
                title=f"MANDATORY 5-SESSION EXIT DUE: {sym}",
                message=f"{sym} has reached {it['session_label']} (max hold {it['max_hold_date']}). Mandatory session-5 exit due before close.",
                reference_price=px,
                trigger_level=it["structural_stop"],
                feed_source=src,
            )

        if st_lbl == "THESIS_INVALIDATED":
            _emit(
                dedupe_key=f"BREAKOUT_INVALIDATED:HOLDING:{hid}:{eff_date.isoformat()}",
                target_type="HOLDING",
                target_id=hid,
                symbol=sym,
                alert_type="BREAKOUT_INVALIDATED",
                severity="URGENT",
                title=f"Breakout Thesis Invalidated: {sym}",
                message=f"{sym} broke down below breakout reference (₹{it['breakout_level']}). Do NOT average down.",
                reference_price=px,
                trigger_level=it["breakout_level"],
                feed_source=src,
            )

        if st_lbl == "NEWS_EVENT_RISK":
            _emit(
                dedupe_key=f"UPCOMING_MATERIAL_EVENT:HOLDING:{hid}:{eff_date.isoformat()}",
                target_type="HOLDING",
                target_id=hid,
                symbol=sym,
                alert_type="UPCOMING_MATERIAL_EVENT",
                severity="WARNING",
                title=f"Corporate Event / Disclosure Risk: {sym}",
                message=f"{sym} has an upcoming corporate event or negative disclosure during the 5-session hold window.",
                reference_price=px,
                trigger_level=None,
                feed_source=src,
            )

        if px is not None and px >= it["target_2"]:
            _emit(
                dedupe_key=f"TARGET_2_REACHED:HOLDING:{hid}:{eff_date.isoformat()}",
                target_type="HOLDING",
                target_id=hid,
                symbol=sym,
                alert_type="TARGET_2_REACHED",
                severity="INFO",
                title=f"Target 2 (2.0R) Reached: {sym}",
                message=f"{sym} reached ₹{px:.2f} (>= T2 ₹{it['target_2']:.2f}).",
                reference_price=px,
                trigger_level=it["target_2"],
                feed_source=src,
            )
        elif px is not None and px >= it["target_1"]:
            _emit(
                dedupe_key=f"TARGET_1_REACHED:HOLDING:{hid}:{eff_date.isoformat()}",
                target_type="HOLDING",
                target_id=hid,
                symbol=sym,
                alert_type="TARGET_1_REACHED",
                severity="INFO",
                title=f"Target 1 (1.5R) Reached: {sym}",
                message=f"{sym} reached ₹{px:.2f} (>= T1 ₹{it['target_1']:.2f}). Consider partial profit & stop trail.",
                reference_price=px,
                trigger_level=it["target_1"],
                feed_source=src,
            )

    # 3. Watchlist trigger checks
    for w in wl_rows:
        pinfo = wl_px["prices"].get(w.symbol) or {}
        px = pinfo.get("price")
        if px and w.intended_entry_trigger and px >= w.intended_entry_trigger:
            _emit(
                dedupe_key=f"WATCHLIST_TRIGGER_REACHED:WATCHLIST:{w.id}:{eff_date.isoformat()}",
                target_type="WATCHLIST",
                target_id=w.id,
                symbol=w.symbol,
                alert_type="WATCHLIST_TRIGGER_REACHED",
                severity="INFO",
                title=f"Watchlist Trigger Reached: {w.symbol}",
                message=f"{w.symbol} at ₹{px:.2f} reached watchlist trigger ₹{w.intended_entry_trigger:.2f} (requires 15m ORB+VWAP & corporate clearance).",
                reference_price=px,
                trigger_level=w.intended_entry_trigger,
                feed_source=pinfo.get("price_source") or "EOD_CLOSE_FALLBACK",
            )

    session.commit()
    return {
        "evaluated_date": eff_date.isoformat(),
        "created_count": created_cnt,
        "deduplicated_existing_count": deduped_cnt,
        "stop_monitoring_status": port["stop_monitoring_status"],
        **list_workspace_alerts(session),
    }


def list_workspace_alerts(session: Session, *, status: str | None = None) -> dict[str, Any]:
    q = select(NseSwingWorkspaceAlert).order_by(desc(NseSwingWorkspaceAlert.created_at))
    if status:
        q = q.where(NseSwingWorkspaceAlert.status == status.strip().upper())
    rows = list(session.scalars(q.limit(200)).all())
    items = [_serialize_alert(r) for r in rows]
    active_items = [x for x in items if x["status"] == "ACTIVE"]
    return {
        "total": len(items),
        "active_count": len(active_items),
        "urgent_active_count": sum(1 for x in active_items if x["severity"] == "URGENT"),
        "items": items,
    }


def update_alert_status(session: Session, alert_id: str, new_status: str) -> dict[str, Any]:
    rec = session.get(NseSwingWorkspaceAlert, alert_id)
    if rec is None:
        raise ValueError(f"Alert {alert_id} not found")
    rec.status = new_status
    if new_status == "ACKNOWLEDGED":
        rec.acknowledged_at = _utcnow()
    elif new_status == "RESOLVED":
        rec.resolved_at = _utcnow()
    session.commit()
    session.refresh(rec)
    return _serialize_alert(rec)


# =============================================================================
# 5. Daily Action Plan Cockpit
# =============================================================================


def build_daily_action_plan(session: Session, *, allow_live_quotes: bool = False) -> dict[str, Any]:
    latest_run = _latest_scan_run(session)
    port = get_portfolio_intelligence(session, allow_live_quotes=allow_live_quotes)
    wl = list_watchlist(session, allow_live_quotes=allow_live_quotes)
    alerts = list_workspace_alerts(session)

    continuing = [
        it for it in port["items"]
        if it["status"] in OPEN_HOLDING_STATUSES and it["intelligence_status"] not in {"STOP_BREACHED", "THESIS_INVALIDATED", "TIME_EXIT_DUE"}
    ]
    invalidated = [
        it for it in port["items"]
        if it["status"] in OPEN_HOLDING_STATUSES and it["intelligence_status"] in {"STOP_BREACHED", "THESIS_INVALIDATED", "TIME_EXIT_DUE"}
    ]

    cleared_and_provisional: list[dict[str, Any]] = []
    if latest_run:
        top_rows = session.scalars(
            select(NseSwingStockResult)
            .where(
                NseSwingStockResult.run_id == latest_run.id,
                NseSwingStockResult.state.in_(["ENTRY_READY", "TRADE_CANDIDATE", "PROVISIONAL_CANDIDATE", "PRE_BREAKOUT_WATCHLIST"]),
            )
            .order_by(desc(NseSwingStockResult.score))
            .limit(20)
        ).all()
        cleared_and_provisional = [
            {
                "symbol": r.symbol,
                "company_name": r.company_name,
                "state": r.state,
                "score": r.score,
                "breakout_type": r.breakout_type,
                "last_close": r.last_close,
                "decision_summary": r.decision_summary,
            }
            for r in top_rows
        ]

    src_h = json.loads(latest_run.source_health_json or "{}") if latest_run else {}
    cleared_cnt = int(src_h.get("cleared_candidate_count") or 0)
    prov_cnt = int(src_h.get("provisional_candidate_count") or 0)

    phases = [
        {
            "phase_id": "BEFORE_OPEN",
            "window_ist": "08:30 – 09:14 IST",
            "title": "Before Open — Filings, Regime & Risk Check",
            "tasks": [
                f"Verify overnight corporate filings & calendar blackouts for {len(continuing) + len(invalidated)} open holding(s) and {wl['total']} watchlist name(s).",
                f"Review invalidated/due holdings immediately ({len(invalidated)} flagged for action).",
                f"Market regime: {latest_run.market_regime if latest_run else 'UNKNOWN'} · Cleared candidate plans: {cleared_cnt} (Provisional pending BSE feed: {prov_cnt}).",
            ],
        },
        {
            "phase_id": "OPEN_0915_0930",
            "window_ist": "09:15 – 09:30 IST",
            "title": "Opening 15m Range Discovery (NO Chase)",
            "tasks": [
                "Observe initial 15m ORH/ORL & check whether any candidate gaps > 3.0% (auto-skip no-chase).",
                "For existing holdings, verify opening price holds above structural stop.",
            ],
        },
        {
            "phase_id": "POST_0930_ENTRY",
            "window_ist": "09:30 – 14:30 IST",
            "title": "Post-09:30 Conditional Confirmation Window",
            "tasks": [
                "New entries permitted ONLY when a completed 15m bar closes > max(ORH+tick, breakout_level+tick) AND > session cumulative VWAP (and only for fully cleared plans).",
                "Zero averaging down into losing positions; zero stop widening.",
            ],
        },
        {
            "phase_id": "INTRADAY_MONITOR",
            "window_ist": "09:30 – 15:15 IST",
            "title": "Intraday Stop, Target & Thesis Monitoring",
            "tasks": [
                "Monitor distance to structural stops, T1 (1.5R), and T2 (2.0R). Trail stop upward ONLY once price crosses >= 1.0R / T1.",
                f"Monitoring feed status: {port['stop_monitoring_status']}.",
            ],
        },
        {
            "phase_id": "POST_CLOSE_1530",
            "window_ist": "15:15 – 15:35 IST",
            "title": "Mandatory Session-5 Exits & Close Audit",
            "tasks": [
                "Close any Session 5/5 holding by session end regardless of small unrealized gain/loss.",
                "Verify daily closes against breakout invalidation references.",
            ],
        },
        {
            "phase_id": "EOD_REVIEW",
            "window_ist": "After 16:00 IST",
            "title": "EOD Pipeline, Delivery Bhavcopy & Next-Day Prep",
            "tasks": [
                "Run Phase 1 DAILY_INCREMENTAL ingestion + 501-stock canonical daily scan once official exchange data is published.",
                "Update watchlist priorities & review Rejection-Funnel near-misses.",
            ],
        },
    ]

    return {
        "as_of_date": port["as_of_date"],
        "scan_run_id": latest_run.id if latest_run else None,
        "scan_trade_date": latest_run.trade_date.isoformat() if latest_run else None,
        "stop_monitoring_status": port["stop_monitoring_status"],
        "monitoring_warning": port["monitoring_warning"],
        "urgent_active_alerts": alerts["urgent_active_count"],
        "phases": phases,
        "continuing_holdings": continuing,
        "invalidated_theses": invalidated,
        "new_signals_and_watchlist": {
            "cleared_candidate_count": cleared_cnt,
            "provisional_pending_research_count": prov_cnt,
            "watchlist_items": wl["items"],
            "scan_candidates": cleared_and_provisional,
            "clearance_note": (
                f"{cleared_cnt} cleared plans authorized."
                if cleared_cnt > 0
                else f"0 cleared new trade plans authorized (Provisional: {prov_cnt} held while BSE_CORPORATE_FILINGS is NOT_CONFIGURED)."
            ),
        },
    }

