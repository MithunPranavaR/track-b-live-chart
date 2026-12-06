/**
 * Shared Global Frontend Query Cache for ALL 11 NSE Swing Engine Tabs (Parts D, E, F, G, H, I).
 *
 * Single authoritative client cache layer powering:
 *  - Tab 1: Daily Dashboard          - Tab 7: Exclusions & Rejection Funnel
 *  - Tab 2: Screener (Phase 2-3)     - Tab 8: Trade Plans
 *  - Tab 3: Catalysts & News (P4)    - Tab 9: Data & Universe (Ops)
 *  - Tab 4: Paper Trading (P5)       - Tab 10: Backtest Lab
 *  - Tab 5: System & Audit (P6)      - Tab 11: My Workspace
 *  - Tab 6: Stock Ledger (501)       - Stock Detail Modal
 *
 * Features:
 *  A. Instant tab switching (0ms memory hit on revisit; keepPreviousData — never blanks UI)
 *  B. In-flight request deduplication (concurrent identical calls share 1 HTTP request)
 *  C. Stale-while-revalidate + ETag / If-None-Match (304 Not Modified)
 *  D. Dependency-aware selective invalidation (never wipes immutable historical snapshots)
 *  E. Strict BYPASS isolation for live quotes & stop-loss monitoring (Part G)
 *  F. Idle prefetching, AbortController support & live dev cache telemetry
 */

export interface QueryPolicy {
  name: string;
  staleTimeMs: number;
  gcTimeMs: number;
  tags: string[];
  immutable?: boolean;
  bypass?: boolean;
}

export interface CacheEntryMeta {
  key: string;
  policy: string;
  fetchedAt: number;
  staleAt: number;
  expiresAt: number;
  etag: string | null;
  tags: string[];
  immutable: boolean;
  lastSource: 'MEMORY_HIT' | 'SERVER_HIT' | 'SERVER_MISS' | 'NOT_MODIFIED_304' | 'BYPASS';
  lastLatencyMs: number;
  serverCacheHeader: string | null;
}

interface InternalEntry<T = any> {
  data: T;
  meta: CacheEntryMeta;
}

export interface ClientCacheStats {
  clientHits: number;
  clientStaleHits: number;
  clientMisses: number;
  dedupedRequests: number;
  backgroundRevalidations: number;
  notModified304: number;
  bypasses: number;
  invalidations: number;
  entries: number;
  hitRatioPct: number;
  lastActivityAt: number;
  isRevalidating: boolean;
  activeRequests: number;
  recentEvents: Array<{ ts: number; key: string; policy: string; source: string; ms: number }>;
}

const MAX_CLIENT_ENTRIES = 600;

