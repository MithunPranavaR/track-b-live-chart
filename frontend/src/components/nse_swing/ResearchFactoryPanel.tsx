import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Beaker,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Database,
  Flame,
  Layers,
  Lightbulb,
  Lock,
  Play,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  XCircle,
} from 'lucide-react';
import {
  getRfE26IntegrityAudit,
  getRfE2EntryStudies,
  getRfE30Readiness,
  getRfExperimentDetail,
  getRfFeatures,
  getRfIdeas,
  getRfOverview,
  listRfExperiments,
  postRfAiCycle,
  postRfCustomThresholdGrid,
  postRfRunAudit,
  postRfRunCombinations,
  postRfRunStage0,
  postRfRunStage1,
  postRfRunZoo,
  postRfSubmitIdea,
} from '../../lib/nse-swing-api';

type RfTab = 'command' | 'features' | 'zoo_grid' | 'registry' | 'ideas';

const fmtPct = (v: number | null | undefined, digits = 2) => {
  if (v == null || Number.isNaN(v)) return '—';
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%`;
};

const fmtInr = (v: number | null | undefined) => {
  if (v == null || Number.isNaN(v)) return '—';
  return `₹${Math.round(v).toLocaleString('en-IN')}`;
};

const verdictBadge = (verdict: string) => {
  switch (verdict) {
    case 'PASS_ALL_GATES':
    case 'SANITY_PASS':
    case 'RESEARCH_INTEGRITY_GO':
    case 'PRE_REGISTERED_E3':
      return 'bg-emerald-500/12 text-emerald-300 border-emerald-500/35';
    case 'REJECTED_KILLED_BY_COSTS':
    case 'GROSS_EDGE_KILLED_BY_COSTS':
    case 'CONSOLIDATED_DUPLICATE':
      return 'bg-amber-500/12 text-amber-300 border-amber-500/35';
    case 'REJECTED_OVERFIT_OR_FRAGILE':
    case 'STRONG_GROSS_SIGNAL':
    case 'REGIME_DEPENDENT':
      return 'bg-sky-500/12 text-sky-300 border-sky-500/35';
    case 'BACKFILLED_HISTORICAL':
      return 'bg-indigo-500/12 text-indigo-300 border-indigo-500/35';
    case 'MISSING_DATA_FEED':
    case 'PARTIAL_DATA_FEED':
      return 'bg-slate-800/70 text-slate-300 border-slate-700/70';
    default:
      return 'bg-rose-500/12 text-rose-300 border-rose-500/35';
  }
};

const scopeBadge = (scope: string | null | undefined) => {
  switch (scope) {
    case 'SWING_1_TO_5D':
      return 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30';
    case 'EXPERIMENTAL_GRID_SWING':
      return 'bg-amber-500/10 text-amber-300 border-amber-500/30';
    case 'POSITIONAL_OUT_OF_SCOPE':
    case 'INTRADAY_OUT_OF_SCOPE':
      return 'bg-rose-500/10 text-rose-300 border-rose-500/30';
    default:
      return 'bg-slate-800/60 text-slate-300 border-slate-700/60';
  }
};

const LOSS_SEGMENT_COLORS = [
  'bg-rose-500',
  'bg-amber-500',
  'bg-sky-500',
  'bg-violet-500',
  'bg-cyan-500',
  'bg-orange-500',
  'bg-pink-500',
  'bg-slate-500',
];

/** Pure-SVG Institutional Equity Curve vs Nifty 50 with Hover Inspector & Drawdown Shading */
const EquityCurveSvg: React.FC<{ points: any[] }> = ({ points }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const chart = useMemo(() => {
    if (!points || points.length < 2) return null;
    const step = points.length > 260 ? Math.ceil(points.length / 260) : 1;
    const sampled = points.filter((_, i) => i % step === 0 || i === points.length - 1);
    const w = 780;
    const h = 195;
    const padL = 56;
    const padR = 14;
    const padT = 14;
    const padB = 26;
    const innerW = w - padL - padR;
    const innerH = h - padT - padB;

    const eqVals = sampled.map((p) => Number(p.equity_inr || 300000));
    const bmVals = sampled.map((p) => Number(p.benchmark_equity_inr || 300000));
    const minV = Math.min(...eqVals, ...bmVals) * 0.995;
    const maxV = Math.max(...eqVals, ...bmVals) * 1.005;
    const span = Math.max(1, maxV - minV);

    const xOf = (i: number) => padL + (i / Math.max(1, sampled.length - 1)) * innerW;
    const yOf = (v: number) => padT + innerH - ((v - minV) / span) * innerH;

    const eqPath = sampled.map((p, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(Number(p.equity_inr)).toFixed(1)}`).join(' ');
    const bmPath = sampled.map((p, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(Number(p.benchmark_equity_inr)).toFixed(1)}`).join(' ');
    const areaPath = `${eqPath} L${xOf(sampled.length - 1).toFixed(1)},${(padT + innerH).toFixed(1)} L${padL},${(padT + innerH).toFixed(1)} Z`;

    const yTicks = [0, 0.33, 0.66, 1].map((f) => ({
      v: minV + f * span,
      y: padT + innerH - f * innerH,
    }));
    return { sampled, w, h, padL, padR, padT, padB, innerW, innerH, xOf, yOf, eqPath, bmPath, areaPath, yTicks };
  }, [points]);

  if (!chart) return null;
  const active = hoverIdx != null ? chart.sampled[hoverIdx] : chart.sampled[chart.sampled.length - 1];
  const activeX = hoverIdx != null ? chart.xOf(hoverIdx) : null;

  return (
    <div className="rounded-xl bg-[#060a12] border border-slate-800/90 p-3.5 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
        <div className="flex items-center gap-3">
          <span className="font-semibold text-white flex items-center gap-1.5">
            <TrendingUp size={13} className="text-sky-400" />
            Portfolio Equity Curve vs Nifty 50
          </span>
          <span className="flex items-center gap-1 text-sky-300">
            <span className="inline-block w-2.5 h-0.5 bg-sky-400" /> Strategy
          </span>
          <span className="flex items-center gap-1 text-slate-400">
            <span className="inline-block w-2.5 h-0.5 border-t border-dashed border-slate-400" /> Nifty 50
          </span>
        </div>
        {active && (
          <div className="flex flex-wrap items-center gap-3 text-[10px] tabular-nums">
            <span className="text-slate-400">{active.trade_date}</span>
            <span className="text-sky-300 font-semibold">Eq: {fmtInr(active.equity_inr)}</span>
            <span className="text-slate-400">Nifty: {fmtInr(active.benchmark_equity_inr)}</span>
            <span className="text-rose-300">DD: -{Number(active.drawdown_pct || 0).toFixed(2)}%</span>
            <span className="text-slate-400">Pos: {active.open_positions}</span>
          </div>
        )}
      </div>

      <svg
        viewBox={`0 0 ${chart.w} ${chart.h}`}
        className="w-full h-48 select-none overflow-visible"
        onMouseLeave={() => setHoverIdx(null)}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const relX = ((e.clientX - rect.left) / rect.width) * chart.w;
          const frac = Math.max(0, Math.min(1, (relX - chart.padL) / Math.max(1, chart.innerW)));
          setHoverIdx(Math.round(frac * (chart.sampled.length - 1)));
        }}
      >
        <defs>
          <linearGradient id="rfEqGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.22" />
            <stop offset="100%" stopColor="#38bdf8" stopOpacity="0.01" />
          </linearGradient>
        </defs>
        {chart.yTicks.map((t, i) => (
          <g key={i}>
            <line x1={chart.padL} x2={chart.w - chart.padR} y1={t.y} y2={t.y} stroke="#1e293b" strokeWidth="0.7" />
            <text x={chart.padL - 6} y={t.y + 3} textAnchor="end" fill="#64748b" fontSize="9" fontFamily="monospace">
              ₹{(t.v / 1000).toFixed(0)}k
            </text>
          </g>
        ))}
        <path d={chart.areaPath} fill="url(#rfEqGrad)" />
        <path d={chart.bmPath} fill="none" stroke="#64748b" strokeWidth="1.25" strokeDasharray="4 3" />
        <path d={chart.eqPath} fill="none" stroke="#38bdf8" strokeWidth="1.8" />
        {activeX != null && active && (
          <g>
            <line x1={activeX} x2={activeX} y1={chart.padT} y2={chart.padT + chart.innerH} stroke="#475569" strokeWidth="0.9" strokeDasharray="2 2" />
            <circle cx={activeX} cy={chart.yOf(Number(active.equity_inr))} r="3.5" fill="#38bdf8" stroke="#060a12" strokeWidth="1.5" />
          </g>
        )}
        <text x={chart.padL} y={chart.h - 6} fill="#64748b" fontSize="9" fontFamily="monospace">
          {chart.sampled[0]?.trade_date}
        </text>
        <text x={chart.w - chart.padR} y={chart.h - 6} textAnchor="end" fill="#64748b" fontSize="9" fontFamily="monospace">
          {chart.sampled[chart.sampled.length - 1]?.trade_date}
        </text>
      </svg>
    </div>
  );
};

export const ResearchFactoryPanel: React.FC = () => {
  const [tab, setTab] = useState<RfTab>('command');
  const [broker, setBroker] = useState<'ZERODHA' | 'UPSTOX'>('ZERODHA');
  const [overview, setOverview] = useState<any>(null);
  const [integrity, setIntegrity] = useState<any>(null);
  const [e30Readiness, setE30Readiness] = useState<any>(null);
  const [features, setFeatures] = useState<any[]>([]);
  const [experiments, setExperiments] = useState<any[]>([]);
  const [expTotal, setExpTotal] = useState(0);
  const [expSearch, setExpSearch] = useState('');
  const [expKindFilter, setExpKindFilter] = useState<string>('ALL');
  const [expVerdictFilter, setExpVerdictFilter] = useState<string>('ALL');
  const [expScopeFilter, setExpScopeFilter] = useState<string>('ALL');
  const [includeOutOfScope, setIncludeOutOfScope] = useState<boolean>(false);
  const [expPage, setExpPage] = useState<number>(1);
  const [ideas, setIdeas] = useState<any[]>([]);
  const [showArchivedIdeas, setShowArchivedIdeas] = useState<boolean>(false);
  const [entryStudies, setEntryStudies] = useState<any[]>([]);
  const [selectedExp, setSelectedExp] = useState<any>(null);
  const [featFamilyFilter, setFeatFamilyFilter] = useState<string>('ALL');
  const [featSearch, setFeatSearch] = useState<string>('');
  const [showAuditTable, setShowAuditTable] = useState<boolean>(false);
  const [showGridSandbox, setShowGridSandbox] = useState<boolean>(false);

  const [loading, setLoading] = useState(true);
  const [runningAction, setRunningAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: 'info' | 'success' | 'error'; text: string } | null>(null);

  // Interactive ±X% Threshold & Grid Tester (Strictly <= 5 NSE sessions CNC)
  const [gridBuyDrop, setGridBuyDrop] = useState(5.0);
  const [gridSellRise, setGridSellRise] = useState(4.0);
  const [gridAnchor, setGridAnchor] = useState<'LAST_FILL' | 'ROLLING_HIGH_20D' | 'FIXED_INITIAL'>('LAST_FILL');
  const [gridTrend, setGridTrend] = useState<'ABOVE_200EMA' | 'NONE' | 'BELOW_200EMA'>('ABOVE_200EMA');
  const [gridMaxTranchesSym, setGridMaxTranchesSym] = useState(2);
  const [gridMaxTotal, setGridMaxTotal] = useState(12);
  const [gridMaxHold, setGridMaxHold] = useState(5);
  const [gridStopPct, setGridStopPct] = useState(6.0);
  const [customGridResult, setCustomGridResult] = useState<any>(null);

  // User Submit Idea form
  const [ideaTitle, setIdeaTitle] = useState('');
  const [ideaHyp, setIdeaHyp] = useState('');
  const [ideaRat, setIdeaRat] = useState('');
  const [ideaMaxHold, setIdeaMaxHold] = useState(5);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [ov, intg, e30, ft, ex, id, es] = await Promise.all([
        getRfOverview(),
        getRfE26IntegrityAudit().catch(() => null),
        getRfE30Readiness().catch(() => null),
        getRfFeatures(),
        listRfExperiments({
          kind: expKindFilter,
          verdict: expVerdictFilter,
          scope_category: expScopeFilter,
          include_out_of_scope: includeOutOfScope,
          page: 1,
          page_size: 200,
        }),
        getRfIdeas(),
        getRfE2EntryStudies().catch(() => ({ total: 0, items: [] })),
      ]);
      setOverview(ov);
      setIntegrity(intg);
      setE30Readiness(e30);
      setFeatures(ft.items || []);
      setExperiments(ex.items || []);
      setExpTotal(ex.total || 0);
      setIdeas(id.items || []);
      setEntryStudies(es.items || []);
    } catch (e: any) {
      setBanner({ kind: 'error', text: e?.message || 'Failed loading Research Factory' });
    } finally {
      setLoading(false);
    }
  }, [expKindFilter, expVerdictFilter, expScopeFilter, includeOutOfScope]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') setSelectedExp(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const runAction = async (label: string, fn: () => Promise<any>, onDone?: (res: any) => void) => {
    setRunningAction(label);
    setBanner(null);
    try {
      const res = await fn();
      onDone?.(res);
      await loadAll();
    } catch (e: any) {
      setBanner({ kind: 'error', text: e?.message || `${label} failed` });
    } finally {
      setRunningAction(null);
    }
  };

  const inspectExperiment = async (expId: string) => {
    try {
      const det = await getRfExperimentDetail(expId);
      setSelectedExp(det);
    } catch (e: any) {
      setBanner({ kind: 'error', text: e?.message || 'Failed loading experiment detail' });
    }
  };

  const families = useMemo(() => {
    const set = new Set<string>(['ALL']);
    for (const f of features) set.add(f.family);
    return Array.from(set);
  }, [features]);

  const filteredFeatures = useMemo(() => {
    const q = featSearch.trim().toLowerCase();
    return features.filter(
      (f) =>
        (featFamilyFilter === 'ALL' || f.family === featFamilyFilter) &&
        (!q ||
          String(f.canonical_name || '').toLowerCase().includes(q) ||
          String(f.feature_code || '').toLowerCase().includes(q))
    );
  }, [features, featFamilyFilter, featSearch]);

  const zooExperiments = useMemo(
    () => experiments.filter((e) => e.experiment_kind === 'STAGE2_STRATEGY_ZOO' || e.experiment_kind === 'STAGE3_COMBINATION'),
    [experiments]
  );

  const filteredExperiments = useMemo(() => {
    const q = expSearch.trim().toLowerCase();
    if (!q) return experiments;
    return experiments.filter(
      (e) =>
        String(e.title || '').toLowerCase().includes(q) ||
        String(e.strategy_family || '').toLowerCase().includes(q) ||
        String(e.experiment_kind || '').toLowerCase().includes(q) ||
        String(e.config_hash || '').toLowerCase().includes(q)
    );
  }, [experiments, expSearch]);

  const pageSize = 20;
  const totalPages = Math.max(1, Math.ceil(filteredExperiments.length / pageSize));
  const pagedExperiments = useMemo(
    () => filteredExperiments.slice((expPage - 1) * pageSize, expPage * pageSize),
    [filteredExperiments, expPage]
  );

  useEffect(() => {
    setExpPage(1);
  }, [expSearch, expKindFilter, expVerdictFilter, expScopeFilter, includeOutOfScope]);

  const activeIdeas = useMemo(
    () => ideas.filter((i) => i.status === 'PRE_REGISTERED_E3' || i.status === 'PROPOSED'),
    [ideas]
  );
  const archivedIdeas = useMemo(
    () => ideas.filter((i) => i.status !== 'PRE_REGISTERED_E3' && i.status !== 'PROPOSED'),
    [ideas]
  );

  if (loading && !overview) {
    return (
      <div className="rounded-xl bg-[#070b14] border border-slate-800/80 p-10 text-center text-xs font-mono text-slate-400">
        Initializing Institutional Quant Research Factory &amp; Integrity Ledger...
      </div>
    );
  }

  const gLedger = overview?.global_trial_ledger || {};
  const holdout = overview?.sealed_holdout || {};
  const audit = overview?.latest_data_audit || {};
  const stage0 = overview?.stage0_sanity || null;
  const placeboForBroker = overview?.placebo_benchmarks?.[broker] || {};
  const msBroker = overview?.multi_seed_placebo?.[broker] || {};
  const recon = overview?.universe_reconciliation || {};
  const trialCls = overview?.trial_classification || {};
  const integrityVerdict = integrity?.research_integrity_verdict || 'PENDING_AUDIT';
  const integrityChecks: any[] = integrity?.checks || [];
  const integrityPassedCount = integrityChecks.filter((c) => c.passed).length;
  const shortlistV1: Record<string, any> = integrity?.reconciled_shortlist_v1 || {};

  return (
    <div className="space-y-4">
      {/* ===================================================================== */}
      {/* INSTITUTIONAL COMMAND HEADER & GOVERNANCE DECK                        */}
      {/* ===================================================================== */}
      <div className="rounded-xl bg-[#070b14]/95 border border-slate-800/90 shadow-lg shadow-black/30 p-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-7 h-7 rounded-lg bg-sky-500/12 border border-sky-500/30 flex items-center justify-center text-sky-400">
                <Beaker size={15} />
              </div>
              <h2 className="text-[15px] font-semibold tracking-tight text-white">
                NSE Swing Quant Research Factory
              </h2>
              <span className={`px-2 py-0.5 rounded-md border font-mono text-[10px] font-semibold flex items-center gap-1 ${verdictBadge(integrityVerdict)}`}>
                <ShieldCheck size={11} />
                {integrityVerdict.replace(/_/g, ' ')}
              </span>
              <span className="px-2 py-0.5 rounded-md bg-sky-500/10 text-sky-300 border border-sky-500/30 font-mono text-[10px] flex items-center gap-1">
                <Lock size={9} /> 1–5D CNC ONLY
              </span>
              <span className="px-2 py-0.5 rounded-md bg-emerald-500/10 text-emerald-300 border border-emerald-500/25 font-mono text-[10px] flex items-center gap-1">
                <Lock size={9} /> Holdout {holdout.sealed_start}..{holdout.sealed_end} ({holdout.used_count ?? 0} uses)
              </span>
            </div>
            <p className="text-[11px] text-slate-400">
              Append-only paper research ledger · Strictly cash-equity long-only (1–5 NSE sessions, CNC delivery charges) · Zero live broker order routes.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
            {/* Sleek Segmented Broker Toggle */}
            <div className="inline-flex rounded-lg bg-[#04070d] p-0.5 border border-slate-800">
              {(['ZERODHA', 'UPSTOX'] as const).map((bp) => (
                <button
                  key={bp}
                  type="button"
                  onClick={() => setBroker(bp)}
                  className={`px-2.5 py-1 rounded-md text-[11px] transition-all ${
                    broker === bp
                      ? 'bg-sky-500/20 text-sky-300 border border-sky-500/40 font-semibold'
                      : 'text-slate-400 hover:text-slate-200 border border-transparent'
                  }`}
                >
                  {bp === 'ZERODHA' ? 'Zerodha CNC' : 'Upstox CNC'}
                </button>
              ))}
            </div>

            <button
              type="button"
              disabled={runningAction !== null}
              onClick={() =>
                runAction('Stage 0 Sanity', () => postRfRunStage0(), (r) =>
                  setBanner({
                    kind: r.all_passed ? 'success' : 'error',
                    text: `Stage 0 Sanity Suite finished: ${r.passed_count}/${r.total_checks} checks PASSED.`,
                  })
                )
              }
              className="px-2.5 py-1.5 rounded-lg bg-[#0b1220] hover:bg-slate-800/90 border border-slate-800 text-slate-200 flex items-center gap-1.5 text-[11px] transition-colors"
            >
              {runningAction === 'Stage 0 Sanity' ? <RefreshCw size={12} className="animate-spin text-sky-400" /> : <CheckCircle2 size={12} className="text-emerald-400" />}
              <span>Stage 0</span>
            </button>
            <button
              type="button"
              disabled={runningAction !== null}
              onClick={() =>
                runAction('Stage 1 Singles', () => postRfRunStage1({ broker_profile: broker }), (r) =>
                  setBanner({
                    kind: 'success',
                    text: `Stage 1 screened ${r.batch_count} single features (${broker}). Global trials: ${r.global_total_trials}.`,
                  })
                )
              }
              className="px-2.5 py-1.5 rounded-lg bg-[#0b1220] hover:bg-slate-800/90 border border-slate-800 text-slate-200 flex items-center gap-1.5 text-[11px] transition-colors"
            >
              {runningAction === 'Stage 1 Singles' ? <RefreshCw size={12} className="animate-spin text-sky-400" /> : <Play size={12} className="text-sky-400" />}
              <span>Stage 1</span>
            </button>
            <button
              type="button"
              disabled={runningAction !== null}
              onClick={() =>
                runAction('Strategy Zoo + Combos', async () => {
                  const z = await postRfRunZoo({ broker_profile: broker });
                  const c = await postRfRunCombinations({ broker_profile: broker });
                  const ai = await postRfAiCycle();
                  return { z, c, ai };
                }, ({ z, c, ai }) =>
                  setBanner({
                    kind: 'success',
                    text: `Strategy Zoo (${z.zoo_count}), Combos (${c.combinations_tested}), AI Loop (${ai.ideas_proposed} new) persisted (${broker}).`,
                  })
                )
              }
              className="px-3 py-1.5 rounded-lg bg-sky-500/20 hover:bg-sky-500/30 border border-sky-500/45 text-sky-200 font-semibold flex items-center gap-1.5 text-[11px] transition-colors"
            >
              {runningAction === 'Strategy Zoo + Combos' ? <RefreshCw size={12} className="animate-spin" /> : <Flame size={12} />}
              <span>Run Zoo &amp; AI</span>
            </button>
          </div>
        </div>

        {banner && (
          <div
            className={`px-3 py-2 rounded-lg text-[11px] font-mono border ${
              banner.kind === 'error'
                ? 'bg-rose-500/10 border-rose-500/30 text-rose-300'
                : banner.kind === 'success'
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
                : 'bg-sky-500/10 border-sky-500/30 text-sky-300'
            }`}
          >
            {banner.text}
          </div>
        )}

        {/* Crisp 6-Card Monospace Telemetry Grid */}
        <div className="grid grid-cols-2 md:grid-cols-6 gap-2.5 tabular-nums">
          <div className="rounded-lg bg-[#05080f] border border-slate-800/80 border-l-2 border-l-sky-500/70 px-3 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-mono">Global Trials</div>
            <div className="text-lg font-bold font-mono text-white mt-0.5">{gLedger.total_trials_count ?? 0}</div>
            <div className="text-[10px] font-mono text-slate-400">
              {gLedger.backfilled_historical_trials ?? 0} prior + {gLedger.new_factory_trials ?? 0} new
            </div>
          </div>
          <div className={`rounded-lg bg-[#05080f] border border-slate-800/80 border-l-2 px-3 py-2.5 ${integrityVerdict === 'RESEARCH_INTEGRITY_GO' ? 'border-l-emerald-500/80' : 'border-l-amber-500/80'}`}>
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-mono">Research Integrity</div>
            <div className={`text-xs font-bold font-mono mt-1.5 ${integrityVerdict === 'RESEARCH_INTEGRITY_GO' ? 'text-emerald-400' : 'text-amber-300'}`}>
              {integrityVerdict === 'RESEARCH_INTEGRITY_GO' ? 'INTEGRITY GO' : integrityVerdict}
            </div>
            <div className="text-[10px] font-mono text-slate-400 mt-0.5">
              {integrityChecks.length ? `${integrityPassedCount}/${integrityChecks.length} E2.6 checks` : 'Phase E2.6 audit'}
            </div>
          </div>
          <div className="rounded-lg bg-[#05080f] border border-slate-800/80 border-l-2 border-l-rose-500/70 px-3 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-mono">Trading Edge</div>
            <div className={`text-xs font-bold font-mono mt-1.5 ${(overview?.counts?.passed_all_gates_swing ?? 0) > 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
              {(overview?.counts?.passed_all_gates_swing ?? 0) > 0 ? `${overview.counts.passed_all_gates_swing} PASSED` : 'NO VALIDATED EDGE'}
            </div>
            <div className="text-[10px] font-mono text-slate-400 mt-0.5">0 promoted · {overview?.gate_version}</div>
          </div>
          <div className="rounded-lg bg-[#05080f] border border-slate-800/80 border-l-2 border-l-indigo-500/70 px-3 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-mono">Risk Envelope V1</div>
            <div className="text-xs font-bold font-mono text-indigo-300 mt-1.5">≤3 Pos · 0.35% / 1%</div>
            <div className="text-[10px] font-mono text-slate-400 mt-0.5">≤75% cap · ≥₹10k · ≤5D</div>
          </div>
          <div className="rounded-lg bg-[#05080f] border border-slate-800/80 border-l-2 border-l-emerald-500/70 px-3 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-mono">Stage 0 Sanity</div>
            <div className={`text-sm font-bold font-mono mt-1 ${stage0?.all_passed ? 'text-emerald-400' : 'text-amber-300'}`}>
              {stage0 ? (stage0.all_passed ? '5 / 5 PASS' : 'CHECK REQ') : 'NOT RUN'}
            </div>
            <div className="text-[10px] font-mono text-slate-400 mt-0.5">Zero-lookahead proof</div>
          </div>
          <div className="rounded-lg bg-[#05080f] border border-slate-800/80 border-l-2 border-l-slate-500/70 px-3 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-mono">Cost &amp; Universe</div>
            <div className="text-xs font-bold font-mono text-slate-200 mt-1.5">{overview?.cost_model_version}</div>
            <div className="text-[10px] font-mono text-slate-400 mt-0.5">
              {recon.included_in_discovery_panel ?? 493}/{recon.canonical_unique_securities ?? 501} · SHA {overview?.cost_config_sha256}
            </div>
          </div>
        </div>

        {/* Visual Multi-Seed Placebo P05—Mean—P95 Range Strip */}
        {(Object.keys(msBroker?.by_horizon || {}).length > 0 || Object.keys(placeboForBroker).length > 0) && (
          <div className="rounded-lg bg-[#04070d] border border-slate-800/80 px-3.5 py-2.5 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono">
              <span className="text-slate-300 font-semibold uppercase tracking-wider">
                Multi-Seed Random-Entry Baseline ({broker} CNC · {msBroker?.n_seeds || 20} Seeds · P05 — Mean — P95)
              </span>
              <span className="text-slate-500">
                Placebo distance is non-inferential · Formal inference uses NW HAC &amp; 1,000-resample block bootstrap
              </span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 tabular-nums">
              {['1D', '2D', '3D', '4D', '5D'].map((hk) => {
                const ms = msBroker?.by_horizon?.[hk];
                const pl = placeboForBroker[hk];
                if (!ms && !pl) return null;
                const netVal = Number(ms ? ms.net_mean_pct : pl.net_expectancy_pct);
                const grossVal = Number(ms ? ms.gross_mean_pct : pl.gross_expectancy_pct);
                const p05 = ms?.net_p05_pct != null ? Number(ms.net_p05_pct) : netVal - 0.15;
                const p95 = ms?.net_p95_pct != null ? Number(ms.net_p95_pct) : netVal + 0.15;
                const mapX = (v: number) => Math.max(2, Math.min(98, ((v + 1.5) / 2.2) * 100));
                const leftPct = mapX(Math.min(p05, p95));
                const widthPct = Math.max(4, mapX(Math.max(p05, p95)) - leftPct);
                const dotPct = mapX(netVal);
                return (
                  <div key={hk} className="rounded-md bg-[#080d18] border border-slate-800/80 px-2.5 py-1.5 font-mono text-[10px] space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-sky-300">{hk}</span>
                      <span className="text-slate-500">G {fmtPct(grossVal, 2)}</span>
                      <span className={netVal >= 0 ? 'text-emerald-300 font-semibold' : 'text-rose-300 font-semibold'}>
                        {fmtPct(netVal, 2)}
                      </span>
                    </div>
                    <div className="relative h-1.5 rounded-full bg-slate-900 overflow-hidden">
                      <div
                        className="absolute top-0 bottom-0 rounded-full bg-sky-500/30"
                        style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                      />
                      <div
                        className="absolute top-0 bottom-0 w-1.5 rounded-full bg-sky-400"
                        style={{ left: `calc(${dotPct}% - 3px)` }}
                      />
                    </div>
                    <div className="flex justify-between text-[9px] text-slate-500">
                      <span>P05 {fmtPct(p05, 2)}</span>
                      <span>P95 {fmtPct(p95, 2)}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Sleek Pill Navigation */}
        <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t border-slate-800/80 text-[11px] font-mono">
          {[
            ['command', '1. Integrity & Command'],
            ['features', `2. Feature Evidence (${features.length})`],
            ['zoo_grid', `3. Entry Lab A–H & Zoo (${entryStudies.length + zooExperiments.length})`],
            ['registry', `4. Leaderboard & Graveyard (${expTotal})`],
            ['ideas', `5. Consolidated AI Backlog (${activeIdeas.length} Active / ${ideas.length})`],
          ].map(([k, lbl]) => (
            <button
              key={k}
              type="button"
              onClick={() => setTab(k as RfTab)}
              className={`px-3 py-1.5 rounded-lg border transition-all ${
                tab === k
                  ? 'bg-sky-500/18 text-sky-200 border-sky-500/45 font-semibold shadow-sm shadow-sky-950/50'
                  : 'bg-[#05080f] text-slate-400 border-slate-800/90 hover:text-slate-200 hover:border-slate-700'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {/* ===================================================================== */}
      {/* TAB 1: PHASE E3.0 READINESS, E2.6 INTEGRITY, RISK ENVELOPE & COMMAND  */}
      {/* ===================================================================== */}
      {tab === 'command' && (
        <div className="space-y-4">
          {/* Phase E3.0 Pre-Registered Replication & Data Readiness Panel */}
          {e30Readiness && Object.keys(e30Readiness.hypothesis_statuses || {}).length > 0 && (
            <div className="rounded-xl bg-[#070b14] border border-sky-500/30 p-4 space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                    <Sparkles size={15} className="text-sky-400" />
                    <span>Phase E3.0 — Pre-Registered Replication &amp; Data Readiness (H1 / H2 / H3)</span>
                  </h3>
                  <p className="text-[11px] font-mono text-slate-400 mt-0.5">
                    Zero synthetic Day-5 circuit fills · Planned vs Realized gap risk separated · Zerodha &amp; Upstox strictly separated · 15m controls restricted to valid 15m symbol-days
                  </p>
                </div>
                <span className="px-2.5 py-1 rounded-md border bg-rose-500/12 text-rose-300 border-rose-500/35 font-mono text-[10.5px] font-bold">
                  {e30Readiness.trading_edge_verdict || 'NO_VALIDATED_SWING_TRADING_EDGE'}
                </span>
              </div>

              {/* H1 / H2 / H3 Status Cards */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                {Object.entries(e30Readiness.hypothesis_statuses || {}).map(([hk, hv]: [string, any]) => (
                  <div key={hk} className="rounded-lg bg-[#05080f] border border-slate-800/90 p-3 space-y-1.5">
                    <div className="flex items-center justify-between gap-2 font-mono text-[10.5px]">
                      <span className="font-bold text-white">{hk}</span>
                      <span className={`px-1.5 py-0.5 rounded border text-[9.5px] font-bold ${hv.status === 'READY' ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' : hv.status === 'DATA_BLOCKED' ? 'bg-amber-500/15 text-amber-300 border-amber-500/35' : 'bg-rose-500/15 text-rose-300 border-rose-500/35'}`}>
                        {hv.status}
                      </span>
                    </div>
                    <div className="text-[11px] font-semibold text-slate-200 leading-snug">{hv.name}</div>
                    <p className="text-[10px] text-slate-400 leading-snug">{hv.reason}</p>
                  </div>
                ))}
              </div>

              {/* Head-to-Head Variant A vs Variant B Table (Lens 1 & Lens 2, Zerodha & Upstox) */}
              {Array.isArray(e30Readiness.ab_head_to_head) && e30Readiness.ab_head_to_head.length > 0 && (
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
                    <span className="font-semibold text-white">E3-H1 Head-to-Head: Variant A (09:15 Open) vs Variant B (15m VWAP) — Identical Candidate-Days</span>
                    <span className="text-amber-300/90 text-[10px]">Lens 1 = 353 signal-triggered symbols (31% contiguity) · Lens 2 = 65 unselected contiguous core</span>
                  </div>
                  <div className="overflow-x-auto rounded-lg border border-slate-800/80">
                    <table className="w-full text-[11px] tabular-nums">
                      <thead>
                        <tr className="bg-[#05080f] text-[10px] uppercase tracking-wider text-left font-mono text-slate-400">
                          <th className="py-2 px-2.5">15m Lens &amp; Broker</th>
                          <th className="py-2 px-2 text-right">Var A Net / t / OOS:IS</th>
                          <th className="py-2 px-2 text-right">Var B Net / Cost×2</th>
                          <th className="py-2 px-2 text-right">Δ (B − A)</th>
                          <th className="py-2 px-2 text-right">Var B t / OOS:IS</th>
                          <th className="py-2 px-2 text-right">15m-Restr. 200s p</th>
                          <th className="py-2 px-2 text-right">B Boot 95% CI</th>
                        </tr>
                      </thead>
                      <tbody className="font-mono">
                        {e30Readiness.ab_head_to_head.map((ab: any, idx: number) => {
                          const ci = ab.variant_b_boot_ci95 || [null, null];
                          return (
                            <tr
                              key={idx}
                              onClick={() => ab.variant_b_exp_id && inspectExperiment(ab.variant_b_exp_id)}
                              className="border-t border-slate-800/60 hover:bg-slate-800/35 cursor-pointer"
                            >
                              <td className="py-1.5 px-2.5 font-sans">
                                <span className="font-semibold text-white">{ab.lens}</span>{' '}
                                <span className="font-mono text-[10px] text-sky-300">({ab.broker_profile})</span>
                                <div className="text-[9.5px] font-mono text-slate-500">A n={ab.variant_a_trades} · B n={ab.variant_b_trades} · B delay {Number(ab.variant_b_delay_min || 0).toFixed(0)}m</div>
                              </td>
                              <td className="py-1.5 px-2 text-right text-slate-300">
                                {fmtPct(ab.variant_a_net_pct)} / {Number(ab.variant_a_nw_t || 0).toFixed(2)} / {ab.variant_a_oos_is ?? '—'}
                              </td>
                              <td className="py-1.5 px-2 text-right">
                                <span className={(ab.variant_b_net_pct ?? 0) >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                                  {fmtPct(ab.variant_b_net_pct)}
                                </span>
                                <span className="text-slate-500"> / </span>
                                <span className={(ab.variant_b_cost2x_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}>
                                  {fmtPct(ab.variant_b_cost2x_pct)}
                                </span>
                              </td>
                              <td className={`py-1.5 px-2 text-right font-bold ${(ab.delta_b_minus_a_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                                {fmtPct(ab.delta_b_minus_a_net_pct)}
                              </td>
                              <td className="py-1.5 px-2 text-right text-slate-200">
                                {Number(ab.variant_b_nw_t || 0).toFixed(2)} / {ab.variant_b_oos_is ?? '—'}
                              </td>
                              <td className="py-1.5 px-2 text-right text-slate-300">
                                {ab.variant_b_stop_tgt_15m_restricted_200s_p != null ? `p=${Number(ab.variant_b_stop_tgt_15m_restricted_200s_p).toFixed(4)}` : '—'}
                              </td>
                              <td className="py-1.5 px-2 text-right text-[10px] text-slate-300">
                                {ci[0] != null ? `[${fmtPct(ci[0], 2)}, ${fmtPct(ci[1], 2)}]` : '—'}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Quarantined E3-H3 Results (Zerodha & Upstox Strictly Separated) */}
              {e30Readiness.h3_quarantined_results?.ZERODHA && (
                <div className="space-y-1.5">
                  <div className="text-[11px] font-mono font-semibold text-white">
                    E3-H3 (EXPERIMENTAL_QUARANTINED) — Delivery ≥1.5x + 5D/20D Range Compression ≤0.65 + Large-Cap + Open Gap [−1.5%, +1.0%]
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-[11px] font-mono tabular-nums">
                    {(['ZERODHA', 'UPSTOX'] as const).map((bp) => {
                      const h3r = e30Readiness.h3_quarantined_results?.[bp];
                      if (!h3r) return null;
                      return (
                        <div
                          key={bp}
                          onClick={() => h3r.experiment_id && inspectExperiment(h3r.experiment_id)}
                          className="p-3 rounded-lg bg-[#05080f] border border-slate-800/90 hover:border-slate-700 cursor-pointer space-y-1.5"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-bold text-sky-300">{bp} CNC · Trial #{h3r.trial_number}</span>
                            <span className={`px-1.5 py-0.5 rounded border text-[9.5px] ${verdictBadge(h3r.gate_verdict)}`}>
                              {h3r.gates_passed}/{h3r.gates_total} · {h3r.gate_verdict}
                            </span>
                          </div>
                          <div className="grid grid-cols-4 gap-1.5 text-[10.5px]">
                            <div>n=<strong className="text-white">{h3r.total_trades}</strong></div>
                            <div>Net <strong className={(h3r.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{fmtPct(h3r.net_expectancy_pct)}</strong></div>
                            <div>2× <strong className={(h3r.cost_2x_net_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}>{fmtPct(h3r.cost_2x_net_pct)}</strong></div>
                            <div>NW t=<strong className="text-white">{Number(h3r.newey_west_t || 0).toFixed(2)}</strong></div>
                          </div>
                          <div className="text-[10px] text-slate-400">
                            IS/Purge/OOS: {h3r.trades_is}/{h3r.trades_purge_embargo}/{h3r.trades_oos} · OOS/IS {h3r.oos_to_is_ratio ?? '—'} · Max DD {h3r.max_drawdown_pct}% · Skeptic: <strong className="text-rose-300">{h3r.skeptic_verdict}</strong>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Phase E2.6 Research Integrity 8-Workstream Scorecard */}
          {integrityChecks.length > 0 && (
            <div className="rounded-xl bg-[#070b14] border border-slate-800/90 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                    <ShieldCheck size={15} className="text-emerald-400" />
                    <span>Phase E2.6 Research Integrity &amp; Execution Reconciliation Audit</span>
                  </h3>
                  <p className="text-[11px] font-mono text-slate-400 mt-0.5">
                    Audit-only remediation · Dust-order fix (Upstox 1D {integrity?.friction_upstox_1d_fix?.legacy_eq_wt_pct?.toFixed(2)}% → {integrity?.friction_upstox_1d_fix?.remediated_eq_wt_pct?.toFixed(2)}%) · Strict ≤5D hold · 100% mutually exclusive loss reconciliation
                  </p>
                </div>
                <span className={`px-2.5 py-1 rounded-md border font-mono text-[11px] font-bold ${verdictBadge(integrityVerdict)}`}>
                  {integrityVerdict} ({integrityPassedCount}/{integrityChecks.length})
                </span>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2">
                {integrityChecks.map((c: any) => (
                  <div
                    key={c.id}
                    className={`rounded-lg p-2.5 border text-[11px] space-y-1 ${
                      c.passed ? 'bg-emerald-500/[0.04] border-emerald-500/25' : 'bg-rose-500/10 border-rose-500/35'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1 font-mono text-[10px]">
                      <span className="font-bold text-slate-200 truncate">{c.id.replace(/_/g, ' ')}</span>
                      {c.passed ? (
                        <CheckCircle2 size={13} className="text-emerald-400 shrink-0" />
                      ) : (
                        <XCircle size={13} className="text-rose-400 shrink-0" />
                      )}
                    </div>
                    <p className="text-[10.5px] text-slate-400 leading-snug">{c.detail}</p>
                  </div>
                ))}
              </div>

              {/* Shortlisted Candidates under ENFORCED_SWING_RISK_ENVELOPE_V1 + 200-Seed 5-Control Matrix */}
              {Object.keys(shortlistV1).length > 0 && (
                <div className="pt-2 border-t border-slate-800/80 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
                    <span className="font-semibold text-white">
                      Controlled Reconciliation — ENFORCED_SWING_RISK_ENVELOPE_V1 (≤3 Pos · 0.35%/tr · ≤1.0% Agg · ≥₹10k · ≤5D) + 200-Seed Controls
                    </span>
                    <span className="text-slate-500">All 4 candidates remain research-only (0 promoted)</span>
                  </div>
                  <div className="overflow-x-auto rounded-lg border border-slate-800/80">
                    <table className="w-full text-[11px] tabular-nums">
                      <thead>
                        <tr className="bg-[#05080f] text-[10px] uppercase tracking-wider text-left font-mono text-slate-400">
                          <th className="py-2 px-2.5">Reconciled Candidate</th>
                          <th className="py-2 px-2 text-right">Trades</th>
                          <th className="py-2 px-2 text-right">Net / Cost×2</th>
                          <th className="py-2 px-2 text-right">Worst</th>
                          <th className="py-2 px-2 text-right">NW t / OOS:IS</th>
                          <th className="py-2 px-2 text-right">Same-Date EW</th>
                          <th className="py-2 px-2 text-right">Selection α</th>
                          <th className="py-2 px-2 text-right">Stop/Tgt 200s p</th>
                          <th className="py-2 px-2 text-right">Block-Boot 95% CI</th>
                          <th className="py-2 px-2 text-right">Risk Env</th>
                        </tr>
                      </thead>
                      <tbody className="font-mono">
                        {Object.entries(shortlistV1).map(([key, v]: [string, any]) => {
                          const c200 = v.controls_200seed || {};
                          const ci = c200.block_boot_ci95 || [null, null];
                          return (
                            <tr key={key} className="border-t border-slate-800/60 hover:bg-slate-800/30">
                              <td className="py-2 px-2.5 font-sans">
                                <div className="font-semibold text-white text-[11.5px]">{v.label}</div>
                                <div className="text-[10px] font-mono text-slate-500">
                                  {v.pit_qualification} · Max Pos {v.max_open_pos}/3 · Max Agg Risk {Number(v.max_agg_risk_pct || 0).toFixed(2)}% · Max Hold {v.max_hold_observed}D
                                </div>
                              </td>
                              <td className="py-2 px-2 text-right text-slate-200">{v.total_trades}</td>
                              <td className="py-2 px-2 text-right">
                                <span className={(v.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                                  {fmtPct(v.net_expectancy_pct)}
                                </span>
                                <span className="text-slate-500"> / </span>
                                <span className={(v.cost_2x_net_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}>
                                  {fmtPct(v.cost_2x_net_pct)}
                                </span>
                              </td>
                              <td className="py-2 px-2 text-right text-rose-300">{fmtPct(v.worst_trade_pct, 1)}</td>
                              <td className="py-2 px-2 text-right text-slate-200">
                                {Number(v.newey_west_t || 0).toFixed(2)} / {v.oos_to_is_ratio ?? '—'}
                              </td>
                              <td className="py-2 px-2 text-right text-slate-300">{fmtPct(c200.same_date_ew_net)}</td>
                              <td className={`py-2 px-2 text-right font-semibold ${(c200.stock_selection_alpha ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                                {fmtPct(c200.stock_selection_alpha)}
                              </td>
                              <td className="py-2 px-2 text-right text-slate-300">
                                {c200.stop_target_200_emp_p != null ? `p=${Number(c200.stop_target_200_emp_p).toFixed(4)}` : '—'}
                              </td>
                              <td className="py-2 px-2 text-right text-[10px] text-slate-300">
                                {ci[0] != null ? `[${fmtPct(ci[0], 2)}, ${fmtPct(ci[1], 2)}]` : '—'}
                              </td>
                              <td className="py-2 px-2 text-right">
                                <span className={`px-1.5 py-0.5 rounded text-[9px] border ${v.zero_breaches ? 'bg-emerald-500/12 text-emerald-300 border-emerald-500/35' : 'bg-rose-500/12 text-rose-300 border-rose-500/35'}`}>
                                  {v.zero_breaches ? '0 BREACH' : 'BREACH'}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Stage 0 Sanity Checks */}
          <div className="rounded-xl bg-[#070b14] border border-slate-800/90 p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <Activity size={14} className="text-emerald-400" />
                <span>Stage 0 Plumbing &amp; Zero-Lookahead Sanity Proof</span>
              </h3>
              <span className="font-mono text-[11px] text-slate-400">
                Discovery Window: {holdout.discovery_start} → {holdout.discovery_end}
              </span>
            </div>
            {stage0?.checks?.length ? (
              <div className="grid grid-cols-1 md:grid-cols-5 gap-2">
                {stage0.checks.map((c: any) => (
                  <div
                    key={c.check_id}
                    className={`p-2.5 rounded-lg border text-xs space-y-1 ${
                      c.passed ? 'bg-emerald-500/[0.04] border-emerald-500/25' : 'bg-rose-500/10 border-rose-500/35'
                    }`}
                  >
                    <div className="flex items-center justify-between font-mono text-[10px]">
                      <span className="font-bold text-white">{c.title}</span>
                      {c.passed ? <CheckCircle2 size={13} className="text-emerald-400 shrink-0" /> : <XCircle size={13} className="text-rose-400 shrink-0" />}
                    </div>
                    <p className="text-[10.5px] text-slate-400 leading-snug">{c.explanation}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="p-3 rounded-lg bg-[#05080f] border border-slate-800 text-xs font-mono text-slate-400">
                Click &ldquo;Stage 0&rdquo; above to run zero-lookahead and benchmark parity verification.
              </div>
            )}
          </div>

          {/* Locked Gates + Historical Trial Accounting */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="rounded-xl bg-[#070b14] border border-slate-800/90 p-4 space-y-2.5">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <ShieldAlert size={14} className="text-amber-400" />
                <span>Locked Promotion Gates ({overview?.gate_version})</span>
              </h3>
              <div className="grid grid-cols-2 gap-2 text-[11px] font-mono tabular-nums">
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">Trades: <strong className="text-white">IS ≥ 300 &amp; OOS ≥ 100</strong></div>
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">Net Exp: <strong className="text-white">≥ +0.30% / trade</strong></div>
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">Net PF: <strong className="text-white">≥ 1.35</strong></div>
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">OOS / IS: <strong className="text-white">≥ 0.60 (no flip)</strong></div>
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">Cost×2: <strong className="text-white">Still &gt; 0% net</strong></div>
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">Max DD: <strong className="text-white">≤ 18.0%</strong></div>
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">NW t &amp; FDR: <strong className="text-white">t ≥ 3.0 · q ≤ 0.10</strong></div>
                <div className="p-2 rounded-lg bg-[#05080f] border border-slate-800/80">DSR &amp; PBO: <strong className="text-white">DSR ≥ 0.95 · PBO ≤ 0.10</strong></div>
              </div>
            </div>

            <div className="rounded-xl bg-[#070b14] border border-slate-800/90 p-4 space-y-2.5">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <Database size={14} className="text-indigo-400" />
                <span>Cumulative Multiple-Testing Ledger ({gLedger.total_trials_count ?? 0} Trials)</span>
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[11px] font-mono tabular-nums">
                {Object.entries(gLedger.backfill_breakdown || {}).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between px-2.5 py-1.5 rounded-lg bg-[#05080f] border border-slate-800/80">
                    <span className="text-slate-400 truncate pr-2">{k.replace(/_/g, ' ')}</span>
                    <span className="text-indigo-300 font-bold shrink-0">{String(v)}</span>
                  </div>
                ))}
              </div>
              {Object.keys(trialCls.trials_by_category || {}).length > 0 && (
                <div className="flex flex-wrap gap-1.5 pt-1 text-[10px] font-mono">
                  {Object.entries(trialCls.trials_by_category || {}).map(([cat, cnt]) => (
                    <span key={cat} className={`px-2 py-0.5 rounded border ${scopeBadge(cat)}`}>
                      {cat}: {String(cnt)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Canonical 10-Index Universe Reconciliation (501 = 493 + 8) + Collapsible 13-Point Audit */}
          <div className="rounded-xl bg-[#070b14] border border-slate-800/90 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowAuditTable((v) => !v)}
              className="w-full px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-left hover:bg-slate-800/20 transition-colors"
            >
              <div className="flex items-center gap-2">
                {showAuditTable ? <ChevronDown size={14} className="text-sky-400" /> : <ChevronRight size={14} className="text-slate-400" />}
                <div>
                  <div className="text-sm font-semibold text-white">
                    Universe Reconciliation ({recon.canonical_unique_securities ?? 501} = {recon.included_in_discovery_panel ?? 493} + {recon.excluded_total ?? 8}) &amp; 13-Point Warehouse Audit
                  </div>
                  <div className="text-[11px] font-mono text-slate-400">
                    Dataset {audit.dataset_version} · Daily {audit.price_sessions}d · Delivery {audit.delivery_sessions}d · 15m Coverage: {integrity?.intraday_15m_summary?.symbols_ge_120_sessions ?? 65}/493 ({integrity?.intraday_15m_summary?.pct_of_493 ?? 13.2}%) ≥120d
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <span className={`px-2 py-0.5 rounded border font-mono text-[10px] ${recon.reconciles_100_pct ? 'bg-emerald-500/12 text-emerald-300 border-emerald-500/35' : 'bg-rose-500/12 text-rose-300 border-rose-500/35'}`}>
                  {recon.reconciles_100_pct ? '100% ACCOUNTED' : 'GAP'}
                </span>
              </div>
            </button>

            {showAuditTable && (
              <div className="border-t border-slate-800/80 p-4 space-y-4">
                <div className="flex justify-end">
                  <button
                    type="button"
                    disabled={runningAction !== null}
                    onClick={() => runAction('Refresh Audit', () => postRfRunAudit())}
                    className="px-2.5 py-1 rounded-lg bg-[#0b1220] border border-slate-800 text-[11px] font-mono text-slate-300 flex items-center gap-1.5"
                  >
                    <RefreshCw size={11} className={runningAction === 'Refresh Audit' ? 'animate-spin' : ''} />
                    <span>Refresh Warehouse Audit</span>
                  </button>
                </div>
                <div className="overflow-x-auto rounded-lg border border-slate-800/80">
                  <table className="w-full text-[11px]">
                    <thead>
                      <tr className="bg-[#05080f] text-[10px] uppercase tracking-wider text-left font-mono text-slate-400">
                        <th className="py-2 px-2.5">#</th>
                        <th className="py-2 px-2.5">Layer</th>
                        <th className="py-2 px-2.5">Status</th>
                        <th className="py-2 px-2.5">Verified Coverage</th>
                        <th className="py-2 px-2.5">Honest Limitation</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(audit.checklist || []).map((row: any) => (
                        <tr key={row.item_no} className="border-t border-slate-800/60">
                          <td className="py-1.5 px-2.5 font-mono text-slate-500">{row.item_no}</td>
                          <td className="py-1.5 px-2.5 font-semibold text-white">{row.area}</td>
                          <td className="py-1.5 px-2.5">
                            <span
                              className={`px-1.5 py-0.5 rounded border font-mono text-[9.5px] ${
                                row.status.startsWith('READY')
                                  ? 'bg-emerald-500/12 text-emerald-300 border-emerald-500/35'
                                  : row.status === 'PARTIAL'
                                  ? 'bg-amber-500/12 text-amber-300 border-amber-500/35'
                                  : 'bg-rose-500/12 text-rose-300 border-rose-500/35'
                              }`}
                            >
                              {row.status}
                            </span>
                          </td>
                          <td className="py-1.5 px-2.5 text-slate-300">{row.coverage}</td>
                          <td className="py-1.5 px-2.5 text-slate-400">{row.gap_note}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 2: FEATURE EVIDENCE CARDS                                         */}
      {/* ===================================================================== */}
      {tab === 'features' && (
        <div className="space-y-3">
          <div className="rounded-xl bg-[#070b14] border border-slate-800/90 p-3 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
            <div className="flex flex-wrap items-center gap-1.5">
              {families.map((fam) => (
                <button
                  key={fam}
                  type="button"
                  onClick={() => setFeatFamilyFilter(fam)}
                  className={`px-2.5 py-1 rounded-md border text-[10.5px] transition-colors ${
                    featFamilyFilter === fam
                      ? 'bg-sky-500/20 text-sky-200 border-sky-500/45 font-semibold'
                      : 'bg-[#05080f] text-slate-400 border-slate-800 hover:text-slate-200'
                  }`}
                >
                  {fam.replace(/_/g, ' ')}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <div className="relative">
                <Search size={12} className="absolute left-2.5 top-2 text-slate-500" />
                <input
                  value={featSearch}
                  onChange={(e) => setFeatSearch(e.target.value)}
                  placeholder="Search features..."
                  className="pl-7 pr-2.5 py-1 rounded-md bg-[#05080f] border border-slate-800 text-slate-200 text-[11px] w-44"
                />
              </div>
              <span className="text-slate-500 text-[11px]">{filteredFeatures.length}/{features.length}</span>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {filteredFeatures.map((f) => {
              const ev = f.evidence_card || {};
              const hasEv = ev.total_trades != null;
              return (
                <div key={f.feature_id} className="rounded-xl bg-[#070b14] border border-slate-800/90 hover:border-slate-700/90 transition-colors p-3.5 space-y-2.5 flex flex-col justify-between">
                  <div className="space-y-1.5">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="text-xs font-semibold text-white">{f.canonical_name}</div>
                        <div className="text-[10px] font-mono text-slate-500">
                          {f.feature_code} · {f.feature_role.replace(/_/g, ' ')}
                        </div>
                      </div>
                      <span className={`px-1.5 py-0.5 rounded border font-mono text-[9px] shrink-0 ${verdictBadge(f.empirical_status)}`}>
                        {f.empirical_status.replace(/_/g, ' ')}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-400 leading-snug">{f.economic_hypothesis}</p>
                    <div className="text-[10px] font-mono text-sky-300/85 bg-[#04070d] px-2 py-1 rounded border border-slate-800/80">
                      {f.formula_spec}
                    </div>
                  </div>

                  {hasEv ? (
                    <div className="space-y-2 pt-2 border-t border-slate-800/80 font-mono text-[11px] tabular-nums">
                      <div className="grid grid-cols-4 gap-1.5">
                        <div className="p-1.5 rounded bg-[#04070d] border border-slate-800/80">
                          <div className="text-[9px] text-slate-500">GROSS</div>
                          <div className={ev.gross_expectancy_pct >= 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                            {fmtPct(ev.gross_expectancy_pct)}
                          </div>
                        </div>
                        <div className="p-1.5 rounded bg-[#04070d] border border-slate-800/80">
                          <div className="text-[9px] text-slate-500">NET</div>
                          <div className={ev.net_expectancy_pct >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                            {fmtPct(ev.net_expectancy_pct)}
                          </div>
                        </div>
                        <div className="p-1.5 rounded bg-[#04070d] border border-slate-800/80">
                          <div className="text-[9px] text-slate-500">EXC PL</div>
                          <div className={(ev.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300 font-bold' : 'text-rose-300 font-bold'}>
                            {fmtPct(ev.excess_vs_placebo_net_pct)}
                          </div>
                        </div>
                        <div className="p-1.5 rounded bg-[#04070d] border border-slate-800/80">
                          <div className="text-[9px] text-slate-500">COST×2</div>
                          <div className={ev.cost_2x_expectancy_pct > 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                            {fmtPct(ev.cost_2x_expectancy_pct)}
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center justify-between text-[10px] text-slate-400">
                        <span>n={ev.total_trades} ({ev.hold_sessions}D)</span>
                        <span>Win {ev.win_rate_pct?.toFixed(1)}%</span>
                        <span>PF {ev.net_profit_factor?.toFixed(2)}</span>
                        <span>NW t={ev.newey_west_t ?? '—'}</span>
                      </div>
                      {ev.latest_experiment_id && (
                        <button
                          type="button"
                          onClick={() => inspectExperiment(ev.latest_experiment_id)}
                          className="w-full py-1.5 rounded-md bg-slate-800/60 hover:bg-sky-500/20 border border-slate-700/70 hover:border-sky-500/40 text-[10px] text-sky-300 transition-colors"
                        >
                          Inspect Equity, Loss Attribution &amp; Skeptic Audit →
                        </button>
                      )}
                    </div>
                  ) : (
                    <div className="pt-2 border-t border-slate-800/80 text-[10px] font-mono text-amber-300/85">
                      {f.empirical_status} ({f.input_source})
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 3: INTRADAY ENTRY LAB (A–H), STRATEGY ZOO & ±X% SANDBOX           */}
      {/* ===================================================================== */}
      {tab === 'zoo_grid' && (
        <div className="space-y-4">
          {/* Phase E2.2 Intraday-Confirmed Swing Entry Comparison (A..H) */}
          {entryStudies.length > 0 && (
            <div className="rounded-xl bg-[#070b14] border border-slate-800/90 overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-white">Intraday-Confirmed Swing Entry Lab (Variants A–H · Genuine 15m Bars · ≤5D CNC)</h3>
                  <div className="text-[11px] font-mono text-slate-400">
                    Next-bar-open fills · 2% bar volume partial-fill cap · Tagged PARTIAL_INTRADAY_15M_SUBSET (65/493 symbols ≥120d) · Variant H permanently rejected (OOS/IS 0.128)
                  </div>
                </div>
                <span className="px-2 py-0.5 rounded border bg-sky-500/12 text-sky-300 border-sky-500/35 font-mono text-[10px]">
                  {entryStudies.length} Variants
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-[11px] tabular-nums">
                  <thead>
                    <tr className="bg-[#05080f] text-[10px] uppercase tracking-wider text-left font-mono text-slate-400">
                      <th className="py-2 px-3">Variant</th>
                      <th className="py-2 px-2.5 text-right">Fill %</th>
                      <th className="py-2 px-2.5 text-right">Delay / vs Open</th>
                      <th className="py-2 px-2.5 text-right">1D / 3D / 5D Net</th>
                      <th className="py-2 px-2.5 text-right">Trades</th>
                      <th className="py-2 px-2.5 text-right">Net Exp</th>
                      <th className="py-2 px-2.5 text-right">Exc vs PL</th>
                      <th className="py-2 px-2.5 text-right">Cost×2</th>
                      <th className="py-2 px-2.5 text-right">Max DD</th>
                    </tr>
                  </thead>
                  <tbody className="font-mono">
                    {entryStudies.map((st) => {
                      const isVarH = st.entry_variant_code === 'H';
                      return (
                        <tr
                          key={st.study_id}
                          onClick={() => st.experiment_id && inspectExperiment(st.experiment_id)}
                          className={`border-t border-slate-800/60 hover:bg-slate-800/35 cursor-pointer ${isVarH ? 'opacity-70' : ''}`}
                        >
                          <td className="py-2 px-3 font-sans">
                            <div className="flex items-center gap-2">
                              <span className="font-semibold text-white">[{st.entry_variant_code}] {st.entry_variant_name}</span>
                              {isVarH && (
                                <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/35 font-mono text-[9px]">
                                  STABILITY FAIL (OOS/IS 0.128)
                                </span>
                              )}
                            </div>
                            <div className="text-[10px] font-mono text-slate-500">
                              {st.total_candidates} cands · {st.unfilled_candidates} unfilled · {st.partial_fills_count} partial · {st.pit_qualification}
                            </div>
                          </td>
                          <td className="py-2 px-2.5 text-right text-slate-200">{Number(st.fill_probability_pct || 0).toFixed(1)}%</td>
                          <td className="py-2 px-2.5 text-right text-slate-300">
                            {Number(st.avg_entry_delay_minutes || 0).toFixed(0)}m ·{' '}
                            <span className={(st.entry_price_diff_bps ?? 0) <= 0 ? 'text-emerald-300' : 'text-amber-300'}>
                              {(st.entry_price_diff_bps ?? 0) >= 0 ? '+' : ''}{Number(st.entry_price_diff_bps || 0).toFixed(0)}bp
                            </span>
                          </td>
                          <td className="py-2 px-2.5 text-right text-slate-300">
                            {fmtPct(st.ret_1d_net_pct, 2)} / {fmtPct(st.ret_3d_net_pct, 2)} / {fmtPct(st.ret_5d_net_pct, 2)}
                          </td>
                          <td className="py-2 px-2.5 text-right text-slate-200">{st.filled_trades}</td>
                          <td className={`py-2 px-2.5 text-right font-bold ${(st.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {fmtPct(st.net_expectancy_pct)}
                          </td>
                          <td className={`py-2 px-2.5 text-right font-semibold ${(st.excess_vs_matched_placebo_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                            {fmtPct(st.excess_vs_matched_placebo_pct)}
                          </td>
                          <td className={`py-2 px-2.5 text-right ${(st.cost_2x_net_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                            {fmtPct(st.cost_2x_net_pct)}
                          </td>
                          <td className="py-2 px-2.5 text-right text-rose-300">{st.max_drawdown_pct != null ? `${Number(st.max_drawdown_pct).toFixed(1)}%` : '—'}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Collapsible ±X% Swing Grid Sandbox */}
          <div className="rounded-xl bg-[#070b14] border border-slate-800/90 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowGridSandbox((v) => !v)}
              className="w-full px-4 py-3 flex items-center justify-between text-left hover:bg-slate-800/20 transition-colors"
            >
              <div className="flex items-center gap-2">
                {showGridSandbox ? <ChevronDown size={14} className="text-amber-400" /> : <ChevronRight size={14} className="text-slate-400" />}
                <Layers size={14} className="text-amber-400" />
                <span className="text-sm font-semibold text-white">Interactive ±X% Swing Grid Sandbox (EXPERIMENTAL_GRID_SWING · Max 1–5D CNC)</span>
              </div>
              <span className="text-[10px] font-mono text-amber-300/90">Click to test custom −X% / +Y% rules</span>
            </button>

            {showGridSandbox && (
              <div className="border-t border-slate-800/80 p-4 space-y-3">
                <div className="grid grid-cols-2 md:grid-cols-9 gap-2 text-xs font-mono items-end">
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Buy (−X%)</label>
                    <input type="number" step="0.5" min="1" max="20" value={gridBuyDrop} onChange={(e) => setGridBuyDrop(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-slate-700 text-white" />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Sell (+Y%)</label>
                    <input type="number" step="0.5" min="1" max="20" value={gridSellRise} onChange={(e) => setGridSellRise(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-slate-700 text-white" />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Stop (−Z%)</label>
                    <input type="number" step="1" min="2" max="20" value={gridStopPct} onChange={(e) => setGridStopPct(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-slate-700 text-white" />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Hold (1–5D)</label>
                    <input type="number" min="1" max="5" value={gridMaxHold} onChange={(e) => setGridMaxHold(Math.max(1, Math.min(5, Number(e.target.value))))} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-sky-700/70 text-sky-300 font-bold" />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Anchor</label>
                    <select value={gridAnchor} onChange={(e) => setGridAnchor(e.target.value as any)} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-slate-700 text-white">
                      <option value="LAST_FILL">Last Fill</option>
                      <option value="ROLLING_HIGH_20D">20D High</option>
                      <option value="FIXED_INITIAL">Fixed</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Trend</label>
                    <select value={gridTrend} onChange={(e) => setGridTrend(e.target.value as any)} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-slate-700 text-white">
                      <option value="ABOVE_200EMA">&gt; 200 EMA</option>
                      <option value="NONE">None</option>
                      <option value="BELOW_200EMA">&lt; 200 EMA</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Tr/Sym</label>
                    <input type="number" min="1" max="4" value={gridMaxTranchesSym} onChange={(e) => setGridMaxTranchesSym(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-slate-700 text-white" />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-1">Slots</label>
                    <input type="number" min="3" max="24" value={gridMaxTotal} onChange={(e) => setGridMaxTotal(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#05080f] border border-slate-700 text-white" />
                  </div>
                  <button
                    type="button"
                    disabled={runningAction !== null}
                    onClick={() =>
                      runAction(
                        'Custom Grid',
                        () =>
                          postRfCustomThresholdGrid({
                            buy_drop_pct: gridBuyDrop,
                            sell_rise_pct: gridSellRise,
                            anchor_mode: gridAnchor,
                            trend_filter: gridTrend,
                            max_tranches_per_symbol: gridMaxTranchesSym,
                            max_total_tranches: gridMaxTotal,
                            max_hold_sessions: gridMaxHold,
                            stop_loss_pct: gridStopPct,
                            broker_profile: broker,
                          }),
                        (r) => {
                          setCustomGridResult(r);
                          setBanner({
                            kind: 'info',
                            text: `${r.title} (${r.deduplicated_cached ? 'cached' : 'new'}) -> ${r.gate_verdict}`,
                          });
                        }
                      )
                    }
                    className="px-3 py-1.5 rounded-lg bg-sky-500/20 hover:bg-sky-500/30 border border-sky-500/45 text-sky-200 font-semibold flex items-center justify-center gap-1"
                  >
                    <Play size={11} />
                    <span>Run</span>
                  </button>
                </div>

                {customGridResult && (
                  <div className="p-3 rounded-lg bg-[#05080f] border border-slate-800 grid grid-cols-2 md:grid-cols-6 gap-2 text-[11px] font-mono tabular-nums">
                    <div>Trades: <strong className="text-white">{customGridResult.metrics?.total_trades}</strong></div>
                    <div>Win: <strong className="text-white">{customGridResult.metrics?.win_rate_pct}%</strong></div>
                    <div>Net/Tr: <strong className={(customGridResult.metrics?.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{fmtPct(customGridResult.metrics?.net_expectancy_pct)}</strong></div>
                    <div>Exc PL: <strong className={(customGridResult.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}>{fmtPct(customGridResult.excess_vs_placebo_net_pct)}</strong></div>
                    <div>Max DD: <strong className="text-rose-300">{customGridResult.metrics?.max_drawdown_pct}%</strong></div>
                    <div>Costs: <strong className="text-amber-300">{fmtInr(customGridResult.cost_decomposition?.total_cost_inr)}</strong></div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Zoo Comparison Table */}
          <div className="rounded-xl bg-[#070b14] border border-slate-800/90 overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-800/80 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">Strategy Zoo &amp; Orthogonal Combinations ({zooExperiments.length})</h3>
              <span className="font-mono text-[10.5px] text-slate-500">Click any row for Equity Curve, Loss Breakdown &amp; Skeptic Audit</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-[11px] tabular-nums">
                <thead>
                  <tr className="bg-[#05080f] text-[10px] uppercase tracking-wider text-left font-mono text-slate-400">
                    <th className="py-2 px-3">Strategy (≤5D CNC)</th>
                    <th className="py-2 px-2 text-right">Hold</th>
                    <th className="py-2 px-2 text-right">Trades</th>
                    <th className="py-2 px-2 text-right">Win %</th>
                    <th className="py-2 px-2 text-right">Net Exp</th>
                    <th className="py-2 px-2 text-right">Exc PL</th>
                    <th className="py-2 px-2 text-right">Cost×2</th>
                    <th className="py-2 px-2 text-right">Max DD</th>
                    <th className="py-2 px-2 text-right">NW t</th>
                    <th className="py-2 px-2.5">Verdict</th>
                  </tr>
                </thead>
                <tbody className="font-mono">
                  {zooExperiments.map((e) => (
                    <tr
                      key={e.experiment_id}
                      onClick={() => inspectExperiment(e.experiment_id)}
                      className="border-t border-slate-800/60 hover:bg-slate-800/35 cursor-pointer"
                    >
                      <td className="py-2 px-3 font-sans">
                        <div className="font-semibold text-white">{e.title}</div>
                        <div className="text-[10px] font-mono text-slate-500">{e.scope_category} · {e.broker_profile}</div>
                      </td>
                      <td className="py-2 px-2 text-right text-sky-300">{e.holding_horizon_days ? `${e.holding_horizon_days}D` : '—'}</td>
                      <td className="py-2 px-2 text-right text-slate-200">{e.total_trades}</td>
                      <td className="py-2 px-2 text-right text-slate-300">{e.win_rate_pct != null ? `${e.win_rate_pct.toFixed(1)}%` : '—'}</td>
                      <td className={`py-2 px-2 text-right font-bold ${(e.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>{fmtPct(e.net_expectancy_pct)}</td>
                      <td className={`py-2 px-2 text-right font-semibold ${(e.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>{fmtPct(e.excess_vs_placebo_net_pct)}</td>
                      <td className={`py-2 px-2 text-right ${(e.cost_2x_expectancy_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}`}>{fmtPct(e.cost_2x_expectancy_pct)}</td>
                      <td className="py-2 px-2 text-right text-rose-300">{e.max_drawdown_pct != null ? `${e.max_drawdown_pct.toFixed(1)}%` : '—'}</td>
                      <td className="py-2 px-2 text-right text-slate-200">{e.newey_west_t ?? '—'}</td>
                      <td className="py-2 px-2.5">
                        <span className={`px-1.5 py-0.5 rounded border text-[9px] ${verdictBadge(e.gate_verdict)}`}>{e.gate_verdict.replace(/_/g, ' ')}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 4: APPEND-ONLY LEADERBOARD & GRAVEYARD (SEARCH + PAGINATION)      */}
      {/* ===================================================================== */}
      {tab === 'registry' && (
        <div className="rounded-xl bg-[#070b14] border border-slate-800/90 overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
            <span className="text-sm font-sans font-semibold text-white">
              Append-Only Swing Leaderboard &amp; Graveyard ({filteredExperiments.length})
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search size={12} className="absolute left-2.5 top-2 text-slate-500" />
                <input
                  value={expSearch}
                  onChange={(e) => setExpSearch(e.target.value)}
                  placeholder="Search strategy or hash..."
                  className="pl-7 pr-2.5 py-1 rounded-md bg-[#05080f] border border-slate-800 text-slate-200 text-[11px] w-44"
                />
              </div>
              <label className="flex items-center gap-1.5 text-[10.5px] text-slate-300 cursor-pointer px-2 py-1 rounded-md bg-[#05080f] border border-slate-800">
                <input type="checkbox" checked={includeOutOfScope} onChange={(e) => setIncludeOutOfScope(e.target.checked)} />
                <span>Archive (&gt;5D/MIS)</span>
              </label>
              <select value={expScopeFilter} onChange={(e) => setExpScopeFilter(e.target.value)} className="px-2 py-1 rounded-md bg-[#05080f] border border-slate-800 text-slate-200 text-[11px]">
                <option value="ALL">All Scopes</option>
                <option value="SWING_1_TO_5D">Swing 1–5D</option>
                <option value="EXPERIMENTAL_GRID_SWING">Grid 1–5D</option>
                <option value="POSITIONAL_OUT_OF_SCOPE">Archive &gt;5D</option>
                <option value="INTRADAY_OUT_OF_SCOPE">Archive MIS</option>
              </select>
              <select value={expKindFilter} onChange={(e) => setExpKindFilter(e.target.value)} className="px-2 py-1 rounded-md bg-[#05080f] border border-slate-800 text-slate-200 text-[11px]">
                <option value="ALL">All Kinds</option>
                <option value="E3_PREREGISTERED_REPLICATION">E3.0 Pre-Registered</option>
                <option value="E26_RISK_ENVELOPE_AUDIT">E2.6 Risk Envelope V1</option>
                <option value="STAGE1_SINGLE_SIGNAL">Stage 1 Singles</option>
                <option value="STAGE2_STRATEGY_ZOO">Stage 2 Zoo / Grid</option>
                <option value="STAGE3_COMBINATION">Stage 3 Combos</option>
                <option value="E2_SWING_ENTRY_EXECUTION">E2.2 Intraday Entry</option>
                <option value="E2_HIGH_PAYOFF_CATALYST">E2.3 Catalysts</option>
                <option value="E2_CONDITIONAL_DISCOVERY">E2.4 Conditionals</option>
                <option value="BACKFILLED_HISTORICAL">Backfilled</option>
              </select>
              <select value={expVerdictFilter} onChange={(e) => setExpVerdictFilter(e.target.value)} className="px-2 py-1 rounded-md bg-[#05080f] border border-slate-800 text-slate-200 text-[11px]">
                <option value="ALL">All Verdicts</option>
                <option value="PASS_ALL_GATES">Passed All Gates</option>
                <option value="REJECTED_KILLED_BY_COSTS">Killed By Costs</option>
                <option value="REJECTED_OVERFIT_OR_FRAGILE">Overfit / Fragile</option>
                <option value="REJECTED_NO_EDGE">Rejected No Edge</option>
              </select>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-[11px] tabular-nums">
              <thead>
                <tr className="bg-[#05080f] text-[10px] uppercase tracking-wider text-left font-mono text-slate-400">
                  <th className="py-2 px-3">Trial</th>
                  <th className="py-2 px-3">Experiment</th>
                  <th className="py-2 px-2 text-right">Trades</th>
                  <th className="py-2 px-2 text-right">Net Exp</th>
                  <th className="py-2 px-2 text-right">Exc PL</th>
                  <th className="py-2 px-2 text-right">Cost×2</th>
                  <th className="py-2 px-2 text-right" title="Formal Newey-West HAC t-statistic">NW HAC t</th>
                  <th className="py-2 px-2 text-right" title="Non-inferential standardized distance across placebo seeds — NOT a formal t-stat">PL Dist (non-inf)</th>
                  <th className="py-2 px-2 text-right">DSR</th>
                  <th className="py-2 px-2.5">Verdict</th>
                </tr>
              </thead>
              <tbody className="font-mono">
                {pagedExperiments.map((e) => (
                  <tr
                    key={e.experiment_id}
                    onClick={() => inspectExperiment(e.experiment_id)}
                    className="border-t border-slate-800/60 hover:bg-slate-800/35 cursor-pointer"
                  >
                    <td className="py-2 px-3 text-slate-500">#{e.trial_number}</td>
                    <td className="py-2 px-3 font-sans">
                      <div className="font-semibold text-white">{e.title}</div>
                      <div className="text-[10px] font-mono text-slate-500">
                        {e.experiment_kind} · {e.broker_profile} · {e.holding_horizon_days ? `${e.holding_horizon_days}D` : '—'} · sha:{e.config_hash}
                      </div>
                    </td>
                    <td className="py-2 px-2 text-right text-slate-200">{e.total_trades}</td>
                    <td className={`py-2 px-2 text-right font-bold ${(e.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>{fmtPct(e.net_expectancy_pct)}</td>
                    <td className={`py-2 px-2 text-right font-semibold ${(e.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>{fmtPct(e.excess_vs_placebo_net_pct)}</td>
                    <td className={`py-2 px-2 text-right ${(e.cost_2x_expectancy_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}`}>{fmtPct(e.cost_2x_expectancy_pct)}</td>
                    <td className="py-2 px-2 text-right text-white font-semibold">{e.newey_west_t != null ? Number(e.newey_west_t).toFixed(2) : '—'}</td>
                    <td className="py-2 px-2 text-right text-slate-400">{e.placebo_z_score != null ? `${Number(e.placebo_z_score).toFixed(2)}σ` : '—'}</td>
                    <td className="py-2 px-2 text-right text-slate-300">{e.dsr_prob != null ? Number(e.dsr_prob).toFixed(3) : '—'}</td>
                    <td className="py-2 px-2.5">
                      <span className={`px-1.5 py-0.5 rounded border text-[9px] ${verdictBadge(e.gate_verdict)}`}>{e.gate_verdict.replace(/_/g, ' ')}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {totalPages > 1 && (
            <div className="px-4 py-2.5 border-t border-slate-800/80 flex items-center justify-between text-[11px] font-mono text-slate-400">
              <span>Page {expPage} / {totalPages} ({filteredExperiments.length} experiments)</span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={expPage <= 1}
                  onClick={() => setExpPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 rounded bg-[#05080f] border border-slate-800 disabled:opacity-40"
                >
                  Prev
                </button>
                <button
                  type="button"
                  disabled={expPage >= totalPages}
                  onClick={() => setExpPage((p) => Math.min(totalPages, p + 1))}
                  className="px-2.5 py-1 rounded bg-[#05080f] border border-slate-800 disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 5: CONSOLIDATED AI BACKLOG (3 ORTHOGONAL E3 + ARCHIVED DUPES)     */}
      {/* ===================================================================== */}
      {tab === 'ideas' && (
        <div className="space-y-4">
          <div className="rounded-xl bg-[#070b14] border border-slate-800/90 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Sparkles size={14} className="text-sky-400" />
                  <span>Pre-Registered E3 Hypotheses &amp; Research Memory</span>
                </h3>
                <p className="text-[11px] text-slate-400">
                  Phase E2.6 Skeptic consolidation permanently rejected Variant H (OOS/IS 0.128), flagged weak VIX &lt; 5D max (75.31% firing rate), and distilled 3 orthogonal pre-registered E3 hypotheses (0 records deleted).
                </p>
              </div>
              <button
                type="button"
                disabled={runningAction !== null}
                onClick={() =>
                  runAction('AI Researcher Cycle', () => postRfAiCycle(), (r) =>
                    setBanner({
                      kind: 'success',
                      text: `AI Researcher proposed ${r.ideas_proposed} new ideas (${r.duplicates_skipped} duplicates skipped).`,
                    })
                  )
                }
                className="px-2.5 py-1.5 rounded-lg bg-[#0b1220] border border-slate-800 text-[11px] font-mono text-slate-200 flex items-center gap-1.5"
              >
                <Lightbulb size={12} className="text-amber-400" />
                <span>Run AI Failure Diagnosis</span>
              </button>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!ideaTitle.trim() || !ideaHyp.trim()) return;
                void runAction(
                  'Submit Idea',
                  () =>
                    postRfSubmitIdea({
                      title: ideaTitle,
                      hypothesis_text: ideaHyp,
                      economic_rationale: ideaRat,
                      max_holding_sessions: ideaMaxHold,
                    }),
                  (r) => {
                    setIdeaTitle('');
                    setIdeaHyp('');
                    setIdeaRat('');
                    setBanner({
                      kind: 'success',
                      text: r.duplicate_skipped ? 'Duplicate hypothesis already exists in Research Memory.' : 'Saved new ≤5D swing hypothesis permanently.',
                    });
                  }
                );
              }}
              className="grid grid-cols-1 md:grid-cols-5 gap-2 text-xs"
            >
              <input value={ideaTitle} onChange={(e) => setIdeaTitle(e.target.value)} required placeholder="Swing Idea Title (≤5D CNC)" className="px-2.5 py-1.5 rounded-lg bg-[#05080f] border border-slate-800 text-white" />
              <input value={ideaHyp} onChange={(e) => setIdeaHyp(e.target.value)} required placeholder="Testable entry/exit hypothesis..." className="px-2.5 py-1.5 rounded-lg bg-[#05080f] border border-slate-800 text-white" />
              <input value={ideaRat} onChange={(e) => setIdeaRat(e.target.value)} placeholder="Economic rationale..." className="px-2.5 py-1.5 rounded-lg bg-[#05080f] border border-slate-800 text-white" />
              <select value={ideaMaxHold} onChange={(e) => setIdeaMaxHold(Number(e.target.value))} className="px-2.5 py-1.5 rounded-lg bg-[#05080f] border border-sky-700/60 text-sky-300 font-mono">
                {[1, 2, 3, 4, 5].map((h) => (
                  <option key={h} value={h}>Max Hold: {h}D CNC</option>
                ))}
              </select>
              <button type="submit" className="px-3 py-1.5 rounded-lg bg-sky-500/20 hover:bg-sky-500/30 border border-sky-500/45 text-sky-200 font-mono font-semibold">
                Save Idea
              </button>
            </form>
          </div>

          {/* Active & Pre-Registered E3 Cards */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {activeIdeas.map((id) => (
              <div key={id.idea_id} className="rounded-xl bg-[#070b14] border border-slate-800/90 p-3.5 space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="text-xs font-semibold text-white">{id.title}</div>
                  <div className="flex items-center gap-1 shrink-0 font-mono text-[9.5px]">
                    {Number(id.priority_score || 0) > 0 && (
                      <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                        P:{Number(id.priority_score).toFixed(0)}
                      </span>
                    )}
                    <span className={`px-1.5 py-0.5 rounded border ${verdictBadge(id.status)}`}>
                      {id.status}
                    </span>
                  </div>
                </div>
                <p className="text-[11px] text-slate-300 leading-relaxed">{id.hypothesis_text}</p>
                {(id.intended_entry_rule || id.intended_exit_rule) && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[10px] font-mono">
                    {id.intended_entry_rule && (
                      <div className="p-2 rounded bg-[#05080f] border border-slate-800 text-slate-300">
                        <span className="text-slate-500">Entry:</span> {id.intended_entry_rule}
                      </div>
                    )}
                    {id.intended_exit_rule && (
                      <div className="p-2 rounded bg-[#05080f] border border-slate-800 text-slate-300">
                        <span className="text-slate-500">Exit:</span> {id.intended_exit_rule}
                      </div>
                    )}
                  </div>
                )}
                {id.validation_method && (
                  <div className="text-[10px] font-mono text-amber-300/90 bg-amber-500/[0.05] border border-amber-500/20 rounded px-2 py-1">
                    {id.validation_method}
                  </div>
                )}
                <div className="flex items-center justify-between text-[10px] font-mono text-slate-500 pt-1 border-t border-slate-800/80">
                  <span>{id.data_readiness_status}</span>
                  <span>sha:{id.spec_hash}</span>
                </div>
              </div>
            ))}
          </div>

          {/* Collapsible Archived Duplicates & Permanently Rejected Variant H */}
          {archivedIdeas.length > 0 && (
            <div className="rounded-xl bg-[#070b14] border border-slate-800/90 overflow-hidden">
              <button
                type="button"
                onClick={() => setShowArchivedIdeas((v) => !v)}
                className="w-full px-4 py-2.5 flex items-center justify-between text-xs font-mono text-slate-400 hover:bg-slate-800/20"
              >
                <span className="flex items-center gap-2">
                  {showArchivedIdeas ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                  Consolidated Duplicates &amp; Permanently Rejected Archive ({archivedIdeas.length} preserved · 0 deleted)
                </span>
                <span>Click to inspect audit trail</span>
              </button>
              {showArchivedIdeas && (
                <div className="border-t border-slate-800/80 p-3 grid grid-cols-1 md:grid-cols-2 gap-2">
                  {archivedIdeas.map((id) => (
                    <div key={id.idea_id} className="p-2.5 rounded-lg bg-[#05080f] border border-slate-800/80 space-y-1 opacity-80">
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="font-semibold text-slate-300 truncate">{id.title}</span>
                        <span className={`px-1.5 py-0.5 rounded border font-mono text-[9px] shrink-0 ${verdictBadge(id.status)}`}>
                          {id.status}
                        </span>
                      </div>
                      <p className="text-[10px] font-mono text-slate-500">{id.skeptic_notes || id.learnings_summary}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* ===================================================================== */}
      {/* INSTITUTIONAL EXPERIMENT DETAIL INSPECTOR (CLICK OUTSIDE / ESC CLOSE) */}
      {/* ===================================================================== */}
      {selectedExp && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setSelectedExp(null)}
        >
          <div
            className="bg-[#090f1c] border border-slate-700/80 shadow-2xl rounded-2xl max-w-5xl w-full max-h-[88vh] overflow-y-auto p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-3">
              <div>
                <div className="text-base font-bold text-white">{selectedExp.title}</div>
                <div className="text-[11px] font-mono text-slate-400 mt-0.5 tabular-nums">
                  Trial #{selectedExp.trial_number} · {selectedExp.scope_category} ({selectedExp.holding_horizon_days ? `${selectedExp.holding_horizon_days}D` : '—'}) · {selectedExp.broker_profile} · Net {fmtPct(selectedExp.metrics?.net_expectancy_pct)} · Exc PL {fmtPct(selectedExp.excess_vs_placebo_net_pct)} · NW t={selectedExp.metrics?.newey_west_t ?? '—'}
                </div>
              </div>
              <span className={`px-2.5 py-1 rounded-md border font-mono text-xs font-semibold ${verdictBadge(selectedExp.gate_verdict)}`}>
                {selectedExp.gate_verdict}
              </span>
            </div>

            {/* Interactive SVG Equity Curve vs Nifty 50 */}
            {Array.isArray(selectedExp.equity_curve) && selectedExp.equity_curve.length >= 2 && (
              <EquityCurveSvg points={selectedExp.equity_curve} />
            )}

            {/* IS / Purge Embargo / OOS Trade Partition Visual Bar */}
            {(() => {
              const m = selectedExp.metrics || {};
              const tot = Number(m.total_trades || 0);
              const isT = Number(m.trades_is || 0);
              const oosT = Number(m.trades_oos || 0);
              const purgeT = m.trades_purge_embargo != null ? Number(m.trades_purge_embargo) : Math.max(0, tot - isT - oosT);
              if (tot <= 0) return null;
              return (
                <div className="rounded-xl bg-[#060a12] border border-slate-800/90 p-3 space-y-2 text-[11px] font-mono tabular-nums">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-white">Exact Trade Partition Reconciliation (IS + 5-Date Purge Embargo + OOS)</span>
                    <span className="text-emerald-300">
                      {isT} IS + {purgeT} Purge + {oosT} OOS = {isT + purgeT + oosT} / {tot} ({isT + purgeT + oosT === tot ? '100% RECONCILED' : 'CHECK'})
                    </span>
                  </div>
                  <div className="h-2.5 rounded-full overflow-hidden flex bg-slate-900">
                    <div className="bg-emerald-500/80" style={{ width: `${(isT / tot) * 100}%` }} title={`In-Sample: ${isT}`} />
                    <div className="bg-amber-500/85" style={{ width: `${(purgeT / tot) * 100}%` }} title={`Purge Embargo: ${purgeT}`} />
                    <div className="bg-sky-500/85" style={{ width: `${(oosT / tot) * 100}%` }} title={`Out-of-Sample: ${oosT}`} />
                  </div>
                </div>
              );
            })()}

            {/* 100%-Stacked Mutually Exclusive Primary Loss Attribution + Separated Non-Additive Secondary Tags */}
            {selectedExp.loss_attribution?.exclusive_primary_causes?.length > 0 && (
              <div className="rounded-xl bg-[#060a12] border border-slate-800/90 p-3.5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono tabular-nums">
                  <span className="font-semibold text-white">
                    Mutually Exclusive Primary Loss Attribution (100% Additive · {selectedExp.loss_attribution.losing_trades_count} Losing Trades = {fmtInr(selectedExp.loss_attribution.total_losing_pnl_inr)})
                  </span>
                  <span className={`px-2 py-0.5 rounded border text-[10px] ${selectedExp.loss_attribution.primary_reconciles_100_pct ? 'bg-emerald-500/12 text-emerald-300 border-emerald-500/35' : 'bg-rose-500/12 text-rose-300 border-rose-500/35'}`}>
                    {selectedExp.loss_attribution.primary_reconciles_100_pct ? 'SUM == 100% EXACT' : 'CHECK SUM'} · Coverage {selectedExp.loss_attribution.sample_coverage_pct ?? 100}%
                  </span>
                </div>

                {/* Stacked Bar */}
                <div className="h-3 rounded-full overflow-hidden flex bg-slate-900">
                  {selectedExp.loss_attribution.exclusive_primary_causes.map((f: any, idx: number) => (
                    <div
                      key={f.factor}
                      className={LOSS_SEGMENT_COLORS[idx % LOSS_SEGMENT_COLORS.length]}
                      style={{ width: `${Math.max(0.5, Number(f.share_of_losing_pnl_pct || 0))}%` }}
                      title={`${f.factor}: ${f.affected_count} trades · ${fmtInr(f.primary_loss_inr)} (${f.share_of_losing_pnl_pct}%)`}
                    />
                  ))}
                </div>

                {/* Primary Legend */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-1.5 text-[10.5px] font-mono tabular-nums">
                  {selectedExp.loss_attribution.exclusive_primary_causes.map((f: any, idx: number) => (
                    <div key={f.factor} className="px-2 py-1.5 rounded bg-[#0a101d] border border-slate-800/80 flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-slate-300 truncate">
                        <span className={`w-2 h-2 rounded-full shrink-0 ${LOSS_SEGMENT_COLORS[idx % LOSS_SEGMENT_COLORS.length]}`} />
                        <span className="truncate">{f.factor.replace(/_/g, ' ')}</span>
                      </span>
                      <span className="text-rose-300 shrink-0">
                        {f.affected_count} · {Number(f.share_of_losing_pnl_pct || 0).toFixed(1)}%
                      </span>
                    </div>
                  ))}
                </div>

                {/* Separated Non-Additive Secondary Diagnostic Tags */}
                {selectedExp.loss_attribution.overlapping_secondary_tags?.tags?.length > 0 && (
                  <div className="pt-2 border-t border-slate-800/80 space-y-1.5">
                    <div className="text-[10px] font-mono text-amber-300/85">
                      Overlapping Secondary Diagnostic Tags (Non-Additive — DO NOT sum ₹ across tags):
                    </div>
                    <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                      {selectedExp.loss_attribution.overlapping_secondary_tags.tags.slice(0, 10).map((tg: any) => (
                        <span key={tg.tag} className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
                          {tg.tag.replace(/_/g, ' ')}: <strong className="text-slate-100">{tg.affected_count}</strong>
                          {tg.pct_of_losing_trades != null ? ` (${tg.pct_of_losing_trades}%)` : ''}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Skeptic Challenges */}
            {selectedExp.skeptic_audit?.challenges?.length > 0 && (
              <div className="p-3 rounded-xl bg-rose-500/[0.08] border border-rose-500/30 space-y-1">
                <div className="text-xs font-bold text-rose-300 font-mono flex items-center gap-1.5">
                  <AlertTriangle size={13} />
                  <span>Independent Skeptic Audit: {selectedExp.skeptic_audit.verdict}</span>
                </div>
                {selectedExp.skeptic_audit.challenges.map((ch: string, idx: number) => (
                  <div key={idx} className="text-[11px] text-rose-200/90 font-mono">• {ch}</div>
                ))}
              </div>
            )}

            {/* Locked Pass Gates + Itemized Indian Cost Decomposition */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 tabular-nums">
              <div className="p-3 rounded-xl bg-[#060a12] border border-slate-800/90 space-y-1.5">
                <div className="text-xs font-semibold text-white font-mono">Locked Pass Gates</div>
                {(selectedExp.gate_checks || []).map((gc: any, idx: number) => (
                  <div key={idx} className="flex items-center justify-between text-[11px] font-mono border-t border-slate-800/60 pt-1">
                    <span className="text-slate-300">{gc.gate || gc.check_id}</span>
                    <span className={gc.passed ? 'text-emerald-400 font-bold' : 'text-rose-400'}>
                      {gc.passed ? 'PASS' : 'FAIL'} ({gc.observed || ''})
                    </span>
                  </div>
                ))}
              </div>

              <div className="p-3 rounded-xl bg-[#060a12] border border-slate-800/90 space-y-1.5">
                <div className="text-xs font-semibold text-white font-mono">Itemized Indian Statutory &amp; Broker Costs</div>
                {Object.entries(selectedExp.cost_decomposition || {}).map(([ck, cv]) => (
                  <div key={ck} className="flex items-center justify-between text-[11px] font-mono border-t border-slate-800/60 pt-1">
                    <span className="text-slate-400">{ck.replace(/_/g, ' ')}</span>
                    <span className="text-amber-300">₹{Number(cv || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Regime Breakdown */}
            {Object.keys(selectedExp.regime_breakdown || {}).length > 0 && (
              <div className="p-3 rounded-xl bg-[#060a12] border border-slate-800/90 space-y-1.5 tabular-nums">
                <div className="text-xs font-semibold text-white font-mono">Market Regime Performance Split</div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-[11px] font-mono">
                  {Object.entries(selectedExp.regime_breakdown).map(([rk, rv]: [string, any]) => (
                    <div key={rk} className="p-2 rounded-lg bg-[#0a101d] border border-slate-800/80">
                      <div className="text-slate-400 text-[10px]">{rk}</div>
                      <div className={(rv.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                        {fmtPct(rv.net_expectancy_pct)}
                      </div>
                      <div className="text-[10px] text-slate-500">{rv.trades} tr · Win {rv.win_rate_pct}%</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
