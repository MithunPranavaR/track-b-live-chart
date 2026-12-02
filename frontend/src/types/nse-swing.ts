export interface NseSwingIndexSnapshotRow {
  index_code: string;
  display_name: string;
  index_kind: 'BROAD_MARKET' | 'SECTOR';
  provider_instrument_key: string | null;
  has_active_snapshot: boolean;
  snapshot_id: string | null;
  as_of_date: string | null;
  observed_at: string | null;
  source_name: string | null;
  checksum: string | null;
  constituent_count: number;
  status: string;
}

export interface NseSwingSessionFreshness {
  latest_expected_trading_session: string;
  latest_available_complete_data_session: string | null;
  latest_completed_scan_session: string | null;
  data_is_current: boolean;
  scan_is_current: boolean;
  is_current: boolean;
  freshness_status: 'CURRENT' | 'DATA_READY_SCAN_PENDING' | 'BEHIND_EXPECTED_SESSION' | 'EMPTY';
  evaluated_at_ist: string;
}

export interface NseSwingHistoryCompleteness {
  deduplicated_universe_count: number;
  stocks_ge_200_sessions: number;
  stocks_ge_253_sessions?: number;
  stocks_ge_300_sessions?: number;
  stocks_insufficient_history: number;
  stocks_missing_history: number;
  stocks_with_delivery_data: number;
  delivery_coverage_pct: number;
  indices_with_history: number;
  indices_configured: number;
  latest_stock_bar_date: string | null;
  latest_index_bar_date: string | null;
  latest_delivery_date: string | null;
  session_freshness?: NseSwingSessionFreshness;
}

export interface NseSwingUniverseSummary {
  configured_index_count: number;
  active_snapshots_count: number;
  raw_membership_rows: number;
  deduplicated_unique_count: number;
  resolved_provider_count: number;
  unresolved_count: number;
  unsupported_asset_class_count?: number;
  multi_index_overlap_count: number;
  indices: NseSwingIndexSnapshotRow[];
  history_completeness: NseSwingHistoryCompleteness;
  session_freshness?: NseSwingSessionFreshness;
}

export interface NseSwingIngestionHealth {
  database_connected: boolean;
  database_required: boolean;
  ingestion_enabled: boolean;
  provider_credentials_configured: boolean;
  provider_rate_limiter: {
    total_requests: number;
    total_429_count: number;
    cooldown_remaining_s: number;
    auth_broken: boolean;
    circuit_open: boolean;
    ceilings: { per_second: number; per_minute: number; per_30_min: number };
  };
  calendar_version: string;
  latest_completed_trading_day: string;
  history_completeness: NseSwingHistoryCompleteness;
  open_critical_quality_events: number;
  latest_run: {
    run_id: string;
    run_type: string;
    status: string;
    target_trade_date: string;
    completed_count: number;
    expected_count: number;
    failed_count: number;
  } | null;
  as_of_utc: string;
}

export interface NseSwingIngestionRunItem {
  run_id: string;
  idempotency_key: string;
  run_type: string;
  target_trade_date: string;
  status: string;
  dry_run: boolean;
  expected_count: number;
  completed_count: number;
  failed_count: number;
  unresolved_count: number;
  started_at: string;
  finished_at: string | null;
  error_summary: string | null;
}

export interface NseSwingDataQualityEvent {
  id: string;
  run_id: string | null;
  dataset: string;
  symbol: string | null;
  trade_date: string | null;
  severity: string;
  quality_code: string;
  message: string;
  source_name: string | null;
  resolved: boolean;
  lifecycle_status?: 'ACTIVE' | 'RESOLVED' | 'SUPERSEDED' | 'QUARANTINED' | 'BLOCKING' | string;
  diagnostic_category?: string | null;
  resolution_note?: string | null;
  resolved_at?: string | null;
  superseded_by_run_id?: string | null;
  created_at: string;
}

export interface NseSwingIndexMarketRow {
  index_code: string;
  display_name: string;
  index_kind: string;
  available: boolean;
  as_of_date?: string;
  close: number | null;
  returns: { '1d': number | null; '3d': number | null; '5d': number | null; '10d': number | null };
  above_ema20: boolean;
  above_ema50: boolean;
  ema20_rising: boolean;
  member_count: number;
  valid_member_count: number;
  members_above_ema20_count: number;
  members_above_ema20_pct: number;
  advances: number;
  declines: number;
  new_20d_highs: number;
  new_52w_highs: number;
  rs_vs_nifty_5d: number | null;
  participation_quality: string;
  leadership_rank: number;
}

