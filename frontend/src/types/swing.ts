export interface StockInstrument {
  symbol: string;
  instrument_key: string;
  company_name: string;
  exchange: string;
  lot_size: number;
  tick_size: number;
  isin: string;
  sector: string;
  market_cap_tier: string;
}

export interface SwingUniverse {
  key: string;
  name: string;
  description: string;
  count: number;
  sample_symbols: string[];
}

export interface SwingWatchlist {
  id: string;
  name: string;
  description: string;
  symbols: string[];
  created_at: number;
  is_system: boolean;
}

export interface SwingStrategy {
  strategy_id: string;
  name: string;
  description: string;
  category: string;
  role?: string;
  default_target_rr: number;
  max_holding_bars: number;
}

export interface SwingSignal {
  signal_id: string;
  strategy_id: string;
  strategy_name: string;
  symbol: string;
  instrument_key: string;
  company_name?: string;
  sector?: string;
  signal_date: string;
  candle_time: number;
  action: string;
  entry_price: number;
  stop_loss: number;
  target_price: number;
  planned_rr: number;
  score: number;
  setup_name: string;
  reasons: string[];
  score_breakdown?: Record<string, number>;
  market_regime?: string;
  indicators_snapshot?: Record<string, any>;
}

export interface DisqualifiedStock {
  symbol: string;
  company_name?: string;
  close?: number;
  reason: string;
}

export interface ScanResult {
  scan_id: string;
  scan_time: number;
  universe: string;
  total_scanned: number;
  qualified_count: number;
  disqualified_count: number;
  market_regime: 'BULLISH' | 'NEUTRAL' | 'BEARISH';
  market_regime_details: {
    regime?: string;
    description?: string;
    nifty_close?: number;
    nifty_sma50?: number;
    nifty_sma200?: number;
    [key: string]: any;
  };
  signals: SwingSignal[];
  disqualified: DisqualifiedStock[];
  duration_ms: number;
}

export interface SwingTradeRecord {
  trade_id: string;
  symbol: string;
  instrument_key: string;
  strategy_id: string;
  entry_date: string;
  entry_time: number;
  entry_price: number;
  quantity: number;
  stop_loss: number;
  target_price: number;
  exit_date: string;
  exit_time: number;
  exit_price: number;
  exit_reason: string;
  holding_days: number;
  gross_pnl: number;
  net_pnl: number;
  return_pct: number;
  realized_r: number;
  costs: Record<string, number>;
}

export interface EquityCurvePoint {
  date: string;
  equity: number;
  cash: number;
  invested: number;
  open_positions: number;
  drawdown_pct: number;
}

export interface SwingBacktestResult {
  run_id: string;
  strategy_id: string;
  universe: string;
  symbol?: string;
  start_date: string;
  end_date: string;
  initial_capital: number;
  ending_capital: number;
  net_pnl: number;
  return_pct: number;
  win_rate: number;
  profit_factor: number;
  max_drawdown_pct: number;
  max_drawdown_inr: number;
  sharpe_ratio: number;
  expectancy_inr: number;
  expectancy_r: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  avg_win: number;
  avg_loss: number;
  avg_holding_days: number;
  total_costs: number;
  costs_breakdown: Record<string, number>;
  equity_curve: EquityCurvePoint[];
  trades: SwingTradeRecord[];
  stock_summaries?: Array<{
    symbol: string;
    total_trades: number;
    winning_trades: number;
    losing_trades: number;
    win_rate: number;
    net_pnl: number;
    return_pct: number;
    profit_factor: number;
    avg_holding_days: number;
  }>;
  target_profit_pct?: number;
  stop_loss_pct?: number;
  breakeven_win_rate?: number;
  multi_run?: boolean;
  matrix?: Array<{
    strategy_id: string;
    strategy_name: string;
    category?: string;
    symbol: string;
    total_trades: number;
    winning_trades: number;
    losing_trades: number;
    win_rate: number;
    net_pnl: number;
    gross_pnl: number;
    total_costs: number;
    return_pct: number;
    profit_factor: number;
    max_drawdown_pct: number;
    expectancy_inr: number;
    expectancy_r: number;
    run_id: string;
  }>;
  aggregate?: {
    total_runs: number;
    total_trades: number;
    overall_win_rate: number;
    total_net_pnl: number;
    total_costs: number;
    best_strategy?: string;
    best_net_pnl?: number;
  };
  runs?: SwingBacktestResult[];
  execution_time_ms: number;
}

