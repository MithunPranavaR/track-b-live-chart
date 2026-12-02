import type {
  AllocationResult,
  PaperOrder,
  PaperPortfolioSummary,
  PortfolioConfig,
  ScanResult,
  SelectedAllocation,
  StockCandle,
  StockInstrument,
  SwingBacktestResult,
  SwingIndicatorsResponse,
  SwingSignal,
  SwingStrategy,
  SwingUniverse,
  SwingWatchlist,
} from '../types/swing';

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
      // fallback
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

// 1. Universes & Instruments
export const getSwingUniverses = () => request<SwingUniverse[]>('/api/swing/universes');

export const searchSwingInstruments = (query: string, limit: number = 30) =>
  request<StockInstrument[]>(`/api/swing/instruments?q=${encodeURIComponent(query)}&limit=${limit}`);

export const getSwingWatchlists = () => request<SwingWatchlist[]>('/api/swing/watchlists');

export const createSwingWatchlist = (payload: { id: string; name: string; description?: string; symbols?: string[] }) =>
  request<SwingWatchlist>('/api/swing/watchlists', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const addSymbolToWatchlist = (watchlistId: string, symbol: string) =>
  request<{ status: string }>(`/api/swing/watchlists/${watchlistId}/symbols?symbol=${encodeURIComponent(symbol)}`, {
    method: 'POST',
  });

export const removeSymbolFromWatchlist = (watchlistId: string, symbol: string) =>
  request<{ status: string }>(`/api/swing/watchlists/${watchlistId}/symbols/${symbol}`, {
    method: 'DELETE',
  });

// 2. Market Data & Indicators
export const getStockCandles = (instrumentKey: string, interval: '1d' | '1w' | '1M' = '1d', lookbackDays: number = 400) =>
  request<{ instrument_key: string; interval: string; candles: StockCandle[] }>(
    `/api/swing/stocks/${encodeURIComponent(instrumentKey)}/candles?interval=${interval}&lookback_days=${lookbackDays}`
  );

export const getStockIndicators = (instrumentKey: string, lookbackDays: number = 400) =>
  request<SwingIndicatorsResponse>(
    `/api/swing/stocks/${encodeURIComponent(instrumentKey)}/indicators?lookback_days=${lookbackDays}`
  );

// 3. Strategies & Scanner
export const getSwingStrategies = () => request<SwingStrategy[]>('/api/swing/strategies');

export const runSwingScan = (payload: {
  universe: string;
  strategy_ids?: string[];
  min_score?: number;
  min_price?: number;
  max_price?: number;
}) =>
  request<ScanResult>('/api/swing/scans/run', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const getRecentSwingScans = (limit: number = 10) =>
  request<ScanResult[]>(`/api/swing/scans/recent?limit=${limit}`);

// 4. Backtesting
export const runSwingBacktest = (payload: {
  strategy_id?: string;
  strategy_ids?: string[];
  symbol?: string;
  symbols?: string[];
  universe?: string;
  start_date: string;
  end_date: string;
  initial_capital?: number;
  sizing_mode?: string;
  sizing_value?: number;
  risk_per_trade_pct?: number;
  max_open_positions?: number;
  max_allocation_per_stock_pct?: number;
  max_holding_bars?: number;
  target_rr?: number;
  target_profit_pct?: number;
  stop_loss_pct?: number;
  slippage_pct?: number;
  broker_profile?: string;
  timeframe?: string;
}) =>
  request<SwingBacktestResult>('/api/swing/backtests/run', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const listSwingBacktests = (limit: number = 50) =>
  request<any[]>(`/api/swing/backtests?limit=${limit}`);

export const getSwingBacktestDetail = (runId: string) =>
  request<SwingBacktestResult>(`/api/swing/backtests/${runId}`);

// 5. Paper Portfolio & Orders
export const getSwingPortfolio = () => request<PaperPortfolioSummary>('/api/swing/portfolio');

export const placePaperOrder = (payload: {
  symbol: string;
  instrument_key: string;
  action: 'BUY' | 'SELL';
  quantity: number;
  requested_price: number;
  stop_loss?: number;
  target_price?: number;
  strategy_id?: string;
  notes?: string;
}) =>
  request<PaperOrder>('/api/swing/paper-orders', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const closePaperPosition = (positionId: string, exitPrice: number, exitReason: string = 'MANUAL_EXIT', notes: string = '') =>
  request<any>(`/api/swing/paper-positions/${positionId}/exit`, {
    method: 'POST',
    body: JSON.stringify({ position_id: positionId, exit_price: exitPrice, exit_reason: exitReason, notes }),
  });

export const updateTrailingStop = (positionId: string, newStopPrice: number) =>
  request<{ status: string }>(`/api/swing/paper-positions/${positionId}/trailing-stop`, {
    method: 'POST',
    body: JSON.stringify({ position_id: positionId, new_stop_price: newStopPrice }),
  });

export const getSwingJournal = () => request<any[]>('/api/swing/journal');

// 6. Portfolio Configuration & Allocation Engine
export const updatePortfolioConfig = (payload: Partial<PortfolioConfig>) =>
  request<PortfolioConfig>('/api/swing/portfolio/config', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const previewAllocation = (payload: {
  candidates?: SwingSignal[];
  scan_id?: string;
  config_override?: Partial<PortfolioConfig>;
}) =>
  request<AllocationResult>('/api/swing/allocator/preview', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const executeAllocation = (payload: {
  allocations: SelectedAllocation[];
}) =>
  request<{ status: string; staged_count: number; staged_orders: PaperOrder[] }>('/api/swing/allocator/execute', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

