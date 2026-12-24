import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  RefreshCw,
  Search,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react';
import {
  getMbWinners,
  getMbWinnersCsvUrl,
  type MbOverviewResponse,
  type MbWinnersResponse,
} from '../../lib/multibagger-api';
import { fmtInr, fmtMult, fmtPct, tierBadgeClass } from './mb-utils';

export const MbOverviewSection: React.FC<{
  overview: MbOverviewResponse | null;
  refreshingMode: string | null;
  onTriggerRefresh: (mode: 'DAILY' | 'QUARTERLY' | 'EVENT_DRIVEN') => void;
  onOpenCompany: (symbol: string) => void;
  onJumpTab: (tab: string) => void;
}> = ({ overview, refreshingMode, onTriggerRefresh, onOpenCompany, onJumpTab }) => {
  if (!overview) {
    return <div className="nse-panel p-6 text-xs text-slate-400">Loading Multibagger Lab overview…</div>;
  }
  const uc = overview.universe_counts;
  const wa = overview.discovery_summary.window_a_2021_2026;
  const wb = overview.discovery_summary.window_b_trailing_5y;
  const oos17 = overview.discovery_summary.earlier_oos_2017_2022;
  const oos16 = overview.discovery_summary.earlier_oos_2016_2021;
  const audit20 = overview.twenty_card_audit_summary;
  const cands = overview.current_candidates_summary || {};
  const scopeObj = overview.discovery_summary.universe_scope;
  const ob = (w: typeof wa, k: string) => w?.outcome_breakdown?.[k] ?? 0;
  const count2x = (w: typeof wa) =>
    w
      ? ob(w, 'TWO_BAGGER') +
        ob(w, 'THREE_BAGGER') +
        ob(w, 'FIVE_YEAR_PATH_5X') +
        w.terminal_5x_plus_count
      : 0;
  const count10x = (w: typeof wa) =>
    w ? ob(w, 'FIVE_YEAR_TERMINAL_10X') + ob(w, 'FIVE_YEAR_TERMINAL_20X') + ob(w, 'FIVE_YEAR_TERMINAL_30X_PLUS') : 0;
  const count20x = (w: typeof wa) =>
    w ? ob(w, 'FIVE_YEAR_TERMINAL_20X') + ob(w, 'FIVE_YEAR_TERMINAL_30X_PLUS') : 0;
  const count30x = (w: typeof wa) => (w ? ob(w, 'FIVE_YEAR_TERMINAL_30X_PLUS') : 0);
  const countTempFail = (w: typeof wa) => (w ? ob(w, 'FIVE_YEAR_PATH_5X') + ob(w, 'FAILED_MULTIBAGGER_ATTEMPT') : 0);
  const countNeg = (w: typeof wa) =>
    w
      ? ob(w, 'CAPITAL_DESTRUCTION') + ob(w, 'NEGATIVE_RETURN') + ob(w, 'DELISTED_OR_SUSPENDED')
      : 0;
  const vb = (cands.skeptic_verdict_breakdown || {}) as Record<string, number>;

  return (
    <div className="space-y-4">
      {/* Research Honesty & Scope Banner */}
      <div className="nse-panel p-3.5 border-amber-500/30 bg-amber-500/5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-start gap-2.5 text-xs text-amber-200/90 max-w-4xl">
          <AlertTriangle size={15} className="text-amber-400 shrink-0 mt-0.5" />
          <div>
            <span className="font-semibold text-amber-300">
              {overview.model_validation_status.overall_ranking_label}
            </span>{' '}
            — {overview.model_validation_status.disclaimer} All returns are exact whole-share ₹1,00,000 net-of-cost Zerodha CNC 5-year cohorts.
            {scopeObj?.survivorship_status_2021_2026 && (
              <span className="ml-1.5 font-mono text-[10px] text-amber-300/80">
                [{scopeObj.survivorship_status_2021_2026}]
              </span>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {(['DAILY', 'QUARTERLY', 'EVENT_DRIVEN'] as const).map((m) => (
            <button
              key={m}
              type="button"
              disabled={refreshingMode !== null}
              onClick={() => onTriggerRefresh(m)}
              className="px-2.5 py-1 rounded text-[11px] font-medium bg-[#070b12] border border-slate-700 text-slate-200 hover:border-sky-500/60 hover:text-sky-300 disabled:opacity-50 flex items-center gap-1"
            >
              <RefreshCw size={11} className={refreshingMode === m ? 'animate-spin' : ''} />
              <span>{m === 'EVENT_DRIVEN' ? 'Event Refresh' : `${m[0]}${m.slice(1).toLowerCase()} Refresh`}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Top KPI Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2.5">
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">Total NSE Entities</div>
          <div className="text-lg font-bold font-mono text-white mt-0.5">{uc.total_entities.toLocaleString('en-IN')}</div>
          <div className="text-[10px] text-slate-500">{uc.mainboard_active} active · {uc.mainboard_delisted_or_merged} delisted</div>
        </div>
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">SME Separate Lane</div>
          <div className="text-lg font-bold font-mono text-sky-300 mt-0.5">{uc.sme_separate_lane.toLocaleString('en-IN')}</div>
          <div className="text-[10px] text-slate-500">Never mixed with Mainboard</div>
        </div>
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">Win A (2021–26) 5x+</div>
          <div className="text-lg font-bold font-mono text-emerald-400 mt-0.5">{wa ? wa.terminal_5x_plus_count : '—'}</div>
          <div className="text-[10px] text-slate-500">
            {wa ? `${wa.historical_5x_base_rate_pct}% base rate of ${wa.matured_companies}` : 'Pending discovery'}
          </div>
        </div>
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">Win A 10x / 20x / 30x+</div>
          <div className="text-lg font-bold font-mono text-amber-300 mt-0.5">
            {wa ? `${count10x(wa)} / ${count20x(wa)} / ${count30x(wa)}` : '—'}
          </div>
          <div className="text-[10px] text-slate-500">
            {wa ? `Temp 5x failed: ${countTempFail(wa)}` : '—'}
          </div>
        </div>
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">Nifty 500 5Y Benchmark</div>
          <div className="text-lg font-bold font-mono text-sky-300 mt-0.5">{fmtMult(wa?.nifty_500_5y_multiple)}</div>
          <div className="text-[10px] text-slate-500">
            2017–22 N500: {fmtMult(oos17?.nifty_500_5y_multiple)}
          </div>
        </div>
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">PIT XBRL Coverage</div>
          <div className="text-lg font-bold font-mono text-white mt-0.5">{uc.companies_with_pit_financials}</div>
          <div className="text-[10px] text-slate-500">Fin · {uc.companies_with_pit_shareholding} SHP · {uc.researched_winner_dossiers} Dossiers</div>
        </div>
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">20-Card Audit</div>
          <div className="text-lg font-bold font-mono text-emerald-400 mt-0.5">
            {audit20.cards_audited > 0 ? `${audit20.cards_passed}/${audit20.cards_audited}` : '—'}
          </div>
          <div className="text-[10px] text-slate-500">PIT leakage violations: {audit20.pit_leakage_violations}</div>
        </div>
        <div className="nse-panel p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-400">Current Screener</div>
          <div className="text-lg font-bold font-mono text-white mt-0.5">
            {cands.mainboard_evaluated ?? '—'}
          </div>
          <div className="text-[10px] text-slate-500">
            {vb.HIGH_PRIORITY_RESEARCH ?? 0} High-Priority · {vb.REJECTED ?? 0} Rejected
          </div>
        </div>
      </div>

      {/* Historical 5Y Cohort Windows Comparison Table (Failure Rates & Base Rate FIRST!) */}
      <div className="nse-panel p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
              <TrendingUp size={13} className="text-emerald-400" />
              Matured 5-Year Historical Discovery Cohorts — Base Rates, Failures &amp; Nifty 500 Comparison
            </h3>
            <p className="text-[11px] text-slate-400 mt-0.5">
              Exact 5-year anniversary windows (never 6-year mixes). Delisted/merged companies and failed 5x rallies included explicitly.
            </p>
          </div>
          <button
            type="button"
            onClick={() => onJumpTab('winners')}
            className="px-2.5 py-1 rounded text-[11px] bg-sky-500/15 text-sky-300 border border-sky-500/30 hover:bg-sky-500/25"
          >
            Explore All Winners →
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                <th className="py-2 pr-3">Cohort Window</th>
                <th className="py-2 px-2 text-right">Matured N</th>
                <th className="py-2 px-2 text-right">5x+ Base Rate</th>
                <th className="py-2 px-2 text-right">2x+</th>
                <th className="py-2 px-2 text-right">5x+</th>
                <th className="py-2 px-2 text-right">10x+</th>
                <th className="py-2 px-2 text-right">20x+</th>
                <th className="py-2 px-2 text-right">Temp 5x Failed</th>
                <th className="py-2 px-2 text-right">Flat / &lt;2x</th>
                <th className="py-2 px-2 text-right">Negative / Delisted</th>
                <th className="py-2 pl-2 text-right">Nifty 500 5Y</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
              {[
                { label: 'Window A · 2021-01-01 → 2026-01-01', w: wa },
                { label: 'Window B · Trailing Exact 5Y (2021-12 → 2026-12)', w: wb },
                { label: 'Earlier OOS · 2017-01-02 → 2022-01-03 (Train)', w: oos17 },
                { label: 'Earlier OOS · 2016-01-01 → 2021-01-01 (BhavCopy)', w: oos16 },
              ].map(({ label, w }) => (
                <tr key={label} className="hover:bg-slate-800/30">
                  <td className="py-2 pr-3 font-sans font-medium text-slate-200">{label}</td>
                  <td className="py-2 px-2 text-right text-slate-300">{w ? w.matured_companies : '—'}</td>
                  <td className="py-2 px-2 text-right text-emerald-400 font-semibold">{w ? `${w.historical_5x_base_rate_pct}%` : '—'}</td>
                  <td className="py-2 px-2 text-right text-sky-300">{w ? count2x(w) : '—'}</td>
                  <td className="py-2 px-2 text-right text-emerald-300">{w ? w.terminal_5x_plus_count : '—'}</td>
                  <td className="py-2 px-2 text-right text-amber-300">{w ? count10x(w) : '—'}</td>
                  <td className="py-2 px-2 text-right text-fuchsia-300">{w ? count20x(w) : '—'}</td>
                  <td className="py-2 px-2 text-right text-orange-300">{w ? countTempFail(w) : '—'}</td>
                  <td className="py-2 px-2 text-right text-slate-400">{w ? ob(w, 'FLAT_OR_UNDERPERFORMER') : '—'}</td>
                  <td className="py-2 px-2 text-right text-rose-400">{w ? countNeg(w) : '—'}</td>
                  <td className="py-2 pl-2 text-right text-sky-300">{fmtMult(w?.nifty_500_5y_multiple)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Six Benchmark Verification Strip */}
      <div className="nse-panel p-4">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
            <ShieldCheck size={13} className="text-amber-400" />
            Six Reference Benchmarks (Step 1 Exact Whole-Share ₹1,00,000 Verification Seeds)
          </h3>
          <span className="text-[10px] text-slate-400">Click any company to open full Forensic Deep Dive</span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
          {(overview.six_benchmarks_summary || []).map((b) => {
            const cA = b.window_a_2021_to_2026_exact_5y;
            const cB = b.window_b_trailing_exact_5y;
            return (
              <button
                key={b.identity.symbol}
                type="button"
                onClick={() => onOpenCompany(b.identity.symbol)}
                className="text-left p-3 rounded border border-slate-800 bg-[#070b12] hover:border-sky-500/50 transition-colors"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-bold text-xs text-white">{b.identity.symbol}</span>
                  <span className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${tierBadgeClass(cA?.terminal_tier)}`}>
                    Win A: {fmtMult(cA?.terminal_wealth_multiple)}
                  </span>
                </div>
                <div className="text-[11px] text-slate-400 truncate mt-0.5">{b.identity.legal_name}</div>
                <div className="mt-2 grid grid-cols-3 gap-1 text-[10px] font-mono">
                  <div>
                    <span className="text-slate-500 block">₹1L → Win A</span>
                    <span className="text-emerald-300">{fmtInr(cA?.net_post_cost_zerodha_ending_inr)}</span>
                  </div>
                  <div>
                    <span className="text-slate-500 block">Win B (Trail)</span>
                    <span className="text-sky-300">{fmtMult(cB?.terminal_wealth_multiple)}</span>
                  </div>
                  <div>
                    <span className="text-slate-500 block">Max DD</span>
                    <span className="text-rose-300">{cA?.max_interim_drawdown_pct != null ? `${cA.max_interim_drawdown_pct.toFixed(1)}%` : '—'}</span>
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export const MbHistoricalWinnersSection: React.FC<{
  onOpenCompany: (symbol: string) => void;
  onAddToCompare: (symbol: string) => void;
}> = ({ onOpenCompany, onAddToCompare }) => {
  const [cohortType, setCohortType] = useState<string>('WINDOW_A_2021_TO_2026_EXACT_5Y');
  const [tier, setTier] = useState<string>('ALL');
  const [sector, setSector] = useState<string>('ALL');
  const [status, setStatus] = useState<string>('ALL');
  const [minMult, setMinMult] = useState<string>('');
  const [search, setSearch] = useState<string>('');
  const [sortBy, setSortBy] = useState<string>('terminal_wealth_multiple');
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc');
  const [page, setPage] = useState<number>(1);
  const [data, setData] = useState<MbWinnersResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getMbWinners({
        cohort_type: cohortType,
        tier,
        sector,
        status,
        min_multiple: minMult !== '' ? Number(minMult) : null,
        search: search.trim() || undefined,
        sort_by: sortBy,
        sort_dir: sortDir,
        page,
        page_size: 25,
      });
      setData(res);
    } finally {
      setLoading(false);
    }
  }, [cohortType, tier, sector, status, minMult, search, sortBy, sortDir, page]);

  useEffect(() => {
    load();
  }, [load]);

  const toggleSort = (col: string) => {
    if (sortBy === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortBy(col);
      setSortDir('desc');
    }
    setPage(1);
  };

  const totalPages = Math.max(1, Math.ceil((data?.total || 0) / (data?.page_size || 25)));

  return (
    <div className="space-y-3">
      {/* Controls & Filters */}
      <div className="nse-panel p-3.5 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={cohortType}
            onChange={(e) => { setCohortType(e.target.value); setPage(1); }}
            className="bg-[#070b12] border border-slate-700 rounded px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="WINDOW_A_2021_TO_2026_EXACT_5Y">Window A · 2021 → 2026 Exact 5Y</option>
            <option value="WINDOW_B_TRAILING_EXACT_5Y">Window B · Trailing Exact 5Y</option>
            <option value="EARLIER_5Y_2018_2023">Earlier OOS · 2018 → 2023 Exact 5Y (ML Train)</option>
            <option value="EARLIER_5Y_2017_2022">Earlier OOS · 2017 → 2022 Exact 5Y</option>
            <option value="EARLIER_5Y_2016_2021">Earlier OOS · 2016 → 2021 Exact 5Y</option>
          </select>

          <select
            value={tier}
            onChange={(e) => { setTier(e.target.value); setPage(1); }}
            className="bg-[#070b12] border border-slate-700 rounded px-2 py-1.5 text-xs text-slate-200"
          >
            <option value="ALL">All Outcome Tiers</option>
            {(data?.tiers || []).map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </select>

          <select
            value={sector}
            onChange={(e) => { setSector(e.target.value); setPage(1); }}
            className="bg-[#070b12] border border-slate-700 rounded px-2 py-1.5 text-xs text-slate-200 max-w-[190px]"
          >
            <option value="ALL">All Sectors</option>
            {(data?.sectors || []).map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>

          <select
            value={status}
            onChange={(e) => { setStatus(e.target.value); setPage(1); }}
            className="bg-[#070b12] border border-slate-700 rounded px-2 py-1.5 text-xs text-slate-200"
          >
            <option value="ALL">Active + Delisted</option>
            <option value="ACTIVE">Active Only</option>
            <option value="DELISTED">Delisted / Merged Only</option>
          </select>

          <input
            type="number"
            step="0.5"
            placeholder="Min Multiple (e.g. 5)"
            value={minMult}
            onChange={(e) => { setMinMult(e.target.value); setPage(1); }}
            className="w-32 bg-[#070b12] border border-slate-700 rounded px-2 py-1.5 text-xs text-slate-200 font-mono"
          />

          <div className="relative">
            <Search size={12} className="absolute left-2.5 top-2 text-slate-500" />
            <input
              type="text"
              placeholder="Search symbol / name…"
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              className="pl-7 pr-2.5 py-1.5 w-44 bg-[#070b12] border border-slate-700 rounded text-xs text-slate-200"
            />
          </div>
        </div>

        <div className="flex items-center gap-2">
          <span className="text-[11px] font-mono text-slate-400">
            {data ? `${data.total.toLocaleString('en-IN')} rows` : '—'}
          </span>
          <a
            href={getMbWinnersCsvUrl(cohortType, minMult !== '' ? Number(minMult) : null)}
            className="px-2.5 py-1.5 rounded text-xs bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/25 flex items-center gap-1"
          >
            <Download size={12} /> CSV
          </a>
        </div>
      </div>

      {/* Table */}
      <div className="nse-panel overflow-x-auto">
        <table className="w-full text-xs text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-[#070b12] text-[10px] uppercase text-slate-400">
              <th className="p-2.5">Company</th>
              <th className="p-2.5">Sector</th>
              <th className="p-2.5">Tier / Status</th>
              <th className="p-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('terminal_wealth_multiple')}>
                <span className="inline-flex items-center gap-1">5Y Multiple <ArrowUpDown size={10} /></span>
              </th>
              <th className="p-2.5 text-right">₹1L Ending (Net)</th>
              <th className="p-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('cagr_pct')}>
                <span className="inline-flex items-center gap-1">CAGR <ArrowUpDown size={10} /></span>
              </th>
              <th className="p-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('peak_wealth_multiple')}>
                <span className="inline-flex items-center gap-1">Peak <ArrowUpDown size={10} /></span>
              </th>
              <th className="p-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('max_interim_drawdown_pct')}>
                <span className="inline-flex items-center gap-1">Max DD <ArrowUpDown size={10} /></span>
              </th>
              <th className="p-2.5 text-right">Dividends</th>
              <th className="p-2.5 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {loading && !data?.items?.length ? (
              <tr><td colSpan={10} className="p-6 text-center text-slate-400">Loading historical cohorts…</td></tr>
            ) : !data?.items?.length ? (
              <tr><td colSpan={10} className="p-6 text-center text-slate-500">No companies match these filters.</td></tr>
            ) : (
              data.items.map((r) => (
                <tr key={r.cohort_id} className="hover:bg-slate-800/35">
                  <td className="p-2.5">
                    <button
                      type="button"
                      onClick={() => onOpenCompany(r.symbol)}
                      className="text-left group"
                    >
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono font-bold text-sky-300 group-hover:underline">{r.symbol}</span>
                        {r.is_benchmark_seed && (
                          <span className="px-1 py-0.2 rounded text-[9px] bg-amber-500/20 text-amber-300 border border-amber-500/30">BENCH</span>
                        )}
                        {r.has_forensic_dossier && (
                          <span className="px-1 py-0.2 rounded text-[9px] bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">DOSSIER</span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-400 max-w-[210px] truncate">{r.legal_name}</div>
                    </button>
                  </td>
                  <td className="p-2.5 text-[11px] text-slate-300 max-w-[160px] truncate">{r.sector}</td>
                  <td className="p-2.5">
                    <span className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${tierBadgeClass(r.terminal_tier)}`}>
                      {r.terminal_tier || r.status_code}
                    </span>
                    {r.status !== 'ACTIVE' && (
                      <span className="ml-1 text-[9px] font-mono text-rose-400">({r.status})</span>
                    )}
                  </td>
                  <td className="p-2.5 text-right font-mono font-bold text-white">{fmtMult(r.terminal_wealth_multiple)}</td>
                  <td className="p-2.5 text-right font-mono text-emerald-300">{fmtInr(r.net_post_cost_zerodha_ending_inr)}</td>
                  <td className={`p-2.5 text-right font-mono ${(r.cagr_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'}`}>
                    {fmtPct(r.cagr_pct)}
                  </td>
                  <td className="p-2.5 text-right font-mono text-amber-300">{fmtMult(r.peak_wealth_multiple)}</td>
                  <td className="p-2.5 text-right font-mono text-rose-300">
                    {r.max_interim_drawdown_pct != null ? `${r.max_interim_drawdown_pct.toFixed(1)}%` : '—'}
                  </td>
                  <td className="p-2.5 text-right font-mono text-slate-300">{fmtInr(r.cash_dividends_total_inr)}</td>
                  <td className="p-2.5 text-right whitespace-nowrap">
                    <button
                      type="button"
                      onClick={() => onOpenCompany(r.symbol)}
                      className="px-2 py-1 rounded text-[10px] bg-sky-500/15 text-sky-300 border border-sky-500/30 hover:bg-sky-500/25 mr-1"
                    >
                      Inspect <ExternalLink size={9} className="inline ml-0.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => onAddToCompare(r.symbol)}
                      className="px-2 py-1 rounded text-[10px] bg-slate-800 text-slate-300 border border-slate-700 hover:border-amber-500/40 hover:text-amber-300"
                    >
                      +Cmp
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      <div className="flex items-center justify-between text-xs text-slate-400">
        <span>Page {page} of {totalPages}</span>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            className="px-2.5 py-1 rounded bg-[#070b12] border border-slate-700 disabled:opacity-40 flex items-center gap-1"
          >
            <ChevronLeft size={12} /> Prev
          </button>
          <button
            type="button"
            disabled={page >= totalPages}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            className="px-2.5 py-1 rounded bg-[#070b12] border border-slate-700 disabled:opacity-40 flex items-center gap-1"
          >
            Next <ChevronRight size={12} />
          </button>
        </div>
      </div>
    </div>
  );
};
