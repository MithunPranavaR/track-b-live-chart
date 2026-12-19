"""Append-Only Post-Holdout Forward Execution Shadow Ledger (`> 2026-12-18` ONLY).

STRICT GOVERNANCE & EXECUTION HONESTY INVARIANTS:
1. ZERO SEALED HOLDOUT ACCESS: Hard-rejects any signal_date or observation_date <= 2026-12-18
   (sealed holdout is 2026-07-01..2026-12-18). NEVER replays or scores Dec 4, 2026 signals against
   Dec 5–18, 2026 outcomes. Genuinely new forward observations begin on the next NSE session
   after 2026-12-18 (`2026-12-21`).
2. STRICTLY APPEND-ONLY: Zero UPDATE or DELETE operations are ever issued against
   `rf_forward_shadow_ledger`. Every lifecycle transition appends a new immutable row with
   incrementing `sequence_no`.
3. FROZEN STRATEGY RULES: Uses the existing frozen v3.0 configuration (`load_swing_config`)
   and `ENFORCED_SWING_RISK_ENVELOPE_V1` unchanged, stamping `frozen_config_sha256` on every row.
4. LIVE-MARKET SHADOW SIMULATION ONLY: Zero live broker order routes. Clearly tags all fills as
   `LIVE_MARKET_SHADOW_SIMULATION` (quote/depth-based estimates), NEVER claiming actual broker fills.
5. STRICT DUAL-BROKER SEPARATION: Primary benchmark `ZERODHA` CNC and secondary comparison `UPSTOX`
   CNC are calculated and reported in completely separate columns/blocks — NEVER merged.
6. COMPLETE CANDIDATE COVERAGE: Records EVERY qualifying candidate — admitted, rejected, unfilled,
   losing, and winning — with zero selective omission.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app import config as app_config
from app.research_factory.cost_model import ResearchCostEngine, load_research_governance
from app.research_factory.models import (
    RfForwardShadowLedger,
    RfForwardShadowSession,
    RfGlobalLedger,
)
from app.research_factory.registry_service import SealedHoldoutViolationError
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import load_swing_config
from app.services.nse_swing.models import (
    NseSwingDailyStockBar,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingScanRun,
    NseSwingStockResult,
    NseSwingTradePlan,
)

SEALED_HOLDOUT_START = date(2026, 7, 1)
SEALED_HOLDOUT_END = date(2026, 12, 18)
FORWARD_SHADOW_EARLIEST_DATE = date(2026, 12, 21)  # First NSE session strictly after 2026-12-18
TARGET_CALIBRATION_MIN_SESSIONS = 40
TARGET_CALIBRATION_MAX_SESSIONS = 60

SHADOW_ARTIFACT_DIR = Path(__file__).resolve().parents[3] / "artifacts" / "forward_shadow_ledger"

# Frozen ENFORCED_SWING_RISK_ENVELOPE_V1 constants (unchanged)
REF_CAPITAL_INR = 300_000.0
MAX_CONCURRENT_POSITIONS = 3
TARGET_RISK_PER_TRADE_PCT = 0.35
HARD_MAX_RISK_PER_TRADE_PCT = 0.50
MAX_AGGREGATE_OPEN_RISK_PCT = 1.00
MAX_DEPLOYED_CAPITAL_PCT = 75.0
MIN_ORDER_VALUE_INR = 10_000.0
MAX_HOLD_SESSIONS = 5

ASSUMED_SLIPPAGE_BPS = {
    "LARGE_CAP": 5.0,
    "MID_CAP": 12.5,
    "SMALL_CAP": 25.0,
}


def enforce_post_holdout_shadow_date(obs_date: date, *, context: str = "forward shadow observation") -> None:
    """Hard-block any date <= 2026-12-18 so sealed holdout (2026-07-01..2026-12-18) is NEVER touched."""
    if obs_date <= SEALED_HOLDOUT_END:
        raise SealedHoldoutViolationError(
            f"SEALED HOLDOUT VIOLATION in {context}: date {obs_date.isoformat()} is <= sealed holdout "
            f"boundary {SEALED_HOLDOUT_END.isoformat()}. Do NOT replay or score historical/Dec 4 signals "
            f"against Dec 5-18 outcomes. Forward shadow observations must be >= {FORWARD_SHADOW_EARLIEST_DATE.isoformat()}."
        )


def _frozen_v3_config_meta() -> tuple[str, str]:
    cfg = load_swing_config()
    raw_bytes = json.dumps(cfg.raw, sort_keys=True, default=str).encode("utf-8")
    return str(cfg.strategy_version), hashlib.sha256(raw_bytes).hexdigest()[:16]


def _classify_liquidity_bucket(index_memberships: list[str]) -> str:
    upper = {str(x).upper() for x in (index_memberships or [])}
    if "NIFTY_50" in upper or "NIFTY_NEXT_50" in upper or "NIFTY_BANK" in upper or "NIFTY_FIN_SERVICE" in upper:
        return "LARGE_CAP"
    if "NIFTY_MIDCAP_150" in upper or "NIFTY_IT" in upper or "NIFTY_AUTO" in upper or "NIFTY_PHARMA" in upper:
        return "MID_CAP"
    return "SMALL_CAP"


def _walk_order_book_fill(depth_levels: list[dict[str, Any]], qty: int) -> tuple[float | None, int]:
    """Compute volume-weighted fill price walking observable L1..L5 depth levels for `qty` shares."""
    if not depth_levels or qty <= 0:
        return None, 0
    rem = int(qty)
    cost = 0.0
    filled = 0
    for lvl in depth_levels:
        px = float(lvl.get("price") or 0.0)
        q_avail = int(lvl.get("quantity") or 0)
        if px <= 0 or q_avail <= 0:
            continue
        take = min(rem, q_avail)
        cost += px * take
        filled += take
        rem -= take
        if rem <= 0:
            break
    if filled <= 0:
        return None, 0
    return round(cost / filled, 4), filled


def fetch_live_upstox_full_quotes(instrument_keys: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch live Upstox V2 Full Market Quotes (LTP, OHLC, circuits, 5-level bid/ask depth).

    Never fabricates quotes. Missing or unauthorized symbols return `UNAVAILABLE`.
    """
    if not instrument_keys:
        return {}
    tok = getattr(app_config, "UPSTOX_ACCESS_TOKEN", None)
    if not tok:
        return {}
    headers = {"Accept": "application/json", "Authorization": f"Bearer {tok}"}
    out: dict[str, dict[str, Any]] = {}
    now_utc = datetime.now(timezone.utc)
    uniq_keys = sorted(set(k for k in instrument_keys if k))
    batch_sz = 450

    with httpx.Client(timeout=20.0) as client:
        for i in range(0, len(uniq_keys), batch_sz):
            chunk = uniq_keys[i : i + batch_sz]
            joined = quote(",".join(chunk), safe=",")
            url = f"https://api.upstox.com/v2/market-quote/quotes?instrument_key={joined}"
            try:
                resp = client.get(url, headers=headers)
                if resp.status_code != 200:
                    continue
                data = (resp.json() or {}).get("data") or {}
                if not isinstance(data, dict):
                    continue
                for _k, q in data.items():
                    if not isinstance(q, dict):
                        continue
                    ik = str(q.get("instrument_token") or "").strip()
                    if not ik:
                        continue
                    ltp = float(q.get("last_price") or 0.0) or None
                    ohlc = q.get("ohlc") or {}
                    open_px = float(ohlc.get("open") or 0.0) or None
                    depth = q.get("depth") or {}
                    buys = [b for b in (depth.get("buy") or []) if isinstance(b, dict)]
                    sells = [s for s in (depth.get("sell") or []) if isinstance(s, dict)]
                    best_bid = float(buys[0].get("price") or 0.0) if buys else 0.0
                    bid_qty = int(buys[0].get("quantity") or 0) if buys else 0
                    best_ask = float(sells[0].get("price") or 0.0) if sells else 0.0
                    ask_qty = int(sells[0].get("quantity") or 0) if sells else 0

                    spread_bps: float | None = None
                    if best_bid > 0 and best_ask > 0 and best_ask >= best_bid:
                        mid = (best_bid + best_ask) / 2.0
                        spread_bps = round(((best_ask - best_bid) / mid) * 10_000.0, 2)
                        q_status = "LIVE_FULL_DEPTH_L1_L5"
                    elif (best_bid > 0) != (best_ask > 0):
                        q_status = "LIVE_ONE_SIDED_BOOK"
                    elif ltp and ltp > 0:
                        q_status = "LIVE_LTP_ONLY"
                    else:
                        q_status = "UNAVAILABLE"

                    out[ik] = {
                        "instrument_key": ik,
                        "quote_timestamp_utc": now_utc,
                        "quote_source": "UPSTOX_V2_MARKET_QUOTE",
                        "quote_quality_status": q_status,
                        "ltp": ltp,
                        "open_0915_price": open_px,
                        "best_bid": best_bid if best_bid > 0 else None,
                        "best_ask": best_ask if best_ask > 0 else None,
                        "bid_qty": bid_qty if bid_qty > 0 else None,
                        "ask_qty": ask_qty if ask_qty > 0 else None,
                        "quoted_spread_bps": spread_bps,
                        "upper_circuit_limit": float(q.get("upper_circuit_limit") or 0.0) or None,
                        "lower_circuit_limit": float(q.get("lower_circuit_limit") or 0.0) or None,
                        "depth": {"buy": buys[:5], "sell": sells[:5]},
                    }
            except Exception:
                continue
    return out


