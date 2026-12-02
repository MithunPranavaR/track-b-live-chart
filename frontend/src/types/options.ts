export interface OptionUnderlying {
  underlying_key: string;
  symbol: string;
  name: string;
  segment: string;
  strike_step: number;
  default_lot_size: number;
}

export interface OptionCoverageSummary {
  underlying_key: string;
  total_contracts: number;
  active_contracts: number;
  expired_contracts: number;
  total_expiries: number;
  total_candles: number;
  earliest_candle: string | null;
  latest_candle: string | null;
  contracts_cached?: number;
  expiries_cached?: number;
  option_candles_stored?: number;
  runs_stored?: number;
}

export interface OptionUnderlyingsResponse {
  underlyings: OptionUnderlying[];
  upstox_token_configured: boolean;
  coverage_summary: OptionCoverageSummary;
}

export interface OptionExpiriesResponse {
  underlying_key: string;
  active_expiries: string[];
  expired_expiries: string[];
  all_expiries: string[];
  upstox_plus_required: boolean;
  upstox_plus_status_code: string | null;
  upstox_plus_message: string | null;
}

export interface OptionContract {
  instrument_key: string;
  exchange_token?: string | null;
  trading_symbol: string;
  name: string;
  segment: string;
  exchange: string;
  underlying_key: string;
  underlying_symbol: string;
  underlying_type: string;
  expiry_date: string;
  strike_price: number;
  instrument_type: 'CE' | 'PE';
  lot_size: number;
  minimum_lot: number;
  tick_size: number;
  freeze_quantity: number;
  weekly: boolean;
  is_expired: boolean;
  provider: string;
}

export interface OptionContractsResponse {
  underlying_key: string;
  source: string;
  count: number;
  contracts: OptionContract[];
  upstox_plus_required?: boolean;
  error_code?: string | null;
  message?: string | null;
}

export interface OptionLegQuote {
  instrument_key: string | null;
  ltp: number;
  volume: number;
  oi: number;
  close_price: number;
  bid_price: number;
  bid_qty: number;
  ask_price: number;
  ask_qty: number;
  prev_oi: number;
  iv: number;
  delta: number;
  gamma: number;
  theta: number;
  vega: number;
  pop: number;
}

export interface OptionChainRow {
  strike_price: number;
  expiry: string;
  underlying_key: string;
  underlying_spot_price: number;
  pcr: number;
  is_atm: boolean;
  call_options: OptionLegQuote;
  put_options: OptionLegQuote;
}

export interface OptionChainResponse {
  underlying_key: string;
  expiry_date: string;
  underlying_spot_price: number;
  atm_strike: number | null;
  pcr: number;
  greeks_source: 'LIVE_PROVIDER_GREEKS' | 'MODELLED_GREEKS' | 'GREEKS_UNAVAILABLE';
  count: number;
  rows: OptionChainRow[];
}

export interface OptionCandle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  oi: number;
}

export interface OptionHistoryResponse {
  instrument_key: string;
  interval: string;
  source: string;
  count: number;
  candles: OptionCandle[];
  error_code?: string | null;
  detail?: string | null;
}

export interface OptionBacktestConfig {
  underlying_key: string;
  strategy_id: string;
  strategy_parameters: Record<string, any>;
  signal_timeframe: '1m' | '3m' | '5m' | '15m' | '30m' | '1d';
  option_timeframe: '1m' | '3m' | '5m' | '15m' | '30m' | '1d';
  start_date: string;
  end_date: string;
  expiry_mode: 'NEAREST_WEEKLY' | 'NEXT_WEEKLY' | 'MONTHLY' | 'SPECIFIC_EXPIRY';
  specific_expiry_date?: string | null;
  min_dte: number;
  max_dte: number;
  roll_Next_expiry_within_hours: number;
  direction_mapping: 'STANDARD_LONG_CE_SHORT_PE' | 'INVERSE_LONG_PE_SHORT_CE' | 'CE_ONLY' | 'PE_ONLY';
  strike_selection_mode: 'ATM' | 'ITM_1' | 'ITM_2' | 'OTM_1' | 'OTM_2' | 'STRIKE_OFFSET' | 'TARGET_PREMIUM';
  strike_offset_steps: number;
  target_premium: number;
  min_entry_premium: number;
  max_entry_premium: number;
  min_option_volume: number;
  sizing_mode: 'FIXED_LOTS' | 'RISK_BASED_LOTS' | 'PREMIUM_BUDGET_CAP';
  fixed_lots: number;
  initial_capital: number;
  risk_per_trade_pct: number;
  max_capital_per_trade_pct: number;
  max_daily_loss_inr: number;
  max_trades_per_day: number;
  entry_start_time: string;
  entry_end_time: string;
  intraday_squareoff_time: string;
  stop_loss_mode: 'PERCENT_BELOW_ENTRY' | 'POINTS_BELOW_ENTRY' | 'UNDERLYING_INVALIDATION';
  stop_loss_value: number;
  target_mode: 'PERCENT_ABOVE_ENTRY' | 'POINTS_ABOVE_ENTRY' | 'RISK_REWARD_MULTIPLE';
  target_value: number;
  trailing_stop_pct: number;
  breakeven_trigger_pct: number;
  max_holding_bars: number;
  max_trade_loss_inr: number;
  exit_on_opposite_signal: boolean;
  force_exit_minutes_before_expiry: number;
  slippage_mode: 'TICKS' | 'PERCENT' | 'POINTS';
  slippage_value: number;
  flat_brokerage_per_order: number;
  use_historical_Options_tax_schedule: boolean;
  persist_run: boolean;
}

