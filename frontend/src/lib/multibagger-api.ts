/**
 * Complete Isolated API Client & Session Cache for Top-Level `Multibagger Lab` (`/api/multibagger`).
 * Strictly isolated from `SWING_CNC_1_TO_5_SESSIONS` endpoints and caches.
 */

export interface MbWealthCohortDetail {
  symbol: string;
  cohort_type: string;
  status_code: string;
  price_basis_used?: string;
  tax_basis_label?: string;
  session_mapping_rule?: string;
  entry_date?: string;
  exit_date?: string;
  holding_days?: number;
  holding_years?: number;
  initial_investment_inr?: number;
  entry_price_actual?: number;
  exit_price_actual?: number;
  initial_whole_shares?: number;
  initial_invested_inr?: number;
  unused_cash_inr?: number;
  final_shares_after_ca?: number;
  cash_dividends_total_inr?: number;
  dividend_events_count?: number;
  entry_exit_costs_zerodha?: { entry_charges_inr: number; exit_charges_inr: number; total_charges_inr: number };
  entry_exit_costs_upstox?: { entry_charges_inr: number; exit_charges_inr: number; total_charges_inr: number };
  price_only_ending_value_inr?: number;
  cash_div_ending_value_inr?: number;
  reinvested_tsr_ending_value_inr?: number;
  net_post_cost_zerodha_ending_inr?: number;
  net_post_cost_upstox_ending_inr?: number;
  optional_post_tax_ltcg?: {
    regime: string;
    exemption_inr: number;
    rate_pct: number;
    estimated_tax_inr: number;
    post_tax_zerodha_ending_inr: number;
    post_tax_multiple: number;
  };
  terminal_wealth_multiple?: number;
  price_only_multiple?: number;
  reinvested_tsr_multiple?: number;
  cagr_pct?: number;
  absolute_return_pct?: number;
  max_interim_drawdown_pct?: number;
  worst_interim_loss_from_entry_pct?: number;
  peak_wealth_multiple?: number;
  peak_wealth_date?: string;
  time_to_2x_days?: number | null;
  time_to_5x_days?: number | null;
  qualifies_terminal_5x?: boolean;
  path_5x_classification?: string;
  terminal_tier?: string;
  corporate_actions_applied?: Array<Record<string, any>>;
  dividend_events?: Array<{
    ex_date: string;
    action_type: string;
    dividend_per_share_inr: number;
    eligible_whole_shares: number;
    cash_received_inr: number;
    reinvested_shares_bought: number;
    subject: string;
  }>;
  yearly_progression?: Array<{
    year: number;
    date: string;
    actual_price: number;
    whole_shares: number;
    cum_cash_dividends_inr: number;
    wealth_inr: number;
    wealth_multiple: number;
  }>;
}

export interface MbBenchmarkItem {
  identity: {
    company_id: string;
    isin: string;
    symbol: string;
    legal_name: string;
    provider_instrument_key: string;
    listing_date: string | null;
    sector: string;
    industry: string;
    historical_symbols: string[];
    historical_names: string[];
    official_symbol_changes: Array<{ old_symbol: string; new_symbol: string; effective_date: string }>;
  };
  qualifies_5y_multibagger: boolean;
  passes_window_a: boolean;
  passes_window_b: boolean;
  user_claimed_multiple: number | null;
  user_claimed_inr: number | null;
  mismatch_explanation: string;
  window_a_2021_to_2026_exact_5y: MbWealthCohortDetail;
  window_b_trailing_exact_5y: MbWealthCohortDetail;
  monthly_2021_cohorts_summary: {
    cohorts_completed: number;
    cohorts_passing_5x_terminal: number;
    cohorts_path_5x_only: number;
    min_multiple: number | null;
    median_multiple: number | null;
    max_multiple: number | null;
  };
  monthly_2021_cohorts: Array<Record<string, any>>;
  earlier_5y_oos_2016_to_2021: MbWealthCohortDetail & { listing_date?: string | null };
  info_only_2021_to_latest_non_5y: MbWealthCohortDetail;
  corporate_action_reconciliation: Record<string, any>;
  price_data_quality: Record<string, any>;
  filings_pit_coverage: Record<string, any>;
}

