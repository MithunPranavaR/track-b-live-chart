import type {
  DailyActionPlanResponse,
  NseSwingBacktestReport,
  NseSwingDataQualityEvent,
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
  RejectionFunnelResponse,
  SensitivityAuditResponse,
  WatchlistItem,
  WorkspaceAlert,
} from '../types/nse-swing';

const BASE = '/api/nse-swing';

async function apiFetch<T>(url: string, options?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    ...options,
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      ...(options?.headers || {}),
    },
  });
  if (!resp.ok) {
    let detail = `NSE Swing Engine API failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (typeof data?.detail === 'string') detail = data.detail;
      else if (data?.detail) detail = JSON.stringify(data.detail);
    } catch {
      // ignore parse fallback
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export const getNseSwingConfig = () => apiFetch<Record<string, any>>(`${BASE}/config`);

export const getNseSwingUniverseSummary = () =>
  apiFetch<NseSwingUniverseSummary>(`${BASE}/universe/summary`);

export const getNseSwingIngestionHealth = () =>
  apiFetch<NseSwingIngestionHealth>(`${BASE}/ingestion/health`);

export const listNseSwingIngestionRuns = (page = 1, pageSize = 15) =>
  apiFetch<{ total: number; page: number; page_size: number; items: NseSwingIngestionRunItem[] }>(
    `${BASE}/ingestion/runs?page=${page}&page_size=${pageSize}`
  );

export const triggerNseSwingIngestion = (payload: {
  run_type: string;
  target_trade_date?: string | null;
  window_sessions?: number;
  delivery_days?: number;
  dry_run?: boolean;
  force_new?: boolean;
}) =>
  apiFetch<Record<string, any>>(`${BASE}/ingestion/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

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
  apiFetch<{ has_scan: boolean; scan: NseSwingScanSummary | null }>(`${BASE}/scans/latest`);

export const getNseSwingScanById = (runId: string) =>
  apiFetch<NseSwingScanSummary>(`${BASE}/scans/${encodeURIComponent(runId)}`);

export const listNseSwingScans = (page = 1, pageSize = 25) =>
  apiFetch<{ total: number; items: NseSwingScanSummary[] }>(`${BASE}/scans?page=${page}&page_size=${pageSize}`);

export const triggerNseSwingScan = (payload: {
  trade_date?: string | null;
  reference_capital?: number;
  risk_per_trade_pct?: number;
  sync_execute?: boolean;
}) =>
  apiFetch<NseSwingScanSummary>(`${BASE}/scans/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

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

export const getNseSwingStockDetail = (runId: string, symbol: string) =>
  apiFetch<NseSwingStockDetailResponse>(
    `${BASE}/scans/${encodeURIComponent(runId)}/stock/${encodeURIComponent(symbol)}`
  );

export const getNseSwingRejections = (
  runId: string,
  params: { page?: number; page_size?: number; rule_id?: string; state?: string } = {}
) => {
  const qs = new URLSearchParams();
  if (params.page) qs.set('page', String(params.page));
  if (params.page_size) qs.set('page_size', String(params.page_size));
  if (params.rule_id) qs.set('rule_id', params.rule_id);
  if (params.state) qs.set('state', params.state);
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

export const enterNseSwingPaperTrade = (planId: string, observedFillPrice?: number) =>
  apiFetch<NseSwingPaperTrade>(`${BASE}/paper/enter`, {
    method: 'POST',
    body: JSON.stringify({ plan_id: planId, observed_fill_price: observedFillPrice }),
  });

export const closeNseSwingPaperTrade = (paperTradeId: string, exitPrice: number, exitReason = 'MANUAL_PAPER_EXIT') =>
  apiFetch<NseSwingPaperTrade>(`${BASE}/paper/trades/${encodeURIComponent(paperTradeId)}/close`, {
    method: 'POST',
    body: JSON.stringify({ exit_price: exitPrice, exit_reason: exitReason }),
  });

export const runNseSwingBacktest = (payload: {
  start_date: string;
  end_date: string;
  initial_capital: number;
  risk_per_trade_pct: number;
  exit_target_mode: 'target_1' | 'target_2';
  slippage_bps: number;
}) =>
  apiFetch<NseSwingBacktestReport>(`${BASE}/backtests/run`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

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

export const addWorkspaceWatchlist = (payload: {
  symbol: string;
  scan_run_id?: string | null;
  intended_entry_trigger?: number | null;
  invalidation_level?: number | null;
  priority?: 'HIGH' | 'MEDIUM' | 'LOW';
  status?: string;
  user_notes?: string;
}) =>
  apiFetch<WatchlistItem>(`${BASE}/workspace/watchlist`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const patchWorkspaceWatchlist = (
  itemId: string,
  payload: { status?: string; priority?: 'HIGH' | 'MEDIUM' | 'LOW'; user_notes?: string; intended_entry_trigger?: number; invalidation_level?: number }
) =>
  apiFetch<WatchlistItem>(`${BASE}/workspace/watchlist/${encodeURIComponent(itemId)}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });

