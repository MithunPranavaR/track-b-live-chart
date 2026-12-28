import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Award,
  BarChart3,
  BookOpen,
  Briefcase,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  Compass,
  Database,
  Download,
  FileSearch,
  Filter,
  HelpCircle,
  History,
  Play,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react';
import {
  closeNseSwingPaperTrade,
  enterNseSwingPaperTrade,
  getLatestNseSwingScan,
  getNseSwingBacktestDetail,
  getNseSwingDashboardHighlights,
  getNseSwingExportCsvUrl,
  getNseSwingFreshness,
  getNseSwingIngestionHealth,
  getNseSwingRejections,
  getNseSwingScanById,
  getNseSwingScanLedger,
  getNseSwingStockDetail,
  getNseSwingUniverseSummary,
  invalidateNseSwingBackendCache,
  listNseSwingBacktests,
  listNseSwingDataQuality,
  listNseSwingIngestionRuns,
  listNseSwingPaperTrades,
  listNseSwingPlans,
  listNseSwingScans,
  listWorkspaceAlerts,
  removeNseSwingUniverseIndex,
  runNseSwingBacktest,
  triggerNseSwingIngestion,
  triggerNseSwingScan,
  type MarketDataFreshnessSnapshot,
} from '../../lib/nse-swing-api';
import { nseSwingQueryCache, type ClientCacheStats } from '../../lib/nse-swing-query-cache';
import { notifyActiveIndicesChanged, useActiveIndices } from '../../lib/useActiveIndices';
import type {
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
} from '../../types/nse-swing';
import { DynamicIndexManagerPanel } from './DynamicIndexManagerPanel';
import { MySwingWorkspaceView } from './MySwingWorkspaceView';
import { NseSwingStockDetailModal } from './NseSwingStockDetailModal';
import { NseSwingTabGuideModal, type NseSwingTabKey } from './NseSwingTabGuideModal';
import { Phase23ScreeningView } from './Phase23ScreeningView';
import { Phase4ResearchView } from './Phase4ResearchView';
import { Phase5PaperTradingView } from './Phase5PaperTradingView';
import { Phase6PlatformHubView } from './Phase6PlatformHubView';
import { QuantResearchLabPanel } from './QuantResearchLabPanel';
import { RejectionFunnelPanel } from './RejectionFunnelPanel';
import { ResearchFactoryPanel } from './ResearchFactoryPanel';
import { MultibaggerLabWorkspace } from '../multibagger/MultibaggerLabWorkspace';
import { EvolutionDomainBadge } from '../evolution/EvolutionDomainBadge';
import type { EvoDomainId } from '../../lib/evolution-api';
import './nse-swing.css';

type SubView =
  | 'dashboard'
  | 'phase23'
  | 'phase4_research'
  | 'phase5_paper'
  | 'phase6_hub'
  | 'ledger'
  | 'rejections'
  | 'plans_paper'
  | 'ingestion'
  | 'backtest'
  | 'my_workspace'
  | 'multibagger';

const fmtPct = (v: number | null | undefined, isDecimal = false) => {
  if (v == null) return '—';
  const num = isDecimal ? v * 100 : v;
  return `${num >= 0 ? '+' : ''}${num.toFixed(2)}%`;
};

const fmtInr = (v: number | null | undefined, dec = 2) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;

const stateStyle = (st: string) => {
  const m: Record<string, string> = {
    ENTRY_READY: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35',
    TRADE_CANDIDATE: 'bg-sky-500/15 text-sky-300 border-sky-500/35',
    PROVISIONAL_CANDIDATE: 'bg-amber-500/15 text-amber-300 border-amber-500/35',
    PRE_BREAKOUT_WATCHLIST: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/35',
    WATCHLIST: 'bg-amber-500/10 text-amber-200 border-amber-500/30',
    NO_SETUP: 'bg-slate-800/60 text-slate-400 border-slate-700',
    REJECTED: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
    BLOCKED: 'bg-red-600/25 text-red-300 border-red-500/50',
    DATA_INCOMPLETE: 'bg-slate-700/50 text-slate-300 border-slate-600',
  };
  return m[st] || 'bg-slate-800 text-slate-300 border-slate-700';
};

const fmtEnumLabel = (raw: string | null | undefined) => {
  if (!raw) return '—';
  const map: Record<string, string> = {
    STRONG_UPTREND: 'Strong Uptrend',
    BROAD_RECOVERY: 'Broad Recovery',
    SIDEWAYS_MIXED: 'Sideways Mixed',
    WEAK_MARKET: 'Weak Market',
    RISK_OFF: 'Risk Off',
    BROAD_MARKET: 'Broad',
    SECTOR: 'Sector',
    BROAD_PARTICIPATION: 'Broad',
    MIXED_PARTICIPATION: 'Mixed',
    CONCENTRATED_IN_FEW_WEIGHTS: 'Concentrated',
    HIGH_52W: '52W High',
    HIGH_50D: '50D High',
    HIGH_20D: '20D High',
    RANGE_5_20D: 'Range Breakout',
    PRE_BREAKOUT: 'Pre-Breakout',
    ENTRY_READY: 'Entry Ready',
    TRADE_CANDIDATE: 'Cleared',
    PROVISIONAL_CANDIDATE: 'Provisional',
    PRE_BREAKOUT_WATCHLIST: 'Pre-Breakout',
    WATCHLIST: 'Watchlist',
    NO_SETUP: 'No Setup',
    REJECTED: 'Rejected',
    BLOCKED: 'Blocked',
    DATA_INCOMPLETE: 'Incomplete',
    COMPLETE: 'Complete',
    PARTIAL: 'Partial',
  };
  if (map[raw]) return map[raw];
  return raw
    .toLowerCase()
    .split('_')
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ''))
    .join(' ');
};

export interface NseSwingNotification {
  type: 'info' | 'success' | 'warning' | 'error';
  title: string;
  message: string;
  dedupeKey?: string;
  showToast?: boolean;
}

export type NseSwingNotifyFn = (n: NseSwingNotification) => void;

