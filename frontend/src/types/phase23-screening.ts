export interface Phase3MarketScoreComponent {
  category_code: string;
  component_code: string;
  max_points: number;
  awarded_points: number | null;
  available_points: number;
  unknown_points: number;
  input_value: Record<string, any> | null;
  threshold: Record<string, any> | null;
  component_status: string;
  explanation_template_code: string;
}

export interface Phase3MarketScore {
  regime: string;
  earned_points: number;
  available_points: number;
  unknown_points: number;
  max_points: number;
  components: Phase3MarketScoreComponent[];
  breadth?: {
    expected_constituent_count?: number;
    valid_constituent_count?: number;
    coverage_pct?: number;
    breadth_status?: string;
    advance_decline_ratio?: number | null;
    ad_ratio_status?: string;
    pct_above_ema20?: number | null;
    pct_above_rising_ema20?: number | null;
    pct_above_ema50?: number | null;
  } | null;
}

export interface Phase3BenchmarkSummaryItem {
  benchmark_code: string;
  benchmark_type: string;
  display_name: string;
  return_5d: number | null;
  rs_vs_nifty_5d: number | null;
  above_rising_ema20: boolean | null;
  above_ema50: boolean | null;
  pct_peers_above_rising_ema20: number | null;
  valid_member_count?: number;
  subject_excluding_variant_count?: number;
}

export interface Phase3IndexCoverageItem {
  index_code: string;
  expected_count: number;
  terminal_count: number;
  provisional_candidates: number;
  trade_candidates: number;
  pre_breakout_watchlist: number;
  watchlist: number;
  rejected: number;
  blocked: number;
  data_incomplete: number;
}

export interface Phase3RunSummary {
  run_id: string;
  scan_session: string;
  status: string;
  is_latest_for_session: boolean;
  expected_security_count: number;
  terminal_result_count: number;
  eligible_count: number;
  candidate_count: number;
  pre_breakout_count: number;
  watchlist_count: number;
  rejected_count: number;
  blocked_count: number;
  data_incomplete_count: number;
  input_snapshot_bundle_id: string | null;
  phase1_run_id: string | null;
  phase2_run_id: string | null;
  model_version: string;
  config_hash: string;
  data_mode: string;
  market_score: Phase3MarketScore;
  benchmarks: Phase3BenchmarkSummaryItem[];
  coverage_by_index: Phase3IndexCoverageItem[];
  metrics: Record<string, any>;
  alerts: string[];
  supersedes_run_id: string | null;
  replay_reason: string | null;
  error_summary: string | null;
  started_at: string;
  completed_at: string | null;
  duration_seconds: number | null;
}

export interface Phase3ReasonItem {
  reason_code: string;
  severity: string;
  category: string;
  title: string;
  message: string;
  observed_value: any;
  threshold: { operator?: string; value?: any };
  source_feature: string;
  source_snapshot_id: string | null;
  blocking: boolean;
  is_primary: boolean;
  reconsider_when: string | null;
}

export interface Phase3ScoreComponentItem {
  category_code: string;
  component_code: string;
  max_points: number;
  awarded_points: number | null;
  available_points: number;
  unknown_points: number;
  input_value: any;
  threshold: any;
  component_status: string;
  explanation_template_code: string;
}

export interface Phase3StockResult {
  result_id: string;
  run_id: string;
  scan_session: string;
  security: {
    security_id: string | null;
    security_key: string;
    symbol: string;
    company_name: string;
    exchange: string;
    series: string;
  };
  index_memberships: string[];
  outcome_status: string;
  primary_reason_code: string | null;
  primary_reason: Phase3ReasonItem | null;
  decision_summary: string;
  all_reasons: Phase3ReasonItem[];
  score: {
    fixed_weight_points_earned: number;
    fixed_weight_points_available: number;
    unknown_points: number;
    score_coverage_pct: number;
    provisional_score_points: number | null;
    provisional_score_available_points: number | null;
    provisional_display: string | null;
    final_score_out_of_100: number | null;
    score_status: string;
    score_band: string | null;
    category_breakdown: Record<
      string,
      {
        earned: number;
        available: number;
        unknown: number;
        max: number;
        proxy_capped?: boolean;
        status?: string;
      }
    >;
    components: Phase3ScoreComponentItem[];
  };
  rank: number | null;
  rank_cohort_id: string | null;
  rank_comparability_status: string;
  tie_break_evidence: Record<string, any>;
  benchmark: {
    benchmark_type: string;
    benchmark_code: string | null;
    is_proxy: boolean;
    peer_count?: number | null;
    resolution_reason?: string | null;
    benchmark_info?: Record<string, any> | null;
  };
  hard_gates: Record<string, any>;
  setup_filters: Record<string, any>;
  preliminary_risk: Record<string, any>;
  feature_summary: Record<string, any>;
  lineage: {
    feature_snapshot_id: string | null;
    phase1_snapshot_bundle_id: string | null;
    feature_set_version: string;
    model_version: string;
    config_hash: string;
  };
  calculated_at: string;
}

export interface Phase3ResultsPage {
  run_id: string;
  scan_session: string;
  status: string;
  model_version: string;
  config_hash: string;
  total: number;
  limit: number;
  offset: number;
  reason_facets: Record<string, number>;
  items: Phase3StockResult[];
}

export interface Phase3ExtensionsResponse {
  model_version: string;
  shared_core_breakout_score_accepts_experimental_signals: boolean;
  subweight_validation: Record<string, any>;
  extensions: Array<{
    plugin_id: string;
    display_name: string;
    family: string;
    registered: boolean;
    signal_generation_enabled: boolean;
    shares_primary_breakout_score: boolean;
    owner_phase: string | number;
    requirements: string;
  }>;
}

export interface Phase2StockFeaturesSnapshot {
  snapshot_id: string;
  security: {
    security_id: string | null;
    security_key: string;
    symbol: string;
    exchange: string;
    series: string;
    isin: string | null;
    industry: string | null;
    index_memberships: string[];
  };
  as_of_session: string;
  calculated_at: string;
  feature_set_version: string;
  data_revision: number;
  calculation_run_id: string;
  data_status: string;
  price_basis: string;
  history_sessions: number;
  price: {
    raw_close: number | null;
    adjusted_close: number | null;
    open: number | null;
    high: number | null;
    low: number | null;
    volume: number | null;
    tick_size: number | null;
  };
  returns: Record<string, any>;
  momentum: Record<string, any>;
  relative_strength: Record<string, any>;
  trend: Record<string, any>;
  breakout: Record<string, any>;
  volume: Record<string, any>;
  delivery: Record<string, any>;
  price_structure: Record<string, any>;
  reference_levels: Array<{
    level_type: string;
    adjusted_price: number | null;
    raw_price: number | null;
    source_window: string;
    reference_date: string | null;
    known_from_session: string | null;
    calculation_method: string;
    distance_inr: number | null;
    distance_pct: number | null;
    role: string;
    status: string;
  }>;
  feature_coverage_pct: number;
  field_statuses: Record<string, string>;
  quality_warnings: string[];
}