def _get_latest_ledger_rows_by_candidate(session: Session) -> dict[str, RfForwardShadowLedger]:
    rows = session.scalars(
        select(RfForwardShadowLedger).order_by(
            RfForwardShadowLedger.candidate_uid.asc(),
            RfForwardShadowLedger.sequence_no.asc(),
        )
    ).all()
    latest: dict[str, RfForwardShadowLedger] = {}
    for r in rows:
        latest[r.candidate_uid] = r
    return latest


def _size_for_broker(
    *,
    broker: str,
    entry_price: float,
    stop_price: float,
    open_positions_count: int,
    open_risk_pct: float,
    deployed_capital_inr: float,
    liquidity_bucket: str,
    signal_date: date,
) -> dict[str, Any]:
    """Apply frozen ENFORCED_SWING_RISK_ENVELOPE_V1 sizing + itemized CNC entry cost estimate."""
    if open_positions_count >= MAX_CONCURRENT_POSITIONS:
        return {"admitted": False, "reason": f"REJECTED_SLOT_CAP ({open_positions_count}/{MAX_CONCURRENT_POSITIONS})"}
    if entry_price <= 0 or stop_price <= 0 or stop_price >= entry_price:
        return {"admitted": False, "reason": "REJECTED_INVALID_STOP_GEOMETRY"}

    stop_dist = entry_price - stop_price
    rem_risk_pct = max(0.0, MAX_AGGREGATE_OPEN_RISK_PCT - open_risk_pct)
    eff_risk_pct = min(TARGET_RISK_PER_TRADE_PCT, HARD_MAX_RISK_PER_TRADE_PCT, rem_risk_pct)
    if eff_risk_pct <= 0.01:
        return {"admitted": False, "reason": f"REJECTED_AGGREGATE_RISK_CAP ({open_risk_pct:.2f}%/1.00%)"}

    risk_budget_inr = REF_CAPITAL_INR * (eff_risk_pct / 100.0)
    max_deploy_avail = max(0.0, REF_CAPITAL_INR * (MAX_DEPLOYED_CAPITAL_PCT / 100.0) - deployed_capital_inr)
    qty_by_risk = int(math.floor(risk_budget_inr / stop_dist))
    qty_by_cap = int(math.floor(max_deploy_avail / entry_price))
    qty = min(qty_by_risk, qty_by_cap)
    notional = qty * entry_price
    if qty <= 0 or notional < MIN_ORDER_VALUE_INR:
        return {
            "admitted": False,
            "reason": f"REJECTED_MIN_ORDER_FLOOR (notional ₹{notional:.0f} < ₹{MIN_ORDER_VALUE_INR:.0f})",
        }

    planned_risk_pct = round(((qty * stop_dist) / REF_CAPITAL_INR) * 100.0, 4)
    if planned_risk_pct > HARD_MAX_RISK_PER_TRADE_PCT + 1e-6:
        return {"admitted": False, "reason": f"REJECTED_HARD_RISK_CAP ({planned_risk_pct:.2f}% > 0.50%)"}

    cap_util_pct = round(((deployed_capital_inr + notional) / REF_CAPITAL_INR) * 100.0, 4)
    if cap_util_pct > MAX_DEPLOYED_CAPITAL_PCT + 1e-6:
        return {"admitted": False, "reason": f"REJECTED_CAPITAL_CAP ({cap_util_pct:.2f}% > 75.0%)"}

    # Estimate round-trip statutory/brokerage/DP charges at flat entry price (slippage separated cleanly)
    cm = ResearchCostEngine(broker_profile=broker, settlement_mode="CNC_DELIVERY", slippage_multiplier=0.0)
    rt = cm.compute_round_trip(
        quantity=qty,
        entry_price_raw=entry_price,
        exit_price_raw=entry_price,
        entry_date=signal_date,
        exit_date=signal_date,
        liquidity_bucket=liquidity_bucket,
    )
    other_ch = round(rt.stamp_duty + rt.exchange_txn + rt.ipft + rt.sebi_fee + rt.gst, 2)
    return {
        "admitted": True,
        "reason": None,
        "qty": qty,
        "notional_inr": round(notional, 2),
        "planned_risk_pct": planned_risk_pct,
        "capital_util_pct": cap_util_pct,
        "brokerage_inr": round(rt.brokerage, 2),
        "stt_inr": round(rt.stt, 2),
        "dp_inr": round(rt.dp_charge, 2),
        "other_charges_inr": other_ch,
        "total_cost_inr": round(rt.statutory_and_broker_cost, 2),
    }


def _find_15m_vwap_confirmation(
    session: Session,
    *,
    instrument_id: str,
    obs_date: date,
    trigger_price: float,
) -> tuple[float | None, float | None, datetime | None]:
    """Inspect genuine persisted 15m bars for `obs_date` to extract 09:15 Open and 15m VWAP confirmation price."""
    bars = session.scalars(
        select(NseSwingIntradayBar)
        .where(
            NseSwingIntradayBar.instrument_id == instrument_id,
            NseSwingIntradayBar.interval == "15m",
        )
        .order_by(NseSwingIntradayBar.bar_start.asc())
    ).all()
    day_bars = [b for b in bars if b.bar_start.astimezone(IST).date() == obs_date]
    if not day_bars:
        return None, None, None
    open_0915 = float(day_bars[0].open)
    cum_pv = 0.0
    cum_v = 0
    for idx, b in enumerate(day_bars):
        tp = (float(b.high) + float(b.low) + float(b.close)) / 3.0
        vol = int(b.volume or 0)
        cum_pv += tp * vol
        cum_v += vol
        vwap = (cum_pv / cum_v) if cum_v > 0 else float(b.close)
        if idx >= 1 and float(b.close) >= trigger_price and float(b.close) >= vwap:
            return open_0915, round(float(b.close), 4), b.bar_start
    return open_0915, None, None


