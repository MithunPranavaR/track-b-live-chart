import type {
  BacktestRun,
  BacktestRunRequest,
  BacktestSummary,
  BatchBacktestRequest,
  DataCoverage,
  HealthResponse,
  HistoryResponse,
  Instrument,
  Interval,
  LevelsResponse,
  SensitivityResult,
  Strategy,
  StrategyCreateInput,
  WalkForwardResult,
} from '../types/market';

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...options,
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      ...(options?.headers || {}),
    },
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Keep status-based message if response isn't JSON.
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export const getHealth = (signal?: AbortSignal) => request<HealthResponse>('/api/health', { signal });
export const getInstruments = (signal?: AbortSignal) => request<Instrument[]>('/api/instruments', { signal });

export interface HistoryQueryOptions {
  startDate?: string;
  endDate?: string;
  adjustCorporateActions?: boolean;
  caAsOfDate?: string;
}

export function getHistory(
  instrumentKey: string,
  interval: Interval,
  sessionDate?: string,
  rangeDays?: number,
  signal?: AbortSignal,
  options?: HistoryQueryOptions,
) {
  const params = new URLSearchParams({ instrument_key: instrumentKey, interval });
  if (sessionDate) params.set('session_date', sessionDate);
  if (rangeDays) params.set('range_days', rangeDays.toString());
  if (options?.startDate) params.set('start_date', options.startDate);
  if (options?.endDate) params.set('end_date', options.endDate);
  if (options?.adjustCorporateActions) params.set('adjust_corporate_actions', 'true');
  if (options?.caAsOfDate) params.set('ca_as_of_date', options.caAsOfDate);
  return request<HistoryResponse>(`/api/chart/history?${params.toString()}`, { signal });
}

export function getLevels(instrumentKey: string, sessionDate?: string, signal?: AbortSignal) {
  const params = new URLSearchParams({ instrument_key: instrumentKey });
  if (sessionDate) params.set('session_date', sessionDate);
  return request<LevelsResponse>(`/api/chart/levels?${params.toString()}`, { signal });
}

export function connectMarketSocket(instrumentKey: string, interval: Interval): WebSocket {
  const isDevPort = window.location.port === '5173';
  const host = isDevPort ? '127.0.0.1:8000' : window.location.host;
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const params = new URLSearchParams({ instrument_key: instrumentKey, interval });
  return new WebSocket(`${protocol}//${host}/ws/market?${params.toString()}`);
}

// ============================================================================
// Strategy Lab API
// ============================================================================

export const getStrategies = (signal?: AbortSignal) =>
  request<Strategy[]>('/api/strategies', { signal });

export const getStrategy = (id: string, signal?: AbortSignal) =>
  request<Strategy>(`/api/strategies/${id}`, { signal });

export const createStrategy = (input: StrategyCreateInput, signal?: AbortSignal) =>
  request<Strategy>('/api/strategies', {
    method: 'POST',
    body: JSON.stringify(input),
    signal,
  });

export const updateStrategy = (id: string, updates: Partial<StrategyCreateInput>, signal?: AbortSignal) =>
  request<Strategy>(`/api/strategies/${id}`, {
    method: 'PUT',
    body: JSON.stringify(updates),
    signal,
  });

export const deleteStrategy = (id: string, signal?: AbortSignal) =>
  request<{ status: string; deleted: boolean }>(`/api/strategies/${id}`, {
    method: 'DELETE',
    signal,
  });

// ============================================================================
// Backtesting API
// ============================================================================

export const runBacktest = (req: BacktestRunRequest, signal?: AbortSignal) =>
  request<BacktestRun>('/api/backtest/run', {
    method: 'POST',
    body: JSON.stringify(req),
    signal,
  });

export const runParallelBacktest = (req: BatchBacktestRequest, signal?: AbortSignal) =>
  request<BacktestRun[]>('/api/backtest/parallel', {
    method: 'POST',
    body: JSON.stringify(req),
    signal,
  });

export const getBacktestRuns = (strategyId?: string, signal?: AbortSignal, limit: number = 5000) => {
  const params = new URLSearchParams();
  if (strategyId) params.set('strategy_id', strategyId);
  params.set('limit', limit.toString());
  return request<BacktestSummary[]>(`/api/backtest/runs?${params.toString()}`, { signal });
};

export const getBacktestRun = (runId: string, signal?: AbortSignal) =>
  request<BacktestRun>(`/api/backtest/runs/${runId}`, { signal });

export const getBacktestCsvExportUrl = (runId: string) => `/api/backtest/runs/${runId}/export`;

export const runSensitivitySweep = (sweepRequest: any, signal?: AbortSignal) =>
  request<SensitivityResult>('/api/backtest/sensitivity', {
    method: 'POST',
    body: JSON.stringify(sweepRequest),
    signal,
  });

export const runWalkForwardTest = (walkForwardRequest: any, signal?: AbortSignal) =>
  request<WalkForwardResult>('/api/backtest/walk-forward', {
    method: 'POST',
    body: JSON.stringify(walkForwardRequest),
    signal,
  });

export const getDataCoverage = (instrumentKey: string, interval: Interval, signal?: AbortSignal) => {
  const params = new URLSearchParams({ instrument_key: instrumentKey, interval });
  return request<DataCoverage>(`/api/data/coverage?${params.toString()}`, { signal });
};
