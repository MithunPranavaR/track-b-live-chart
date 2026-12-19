import type {
  ChartRangeKey,
  DailyActionPlanResponse,
  NseSwingBacktestReport,
  NseSwingDataQualityEvent,
  NseSwingIndexAddResult,
  NseSwingIndexCatalogItem,
  NseSwingIndexRemoveResult,
  NseSwingIndexSnapshotRow,
  NseSwingIngestionHealth,
  NseSwingIngestionRunItem,
  NseSwingLedgerRow,
  NseSwingPaperTrade,
  NseSwingScanSummary,
  NseSwingStockDetailResponse,
  NseSwingTradePlan,
  NseSwingUniverseSummary,
  PortfolioHoldingIntelligence,
  PortfolioIntelligenceResponse,
  QuantCostDragMatrix,
  QuantDecileRow,
  QuantDeliveryCoverageResponse,
  QuantForwardLogRow,
  QuantHypothesisItem,
  QuantLabOverview,
  QuantParityAudit,
  QuantRegimeRow,
  QuantTrackDIntegrityResponse,
  QuantTrackESwingResponse,
  IntelClassificationV32Audit,
  RejectionFunnelResponse,
  SensitivityAuditResponse,
  StockMultiRangeChartResponse,
  StockPatternEventIntelResponse,
  WatchlistItem,
  WorkspaceAlert,
} from '../types/nse-swing';

import { nseSwingQueryCache } from './nse-swing-query-cache';

const BASE = '/api/nse-swing';

async function apiFetch<T>(url: string, options?: RequestInit & { forceRefresh?: boolean }): Promise<T> {
  return nseSwingQueryCache.fetchJson<T>(url, options);
}

export interface MarketDataFreshnessSnapshot {
  expected_session_date: string | null;
  latest_index_data_session: string | null;
  latest_stock_data_session: string | null;
  latest_delivery_session: string | null;
  latest_corporate_event_check: string | null;
  latest_complete_data_session: string | null;
  latest_completed_scan_session: string | null;
  last_successful_ingestion_at: string | null;
  last_successful_scan_at: string | null;
  freshness_status: 'CURRENT' | 'BEHIND' | 'PARTIAL' | 'PROVIDER_DELAY' | 'INGESTION_FAILED' | 'SCAN_NOT_RUN' | 'CALENDAR_UNKNOWN';
  missing_sessions: string[];
  missing_sessions_count: number;
  freshness_reason: string;
  data_is_current: boolean;
  scan_is_current: boolean;
  is_current: boolean;
  recommended_action: string;
  calendar_version: string;
  evaluated_at_ist: string;
  evaluated_at_utc: string;
  latest_scan_run_id: string | null;
  latest_scan_status: string | null;
  coverage_on_expected?: {
    expected_index_count: number;
    index_bars_present: number;
    eligible_stock_count: number;
    universe_total_count: number;
    stock_bars_present: number;
    missing_constituents_count: number;
    missing_constituents_sample: string[];
    delivery_rows_present: number;
    corporate_feeds_complete_on_expected: number;
    corporate_feeds_required: number;
  };
  pipeline_state?: {
    running: boolean;
    pipeline_id: string | null;
    stage: string;
    target_session: string | null;
    last_result?: Record<string, any> | null;
  };
}

export interface DashboardHighlightsResponse {
  run_id: string;
  trade_date: string;
  status: string;
  state_counts: Record<string, number>;
  cleared_candidates: NseSwingLedgerRow[];
  provisional_candidates: NseSwingLedgerRow[];
  pre_breakout_watchlist: NseSwingLedgerRow[];
}

