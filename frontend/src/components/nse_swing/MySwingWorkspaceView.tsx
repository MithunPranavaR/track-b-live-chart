import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  Bell,
  Bookmark,
  Briefcase,
  CalendarClock,
  CheckCircle2,
  Plus,
  ShieldAlert,
  Trash2,
} from 'lucide-react';
import {
  acknowledgeWorkspaceAlert,
  addWorkspaceHolding,
  addWorkspaceWatchlist,
  createWorkspaceHolding,
  deleteWorkspaceHolding,
  deleteWorkspaceWatchlist,
  evaluateWorkspaceAlerts,
  getWorkspaceDailyActionPlan,
  getWorkspaceLiveStopMonitor,
  getWorkspacePortfolio,
  listWorkspaceAlerts,
  listWorkspaceWatchlist,
  partialExitWorkspaceHolding,
  patchWorkspaceWatchlist,
  promoteWorkspaceWatchlist,
  resolveWorkspaceAlert,
  updateWorkspaceHoldingStop,
  type LiveStopMonitorSnapshot,
} from '../../lib/nse-swing-api';
import type {
  DailyActionPlanResponse,
  PortfolioHoldingIntelligence,
  PortfolioIntelligenceResponse,
  WatchlistItem,
  WorkspaceAlert,
} from '../../types/nse-swing';

import type { NseSwingNotifyFn } from './NseSwingWorkspace';

interface Props {
  scanRunId?: string;
  onInspectStock: (symbol: string) => void;
  onUrgentAlertCountChange?: (cnt: number) => void;
  headerControls?: React.ReactNode;
  refreshTick?: number;
  onNotify?: NseSwingNotifyFn;
}

type WsSubTab = 'action_plan' | 'watchlist' | 'portfolio' | 'alerts';

const fmtInr = (v: number | null | undefined) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const statusBadgeCls = (st: string) => {
  if (['STOP_BREACHED', 'THESIS_INVALIDATED', 'TIME_EXIT_DUE', 'URGENT'].includes(st)) {
    return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
  }
  if (['STOP_APPROACHING', 'NEWS_EVENT_RISK', 'MONITOR_VOLUME', 'MONITOR_BREAKOUT', 'DATA_STALE', 'WARNING'].includes(st)) {
    return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
  }
  if (['HOLD_SETUP_INTACT', 'TARGET_REACHED', 'TARGET_APPROACHING', 'SETUP_CONFIRMED', 'INFO'].includes(st)) {
    return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
  }
  return 'bg-slate-800 text-slate-300 border-slate-700';
};