export interface NseSwingScanSummary {
  run_id: string;
  trade_date: string;
  strategy_id: string;
  strategy_version: string;
  config_hash: string;
  data_mode: string;
  status: 'QUEUED' | 'RUNNING' | 'COMPLETE' | 'PARTIAL' | 'PENDING_DATA' | 'FAILED';
  started_at: string;
  completed_at: string | null;
  expected_instruments: number;
  processed_instruments: number;
  failed_instruments: number;
  completion_pct: number;
  market_regime: string | null;
  market_score: number;
  market_report: {
    regime?: string;
    permitted_behavior?: string;
    risk_off_block_active?: boolean;
    india_vix_used?: boolean;
    atr_used?: boolean;
    market_score?: number;
    market_score_breakdown?: Record<string, { earned: number; max: number }>;
    selected_universe_breadth?: {
      scope_disclaimer: string;
      valid_constituents: number;
      advances: number;
      declines: number;
      unchanged: number;
      advance_decline_ratio: number;
      pct_above_ema20: number;
      pct_above_ema50: number;
      new_20d_highs: number;
      new_20d_lows: number;
      new_52w_highs: number;
      new_52w_lows: number;
      equal_weight_1d_return: number | null;
      equal_weight_5d_return: number | null;
    };
    indices?: NseSwingIndexMarketRow[];
    sector_leadership?: Array<{
      benchmark_id: string;
      display_name: string;
      benchmark_type: string;
      return_5d: number | null;
      rs_vs_nifty_5d: number | null;
      peers_above_ema20_pct: number;
      peer_count: number;
    }>;
  };
  source_health: Record<string, any>;
  state_counts: Record<string, number>;
}

export interface NseSwingRuleItem {
  rule_id: string;
  category: string;
  severity: string;
  passed?: boolean;
  observed_value: string | null;
  threshold_value: string | null;
  unit: string | null;
  message: string;
  source_refs?: string[];
  reconsider_when: string;
}

export interface NseSwingLedgerRow {
  instrument_id: string;
  rank: number | null;
  symbol: string;
  company_name: string;
  index_memberships: string[];
  industry: string | null;
  primary_benchmark_id: string | null;
  benchmark_type: string;
  last_close: number | null;
  return_1d_pct: number | null;
  return_5d_pct: number | null;
  rs_vs_nifty_5d_pct: number | null;
  rs_vs_benchmark_5d_pct: number | null;
  volume_ratio_20d: number | null;
  delivery_ratio_20d: number | null;
  breakout_type: string | null;
  score: number;
  score_band: string;
  state: string;
  data_coverage_pct: number;
  essential_data_complete: boolean;
  decision_summary: string;
  score_breakdown: {
    total_score: number;
    max_score: number;
    heuristic_disclaimer?: string;
    categories: Record<string, { earned: number; max: number; proxy_capped?: boolean; redistribution_note?: string | null; subfeatures?: Record<string, any> }>;
  };
  failed_rules: NseSwingRuleItem[];
}

export interface NseSwingTradePlan {
  plan_id: string;
  run_id: string;
  symbol: string;
  plan_state: string;
  breakout_type: string;
  breakout_level: number;
  entry_trigger: number;
  planned_entry: number;
  stop_price: number;
  stop_source: string;
  stop_distance_pct: number;
  target_1: number;
  target_2: number;
  next_overhead_ref: number | null;
  planned_qty: number;
  reference_capital: number;
  risk_budget: number;
  estimated_costs: number;
  gross_r: number;
  realistic_r: number;
  capital_used: number;
  cash_remaining: number;
  max_hold_date: string;
  expires_at: string;
  invalidation_conditions: string[];
}

export interface NseSwingStockDetailResponse {
  run_id: string;
  trade_date?: string;
  market_regime?: string | null;
  symbol: string;
  instrument_id: string;
  isin?: string | null;
  series?: string | null;
  security_type?: string | null;
  state: string;
  score: number;
  rank: number | null;
  score_breakdown: NseSwingLedgerRow['score_breakdown'];
  insight_report: Record<string, any>;
  rules: NseSwingRuleItem[];
  trade_plan: NseSwingTradePlan | null;
  daily_candles: Array<{ time: string; open: number; high: number; low: number; close: number; volume: number }>;
}

export interface NseSwingPaperTrade {
  paper_trade_id: string;
  plan_id: string | null;
  instrument_id: string;
  symbol: string;
  entry_time: string;
  entry_date: string;
  entry_price: number;
  qty: number;
  stop_price: number;
  breakout_level: number;
  target_1: number;
  target_2: number;
  max_hold_date: string;
  risk_budget: number;
  exit_time: string | null;
  exit_price: number | null;
  exit_reason: string | null;
  gross_pnl: number;
  net_pnl: number;
  slippage: number;
  fees: Record<string, number>;
  holding_sessions: number;
  status: 'OPEN' | 'CLOSED';
}

