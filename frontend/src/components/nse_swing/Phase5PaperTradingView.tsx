import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Ban,
  Clock,
  Filter,
  PauseCircle,
  PlayCircle,
  ShieldAlert,
  X,
} from 'lucide-react';
import {
  cancelPhase5Plan,
  closePhase5PaperPosition,
  getPhase5PaperPerformance,
  getPhase5PaperPositions,
  getPhase5PaperTrades,
  getPhase5PlanDetail,
  getPhase5Plans,
  getPhase5Portfolio,
  getPhase5PositionDetail,
  setPhase5MonitorMode,
} from '../../lib/phase45-api';
import type {
  Phase5PaperPosition,
  Phase5PerformanceResponse,
  Phase5PlanDetailResponse,
  Phase5PlanRow,
  Phase5PortfolioSummary,
  Phase5PositionDetailResponse,
} from '../../types/phase45-research-trading';

import type { NseSwingNotifyFn } from './NseSwingWorkspace';

type InnerTab = 'plans' | 'positions' | 'journal';

const TEN_INDICES = [
  'NIFTY_50',
  'NIFTY_BANK',
  'NIFTY_FINANCIAL_SERVICES',
  'NIFTY_NEXT_50',
  'NIFTY_MIDCAP_150',
  'NIFTY_SMALLCAP_250',
  'NIFTY_IT',
  'NIFTY_AUTO',
  'NIFTY_PHARMA',
  'NIFTY_METAL',
];

const fmtInr = (v: number | null | undefined, dec = 2) =>
  v == null || Number.isNaN(v)
    ? '—'
    : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;

const fmtNum = (v: number | null | undefined, dec = 2) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(dec);

/** Section 14.2: Neutral, non-promotional plan status labels — NEVER "Buy" or live action cues! */
const planNeutralLabel = (st: string) => {
  if (st === 'OPEN_PAPER_POSITION' || st === 'FILLED_PAPER' || st === 'ENTRY_SIMULATED') return 'OPEN PAPER POSITION';
  if (st === 'TRIGGER_CONFIRMED') return 'TRIGGER CONFIRMED (PAPER)';
  if (st === 'WAITING_FOR_SESSION') return 'TRADE PLAN READY (WAITING SESSION)';
  if (st === 'WAITING_FOR_OPENING_RANGE' || st === 'WAITING_FOR_TRIGGER' || st === 'PLANNED_FOR_NEXT_SESSION') {
    return `WAITING (${st.replace(/_/g, ' ')})`;
  }
  if (st === 'PROVISIONAL_PENDING_RESEARCH') return 'PROVISIONAL / PENDING RESEARCH';
  if (st === 'REJECTED_UPSTREAM') return 'REJECTED UPSTREAM';
  if (st === 'BLOCKED_UPSTREAM') return 'BLOCKED UPSTREAM';
  if (st === 'NO_TRADE_DATA') return 'DATA INCOMPLETE';
  if (st === 'EXPIRED_NO_TRIGGER') return 'ENTRY NOT TRIGGERED';
  if (st.startsWith('NO_TRADE') || st.startsWith('CANCELLED') || st === 'INELIGIBLE_UPSTREAM') {
    return `NO TRADE (${st.replace(/_/g, ' ')})`;
  }
  return st.replace(/_/g, ' ');
};

const planBadgeClass = (st: string) => {
  if (st === 'OPEN_PAPER_POSITION' || st === 'FILLED_PAPER' || st === 'ENTRY_SIMULATED') return 'bg-sky-500/20 text-sky-300 border-sky-500/40';
  if (st === 'TRIGGER_CONFIRMED' || st === 'WAITING_FOR_SESSION') return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
  if (st === 'WAITING_FOR_OPENING_RANGE' || st === 'WAITING_FOR_TRIGGER' || st === 'PLANNED_FOR_NEXT_SESSION') {
    return 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40';
  }
  if (st === 'PROVISIONAL_PENDING_RESEARCH') return 'bg-amber-500/15 text-amber-300 border-amber-500/35';
  if (st === 'BLOCKED_UPSTREAM') return 'bg-red-600/25 text-red-300 border-red-500/50';
  if (st === 'REJECTED_UPSTREAM') return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
  if (st === 'NO_TRADE_DATA' || st === 'EXPIRED_NO_TRIGGER') return 'bg-slate-700/60 text-slate-300 border-slate-600';
  return 'bg-amber-500/15 text-amber-300 border-amber-500/35';
};