export interface LiveStopMonitorSnapshot {
  execution_mode: string;
  live_order_execution_enabled: boolean;
  cache_policy: string;
  eod_cache_isolated: boolean;
  separate_live_quote_path: boolean;
  stop_monitoring_status: string;
  monitoring_impaired: boolean;
  monitoring_warning: string | null;
  feed_healthy: boolean;
  live_quotes_received: number;
  open_holdings_monitored: number;
  last_tick_timestamp: string | null;
  monitoring_heartbeat_utc: string | null;
  worker_started_at_utc: string;
  worker_restart_recovery: string;
  feed_freshness_seconds: number | null;
  consecutive_feed_failures: number;
  evaluations_completed: number;
  breached_count: number;
  approaching_count: number;
  new_breach_alerts_persisted: number;
  deduplicated_breach_alerts: number;
  active_urgent_alerts: number;
  evaluated_at_utc: string;
  breaches: Array<Record<string, any>>;
  approaching: Array<Record<string, any>>;
  positions: Array<Record<string, any>>;
}

export const getNseSwingFreshness = () =>
  apiFetch<MarketDataFreshnessSnapshot>(`${BASE}/freshness`);

export const getNseSwingPipelineStatus = () =>
  apiFetch<{ pipeline: Record<string, any>; freshness: MarketDataFreshnessSnapshot }>(`${BASE}/pipeline/status`);

export const getNseSwingCacheStats = () =>
  apiFetch<Record<string, any>>(`${BASE}/cache/stats`);

export const invalidateNseSwingBackendCache = (scope: 'tab' | 'summaries' | 'all', tab?: string) =>
  apiFetch<Record<string, any>>(`${BASE}/cache/invalidate`, {
    method: 'POST',
    body: JSON.stringify({ scope, tab }),
  });

export const getNseSwingDashboardHighlights = (runId: string) =>
  apiFetch<DashboardHighlightsResponse>(`${BASE}/scans/${encodeURIComponent(runId)}/dashboard-highlights`);

export const getWorkspaceLiveStopMonitor = (allowLiveQuotes = true) =>
  apiFetch<LiveStopMonitorSnapshot>(
    `${BASE}/workspace/stop-monitor?allow_live_quotes=${allowLiveQuotes ? 'true' : 'false'}`
  );

export const getNseSwingConfig = () => apiFetch<Record<string, any>>(`${BASE}/config`);

export const getNseSwingUniverseSummary = () =>
  apiFetch<NseSwingUniverseSummary>(`${BASE}/universe/summary`);

export const getNseSwingUniverseIndices = () =>
  apiFetch<{ configured_index_count: number; indices: NseSwingIndexSnapshotRow[] }>(`${BASE}/universe/indices`);

export const getNseSwingIndexCatalog = (search?: string, indexKind?: string) => {
  const qs = new URLSearchParams();
  if (search && search.trim()) qs.set('search', search.trim());
  if (indexKind && indexKind !== 'ALL') qs.set('index_kind', indexKind);
  const tail = qs.toString() ? `?${qs.toString()}` : '';
  return apiFetch<{ total: number; enabled_count: number; items: NseSwingIndexCatalogItem[] }>(
    `${BASE}/universe/index-catalog${tail}`
  );
};

