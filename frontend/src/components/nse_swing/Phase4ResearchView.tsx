import React, { useCallback, useEffect, useState } from 'react';
import {
  Building2,
  Calendar,
  Database,
  ExternalLink,
  FileSearch,
  Filter,
  Info,
  Newspaper,
  Search,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react';
import {
  getPhase4LatestRun,
  getPhase4ParticipantOi,
  getPhase4Reports,
  getPhase4Sources,
  getPhase4StockReport,
} from '../../lib/phase45-api';
import { getIntelClassificationAuditV32 } from '../../lib/nse-swing-api';
import type { IntelClassificationV32Audit } from '../../types/nse-swing';
import type {
  Phase4ParticipantOiResponse,
  Phase4ReportRow,
  Phase4RunCoverage,
  Phase4SourceItem,
  Phase4StockReportDetail,
} from '../../types/phase45-research-trading';

import type { NseSwingNotifyFn } from './NseSwingWorkspace';

type InnerTab = 'dashboard' | 'universe' | 'sources' | 'event_audit';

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

const CLEARANCE_STATES = [
  'CLEARED',
  'CLEARED_WITH_CAUTION',
  'REVIEW_REQUIRED',
  'BLOCKED_NEW_LONG',
  'DATA_INCOMPLETE',
];

const OUTCOME_STATUSES = [
  'TRADE_CANDIDATE',
  'PROVISIONAL_CANDIDATE',
  'PRE_BREAKOUT_WATCHLIST',
  'WATCHLIST',
  'REJECTED',
  'BLOCKED',
  'DATA_INCOMPLETE',
];

const fmtNum = (v: number | null | undefined, dec = 2) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(dec);

const fmtPct = (v: number | null | undefined, mult = false) => {
  if (v == null || Number.isNaN(v)) return '—';
  const n = mult ? v * 100 : v;
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
};

const clearanceBadge = (st: string) => {
  const m: Record<string, string> = {
    CLEARED: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    CLEARED_WITH_CAUTION: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    REVIEW_REQUIRED: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
    BLOCKED_NEW_LONG: 'bg-red-600/25 text-red-300 border-red-500/50',
    DATA_INCOMPLETE: 'bg-slate-700/60 text-slate-300 border-slate-600',
  };
  return m[st] || 'bg-slate-800 text-slate-300 border-slate-700';
};

const outcomeBadge = (st: string) => {
  const m: Record<string, string> = {
    TRADE_CANDIDATE: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    PROVISIONAL_CANDIDATE: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
    PRE_BREAKOUT_WATCHLIST: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40',
    WATCHLIST: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    REJECTED: 'bg-rose-500/15 text-rose-300 border-rose-500/35',
    BLOCKED: 'bg-red-600/25 text-red-300 border-red-500/50',
    DATA_INCOMPLETE: 'bg-slate-700/60 text-slate-300 border-slate-600',
  };
  return m[st] || 'bg-slate-800 text-slate-300 border-slate-700';
};

const sourceStatusBadge = (st: string) => {
  if (st === 'COMPLETE' || st === 'SUCCESS' || st === 'OK') return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40';
  if (st === 'PARTIAL') return 'bg-amber-500/15 text-amber-300 border-amber-500/40';
  if (st === 'NOT_CONFIGURED') return 'bg-slate-700/60 text-slate-300 border-slate-600';
  return 'bg-rose-500/15 text-rose-300 border-rose-500/40';
};

export const Phase4ResearchView: React.FC<{ headerControls?: React.ReactNode; refreshTick?: number; onNotify?: NseSwingNotifyFn }> = ({
  headerControls,
  refreshTick = 0,
  onNotify,
}) => {
  const [tab, setTab] = useState<InnerTab>('dashboard');
  const [, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [latestRun, setLatestRun] = useState<Phase4RunCoverage | null>(null);
  const [sources, setSources] = useState<Phase4SourceItem[]>([]);
  const [participantOi, setParticipantOi] = useState<Phase4ParticipantOiResponse | null>(null);
  const [sourceMatrixOpen, setSourceMatrixOpen] = useState(false);
  const [oiPage, setOiPage] = useState(1);
  const OI_PAGE_SIZE = 5;

  // Full universe research table
  const [rows, setRows] = useState<Phase4ReportRow[]>([]);
  const [totalRows, setTotalRows] = useState(0);
  const [offset, setOffset] = useState(0);
  const limit = 50;

  // Filters
  const [filterClearance, setFilterClearance] = useState('');
  const [filterOutcome, setFilterOutcome] = useState('');
  const [filterIndex, setFilterIndex] = useState('');
  const [filterFno, setFilterFno] = useState('');
  const [filterSearch, setFilterSearch] = useState('');

  // Per-stock 17-section report modal
  const [detailLoading, setDetailLoading] = useState(false);
  const [selectedReport, setSelectedReport] = useState<Phase4StockReportDetail | null>(null);

  // Track C — Event Quality v3.2 Audit & 57-Source Acquisition Plan
  const [auditV32, setAuditV32] = useState<IntelClassificationV32Audit | null>(null);
  const [auditBucketFilter, setAuditBucketFilter] = useState<string>('ALL');

  useEffect(() => {
    if (tab === 'event_audit' && !auditV32) {
      getIntelClassificationAuditV32().then(setAuditV32).catch(() => {});
    }
  }, [tab, auditV32]);

  const loadCore = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [srcRes, runRes, poiRes] = await Promise.all([
        getPhase4Sources().catch(() => null),
        getPhase4LatestRun().catch(() => null),
        getPhase4ParticipantOi().catch(() => null),
      ]);
      if (srcRes) setSources(srcRes.sources || []);
      setLatestRun(runRes);
      if (poiRes) {
        setParticipantOi(poiRes);
        setOiPage(1);
      }

      const repRes = await getPhase4Reports({ limit, offset: 0 }).catch(() => null);
      if (repRes) {
        setRows(repRes.items || []);
        setTotalRows(repRes.total || 0);
        setOffset(0);
      }
    } catch (err: any) {
      setError(err?.message || 'Failed to load Phase 4 Research Engine data.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadCore();
  }, [loadCore, refreshTick]);

  useEffect(() => {
    if (error && onNotify) {
      onNotify({ type: 'error', title: 'CATALYSTS & NEWS ERROR', message: error });
      setError(null);
    }
  }, [error, onNotify]);

  useEffect(() => {
    if (latestRun?.alerts && latestRun.alerts.length > 0 && onNotify) {
      onNotify({
        type: 'warning',
        title: `SOURCE COVERAGE ALERT (${latestRun.session_date})`,
        message: latestRun.alerts.join(' · '),
        dedupeKey: `p4_alerts_${latestRun.run_id}`,
        showToast: false,
      });
    }
  }, [latestRun, onNotify]);

  const queryReports = useCallback(
    async (newOffset = 0) => {
      setLoading(true);
      setError(null);
      try {
        const res = await getPhase4Reports({
          clearance_state: filterClearance || undefined,
          status: filterOutcome || undefined,
          index: filterIndex || undefined,
          fno_applicability: filterFno || undefined,
          search: filterSearch.trim() || undefined,
          limit,
          offset: newOffset,
        });
        setRows(res.items || []);
        setTotalRows(res.total || 0);
        setOffset(newOffset);
      } catch (err: any) {
        setError(err?.message || 'Failed to query Phase 4 stock research reports.');
      } finally {
        setLoading(false);
      }
    },
    [filterClearance, filterOutcome, filterIndex, filterFno, filterSearch]
  );

  const openStockReport = async (symbol: string) => {
    setDetailLoading(true);
    setError(null);
    try {
      const res = await getPhase4StockReport(symbol, latestRun?.session_date);
      setSelectedReport(res.report);
    } catch (err: any) {
      setError(err?.message || `Failed to load 17-section report for ${symbol}`);
    } finally {
      setDetailLoading(false);
    }
  };

  const cov = latestRun?.coverage;

  return (
    <div className="space-y-4">
      {/* Header & Integrity Strip */}
      <div className="nse-panel px-4 py-2.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <FileSearch size={15} className="text-sky-400" />
          <span className="text-sm font-semibold text-white">
            Catalysts, News &amp; F&amp;O Research
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 bg-[#070b12] p-0.5 rounded-lg border border-slate-800">
            {([
              { id: 'dashboard', label: 'Overview' },
              { id: 'universe', label: `Stock Reports (${totalRows})` },
              { id: 'sources', label: `Sources (${sources.length})` },
              { id: 'event_audit', label: 'Event Quality v3.2' },
            ] as Array<{ id: InnerTab; label: string }>).map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`px-3 py-1 rounded text-xs font-medium transition-colors ${
                  tab === t.id
                    ? 'bg-sky-500/20 text-sky-200 border border-sky-500/40'
                    : 'bg-transparent text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
          {headerControls}
        </div>
      </div>

      {/* ================================================================= */}
      {/* TAB 1: DAILY RESEARCH DASHBOARD                                   */}
      {/* ================================================================= */}
      {tab === 'dashboard' && (
        <div className="space-y-4">
          {/* KPI Strip */}
          <div className="grid grid-cols-2 md:grid-cols-6 gap-3 font-mono">
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400 uppercase">Universe Coverage</div>
              <div className="text-lg font-bold text-white mt-1">
                {cov ? `${cov.processed_securities} / ${cov.expected_securities}` : '—'}
              </div>
              <div className="text-[10px] text-slate-400">
                {cov ? `${cov.coverage_pct}% reconciled` : 'Awaiting run'}
              </div>
            </div>

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400 uppercase">Cleared for Review</div>
              <div className="text-lg font-bold text-emerald-400 mt-1">{cov?.cleared_count ?? 0}</div>
              <div className="text-[10px] text-sky-300">
                Phase 5 Eligible: {cov?.phase5_eligible_count ?? 0}
              </div>
            </div>

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400 uppercase">Blocked New Long</div>
              <div className="text-lg font-bold text-rose-400 mt-1">{cov?.blocked_count ?? 0}</div>
              <div className="text-[10px] text-orange-300">
                Review Required: {cov?.review_required_count ?? 0}
              </div>
            </div>

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400 uppercase">Data Incomplete</div>
              <div className="text-lg font-bold text-amber-300 mt-1">{cov?.data_incomplete_count ?? 0}</div>
              <div className="text-[10px] text-slate-400">Never falsely cleared</div>
            </div>

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400 uppercase">F&amp;O Applicability</div>
              <div className="text-sm font-bold text-white mt-1">
                {cov?.fno_eligible_count ?? 0} F&amp;O · {cov?.fno_na_count ?? 0} N/A
              </div>
              <div className="text-[10px] text-slate-400">Non-F&amp;O never penalized</div>
            </div>

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400 uppercase">Final /100 Resolved</div>
              <div className="text-lg font-bold text-sky-300 mt-1">{cov?.final_100_resolved_count ?? 0}</div>
              <div className="text-[10px] text-slate-400">
                Duration: {latestRun?.duration_seconds != null ? `${latestRun.duration_seconds.toFixed(2)}s` : '—'}
              </div>
            </div>
          </div>

          {/* Source Health Summary Accordion (Click header to toggle, no chevron/arrow icons) */}
          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <button
              type="button"
              onClick={() => setSourceMatrixOpen((v) => !v)}
              aria-expanded={sourceMatrixOpen}
              className="w-full px-3.5 py-3 bg-transparent hover:bg-slate-800/35 border-0 rounded-none flex flex-wrap items-center justify-between gap-2 text-left transition-colors"
            >
              <span className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
                <Database size={14} className="text-sky-400" /> Source Health &amp; Licensing Matrix (Honest Status)
              </span>
              <span className="text-[10px] font-mono text-slate-400">
                {sources.filter((s) => ['COMPLETE', 'SUCCESS', 'OK'].includes(s.latest_status)).length}/{sources.length} complete · {sourceMatrixOpen ? 'Click to hide' : 'Click to view'}
              </span>
            </button>
            {sourceMatrixOpen && (
              <div className="px-3.5 pb-3.5 pt-2 border-t border-slate-800/80 grid grid-cols-1 md:grid-cols-3 gap-2.5">
                {sources.map((src) => (
                  <div
                    key={src.source_code}
                    className="p-2.5 rounded-lg bg-[#070b12] border border-slate-800/80 space-y-1 font-mono"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] font-bold text-slate-200 truncate">{src.source_code}</span>
                      <span className={`text-[10px] px-1.5 py-0.5 rounded border ${sourceStatusBadge(src.latest_status)}`}>
                        {src.latest_status}
                      </span>
                    </div>
                    <div className="text-[10px] text-slate-400 font-sans truncate">{src.source_name}</div>
                    <div className="flex items-center justify-between text-[10px] text-slate-500">
                      <span>{src.source_tier}</span>
                      <span>{src.license_status}</span>
                    </div>
                    {src.required_for_clearance && (
                      <div className="text-[9px] text-amber-300/90">Required for clearance gate</div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Market-Wide Participant Derivatives Context (Strict MARKET_WIDE_ONLY disclaimer + Pagination) */}
          <div className="p-3.5 rounded-xl bg-[#0b111e] border border-slate-800 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
                <Building2 size={14} className="text-indigo-400" /> Market-Wide FII / DII / Pro / Client Derivatives Context
              </h3>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                MARKET_WIDE_ONLY · 0 INDIVIDUAL STOCK SCORE POINTS
              </span>
            </div>
            <p className="text-[11px] text-slate-400">
              {participantOi?.disclaimer ||
                'Market-wide participant derivatives statistics ONLY. Never attributed to any individual stock; adds 0 stock score points.'}
            </p>
            {participantOi && participantOi.entries.length > 0 ? (() => {
              const oiTotal = participantOi.entries.length;
              const oiTotalPages = Math.max(1, Math.ceil(oiTotal / OI_PAGE_SIZE));
              const safeOiPage = Math.min(oiPage, oiTotalPages);
              const oiSlice = participantOi.entries.slice((safeOiPage - 1) * OI_PAGE_SIZE, safeOiPage * OI_PAGE_SIZE);
              return (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs font-mono">
                      <thead>
                        <tr className="text-slate-400 border-b border-slate-800 text-left text-[11px]">
                          <th className="py-1.5 px-2">Participant</th>
                          <th className="py-1.5 px-2">Product Family</th>
                          <th className="py-1.5 px-2 text-right">Long</th>
                          <th className="py-1.5 px-2 text-right">Short</th>
                          <th className="py-1.5 px-2 text-right">Net Contracts</th>
                          <th className="py-1.5 px-2 text-right">DoD Net Change</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {oiSlice.map((e, i) => (
                          <tr key={`${e.participant_category}-${e.product_family}-${i}`} className="hover:bg-slate-800/30">
                            <td className="py-1.5 px-2 font-bold text-slate-200">{e.participant_category}</td>
                            <td className="py-1.5 px-2 text-slate-300">{e.product_family}</td>
                            <td className="py-1.5 px-2 text-right text-slate-300">{e.long_contracts.toLocaleString('en-IN')}</td>
                            <td className="py-1.5 px-2 text-right text-slate-300">{e.short_contracts.toLocaleString('en-IN')}</td>
                            <td className={`py-1.5 px-2 text-right font-bold ${e.net_contracts >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                              {e.net_contracts >= 0 ? '+' : ''}
                              {e.net_contracts.toLocaleString('en-IN')}
                            </td>
                            <td className="py-1.5 px-2 text-right text-slate-400">
                              {e.net_change_dod != null ? e.net_change_dod.toLocaleString('en-IN') : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="flex items-center justify-between pt-2 border-t border-slate-800/60 text-xs text-slate-400">
                    <span className="font-mono">
                      Page {safeOiPage} of {oiTotalPages} · {oiTotal} participant derivative rows
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={safeOiPage <= 1}
                        onClick={() => setOiPage((p) => Math.max(1, p - 1))}
                        className="nse-ghost-btn"
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        disabled={safeOiPage >= oiTotalPages}
                        onClick={() => setOiPage((p) => Math.min(oiTotalPages, p + 1))}
                        className="nse-ghost-btn"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                </>
              );
            })() : (
              <div className="p-4 text-center text-xs text-slate-500 bg-[#070b12] rounded border border-slate-800/60">
                No participant derivatives OI rows ingested for the latest session (`NOT_AVAILABLE`).
              </div>
            )}
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 2: FULL STOCK RESEARCH LIST (ALL UNIVERSE STOCKS)             */}
      {/* ================================================================= */}
      {tab === 'universe' && (
        <div className="space-y-3">
          {/* Filters */}
          <div className="p-3 rounded-xl bg-[#0b111e] border border-slate-800 flex flex-wrap items-center gap-2 text-xs">
            <Filter size={14} className="text-slate-400" />
            <div className="relative">
              <Search size={12} className="absolute left-2.5 top-2 text-slate-500" />
              <input
                value={filterSearch}
                onChange={(e) => setFilterSearch(e.target.value)}
                placeholder="Symbol or company..."
                className="pl-7 pr-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs w-44"
              />
            </div>
            <select
              value={filterClearance}
              onChange={(e) => setFilterClearance(e.target.value)}
              className="px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs"
            >
              <option value="">All Clearance States</option>
              {CLEARANCE_STATES.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
            <select
              value={filterOutcome}
              onChange={(e) => setFilterOutcome(e.target.value)}
              className="px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs"
            >
              <option value="">All Final Outcomes</option>
              {OUTCOME_STATUSES.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
            <select
              value={filterIndex}
              onChange={(e) => setFilterIndex(e.target.value)}
              className="px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs"
            >
              <option value="">All 10 Indices</option>
              {TEN_INDICES.map((idx) => (
                <option key={idx} value={idx}>{idx}</option>
              ))}
            </select>
            <select
              value={filterFno}
              onChange={(e) => setFilterFno(e.target.value)}
              className="px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs"
            >
              <option value="">All F&amp;O Applicability</option>
              <option value="APPLICABLE">F&amp;O Applicable</option>
              <option value="NOT_APPLICABLE">Non-F&amp;O (N/A)</option>
            </select>
            <button
              onClick={() => queryReports(0)}
              className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-semibold text-xs"
            >
              Apply Filters
            </button>
          </div>

          {/* All-Stock Table (Includes rejected, blocked, incomplete!) */}
          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="bg-[#080d17] text-slate-400 border-b border-slate-800 text-left text-[11px]">
                    <th className="py-2 px-3">Stock &amp; Indices</th>
                    <th className="py-2 px-2">Final Outcome</th>
                    <th className="py-2 px-2">Clearance</th>
                    <th className="py-2 px-2 text-right">/90 Prov</th>
                    <th className="py-2 px-2 text-right">/10 Cat</th>
                    <th className="py-2 px-2 text-right">/100 Final</th>
                    <th className="py-2 px-2">F&amp;O / Ban</th>
                    <th className="py-2 px-2">Next Event</th>
                    <th className="py-2 px-2 text-right">Src Cov</th>
                    <th className="py-2 px-2">Handoff / Primary Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {rows.length === 0 ? (
                    <tr>
                      <td colSpan={10} className="py-8 text-center text-slate-500 font-sans">
                        No Phase 4 stock research reports match the current filters.
                      </td>
                    </tr>
                  ) : (
                    rows.map((r) => (
                      <tr
                        key={r.report_id}
                        onClick={() => openStockReport(r.symbol)}
                        className="hover:bg-slate-800/40 cursor-pointer transition-colors"
                      >
                        <td className="py-2 px-3">
                          <div className="font-bold text-white">{r.symbol}</div>
                          <div className="text-[10px] text-slate-400 font-sans truncate max-w-[180px]">
                            {r.company_name}
                          </div>
                          <div className="text-[9px] text-slate-500 truncate max-w-[180px]">
                            {r.index_memberships.join(', ')}
                          </div>
                        </td>
                        <td className="py-2 px-2">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border ${outcomeBadge(r.final_outcome_status)}`}>
                            {r.final_outcome_status}
                          </span>
                        </td>
                        <td className="py-2 px-2">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border ${clearanceBadge(r.clearance_state)}`}>
                            {r.clearance_state}
                          </span>
                        </td>
                        <td className="py-2 px-2 text-right text-slate-300">{fmtNum(r.provisional_score_90)}</td>
                        <td className="py-2 px-2 text-right text-sky-300">
                          {fmtNum(r.catalyst_points_earned)}/{fmtNum(r.catalyst_points_available, 0)}
                        </td>
                        <td className="py-2 px-2 text-right font-bold text-white">
                          {fmtNum(r.final_score_100)}
                          {r.weight_profile_id.includes('NA') && (
                            <div className="text-[9px] text-indigo-300 font-normal">Non-F&amp;O Redist</div>
                          )}
                        </td>
                        <td className="py-2 px-2">
                          <div className="text-[10px] text-slate-300">
                            {r.fno_applicability === 'NOT_APPLICABLE' ? 'N/A (Cash)' : r.fno_quadrant || 'APPLICABLE'}
                          </div>
                          {r.in_fno_ban && (
                            <span className="text-[9px] px-1 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40">
                              F&amp;O BAN (DERIV ONLY)
                            </span>
                          )}
                        </td>
                        <td className="py-2 px-2 text-[10px] text-slate-300">
                          {r.next_event_date ? `${r.next_event_date} (${r.next_event_type})` : 'None in window'}
                        </td>
                        <td className="py-2 px-2 text-right text-slate-300">{r.source_coverage_pct.toFixed(0)}%</td>
                        <td className="py-2 px-2">
                          <div className="text-[10px] text-sky-300">{r.phase5_handoff_action}</div>
                          {r.primary_reason_code && (
                            <div className="text-[9px] text-slate-400 truncate max-w-[190px]">
                              {r.primary_reason_code}
                            </div>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            {/* Pagination */}
            {totalRows > limit && (
              <div className="px-3 py-2 bg-[#080d17] border-t border-slate-800 flex items-center justify-between text-xs font-mono text-slate-400">
                <span>
                  Showing {offset + 1}–{Math.min(offset + limit, totalRows)} of {totalRows}
                </span>
                <div className="flex gap-2">
                  <button
                    disabled={offset === 0}
                    onClick={() => queryReports(Math.max(0, offset - limit))}
                    className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40 text-slate-200"
                  >
                    Prev
                  </button>
                  <button
                    disabled={offset + limit >= totalRows}
                    onClick={() => queryReports(offset + limit)}
                    className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40 text-slate-200"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 3: SOURCE REGISTRY & LICENSING MATRIX                         */}
      {/* ================================================================= */}
      {tab === 'sources' && (
        <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono">
              <thead>
                <tr className="bg-[#080d17] text-slate-400 border-b border-slate-800 text-left text-[11px]">
                  <th className="py-2 px-3">Source Code</th>
                  <th className="py-2 px-2">Tier</th>
                  <th className="py-2 px-2">Owner &amp; Kind</th>
                  <th className="py-2 px-2">License Status</th>
                  <th className="py-2 px-2">Redistribution</th>
                  <th className="py-2 px-2">Clearance Req</th>
                  <th className="py-2 px-2">Latest Status</th>
                  <th className="py-2 px-2">Latest Error (Redacted)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {sources.map((s) => (
                  <tr key={s.source_code} className="hover:bg-slate-800/30">
                    <td className="py-2 px-3">
                      <div className="font-bold text-slate-200">{s.source_code}</div>
                      <div className="text-[10px] text-slate-400 font-sans">{s.source_name}</div>
                    </td>
                    <td className="py-2 px-2 text-sky-300">{s.source_tier}</td>
                    <td className="py-2 px-2 text-slate-300">
                      {s.source_owner} · {s.source_kind}
                    </td>
                    <td className="py-2 px-2 text-amber-300">{s.license_status}</td>
                    <td className="py-2 px-2">
                      {s.redistribution_allowed ? (
                        <span className="text-emerald-300">ALLOWED</span>
                      ) : (
                        <span className="text-rose-300">RESTRICTED (LINK ONLY)</span>
                      )}
                    </td>
                    <td className="py-2 px-2">{s.required_for_clearance ? 'YES' : 'NO'}</td>
                    <td className="py-2 px-2">
                      <span className={`text-[10px] px-1.5 py-0.5 rounded border ${sourceStatusBadge(s.latest_status)}`}>
                        {s.latest_status}
                      </span>
                    </td>
                    <td className="py-2 px-2 text-[10px] text-slate-400 max-w-[260px] truncate">
                      {s.latest_error || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 4: TRACK C — EVENT QUALITY v3.2 AUDIT & 412 SOURCE PLAN       */}
      {/* ================================================================= */}
      {tab === 'event_audit' && (
        <div className="space-y-4">
          {!auditV32 ? (
            <div className="rounded-xl bg-[#0b111e] border border-slate-800 p-6 text-xs font-mono text-slate-400">
              Loading Track C Event Quality v3.2 classification audit &amp; 412 coverage plan…
            </div>
          ) : (
            <>
              {/* KPI Strip */}
              <div className="grid grid-cols-2 md:grid-cols-5 gap-3 font-mono">
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-[10px] text-slate-400 uppercase">Events Audited</div>
                  <div className="text-lg font-bold text-white mt-1">
                    {(auditV32.total_events_audited ?? 0).toLocaleString()}
                  </div>
                  <div className="text-[10px] text-slate-400">v{auditV32.audit_version} deterministic</div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-[10px] text-slate-400 uppercase">Reclassified (v3.2)</div>
                  <div className="text-lg font-bold text-amber-300 mt-1">
                    {(auditV32.total_events_reclassified ?? 0).toLocaleString()}
                  </div>
                  <div className="text-[10px] text-slate-400">
                    {auditV32.reclassified_pct ?? 0}% precision fixes
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-[10px] text-slate-400 uppercase">412 Types Observed</div>
                  <div className="text-lg font-bold text-emerald-400 mt-1">
                    {auditV32.distinct_412_types_observed_after ?? 0} / 412
                  </div>
                  <div className="text-[10px] text-sky-300">
                    Before: {auditV32.distinct_412_types_observed_before ?? 0} (cleaned)
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-[10px] text-slate-400 uppercase">Market Shocks Isolated</div>
                  <div className="text-lg font-bold text-purple-300 mt-1">
                    {((auditV32.live_event_nature_breakdown || auditV32.event_nature_breakdown)?.MARKET_PRICE_SHOCK ?? 0).toLocaleString()}
                  </div>
                  <div className="text-[10px] text-slate-400">Never mixed with news</div>
                </div>
                <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
                  <div className="text-[10px] text-slate-400 uppercase">Source Docs Preserved</div>
                  <div className="text-lg font-bold text-sky-300 mt-1">
                    {(auditV32.traceable_source_documents_preserved ?? 0).toLocaleString()}
                  </div>
                  <div className="text-[10px] text-slate-400">100% NSE URL traceability</div>
                </div>
              </div>

              {/* Event Nature Separation Strip */}
              <div className="rounded-xl bg-[#0b111e] border border-slate-800 p-4 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-bold uppercase text-slate-200">
                    Strict Event-Nature Separation (Migration v17)
                  </span>
                  <div className="flex flex-wrap gap-2 text-[11px] font-mono">
                    {Object.entries(auditV32.live_event_nature_breakdown || auditV32.event_nature_breakdown || {}).map(([nature, cnt]) => (
                      <span
                        key={nature}
                        className={`px-2 py-0.5 rounded border ${
                          nature === 'MARKET_PRICE_SHOCK'
                            ? 'bg-purple-500/15 text-purple-300 border-purple-500/35'
                            : nature === 'EXCHANGE_STRUCTURE_ACTION'
                              ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                              : 'bg-sky-500/15 text-sky-300 border-sky-500/35'
                        }`}
                      >
                        {nature}: {cnt.toLocaleString()}
                      </span>
                    ))}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2 text-[10px] font-mono text-slate-400">
                  {Object.entries(auditV32.coverage_412_summary?.ingestion_status_counts || {}).map(([st, cnt]) => (
                    <span key={st} className="px-2 py-0.5 rounded bg-[#070b12] border border-slate-800">
                      {st}: <strong className="text-slate-200">{cnt}</strong>
                    </span>
                  ))}
                </div>
              </div>

              {/* 4 Confirmed Misclassification Bugs Fixed (+ Bonus Off-by-One Cleanup) */}
              <div className="rounded-xl bg-[#0b111e] border border-slate-800 p-4 space-y-3">
                <div className="text-xs font-bold uppercase text-slate-200">
                  Track C Misclassification Defects Fixed (Before vs After Counts)
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {(auditV32.bug_fixes || []).map((b) => (
                    <div key={b.bug_id} className="p-3 rounded-lg bg-[#070b12] border border-slate-800/90 space-y-1.5 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-white">{b.title}</span>
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">
                          FIXED
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-2 text-[11px] font-mono">
                        {b.before_total_rows != null && (
                          <span className="text-amber-300">
                            {b.affected_key}: {Number(b.before_total_rows).toLocaleString()} → {Number(b.after_total_rows).toLocaleString()}
                          </span>
                        )}
                        {b.before_crisil_issuer_rows != null && (
                          <span className="text-emerald-300">
                            CRISIL issuer false hits: {b.before_crisil_issuer_rows} → {b.after_crisil_issuer_rows}
                          </span>
                        )}
                        {b.before_promoter_reclass_rows != null && (
                          <span className="text-emerald-300">
                            promoter_reclassification: {b.before_promoter_reclass_rows} → {b.after_promoter_reclass_rows} · Promoter Buys: {b.after_promoter_buy_rows} · Sells: {b.after_promoter_sell_rows}
                          </span>
                        )}
                        {b.before_analyst_rec_rows != null && (
                          <span className="text-emerald-300">
                            ID 316: {b.before_analyst_rec_rows} → {b.after_analyst_rec_rows} · ID 218: {b.before_whistleblower_rows} → {b.after_whistleblower_rows}
                          </span>
                        )}
                      </div>
                      <p className="text-[11px] text-slate-400 leading-relaxed">{b.fix_mechanism}</p>
                    </div>
                  ))}
                </div>
              </div>

              {/* 57-Source Acquisition Plan */}
              <div className="rounded-xl bg-[#0b111e] border border-slate-800 p-4 space-y-3">
                <div>
                  <div className="text-xs font-bold uppercase text-slate-200">
                    Unconfigured Sources Acquisition Plan (Zero Fabrication — Exact Providers &amp; Licensing)
                  </div>
                  <p className="text-[11px] text-slate-400">
                    Exact external feeds required for all SOURCE_UNAVAILABLE_NOT_CONFIGURED macro, commodity, consensus, BSE cross-check &amp; India VIX series.
                  </p>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-2">Feed / Domain</th>
                        <th className="py-1.5 px-2 text-right">412 IDs</th>
                        <th className="py-1.5 px-2">Provider &amp; Endpoint</th>
                        <th className="py-1.5 px-2">Depth / Cadence</th>
                        <th className="py-1.5 px-2">Access Status</th>
                        <th className="py-1.5 px-2">Priority</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {(auditV32.source_acquisition_plan || []).map((p) => (
                        <tr key={p.feed_code} className="hover:bg-slate-800/30">
                          <td className="py-2 px-2">
                            <div className="font-bold text-slate-200">{p.feed_code}</div>
                            <div className="text-[10px] text-slate-400 font-sans">{p.event_domain}</div>
                          </td>
                          <td className="py-2 px-2 text-right text-sky-300">{p.event_count}</td>
                          <td className="py-2 px-2">
                            <div className="text-slate-200 font-sans">{p.recommended_provider}</div>
                            <div className="text-[10px] text-slate-500 max-w-[260px] truncate">{p.official_endpoint}</div>
                          </td>
                          <td className="py-2 px-2 text-slate-300">
                            <div>{p.historical_depth}</div>
                            <div className="text-[10px] text-slate-500 font-sans">{p.update_frequency}</div>
                          </td>
                          <td className="py-2 px-2">
                            <span className="px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 border border-slate-700 text-[10px]">
                              {p.access_status}
                            </span>
                          </td>
                          <td className="py-2 px-2 text-sky-300">{p.integration_priority}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Manually Reviewable Classification Precision Sample */}
              <div className="rounded-xl bg-[#0b111e] border border-slate-800 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-xs font-bold uppercase text-slate-200">
                      Manually Reviewable Classification Precision Audit Sample
                    </div>
                    <p className="text-[11px] text-slate-400">
                      Traceable real NSE filings across all fixed bugs with Old Key → New Key, event_nature, confidence score &amp; clickable source URLs.
                    </p>
                  </div>
                  <select
                    value={auditBucketFilter}
                    onChange={(e) => setAuditBucketFilter(e.target.value)}
                    className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs font-mono text-slate-200"
                    aria-label="Filter Audit Bucket"
                  >
                    <option value="ALL">All Audit Buckets ({(auditV32.precision_review_samples || []).length})</option>
                    {Array.from(new Set((auditV32.precision_review_samples || []).map((s) => s.audit_bucket))).map((bk) => (
                      <option key={bk} value={bk}>{bk}</option>
                    ))}
                  </select>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-2">Symbol / Date</th>
                        <th className="py-1.5 px-2">Headline</th>
                        <th className="py-1.5 px-2">Old → New Classification</th>
                        <th className="py-1.5 px-2">Nature / Rule</th>
                        <th className="py-1.5 px-2 text-right">Conf</th>
                        <th className="py-1.5 px-2">Doc</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {(auditV32.precision_review_samples || [])
                        .filter((s) => auditBucketFilter === 'ALL' || s.audit_bucket === auditBucketFilter)
                        .slice(0, 30)
                        .map((s) => (
                          <tr key={s.event_id} className="hover:bg-slate-800/30">
                            <td className="py-1.5 px-2 whitespace-nowrap">
                              <div className="font-bold text-white">{s.symbol}</div>
                              <div className="text-[10px] text-slate-500">{s.reaction_session_date || '—'}</div>
                            </td>
                            <td className="py-1.5 px-2 text-slate-300 font-sans max-w-[300px] truncate" title={s.headline}>
                              {s.headline}
                            </td>
                            <td className="py-1.5 px-2">
                              <div className="text-[10px] text-rose-300/80 line-through">{s.old_key}</div>
                              <div className="text-emerald-300 font-semibold">
                                #{s.new_source_event_id} {s.new_key}
                              </div>
                            </td>
                            <td className="py-1.5 px-2">
                              <div className="text-[10px] text-sky-300">{s.event_nature}</div>
                              <div className="text-[10px] text-slate-500">{s.rule_code}</div>
                            </td>
                            <td className="py-1.5 px-2 text-right text-slate-200">{(s.confidence * 100).toFixed(0)}%</td>
                            <td className="py-1.5 px-2">
                              {s.source_url ? (
                                <a
                                  href={s.source_url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex items-center gap-1 text-sky-400 hover:underline"
                                >
                                  <ExternalLink size={11} /> NSE
                                </a>
                              ) : (
                                <span className="text-slate-600">—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}
        </div>
      )}

      {/* ================================================================= */}
      {/* 17-SECTION COMPLETE STOCK RESEARCH REPORT DRAWER / MODAL          */}
      {/* ================================================================= */}
      {(selectedReport || detailLoading) && (
        <div className="fixed inset-0 z-50 bg-black/75 flex justify-end">
          <div className="w-full max-w-4xl bg-[#070b12] border-l border-slate-700 h-full overflow-y-auto p-5 space-y-4">
            {detailLoading ? (
              <div className="p-12 text-center text-slate-400 text-xs font-mono">
                Loading 17-section evidence-backed stock report...
              </div>
            ) : (
              selectedReport && (
                <>
                  {/* Modal Header */}
                  <div className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
                    <div>
                      <div className="flex items-center gap-2 flex-wrap">
                        <h2 className="text-lg font-bold text-white font-mono">{selectedReport.symbol}</h2>
                        <span className={`text-[10px] font-mono px-2 py-0.5 rounded border ${outcomeBadge(selectedReport.final_outcome_status)}`}>
                          {selectedReport.final_outcome_status}
                        </span>
                        <span className={`text-[10px] font-mono px-2 py-0.5 rounded border ${clearanceBadge(selectedReport.clearance_state)}`}>
                          {selectedReport.clearance_state}
                        </span>
                      </div>
                      <div className="text-xs text-slate-400 mt-0.5">
                        {selectedReport.company_name} · Session {selectedReport.session_date} · Weight Profile:{' '}
                        <span className="font-mono text-slate-300">{selectedReport.weight_profile_id}</span>
                      </div>
                    </div>
                    <button
                      onClick={() => setSelectedReport(null)}
                      className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
                    >
                      <X size={16} />
                    </button>
                  </div>

                  {/* Section 2: Rejection / Block Diagnosis Banner (Section 12.3) */}
                  {selectedReport.sections?.['2_decision_summary']?.rejection_diagnosis?.is_rejected_or_blocked && (
                    <div className="p-3.5 rounded-lg bg-rose-500/10 border border-rose-500/40 space-y-1.5 text-xs">
                      <div className="font-bold text-rose-300 flex items-center gap-1.5">
                        <ShieldAlert size={14} /> REJECTED / BLOCKED / INCOMPLETE DIAGNOSIS
                      </div>
                      <div className="text-slate-200">
                        {selectedReport.sections['2_decision_summary'].rejection_diagnosis.exact_cause}
                      </div>
                      <div className="text-[11px] font-mono text-slate-400">
                        Domain: {selectedReport.sections['2_decision_summary'].rejection_diagnosis.cause_domain} · Type:{' '}
                        {selectedReport.sections['2_decision_summary'].rejection_diagnosis.temporary_vs_rule_failure} ·
                        Sources Complete:{' '}
                        {String(selectedReport.sections['2_decision_summary'].rejection_diagnosis.sources_complete_and_current)}
                      </div>
                      <div className="text-[11px] text-amber-300">
                        Reconsider when: {selectedReport.sections['2_decision_summary'].rejection_diagnosis.reconsider_when}
                      </div>
                    </div>
                  )}

                  {/* Section 15: 100-Point Scorecard Summary */}
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5 font-mono">
                    <div className="p-2.5 rounded bg-[#0b111e] border border-slate-800">
                      <div className="text-[10px] text-slate-400">PROVISIONAL (/90)</div>
                      <div className="text-base font-bold text-slate-200">{fmtNum(selectedReport.provisional_score_90)}</div>
                    </div>
                    <div className="p-2.5 rounded bg-[#0b111e] border border-slate-800">
                      <div className="text-[10px] text-slate-400">CATALYST &amp; F&amp;O (/10)</div>
                      <div className="text-base font-bold text-sky-300">
                        {fmtNum(selectedReport.catalyst_points_earned)} / {fmtNum(selectedReport.catalyst_points_available, 0)}
                      </div>
                    </div>
                    <div className="p-2.5 rounded bg-[#0b111e] border border-slate-800">
                      <div className="text-[10px] text-slate-400">FINAL SCORE (/100)</div>
                      <div className="text-base font-bold text-emerald-400">
                        {fmtNum(selectedReport.final_score_100)} ({selectedReport.final_score_band || '—'})
                      </div>
                    </div>
                    <div className="p-2.5 rounded bg-[#0b111e] border border-slate-800">
                      <div className="text-[10px] text-slate-400">PHASE 5 HANDOFF</div>
                      <div className="text-xs font-bold text-sky-300 mt-1">{selectedReport.phase5_handoff_action}</div>
                    </div>
                  </div>

                  {/* Section 15 Components */}
                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                    <h4 className="text-xs font-bold text-slate-200 uppercase">
                      15. Phase 4 Catalyst &amp; Positioning Component Breakdown
                    </h4>
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-xs">
                      {selectedReport.components.map((c) => (
                        <div key={c.component_code} className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                          <div className="flex justify-between">
                            <span className="font-bold text-slate-200">{c.component_code}</span>
                            <span className="text-sky-300">
                              {fmtNum(c.points_earned)} / {fmtNum(c.effective_max_points)}
                            </span>
                          </div>
                          <div className="text-[10px] text-slate-400 mt-0.5">Status: {c.status}</div>
                          {c.reason_codes.length > 0 && (
                            <div className="text-[10px] text-amber-300 mt-1">{c.reason_codes.join(', ')}</div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Sections 4, 5, 6 Technical Summary */}
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs font-mono">
                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1">
                      <div className="font-bold text-slate-200 font-sans">4. Momentum &amp; RS</div>
                      <div>1D: {fmtPct(selectedReport.sections?.['4_momentum_and_relative_strength']?.return_1d, true)}</div>
                      <div>5D: {fmtPct(selectedReport.sections?.['4_momentum_and_relative_strength']?.return_5d, true)}</div>
                      <div>20D: {fmtPct(selectedReport.sections?.['4_momentum_and_relative_strength']?.return_20d, true)}</div>
                      <div>RS vs Nifty 5D: {fmtPct(selectedReport.sections?.['4_momentum_and_relative_strength']?.rs_excess_nifty_5d, true)}</div>
                    </div>
                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1">
                      <div className="font-bold text-slate-200 font-sans">5. Trend &amp; Breakout</div>
                      <div>Close: ₹{fmtNum(selectedReport.sections?.['5_trend_and_breakout']?.raw_close)}</div>
                      <div>State: {selectedReport.sections?.['5_trend_and_breakout']?.breakout_state || '—'}</div>
                      <div>Level: ₹{fmtNum(selectedReport.sections?.['5_trend_and_breakout']?.breakout_reference_level)}</div>
                      <div>Structure: {selectedReport.sections?.['5_trend_and_breakout']?.price_structure_state || '—'}</div>
                    </div>
                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1">
                      <div className="font-bold text-slate-200 font-sans">6. Volume &amp; Delivery</div>
                      <div>Rel Vol 20D: {fmtNum(selectedReport.sections?.['6_volume_and_delivery']?.volume_ratio_20d_mean)}x</div>
                      <div>Delivery %: {fmtNum(selectedReport.sections?.['6_volume_and_delivery']?.delivery_pct)}%</div>
                      <div>Deliv Ratio: {fmtNum(selectedReport.sections?.['6_volume_and_delivery']?.delivery_ratio_20d)}x</div>
                      <div>OBV 5D: {selectedReport.sections?.['6_volume_and_delivery']?.obv_direction_5d || '—'}</div>
                    </div>
                  </div>

                  {/* Section 8: Advanced Chart Context (Explicit 0 Score & Approximation Labels!) */}
                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                    <div className="flex items-center justify-between">
                      <h4 className="text-xs font-bold text-slate-200 uppercase">
                        8. Advanced Chart Context (Contextual Only — 0 Score Points)
                      </h4>
                      <span className="text-[10px] font-mono text-amber-300">
                        Volume Profile uses ESTIMATED_BAR_VOLUME_PROFILE (Never tick-exact)
                      </span>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-xs">
                      {(selectedReport.sections?.['8_advanced_chart_context']?.insights || []).map((ci: any, i: number) => (
                        <div key={i} className="p-2.5 rounded bg-[#070b12] border border-slate-800 space-y-1">
                          <div className="font-bold text-sky-300">{ci.insight_type}</div>
                          <div className="text-[10px] text-slate-400">
                            Status: {ci.status} · Label: <span className="text-amber-300">{ci.approximation_label}</span>
                          </div>
                          <div className="text-[10px] text-slate-500 truncate">{ci.calculation_method}</div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Section 9: News, Announcements & Evidence Viewer */}
                  <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                    <h4 className="text-xs font-bold text-slate-200 uppercase flex items-center gap-1.5">
                      <Newspaper size={13} className="text-sky-400" /> 9. Verified News, Exchange Filings &amp; Evidence Viewer
                    </h4>
                    {(selectedReport.sections?.['9_news_and_announcements']?.events || []).length === 0 ? (
                      <div className="text-xs text-slate-500">No material corporate announcements or verified news clusters in the 30D window.</div>
                    ) : (
                      <div className="space-y-2">
                        {(selectedReport.sections['9_news_and_announcements'].events || []).map((ev: any) => (
                          <div key={ev.id} className="p-2.5 rounded bg-[#070b12] border border-slate-800 space-y-1 text-xs">
                            <div className="flex items-center justify-between gap-2 flex-wrap">
                              <span className="font-semibold text-white">{ev.headline}</span>
                              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                                {ev.event_type} · {ev.direction} · {ev.source_tier}
                              </span>
                            </div>
                            <div className="text-[10px] font-mono text-slate-400">
                              Published: {ev.published_at} · Status: {ev.event_status} · Procedural: {ev.procedural_status} · Review:{' '}
                              {ev.review_status} · Rev #{ev.revision_number}
                            </div>
                            {ev.evidence && ev.evidence.length > 0 && (
                              <div className="pt-1 space-y-1 border-t border-slate-800/70">
                                {ev.evidence.map((evi: any) => (
                                  <div key={evi.evidence_id} className="text-[10px] font-mono text-slate-400 flex items-center justify-between gap-2">
                                    <span className="truncate">
                                      [{evi.verification_status}] {evi.evidence_excerpt || evi.document_pointer || 'Primary filing evidence'}
                                    </span>
                                    {evi.source_url && (
                                      <a
                                        href={evi.source_url}
                                        target="_blank"
                                        rel="noreferrer"
                                        className="text-sky-400 hover:underline flex items-center gap-0.5 shrink-0"
                                      >
                                        Source <ExternalLink size={10} />
                                      </a>
                                    )}
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Section 10 & 11: Calendar & F&O Positioning */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1.5">
                      <h4 className="font-bold text-slate-200 uppercase flex items-center gap-1.5">
                        <Calendar size={13} className="text-amber-400" /> 10. Corporate Event Calendar (5-Session Window)
                      </h4>
                      <div className="font-mono text-[11px] text-slate-400">
                        Window: {selectedReport.sections?.['10_corporate_event_calendar']?.holding_window_start} →{' '}
                        {selectedReport.sections?.['10_corporate_event_calendar']?.holding_window_end}
                      </div>
                      <div className="font-mono text-[11px]">
                        Coverage: {selectedReport.sections?.['10_corporate_event_calendar']?.calendar_coverage_status} · Results
                        Blackout:{' '}
                        <span
                          className={
                            selectedReport.sections?.['10_corporate_event_calendar']?.results_blackout_triggered
                              ? 'text-rose-400 font-bold'
                              : 'text-emerald-400'
                          }
                        >
                          {String(selectedReport.sections?.['10_corporate_event_calendar']?.results_blackout_triggered)}
                        </span>
                      </div>
                      {(selectedReport.sections?.['10_corporate_event_calendar']?.upcoming_events || []).map((ce: any, idx: number) => (
                        <div key={idx} className="p-1.5 rounded bg-[#070b12] border border-slate-800 font-mono text-[10px]">
                          {ce.effective_exposed_session}: {ce.event_type} — {ce.purpose}
                        </div>
                      ))}
                    </div>

                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1.5 font-mono">
                      <h4 className="font-bold text-slate-200 uppercase font-sans">11. F&amp;O Positioning &amp; MWPL Ban</h4>
                      <div className="text-[11px]">
                        Applicability: <strong className="text-sky-300">{selectedReport.fno_applicability}</strong>
                      </div>
                      <div className="text-[11px]">
                        Quadrant: {selectedReport.fno_quadrant || 'N/A'} · In F&amp;O Ban:{' '}
                        {selectedReport.in_fno_ban ? (
                          <span className="text-amber-300 font-bold">YES (DERIVATIVES_ONLY — Cash Equity NOT Blocked)</span>
                        ) : (
                          'No'
                        )}
                      </div>
                      {selectedReport.sections?.['11_fno_positioning']?.basis_pct != null && (
                        <div className="text-[11px] text-slate-300">
                          Futures Basis: {fmtPct(selectedReport.sections['11_fno_positioning'].basis_pct)} · PCR (OI):{' '}
                          {fmtNum(selectedReport.sections['11_fno_positioning'].pcr_oi)}
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Section 13 & 14: Bulk/Block Deals & Restrictions/Governance */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1.5">
                      <h4 className="font-bold text-slate-200 uppercase">13. Bulk &amp; Block Deals (Verbatim Names)</h4>
                      <p className="text-[10px] text-slate-400">
                        Exact exchange-published counterparty names preserved verbatim; beneficial ownership is NOT inferred.
                      </p>
                      <div className="font-mono text-[11px]">
                        Verdict: {selectedReport.sections?.['13_bulk_block_deals']?.direction_verdict || 'NONE'} · Deals:{' '}
                        {(selectedReport.sections?.['13_bulk_block_deals']?.deals || []).length}
                      </div>
                    </div>

                    <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1.5">
                      <h4 className="font-bold text-slate-200 uppercase flex items-center gap-1.5">
                        <ShieldCheck size={13} className="text-emerald-400" /> 14. Restrictions &amp; Governance
                      </h4>
                      <div className="font-mono text-[11px]">
                        Flags: {(selectedReport.sections?.['14_restrictions_and_governance']?.flags || []).length} ·
                        Hard Block: {String(selectedReport.sections?.['14_restrictions_and_governance']?.has_hard_block)}
                      </div>
                      {(selectedReport.sections?.['14_restrictions_and_governance']?.flags || []).map((fl: any, i: number) => (
                        <div key={i} className="p-1.5 rounded bg-[#070b12] border border-slate-800 font-mono text-[10px]">
                          [{fl.segment_scope}] {fl.restriction_type} ({fl.governance_level}) — {fl.evidence_summary}
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Section 17: Phase 5 Handoff Notice */}
                  <div className="p-3 rounded-lg bg-sky-500/10 border border-sky-500/30 text-xs flex items-center gap-2 text-sky-200">
                    <Info size={14} className="text-sky-400 shrink-0" />
                    <span>
                      <strong>17. Phase 5 Handoff ({selectedReport.phase5_handoff_action}):</strong>{' '}
                      {selectedReport.sections?.['17_phase5_handoff']?.note}
                    </span>
                  </div>
                </>
              )
            )}
          </div>
        </div>
      )}
    </div>
  );
};
