import React, { useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Compass, Layers, ShieldAlert, TrendingUp } from 'lucide-react';
import type { ChartPatternDetectionItem, StockPatternEventIntelResponse } from '../../types/nse-swing';

interface Props {
  intel: StockPatternEventIntelResponse | null;
  loading: boolean;
  error: string | null;
}

const fmtInr = (v: number | null | undefined) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const statePillClass = (state: string) => {
  switch (state) {
    case 'CONFIRMED':
      return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
    case 'COMPLETED_UNCONFIRMED':
      return 'bg-sky-500/20 text-sky-300 border-sky-500/40';
    case 'FORMING':
      return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
    case 'FAILED':
      return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
    default:
      return 'bg-slate-800 text-slate-300 border-slate-700';
  }
};

const dirPillClass = (dir: string) => {
  if (dir === 'BULLISH') return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35';
  if (dir === 'BEARISH') return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
  return 'bg-slate-800/80 text-slate-300 border-slate-700';
};

const familyPillClass = (fam: string) => {
  if (fam === 'candlestick') return 'bg-purple-500/15 text-purple-300 border-purple-500/35';
  if (fam === 'harmonic') return 'bg-indigo-500/15 text-indigo-300 border-indigo-500/35';
  if (fam === 'reversal') return 'bg-amber-500/15 text-amber-300 border-amber-500/35';
  if (fam === 'continuation') return 'bg-sky-500/15 text-sky-300 border-sky-500/35';
  return 'bg-slate-800 text-slate-300 border-slate-700';
};

