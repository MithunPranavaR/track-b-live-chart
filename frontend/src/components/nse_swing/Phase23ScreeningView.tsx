import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Download,
  Filter,
  Info,
  Layers,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  X,
} from 'lucide-react';
import {
  getLatestScreeningRun,
  getPhase2LatestStockFeatures,
  getScreeningExportCsvUrl,
  getScreeningExtensions,
  getScreeningRanked,
  getScreeningResultDetail,
  getScreeningResults,
} from '../../lib/phase23-api';
import type {
  Phase2StockFeaturesSnapshot,
  Phase3ExtensionsResponse,
  Phase3RunSummary,
  Phase3StockResult,
} from '../../types/phase23-screening';

type InnerTab = 'dashboard' | 'ranked' | 'ledger';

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

const OUTCOME_STATUSES = [
  'PROVISIONAL_CANDIDATE',
  'TRADE_CANDIDATE',
  'PRE_BREAKOUT_WATCHLIST',
  'WATCHLIST',
  'REJECTED',
  'BLOCKED',
  'DATA_INCOMPLETE',
];

const fmtPct = (v: number | null | undefined, multiply100 = false) => {
  if (v == null || Number.isNaN(v)) return '—';
  const n = multiply100 ? v * 100 : v;
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
};

const fmtNum = (v: number | null | undefined, dec = 2) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(dec);

const outcomeBadgeClass = (st: string) => {
  const map: Record<string, string> = {
    TRADE_CANDIDATE: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    PROVISIONAL_CANDIDATE: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
    PRE_BREAKOUT_WATCHLIST: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40',
    WATCHLIST: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    REJECTED: 'bg-rose-500/15 text-rose-300 border-rose-500/35',
    BLOCKED: 'bg-red-600/25 text-red-300 border-red-500/50',
    DATA_INCOMPLETE: 'bg-slate-700/60 text-slate-300 border-slate-600',
  };
  return map[st] || 'bg-slate-800 text-slate-300 border-slate-700';
};

const gateBadgeClass = (status: string) => {
  if (status === 'PASS') return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30';
  if (status === 'WARN') return 'bg-amber-500/15 text-amber-300 border-amber-500/30';
  if (status === 'FAIL') return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
  return 'bg-slate-700/60 text-slate-300 border-slate-600';
};

