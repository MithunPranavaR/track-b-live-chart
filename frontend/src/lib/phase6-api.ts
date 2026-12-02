// Phase 6 Unified `/api/v1` Client — Strictly Paper-Only, Zero Secrets in Frontend.

async function v1Fetch<T>(url: string, options?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    ...options,
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      ...(options?.headers || {}),
    },
  });
  if (!resp.ok) {
    let detail = `API v1 request failed (${resp.status})`;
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

export const getV1SystemHealth = () => v1Fetch<any>('/api/v1/system/health');
export const getV1DataHealth = () => v1Fetch<any>('/api/v1/data/health');
export const getV1Configurations = () => v1Fetch<any>('/api/v1/configurations');
export const getV1PaperPortfolio = () => v1Fetch<any>('/api/v1/paper/portfolio');

export const getV1Scans = (limit = 30, offset = 0) =>
  v1Fetch<any>(`/api/v1/scans?limit=${limit}&offset=${offset}`);

export const getV1ScanExportCsvUrl = (runId: string) =>
  `/api/v1/scans/${encodeURIComponent(runId)}/export.csv`;

export const retryV1FailedPartitions = (runId: string, reason: string, actor = 'UI_OPERATOR') =>
  v1Fetch<any>(`/api/v1/scans/${encodeURIComponent(runId)}/retry-failed-partitions`, {
    method: 'POST',
    headers: { 'X-Actor': actor, 'X-Actor-Role': 'OPERATOR' },
    body: JSON.stringify({ reason }),
  });

export const getV1Backtests = (limit = 30, offset = 0) =>
  v1Fetch<any>(`/api/v1/backtests?limit=${limit}&offset=${offset}`);

export const getV1BacktestDetail = (runId: string) =>
  v1Fetch<any>(`/api/v1/backtests/${encodeURIComponent(runId)}`);

export const getV1BacktestEquity = (runId: string) =>
  v1Fetch<any>(`/api/v1/backtests/${encodeURIComponent(runId)}/equity`);

export const getV1AuditLog = (limit = 50, offset = 0) =>
  v1Fetch<any>(`/api/v1/audit?limit=${limit}&offset=${offset}`, {
    headers: { 'X-Actor-Role': 'OPERATOR' },
  });