export const PatternIntelligencePanel: React.FC<Props> = ({ intel, loading, error }) => {
  const [selectedTf, setSelectedTf] = useState<'ALL' | '1W' | '1D' | '1H' | '15M'>('ALL');
  const [showAliases, setShowAliases] = useState(false);
  const [activeOverlayId, setActiveOverlayId] = useState<string | null>(null);

  const byTf = intel?.patterns_by_timeframe || { '1W': [], '1D': [], '1H': [], '15M': [] };
  const dailyPatterns = useMemo(
    () => (byTf['1D'] || []).filter((d) => d.is_primary_in_cluster && d.pattern_family !== 'candlestick'),
    [byTf]
  );

  const selectedOverlay: ChartPatternDetectionItem | null = useMemo(() => {
    if (!dailyPatterns.length) return null;
    if (activeOverlayId) {
      const found = dailyPatterns.find((d) => d.pattern_detection_id === activeOverlayId);
      if (found) return found;
    }
    return dailyPatterns[0];
  }, [dailyPatterns, activeOverlayId]);

  const visiblePatterns = useMemo(() => {
    const tfs: Array<'1W' | '1D' | '1H' | '15M'> = selectedTf === 'ALL' ? ['1W', '1D', '1H', '15M'] : [selectedTf];
    const items: ChartPatternDetectionItem[] = [];
    for (const tf of tfs) {
      for (const d of byTf[tf] || []) {
        if (!showAliases && !d.is_primary_in_cluster) continue;
        items.push(d);
      }
    }
    return items;
  }, [byTf, selectedTf, showAliases]);

  if (loading) {
    return (
      <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 text-xs font-mono text-slate-400">
        Loading 72-entry multi-timeframe chart pattern intelligence…
      </div>
    );
  }
  if (error || !intel) {
    return (
      <div className="p-4 rounded-lg bg-rose-500/10 border border-rose-500/30 text-xs font-mono text-rose-200">
        Pattern intelligence unavailable: {error || 'No intelligence payload returned.'}
      </div>
    );
  }

  const series = intel.daily_chart_series || [];
  const flags = intel.event_flags_on_chart || [];

  const renderOverlayChart = () => {
    if (series.length < 5) {
      return (
        <div className="p-5 text-center text-xs font-mono text-slate-400 bg-[#070b12] rounded border border-slate-800">
          Insufficient daily bars to render pattern &amp; event overlay chart.
        </div>
      );
    }
    const W = 860;
    const H = 240;
    const padL = 60;
    const padR = 72;
    const padT = 22;
    const padB = 26;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const prices: number[] = [];
    for (const b of series) {
      prices.push(b.low, b.high);
    }
    if (selectedOverlay?.trigger_level) prices.push(selectedOverlay.trigger_level);
    if (selectedOverlay?.invalidation_level) prices.push(selectedOverlay.invalidation_level);
    if (selectedOverlay?.measured_target && selectedOverlay.measured_target < Math.max(...prices) * 1.25) {
      prices.push(selectedOverlay.measured_target);
    }
    const minP = Math.min(...prices) * 0.992;
    const maxP = Math.max(...prices) * 1.008;
    const span = Math.max(0.05, maxP - minP);

    const dateIdx = new Map<string, number>();
    series.forEach((b, i) => dateIdx.set(b.date, i));

    const getX = (i: number) => padL + (i / Math.max(1, series.length - 1)) * plotW;
    const getY = (p: number) => padT + (1 - (p - minP) / span) * plotH;
    const barW = Math.max(2, Math.min(6, plotW / series.length - 1.2));

    const levelLine = (val: number | null | undefined, color: string, tag: string) => {
      if (val == null || val < minP || val > maxP) return null;
      const y = getY(val);
      return (
        <g key={tag}>
          <line x1={padL} y1={y} x2={W - padR} y2={y} stroke={color} strokeWidth="1.2" strokeDasharray="4 3" />
          <text x={W - padR + 4} y={y + 3} fontSize="9" fill={color} fontFamily="monospace">
            {tag} {val.toFixed(0)}
          </text>
        </g>
      );
    };

    const pivots = (selectedOverlay?.pivots || []).filter((p) => dateIdx.has(p.time.slice(0, 10)));
    const pivotPoints = pivots
      .map((p) => `${getX(dateIdx.get(p.time.slice(0, 10))!).toFixed(1)},${getY(p.price).toFixed(1)}`)
      .join(' ');

    return (
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-56 bg-[#070b12] rounded border border-slate-800/90">
        {/* Horizontal Grid */}
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const y = padT + t * plotH;
          const p = maxP - t * span;
          return (
            <g key={t}>
              <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="#1e293b" strokeWidth="0.7" />
              <text x={padL - 5} y={y + 3} textAnchor="end" fontSize="9" fill="#64748b" fontFamily="monospace">
                ₹{p.toFixed(0)}
              </text>
            </g>
          );
        })}

        {/* Candles */}
        {series.map((b, i) => {
          const x = getX(i);
          const up = b.close >= b.open;
          const col = up ? '#10b981' : '#f43f5e';
          const yTop = getY(Math.max(b.open, b.close));
          const yBot = getY(Math.min(b.open, b.close));
          return (
            <g key={b.date}>
              <line x1={x} y1={getY(b.high)} x2={x} y2={getY(b.low)} stroke={col} strokeWidth="1" opacity="0.85" />
              <rect x={x - barW / 2} y={yTop} width={barW} height={Math.max(1.2, yBot - yTop)} fill={col} opacity="0.9" />
            </g>
          );
        })}

        {/* Pattern Pivot Geometry Overlay */}
        {pivots.length >= 2 && (
          <polyline points={pivotPoints} fill="none" stroke="#38bdf8" strokeWidth="1.8" strokeLinejoin="round" />
        )}
        {pivots.map((p, idx) => {
          const ci = dateIdx.get(p.time.slice(0, 10))!;
          const cx = getX(ci);
          const cy = getY(p.price);
          return (
            <g key={`${p.time}-${idx}`}>
              <circle cx={cx} cy={cy} r="3.5" fill={p.kind === 'HIGH' ? '#f59e0b' : '#38bdf8'} stroke="#070b12" strokeWidth="1" />
            </g>
          );
        })}

        {/* Trigger / Invalidation / Measured Target Levels */}
        {selectedOverlay && levelLine(selectedOverlay.trigger_level, '#38bdf8', 'TRG')}
        {selectedOverlay && levelLine(selectedOverlay.invalidation_level, '#f43f5e', 'INV')}
        {selectedOverlay && levelLine(selectedOverlay.measured_target, '#10b981', 'TGT')}

        {/* Official Event Flag Pins on Chart */}
        {flags.map((fl) => {
          const ci = dateIdx.get(fl.date);
          if (ci == null) return null;
          const x = getX(ci);
          const bar = series[ci];
          const yTop = Math.max(padT + 6, getY(bar.high) - 10);
          const pinCol =
            fl.impact_direction === 'POSITIVE' ? '#10b981' : fl.impact_direction === 'NEGATIVE' ? '#f43f5e' : '#f59e0b';
          return (
            <g key={fl.event_id} className="cursor-pointer">
              <title>{`${fl.date} · ${fl.label}\n${fl.headline}${fl.t0_t5_abn_nifty_pct != null ? `\nT0..T+5 Abn vs Nifty: ${fl.t0_t5_abn_nifty_pct >= 0 ? '+' : ''}${fl.t0_t5_abn_nifty_pct}%` : ''}`}</title>
              <line x1={x} y1={yTop + 5} x2={x} y2={H - padB} stroke={pinCol} strokeWidth="0.7" strokeDasharray="2 3" opacity="0.45" />
              <circle cx={x} cy={yTop} r="6" fill={pinCol} fillOpacity="0.22" stroke={pinCol} strokeWidth="1.2" />
              <text x={x} y={yTop + 3} textAnchor="middle" fontSize="8" fontWeight="bold" fill={pinCol} fontFamily="monospace">
                E
              </text>
            </g>
          );
        })}

        {/* X Axis Date Labels */}
        {[0, Math.floor(series.length / 3), Math.floor((2 * series.length) / 3), series.length - 1].map((idx) => (
          <text key={idx} x={getX(idx)} y={H - 8} textAnchor="middle" fontSize="9" fill="#64748b" fontFamily="monospace">
            {series[idx]?.date}
          </text>
        ))}
      </svg>
    );
  };

  const tfCounts = {
    ALL: intel.total_patterns_detected,
    '1W': (byTf['1W'] || []).length,
    '1D': (byTf['1D'] || []).length,
    '1H': (byTf['1H'] || []).length,
    '15M': (byTf['15M'] || []).length,
  };

  return (
    <div className="space-y-4">
      {/* Policy & Timeframe Guidance Header */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase text-sky-400 flex items-center gap-1.5">
            <Compass size={14} aria-hidden="true" focusable="false" />
            <span>72-Entry Chart Pattern Intelligence (v{intel.intel_version} · Multi-Timeframe · Zero ATR)</span>
          </h3>
          <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
            <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">ZERO ATR</span>
            <span className="px-2 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/35">PULLBACK DISABLED</span>
            <span className="px-2 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/35">CANDLESTICKS: CONTEXT ONLY</span>
            <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35">BEARISH: RISK WARNING ONLY</span>
          </div>
        </div>

        {intel.composed_signal && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-[11px]">
            <div className="p-2 rounded bg-[#070b12] border border-slate-800">
              <span className="text-[10px] text-slate-400 block">PATTERN ALIGNMENT</span>
              <strong className="text-sky-300">{intel.composed_signal.timeframe_alignment_summary}</strong>
            </div>
            <div className="p-2 rounded bg-[#070b12] border border-slate-800">
              <span className="text-[10px] text-slate-400 block">NEXT TIMEFRAME TO INSPECT</span>
              <strong className="text-emerald-300">{intel.composed_signal.next_timeframe_to_inspect}</strong>
            </div>
            <div className="p-2 rounded bg-[#070b12] border border-slate-800">
              <span className="text-[10px] text-slate-400 block">COVERAGE / EXPIRY (MAX 5 SESSIONS)</span>
              <strong className="text-slate-200">
                {intel.composed_signal.pattern_coverage_status} · Exp {intel.composed_signal.expires_on_date || '—'}
              </strong>
            </div>
          </div>
        )}
      </div>

      {/* Interactive Chart with Pattern Overlays + Event Pins */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
            <Layers size={13} className="text-sky-400" aria-hidden="true" focusable="false" />
            <span>Daily Adjusted Chart with Structural Overlays &amp; Official Event Pins ({flags.length})</span>
          </div>
          {dailyPatterns.length > 0 && (
            <div className="flex flex-wrap gap-1 font-mono text-[10px]">
              {dailyPatterns.slice(0, 5).map((dp) => (
                <button
                  key={dp.pattern_detection_id}
                  type="button"
                  onClick={() => setActiveOverlayId(dp.pattern_detection_id)}
                  className={`px-2 py-0.5 rounded border transition-colors ${
                    selectedOverlay?.pattern_detection_id === dp.pattern_detection_id
                      ? 'bg-sky-600/30 text-sky-200 border-sky-400 font-bold'
                      : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
                  }`}
                >
                  {dp.pattern_name}
                </button>
              ))}
            </div>
          )}
        </div>
        {renderOverlayChart()}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400">
          <span>
            {selectedOverlay
              ? `Active Overlay: ${selectedOverlay.pattern_name} (${selectedOverlay.state}) · Trigger ${fmtInr(selectedOverlay.trigger_level)} · Invalidation ${fmtInr(selectedOverlay.invalidation_level)} · Target ${fmtInr(selectedOverlay.measured_target)}`
              : 'No active 1D structural geometry overlay on current window; E pins mark official NSE corporate events.'}
          </span>
          <span>Hover any E pin for event &amp; realized T0..T+5 abnormal return</span>
        </div>
      </div>

      {/* Multi-Timeframe Pattern Cards */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
            {(['ALL', '1W', '1D', '1H', '15M'] as const).map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => setSelectedTf(tf)}
                className={`px-2.5 py-1 rounded border transition-colors ${
                  selectedTf === tf
                    ? 'bg-sky-600/25 text-sky-200 border-sky-500/50 font-bold'
                    : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
                }`}
              >
                {tf} ({tfCounts[tf]})
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1.5 text-[11px] font-mono text-slate-400 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={showAliases}
              onChange={(e) => setShowAliases(e.target.checked)}
              className="rounded bg-slate-900 border-slate-700"
            />
            <span>Show clustered overlap aliases</span>
          </label>
        </div>

        {visiblePatterns.length === 0 ? (
          <div className="p-4 rounded bg-[#070b12] border border-slate-800/80 text-xs font-mono text-slate-400">
            No confirmed or forming chart patterns detected on {selectedTf === 'ALL' ? 'any timeframe' : selectedTf} as of {intel.as_of_date} (zero fabricated patterns).
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {visiblePatterns.map((d) => {
              const hrStk = d.historical_hit_rate_stock;
              const hrUni = d.historical_hit_rate_universe;
              const isCandle = d.pattern_family === 'candlestick';
              return (
                <div
                  key={d.pattern_detection_id}
                  className={`p-3 rounded-lg bg-[#070b12] border space-y-2 ${
                    d.direction === 'BEARISH'
                      ? 'border-rose-500/35'
                      : isCandle
                        ? 'border-purple-500/30'
                        : 'border-slate-800'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-1.5 font-mono">
                    <div className="flex items-center gap-1.5">
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-sky-300 text-[10px] font-bold">{d.timeframe}</span>
                      <strong className="text-white text-xs">{d.pattern_name}</strong>
                      <span className="text-[10px] text-slate-500">#{d.source_pattern_ids.join(',')}</span>
                    </div>
                    <div className="flex flex-wrap gap-1 text-[9px]">
                      <span className={`px-1.5 py-0.5 rounded border ${familyPillClass(d.pattern_family)}`}>
                        {d.pattern_family.toUpperCase()}
                      </span>
                      <span className={`px-1.5 py-0.5 rounded border ${dirPillClass(d.direction)}`}>
                        {d.direction === 'BEARISH' ? 'BEARISH · RISK WARN' : d.direction}
                      </span>
                      <span className={`px-1.5 py-0.5 rounded border ${statePillClass(d.state)}`}>{d.state}</span>
                    </div>
                  </div>

                  {/* Policy & Score Metadata */}
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400">
                    <span>
                      Policy: <strong className={isCandle ? 'text-purple-300' : 'text-slate-200'}>{d.trade_eligibility_impact}</strong>
                    </span>
                    <span>
                      Quality: <strong className="text-white">{(d.quality_score * 100).toFixed(0)}%</strong> · Grade{' '}
                      <strong className="text-sky-300">{d.evidence_grade}</strong>
                    </span>
                  </div>

                  {/* Price Levels */}
                  {(d.trigger_level != null || d.invalidation_level != null || d.measured_target != null) && (
                    <div className="grid grid-cols-3 gap-1.5 font-mono text-[10px]">
                      <div className="p-1.5 rounded bg-[#0b111e] border border-slate-800/70">
                        <span className="text-slate-500 block">TRIGGER</span>
                        <strong className="text-sky-300">{fmtInr(d.trigger_level)}</strong>
                      </div>
                      <div className="p-1.5 rounded bg-[#0b111e] border border-slate-800/70">
                        <span className="text-slate-500 block">INVALIDATION</span>
                        <strong className="text-rose-300">{fmtInr(d.invalidation_level)}</strong>
                      </div>
                      <div className="p-1.5 rounded bg-[#0b111e] border border-slate-800/70">
                        <span className="text-slate-500 block">TARGET (REF)</span>
                        <strong className="text-emerald-300">{fmtInr(d.measured_target)}</strong>
                      </div>
                    </div>
                  )}

                  {/* Plain-English Explanation */}
                  <p className="text-[11px] text-slate-300 leading-snug">{d.explanation}</p>

                  {/* Historical 5D Empirical Hit-Rate & Baseline-Relative Edge (Stock + Universe) */}
                  {(hrStk?.n || hrUni?.n || d.baseline_excess_edge) && (
                    <div className="p-2 rounded bg-[#0b111e] border border-slate-800/80 font-mono text-[10px] space-y-1">
                      {hrStk && hrStk.n > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-2 text-slate-300">
                          <span className="flex items-center gap-1 text-emerald-300">
                            <TrendingUp size={11} aria-hidden="true" focusable="false" />
                            Same-Stock 5D (n={hrStk.n}):
                          </span>
                          <span>
                            Hit <strong>{(hrStk.hit_rate_5d * 100).toFixed(0)}%</strong> · Med{' '}
                            <strong>{hrStk.median_ret_5d_pct != null ? `${hrStk.median_ret_5d_pct >= 0 ? '+' : ''}${hrStk.median_ret_5d_pct}%` : '—'}</strong> · Tier{' '}
                            <span className="text-amber-300">{hrStk.evidence_tier}</span>
                          </span>
                        </div>
                      )}
                      {hrUni && hrUni.n > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-2 text-slate-400">
                          <span className="flex items-center gap-1">
                            <CheckCircle2 size={11} aria-hidden="true" focusable="false" />
                            Universe 5D (n={hrUni.n}):
                          </span>
                          <span>
                            Hit <strong className="text-slate-200">{(hrUni.hit_rate_5d * 100).toFixed(0)}%</strong> · Med{' '}
                            <strong className="text-slate-200">{hrUni.median_ret_5d_pct != null ? `${hrUni.median_ret_5d_pct >= 0 ? '+' : ''}${hrUni.median_ret_5d_pct}%` : '—'}</strong>
                            {hrUni.target_before_stop_rate != null && ` · Tgt>SL ${(hrUni.target_before_stop_rate * 100).toFixed(0)}%`}
                          </span>
                        </div>
                      )}
                      {d.baseline_excess_edge && d.baseline_excess_edge.deoverlapped_n > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-2 text-indigo-300 pt-1 border-t border-slate-800/70">
                          <span>Baseline-Excess 5D (de-ovlp n={d.baseline_excess_edge.deoverlapped_n}):</span>
                          <span>
                            Excess{' '}
                            <strong>
                              {d.baseline_excess_edge.excess_median_5d_pct != null
                                ? `${d.baseline_excess_edge.excess_median_5d_pct >= 0 ? '+' : ''}${d.baseline_excess_edge.excess_median_5d_pct}%`
                                : '—'}
                            </strong>{' '}
                            · OOS(n={d.baseline_excess_edge.oos_n}){' '}
                            <strong>
                              {d.baseline_excess_edge.oos_excess_median_pct != null
                                ? `${d.baseline_excess_edge.oos_excess_median_pct >= 0 ? '+' : ''}${d.baseline_excess_edge.oos_excess_median_pct}%`
                                : '—'}
                            </strong>{' '}
                            · <span className="text-amber-300">{d.baseline_excess_edge.validation_tier}</span>
                          </span>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Contradictions / Risk Warnings */}
                  {d.contradictions.length > 0 && (
                    <div className="p-1.5 rounded bg-rose-500/10 border border-rose-500/30 text-[10px] text-rose-200 flex items-start gap-1.5">
                      <ShieldAlert size={12} className="shrink-0 mt-0.5 text-rose-400" aria-hidden="true" focusable="false" />
                      <span>{d.contradictions.join(' ')}</span>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] font-mono text-slate-500 pt-1 border-t border-slate-800/70">
                    <span>Detected: {d.detected_at.slice(0, 16)}{d.confirmed_at ? ` · Confirmed: ${d.confirmed_at.slice(0, 10)}` : ''}</span>
                    {d.volume_ratio != null && <span>Rel Vol: {d.volume_ratio}x</span>}
                    {d.aliases.length > 0 && (
                      <span className="text-amber-300/90 flex items-center gap-1">
                        <AlertTriangle size={10} aria-hidden="true" focusable="false" />
                        Aliases: {d.aliases.join(', ')}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
