import React, { useMemo, useState } from 'react';
import { Activity, AlertTriangle, ChevronLeft, ChevronRight, ExternalLink, Sparkles } from 'lucide-react';
import type {
  StockEventSignatureItem,
  StockEventTimelineItem,
  StockPatternEventIntelResponse,
} from '../../types/nse-swing';

interface Props {
  intel: StockPatternEventIntelResponse | null;
  loading: boolean;
  error: string | null;
}

const fmtPct = (v: number | null | undefined, digits = 2) => {
  if (v == null || Number.isNaN(v)) return '—';
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%`;
};

const fmtRate = (v: number | null | undefined) => (v == null ? '—' : `${(v * 100).toFixed(0)}%`);

const prettyKey = (k: string) =>
  k
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());

const tierBadgeClass = (tier: string) => {
  switch (tier) {
    case 'VALIDATED':
      return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
    case 'ELIGIBLE_FOR_VALIDATION':
      return 'bg-sky-500/20 text-sky-300 border-sky-500/40';
    case 'EXPLORATORY':
      return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
    default:
      return 'bg-slate-800 text-slate-300 border-slate-700';
  }
};

const signalBadgeClass = (sig: string) => {
  if (sig.includes('POSITIVE') || sig === 'POST_EVENT_CONTINUATION' || sig === 'EVENT_GAP_HOLD') {
    return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35';
  }
  if (sig.includes('NEGATIVE') || sig === 'EVENT_GAP_FADE' || sig === 'EVENT_CLUSTER_OR_OVERLAP_RISK') {
    return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
  }
  return 'bg-slate-800/80 text-slate-300 border-slate-700';
};

export const HistoricalEventReactionsPanel: React.FC<Props> = ({ intel, loading, error }) => {
  const [selectedEventKey, setSelectedEventKey] = useState<string | null>(null);
  const [groupFilter, setGroupFilter] = useState<string>('ALL');
  const [page, setPage] = useState(1);
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null);
  const pageSize = 8;

  const seriesMap = intel?.event_aligned_series || {};
  const availableKeys = useMemo(() => {
    const keys = Object.keys(seriesMap);
    return keys.sort((a, b) => (seriesMap[b]?.instance_count || 0) - (seriesMap[a]?.instance_count || 0));
  }, [seriesMap]);

  const activeKey = useMemo(() => {
    if (selectedEventKey && seriesMap[selectedEventKey]) return selectedEventKey;
    if (seriesMap['all_quarterly_financial_results']) return 'all_quarterly_financial_results';
    return availableKeys[0] || null;
  }, [selectedEventKey, seriesMap, availableKeys]);

  const timeline = intel?.events_timeline || [];
  const groups = useMemo(() => {
    const set = new Set<string>();
    timeline.forEach((e) => set.add(e.source_event_group));
    return ['ALL', ...Array.from(set).sort()];
  }, [timeline]);

  const filteredEvents = useMemo(() => {
    if (groupFilter === 'ALL') return timeline;
    return timeline.filter((e) => e.source_event_group === groupFilter);
  }, [timeline, groupFilter]);

  const totalPages = Math.max(1, Math.ceil(filteredEvents.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pageRows = filteredEvents.slice((safePage - 1) * pageSize, safePage * pageSize);

  if (loading) {
    return (
      <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800 text-xs font-mono text-slate-400">
        Loading 412-event historical event-reaction studies &amp; signatures…
      </div>
    );
  }
  if (error || !intel) {
    return (
      <div className="p-4 rounded-lg bg-rose-500/10 border border-rose-500/30 text-xs font-mono text-rose-200">
        Historical event reactions unavailable: {error || 'No intelligence payload returned.'}
      </div>
    );
  }

  const sameStockSigs = intel.same_stock_signatures || [];
  const upcomingEvents = intel.upcoming_events || [];
  const condSigs = intel.conditional_universe_signatures || [];
  const cov412 = intel.event_coverage_412_summary?.ingestion_status_counts || {};
  const obsTypes412 = cov412['SUPPORTED_AND_OBSERVED'] ?? 0;
  const sectorMap = new Map<string, StockEventSignatureItem>();
  (intel.sector_priors || []).forEach((s) => sectorMap.set(s.canonical_event_key, s));
  const univMap = new Map<string, StockEventSignatureItem>();
  (intel.universe_priors || []).forEach((s) => univMap.set(s.canonical_event_key, s));

  const renderEventAlignedChart = () => {
    if (!activeKey || !seriesMap[activeKey]) {
      return (
        <div className="p-4 rounded bg-[#070b12] border border-slate-800 text-xs font-mono text-slate-400">
          No multi-session T-5..T+5 event curves available for {intel.symbol}.
        </div>
      );
    }
    const bundle = seriesMap[activeKey];
    const W = 860;
    const H = 220;
    const padL = 56;
    const padR = 24;
    const padT = 18;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const allVals: number[] = [0];
    bundle.instances.forEach((inst) => inst.points.forEach((p) => allVals.push(p.cum_ret_pct)));
    bundle.median_curve.forEach((m) => allVals.push(m.median_cum_ret_pct));

    const rawMin = Math.min(...allVals);
    const rawMax = Math.max(...allVals);
    const padVal = Math.max(1.0, (rawMax - rawMin) * 0.12);
    const minV = rawMin - padVal;
    const maxV = rawMax + padVal;
    const spanV = Math.max(0.5, maxV - minV);

    const getX = (off: number) => padL + ((off + 5) / 10) * plotW;
    const getY = (val: number) => padT + (1 - (val - minV) / spanV) * plotH;
    const zeroY = getY(0);
    const t0X = getX(0);

    const medPath = bundle.median_curve
      .map((m) => `${getX(m.offset).toFixed(1)},${getY(m.median_cum_ret_pct).toFixed(1)}`)
      .join(' ');

    return (
      <div className="space-y-2">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-52 bg-[#070b12] rounded border border-slate-800">
          {/* Y-axis Grid */}
          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = padT + t * plotH;
            const v = maxV - t * spanV;
            return (
              <g key={t}>
                <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="#1e293b" strokeWidth="0.7" />
                <text x={padL - 5} y={y + 3} textAnchor="end" fontSize="9" fill="#64748b" fontFamily="monospace">
                  {v >= 0 ? '+' : ''}{v.toFixed(1)}%
                </text>
              </g>
            );
          })}

          {/* Zero baseline */}
          <line x1={padL} y1={zeroY} x2={W - padR} y2={zeroY} stroke="#475569" strokeWidth="1" strokeDasharray="3 3" />

          {/* T0 Event Vertical Axis */}
          <line x1={t0X} y1={padT} x2={t0X} y2={H - padB} stroke="#f59e0b" strokeWidth="1.3" strokeDasharray="4 3" />
          <text x={t0X + 4} y={padT + 10} fontSize="9" fill="#fbbf24" fontFamily="monospace" fontWeight="bold">
            T0 (Event Session)
          </text>

          {/* Historical Event Curves */}
          {bundle.instances.map((inst) => {
            const isLatest = inst.event_id === bundle.latest_event_id;
            const ptsStr = inst.points
              .map((p) => `${getX(p.offset).toFixed(1)},${getY(p.cum_ret_pct).toFixed(1)}`)
              .join(' ');
            return (
              <g key={inst.event_id}>
                <polyline
                  points={ptsStr}
                  fill="none"
                  stroke={isLatest ? '#f59e0b' : '#64748b'}
                  strokeWidth={isLatest ? '2.2' : '1.1'}
                  strokeOpacity={isLatest ? '0.95' : '0.45'}
                >
                  <title>{`${inst.reaction_session_date} · ${inst.headline}\nT0..T+5 Stock: ${fmtPct(inst.t0_t5_return_pct)} | Abn vs Nifty: ${fmtPct(inst.t0_t5_abn_nifty_pct)} | ${inst.archetype}`}</title>
                </polyline>
              </g>
            );
          })}

          {/* Bold Median Curve */}
          {bundle.median_curve.length >= 2 && (
            <polyline points={medPath} fill="none" stroke="#38bdf8" strokeWidth="2.8" strokeLinejoin="round" />
          )}
          {bundle.median_curve.map((m) => (
            <circle key={m.offset} cx={getX(m.offset)} cy={getY(m.median_cum_ret_pct)} r="2.8" fill="#38bdf8" />
          ))}

          {/* X-axis Session Offsets T-5 .. T+5 */}
          {[-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5].map((off) => (
            <text
              key={off}
              x={getX(off)}
              y={H - 9}
              textAnchor="middle"
              fontSize="9"
              fill={off === 0 ? '#fbbf24' : '#94a3b8'}
              fontWeight={off === 0 ? 'bold' : 'normal'}
              fontFamily="monospace"
            >
              {off < 0 ? `T${off}` : off === 0 ? 'T0' : `T+${off}`}
            </text>
          ))}
        </svg>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400">
          <div className="flex flex-wrap items-center gap-3">
            <span className="flex items-center gap-1.5">
              <span className="inline-block w-3 h-0.5 bg-sky-400" />
              Median Path ({bundle.instance_count} events)
            </span>
            <span className="flex items-center gap-1.5">
              <span className="inline-block w-3 h-0.5 bg-amber-400" />
              Latest Event ({bundle.instances[bundle.instances.length - 1]?.reaction_session_date})
            </span>
            <span className="flex items-center gap-1.5">
              <span className="inline-block w-3 h-0.5 bg-slate-500" />
              Prior Historical Instances
            </span>
          </div>
          <span>Cumulative adjusted return from T-1 close (%)</span>
        </div>
      </div>
    );
  };

  return (
    <div className="space-y-4">
      {/* Honest Statistical Policy Notice & 412-Type Honest Coverage Strip */}
      <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-500/30 text-[11px] text-amber-200 space-y-1.5">
        <div className="flex items-start gap-2">
          <AlertTriangle size={14} className="shrink-0 mt-0.5 text-amber-400" aria-hidden="true" focusable="false" />
          <div>
            <strong>Descriptive Historical Event-Response Intelligence (TSR Dividend-Inclusive · Conservative T0 Timing):</strong>{' '}
            Cash dividends add cash payout per share back into Total Shareholder Return (TSR); date-only announcements use conservative T+1 alignment (zero pre-public look-ahead); unadjusted demerger/rights entitlements are excluded from economic validation. Broker consensus remains <code>SURPRISE_NOT_EVALUABLE</code> (official NSE XBRL YoY/QoQ growth proxy shown separately); BSE filings are <code>NOT_CONFIGURED</code>.
          </div>
        </div>
        {obsTypes412 > 0 && (
          <div className="flex flex-wrap gap-2 font-mono text-[10px] pl-5 text-slate-200">
            <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">
              Observed: {obsTypes412} / 412 event types
            </span>
            <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
              Supported (0 observed): {cov412['SUPPORTED_NOT_OBSERVED_IN_WINDOW'] ?? 0}
            </span>
            <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35">
              Source Unconfigured: {cov412['SOURCE_UNAVAILABLE_NOT_CONFIGURED'] ?? 0}
            </span>
          </div>
        )}
      </div>

      {/* Upcoming Forward Event Calendar Strip (if stock has scheduled future events) */}
      {upcomingEvents.length > 0 && (
        <div className="p-3 rounded-lg bg-sky-500/10 border border-sky-500/35 space-y-1.5">
          <div className="text-[11px] font-mono font-bold uppercase text-sky-300">
            Upcoming Forward Scheduled Events ({upcomingEvents.length} after {intel.as_of_date})
          </div>
          <div className="space-y-1 font-mono text-[11px]">
            {upcomingEvents.slice(0, 5).map((ue) => (
              <div key={ue.event_id} className="flex flex-wrap items-center justify-between gap-2 text-slate-200">
                <span>
                  <strong className="text-sky-300">{ue.reaction_session_date}</strong> · {ue.headline}
                </span>
                <span className="text-[10px] text-amber-300">{ue.event_status}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 1. Same-Stock Historical Event Signatures */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase text-sky-400 flex items-center gap-1.5">
            <Activity size={13} aria-hidden="true" focusable="false" />
            <span>Same-Stock Learned Event Signatures ({sameStockSigs.length}) · Benchmark {intel.sector_benchmark_id}</span>
          </h3>
          <span className="text-[10px] font-mono text-slate-400">
            Click a signature to load its T-5..T+5 overlay chart
          </span>
        </div>

        {sameStockSigs.length === 0 ? (
          <div className="p-3 rounded bg-[#070b12] border border-slate-800 text-xs font-mono text-slate-400">
            No completed T0..T+5 historical events recorded for {intel.symbol} yet (NOT_EVALUABLE).
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            {sameStockSigs.slice(0, 8).map((s) => {
              const secPrior = sectorMap.get(s.canonical_event_key);
              const uniPrior = univMap.get(s.canonical_event_key);
              const isSelected = activeKey === s.canonical_event_key;
              return (
                <button
                  key={s.signature_id}
                  type="button"
                  onClick={() => {
                    if (seriesMap[s.canonical_event_key]) setSelectedEventKey(s.canonical_event_key);
                  }}
                  className={`flex flex-col items-stretch w-full text-left p-3 rounded-lg bg-[#070b12] border transition-colors gap-2 ${
                    isSelected ? 'border-sky-500/70 ring-1 ring-sky-500/30' : 'border-slate-800 hover:border-slate-700'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-1.5 font-mono">
                    <div>
                      <strong className="text-white text-xs">{prettyKey(s.canonical_event_key)}</strong>
                      <span className="text-[10px] text-slate-500 block">{s.source_event_group}</span>
                    </div>
                    <span className={`text-[9px] px-1.5 py-0.5 rounded border ${tierBadgeClass(s.evidence_tier)}`}>
                      {s.evidence_tier} · n={s.sample_n}
                    </span>
                  </div>

                  <div className="flex flex-wrap gap-1.5 font-mono text-[9px]">
                    <span className={`px-1.5 py-0.5 rounded border ${signalBadgeClass(s.signal_classification)}`}>
                      {s.signal_classification}
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-slate-800/80 text-slate-300 border border-slate-700">
                      Clean {s.clean_non_overlap_n}/{s.sample_n} · +{s.positive_count}/-{s.negative_count}/={s.flat_count}
                    </span>
                  </div>

                  <div className="grid grid-cols-3 gap-1.5 font-mono text-[10px]">
                    <div className="p-1.5 rounded bg-[#0b111e]">
                      <span className="text-slate-500 block">MED ABN (T0..T+5)</span>
                      <strong className={(s.median_abn_nifty_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                        {fmtPct(s.median_abn_nifty_pct)}
                      </strong>
                      <span className="text-[9px] text-slate-500 block">Raw {fmtPct(s.median_return_pct)}</span>
                    </div>
                    <div className="p-1.5 rounded bg-[#0b111e]">
                      <span className="text-slate-500 block">HIT RATE (95% CI)</span>
                      <strong className="text-sky-300">{fmtRate(s.hit_rate)}</strong>
                      <span className="text-[9px] text-slate-500 block">
                        [{fmtRate(s.wilson_ci_low)}–{fmtRate(s.wilson_ci_high)}]
                      </span>
                    </div>
                    <div className="p-1.5 rounded bg-[#0b111e]">
                      <span className="text-slate-500 block">EB SHRUNK / MAE</span>
                      <strong className="text-indigo-300">{fmtPct(s.shrunk_abn_return_pct)}</strong>
                      <span className="text-[9px] text-rose-300/90 block">MAE {fmtPct(s.worst_mae_pct)}</span>
                    </div>
                  </div>

                  <div className="text-[10px] font-mono text-slate-400 flex flex-wrap items-center justify-between gap-1 pt-1 border-t border-slate-800/70">
                    <span>
                      Shrinkage w={s.shrinkage_weight_stock != null ? `${(s.shrinkage_weight_stock * 100).toFixed(0)}%` : '—'}
                      {secPrior ? ` · Sec(n=${secPrior.sample_n}) ${fmtPct(secPrior.median_abn_nifty_pct)}` : ''}
                      {!secPrior && uniPrior ? ` · Univ(n=${uniPrior.sample_n}) ${fmtPct(uniPrior.median_abn_nifty_pct)}` : ''}
                    </span>
                    <span>
                      VolExp {fmtRate(s.vol_expansion_rate)} · OOS n={s.oos_sample_n} ({fmtPct(s.oos_median_abn_pct)})
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* 2. Event-Aligned T-5..T+5 SVG Overlay Chart */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase text-indigo-300">
            Event-Aligned T-5..T+5 Reaction Overlay Chart
          </h3>
          {availableKeys.length > 0 && (
            <select
              value={activeKey || ''}
              onChange={(e) => setSelectedEventKey(e.target.value)}
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-[11px] font-mono text-slate-200"
            >
              {availableKeys.map((k) => (
                <option key={k} value={k}>
                  {prettyKey(k)} ({seriesMap[k]?.instance_count || 0} events)
                </option>
              ))}
            </select>
          )}
        </div>
        {renderEventAlignedChart()}
      </div>

      {/* 3. Paginated Historical Same-Stock Events Table (with official NSE links & expandable T-5..T+5 sessions) */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase text-sky-400">
            Historical Official Events &amp; Window Studies ({filteredEvents.length})
          </h3>
          <div className="flex items-center gap-2 font-mono text-[11px]">
            <select
              value={groupFilter}
              onChange={(e) => {
                setGroupFilter(e.target.value);
                setPage(1);
              }}
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
            >
              {groups.map((g) => (
                <option key={g} value={g}>
                  {g === 'ALL' ? 'All Event Groups' : g}
                </option>
              ))}
            </select>
            <div className="flex items-center gap-1">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="p-1 rounded bg-[#070b12] border border-slate-800 disabled:opacity-40 text-slate-300"
                aria-label="Previous page"
              >
                <ChevronLeft size={13} />
              </button>
              <span className="text-slate-400 px-1">
                {safePage}/{totalPages}
              </span>
              <button
                type="button"
                disabled={safePage >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="p-1 rounded bg-[#070b12] border border-slate-800 disabled:opacity-40 text-slate-300"
                aria-label="Next page"
              >
                <ChevronRight size={13} />
              </button>
            </div>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-[11px] font-mono">
            <thead>
              <tr className="text-slate-400 border-b border-slate-800 text-left">
                <th className="py-1.5 px-1.5">T0 Session</th>
                <th className="py-1.5 px-1.5">Event (412-Cat) &amp; Source</th>
                <th className="py-1.5 px-1.5 text-right">Pre T-5..T-1</th>
                <th className="py-1.5 px-1.5 text-right">Day 0 Gap/Ret</th>
                <th className="py-1.5 px-1.5 text-right">T0..T+5 Stock</th>
                <th className="py-1.5 px-1.5 text-right">T0..T+5 Abn</th>
                <th className="py-1.5 px-1.5 text-right">RVol</th>
                <th className="py-1.5 px-1.5">Archetype</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {pageRows.map((ev: StockEventTimelineItem) => {
                const st = ev.study;
                const isExp = expandedEventId === ev.event_id;
                return (
                  <React.Fragment key={ev.event_id}>
                    <tr
                      onClick={() => setExpandedEventId(isExp ? null : ev.event_id)}
                      className="hover:bg-slate-800/35 cursor-pointer"
                    >
                      <td className="py-1.5 px-1.5 whitespace-nowrap">
                        <div className="text-white font-bold">{ev.reaction_session_date}</div>
                        <div className="text-[9px] text-slate-500">
                          Ann {ev.announcement_date}
                          {ev.ex_date ? ` · Ex ${ev.ex_date}` : ''}
                        </div>
                      </td>
                      <td className="py-1.5 px-1.5 max-w-xs">
                        <div className="font-sans text-slate-200 truncate" title={ev.headline}>
                          {ev.headline}
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 text-[9px] text-slate-400">
                          <span>ID #{ev.source_event_id} · {prettyKey(ev.canonical_event_key)}</span>
                          {ev.study?.return_basis === 'TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE' && (
                            <span className="px-1 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">TSR +₹{ev.cash_dividend_per_share}</span>
                          )}
                          {ev.study?.return_basis === 'ENTITLEMENT_UNADJUSTED_EXCLUDED' && (
                            <span className="px-1 rounded bg-amber-500/20 text-amber-300 border border-amber-500/35">UNADJ_EXCL</span>
                          )}
                          {ev.proxy_surprise_tier && ev.proxy_surprise_tier.startsWith('PROXY_') && (
                            <span className="px-1 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/35">{ev.proxy_surprise_tier.replace('PROXY_', '')}</span>
                          )}
                          {ev.timing_precision === 'DATE_ONLY_CONSERVATIVE' && (
                            <span className="px-1 rounded bg-slate-800 text-slate-300 border border-slate-700">T+1 CONS</span>
                          )}
                          {ev.overlap_flag && (
                            <span className="px-1 rounded bg-rose-500/20 text-rose-300 border border-rose-500/35">OVERLAP</span>
                          )}
                          {ev.primary_source_url && (
                            <a
                              href={ev.primary_source_url}
                              target="_blank"
                              rel="noreferrer"
                              onClick={(e) => e.stopPropagation()}
                              className="text-sky-400 hover:underline inline-flex items-center gap-0.5"
                            >
                              NSE Filing <ExternalLink size={9} />
                            </a>
                          )}
                        </div>
                      </td>
                      <td className="py-1.5 px-1.5 text-right text-slate-300">{fmtPct(st?.pre_run_t5_t1_pct)}</td>
                      <td className="py-1.5 px-1.5 text-right text-slate-300">
                        {fmtPct(st?.day0_gap_pct, 1)} /{' '}
                        <span className={(st?.day0_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                          {fmtPct(st?.day0_return_pct, 1)}
                        </span>
                      </td>
                      <td className={`py-1.5 px-1.5 text-right font-bold ${(st?.t0_t5_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                        {st?.study_status === 'PENDING_FUTURE_SESSIONS' ? 'PENDING' : fmtPct(st?.t0_t5_return_pct)}
                      </td>
                      <td className={`py-1.5 px-1.5 text-right font-bold ${(st?.t0_t5_abn_nifty_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-300'}`}>
                        {st?.study_status === 'PENDING_FUTURE_SESSIONS' ? 'PENDING' : fmtPct(st?.t0_t5_abn_nifty_pct)}
                      </td>
                      <td className="py-1.5 px-1.5 text-right text-slate-300">
                        {st?.day0_rel_vol_20d != null ? `${st.day0_rel_vol_20d.toFixed(1)}x` : '—'}
                      </td>
                      <td className="py-1.5 px-1.5 text-[10px] text-slate-300">{st?.reaction_archetype || '—'}</td>
                    </tr>
                    {isExp && st && st.sessions.length > 0 && (
                      <tr className="bg-[#070b12]">
                        <td colSpan={8} className="p-2.5">
                          <div className="text-[10px] text-sky-300 mb-1.5 font-bold">
                            Session-by-Session T-5..T+5 Study ({intel.symbol} · {ev.reaction_session_date} · Regime {st.market_regime} · MFE {fmtPct(st.mfe_t5_pct)} / MAE {fmtPct(st.mae_t5_pct)})
                          </div>
                          <div className="grid grid-cols-3 md:grid-cols-11 gap-1 text-[9px]">
                            {st.sessions.map((s) => (
                              <div
                                key={s.label}
                                className={`p-1.5 rounded border ${
                                  s.offset === 0
                                    ? 'bg-amber-500/10 border-amber-500/40'
                                    : 'bg-[#0b111e] border-slate-800/80'
                                }`}
                              >
                                <div className="font-bold text-slate-200">{s.label}</div>
                                <div className="text-slate-500">{s.trade_date?.slice(5) || '—'}</div>
                                {s.status === 'AVAILABLE' ? (
                                  <>
                                    <div className={(s.adj_return_pct ?? 0) >= 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                                      {fmtPct(s.adj_return_pct, 1)}
                                    </div>
                                    <div className="text-slate-400">Abn {fmtPct(s.abn_nifty_pct, 1)}</div>
                                  </>
                                ) : (
                                  <div className="text-amber-300">{s.status === 'PENDING_FUTURE_SESSION' ? 'PENDING' : '—'}</div>
                                )}
                              </div>
                            ))}
                          </div>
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

      {/* 3b. Conditional Event-Response Discoveries (Proxy Growth, Pre-Run-Up, Volume Surge, Regime) */}
      {condSigs.length > 0 && (
        <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-bold uppercase text-emerald-300">
              Universe Conditional Event-Response Slices (Growth Proxy, Pre-Run-Up, Volume &amp; Regime)
            </h3>
            <span className="text-[10px] font-mono text-slate-400">De-nested BH-FDR · OOS n &gt;= 10 &amp; &gt;= 0.40% after costs for VALIDATED</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-[10px]">
            {condSigs.slice(0, 6).map((cs) => (
              <div key={cs.signature_id} className="p-2 rounded bg-[#070b12] border border-slate-800 space-y-1">
                <div className="flex items-center justify-between gap-1">
                  <strong className="text-white truncate">{prettyKey(cs.canonical_event_key)}</strong>
                  <span className={`text-[9px] px-1.5 py-0.5 rounded border ${tierBadgeClass(cs.evidence_tier)}`}>{cs.evidence_tier}</span>
                </div>
                <div className="text-[9px] text-indigo-300">{cs.condition_bucket} · n={cs.sample_n} (OOS n={cs.oos_sample_n})</div>
                <div className="flex items-center justify-between">
                  <span className={(cs.median_abn_nifty_pct ?? 0) >= 0 ? 'text-emerald-300 font-bold' : 'text-rose-300 font-bold'}>
                    Med Abn {fmtPct(cs.median_abn_nifty_pct)}
                  </span>
                  <span className="text-slate-400">OOS {fmtPct(cs.oos_median_abn_pct)} · Hit {fmtRate(cs.hit_rate)}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 4. Zero-Leakage T0 -> T+1..T+5 Adaptive Unsupervised Motifs */}
      {(intel.adaptive_motifs || []).length > 0 && (
        <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-bold uppercase text-purple-300 flex items-center gap-1.5">
              <Sparkles size={13} aria-hidden="true" focusable="false" />
              <span>Zero-Leakage T0-State → Future (T+1..T+5) Adaptive Motifs (OOS Holdout Tested)</span>
            </h3>
            <span className="text-[10px] font-mono text-slate-400">Strictly T0 features only · Predicts disjoint T+1..T+5 · Never alters 100-pt weights</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 font-mono text-[10px]">
            {intel.adaptive_motifs.map((m) => (
              <div key={m.candidate_key} className="p-2.5 rounded bg-[#070b12] border border-slate-800 space-y-1.5">
                <div className="flex items-center justify-between gap-1">
                  <strong className="text-white text-[11px]">{m.motif_label}</strong>
                  <span className={`text-[9px] px-1.5 py-0.5 rounded border ${tierBadgeClass(m.promotion_status)}`}>
                    {m.promotion_status}
                  </span>
                </div>
                <p className="font-sans text-[11px] text-slate-400 leading-snug">{m.description}</p>
                <div className="grid grid-cols-2 gap-1.5 pt-1 border-t border-slate-800/80">
                  <div>
                    <span className="text-slate-500 block">TRAIN (n={m.train_sample_n})</span>
                    <strong className={(m.train_median_t5_abn_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                      Med {fmtPct(m.train_median_t5_abn_pct)} · Hit {fmtRate(m.train_hit_rate)}
                    </strong>
                  </div>
                  <div>
                    <span className="text-slate-500 block">OOS HOLDOUT (n={m.oos_sample_n})</span>
                    <strong className={(m.oos_median_t5_abn_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-300'}>
                      Med {fmtPct(m.oos_median_t5_abn_pct)} · Hit {fmtRate(m.oos_hit_rate)}
                    </strong>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
