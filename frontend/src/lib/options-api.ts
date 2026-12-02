import type {
  OptionBacktestConfig,
  OptionBacktestRun,
  OptionChainResponse,
  OptionContractsResponse,
  OptionCoverageSummary,
  OptionDataJob,
  OptionExpiriesResponse,
  OptionHistoryResponse,
  OptionUnderlyingsResponse,
} from '../types/options';

interface ApiValidationError {
  loc?: (string | number)[];
  msg?: string;
  type?: string;
}

interface ApiErrorResponse {
  detail?: string | ApiValidationError[] | Record<string, unknown>;
  message?: string;
}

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
    let detail = `Options API failed (${response.status})`;
    try {
      const errorData = (await response.json()) as ApiErrorResponse;
      if (errorData) {
        if (typeof errorData.detail === 'string') {
          detail = errorData.detail;
        } else if (Array.isArray(errorData.detail)) {
          detail = errorData.detail
            .map((err) => {
              const loc = Array.isArray(err.loc) ? err.loc.filter((x) => x !== 'body').join('.') : '';
              return `${loc ? `[${loc}] ` : ''}${err.msg || JSON.stringify(err)}`;
            })
            .join(' | ');
        } else if (errorData.detail && typeof errorData.detail === 'object') {
          detail = JSON.stringify(errorData.detail);
        } else if (typeof errorData.message === 'string') {
          detail = errorData.message;
        }
      }
    } catch {
      // fallback
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export const getOptionsUnderlyings = () =>
  request<OptionUnderlyingsResponse>('/api/options/underlyings');

export const getOptionsExpiries = (underlyingKey: string = 'NSE_INDEX|Nifty 50') =>
  request<OptionExpiriesResponse>(
    `/api/options/expiries?underlying_key=${encodeURIComponent(underlyingKey)}`
  );

export const getOptionsContracts = (
  underlyingKey: string = 'NSE_INDEX|Nifty 50',
  expiryDate?: string,
  optionType?: 'CE' | 'PE',
  forceRefresh: boolean = false
) => {
  const params = new URLSearchParams({
    underlying_key: underlyingKey,
    force_refresh: String(forceRefresh),
  });
  if (expiryDate) params.set('expiry_date', expiryDate);
  if (optionType) params.set('option_type', optionType);
  return request<OptionContractsResponse>(`/api/options/contracts?${params.toString()}`);
};

export const getExpiredOptionsContracts = (underlyingKey: string, expiryDate: string) =>
  request<OptionContractsResponse>(
    `/api/options/expired-contracts?underlying_key=${encodeURIComponent(underlyingKey)}&expiry_date=${encodeURIComponent(expiryDate)}`
  );

export const getLiveOptionChain = (
  underlyingKey: string = 'NSE_INDEX|Nifty 50',
  expiryDate?: string
) => {
  const params = new URLSearchParams({ underlying_key: underlyingKey });
  if (expiryDate) params.set('expiry_date', expiryDate);
  return request<OptionChainResponse>(`/api/options/chain?${params.toString()}`);
};

export const getOptionContractHistory = (
  instrumentKey: string,
  interval: string = '5m',
  startDate: string = '2026-10-15',
  endDate: string = '2026-11-13',
  forceRefresh: boolean = false
) => {
  const params = new URLSearchParams({
    instrument_key: instrumentKey,
    interval,
    start_date: startDate,
    end_date: endDate,
    force_refresh: String(forceRefresh),
  });
  return request<OptionHistoryResponse>(`/api/options/history?${params.toString()}`);
};

export const getOptionsDataCoverage = (underlyingKey: string = 'NSE_INDEX|Nifty 50') =>
  request<{
    coverage: OptionCoverageSummary;
    expiries: OptionExpiriesResponse;
    jobs: OptionDataJob[];
  }>(`/api/options/data/coverage?underlying_key=${encodeURIComponent(underlyingKey)}`);

export const fetchOptionsHistoricalData = (payload: {
  underlying_key: string;
  expiry_date?: string | null;
  interval: string;
  start_date: string;
  end_date: string;
  max_contracts: number;
  force_refresh: boolean;
}) =>
  request<{
    job_id: string;
    status: string;
    underlying_key: string;
    expiry_date: string | null;
    interval: string;
    contracts_fetched: number;
    candles_fetched: number;
    api_calls: number;
    errors: string[];
  }>('/api/options/data/fetch', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const runOptionsBacktest = (payload: OptionBacktestConfig) =>
  request<OptionBacktestRun>('/api/options/backtests/run', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const listOptionsBacktests = (limit: number = 50, strategyId?: string) => {
  const params = new URLSearchParams({ limit: String(limit) });
  if (strategyId) params.set('strategy_id', strategyId);
  return request<{ count: number; runs: OptionBacktestRun[] }>(
    `/api/options/backtests?${params.toString()}`
  );
};

export const getOptionsBacktestRun = (runId: string) =>
  request<OptionBacktestRun>(`/api/options/backtests/${encodeURIComponent(runId)}`);

export const getOptionsBacktestExportUrl = (runId: string) =>
  `/api/options/backtests/${encodeURIComponent(runId)}/export`;

export const compareOptionsBacktests = (configs: OptionBacktestConfig[]) =>
  request<{ count: number; comparison: OptionBacktestRun[] }>('/api/options/backtests/compare', {
    method: 'POST',
    body: JSON.stringify({ configs }),
  });

export const getOptionsChargesPreview = (params: {
  entry_premium: number;
  exit_premium: number;
  quantity: number;
  trade_date: string;
  instrument_token?: string;
}) => {
  const search = new URLSearchParams({
    entry_premium: String(params.entry_premium),
    exit_premium: String(params.exit_premium),
    quantity: String(params.quantity),
    trade_date: params.trade_date,
  });
  if (params.instrument_token) search.set('instrument_token', params.instrument_token);
  return request<{
    historical_cost_model: any;
    epoch_rates: any;
    live_upstox_brokerage_check: any;
  }>(`/api/options/charges-preview?${search.toString()}`);
};
