"""SQLAlchemy persistence for cached candles, strategies, versions, and backtest results."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    desc,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.exc import SQLAlchemyError

from app import config
from app.config import DATABASE_URL

IST = ZoneInfo("Asia/Kolkata")


class Base(DeclarativeBase):
    pass


class SchemaMigrationRecord(Base):
    __tablename__ = "schema_migrations"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class CandleRecord(Base):
    __tablename__ = "chart_candles"
    __table_args__ = (
        UniqueConstraint("instrument_key", "interval", "candle_time", name="uq_chart_candle_key_interval_time"),
        Index("ix_chart_candles_lookup", "instrument_key", "interval", "candle_time"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    interval: Mapped[str] = mapped_column(String(8), nullable=False)
    candle_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CandleCacheRangeRecord(Base):
    __tablename__ = "candle_cache_ranges"
    __table_args__ = (
        UniqueConstraint("instrument_key", "interval", "start_date", "end_date", name="uq_candle_cache_ranges_key_int_dates"),
        Index("ix_candle_cache_ranges_lookup", "instrument_key", "interval", "start_date", "end_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    interval: Mapped[str] = mapped_column(String(8), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    candle_count: Mapped[int] = mapped_column(Integer, default=0)
    last_fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class StrategyRecord(Base):
    __tablename__ = "strategies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    strategy_type: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), default="both")
    parameters_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    versions: Mapped[list["StrategyVersionRecord"]] = relationship(
        "StrategyVersionRecord", back_populates="strategy", cascade="all, delete-orphan", order_by="desc(StrategyVersionRecord.version_number)"
    )


class StrategyVersionRecord(Base):
    __tablename__ = "strategy_versions"
    __table_args__ = (
        UniqueConstraint("strategy_id", "version_number", name="uq_strategy_version"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(64), ForeignKey("strategies.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parameters_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    strategy: Mapped["StrategyRecord"] = relationship("StrategyRecord", back_populates="versions")


class BacktestRunRecord(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    strategy_name: Mapped[str] = mapped_column(String(120), nullable=False)
    strategy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    setup_timeframe: Mapped[str | None] = mapped_column(String(16), nullable=True)
    confirmation_timeframe: Mapped[str | None] = mapped_column(String(16), nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    initial_capital: Mapped[float] = mapped_column(Float, nullable=False)
    ending_capital: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Execution & Sizing Specifications
    sizing_type: Mapped[str] = mapped_column(String(32), default="risk_pct", nullable=False)
    sizing_value: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    execution_model: Mapped[str] = mapped_column(String(64), default="synthetic_index", nullable=False)
    target_rr: Mapped[float | None] = mapped_column(Float, nullable=True)
    slippage_points: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    brokerage_per_order: Mapped[float] = mapped_column(Float, default=20.0, nullable=False)
    lot_size: Mapped[int] = mapped_column(Integer, default=25, nullable=False)
    point_value: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)

    # Core Quant Performance KPIs (Relational First-Class Columns)
    gross_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_costs: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False, index=True)
    total_return_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    winning_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    losing_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    scratch_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    break_even_win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    profit_factor: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    win_loss_ratio: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Risk, Drawdown & Expectancy
    max_drawdown_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_drawdown_duration_bars: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expectancy_per_trade: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    expectancy_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    sharpe_ratio: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    sortino_ratio: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    exposure_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Trade Quality, Payoff & Streaks
    avg_win: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_loss: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_win_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_loss_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    largest_winning_trade: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    largest_losing_trade: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_consecutive_wins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_consecutive_losses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Excursion & Diagnostics
    avg_planned_rr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_realized_rr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_favorable_excursion_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_adverse_excursion_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    long_trades_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    long_win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    short_trades_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    short_win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    raw_breakout_candidates_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    htf_setups_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_trades_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    false_breakouts_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    no_follow_through_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    hard_stop_exits_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    target_exits_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Raw Json Payload Columns (For Extensibility)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False)
    equity_curve_json: Mapped[str] = mapped_column(Text, nullable=False)
    daily_pnl_json: Mapped[str] = mapped_column(Text, nullable=False)
    skipped_trades_json: Mapped[str] = mapped_column(Text, default="[]", nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)

    # Relationships
    trades: Mapped[list["BacktestTradeRecord"]] = relationship(
        "BacktestTradeRecord", back_populates="run", cascade="all, delete-orphan", order_by="BacktestTradeRecord.trade_number"
    )
    daily_pnls: Mapped[list["BacktestDailyPnlRecord"]] = relationship(
        "BacktestDailyPnlRecord", back_populates="run", cascade="all, delete-orphan", order_by="BacktestDailyPnlRecord.session_date"
    )
    equity_points: Mapped[list["BacktestEquityCurveRecord"]] = relationship(
        "BacktestEquityCurveRecord", back_populates="run", cascade="all, delete-orphan", order_by="BacktestEquityCurveRecord.point_index"
    )
    candidate_diagnostics: Mapped[list["BacktestCandidateDiagnosticRecord"]] = relationship(
        "BacktestCandidateDiagnosticRecord", back_populates="run", cascade="all, delete-orphan"
    )


class BacktestTradeRecord(Base):
    __tablename__ = "backtest_trades"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    trade_number: Mapped[int] = mapped_column(Integer, nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    entry_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    exit_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price: Mapped[float] = mapped_column(Float, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    stop_loss: Mapped[float] = mapped_column(Float, nullable=False)
    target: Mapped[float] = mapped_column(Float, nullable=False)

    # Risk, Excursion & Cost Breakdown
    planned_risk_points: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    planned_reward_points: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    planned_risk_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    planned_reward_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    planned_rr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    gross_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    brokerage_and_costs: Mapped[float] = mapped_column(Float, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    return_pct: Mapped[float] = mapped_column(Float, nullable=False)

    slippage_impact: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    brokerage: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    other_charges: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    mfe_points: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    mfe_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    mae_points: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    mae_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    exit_reason: Mapped[str] = mapped_column(String(64), nullable=False)
    holding_duration_bars: Mapped[int] = mapped_column(Integer, nullable=False)
    risk_budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    exceeds_risk_budget: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    risk_budget_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    details_json: Mapped[str | None] = mapped_column(Text, default="{}", nullable=True)

    run: Mapped["BacktestRunRecord"] = relationship("BacktestRunRecord", back_populates="trades")


class BacktestDailyPnlRecord(Base):
    __tablename__ = "backtest_daily_pnl"
    __table_args__ = (
        UniqueConstraint("run_id", "session_date", name="uq_run_session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    session_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    daily_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    cumulative_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    ending_equity: Mapped[float] = mapped_column(Float, nullable=False)
    trades_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    wins_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    losses_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    run: Mapped["BacktestRunRecord"] = relationship("BacktestRunRecord", back_populates="daily_pnls")


class BacktestEquityCurveRecord(Base):
    __tablename__ = "backtest_equity_curve"
    __table_args__ = (
        UniqueConstraint("run_id", "point_index", name="uq_run_point_index"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    point_index: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    equity: Mapped[float] = mapped_column(Float, nullable=False)
    drawdown_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    trade_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    run: Mapped["BacktestRunRecord"] = relationship("BacktestRunRecord", back_populates="equity_points")


class BacktestCandidateDiagnosticRecord(Base):
    __tablename__ = "backtest_candidate_diagnostics"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    trigger_price: Mapped[float] = mapped_column(Float, nullable=False)
    rejection_reason: Mapped[str] = mapped_column(String(128), nullable=False)
    details_json: Mapped[str | None] = mapped_column(Text, default="{}", nullable=True)

    run: Mapped["BacktestRunRecord"] = relationship("BacktestRunRecord", back_populates="candidate_diagnostics")


class SwingWatchlistRecord(Base):
    __tablename__ = "swing_watchlists"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    items: Mapped[list["SwingWatchlistItemRecord"]] = relationship(
        "SwingWatchlistItemRecord", back_populates="watchlist", cascade="all, delete-orphan"
    )


class SwingWatchlistItemRecord(Base):
    __tablename__ = "swing_watchlist_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watchlist_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("swing_watchlists.id", ondelete="CASCADE"), nullable=False, index=True
    )
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False)
    company_name: Mapped[str] = mapped_column(String(200), default="")
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    watchlist: Mapped["SwingWatchlistRecord"] = relationship("SwingWatchlistRecord", back_populates="items")


class SwingScanRecord(Base):
    __tablename__ = "swing_scans"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scan_time: Mapped[int] = mapped_column(Integer, nullable=False)
    universe: Mapped[str] = mapped_column(String(64), nullable=False)
    market_regime: Mapped[str] = mapped_column(String(32), default="NEUTRAL")
    total_scanned: Mapped[int] = mapped_column(Integer, default=0)
    qualified_count: Mapped[int] = mapped_column(Integer, default=0)
    disqualified_count: Mapped[int] = mapped_column(Integer, default=0)
    signals_json: Mapped[str] = mapped_column(Text, default="[]")
    disqualified_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class SwingBacktestRunRecord(Base):
    __tablename__ = "swing_backtest_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    universe: Mapped[str] = mapped_column(String(64), nullable=False)
    start_date: Mapped[str] = mapped_column(String(32), nullable=False)
    end_date: Mapped[str] = mapped_column(String(32), nullable=False)
    initial_capital: Mapped[float] = mapped_column(Float, default=1000000.0)
    ending_capital: Mapped[float] = mapped_column(Float, default=1000000.0)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    win_rate: Mapped[float] = mapped_column(Float, default=0.0)
    profit_factor: Mapped[float] = mapped_column(Float, default=0.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    max_drawdown_inr: Mapped[float] = mapped_column(Float, default=0.0)
    sharpe_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    expectancy_inr: Mapped[float] = mapped_column(Float, default=0.0)
    expectancy_r: Mapped[float] = mapped_column(Float, default=0.0)
    total_trades: Mapped[int] = mapped_column(Integer, default=0)
    winning_trades: Mapped[int] = mapped_column(Integer, default=0)
    losing_trades: Mapped[int] = mapped_column(Integer, default=0)
    total_costs: Mapped[float] = mapped_column(Float, default=0.0)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    equity_curve_json: Mapped[str] = mapped_column(Text, default="[]")
    trades_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class SwingPaperOrderRecord(Base):
    __tablename__ = "swing_paper_orders"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), default="MARKET")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_price: Mapped[float] = mapped_column(Float, nullable=False)
    filled_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float] = mapped_column(Float, default=0.0)
    target_price: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(32), default="PENDING")
    strategy_id: Mapped[str] = mapped_column(String(64), default="MANUAL")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class SwingPaperPositionRecord(Base):
    __tablename__ = "swing_paper_positions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), default="MANUAL")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    entry_time: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_cost: Mapped[float] = mapped_column(Float, default=0.0)
    current_price: Mapped[float] = mapped_column(Float, nullable=False)
    stop_loss: Mapped[float] = mapped_column(Float, default=0.0)
    target_price: Mapped[float] = mapped_column(Float, default=0.0)
    highest_price: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(32), default="OPEN")
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class SwingPaperJournalRecord(Base):
    __tablename__ = "swing_paper_journal"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position_id: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(120), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), default="MANUAL")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    entry_time: Mapped[int] = mapped_column(Integer, nullable=False)
    exit_price: Mapped[float] = mapped_column(Float, nullable=False)
    exit_time: Mapped[int] = mapped_column(Integer, nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(64), nullable=False)
    gross_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    total_costs: Mapped[float] = mapped_column(Float, default=0.0)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    days_held: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


logger = logging.getLogger("market_lab.database")


def _build_engine(url: str):
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(
        url,
        pool_size=config.DB_POOL_SIZE,
        max_overflow=config.DB_MAX_OVERFLOW,
        pool_timeout=config.DB_POOL_TIMEOUT,
        pool_recycle=config.DB_POOL_RECYCLE,
        pool_pre_ping=True,
        pool_use_lifo=True,
        connect_args={"connect_timeout": 2},
    )


_using_sqlite_fallback = False

try:
    engine = _build_engine(DATABASE_URL)
except ModuleNotFoundError as exc:
    if DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://")) and exc.name in {"psycopg", "psycopg2"}:
        logger.warning("PostgreSQL driver (%s) not found; falling back to SQLite", exc.name)
        engine = create_engine("sqlite:///marketlab.db", connect_args={"check_same_thread": False})
        _using_sqlite_fallback = True
    else:
        raise
except Exception as exc:
    logger.warning("Error creating engine for %s (%s); falling back to SQLite", DATABASE_URL, exc)
    engine = create_engine("sqlite:///marketlab.db", connect_args={"check_same_thread": False})
    _using_sqlite_fallback = True

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _require_engine():
    global engine
    if engine is None:
        engine = create_engine("sqlite:///marketlab.db", connect_args={"check_same_thread": False})
        SessionLocal.configure(bind=engine)
    return engine


def get_pool_status(active_engine=None) -> dict[str, Any]:
    """Return sanitized connection-pool telemetry without exposing DATABASE_URL or credentials."""
    target_engine = active_engine or _require_engine()
    pool = target_engine.pool
    status: dict[str, Any] = {
        "dialect": target_engine.dialect.name,
        "pool_class": type(pool).__name__,
    }
    for attr, key in (
        ("size", "pool_size"),
        ("checkedin", "checked_in"),
        ("checkedout", "checked_out"),
        ("overflow", "overflow"),
    ):
        fn = getattr(pool, attr, None)
        if callable(fn):
            status[key] = int(fn())
    if hasattr(pool, "_max_overflow"):
        status["max_overflow"] = int(pool._max_overflow)
    if hasattr(pool, "_timeout"):
        status["pool_timeout_seconds"] = float(pool._timeout)
    if hasattr(pool, "_recycle"):
        status["pool_recycle_seconds"] = int(pool._recycle)
    return status


def dispose_database_engine() -> None:
    """Cleanly dispose pooled DB connections on application shutdown."""
    if engine is not None:
        engine.dispose()


CRITICAL_INDEX_SPECS: dict[str, dict[str, Any]] = {
    "ix_chart_candles_lookup": {
        "table": "chart_candles",
        "columns": ["instrument_key", "interval", "candle_time"],
        "unique": False,
        "pg_ddl_cols": 'instrument_key, "interval", candle_time ASC',
        "sqlite_ddl_cols": "instrument_key, interval, candle_time",
    },
    "ix_candle_cache_ranges_lookup": {
        "table": "candle_cache_ranges",
        "columns": ["instrument_key", "interval", "start_date", "end_date"],
        "unique": False,
        "pg_ddl_cols": 'instrument_key, "interval", start_date, end_date',
        "sqlite_ddl_cols": "instrument_key, interval, start_date, end_date",
    },
}


def _inspect_index_definition(
    active_engine,
    table_name: str,
    index_name: str,
    expected_columns: list[str],
    expected_unique: bool = False,
) -> dict[str, Any]:
    """Inspect system catalogs to detect missing, invalid, partial, misordered, or wrong-direction indexes."""
    from sqlalchemy import inspect, text

    dialect = active_engine.dialect.name
    if dialect == "postgresql":
        with active_engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT
                        t.oid AS table_oid,
                        i.indisunique,
                        i.indisvalid,
                        i.indisready,
                        (i.indpred IS NOT NULL) AS is_partial,
                        i.indnkeyatts,
                        i.indkey::int[] AS indkey,
                        i.indoption::int[] AS indoption
                    FROM pg_index i
                    JOIN pg_class c ON c.oid = i.indexrelid
                    JOIN pg_class t ON t.oid = i.indrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = current_schema()
                      AND t.relname = :table_name
                      AND c.relname = :index_name
                    """
                ),
                {"table_name": table_name, "index_name": index_name},
            ).mappings().first()

            if row is None:
                return {
                    "exists": False,
                    "columns": [],
                    "is_unique": False,
                    "is_valid": False,
                    "is_partial": False,
                    "sort_orders": [],
                    "is_correct": False,
                    "issues": ["index_missing"],
                }

            att_rows = conn.execute(
                text(
                    """
                    SELECT attnum, attname
                    FROM pg_attribute
                    WHERE attrelid = :table_oid AND attnum > 0 AND NOT attisdropped
                    """
                ),
                {"table_oid": row["table_oid"]},
            ).mappings().all()
            att_map = {int(r["attnum"]): str(r["attname"]) for r in att_rows}

            n_keys = int(row["indnkeyatts"])
            indkey = list(row["indkey"])[:n_keys]
            indoption = list(row["indoption"])[:n_keys]
            actual_cols = [att_map.get(int(k), "<expression>") if int(k) > 0 else "<expression>" for k in indkey]
            sort_orders = ["DESC" if (int(opt) & 1) else "ASC" for opt in indoption]
            is_unique = bool(row["indisunique"])
            is_valid = bool(row["indisvalid"]) and bool(row["indisready"])
            is_partial = bool(row["is_partial"])

            issues: list[str] = []
            if not is_valid:
                issues.append("index_invalid_or_not_ready")
            if is_partial:
                issues.append("unexpected_partial_predicate")
            if is_unique != expected_unique:
                issues.append(f"uniqueness_mismatch(expected={expected_unique},actual={is_unique})")
            if actual_cols != expected_columns:
                issues.append(f"columns_mismatch(expected={expected_columns},actual={actual_cols})")
            if any(order != "ASC" for order in sort_orders):
                issues.append(f"sort_order_mismatch(actual={sort_orders})")

            return {
                "exists": True,
                "columns": actual_cols,
                "is_unique": is_unique,
                "is_valid": is_valid,
                "is_partial": is_partial,
                "sort_orders": sort_orders,
                "is_correct": len(issues) == 0,
                "issues": issues,
            }

    # SQLite / generic dialect catalog check
    inspector = inspect(active_engine)
    table_names = set(inspector.get_table_names())
    if table_name not in table_names:
        return {
            "exists": False,
            "columns": [],
            "is_unique": False,
            "is_valid": False,
            "is_partial": False,
            "sort_orders": [],
            "is_correct": False,
            "issues": ["table_missing"],
        }

    matched = None
    for idx in inspector.get_indexes(table_name):
        if idx.get("name") == index_name:
            matched = idx
            break

    if matched is None:
        return {
            "exists": False,
            "columns": [],
            "is_unique": False,
            "is_valid": False,
            "is_partial": False,
            "sort_orders": [],
            "is_correct": False,
            "issues": ["index_missing"],
        }

    actual_cols = list(matched.get("column_names") or [])
    is_unique = bool(matched.get("unique", False))
    is_partial = False
    sort_orders = ["ASC" for _ in actual_cols]

    if dialect == "sqlite":
        with active_engine.connect() as conn:
            sql_row = conn.execute(
                text("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = :name"),
                {"name": index_name},
            ).scalar()
            if isinstance(sql_row, str):
                upper_sql = sql_row.upper()
                if " WHERE " in upper_sql:
                    is_partial = True
                if " DESC" in upper_sql:
                    sort_orders = ["DESC" if " DESC" in part.upper() else "ASC" for part in sql_row.split("(")[-1].rstrip(")").split(",")]

    issues = []
    if is_partial:
        issues.append("unexpected_partial_predicate")
    if is_unique != expected_unique:
        issues.append(f"uniqueness_mismatch(expected={expected_unique},actual={is_unique})")
    if actual_cols != expected_columns:
        issues.append(f"columns_mismatch(expected={expected_columns},actual={actual_cols})")
    if any(order != "ASC" for order in sort_orders):
        issues.append(f"sort_order_mismatch(actual={sort_orders})")

    return {
        "exists": True,
        "columns": actual_cols,
        "is_unique": is_unique,
        "is_valid": True,
        "is_partial": is_partial,
        "sort_orders": sort_orders,
        "is_correct": len(issues) == 0,
        "issues": issues,
    }


