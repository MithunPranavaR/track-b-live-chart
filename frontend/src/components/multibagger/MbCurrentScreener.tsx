import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Search,
  Sparkles,
} from 'lucide-react';
import {
  getMbCandidates,
  getMbCandidatesCsvUrl,
  type MbCandidatesResponse,
} from '../../lib/multibagger-api';
import { fmtCr, fmtMult, fmtNum, fmtPct, verdictBadgeClass } from './mb-utils';

export const MbCurrentScreenerSection: React.FC<{
  initialWinnerFilter?: string;
  onOpenCompany: (sym: string) => void;
}> = ({ initialWinnerFilter, onOpenCompany }) => {
  const [segment, setSegment] = useState<'MAINBOARD' | 'SME'>('MAINBOARD');
  const [view, setView] = useState<'ALL' | 'COMMON_PASS' | 'COMBINED_OVERLAP' | 'WINNER_SCREENER'>(
    initialWinnerFilter ? 'WINNER_SCREENER' : 'ALL',
  );
  const [winnerSym, setWinnerSym] = useState<string>(initialWinnerFilter || '');
  const [sector, setSector] = useState<string>('ALL');
  const [mcapBand, setMcapBand] = useState<string>('ALL');
  const [verdict, setVerdict] = useState<string>('ALL');
  const [minScore, setMinScore] = useState<string>('');
  const [minComp, setMinComp] = useState<string>('');
  const [search, setSearch] = useState<string>('');
  const [page, setPage] = useState<number>(1);
  const [expandedSym, setExpandedSym] = useState<string | null>(null);
  const [data, setData] = useState<MbCandidatesResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  useEffect(() => {
    if (initialWinnerFilter) {
      setView('WINNER_SCREENER');
      setWinnerSym(initialWinnerFilter);
      setPage(1);
    }
  }, [initialWinnerFilter]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getMbCandidates({
        segment,
        view,
        winner_symbol: view === 'WINNER_SCREENER' && winnerSym ? winnerSym : undefined,
        sector,
        mcap_band: mcapBand,
        skeptic_verdict: verdict,
        min_score: minScore !== '' ? Number(minScore) : null,
        min_completeness: minComp !== '' ? Number(minComp) : null,
        search: search.trim() || undefined,
        page,
        page_size: 25,
      });
      setData(res);
    } finally {
      setLoading(false);
    }
  }, [segment, view, winnerSym, sector, mcapBand, verdict, minScore, minComp, search, page]);

  useEffect(() => {
    load();
  }, [load]);

  const totalPages = Math.max(1, Math.ceil((data?.total || 0) / (data?.page_size || 25)));

  return (
    <div className="space-y-3">
      {/* Honest Disclaimer Banner */}
      <div className="nse-panel p-3 border-amber-500/30 bg-amber-500/5 flex flex-wrap items-center justify-between gap-2 text-xs text-amber-200">
        <div className="flex items-center gap-2">
          <AlertTriangle size={14} className="text-amber-400 shrink-0" />
          <span>
            <strong>{data?.ranking_label || 'EXPERIMENTAL_RESEARCH_RANKING'}</strong> ({data?.score_version || 'MULTIBAGGER_RESEARCH_SCORE_V1'}) —
            15-dimension research similarity &amp; evidence score with anti-price-only guard &amp; Independent Skeptic override.{' '}
            <strong>NEVER a guaranteed 5x probability.</strong>
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => { setSegment('MAINBOARD'); setPage(1); }}
            className={`px-2.5 py-1 rounded text-[11px] font-semibold border ${
              segment === 'MAINBOARD'
                ? 'bg-sky-500/20 text-sky-300 border-sky-500/40'
                : 'bg-[#070b12] text-slate-400 border-slate-700'
            }`}
          >
            Mainboard NSE
          </button>
          <button
            type="button"
            onClick={() => { setSegment('SME'); setPage(1); }}
            className={`px-2.5 py-1 rounded text-[11px] font-semibold border ${
              segment === 'SME'
                ? 'bg-fuchsia-500/20 text-fuchsia-300 border-fuchsia-500/40'
                : 'bg-[#070b12] text-slate-400 border-slate-700'
            }`}
          >
            SME Separate Lane
          </button>
        </div>
      </div>

      {/* View Modes & Filters */}
      <div className="nse-panel p-3.5 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: 'ALL', label: 'All Ranked Candidates' },
                { id: 'COMMON_PASS', label: 'Common DNA Screener Pass' },
                { id: 'COMBINED_OVERLAP', label: 'Combined Overlap (Common + ≥2 Winner Screeners)' },
                { id: 'WINNER_SCREENER', label: 'By Individual Winner Screener' },
              ] as const
            ).map((v) => (
              <button
                key={v.id}
                type="button"
                onClick={() => { setView(v.id); setPage(1); }}
                className={`px-2.5 py-1 rounded text-[11px] font-medium border ${
                  view === v.id
                    ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
                    : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-white'
                }`}
              >
                {v.label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2">
            <span className="text-[11px] font-mono text-slate-400">
              {data ? `${data.total.toLocaleString('en-IN')} candidates` : '—'}
            </span>
            <a
              href={getMbCandidatesCsvUrl(segment)}
              className="px-2.5 py-1 rounded text-xs bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/25 flex items-center gap-1"
            >
              <Download size={12} /> CSV
            </a>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {view === 'WINNER_SCREENER' && (
            <input
              type="text"
              value={winnerSym}
              onChange={(e) => { setWinnerSym(e.target.value.toUpperCase()); setPage(1); }}
              placeholder="Winner symbol (e.g. CGPOWER)"
              className="w-44 px-2.5 py-1 bg-[#070b12] border border-amber-500/40 rounded text-xs font-mono text-amber-200"
            />
          )}

          <select
            value={sector}
            onChange={(e) => { setSector(e.target.value); setPage(1); }}
            className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs text-slate-200 max-w-[180px]"
          >
            <option value="ALL">All Sectors</option>
            {(data?.sectors || []).map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>

          <select
            value={mcapBand}
            onChange={(e) => { setMcapBand(e.target.value); setPage(1); }}
            className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs text-slate-200"
          >
            <option value="ALL">All MCap Bands</option>
            <option value="LARGE_CAP">Large Cap (&gt;₹20k Cr)</option>
            <option value="MID_CAP">Mid Cap (₹5k–20k Cr)</option>
            <option value="SMALL_CAP">Small Cap (₹500–5k Cr)</option>
            <option value="MICRO_CAP">Micro Cap (&lt;₹500 Cr)</option>
          </select>

          <select
            value={verdict}
            onChange={(e) => { setVerdict(e.target.value); setPage(1); }}
            className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs text-slate-200"
          >
            <option value="ALL">All Skeptic Verdicts</option>
            {(data?.verdicts || []).map((v) => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>

          <input
            type="number"
            placeholder="Min Score"
            value={minScore}
            onChange={(e) => { setMinScore(e.target.value); setPage(1); }}
            className="w-24 px-2 py-1 bg-[#070b12] border border-slate-700 rounded text-xs font-mono text-slate-200"
          />

          <input
            type="number"
            placeholder="Min Compl %"
            value={minComp}
            onChange={(e) => { setMinComp(e.target.value); setPage(1); }}
            className="w-28 px-2 py-1 bg-[#070b12] border border-slate-700 rounded text-xs font-mono text-slate-200"
          />

          <div className="relative">
            <Search size={12} className="absolute left-2.5 top-2 text-slate-500" />
            <input
              type="text"
              placeholder="Search symbol / name…"
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              className="pl-7 pr-2.5 py-1 w-44 bg-[#070b12] border border-slate-700 rounded text-xs text-slate-200"
            />
          </div>
        </div>
      </div>

      {/* Candidate Table */}
      <div className="nse-panel overflow-x-auto">
        <table className="w-full text-xs text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-[#070b12] text-[10px] uppercase text-slate-400">
              <th className="p-2.5 w-6"></th>
              <th className="p-2.5">Rank</th>
              <th className="p-2.5">Company</th>
              <th className="p-2.5">Sector / Band</th>
              <th className="p-2.5 text-right">MCap</th>
              <th className="p-2.5 text-right">Research Score</th>
              <th className="p-2.5 text-right">Completeness</th>
              <th className="p-2.5 text-center">Common / Win Match</th>
              <th className="p-2.5">Skeptic Verdict</th>
              <th className="p-2.5 text-right">Deep Dive</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {loading && !data?.items?.length ? (
              <tr><td colSpan={10} className="p-6 text-center text-slate-400">Loading current NSE candidate rankings…</td></tr>
            ) : !data?.items?.length ? (
              <tr><td colSpan={10} className="p-6 text-center text-slate-500">No candidates match these filters in {segment}.</td></tr>
            ) : (
              data.items.map((c) => {
                const open = expandedSym === c.symbol;
                return (
                  <React.Fragment key={c.symbol}>
                    <tr
                      onClick={() => setExpandedSym(open ? null : c.symbol)}
                      className="hover:bg-slate-800/35 cursor-pointer"
                    >
                      <td className="p-2.5 text-slate-400">
                        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                      </td>
                      <td className="p-2.5 font-mono text-slate-300">
                        #{c.overall_rank}
                        {c.rank_change_vs_prior != null && c.rank_change_vs_prior !== 0 && (
                          <span className={`ml-1 text-[9px] ${c.rank_change_vs_prior > 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {c.rank_change_vs_prior > 0 ? `▲${c.rank_change_vs_prior}` : `▼${Math.abs(c.rank_change_vs_prior)}`}
                          </span>
                        )}
                      </td>
                      <td className="p-2.5">
                        <div className="font-mono font-bold text-white">{c.symbol}</div>
                        <div className="text-[10px] text-slate-400 max-w-[200px] truncate">{c.legal_name}</div>
                      </td>
                      <td className="p-2.5">
                        <div className="text-[11px] text-slate-300 max-w-[155px] truncate">{c.sector}</div>
                        <div className="text-[9px] font-mono text-slate-500">{c.market_cap_band || 'UNCLASSIFIED'}</div>
                      </td>
                      <td className="p-2.5 text-right font-mono text-slate-200">{fmtCr(c.market_cap_cr)}</td>
                      <td className="p-2.5 text-right font-mono">
                        <span className="font-bold text-sky-300">{c.composite_score.toFixed(1)}</span>
                        <span className="text-slate-500">/100</span>
                      </td>
                      <td className="p-2.5 text-right font-mono text-slate-300">{c.data_completeness_pct.toFixed(0)}%</td>
                      <td className="p-2.5 text-center font-mono text-[10px]">
                        <span className={c.passes_common_screener ? 'text-emerald-400 font-semibold' : 'text-slate-500'}>
                          {c.passes_common_screener ? 'COMMON✓' : '—'}
                        </span>
                        <span className="mx-1 text-slate-600">/</span>
                        <span className="text-amber-300">{c.matched_winner_screeners_count} win</span>
                      </td>
                      <td className="p-2.5">
                        <span className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${verdictBadgeClass(c.skeptic_verdict)}`}>
                          {c.skeptic_verdict}
                        </span>
                      </td>
                      <td className="p-2.5 text-right">
                        <button
                          type="button"
                          onClick={(e) => { e.stopPropagation(); onOpenCompany(c.symbol); }}
                          className="px-2 py-1 rounded text-[10px] bg-sky-500/15 text-sky-300 border border-sky-500/30 hover:bg-sky-500/25"
                        >
                          Dossier <ExternalLink size={9} className="inline ml-0.5" />
                        </button>
                      </td>
                    </tr>

                    {open && (
                      <tr className="bg-[#06090f]">
                        <td colSpan={10} className="p-4">
                          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3 text-xs">
                            {/* 15 Dimension Scores */}
                            <div className="p-3 rounded border border-slate-800 bg-[#070b12] space-y-1.5">
                              <div className="text-[10px] font-bold uppercase text-sky-300 flex items-center gap-1">
                                <Sparkles size={11} /> 15-Dimension Score Breakdown
                              </div>
                              <div className="grid grid-cols-2 gap-1 text-[10px] font-mono">
                                {Object.entries(c.dimension_scores || {}).map(([k, v]) => (
                                  <div key={k} className="flex items-center justify-between px-1.5 py-0.5 rounded bg-slate-900/70">
                                    <span className="text-slate-400 truncate pr-1">{k.replace(/_/g, ' ')}</span>
                                    <span className={v == null ? 'text-slate-600' : v >= 70 ? 'text-emerald-300' : v >= 45 ? 'text-amber-300' : 'text-rose-300'}>
                                      {v == null ? 'N/A' : v.toFixed(0)}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            </div>

                            {/* Closest Analogues & Fundamentals */}
                            <div className="p-3 rounded border border-slate-800 bg-[#070b12] space-y-2">
                              <div className="text-[10px] font-bold uppercase text-emerald-300">
                                Closest Historical 5x+ Analogues &amp; Current PIT Snapshot
                              </div>
                              <div className="flex flex-wrap gap-1">
                                {(c.closest_historical_analogues || []).map((a) => (
                                  <button
                                    key={a.symbol}
                                    type="button"
                                    onClick={() => onOpenCompany(a.symbol)}
                                    className="px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-500/10 text-emerald-300 border border-emerald-500/25 hover:border-emerald-400"
                                  >
                                    {a.symbol} ({fmtMult(a.multiple_5y)} · sim {(a.similarity_score * 100).toFixed(0)}%)
                                  </button>
                                ))}
                              </div>
                              <div className="grid grid-cols-3 gap-1.5 font-mono text-[10px] pt-1">
                                <div><span className="text-slate-500 block">P/E</span><span className="text-slate-200">{fmtNum(c.pit_snapshot?.pe_ratio, 1)}</span></div>
                                <div><span className="text-slate-500 block">ROE %</span><span className="text-slate-200">{fmtPct(c.pit_snapshot?.roe_pct, 1, false)}</span></div>
                                <div><span className="text-slate-500 block">D/E</span><span className="text-slate-200">{fmtNum(c.pit_snapshot?.debt_to_equity, 2)}</span></div>
                                <div><span className="text-slate-500 block">Promoter %</span><span className="text-slate-200">{fmtPct(c.pit_snapshot?.promoter_pct, 1, false)}</span></div>
                                <div><span className="text-slate-500 block">Rev YoY</span><span className="text-slate-200">{fmtPct(c.pit_snapshot?.revenue_yoy_pct, 1)}</span></div>
                                <div><span className="text-slate-500 block">1Y RS vs N500</span><span className="text-slate-200">{fmtPct(c.price_context?.rs_1y_vs_nifty500_pct, 1)}</span></div>
                              </div>
                              {c.missing_data?.length > 0 && (
                                <div className="text-[10px] text-amber-300/80">
                                  Missing data (not penalized with zeros): {c.missing_data.slice(0, 6).join(', ')}
                                </div>
                              )}
                            </div>

                            {/* Skeptic Objections & Invalidation Triggers */}
                            <div className="p-3 rounded border border-slate-800 bg-[#070b12] space-y-2">
                              <div className="text-[10px] font-bold uppercase text-rose-300">
                                Skeptic Audit &amp; Thesis Invalidation Triggers
                              </div>
                              {(c.skeptic_report?.objections || []).length > 0 ? (
                                <ul className="text-[11px] text-rose-200/90 list-disc pl-4 space-y-0.5">
                                  {c.skeptic_report.objections.slice(0, 4).map((o: any, i: number) => (
                                    <li key={i}>{typeof o === 'string' ? o : o.reason || JSON.stringify(o)}</li>
                                  ))}
                                </ul>
                              ) : (
                                <div className="text-[11px] text-emerald-300">No hard Skeptic rejection triggers.</div>
                              )}
                              {c.invalidation_triggers?.length > 0 && (
                                <div className="pt-1 border-t border-slate-800">
                                  <div className="text-[10px] text-slate-400 font-semibold mb-0.5">What Would Break This Thesis:</div>
                                  <ul className="text-[10px] text-slate-300 list-disc pl-4 space-y-0.5">
                                    {c.invalidation_triggers.slice(0, 4).map((t, i) => (
                                      <li key={i}>{t}</li>
                                    ))}
                                  </ul>
                                </div>
                              )}
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })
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
