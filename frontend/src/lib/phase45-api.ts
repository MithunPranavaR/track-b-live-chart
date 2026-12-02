import type {
  Phase4ParticipantOiResponse,
  Phase4ReportsPage,
  Phase4RunCoverage,
  Phase4SourcesResponse,
  Phase4StockReportResponse,
  Phase5PerformanceResponse,
  Phase5PlanDetailResponse,
  Phase5PlansResponse,
  Phase5PortfolioSummary,
  Phase5PositionDetailResponse,
  Phase5PositionsResponse,
  Phase5TradesResponse,
} from '../types/phase45-research-trading';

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
    let detail = `API request failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (typeof data?.detail === 'string') detail = data.detail;
      else if (data?.detail) detail = JSON.stringify(data.detail);
    } catch {
      // ignore fallback
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

// =============================================================================
// Phase 4 — Research API (`/api/research`)
// =============================================================================

export const getPhase4Sources = () =>
  apiFetch<Phase4SourcesResponse>('/api/research/sources');

export const getPhase4LatestRun = () =>
  apiFetch<Phase4RunCoverage>('/api/research/runs/latest');

export const getPhase4Reports = (params: {
  session?: string;
  status?: string;
  clearance_state?: string;
  index?: string;
  fno_applicability?: string;
  search?: string;
  limit?: number;
  offset?: number;
} = {}) => {
  const qs = new URLSearchParams();
  if (params.session) qs.set('session', params.session);
  if (params.status) qs.set('status', params.status);
  if (params.clearance_state) qs.set('clearance_state', params.clearance_state);
  if (params.index) qs.set('index', params.index);
  if (params.fno_applicability) qs.set('fno_applicability', params.fno_applicability);
  if (params.search) qs.set('search', params.search);
  if (params.limit != null) qs.set('limit', String(params.limit));
  if (params.offset != null) qs.set('offset', String(params.offset));
  return apiFetch<Phase4ReportsPage>(`/api/research/reports?${qs.toString()}`);
};

export const getPhase4StockReport = (symbol: string, session?: string) => {
  const qs = session ? `?session=${encodeURIComponent(session)}` : '';
  return apiFetch<Phase4StockReportResponse>(
    `/api/research/stocks/${encodeURIComponent(symbol)}/report${qs}`
  );
};

export const getPhase4ParticipantOi = (session?: string) => {
  const qs = session ? `?session=${encodeURIComponent(session)}` : '';
  return apiFetch<Phase4ParticipantOiResponse>(`/api/research/market/participant-oi${qs}`);
};

// =============================================================================
// Phase 5 — Conditional Trade Plans & Paper-Trading Engine (`/api/trading`)
// STRICT PAPER-ONLY: ZERO LIVE BROKER ORDER ENDPOINTS EXIST.
// =============================================================================

export const getPhase5Portfolio = () =>
  apiFetch<Phase5PortfolioSummary>('/api/trading/portfolio');

export const getPhase5Plans = (params: {
  session_date?: string;
  status?: string;
  index?: string;
  sector?: string;
  limit?: number;
  offset?: number;
} = {}) => {
  const qs = new URLSearchParams();
  if (params.session_date) qs.set('session_date', params.session_date);
  if (params.status) qs.set('status', params.status);
  if (params.index) qs.set('index', params.index);
  if (params.sector) qs.set('sector', params.sector);
  if (params.limit != null) qs.set('limit', String(params.limit));
  if (params.offset != null) qs.set('offset', String(params.offset));
  return apiFetch<Phase5PlansResponse>(`/api/trading/plans?${qs.toString()}`);
};

export const getPhase5PlanDetail = (planId: string) =>
  apiFetch<Phase5PlanDetailResponse>(`/api/trading/plans/${encodeURIComponent(planId)}`);

export const cancelPhase5Plan = (planId: string, reason: string, actor = 'UI_OPERATOR') =>
  apiFetch<any>(`/api/trading/plans/${encodeURIComponent(planId)}/cancel`, {
    method: 'POST',
    headers: { 'X-Paper-Actor': actor },
    body: JSON.stringify({ reason }),
  });

export const setPhase5MonitorMode = (
  mode: string,
  reason: string,
  actor = 'UI_OPERATOR',
  feedHealthy = true
) =>
  apiFetch<any>('/api/trading/control/mode', {
    method: 'POST',
    headers: { 'X-Paper-Actor': actor },
    body: JSON.stringify({ mode, reason, feed_healthy: feedHealthy }),
  });

export const getPhase5PaperPositions = (status: 'OPEN' | 'CLOSED' | 'ALL' = 'OPEN') =>
  apiFetch<Phase5PositionsResponse>(`/api/trading/paper/positions?status=${status}`);

export const getPhase5PositionDetail = (positionId: string) =>
  apiFetch<Phase5PositionDetailResponse>(
    `/api/trading/paper/positions/${encodeURIComponent(positionId)}`
  );

export const closePhase5PaperPosition = (
  positionId: string,
  markPrice: number,
  reason: string,
  actor = 'UI_OPERATOR'
) =>
  apiFetch<any>(`/api/trading/paper/positions/${encodeURIComponent(positionId)}/close`, {
    method: 'POST',
    headers: { 'X-Paper-Actor': actor },
    body: JSON.stringify({ mark_price: markPrice, reason }),
  });

export const getPhase5PaperTrades = (result?: 'WIN' | 'LOSS') => {
  const qs = result ? `?result=${result}` : '';
  return apiFetch<Phase5TradesResponse>(`/api/trading/paper/trades${qs}`);
};

export const getPhase5PaperPerformance = (groupBy?: string) => {
  const qs = groupBy ? `?group_by=${encodeURIComponent(groupBy)}` : '';
  return apiFetch<Phase5PerformanceResponse>(`/api/trading/paper/performance${qs}`);
};