def _ensure_critical_indexes(active_engine) -> None:
    """Create or repair critical composite indexes using non-blocking CONCURRENTLY DDL on PostgreSQL."""
    from sqlalchemy import text

    dialect = active_engine.dialect.name
    for idx_name, spec in CRITICAL_INDEX_SPECS.items():
        info = _inspect_index_definition(
            active_engine,
            spec["table"],
            idx_name,
            spec["columns"],
            expected_unique=spec["unique"],
        )
        if info["is_correct"]:
            continue

        if dialect == "postgresql":
            # CREATE/DROP INDEX CONCURRENTLY avoids blocking normal INSERT/UPDATE/DELETE operations
            # on large chart_candles tables and must execute in AUTOCOMMIT mode outside a transaction.
            with active_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                if info["exists"]:
                    logger.warning(
                        "Rebuilding misconfigured/invalid index %s on %s (issues=%s)",
                        idx_name, spec["table"], info["issues"],
                    )
                    conn.execute(text(f"DROP INDEX CONCURRENTLY IF EXISTS {idx_name}"))
                conn.execute(
                    text(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {idx_name} ON {spec['table']} ({spec['pg_ddl_cols']})")
                )
                try:
                    conn.execute(text(f"ANALYZE {spec['table']}"))
                except Exception:
                    pass
        elif dialect == "sqlite":
            with active_engine.connect() as conn:
                if info["exists"]:
                    conn.execute(text(f"DROP INDEX IF EXISTS {idx_name}"))
                conn.execute(
                    text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {spec['table']} ({spec['sqlite_ddl_cols']})")
                )
                conn.commit()


SCHEMA_MIGRATION_VERSIONS: tuple[tuple[int, str], ...] = (
    (1, "001_candle_cache_ranges_table"),
    (2, "002_backtest_extended_columns"),
    (3, "003_analytical_views"),
    (4, "004_non_blocking_composite_indexes"),
    (5, "005_nse_swing_engine_tables"),
    (6, "006_phase2_market_features_tables"),
    (7, "007_phase3_screening_tables"),
    (8, "008_phase4_research_tables"),
    (9, "009_phase5_trading_tables"),
    (10, "010_phase6_platform_tables"),
)


def _record_migration_version(active_engine, version: int, name: str) -> None:
    from sqlalchemy.orm import Session as _OrmSession

    with _OrmSession(bind=active_engine) as session:
        existing = session.scalar(select(SchemaMigrationRecord).where(SchemaMigrationRecord.version == version))
        if existing is None:
            session.add(
                SchemaMigrationRecord(
                    version=version,
                    name=name,
                    applied_at=datetime.now(timezone.utc),
                )
            )
            session.commit()


def _run_schema_migrations(active_engine) -> None:
    """Apply versioned, idempotent schema migrations and non-blocking index repairs safely for existing data."""
    from sqlalchemy import inspect, text

    if active_engine is None:
        return
    try:
        SchemaMigrationRecord.__table__.create(active_engine, checkfirst=True)
        inspector = inspect(active_engine)
        table_names = set(inspector.get_table_names())

        # Migration v1: Ensure candle_cache_ranges table exists
        if "candle_cache_ranges" not in table_names:
            CandleCacheRangeRecord.__table__.create(active_engine, checkfirst=True)
            table_names.add("candle_cache_ranges")
        _record_migration_version(active_engine, 1, "001_candle_cache_ranges_table")

        # Migration v2: Backward-compatible column additions on backtest_runs & backtest_trades
        if "backtest_runs" in table_names:
            cols = {c["name"] for c in inspector.get_columns("backtest_runs")}
            run_col_defs = {
                "ending_capital": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "setup_timeframe": "VARCHAR(16)",
                "confirmation_timeframe": "VARCHAR(16)",
                "sizing_type": "VARCHAR(32) DEFAULT 'risk_pct' NOT NULL",
                "sizing_value": "DOUBLE PRECISION DEFAULT 1.0 NOT NULL",
                "execution_model": "VARCHAR(64) DEFAULT 'synthetic_index' NOT NULL",
                "target_rr": "DOUBLE PRECISION",
                "slippage_points": "DOUBLE PRECISION DEFAULT 1.0 NOT NULL",
                "brokerage_per_order": "DOUBLE PRECISION DEFAULT 20.0 NOT NULL",
                "lot_size": "INTEGER DEFAULT 25 NOT NULL",
                "point_value": "DOUBLE PRECISION DEFAULT 1.0 NOT NULL",
                "gross_pnl": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "total_costs": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "net_pnl": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "total_return_pct": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "total_trades": "INTEGER DEFAULT 0 NOT NULL",
                "winning_trades": "INTEGER DEFAULT 0 NOT NULL",
                "losing_trades": "INTEGER DEFAULT 0 NOT NULL",
                "scratch_trades": "INTEGER DEFAULT 0 NOT NULL",
                "win_rate_pct": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "break_even_win_rate_pct": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "profit_factor": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "win_loss_ratio": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "max_drawdown_amount": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "max_drawdown_pct": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "max_drawdown_duration_bars": "INTEGER DEFAULT 0 NOT NULL",
                "expectancy_per_trade": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "expectancy_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "sharpe_ratio": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "sortino_ratio": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "exposure_pct": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "avg_win": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "avg_loss": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "avg_win_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "avg_loss_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "largest_winning_trade": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "largest_losing_trade": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "max_consecutive_wins": "INTEGER DEFAULT 0 NOT NULL",
                "max_consecutive_losses": "INTEGER DEFAULT 0 NOT NULL",
                "avg_planned_rr": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "avg_realized_rr": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "avg_favorable_excursion_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "avg_adverse_excursion_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "long_trades_count": "INTEGER DEFAULT 0 NOT NULL",
                "long_win_rate_pct": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "short_trades_count": "INTEGER DEFAULT 0 NOT NULL",
                "short_win_rate_pct": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "raw_breakout_candidates_count": "INTEGER DEFAULT 0 NOT NULL",
                "htf_setups_count": "INTEGER DEFAULT 0 NOT NULL",
                "skipped_trades_count": "INTEGER DEFAULT 0 NOT NULL",
                "false_breakouts_count": "INTEGER DEFAULT 0 NOT NULL",
                "no_follow_through_count": "INTEGER DEFAULT 0 NOT NULL",
                "hard_stop_exits_count": "INTEGER DEFAULT 0 NOT NULL",
                "target_exits_count": "INTEGER DEFAULT 0 NOT NULL",
                "skipped_trades_json": "TEXT DEFAULT '[]'",
            }
            with active_engine.connect() as conn:
                for col_name, col_type in run_col_defs.items():
                    if col_name not in cols:
                        logger.info("Migrating backtest_runs: adding missing column %s", col_name)
                        try:
                            conn.execute(text(f"ALTER TABLE backtest_runs ADD COLUMN {col_name} {col_type}"))
                            conn.commit()
                        except Exception as e:
                            logger.debug("Column addition note (%s): %s", col_name, e)

        if "backtest_trades" in table_names:
            t_cols = {c["name"] for c in inspector.get_columns("backtest_trades")}
            trade_col_defs = {
                "planned_risk_points": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "planned_reward_points": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "planned_risk_amount": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "planned_reward_amount": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "planned_rr": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "realized_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "slippage_impact": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "brokerage": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "other_charges": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "mfe_points": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "mfe_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "mae_points": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "mae_r": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "risk_budget": "DOUBLE PRECISION",
                "exceeds_risk_budget": "BOOLEAN DEFAULT FALSE NOT NULL",
                "risk_budget_note": "VARCHAR(255)",
                "details_json": "TEXT DEFAULT '{}'",
            }
            with active_engine.connect() as conn:
                for col_name, col_type in trade_col_defs.items():
                    if col_name not in t_cols:
                        logger.info("Migrating backtest_trades: adding missing column %s", col_name)
                        try:
                            conn.execute(text(f"ALTER TABLE backtest_trades ADD COLUMN {col_name} {col_type}"))
                            conn.commit()
                        except Exception as e:
                            logger.debug("Column addition note (%s): %s", col_name, e)
        _record_migration_version(active_engine, 2, "002_backtest_extended_columns")

        # Migration v3: Analytical views on PostgreSQL
        if active_engine.dialect.name == "postgresql":
            with active_engine.connect() as conn:
                try:
                    conn.execute(text("""
                        CREATE OR REPLACE VIEW v_strategy_performance_summary AS
                        SELECT 
                            strategy_id,
                            strategy_name,
                            COUNT(id) AS total_backtest_runs,
                            ROUND(AVG(win_rate_pct)::numeric, 2) AS avg_win_rate_pct,
                            ROUND(AVG(profit_factor)::numeric, 2) AS avg_profit_factor,
                            ROUND(AVG(sharpe_ratio)::numeric, 2) AS avg_sharpe_ratio,
                            ROUND(AVG(total_return_pct)::numeric, 2) AS avg_return_pct,
                            ROUND(MAX(max_drawdown_pct)::numeric, 2) AS peak_max_drawdown_pct,
                            ROUND(SUM(net_pnl)::numeric, 2) AS aggregate_net_pnl,
                            MAX(created_at) AS last_backtest_at
                        FROM backtest_runs
                        GROUP BY strategy_id, strategy_name;
                    """))
                    conn.execute(text("""
                        CREATE OR REPLACE VIEW v_trade_exit_distribution AS
                        SELECT 
                            exit_reason,
                            COUNT(id) AS trade_count,
                            ROUND((COUNT(id)::numeric / NULLIF((SELECT COUNT(*) FROM backtest_trades), 0) * 100)::numeric, 2) AS pct_of_all_trades,
                            ROUND(AVG(realized_r)::numeric, 2) AS avg_realized_r,
                            ROUND(AVG(net_pnl)::numeric, 2) AS avg_net_pnl,
                            ROUND(SUM(net_pnl)::numeric, 2) AS total_net_pnl,
                            ROUND(AVG(holding_duration_bars)::numeric, 1) AS avg_holding_bars
                        FROM backtest_trades
                        GROUP BY exit_reason;
                    """))
                    conn.commit()
                except Exception as view_exc:
                    logger.debug("Analytical views note: %s", view_exc)
        _record_migration_version(active_engine, 3, "003_analytical_views")

        # Migration v4: Non-blocking composite index verification and repair
        _ensure_critical_indexes(active_engine)
        _record_migration_version(active_engine, 4, "004_non_blocking_composite_indexes")

        # Migration v5: Isolated NSE Swing-Trading Stock Selection Engine tables
        import app.services.nse_swing.models  # noqa: F401
        Base.metadata.create_all(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 5, "005_nse_swing_engine_tables")

        # Migration v6: Phase 2 Market Intelligence & Deterministic Stock Feature Engine tables
        import app.market_features.models  # noqa: F401
        Base.metadata.create_all(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 6, "006_phase2_market_features_tables")

        # Migration v7: Phase 3 Eligibility Screening, 100-Point Ranking & Explainable Decisions tables
        import app.screening.models  # noqa: F401
        Base.metadata.create_all(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 7, "007_phase3_screening_tables")

        # Migration v8: Phase 4 News, Catalysts, F&O Positioning & Complete Stock Research tables
        import app.research.models  # noqa: F401
        Base.metadata.create_all(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 8, "008_phase4_research_tables")

        # Migration v9: Phase 5 Conditional Trade Plans & Paper-Trading Simulation tables (PAPER ONLY)
        import app.trading.models  # noqa: F401
        Base.metadata.create_all(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 9, "009_phase5_trading_tables")

        # Migration v10: Phase 6 End-to-End Orchestrator, RBAC Audit, Config Control & Backtest Experiments
        import app.platform.models  # noqa: F401
        Base.metadata.create_all(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 10, "010_phase6_platform_tables")

        # Migration v11: Data-Quality Event Lifecycle (ACTIVE|RESOLVED|SUPERSEDED|QUARANTINED|BLOCKING) & Provenance
        fresh_inspector = inspect(active_engine)
        if "nse_swing_data_quality_events" in set(fresh_inspector.get_table_names()):
            dq_cols = {c["name"] for c in fresh_inspector.get_columns("nse_swing_data_quality_events")}
            is_pg = not str(active_engine.url).startswith("sqlite")
            ts_type = "TIMESTAMP WITH TIME ZONE" if is_pg else "DATETIME"
            add_specs = [
                ("lifecycle_status", "VARCHAR(24) NOT NULL DEFAULT 'ACTIVE'"),
                ("diagnostic_category", "VARCHAR(64)"),
                ("resolution_note", "TEXT"),
                ("resolved_at", ts_type),
                ("superseded_by_run_id", "VARCHAR(64)"),
            ]
            with active_engine.connect() as conn:
                for col_name, col_ddl in add_specs:
                    if col_name not in dq_cols:
                        conn.execute(text(f"ALTER TABLE nse_swing_data_quality_events ADD COLUMN {col_name} {col_ddl}"))
                try:
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_nse_swing_dq_lifecycle ON nse_swing_data_quality_events (lifecycle_status, created_at)"))
                except Exception:
                    pass
                conn.commit()
        _record_migration_version(active_engine, 11, "011_dq_lifecycle_and_provenance_columns")

        # Migration v12: My Swing Workspace (Watchlist, Paper/Manual External Portfolio & Stop-Loss Alerts)
        import app.services.nse_swing.models as nse_models  # noqa: F401
        for tbl in (
            nse_models.NseSwingWatchlistItem.__table__,
            nse_models.NseSwingPortfolioHolding.__table__,
            nse_models.NseSwingPortfolioEvent.__table__,
            nse_models.NseSwingWorkspaceAlert.__table__,
        ):
            tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 12, "012_swing_workspace_watchlist_portfolio_alerts")

        # Migration v13: Performance & Freshness Composite Indexes for NSE Swing Engine
        perf_indexes = [
            "CREATE INDEX IF NOT EXISTS ix_nse_swing_stock_bar_date_int ON nse_swing_daily_stock_bars (trade_date DESC, interval)",
            "CREATE INDEX IF NOT EXISTS ix_nse_swing_index_bar_date_int ON nse_swing_daily_index_bars (trade_date DESC, interval)",
            "CREATE INDEX IF NOT EXISTS ix_nse_swing_delivery_date ON nse_swing_daily_delivery (trade_date DESC)",
            "CREATE INDEX IF NOT EXISTS ix_nse_swing_rule_res_run_passed ON nse_swing_rule_results (run_id, passed, instrument_id)",
            "CREATE INDEX IF NOT EXISTS ix_nse_swing_stock_res_run_score ON nse_swing_stock_results (run_id, score DESC, symbol ASC)",
            "CREATE INDEX IF NOT EXISTS ix_nse_swing_scan_runs_created ON nse_swing_scan_runs (created_at DESC)",
        ]
        with active_engine.connect() as conn:
            for ddl in perf_indexes:
                try:
                    conn.execute(text(ddl))
                except Exception:
                    pass
            conn.commit()
        _record_migration_version(active_engine, 13, "013_nse_swing_freshness_and_query_perf_indexes")

        # Migration v14: Chart Pattern Intelligence (72-entry) & Stock Event-Response Learning (412-entry)
        from app.pattern_event_intel import models as intel_models

        for tbl in (
            intel_models.IntelPatternCatalogue.__table__,
            intel_models.IntelEventCatalogue.__table__,
            intel_models.IntelModelVersion.__table__,
            intel_models.ChartPatternDetection.__table__,
            intel_models.ChartPatternStateTransition.__table__,
            intel_models.ChartPatternOutcome.__table__,
            intel_models.StockEventRecord.__table__,
            intel_models.StockEventSourceDocument.__table__,
            intel_models.StockEventWindowObservation.__table__,
            intel_models.StockEventSignature.__table__,
            intel_models.StockEventPatternCandidate.__table__,
            intel_models.StockEventSignal.__table__,
        ):
            tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 14, "014_pattern_and_event_response_intelligence")

        # Migration v15: Release Integrity Audit — TSR dividend adjustment, T0 timing precision,
        # de-nested FDR, conditional signatures, promotion checklists & backfill reconciliation ledger
        intel_models.IntelBackfillReconciliation.__table__.create(active_engine, checkfirst=True)
        v15_additions: dict[str, dict[str, str]] = {
            "stock_event_records": {
                "event_anchor_type": "VARCHAR(32) DEFAULT 'ANNOUNCEMENT' NOT NULL",
                "timing_precision": "VARCHAR(32) DEFAULT 'EXACT_IST_TIMESTAMP' NOT NULL",
                "classification_confidence": "DOUBLE PRECISION DEFAULT 0.85 NOT NULL",
                "cash_dividend_per_share": "DOUBLE PRECISION",
                "proxy_surprise_tier": "VARCHAR(40) DEFAULT 'NOT_APPLICABLE' NOT NULL",
                "is_forward_upcoming": "BOOLEAN DEFAULT FALSE NOT NULL",
            },
            "stock_event_window_observations": {
                "return_basis": "VARCHAR(48) DEFAULT 'SPLIT_BONUS_ADJUSTED_PRICE' NOT NULL",
                "cash_dividend_yield_pct": "DOUBLE PRECISION",
                "proxy_surprise_tier": "VARCHAR(40)",
            },
            "stock_event_signatures": {
                "fdr_eligible": "BOOLEAN DEFAULT TRUE NOT NULL",
                "condition_bucket": "VARCHAR(48) DEFAULT 'ALL' NOT NULL",
            },
            "stock_event_signals": {
                "promotion_checklist_json": "TEXT DEFAULT '[]' NOT NULL",
                "missing_confirmations_json": "TEXT DEFAULT '[]' NOT NULL",
                "upcoming_events_json": "TEXT DEFAULT '[]' NOT NULL",
            },
        }
        insp15 = inspect(active_engine)
        existing_tables15 = set(insp15.get_table_names())
        with active_engine.connect() as conn:
            for tname, col_map in v15_additions.items():
                if tname not in existing_tables15:
                    continue
                cur_cols = {c["name"] for c in insp15.get_columns(tname)}
                for cname, ctype in col_map.items():
                    if cname not in cur_cols:
                        try:
                            conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {cname} {ctype}"))
                            conn.commit()
                        except Exception as col_exc:
                            logger.debug("v15 column note (%s.%s): %s", tname, cname, col_exc)
        _record_migration_version(active_engine, 15, "015_pattern_event_integrity_audit_and_tsr")

        # Migration v16: Quant Research Lab — Pre-Registered Hypothesis Registry, Stock-Day Decile Results & Frozen Forward-Only Holdout Log
        from app.quant_research import models as quant_models

        for qtbl in (
            quant_models.QuantHypothesisRegistry.__table__,
            quant_models.QuantExperimentRun.__table__,
            quant_models.QuantDecileResult.__table__,
            quant_models.QuantForwardPaperLog.__table__,
        ):
            qtbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 16, "016_quant_research_lab_and_forward_holdout")

        # Migration v17: Track C Event Quality v3.2 — Separate market price shocks from causal news & log exact classification rule codes
        v17_additions: dict[str, dict[str, str]] = {
            "stock_event_records": {
                "event_nature": "VARCHAR(32) DEFAULT 'NEWS_OR_FILING_EVENT' NOT NULL",
                "classification_rule_code": "VARCHAR(64)",
            },
        }
        insp17 = inspect(active_engine)
        existing_tables17 = set(insp17.get_table_names())
        with active_engine.connect() as conn:
            for tname, col_map in v17_additions.items():
                if tname not in existing_tables17:
                    continue
                cur_cols = {c["name"] for c in insp17.get_columns(tname)}
                for cname, ctype in col_map.items():
                    if cname not in cur_cols:
                        try:
                            conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {cname} {ctype}"))
                            conn.commit()
                        except Exception as col_exc:
                            logger.debug("v17 column note (%s.%s): %s", tname, cname, col_exc)
        _record_migration_version(active_engine, 17, "017_event_classification_v32_and_audit")

        # Migration v18: Track D — Point-in-Time 10-Index Membership, Instrument Identity Master & Genuine 15m Execution Audit
        for d_tbl in (
            quant_models.PitInstrumentIdentityHistory.__table__,
            quant_models.PitIndexMembershipHistory.__table__,
            quant_models.PitIndexSessionReconciliation.__table__,
            quant_models.PitIntradayCoverageAudit.__table__,
            quant_models.PitIntradayExecutionRun.__table__,
        ):
            d_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 18, "018_track_d_pit_universe_and_intraday_execution")

        # Migration 19: Track E Multi-Day (1-5 Session) Swing Execution & Portfolio Validation tables
        for e_tbl in (
            quant_models.TrackESwingExperiment.__table__,
            quant_models.TrackESwingTrade.__table__,
            quant_models.TrackEPortfolioEquityPoint.__table__,
        ):
            e_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 19, "019_track_e_multi_day_swing_execution")

        # Migration 20: Pattern Intelligence V2 (P0–P2) — Lifecycle state history, confirmation audit,
        # trade-level pattern outcomes, per-stock Net Read & intraday freshness flags
        v20_additions: dict[str, dict[str, str]] = {
            "chart_pattern_detections": {
                "confirmed_on_detection_bar": "BOOLEAN DEFAULT FALSE NOT NULL",
                "volume_confirmed": "DOUBLE PRECISION",
                "failed_at": "VARCHAR(40)",
                "expired_at": "VARCHAR(40)",
                "target_hit_at": "VARCHAR(40)",
                "status_history_json": "TEXT DEFAULT '[]' NOT NULL",
            },
            "chart_pattern_outcomes": {
                "confirmed_date": "DATE",
                "entry_date": "DATE",
                "entry_price": "DOUBLE PRECISION",
                "exit_date": "DATE",
                "exit_price": "DOUBLE PRECISION",
                "exit_reason": "VARCHAR(32)",
                "trade_return_pct": "DOUBLE PRECISION",
                "r_multiple": "DOUBLE PRECISION",
                "mfe_trade_pct": "DOUBLE PRECISION",
                "mae_trade_pct": "DOUBLE PRECISION",
                "time_stop_bars": "INTEGER",
            },
            "stock_event_signals": {
                "net_read_json": "TEXT DEFAULT '{}' NOT NULL",
                "intraday_freshness_json": "TEXT DEFAULT '{}' NOT NULL",
            },
        }
        insp20 = inspect(active_engine)
        existing_tables20 = set(insp20.get_table_names())
        with active_engine.connect() as conn:
            for tname, col_map in v20_additions.items():
                if tname not in existing_tables20:
                    continue
                cur_cols = {c["name"] for c in insp20.get_columns(tname)}
                for cname, ctype in col_map.items():
                    if cname not in cur_cols:
                        try:
                            conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {cname} {ctype}"))
                            conn.commit()
                        except Exception as col_exc:
                            logger.debug("v20 column note (%s.%s): %s", tname, cname, col_exc)
        _record_migration_version(active_engine, 20, "020_pattern_lifecycle_net_read_and_trade_outcomes")

        # Migration 21: Dynamic NSE Index Registry metadata columns on nse_swing_index_definitions
        v21_additions: dict[str, dict[str, str]] = {
            "nse_swing_index_definitions": {
                "csv_url": "VARCHAR(512)",
                "is_core": "BOOLEAN DEFAULT FALSE NOT NULL",
                "onboarded_date": "DATE",
            },
        }
        insp21 = inspect(active_engine)
        existing_tables21 = set(insp21.get_table_names())
        with active_engine.connect() as conn:
            for tname, col_map in v21_additions.items():
                if tname not in existing_tables21:
                    continue
                cur_cols = {c["name"] for c in insp21.get_columns(tname)}
                for cname, ctype in col_map.items():
                    if cname not in cur_cols:
                        try:
                            conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {cname} {ctype}"))
                            conn.commit()
                        except Exception as col_exc:
                            logger.debug("v21 column note (%s.%s): %s", tname, cname, col_exc)
            if "nse_swing_index_definitions" in existing_tables21:
                try:
                    conn.execute(
                        text(
                            "UPDATE nse_swing_index_definitions SET is_core = TRUE "
                            "WHERE code IN ('NIFTY_50','NIFTY_BANK','NIFTY_FINANCIAL_SERVICES','NIFTY_NEXT_50',"
                            "'NIFTY_MIDCAP_150','NIFTY_SMALLCAP_250','NIFTY_IT','NIFTY_AUTO','NIFTY_PHARMA','NIFTY_METAL')"
                        )
                    )
                    conn.commit()
                except Exception as upd_exc:
                    logger.debug("v21 core flag update note: %s", upd_exc)
        _record_migration_version(active_engine, 21, "021_dynamic_nse_index_registry")

        # Migration 22: Quant Research Factory — Append-Only Experiment Registry, Global Trial Counter,
        # Feature Catalogue, Data Audits, Trade/Equity Ledgers & AI Idea Backlog
        from app.research_factory import models as rf_models  # noqa: F401

        for rf_tbl in (
            rf_models.RfGlobalLedger.__table__,
            rf_models.RfDataAuditSnapshot.__table__,
            rf_models.RfFeatureRegistry.__table__,
            rf_models.RfExperimentRegistry.__table__,
            rf_models.RfExperimentTrade.__table__,
            rf_models.RfExperimentEquity.__table__,
            rf_models.RfIdeaBacklog.__table__,
        ):
            rf_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 22, "022_quant_research_factory_foundation")

        # Migration 23: Phase E1 — Swing-Only Scope Lock (SWING_CNC_1_TO_5_SESSIONS), Trial Classification,
        # Excess-Over-Placebo Benchmarks & Structured Swing AI Idea Governance
        v23_additions: dict[str, dict[str, str]] = {
            "rf_global_ledger": {
                "canonical_profile": "VARCHAR(48) DEFAULT 'SWING_CNC_1_TO_5_SESSIONS' NOT NULL",
                "placebo_benchmarks_json": "TEXT DEFAULT '{}' NOT NULL",
            },
            "rf_experiment_registry": {
                "scope_category": "VARCHAR(40) DEFAULT 'UNCLASSIFIED_REQUIRES_REVIEW' NOT NULL",
                "execution_profile": "VARCHAR(48) DEFAULT 'SWING_CNC_1_TO_5_SESSIONS' NOT NULL",
                "holding_horizon_days": "INTEGER",
                "excess_vs_placebo_gross_pct": "DOUBLE PRECISION",
                "excess_vs_placebo_net_pct": "DOUBLE PRECISION",
            },
            "rf_idea_backlog": {
                "intended_entry_rule": "TEXT DEFAULT '' NOT NULL",
                "intended_exit_rule": "TEXT DEFAULT '' NOT NULL",
                "max_holding_sessions": "INTEGER DEFAULT 5 NOT NULL",
                "cost_assumption": "VARCHAR(64) DEFAULT 'SWING_CNC_1_TO_5_SESSIONS' NOT NULL",
                "expected_effect": "TEXT DEFAULT '' NOT NULL",
                "validation_method": "TEXT DEFAULT '' NOT NULL",
            },
        }
        insp23 = inspect(active_engine)
        existing_tables23 = set(insp23.get_table_names())
        with active_engine.connect() as conn:
            for tname, col_map in v23_additions.items():
                if tname not in existing_tables23:
                    continue
                cur_cols = {c["name"] for c in insp23.get_columns(tname)}
                for cname, ctype in col_map.items():
                    if cname not in cur_cols:
                        try:
                            conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {cname} {ctype}"))
                            conn.commit()
                        except Exception as col_exc:
                            logger.debug("v23 column note (%s.%s): %s", tname, cname, col_exc)
        _record_migration_version(active_engine, 23, "023_swing_scope_lock_and_trial_classification")

        # Migration 24: Phase E2 — Multi-Seed Placebo Distributions, Isolated Macro Series (India VIX),
        # Intraday-Confirmed Swing Entry Studies (A..H), and 15-Factor Loss Attribution Diagnostics
        for rf_e2_tbl in (
            rf_models.RfMacroSeriesDaily.__table__,
            rf_models.RfSwingEntryStudy.__table__,
        ):
            rf_e2_tbl.create(active_engine, checkfirst=True)

        v24_additions: dict[str, dict[str, str]] = {
            "rf_global_ledger": {
                "multi_seed_placebo_json": "TEXT DEFAULT '{}' NOT NULL",
            },
            "rf_experiment_registry": {
                "pit_qualification": "VARCHAR(48) DEFAULT 'SURVIVORSHIP_UPPER_BOUND' NOT NULL",
                "random_seed": "INTEGER",
                "placebo_matched_net_pct": "DOUBLE PRECISION",
                "placebo_z_score": "DOUBLE PRECISION",
                "entry_spec_json": "TEXT DEFAULT '{}' NOT NULL",
                "exit_spec_json": "TEXT DEFAULT '{}' NOT NULL",
                "loss_attribution_json": "TEXT DEFAULT '{}' NOT NULL",
            },
            "rf_idea_backlog": {
                "priority_score": "DOUBLE PRECISION DEFAULT 0.0 NOT NULL",
                "data_readiness_status": "VARCHAR(32) DEFAULT 'READY' NOT NULL",
            },
        }
        insp24 = inspect(active_engine)
        existing_tables24 = set(insp24.get_table_names())
        with active_engine.connect() as conn:
            for tname, col_map in v24_additions.items():
                if tname not in existing_tables24:
                    continue
                cur_cols = {c["name"] for c in insp24.get_columns(tname)}
                for cname, ctype in col_map.items():
                    if cname not in cur_cols:
                        try:
                            conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {cname} {ctype}"))
                            conn.commit()
                        except Exception as col_exc:
                            logger.debug("v24 column note (%s.%s): %s", tname, cname, col_exc)
        _record_migration_version(active_engine, 24, "024_phase_e2_execution_and_loss_diagnostics")

        # Migration 25: Resumable Unselected 15m Discovery Backfill Ledger & Append-Only Post-Holdout
        # Forward Execution Shadow Ledger (>2026-12-18 ONLY, Zerodha Primary / Upstox Secondary)
        for rf_v25_tbl in (
            rf_models.RfIntradayBackfillChunk.__table__,
            rf_models.RfForwardShadowSession.__table__,
            rf_models.RfForwardShadowLedger.__table__,
        ):
            rf_v25_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 25, "025_unselected_15m_backfill_and_forward_shadow_ledger")

        # Migration 26: Isolated Multibagger Lab Step 1 Foundation (`mb_*`, NSE_MULTIBAGGER_5Y_RESEARCH)
        from app.multibagger import models as mb_models

        for mb_v26_tbl in (
            mb_models.MbCompanyMaster.__table__,
            mb_models.MbSymbolHistory.__table__,
            mb_models.MbDailyPrice.__table__,
            mb_models.MbCorporateAction.__table__,
            mb_models.MbFilingInventory.__table__,
            mb_models.MbAuditRun.__table__,
            mb_models.MbWealthCohort.__table__,
        ):
            mb_v26_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 26, "026_multibagger_lab_step1_foundation")

        # Migration 27 & 28: Multibagger Full Pipeline Tables + Demerger/CA Proof Columns
        if not str(active_engine.url).startswith("sqlite"):
            with active_engine.begin() as conn:
                conn.execute(text("ALTER TABLE mb_corporate_actions ADD COLUMN IF NOT EXISTS upstox_adj_factor DOUBLE PRECISION NOT NULL DEFAULT 1.0"))
                conn.execute(text("ALTER TABLE mb_corporate_actions ADD COLUMN IF NOT EXISTS successor_company_id VARCHAR(48)"))
                conn.execute(text("ALTER TABLE mb_corporate_actions ADD COLUMN IF NOT EXISTS successor_symbol VARCHAR(40)"))
        for mb_v27_tbl in (
            mb_models.MbDemergerLink.__table__,
            mb_models.MbDataQualityFlag.__table__,
            mb_models.MbIngestionJob.__table__,
            mb_models.MbUniverseSnapshot.__table__,
            mb_models.MbPitFinancial.__table__,
            mb_models.MbPitShareholding.__table__,
            mb_models.MbPitAnnouncement.__table__,
            mb_models.MbCompanyDossier.__table__,
            mb_models.MbMatchedControl.__table__,
            mb_models.MbCommonDnaRun.__table__,
            mb_models.MbScreenerModel.__table__,
            mb_models.MbCandidateSnapshot.__table__,
        ):
            mb_v27_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 27, "027_multibagger_lab_full_pipeline_tables")
        if not str(active_engine.url).startswith("sqlite"):
            with active_engine.begin() as conn:
                conn.execute(text("ALTER TABLE mb_demerger_links ADD COLUMN IF NOT EXISTS successor_isin VARCHAR(20)"))
                conn.execute(text("ALTER TABLE mb_demerger_links ADD COLUMN IF NOT EXISTS upstox_parent_adjusted BOOLEAN NOT NULL DEFAULT FALSE"))
                conn.execute(text("ALTER TABLE mb_demerger_links ADD COLUMN IF NOT EXISTS upstox_parent_adj_factor DOUBLE PRECISION NOT NULL DEFAULT 1.0"))
                conn.execute(text("ALTER TABLE mb_daily_prices ALTER COLUMN volume TYPE BIGINT"))
                conn.execute(text("ALTER TABLE mb_universe_snapshots ALTER COLUMN volume TYPE BIGINT"))
        _record_migration_version(active_engine, 28, "028_multibagger_demerger_proof_columns")

        # Migration v29: widen Multibagger Lab status/label VARCHAR columns so descriptive status flags never truncate
        if not str(active_engine.url).startswith("sqlite"):
            with active_engine.begin() as conn:
                for alter_sql in (
                    "ALTER TABLE mb_matched_controls ALTER COLUMN match_quality TYPE VARCHAR(80)",
                    "ALTER TABLE mb_matched_controls ALTER COLUMN control_outcome_label TYPE VARCHAR(64)",
                    "ALTER TABLE mb_common_dna_runs ALTER COLUMN universe_scope TYPE VARCHAR(96)",
                    "ALTER TABLE mb_common_dna_runs ALTER COLUMN survivorship_flag TYPE VARCHAR(96)",
                    "ALTER TABLE mb_screener_models ALTER COLUMN model_kind TYPE VARCHAR(64)",
                    "ALTER TABLE mb_screener_models ALTER COLUMN validation_status TYPE VARCHAR(80)",
                    "ALTER TABLE mb_screener_models ALTER COLUMN survivorship_flag TYPE VARCHAR(96)",
                    "ALTER TABLE mb_candidate_snapshots ALTER COLUMN score_version TYPE VARCHAR(64)",
                    "ALTER TABLE mb_candidate_snapshots ALTER COLUMN ranking_label TYPE VARCHAR(64)",
                    "ALTER TABLE mb_candidate_snapshots ALTER COLUMN skeptic_verdict TYPE VARCHAR(64)",
                    "ALTER TABLE mb_company_dossiers ALTER COLUMN dossier_type TYPE VARCHAR(64)",
                    "ALTER TABLE mb_company_dossiers ALTER COLUMN skeptic_verdict TYPE VARCHAR(64)",
                    "ALTER TABLE mb_company_dossiers ALTER COLUMN confidence_label TYPE VARCHAR(64)",
                ):
                    conn.execute(text(alter_sql))
        _record_migration_version(active_engine, 29, "029_multibagger_widen_status_varchars")

        # Migration v30: Immutable Prospective Multibagger Tracking Ledger & Horizon Evaluations (Workstream 6)
        for mb_v30_tbl in (
            mb_models.MbProspectiveLedger.__table__,
            mb_models.MbProspectiveEvaluation.__table__,
        ):
            mb_v30_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 30, "030_multibagger_prospective_ledger")

        # Migration v31: Multibagger Lab V2 Paper Portfolio & Annual Report Refs (Zero Live Orders)
        for mb_v31_tbl in (
            mb_models.MbAnnualReportRef.__table__,
            mb_models.MbV2PaperPortfolio.__table__,
            mb_models.MbV2PaperPosition.__table__,
        ):
            mb_v31_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 31, "031_multibagger_v2_paper_portfolio_and_ar")

        # Migration v32: Strategy Evolution Lab (4 Isolated Domains + Cross-App PIT Intelligence Memory, Zero Live Orders)
        from app.strategy_evolution import models as evo_models
        for evo_tbl in (
            evo_models.EvoDomainGovernance.__table__,
            evo_models.EvoStrategyVersion.__table__,
            evo_models.EvoExperiment.__table__,
            evo_models.EvoTradeMemory.__table__,
            evo_models.EvoSignalSkipMemory.__table__,
            evo_models.EvoFailureAttribution.__table__,
            evo_models.EvoHypothesis.__table__,
            evo_models.EvoRejectedGraveyard.__table__,
            evo_models.EvoShadowSession.__table__,
            evo_models.EvoShadowPosition.__table__,
            evo_models.EvoSchedulerJob.__table__,
            evo_models.EvoSystemHeartbeat.__table__,
        ):
            evo_tbl.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 32, "032_strategy_evolution_lab_4domains")

        # Migration v33: Strategy Evolution Lab Phase 1 (Standalone Worker Lease/Fencing Token,
        # Honest Operational Health Telemetry, Multi-Cause Attribution Confidence & Clustered Stats)
        evo_models.EvoWorkerLease.__table__.create(active_engine, checkfirst=True)
        v33_alters = [
            ("evo_failure_attributions", "attribution_confidence", "DOUBLE PRECISION NOT NULL DEFAULT 0.5"),
            ("evo_failure_attributions", "confidence_tier", "VARCHAR(16) NOT NULL DEFAULT 'MEDIUM'"),
            ("evo_failure_attributions", "rules_version", "VARCHAR(48) NOT NULL DEFAULT 'ATTR_RULES_V2.0_MULTICAUSE'"),
            ("evo_failure_attributions", "independent_episodes", "INTEGER NOT NULL DEFAULT 0"),
            ("evo_failure_attributions", "effective_sample_size", "DOUBLE PRECISION NOT NULL DEFAULT 0.0"),
            ("evo_scheduler_jobs", "worker_id", "VARCHAR(128)"),
            ("evo_scheduler_jobs", "fencing_token", "INTEGER"),
            ("evo_scheduler_jobs", "checkpoint_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("evo_scheduler_jobs", "heartbeat_at", "TIMESTAMPTZ"),
            ("evo_system_heartbeats", "execution_state", "VARCHAR(32) NOT NULL DEFAULT 'IDLE'"),
            ("evo_system_heartbeats", "worker_id", "VARCHAR(128)"),
            ("evo_system_heartbeats", "pid", "INTEGER"),
            ("evo_system_heartbeats", "hostname", "VARCHAR(128)"),
            ("evo_system_heartbeats", "software_version", "VARCHAR(64)"),
            ("evo_system_heartbeats", "current_job", "VARCHAR(128)"),
            ("evo_system_heartbeats", "current_domain", "VARCHAR(32)"),
            ("evo_system_heartbeats", "last_successful_experiment_id", "VARCHAR(64)"),
            ("evo_system_heartbeats", "last_error", "TEXT"),
            ("evo_system_heartbeats", "consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
            ("evo_system_heartbeats", "ws_connection_state", "VARCHAR(32) NOT NULL DEFAULT 'DISCONNECTED'"),
            ("evo_system_heartbeats", "last_received_tick_utc", "TIMESTAMPTZ"),
            ("evo_system_heartbeats", "last_market_data_utc", "TIMESTAMPTZ"),
            ("evo_system_heartbeats", "fencing_token", "INTEGER"),
        ]
        inspector_v33 = inspect(active_engine)
        is_pg = active_engine.dialect.name == "postgresql"
        with active_engine.begin() as conn_v33:
            for tbl_name, col_name, col_ddl in v33_alters:
                if not inspector_v33.has_table(tbl_name):
                    continue
                existing_cols = {c["name"] for c in inspector_v33.get_columns(tbl_name)}
                if col_name not in existing_cols:
                    ddl_clean = col_ddl if is_pg else col_ddl.replace("DOUBLE PRECISION", "REAL").replace("TIMESTAMPTZ", "TIMESTAMP")
                    conn_v33.execute(text(f"ALTER TABLE {tbl_name} ADD COLUMN {col_name} {ddl_clean}"))
        _record_migration_version(active_engine, 33, "033_strategy_evolution_phase1_ops_pit_multicause")

        # Migration v34: Strategy Evolution Lab Phase 2 (Ingestion Reconciliation Accounting & Dead-Letter Queue)
        evo_models.EvoIngestionReconciliation.__table__.create(active_engine, checkfirst=True)
        v34_alters = [
            ("evo_scheduler_jobs", "retry_count", "INTEGER NOT NULL DEFAULT 0"),
            ("evo_scheduler_jobs", "max_retries", "INTEGER NOT NULL DEFAULT 3"),
            ("evo_scheduler_jobs", "dead_letter_reason", "TEXT"),
        ]
        inspector_v34 = inspect(active_engine)
        with active_engine.begin() as conn_v34:
            for tbl_name, col_name, col_ddl in v34_alters:
                if not inspector_v34.has_table(tbl_name):
                    continue
                existing_cols = {c["name"] for c in inspector_v34.get_columns(tbl_name)}
                if col_name not in existing_cols:
                    conn_v34.execute(text(f"ALTER TABLE {tbl_name} ADD COLUMN {col_name} {col_ddl}"))
        _record_migration_version(active_engine, 34, "034_strategy_evolution_phase2_reconciliation_dlq")

        # Migration v35: Phase 2.1 Exact Reconciliation Accounting (`raw = dup + ingested + excluded + pending`)
        v35_alters = [
            ("evo_ingestion_reconciliation", "explicitly_excluded_count", "INTEGER NOT NULL DEFAULT 0"),
            ("evo_ingestion_reconciliation", "pending_count", "INTEGER NOT NULL DEFAULT 0"),
            ("evo_ingestion_reconciliation", "exclusion_reason", "TEXT"),
        ]
        inspector_v35 = inspect(active_engine)
        with active_engine.begin() as conn_v35:
            for tbl_name, col_name, col_ddl in v35_alters:
                if not inspector_v35.has_table(tbl_name):
                    continue
                existing_cols = {c["name"] for c in inspector_v35.get_columns(tbl_name)}
                if col_name not in existing_cols:
                    conn_v35.execute(text(f"ALTER TABLE {tbl_name} ADD COLUMN {col_name} {col_ddl}"))
        _record_migration_version(active_engine, 35, "035_strategy_evolution_phase21_exact_reconciliation")

        # Migration v36: 24/7 Operations & Research Monitor (`evo_ops_events`, `evo_ops_reports`)
        from app.strategy_evolution.models import EvoOpsEvent, EvoOpsReport
        EvoOpsEvent.__table__.create(active_engine, checkfirst=True)
        EvoOpsReport.__table__.create(active_engine, checkfirst=True)
        _record_migration_version(active_engine, 36, "036_strategy_evolution_ops_monitor_and_reports")

    except Exception as exc:
        logger.warning("Schema migration warning: %s", exc)


def initialize_database() -> None:
    global engine, _using_sqlite_fallback
    from sqlalchemy import text
    from app import config as _app_cfg

    active = _require_engine()
    if not _using_sqlite_fallback and not DATABASE_URL.startswith("sqlite"):
        try:
            with active.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception as exc:
            env_name = (_app_cfg.APP_ENV or "development").strip().lower()
            if env_name not in {"local", "development", "dev", "test"}:
                raise RuntimeError(
                    f"PostgreSQL is mandatory in APP_ENV='{env_name}' (no silent SQLite fallback allowed): {type(exc).__name__}"
                ) from exc
            logger.warning(
                "Configured PostgreSQL is unreachable (%s). Immediately switching to local SQLite (marketlab.db) to eliminate startup delays.",
                type(exc).__name__,
            )
            engine = create_engine("sqlite:///marketlab.db", connect_args={"check_same_thread": False})
            _using_sqlite_fallback = True
            SessionLocal.configure(bind=engine)
            active = engine

    Base.metadata.create_all(bind=active)
    _run_schema_migrations(active)
    seed_default_strategies()
    try:
        with SessionLocal() as session:
            backfill_swing_runs_to_backtest_runs(session)
    except Exception as bf_exc:
        logger.debug("Swing run backfill note: %s", bf_exc)


def verify_database_schema(active_engine=None) -> dict[str, Any]:
    """Verify tables, columns, unique constraints, migration versions, and exact index definitions."""
    from sqlalchemy import inspect

    target_engine = active_engine or _require_engine()
    inspector = inspect(target_engine)
    table_names = set(inspector.get_table_names())

    tables_status: dict[str, bool] = {}
    column_mismatches: dict[str, dict[str, list[str]]] = {}
    for model_table_name, model_table in Base.metadata.tables.items():
        present = model_table_name in table_names
        tables_status[model_table_name] = present
        if present:
            actual_cols = {c["name"] for c in inspector.get_columns(model_table_name)}
            expected_cols = {c.name for c in model_table.columns}
            missing = sorted(expected_cols - actual_cols)
            if missing:
                column_mismatches[model_table_name] = {"missing_columns": missing}

    indexes_status: dict[str, dict[str, Any]] = {}
    for idx_name, spec in CRITICAL_INDEX_SPECS.items():
        indexes_status[idx_name] = _inspect_index_definition(
            target_engine,
            spec["table"],
            idx_name,
            spec["columns"],
            expected_unique=spec["unique"],
        )

    constraints_status: dict[str, bool] = {}
    for tbl, uq_name, uq_cols in (
        ("chart_candles", "uq_chart_candle_key_interval_time", ["instrument_key", "interval", "candle_time"]),
        ("candle_cache_ranges", "uq_candle_cache_ranges_key_int_dates", ["instrument_key", "interval", "start_date", "end_date"]),
    ):
        if tbl in table_names:
            uqs = inspector.get_unique_constraints(tbl)
            constraints_status[uq_name] = any(
                u.get("name") == uq_name and list(u.get("column_names") or []) == uq_cols
                for u in uqs
            )
        else:
            constraints_status[uq_name] = False

    applied_migrations: list[int] = []
    if "schema_migrations" in table_names:
        try:
            with SessionLocal() as session:
                applied_migrations = list(
                    session.scalars(select(SchemaMigrationRecord.version).order_by(SchemaMigrationRecord.version.asc())).all()
                )
        except Exception:
            applied_migrations = []

    is_healthy = (
        all(tables_status.get(t, False) for t in ("chart_candles", "candle_cache_ranges", "backtest_runs", "backtest_trades"))
        and not column_mismatches
        and all(idx["is_correct"] for idx in indexes_status.values())
        and all(constraints_status.values())
    )

    return {
        "dialect": target_engine.dialect.name,
        "healthy": is_healthy,
        "tables": tables_status,
        "column_mismatches": column_mismatches,
        "constraints": constraints_status,
        "indexes": indexes_status,
        "migrations": {
            "applied_versions": applied_migrations,
            "latest_expected_version": SCHEMA_MIGRATION_VERSIONS[-1][0],
        },
        "pool": get_pool_status(target_engine),
    }


def ping_database() -> bool:
    global engine, _using_sqlite_fallback
    from sqlalchemy import text

    active = _require_engine()
    try:
        with active.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        if not _using_sqlite_fallback and not DATABASE_URL.startswith("sqlite"):
            logger.info("ping_database failed on PostgreSQL (%s); switching to local SQLite", type(exc).__name__)
            engine = create_engine("sqlite:///marketlab.db", connect_args={"check_same_thread": False})
            _using_sqlite_fallback = True
            SessionLocal.configure(bind=engine)
            try:
                Base.metadata.create_all(bind=engine)
                _run_schema_migrations(engine)
                seed_default_strategies()
                return True
            except Exception:
                return False
        return False


# ============================================================================
# Candle Persistence
# ============================================================================

def _ist_day_bounds_utc(start_date: date, end_date: date) -> tuple[datetime, datetime]:
    """Return inclusive UTC timestamps spanning [start_date 00:00:00 IST, end_date 23:59:59 IST]."""
    start_dt = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=IST).astimezone(timezone.utc)
    end_dt = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=IST).astimezone(timezone.utc)
    return start_dt, end_dt