export const NseSwingWorkspace: React.FC<{ onNotify?: NseSwingNotifyFn; onOpenEvolution?: (domain: EvoDomainId) => void }> = ({ onNotify, onOpenEvolution }) => {
  const { codes: activeIndices, count: activeIndexCount, formatIndexLabel } = useActiveIndices();
  const [subView, setSubView] = useState<SubView>('dashboard');
  const [loading, setLoading] = useState(false);

  const notify = useCallback<NseSwingNotifyFn>(
    (n) => {
      onNotify?.(n);
    },
    [onNotify]
  );

  // Core data states
  const [scan, setScan] = useState<NseSwingScanSummary | null>(null);
  const [latestScanId, setLatestScanId] = useState<string>('');
  const [scanHistory, setScanHistory] = useState<NseSwingScanSummary[]>([]);
  const [freshness, setFreshness] = useState<MarketDataFreshnessSnapshot | null>(null);
  const [cacheStats, setCacheStats] = useState<ClientCacheStats>(() => nseSwingQueryCache.getStats());
  const [lastUpdatedAt, setLastUpdatedAt] = useState<number>(Date.now());
  const [refreshMenuOpen, setRefreshMenuOpen] = useState(false);
  const refreshMenuRef = useRef<HTMLDivElement>(null);
  const [universe, setUniverse] = useState<NseSwingUniverseSummary | null>(null);
  const [health, setHealth] = useState<NseSwingIngestionHealth | null>(null);
  const [ingRuns, setIngRuns] = useState<NseSwingIngestionRunItem[]>([]);
  const [dqEvents, setDqEvents] = useState<NseSwingDataQualityEvent[]>([]);
  const [dqLifecycleTab, setDqLifecycleTab] = useState<'current' | 'quarantined' | 'historical' | 'all'>('current');
  const [dqCounts, setDqCounts] = useState<{
    active: number;
    blocking: number;
    quarantined: number;
    resolved: number;
    superseded: number;
    currentUnresolved: number;
    historical: number;
    total: number;
  }>({ active: 0, blocking: 0, quarantined: 0, resolved: 0, superseded: 0, currentUnresolved: 0, historical: 0, total: 0 });

  // Guide Modal (Available on ALL 11 tabs!)
  const [guideModal, setGuideModal] = useState<{ tab: NseSwingTabKey; initialMode?: 'tab_guide' | 'workflow' | 'methods_reference' } | null>(null);
  const [wsUrgentCount, setWsUrgentCount] = useState(0);
  const [rejViewMode, setRejViewMode] = useState<'list' | 'funnel'>('list');
  const [refreshTick, setRefreshTick] = useState(0);

  // Ledger & Rejections
  const [ledgerRows, setLedgerRows] = useState<NseSwingLedgerRow[]>([]);
  const [ledgerTotal, setLedgerTotal] = useState(0);
  const [ledgerPage, setLedgerPage] = useState(1);
  const [expandedRow, setExpandedRow] = useState<string | null>(null);
  const [filterIndex, setFilterIndex] = useState('');
  const [filterState, setFilterState] = useState('');
  const [filterBreakout, setFilterBreakout] = useState('');
  const [filterSearch, setFilterSearch] = useState('');
  const [filterMinScore, setFilterMinScore] = useState('');
  const [ledgerSortBy, setLedgerSortBy] = useState<'score' | 'return_5d' | 'rs_nifty_5d' | 'volume_ratio' | 'symbol'>('score');
  const [ledgerSortDir, setLedgerSortDir] = useState<'desc' | 'asc'>('desc');
  const [ledgerFiltersOpen, setLedgerFiltersOpen] = useState(false);
  const ledgerFilterRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!ledgerFiltersOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (ledgerFilterRef.current && !ledgerFilterRef.current.contains(e.target as Node)) {
        setLedgerFiltersOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setLedgerFiltersOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [ledgerFiltersOpen]);

  const activeLedgerFilterCount =
    (filterIndex ? 1 : 0) +
    (filterState ? 1 : 0) +
    (filterBreakout ? 1 : 0) +
    (filterMinScore ? 1 : 0) +
    (ledgerSortBy !== 'score' || ledgerSortDir !== 'desc' ? 1 : 0);

  const [rejections, setRejections] = useState<Array<any>>([]);
  const [rejectionsTotal, setRejectionsTotal] = useState(0);
  const [rejFilteredTotal, setRejFilteredTotal] = useState(0);
  const [rejPage, setRejPage] = useState(1);
  const [expandedRejSymbol, setExpandedRejSymbol] = useState<string | null>(null);
  const [rejectionMeta, setRejectionMeta] = useState<{
    uniqueExcluded: number;
    uniqueRejected: number;
    uniqueBlocked: number;
    uniqueDataIncomplete: number;
    provisionalCount: number;
    watchlistCount: number;
    clearedCount: number;
    stateBreakdown: Record<string, number>;
    totalFailedRules: number;
    universeFailedRules: number;
  }>({
    uniqueExcluded: 0,
    uniqueRejected: 0,
    uniqueBlocked: 0,
    uniqueDataIncomplete: 0,
    provisionalCount: 0,
    watchlistCount: 0,
    clearedCount: 0,
    stateBreakdown: {},
    totalFailedRules: 0,
    universeFailedRules: 0,
  });
  const [rejectionFreq, setRejectionFreq] = useState<Record<string, number>>({});
  const [rejRuleFilter, setRejRuleFilter] = useState('');
  const [rejStateFilter, setRejStateFilter] = useState('');
  const [rejSearch, setRejSearch] = useState('');
  const [rejFiltersOpen, setRejFiltersOpen] = useState(false);
  const rejFilterRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!rejFiltersOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (rejFilterRef.current && !rejFilterRef.current.contains(e.target as Node)) {
        setRejFiltersOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setRejFiltersOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [rejFiltersOpen]);

  const activeRejFilterCount =
    (rejViewMode !== 'list' ? 1 : 0) +
    (rejStateFilter ? 1 : 0) +
    (rejRuleFilter ? 1 : 0);

  // Dashboard quick panels (strict separation: Research-Cleared vs Technically Provisional vs Pre-Breakout)
  const [clearedCandidates, setClearedCandidates] = useState<NseSwingLedgerRow[]>([]);
  const [provisionalCandidates, setProvisionalCandidates] = useState<NseSwingLedgerRow[]>([]);
  const [preBreakouts, setPreBreakouts] = useState<NseSwingLedgerRow[]>([]);

  // Stock Detail Modal
  const [selectedDetail, setSelectedDetail] = useState<NseSwingStockDetailResponse | null>(null);

  // Trade Plans & Paper Journal
  const [plans, setPlans] = useState<NseSwingTradePlan[]>([]);
  const [paperSummary, setPaperSummary] = useState<{
    open_count: number;
    max_concurrent_positions: number;
    open_risk_inr: number;
    realized_net_pnl_inr: number;
    items: NseSwingPaperTrade[];
  } | null>(null);
  const [refCapital, setRefCapital] = useState(300000);
  const [riskPct, setRiskPct] = useState(0.35);

  // Ingestion controls
  const [ingDryRun, setIngDryRun] = useState(false);

  // Backtest lab
  const [btSubTab, setBtSubTab] = useState<'research_factory' | 'quant_lab' | 'parity_backtest'>('research_factory');
  const [btStart, setBtStart] = useState('2026-07-01');
  const [btEnd, setBtEnd] = useState('2026-11-27');
  const [btTargetMode, setBtTargetMode] = useState<'target_1' | 'target_2'>('target_1');
  const [btRunning, setBtRunning] = useState(false);
  const [btReport, setBtReport] = useState<NseSwingBacktestReport | null>(null);
  const [savedBacktests, setSavedBacktests] = useState<Array<Record<string, any>>>([]);
  const [btSavedPage, setBtSavedPage] = useState(1);
  const BT_SAVED_PAGE_SIZE = 5;

  const hydrateSeqRef = useRef(0);
  const ledgerSeqRef = useRef(0);
  const rejectionsSeqRef = useRef(0);

  useEffect(() => {
    const unsub = nseSwingQueryCache.subscribe(() => {
      const next = nseSwingQueryCache.getStats();
      setCacheStats((prev) =>
        prev.hitRatioPct === next.hitRatioPct &&
          prev.entries === next.entries &&
          prev.isRevalidating === next.isRevalidating &&
          prev.clientHits === next.clientHits &&
          prev.clientMisses === next.clientMisses
          ? prev
          : next
      );
    });
    return unsub;
  }, []);

  useEffect(() => {
    if (!refreshMenuOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (refreshMenuRef.current && !refreshMenuRef.current.contains(e.target as Node)) {
        setRefreshMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setRefreshMenuOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [refreshMenuOpen]);

  const hydrateScanView = useCallback(async (targetScan: NseSwingScanSummary) => {
    const seq = ++hydrateSeqRef.current;
    setScan(targetScan);
    const rid = targetScan.run_id;
    // Lean ~10 KB highlights payload instead of 4 massive 501-row queries (1.6 MB -> 10 KB!)
    const hl = await getNseSwingDashboardHighlights(rid).catch(() => null);
    if (seq !== hydrateSeqRef.current) return;
    if (hl) {
      setClearedCandidates(hl.cleared_candidates || []);
      setProvisionalCandidates(hl.provisional_candidates || []);
      setPreBreakouts(hl.pre_breakout_watchlist || []);
    } else {
      setClearedCandidates([]);
      setProvisionalCandidates([]);
      setPreBreakouts([]);
    }
    const sc = targetScan.state_counts || {};
    const excl = (sc.REJECTED ?? 0) + (sc.BLOCKED ?? 0) + (sc.DATA_INCOMPLETE ?? 0) + (sc.NO_SETUP ?? 0);
    setRejectionsTotal(excl);
    setLastUpdatedAt(Date.now());
  }, []);

  const refreshCore = useCallback(async () => {
    setLoading(true);
    try {
      const [fRes, sRes, histRes, wsAlertRes] = await Promise.all([
        getNseSwingFreshness().catch(() => null),
        getLatestNseSwingScan().catch(() => ({ has_scan: false, scan: null, freshness: undefined })),
        listNseSwingScans(1, 25).catch(() => ({ total: 0, items: [] })),
        listWorkspaceAlerts('ACTIVE').catch(() => ({ urgent_active_count: 0 })),
      ]);
      const effFresh = fRes || sRes?.freshness || null;
      if (effFresh) setFreshness(effFresh);
      if (wsAlertRes) setWsUrgentCount(wsAlertRes.urgent_active_count ?? 0);
      setScanHistory((histRes.items || []).filter((x) => (x.processed_instruments ?? 0) > 0));

      if (sRes?.has_scan && sRes.scan) {
        setLatestScanId(sRes.scan.run_id);
        await hydrateScanView(sRes.scan);
      }
      setLastUpdatedAt(Date.now());
    } catch (err: any) {
      notify({ type: 'error', title: 'NSE SWING ENGINE', message: err?.message || 'Failed loading NSE Swing Engine state.' });
    } finally {
      setLoading(false);
    }
  }, [hydrateScanView, notify]);

  // Lazy loaders for secondary built-in tabs (Plans/Paper, Data & Universe, Backtest Lab)
  const loadPlansAndPaper = useCallback(async () => {
    const [pRes, ptRes] = await Promise.all([
      scan ? listNseSwingPlans(scan.run_id).catch(() => ({ count: 0, items: [] })) : Promise.resolve({ count: 0, items: [] }),
      listNseSwingPaperTrades().catch(() => null),
    ]);
    setPlans(pRes.items || []);
    if (ptRes) setPaperSummary(ptRes);
  }, [scan]);

  const loadIngestionTab = useCallback(async () => {
    const [uRes, hRes, irRes, dqRes] = await Promise.all([
      getNseSwingUniverseSummary().catch(() => null),
      getNseSwingIngestionHealth().catch(() => null),
      listNseSwingIngestionRuns(1, 12).catch(() => ({ total: 0, items: [] })),
      listNseSwingDataQuality(1, 120, { include_historical: true }).catch(() => ({ total: 0, items: [] as NseSwingDataQualityEvent[] })),
    ]);
    if (uRes) setUniverse(uRes);
    if (hRes) setHealth(hRes);
    setIngRuns(irRes.items || []);
    setDqEvents(dqRes.items || []);
    const lc = (dqRes as any).lifecycle_counts || {};
    setDqCounts({
      active: lc.ACTIVE ?? (dqRes as any).active_count ?? 0,
      blocking: lc.BLOCKING ?? (dqRes as any).blocking_count ?? 0,
      quarantined: lc.QUARANTINED ?? (dqRes as any).quarantined_count ?? 0,
      resolved: lc.RESOLVED ?? 0,
      superseded: lc.SUPERSEDED ?? 0,
      currentUnresolved: (dqRes as any).current_unresolved_count ?? ((lc.ACTIVE ?? 0) + (lc.BLOCKING ?? 0)),
      historical: (dqRes as any).historical_count ?? ((lc.RESOLVED ?? 0) + (lc.SUPERSEDED ?? 0)),
      total: dqRes.total ?? (dqRes.items || []).length,
    });
  }, []);

  const loadBacktestsTab = useCallback(async () => {
    const btRes = await listNseSwingBacktests().catch(() => ({ count: 0, items: [] }));
    setSavedBacktests(btRes.items || []);
    setBtSavedPage(1);
  }, []);

  useEffect(() => {
    if (subView === 'plans_paper') {
      loadPlansAndPaper().catch(() => { });
    } else if (subView === 'ingestion') {
      loadIngestionTab().catch(() => { });
    } else if (subView === 'backtest') {
      loadBacktestsTab().catch(() => { });
    }
  }, [subView, refreshTick, loadPlansAndPaper, loadIngestionTab, loadBacktestsTab]);

  // Idle prefetching of likely next tabs once Dashboard renders so switching feels instant!
  useEffect(() => {
    if (!scan?.run_id) return;
    const rid = encodeURIComponent(scan.run_id);
    const t = window.setTimeout(() => {
      nseSwingQueryCache.prefetch(`/api/nse-swing/scans/${rid}/ledger?page=1&page_size=25&sort_by=score&sort_dir=desc`);
      nseSwingQueryCache.prefetch(`/api/nse-swing/scans/${rid}/rejections?page=1&page_size=15`);
      nseSwingQueryCache.prefetch('/api/screening/runs/latest');
      nseSwingQueryCache.prefetch('/api/research/runs/latest');
      nseSwingQueryCache.prefetch('/api/research/sources');
      nseSwingQueryCache.prefetch('/api/trading/portfolio');
      nseSwingQueryCache.prefetch('/api/v1/system/health');
      nseSwingQueryCache.prefetch('/api/nse-swing/workspace/daily-action-plan');
    }, 350);
    return () => window.clearTimeout(t);
  }, [scan?.run_id]);

  const handleSelectHistoricalScan = async (runId: string) => {
    if (!runId) return;
    setLoading(true);
    try {
      const targetScan = await getNseSwingScanById(runId);
      setRejRuleFilter('');
      setRejStateFilter('');
      setRejSearch('');
      await hydrateScanView(targetScan);
      notify({
        type: 'info',
        title: 'HISTORICAL SCAN LOADED',
        message: `Loaded persisted scan ${targetScan.trade_date} (${targetScan.run_id.slice(0, 8)} · ${targetScan.processed_instruments}/${targetScan.expected_instruments} stocks).`,
      });
    } catch (err: any) {
      notify({ type: 'error', title: 'HISTORICAL SCAN ERROR', message: err?.message || `Failed loading historical scan ${runId}` });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refreshCore();
  }, [refreshCore]);

  useEffect(() => {
    if (scan && scan.status !== 'COMPLETE' && scan.source_health?.partial_warning) {
      notify({
        type: 'warning',
        title: `PARTIAL SCAN NOTICE (${scan.trade_date})`,
        message: `${scan.source_health.partial_warning} Incomplete stocks are strictly excluded from trade candidates.`,
        dedupeKey: `partial_scan_${scan.run_id}`,
        showToast: false,
      });
    }
  }, [scan, notify]);

  const loadFilteredLedger = useCallback(
    async (page = 1) => {
      if (!scan) return;
      const seq = ++ledgerSeqRef.current;
      const res = await getNseSwingScanLedger(scan.run_id, {
        page,
        page_size: 25,
        index_code: filterIndex || undefined,
        state: filterState || undefined,
        breakout_type: filterBreakout || undefined,
        search: filterSearch || undefined,
        min_score: filterMinScore ? Number(filterMinScore) : undefined,
        sort_by: ledgerSortBy,
        sort_dir: ledgerSortDir,
      });
      if (seq !== ledgerSeqRef.current) return;
      const nextItems = res.items || [];
      setLedgerRows((prev) => (prev === nextItems ? prev : nextItems));
      setLedgerTotal((prev) => (prev === (res.total || 0) ? prev : (res.total || 0)));
      setLedgerPage((prev) => (prev === page ? prev : page));
    },
    [scan, filterIndex, filterState, filterBreakout, filterSearch, filterMinScore, ledgerSortBy, ledgerSortDir]
  );

  useEffect(() => {
    if (subView === 'ledger' && scan) {
      loadFilteredLedger(1).catch(() => { });
    }
  }, [subView, scan, loadFilteredLedger]);

  const loadFilteredRejections = useCallback(async (page = 1) => {
    if (!scan) return;
    const seq = ++rejectionsSeqRef.current;
    const res = await getNseSwingRejections(scan.run_id, {
      page,
      page_size: 15,
      rule_id: rejRuleFilter || undefined,
      state: rejStateFilter || undefined,
      search: rejSearch.trim() || undefined,
    });
    if (seq !== rejectionsSeqRef.current) return;
    const nextItems = res.items || [];
    setRejections((prev) => (prev === nextItems ? prev : nextItems));
    setRejFilteredTotal((prev) => (prev === (res.total || 0) ? prev : (res.total || 0)));
    setRejPage((prev) => (prev === page ? prev : page));
    const nextFreq = res.rule_frequency || {};
    setRejectionFreq((prev) => (prev === nextFreq ? prev : nextFreq));
    if (!rejRuleFilter && !rejStateFilter && !rejSearch.trim()) {
      const exclCount = res.unique_excluded_stocks ?? res.total ?? 0;
      setRejectionsTotal((prev) => (prev === exclCount ? prev : exclCount));
      setRejectionMeta((prev) => {
        const next = {
          uniqueExcluded: exclCount,
          uniqueRejected: res.unique_rejected_stocks ?? res.state_breakdown?.REJECTED ?? 0,
          uniqueBlocked: res.unique_blocked_stocks ?? res.state_breakdown?.BLOCKED ?? 0,
          uniqueDataIncomplete: res.unique_data_incomplete_stocks ?? res.state_breakdown?.DATA_INCOMPLETE ?? 0,
          provisionalCount: res.provisional_pending_research_count ?? scan.state_counts?.PROVISIONAL_CANDIDATE ?? 0,
          watchlistCount: res.watchlist_count ?? ((scan.state_counts?.PRE_BREAKOUT_WATCHLIST ?? 0) + (scan.state_counts?.WATCHLIST ?? 0)),
          clearedCount: res.cleared_candidate_count ?? ((scan.state_counts?.ENTRY_READY ?? 0) + (scan.state_counts?.TRADE_CANDIDATE ?? 0)),
          stateBreakdown: res.state_breakdown || {},
          totalFailedRules: res.total_failed_rule_evaluations ?? 0,
          universeFailedRules: res.universe_failed_rule_evaluations ?? 0,
        };
        return prev.uniqueExcluded === next.uniqueExcluded &&
          prev.totalFailedRules === next.totalFailedRules &&
          prev.uniqueRejected === next.uniqueRejected
          ? prev
          : next;
      });
    }
  }, [scan, rejRuleFilter, rejStateFilter, rejSearch]);

  useEffect(() => {
    if (subView === 'rejections' && scan) {
      loadFilteredRejections(1).catch(() => { });
    }
  }, [subView, scan, loadFilteredRejections]);

  const handleOpenDetail = async (symbol: string) => {
    if (!scan) return;
    try {
      const det = await getNseSwingStockDetail(scan.run_id, symbol);
      setSelectedDetail(det);
    } catch (err: any) {
      notify({ type: 'error', title: 'STOCK INSIGHT ERROR', message: err?.message || `Failed to load insight report for ${symbol}` });
    }
  };

  const handleRunDailyScan = async (forceReingest = false) => {
    setRefreshMenuOpen(false);
    notify({
      type: 'info',
      title: 'FRESHNESS-AWARE DAILY PIPELINE',
      message: forceReingest
        ? 'Checking freshness, re-ingesting latest NSE session, and running 501-stock canonical scan...'
        : 'Validating market-data freshness, catching up any missing NSE sessions, and running 501-stock scan...',
    });
    setLoading(true);
    try {
      const res = await triggerNseSwingScan({
        reference_capital: refCapital,
        risk_per_trade_pct: riskPct,
        sync_execute: true,
        auto_ingest_if_behind: true,
        force_reingest: forceReingest,
        sync_platform_phases: true,
      });
      if (res?.freshness) setFreshness(res.freshness);
      if (res?.status === 'ALREADY_RUNNING') {
        notify({
          type: 'warning',
          title: 'DAILY PIPELINE ALREADY RUNNING',
          message: res.message || 'Another daily scan/ingestion pipeline is already active. Duplicate run prevented.',
        });
        return;
      }
      if (res?.scan_executed === false) {
        notify({
          type: 'warning',
          title: `DATA UNAVAILABLE (${res.status})`,
          message: res.message || 'Expected NSE session candles are not yet available from provider. Refusing to label stale data CURRENT.',
        });
        await refreshCore();
        return;
      }
      const scSummary = res?.scan_summary || res;
      if (scSummary?.run_id) setScan(scSummary);
      notify({
        type: 'success',
        title: `DAILY PIPELINE ${res?.status || scSummary?.status || 'DONE'}`,
        message:
          res?.message ||
          `${scSummary?.processed_instruments ?? 0}/${scSummary?.expected_instruments ?? 0} constituents scored for ${scSummary?.trade_date || ''}.`,
      });
      nseSwingQueryCache.invalidateAfterScan();
      await refreshCore();
      setRefreshTick((n) => n + 1);
    } catch (err: any) {
      notify({ type: 'error', title: 'DAILY SCAN FAILED', message: err?.message || 'Daily scan failed.' });
    } finally {
      setLoading(false);
    }
  };

  const handleTriggerIngestion = async (runType: string) => {
    notify({ type: 'info', title: 'INGESTION QUEUED', message: `Queued background ${runType} ingestion job...` });
    try {
      const res = await triggerNseSwingIngestion({
        run_type: runType,
        window_sessions: 300,
        delivery_days: 25,
        dry_run: ingDryRun,
        force_new: true,
      });
      notify({
        type: 'success',
        title: 'INGESTION SUBMITTED',
        message: `Background ${runType} run ${res.run_id?.slice(0, 10)} submitted (${res.status}).`,
      });
      setTimeout(() => {
        refreshCore();
        loadIngestionTab().catch(() => { });
      }, 2000);
    } catch (err: any) {
      notify({ type: 'error', title: 'INGESTION FAILED', message: err?.message || 'Failed to trigger ingestion.' });
    }
  };

  const handleEnterPaper = async (planId: string) => {
    try {
      const pt = await enterNseSwingPaperTrade(planId);
      notify({
        type: 'success',
        title: 'PAPER ENTRY RECORDED',
        message: `${pt.symbol}: ${pt.qty} sh @ ₹${pt.entry_price} (slippage ₹${pt.slippage}). No live order placed.`,
      });
      setSelectedDetail(null);
      await Promise.all([refreshCore(), loadPlansAndPaper()]);
    } catch (err: any) {
      notify({ type: 'error', title: 'PAPER ENTRY REJECTED', message: err?.message || 'Paper entry rejected.' });
    }
  };

  const handleClosePaper = async (pt: NseSwingPaperTrade) => {
    const raw = window.prompt(`Enter simulated paper exit price for ${pt.symbol} (Entry ₹${pt.entry_price}):`, String(pt.target_1));
    if (!raw) return;
    const px = Number(raw);
    if (!Number.isFinite(px) || px <= 0) return;
    try {
      const closed = await closeNseSwingPaperTrade(pt.paper_trade_id, px, 'MANUAL_PAPER_EXIT');
      notify({
        type: 'success',
        title: 'PAPER TRADE CLOSED',
        message: `${closed.symbol} @ ₹${closed.exit_price} — Net P&L: ${fmtInr(closed.net_pnl)} after statutory charges.`,
      });
      await Promise.all([refreshCore(), loadPlansAndPaper()]);
    } catch (err: any) {
      notify({ type: 'error', title: 'PAPER EXIT FAILED', message: err?.message || 'Failed closing paper trade.' });
    }
  };

  const handleRunBacktest = async () => {
    setBtRunning(true);
    try {
      const rep = await runNseSwingBacktest({
        start_date: btStart,
        end_date: btEnd,
        initial_capital: refCapital,
        risk_per_trade_pct: riskPct,
        exit_target_mode: btTargetMode,
        slippage_bps: 10.0,
      });
      setBtReport(rep);
      notify({
        type: 'success',
        title: 'BACKTEST COMPLETED',
        message: `${rep.total_trades} trades, Net P&L ${fmtInr(rep.net_pnl)}, Expectancy ${rep.expectancy_r}R.`,
      });
      if (rep.sample_size_warning) {
        notify({
          type: 'warning',
          title: 'BACKTEST SAMPLE WARNING',
          message: rep.sample_size_warning,
          dedupeKey: `bt_warn_${rep.backtest_id || `${btStart}_${btEnd}`}`,
          showToast: false,
        });
      }
      await Promise.all([refreshCore(), loadBacktestsTab()]);
    } catch (err: any) {
      notify({ type: 'error', title: 'BACKTEST FAILED', message: err?.message || 'Backtest failed.' });
    } finally {
      setBtRunning(false);
    }
  };

  const breadth = scan?.market_report?.selected_universe_breadth;
  const effFreshness = freshness || (universe?.session_freshness as MarketDataFreshnessSnapshot | undefined);
  const fStatus = effFreshness?.freshness_status || 'BEHIND';
  const isCurrent = fStatus === 'CURRENT';
  const freshnessLabel =
    fStatus === 'CURRENT'
      ? `${effFreshness?.expected_session_date || scan?.trade_date || ''} · Current`
      : fStatus === 'SCAN_NOT_RUN'
        ? `${effFreshness?.expected_session_date || ''} · Scan Pending`
        : fStatus === 'PARTIAL'
          ? `${effFreshness?.expected_session_date || ''} · Partial EOD`
          : fStatus === 'PROVIDER_DELAY'
            ? `${effFreshness?.expected_session_date || ''} · Provider Delay`
            : fStatus === 'INGESTION_FAILED'
              ? `${effFreshness?.expected_session_date || ''} · Ingest Failed`
              : fStatus === 'CALENDAR_UNKNOWN'
                ? 'Calendar Unknown'
                : `Behind · ${effFreshness?.missing_sessions_count ?? '?'}d`;

  const freshnessTooltip = effFreshness
    ? `Expected: ${effFreshness.expected_session_date || '—'} | Complete Data: ${effFreshness.latest_complete_data_session || '—'} | Scan: ${effFreshness.latest_completed_scan_session || '—'} | Status: ${fStatus}${effFreshness.freshness_reason ? ` — ${effFreshness.freshness_reason}` : ''}`
    : 'Evaluating NSE market-data freshness...';

  const isViewingHistorical = Boolean(scan && latestScanId && scan.run_id !== latestScanId);
  const sortedIndices = [...(scan?.market_report?.indices || [])].sort(
    (a, b) => (a.leadership_rank ?? 99) - (b.leadership_rank ?? 99)
  );
  const excludedTotalCount =
    rejectionsTotal ||
    ((scan?.state_counts?.REJECTED ?? 0) +
      (scan?.state_counts?.BLOCKED ?? 0) +
      (scan?.state_counts?.DATA_INCOMPLETE ?? 0) +
      (scan?.state_counts?.NO_SETUP ?? 0));
  const clearedTotalCount =
    (scan?.state_counts?.ENTRY_READY ?? 0) + (scan?.state_counts?.TRADE_CANDIDATE ?? 0);
  const provisionalTotalCount = scan?.state_counts?.PROVISIONAL_CANDIDATE ?? 0;
  const breadthPct = (breadth?.pct_above_ema20 ?? 0) * 100;
  const filteredDqEvents = dqEvents.filter((ev) => {
    const ls = (ev.lifecycle_status || 'ACTIVE').toUpperCase();
    if (dqLifecycleTab === 'current') return ls === 'ACTIVE' || ls === 'BLOCKING';
    if (dqLifecycleTab === 'quarantined') return ls === 'QUARANTINED';
    if (dqLifecycleTab === 'historical') return ls === 'RESOLVED' || ls === 'SUPERSEDED';
    return true;
  });

  // Scoped global refresh handlers (Part I: distinct operations, cache refresh NEVER re-ingests market data!)
  const handleRefreshCurrentTab = async () => {
    setRefreshMenuOpen(false);
    nseSwingQueryCache.invalidateTab(subView);
    await invalidateNseSwingBackendCache('tab', subView).catch(() => { });
    if (subView === 'dashboard') {
      await Promise.all([refreshCore(), loadBacktestsTab()]);
    } else if (subView === 'ledger' && scan) {
      await loadFilteredLedger(ledgerPage);
    } else if (subView === 'rejections' && scan) {
      await loadFilteredRejections();
    } else if (subView === 'plans_paper') {
      await loadPlansAndPaper();
    } else if (subView === 'ingestion') {
      await loadIngestionTab();
    } else if (subView === 'backtest') {
      await loadBacktestsTab();
    } else {
      setRefreshTick((n) => n + 1);
    }
    setLastUpdatedAt(Date.now());
    notify({
      type: 'info',
      title: 'TAB CACHE REFRESHED',
      message: `Reloaded current tab (${subView}) without re-ingesting market data.`,
      dedupeKey: `ref_tab_${subView}_${Math.floor(Date.now() / 3000)}`,
    });
  };

  const handleRefreshAllSummaries = async () => {
    setRefreshMenuOpen(false);
    nseSwingQueryCache.invalidateAllSummaries();
    await invalidateNseSwingBackendCache('summaries').catch(() => { });
    await refreshCore();
    setRefreshTick((n) => n + 1);
    notify({
      type: 'info',
      title: 'ALL SUMMARIES REFRESHED',
      message: 'Revalidated latest summary caches across all 11 tabs (immutable historical snapshots preserved).',
      dedupeKey: `ref_sum_${Math.floor(Date.now() / 3000)}`,
    });
  };

  const handleReingestLatestEod = async () => {
    setRefreshMenuOpen(false);
    const expDate = effFreshness?.expected_session_date || undefined;
    notify({
      type: 'info',
      title: 'RE-INGESTING LATEST EOD',
      message: `Submitting DAILY_INCREMENTAL ingestion for ${expDate || 'latest expected NSE session'}...`,
    });
    try {
      const res = await triggerNseSwingIngestion({
        run_type: 'DAILY_INCREMENTAL',
        target_trade_date: expDate,
        window_sessions: 300,
        delivery_days: 25,
        dry_run: false,
        force_new: true,
      });
      notify({
        type: 'success',
        title: 'EOD RE-INGESTION QUEUED',
        message: `Background DAILY_INCREMENTAL run ${res.run_id?.slice(0, 10) || ''} submitted for ${expDate || 'latest session'}.`,
      });
      setTimeout(() => {
        nseSwingQueryCache.invalidateAfterIngestion();
        refreshCore();
      }, 2500);
    } catch (err: any) {
      notify({ type: 'error', title: 'EOD RE-INGESTION FAILED', message: err?.message || 'Failed submitting EOD re-ingestion.' });
    }
  };

  const lastUpdatedText = new Date(lastUpdatedAt).toLocaleTimeString('en-IN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });

  const utilityControls = (
    <div className="nse-utility-group">
      {/* Shared Freshness Pill (Part B & I — same MarketDataFreshnessService across all 11 tabs) */}
      <span
        className={`nse-freshness-chip ${isCurrent ? 'is-current' : fStatus === 'INGESTION_FAILED' ? 'is-error' : 'is-warn'
          }`}
        title={`${freshnessTooltip} · Updated ${lastUpdatedText}`}
        data-freshness-status={fStatus}
      >
        {isCurrent ? (
          <CheckCircle2 size={11} aria-hidden="true" focusable="false" />
        ) : (
          <AlertTriangle size={11} aria-hidden="true" focusable="false" />
        )}
        <span>{freshnessLabel}</span>
      </span>

      {scanHistory.length > 0 && (
        <div className="nse-scan-picker">
          <History size={12} aria-hidden="true" focusable="false" className="text-sky-400 shrink-0" />
          <label htmlFor="nse-historical-scan-select" className="text-[11px] text-slate-400">
            Scan
          </label>
          <select
            id="nse-historical-scan-select"
            value={scan?.run_id || ''}
            onChange={(e) => handleSelectHistoricalScan(e.target.value)}
          >
            {scanHistory.map((h, idx) => (
              <option key={h.run_id} value={h.run_id} className="bg-[#0b111e] text-slate-200">
                {h.trade_date} · {fmtEnumLabel(h.status)} · {h.processed_instruments}/{h.expected_instruments}
                {idx === 0 ? ' (Latest)' : ''}
              </option>
            ))}
          </select>
          {isViewingHistorical && (
            <button
              type="button"
              onClick={() => handleSelectHistoricalScan(latestScanId)}
              className="ml-1 px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[10px]"
            >
              <span>Latest</span>
            </button>
          )}
        </div>
      )}

      <button
        type="button"
        onClick={() => setGuideModal({ tab: subView, initialMode: 'workflow' })}
        aria-label="Walkthrough"
        title="Walkthrough"
        data-tooltip="Walkthrough"
        className="nse-icon-sm"
      >
        <BookOpen size={14} aria-hidden="true" focusable="false" />
      </button>

      <button
        type="button"
        onClick={() => setGuideModal({ tab: subView, initialMode: 'tab_guide' })}
        aria-label="Guide"
        title="Guide"
        data-tooltip="Guide"
        className="nse-icon-sm"
      >
        <HelpCircle size={14} aria-hidden="true" focusable="false" />
      </button>
    </div>
  );

  return (
    <div className="nse-swing-root h-full flex flex-col bg-[#060a12] text-slate-100 overflow-hidden">
      {/* Unified Single-Row Top Bar: 11 Navigation Tabs + Inline Reload & Run Daily Scan */}
      <div className="nse-top-bar">
        <nav className="nse-swing-subnav" role="tablist" aria-label="NSE Swing Engine Views">
          {([
            { id: 'dashboard', label: 'Dashboard', icon: Activity },
            { id: 'phase23', label: 'Screener', icon: Filter },
            { id: 'phase4_research', label: 'Catalysts & News', icon: FileSearch },
            { id: 'phase5_paper', label: 'Paper Trading', icon: ShieldCheck },
            { id: 'phase6_hub', label: 'System & Audit', icon: ClipboardCheck },
            { id: 'ledger', label: 'Stock Ledger', icon: BarChart3 },
            { id: 'rejections', label: 'Exclusions', icon: ShieldAlert },
            { id: 'plans_paper', label: 'Trade Plans', icon: Briefcase },
            { id: 'ingestion', label: 'Data & Universe', icon: Database },
            { id: 'backtest', label: 'Backtest Lab', icon: TrendingUp },
            { id: 'my_workspace', label: 'My Workspace', icon: Compass, hasDot: wsUrgentCount > 0 },
            { id: 'multibagger', label: 'Multibagger Lab', icon: Award },
          ] as Array<{ id: SubView; label: string; icon: typeof Activity; hasDot?: boolean }>).map((tab) => {
            const Icon = tab.icon;
            const active = subView === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSubView(tab.id)}
                className={active ? 'nse-tab-active' : ''}
              >
                <Icon size={13} aria-hidden="true" focusable="false" />
                <span>{tab.label}</span>
                {tab.hasDot && <span className="nse-tab-dot" aria-label="Urgent alerts active" />}
              </button>
            );
          })}
        </nav>

        <div className="nse-top-actions">
          <div className="relative" ref={refreshMenuRef}>
            <button
              type="button"
              onClick={() => setRefreshMenuOpen((o) => !o)}
              disabled={loading}
              aria-label="Refresh Options"
              aria-expanded={refreshMenuOpen}
              title="Refresh Options"
              data-tooltip="Refresh Options"
              className={`nse-icon-btn ${refreshMenuOpen ? 'border-sky-400/50 text-sky-300' : ''}`}
            >
              <RefreshCw
                size={14}
                aria-hidden="true"
                focusable="false"
                className={loading || cacheStats.isRevalidating ? 'animate-spin' : ''}
              />
            </button>
            {refreshMenuOpen && (
              <div className="nse-refresh-popover" role="menu" aria-label="Scoped Refresh Actions">
                <div className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400 flex items-center justify-between border-b border-slate-800/80 mb-1">
                  <span>Refresh Scope</span>
                  <span className="font-mono text-sky-300">{cacheStats.hitRatioPct}% hit</span>
                </div>
                <button type="button" role="menuitem" onClick={handleRefreshCurrentTab} className="nse-refresh-item">
                  <RefreshCw size={13} className="text-sky-400 mt-0.5 shrink-0" />
                  <div>
                    <div className="text-[12px] font-semibold text-white">Refresh Current Tab</div>
                    <div className="text-[10px] text-slate-400">Invalidate active tab cache only (no re-ingest)</div>
                  </div>
                </button>
                <button type="button" role="menuitem" onClick={handleRefreshAllSummaries} className="nse-refresh-item">
                  <Activity size={13} className="text-emerald-400 mt-0.5 shrink-0" />
                  <div>
                    <div className="text-[12px] font-semibold text-white">Refresh All Summaries</div>
                    <div className="text-[10px] text-slate-400">Revalidate latest tab summaries (keep history)</div>
                  </div>
                </button>
                <div className="h-px bg-slate-800/80 my-1" />
                <button type="button" role="menuitem" onClick={handleReingestLatestEod} className="nse-refresh-item">
                  <Database size={13} className="text-amber-400 mt-0.5 shrink-0" />
                  <div>
                    <div className="text-[12px] font-semibold text-white">Re-Ingest Latest EOD Data</div>
                    <div className="text-[10px] text-slate-400">
                      Fetch missing candles &amp; delivery ({effFreshness?.expected_session_date || 'latest'})
                    </div>
                  </div>
                </button>
                <button type="button" role="menuitem" onClick={() => handleRunDailyScan(false)} className="nse-refresh-item">
                  <Play size={13} className="text-blue-400 mt-0.5 shrink-0" />
                  <div>
                    <div className="text-[12px] font-semibold text-white">Run Full Daily Scan</div>
                    <div className="text-[10px] text-slate-400">Check freshness, catch up EOD &amp; score 501 stocks</div>
                  </div>
                </button>
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={() => handleRunDailyScan(false)}
            disabled={loading}
            className="nse-primary-btn"
          >
            <Play size={12} aria-hidden="true" focusable="false" />
            <span>Run Daily Scan</span>
          </button>
        </div>
      </div>

      {/* Main Content Area */}
      <div className="flex-1 overflow-y-auto px-5 py-3.5 space-y-4">
        {/* ================================================================= */}
        {/* SUB-VIEW 1: DASHBOARD                                             */}
        {/* ================================================================= */}
        {subView === 'dashboard' && (
          <>
            <div className="flex items-center justify-end">{utilityControls}</div>
            {!scan ? (
              <div className="nse-panel p-8 text-center space-y-3">
                <AlertTriangle size={28} className="text-amber-400 mx-auto" />
                <h3 className="text-sm font-bold text-white">No Daily Scan Persisted Yet</h3>
                <p className="text-xs text-slate-400 max-w-xl mx-auto">
                  Ensure market data and historical bars are ingested in <strong>Data &amp; Universe</strong>, then click <strong>Run Daily Scan</strong> to evaluate every constituent.
                </p>
              </div>
            ) : (
              <>
                {/* Executive KPI Strip */}
                <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label">
                      <span>Active Scan</span>
                      <span
                        title={scan.source_health?.partial_warning || undefined}
                        className={`nse-pill ${scan.status === 'COMPLETE'
                          ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                          : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                          }`}
                      >
                        {fmtEnumLabel(scan.status)} · {scan.completion_pct}%
                      </span>
                    </div>
                    <div className="nse-kpi-value font-mono">{scan.trade_date}</div>
                    <div className="nse-kpi-sub font-mono">
                      <span>Run #{scan.run_id.slice(0, 8)}</span>
                    </div>
                  </div>

                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label">
                      <span>Universe Coverage</span>
                    </div>
                    <div className="nse-kpi-value font-mono">
                      {scan.processed_instruments}{' '}
                      <span className="text-sm font-normal text-slate-400">/ {scan.expected_instruments}</span>
                    </div>
                    <div className="nse-kpi-sub">
                      <span>{scan.state_counts?.DATA_INCOMPLETE ?? 0} incomplete</span>
                      <span className="text-slate-600">·</span>
                      <span>{scan.failed_instruments} failed</span>
                    </div>
                  </div>

                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label">
                      <span>Market Regime</span>
                      <span className="font-mono text-[11px] text-slate-300 font-semibold">{scan.market_score}/10</span>
                    </div>
                    <div
                      className={`nse-kpi-value ${scan.market_regime === 'RISK_OFF'
                        ? 'text-rose-400'
                        : scan.market_regime === 'STRONG_UPTREND'
                          ? 'text-emerald-400'
                          : 'text-sky-300'
                        }`}
                    >
                      {fmtEnumLabel(scan.market_regime)}
                    </div>
                    <div className="nse-bar-track w-full mt-0.5">
                      <div
                        className="nse-bar-fill"
                        style={{
                          width: `${Math.min(100, Math.max(4, (scan.market_score ?? 0) * 10))}%`,
                          background:
                            scan.market_regime === 'RISK_OFF'
                              ? '#fb7185'
                              : scan.market_regime === 'STRONG_UPTREND'
                                ? '#34d399'
                                : '#38bdf8',
                        }}
                      />
                    </div>
                  </div>

                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label">
                      <span>Universe Breadth</span>
                      <span className="font-mono text-[11px] text-slate-400">&gt; 20 EMA</span>
                    </div>
                    <div className="nse-kpi-value font-mono">{breadthPct.toFixed(1)}%</div>
                    <div className="space-y-1">
                      <div className="nse-bar-track w-full">
                        <div
                          className="nse-bar-fill"
                          style={{
                            width: `${Math.min(100, Math.max(2, breadthPct))}%`,
                            background: breadthPct >= 60 ? '#34d399' : breadthPct >= 45 ? '#38bdf8' : '#fb7185',
                          }}
                        />
                      </div>
                      <div className="nse-kpi-sub font-mono text-[10px]">
                        <span className="text-emerald-300">{breadth?.advances ?? 0} Adv</span>
                        <span className="text-slate-600">/</span>
                        <span className="text-rose-300">{breadth?.declines ?? 0} Dec</span>
                        <span className="text-slate-500">({breadth?.advance_decline_ratio ?? 0}x)</span>
                      </div>
                    </div>
                  </div>

                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label">
                      <span>Qualified Setups</span>
                    </div>
                    <div className="nse-kpi-value font-mono flex items-baseline gap-2">
                      <span className="text-emerald-400">{clearedTotalCount}</span>
                      <span className="text-xs font-medium text-amber-300">
                        {provisionalTotalCount} provisional
                      </span>
                    </div>
                    <div className="nse-kpi-sub">
                      <span className="text-indigo-300">
                        {scan.state_counts?.PRE_BREAKOUT_WATCHLIST ?? 0} pre-breakout watch
                      </span>
                    </div>
                  </div>

                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label">
                      <span>Excluded</span>
                    </div>
                    <div className="nse-kpi-value font-mono text-rose-400">
                      {(scan.state_counts?.REJECTED ?? 0) + (scan.state_counts?.BLOCKED ?? 0)}
                    </div>
                    <div className="nse-kpi-sub">
                      <span>{scan.state_counts?.BLOCKED ?? 0} blocked</span>
                      <span className="text-slate-600">·</span>
                      <span>{(scan.state_counts?.WATCHLIST ?? 0) + (scan.state_counts?.NO_SETUP ?? 0)} no setup</span>
                    </div>
                  </div>
                </div>

                {/* Active Index Leadership & Breadth Heatmap */}
                <div className="nse-panel overflow-hidden">
                  <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-3">
                    <h2 className="text-sm font-semibold text-white">{activeIndexCount}-Index Leadership &amp; Breadth</h2>
                    <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                      <span className="nse-pill bg-slate-800/60 text-slate-300 border-slate-700">
                        20D Highs <strong className="text-white ml-1">{breadth?.new_20d_highs ?? 0}</strong>
                      </span>
                      <span className="nse-pill bg-slate-800/60 text-slate-300 border-slate-700">
                        52W Highs <strong className="text-white ml-1">{breadth?.new_52w_highs ?? 0}</strong>
                      </span>
                      <span className="nse-pill bg-slate-800/60 text-slate-300 border-slate-700">
                        Eq-Wt 5D{' '}
                        <strong
                          className={`ml-1 ${(breadth?.equal_weight_5d_return ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}
                        >
                          {fmtPct(breadth?.equal_weight_5d_return, true)}
                        </strong>
                      </span>
                    </div>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left">
                          <th className="py-2.5 px-3">Rank</th>
                          <th className="py-2.5 px-3">Index</th>
                          <th className="py-2.5 px-3">Type</th>
                          <th className="py-2.5 px-3 text-right">Close</th>
                          <th className="py-2.5 px-3 text-right">1D</th>
                          <th className="py-2.5 px-3 text-right">3D</th>
                          <th className="py-2.5 px-3 text-right">5D</th>
                          <th className="py-2.5 px-3 text-right">RS vs Nifty</th>
                          <th className="py-2.5 px-3 text-right">&gt; 20 EMA</th>
                          <th className="py-2.5 px-3 text-right">Adv / Dec</th>
                          <th className="py-2.5 px-3">Participation</th>
                        </tr>
                      </thead>
                      <tbody>
                        {sortedIndices.map((idx) => {
                          const emaPct = Math.round((idx.members_above_ema20_pct ?? 0) * 100);
                          const isTopLeader = (idx.leadership_rank ?? 99) <= 3;
                          return (
                            <tr key={idx.index_code}>
                              <td className="py-2 px-3 font-mono">
                                <span
                                  className={`nse-pill font-mono ${isTopLeader
                                    ? 'bg-sky-500/15 text-sky-300 border-sky-500/30'
                                    : 'bg-slate-800/60 text-slate-400 border-slate-700'
                                    }`}
                                >
                                  #{idx.leadership_rank}
                                </span>
                              </td>
                              <td className="py-2 px-3 font-semibold text-slate-100">{idx.display_name}</td>
                              <td className="py-2 px-3">
                                <span className="text-[11px] text-slate-400">{fmtEnumLabel(idx.index_kind)}</span>
                              </td>
                              <td className="py-2 px-3 text-right font-mono text-slate-200">
                                {idx.close ? idx.close.toLocaleString('en-IN', { maximumFractionDigits: 2 }) : '—'}
                              </td>
                              <td className={`py-2 px-3 text-right font-mono ${(idx.returns?.['1d'] ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                                {fmtPct(idx.returns?.['1d'], true)}
                              </td>
                              <td className={`py-2 px-3 text-right font-mono ${(idx.returns?.['3d'] ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                                {fmtPct(idx.returns?.['3d'], true)}
                              </td>
                              <td className={`py-2 px-3 text-right font-mono font-semibold ${(idx.returns?.['5d'] ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                {fmtPct(idx.returns?.['5d'], true)}
                              </td>
                              <td className={`py-2 px-3 text-right font-mono font-semibold ${(idx.rs_vs_nifty_5d ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                                {fmtPct(idx.rs_vs_nifty_5d, true)}
                              </td>
                              <td className="py-2 px-3 text-right font-mono">
                                <div className="inline-flex items-center justify-end gap-2">
                                  <div className="nse-bar-track w-11 hidden md:block">
                                    <div
                                      className="nse-bar-fill"
                                      style={{
                                        width: `${Math.min(100, Math.max(4, emaPct))}%`,
                                        background: emaPct >= 70 ? '#34d399' : emaPct >= 50 ? '#38bdf8' : '#fbbf24',
                                      }}
                                    />
                                  </div>
                                  <span className="text-slate-200">{emaPct}%</span>
                                  <span className="text-[10px] text-slate-500">
                                    ({idx.members_above_ema20_count}/{idx.valid_member_count})
                                  </span>
                                </div>
                              </td>
                              <td className="py-2 px-3 text-right font-mono text-slate-300">
                                <span className="text-emerald-300">{idx.advances}</span>
                                <span className="text-slate-600"> / </span>
                                <span className="text-rose-300">{idx.declines}</span>
                              </td>
                              <td className="py-2 px-3">
                                <span
                                  className={`nse-pill ${idx.participation_quality === 'BROAD_PARTICIPATION'
                                    ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                                    : idx.participation_quality === 'CONCENTRATED_IN_FEW_WEIGHTS'
                                      ? 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                                      : 'bg-slate-800/60 text-slate-300 border-slate-700'
                                    }`}
                                >
                                  {fmtEnumLabel(idx.participation_quality)}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Candidate Queues: Cleared vs Provisional vs Pre-Breakout */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  {[
                    {
                      title: 'Cleared Candidates',
                      subtitle: 'All technical, risk & corporate gates verified',
                      items: clearedCandidates,
                      dotColor: '#34d399',
                      accentText: 'text-emerald-300',
                      emptyHeadline: 'No Cleared Plans',
                      emptyText:
                        scan.source_health?.corporate_events_feed_verified === false
                          ? `Mandatory corporate filings feed incomplete (ELIG-009). No trade plans issued on ${scan.trade_date} without full clearance.`
                          : `No stocks cleared every hard gate on ${scan.trade_date}.`,
                    },
                    {
                      title: 'Provisional Setups',
                      subtitle: 'Technical & risk gates pass · awaiting corporate clearance',
                      items: provisionalCandidates,
                      dotColor: '#fbbf24',
                      accentText: 'text-amber-300',
                      emptyHeadline: 'No Provisional Setups',
                      emptyText: `No technical breakouts awaiting corporate clearance on ${scan.trade_date}.`,
                    },
                    {
                      title: 'Pre-Breakout Watch',
                      subtitle: 'Strong trend & RS within 2% of breakout level',
                      items: preBreakouts.slice(0, 12),
                      dotColor: '#818cf8',
                      accentText: 'text-indigo-300',
                      emptyHeadline: 'No Pre-Breakout Watchlist',
                      emptyText: `None within 2% pre-breakout zone on ${scan.trade_date}.`,
                    },
                  ].map((panel) => (
                    <div key={panel.title} className="nse-panel p-4 flex flex-col gap-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="space-y-0.5 min-w-0">
                          <div className="flex items-center gap-2">
                            <span
                              className="inline-block rounded-full shrink-0"
                              style={{ width: 8, height: 8, backgroundColor: panel.dotColor }}
                            />
                            <h3 className="text-sm font-semibold text-white">{panel.title}</h3>
                          </div>
                          <div className="text-[11px] text-slate-400">{panel.subtitle}</div>
                        </div>
                        <span className="nse-count-pill shrink-0">{panel.items.length}</span>
                      </div>

                      {panel.items.length === 0 ? (
                        <div className="flex-1 flex flex-col items-center justify-center p-5 text-center rounded-lg bg-[#070b12] border border-slate-800/60 space-y-1">
                          <div className="text-xs font-semibold text-slate-300">{panel.emptyHeadline}</div>
                          <div className="text-[11px] text-slate-500 max-w-md leading-snug">{panel.emptyText}</div>
                        </div>
                      ) : (
                        <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                          {panel.items.map((r) => (
                            <div
                              key={r.symbol}
                              onClick={() => handleOpenDetail(r.symbol)}
                              className="nse-candidate-card space-y-1.5"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="flex items-center gap-2 min-w-0">
                                  <span className="font-mono font-bold text-white text-sm">
                                    {r.rank ? `#${r.rank} ` : ''}{r.symbol}
                                  </span>
                                  <span className="nse-pill bg-slate-800/60 text-slate-300 border-slate-700 text-[10px]">
                                    {fmtEnumLabel(r.breakout_type || 'PRE_BREAKOUT')}
                                  </span>
                                </div>
                                <div className="flex items-center gap-1.5 shrink-0">
                                  <span
                                    className={`nse-pill font-mono ${r.state === 'PROVISIONAL_CANDIDATE'
                                      ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                                      : 'bg-sky-500/15 text-sky-300 border-sky-500/35'
                                      }`}
                                  >
                                    {r.score.toFixed(1)}
                                  </span>
                                  <ChevronRight size={14} className="text-slate-500" />
                                </div>
                              </div>
                              <div className="text-[11px] font-mono text-slate-400 flex items-center justify-between">
                                <span>Vol {r.volume_ratio_20d != null ? `${r.volume_ratio_20d.toFixed(2)}x` : '—'}</span>
                                <span className={(r.rs_vs_nifty_5d_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                                  RS 5D {fmtPct(r.rs_vs_nifty_5d_pct)}
                                </span>
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </>
            )}
          </>
        )}

        {/* ================================================================= */}
        {/* SUB-VIEW 2: STOCK LEDGER & INSIGHT REPORTS                        */}
        {/* ================================================================= */}
        {subView === 'ledger' && (
          <div className="space-y-4">
            {/* Compact Header + Inline Search, Filter Popover & State Chips */}
            <div className="nse-panel p-3.5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-sm font-semibold text-white">All-Stock Scan Ledger</h2>
                <div className="flex flex-wrap items-center gap-2">
                  {scan && (
                    <a
                      href={getNseSwingExportCsvUrl(scan.run_id, false)}
                      className="nse-ghost-btn"
                    >
                      <Download size={12} aria-hidden="true" focusable="false" />
                      <span>Export CSV</span>
                    </a>
                  )}
                  {utilityControls}
                </div>
              </div>

              {/* Single Inline Filter Bar: Search + Filter Popover + Quick State Chips */}
              <div className="flex flex-wrap items-center justify-between gap-2.5 pt-2.5 border-t border-slate-800/70">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <div className="flex items-center gap-1.5 bg-[#070b12] border border-slate-700 rounded px-2.5 py-1">
                    <Search size={13} aria-hidden="true" focusable="false" className="text-slate-400" />
                    <input
                      value={filterSearch}
                      onChange={(e) => setFilterSearch(e.target.value)}
                      placeholder="Search symbol / company..."
                      className="bg-transparent border-transparent p-0 outline-none text-xs w-44"
                    />
                  </div>

                  {/* Filter Popover Trigger (houses Index, State, Breakout, Min Score, Sort & Apply) */}
                  <div className="relative" ref={ledgerFilterRef}>
                    <button
                      type="button"
                      onClick={() => setLedgerFiltersOpen((v) => !v)}
                      aria-expanded={ledgerFiltersOpen}
                      className={`nse-primary-btn ${ledgerFiltersOpen ? 'border-sky-400' : ''}`}
                      style={{ height: 30, padding: '0 12px' }}
                    >
                      <Filter size={12} aria-hidden="true" focusable="false" />
                      <span>Filter</span>
                      {activeLedgerFilterCount > 0 && (
                        <span className="ml-0.5 px-1.5 py-0.5 rounded-full bg-black/75 text-[10px] font-mono text-sky-200">
                          {activeLedgerFilterCount}
                        </span>
                      )}
                    </button>

                    {ledgerFiltersOpen && (
                      <div className="nse-filter-popover space-y-3" role="dialog" aria-label="Stock Ledger Filters">
                        <div className="flex items-center justify-between">
                          <span className="text-xs font-semibold text-white">Filter &amp; Sort Ledger</span>
                          <button
                            type="button"
                            onClick={() => {
                              setFilterIndex('');
                              setFilterState('');
                              setFilterBreakout('');
                              setFilterMinScore('');
                              setLedgerSortBy('score');
                              setLedgerSortDir('desc');
                            }}
                            className="bg-transparent text-[11px] text-slate-400 hover:text-sky-300 px-1 py-0.5"
                          >
                            Reset
                          </button>
                        </div>

                        <div className="grid grid-cols-1 gap-2.5 text-xs">
                          <div>
                            <label className="text-[11px] text-slate-400 block mb-1">Index</label>
                            <select value={filterIndex} onChange={(e) => setFilterIndex(e.target.value)} className="w-full text-xs">
                              <option value="">All {activeIndexCount} Indices</option>
                              {activeIndices.map((c) => <option key={c} value={c}>{formatIndexLabel(c)}</option>)}
                            </select>
                          </div>

                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="text-[11px] text-slate-400 block mb-1">State</label>
                              <select value={filterState} onChange={(e) => setFilterState(e.target.value)} className="w-full text-xs">
                                <option value="">All States</option>
                                {['ENTRY_READY', 'TRADE_CANDIDATE', 'PROVISIONAL_CANDIDATE', 'PRE_BREAKOUT_WATCHLIST', 'WATCHLIST', 'NO_SETUP', 'REJECTED', 'BLOCKED', 'DATA_INCOMPLETE'].map((st) => (
                                  <option key={st} value={st}>{fmtEnumLabel(st)}</option>
                                ))}
                              </select>
                            </div>

                            <div>
                              <label className="text-[11px] text-slate-400 block mb-1">Breakout</label>
                              <select value={filterBreakout} onChange={(e) => setFilterBreakout(e.target.value)} className="w-full text-xs">
                                <option value="">All Breakouts</option>
                                <option value="HIGH_52W">52W High</option>
                                <option value="HIGH_50D">50D High</option>
                                <option value="HIGH_20D">20D High</option>
                                <option value="RANGE_5_20D">Range Breakout</option>
                              </select>
                            </div>
                          </div>

                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="text-[11px] text-slate-400 block mb-1">Min Score</label>
                              <input
                                type="number"
                                value={filterMinScore}
                                onChange={(e) => setFilterMinScore(e.target.value)}
                                placeholder="Min score"
                                className="w-full text-xs font-mono"
                              />
                            </div>

                            <div>
                              <label className="text-[11px] text-slate-400 block mb-1">Sort By</label>
                              <select
                                value={`${ledgerSortBy}:${ledgerSortDir}`}
                                onChange={(e) => {
                                  const [sb, sd] = e.target.value.split(':') as [typeof ledgerSortBy, 'asc' | 'desc'];
                                  setLedgerSortBy(sb);
                                  setLedgerSortDir(sd);
                                }}
                                className="w-full text-xs"
                              >
                                <option value="score:desc">Score (High → Low)</option>
                                <option value="return_5d:desc">5D Return (High → Low)</option>
                                <option value="rs_nifty_5d:desc">RS vs Nifty (High → Low)</option>
                                <option value="volume_ratio:desc">Volume Ratio (High → Low)</option>
                                <option value="symbol:asc">Symbol (A → Z)</option>
                              </select>
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800">
                          <button
                            type="button"
                            onClick={() => setLedgerFiltersOpen(false)}
                            className="nse-ghost-btn"
                          >
                            Close
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              loadFilteredLedger(1);
                              setLedgerFiltersOpen(false);
                            }}
                            className="nse-primary-btn"
                            style={{ height: 29, padding: '0 12px' }}
                          >
                            Apply
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                {/* Quick State Filter Chips (Inline with Search & Filter Apply Button) */}
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  {[
                    { key: '', label: 'All', count: scan?.processed_instruments ?? ledgerTotal },
                    { key: 'PROVISIONAL_CANDIDATE', label: 'Provisional', count: scan?.state_counts?.PROVISIONAL_CANDIDATE ?? 0 },
                    { key: 'PRE_BREAKOUT_WATCHLIST', label: 'Pre-Breakout', count: scan?.state_counts?.PRE_BREAKOUT_WATCHLIST ?? 0 },
                    { key: 'REJECTED', label: 'Rejected', count: scan?.state_counts?.REJECTED ?? 0 },
                    { key: 'BLOCKED', label: 'Blocked', count: scan?.state_counts?.BLOCKED ?? 0 },
                    { key: 'DATA_INCOMPLETE', label: 'Incomplete', count: scan?.state_counts?.DATA_INCOMPLETE ?? 0 },
                  ].map((chip) => (
                    <button
                      key={chip.key || 'ALL'}
                      type="button"
                      onClick={() => setFilterState(chip.key)}
                      className={`px-2.5 py-1 rounded-full border text-xs transition-colors ${filterState === chip.key
                        ? 'bg-sky-500/20 text-sky-200 border-sky-500/45 font-semibold'
                        : 'bg-[#070b12] text-slate-300 border-slate-800 hover:border-slate-700'
                        }`}
                    >
                      <span>{chip.label}</span>
                      <span className="font-mono text-[10px] text-slate-400">{chip.count}</span>
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="nse-panel overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left">
                    <th className="py-2.5 px-3">Rank</th>
                    <th className="py-2.5 px-3">Symbol</th>
                    <th className="py-2.5 px-3">Indices</th>
                    <th className="py-2.5 px-3">Benchmark</th>
                    <th className="py-2.5 px-3 text-right">Close</th>
                    <th className="py-2.5 px-3 text-right">5D Ret</th>
                    <th className="py-2.5 px-3 text-right">RS Nifty</th>
                    <th className="py-2.5 px-3 text-right">Vol / Deliv</th>
                    <th className="py-2.5 px-3 text-right">Score</th>
                    <th className="py-2.5 px-3">State</th>
                    <th className="py-2.5 px-3">Primary Reason</th>
                    <th className="py-2.5 px-3 text-right">Report</th>
                  </tr>
                </thead>
                <tbody>
                  {ledgerRows.map((r) => (
                    <React.Fragment key={r.symbol}>
                      <tr>
                        <td className="py-2.5 px-3 font-mono text-emerald-400 font-semibold">{r.rank ? `#${r.rank}` : '—'}</td>
                        <td className="py-2.5 px-3">
                          <div className="font-mono font-bold text-white">{r.symbol}</div>
                          <div className="text-[11px] text-slate-400 truncate max-w-[160px]">{r.company_name}</div>
                        </td>
                        <td className="py-2.5 px-3 text-[11px] text-slate-400 max-w-[140px] truncate" title={r.index_memberships.join(', ')}>
                          {r.index_memberships.map((m) => m.replace('NIFTY_', '')).join(', ')}
                        </td>
                        <td className="py-2.5 px-3 text-[11px]">
                          <div className="text-slate-200 truncate max-w-[130px]">{r.primary_benchmark_id}</div>
                          <div className="text-[10px] text-slate-500">{fmtEnumLabel(r.benchmark_type)}</div>
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono text-slate-200">{fmtInr(r.last_close)}</td>
                        <td className={`py-2.5 px-3 text-right font-mono ${(r.return_5d_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {fmtPct(r.return_5d_pct)}
                        </td>
                        <td className={`py-2.5 px-3 text-right font-mono ${(r.rs_vs_nifty_5d_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                          {fmtPct(r.rs_vs_nifty_5d_pct)}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono text-slate-300">
                          {r.volume_ratio_20d != null ? `${r.volume_ratio_20d.toFixed(2)}x` : '—'} / {r.delivery_ratio_20d != null ? `${r.delivery_ratio_20d.toFixed(2)}x` : '—'}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono">
                          <button
                            onClick={() => setExpandedRow(expandedRow === r.symbol ? null : r.symbol)}
                            className="bg-transparent font-bold text-sky-300 underline decoration-dotted px-1 py-0.5"
                            title="Expand 100-point score breakdown"
                          >
                            {r.score.toFixed(1)}
                          </button>
                        </td>
                        <td className="py-2.5 px-3">
                          <span className={`nse-pill ${stateStyle(r.state)}`}>{fmtEnumLabel(r.state)}</span>
                        </td>
                        <td className="py-2.5 px-3 text-[11px] text-slate-400 max-w-[220px] truncate" title={r.decision_summary}>
                          {r.failed_rules.length > 0 ? `${r.failed_rules[0].rule_id}: ${r.failed_rules[0].message}` : 'All gates passed'}
                        </td>
                        <td className="py-2.5 px-3 text-right">
                          <button
                            onClick={() => handleOpenDetail(r.symbol)}
                            className="px-2.5 py-1 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30 hover:bg-sky-500/25 text-[11px]"
                          >
                            Inspect
                          </button>
                        </td>
                      </tr>
                      {expandedRow === r.symbol && (
                        <tr className="bg-[#070b12]">
                          <td colSpan={12} className="p-3">
                            <div className="grid grid-cols-2 md:grid-cols-7 gap-2">
                              {Object.entries(r.score_breakdown?.categories || {}).map(([ck, cv]) => (
                                <div key={ck} className="p-2.5 rounded-lg bg-[#0b111e] border border-slate-800">
                                  <div className="text-[10px] text-slate-400">{fmtEnumLabel(ck)}</div>
                                  <div className="text-xs font-mono font-bold text-white mt-0.5">{cv.earned} / {cv.max}</div>
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Pagination */}
            <div className="flex items-center justify-between text-xs text-slate-400">
              <span className="font-mono">
                Page {ledgerPage} of {Math.max(1, Math.ceil(ledgerTotal / 25))} · {ledgerTotal} unique constituents
              </span>
              <div className="flex items-center gap-2">
                <button disabled={ledgerPage <= 1} onClick={() => loadFilteredLedger(ledgerPage - 1)} className="nse-ghost-btn">Prev</button>
                <button disabled={ledgerPage * 25 >= ledgerTotal} onClick={() => loadFilteredLedger(ledgerPage + 1)} className="nse-ghost-btn">Next</button>
              </div>
            </div>
          </div>
        )}

        {/* ================================================================= */}
        {/* SUB-VIEW 3: EXCLUSIONS & FUNNEL AUDIT                             */}
        {/* ================================================================= */}
        {subView === 'rejections' && (
          <div className="space-y-4">
            {/* Exclusion Summary KPI Strip (Shows removed tab count clearly inside) */}
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Unique Excluded</span></div>
                <div className="nse-kpi-value font-mono text-rose-400">
                  {excludedTotalCount}{' '}
                  <span className="text-xs font-normal text-slate-500">/ {scan?.processed_instruments ?? 501}</span>
                </div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Rejected</span></div>
                <div className="nse-kpi-value font-mono text-rose-300">
                  {rejectionMeta.uniqueRejected || (scan?.state_counts?.REJECTED ?? 0)}
                </div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Blocked (Surveillance / REIT)</span></div>
                <div className="nse-kpi-value font-mono text-red-300">
                  {rejectionMeta.uniqueBlocked || (scan?.state_counts?.BLOCKED ?? 0)}
                </div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Incomplete (&lt;200d)</span></div>
                <div className="nse-kpi-value font-mono text-slate-200">
                  {rejectionMeta.uniqueDataIncomplete || (scan?.state_counts?.DATA_INCOMPLETE ?? 0)}
                </div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Failed Rule Evaluations</span></div>
                <div className="nse-kpi-value font-mono text-amber-300">{rejectionMeta.totalFailedRules}</div>
              </div>
            </div>

            {/* Unified Search + Filter Popover + Export + Utility Controls */}
            <div className="nse-panel p-3.5 flex flex-wrap items-center justify-between gap-2.5">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {rejViewMode === 'list' && (
                  <div className="flex items-center gap-1.5 bg-[#070b12] border border-slate-700 rounded px-2.5 py-1">
                    <Search size={13} aria-hidden="true" focusable="false" className="text-slate-400" />
                    <input
                      value={rejSearch}
                      onChange={(e) => setRejSearch(e.target.value)}
                      placeholder="Search symbol / company..."
                      className="bg-transparent border-transparent p-0 outline-none text-xs w-48"
                    />
                  </div>
                )}

                <div className="relative" ref={rejFilterRef}>
                  <button
                    type="button"
                    onClick={() => setRejFiltersOpen((v) => !v)}
                    aria-expanded={rejFiltersOpen}
                    className={`nse-primary-btn ${rejFiltersOpen ? 'border-sky-400' : ''}`}
                    style={{ height: 30, padding: '0 12px' }}
                  >
                    <Filter size={12} aria-hidden="true" focusable="false" />
                    <span>Filter</span>
                    {activeRejFilterCount > 0 && (
                      <span className="ml-0.5 px-1.5 py-0.5 rounded-full bg-black/75 text-[10px] font-mono text-sky-200">
                        {activeRejFilterCount}
                      </span>
                    )}
                  </button>

                  {rejFiltersOpen && (
                    <div className="nse-filter-popover space-y-3" role="dialog" aria-label="Exclusions Filters">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-white">Filter Exclusions</span>
                        <button
                          type="button"
                          onClick={() => {
                            setRejViewMode('list');
                            setRejStateFilter('');
                            setRejRuleFilter('');
                            setRejSearch('');
                          }}
                          className="bg-transparent text-[11px] text-slate-400 hover:text-sky-300 px-1 py-0.5"
                        >
                          Reset
                        </button>
                      </div>

                      <div className="grid grid-cols-1 gap-2.5 text-xs">
                        <div>
                          <label className="text-[11px] text-slate-400 block mb-1">View</label>
                          <select
                            value={rejViewMode}
                            onChange={(e) => setRejViewMode(e.target.value as 'list' | 'funnel')}
                            className="w-full text-xs"
                          >
                            <option value="list">Excluded Securities ({rejectionMeta.uniqueExcluded})</option>
                            <option value="funnel">Rejection Funnel &amp; Sensitivity</option>
                          </select>
                        </div>

                        {rejViewMode === 'list' && (
                          <>
                            <div>
                              <label className="text-[11px] text-slate-400 block mb-1">Exclusion State</label>
                              <select
                                value={rejStateFilter}
                                onChange={(e) => setRejStateFilter(e.target.value)}
                                className="w-full text-xs"
                              >
                                <option value="">All Excluded ({rejectionMeta.uniqueExcluded})</option>
                                <option value="REJECTED">Rejected ({rejectionMeta.uniqueRejected})</option>
                                <option value="BLOCKED">Blocked ({rejectionMeta.uniqueBlocked})</option>
                                <option value="DATA_INCOMPLETE">Incomplete ({rejectionMeta.uniqueDataIncomplete})</option>
                              </select>
                            </div>

                            <div>
                              <label className="text-[11px] text-slate-400 block mb-1">Failed Rule</label>
                              <select
                                value={rejRuleFilter}
                                onChange={(e) => setRejRuleFilter(e.target.value)}
                                className="w-full text-xs font-mono"
                              >
                                <option value="">All Rules</option>
                                {Object.entries(rejectionFreq).map(([rid, cnt]) => (
                                  <option key={rid} value={rid}>
                                    {rid} ({cnt})
                                  </option>
                                ))}
                              </select>
                            </div>
                          </>
                        )}
                      </div>

                      <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800">
                        <button
                          type="button"
                          onClick={() => setRejFiltersOpen(false)}
                          className="nse-ghost-btn"
                        >
                          Close
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            if (rejViewMode === 'list') loadFilteredRejections(1);
                            setRejFiltersOpen(false);
                          }}
                          className="nse-primary-btn"
                          style={{ height: 29, padding: '0 12px' }}
                        >
                          Apply
                        </button>
                      </div>
                    </div>
                  )}
                </div>

                {rejViewMode === 'funnel' && (
                  <span className="text-xs font-medium text-indigo-300">Rejection Funnel &amp; Sensitivity</span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {scan && rejViewMode === 'list' && (
                  <a href={getNseSwingExportCsvUrl(scan.run_id, true)} className="nse-ghost-btn">
                    <Download size={12} aria-hidden="true" focusable="false" />
                    <span>Export CSV</span>
                  </a>
                )}
                {utilityControls}
              </div>
            </div>

            {rejViewMode === 'funnel' && scan ? (
              <RejectionFunnelPanel runId={scan.run_id} onInspectStock={handleOpenDetail} />
            ) : (
              <div className="space-y-3">
                {rejections.length === 0 && (
                  <div className="nse-panel p-6 text-center text-xs text-slate-400">
                    No excluded securities match your current search or filter criteria.
                  </div>
                )}
                <div className="space-y-2.5">
                  {rejections.map((item) => {
                    const allReasons: any[] = item.reasons || [];
                    const isExpanded = expandedRejSymbol === item.symbol;
                    const visibleReasons = isExpanded ? allReasons : allReasons.slice(0, 2);
                    const hiddenCount = Math.max(0, allReasons.length - visibleReasons.length);
                    return (
                      <div key={item.symbol} className="nse-panel nse-exclusion-card p-3.5 space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono font-bold text-white text-sm">{item.symbol}</span>
                            <span className="text-xs text-slate-400">{item.company_name}</span>
                            <span className={`nse-pill ${stateStyle(item.state)}`}>{fmtEnumLabel(item.state)}</span>
                            <span className="text-xs font-mono text-slate-400">Score {item.score.toFixed(1)}</span>
                          </div>
                          <div className="flex items-center gap-1.5">
                            {allReasons.length > 2 && (
                              <button
                                type="button"
                                onClick={() => setExpandedRejSymbol(isExpanded ? null : item.symbol)}
                                className="px-2 py-1 rounded bg-slate-800/80 text-slate-300 border border-slate-700 hover:border-slate-600 text-[11px] font-mono"
                              >
                                {isExpanded ? 'Show less' : `+${hiddenCount} more rules`}
                              </button>
                            )}
                            <button
                              onClick={() => handleOpenDetail(item.symbol)}
                              className="px-2.5 py-1 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30 hover:bg-sky-500/25 text-xs"
                            >
                              Inspect
                            </button>
                          </div>
                        </div>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                          {visibleReasons.map((rr: any) => (
                            <div key={rr.rule_id} className="p-2.5 rounded-lg bg-[#070b12] border border-slate-800 text-[11px] space-y-0.5">
                              <div className="font-mono text-rose-300 font-semibold flex justify-between gap-2">
                                <span>{rr.rule_id} · {rr.severity}</span>
                                <span className="text-slate-400">Obs {rr.observed_value ?? '—'} | Req {rr.threshold_value ?? '—'}</span>
                              </div>
                              <div className="text-slate-300">{rr.message}</div>
                              {rr.reconsider_when && <div className="text-[10px] text-amber-300/90">Reconsider: {rr.reconsider_when}</div>}
                            </div>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Exclusions Pagination */}
                <div className="flex items-center justify-between text-xs text-slate-400 pt-1">
                  <span className="font-mono">
                    Page {rejPage} of {Math.max(1, Math.ceil((rejFilteredTotal || rejectionMeta.uniqueExcluded) / 15))} · {rejFilteredTotal || rejectionMeta.uniqueExcluded} excluded securities
                  </span>
                  <div className="flex items-center gap-2">
                    <button disabled={rejPage <= 1} onClick={() => loadFilteredRejections(rejPage - 1)} className="nse-ghost-btn">Prev</button>
                    <button disabled={rejPage * 15 >= (rejFilteredTotal || rejectionMeta.uniqueExcluded)} onClick={() => loadFilteredRejections(rejPage + 1)} className="nse-ghost-btn">Next</button>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {/* ================================================================= */}
        {/* SUB-VIEW 4: TRADE PLANS & PAPER-TRADING JOURNAL                   */}
        {/* ================================================================= */}
        {subView === 'plans_paper' && (
          <div className="space-y-4">
            {/* Summary Metrics Strip (Shows Cleared Plans count cleanly inside) */}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Cleared Trade Plans</span></div>
                <div className="nse-kpi-value font-mono text-emerald-400">{plans.length}</div>
                <div className="nse-kpi-sub"><span>Next-session conditional plans</span></div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Open Paper Positions</span></div>
                <div className="nse-kpi-value font-mono text-sky-300">
                  {paperSummary?.open_count ?? 0} <span className="text-sm font-normal text-slate-500">/ 3</span>
                </div>
                <div className="nse-kpi-sub"><span>Max 5-session holding cap</span></div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Open Portfolio Risk</span></div>
                <div className="nse-kpi-value font-mono">{fmtInr(paperSummary?.open_risk_inr)}</div>
                <div className="nse-kpi-sub"><span>Simulated paper exposure</span></div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Realized Paper Net P&amp;L</span></div>
                <div
                  className={`nse-kpi-value font-mono ${(paperSummary?.realized_net_pnl_inr ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}
                >
                  {fmtInr(paperSummary?.realized_net_pnl_inr)}
                </div>
                <div className="nse-kpi-sub"><span>Net after statutory charges</span></div>
              </div>
            </div>

            {/* Risk Envelope Controls */}
            <div className="nse-panel p-4 flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-wrap items-center gap-4 text-xs">
                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">Reference Capital (₹1L–₹5L)</label>
                  <input
                    type="number"
                    min={100000}
                    max={500000}
                    step={25000}
                    value={refCapital}
                    onChange={(e) => setRefCapital(Number(e.target.value))}
                    className="font-mono text-xs w-36"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">Risk / Trade (Cap 0.50%)</label>
                  <input
                    type="number"
                    min={0.1}
                    max={0.5}
                    step={0.05}
                    value={riskPct}
                    onChange={(e) => setRiskPct(Math.min(0.5, Number(e.target.value)))}
                    className="font-mono text-xs w-28"
                  />
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="nse-pill bg-amber-500/15 text-amber-300 border-amber-500/35">
                  Paper Trading Only · Zero Live Orders · Max 5 Sessions
                </span>
                {utilityControls}
              </div>
            </div>

            {/* Active Conditional EOD & Entry-Ready Plans */}
            <div className="nse-panel overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800/80 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white">Prepared Conditional Trade Plans</h3>
                <span className="nse-count-pill">{plans.length}</span>
              </div>
              {plans.length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-400">
                  No qualifying trade plans exist yet. Only daily breakouts passing all eligibility, setup, structural-stop, corporate clearance, and ≥1.5R post-cost reward rules generate plans.
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs font-mono">
                    <thead>
                      <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left">
                        <th className="py-2.5 px-3">Symbol</th>
                        <th className="py-2.5 px-3">State</th>
                        <th className="py-2.5 px-3">Breakout</th>
                        <th className="py-2.5 px-3 text-right">Trigger</th>
                        <th className="py-2.5 px-3 text-right">Structural Stop</th>
                        <th className="py-2.5 px-3 text-right">T1 (1.5R) / T2 (2R)</th>
                        <th className="py-2.5 px-3 text-right">Qty · Cap</th>
                        <th className="py-2.5 px-3 text-right">Net R</th>
                        <th className="py-2.5 px-3">Max Hold</th>
                        <th className="py-2.5 px-3 text-right">Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {plans.map((p) => (
                        <tr key={p.plan_id}>
                          <td className="py-2.5 px-3 font-bold text-white">{p.symbol}</td>
                          <td className="py-2.5 px-3 text-[11px] text-sky-300">{fmtEnumLabel(p.plan_state)}</td>
                          <td className="py-2.5 px-3">{fmtEnumLabel(p.breakout_type)} ({fmtInr(p.breakout_level)})</td>
                          <td className="py-2.5 px-3 text-right text-sky-300">{fmtInr(p.entry_trigger)}</td>
                          <td className="py-2.5 px-3 text-right text-rose-400">{fmtInr(p.stop_price)} ({p.stop_distance_pct}%)</td>
                          <td className="py-2.5 px-3 text-right text-emerald-400">{fmtInr(p.target_1)} / {fmtInr(p.target_2)}</td>
                          <td className="py-2.5 px-3 text-right">{p.planned_qty} · {fmtInr(p.capital_used, 0)}</td>
                          <td className="py-2.5 px-3 text-right text-emerald-300">{p.realistic_r}R</td>
                          <td className="py-2.5 px-3 text-slate-400">{p.max_hold_date}</td>
                          <td className="py-2.5 px-3 text-right">
                            {(p.plan_state === 'CONDITIONAL_EOD_PLAN' || p.plan_state === 'ENTRY_READY') ? (
                              <button
                                onClick={() => handleEnterPaper(p.plan_id)}
                                className="px-2.5 py-1 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                              >
                                Paper Fill
                              </button>
                            ) : (
                              <span className="text-slate-500">{fmtEnumLabel(p.plan_state)}</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* Paper Journal */}
            <div className="nse-panel overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800/80 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white">Simulated Paper-Trading Journal</h3>
                <span className="nse-count-pill">{(paperSummary?.items || []).length}</span>
              </div>
              {(paperSummary?.items || []).length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-400">No simulated paper trades recorded yet.</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs font-mono">
                    <thead>
                      <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left">
                        <th className="py-2.5 px-3">Symbol</th>
                        <th className="py-2.5 px-3">Status</th>
                        <th className="py-2.5 px-3">Entry Date</th>
                        <th className="py-2.5 px-3 text-right">Entry</th>
                        <th className="py-2.5 px-3 text-right">Qty</th>
                        <th className="py-2.5 px-3 text-right">Stop / T1</th>
                        <th className="py-2.5 px-3 text-right">Exit</th>
                        <th className="py-2.5 px-3 text-right">Net P&amp;L</th>
                        <th className="py-2.5 px-3 text-right">Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(paperSummary?.items || []).map((pt) => (
                        <tr key={pt.paper_trade_id}>
                          <td className="py-2.5 px-3 font-bold text-white">{pt.symbol}</td>
                          <td className="py-2.5 px-3">
                            <span className={`nse-pill ${pt.status === 'OPEN' ? 'bg-sky-500/15 text-sky-300 border-sky-500/35' : 'bg-slate-800 text-slate-300 border-slate-700'}`}>
                              {fmtEnumLabel(pt.status)}
                            </span>
                          </td>
                          <td className="py-2.5 px-3">{pt.entry_date}</td>
                          <td className="py-2.5 px-3 text-right">{fmtInr(pt.entry_price)}</td>
                          <td className="py-2.5 px-3 text-right">{pt.qty}</td>
                          <td className="py-2.5 px-3 text-right text-slate-300">{fmtInr(pt.stop_price)} / {fmtInr(pt.target_1)}</td>
                          <td className="py-2.5 px-3 text-right">{pt.exit_price ? fmtInr(pt.exit_price) : '—'}</td>
                          <td className={`py-2.5 px-3 text-right font-bold ${pt.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>{fmtInr(pt.net_pnl)}</td>
                          <td className="py-2.5 px-3 text-right">
                            {pt.status === 'OPEN' && (
                              <button onClick={() => handleClosePaper(pt)} className="px-2.5 py-1 rounded bg-rose-500/20 text-rose-300 border border-rose-500/35">
                                Close Paper
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )}

        {/* ================================================================= */}
        {/* SUB-VIEW 5: DATA & UNIVERSE OPERATIONS                            */}
        {/* ================================================================= */}
        {subView === 'ingestion' && (
          <div className="space-y-4">
            <div className="flex items-center justify-end">{utilityControls}</div>
            {/* Universe & Freshness KPI Strip (Cleanly relocated from top chrome) */}
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Unique Equities</span></div>
                <div className="nse-kpi-value font-mono">{universe?.deduplicated_unique_count ?? 0}</div>
                <div className="nse-kpi-sub"><span>{universe?.active_snapshots_count ?? 0} / 10 indices active</span></div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>≥200d History</span></div>
                <div className="nse-kpi-value font-mono text-emerald-400">{universe?.history_completeness?.stocks_ge_200_sessions ?? 0}</div>
                <div className="nse-kpi-sub"><span>Delivery {universe?.history_completeness?.delivery_coverage_pct ?? 0}%</span></div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Complete EOD Data</span></div>
                <div className={`nse-kpi-value font-mono ${effFreshness?.data_is_current ? 'text-emerald-400' : 'text-amber-300'}`}>
                  {effFreshness?.latest_complete_data_session ?? '—'}
                </div>
                <div className="nse-kpi-sub"><span>Expected: {effFreshness?.expected_session_date ?? '—'}</span></div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Freshness Status</span></div>
                <div className="mt-1">
                  <span
                    className={`nse-pill ${isCurrent
                      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                      : 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                      }`}
                  >
                    {freshnessLabel}
                  </span>
                </div>
                <div className="nse-kpi-sub"><span>Active Scan: {scan?.trade_date ?? effFreshness?.latest_completed_scan_session ?? '—'}</span></div>
              </div>
              <div className="nse-kpi-card">
                <div className="nse-kpi-label"><span>Data Quality</span></div>
                <div className="nse-kpi-value font-mono text-amber-300">{dqCounts.currentUnresolved}</div>
                <div className="nse-kpi-sub">
                  <span>{dqCounts.quarantined} quarantined · {dqCounts.historical} resolved</span>
                </div>
              </div>
            </div>

            {/* Operational Controls */}
            <div className="nse-panel p-4 flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <h3 className="text-sm font-semibold text-white">Durable Ingestion Controls</h3>
                <div className="text-xs font-mono text-slate-400 flex flex-wrap items-center gap-2">
                  <span>
                    PostgreSQL:{' '}
                    <strong className={health?.database_connected ? 'text-emerald-400' : 'text-rose-400'}>
                      {health?.database_connected ? 'Connected' : 'Unavailable'}
                    </strong>
                  </span>
                  <span className="text-slate-600">·</span>
                  <span>
                    Upstox Auth:{' '}
                    <strong className={health?.provider_credentials_configured ? 'text-emerald-400' : 'text-amber-400'}>
                      {health?.provider_credentials_configured ? 'Configured' : 'Not Configured'}
                    </strong>
                  </span>
                  <span className="text-slate-600">·</span>
                  <span>
                    Rate Limiter: {health?.provider_rate_limiter?.ceilings?.per_second ?? 6}/s, {health?.provider_rate_limiter?.ceilings?.per_minute ?? 180}/m (429s: {health?.provider_rate_limiter?.total_429_count ?? 0})
                  </span>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <label className="flex items-center gap-1.5 text-slate-300 mr-2">
                  <input type="checkbox" checked={ingDryRun} onChange={(e) => setIngDryRun(e.target.checked)} />
                  Dry-Run
                </label>
                <button onClick={() => handleTriggerIngestion('MEMBERSHIP_REFRESH')} className="nse-ghost-btn">
                  Refresh {activeIndexCount} Indices
                </button>
                <button onClick={() => handleTriggerIngestion('DAILY_INCREMENTAL')} className="nse-primary-btn" style={{ height: 30 }}>
                  Run Daily Incremental
                </button>
                <button onClick={() => handleTriggerIngestion('INITIAL_BACKFILL')} className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-semibold">
                  Run 250-Session Backfill
                </button>
              </div>
            </div>

            {/* Dynamic Search & Add NSE Index Manager */}
            <DynamicIndexManagerPanel
              onUniverseChanged={() => {
                void loadIngestionTab();
                setRefreshTick((t) => t + 1);
              }}
              onNotify={notify}
            />

            {/* Active Configured Indices Snapshot Table */}
            <div className="nse-panel overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-semibold text-white">Canonical {universe?.configured_index_count ?? activeIndexCount}-Index Universe Registry</h3>
                  <span className="nse-count-pill">{universe?.deduplicated_unique_count ?? 0} unique</span>
                </div>
                <span className="font-mono text-[11px] text-slate-400">
                  Raw: {universe?.raw_membership_rows ?? 0} · Overlap: {universe?.multi_index_overlap_count ?? 0} · Non-Equity (REITs):{' '}
                  <strong className="text-sky-300">{universe?.unsupported_asset_class_count ?? 0}</strong> · Unresolved:{' '}
                  <strong className={(universe?.unresolved_count ?? 0) === 0 ? 'text-emerald-400' : 'text-rose-400'}>
                    {universe?.unresolved_count ?? 0}
                  </strong>
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left">
                      <th className="py-2.5 px-3">Index</th>
                      <th className="py-2.5 px-3">Type</th>
                      <th className="py-2.5 px-3">Provider Key</th>
                      <th className="py-2.5 px-3 text-right">Constituents</th>
                      <th className="py-2.5 px-3">Checksum</th>
                      <th className="py-2.5 px-3">Observed (UTC)</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 px-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(universe?.indices || []).map((idx) => (
                      <tr key={idx.index_code}>
                        <td className="py-2.5 px-3 font-semibold text-white">
                          {idx.display_name}{' '}
                          <span className="font-mono text-[10px] text-slate-500 font-normal">{idx.index_code}</span>
                          {idx.is_core === false && (
                            <span className="ml-1.5 text-[9px] font-mono px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                              ADDED
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 text-slate-400">{fmtEnumLabel(idx.index_kind)}</td>
                        <td className="py-2.5 px-3 font-mono text-sky-300 text-[11px]">{idx.provider_instrument_key || 'Unresolved'}</td>
                        <td className="py-2.5 px-3 text-right font-mono font-semibold text-white">
                          {idx.constituent_count}
                          {idx.index_code === 'NIFTY_SMALLCAP_250' && idx.constituent_count === 251 && (
                            <span
                              className="ml-1.5 text-[9px] font-normal px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30"
                              title="Official ind_niftysmallcap250list.csv publishes 251 rows (includes 2 RR REITs + 3 BE series stocks). Exact CSV SHA-256 verified."
                            >
                              CSV verified
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 font-mono text-slate-400 text-[11px]">{idx.checksum || '—'}</td>
                        <td className="py-2.5 px-3 font-mono text-slate-400 text-[11px]">{idx.observed_at ? idx.observed_at.slice(0, 19).replace('T', ' ') : '—'}</td>
                        <td className="py-2.5 px-3">
                          <span className={`nse-pill ${idx.status === 'IMPORTED' ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' : 'bg-amber-500/15 text-amber-300 border-amber-500/30'}`}>
                            {fmtEnumLabel(idx.status)}
                          </span>
                        </td>
                        <td className="py-2.5 px-3 text-right">
                          {idx.index_code === 'NIFTY_50' || idx.is_benchmark_locked ? (
                            <span className="font-mono text-[10px] text-slate-500">Benchmark</span>
                          ) : (
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  const res = await removeNseSwingUniverseIndex(idx.index_code);
                                  nseSwingQueryCache.invalidateAllSummaries();
                                  notifyActiveIndicesChanged();
                                  void loadIngestionTab();
                                  setRefreshTick((t) => t + 1);
                                  notify({
                                    type: 'info',
                                    title: `Removed ${res.display_name}`,
                                    message: `Soft-disabled (historical scans & snapshots preserved). Active: ${res.configured_index_count} indices · ${res.deduplicated_unique_count} unique stocks.`,
                                    showToast: true,
                                  });
                                } catch (e: any) {
                                  notify({
                                    type: 'error',
                                    title: 'Remove Index Failed',
                                    message: e?.message || `Unable to remove ${idx.index_code}`,
                                    showToast: true,
                                  });
                                }
                              }}
                              className="px-2 py-0.5 rounded bg-rose-500/10 hover:bg-rose-500/20 text-rose-300 border border-rose-500/30 font-mono text-[10px]"
                            >
                              Remove
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Ingestion Runs & Data Quality Events */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="nse-panel p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-white">Recent Ingestion Runs</h3>
                  <span className="nse-count-pill">{ingRuns.length}</span>
                </div>
                <div className="space-y-1.5 max-h-64 overflow-y-auto font-mono text-[11px]">
                  {ingRuns.map((r) => (
                    <div key={r.run_id} className="p-2.5 rounded-lg bg-[#070b12] border border-slate-800 flex items-center justify-between">
                      <div>
                        <div className="text-white font-semibold">{fmtEnumLabel(r.run_type)} ({r.target_trade_date})</div>
                        <div className="text-[10px] text-slate-400">Done {r.completed_count}/{r.expected_count} · Failed {r.failed_count} · {r.error_summary || 'OK'}</div>
                      </div>
                      <span className={`nse-pill ${r.status === 'COMPLETED' ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' : r.status === 'PARTIAL' ? 'bg-amber-500/15 text-amber-300 border-amber-500/30' : 'bg-sky-500/15 text-sky-300 border-sky-500/30'}`}>
                        {fmtEnumLabel(r.status)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="nse-panel p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-white">Data Quality Lifecycle Audit</h3>
                  <span className="nse-pill bg-emerald-500/15 text-emerald-300 border-emerald-500/30 font-mono">
                    Active Errors: {dqEvents.filter((e) => ['ACTIVE', 'BLOCKING'].includes((e.lifecycle_status || 'ACTIVE').toUpperCase()) && ['ERROR', 'CRITICAL'].includes((e.severity || '').toUpperCase())).length}
                  </span>
                </div>

                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  {([
                    { key: 'current', label: `Current (${dqCounts.currentUnresolved})` },
                    { key: 'quarantined', label: `Quarantined (${dqCounts.quarantined})` },
                    { key: 'historical', label: `Resolved (${dqCounts.historical})` },
                    { key: 'all', label: `All (${dqCounts.total})` },
                  ] as const).map((t) => (
                    <button
                      key={t.key}
                      type="button"
                      onClick={() => setDqLifecycleTab(t.key)}
                      className={`px-2.5 py-0.5 rounded-full border transition-colors ${dqLifecycleTab === t.key
                        ? 'bg-sky-500/20 text-sky-200 border-sky-500/45 font-semibold'
                        : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
                        }`}
                    >
                      <span>{t.label}</span>
                    </button>
                  ))}
                </div>

                <div className="space-y-1.5 max-h-72 overflow-y-auto font-mono text-[11px]">
                  {filteredDqEvents.length === 0 ? (
                    <div className="text-slate-400 p-3 flex items-center gap-1.5 font-sans">
                      <CheckCircle2 size={14} aria-hidden="true" focusable="false" className="text-emerald-400" />
                      <span>No data-quality events in this lifecycle bucket.</span>
                    </div>
                  ) : (
                    filteredDqEvents.map((ev) => {
                      const lstat = (ev.lifecycle_status || 'ACTIVE').toUpperCase();
                      const lcls =
                        lstat === 'RESOLVED'
                          ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                          : lstat === 'SUPERSEDED'
                            ? 'bg-slate-700/50 text-slate-300 border-slate-600'
                            : lstat === 'QUARANTINED'
                              ? 'bg-purple-500/15 text-purple-300 border-purple-500/40'
                              : lstat === 'BLOCKING'
                                ? 'bg-rose-500/20 text-rose-300 border-rose-500/45'
                                : 'bg-amber-500/15 text-amber-300 border-amber-500/40';
                      return (
                        <div key={ev.id} className="p-2.5 rounded-lg bg-[#070b12] border border-slate-800 space-y-1">
                          <div className="flex flex-wrap items-center justify-between gap-1.5 text-[10px]">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className={`px-1.5 py-0.5 rounded border font-semibold ${lcls}`}>{fmtEnumLabel(lstat)}</span>
                              <span className="text-amber-300 font-bold">[{ev.quality_code}] {ev.symbol || ev.dataset}</span>
                              {ev.diagnostic_category && (
                                <span className="px-1.5 py-0.5 rounded bg-slate-800 text-sky-300 border border-slate-700">
                                  {ev.diagnostic_category}
                                </span>
                              )}
                            </div>
                            <span className="text-slate-500">{ev.severity} · {ev.trade_date || ''}</span>
                          </div>
                          <div className="text-slate-300 font-sans text-[11px]">{ev.message}</div>
                          {ev.resolution_note && (
                            <div className="text-[10px] font-sans text-emerald-300/90 bg-emerald-500/5 border border-emerald-500/20 rounded px-2 py-1">
                              <strong>Resolution Note:</strong> {ev.resolution_note}
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ================================================================= */}
        {/* SUB-VIEW 6: BACKTEST LAB                                          */}
        {/* ================================================================= */}
        {subView === 'backtest' && (
          <div className="space-y-4">
            <div className="rounded-xl bg-[#070b14]/95 border border-slate-800/90 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3">
              <div className="inline-flex flex-wrap items-center gap-1 p-1 rounded-lg bg-[#04070d] border border-slate-800/90 text-xs font-mono">
                <button
                  type="button"
                  onClick={() => setBtSubTab('research_factory')}
                  className={`px-3 py-1.5 rounded-md border flex items-center gap-1.5 transition-all ${
                    btSubTab === 'research_factory'
                      ? 'bg-sky-500/20 text-sky-200 border-sky-500/45 font-semibold shadow-sm'
                      : 'bg-transparent text-slate-400 border-transparent hover:text-slate-200'
                  }`}
                >
                  <Activity size={13} aria-hidden="true" focusable="false" />
                  <span>Quant Research Factory</span>
                </button>
                <button
                  type="button"
                  onClick={() => setBtSubTab('quant_lab')}
                  className={`px-3 py-1.5 rounded-md border flex items-center gap-1.5 transition-all ${
                    btSubTab === 'quant_lab'
                      ? 'bg-sky-500/20 text-sky-200 border-sky-500/45 font-semibold shadow-sm'
                      : 'bg-transparent text-slate-400 border-transparent hover:text-slate-200'
                  }`}
                >
                  <BarChart3 size={13} aria-hidden="true" focusable="false" />
                  <span>Factor Deciles (Tracks A–E)</span>
                </button>
                <button
                  type="button"
                  onClick={() => setBtSubTab('parity_backtest')}
                  className={`px-3 py-1.5 rounded-md border flex items-center gap-1.5 transition-all ${
                    btSubTab === 'parity_backtest'
                      ? 'bg-sky-500/20 text-sky-200 border-sky-500/45 font-semibold shadow-sm'
                      : 'bg-transparent text-slate-400 border-transparent hover:text-slate-200'
                  }`}
                >
                  <TrendingUp size={13} aria-hidden="true" focusable="false" />
                  <span>Parity Backtest ({savedBacktests.length})</span>
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <EvolutionDomainBadge domain="NSE_SWING_ENGINE" onOpen={onOpenEvolution} compact />
                {utilityControls}
              </div>
            </div>

            {btSubTab === 'research_factory' && <ResearchFactoryPanel />}

            {btSubTab === 'quant_lab' && <QuantResearchLabPanel />}

            {btSubTab === 'parity_backtest' && (
            <>
            <div className="nse-panel p-4 flex flex-wrap items-end justify-between gap-3">
              <div className="flex flex-wrap items-end gap-3 text-xs">
                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">Start Date</label>
                  <input type="date" value={btStart} onChange={(e) => setBtStart(e.target.value)} className="font-mono" />
                </div>
                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">End Date</label>
                  <input type="date" value={btEnd} onChange={(e) => setBtEnd(e.target.value)} className="font-mono" />
                </div>
                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">Exit Target Policy</label>
                  <select value={btTargetMode} onChange={(e) => setBtTargetMode(e.target.value as 'target_1' | 'target_2')}>
                    <option value="target_1">Target 1 (1.5R)</option>
                    <option value="target_2">Target 2 (2.0R)</option>
                  </select>
                </div>
                <button
                  type="button"
                  onClick={handleRunBacktest}
                  disabled={btRunning}
                  className="nse-primary-btn"
                >
                  <Play size={13} aria-hidden="true" focusable="false" />
                  <span>{btRunning ? 'Running Backtest...' : 'Run Historical Backtest'}</span>
                </button>
              </div>
            </div>

            {btReport && (
              <div className="space-y-4">
                <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label"><span>Net P&amp;L (After Costs)</span></div>
                    <div className={`nse-kpi-value font-mono ${btReport.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {fmtInr(btReport.net_pnl)}
                    </div>
                    <div className="nse-kpi-sub font-mono"><span>{btReport.total_return_pct}% return</span></div>
                  </div>
                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label"><span>Gross P&amp;L / Costs</span></div>
                    <div className="nse-kpi-value font-mono text-sm">{fmtInr(btReport.gross_pnl)}</div>
                    <div className="nse-kpi-sub font-mono"><span>Costs: {fmtInr(btReport.total_costs)}</span></div>
                  </div>
                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label"><span>Trades / Win Rate</span></div>
                    <div className="nse-kpi-value font-mono">{btReport.total_trades}</div>
                    <div className="nse-kpi-sub font-mono"><span>{btReport.win_rate_pct}% win rate</span></div>
                  </div>
                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label"><span>Expectancy / PF</span></div>
                    <div className="nse-kpi-value font-mono">{btReport.expectancy_r}R</div>
                    <div className="nse-kpi-sub font-mono"><span>Profit Factor {btReport.profit_factor}</span></div>
                  </div>
                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label"><span>Max Drawdown</span></div>
                    <div className="nse-kpi-value font-mono text-rose-400">-{btReport.max_drawdown_pct}%</div>
                    <div className="nse-kpi-sub font-mono"><span>{fmtInr(btReport.max_drawdown_inr, 0)}</span></div>
                  </div>
                  <div className="nse-kpi-card">
                    <div className="nse-kpi-label"><span>MAE / MFE (Avg R)</span></div>
                    <div className="nse-kpi-value font-mono text-sm">{btReport.avg_mae_r}R / +{btReport.avg_mfe_r}R</div>
                    <div className="nse-kpi-sub"><span>Excursion profile</span></div>
                  </div>
                </div>

                {/* Walk-Forward Split */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                  <div className="nse-panel p-4 space-y-1">
                    <div className="text-xs font-semibold text-sky-400">Walk-Forward In-Sample (&lt; {btReport.walk_forward_split.split_date})</div>
                    <div className="font-mono text-slate-300">
                      Trades: {btReport.walk_forward_split.in_sample.trades} · Win Rate: {btReport.walk_forward_split.in_sample.win_rate_pct}% · Expectancy: {btReport.walk_forward_split.in_sample.expectancy_r}R · Net P&amp;L: {fmtInr(btReport.walk_forward_split.in_sample.net_pnl)}
                    </div>
                  </div>
                  <div className="nse-panel p-4 space-y-1">
                    <div className="text-xs font-semibold text-emerald-400">Walk-Forward Out-of-Sample (≥ {btReport.walk_forward_split.split_date})</div>
                    <div className="font-mono text-slate-300">
                      Trades: {btReport.walk_forward_split.out_of_sample.trades} · Win Rate: {btReport.walk_forward_split.out_of_sample.win_rate_pct}% · Expectancy: {btReport.walk_forward_split.out_of_sample.expectancy_r}R · Net P&amp;L: {fmtInr(btReport.walk_forward_split.out_of_sample.net_pnl)}
                    </div>
                  </div>
                </div>
              </div>
            )}

            {savedBacktests.length > 0 && (() => {
              const btTotalPages = Math.max(1, Math.ceil(savedBacktests.length / BT_SAVED_PAGE_SIZE));
              const safeBtPage = Math.min(btSavedPage, btTotalPages);
              const visibleBacktests = savedBacktests.slice(
                (safeBtPage - 1) * BT_SAVED_PAGE_SIZE,
                safeBtPage * BT_SAVED_PAGE_SIZE
              );
              return (
                <div className="nse-panel p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-white">Saved Backtest Runs</h3>
                    <span className="nse-count-pill">{savedBacktests.length}</span>
                  </div>
                  <div className="space-y-2 font-mono text-[11px]">
                    {visibleBacktests.map((b) => (
                      <button
                        key={b.backtest_id}
                        onClick={async () => {
                          try {
                            const det = await getNseSwingBacktestDetail(b.backtest_id);
                            setBtReport(det);
                            if (det.sample_size_warning) {
                              notify({
                                type: 'warning',
                                title: 'BACKTEST SAMPLE WARNING',
                                message: det.sample_size_warning,
                                dedupeKey: `bt_warn_${b.backtest_id}`,
                                showToast: false,
                              });
                            }
                          } catch (err: any) {
                            notify({ type: 'error', title: 'BACKTEST ERROR', message: err?.message || 'Failed loading saved backtest detail.' });
                          }
                        }}
                        className="w-full text-left p-3 rounded-lg bg-[#070b12] hover:bg-slate-800/60 border border-slate-800 flex flex-wrap items-center justify-between gap-2 transition-colors"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="nse-pill bg-sky-500/15 text-sky-300 border-sky-500/35 font-bold">
                            {b.target_model_version || 'V1'}
                          </span>
                          <span className="nse-pill bg-slate-800 text-slate-300 border-slate-700">
                            {fmtEnumLabel(b.execution_granularity || 'DAILY_PROXY')}
                          </span>
                          <span className="text-slate-200">{b.start_date} → {b.end_date}</span>
                          <span className="text-slate-500">v{b.strategy_version} ({String(b.config_hash || '').slice(0, 8)})</span>
                          <span className="text-slate-300">{b.total_signals} sig → {b.total_trades} trd ({b.win_rate_pct}% WR · PF {b.profit_factor} · DD -{b.max_drawdown_pct}%)</span>
                        </div>
                        <span className={b.net_pnl >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                          {fmtInr(b.net_pnl)} ({b.expectancy_r}R)
                        </span>
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center justify-between pt-2 border-t border-slate-800/70 text-xs text-slate-400">
                    <span className="font-mono">
                      Page {safeBtPage} of {btTotalPages} · {savedBacktests.length} saved backtest runs
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={safeBtPage <= 1}
                        onClick={() => setBtSavedPage((p) => Math.max(1, p - 1))}
                        className="nse-ghost-btn"
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        disabled={safeBtPage >= btTotalPages}
                        onClick={() => setBtSavedPage((p) => Math.min(btTotalPages, p + 1))}
                        className="nse-ghost-btn"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                </div>
              );
            })()}
            </>
            )}
          </div>
        )}

        {subView === 'phase23' && <Phase23ScreeningView headerControls={utilityControls} refreshTick={refreshTick} onNotify={notify} />}
        {subView === 'phase4_research' && <Phase4ResearchView headerControls={utilityControls} refreshTick={refreshTick} onNotify={notify} />}
        {subView === 'phase5_paper' && <Phase5PaperTradingView headerControls={utilityControls} refreshTick={refreshTick} onNotify={notify} />}
        {subView === 'phase6_hub' && <Phase6PlatformHubView headerControls={utilityControls} refreshTick={refreshTick} onNotify={notify} />}
        {subView === 'my_workspace' && (
          <MySwingWorkspaceView
            scanRunId={scan?.run_id}
            onInspectStock={handleOpenDetail}
            onUrgentAlertCountChange={setWsUrgentCount}
            headerControls={utilityControls}
            refreshTick={refreshTick}
            onNotify={notify}
          />
        )}
        {subView === 'multibagger' && <MultibaggerLabWorkspace onOpenEvolution={onOpenEvolution} />}
      </div>

      {/* Stock Detail Insight Modal */}
      {selectedDetail && (
        <NseSwingStockDetailModal
          detail={selectedDetail}
          onClose={() => setSelectedDetail(null)}
          onEnterPaper={handleEnterPaper}
          onWorkspaceMutated={() => {
            listWorkspaceAlerts('ACTIVE').then((r) => setWsUrgentCount(r.urgent_active_count ?? 0)).catch(() => { });
          }}
        />
      )}

      {/* 10-Tab Guide & Daily 5-Step Walkthrough Modal */}
      {guideModal && (
        <NseSwingTabGuideModal
          tabKey={guideModal.tab}
          initialMode={guideModal.initialMode || 'tab_guide'}
          onClose={() => setGuideModal(null)}
          onSwitchTab={(nextTab) => setSubView(nextTab)}
        />
      )}
    </div>
  );
};