export const Phase5PaperTradingView: React.FC<{ headerControls?: React.ReactNode; refreshTick?: number; onNotify?: NseSwingNotifyFn }> = ({
  headerControls,
  refreshTick = 0,
  onNotify,
}) => {
  const [tab, setTab] = useState<InnerTab>('plans');
  const [, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'info' | 'error' | 'success'; text: string } | null>(null);

  const [portfolio, setPortfolio] = useState<Phase5PortfolioSummary | null>(null);
  const [plans, setPlans] = useState<Phase5PlanRow[]>([]);
  const [plansTotal, setPlansTotal] = useState(0);
  const [plansPage, setPlansPage] = useState(1);
  const PLANS_PAGE_SIZE = 15;
  const [positions, setPositions] = useState<Phase5PaperPosition[]>([]);
  const [trades, setTrades] = useState<Phase5PaperPosition[]>([]);
  const [perf, setPerf] = useState<Phase5PerformanceResponse | null>(null);

  // Unified Filter Popover (View + Plan Status + Index + Trade Result)
  const [planStatusFilter, setPlanStatusFilter] = useState('');
  const [planIndexFilter, setPlanIndexFilter] = useState('');
  const [tradeResultFilter, setTradeResultFilter] = useState<'' | 'WIN' | 'LOSS'>('');
  const [filterOpen, setFilterOpen] = useState(false);
  const filterRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!filterOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (filterRef.current && !filterRef.current.contains(e.target as Node)) {
        setFilterOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFilterOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [filterOpen]);

  const activeFilterCount =
    (tab !== 'plans' ? 1 : 0) +
    (planStatusFilter ? 1 : 0) +
    (planIndexFilter ? 1 : 0) +
    (tradeResultFilter ? 1 : 0);

  // Inspector drawers
  const [selectedPlanDetail, setSelectedPlanDetail] = useState<Phase5PlanDetailResponse | null>(null);
  const [selectedPosDetail, setSelectedPosDetail] = useState<Phase5PositionDetailResponse | null>(null);

  // Confirmed manual paper close modal (Section 14.3)
  const [closeModalPos, setCloseModalPos] = useState<Phase5PaperPosition | null>(null);
  const [closeMarkPrice, setCloseMarkPrice] = useState('');
  const [closeReason, setCloseReason] = useState('');
  const [closeActor, setCloseActor] = useState('PAPER_OPERATOR');

  // Global Pause Control Modal (Section 14.5)
  const [pauseModalOpen, setPauseModalOpen] = useState(false);
  const [targetMode, setTargetMode] = useState('PAUSE_NEW_ENTRIES');
  const [pauseReason, setPauseReason] = useState('');
  const [pauseActor, setPauseActor] = useState('PAPER_OPERATOR');

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const [pf, pl, pos, tr, prf] = await Promise.all([
        getPhase5Portfolio().catch(() => null),
        getPhase5Plans({
          status: planStatusFilter || undefined,
          index: planIndexFilter || undefined,
          limit: PLANS_PAGE_SIZE,
          offset: (plansPage - 1) * PLANS_PAGE_SIZE,
        }).catch(() => null),
        getPhase5PaperPositions('OPEN').catch(() => null),
        getPhase5PaperTrades(tradeResultFilter || undefined).catch(() => null),
        getPhase5PaperPerformance('sector').catch(() => null),
      ]);
      if (pf) setPortfolio(pf);
      if (pl) {
        setPlans(pl.items || []);
        setPlansTotal(pl.total ?? (pl.items || []).length);
      }
      if (pos) setPositions(pos.positions || []);
      if (tr) setTrades(tr.trades || []);
      if (prf) setPerf(prf);
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed to load Phase 5 Paper Trading data.' });
    } finally {
      setLoading(false);
    }
  }, [planStatusFilter, planIndexFilter, tradeResultFilter, plansPage]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll, refreshTick]);

  useEffect(() => {
    if (banner && onNotify) {
      onNotify({ type: banner.type, title: 'PAPER TRADING', message: banner.text });
      setBanner(null);
    }
  }, [banner, onNotify]);

  const openPlanInspector = async (planId: string) => {
    try {
      const det = await getPhase5PlanDetail(planId);
      setSelectedPlanDetail(det);
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed to load plan detail.' });
    }
  };

  const openPositionInspector = async (posId: string) => {
    try {
      const det = await getPhase5PositionDetail(posId);
      setSelectedPosDetail(det);
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed to load position detail.' });
    }
  };

  const handleCancelPlan = async (planId: string) => {
    const reason = window.prompt('Enter reason for cancelling this conditional paper plan:');
    if (!reason || reason.trim().length < 3) return;
    try {
      await cancelPhase5Plan(planId, reason.trim(), closeActor || 'PAPER_OPERATOR');
      setBanner({ type: 'success', text: `Cancelled conditional paper plan ${planId.slice(0, 10)}.` });
      setSelectedPlanDetail(null);
      await refreshAll();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Could not cancel plan.' });
    }
  };

  const handleConfirmManualPaperClose = async () => {
    if (!closeModalPos) return;
    const px = Number(closeMarkPrice);
    if (!Number.isFinite(px) || px <= 0) {
      setBanner({ type: 'error', text: 'Enter a valid positive simulated mark price.' });
      return;
    }
    if (closeReason.trim().length < 3) {
      setBanner({ type: 'error', text: 'Provide an explicit audit reason (minimum 3 characters).' });
      return;
    }
    try {
      await closePhase5PaperPosition(
        closeModalPos.position_id,
        px,
        closeReason.trim(),
        closeActor.trim() || 'PAPER_OPERATOR'
      );
      setBanner({
        type: 'success',
        text: `Closed PAPER position ${closeModalPos.symbol} @ ₹${px.toFixed(2)} (Simulated paper fill only — no live broker order).`,
      });
      setCloseModalPos(null);
      setCloseMarkPrice('');
      setCloseReason('');
      await refreshAll();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Manual paper close rejected.' });
    }
  };

  const handleSetMonitorMode = async () => {
    if (pauseReason.trim().length < 3) {
      setBanner({ type: 'error', text: 'Provide a clear audit reason before changing monitor mode.' });
      return;
    }
    try {
      await setPhase5MonitorMode(
        targetMode,
        pauseReason.trim(),
        pauseActor.trim() || 'PAPER_OPERATOR',
        targetMode === 'RUNNING'
      );
      setBanner({ type: 'success', text: `Global paper monitor mode switched to ${targetMode}.` });
      setPauseModalOpen(false);
      setPauseReason('');
      await refreshAll();
    } catch (err: any) {
      setBanner({ type: 'error', text: err?.message || 'Failed updating monitor mode.' });
    }
  };

  const mode = portfolio?.monitor_mode || 'RUNNING';
  const activeViewLabel =
    tab === 'plans'
      ? `Daily Conditional Trade Plans (${plansTotal})`
      : tab === 'positions'
      ? `Open Paper Positions (${positions.length})`
      : `Immutable Paper Trade Journal (${trades.length})`;
  const totalPlanPages = Math.max(1, Math.ceil(plansTotal / PLANS_PAGE_SIZE));

  return (
    <div className="space-y-4">
      {/* PORTFOLIO RISK & GUARDRAILS BAR (Section 14.4) */}
      <div className="grid grid-cols-2 md:grid-cols-6 gap-2.5 font-mono">
        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">Paper Equity</div>
          <div className="text-base font-bold text-white mt-0.5">{fmtInr(portfolio?.equity_inr)}</div>
          <div className="text-[10px] text-slate-400">Ref: {fmtInr(portfolio?.reference_capital_inr, 0)}</div>
        </div>

        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">Cash Reserve (≥25%)</div>
          <div
            className={`text-base font-bold mt-0.5 ${
              (portfolio?.cash_reserve_pct ?? 100) < 25 ? 'text-rose-400' : 'text-emerald-400'
            }`}
          >
            {fmtNum(portfolio?.cash_reserve_pct)}%
          </div>
          <div className="text-[10px] text-slate-400">Cash: {fmtInr(portfolio?.cash_inr, 0)}</div>
        </div>

        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">Deployed (≤75%)</div>
          <div className="text-base font-bold text-sky-300 mt-0.5">{fmtNum(portfolio?.deployed_pct)}%</div>
          <div className="text-[10px] text-slate-400">{fmtInr(portfolio?.deployed_capital_inr, 0)}</div>
        </div>

        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">Open Risk (≤1.00%)</div>
          <div
            className={`text-base font-bold mt-0.5 ${
              portfolio?.risk_limit_breached ? 'text-rose-400' : 'text-emerald-400'
            }`}
          >
            {fmtNum(portfolio?.open_risk_pct)}%
          </div>
          <div className="text-[10px] text-slate-400">{fmtInr(portfolio?.total_risk_inr)}</div>
        </div>

        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">Concurrent Slots</div>
          <div className="text-base font-bold text-white mt-0.5">
            {portfolio?.open_position_count ?? 0} / {portfolio?.max_concurrent_positions ?? 3}
          </div>
          <div className="text-[10px] text-slate-400">
            Reserved: {portfolio?.active_reservation_count ?? 0} · Fresh: {portfolio?.data_freshness || '—'}
          </div>
        </div>

        <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800">
          <div className="text-[10px] text-slate-400 uppercase">Realized Net P&amp;L</div>
          <div
            className={`text-base font-bold mt-0.5 ${
              (portfolio?.realized_net_pnl_inr ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {fmtInr(portfolio?.realized_net_pnl_inr)}
          </div>
          <div className="text-[10px] text-slate-400">
            Unrealized: {fmtInr(portfolio?.unrealized_net_pnl_inr)}
          </div>
        </div>
      </div>

      {/* Unified Filter Bar + Monitor Controls + Shared Utility Controls */}
      <div className="nse-panel px-4 py-2.5 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-xs font-semibold text-white">{activeViewLabel}</span>

          <div className="relative" ref={filterRef}>
            <button
              type="button"
              onClick={() => setFilterOpen((v) => !v)}
              aria-expanded={filterOpen}
              className={`nse-primary-btn ${filterOpen ? 'border-sky-400' : ''}`}
              style={{ height: 30, padding: '0 12px' }}
            >
              <Filter size={12} aria-hidden="true" focusable="false" />
              <span>Filter</span>
              {activeFilterCount > 0 && (
                <span className="ml-0.5 px-1.5 py-0.5 rounded-full bg-black/75 text-[10px] font-mono text-sky-200">
                  {activeFilterCount}
                </span>
              )}
            </button>

            {filterOpen && (
              <div className="nse-filter-popover space-y-3" role="dialog" aria-label="Paper Trading Filters">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-white">View &amp; Filter</span>
                  <button
                    type="button"
                    onClick={() => {
                      setTab('plans');
                      setPlanStatusFilter('');
                      setPlanIndexFilter('');
                      setTradeResultFilter('');
                      setPlansPage(1);
                    }}
                    className="bg-transparent text-[11px] text-slate-400 hover:text-sky-300 px-1 py-0.5"
                  >
                    Reset
                  </button>
                </div>

                <div className="grid grid-cols-1 gap-2.5 text-xs">
                  <div>
                    <label className="text-[11px] text-slate-400 block mb-1">Section</label>
                    <select
                      value={tab}
                      onChange={(e) => setTab(e.target.value as InnerTab)}
                      className="w-full text-xs"
                    >
                      <option value="plans">Daily Conditional Trade Plans ({plansTotal})</option>
                      <option value="positions">Open Paper Positions ({positions.length})</option>
                      <option value="journal">Immutable Paper Trade Journal ({trades.length})</option>
                    </select>
                  </div>

                  {tab === 'plans' && (
                    <>
                      <div>
                        <label className="text-[11px] text-slate-400 block mb-1">Plan Status</label>
                        <select
                          value={planStatusFilter}
                          onChange={(e) => {
                            setPlanStatusFilter(e.target.value);
                            setPlansPage(1);
                          }}
                          className="w-full text-xs"
                        >
                          <option value="">All Plan Statuses</option>
                          <option value="WAITING_FOR_SESSION">TRADE_PLAN_READY (WAITING_FOR_SESSION)</option>
                          <option value="PROVISIONAL_PENDING_RESEARCH">PROVISIONAL_PENDING_RESEARCH</option>
                          <option value="REJECTED_UPSTREAM">REJECTED_UPSTREAM</option>
                          <option value="BLOCKED_UPSTREAM">BLOCKED_UPSTREAM</option>
                          <option value="NO_TRADE_DATA">DATA_INCOMPLETE (NO_TRADE_DATA)</option>
                          <option value="EXPIRED_NO_TRIGGER">ENTRY_NOT_TRIGGERED</option>
                          <option value="WAITING_FOR_OPENING_RANGE">WAITING_FOR_OPENING_RANGE</option>
                          <option value="WAITING_FOR_TRIGGER">WAITING_FOR_TRIGGER</option>
                          <option value="TRIGGER_CONFIRMED">TRIGGER_CONFIRMED</option>
                          <option value="NO_TRADE_REWARD_RISK">NO_TRADE_REWARD_RISK</option>
                          <option value="NO_TRADE_PORTFOLIO_CAP">NO_TRADE_PORTFOLIO_CAP</option>
                          <option value="NO_TRADE_MANUAL_PAUSE">NO_TRADE_MANUAL_PAUSE</option>
                          <option value="CANCELLED_UPSTREAM_CHANGE">CANCELLED_UPSTREAM_CHANGE</option>
                        </select>
                      </div>
                      <div>
                        <label className="text-[11px] text-slate-400 block mb-1">Index</label>
                        <select
                          value={planIndexFilter}
                          onChange={(e) => {
                            setPlanIndexFilter(e.target.value);
                            setPlansPage(1);
                          }}
                          className="w-full text-xs"
                        >
                          <option value="">All 10 Indices</option>
                          {TEN_INDICES.map((idx) => (
                            <option key={idx} value={idx}>{idx.replace(/_/g, ' ')}</option>
                          ))}
                        </select>
                      </div>
                    </>
                  )}

                  {tab === 'journal' && (
                    <div>
                      <label className="text-[11px] text-slate-400 block mb-1">Closed Trade Outcome</label>
                      <select
                        value={tradeResultFilter}
                        onChange={(e) => setTradeResultFilter(e.target.value as '' | 'WIN' | 'LOSS')}
                        className="w-full text-xs"
                      >
                        <option value="">All Closed Trades</option>
                        <option value="WIN">Net Winners Only</option>
                        <option value="LOSS">Net Losers Only</option>
                      </select>
                    </div>
                  )}
                </div>

                <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800">
                  <button
                    type="button"
                    onClick={() => setFilterOpen(false)}
                    className="nse-primary-btn"
                    style={{ height: 29, padding: '0 12px' }}
                  >
                    Apply
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`nse-pill font-mono ${
              mode === 'RUNNING'
                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                : 'bg-rose-500/15 text-rose-300 border-rose-500/35'
            }`}
          >
            Monitor: {mode}
          </span>
          <button
            type="button"
            onClick={() => {
              setTargetMode(mode === 'RUNNING' ? 'PAUSE_NEW_ENTRIES' : 'RUNNING');
              setPauseModalOpen(true);
            }}
            className="nse-ghost-btn"
          >
            {mode === 'RUNNING' ? <PauseCircle size={13} className="text-amber-400" /> : <PlayCircle size={13} className="text-emerald-400" />}
            <span>Mode Control</span>
          </button>
          {headerControls}
        </div>
      </div>

      {/* ================================================================= */}
      {/* TAB 1: DAILY CONDITIONAL TRADE PLANS (NEUTRAL LANGUAGE ONLY)      */}
      {/* ================================================================= */}
      {tab === 'plans' && (
        <div className="space-y-3">
          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="bg-[#080d17] text-slate-400 border-b border-slate-800 text-left text-[11px]">
                    <th className="py-2 px-3">Stock &amp; Session</th>
                    <th className="py-2 px-2">Neutral Status</th>
                    <th className="py-2 px-2 text-right">Score</th>
                    <th className="py-2 px-2 text-right">Breakout</th>
                    <th className="py-2 px-2 text-right">Trigger / Stop</th>
                    <th className="py-2 px-2 text-right">T1 / T2</th>
                    <th className="py-2 px-2 text-right">Net R</th>
                    <th className="py-2 px-2 text-right">Paper Qty / Risk</th>
                    <th className="py-2 px-2">Primary Reason / Explanation</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {plans.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="py-8 text-center text-slate-500 font-sans">
                        No conditional trade plans persisted yet. Generate plans from Phase 3/4 outputs via CLI (`plans --session YYYY-MM-DD`) or `/api/trading/plans/generate`.
                      </td>
                    </tr>
                  ) : (
                    plans.map((p) => (
                      <tr
                        key={p.plan_id}
                        onClick={() => openPlanInspector(p.plan_id)}
                        className="hover:bg-slate-800/40 cursor-pointer"
                      >
                        <td className="py-2 px-3">
                          <div className="font-bold text-white">{p.symbol}</div>
                          <div className="text-[10px] text-slate-400">
                            {p.session_date} · {p.sector_group}
                          </div>
                        </td>
                        <td className="py-2 px-2">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border ${planBadgeClass(p.plan_status)}`}>
                            {planNeutralLabel(p.plan_status)}
                          </span>
                        </td>
                        <td className="py-2 px-2 text-right">
                          <div className="text-slate-200">{fmtNum(p.phase3_score)}</div>
                          <div className="text-[9px] text-slate-400">{p.phase4_clearance}</div>
                        </td>
                        <td className="py-2 px-2 text-right text-slate-300">
                          {p.breakout_level != null ? `₹${fmtNum(p.breakout_level)}` : '—'}
                        </td>
                        <td className="py-2 px-2 text-right">
                          <div className="text-sky-300">
                            Trg: {p.entry_trigger_price != null ? `₹${fmtNum(p.entry_trigger_price)}` : '—'}
                          </div>
                          <div className="text-rose-300 text-[10px]">
                            SL: {p.planned_stop_price != null ? `₹${fmtNum(p.planned_stop_price)}` : '—'}{' '}
                            {p.stop_distance_pct != null ? `(${p.stop_distance_pct.toFixed(2)}%)` : ''}
                          </div>
                        </td>
                        <td className="py-2 px-2 text-right">
                          <div className="text-emerald-300">
                            T1: {p.planned_target_1 != null ? `₹${fmtNum(p.planned_target_1)}` : '—'}
                          </div>
                          <div className="text-slate-400 text-[10px]">
                            T2: {p.planned_target_2 != null ? `₹${fmtNum(p.planned_target_2)}` : '—'}
                          </div>
                        </td>
                        <td className="py-2 px-2 text-right font-bold text-slate-200">
                          {p.realistic_net_r != null ? `${p.realistic_net_r.toFixed(2)}R` : '—'}
                        </td>
                        <td className="py-2 px-2 text-right">
                          <div>{p.planned_qty != null ? `${p.planned_qty} sh` : '—'}</div>
                          <div className="text-[10px] text-slate-400">{fmtInr(p.planned_risk_inr)}</div>
                        </td>
                        <td className="py-2 px-2">
                          <div className="text-[10px] text-amber-300">{p.primary_reason_code || 'ELIGIBLE_CONDITIONAL'}</div>
                          <div className="text-[10px] text-slate-400 font-sans truncate max-w-[220px]">
                            {p.explanation || 'Click to inspect gates & ORB/trigger telemetry'}
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            {plansTotal > 0 && (
              <div className="px-3.5 py-2.5 border-t border-slate-800 bg-[#080d17] flex items-center justify-between text-xs text-slate-400">
                <span className="font-mono">
                  Page {plansPage} of {totalPlanPages} · {plansTotal} conditional plans
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={plansPage <= 1}
                    onClick={() => setPlansPage((p) => Math.max(1, p - 1))}
                    className="nse-ghost-btn"
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    disabled={plansPage >= totalPlanPages}
                    onClick={() => setPlansPage((p) => Math.min(totalPlanPages, p + 1))}
                    className="nse-ghost-btn"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 2: OPEN PAPER POSITIONS MONITOR                               */}
      {/* ================================================================= */}
      {tab === 'positions' && (
        <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono">
              <thead>
                <tr className="bg-[#080d17] text-slate-400 border-b border-slate-800 text-left text-[11px]">
                  <th className="py-2 px-3">Paper Position</th>
                  <th className="py-2 px-2">Status &amp; Market Lock</th>
                  <th className="py-2 px-2 text-right">Open / Orig Qty</th>
                  <th className="py-2 px-2 text-right">Entry Fill</th>
                  <th className="py-2 px-2 text-right">Active Stop / T1 / T2</th>
                  <th className="py-2 px-2 text-right">Mark &amp; Freshness</th>
                  <th className="py-2 px-2 text-right">Hold Clock</th>
                  <th className="py-2 px-2 text-right">Net Unreal / Real P&amp;L</th>
                  <th className="py-2 px-2 text-right">Paper Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {positions.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="py-8 text-center text-slate-500 font-sans">
                      No open simulated paper positions.
                    </td>
                  </tr>
                ) : (
                  positions.map((pos) => (
                    <tr key={pos.position_id} className="hover:bg-slate-800/30">
                      <td
                        onClick={() => openPositionInspector(pos.position_id)}
                        className="py-2 px-3 cursor-pointer"
                      >
                        <div className="font-bold text-white hover:text-sky-300">{pos.symbol}</div>
                        <div className="text-[10px] text-slate-400">
                          {pos.sector_group} · Entry {pos.entry_session}
                        </div>
                      </td>
                      <td className="py-2 px-2 space-y-1">
                        <div className="text-[10px] px-1.5 py-0.5 rounded bg-sky-500/20 text-sky-300 border border-sky-500/40 inline-block">
                          {pos.status}
                        </div>
                        {pos.exitability_status === 'EXIT_BLOCKED_MARKET' && (
                          <div className="text-[9px] px-1.5 py-0.5 rounded bg-rose-600/25 text-rose-300 border border-rose-500/50">
                            EXIT_BLOCKED_MARKET (LOWER CIRCUIT)
                          </div>
                        )}
                      </td>
                      <td className="py-2 px-2 text-right">
                        {pos.open_qty} / {pos.original_qty}
                      </td>
                      <td className="py-2 px-2 text-right">₹{pos.avg_fill_price.toFixed(2)}</td>
                      <td className="py-2 px-2 text-right">
                        <div className="text-rose-300">SL: ₹{pos.active_stop.toFixed(2)}</div>
                        <div className="text-emerald-300 text-[10px]">
                          T1: ₹{pos.target_1.toFixed(2)} {pos.target_1_hit ? '(HIT)' : ''}
                          {pos.target_2 != null ? ` · T2: ₹${pos.target_2.toFixed(2)}` : ''}
                        </div>
                      </td>
                      <td className="py-2 px-2 text-right">
                        <div>{pos.last_mark_price != null ? `₹${pos.last_mark_price.toFixed(2)}` : '—'}</div>
                        <span
                          className={`text-[9px] px-1 rounded ${
                            pos.mark_freshness_status === 'STALE'
                              ? 'bg-rose-500/20 text-rose-300'
                              : 'bg-emerald-500/15 text-emerald-300'
                          }`}
                        >
                          {pos.mark_freshness_status}
                        </span>
                      </td>
                      <td className="py-2 px-2 text-right">
                        <div className="flex items-center justify-end gap-1">
                          <Clock size={11} className="text-slate-400" /> {pos.holding_session_count} / 5
                        </div>
                        <div className="text-[9px] text-slate-400">Max: {pos.max_exit_session}</div>
                      </td>
                      <td className="py-2 px-2 text-right">
                        <div
                          className={
                            (pos.unrealized_net_pnl_inr ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                          }
                        >
                          U: {fmtInr(pos.unrealized_net_pnl_inr)}
                        </div>
                        <div className="text-[10px] text-slate-400">R: {fmtInr(pos.realized_net_pnl_inr)}</div>
                      </td>
                      <td className="py-2 px-2 text-right">
                        <button
                          onClick={() => {
                            setCloseModalPos(pos);
                            setCloseMarkPrice(String(pos.last_mark_price ?? pos.avg_fill_price));
                            setCloseReason('');
                          }}
                          className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-amber-300 border border-amber-500/40 text-[10px] font-semibold"
                        >
                          Close paper position
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 3: IMMUTABLE CLOSED PAPER TRADE JOURNAL & PERFORMANCE         */}
      {/* ================================================================= */}
      {tab === 'journal' && (
        <div className="space-y-3">
          {perf && (
            <div className="p-3.5 rounded-xl bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="grid grid-cols-2 md:grid-cols-6 gap-2.5 font-mono text-xs">
                <div>
                  <div className="text-[10px] text-slate-400">CLOSED PAPER TRADES</div>
                  <div className="text-sm font-bold text-white">
                    {perf.closed_trades} ({perf.net_winners}W / {perf.net_losers}L)
                  </div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-400">NET WIN RATE</div>
                  <div className="text-sm font-bold text-sky-300">{perf.net_win_rate_pct.toFixed(1)}%</div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-400">GROSS P&amp;L</div>
                  <div className="text-sm font-bold text-slate-200">{fmtInr(perf.total_gross_pnl_inr)}</div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-400">COSTS + SLIPPAGE</div>
                  <div className="text-sm font-bold text-amber-300">
                    {fmtInr(perf.total_costs_inr + perf.total_slippage_inr)}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-400">NET PAPER P&amp;L</div>
                  <div
                    className={`text-sm font-bold ${
                      perf.total_net_pnl_inr >= 0 ? 'text-emerald-400' : 'text-rose-400'
                    }`}
                  >
                    {fmtInr(perf.total_net_pnl_inr)}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-400">AVG HOLD / NET PF</div>
                  <div className="text-sm font-bold text-slate-200">
                    {perf.avg_holding_sessions}d · PF {perf.profit_factor_net ?? '—'}
                  </div>
                </div>
              </div>
              <div className="text-[11px] font-mono text-amber-300/90 flex items-center gap-1.5">
                <AlertTriangle size={12} /> {perf.sample_size_note}
              </div>
            </div>
          )}

          <div className="rounded-xl bg-[#0b111e] border border-slate-800 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead>
                  <tr className="bg-[#080d17] text-slate-400 border-b border-slate-800 text-left text-[11px]">
                    <th className="py-2 px-3">Symbol &amp; Entry</th>
                    <th className="py-2 px-2">Exit Status</th>
                    <th className="py-2 px-2 text-right">Qty</th>
                    <th className="py-2 px-2 text-right">Avg Entry</th>
                    <th className="py-2 px-2 text-right">Hold Days</th>
                    <th className="py-2 px-2 text-right">Gross P&amp;L</th>
                    <th className="py-2 px-2 text-right">Costs &amp; Slip</th>
                    <th className="py-2 px-2 text-right">Net P&amp;L</th>
                    <th className="py-2 px-2">Cost Ver</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {trades.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="py-8 text-center text-slate-500 font-sans">
                        No closed paper trades recorded yet.
                      </td>
                    </tr>
                  ) : (
                    trades.map((tr) => (
                      <tr
                        key={tr.position_id}
                        onClick={() => openPositionInspector(tr.position_id)}
                        className="hover:bg-slate-800/40 cursor-pointer"
                      >
                        <td className="py-2 px-3">
                          <div className="font-bold text-white">{tr.symbol}</div>
                          <div className="text-[10px] text-slate-400">{tr.entry_session}</div>
                        </td>
                        <td className="py-2 px-2 text-[10px] text-slate-300">{tr.status}</td>
                        <td className="py-2 px-2 text-right">{tr.original_qty}</td>
                        <td className="py-2 px-2 text-right">₹{tr.avg_fill_price.toFixed(2)}</td>
                        <td className="py-2 px-2 text-right">{tr.holding_session_count}</td>
                        <td className="py-2 px-2 text-right text-slate-300">{fmtInr(tr.realized_gross_pnl_inr)}</td>
                        <td className="py-2 px-2 text-right text-amber-300">
                          {fmtInr(tr.realized_costs_inr + tr.realized_slippage_inr)}
                        </td>
                        <td
                          className={`py-2 px-2 text-right font-bold ${
                            tr.realized_net_pnl_inr > 0 ? 'text-emerald-400' : 'text-rose-400'
                          }`}
                        >
                          {fmtInr(tr.realized_net_pnl_inr)}
                        </td>
                        <td className="py-2 px-2 text-[10px] text-slate-400">{tr.cost_schedule_version}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            {plansTotal > 0 && (
              <div className="px-3.5 py-2.5 border-t border-slate-800 bg-[#080d17] flex items-center justify-between text-xs text-slate-400">
                <span className="font-mono">
                  Page {plansPage} of {totalPlanPages} · {plansTotal} conditional plans
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={plansPage <= 1}
                    onClick={() => setPlansPage((p) => Math.max(1, p - 1))}
                    className="nse-ghost-btn"
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    disabled={plansPage >= totalPlanPages}
                    onClick={() => setPlansPage((p) => Math.min(totalPlanPages, p + 1))}
                    className="nse-ghost-btn"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* PLAN INSPECTOR DRAWER                                             */}
      {/* ================================================================= */}
      {selectedPlanDetail && (
        <div className="fixed inset-0 z-50 bg-black/75 flex justify-end">
          <div className="w-full max-w-3xl bg-[#070b12] border-l border-slate-700 h-full overflow-y-auto p-5 space-y-4">
            <div className="flex items-start justify-between border-b border-slate-800 pb-3">
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="text-base font-bold text-white font-mono">{selectedPlanDetail.plan.symbol}</h3>
                  <span className={`text-[10px] font-mono px-2 py-0.5 rounded border ${planBadgeClass(selectedPlanDetail.plan.plan_status)}`}>
                    {planNeutralLabel(selectedPlanDetail.plan.plan_status)}
                  </span>
                </div>
                <div className="text-xs text-slate-400 mt-0.5 font-mono">
                  Plan ID: {selectedPlanDetail.plan.plan_id} · Stop Driver: {selectedPlanDetail.plan.stop_driver || 'Pending ORB'}
                </div>
              </div>
              <div className="flex items-center gap-2">
                {!selectedPlanDetail.plan.plan_status.startsWith('NO_TRADE') &&
                  !selectedPlanDetail.plan.plan_status.startsWith('CANCELLED') &&
                  selectedPlanDetail.plan.plan_status !== 'OPEN_PAPER_POSITION' && (
                    <button
                      onClick={() => handleCancelPlan(selectedPlanDetail.plan.plan_id)}
                      className="px-2.5 py-1 rounded bg-rose-500/20 hover:bg-rose-500/30 text-rose-300 border border-rose-500/40 text-xs font-mono flex items-center gap-1"
                    >
                      <Ban size={12} /> Cancel Paper Plan
                    </button>
                  )}
                <button
                  onClick={() => setSelectedPlanDetail(null)}
                  className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
                >
                  <X size={16} />
                </button>
              </div>
            </div>

            {selectedPlanDetail.opening_range && (
              <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 font-mono text-xs">
                <div className="font-bold text-sky-300 mb-1">Opening Range (09:15–09:30 IST)</div>
                <div>
                  ORH: ₹{fmtNum(selectedPlanDetail.opening_range.orh)} · ORL: ₹{fmtNum(selectedPlanDetail.opening_range.orl)} ·
                  Vol: {selectedPlanDetail.opening_range.total_volume.toLocaleString('en-IN')} · Source:{' '}
                  {selectedPlanDetail.opening_range.source_type} ({selectedPlanDetail.opening_range.completeness_status})
                </div>
              </div>
            )}

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="text-xs font-bold text-slate-200 uppercase">Deterministic Gate Evaluations</div>
              {selectedPlanDetail.gates.length === 0 ? (
                <div className="text-xs text-slate-500">No gate rows recorded.</div>
              ) : (
                <div className="space-y-1.5 font-mono text-[11px]">
                  {selectedPlanDetail.gates.map((g, i) => (
                    <div key={i} className="p-2 rounded bg-[#070b12] border border-slate-800 flex items-center justify-between gap-2">
                      <div>
                        <span className="font-bold text-slate-200">{g.gate_code}</span>{' '}
                        <span className="text-slate-400">{g.reason_code || ''}</span>
                        {g.explanation && <div className="text-[10px] text-slate-400 font-sans">{g.explanation}</div>}
                      </div>
                      <span
                        className={`px-1.5 py-0.5 rounded border text-[10px] ${
                          g.status === 'PASS'
                            ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                            : 'bg-rose-500/20 text-rose-300 border-rose-500/40'
                        }`}
                      >
                        {g.status}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {selectedPlanDetail.trigger_evaluations.length > 0 && (
              <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                <div className="text-xs font-bold text-slate-200 uppercase">Intraday Trigger Evaluations (VWAP &amp; STOD_RVOL)</div>
                {selectedPlanDetail.trigger_evaluations.map((t, i) => (
                  <div key={i} className="p-2 rounded bg-[#070b12] border border-slate-800 font-mono text-[11px] space-y-0.5">
                    <div>
                      {t.observation_timestamp} · Outcome: <strong className="text-sky-300">{t.trigger_outcome}</strong>
                    </div>
                    <div className="text-slate-400">
                      Close ₹{fmtNum(t.trigger_bar_close)} vs Trg ₹{fmtNum(t.entry_trigger)} · VWAP ₹{fmtNum(t.session_vwap)} (
                      {t.vwap_provenance}) · STOD_RVOL {fmtNum(t.stod_rvol)}x (n={t.stod_sample_count ?? '—'})
                    </div>
                    {t.reason_codes.length > 0 && (
                      <div className="text-amber-300 text-[10px]">{t.reason_codes.join(', ')}</div>
                    )}
                  </div>
                ))}
              </div>
            )}

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-1.5">
              <div className="text-xs font-bold text-slate-200 uppercase">Immutable State Transition Audit Log</div>
              {selectedPlanDetail.state_events.map((e, i) => (
                <div key={i} className="font-mono text-[10px] text-slate-400">
                  {e.created_at} · {e.prior_state || 'INIT'} → <strong className="text-slate-200">{e.new_state}</strong> (
                  {e.reason_code}) by {e.actor}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* POSITION DETAIL DRAWER (FILLS, ITEMIZED CHARGES & EXITS)          */}
      {/* ================================================================= */}
      {selectedPosDetail && (
        <div className="fixed inset-0 z-50 bg-black/75 flex justify-end">
          <div className="w-full max-w-3xl bg-[#070b12] border-l border-slate-700 h-full overflow-y-auto p-5 space-y-4">
            <div className="flex items-start justify-between border-b border-slate-800 pb-3">
              <div>
                <h3 className="text-base font-bold text-white font-mono">
                  PAPER POSITION: {selectedPosDetail.position.symbol} ({selectedPosDetail.position.status})
                </h3>
                <div className="text-xs font-mono text-slate-400">
                  Cost Schedule: {selectedPosDetail.position.cost_schedule_version} · Hold:{' '}
                  {selectedPosDetail.position.holding_session_count}/5 sessions (Max {selectedPosDetail.position.max_exit_session})
                </div>
              </div>
              <button
                onClick={() => setSelectedPosDetail(null)}
                className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
              >
                <X size={16} />
              </button>
            </div>

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="text-xs font-bold text-slate-200 uppercase">Append-Only Paper Fills &amp; Statutory Cost Breakdown</div>
              {selectedPosDetail.fills.map((fl) => (
                <div key={fl.fill_id} className="p-2.5 rounded bg-[#070b12] border border-slate-800 font-mono text-[11px] space-y-1">
                  <div className="flex justify-between">
                    <span className="font-bold text-sky-300">
                      {fl.side} {fl.quantity} sh @ ₹{fl.fill_price.toFixed(2)} (Ref ₹{fl.reference_price.toFixed(2)})
                    </span>
                    <span className="text-amber-300">{fl.fill_quality_label}</span>
                  </div>
                  <div className="text-[10px] text-slate-400">
                    Method: {fl.fill_method} · Slippage/sh: ₹{fl.slippage_per_share.toFixed(4)} · Total Charges:{' '}
                    {fmtInr(fl.total_charges_inr)} (Brok {fmtInr(fl.brokerage_inr)}, STT {fmtInr(fl.stt_inr)}, Exch{' '}
                    {fmtInr(fl.exchange_txn_inr)}, SEBI {fmtInr(fl.sebi_fee_inr)}, GST {fmtInr(fl.gst_inr)}, Stamp{' '}
                    {fmtInr(fl.stamp_duty_inr)}, DP {fmtInr(fl.dp_other_inr)})
                  </div>
                  <div className="text-[10px] text-amber-300/80">
                    Schedule: {fl.cost_schedule_version} ({fl.cost_verification_status})
                  </div>
                </div>
              ))}
            </div>

            <div className="p-3 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
              <div className="text-xs font-bold text-slate-200 uppercase">Simulated Paper Exits</div>
              {selectedPosDetail.exits.length === 0 ? (
                <div className="text-xs text-slate-500">No exits recorded yet.</div>
              ) : (
                selectedPosDetail.exits.map((ex) => (
                  <div key={ex.exit_id} className="p-2.5 rounded bg-[#070b12] border border-slate-800 font-mono text-[11px] space-y-1">
                    <div className="flex justify-between">
                      <span className="font-bold text-slate-200">
                        {ex.exit_reason} ({ex.is_partial ? 'PARTIAL' : 'FULL'} · {ex.quantity} sh @ ₹{ex.exit_fill_price.toFixed(2)})
                      </span>
                      <span className={ex.net_pnl_inr >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                        Net {fmtInr(ex.net_pnl_inr)} ({ex.realized_r_net.toFixed(2)}R)
                      </span>
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Gross {fmtInr(ex.gross_pnl_inr)} · Costs {fmtInr(ex.total_costs_inr)} · Slip {fmtInr(ex.total_slippage_inr)} ·
                      Stop-First Ambiguity: {String(ex.ohlc_ambiguity_stop_first)} · Gap-Through-Stop: {String(ex.gap_through_stop)}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* CONFIRMED MANUAL PAPER CLOSE MODAL (Section 14.3)                 */}
      {/* ================================================================= */}
      {closeModalPos && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div className="w-full max-w-md rounded-xl bg-[#0b111e] border border-amber-500/50 p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-amber-300 flex items-center gap-1.5">
                <ShieldAlert size={16} /> Close Paper Position — {closeModalPos.symbol}
              </h3>
              <button onClick={() => setCloseModalPos(null)} className="text-slate-400 hover:text-white">
                <X size={16} />
              </button>
            </div>
            <p className="text-xs text-slate-300">
              This closes <strong>{closeModalPos.open_qty} simulated paper shares</strong> in the local paper ledger ONLY.
              Zero live broker orders are sent.
            </p>
            <div className="space-y-2 text-xs font-mono">
              <label className="block">
                <span className="text-slate-400">Simulated Mark Price (₹)</span>
                <input
                  type="number"
                  step="0.05"
                  value={closeMarkPrice}
                  onChange={(e) => setCloseMarkPrice(e.target.value)}
                  className="mt-1 w-full px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white"
                />
              </label>
              <label className="block">
                <span className="text-slate-400">Operator Actor ID</span>
                <input
                  value={closeActor}
                  onChange={(e) => setCloseActor(e.target.value)}
                  className="mt-1 w-full px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white"
                />
              </label>
              <label className="block">
                <span className="text-slate-400">Mandatory Audit Reason</span>
                <input
                  value={closeReason}
                  onChange={(e) => setCloseReason(e.target.value)}
                  placeholder="e.g., Operator paper close review"
                  className="mt-1 w-full px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white"
                />
              </label>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setCloseModalPos(null)}
                className="px-3 py-1.5 rounded bg-slate-800 text-slate-300 text-xs"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirmManualPaperClose}
                className="px-3 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-white font-bold text-xs"
              >
                Confirm Close Paper Position
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* GLOBAL PAUSE / MONITOR MODE CONTROL MODAL (Section 14.5)          */}
      {/* ================================================================= */}
      {pauseModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div className="w-full max-w-md rounded-xl bg-[#0b111e] border border-slate-700 p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-white">Global Paper Monitor Pause / Mode Control</h3>
              <button onClick={() => setPauseModalOpen(false)} className="text-slate-400 hover:text-white">
                <X size={16} />
              </button>
            </div>
            <div className="space-y-2 text-xs font-mono">
              <label className="block">
                <span className="text-slate-400">Target Mode</span>
                <select
                  value={targetMode}
                  onChange={(e) => setTargetMode(e.target.value)}
                  className="mt-1 w-full px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white"
                >
                  <option value="RUNNING">RUNNING (Active Paper Monitoring)</option>
                  <option value="PAUSE_NEW_ENTRIES">PAUSE_NEW_ENTRIES (Exits Still Monitored)</option>
                  <option value="PAUSE_ALL_SIMULATION">PAUSE_ALL_SIMULATION (Full Halt)</option>
                  <option value="DATA_DEGRADED">DATA_DEGRADED (Stale Feed Halt)</option>
                </select>
              </label>
              <label className="block">
                <span className="text-slate-400">Operator Actor ID</span>
                <input
                  value={pauseActor}
                  onChange={(e) => setPauseActor(e.target.value)}
                  className="mt-1 w-full px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white"
                />
              </label>
              <label className="block">
                <span className="text-slate-400">Mandatory Audit Reason</span>
                <input
                  value={pauseReason}
                  onChange={(e) => setPauseReason(e.target.value)}
                  placeholder="e.g., Pausing new paper entries pending feed review"
                  className="mt-1 w-full px-2.5 py-1.5 rounded bg-[#070b12] border border-slate-700 text-white"
                />
              </label>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setPauseModalOpen(false)}
                className="px-3 py-1.5 rounded bg-slate-800 text-slate-300 text-xs"
              >
                Cancel
              </button>
              <button
                onClick={handleSetMonitorMode}
                className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-bold text-xs"
              >
                Apply Mode Change
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