_PG_UPSERT_BATCH_ROWS = 2000      # 2000 * 8 cols = 16,000 bind params (PostgreSQL wire limit is 65,535)
_SQLITE_UPSERT_BATCH_ROWS = 500   # 500 * 8 cols = 4,000 bind params (SQLite limit is 32,766)


def _upsert_candles_in_session(session, dialect: str, instrument_key: str, interval: str, candles: Iterable[dict]) -> int:
    deduped_by_time: dict[datetime, dict[str, Any]] = {}
    for c in candles:
        ct = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc)
        deduped_by_time[ct] = {
            "instrument_key": instrument_key,
            "interval": interval,
            "candle_time": ct,
            "open": float(c["open"]),
            "high": float(c["high"]),
            "low": float(c["low"]),
            "close": float(c["close"]),
            "volume": int(c["volume"]) if c.get("volume") is not None else None,
        }
    rows = [deduped_by_time[ct] for ct in sorted(deduped_by_time)]
    if not rows:
        return 0
    if dialect == "postgresql":
        for offset in range(0, len(rows), _PG_UPSERT_BATCH_ROWS):
            batch = rows[offset : offset + _PG_UPSERT_BATCH_ROWS]
            statement = pg_insert(CandleRecord).values(batch)
            statement = statement.on_conflict_do_update(
                index_elements=["instrument_key", "interval", "candle_time"],
                set_={key: getattr(statement.excluded, key) for key in ("open", "high", "low", "close", "volume")},
            )
            session.execute(statement)
        return len(rows)
    if dialect == "sqlite":
        for offset in range(0, len(rows), _SQLITE_UPSERT_BATCH_ROWS):
            batch = rows[offset : offset + _SQLITE_UPSERT_BATCH_ROWS]
            statement = sqlite_insert(CandleRecord).values(batch)
            statement = statement.on_conflict_do_update(
                index_elements=["instrument_key", "interval", "candle_time"],
                set_={key: getattr(statement.excluded, key) for key in ("open", "high", "low", "close", "volume")},
            )
            session.execute(statement)
        return len(rows)

    for row in rows:
        record = session.scalar(
            select(CandleRecord).where(
                CandleRecord.instrument_key == row["instrument_key"],
                CandleRecord.interval == row["interval"],
                CandleRecord.candle_time == row["candle_time"],
            )
        )
        if record is None:
            session.add(CandleRecord(**row))
        else:
            for key, value in row.items():
                setattr(record, key, value)
    return len(rows)