export interface MbWindowSummary {
  matured_companies: number;
  terminal_5x_plus_count: number;
  historical_5x_base_rate_pct: number;
  nifty_500_5y_multiple?: number | null;
  outcome_breakdown: Record<string, number>;
}

export interface MbOverviewResponse {
  profile_code: string;
  version: string;
  as_of_date: string;
  last_updated_utc: string;
  universe_counts: {
    total_entities: number;
    mainboard_active: number;
    mainboard_delisted_or_merged: number;
    sme_separate_lane: number;
    companies_with_pit_financials: number;
    companies_with_pit_shareholding: number;
    researched_winner_dossiers: number;
    individual_winner_screeners: number;
  };
  discovery_summary: {
    run_id: string | null;
    window_a_2021_2026: MbWindowSummary | null;
    window_b_trailing_5y: MbWindowSummary | null;
    earlier_oos_2017_2022: MbWindowSummary | null;
    earlier_oos_2016_2021: MbWindowSummary | null;
    unique_5x_companies_2021_windows_count: number;
    universe_scope: Record<string, any> | null;
  };
  common_dna_summary: Record<string, any> | null;
  model_validation_status: {
    overall_ranking_label: string;
    common_model_status: string;
    disclaimer: string;
  };
  current_candidates_summary: Record<string, any>;
  twenty_card_audit_summary: {
    cards_audited: number;
    cards_passed: number;
    pit_leakage_violations: number;
  };
  six_benchmarks_summary: MbBenchmarkItem[];
}

export interface MbWinnerRow {
  cohort_id: string;
  company_id: string;
  symbol: string;
  legal_name: string;
  sector: string;
  industry: string;
  listing_segment: string;
  status: string;
  is_benchmark_seed: boolean;
  pit_qualification: string | null;
  cohort_type: string;
  entry_date: string;
  exit_date: string;
  holding_years: number | null;
  entry_price_actual: number | null;
  exit_price_actual: number | null;
  cash_dividends_total_inr: number | null;
  net_post_cost_zerodha_ending_inr: number | null;
  terminal_wealth_multiple: number | null;
  reinvested_tsr_multiple: number | null;
  cagr_pct: number | null;
  max_interim_drawdown_pct: number | null;
  peak_wealth_multiple: number | null;
  time_to_2x_days: number | null;
  time_to_5x_days: number | null;
  qualifies_terminal_5x: boolean;
  path_5x_classification: string | null;
  terminal_tier: string | null;
  status_code: string;
  has_forensic_dossier: boolean;
}

export interface MbWinnersResponse {
  run_id?: string;
  cohort_type?: string;
  total: number;
  page: number;
  page_size: number;
  sectors: string[];
  tiers: string[];
  items: MbWinnerRow[];
}

export interface MbCompanyDossierResponse {
  identity: {
    company_id: string;
    isin: string;
    symbol: string;
    legal_name: string;
    sector: string;
    industry: string;
    listing_segment: string;
    status: string;
    listing_date: string | null;
    delisting_date: string | null;
    historical_symbols: string[];
  };
  historical_dossier: Record<string, any> | null;
  current_candidate: Record<string, any> | null;
  cohorts: Array<{
    cohort_type: string;
    entry_date: string;
    exit_date: string;
    terminal_wealth_multiple: number | null;
    cagr_pct: number | null;
    max_interim_drawdown_pct: number | null;
    peak_wealth_multiple: number | null;
    cash_dividends_total_inr: number | null;
    terminal_tier: string | null;
  }>;
  monthly_price_series: Array<{ date: string; close: number }>;
}

