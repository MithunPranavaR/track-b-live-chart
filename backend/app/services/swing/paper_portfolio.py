"""Authoritative Cash-Equity Paper Trading & Portfolio Management Engine.

Maintains virtual cash accounting, order lifecycle, position tracking,
session-by-session holding duration, trailing stops, automated exit rules,
and trade journaling with exact statutory delivery cost deductions.
Strictly separates manual orders from strategy-generated Day T -> Day T+1 pending orders.
Zero live broker interactions (pure simulated paper trading).
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from app.services.swing.cost_model import DeliveryCostBreakdown, DeliveryCostModel
from app.services.swing.portfolio_allocator import HoldingPeriodMode, PortfolioConfig, SelectedAllocation
from app.services.swing.strategies import SwingSignal

logger = logging.getLogger("market_lab.swing.paper")


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class PositionStatus(str, Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class OrderSource(str, Enum):
    MANUAL = "MANUAL"
    STRATEGY = "STRATEGY"


@dataclass
class PaperOrder:
    order_id: str
    symbol: str
    instrument_key: str
    action: str  # BUY or SELL
    order_type: str  # MARKET, LIMIT, or DAY_T_PLUS_1_OPEN
    order_source: OrderSource
    quantity: int
    requested_price: float
    day_t_close: float = 0.0
    filled_price: float | None = None
    stop_loss: float = 0.0
    target_price: float = 0.0
    status: OrderStatus = OrderStatus.PENDING
    strategy_id: str = "MANUAL"
    reserved_capital: float = 0.0
    created_at: int = field(default_factory=lambda: int(time.time()))
    filled_at: int | None = None
    sector: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "instrument_key": self.instrument_key,
            "action": self.action,
            "order_type": self.order_type,
            "order_source": self.order_source.value,
            "quantity": self.quantity,
            "requested_price": round(self.requested_price, 2),
            "day_t_close": round(self.day_t_close, 2),
            "filled_price": round(self.filled_price, 2) if self.filled_price else None,
            "stop_loss": round(self.stop_loss, 2),
            "target_price": round(self.target_price, 2),
            "status": self.status.value,
            "strategy_id": self.strategy_id,
            "reserved_capital": round(self.reserved_capital, 2),
            "created_at": self.created_at,
            "filled_at": self.filled_at,
            "sector": self.sector,
            "notes": self.notes,
        }


@dataclass
class PaperPosition:
    position_id: str
    symbol: str
    instrument_key: str
    strategy_id: str
    quantity: int
    entry_price: float
    entry_time: int
    entry_cost: float
    current_price: float
    stop_loss: float
    target_price: float
    highest_price: float
    sector: str = ""
    status: PositionStatus = PositionStatus.OPEN
    unrealized_pnl: float = 0.0
    unrealized_pnl_pct: float = 0.0
    days_held: int = 0
    holding_sessions: int = 0  # Number of completed trading sessions held
    max_holding_sessions: int = 15  # Configured maximum session duration
    entry_session_date: str = ""
    current_session_date: str = ""
    expected_time_exit_date: str = ""
    holding_period_mode: str = "EARLIER_OF_BOTH"
    trailing_stop_history: list[dict[str, Any]] = field(default_factory=list)

    def update_price(self, current_price: float) -> None:
        self.current_price = current_price
        if current_price > self.highest_price:
            self.highest_price = current_price
        gross_value = current_price * self.quantity
        cost_basis = self.entry_price * self.quantity
        self.unrealized_pnl = gross_value - cost_basis
        self.unrealized_pnl_pct = (self.unrealized_pnl / cost_basis * 100.0) if cost_basis > 0 else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "position_id": self.position_id,
            "symbol": self.symbol,
            "instrument_key": self.instrument_key,
            "strategy_id": self.strategy_id,
            "sector": self.sector,
            "quantity": self.quantity,
            "entry_price": round(self.entry_price, 2),
            "entry_time": self.entry_time,
            "entry_cost": round(self.entry_cost, 2),
            "current_price": round(self.current_price, 2),
            "stop_loss": round(self.stop_loss, 2),
            "target_price": round(self.target_price, 2),
            "highest_price": round(self.highest_price, 2),
            "status": self.status.value,
            "unrealized_pnl": round(self.unrealized_pnl, 2),
            "unrealized_pnl_pct": round(self.unrealized_pnl_pct, 2),
            "days_held": self.days_held,
            "holding_sessions": self.holding_sessions,
            "max_holding_sessions": self.max_holding_sessions,
            "entry_session_date": self.entry_session_date,
            "current_session_date": self.current_session_date,
            "expected_time_exit_date": self.expected_time_exit_date,
            "holding_period_mode": self.holding_period_mode,
            "trailing_stop_history": self.trailing_stop_history,
        }


@dataclass
class PaperTradeJournalRecord:
    journal_id: str
    position_id: str
    symbol: str
    instrument_key: str
    strategy_id: str
    quantity: int
    entry_price: float
    entry_time: int
    exit_price: float
    exit_time: int
    exit_reason: str
    gross_pnl: float
    total_costs: float
    net_pnl: float
    return_pct: float
    days_held: int
    holding_sessions: int = 0
    sector: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "journal_id": self.journal_id,
            "position_id": self.position_id,
            "symbol": self.symbol,
            "instrument_key": self.instrument_key,
            "strategy_id": self.strategy_id,
            "quantity": self.quantity,
            "entry_price": round(self.entry_price, 2),
            "entry_time": self.entry_time,
            "exit_price": round(self.exit_price, 2),
            "exit_time": self.exit_time,
            "exit_reason": self.exit_reason,
            "gross_pnl": round(self.gross_pnl, 2),
            "total_costs": round(self.total_costs, 2),
            "net_pnl": round(self.net_pnl, 2),
            "return_pct": round(self.return_pct, 2),
            "days_held": self.days_held,
            "holding_sessions": self.holding_sessions,
            "sector": self.sector,
            "notes": self.notes,
        }


class SwingPaperPortfolio:
    """Cash-equity paper trading portfolio simulator with full statutory cost modeling."""

    def __init__(
        self,
        initial_capital: float = 500000.0,
        broker_name: str = "UPSTOX",
        config: PortfolioConfig | None = None,
    ):
        self.config = config or PortfolioConfig(initial_capital=initial_capital, broker_name=broker_name)
        self.initial_capital = self.config.initial_capital
        self.cash = self.initial_capital
        self.reserved_cash = 0.0
        self.cost_model = DeliveryCostModel(broker_name=self.config.broker_name)
        self.positions: dict[str, PaperPosition] = {}
        self.orders: list[PaperOrder] = []
        self.journal: list[PaperTradeJournalRecord] = []

    @property
    def available_cash(self) -> float:
        """Cash available for new position commitments."""
        return max(0.0, self.cash - self.reserved_cash)

    def total_equity(self) -> float:
        """Current total portfolio equity: Cash + Market Value of open holdings."""
        holdings_val = sum(p.quantity * p.current_price for p in self.positions.values() if p.status == PositionStatus.OPEN)
        return round(self.cash + holdings_val, 2)

    def stage_allocations(
        self,
        allocations: list[SelectedAllocation],
        day_t_close_map: dict[str, float] | None = None,
    ) -> list[PaperOrder]:
        """Stage Day T+1 buy orders from approved allocator selections."""
        c_map = day_t_close_map or {}
        staged_orders = []

        for alloc in allocations:
            order_id = f"ORD_{uuid.uuid4().hex[:8]}"
            t_close = c_map.get(alloc.symbol, alloc.entry_price)
            order = PaperOrder(
                order_id=order_id,
                symbol=alloc.symbol,
                instrument_key=alloc.instrument_key,
                action="BUY",
                order_type="DAY_T_PLUS_1_OPEN",
                order_source=OrderSource.STRATEGY,
                quantity=alloc.quantity,
                requested_price=alloc.entry_price,
                day_t_close=t_close,
                stop_loss=alloc.stop_loss,
                target_price=alloc.target_price,
                strategy_id=alloc.strategy_id,
                reserved_capital=alloc.capital_required,
                sector=alloc.sector,
                notes=f"Staged via Allocator (score: {alloc.score:.1f})",
            )

            if self.available_cash < alloc.capital_required:
                order.status = OrderStatus.REJECTED
                order.notes = f"Insufficient cash (Required ₹{alloc.capital_required:,.2f}, Available ₹{self.available_cash:,.2f})"
            else:
                self.reserved_cash = round(self.reserved_cash + alloc.capital_required, 2)
                order.status = OrderStatus.PENDING

            self.orders.append(order)
            staged_orders.append(order)

        return staged_orders

    def place_manual_order(
        self,
        symbol: str,
        instrument_key: str,
        action: str,  # BUY or SELL
        quantity: int,
        requested_price: float,
        stop_loss: float = 0.0,
        target_price: float = 0.0,
        strategy_id: str = "MANUAL",
        auto_fill: bool = True,
        notes: str = "",
        sector: str = "UNCLASSIFIED",
    ) -> PaperOrder:
        """Place a manual paper order."""
        order_id = f"ORD_MAN_{uuid.uuid4().hex[:8]}"
        order = PaperOrder(
            order_id=order_id,
            symbol=symbol,
            instrument_key=instrument_key,
            action=action.upper(),
            order_type="MARKET",
            order_source=OrderSource.MANUAL,
            quantity=quantity,
            requested_price=requested_price,
            stop_loss=stop_loss,
            target_price=target_price,
            strategy_id=strategy_id,
            sector=sector,
            notes=notes,
        )

        if auto_fill:
            self._fill_order(order, fill_price=requested_price)

        self.orders.append(order)
        return order

    def place_order(self, *args, **kwargs) -> PaperOrder:
        """Convenience alias for backward compatibility."""
        return self.place_manual_order(*args, **kwargs)

    def queue_strategy_order(
        self,
        signal: SwingSignal,
        quantity: int,
        day_t_close: float,
        sector: str = "UNCLASSIFIED",
    ) -> PaperOrder:
        """Queue a strategy-generated order from Day T completed bar for Day T+1 Open execution."""
        order_id = f"ORD_STRAT_{uuid.uuid4().hex[:8]}"
        estimated_capital = quantity * signal.entry_price
        est_cost = self.cost_model.calculate_delivery_cost(quantity, signal.entry_price, signal.entry_price, is_exit=False)
        total_required = estimated_capital + est_cost.total_cost

        order = PaperOrder(
            order_id=order_id,
            symbol=signal.symbol,
            instrument_key=signal.instrument_key,
            action=signal.action.upper(),
            order_type="DAY_T_PLUS_1_OPEN",
            order_source=OrderSource.STRATEGY,
            quantity=quantity,
            requested_price=signal.entry_price,
            day_t_close=day_t_close,
            stop_loss=signal.stop_loss,
            target_price=signal.target_price,
            strategy_id=signal.strategy_id,
            reserved_capital=total_required,
            sector=sector,
            notes=f"Queued for Day T+1 Open execution (score: {signal.score:.1f})",
        )

        if self.available_cash < total_required:
            order.status = OrderStatus.REJECTED
            order.notes = f"Insufficient available cash (Required ₹{total_required:.2f}, Available ₹{self.available_cash:.2f})"
        else:
            self.reserved_cash = round(self.reserved_cash + total_required, 2)
            order.status = OrderStatus.PENDING

        self.orders.append(order)
        return order

    def execute_session_open(
        self,
        symbol: str,
        open_price: float,
        trade_date: str = "",
        max_entry_gap_pct: float = 0.025,
        slippage_pct: float = 0.0005,
    ) -> PaperOrder | None:
        """Execute pending Day T+1 Open strategy orders for a given symbol."""
        pending_match = None
        for order in self.orders:
            if (
                order.symbol == symbol
                and order.status == OrderStatus.PENDING
                and order.order_type == "DAY_T_PLUS_1_OPEN"
            ):
                pending_match = order
                break

        if not pending_match:
            return None

        # Check opening gap
        if pending_match.day_t_close > 0:
            gap_pct = (open_price - pending_match.day_t_close) / pending_match.day_t_close
            if max_entry_gap_pct is not None and gap_pct > max_entry_gap_pct:
                pending_match.status = OrderStatus.REJECTED
                pending_match.notes = f"Cancelled due to excessive opening gap ({gap_pct * 100:.2f}% > {max_entry_gap_pct * 100:.1f}%)"
                self.reserved_cash = round(max(0.0, self.reserved_cash - pending_match.reserved_capital), 2)
                return pending_match

        fill_price = round(open_price * (1.0 + slippage_pct), 2)
        self.reserved_cash = round(max(0.0, self.reserved_cash - pending_match.reserved_capital), 2)

        self._fill_order(pending_match, fill_price=fill_price, trade_date=trade_date)
        return pending_match

    def _fill_order(
        self,
        order: PaperOrder,
        fill_price: float,
        trade_date: str = "",
    ) -> bool:
        now_epoch = int(time.time())
        order.filled_price = fill_price
        order.filled_at = now_epoch

        if order.action == "BUY":
            buy_cost = self.cost_model.calculate_delivery_cost(
                order.quantity, fill_price, fill_price, is_exit=False, trade_date=trade_date
            )
            total_cost_required = (order.quantity * fill_price) + buy_cost.total_cost
            if self.cash < total_cost_required:
                order.status = OrderStatus.REJECTED
                order.notes = f"Insufficient cash (Requires ₹{total_cost_required:.2f}, Available ₹{self.cash:.2f})"
                return False

            self.cash -= total_cost_required
            order.status = OrderStatus.FILLED

            pos_id = f"POS_{uuid.uuid4().hex[:8]}"
            pos = PaperPosition(
                position_id=pos_id,
                symbol=order.symbol,
                instrument_key=order.instrument_key,
                strategy_id=order.strategy_id,
                quantity=order.quantity,
                entry_price=fill_price,
                entry_time=now_epoch,
                entry_cost=buy_cost.total_cost,
                current_price=fill_price,
                stop_loss=order.stop_loss,
                target_price=order.target_price,
                highest_price=fill_price,
                sector=order.sector or "UNCLASSIFIED",
                entry_session_date=trade_date,
                max_holding_sessions=self.config.max_holding_sessions,
                holding_period_mode=self.config.holding_period_mode.value,
            )
            self.positions[pos_id] = pos
            return True

        elif order.action == "SELL":
            matching_pos = None
            for p in self.positions.values():
                if p.symbol == order.symbol and p.status == PositionStatus.OPEN:
                    matching_pos = p
                    break

            if not matching_pos:
                order.status = OrderStatus.REJECTED
                order.notes = f"No open position found for {order.symbol}"
                return False

            order.status = OrderStatus.FILLED
            self.close_position(
                matching_pos.position_id,
                exit_price=fill_price,
                exit_reason=order.notes or "MANUAL_EXIT",
                trade_date=trade_date,
            )
            return True

        return False

    def process_session_candle(
        self,
        position_id: str,
        candle: dict[str, Any],
        trade_date: str = "",
        strategy_exit_triggered: bool = False,
    ) -> PaperTradeJournalRecord | None:
        """Monitor an active position against a completed trading session candle.
        
        Evaluates stop-loss, target, break-even trailing, strategy exit, and mandatory time exit.
        """
        pos = self.positions.get(position_id)
        if not pos or pos.status != PositionStatus.OPEN:
            return None

        o = float(candle["open"])
        h = float(candle["high"])
        l = float(candle["low"])
        c = float(candle["close"])

        # Update MTM and session counter
        pos.update_price(c)
        pos.holding_sessions += 1
        pos.current_session_date = trade_date

        # 1. Opening Gap below stop
        if o <= pos.stop_loss:
            return self.close_position(pos.position_id, exit_price=o, exit_reason="GAP_STOP_LOSS", trade_date=trade_date)

        # 2. Opening Gap above target
        if o >= pos.target_price:
            return self.close_position(pos.position_id, exit_price=o, exit_reason="GAP_TARGET_HIT", trade_date=trade_date)

        # 3. Intraday collision (both hit in same session) -> Stop-first assumption
        if l <= pos.stop_loss and h >= pos.target_price:
            return self.close_position(pos.position_id, exit_price=pos.stop_loss, exit_reason="STOP_LOSS", notes="Ambiguous collision: conservative stop hit", trade_date=trade_date)

        # 4. Normal Stop Loss hit
        if l <= pos.stop_loss:
            return self.close_position(pos.position_id, exit_price=pos.stop_loss, exit_reason="STOP_LOSS", trade_date=trade_date)

        # 5. Normal Target hit
        if h >= pos.target_price:
            return self.close_position(pos.position_id, exit_price=pos.target_price, exit_reason="TARGET_HIT", trade_date=trade_date)

        # 6. Break-Even Trailing Ratchet: if high probes entry + 1.0R
        risk = max(0.01, pos.entry_price - pos.stop_loss)
        if pos.highest_price >= (pos.entry_price + risk) and pos.stop_loss < pos.entry_price:
            old_stop = pos.stop_loss
            pos.stop_loss = pos.entry_price
            pos.trailing_stop_history.append({
                "date": trade_date,
                "old_stop": old_stop,
                "new_stop": pos.stop_loss,
                "reason": "BREAK_EVEN_AT_1R",
            })

        # 7. Strategy Invalidation Exit Condition
        if strategy_exit_triggered:
            return self.close_position(pos.position_id, exit_price=c, exit_reason="STRATEGY_EXIT", trade_date=trade_date)

        # 8. Mandatory Time-Based Exit
        if pos.holding_sessions >= pos.max_holding_sessions:
            return self.close_position(pos.position_id, exit_price=c, exit_reason="TIME_EXIT", notes=f"Holding reached {pos.holding_sessions} sessions", trade_date=trade_date)

        return None

    def close_position(
        self,
        position_id: str,
        exit_price: float,
        exit_reason: str = "MANUAL_EXIT",
        notes: str = "",
        trade_date: str = "",
    ) -> PaperTradeJournalRecord | None:
        """Close an existing open paper position, deduct sell costs, credit cash, and journal."""
        pos = self.positions.get(position_id)
        if not pos or pos.status != PositionStatus.OPEN:
            return None

        now_epoch = int(time.time())
        sell_cost = self.cost_model.calculate_delivery_cost(
            pos.quantity, pos.entry_price, exit_price, is_exit=True, trade_date=trade_date
        )
        total_costs = round(pos.entry_cost + sell_cost.total_cost, 2)
        gross_pnl = round((exit_price - pos.entry_price) * pos.quantity, 2)
        net_pnl = round(gross_pnl - total_costs, 2)

        # Credit cash: net proceeds from sale
        self.cash = round(self.cash + (exit_price * pos.quantity) - sell_cost.total_cost, 2)
        pos.status = PositionStatus.CLOSED

        days_held = max(1, int((now_epoch - pos.entry_time) / 86400))
        ret_pct = (net_pnl / (pos.entry_price * pos.quantity)) * 100.0 if pos.entry_price > 0 else 0.0

        journal_rec = PaperTradeJournalRecord(
            journal_id=f"JRN_{uuid.uuid4().hex[:8]}",
            position_id=pos.position_id,
            symbol=pos.symbol,
            instrument_key=pos.instrument_key,
            strategy_id=pos.strategy_id,
            quantity=pos.quantity,
            entry_price=pos.entry_price,
            entry_time=pos.entry_time,
            exit_price=exit_price,
            exit_time=now_epoch,
            exit_reason=exit_reason,
            gross_pnl=gross_pnl,
            total_costs=total_costs,
            net_pnl=net_pnl,
            return_pct=ret_pct,
            days_held=days_held,
            holding_sessions=pos.holding_sessions,
            sector=pos.sector,
            notes=notes,
        )
        self.journal.append(journal_rec)
        return journal_rec

    def update_trailing_stop(self, position_id: str, new_stop: float) -> bool:
        """Update trailing stop loss level for an open position (one-way ratchet)."""
        pos = self.positions.get(position_id)
        if not pos or pos.status != PositionStatus.OPEN:
            return False
        if new_stop > pos.stop_loss:
            pos.trailing_stop_history.append({
                "old_stop": pos.stop_loss,
                "new_stop": round(new_stop, 2),
                "reason": "TRAILING_UPDATE",
            })
            pos.stop_loss = round(new_stop, 2)
            return True
        return False

    def update_prices(self, price_map: dict[str, float]) -> None:
        for pos in self.positions.values():
            if pos.status == PositionStatus.OPEN and pos.symbol in price_map:
                pos.update_price(price_map[pos.symbol])

    def get_summary(self) -> dict[str, Any]:
        open_pos = [p for p in self.positions.values() if p.status == PositionStatus.OPEN]
        holdings_val = sum(p.quantity * p.current_price for p in open_pos)
        cost_basis = sum(p.quantity * p.entry_price for p in open_pos)
        unrealized = holdings_val - cost_basis
        unrealized_pct = (unrealized / cost_basis * 100.0) if cost_basis > 0 else 0.0

        realized = sum(j.net_pnl for j in self.journal)
        tot_costs = sum(j.total_costs for j in self.journal) + sum(p.entry_cost for p in open_pos)
        tot_equity = self.cash + holdings_val

        return {
            "initial_capital": round(self.initial_capital, 2),
            "cash": round(self.cash, 2),
            "reserved_cash": round(self.reserved_cash, 2),
            "available_cash": round(self.available_cash, 2),
            "holdings_market_value": round(holdings_val, 2),
            "total_portfolio_equity": round(tot_equity, 2),
            "total_equity": round(tot_equity, 2),
            "unrealized_pnl": round(unrealized, 2),
            "unrealized_pnl_pct": round(unrealized_pct, 2),
            "realized_pnl": round(realized, 2),
            "total_costs": round(tot_costs, 2),
            "open_positions_count": len(open_pos),
            "target_stock_count": self.config.target_stock_count,
            "max_stock_count": self.config.max_stock_count,
            "max_holding_sessions": self.config.max_holding_sessions,
            "pending_orders_count": len([o for o in self.orders if o.status == OrderStatus.PENDING]),
            "closed_trades_count": len(self.journal),
        }


# Global in-memory singleton for runtime state
_GLOBAL_PAPER_PORTFOLIO: SwingPaperPortfolio | None = None


def get_swing_portfolio(initial_capital: float = 500000.0) -> SwingPaperPortfolio:
    global _GLOBAL_PAPER_PORTFOLIO
    if _GLOBAL_PAPER_PORTFOLIO is None:
        _GLOBAL_PAPER_PORTFOLIO = SwingPaperPortfolio(initial_capital=initial_capital)
    return _GLOBAL_PAPER_PORTFOLIO
