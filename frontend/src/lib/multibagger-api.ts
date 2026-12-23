/**
 * Isolated API client for Multibagger Lab (`/api/multibagger`).
 * Completely separate from `SWING_CNC_1_TO_5_SESSIONS` endpoints.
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
  corporate_action_reconciliation: {
    total_actions_2011_2026: number;
    splits_count: number;
    bonuses_count: number;
    rights_count: number;
    demergers_count: number;
    dividends_count: number;
    dividends_in_2021_2026_count: number;
    baseline_2021_01_01_verification: {
      nse_bhavcopy_symbol: string | null;
      nse_bhavcopy_raw_close: number | null;
      upstox_daily_close: number | null;
      ratio_bhav_to_upstox: number | null;
    };
    proven_split_bonus_adjustments: Array<Record<string, any>>;
    upstox_adjustment_conclusion: string;
  };
  price_data_quality: {
    total_valid_bars: number;
    earliest_bar_date: string | null;
    latest_bar_date: string | null;
    listing_date_nse: string | null;
    pre_listing_provider_artifacts_removed: number;
    invalid_ohlc_bars_rejected: number;
    max_calendar_gap_days: number;
    bars_by_year: Record<string, number>;
    supports_2016_to_2021_oos_5y: boolean;
  };
  filings_pit_coverage: {
    total_filings_indexed: number;
    legacy_financial_quarters_count: number;
    integrated_filing_financial_quarters_count: number;
    integrated_filing_quarters_list: string[];
    financial_quarters_2025_2026: string[];
    earliest_financial_period: string | null;
    latest_financial_period: string | null;
    shareholding_quarters_count: number;
    earliest_shareholding_period: string | null;
    latest_shareholding_period: string | null;
    coverage_by_year: Record<string, { financials: number; integrated_financials: number; shareholding: number }>;
  };
}

export interface MbStep1AuditResponse {
  run_id?: string;
  step_code?: string;
  profile_code: string;
  version: string;
  generated_utc?: string;
  as_of_date?: string;
  target_multiple?: number;
  tax_basis_headline?: string;
  status?: string;
  windows_definition?: Record<string, string>;
  nse_registry_universe_inventory?: Record<string, any>;
  execution_boundary_note?: string;
  future_dated_events_pit_audit?: {
    as_of_date: string;
    total_stock_event_records: number;
    rows_with_event_date_gt_as_of: number;
    rows_with_announcement_date_gt_as_of: number;
    provenance_verdict: string;
    pit_filtering_rule: string;
    future_dated_records: Array<Record<string, any>>;
  };
  benchmarks: MbBenchmarkItem[];
}

export async function getMbStep1Benchmarks(): Promise<MbStep1AuditResponse> {
  const res = await fetch('/api/multibagger/step1/benchmarks');
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function runMbStep1Benchmarks(targetMultiple = 5.0): Promise<MbStep1AuditResponse> {
  const res = await fetch(`/api/multibagger/step1/benchmarks/run?target_multiple=${encodeURIComponent(targetMultiple)}`, {
    method: 'POST',
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export function getMbStep1CsvUrl(): string {
  return '/api/multibagger/step1/benchmarks/export.csv';
}
