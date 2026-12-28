/**
 * Isolated Typed API Client for Market Lab's 4-Domain `Strategy Evolution Lab` (`/api/evolution/*`).
 * Strictly paper-only & research-only — ZERO live broker order routes.
 */

export type EvoDomainId = 'INDEX_FNO' | 'EQUITY_SWING' | 'NSE_SWING_ENGINE' | 'MULTIBAGGER';

export interface EvoDomainChampion {
  version_id: string;
  strategy_key: string;
  display_name: string;
  version_num: number;
  status: string;
}

export interface EvoDomainCard {
  domain: EvoDomainId;
  label: string;
  short_label: string;
  description: string;
  cost_model_label: string;
  is_window: [string, string];
  oos_window: [string, string];
  sealed_holdout: [string, string];
  sealed_holdout_uses: number;
  total_trials_logged: number;
  ingested_historical_trials: number;
  experiments_stored: number;
  memory_trades: number;
  skipped_signals: number;
  strategy_versions: number;
  hypotheses_total: number;
  hypotheses_proposed: number;
  graveyard_count: number;
  shadow_open_positions: number;
  active_champion: EvoDomainChampion | null;
  gates: Record<string, number>;
}

export interface EvoHeartbeat {
  component: string;
  status: string;
  execution_state?: string;
  worker_id?: string | null;
  pid?: number | null;
  hostname?: string | null;
  software_version?: string | null;
  current_job?: string | null;
  current_domain?: string | null;
  last_successful_experiment_id?: string | null;
  last_error?: string | null;
  consecutive_failures?: number;
  ws_connection_state?: string;
  last_received_tick_utc?: string | null;
  last_market_data_utc?: string | null;
  fencing_token?: number | null;
  uptime_started_at: string;
  last_heartbeat_at: string;
  metrics: Record<string, any>;
  alert_message: string | null;
}

export interface EvoOperationalHealthResponse {
  paper_only_enforced: boolean;
  live_broker_order_routes: number;
  worker_alive: boolean;
  execution_state: string;
  valid_states: string[];
  market_hours_ist_now: boolean;
  worker_id: string | null;
  pid: number | null;
  hostname: string | null;
  software_version: string;
  fencing_token: number | null;
  lease_status: string;
  lease_expires_at: string | null;
  started_at: string | null;
  last_heartbeat_at: string | null;
  heartbeat_age_seconds: number | null;
  current_job: string | null;
  current_domain: string | null;
  last_successful_experiment_id: string | null;
  last_error: string | null;
  consecutive_failures: number;
  ws_connection_state: string;
  last_received_tick_utc: string | null;
  last_market_data_utc: string | null;
  alert_message: string | null;
  pit_feature_version: string;
  attribution_rules_version: string;
  pit_feature_schema: Array<Record<string, any>>;
}

export interface EvoSchedulerJobItem {
  job_id: string;
  domain: string;
  job_type: string;
  trigger_source: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  error_message: string | null;
}

export interface EvoOverviewResponse {
  engine_version: string;
  paper_only_enforced: boolean;
  live_broker_order_routes: number;
  cadence_mode: string;
  market_hours_ist_now: boolean;
  ollama_status: {
    available: boolean;
    model?: string;
    endpoint?: string;
    reason?: string;
  };
  totals: {
    domains: number;
    experiments_stored: number;
    memory_trades: number;
    skipped_signals: number;
    hypotheses: number;
    graveyard_dead_ends: number;
    live_shadow_open: number;
  };
  domains: EvoDomainCard[];
  heartbeats: EvoHeartbeat[];
  recent_jobs: EvoSchedulerJobItem[];
  cross_app_intelligence_sources: Record<string, number>;
}

export interface EvoDomainBadgeInfo {
  domain: EvoDomainId;
  short_label: string;
  total_trials: number;
  memory_trades: number;
  proposed_hypotheses: number;
  graveyard_blocked: number;
  sealed_holdout_uses: number;
}

