import React, { useEffect, useMemo, useState } from 'react';
import { Activity, AlertTriangle, BarChart3, CheckCircle2, ClipboardCheck, Database, Layers, RefreshCw, ShieldAlert, TrendingUp } from 'lucide-react';
import {
  getQuantLabCostDrag,
  getQuantLabDeciles,
  getQuantLabDeliveryCoverage,
  getQuantLabForwardLog,
  getQuantLabHypotheses,
  getQuantLabOverview,
  getQuantLabParityAudit,
  getQuantLabRegimeMatrix,
  getQuantLabTrackDIntegrity,
  getQuantLabTrackESwing,
  postQuantLabSnapshotForwardLog,
} from '../../lib/nse-swing-api';
import type {
  QuantCostDragMatrix,
  QuantDecileRow,
  QuantDeliveryCoverageResponse,
  QuantForwardLogRow,
  QuantHypothesisItem,
  QuantLabOverview,
  QuantParityAudit,
  QuantRegimeRow,
  QuantTrackDIntegrityResponse,
  QuantTrackESwingResponse,
  TrackESwingExperimentSummary,
} from '../../types/nse-swing';

type LabSection = 'deciles' | 'regime' | 'cost_drag' | 'hypotheses' | 'forward_log' | 'delivery_trust' | 'track_d' | 'track_e';

