export interface NseSwingIndexSnapshotRow {
  index_code: string;
  display_name: string;
  index_kind: 'BROAD_MARKET' | 'SECTOR' | 'THEMATIC' | 'STRATEGY' | string;
  is_core?: boolean;
  is_benchmark_locked?: boolean;
  is_enabled?: boolean;
  csv_url?: string | null;
  onboarded_date?: string | null;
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

export interface NseSwingIndexCatalogItem {
  index_code: string;
  display_name: string;
  index_kind: 'BROAD_MARKET' | 'SECTOR' | 'THEMATIC' | 'STRATEGY' | string;
  description: string;
  csv_url: string;
  is_core: boolean;
  is_benchmark_locked: boolean;
  is_added: boolean;
  is_enabled: boolean;
  constituent_count: number;
  provider_instrument_key: string | null;
  onboarded_date: string | null;
}

export interface NseSwingIndexAddResult {
  index_code: string;
  display_name: string;
  index_kind: string;
  is_enabled: boolean;
  onboarded_date: string | null;
  provider_instrument_key: string | null;
  constituents_imported: number;
  overlap_with_existing_universe: number;
  net_new_instruments_added: number;
  configured_index_count: number;
  deduplicated_unique_count: number;
  pit_honesty_note: string;
}

export interface NseSwingIndexRemoveResult {
  index_code: string;
  display_name: string;
  is_enabled: boolean;
  historical_snapshots_preserved: boolean;
  configured_index_count: number;
  deduplicated_unique_count: number;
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
  day_of_week?: string;
  open: number;
  high: number;
  low: number;
  close: number;
  abs_change: number | null;
  pct_change: number | null;
  cum_return_from_start_pct?: number | null;
  volume: number;
  prior_20d_avg_volume: number | null;
  relative_volume: number | null;
  turnover_inr: number;
  deliverable_quantity: number | null;
  delivery_pct: number | null;
  own_20d_delivery_median_pct: number | null;
  delivery_expansion_ratio: number | null;
  delivery_status: 'AVAILABLE' | 'NOT_EVALUABLE';
  events_on_date?: Array<{ canonical_event_key: string; headline: string; source_event_group?: string }>;
  interpretation: string;
}

export interface TwoWeekActivityInsight {
  risk_stance: string;
  headline: string;
  why_its_happening: string;
  practical_take: string;
  price_volume_corr_r: number | null;
  price_volume_relation: string;
  price_delivery_corr_r: number | null;
  up_day_avg_rvol: number | null;
  down_day_avg_rvol: number | null;
  up_day_avg_delivery_pct: number | null;
  down_day_avg_delivery_pct: number | null;
  event_sessions_count: number;
  event_catalyst_linkage: string;
  key_takeaways: string[];
}

export interface TwoWeekActivityBlock {
  sessions_evaluated: number;
  window_label?: string;
  rows: FiveSessionActivityRow[];
  summary?: {
    compounded_10d_return_pct: number | null;
    compounded_5d_return_pct: number | null;
    high_10d: number | null;
    low_10d: number | null;
    range_10d_pct: number | null;
    cumulative_10d_volume: number;
    avg_daily_volume_10d: number;
    avg_relative_volume_10d: number | null;
    avg_delivery_pct_10d: number | null;
    valid_delivery_days: string;
    nifty_10d_return_pct: number | null;
    rs_vs_nifty_10d_pp: number | null;
    up_days: number;
    down_days: number;
    flat_days: number;
  };
  insight?: TwoWeekActivityInsight;
  institutional_identity_disclaimer?: string;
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

// =============================================================================
// Pattern Intelligence (72 Entries) & Event-Response Learning (412 Entries)
// =============================================================================

export interface PatternHitRateStat {
  n: number;
  insufficient_sample?: boolean;
  sample_label?: string;
  hit_rate_5d: number | null;
  shrunk_hit_rate?: number | null;
  shrunk_mean_ret_pct?: number | null;
  shrinkage_k?: number;
  median_ret_5d_pct: number | null;
  mean_trade_ret_pct?: number | null;
  mean_r_multiple?: number | null;
  median_mfe_5d_pct: number | null;
  worst_mae_5d_pct: number | null;
  target_before_stop_rate: number | null;
  evidence_tier: string;
  hit_definition?: string;
}

export interface ChartPatternDetectionItem {
  pattern_detection_id: string;
  symbol: string;
  source_scan_id: string;
  as_of_date: string;
  timeframe: '1W' | '1D' | '1H' | '15M' | string;
  pattern_id: string;
  source_pattern_ids: number[];
  pattern_name: string;
  pattern_family: string;
  state: string;
  direction: 'BULLISH' | 'BEARISH' | 'NEUTRAL' | 'MIXED' | string;
  policy_role: string;
  trade_eligibility_impact: string;
  evidence_grade: string;
  quality_score: number;
  formation_started_at: string | null;
  formation_ended_at: string;
  detected_at: string;
  confirmed_at: string | null;
  confirmed_on_detection_bar?: boolean;
  volume_confirmed?: number | null;
  failed_at?: string | null;
  expired_at?: string | null;
  target_hit_at?: string | null;
  status_history?: Array<{ status: string; bar_time: string; reason: string }>;
  trigger_level: number | null;
  invalidation_level: number | null;
  measured_target: number | null;
  volume_ratio: number | null;
  benchmark_aligned: boolean | null;
  overlap_cluster_id: string | null;
  is_primary_in_cluster: boolean;
  aliases: string[];
  pivots: Array<{ time: string; price: number; kind: 'HIGH' | 'LOW' | string; label?: string; confirmed_time?: string }>;
  overlay: Record<string, any>;
  tolerances: Record<string, any>;
  explanation: string;
  contradictions: string[];
  dq_flags: string[];
  historical_hit_rate_stock?: PatternHitRateStat | null;
  historical_hit_rate_universe?: PatternHitRateStat | null;
  baseline_excess_edge?: {
    combo_key?: string;
    timeframe?: string;
    direction?: string;
    deoverlapped_n: number;
    train_n?: number;
    raw_mean_trade_pct?: number | null;
    raw_median_5d_pct: number | null;
    baseline_median_5d_pct: number | null;
    excess_median_5d_pct: number | null;
    oos_n: number;
    oos_date_clusters?: number;
    oos_directional_mean_excess_pct?: number | null;
    oos_raw_mean_excess_pct?: number | null;
    oos_excess_median_pct: number | null;
    bootstrap_ci_low_pct?: number | null;
    bootstrap_ci_high_pct?: number | null;
    bootstrap_p_value?: number | null;
    mean_r_multiple?: number | null;
    median_mfe_pct?: number | null;
    median_mae_pct?: number | null;
    target_before_stop_rate?: number | null;
    excess_hit_rate?: number | null;
    oos_excess_hit_rate?: number | null;
    fdr_q_value: number | null;
    gate_status?: 'INSUFFICIENT_DATA' | 'NO_EDGE' | 'ELIGIBLE_FOR_VALIDATION' | string;
    validation_tier: string;
    hit_definition?: string;
  } | null;
}

export interface StockEventSignatureItem {
  signature_id: string;
  scope_level: 'STOCK' | 'SECTOR' | 'UNIVERSE' | string;
  scope_key: string;
  canonical_event_key: string;
  source_event_group: string;
  horizon: string;
  condition_bucket?: string;
  fdr_eligible?: boolean;
  sample_n: number;
  clean_non_overlap_n: number;
  positive_count: number;
  negative_count: number;
  flat_count: number;
  hit_rate: number | null;
  wilson_ci_low: number | null;
  wilson_ci_high: number | null;
  median_return_pct: number | null;
  mean_return_pct: number | null;
  median_abn_nifty_pct: number | null;
  median_abn_sector_pct: number | null;
  iqr_low_pct: number | null;
  iqr_high_pct: number | null;
  worst_mae_pct: number | null;
  best_mfe_pct: number | null;
  vol_expansion_rate: number | null;
  deliv_expansion_rate: number | null;
  shrunk_hit_rate: number | null;
  shrunk_abn_return_pct: number | null;
  shrinkage_weight_stock: number | null;
  p_value: number | null;
  fdr_q_value: number | null;
  oos_sample_n: number;
  oos_hit_rate: number | null;
  oos_median_abn_pct: number | null;
  evidence_tier: string;
  dominant_archetype: string;
  signal_classification: string;
  lifecycle_status: string;
  regime_breakdown: Record<string, { n: number; hit_rate: number; median_abn_pct: number }>;
  model_version: string;
}

export interface EventStudySessionRow {
  offset: number;
  label: string;
  trade_date?: string;
  day_of_week?: string | null;
  status: string;
  close_adj?: number;
  raw_return_pct?: number;
  adj_return_pct?: number;
  cum_return_from_tm1_pct?: number;
  gap_pct?: number;
  intraday_pct?: number;
  nifty_return_pct?: number;
  sector_return_pct?: number;
  abn_nifty_pct?: number;
  abn_sector_pct?: number;
  car_nifty_pct?: number | null;
  car_sector_pct?: number | null;
  volume?: number | null;
  rel_vol_20d?: number | null;
  delivery_pct?: number | null;
  delivery_vs_median?: number | null;
}

export interface StockEventTimelineItem {
  event_id: string;
  source_event_id: number;
  canonical_event_key: string;
  source_event_group: string;
  attention_tier: string;
  headline: string;
  announcement_date: string;
  reaction_session_date: string;
  t0_alignment_rule: string;
  event_anchor_type?: string;
  timing_precision?: string;
  classification_confidence?: number;
  cash_dividend_per_share?: number | null;
  proxy_surprise_tier?: string;
  is_forward_upcoming?: boolean;
  ex_date: string | null;
  record_date: string | null;
  board_meeting_date?: string | null;
  financial_period: string | null;
  accounting_basis: string | null;
  surprise_status: string;
  materiality_status: string;
  event_status: string;
  impact_direction: string;
  overlap_flag: boolean;
  source_code: string;
  primary_source_url: string | null;
  sources: Array<{
    source_code: string;
    publisher: string;
    source_tier: string;
    source_url: string | null;
    attachment_url: string | null;
    checksum: string;
  }>;
  study: {
    study_status: string;
    return_basis?: string;
    cash_dividend_yield_pct?: number | null;
    proxy_surprise_tier?: string | null;
    pre_run_t5_t1_pct: number | null;
    day0_gap_pct: number | null;
    day0_intraday_pct: number | null;
    day0_return_pct: number | null;
    day0_abn_nifty_pct: number | null;
    day0_rel_vol_20d: number | null;
    day0_delivery_pct: number | null;
    t1_return_pct: number | null;
    t1_t3_return_pct: number | null;
    t0_t5_return_pct: number | null;
    t0_t5_abn_nifty_pct: number | null;
    t0_t5_abn_sector_pct: number | null;
    mfe_t5_pct: number | null;
    mae_t5_pct: number | null;
    gap_held: boolean | null;
    gap_filled_within_3d: boolean | null;
    market_regime: string;
    overlap_confounded: boolean;
    reaction_archetype: string;
    sessions: EventStudySessionRow[];
  } | null;
}

export interface EventAlignedOverlaySeries {
  canonical_event_key: string;
  instance_count: number;
  latest_event_id: string;
  median_curve: Array<{
    offset: number;
    label: string;
    median_cum_ret_pct: number;
    p25_cum_ret_pct?: number;
    p75_cum_ret_pct?: number;
    n: number;
  }>;
  instances: Array<{
    event_id: string;
    reaction_session_date: string;
    headline: string;
    canonical_event_key: string;
    study_status: string;
    return_basis?: string;
    pre_run_t5_t1_pct?: number | null;
    day0_gap_pct?: number | null;
    day0_return_pct?: number | null;
    day0_rel_vol_20d?: number | null;
    t0_t5_return_pct: number | null;
    t0_t5_abn_nifty_pct: number | null;
    mfe_t5_pct?: number | null;
    mae_t5_pct?: number | null;
    market_regime?: string | null;
    archetype: string;
    overlap_confounded: boolean;
    points: Array<{ offset: number; label: string; cum_ret_pct: number; car_nifty_pct: number | null; trade_date?: string }>;
  }>;
}

export interface AdaptiveEventMotifItem {
  candidate_key: string;
  motif_label: string;
  description: string;
  train_sample_n: number;
  train_hit_rate: number | null;
  train_median_t5_abn_pct: number | null;
  dispersion_mad_pct: number | null;
  oos_sample_n: number;
  oos_hit_rate: number | null;
  oos_median_t5_abn_pct: number | null;
  promotion_status: 'VALIDATED' | 'CANDIDATE' | 'REJECTED' | string;
  centroid_profile: Record<string, number>;
  top_event_keys: string[];
}

export interface UnifiedComposedSignal {
  composed_state: string;
  pattern_coverage_status: string;
  event_coverage_status: string;
  primary_pattern_id: string | null;
  primary_pattern_timeframe: string | null;
  primary_event_id: string | null;
  primary_event_signal: string | null;
  timeframe_alignment_summary: string;
  next_timeframe_to_inspect: string;
  supporting_evidence: string[];
  contradicting_evidence: string[];
  conflicts: string[];
  invalidation_condition: string | null;
  expires_on_date: string | null;
  expected_move: Record<string, any>;
  confidence_label: string;
  promotion_checklist?: Array<{ gate: string; passed: boolean; detail: string }>;
  missing_confirmations?: string[];
  upcoming_events?: Array<{ event_id: string; scheduled_date: string; days_away: number; canonical_event_key: string; headline: string; source_url?: string | null }>;
  model_version: string;
}

export type ChartRangeKey = '1M' | '3M' | '6M' | '1Y' | '3Y' | '5Y' | 'MAX';

export interface PatternCatalogue72Entry {
  source_pattern_id: number;
  pattern_name: string;
  pattern_family: string;
  canonical_pattern_key: string;
  direction_bias: string;
  recommended_timeframes: string;
  role_in_5_session_system: string;
  implementation_status?: 'IMPLEMENTED_AND_VALIDATED' | 'IMPLEMENTED_UNVALIDATED' | 'PARTIALLY_IMPLEMENTED' | 'NOT_IMPLEMENTED' | 'CONTEXT_ONLY';
  validation_gate?: 'ELIGIBLE_FOR_VALIDATION' | 'NO_EDGE' | 'INSUFFICIENT_DATA';
  status_on_stock: 'DETECTED' | 'NOT_PRESENT';
  detected_on: string[];
}

export interface HistorySeamAudit {
  seam_status: string;
  overlap_days: number;
  max_divergence_pct: number;
  median_divergence_pct: number;
  median_ratio: number;
  adjusted_pre_db_bars: boolean;
  threshold_pct: number;
  seam_warning: string | null;
  db_earliest_date?: string | null;
  merged_earliest_date?: string | null;
  upstox_added_sessions?: number;
  sample_overlaps?: Array<{
    date: string;
    db_adjusted_close: number;
    upstox_close: number;
    divergence_pct: number;
    ratio_db_to_upstox: number;
  }>;
}

export interface StockMultiRangeChartResponse {
  symbol: string;
  scan_id: string;
  as_of_date: string;
  range: ChartRangeKey;
  candle_resolution: '1D' | '1W' | '1M';
  data_source: string;
  source_note: string;
  date_start: string | null;
  date_end: string | null;
  trading_days_count: number;
  bars_count: number;
  period_return_pct: number | null;
  period_high: number | null;
  period_low: number | null;
  seam_audit?: HistorySeamAudit | null;
  history_provenance?: {
    total_merged_daily_sessions: number;
    db_sessions: number;
    earliest_date: string | null;
    latest_date: string | null;
    duplicate_dates_after_merge: number;
    max_calendar_gap_days: number;
    upstox_chunk_audit?: {
      provider: string;
      total_chunks: number;
      total_raw_returned: number;
      total_unique_candles: number;
      total_duplicates_dropped: number;
      earliest_date: string | null;
      latest_date: string | null;
      chunks: Array<{
        chunk_index: number;
        request_start: string;
        request_end: string;
        raw_returned: number;
        unique_added: number;
        duplicates_dropped: number;
        earliest_date: string | null;
        latest_date: string | null;
      }>;
    } | null;
  } | null;
  candles: Array<{
    date: string;
    period_start?: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume: number;
  }>;
  event_flags_on_chart: Array<{
    event_id: string;
    date: string;
    event_date?: string;
    label: string;
    source_event_group: string;
    headline: string;
    impact_direction: string;
    t0_t5_abn_nifty_pct: number | null;
  }>;
}

export interface StockPatternNetRead {
  symbol: string;
  bias: 'BULLISH' | 'BEARISH' | 'NEUTRAL' | 'MIXED' | string;
  headline: string;
  latest_close: number | null;
  bullish_weight: number;
  bearish_risk_weight: number;
  active_primary_count: number;
  active_directional_count: number;
  active_neutral_count: number;
  active_candlestick_context_count: number;
  key_levels: Array<{
    kind: string;
    label: string;
    price: number;
    distance_pct: number;
  }>;
  what_flips_it: string;
  resolved_conflicts: Array<{
    winner: string;
    loser: string;
    status: string;
    reason: string;
  }>;
  policy_note: string;
}

export interface StockPatternEventIntelResponse {
  symbol: string;
  company_name: string;
  scan_id: string;
  as_of_date: string;
  sector_benchmark_id: string;
  intel_version: string;
  intraday_freshness?: {
    latest_15m_bar_at?: string | null;
    latest_1h_bar_at?: string | null;
    latest_daily_bar_date?: string | null;
    lag_sessions?: number | null;
    is_stale?: boolean;
    warning?: string | null;
  } | null;
  monthly_history_status?: {
    status: string;
    bars_available: number;
    bars_required: number;
    detected_count: number;
    active_count: number;
    primary_count: number;
    earliest_bar_at?: string | null;
    latest_bar_at?: string | null;
    data_source?: string;
    seam_status?: string;
    max_divergence_pct?: number;
  } | null;
  seam_audit?: HistorySeamAudit | null;
  net_read?: StockPatternNetRead | null;
  policy_enforced: Record<string, string>;
  patterns_by_timeframe: Record<string, ChartPatternDetectionItem[]>;
  total_patterns_detected: number;
  total_historical_patterns?: number;
  total_aliases_hidden?: number;
  pattern_gate_summary?: {
    combinations_evaluated: number;
    eligible_combinations_count: number;
    total_hypotheses_tested_fdr: number;
    min_oos_n: number;
    fdr_q_max: number;
    shrinkage_k: number;
    holdout_start_date?: string | null;
    gate_summary_by_tf: Record<string, { INSUFFICIENT_DATA: number; NO_EDGE: number; ELIGIBLE_FOR_VALIDATION: number; total_observed: number }>;
  } | null;
  pattern_catalogue_72?: PatternCatalogue72Entry[];
  daily_chart_series: Array<{ date: string; open: number; high: number; low: number; close: number; volume: number }>;
  event_flags_on_chart: Array<{
    event_id: string;
    date: string;
    event_date?: string;
    label: string;
    source_event_group: string;
    headline: string;
    impact_direction: string;
    t0_t5_abn_nifty_pct: number | null;
  }>;
  same_stock_signatures: StockEventSignatureItem[];
  sector_priors: StockEventSignatureItem[];
  universe_priors: StockEventSignatureItem[];
  conditional_universe_signatures?: StockEventSignatureItem[];
  event_aligned_series: Record<string, EventAlignedOverlaySeries>;
  events_timeline: StockEventTimelineItem[];
  upcoming_events?: StockEventTimelineItem[];
  total_events_count: number;
  event_coverage_412_summary?: {
    ingestion_status_counts?: Record<string, number>;
    by_group?: Record<string, { catalogue_types: number; observed_types: number; observed_events: number; complete_studies: number }>;
  };
  adaptive_motifs: AdaptiveEventMotifItem[];
  composed_signal: UnifiedComposedSignal | null;
  source_coverage: Record<string, string>;
}

// =============================================================================
// Quantitative Research Lab — Stock-Day Decile Study, Hypothesis Registry & Forward Holdout
// =============================================================================

export interface QuantLabOverview {
  quant_version: string;
  has_experiment: boolean;
  experiment_id?: string;
  git_commit_hash?: string;
  config_hash?: string;
  feature_version?: string;
  dataset_min_date?: string | null;
  dataset_max_date?: string | null;
  total_stock_days?: number;
  valid_stock_days?: number;
  total_sessions?: number;
  total_symbols?: number;
  total_hypotheses_tested?: number;
  purge_gap_sessions?: number;
  walk_forward_folds?: number;
  holdout_disclosure?: string;
  burned_historical_cutoff: string;
  frozen_forward_holdout_start: string;
  cost_profile_100k?: Record<string, {
    round_trip_total_inr: number;
    round_trip_total_pct: number;
    round_trip_statutory_only_pct: number;
    round_trip_slippage_pct: number;
  }>;
  data_depth_audit?: {
    daily_stock_bars_total?: number;
    valid_post_200d_stock_days?: number;
    daily_sessions_total?: number;
    evaluated_sessions?: number;
    symbols_with_daily_bars?: number;
    delivery_sessions_available?: number;
    delivery_min_date?: string | null;
    delivery_max_date?: string | null;
    point_in_time_constituents_available?: boolean;
    india_vix_available?: boolean;
    survivorship_bias_warning?: string;
  };
  verdict_counts_5d_c2c?: Record<string, number>;
  verdict_counts_5d_o2c?: Record<string, number>;
  parity_summary?: {
    as_of_date?: string | null;
    stocks_audited: number;
    stocks_exact_parity: number;
    max_abs_diffs: Record<string, number>;
  };
  hypotheses_registered: number;
  forward_log?: {
    total_rows: number;
    distinct_sessions: number;
    reconciled_rows: number;
    awaiting_rows: number;
  };
  created_at?: string;
}

export interface QuantDecileBucket {
  decile: number;
  label: string;
  dates: number;
  mean_gross_pct: number;
  mean_net_upstox_pct: number;
  mean_excess_nifty_gross_pct: number;
  mean_excess_nifty_net_pct: number;
  mean_excess_univ_pct: number;
  hit_rate: number;
}

export interface QuantWalkForwardFold {
  fold: number;
  start_date: string;
  end_date: string;
  sessions: number;
  d10_minus_d1_gross_pct: number;
  d10_excess_nifty_net_pct: number;
  nw_t_stat: number | null;
  positive_net: boolean;
}

export interface QuantDecileRow {
  hypothesis_code: string;
  factor_name: string;
  factor_group: string;
  policy_scope: string;
  sample_stock_days: number;
  sample_dates: number;
  d1_mean_gross_pct: number | null;
  d10_mean_gross_pct: number | null;
  d10_minus_d1_gross_pct: number | null;
  d10_minus_d1_net_pct: number | null;
  d10_excess_nifty_gross_pct: number | null;
  d10_excess_nifty_net_pct: number | null;
  d10_excess_univ_gross_pct: number | null;
  d10_hit_rate: number | null;
  newey_west_t_stat: number | null;
  newey_west_p_value: number | null;
  ci_95_low_pct: number | null;
  ci_95_high_pct: number | null;
  fdr_q_value: number | null;
  rank_ic_mean: number | null;
  rank_ic_t_stat: number | null;
  rank_ic_ir: number | null;
  annualized_ls_sharpe: number | null;
  deflated_sharpe_prob: number | null;
  positive_folds_count: number;
  total_folds_count: number;
  verdict: string;
  data_caveat: string | null;
  deciles: QuantDecileBucket[];
  walk_forward_folds: QuantWalkForwardFold[];
}

export interface QuantRegimeRow {
  hypothesis_code: string;
  dimension: string;
  regime_bucket: string;
  sessions: number;
  d10_minus_d1_gross_pct: number | null;
  d10_minus_d1_nw_t: number | null;
  d10_excess_nifty_gross_pct: number | null;
  d10_excess_nifty_net_pct: number | null;
  d10_mean_gross_pct: number | null;
}

export interface QuantCostDragMatrix {
  reference_trade_date: string;
  default_slot_size_inr: number;
  reference_100k_costs: Record<string, {
    round_trip_total_inr: number;
    round_trip_total_pct: number;
    round_trip_statutory_only_pct: number;
    round_trip_slippage_pct: number;
    brokerage_inr: number;
    stt_inr: number;
    dp_charges_inr: number;
    stamp_exchange_sebi_gst_inr: number;
  }>;
  stop_distance_rows: Array<{
    stop_distance_pct: number;
    in_current_prod_band: boolean;
    profiles: Record<string, Record<string, {
      rt_cost_pct: number;
      cost_to_r_ratio: number;
      cost_to_r_pct: number;
      net_r_on_1_5r_gross: number;
      net_r_on_2_0r_gross: number;
      breakeven_win_rate_at_1_5r_gross: number;
      breakeven_win_rate_at_2_0r_gross: number;
      viability: string;
    }>>;
  }>;
  key_finding: string;
}

export interface QuantHypothesisItem {
  hypothesis_id: string;
  hypothesis_code: string;
  version: string;
  title: string;
  category: string;
  policy_scope: string;
  direction_expected: string;
  formula_spec: string;
  spec_sha256: string;
  holdout_policy: string;
  pre_registered_at: string;
  latest_experiment_id: string | null;
  latest_verdict: string;
  times_tested: number;
  times_failed: number;
  summary: Record<string, any>;
}

export interface QuantForwardLogRow {
  log_id: string;
  signal_date: string;
  logged_at_utc: string;
  is_clean_forward_holdout: boolean;
  symbol: string;
  terminal_state: string;
  production_score: number | null;
  score_decile: number | null;
  breakout_type: string | null;
  market_regime: string | null;
  entry_ref_close: number | null;
  ret_5d_at_signal_pct: number | null;
  rs_nifty_5d_at_signal_pct: number | null;
  rvol_20d_at_signal: number | null;
  stop_distance_pct: number | null;
  cost_to_r_pct: number | null;
  forward_status: string;
  ret_1d_gross_pct: number | null;
  ret_3d_gross_pct: number | null;
  ret_5d_gross_pct: number | null;
  ret_5d_excess_nifty_pct: number | null;
  ret_5d_net_upstox_pct: number | null;
}

export interface QuantParityAudit {
  as_of_date: string | null;
  stocks_audited: number;
  stocks_exact_parity: number;
  max_abs_diffs: Record<string, number>;
  rows: Array<{
    symbol: string;
    trade_date: string;
    computed: Record<string, any>;
    persisted_production: Record<string, any>;
    abs_diffs: Record<string, number | null>;
    parity_ok: boolean;
  }>;
}

// Track B — Delivery Backfill Coverage & Before/After Experiment Comparison
export interface QuantExperimentHypothesisSnapshot {
  experiment_id: string;
  created_at: string;
  delivery_sessions_available: number | null;
  delivery_min_date: string | null;
  delivery_max_date: string | null;
  horizon_days: number;
  entry_basis: string;
  sample_dates: number;
  sample_stock_days: number;
  d1_mean_gross_pct: number | null;
  d10_mean_gross_pct: number | null;
  d10_minus_d1_gross_pct: number | null;
  d10_excess_nifty_gross_pct: number | null;
  d10_excess_nifty_net_pct: number | null;
  d10_hit_rate: number | null;
  newey_west_t_stat: number | null;
  newey_west_p_value: number | null;
  fdr_q_value: number | null;
  rank_ic_mean: number | null;
  deflated_sharpe_prob: number | null;
  positive_folds_count: number;
  total_folds_count: number;
  verdict: string;
  policy_scope: string;
  data_caveat: string | null;
  folds: QuantWalkForwardFold[];
}

export interface QuantDeliveryVerificationSample {
  symbol: string;
  raw_nse_symbol: string;
  trade_date: string;
  source_uri?: string;
  source_checksum_sha256?: string;
  raw_traded_qty: number | null;
  db_traded_qty: number | null;
  raw_deliv_qty: number | null;
  db_deliv_qty: number | null;
  raw_deliv_pct: number | null;
  db_deliv_pct: number | null;
  exact_match: boolean;
}

export interface QuantDeliveryCoverageResponse {
  summary: {
    total_universe_constituents: number;
    total_delivery_rows: number;
    symbols_with_delivery: number;
    distinct_delivery_sessions: number;
    min_delivery_date: string | null;
    max_delivery_date: string | null;
    duplicate_symbol_date_pairs: number;
    invalid_quantity_rows_in_db: number;
    source_breakdown: Record<string, number>;
    constituents_complete_ge_98pct: number;
    constituents_partial_gaps: number;
    constituents_non_equity_or_no_bars: number;
    survivorship_limitation: string;
    independent_verification_passed: number;
    independent_verification_total: number;
  };
  independent_verification_samples: QuantDeliveryVerificationSample[];
  partial_gap_stocks: Array<{
    symbol: string;
    daily_bar_sessions: number;
    delivery_sessions: number;
    missing_vs_bars: number;
    coverage_pct: number;
    first_bar_date: string | null;
    first_delivery_date: string | null;
    status: string;
  }>;
  total_rows_in_matrix: number;
  experiments_count: number;
  experiments_timeline: Array<{
    experiment_id: string;
    created_at: string;
    total_sessions: number;
    valid_stock_days: number;
    delivery_sessions_available: number | null;
  }>;
  h09_before_after: QuantExperimentHypothesisSnapshot[];
  h16_before_after: QuantExperimentHypothesisSnapshot[];
}

// Track C — Event Classification v3.2 Audit & 57-Source Acquisition Plan
export interface IntelClassificationV32Audit {
  audit_version: string;
  generated_at_utc: string;
  catalogue_checksum?: string;
  total_events_audited?: number;
  total_events_reclassified?: number;
  reclassified_pct?: number;
  window_observations_synced?: number;
  traceable_source_documents_preserved?: number;
  distinct_412_types_observed_before?: number;
  distinct_412_types_observed_after?: number;
  event_nature_breakdown: Record<string, number>;
  live_event_nature_breakdown?: Record<string, number>;
  bug_fixes: Array<Record<string, any>>;
  top_reclassification_transitions?: Array<{ transition: string; count: number }>;
  coverage_412_summary: {
    catalogue_total: number;
    ingestion_status_counts: Record<string, number>;
    by_group: Record<string, { catalogue_types: number; observed_types: number; observed_events: number; complete_studies: number }>;
  };
  source_acquisition_plan: Array<{
    feed_code: string;
    event_domain: string;
    catalogue_ids: number[];
    event_count: number;
    recommended_provider: string;
    official_endpoint: string;
    historical_depth: string;
    update_frequency: string;
    access_status: string;
    integration_priority: string;
  }>;
  precision_review_samples: Array<{
    event_id: string;
    symbol: string;
    reaction_session_date: string | null;
    source_code: string;
    headline: string;
    old_key: string;
    new_key: string;
    new_source_event_id: number;
    event_nature: string;
    confidence: number;
    rule_code: string;
    source_url: string | null;
    reclassified: boolean;
    audit_bucket: string;
  }>;
}

// Track D — Point-in-Time 10-Index Universe, Instrument Master, Genuine 15m Coverage & ORB/VWAP Execution Parity
export interface QuantTrackDIntegrityResponse {
  pit_universe: {
    window_start?: string;
    window_end?: string;
    total_trading_sessions?: number;
    indices_configured?: number;
    total_membership_intervals_persisted?: number;
    total_session_reconciliation_rows?: number;
    official_rebalance_prs_parsed?: number;
    direct_monthly_files_parsed?: number;
    historical_removed_members_discovered?: number;
    removed_member_daily_bars_audit?: {
      attempted_with_isin: number;
      fetched_ok: number;
      delisted_or_unavailable: number;
      bars_inserted: number;
    };
    by_index?: Record<string, {
      display_name: string;
      expected_constituents: number;
      sessions_reconciled: number;
      min_resolved_count: number;
      max_resolved_count: number;
      unique_historical_identities: number;
      removed_historical_identities: number;
      official_rebalance_prs_applied: number;
      direct_monthly_snapshots: number;
      monthly_cross_validation?: {
        months_verified: number;
        pre_reconcile_concordance_pct: number;
      } | null;
      session_status_counts: Record<string, number>;
    }>;
    survivorship_disclosure?: string;
  };
  instrument_identity_audit: {
    persisted_identity_rows?: number;
    universe_501_reconciled?: number;
    universe_eq_series?: number;
    universe_be_series?: number;
    universe_rr_reit_excluded?: string[];
    universe_renames_matched_count?: number;
    sources?: Record<string, { url: string; status: number; rows: number; sha256: string }>;
  };
  intraday_15m_summary: {
    provider_name?: string;
    timestamp_convention?: string;
    one_hour_aggregation_convention?: string;
    symbols_with_15m_bars?: number;
    liquid_core_ge_200_sessions?: number;
    total_15m_bars_persisted?: number;
    min_15m_date?: string | null;
    max_15m_date?: string | null;
    missing_15m_intervals_in_covered_sessions?: number;
    duplicate_15m_candles_in_db?: number;
    invalid_ohlc_bars_in_db?: number;
    valid_complete_1h_bars_built?: number;
    incomplete_1h_bars_flagged?: number;
    status_counts?: Record<string, number>;
    provider_limitations?: Record<string, any>;
  };
  orb_vwap_parity: {
    run_id?: string;
    summary?: {
      strategy_name: string;
      window: string;
      symbols_tested: number;
      sessions_evaluated: number;
      total_signals: number;
      filled_trades: number;
      partial_fills: number;
      unfilled_orders: number;
      circuit_halt_skips: number;
      same_candle_ambiguous_count: number;
      same_candle_ambiguous_pct: number;
      gap_through_stop_count: number;
      gross_return_mean_pct: number;
      net_return_mean_pct: number;
      avg_statutory_cost_bps: number;
      win_rate_pct: number;
      profit_factor: number | null;
      max_drawdown_pct: number;
      daily_approx_gross_mean_pct: number;
      daily_approx_net_mean_pct: number;
      execution_parity_gap_pct: number;
      parity_interpretation: string;
      fill_precision_label: string;
      exit_reason_counts: Record<string, number>;
    };
    sample_trades?: Array<Record<string, any>>;
  };
  corporate_action_audit: {
    total_corporate_action_events_in_window?: number;
    counts_by_event_type?: Record<string, number>;
    splits_and_bonuses_continuous_count?: number;
    splits_and_bonuses_tested_count?: number;
    price_series_storage_audit?: Record<string, any>;
    verified_examples?: Array<Record<string, any>>;
  };
  pit_backtest_comparison: {
    before_experiment_id: string | null;
    after_experiment_id: string | null;
    before_data_depth?: Record<string, any> | null;
    after_data_depth?: Record<string, any> | null;
    rows: Array<{
      hypothesis_code: string;
      factor_name: string;
      before_stock_days: number;
      after_stock_days: number;
      before_d10_minus_d1_pct: number | null;
      after_d10_minus_d1_pct: number | null;
      delta_spread_pct: number;
      before_nw_t: number | null;
      after_nw_t: number | null;
      before_fdr_q: number | null;
      after_fdr_q: number | null;
      before_ex_nifty_net_pct: number | null;
      after_ex_nifty_net_pct: number | null;
      before_verdict: string;
      after_verdict: string;
    }>;
  };
}

export interface TrackESwingExperimentSummary {
  experiment_id: string;
  execution_mode: string;
  hypothesis_code: string;
  hypothesis_title: string;
  entry_methodology: string;
  coverage_tier: string;
  cost_scenario: string;
  broker_profile: string;
  initial_capital_inr: number;
  start_date: string;
  end_date: string;
  symbols_eligible: number;
  total_candidates: number;
  filled_trades: number;
  partial_fills: number;
  unfilled_orders: number;
  circuit_halt_skips: number;
  rejected_portfolio_constraints: number;
  rejection_breakdown: Record<string, number>;
  opportunity_cost_counterfactual_mean_net_pct: number | null;
  avg_holding_sessions: number;
  holding_period_path_counts: Record<string, number>;
  overnight_trades_count: number;
  exit_reason_counts: Record<string, number>;
  execution_data_basis_counts: Record<string, number>;
  settlement_type_counts: Record<string, number>;
  same_candle_ambiguous_count: number;
  corporate_action_affected_trades: number;
  cash_dividend_tsr_total_inr: number;
  gross_return_pct: number;
  net_return_pct: number;
  benchmark_nifty_net_pct: number;
  excess_vs_nifty_pct: number;
  statutory_cost_total_inr: number;
  friction_cost_total_inr: number;
  all_in_cost_total_inr: number;
  avg_all_in_cost_bps: number;
  win_rate_pct: number;
  profit_factor: number | null;
  expectancy_inr: number;
  expectancy_r: number;
  max_drawdown_pct: number;
  max_drawdown_duration_sessions: number;
  avg_capital_utilization_pct: number;
  turnover_multiple: number;
  sector_exposure: Array<{ sector: string; position_days: number; share_pct: number }>;
  newey_west_t_stat: number | null;
  newey_west_p_value: number | null;
  fdr_q_value: number | null;
  deflated_sharpe_prob: number | null;
  bootstrap: {
    n_days: number;
    block_length: number;
    n_resamples: number;
    observed_mean_daily_pct: number;
    ci95_low_pct: number | null;
    ci95_high_pct: number | null;
    bootstrap_p_value_gt_zero: number | null;
  };
  walk_forward_folds: Array<{
    fold_index: number;
    purge_gap_sessions_before: number;
    start_date: string;
    end_date: string;
    sessions: number;
    filled_trades: number;
    win_rate_pct: number;
    portfolio_net_return_pct: number;
    benchmark_nifty_return_pct: number;
    excess_vs_nifty_pct: number;
    max_drawdown_pct: number;
    positive_net: boolean;
  }>;
  positive_folds_count: number;
  total_folds_count: number;
  engineering_verdict: string;
  trading_edge_verdict: string;
  git_commit_hash: string;
  config_hash: string;
  equity_curve_preview: Array<{
    trade_date: string;
    equity_inr: number;
    benchmark_nifty_equity_inr: number;
    drawdown_pct: number;
    utilization_pct: number;
    open_positions: number;
  }>;
  sample_trades: Array<Record<string, any>>;
}

export interface QuantTrackESwingResponse {
  execution_mode: string;
  db_persistence: {
    experiments_persisted: number;
    trades_persisted: number;
    equity_points_persisted: number;
    latest_batch_run_id: string | null;
  };
  data_coverage_audit: Record<string, any>;
  execution_cost_audit: Record<string, any>;
  portfolio_report: {
    batch_run_id?: string;
    execution_mode?: string;
    git_commit_hash?: string;
    engineering_verdict?: string;
    trading_edge_verdict?: string;
    total_experiments_persisted?: number;
    prohibited_executable_methods_blocked?: string[];
    permitted_entry_methods?: string[];
    canonical_portfolio_constraints?: Record<string, any>;
    experiments?: TrackESwingExperimentSummary[];
  };
  walk_forward_results: {
    multiple_testing_method?: string;
    purge_gap_sessions?: number;
    total_trials_evaluated?: number;
    trials_clearing_all_gates?: number;
    overall_trading_edge_verdict?: string;
    holdout_disclosure?: string;
    results_table?: Array<Record<string, any>>;
  };
}