export function resolveQueryPolicy(url: string): QueryPolicy {
  // Part G: STRICTLY NEVER CACHE live quotes or stop-loss monitor!
  if (
    url.includes('/workspace/stop-monitor') ||
    url.includes('allow_live_quotes=true') ||
    url.includes('/workspace/alerts/evaluate') ||
    url.includes('/pipeline/status') ||
    url.includes('/cache/stats')
  ) {
    return {
      name: 'live_stop_monitor',
      staleTimeMs: 0,
      gcTimeMs: 0,
      tags: [],
      bypass: true,
    };
  }

  // Freshness singleton
  if (url.includes('/api/nse-swing/freshness')) {
    return {
      name: 'freshness',
      staleTimeMs: 15_000,
      gcTimeMs: 120_000,
      tags: ['freshness', 'tab:dashboard'],
    };
  }

  // Pattern & Event-Response Intelligence (72 Patterns & 412 Events)
  if (url.includes('/api/nse-swing/intel/')) {
    const isCatalogues = url.includes('/intel/catalogues');
    return {
      name: isCatalogues ? 'intel_catalogues' : 'intel_stock_detail',
      staleTimeMs: isCatalogues ? 3_600_000 : 300_000,
      gcTimeMs: isCatalogues ? 7_200_000 : 1_800_000,
      tags: ['intel', 'tab:ledger'],
      immutable: isCatalogues,
    };
  }

  // Completed immutable scan artifacts keyed by run_id (NEVER invalidated by newer scans!)
  const scanByIdMatch = url.match(/\/api\/nse-swing\/scans\/([^/?]+)/);
  if (scanByIdMatch && scanByIdMatch[1] !== 'latest' && scanByIdMatch[1] !== 'run') {
    const runId = decodeURIComponent(scanByIdMatch[1]);
    if (url.includes('/stock/') || url.includes('/stocks/')) {
      return {
        name: 'stock_insight_immutable',
        staleTimeMs: 3_600_000,
        gcTimeMs: 7_200_000,
        tags: [`scan:${runId}`, 'tab:ledger'],
        immutable: true,
      };
    }
    if (url.includes('/dashboard-highlights')) {
      return {
        name: 'dashboard_highlights',
        staleTimeMs: 3_600_000,
        gcTimeMs: 7_200_000,
        tags: [`scan:${runId}`, 'tab:dashboard'],
        immutable: true,
      };
    }
    if (url.includes('/rejection-funnel')) {
      return {
        name: 'rejection_funnel',
        staleTimeMs: 3_600_000,
        gcTimeMs: 7_200_000,
        tags: [`scan:${runId}`, 'tab:rejections'],
        immutable: true,
      };
    }
    if (url.includes('/rejections')) {
      return {
        name: 'rejections_page',
        staleTimeMs: 3_600_000,
        gcTimeMs: 7_200_000,
        tags: [`scan:${runId}`, 'tab:rejections'],
        immutable: true,
      };
    }
    if (url.includes('/ledger')) {
      return {
        name: 'ledger_page',
        staleTimeMs: 3_600_000,
        gcTimeMs: 7_200_000,
        tags: [`scan:${runId}`, 'tab:ledger'],
        immutable: true,
      };
    }
    return {
      name: 'scan_immutable',
      staleTimeMs: 3_600_000,
      gcTimeMs: 7_200_000,
      tags: [`scan:${runId}`, 'tab:dashboard'],
      immutable: true,
    };
  }

  // Dashboard latest scan & scan history
  if (url.includes('/api/nse-swing/scans/latest') || url.match(/\/api\/nse-swing\/scans(\?|$)/)) {
    return {
      name: 'dashboard_summary',
      staleTimeMs: 45_000,
      gcTimeMs: 300_000,
      tags: ['latest_scan', 'tab:dashboard'],
    };
  }

  // Static config & universe reference
  if (url.includes('/api/nse-swing/config') || url.includes('/api/nse-swing/universe/indices') || url.includes('/api/screening/extensions')) {
    return {
      name: 'reference_universe',
      staleTimeMs: 300_000,
      gcTimeMs: 1_800_000,
      tags: ['universe', 'tab:ingestion'],
    };
  }

  // Ingestion & Data Universe ops
  if (url.includes('/api/nse-swing/universe/') || url.includes('/api/nse-swing/ingestion/')) {
    return {
      name: 'ingestion_ops',
      staleTimeMs: 30_000,
      gcTimeMs: 300_000,
      tags: ['ingestion', 'universe', 'tab:ingestion'],
    };
  }

  // Backtests: detail immutable by ID vs list short TTL
  const btDetail = url.match(/\/api\/nse-swing\/backtests\/([^/?]+)/);
  if (btDetail && btDetail[1] !== 'run') {
    return {
      name: 'backtest_immutable',
      staleTimeMs: 3_600_000,
      gcTimeMs: 7_200_000,
      tags: [`backtest:${btDetail[1]}`, 'tab:backtest'],
      immutable: true,
    };
  }
  if (url.includes('/api/nse-swing/backtests')) {
    return {
      name: 'backtests_list',
      staleTimeMs: 120_000,
      gcTimeMs: 600_000,
      tags: ['backtests_list', 'tab:backtest'],
    };
  }

  // Trade Plans & Paper Trading (Tabs 4 & 8)
  if (url.includes('/api/nse-swing/plans') || url.includes('/api/nse-swing/paper') || url.includes('/api/trading/')) {
    return {
      name: 'paper_trading',
      staleTimeMs: 20_000,
      gcTimeMs: 180_000,
      tags: ['paper_trading', 'tab:plans_paper', 'tab:phase5_paper'],
    };
  }

  // Tab 2: Phase 2-3 Screening
  const scrRunMatch = url.match(/\/api\/screening\/runs\/([^/?]+)/);
  if (scrRunMatch && scrRunMatch[1] !== 'latest') {
    return {
      name: 'screening_run',
      staleTimeMs: 300_000,
      gcTimeMs: 1_800_000,
      tags: [`screening_run:${scrRunMatch[1]}`, 'screening', 'tab:phase23'],
    };
  }
  if (url.includes('/api/screening/') || url.includes('/api/features/')) {
    return {
      name: 'screening_latest',
      staleTimeMs: 45_000,
      gcTimeMs: 300_000,
      tags: ['screening', 'latest_scan', 'tab:phase23'],
    };
  }

  // Tab 3: Phase 4 Catalysts & News
  if (url.includes('/api/research/sources')) {
    return {
      name: 'research_sources',
      staleTimeMs: 90_000,
      gcTimeMs: 300_000,
      tags: ['research_sources', 'research', 'tab:phase4_research'],
    };
  }
  if (url.includes('/api/research/')) {
    const isNews = url.includes('/news') || url.includes('/events');
    return {
      name: isNews ? 'research_news' : 'research_latest',
      staleTimeMs: isNews ? 120_000 : 60_000,
      gcTimeMs: 600_000,
      tags: [isNews ? 'research_news' : 'research_latest', 'research', 'tab:phase4_research'],
    };
  }

  // Tab 5: Phase 6 System & Audit (`/api/v1`)
  if (url.includes('/api/v1/backtests/') && !url.endsWith('/backtests')) {
    return {
      name: 'backtest_immutable',
      staleTimeMs: 3_600_000,
      gcTimeMs: 7_200_000,
      tags: ['tab:phase6_hub'],
      immutable: true,
    };
  }
  if (url.includes('/api/v1/')) {
    return {
      name: 'system_audit',
      staleTimeMs: 30_000,
      gcTimeMs: 240_000,
      tags: ['system', 'tab:phase6_hub'],
    };
  }

  // Tab 11: My Swing Workspace (isolated per entity)
  if (url.includes('/workspace/watchlist')) {
    return {
      name: 'workspace_watchlist',
      staleTimeMs: 20_000,
      gcTimeMs: 180_000,
      tags: ['ws_watchlist', 'tab:my_workspace'],
    };
  }
  if (url.includes('/workspace/portfolio')) {
    return {
      name: 'workspace_portfolio',
      staleTimeMs: 10_000,
      gcTimeMs: 120_000,
      tags: ['ws_portfolio', 'tab:my_workspace'],
    };
  }
  if (url.includes('/workspace/alerts')) {
    return {
      name: 'workspace_alerts',
      staleTimeMs: 10_000,
      gcTimeMs: 120_000,
      tags: ['ws_alerts', 'tab:my_workspace'],
    };
  }
  if (url.includes('/workspace/daily-action-plan')) {
    return {
      name: 'workspace_action_plan',
      staleTimeMs: 15_000,
      gcTimeMs: 180_000,
      tags: ['ws_action_plan', 'tab:my_workspace'],
    };
  }

  return {
    name: 'default',
    staleTimeMs: 30_000,
    gcTimeMs: 180_000,
    tags: ['default'],
  };
}

