"""Authoritative Portfolio-Level Allocator & Intelligent Stock Selection Engine.

Implements systematic capital allocation across eligible NSE equities:
- User-configured portfolio capital (₹1L, ₹2.5L, ₹5L, ₹10L, custom)
- Configurable target stock count & maximum position limits
- Deduplication across multiple strategies with deterministic conflict resolution
- Multi-constraint integer share sizing (Risk budget 0.5%, Single stock 15%, Sector 30%, ADV 1%)
- Sequential capital recalculation (cash reservation, sector exposure, aggregate risk)
- Dynamic portfolio sizing: Never forces purchases; remains in cash when no setups qualify.
"""
from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from app.services.swing.cost_model import DeliveryCostModel
from app.services.swing.risk_engine import PositionSizeResult, SwingRiskEngine
from app.services.swing.strategies import StrategyRole, SwingSignal

logger = logging.getLogger("market_lab.swing.allocator")


class HoldingPeriodMode(str, Enum):
    STRATEGY_DEFINED = "STRATEGY_DEFINED"
    USER_DEFINED = "USER_DEFINED"
    EARLIER_OF_BOTH = "EARLIER_OF_BOTH"


@dataclass
class PortfolioConfig:
    portfolio_name: str = "Default Swing Portfolio"
    initial_capital: float = 500000.0  # ₹5 Lakh default
    target_stock_count: int = 5  # Desired simultaneous holdings
    max_stock_count: int = 5  # Maximum allowable simultaneous holdings
    max_holding_sessions: int = 15  # Default 15 trading sessions
    holding_period_mode: HoldingPeriodMode = HoldingPeriodMode.EARLIER_OF_BOTH
    risk_per_trade_pct: float = 0.005  # 0.50% capital at risk
    max_single_stock_pct: float = 0.15  # 15% max single stock
    max_sector_pct: float = 0.30  # 30% max sector
    max_aggregate_risk_pct: float = 0.03  # 3.0% max total open risk
    max_adv_participation_pct: float = 0.01  # 1.0% of 20-day ADV
    max_stop_distance_pct: float = 0.08  # 8% max structural stop distance
    broker_name: str = "UPSTOX"
    auto_paper_execution: bool = True
    enabled_strategies: list[str] = field(default_factory=lambda: [
        "BREAKOUT_VCP",
        "BREAKOUT_DONCHIAN_20D",
        "TREND_EMA_MOMENTUM",
        "MEAN_REV_RSI2_CONNORS",
    ])

    def to_dict(self) -> dict[str, Any]:
        return {
            "portfolio_name": self.portfolio_name,
            "initial_capital": self.initial_capital,
            "target_stock_count": self.target_stock_count,
            "max_stock_count": self.max_stock_count,
            "max_holding_sessions": self.max_holding_sessions,
            "holding_period_mode": self.holding_period_mode.value,
            "risk_per_trade_pct": self.risk_per_trade_pct,
            "max_single_stock_pct": self.max_single_stock_pct,
            "max_sector_pct": self.max_sector_pct,
            "max_aggregate_risk_pct": self.max_aggregate_risk_pct,
            "max_adv_participation_pct": self.max_adv_participation_pct,
            "max_stop_distance_pct": self.max_stop_distance_pct,
            "broker_name": self.broker_name,
            "auto_paper_execution": self.auto_paper_execution,
            "enabled_strategies": self.enabled_strategies,
        }


@dataclass
class SelectedAllocation:
    allocation_id: str
    symbol: str
    instrument_key: str
    strategy_id: str
    strategy_name: str
    quantity: int
    entry_price: float
    stop_loss: float
    target_price: float
    planned_rr: float
    capital_required: float
    estimated_costs: float
    risk_amount: float
    sector: str
    score: float
    reasons: list[str] = field(default_factory=list)
    supporting_strategies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allocation_id": self.allocation_id,
            "symbol": self.symbol,
            "instrument_key": self.instrument_key,
            "strategy_id": self.strategy_id,
            "strategy_name": self.strategy_name,
            "quantity": self.quantity,
            "entry_price": round(self.entry_price, 2),
            "stop_loss": round(self.stop_loss, 2),
            "target_price": round(self.target_price, 2),
            "planned_rr": round(self.planned_rr, 2),
            "capital_required": round(self.capital_required, 2),
            "estimated_costs": round(self.estimated_costs, 2),
            "risk_amount": round(self.risk_amount, 2),
            "sector": self.sector,
            "score": round(self.score, 1),
            "reasons": self.reasons,
            "supporting_strategies": self.supporting_strategies,
        }


@dataclass
class RejectedAllocation:
    symbol: str
    strategy_id: str
    score: float
    binding_constraint: str
    details: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "score": round(self.score, 1),
            "binding_constraint": self.binding_constraint,
            "details": self.details,
        }