export interface NseSwingBacktestReport {
  backtest_id?: string;
  strategy_id: string;
  strategy_version: string;
  config_hash: string;
  data_source_label: string;
  start_date: string;
  end_date: string;
  sessions_simulated: number;
  initial_capital: number;
  ending_capital: number;
  total_return_pct: number;
  total_signals: number;
  total_trades: number;
  signal_to_entry_conversion_pct: number;
  avg_candidates_per_day: number;
  exposure_days: number;
  exposure_pct: number;
  win_rate_pct: number;
  avg_win_inr: number;
  avg_loss_inr: number;
  avg_win_r: number;
  avg_loss_r: number;
  expectancy_inr: number;
  expectancy_r: number;
  profit_factor: number;
  median_holding_sessions: number;
  mean_holding_sessions: number;
  max_drawdown_inr: number;
  max_drawdown_pct: number;
  max_recovery_sessions: number;
  avg_mfe_r: number;
  avg_mae_r: number;
  gross_pnl: number;
  total_costs: number;
  net_pnl: number;
  slippage_distribution: { total_slippage_inr: number; median_slippage_inr: number; max_slippage_inr: number };
  walk_forward_split: {
    split_date: string;
    in_sample: { trades: number; win_rate_pct: number; net_pnl: number; expectancy_r: number };
    out_of_sample: { trades: number; win_rate_pct: number; net_pnl: number; expectancy_r: number };
  };
  breakdowns: Record<string, Record<string, { trades: number; win_rate_pct: number; net_pnl: number; avg_r: number }>>;
  sample_size_warning: string;
  experimental_modules_status: { gap_fill_enabled: boolean; mean_reversion_enabled: boolean; note: string };
  equity_curve: Array<{ trade_date: string; equity: number; drawdown_pct: number }>;
  trades: Array<Record<string, any>>;
}

export interface FiveSessionActivityRow {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  abs_change: number | null;
  pct_change: number | null;
  volume: number;
  prior_20d_avg_volume: number | null;
  relative_volume: number | null;
  turnover_inr: number;
  deliverable_quantity: number | null;
  delivery_pct: number | null;
  own_20d_delivery_median_pct: number | null;
  delivery_expansion_ratio: number | null;
  delivery_status: 'AVAILABLE' | 'NOT_EVALUABLE';
  interpretation: string;
}

export interface TwelveMethodEntry {
  method_id: string;
  method_name: string;
  category: string;
  policy_status: 'ACTIVE' | 'CONTEXT_ONLY' | 'DISABLED_BY_POLICY';
  engine_role: string;
  evaluation_status: string;
  signal_direction: string;
  key_metrics: Record<string, any>;
  thresholds_checked: Record<string, any>;
  score_contribution: number;
  passed_conditions: string[];
  failed_conditions: string[];
  plain_english_summary: string;
  five_session_relevance: string;
  data_lineage: string;
}

export interface RejectionFunnelResponse {
  run_id: string;
  trade_date: string;
  universe_total_stocks: number;
  unique_excluded_stocks: number;
  total_failed_rule_evaluations: number;
  state_counts: Record<string, number>;
  failure_buckets: Array<{
    bucket_id: string;
    label: string;
    rule_ids: string[];
    unique_failing_stocks: number;
    total_rule_failures: number;
    passing_stocks: number;
    pass_rate_pct: number;
    fail_rate_pct: number;
    sample_symbols: Array<{
      symbol: string;
      state: string;
      score: number;
      rule_id: string;
      observed_value: string | null;
      threshold_value: string | null;
    }>;
  }>;
  waterfall_stages: Array<{
    stage: number;
    stage_name: string;
    criteria: string;
    gate_rule_ids: string[];
    entering_count: number;
    passing_count: number;
    dropped_count: number;
    stage_pass_rate_pct: number;
    cumulative_pass_rate_pct: number;
    sample_dropped_symbols: string[];
  }>;
  pairwise_intersections: Array<{
    rule_a: string;
    rule_b: string;
    co_occurring_stocks: number;
    pct_of_universe: number;
  }>;
  near_miss_diagnostics: Array<{
    symbol: string;
    company_name: string;
    state: string;
    ranking_score: number;
    technical_failed_count: number;
    hard_eligibility_passed: boolean;
    technical_setup_passed: boolean;
    risk_execution_passed: boolean;
    corporate_clearance_passed: boolean;
    failed_rules: Array<{
      rule_id: string;
      severity: string;
      observed_value: string | null;
      threshold_value: string | null;
      message: string;
    }>;
  }>;
}