export interface MbCommonDnaFeatureRow {
  feature_key: string;
  label: string;
  family: string;
  status: string;
  empirical_direction?: string;
  n_winners_2021: number;
  n_non_winners_2021: number;
  n_winners_2017?: number;
  n_non_winners_2017?: number;
  winner_median: number | null;
  non_winner_median: number | null;
  threshold_used?: number | null;
  winner_pass_pct?: number | null;
  non_winner_pass_pct?: number | null;
  lift_ratio: number | null;
  cliffs_delta: number | null;
  p_value: number | null;
  bh_fdr_q: number | null;
  oos_2017_lift_ratio?: number | null;
  chronologically_consistent: boolean;
  evidence_tier?: string;
  supporting_winners: Array<{ symbol: string; metric_value: number; terminal_5y_multiple: number | null; sector: string }>;
  lacking_non_winners: Array<{ symbol: string; metric_value: number; terminal_5y_multiple: number | null; outcome_label?: string }>;
}

export interface MbArchetypeRow {
  archetype_id: string;
  name: string;
  description: string;
  window_a_matched_companies: number;
  window_a_winners_5x: number;
  window_a_hit_rate_5x_pct: number;
  window_a_hit_rate_2x_pct: number;
  window_a_failures_below_1x: number;
  window_a_lift_vs_base_rate: number | null;
  oos_2017_matched_companies?: number;
  oos_2017_hit_rate_5x_pct?: number | null;
  oos_2017_lift_vs_base_rate?: number | null;
  supporting_winners: Array<{ symbol: string; terminal_5y_multiple: number | null; sector: string }>;
}

export interface MbCommonDnaResponse {
  status?: string;
  dna_run_id?: string;
  as_of_date?: string;
  created_at?: string;
  universe_scope?: string;
  survivorship_flag?: string;
  winners_count?: number;
  controls_count?: number;
  summary?: Record<string, any>;
  entry_price_and_size_audit?: Record<string, any> | null;
  sector_pit_and_within_sector_audit?: Record<string, any> | null;
  feature_lift_table: MbCommonDnaFeatureRow[];
  empirical_archetypes: MbArchetypeRow[];
}

export interface MbEditableRule {
  feature_key: string;
  label?: string;
  min_val: number | null;
  max_val: number | null;
  enabled: boolean;
}

export interface MbScreenerModelItem {
  model_id: string;
  model_kind?: string;
  name: string;
  source_symbol?: string;
  version: string;
  validation_status: string;
  survivorship_flag?: string;
  rules: Record<string, any>;
  backtest: Record<string, any>;
  created_at: string;
}

export interface MbScreenersResponse {
  overall_ranking_label: string;
  chronological_split_governance: Record<string, any> | null;
  model_comparisons_oos: Array<Record<string, any>>;
  overlapping_experimental_baseline?: {
    label?: string;
    train_companies?: number;
    oos_test_companies?: number;
    model_comparisons_oos?: Array<Record<string, any>>;
  } | null;
  within_sector_model_validation?: Record<string, any> | null;
  feature_coverage_audit?: Record<string, { train_cov_pct: number; test_cov_pct: number }>;
  excluded_features?: string[];
  trained_feature_importances: Record<string, Record<string, number>>;
  common_screener: MbScreenerModelItem | null;
  individual_winner_screeners: MbScreenerModelItem[];
  ml_models: MbScreenerModelItem[];
}

export interface MbCandidateItem {
  company_id: string;
  symbol: string;
  legal_name: string;
  listing_segment: string;
  sector: string;
  industry: string;
  market_cap_cr: number | null;
  market_cap_band: string | null;
  overall_rank: number;
  sector_rank: number | null;
  rank_change_vs_prior: number | null;
  composite_score: number;
  score_version: string;
  ranking_label: string;
  data_completeness_pct: number;
  skeptic_verdict: string;
  passes_common_screener: boolean;
  matched_winner_screeners_count: number;
  matched_winner_screeners: Array<{ source_symbol: string; match_pct: number; validation_status: string }>;
  closest_historical_analogues: Array<{ symbol: string; similarity_score: number; multiple_5y: number | null; sector: string }>;
  strongest_characteristics: string[];
  weakest_characteristics: string[];
  missing_data: string[];
  dimension_scores: Record<string, number | null>;
  pit_snapshot: Record<string, any>;
  price_context: Record<string, any>;
  skeptic_report: Record<string, any>;
  invalidation_triggers: string[];
}