export const Phase23ScreeningView: React.FC = () => {
  const [tab, setTab] = useState<InnerTab>('dashboard');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [run, setRun] = useState<Phase3RunSummary | null>(null);
  const [extensions, setExtensions] = useState<Phase3ExtensionsResponse | null>(null);

  // Ranked provisional candidates
  const [rankedRows, setRankedRows] = useState<Phase3StockResult[]>([]);
  const [rankedTotal, setRankedTotal] = useState(0);

  // All-stock ledger
  const [ledgerRows, setLedgerRows] = useState<Phase3StockResult[]>([]);
  const [ledgerTotal, setLedgerTotal] = useState(0);
  const [reasonFacets, setReasonFacets] = useState<Record<string, number>>({});
  const [ledgerOffset, setLedgerOffset] = useState(0);
  const ledgerLimit = 50;

  // Filters
  const [filterStatus, setFilterStatus] = useState('');
  const [filterIndex, setFilterIndex] = useState('');
  const [filterRsSign, setFilterRsSign] = useState('');
  const [filterReason, setFilterReason] = useState('');
  const [filterSearch, setFilterSearch] = useState('');

  // Stock Detail Modal (Section 19.4)
  const [detailLoading, setDetailLoading] = useState(false);
  const [selectedDetail, setSelectedDetail] = useState<Phase3StockResult | null>(null);
  const [selectedPhase2, setSelectedPhase2] = useState<Phase2StockFeaturesSnapshot | null>(null);

  const loadLatest = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [latestRun, extRes] = await Promise.all([
        getLatestScreeningRun().catch(() => null),
        getScreeningExtensions().catch(() => null),
      ]);
      setExtensions(extRes);
      setRun(latestRun);
      if (latestRun) {
        const [rk, lg] = await Promise.all([
          getScreeningRanked(latestRun.run_id, { limit: 100, offset: 0 }),
          getScreeningResults(latestRun.run_id, { limit: ledgerLimit, offset: 0 }),
        ]);
        setRankedRows(rk.items || []);
        setRankedTotal(rk.total || 0);
        setLedgerRows(lg.items || []);
        setLedgerTotal(lg.total || 0);
        setReasonFacets(lg.reason_facets || {});
        setLedgerOffset(0);
      }
    } catch (err: any) {
      setError(err?.message || 'Failed loading Phase 2–3 screening run.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadLatest();
  }, [loadLatest]);

  const loadLedgerPage = useCallback(
    async (offset = 0) => {
      if (!run) return;
      try {
        const res = await getScreeningResults(run.run_id, {
          status: filterStatus || undefined,
          index_code: filterIndex || undefined,
          rs_sign: filterRsSign || undefined,
          reason_code: filterReason || undefined,
          search: filterSearch || undefined,
          limit: ledgerLimit,
          offset,
        });
        setLedgerRows(res.items || []);
        setLedgerTotal(res.total || 0);
        setReasonFacets(res.reason_facets || {});
        setLedgerOffset(offset);
      } catch (err: any) {
        setError(err?.message || 'Failed loading screening ledger.');
      }
    },
    [run, filterStatus, filterIndex, filterRsSign, filterReason, filterSearch]
  );

  useEffect(() => {
    if (tab === 'ledger' && run) {
      loadLedgerPage(0);
    }
  }, [tab, run, loadLedgerPage]);

  const openStockDetail = async (symbolOrKey: string) => {
    if (!run) return;
    setDetailLoading(true);
    try {
      const [det, p2] = await Promise.all([
        getScreeningResultDetail(run.run_id, symbolOrKey),
        getPhase2LatestStockFeatures(symbolOrKey).catch(() => null),
      ]);
      setSelectedDetail(det);
      setSelectedPhase2(p2);
    } catch (err: any) {
      setError(err?.message || `Failed loading detail for ${symbolOrKey}`);
    } finally {
      setDetailLoading(false);
    }
  };

  const completenessOk =
    run != null &&
    run.status === 'COMPLETED' &&
    run.expected_security_count > 0 &&
    run.terminal_result_count === run.expected_security_count;

  return (
    <div className="space-y-4">
      {/* Header & Sub-Tabs */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-xs font-bold uppercase tracking-wider text-sky-300 flex items-center gap-2">
            <Layers size={14} />
            Phase 2–3 Market Intelligence, Hard-Gate Eligibility &amp; 100-Point Screening Engine
            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
              PROVISIONAL / 90 PRE-PHASE 4 · ZERO SCALING
            </span>
          </div>
          <div className="text-[11px] font-mono text-slate-400 mt-1">
            Reads persisted Phase 2 feature snapshots · Deterministic Decimal scoring · Full-universe scan ledger (never hides rejections)
          </div>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex rounded bg-[#070b12] border border-slate-800 p-0.5 text-[11px]">
            {(
              [
                { id: 'dashboard', label: 'Daily Dashboard' },
                { id: 'ranked', label: `Ranked Candidates (${rankedTotal})` },
                { id: 'ledger', label: `All-Stock Ledger (${ledgerTotal})` },
              ] as Array<{ id: InnerTab; label: string }>
            ).map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`px-2.5 py-1 rounded font-medium transition-colors ${
                  tab === t.id
                    ? 'bg-sky-500/20 text-sky-300 border border-sky-500/40'
                    : 'text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
          <button
            onClick={loadLatest}
            disabled={loading}
            className="px-2.5 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-mono flex items-center gap-1.5"
          >
            <RefreshCw size={12} aria-hidden="true" focusable="false" className={loading ? 'animate-spin' : ''} /> <span>Refresh</span>
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded bg-rose-500/10 border border-rose-500/40 text-rose-300 text-xs flex items-center justify-between">
          <span>{error}</span>
          <button onClick={() => setError(null)} className="font-bold">✕</button>
        </div>
      )}

      {!run && !loading && (
        <div className="p-6 rounded-lg bg-[#0b111e] border border-slate-800 text-center space-y-2">
          <Info size={20} className="mx-auto text-sky-400" />
          <div className="text-sm font-semibold text-slate-200">No Phase 2–3 Screening Runs Persisted Yet</div>
          <p className="text-xs text-slate-400 max-w-xl mx-auto">
            Run the Phase 2 Feature Engine and Phase 3 Screening Engine from the backend CLI after Phase 1 ingestion completes:
          </p>
          <div className="inline-block text-left font-mono text-[11px] bg-[#070b12] border border-slate-800 rounded px-3 py-2 text-sky-300">
            <div>python -m app.services.nse_swing.cli features</div>
            <div>python -m app.services.nse_swing.cli screen</div>
          </div>
        </div>
      )}

      {run && (
        <>
          {/* Completeness & Provenance Guard Banner (NEVER green unless strictly COMPLETED and terminal == expected!) */}
          <div
            className={`p-3 rounded-lg border flex flex-wrap items-center justify-between gap-2 text-xs ${
              completenessOk
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-200'
                : 'bg-amber-500/15 border-amber-500/50 text-amber-200'
            }`}
          >
            <div className="flex items-center gap-2">
              {completenessOk ? (
                <CheckCircle2 size={15} className="text-emerald-400 shrink-0" />
              ) : (
                <AlertTriangle size={15} className="text-amber-400 shrink-0" />
              )}
              <span className="font-mono font-bold">
                RUN {run.status} · Session {run.scan_session} · Evaluated {run.terminal_result_count} / {run.expected_security_count} unique constituents
              </span>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-900/70 border border-slate-700 text-slate-300">
                PROVENANCE: {run.data_mode}
              </span>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-900/70 border border-slate-700 text-slate-400">
                Model v{run.model_version} · Hash {run.config_hash.slice(0, 10)}
              </span>
            </div>
            <a
              href={getScreeningExportCsvUrl(run.run_id)}
              className="px-2.5 py-1 rounded bg-slate-900/80 hover:bg-slate-800 border border-slate-700 text-slate-200 text-[11px] font-mono flex items-center gap-1"
            >
              <Download size={12} aria-hidden="true" focusable="false" /> <span>Export Full CSV</span>
            </a>
          </div>

          {run.alerts && run.alerts.length > 0 && (
            <div className="p-2.5 rounded bg-rose-500/10 border border-rose-500/40 text-rose-300 text-xs space-y-1">
              {run.alerts.map((a, idx) => (
                <div key={idx} className="flex items-center gap-1.5">
                  <ShieldAlert size={13} /> <span>{a}</span>
                </div>
              ))}
            </div>
          )}

          {/* VIEW 1: DAILY SCAN DASHBOARD */}
          {tab === 'dashboard' && (
            <div className="space-y-4">
              {/* Top KPI Strip */}
              <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-2.5">
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-[10px] font-mono uppercase text-slate-400">Market Regime</div>
                  <div className="text-sm font-bold text-sky-300 mt-1">{run.market_score?.regime || 'UNKNOWN'}</div>
                  <div className="text-[11px] font-mono text-slate-400">
                    Score {fmtNum(run.market_score?.earned_points, 1)} / {fmtNum(run.market_score?.available_points, 0)} (max 10)
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-[10px] font-mono uppercase text-slate-400">Universe Breadth</div>
                  <div className="text-sm font-bold text-white mt-1">
                    {run.market_score?.breadth?.pct_above_rising_ema20 != null
                      ? `${(run.market_score.breadth.pct_above_rising_ema20 * 100).toFixed(1)}%`
                      : '—'}
                  </div>
                  <div className="text-[11px] font-mono text-slate-400">
                    &gt; Rising 20 EMA · Cov {fmtNum(run.market_score?.breadth?.coverage_pct, 1)}%
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-sky-500/30">
                  <div className="text-[10px] font-mono uppercase text-sky-300">Provisional / Trade</div>
                  <div className="text-lg font-bold text-sky-300 mt-0.5">{run.candidate_count}</div>
                  <div className="text-[10px] font-mono text-slate-400">Phase 4 pending for provisional</div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-indigo-500/30">
                  <div className="text-[10px] font-mono uppercase text-indigo-300">Pre-Breakout</div>
                  <div className="text-lg font-bold text-indigo-300 mt-0.5">{run.pre_breakout_count}</div>
                  <div className="text-[10px] font-mono text-slate-400">0–2% below level</div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-amber-500/30">
                  <div className="text-[10px] font-mono uppercase text-amber-300">Watchlist</div>
                  <div className="text-lg font-bold text-amber-300 mt-0.5">{run.watchlist_count}</div>
                  <div className="text-[10px] font-mono text-slate-400">Eligible, needs confirmation</div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-rose-500/30">
                  <div className="text-[10px] font-mono uppercase text-rose-300">Rejected / Blocked</div>
                  <div className="text-lg font-bold text-rose-300 mt-0.5">
                    {run.rejected_count} / {run.blocked_count}
                  </div>
                  <div className="text-[10px] font-mono text-slate-400">Explicit reasons logged</div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-700">
                  <div className="text-[10px] font-mono uppercase text-slate-400">Data Incomplete</div>
                  <div className="text-lg font-bold text-slate-300 mt-0.5">{run.data_incomplete_count}</div>
                  <div className="text-[10px] font-mono text-slate-400">Never defaulted to zero</div>
                </div>
              </div>

              {/* Benchmarks & 10-Index Coverage */}
              <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                {/* Sector & Synthetic Peer Benchmarks */}
                <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-xs font-bold uppercase text-slate-200 mb-2 flex items-center justify-between">
                    <span>Sector Indices &amp; Synthetic In-Universe Peer Baskets ({run.benchmarks?.length || 0})</span>
                    <span className="text-[10px] font-mono text-slate-400">Sorted by 5D RS vs Nifty 50</span>
                  </div>
                  <div className="overflow-x-auto max-h-72 overflow-y-auto">
                    <table className="w-full text-left text-[11px] font-mono">
                      <thead className="text-slate-400 border-b border-slate-800 sticky top-0 bg-[#0b111e]">
                        <tr>
                          <th className="py-1.5 pr-2">Benchmark</th>
                          <th className="py-1.5 pr-2">Type</th>
                          <th className="py-1.5 pr-2 text-right">5D Ret</th>
                          <th className="py-1.5 pr-2 text-right">5D RS vs Nifty</th>
                          <th className="py-1.5 text-right">&gt;20 EMA Breadth</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {(run.benchmarks || []).map((b) => (
                          <tr key={b.benchmark_code} className="hover:bg-slate-800/30">
                            <td className="py-1.5 pr-2 text-slate-200">{b.display_name}</td>
                            <td className="py-1.5 pr-2">
                              <span
                                className={`px-1.5 py-0.5 rounded text-[9px] border ${
                                  b.benchmark_type === 'SECTOR_INDEX'
                                    ? 'bg-sky-500/15 text-sky-300 border-sky-500/30'
                                    : 'bg-purple-500/15 text-purple-300 border-purple-500/30'
                                }`}
                              >
                                {b.benchmark_type === 'SECTOR_INDEX' ? 'OFFICIAL SECTOR' : 'PEER BASKET'}
                              </span>
                            </td>
                            <td className="py-1.5 pr-2 text-right">{fmtPct(b.return_5d, true)}</td>
                            <td
                              className={`py-1.5 pr-2 text-right font-bold ${
                                (b.rs_vs_nifty_5d ?? 0) > 0 ? 'text-emerald-400' : 'text-rose-400'
                              }`}
                            >
                              {fmtPct(b.rs_vs_nifty_5d, true)}
                            </td>
                            <td className="py-1.5 text-right text-slate-300">
                              {b.pct_peers_above_rising_ema20 != null
                                ? `${(b.pct_peers_above_rising_ema20 * 100).toFixed(0)}%`
                                : '—'}
                            </td>
                          </tr>
                        ))}
                        {(!run.benchmarks || run.benchmarks.length === 0) && (
                          <tr>
                            <td colSpan={5} className="py-4 text-center text-slate-500">
                              No sector or peer basket benchmarks persisted in this run.
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* 10-Index Coverage Table */}
                <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-xs font-bold uppercase text-slate-200 mb-1">
                    10-Index Constituent Coverage
                  </div>
                  <div className="text-[10px] font-mono text-slate-400 mb-2">
                    Note: Overlapping constituents appear in each member index row but are scored once in the deduplicated union ({run.expected_security_count}).
                  </div>
                  <div className="overflow-x-auto max-h-72 overflow-y-auto">
                    <table className="w-full text-left text-[11px] font-mono">
                      <thead className="text-slate-400 border-b border-slate-800 sticky top-0 bg-[#0b111e]">
                        <tr>
                          <th className="py-1.5 pr-2">Index</th>
                          <th className="py-1.5 pr-2 text-right">Term / Exp</th>
                          <th className="py-1.5 pr-2 text-right text-sky-300">Cand</th>
                          <th className="py-1.5 pr-2 text-right text-indigo-300">Pre-Bk</th>
                          <th className="py-1.5 pr-2 text-right text-amber-300">Watch</th>
                          <th className="py-1.5 pr-2 text-right text-rose-300">Rej/Blk</th>
                          <th className="py-1.5 text-right text-slate-400">Inc</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {(run.coverage_by_index || []).map((c) => (
                          <tr key={c.index_code} className="hover:bg-slate-800/30">
                            <td className="py-1.5 pr-2 text-slate-200">{c.index_code}</td>
                            <td className="py-1.5 pr-2 text-right">
                              {c.terminal_count}/{c.expected_count}
                            </td>
                            <td className="py-1.5 pr-2 text-right text-sky-300">
                              {c.provisional_candidates + c.trade_candidates}
                            </td>
                            <td className="py-1.5 pr-2 text-right text-indigo-300">{c.pre_breakout_watchlist}</td>
                            <td className="py-1.5 pr-2 text-right text-amber-300">{c.watchlist}</td>
                            <td className="py-1.5 pr-2 text-right text-rose-300">
                              {c.rejected}/{c.blocked}
                            </td>
                            <td className="py-1.5 text-right text-slate-400">{c.data_incomplete}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>

              {/* Experimental Strategy Extensions Registry (Strictly Disabled) */}
              {extensions && (
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
                  <div className="flex items-center gap-2 text-slate-300">
                    <Sparkles size={13} className="text-amber-400" />
                    <span className="font-bold">Strategy Extensions Registry:</span>
                    {extensions.extensions.map((ex) => (
                      <span
                        key={ex.plugin_id}
                        className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-400"
                        title={ex.requirements}
                      >
                        {ex.plugin_id}: {ex.family} (signals={String(ex.signal_generation_enabled)})
                      </span>
                    ))}
                  </div>
                  <span className="text-[10px] text-slate-500">
                    shared_core_breakout_score_accepts_experimental_signals = {String(extensions.shared_core_breakout_score_accepts_experimental_signals)}
                  </span>
                </div>
              )}
            </div>
          )}

          {/* VIEW 2: RANKED PROVISIONAL CANDIDATES TABLE */}
          {tab === 'ranked' && (
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-bold uppercase text-sky-300">
                    Ranked Candidates &amp; Comparable Cohorts ({rankedTotal})
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Pre-Phase 4 provisional scores are displayed strictly out of 90 (never scaled to /100). Separate cohorts are never merged into comparable top ranks.
                  </p>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-[11px] font-mono">
                  <thead className="text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2 pr-2">Rank</th>
                      <th className="py-2 pr-2">Symbol</th>
                      <th className="py-2 pr-2">Outcome</th>
                      <th className="py-2 pr-2">Score</th>
                      <th className="py-2 pr-2">Cohort / Comparability</th>
                      <th className="py-2 pr-2">Benchmark</th>
                      <th className="py-2 pr-2 text-right">5D RS Nifty</th>
                      <th className="py-2 pr-2">Breakout</th>
                      <th className="py-2 pr-2 text-right">Vol / Deliv</th>
                      <th className="py-2">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {rankedRows.map((row) => (
                      <tr key={row.result_id} className="hover:bg-slate-800/40">
                        <td className="py-2 pr-2 font-bold text-white">#{row.rank ?? '—'}</td>
                        <td className="py-2 pr-2">
                          <div className="font-bold text-sky-300">{row.security.symbol}</div>
                          <div className="text-[10px] text-slate-500 truncate max-w-[160px]">
                            {row.index_memberships.slice(0, 2).join(', ')}
                          </div>
                        </td>
                        <td className="py-2 pr-2">
                          <span className={`px-1.5 py-0.5 rounded text-[10px] border ${outcomeBadgeClass(row.outcome_status)}`}>
                            {row.outcome_status}
                          </span>
                        </td>
                        <td className="py-2 pr-2">
                          <div className="font-bold text-white">
                            {row.score.final_score_out_of_100 != null
                              ? `${row.score.final_score_out_of_100.toFixed(1)} / 100`
                              : row.score.provisional_display ||
                                `${row.score.fixed_weight_points_earned.toFixed(1)} / ${row.score.fixed_weight_points_available}`}
                          </div>
                          <div className="text-[9px] text-slate-400">
                            {row.score.score_status} {row.score.unknown_points > 0 ? `· Unk ${row.score.unknown_points}` : ''}
                          </div>
                        </td>
                        <td className="py-2 pr-2">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[9px] border ${
                              row.rank_comparability_status === 'COMPARABLE'
                                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                                : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                            }`}
                          >
                            {row.rank_comparability_status}
                          </span>
                          <div className="text-[9px] text-slate-500">{row.rank_cohort_id}</div>
                        </td>
                        <td className="py-2 pr-2">
                          <div className="text-slate-200">{row.benchmark.benchmark_code || 'NONE'}</div>
                          {row.benchmark.is_proxy && (
                            <span className="text-[9px] text-amber-300">PROXY (8/15 cap)</span>
                          )}
                        </td>
                        <td
                          className={`py-2 pr-2 text-right font-bold ${
                            (row.feature_summary?.rs_excess_nifty_5d ?? 0) > 0 ? 'text-emerald-400' : 'text-rose-400'
                          }`}
                        >
                          {fmtPct(row.feature_summary?.rs_excess_nifty_5d, true)}
                        </td>
                        <td className="py-2 pr-2 text-slate-300">{row.feature_summary?.breakout_state || '—'}</td>
                        <td className="py-2 pr-2 text-right text-slate-300">
                          {fmtNum(row.feature_summary?.volume_ratio_20d_mean, 2)}x /{' '}
                          {fmtNum(row.feature_summary?.delivery_ratio_20d, 2)}x
                        </td>
                        <td className="py-2">
                          <button
                            onClick={() => openStockDetail(row.security.symbol)}
                            className="px-2 py-1 rounded bg-sky-600/25 hover:bg-sky-600/40 text-sky-200 border border-sky-500/40 text-[10px]"
                          >
                            Inspect
                          </button>
                        </td>
                      </tr>
                    ))}
                    {rankedRows.length === 0 && (
                      <tr>
                        <td colSpan={10} className="py-8 text-center text-slate-500">
                          No stocks achieved a ranked candidate state in this run (engine correctly said NO).
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* VIEW 3: ALL-STOCK SCAN LEDGER */}
          {tab === 'ledger' && (
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-3">
              {/* Filter Bar */}
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <div className="relative flex-1 min-w-[180px]">
                  <Search size={13} className="absolute left-2.5 top-2 text-slate-500" />
                  <input
                    type="text"
                    value={filterSearch}
                    onChange={(e) => setFilterSearch(e.target.value)}
                    placeholder="Search symbol or company..."
                    className="w-full pl-8 pr-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs font-mono"
                  />
                </div>
                <select
                  value={filterStatus}
                  onChange={(e) => setFilterStatus(e.target.value)}
                  className="px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs font-mono"
                >
                  <option value="">All Outcomes</option>
                  {OUTCOME_STATUSES.map((st) => (
                    <option key={st} value={st}>{st}</option>
                  ))}
                </select>
                <select
                  value={filterIndex}
                  onChange={(e) => setFilterIndex(e.target.value)}
                  className="px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs font-mono"
                >
                  <option value="">All 10 Indices</option>
                  {TEN_INDICES.map((ix) => (
                    <option key={ix} value={ix}>{ix}</option>
                  ))}
                </select>
                <select
                  value={filterRsSign}
                  onChange={(e) => setFilterRsSign(e.target.value)}
                  className="px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs font-mono"
                >
                  <option value="">Any 5D RS</option>
                  <option value="positive">Positive RS (&gt; 0)</option>
                  <option value="negative">Negative RS (&le; 0)</option>
                </select>
                {(filterStatus || filterIndex || filterRsSign || filterReason || filterSearch) && (
                  <button
                    onClick={() => {
                      setFilterStatus('');
                      setFilterIndex('');
                      setFilterRsSign('');
                      setFilterReason('');
                      setFilterSearch('');
                    }}
                    className="px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] font-mono"
                  >
                    Clear Filters
                  </button>
                )}
              </div>

              {/* Reason-Code Facets */}
              {Object.keys(reasonFacets).length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
                  <span className="text-slate-400 flex items-center gap-1 mr-1">
                    <Filter size={11} /> Top Blocking Reasons:
                  </span>
                  {Object.entries(reasonFacets)
                    .slice(0, 12)
                    .map(([code, cnt]) => {
                      const active = filterReason === code;
                      return (
                        <button
                          key={code}
                          onClick={() => setFilterReason(active ? '' : code)}
                          className={`px-2 py-0.5 rounded border transition-colors ${
                            active
                              ? 'bg-rose-500/25 text-rose-200 border-rose-500/50'
                              : 'bg-[#070b12] text-slate-300 border-slate-800 hover:border-slate-600'
                          }`}
                        >
                          {code} ({cnt})
                        </button>
                      );
                    })}
                </div>
              )}

              {/* Ledger Table */}
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[11px] font-mono">
                  <thead className="text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2 pr-2">Symbol</th>
                      <th className="py-2 pr-2">Outcome</th>
                      <th className="py-2 pr-2">Score</th>
                      <th className="py-2 pr-2">Primary Reason Code</th>
                      <th className="py-2 pr-2">Plain-Language Explanation</th>
                      <th className="py-2 pr-2 text-right">5D RS</th>
                      <th className="py-2">Detail</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {ledgerRows.map((row) => (
                      <tr key={row.result_id} className="hover:bg-slate-800/40">
                        <td className="py-2 pr-2">
                          <div className="font-bold text-slate-100">{row.security.symbol}</div>
                          <div className="text-[9px] text-slate-500">
                            {row.rank != null ? `Rank #${row.rank}` : 'Unranked'} · {row.security.series}
                          </div>
                        </td>
                        <td className="py-2 pr-2">
                          <span className={`px-1.5 py-0.5 rounded text-[10px] border ${outcomeBadgeClass(row.outcome_status)}`}>
                            {row.outcome_status}
                          </span>
                        </td>
                        <td className="py-2 pr-2 whitespace-nowrap">
                          {row.score.final_score_out_of_100 != null
                            ? `${row.score.final_score_out_of_100.toFixed(1)}/100`
                            : row.score.provisional_display ||
                              `${row.score.fixed_weight_points_earned.toFixed(1)}/${row.score.fixed_weight_points_available}`}
                        </td>
                        <td className="py-2 pr-2 text-rose-300">{row.primary_reason_code || '—'}</td>
                        <td className="py-2 pr-2 text-slate-300 max-w-md truncate" title={row.decision_summary}>
                          {row.decision_summary}
                        </td>
                        <td
                          className={`py-2 pr-2 text-right ${
                            (row.feature_summary?.rs_excess_nifty_5d ?? 0) > 0 ? 'text-emerald-400' : 'text-rose-400'
                          }`}
                        >
                          {fmtPct(row.feature_summary?.rs_excess_nifty_5d, true)}
                        </td>
                        <td className="py-2">
                          <button
                            onClick={() => openStockDetail(row.security.symbol)}
                            className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-sky-300 text-[10px]"
                          >
                            Inspect
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Pagination */}
              <div className="flex items-center justify-between text-[11px] font-mono text-slate-400 pt-2 border-t border-slate-800">
                <span>
                  Showing {ledgerTotal === 0 ? 0 : ledgerOffset + 1}–{Math.min(ledgerOffset + ledgerLimit, ledgerTotal)} of {ledgerTotal}
                </span>
                <div className="flex gap-2">
                  <button
                    disabled={ledgerOffset === 0}
                    onClick={() => loadLedgerPage(Math.max(0, ledgerOffset - ledgerLimit))}
                    className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40 text-slate-200"
                  >
                    Prev
                  </button>
                  <button
                    disabled={ledgerOffset + ledgerLimit >= ledgerTotal}
                    onClick={() => loadLedgerPage(ledgerOffset + ledgerLimit)}
                    className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40 text-slate-200"
                  >
                    Next
                  </button>
                </div>
              </div>
            </div>
          )}
        </>
      )}

      {/* VIEW 4: INDIVIDUAL STOCK SCREENING & PHASE 2 FEATURE DETAIL MODAL (Section 19.4) */}
      {(selectedDetail || detailLoading) && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div className="bg-[#0a101d] border border-slate-700 rounded-xl w-full max-w-5xl max-h-[90vh] flex flex-col overflow-hidden shadow-2xl">
            <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <BarChart3 size={16} className="text-sky-400" />
                <div>
                  <div className="text-sm font-bold text-white flex items-center gap-2">
                    {selectedDetail?.security.symbol || 'Loading...'}
                    <span className="text-xs font-normal text-slate-400">
                      {selectedDetail?.security.company_name}
                    </span>
                    {selectedDetail && (
                      <span className={`px-2 py-0.5 rounded text-[10px] font-mono border ${outcomeBadgeClass(selectedDetail.outcome_status)}`}>
                        {selectedDetail.outcome_status}
                      </span>
                    )}
                  </div>
                  {selectedDetail && (
                    <div className="text-[10px] font-mono text-slate-400">
                      Indices: {selectedDetail.index_memberships.join(', ')} · Series: {selectedDetail.security.series} · Session: {selectedDetail.scan_session}
                    </div>
                  )}
                </div>
              </div>
              <button
                onClick={() => {
                  setSelectedDetail(null);
                  setSelectedPhase2(null);
                }}
                className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white"
              >
                <X size={16} />
              </button>
            </div>

            <div className="p-4 overflow-y-auto space-y-4 text-xs">
              {detailLoading && !selectedDetail && (
                <div className="py-12 text-center text-slate-400 font-mono">Loading audit detail &amp; Phase 2 features...</div>
              )}

              {selectedDetail && (
                <>
                  {/* Plain-language decision summary */}
                  <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800">
                    <div className="text-[10px] font-mono uppercase text-slate-400 mb-1">Deterministic Decision Explanation</div>
                    <div className="text-slate-100 leading-relaxed">{selectedDetail.decision_summary}</div>
                    <div className="mt-2 flex flex-wrap gap-3 text-[11px] font-mono text-slate-400">
                      <span>
                        Score:{' '}
                        <strong className="text-sky-300">
                          {selectedDetail.score.final_score_out_of_100 != null
                            ? `${selectedDetail.score.final_score_out_of_100.toFixed(1)} / 100`
                            : selectedDetail.score.provisional_display ||
                              `${selectedDetail.score.fixed_weight_points_earned.toFixed(1)} / ${selectedDetail.score.fixed_weight_points_available}`}
                        </strong>{' '}
                        ({selectedDetail.score.score_status})
                      </span>
                      <span>Unknown Points: {selectedDetail.score.unknown_points}</span>
                      <span>
                        Rank: {selectedDetail.rank != null ? `#${selectedDetail.rank}` : 'Unranked'} ({selectedDetail.rank_comparability_status})
                      </span>
                      <span>
                        Benchmark: {selectedDetail.benchmark.benchmark_code || 'NONE'} ({selectedDetail.benchmark.benchmark_type}
                        {selectedDetail.benchmark.is_proxy ? ' · PROXY 8/15 CAP' : ''})
                      </span>
                    </div>
                  </div>

                  {/* 7-Category Score Breakdown */}
                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[11px] font-bold uppercase text-slate-200 mb-2">
                      7-Category 100-Point Score Breakdown (Decimal Arithmetic · No /100 Scaling of Provisional Scores)
                    </div>
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2 font-mono text-[11px]">
                      {Object.entries(selectedDetail.score.category_breakdown || {}).map(([cat, info]) => (
                        <div key={cat} className="p-2 rounded bg-[#070b12] border border-slate-800/80">
                          <div className="text-[10px] text-slate-400 truncate">{cat}</div>
                          <div className="text-sm font-bold text-white mt-0.5">
                            {info.earned.toFixed(1)} / {info.available.toFixed(0)}
                            <span className="text-[10px] text-slate-500"> (max {info.max})</span>
                          </div>
                          {info.unknown > 0 && (
                            <div className="text-[9px] text-amber-300">
                              Unknown: {info.unknown} {cat === 'CATALYST_POSITIONING' ? '(Pending Phase 4)' : ''}
                            </div>
                          )}
                          {info.proxy_capped && (
                            <div className="text-[9px] text-amber-400">Parent-Index Proxy Cap (8/15)</div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Hard Eligibility Gates & Setup Filters */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                      <div className="text-[11px] font-bold uppercase text-slate-200 mb-2">
                        Hard Eligibility Gates (ELIG-001 .. ELIG-012)
                      </div>
                      <div className="space-y-1 font-mono text-[10px]">
                        {Object.entries(selectedDetail.hard_gates || {}).map(([gid, g]: [string, any]) => (
                          <div key={gid} className="flex items-center justify-between p-1.5 rounded bg-[#070b12]">
                            <span className="text-slate-300">{gid} · {g?.name || ''}</span>
                            <span className={`px-1.5 py-0.5 rounded border ${gateBadgeClass(g?.status || 'UNKNOWN')}`}>
                              {g?.status || 'UNKNOWN'}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>

                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                      <div className="text-[11px] font-bold uppercase text-slate-200 mb-2">
                        Bullish Setup Filters (SETUP-001 .. SETUP-012)
                      </div>
                      <div className="space-y-1 font-mono text-[10px]">
                        {Object.entries(selectedDetail.setup_filters || {}).map(([sid, f]: [string, any]) => (
                          <div key={sid} className="flex items-center justify-between p-1.5 rounded bg-[#070b12]">
                            <span className="text-slate-300">{sid} · {f?.name || ''}</span>
                            <span className={`px-1.5 py-0.5 rounded border ${gateBadgeClass(f?.status || 'UNKNOWN')}`}>
                              {f?.status || 'UNKNOWN'}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>

                  {/* All Structured Reasons */}
                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                    <div className="text-[11px] font-bold uppercase text-slate-200 mb-2">
                      Structured Reasons ({selectedDetail.all_reasons.length})
                    </div>
                    <div className="space-y-1.5 font-mono text-[11px]">
                      {selectedDetail.all_reasons.map((rr, idx) => (
                        <div
                          key={`${rr.reason_code}-${idx}`}
                          className={`p-2 rounded border ${
                            rr.is_primary
                              ? 'bg-rose-500/10 border-rose-500/40'
                              : rr.blocking
                              ? 'bg-rose-500/5 border-rose-500/25'
                              : 'bg-[#070b12] border-slate-800'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-bold text-slate-100">
                              {rr.is_primary ? '[PRIMARY] ' : ''}
                              {rr.reason_code} ({rr.severity})
                            </span>
                            <span className="text-[10px] text-slate-400">
                              {rr.source_feature} · obs={JSON.stringify(rr.observed_value)}
                            </span>
                          </div>
                          <div className="text-slate-300 mt-0.5">{rr.message}</div>
                          {rr.reconsider_when && (
                            <div className="text-[10px] text-sky-300 mt-0.5">Reconsider when: {rr.reconsider_when}</div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Preliminary Structural Risk Geometry & Phase 2 Reference Levels */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 font-mono text-[11px]">
                      <div className="text-[11px] font-bold uppercase text-amber-300 mb-1">
                        Preliminary Structural Risk (NO ATR · NOT Final Phase 5 Trade Plan)
                      </div>
                      <pre className="text-[10px] text-slate-300 bg-[#070b12] p-2 rounded overflow-x-auto">
                        {JSON.stringify(selectedDetail.preliminary_risk, null, 2)}
                      </pre>
                    </div>

                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 font-mono text-[11px]">
                      <div className="text-[11px] font-bold uppercase text-sky-300 mb-1">
                        Phase 2 Provenanced S/R Context Levels ({selectedPhase2?.reference_levels?.length ?? 0})
                      </div>
                      {selectedPhase2 && selectedPhase2.reference_levels.length > 0 ? (
                        <div className="space-y-1 max-h-40 overflow-y-auto text-[10px]">
                          {selectedPhase2.reference_levels.map((lv, idx) => (
                            <div key={idx} className="flex items-center justify-between p-1 rounded bg-[#070b12]">
                              <span className="text-slate-200">{lv.level_type} ({lv.role})</span>
                              <span className="text-sky-300">
                                ₹{fmtNum(lv.adjusted_price, 2)} ({fmtPct(lv.distance_pct, true)}) · known {lv.known_from_session}
                              </span>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <div className="text-slate-500 text-[10px]">No Phase 2 reference levels available for this snapshot.</div>
                      )}
                    </div>
                  </div>

                  {/* Audit Lineage */}
                  <div className="p-2.5 rounded bg-[#070b12] border border-slate-800 font-mono text-[10px] text-slate-400 flex flex-wrap gap-4">
                    <span>Feature Snapshot: {selectedDetail.lineage.feature_snapshot_id || '—'}</span>
                    <span>Bundle: {selectedDetail.lineage.phase1_snapshot_bundle_id || '—'}</span>
                    <span>Feature Set: v{selectedDetail.lineage.feature_set_version}</span>
                    <span>Model: v{selectedDetail.lineage.model_version}</span>
                    <span>Config Hash: {selectedDetail.lineage.config_hash}</span>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