export const MySwingWorkspaceView: React.FC<Props> = ({
  scanRunId,
  onInspectStock,
  onUrgentAlertCountChange,
  headerControls,
  refreshTick = 0,
  onNotify,
}) => {
  const [wsTab, setWsTab] = useState<WsSubTab>('action_plan');
  const [, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);

  const [actionPlan, setActionPlan] = useState<DailyActionPlanResponse | null>(null);
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([]);
  const [wlSearch, setWlSearch] = useState('');
  const [wlStatusFilter, setWlStatusFilter] = useState('');
  const [portfolio, setPortfolio] = useState<PortfolioIntelligenceResponse | null>(null);
  const [alerts, setAlerts] = useState<WorkspaceAlert[]>([]);
  const [stopMonitor, setStopMonitor] = useState<LiveStopMonitorSnapshot | null>(null);
  const [urgentCount, setUrgentCount] = useState(0);
  const [desktopNotifEnabled, setDesktopNotifEnabled] = useState(false);

  // Quick Add Watchlist & Record Holding modal states
  const [newWlSym, setNewWlSym] = useState('');
  const [newWlNotes, setNewWlNotes] = useState('');
  const [showNewHolding, setShowNewHolding] = useState(false);
  const [nhForm, setNhForm] = useState({
    symbol: '',
    holding_type: 'MANUALLY_RECORDED_EXTERNAL_HOLDING' as 'MANUALLY_RECORDED_EXTERNAL_HOLDING' | 'PAPER_POSITION',
    entry_price: '',
    initial_qty: '10',
    structural_stop: '',
    target_1: '',
    target_2: '',
    notes: '',
  });

  // Inline Portfolio Action States
  const [exitTarget, setExitTarget] = useState<PortfolioHoldingIntelligence | null>(null);
  const [exitQty, setExitQty] = useState('');
  const [exitPx, setExitPx] = useState('');
  const [addTarget, setAddTarget] = useState<PortfolioHoldingIntelligence | null>(null);
  const [addQty, setAddQty] = useState('');
  const [addPx, setAddPx] = useState('');
  const [stopTarget, setStopTarget] = useState<PortfolioHoldingIntelligence | null>(null);
  const [newStopPx, setNewStopPx] = useState('');
  const [promoteTarget, setPromoteTarget] = useState<WatchlistItem | null>(null);

  const onUrgentRef = useRef(onUrgentAlertCountChange);
  const onNotifyRef = useRef(onNotify);
  useEffect(() => {
    onUrgentRef.current = onUrgentAlertCountChange;
    onNotifyRef.current = onNotify;
  }, [onUrgentAlertCountChange, onNotify]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [ap, wl, pt, al, sm] = await Promise.all([
        getWorkspaceDailyActionPlan(false),
        listWorkspaceWatchlist({ status: wlStatusFilter || undefined, search: wlSearch || undefined }),
        getWorkspacePortfolio({ allow_live_quotes: false }),
        listWorkspaceAlerts(),
        getWorkspaceLiveStopMonitor(true).catch(() => null),
      ]);
      setActionPlan(ap);
      setWatchlist(wl.items || []);
      setPortfolio(pt);
      setAlerts(al.items || []);
      if (sm) setStopMonitor(sm);
      setUrgentCount(al.urgent_active_count ?? 0);
      onUrgentRef.current?.(al.urgent_active_count ?? 0);
    } catch (e: any) {
      setBanner({ tone: 'err', text: e?.message || 'Failed loading My Swing Workspace.' });
    } finally {
      setLoading(false);
    }
  }, [wlSearch, wlStatusFilter]);

  // Dedicated isolated near-real-time stop-loss monitor polling (Part G — strictly un-cached no-store)
  useEffect(() => {
    const timer = window.setInterval(() => {
      getWorkspaceLiveStopMonitor(true)
        .then((sm) => {
          setStopMonitor(sm);
          if (sm.new_breach_alerts_persisted > 0) {
            onNotifyRef.current?.({
              type: 'error',
              title: 'STOP-LOSS BREACH DETECTED',
              message: `${sm.breached_count} open holding(s) breached structural stop. Review immediately (no live broker order placed).`,
              dedupeKey: `stop_breach_${sm.evaluated_at_utc.slice(0, 16)}`,
              showToast: true,
            });
            listWorkspaceAlerts().then((al) => {
              setAlerts(al.items || []);
              setUrgentCount(al.urgent_active_count ?? 0);
              onUrgentRef.current?.(al.urgent_active_count ?? 0);
            }).catch(() => {});
          }
        })
        .catch(() => {});
    }, 30_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll, refreshTick]);

  const handleAddWatchlist = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newWlSym.trim()) return;
    try {
      await addWorkspaceWatchlist({ symbol: newWlSym.trim().toUpperCase(), scan_run_id: scanRunId, user_notes: newWlNotes });
      setNewWlSym('');
      setNewWlNotes('');
      setBanner({ tone: 'ok', text: `Added ${newWlSym.trim().toUpperCase()} to watchlist.` });
      await loadAll();
    } catch (err: any) {
      setBanner({ tone: 'err', text: err?.message || 'Failed adding watchlist symbol.' });
    }
  };

  const handleCreateHolding = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await createWorkspaceHolding({
        symbol: nhForm.symbol.trim().toUpperCase(),
        holding_type: nhForm.holding_type,
        entry_price: Number(nhForm.entry_price),
        initial_qty: Number(nhForm.initial_qty),
        structural_stop: Number(nhForm.structural_stop),
        target_1: Number(nhForm.target_1),
        target_2: Number(nhForm.target_2),
        scan_run_id: scanRunId,
        notes: nhForm.notes,
      });
      setShowNewHolding(false);
      setBanner({ tone: 'ok', text: `Recorded ${nhForm.symbol.toUpperCase()} (${nhForm.holding_type}).` });
      await loadAll();
    } catch (err: any) {
      setBanner({ tone: 'err', text: err?.message || 'Failed creating holding.' });
    }
  };

  const handleEvaluateAlerts = async () => {
    try {
      const res = await evaluateWorkspaceAlerts({ allow_live_quotes: true });
      setAlerts(res.items || []);
      setUrgentCount(res.urgent_active_count ?? 0);
      onUrgentAlertCountChange?.(res.urgent_active_count ?? 0);
      setBanner({
        tone: 'ok',
        text: `Alert evaluation complete: ${res.created_count} new alert(s), ${res.deduplicated_existing_count} deduplicated.`,
      });
      if (desktopNotifEnabled && typeof Notification !== 'undefined' && Notification.permission === 'granted') {
        const urgent = (res.items || []).filter((x) => x.status === 'ACTIVE' && x.severity === 'URGENT');
        if (urgent.length > 0) {
          new Notification(urgent[0].title, { body: urgent[0].message });
        }
      }
      await loadAll();
    } catch (err: any) {
      setBanner({ tone: 'err', text: err?.message || 'Alert evaluation failed.' });
    }
  };

  const handleToggleDesktopNotif = async () => {
    if (typeof Notification === 'undefined') return;
    if (!desktopNotifEnabled) {
      const perm = await Notification.requestPermission();
      setDesktopNotifEnabled(perm === 'granted');
    } else {
      setDesktopNotifEnabled(false);
    }
  };

  const monWarning = portfolio?.monitoring_warning || actionPlan?.monitoring_warning;

  useEffect(() => {
    if (banner && onNotify) {
      onNotify({
        type: banner.tone === 'ok' ? 'success' : 'error',
        title: 'MY WORKSPACE',
        message: banner.text,
      });
      setBanner(null);
    }
  }, [banner, onNotify]);

  useEffect(() => {
    if (monWarning && onNotify) {
      onNotify({
        type: 'warning',
        title: 'STOP MONITORING · EOD FALLBACK',
        message: monWarning,
        dedupeKey: `ws_mon_${monWarning}`,
        showToast: false,
      });
    }
  }, [monWarning, onNotify]);

  return (
    <div className="space-y-4 text-xs">
      {/* Global Workspace Status Header */}
      <div className="nse-panel px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-semibold text-white">Personal Swing Workspace</span>
          <span className="nse-pill bg-emerald-500/15 text-emerald-300 border-emerald-500/30">
            Paper &amp; Tracking Only · Max 5 Sessions
          </span>
          {stopMonitor ? (
            <span
              title={
                stopMonitor.monitoring_warning ||
                `Isolated Live Stop Monitor (no-store BYPASS) · Heartbeat ${stopMonitor.monitoring_heartbeat_utc || '—'} · Last Tick ${stopMonitor.last_tick_timestamp || 'N/A'}`
              }
              className={`nse-pill font-mono ${
                stopMonitor.monitoring_impaired
                  ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                  : stopMonitor.feed_healthy
                    ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                    : 'bg-slate-800/80 text-slate-300 border-slate-700'
              }`}
            >
              {stopMonitor.monitoring_impaired ? (
                <AlertTriangle size={11} aria-hidden="true" focusable="false" />
              ) : (
                <CheckCircle2 size={11} aria-hidden="true" focusable="false" />
              )}
              <span>
                {stopMonitor.monitoring_impaired
                  ? 'Stop Monitor Impaired (EOD Fallback)'
                  : stopMonitor.feed_healthy
                    ? `Live Stop Monitor (${stopMonitor.feed_freshness_seconds ?? 0}s)`
                    : 'Stop Monitor Standby (Live Bypass)'}
              </span>
            </span>
          ) : (
            monWarning && (
              <span
                title={monWarning}
                className="nse-pill bg-amber-500/15 text-amber-300 border-amber-500/35"
              >
                <AlertTriangle size={11} aria-hidden="true" focusable="false" />
                <span>EOD Fallback</span>
              </span>
            )
          )}
          {urgentCount > 0 && (
            <span className="nse-pill bg-rose-500/20 text-rose-200 border-rose-500/45 font-mono">
              {urgentCount} Urgent Alert{urgentCount === 1 ? '' : 's'}
            </span>
          )}
        </div>
        {headerControls}
      </div>

      {/* 4 Sub-View Switcher */}
      <div className="flex flex-wrap gap-2 font-mono">
        {([
          { id: 'action_plan', label: 'Daily Action Plan', icon: CalendarClock },
          { id: 'watchlist', label: `My Watchlist (${watchlist.length})`, icon: Bookmark },
          { id: 'portfolio', label: `My Portfolio (${portfolio?.summary?.open_holdings_count ?? 0} Open)`, icon: Briefcase },
          { id: 'alerts', label: `Stop-Loss & Alerts (${urgentCount} Urgent)`, icon: Bell },
        ] as Array<{ id: WsSubTab; label: string; icon: typeof Bell }>).map((t) => {
          const Icon = t.icon;
          const act = wsTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setWsTab(t.id)}
              className={`px-3 py-1.5 rounded border flex items-center gap-1.5 ${act
                ? 'bg-sky-600 text-white border-sky-400 font-bold'
                : 'bg-[#0b111e] text-slate-300 border-slate-800 hover:border-slate-700'
                }`}
            >
              <Icon size={13} aria-hidden="true" focusable="false" />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {/* 1. DAILY ACTION PLAN */}
      {wsTab === 'action_plan' && actionPlan && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-emerald-500/30 space-y-2">
              <h3 className="text-xs font-bold uppercase text-emerald-300">Continuing Holdings ({actionPlan.continuing_holdings.length})</h3>
              {actionPlan.continuing_holdings.length === 0 ? (
                <p className="text-slate-400">No active continuing holdings.</p>
              ) : (
                actionPlan.continuing_holdings.map((h) => (
                  <div key={h.id} className="p-2 rounded bg-[#070b12] border border-slate-800 font-mono text-[11px] space-y-1">
                    <div className="flex justify-between">
                      <strong className="text-white">{h.symbol} ({h.session_label})</strong>
                      <span className={`px-1.5 py-0.5 rounded border text-[9px] ${statusBadgeCls(h.intelligence_status)}`}>{h.intelligence_status}</span>
                    </div>
                    <div className="text-slate-300">Net Unrl: <strong className={h.unrealized_net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{fmtInr(h.unrealized_net_pnl)}</strong> · Stop {fmtInr(h.structural_stop)}</div>
                    <div className="font-sans text-slate-400">{h.guidance}</div>
                  </div>
                ))
              )}
            </div>

            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-rose-500/35 space-y-2">
              <h3 className="text-xs font-bold uppercase text-rose-300">Invalidated / Exit-Due ({actionPlan.invalidated_theses.length})</h3>
              {actionPlan.invalidated_theses.length === 0 ? (
                <p className="text-slate-400">No stop breaches or Session 5 time-exits currently pending.</p>
              ) : (
                actionPlan.invalidated_theses.map((h) => (
                  <div key={h.id} className="p-2 rounded bg-rose-500/10 border border-rose-500/40 font-mono text-[11px] space-y-1">
                    <div className="flex justify-between">
                      <strong className="text-white">{h.symbol} ({h.session_label})</strong>
                      <span className="text-rose-300 font-bold">{h.intelligence_status}</span>
                    </div>
                    <div className="font-sans text-rose-200">{h.guidance}</div>
                  </div>
                ))
              )}
            </div>

            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-sky-500/30 space-y-2">
              <h3 className="text-xs font-bold uppercase text-sky-300">New Signals &amp; Watchlist</h3>
              <p className="text-[11px] text-amber-200 bg-amber-500/10 border border-amber-500/30 p-2 rounded">
                {actionPlan.new_signals_and_watchlist.clearance_note}
              </p>
              <div className="space-y-1.5 max-h-48 overflow-y-auto">
                {(actionPlan.new_signals_and_watchlist.scan_candidates || []).slice(0, 6).map((c) => (
                  <div key={c.symbol} className="p-1.5 rounded bg-[#070b12] border border-slate-800 flex items-center justify-between font-mono text-[11px]">
                    <span><strong className="text-white">{c.symbol}</strong> · {c.state} ({c.score.toFixed(1)})</span>
                    <button type="button" onClick={() => onInspectStock(c.symbol)} className="text-sky-400 underline"><span>Inspect</span></button>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {actionPlan.phases.map((ph) => (
              <div key={ph.phase_id} className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1.5">
                <div className="flex items-center justify-between font-mono text-[10px]">
                  <span className="text-sky-400 font-bold">{ph.window_ist}</span>
                  <span className="text-slate-500">{ph.phase_id}</span>
                </div>
                <div className="font-bold text-slate-200">{ph.title}</div>
                <ul className="list-disc pl-4 space-y-0.5 text-[11px] text-slate-300">
                  {ph.tasks.map((tk, i) => <li key={i}>{tk}</li>)}
                </ul>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 2. MY WATCHLIST */}
      {wsTab === 'watchlist' && (
        <div className="space-y-3">
          <form onSubmit={handleAddWatchlist} className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-center gap-2 font-mono">
            <input
              type="text"
              placeholder="Symbol (e.g. LUPIN)"
              value={newWlSym}
              onChange={(e) => setNewWlSym(e.target.value)}
              className="bg-[#070b12] border border-slate-700 rounded px-2.5 py-1 text-xs w-40"
            />
            <input
              type="text"
              placeholder="Thesis / Notes..."
              value={newWlNotes}
              onChange={(e) => setNewWlNotes(e.target.value)}
              className="bg-[#070b12] border border-slate-700 rounded px-2.5 py-1 text-xs flex-1 min-w-[200px]"
            />
            <button type="submit" className="px-3 py-1 rounded bg-sky-600 hover:bg-sky-500 text-white font-bold flex items-center gap-1">
              <Plus size={12} aria-hidden="true" focusable="false" />
              <span>Add Watchlist</span>
            </button>
            <input
              type="text"
              placeholder="Filter watchlist..."
              value={wlSearch}
              onChange={(e) => setWlSearch(e.target.value)}
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs w-36"
            />
            <select value={wlStatusFilter} onChange={(e) => setWlStatusFilter(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-xs">
              <option value="">All Statuses</option>
              <option value="WATCHING">WATCHING</option>
              <option value="APPROACHING_TRIGGER">APPROACHING_TRIGGER</option>
              <option value="SETUP_CONFIRMED">SETUP_CONFIRMED</option>
              <option value="EVENT_RISK">EVENT_RISK</option>
              <option value="PROMOTED_TO_PORTFOLIO">PROMOTED</option>
            </select>
          </form>

          {watchlist.length === 0 ? (
            <div className="p-6 text-center rounded-lg bg-[#0b111e] border border-slate-800 text-slate-400">
              No watchlist items saved yet. Click <strong>+ Watchlist</strong> inside any Stock Insight Report or add a symbol above.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {watchlist.map((w) => (
                <div key={w.id} className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2 font-mono">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <button type="button" onClick={() => onInspectStock(w.symbol)} className="text-sm font-bold text-white hover:text-sky-300 underline">
                        <span>{w.symbol}</span>
                      </button>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-amber-300">{w.priority}</span>
                      <span className={`text-[10px] px-1.5 py-0.5 rounded border ${statusBadgeCls(w.status)}`}>{w.status}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          setPromoteTarget(w);
                          setNhForm({
                            symbol: w.symbol,
                            holding_type: 'MANUALLY_RECORDED_EXTERNAL_HOLDING',
                            entry_price: String(w.current_price ?? w.intended_entry_trigger ?? ''),
                            initial_qty: '10',
                            structural_stop: String(w.invalidation_level ?? ''),
                            target_1: String(w.current_price ? (w.current_price * 1.03).toFixed(2) : ''),
                            target_2: String(w.current_price ? (w.current_price * 1.045).toFixed(2) : ''),
                            notes: w.user_notes,
                          });
                        }}
                        className="px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[10px] flex items-center gap-1"
                      >
                        <ArrowUpRight size={11} aria-hidden="true" focusable="false" />
                        <span>Promote</span>
                      </button>
                      <button
                        type="button"
                        onClick={async () => { await deleteWorkspaceWatchlist(w.id); await loadAll(); }}
                        className="p-1 rounded bg-rose-500/15 text-rose-300 hover:bg-rose-500/30"
                        aria-label={`Remove ${w.symbol} from watchlist`}
                      >
                        <Trash2 size={12} aria-hidden="true" focusable="false" />
                      </button>
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-300 grid grid-cols-3 gap-2">
                    <div>Score: <strong>{w.score.toFixed(1)}</strong></div>
                    <div>Price: <strong>{fmtInr(w.current_price)}</strong></div>
                    <div>Trigger: <strong className="text-sky-300">{fmtInr(w.intended_entry_trigger)}</strong></div>
                  </div>
                  <div className="text-[11px] font-sans text-slate-400">{w.relevant_news_summary}</div>
                  {w.user_notes && <div className="text-[11px] font-sans text-slate-200">Note: {w.user_notes}</div>}
                  <div className="flex items-center justify-between text-[10px] text-slate-500">
                    <span>Expires: {w.expires_at ?? '—'}</span>
                    <button
                      type="button"
                      onClick={async () => {
                        const nextPri = w.priority === 'HIGH' ? 'MEDIUM' : 'HIGH';
                        await patchWorkspaceWatchlist(w.id, { priority: nextPri });
                        await loadAll();
                      }}
                      className="text-sky-400 underline"
                    >
                      <span>Toggle Priority</span>
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {promoteTarget && (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                try {
                  await promoteWorkspaceWatchlist(promoteTarget.id, {
                    holding_type: nhForm.holding_type,
                    entry_price: Number(nhForm.entry_price),
                    initial_qty: Number(nhForm.initial_qty),
                    structural_stop: Number(nhForm.structural_stop),
                    target_1: Number(nhForm.target_1),
                    target_2: Number(nhForm.target_2),
                    notes: nhForm.notes,
                  });
                  setPromoteTarget(null);
                  setWsTab('portfolio');
                  await loadAll();
                } catch (err: any) {
                  setBanner({ tone: 'err', text: err?.message || 'Promotion failed.' });
                }
              }}
              className="p-3.5 rounded-lg bg-[#0d1526] border border-emerald-500/40 space-y-2 font-mono"
            >
              <div className="font-bold text-emerald-300">Promote {promoteTarget.symbol} Watchlist Item to Portfolio</div>
              <div className="grid grid-cols-2 md:grid-cols-6 gap-2">
                <select value={nhForm.holding_type} onChange={(e) => setNhForm({ ...nhForm, holding_type: e.target.value as any })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1">
                  <option value="MANUALLY_RECORDED_EXTERNAL_HOLDING">External Holding</option>
                  <option value="PAPER_POSITION">Paper Position</option>
                </select>
                <input type="number" step="0.05" required placeholder="Entry ₹" value={nhForm.entry_price} onChange={(e) => setNhForm({ ...nhForm, entry_price: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" min="1" required placeholder="Qty" value={nhForm.initial_qty} onChange={(e) => setNhForm({ ...nhForm, initial_qty: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" step="0.05" required placeholder="Stop ₹" value={nhForm.structural_stop} onChange={(e) => setNhForm({ ...nhForm, structural_stop: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" step="0.05" required placeholder="T1 ₹" value={nhForm.target_1} onChange={(e) => setNhForm({ ...nhForm, target_1: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" step="0.05" required placeholder="T2 ₹" value={nhForm.target_2} onChange={(e) => setNhForm({ ...nhForm, target_2: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
              </div>
              <div className="flex gap-2">
                <button type="submit" className="px-3 py-1 rounded bg-emerald-600 text-white font-bold"><span>Confirm Promotion</span></button>
                <button type="button" onClick={() => setPromoteTarget(null)} className="px-3 py-1 rounded bg-slate-800 text-slate-300"><span>Cancel</span></button>
              </div>
            </form>
          )}
        </div>
      )}

      {/* 3. MY PORTFOLIO & DAILY PORTFOLIO INTELLIGENCE */}
      {wsTab === 'portfolio' && portfolio && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3 font-mono">
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400">OPEN HOLDINGS</div>
              <div className="text-base font-bold text-white">{portfolio.summary.open_holdings_count} (Ext {portfolio.summary.external_tracking_count} · Paper {portfolio.summary.paper_count})</div>
            </div>
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400">OPEN EXPOSURE</div>
              <div className="text-base font-bold text-sky-300">{fmtInr(portfolio.summary.open_exposure_inr)}</div>
            </div>
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400">UNREALIZED NET P&amp;L</div>
              <div className={`text-base font-bold ${portfolio.summary.unrealized_net_pnl_inr >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>{fmtInr(portfolio.summary.unrealized_net_pnl_inr)}</div>
            </div>
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
              <div className="text-[10px] text-slate-400">REALIZED NET P&amp;L</div>
              <div className={`text-base font-bold ${portfolio.summary.realized_net_pnl_inr >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>{fmtInr(portfolio.summary.realized_net_pnl_inr)}</div>
            </div>
            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 flex items-center justify-center">
              <button
                type="button"
                onClick={() => setShowNewHolding((v) => !v)}
                className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-bold flex items-center gap-1"
              >
                <Plus size={13} aria-hidden="true" focusable="false" />
                <span>Record Holding</span>
              </button>
            </div>
          </div>

          {showNewHolding && (
            <form onSubmit={handleCreateHolding} className="p-3.5 rounded-lg bg-[#0d1526] border border-slate-700 space-y-2 font-mono">
              <div className="font-bold text-emerald-300">Record External Executed Holding or Paper Position (Max 5 Trading Sessions)</div>
              <div className="grid grid-cols-2 md:grid-cols-7 gap-2">
                <input type="text" required placeholder="Symbol" value={nhForm.symbol} onChange={(e) => setNhForm({ ...nhForm, symbol: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <select value={nhForm.holding_type} onChange={(e) => setNhForm({ ...nhForm, holding_type: e.target.value as any })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1">
                  <option value="MANUALLY_RECORDED_EXTERNAL_HOLDING">External Holding (Tracking)</option>
                  <option value="PAPER_POSITION">Paper Position</option>
                </select>
                <input type="number" step="0.05" required placeholder="Fill ₹" value={nhForm.entry_price} onChange={(e) => setNhForm({ ...nhForm, entry_price: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" min="1" required placeholder="Qty" value={nhForm.initial_qty} onChange={(e) => setNhForm({ ...nhForm, initial_qty: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" step="0.05" required placeholder="Stop ₹" value={nhForm.structural_stop} onChange={(e) => setNhForm({ ...nhForm, structural_stop: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" step="0.05" required placeholder="T1 ₹" value={nhForm.target_1} onChange={(e) => setNhForm({ ...nhForm, target_1: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
                <input type="number" step="0.05" required placeholder="T2 ₹" value={nhForm.target_2} onChange={(e) => setNhForm({ ...nhForm, target_2: e.target.value })} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
              </div>
              <div className="flex gap-2">
                <button type="submit" className="px-3 py-1 rounded bg-emerald-600 text-white font-bold"><span>Save Holding</span></button>
                <button type="button" onClick={() => setShowNewHolding(false)} className="px-3 py-1 rounded bg-slate-800 text-slate-300"><span>Cancel</span></button>
              </div>
            </form>
          )}

          {portfolio.items.length === 0 ? (
            <div className="p-6 text-center rounded-lg bg-[#0b111e] border border-slate-800 text-slate-400">
              No holdings recorded yet. Record an actual externally executed swing trade or paper position above to track Daily Portfolio Intelligence &amp; 5-session exit countdowns.
            </div>
          ) : (
            <div className="space-y-2.5">
              {portfolio.items.map((h) => (
                <div key={h.id} className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2 font-mono">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <button type="button" onClick={() => onInspectStock(h.symbol)} className="text-sm font-bold text-white hover:text-sky-300 underline">
                        <span>{h.symbol}</span>
                      </button>
                      <span className={`text-[10px] px-1.5 py-0.5 rounded border ${h.tracking_only ? 'bg-indigo-500/20 text-indigo-200 border-indigo-500/40' : 'bg-sky-500/20 text-sky-200 border-sky-500/40'}`}>
                        {h.holding_type}
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 font-bold">{h.session_label}</span>
                      <span className={`text-[10px] px-1.5 py-0.5 rounded border font-bold ${statusBadgeCls(h.intelligence_status)}`}>{h.intelligence_status}</span>
                    </div>
                    <div className="flex flex-wrap gap-1.5 text-[10px]">
                      {h.remaining_qty > 0 && (
                        <>
                          <button type="button" onClick={() => { setExitTarget(h); setExitQty(String(h.remaining_qty)); setExitPx(String(h.current_price ?? h.entry_price)); }} className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 border border-sky-500/40"><span>Partial / Exit</span></button>
                          <button type="button" onClick={() => { setAddTarget(h); setAddQty('5'); setAddPx(String(h.current_price ?? h.entry_price)); }} className="px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"><span>+ Add Winner</span></button>
                          <button type="button" onClick={() => { setStopTarget(h); setNewStopPx(String(h.structural_stop)); }} className="px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40"><span>Trail Stop</span></button>
                        </>
                      )}
                      <button type="button" onClick={async () => { await deleteWorkspaceHolding(h.id); await loadAll(); }} className="px-2 py-0.5 rounded bg-rose-500/15 text-rose-300" aria-label={`Delete holding ${h.symbol}`}>
                        <span>Delete</span>
                      </button>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 md:grid-cols-6 gap-2 text-[11px] bg-[#070b12] p-2 rounded">
                    <div>Qty: <strong className="text-white">{h.remaining_qty}/{h.initial_qty}</strong></div>
                    <div>Entry: <strong>{fmtInr(h.entry_price)}</strong></div>
                    <div>Cur ({h.price_source === 'EOD_CLOSE_FALLBACK' ? 'EOD' : 'LIVE'}): <strong>{fmtInr(h.current_price)}</strong></div>
                    <div>Stop: <strong className="text-rose-400">{fmtInr(h.structural_stop)}</strong> ({h.distance_to_stop_pct}%)</div>
                    <div>T1/T2: <strong className="text-emerald-400">{fmtInr(h.target_1)}</strong> / {fmtInr(h.target_2)}</div>
                    <div>Net Unrl / Real: <strong className={(h.unrealized_net_pnl + h.realized_net_pnl) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>{fmtInr(h.unrealized_net_pnl)} / {fmtInr(h.realized_net_pnl)}</strong></div>
                  </div>
                  <div className="font-sans text-[11px] text-slate-300">Max Hold: {h.max_hold_date} · {h.guidance}</div>
                </div>
              ))}
            </div>
          )}

          {/* Partial Exit / Add Winner / Trail Stop Inline Dialogs */}
          {exitTarget && (
            <form onSubmit={async (e) => {
              e.preventDefault();
              try {
                await partialExitWorkspaceHolding(exitTarget.id, { exit_qty: Number(exitQty), exit_price: Number(exitPx) });
                setExitTarget(null);
                await loadAll();
              } catch (err: any) { setBanner({ tone: 'err', text: err?.message }); }
            }} className="p-3 rounded bg-[#0d1526] border border-sky-500/40 flex flex-wrap items-center gap-2 font-mono">
              <strong className="text-sky-300">Exit {exitTarget.symbol}:</strong>
              <input type="number" min="1" max={exitTarget.remaining_qty} value={exitQty} onChange={(e) => setExitQty(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 w-24" />
              <input type="number" step="0.05" value={exitPx} onChange={(e) => setExitPx(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 w-28" />
              <button type="submit" className="px-3 py-1 rounded bg-sky-600 text-white font-bold"><span>Record Exit</span></button>
              <button type="button" onClick={() => setExitTarget(null)} className="px-2 py-1 rounded bg-slate-800 text-slate-300"><span>Cancel</span></button>
            </form>
          )}
          {addTarget && (
            <form onSubmit={async (e) => {
              e.preventDefault();
              try {
                await addWorkspaceHolding(addTarget.id, { add_qty: Number(addQty), add_price: Number(addPx) });
                setAddTarget(null);
                await loadAll();
              } catch (err: any) { setBanner({ tone: 'err', text: err?.message }); }
            }} className="p-3 rounded bg-[#0d1526] border border-emerald-500/40 flex flex-wrap items-center gap-2 font-mono">
              <strong className="text-emerald-300">Scale Winner {addTarget.symbol} (No Averaging Down!):</strong>
              <input type="number" min="1" value={addQty} onChange={(e) => setAddQty(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 w-24" />
              <input type="number" step="0.05" value={addPx} onChange={(e) => setAddPx(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 w-28" />
              <button type="submit" className="px-3 py-1 rounded bg-emerald-600 text-white font-bold"><span>Confirm Add</span></button>
              <button type="button" onClick={() => setAddTarget(null)} className="px-2 py-1 rounded bg-slate-800 text-slate-300"><span>Cancel</span></button>
            </form>
          )}
          {stopTarget && (
            <form onSubmit={async (e) => {
              e.preventDefault();
              try {
                await updateWorkspaceHoldingStop(stopTarget.id, { new_stop: Number(newStopPx) });
                setStopTarget(null);
                await loadAll();
              } catch (err: any) { setBanner({ tone: 'err', text: err?.message }); }
            }} className="p-3 rounded bg-[#0d1526] border border-amber-500/40 flex flex-wrap items-center gap-2 font-mono">
              <strong className="text-amber-300">Trail Stop {stopTarget.symbol} (&gt;= ₹{stopTarget.original_structural_stop}):</strong>
              <input type="number" step="0.05" value={newStopPx} onChange={(e) => setNewStopPx(e.target.value)} className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 w-28" />
              <button type="submit" className="px-3 py-1 rounded bg-amber-600 text-white font-bold"><span>Update Stop</span></button>
              <button type="button" onClick={() => setStopTarget(null)} className="px-2 py-1 rounded bg-slate-800 text-slate-300"><span>Cancel</span></button>
            </form>
          )}
        </div>
      )}

      {/* 4. STOP-LOSS & WORKSPACE ALERTS */}
      {wsTab === 'alerts' && (
        <div className="space-y-3">
          <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-center justify-between gap-2 font-mono">
            <div className="flex items-center gap-2">
              <ShieldAlert size={14} aria-hidden="true" focusable="false" className="text-rose-400" />
              <span>Stop-Loss &amp; Thesis Alerts (Deduplicated · Zero Live Orders)</span>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleToggleDesktopNotif}
                className={`px-2.5 py-1 rounded border text-[11px] ${desktopNotifEnabled ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' : 'bg-slate-800 text-slate-300 border-slate-700'}`}
              >
                <span>{desktopNotifEnabled ? 'Desktop Notifications ON' : 'Enable Desktop Notifications'}</span>
              </button>
              <button
                type="button"
                onClick={handleEvaluateAlerts}
                className="px-3 py-1 rounded bg-rose-600 hover:bg-rose-500 text-white font-bold"
              >
                <span>Evaluate Alerts Now</span>
              </button>
            </div>
          </div>

          {alerts.length === 0 ? (
            <div className="p-6 text-center rounded-lg bg-[#0b111e] border border-slate-800 text-slate-400">
              No workspace alerts logged yet. Click <strong>Evaluate Alerts Now</strong> when holdings or watchlist triggers are active.
            </div>
          ) : (
            <div className="space-y-2">
              {alerts.map((al) => (
                <div key={al.id} className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 flex flex-wrap items-center justify-between gap-2 font-mono">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`text-[10px] px-1.5 py-0.5 rounded border font-bold ${statusBadgeCls(al.severity)}`}>{al.severity}</span>
                      <span className="font-bold text-white">{al.title}</span>
                      <span className="text-[10px] text-slate-400">[{al.alert_type} · {al.status} · {al.feed_source}]</span>
                    </div>
                    <div className="font-sans text-slate-300">{al.message}</div>
                  </div>
                  <div className="flex gap-1.5">
                    {al.status === 'ACTIVE' && (
                      <button
                        type="button"
                        onClick={async () => { await acknowledgeWorkspaceAlert(al.id); await loadAll(); }}
                        className="px-2 py-1 rounded bg-amber-500/20 text-amber-200 border border-amber-500/40 text-[10px]"
                      >
                        <span>Acknowledge</span>
                      </button>
                    )}
                    {al.status !== 'RESOLVED' && (
                      <button
                        type="button"
                        onClick={async () => { await resolveWorkspaceAlert(al.id); await loadAll(); }}
                        className="px-2 py-1 rounded bg-emerald-500/20 text-emerald-200 border border-emerald-500/40 text-[10px] flex items-center gap-1"
                      >
                        <CheckCircle2 size={11} aria-hidden="true" focusable="false" />
                        <span>Resolve</span>
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