export interface MbCandidatesResponse {
  run_id?: string;
  as_of_date?: string;
  score_version?: string;
  ranking_label?: string;
  disclaimer?: string;
  segment?: string;
  view?: string;
  total: number;
  page: number;
  page_size: number;
  sectors: string[];
  verdicts: string[];
  items: MbCandidateItem[];
}

export interface MbAiWorkspaceResponse {
  roles: Array<Record<string, any>>;
  twenty_card_manual_audit: Record<string, any> | null;
  historical_winner_dossiers: Array<Record<string, any>>;
  event_driven_reviews: Array<Record<string, any>>;
  skeptic_high_priority_queue: Array<Record<string, any>>;
  skeptic_rejected_queue: Array<Record<string, any>>;
}

export interface MbDataIntegrityResponse {
  table_row_counts: Record<string, number>;
  coverage_by_year: {
    price_companies_by_year: Record<string, number>;
    pit_financial_companies_by_year: Record<string, number>;
    pit_shareholding_companies_by_year: Record<string, number>;
  };
  coverage_by_parameter: Record<string, { non_null_rows: number; total_rows: number; coverage_pct: number }>;
  pre_full_run_ca_and_survivorship_proofs: Record<string, any> | null;
  verified_demerger_links: Array<Record<string, any>>;
  data_quality_flags_by_type: Record<string, number>;
  recent_data_quality_flags: Array<Record<string, any>>;
  ingestion_jobs: Array<Record<string, any>>;
  canonical_reconciliation?: Record<string, any> | null;
  step1_future_events_pit_audit: Record<string, any> | null;
}

export interface MbProspectiveTrackingResponse {
  status: string;
  governance_note: string;
  selection_dates: string[];
  latest_selection_date?: string;
  earliest_selection_date?: string;
  total_frozen_records?: number;
  latest_cohort_candidates?: number;
  horizon_schedule: Array<{
    horizon_months: number;
    status: string;
    first_maturity_date: string;
    days_until_first_maturity?: number;
    matured_count: number;
    median_return_pct: number | null;
    median_excess_vs_nifty500_pct: number | null;
    median_excess_vs_sector_pct: number | null;
    avg_max_drawdown_pct: number | null;
    hit_2x_pct: number | null;
    hit_3x_pct: number | null;
    hit_5x_pct: number | null;
    failed_below_1x_pct: number | null;
    capital_destruction_pct: number | null;
  }>;
  top_tracked_candidates: Array<{
    entry_id: string;
    selection_date: string;
    overall_rank: number;
    sector_rank: number | null;
    symbol: string;
    legal_name: string;
    sector: string;
    model_version: string;
    ranking_label: string;
    composite_score: number;
    data_completeness_pct: number;
    skeptic_verdict: string;
    entry_price: number | null;
    latest_price: number | null;
    latest_price_date: string | null;
    mtm_return_pct: number | null;
    pe_ratio: number | null;
    roe_pct: number | null;
    debt_to_equity: number | null;
  }>;
}

export interface MbStep1AuditResponse {
  run_id?: string;
  step_code?: string;
  profile_code: string;
  version: string;
  generated_utc?: string;
  as_of_date?: string;
  target_multiple?: number;
  status?: string;
  benchmarks: MbBenchmarkItem[];
}

// Lightweight in-memory cache so switching across all 11 Multibagger Lab tabs is instant
const _mbCache = new Map<string, { ts: number; data: any }>();
const MB_CACHE_TTL_MS = 120_000;

export function clearMbApiCache(): void {
  _mbCache.clear();
}