@dataclass
class AllocationResult:
    target_stock_count: int
    max_stock_count: int
    selected_allocations: list[SelectedAllocation] = field(default_factory=list)
    rejected_allocations: list[RejectedAllocation] = field(default_factory=list)
    total_capital_committed: float = 0.0
    remaining_unreserved_cash: float = 0.0
    aggregate_risk_committed: float = 0.0
    sector_exposures: dict[str, float] = field(default_factory=dict)
    summary_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_stock_count": self.target_stock_count,
            "max_stock_count": self.max_stock_count,
            "allocated_count": len(self.selected_allocations),
            "rejected_count": len(self.rejected_allocations),
            "total_capital_committed": round(self.total_capital_committed, 2),
            "remaining_unreserved_cash": round(self.remaining_unreserved_cash, 2),
            "aggregate_risk_committed": round(self.aggregate_risk_committed, 2),
            "sector_exposures": {k: round(v, 2) for k, v in self.sector_exposures.items()},
            "summary_message": self.summary_message,
            "selected_allocations": [a.to_dict() for a in self.selected_allocations],
            "rejected_allocations": [r.to_dict() for r in self.rejected_allocations],
        }


class PortfolioAllocator:
    """Selects and allocates eligible stocks deterministically based on available capital and portfolio constraints."""

    def __init__(self, config: PortfolioConfig):
        self.config = config
        self.cost_model = DeliveryCostModel(broker_name=config.broker_name)
        self.risk_engine = SwingRiskEngine(
            risk_per_trade_pct=config.risk_per_trade_pct,
            max_open_positions=config.max_stock_count,
            max_single_stock_allocation_pct=config.max_single_stock_pct,
            max_sector_allocation_pct=config.max_sector_pct,
            max_aggregate_risk_pct=config.max_aggregate_risk_pct,
            max_volume_participation_pct=config.max_adv_participation_pct,
            max_stop_distance_pct=config.max_stop_distance_pct,
        )

    def allocate_candidates(
        self,
        candidates: list[SwingSignal],
        current_equity: float,
        available_cash: float,
        existing_positions: list[dict[str, Any]],
        pending_orders: list[dict[str, Any]],
        sector_map: dict[str, str] | None = None,
        adv_map: dict[str, float] | None = None,
    ) -> AllocationResult:
        """Run intelligent capital allocation over candidate signals.
        
        Evaluates each candidate sequentially, recalculating cash, sector exposure,
        and aggregate risk dynamically after every selection.
        """
        sec_map = sector_map or {}
        a_map = adv_map or {}

        # 1. Existing holdings & commitments
        active_symbols = {p["symbol"] for p in existing_positions if p.get("status") in ("OPEN", "ACTIVE")}
        pending_symbols = {o["symbol"] for o in pending_orders if o.get("status") in ("PENDING", "STAGED")}
        committed_symbols = active_symbols.union(pending_symbols)

        # Existing sector exposures (in INR)
        running_sector_inr: dict[str, float] = {}
        for p in existing_positions:
            if p.get("status") in ("OPEN", "ACTIVE"):
                sec = p.get("sector") or sec_map.get(p["symbol"], "UNCLASSIFIED")
                running_sector_inr[sec] = running_sector_inr.get(sec, 0.0) + (p["quantity"] * p["entry_price"])

        for o in pending_orders:
            if o.get("status") in ("PENDING", "STAGED"):
                sec = o.get("sector") or sec_map.get(o["symbol"], "UNCLASSIFIED")
                running_sector_inr[sec] = running_sector_inr.get(sec, 0.0) + (o["quantity"] * o["requested_price"])

        # Existing aggregate open risk (in INR)
        running_open_risk = 0.0
        for p in existing_positions:
            if p.get("status") in ("OPEN", "ACTIVE"):
                r_share = max(0.0, p["entry_price"] - p.get("stop_loss", 0.0))
                running_open_risk += r_share * p["quantity"]

        for o in pending_orders:
            if o.get("status") in ("PENDING", "STAGED"):
                r_share = max(0.0, o["requested_price"] - o.get("stop_loss", 0.0))
                running_open_risk += r_share * o["quantity"]

        current_total_holdings = len(active_symbols) + len(pending_symbols)
        available_slots = max(0, min(self.config.target_stock_count, self.config.max_stock_count) - current_total_holdings)

        res = AllocationResult(
            target_stock_count=self.config.target_stock_count,
            max_stock_count=self.config.max_stock_count,
            remaining_unreserved_cash=available_cash,
        )

        if not candidates:
            res.summary_message = "No qualifying strategy signals found; portfolio remains safely in cash."
            return res

        # 2. Deduplication & Conflict Resolution
        # Group candidates by symbol
        grouped_by_sym: dict[str, list[SwingSignal]] = {}
        for sig in candidates:
            grouped_by_sym.setdefault(sig.symbol, []).append(sig)

        unique_candidates: list[tuple[SwingSignal, list[str]]] = []
        for sym, sig_list in grouped_by_sym.items():
            if sym in committed_symbols:
                res.rejected_allocations.append(RejectedAllocation(
                    symbol=sym,
                    strategy_id=sig_list[0].strategy_id,
                    score=sig_list[0].score,
                    binding_constraint="ALREADY_IN_PORTFOLIO",
                    details=f"Stock {sym} is already an active holding or pending order",
                ))
                continue

            # Deterministic conflict resolution: highest score wins
            sig_list.sort(key=lambda s: s.score, reverse=True)
            primary_sig = sig_list[0]
            supporting = [s.strategy_id for s in sig_list[1:]]
            unique_candidates.append((primary_sig, supporting))

        # 3. Deterministic Ranking
        unique_candidates.sort(key=lambda item: item[0].score, reverse=True)

        running_cash = available_cash

        # 4. Sequential Allocation Loop
        for sig, supporting_strats in unique_candidates:
            if len(res.selected_allocations) >= available_slots:
                res.rejected_allocations.append(RejectedAllocation(
                    symbol=sig.symbol,
                    strategy_id=sig.strategy_id,
                    score=sig.score,
                    binding_constraint="POSITION_LIMIT_REACHED",
                    details=f"Target stock count ({self.config.target_stock_count}) reached",
                ))
                continue

            sym = sig.symbol
            sec = sec_map.get(sym, "UNCLASSIFIED")
            cur_sec_inr = running_sector_inr.get(sec, 0.0)
            adv = a_map.get(sym, 1000000.0)

            # Calculate position size via risk engine
            current_positions_count = current_total_holdings + len(res.selected_allocations)
            pos_size: PositionSizeResult = self.risk_engine.calculate_position_size(
                portfolio_equity=current_equity,
                available_cash=running_cash,
                entry_price=sig.entry_price,
                stop_price=sig.stop_loss,
                target_price=sig.target_price,
                avg_daily_volume=adv,
                current_open_positions=current_positions_count,
                current_open_risk=running_open_risk,
                current_sector_allocation=cur_sec_inr,
            )

            if not pos_size.approved or pos_size.quantity <= 0:
                binding = "RISK_ENGINE_REJECTED"
                reason_str = pos_size.rejection_reason or ""
                if "Insufficient unreserved cash" in reason_str:
                    binding = "INSUFFICIENT_UNRESERVED_CASH"
                elif "Sector allocation ceiling" in reason_str:
                    binding = "SECTOR_CAP_EXCEEDED"
                elif "single-trade risk budget" in reason_str:
                    binding = "EXCESSIVE_STOP_DISTANCE"
                elif "maximum open positions" in reason_str.lower():
                    binding = "POSITION_LIMIT_REACHED"

                res.rejected_allocations.append(RejectedAllocation(
                    symbol=sym,
                    strategy_id=sig.strategy_id,
                    score=sig.score,
                    binding_constraint=binding,
                    details=reason_str or "Quantity sized to 0 by risk constraints",
                ))
                continue

            # Check capital requirement including estimated entry cost
            est_costs = self.cost_model.calculate_delivery_cost(
                pos_size.quantity, sig.entry_price, sig.entry_price, is_exit=False
            ).total_cost
            total_req = (pos_size.quantity * sig.entry_price) + est_costs

            if total_req > running_cash:
                res.rejected_allocations.append(RejectedAllocation(
                    symbol=sym,
                    strategy_id=sig.strategy_id,
                    score=sig.score,
                    binding_constraint="INSUFFICIENT_UNRESERVED_CASH",
                    details=f"Required ₹{total_req:,.2f} exceeds available unreserved cash ₹{running_cash:,.2f}",
                ))
                continue

            # Check sector cap dynamically
            new_sec_inr = cur_sec_inr + (pos_size.quantity * sig.entry_price)
            if current_equity > 0 and (new_sec_inr / current_equity) > self.config.max_sector_pct:
                res.rejected_allocations.append(RejectedAllocation(
                    symbol=sym,
                    strategy_id=sig.strategy_id,
                    score=sig.score,
                    binding_constraint="SECTOR_CAP_EXCEEDED",
                    details=f"Sector '{sec}' allocation would reach {new_sec_inr/current_equity*100:.1f}% (> {self.config.max_sector_pct*100:.0f}%)",
                ))
                continue

            # Approved & Allocated!
            running_cash -= total_req
            running_sector_inr[sec] = new_sec_inr
            running_open_risk += pos_size.total_risk

            alloc = SelectedAllocation(
                allocation_id=f"ALC_{uuid.uuid4().hex[:8]}",
                symbol=sym,
                instrument_key=sig.instrument_key,
                strategy_id=sig.strategy_id,
                strategy_name=sig.strategy_name,
                quantity=pos_size.quantity,
                entry_price=sig.entry_price,
                stop_loss=sig.stop_loss,
                target_price=sig.target_price,
                planned_rr=sig.planned_rr,
                capital_required=total_req,
                estimated_costs=est_costs,
                risk_amount=pos_size.total_risk,
                sector=sec,
                score=sig.score,
                reasons=sig.reasons,
                supporting_strategies=supporting_strats,
            )
            res.selected_allocations.append(alloc)
            res.total_capital_committed += total_req
            res.aggregate_risk_committed += pos_size.total_risk

        res.remaining_unreserved_cash = running_cash
        res.sector_exposures = running_sector_inr
        res.summary_message = (
            f"Allocated {len(res.selected_allocations)} of {available_slots} target positions "
            f"(Committed ₹{res.total_capital_committed:,.2f}, Remaining Cash ₹{res.remaining_unreserved_cash:,.2f})"
        )
        return res
