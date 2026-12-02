export type Interval = '1m' | '3m' | '5m' | '15m' | '30m' | '1h' | '1d' | '1w' | '1M' | string;
export type MarketMode = 'demo' | 'upstox';
export type HistorySource =
  | 'synthetic_fixture'
  | 'upstox_intraday'
  | 'upstox_historical'
  | 'cache_aggregated'
  | 'database_cache'
  | 'memory_cache';

export interface Instrument {
  instrument_key: string;
  symbol: string;
  name: string;
  exchange: string;
  segment: string;
  demo_only: boolean;
  has_meaningful_volume: boolean;
  volume_label?: string | null;
}

export interface Candle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
}

export interface HistoryResponse {
  instrument: Instrument;
  interval: Interval;
  session_date: string;
  timezone: 'Asia/Kolkata';
  source: HistorySource;
  demo_only: boolean;
  volume_semantics: string;
  candle_count: number;
  candles: Candle[];
  message?: string | null;
  previous_close?: number | null;
  first_session_previous_close?: number | null;
}

export interface Level {
  id: string;
  label: string;
  price: number;
  status: 'illustrative' | 'building' | 'complete';
  basis: string;
}

export interface LevelsResponse {
  instrument_key: string;
  session_date: string;
  timezone: 'Asia/Kolkata';
  source: 'synthetic_fixture' | 'calculated' | 'not_available';
  demo_only: boolean;
  opening_range_state: 'building' | 'complete' | 'not_ready';
  levels: Level[];
  message?: string | null;
}

export interface HealthResponse {
  status: 'ok';
  mode: MarketMode;
  database: 'connected' | 'unavailable';
  provider_configured: boolean;
  note: string;
}

// ============================================================================
// Strategy Lab Types
// ============================================================================

export interface StrategyVersion {
  id: string;
  strategy_id: string;
  version_number: number;
  parameters: Record<string, any>;
  created_at: string;
}

export interface Strategy {
  id: string;
  name: string;
  description: string;
  strategy_type: string;
  family?: string;
  instrument_key: string;
  timeframe: Interval;
  direction: 'both' | 'long_only' | 'short_only';
  parameters: {
    orb_window_minutes?: number;
    pdh_pdl_filter?: boolean;
    pdh_pdl_buffer_pct?: number;
    risk_reward_ratio?: number;
    breakout_buffer_points?: number;
    stop_loss_type?: 'or_opposite' | 'or_midpoint' | 'breakout_candle' | 'fixed_points' | 'atr';
    stop_loss_points?: number;
    entry_confirmation?: 'candle_close' | 'intrabar';
    permitted_entry_start?: string;
    permitted_entry_end?: string;
    intraday_squareoff_time?: string;
    max_trades_per_day?: number;
    max_daily_loss?: number;
    range_filter_enabled?: boolean;
    fast_ema?: number;
    slow_ema?: number;
    // Adaptive Stop-Loss & Target
    stop_loss_mode?: 'structure' | 'atr' | 'hybrid' | 'or_opposite' | 'or_midpoint' | 'breakout_candle' | 'fixed_points';
    max_stop_distance_points?: number;
    min_stop_distance_points?: number;
    max_stop_atr_mult?: number;
    atr_period?: number;
    atr_multiplier?: number;
    structural_stop_buffer?: number;
    // Entry Mode & Filters
    entry_mode?: 'breakout_confirmation' | 'breakout_retest';
    retest_tolerance_points?: number;
    retest_window_bars?: number;
    max_entry_extension_points?: number;
    max_entry_extension_atr_mult?: number;
    check_opposing_pdh_pdl_room?: boolean;
    [key: string]: any;
  };
  version: number;
  created_at: string;
  updated_at: string;
  versions: StrategyVersion[];
}

export interface StrategyCreateInput {
  name: string;
  description?: string;
  strategy_type?: string;
  instrument_key?: string;
  timeframe?: Interval;
  direction?: 'both' | 'long_only' | 'short_only';
  parameters?: Record<string, any>;
}

// ============================================================================
// Backtesting Types
// ============================================================================

export interface CostModel {
  brokerage_per_order: number;
  stt_pct: number;
  exchange_turnover_pct: number;
  gst_pct: number;
  sebi_charges_pct: number;
  stamp_duty_pct: number;
}