def upsert_candles(instrument_key: str, interval: str, candles: Iterable[dict]) -> int:
    """Idempotently save fixture or real candles, replacing existing candles at same key/time."""
    active_engine = _require_engine()
    dialect = active_engine.dialect.name
    with SessionLocal.begin() as session:
        return _upsert_candles_in_session(session, dialect, instrument_key, interval, candles)


def get_cached_candles(instrument_key: str, interval: str, start_dt: datetime, end_dt: datetime) -> list[dict[str, Any]]:
    """Retrieve chronologically ordered candles from persistence for backtesting or chart."""
    if engine is None:
        return []
    with SessionLocal() as session:
        records = session.scalars(
            select(CandleRecord)
            .where(
                CandleRecord.instrument_key == instrument_key,
                CandleRecord.interval == interval,
                CandleRecord.candle_time >= start_dt,
                CandleRecord.candle_time <= end_dt,
            )
            .order_by(CandleRecord.candle_time.asc())
        ).all()
        return [
            {
                "time": int(record.candle_time.timestamp()),
                "open": record.open,
                "high": record.high,
                "low": record.low,
                "close": record.close,
                "volume": record.volume,
            }
            for record in records
        ]


def get_missing_candle_ranges(
    instrument_key: str,
    interval: str,
    start_date: date,
    end_date: date,
) -> list[tuple[date, date]]:
    """Compute exact uncovered calendar subranges in [start_date, end_date].

    Also verifies that covering CandleCacheRangeRecord rows have not lost underlying
    chart_candles rows; any corrupted range metadata record is evicted automatically.
    """
    if engine is None or start_date > end_date:
        return [(start_date, end_date)] if start_date <= end_date else []

    with SessionLocal.begin() as session:
        overlapping = list(
            session.scalars(
                select(CandleCacheRangeRecord)
                .where(
                    CandleCacheRangeRecord.instrument_key == instrument_key,
                    CandleCacheRangeRecord.interval == interval,
                    CandleCacheRangeRecord.end_date >= start_date,
                    CandleCacheRangeRecord.start_date <= end_date,
                )
                .order_by(CandleCacheRangeRecord.start_date.asc(), CandleCacheRangeRecord.end_date.asc())
            ).all()
        )

        valid_ranges: list[tuple[date, date]] = []
        for rec in overlapping:
            if rec.candle_count > 0:
                r_start_dt, r_end_dt = _ist_day_bounds_utc(rec.start_date, rec.end_date)
                actual_count = int(
                    session.scalar(
                        select(func.count())
                        .select_from(CandleRecord)
                        .where(
                            CandleRecord.instrument_key == instrument_key,
                            CandleRecord.interval == interval,
                            CandleRecord.candle_time >= r_start_dt,
                            CandleRecord.candle_time <= r_end_dt,
                        )
                    )
                    or 0
                )
                if actual_count < rec.candle_count:
                    logger.warning(
                        "Evicting stale cache range %s %s [%s -> %s]: expected %d candles, found %d",
                        instrument_key, interval, rec.start_date, rec.end_date, rec.candle_count, actual_count,
                    )
                    session.delete(rec)
                    continue
            valid_ranges.append((rec.start_date, rec.end_date))

    missing: list[tuple[date, date]] = []
    cursor = start_date
    for r_start, r_end in valid_ranges:
        if r_start > cursor:
            missing.append((cursor, min(end_date, r_start - timedelta(days=1))))
        if r_end >= cursor:
            cursor = r_end + timedelta(days=1)
        if cursor > end_date:
            break

    if cursor <= end_date:
        missing.append((cursor, end_date))
    return missing


def is_candle_range_cached(instrument_key: str, interval: str, start_date: date, end_date: date) -> bool:
    """Check if the requested range [start_date, end_date] is completely covered by verified cached ranges."""
    if engine is None or start_date > end_date:
        return False
    return len(get_missing_candle_ranges(instrument_key, interval, start_date, end_date)) == 0


def _record_cached_candle_range_in_session(
    session,
    instrument_key: str,
    interval: str,
    start_date: date,
    end_date: date,
) -> int:
    """Coalesce strictly adjacent (1-day) or overlapping ranges and compute exact deduplicated candle_count."""
    if start_date > end_date:
        return 0
    # Strict 1-day adjacency: never bridge across a 2-day gap (which could skip an unfetched weekday).
    touch_start = start_date - timedelta(days=1)
    touch_end = end_date + timedelta(days=1)
    overlapping = list(
        session.scalars(
            select(CandleCacheRangeRecord).where(
                CandleCacheRangeRecord.instrument_key == instrument_key,
                CandleCacheRangeRecord.interval == interval,
                CandleCacheRangeRecord.start_date <= touch_end,
                CandleCacheRangeRecord.end_date >= touch_start,
            )
        ).all()
    )
    all_starts = [start_date] + [r.start_date for r in overlapping]
    all_ends = [end_date] + [r.end_date for r in overlapping]
    merged_start = min(all_starts)
    merged_end = max(all_ends)

    for old in overlapping:
        session.delete(old)
    session.flush()

    m_start_dt, m_end_dt = _ist_day_bounds_utc(merged_start, merged_end)
    exact_count = int(
        session.scalar(
            select(func.count())
            .select_from(CandleRecord)
            .where(
                CandleRecord.instrument_key == instrument_key,
                CandleRecord.interval == interval,
                CandleRecord.candle_time >= m_start_dt,
                CandleRecord.candle_time <= m_end_dt,
            )
        )
        or 0
    )

    new_range = CandleCacheRangeRecord(
        instrument_key=instrument_key,
        interval=interval,
        start_date=merged_start,
        end_date=merged_end,
        candle_count=exact_count,
        last_fetched_at=datetime.now(timezone.utc),
    )
    session.add(new_range)
    return exact_count


def record_cached_candle_range(
    instrument_key: str,
    interval: str,
    start_date: date,
    end_date: date,
    candle_count: int = 0,
) -> None:
    """Record a cached candle range, coalescing strictly adjacent or overlapping ranges without double-counting."""
    if engine is None or start_date > end_date:
        return
    with SessionLocal.begin() as session:
        _record_cached_candle_range_in_session(session, instrument_key, interval, start_date, end_date)


def save_candles_and_record_range(
    instrument_key: str,
    interval: str,
    candles: Iterable[dict],
    finalized_start: date | None,
    finalized_end: date | None,
) -> int:
    """Atomically upsert candles and record finalized range coverage in a single database transaction."""
    active_engine = _require_engine()
    dialect = active_engine.dialect.name
    with SessionLocal.begin() as session:
        written = _upsert_candles_in_session(session, dialect, instrument_key, interval, candles)
        if finalized_start is not None and finalized_end is not None and finalized_start <= finalized_end:
            _record_cached_candle_range_in_session(
                session,
                instrument_key,
                interval,
                finalized_start,
                finalized_end,
            )
        return written


# ============================================================================
# Strategy Management Persistence
# ============================================================================

DEFAULT_ORB_BASELINE_STRATEGY = {
    "id": "strat_orb_baseline",
    "name": "ORB Baseline v0.1 (Unconstrained)",
    "description": "Controlled quantitative research baseline for Opening Range Breakout (ORB v0.1). 15m opening range, 1.0pt buffer, 09:30-11:30 entry, opposite boundary stop with 0pt buffer, 2R target, max 1 trade/session, with all optional filters (extension, ATR, PDH/PDL room, stop-distance limits) disabled.",
    "strategy_type": "orb_version1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "breakout_buffer_points": 1.0,
        "entry_mode": "breakout_confirmation",
        "entry_confirmation": "candle_close",
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "direction": "both",
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 0.0,
        "risk_reward_ratio": 2.0,
        "intraday_squareoff_time": "15:15",
        "max_trades_per_day": 1,
        "max_daily_loss": 15000.0,
        "pdh_pdl_filter": False,
        "check_opposing_pdh_pdl_room": False,
        "range_filter_enabled": False,
        "max_entry_extension_points": 0.0,
        "max_entry_extension_atr_mult": None,
        "min_stop_distance_points": 0.0,
        "max_stop_distance_points": 0.0,
        "max_stop_atr_mult": None,
    },
}

DEFAULT_ORB_VERSION1_STRATEGY = {
    "id": "strat_orb_version1",
    "name": "ORB-version1",
    "description": "Systematic Opening Range Breakout (ORB-version1) conforming to quantitative field guide. Adaptive structural/ATR stops, 2R target enforcement, retest confirmation, failed breakout invalidation, strict risk budgeting, and mandatory 15:15 square-off.",
    "strategy_type": "orb_version1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "risk_reward_ratio": 2.0,
        "breakout_buffer_points": 1.0,
        "stop_loss_mode": "structure",
        "stop_loss_type": "or_opposite",
        "stop_loss_points": 35.0,
        "max_stop_distance_points": 75.0,
        "min_stop_distance_points": 10.0,
        "max_stop_atr_mult": 3.0,
        "atr_period": 14,
        "atr_multiplier": 1.5,
        "structural_stop_buffer": 2.0,
        "entry_mode": "breakout_confirmation",
        "retest_tolerance_points": 5.0,
        "retest_window_bars": 3,
        "max_entry_extension_points": 50.0,
        "max_entry_extension_atr_mult": 1.5,
        "check_opposing_pdh_pdl_room": True,
        "entry_confirmation": "candle_close",
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
        "max_trades_per_day": 1,
        "max_daily_loss": 15000.0,
        "direction": "both",
        "pdh_pdl_filter": False,
        "pdh_pdl_buffer_pct": 0.05,
        "range_filter_enabled": False,
        "min_range_points": 10.0,
        "max_range_points": 300.0,
    },
}

DEFAULT_ORB_STRATEGY = {
    "id": "strat_india_orb_pdh_pdl",
    "name": "India 15m ORB + PDH/PDL Strategy",
    "description": "Flagship Track A & B strategy. Captures Opening Range Breakouts from 09:15-09:30 IST regular session with Previous Day High/Low confirmation, 1:2 Risk/Reward, and mandatory 15:15 IST square-off.",
    "strategy_type": "india_orb_pdh_pdl",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "pdh_pdl_filter": True,
        "pdh_pdl_buffer_pct": 0.05,
        "risk_reward_ratio": 2.0,
        "stop_loss_type": "or_midpoint",
        "stop_loss_points": 35.0,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
        "max_trades_per_day": 2,
        "max_daily_loss": 15000.0,
    },
}

DEFAULT_EMA_PULLBACK = {
    "id": "strat_ema_trend_pullback",
    "name": "NIFTY 20/50 EMA Trend Pullback",
    "description": "Trend-following intraday strategy. Enters on price pullback to 20 EMA aligned with 50 EMA slope, targeting 1:1.5 Risk/Reward with trailing stop.",
    "strategy_type": "ema_pullback",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": {
        "fast_ema": 20,
        "slow_ema": 50,
        "risk_reward_ratio": 1.5,
        "stop_loss_points": 25.0,
        "permitted_entry_start": "09:45",
        "permitted_entry_end": "14:00",
        "intraday_squareoff_time": "15:15",
        "max_trades_per_day": 3,
        "max_daily_loss": 12000.0,
    },
}

DEFAULT_INVERSE_EMA_PULLBACK = {
    "id": "strat_inverse_ema_pullback",
    "name": "NIFTY 20/50 EMA Inverse Pullback",
    "description": "Exact directional inverse of NIFTY 20/50 EMA Trend Pullback (InverseEmaPullbackStrategy). Evaluates identical 20/50 EMA pullback conditions, timing window, and trade limits, reversing every LONG to SHORT and every SHORT to LONG with recalculated stop-loss and target.",
    "strategy_type": "inverse_ema_pullback",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": {
        "fast_ema": 20,
        "slow_ema": 50,
        "risk_reward_ratio": 1.5,
        "stop_loss_points": 25.0,
        "permitted_entry_start": "09:45",
        "permitted_entry_end": "14:00",
        "intraday_squareoff_time": "15:15",
        "max_trades_per_day": 3,
        "max_daily_loss": 12000.0,
    },
}


DEFAULT_ORB_VERSION2_STRATEGY = {
    "id": "strat_orb_version2",
    "name": "ORB Multi-Timeframe v0.2 (HTF Setup / LTF Entry)",
    "description": "Systematic Multi-Timeframe Opening Range Breakout (ORB-version2). Builds range from 1-minute source candles [09:15, 09:30) IST, confirms breakout setup on completed higher-timeframe candles (15m/30m/1h), and executes entry on confirmed lower-timeframe candles (1m/3m/5m) with zero look-ahead bias and explainable risk sizing.",
    "strategy_type": "orb_version2",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "setup_confirmation": "candle_close",
        "entry_confirmation": "candle_close",
        "entry_mode": "breakout_confirmation",
        "retest_tolerance_points": 5.0,
        "retest_window_bars": 6,
        "breakout_buffer_points": 1.0,
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 2.0,
        "risk_reward_ratio": 2.0,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
        "pdh_pdl_filter": False,
        "check_opposing_pdh_pdl_room": False,
        "range_filter_enabled": False,
        "max_entry_extension_points": 0.0,
        "max_entry_extension_atr_mult": None,
    },
}

DEFAULT_ORB_VERSION2_2_STRATEGY = {
    "id": "strat_orb_version2_2",
    "name": "ORB Multi-Timeframe v2.2 (Chronological HTF/LTF + Prev-Extreme)",
    "description": "Hardened Multi-Timeframe Opening Range Breakout (OrbVersion2.2Strategy). Enforces chronological HTF/LTF state-machine invalidation, requires LTF confirmation close to break the previous LTF candle's high (Long) or low (Short), expires stale setups after max_confirm_bars (default 3 bars), validates input timeframe streams, and enforces ATR + point extension protection.",
    "strategy_type": "orb_version2_2",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "entry_mode": "breakout_confirmation",
        "breakout_buffer_points": 1.0,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 3,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "max_entry_extension_points": 50.0,
        "max_entry_extension_atr_mult": 2.5,
        "atr_period": 14,
        "risk_reward_ratio": 2.0,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
    },
}

DEFAULT_ORB_V2_FAILED_BREAKOUTS = {
    "id": "strat_orb_v2_failed_breakouts",
    "name": "OrbVersion2Strategy_FailedBreakouts",
    "description": "Optimised for Research Audit Sections 2 & 3 ('The biggest problem: Failed breakouts'). Eliminates 1–3 bar immediate failed breakouts via 1-bar immediate LTF momentum follow-through (max_confirm_bars=1), 35-pt anti-exhaustion extension cap, breakout candle body/range >= 0.30, 3-pt breakout clearance buffer, and next-bar opening price validation outside OR.",
    "strategy_type": "orb_version2_failed_breakouts",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 3.0,
        "min_breakout_buffer_points": 3.0,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 1,
        "min_body_to_range_ratio": 0.30,
        "max_entry_extension_points": 35.0,
        "max_entry_extension_atr_mult": 2.0,
        "require_next_open_outside_or": True,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
    },
}

DEFAULT_ORB_V2_CHART_REVEALS = {
    "id": "strat_orb_v2_chart_reveals",
    "name": "OrbVersion2Strategy_ChartReveals",
    "description": "Optimised for Research Audit Section 4 ('What the individual charts reveal' — Pattern A: Breakout without acceptance & Pattern B: Initial profit followed by reversal). Combines Version A/B breakout acceptance, 35-pt anti-chase limit, OR Midpoint structural stop, and multi-stage MFE profit protection (0.40R risk cut, 0.75R breakeven lock, 0.90R swing protection, 1.00R +0.50R gain lock).",
    "strategy_type": "orb_version2_chart_reveals",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 3.0,
        "min_breakout_buffer_points": 3.0,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 3,
        "max_entry_extension_points": 35.0,
        "require_next_open_outside_or": True,
        "enable_profit_protection": True,
        "profit_protect_activation_r": 0.40,
        "profit_protect_stop_r": -0.45,
        "profit_protect_breakeven_r": 0.75,
        "profit_protect_be_offset_points": 2.0,
        "swing_trail_activation_r": 0.90,
        "profit_lock_1r_trigger": 1.00,
        "profit_lock_1r_floor": 0.50,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_midpoint",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
    },
}

DEFAULT_ORB_V2_DIRECTIONAL_TIMING = {
    "id": "strat_orb_v2_directional_timing",
    "name": "OrbVersion2Strategy_DirectionalTiming",
    "description": "Optimised for Research Audit Section 5 ('Directional & timing edge'). Preserves balanced LONG & SHORT participation while filtering out the losing 10:25–11:05 and 11:25–11:35 IST mid-morning chop windows to isolate the high-conviction 10:15 & 11:15 IST institutional expansion waves, paired with Opening Range width regime bounds (25–120 pts).",
    "strategy_type": "orb_version2_directional_timing",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 2.5,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 3,
        "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
        "min_or_width_points": 25.0,
        "max_or_width_points": 120.0,
        "max_entry_extension_points": 40.0,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:20",
        "intraday_squareoff_time": "15:15",
    },
}

DEFAULT_ORB_V2_CODE_FIXES = {
    "id": "strat_orb_v2_code_fixes",
    "name": "OrbVersion2Strategy_CodeFixes",
    "description": "Optimised for Research Audit Section 6 ('Code-level execution & signal fixes A–D'). Enforces volatility-adjusted breakout buffer B = max(3.0, 0.12 * ATR_LTF), next-bar opening price validation against breakout boundary + 0.75x ATR max gap guard, non-bypassable contiguous previous-LTF-extreme break, and complete stream/OR/09:30-bucket integrity.",
    "strategy_type": "orb_version2_code_fixes",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 3.0,
        "min_breakout_buffer_points": 3.0,
        "volatility_buffer_atr_mult": 0.12,
        "require_next_open_outside_or": True,
        "next_open_check_with_buffer": True,
        "max_entry_gap_atr_mult": 0.75,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 3,
        "max_entry_extension_points": 35.0,
        "max_entry_extension_atr_mult": 2.0,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
    },
}

DEFAULT_ORB_VERSION2_3_STRATEGY = {
    "id": "strat_orb_version2_3",
    "name": "ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3)",
    "description": "Flagship ORB v2.3 Research Synthesis (Sections 8, 9 & 10). Unifies Priority 0 breakout acceptance (next-bar open boundary validation, 0.75x ATR gap guard, volatility buffer B = max(3.0, 0.12*ATR)), Priority 1 candle quality & prime session windows (body >= 0.20, <= 35pt extension, 10:15/11:15 expansion focus, OR regime bounds 20–130 pts), Priority 2 multi-stage MFE profit protection + OR Midpoint stop, and 13-point Trade-Quality Analytics.",
    "strategy_type": "orb_version2_3",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 3.0,
        "min_breakout_buffer_points": 3.0,
        "volatility_buffer_atr_mult": 0.12,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 3,
        "min_body_to_range_ratio": 0.20,
        "max_entry_extension_points": 35.0,
        "max_entry_extension_atr_mult": 2.0,
        "require_next_open_outside_or": True,
        "next_open_check_with_buffer": False,
        "max_entry_gap_atr_mult": 0.75,
        "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
        "min_or_width_points": 20.0,
        "max_or_width_points": 130.0,
        "enable_profit_protection": True,
        "profit_protect_activation_r": 0.75,
        "profit_protect_stop_r": -0.60,
        "profit_protect_breakeven_r": 1.00,
        "profit_protect_be_offset_points": 2.0,
        "swing_trail_activation_r": 1.20,
        "profit_lock_1r_trigger": 1.35,
        "profit_lock_1r_floor": 0.50,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_midpoint",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:20",
        "intraday_squareoff_time": "15:15",
    },
}


DEFAULT_ORB_V2_FAILED_WF1 = {
    "id": "strat_orb_v2_failed_wf1",
    "name": "ORB FailedBreakouts WF v1",
    "description": "[RESEARCH / PAPER PRESET] Walk-Forward Candidate S1 (Secondary Specialised Breakout-Quality Selection). Selected on 2022–2025 discovery/validation without consulting 2026 holdout: enforces 1-bar confirmation, body/range >= 0.35 (FB-G), volatility buffer B = max(3.0, 0.08*ATR) (BUF-C), and 35pt / 2.0x ATR extension cap. NIFTY 2022–2026 benchmark: 78T, PF 2.89, +0.343R 2026 holdout (n=4). Not enabled for live automated trading.",
    "strategy_type": "orb_v2_failed_wf1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 3.0,
        "min_breakout_buffer_points": 3.0,
        "volatility_buffer_atr_mult": 0.08,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 1,
        "min_body_to_range_ratio": 0.35,
        "max_entry_extension_points": 35.0,
        "max_entry_extension_atr_mult": 2.0,
        "require_next_open_outside_or": True,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "intraday_squareoff_time": "15:15",
    },
}

DEFAULT_ORB_V2_TIMING_WF1 = {
    "id": "strat_orb_v2_timing_wf1",
    "name": "ORB DirectionalTiming WF v1",
    "description": "[RESEARCH / PAPER PRESET] Walk-Forward Candidate S3 (Leading Priority Candidate). Selected on 2022–2025 discovery/validation without consulting 2026 holdout: pairs DirectionalTiming (10:15/11:15 IST expansion focus, 25–120pt OR bounds, LONG & SHORT) with causal completed-30m EMA9/EMA21 + slope agreement (completed_htf_ema). NIFTY 2022–2026 benchmark: 76T, PF 3.30, MaxDD 1.38%, +0.243R 2026 holdout (n=8). Not enabled for live automated trading.",
    "strategy_type": "orb_v2_timing_wf1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 2.5,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 3,
        "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
        "min_or_width_points": 25.0,
        "max_or_width_points": 120.0,
        "max_entry_extension_points": 40.0,
        "require_htf_trend_agreement": True,
        "trend_filter_mode": "completed_htf_ema",
        "htf_ema_alignment": "exchange_clock",
        "ema_fast_period": 9,
        "ema_slow_period": 21,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_opposite",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:20",
        "intraday_squareoff_time": "15:15",
    },
}

