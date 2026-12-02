import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  BookOpen,
  Briefcase,
  CheckCircle2,
  Compass,
  Database,
  Download,
  FileSearch,
  Filter,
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
  getNseSwingExportCsvUrl,
  getNseSwingIngestionHealth,
  getNseSwingRejections,
  getNseSwingScanById,
  getNseSwingScanLedger,
  getNseSwingStockDetail,
  getNseSwingUniverseSummary,
  listNseSwingBacktests,
  listNseSwingDataQuality,
  listNseSwingIngestionRuns,
  listNseSwingPaperTrades,
  listNseSwingPlans,
  listNseSwingScans,
  listWorkspaceAlerts,
  runNseSwingBacktest,
  triggerNseSwingIngestion,
  triggerNseSwingScan,
} from '../../lib/nse-swing-api';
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
import { MySwingWorkspaceView } from './MySwingWorkspaceView';
import { NseSwingStockDetailModal } from './NseSwingStockDetailModal';
import { NseSwingTabGuideModal, TAB_GUIDES, TabGuideButton, type NseSwingTabKey } from './NseSwingTabGuideModal';
import { Phase23ScreeningView } from './Phase23ScreeningView';
import { Phase4ResearchView } from './Phase4ResearchView';
import { Phase5PaperTradingView } from './Phase5PaperTradingView';
import { Phase6PlatformHubView } from './Phase6PlatformHubView';
import { RejectionFunnelPanel } from './RejectionFunnelPanel';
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
  | 'my_workspace';

const TEN_INDICES = [
  'NIFTY_50',
  'NIFTY_BANK',
  'NIFTY_FINANCIAL_SERVICES',
  'NIFTY_NEXT_50',
  'NIFTY_MIDCAP_150',
  'NIFTY_SMALLCAP_250',
  'NIFTY_IT',
  'NIFTY_AUTO',
  'NIFTY_PHARMA',
  'NIFTY_METAL',
];

const fmtPct = (v: number | null | undefined, isDecimal = false) => {
  if (v == null) return '—';
  const num = isDecimal ? v * 100 : v;
  return `${num >= 0 ? '+' : ''}${num.toFixed(2)}%`;
};

const fmtInr = (v: number | null | undefined, dec = 2) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;

const stateStyle = (st: string) => {
  const m: Record<string, string> = {
    ENTRY_READY: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    TRADE_CANDIDATE: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
    PROVISIONAL_CANDIDATE: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    PRE_BREAKOUT_WATCHLIST: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40',
    WATCHLIST: 'bg-amber-500/15 text-amber-200 border-amber-500/35',
    NO_SETUP: 'bg-slate-800 text-slate-400 border-slate-700',
    REJECTED: 'bg-rose-500/15 text-rose-300 border-rose-500/35',
    BLOCKED: 'bg-red-600/25 text-red-300 border-red-500/50',
    DATA_INCOMPLETE: 'bg-slate-700/50 text-slate-300 border-slate-600',
  };
  return m[st] || 'bg-slate-800 text-slate-300 border-slate-700';
};

