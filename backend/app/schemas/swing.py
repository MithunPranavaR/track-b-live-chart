"""Authoritative Pydantic Schemas for Cash-Equity Swing Trading API."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class StockInstrumentOut(BaseModel):
    symbol: str
    instrument_key: str
    company_name: str
    exchange: str = "NSE_EQ"
    lot_size: int = 1
    tick_size: float = 0.05
    isin: str = ""
    sector: str = ""
    market_cap_tier: str = "LARGE_CAP"


class WatchlistCreateIn(BaseModel):
    id: str
    name: str
    description: str = ""
    symbols: list[str] = Field(default_factory=list)


class WatchlistOut(BaseModel):
    id: str
    name: str
    description: str = ""
    symbols: list[str] = Field(default_factory=list)
    created_at: int
    is_system: bool = False


class ScanRequestIn(BaseModel):
    universe: str = "NIFTY_50"
    strategy_ids: list[str] | None = None
    min_score: float = 60.0
    min_price: float = 50.0
    max_price: float = 50000.0


class BacktestRequestIn(BaseModel):
    strategy_id: Optional[str] = "TREND_EMA_MOMENTUM"
    strategy_ids: Optional[list[str]] = None
    symbol: Optional[str] = None
    symbols: Optional[list[str]] = None
    universe: Optional[str] = "NIFTY_50"
    start_date: str = "2022-01-03"
    end_date: str = "2026-11-09"
    initial_capital: float = 100000.0
    sizing_mode: str = "fixed_capital"  # "fixed_capital" | "compounded_equity" | "risk_pct"
    sizing_value: float = 100000.0  # capital INR or risk pct
    risk_per_trade_pct: float = 0.01
    max_open_positions: int = 1
    max_allocation_per_stock_pct: float = 1.0
    max_holding_bars: int = 60
    target_rr: float = 2.0
    target_profit_pct: Optional[float] = None
    stop_loss_pct: Optional[float] = None
    slippage_pct: float = 0.0005
    broker_profile: str = "UPSTOX"
    timeframe: str = "1d"


class PaperOrderRequestIn(BaseModel):
    symbol: str
    instrument_key: str
    action: str = "BUY"  # BUY or SELL
    quantity: int = 10
    requested_price: float
    stop_loss: float = 0.0
    target_price: float = 0.0
    strategy_id: str = "MANUAL"
    notes: str = ""


class PaperExitRequestIn(BaseModel):
    position_id: str
    exit_price: float
    exit_reason: str = "MANUAL_EXIT"
    notes: str = ""


class TrailingStopUpdateIn(BaseModel):
    position_id: str
    new_stop_price: float


class PortfolioConfigIn(BaseModel):
    portfolio_name: str = "Default Swing Portfolio"
    initial_capital: float = 500000.0
    target_stock_count: int = 5
    max_stock_count: int = 5
    max_holding_sessions: int = 15
    holding_period_mode: str = "EARLIER_OF_BOTH"
    risk_per_trade_pct: float = 0.005
    max_single_stock_pct: float = 0.15
    max_sector_pct: float = 0.30
    broker_name: str = "UPSTOX"
    auto_paper_execution: bool = True
    enabled_strategies: list[str] = Field(default_factory=list)


class AllocationPreviewIn(BaseModel):
    capital: Optional[float] = None
    target_stock_count: Optional[int] = None
    strategy_ids: Optional[list[str]] = None
    universe: str = "NIFTY_50"