DEFAULT_ORB_V2_3_PRUNED_WF1 = {
    "id": "strat_orb_v2_3_pruned_wf1",
    "name": "ORB Multi-Timeframe v2.3 Pruned WF v1",
    "description": "[RESEARCH / PAPER PRESET] Walk-Forward Candidate S5 (Parallel Challenger alongside untouched v2.3). Selected on 2022–2025 leave-one-out validation without consulting 2026 holdout: disables unhelpful 0.12*ATR volatility buffer and premature MFE profit protection while retaining OR Midpoint stop (V23-SL-HYB kept experimental). NIFTY 2022–2026 benchmark: 79T, PF 2.47, +0.536R 2024–26 OOS, +0.384R 2026 holdout (n=5). Not enabled for live automated trading.",
    "strategy_type": "orb_v2_3_pruned_wf1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": {
        "orb_window_minutes": 15,
        "range_source_timeframe": "1m",
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
        "breakout_buffer_points": 3.0,
        "min_breakout_buffer_points": 3.0,
        "volatility_buffer_atr_mult": 0.0,
        "require_htf_directional_candle": True,
        "require_prev_ltf_extreme_break": True,
        "prev_ltf_break_reference": "high_low",
        "max_confirm_bars": 3,
        "min_body_to_range_ratio": 0.20,
        "max_entry_extension_points": 35.0,
        "max_entry_extension_atr_mult": 2.0,
        "require_next_open_outside_or": True,
        "next_open_check_with_buffer": False,
        "max_entry_gap_atr_mult": 0.75,
        "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
        "min_or_width_points": 20.0,
        "max_or_width_points": 130.0,
        "enable_profit_protection": False,
        "ltf_invalidation_mode": "or_midpoint",
        "direction": "both",
        "max_trades_per_day": 1,
        "stop_loss_mode": "or_midpoint",
        "structural_stop_buffer": 2.0,
        "min_stop_distance_points": 8.0,
        "max_stop_distance_points": 150.0,
        "atr_period": 14,
        "risk_reward_ratio": 1.5,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:20",
        "intraday_squareoff_time": "15:15",
    },
}


DEFAULT_INVERSE_ORB_BASELINE_STRATEGY = {
    "id": "strat_inverse_orb_baseline",
    "name": "ORB Baseline v0.1 (Unconstrained) (Inverse)",
    "description": "Exact directional inverse of ORB Baseline v0.1 (Unconstrained). Reverses every LONG breakout to SHORT (Buy PE) and every SHORT breakdown to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_baseline",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_BASELINE_STRATEGY["parameters"]),
}

DEFAULT_INVERSE_ORB_VERSION1_STRATEGY = {
    "id": "strat_inverse_orb_version1",
    "name": "ORB-version1 (Inverse)",
    "description": "Exact directional inverse of ORB-version1. Reverses every LONG breakout to SHORT (Buy PE) and every SHORT breakdown to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_VERSION1_STRATEGY["parameters"]),
}

DEFAULT_INVERSE_INDIA_ORB_PDH_PDL_STRATEGY = {
    "id": "strat_inverse_india_orb_pdh_pdl",
    "name": "India 15m ORB + PDH/PDL Strategy (Inverse)",
    "description": "Exact directional inverse of India 15m ORB + PDH/PDL Strategy. Reverses every LONG breakout to SHORT (Buy PE) and every SHORT breakdown to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_india_orb_pdh_pdl",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_STRATEGY["parameters"]),
}

DEFAULT_INVERSE_ORB_VERSION2_STRATEGY = {
    "id": "strat_inverse_orb_version2",
    "name": "ORB Multi-Timeframe v0.2 (HTF Setup / LTF Entry) (Inverse)",
    "description": "Exact directional inverse of ORB Multi-Timeframe v0.2. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version2",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_VERSION2_STRATEGY["parameters"]),
}

DEFAULT_INVERSE_ORB_VERSION2_2_STRATEGY = {
    "id": "strat_inverse_orb_version2_2",
    "name": "ORB Multi-Timeframe v2.2 (Chronological HTF/LTF + Prev-Extreme) (Inverse)",
    "description": "Exact directional inverse of ORB Multi-Timeframe v2.2. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version2_2",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "5m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_VERSION2_2_STRATEGY["parameters"]),
}

DEFAULT_INVERSE_ORB_V2_FAILED_BREAKOUTS = {
    "id": "strat_inverse_orb_v2_failed_breakouts",
    "name": "OrbVersion2Strategy_FailedBreakouts (Inverse)",
    "description": "Exact directional inverse of OrbVersion2Strategy_FailedBreakouts. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version2_failed_breakouts",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_V2_FAILED_BREAKOUTS["parameters"]),
}

DEFAULT_INVERSE_ORB_V2_CHART_REVEALS = {
    "id": "strat_inverse_orb_v2_chart_reveals",
    "name": "OrbVersion2Strategy_ChartReveals (Inverse)",
    "description": "Exact directional inverse of OrbVersion2Strategy_ChartReveals. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version2_chart_reveals",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_V2_CHART_REVEALS["parameters"]),
}

DEFAULT_INVERSE_ORB_V2_DIRECTIONAL_TIMING = {
    "id": "strat_inverse_orb_v2_directional_timing",
    "name": "OrbVersion2Strategy_DirectionalTiming (Inverse)",
    "description": "Exact directional inverse of OrbVersion2Strategy_DirectionalTiming. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version2_directional_timing",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_V2_DIRECTIONAL_TIMING["parameters"]),
}

DEFAULT_INVERSE_ORB_V2_CODE_FIXES = {
    "id": "strat_inverse_orb_v2_code_fixes",
    "name": "OrbVersion2Strategy_CodeFixes (Inverse)",
    "description": "Exact directional inverse of OrbVersion2Strategy_CodeFixes. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version2_code_fixes",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_V2_CODE_FIXES["parameters"]),
}

DEFAULT_INVERSE_ORB_VERSION2_3_STRATEGY = {
    "id": "strat_inverse_orb_version2_3",
    "name": "ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3) (Inverse)",
    "description": "Exact directional inverse of ORB Multi-Timeframe v2.3. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_version2_3",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_VERSION2_3_STRATEGY["parameters"]),
}

DEFAULT_INVERSE_ORB_V2_TIMING_WF1 = {
    "id": "strat_inverse_orb_v2_timing_wf1",
    "name": "ORB DirectionalTiming WF v1 (Inverse)",
    "description": "Exact directional inverse of ORB DirectionalTiming WF v1. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_v2_timing_wf1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_V2_TIMING_WF1["parameters"]),
}

DEFAULT_INVERSE_ORB_V2_3_PRUNED_WF1 = {
    "id": "strat_inverse_orb_v2_3_pruned_wf1",
    "name": "ORB Multi-Timeframe v2.3 Pruned WF v1 (Inverse)",
    "description": "Exact directional inverse of ORB Multi-Timeframe v2.3 Pruned WF v1. Reverses every LONG setup to SHORT (Buy PE) and every SHORT setup to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_v2_3_pruned_wf1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_V2_3_PRUNED_WF1["parameters"]),
}

DEFAULT_INVERSE_ORB_V2_FAILED_WF1 = {
    "id": "strat_inverse_orb_v2_failed_wf1",
    "name": "ORB FailedBreakouts WF v1 (Inverse)",
    "description": "Exact directional inverse of ORB FailedBreakouts WF v1. Reverses every LONG breakout to SHORT (Buy PE) and every SHORT breakdown to LONG (Buy CE) with mirrored structural risk distance and target.",
    "strategy_type": "inverse_orb_v2_failed_wf1",
    "instrument_key": "NSE_INDEX|Nifty 50",
    "timeframe": "15m",
    "direction": "both",
    "parameters": dict(DEFAULT_ORB_V2_FAILED_WF1["parameters"]),
}


_ALL_DEFAULT_STRATEGIES = (
    DEFAULT_ORB_BASELINE_STRATEGY,
    DEFAULT_ORB_VERSION1_STRATEGY,
    DEFAULT_ORB_VERSION2_STRATEGY,
    DEFAULT_ORB_VERSION2_2_STRATEGY,
    DEFAULT_ORB_V2_FAILED_BREAKOUTS,
    DEFAULT_ORB_V2_CHART_REVEALS,
    DEFAULT_ORB_V2_DIRECTIONAL_TIMING,
    DEFAULT_ORB_V2_CODE_FIXES,
    DEFAULT_ORB_VERSION2_3_STRATEGY,
    DEFAULT_ORB_V2_TIMING_WF1,
    DEFAULT_ORB_V2_3_PRUNED_WF1,
    DEFAULT_ORB_V2_FAILED_WF1,
    DEFAULT_ORB_STRATEGY,
    DEFAULT_EMA_PULLBACK,
    DEFAULT_INVERSE_EMA_PULLBACK,
    DEFAULT_INVERSE_ORB_BASELINE_STRATEGY,
    DEFAULT_INVERSE_ORB_VERSION1_STRATEGY,
    DEFAULT_INVERSE_INDIA_ORB_PDH_PDL_STRATEGY,
    DEFAULT_INVERSE_ORB_VERSION2_STRATEGY,
    DEFAULT_INVERSE_ORB_VERSION2_2_STRATEGY,
    DEFAULT_INVERSE_ORB_V2_FAILED_BREAKOUTS,
    DEFAULT_INVERSE_ORB_V2_CHART_REVEALS,
    DEFAULT_INVERSE_ORB_V2_DIRECTIONAL_TIMING,
    DEFAULT_INVERSE_ORB_V2_CODE_FIXES,
    DEFAULT_INVERSE_ORB_VERSION2_3_STRATEGY,
    DEFAULT_INVERSE_ORB_V2_TIMING_WF1,
    DEFAULT_INVERSE_ORB_V2_3_PRUNED_WF1,
    DEFAULT_INVERSE_ORB_V2_FAILED_WF1,
)


