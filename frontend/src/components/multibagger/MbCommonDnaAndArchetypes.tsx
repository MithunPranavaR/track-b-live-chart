import React, { useState } from 'react';
import { ChevronDown, ChevronRight, Dna, Layers } from 'lucide-react';
import type { MbCommonDnaResponse } from '../../lib/multibagger-api';
import { evidenceBadgeClass, fmtMult, fmtNum, fmtPct } from './mb-utils';

export const MbCommonDnaSection: React.FC<{
  dna: MbCommonDnaResponse | null;
  onOpenCompany: (sym: string) => void;
}> = ({ dna, onOpenCompany }) => {
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [catFilter, setCatFilter] = useState<string>('ALL');

  if (!dna || dna.status === 'NOT_RUN') {
    return <div className="nse-panel p-6 text-xs text-slate-400">Common Multibagger DNA analysis has not been run yet.</div>;
  }

  const cats = Array.from(new Set(dna.feature_lift_table.map((r) => r.family))).sort();
  const rows = dna.feature_lift_table.filter((r) => catFilter === 'ALL' || r.family === catFilter);

  return (
    <div className="space-y-4">
      <div className="nse-panel p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
            <Dna size={14} className="text-emerald-400" />
            Common Multibagger DNA — Unique-Company Winner vs Non-Winner Lift Table
          </h3>
          <p className="text-[11px] text-slate-400 mt-0.5">
            {dna.winners_count} unique 5x+ winners vs {dna.controls_count} non-winners (incl. flat, 2x–3x, failed 5x rallies, capital destruction &amp; delisted).
            BH-FDR adjusted q-values + Cliff&apos;s delta + independent 2017–2022 era consistency. <strong className="text-sky-300">Click any row to inspect supporting winners &amp; lacking non-winners.</strong>
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={catFilter}
            onChange={(e) => setCatFilter(e.target.value)}
            className="bg-[#070b12] border border-slate-700 rounded px-2.5 py-1 text-xs text-slate-200"
          >
            <option value="ALL">All Families ({dna.feature_lift_table.length})</option>
            {cats.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="nse-panel overflow-x-auto">
        <table className="w-full text-xs text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-[#070b12] text-[10px] uppercase text-slate-400">
              <th className="p-2.5 w-6"></th>
              <th className="p-2.5">Pre-Rally Characteristic</th>
              <th className="p-2.5">Family</th>
              <th className="p-2.5 text-right">Win / Non-Win N</th>
              <th className="p-2.5 text-right">Winner Med</th>
              <th className="p-2.5 text-right">Non-Win Med</th>
              <th className="p-2.5 text-right">2021 Lift</th>
              <th className="p-2.5 text-right">2017 Lift</th>
              <th className="p-2.5 text-right">Cliff&apos;s δ</th>
              <th className="p-2.5 text-right">BH-FDR q</th>
              <th className="p-2.5">Evidence Tier</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {rows.map((r) => {
              const isOpen = expandedKey === r.feature_key;
              return (
                <React.Fragment key={r.feature_key}>
                  <tr
                    onClick={() => setExpandedKey(isOpen ? null : r.feature_key)}
                    className="hover:bg-slate-800/40 cursor-pointer"
                  >
                    <td className="p-2.5 text-slate-400">
                      {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                    </td>
                    <td className="p-2.5 font-medium text-slate-100">
                      {r.label}
                      {r.empirical_direction && (
                        <div className="text-[10px] font-mono text-slate-500">
                          {r.empirical_direction} · Win {r.winner_pass_pct ?? '—'}% vs Non-Win {r.non_winner_pass_pct ?? '—'}%
                        </div>
                      )}
                    </td>
                    <td className="p-2.5 text-[10px] font-mono text-slate-400">{r.family}</td>
                    <td className="p-2.5 text-right font-mono text-slate-300">{r.n_winners_2021} / {r.n_non_winners_2021}</td>
                    <td className="p-2.5 text-right font-mono text-emerald-300">{fmtNum(r.winner_median)}</td>
                    <td className="p-2.5 text-right font-mono text-slate-300">{fmtNum(r.non_winner_median)}</td>
                    <td className="p-2.5 text-right font-mono font-bold text-amber-300">
                      {r.lift_ratio != null ? `${r.lift_ratio.toFixed(2)}x` : '—'}
                    </td>
                    <td className="p-2.5 text-right font-mono text-sky-300">
                      {r.oos_2017_lift_ratio != null ? `${r.oos_2017_lift_ratio.toFixed(2)}x` : '—'}
                    </td>
                    <td className="p-2.5 text-right font-mono text-sky-300">{fmtNum(r.cliffs_delta, 3)}</td>
                    <td className="p-2.5 text-right font-mono text-slate-200">{r.bh_fdr_q != null ? r.bh_fdr_q.toFixed(4) : '—'}</td>
                    <td className="p-2.5">
                      <span className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${evidenceBadgeClass(r.evidence_tier || r.status)}`}>
                        {r.evidence_tier || r.status}
                      </span>
                    </td>
                  </tr>
                  {isOpen && (
                    <tr className="bg-[#06090f]">
                      <td colSpan={11} className="p-3.5">
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                          <div className="p-3 rounded border border-emerald-500/20 bg-emerald-500/5">
                            <div className="text-[11px] font-semibold text-emerald-300 mb-2">
                              Supporting Historical 5x+ Winners ({r.supporting_winners?.length || 0} shown)
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {(r.supporting_winners || []).map((w) => (
                                <button
                                  key={w.symbol}
                                  type="button"
                                  onClick={(e) => { e.stopPropagation(); onOpenCompany(w.symbol); }}
                                  className="px-2 py-1 rounded text-[10px] font-mono bg-[#070b12] border border-emerald-500/30 text-emerald-200 hover:border-emerald-400"
                                >
                                  <strong>{w.symbol}</strong> · val={fmtNum(w.metric_value)} · {fmtMult(w.terminal_5y_multiple)}
                                </button>
                              ))}
                            </div>
                          </div>
                          <div className="p-3 rounded border border-rose-500/20 bg-rose-500/5">
                            <div className="text-[11px] font-semibold text-rose-300 mb-2">
                              Lacking Non-Winner Controls ({r.lacking_non_winners?.length || 0} shown)
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {(r.lacking_non_winners || []).map((c) => (
                                <button
                                  key={c.symbol}
                                  type="button"
                                  onClick={(e) => { e.stopPropagation(); onOpenCompany(c.symbol); }}
                                  className="px-2 py-1 rounded text-[10px] font-mono bg-[#070b12] border border-rose-500/30 text-rose-200 hover:border-rose-400"
                                >
                                  <strong>{c.symbol}</strong> · val={fmtNum(c.metric_value)} · {fmtMult(c.terminal_5y_multiple)}
                                </button>
                              ))}
                            </div>
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export const MbArchetypeResearchSection: React.FC<{
  dna: MbCommonDnaResponse | null;
  onOpenCompany: (sym: string) => void;
}> = ({ dna, onOpenCompany }) => {
  const arches = dna?.empirical_archetypes || [];
  if (!arches.length) {
    return <div className="nse-panel p-6 text-xs text-slate-400">Empirical archetypes have not been computed yet.</div>;
  }

  return (
    <div className="space-y-4">
      <div className="nse-panel p-4">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
          <Layers size={14} className="text-amber-400" />
          Empirical Multibagger Archetypes — Hit Rates, Failure Counts &amp; Two-Era Lift vs Base Rate
        </h3>
        <p className="text-[11px] text-slate-400 mt-0.5">
          Every archetype is evaluated on unique historical companies using strictly PIT pre-rally entry features across BOTH 2021–2026 and 2017–2022, reporting failures alongside winners.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {arches.map((a) => (
          <div key={a.archetype_id} className="nse-panel p-4 space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="text-xs font-bold text-white">{a.name}</div>
                <div className="text-[11px] text-slate-400 mt-0.5">{a.description}</div>
              </div>
              <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30 shrink-0">
                2021 Lift: {a.window_a_lift_vs_base_rate != null ? `${a.window_a_lift_vs_base_rate.toFixed(2)}x` : '—'}
              </span>
            </div>

            <div className="grid grid-cols-5 gap-2 text-center font-mono">
              <div className="bg-[#070b12] border border-slate-800 rounded p-2">
                <div className="text-[9px] text-slate-500">Matched</div>
                <div className="text-xs font-bold text-white">{a.window_a_matched_companies}</div>
              </div>
              <div className="bg-[#070b12] border border-slate-800 rounded p-2">
                <div className="text-[9px] text-slate-500">5x Hit %</div>
                <div className="text-xs font-bold text-emerald-400">{fmtPct(a.window_a_hit_rate_5x_pct, 1, false)}</div>
              </div>
              <div className="bg-[#070b12] border border-slate-800 rounded p-2">
                <div className="text-[9px] text-slate-500">2x Hit %</div>
                <div className="text-xs font-bold text-sky-300">{fmtPct(a.window_a_hit_rate_2x_pct, 1, false)}</div>
              </div>
              <div className="bg-[#070b12] border border-slate-800 rounded p-2">
                <div className="text-[9px] text-slate-500">Fail (&lt;1x)</div>
                <div className="text-xs font-bold text-rose-400">{a.window_a_failures_below_1x}</div>
              </div>
              <div className="bg-[#070b12] border border-slate-800 rounded p-2">
                <div className="text-[9px] text-slate-500">2017 Lift</div>
                <div className="text-xs font-bold text-amber-300">
                  {a.oos_2017_lift_vs_base_rate != null ? `${a.oos_2017_lift_vs_base_rate.toFixed(2)}x` : '—'}
                </div>
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="text-[10px] uppercase text-emerald-400 font-semibold">
                Supporting Historical 5x+ Winners ({a.window_a_winners_5x} total)
              </div>
              <div className="flex flex-wrap gap-1">
                {(a.supporting_winners || []).slice(0, 12).map((w) => (
                  <button
                    key={w.symbol}
                    type="button"
                    onClick={() => onOpenCompany(w.symbol)}
                    className="px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-500/10 text-emerald-300 border border-emerald-500/25 hover:border-emerald-400"
                  >
                    {w.symbol} ({fmtMult(w.terminal_5y_multiple)})
                  </button>
                ))}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