export const deleteWorkspaceWatchlist = (itemId: string) =>
  apiFetch<{ deleted: boolean; id: string; symbol: string }>(`${BASE}/workspace/watchlist/${encodeURIComponent(itemId)}`, {
    method: 'DELETE',
  });

export const promoteWorkspaceWatchlist = (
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
) =>
  apiFetch<{ watchlist_item_id: string; holding: PortfolioHoldingIntelligence }>(
    `${BASE}/workspace/watchlist/${encodeURIComponent(itemId)}/promote`,
    { method: 'POST', body: JSON.stringify(payload) }
  );

export const getWorkspacePortfolio = (params: { allow_live_quotes?: boolean; symbol?: string } = {}) => {
  const qs = new URLSearchParams();
  if (params.allow_live_quotes) qs.set('allow_live_quotes', 'true');
  if (params.symbol) qs.set('symbol', params.symbol);
  return apiFetch<PortfolioIntelligenceResponse>(
    `${BASE}/workspace/portfolio${qs.toString() ? `?${qs}` : ''}`
  );
};

export const createWorkspaceHolding = (payload: {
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
}) =>
  apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const partialExitWorkspaceHolding = (
  holdingId: string,
  payload: { exit_qty: number; exit_price: number; exit_date?: string; exit_charges_inr?: number; reason?: string }
) =>
  apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}/partial-exit`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const addWorkspaceHolding = (
  holdingId: string,
  payload: { add_qty: number; add_price: number; add_date?: string; charges_inr?: number; reason?: string }
) =>
  apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}/add`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const updateWorkspaceHoldingStop = (holdingId: string, payload: { new_stop: number; reason?: string }) =>
  apiFetch<PortfolioHoldingIntelligence>(`${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}/stop`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });

export const deleteWorkspaceHolding = (holdingId: string) =>
  apiFetch<{ deleted: boolean; id: string; symbol: string }>(
    `${BASE}/workspace/portfolio/holdings/${encodeURIComponent(holdingId)}`,
    { method: 'DELETE' }
  );

export const listWorkspaceAlerts = (status?: string) =>
  apiFetch<{ total: number; active_count: number; urgent_active_count: number; items: WorkspaceAlert[] }>(
    `${BASE}/workspace/alerts${status ? `?status=${encodeURIComponent(status)}` : ''}`
  );

export const evaluateWorkspaceAlerts = (payload: { allow_live_quotes?: boolean; price_overrides?: Record<string, number>; as_of_date?: string } = {}) =>
  apiFetch<{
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

export const acknowledgeWorkspaceAlert = (alertId: string) =>
  apiFetch<WorkspaceAlert>(`${BASE}/workspace/alerts/${encodeURIComponent(alertId)}/acknowledge`, { method: 'POST' });

export const resolveWorkspaceAlert = (alertId: string) =>
  apiFetch<WorkspaceAlert>(`${BASE}/workspace/alerts/${encodeURIComponent(alertId)}/resolve`, { method: 'POST' });

export const getWorkspaceDailyActionPlan = (allowLiveQuotes = false) =>
  apiFetch<DailyActionPlanResponse>(`${BASE}/workspace/daily-action-plan${allowLiveQuotes ? '?allow_live_quotes=true' : ''}`);
