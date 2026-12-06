import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, BarChart2, Filter, Play, ShieldAlert, Sliders } from 'lucide-react';
import { getNseSwingRejectionFunnel, runNseSwingSensitivityAudit } from '../../lib/nse-swing-api';
import type { RejectionFunnelResponse, SensitivityAuditResponse } from '../../types/nse-swing';

interface Props {
  runId: string;
  onInspectStock: (symbol: string) => void;
}

export const RejectionFunnelPanel: React.FC<Props> = ({ runId, onInspectStock }) => {
  const [funnel, setFunnel] = useState<RejectionFunnelResponse | null>(null);
  const [sensitivity, setSensitivity] = useState<SensitivityAuditResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [sensLoading, setSensLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    if (!runId) return;
    const seq = ++seqRef.current;
    setLoading(true);
    setErr(null);
    setSensitivity(null);
    getNseSwingRejectionFunnel(runId)
      .then((res) => {
        if (seq === seqRef.current) setFunnel(res);
      })
      .catch((e: any) => {
        if (seq === seqRef.current) setErr(e?.message || 'Failed loading rejection funnel.');
      })
      .finally(() => {
        if (seq === seqRef.current) setLoading(false);
      });
  }, [runId]);

  const handleRunSensitivity = async () => {
    if (!runId) return;
    setSensLoading(true);
    try {
      const res = await runNseSwingSensitivityAudit(runId);
      setSensitivity(res);
    } catch (e: any) {
      setErr(e?.message || 'Sensitivity audit failed.');
    } finally {
      setSensLoading(false);
    }
  };

  if (loading) {
    return <div className="p-6 text-center text-xs font-mono text-slate-400">Computing 15-bucket rejection funnel &amp; 11-stage waterfall...</div>;
  }
  if (err) {
    return <div className="p-4 rounded bg-rose-500/15 border border-rose-500/40 text-xs text-rose-200 font-mono">{err}</div>;
  }
  if (!funnel) {
    return <div className="p-6 text-center text-xs text-slate-400">Select or run a scan to inspect its rejection funnel.</div>;
  }

  return (
    <div className="space-y-4 text-xs">
      {/* Top Summary Strip */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 font-mono">
        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">UNIVERSE EVALUATED</div>
          <div className="text-lg font-bold text-white mt-0.5">{funnel.universe_total_stocks}</div>
          <div className="text-[10px] text-slate-400">Scan {funnel.trade_date}</div>
        </div>
        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">UNIQUE EXCLUDED STOCKS</div>
          <div className="text-lg font-bold text-rose-400 mt-0.5">{funnel.unique_excluded_stocks}</div>
          <div className="text-[10px] text-slate-400">REJECTED + BLOCKED + INCOMPLETE + NO_SETUP</div>
        </div>
        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">TOTAL FAILED RULE EVALUATIONS</div>
          <div className="text-lg font-bold text-amber-300 mt-0.5">{funnel.total_failed_rule_evaluations}</div>
          <div className="text-[10px] text-slate-400">A stock often fails multiple gates simultaneously</div>
        </div>
        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">PROVISIONAL / CLEARED</div>
          <div className="text-lg font-bold text-sky-300 mt-0.5">
            {funnel.state_counts?.PROVISIONAL_CANDIDATE ?? 0} / {(funnel.state_counts?.ENTRY_READY ?? 0) + (funnel.state_counts?.TRADE_CANDIDATE ?? 0)}
          </div>
          <div className="text-[10px] text-slate-400">Cleared plans withheld if corporate feeds incomplete</div>
        </div>
      </div>

      {/* 11-Stage Conditional Pass-Rate Waterfall */}
      <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <h3 className="text-xs font-bold uppercase text-sky-400 flex items-center gap-1.5">
          <Filter size={13} aria-hidden="true" focusable="false" />
          <span>11-Stage Conditional Pass-Rate Waterfall</span>
        </h3>
        <div className="space-y-1.5 font-mono">
          {funnel.waterfall_stages.map((st) => (
            <div key={st.stage} className="p-2 rounded bg-[#070b12] border border-slate-800/80 space-y-1">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <span className="text-slate-200 font-bold">
                  {st.stage}. {st.stage_name}
                </span>
                <span className="text-slate-300">
                  Pass <strong className="text-emerald-300">{st.passing_count}</strong> / {st.entering_count} (
                  <strong className="text-sky-300">{st.stage_pass_rate_pct}%</strong> stage · {st.cumulative_pass_rate_pct}% cum)
                  {st.dropped_count > 0 && <span className="text-rose-400 ml-2">-{st.dropped_count} dropped</span>}
                </span>
              </div>
              <div className="h-1.5 w-full bg-slate-800 rounded overflow-hidden">
                <div
                  className="h-full bg-gradient-to-r from-sky-500 to-emerald-400"
                  style={{ width: `${Math.max(1, st.cumulative_pass_rate_pct)}%` }}
                />
              </div>
              <div className="flex flex-wrap justify-between text-[10px] text-slate-400">
                <span>{st.criteria}</span>
                {st.sample_dropped_symbols.length > 0 && (
                  <span>Sample dropped: {st.sample_dropped_symbols.join(', ')}</span>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* 15-Bucket Failure Breakdown */}
      <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
        <h3 className="text-xs font-bold uppercase text-rose-400 flex items-center gap-1.5">
          <ShieldAlert size={13} aria-hidden="true" focusable="false" />
          <span>15-Bucket Rule Failure Breakdown (Unique Failing Stocks vs Total Rule Failures)</span>
        </h3>
        <div className="overflow-x-auto">
          <table className="w-full text-[11px] font-mono">
            <thead>
              <tr className="text-slate-400 border-b border-slate-800 text-left">
                <th className="py-1.5 px-2">Failure Category</th>
                <th className="py-1.5 px-2">Rules</th>
                <th className="py-1.5 px-2 text-right">Unique Fail</th>
                <th className="py-1.5 px-2 text-right">Rule Fails</th>
                <th className="py-1.5 px-2 text-right">Pass Rate</th>
                <th className="py-1.5 px-2">Sample Failing Stocks (Measured)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {funnel.failure_buckets.map((b) => (
                <tr key={b.bucket_id} className="hover:bg-slate-800/30">
                  <td className="py-1.5 px-2 text-slate-200 font-sans font-medium">{b.label}</td>
                  <td className="py-1.5 px-2 text-slate-400">{b.rule_ids.join(', ')}</td>
                  <td className="py-1.5 px-2 text-right font-bold text-rose-300">{b.unique_failing_stocks}</td>
                  <td className="py-1.5 px-2 text-right text-amber-300">{b.total_rule_failures}</td>
                  <td className="py-1.5 px-2 text-right text-emerald-300">{b.pass_rate_pct}%</td>
                  <td className="py-1.5 px-2">
                    <div className="flex flex-wrap gap-1">
                      {b.sample_symbols.slice(0, 4).map((s) => (
                        <button
                          key={s.symbol}
                          type="button"
                          onClick={() => onInspectStock(s.symbol)}
                          className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-sky-500/20 text-sky-300 border border-slate-700 text-[10px]"
                        >
                          <span>{s.symbol} ({s.observed_value ?? s.state})</span>
                        </button>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Pairwise Intersections & Near-Miss Diagnostics */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
          <h3 className="text-xs font-bold uppercase text-amber-300 flex items-center gap-1.5">
            <BarChart2 size={13} aria-hidden="true" focusable="false" />
            <span>Top Co-Occurring Failure Pairs (Excl. ELIG-009)</span>
          </h3>
          <div className="space-y-1 font-mono text-[11px]">
            {funnel.pairwise_intersections.map((p) => (
              <div key={`${p.rule_a}-${p.rule_b}`} className="flex items-center justify-between p-1.5 rounded bg-[#070b12] border border-slate-800/70">
                <span className="text-slate-200">{p.rule_a} + {p.rule_b}</span>
                <span className="text-amber-300 font-bold">{p.co_occurring_stocks} stocks ({p.pct_of_universe}%)</span>
              </div>
            ))}
          </div>
        </div>

        <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
          <h3 className="text-xs font-bold uppercase text-emerald-300">Near-Miss Stocks (&lt;=3 Technical Fails)</h3>
          <div className="space-y-1.5 max-h-80 overflow-y-auto pr-1">
            {funnel.near_miss_diagnostics.map((nm) => (
              <div key={nm.symbol} className="p-2 rounded bg-[#070b12] border border-slate-800 space-y-1 font-mono text-[11px]">
                <div className="flex items-center justify-between">
                  <div>
                    <span className="font-bold text-white">{nm.symbol}</span>
                    <span className="ml-2 text-slate-400">{nm.state} · Score {nm.ranking_score.toFixed(1)}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => onInspectStock(nm.symbol)}
                    className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 text-[10px]"
                  >
                    <span>Inspect</span>
                  </button>
                </div>
                <div className="flex flex-wrap gap-1 text-[10px]">
                  <span className={nm.hard_eligibility_passed ? 'text-emerald-400' : 'text-rose-400'}>Elig: {nm.hard_eligibility_passed ? 'PASS' : 'FAIL'}</span>
                  <span>·</span>
                  <span className={nm.technical_setup_passed ? 'text-emerald-400' : 'text-rose-400'}>Setup: {nm.technical_setup_passed ? 'PASS' : 'FAIL'}</span>
                  <span>·</span>
                  <span className={nm.risk_execution_passed ? 'text-emerald-400' : 'text-rose-400'}>Risk: {nm.risk_execution_passed ? 'PASS' : 'FAIL'}</span>
                  <span>·</span>
                  <span className={nm.corporate_clearance_passed ? 'text-emerald-400' : 'text-amber-300'}>Corp: {nm.corporate_clearance_passed ? 'PASS' : 'BLOCK/PROV'}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Non-Destructive Sensitivity Audit */}
      <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-xs font-bold uppercase text-indigo-300 flex items-center gap-1.5">
              <Sliders size={13} aria-hidden="true" focusable="false" />
              <span>Non-Destructive Threshold Sensitivity Audit</span>
            </h3>
            <p className="text-[11px] text-slate-400">Counterfactual filter diagnostic — NEVER mutates YAML config, holdout data, or production rules.</p>
          </div>
          <button
            type="button"
            onClick={handleRunSensitivity}
            disabled={sensLoading}
            className="px-3 py-1.5 rounded bg-indigo-600 hover:bg-indigo-500 text-white font-mono text-xs font-bold flex items-center gap-1.5"
          >
            <Play size={12} aria-hidden="true" focusable="false" />
            <span>{sensLoading ? 'Running Audit...' : 'Run Non-Destructive Sensitivity Audit'}</span>
          </button>
        </div>

        {sensitivity && (
          <div className="space-y-2.5">
            <div className="p-2.5 rounded bg-amber-500/15 border border-amber-500/40 text-amber-200 font-mono text-[11px] flex items-center gap-2">
              <AlertTriangle size={14} aria-hidden="true" focusable="false" className="shrink-0" />
              <span>{sensitivity.warning} (Config Hash: {sensitivity.production_config_hash.slice(0, 12)})</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-[11px] font-mono">
                <thead>
                  <tr className="text-slate-400 border-b border-slate-800 text-left">
                    <th className="py-1.5 px-2">Scenario</th>
                    <th className="py-1.5 px-2">Counterfactual Relaxation</th>
                    <th className="py-1.5 px-2 text-right">Baseline</th>
                    <th className="py-1.5 px-2 text-right">Counterfactual</th>
                    <th className="py-1.5 px-2 text-right">Delta</th>
                    <th className="py-1.5 px-2">Newly Passing Symbols</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {sensitivity.scenarios.map((sc) => (
                    <tr key={sc.scenario_id}>
                      <td className="py-1.5 px-2 text-slate-200 font-sans font-semibold">{sc.title}</td>
                      <td className="py-1.5 px-2 text-slate-400 font-sans">{sc.counterfactual_change}</td>
                      <td className="py-1.5 px-2 text-right text-slate-300">{sc.baseline_pass_count}</td>
                      <td className="py-1.5 px-2 text-right font-bold text-sky-300">{sc.counterfactual_pass_count}</td>
                      <td className="py-1.5 px-2 text-right font-bold text-emerald-300">+{sc.delta_count}</td>
                      <td className="py-1.5 px-2 text-slate-300">
                        {sc.newly_passing_symbols.length > 0 ? sc.newly_passing_symbols.slice(0, 8).join(', ') : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