export interface PaperOrder {
  order_id: string;
  symbol: string;
  instrument_key: string;
  action: 'BUY' | 'SELL';
  order_type: string;
  quantity: number;
  requested_price: number;
  filled_price?: number | null;
  stop_loss: number;
  target_price: number;
  status: 'PENDING' | 'FILLED' | 'CANCELLED' | 'REJECTED';
  strategy_id: string;
  created_at: number;
  filled_at?: number | null;
  notes: string;
}

export interface PaperPosition {
  position_id: string;
  symbol: string;
  instrument_key: string;
  strategy_id: string;
  sector?: string;
  quantity: number;
  entry_price: number;
  entry_time: number;
  entry_cost: number;
  current_price: number;
  stop_loss: number;
  target_price: number;
  highest_price: number;
  status: 'OPEN' | 'CLOSED';
  unrealized_pnl: number;
  unrealized_pnl_pct: number;
  days_held: number;
  holding_sessions?: number;
  max_holding_sessions?: number;
  entry_session_date?: string;
  current_session_date?: string;
}

export interface PaperJournalRecord {
  journal_id: string;
  position_id: string;
  symbol: string;
  instrument_key: string;
  strategy_id: string;
  sector?: string;
  quantity: number;
  entry_price: number;
  entry_time: number;
  exit_price: number;
  exit_time: number;
  exit_reason: string;
  gross_pnl: number;
  total_costs: number;
  net_pnl: number;
  return_pct: number;
  days_held: number;
  holding_sessions?: number;
  notes: string;
}

export interface PortfolioConfig {
  portfolio_name: string;
  initial_capital: number;
  target_stock_count: number;
  max_stock_count: number;
  max_holding_sessions: number;
  holding_period_mode: 'STRATEGY_DEFINED' | 'USER_DEFINED' | 'EARLIER_OF_BOTH';
  risk_per_trade_pct: number;
  max_single_stock_pct: number;
  max_sector_pct: number;
  max_aggregate_risk_pct: number;
  max_adv_participation_pct: number;
  max_stop_distance_pct: number;
  broker_name: string;
  auto_paper_execution: boolean;
  enabled_strategies: string[];
}

export interface SelectedAllocation {
  allocation_id: string;
  symbol: string;
  instrument_key: string;
  strategy_id: string;
  strategy_name: string;
  quantity: number;
  entry_price: number;
  stop_loss: number;
  target_price: number;
  planned_rr: number;
  capital_required: number;
  estimated_costs: number;
  risk_amount: number;
  sector: string;
  score: number;
  reasons: string[];
  supporting_strategies: string[];
}

export interface RejectedAllocation {
  symbol: string;
  strategy_id: string;
  score: number;
  binding_constraint: string;
  details: string;
}

export interface AllocationResult {
  target_stock_count: number;
  max_stock_count: number;
  allocated_count: number;
  rejected_count: number;
  total_capital_committed: number;
  remaining_unreserved_cash: number;
  aggregate_risk_committed: number;
  sector_exposures: Record<string, number>;
  summary_message: string;
  selected_allocations: SelectedAllocation[];
  rejected_allocations: RejectedAllocation[];
}

export interface PaperPortfolioSummary {
  initial_capital: number;
  cash: number;
  reserved_cash?: number;
  available_cash?: number;
  invested_value?: number;
  holdings_market_value?: number;
  total_equity: number;
  total_portfolio_equity?: number;
  unrealized_pnl: number;
  unrealized_pnl_pct: number;
  total_pnl?: number;
  realized_pnl?: number;
  total_return_pct?: number;
  open_positions_count: number;
  closed_trades_count: number;
  win_rate?: number;
  config?: PortfolioConfig;
  positions?: PaperPosition[];
  open_positions?: PaperPosition[];
  orders?: PaperOrder[];
  recent_orders?: PaperOrder[];
  journal?: PaperJournalRecord[];
}

export interface StockCandle {
  time: number;
  date?: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

export interface SwingIndicatorsResponse {
  instrument_key: string;
  candle_count: number;
  indicators: {
    ema20: (number | null)[];
    ema50: (number | null)[];
    sma50: (number | null)[];
    sma100: (number | null)[];
    sma200: (number | null)[];
    rsi14: (number | null)[];
    rsi2: (number | null)[];
    atr14: (number | null)[];
    vol_sma20: (number | null)[];
    bb_middle: (number | null)[];
    bb_upper: (number | null)[];
    bb_lower: (number | null)[];
    bb_bandwidth: (number | null)[];
    donchian_upper_20: (number | null)[];
    donchian_lower_20: (number | null)[];
    donchian_upper_55: (number | null)[];
    donchian_lower_55: (number | null)[];
    roc20: (number | null)[];
    roc63: (number | null)[];
    roc126: (number | null)[];
    rs63: (number | null)[];
    rs126: (number | null)[];
    [key: string]: any;
  };
}

