import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Beaker,
  CheckCircle2,
  Database,
  Flame,
  Layers,
  Lightbulb,
  Lock,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react';
import {
  getRfE2EntryStudies,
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
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35';
    case 'REJECTED_KILLED_BY_COSTS':
    case 'GROSS_EDGE_KILLED_BY_COSTS':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/35';
    case 'REJECTED_OVERFIT_OR_FRAGILE':
    case 'STRONG_GROSS_SIGNAL':
    case 'REGIME_DEPENDENT':
      return 'bg-sky-500/15 text-sky-300 border-sky-500/35';
    case 'BACKFILLED_HISTORICAL':
      return 'bg-indigo-500/15 text-indigo-300 border-indigo-500/35';
    case 'MISSING_DATA_FEED':
    case 'PARTIAL_DATA_FEED':
      return 'bg-slate-700/40 text-slate-300 border-slate-600/50';
    default:
      return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
  }
};

const scopeBadge = (scope: string | null | undefined) => {
  switch (scope) {
    case 'SWING_1_TO_5D':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35';
    case 'EXPERIMENTAL_GRID_SWING':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/35';
    case 'POSITIONAL_OUT_OF_SCOPE':
    case 'INTRADAY_OUT_OF_SCOPE':
      return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
    default:
      return 'bg-slate-700/40 text-slate-300 border-slate-600/40';
  }
};