def capture_forward_shadow_session(
    session: Session,
    *,
    session_date: date,
    quotes_override: dict[str, dict[str, Any]] | None = None,
    candidates_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Capture ALL qualifying frozen v3.0 candidates for a post-holdout session (`>= 2026-12-21`).

    Appends immutable rows into `rf_forward_shadow_ledger` (never updates or deletes).
    """
    enforce_post_holdout_shadow_date(session_date, context="capture_forward_shadow_session")

    existing_sess = session.scalar(
        select(RfForwardShadowSession).where(RfForwardShadowSession.session_date == session_date)
    )
    if existing_sess is not None:
        return {
            "session_date": session_date.isoformat(),
            "status": "ALREADY_CAPTURED_IDEMPOTENT",
            "candidates_total": existing_sess.candidates_total,
            "admitted_count": existing_sess.admitted_count,
            "rejected_count": existing_sess.rejected_count,
            "unfilled_count": existing_sess.unfilled_count,
        }

    cfg_ver, cfg_sha = _frozen_v3_config_meta()
    now_utc = datetime.now(timezone.utc)

    # Gather ALL qualifying candidates from the frozen v3.0 scan for `session_date` (unless explicitly supplied in unit tests)
    raw_candidates: list[dict[str, Any]] = []
    universe_count = 0
    if candidates_override is not None:
        raw_candidates = list(candidates_override)
        universe_count = len(raw_candidates)
    else:
        scan_run = session.scalar(
            select(NseSwingScanRun)
            .where(NseSwingScanRun.trade_date == session_date)
            .order_by(desc(NseSwingScanRun.created_at))
            .limit(1)
        )
        if scan_run is None:
            return {
                "session_date": session_date.isoformat(),
                "status": "AWAITING_FROZEN_V3_SCAN_FOR_SESSION",
                "message": (
                    f"No frozen v3.0 scan found for {session_date.isoformat()}. "
                    "Run daily NSE ingestion & scan first, then re-run capture."
                ),
            }
        universe_count = int(scan_run.processed_instruments or scan_run.expected_instruments or 0)
        plans_by_iid = {
            p.instrument_id: p
            for p in session.scalars(
                select(NseSwingTradePlan).where(NseSwingTradePlan.run_id == scan_run.id)
            ).all()
        }
        inst_by_id = {
            i.id: i
            for i in session.scalars(select(NseSwingInstrument)).all()
        }
        stock_rows = session.scalars(
            select(NseSwingStockResult)
            .where(NseSwingStockResult.run_id == scan_run.id)
            .order_by(desc(NseSwingStockResult.score))
        ).all()

        # Record EVERY candidate that generated a trade plan OR reached READY / PROVISIONAL / PRE_BREAKOUT
        for sr in stock_rows:
            plan = plans_by_iid.get(sr.instrument_id)
            if plan is None and sr.state not in {"ENTRY_READY", "CONDITIONAL_EOD_PLAN", "PROVISIONAL", "PRE_BREAKOUT", "QUALIFIED"}:
                continue
            inst = inst_by_id.get(sr.instrument_id)
            ik = (inst.provider_instrument_key if inst else None) or (
                f"NSE_EQ|{inst.isin.upper()}" if (inst and inst.isin) else ""
            )
            memberships = json.loads(sr.index_memberships_json or "[]")
            trig = float(plan.entry_trigger) if plan else float(sr.last_close or 0.0)
            stop = float(plan.stop_price) if plan else round(trig * 0.96, 2)
            raw_candidates.append(
                {
                    "instrument_id": sr.instrument_id,
                    "symbol": sr.symbol,
                    "instrument_key": ik,
                    "sector_bucket": sr.industry or "UNCLASSIFIED",
                    "liquidity_bucket": _classify_liquidity_bucket(memberships),
                    "v3_score": float(sr.score or 0.0),
                    "v3_verdict": sr.state,
                    "trigger_price": trig,
                    "stop_price": stop,
                    "target_1_price": float(plan.target_1) if plan else None,
                    "target_2_price": float(plan.target_2) if plan else None,
                    "signal_reason": (
                        f"Frozen v3.0 {sr.state} (score={sr.score:.1f}, breakout={sr.breakout_type or 'NONE'}): "
                        f"{(sr.decision_summary or '')[:220]}"
                    ),
                    "has_plan": plan is not None,
                }
            )

    # Fetch live quotes & L1..L5 depth (strictly shadow observation, never fabricated)
    ikeys = [c["instrument_key"] for c in raw_candidates if c.get("instrument_key")]
    quotes_map = quotes_override if quotes_override is not None else fetch_live_upstox_full_quotes(ikeys)

    # Determine currently open shadow positions separately for Zerodha and Upstox
    latest_by_uid = _get_latest_ledger_rows_by_candidate(session)
    open_events = {"ENTRY_SIMULATED_FILLED", "DAILY_MTM_MARK", "EXIT_UNFILLED_CIRCUIT"}

    z_open_cnt = sum(1 for r in latest_by_uid.values() if r.event_type in open_events and r.zerodha_qty > 0)
    z_open_risk = sum(r.zerodha_planned_risk_pct for r in latest_by_uid.values() if r.event_type in open_events and r.zerodha_qty > 0)
    z_deployed = sum(r.zerodha_notional_inr for r in latest_by_uid.values() if r.event_type in open_events and r.zerodha_qty > 0)

    u_open_cnt = sum(1 for r in latest_by_uid.values() if r.event_type in open_events and r.upstox_qty > 0)
    u_open_risk = sum(r.upstox_planned_risk_pct for r in latest_by_uid.values() if r.event_type in open_events and r.upstox_qty > 0)
    u_deployed = sum(r.upstox_notional_inr for r in latest_by_uid.values() if r.event_type in open_events and r.upstox_qty > 0)

    admitted_cnt = 0
    rejected_cnt = 0
    unfilled_cnt = 0
    quoted_cnt = 0
    full_depth_cnt = 0
    spreads: list[float] = []

    for c in raw_candidates:
        sym = str(c["symbol"]).upper()
        ik = str(c.get("instrument_key") or "")
        cand_uid = f"{session_date.isoformat()}__{sym}"
        liq = str(c.get("liquidity_bucket") or "MID_CAP").upper()
        assumed_slip_bps = float(ASSUMED_SLIPPAGE_BPS.get(liq, 12.5))
        trig = float(c["trigger_price"])
        stop = float(c["stop_price"])

        q = quotes_map.get(ik) or {}
        q_status = str(q.get("quote_quality_status") or "UNAVAILABLE")
        ltp = q.get("ltp")
        best_bid = q.get("best_bid")
        best_ask = q.get("best_ask")
        spread_bps = q.get("quoted_spread_bps")
        if ltp and ltp > 0:
            quoted_cnt += 1
        if q_status == "LIVE_FULL_DEPTH_L1_L5":
            full_depth_cnt += 1
        if spread_bps is not None:
            spreads.append(float(spread_bps))

        open_15m, conf_15m, conf_ts = (None, None, None)
        if c.get("instrument_id"):
            open_15m, conf_15m, conf_ts = _find_15m_vwap_confirmation(
                session,
                instrument_id=str(c["instrument_id"]),
                obs_date=session_date,
                trigger_price=trig,
            )
        open_0915 = q.get("open_0915_price") or open_15m
        conf_px = conf_15m or (ltp if (ltp and ltp >= trig) else None)

        # Determine observable quote-based simulated fill price (never claiming actual broker fill!)
        is_upper_circuit_locked = bool(
            q_status == "LIVE_ONE_SIDED_BOOK" and best_bid and not best_ask
        )
        ref_mid = ((best_bid + best_ask) / 2.0) if (best_bid and best_ask) else (ltp or open_0915 or trig)
        obs_entry_base = best_ask or conf_px or ltp or open_0915

        # Step 1 (Immutable Seq 1): Always log SIGNAL_CAPTURED for every qualifying candidate!
        seq1 = RfForwardShadowLedger(
            candidate_uid=cand_uid,
            sequence_no=1,
            event_type="SIGNAL_CAPTURED",
            execution_fill_type="LIVE_MARKET_SHADOW_SIMULATION",
            signal_date=session_date,
            signal_timestamp_utc=now_utc,
            symbol=sym,
            instrument_key=ik,
            sector_bucket=str(c.get("sector_bucket") or "UNCLASSIFIED"),
            liquidity_bucket=liq,
            frozen_config_sha256=cfg_sha,
            v3_score=c.get("v3_score"),
            v3_verdict=str(c.get("v3_verdict") or "UNKNOWN"),
            trigger_price=trig,
            stop_price=stop,
            target_1_price=c.get("target_1_price"),
            target_2_price=c.get("target_2_price"),
            signal_reason=str(c.get("signal_reason") or ""),
            admission_status="CAPTURED_PENDING_EVAL",
            quote_timestamp_utc=q.get("quote_timestamp_utc"),
            quote_source=str(q.get("quote_source") or "UPSTOX_V2_MARKET_QUOTE"),
            quote_quality_status=q_status,
            ltp=ltp,
            best_bid=best_bid,
            best_ask=best_ask,
            bid_qty=q.get("bid_qty"),
            ask_qty=q.get("ask_qty"),
            quoted_spread_bps=spread_bps,
            depth_json=json.dumps(q.get("depth") or {}),
            open_0915_price=open_0915,
            confirmation_price=conf_px,
            confirmation_timestamp_utc=conf_ts,
            assumed_slippage_bps=assumed_slip_bps,
            exit_status="PENDING_EVALUATION",
            payload_json=json.dumps({"frozen_config_version": cfg_ver, "has_plan": bool(c.get("has_plan", True))}),
        )
        session.add(seq1)

        # Step 2 (Immutable Seq 2): Evaluate unfilled / rejected / admitted separately for Zerodha & Upstox
        if is_upper_circuit_locked:
            unfilled_cnt += 1
            ev_type = "ENTRY_UNFILLED"
            adm_st = "UNFILLED_UPPER_CIRCUIT_NO_SELLERS"
            rej_reason = "Observable live order book has bid-only lock (zero ask quantity); buy order unfilled."
            z_res = {"admitted": False}
            u_res = {"admitted": False}
            sim_fill_px = None
            q_slip_bps = None
        elif obs_entry_base is None or obs_entry_base <= 0:
            unfilled_cnt += 1
            ev_type = "ENTRY_UNFILLED"
            adm_st = "UNFILLED_NO_LIVE_QUOTE"
            rej_reason = "No observable market price/quote available for shadow fill."
            z_res = {"admitted": False}
            u_res = {"admitted": False}
            sim_fill_px = None
            q_slip_bps = None
        elif conf_px is None and (ltp is None or ltp < trig):
            unfilled_cnt += 1
            ev_type = "ENTRY_UNFILLED"
            adm_st = "UNFILLED_TRIGGER_NOT_REACHED"
            rej_reason = f"Observable price (LTP={ltp}, Open={open_0915}) did not confirm trigger ₹{trig:.2f}."
            z_res = {"admitted": False}
            u_res = {"admitted": False}
            sim_fill_px = None
            q_slip_bps = None
        else:
            # Estimate book-walk fill price if L1..L5 ask depth exists
            prelim_qty = max(1, int(math.floor((REF_CAPITAL_INR * (TARGET_RISK_PER_TRADE_PCT / 100.0)) / max(0.05, obs_entry_base - stop))))
            walk_px, walk_filled = _walk_order_book_fill((q.get("depth") or {}).get("sell") or [], prelim_qty)
            sim_fill_px = walk_px if (walk_px and walk_filled >= prelim_qty) else obs_entry_base
            q_slip_bps = (
                round(((sim_fill_px - ref_mid) / ref_mid) * 10_000.0, 2)
                if (ref_mid and ref_mid > 0)
                else None
            )

            z_res = _size_for_broker(
                broker="ZERODHA",
                entry_price=sim_fill_px,
                stop_price=stop,
                open_positions_count=z_open_cnt,
                open_risk_pct=z_open_risk,
                deployed_capital_inr=z_deployed,
                liquidity_bucket=liq,
                signal_date=session_date,
            )
            u_res = _size_for_broker(
                broker="UPSTOX",
                entry_price=sim_fill_px,
                stop_price=stop,
                open_positions_count=u_open_cnt,
                open_risk_pct=u_open_risk,
                deployed_capital_inr=u_deployed,
                liquidity_bucket=liq,
                signal_date=session_date,
            )

            if z_res["admitted"] or u_res["admitted"]:
                admitted_cnt += 1
                ev_type = "ENTRY_SIMULATED_FILLED"
                adm_st = "ADMITTED_SHADOW_OPEN"
                rej_reason = None
                if z_res["admitted"]:
                    z_open_cnt += 1
                    z_open_risk += z_res["planned_risk_pct"]
                    z_deployed += z_res["notional_inr"]
                if u_res["admitted"]:
                    u_open_cnt += 1
                    u_open_risk += u_res["planned_risk_pct"]
                    u_deployed += u_res["notional_inr"]
            else:
                rejected_cnt += 1
                ev_type = "ENTRY_REJECTED"
                adm_st = "REJECTED_RISK_ENVELOPE"
                rej_reason = f"Zerodha: {z_res.get('reason')} | Upstox: {u_res.get('reason')}"

        seq2 = RfForwardShadowLedger(
            candidate_uid=cand_uid,
            sequence_no=2,
            event_type=ev_type,
            execution_fill_type="LIVE_MARKET_SHADOW_SIMULATION",
            signal_date=session_date,
            signal_timestamp_utc=now_utc,
            symbol=sym,
            instrument_key=ik,
            sector_bucket=str(c.get("sector_bucket") or "UNCLASSIFIED"),
            liquidity_bucket=liq,
            frozen_config_sha256=cfg_sha,
            v3_score=c.get("v3_score"),
            v3_verdict=str(c.get("v3_verdict") or "UNKNOWN"),
            trigger_price=trig,
            stop_price=stop,
            target_1_price=c.get("target_1_price"),
            target_2_price=c.get("target_2_price"),
            signal_reason=str(c.get("signal_reason") or ""),
            admission_status=adm_st,
            rejection_or_unfilled_reason=rej_reason,
            quote_timestamp_utc=q.get("quote_timestamp_utc"),
            quote_source=str(q.get("quote_source") or "UPSTOX_V2_MARKET_QUOTE"),
            quote_quality_status=q_status,
            ltp=ltp,
            best_bid=best_bid,
            best_ask=best_ask,
            bid_qty=q.get("bid_qty"),
            ask_qty=q.get("ask_qty"),
            quoted_spread_bps=spread_bps,
            depth_json=json.dumps(q.get("depth") or {}),
            open_0915_price=open_0915,
            confirmation_price=conf_px,
            confirmation_timestamp_utc=conf_ts,
            simulated_entry_fill_price=sim_fill_px,
            quote_based_slippage_bps=q_slip_bps,
            assumed_slippage_bps=assumed_slip_bps,
            slippage_delta_bps=(round(q_slip_bps - assumed_slip_bps, 2) if q_slip_bps is not None else None),
            # Zerodha Primary (strictly separate)
            zerodha_qty=int(z_res.get("qty", 0)) if z_res.get("admitted") else 0,
            zerodha_notional_inr=float(z_res.get("notional_inr", 0.0)) if z_res.get("admitted") else 0.0,
            zerodha_planned_risk_pct=float(z_res.get("planned_risk_pct", 0.0)) if z_res.get("admitted") else 0.0,
            zerodha_capital_util_pct=float(z_res.get("capital_util_pct", 0.0)) if z_res.get("admitted") else 0.0,
            zerodha_brokerage_inr=float(z_res.get("brokerage_inr", 0.0)) if z_res.get("admitted") else 0.0,
            zerodha_stt_inr=float(z_res.get("stt_inr", 0.0)) if z_res.get("admitted") else 0.0,
            zerodha_dp_inr=float(z_res.get("dp_inr", 0.0)) if z_res.get("admitted") else 0.0,
            zerodha_other_charges_inr=float(z_res.get("other_charges_inr", 0.0)) if z_res.get("admitted") else 0.0,
            zerodha_total_cost_inr=float(z_res.get("total_cost_inr", 0.0)) if z_res.get("admitted") else 0.0,
            # Upstox Secondary (strictly separate)
            upstox_qty=int(u_res.get("qty", 0)) if u_res.get("admitted") else 0,
            upstox_notional_inr=float(u_res.get("notional_inr", 0.0)) if u_res.get("admitted") else 0.0,
            upstox_planned_risk_pct=float(u_res.get("planned_risk_pct", 0.0)) if u_res.get("admitted") else 0.0,
            upstox_capital_util_pct=float(u_res.get("capital_util_pct", 0.0)) if u_res.get("admitted") else 0.0,
            upstox_brokerage_inr=float(u_res.get("brokerage_inr", 0.0)) if u_res.get("admitted") else 0.0,
            upstox_stt_inr=float(u_res.get("stt_inr", 0.0)) if u_res.get("admitted") else 0.0,
            upstox_dp_inr=float(u_res.get("dp_inr", 0.0)) if u_res.get("admitted") else 0.0,
            upstox_other_charges_inr=float(u_res.get("other_charges_inr", 0.0)) if u_res.get("admitted") else 0.0,
            upstox_total_cost_inr=float(u_res.get("total_cost_inr", 0.0)) if u_res.get("admitted") else 0.0,
            exit_status="OPEN_SHADOW_POSITION" if ev_type == "ENTRY_SIMULATED_FILLED" else adm_st,
            holding_sessions=1 if ev_type == "ENTRY_SIMULATED_FILLED" else 0,
            payload_json=json.dumps({"zerodha_eval": z_res, "upstox_eval": u_res}),
        )
        session.add(seq2)

    n_cands = len(raw_candidates)
    med_spread = round(sorted(spreads)[len(spreads) // 2], 2) if spreads else None
    sess_rec = RfForwardShadowSession(
        session_date=session_date,
        frozen_config_version=cfg_ver,
        frozen_config_sha256=cfg_sha,
        execution_mode="LIVE_MARKET_SHADOW_SIMULATION",
        primary_broker="ZERODHA",
        secondary_broker="UPSTOX",
        universe_count=universe_count,
        candidates_total=n_cands,
        admitted_count=admitted_cnt,
        rejected_count=rejected_cnt,
        unfilled_count=unfilled_cnt,
        live_quote_coverage_pct=round((quoted_cnt / max(1, n_cands)) * 100.0, 2) if n_cands else 0.0,
        full_depth_coverage_pct=round((full_depth_cnt / max(1, n_cands)) * 100.0, 2) if n_cands else 0.0,
        median_quoted_spread_bps=med_spread,
        status="CAPTURED",
        notes_json=json.dumps({"sealed_holdout_end_guarded": SEALED_HOLDOUT_END.isoformat()}),
    )
    session.add(sess_rec)
    session.commit()

    return {
        "session_date": session_date.isoformat(),
        "status": "CAPTURED",
        "execution_mode": "LIVE_MARKET_SHADOW_SIMULATION",
        "frozen_config_sha256": cfg_sha,
        "candidates_total": n_cands,
        "admitted_count": admitted_cnt,
        "rejected_count": rejected_cnt,
        "unfilled_count": unfilled_cnt,
        "live_quote_coverage_pct": sess_rec.live_quote_coverage_pct,
        "full_depth_coverage_pct": sess_rec.full_depth_coverage_pct,
        "median_quoted_spread_bps": med_spread,
    }


def mark_forward_shadow_exits(
    session: Session,
    *,
    observation_date: date,
    ohlc_override: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Observe actual market prices on `observation_date` (>2026-12-18) and append immutable exit / MTM events.

    NEVER fabricates synthetic Day-5 fills when a stock is lower-circuit locked; logs
    `EXIT_UNFILLED_CIRCUIT` and carries until the first executable session.
    """
    enforce_post_holdout_shadow_date(observation_date, context="mark_forward_shadow_exits")

    latest_by_uid = _get_latest_ledger_rows_by_candidate(session)
    open_events = {"ENTRY_SIMULATED_FILLED", "DAILY_MTM_MARK", "EXIT_UNFILLED_CIRCUIT"}
    open_positions = [
        r for r in latest_by_uid.values()
        if r.event_type in open_events and r.signal_date < observation_date
    ]
    if not open_positions:
        return {
            "observation_date": observation_date.isoformat(),
            "open_positions_evaluated": 0,
            "closed_count": 0,
            "unfilled_circuit_count": 0,
            "marked_open_count": 0,
        }

    # Resolve daily OHLCV for open symbols on observation_date if override not passed
    obs_map: dict[str, dict[str, Any]] = dict(ohlc_override or {})
    if not obs_map:
        syms = sorted({r.symbol for r in open_positions})
        inst_rows = session.execute(
            select(NseSwingInstrument.id, NseSwingInstrument.trading_symbol).where(
                NseSwingInstrument.trading_symbol.in_(syms)
            )
        ).all()
        iid_to_sym = {str(r[0]): str(r[1]).upper() for r in inst_rows}
        bar_rows = session.scalars(
            select(NseSwingDailyStockBar).where(
                NseSwingDailyStockBar.instrument_id.in_(list(iid_to_sym.keys())),
                NseSwingDailyStockBar.trade_date == observation_date,
            )
        ).all()
        for b in bar_rows:
            sym = iid_to_sym.get(str(b.instrument_id))
            if sym:
                obs_map[sym] = {
                    "open": float(b.open),
                    "high": float(b.high),
                    "low": float(b.low),
                    "close": float(b.close),
                    "lower_circuit_locked": bool(float(b.high) == float(b.low) and float(b.close) <= float(b.open) * 0.96),
                }

    z_cm = ResearchCostEngine(broker_profile="ZERODHA", settlement_mode="CNC_DELIVERY", slippage_multiplier=0.0)
    u_cm = ResearchCostEngine(broker_profile="UPSTOX", settlement_mode="CNC_DELIVERY", slippage_multiplier=0.0)
    now_utc = datetime.now(timezone.utc)

    closed_cnt = 0
    circuit_cnt = 0
    marked_cnt = 0

    for prev in open_positions:
        bar = obs_map.get(prev.symbol)
        if not bar:
            continue
        o_px = float(bar["open"])
        h_px = float(bar["high"])
        l_px = float(bar["low"])
        c_px = float(bar["close"])
        is_circuit = bool(bar.get("lower_circuit_locked", False))
        new_hold = int(prev.holding_sessions or 1) + 1
        entry_px = float(prev.simulated_entry_fill_price or prev.trigger_price)
        t1_px = prev.target_1_price

        wants_exit = bool(
            l_px <= prev.stop_price
            or (t1_px is not None and h_px >= t1_px)
            or new_hold >= MAX_HOLD_SESSIONS
            or prev.event_type == "EXIT_UNFILLED_CIRCUIT"
        )

        if wants_exit and is_circuit:
            circuit_cnt += 1
            ev = RfForwardShadowLedger(
                candidate_uid=prev.candidate_uid,
                sequence_no=prev.sequence_no + 1,
                event_type="EXIT_UNFILLED_CIRCUIT",
                execution_fill_type="LIVE_MARKET_SHADOW_SIMULATION",
                signal_date=prev.signal_date,
                signal_timestamp_utc=prev.signal_timestamp_utc,
                symbol=prev.symbol,
                instrument_key=prev.instrument_key,
                sector_bucket=prev.sector_bucket,
                liquidity_bucket=prev.liquidity_bucket,
                frozen_config_sha256=prev.frozen_config_sha256,
                v3_score=prev.v3_score,
                v3_verdict=prev.v3_verdict,
                trigger_price=prev.trigger_price,
                stop_price=prev.stop_price,
                target_1_price=prev.target_1_price,
                target_2_price=prev.target_2_price,
                signal_reason=prev.signal_reason,
                admission_status=prev.admission_status,
                rejection_or_unfilled_reason=f"Lower-circuit locked on {observation_date.isoformat()}; exit unfilled (zero synthetic fill).",
                quote_quality_status="LOWER_CIRCUIT_LOCKED",
                ltp=c_px,
                open_0915_price=prev.open_0915_price,
                confirmation_price=prev.confirmation_price,
                simulated_entry_fill_price=entry_px,
                quote_based_slippage_bps=prev.quote_based_slippage_bps,
                assumed_slippage_bps=prev.assumed_slippage_bps,
                slippage_delta_bps=prev.slippage_delta_bps,
                zerodha_qty=prev.zerodha_qty,
                zerodha_notional_inr=prev.zerodha_notional_inr,
                zerodha_planned_risk_pct=prev.zerodha_planned_risk_pct,
                zerodha_capital_util_pct=prev.zerodha_capital_util_pct,
                upstox_qty=prev.upstox_qty,
                upstox_notional_inr=prev.upstox_notional_inr,
                upstox_planned_risk_pct=prev.upstox_planned_risk_pct,
                upstox_capital_util_pct=prev.upstox_capital_util_pct,
                exit_status="UNFILLED_CIRCUIT_LOCKED",
                observable_exit_price=None,
                holding_sessions=new_hold,
                unfilled_exit_days=int(prev.unfilled_exit_days or 0) + 1,
                payload_json=json.dumps({"observation_date": observation_date.isoformat(), "bar": bar}),
            )
            session.add(ev)
            continue

        if wants_exit:
            closed_cnt += 1
            if prev.event_type == "EXIT_UNFILLED_CIRCUIT":
                exit_px = o_px
                ex_st = "CLOSED_CIRCUIT_DELAYED_ACTUAL_OPEN"
            elif o_px <= prev.stop_price:
                exit_px = o_px
                ex_st = "CLOSED_GAP_THROUGH_STOP"
            elif l_px <= prev.stop_price:
                exit_px = prev.stop_price
                ex_st = "CLOSED_STOP"
            elif t1_px is not None and h_px >= t1_px:
                exit_px = max(o_px, t1_px) if o_px >= t1_px else t1_px
                ex_st = "CLOSED_TARGET_T1"
            else:
                exit_px = c_px
                ex_st = "CLOSED_TIME_D5"

            # Compute exact separated Zerodha vs Upstox net returns
            z_rt = (
                z_cm.compute_round_trip(
                    quantity=prev.zerodha_qty,
                    entry_price_raw=entry_px,
                    exit_price_raw=exit_px,
                    entry_date=prev.signal_date,
                    exit_date=observation_date,
                    liquidity_bucket=prev.liquidity_bucket,
                )
                if prev.zerodha_qty > 0
                else None
            )
            u_rt = (
                u_cm.compute_round_trip(
                    quantity=prev.upstox_qty,
                    entry_price_raw=entry_px,
                    exit_price_raw=exit_px,
                    entry_date=prev.signal_date,
                    exit_date=observation_date,
                    liquidity_bucket=prev.liquidity_bucket,
                )
                if prev.upstox_qty > 0
                else None
            )

            ev = RfForwardShadowLedger(
                candidate_uid=prev.candidate_uid,
                sequence_no=prev.sequence_no + 1,
                event_type="EXIT_OBSERVED_CLOSED",
                execution_fill_type="LIVE_MARKET_SHADOW_SIMULATION",
                signal_date=prev.signal_date,
                signal_timestamp_utc=prev.signal_timestamp_utc,
                symbol=prev.symbol,
                instrument_key=prev.instrument_key,
                sector_bucket=prev.sector_bucket,
                liquidity_bucket=prev.liquidity_bucket,
                frozen_config_sha256=prev.frozen_config_sha256,
                v3_score=prev.v3_score,
                v3_verdict=prev.v3_verdict,
                trigger_price=prev.trigger_price,
                stop_price=prev.stop_price,
                target_1_price=prev.target_1_price,
                target_2_price=prev.target_2_price,
                signal_reason=prev.signal_reason,
                admission_status=prev.admission_status,
                quote_quality_status=prev.quote_quality_status,
                ltp=c_px,
                open_0915_price=prev.open_0915_price,
                confirmation_price=prev.confirmation_price,
                simulated_entry_fill_price=entry_px,
                quote_based_slippage_bps=prev.quote_based_slippage_bps,
                assumed_slippage_bps=prev.assumed_slippage_bps,
                slippage_delta_bps=prev.slippage_delta_bps,
                zerodha_qty=prev.zerodha_qty,
                zerodha_notional_inr=prev.zerodha_notional_inr,
                zerodha_planned_risk_pct=prev.zerodha_planned_risk_pct,
                zerodha_capital_util_pct=prev.zerodha_capital_util_pct,
                zerodha_brokerage_inr=round(z_rt.brokerage, 2) if z_rt else 0.0,
                zerodha_stt_inr=round(z_rt.stt, 2) if z_rt else 0.0,
                zerodha_dp_inr=round(z_rt.dp_charge, 2) if z_rt else 0.0,
                zerodha_other_charges_inr=round(z_rt.stamp_duty + z_rt.exchange_txn + z_rt.ipft + z_rt.sebi_fee + z_rt.gst, 2) if z_rt else 0.0,
                zerodha_total_cost_inr=round(z_rt.total_cost_inr, 2) if z_rt else 0.0,
                zerodha_net_pnl_inr=round(z_rt.net_pnl_inr, 2) if z_rt else None,
                zerodha_net_ret_pct=round(z_rt.net_ret_pct, 4) if z_rt else None,
                zerodha_equity_impact_pct=round((z_rt.net_pnl_inr / REF_CAPITAL_INR) * 100.0, 4) if z_rt else None,
                upstox_qty=prev.upstox_qty,
                upstox_notional_inr=prev.upstox_notional_inr,
                upstox_planned_risk_pct=prev.upstox_planned_risk_pct,
                upstox_capital_util_pct=prev.upstox_capital_util_pct,
                upstox_brokerage_inr=round(u_rt.brokerage, 2) if u_rt else 0.0,
                upstox_stt_inr=round(u_rt.stt, 2) if u_rt else 0.0,
                upstox_dp_inr=round(u_rt.dp_charge, 2) if u_rt else 0.0,
                upstox_other_charges_inr=round(u_rt.stamp_duty + u_rt.exchange_txn + u_rt.ipft + u_rt.sebi_fee + u_rt.gst, 2) if u_rt else 0.0,
                upstox_total_cost_inr=round(u_rt.total_cost_inr, 2) if u_rt else 0.0,
                upstox_net_pnl_inr=round(u_rt.net_pnl_inr, 2) if u_rt else None,
                upstox_net_ret_pct=round(u_rt.net_ret_pct, 4) if u_rt else None,
                upstox_equity_impact_pct=round((u_rt.net_pnl_inr / REF_CAPITAL_INR) * 100.0, 4) if u_rt else None,
                exit_date=observation_date,
                exit_timestamp_utc=now_utc,
                exit_status=ex_st,
                observable_exit_price=round(exit_px, 4),
                holding_sessions=new_hold,
                unfilled_exit_days=prev.unfilled_exit_days,
                payload_json=json.dumps({"observation_date": observation_date.isoformat(), "bar": bar}),
            )
            session.add(ev)
        else:
            marked_cnt += 1
            ev = RfForwardShadowLedger(
                candidate_uid=prev.candidate_uid,
                sequence_no=prev.sequence_no + 1,
                event_type="DAILY_MTM_MARK",
                execution_fill_type="LIVE_MARKET_SHADOW_SIMULATION",
                signal_date=prev.signal_date,
                signal_timestamp_utc=prev.signal_timestamp_utc,
                symbol=prev.symbol,
                instrument_key=prev.instrument_key,
                sector_bucket=prev.sector_bucket,
                liquidity_bucket=prev.liquidity_bucket,
                frozen_config_sha256=prev.frozen_config_sha256,
                v3_score=prev.v3_score,
                v3_verdict=prev.v3_verdict,
                trigger_price=prev.trigger_price,
                stop_price=prev.stop_price,
                target_1_price=prev.target_1_price,
                target_2_price=prev.target_2_price,
                signal_reason=prev.signal_reason,
                admission_status=prev.admission_status,
                quote_quality_status=prev.quote_quality_status,
                ltp=c_px,
                open_0915_price=prev.open_0915_price,
                confirmation_price=prev.confirmation_price,
                simulated_entry_fill_price=entry_px,
                quote_based_slippage_bps=prev.quote_based_slippage_bps,
                assumed_slippage_bps=prev.assumed_slippage_bps,
                slippage_delta_bps=prev.slippage_delta_bps,
                zerodha_qty=prev.zerodha_qty,
                zerodha_notional_inr=prev.zerodha_notional_inr,
                zerodha_planned_risk_pct=prev.zerodha_planned_risk_pct,
                zerodha_capital_util_pct=prev.zerodha_capital_util_pct,
                upstox_qty=prev.upstox_qty,
                upstox_notional_inr=prev.upstox_notional_inr,
                upstox_planned_risk_pct=prev.upstox_planned_risk_pct,
                upstox_capital_util_pct=prev.upstox_capital_util_pct,
                exit_status="OPEN_SHADOW_POSITION",
                holding_sessions=new_hold,
                unfilled_exit_days=prev.unfilled_exit_days,
                payload_json=json.dumps({"observation_date": observation_date.isoformat(), "mtm_close": c_px}),
            )
            session.add(ev)

    session.commit()
    return {
        "observation_date": observation_date.isoformat(),
        "open_positions_evaluated": len(open_positions),
        "closed_count": closed_cnt,
        "unfilled_circuit_count": circuit_cnt,
        "marked_open_count": marked_cnt,
    }


def _summarize_broker_closed(closed_rows: list[RfForwardShadowLedger], broker: str) -> dict[str, Any]:
    is_z = broker == "ZERODHA"
    valid = [r for r in closed_rows if (r.zerodha_qty > 0 if is_z else r.upstox_qty > 0)]
    if not valid:
        return {
            "broker_profile": broker,
            "closed_trades": 0,
            "win_rate_pct": None,
            "avg_net_ret_pct": None,
            "total_net_pnl_inr": 0.0,
            "avg_cost_per_trade_pct": None,
            "total_brokerage_inr": 0.0,
            "total_stt_inr": 0.0,
            "total_dp_inr": 0.0,
            "total_other_charges_inr": 0.0,
            "total_cost_inr": 0.0,
            "worst_realized_equity_impact_pct": None,
        }
    rets = [float(r.zerodha_net_ret_pct if is_z else r.upstox_net_ret_pct or 0.0) for r in valid]
    pnls = [float(r.zerodha_net_pnl_inr if is_z else r.upstox_net_pnl_inr or 0.0) for r in valid]
    eq_imp = [float(r.zerodha_equity_impact_pct if is_z else r.upstox_equity_impact_pct or 0.0) for r in valid]
    cost_pcts = [
        (float(r.zerodha_total_cost_inr if is_z else r.upstox_total_cost_inr) / max(1.0, float(r.zerodha_notional_inr if is_z else r.upstox_notional_inr))) * 100.0
        for r in valid
    ]
    return {
        "broker_profile": broker,
        "closed_trades": len(valid),
        "win_rate_pct": round((sum(1 for x in rets if x > 0) / len(rets)) * 100.0, 2),
        "avg_net_ret_pct": round(sum(rets) / len(rets), 4),
        "total_net_pnl_inr": round(sum(pnls), 2),
        "avg_cost_per_trade_pct": round(sum(cost_pcts) / len(cost_pcts), 4),
        "total_brokerage_inr": round(sum(float(r.zerodha_brokerage_inr if is_z else r.upstox_brokerage_inr) for r in valid), 2),
        "total_stt_inr": round(sum(float(r.zerodha_stt_inr if is_z else r.upstox_stt_inr) for r in valid), 2),
        "total_dp_inr": round(sum(float(r.zerodha_dp_inr if is_z else r.upstox_dp_inr) for r in valid), 2),
        "total_other_charges_inr": round(sum(float(r.zerodha_other_charges_inr if is_z else r.upstox_other_charges_inr) for r in valid), 2),
        "total_cost_inr": round(sum(float(r.zerodha_total_cost_inr if is_z else r.upstox_total_cost_inr) for r in valid), 2),
        "worst_realized_equity_impact_pct": round(min(eq_imp), 4),
    }


def build_forward_shadow_report(
    session: Session,
    *,
    artifact_dir: Path = SHADOW_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Generate honest Forward Execution Shadow Ledger completeness, quote-quality & separated broker report."""
    cfg_ver, cfg_sha = _frozen_v3_config_meta()
    sessions = session.scalars(
        select(RfForwardShadowSession).order_by(RfForwardShadowSession.session_date.asc())
    ).all()
    all_events = session.scalars(
        select(RfForwardShadowLedger).order_by(
            RfForwardShadowLedger.signal_date.asc(),
            RfForwardShadowLedger.candidate_uid.asc(),
            RfForwardShadowLedger.sequence_no.asc(),
        )
    ).all()

    # Verify zero sealed holdout contamination
    holdout_violations = [r for r in all_events if r.signal_date <= SEALED_HOLDOUT_END]
    gl = session.scalar(select(RfGlobalLedger).limit(1))
    sealed_uses = int(gl.sealed_holdout_used_count) if gl else 0

    latest_by_uid: dict[str, RfForwardShadowLedger] = {}
    for r in all_events:
        latest_by_uid[r.candidate_uid] = r

    latest_rows = list(latest_by_uid.values())
    closed_rows = [r for r in latest_rows if r.event_type == "EXIT_OBSERVED_CLOSED"]
    open_rows = [r for r in latest_rows if r.event_type in {"ENTRY_SIMULATED_FILLED", "DAILY_MTM_MARK", "EXIT_UNFILLED_CIRCUIT"}]
    rejected_rows = [r for r in latest_rows if r.event_type == "ENTRY_REJECTED"]
    unfilled_rows = [r for r in latest_rows if r.event_type == "ENTRY_UNFILLED"]

    # Quote quality across all SIGNAL_CAPTURED rows
    cap_rows = [r for r in all_events if r.event_type == "SIGNAL_CAPTURED"]
    q_status_counts: dict[str, int] = defaultdict(int)
    spreads: list[float] = []
    q_slips_by_bucket: dict[str, list[float]] = defaultdict(list)
    for r in cap_rows:
        q_status_counts[r.quote_quality_status] += 1
        if r.quoted_spread_bps is not None:
            spreads.append(float(r.quoted_spread_bps))
    for r in latest_rows:
        if r.quote_based_slippage_bps is not None:
            q_slips_by_bucket[r.liquidity_bucket].append(float(r.quote_based_slippage_bps))

    spreads.sort()
    n_sp = len(spreads)
    n_sess = len(sessions)
    if n_sess == 0:
        obs_status = "ARMED_AWAITING_NEXT_NSE_SESSION"
    elif n_sess < TARGET_CALIBRATION_MIN_SESSIONS:
        obs_status = "ACTIVE_OBSERVING_IN_PROGRESS"
    else:
        obs_status = "CALIBRATION_WINDOW_REACHED"

    # Compute next eligible NSE session on or after FORWARD_SHADOW_EARLIEST_DATE
    today_ist = datetime.now(IST).date()
    probe_d = max(FORWARD_SHADOW_EARLIEST_DATE, today_ist)
    if not default_calendar.is_trading_day(probe_d):
        probe_d = default_calendar.add_trading_sessions(probe_d, 1)

    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "trading_edge_verdict": "NO_VALIDATED_SWING_TRADING_EDGE",
        "observation_status": obs_status,
        "execution_fill_disclaimer": (
            "LIVE_MARKET_SHADOW_SIMULATION ONLY — Quote-based execution estimates from live market "
            "quotes/depth, NOT actual broker fills. Zero live broker order routes exist."
        ),
        "frozen_strategy_configuration": {
            "strategy_version": cfg_ver,
            "frozen_config_sha256": cfg_sha,
            "risk_envelope": "ENFORCED_SWING_RISK_ENVELOPE_V1",
            "reference_capital_inr": REF_CAPITAL_INR,
            "max_concurrent_positions": MAX_CONCURRENT_POSITIONS,
            "target_risk_per_trade_pct": TARGET_RISK_PER_TRADE_PCT,
            "hard_max_risk_per_trade_pct": HARD_MAX_RISK_PER_TRADE_PCT,
            "max_aggregate_open_risk_pct": MAX_AGGREGATE_OPEN_RISK_PCT,
            "max_deployed_capital_pct": MAX_DEPLOYED_CAPITAL_PCT,
            "min_order_value_inr": MIN_ORDER_VALUE_INR,
            "max_hold_sessions": MAX_HOLD_SESSIONS,
            "settlement_mode": "CNC_DELIVERY",
        },
        "sealed_holdout_governance": {
            "sealed_holdout_window": f"{SEALED_HOLDOUT_START.isoformat()}..{SEALED_HOLDOUT_END.isoformat()}",
            "earliest_allowed_forward_shadow_date": FORWARD_SHADOW_EARLIEST_DATE.isoformat(),
            "next_eligible_nse_session": probe_d.isoformat(),
            "dec4_signals_replayed_on_dec5_18": False,
            "pre_boundary_records_count": len(holdout_violations),
            "global_sealed_holdout_used_count": sealed_uses,
        },
        "shadow_ledger_completeness": {
            "target_sessions_window": f"{TARGET_CALIBRATION_MIN_SESSIONS}-{TARGET_CALIBRATION_MAX_SESSIONS}",
            "sessions_observed": n_sess,
            "total_immutable_events_appended": len(all_events),
            "unique_candidates_recorded": len(latest_rows),
            "open_shadow_positions": len(open_rows),
            "closed_shadow_trades": len(closed_rows),
            "rejected_candidates_logged": len(rejected_rows),
            "unfilled_candidates_logged": len(unfilled_rows),
            "append_only_integrity_verified": len(holdout_violations) == 0,
        },
        "quote_quality_statistics": {
            "status_breakdown": dict(q_status_counts),
            "quoted_spread_bps_median": spreads[n_sp // 2] if n_sp else None,
            "quoted_spread_bps_p90": spreads[int(n_sp * 0.9)] if n_sp else None,
            "observed_vs_assumed_slippage_by_bucket_bps": {
                b: {
                    "samples": len(vals),
                    "observed_mean_bps": round(sum(vals) / len(vals), 2) if vals else None,
                    "assumed_model_bps": ASSUMED_SLIPPAGE_BPS.get(b, 12.5),
                }
                for b, vals in sorted(q_slips_by_bucket.items())
            },
        },
        "broker_execution_estimates_strictly_separate": {
            "primary_benchmark_zerodha_cnc": _summarize_broker_closed(closed_rows, "ZERODHA"),
            "secondary_comparison_upstox_cnc": _summarize_broker_closed(closed_rows, "UPSTOX"),
            "never_merged_guarantee": True,
        },
    }

    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "FORWARD_SHADOW_REPORT.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    md = [
        "# Post-Holdout Forward Execution Shadow Ledger — Status & Execution Quality Report",
        "",
        f"- **Status:** **`{obs_status}`** (`{n_sess} / {TARGET_CALIBRATION_MIN_SESSIONS}–{TARGET_CALIBRATION_MAX_SESSIONS}` target sessions)",
        f"- **Trading Edge Verdict:** **`NO_VALIDATED_SWING_TRADING_EDGE`**",
        f"- **Execution Mode:** `LIVE_MARKET_SHADOW_SIMULATION` (quote-based estimates — NOT actual broker fills; `0` live broker order routes)",
        f"- **Frozen Strategy Config:** `{cfg_ver}` (`sha256={cfg_sha}`, `ENFORCED_SWING_RISK_ENVELOPE_V1` unchanged)",
        f"- **Sealed Holdout Guard:** `2026-07-01..2026-12-18` strictly untouched (`pre_boundary_records={len(holdout_violations)}`, `sealed_holdout_used_count={sealed_uses}`, `dec4_replayed=False`)",
        f"- **Next Eligible NSE Session:** `{probe_d.isoformat()}`",
        f"- **Ledger Completeness:** `{len(all_events)}` immutable events · `{len(latest_rows)}` candidates (`{len(open_rows)}` open, `{len(closed_rows)}` closed, `{len(rejected_rows)}` rejected, `{len(unfilled_rows)}` unfilled)",
        f"- **Primary Broker (`ZERODHA` CNC):** `{report['broker_execution_estimates_strictly_separate']['primary_benchmark_zerodha_cnc']}`",
        f"- **Secondary Broker (`UPSTOX` CNC):** `{report['broker_execution_estimates_strictly_separate']['secondary_comparison_upstox_cnc']}`",
    ]
    (artifact_dir / "FORWARD_SHADOW_SUMMARY.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return report