export interface BacktestConfig {
  initial_capital: number;
  sizing_type: 'fixed_qty' | 'capital_pct' | 'risk_pct';
  sizing_value: number;
  lot_size: number;
  slippage_points: number;
  cost_model: CostModel;
  intraday_squareoff: boolean;
  collision_policy: 'conservative_stop_first' | 'bar_trend';
  // Strict risk & execution controls
  skip_if_exceeds_risk_budget?: boolean;
  capital_base?: 'initial_capital' | 'current_equity';
  execution_model?: 'synthetic_index' | 'nifty_futures';
  point_value?: number;
  max_consecutive_losses?: number;
  max_holding_bars?: number;
  enable_failed_breakout_exit?: boolean;
  failed_breakout_confirmation_bars?: number;
  enable_no_follow_through_exit?: boolean;
  no_follow_through_bars?: number;
  no_follow_through_min_r?: number;
  enable_breakeven_stop?: boolean;
  breakeven_trigger_r?: number;
  continuation_mode?: 'none' | 'hold_protects_consolidation' | 'mfe_only' | 'structural_hold';
  continuation_window_bars?: number;
  continuation_min_mfe_r?: number;
  max_trade_loss_amount?: number;
}

export interface BacktestRunRequest {
  strategy_id: string;
  strategy_version?: number;
  instrument_key: string;
  timeframe: Interval;
  start_date: string;
  end_date: string;
  config: BacktestConfig;
  parameters_override?: Record<string, any>;
}

export interface BatchBacktestRequest {
  strategy_ids: string[];
  instrument_key?: string;
  timeframe?: Interval;
  start_date: string;
  end_date: string;
  config?: BacktestConfig;
  parameters_override?: Record<string, any>;
}

export interface SkippedTrade {
  trade_number: number;
  symbol: string;
  direction: 'LONG' | 'SHORT';
  time: number;
  signal_price: number;
  stop_loss: number;
  stop_distance: number;
  risk_budget: number;
  reason: string;
  details: string;
  session_date: string;
  capital?: number;
  risk_pct?: number;
  lot_size?: number;
  point_value?: number;
  min_lot_risk?: number;
  margin_required?: number;
  affordable_quantity?: number;
}

export interface Trade {
  trade_id?: string;
  trade_number: number;
  symbol: string;
  instrument_key?: string;
  direction: 'LONG' | 'SHORT';
  entry_time: number;
  exit_time: number;
  entry_date?: string;
  exit_date?: string;
  signal_price?: number;
  entry_price: number;
  exit_price: number;
  quantity: number;
  stop_loss: number;
  target: number;
  gross_pnl: number;
  brokerage_and_costs: number;
  net_pnl: number;
  return_pct: number;
  exit_reason: 'TARGET' | 'STOP_LOSS' | 'MAX_LOSS_STOP' | 'FAILED_BREAKOUT' | 'NO_FOLLOW_THROUGH' | 'TIME_STOP' | 'END_OF_DAY' | 'MAX_DAILY_LOSS' | 'SIGNAL_REVERSAL' | 'TRAILING_STOP' | 'BREAKEVEN' | string;
  holding_duration_bars: number;
  session_date: string;
  // Transparency fields
  planned_risk_points?: number;
  planned_reward_points?: number;
  planned_risk_amount?: number;
  planned_reward_amount?: number;
  planned_rr?: number;
  slippage_impact?: number;
  brokerage?: number;
  other_charges?: number;
  realized_r?: number;
  risk_budget?: number;
  exceeds_risk_budget?: boolean;
  risk_budget_note?: string | null;
  // Excursion metrics
  mfe_points?: number;
  mfe_r?: number;
  mae_points?: number;
  mae_r?: number;
  diagnostics?: Record<string, any> | null;
}

export interface BacktestMetrics {
  initial_capital: number;
  ending_capital: number;
  gross_pnl: number;
  total_costs: number;
  net_pnl: number;
  total_return_pct: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  scratch_trades: number;
  win_rate_pct: number;
  profit_factor: number;
  expectancy_per_trade: number;
  avg_win: number;
  avg_loss: number;
  win_loss_ratio: number;
  max_drawdown_amount: number;
  max_drawdown_pct: number;
  max_drawdown_duration_bars: number;
  largest_winning_trade: number;
  largest_losing_trade: number;
  max_consecutive_wins: number;
  max_consecutive_losses: number;
  sharpe_ratio: number;
  sortino_ratio: number;
  exposure_pct: number;
  break_even_win_rate_pct?: number;
  expectancy_r?: number;
  avg_win_r?: number;
  avg_loss_r?: number;
  long_trades_count?: number;
  long_win_rate_pct?: number;
  short_trades_count?: number;
  short_win_rate_pct?: number;
  // Diagnostic metrics
  skipped_trades_count?: number;
  false_breakouts_count?: number;
  no_follow_through_count?: number;
  hard_stop_exits_count?: number;
  target_exits_count?: number;
  avg_planned_rr?: number;
  avg_realized_rr?: number;
  avg_favorable_excursion_r?: number;
  avg_adverse_excursion_r?: number;
  raw_breakout_candidates_count?: number;
  htf_setups_count?: number;
  rejection_breakdown?: Record<string, number>;
}


