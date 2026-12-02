"""Typed API responses for demo/history chart data, strategies, backtesting, and signals."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Interval = Literal["1m", "3m", "5m", "15m", "30m", "1h", "1d", "1w", "1M"] | str
HistorySource = Literal[
    "synthetic_fixture",
    "upstox_intraday",
    "upstox_historical",
    "cache_aggregated",
    "database_cache",
    "memory_cache",
]
LevelsSource = Literal["synthetic_fixture", "calculated", "not_available"]


class InstrumentOut(BaseModel):
    instrument_key: str
    symbol: str
    name: str
    exchange: str
    segment: str
    demo_only: bool = True
    has_meaningful_volume: bool
    volume_label: str | None = None


class CandleOut(BaseModel):
    time: int = Field(description="Unix epoch seconds at candle interval start")
    open: float
    high: float
    low: float
    close: float
    volume: int | None = None


class HistoryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument: InstrumentOut
    interval: Interval
    session_date: date
    timezone: str = "Asia/Kolkata"
    source: HistorySource
    demo_only: bool
    volume_semantics: str
    candle_count: int
    candles: list[CandleOut]
    message: str | None = None
    previous_close: float | None = None
    first_session_previous_close: float | None = None


class LevelOut(BaseModel):
    id: str
    label: str
    price: float
    status: Literal["illustrative", "building", "complete"]
    basis: str


class LevelsOut(BaseModel):
    instrument_key: str
    session_date: date
    timezone: str = "Asia/Kolkata"
    source: LevelsSource
    demo_only: bool
    opening_range_state: Literal["building", "complete", "not_ready"]
    levels: list[LevelOut]
    message: str | None = None


class HealthOut(BaseModel):
    status: Literal["ok"] = "ok"
    mode: Literal["demo", "upstox"]
    database: Literal["connected", "unavailable"]
    provider_configured: bool
    note: str


# ============================================================================
# Strategy Lab Schemas
# ============================================================================

class StrategyParameters(BaseModel):
    model_config = ConfigDict(extra="allow")

    # Common parameters
    orb_window_minutes: int = Field(default=15, description="Minutes for opening range: 15 for 09:15-09:30")
    pdh_pdl_filter: bool = Field(default=False, description="Filter trades against Previous Day High/Low")
    pdh_pdl_buffer_pct: float = Field(default=0.05, description="Buffer % around PDH/PDL")
    risk_reward_ratio: float = Field(default=2.0, description="Target Risk-to-Reward ratio (e.g. 1.5, 2.0, 3.0)")
    breakout_buffer_points: float = Field(default=1.0, description="Breakout buffer B in points")
    stop_loss_type: Literal["structure", "atr", "hybrid", "or_opposite", "or_midpoint", "breakout_candle", "fixed_points"] = Field(
        default="structure", description="Stop loss calculation method"
    )
    stop_loss_mode: Literal["structure", "atr", "hybrid", "or_opposite", "or_midpoint", "breakout_candle", "fixed_points"] = Field(
        default="structure", description="Stop loss mode"
    )
    stop_loss_points: float = Field(default=35.0, description="Fixed stop loss in index/stock points")
    max_stop_distance_points: float = Field(default=75.0, description="Max allowed stop distance in points before skipping setup")
    min_stop_distance_points: float = Field(default=10.0, description="Min valid stop distance in points")
    max_stop_atr_mult: float | None = Field(default=3.0, description="Max stop distance as multiple of ATR")
    atr_period: int = Field(default=14, description="Period for ATR volatility calculation")
    atr_multiplier: float = Field(default=1.5, description="ATR multiplier for ATR-based stops")
    structural_stop_buffer: float = Field(default=2.0, description="Buffer in points outside market structure")
    entry_mode: Literal["breakout_confirmation", "breakout_retest"] = Field(
        default="breakout_confirmation", description="Breakout entry mode"
    )
    retest_tolerance_points: float = Field(default=5.0, description="Tolerance in points for boundary retest")
    retest_window_bars: int = Field(default=3, description="Max bars allowed for retest to complete")
    max_entry_extension_points: float = Field(default=50.0, description="Max allowed breakout extension from ORB level")
    max_entry_extension_atr_mult: float | None = Field(default=1.5, description="Max extension as ATR multiple")
    check_opposing_pdh_pdl_room: bool = Field(default=True, description="Check room to target against opposing PDH/PDL")
    entry_confirmation: Literal["candle_close", "intrabar"] = Field(
        default="candle_close", description="Breakout entry confirmation method"
    )
    permitted_entry_start: str = Field(default="09:30", description="Earliest entry time IST (HH:MM)")
    permitted_entry_end: str = Field(default="11:30", description="Latest new entry time IST (HH:MM)")
    intraday_squareoff_time: str = Field(default="15:15", description="Mandatory square-off time IST (HH:MM)")
    max_trades_per_day: int = Field(default=1, description="Max trades allowed per session")
    max_daily_loss: float = Field(default=15000.0, description="Max daily loss in INR before stopping for day")
    range_filter_enabled: bool = Field(default=False, description="Filter trades by normalized range width")


class StrategyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str = Field(default="", max_length=1000)
    strategy_type: str = Field(default="india_orb_pdh_pdl")
    instrument_key: str = Field(default="NSE_INDEX|Nifty 50")
    timeframe: Interval = Field(default="5m")
    direction: Literal["both", "long_only", "short_only"] = Field(default="both")
    parameters: dict[str, Any] = Field(default_factory=dict)


class StrategyUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    instrument_key: str | None = None
    timeframe: Interval | None = None
    direction: Literal["both", "long_only", "short_only"] | None = None
    parameters: dict[str, Any] | None = None


class StrategyVersionOut(BaseModel):
    id: str
    strategy_id: str
    version_number: int
    parameters: dict[str, Any]
    created_at: datetime


class StrategyOut(BaseModel):
    id: str
    name: str
    description: str
    strategy_type: str
    instrument_key: str
    timeframe: Interval
    direction: Literal["both", "long_only", "short_only"]
    parameters: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime
    versions: list[StrategyVersionOut] = Field(default_factory=list)


# ============================================================================
# Backtest Engine Schemas
# ============================================================================

class CostModel(BaseModel):
    brokerage_per_order: float = Field(default=20.0, description="Flat brokerage per executed order in INR")
    stt_pct: float = Field(default=0.0125, description="Securities Transaction Tax % on sell side")
    exchange_turnover_pct: float = Field(default=0.00325, description="NSE turnover charge %")
    gst_pct: float = Field(default=18.0, description="GST % on (brokerage + exchange charges)")
    sebi_charges_pct: float = Field(default=0.0001, description="SEBI turnover fees %")
    stamp_duty_pct: float = Field(default=0.003, description="Stamp duty % on buy side")


class BacktestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    initial_capital: float = Field(default=1_000_000.0, ge=10_000.0, description="Starting capital in INR")
    sizing_type: str = Field(
        default="risk_pct", description="Position sizing model"
    )
    sizing_value: float = Field(default=1.0, description="Quantity / % of capital / % risk per trade")
    lot_size: int = Field(default=25, description="Instrument lot size or contract multiplier")
    slippage_points: float = Field(default=1.0, ge=0.0, description="Execution slippage in points")
    cost_model: CostModel = Field(default_factory=CostModel)
    intraday_squareoff: bool = Field(default=True, description="Force square-off open positions at end of session")
    collision_policy: Literal["conservative_stop_first", "bar_trend"] | str = Field(
        default="conservative_stop_first",
        description="Dual touch rule when candle hits both stop and target"
    )
    skip_if_exceeds_risk_budget: bool = Field(
        default=True, description="Reject/skip trade if minimum 1 lot exceeds risk budget"
    )
    capital_base: Literal["initial_capital", "current_equity"] | str = Field(
        default="initial_capital", description="Basis for percentage risk budget sizing"
    )
    execution_model: str = Field(
        default="synthetic_index", description="Synthetic index point model vs derivative execution vs equity swing"
    )
    point_value: float = Field(default=1.0, description="INR point value per unit")
    max_consecutive_losses: int = Field(default=3, description="Max consecutive losses before stopping trading for day")
    max_holding_bars: int = Field(default=60, description="Max holding bars before forced time exit")
    enable_failed_breakout_exit: bool = Field(
        default=True, description="Early invalidation exit if bar closes back inside ORB"
    )
    failed_breakout_confirmation_bars: int = Field(
        default=1, description="Number of closes back inside ORB to trigger invalidation exit"
    )
    enable_no_follow_through_exit: bool = Field(
        default=True, description="Time stop if trade fails to reach minimum MFE in R within N bars"
    )
    no_follow_through_bars: int = Field(default=6, description="Bars to evaluate progress for no-follow-through exit")
    no_follow_through_min_r: float = Field(default=0.25, description="Minimum MFE in R required by no-follow-through bars")
    enable_breakeven_stop: bool = Field(default=False, description="Move stop to breakeven after reaching target R")
    breakeven_trigger_r: float = Field(default=1.0, description="MFE in R to trigger breakeven stop move")
    continuation_mode: Literal["none", "hold_protects_consolidation", "mfe_only", "structural_hold"] = Field(
        default="none",
        description="Post-entry continuation management mode (distinct from setup-to-confirmation max_confirm_bars)",
    )
    continuation_window_bars: int = Field(
        default=2, ge=1, le=20,
        description="Completed post-entry LTF holding candles (entry bar counts as holding bar 1) before evaluating continuation",
    )
    continuation_min_mfe_r: float = Field(
        default=0.15, ge=0.0, le=5.0,
        description="Minimum favourable excursion in R required within continuation_window_bars",
    )
    max_trade_loss_amount: float = Field(
        default=0.0, ge=0.0,
        description="External research stop: exit trade immediately if negative P&L reaches X INR (0 = disabled)",
    )


class BacktestRunRequest(BaseModel):
    strategy_id: str
    strategy_version: int | None = None
    instrument_key: str = "NSE_INDEX|Nifty 50"
    timeframe: Interval = "5m"
    start_date: date
    end_date: date
    config: BacktestConfig = Field(default_factory=BacktestConfig)
    parameters_override: dict[str, Any] | None = None


class BatchBacktestRequest(BaseModel):
    strategy_ids: list[str] = Field(..., min_length=1, description="List of strategy IDs to run concurrently")
    instrument_key: str = "NSE_INDEX|Nifty 50"
    timeframe: Interval = "15m"
    start_date: date
    end_date: date
    config: BacktestConfig = Field(default_factory=BacktestConfig)
    parameters_override: dict[str, Any] | None = None


class TradeOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    trade_number: int
    symbol: str
    direction: Literal["LONG", "SHORT"]
    entry_time: int = Field(description="Epoch seconds")
    exit_time: int = Field(description="Epoch seconds")
    signal_price: float = 0.0
    entry_price: float
    exit_price: float
    quantity: int
    stop_loss: float
    target: float
    gross_pnl: float
    brokerage_and_costs: float
    net_pnl: float
    return_pct: float
    exit_reason: str = "END_OF_DAY"
    holding_duration_bars: int
    session_date: date
    instrument_key: str | None = None
    entry_date: str | None = None
    exit_date: str | None = None
    # Transparency fields
    planned_risk_points: float = 0.0
    planned_reward_points: float = 0.0
    planned_risk_amount: float = 0.0
    planned_reward_amount: float = 0.0
    planned_rr: float = 2.0
    slippage_impact: float = 0.0
    brokerage: float = 0.0
    other_charges: float = 0.0
    realized_r: float = 0.0
    risk_budget: float = 0.0
    exceeds_risk_budget: bool = False
    risk_budget_note: str | None = None
    point_value: float = 1.0
    # Excursion metrics
    mfe_points: float = 0.0
    mfe_r: float = 0.0
    mae_points: float = 0.0
    mae_r: float = 0.0
    # Per-trade audit & multi-timeframe diagnostic trail
    diagnostics: dict[str, Any] | None = None


class SkippedTradeOut(BaseModel):
    trade_number: int
    symbol: str
    direction: Literal["LONG", "SHORT"]
    time: int = Field(description="Epoch seconds")
    signal_price: float
    stop_loss: float
    stop_distance: float
    risk_budget: float
    reason: str
    details: str
    session_date: date
    capital: float | None = None
    risk_pct: float | None = None
    lot_size: int | None = None
    point_value: float | None = None
    min_lot_risk: float | None = None
    margin_required: float | None = None
    affordable_quantity: int | None = None


class BacktestMetrics(BaseModel):
    model_config = ConfigDict(extra="ignore")
    initial_capital: float
    ending_capital: float
    gross_pnl: float
    total_costs: float
    net_pnl: float
    total_return_pct: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    scratch_trades: int = 0
    win_rate_pct: float
    profit_factor: float
    expectancy_per_trade: float
    avg_win: float
    avg_loss: float
    win_loss_ratio: float
    max_drawdown_amount: float
    max_drawdown_pct: float
    max_drawdown_duration_bars: int = 0
    largest_winning_trade: float = 0.0
    largest_losing_trade: float = 0.0
    max_consecutive_wins: int = 0
    max_consecutive_losses: int = 0
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    exposure_pct: float = 0.0
    break_even_win_rate_pct: float = 0.0
    expectancy_r: float = 0.0
    avg_win_r: float = 0.0
    avg_loss_r: float = 0.0
    long_trades_count: int = 0
    long_win_rate_pct: float = 0.0
    short_trades_count: int = 0
    short_win_rate_pct: float = 0.0
    # Diagnostic counts
    skipped_trades_count: int = 0
    false_breakouts_count: int = 0
    no_follow_through_count: int = 0
    hard_stop_exits_count: int = 0
    target_exits_count: int = 0
    avg_planned_rr: float = 0.0
    avg_realized_rr: float = 0.0
    avg_favorable_excursion_r: float = 0.0
    avg_adverse_excursion_r: float = 0.0
    raw_breakout_candidates_count: int = 0
    htf_setups_count: int = 0
    rejection_breakdown: dict[str, int] = Field(default_factory=dict)


class EquityPoint(BaseModel):
    model_config = ConfigDict(extra="allow")
    time: int | str = 0
    equity: float
    drawdown_pct: float = 0.0
    net_pnl: float = 0.0


class DailyPnl(BaseModel):
    model_config = ConfigDict(extra="ignore")
    date: date
    trades_count: int
    gross_pnl: float
    costs: float
    net_pnl: float
    accumulated_pnl: float


class BacktestRunOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    strategy_id: str
    strategy_name: str
    strategy_version: int
    instrument_key: str
    symbol: str
    timeframe: Interval
    start_date: date
    end_date: date
    initial_capital: float
    config: BacktestConfig
    metrics: BacktestMetrics
    equity_curve: list[EquityPoint]
    daily_pnl: list[DailyPnl]
    trades: list[TradeOut]
    skipped_trades: list[SkippedTradeOut] = Field(default_factory=list)
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    raw_breakout_candidates_count: int = 0
    htf_setups_count: int = 0
    rejection_breakdown: dict[str, int] = Field(default_factory=dict)
    setup_timeframe: str | None = None
    confirmation_timeframe: str | None = None
    created_at: datetime


class BacktestSummaryOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    strategy_id: str
    strategy_name: str
    strategy_version: int
    instrument_key: str
    symbol: str
    timeframe: Interval
    setup_timeframe: str | None = None
    confirmation_timeframe: str | None = None
    start_date: date
    end_date: date
    initial_capital: float
    target_rr: float | None = None
    sizing_type: str | None = None
    execution_model: str | None = None
    net_pnl: float
    total_return_pct: float
    win_rate_pct: float
    profit_factor: float
    max_drawdown_pct: float
    total_trades: int
    skipped_trades_count: int = 0
    created_at: datetime


class SensitivitySweepParam(BaseModel):
    parameter_name: str
    values: list[float | int | str]


class SensitivityRequest(BaseModel):
    strategy_id: str
    instrument_key: str
    timeframe: Interval
    start_date: date
    end_date: date
    sweep_param1: SensitivitySweepParam
    sweep_param2: SensitivitySweepParam | None = None
    config: BacktestConfig = Field(default_factory=BacktestConfig)


class SensitivityCell(BaseModel):
    param1_value: Any
    param2_value: Any | None = None
    net_pnl: float
    profit_factor: float
    win_rate_pct: float
    total_trades: int
    max_drawdown_pct: float


class SensitivityResult(BaseModel):
    param1_name: str
    param2_name: str | None = None
    matrix: list[SensitivityCell]


class WalkForwardRequest(BaseModel):
    strategy_id: str
    instrument_key: str
    timeframe: Interval
    train_start_date: date
    train_end_date: date
    test_start_date: date
    test_end_date: date
    config: BacktestConfig = Field(default_factory=BacktestConfig)


class WalkForwardResult(BaseModel):
    in_sample: BacktestRunOut
    out_of_sample: BacktestRunOut
    efficiency_ratio: float = Field(description="Out-of-sample annualized return / In-sample annualized return")
    overfitting_warning: bool
    warning_reason: str | None = None


class DataCoverageOut(BaseModel):
    instrument_key: str
    symbol: str
    interval: Interval
    earliest_candle_date: date | None = None
    latest_candle_date: date | None = None
    total_candles_cached: int = 0
    missing_session_dates: list[date] = Field(default_factory=list)
    has_meaningful_volume: bool


# ============================================================================
# Signal Event Contract
# ============================================================================

class SignalEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal_id: str
    strategy_id: str
    strategy_version: str
    instrument_key: str
    timeframe: str
    created_at: datetime
    direction: Literal["long", "short", "flat"]
    state: str
    entry_reference: float | None = None
    stop_reference: float | None = None
    target_references: list[float] = Field(default_factory=list)
    rule_checks: list[dict[str, str | bool | float | None]] = Field(default_factory=list)
    invalidation_reason: str | None = None
    source: Literal["tradingview_webhook", "python_engine"]
