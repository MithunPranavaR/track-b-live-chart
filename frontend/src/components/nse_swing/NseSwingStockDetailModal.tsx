import React, { useState } from 'react';
import {
  BarChart2,
  BookmarkPlus,
  Briefcase,
  CheckCircle2,
  Clock,
  FileText,
  Layers,
  ShieldAlert,
  TrendingUp,
  X,
} from 'lucide-react';
import { addWorkspaceWatchlist, createWorkspaceHolding } from '../../lib/nse-swing-api';
import type {
  FiveSessionActivityRow,
  NseSwingStockDetailResponse,
  TwelveMethodEntry,
} from '../../types/nse-swing';

interface Props {
  detail: NseSwingStockDetailResponse;
  onClose: () => void;
  onEnterPaper?: (planId: string) => void;
  onWorkspaceMutated?: () => void;
}

type ModalTab = 'overview' | 'methods' | 'patterns' | 'levels' | 'news' | 'rules';

const fmtInr = (v: number | null | undefined) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export const NseSwingStockDetailModal: React.FC<Props> = ({ detail, onClose, onEnterPaper, onWorkspaceMutated }) => {
  const [activeTab, setActiveTab] = useState<ModalTab>('overview');
  const [methodsExpanded, setMethodsExpanded] = useState(true);
  const [actionMsg, setActionMsg] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [showPortfolioForm, setShowPortfolioForm] = useState(false);

  const rep = detail.insight_report || {};
  const hdr = rep.header_and_decision || {};
  const mkt = rep.market_and_sector_context || {};
  const lineage = rep.data_lineage_and_versions || {};
  const minHist = hdr.min_history_checks || {};
  const pm = rep.price_and_momentum || {};
  const bk = rep.setup_and_breakout || {};
  const sr = rep.support_resistance_context || {};
  const srV2 = rep.support_resistance_context_v2 || {};
  const news = rep.news_and_corporate_catalysts || {};
  const newsV2 = rep.news_and_corporate_intelligence || {};
  const fno = rep.fno_and_institutional_context || {};
  const surv = rep.surveillance_status || {};
  const fiveSess = rep.five_session_activity || {};
  const pat = rep.pattern_recognition || {};
  const mtf = rep.multi_timeframe_analysis || {};
  const twelve = rep.twelve_method_matrix || {};
  const suitability = rep.five_session_suitability_summary || {};
  const identityV2 = rep.identity_and_coverage || {};
  const plan = detail.trade_plan;

  const candles = detail.daily_candles || [];
  const lastClose = candles.length > 0 ? candles[candles.length - 1].close : (pm.last_close ?? 0);

  // Portfolio Quick-Record form defaults
  const [pHoldingType, setPHoldingType] = useState<'MANUALLY_RECORDED_EXTERNAL_HOLDING' | 'PAPER_POSITION'>('MANUALLY_RECORDED_EXTERNAL_HOLDING');
  const [pEntryPrice, setPEntryPrice] = useState<string>(String(plan?.planned_entry ?? lastClose ?? ''));
  const [pQty, setPQty] = useState<string>(String(plan?.planned_qty ?? 10));
  const [pStop, setPStop] = useState<string>(String(plan?.stop_price ?? (lastClose ? (lastClose * 0.985).toFixed(2) : '')));
  const [pT1, setPT1] = useState<string>(String(plan?.target_1 ?? (lastClose ? (lastClose * 1.03).toFixed(2) : '')));
  const [pT2, setPT2] = useState<string>(String(plan?.target_2 ?? (lastClose ? (lastClose * 1.045).toFixed(2) : '')));
  const [pNotes, setPNotes] = useState<string>('');
  const [submitting, setSubmitting] = useState(false);

  const handleAddWatchlist = async () => {
    setSubmitting(true);
    setActionMsg(null);
    try {
      await addWorkspaceWatchlist({
        symbol: detail.symbol,
        scan_run_id: detail.run_id,
        priority: detail.state === 'PROVISIONAL_CANDIDATE' || detail.state === 'ENTRY_READY' ? 'HIGH' : 'MEDIUM',
        user_notes: `Added from Stock Research Terminal (${detail.state})`,
      });
      setActionMsg({ tone: 'ok', text: `Added ${detail.symbol} to My Watchlist.` });
      onWorkspaceMutated?.();
    } catch (e: any) {
      setActionMsg({ tone: 'err', text: e?.message || 'Failed adding to watchlist.' });
    } finally {
      setSubmitting(false);
    }
  };

  const handleSaveHolding = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setActionMsg(null);
    try {
      await createWorkspaceHolding({
        symbol: detail.symbol,
        holding_type: pHoldingType,
        entry_price: Number(pEntryPrice),
        initial_qty: Number(pQty),
        structural_stop: Number(pStop),
        target_1: Number(pT1),
        target_2: Number(pT2),
        breakout_type: bk.best_breakout_type || pat.primary_pattern || null,
        breakout_level: bk.active_breakout_ref || null,
        scan_run_id: detail.run_id,
        notes: pNotes,
      });
      setActionMsg({ tone: 'ok', text: `Recorded ${detail.symbol} (${pHoldingType}) in My Portfolio.` });
      setShowPortfolioForm(false);
      onWorkspaceMutated?.();
    } catch (err: any) {
      setActionMsg({ tone: 'err', text: err?.message || 'Failed recording holding.' });
    } finally {
      setSubmitting(false);
    }
  };

  const chartW = 820;
  const chartH = 190;
  const renderMiniChart = () => {
    if (candles.length < 2) {
      return <div className="p-6 text-center text-xs text-slate-400">Insufficient daily bars to render chart.</div>;
    }
    const minP = Math.min(...candles.map((c) => c.low), plan?.stop_price ?? Infinity);
    const maxP = Math.max(...candles.map((c) => c.high), plan?.target_1 ?? -Infinity);
    const span = Math.max(0.01, maxP - minP);
    const padL = 56;
    const padR = 16;
    const padT = 14;
    const padB = 20;
    const plotW = chartW - padL - padR;
    const plotH = chartH - padT - padB;
    const getX = (i: number) => padL + (i / (candles.length - 1)) * plotW;
    const getY = (p: number) => padT + (1 - (p - minP) / span) * plotH;
    const barW = Math.max(2, Math.min(8, plotW / candles.length - 1.5));

    const refLine = (price: number | null | undefined, color: string, label: string) => {
      if (!price || price < minP * 0.9 || price > maxP * 1.1) return null;
      const y = getY(price);
      return (
        <g key={label}>
          <line x1={padL} y1={y} x2={chartW - padR} y2={y} stroke={color} strokeDasharray="4 3" strokeWidth="1.2" />
          <text x={chartW - padR - 2} y={y - 3} textAnchor="end" fontSize="9" fill={color} fontFamily="monospace">
            {label} ₹{price.toFixed(1)}
          </text>
        </g>
      );
    };

    return (
      <svg viewBox={`0 0 ${chartW} ${chartH}`} className="w-full h-48 bg-[#05080f] rounded border border-slate-800" aria-hidden="true" focusable="false">
        {[0, 0.33, 0.66, 1].map((f) => {
          const val = minP + span * f;
          const y = getY(val);
          return (
            <g key={f}>
              <line x1={padL} y1={y} x2={chartW - padR} y2={y} stroke="rgba(255,255,255,0.06)" />
              <text x={padL - 6} y={y + 3} textAnchor="end" fontSize="9" fill="#64748b" fontFamily="monospace">
                ₹{val.toFixed(0)}
              </text>
            </g>
          );
        })}
        {candles.map((c, i) => {
          const x = getX(i);
          const up = c.close >= c.open;
          const col = up ? '#10b981' : '#f43f5e';
          const yTop = getY(Math.max(c.open, c.close));
          const yBot = getY(Math.min(c.open, c.close));
          return (
            <g key={c.time}>
              <line x1={x} y1={getY(c.high)} x2={x} y2={getY(c.low)} stroke={col} strokeWidth="1" />
              <rect x={x - barW / 2} y={yTop} width={barW} height={Math.max(1.5, yBot - yTop)} fill={col} />
            </g>
          );
        })}
        {refLine(bk.active_breakout_ref, '#38bdf8', 'BREAKOUT')}
        {refLine(plan?.stop_price, '#f43f5e', 'STRUCTURAL STOP')}
        {refLine(plan?.target_1, '#10b981', 'TARGET 1.5R')}
        {refLine(pm.moving_averages?.ema_20, '#fbbf24', '20 EMA')}
      </svg>
    );
  };

  const stateBadge = (st: string) => {
    const map: Record<string, string> = {
      ENTRY_READY: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
      TRADE_CANDIDATE: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
      PROVISIONAL_CANDIDATE: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
      PRE_BREAKOUT_WATCHLIST: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40',
      WATCHLIST: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
      REJECTED: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
      BLOCKED: 'bg-red-600/25 text-red-300 border-red-500/50',
      DATA_INCOMPLETE: 'bg-slate-700/50 text-slate-300 border-slate-600',
    };
    return map[st] || 'bg-slate-800 text-slate-300 border-slate-700';
  };

  const failedRules = (detail.rules || []).filter((r) => !r.passed);
  const passedRules = (detail.rules || []).filter((r) => r.passed);
  const fiveRows: FiveSessionActivityRow[] = fiveSess.rows || [];
  const methods: TwelveMethodEntry[] = twelve.methods || [];
  const methodCats = ['Price Action', 'Volume & Flows', 'Technical Analysis', 'Market Intelligence'];

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4" role="dialog" aria-label={`${detail.symbol} Stock Research Terminal`}>
      <div className="bg-[#090e18] border border-slate-700/80 rounded-xl w-full max-w-6xl max-h-[93vh] flex flex-col shadow-2xl overflow-hidden">
        {/* Header + Workspace Actions */}
        <div className="px-5 py-3.5 bg-[#0d1424] border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-lg font-bold text-white font-mono">{detail.symbol}</h2>
              <span className="text-xs text-slate-300">{hdr.company_name}</span>
              <span className={`text-[11px] font-mono px-2 py-0.5 rounded border ${stateBadge(detail.state)}`}>
                {detail.state}
              </span>
              <span className="text-xs font-mono font-bold px-2 py-0.5 rounded bg-slate-800 text-sky-300 border border-slate-700">
                Score {detail.score.toFixed(1)}/100 ({hdr.score_band})
              </span>
              {identityV2.market_cap_bucket && (
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                  {identityV2.market_cap_bucket}
                </span>
              )}
              {detail.rank && (
                <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300">
                  Rank #{detail.rank}
                </span>
              )}
            </div>
            <div className="text-[11px] text-slate-400 font-mono mt-1 flex flex-wrap gap-3">
              <span>ISIN: <strong className="text-slate-200">{hdr.isin || detail.isin || '—'}</strong></span>
              <span>• Series: <strong className="text-slate-200">{hdr.series || detail.series || 'EQ'}</strong></span>
              <span>• Benchmark: <strong className="text-slate-200">{hdr.primary_benchmark_id}</strong> ({hdr.benchmark_type})</span>
              <span>• Regime: <strong className="text-sky-300">{mkt.nifty_regime || detail.market_regime || '—'}</strong></span>
              <span>• Coverage: {hdr.data_coverage_pct}%</span>
              <span>• Scan: {hdr.as_of_date || detail.trade_date} · Run {String(detail.run_id || '').slice(0, 10)}</span>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleAddWatchlist}
              disabled={submitting}
              className="px-2.5 py-1.5 rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 text-xs font-mono flex items-center gap-1.5"
            >
              <BookmarkPlus size={13} aria-hidden="true" focusable="false" />
              <span>+ Watchlist</span>
            </button>
            <button
              type="button"
              onClick={() => setShowPortfolioForm((v) => !v)}
              className="px-2.5 py-1.5 rounded bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-200 border border-emerald-500/40 text-xs font-mono flex items-center gap-1.5"
            >
              <Briefcase size={13} aria-hidden="true" focusable="false" />
              <span>+ Portfolio</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close insight report"
              className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-white"
            >
              <X size={18} aria-hidden="true" focusable="false" />
            </button>
          </div>
        </div>

        {/* Inline Notification + Quick Portfolio Record Drawer */}
        {actionMsg && (
          <div className={`px-5 py-2 text-xs font-mono border-b ${actionMsg.tone === 'ok' ? 'bg-emerald-500/15 text-emerald-200 border-emerald-500/30' : 'bg-rose-500/15 text-rose-200 border-rose-500/30'}`}>
            {actionMsg.text}
          </div>
        )}
        {showPortfolioForm && (
          <form onSubmit={handleSaveHolding} className="px-5 py-3 bg-[#0a1220] border-b border-slate-800 space-y-2 text-xs font-mono">
            <div className="text-[11px] font-bold text-emerald-300 uppercase">Record Position into My Portfolio (Paper or Manual External Tracking — Zero Live Orders)</div>
            <div className="grid grid-cols-2 md:grid-cols-7 gap-2">
              <div>
                <label className="text-[10px] text-slate-400 block">TYPE</label>
                <select value={pHoldingType} onChange={(e) => setPHoldingType(e.target.value as any)} className="w-full bg-[#070b12] border border-slate-700 rounded px-2 py-1">
                  <option value="MANUALLY_RECORDED_EXTERNAL_HOLDING">External Holding</option>
                  <option value="PAPER_POSITION">Paper Position</option>
                </select>
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block">ENTRY ₹</label>
                <input type="number" step="0.05" required value={pEntryPrice} onChange={(e) => setPEntryPrice(e.target.value)} className="w-full bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block">QTY</label>
                <input type="number" min="1" required value={pQty} onChange={(e) => setPQty(e.target.value)} className="w-full bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block">STOP ₹</label>
                <input type="number" step="0.05" required value={pStop} onChange={(e) => setPStop(e.target.value)} className="w-full bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block">TARGET 1 ₹</label>
                <input type="number" step="0.05" required value={pT1} onChange={(e) => setPT1(e.target.value)} className="w-full bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400 block">TARGET 2 ₹</label>
                <input type="number" step="0.05" required value={pT2} onChange={(e) => setPT2(e.target.value)} className="w-full bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
              </div>
              <div className="flex items-end gap-1.5">
                <button type="submit" disabled={submitting} className="px-3 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-bold">
                  <span>Save</span>
                </button>
                <button type="button" onClick={() => setShowPortfolioForm(false)} className="px-2 py-1 rounded bg-slate-800 text-slate-300">
                  <span>Cancel</span>
                </button>
              </div>
            </div>
            <input type="text" placeholder="Optional entry thesis / notes..." value={pNotes} onChange={(e) => setPNotes(e.target.value)} className="w-full bg-[#070b12] border border-slate-700 rounded px-2 py-1" />
          </form>
        )}

        {/* 6-Tab Research Terminal Navigation */}
        <div className="px-5 py-2 bg-[#080d17] border-b border-slate-800 flex flex-wrap gap-1.5 text-xs font-mono">
          {([
            { id: 'overview', label: '1. Overview & 5-Session Activity' },
            { id: 'methods', label: `2. 12-Method Matrix (${methods.length || 12})` },
            { id: 'patterns', label: '3. Patterns & Timeframes' },
            { id: 'levels', label: '4. Key Price Levels (Context)' },
            { id: 'news', label: '5. News & Catalysts' },
            { id: 'rules', label: `6. Rules (${failedRules.length} Fail) & Lineage` },
          ] as Array<{ id: ModalTab; label: string }>).map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`px-2.5 py-1 rounded border transition-colors ${activeTab === t.id
                ? 'bg-sky-600/25 text-sky-200 border-sky-500/50 font-bold'
                : 'bg-[#0b111e] text-slate-400 border-slate-800 hover:text-slate-200'
                }`}
            >
              <span>{t.label}</span>
            </button>
          ))}
        </div>

        {/* Scrollable Content Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
          {/* TAB 1: OVERVIEW & 5-SESSION ACTIVITY */}
          {activeTab === 'overview' && (
            <>
              <div className="p-3 rounded-lg bg-[#0d1526] border border-slate-800 text-slate-200">
                <div className="text-[10px] font-mono uppercase text-sky-400 font-bold mb-1">Deterministic Engine Decision</div>
                <p className="leading-relaxed">{hdr.decision_summary}</p>
              </div>

              {suitability.target_horizon && (
                <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 grid grid-cols-1 md:grid-cols-3 gap-2.5 font-mono text-[11px]">
                  <div><span className="text-slate-400 block text-[10px]">SETUP QUALITY</span><strong className="text-white">{suitability.setup_quality}</strong></div>
                  <div><span className="text-slate-400 block text-[10px]">TIMEFRAME ALIGNMENT</span><strong className="text-sky-300">{suitability.trend_alignment}</strong></div>
                  <div><span className="text-slate-400 block text-[10px]">VOLUME &amp; DELIVERY</span><strong className="text-emerald-300">{suitability.volume_and_delivery_backing}</strong></div>
                  <div><span className="text-slate-400 block text-[10px]">OVERHEAD ROOM</span><span className="text-slate-200">{suitability.overhead_room}</span></div>
                  <div><span className="text-slate-400 block text-[10px]">5-SESSION READINESS</span><strong className="text-amber-300">{suitability.entry_stop_target_readiness}</strong></div>
                  <div><span className="text-slate-400 block text-[10px]">NEXT ACTION</span><span className="text-slate-200">{suitability.next_action}</span></div>
                </div>
              )}

              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-[11px] font-bold uppercase text-slate-300 flex items-center gap-1.5">
                    <BarChart2 size={13} aria-hidden="true" focusable="false" className="text-sky-400" />
                    <span>Daily Price Structure (Last {candles.length} Sessions)</span>
                  </span>
                  <span className="text-[10px] font-mono text-slate-400">NO ATR · NO Candlestick Pattern Labels</span>
                </div>
                {renderMiniChart()}
              </div>

              {/* 5-Session Daily Activity Table */}
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase text-sky-400">5-Session Daily Price, Volume &amp; Delivery Activity</h3>
                  {fiveSess.summary && (
                    <span className="font-mono text-[11px] text-slate-300">
                      5D Compounded: <strong className={(fiveSess.summary.compounded_5d_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                        {fiveSess.summary.compounded_5d_return_pct != null ? `${fiveSess.summary.compounded_5d_return_pct >= 0 ? '+' : ''}${fiveSess.summary.compounded_5d_return_pct}%` : '—'}
                      </strong> · RS vs Nifty: <strong>{fiveSess.summary.rs_vs_nifty_5d_pp != null ? `${fiveSess.summary.rs_vs_nifty_5d_pp >= 0 ? '+' : ''}${fiveSess.summary.rs_vs_nifty_5d_pp}pp` : '—'}</strong> · Deliv Days: {fiveSess.summary.valid_delivery_days}
                    </span>
                  )}
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-1.5">Date</th>
                        <th className="py-1.5 px-1.5 text-right">Open / High / Low / Close</th>
                        <th className="py-1.5 px-1.5 text-right">Chg %</th>
                        <th className="py-1.5 px-1.5 text-right">Volume / 20D Avg</th>
                        <th className="py-1.5 px-1.5 text-right">Rel Vol</th>
                        <th className="py-1.5 px-1.5 text-right">Delivery % (Med)</th>
                        <th className="py-1.5 px-1.5">Interpretation</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {fiveRows.map((row) => (
                        <tr key={row.trade_date} className="hover:bg-slate-800/30">
                          <td className="py-1.5 px-1.5 text-slate-200">{row.trade_date}</td>
                          <td className="py-1.5 px-1.5 text-right text-slate-300">
                            {row.open.toFixed(1)} / {row.high.toFixed(1)} / {row.low.toFixed(1)} / <strong className="text-white">{row.close.toFixed(2)}</strong>
                          </td>
                          <td className={`py-1.5 px-1.5 text-right font-bold ${(row.pct_change ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {row.pct_change != null ? `${row.pct_change >= 0 ? '+' : ''}${row.pct_change.toFixed(2)}%` : '—'}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-slate-300">
                            {(row.volume / 1e5).toFixed(2)}L / {row.prior_20d_avg_volume ? `${(row.prior_20d_avg_volume / 1e5).toFixed(2)}L` : '—'}
                          </td>
                          <td className={`py-1.5 px-1.5 text-right font-bold ${(row.relative_volume ?? 0) >= 1.5 ? 'text-sky-300' : 'text-slate-300'}`}>
                            {row.relative_volume != null ? `${row.relative_volume.toFixed(2)}x` : '—'}
                          </td>
                          <td className="py-1.5 px-1.5 text-right">
                            {row.delivery_status === 'AVAILABLE' && row.delivery_pct != null ? (
                              <span className="text-emerald-300">
                                {row.delivery_pct.toFixed(1)}% ({row.own_20d_delivery_median_pct ?? '—'}% · {row.delivery_expansion_ratio ?? '—'}x)
                              </span>
                            ) : (
                              <span className="text-amber-300">NOT_EVALUABLE</span>
                            )}
                          </td>
                          <td className="py-1.5 px-1.5 font-sans text-slate-300">{row.interpretation}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {fiveSess.institutional_identity_disclaimer && (
                  <p className="text-[10px] text-slate-400 italic">{fiveSess.institutional_identity_disclaimer}</p>
                )}
              </div>

              {/* 100-Point Fixed Score Breakdown */}
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
                <div className="flex items-center justify-between mb-2">
                  <h3 className="text-xs font-bold uppercase text-sky-400">Fixed 100-Point Score Breakdown</h3>
                  <span className="text-[10px] text-slate-400 italic">Illustrative ranking heuristic — NOT win probability.</span>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-7 gap-2 font-mono">
                  {Object.entries(detail.score_breakdown?.categories || {}).map(([k, v]) => (
                    <div key={k} className="p-2 rounded bg-[#070b12] border border-slate-800/70">
                      <div className="text-[10px] text-slate-400 uppercase truncate">{k.replace(/_/g, ' ')}</div>
                      <div className="text-sm font-bold text-white mt-0.5">
                        {v.earned} <span className="text-slate-500 text-[11px]">/ {v.max}</span>
                      </div>
                      {v.proxy_capped && <div className="text-[9px] text-amber-400 mt-0.5">Proxy capped ≤8</div>}
                      {v.redistribution_note && <div className="text-[9px] text-sky-400 mt-0.5">F&amp;O N/A redist.</div>}
                    </div>
                  ))}
                </div>
              </div>

              {/* Trade Plan / Refusal */}
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
                <div className="flex items-center justify-between mb-2">
                  <h3 className="text-xs font-bold uppercase text-emerald-400 flex items-center gap-1.5">
                    <TrendingUp size={13} aria-hidden="true" focusable="false" />
                    <span>Trade Plan &amp; Structural Risk (Zero ATR · Paper Only)</span>
                  </h3>
                  {plan && onEnterPaper && (plan.plan_state === 'CONDITIONAL_EOD_PLAN' || plan.plan_state === 'ENTRY_READY') && (
                    <button
                      type="button"
                      onClick={() => onEnterPaper(plan.plan_id)}
                      className="px-3 py-1 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 hover:bg-emerald-500/30 font-mono text-[11px] font-bold"
                    >
                      <span>Simulate Paper Entry (No Live Order)</span>
                    </button>
                  )}
                </div>
                {plan ? (
                  <div className="grid grid-cols-2 md:grid-cols-5 gap-2 font-mono">
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">ENTRY TRIGGER</span><strong className="text-sky-300">{fmtInr(plan.entry_trigger)}</strong></div>
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">STRUCTURAL STOP</span><strong className="text-rose-400">{fmtInr(plan.stop_price)} ({plan.stop_distance_pct}%)</strong></div>
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">T1 / T2</span><strong className="text-emerald-400">{fmtInr(plan.target_1)} / {fmtInr(plan.target_2)}</strong></div>
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">QTY · CAP USED</span><strong className="text-white">{plan.planned_qty} · {fmtInr(plan.capital_used)}</strong></div>
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">NET R</span><strong className="text-emerald-300">{plan.realistic_r}R</strong></div>
                  </div>
                ) : (
                  <div className="p-2.5 rounded bg-rose-500/10 border border-rose-500/30 text-rose-200">
                    <strong>No Cleared Trade Plan:</strong> Mandatory eligibility, setup, risk, or corporate clearance gates are not yet fully satisfied.
                  </div>
                )}
              </div>
            </>
          )}

          {/* TAB 2: 12-METHOD MATRIX */}
          {activeTab === 'methods' && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-lg bg-[#0b111e] border border-slate-800 font-mono">
                <div className="flex flex-wrap gap-3 text-[11px]">
                  <span>Total: <strong className="text-white">{twelve.total_methods ?? 12}</strong></span>
                  <span>Active: <strong className="text-emerald-300">{twelve.active_methods ?? 9}</strong></span>
                  <span>Context-Only (M08): <strong className="text-sky-300">{twelve.context_only_methods ?? 1}</strong></span>
                  <span>Disabled By Policy (M02 Pullback, M09 ATR): <strong className="text-rose-300">{twelve.disabled_by_policy_methods ?? 2}</strong></span>
                </div>
                <button
                  type="button"
                  onClick={() => setMethodsExpanded((v) => !v)}
                  className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px]"
                >
                  <span>{methodsExpanded ? 'Switch to Compact Matrix' : 'Switch to Expanded Diagnostics'}</span>
                </button>
              </div>

              {methodCats.map((cat) => {
                const catMethods = methods.filter((m) => m.category === cat);
                return (
                  <div key={cat} className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                    <h3 className="text-xs font-bold uppercase text-sky-400">{cat}</h3>
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                      {catMethods.map((m) => {
                        const polBadge =
                          m.policy_status === 'DISABLED_BY_POLICY'
                            ? 'bg-rose-500/20 text-rose-300 border-rose-500/40'
                            : m.policy_status === 'CONTEXT_ONLY'
                              ? 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40'
                              : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30';
                        return (
                          <div key={m.method_id} className="p-3 rounded bg-[#070b12] border border-slate-800 space-y-1.5 overflow-hidden">
                            <div className="flex items-center justify-between gap-2 font-mono">
                              <span className="font-bold text-white">{m.method_id} · {m.method_name}</span>
                              <span className={`text-[9px] px-1.5 py-0.5 rounded border ${polBadge}`}>{m.policy_status}</span>
                            </div>
                            <div className="flex items-center justify-between font-mono text-[10px] text-slate-400">
                              <span>Signal: <strong className="text-sky-300">{m.signal_direction}</strong></span>
                              <span>Score: <strong className="text-white">{m.score_contribution}</strong> pts</span>
                            </div>
                            <p className="text-[11px] text-slate-200 leading-snug">{m.plain_english_summary}</p>
                            {methodsExpanded && (
                              <div className="pt-1.5 border-t border-slate-800/80 space-y-1 text-[10px] font-mono text-slate-400">
                                <div className="text-slate-300 font-sans">5-Sess Relevance: {m.five_session_relevance}</div>
                                {m.method_id === 'M11' ? (
                                  <div className="p-1.5 rounded bg-slate-900/70 space-y-0.5 break-all">
                                    <div>Stock F&amp;O: {JSON.stringify(m.key_metrics?.stock_specific_fno || {})}</div>
                                    <div className="text-amber-300 font-sans break-normal">{m.key_metrics?.attribution_disclaimer}</div>
                                  </div>
                                ) : (
                                  <div className="break-all">Metrics: {JSON.stringify(m.key_metrics)}</div>
                                )}
                                <div className="text-slate-500 break-words">Lineage: {m.data_lineage}</div>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* TAB 3: PATTERNS & MULTI-TIMEFRAME ANALYSIS */}
          {activeTab === 'patterns' && (
            <div className="space-y-4">
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase text-sky-400">Deterministic Structural &amp; Breakout Pattern Recognition</h3>
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                    CANDLESTICK PATTERNS DISABLED (ZERO SHAPES)
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 font-mono text-[11px]">
                  <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                    <span className="text-[10px] text-slate-400 block">PRIMARY PATTERN</span>
                    <strong className="text-white text-sm">{pat.primary_pattern || bk.best_breakout_type || 'NONE'}</strong>
                  </div>
                  <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                    <span className="text-[10px] text-slate-400 block">SECONDARY PATTERNS</span>
                    <strong className="text-sky-300">{(pat.secondary_patterns || []).join(', ') || 'None'}</strong>
                  </div>
                  <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                    <span className="text-[10px] text-slate-400 block">EVIDENCE COMPLETENESS (NOT PROBABILITY)</span>
                    <strong className="text-emerald-300">{pat.evidence_completeness_score ?? '—'} / 100</strong>
                  </div>
                </div>
                {pat.failed_breakout_invalidation?.detected && (
                  <div className="p-2.5 rounded bg-rose-500/15 border border-rose-500/40 text-rose-200 font-mono text-[11px]">
                    <strong>FAILED BREAKOUT INVALIDATION (Long Exit Only — NOT Short Signal):</strong> {pat.failed_breakout_invalidation.reason}
                  </div>
                )}
                <p className="text-[10px] text-slate-400 italic">{pat.evidence_completeness_disclaimer}</p>
              </div>

              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase text-indigo-300 flex items-center gap-1.5">
                    <Clock size={13} aria-hidden="true" focusable="false" />
                    <span>Zero-Lookahead Multi-Timeframe Alignment (Weekly → Daily → 1H → 15m)</span>
                  </h3>
                  <span className="font-mono text-[11px] px-2 py-0.5 rounded bg-amber-500/15 text-amber-200 border border-amber-500/35">
                    {mtf.execution_warning || 'A daily breakout does not automatically imply an intraday entry.'}
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-4 gap-2.5 font-mono text-[11px]">
                  {[mtf.weekly, mtf.daily, mtf.hourly_1h, mtf.intraday_15m].filter(Boolean).map((tf: any) => (
                    <div key={tf.timeframe} className="p-2.5 rounded bg-[#070b12] border border-slate-800 space-y-1">
                      <div className="flex items-center justify-between">
                        <strong className="text-white">{tf.timeframe}</strong>
                        <span className="text-[10px] text-sky-300">{tf.status}</span>
                      </div>
                      <div className="text-[10px] text-slate-400">{tf.role}</div>
                      <div className="font-sans text-slate-300 leading-snug">{tf.summary}</div>
                    </div>
                  ))}
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-2 font-mono text-[11px] pt-1">
                  <div className="p-2 rounded bg-[#070b12]">Origin: <strong>{mtf.signal_origin_timeframe}</strong></div>
                  <div className="p-2 rounded bg-[#070b12]">Agreement: <strong className="text-sky-300">{mtf.timeframe_agreement}</strong></div>
                  <div className="p-2 rounded bg-[#070b12]">Maturity: <strong className="text-emerald-300">{mtf.setup_maturity}</strong></div>
                  <div className="p-2 rounded bg-[#070b12]">Inspect Next: <strong>{mtf.inspect_next_timeframe}</strong></div>
                </div>
              </div>
            </div>
          )}

          {/* TAB 4: KEY PRICE LEVELS (CONTEXT ONLY) */}
          {activeTab === 'levels' && (
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-bold uppercase text-indigo-300 flex items-center gap-1.5">
                  <Layers size={13} aria-hidden="true" focusable="false" />
                  <span>Support &amp; Resistance Reference Zones (CONTEXT_ONLY)</span>
                </h3>
                <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-200 border border-indigo-500/40">
                  Volume Basis: {srV2.volume_profile_basis || 'DAILY_BAR_ZONE_VOLUME_PROXY'}
                </span>
              </div>
              <p className="text-[11px] text-amber-200/90 bg-amber-500/10 border border-amber-500/30 p-2 rounded">
                {srV2.disclaimer || sr.disclaimer}
              </p>
              <div className="overflow-x-auto">
                <table className="w-full text-[11px] font-mono">
                  <thead>
                    <tr className="text-slate-400 border-b border-slate-800 text-left">
                      <th className="py-1.5 px-2">Level</th>
                      <th className="py-1.5 px-2">Role</th>
                      <th className="py-1.5 px-2 text-right">Price</th>
                      <th className="py-1.5 px-2 text-right">Dist %</th>
                      <th className="py-1.5 px-2 text-right">Touches</th>
                      <th className="py-1.5 px-2">Origin Date</th>
                      <th className="py-1.5 px-2">Last Touch</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(srV2.levels || []).map((lvl: any, i: number) => (
                      <tr key={i} className="hover:bg-slate-800/30">
                        <td className="py-1.5 px-2 text-slate-200">{lvl.label}</td>
                        <td className="py-1.5 px-2 text-sky-300">{lvl.role}</td>
                        <td className="py-1.5 px-2 text-right font-bold text-white">{lvl.price != null ? fmtInr(lvl.price) : lvl.status}</td>
                        <td className="py-1.5 px-2 text-right text-slate-300">{lvl.distance_pct != null ? `${lvl.distance_pct >= 0 ? '+' : ''}${lvl.distance_pct}%` : '—'}</td>
                        <td className="py-1.5 px-2 text-right text-slate-300">{lvl.touch_count ?? 0}</td>
                        <td className="py-1.5 px-2 text-slate-400">{lvl.origin_date || '—'}</td>
                        <td className="py-1.5 px-2 text-slate-400">{lvl.last_touch_date || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {srV2.intraday_15m_volume_profile && (
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800 font-mono text-[11px]">
                  Genuine 15m Volume Profile ({srV2.intraday_15m_volume_profile.bars_used} bars): POC <strong>{fmtInr(srV2.intraday_15m_volume_profile.poc)}</strong> · Value Area {fmtInr(srV2.intraday_15m_volume_profile.val)}–{fmtInr(srV2.intraday_15m_volume_profile.vah)}
                </div>
              )}
            </div>
          )}

          {/* TAB 5: NEWS, CATALYSTS & SOURCE COVERAGE */}
          {activeTab === 'news' && (
            <div className="space-y-3">
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                <h3 className="text-xs font-bold uppercase text-amber-300 flex items-center gap-1.5">
                  <FileText size={13} aria-hidden="true" focusable="false" />
                  <span>Corporate Source Coverage Matrix (Point-in-Time &lt;= {newsV2.point_in_time_cutoff_ist || hdr.as_of_date})</span>
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-5 gap-2 font-mono text-[10px]">
                  {(newsV2.source_coverage_matrix || []).map((sc: any) => (
                    <div key={sc.source_code} className="p-2 rounded bg-[#070b12] border border-slate-800">
                      <div className="font-bold text-slate-200 truncate">{sc.source_code}</div>
                      <div className={sc.status === 'COMPLETE' ? 'text-emerald-300 font-bold mt-0.5' : 'text-amber-300 font-bold mt-0.5'}>{sc.status}</div>
                      <div className="text-slate-400 font-sans mt-0.5">{sc.note}</div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                  <h3 className="text-xs font-bold uppercase text-sky-400">Verified Corporate Disclosures &amp; News</h3>
                  {(newsV2.disclosures || news.events || []).length > 0 ? (
                    <div className="space-y-1.5 max-h-72 overflow-y-auto">
                      {(newsV2.disclosures || news.events || []).map((ev: any, i: number) => (
                        <div key={i} className="p-2 rounded bg-[#070b12] border border-slate-800 space-y-0.5">
                          <div className="font-semibold text-slate-200">{ev.headline || ev.title}</div>
                          <div className="text-[10px] font-mono text-slate-400">
                            {ev.published_at_ist || ev.event_date} · {ev.publisher || ev.source_name} ({ev.source_tier || 'A1'}) · {ev.sentiment} / {ev.materiality}
                          </div>
                          {ev.source_url && (
                            <a href={ev.source_url} target="_blank" rel="noreferrer" className="text-[10px] font-mono text-sky-400 underline break-all">
                              {ev.source_url}
                            </a>
                          )}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="p-3 rounded bg-[#070b12] text-slate-400">No verified disclosures in the active lookback window (zero fabricated catalysts).</div>
                  )}
                </div>

                <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                  <h3 className="text-xs font-bold uppercase text-rose-300">Upcoming Calendar, Surveillance &amp; F&amp;O Deals</h3>
                  {(newsV2.upcoming_calendar_events || []).map((cal: any, i: number) => (
                    <div key={i} className="p-2 rounded bg-amber-500/10 border border-amber-500/30 text-[11px] font-mono text-amber-200">
                      {cal.scheduled_date} · {cal.event_type}: {cal.purpose} ({cal.source_code})
                    </div>
                  ))}
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800 text-[11px] font-mono text-slate-300">
                    F&amp;O Context: <strong>{fno.fno_applicable ? fno.conventional_interpretation : 'Cash-only equity'}</strong> · Surveillance ASM={surv.asm_stage || 'None'} · GSM={surv.gsm_stage || 'None'} · Band={surv.band_pct ?? '—'}%
                  </div>
                  {(newsV2.bulk_block_deals || fno.bulk_block_deals || []).map((d: any, i: number) => (
                    <div key={i} className="p-2 rounded bg-[#070b12] border border-slate-800 text-[11px] font-mono text-slate-300">
                      {d.trade_date} · {d.deal_type} {d.side} · {d.client_name_exact || d.buyer || d.seller} · Qty {Number(d.quantity).toLocaleString('en-IN')} @ ₹{d.price}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* TAB 6: RULES & DATA LINEAGE */}
          {activeTab === 'rules' && (
            <div className="space-y-3">
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
                <h3 className="text-xs font-bold uppercase text-rose-400 flex items-center gap-1.5">
                  <ShieldAlert size={13} aria-hidden="true" focusable="false" />
                  <span>Complete Measured Rule Audit ({failedRules.length} Failed / Warning · {passedRules.length} Passed)</span>
                </h3>
                <div className="space-y-1.5">
                  {failedRules.map((r) => (
                    <div key={r.rule_id} className="p-2 rounded bg-rose-500/10 border border-rose-500/30 font-mono text-[11px]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-bold text-rose-300">[{r.rule_id}] {r.severity} · {r.category}</span>
                        <span className="text-slate-300">Observed: <strong>{r.observed_value ?? '—'}</strong> vs Required: <strong>{r.threshold_value ?? '—'}</strong></span>
                      </div>
                      <div className="text-slate-200 font-sans mt-0.5">{r.message}</div>
                      {r.reconsider_when && <div className="text-[10px] text-amber-300 mt-0.5">Reconsider when: {r.reconsider_when}</div>}
                    </div>
                  ))}
                  <details className="pt-1" open={failedRules.length === 0}>
                    <summary className="cursor-pointer text-[11px] text-emerald-400 font-mono flex items-center gap-1">
                      <CheckCircle2 size={12} aria-hidden="true" focusable="false" />
                      <span>Show {passedRules.length} Passed Rules</span>
                    </summary>
                    <div className="mt-1.5 grid grid-cols-1 md:grid-cols-2 gap-1.5">
                      {passedRules.map((r) => (
                        <div key={r.rule_id} className="p-1.5 rounded bg-emerald-500/5 border border-emerald-500/20 text-[10px] font-mono text-slate-300">
                          <span className="text-emerald-400 font-bold">[{r.rule_id}]</span> {r.message}
                        </div>
                      ))}
                    </div>
                  </details>
                </div>
              </div>

              <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800/80 font-mono text-[10px] text-slate-400 flex flex-wrap items-center justify-between gap-2">
                <span>
                  Run ID: <strong className="text-slate-200">{detail.run_id}</strong> · Session: <strong className="text-slate-200">{hdr.as_of_date || detail.trade_date}</strong> · Stock Intel: <strong className="text-sky-300">v{lineage.stock_intelligence_version || rep.intelligence_version || '2.0.0'}</strong>
                </span>
                <span>
                  Strategy: v{hdr.strategy_version || '1.0.0'} ({String(hdr.config_hash || '').slice(0, 12)}) · Key: {hdr.provider_instrument_key || '—'} · History: {minHist.sessions_available ?? hdr.history_sessions ?? candles.length}d
                </span>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