export const NseSwingWorkspace: React.FC = () => {
  const [subView, setSubView] = useState<SubView>('dashboard');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'info' | 'error' | 'success'; text: string } | null>(null);

  // Core data states
  const [scan, setScan] = useState<NseSwingScanSummary | null>(null);
  const [latestScanId, setLatestScanId] = useState<string>('');
  const [scanHistory, setScanHistory] = useState<NseSwingScanSummary[]>([]);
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

  const [rejections, setRejections] = useState<Array<any>>([]);
  const [rejectionsTotal, setRejectionsTotal] = useState(0);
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
  const [btStart, setBtStart] = useState('2026-07-01');
  const [btEnd, setBtEnd] = useState('2026-11-27');
  const [btTargetMode, setBtTargetMode] = useState<'target_1' | 'target_2'>('target_1');
  const [btRunning, setBtRunning] = useState(false);
  const [btReport, setBtReport] = useState<NseSwingBacktestReport | null>(null);
  const [savedBacktests, setSavedBacktests] = useState<Array<Record<string, any>>>([]);

  const hydrateSeqRef = useRef(0);
  const ledgerSeqRef = useRef(0);
  const rejectionsSeqRef = useRef(0);

  const hydrateScanView = useCallback(async (targetScan: NseSwingScanSummary) => {
    const seq = ++hydrateSeqRef.current;
    const rejSeq = ++rejectionsSeqRef.current;
    const ledSeq = ++ledgerSeqRef.current;
    setScan(targetScan);
    const rid = targetScan.run_id;
    const [topRes, provRes, pbRes, rejRes, pRes] = await Promise.all([
      getNseSwingScanLedger(rid, { page: 1, page_size: 200 }),
      getNseSwingScanLedger(rid, { page: 1, page_size: 100, state: 'PROVISIONAL_CANDIDATE' }),
      getNseSwingScanLedger(rid, { page: 1, page_size: 40, state: 'PRE_BREAKOUT_WATCHLIST' }),
      getNseSwingRejections(rid, { page: 1, page_size: 100 }),
      listNseSwingPlans(rid).catch(() => ({ count: 0, items: [] })),
    ]);
    if (seq !== hydrateSeqRef.current) return;
    const allItems = topRes.items || [];
    if (ledSeq === ledgerSeqRef.current) {
      setLedgerRows(allItems.slice(0, 50));
      setLedgerTotal(topRes.total || 0);
      setLedgerPage(1);
    }
    setClearedCandidates(
      allItems.filter((x) => x.state === 'ENTRY_READY' || x.state === 'TRADE_CANDIDATE')
    );
    setProvisionalCandidates(provRes.items || []);
    setPreBreakouts(pbRes.items || []);
    setPlans(pRes.items || []);
    if (rejSeq === rejectionsSeqRef.current) {
      setRejections(rejRes.items || []);
      setRejectionFreq(rejRes.rule_frequency || {});
    }
    const exclCount = rejRes.unique_excluded_stocks ?? rejRes.total ?? 0;
    setRejectionsTotal(exclCount);
    setRejectionMeta({
      uniqueExcluded: exclCount,
      uniqueRejected: rejRes.unique_rejected_stocks ?? rejRes.state_breakdown?.REJECTED ?? 0,
      uniqueBlocked: rejRes.unique_blocked_stocks ?? rejRes.state_breakdown?.BLOCKED ?? 0,
      uniqueDataIncomplete: rejRes.unique_data_incomplete_stocks ?? rejRes.state_breakdown?.DATA_INCOMPLETE ?? 0,
      provisionalCount: rejRes.provisional_pending_research_count ?? targetScan.state_counts?.PROVISIONAL_CANDIDATE ?? 0,
      watchlistCount: rejRes.watchlist_count ?? ((targetScan.state_counts?.PRE_BREAKOUT_WATCHLIST ?? 0) + (targetScan.state_counts?.WATCHLIST ?? 0)),
      clearedCount: rejRes.cleared_candidate_count ?? ((targetScan.state_counts?.ENTRY_READY ?? 0) + (targetScan.state_counts?.TRADE_CANDIDATE ?? 0)),
      stateBreakdown: rejRes.state_breakdown || {},
      totalFailedRules: rejRes.total_failed_rule_evaluations ?? 0,
      universeFailedRules: rejRes.universe_failed_rule_evaluations ?? 0,
    });
  }, []);

  const refreshCore = useCallback(async () => {
    setLoading(true);
    try {
      const [uRes, hRes, sRes, histRes, irRes, dqRes, ptRes, btRes, wsAlertRes] = await Promise.all([
        getNseSwingUniverseSummary().catch(() => null),
        getNseSwingIngestionHealth().catch(() => null),
        getLatestNseSwingScan().catch(() => ({ has_scan: false, scan: null })),
        listNseSwingScans(1, 25).catch(() => ({ total: 0, items: [] })),
        listNseSwingIngestionRuns(1, 12).catch(() => ({ total: 0, items: [] })),
        listNseSwingDataQuality(1, 120, { include_historical: true }).catch(() => ({ total: 0, items: [] as NseSwingDataQualityEvent[] })),
        listNseSwingPaperTrades().catch(() => null),
        listNseSwingBacktests().catch(() => ({ count: 0, items: [] })),
        listWorkspaceAlerts('ACTIVE').catch(() => ({ urgent_active_count: 0 })),
      ]);
      if (wsAlertRes) setWsUrgentCount(wsAlertRes.urgent_active_count ?? 0);
      if (uRes) setUniverse(uRes);
      if (hRes) setHealth(hRes);
      setScanHistory((histRes.items || []).filter((x) => (x.processed_instruments ?? 0) > 0));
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
      if (ptRes) setPaperSummary(ptRes);
      setSavedBacktests(btRes.items || []);

      if (sRes?.has_scan && sRes.scan) {
        setLatestScanId(sRes.scan.run_id);
        await hydrateScanView(sRes.scan);
      }
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed loading NSE Swing Engine state.' });
    } finally {
      setLoading(false);
    }
  }, [hydrateScanView]);

  const handleSelectHistoricalScan = async (runId: string) => {
    if (!runId) return;
    setLoading(true);
    try {
      const targetScan = await getNseSwingScanById(runId);
      setRejRuleFilter('');
      setRejStateFilter('');
      await hydrateScanView(targetScan);
      setBanner({
        type: 'info',
        text: `Loaded persisted scan ${targetScan.trade_date} (${targetScan.run_id.slice(0, 8)} · ${targetScan.processed_instruments}/${targetScan.expected_instruments} stocks). All 501 Insight Reports reflect this exact historical scan.`,
      });
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || `Failed loading historical scan ${runId}` });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refreshCore();
  }, [refreshCore]);

  const loadFilteredLedger = useCallback(
    async (page = 1) => {
      if (!scan) return;
      const seq = ++ledgerSeqRef.current;
      const res = await getNseSwingScanLedger(scan.run_id, {
        page,
        page_size: 50,
        index_code: filterIndex || undefined,
        state: filterState || undefined,
        breakout_type: filterBreakout || undefined,
        search: filterSearch || undefined,
        min_score: filterMinScore ? Number(filterMinScore) : undefined,
        sort_by: ledgerSortBy,
        sort_dir: ledgerSortDir,
      });
      if (seq !== ledgerSeqRef.current) return;
      setLedgerRows(res.items || []);
      setLedgerTotal(res.total || 0);
      setLedgerPage(page);
    },
    [scan, filterIndex, filterState, filterBreakout, filterSearch, filterMinScore, ledgerSortBy, ledgerSortDir]
  );

  useEffect(() => {
    if (subView === 'ledger' && scan) {
      loadFilteredLedger(1).catch(() => { });
    }
  }, [subView, scan, loadFilteredLedger]);

  const loadFilteredRejections = useCallback(async () => {
    if (!scan) return;
    const seq = ++rejectionsSeqRef.current;
    const res = await getNseSwingRejections(scan.run_id, {
      page: 1,
      page_size: 100,
      rule_id: rejRuleFilter || undefined,
      state: rejStateFilter || undefined,
    });
    if (seq !== rejectionsSeqRef.current) return;
    setRejections(res.items || []);
    setRejectionFreq(res.rule_frequency || {});
    if (!rejRuleFilter && !rejStateFilter) {
      const exclCount = res.unique_excluded_stocks ?? res.total ?? 0;
      setRejectionsTotal(exclCount);
      setRejectionMeta({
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
      });
    }
  }, [scan, rejRuleFilter, rejStateFilter]);

  useEffect(() => {
    if (subView === 'rejections' && scan) {
      loadFilteredRejections().catch(() => { });
    }
  }, [subView, scan, loadFilteredRejections]);

  const handleOpenDetail = async (symbol: string) => {
    if (!scan) return;
    try {
      const det = await getNseSwingStockDetail(scan.run_id, symbol);
      setSelectedDetail(det);
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || `Failed to load insight report for ${symbol}` });
    }
  };

  const handleRunDailyScan = async () => {
    setBanner({ type: 'info', text: 'Evaluating every constituent of the 10-index universe...' });
    try {
      const res = await triggerNseSwingScan({
        reference_capital: refCapital,
        risk_per_trade_pct: riskPct,
        sync_execute: true,
      });
      setScan(res);
      setBanner({
        type: 'success',
        text: `Daily scan ${res.status}: ${res.processed_instruments}/${res.expected_instruments} constituents scored (${res.market_regime}, Market ${res.market_score}/10).`,
      });
      await refreshCore();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Daily scan failed.' });
    }
  };

  const handleTriggerIngestion = async (runType: string) => {
    setBanner({ type: 'info', text: `Queued background ${runType} ingestion job...` });
    try {
      const res = await triggerNseSwingIngestion({
        run_type: runType,
        window_sessions: 300,
        delivery_days: 25,
        dry_run: ingDryRun,
        force_new: true,
      });
      setBanner({
        type: 'success',
        text: `Background ${runType} run ${res.run_id?.slice(0, 10)} submitted (status: ${res.status}). Refresh to monitor checkpoint progress.`,
      });
      setTimeout(() => refreshCore(), 2000);
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed to trigger ingestion.' });
    }
  };

  const handleEnterPaper = async (planId: string) => {
    try {
      const pt = await enterNseSwingPaperTrade(planId);
      setBanner({
        type: 'success',
        text: `Simulated PAPER entry for ${pt.symbol}: ${pt.qty} sh @ ₹${pt.entry_price} (slippage ₹${pt.slippage}). No live order placed.`,
      });
      setSelectedDetail(null);
      await refreshCore();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Paper entry rejected.' });
    }
  };

  const handleClosePaper = async (pt: NseSwingPaperTrade) => {
    const raw = window.prompt(`Enter simulated paper exit price for ${pt.symbol} (Entry ₹${pt.entry_price}):`, String(pt.target_1));
    if (!raw) return;
    const px = Number(raw);
    if (!Number.isFinite(px) || px <= 0) return;
    try {
      const closed = await closeNseSwingPaperTrade(pt.paper_trade_id, px, 'MANUAL_PAPER_EXIT');
      setBanner({
        type: 'success',
        text: `Closed paper trade ${closed.symbol} @ ₹${closed.exit_price} — Net P&L: ${fmtInr(closed.net_pnl)} after statutory charges.`,
      });
      await refreshCore();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed closing paper trade.' });
    }
  };

  const handleRunBacktest = async () => {
    setBtRunning(true);
    setBanner(null);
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
      setBanner({
        type: 'success',
        text: `Parity backtest completed: ${rep.total_trades} trades, Net P&L ${fmtInr(rep.net_pnl)}, Expectancy ${rep.expectancy_r}R.`,
      });
      await refreshCore();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Backtest failed.' });
    } finally {
      setBtRunning(false);
    }
  };

  const breadth = scan?.market_report?.selected_universe_breadth;
  const sf = universe?.session_freshness || universe?.history_completeness?.session_freshness;
  const isCurrent = Boolean(sf?.is_current);
  const freshnessLabel =
    sf?.freshness_status === 'CURRENT'
      ? `EOD CURRENT (${sf.latest_expected_trading_session})`
      : sf?.freshness_status === 'DATA_READY_SCAN_PENDING'
        ? `DATA READY (${sf.latest_available_complete_data_session}) · SCAN PENDING`
        : sf?.freshness_status === 'BEHIND_EXPECTED_SESSION'
          ? `BEHIND EXPECTED SESSION (${sf.latest_expected_trading_session})`
          : 'EOD HISTORICAL: INGESTION REQUIRED';

  const isViewingHistorical = Boolean(scan && latestScanId && scan.run_id !== latestScanId);
  const activeTabGuide = TAB_GUIDES[subView];
  const filteredDqEvents = dqEvents.filter((ev) => {
    const ls = (ev.lifecycle_status || 'ACTIVE').toUpperCase();
    if (dqLifecycleTab === 'current') return ls === 'ACTIVE' || ls === 'BLOCKING';
    if (dqLifecycleTab === 'quarantined') return ls === 'QUARANTINED';
    if (dqLifecycleTab === 'historical') return ls === 'RESOLVED' || ls === 'SUPERSEDED';
    return true;
  });

  return (
    <div className="nse-swing-root h-full flex flex-col bg-[#060a12] text-slate-100 overflow-hidden">
      {/* Top Engine Bar */}
      <div className="nse-swing-header flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-3">
          <div className="p-2 rounded-lg bg-sky-500/15 border border-sky-500/30 flex items-center justify-center shrink-0">
            <Compass size={18} aria-hidden="true" focusable="false" className="text-sky-400" />
          </div>
          <div className="space-y-1">
            <div className="text-sm font-bold text-white tracking-wide flex flex-wrap items-center gap-2">
              <span>NSE SWING-TRADING STOCK SELECTION ENGINE</span>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                10-INDEX UNION · LONG-ONLY · PAPER ONLY · MAX 5 SESSIONS
              </span>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30">
                NO ATR · NO PULLBACK · NO LIVE ORDERS
              </span>
              <span
                className={`text-[10px] font-mono px-2 py-0.5 rounded border ${isCurrent
                  ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                  : 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                  }`}
              >
                {freshnessLabel}
              </span>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
                INTRADAY LIVE TICKS: OPTIONAL FOR EOD
              </span>
            </div>
            <div className="text-[11px] font-mono text-slate-400 flex flex-wrap items-center gap-2">
              <span>
                Universe: <strong className="text-slate-200">{universe?.deduplicated_unique_count ?? 0}</strong> unique constituents (
                <strong className="text-slate-200">{universe?.active_snapshots_count ?? 0}/10</strong> indices)
              </span>
              <span className="text-slate-500">·</span>
              <span>
                ≥200d History: <strong className="text-emerald-300">{universe?.history_completeness?.stocks_ge_200_sessions ?? 0}</strong>
              </span>
              <span className="text-slate-500">·</span>
              <span>
                Delivery: <strong className="text-sky-300">{universe?.history_completeness?.delivery_coverage_pct ?? 0}%</strong>
              </span>
              <span className="text-slate-500">·</span>
              <span>
                Expected Session: <strong className="text-slate-200">{sf?.latest_expected_trading_session ?? '—'}</strong>
              </span>
              <span className="text-slate-500">·</span>
              <span>
                Complete Data: <strong className={sf?.data_is_current ? 'text-emerald-300' : 'text-amber-300'}>{sf?.latest_available_complete_data_session ?? '—'}</strong>
              </span>
              <span className="text-slate-500">·</span>
              <span>
                Active Scan: <strong className={sf?.scan_is_current ? 'text-emerald-300' : 'text-amber-300'}>{scan?.trade_date ?? sf?.latest_completed_scan_session ?? '—'}</strong>
                {scan?.market_regime ? ` (${scan.market_regime})` : ''}
              </span>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={refreshCore}
            disabled={loading}
            className="px-2.5 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-mono flex items-center gap-1.5"
          >
            <RefreshCw size={13} aria-hidden="true" focusable="false" className={loading ? 'animate-spin' : ''} />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            onClick={handleRunDailyScan}
            className="px-3.5 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-xs font-bold flex items-center gap-1.5 shadow-lg shadow-sky-600/20"
          >
            <Play size={13} aria-hidden="true" focusable="false" />
            <span>Run Daily 10-Index Scan</span>
          </button>
        </div>
      </div>

      {/* Sub-Navigation (Accessible Labels, aria-hidden SVG Icons, Exact Reconciled Counts) */}
      <div className="nse-swing-subnav" role="tablist" aria-label="NSE Swing Engine Views">
        {([
          { id: 'dashboard', label: 'Daily Dashboard', icon: Activity },
          { id: 'phase23', label: 'Phase 2–3 Screening', icon: Filter },
          { id: 'phase4_research', label: 'Phase 4 Research & Catalysts', icon: FileSearch },
          { id: 'phase5_paper', label: 'Phase 5 Paper Plans', icon: ShieldCheck },
          { id: 'phase6_hub', label: 'Phase 6 Backtests & Audit', icon: TrendingUp },
          { id: 'ledger', label: `All-Stock Ledger (${scan?.processed_instruments ?? ledgerTotal})`, icon: BarChart3 },
          {
            id: 'rejections',
            label: `Excluded (${rejectionsTotal || ((scan?.state_counts?.REJECTED ?? 0) + (scan?.state_counts?.BLOCKED ?? 0) + (scan?.state_counts?.DATA_INCOMPLETE ?? 0) + (scan?.state_counts?.NO_SETUP ?? 0))})`,
            icon: ShieldAlert,
          },
          { id: 'plans_paper', label: `Cleared Plans (${plans.length})`, icon: Briefcase },
          { id: 'ingestion', label: 'Universe & Ops (P1)', icon: Database },
          { id: 'backtest', label: 'Calibration Lab', icon: TrendingUp },
          { id: 'my_workspace', label: `My Swing Workspace${wsUrgentCount > 0 ? ` (${wsUrgentCount}!)` : ''}`, icon: Compass },
        ] as Array<{ id: SubView; label: string; icon: typeof Activity }>).map((tab) => {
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
            </button>
          );
        })}
      </div>

      {/* Persistent Tab Context, Historical Scan Selector & Guide Bar (Available on ALL 11 Tabs) */}
      <div className="px-4 py-2 bg-[#090f1d] border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2 shrink-0 text-xs">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30 shrink-0">
            TAB {activeTabGuide.tabNumber}/11
          </span>
          <span className="font-semibold text-slate-200 shrink-0">{activeTabGuide.title}</span>
          <span className="text-slate-500 hidden md:inline">—</span>
          <span className="text-[11px] text-slate-400 truncate max-w-xl hidden md:inline">{activeTabGuide.subtitle}</span>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {scanHistory.length > 0 && (
            <div className="flex items-center gap-1.5 bg-[#060a12] border border-slate-700/80 rounded px-2 py-1 font-mono text-[11px]">
              <History size={12} aria-hidden="true" focusable="false" className="text-sky-400 shrink-0" />
              <label htmlFor="nse-historical-scan-select" className="text-[10px] text-slate-400">
                Scan Run:
              </label>
              <select
                id="nse-historical-scan-select"
                value={scan?.run_id || ''}
                onChange={(e) => handleSelectHistoricalScan(e.target.value)}
                className="bg-transparent text-slate-200 outline-none text-[11px] cursor-pointer"
              >
                {scanHistory.map((h, idx) => (
                  <option key={h.run_id} value={h.run_id} className="bg-[#0b111e] text-slate-200">
                    {h.trade_date} · {h.status} · {h.processed_instruments}/{h.expected_instruments} · {h.run_id.slice(0, 8)}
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
            className="px-2.5 py-1 rounded bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/35 text-xs font-mono flex items-center gap-1.5 transition-colors"
          >
            <BookOpen size={13} aria-hidden="true" focusable="false" />
            <span>5-Step Walkthrough</span>
          </button>

          <TabGuideButton
            onClick={() => setGuideModal({ tab: subView, initialMode: 'tab_guide' })}
            label="Guide / How to Use"
          />
        </div>
      </div>

      {/* Status Banner */}
      {banner && (
        <div
          className={`mx-4 mt-2.5 px-3 py-2 rounded text-xs flex items-center justify-between border ${banner.type === 'error'
            ? 'bg-rose-500/10 border-rose-500/40 text-rose-300'
            : banner.type === 'success'
              ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
              : 'bg-sky-500/10 border-sky-500/40 text-sky-300'
            }`}
        >
          <span>{banner.text}</span>
          <button onClick={() => setBanner(null)} className="font-bold ml-4">✕</button>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {/* ================================================================= */}
        {/* SUB-VIEW 1: DAILY DASHBOARD                                       */}
        {/* ================================================================= */}
        {subView === 'dashboard' && (
          <>
            {!scan ? (
              <div className="p-8 rounded-xl bg-[#0b111e] border border-slate-800 text-center space-y-3">
                <AlertTriangle size={28} className="text-amber-400 mx-auto" />
                <h3 className="text-sm font-bold text-white">No Daily Scan Run Persisted Yet</h3>
                <p className="text-xs text-slate-400 max-w-xl mx-auto">
                  Ensure Phase 1 universe &amp; historical bars are ingested in <strong>Universe &amp; Ingestion Ops</strong>, then click <strong>Run Daily 10-Index Scan</strong> to evaluate every unique constituent.
                </p>
              </div>
            ) : (
              <>
                {/* Top KPI Strip: Scan Status, Completion & Market Regime */}
                <div className="grid grid-cols-2 md:grid-cols-6 gap-3 font-mono">
                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-slate-400 uppercase">Scan Date &amp; Run ID</div>
                    <div className="text-sm font-bold text-white mt-1">{scan.trade_date}</div>
                    <div className="flex flex-wrap items-center gap-1.5 mt-1">
                      <span className={`inline-block text-[10px] px-1.5 py-0.5 rounded border ${scan.status === 'COMPLETE' ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' : 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                        }`}>
                        {scan.status} ({scan.completion_pct}%)
                      </span>
                      <span className="text-[9px] text-slate-500">{scan.run_id.slice(0, 8)}</span>
                    </div>
                  </div>

                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-slate-400 uppercase">Universe Reconciled</div>
                    <div className="text-lg font-bold text-white mt-1">
                      {scan.processed_instruments} / {scan.expected_instruments}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Incomplete: {scan.state_counts?.DATA_INCOMPLETE ?? 0} · Failed: {scan.failed_instruments}
                    </div>
                  </div>

                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-slate-400 uppercase">Market Regime (No VIX)</div>
                    <div className={`text-sm font-bold mt-1 ${scan.market_regime === 'RISK_OFF' ? 'text-rose-400' :
                      scan.market_regime === 'STRONG_UPTREND' ? 'text-emerald-400' : 'text-sky-300'
                      }`}>
                      {scan.market_regime}
                    </div>
                    <div className="text-[10px] text-slate-400">Market Score: <strong>{scan.market_score} / 10</strong></div>
                  </div>

                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-slate-400 uppercase">Selected-Universe Breadth</div>
                    <div className="text-sm font-bold text-white mt-1">
                      {((breadth?.pct_above_ema20 ?? 0) * 100).toFixed(1)}% &gt; 20 EMA
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Adv {breadth?.advances ?? 0} / Dec {breadth?.declines ?? 0} (A/D {breadth?.advance_decline_ratio ?? 0})
                    </div>
                  </div>

                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-slate-400 uppercase">Cleared / Provisional</div>
                    <div className="text-lg font-bold text-emerald-400 mt-1">
                      {(scan.state_counts?.ENTRY_READY ?? 0) + (scan.state_counts?.TRADE_CANDIDATE ?? 0)}{' '}
                      <span className="text-xs font-normal text-amber-300">
                        / {scan.state_counts?.PROVISIONAL_CANDIDATE ?? 0} prov.
                      </span>
                    </div>
                    <div className="text-[10px] text-indigo-300">
                      Pre-Breakout Watch: {scan.state_counts?.PRE_BREAKOUT_WATCHLIST ?? 0}
                    </div>
                  </div>

                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-slate-400 uppercase">Engine Said NO</div>
                    <div className="text-lg font-bold text-rose-400 mt-1">
                      {(scan.state_counts?.REJECTED ?? 0) + (scan.state_counts?.BLOCKED ?? 0)}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Blocked: {scan.state_counts?.BLOCKED ?? 0} · Watch/NoSetup: {(scan.state_counts?.WATCHLIST ?? 0) + (scan.state_counts?.NO_SETUP ?? 0)}
                    </div>
                  </div>
                </div>

                {/* Partial Scan Warning (Never hide incomplete runs!) */}
                {scan.status !== 'COMPLETE' && scan.source_health?.partial_warning && (
                  <div className="p-2.5 rounded bg-amber-500/10 border border-amber-500/35 text-amber-200 text-xs flex items-center gap-2">
                    <AlertTriangle size={14} className="shrink-0" />
                    <span>
                      <strong>Partial Scan Notice:</strong> {scan.source_health.partial_warning} Incomplete stocks are strictly excluded from trade candidates.
                    </span>
                  </div>
                )}

                {/* Regime Permitted Behavior + 10-Index Performance Heatmap */}
                <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-xs font-bold uppercase text-sky-400">
                        10-Index Leadership, Trend &amp; Breadth Heatmap (Broad vs Concentrated Check)
                      </h3>
                      <p className="text-[11px] text-slate-400 mt-0.5">{scan.market_report?.permitted_behavior}</p>
                    </div>
                    <span className="text-[10px] font-mono text-slate-400">
                      20D Highs: {breadth?.new_20d_highs ?? 0} · 52W Highs: {breadth?.new_52w_highs ?? 0} · Eq-Wt 5D: {fmtPct(breadth?.equal_weight_5d_return, true)}
                    </span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs font-mono">
                      <thead>
                        <tr className="text-slate-400 border-b border-slate-800 text-left text-[11px]">
                          <th className="py-1.5 px-2">Rank</th>
                          <th className="py-1.5 px-2">Index</th>
                          <th className="py-1.5 px-2">Kind</th>
                          <th className="py-1.5 px-2 text-right">Close</th>
                          <th className="py-1.5 px-2 text-right">1D</th>
                          <th className="py-1.5 px-2 text-right">3D</th>
                          <th className="py-1.5 px-2 text-right">5D</th>
                          <th className="py-1.5 px-2 text-right">RS vs Nifty 5D</th>
                          <th className="py-1.5 px-2 text-right">&gt;20 EMA</th>
                          <th className="py-1.5 px-2 text-right">Adv/Dec</th>
                          <th className="py-1.5 px-2">Participation</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {(scan.market_report?.indices || []).map((idx) => (
                          <tr key={idx.index_code} className="hover:bg-slate-800/30">
                            <td className="py-1.5 px-2 text-sky-400 font-bold">#{idx.leadership_rank}</td>
                            <td className="py-1.5 px-2 font-sans font-semibold text-slate-200">{idx.display_name}</td>
                            <td className="py-1.5 px-2 text-[10px] text-slate-400">{idx.index_kind}</td>
                            <td className="py-1.5 px-2 text-right">{idx.close ? idx.close.toLocaleString('en-IN') : '—'}</td>
                            <td className={`py-1.5 px-2 text-right ${(idx.returns?.['1d'] ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                              {fmtPct(idx.returns?.['1d'], true)}
                            </td>
                            <td className={`py-1.5 px-2 text-right ${(idx.returns?.['3d'] ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                              {fmtPct(idx.returns?.['3d'], true)}
                            </td>
                            <td className={`py-1.5 px-2 text-right font-bold ${(idx.returns?.['5d'] ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                              {fmtPct(idx.returns?.['5d'], true)}
                            </td>
                            <td className={`py-1.5 px-2 text-right ${(idx.rs_vs_nifty_5d ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                              {fmtPct(idx.rs_vs_nifty_5d, true)}
                            </td>
                            <td className="py-1.5 px-2 text-right">
                              {(idx.members_above_ema20_pct * 100).toFixed(0)}% ({idx.members_above_ema20_count}/{idx.valid_member_count})
                            </td>
                            <td className="py-1.5 px-2 text-right text-slate-300">{idx.advances}/{idx.declines}</td>
                            <td className="py-1.5 px-2">
                              <span className={`text-[10px] px-1.5 py-0.5 rounded ${idx.participation_quality === 'BROAD_PARTICIPATION'
                                ? 'bg-emerald-500/15 text-emerald-300'
                                : idx.participation_quality === 'CONCENTRATED_IN_FEW_WEIGHTS'
                                  ? 'bg-amber-500/15 text-amber-300'
                                  : 'bg-slate-800 text-slate-400'
                                }`}>
                                {idx.participation_quality}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Strict Clearance Separation: Research-Cleared vs Technically Provisional vs Pre-Breakout */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  {[
                    {
                      title: 'Research-Complete & Cleared Candidates',
                      subtitle: 'Corporate calendar & all hard gates verified',
                      items: clearedCandidates,
                      color: 'text-emerald-400',
                      emptyText:
                        scan.source_health?.corporate_events_feed_verified === false
                          ? `0 cleared on ${scan.trade_date}: mandatory corporate announcement/results feeds are NOT_CONFIGURED (ELIG-009). No trade plans issued without event clearance.`
                          : `None passed all strict gates on ${scan.trade_date}.`,
                    },
                    {
                      title: 'Technically Qualified — Provisional Only',
                      subtitle: 'Tech/Risk gates pass · Awaiting Corporate Feeds (No Cleared Plan)',
                      items: provisionalCandidates,
                      color: 'text-amber-300',
                      emptyText: `No provisional technical breakouts awaiting corporate clearance on ${scan.trade_date}.`,
                    },
                    {
                      title: 'Pre-Breakout Watchlist (Within 2% — No Entry Yet)',
                      subtitle: 'Bullish trend & RS active · Below breakout level',
                      items: preBreakouts.slice(0, 12),
                      color: 'text-indigo-400',
                      emptyText: `None within 2% pre-breakout zone on ${scan.trade_date}.`,
                    },
                  ].map((panel) => (
                    <div key={panel.title} className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <h3 className={`text-xs font-bold uppercase ${panel.color}`}>{panel.title}</h3>
                          <div className="text-[10px] text-slate-400">{panel.subtitle}</div>
                        </div>
                        <span className="text-[11px] font-mono text-slate-300 shrink-0">{panel.items.length}</span>
                      </div>
                      {panel.items.length === 0 ? (
                        <div className="p-4 text-center text-xs text-slate-400 bg-[#070b12] rounded border border-slate-800/60">
                          {panel.emptyText}
                        </div>
                      ) : (
                        <div className="space-y-1.5 max-h-72 overflow-y-auto">
                          {panel.items.map((r) => (
                            <div
                              key={r.symbol}
                              onClick={() => handleOpenDetail(r.symbol)}
                              className="p-2.5 rounded bg-[#070b12] border border-slate-800/80 hover:border-sky-500/50 cursor-pointer transition-all"
                            >
                              <div className="flex items-center justify-between font-mono">
                                <span className="font-bold text-white text-xs">
                                  {r.rank ? `#${r.rank} ` : ''}{r.symbol}
                                </span>
                                <span className={`text-xs font-bold ${r.state === 'PROVISIONAL_CANDIDATE' ? 'text-amber-300' : 'text-sky-300'}`}>
                                  {r.score.toFixed(1)}/100
                                </span>
                              </div>
                              <div className="text-[10px] font-mono text-slate-400 mt-0.5 flex items-center justify-between">
                                <span>{r.breakout_type || 'PRE_BREAKOUT'} · Vol {r.volume_ratio_20d ?? '—'}x</span>
                                <span className="text-emerald-400">RS5D {fmtPct(r.rs_vs_nifty_5d_pct)}</span>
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
        {/* SUB-VIEW 2: ALL-STOCK INSIGHT REPORTS & SCAN LEDGER (ALL 501)     */}
        {/* ================================================================= */}
        {subView === 'ledger' && (
          <div className="space-y-3">
            {/* Quick-Select All-Stock Insight Summary Strip */}
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-bold uppercase text-sky-400">
                    All-Stock Insight Reports &amp; Scan Ledger ({scan?.processed_instruments ?? ledgerTotal} / {scan?.expected_instruments ?? ledgerTotal} Constituents)
                  </h3>
                  <div className="text-[11px] text-slate-400">
                    Every constituent in the 10-index union — accepted, provisional, rejected, blocked, or data-incomplete — receives a complete persisted stock-level Insight Report. Click <strong>Insight Report</strong> on any row to inspect full rules, momentum, indicators, catalysts, and lineage.
                  </div>
                </div>
                {scan && (
                  <a
                    href={getNseSwingExportCsvUrl(scan.run_id, false)}
                    className="px-3 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 flex items-center gap-1 font-mono text-xs shrink-0"
                  >
                    <Download size={12} aria-hidden="true" focusable="false" />
                    <span>Export Full CSV</span>
                  </a>
                )}
              </div>

              {/* Quick State Filter Chips */}
              <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
                {[
                  { key: '', label: `All Constituents (${scan?.processed_instruments ?? ledgerTotal})` },
                  { key: 'PROVISIONAL_CANDIDATE', label: `Provisional (${scan?.state_counts?.PROVISIONAL_CANDIDATE ?? 0})` },
                  { key: 'PRE_BREAKOUT_WATCHLIST', label: `Pre-Breakout (${scan?.state_counts?.PRE_BREAKOUT_WATCHLIST ?? 0})` },
                  { key: 'REJECTED', label: `Rejected (${scan?.state_counts?.REJECTED ?? 0})` },
                  { key: 'BLOCKED', label: `Blocked / REIT (${scan?.state_counts?.BLOCKED ?? 0})` },
                  { key: 'DATA_INCOMPLETE', label: `Data Incomplete <200d (${scan?.state_counts?.DATA_INCOMPLETE ?? 0})` },
                ].map((chip) => (
                  <button
                    key={chip.key || 'ALL'}
                    type="button"
                    onClick={() => setFilterState(chip.key)}
                    className={`px-2 py-0.5 rounded border transition-colors ${filterState === chip.key
                      ? 'bg-sky-500/25 text-sky-200 border-sky-500/50 font-bold'
                      : 'bg-[#070b12] text-slate-300 border-slate-800 hover:border-slate-700'
                      }`}
                  >
                    <span>{chip.label}</span>
                  </button>
                ))}
              </div>

              {/* Search, Index, State, Breakout, Min Score & Sort Controls */}
              <div className="flex flex-wrap items-center gap-2 text-xs pt-1 border-t border-slate-800/70">
                <div className="flex items-center gap-1.5 bg-[#070b12] border border-slate-700 rounded px-2 py-1">
                  <Search size={13} aria-hidden="true" focusable="false" className="text-slate-400" />
                  <input
                    value={filterSearch}
                    onChange={(e) => setFilterSearch(e.target.value)}
                    placeholder="Search symbol / company / ISIN..."
                    className="bg-transparent outline-none text-xs w-44"
                  />
                </div>
                <select value={filterIndex} onChange={(e) => setFilterIndex(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs">
                  <option value="">All 10 Indices</option>
                  {TEN_INDICES.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
                <select value={filterState} onChange={(e) => setFilterState(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs">
                  <option value="">All States</option>
                  {['ENTRY_READY', 'TRADE_CANDIDATE', 'PROVISIONAL_CANDIDATE', 'PRE_BREAKOUT_WATCHLIST', 'WATCHLIST', 'NO_SETUP', 'REJECTED', 'BLOCKED', 'DATA_INCOMPLETE'].map((st) => (
                    <option key={st} value={st}>{st}</option>
                  ))}
                </select>
                <select value={filterBreakout} onChange={(e) => setFilterBreakout(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs">
                  <option value="">All Breakout Types</option>
                  <option value="HIGH_52W">HIGH_52W (252D)</option>
                  <option value="HIGH_50D">HIGH_50D</option>
                  <option value="HIGH_20D">HIGH_20D</option>
                  <option value="RANGE_5_20D">RANGE_5_20D</option>
                </select>
                <input
                  type="number"
                  value={filterMinScore}
                  onChange={(e) => setFilterMinScore(e.target.value)}
                  placeholder="Min score"
                  className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs w-24 font-mono"
                />
                <select
                  value={`${ledgerSortBy}:${ledgerSortDir}`}
                  onChange={(e) => {
                    const [sb, sd] = e.target.value.split(':') as [typeof ledgerSortBy, 'asc' | 'desc'];
                    setLedgerSortBy(sb);
                    setLedgerSortDir(sd);
                  }}
                  className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                >
                  <option value="score:desc">Sort: Score (High → Low)</option>
                  <option value="return_5d:desc">Sort: 5D Return (High → Low)</option>
                  <option value="rs_nifty_5d:desc">Sort: RS vs Nifty 5D (High → Low)</option>
                  <option value="volume_ratio:desc">Sort: Volume Ratio (High → Low)</option>
                  <option value="symbol:asc">Sort: Symbol (A → Z)</option>
                </select>
                <button type="button" onClick={() => loadFilteredLedger(1)} className="px-3 py-1 rounded bg-sky-600 text-white font-semibold flex items-center gap-1">
                  <Filter size={12} aria-hidden="true" focusable="false" />
                  <span>Apply</span>
                </button>
              </div>
            </div>

            <div className="rounded-lg bg-[#0b111e] border border-slate-800 overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="text-[11px] text-slate-400 border-b border-slate-800 text-left">
                    <th className="py-2 px-2">Rank</th>
                    <th className="py-2 px-2">Symbol</th>
                    <th className="py-2 px-2">Indices</th>
                    <th className="py-2 px-2">Benchmark</th>
                    <th className="py-2 px-2 text-right">Close</th>
                    <th className="py-2 px-2 text-right">5D Ret</th>
                    <th className="py-2 px-2 text-right">RS Nifty</th>
                    <th className="py-2 px-2 text-right">Vol / Deliv</th>
                    <th className="py-2 px-2 text-right">Score</th>
                    <th className="py-2 px-2">State</th>
                    <th className="py-2 px-2">Top Failure / Reason</th>
                    <th className="py-2 px-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {ledgerRows.map((r) => (
                    <React.Fragment key={r.symbol}>
                      <tr className="hover:bg-slate-800/30">
                        <td className="py-2 px-2 text-emerald-400 font-bold">{r.rank ? `#${r.rank}` : '—'}</td>
                        <td className="py-2 px-2">
                          <div className="font-bold text-white">{r.symbol}</div>
                          <div className="text-[10px] font-sans text-slate-400 truncate max-w-[160px]">{r.company_name}</div>
                        </td>
                        <td className="py-2 px-2 text-[10px] text-slate-400 max-w-[140px] truncate" title={r.index_memberships.join(', ')}>
                          {r.index_memberships.map((m) => m.replace('NIFTY_', '')).join(', ')}
                        </td>
                        <td className="py-2 px-2 text-[10px]">
                          <div className="text-slate-200 truncate max-w-[130px]">{r.primary_benchmark_id}</div>
                          <div className="text-slate-500">{r.benchmark_type}</div>
                        </td>
                        <td className="py-2 px-2 text-right">{fmtInr(r.last_close)}</td>
                        <td className={`py-2 px-2 text-right ${(r.return_5d_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {fmtPct(r.return_5d_pct)}
                        </td>
                        <td className={`py-2 px-2 text-right ${(r.rs_vs_nifty_5d_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                          {fmtPct(r.rs_vs_nifty_5d_pct)}
                        </td>
                        <td className="py-2 px-2 text-right text-slate-300">
                          {r.volume_ratio_20d != null ? `${r.volume_ratio_20d.toFixed(2)}x` : '—'} / {r.delivery_ratio_20d != null ? `${r.delivery_ratio_20d.toFixed(2)}x` : '—'}
                        </td>
                        <td className="py-2 px-2 text-right">
                          <button
                            onClick={() => setExpandedRow(expandedRow === r.symbol ? null : r.symbol)}
                            className="font-bold text-sky-300 underline decoration-dotted"
                            title="Expand 100-point score ledger"
                          >
                            {r.score.toFixed(1)}
                          </button>
                        </td>
                        <td className="py-2 px-2">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border ${stateStyle(r.state)}`}>{r.state}</span>
                        </td>
                        <td className="py-2 px-2 text-[10px] font-sans text-slate-400 max-w-[220px] truncate" title={r.decision_summary}>
                          {r.failed_rules.length > 0 ? `${r.failed_rules[0].rule_id}: ${r.failed_rules[0].message}` : 'All gates passed'}
                        </td>
                        <td className="py-2 px-2 text-right">
                          <button
                            onClick={() => handleOpenDetail(r.symbol)}
                            className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 hover:bg-sky-500/30"
                          >
                            Insight Report
                          </button>
                        </td>
                      </tr>
                      {expandedRow === r.symbol && (
                        <tr className="bg-[#070b12]">
                          <td colSpan={12} className="p-3">
                            <div className="grid grid-cols-2 md:grid-cols-7 gap-2">
                              {Object.entries(r.score_breakdown?.categories || {}).map(([ck, cv]) => (
                                <div key={ck} className="p-2 rounded bg-[#0b111e] border border-slate-800">
                                  <div className="text-[9px] text-slate-400 uppercase">{ck.replace(/_/g, ' ')}</div>
                                  <div className="text-xs font-bold text-white">{cv.earned} / {cv.max}</div>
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
            <div className="flex items-center justify-between text-xs font-mono text-slate-400">
              <span>Showing page {ledgerPage} · Total {ledgerTotal} unique constituents</span>
              <div className="space-x-2">
                <button disabled={ledgerPage <= 1} onClick={() => loadFilteredLedger(ledgerPage - 1)} className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40">Prev</button>
                <button disabled={ledgerPage * 50 >= ledgerTotal} onClick={() => loadFilteredLedger(ledgerPage + 1)} className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40">Next</button>
              </div>
            </div>
          </div>
        )}

        {/* ================================================================= */}
        {/* SUB-VIEW 3: REJECTION & EXCLUSION AUDIT LEDGER + FUNNEL AUDIT     */}
        {/* ================================================================= */}
        {subView === 'rejections' && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
              <button
                type="button"
                onClick={() => setRejViewMode('list')}
                className={`px-3 py-1.5 rounded border ${rejViewMode === 'list' ? 'bg-rose-600/25 text-rose-200 border-rose-500/50 font-bold' : 'bg-[#0b111e] text-slate-300 border-slate-800'}`}
              >
                <span>Excluded Securities List ({rejectionMeta.uniqueExcluded})</span>
              </button>
              <button
                type="button"
                onClick={() => setRejViewMode('funnel')}
                className={`px-3 py-1.5 rounded border ${rejViewMode === 'funnel' ? 'bg-indigo-600/25 text-indigo-200 border-indigo-500/50 font-bold' : 'bg-[#0b111e] text-slate-300 border-slate-800'}`}
              >
                <span>Rejection Funnel &amp; Sensitivity Audit</span>
              </button>
            </div>

            {rejViewMode === 'funnel' && scan ? (
              <RejectionFunnelPanel runId={scan.run_id} onInspectStock={handleOpenDetail} />
            ) : (
            <div className="space-y-3">
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-bold uppercase text-rose-400">Exclusion &amp; Gate-Failure Audit Ledger</h3>
                  <div className="text-[11px] font-mono text-slate-400 mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    <span>
                      Unique Excluded Securities: <strong className="text-slate-100">{rejectionMeta.uniqueExcluded}</strong> / {scan?.processed_instruments ?? 501}
                    </span>
                    <span className="text-slate-600">·</span>
                    <span className="text-rose-300"><strong>{rejectionMeta.uniqueRejected}</strong> Rejected</span>
                    <span className="text-slate-600">·</span>
                    <span className="text-red-300"><strong>{rejectionMeta.uniqueBlocked}</strong> Blocked (Surveillance + RR REITs)</span>
                    <span className="text-slate-600">·</span>
                    <span className="text-slate-300"><strong>{rejectionMeta.uniqueDataIncomplete}</strong> Data Incomplete (&lt;200d listings)</span>
                    <span className="text-slate-600">·</span>
                    <span className="text-amber-300">
                      Provisional Pending Research (separate, NOT excluded): <strong>{rejectionMeta.provisionalCount}</strong>
                    </span>
                  </div>
                  <div className="text-[10px] font-mono text-slate-500 mt-0.5">
                    Total Failed Rule Evaluations Across Excluded Stocks: <strong className="text-amber-300">{rejectionMeta.totalFailedRules}</strong> (a single stock can fail multiple setup/eligibility rules) · Scan Run: {scan?.run_id?.slice(0, 10) || '—'} ({scan?.trade_date || '—'})
                  </div>
                </div>
                {scan && (
                  <a href={getNseSwingExportCsvUrl(scan.run_id, true)} className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-xs font-mono text-slate-200 flex items-center gap-1">
                    <Download size={12} aria-hidden="true" focusable="false" />
                    <span>Export Rejections CSV</span>
                  </a>
                )}
              </div>

              {/* Excluded Bucket State Filter Pills */}
              <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
                {[
                  { key: '', label: `All Excluded (${rejectionMeta.uniqueExcluded})` },
                  { key: 'REJECTED', label: `Rejected (${rejectionMeta.uniqueRejected})` },
                  { key: 'BLOCKED', label: `Blocked (${rejectionMeta.uniqueBlocked})` },
                  { key: 'DATA_INCOMPLETE', label: `Data Incomplete (${rejectionMeta.uniqueDataIncomplete})` },
                ].map((st) => (
                  <button
                    key={st.key || 'ALL_EXCL'}
                    type="button"
                    onClick={() => setRejStateFilter(st.key)}
                    className={`px-2.5 py-0.5 rounded border ${rejStateFilter === st.key
                      ? 'bg-rose-500/25 text-rose-200 border-rose-500/50 font-bold'
                      : 'bg-[#070b12] text-slate-300 border-slate-800 hover:border-slate-700'
                      }`}
                  >
                    <span>{st.label}</span>
                  </button>
                ))}
              </div>

              {/* Rule Frequency Filter Pills */}
              <div className="flex flex-wrap gap-1.5 font-mono text-[11px] pt-1 border-t border-slate-800/70">
                <button
                  type="button"
                  onClick={() => setRejRuleFilter('')}
                  className={`px-2 py-0.5 rounded border ${!rejRuleFilter ? 'bg-sky-500/20 text-sky-300 border-sky-500/40' : 'bg-[#070b12] text-slate-400 border-slate-800'}`}
                >
                  <span>ALL RULES</span>
                </button>
                {Object.entries(rejectionFreq).map(([rid, cnt]) => (
                  <button
                    key={rid}
                    type="button"
                    onClick={() => setRejRuleFilter(rid === rejRuleFilter ? '' : rid)}
                    className={`px-2 py-0.5 rounded border ${rejRuleFilter === rid ? 'bg-rose-500/25 text-rose-200 border-rose-500/50' : 'bg-[#070b12] text-slate-300 border-slate-800 hover:border-slate-700'
                      }`}
                  >
                    <span>{rid}: <strong>{cnt}</strong></span>
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-2">
              {rejections.map((item) => (
                <div key={item.symbol} className="p-3 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 font-mono">
                      <span className="font-bold text-white text-xs">{item.symbol}</span>
                      <span className="text-[11px] font-sans text-slate-400">{item.company_name}</span>
                      <span className={`text-[10px] px-1.5 py-0.5 rounded border ${stateStyle(item.state)}`}>{item.state}</span>
                      <span className="text-[11px] text-slate-400">Score {item.score.toFixed(1)}/100</span>
                    </div>
                    <button onClick={() => handleOpenDetail(item.symbol)} className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 text-xs font-mono">
                      Full Insight
                    </button>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-1.5">
                    {(item.reasons || []).map((rr: any) => (
                      <div key={rr.rule_id} className="p-2 rounded bg-[#070b12] border border-slate-800 text-[11px]">
                        <div className="font-mono text-rose-300 font-bold flex justify-between">
                          <span>[{rr.rule_id}] {rr.severity}</span>
                          <span className="text-slate-400">Obs: {rr.observed_value ?? '—'} | Req: {rr.threshold_value ?? '—'}</span>
                        </div>
                        <div className="text-slate-300 mt-0.5">{rr.message}</div>
                        {rr.reconsider_when && <div className="text-[10px] text-amber-300 mt-0.5">Reconsider: {rr.reconsider_when}</div>}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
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
            {/* Risk Envelope Controls */}
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-wrap items-center gap-4 text-xs font-mono">
                <div>
                  <label className="text-[10px] text-slate-400 block">REFERENCE CAPITAL (₹1L–₹5L)</label>
                  <input
                    type="number"
                    min={100000}
                    max={500000}
                    step={25000}
                    value={refCapital}
                    onChange={(e) => setRefCapital(Number(e.target.value))}
                    className="mt-0.5 bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs w-32"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400 block">RISK / TRADE (CAP 0.50%)</label>
                  <input
                    type="number"
                    min={0.1}
                    max={0.5}
                    step={0.05}
                    value={riskPct}
                    onChange={(e) => setRiskPct(Math.min(0.5, Number(e.target.value)))}
                    className="mt-0.5 bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs w-24"
                  />
                </div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">
                  <span className="text-[10px] text-slate-400 block">OPEN PAPER POSITIONS</span>
                  <strong className="text-sky-300">{paperSummary?.open_count ?? 0} / 3</strong> · Open Risk {fmtInr(paperSummary?.open_risk_inr)}
                </div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">
                  <span className="text-[10px] text-slate-400 block">REALIZED PAPER NET P&amp;L</span>
                  <strong className={(paperSummary?.realized_net_pnl_inr ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                    {fmtInr(paperSummary?.realized_net_pnl_inr)}
                  </strong>
                </div>
              </div>
              <span className="text-[10px] font-mono px-2.5 py-1 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35">
                PAPER TRADING ONLY · ZERO LIVE BROKER ORDERS · MAX 5 SESSIONS HOLD
              </span>
            </div>

            {/* Active Conditional EOD & Entry-Ready Plans */}
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <h3 className="text-xs font-bold uppercase text-sky-400">Prepared Next-Session Conditional Trade Plans ({plans.length})</h3>
              {plans.length === 0 ? (
                <div className="text-xs text-slate-400 p-4 bg-[#070b12] rounded">No qualifying trade plans exist yet. Only daily breakouts passing ALL hard eligibility, setup, structural-stop, and ≥1.5R post-cost reward rules generate plans.</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs font-mono">
                    <thead>
                      <tr className="text-[11px] text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-2 px-2">Symbol</th>
                        <th className="py-2 px-2">State</th>
                        <th className="py-2 px-2">Breakout</th>
                        <th className="py-2 px-2 text-right">Trigger</th>
                        <th className="py-2 px-2 text-right">Structural Stop</th>
                        <th className="py-2 px-2 text-right">T1 (1.5R) / T2 (2R)</th>
                        <th className="py-2 px-2 text-right">Qty · Cap</th>
                        <th className="py-2 px-2 text-right">Net R</th>
                        <th className="py-2 px-2">Max Hold</th>
                        <th className="py-2 px-2 text-right">Paper Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {plans.map((p) => (
                        <tr key={p.plan_id} className="hover:bg-slate-800/30">
                          <td className="py-2 px-2 font-bold text-white">{p.symbol}</td>
                          <td className="py-2 px-2 text-[10px] text-sky-300">{p.plan_state}</td>
                          <td className="py-2 px-2">{p.breakout_type} ({fmtInr(p.breakout_level)})</td>
                          <td className="py-2 px-2 text-right text-sky-300">{fmtInr(p.entry_trigger)}</td>
                          <td className="py-2 px-2 text-right text-rose-400">{fmtInr(p.stop_price)} ({p.stop_distance_pct}%)</td>
                          <td className="py-2 px-2 text-right text-emerald-400">{fmtInr(p.target_1)} / {fmtInr(p.target_2)}</td>
                          <td className="py-2 px-2 text-right">{p.planned_qty} · {fmtInr(p.capital_used, 0)}</td>
                          <td className="py-2 px-2 text-right text-emerald-300">{p.realistic_r}R</td>
                          <td className="py-2 px-2 text-slate-400">{p.max_hold_date}</td>
                          <td className="py-2 px-2 text-right">
                            {(p.plan_state === 'CONDITIONAL_EOD_PLAN' || p.plan_state === 'ENTRY_READY') ? (
                              <button
                                onClick={() => handleEnterPaper(p.plan_id)}
                                className="px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                              >
                                Paper Fill
                              </button>
                            ) : (
                              <span className="text-slate-500">{p.plan_state}</span>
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
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <h3 className="text-xs font-bold uppercase text-emerald-400">Simulated Paper-Trading Journal</h3>
              {(paperSummary?.items || []).length === 0 ? (
                <div className="text-xs text-slate-400 p-4 bg-[#070b12] rounded">No simulated paper trades recorded yet.</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs font-mono">
                    <thead>
                      <tr className="text-[11px] text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-2 px-2">Symbol</th>
                        <th className="py-2 px-2">Status</th>
                        <th className="py-2 px-2">Entry Date</th>
                        <th className="py-2 px-2 text-right">Entry</th>
                        <th className="py-2 px-2 text-right">Qty</th>
                        <th className="py-2 px-2 text-right">Stop / T1</th>
                        <th className="py-2 px-2 text-right">Exit</th>
                        <th className="py-2 px-2 text-right">Net P&amp;L</th>
                        <th className="py-2 px-2 text-right">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {(paperSummary?.items || []).map((pt) => (
                        <tr key={pt.paper_trade_id}>
                          <td className="py-2 px-2 font-bold text-white">{pt.symbol}</td>
                          <td className="py-2 px-2"><span className={`text-[10px] px-1.5 py-0.5 rounded ${pt.status === 'OPEN' ? 'bg-sky-500/20 text-sky-300' : 'bg-slate-800 text-slate-300'}`}>{pt.status}</span></td>
                          <td className="py-2 px-2">{pt.entry_date}</td>
                          <td className="py-2 px-2 text-right">{fmtInr(pt.entry_price)}</td>
                          <td className="py-2 px-2 text-right">{pt.qty}</td>
                          <td className="py-2 px-2 text-right text-slate-300">{fmtInr(pt.stop_price)} / {fmtInr(pt.target_1)}</td>
                          <td className="py-2 px-2 text-right">{pt.exit_price ? fmtInr(pt.exit_price) : '—'}</td>
                          <td className={`py-2 px-2 text-right font-bold ${pt.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>{fmtInr(pt.net_pnl)}</td>
                          <td className="py-2 px-2 text-right">
                            {pt.status === 'OPEN' && (
                              <button onClick={() => handleClosePaper(pt)} className="px-2 py-0.5 rounded bg-rose-500/20 text-rose-300">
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
        {/* SUB-VIEW 5: UNIVERSE & PHASE 1 INGESTION OPERATIONS               */}
        {/* ================================================================= */}
        {subView === 'ingestion' && (
          <div className="space-y-4">
            {/* Operational Controls */}
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-0.5">
                <h3 className="text-xs font-bold uppercase text-sky-400">Phase 1 Durable Ingestion Controls (Background Workers + Checkpoints)</h3>
                <div className="text-[11px] font-mono text-slate-400">
                  PostgreSQL: <strong className={health?.database_connected ? 'text-emerald-400' : 'text-rose-400'}>{health?.database_connected ? 'CONNECTED' : 'UNAVAILABLE'}</strong> ·
                  Upstox Auth: <strong className={health?.provider_credentials_configured ? 'text-emerald-400' : 'text-amber-400'}>{health?.provider_credentials_configured ? 'CONFIGURED' : 'NOT CONFIGURED'}</strong> ·
                  Limiter: {health?.provider_rate_limiter?.ceilings?.per_second ?? 6}/s, {health?.provider_rate_limiter?.ceilings?.per_minute ?? 180}/m (429s: {health?.provider_rate_limiter?.total_429_count ?? 0})
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                <label className="flex items-center gap-1.5 text-slate-300 mr-2">
                  <input type="checkbox" checked={ingDryRun} onChange={(e) => setIngDryRun(e.target.checked)} />
                  Dry-Run
                </label>
                <button onClick={() => handleTriggerIngestion('MEMBERSHIP_REFRESH')} className="px-2.5 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200">
                  Refresh 10 Indices
                </button>
                <button onClick={() => handleTriggerIngestion('DAILY_INCREMENTAL')} className="px-2.5 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-bold">
                  Run Daily Incremental
                </button>
                <button onClick={() => handleTriggerIngestion('INITIAL_BACKFILL')} className="px-2.5 py-1.5 rounded bg-indigo-600 hover:bg-indigo-500 text-white font-bold">
                  Run 250-Session Backfill
                </button>
              </div>
            </div>

            {/* 10 Configured Indices Snapshot Table */}
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <h3 className="font-bold uppercase text-slate-300">
                  Canonical 10-Index Universe Registry ({universe?.deduplicated_unique_count ?? 0} Unique Constituents from {universe?.raw_membership_rows ?? 0} Raw Memberships)
                </h3>
                <span className="font-mono text-slate-400">
                  Multi-Index Overlap: {universe?.multi_index_overlap_count ?? 0} · Non-Equity Excluded (RR REITs):{' '}
                  <strong className="text-sky-300">{universe?.unsupported_asset_class_count ?? 0}</strong> · Unresolved Mappings:{' '}
                  <strong className={(universe?.unresolved_count ?? 0) === 0 ? 'text-emerald-400' : 'text-rose-400'}>
                    {universe?.unresolved_count ?? 0}
                  </strong>
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs font-mono">
                  <thead>
                    <tr className="text-[11px] text-slate-400 border-b border-slate-800 text-left">
                      <th className="py-1.5 px-2">Index Code</th>
                      <th className="py-1.5 px-2">Kind</th>
                      <th className="py-1.5 px-2">Provider Key</th>
                      <th className="py-1.5 px-2 text-right">Constituents</th>
                      <th className="py-1.5 px-2">Checksum</th>
                      <th className="py-1.5 px-2">Observed (UTC)</th>
                      <th className="py-1.5 px-2">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(universe?.indices || []).map((idx) => (
                      <tr key={idx.index_code}>
                        <td className="py-1.5 px-2 font-bold text-white">{idx.display_name} <span className="text-slate-500">({idx.index_code})</span></td>
                        <td className="py-1.5 px-2 text-slate-400">{idx.index_kind}</td>
                        <td className="py-1.5 px-2 text-sky-300">{idx.provider_instrument_key || 'UNRESOLVED'}</td>
                        <td className="py-1.5 px-2 text-right font-bold">
                          {idx.constituent_count}
                          {idx.index_code === 'NIFTY_SMALLCAP_250' && idx.constituent_count === 251 && (
                            <span
                              className="ml-1.5 text-[9px] font-normal px-1 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30"
                              title="Official ind_niftysmallcap250list.csv publishes 251 rows (includes 2 RR REITs + 3 BE series stocks). Exact CSV SHA-256 verified."
                            >
                              CSV verified (251)
                            </span>
                          )}
                        </td>
                        <td className="py-1.5 px-2 text-slate-400">{idx.checksum || '—'}</td>
                        <td className="py-1.5 px-2 text-slate-400">{idx.observed_at ? idx.observed_at.slice(0, 19).replace('T', ' ') : '—'}</td>
                        <td className="py-1.5 px-2">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded ${idx.status === 'IMPORTED' ? 'bg-emerald-500/20 text-emerald-300' : 'bg-amber-500/20 text-amber-300'}`}>
                            {idx.status}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Ingestion Runs & Data Quality Events */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                <h3 className="text-xs font-bold uppercase text-slate-300">Recent Ingestion Runs</h3>
                <div className="space-y-1.5 max-h-64 overflow-y-auto font-mono text-[11px]">
                  {ingRuns.map((r) => (
                    <div key={r.run_id} className="p-2 rounded bg-[#070b12] border border-slate-800 flex items-center justify-between">
                      <div>
                        <div className="text-white font-bold">{r.run_type} ({r.target_trade_date})</div>
                        <div className="text-[10px] text-slate-400">Done {r.completed_count}/{r.expected_count} · Failed {r.failed_count} · {r.error_summary || 'OK'}</div>
                      </div>
                      <span className={`text-[10px] px-1.5 py-0.5 rounded ${r.status === 'COMPLETED' ? 'bg-emerald-500/20 text-emerald-300' : r.status === 'PARTIAL' ? 'bg-amber-500/20 text-amber-300' : 'bg-sky-500/20 text-sky-300'}`}>
                        {r.status}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase text-amber-400">
                    Data Quality Events — Lifecycle Audit ({dqCounts.currentUnresolved} Active · {dqCounts.quarantined} Quarantined · {dqCounts.historical} Historical)
                  </h3>
                  <span className="text-[10px] font-mono text-emerald-300">
                    Active ERROR/CRITICAL: {dqEvents.filter((e) => ['ACTIVE', 'BLOCKING'].includes((e.lifecycle_status || 'ACTIVE').toUpperCase()) && ['ERROR', 'CRITICAL'].includes((e.severity || '').toUpperCase())).length}
                  </span>
                </div>

                {/* Lifecycle Filter Tabs (Separates Current Issues vs Quarantined Provenance vs Resolved/Superseded History) */}
                <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                  {([
                    { key: 'current', label: `Current Unresolved (${dqCounts.currentUnresolved})` },
                    { key: 'quarantined', label: `Quarantined (${dqCounts.quarantined})` },
                    { key: 'historical', label: `Historical Resolved/Superseded (${dqCounts.historical})` },
                    { key: 'all', label: `All Audit (${dqCounts.total})` },
                  ] as const).map((t) => (
                    <button
                      key={t.key}
                      type="button"
                      onClick={() => setDqLifecycleTab(t.key)}
                      className={`px-2 py-0.5 rounded border transition-colors ${dqLifecycleTab === t.key
                        ? 'bg-sky-500/20 text-sky-200 border-sky-500/50 font-bold'
                        : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
                        }`}
                    >
                      <span>{t.label}</span>
                    </button>
                  ))}
                </div>

                <div className="space-y-1.5 max-h-72 overflow-y-auto font-mono text-[11px]">
                  {filteredDqEvents.length === 0 ? (
                    <div className="text-slate-400 p-3 flex items-center gap-1.5">
                      <CheckCircle2 size={13} aria-hidden="true" focusable="false" className="text-emerald-400" />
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
                        <div key={ev.id} className="p-2.5 rounded bg-[#070b12] border border-slate-800 space-y-1">
                          <div className="flex flex-wrap items-center justify-between gap-1.5 text-[10px]">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className={`px-1.5 py-0.5 rounded border font-bold ${lcls}`}>{lstat}</span>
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
                              <strong>Resolution / Audit Note:</strong> {ev.resolution_note}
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
        {/* SUB-VIEW 6: BACKTEST & CALIBRATION LAB                            */}
        {/* ================================================================= */}
        {subView === 'backtest' && (
          <div className="space-y-4">
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-end justify-between gap-3">
              <div className="flex flex-wrap items-end gap-3 text-xs font-mono">
                <div>
                  <label className="text-[10px] text-slate-400 block">START DATE</label>
                  <input type="date" value={btStart} onChange={(e) => setBtStart(e.target.value)} className="mt-0.5 bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400 block">END DATE</label>
                  <input type="date" value={btEnd} onChange={(e) => setBtEnd(e.target.value)} className="mt-0.5 bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400 block">EXIT TARGET POLICY</label>
                  <select value={btTargetMode} onChange={(e) => setBtTargetMode(e.target.value as 'target_1' | 'target_2')} className="mt-0.5 bg-[#070b12] border border-slate-700 rounded px-2 py-1">
                    <option value="target_1">Target 1 (1.5R)</option>
                    <option value="target_2">Target 2 (2.0R)</option>
                  </select>
                </div>
                <button
                  type="button"
                  onClick={handleRunBacktest}
                  disabled={btRunning}
                  className="px-4 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-bold flex items-center gap-1.5"
                >
                  <Play size={13} aria-hidden="true" focusable="false" />
                  <span>{btRunning ? 'Running Parity Backtest...' : 'Run Historical Parity Backtest'}</span>
                </button>
              </div>
              <div className="text-[10px] font-mono text-amber-300 bg-amber-500/10 border border-amber-500/30 px-2.5 py-1 rounded">
                Experimental Modules: Gap-Fill [OFF] · Mean-Reversion [OFF] (Addendum 2.2)
              </div>
            </div>

            {btReport && (
              <div className="space-y-4">
                <div className="p-2.5 rounded bg-amber-500/10 border border-amber-500/30 text-xs text-amber-200">
                  {btReport.sample_size_warning}
                </div>
                <div className="grid grid-cols-2 md:grid-cols-6 gap-3 font-mono text-xs">
                  <div className="p-3 rounded bg-[#0b111e] border border-slate-800"><span className="text-[10px] text-slate-400 block">NET P&amp;L (AFTER COSTS)</span><strong className={btReport.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{fmtInr(btReport.net_pnl)} ({btReport.total_return_pct}%)</strong></div>
                  <div className="p-3 rounded bg-[#0b111e] border border-slate-800"><span className="text-[10px] text-slate-400 block">GROSS P&amp;L / COSTS</span><strong>{fmtInr(btReport.gross_pnl)} / {fmtInr(btReport.total_costs)}</strong></div>
                  <div className="p-3 rounded bg-[#0b111e] border border-slate-800"><span className="text-[10px] text-slate-400 block">TRADES / WIN RATE</span><strong>{btReport.total_trades} ({btReport.win_rate_pct}%)</strong></div>
                  <div className="p-3 rounded bg-[#0b111e] border border-slate-800"><span className="text-[10px] text-slate-400 block">EXPECTANCY / PF</span><strong>{btReport.expectancy_r}R · PF {btReport.profit_factor}</strong></div>
                  <div className="p-3 rounded bg-[#0b111e] border border-slate-800"><span className="text-[10px] text-slate-400 block">MAX DRAWDOWN</span><strong className="text-rose-400">-{btReport.max_drawdown_pct}% ({fmtInr(btReport.max_drawdown_inr, 0)})</strong></div>
                  <div className="p-3 rounded bg-[#0b111e] border border-slate-800"><span className="text-[10px] text-slate-400 block">MAE / MFE (AVG R)</span><strong>{btReport.avg_mae_r}R / +{btReport.avg_mfe_r}R</strong></div>
                </div>

                {/* Walk-Forward Split */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 font-mono text-xs">
                  <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-sky-400 uppercase font-bold mb-1">Walk-Forward In-Sample (&lt; {btReport.walk_forward_split.split_date})</div>
                    <div>Trades: {btReport.walk_forward_split.in_sample.trades} · Win Rate: {btReport.walk_forward_split.in_sample.win_rate_pct}% · Expectancy: {btReport.walk_forward_split.in_sample.expectancy_r}R · Net P&amp;L: {fmtInr(btReport.walk_forward_split.in_sample.net_pnl)}</div>
                  </div>
                  <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[10px] text-emerald-400 uppercase font-bold mb-1">Walk-Forward Out-of-Sample (≥ {btReport.walk_forward_split.split_date})</div>
                    <div>Trades: {btReport.walk_forward_split.out_of_sample.trades} · Win Rate: {btReport.walk_forward_split.out_of_sample.win_rate_pct}% · Expectancy: {btReport.walk_forward_split.out_of_sample.expectancy_r}R · Net P&amp;L: {fmtInr(btReport.walk_forward_split.out_of_sample.net_pnl)}</div>
                  </div>
                </div>
              </div>
            )}

            {savedBacktests.length > 0 && (
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800">
                <h3 className="text-xs font-bold uppercase text-slate-300 mb-2">
                  Saved Backtest Runs ({savedBacktests.length}) — Click Any Run to Inspect Full Metrics &amp; Limitations
                </h3>
                <div className="space-y-1.5 font-mono text-[11px]">
                  {savedBacktests.map((b) => (
                    <button
                      key={b.backtest_id}
                      onClick={async () => {
                        try {
                          const det = await getNseSwingBacktestDetail(b.backtest_id);
                          setBtReport(det);
                        } catch (err: any) {
                          setBanner({ type: 'error', text: err?.message || 'Failed loading saved backtest detail.' });
                        }
                      }}
                      className="w-full text-left p-2.5 rounded bg-[#070b12] hover:bg-slate-800/60 border border-slate-800 flex flex-wrap items-center justify-between gap-2 transition-colors"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="px-1.5 py-0.5 rounded text-[10px] bg-sky-500/20 text-sky-300 border border-sky-500/40 font-bold">
                          {b.target_model_version || 'V1'}
                        </span>
                        <span className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-300 border border-slate-700">
                          {b.execution_granularity || 'DAILY_PROXY'}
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
              </div>
            )}
          </div>
        )}

        {subView === 'phase23' && <Phase23ScreeningView />}
        {subView === 'phase4_research' && <Phase4ResearchView />}
        {subView === 'phase5_paper' && <Phase5PaperTradingView />}
        {subView === 'phase6_hub' && <Phase6PlatformHubView />}
        {subView === 'my_workspace' && (
          <MySwingWorkspaceView
            scanRunId={scan?.run_id}
            onInspectStock={handleOpenDetail}
            onUrgentAlertCountChange={(cnt) => setWsUrgentCount(cnt)}
          />
        )}
      </div>

      {/* Stock Detail Insight Modal */}
      {selectedDetail && (
        <NseSwingStockDetailModal
          detail={selectedDetail}
          onClose={() => setSelectedDetail(null)}
          onEnterPaper={handleEnterPaper}
          onWorkspaceMutated={() => {
            listWorkspaceAlerts('ACTIVE').then((r) => setWsUrgentCount(r.urgent_active_count ?? 0)).catch(() => {});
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
