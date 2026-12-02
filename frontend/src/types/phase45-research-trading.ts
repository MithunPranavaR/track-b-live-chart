// =============================================================================
// Phase 4 (News, Catalysts, F&O & Complete Stock Research) +
// Phase 5 (Conditional Trade Plans & Paper-Trading Engine) TypeScript Contracts
// =============================================================================

export interface Phase4EnvelopeBase {
  as_of: string | null;
  status: string;
  source_freshness: Record<string, any>;
  coverage: Record<string, any>;
  model_version: string;
  config_hash: string;
  reason_codes: string[];
}

export interface Phase4SourceItem {
  source_id: string;
  source_code: string;
  source_name: string;
  source_tier: string;
  source_owner: string;
  source_kind: string;
  official_base_url: string | null;
  access_method: string;
  license_status: string;
  redistribution_allowed: boolean;
  freshness_sla_minutes: number;
  rate_limit_rps: number;
  is_enabled: boolean;
  required_for_clearance: boolean;
  coverage_notes: string | null;
  latest_status: string;
  latest_complete: boolean;
  latest_session: string | null;
  latest_error: string | null;
}

export interface Phase4SourcesResponse extends Phase4EnvelopeBase {
  sources: Phase4SourceItem[];
}

export interface Phase4RunCoverage {
  run_id: string;
  as_of: string;
  session_date: string;
  status: string;
  is_latest_for_session: boolean;
  phase2_run_id: string | null;
  phase3_provisional_run_id: string | null;
  phase3_final_run_id: string | null;
  model_version: string;
  config_hash: string;
  source_watermark_hash: string;
  data_mode: string;
  coverage: {
    expected_securities: number;
    processed_securities: number;
    coverage_pct: number;
    cleared_count: number;
    blocked_count: number;
    review_required_count: number;
    data_incomplete_count: number;
    fno_eligible_count: number;
    fno_na_count: number;
    final_100_resolved_count: number;
    phase5_eligible_count: number;
    incomplete_symbols_sample: string[];
  };
  source_freshness: Record<
    string,
    {
      status?: string;
      is_complete?: boolean;
      required_for_clearance?: boolean;
      license_status?: string;
      received_rows?: number;
      quarantined_rows?: number;
      error_detail?: string | null;
    }
  >;
  metrics: Record<string, any>;
  alerts: string[];
  reason_codes: string[];
  duration_seconds: number | null;
  completed_at: string | null;
}

export interface Phase4ReportRow {
  report_id: string;
  security_id: string;
  symbol: string;
  company_name: string;
  index_memberships: string[];
  session_date: string;
  phase3_technical_state: string;
  provisional_score_90: number | null;
  catalyst_points_earned: number | null;
  catalyst_points_available: number | null;
  final_score_100: number | null;
  final_score_band: string | null;
  final_outcome_status: string;
  weight_profile_id: string;
  clearance_state: string;
  phase5_handoff_action: string;
  fno_applicability: string;
  fno_quadrant: string | null;
  in_fno_ban: boolean;
  next_event_date: string | null;
  next_event_type: string | null;
  source_coverage_pct: number;
  primary_reason_code: string | null;
}

export interface Phase4ReportsPage extends Phase4EnvelopeBase {
  run_id: string | null;
  total: number;
  limit: number;
  offset: number;
  items: Phase4ReportRow[];
}

export interface Phase4ScoreComponent {
  component_code: string;
  points_earned: number | null;
  raw_max_points: number | null;
  effective_max_points: number | null;
  status: string;
  weight_profile_id: string;
  subcomponents: Record<string, any>;
  reason_codes: string[];
}