export const ResearchFactoryPanel: React.FC = () => {
  const [tab, setTab] = useState<RfTab>('command');
  const [broker, setBroker] = useState<'ZERODHA' | 'UPSTOX'>('ZERODHA');
  const [overview, setOverview] = useState<any>(null);
  const [features, setFeatures] = useState<any[]>([]);
  const [experiments, setExperiments] = useState<any[]>([]);
  const [expTotal, setExpTotal] = useState(0);
  const [expKindFilter, setExpKindFilter] = useState<string>('ALL');
  const [expVerdictFilter, setExpVerdictFilter] = useState<string>('ALL');
  const [expScopeFilter, setExpScopeFilter] = useState<string>('ALL');
  const [includeOutOfScope, setIncludeOutOfScope] = useState<boolean>(false);
  const [ideas, setIdeas] = useState<any[]>([]);
  const [entryStudies, setEntryStudies] = useState<any[]>([]);
  const [selectedExp, setSelectedExp] = useState<any>(null);
  const [featFamilyFilter, setFeatFamilyFilter] = useState<string>('ALL');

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

  // User Submit Idea form (8-field swing spec)
  const [ideaTitle, setIdeaTitle] = useState('');
  const [ideaHyp, setIdeaHyp] = useState('');
  const [ideaRat, setIdeaRat] = useState('');
  const [ideaMaxHold, setIdeaMaxHold] = useState(5);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [ov, ft, ex, id, es] = await Promise.all([
        getRfOverview(),
        getRfFeatures(),
        listRfExperiments({
          kind: expKindFilter,
          verdict: expVerdictFilter,
          scope_category: expScopeFilter,
          include_out_of_scope: includeOutOfScope,
          page: 1,
          page_size: 120,
        }),
        getRfIdeas(),
        getRfE2EntryStudies().catch(() => ({ total: 0, items: [] })),
      ]);
      setOverview(ov);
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

  const filteredFeatures = useMemo(
    () => features.filter((f) => featFamilyFilter === 'ALL' || f.family === featFamilyFilter),
    [features, featFamilyFilter]
  );

  const zooExperiments = useMemo(
    () => experiments.filter((e) => e.experiment_kind === 'STAGE2_STRATEGY_ZOO' || e.experiment_kind === 'STAGE3_COMBINATION'),
    [experiments]
  );

  if (loading && !overview) {
    return (
      <div className="nse-panel p-8 text-center text-xs font-mono text-slate-400">
        Loading Quant Research Factory &amp; PostgreSQL Trial Ledger...
      </div>
    );
  }

  const gLedger = overview?.global_trial_ledger || {};
  const holdout = overview?.sealed_holdout || {};
  const audit = overview?.latest_data_audit || {};
  const stage0 = overview?.stage0_sanity || null;
  const placeboForBroker = overview?.placebo_benchmarks?.[broker] || {};
  const recon = overview?.universe_reconciliation || {};
  const trialCls = overview?.trial_classification || {};

  return (
    <div className="space-y-4">
      {/* Top Governance & Control Strip */}
      <div className="nse-panel p-4 space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-bold text-white flex items-center gap-2">
                <Beaker size={16} className="text-sky-400" />
                <span>NSE Swing — Strategy Research Factory</span>
              </h2>
              <span className="nse-pill bg-sky-500/15 text-sky-300 border-sky-500/40 font-mono text-[10px]">
                <Lock size={10} className="mr-1" /> {overview?.canonical_profile || 'SWING_CNC_1_TO_5_SESSIONS'} · MAX 5D CNC ONLY
              </span>
              <span className="nse-pill bg-amber-500/15 text-amber-300 border-amber-500/35 font-mono text-[10px]">
                PAPER-ONLY · APPEND-ONLY REGISTRY · ZERO LIVE ORDERS
              </span>
              <span className="nse-pill bg-emerald-500/10 text-emerald-300 border-emerald-500/30 font-mono text-[10px]">
                <Lock size={10} className="mr-1" /> Sealed Holdout: {holdout.sealed_start}..{holdout.sealed_end} ({holdout.used_count} uses)
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-1">
              Exclusively locked to long-only cash-equity swing trading (1–5 NSE sessions, CNC delivery charges only). MIS intraday &amp; &gt;5D positional strategies are excluded from active execution &amp; leaderboard (preserved transparently in audit archive). Every edge is measured as excess over matched-horizon random-entry placebo.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
            <select
              value={broker}
              onChange={(e) => setBroker(e.target.value as 'ZERODHA' | 'UPSTOX')}
              className="px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-slate-200 text-xs"
            >
              <option value="ZERODHA">Zerodha CNC (₹0 Brok + ₹15.34 DP)</option>
              <option value="UPSTOX">Upstox CNC (₹20 Brok + ₹23.60 DP)</option>
            </select>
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
              className="nse-ghost-btn text-xs"
            >
              {runningAction === 'Stage 0 Sanity' ? <RefreshCw size={12} className="animate-spin" /> : <CheckCircle2 size={12} />}
              <span>Run Stage 0 Sanity</span>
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
              className="nse-ghost-btn text-xs"
            >
              {runningAction === 'Stage 1 Singles' ? <RefreshCw size={12} className="animate-spin" /> : <Play size={12} />}
              <span>Run Stage 1 Singles</span>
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
                    text: `Strategy Zoo (${z.zoo_count}), Orthogonal Pairs (${c.combinations_tested}), and AI Researcher (${ai.ideas_proposed} new follow-ups) persisted (${broker}).`,
                  })
                )
              }
              className="nse-primary-btn text-xs"
              style={{ height: 30 }}
            >
              {runningAction === 'Strategy Zoo + Combos' ? <RefreshCw size={12} className="animate-spin" /> : <Flame size={12} />}
              <span>Run Zoo, Combos &amp; AI Loop</span>
            </button>
          </div>
        </div>

        {banner && (
          <div
            className={`p-2.5 rounded-lg text-xs font-mono border ${
              banner.kind === 'error'
                ? 'bg-rose-500/10 border-rose-500/35 text-rose-300'
                : banner.kind === 'success'
                ? 'bg-emerald-500/10 border-emerald-500/35 text-emerald-300'
                : 'bg-sky-500/10 border-sky-500/35 text-sky-300'
            }`}
          >
            {banner.text}
          </div>
        )}

        {/* Headline Governance KPIs */}
        <div className="grid grid-cols-2 md:grid-cols-6 gap-2.5 text-xs">
          <div className="nse-kpi-card">
            <div className="nse-kpi-label"><span>Global Trial Counter</span></div>
            <div className="nse-kpi-value font-mono text-white">{gLedger.total_trials_count ?? 0}</div>
            <div className="text-[10px] font-mono text-slate-400">
              {gLedger.backfilled_historical_trials ?? 0} backfilled + {gLedger.new_factory_trials ?? 0} new
            </div>
          </div>
          <div className="nse-kpi-card">
            <div className="nse-kpi-label"><span>Swing Trading Verdict</span></div>
            <div className={`text-xs font-bold font-mono mt-1 ${(overview?.counts?.passed_all_gates_swing ?? 0) > 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
              {(overview?.counts?.passed_all_gates_swing ?? 0) > 0 ? `${overview.counts.passed_all_gates_swing} PASS` : 'NO VALIDATED SWING EDGE'}
            </div>
            <div className="text-[10px] font-mono text-slate-400">Strict {overview?.gate_version} (≤5D CNC)</div>
          </div>
          <div className="nse-kpi-card">
            <div className="nse-kpi-label"><span>Stage 0 Sanity</span></div>
            <div className={`nse-kpi-value font-mono ${stage0?.all_passed ? 'text-emerald-400' : 'text-amber-300'}`}>
              {stage0 ? (stage0.all_passed ? '5 / 5 PASS' : 'CHECK REQ') : 'NOT RUN'}
            </div>
            <div className="text-[10px] font-mono text-slate-400">Plumbing &amp; lookahead proof</div>
          </div>
          <div className="nse-kpi-card">
            <div className="nse-kpi-label"><span>Registered Features</span></div>
            <div className="nse-kpi-value font-mono text-sky-300">{overview?.counts?.registered_features ?? 0}</div>
            <div className="text-[10px] font-mono text-slate-400">Evidence-card tracked</div>
          </div>
          <div className="nse-kpi-card">
            <div className="nse-kpi-label"><span>Persisted Experiments</span></div>
            <div className="nse-kpi-value font-mono text-white">{overview?.counts?.experiments_total ?? 0}</div>
            <div className="text-[10px] font-mono text-slate-400">Append-only (0 deleted)</div>
          </div>
          <div className="nse-kpi-card">
            <div className="nse-kpi-label"><span>Cost Model Version</span></div>
            <div className="text-xs font-bold font-mono text-indigo-300 mt-1">{overview?.cost_model_version}</div>
            <div className="text-[10px] font-mono text-slate-400">SHA {overview?.cost_config_sha256}</div>
          </div>
        </div>

        {/* Matched-Horizon 1D–5D Random-Entry Placebo Benchmark Strip (Multi-Seed Distribution) */}
        {(Object.keys(overview?.multi_seed_placebo?.[broker]?.by_horizon || {}).length > 0 || Object.keys(placeboForBroker).length > 0) && (
          <div className="p-2.5 rounded-lg bg-[#070b12] border border-slate-800/90 flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
            <span className="text-slate-300 font-semibold">
              Multi-Seed Random Placebo ({broker} CNC{overview?.multi_seed_placebo?.[broker]?.n_seeds ? ` · ${overview.multi_seed_placebo[broker].n_seeds} seeds` : ''}):
            </span>
            <div className="flex flex-wrap items-center gap-2">
              {['1D', '2D', '3D', '4D', '5D'].map((hk) => {
                const ms = overview?.multi_seed_placebo?.[broker]?.by_horizon?.[hk];
                const pl = placeboForBroker[hk];
                if (!ms && !pl) return null;
                const netVal = ms ? ms.net_mean_pct : pl.net_expectancy_pct;
                const grossVal = ms ? ms.gross_mean_pct : pl.gross_expectancy_pct;
                return (
                  <span key={hk} className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
                    <strong className="text-sky-300">{hk}</strong>{' '}
                    G {fmtPct(grossVal, 2)} · N{' '}
                    <span className={(netVal ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                      {fmtPct(netVal, 2)}
                    </span>
                    {ms ? <span className="text-slate-500"> (±{Number(ms.net_std_pct || 0).toFixed(2)})</span> : null}
                  </span>
                );
              })}
            </div>
          </div>
        )}

        {/* Inner Sub-Nav Pills (Inside Existing Backtest Lab Tab) */}
        <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-slate-800/80 text-xs font-mono">
          {[
            ['command', '1. Command, Gates & Data Audit (E0)'],
            ['features', `2. Feature Evidence Cards (${features.length})`],
            ['zoo_grid', `3. Strategy Zoo & ±X% Grid Lab (${zooExperiments.length})`],
            ['registry', `4. Leaderboard & Graveyard (${expTotal})`],
            ['ideas', `5. AI Idea Inbox (${ideas.length})`],
          ].map(([k, lbl]) => (
            <button
              key={k}
              type="button"
              onClick={() => setTab(k as RfTab)}
              className={`px-3 py-1.5 rounded-md border transition-colors ${
                tab === k
                  ? 'bg-sky-500/20 text-sky-300 border-sky-500/45 font-semibold'
                  : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {/* ===================================================================== */}
      {/* TAB 1: COMMAND, LOCKED GATES, STAGE 0 & 13-POINT DATA AUDIT           */}
      {/* ===================================================================== */}
      {tab === 'command' && (
        <div className="space-y-4">
          {/* Stage 0 Sanity Checks */}
          <div className="nse-panel p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <Activity size={14} className="text-emerald-400" />
                <span>Stage 0 Plumbing &amp; Zero-Lookahead Sanity Verification</span>
              </h3>
              <span className="font-mono text-[11px] text-slate-400">Discovery Window: {holdout.discovery_start} → {holdout.discovery_end}</span>
            </div>
            {stage0?.checks?.length ? (
              <div className="grid grid-cols-1 md:grid-cols-5 gap-2.5">
                {stage0.checks.map((c: any) => (
                  <div
                    key={c.check_id}
                    className={`p-3 rounded-lg border text-xs space-y-1.5 ${
                      c.passed ? 'bg-emerald-500/5 border-emerald-500/30' : 'bg-rose-500/10 border-rose-500/35'
                    }`}
                  >
                    <div className="flex items-center justify-between font-mono text-[10px]">
                      <span className="font-bold text-white">{c.title}</span>
                      {c.passed ? (
                        <CheckCircle2 size={14} className="text-emerald-400 shrink-0" />
                      ) : (
                        <XCircle size={14} className="text-rose-400 shrink-0" />
                      )}
                    </div>
                    <p className="text-[11px] text-slate-300 leading-snug">{c.explanation}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="p-4 rounded-lg bg-[#070b12] border border-slate-800 text-xs font-mono text-slate-400">
                Stage 0 sanity checks have not been executed yet. Click &ldquo;Run Stage 0 Sanity&rdquo; above to prove random-entry cost drag, Nifty 50 benchmark parity, 12-1M cross-sectional math, lookahead immunity, and sealed holdout locking.
              </div>
            )}
          </div>

          {/* Backfilled Historical Trials + Locked Strict Gate Set */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="nse-panel p-4 space-y-2.5">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <ShieldAlert size={14} className="text-amber-400" />
                <span>Locked Pre-Registered Promotion Gates ({overview?.gate_version})</span>
              </h3>
              <div className="grid grid-cols-2 gap-2 text-xs font-mono">
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">Trades: <strong className="text-white">IS ≥ 300 &amp; OOS ≥ 100</strong></div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">Net Expectancy: <strong className="text-white">≥ +0.30% / trade</strong></div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">Net Profit Factor: <strong className="text-white">≥ 1.35</strong></div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">OOS / IS Ratio: <strong className="text-white">≥ 0.60 (no flip)</strong></div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">Cost×2 &amp; Slip×2: <strong className="text-white">Still &gt; 0% net</strong></div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">Max Drawdown: <strong className="text-white">≤ 18.0%</strong></div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">NW HAC t &amp; FDR: <strong className="text-white">t ≥ 3.0 &amp; q ≤ 0.10</strong></div>
                <div className="p-2 rounded bg-[#070b12] border border-slate-800">DSR &amp; PBO: <strong className="text-white">DSR ≥ 0.95 · PBO ≤ 0.10</strong></div>
              </div>
              <p className="text-[11px] text-amber-300/90 font-mono">
                Strict single gate set locked upfront (never loosened). PBO carries explicit low-power disclosure while history &lt; 5 years.
              </p>
            </div>

            <div className="nse-panel p-4 space-y-2.5">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <Database size={14} className="text-indigo-400" />
                <span>Backfilled Historical Trial Counter ({gLedger.backfilled_historical_trials ?? 0} Prior Trials)</span>
              </h3>
              <div className="space-y-1.5 text-xs font-mono">
                {Object.entries(gLedger.backfill_breakdown || {}).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between p-2 rounded bg-[#070b12] border border-slate-800">
                    <span className="text-slate-300">{k.replace(/_/g, ' ')}</span>
                    <span className="text-indigo-300 font-bold">{String(v)} trials</span>
                  </div>
                ))}
              </div>
              <p className="text-[11px] text-slate-400">
                All prior Tracks A–E, Pattern Intelligence P2 (288), and Event Signature trials count permanently toward DSR &amp; BH-FDR multiple-testing penalties.
              </p>
              {Object.keys(trialCls.trials_by_category || {}).length > 0 && (
                <div className="pt-2 border-t border-slate-800/80 space-y-1 text-[11px] font-mono">
                  <div className="text-[10px] uppercase tracking-wider text-slate-400">Scope Classification Audit (0 Deleted)</div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(trialCls.trials_by_category || {}).map(([cat, cnt]) => (
                      <span key={cat} className={`nse-pill text-[10px] ${scopeBadge(cat)}`}>
                        {cat}: {String(cnt)} trials ({trialCls.records_by_category?.[cat] ?? 0} recs)
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Canonical 10-Index Universe Reconciliation (501 = 493 + 8) */}
          {recon.canonical_unique_securities != null && (
            <div className="nse-panel overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                    <Database size={14} className="text-sky-400" />
                    <span>
                      Canonical 10-Index Universe Reconciliation ({recon.canonical_unique_securities} = {recon.included_in_discovery_panel} Included + {recon.excluded_total} Accounted Exclusions)
                    </span>
                  </h3>
                  <div className="text-[11px] font-mono text-slate-400">
                    Active Indices: {recon.active_index_count}/10 Canonical Core · Lock: {recon.canonical_10_indices_locked ? 'VERIFIED LOCKED' : 'NON-CORE ACTIVE'} · PIT Intervals: {recon.historical_pit_coverage?.pit_membership_intervals}
                  </div>
                </div>
                <span className={`nse-pill font-mono text-[10px] ${recon.reconciles_100_pct ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' : 'bg-rose-500/15 text-rose-300 border-rose-500/35'}`}>
                  {recon.reconciles_100_pct ? '100% ACCOUNTED (0 UNEXPLAINED)' : 'RECONCILIATION GAP'}
                </span>
              </div>
              {Array.isArray(recon.exclusions_detail) && recon.exclusions_detail.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left font-mono">
                        <th className="py-2 px-3">Symbol</th>
                        <th className="py-2 px-3">Series</th>
                        <th className="py-2 px-3">Memberships</th>
                        <th className="py-2 px-3 text-right">Full Bars</th>
                        <th className="py-2 px-3 text-right">Discovery Bars</th>
                        <th className="py-2 px-3">Terminal Status</th>
                        <th className="py-2 px-3">Exact Reason</th>
                      </tr>
                    </thead>
                    <tbody className="font-mono">
                      {recon.exclusions_detail.map((ex: any) => (
                        <tr key={ex.symbol} className="border-t border-slate-800/60">
                          <td className="py-1.5 px-3 font-bold text-white">{ex.symbol}</td>
                          <td className="py-1.5 px-3 text-slate-300">{ex.series || '—'}</td>
                          <td className="py-1.5 px-3 text-[10px] text-slate-400">{(ex.memberships || []).join(', ')}</td>
                          <td className="py-1.5 px-3 text-right text-slate-300">{ex.full_daily_bars}</td>
                          <td className="py-1.5 px-3 text-right text-amber-300">{ex.discovery_daily_bars}</td>
                          <td className="py-1.5 px-3">
                            <span className="nse-pill text-[9px] bg-amber-500/15 text-amber-300 border-amber-500/35">
                              {ex.terminal_accounting_status}
                            </span>
                          </td>
                          <td className="py-1.5 px-3 text-[10px] text-slate-400">{ex.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {/* 13-Point Data Audit Checklist */}
          <div className="nse-panel overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-white">13-Point Data Layer Trust &amp; Gap Audit (Track E0 / Phase 0)</h3>
                <div className="text-[11px] font-mono text-slate-400">
                  Dataset: {audit.dataset_version} · Daily {audit.price_sessions} sessions ({audit.price_min_date}..{audit.price_max_date}) · Delivery {audit.delivery_sessions} sessions · Active Indices: {audit.active_index_count}
                </div>
              </div>
              <button
                type="button"
                disabled={runningAction !== null}
                onClick={() => runAction('Refresh Audit', () => postRfRunAudit())}
                className="nse-ghost-btn text-xs"
              >
                <RefreshCw size={12} className={runningAction === 'Refresh Audit' ? 'animate-spin' : ''} />
                <span>Re-run Audit</span>
              </button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left">
                    <th className="py-2 px-3">#</th>
                    <th className="py-2 px-3">Data / Infrastructure Layer</th>
                    <th className="py-2 px-3">Status</th>
                    <th className="py-2 px-3">Verified PostgreSQL Coverage</th>
                    <th className="py-2 px-3">Honest Limitation / Gap</th>
                  </tr>
                </thead>
                <tbody>
                  {(audit.checklist || []).map((row: any) => (
                    <tr key={row.item_no} className="border-t border-slate-800/60">
                      <td className="py-2 px-3 font-mono text-slate-500">{row.item_no}</td>
                      <td className="py-2 px-3 font-semibold text-white">{row.area}</td>
                      <td className="py-2 px-3">
                        <span
                          className={`nse-pill font-mono text-[10px] ${
                            row.status.startsWith('READY')
                              ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                              : row.status === 'PARTIAL'
                              ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                              : 'bg-rose-500/15 text-rose-300 border-rose-500/35'
                          }`}
                        >
                          {row.status}
                        </span>
                      </td>
                      <td className="py-2 px-3 text-slate-300">{row.coverage}</td>
                      <td className="py-2 px-3 text-slate-400">{row.gap_note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 2: PERMANENT FEATURE EVIDENCE CARDS                               */}
      {/* ===================================================================== */}
      {tab === 'features' && (
        <div className="space-y-3">
          <div className="nse-panel p-3 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
            <div className="flex flex-wrap items-center gap-1.5">
              {families.map((fam) => (
                <button
                  key={fam}
                  type="button"
                  onClick={() => setFeatFamilyFilter(fam)}
                  className={`px-2.5 py-1 rounded border ${
                    featFamilyFilter === fam
                      ? 'bg-sky-500/20 text-sky-300 border-sky-500/45'
                      : 'bg-[#070b12] text-slate-400 border-slate-800'
                  }`}
                >
                  {fam.replace(/_/g, ' ')}
                </button>
              ))}
            </div>
            <span className="text-slate-400">{filteredFeatures.length} features shown</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {filteredFeatures.map((f) => {
              const ev = f.evidence_card || {};
              const hasEv = ev.total_trades != null;
              return (
                <div key={f.feature_id} className="nse-panel p-3.5 space-y-2.5 flex flex-col justify-between">
                  <div className="space-y-1.5">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="text-xs font-bold text-white">{f.canonical_name}</div>
                        <div className="text-[10px] font-mono text-slate-500">
                          {f.feature_code} · {f.feature_role.replace(/_/g, ' ')} · {f.policy_lane === 'CORE_5D_LONG_ONLY' ? 'CORE ≤5D' : 'SANDBOX'}
                        </div>
                      </div>
                      <span className={`nse-pill font-mono text-[9px] shrink-0 ${verdictBadge(f.empirical_status)}`}>
                        {f.empirical_status.replace(/_/g, ' ')}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-400 leading-snug">{f.economic_hypothesis}</p>
                    <div className="text-[10px] font-mono text-sky-300/90 bg-[#070b12] px-2 py-1 rounded border border-slate-800/80">
                      {f.formula_spec}
                    </div>
                  </div>

                  {hasEv ? (
                    <div className="space-y-2 pt-2 border-t border-slate-800/80 font-mono text-[11px]">
                      <div className="grid grid-cols-4 gap-1.5">
                        <div className="p-1.5 rounded bg-[#070b12] border border-slate-800">
                          <div className="text-[9px] text-slate-500">GROSS/TR</div>
                          <div className={ev.gross_expectancy_pct >= 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                            {fmtPct(ev.gross_expectancy_pct)}
                          </div>
                        </div>
                        <div className="p-1.5 rounded bg-[#070b12] border border-slate-800">
                          <div className="text-[9px] text-slate-500">NET/TR</div>
                          <div className={ev.net_expectancy_pct >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                            {fmtPct(ev.net_expectancy_pct)}
                          </div>
                        </div>
                        <div className="p-1.5 rounded bg-[#070b12] border border-slate-800">
                          <div className="text-[9px] text-slate-500">EXC vs PL</div>
                          <div className={(ev.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300 font-bold' : 'text-rose-300 font-bold'}>
                            {fmtPct(ev.excess_vs_placebo_net_pct)}
                          </div>
                        </div>
                        <div className="p-1.5 rounded bg-[#070b12] border border-slate-800">
                          <div className="text-[9px] text-slate-500">COST×2</div>
                          <div className={ev.cost_2x_expectancy_pct > 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                            {fmtPct(ev.cost_2x_expectancy_pct)}
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center justify-between text-[10px] text-slate-400">
                        <span>Trades: <strong className="text-white">{ev.total_trades}</strong> ({ev.hold_sessions}D)</span>
                        <span>Win: <strong className="text-white">{ev.win_rate_pct?.toFixed(1)}%</strong></span>
                        <span>PF: <strong className="text-white">{ev.net_profit_factor?.toFixed(2)}</strong></span>
                        <span>t: <strong className="text-white">{ev.newey_west_t ?? '—'}</strong></span>
                      </div>
                      {ev.event_study && (
                        <div className="flex flex-wrap gap-1 text-[9px]">
                          {Object.entries(ev.event_study).map(([hk, hv]: [string, any]) => (
                            <span key={hk} className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
                              {hk} exc: <strong className={(hv?.mean_excess_vs_matched_baseline_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>{fmtPct(hv?.mean_excess_vs_matched_baseline_pct, 2)}</strong>
                            </span>
                          ))}
                        </div>
                      )}
                      {ev.latest_experiment_id && (
                        <button
                          type="button"
                          onClick={() => inspectExperiment(ev.latest_experiment_id)}
                          className="w-full py-1 rounded bg-slate-800/80 hover:bg-slate-700 text-[10px] text-sky-300"
                        >
                          Inspect Full Evidence &amp; Skeptic Audit →
                        </button>
                      )}
                    </div>
                  ) : (
                    <div className="pt-2 border-t border-slate-800/80 text-[10px] font-mono text-slate-400">
                      {f.empirical_status === 'MISSING_DATA_FEED' || f.empirical_status === 'PARTIAL_DATA_FEED' ? (
                        <span className="text-amber-300/90">Feed Status: {f.empirical_status} ({f.input_source}) — transparently flagged, never fabricated.</span>
                      ) : (
                        <span>Click &ldquo;Run Stage 1 Singles&rdquo; to compute 1–5D CNC evidence card.</span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 3: STRATEGY ZOO & INTERACTIVE ±X% THRESHOLD / GRID LAB            */}
      {/* ===================================================================== */}
      {tab === 'zoo_grid' && (
        <div className="space-y-4">
          {/* Interactive ±X% Buy / +Y% Sell Threshold & Multi-Tranche Grid Simulator */}
          <div className="nse-panel p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Layers size={14} className="text-amber-400" />
                  <span>Interactive ±X% Swing Grid Sandbox (EXPERIMENTAL_GRID_SWING · Max 1–5D CNC)</span>
                </h3>
                <p className="text-[11px] text-slate-400">
                  Stress-test the mechanical &ldquo;buy after −X% drop, sell after +Y% rise&rdquo; idea strictly capped at 1–5 NSE sessions (CNC delivery only, zero MIS). Tagged <strong className="text-amber-300">EXPERIMENTAL_GRID_SWING</strong> &amp; <strong className="text-amber-300">SURVIVORSHIP_UPPER_BOUND</strong> — never bypasses production no-averaging-down rules.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-9 gap-2 text-xs font-mono items-end">
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Buy Drop (−X%)</label>
                <input type="number" step="0.5" min="1" max="20" value={gridBuyDrop} onChange={(e) => setGridBuyDrop(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Sell Target (+Y%)</label>
                <input type="number" step="0.5" min="1" max="20" value={gridSellRise} onChange={(e) => setGridSellRise(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Hard Stop (−Z%)</label>
                <input type="number" step="1" min="2" max="20" value={gridStopPct} onChange={(e) => setGridStopPct(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Max Hold (1–5D)</label>
                <input type="number" min="1" max="5" value={gridMaxHold} onChange={(e) => setGridMaxHold(Math.max(1, Math.min(5, Number(e.target.value))))} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-sky-700/70 text-sky-300 font-bold" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Anchor Mode</label>
                <select value={gridAnchor} onChange={(e) => setGridAnchor(e.target.value as any)} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white">
                  <option value="LAST_FILL">Last Fill</option>
                  <option value="ROLLING_HIGH_20D">20D High</option>
                  <option value="FIXED_INITIAL">Fixed Anchor</option>
                </select>
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Trend Filter</label>
                <select value={gridTrend} onChange={(e) => setGridTrend(e.target.value as any)} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white">
                  <option value="ABOVE_200EMA">&gt; 200 EMA</option>
                  <option value="NONE">No Filter</option>
                  <option value="BELOW_200EMA">&lt; 200 EMA</option>
                </select>
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Tranches / Sym</label>
                <input type="number" min="1" max="4" value={gridMaxTranchesSym} onChange={(e) => setGridMaxTranchesSym(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block mb-1">Total Slots</label>
                <input type="number" min="3" max="24" value={gridMaxTotal} onChange={(e) => setGridMaxTotal(Number(e.target.value))} className="w-full px-2 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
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
                        text: `${r.title} (${r.deduplicated_cached ? 'cached by config_hash' : 'newly run'}) -> ${r.gate_verdict}`,
                      });
                    }
                  )
                }
                className="nse-primary-btn justify-center text-xs"
                style={{ height: 32 }}
              >
                {runningAction === 'Custom Grid' ? <RefreshCw size={12} className="animate-spin" /> : <Play size={12} />}
                <span>Test 5D Grid</span>
              </button>
            </div>

            {customGridResult && (
              <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800 space-y-2 text-xs font-mono">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-bold text-white">{customGridResult.title}</span>
                  <div className="flex items-center gap-2">
                    <span className={`nse-pill text-[10px] ${scopeBadge(customGridResult.scope_category)}`}>
                      {customGridResult.scope_category || 'EXPERIMENTAL_GRID_SWING'}
                    </span>
                    <span className="nse-pill bg-amber-500/15 text-amber-300 border-amber-500/35 text-[10px]">
                      {customGridResult.survivorship_flag}
                    </span>
                    <span className={`nse-pill text-[10px] ${verdictBadge(customGridResult.gate_verdict)}`}>
                      {customGridResult.gate_verdict}
                    </span>
                  </div>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-7 gap-2">
                  <div>Trades: <strong className="text-white">{customGridResult.metrics?.total_trades}</strong></div>
                  <div>Win %: <strong className="text-white">{customGridResult.metrics?.win_rate_pct}%</strong></div>
                  <div>Net Exp/Tr: <strong className={(customGridResult.metrics?.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{fmtPct(customGridResult.metrics?.net_expectancy_pct)}</strong></div>
                  <div>Exc vs PL: <strong className={(customGridResult.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}>{fmtPct(customGridResult.excess_vs_placebo_net_pct)}</strong></div>
                  <div>Total Net Ret: <strong className={(customGridResult.metrics?.total_return_net_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{fmtPct(customGridResult.metrics?.total_return_net_pct)}</strong></div>
                  <div>Max DD: <strong className="text-rose-300">{customGridResult.metrics?.max_drawdown_pct}%</strong></div>
                  <div>Total Costs: <strong className="text-amber-300">{fmtInr(customGridResult.cost_decomposition?.total_cost_inr)}</strong></div>
                </div>
                {customGridResult.metrics?.grid_inventory_audit && (
                  <div className="text-[11px] text-slate-300 flex flex-wrap gap-4 pt-1 border-t border-slate-800/80">
                    <span>Realized: <strong>{fmtInr(customGridResult.metrics.grid_inventory_audit.realized_pnl_inr)}</strong></span>
                    <span>Stuck Unrealized: <strong className="text-rose-300">{fmtInr(customGridResult.metrics.grid_inventory_audit.ending_unrealized_pnl_inr)}</strong> ({customGridResult.metrics.grid_inventory_audit.open_stuck_tranches_at_end} tranches)</span>
                    <span>Max Inventory: <strong>{fmtInr(customGridResult.metrics.grid_inventory_audit.max_inventory_tied_inr)}</strong></span>
                    <span>vs Nifty 50: <strong className={(customGridResult.metrics.grid_inventory_audit.opportunity_cost_vs_nifty_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>{fmtPct(customGridResult.metrics.grid_inventory_audit.opportunity_cost_vs_nifty_pct)}</strong></span>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Zoo Comparison Table */}
          <div className="nse-panel overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-800/80 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">Strategy Zoo &amp; Orthogonal Combination Results</h3>
              <span className="font-mono text-[11px] text-slate-400">Sorted by Net Expectancy / Trade (click row for Skeptic &amp; Cost Audit)</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left font-mono">
                    <th className="py-2.5 px-3">Strategy (≤5D CNC)</th>
                    <th className="py-2.5 px-3 text-right">Hold</th>
                    <th className="py-2.5 px-3 text-right">Trades</th>
                    <th className="py-2.5 px-3 text-right">Win %</th>
                    <th className="py-2.5 px-3 text-right">Gross Exp</th>
                    <th className="py-2.5 px-3 text-right">Net Exp</th>
                    <th className="py-2.5 px-3 text-right">Exc vs PL</th>
                    <th className="py-2.5 px-3 text-right">Cost×2</th>
                    <th className="py-2.5 px-3 text-right">Net Ret</th>
                    <th className="py-2.5 px-3 text-right">Max DD</th>
                    <th className="py-2.5 px-3 text-right">NW t</th>
                    <th className="py-2.5 px-3">Verdict</th>
                  </tr>
                </thead>
                <tbody className="font-mono">
                  {zooExperiments.map((e) => (
                    <tr
                      key={e.experiment_id}
                      onClick={() => inspectExperiment(e.experiment_id)}
                      className="border-t border-slate-800/60 hover:bg-slate-800/40 cursor-pointer"
                    >
                      <td className="py-2 px-3 font-sans">
                        <div className="font-semibold text-white">{e.title}</div>
                        <div className="text-[10px] font-mono text-slate-500 flex flex-wrap items-center gap-1.5 mt-0.5">
                          <span className={`nse-pill text-[9px] ${scopeBadge(e.scope_category)}`}>{e.scope_category}</span>
                          <span>{e.strategy_family} · {e.broker_profile}</span>
                        </div>
                      </td>
                      <td className="py-2 px-3 text-right text-sky-300">{e.holding_horizon_days ? `${e.holding_horizon_days}D` : '—'}</td>
                      <td className="py-2 px-3 text-right text-slate-200">{e.total_trades}</td>
                      <td className="py-2 px-3 text-right text-slate-200">{e.win_rate_pct != null ? `${e.win_rate_pct.toFixed(1)}%` : '—'}</td>
                      <td className={`py-2 px-3 text-right ${(e.gross_expectancy_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                        {fmtPct(e.gross_expectancy_pct)}
                      </td>
                      <td className={`py-2 px-3 text-right font-bold ${(e.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {fmtPct(e.net_expectancy_pct)}
                      </td>
                      <td className={`py-2 px-3 text-right font-bold ${(e.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                        {fmtPct(e.excess_vs_placebo_net_pct)}
                      </td>
                      <td className={`py-2 px-3 text-right ${(e.cost_2x_expectancy_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                        {fmtPct(e.cost_2x_expectancy_pct)}
                      </td>
                      <td className={`py-2 px-3 text-right ${(e.total_return_net_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                        {fmtPct(e.total_return_net_pct)}
                      </td>
                      <td className="py-2 px-3 text-right text-rose-300">{e.max_drawdown_pct != null ? `${e.max_drawdown_pct.toFixed(1)}%` : '—'}</td>
                      <td className="py-2 px-3 text-right text-slate-200">{e.newey_west_t ?? '—'}</td>
                      <td className="py-2 px-3">
                        <span className={`nse-pill text-[9px] ${verdictBadge(e.gate_verdict)}`}>{e.gate_verdict.replace(/_/g, ' ')}</span>
                      </td>
                    </tr>
                  ))}
                  {zooExperiments.length === 0 && (
                    <tr>
                      <td colSpan={12} className="py-8 text-center text-slate-500">
                        No 1–5D Swing Strategy Zoo runs yet. Click &ldquo;Run Zoo, Combos &amp; AI Loop&rdquo; above to test all swing competitors, exit ablations, and combinations.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Phase E2.2 Intraday-Confirmed Swing Entry Comparison (A..H, Genuine 15m Bars, <= 5D CNC) */}
          {entryStudies.length > 0 && (
            <div className="nse-panel overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-white">Phase E2.2 — Intraday-Confirmed Swing Entry Execution (Variants A–H · Genuine 15m Bars · ≤5D CNC)</h3>
                  <div className="text-[11px] font-mono text-slate-400">
                    Zero-lookahead next-bar-open fills · Partial-fill 2% bar volume cap · Overnight CNC delivery holds (1–5 sessions)
                  </div>
                </div>
                <span className="nse-pill bg-sky-500/15 text-sky-300 border-sky-500/35 font-mono text-[10px]">
                  {entryStudies.length} Variants Persisted
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left font-mono">
                      <th className="py-2 px-3">Variant</th>
                      <th className="py-2 px-3 text-right">Fill %</th>
                      <th className="py-2 px-3 text-right">Delay</th>
                      <th className="py-2 px-3 text-right">vs Open</th>
                      <th className="py-2 px-3 text-right">1D / 3D / 5D Net</th>
                      <th className="py-2 px-3 text-right">MFE / MAE</th>
                      <th className="py-2 px-3 text-right">Trades</th>
                      <th className="py-2 px-3 text-right">Net Exp</th>
                      <th className="py-2 px-3 text-right">Exc vs PL</th>
                      <th className="py-2 px-3 text-right">Cost×2</th>
                      <th className="py-2 px-3 text-right">Max DD</th>
                    </tr>
                  </thead>
                  <tbody className="font-mono">
                    {entryStudies.map((st) => (
                      <tr
                        key={st.study_id}
                        onClick={() => st.experiment_id && inspectExperiment(st.experiment_id)}
                        className="border-t border-slate-800/60 hover:bg-slate-800/40 cursor-pointer"
                      >
                        <td className="py-2 px-3 font-sans">
                          <div className="font-semibold text-white">[{st.entry_variant_code}] {st.entry_variant_name}</div>
                          <div className="text-[10px] font-mono text-slate-500">
                            {st.total_candidates} cands · {st.unfilled_candidates} unfilled · {st.partial_fills_count} partial · {st.pit_qualification}
                          </div>
                        </td>
                        <td className="py-2 px-3 text-right text-slate-200">{Number(st.fill_probability_pct || 0).toFixed(1)}%</td>
                        <td className="py-2 px-3 text-right text-slate-300">{Number(st.avg_entry_delay_minutes || 0).toFixed(0)}m</td>
                        <td className={`py-2 px-3 text-right ${(st.entry_price_diff_bps ?? 0) <= 0 ? 'text-emerald-300' : 'text-amber-300'}`}>
                          {(st.entry_price_diff_bps ?? 0) >= 0 ? '+' : ''}{Number(st.entry_price_diff_bps || 0).toFixed(1)}bp
                        </td>
                        <td className="py-2 px-3 text-right text-slate-300">
                          {fmtPct(st.ret_1d_net_pct, 2)} / {fmtPct(st.ret_3d_net_pct, 2)} / {fmtPct(st.ret_5d_net_pct, 2)}
                        </td>
                        <td className="py-2 px-3 text-right text-slate-300">
                          {fmtPct(st.avg_mfe_pct, 1)} / {fmtPct(st.avg_mae_pct, 1)}
                        </td>
                        <td className="py-2 px-3 text-right text-slate-200">{st.filled_trades}</td>
                        <td className={`py-2 px-3 text-right font-bold ${(st.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {fmtPct(st.net_expectancy_pct)}
                        </td>
                        <td className={`py-2 px-3 text-right font-bold ${(st.excess_vs_matched_placebo_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                          {fmtPct(st.excess_vs_matched_placebo_pct)}
                        </td>
                        <td className={`py-2 px-3 text-right ${(st.cost_2x_net_pct ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                          {fmtPct(st.cost_2x_net_pct)}
                        </td>
                        <td className="py-2 px-3 text-right text-rose-300">{st.max_drawdown_pct != null ? `${Number(st.max_drawdown_pct).toFixed(1)}%` : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 4: APPEND-ONLY LEADERBOARD & GRAVEYARD                            */}
      {/* ===================================================================== */}
      {tab === 'registry' && (
        <div className="nse-panel overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
            <span className="text-sm font-sans font-semibold text-white">
              Append-Only Swing Leaderboard &amp; Graveyard ({expTotal})
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex items-center gap-1.5 text-[11px] text-slate-300 cursor-pointer px-2 py-1 rounded bg-[#070b12] border border-slate-700">
                <input
                  type="checkbox"
                  checked={includeOutOfScope}
                  onChange={(e) => setIncludeOutOfScope(e.target.checked)}
                />
                <span>Show Out-of-Scope Archive (10D–60D / MIS)</span>
              </label>
              <select value={expScopeFilter} onChange={(e) => setExpScopeFilter(e.target.value)} className="px-2 py-1 rounded bg-[#070b12] border border-slate-700 text-slate-200">
                <option value="ALL">All In-Scope Categories</option>
                <option value="SWING_1_TO_5D">Swing 1–5D CNC</option>
                <option value="EXPERIMENTAL_GRID_SWING">Experimental Grid 1–5D</option>
                <option value="POSITIONAL_OUT_OF_SCOPE">Archive: Positional (&gt;5D)</option>
                <option value="INTRADAY_OUT_OF_SCOPE">Archive: Intraday (MIS/15m)</option>
                <option value="FEATURE_LOOKBACK_ONLY">Feature Lookback Only</option>
              </select>
              <select value={expKindFilter} onChange={(e) => setExpKindFilter(e.target.value)} className="px-2 py-1 rounded bg-[#070b12] border border-slate-700 text-slate-200">
                <option value="ALL">All Kinds</option>
                <option value="STAGE0_SANITY">Stage 0 Sanity</option>
                <option value="STAGE1_SINGLE_SIGNAL">Stage 1 Singles</option>
                <option value="STAGE2_STRATEGY_ZOO">Stage 2 Zoo / Grid</option>
                <option value="STAGE3_COMBINATION">Stage 3 Combos</option>
                <option value="E2_SWING_ENTRY_EXECUTION">E2.2 Intraday Swing Entry</option>
                <option value="E2_HIGH_PAYOFF_CATALYST">E2.3 High-Payoff Catalysts</option>
                <option value="E2_CONDITIONAL_DISCOVERY">E2.4 Conditional Discovery</option>
                <option value="BACKFILLED_HISTORICAL">Backfilled Historical</option>
              </select>
              <select value={expVerdictFilter} onChange={(e) => setExpVerdictFilter(e.target.value)} className="px-2 py-1 rounded bg-[#070b12] border border-slate-700 text-slate-200">
                <option value="ALL">All Verdicts</option>
                <option value="PASS_ALL_GATES">Passed All Gates</option>
                <option value="REJECTED_KILLED_BY_COSTS">Killed By Costs</option>
                <option value="REJECTED_OVERFIT_OR_FRAGILE">Overfit / Fragile</option>
                <option value="REJECTED_NO_EDGE">Rejected No Edge</option>
                <option value="BACKFILLED_HISTORICAL">Backfilled</option>
              </select>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#0a101d] text-[10px] uppercase tracking-wider text-left font-mono">
                  <th className="py-2 px-3">Trial #</th>
                  <th className="py-2 px-3">Experiment &amp; Hash</th>
                  <th className="py-2 px-3">Scope / Hold</th>
                  <th className="py-2 px-3 text-right">Trades</th>
                  <th className="py-2 px-3 text-right">Gross Exp</th>
                  <th className="py-2 px-3 text-right">Net Exp</th>
                  <th className="py-2 px-3 text-right">Exc vs PL</th>
                  <th className="py-2 px-3 text-right">Cost×2</th>
                  <th className="py-2 px-3 text-right">DSR</th>
                  <th className="py-2 px-3">Verdict</th>
                </tr>
              </thead>
              <tbody className="font-mono">
                {experiments.map((e) => (
                  <tr
                    key={e.experiment_id}
                    onClick={() => inspectExperiment(e.experiment_id)}
                    className="border-t border-slate-800/60 hover:bg-slate-800/40 cursor-pointer"
                  >
                    <td className="py-2 px-3 text-slate-400">#{e.trial_number}</td>
                    <td className="py-2 px-3 font-sans">
                      <div className="font-semibold text-white">{e.title}</div>
                      <div className="text-[10px] font-mono text-slate-500">sha256:{e.config_hash} · {e.broker_profile} · {e.experiment_kind}</div>
                    </td>
                    <td className="py-2 px-3 text-[10px]">
                      <span className={`nse-pill text-[9px] ${scopeBadge(e.scope_category)}`}>
                        {e.scope_category || 'SWING_1_TO_5D'}
                      </span>
                      {e.holding_horizon_days ? <span className="ml-1 text-slate-400">{e.holding_horizon_days}D</span> : null}
                    </td>
                    <td className="py-2 px-3 text-right text-slate-200">{e.total_trades}</td>
                    <td className="py-2 px-3 text-right text-slate-300">{fmtPct(e.gross_expectancy_pct)}</td>
                    <td className={`py-2 px-3 text-right font-bold ${(e.net_expectancy_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {fmtPct(e.net_expectancy_pct)}
                    </td>
                    <td className={`py-2 px-3 text-right font-bold ${(e.excess_vs_placebo_net_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-400'}`}>
                      {fmtPct(e.excess_vs_placebo_net_pct)}
                    </td>
                    <td className="py-2 px-3 text-right text-slate-300">{fmtPct(e.cost_2x_expectancy_pct)}</td>
                    <td className="py-2 px-3 text-right text-slate-300">{e.dsr_prob != null ? e.dsr_prob.toFixed(3) : '—'}</td>
                    <td className="py-2 px-3">
                      <span className={`nse-pill text-[9px] ${verdictBadge(e.gate_verdict)}`}>{e.gate_verdict.replace(/_/g, ' ')}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 5: PERSISTENT AI IDEA INBOX & RESEARCH LEARNINGS                  */}
      {/* ===================================================================== */}
      {tab === 'ideas' && (
        <div className="space-y-4">
          <div className="nse-panel p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Sparkles size={14} className="text-sky-400" />
                  <span>Submit New Trading / Reel / Book Hypothesis to Permanent Memory</span>
                </h3>
                <p className="text-[11px] text-slate-400">
                  Every idea is deduplicated via SHA-256 against past trials and stored permanently so neither you nor the AI repeats failed work.
                </p>
              </div>
              <button
                type="button"
                disabled={runningAction !== null}
                onClick={() =>
                  runAction('AI Researcher Cycle', () => postRfAiCycle(), (r) =>
                    setBanner({
                      kind: 'success',
                      text: `AI Researcher diagnosed registry failures and proposed ${r.ideas_proposed} new non-duplicate ideas (${r.duplicates_skipped} duplicates skipped).`,
                    })
                  )
                }
                className="nse-ghost-btn text-xs"
              >
                <Lightbulb size={12} />
                <span>Run AI Failure-Diagnosis Generator</span>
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
                      text: r.duplicate_skipped ? 'Duplicate hypothesis already exists in Research Memory.' : 'New 1–5D swing hypothesis saved permanently to Idea Backlog.',
                    });
                  }
                );
              }}
              className="grid grid-cols-1 md:grid-cols-5 gap-2 text-xs"
            >
              <input value={ideaTitle} onChange={(e) => setIdeaTitle(e.target.value)} required placeholder="Swing Idea Title (≤5D CNC)" className="px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
              <input value={ideaHyp} onChange={(e) => setIdeaHyp(e.target.value)} required placeholder="Testable entry/exit hypothesis..." className="px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
              <input value={ideaRat} onChange={(e) => setIdeaRat(e.target.value)} placeholder="Economic rationale (who is on other side?)" className="px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white" />
              <select value={ideaMaxHold} onChange={(e) => setIdeaMaxHold(Number(e.target.value))} className="px-2.5 py-1.5 rounded bg-[#070b12] border border-sky-700/60 text-sky-300 font-mono">
                <option value={1}>Max Hold: 1 Session (CNC)</option>
                <option value={2}>Max Hold: 2 Sessions (CNC)</option>
                <option value={3}>Max Hold: 3 Sessions (CNC)</option>
                <option value={4}>Max Hold: 4 Sessions (CNC)</option>
                <option value={5}>Max Hold: 5 Sessions (CNC)</option>
              </select>
              <button type="submit" className="nse-primary-btn justify-center text-xs" style={{ height: 32 }}>Save 1–5D Idea</button>
            </form>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {ideas.map((id) => (
              <div key={id.idea_id} className="nse-panel p-3.5 space-y-1.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="text-xs font-bold text-white">{id.title}</div>
                  <div className="flex items-center gap-1 shrink-0">
                    {Number(id.priority_score || 0) > 0 && (
                      <span className="nse-pill bg-emerald-500/15 text-emerald-300 border-emerald-500/35 font-mono text-[9px]">
                        P:{Number(id.priority_score).toFixed(0)}
                      </span>
                    )}
                    <span className="nse-pill bg-sky-500/15 text-sky-300 border-sky-500/35 font-mono text-[9px]">
                      {id.source_origin} · ≤{id.max_holding_sessions ?? 5}D · {id.status}
                    </span>
                  </div>
                </div>
                <p className="text-[11px] text-slate-300">{id.hypothesis_text}</p>
                <div className="text-[10px] font-mono text-slate-400">
                  Rationale: {id.economic_rationale}
                </div>
                {(id.intended_entry_rule || id.intended_exit_rule) && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[10px] font-mono pt-1">
                    {id.intended_entry_rule && (
                      <div className="p-1.5 rounded bg-[#070b12] border border-slate-800 text-slate-300">
                        <span className="text-slate-500">Entry:</span> {id.intended_entry_rule}
                      </div>
                    )}
                    {id.intended_exit_rule && (
                      <div className="p-1.5 rounded bg-[#070b12] border border-slate-800 text-slate-300">
                        <span className="text-slate-500">Exit:</span> {id.intended_exit_rule}
                      </div>
                    )}
                  </div>
                )}
                {(id.expected_effect || id.validation_method) && (
                  <div className="text-[10px] font-mono text-slate-400">
                    {id.expected_effect ? <span>Expected: <strong className="text-slate-200">{id.expected_effect}</strong> · </span> : null}
                    {id.validation_method ? <span>Validation: {id.validation_method}</span> : null}
                  </div>
                )}
                <div className="text-[10px] font-mono text-amber-300/90 pt-1 border-t border-slate-800/80">
                  {id.cost_assumption || 'SWING_CNC_1_TO_5_SESSIONS'} · {id.learnings_summary} · sha:{id.spec_hash}
                </div>
              </div>
            ))}
            {ideas.length === 0 && (
              <div className="col-span-full nse-panel p-6 text-center text-xs font-mono text-slate-500">
                No ideas yet. Run Stage 1 / Strategy Zoo and trigger &ldquo;Run AI Failure-Diagnosis Generator&rdquo; or submit your own hypothesis above.
              </div>
            )}
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* EXPERIMENT DETAIL & SKEPTIC AUDIT INSPECTOR DRAWER                    */}
      {/* ===================================================================== */}
      {selectedExp && (
        <div
          className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
          onClick={() => setSelectedExp(null)}
        >
          <div
            className="bg-[#0b111e] border border-slate-700 rounded-xl max-w-4xl w-full max-h-[85vh] overflow-y-auto p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
              <div>
                <div className="text-base font-bold text-white">{selectedExp.title}</div>
                <div className="text-[11px] font-mono text-slate-400 mt-0.5">
                  Trial #{selectedExp.trial_number} · {selectedExp.scope_category || 'SWING_1_TO_5D'} ({selectedExp.holding_horizon_days ? `${selectedExp.holding_horizon_days}D` : '—'}) · {selectedExp.execution_profile || 'SWING_CNC_1_TO_5_SESSIONS'} · {selectedExp.broker_profile} · Exc vs PL (Net): {fmtPct(selectedExp.excess_vs_placebo_net_pct)}
                </div>
              </div>
              <span className={`nse-pill font-mono text-xs ${verdictBadge(selectedExp.gate_verdict)}`}>
                {selectedExp.gate_verdict}
              </span>
            </div>

            {/* Skeptic Challenges */}
            {selectedExp.skeptic_audit?.challenges?.length > 0 && (
              <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/35 space-y-1">
                <div className="text-xs font-bold text-rose-300 font-mono flex items-center gap-1.5">
                  <AlertTriangle size={13} />
                  <span>Independent Skeptic Audit: {selectedExp.skeptic_audit.verdict}</span>
                </div>
                {selectedExp.skeptic_audit.challenges.map((ch: string, idx: number) => (
                  <div key={idx} className="text-[11px] text-rose-200/90 font-mono">• {ch}</div>
                ))}
              </div>
            )}

            {/* 11-Gate Checklist + Itemized Indian Cost Decomposition */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800 space-y-1.5">
                <div className="text-xs font-bold text-white font-mono">Locked Pass Gates</div>
                {(selectedExp.gate_checks || []).map((gc: any, idx: number) => (
                  <div key={idx} className="flex items-center justify-between text-[11px] font-mono border-t border-slate-800/60 pt-1">
                    <span className="text-slate-300">{gc.gate || gc.check_id}</span>
                    <span className={gc.passed ? 'text-emerald-400 font-bold' : 'text-rose-400'}>
                      {gc.passed ? 'PASS' : 'FAIL'} ({gc.observed || ''})
                    </span>
                  </div>
                ))}
              </div>

              <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800 space-y-1.5">
                <div className="text-xs font-bold text-white font-mono">Itemized Indian Trading Cost Decomposition</div>
                {Object.entries(selectedExp.cost_decomposition || {}).map(([ck, cv]) => (
                  <div key={ck} className="flex items-center justify-between text-[11px] font-mono border-t border-slate-800/60 pt-1">
                    <span className="text-slate-400">{ck.replace(/_/g, ' ')}</span>
                    <span className="text-amber-300">₹{Number(cv || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* 15-Factor Loss Attribution Breakdown (Phase E2.5) */}
            {selectedExp.loss_attribution?.factors?.length > 0 && (
              <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
                  <span className="font-bold text-white">15-Factor Loss Attribution Diagnosis</span>
                  <span className="text-amber-300">
                    Dominant: <strong>{selectedExp.loss_attribution.dominant_failure_cause}</strong> · Cost Share of Gross Loss: {selectedExp.loss_attribution.cost_share_of_gross_loss_pct}%
                  </span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-1.5 text-[10px] font-mono">
                  {selectedExp.loss_attribution.factors.slice(0, 9).map((f: any) => (
                    <div key={f.factor} className="p-1.5 rounded bg-[#0b111e] border border-slate-800 flex items-center justify-between gap-2">
                      <span className="text-slate-300 truncate">{f.factor.replace(/_/g, ' ')}</span>
                      <span className="text-rose-300 shrink-0">
                        {f.affected_count} · ₹{Math.round(Number(f.estimated_inr_impact || 0)).toLocaleString('en-IN')}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Regime Breakdown */}
            {Object.keys(selectedExp.regime_breakdown || {}).length > 0 && (
              <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800 space-y-1.5">
                <div className="text-xs font-bold text-white font-mono">Market Regime Performance Split</div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-[11px] font-mono">
                  {Object.entries(selectedExp.regime_breakdown).map(([rk, rv]: [string, any]) => (
                    <div key={rk} className="p-2 rounded bg-[#0b111e] border border-slate-800">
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