async function cachedGet<T>(url: string, bypassCache = false): Promise<T> {
  if (!bypassCache) {
    const hit = _mbCache.get(url);
    if (hit && Date.now() - hit.ts < MB_CACHE_TTL_MS) {
      return hit.data as T;
    }
  }
  const res = await fetch(url);
  if (!res.ok) {
    const body = await res.text().catch(() => '');
    throw new Error(`HTTP ${res.status}${body ? `: ${body.slice(0, 160)}` : ''}`);
  }
  const data = (await res.json()) as T;
  _mbCache.set(url, { ts: Date.now(), data });
  return data;
}

export const getMbOverview = (force = false) => cachedGet<MbOverviewResponse>('/api/multibagger/overview', force);

export const getMbStep1Benchmarks = (force = false) => cachedGet<MbStep1AuditResponse>('/api/multibagger/step1/benchmarks', force);

export async function runMbStep1Benchmarks(targetMultiple = 5.0): Promise<MbStep1AuditResponse> {
  const res = await fetch(`/api/multibagger/step1/benchmarks/run?target_multiple=${encodeURIComponent(targetMultiple)}`, {
    method: 'POST',
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  clearMbApiCache();
  return res.json();
}

export function getMbWinners(params: {
  cohort_type?: string;
  min_multiple?: number | null;
  max_multiple?: number | null;
  tier?: string;
  sector?: string;
  status?: string;
  search?: string;
  sort_by?: string;
  sort_dir?: string;
  page?: number;
  page_size?: number;
}, force = false): Promise<MbWinnersResponse> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '' && v !== 'ALL') {
      qs.set(k, String(v));
    }
  });
  return cachedGet<MbWinnersResponse>(`/api/multibagger/winners?${qs.toString()}`, force);
}

export function getMbWinnersCsvUrl(cohortType: string, minMultiple?: number | null): string {
  const qs = new URLSearchParams({ cohort_type: cohortType });
  if (minMultiple != null) qs.set('min_multiple', String(minMultiple));
  return `/api/multibagger/winners/export.csv?${qs.toString()}`;
}

export const getMbCompanyDossier = (symbol: string, force = false) =>
  cachedGet<MbCompanyDossierResponse>(`/api/multibagger/company/${encodeURIComponent(symbol.trim().toUpperCase())}/dossier`, force);

export const getMbCompare = (symbols: string[], force = false) =>
  cachedGet<{ symbols_requested: string[]; companies: MbCompanyDossierResponse[] }>(
    `/api/multibagger/compare?symbols=${encodeURIComponent(symbols.join(','))}`,
    force,
  );

export const getMbCommonDna = (force = false) => cachedGet<MbCommonDnaResponse>('/api/multibagger/common-dna', force);

export const getMbScreeners = (force = false) => cachedGet<MbScreenersResponse>('/api/multibagger/screeners', force);

export async function evaluateCustomMbScreener(payload: {
  rules: MbEditableRule[];
  min_match_ratio: number;
  cohort_type?: string;
}): Promise<{
  rules_count: number;
  min_match_ratio: number;
  current_matches_count: number;
  current_matches: Array<Record<string, any>>;
}> {
  const res = await fetch('/api/multibagger/screeners/evaluate-custom', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export function getMbCandidates(params: {
  segment?: 'MAINBOARD' | 'SME';
  view?: 'ALL' | 'COMMON_PASS' | 'COMBINED_OVERLAP' | 'WINNER_SCREENER';
  winner_symbol?: string;
  sector?: string;
  mcap_band?: string;
  skeptic_verdict?: string;
  min_score?: number | null;
  min_completeness?: number | null;
  search?: string;
  page?: number;
  page_size?: number;
}, force = false): Promise<MbCandidatesResponse> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '' && v !== 'ALL') {
      qs.set(k, String(v));
    }
  });
  return cachedGet<MbCandidatesResponse>(`/api/multibagger/candidates?${qs.toString()}`, force);
}