export interface EvoExperimentItem {
  experiment_id: string;
  domain: EvoDomainId;
  strategy_key: string;
  run_kind: string;
  instrument_scope: string;
  timeframe: string;
  start_date: string | null;
  end_date: string | null;
  split_tag: string;
  total_trades: number;
  skipped_signals: number;
  win_rate_pct: number | null;
  net_return_pct: number | null;
  net_expectancy_pct: number | null;
  cost_2x_expectancy_pct: number | null;
  placebo_excess_pct: number | null;
  profit_factor: number | null;
  max_drawdown_pct: number | null;
  sharpe_ratio: number | null;
  oos_to_is_ratio: number | null;
  positive_wf_folds_pct: number | null;
  dsr_score: number | null;
  bh_fdr_q: number | null;
  pbo_score: number | null;
  trial_number_at_eval: number;
  verdict: string;
  gate_failures: string[];
  params: Record<string, any>;
  duration_ms: number | null;
  created_at: string;
}

export interface EvoExperimentsResponse {
  domain: EvoDomainId;
  total: number;
  page: number;
  page_size: number;
  items: EvoExperimentItem[];
  strategies: Array<{
    strategy_key: string;
    display_name: string;
    version_num: number;
    status: string;
  }>;
}

export interface EvoTradeMemoryItem {
  memory_id: string;
  domain: EvoDomainId;
  strategy_key: string;
  execution_mode: string;
  symbol: string;
  sector: string | null;
  direction: string;
  timeframe: string;
  entry_date: string;
  exit_date: string | null;
  actual_entry_price: number | null;
  actual_exit_price: number | null;
  gross_pnl_inr: number;
  charges_and_slippage_inr: number;
  net_pnl_inr: number;
  net_return_pct: number;
  r_multiple: number | null;
  mfe_r: number | null;
  mae_r: number | null;
  holding_bars: number;
  outcome_label: string;
  exit_reason: string | null;
  primary_cause: string | null;
  secondary_causes: string[];
  cause_evidence?: Record<string, { metric: string; observation: string; signal_strength: number }>;
  attribution_confidence?: number;
  confidence_tier?: string;
  rules_version?: string;
  similar_count: number;
  independent_episodes?: number;
  effective_sample_size?: number;
  similar_loss_rate_pct: number | null;
  sample_reliability: string;
  ai_explanation: string | null;
  pit_context: Record<string, any>;
}

export interface EvoGraveyardItem {
  graveyard_id: string;
  strategy_key: string;
  fingerprint_hash: string;
  summary: string;
  failure_reasons: string[];
  times_blocked: number;
  created_at: string;
}

export interface EvoMemoryResponse {
  domain: EvoDomainId;
  total: number;
  page: number;
  page_size: number;
  trades: EvoTradeMemoryItem[];
  graveyard: EvoGraveyardItem[];
  skip_reasons: Array<{ skip_reason: string; count: number }>;
}

export interface EvoSimilarResponse {
  memory_id: string;
  domain: EvoDomainId;
  symbol: string;
  strategy_key: string;
  entry_date: string;
  outcome_label: string;
  net_return_pct: number;
  pit_context: Record<string, any>;
  pattern_memory: {
    feature_version?: string;
    similar_count: number;
    unique_instruments?: number;
    unique_dates?: number;
    independent_episodes?: number;
    effective_sample_size?: number;
    wins?: number;
    losses?: number;
    breakevens?: number;
    loss_rate_pct: number | null;
    win_rate_pct?: number | null;
    wilson_loss_ci_pct?: [number, number];
    time_blocked_bootstrap_ci_pct?: [number, number];
    avg_net_return_pct: number | null;
    is_vs_oos_breakdown?: {
      is_n: number;
      is_loss_rate_pct: number | null;
      is_avg_ret_pct?: number | null;
      oos_n: number;
      oos_loss_rate_pct: number | null;
      oos_avg_ret_pct?: number | null;
    };
    sample_reliability: string;
    reliability_note?: string;
    nearest_scenarios: Array<{
      memory_id: string;
      symbol: string;
      strategy_key: string;
      entry_date: string;
      outcome_label: string;
      net_return_pct: number;
      primary_cause: string | null;
      exit_reason?: string | null;
      similarity: number;
    }>;
  };
}

export interface EvoCauseSummary {
  cause_code: string;
  label: string;
  category: string;
  description: string;
  outcome_label: string;
  count: number;
  avg_net_return_pct: number;
  avg_mfe_r: number | null;
  avg_mae_r: number | null;
}

export interface EvoHypothesisItem {
  hypothesis_id: string;
  domain: EvoDomainId;
  strategy_key: string;
  title: string;
  rationale: string;
  target_cause_code: string | null;
  proposed_mutation_type: string;
  proposed_patch: Record<string, any>;
  supporting_sample_n: number;
  cluster_loss_rate_pct: number | null;
  baseline_loss_rate_pct: number | null;
  p_value_is: number | null;
  priority_score: number;
  status: string;
  linked_experiment_id: string | null;
  ollama_notes: string | null;
  created_at: string;
}