export const addNseSwingUniverseIndex = (payload: {
  index_code: string;
  display_name?: string;
  index_kind?: string;
  csv_url?: string;
  fetch_constituents_now?: boolean;
  experimental_opt_in?: boolean;
}) =>
  apiFetch<NseSwingIndexAddResult>(`${BASE}/universe/indices/add`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const enableNseSwingUniverseIndex = (indexCode: string, fetchNow = true, experimentalOptIn = false) =>
  apiFetch<NseSwingIndexAddResult>(
    `${BASE}/universe/indices/${encodeURIComponent(indexCode)}/enable?fetch_constituents_now=${fetchNow ? 'true' : 'false'}&experimental_opt_in=${experimentalOptIn ? 'true' : 'false'}`,
    { method: 'POST' }
  );

export const removeNseSwingUniverseIndex = (indexCode: string) =>
  apiFetch<NseSwingIndexRemoveResult>(`${BASE}/universe/indices/${encodeURIComponent(indexCode)}`, {
    method: 'DELETE',
  });

export const getNseSwingIngestionHealth = () =>
  apiFetch<NseSwingIngestionHealth>(`${BASE}/ingestion/health`);

export const listNseSwingIngestionRuns = (page = 1, pageSize = 15) =>
  apiFetch<{ total: number; page: number; page_size: number; items: NseSwingIngestionRunItem[] }>(
    `${BASE}/ingestion/runs?page=${page}&page_size=${pageSize}`
  );

export const triggerNseSwingIngestion = async (payload: {
  run_type: string;
  target_trade_date?: string | null;
  window_sessions?: number;
  delivery_days?: number;
  dry_run?: boolean;
  force_new?: boolean;
}) => {
  const res = await apiFetch<Record<string, any>>(`${BASE}/ingestion/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidateAfterIngestion();
  return res;
};

export const listNseSwingDataQuality = (
  page = 1,
  pageSize = 60,
  params?: { severity?: string; lifecycle_status?: string; include_historical?: boolean }
) => {
  const p = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (params?.severity) p.set('severity', params.severity);
  if (params?.lifecycle_status) p.set('lifecycle_status', params.lifecycle_status);
  if (params?.include_historical === false) p.set('include_historical', 'false');
  return apiFetch<{
    total: number;
    lifecycle_counts?: Record<string, number>;
    current_unresolved_count?: number;
    active_count?: number;
    blocking_count?: number;
    quarantined_count?: number;
    historical_count?: number;
    items: NseSwingDataQualityEvent[];
  }>(`${BASE}/ingestion/data-quality?${p}`);
};

export const getLatestNseSwingScan = () =>
  apiFetch<{ has_scan: boolean; scan: NseSwingScanSummary | null; freshness?: MarketDataFreshnessSnapshot }>(`${BASE}/scans/latest`);

export const getNseSwingScanById = (runId: string) =>
  apiFetch<NseSwingScanSummary>(`${BASE}/scans/${encodeURIComponent(runId)}`);

export const listNseSwingScans = (page = 1, pageSize = 25) =>
  apiFetch<{ total: number; items: NseSwingScanSummary[] }>(`${BASE}/scans?page=${page}&page_size=${pageSize}`);

export const triggerNseSwingScan = async (payload: {
  trade_date?: string | null;
  reference_capital?: number;
  risk_per_trade_pct?: number;
  sync_execute?: boolean;
  auto_ingest_if_behind?: boolean;
  force_reingest?: boolean;
  sync_platform_phases?: boolean;
}) => {
  const res = await apiFetch<any>(`${BASE}/scans/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidateAfterScan();
  return res;
};

export const getNseSwingScanLedger = (
  runId: string,
  params: {
    page?: number;
    page_size?: number;
    state?: string;
    index_code?: string;
    breakout_type?: string;
    min_score?: number;
    rule_id?: string;
    search?: string;
    sort_by?: string;
    sort_dir?: 'asc' | 'desc';
  } = {}
) => {
  const qs = new URLSearchParams();
  if (params.page) qs.set('page', String(params.page));
  if (params.page_size) qs.set('page_size', String(params.page_size));
  if (params.state) qs.set('state', params.state);
  if (params.index_code) qs.set('index_code', params.index_code);
  if (params.breakout_type) qs.set('breakout_type', params.breakout_type);
  if (params.min_score != null) qs.set('min_score', String(params.min_score));
  if (params.rule_id) qs.set('rule_id', params.rule_id);
  if (params.search) qs.set('search', params.search);
  if (params.sort_by) qs.set('sort_by', params.sort_by);
  if (params.sort_dir) qs.set('sort_dir', params.sort_dir);
  return apiFetch<{ run_id: string; total: number; page: number; page_size: number; items: NseSwingLedgerRow[] }>(
    `${BASE}/scans/${encodeURIComponent(runId)}/ledger?${qs}`
  );
};

export const STOCK_DETAIL_SCHEMA_VERSION = '2wv2';
export const STOCK_INTEL_SCHEMA_VERSION = 'p4v1';

export const getNseSwingStockDetail = (runId: string, symbol: string) =>
  apiFetch<NseSwingStockDetailResponse>(
    `${BASE}/scans/${encodeURIComponent(runId)}/stock/${encodeURIComponent(symbol)}?v=${STOCK_DETAIL_SCHEMA_VERSION}`
  );

export const getNseSwingRejections = (
  runId: string,
  params: { page?: number; page_size?: number; rule_id?: string; state?: string; search?: string } = {}
) => {
  const qs = new URLSearchParams();
  if (params.page) qs.set('page', String(params.page));
  if (params.page_size) qs.set('page_size', String(params.page_size));
  if (params.rule_id) qs.set('rule_id', params.rule_id);
  if (params.state) qs.set('state', params.state);
  if (params.search) qs.set('search', params.search);
  return apiFetch<{
    run_id: string;
    total: number;
    universe_total_stocks?: number;
    unique_excluded_stocks?: number;
    unique_rejected_stocks?: number;
    unique_blocked_stocks?: number;
    unique_data_incomplete_stocks?: number;
    provisional_pending_research_count?: number;
    watchlist_count?: number;
    cleared_candidate_count?: number;
    state_breakdown?: Record<string, number>;
    full_universe_state_counts?: Record<string, number>;
    total_failed_rule_evaluations?: number;
    universe_failed_rule_evaluations?: number;
    rule_frequency: Record<string, number>;
    items: Array<{
      symbol: string;
      company_name: string;
      index_memberships: string[];
      state: string;
      score: number;
      data_coverage_pct: number;
      decision_summary: string;
      reasons: Array<{
        rule_id: string;
        category: string;
        severity: string;
        observed_value: string | null;
        threshold_value: string | null;
        unit: string | null;
        message: string;
        reconsider_when: string;
      }>;
    }>;
  }>(`${BASE}/scans/${encodeURIComponent(runId)}/rejections?${qs}`);
};

export const getNseSwingExportCsvUrl = (runId: string, rejectionsOnly = false) =>
  `${BASE}/scans/${encodeURIComponent(runId)}/export.csv?rejections_only=${rejectionsOnly}`;

export const listNseSwingPlans = (runId?: string) =>
  apiFetch<{ execution_mode: string; count: number; items: NseSwingTradePlan[] }>(
    `${BASE}/plans${runId ? `?run_id=${encodeURIComponent(runId)}` : ''}`
  );

export const listNseSwingPaperTrades = () =>
  apiFetch<{
    execution_mode: string;
    open_count: number;
    max_concurrent_positions: number;
    open_risk_inr: number;
    realized_net_pnl_inr: number;
    items: NseSwingPaperTrade[];
  }>(`${BASE}/paper/trades`);

export const enterNseSwingPaperTrade = async (planId: string, observedFillPrice?: number) => {
  const res = await apiFetch<NseSwingPaperTrade>(`${BASE}/paper/enter`, {
    method: 'POST',
    body: JSON.stringify({ plan_id: planId, observed_fill_price: observedFillPrice }),
  });
  nseSwingQueryCache.invalidatePaperTrading();
  return res;
};

export const closeNseSwingPaperTrade = async (paperTradeId: string, exitPrice: number, exitReason = 'MANUAL_PAPER_EXIT') => {
  const res = await apiFetch<NseSwingPaperTrade>(`${BASE}/paper/trades/${encodeURIComponent(paperTradeId)}/close`, {
    method: 'POST',
    body: JSON.stringify({ exit_price: exitPrice, exit_reason: exitReason }),
  });
  nseSwingQueryCache.invalidatePaperTrading();
  return res;
};

export const runNseSwingBacktest = async (payload: {
  start_date: string;
  end_date: string;
  initial_capital: number;
  risk_per_trade_pct: number;
  exit_target_mode: 'target_1' | 'target_2';
  slippage_bps: number;
}) => {
  const res = await apiFetch<NseSwingBacktestReport>(`${BASE}/backtests/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidateBacktests();
  return res;
};

export const listNseSwingBacktests = () =>
  apiFetch<{ count: number; items: Array<Record<string, any>> }>(`${BASE}/backtests`);

export const getNseSwingBacktestDetail = (backtestId: string) =>
  apiFetch<NseSwingBacktestReport>(`${BASE}/backtests/${encodeURIComponent(backtestId)}`);

export const getNseSwingBacktest = (backtestId: string) =>
  apiFetch<NseSwingBacktestReport>(`${BASE}/backtests/${encodeURIComponent(backtestId)}`);

// =============================================================================
// Rejection-Funnel Audit & Non-Destructive Sensitivity
// =============================================================================

export const getNseSwingRejectionFunnel = (runId: string) =>
  apiFetch<RejectionFunnelResponse>(`${BASE}/scans/${encodeURIComponent(runId)}/rejection-funnel`);

export const runNseSwingSensitivityAudit = (runId: string) =>
  apiFetch<SensitivityAuditResponse>(`${BASE}/scans/${encodeURIComponent(runId)}/sensitivity-audit`, {
    method: 'POST',
  });

// =============================================================================
// My Swing Workspace (Watchlist, Paper & Manual External Portfolio, Alerts)
// =============================================================================

export const listWorkspaceWatchlist = (params: { status?: string; priority?: string; search?: string; allow_live_quotes?: boolean } = {}) => {
  const qs = new URLSearchParams();
  if (params.status) qs.set('status', params.status);
  if (params.priority) qs.set('priority', params.priority);
  if (params.search) qs.set('search', params.search);
  if (params.allow_live_quotes) qs.set('allow_live_quotes', 'true');
  return apiFetch<{ total: number; stop_monitoring_status: string; items: WatchlistItem[] }>(
    `${BASE}/workspace/watchlist${qs.toString() ? `?${qs}` : ''}`
  );
};

export const addWorkspaceWatchlist = async (payload: {
  symbol: string;
  scan_run_id?: string | null;
  intended_entry_trigger?: number | null;
  invalidation_level?: number | null;
  priority?: 'HIGH' | 'MEDIUM' | 'LOW';
  status?: string;
  user_notes?: string;
}) => {
  const res = await apiFetch<WatchlistItem>(`${BASE}/workspace/watchlist`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidateWatchlist();
  return res;
};

export const patchWorkspaceWatchlist = async (
  itemId: string,
  payload: { status?: string; priority?: 'HIGH' | 'MEDIUM' | 'LOW'; user_notes?: string; intended_entry_trigger?: number; invalidation_level?: number }
) => {
  const res = await apiFetch<WatchlistItem>(`${BASE}/workspace/watchlist/${encodeURIComponent(itemId)}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidateWatchlist();
  return res;
};

export const deleteWorkspaceWatchlist = async (itemId: string) => {
  const res = await apiFetch<{ deleted: boolean; id: string; symbol: string }>(`${BASE}/workspace/watchlist/${encodeURIComponent(itemId)}`, {
    method: 'DELETE',
  });
  nseSwingQueryCache.invalidateWatchlist();
  return res;
};

export const promoteWorkspaceWatchlist = async (
  itemId: string,
  payload: {
    holding_type: 'PAPER_POSITION' | 'MANUALLY_RECORDED_EXTERNAL_HOLDING';
    entry_price: number;
    initial_qty: number;
    structural_stop: number;
    target_1: number;
    target_2: number;
    entry_date?: string;
    entry_charges_inr?: number;
    notes?: string;
  }
) => {
  const res = await apiFetch<{ watchlist_item_id: string; holding: PortfolioHoldingIntelligence }>(
    `${BASE}/workspace/watchlist/${encodeURIComponent(itemId)}/promote`,
    { method: 'POST', body: JSON.stringify(payload) }
  );
  nseSwingQueryCache.invalidateWatchlist();
  nseSwingQueryCache.invalidatePortfolio();
  return res;
};

export const getWorkspacePortfolio = (params: { allow_live_quotes?: boolean; symbol?: string } = {}) => {
  const qs = new URLSearchParams();
  if (params.allow_live_quotes) qs.set('allow_live_quotes', 'true');
  if (params.symbol) qs.set('symbol', params.symbol);
  return apiFetch<PortfolioIntelligenceResponse>(
    `${BASE}/workspace/portfolio${qs.toString() ? `?${qs}` : ''}`
  );
};

export const createWorkspaceHolding = async (payload: {
  symbol: string;
  holding_type: 'PAPER_POSITION' | 'MANUALLY_RECORDED_EXTERNAL_HOLDING';
  entry_price: number;
  initial_qty: number;
  structural_stop: number;
  target_1: number;
  target_2: number;
  entry_date?: string;
  entry_charges_inr?: number;
  breakout_type?: string | null;
  breakout_level?: number | null;
  strategy_thesis?: string;
  scan_run_id?: string | null;
  notes?: string;
}) => {
  const res = await apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidatePortfolio();
  return res;
};

export const partialExitWorkspaceHolding = async (
  holdingId: string,
  payload: { exit_qty: number; exit_price: number; exit_date?: string; exit_charges_inr?: number; reason?: string }
) => {
  const res = await apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}/partial-exit`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidatePortfolio();
  return res;
};

export const addWorkspaceHolding = async (
  holdingId: string,
  payload: { add_qty: number; add_price: number; add_date?: string; charges_inr?: number; reason?: string }
) => {
  const res = await apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}/add`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidatePortfolio();
  return res;
};

export const updateWorkspaceHoldingStop = async (holdingId: string, payload: { new_stop: number; reason?: string }) => {
  const res = await apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}/stop`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidatePortfolio();
  return res;
};

export const deleteWorkspaceHolding = async (holdingId: string) => {
  const res = await apiFetch<{ deleted: boolean; id: string; symbol: string }>(
    `${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}`,
    { method: 'DELETE' }
  );
  nseSwingQueryCache.invalidatePortfolio();
  return res;
};

export const listWorkspaceAlerts = (status?: string) =>
  apiFetch<{ total: number; active_count: number; urgent_active_count: number; items: WorkspaceAlert[] }>(
    `${BASE}/workspace/alerts${status ? `?status=${encodeURIComponent(status)}` : ''}`
  );

export const evaluateWorkspaceAlerts = async (payload: { allow_live_quotes?: boolean; price_overrides?: Record<string, number>; as_of_date?: string } = {}) => {
  const res = await apiFetch<{
    evaluated_date: string;
    created_count: number;
    deduplicated_existing_count: number;
    stop_monitoring_status: string;
    total: number;
    active_count: number;
    urgent_active_count: number;
    items: WorkspaceAlert[];
  }>(`${BASE}/workspace/alerts/evaluate`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  nseSwingQueryCache.invalidateAlerts();
  return res;
};

export const acknowledgeWorkspaceAlert = async (alertId: string) => {
  const res = await apiFetch<WorkspaceAlert>(`${BASE}/workspace/alerts/${encodeURIComponent(alertId)}/acknowledge`, { method: 'POST' });
  nseSwingQueryCache.invalidateAlerts();
  return res;
};

export const resolveWorkspaceAlert = async (alertId: string) => {
  const res = await apiFetch<WorkspaceAlert>(`${BASE}/workspace/alerts/${encodeURIComponent(alertId)}/resolve`, { method: 'POST' });
  nseSwingQueryCache.invalidateAlerts();
  return res;
};

export const getWorkspaceDailyActionPlan = (allowLiveQuotes = false) =>
  apiFetch<DailyActionPlanResponse>(`${BASE}/workspace/daily-action-plan${allowLiveQuotes ? '?allow_live_quotes=true' : ''}`);

// =============================================================================
// Pattern Intelligence (72 Entries) & Event-Response Learning (412 Entries)
// =============================================================================

export const getStockPatternEventIntel = (symbol: string, scanId?: string) => {
  const qs = new URLSearchParams();
  if (scanId) qs.set('scan_id', scanId);
  qs.set('v', STOCK_INTEL_SCHEMA_VERSION);
  return apiFetch<StockPatternEventIntelResponse>(
    `${BASE}/intel/stock/${encodeURIComponent(symbol.toUpperCase())}?${qs.toString()}`
  );
};

export const getStockMultiRangeChart = (symbol: string, range: ChartRangeKey, scanId?: string) => {
  const qs = new URLSearchParams();
  qs.set('range', range);
  if (scanId) qs.set('scan_id', scanId);
  qs.set('v', STOCK_INTEL_SCHEMA_VERSION);
  return apiFetch<StockMultiRangeChartResponse>(
    `${BASE}/intel/stock/${encodeURIComponent(symbol.toUpperCase())}/chart?${qs.toString()}`
  );
};

export const getPatternEventCoverage = (scanId?: string) =>
  apiFetch<Record<string, any>>(
    `${BASE}/intel/coverage${scanId ? `?scan_id=${encodeURIComponent(scanId)}` : ''}`
  );

export const getPatternEventCatalogues = () =>
  apiFetch<Record<string, any>>(`${BASE}/intel/catalogues`);

// =============================================================================
// Quantitative Research Lab (356k Stock-Day Deciles, Regime, Cost-Drag, Registry & Forward Holdout)
// =============================================================================

export const getQuantLabOverview = () =>
  apiFetch<QuantLabOverview>(`${BASE}/quant-lab/overview`);

export const getQuantLabDeciles = (horizon: 1 | 3 | 5 = 5, entryBasis: 'CLOSE_TO_CLOSE' | 'NEXT_OPEN_TO_CLOSE' = 'CLOSE_TO_CLOSE', group = 'ALL') =>
  apiFetch<{ experiment_id: string | null; horizon: number; entry_basis: string; count: number; rows: QuantDecileRow[] }>(
    `${BASE}/quant-lab/deciles?horizon=${horizon}&entry_basis=${encodeURIComponent(entryBasis)}&group=${encodeURIComponent(group)}`
  );

export const getQuantLabRegimeMatrix = () =>
  apiFetch<{ experiment_id: string | null; india_vix_note?: string; rows: QuantRegimeRow[] }>(`${BASE}/quant-lab/regime-matrix`);

export const getQuantLabCostDrag = () =>
  apiFetch<QuantCostDragMatrix>(`${BASE}/quant-lab/cost-drag`);

export const getQuantLabHypotheses = () =>
  apiFetch<{ count: number; immutable_policy: string; rows: QuantHypothesisItem[] }>(`${BASE}/quant-lab/hypotheses`);

export const getQuantLabParityAudit = () =>
  apiFetch<QuantParityAudit>(`${BASE}/quant-lab/parity-audit`);

export const getQuantLabForwardLog = (params?: { decile?: number | null; page?: number; pageSize?: number }) => {
  const sp = new URLSearchParams();
  if (params?.decile != null) sp.set('decile', String(params.decile));
  if (params?.page) sp.set('page', String(params.page));
  if (params?.pageSize) sp.set('page_size', String(params.pageSize));
  const qs = sp.toString();
  return apiFetch<{ frozen_holdout_start: string; total: number; page: number; page_size: number; rows: QuantForwardLogRow[] }>(
    `${BASE}/quant-lab/forward-log${qs ? `?${qs}` : ''}`
  );
};

export const postQuantLabSnapshotForwardLog = () =>
  apiFetch<Record<string, any>>(`${BASE}/quant-lab/forward-log/snapshot`, { method: 'POST' });

export const getQuantLabDeliveryCoverage = () =>
  apiFetch<QuantDeliveryCoverageResponse>(`${BASE}/quant-lab/delivery-coverage`);

export const getIntelClassificationAuditV32 = () =>
  apiFetch<IntelClassificationV32Audit>(`${BASE}/intel/audit/classification-v32`);

export const getQuantLabTrackDIntegrity = () =>
  apiFetch<QuantTrackDIntegrityResponse>(`${BASE}/quant-lab/track-d-integrity`);

export const getQuantLabTrackESwing = () =>
  apiFetch<QuantTrackESwingResponse>(`${BASE}/quant-lab/track-e-swing`);

// =============================================================================
// Quant Research Factory (Append-Only Paper Sandbox inside Backtest Lab)
// =============================================================================

export const getRfOverview = () =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/overview`, { forceRefresh: true });

export const postRfRunAudit = () =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/audit`, { method: 'POST' });

export const postRfRunStage0 = () =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/stage0/run`, { method: 'POST' });