class NseSwingQueryCache {
  private entries = new Map<string, InternalEntry>();
  private inFlight = new Map<string, Promise<any>>();
  private listeners = new Set<() => void>();
  private activeRevalidations = 0;
  private activeRequests = 0;

  private stats = {
    clientHits: 0,
    clientStaleHits: 0,
    clientMisses: 0,
    dedupedRequests: 0,
    backgroundRevalidations: 0,
    notModified304: 0,
    bypasses: 0,
    invalidations: 0,
    lastActivityAt: Date.now(),
  };

  private recentEvents: Array<{ ts: number; key: string; policy: string; source: string; ms: number }> = [];

  private recordEvent(key: string, policy: string, source: string, ms: number) {
    this.stats.lastActivityAt = Date.now();
    this.recentEvents.unshift({ ts: Date.now(), key, policy, source, ms: Math.round(ms * 10) / 10 });
    if (this.recentEvents.length > 40) this.recentEvents.length = 40;
    this.emit();
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private emit() {
    for (const fn of this.listeners) {
      try {
        fn();
      } catch {
        // ignore subscriber errors
      }
    }
  }

  peek<T>(url: string): { data: T; meta: CacheEntryMeta; isStale: boolean } | null {
    const entry = this.entries.get(url);
    if (!entry) return null;
    const now = Date.now();
    if (entry.meta.expiresAt <= now) {
      this.entries.delete(url);
      return null;
    }
    return {
      data: entry.data as T,
      meta: entry.meta,
      isStale: entry.meta.staleAt <= now,
    };
  }

  async fetchJson<T>(
    url: string,
    options?: RequestInit & { forceRefresh?: boolean; onBackgroundUpdate?: (data: T) => void }
  ): Promise<T> {
    const method = (options?.method || 'GET').toUpperCase();
    const policy = resolveQueryPolicy(url);

    // Non-GET requests always execute directly and never cache
    if (method !== 'GET') {
      return this.executeNetwork<T>(url, options, policy, null, false);
    }

    // Part G bypass (stop-loss monitor, live quotes, cache stats, pipeline status)
    if (policy.bypass) {
      this.stats.bypasses += 1;
      const t0 = performance.now();
      const data = await this.executeNetwork<T>(url, { ...options, cache: 'no-store' }, policy, null, false);
      this.recordEvent(url, policy.name, 'BYPASS', performance.now() - t0);
      return data;
    }

    const forceRefresh = Boolean(options?.forceRefresh);
    const now = Date.now();
    const existing = this.entries.get(url);

    // 1. Fresh cache hit -> instant 0ms return (ZERO network request!)
    if (!forceRefresh && existing && existing.meta.staleAt > now) {
      // Touch LRU order
      this.entries.delete(url);
      this.entries.set(url, existing);
      this.stats.clientHits += 1;
      existing.meta.lastSource = 'MEMORY_HIT';
      this.recordEvent(url, policy.name, 'MEMORY_HIT', 0.1);
      return existing.data as T;
    }

    // 2. Stale-While-Revalidate: return valid cached payload IMMEDIATELY and refresh silently in background!
    if (!forceRefresh && existing && existing.meta.expiresAt > now) {
      this.stats.clientStaleHits += 1;
      this.recordEvent(url, policy.name, 'SWR_HIT', 0.2);
      this.triggerBackgroundRevalidate<T>(url, options, policy, existing.meta.etag, options?.onBackgroundUpdate);
      return existing.data as T;
    }

    // 3. In-flight Request Deduplication: share single promise across concurrent callers
    const inflightKey = forceRefresh ? `force:${url}` : url;
    const pending = this.inFlight.get(inflightKey);
    if (pending) {
      this.stats.dedupedRequests += 1;
      this.recordEvent(url, policy.name, 'DEDUPED', 0.1);
      return pending as Promise<T>;
    }

    // 4. Cold miss or explicit forced refresh -> network with ETag conditional validation
    const etagToSend = forceRefresh ? null : existing?.meta.etag ?? null;
    const prom = this.executeNetwork<T>(url, options, policy, etagToSend, forceRefresh)
      .finally(() => {
        this.inFlight.delete(inflightKey);
      });
    this.inFlight.set(inflightKey, prom);
    return prom;
  }

  private triggerBackgroundRevalidate<T>(
    url: string,
    options: RequestInit | undefined,
    policy: QueryPolicy,
    etag: string | null,
    onUpdate?: (data: T) => void
  ) {
    if (this.inFlight.has(url)) return;
    this.stats.backgroundRevalidations += 1;
    this.activeRevalidations += 1;
    this.emit();

    const prom = this.executeNetwork<T>(url, options, policy, etag, false)
      .then((fresh) => {
        if (onUpdate) onUpdate(fresh);
        return fresh;
      })
      .catch(() => {
        // Keep stale valid data on background network hiccup — never blank UI!
        return undefined;
      })
      .finally(() => {
        this.inFlight.delete(url);
        this.activeRevalidations = Math.max(0, this.activeRevalidations - 1);
        this.emit();
      });
    this.inFlight.set(url, prom);
  }

  private async executeNetwork<T>(
    url: string,
    options: RequestInit | undefined,
    policy: QueryPolicy,
    etag: string | null,
    forceBypassServer: boolean
  ): Promise<T> {
    const t0 = performance.now();
    this.activeRequests += 1;
    const headers: Record<string, string> = {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      ...((options?.headers as Record<string, string>) || {}),
    };
    if (etag && !policy.bypass && !forceBypassServer) {
      headers['If-None-Match'] = etag;
    }
    if (forceBypassServer && !policy.immutable) {
      headers['X-Cache-Bypass'] = '1';
    }

    try {
      const resp = await fetch(url, {
        ...options,
        headers,
      });
      const elapsed = performance.now() - t0;

      // 304 Not Modified -> refresh timestamps on existing entry without re-parsing payload!
      if (resp.status === 304) {
        const existing = this.entries.get(url);
        if (existing) {
          const now = Date.now();
          existing.meta.fetchedAt = now;
          existing.meta.staleAt = now + policy.staleTimeMs;
          existing.meta.expiresAt = now + policy.gcTimeMs;
          existing.meta.lastSource = 'NOT_MODIFIED_304';
          existing.meta.lastLatencyMs = elapsed;
          existing.meta.serverCacheHeader = resp.headers.get('X-Cache');
          this.stats.notModified304 += 1;
          this.recordEvent(url, policy.name, '304', elapsed);
          return existing.data as T;
        }
      }

      if (!resp.ok) {
        let detail = `NSE Swing API failed (${resp.status})`;
        try {
          const errData = await resp.json();
          if (typeof errData?.detail === 'string') detail = errData.detail;
          else if (errData?.detail) detail = JSON.stringify(errData.detail);
        } catch {
          // ignore parse fallback
        }
        throw new Error(detail);
      }

      const data = (await resp.json()) as T;
      const xCache = resp.headers.get('X-Cache');
      const newEtag = resp.headers.get('ETag');

      if (!policy.bypass && (options?.method || 'GET').toUpperCase() === 'GET') {
        const now = Date.now();
        const isServerHit = Boolean(xCache && (xCache.includes('HIT') || xCache.includes('304')));
        this.stats.clientMisses += 1;
        this.setEntry(url, {
          data,
          meta: {
            key: url,
            policy: policy.name,
            fetchedAt: now,
            staleAt: now + policy.staleTimeMs,
            expiresAt: now + policy.gcTimeMs,
            etag: newEtag,
            tags: policy.tags,
            immutable: Boolean(policy.immutable),
            lastSource: isServerHit ? 'SERVER_HIT' : 'SERVER_MISS',
            lastLatencyMs: elapsed,
            serverCacheHeader: xCache,
          },
        });
        this.recordEvent(url, policy.name, isServerHit ? 'SERVER_HIT' : 'SERVER_MISS', elapsed);
      }
      return data;
    } finally {
      this.activeRequests = Math.max(0, this.activeRequests - 1);
      this.emit();
    }
  }

  private setEntry(key: string, entry: InternalEntry) {
    if (this.entries.has(key)) {
      this.entries.delete(key);
    }
    while (this.entries.size >= MAX_CLIENT_ENTRIES) {
      const oldestKey = this.entries.keys().next().value;
      if (oldestKey === undefined) break;
      this.entries.delete(oldestKey);
    }
    this.entries.set(key, entry);
  }

  /** Idle prefetch for likely next tab — silently warms cache without throwing. */
  prefetch(url: string): void {
    const existing = this.peek(url);
    if (existing && !existing.isStale) return;
    if (this.inFlight.has(url)) return;
    this.fetchJson(url).catch(() => {
      // prefetch failures are non-fatal
    });
  }

  /** Selective tag-based invalidation. Immutable historical entries are preserved unless `includeImmutable=true`. */
  invalidateTags(tags: string[], { includeImmutable = false }: { includeImmutable?: boolean } = {}): number {
    const tagSet = new Set(tags);
    let dropped = 0;
    for (const [k, entry] of this.entries.entries()) {
      if (entry.meta.immutable && !includeImmutable) continue;
      if (entry.meta.tags.some((t) => tagSet.has(t))) {
        this.entries.delete(k);
        dropped += 1;
      }
    }
    if (dropped > 0 || tags.length > 0) {
      this.stats.invalidations += Math.max(1, dropped);
      this.emit();
    }
    return dropped;
  }

  invalidateWatchlist(): number {
    return this.invalidateTags(['ws_watchlist', 'ws_action_plan']);
  }

  invalidatePortfolio(): number {
    return this.invalidateTags(['ws_portfolio', 'ws_alerts', 'ws_action_plan']);
  }

  invalidateAlerts(): number {
    return this.invalidateTags(['ws_alerts', 'ws_action_plan']);
  }

  invalidatePaperTrading(): number {
    return this.invalidateTags(['paper_trading', 'latest_scan']);
  }

  invalidateBacktests(): number {
    return this.invalidateTags(['backtests_list']);
  }

  invalidateAfterIngestion(): number {
    return this.invalidateTags(['freshness', 'ingestion', 'universe', 'system']);
  }

  invalidateAfterScan(): number {
    // Preserves immutable historical scan runs & backtests!
    return this.invalidateTags([
      'freshness',
      'latest_scan',
      'screening',
      'research',
      'research_latest',
      'research_sources',
      'paper_trading',
      'system',
      'ws_action_plan',
    ]);
  }

  invalidateTab(tabKey: string): number {
    return this.invalidateTags([`tab:${tabKey}`, 'freshness']);
  }

  invalidateAllSummaries(): number {
    return this.invalidateTags([
      'freshness',
      'latest_scan',
      'universe',
      'ingestion',
      'screening',
      'research',
      'research_latest',
      'research_sources',
      'paper_trading',
      'system',
      'backtests_list',
      'ws_watchlist',
      'ws_portfolio',
      'ws_alerts',
      'ws_action_plan',
    ]);
  }

  getStats(): ClientCacheStats {
    const totalHits = this.stats.clientHits + this.stats.clientStaleHits + this.stats.dedupedRequests + this.stats.notModified304;
    const totalLookups = totalHits + this.stats.clientMisses;
    return {
      ...this.stats,
      entries: this.entries.size,
      hitRatioPct: totalLookups > 0 ? Math.round((totalHits / totalLookups) * 1000) / 10 : 0,
      isRevalidating: this.activeRevalidations > 0 || this.activeRequests > 0,
      activeRequests: this.activeRequests,
      recentEvents: this.recentEvents.slice(0, 15),
    };
  }
}

export const nseSwingQueryCache = new NseSwingQueryCache();

// Expose live diagnostics handle in development for inspection & automated benchmarks
if (typeof window !== 'undefined') {
  (window as any).__NSE_SWING_CACHE__ = nseSwingQueryCache;
}