def seed_default_strategies() -> None:
    if engine is None:
        return
    try:
        with SessionLocal() as session:
            for strat_data in _ALL_DEFAULT_STRATEGIES:
                existing = session.scalar(select(StrategyRecord).where(StrategyRecord.id == strat_data["id"]))

                if existing is None:
                    now = datetime.now(timezone.utc)
                    strat = StrategyRecord(
                        id=strat_data["id"],
                        name=strat_data["name"],
                        description=strat_data["description"],
                        strategy_type=strat_data["strategy_type"],
                        instrument_key=strat_data["instrument_key"],
                        timeframe=strat_data["timeframe"],
                        direction=strat_data["direction"],
                        parameters_json=json.dumps(strat_data["parameters"]),
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(strat)
                    version_record = StrategyVersionRecord(
                        id=f"{strat.id}_v1",
                        strategy_id=strat.id,
                        version_number=1,
                        parameters_json=json.dumps(strat_data["parameters"]),
                        created_at=now,
                    )
                    session.add(version_record)
            session.commit()
    except SQLAlchemyError:
        pass


def list_strategies() -> list[dict[str, Any]]:
    if engine is None:
        return [
            {**s, "version": 1, "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc), "versions": []}
            for s in _ALL_DEFAULT_STRATEGIES
        ]
    with SessionLocal() as session:
        records = session.scalars(select(StrategyRecord).order_by(StrategyRecord.created_at.asc())).all()
        existing_ids = {r.id for r in records}
        result = [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description,
                "strategy_type": r.strategy_type,
                "instrument_key": r.instrument_key,
                "timeframe": r.timeframe,
                "direction": r.direction,
                "parameters": json.loads(r.parameters_json),
                "version": r.version,
                "created_at": r.created_at,
                "updated_at": r.updated_at,
                "versions": [
                    {
                        "id": v.id,
                        "strategy_id": v.strategy_id,
                        "version_number": v.version_number,
                        "parameters": json.loads(v.parameters_json),
                        "created_at": v.created_at,
                    }
                    for v in r.versions
                ],
            }
            for r in records
        ]
        for s in _ALL_DEFAULT_STRATEGIES:
            if s["id"] not in existing_ids:
                result.append({**s, "version": 1, "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc), "versions": []})
        return result


def get_strategy(strategy_id: str) -> dict[str, Any] | None:
    if engine is None:
        for s in _ALL_DEFAULT_STRATEGIES:
            if strategy_id == s["id"]:
                return {**s, "version": 1, "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc), "versions": []}
        return None

    with SessionLocal() as session:
        r = session.scalar(select(StrategyRecord).where(StrategyRecord.id == strategy_id))
        if r is None:
            for s in _ALL_DEFAULT_STRATEGIES:
                if strategy_id == s["id"]:
                    return {**s, "version": 1, "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc), "versions": []}
            return None
        return {
            "id": r.id,
            "name": r.name,
            "description": r.description,
            "strategy_type": r.strategy_type,
            "instrument_key": r.instrument_key,
            "timeframe": r.timeframe,
            "direction": r.direction,
            "parameters": json.loads(r.parameters_json),
            "version": r.version,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
            "versions": [
                {
                    "id": v.id,
                    "strategy_id": v.strategy_id,
                    "version_number": v.version_number,
                    "parameters": json.loads(v.parameters_json),
                    "created_at": v.created_at,
                }
                for v in r.versions
            ],
        }


def save_strategy(data: dict[str, Any]) -> dict[str, Any]:
    strat_id = data.get("id") or f"strat_{uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)
    parameters = data.get("parameters", {})
    record = StrategyRecord(
        id=strat_id,
        name=data["name"],
        description=data.get("description", ""),
        strategy_type=data.get("strategy_type", "india_orb_pdh_pdl"),
        instrument_key=data.get("instrument_key", "NSE_INDEX|Nifty 50"),
        timeframe=data.get("timeframe", "5m"),
        direction=data.get("direction", "both"),
        parameters_json=json.dumps(parameters),
        version=1,
        created_at=now,
        updated_at=now,
    )
    version_record = StrategyVersionRecord(
        id=f"{strat_id}_v1",
        strategy_id=strat_id,
        version_number=1,
        parameters_json=json.dumps(parameters),
        created_at=now,
    )
    if engine is not None:
        with SessionLocal() as session:
            session.add(record)
            session.add(version_record)
            session.commit()
    return get_strategy(strat_id) or {**data, "id": strat_id, "version": 1, "created_at": now, "updated_at": now, "versions": []}


def update_strategy(strategy_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    if engine is None:
        raise ValueError("Database unavailable")
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        record = session.scalar(select(StrategyRecord).where(StrategyRecord.id == strategy_id))
        if record is None:
            raise KeyError(f"Strategy {strategy_id} not found")
        for field in ("name", "description", "instrument_key", "timeframe", "direction"):
            if field in updates and updates[field] is not None:
                setattr(record, field, updates[field])
        if "parameters" in updates and updates["parameters"] is not None:
            new_params = updates["parameters"]
            record.version += 1
            record.parameters_json = json.dumps(new_params)
            version_record = StrategyVersionRecord(
                id=f"{strategy_id}_v{record.version}",
                strategy_id=strategy_id,
                version_number=record.version,
                parameters_json=json.dumps(new_params),
                created_at=now,
            )
            session.add(version_record)
        record.updated_at = now
        session.commit()
    res = get_strategy(strategy_id)
    assert res is not None
    return res


def delete_strategy(strategy_id: str) -> bool:
    if engine is None:
        return True
    with SessionLocal() as session:
        record = session.scalar(select(StrategyRecord).where(StrategyRecord.id == strategy_id))
        if record is None:
            return False
        session.delete(record)
        session.commit()
    return True


# ============================================================================
# Backtest Results Persistence
# ============================================================================

def save_backtest_run(run_data: dict[str, Any], trades_data: list[dict[str, Any]]) -> str:
    run_id = run_data["id"]
    now = datetime.now(timezone.utc)
    metrics = run_data.get("metrics", {})
    cfg = run_data.get("config", {})
    snap = run_data.get("config_snapshot", {})

    run_record = BacktestRunRecord(
        id=run_id,
        strategy_id=run_data["strategy_id"],
        strategy_name=run_data["strategy_name"],
        strategy_version=run_data["strategy_version"],
        instrument_key=run_data["instrument_key"],
        symbol=run_data["symbol"],
        timeframe=run_data["timeframe"],
        setup_timeframe=snap.get("setup_timeframe"),
        confirmation_timeframe=snap.get("confirmation_timeframe"),
        start_date=run_data["start_date"],
        end_date=run_data["end_date"],
        initial_capital=run_data["initial_capital"],
        ending_capital=metrics.get("ending_capital", run_data["initial_capital"]),
        sizing_type=snap.get("sizing_type", cfg.get("sizing_type", "risk_pct")),
        sizing_value=float(snap.get("sizing_value", cfg.get("sizing_value", 1.0))),
        execution_model=snap.get("execution_model", cfg.get("execution_model", "synthetic_index")),
        target_rr=float(snap.get("target_rr") or snap.get("risk_reward_ratio") or 2.0),
        slippage_points=float(snap.get("slippage_points", cfg.get("slippage_points", 1.0))),
        brokerage_per_order=float(snap.get("brokerage_per_order", 20.0)),
        lot_size=int(snap.get("lot_size", cfg.get("lot_size", 25))),
        point_value=float(snap.get("point_value", cfg.get("point_value", 1.0))),
        gross_pnl=float(metrics.get("gross_pnl", 0.0)),
        total_costs=float(metrics.get("total_costs", 0.0)),
        net_pnl=float(metrics.get("net_pnl", 0.0)),
        total_return_pct=float(metrics.get("total_return_pct", 0.0)),
        total_trades=int(metrics.get("total_trades", len(trades_data))),
        winning_trades=int(metrics.get("winning_trades", 0)),
        losing_trades=int(metrics.get("losing_trades", 0)),
        scratch_trades=int(metrics.get("scratch_trades", 0)),
        win_rate_pct=float(metrics.get("win_rate_pct", 0.0)),
        break_even_win_rate_pct=float(metrics.get("break_even_win_rate_pct", 0.0)),
        profit_factor=float(metrics.get("profit_factor", 0.0)),
        win_loss_ratio=float(metrics.get("win_loss_ratio", 0.0)),
        max_drawdown_amount=float(metrics.get("max_drawdown_amount", 0.0)),
        max_drawdown_pct=float(metrics.get("max_drawdown_pct", 0.0)),
        max_drawdown_duration_bars=int(metrics.get("max_drawdown_duration_bars", 0)),
        expectancy_per_trade=float(metrics.get("expectancy_per_trade", 0.0)),
        expectancy_r=float(metrics.get("expectancy_r", 0.0)),
        sharpe_ratio=float(metrics.get("sharpe_ratio", 0.0)),
        sortino_ratio=float(metrics.get("sortino_ratio", 0.0)),
        exposure_pct=float(metrics.get("exposure_pct", 0.0)),
        avg_win=float(metrics.get("avg_win", 0.0)),
        avg_loss=float(metrics.get("avg_loss", 0.0)),
        avg_win_r=float(metrics.get("avg_win_r", 0.0)),
        avg_loss_r=float(metrics.get("avg_loss_r", 0.0)),
        largest_winning_trade=float(metrics.get("largest_winning_trade", 0.0)),
        largest_losing_trade=float(metrics.get("largest_losing_trade", 0.0)),
        max_consecutive_wins=int(metrics.get("max_consecutive_wins", 0)),
        max_consecutive_losses=int(metrics.get("max_consecutive_losses", 0)),
        avg_planned_rr=float(metrics.get("avg_planned_rr", 0.0)),
        avg_realized_rr=float(metrics.get("avg_realized_rr", 0.0)),
        avg_favorable_excursion_r=float(metrics.get("avg_favorable_excursion_r", 0.0)),
        avg_adverse_excursion_r=float(metrics.get("avg_adverse_excursion_r", 0.0)),
        long_trades_count=int(metrics.get("long_trades_count", 0)),
        long_win_rate_pct=float(metrics.get("long_win_rate_pct", 0.0)),
        short_trades_count=int(metrics.get("short_trades_count", 0)),
        short_win_rate_pct=float(metrics.get("short_win_rate_pct", 0.0)),
        raw_breakout_candidates_count=int(metrics.get("raw_breakout_candidates_count", 0)),
        htf_setups_count=int(metrics.get("htf_setups_count", 0)),
        skipped_trades_count=int(metrics.get("skipped_trades_count", 0)),
        false_breakouts_count=int(metrics.get("false_breakouts_count", 0)),
        no_follow_through_count=int(metrics.get("no_follow_through_count", 0)),
        hard_stop_exits_count=int(metrics.get("hard_stop_exits_count", 0)),
        target_exits_count=int(metrics.get("target_exits_count", 0)),
        config_json=json.dumps(
            {**dict(run_data["config"]), "config_snapshot": run_data.get("config_snapshot", {})},
            default=str,
        ),
        metrics_json=json.dumps(run_data["metrics"], default=str),
        equity_curve_json=json.dumps(run_data["equity_curve"], default=str),
        daily_pnl_json=json.dumps(run_data["daily_pnl"], default=str),
        skipped_trades_json=json.dumps(run_data.get("skipped_trades", []), default=str),
        created_at=now,
    )

    trade_records = []
    for t in trades_data:
        extra_details = {
            "planned_risk_points": t.get("planned_risk_points", 0.0),
            "planned_reward_points": t.get("planned_reward_points", 0.0),
            "planned_risk_amount": t.get("planned_risk_amount", 0.0),
            "planned_reward_amount": t.get("planned_reward_amount", 0.0),
            "planned_rr": t.get("planned_rr", 2.0),
            "slippage_impact": t.get("slippage_impact", 0.0),
            "brokerage": t.get("brokerage", 0.0),
            "other_charges": t.get("other_charges", 0.0),
            "realized_r": t.get("realized_r", 0.0),
            "risk_budget": t.get("risk_budget", 0.0),
            "exceeds_risk_budget": t.get("exceeds_risk_budget", False),
            "risk_budget_note": t.get("risk_budget_note"),
            "point_value": t.get("point_value", 1.0),
            "mfe_points": t.get("mfe_points", 0.0),
            "mfe_r": t.get("mfe_r", 0.0),
            "mae_points": t.get("mae_points", 0.0),
            "mae_r": t.get("mae_r", 0.0),
            "signal_price": t.get("signal_price", 0.0),
            "diagnostics": t.get("diagnostics"),
        }
        trade_records.append(
            BacktestTradeRecord(
                id=f"{run_id}_t{t['trade_number']}",
                run_id=run_id,
                trade_number=t["trade_number"],
                symbol=t["symbol"],
                direction=t["direction"],
                entry_time=datetime.fromtimestamp(t["entry_time"], tz=timezone.utc),
                exit_time=datetime.fromtimestamp(t["exit_time"], tz=timezone.utc),
                entry_price=t["entry_price"],
                exit_price=t["exit_price"],
                quantity=t["quantity"],
                stop_loss=t["stop_loss"],
                target=t["target"],
                planned_risk_points=float(t.get("planned_risk_points", 0.0)),
                planned_reward_points=float(t.get("planned_reward_points", 0.0)),
                planned_risk_amount=float(t.get("planned_risk_amount", 0.0)),
                planned_reward_amount=float(t.get("planned_reward_amount", 0.0)),
                planned_rr=float(t.get("planned_rr", 2.0)),
                realized_r=float(t.get("realized_r", 0.0)),
                gross_pnl=t["gross_pnl"],
                brokerage_and_costs=t["brokerage_and_costs"],
                net_pnl=t["net_pnl"],
                return_pct=t["return_pct"],
                slippage_impact=float(t.get("slippage_impact", 0.0)),
                brokerage=float(t.get("brokerage", 0.0)),
                other_charges=float(t.get("other_charges", 0.0)),
                mfe_points=float(t.get("mfe_points", 0.0)),
                mfe_r=float(t.get("mfe_r", 0.0)),
                mae_points=float(t.get("mae_points", 0.0)),
                mae_r=float(t.get("mae_r", 0.0)),
                exit_reason=t["exit_reason"],
                holding_duration_bars=t["holding_duration_bars"],
                session_date=t["session_date"],
                risk_budget=float(t["risk_budget"]) if t.get("risk_budget") is not None else None,
                exceeds_risk_budget=bool(t.get("exceeds_risk_budget", False)),
                risk_budget_note=t.get("risk_budget_note"),
                details_json=json.dumps(extra_details, default=str),
            )
        )

    # Normalized Daily P&L Records
    daily_records = []
    for dp in run_data.get("daily_pnl", []):
        dp_date = dp.get("date") or dp.get("session_date")
        if dp_date:
            session_d = date.fromisoformat(dp_date) if isinstance(dp_date, str) else dp_date
            daily_records.append(
                BacktestDailyPnlRecord(
                    id=f"{run_id}_{dp_date}",
                    run_id=run_id,
                    session_date=session_d,
                    daily_pnl=float(dp.get("pnl") or dp.get("daily_pnl", 0.0)),
                    cumulative_pnl=float(dp.get("cumulative_pnl", 0.0)),
                    ending_equity=float(dp.get("ending_equity") or dp.get("equity", 0.0)),
                    trades_count=int(dp.get("trades_count") or dp.get("trades", 0)),
                    wins_count=int(dp.get("wins_count", 0)),
                    losses_count=int(dp.get("losses_count", 0)),
                    drawdown_pct=float(dp.get("drawdown_pct", 0.0)),
                )
            )

    # Normalized Equity Curve Points
    equity_records = []
    for idx, pt in enumerate(run_data.get("equity_curve", [])):
        pt_time = pt.get("time") or pt.get("timestamp")
        if isinstance(pt_time, (int, float)):
            dt = datetime.fromtimestamp(pt_time, tz=timezone.utc)
        elif isinstance(pt_time, str):
            dt = datetime.fromisoformat(pt_time.replace("Z", "+00:00"))
        else:
            dt = datetime.now(timezone.utc)
        equity_records.append(
            BacktestEquityCurveRecord(
                id=f"{run_id}_pt{idx}",
                run_id=run_id,
                point_index=idx,
                timestamp=dt,
                equity=float(pt.get("equity", 0.0)),
                drawdown_amount=float(pt.get("drawdown_amount", 0.0)),
                drawdown_pct=float(pt.get("drawdown_pct", 0.0)),
                trade_number=pt.get("trade_number"),
            )
        )

    # Normalized Candidate Diagnostics Records
    candidate_records = []
    for s_idx, sc in enumerate(run_data.get("skipped_trades", [])):
        c_time = sc.get("time") or sc.get("timestamp")
        if isinstance(c_time, (int, float)):
            c_dt = datetime.fromtimestamp(c_time, tz=timezone.utc)
        elif isinstance(c_time, str):
            c_dt = datetime.fromisoformat(c_time.replace("Z", "+00:00"))
        else:
            c_dt = datetime.now(timezone.utc)
        sc_session_date = sc.get("session_date")
        if isinstance(sc_session_date, str):
            sc_date = date.fromisoformat(sc_session_date)
        elif isinstance(sc_session_date, date):
            sc_date = sc_session_date
        else:
            sc_date = c_dt.date()

        candidate_records.append(
            BacktestCandidateDiagnosticRecord(
                id=f"{run_id}_sc{s_idx}",
                run_id=run_id,
                candidate_time=c_dt,
                session_date=sc_date,
                symbol=sc.get("symbol", run_data["symbol"]),
                direction=sc.get("direction", "UNKNOWN"),
                trigger_price=float(sc.get("price") or sc.get("trigger_price", 0.0)),
                rejection_reason=sc.get("reason", "UNKNOWN_FILTER"),
                details_json=json.dumps(sc, default=str),
            )
        )

    if engine is not None:
        with SessionLocal.begin() as session:
            session.add(run_record)
            session.add_all(trade_records)
            if daily_records:
                session.add_all(daily_records)
            if equity_records:
                session.add_all(equity_records)
            if candidate_records:
                session.add_all(candidate_records)
    return run_id


def _clean_mtf_timeframes(r: BacktestRunRecord) -> tuple[str | None, str | None]:
    """Return (setup_timeframe, confirmation_timeframe) strictly for genuine MTF runs."""
    if (
        r.setup_timeframe
        and r.confirmation_timeframe
        and r.setup_timeframe != r.confirmation_timeframe
        and r.timeframe == r.confirmation_timeframe
    ):
        return r.setup_timeframe, r.confirmation_timeframe
    return None, None


def list_backtest_runs(strategy_id: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    if engine is None:
        return []
    with SessionLocal() as session:
        query = select(BacktestRunRecord).order_by(BacktestRunRecord.created_at.desc())
        if strategy_id:
            query = query.where(BacktestRunRecord.strategy_id == strategy_id)
        records = session.scalars(query.limit(limit)).all()
        results = []
        for r in records:
            net_pnl = r.net_pnl
            tot_ret = r.total_return_pct
            win_rate = r.win_rate_pct
            pf = r.profit_factor
            max_dd = r.max_drawdown_pct
            tot_trades = r.total_trades
            skipped = r.skipped_trades_count

            # Fallback to JSON if older migration row
            if net_pnl == 0.0 and tot_trades == 0 and r.metrics_json:
                try:
                    m = json.loads(r.metrics_json)
                    net_pnl = m.get("net_pnl", 0.0)
                    tot_ret = m.get("total_return_pct", 0.0)
                    win_rate = m.get("win_rate_pct", 0.0)
                    pf = m.get("profit_factor", 0.0)
                    max_dd = m.get("max_drawdown_pct", 0.0)
                    tot_trades = m.get("total_trades", 0)
                    skipped = m.get("skipped_trades_count", 0)
                except Exception:
                    pass

            setup_tf, confirm_tf = _clean_mtf_timeframes(r)
            results.append({
                "id": r.id,
                "strategy_id": r.strategy_id,
                "strategy_name": r.strategy_name,
                "strategy_version": r.strategy_version,
                "instrument_key": r.instrument_key,
                "symbol": r.symbol,
                "timeframe": r.timeframe,
                "setup_timeframe": setup_tf,
                "confirmation_timeframe": confirm_tf,
                "start_date": r.start_date,
                "end_date": r.end_date,
                "initial_capital": r.initial_capital,
                "target_rr": r.target_rr,
                "sizing_type": r.sizing_type,
                "execution_model": r.execution_model,
                "net_pnl": net_pnl,
                "total_return_pct": tot_ret,
                "win_rate_pct": win_rate,
                "profit_factor": pf,
                "max_drawdown_pct": max_dd,
                "total_trades": tot_trades,
                "skipped_trades_count": skipped,
                "created_at": r.created_at,
            })
        return results


def _normalize_swing_skipped_trades(
    raw_items: Any,
    fallback_date: date | str | None = None,
) -> list[dict[str, Any]]:
    """Coerce swing gap_rejection_audit entries into strict SkippedTradeOut-compatible dicts."""
    if not isinstance(raw_items, list):
        return []
    fallback_str = str(fallback_date or "2022-01-03")[:10]
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        if (
            "trade_number" in item
            and "time" in item
            and "signal_price" in item
            and "stop_loss" in item
            and "stop_distance" in item
            and "risk_budget" in item
            and "reason" in item
            and "details" in item
            and "session_date" in item
        ):
            normalized.append(item)
            continue

        date_str = str(item.get("date") or item.get("session_date") or fallback_str)[:10]
        try:
            sess_date = date.fromisoformat(date_str)
        except Exception:
            sess_date = date.fromisoformat(fallback_str) if len(fallback_str) == 10 else date(2022, 1, 3)
            date_str = sess_date.isoformat()

        ts_val = item.get("time")
        if not isinstance(ts_val, (int, float)) or ts_val <= 0:
            try:
                ts_val = int(datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
            except Exception:
                ts_val = 0

        sig_price = float(item.get("signal_price") or item.get("open_price") or item.get("day_t_close") or 0.0)
        sl_price = float(item.get("stop_loss") or item.get("day_t_close") or sig_price)
        stop_dist = float(item.get("stop_distance") if item.get("stop_distance") is not None else round(abs(sig_price - sl_price), 2))
        risk_budget = float(item.get("risk_budget") or 0.0)
        reason = str(item.get("reason") or item.get("rejection_code") or "ENTRY_GAP_EXCEEDED")
        sym = str(item.get("symbol") or "EQUITY")
        day_close = item.get("day_t_close")
        gap_pct = item.get("gap_pct")
        threshold_pct = item.get("threshold_pct")
        details = item.get("details")
        if not details:
            if day_close is not None and gap_pct is not None:
                details = (
                    f"{sym} open ₹{sig_price:.2f} vs prev close ₹{float(day_close):.2f} "
                    f"(gap {float(gap_pct):.2f}% > max {float(threshold_pct or 0.0):.2f}%)"
                )
            else:
                details = f"{sym} order rejected ({reason})"

        normalized.append(
            {
                "trade_number": int(item.get("trade_number") or (idx + 1)),
                "symbol": sym,
                "direction": "SHORT" if str(item.get("direction", "LONG")).upper() == "SHORT" else "LONG",
                "time": int(ts_val),
                "signal_price": round(sig_price, 2),
                "stop_loss": round(sl_price, 2),
                "stop_distance": round(stop_dist, 2),
                "risk_budget": round(risk_budget, 2),
                "reason": reason,
                "details": str(details),
                "session_date": sess_date.isoformat(),
            }
        )
    return normalized


def get_backtest_run(run_id: str) -> dict[str, Any] | None:
    if engine is None:
        return None
    with SessionLocal() as session:
        r = session.scalar(select(BacktestRunRecord).where(BacktestRunRecord.id == run_id))
        if r is None:
            return None
        cfg_dict = json.loads(r.config_json)
        snapshot = cfg_dict.pop("config_snapshot", {})
        metrics_dict = json.loads(r.metrics_json)
        setup_tf, confirm_tf = _clean_mtf_timeframes(r)
        is_swing_rec = (
            getattr(r, "execution_model", None) == "equity_swing"
            or cfg_dict.get("execution_model") == "equity_swing"
            or str(r.id).startswith("SWING_")
        )
        if isinstance(snapshot, dict):
            snapshot["setup_timeframe"] = setup_tf
            snapshot["confirmation_timeframe"] = confirm_tf
            if is_swing_rec:
                snapshot.setdefault("domain", "equity_swing")
                snapshot.setdefault("execution_model", "equity_swing")
                snapshot.setdefault(
                    "sizing_type",
                    getattr(r, "sizing_type", None) or cfg_dict.get("sizing_type") or snapshot.get("sizing_mode") or "fixed_capital",
                )
                snapshot.setdefault("sizing_value", getattr(r, "sizing_value", None) or cfg_dict.get("sizing_value"))
                snapshot.setdefault("brokerage_per_order", getattr(r, "brokerage_per_order", None) or 20.0)

        trades = []
        for t in r.trades:
            trade_dict = {
                "trade_number": t.trade_number,
                "symbol": t.symbol,
                "direction": t.direction,
                "entry_time": int(t.entry_time.timestamp()),
                "exit_time": int(t.exit_time.timestamp()),
                "entry_price": t.entry_price,
                "exit_price": t.exit_price,
                "quantity": t.quantity,
                "stop_loss": t.stop_loss,
                "target": t.target,
                "gross_pnl": t.gross_pnl,
                "brokerage_and_costs": t.brokerage_and_costs,
                "net_pnl": t.net_pnl,
                "return_pct": t.return_pct,
                "exit_reason": t.exit_reason,
                "holding_duration_bars": t.holding_duration_bars,
                "session_date": t.session_date,
            }
            if getattr(t, "details_json", None):
                try:
                    trade_dict.update(json.loads(t.details_json))
                except Exception:
                    pass
            if is_swing_rec and not trade_dict.get("instrument_key"):
                try:
                    from app.services.swing.universe import universe_manager

                    sym = str(trade_dict.get("symbol") or r.symbol or "")
                    info = universe_manager.get_stock(sym)
                    if info and info.instrument_key:
                        trade_dict["instrument_key"] = info.instrument_key
                    elif sym and sym == r.symbol and r.instrument_key:
                        trade_dict["instrument_key"] = r.instrument_key
                    elif sym:
                        trade_dict["instrument_key"] = f"NSE_EQ|{sym}"
                except Exception:
                    if r.instrument_key:
                        trade_dict["instrument_key"] = r.instrument_key
            trades.append(trade_dict)

        raw_skipped = json.loads(r.skipped_trades_json) if getattr(r, "skipped_trades_json", None) else []
        skipped_trades = _normalize_swing_skipped_trades(raw_skipped, r.start_date) if is_swing_rec else raw_skipped
        return {
            "id": r.id,
            "strategy_id": r.strategy_id,
            "strategy_name": r.strategy_name,
            "strategy_version": r.strategy_version,
            "instrument_key": r.instrument_key,
            "symbol": r.symbol,
            "timeframe": r.timeframe,
            "setup_timeframe": setup_tf,
            "confirmation_timeframe": confirm_tf,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "initial_capital": r.initial_capital,
            "config": cfg_dict,
            "metrics": metrics_dict,
            "equity_curve": json.loads(r.equity_curve_json),
            "daily_pnl": json.loads(r.daily_pnl_json),
            "trades": trades,
            "skipped_trades": skipped_trades,
            "config_snapshot": snapshot,
            "raw_breakout_candidates_count": metrics_dict.get("raw_breakout_candidates_count", 0),
            "htf_setups_count": metrics_dict.get("htf_setups_count", 0),
            "rejection_breakdown": metrics_dict.get("rejection_breakdown", {}),
            "created_at": r.created_at,
        }


# =============================================================================
# Swing Trading Persistence Helpers
# =============================================================================

def save_swing_scan(scan_data: dict[str, Any]) -> None:
    """Save an EOD swing scan result to persistent storage."""
    if engine is None:
        return
    with SessionLocal() as session:
        record = SwingScanRecord(
            id=scan_data["scan_id"],
            scan_time=scan_data["scan_time"],
            universe=scan_data["universe"],
            market_regime=scan_data.get("market_regime", "NEUTRAL"),
            total_scanned=scan_data.get("total_scanned", 0),
            qualified_count=scan_data.get("qualified_count", 0),
            disqualified_count=scan_data.get("disqualified_count", 0),
            signals_json=json.dumps(scan_data.get("signals", [])),
            disqualified_json=json.dumps(scan_data.get("disqualified", [])),
            created_at=datetime.now(timezone.utc),
        )
        session.add(record)
        session.commit()


def get_recent_swing_scans(limit: int = 10) -> list[dict[str, Any]]:
    """Retrieve recent swing scan runs."""
    if engine is None:
        return []
    with SessionLocal() as session:
        records = session.scalars(
            select(SwingScanRecord).order_by(SwingScanRecord.created_at.desc()).limit(limit)
        ).all()
        return [
            {
                "scan_id": r.id,
                "scan_time": r.scan_time,
                "universe": r.universe,
                "market_regime": r.market_regime,
                "total_scanned": r.total_scanned,
                "qualified_count": r.qualified_count,
                "disqualified_count": r.disqualified_count,
                "signals": json.loads(r.signals_json),
                "disqualified": json.loads(r.disqualified_json),
                "created_at": r.created_at.isoformat(),
            }
            for r in records
        ]


def _persist_swing_run_as_backtest_run(session: Any, run_result: dict[str, Any]) -> str:
    """Store a swing backtest run into the primary backtest_runs table with relational trades."""
    run_id = run_result.get("run_id") or f"SWING_{uuid.uuid4().hex[:8]}"
    start_date_str = str(run_result.get("start_date", "2022-01-03"))[:10]
    end_date_str = str(run_result.get("end_date", "2026-11-09"))[:10]
    try:
        start_date_obj = date.fromisoformat(start_date_str)
    except Exception:
        start_date_obj = date(2022, 1, 3)
    try:
        end_date_obj = date.fromisoformat(end_date_str)
    except Exception:
        end_date_obj = date(2026, 11, 9)

    snap = dict(run_result.get("config_snapshot", {}) or {})
    snap.setdefault("domain", "equity_swing")
    snap.setdefault("execution_model", "equity_swing")
    snap.setdefault("sizing_type", str(snap.get("sizing_mode", "fixed_capital")))
    snap.setdefault("sizing_value", float(snap.get("sizing_value", run_result.get("initial_capital", 100000.0))))
    snap.setdefault("brokerage_per_order", 20.0)
    trades_data = run_result.get("trades", [])
    symbol_str = str(run_result.get("symbol") or run_result.get("universe") or "EQUITY")
    strat_id = str(run_result.get("strategy_id", "SWING_STRAT"))
    strat_name = str(run_result.get("strategy_name") or run_result.get("strategy_id") or "Cash Equity Swing Strategy")

    # Format daily P&L
    daily_map: dict[str, dict[str, Any]] = {}
    for t in trades_data:
        ed = str(t.get("exit_date", t.get("entry_date", start_date_str)))[:10]
        if ed not in daily_map:
            daily_map[ed] = {"gross_pnl": 0.0, "costs": 0.0, "net_pnl": 0.0, "trades_count": 0}
        daily_map[ed]["gross_pnl"] += float(t.get("gross_pnl", 0.0))
        c_val = sum(t.get("costs", {}).values()) if isinstance(t.get("costs"), dict) else float(t.get("costs", 0.0) or 0.0)
        daily_map[ed]["costs"] += c_val
        daily_map[ed]["net_pnl"] += float(t.get("net_pnl", 0.0))
        daily_map[ed]["trades_count"] += 1

    daily_pnl_list = []
    accum = 0.0
    for d_str in sorted(daily_map.keys()):
        dm = daily_map[d_str]
        accum += dm["net_pnl"]
        daily_pnl_list.append({
            "date": d_str,
            "trades_count": dm["trades_count"],
            "gross_pnl": round(dm["gross_pnl"], 2),
            "costs": round(dm["costs"], 2),
            "net_pnl": round(dm["net_pnl"], 2),
            "accumulated_pnl": round(accum, 2),
        })

    # Format equity curve
    init_cap = float(run_result.get("initial_capital", 100000.0))
    formatted_equity_curve = []
    for pt in run_result.get("equity_curve", []):
        t_val = pt.get("time")
        if t_val is None and "date" in pt:
            try:
                t_val = int(datetime.strptime(str(pt["date"])[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
            except Exception:
                t_val = 0
        eq_val = float(pt.get("equity", init_cap))
        formatted_equity_curve.append({
            "time": t_val or 0,
            "equity": round(eq_val, 2),
            "drawdown_pct": round(float(pt.get("drawdown_pct", 0.0)), 2),
            "net_pnl": round(eq_val - init_cap, 2),
            "date": pt.get("date"),
            "cash": pt.get("cash"),
            "invested": pt.get("invested"),
            "open_positions": pt.get("open_positions", 0),
        })

    # Full KPI metrics
    avg_win = float(run_result.get("avg_win", 0.0))
    avg_loss = float(run_result.get("avg_loss", 0.0))
    win_loss_ratio = round(avg_win / max(0.01, avg_loss), 2) if avg_loss > 0 else 0.0
    winning_pnls = [float(t.get("net_pnl", 0.0)) for t in trades_data if float(t.get("net_pnl", 0.0)) > 0]
    losing_pnls = [float(t.get("net_pnl", 0.0)) for t in trades_data if float(t.get("net_pnl", 0.0)) < 0]
    full_metrics = {
        "initial_capital": init_cap,
        "ending_capital": float(run_result.get("ending_capital", init_cap)),
        "gross_pnl": round(float(run_result.get("net_pnl", 0.0) + run_result.get("total_costs", 0.0)), 2),
        "total_costs": round(float(run_result.get("total_costs", 0.0)), 2),
        "net_pnl": round(float(run_result.get("net_pnl", 0.0)), 2),
        "total_return_pct": round(float(run_result.get("return_pct", 0.0)), 2),
        "total_trades": int(run_result.get("total_trades", len(trades_data))),
        "winning_trades": int(run_result.get("winning_trades", len(winning_pnls))),
        "losing_trades": int(run_result.get("losing_trades", len(losing_pnls))),
        "scratch_trades": 0,
        "win_rate_pct": round(float(run_result.get("win_rate", 0.0)), 2),
        "break_even_win_rate_pct": round(float(run_result.get("breakeven_win_rate", 0.0)), 2),
        "profit_factor": round(float(run_result.get("profit_factor", 0.0)), 2),
        "expectancy_per_trade": round(float(run_result.get("expectancy_inr", 0.0)), 2),
        "expectancy_r": round(float(run_result.get("expectancy_r", 0.0)), 2),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "win_loss_ratio": win_loss_ratio,
        "max_drawdown_amount": round(float(run_result.get("max_drawdown_inr", 0.0)), 2),
        "max_drawdown_pct": round(float(run_result.get("max_drawdown_pct", 0.0)), 2),
        "max_drawdown_duration_bars": 0,
        "largest_winning_trade": round(max(winning_pnls or [0.0]), 2),
        "largest_losing_trade": round(min(losing_pnls or [0.0]), 2),
        "max_consecutive_wins": 0,
        "max_consecutive_losses": 0,
        "sharpe_ratio": round(float(run_result.get("sharpe_ratio", 0.0)), 2),
        "sortino_ratio": round(float(run_result.get("sharpe_ratio", 0.0)), 2),
        "exposure_pct": 0.0,
        "avg_win_r": 0.0,
        "avg_loss_r": 0.0,
        "long_trades_count": int(run_result.get("total_trades", len(trades_data))),
        "long_win_rate_pct": round(float(run_result.get("win_rate", 0.0)), 2),
        "short_trades_count": 0,
        "short_win_rate_pct": 0.0,
        "skipped_trades_count": int(run_result.get("gap_rejected_orders_count", 0)),
        "costs_breakdown": run_result.get("costs_breakdown", {}),
        "avg_holding_days": float(run_result.get("avg_holding_days", 0.0)),
    }

    config_dict = {
        "initial_capital": init_cap,
        "sizing_type": snap.get("sizing_mode", "fixed_capital"),
        "sizing_value": float(snap.get("sizing_value", init_cap)),
        "lot_size": 1,
        "slippage_points": float(snap.get("slippage_pct", 0.0005)),
        "execution_model": "equity_swing",
        "intraday_squareoff": False,
        "max_holding_bars": int(snap.get("max_holding_bars", 60)),
        "cost_model": {
            "brokerage_per_order": 20.0,
            "stt_pct": 0.1,
            "exchange_turnover_pct": 0.00307,
            "gst_pct": 18.0,
            "sebi_charges_pct": 0.0001,
            "stamp_duty_pct": 0.015,
        },
        "config_snapshot": snap,
    }

    # Resolve canonical Upstox ISIN instrument_key whenever possible
    persisted_instrument_key = ""
    if trades_data and isinstance(trades_data[0], dict):
        persisted_instrument_key = str(trades_data[0].get("instrument_key") or "")
    if not persisted_instrument_key or persisted_instrument_key == f"NSE_EQ|{symbol_str}":
        try:
            from app.services.swing.universe import universe_manager
            stock_info = universe_manager.get_stock(symbol_str)
            if stock_info and stock_info.instrument_key:
                persisted_instrument_key = stock_info.instrument_key
        except Exception:
            pass
    if not persisted_instrument_key:
        persisted_instrument_key = f"NSE_EQ|{symbol_str}"

    # Remove any existing record with same run_id to avoid unique constraint conflict
    existing = session.scalar(select(BacktestRunRecord).where(BacktestRunRecord.id == run_id))
    if existing is not None:
        session.delete(existing)
        session.flush()

    backtest_rec = BacktestRunRecord(
        id=run_id,
        strategy_id=strat_id,
        strategy_name=strat_name,
        strategy_version=1,
        instrument_key=persisted_instrument_key,
        symbol=symbol_str,
        timeframe=str(snap.get("timeframe", "1d")),
        setup_timeframe=None,
        confirmation_timeframe=None,
        start_date=start_date_obj,
        end_date=end_date_obj,
        initial_capital=init_cap,
        ending_capital=float(run_result.get("ending_capital", init_cap)),
        sizing_type=str(snap.get("sizing_mode", "fixed_capital")),
        sizing_value=float(snap.get("sizing_value", init_cap)),
        execution_model="equity_swing",
        target_rr=float(run_result.get("target_rr") or 2.0),
        slippage_points=float(snap.get("slippage_pct", 0.0005)),
        brokerage_per_order=20.0,
        lot_size=1,
        point_value=1.0,
        gross_pnl=full_metrics["gross_pnl"],
        total_costs=full_metrics["total_costs"],
        net_pnl=full_metrics["net_pnl"],
        total_return_pct=full_metrics["total_return_pct"],
        total_trades=full_metrics["total_trades"],
        winning_trades=full_metrics["winning_trades"],
        losing_trades=full_metrics["losing_trades"],
        scratch_trades=0,
        win_rate_pct=full_metrics["win_rate_pct"],
        break_even_win_rate_pct=full_metrics["break_even_win_rate_pct"],
        profit_factor=full_metrics["profit_factor"],
        win_loss_ratio=full_metrics["win_loss_ratio"],
        max_drawdown_amount=full_metrics["max_drawdown_amount"],
        max_drawdown_pct=full_metrics["max_drawdown_pct"],
        max_drawdown_duration_bars=0,
        expectancy_per_trade=full_metrics["expectancy_per_trade"],
        expectancy_r=full_metrics["expectancy_r"],
        sharpe_ratio=full_metrics["sharpe_ratio"],
        sortino_ratio=full_metrics["sortino_ratio"],
        exposure_pct=0.0,
        avg_win=full_metrics["avg_win"],
        avg_loss=full_metrics["avg_loss"],
        avg_win_r=0.0,
        avg_loss_r=0.0,
        largest_winning_trade=full_metrics["largest_winning_trade"],
        largest_losing_trade=full_metrics["largest_losing_trade"],
        max_consecutive_wins=0,
        max_consecutive_losses=0,
        avg_planned_rr=float(run_result.get("target_rr") or 2.0),
        avg_realized_rr=full_metrics["expectancy_r"],
        avg_favorable_excursion_r=0.0,
        avg_adverse_excursion_r=0.0,
        long_trades_count=full_metrics["long_trades_count"],
        long_win_rate_pct=full_metrics["long_win_rate_pct"],
        short_trades_count=0,
        short_win_rate_pct=0.0,
        raw_breakout_candidates_count=0,
        htf_setups_count=0,
        skipped_trades_count=full_metrics["skipped_trades_count"],
        false_breakouts_count=0,
        no_follow_through_count=0,
        hard_stop_exits_count=0,
        target_exits_count=0,
        config_json=json.dumps(config_dict, default=str),
        metrics_json=json.dumps(full_metrics, default=str),
        equity_curve_json=json.dumps(formatted_equity_curve, default=str),
        daily_pnl_json=json.dumps(daily_pnl_list, default=str),
        skipped_trades_json=json.dumps(
            _normalize_swing_skipped_trades(run_result.get("gap_rejection_audit", []), start_date_obj),
            default=str,
        ),
        created_at=datetime.now(timezone.utc),
    )
    session.add(backtest_rec)

    for idx, t in enumerate(trades_data):
        e_date_str = str(t.get("entry_date", start_date_str))[:10]
        x_date_str = str(t.get("exit_date", end_date_str))[:10]
        e_ts = t.get("entry_time")
        if e_ts is None or not isinstance(e_ts, (int, float)) or e_ts <= 0:
            try:
                e_ts = int(datetime.strptime(e_date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
            except Exception:
                e_ts = int(datetime.now(timezone.utc).timestamp())
        x_ts = t.get("exit_time")
        if x_ts is None or not isinstance(x_ts, (int, float)) or x_ts <= 0:
            try:
                x_ts = int(datetime.strptime(x_date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
            except Exception:
                x_ts = int(datetime.now(timezone.utc).timestamp())

        c_dict = t.get("costs", {})
        brk_costs = float(sum(c_dict.values()) if isinstance(c_dict, dict) else (c_dict or 0.0))
        t_sym = str(t.get("symbol") or symbol_str)
        t_key = str(t.get("instrument_key") or "")
        if not t_key:
            try:
                from app.services.swing.universe import universe_manager

                info = universe_manager.get_stock(t_sym)
                t_key = info.instrument_key if info and info.instrument_key else persisted_instrument_key
            except Exception:
                t_key = persisted_instrument_key
        trade_payload = {
            **t,
            "symbol": t_sym,
            "instrument_key": t_key,
            "entry_date": e_date_str,
            "exit_date": x_date_str,
        }

        tr_rec = BacktestTradeRecord(
            id=f"{run_id}_t{idx + 1}",
            run_id=run_id,
            trade_number=idx + 1,
            symbol=str(t.get("symbol") or symbol_str),
            direction="LONG",
            entry_time=datetime.fromtimestamp(e_ts, tz=timezone.utc),
            exit_time=datetime.fromtimestamp(x_ts, tz=timezone.utc),
            entry_price=float(t.get("entry_price", 0.0)),
            exit_price=float(t.get("exit_price", 0.0)),
            quantity=int(t.get("quantity", 1)),
            stop_loss=float(t.get("stop_loss", 0.0)),
            target=float(t.get("target_price") or t.get("target", 0.0)),
            planned_risk_points=round(abs(float(t.get("entry_price", 0.0)) - float(t.get("stop_loss", 0.0))), 2),
            planned_reward_points=round(abs(float(t.get("target_price") or float(t.get("entry_price", 0.0))) - float(t.get("entry_price", 0.0))), 2),
            planned_risk_amount=round(abs(float(t.get("entry_price", 0.0)) - float(t.get("stop_loss", 0.0))) * int(t.get("quantity", 1)), 2),
            planned_reward_amount=round(abs(float(t.get("target_price") or float(t.get("entry_price", 0.0))) - float(t.get("entry_price", 0.0))) * int(t.get("quantity", 1)), 2),
            planned_rr=float(run_result.get("target_rr") or 2.0),
            realized_r=float(t.get("realized_r", 0.0)),
            gross_pnl=float(t.get("gross_pnl", 0.0)),
            brokerage_and_costs=round(brk_costs, 2),
            net_pnl=float(t.get("net_pnl", 0.0)),
            return_pct=float(t.get("return_pct", 0.0)),
            exit_reason=str(t.get("exit_reason", "END_OF_DAY")),
            holding_duration_bars=int(t.get("holding_days", 1)),
            session_date=date.fromisoformat(e_date_str) if e_date_str else start_date_obj,
            details_json=json.dumps(trade_payload, default=str),
        )
        session.add(tr_rec)

    return run_id


def save_swing_backtest_run(run_result: dict[str, Any]) -> None:
    """Save a swing portfolio backtest result both to dedicated swing storage and primary backtest_runs."""
    if engine is None:
        return
    with SessionLocal() as session:
        metrics = {
            "win_rate": run_result.get("win_rate", 0.0),
            "profit_factor": run_result.get("profit_factor", 0.0),
            "sharpe_ratio": run_result.get("sharpe_ratio", 0.0),
            "expectancy_inr": run_result.get("expectancy_inr", 0.0),
            "expectancy_r": run_result.get("expectancy_r", 0.0),
            "avg_win": run_result.get("avg_win", 0.0),
            "avg_loss": run_result.get("avg_loss", 0.0),
            "avg_holding_days": run_result.get("avg_holding_days", 0.0),
            "costs_breakdown": run_result.get("costs_breakdown", {}),
            "execution_time_ms": run_result.get("execution_time_ms", 0.0),
            "gap_rejected_orders_count": int(run_result.get("gap_rejected_orders_count", 0) or 0),
            "skipped_candidates": (run_result.get("skipped_candidates") or [])[:500],
        }
        run_id = run_result.get("run_id") or f"SWING_{uuid.uuid4().hex[:8]}"
        record = SwingBacktestRunRecord(
            id=run_id,
            strategy_id=run_result.get("strategy_id", "MULTI_STRATEGY"),
            universe=run_result.get("universe", "NIFTY_50"),
            start_date=str(run_result.get("start_date", "")),
            end_date=str(run_result.get("end_date", "")),
            initial_capital=float(run_result.get("initial_capital", 100000.0)),
            ending_capital=float(run_result.get("ending_capital", 100000.0)),
            net_pnl=float(run_result.get("net_pnl", 0.0)),
            return_pct=float(run_result.get("return_pct", 0.0)),
            win_rate=float(run_result.get("win_rate", 0.0)),
            profit_factor=float(run_result.get("profit_factor", 0.0)),
            max_drawdown_pct=float(run_result.get("max_drawdown_pct", 0.0)),
            max_drawdown_inr=float(run_result.get("max_drawdown_inr", 0.0)),
            sharpe_ratio=float(run_result.get("sharpe_ratio", 0.0)),
            expectancy_inr=float(run_result.get("expectancy_inr", 0.0)),
            expectancy_r=float(run_result.get("expectancy_r", 0.0)),
            total_trades=int(run_result.get("total_trades", 0)),
            winning_trades=int(run_result.get("winning_trades", 0)),
            losing_trades=int(run_result.get("losing_trades", 0)),
            total_costs=float(run_result.get("total_costs", 0.0)),
            metrics_json=json.dumps(metrics),
            equity_curve_json=json.dumps(run_result.get("equity_curve", [])),
            trades_json=json.dumps(run_result.get("trades", [])),
            created_at=datetime.now(timezone.utc),
        )
        session.add(record)

        # DBA-Grade Primary Persistence into backtest_runs and backtest_trades
        try:
            _persist_swing_run_as_backtest_run(session, run_result)
        except Exception as p_exc:
            logger.warning("Error persisting swing run to backtest_runs: %s", p_exc)

        session.commit()


def backfill_swing_runs_to_backtest_runs(session: Any) -> int:
    """DBA Utility: Backfill historical swing backtests from swing_backtest_runs into backtest_runs."""
    records = session.scalars(select(SwingBacktestRunRecord)).all()
    count = 0
    for r in records:
        existing = session.scalar(select(BacktestRunRecord).where(BacktestRunRecord.id == r.id))
        if existing is None:
            try:
                metrics_data = json.loads(r.metrics_json) if r.metrics_json else {}
                trades_data = json.loads(r.trades_json) if r.trades_json else []
                equity_curve_data = json.loads(r.equity_curve_json) if r.equity_curve_json else []
                run_dict = {
                    "run_id": r.id,
                    "strategy_id": r.strategy_id,
                    "strategy_name": r.strategy_id,
                    "universe": r.universe,
                    "symbol": r.universe,
                    "start_date": r.start_date,
                    "end_date": r.end_date,
                    "initial_capital": r.initial_capital,
                    "ending_capital": r.ending_capital,
                    "net_pnl": r.net_pnl,
                    "return_pct": r.return_pct,
                    "win_rate": r.win_rate,
                    "profit_factor": r.profit_factor,
                    "max_drawdown_pct": r.max_drawdown_pct,
                    "max_drawdown_inr": r.max_drawdown_inr,
                    "sharpe_ratio": r.sharpe_ratio,
                    "expectancy_inr": r.expectancy_inr,
                    "expectancy_r": r.expectancy_r,
                    "total_trades": r.total_trades,
                    "winning_trades": r.winning_trades,
                    "losing_trades": r.losing_trades,
                    "total_costs": r.total_costs,
                    "avg_win": metrics_data.get("avg_win", 0.0),
                    "avg_loss": metrics_data.get("avg_loss", 0.0),
                    "avg_holding_days": metrics_data.get("avg_holding_days", 0.0),
                    "costs_breakdown": metrics_data.get("costs_breakdown", {}),
                    "equity_curve": equity_curve_data,
                    "trades": trades_data,
                    "config_snapshot": {
                        "timeframe": "1d",
                        "sizing_mode": "fixed_capital",
                        "sizing_value": r.initial_capital,
                        "slippage_pct": 0.0005,
                    },
                }
                _persist_swing_run_as_backtest_run(session, run_dict)
                count += 1
            except Exception as backfill_exc:
                logger.debug("Backfill failed for run %s: %s", r.id, backfill_exc)
    if count > 0:
        session.commit()
    return count


def get_swing_backtest_runs(limit: int = 50) -> list[dict[str, Any]]:
    """Retrieve list of swing backtest runs."""
    if engine is None:
        return []
    with SessionLocal() as session:
        records = session.scalars(
            select(SwingBacktestRunRecord).order_by(SwingBacktestRunRecord.created_at.desc()).limit(limit)
        ).all()
        return [
            {
                "run_id": r.id,
                "strategy_id": r.strategy_id,
                "universe": r.universe,
                "start_date": r.start_date,
                "end_date": r.end_date,
                "initial_capital": r.initial_capital,
                "ending_capital": r.ending_capital,
                "net_pnl": r.net_pnl,
                "return_pct": r.return_pct,
                "win_rate": r.win_rate,
                "profit_factor": r.profit_factor,
                "max_drawdown_pct": r.max_drawdown_pct,
                "total_trades": r.total_trades,
                "winning_trades": r.winning_trades,
                "losing_trades": r.losing_trades,
                "created_at": r.created_at.isoformat(),
            }
            for r in records
        ]


def get_swing_backtest_run_by_id(run_id: str) -> dict[str, Any] | None:
    """Retrieve detailed swing backtest run by ID."""
    if engine is None:
        return None
    with SessionLocal() as session:
        r = session.scalar(select(SwingBacktestRunRecord).where(SwingBacktestRunRecord.id == run_id))
        if r is None:
            return None
        metrics = json.loads(r.metrics_json)
        return {
            "run_id": r.id,
            "strategy_id": r.strategy_id,
            "universe": r.universe,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "initial_capital": r.initial_capital,
            "ending_capital": r.ending_capital,
            "net_pnl": r.net_pnl,
            "return_pct": r.return_pct,
            "win_rate": r.win_rate,
            "profit_factor": r.profit_factor,
            "max_drawdown_pct": r.max_drawdown_pct,
            "max_drawdown_inr": r.max_drawdown_inr,
            "sharpe_ratio": r.sharpe_ratio,
            "expectancy_inr": r.expectancy_inr,
            "expectancy_r": r.expectancy_r,
            "total_trades": r.total_trades,
            "winning_trades": r.winning_trades,
            "losing_trades": r.losing_trades,
            "avg_win": metrics.get("avg_win", 0.0),
            "avg_loss": metrics.get("avg_loss", 0.0),
            "avg_holding_days": metrics.get("avg_holding_days", 0.0),
            "total_costs": r.total_costs,
            "costs_breakdown": metrics.get("costs_breakdown", {}),
            "equity_curve": json.loads(r.equity_curve_json),
            "trades": json.loads(r.trades_json),
            "execution_time_ms": metrics.get("execution_time_ms", 0.0),
            "created_at": r.created_at.isoformat(),
        }


# =============================================================================
# OPTIONS LAB — DEDICATED RELATIONAL SCHEMA & PERSISTENCE LAYER
# =============================================================================


class OptionContractRecord(Base):
    __tablename__ = "option_contracts"
    __table_args__ = (
        UniqueConstraint("instrument_key", name="uq_option_contract_instrument_key"),
        Index("ix_option_contracts_underlying_expiry", "underlying_key", "expiry_date", "instrument_type", "strike_price"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    exchange_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trading_symbol: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    segment: Mapped[str] = mapped_column(String(32), default="NSE_FO", nullable=False)
    exchange: Mapped[str] = mapped_column(String(16), default="NSE", nullable=False)
    underlying_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    underlying_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    underlying_type: Mapped[str] = mapped_column(String(32), default="INDEX", nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    instrument_type: Mapped[str] = mapped_column(String(8), nullable=False)  # CE or PE
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False)
    minimum_lot: Mapped[int] = mapped_column(Integer, nullable=False)
    tick_size: Mapped[float] = mapped_column(Float, default=0.05, nullable=False)
    freeze_quantity: Mapped[int] = mapped_column(Integer, default=1800, nullable=False)
    weekly: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_expired: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), default="upstox", nullable=False)
    metadata_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class OptionExpiryRecord(Base):
    __tablename__ = "option_expiries"
    __table_args__ = (
        UniqueConstraint("underlying_key", "expiry_date", name="uq_option_expiry_underlying_date"),
        Index("ix_option_expiries_lookup", "underlying_key", "expiry_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    underlying_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    expiry_type: Mapped[str] = mapped_column(String(32), default="weekly", nullable=False)
    is_expired: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="upstox_option_contract", nullable=False)
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class OptionChainSnapshotRecord(Base):
    __tablename__ = "option_chain_snapshots"
    __table_args__ = (
        Index("ix_option_chain_snapshots_lookup", "underlying_key", "expiry_date", "snapshot_time"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    underlying_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    snapshot_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    spot_price: Mapped[float] = mapped_column(Float, nullable=False)
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    pcr: Mapped[float | None] = mapped_column(Float, nullable=True)
    ce_instrument_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pe_instrument_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ce_quote_json: Mapped[str] = mapped_column(Text, default="{}")
    pe_quote_json: Mapped[str] = mapped_column(Text, default="{}")
    ce_greeks_json: Mapped[str] = mapped_column(Text, default="{}")
    pe_greeks_json: Mapped[str] = mapped_column(Text, default="{}")
    source: Mapped[str] = mapped_column(String(64), default="LIVE_PROVIDER_GREEKS", nullable=False)


class OptionCandleRecord(Base):
    __tablename__ = "option_candles"
    __table_args__ = (
        UniqueConstraint("instrument_key", "interval", "candle_time", name="uq_option_candle_key_int_time"),
        Index("ix_option_candles_lookup", "instrument_key", "interval", "candle_time"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    interval: Mapped[str] = mapped_column(String(16), nullable=False)
    candle_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    open_interest: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), default="upstox", nullable=False)
    data_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class OptionDataJobRecord(Base):
    __tablename__ = "option_data_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    underlying_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    expiry_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    interval: Mapped[str | None] = mapped_column(String(16), nullable=True)
    requested_range: Mapped[str | None] = mapped_column(String(128), nullable=True)
    retrieved_range: Mapped[str | None] = mapped_column(String(128), nullable=True)
    contract_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    candle_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    api_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="COMPLETED", nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_quality_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class OptionBacktestRunRecord(Base):
    __tablename__ = "option_backtest_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    underlying_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    underlying_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    strategy_name: Mapped[str] = mapped_column(String(128), nullable=False)
    strategy_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    signal_timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    option_timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    initial_capital: Mapped[float] = mapped_column(Float, nullable=False)
    ending_capital: Mapped[float] = mapped_column(Float, nullable=False)
    execution_model: Mapped[str] = mapped_column(String(64), default="NEXT_BAR_OPEN_WITH_SLIPPAGE", nullable=False)
    cost_model_version: Mapped[str] = mapped_column(String(64), default="upstox_nse_options_effective_v1", nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    data_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="COMPLETED", nullable=False)

    gross_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_costs: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False, index=True)
    total_return_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    winning_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    losing_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    profit_factor: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    expectancy_per_trade: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    config_json: Mapped[str] = mapped_column(Text, default="{}")
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    data_quality_json: Mapped[str] = mapped_column(Text, default="{}")
    equity_curve_json: Mapped[str] = mapped_column(Text, default="[]")
    skipped_signals_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class OptionBacktestTradeRecord(Base):
    __tablename__ = "option_backtest_trades"
    __table_args__ = (
        Index("ix_option_backtest_trades_run_trade_num", "run_id", "trade_number"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("option_backtest_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trade_number: Mapped[int] = mapped_column(Integer, nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    trading_symbol: Mapped[str] = mapped_column(String(128), nullable=False)
    underlying_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    option_type: Mapped[str] = mapped_column(String(8), nullable=False)  # CE or PE
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    direction_signal: Mapped[str] = mapped_column(String(16), nullable=False)  # LONG or SHORT
    signal_time: Mapped[int] = mapped_column(Integer, nullable=False)
    signal_spot_price: Mapped[float] = mapped_column(Float, nullable=False)
    entry_time: Mapped[int] = mapped_column(Integer, nullable=False)
    exit_time: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_premium: Mapped[float] = mapped_column(Float, nullable=False)
    exit_premium: Mapped[float] = mapped_column(Float, nullable=False)
    stop_premium: Mapped[float] = mapped_column(Float, nullable=False)
    target_premium: Mapped[float] = mapped_column(Float, nullable=False)
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False)
    lots: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    gross_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    slippage_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    brokerage: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    stt: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    exchange_charges: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    gst: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    sebi_fees: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    stamp_duty: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ipft: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_costs: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    return_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(64), nullable=False)
    holding_bars: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    dte_at_entry: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    dte_at_exit: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mfe_premium: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    mae_premium: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    greeks_source: Mapped[str] = mapped_column(String(64), default="MODELLED_GREEKS", nullable=False)
    diagnostics_json: Mapped[str] = mapped_column(Text, default="{}")


def upsert_option_contracts(contracts: list[dict[str, Any]], *, is_expired: bool = False) -> int:
    """Persist Upstox option contracts and expiries into option_contracts and option_expiries."""
    if engine is None or not contracts:
        return 0
    now = datetime.now(timezone.utc)
    saved = 0
    expiries_seen: dict[tuple[str, date], bool] = {}
    with SessionLocal() as session:
        for item in contracts:
            ik = str(item.get("instrument_key") or "").strip()
            exp_str = str(item.get("expiry") or item.get("expiry_date") or "").strip()
            if not ik or not exp_str:
                continue
            try:
                exp_dt = date.fromisoformat(exp_str[:10])
            except ValueError:
                continue
            uk = str(item.get("underlying_key") or "NSE_INDEX|Nifty 50").strip()
            raw_tick = float(item.get("tick_size") or 5.0)
            # Upstox /v2/option/contract returns tick_size=5 (paise) or 0.05 (INR)
            tick_inr = round(raw_tick / 100.0, 4) if raw_tick >= 1.0 else round(max(0.01, raw_tick), 4)
            lot_sz = int(item.get("lot_size") or item.get("minimum_lot") or 25)
            min_lot = int(item.get("minimum_lot") or lot_sz)
            freeze_qty = int(float(item.get("freeze_quantity") or 1800))
            is_weekly = bool(item.get("weekly", True))
            expiries_seen[(uk, exp_dt)] = is_weekly

            existing = session.scalar(select(OptionContractRecord).where(OptionContractRecord.instrument_key == ik))
            if existing is None:
                session.add(
                    OptionContractRecord(
                        instrument_key=ik,
                        exchange_token=str(item.get("exchange_token") or ""),
                        trading_symbol=str(item.get("trading_symbol") or ik),
                        name=str(item.get("name") or "NIFTY"),
                        segment=str(item.get("segment") or "NSE_FO"),
                        exchange=str(item.get("exchange") or "NSE"),
                        underlying_key=uk,
                        underlying_symbol=str(item.get("underlying_symbol") or item.get("name") or "NIFTY"),
                        underlying_type=str(item.get("underlying_type") or "INDEX"),
                        expiry_date=exp_dt,
                        strike_price=float(item.get("strike_price") or 0.0),
                        instrument_type=str(item.get("instrument_type") or "CE").upper(),
                        lot_size=lot_sz,
                        minimum_lot=min_lot,
                        tick_size=tick_inr,
                        freeze_quantity=freeze_qty,
                        weekly=is_weekly,
                        is_expired=is_expired,
                        provider="upstox",
                        fetched_at=now,
                    )
                )
            else:
                existing.trading_symbol = str(item.get("trading_symbol") or existing.trading_symbol)
                existing.lot_size = lot_sz
                existing.minimum_lot = min_lot
                existing.tick_size = tick_inr
                existing.freeze_quantity = freeze_qty
                existing.weekly = is_weekly
                existing.is_expired = is_expired or existing.is_expired
                existing.fetched_at = now
            saved += 1

        for (uk, exp_dt), is_weekly in expiries_seen.items():
            exp_rec = session.scalar(
                select(OptionExpiryRecord).where(
                    OptionExpiryRecord.underlying_key == uk,
                    OptionExpiryRecord.expiry_date == exp_dt,
                )
            )
            if exp_rec is None:
                session.add(
                    OptionExpiryRecord(
                        underlying_key=uk,
                        expiry_date=exp_dt,
                        expiry_type="weekly" if is_weekly else "monthly",
                        is_expired=is_expired,
                        source="upstox_expired_contract" if is_expired else "upstox_option_contract",
                        verified_at=now,
                    )
                )
            else:
                exp_rec.verified_at = now
        session.commit()
    return saved


def get_cached_option_contracts(
    underlying_key: str = "NSE_INDEX|Nifty 50",
    expiry_date: date | None = None,
    option_type: str | None = None,
) -> list[dict[str, Any]]:
    if engine is None:
        return []
    with SessionLocal() as session:
        stmt = select(OptionContractRecord).where(OptionContractRecord.underlying_key == underlying_key)
        if expiry_date is not None:
            stmt = stmt.where(OptionContractRecord.expiry_date == expiry_date)
        if option_type in ("CE", "PE"):
            stmt = stmt.where(OptionContractRecord.instrument_type == option_type)
        stmt = stmt.order_by(OptionContractRecord.expiry_date, OptionContractRecord.strike_price, OptionContractRecord.instrument_type)
        rows = session.scalars(stmt).all()
        return [
            {
                "instrument_key": r.instrument_key,
                "exchange_token": r.exchange_token,
                "trading_symbol": r.trading_symbol,
                "name": r.name,
                "segment": r.segment,
                "exchange": r.exchange,
                "underlying_key": r.underlying_key,
                "underlying_symbol": r.underlying_symbol,
                "underlying_type": r.underlying_type,
                "expiry": r.expiry_date.isoformat(),
                "strike_price": r.strike_price,
                "instrument_type": r.instrument_type,
                "lot_size": r.lot_size,
                "minimum_lot": r.minimum_lot,
                "tick_size": r.tick_size,
                "freeze_quantity": r.freeze_quantity,
                "weekly": r.weekly,
                "is_expired": r.is_expired,
            }
            for r in rows
        ]


def get_cached_option_expiries(underlying_key: str = "NSE_INDEX|Nifty 50") -> list[dict[str, Any]]:
    if engine is None:
        return []
    with SessionLocal() as session:
        rows = session.scalars(
            select(OptionExpiryRecord)
            .where(OptionExpiryRecord.underlying_key == underlying_key)
            .order_by(OptionExpiryRecord.expiry_date)
        ).all()
        return [
            {
                "underlying_key": r.underlying_key,
                "expiry_date": r.expiry_date.isoformat(),
                "expiry_type": r.expiry_type,
                "is_expired": r.is_expired,
                "source": r.source,
                "verified_at": r.verified_at.isoformat(),
            }
            for r in rows
        ]


def upsert_option_candles(
    instrument_key: str,
    interval: str,
    candles: list[dict[str, Any]],
    *,
    expiry_date: date | None = None,
    provider: str = "upstox",
) -> int:
    if engine is None or not candles:
        return 0
    saved = 0
    with SessionLocal() as session:
        for c in candles:
            ts = int(c["time"])
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            existing = session.scalar(
                select(OptionCandleRecord).where(
                    OptionCandleRecord.instrument_key == instrument_key,
                    OptionCandleRecord.interval == interval,
                    OptionCandleRecord.candle_time == dt,
                )
            )
            if existing is None:
                session.add(
                    OptionCandleRecord(
                        instrument_key=instrument_key,
                        expiry_date=expiry_date,
                        interval=interval,
                        candle_time=dt,
                        open=float(c["open"]),
                        high=float(c["high"]),
                        low=float(c["low"]),
                        close=float(c["close"]),
                        volume=int(c.get("volume") or 0),
                        open_interest=int(c.get("open_interest") or c.get("oi") or 0),
                        provider=provider,
                    )
                )
            else:
                existing.open = float(c["open"])
                existing.high = float(c["high"])
                existing.low = float(c["low"])
                existing.close = float(c["close"])
                existing.volume = int(c.get("volume") or 0)
                existing.open_interest = int(c.get("open_interest") or c.get("oi") or existing.open_interest or 0)
            saved += 1
        session.commit()
    return saved


def get_cached_option_candles(
    instrument_key: str,
    interval: str,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    if engine is None:
        return []
    with SessionLocal() as session:
        stmt = select(OptionCandleRecord).where(
            OptionCandleRecord.instrument_key == instrument_key,
            OptionCandleRecord.interval == interval,
        )
        if start_date is not None:
            start_dt = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=IST).astimezone(timezone.utc)
            stmt = stmt.where(OptionCandleRecord.candle_time >= start_dt)
        if end_date is not None:
            end_dt = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=IST).astimezone(timezone.utc)
            stmt = stmt.where(OptionCandleRecord.candle_time <= end_dt)
        stmt = stmt.order_by(OptionCandleRecord.candle_time)
        rows = session.scalars(stmt).all()
        return [
            {
                "time": int(r.candle_time.timestamp()),
                "open": r.open,
                "high": r.high,
                "low": r.low,
                "close": r.close,
                "volume": r.volume,
                "open_interest": r.open_interest,
            }
            for r in rows
        ]


def save_option_data_job(job: dict[str, Any]) -> None:
    if engine is None:
        return
    with SessionLocal() as session:
        jid = str(job.get("id") or f"optjob_{uuid4().hex[:10]}")
        rec = session.scalar(select(OptionDataJobRecord).where(OptionDataJobRecord.id == jid))
        if rec is None:
            rec = OptionDataJobRecord(
                id=jid,
                job_type=str(job.get("job_type") or "CONTRACT_REFRESH"),
                underlying_key=str(job.get("underlying_key") or "NSE_INDEX|Nifty 50"),
                expiry_date=job.get("expiry_date"),
                interval=job.get("interval"),
                requested_range=job.get("requested_range"),
                retrieved_range=job.get("retrieved_range"),
                contract_count=int(job.get("contract_count") or 0),
                candle_count=int(job.get("candle_count") or 0),
                api_calls=int(job.get("api_calls") or 1),
                status=str(job.get("status") or "COMPLETED"),
                error_code=job.get("error_code"),
                error_detail=job.get("error_detail"),
                data_quality_json=json.dumps(job.get("data_quality") or {}),
            )
            session.add(rec)
        else:
            rec.status = str(job.get("status") or rec.status)
            rec.contract_count = int(job.get("contract_count") or rec.contract_count)
            rec.candle_count = int(job.get("candle_count") or rec.candle_count)
            rec.error_code = job.get("error_code")
            rec.error_detail = job.get("error_detail")
        session.commit()


def list_option_data_jobs(limit: int = 30) -> list[dict[str, Any]]:
    if engine is None:
        return []
    with SessionLocal() as session:
        rows = session.scalars(
            select(OptionDataJobRecord).order_by(OptionDataJobRecord.created_at.desc()).limit(limit)
        ).all()
        return [
            {
                "id": r.id,
                "job_type": r.job_type,
                "underlying_key": r.underlying_key,
                "expiry_date": r.expiry_date,
                "interval": r.interval,
                "requested_range": r.requested_range,
                "retrieved_range": r.retrieved_range,
                "contract_count": r.contract_count,
                "candle_count": r.candle_count,
                "api_calls": r.api_calls,
                "status": r.status,
                "error_code": r.error_code,
                "error_detail": r.error_detail,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]


def save_option_backtest_run(run_data: dict[str, Any]) -> str:
    if engine is None:
        return str(run_data.get("id") or "")
    run_id = str(run_data["id"])
    metrics = run_data.get("metrics") or {}
    trades = run_data.get("trades") or []
    with SessionLocal() as session:
        existing = session.scalar(select(OptionBacktestRunRecord).where(OptionBacktestRunRecord.id == run_id))
        if existing is not None:
            session.delete(existing)
            session.flush()

        rec = OptionBacktestRunRecord(
            id=run_id,
            underlying_key=str(run_data.get("underlying_key") or "NSE_INDEX|Nifty 50"),
            underlying_symbol=str(run_data.get("underlying_symbol") or "NIFTY 50"),
            strategy_id=str(run_data.get("strategy_id") or ""),
            strategy_name=str(run_data.get("strategy_name") or ""),
            strategy_version=int(run_data.get("strategy_version") or 1),
            signal_timeframe=str(run_data.get("signal_timeframe") or "15m"),
            option_timeframe=str(run_data.get("option_timeframe") or "5m"),
            start_date=date.fromisoformat(str(run_data["start_date"])[:10]),
            end_date=date.fromisoformat(str(run_data["end_date"])[:10]),
            initial_capital=float(run_data.get("initial_capital") or 100000.0),
            ending_capital=float(metrics.get("ending_capital") or run_data.get("initial_capital") or 100000.0),
            execution_model=str(run_data.get("execution_model") or "NEXT_BAR_OPEN_WITH_SLIPPAGE"),
            cost_model_version=str(run_data.get("cost_model_version") or "upstox_nse_options_effective_v1"),
            config_hash=str(run_data.get("config_hash") or ""),
            data_hash=str(run_data.get("data_hash") or ""),
            status=str(run_data.get("status") or "COMPLETED"),
            gross_pnl=float(metrics.get("gross_pnl") or 0.0),
            total_costs=float(metrics.get("total_costs") or 0.0),
            net_pnl=float(metrics.get("net_pnl") or 0.0),
            total_return_pct=float(metrics.get("total_return_pct") or 0.0),
            total_trades=int(metrics.get("total_trades") or 0),
            winning_trades=int(metrics.get("winning_trades") or 0),
            losing_trades=int(metrics.get("losing_trades") or 0),
            win_rate_pct=float(metrics.get("win_rate_pct") or 0.0),
            profit_factor=float(metrics.get("profit_factor") or 0.0),
            max_drawdown_pct=float(metrics.get("max_drawdown_pct") or 0.0),
            expectancy_per_trade=float(metrics.get("expectancy_per_trade") or 0.0),
            config_json=json.dumps(run_data.get("config") or {}, default=str),
            metrics_json=json.dumps(metrics, default=str),
            data_quality_json=json.dumps(run_data.get("data_quality") or {}, default=str),
            equity_curve_json=json.dumps(run_data.get("equity_curve") or [], default=str),
            skipped_signals_json=json.dumps(run_data.get("skipped_signals") or [], default=str),
        )
        session.add(rec)

        for idx, t in enumerate(trades, start=1):
            session.add(
                OptionBacktestTradeRecord(
                    id=f"{run_id}_T{idx:04d}",
                    run_id=run_id,
                    trade_number=int(t.get("trade_number") or idx),
                    instrument_key=str(t.get("instrument_key") or ""),
                    trading_symbol=str(t.get("trading_symbol") or ""),
                    underlying_symbol=str(t.get("underlying_symbol") or "NIFTY"),
                    option_type=str(t.get("option_type") or "CE"),
                    strike_price=float(t.get("strike_price") or 0.0),
                    expiry_date=date.fromisoformat(str(t.get("expiry_date") or run_data["end_date"])[:10]),
                    direction_signal=str(t.get("direction_signal") or "LONG"),
                    signal_time=int(t.get("signal_time") or 0),
                    signal_spot_price=float(t.get("signal_spot_price") or 0.0),
                    entry_time=int(t.get("entry_time") or 0),
                    exit_time=int(t.get("exit_time") or 0),
                    entry_premium=float(t.get("entry_premium") or 0.0),
                    exit_premium=float(t.get("exit_premium") or 0.0),
                    stop_premium=float(t.get("stop_premium") or 0.0),
                    target_premium=float(t.get("target_premium") or 0.0),
                    lot_size=int(t.get("lot_size") or 25),
                    lots=int(t.get("lots") or 1),
                    quantity=int(t.get("quantity") or 25),
                    gross_pnl=float(t.get("gross_pnl") or 0.0),
                    slippage_cost=float(t.get("slippage_cost") or 0.0),
                    brokerage=float(t.get("brokerage") or 0.0),
                    stt=float(t.get("stt") or 0.0),
                    exchange_charges=float(t.get("exchange_charges") or 0.0),
                    gst=float(t.get("gst") or 0.0),
                    sebi_fees=float(t.get("sebi_fees") or 0.0),
                    stamp_duty=float(t.get("stamp_duty") or 0.0),
                    ipft=float(t.get("ipft") or 0.0),
                    total_costs=float(t.get("total_costs") or 0.0),
                    net_pnl=float(t.get("net_pnl") or 0.0),
                    return_pct=float(t.get("return_pct") or 0.0),
                    exit_reason=str(t.get("exit_reason") or "END_OF_DAY"),
                    holding_bars=int(t.get("holding_bars") or 1),
                    dte_at_entry=int(t.get("dte_at_entry") or 0),
                    dte_at_exit=int(t.get("dte_at_exit") or 0),
                    mfe_premium=float(t.get("mfe_premium") or 0.0),
                    mae_premium=float(t.get("mae_premium") or 0.0),
                    greeks_source=str(t.get("greeks_source") or "MODELLED_GREEKS"),
                    diagnostics_json=json.dumps(t.get("diagnostics") or {}, default=str),
                )
            )
        session.commit()
    return run_id


def list_option_backtest_runs(limit: int = 50) -> list[dict[str, Any]]:
    if engine is None:
        return []
    with SessionLocal() as session:
        rows = session.scalars(
            select(OptionBacktestRunRecord).order_by(OptionBacktestRunRecord.created_at.desc()).limit(limit)
        ).all()
        return [
            {
                "id": r.id,
                "underlying_key": r.underlying_key,
                "underlying_symbol": r.underlying_symbol,
                "strategy_id": r.strategy_id,
                "strategy_name": r.strategy_name,
                "strategy_version": r.strategy_version,
                "signal_timeframe": r.signal_timeframe,
                "option_timeframe": r.option_timeframe,
                "start_date": r.start_date.isoformat(),
                "end_date": r.end_date.isoformat(),
                "initial_capital": r.initial_capital,
                "ending_capital": r.ending_capital,
                "execution_model": r.execution_model,
                "cost_model_version": r.cost_model_version,
                "config_hash": r.config_hash,
                "data_hash": r.data_hash,
                "status": r.status,
                "gross_pnl": r.gross_pnl,
                "total_costs": r.total_costs,
                "net_pnl": r.net_pnl,
                "total_return_pct": r.total_return_pct,
                "total_trades": r.total_trades,
                "winning_trades": r.winning_trades,
                "losing_trades": r.losing_trades,
                "win_rate_pct": r.win_rate_pct,
                "profit_factor": r.profit_factor,
                "max_drawdown_pct": r.max_drawdown_pct,
                "expectancy_per_trade": r.expectancy_per_trade,
                "metrics": {
                    "initial_capital": r.initial_capital,
                    "ending_capital": r.ending_capital,
                    "gross_pnl": r.gross_pnl,
                    "total_costs": r.total_costs,
                    "net_pnl": r.net_pnl,
                    "total_return_pct": r.total_return_pct,
                    "total_trades": r.total_trades,
                    "winning_trades": r.winning_trades,
                    "losing_trades": r.losing_trades,
                    "win_rate_pct": r.win_rate_pct,
                    "profit_factor": r.profit_factor,
                    "max_drawdown_pct": r.max_drawdown_pct,
                    "expectancy_per_trade": r.expectancy_per_trade,
                },
                "config": json.loads(r.config_json or "{}"),
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]


def get_option_backtest_run_by_id(run_id: str) -> dict[str, Any] | None:
    if engine is None:
        return None
    with SessionLocal() as session:
        r = session.scalar(select(OptionBacktestRunRecord).where(OptionBacktestRunRecord.id == run_id))
        if r is None:
            return None
        trades_rows = session.scalars(
            select(OptionBacktestTradeRecord)
            .where(OptionBacktestTradeRecord.run_id == run_id)
            .order_by(OptionBacktestTradeRecord.trade_number)
        ).all()
        trades = [
            {
                "trade_id": t.id,
                "trade_number": t.trade_number,
                "instrument_key": t.instrument_key,
                "trading_symbol": t.trading_symbol,
                "underlying_symbol": t.underlying_symbol,
                "option_type": t.option_type,
                "strike_price": t.strike_price,
                "expiry_date": t.expiry_date.isoformat(),
                "direction_signal": t.direction_signal,
                "signal_time": t.signal_time,
                "signal_spot_price": t.signal_spot_price,
                "entry_time": t.entry_time,
                "exit_time": t.exit_time,
                "entry_premium": t.entry_premium,
                "exit_premium": t.exit_premium,
                "stop_premium": t.stop_premium,
                "target_premium": t.target_premium,
                "lot_size": t.lot_size,
                "lots": t.lots,
                "quantity": t.quantity,
                "gross_pnl": t.gross_pnl,
                "slippage_cost": t.slippage_cost,
                "brokerage": t.brokerage,
                "stt": t.stt,
                "exchange_charges": t.exchange_charges,
                "gst": t.gst,
                "sebi_fees": t.sebi_fees,
                "stamp_duty": t.stamp_duty,
                "ipft": t.ipft,
                "total_costs": t.total_costs,
                "net_pnl": t.net_pnl,
                "return_pct": t.return_pct,
                "exit_reason": t.exit_reason,
                "holding_bars": t.holding_bars,
                "dte_at_entry": t.dte_at_entry,
                "dte_at_exit": t.dte_at_exit,
                "mfe_premium": t.mfe_premium,
                "mae_premium": t.mae_premium,
                "greeks_source": t.greeks_source,
                "diagnostics": json.loads(t.diagnostics_json or "{}"),
            }
            for t in trades_rows
        ]
        return {
            "id": r.id,
            "underlying_key": r.underlying_key,
            "underlying_symbol": r.underlying_symbol,
            "strategy_id": r.strategy_id,
            "strategy_name": r.strategy_name,
            "strategy_version": r.strategy_version,
            "signal_timeframe": r.signal_timeframe,
            "option_timeframe": r.option_timeframe,
            "start_date": r.start_date.isoformat(),
            "end_date": r.end_date.isoformat(),
            "initial_capital": r.initial_capital,
            "ending_capital": r.ending_capital,
            "execution_model": r.execution_model,
            "cost_model_version": r.cost_model_version,
            "config_hash": r.config_hash,
            "data_hash": r.data_hash,
            "status": r.status,
            "config": json.loads(r.config_json or "{}"),
            "metrics": json.loads(r.metrics_json or "{}"),
            "data_quality": json.loads(r.data_quality_json or "{}"),
            "equity_curve": json.loads(r.equity_curve_json or "[]"),
            "skipped_signals": json.loads(r.skipped_signals_json or "[]"),
            "trades": trades,
            "created_at": r.created_at.isoformat(),
        }


def get_options_coverage_summary(underlying_key: str = "NSE_INDEX|Nifty 50") -> dict[str, Any]:
    if engine is None:
        return {
            "contracts_cached": 0,
            "expiries_cached": 0,
            "option_candles_stored": 0,
            "runs_stored": 0,
            "earliest_expiry": None,
            "latest_expiry": None,
        }
    with SessionLocal() as session:
        c_cnt = int(
            session.scalar(
                select(func.count(OptionContractRecord.id)).where(OptionContractRecord.underlying_key == underlying_key)
            )
            or 0
        )
        e_cnt = int(
            session.scalar(
                select(func.count(OptionExpiryRecord.id)).where(OptionExpiryRecord.underlying_key == underlying_key)
            )
            or 0
        )
        cd_cnt = int(session.scalar(select(func.count(OptionCandleRecord.id))) or 0)
        r_cnt = int(session.scalar(select(func.count(OptionBacktestRunRecord.id))) or 0)
        min_exp = session.scalar(
            select(func.min(OptionExpiryRecord.expiry_date)).where(OptionExpiryRecord.underlying_key == underlying_key)
        )
        max_exp = session.scalar(
            select(func.max(OptionExpiryRecord.expiry_date)).where(OptionExpiryRecord.underlying_key == underlying_key)
        )
        min_candle = session.scalar(select(func.min(OptionCandleRecord.candle_time)))
        max_candle = session.scalar(select(func.max(OptionCandleRecord.candle_time)))
        return {
            "underlying_key": underlying_key,
            "total_contracts": c_cnt,
            "active_contracts": c_cnt,
            "expired_contracts": 0,
            "total_expiries": e_cnt,
            "total_candles": cd_cnt,
            "contracts_cached": c_cnt,
            "expiries_cached": e_cnt,
            "option_candles_stored": cd_cnt,
            "runs_stored": r_cnt,
            "earliest_candle": min_candle.isoformat() if min_candle else None,
            "latest_candle": max_candle.isoformat() if max_candle else None,
            "earliest_expiry": min_exp.isoformat() if min_exp else None,
            "latest_expiry": max_exp.isoformat() if max_exp else None,
            "earliest_option_candle": min_candle.isoformat() if min_candle else None,
            "latest_option_candle": max_candle.isoformat() if max_candle else None,
        }