export interface OptionTradeGreeks {
  iv: number | null;
  delta: number | null;
  gamma: number | null;
  theta: number | null;
  vega: number | null;
  rho?: number | null;
  source: 'LIVE_PROVIDER_GREEKS' | 'MODELLED_GREEKS' | 'GREEKS_UNAVAILABLE';
}

export interface OptionTradeCostBreakdown {
  entry_turnover: number;
  exit_turnover: number;
  total_turnover: number;
  brokerage: number;
  stt: number;
  exchange_charges: number;
  ipft: number;
  sebi_fees: number;
  stamp_duty: number;
  gst: number;
  slippage_cost: number;
  total_statutory_and_brokerage: number;
  total_costs: number;
}

export interface OptionBacktestTrade {
  id: string;
  trade_number: number;
  instrument_key: string;
  trading_symbol: string;
  underlying_symbol: string;
  option_type: 'CE' | 'PE';
  strike_price: number;
  expiry_date: string;
  direction_signal: 'LONG' | 'SHORT';
  signal_time: number;
  signal_spot_price: number;
  entry_time: number;
  exit_time: number;
  entry_premium: number;
  exit_premium: number;
  stop_premium: number;
  target_premium: number;
  lot_size: number;
  lots: number;
  quantity: number;
  gross_pnl: number;
  slippage_cost: number;
  brokerage: number;
  stt: number;
  exchange_charges: number;
  gst: number;
  sebi_fees: number;
  stamp_duty: number;
  ipft: number;
  total_costs: number;
  net_pnl: number;
  return_pct: number;
  exit_reason: string;
  holding_bars: number;
  dte_at_entry: number;
  dte_at_exit: number;
  mfe_premium: number;
  mae_premium: number;
  entry_greeks: OptionTradeGreeks;
  exit_greeks: OptionTradeGreeks;
  cost_breakdown?: OptionTradeCostBreakdown;
  selection_audit?: Record<string, any>;
}

export interface OptionPeriodBreakdown {
  period: string;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate_pct: number;
  gross_profit: number;
  gross_loss: number;
  total_costs: number;
  net_pnl: number;
  growth_pct: number;
}

export interface OptionBacktestMetrics {
  initial_capital: number;
  ending_capital: number;
  gross_pnl: number;
  total_costs: number;
  net_pnl: number;
  total_return_pct: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate_pct: number;
  gross_profit: number;
  gross_loss: number;
  profit_factor: number;
  expectancy_per_trade: number;
  avg_win: number;
  avg_loss: number;
  max_drawdown_inr: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  sortino_ratio: number;
  calmar_ratio: number;
  ce_trades: number;
  ce_win_rate_pct: number;
  ce_net_pnl: number;
  pe_trades: number;
  pe_win_rate_pct: number;
  pe_net_pnl: number;
  avg_entry_premium: number;
  avg_exit_premium: number;
  avg_holding_bars: number;
  avg_dte_at_entry: number;
  ambiguous_intrabar_count: number;
  skipped_signal_count: number;
  cost_totals: {
    brokerage: number;
    stt: number;
    exchange_charges: number;
    ipft: number;
    sebi_fees: number;
    stamp_duty: number;
    gst: number;
    slippage_cost: number;
    total_costs: number;
  };
  exit_reason_counts: Record<string, number>;
  annual_breakdown: OptionPeriodBreakdown[];
  monthly_breakdown: OptionPeriodBreakdown[];
}

export interface OptionDataQualityReport {
  underlying_candle_count: number;
  underlying_date_range: string;
  contracts_resolved_count: number;
  option_candles_loaded_count: number;
  missing_contract_signals: number;
  missing_option_candle_signals: number;
  illiquid_Filter_rejections: number;
  insufficient_capital_rejections: number;
  ambiguous_intrabar_episodes: number;
  upstox_plus_required: boolean;
  upstox_plus_message?: string | null;
  greeks_disclosure: string;
  spread_disclosure: string;
}

export interface OptionBacktestRun {
  id: string;
  underlying_key: string;
  underlying_symbol: string;
  strategy_id: string;
  strategy_name: string;
  strategy_version: number;
  signal_timeframe: string;
  option_timeframe: string;
  start_date: string;
  end_date: string;
  initial_capital: number;
  ending_capital: number;
  execution_model: string;
  cost_model_version: string;
  config_hash: string;
  data_hash: string;
  status: string;
  config: OptionBacktestConfig;
  metrics: OptionBacktestMetrics;
  data_quality: OptionDataQualityReport;
  equity_curve: { time: number; equity: number; drawdown_pct: number; trade_number: number }[];
  trades: OptionBacktestTrade[];
  skipped_signals: {
    signal_time: number;
    direction: string;
    spot_price: number;
    reason: string;
    detail: string;
  }[];
  gross_pnl?: number;
  total_costs?: number;
  net_pnl?: number;
  total_return_pct?: number;
  total_trades?: number;
  winning_trades?: number;
  losing_trades?: number;
  win_rate_pct?: number;
  profit_factor?: number;
  max_drawdown_pct?: number;
  expectancy_per_trade?: number;
  underlying_candles?: OptionCandle[];
  option_candles_by_key?: Record<string, OptionCandle[]>;
  created_at?: string;
}

export interface OptionDataJob {
  id: string;
  job_type: string;
  underlying_key: string;
  expiry_date: string | null;
  interval: string | null;
  requested_range: string | null;
  retrieved_range: string | null;
  contract_count: number;
  candle_count: number;
  api_calls: number;
  status: string;
  error_code: string | null;
  error_detail: string | null;
  data_quality: Record<string, any>;
  created_at: string;
}
