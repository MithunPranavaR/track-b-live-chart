import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertOctagon,
  AlertTriangle,
  Database,
  Download,
  FileCheck2,
  History,
  Lock,
  RotateCcw,
  ShieldCheck,
  TrendingUp,
  X,
} from 'lucide-react';
import {
  getV1AuditLog,
  getV1BacktestDetail,
  getV1Backtests,
  getV1Configurations,
  getV1DataHealth,
  getV1PaperPortfolio,
  getV1ScanExportCsvUrl,
  getV1Scans,
  getV1SystemHealth,
  retryV1FailedPartitions,
} from '../../lib/phase6-api';

import type { NseSwingNotifyFn } from './NseSwingWorkspace';

type HubTab = 'scans' | 'backtesting' | 'health' | 'config_audit';

const fmtInr = (v: number | null | undefined, dec = 2) =>
  v == null || Number.isNaN(v)
    ? '—'
    : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;

const runStatusClass = (st: string) => {
  if (st === 'COMPLETED') return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
  if (st === 'COMPLETED_WITH_WARNINGS') return 'bg-sky-500/20 text-sky-300 border-sky-500/40';
  if (st === 'WAITING_FOR_SOURCE' || st === 'PARTIALLY_COMPLETE') return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
  return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
};

export const Phase6PlatformHubView: React.FC<{ headerControls?: React.ReactNode; refreshTick?: number; onNotify?: NseSwingNotifyFn }> = ({
  headerControls,
  refreshTick = 0,
  onNotify,
}) => {
  const [tab, setTab] = useState<HubTab>('scans');
  const [, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'info' | 'error' | 'success'; text: string } | null>(null);

  const [sysHealth, setSysHealth] = useState<any>(null);
  const [dataHealth, setDataHealth] = useState<any>(null);
  const [configs, setConfigs] = useState<any>(null);
  const [paperVal, setPaperVal] = useState<any>(null);
  const [scans, setScans] = useState<any[]>([]);
  const [scansPage, setScansPage] = useState(1);
  const SCANS_PAGE_SIZE = 5;
  const [backtests, setBacktests] = useState<any[]>([]);
  const [auditLogs, setAuditLogs] = useState<any[]>([]);
  const [selectedExp, setSelectedExp] = useState<any>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [sh, dh, cfg, pf, sc, bt, aud] = await Promise.all([
        getV1SystemHealth().catch(() => null),
        getV1DataHealth().catch(() => null),
        getV1Configurations().catch(() => null),
        getV1PaperPortfolio().catch(() => null),
        getV1Scans(30, 0).catch(() => null),
        getV1Backtests(30, 0).catch(() => null),
        getV1AuditLog(50, 0).catch(() => null),
      ]);
      if (sh) setSysHealth(sh);
      if (dh) setDataHealth(dh);
      if (cfg) setConfigs(cfg);
      if (pf) setPaperVal(pf.paper_validation);
      if (sc) {
        setScans(sc.items || []);
        setScansPage(1);
      }
      if (bt) setBacktests(bt.items || []);
      if (aud) setAuditLogs(aud.items || []);
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed loading Phase 6 platform hub.' });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll, refreshTick]);

  useEffect(() => {
    if (banner && onNotify) {
      onNotify({ type: banner.type, title: 'SYSTEM & AUDIT', message: banner.text });
      setBanner(null);
    }
  }, [banner, onNotify]);

  const handleOpenExperiment = async (expId: string) => {
    try {
      const res = await getV1BacktestDetail(expId);
      setSelectedExp(res.experiment);
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed loading backtest detail.' });
    }
  };

  const handleRetryPartition = async (runId: string) => {
    const reason = window.prompt('Enter operator audit reason for retrying failed partitions:');
    if (!reason || reason.trim().length < 3) return;
    try {
      await retryV1FailedPartitions(runId, reason.trim());
      setBanner({ type: 'success', text: `Retried failed partitions on run ${runId.slice(0, 10)}.` });
      await loadAll();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Partition retry failed.' });
    }
  };

  return (
    <div className="space-y-4">
      {/* System & Audit Header */}
      <div className="nse-panel px-4 py-2.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <ShieldCheck size={15} className="text-emerald-400 shrink-0" />
          <span className="text-sm font-semibold text-white">
            System &amp; Audit
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 bg-[#070b12] p-0.5 rounded-lg border border-slate-800">
            {([
              { id: 'scans', label: `Scans (${scans.length})`, icon: History },
              { id: 'backtesting', label: `Backtests (${backtests.length})`, icon: TrendingUp },
              { id: 'health', label: 'System Health', icon: Database },
              { id: 'config_audit', label: 'Config & Audit', icon: Lock },
            ] as Array<{ id: HubTab; label: string; icon: typeof History }>).map((t) => {
              const Icon = t.icon;
              return (
                <button
                  key={t.id}
                  onClick={() => setTab(t.id)}
                  className={`px-3 py-1 rounded text-xs font-medium flex items-center gap-1.5 ${
                    tab === t.id
                      ? 'bg-sky-500/20 text-sky-200 border border-sky-500/40'
                      : 'bg-transparent text-slate-400 hover:text-slate-200 border border-transparent'
                  }`}
                >
                  <Icon size={12} aria-hidden="true" focusable="false" />
                  <span>{t.label}</span>
                </button>
              );
            })}
          </div>
          {headerControls}
        </div>
      </div>

      {/* ================================================================= */}
      {/* TAB 1: SCAN HISTORY & E2E ORCHESTRATOR                            */}
      {/* ================================================================= */}
      {tab === 'scans' && (() => {
        const totalScanPages = Math.max(1, Math.ceil(scans.length / SCANS_PAGE_SIZE));
        const safeScanPage = Math.min(scansPage, totalScanPages);
        const visibleScans = scans.slice((safeScanPage - 1) * SCANS_PAGE_SIZE, safeScanPage * SCANS_PAGE_SIZE);
        return (
        <div className="space-y-3">
          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <div className="px-3.5 py-2.5 bg-[#080d17] border-b border-slate-800 flex items-center justify-between">
              <div className="text-xs font-bold text-slate-200 uppercase">
                End-to-End Daily Run Ledger
              </div>
              <span className="text-[10px] font-mono text-slate-400">
                Partial runs are never labelled COMPLETED
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="text-slate-400 border-b border-slate-800 text-left text-[11px]">
                    <th className="py-2 px-3">Session &amp; Run ID</th>
                    <th className="py-2 px-2">Run Status</th>
                    <th className="py-2 px-2 text-right">Terminal Coverage</th>
                    <th className="py-2 px-2 text-right">Data Completeness</th>
                    <th className="py-2 px-2 text-right">Cand / Watch / Rej / Blk / Inc</th>
                    <th className="py-2 px-2 text-right">Plans</th>
                    <th className="py-2 px-2 text-right">Wait / Proc (s)</th>
                    <th className="py-2 px-2">Config Hash</th>
                    <th className="py-2 px-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {scans.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="py-8 text-center text-slate-500 font-sans">
                        No Phase 6 orchestrated daily runs persisted yet. Run via CLI (`daily-run --date YYYY-MM-DD`) or `POST /api/v1/scans/run`.
                      </td>
                    </tr>
                  ) : (
                    visibleScans.map((r) => (
                      <tr key={r.run_id} className="hover:bg-slate-800/30">
                        <td className="py-2 px-3">
                          <div className="font-bold text-white">{r.session_date}</div>
                          <div className="text-[10px] text-slate-400">{r.run_id.slice(0, 12)} · {r.data_mode}</div>
                          <div className="text-[9px] text-slate-500">
                            P3: {r.phase3_final_run_id ? r.phase3_final_run_id.slice(0, 8) : '—'} · P4: {r.phase4_run_id ? r.phase4_run_id.slice(0, 8) : '—'}
                          </div>
                        </td>
                        <td className="py-2 px-2">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border ${runStatusClass(r.status)}`}>
                            {r.status}
                          </span>
                        </td>
                        <td className="py-2 px-2 text-right">
                          <div className="font-bold text-white">{r.terminal_coverage_pct}%</div>
                          <div className="text-[10px] text-slate-400">
                            {r.terminal_security_count}/{r.expected_unique_securities}
                          </div>
                        </td>
                        <td className="py-2 px-2 text-right">
                          <div className="text-sky-300 font-bold">{r.data_completeness_pct}%</div>
                          <div className="text-[10px] text-slate-400">
                            {r.data_complete_security_count}/{r.expected_unique_securities} EOD
                          </div>
                          {r.phase_watermarks?.completeness_breakdown && (
                            <div className="text-[9px] text-slate-500">
                              100pt: {r.phase_watermarks.completeness_breakdown.full_100pt_score_resolved_count}/{r.expected_unique_securities}
                            </div>
                          )}
                        </td>
                        <td className="py-2 px-2 text-right text-[11px]">
                          <span className="text-emerald-400">{r.state_counts?.TRADE_CANDIDATE ?? 0}</span> /{' '}
                          <span className="text-sky-300">{r.state_counts?.WATCHLIST ?? 0}</span> /{' '}
                          <span className="text-rose-300">{r.state_counts?.REJECTED ?? 0}</span> /{' '}
                          <span className="text-red-400">{r.state_counts?.BLOCKED ?? 0}</span> /{' '}
                          <span className="text-amber-300">{r.state_counts?.DATA_INCOMPLETE ?? 0}</span>
                        </td>
                        <td className="py-2 px-2 text-right">{r.phase5_plan_count}</td>
                        <td className="py-2 px-2 text-right text-slate-300">
                          {r.source_wait_seconds}s / {r.processing_seconds}s
                        </td>
                        <td className="py-2 px-2 text-[10px] text-slate-400">{r.config_manifest_hash?.slice(0, 12)}</td>
                        <td className="py-2 px-2 text-right space-x-1.5">
                          <a
                            href={getV1ScanExportCsvUrl(r.run_id)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[10px]"
                          >
                            <Download size={11} /> CSV
                          </a>
                          {(r.status === 'FAILED_RETRYABLE' || r.status === 'PARTIALLY_COMPLETE') && (
                            <button
                              onClick={() => handleRetryPartition(r.run_id)}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 text-[10px]"
                            >
                              <RotateCcw size={11} /> Retry
                            </button>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            {scans.length > 0 && (
              <div className="px-3.5 py-2.5 border-t border-slate-800 bg-[#080d17] flex items-center justify-between text-xs text-slate-400">
                <span className="font-mono">
                  Page {safeScanPage} of {totalScanPages} · {scans.length} daily runs
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={safeScanPage <= 1}
                    onClick={() => setScansPage((p) => Math.max(1, p - 1))}
                    className="nse-ghost-btn"
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    disabled={safeScanPage >= totalScanPages}
                    onClick={() => setScansPage((p) => Math.min(totalScanPages, p + 1))}
                    className="nse-ghost-btn"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
        );
      })()}

      {/* ================================================================= */}
      {/* TAB 2: POINT-IN-TIME BACKTESTING, WALK-FORWARD & PAPER GATE       */}
      {/* ================================================================= */}
      {tab === 'backtesting' && (
        <div className="space-y-4">
          {/* Paper Validation Gate Tracker (Section 4.8: >= 60 Sessions & >= 100 Closed Trades) */}
          {paperVal && (
            <div className="p-3.5 rounded-xl bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
                  <Activity size={14} className="text-sky-400" /> Forward Paper-Validation Review Gate (60 Sessions &amp; 100 Closed Trades)
                </h3>
                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 font-bold">
                  {paperVal.paper_validation_status}
                </span>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-5 gap-2.5 font-mono text-xs">
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                  <div className="text-[10px] text-slate-400">EXCHANGE SESSIONS</div>
                  <div className="text-sm font-bold text-white">
                    {paperVal.observed_exchange_sessions} / {paperVal.minimum_exchange_sessions}
                  </div>
                </div>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                  <div className="text-[10px] text-slate-400">CLOSED PAPER TRADES</div>
                  <div className="text-sm font-bold text-white">
                    {paperVal.observed_closed_trades} / {paperVal.minimum_closed_trades}
                  </div>
                </div>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                  <div className="text-[10px] text-slate-400">CRITICAL ALERTS</div>
                  <div className={`text-sm font-bold ${paperVal.unresolved_critical_alerts === 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {paperVal.unresolved_critical_alerts}
                  </div>
                </div>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                  <div className="text-[10px] text-slate-400">NET EXPECTANCY / TRADE</div>
                  <div className="text-sm font-bold text-sky-300">{fmtInr(paperVal.net_expectancy_per_trade_inr)}</div>
                </div>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                  <div className="text-[10px] text-slate-400">TOP-SYMBOL PROFIT SHARE</div>
                  <div className="text-sm font-bold text-amber-300">{paperVal.top_symbol_profit_share_pct}%</div>
                </div>
              </div>
              <div className="text-[11px] font-mono text-slate-400">
                {paperVal.policy_note} Thresholds are an evidence gate only — NEVER a profitability guarantee.
              </div>
            </div>
          )}

          {/* Immutable Experiment Registry */}
          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <div className="px-3.5 py-2.5 bg-[#080d17] border-b border-slate-800 flex items-center justify-between">
              <div className="text-xs font-bold text-slate-200 uppercase">
                Immutable Point-in-Time Backtest &amp; Walk-Forward Experiments (All Runs Preserved)
              </div>
              <span className="text-[10px] font-mono text-amber-300">
                Historical simulations only — never a prediction or guarantee
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="text-slate-400 border-b border-slate-800 text-left text-[11px]">
                    <th className="py-2 px-3">Experiment &amp; Period</th>
                    <th className="py-2 px-2">Fill Fidelity</th>
                    <th className="py-2 px-2">Cost Model</th>
                    <th className="py-2 px-2 text-right">Trades / Win%</th>
                    <th className="py-2 px-2 text-right">Net P&amp;L</th>
                    <th className="py-2 px-2 text-right">Expectancy R / PF</th>
                    <th className="py-2 px-2 text-right">Max DD</th>
                    <th className="py-2 px-2 text-right">Embargo</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {backtests.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-slate-500 font-sans">
                        No Phase 6 point-in-time backtest experiments persisted yet. Submit via `POST /api/v1/backtests`.
                      </td>
                    </tr>
                  ) : (
                    backtests.map((b) => (
                      <tr
                        key={b.experiment_id}
                        onClick={() => handleOpenExperiment(b.experiment_id)}
                        className="hover:bg-slate-800/40 cursor-pointer"
                      >
                        <td className="py-2 px-3">
                          <div className="font-bold text-white">{b.experiment_name}</div>
                          <div className="text-[10px] text-slate-400">
                            {b.start_date} → {b.end_date} · v{b.strategy_version}
                          </div>
                        </td>
                        <td className="py-2 px-2">
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                            {b.fill_fidelity_level}
                          </span>
                        </td>
                        <td className="py-2 px-2">
                          <span
                            className={`text-[10px] px-1.5 py-0.5 rounded border ${
                              b.cost_model_label === 'COST_MODEL_VERIFIED'
                                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                                : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                            }`}
                          >
                            {b.cost_model_label}
                          </span>
                        </td>
                        <td className="py-2 px-2 text-right">
                          {b.metrics?.total_trades ?? 0} ({b.metrics?.win_rate_pct ?? 0}%)
                        </td>
                        <td
                          className={`py-2 px-2 text-right font-bold ${
                            (b.metrics?.net_pnl_inr ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                          }`}
                        >
                          {fmtInr(b.metrics?.net_pnl_inr)}
                        </td>
                        <td className="py-2 px-2 text-right text-slate-200">
                          {b.metrics?.expectancy_r ?? 0}R · PF {b.metrics?.profit_factor_net ?? '—'}
                        </td>
                        <td className="py-2 px-2 text-right text-rose-300">{b.metrics?.max_drawdown_pct ?? 0}%</td>
                        <td className="py-2 px-2 text-right">{b.embargo_sessions}d</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 3: DATA & SYSTEM HEALTH, DLQ & OPERATIONAL ALERTS             */}
      {/* ================================================================= */}
      {tab === 'health' && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <div className="nse-kpi-card">
              <div className="nse-kpi-label"><span>Environment</span></div>
              <div className="nse-kpi-value font-mono text-sm">{sysHealth?.environment || '—'}</div>
            </div>
            <div className="nse-kpi-card">
              <div className="nse-kpi-label"><span>Build</span></div>
              <div className="nse-kpi-value font-mono text-sm">{sysHealth?.app_build_id || '—'}</div>
            </div>
            <div className="nse-kpi-card">
              <div className="nse-kpi-label"><span>Config Manifest</span></div>
              <div className="nse-kpi-value font-mono text-sm text-sky-300">{sysHealth?.config_manifest_hash?.slice(0, 16) || '—'}</div>
            </div>
            <div className="nse-kpi-card">
              <div className="nse-kpi-label"><span>DB Ready</span></div>
              <div className={`nse-kpi-value font-mono text-sm ${sysHealth?.database_ready ? 'text-emerald-400' : 'text-rose-400'}`}>
                {String(Boolean(sysHealth?.database_ready))}
              </div>
            </div>
            <div className="nse-kpi-card">
              <div className="nse-kpi-label"><span>Pipeline Ready</span></div>
              <div className={`nse-kpi-value font-mono text-sm ${sysHealth?.pipeline_ready ? 'text-emerald-400' : 'text-amber-300'}`}>
                {String(Boolean(sysHealth?.pipeline_ready))}
              </div>
            </div>
          </div>
          <div className="rounded-xl bg-[#0b111e] border border-slate-800 p-3.5 space-y-2.5">
            <h3 className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
              <AlertTriangle size={14} className="text-amber-400" /> Operational Alerts ({dataHealth?.alerts?.length ?? 0}) &amp; Failed/Dead-Letter Partitions ({dataHealth?.failed_or_dead_letter_partitions?.length ?? 0})
            </h3>
            {(dataHealth?.alerts || []).length === 0 ? (
              <div className="p-3 rounded bg-[#070b12] border border-slate-800 text-xs text-emerald-300 font-mono">
                Zero active system alerts recorded.
              </div>
            ) : (
              <div className="space-y-1.5 font-mono text-xs">
                {(dataHealth?.alerts || []).slice(0, 15).map((a: any) => (
                  <div key={a.alert_id} className="p-2.5 rounded bg-[#070b12] border border-slate-800 flex items-start justify-between gap-2">
                    <div>
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded mr-2 font-bold ${
                          a.severity === 'CRITICAL'
                            ? 'bg-red-600/30 text-red-300'
                            : a.severity === 'HIGH'
                            ? 'bg-amber-500/20 text-amber-300'
                            : 'bg-slate-700 text-slate-300'
                        }`}
                      >
                        {a.severity}
                      </span>
                      <span className="font-bold text-slate-200">{a.alert_code}</span>: {a.message}
                      <div className="text-[10px] text-slate-400 mt-0.5">Action: {a.operator_action}</div>
                    </div>
                    <span className="text-[10px] text-slate-500 shrink-0">{a.last_seen_at}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <div className="px-3.5 py-2.5 bg-[#080d17] border-b border-slate-800 text-xs font-bold uppercase text-slate-200">
              Data Source Register, Licensing &amp; Freshness Matrix
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="text-slate-400 border-b border-slate-800 text-left text-[11px]">
                    <th className="py-2 px-3">Source</th>
                    <th className="py-2 px-2">Tier</th>
                    <th className="py-2 px-2">License Status</th>
                    <th className="py-2 px-2">Redist</th>
                    <th className="py-2 px-2">SLA / RPS</th>
                    <th className="py-2 px-2">Latest Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {(dataHealth?.sources || []).map((s: any) => (
                    <tr key={s.source_code}>
                      <td className="py-2 px-3 font-bold text-slate-200">{s.source_code}</td>
                      <td className="py-2 px-2 text-sky-300">{s.source_tier}</td>
                      <td className="py-2 px-2 text-amber-300">{s.license_status}</td>
                      <td className="py-2 px-2">{s.redistribution_allowed ? 'YES' : 'NO'}</td>
                      <td className="py-2 px-2 text-slate-400">{s.freshness_sla_minutes}m · {s.rate_limit_rps}/s</td>
                      <td className="py-2 px-2">{s.latest_status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 4: CONFIGURATION MANIFEST, SCOPE GUARDS & AUDIT LOG           */}
      {/* ================================================================= */}
      {tab === 'config_audit' && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="p-3.5 rounded-xl bg-[#0b111e] border border-slate-800 space-y-2">
              <h3 className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
                <FileCheck2 size={14} className="text-sky-400" /> Active 6-File Versioned Config Manifest
              </h3>
              <div className="space-y-1.5 font-mono text-xs">
                {(configs?.manifest?.configs || []).map((c: any) => (
                  <div key={c.config_id} className="p-2 rounded bg-[#070b12] border border-slate-800 flex items-center justify-between">
                    <div>
                      <span className="font-bold text-slate-200">{c.filename}</span>{' '}
                      <span className="text-sky-300">v{c.version}</span>
                    </div>
                    <span className="text-[10px] text-slate-400">sha256:{c.sha256_short}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="p-3.5 rounded-xl bg-[#0b111e] border border-slate-800 space-y-2">
              <h3 className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
                <AlertOctagon size={14} className="text-emerald-400" /> Locked V1 Scope Guards (All Must Be FALSE)
              </h3>
              <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px]">
                {Object.entries(configs?.scope_guards || {}).map(([k, v]) => (
                  <div key={k} className="p-2 rounded bg-[#070b12] border border-slate-800 flex items-center justify-between">
                    <span className="text-slate-300 truncate">{k}</span>
                    <span className={v === false ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                      {String(v).toUpperCase()}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <div className="px-3.5 py-2.5 bg-[#080d17] border-b border-slate-800 text-xs font-bold uppercase text-slate-200">
              Immutable RBAC Mutation Audit Trail (Secret-Redacted)
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="text-slate-400 border-b border-slate-800 text-left text-[11px]">
                    <th className="py-2 px-3">Timestamp (UTC)</th>
                    <th className="py-2 px-2">Actor &amp; Role</th>
                    <th className="py-2 px-2">Action</th>
                    <th className="py-2 px-2">Resource</th>
                    <th className="py-2 px-2">Reason</th>
                    <th className="py-2 px-2">Correlation ID</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {auditLogs.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-6 text-center text-slate-500 font-sans">
                        No RBAC mutation audit events recorded yet.
                      </td>
                    </tr>
                  ) : (
                    auditLogs.map((a) => (
                      <tr key={a.audit_id}>
                        <td className="py-2 px-3 text-[10px] text-slate-400">{a.created_at}</td>
                        <td className="py-2 px-2">
                          <span className="text-white font-bold">{a.actor}</span>{' '}
                          <span className="text-[10px] text-sky-300">({a.actor_role})</span>
                        </td>
                        <td className="py-2 px-2 text-amber-300">{a.action}</td>
                        <td className="py-2 px-2 text-slate-300">
                          {a.resource_type} {a.resource_id ? `#${a.resource_id.slice(0, 10)}` : ''}
                        </td>
                        <td className="py-2 px-2 font-sans text-slate-300">{a.reason || '—'}</td>
                        <td className="py-2 px-2 text-[10px] text-slate-500">{a.correlation_id}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* BACKTEST EXPERIMENT DETAIL DRAWER                                 */}
      {/* ================================================================= */}
      {selectedExp && (
        <div className="fixed inset-0 z-50 bg-black/75 flex justify-end">
          <div className="w-full max-w-4xl bg-[#070b12] border-l border-slate-700 h-full overflow-y-auto p-5 space-y-4">
            <div className="flex items-start justify-between border-b border-slate-800 pb-3">
              <div>
                <h3 className="text-base font-bold text-white font-mono">{selectedExp.experiment_name}</h3>
                <div className="text-xs font-mono text-slate-400">
                  {selectedExp.start_date} → {selectedExp.end_date} · Fidelity: {selectedExp.fill_fidelity_level} · Cost:{' '}
                  {selectedExp.cost_model_label} · Embargo: {selectedExp.embargo_sessions} sessions
                </div>
              </div>
              <button onClick={() => setSelectedExp(null)} className="p-1.5 rounded bg-slate-800 text-slate-300">
                <X size={16} />
              </button>
            </div>

            {selectedExp.warnings?.length > 0 && (
              <div className="p-3 rounded bg-amber-500/10 border border-amber-500/40 text-xs font-mono text-amber-200 space-y-1">
                {selectedExp.warnings.map((w: string, i: number) => (
                  <div key={i}>• {w}</div>
                ))}
              </div>
            )}

            {/* Sensitivity Table */}
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="text-xs font-bold uppercase text-slate-200">Slippage &amp; Cost Stress Sensitivity</div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-xs">
                {Object.entries(selectedExp.sensitivity || {}).map(([k, m]: [string, any]) => (
                  <div key={k} className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                    <div className="font-bold text-sky-300">{k}</div>
                    <div>Net P&amp;L: {fmtInr(m.net_pnl_inr)} ({m.net_return_pct}%)</div>
                    <div className="text-[10px] text-slate-400">
                      Trades: {m.total_trades} · Expectancy: {m.expectancy_r}R · MaxDD: {m.max_drawdown_pct}%
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Walk-Forward Folds & Untouched Holdout */}
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="text-xs font-bold uppercase text-slate-200">Chronological Walk-Forward Folds &amp; Untouched Holdout</div>
              <div className="space-y-1.5 font-mono text-[11px]">
                {(selectedExp.walk_forward || []).map((f: any) => (
                  <div key={f.fold_label} className="p-2 rounded bg-[#070b12] border border-slate-800 flex flex-wrap justify-between gap-2">
                    <span className="font-bold text-slate-200">
                      {f.fold_label}: Test {f.test_start} → {f.test_end} (Embargo {f.embargo_sessions}d)
                    </span>
                    <span className="text-sky-300">
                      Trades {f.metrics?.total_trades ?? 0} · Net {fmtInr(f.metrics?.net_pnl_inr)}
                    </span>
                  </div>
                ))}
                {selectedExp.holdout?.start_date && (
                  <div className="p-2 rounded bg-indigo-500/10 border border-indigo-500/40 flex flex-wrap justify-between gap-2">
                    <span className="font-bold text-indigo-200">
                      UNTOUCHED HOLDOUT: {selectedExp.holdout.start_date} → {selectedExp.holdout.end_date} (Embargo{' '}
                      {selectedExp.holdout.embargo_before_holdout_sessions}d)
                    </span>
                    <span className="text-indigo-200">
                      Trades {selectedExp.holdout.metrics?.total_trades ?? 0} · Net {fmtInr(selectedExp.holdout.metrics?.net_pnl_inr)}
                    </span>
                  </div>
                )}
              </div>
            </div>

            {/* Benchmark */}
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 font-mono text-xs space-y-1">
              <div className="font-bold text-slate-200 font-sans uppercase">Benchmark Comparison</div>
              <div>
                Strategy Net: {selectedExp.benchmark?.strategy_net_return_pct}% vs {selectedExp.benchmark?.benchmark_name} (
                {selectedExp.benchmark?.benchmark_type}): {selectedExp.benchmark?.benchmark_return_pct}% · Cash Baseline: 0.00%
              </div>
              <div className="text-[10px] text-amber-300">{selectedExp.benchmark?.disclaimer}</div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