export interface Phase4StockReportDetail {
  report_id: string;
  research_run_id: string;
  symbol: string;
  company_name: string;
  session_date: string;
  phase3_technical_state: string;
  provisional_score_90: number | null;
  catalyst_points_earned: number | null;
  catalyst_points_available: number | null;
  final_score_100: number | null;
  final_score_band: string | null;
  final_outcome_status: string;
  weight_profile_id: string;
  clearance_state: string;
  phase5_handoff_action: string;
  fno_applicability: string;
  fno_quadrant: string | null;
  in_fno_ban: boolean;
  source_coverage_pct: number;
  primary_reason_code: string | null;
  components: Phase4ScoreComponent[];
  sections: Record<string, any>;
  phase5_eligibility_payload: Record<string, any>;
}

export interface Phase4StockReportResponse extends Phase4EnvelopeBase {
  report: Phase4StockReportDetail;
}

export interface Phase4ParticipantOiEntry {
  participant_category: string;
  product_family: string;
  long_contracts: number;
  short_contracts: number;
  net_contracts: number;
  net_change_dod: number | null;
  source_code: string;
}

export interface Phase4ParticipantOiResponse extends Phase4EnvelopeBase {
  scope: string;
  disclaimer: string;
  entries: Phase4ParticipantOiEntry[];
}

// =============================================================================
// Phase 5 — Conditional Trade Plans & Paper-Trading Engine Contracts
// =============================================================================

export interface Phase5Meta {
  paper_trading_only: true;
  live_order_execution_enabled: false;
  broker_order_api_enabled: false;
  strategy_id: string;
  strategy_version: string;
  config_hash: string;
}

export interface Phase5PortfolioSummary extends Phase5Meta {
  monitor_mode: string;
  reference_capital_inr: number;
  equity_inr: number;
  cash_inr: number;
  deployed_capital_inr: number;
  deployed_pct: number;
  cash_reserve_pct: number;
  open_risk_inr: number;
  reserved_risk_inr: number;
  total_risk_inr: number;
  open_risk_pct: number;
  realized_net_pnl_inr: number;
  unrealized_net_pnl_inr: number;
  open_position_count: number;
  active_reservation_count: number;
  max_concurrent_positions: number;
  max_open_risk_pct: number;
  max_deployed_pct: number;
  min_cash_reserve_pct: number;
  sector_exposure: Record<string, number>;
  risk_limit_breached: boolean;
  exit_blocked_symbols: string[];
  cost_schedule: {
    schedule_id: string;
    schedule_version: string;
    cost_label: string;
    verification_status: string;
  };
  data_freshness: string;
}

export interface Phase5PlanRow {
  plan_id: string;
  security_id: string;
  symbol: string;
  company_name: string;
  index_memberships: string[];
  sector_group: string;
  source_scan_session: string;
  session_date: string;
  strategy_id: string;
  strategy_version: string;
  phase3_score: number | null;
  phase3_rank: number | null;
  phase3_state: string;
  phase4_clearance: string;
  breakout_type: string | null;
  breakout_level: number | null;
  prior_close: number | null;
  tick_size: number;
  overhead_reference_price: number | null;
  plan_status: string;
  primary_reason_code: string | null;
  reason_codes: string[];
  explanation: string | null;
  entry_trigger_price: number | null;
  planned_entry_price: number | null;
  planned_stop_price: number | null;
  stop_driver: string | null;
  stop_distance_pct: number | null;
  planned_target_1: number | null;
  planned_target_2: number | null;
  realistic_net_r: number | null;
  planned_qty: number | null;
  planned_risk_inr: number | null;
  planned_capital_inr: number | null;
  estimated_round_trip_cost_inr: number | null;
  superseded_by_plan_id: string | null;
  config_hash: string;
  created_at: string;
}

export interface Phase5PlansResponse extends Phase5Meta {
  canonical_session_date?: string | null;
  canonical_phase3_run_id?: string | null;
  status_counts?: Record<string, number>;
  total: number;
  limit: number;
  offset: number;
  items: Phase5PlanRow[];
}

export interface Phase5PlanGate {
  gate_code: string;
  status: string;
  severity: string;
  reason_code: string | null;
  measured_value: any;
  expected_threshold: any;
  unit: string | null;
  explanation: string | null;
}

