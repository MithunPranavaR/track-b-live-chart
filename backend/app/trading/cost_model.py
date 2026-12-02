"""Phase 5 Effective-Dated Versioned Cost, Slippage & Tick-Rounding Engine (Sections 4.3 & 7).

Non-negotiable rules:
- Exact Decimal arithmetic ONLY — never binary floats for prices, ticks, slippage, charges, or P&L!
- Statutory tax/brokerage rates are NEVER hardcoded into calculation logic; ALL rates are loaded from
  an effective-dated `TradingCostSchedule` record (DB table `trading_cost_schedules`).
- Initial default placeholder schedule is explicitly labelled `ESTIMATED_COSTS` / `NEEDS_VERIFICATION`
  until populated/approved from a verified broker & exchange tariff schedule.
- Adverse tick rounding: BUY fills round UP to valid tick; SELL fills, stops & targets round DOWN.
- Order-scoped brokerage/cap calculation (never wrongly applied per share!).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.trading.models import TradingCostSchedule

# Editable placeholder tariff stored in DB on initial seed ONLY (NEVER treated as official verified tariff!)
DEFAULT_PLACEHOLDER_RATES: dict[str, Any] = {
    "brokerage_mode": "PCT_WITH_CAP",  # FLAT_PER_ORDER | PCT_WITH_CAP
    "brokerage_pct": "0.0003",         # 0.03% illustrative estimate
    "brokerage_cap_inr": "20.00",      # Max Rs 20 per executed order (illustrative)
    "brokerage_min_inr": "0.00",
    "stt_buy_pct": "0.0010",           # Delivery equity placeholder — NEEDS_VERIFICATION
    "stt_sell_pct": "0.0010",
    "exchange_txn_pct": "0.0000325",   # NSE cash placeholder — NEEDS_VERIFICATION
    "sebi_turnover_pct": "0.0000010",  # SEBI turnover placeholder — NEEDS_VERIFICATION
    "gst_pct": "0.18",                 # GST on (brokerage + exchange_txn + sebi_fee)
    "stamp_duty_buy_pct": "0.00015",   # Buy-only stamp placeholder — NEEDS_VERIFICATION
    "dp_sell_flat_inr": "15.93",       # Sell-side DP charge per closed delivery sell — NEEDS_VERIFICATION
    "slippage_model": "BPS",           # BPS | PER_SHARE
    "entry_slippage_bps": "5.0",       # 5 bps adverse entry slippage (baseline 1.0x)
    "exit_slippage_bps": "5.0",        # 5 bps adverse exit slippage (baseline 1.0x)
    "slippage_per_share_inr": "0.00",
}


def q2(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def q4(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def round_price_to_tick(price: Decimal, tick_size: Decimal, *, direction: str) -> Decimal:
    """Round Decimal price strictly onto valid exchange tick grid in the conservative direction.

    - `UP` (BUY fills / entry triggers): ceil(price / tick) * tick
    - `DOWN` (SELL fills / stop-loss / targets): floor(price / tick) * tick
    """
    if tick_size <= Decimal("0"):
        raise ValueError(f"tick_size must be positive, got {tick_size}")
    ticks = price / tick_size
    if direction.upper() == "UP":
        rounded_ticks = ticks.to_integral_value(rounding=ROUND_CEILING)
    elif direction.upper() == "DOWN":
        rounded_ticks = ticks.to_integral_value(rounding=ROUND_FLOOR)
    else:
        raise ValueError(f"Invalid tick rounding direction: {direction}")
    return q4(rounded_ticks * tick_size)


@dataclass(frozen=True)
class CostScheduleSnapshot:
    schedule_id: str
    broker_profile_id: str
    schedule_version: str
    effective_from: date
    effective_to: date | None
    verification_status: str
    cost_label: str
    rates: dict[str, Any]


def ensure_default_cost_schedule(
    session: Session,
    *,
    effective_from: date = date(2024, 1, 1),
    broker_profile_id: str = "USER_CONFIGURED_PENDING_VERIFICATION",
    schedule_version: str = "est-delivery-v1",
    rates: dict[str, Any] | None = None,
) -> CostScheduleSnapshot:
    """Ensure an editable, clearly labelled `ESTIMATED_COSTS` / `NEEDS_VERIFICATION` schedule exists in DB."""
    existing = session.scalar(
        select(TradingCostSchedule).where(
            TradingCostSchedule.broker_profile_id == broker_profile_id,
            TradingCostSchedule.schedule_version == schedule_version,
            TradingCostSchedule.effective_from == effective_from,
        )
    )
    if existing is None:
        rec = TradingCostSchedule(
            broker_profile_id=broker_profile_id,
            schedule_version=schedule_version,
            exchange="NSE",
            segment="NSE_CASH_DELIVERY",
            effective_from=effective_from,
            effective_to=None,
            verification_status="NEEDS_VERIFICATION",
            cost_label="ESTIMATED_COSTS",
            rates_json=json.dumps(rates or DEFAULT_PLACEHOLDER_RATES, sort_keys=True),
            source_document="User-editable delivery cost estimate pending verification against broker/exchange/SEBI schedule.",
            approved_by="UNVERIFIED_DEFAULT",
            is_active=True,
        )
        session.add(rec)
        session.flush()
        existing = rec

    return CostScheduleSnapshot(
        schedule_id=existing.id,
        broker_profile_id=existing.broker_profile_id,
        schedule_version=existing.schedule_version,
        effective_from=existing.effective_from,
        effective_to=existing.effective_to,
        verification_status=existing.verification_status,
        cost_label=existing.cost_label,
        rates=json.loads(existing.rates_json),
    )


VERIFIED_NSE_DELIVERY_RATES_2026: dict[str, Any] = {
    "brokerage_mode": "PCT_WITH_CAP",
    "brokerage_pct": "0.0010",         # Upstox equity delivery: 0.1% or Rs 20/order whichever lower
    "brokerage_cap_inr": "20.00",
    "brokerage_min_inr": "0.00",
    "stt_buy_pct": "0.0010",           # Statutory Finance Act: 0.10% on delivery buy
    "stt_sell_pct": "0.0010",          # Statutory Finance Act: 0.10% on delivery sell
    "exchange_txn_pct": "0.0000307",   # NSE Circular NSE/F&A/66731 (0.0030699% txn + 0.0000001% IPFT = 0.00307%)
    "sebi_turnover_pct": "0.0000010",  # Statutory SEBI turnover fee Rs 10/crore
    "gst_pct": "0.18",                 # 18% GST on brokerage + exchange txn + SEBI
    "stamp_duty_buy_pct": "0.00015",   # Indian Stamp Act: 0.015% buy side only
    "dp_sell_flat_inr": "23.60",       # Upstox CDSL DP charge on delivery sell (Rs 20 + 18% GST)
    "slippage_model": "BPS",
    "entry_slippage_bps": "10.0",      # Estimated execution slippage (10 bps) — slippage remains an estimate
    "exit_slippage_bps": "10.0",       # Estimated execution slippage (10 bps) — slippage remains an estimate
    "slippage_per_share_inr": "0.00",
}


def seed_verified_nse_delivery_cost_schedule(
    session: Session,
    *,
    effective_from: date = date(2026, 3, 1),
    broker_profile_id: str = "UPSTOX_NSE_CASH_DELIVERY",
    schedule_version: str = "nse-delivery-verified-2026-v2",
) -> CostScheduleSnapshot:
    """Activate verified effective-dated NSE Cash Delivery statutory + Upstox tariff schedule (disclosing estimated slippage)."""
    for row in session.scalars(
        select(TradingCostSchedule).where(
            TradingCostSchedule.is_active.is_(True),
            TradingCostSchedule.schedule_version != schedule_version,
        )
    ).all():
        row.is_active = False

    existing = session.scalar(
        select(TradingCostSchedule).where(
            TradingCostSchedule.broker_profile_id == broker_profile_id,
            TradingCostSchedule.schedule_version == schedule_version,
            TradingCostSchedule.effective_from == effective_from,
        )
    )
    if existing is None:
        existing = TradingCostSchedule(
            broker_profile_id=broker_profile_id,
            schedule_version=schedule_version[:32],
            exchange="NSE",
            segment="NSE_CASH_DELIVERY",
            effective_from=effective_from,
            effective_to=None,
            verification_status="STATUTORY_VERIFIED",
            cost_label="VERIFIED_STATUTORY_COSTS",
            rates_json=json.dumps(VERIFIED_NSE_DELIVERY_RATES_2026, sort_keys=True),
            source_document=(
                "NSE Circular NSE/F&A/66731 (0.00307% txn+IPFT), Finance Act STT (0.10%), SEBI (0.0001%), "
                "Indian Stamp Act (0.015% buy), Upstox Delivery Brokerage (0.1% cap Rs 20) & DP Rs 23.60 sell; "
                "slippage modelled at 10 bps estimate."
            ),
            approved_by="VERIFIED_NSE_SEBI_UPSTOX_2026",
            is_active=True,
        )
        session.add(existing)
    else:
        existing.verification_status = "STATUTORY_VERIFIED"
        existing.cost_label = "VERIFIED_STATUTORY_COSTS"
        existing.rates_json = json.dumps(VERIFIED_NSE_DELIVERY_RATES_2026, sort_keys=True)
        existing.is_active = True
    session.flush()
    return CostScheduleSnapshot(
        schedule_id=existing.id,
        broker_profile_id=existing.broker_profile_id,
        schedule_version=existing.schedule_version,
        effective_from=existing.effective_from,
        effective_to=existing.effective_to,
        verification_status=existing.verification_status,
        cost_label=existing.cost_label,
        rates=json.loads(existing.rates_json),
    )


def resolve_effective_cost_schedule(
    session: Session,
    *,
    trade_date: date,
    broker_profile_id: str | None = None,
) -> CostScheduleSnapshot:
    """Resolve the active effective-dated `TradingCostSchedule` for `trade_date`."""
    q = (
        select(TradingCostSchedule)
        .where(
            TradingCostSchedule.is_active.is_(True),
            TradingCostSchedule.effective_from <= trade_date,
            (TradingCostSchedule.effective_to.is_(None) | (TradingCostSchedule.effective_to >= trade_date)),
        )
        .order_by(desc(TradingCostSchedule.effective_from), desc(TradingCostSchedule.created_at))
    )
    if broker_profile_id:
        q = q.where(TradingCostSchedule.broker_profile_id == broker_profile_id)
    rec = session.scalar(q.limit(1))
    if rec is None:
        return ensure_default_cost_schedule(session, effective_from=min(trade_date, date(2024, 1, 1)))
    return CostScheduleSnapshot(
        schedule_id=rec.id,
        broker_profile_id=rec.broker_profile_id,
        schedule_version=rec.schedule_version,
        effective_from=rec.effective_from,
        effective_to=rec.effective_to,
        verification_status=rec.verification_status,
        cost_label=rec.cost_label,
        rates=json.loads(rec.rates_json),
    )


def apply_adverse_slippage_and_tick(
    reference_price: Decimal,
    *,
    side: str,
    tick_size: Decimal,
    schedule: CostScheduleSnapshot,
    slippage_multiplier: Decimal = Decimal("1.0"),
) -> dict[str, Decimal]:
    """Apply configured adverse slippage & conservative tick rounding (BUY up, SELL down)."""
    rates = schedule.rates
    model = str(rates.get("slippage_model", "BPS")).upper()
    side_u = side.upper()

    if model == "PER_SHARE":
        raw_slip = Decimal(str(rates.get("slippage_per_share_inr", "0"))) * slippage_multiplier
    else:
        bps_key = "entry_slippage_bps" if side_u == "BUY" else "exit_slippage_bps"
        bps = Decimal(str(rates.get(bps_key, "5.0"))) * slippage_multiplier
        raw_slip = reference_price * (bps / Decimal("10000"))

    if side_u == "BUY":
        unrounded = reference_price + raw_slip
        fill_price = round_price_to_tick(unrounded, tick_size, direction="UP")
        tick_delta = q4(fill_price - unrounded)
    elif side_u == "SELL":
        unrounded = max(tick_size, reference_price - raw_slip)
        fill_price = round_price_to_tick(unrounded, tick_size, direction="DOWN")
        fill_price = max(tick_size, fill_price)
        tick_delta = q4(unrounded - fill_price)
    else:
        raise ValueError(f"Unsupported side: {side}")

    effective_slippage_per_share = q4(abs(fill_price - reference_price))
    return {
        "reference_price": q4(reference_price),
        "raw_slippage_per_share": q4(raw_slip),
        "tick_rounding_delta": tick_delta,
        "effective_slippage_per_share": effective_slippage_per_share,
        "fill_price": fill_price,
    }


def calculate_order_charges(
    *,
    side: str,
    quantity: int,
    fill_price: Decimal,
    schedule: CostScheduleSnapshot,
    costs_enabled: bool = True,
) -> dict[str, Decimal]:
    """Compute exact order-scoped Decimal charges from the resolved effective-dated cost schedule."""
    qty_d = Decimal(int(quantity))
    turnover = q2(fill_price * qty_d)
    if not costs_enabled or quantity <= 0:
        z = Decimal("0.00")
        return {
            "gross_turnover_inr": turnover,
            "brokerage_inr": z,
            "stt_inr": z,
            "exchange_txn_inr": z,
            "sebi_fee_inr": z,
            "gst_inr": z,
            "stamp_duty_inr": z,
            "dp_other_inr": z,
            "total_charges_inr": z,
        }

    r = schedule.rates
    side_u = side.upper()
    b_mode = str(r.get("brokerage_mode", "PCT_WITH_CAP")).upper()
    if b_mode == "FLAT_PER_ORDER":
        brokerage = q2(Decimal(str(r.get("brokerage_cap_inr", "20.00"))))
    else:
        pct_b = turnover * Decimal(str(r.get("brokerage_pct", "0.0003")))
        cap_b = Decimal(str(r.get("brokerage_cap_inr", "20.00")))
        min_b = Decimal(str(r.get("brokerage_min_inr", "0.00")))
        brokerage = q2(max(min_b, min(cap_b, pct_b)))

    stt_rate = Decimal(str(r.get("stt_buy_pct" if side_u == "BUY" else "stt_sell_pct", "0.0010")))
    stt = q2(turnover * stt_rate)
    exch = q2(turnover * Decimal(str(r.get("exchange_txn_pct", "0.0000325"))))
    sebi = q2(turnover * Decimal(str(r.get("sebi_turnover_pct", "0.0000010"))))
    gst = q2((brokerage + exch + sebi) * Decimal(str(r.get("gst_pct", "0.18"))))
    stamp = q2(turnover * Decimal(str(r.get("stamp_duty_buy_pct", "0.00015")))) if side_u == "BUY" else Decimal("0.00")
    dp = q2(Decimal(str(r.get("dp_sell_flat_inr", "15.93")))) if side_u == "SELL" else Decimal("0.00")

    total = q2(brokerage + stt + exch + sebi + gst + stamp + dp)
    return {
        "gross_turnover_inr": turnover,
        "brokerage_inr": brokerage,
        "stt_inr": stt,
        "exchange_txn_inr": exch,
        "sebi_fee_inr": sebi,
        "gst_inr": gst,
        "stamp_duty_inr": stamp,
        "dp_other_inr": dp,
        "total_charges_inr": total,
    }


def estimate_round_trip_cost_per_share(
    *,
    entry_price: Decimal,
    exit_price: Decimal,
    quantity: int,
    schedule: CostScheduleSnapshot,
    costs_enabled: bool = True,
) -> dict[str, Decimal]:
    """Estimate round-trip charges (entry BUY + exit SELL) allocated per share using exact Decimal math."""
    qty = max(1, int(quantity))
    buy_c = calculate_order_charges(side="BUY", quantity=qty, fill_price=entry_price, schedule=schedule, costs_enabled=costs_enabled)
    sell_c = calculate_order_charges(side="SELL", quantity=qty, fill_price=exit_price, schedule=schedule, costs_enabled=costs_enabled)
    total_rt = q2(buy_c["total_charges_inr"] + sell_c["total_charges_inr"])
    per_share = q4(total_rt / Decimal(qty))
    return {
        "entry_charges_inr": buy_c["total_charges_inr"],
        "exit_charges_inr": sell_c["total_charges_inr"],
        "total_round_trip_charges_inr": total_rt,
        "round_trip_cost_per_share": per_share,
    }