export interface SensitivityAuditResponse {
  run_id: string;
  trade_date: string;
  mode: string;
  holdout_status: string;
  production_config_hash: string;
  warning: string;
  universe_total_stocks: number;
  scenarios: Array<{
    scenario_id: string;
    title: string;
    counterfactual_change: string;
    baseline_pass_count: number;
    counterfactual_pass_count: number;
    delta_count: number;
    newly_passing_symbols: string[];
    caveat: string;
  }>;
}

export interface WatchlistItem {
  id: string;
  instrument_id: string | null;
  symbol: string;
  company_name: string;
  isin: string | null;
  index_memberships: string[];
  scan_run_id: string;
  research_run_id: string | null;
  score: number;
  detected_strategies: string[];
  breakout_type: string | null;
  breakout_level: number | null;
  intended_entry_trigger: number | null;
  invalidation_level: number | null;
  current_price: number | null;
  price_source: string | null;
  distance_to_trigger_pct: number | null;
  distance_to_invalidation_pct: number | null;
  relevant_news_summary: string;
  user_notes: string;
  priority: 'HIGH' | 'MEDIUM' | 'LOW';
  status: string;
  added_at: string;
  expires_at: string | null;
  updated_at: string;
}

export interface PortfolioHoldingIntelligence {
  id: string;
  holding_type: 'PAPER_POSITION' | 'MANUALLY_RECORDED_EXTERNAL_HOLDING';
  tracking_only: boolean;
  symbol: string;
  company_name: string;
  sector_benchmark: string | null;
  strategy_thesis: string;
  breakout_type: string | null;
  breakout_level: number | null;
  entry_date: string;
  entry_price: number;
  initial_qty: number;
  remaining_qty: number;
  entry_charges_inr: number;
  exit_charges_inr: number;
  structural_stop: number;
  original_structural_stop: number;
  target_1: number;
  target_2: number;
  max_hold_date: string;
  sessions_held: number;
  sessions_remaining: number;
  session_label: string;
  status: string;
  thesis_invalidated: boolean;
  intelligence_status: string;
  status_reasons: string[];
  guidance: string;
  current_price: number | null;
  price_source: string | null;
  price_as_of: string | null;
  unrealized_gross_pnl: number;
  estimated_exit_charges: number;
  unrealized_net_pnl: number;
  unrealized_pnl_pct: number;
  realized_gross_pnl: number;
  realized_net_pnl: number;
  r_multiple: number;
  distance_to_stop_pct: number;
  distance_to_t1_pct: number;
  distance_to_t2_pct: number;
  scan_deltas: Record<string, any>;
  notes: string;
  events: Array<{
    id: number;
    event_type: string;
    event_date: string;
    qty: number;
    price: number;
    charges_inr: number;
    realized_pnl_inr: number;
    reason: string;
  }>;
}

export interface PortfolioIntelligenceResponse {
  as_of_date: string;
  execution_mode: string;
  stop_monitoring_status: string;
  monitoring_warning: string | null;
  summary: {
    open_holdings_count: number;
    total_holdings_count: number;
    paper_count: number;
    external_tracking_count: number;
    open_exposure_inr: number;
    open_stop_risk_inr: number;
    unrealized_net_pnl_inr: number;
    realized_net_pnl_inr: number;
  };
  items: PortfolioHoldingIntelligence[];
}

export interface WorkspaceAlert {
  id: string;
  dedupe_key: string;
  target_type: string;
  target_id: string | null;
  symbol: string | null;
  alert_type: string;
  severity: 'URGENT' | 'WARNING' | 'INFO';
  title: string;
  message: string;
  reference_price: number | null;
  trigger_level: number | null;
  feed_source: string;
  feed_timestamp: string | null;
  status: 'ACTIVE' | 'ACKNOWLEDGED' | 'RESOLVED';
  delivery_channels: Record<string, any>;
  created_at: string;
}

export interface DailyActionPlanResponse {
  as_of_date: string;
  scan_run_id: string | null;
  scan_trade_date: string | null;
  stop_monitoring_status: string;
  monitoring_warning: string | null;
  urgent_active_alerts: number;
  phases: Array<{ phase_id: string; window_ist: string; title: string; tasks: string[] }>;
  continuing_holdings: PortfolioHoldingIntelligence[];
  invalidated_theses: PortfolioHoldingIntelligence[];
  new_signals_and_watchlist: {
    cleared_candidate_count: number;
    provisional_pending_research_count: number;
    watchlist_items: WatchlistItem[];
    scan_candidates: Array<{
      symbol: string;
      company_name: string;
      state: string;
      score: number;
      breakout_type: string | null;
      last_close: number | null;
      decision_summary: string;
    }>;
    clearance_note: string;
  };
}
