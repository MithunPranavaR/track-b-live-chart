import React from 'react';
import { X, ShieldAlert, CheckCircle2, TrendingUp, BarChart2, FileText, Layers } from 'lucide-react';
import type { NseSwingStockDetailResponse } from '../../types/nse-swing';

interface Props {
  detail: NseSwingStockDetailResponse;
  onClose: () => void;
  onEnterPaper?: (planId: string) => void;
}

const fmtPct = (v: number | null | undefined, mult = 100) =>
  v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * mult).toFixed(2)}%`;

const fmtInr = (v: number | null | undefined) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export const NseSwingStockDetailModal: React.FC<Props> = ({ detail, onClose, onEnterPaper }) => {
  const rep = detail.insight_report || {};
  const hdr = rep.header_and_decision || {};
  const mkt = rep.market_and_sector_context || {};
  const lineage = rep.data_lineage_and_versions || {};
  const minHist = hdr.min_history_checks || {};
  const pm = rep.price_and_momentum || {};
  const bk = rep.setup_and_breakout || {};
  const vd = rep.volume_and_delivery || {};
  const sr = rep.support_resistance_context || {};
  const news = rep.news_and_corporate_catalysts || {};
  const fno = rep.fno_and_institutional_context || {};
  const surv = rep.surveillance_status || {};
  const plan = detail.trade_plan;

  const candles = detail.daily_candles || [];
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
      <svg viewBox={`0 0 ${chartW} ${chartH}`} className="w-full h-48 bg-[#05080f] rounded border border-slate-800">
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

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-[#090e18] border border-slate-700/80 rounded-xl w-full max-w-6xl max-h-[92vh] flex flex-col shadow-2xl overflow-hidden">
        {/* Header (Section 9.1) */}
        <div className="px-5 py-3.5 bg-[#0d1424] border-b border-slate-800 flex items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2.5 flex-wrap">
              <h2 className="text-lg font-bold text-white font-mono">{detail.symbol}</h2>
              <span className="text-xs text-slate-300">{hdr.company_name}</span>
              <span className={`text-[11px] font-mono px-2 py-0.5 rounded border ${stateBadge(detail.state)}`}>
                {detail.state}
              </span>
              <span className="text-xs font-mono font-bold px-2 py-0.5 rounded bg-slate-800 text-sky-300 border border-slate-700">
                Score {detail.score.toFixed(1)}/100 ({hdr.score_band})
              </span>
              {detail.rank && (
                <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300">
                  Candidate Rank #{detail.rank}
                </span>
              )}
            </div>
            <div className="text-[11px] text-slate-400 font-mono mt-1 flex flex-wrap gap-3">
              <span>ISIN: <strong className="text-slate-200">{hdr.isin || (detail as any).isin || '—'}</strong></span>
              <span>• Series: <strong className="text-slate-200">{hdr.series || (detail as any).series || 'EQ'}</strong> ({hdr.security_type || (detail as any).security_type || 'MAINBOARD_EQUITY'})</span>
              <span>• Indices: {(hdr.index_memberships || []).join(', ')}</span>
              <span>• Benchmark: <strong className="text-slate-200">{hdr.primary_benchmark_id}</strong> ({hdr.benchmark_type})</span>
              <span>• Regime: <strong className="text-sky-300">{mkt.nifty_regime || (detail as any).market_regime || '—'}</strong></span>
              <span>• Coverage: {hdr.data_coverage_pct}%</span>
              <span>• Scan: {hdr.as_of_date || (detail as any).trade_date} · Run {String(detail.run_id || '').slice(0, 10)} · v{hdr.strategy_version}</span>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close insight report"
            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-white"
          >
            <X size={18} aria-hidden="true" focusable="false" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
          {/* Decision Banner */}
          <div className="p-3 rounded-lg bg-[#0d1526] border border-slate-800 text-slate-200">
            <div className="text-[10px] font-mono uppercase text-sky-400 font-bold mb-1">Deterministic Engine Decision</div>
            <p className="leading-relaxed">{hdr.decision_summary}</p>
          </div>

          {/* Mini Daily Price Chart */}
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <span className="text-[11px] font-bold uppercase text-slate-300 flex items-center gap-1.5">
                <BarChart2 size={13} className="text-sky-400" /> Daily Price Structure &amp; Breakout Reference (Last {candles.length} Sessions)
              </span>
              <span className="text-[10px] font-mono text-slate-400">NO ATR · NO Candlestick Pattern Labels</span>
            </div>
            {renderMiniChart()}
          </div>

          {/* 100-Point Fixed Score Breakdown */}
          <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-xs font-bold uppercase text-sky-400">Fixed 100-Point Score Breakdown</h3>
              <span className="text-[10px] text-slate-400 italic">
                Illustrative ranking heuristic — NOT a win probability or guaranteed return.
              </span>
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

          {/* Trade Plan (Section 9.9) OR Why No Plan Exists */}
          <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-xs font-bold uppercase text-emerald-400 flex items-center gap-1.5">
                <TrendingUp size={13} /> Section 9.9 — Trade Plan &amp; Structural Risk (Zero ATR · Paper Only)
              </h3>
              {plan && onEnterPaper && (plan.plan_state === 'CONDITIONAL_EOD_PLAN' || plan.plan_state === 'ENTRY_READY') && (
                <button
                  onClick={() => onEnterPaper(plan.plan_id)}
                  className="px-3 py-1 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 hover:bg-emerald-500/30 font-mono text-[11px] font-bold"
                >
                  Simulate Paper Entry (No Live Order)
                </button>
              )}
            </div>
            {plan ? (
              <div className="space-y-2.5">
                <div className="grid grid-cols-2 md:grid-cols-5 gap-2 font-mono">
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">ENTRY TRIGGER</span><strong className="text-sky-300">{fmtInr(plan.entry_trigger)}</strong></div>
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">STRUCTURAL STOP</span><strong className="text-rose-400">{fmtInr(plan.stop_price)} ({plan.stop_distance_pct}%)</strong></div>
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">TARGET 1 (1.5R) / 2 (2R)</span><strong className="text-emerald-400">{fmtInr(plan.target_1)} / {fmtInr(plan.target_2)}</strong></div>
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">QTY · CAPITAL USED</span><strong className="text-white">{plan.planned_qty} sh · {fmtInr(plan.capital_used)}</strong></div>
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><span className="text-[10px] text-slate-400 block">REALISTIC R (POST-COST)</span><strong className="text-emerald-300">{plan.realistic_r}R (Gross {plan.gross_r}R)</strong></div>
                </div>
                <div className="text-[11px] text-slate-400 font-mono">
                  Stop Method: <strong className="text-slate-200">{plan.stop_source}</strong> · Risk Budget: {fmtInr(plan.risk_budget)} · Est. Charges: {fmtInr(plan.estimated_costs)} · Max Hold: {plan.max_hold_date}
                </div>
                <ul className="list-disc pl-5 text-[11px] text-slate-300 space-y-0.5">
                  {(plan.invalidation_conditions || []).map((c, idx) => <li key={idx}>{c}</li>)}
                </ul>
              </div>
            ) : (
              <div className="p-2.5 rounded bg-rose-500/10 border border-rose-500/30 text-rose-200">
                <strong>No Trade Plan Created:</strong> The engine explicitly refused to generate an entry plan because one or more mandatory eligibility, setup, or risk gates failed (see exact measured rules below).
              </div>
            )}
          </div>

          {/* Grid: Price & Momentum (9.3) + Volume & Delivery (9.5) */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
              <h3 className="text-xs font-bold uppercase text-slate-300">Sections 9.2–9.4 — Market, Momentum, EMA &amp; Breakout</h3>
              <div className="grid grid-cols-3 md:grid-cols-5 gap-2 font-mono text-[11px]">
                <div className="p-2 rounded bg-[#070b12]">1D: <strong>{fmtPct(pm.returns?.['1d'])}</strong></div>
                <div className="p-2 rounded bg-[#070b12]">3D: <strong>{fmtPct(pm.returns?.['3d'])}</strong></div>
                <div className="p-2 rounded bg-[#070b12]">5D: <strong>{fmtPct(pm.returns?.['5d'])}</strong></div>
                <div className="p-2 rounded bg-[#070b12]">10D: <strong>{fmtPct(pm.returns?.['10d'])}</strong></div>
                <div className="p-2 rounded bg-[#070b12]">20D: <strong>{fmtPct(pm.returns?.['20d'])}</strong></div>
              </div>
              <div className="grid grid-cols-3 gap-2 font-mono text-[11px]">
                <div className="p-2 rounded bg-[#070b12]">RS vs Nifty 5D: <strong className="text-sky-300">{fmtPct(pm.relative_strength?.rs_vs_nifty_5d)}</strong></div>
                <div className="p-2 rounded bg-[#070b12]">RS vs Bench 5D: <strong className="text-sky-300">{fmtPct(pm.relative_strength?.rs_vs_benchmark_5d)}</strong></div>
                <div className="p-2 rounded bg-[#070b12]">RSI(14): <strong>{pm.supporting_momentum?.rsi_14 ?? '—'}</strong></div>
              </div>
              <div className="text-[11px] font-mono text-slate-300 space-y-1">
                <div>9 EMA: {fmtInr(pm.moving_averages?.ema_9)} · 20 EMA: {fmtInr(pm.moving_averages?.ema_20)} ({pm.moving_averages?.ema20_rising ? 'RISING' : 'FLAT/FALLING'}) · 50 EMA: {fmtInr(pm.moving_averages?.ema_50)} · 200 SMA: {fmtInr(pm.moving_averages?.sma_200)}</div>
                <div>Structure (5D windows): HH={String(pm.price_structure?.higher_high)} / HL={String(pm.price_structure?.higher_low)} · Breakout: <strong>{bk.best_breakout_type || (bk.is_pre_breakout ? 'PRE_BREAKOUT' : 'NONE')}</strong> (ref: {fmtInr(bk.active_breakout_ref)}, dist: {bk.distance_to_breakout_pct ?? '—'}%)</div>
                <div>20D/50D/252D Highs: {fmtInr(bk.prior_20d_high)} / {fmtInr(bk.prior_50d_high)} / {bk.prior_52w_high ? fmtInr(bk.prior_52w_high) : 'INSUFFICIENT_HISTORY_252 (<253 obs)'}</div>
                <div className="flex flex-wrap gap-1.5 pt-1 text-[10px]">
                  <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">Sessions: {minHist.sessions_available ?? hdr.history_sessions ?? candles.length}</span>
                  <span className={`px-1.5 py-0.5 rounded border ${minHist.ema_20_ready !== false ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' : 'bg-amber-500/15 text-amber-300 border-amber-500/40'}`}>20 EMA (≥20)</span>
                  <span className={`px-1.5 py-0.5 rounded border ${minHist.ema_50_ready !== false ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' : 'bg-amber-500/15 text-amber-300 border-amber-500/40'}`}>50 EMA (≥50)</span>
                  <span className={`px-1.5 py-0.5 rounded border ${minHist.sma_200_ready ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' : 'bg-rose-500/15 text-rose-300 border-rose-500/40'}`}>200 SMA (≥200)</span>
                  <span className={`px-1.5 py-0.5 rounded border ${minHist.breakout_252d_ready ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' : 'bg-amber-500/15 text-amber-300 border-amber-500/40'}`}>252D High (≥253)</span>
                </div>
                <div>OBV Divergence: <strong className="text-amber-300">{pm.supporting_momentum?.obv_divergence?.type || 'NONE'}</strong> · RSI Divergence: <strong className="text-amber-300">{pm.supporting_momentum?.rsi_divergence?.type || 'NONE'}</strong></div>
              </div>
            </div>

            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
              <h3 className="text-xs font-bold uppercase text-slate-300">Sections 9.5 &amp; 9.8 — Volume, Delivery, F&amp;O &amp; Surveillance</h3>
              <div className="text-[11px] font-mono text-slate-300 space-y-1.5">
                <div>Volume Ratio (vs prior 20D avg excl. today): <strong className="text-white">{vd.volume?.volume_ratio_20d ?? '—'}x</strong> · OBV: <strong>{vd.volume?.obv_trend}</strong></div>
                <div>20D Median Traded Value: <strong>₹{((vd.volume?.median_traded_value_20d_inr || 0) / 1e7).toFixed(2)} Cr</strong></div>
                <div>Official Delivery %: <strong>{vd.delivery?.today_delivery_pct != null ? `${vd.delivery.today_delivery_pct}%` : 'Unavailable'}</strong> (20D Median: {vd.delivery?.prior_20d_median_pct ?? '—'}% · Ratio: {vd.delivery?.delivery_ratio_20d ?? '—'}x)</div>
                <div className="text-[10px] text-slate-400 italic">{vd.delivery?.disclaimer}</div>
                <div className="pt-1 border-t border-slate-800">
                  F&amp;O Status: <strong>{fno.fno_applicable ? fno.conventional_interpretation : 'N/A (Cash-only equity)'}</strong>
                  {fno.fno_applicable && ` · Basis: ${fno.futures_basis_pct ?? '—'}% · OI Chg: ${fno.oi_change ?? '—'}`}
                  {fno.fno_ban_flag && <span className="ml-2 px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">F&amp;O BAN (Cash Long Permitted)</span>}
                </div>
                <div>Surveillance: Band={surv.band_pct ?? '—'}% · T2T={String(Boolean(surv.trade_to_trade))} · ASM={surv.asm_stage || 'None'} · GSM={surv.gsm_stage || 'None'}</div>
              </div>
            </div>
          </div>

          {/* Support/Resistance Context & Contextual Insights (Section 9.6 + Addendum 2.2) */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
              <h3 className="text-xs font-bold uppercase text-slate-300 flex items-center gap-1.5">
                <Layers size={13} className="text-indigo-400" /> Section 9.6 — Reference Levels &amp; Contextual Insights
              </h3>
              <p className="text-[10px] text-slate-400 italic">{sr.disclaimer}</p>
              <table className="w-full text-[11px] font-mono">
                <thead>
                  <tr className="text-slate-400 border-b border-slate-800 text-left">
                    <th className="py-1">Level</th>
                    <th className="py-1 text-right">Price</th>
                    <th className="py-1 pl-2">Date</th>
                    <th className="py-1">Role</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/50">
                  {(sr.levels || []).map((lvl: any, i: number) => (
                    <tr key={i}>
                      <td className="py-1 text-slate-200">{lvl.level_name}</td>
                      <td className="py-1 text-right text-sky-300">{fmtInr(lvl.price)}</td>
                      <td className="py-1 pl-2 text-slate-400">{lvl.reference_date}</td>
                      <td className="py-1 text-slate-400">{lvl.role}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="pt-2 border-t border-slate-800 grid grid-cols-3 gap-2 font-mono text-[10px] text-slate-300">
                <div className="p-1.5 rounded bg-[#070b12]">Anchored VWAP: <strong>{fmtInr(sr.contextual_insights?.anchored_vwap?.value)}</strong></div>
                <div className="p-1.5 rounded bg-[#070b12]">Vol Profile POC: <strong>{fmtInr(sr.contextual_insights?.volume_profile?.poc)}</strong> (VA {fmtInr(sr.contextual_insights?.volume_profile?.val)}–{fmtInr(sr.contextual_insights?.volume_profile?.vah)})</div>
                <div className="p-1.5 rounded bg-[#070b12]">Fib 1.272/1.618: <strong>{fmtInr(sr.contextual_insights?.fibonacci_extensions?.ext_1272)} / {fmtInr(sr.contextual_insights?.fibonacci_extensions?.ext_1618)}</strong></div>
              </div>
            </div>

            {/* Section 9.7 Corporate Events & Bulk/Block Deals */}
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
              <h3 className="text-xs font-bold uppercase text-slate-300 flex items-center gap-1.5">
                <FileText size={13} className="text-amber-400" /> Section 9.7 — Corporate Catalysts &amp; Bulk/Block Deals
              </h3>
              <p className="text-[10px] text-slate-400">{news.source_policy}</p>
              {(news.verified_feeds?.length > 0 || news.missing_feeds?.length > 0) && (
                <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                  {news.verified_feeds?.length > 0 && (
                    <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                      COMPLETE ({news.verified_feeds.length}): {news.verified_feeds.join(', ')}
                    </span>
                  )}
                  {news.missing_feeds?.length > 0 && (
                    <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30">
                      NOT_CONFIGURED ({news.missing_feeds.length}): {news.missing_feeds.join(', ')}
                    </span>
                  )}
                </div>
              )}
              {(news.events || []).length > 0 ? (
                <div className="space-y-1.5">
                  {news.events.map((ev: any, idx: number) => (
                    <div key={idx} className="p-2 rounded bg-[#070b12] border border-slate-800">
                      <div className="font-semibold text-slate-200">{ev.title}</div>
                      <div className="text-[10px] text-slate-400 font-mono">{ev.event_type} · {ev.event_date} · {ev.sentiment} ({ev.materiality}) · {ev.source_name}</div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="text-[11px] text-slate-400 p-2 rounded bg-[#070b12]">No official material corporate events recorded in the active window (zero fabricated catalysts).</div>
              )}
              <div className="pt-2 border-t border-slate-800">
                <div className="text-[10px] uppercase text-slate-400 mb-1">Recent Bulk / Block Deals (10D)</div>
                {(fno.bulk_block_deals || []).length > 0 ? (
                  fno.bulk_block_deals.slice(0, 4).map((d: any, i: number) => (
                    <div key={i} className="text-[11px] font-mono text-slate-300">
                      {d.trade_date} · {d.deal_type} {d.side} · {d.buyer || d.seller} · Qty {d.quantity.toLocaleString('en-IN')} @ ₹{d.price}
                    </div>
                  ))
                ) : (
                  <div className="text-[11px] text-slate-400">No bulk/block deals observed in the last 10 sessions.</div>
                )}
              </div>
            </div>
          </div>

          {/* Complete Rule Audit Ledger (Section 10) */}
          <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-2">
            <h3 className="text-xs font-bold uppercase text-rose-400 flex items-center gap-1.5">
              <ShieldAlert size={13} /> Complete Measured Rule Audit ({failedRules.length} Failed / Warning · {passedRules.length} Passed)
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
              <details className="pt-1">
                <summary className="cursor-pointer text-[11px] text-emerald-400 font-mono flex items-center gap-1">
                  <CheckCircle2 size={12} aria-hidden="true" focusable="false" /> <span>Show {passedRules.length} Passed Rules</span>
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

          {/* Data Coverage, Source Timestamps & Calculation Versions */}
          <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800/80 font-mono text-[10px] text-slate-400 flex flex-wrap items-center justify-between gap-2">
            <span>
              Run ID: <strong className="text-slate-200">{detail.run_id}</strong> · Session: <strong className="text-slate-200">{hdr.as_of_date || (detail as any).trade_date}</strong> · Feature Engine: <strong className="text-slate-300">{lineage.feature_engine_version || 'nse_swing_features_v1.0.0'}</strong>
            </span>
            <span>
              Strategy: v{hdr.strategy_version || '1.0.0'} ({String(hdr.config_hash || '').slice(0, 12)}) · Provider Key: {hdr.provider_instrument_key || '—'} · Coverage: {hdr.data_coverage_pct}%
            </span>
          </div>
        </div>
      </div>
    </div>
  );
};