export function getMbCandidatesCsvUrl(segment: 'MAINBOARD' | 'SME' = 'MAINBOARD'): string {
  return `/api/multibagger/candidates/export.csv?segment=${encodeURIComponent(segment)}`;
}

export const getMbAiWorkspace = (force = false) => cachedGet<MbAiWorkspaceResponse>('/api/multibagger/ai-workspace', force);

export const getMbDataIntegrity = (force = false) => cachedGet<MbDataIntegrityResponse>('/api/multibagger/data-integrity', force);

export const getMbProspectiveTracking = (topK = 50, force = false) =>
  cachedGet<MbProspectiveTrackingResponse>(`/api/multibagger/prospective?top_k=${topK}`, force);

export async function triggerMbProspectiveSnapshot(): Promise<Record<string, any>> {
  const res = await fetch('/api/multibagger/prospective/snapshot', { method: 'POST' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  clearMbApiCache();
  return res.json();
}

export const getMbReconciliation = (refresh = false) =>
  cachedGet<Record<string, any>>(`/api/multibagger/reconciliation?refresh=${refresh}`, refresh);

export interface MbV2ShortlistItem {
  rank: number;
  company_id: string;
  symbol: string;
  legal_name: string;
  sector: string;
  industry: string;
  rank_score: number;
  data_completeness_pct: number;
  skeptic_verdict: string;
  entry_price: number | null;
  market_cap_cr: number | null;
  pe_ratio: number | null;
  pb_ratio: number | null;
  roe_pct: number | null;
  roce_pct: number | null;
  debt_to_equity: number | null;
  cfo_cr: number | null;
  pledged_pct: number | null;
  avg_turnover_20d_cr: number | null;
  why_it_could_grow: string[];
  why_it_could_fail: string[];
  missing_data: string[];
  what_changed_this_quarter: string[];
  matching_winner_screeners_count: number;
  matching_winner_screeners: Array<{ source_symbol: string; match_pct: number; validation_status: string }>;
  annual_report_ref?: { fy: string; url: string; status: string } | null;
}

export interface MbV2ShortlistResponse {
  spec_version: string;
  overall_v2_verdict: string;
  shortlist_data: {
    as_of_date: string;
    eligible_mainboard_with_pit_financials: number;
    rejected_by_6_loss_filters: number;
    pool_passing_loss_filters_and_inflection: number;
    shortlist_count: number;
    v1_frozen_2026_12_24_untouched: boolean;
    shortlist: MbV2ShortlistItem[];
  } | null;
  paper_portfolio: Record<string, any> | null;
}

export interface MbV2ResearchLabResponse {
  spec_version: string;
  loss_filters_spec: Record<string, any>;
  pass_criteria_locked: Record<string, any>;
  loss_filter_ablation: Record<string, any> | null;
  walk_forward_inflection: Record<string, any> | null;
  purged_2021_2026_portfolio_reality_check: Record<string, any> | null;
}

export const getMbV2Shortlist = (force = false) =>
  cachedGet<MbV2ShortlistResponse>('/api/multibagger/v2/shortlist', force);

export async function refreshMbV2Shortlist(): Promise<MbV2ShortlistResponse> {
  const res = await fetch('/api/multibagger/v2/shortlist/refresh', { method: 'POST' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  clearMbApiCache();
  return res.json();
}

export const getMbV2ResearchLab = (force = false) =>
  cachedGet<MbV2ResearchLabResponse>('/api/multibagger/v2/research-lab', force);

export async function triggerMbRefresh(mode: 'DAILY' | 'QUARTERLY' | 'EVENT_DRIVEN', symbols?: string[]): Promise<Record<string, any>> {
  const qs = new URLSearchParams({ mode });
  if (symbols && symbols.length) qs.set('symbols', symbols.join(','));
  const res = await fetch(`/api/multibagger/refresh?${qs.toString()}`, { method: 'POST' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  clearMbApiCache();
  return res.json();
}

export function getMbStep1CsvUrl(): string {
  return '/api/multibagger/step1/benchmarks/export.csv';
}