export interface Phase5PlanDetailResponse extends Phase5Meta {
  plan: Phase5PlanRow;
  gates: Phase5PlanGate[];
  opening_range: {
    orh: number | null;
    orl: number | null;
    total_volume: number;
    bar_count: number;
    source_type: string;
    completeness_status: string;
  } | null;
  trigger_evaluations: Array<{
    observation_id: string;
    observation_timestamp: string;
    entry_trigger: number | null;
    trigger_bar_close: number | null;
    session_vwap: number | null;
    vwap_provenance: string | null;
    stod_rvol: number | null;
    stod_sample_count: number | null;
    trigger_outcome: string;
    reason_codes: string[];
  }>;
  state_events: Array<{
    prior_state: string | null;
    new_state: string;
    reason_code: string;
    actor: string;
    created_at: string;
  }>;
}

export interface Phase5PaperPosition {
  position_id: string;
  source_plan_id: string;
  security_id: string;
  symbol: string;
  sector_group: string;
  entry_session: string;
  entry_timestamp: string;
  status: string;
  original_qty: number;
  open_qty: number;
  avg_fill_price: number;
  breakout_level: number;
  active_stop: number;
  target_1: number;
  target_2: number | null;
  target_1_hit: boolean;
  entry_risk_inr: number;
  current_open_risk_inr: number;
  entry_capital_inr: number;
  entry_charges_inr: number;
  entry_slippage_inr: number;
  holding_session_count: number;
  max_exit_session: string;
  last_mark_price: number | null;
  last_mark_timestamp: string | null;
  mark_freshness_status: string;
  exitability_status: string;
  realized_gross_pnl_inr: number;
  realized_costs_inr: number;
  realized_slippage_inr: number;
  realized_net_pnl_inr: number;
  unrealized_gross_pnl_inr: number | null;
  unrealized_net_pnl_inr: number | null;
  cost_schedule_version: string;
  closed_at: string | null;
  net_result?: string;
}

export interface Phase5PositionsResponse extends Phase5Meta {
  count: number;
  positions: Phase5PaperPosition[];
}

export interface Phase5PositionDetailResponse extends Phase5Meta {
  position: Phase5PaperPosition;
  fills: Array<{
    fill_id: string;
    side: string;
    quantity: number;
    reference_price: number;
    fill_price: number;
    slippage_per_share: number;
    total_charges_inr: number;
    brokerage_inr: number;
    stt_inr: number;
    exchange_txn_inr: number;
    sebi_fee_inr: number;
    gst_inr: number;
    stamp_duty_inr: number;
    dp_other_inr: number;
    fill_method: string;
    fill_quality_label: string;
    cost_schedule_version: string;
    cost_verification_status: string;
    fill_timestamp: string;
  }>;
  exits: Array<{
    exit_id: string;
    exit_reason: string;
    is_partial: boolean;
    quantity: number;
    exit_fill_price: number;
    gross_pnl_inr: number;
    total_costs_inr: number;
    total_slippage_inr: number;
    net_pnl_inr: number;
    realized_r_gross: number;
    realized_r_net: number;
    ohlc_ambiguity_stop_first: boolean;
    gap_through_stop: boolean;
    actor: string;
    notes: string | null;
    exit_timestamp: string;
  }>;
  state_events: Array<{
    prior_state: string | null;
    new_state: string;
    reason_code: string;
    actor: string;
    created_at: string;
  }>;
}

export interface Phase5TradesResponse extends Phase5Meta {
  count: number;
  trades: Phase5PaperPosition[];
}

export interface Phase5PerformanceResponse extends Phase5Meta {
  closed_trades: number;
  net_winners: number;
  net_losers: number;
  net_win_rate_pct: number;
  total_gross_pnl_inr: number;
  total_costs_inr: number;
  total_slippage_inr: number;
  total_net_pnl_inr: number;
  profit_factor_net: number | null;
  avg_holding_sessions: number;
  grouped: Record<string, { trades: number; net_pnl_inr: number }>;
  sample_size_note: string;
}