const fmtPct = (v: number | null | undefined, digits = 2) => {
  if (v == null || Number.isNaN(v)) return '—';
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%`;
};

const verdictBadge = (verdict: string) => {
  switch (verdict) {
    case 'PASS_DISCOVERY_AWAITING_FORWARD':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35';
    case 'INVERTED_SIGNAL_CONTRARIAN':
      return 'bg-purple-500/15 text-purple-300 border-purple-500/35';
    case 'GROSS_RANKING_KILLED_BY_COSTS':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/35';
    case 'DATA_INSUFFICIENT':
      return 'bg-slate-800 text-slate-300 border-slate-700';
    default:
      return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
  }
};

const prettyVerdict = (v: string) => {
  switch (v) {
    case 'PASS_DISCOVERY_AWAITING_FORWARD':
      return 'PASS DISCOVERY (AWAIT FWD)';
    case 'INVERTED_SIGNAL_CONTRARIAN':
      return 'INVERTED (CONTRARIAN)';
    case 'GROSS_RANKING_KILLED_BY_COSTS':
      return 'KILLED BY COSTS';
    case 'DATA_INSUFFICIENT':
      return 'DATA LIMITED';
    case 'NO_EDGE_AFTER_COSTS':
      return 'NO EDGE NET';
    default:
      return v;
  }
};

export const QuantResearchLabPanel: React.FC = () => {
  const [section, setSection] = useState<LabSection>('deciles');
  const [horizon, setHorizon] = useState<1 | 3 | 5>(5);
  const [entryBasis, setEntryBasis] = useState<'CLOSE_TO_CLOSE' | 'NEXT_OPEN_TO_CLOSE'>('CLOSE_TO_CLOSE');
  const [groupFilter, setGroupFilter] = useState<string>('ALL');
  const [expandedCode, setExpandedCode] = useState<string | null>('H01_PROD_SCORE_90PT_TECH');

  const [overview, setOverview] = useState<QuantLabOverview | null>(null);
  const [deciles, setDeciles] = useState<QuantDecileRow[]>([]);
  const [regimeRows, setRegimeRows] = useState<QuantRegimeRow[]>([]);
  const [regimeNote, setRegimeNote] = useState<string>('');
  const [costDrag, setCostDrag] = useState<QuantCostDragMatrix | null>(null);
  const [hypotheses, setHypotheses] = useState<QuantHypothesisItem[]>([]);
  const [parity, setParity] = useState<QuantParityAudit | null>(null);
  const [deliveryCov, setDeliveryCov] = useState<QuantDeliveryCoverageResponse | null>(null);
  const [trackD, setTrackD] = useState<QuantTrackDIntegrityResponse | null>(null);
  const [showAllPitRows, setShowAllPitRows] = useState(false);
  const [trackE, setTrackE] = useState<QuantTrackESwingResponse | null>(null);
  const [selectedTrackEExpId, setSelectedTrackEExpId] = useState<string | null>(null);
  const [trackETierFilter, setTrackETierFilter] = useState<string>('ALL');
  const [trackECostFilter, setTrackECostFilter] = useState<string>('ALL');

  const [fwdRows, setFwdRows] = useState<QuantForwardLogRow[]>([]);
  const [fwdTotal, setFwdTotal] = useState(0);
  const [fwdPage, setFwdPage] = useState(1);
  const [fwdDecile, setFwdDecile] = useState<number | null>(null);
  const [snapshotting, setSnapshotting] = useState(false);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    Promise.all([
      getQuantLabOverview(),
      getQuantLabDeciles(horizon, entryBasis, groupFilter),
    ])
      .then(([ov, dec]) => {
        if (!active) return;
        setOverview(ov);
        setDeciles(dec.rows || []);
      })
      .catch((e) => {
        if (!active) return;
        setError(e?.message || 'Failed loading Quantitative Research Lab');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [horizon, entryBasis, groupFilter]);

  useEffect(() => {
    if (section === 'regime' && regimeRows.length === 0) {
      getQuantLabRegimeMatrix()
        .then((r) => {
          setRegimeRows(r.rows || []);
          setRegimeNote(r.india_vix_note || '');
        })
        .catch(() => {});
    } else if (section === 'cost_drag' && !costDrag) {
      getQuantLabCostDrag().then(setCostDrag).catch(() => {});
    } else if (section === 'hypotheses' && hypotheses.length === 0) {
      getQuantLabHypotheses().then((r) => setHypotheses(r.rows || [])).catch(() => {});
    } else if (section === 'forward_log') {
      getQuantLabForwardLog({ decile: fwdDecile, page: fwdPage, pageSize: 20 })
        .then((r) => {
          setFwdRows(r.rows || []);
          setFwdTotal(r.total || 0);
        })
        .catch(() => {});
      if (!parity) {
        getQuantLabParityAudit().then(setParity).catch(() => {});
      }
    } else if (section === 'delivery_trust' && !deliveryCov) {
      getQuantLabDeliveryCoverage().then(setDeliveryCov).catch(() => {});
    } else if (section === 'track_d' && !trackD) {
      getQuantLabTrackDIntegrity().then(setTrackD).catch(() => {});
    } else if (section === 'track_e' && !trackE) {
      getQuantLabTrackESwing()
        .then((res) => {
          setTrackE(res);
          const exps = res.portfolio_report?.experiments || [];
          if (exps.length > 0) {
            setSelectedTrackEExpId(exps[0].experiment_id);
          }
        })
        .catch(() => {});
    }
  }, [section, regimeRows.length, costDrag, hypotheses.length, fwdDecile, fwdPage, parity, deliveryCov, trackD, trackE]);

  const trackEExperiments = useMemo(() => {
    const all = trackE?.portfolio_report?.experiments || [];
    return all.filter(
      (e) =>
        (trackETierFilter === 'ALL' || e.coverage_tier === trackETierFilter) &&
        (trackECostFilter === 'ALL' || e.cost_scenario === trackECostFilter)
    );
  }, [trackE, trackETierFilter, trackECostFilter]);

  const activeTrackEExp: TrackESwingExperimentSummary | null = useMemo(() => {
    const all = trackE?.portfolio_report?.experiments || [];
    if (all.length === 0) return null;
    const found = all.find((e) => e.experiment_id === selectedTrackEExpId);
    return found || trackEExperiments[0] || all[0];
  }, [trackE, selectedTrackEExpId, trackEExperiments]);

  const sortedDeciles = useMemo(() => {
    return [...deciles].sort((a, b) => (b.d10_minus_d1_gross_pct ?? -999) - (a.d10_minus_d1_gross_pct ?? -999));
  }, [deciles]);

  const handleSnapshotForward = async () => {
    setSnapshotting(true);
    try {
      await postQuantLabSnapshotForwardLog();
      const [ov, fl] = await Promise.all([
        getQuantLabOverview(),
        getQuantLabForwardLog({ decile: fwdDecile, page: 1, pageSize: 20 }),
      ]);
      setOverview(ov);
      setFwdRows(fl.rows || []);
      setFwdTotal(fl.total || 0);
      setFwdPage(1);
    } catch {
      // keep existing state
    } finally {
      setSnapshotting(false);
    }
  };

  if (loading && !overview) {
    return (
      <div className="nse-panel p-4 text-xs font-mono text-slate-400">
        Loading 356k Stock-Day Quantitative Research Lab…
      </div>
    );
  }

  if (error) {
    return (
      <div className="nse-panel p-4 text-xs font-mono text-rose-300 border-rose-500/30">
        Quant Research Lab error: {error}
      </div>
    );
  }

  const dAudit = overview?.data_depth_audit || {};
  const upstoxCost = overview?.cost_profile_100k?.UPSTOX;
  const fwdTotalPages = Math.max(1, Math.ceil(fwdTotal / 20));

  return (
    <div className="space-y-4">
      {/* Honest Holdout & Data-Depth Governance Banner */}
      <div className="p-3.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-xs text-amber-100 space-y-2">
        <div className="flex items-start gap-2">
          <AlertTriangle size={15} className="shrink-0 mt-0.5 text-amber-400" aria-hidden="true" focusable="false" />
          <div>
            <strong className="text-amber-300">
              Burned Historical Holdout Disclosure &amp; Survivorship Warning:
            </strong>{' '}
            {overview?.holdout_disclosure ||
              'All historical data <= 2026-12-04 is discovery-only (current constituents, inspected split). Clean out-of-sample proof requires forward signals logged BEFORE outcomes (> 2026-12-04).'}
          </div>
        </div>
        <div className="flex flex-wrap gap-2 font-mono text-[10px] pl-6">
          <span className="px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
            Daily Bars: {(overview?.total_stock_days ?? 0).toLocaleString()} ({overview?.total_sessions ?? 0} eval sessions · ≥200d valid: {(overview?.valid_stock_days ?? 0).toLocaleString()})
          </span>
          <span
            className={`px-2 py-0.5 rounded border ${
              (dAudit.delivery_sessions_available ?? 0) >= 200
                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                : 'bg-rose-500/15 text-rose-300 border-rose-500/30'
            }`}
          >
            Delivery Depth: {dAudit.delivery_sessions_available ?? 0} sessions{(dAudit.delivery_sessions_available ?? 0) < 200 ? ' ONLY' : ''} ({dAudit.delivery_min_date || '—'}..{dAudit.delivery_max_date || '—'})
          </span>
          <span
            className={`px-2 py-0.5 rounded border ${
              dAudit.point_in_time_constituents_available
                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
            }`}
          >
            PIT Constituents: {dAudit.point_in_time_constituents_available ? 'YES (10-Index Official PIT)' : 'NO (Current Snapshot Only)'}
          </span>
          <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
            8-Stock Parity: {overview?.parity_summary?.stocks_exact_parity ?? 0}/{overview?.parity_summary?.stocks_audited ?? 0} Exact Match
          </span>
          <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
            Upstox RT Cost (₹1L): {upstoxCost ? `${upstoxCost.round_trip_total_pct.toFixed(3)}% (₹${upstoxCost.round_trip_total_inr})` : '—'}
          </span>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <div className="nse-kpi-card">
          <div className="nse-kpi-label"><span>Valid Stock-Days Tested</span></div>
          <div className="nse-kpi-value font-mono">{(overview?.valid_stock_days ?? 0).toLocaleString()}</div>
          <div className="nse-kpi-sub font-mono"><span>{overview?.dataset_min_date} → {overview?.dataset_max_date}</span></div>
        </div>
        <div className="nse-kpi-card">
          <div className="nse-kpi-label"><span>Pre-Registered Hypotheses</span></div>
          <div className="nse-kpi-value font-mono">{overview?.hypotheses_registered ?? 0}</div>
          <div className="nse-kpi-sub font-mono"><span>BH-FDR + DSR · 4 Purged Folds</span></div>
        </div>
        <div className="nse-kpi-card">
          <div className="nse-kpi-label"><span>5D Discovery Pass (Next-Open)</span></div>
          <div className="nse-kpi-value font-mono text-emerald-400">
            {overview?.verdict_counts_5d_o2c?.PASS_DISCOVERY_AWAITING_FORWARD ?? 0}
          </div>
          <div className="nse-kpi-sub font-mono">
            <span>C2C: {overview?.verdict_counts_5d_c2c?.PASS_DISCOVERY_AWAITING_FORWARD ?? 0} · Inverted: {overview?.verdict_counts_5d_o2c?.INVERTED_SIGNAL_CONTRARIAN ?? 0}</span>
          </div>
        </div>
        <div className="nse-kpi-card">
          <div className="nse-kpi-label"><span>Frozen Forward Holdout</span></div>
          <div className="nse-kpi-value font-mono text-sky-400">{overview?.forward_log?.total_rows ?? 0}</div>
          <div className="nse-kpi-sub font-mono">
            <span>{overview?.forward_log?.distinct_sessions ?? 0} session(s) · {overview?.forward_log?.awaiting_rows ?? 0} awaiting</span>
          </div>
        </div>
        <div className="nse-kpi-card">
          <div className="nse-kpi-label"><span>Experiment Commit &amp; Config</span></div>
          <div className="nse-kpi-value font-mono text-sm">{overview?.git_commit_hash || '—'}</div>
          <div className="nse-kpi-sub font-mono"><span>Cfg {String(overview?.config_hash || '').slice(0, 8)} · Purge {overview?.purge_gap_sessions ?? 5}d</span></div>
        </div>
      </div>

      {/* Sub-Section Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
        <div className="flex flex-wrap items-center gap-1.5 text-xs font-mono">
          {([
            ['deciles', '1. Stock-Day Decile Study (22)', BarChart3],
            ['regime', '2. Regime & Breadth Gates', Layers],
            ['cost_drag', '3. Cost-to-R Viability', ShieldAlert],
            ['hypotheses', '4. Hypothesis Registry', ClipboardCheck],
            ['forward_log', '5. Forward Holdout & Parity', CheckCircle2],
            ['delivery_trust', '6. Delivery Trust & H09/H16', Database],
            ['track_d', '7. PIT Universe & 15m ORB/VWAP', Activity],
            ['track_e', '8. Multi-Day Swing Execution & Portfolio Validation', TrendingUp],
          ] as const).map(([key, label, Icon]) => (
            <button
              key={key}
              type="button"
              onClick={() => setSection(key)}
              className={`px-3 py-1.5 rounded-md border flex items-center gap-1.5 transition-colors ${
                section === key
                  ? 'bg-sky-500/20 text-sky-300 border-sky-500/45 font-semibold'
                  : 'bg-[#0b111e] text-slate-400 border-slate-800 hover:text-slate-200'
              }`}
            >
              <Icon size={13} aria-hidden="true" focusable="false" />
              <span>{label}</span>
            </button>
          ))}
        </div>

        {section === 'deciles' && (
          <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
            <select
              value={horizon}
              onChange={(e) => setHorizon(Number(e.target.value) as 1 | 3 | 5)}
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
              aria-label="Forward Horizon"
            >
              <option value={1}>Next 1D Forward</option>
              <option value={3}>Next 3D Forward</option>
              <option value={5}>Next 5D Forward</option>
            </select>
            <select
              value={entryBasis}
              onChange={(e) => setEntryBasis(e.target.value as 'CLOSE_TO_CLOSE' | 'NEXT_OPEN_TO_CLOSE')}
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
              aria-label="Entry Timing Basis"
            >
              <option value="CLOSE_TO_CLOSE">Close(t) → Close(t+h)</option>
              <option value="NEXT_OPEN_TO_CLOSE">Next Open(t+1) → Close(t+h)</option>
            </select>
            <select
              value={groupFilter}
              onChange={(e) => setGroupFilter(e.target.value)}
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
              aria-label="Hypothesis Group"
            >
              <option value="ALL">All 22 Hypotheses</option>
              <option value="PRODUCTION_SCORE">Production Score</option>
              <option value="METHOD_M01_M12">12 Methods (M01–M12)</option>
              <option value="RESEARCH_ONLY_ABLATION">Research-Only Ablations</option>
            </select>
          </div>
        )}
      </div>

      {/* SECTION 1: 356k STOCK-DAY DECILE STUDY */}
      {section === 'deciles' && (
        <div className="nse-panel p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div>
              <h3 className="font-semibold text-white">
                Cross-Sectional Decile Study — Next {horizon}D ({entryBasis === 'CLOSE_TO_CLOSE' ? 'Close→Close' : 'Realistic Next-Open→Close'})
              </h3>
              <p className="text-[11px] text-slate-400">
                Fama-MacBeth daily cross-sectional spreads with Newey-West HAC SEs (lag={horizon}), BH-FDR across 22 hypotheses, Deflated Sharpe (DSR) &amp; 4 purged walk-forward folds (5-session purge gap). Click any row to expand D1–D10 bars &amp; fold breakdown.
              </p>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-[11px] font-mono">
              <thead>
                <tr className="text-slate-400 border-b border-slate-800 text-left">
                  <th className="py-2 px-1.5">Factor / Hypothesis</th>
                  <th className="py-2 px-1.5 text-right">D10−D1 Gross</th>
                  <th className="py-2 px-1.5 text-right">D10 Ex-Nifty Net</th>
                  <th className="py-2 px-1.5 text-right">NW t-stat</th>
                  <th className="py-2 px-1.5 text-right">BH-FDR q</th>
                  <th className="py-2 px-1.5 text-right">Rank IC</th>
                  <th className="py-2 px-1.5 text-right">DSR Prob</th>
                  <th className="py-2 px-1.5 text-right">Purged Folds</th>
                  <th className="py-2 px-1.5">Verdict</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {sortedDeciles.map((row) => {
                  const isExp = expandedCode === row.hypothesis_code;
                  return (
                    <React.Fragment key={row.hypothesis_code}>
                      <tr
                        onClick={() => setExpandedCode(isExp ? null : row.hypothesis_code)}
                        className="hover:bg-slate-800/40 cursor-pointer"
                      >
                        <td className="py-2 px-1.5 max-w-md">
                          <div className="font-sans text-slate-100 font-medium truncate" title={row.factor_name}>
                            {row.factor_name}
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 text-[9px] text-slate-400 mt-0.5">
                            <span>{row.hypothesis_code}</span>
                            <span>· {row.sample_dates}d / {row.sample_stock_days.toLocaleString()} obs</span>
                            {row.policy_scope === 'RESEARCH_ONLY_POLICY_LOCKED' && (
                              <span className="px-1 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/35">RESEARCH ONLY</span>
                            )}
                            {row.policy_scope === 'DATA_LIMITED' && (
                              <span className="px-1 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35">29 SESSIONS ONLY</span>
                            )}
                          </div>
                        </td>
                        <td className={`py-2 px-1.5 text-right font-bold ${(row.d10_minus_d1_gross_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                          {fmtPct(row.d10_minus_d1_gross_pct)}
                        </td>
                        <td className={`py-2 px-1.5 text-right font-bold ${(row.d10_excess_nifty_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-300'}`}>
                          {fmtPct(row.d10_excess_nifty_net_pct)}
                        </td>
                        <td className="py-2 px-1.5 text-right text-slate-200">
                          {row.newey_west_t_stat != null ? row.newey_west_t_stat.toFixed(2) : '—'}
                        </td>
                        <td className="py-2 px-1.5 text-right text-slate-300">
                          {row.fdr_q_value != null ? row.fdr_q_value.toFixed(3) : '—'}
                        </td>
                        <td className="py-2 px-1.5 text-right text-slate-300">
                          {row.rank_ic_mean != null ? row.rank_ic_mean.toFixed(4) : '—'}
                        </td>
                        <td className="py-2 px-1.5 text-right text-slate-300">
                          {row.deflated_sharpe_prob != null ? `${(row.deflated_sharpe_prob * 100).toFixed(0)}%` : '—'}
                        </td>
                        <td className="py-2 px-1.5 text-right text-slate-200">
                          {row.positive_folds_count}/{row.total_folds_count}
                        </td>
                        <td className="py-2 px-1.5 whitespace-nowrap">
                          <span className={`text-[9px] px-1.5 py-0.5 rounded border ${verdictBadge(row.verdict)}`}>
                            {prettyVerdict(row.verdict)}
                          </span>
                        </td>
                      </tr>
                      {isExp && (
                        <tr className="bg-[#070b12]">
                          <td colSpan={9} className="p-3 space-y-3">
                            {row.data_caveat && (
                              <div className="text-[10px] text-amber-300 font-sans">
                                Note: {row.data_caveat}
                              </div>
                            )}
                            <div className="grid grid-cols-2 md:grid-cols-10 gap-1.5">
                              {row.deciles.map((d) => (
                                <div key={d.label} className="p-1.5 rounded bg-[#0b111e] border border-slate-800 text-[10px]">
                                  <div className="font-bold text-slate-200">{d.label}</div>
                                  <div className={d.mean_excess_nifty_gross_pct >= 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                                    ExN {fmtPct(d.mean_excess_nifty_gross_pct)}
                                  </div>
                                  <div className="text-[9px] text-slate-400">Net {fmtPct(d.mean_excess_nifty_net_pct)}</div>
                                  <div className="text-[9px] text-slate-500">Hit {(d.hit_rate * 100).toFixed(0)}%</div>
                                </div>
                              ))}
                            </div>
                            {row.walk_forward_folds.length > 0 && (
                              <div className="grid grid-cols-1 md:grid-cols-4 gap-2">
                                {row.walk_forward_folds.map((f) => (
                                  <div key={f.fold} className="p-2 rounded bg-[#0b111e] border border-slate-800 text-[10px]">
                                    <div className="flex items-center justify-between">
                                      <strong className="text-sky-300">Fold {f.fold}</strong>
                                      <span className={f.positive_net ? 'text-emerald-300' : 'text-rose-300'}>
                                        {f.positive_net ? 'POS NET' : 'NEG NET'}
                                      </span>
                                    </div>
                                    <div className="text-[9px] text-slate-500">{f.start_date} → {f.end_date} ({f.sessions}d)</div>
                                    <div className="mt-1 text-slate-200">
                                      D10−D1 {fmtPct(f.d10_minus_d1_gross_pct)} · D10 Net {fmtPct(f.d10_excess_nifty_net_pct)}
                                    </div>
                                  </div>
                                ))}
                              </div>
                            )}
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
      )}

      {/* SECTION 2: REGIME & BREADTH GATE MATRIX */}
      {section === 'regime' && (
        <div className="nse-panel p-4 space-y-3">
          <div>
            <h3 className="text-sm font-semibold text-white">Regime, Universe Breadth &amp; Volatility Gate Analysis (Next 5D)</h3>
            <p className="text-[11px] text-slate-400">{regimeNote || 'Stratified 5-session excess returns across market regimes.'}</p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-[11px] font-mono">
              <thead>
                <tr className="text-slate-400 border-b border-slate-800 text-left">
                  <th className="py-1.5 px-1.5">Factor</th>
                  <th className="py-1.5 px-1.5">Dimension</th>
                  <th className="py-1.5 px-1.5">Regime Bucket</th>
                  <th className="py-1.5 px-1.5 text-right">Sessions</th>
                  <th className="py-1.5 px-1.5 text-right">D10−D1 Gross</th>
                  <th className="py-1.5 px-1.5 text-right">NW t</th>
                  <th className="py-1.5 px-1.5 text-right">D10 Ex-Nifty Gross</th>
                  <th className="py-1.5 px-1.5 text-right">D10 Ex-Nifty Net</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {regimeRows.map((r, i) => (
                  <tr key={`${r.hypothesis_code}_${r.dimension}_${r.regime_bucket}_${i}`} className="hover:bg-slate-800/35">
                    <td className="py-1.5 px-1.5 text-slate-200">{r.hypothesis_code}</td>
                    <td className="py-1.5 px-1.5 text-slate-400">{r.dimension}</td>
                    <td className="py-1.5 px-1.5 text-sky-300">{r.regime_bucket}</td>
                    <td className="py-1.5 px-1.5 text-right text-slate-300">{r.sessions}</td>
                    <td className={`py-1.5 px-1.5 text-right font-bold ${(r.d10_minus_d1_gross_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                      {fmtPct(r.d10_minus_d1_gross_pct)}
                    </td>
                    <td className="py-1.5 px-1.5 text-right text-slate-300">{r.d10_minus_d1_nw_t != null ? r.d10_minus_d1_nw_t.toFixed(2) : '—'}</td>
                    <td className={`py-1.5 px-1.5 text-right ${(r.d10_excess_nifty_gross_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                      {fmtPct(r.d10_excess_nifty_gross_pct)}
                    </td>
                    <td className={`py-1.5 px-1.5 text-right font-bold ${(r.d10_excess_nifty_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-300'}`}>
                      {fmtPct(r.d10_excess_nifty_net_pct)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* SECTION 3: STATUTORY COST-TO-R VIABILITY */}
      {section === 'cost_drag' && costDrag && (
        <div className="nse-panel p-4 space-y-3">
          <div>
            <h3 className="text-sm font-semibold text-white">Statutory NSE Delivery Cost-to-R Viability by Stop Distance (₹1,00,000 Slot)</h3>
            <p className="text-xs text-amber-300 mt-1">{costDrag.key_finding}</p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-[11px] font-mono">
              <thead>
                <tr className="text-slate-400 border-b border-slate-800 text-left">
                  <th className="py-1.5 px-1.5">Stop Distance</th>
                  <th className="py-1.5 px-1.5 text-right">Upstox Cost/1R</th>
                  <th className="py-1.5 px-1.5 text-right">Upstox Net R (1.5R)</th>
                  <th className="py-1.5 px-1.5 text-right">BE Win Rate (1.5R)</th>
                  <th className="py-1.5 px-1.5 text-right">Zerodha Cost/1R</th>
                  <th className="py-1.5 px-1.5 text-right">Zerodha Net R (1.5R)</th>
                  <th className="py-1.5 px-1.5">Viability (Upstox ₹1L)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {costDrag.stop_distance_rows.map((r) => {
                  const u = r.profiles.UPSTOX?.['100k'];
                  const z = r.profiles.ZERODHA?.['100k'];
                  return (
                    <tr key={r.stop_distance_pct} className="hover:bg-slate-800/35">
                      <td className="py-1.5 px-1.5 text-white font-bold">
                        {r.stop_distance_pct.toFixed(2)}%
                        {r.in_current_prod_band && <span className="ml-1.5 text-[9px] text-sky-400">(Prod Band)</span>}
                      </td>
                      <td className="py-1.5 px-1.5 text-right text-amber-300 font-bold">{u ? `${u.cost_to_r_pct}%` : '—'}</td>
                      <td className={`py-1.5 px-1.5 text-right ${(u?.net_r_on_1_5r_gross ?? 0) >= 1.2 ? 'text-emerald-300' : 'text-rose-300'}`}>
                        {u ? `${u.net_r_on_1_5r_gross.toFixed(2)}R` : '—'}
                      </td>
                      <td className="py-1.5 px-1.5 text-right text-slate-300">{u ? `${u.breakeven_win_rate_at_1_5r_gross}%` : '—'}</td>
                      <td className="py-1.5 px-1.5 text-right text-slate-200">{z ? `${z.cost_to_r_pct}%` : '—'}</td>
                      <td className="py-1.5 px-1.5 text-right text-slate-200">{z ? `${z.net_r_on_1_5r_gross.toFixed(2)}R` : '—'}</td>
                      <td className="py-1.5 px-1.5 text-[10px] text-slate-300">{u?.viability || '—'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* SECTION 4: IMMUTABLE PRE-REGISTERED HYPOTHESIS REGISTRY */}
      {section === 'hypotheses' && (
        <div className="nse-panel p-4 space-y-3">
          <div>
            <h3 className="text-sm font-semibold text-white">Immutable Pre-Registered Hypothesis Registry ({hypotheses.length})</h3>
            <p className="text-[11px] text-slate-400">
              Every hypothesis (winners AND failures) is permanently logged with its SHA-256 specification hash before testing to prevent p-hacking.
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-[11px] font-mono">
              <thead>
                <tr className="text-slate-400 border-b border-slate-800 text-left">
                  <th className="py-1.5 px-1.5">Code &amp; Spec Hash</th>
                  <th className="py-1.5 px-1.5">Hypothesis &amp; Formula</th>
                  <th className="py-1.5 px-1.5 text-right">Tested / Failed</th>
                  <th className="py-1.5 px-1.5">Strict Verdict</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {hypotheses.map((h) => (
                  <tr key={h.hypothesis_id} className="hover:bg-slate-800/35">
                    <td className="py-1.5 px-1.5 whitespace-nowrap">
                      <div className="text-white font-bold">{h.hypothesis_code}</div>
                      <div className="text-[9px] text-slate-500">sha256:{h.spec_sha256.slice(0, 10)}</div>
                    </td>
                    <td className="py-1.5 px-1.5 font-sans">
                      <div className="text-slate-200 font-medium">{h.title}</div>
                      <div className="text-[10px] text-slate-400">{h.formula_spec}</div>
                    </td>
                    <td className="py-1.5 px-1.5 text-right text-slate-300">
                      {h.times_tested} / <span className="text-rose-300">{h.times_failed}</span>
                    </td>
                    <td className="py-1.5 px-1.5 whitespace-nowrap">
                      <span className={`text-[9px] px-1.5 py-0.5 rounded border ${verdictBadge(h.latest_verdict)}`}>
                        {prettyVerdict(h.latest_verdict)}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* SECTION 5: FROZEN FORWARD-ONLY HOLDOUT LOG & 8-STOCK PARITY */}
      {section === 'forward_log' && (
        <div className="space-y-4">
          {parity && parity.rows.length > 0 && (
            <div className="nse-panel p-4 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-white">
                  Independent 8-Stock Calculation Parity Check ({parity.stocks_exact_parity}/{parity.stocks_audited} Exact · {parity.as_of_date})
                </h3>
                <span className="text-[10px] font-mono text-emerald-300">
                  Max Diffs — Close: {parity.max_abs_diffs.close ?? 0} · EMA20: {parity.max_abs_diffs.ema_20 ?? 0} · 5D Ret: {parity.max_abs_diffs.ret_5d_pct ?? 0}pp · RVol: {parity.max_abs_diffs.volume_ratio_20d ?? 0}
                </span>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2 font-mono text-[10px]">
                {parity.rows.map((p) => (
                  <div key={p.symbol} className="p-2 rounded bg-[#070b12] border border-slate-800">
                    <div className="flex items-center justify-between">
                      <strong className="text-white">{p.symbol}</strong>
                      <span className={p.parity_ok ? 'text-emerald-300' : 'text-rose-300'}>{p.parity_ok ? 'EXACT' : 'DRIFT'}</span>
                    </div>
                    <div className="text-slate-400 mt-0.5">
                      Close ₹{p.computed.close} · EMA20 ₹{p.computed.ema_20}
                    </div>
                    <div className="text-slate-500">
                      5D {fmtPct(p.computed.ret_5d_pct)} · RVol {p.computed.volume_ratio_20d}x · Score {p.persisted_production.production_score}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="nse-panel p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-white">
                  Frozen Forward-Only Holdout Paper Log ({fwdTotal} signals · Holdout Start &gt; {overview?.burned_historical_cutoff})
                </h3>
                <p className="text-[11px] text-slate-400">
                  Every nightly signal is logged with immutable UTC timestamp BEFORE T+1..T+5 outcomes occur and auto-reconciles as future NSE sessions arrive.
                </p>
              </div>
              <div className="flex items-center gap-2 text-xs font-mono">
                <select
                  value={fwdDecile == null ? '' : String(fwdDecile)}
                  onChange={(e) => {
                    setFwdDecile(e.target.value ? Number(e.target.value) : null);
                    setFwdPage(1);
                  }}
                  className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
                >
                  <option value="">All Deciles</option>
                  <option value="10">D10 (Top Score)</option>
                  <option value="9">D9</option>
                  <option value="1">D1 (Bottom Score)</option>
                </select>
                <button
                  type="button"
                  onClick={handleSnapshotForward}
                  disabled={snapshotting}
                  className="nse-ghost-btn flex items-center gap-1.5"
                >
                  <RefreshCw size={12} className={snapshotting ? 'animate-spin' : ''} aria-hidden="true" focusable="false" />
                  <span>{snapshotting ? 'Snapshotting…' : 'Snapshot & Reconcile'}</span>
                </button>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-[11px] font-mono">
                <thead>
                  <tr className="text-slate-400 border-b border-slate-800 text-left">
                    <th className="py-1.5 px-1.5">Signal Date</th>
                    <th className="py-1.5 px-1.5">Symbol</th>
                    <th className="py-1.5 px-1.5 text-right">Score / Dec</th>
                    <th className="py-1.5 px-1.5">State</th>
                    <th className="py-1.5 px-1.5 text-right">Close</th>
                    <th className="py-1.5 px-1.5 text-right">5D RS</th>
                    <th className="py-1.5 px-1.5 text-right">Cost/1R</th>
                    <th className="py-1.5 px-1.5">Forward Outcome</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {fwdRows.map((r) => (
                    <tr key={r.log_id} className="hover:bg-slate-800/35">
                      <td className="py-1.5 px-1.5 text-slate-300">{r.signal_date}</td>
                      <td className="py-1.5 px-1.5 text-white font-bold">{r.symbol}</td>
                      <td className="py-1.5 px-1.5 text-right text-sky-300">
                        {r.production_score != null ? r.production_score.toFixed(1) : '—'} · D{r.score_decile ?? '—'}
                      </td>
                      <td className="py-1.5 px-1.5 text-slate-400">{r.terminal_state}</td>
                      <td className="py-1.5 px-1.5 text-right text-slate-200">{r.entry_ref_close != null ? `₹${r.entry_ref_close.toFixed(2)}` : '—'}</td>
                      <td className="py-1.5 px-1.5 text-right text-slate-300">{fmtPct(r.rs_nifty_5d_at_signal_pct)}</td>
                      <td className="py-1.5 px-1.5 text-right text-amber-300">{r.cost_to_r_pct != null ? `${r.cost_to_r_pct}%` : '—'}</td>
                      <td className="py-1.5 px-1.5 text-slate-300">
                        {r.forward_status === 'RECONCILED'
                          ? `5D Net ${fmtPct(r.ret_5d_net_upstox_pct)} (ExN ${fmtPct(r.ret_5d_excess_nifty_pct)})`
                          : r.forward_status}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex items-center justify-between pt-2 border-t border-slate-800/70 text-xs font-mono text-slate-400">
              <span>Page {fwdPage} of {fwdTotalPages} · {fwdTotal} pre-outcome rows</span>
              <div className="flex items-center gap-2">
                <button type="button" disabled={fwdPage <= 1} onClick={() => setFwdPage((p) => Math.max(1, p - 1))} className="nse-ghost-btn">Prev</button>
                <button type="button" disabled={fwdPage >= fwdTotalPages} onClick={() => setFwdPage((p) => Math.min(fwdTotalPages, p + 1))} className="nse-ghost-btn">Next</button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* SECTION 6: TRACK B HISTORICAL DELIVERY TRUST & H09/H16 BEFORE-VS-AFTER */}
      {section === 'delivery_trust' && (
        <div className="space-y-4">
          {!deliveryCov ? (
            <div className="nse-panel p-4 text-xs font-mono text-slate-400">
              Loading Track B 501-stock historical NSE delivery coverage &amp; experiment comparison…
            </div>
          ) : (
            <>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 font-mono">
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>Official NSE Delivery Depth</span></div>
                  <div className="nse-kpi-value text-emerald-400">{deliveryCov.summary.distinct_delivery_sessions}</div>
                  <div className="nse-kpi-sub">
                    <span>{deliveryCov.summary.min_delivery_date} → {deliveryCov.summary.max_delivery_date}</span>
                  </div>
                </div>
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>Persisted Delivery Rows</span></div>
                  <div className="nse-kpi-value text-white">{deliveryCov.summary.total_delivery_rows.toLocaleString()}</div>
                  <div className="nse-kpi-sub">
                    <span>{deliveryCov.summary.constituents_complete_ge_98pct}/{deliveryCov.summary.total_universe_constituents} ≥98% · {deliveryCov.summary.constituents_partial_gaps} partial (BE/T2T)</span>
                  </div>
                </div>
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>Live Raw-CSV Verification</span></div>
                  <div className="nse-kpi-value text-emerald-400">
                    {deliveryCov.summary.independent_verification_passed}/{deliveryCov.summary.independent_verification_total}
                  </div>
                  <div className="nse-kpi-sub"><span>Exact qty &amp; % vs nsearchives.nseindia.com</span></div>
                </div>
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>Data Integrity Invariants</span></div>
                  <div className="nse-kpi-value text-sky-400">
                    {deliveryCov.summary.duplicate_symbol_date_pairs} Dup · {deliveryCov.summary.invalid_quantity_rows_in_db} Inv
                  </div>
                  <div className="nse-kpi-sub"><span>Zero forward-fill · Zero fabricated zeros</span></div>
                </div>
              </div>

              {/* H09 BEFORE vs AFTER Table */}
              <div className="nse-panel p-4 space-y-3">
                <div>
                  <h3 className="text-xs font-semibold text-white">
                    Track B Impact — H09 (M05 Delivery Ratio vs Own Prior-20D Median): Before vs After 761-Session Backfill
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Immutable experiment timeline preserved in PostgreSQL (never overwriting Track A v1). Same Newey-West HAC SEs, BH-FDR (22 hypotheses), DSR, 4 purged folds &amp; Upstox 0.3933% statutory costs.
                  </p>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-1.5">Experiment</th>
                        <th className="py-1.5 px-1.5">Delivery Depth</th>
                        <th className="py-1.5 px-1.5">5D Entry Basis</th>
                        <th className="py-1.5 px-1.5 text-right">Valid Dates</th>
                        <th className="py-1.5 px-1.5 text-right">D10−D1 Gross</th>
                        <th className="py-1.5 px-1.5 text-right">NW t-stat</th>
                        <th className="py-1.5 px-1.5 text-right">BH-FDR q</th>
                        <th className="py-1.5 px-1.5 text-right">Rank IC</th>
                        <th className="py-1.5 px-1.5 text-right">D10 Ex-Nifty Net</th>
                        <th className="py-1.5 px-1.5 text-right">DSR</th>
                        <th className="py-1.5 px-1.5">Verdict</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {deliveryCov.h09_before_after.map((r, idx) => (
                        <tr key={`${r.experiment_id}-${r.entry_basis}-${idx}`} className="hover:bg-slate-800/35">
                          <td className="py-1.5 px-1.5 text-slate-300">{r.experiment_id.slice(0, 8)}</td>
                          <td className="py-1.5 px-1.5 text-sky-300">{r.delivery_sessions_available ?? '—'} sess</td>
                          <td className="py-1.5 px-1.5 text-slate-300">{r.entry_basis === 'CLOSE_TO_CLOSE' ? 'Close→Close' : 'NextOpen→Close'}</td>
                          <td className="py-1.5 px-1.5 text-right text-slate-200">{r.sample_dates}</td>
                          <td className={`py-1.5 px-1.5 text-right font-bold ${(r.d10_minus_d1_gross_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                            {fmtPct(r.d10_minus_d1_gross_pct)}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-slate-200">{r.newey_west_t_stat != null ? r.newey_west_t_stat.toFixed(2) : '—'}</td>
                          <td className="py-1.5 px-1.5 text-right text-slate-300">{r.fdr_q_value != null ? r.fdr_q_value.toFixed(4) : 'N/A'}</td>
                          <td className="py-1.5 px-1.5 text-right text-sky-300">{r.rank_ic_mean != null ? r.rank_ic_mean.toFixed(4) : '—'}</td>
                          <td className={`py-1.5 px-1.5 text-right ${(r.d10_excess_nifty_net_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                            {fmtPct(r.d10_excess_nifty_net_pct)}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-slate-300">{r.deflated_sharpe_prob != null ? `${(r.deflated_sharpe_prob * 100).toFixed(1)}%` : '—'}</td>
                          <td className="py-1.5 px-1.5">
                            <span className={`px-1.5 py-0.5 rounded border text-[10px] ${verdictBadge(r.verdict)}`}>
                              {prettyVerdict(r.verdict)}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* H16 BEFORE vs AFTER Track C SAST Fix Table */}
              {deliveryCov.h16_before_after.length > 0 && (
                <div className="nse-panel p-4 space-y-3">
                  <div>
                    <h3 className="text-xs font-semibold text-white">
                      Track C Impact — H16 (M11 Official SEBI SAST/PIT Promoter Acquisition): Before vs After Classification Fix
                    </h3>
                    <p className="text-[11px] text-slate-400">
                      Compares Track A/B (pre-fix SAST/PIT + non-promoter leakage) against Track C v3.2 (pure promoter_shareholding_increase + promoter_open_market_purchase, zero Reg 31A reclassification leakage).
                    </p>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-[11px] font-mono">
                      <thead>
                        <tr className="text-slate-400 border-b border-slate-800 text-left">
                          <th className="py-1.5 px-1.5">Experiment</th>
                          <th className="py-1.5 px-1.5">5D Entry Basis</th>
                          <th className="py-1.5 px-1.5 text-right">Active Dates</th>
                          <th className="py-1.5 px-1.5 text-right">Active−Inactive</th>
                          <th className="py-1.5 px-1.5 text-right">NW t-stat</th>
                          <th className="py-1.5 px-1.5 text-right">BH-FDR q</th>
                          <th className="py-1.5 px-1.5 text-right">Active Ex-Nifty Net</th>
                          <th className="py-1.5 px-1.5 text-right">Pos Folds</th>
                          <th className="py-1.5 px-1.5">Verdict</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {deliveryCov.h16_before_after.map((r, idx) => (
                          <tr key={`${r.experiment_id}-h16-${r.entry_basis}-${idx}`} className="hover:bg-slate-800/35">
                            <td className="py-1.5 px-1.5 text-slate-300">{r.experiment_id.slice(0, 8)}</td>
                            <td className="py-1.5 px-1.5 text-slate-300">{r.entry_basis === 'CLOSE_TO_CLOSE' ? 'Close→Close' : 'NextOpen→Close'}</td>
                            <td className="py-1.5 px-1.5 text-right text-slate-200">{r.sample_dates}</td>
                            <td className={`py-1.5 px-1.5 text-right font-bold ${(r.d10_minus_d1_gross_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                              {fmtPct(r.d10_minus_d1_gross_pct)}
                            </td>
                            <td className="py-1.5 px-1.5 text-right text-slate-200">{r.newey_west_t_stat != null ? r.newey_west_t_stat.toFixed(2) : '—'}</td>
                            <td className="py-1.5 px-1.5 text-right text-slate-300">{r.fdr_q_value != null ? r.fdr_q_value.toFixed(4) : '—'}</td>
                            <td className={`py-1.5 px-1.5 text-right ${(r.d10_excess_nifty_net_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                              {fmtPct(r.d10_excess_nifty_net_pct)}
                            </td>
                            <td className="py-1.5 px-1.5 text-right text-slate-300">{r.positive_folds_count}/{r.total_folds_count}</td>
                            <td className="py-1.5 px-1.5">
                              <span className={`px-1.5 py-0.5 rounded border text-[10px] ${verdictBadge(r.verdict)}`}>
                                {prettyVerdict(r.verdict)}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* 10 Independent Raw-CSV Verification Samples */}
              <div className="nse-panel p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-xs font-semibold text-white">
                      10 Independent Live Raw-CSV Verification Samples (2023–2026)
                    </h3>
                    <p className="text-[11px] text-slate-400">
                      Cross-checked live against official NSE `sec_bhavdata_full_DDMMYYYY.csv` files (including historical rename ZOMATO → ETERNAL).
                    </p>
                  </div>
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">
                    {deliveryCov.summary.independent_verification_passed}/{deliveryCov.summary.independent_verification_total} EXACT MATCH
                  </span>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-1.5">Date</th>
                        <th className="py-1.5 px-1.5">Symbol (Raw NSE)</th>
                        <th className="py-1.5 px-1.5 text-right">Raw / DB Traded Qty</th>
                        <th className="py-1.5 px-1.5 text-right">Raw / DB Deliv Qty</th>
                        <th className="py-1.5 px-1.5 text-right">Raw / DB Deliv %</th>
                        <th className="py-1.5 px-1.5">SHA-256</th>
                        <th className="py-1.5 px-1.5">Match</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {deliveryCov.independent_verification_samples.map((s) => (
                        <tr key={`${s.symbol}-${s.trade_date}`} className="hover:bg-slate-800/35">
                          <td className="py-1.5 px-1.5 text-slate-300">{s.trade_date}</td>
                          <td className="py-1.5 px-1.5 text-white font-bold">
                            {s.symbol}
                            {s.raw_nse_symbol !== s.symbol && (
                              <span className="ml-1 text-[10px] text-sky-300 font-normal">(raw: {s.raw_nse_symbol})</span>
                            )}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-slate-200">
                            {s.raw_traded_qty?.toLocaleString() ?? '—'} / {s.db_traded_qty?.toLocaleString() ?? '—'}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-slate-200">
                            {s.raw_deliv_qty?.toLocaleString() ?? '—'} / {s.db_deliv_qty?.toLocaleString() ?? '—'}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-emerald-300">
                            {s.raw_deliv_pct?.toFixed(2) ?? '—'}% / {s.db_deliv_pct?.toFixed(2) ?? '—'}%
                          </td>
                          <td className="py-1.5 px-1.5 text-slate-400">{s.source_checksum_sha256 || '—'}</td>
                          <td className="py-1.5 px-1.5">
                            <span className={`px-1.5 py-0.5 rounded border text-[10px] ${s.exact_match ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' : 'bg-rose-500/15 text-rose-300 border-rose-500/35'}`}>
                              {s.exact_match ? 'EXACT' : 'MISMATCH'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="text-[11px] text-amber-200/80 pt-1">
                  <strong>Survivorship &amp; BE-Series Note:</strong> {deliveryCov.summary.survivorship_limitation} Partial-gap stocks ({deliveryCov.summary.constituents_partial_gaps}) reflect NSE Trade-to-Trade (`BE`) surveillance sessions where official NSE reports publish `'-'` for delivery quantity (never fabricated or forward-filled). The 3 excluded non-equity constituents (`BAGMANE`, `BIRET`, `EMBASSY`) are NSE `RR`-series REITs.
                </p>
              </div>
            </>
          )}
        </div>
      )}

      {/* SECTION 7: TRACK D — POINT-IN-TIME 10-INDEX UNIVERSE & GENUINE 15M ORB/VWAP EXECUTION */}
      {section === 'track_d' && (
        <div className="space-y-4">
          {!trackD ? (
            <div className="nse-panel p-4 text-xs font-mono text-slate-400">
              Loading Track D Point-in-Time 10-Index Universe &amp; 15-Minute ORB/VWAP Execution Integrity Audit…
            </div>
          ) : (
            <>
              {/* KPI Strip */}
              <div className="grid grid-cols-2 md:grid-cols-5 gap-3 font-mono">
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>PIT Membership Intervals</span></div>
                  <div className="nse-kpi-value text-emerald-400">
                    {(trackD.pit_universe.total_membership_intervals_persisted ?? 0).toLocaleString()}
                  </div>
                  <div className="nse-kpi-sub">
                    <span>{trackD.pit_universe.direct_monthly_files_parsed ?? 0} monthly + {trackD.pit_universe.official_rebalance_prs_parsed ?? 0} PRs</span>
                  </div>
                </div>
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>Removed Members Recovered</span></div>
                  <div className="nse-kpi-value text-sky-400">
                    {trackD.pit_universe.removed_member_daily_bars_audit?.fetched_ok ?? 0}/{trackD.pit_universe.historical_removed_members_discovered ?? 0}
                  </div>
                  <div className="nse-kpi-sub">
                    <span>{trackD.pit_universe.removed_member_daily_bars_audit?.delisted_or_unavailable ?? 0} delisted residual</span>
                  </div>
                </div>
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>Genuine 15m Bars Persisted</span></div>
                  <div className="nse-kpi-value text-white">
                    {(trackD.intraday_15m_summary.total_15m_bars_persisted ?? 0).toLocaleString()}
                  </div>
                  <div className="nse-kpi-sub">
                    <span>{trackD.intraday_15m_summary.symbols_with_15m_bars ?? 0}/498 eq · {trackD.intraday_15m_summary.duplicate_15m_candles_in_db ?? 0} dup</span>
                  </div>
                </div>
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>15m ORB/VWAP Filled Trades</span></div>
                  <div className="nse-kpi-value text-amber-300">
                    {(trackD.orb_vwap_parity.summary?.filled_trades ?? 0).toLocaleString()}
                  </div>
                  <div className="nse-kpi-sub">
                    <span>{trackD.orb_vwap_parity.summary?.unfilled_orders ?? 0} unfilled · {trackD.orb_vwap_parity.summary?.partial_fills ?? 0} partial</span>
                  </div>
                </div>
                <div className="nse-kpi-card">
                  <div className="nse-kpi-label"><span>Daily vs 15m Parity Gap</span></div>
                  <div className="nse-kpi-value text-rose-300">
                    {fmtPct(trackD.orb_vwap_parity.summary?.execution_parity_gap_pct)}
                  </div>
                  <div className="nse-kpi-sub">
                    <span>15m Net {fmtPct(trackD.orb_vwap_parity.summary?.net_return_mean_pct)}</span>
                  </div>
                </div>
              </div>

              {/* 10-Index PIT Constituent Coverage Matrix */}
              <div className="nse-panel p-4 space-y-3">
                <div>
                  <h3 className="text-xs font-semibold text-white">
                    10-Index Effective-Dated Point-in-Time Membership Coverage ({trackD.pit_universe.window_start} → {trackD.pit_universe.window_end})
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Direct 37-month official NSE Indices archives (Nifty 50, Next 50, Bank, Fin Services, IT) + official replacement press releases across all 10 indices ({(trackD.pit_universe.total_session_reconciliation_rows ?? 0).toLocaleString()} index-session reconciliations).
                  </p>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-1.5">Index</th>
                        <th className="py-1.5 px-1.5 text-right">Exp</th>
                        <th className="py-1.5 px-1.5 text-right">Min–Max Resolved</th>
                        <th className="py-1.5 px-1.5 text-right">Unique / Removed</th>
                        <th className="py-1.5 px-1.5 text-right">Monthly / PRs</th>
                        <th className="py-1.5 px-1.5 text-right">Concordance</th>
                        <th className="py-1.5 px-1.5">Session Coverage Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {Object.entries(trackD.pit_universe.by_index || {}).map(([code, info]) => (
                        <tr key={code} className="hover:bg-slate-800/35">
                          <td className="py-1.5 px-1.5 text-white font-bold">{info.display_name}</td>
                          <td className="py-1.5 px-1.5 text-right text-slate-300">{info.expected_constituents}</td>
                          <td className="py-1.5 px-1.5 text-right text-sky-300">{info.min_resolved_count}–{info.max_resolved_count}</td>
                          <td className="py-1.5 px-1.5 text-right text-slate-200">{info.unique_historical_identities} / <span className="text-amber-300">{info.removed_historical_identities}</span></td>
                          <td className="py-1.5 px-1.5 text-right text-slate-300">{info.direct_monthly_snapshots} mo · {info.official_rebalance_prs_applied} PR</td>
                          <td className="py-1.5 px-1.5 text-right text-emerald-300">
                            {info.monthly_cross_validation ? `${info.monthly_cross_validation.pre_reconcile_concordance_pct}%` : 'PR Replay'}
                          </td>
                          <td className="py-1.5 px-1.5 text-[10px]">
                            {Object.entries(info.session_status_counts || {}).map(([st, cnt]) => (
                              <span
                                key={st}
                                className={`mr-1.5 px-1.5 py-0.5 rounded border ${
                                  st === 'SOURCE_VERIFIED_PIT'
                                    ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                                    : st === 'RECONSTRUCTED_OFFICIAL_CIRCULARS'
                                      ? 'bg-sky-500/15 text-sky-300 border-sky-500/35'
                                      : 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                                }`}
                              >
                                {st}: {cnt}
                              </span>
                            ))}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Before vs After Point-in-Time Backtest Comparison */}
              {trackD.pit_backtest_comparison.rows.length > 0 && (
                <div className="nse-panel p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-xs font-semibold text-white">
                        Backtest Comparison: Before vs After Point-in-Time Correction (5D NextOpen→Close)
                      </h3>
                      <p className="text-[11px] text-slate-400">
                        Before ({trackD.pit_backtest_comparison.before_experiment_id?.slice(0, 8)} Current-501 Snapshot) vs After ({trackD.pit_backtest_comparison.after_experiment_id?.slice(0, 8)} PIT-Corrected: {(trackD.pit_backtest_comparison.after_data_depth?.pit_excluded_late_entrant_stock_days ?? 0).toLocaleString()} future-entrant stock-days excluded, {(trackD.pit_backtest_comparison.after_data_depth?.pit_included_removed_member_stock_days ?? 0).toLocaleString()} removed-member stock-days added).
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setShowAllPitRows((v) => !v)}
                      className="nse-ghost-btn text-[11px] font-mono"
                    >
                      {showAllPitRows ? 'Show Key 8 Factors' : `Show All ${trackD.pit_backtest_comparison.rows.length} Hypotheses`}
                    </button>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-[11px] font-mono">
                      <thead>
                        <tr className="text-slate-400 border-b border-slate-800 text-left">
                          <th className="py-1.5 px-1.5">Hypothesis</th>
                          <th className="py-1.5 px-1.5 text-right">Before Spread</th>
                          <th className="py-1.5 px-1.5 text-right">PIT Spread</th>
                          <th className="py-1.5 px-1.5 text-right">PIT Δ</th>
                          <th className="py-1.5 px-1.5 text-right">Before → PIT t</th>
                          <th className="py-1.5 px-1.5 text-right">Before → PIT Net ExN</th>
                          <th className="py-1.5 px-1.5">PIT Verdict</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {trackD.pit_backtest_comparison.rows
                          .filter(
                            (r) =>
                              showAllPitRows ||
                              [
                                'H01_PROD_SCORE_90PT_TECH',
                                'H02_PROD_SCORE_WITH_EVENTS',
                                'H04_M01_BREAKOUT_CONFIRMED_20D_50D',
                                'H09_M05_DELIVERY_RATIO_20D',
                                'H11_M06_RS_VS_SECTOR_5D',
                                'H16_M11_PROMOTER_SAST_PIT_BUY',
                                'H18_RES_WEEKLY_REVERSAL_5D',
                                'H19_RES_1D_SHORT_REVERSAL',
                              ].includes(r.hypothesis_code)
                          )
                          .map((r) => (
                            <tr key={r.hypothesis_code} className="hover:bg-slate-800/35">
                              <td className="py-1.5 px-1.5 text-white font-semibold">{r.hypothesis_code}</td>
                              <td className="py-1.5 px-1.5 text-right text-slate-300">{fmtPct(r.before_d10_minus_d1_pct)}</td>
                              <td className={`py-1.5 px-1.5 text-right font-bold ${(r.after_d10_minus_d1_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                {fmtPct(r.after_d10_minus_d1_pct)}
                              </td>
                              <td className="py-1.5 px-1.5 text-right text-sky-300">{fmtPct(r.delta_spread_pct)}</td>
                              <td className="py-1.5 px-1.5 text-right text-slate-300">
                                {r.before_nw_t?.toFixed(2) ?? '—'} → <strong className="text-white">{r.after_nw_t?.toFixed(2) ?? '—'}</strong>
                              </td>
                              <td className="py-1.5 px-1.5 text-right text-slate-300">
                                {fmtPct(r.before_ex_nifty_net_pct)} → <span className={(r.after_ex_nifty_net_pct ?? 0) >= 0 ? 'text-emerald-300 font-bold' : 'text-rose-300'}>{fmtPct(r.after_ex_nifty_net_pct)}</span>
                              </td>
                              <td className="py-1.5 px-1.5">
                                <span className={`px-1.5 py-0.5 rounded border text-[10px] ${verdictBadge(r.after_verdict)}`}>
                                  {prettyVerdict(r.after_verdict)}
                                </span>
                              </td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Genuine 15m ORB/VWAP Execution Reconstruction & Parity Report */}
              {trackD.orb_vwap_parity.summary && (
                <div className="nse-panel p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-xs font-semibold text-white">
                        Genuine 15-Minute ORB / VWAP Execution Reconstruction &amp; Daily-Approximation Parity Report
                      </h3>
                      <p className="text-[11px] text-slate-400">
                        {trackD.orb_vwap_parity.summary.parity_interpretation}
                      </p>
                    </div>
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35">
                      {trackD.orb_vwap_parity.summary.fill_precision_label}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5 text-[11px] font-mono">
                    <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">15m Reconstructed Mean</div>
                      <div className="text-sm font-bold text-white mt-0.5">
                        Gross {fmtPct(trackD.orb_vwap_parity.summary.gross_return_mean_pct)} · Net {fmtPct(trackD.orb_vwap_parity.summary.net_return_mean_pct)}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        Win {trackD.orb_vwap_parity.summary.win_rate_pct}% · PF {trackD.orb_vwap_parity.summary.profit_factor ?? '—'} · Cost {trackD.orb_vwap_parity.summary.avg_statutory_cost_bps} bps
                      </div>
                    </div>
                    <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">Naive Daily Approximation</div>
                      <div className="text-sm font-bold text-rose-300 mt-0.5">
                        Gross {fmtPct(trackD.orb_vwap_parity.summary.daily_approx_gross_mean_pct)} · Net {fmtPct(trackD.orb_vwap_parity.summary.daily_approx_net_mean_pct)}
                      </div>
                      <div className="text-[10px] text-amber-300">
                        Overstatement Bias: {fmtPct(trackD.orb_vwap_parity.summary.execution_parity_gap_pct)} / trade
                      </div>
                    </div>
                    <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">Order Realism &amp; Friction</div>
                      <div className="text-sm font-bold text-sky-300 mt-0.5">
                        {trackD.orb_vwap_parity.summary.partial_fills} Partial · {trackD.orb_vwap_parity.summary.unfilled_orders} Unfilled
                      </div>
                      <div className="text-[10px] text-slate-500">
                        {trackD.orb_vwap_parity.summary.circuit_halt_skips} Halt/Circuit skips · {trackD.orb_vwap_parity.summary.gap_through_stop_count} Stop Gaps
                      </div>
                    </div>
                    <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">15m Ambiguity &amp; 1H Grid</div>
                      <div className="text-sm font-bold text-amber-300 mt-0.5">
                        {trackD.orb_vwap_parity.summary.same_candle_ambiguous_count} Ambiguous ({trackD.orb_vwap_parity.summary.same_candle_ambiguous_pct}%)
                      </div>
                      <div className="text-[10px] text-slate-500">
                        1H Valid: {(trackD.intraday_15m_summary.valid_complete_1h_bars_built ?? 0).toLocaleString()} · Inc: {(trackD.intraday_15m_summary.incomplete_1h_bars_flagged ?? 0).toLocaleString()}
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* Instrument Identity & Corporate Actions Adjustment Audit Strip */}
              <div className="nse-panel p-4 space-y-2 text-[11px] font-mono">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-semibold text-white font-sans">
                    Instrument Identity Master &amp; Corporate-Action Adjustment Verification
                  </h3>
                  <span className="text-emerald-300">
                    Splits/Bonuses Continuous: {trackD.corporate_action_audit.splits_and_bonuses_continuous_count ?? 0}/{trackD.corporate_action_audit.splits_and_bonuses_tested_count ?? 0} · Identity Rows: {trackD.instrument_identity_audit.persisted_identity_rows ?? 0}
                  </span>
                </div>
                <p className="text-slate-400 font-sans">
                  {trackD.corporate_action_audit.price_series_storage_audit?.provider_basis_disclosure}
                </p>
                <p className="text-amber-200/80 font-sans">
                  <strong>PIT Disclosure:</strong> {trackD.pit_universe.survivorship_disclosure}
                </p>
              </div>
            </>
          )}
        </div>
      )}

      {/* SECTION 8: TRACK E — MULTI-DAY (1-5 SESSION) SWING EXECUTION & PORTFOLIO VALIDATION */}
      {section === 'track_e' && (
        <div className="space-y-4">
          {!trackE ? (
            <div className="nse-panel p-4 text-xs font-mono text-slate-400">
              Loading Track E Multi-Day (1–5 Session) Swing Execution &amp; Portfolio Validation Audit…
            </div>
          ) : (
            <>
              {/* Dual Verdict & Governance Header */}
              <div className="nse-panel p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-white">
                      Track E — Multi-Day Swing Execution &amp; Portfolio Validation ({trackE.execution_mode})
                    </h3>
                    <p className="text-[11px] text-slate-400">
                      Canonical paper-only portfolio limits: max 3 concurrent, 0.35% risk/trade, 1.0% open risk, ≥25% cash reserve, max 30% position, max 1/sector, 1–5 session hold, ZERO ATR, no averaging down, no stop widening.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 font-mono text-[10px]">
                    <span className="px-2 py-1 rounded border bg-emerald-500/15 text-emerald-300 border-emerald-500/35">
                      Engineering: {trackE.portfolio_report.engineering_verdict || 'ENGINEERING_GO'}
                    </span>
                    <span
                      className={`px-2 py-1 rounded border ${
                        trackE.portfolio_report.trading_edge_verdict === 'DISCOVERY_PASS_AWAITING_FORWARD'
                          ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                          : 'bg-rose-500/15 text-rose-300 border-rose-500/35'
                      }`}
                    >
                      Trading Edge: {trackE.portfolio_report.trading_edge_verdict || 'TRADING_EDGE_NO_GO'}
                    </span>
                    <span className="px-2 py-1 rounded border bg-slate-800 text-slate-300 border-slate-700">
                      PG16: {trackE.db_persistence.experiments_persisted} Exps · {trackE.db_persistence.trades_persisted.toLocaleString()} Trades · {trackE.db_persistence.equity_points_persisted.toLocaleString()} Eq Pts
                    </span>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
                  <select
                    value={trackETierFilter}
                    onChange={(e) => setTrackETierFilter(e.target.value)}
                    className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
                    aria-label="Coverage Tier"
                  >
                    <option value="ALL">All Coverage Tiers</option>
                    <option value="STRICT_PIT_VERIFIED_12M_CORE">Strict 12M Source-Verified Core (65)</option>
                    <option value="RECONSTRUCTED_COMMON_3M_498">Broad 3M Reconstructed Sensitivity (497)</option>
                    <option value="FULL_3Y_PIT_DAILY_FALLBACK">Full 3Y PIT (Daily Fallback Flagged)</option>
                  </select>
                  <select
                    value={trackECostFilter}
                    onChange={(e) => setTrackECostFilter(e.target.value)}
                    className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
                    aria-label="Cost Scenario"
                  >
                    <option value="ALL">Both Cost Scenarios</option>
                    <option value="BASE">BASE All-In Cost</option>
                    <option value="CONSERVATIVE">CONSERVATIVE All-In Cost</option>
                  </select>
                  <span className="text-slate-400">
                    Trials tested (BH-FDR &amp; DSR adjusted): <strong className="text-white">{trackE.walk_forward_results.total_trials_evaluated ?? 0}</strong> · Clearing all gates:{' '}
                    <strong className="text-rose-300">{trackE.walk_forward_results.trials_clearing_all_gates ?? 0}</strong> · Purge: {trackE.walk_forward_results.purge_gap_sessions ?? 5}d
                  </span>
                </div>
              </div>

              {/* Immutable Experiment Matrix Table (Click any row to inspect full portfolio drill-down) */}
              <div className="nse-panel p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="text-xs font-semibold text-white">
                    Immutable Track E Portfolio Experiments (Click any row to inspect equity curve, holding paths &amp; walk-forward folds)
                  </h4>
                  <span className="text-[10px] font-mono text-slate-400">
                    Blocked Prohibited Methods: {(trackE.portfolio_report.prohibited_executable_methods_blocked || []).length} hard-locked OFF
                  </span>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-1.5">Hypothesis</th>
                        <th className="py-1.5 px-1.5">Coverage Tier</th>
                        <th className="py-1.5 px-1.5">Cost / Cap</th>
                        <th className="py-1.5 px-1.5 text-right">Trades</th>
                        <th className="py-1.5 px-1.5 text-right">Avg Hold</th>
                        <th className="py-1.5 px-1.5 text-right">Gross / Net</th>
                        <th className="py-1.5 px-1.5 text-right">vs Nifty</th>
                        <th className="py-1.5 px-1.5 text-right">Max DD</th>
                        <th className="py-1.5 px-1.5 text-right">NW t / FDR q</th>
                        <th className="py-1.5 px-1.5 text-right">DSR / Folds</th>
                        <th className="py-1.5 px-1.5">Verdict</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {trackEExperiments.map((e) => {
                        const isSel = activeTrackEExp?.experiment_id === e.experiment_id;
                        return (
                          <tr
                            key={e.experiment_id}
                            onClick={() => setSelectedTrackEExpId(e.experiment_id)}
                            className={`cursor-pointer transition-colors ${isSel ? 'bg-sky-500/15' : 'hover:bg-slate-800/40'}`}
                          >
                            <td className="py-1.5 px-1.5 text-white font-semibold">{e.hypothesis_code}</td>
                            <td className="py-1.5 px-1.5">
                              <span
                                className={`px-1.5 py-0.5 rounded border text-[10px] ${
                                  e.coverage_tier === 'STRICT_PIT_VERIFIED_12M_CORE'
                                    ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
                                    : e.coverage_tier === 'RECONSTRUCTED_COMMON_3M_498'
                                      ? 'bg-sky-500/10 text-sky-300 border-sky-500/30'
                                      : 'bg-amber-500/10 text-amber-300 border-amber-500/30'
                                }`}
                              >
                                {e.coverage_tier === 'STRICT_PIT_VERIFIED_12M_CORE'
                                  ? 'STRICT 12M CORE'
                                  : e.coverage_tier === 'RECONSTRUCTED_COMMON_3M_498'
                                    ? 'BROAD 3M RECON'
                                    : '3Y DAILY FALLBACK'}
                              </span>
                            </td>
                            <td className="py-1.5 px-1.5 text-slate-300">
                              {e.cost_scenario} · ₹{(e.initial_capital_inr / 100000).toFixed(0)}L
                            </td>
                            <td className="py-1.5 px-1.5 text-right text-slate-200">{e.filled_trades}</td>
                            <td className="py-1.5 px-1.5 text-right text-sky-300">{e.avg_holding_sessions.toFixed(2)}d</td>
                            <td className="py-1.5 px-1.5 text-right">
                              <span className="text-slate-400">{fmtPct(e.gross_return_pct)}</span> /{' '}
                              <span className={e.net_return_pct >= 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                                {fmtPct(e.net_return_pct)}
                              </span>
                            </td>
                            <td className={`py-1.5 px-1.5 text-right ${e.excess_vs_nifty_pct >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                              {fmtPct(e.excess_vs_nifty_pct)}
                            </td>
                            <td className="py-1.5 px-1.5 text-right text-rose-300">{fmtPct(e.max_drawdown_pct)}</td>
                            <td className="py-1.5 px-1.5 text-right text-slate-300">
                              {e.newey_west_t_stat != null ? e.newey_west_t_stat.toFixed(2) : '—'} / {e.fdr_q_value != null ? e.fdr_q_value.toFixed(3) : '—'}
                            </td>
                            <td className="py-1.5 px-1.5 text-right text-slate-300">
                              {e.deflated_sharpe_prob != null ? `${(e.deflated_sharpe_prob * 100).toFixed(0)}%` : '—'} · {e.positive_folds_count}/{e.total_folds_count}
                            </td>
                            <td className="py-1.5 px-1.5">
                              <span className={`px-1.5 py-0.5 rounded border text-[10px] ${verdictBadge(e.trading_edge_verdict)}`}>
                                {e.trading_edge_verdict}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Active Experiment Deep Drill-Down */}
              {activeTrackEExp && (
                <>
                  {/* KPI Strip for Selected Experiment */}
                  <div className="nse-panel p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h4 className="text-xs font-semibold text-white">
                          Selected Experiment: {activeTrackEExp.hypothesis_code} — {activeTrackEExp.coverage_tier} ({activeTrackEExp.cost_scenario}, ₹{activeTrackEExp.initial_capital_inr.toLocaleString()})
                        </h4>
                        <p className="text-[11px] text-slate-400">
                          {activeTrackEExp.hypothesis_title} · Window {activeTrackEExp.start_date} → {activeTrackEExp.end_date} ({activeTrackEExp.symbols_eligible} eligible symbols) · Exp ID <code className="text-sky-300">{activeTrackEExp.experiment_id.slice(0, 8)}</code> · Cfg <code className="text-sky-300">{activeTrackEExp.config_hash}</code>
                        </p>
                      </div>
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded border bg-slate-800 text-slate-300 border-slate-700">
                        Commit {activeTrackEExp.git_commit_hash}
                      </span>
                    </div>

                    <div className="grid grid-cols-2 md:grid-cols-6 gap-2.5 font-mono text-[11px]">
                      <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                        <div className="text-slate-400">Candidates / Fills</div>
                        <div className="text-sm font-bold text-white mt-0.5">
                          {activeTrackEExp.total_candidates} → {activeTrackEExp.filled_trades}
                        </div>
                        <div className="text-[10px] text-slate-500">
                          {activeTrackEExp.partial_fills} part · {activeTrackEExp.unfilled_orders} unfill · {activeTrackEExp.rejected_portfolio_constraints} risk-rej
                        </div>
                      </div>
                      <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                        <div className="text-slate-400">Gross vs Net Return</div>
                        <div className={`text-sm font-bold mt-0.5 ${activeTrackEExp.net_return_pct >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                          {fmtPct(activeTrackEExp.gross_return_pct)} → {fmtPct(activeTrackEExp.net_return_pct)}
                        </div>
                        <div className="text-[10px] text-slate-500">
                          Nifty BM: {fmtPct(activeTrackEExp.benchmark_nifty_net_pct)} (Ex {fmtPct(activeTrackEExp.excess_vs_nifty_pct)})
                        </div>
                      </div>
                      <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                        <div className="text-slate-400">All-In Cost Split</div>
                        <div className="text-sm font-bold text-amber-300 mt-0.5">
                          ₹{Math.round(activeTrackEExp.all_in_cost_total_inr).toLocaleString()} ({activeTrackEExp.avg_all_in_cost_bps} bps)
                        </div>
                        <div className="text-[10px] text-slate-500">
                          Stat ₹{Math.round(activeTrackEExp.statutory_cost_total_inr).toLocaleString()} · Fric ₹{Math.round(activeTrackEExp.friction_cost_total_inr).toLocaleString()}
                        </div>
                      </div>
                      <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                        <div className="text-slate-400">Win / PF / Expectancy</div>
                        <div className="text-sm font-bold text-white mt-0.5">
                          {activeTrackEExp.win_rate_pct}% · PF {activeTrackEExp.profit_factor ?? '—'}
                        </div>
                        <div className="text-[10px] text-slate-500">
                          ₹{activeTrackEExp.expectancy_inr.toFixed(0)}/tr · {activeTrackEExp.expectancy_r.toFixed(2)}R
                        </div>
                      </div>
                      <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                        <div className="text-slate-400">Drawdown &amp; Util</div>
                        <div className="text-sm font-bold text-rose-300 mt-0.5">
                          {fmtPct(activeTrackEExp.max_drawdown_pct)} ({activeTrackEExp.max_drawdown_duration_sessions}d)
                        </div>
                        <div className="text-[10px] text-slate-500">
                          Util {activeTrackEExp.avg_capital_utilization_pct}% · Turn {activeTrackEExp.turnover_multiple}x
                        </div>
                      </div>
                      <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                        <div className="text-slate-400">Hold Path &amp; Overnight</div>
                        <div className="text-sm font-bold text-sky-300 mt-0.5">
                          Avg {activeTrackEExp.avg_holding_sessions.toFixed(2)}d · {activeTrackEExp.overnight_trades_count} O/N
                        </div>
                        <div className="text-[10px] text-slate-500">
                          1d:{activeTrackEExp.holding_period_path_counts['1d'] ?? 0} 2d:{activeTrackEExp.holding_period_path_counts['2d'] ?? 0} 3d:{activeTrackEExp.holding_period_path_counts['3d'] ?? 0} 4d:{activeTrackEExp.holding_period_path_counts['4d'] ?? 0} 5d:{activeTrackEExp.holding_period_path_counts['5d'] ?? 0}
                        </div>
                      </div>
                    </div>

                    {/* Portfolio Equity Curve SVG vs Cost-Adjusted Nifty 50 */}
                    {activeTrackEExp.equity_curve_preview.length > 2 && (() => {
                      const pts = activeTrackEExp.equity_curve_preview;
                      const W = 900;
                      const H = 180;
                      const vals = pts.flatMap((p) => [p.equity_inr, p.benchmark_nifty_equity_inr]);
                      const minV = Math.min(...vals);
                      const maxV = Math.max(...vals);
                      const span = Math.max(maxV - minV, 1);
                      const toX = (i: number) => 40 + (i / Math.max(pts.length - 1, 1)) * (W - 60);
                      const toY = (v: number) => H - 22 - ((v - minV) / span) * (H - 40);
                      const portPath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${toX(i).toFixed(1)},${toY(p.equity_inr).toFixed(1)}`).join(' ');
                      const bmPath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${toX(i).toFixed(1)},${toY(p.benchmark_nifty_equity_inr).toFixed(1)}`).join(' ');
                      const baseY = toY(activeTrackEExp.initial_capital_inr);
                      return (
                        <div className="p-3 rounded bg-[#070b12] border border-slate-800 space-y-1.5">
                          <div className="flex flex-wrap items-center justify-between text-[11px] font-mono">
                            <span className="text-slate-300 font-semibold">Portfolio Equity Curve vs Cost-Adjusted Nifty 50 Benchmark</span>
                            <div className="flex items-center gap-3 text-[10px]">
                              <span className="text-sky-400">━━ Portfolio Net Equity (₹{pts[pts.length - 1].equity_inr.toLocaleString()})</span>
                              <span className="text-slate-400">┄┄ Nifty 50 Cost-Adj (₹{pts[pts.length - 1].benchmark_nifty_equity_inr.toLocaleString()})</span>
                            </div>
                          </div>
                          <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-44">
                            <line x1="40" y1={baseY} x2={W - 20} y2={baseY} stroke="#334155" strokeDasharray="3,3" strokeWidth="1" />
                            <path d={bmPath} fill="none" stroke="#94a3b8" strokeWidth="1.5" strokeDasharray="4,3" />
                            <path d={portPath} fill="none" stroke="#38bdf8" strokeWidth="2" />
                            <text x="4" y="20" fill="#94a3b8" fontSize="9">₹{Math.round(maxV / 1000)}k</text>
                            <text x="4" y={H - 18} fill="#94a3b8" fontSize="9">₹{Math.round(minV / 1000)}k</text>
                            <text x="40" y={H - 4} fill="#64748b" fontSize="9">{pts[0].trade_date}</text>
                            <text x={W - 85} y={H - 4} fill="#64748b" fontSize="9">{pts[pts.length - 1].trade_date}</text>
                          </svg>
                        </div>
                      );
                    })()}

                    {/* Walk-Forward Folds + Sector Exposure + Bootstrap Inference */}
                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                      <div className="p-3 rounded bg-[#070b12] border border-slate-800 space-y-2">
                        <div className="flex items-center justify-between text-[11px] font-mono">
                          <span className="text-white font-semibold">Purged Walk-Forward Folds (5-Session Purge)</span>
                          <span className="text-slate-400">
                            Boot 95% CI: [{activeTrackEExp.bootstrap.ci95_low_pct ?? '—'}%, {activeTrackEExp.bootstrap.ci95_high_pct ?? '—'}%] (p={activeTrackEExp.bootstrap.bootstrap_p_value_gt_zero ?? '—'})
                          </span>
                        </div>
                        <table className="w-full text-[10px] font-mono">
                          <thead>
                            <tr className="text-slate-400 border-b border-slate-800 text-left">
                              <th className="py-1">Fold</th>
                              <th className="py-1">Window</th>
                              <th className="py-1 text-right">Tr</th>
                              <th className="py-1 text-right">Net %</th>
                              <th className="py-1 text-right">Nifty %</th>
                              <th className="py-1 text-right">MDD</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-800/60">
                            {activeTrackEExp.walk_forward_folds.map((f) => (
                              <tr key={f.fold_index}>
                                <td className="py-1 text-slate-300">F{f.fold_index} {f.purge_gap_sessions_before > 0 ? `(p${f.purge_gap_sessions_before}d)` : ''}</td>
                                <td className="py-1 text-slate-400">{f.start_date}..{f.end_date}</td>
                                <td className="py-1 text-right text-slate-200">{f.filled_trades}</td>
                                <td className={`py-1 text-right font-bold ${f.portfolio_net_return_pct >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>{fmtPct(f.portfolio_net_return_pct)}</td>
                                <td className="py-1 text-right text-slate-400">{fmtPct(f.benchmark_nifty_return_pct)}</td>
                                <td className="py-1 text-right text-rose-300">{fmtPct(f.max_drawdown_pct)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>

                      <div className="p-3 rounded bg-[#070b12] border border-slate-800 space-y-2 text-[10px] font-mono">
                        <div className="flex items-center justify-between">
                          <span className="text-white font-semibold text-[11px]">Sector Exposure, Exit Reasons &amp; Opportunity Cost</span>
                          <span className="text-amber-300">
                            Rejected Opp Cost: {activeTrackEExp.opportunity_cost_counterfactual_mean_net_pct != null ? fmtPct(activeTrackEExp.opportunity_cost_counterfactual_mean_net_pct) : '—'}
                          </span>
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {Object.entries(activeTrackEExp.exit_reason_counts || {}).map(([k, v]) => (
                            <span key={k} className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                              {k}: <strong className="text-white">{v}</strong>
                            </span>
                          ))}
                        </div>
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {(activeTrackEExp.sector_exposure || []).slice(0, 6).map((s) => (
                            <span key={s.sector} className="px-1.5 py-0.5 rounded bg-sky-500/10 border border-sky-500/25 text-sky-200">
                              {s.sector}: {s.share_pct}%
                            </span>
                          ))}
                        </div>
                        <div className="text-slate-400 pt-1">
                          Data Basis: {Object.entries(activeTrackEExp.execution_data_basis_counts || {}).map(([k, v]) => `${k}=${v}`).join(' · ')} · Ambiguous Stop-First: {activeTrackEExp.same_candle_ambiguous_count} · CA-Held: {activeTrackEExp.corporate_action_affected_trades} (Div TSR ₹{activeTrackEExp.cash_dividend_tsr_total_inr})
                        </div>
                      </div>
                    </div>
                  </div>
                </>
              )}

              {/* Track D 8-Point Data Coverage Reconciliation Summary */}
              {trackE.data_coverage_audit?.track_d_reconciliation_8_points && (
                <div className="nse-panel p-4 space-y-2 text-[11px] font-mono">
                  <h4 className="text-xs font-semibold text-white font-sans">
                    Track D 8-Point Data Coverage Reconciliation (SQL-Verified in PostgreSQL 16)
                  </h4>
                  <div className="grid grid-cols-1 md:grid-cols-4 gap-2">
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">PG16 Membership Intervals</div>
                      <div className="text-emerald-300 font-bold">
                        {trackE.data_coverage_audit.track_d_reconciliation_8_points['1_membership_interval_discrepancy']?.final_report_and_postgresql_count} verified
                      </div>
                      <div className="text-[10px] text-slate-500">Coalesced from 1,074 interim overlaps</div>
                    </div>
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">Removed Members Unrecovered</div>
                      <div className="text-amber-300 font-bold">
                        {trackE.data_coverage_audit.track_d_reconciliation_8_points['4_removed_delisted_11_without_ohlcv']?.unrecovered_genuine_delisted_or_merged_count} genuine + {trackE.data_coverage_audit.track_d_reconciliation_8_points['4_removed_delisted_11_without_ohlcv']?.unrecovered_nse_demerger_placeholder_dummies_count} dummies
                      </div>
                      <div className="text-[10px] text-slate-500">GSPL, ISEC, JBCHEPHARM, TV18BRDCST</div>
                    </div>
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">Exhaustive Splits &amp; Bonuses</div>
                      <div className="text-emerald-300 font-bold">
                        {trackE.data_coverage_audit.track_d_reconciliation_8_points['8_corporate_actions_exhaustive_split_bonus_audit']?.exhaustive_continuous_adjusted}/{trackE.data_coverage_audit.track_d_reconciliation_8_points['8_corporate_actions_exhaustive_split_bonus_audit']?.track_e_exhaustive_splits_and_bonuses_total} continuous
                      </div>
                      <div className="text-[10px] text-slate-500">All 1,931 CA events reconciled</div>
                    </div>
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800">
                      <div className="text-slate-400">Unreconciled Index Sessions</div>
                      <div className="text-amber-300 font-bold">Next 50: 116 · Metal: 344</div>
                      <div className="text-[10px] text-slate-500">Excluded from Strict 12M Core sample</div>
                    </div>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
};