export interface EvoFailureIntelResponse {
  domain: EvoDomainId;
  causes_breakdown: EvoCauseSummary[];
  hypotheses: EvoHypothesisItem[];
}

export interface EvoLineageVersion {
  version_id: string;
  strategy_key: string;
  display_name: string;
  version_num: number;
  parent_version_id: string | null;
  status: string;
  is_active_champion: boolean;
  rule_patch: Record<string, any>;
  promotion_reason: string | null;
  created_at: string;
  latest_eval: {
    experiment_id: string;
    verdict: string;
    total_trades: number;
    win_rate_pct: number | null;
    net_expectancy_pct: number | null;
    cost_2x_expectancy_pct: number | null;
    max_drawdown_pct: number | null;
    dsr_score: number | null;
    bh_fdr_q: number | null;
    pbo_score: number | null;
    gate_failures: string[];
  } | null;
}

export interface EvoLineageResponse {
  domain: EvoDomainId;
  active_champion_version_id: string | null;
  total_trials_logged: number;
  sealed_holdout: [string, string] | null;
  sealed_holdout_uses: number;
  versions: EvoLineageVersion[];
}

export interface EvoShadowSessionItem {
  session_id: string;
  session_date: string;
  feed_mode: string;
  status: string;
  subscribed_instruments_count: number;
  ticks_received: number;
  signals_generated: number;
  positions_opened: number;
  positions_closed: number;
  reconnect_count: number;
  last_tick_utc: string | null;
  notes: string | null;
}

export interface EvoShadowPositionItem {
  position_id: string;
  domain: EvoDomainId;
  strategy_key: string;
  symbol: string;
  instrument_key: string;
  direction: string;
  status: string;
  signal_time_utc: string;
  signal_price: number;
  simulated_fill_price: number;
  stop_loss: number | null;
  target_price: number | null;
  quantity: number;
  latest_ltp: number | null;
  mfe_pct: number;
  mae_pct: number;
  estimated_slippage_inr: number;
  estimated_charges_inr: number;
  unrealized_or_net_pnl_inr: number;
  net_return_pct: number;
  exit_price: number | null;
  exit_reason: string | null;
  linked_memory_id: string | null;
}

export interface EvoReconciliationItem {
  reconciliation_id: string;
  domain: EvoDomainId;
  source_name: string;
  record_kind: string;
  source_row_count: number;
  deduplicated_available_count: number;
  ingested_count: number;
  skipped_count: number;
  explicitly_excluded_count?: number;
  pending_count?: number;
  duplicate_count: number;
  missing_data_count: number;
  pit_leak_violations_count: number;
  exclusion_reason?: string | null;
  arithmetic_exact_check?: boolean;
  earliest_ts: string | null;
  latest_ts: string | null;
  last_successful_ingestion_utc: string | null;
  checkpoint_cursor: string | null;
  source_provenance: string;
  notes: string | null;
}

export interface EvoShadowResponse {
  paper_only_enforced: boolean;
  market_hours_ist_now: boolean;
  sessions: EvoShadowSessionItem[];
  positions: EvoShadowPositionItem[];
}

let _badgeCache: { ts: number; data: Record<EvoDomainId, EvoDomainBadgeInfo> } | null = null;
const BADGE_TTL_MS = 45_000;

export function clearEvoBadgeCache(): void {
  _badgeCache = null;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return res.json();
}

export async function getEvoBadgeSummary(force = false): Promise<Record<EvoDomainId, EvoDomainBadgeInfo>> {
  const now = Date.now();
  if (!force && _badgeCache && now - _badgeCache.ts < BADGE_TTL_MS) {
    return _badgeCache.data;
  }
  const resp = await fetchJson<{ badges: Record<EvoDomainId, EvoDomainBadgeInfo> }>('/api/evolution/badge-summary');
  _badgeCache = { ts: now, data: resp.badges };
  return resp.badges;
}

export const getEvoOverview = () => fetchJson<EvoOverviewResponse>('/api/evolution/overview');

export const getEvoHealth = () => fetchJson<EvoOperationalHealthResponse>('/api/evolution/health');