export interface EquityPoint {
  time: number;
  equity: number;
  drawdown_pct: number;
  net_pnl: number;
}

export interface DailyPnl {
  date: string;
  trades_count: number;
  gross_pnl: number;
  costs: number;
  net_pnl: number;
  accumulated_pnl: number;
}

export interface BacktestRun {
  id: string;
  strategy_id: string;
  strategy_name: string;
  strategy_version: number;
  instrument_key: string;
  symbol: string;
  timeframe: Interval;
  start_date: string;
  end_date: string;
  initial_capital: number;
  config: BacktestConfig;
  metrics: BacktestMetrics;
  equity_curve: EquityPoint[];
  daily_pnl: DailyPnl[];
  trades: Trade[];
  skipped_trades?: SkippedTrade[];
  config_snapshot?: Record<string, any>;
  raw_breakout_candidates_count?: number;
  htf_setups_count?: number;
  rejection_breakdown?: Record<string, number>;
  setup_timeframe?: string | null;
  confirmation_timeframe?: string | null;
  created_at: string;
}

export interface BacktestSummary {
  id: string;
  strategy_id: string;
  strategy_name: string;
  strategy_version: number;
  instrument_key: string;
  symbol: string;
  timeframe: Interval;
  setup_timeframe?: string | null;
  confirmation_timeframe?: string | null;
  start_date: string;
  end_date: string;
  initial_capital: number;
  target_rr?: number | null;
  sizing_type?: string | null;
  execution_model?: string | null;
  net_pnl: number;
  total_return_pct: number;
  win_rate_pct: number;
  profit_factor: number;
  max_drawdown_pct: number;
  total_trades: number;
  skipped_trades_count?: number;
  created_at: string;
}

export interface SensitivityCell {
  param1_value: any;
  param2_value?: any;
  net_pnl: number;
  profit_factor: number;
  win_rate_pct: number;
  total_trades: number;
  max_drawdown_pct: number;
}

export interface SensitivityResult {
  param1_name: string;
  param2_name?: string;
  matrix: SensitivityCell[];
}

export interface WalkForwardResult {
  in_sample: BacktestRun;
  out_of_sample: BacktestRun;
  efficiency_ratio: number;
  overfitting_warning: boolean;
  warning_reason?: string | null;
}

export interface DataCoverage {
  instrument_key: string;
  symbol: string;
  interval: Interval;
  earliest_candle_date?: string | null;
  latest_candle_date?: string | null;
  total_candles_cached: number;
  missing_session_dates: string[];
  has_meaningful_volume: boolean;
}

// Future integration contract placeholder
export interface SignalEvent {
  signal_id: string;
  strategy_id: string;
  strategy_version: string;
  instrument_key: string;
  timeframe: Interval;
  created_at: string;
  direction: 'long' | 'short' | 'flat';
  state: string;
  entry_reference?: number | null;
  stop_reference?: number | null;
  target_references: number[];
  rule_checks: Array<Record<string, string | boolean | number | null>>;
  invalidation_reason?: string | null;
  source: 'tradingview_webhook' | 'python_engine';
}

export type FeedStatus = 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | 'live' | 'stale' | 'market_closed' | 'auth_failed' | 'error';

export interface ProviderCandle extends Candle {
  interval: string;
}

export interface ConnectionStatusEvent {
  type: 'connection_status';
  status: FeedStatus;
  message?: string;
  instrument_key?: string;
  interval?: Interval;
  retry_in_seconds?: number;
  attempt?: number;
}

export interface HistoryReconciliationEvent {
  type: 'history_reconciliation';
  status: 'complete' | 'deferred' | 'empty' | 'error';
  instrument_key: string;
  interval: Interval;
  session_date: string;
  source?: string;
  request_started_ms?: number;
  completed_at_ms?: number;
  candles: Candle[];
  message: string;
}

export interface MarketStatusEvent {
  type: 'market_status';
  current_ts_ms: number | null;
  segment_status: Record<string, string>;
}

export interface MarketUpdateEvent {
  type: 'market_update';
  instrument_key: string;
  feed_type: 'initial_feed' | 'live_feed' | 'unknown';
  current_ts_ms: number | null;
  ltp: number | null;
  close_price: number | null;
  last_trade_time_ms: number | null;
  provider_candles: ProviderCandle[];
}

export type MarketFeedEvent = ConnectionStatusEvent | HistoryReconciliationEvent | MarketStatusEvent | MarketUpdateEvent;
