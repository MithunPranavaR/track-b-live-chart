"""Cash-Equity Swing Portfolio Risk & Position Sizing Engine.

Enforces integer-share quantities, strict risk-budgeting, portfolio exposure caps,
sector concentration limits, ADV participation limits, and structural stop preservation.
Never silently tightens a structural stop to artificially fit an arbitrary cap.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass
class PositionSizeResult:
    approved: bool
    quantity: int
    entry_price: float
    stop_price: float
    target_price: float
    risk_per_share: float
    total_risk: float
    capital_required: float
    estimated_entry_costs: float
    planned_rr: float
    initial_risk_inr: float = 0.0
    gap_adverse_risk_inr: float = 0.0
    worst_case_gap_risk_note: str = ""
    rejection_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "quantity": self.quantity,
            "entry_price": round(self.entry_price, 2),
            "stop_price": round(self.stop_price, 2),
            "target_price": round(self.target_price, 2),
            "risk_per_share": round(self.risk_per_share, 2),
            "total_risk": round(self.total_risk, 2),
            "capital_required": round(self.capital_required, 2),
            "estimated_entry_costs": round(self.estimated_entry_costs, 2),
            "planned_rr": round(self.planned_rr, 2),
            "initial_risk_inr": round(self.initial_risk_inr, 2),
            "gap_adverse_risk_inr": round(self.gap_adverse_risk_inr, 2),
            "worst_case_gap_risk_note": self.worst_case_gap_risk_note,
            "rejection_reason": self.rejection_reason,
        }


class SwingRiskEngine:
    """Manages risk budget, allocation limits, sector limits, and integer-quantity position sizing."""

    def __init__(
        self,
        risk_per_trade_pct: float = 0.005,  # 0.50% of portfolio equity
        max_open_positions: int = 8,
        max_single_stock_allocation_pct: float = 0.15,  # 15% maximum in single stock
        max_sector_allocation_pct: float = 0.30,  # 30% maximum in one sector
        max_aggregate_risk_pct: float = 0.03,  # 3.0% maximum total open risk
        max_volume_participation_pct: float = 0.01,  # Max 1% of 20-day average volume
        max_stop_distance_pct: float = 0.08,  # Max 8% structural stop distance allowed
        default_target_rr: float = 2.0,
    ):
        self.risk_per_trade_pct = risk_per_trade_pct
        self.max_open_positions = max_open_positions
        self.max_single_stock_allocation_pct = max_single_stock_allocation_pct
        self.max_sector_allocation_pct = max_sector_allocation_pct
        self.max_aggregate_risk_pct = max_aggregate_risk_pct
        self.max_volume_participation_pct = max_volume_participation_pct
        self.max_stop_distance_pct = max_stop_distance_pct
        self.default_target_rr = default_target_rr

    def calculate_position_size(
        self,
        portfolio_equity: float,
        available_cash: float,
        entry_price: float,
        stop_price: float,
        target_price: float | None = None,
        avg_daily_volume: float | None = None,
        current_open_positions: int = 0,
        current_open_risk: float = 0.0,
        current_sector_allocation: float = 0.0,
        reserved_pending_cash: float = 0.0,
    ) -> PositionSizeResult:
        # 1. Validation checks
        if current_open_positions >= self.max_open_positions:
            return PositionSizeResult(
                approved=False,
                quantity=0,
                entry_price=entry_price,
                stop_price=stop_price,
                target_price=target_price or entry_price,
                risk_per_share=0.0,
                total_risk=0.0,
                capital_required=0.0,
                estimated_entry_costs=0.0,
                planned_rr=0.0,
                rejection_reason=f"Max open positions reached ({current_open_positions}/{self.max_open_positions})",
            )

        if entry_price <= 0 or stop_price <= 0:
            return PositionSizeResult(
                approved=False,
                quantity=0,
                entry_price=entry_price,
                stop_price=stop_price,
                target_price=target_price or entry_price,
                risk_per_share=0.0,
                total_risk=0.0,
                capital_required=0.0,
                estimated_entry_costs=0.0,
                planned_rr=0.0,
                rejection_reason="Invalid price specifications (must be > 0)",
            )

        # Long-only rule: stop must be strictly below entry
        if stop_price >= entry_price:
            return PositionSizeResult(
                approved=False,
                quantity=0,
                entry_price=entry_price,
                stop_price=stop_price,
                target_price=target_price or entry_price,
                risk_per_share=0.0,
                total_risk=0.0,
                capital_required=0.0,
                estimated_entry_costs=0.0,
                planned_rr=0.0,
                rejection_reason=f"Stop price ({stop_price:.2f}) must be strictly below entry price ({entry_price:.2f})",
            )

        risk_per_share = entry_price - stop_price
        eff_target = target_price if target_price is not None else (entry_price + (risk_per_share * self.default_target_rr))
        planned_rr = (eff_target - entry_price) / risk_per_share if risk_per_share > 0 else 0.0

        # Structural stop distance check: never silently move stop closer!
        stop_pct = risk_per_share / entry_price
        if stop_pct > self.max_stop_distance_pct:
            return PositionSizeResult(
                approved=False,
                quantity=0,
                entry_price=entry_price,
                stop_price=stop_price,
                target_price=eff_target,
                risk_per_share=risk_per_share,
                total_risk=0.0,
                capital_required=0.0,
                estimated_entry_costs=0.0,
                planned_rr=planned_rr,
                rejection_reason=f"Structural stop distance ({stop_pct * 100:.1f}%) exceeds maximum permitted {self.max_stop_distance_pct * 100:.1f}%. Setup rejected to maintain structural validity.",
            )

        # 2. Risk budget
        risk_budget = portfolio_equity * self.risk_per_trade_pct
        max_allowed_risk = (portfolio_equity * self.max_aggregate_risk_pct) - current_open_risk
        effective_risk_budget = max(0.0, min(risk_budget, max_allowed_risk))

        if effective_risk_budget <= 0:
            return PositionSizeResult(
                approved=False,
                quantity=0,
                entry_price=entry_price,
                stop_price=stop_price,
                target_price=eff_target,
                risk_per_share=risk_per_share,
                total_risk=0.0,
                capital_required=0.0,
                estimated_entry_costs=0.0,
                planned_rr=planned_rr,
                rejection_reason="Portfolio aggregate open risk ceiling reached (3% cap)",
            )

        # 3. Calculate quantity constraints:
        # Effective cash available after reserving for pending orders
        unreserved_cash = max(0.0, available_cash - reserved_pending_cash)

        # Estimate entry transaction cost per share: brokerage + STT + stamp + GST ~ 0.15% + ₹20
        est_cost_per_share = entry_price * 0.0015
        qty_by_risk = math.floor(effective_risk_budget / risk_per_share)
        qty_by_cash = math.floor(max(0.0, unreserved_cash - 25.0) / (entry_price + est_cost_per_share))

        # Single stock limit (15%)
        max_capital_for_stock = portfolio_equity * self.max_single_stock_allocation_pct
        qty_by_stock_alloc = math.floor(max_capital_for_stock / entry_price)

        # Sector limit (30%)
        current_sector_inr = (current_sector_allocation * portfolio_equity) if current_sector_allocation <= 1.0 else current_sector_allocation
        available_sector_capital = max(0.0, (portfolio_equity * self.max_sector_allocation_pct) - current_sector_inr)
        qty_by_sector_alloc = math.floor(available_sector_capital / entry_price)

        candidates = [qty_by_risk, qty_by_cash, qty_by_stock_alloc, qty_by_sector_alloc]

        if avg_daily_volume is not None and avg_daily_volume > 0:
            qty_by_vol = math.floor(avg_daily_volume * self.max_volume_participation_pct)
            candidates.append(qty_by_vol)

        final_qty = max(0, min(candidates))

        if final_qty <= 0:
            reasons: list[str] = []
            if qty_by_cash <= 0:
                reasons.append(f"Insufficient unreserved cash (available: ₹{unreserved_cash:,.0f}, needed: ₹{entry_price:,.0f})")
            if qty_by_risk <= 0:
                reasons.append("Minimum 1 share exceeds single-trade risk budget")
            if qty_by_sector_alloc <= 0:
                reasons.append(f"Sector allocation ceiling reached ({self.max_sector_allocation_pct * 100:.0f}%)")
            return PositionSizeResult(
                approved=False,
                quantity=0,
                entry_price=entry_price,
                stop_price=stop_price,
                target_price=eff_target,
                risk_per_share=risk_per_share,
                total_risk=0.0,
                capital_required=0.0,
                estimated_entry_costs=0.0,
                planned_rr=planned_rr,
                rejection_reason="; ".join(reasons) or "Position sizing returned 0 shares under risk constraints",
            )

        total_risk = final_qty * risk_per_share
        capital_required = final_qty * entry_price
        estimated_entry_costs = 20.0 + (capital_required * 0.0015)  # Delivery brokerage + STT + Stamp Duty + GST
        gap_adverse_risk = total_risk + (capital_required * 0.03)

        # Note: overnight gap risk cannot be prevented by stop orders
        gap_note = f"Planned risk ₹{total_risk:,.0f}. Overnight opening gaps may execute below stop price."

        return PositionSizeResult(
            approved=True,
            quantity=final_qty,
            entry_price=entry_price,
            stop_price=stop_price,
            target_price=eff_target,
            risk_per_share=risk_per_share,
            total_risk=total_risk,
            capital_required=capital_required,
            estimated_entry_costs=estimated_entry_costs,
            planned_rr=planned_rr,
            initial_risk_inr=total_risk,
            gap_adverse_risk_inr=gap_adverse_risk,
            worst_case_gap_risk_note=gap_note,
        )