export const getEvoReconciliation = (domain?: EvoDomainId | 'ALL') => {
  const q = domain && domain !== 'ALL' ? `?domain=${encodeURIComponent(domain)}` : '';
  return fetchJson<{ total_sources: number; items: EvoReconciliationItem[] }>(`/api/evolution/reconciliation${q}`);
};

export function getEvoExperiments(params: {
  domain: EvoDomainId;
  page?: number;
  page_size?: number;
  verdict?: string;
}): Promise<EvoExperimentsResponse> {
  const qs = new URLSearchParams();
  qs.set('domain', params.domain);
  if (params.page) qs.set('page', String(params.page));
  if (params.page_size) qs.set('page_size', String(params.page_size));
  if (params.verdict && params.verdict !== 'ALL') qs.set('verdict', params.verdict);
  return fetchJson<EvoExperimentsResponse>(`/api/evolution/experiments?${qs.toString()}`);
}

export function getEvoMemory(params: {
  domain: EvoDomainId;
  outcome?: string;
  cause?: string;
  search?: string;
  page?: number;
  page_size?: number;
}): Promise<EvoMemoryResponse> {
  const qs = new URLSearchParams();
  qs.set('domain', params.domain);
  if (params.outcome && params.outcome !== 'ALL') qs.set('outcome', params.outcome);
  if (params.cause && params.cause !== 'ALL') qs.set('cause', params.cause);
  if (params.search && params.search.trim()) qs.set('search', params.search.trim());
  if (params.page) qs.set('page', String(params.page));
  if (params.page_size) qs.set('page_size', String(params.page_size));
  return fetchJson<EvoMemoryResponse>(`/api/evolution/memory?${qs.toString()}`);
}

export const getEvoSimilarScenarios = (memoryId: string, topK = 35) =>
  fetchJson<EvoSimilarResponse>(`/api/evolution/memory/${encodeURIComponent(memoryId)}/similar?top_k=${topK}`);

export const getEvoFailureIntelligence = (domain: EvoDomainId) =>
  fetchJson<EvoFailureIntelResponse>(`/api/evolution/failure-intelligence?domain=${encodeURIComponent(domain)}`);

export const getEvoLineage = (domain: EvoDomainId) =>
  fetchJson<EvoLineageResponse>(`/api/evolution/evolution-lineage?domain=${encodeURIComponent(domain)}`);

export const getEvoShadowState = (domain?: EvoDomainId | 'ALL') => {
  const q = domain && domain !== 'ALL' ? `?domain=${encodeURIComponent(domain)}` : '';
  return fetchJson<EvoShadowResponse>(`/api/evolution/shadow${q}`);
};

export async function triggerEvoBootstrap(domains?: EvoDomainId[], maxTrades = 1200, useOllama = false): Promise<Record<string, any>> {
  clearEvoBadgeCache();
  return fetchJson<Record<string, any>>('/api/evolution/bootstrap', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ domains: domains ?? null, max_trades_per_domain: maxTrades, use_ollama: useOllama }),
  });
}

export async function triggerEvoChallenger(payload: {
  domain: EvoDomainId;
  strategy_key: string;
  patch: Record<string, any>;
  hypothesis_id?: string | null;
}): Promise<Record<string, any>> {
  clearEvoBadgeCache();
  return fetchJson<Record<string, any>>('/api/evolution/run-challenger', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function triggerEvoOptuna(payload: {
  domain: EvoDomainId;
  strategy_key: string;
  n_trials: number;
}): Promise<Record<string, any>> {
  clearEvoBadgeCache();
  return fetchJson<Record<string, any>>('/api/evolution/run-optuna', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function triggerEvoNightlyCycle(domains?: EvoDomainId[], useOllama = false): Promise<Record<string, any>> {
  clearEvoBadgeCache();
  return fetchJson<Record<string, any>>('/api/evolution/run-nightly-cycle', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ domains: domains ?? null, use_ollama: useOllama }),
  });
}

export async function triggerEvoShadowTick(): Promise<Record<string, any>> {
  return fetchJson<Record<string, any>>('/api/evolution/shadow/tick', { method: 'POST' });
}

export async function createEvoShadowSignal(payload: {
  domain: EvoDomainId;
  strategy_key: string;
  symbol: string;
  instrument_key: string;
  direction: string;
  signal_price: number;
  stop_loss?: number | null;
  target_price?: number | null;
  quantity?: number;
}): Promise<Record<string, any>> {
  clearEvoBadgeCache();
  return fetchJson<Record<string, any>>('/api/evolution/shadow/signal', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}
