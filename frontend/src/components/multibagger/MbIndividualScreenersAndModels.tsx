import React, { useEffect, useState } from 'react';
import { AlertTriangle, BarChart3, Filter, Play, SlidersHorizontal } from 'lucide-react';
import {
  evaluateCustomMbScreener,
  type MbEditableRule,
  type MbScreenersResponse,
} from '../../lib/multibagger-api';
import { evidenceBadgeClass, fmtMult, fmtNum, fmtPct, verdictBadgeClass } from './mb-utils';

export const MbIndividualWinnerScreenersSection: React.FC<{
  screeners: MbScreenersResponse | null;
  onOpenCompany: (sym: string) => void;
  onFilterCandidatesByWinner: (sym: string) => void;
}> = ({ screeners, onOpenCompany, onFilterCandidatesByWinner }) => {
  const list = screeners?.individual_winner_screeners || [];
  const [selectedSym, setSelectedSym] = useState<string>('');
  const [editableRules, setEditableRules] = useState<MbEditableRule[]>([]);
  const [minMatchRatio, setMinMatchRatio] = useState<number>(0.7);
  const [customResult, setCustomResult] = useState<{
    rules_count: number;
    current_matches_count: number;
    current_matches: Array<Record<string, any>>;
  } | null>(null);
  const [evaluating, setEvaluating] = useState(false);

  const selected = list.find((s) => s.source_symbol === selectedSym) || list[0];

  useEffect(() => {
    if (!selected) return;
    if (!selectedSym && selected.source_symbol) setSelectedSym(selected.source_symbol);
    const rawRules = selected.rules?.rules || selected.rules?.editable_rules || [];
    const rulesArr: MbEditableRule[] = rawRules.map((r: any) => ({
      feature_key: r.feature_key,
      label: r.label || r.feature_key,
      min_val: r.min_val ?? null,
      max_val: r.max_val ?? null,
      enabled: r.enabled !== false,
    }));
    setEditableRules(rulesArr);
    setCustomResult(null);
  }, [selected?.model_id]);

  const handleRunCustom = async () => {
    setEvaluating(true);
    try {
      const res = await evaluateCustomMbScreener({
        rules: editableRules,
        min_match_ratio: minMatchRatio,
      });
      setCustomResult(res);
    } finally {
      setEvaluating(false);
    }
  };

  if (!list.length) {
    return <div className="nse-panel p-6 text-xs text-slate-400">Step 5A Per-Winner Individual Screeners have not been generated yet.</div>;
  }

  const bt = selected?.backtest?.window_a_2021_2026_leave_one_out || selected?.backtest || {};
  const bt17 = selected?.backtest?.earlier_oos_2017_2022 || null;

  return (
    <div className="space-y-4">
      <div className="nse-panel p-4">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
          <Filter size={14} className="text-amber-400" />
          Step 5A — Individual Historical Winner Screeners (Strictly PIT Pre-Rally Rules + Editable Sandbox)
        </h3>
        <p className="text-[11px] text-slate-400 mt-0.5">
          Each screener encodes ONLY that individual winner&apos;s own pre-rally PIT observables, backtested leave-one-out on the full NSE universe. Weak or low-sample screeners are flagged honestly.
        </p>
      </div>

      {/* Screener Selector Strip */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="nse-panel p-3 space-y-1.5 max-h-[540px] overflow-y-auto">
          <div className="text-[10px] font-bold uppercase text-slate-400 px-1 mb-1">
            Persisted Per-Winner Screeners ({list.length})
          </div>
          {list.map((s) => {
            const active = selected?.model_id === s.model_id;
            const b = s.backtest?.window_a_2021_2026_leave_one_out || s.backtest || {};
            return (
              <button
                key={s.model_id}
                type="button"
                onClick={() => setSelectedSym(s.source_symbol || '')}
                className={`w-full text-left p-2.5 rounded border transition-colors ${
                  active
                    ? 'bg-sky-500/15 border-sky-500/50'
                    : 'bg-[#070b12] border-slate-800 hover:border-slate-700'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-bold text-xs text-white">{s.source_symbol}</span>
                  <span className={`px-1.5 py-0.2 rounded text-[9px] font-mono border ${evidenceBadgeClass(s.validation_status)}`}>
                    {s.validation_status}
                  </span>
                </div>
                <div className="mt-1 flex items-center justify-between text-[10px] font-mono text-slate-400">
                  <span>Matches: {b.matches_count ?? 0}</span>
                  <span className="text-emerald-300">5x: {fmtPct(b.hit_rate_5x_pct, 1, false)}</span>
                  <span className="text-rose-400">Fail(&lt;1x): {b.failures_below_1x_count ?? 0}</span>
                </div>
              </button>
            );
          })}
        </div>

        {/* Selected Screener Backtest + Editable Rule Sandbox */}
        <div className="lg:col-span-2 space-y-4">
          {selected && (
            <>
              <div className="nse-panel p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h4 className="text-sm font-bold text-white font-mono">{selected.name}</h4>
                    <div className="text-[11px] text-slate-400">
                      Source Winner: <button type="button" onClick={() => onOpenCompany(selected.source_symbol || '')} className="text-sky-300 hover:underline font-mono">{selected.source_symbol}</button> · Version {selected.version}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className={`px-2 py-0.5 rounded text-[10px] font-mono border ${evidenceBadgeClass(selected.validation_status)}`}>
                      {selected.validation_status}
                    </span>
                    <button
                      type="button"
                      onClick={() => onFilterCandidatesByWinner(selected.source_symbol || '')}
                      className="px-2.5 py-1 rounded text-[11px] bg-sky-500/15 text-sky-300 border border-sky-500/30 hover:bg-sky-500/25"
                    >
                      View Current Matches →
                    </button>
                  </div>
                </div>

                {/* Failure Counts & Base Rate FIRST */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-xs">
                  <div className="bg-[#070b12] border border-slate-800 rounded p-2.5">
                    <div className="text-[9px] text-slate-500 uppercase">OOS Matches</div>
                    <div className="font-bold text-white mt-0.5">{bt.matches_count ?? 0}</div>
                    <div className="text-[9px] text-slate-500">Base 5x: {fmtPct(bt.universe_5x_base_rate_pct, 1, false)}</div>
                  </div>
                  <div className="bg-[#070b12] border border-rose-500/20 rounded p-2.5">
                    <div className="text-[9px] text-rose-400 uppercase">Failures (&lt;1x / &lt;0.5x)</div>
                    <div className="font-bold text-rose-300 mt-0.5">
                      {bt.failures_below_1x_count ?? 0} / {bt.capital_destruction_below_0_5x_count ?? 0}
                    </div>
                    <div className="text-[9px] text-slate-500">Avg DD: {bt.avg_max_drawdown_pct != null ? `${bt.avg_max_drawdown_pct.toFixed(1)}%` : '—'}</div>
                  </div>
                  <div className="bg-[#070b12] border border-emerald-500/20 rounded p-2.5">
                    <div className="text-[9px] text-emerald-400 uppercase">Hit Rate (5x / 3x / 2x)</div>
                    <div className="font-bold text-emerald-300 mt-0.5">
                      {fmtPct(bt.hit_rate_5x_pct, 1, false)} / {fmtPct(bt.hit_rate_3x_pct, 1, false)} / {fmtPct(bt.hit_rate_2x_pct, 1, false)}
                    </div>
                    <div className="text-[9px] text-slate-500">Lift vs Base: {fmtNum(bt.lift_vs_base_rate, 2)}x</div>
                  </div>
                  <div className="bg-[#070b12] border border-sky-500/20 rounded p-2.5">
                    <div className="text-[9px] text-sky-400 uppercase">Median 5Y vs Nifty 500</div>
                    <div className="font-bold text-white mt-0.5">
                      {fmtMult(bt.median_5y_multiple)} vs {fmtMult(bt.nifty_500_5y_multiple)}
                    </div>
                    <div className="text-[9px] text-slate-500">
                      Worst DD: {bt.worst_drawdown_pct != null ? `${bt.worst_drawdown_pct.toFixed(1)}%` : '—'}
                      {bt17 ? ` · 2017 OOS 5x: ${fmtPct(bt17.hit_rate_5x_pct, 1, false)}` : ''}
                    </div>
                  </div>
                </div>
              </div>

              {/* Editable Filter Sandbox */}
              <div className="nse-panel p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
                    <SlidersHorizontal size={13} className="text-sky-400" />
                    Editable Rule Threshold Sandbox (Test Live on Current NSE Mainboard)
                  </div>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-slate-400 flex items-center gap-1.5">
                      Min Match %
                      <input
                        type="number"
                        min={20}
                        max={100}
                        step={5}
                        value={Math.round(minMatchRatio * 100)}
                        onChange={(e) => setMinMatchRatio(Math.min(1, Math.max(0.2, Number(e.target.value) / 100)))}
                        className="w-16 px-1.5 py-0.5 rounded bg-[#070b12] border border-slate-700 font-mono text-white"
                      />
                    </label>
                    <button
                      type="button"
                      disabled={evaluating}
                      onClick={handleRunCustom}
                      className="px-3 py-1 rounded text-xs font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 hover:bg-emerald-500/30 disabled:opacity-50 flex items-center gap-1"
                    >
                      <Play size={11} /> {evaluating ? 'Evaluating…' : 'Run Editable Filter'}
                    </button>
                  </div>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-xs text-left border-collapse">
                    <thead>
                      <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                        <th className="py-1.5 pr-2">On</th>
                        <th className="py-1.5 px-2">PIT Feature</th>
                        <th className="py-1.5 px-2">Min Threshold</th>
                        <th className="py-1.5 pl-2">Max Threshold</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {editableRules.map((r, idx) => (
                        <tr key={r.feature_key}>
                          <td className="py-1.5 pr-2">
                            <input
                              type="checkbox"
                              checked={r.enabled}
                              onChange={(e) => {
                                const next = [...editableRules];
                                next[idx] = { ...r, enabled: e.target.checked };
                                setEditableRules(next);
                              }}
                            />
                          </td>
                          <td className="py-1.5 px-2 font-mono text-[11px] text-slate-200">{r.label || r.feature_key}</td>
                          <td className="py-1.5 px-2">
                            <input
                              type="number"
                              step="any"
                              value={r.min_val ?? ''}
                              placeholder="None"
                              onChange={(e) => {
                                const next = [...editableRules];
                                next[idx] = { ...r, min_val: e.target.value === '' ? null : Number(e.target.value) };
                                setEditableRules(next);
                              }}
                              className="w-28 px-2 py-0.5 rounded bg-[#070b12] border border-slate-700 font-mono text-[11px] text-white"
                            />
                          </td>
                          <td className="py-1.5 pl-2">
                            <input
                              type="number"
                              step="any"
                              value={r.max_val ?? ''}
                              placeholder="None"
                              onChange={(e) => {
                                const next = [...editableRules];
                                next[idx] = { ...r, max_val: e.target.value === '' ? null : Number(e.target.value) };
                                setEditableRules(next);
                              }}
                              className="w-28 px-2 py-0.5 rounded bg-[#070b12] border border-slate-700 font-mono text-[11px] text-white"
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {customResult && (
                  <div className="p-3 rounded border border-emerald-500/30 bg-emerald-500/5 space-y-2">
                    <div className="text-xs font-semibold text-emerald-300">
                      Live Sandbox Result: {customResult.current_matches_count} current Mainboard companies matched ({customResult.rules_count} active rules)
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {customResult.current_matches.slice(0, 25).map((m: any) => (
                        <button
                          key={m.symbol}
                          type="button"
                          onClick={() => onOpenCompany(m.symbol)}
                          className="px-2 py-1 rounded text-[10px] font-mono bg-[#070b12] border border-slate-700 text-slate-200 hover:border-sky-400"
                        >
                          <strong className="text-sky-300">{m.symbol}</strong> · {m.rule_match_pct}% · Score {m.composite_score?.toFixed?.(0)}
                          <span className={`ml-1 px-1 rounded border text-[9px] ${verdictBadgeClass(m.skeptic_verdict)}`}>{m.skeptic_verdict}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export const MbModelValidationSection: React.FC<{
  screeners: MbScreenersResponse | null;
}> = ({ screeners }) => {
  if (!screeners) {
    return <div className="nse-panel p-6 text-xs text-slate-400">Model &amp; validation results are not available yet.</div>;
  }
  const gov = screeners.chronological_split_governance || {};
  const comps = screeners.model_comparisons_oos || [];
  const featImp = screeners.trained_feature_importances || {};

  return (
    <div className="space-y-4">
      {/* Split Governance & Overlap Disclosure */}
      <div className="nse-panel p-4 border-amber-500/30 bg-amber-500/5 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-amber-300 flex items-center gap-1.5">
            <AlertTriangle size={14} />
            Chronological Split Governance &amp; Out-of-Sample Model Reality Check
          </h3>
          <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-amber-500/20 text-amber-200 border border-amber-500/40">
            {screeners.overall_ranking_label}
          </span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-[11px]">
          <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
            <div className="text-[10px] text-slate-500 uppercase">Training Window</div>
            <div className="font-mono text-slate-200 mt-0.5">
              {gov.train_era || 'EARLIER_5Y_2017_2022'} ({gov.train_companies ?? '—'} cos · {gov.train_base_rate_pct ?? '—'}% base)
            </div>
          </div>
          <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
            <div className="text-[10px] text-slate-500 uppercase">Out-of-Sample Test Window</div>
            <div className="font-mono text-slate-200 mt-0.5">
              {gov.oos_test_era || 'WINDOW_A_2021_TO_2026_EXACT_5Y'} ({gov.oos_test_companies ?? '—'} cos · {gov.oos_test_base_rate_pct ?? '—'}% base)
            </div>
          </div>
          <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
            <div className="text-[10px] text-slate-500 uppercase">Calendar Overlap Disclosure</div>
            <div className="text-amber-300/90 mt-0.5">{gov.overlap_disclosure || '2021 calendar year overlaps between 2017–2022 exit and 2021–2026 entry; disclosed transparently.'}</div>
          </div>
        </div>
      </div>

      {/* Model Comparison Table — FAILURE COUNTS, DRAWDOWN, BASE RATE & NIFTY 500 FIRST! */}
      <div className="nse-panel p-4 overflow-x-auto">
        <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-3 flex items-center gap-1.5">
          <BarChart3 size={14} className="text-sky-400" />
          Out-of-Sample Backtest Benchmarks — Failures, Drawdowns, Base Rate &amp; Nifty 500 Comparison
        </h4>
        <table className="w-full text-xs text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-[#070b12] text-[10px] uppercase text-slate-400">
              <th className="p-2.5">Model / Baseline</th>
              <th className="p-2.5 text-right">Top Decile N</th>
              <th className="p-2.5 text-right text-rose-400">Failures (&lt;1x)</th>
              <th className="p-2.5 text-right text-rose-400">Cap Dest (&lt;0.5x)</th>
              <th className="p-2.5 text-right text-rose-300">Avg Max DD</th>
              <th className="p-2.5 text-right">5x Hit % (Base)</th>
              <th className="p-2.5 text-right">Lift vs Base</th>
              <th className="p-2.5 text-right">Med 5Y / N500</th>
              <th className="p-2.5 text-right">ROC-AUC</th>
              <th className="p-2.5 text-right">PR-AUC</th>
              <th className="p-2.5 text-right">Brier</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
            {comps.map((m: any, idx: number) => (
              <tr key={idx} className="hover:bg-slate-800/30">
                <td className="p-2.5 font-sans font-semibold text-white">
                  {m.model_name || m.name}
                  {m.validation_status && (
                    <span className={`ml-2 px-1.5 py-0.2 rounded text-[9px] font-mono border ${evidenceBadgeClass(m.validation_status)}`}>
                      {m.validation_status}
                    </span>
                  )}
                </td>
                <td className="p-2.5 text-right text-slate-300">{m.top_decile_size ?? m.oos_universe_size ?? '—'}</td>
                <td className="p-2.5 text-right text-rose-400 font-bold">{m.top_decile_failures_below_1x ?? '—'}</td>
                <td className="p-2.5 text-right text-rose-400">{m.top_decile_capital_destruction ?? '—'}</td>
                <td className="p-2.5 text-right text-rose-300">
                  {m.top_decile_avg_max_drawdown_pct != null ? `${m.top_decile_avg_max_drawdown_pct.toFixed(1)}%` : '—'}
                </td>
                <td className="p-2.5 text-right text-emerald-300">
                  {m.top_decile_5x_hit_rate_pct != null ? `${m.top_decile_5x_hit_rate_pct.toFixed(1)}%` : '—'}
                  {m.oos_5x_base_rate_pct != null && (
                    <span className="text-slate-500"> ({m.oos_5x_base_rate_pct.toFixed(1)}%)</span>
                  )}
                </td>
                <td className="p-2.5 text-right text-amber-300">
                  {m.lift_over_random != null ? `${m.lift_over_random.toFixed(2)}x` : '—'}
                </td>
                <td className="p-2.5 text-right text-sky-300">
                  {fmtMult(m.top_decile_median_5y_multiple)} / {fmtMult(m.nifty_500_5y_multiple)}
                </td>
                <td className="p-2.5 text-right text-slate-200">{m.roc_auc != null ? m.roc_auc.toFixed(3) : '—'}</td>
                <td className="p-2.5 text-right text-slate-200">{m.pr_auc != null ? m.pr_auc.toFixed(3) : '—'}</td>
                <td className="p-2.5 text-right text-slate-400">{m.brier_score != null ? m.brier_score.toFixed(3) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Feature Importances */}
      {Object.keys(featImp).length > 0 && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {Object.entries(featImp).map(([mName, impDict]) => {
            const sortedPairs = Object.entries(impDict || {})
              .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
              .slice(0, 12);
            return (
              <div key={mName} className="nse-panel p-4 space-y-2">
                <div className="text-xs font-bold uppercase text-slate-200">{mName} — Top PIT Feature Weights / Importances</div>
                <div className="space-y-1.5">
                  {sortedPairs.map(([fKey, fVal]) => (
                    <div key={fKey} className="flex items-center justify-between text-[11px] font-mono bg-[#070b12] border border-slate-800 rounded px-2 py-1">
                      <span className="text-slate-300 truncate pr-2">{fKey}</span>
                      <span className="text-sky-300 font-semibold">{fmtNum(fVal, 4)}</span>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