export const getRfFeatures = (family?: string, role?: string) => {
  const sp = new URLSearchParams();
  if (family && family !== 'ALL') sp.set('family', family);
  if (role && role !== 'ALL') sp.set('role', role);
  const qs = sp.toString();
  return apiFetch<{ total: number; items: any[] }>(`${BASE}/research-factory/features${qs ? `?${qs}` : ''}`, { forceRefresh: true });
};

export const postRfRunStage1 = (payload: { broker_profile: 'ZERODHA' | 'UPSTOX'; horizon_override?: number; feature_codes?: string[] }) =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/stage1/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const postRfRunZoo = (payload: { broker_profile: 'ZERODHA' | 'UPSTOX' }) =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/stage2/zoo/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const postRfRunCombinations = (payload: { broker_profile: 'ZERODHA' | 'UPSTOX' }) =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/stage3/combinations/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const postRfCustomThresholdGrid = (payload: {
  buy_drop_pct: number;
  sell_rise_pct: number;
  anchor_mode: string;
  trend_filter: string;
  max_tranches_per_symbol: number;
  max_total_tranches: number;
  max_hold_sessions?: number;
  stop_loss_pct?: number | null;
  broker_profile: 'ZERODHA' | 'UPSTOX';
}) =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/custom/threshold-grid/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const listRfExperiments = (params?: {
  kind?: string;
  verdict?: string;
  family?: string;
  scope_category?: string;
  include_out_of_scope?: boolean;
  page?: number;
  page_size?: number;
}) => {
  const sp = new URLSearchParams();
  if (params?.kind && params.kind !== 'ALL') sp.set('kind', params.kind);
  if (params?.verdict && params.verdict !== 'ALL') sp.set('verdict', params.verdict);
  if (params?.family && params.family !== 'ALL') sp.set('family', params.family);
  if (params?.scope_category && params.scope_category !== 'ALL') sp.set('scope_category', params.scope_category);
  if (params?.include_out_of_scope) sp.set('include_out_of_scope', 'true');
  if (params?.page) sp.set('page', String(params.page));
  if (params?.page_size) sp.set('page_size', String(params.page_size));
  const qs = sp.toString();
  return apiFetch<{ total: number; page: number; page_size: number; items: any[] }>(
    `${BASE}/research-factory/experiments${qs ? `?${qs}` : ''}`,
    { forceRefresh: true }
  );
};

export const getRfExperimentDetail = (experimentId: string) =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/experiments/${encodeURIComponent(experimentId)}`, { forceRefresh: true });

export const getRfIdeas = () =>
  apiFetch<{ total: number; items: any[] }>(`${BASE}/research-factory/ideas`, { forceRefresh: true });

export const postRfSubmitIdea = (payload: {
  title: string;
  hypothesis_text: string;
  economic_rationale?: string;
  strategy_family?: string;
  intended_entry_rule?: string;
  intended_exit_rule?: string;
  max_holding_sessions?: number;
  expected_effect?: string;
  validation_method?: string;
}) =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/ideas`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const postRfAiCycle = () =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/ai/research-cycle`, { method: 'POST' });

export const getRfE2EntryStudies = () =>
  apiFetch<{ total: number; items: any[] }>(`${BASE}/research-factory/e2/entry-studies`, { forceRefresh: true });

export const getRfE26IntegrityAudit = () =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/e26/integrity-audit`, { forceRefresh: true });

export const getRfE30Readiness = () =>
  apiFetch<Record<string, any>>(`${BASE}/research-factory/e30/readiness`, { forceRefresh: true });
