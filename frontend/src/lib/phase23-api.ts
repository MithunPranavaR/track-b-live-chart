import type {
  Phase2StockFeaturesSnapshot,
  Phase3ExtensionsResponse,
  Phase3ResultsPage,
  Phase3RunSummary,
  Phase3StockResult,
} from '../types/phase23-screening';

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
    let detail = `Phase 2/3 API failed (${resp.status})`;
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

export const getLatestScreeningRun = () =>
  apiFetch<Phase3RunSummary>('/api/screening/runs/latest');

export const listScreeningRuns = (limit = 20, offset = 0) =>
  apiFetch<{ total: number; limit: number; offset: number; items: Phase3RunSummary[] }>(
    `/api/screening/runs?limit=${limit}&offset=${offset}`
  );

export const getScreeningRun = (runId: string) =>
  apiFetch<Phase3RunSummary>(`/api/screening/runs/${encodeURIComponent(runId)}`);

export const getScreeningRanked = (
  runId: string,
  params: {
    status?: string;
    index_code?: string;
    benchmark?: string;
    reason_code?: string;
    rs_sign?: string;
    limit?: number;
    offset?: number;
  } = {}
) => {
  const qs = new URLSearchParams();
  if (params.status) qs.set('status', params.status);
  if (params.index_code) qs.set('index_code', params.index_code);
  if (params.benchmark) qs.set('benchmark', params.benchmark);
  if (params.reason_code) qs.set('reason_code', params.reason_code);
  if (params.rs_sign) qs.set('rs_sign', params.rs_sign);
  if (params.limit != null) qs.set('limit', String(params.limit));
  if (params.offset != null) qs.set('offset', String(params.offset));
  return apiFetch<Phase3ResultsPage>(
    `/api/screening/runs/${encodeURIComponent(runId)}/ranked?${qs.toString()}`
  );
};

export const getScreeningResults = (
  runId: string,
  params: {
    status?: string;
    reason_code?: string;
    index_code?: string;
    benchmark?: string;
    score_band?: string;
    rs_sign?: string;
    search?: string;
    limit?: number;
    offset?: number;
  } = {}
) => {
  const qs = new URLSearchParams();
  if (params.status) qs.set('status', params.status);
  if (params.reason_code) qs.set('reason_code', params.reason_code);
  if (params.index_code) qs.set('index_code', params.index_code);
  if (params.benchmark) qs.set('benchmark', params.benchmark);
  if (params.score_band) qs.set('score_band', params.score_band);
  if (params.rs_sign) qs.set('rs_sign', params.rs_sign);
  if (params.search) qs.set('search', params.search);
  if (params.limit != null) qs.set('limit', String(params.limit));
  if (params.offset != null) qs.set('offset', String(params.offset));
  return apiFetch<Phase3ResultsPage>(
    `/api/screening/runs/${encodeURIComponent(runId)}/results?${qs.toString()}`
  );
};

export const getScreeningResultDetail = (runId: string, securityIdOrSymbol: string) =>
  apiFetch<Phase3StockResult>(
    `/api/screening/runs/${encodeURIComponent(runId)}/results/${encodeURIComponent(securityIdOrSymbol)}`
  );

export const getScreeningExtensions = () =>
  apiFetch<Phase3ExtensionsResponse>('/api/screening/extensions');

export const getScreeningExportCsvUrl = (runId: string, status?: string) => {
  const qs = status ? `?status=${encodeURIComponent(status)}` : '';
  return `/api/screening/runs/${encodeURIComponent(runId)}/export.csv${qs}`;
};

export const getPhase2LatestStockFeatures = (securityIdOrSymbol: string) =>
  apiFetch<Phase2StockFeaturesSnapshot>(
    `/api/stocks/${encodeURIComponent(securityIdOrSymbol)}/features/latest`
  );

export const getPhase2LatestMarketFeatures = () =>
  apiFetch<Record<string, any>>('/api/market-features/latest');
