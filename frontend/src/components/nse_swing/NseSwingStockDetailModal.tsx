import React, { useEffect, useState } from 'react';
import {
  BarChart2,
  BookmarkPlus,
  Briefcase,
  CheckCircle2,
  Clock,
  Download,
  FileText,
  Layers,
  ShieldAlert,
  TrendingUp,
} from 'lucide-react';
import {
  STOCK_INTEL_SCHEMA_VERSION,
  addWorkspaceWatchlist,
  createWorkspaceHolding,
  getStockMultiRangeChart,
  getStockPatternEventIntel,
} from '../../lib/nse-swing-api';
import type {
  ChartRangeKey,
  FiveSessionActivityRow,
  NseSwingStockDetailResponse,
  StockEventTimelineItem,
  StockMultiRangeChartResponse,
  StockPatternEventIntelResponse,
  TwelveMethodEntry,
  TwoWeekActivityBlock,
  TwoWeekActivityInsight,
} from '../../types/nse-swing';
import { PatternIntelligencePanel } from './PatternIntelligencePanel';
import { HistoricalEventReactionsPanel } from './HistoricalEventReactionsPanel';

interface Props {
  detail: NseSwingStockDetailResponse;
  onClose: () => void;
  onEnterPaper?: (planId: string) => void;
  onWorkspaceMutated?: () => void;
}

type ModalTab = 'overview' | 'methods' | 'patterns' | 'levels' | 'news' | 'event_reactions' | 'rules';

const fmtInr = (v: number | null | undefined) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const escHtml = (v: unknown) =>
  String(v ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

const escCsv = (v: unknown) => {
  const s = String(v ?? '');
  if (/[",\r\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
};

const dayNameFromIso = (iso: string): string => {
  const parts = iso.split('-').map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return '—';
  const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][dt.getUTCDay()] || '—';
};

const pearsonCorrClient = (xs: number[], ys: number[]): number | null => {
  if (xs.length !== ys.length || xs.length < 3) return null;
  const n = xs.length;
  const mx = xs.reduce((a, b) => a + b, 0) / n;
  const my = ys.reduce((a, b) => a + b, 0) / n;
  let num = 0;
  let dx = 0;
  let dy = 0;
  for (let i = 0; i < n; i++) {
    const vx = xs[i] - mx;
    const vy = ys[i] - my;
    num += vx * vy;
    dx += vx * vx;
    dy += vy * vy;
  }
  const denom = Math.sqrt(dx * dy);
  return denom <= 1e-12 ? null : num / denom;
};

const buildClientTwoWeekFallback = (
  candles: Array<{ time: string; open: number; high: number; low: number; close: number; volume: number }>,
  fiveRows: FiveSessionActivityRow[],
  eventsTimeline?: StockEventTimelineItem[],
): TwoWeekActivityBlock => {
  if (!candles || candles.length === 0) return { sessions_evaluated: fiveRows.length, rows: fiveRows };
  const fiveByDate = new Map<string, FiveSessionActivityRow>();
  fiveRows.forEach((r) => fiveByDate.set(r.trade_date, r));
  const evByDate = new Map<string, Array<{ canonical_event_key: string; headline: string; source_event_group?: string }>>();
  (eventsTimeline || []).forEach((ev) => {
    const d = ev.reaction_session_date || ev.announcement_date;
    if (!d) return;
    const arr = evByDate.get(d) || [];
    arr.push({
      canonical_event_key: ev.canonical_event_key,
      headline: ev.headline,
      source_event_group: ev.source_event_group,
    });
    evByDate.set(d, arr);
  });

  const windowCount = Math.min(10, candles.length);
  const startIdx = candles.length - windowCount;
  const baseClose = startIdx > 0 ? candles[startIdx - 1].close : candles[startIdx].open;
  const rows: FiveSessionActivityRow[] = [];

  for (let i = startIdx; i < candles.length; i++) {
    const c = candles[i];
    const prev = i > 0 ? candles[i - 1] : null;
    const absChg = prev ? Number((c.close - prev.close).toFixed(2)) : null;
    const pct = prev && prev.close > 0 ? ((c.close - prev.close) / prev.close) * 100 : 0;
    const cumPct = baseClose > 0 ? ((c.close - baseClose) / baseClose) * 100 : 0;
    const priorSlice = candles.slice(Math.max(0, i - 20), i);
    const priorAvgVol = priorSlice.length > 0 ? priorSlice.reduce((s, b) => s + (b.volume || 0), 0) / priorSlice.length : null;
    const rvol = priorAvgVol && priorAvgVol > 0 ? c.volume / priorAvgVol : null;
    const fRow = fiveByDate.get(c.time);
    const evs = evByDate.get(c.time) || [];
    const dir = pct > 0.05 ? 'Advance' : pct < -0.05 ? 'Pullback' : 'Flat';
    const interp = fRow?.interpretation || (rvol != null ? `${dir} on ${rvol.toFixed(2)}x vol` : dir);

    rows.push({
      trade_date: c.time,
      day_of_week: dayNameFromIso(c.time),
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
      abs_change: absChg,
      pct_change: Number(pct.toFixed(2)),
      cum_return_from_start_pct: Number(cumPct.toFixed(2)),
      volume: c.volume,
      prior_20d_avg_volume: priorAvgVol ? Math.round(priorAvgVol) : null,
      relative_volume: rvol != null ? Number(rvol.toFixed(2)) : null,
      turnover_inr: Math.round(c.close * c.volume),
      deliverable_quantity: fRow?.deliverable_quantity ?? null,
      delivery_pct: fRow?.delivery_pct ?? null,
      own_20d_delivery_median_pct: fRow?.own_20d_delivery_median_pct ?? null,
      delivery_expansion_ratio: fRow?.delivery_expansion_ratio ?? null,
      delivery_status: fRow?.delivery_status ?? (fRow?.delivery_pct != null ? 'AVAILABLE' : 'NOT_EVALUABLE'),
      events_on_date: evs,
      interpretation: interp,
    });
  }

  const compounded = baseClose > 0 ? ((rows[rows.length - 1].close - baseClose) / baseClose) * 100 : 0;
  const base5 = rows.length >= 6 ? rows[rows.length - 6].close : baseClose;
  const compounded5 = base5 > 0 ? ((rows[rows.length - 1].close - base5) / base5) * 100 : 0;
  const upDays = rows.filter((r) => (r.pct_change ?? 0) > 0.05);
  const dnDays = rows.filter((r) => (r.pct_change ?? 0) < -0.05);
  const flatDays = rows.length - upDays.length - dnDays.length;
  const xs = rows.filter((r) => r.pct_change != null && r.relative_volume != null).map((r) => r.pct_change!);
  const ys = rows.filter((r) => r.pct_change != null && r.relative_volume != null).map((r) => r.relative_volume!);
  const pvCorr = pearsonCorrClient(xs, ys);
  const avgUpVol = upDays.filter((r) => r.relative_volume != null).length
    ? upDays.filter((r) => r.relative_volume != null).reduce((s, r) => s + r.relative_volume!, 0) / upDays.filter((r) => r.relative_volume != null).length
    : null;
  const avgDnVol = dnDays.filter((r) => r.relative_volume != null).length
    ? dnDays.filter((r) => r.relative_volume != null).reduce((s, r) => s + r.relative_volume!, 0) / dnDays.filter((r) => r.relative_volume != null).length
    : null;
  const hiVolUp = upDays.filter((r) => (r.relative_volume ?? 0) >= 1.5).length;
  const hiVolDn = dnDays.filter((r) => (r.relative_volume ?? 0) >= 1.5).length;
  const rangeLow = Math.min(...rows.map((r) => r.low));
  const rangeHigh = Math.max(...rows.map((r) => r.high));
  const rangePct = rangeLow > 0 ? ((rangeHigh - rangeLow) / rangeLow) * 100 : 0;
  const cumVol = rows.reduce((s, r) => s + r.volume, 0);
  const avgDailyVol = Math.round(cumVol / rows.length);
  const rvolVals = rows.filter((r) => r.relative_volume != null).map((r) => r.relative_volume!);
  const avgRvol = rvolVals.length ? Number((rvolVals.reduce((a, b) => a + b, 0) / rvolVals.length).toFixed(2)) : null;
  const delivAvail = rows.filter((r) => r.delivery_pct != null);
  const avgDeliv = delivAvail.length ? Number((delivAvail.reduce((s, r) => s + r.delivery_pct!, 0) / delivAvail.length).toFixed(1)) : null;
  const evSessions = rows.filter((r) => (r.events_on_date?.length ?? 0) > 0);

  let relation = 'MIXED_VOLUME_CONVICTIONS';
  let stance = 'NEUTRAL_RANGE';
  let headline = `Sideways 2-week tape (${compounded >= 0 ? '+' : ''}${compounded.toFixed(2)}% over ${rows.length} sessions).`;
  if (compounded >= 2.0 && ((pvCorr ?? 0) >= 0.25 || (avgUpVol != null && avgDnVol != null && avgUpVol > avgDnVol * 1.15))) {
    relation = 'ACCUMULATION_BACKED';
    stance = compounded >= 10 ? 'EXTENDED_NO_CHASE' : 'CONSTRUCTIVE_WATCH';
    headline = `${compounded >= 10 ? 'Extended' : 'Constructive'} 2-week accumulation (+${compounded.toFixed(2)}%) backed by higher up-day volume${pvCorr != null ? ` (r=${pvCorr >= 0 ? '+' : ''}${pvCorr.toFixed(2)})` : ''}.`;
  } else if (compounded <= -2.0 && ((pvCorr ?? 0) <= -0.2 || hiVolDn > hiVolUp)) {
    relation = 'DISTRIBUTION_PRESSURE';
    stance = 'DISTRIBUTION_CAUTION';
    headline = `2-week selling pressure (${compounded.toFixed(2)}%) with heavier volume on down sessions.`;
  } else if (compounded >= 2.0) {
    relation = 'LOW_VOLUME_DRIFT';
    stance = 'NEUTRAL_WATCH';
    headline = `2-week price gain (+${compounded.toFixed(2)}%) without strong volume surge confirmation.`;
  }

  const insight: TwoWeekActivityInsight = {
    risk_stance: stance,
    headline,
    price_volume_corr_r: pvCorr != null ? Number(pvCorr.toFixed(2)) : null,
    price_volume_relation: relation,
    price_delivery_corr_r: null,
    up_day_avg_rvol: avgUpVol != null ? Number(avgUpVol.toFixed(2)) : null,
    down_day_avg_rvol: avgDnVol != null ? Number(avgDnVol.toFixed(2)) : null,
    up_day_avg_delivery_pct: null,
    down_day_avg_delivery_pct: null,
    event_sessions_count: evSessions.length,
    event_catalyst_linkage: evSessions.length > 0
      ? `${evSessions.length} session(s) had NSE filings/events inside the last 2 weeks (${evSessions.map((r) => `${r.trade_date} ${r.day_of_week}`).join(', ')}).`
      : 'No official NSE corporate announcements fell inside this 2-week window (price move is primarily technical / flow-driven).',
    why_its_happening: `Over the last ${rows.length} NSE business days, the stock moved ${compounded >= 0 ? '+' : ''}${compounded.toFixed(2)}% across ${upDays.length} green, ${dnDays.length} red, and ${flatDays} flat sessions (range ₹${rangeLow.toFixed(2)}–₹${rangeHigh.toFixed(2)}). ${pvCorr != null ? `Price–Volume correlation is r = ${pvCorr >= 0 ? '+' : ''}${pvCorr.toFixed(2)}` : 'Price–Volume series computed'}${avgUpVol != null && avgDnVol != null ? ` (up days avg ${avgUpVol.toFixed(2)}x vs down days ${avgDnVol.toFixed(2)}x)` : ''}.`,
    practical_take: stance === 'DISTRIBUTION_CAUTION'
      ? 'Stay defensive — avoid buying into heavy-volume down sessions until accumulation returns.'
      : stance === 'EXTENDED_NO_CHASE'
        ? 'Strong move is already stretched — avoid chasing extended candles; wait for tight consolidation.'
        : 'Confirm with breakout structure, risk limits, and Tab 6 event calendar before committing paper capital.',
    key_takeaways: [
      `2W Cumulative Move: ${compounded >= 0 ? '+' : ''}${compounded.toFixed(2)}% (${upDays.length} green / ${dnDays.length} red / ${flatDays} flat), 2W range ${rangePct.toFixed(1)}%.`,
      `Volume conviction: ${hiVolUp} high-vol advance(s) vs ${hiVolDn} high-vol decline(s); avg daily volume ${avgDailyVol.toLocaleString('en-IN')} shares.`,
    ],
  };

  return {
    sessions_evaluated: rows.length,
    window_label: `Last 2 Weeks (${rows.length} Business Days)`,
    rows,
    summary: {
      compounded_10d_return_pct: Number(compounded.toFixed(2)),
      compounded_5d_return_pct: Number(compounded5.toFixed(2)),
      high_10d: rangeHigh,
      low_10d: rangeLow,
      range_10d_pct: Number(rangePct.toFixed(1)),
      cumulative_10d_volume: cumVol,
      avg_daily_volume_10d: avgDailyVol,
      avg_relative_volume_10d: avgRvol,
      avg_delivery_pct_10d: avgDeliv,
      valid_delivery_days: `${delivAvail.length}/${rows.length}`,
      nifty_10d_return_pct: null,
      rs_vs_nifty_10d_pp: null,
      up_days: upDays.length,
      down_days: dnDays.length,
      flat_days: flatDays,
    },
    insight,
  };
};

const stanceBadgeClass = (stance: string) => {
  switch (stance) {
    case 'CONSTRUCTIVE_WATCH':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40';
    case 'EXTENDED_NO_CHASE':
    case 'EVENT_VOLATILITY_CAUTION':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/40';
    case 'DISTRIBUTION_CAUTION':
      return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
    default:
      return 'bg-slate-800 text-slate-200 border-slate-700';
  }
};

export const NseSwingStockDetailModal: React.FC<Props> = ({ detail, onClose, onEnterPaper, onWorkspaceMutated }) => {
  const [activeTab, setActiveTab] = useState<ModalTab>('overview');
  const [methodsExpanded, setMethodsExpanded] = useState(true);
  const [actionMsg, setActionMsg] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [showPortfolioForm, setShowPortfolioForm] = useState(false);
  const [patternEventIntel, setPatternEventIntel] = useState<StockPatternEventIntelResponse | null>(null);
  const [intelLoading, setIntelLoading] = useState(true);
  const [intelError, setIntelError] = useState<string | null>(null);
  const [overviewRange, setOverviewRange] = useState<ChartRangeKey>('6M');
  const [overviewRangeCache, setOverviewRangeCache] = useState<Partial<Record<ChartRangeKey, StockMultiRangeChartResponse>>>({});
  const [overviewRangeLoading, setOverviewRangeLoading] = useState(false);

  useEffect(() => {
    setOverviewRange('6M');
    setOverviewRangeCache({});
  }, [detail.symbol, detail.run_id]);

  useEffect(() => {
    if (overviewRange === '6M' && (detail.daily_candles || []).length > 0 && !overviewRangeCache['6M']) {
      return;
    }
    if (overviewRangeCache[overviewRange]) return;
    let cancelled = false;
    setOverviewRangeLoading(true);
    getStockMultiRangeChart(detail.symbol, overviewRange, detail.run_id)
      .then((res) => {
        if (!cancelled) setOverviewRangeCache((prev) => ({ ...prev, [overviewRange]: res }));
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setOverviewRangeLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [detail.symbol, detail.run_id, detail.daily_candles, overviewRange, overviewRangeCache]);

  useEffect(() => {
    let cancelled = false;
    setIntelLoading(true);
    setIntelError(null);
    getStockPatternEventIntel(detail.symbol, detail.run_id)
      .then((res) => {
        if (!cancelled) setPatternEventIntel(res);
      })
      .catch((err: any) => {
        if (!cancelled) setIntelError(err?.message || 'Failed to load pattern & event intelligence.');
      })
      .finally(() => {
        if (!cancelled) setIntelLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [detail.symbol, detail.run_id, STOCK_INTEL_SCHEMA_VERSION]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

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
  const twoWeek: TwoWeekActivityBlock = rep.two_week_activity || {};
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
  const chartH = 205;
  const activeOverviewChart = overviewRangeCache[overviewRange];
  const overviewBars = activeOverviewChart?.candles?.length
    ? activeOverviewChart.candles.map((c) => ({ time: c.date, open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume }))
    : candles;
  const overviewResolution = activeOverviewChart?.candle_resolution || '1D';
  const overviewRet = activeOverviewChart?.period_return_pct ?? (
    overviewBars.length >= 2 && overviewBars[0].open > 0
      ? Number((((overviewBars[overviewBars.length - 1].close - overviewBars[0].open) / overviewBars[0].open) * 100).toFixed(2))
      : null
  );

  const renderMiniChart = () => {
    if (overviewBars.length < 2) {
      return <div className="p-6 text-center text-xs text-slate-400">Insufficient price bars to render chart.</div>;
    }
    const rawMin = Math.min(...overviewBars.map((c) => c.low));
    const rawMax = Math.max(...overviewBars.map((c) => c.high));
    const minP = Math.min(rawMin, plan?.stop_price && plan.stop_price >= rawMin * 0.7 ? plan.stop_price : Infinity);
    const maxP = Math.max(rawMax, plan?.target_1 && plan.target_1 <= rawMax * 1.3 ? plan.target_1 : -Infinity);
    const span = Math.max(0.01, maxP - minP);
    const padL = 56;
    const padR = 16;
    const padT = 14;
    const padB = 22;
    const plotW = chartW - padL - padR;
    const plotH = chartH - padT - padB;
    const getX = (i: number) => padL + (i / (overviewBars.length - 1)) * plotW;
    const getY = (p: number) => padT + (1 - (p - minP) / span) * plotH;
    const barW = Math.max(1.5, Math.min(8, plotW / overviewBars.length - 1.2));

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

    const xTicks = Array.from(new Set([0, Math.floor(overviewBars.length / 3), Math.floor((2 * overviewBars.length) / 3), overviewBars.length - 1]));

    return (
      <svg viewBox={`0 0 ${chartW} ${chartH}`} className="w-full h-52 bg-[#05080f] rounded border border-slate-800">
        {[0, 0.33, 0.66, 1].map((f) => {
          const val = minP + span * f;
          const y = getY(val);
          return (
            <g key={f}>
              <line x1={padL} y1={y} x2={chartW - padR} y2={y} stroke="rgba(255,255,255,0.06)" />
              <text x={padL - 6} y={y + 3} textAnchor="end" fontSize="9" fill="#64748b" fontFamily="monospace">
                ₹{val >= 1000 ? val.toFixed(0) : val.toFixed(1)}
              </text>
            </g>
          );
        })}
        {overviewBars.map((c, i) => {
          const x = getX(i);
          const up = c.close >= c.open;
          const col = up ? '#10b981' : '#f43f5e';
          const yTop = getY(Math.max(c.open, c.close));
          const yBot = getY(Math.min(c.open, c.close));
          return (
            <g key={`${c.time}-${i}`}>
              <title>{`${c.time} (${overviewResolution})\nO: ₹${c.open.toFixed(2)}  H: ₹${c.high.toFixed(2)}\nL: ₹${c.low.toFixed(2)}  C: ₹${c.close.toFixed(2)}\nVol: ${c.volume.toLocaleString('en-IN')}`}</title>
              <line x1={x} y1={getY(c.high)} x2={x} y2={getY(c.low)} stroke={col} strokeWidth="1" />
              <rect x={x - barW / 2} y={yTop} width={barW} height={Math.max(1.5, yBot - yTop)} fill={col} />
            </g>
          );
        })}
        {overviewRange !== '5Y' && overviewRange !== 'MAX' && refLine(bk.active_breakout_ref, '#38bdf8', 'BREAKOUT')}
        {overviewRange !== '5Y' && overviewRange !== 'MAX' && refLine(plan?.stop_price, '#f43f5e', 'STRUCTURAL STOP')}
        {overviewRange !== '5Y' && overviewRange !== 'MAX' && refLine(plan?.target_1, '#10b981', 'TARGET 1.5R')}
        {overviewRange !== '5Y' && overviewRange !== 'MAX' && refLine(pm.moving_averages?.ema_20, '#fbbf24', '20 EMA')}
        {xTicks.map((idx) => (
          <text key={idx} x={getX(idx)} y={chartH - 5} textAnchor="middle" fontSize="8.5" fill="#64748b" fontFamily="monospace">
            {overviewBars[idx]?.time}
          </text>
        ))}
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
  const effectiveTwoWeek: TwoWeekActivityBlock =
    twoWeek.rows && twoWeek.rows.length > 0
      ? twoWeek
      : buildClientTwoWeekFallback(candles, fiveRows, patternEventIntel?.events_timeline);
  const twoWeekRows: FiveSessionActivityRow[] = effectiveTwoWeek.rows || fiveRows;
  const twoWeekSummary = effectiveTwoWeek.summary;
  const twoWeekInsight = effectiveTwoWeek.insight;
  const methods: TwelveMethodEntry[] = twelve.methods || [];
  const methodCats = ['Price Action', 'Volume & Flows', 'Technical Analysis', 'Market Intelligence'];

  const handleDownloadTwoWeekCsv = () => {
    const tradeDate = String(hdr.as_of_date || detail.trade_date || 'latest');
    const headers = [
      'Date',
      'Day',
      'Open',
      'High',
      'Low',
      'Close',
      '1D_Chg_Pct',
      '2W_Cum_Pct',
      'Volume_Shares',
      'Prior_20D_Avg_Vol',
      'Rel_Vol_x',
      'Turnover_INR',
      'Delivery_Pct',
      'Own_20D_Deliv_Med_Pct',
      'Deliv_Ratio_x',
      'Events_On_Date',
      'Interpretation',
    ];
    const csvLines: string[] = [headers.join(',')];
    twoWeekRows.forEach((r) => {
      const evStr = (r.events_on_date || []).map((e) => `${e.canonical_event_key}: ${e.headline}`).join(' | ');
      csvLines.push(
        [
          r.trade_date,
          r.day_of_week || dayNameFromIso(r.trade_date),
          r.open.toFixed(2),
          r.high.toFixed(2),
          r.low.toFixed(2),
          r.close.toFixed(2),
          r.pct_change != null ? r.pct_change.toFixed(2) : '',
          r.cum_return_from_start_pct != null ? r.cum_return_from_start_pct.toFixed(2) : '',
          r.volume,
          r.prior_20d_avg_volume != null ? r.prior_20d_avg_volume.toFixed(0) : '',
          r.relative_volume != null ? r.relative_volume.toFixed(2) : '',
          r.turnover_inr != null ? r.turnover_inr.toFixed(2) : '',
          r.delivery_pct != null ? r.delivery_pct.toFixed(2) : '',
          r.own_20d_delivery_median_pct != null ? r.own_20d_delivery_median_pct.toFixed(2) : '',
          r.delivery_expansion_ratio != null ? r.delivery_expansion_ratio.toFixed(2) : '',
          evStr,
          r.interpretation || '',
        ]
          .map(escCsv)
          .join(',')
      );
    });
    if (twoWeekInsight) {
      csvLines.push('');
      csvLines.push(['2W_Insight_Metric', 'Value'].map(escCsv).join(','));
      csvLines.push(['Risk_Stance', twoWeekInsight.risk_stance].map(escCsv).join(','));
      csvLines.push(['Headline', twoWeekInsight.headline].map(escCsv).join(','));
      csvLines.push(['10D_Compounded_Return_Pct', twoWeekSummary?.compounded_10d_return_pct ?? ''].map(escCsv).join(','));
      csvLines.push(['RS_vs_Nifty_10D_pp', twoWeekSummary?.rs_vs_nifty_10d_pp ?? ''].map(escCsv).join(','));
      csvLines.push(['Price_Volume_Corr_r', twoWeekInsight.price_volume_corr_r ?? ''].map(escCsv).join(','));
      csvLines.push(['Price_Volume_Relation', twoWeekInsight.price_volume_relation].map(escCsv).join(','));
      csvLines.push(['Up_Day_Avg_RVol_x', twoWeekInsight.up_day_avg_rvol ?? ''].map(escCsv).join(','));
      csvLines.push(['Down_Day_Avg_RVol_x', twoWeekInsight.down_day_avg_rvol ?? ''].map(escCsv).join(','));
      csvLines.push(['Price_Delivery_Corr_r', twoWeekInsight.price_delivery_corr_r ?? ''].map(escCsv).join(','));
      csvLines.push(['Why_Its_Happening', twoWeekInsight.why_its_happening].map(escCsv).join(','));
      csvLines.push(['Practical_Take', twoWeekInsight.practical_take].map(escCsv).join(','));
    }

    const blob = new Blob([csvLines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const safeSym = String(detail.symbol || 'STOCK').replace(/[^A-Za-z0-9_-]/g, '_');
    const safeDate = tradeDate.replace(/[^0-9-]/g, '');
    a.href = url;
    a.download = `${safeSym}_${safeDate}_2week_activity.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setActionMsg({ tone: 'ok', text: `Downloaded ${safeSym}_${safeDate}_2week_activity.csv (${twoWeekRows.length} business days).` });
  };

  const rawScoreBand = String(hdr.score_band || '').trim();
  const cleanScoreBand = rawScoreBand
    .replace(/^provisional\s*/i, '')
    .replace(/^\((.*)\)$/, '$1')
    .trim();

  const handleDownloadHtmlReport = () => {
    const tradeDate = String(hdr.as_of_date || detail.trade_date || 'latest');
    const scoreCats = Object.entries(detail.score_breakdown?.categories || {});
    const levelsList: any[] = srV2.levels || [];
    const sourceCov: any[] = newsV2.source_coverage_matrix || [];
    const disclosures: any[] = newsV2.disclosures || news.events || [];
    const calEvents: any[] = newsV2.upcoming_calendar_events || [];

    const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${escHtml(detail.symbol)} — NSE Swing Research Report (${escHtml(tradeDate)})</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 28px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif; background: #070b12; color: #e2e8f0; line-height: 1.5; }
  .wrap { max-width: 1080px; margin: 0 auto; }
  header { padding: 18px 22px; border: 1px solid #1e293b; border-radius: 12px; background: #0d1424; margin-bottom: 18px; }
  h1 { margin: 0 0 6px 0; font-size: 22px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .sub { font-size: 12px; color: #94a3b8; font-family: ui-monospace, monospace; display: flex; flex-wrap: wrap; gap: 14px; }
  .pill { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; border: 1px solid #334155; background: #111c30; color: #7dd3fc; font-family: ui-monospace, monospace; }
  .pill-warn { background: rgba(245, 158, 11, 0.14); color: #fcd34d; border-color: rgba(245, 158, 11, 0.35); }
  .pill-ok { background: rgba(16, 185, 129, 0.14); color: #6ee7b7; border-color: rgba(16, 185, 129, 0.35); }
  .pill-bad { background: rgba(244, 63, 94, 0.14); color: #fda4af; border-color: rgba(244, 63, 94, 0.35); }
  section { padding: 16px 20px; border: 1px solid #1e293b; border-radius: 10px; background: #0b111e; margin-bottom: 16px; page-break-inside: avoid; }
  h2 { margin: 0 0 10px 0; font-size: 13px; text-transform: uppercase; letter-spacing: 0.05em; color: #38bdf8; }
  .grid3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
  .card { padding: 10px 12px; border: 1px solid #1e293b; border-radius: 8px; background: #070b12; font-size: 12px; }
  .label { font-size: 10px; text-transform: uppercase; color: #94a3b8; font-family: ui-monospace, monospace; }
  .val { font-size: 13px; font-weight: 700; color: #f8fafc; font-family: ui-monospace, monospace; margin-top: 2px; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; font-family: ui-monospace, monospace; }
  th, td { padding: 7px 8px; border-bottom: 1px solid #1e293b; text-align: left; }
  th { color: #94a3b8; font-size: 11px; background: #080d17; }
  .num { text-align: right; }
  .rule-fail { padding: 9px 11px; border: 1px solid rgba(244,63,94,0.35); background: rgba(244,63,94,0.08); border-radius: 8px; margin-bottom: 8px; font-size: 12px; }
  .rule-pass { padding: 6px 9px; border: 1px solid rgba(16,185,129,0.25); background: rgba(16,185,129,0.06); border-radius: 6px; font-size: 11px; font-family: ui-monospace, monospace; }
  .muted { color: #94a3b8; font-size: 11px; }
  footer { text-align: center; color: #64748b; font-size: 11px; font-family: ui-monospace, monospace; margin-top: 16px; }
  @media print {
    body { background: #ffffff; color: #0f172a; padding: 12px; }
    header, section, .card { background: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important; }
    th { background: #f1f5f9 !important; color: #334155 !important; }
    td, .val { color: #0f172a !important; }
    .pill { background: #f1f5f9 !important; color: #0f172a !important; border-color: #94a3b8 !important; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>
      <span>${escHtml(detail.symbol)}</span>
      <span style="font-size:14px;font-weight:500;color:#cbd5e1;font-family:inherit;">${escHtml(hdr.company_name || '')}</span>
      <span class="pill ${detail.state === 'ENTRY_READY' ? 'pill-ok' : detail.state === 'REJECTED' || detail.state === 'BLOCKED' ? 'pill-bad' : 'pill-warn'}">${escHtml(detail.state)}</span>
      <span class="pill">Score ${detail.score.toFixed(1)}/100${cleanScoreBand ? ` (${escHtml(cleanScoreBand)})` : ''}</span>
      ${identityV2.market_cap_bucket ? `<span class="pill">${escHtml(identityV2.market_cap_bucket)}</span>` : ''}
    </h1>
    <div class="sub">
      <span>Benchmark: <strong>${escHtml(hdr.primary_benchmark_id || '—')}</strong></span>
      <span>Regime: <strong>${escHtml(mkt.nifty_regime || detail.market_regime || '—')}</strong></span>
      <span>Coverage: <strong>${escHtml(hdr.data_coverage_pct ?? '—')}%</strong></span>
      <span>Scan Date: <strong>${escHtml(tradeDate)}</strong></span>
      <span>Last Close: <strong>${escHtml(fmtInr(lastClose))}</strong></span>
    </div>
  </header>

  <section>
    <h2>Deterministic Engine Decision</h2>
    <p style="margin:0 0 12px 0;font-size:13px;">${escHtml(hdr.decision_summary || '—')}</p>
    <div class="grid3">
      <div class="card"><div class="label">Setup Quality</div><div class="val">${escHtml(pat.primary_pattern || bk.best_breakout_type || '—')}</div></div>
      <div class="card"><div class="label">Timeframe Alignment</div><div class="val">${escHtml(mtf.timeframe_agreement || '—')} (${escHtml(mtf.setup_maturity || '—')})</div></div>
      <div class="card"><div class="label">5-Session Readiness</div><div class="val">${escHtml(suitability.readiness_label || detail.state)}</div></div>
      <div class="card"><div class="label">Next Action</div><div class="val">${escHtml(suitability.next_action || mtf.inspect_next_timeframe || '—')}</div></div>
      <div class="card"><div class="label">F&amp;O &amp; Surveillance</div><div class="val">${escHtml(fno.fno_applicable ? (fno.conventional_interpretation || 'F&O Eligible') : 'Cash-Only')} · ASM ${escHtml(surv.asm_stage || 'None')}</div></div>
      <div class="card"><div class="label">History / Intel Version</div><div class="val">${escHtml(minHist.sessions_available ?? hdr.history_sessions ?? candles.length)}d · v${escHtml(lineage.stock_intelligence_version || rep.intelligence_version || '2.0.0')}</div></div>
    </div>
  </section>

  ${scoreCats.length > 0 ? `<section>
    <h2>100-Point Score Breakdown</h2>
    <div class="grid3">
      ${scoreCats.map(([k, v]: [string, any]) => `<div class="card"><div class="label">${escHtml(k.replace(/_/g, ' '))}</div><div class="val">${escHtml(v?.earned ?? 0)} / ${escHtml(v?.max ?? 0)}</div></div>`).join('')}
    </div>
  </section>` : ''}

  ${twoWeekRows.length > 0 ? `<section>
    <h2>Last 2 Weeks (${twoWeekRows.length} Business Days) Price, % Change, Volume &amp; Delivery</h2>
    <table>
      <thead><tr><th>Date</th><th>Day</th><th class="num">Open</th><th class="num">High</th><th class="num">Low</th><th class="num">Close</th><th class="num">1D %</th><th class="num">2W Cum %</th><th class="num">Volume</th><th class="num">Rel Vol</th><th class="num">Delivery %</th></tr></thead>
      <tbody>
        ${twoWeekRows.map((r) => `<tr><td>${escHtml(r.trade_date)}</td><td>${escHtml(r.day_of_week || dayNameFromIso(r.trade_date))}</td><td class="num">${escHtml(fmtInr(r.open))}</td><td class="num">${escHtml(fmtInr(r.high))}</td><td class="num">${escHtml(fmtInr(r.low))}</td><td class="num">${escHtml(fmtInr(r.close))}</td><td class="num">${r.pct_change != null ? `${r.pct_change >= 0 ? '+' : ''}${r.pct_change.toFixed(2)}%` : '—'}</td><td class="num">${r.cum_return_from_start_pct != null ? `${r.cum_return_from_start_pct >= 0 ? '+' : ''}${r.cum_return_from_start_pct.toFixed(2)}%` : '—'}</td><td class="num">${escHtml(r.volume.toLocaleString('en-IN'))}</td><td class="num">${r.relative_volume != null ? `${r.relative_volume.toFixed(2)}x` : '—'}</td><td class="num">${r.delivery_pct != null ? `${r.delivery_pct.toFixed(1)}%` : escHtml(r.delivery_status || 'N/A')}</td></tr>`).join('')}
      </tbody>
    </table>
    ${twoWeekInsight ? `<div class="card" style="margin-top:12px;">
      <div class="label">2-Week Correlation &amp; Price-Volume Insight · ${escHtml(twoWeekInsight.risk_stance)}</div>
      <div class="val" style="margin-bottom:6px;">${escHtml(twoWeekInsight.headline)}</div>
      <p style="margin:0 0 8px 0;font-size:12px;">${escHtml(twoWeekInsight.why_its_happening)}</p>
      <p style="margin:0;font-size:12px;color:#7dd3fc;"><strong>Practical Take:</strong> ${escHtml(twoWeekInsight.practical_take)}</p>
    </div>` : ''}
  </section>` : ''}

  ${methods.length > 0 ? `<section>
    <h2>12-Method Intelligence Matrix</h2>
    <table>
      <thead><tr><th>ID</th><th>Category</th><th>Method</th><th>Policy</th><th>Signal</th><th class="num">Score</th></tr></thead>
      <tbody>
        ${methods.map((m) => `<tr><td>${escHtml(m.method_id)}</td><td>${escHtml(m.category)}</td><td>${escHtml(m.method_name)}<div class="muted" style="font-family:inherit;">${escHtml(m.plain_english_summary || '')}</div></td><td>${escHtml(m.policy_status)}</td><td>${escHtml(m.signal_direction)}</td><td class="num">${m.score_contribution != null ? Number(m.score_contribution).toFixed(1) : '0.0'}</td></tr>`).join('')}
      </tbody>
    </table>
  </section>` : ''}

  ${levelsList.length > 0 ? `<section>
    <h2>Support &amp; Resistance Reference Zones (Context Only)</h2>
    <table>
      <thead><tr><th>Level</th><th>Role</th><th class="num">Price</th><th class="num">Dist %</th><th class="num">Touches</th><th>Origin</th><th>Last Touch</th></tr></thead>
      <tbody>
        ${levelsList.map((l) => `<tr><td>${escHtml(l.label)}</td><td>${escHtml(l.role)}</td><td class="num">${l.price != null ? escHtml(fmtInr(l.price)) : escHtml(l.status)}</td><td class="num">${l.distance_pct != null ? `${l.distance_pct >= 0 ? '+' : ''}${l.distance_pct}%` : '—'}</td><td class="num">${escHtml(l.touch_count ?? 0)}</td><td>${escHtml(l.origin_date || '—')}</td><td>${escHtml(l.last_touch_date || '—')}</td></tr>`).join('')}
      </tbody>
    </table>
  </section>` : ''}

  <section>
    <h2>Corporate Source Coverage &amp; Catalysts</h2>
    ${sourceCov.length > 0 ? `<div class="grid3" style="margin-bottom:10px;">${sourceCov.map((sc) => `<div class="card"><div class="label">${escHtml(sc.source_code)}</div><div class="val">${escHtml(sc.status)}</div><div class="muted">${escHtml(sc.note || '')}</div></div>`).join('')}</div>` : ''}
    ${calEvents.length > 0 ? `<p class="muted"><strong>Upcoming Calendar:</strong> ${calEvents.map((c) => `${escHtml(c.scheduled_date)} ${escHtml(c.event_type)}: ${escHtml(c.purpose)}`).join(' · ')}</p>` : ''}
    ${disclosures.length > 0 ? `<ul>${disclosures.slice(0, 15).map((ev) => `<li><strong>${escHtml(ev.headline || ev.title)}</strong> <span class="muted">(${escHtml(ev.published_at_ist || ev.event_date)} · ${escHtml(ev.publisher || ev.source_name || '')})</span></li>`).join('')}</ul>` : '<p class="muted">No verified disclosures in the active lookback window.</p>'}
  </section>

  ${patternEventIntel ? `<section>
    <h2>72-Entry Pattern &amp; 412-Event Response Intelligence (v${escHtml(patternEventIntel.intel_version)})</h2>
    ${patternEventIntel.composed_signal ? `<div class="grid3" style="margin-bottom:10px;">
      <div class="card"><div class="label">Unified Composed State</div><div class="val">${escHtml(patternEventIntel.composed_signal.composed_state)}</div></div>
      <div class="card"><div class="label">Timeframe Alignment</div><div class="val">${escHtml(patternEventIntel.composed_signal.timeframe_alignment_summary)}</div></div>
      <div class="card"><div class="label">Evidence Tier / Expiry</div><div class="val">${escHtml(patternEventIntel.composed_signal.confidence_label)} · Exp ${escHtml(patternEventIntel.composed_signal.expires_on_date || '—')}</div></div>
    </div>` : ''}
    ${patternEventIntel.same_stock_signatures.length > 0 ? `<table>
      <thead><tr><th>Same-Stock Event Signature</th><th>Tier</th><th class="num">n</th><th class="num">Hit Rate</th><th class="num">Med Abn (T0..T+5)</th><th class="num">EB Shrunk</th><th>Classification</th></tr></thead>
      <tbody>
        ${patternEventIntel.same_stock_signatures.slice(0, 8).map((s) => `<tr><td>${escHtml(s.canonical_event_key)}</td><td>${escHtml(s.evidence_tier)}</td><td class="num">${s.sample_n}</td><td class="num">${s.hit_rate != null ? `${(s.hit_rate * 100).toFixed(0)}%` : '—'}</td><td class="num">${s.median_abn_nifty_pct != null ? `${s.median_abn_nifty_pct >= 0 ? '+' : ''}${s.median_abn_nifty_pct.toFixed(2)}%` : '—'}</td><td class="num">${s.shrunk_abn_return_pct != null ? `${s.shrunk_abn_return_pct >= 0 ? '+' : ''}${s.shrunk_abn_return_pct.toFixed(2)}%` : '—'}</td><td>${escHtml(s.signal_classification)}</td></tr>`).join('')}
      </tbody>
    </table>` : '<p class="muted">No completed historical event signatures available yet.</p>'}
  </section>` : ''}

  <section>
    <h2>Measured Rule Audit (${failedRules.length} Failed / Warning · ${passedRules.length} Passed)</h2>
    ${failedRules.map((r) => `<div class="rule-fail"><strong>[${escHtml(r.rule_id)}] ${escHtml(r.severity)} · ${escHtml(r.category)}</strong> — Observed: <strong>${escHtml(r.observed_value ?? '—')}</strong> vs Required: <strong>${escHtml(r.threshold_value ?? '—')}</strong><br/>${escHtml(r.message)}${r.reconsider_when ? `<br/><span class="muted">Reconsider: ${escHtml(r.reconsider_when)}</span>` : ''}</div>`).join('')}
    ${passedRules.length > 0 ? `<div class="grid3" style="margin-top:8px;">${passedRules.map((r) => `<div class="rule-pass"><strong>[${escHtml(r.rule_id)}]</strong> ${escHtml(r.message)}</div>`).join('')}</div>` : ''}
  </section>

  <footer>Generated by Market Lab NSE Swing Engine (Paper / Research Only — Zero Live Orders) · Session ${escHtml(tradeDate)} · Scan ${escHtml(detail.run_id)}</footer>
</div>
</body>
</html>`;

    const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const safeSym = String(detail.symbol || 'STOCK').replace(/[^A-Za-z0-9_-]/g, '_');
    const safeDate = tradeDate.replace(/[^0-9-]/g, '');
    a.href = url;
    a.download = `${safeSym}_${safeDate}_research_report.html`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setActionMsg({ tone: 'ok', text: `Downloaded ${safeSym}_${safeDate}_research_report.html.` });
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
      role="dialog"
      aria-label={`${detail.symbol} Stock Research Terminal`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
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
                Score {detail.score.toFixed(1)}/100{cleanScoreBand ? ` (${cleanScoreBand})` : ''}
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
              <span>Benchmark: <strong className="text-slate-200">{hdr.primary_benchmark_id}</strong></span>
              <span>• Regime: <strong className="text-sky-300">{mkt.nifty_regime || detail.market_regime || '—'}</strong></span>
              <span>• Coverage: {hdr.data_coverage_pct}%</span>
              <span>• Scan: {hdr.as_of_date || detail.trade_date}</span>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleAddWatchlist}
              disabled={submitting}
              aria-label="Add to Watchlist"
              title="Add to Watchlist"
              data-tooltip="Add to Watchlist"
              className="p-2 rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 flex items-center justify-center"
            >
              <BookmarkPlus size={15} aria-hidden="true" focusable="false" />
            </button>
            <button
              type="button"
              onClick={() => setShowPortfolioForm((v) => !v)}
              aria-label="Add to Portfolio"
              title="Add to Portfolio"
              data-tooltip="Add to Portfolio"
              className="p-2 rounded bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-200 border border-emerald-500/40 flex items-center justify-center"
            >
              <Briefcase size={15} aria-hidden="true" focusable="false" />
            </button>
            <button
              type="button"
              onClick={handleDownloadHtmlReport}
              aria-label="Download HTML Report"
              title="Download HTML Report"
              data-tooltip="Download HTML Report"
              className="p-2 rounded bg-sky-500/20 hover:bg-sky-500/30 text-sky-200 border border-sky-500/40 flex items-center justify-center"
            >
              <Download size={15} aria-hidden="true" focusable="false" />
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

        {/* 7-Tab Research Terminal Navigation */}
        <div className="px-5 py-2 bg-[#080d17] border-b border-slate-800 flex flex-wrap gap-1.5 text-xs font-mono">
          {([
            { id: 'overview', label: '1. Overview & 2-Week Activity' },
            { id: 'methods', label: `2. 12-Method Matrix (${methods.length || 12})` },
            {
              id: 'patterns',
              label: `3. Patterns & Timeframes${patternEventIntel ? ` (${patternEventIntel.total_patterns_detected})` : ''}`,
            },
            { id: 'levels', label: '4. Key Price Levels (Context)' },
            { id: 'news', label: '5. News & Catalysts' },
            {
              id: 'event_reactions',
              label: `6. Historical Event Reactions${patternEventIntel ? ` (${patternEventIntel.total_events_count})` : ''}`,
            },
            { id: 'rules', label: `7. Rules (${failedRules.length} Fail), Signals & Lineage` },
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
                <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                  <span className="text-[11px] font-bold uppercase text-slate-300 flex items-center gap-1.5">
                    <BarChart2 size={13} aria-hidden="true" focusable="false" className="text-sky-400" />
                    <span>Price Structure ({overviewRange} · {overviewResolution} · {overviewBars.length} bars)</span>
                    {overviewRet != null && (
                      <span className={`font-mono ${overviewRet >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                        {overviewRet >= 0 ? '+' : ''}{overviewRet.toFixed(2)}%
                      </span>
                    )}
                    {overviewRangeLoading && <span className="text-[10px] font-mono text-amber-300">Loading…</span>}
                  </span>
                  <div className="inline-flex items-center rounded bg-[#070b12] border border-slate-800 p-0.5 font-mono text-[10px]" style={{ gap: '2px' }}>
                    {(['1M', '3M', '6M', '1Y', '3Y', '5Y', 'MAX'] as ChartRangeKey[]).map((rng) => (
                      <button
                        key={rng}
                        type="button"
                        onClick={() => setOverviewRange(rng)}
                        className={`px-2 py-0.5 rounded transition-colors ${
                          overviewRange === rng
                            ? 'bg-sky-600/35 text-sky-200 border border-sky-400/60 font-bold'
                            : 'text-slate-400 hover:text-slate-200 border border-transparent'
                        }`}
                      >
                        {rng}
                      </button>
                    ))}
                  </div>
                </div>
                {renderMiniChart()}
              </div>

              {/* Last 2 Weeks (10 NSE Business Days) Price, % Change, Volume, Date, Day & Correlation Insight */}
              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-xs font-bold uppercase text-sky-400">
                      Last 2 Weeks ({twoWeekRows.length} Business Days) Price, % Change, Volume &amp; Delivery
                    </h3>
                    {twoWeekSummary ? (
                      <span className="font-mono text-[11px] text-slate-300">
                        10D Compounded:{' '}
                        <strong className={(twoWeekSummary.compounded_10d_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                          {twoWeekSummary.compounded_10d_return_pct != null ? `${twoWeekSummary.compounded_10d_return_pct >= 0 ? '+' : ''}${twoWeekSummary.compounded_10d_return_pct}%` : '—'}
                        </strong>{' '}
                        · RS vs Nifty:{' '}
                        <strong className={(twoWeekSummary.rs_vs_nifty_10d_pp ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-300'}>
                          {twoWeekSummary.rs_vs_nifty_10d_pp != null ? `${twoWeekSummary.rs_vs_nifty_10d_pp >= 0 ? '+' : ''}${twoWeekSummary.rs_vs_nifty_10d_pp}pp` : '—'}
                        </strong>{' '}
                        · Up/Dn: {twoWeekSummary.up_days}/{twoWeekSummary.down_days} · Deliv: {twoWeekSummary.valid_delivery_days}
                      </span>
                    ) : fiveSess.summary ? (
                      <span className="font-mono text-[11px] text-slate-300">
                        5D Compounded: <strong className={(fiveSess.summary.compounded_5d_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                          {fiveSess.summary.compounded_5d_return_pct != null ? `${fiveSess.summary.compounded_5d_return_pct >= 0 ? '+' : ''}${fiveSess.summary.compounded_5d_return_pct}%` : '—'}
                        </strong>
                      </span>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    onClick={handleDownloadTwoWeekCsv}
                    className="px-2.5 py-1 rounded bg-sky-500/15 hover:bg-sky-500/25 text-sky-200 border border-sky-500/40 font-mono text-[11px] inline-flex items-center gap-1.5"
                    title="Download last 2 weeks business-day price, volume & insight as CSV"
                  >
                    <Download size={12} aria-hidden="true" focusable="false" />
                    <span>Download 2W CSV</span>
                  </button>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-slate-400 border-b border-slate-800 text-left">
                        <th className="py-1.5 px-1.5">Date</th>
                        <th className="py-1.5 px-1.5">Day</th>
                        <th className="py-1.5 px-1.5 text-right">Open / High / Low / Close</th>
                        <th className="py-1.5 px-1.5 text-right">1D %</th>
                        <th className="py-1.5 px-1.5 text-right">2W Cum %</th>
                        <th className="py-1.5 px-1.5 text-right">Volume (Shares)</th>
                        <th className="py-1.5 px-1.5 text-right">Rel Vol</th>
                        <th className="py-1.5 px-1.5 text-right">Delivery %</th>
                        <th className="py-1.5 px-1.5">Event / Read</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {twoWeekRows.map((row) => (
                        <tr key={row.trade_date} className="hover:bg-slate-800/30">
                          <td className="py-1.5 px-1.5 text-slate-200 whitespace-nowrap">{row.trade_date}</td>
                          <td className="py-1.5 px-1.5 text-sky-300 font-semibold whitespace-nowrap">
                            {row.day_of_week || dayNameFromIso(row.trade_date)}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-slate-300 whitespace-nowrap">
                            {row.open.toFixed(1)} / {row.high.toFixed(1)} / {row.low.toFixed(1)} / <strong className="text-white">{row.close.toFixed(2)}</strong>
                          </td>
                          <td className={`py-1.5 px-1.5 text-right font-bold whitespace-nowrap ${(row.pct_change ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {row.pct_change != null ? `${row.pct_change >= 0 ? '+' : ''}${row.pct_change.toFixed(2)}%` : '—'}
                          </td>
                          <td className={`py-1.5 px-1.5 text-right whitespace-nowrap ${(row.cum_return_from_start_pct ?? 0) >= 0 ? 'text-emerald-300/90' : 'text-rose-300/90'}`}>
                            {row.cum_return_from_start_pct != null ? `${row.cum_return_from_start_pct >= 0 ? '+' : ''}${row.cum_return_from_start_pct.toFixed(2)}%` : '—'}
                          </td>
                          <td className="py-1.5 px-1.5 text-right text-slate-200 whitespace-nowrap">
                            {row.volume.toLocaleString('en-IN')}
                          </td>
                          <td className={`py-1.5 px-1.5 text-right font-bold whitespace-nowrap ${(row.relative_volume ?? 0) >= 1.5 ? 'text-sky-300' : 'text-slate-300'}`}>
                            {row.relative_volume != null ? `${row.relative_volume.toFixed(2)}x` : '—'}
                          </td>
                          <td className="py-1.5 px-1.5 text-right whitespace-nowrap">
                            {row.delivery_status === 'AVAILABLE' && row.delivery_pct != null ? (
                              <span className="text-emerald-300">
                                {row.delivery_pct.toFixed(1)}%
                                {row.delivery_expansion_ratio != null ? ` (${row.delivery_expansion_ratio.toFixed(2)}x)` : ''}
                              </span>
                            ) : (
                              <span className="text-amber-300">N/A</span>
                            )}
                          </td>
                          <td className="py-1.5 px-1.5 font-sans text-slate-300">
                            {row.events_on_date && row.events_on_date.length > 0 && (
                              <span
                                className="inline-block mr-1.5 px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35 font-mono text-[9px]"
                                title={row.events_on_date.map((e) => e.headline).join(' | ')}
                              >
                                NSE EVENT: {row.events_on_date[0].canonical_event_key.replace(/_/g, ' ')}
                              </span>
                            )}
                            <span>{row.interpretation}</span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* 2-Week Price, Volume, Delivery & Event Correlation Insight */}
                {twoWeekInsight && (
                  <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                        <strong className="text-sky-300 uppercase">2-Week Price, Volume &amp; Correlation Insight</strong>
                        <span className={`px-2 py-0.5 rounded border text-[10px] font-bold ${stanceBadgeClass(twoWeekInsight.risk_stance)}`}>
                          {twoWeekInsight.risk_stance.replace(/_/g, ' ')}
                        </span>
                      </div>
                      <span className="text-[10px] font-mono text-slate-400">
                        Relation: {twoWeekInsight.price_volume_relation.replace(/_/g, ' ')}
                      </span>
                    </div>

                    <div className="text-xs font-semibold text-white">{twoWeekInsight.headline}</div>

                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2 font-mono text-[10px]">
                      <div className="p-2 rounded bg-[#0b111e] border border-slate-800/80">
                        <span className="text-slate-400 block">PRICE–VOLUME CORR (r)</span>
                        <strong className={(twoWeekInsight.price_volume_corr_r ?? 0) >= 0.3 ? 'text-emerald-300' : (twoWeekInsight.price_volume_corr_r ?? 0) <= -0.3 ? 'text-rose-300' : 'text-slate-200'}>
                          {twoWeekInsight.price_volume_corr_r != null ? `${twoWeekInsight.price_volume_corr_r >= 0 ? '+' : ''}${twoWeekInsight.price_volume_corr_r.toFixed(2)}` : '—'}
                        </strong>
                        <span className="text-[9px] text-slate-400 block">
                          Up {twoWeekInsight.up_day_avg_rvol ?? '—'}x · Dn {twoWeekInsight.down_day_avg_rvol ?? '—'}x
                        </span>
                      </div>
                      <div className="p-2 rounded bg-[#0b111e] border border-slate-800/80">
                        <span className="text-slate-400 block">PRICE–DELIVERY CORR (r)</span>
                        <strong className="text-sky-300">
                          {twoWeekInsight.price_delivery_corr_r != null ? `${twoWeekInsight.price_delivery_corr_r >= 0 ? '+' : ''}${twoWeekInsight.price_delivery_corr_r.toFixed(2)}` : '—'}
                        </strong>
                        <span className="text-[9px] text-slate-400 block">
                          Up {twoWeekInsight.up_day_avg_delivery_pct != null ? `${twoWeekInsight.up_day_avg_delivery_pct}%` : '—'} · Dn {twoWeekInsight.down_day_avg_delivery_pct != null ? `${twoWeekInsight.down_day_avg_delivery_pct}%` : '—'}
                        </span>
                      </div>
                      <div className="p-2 rounded bg-[#0b111e] border border-slate-800/80">
                        <span className="text-slate-400 block">2-WEEK RANGE &amp; AVG VOL</span>
                        <strong className="text-white">
                          {twoWeekSummary?.range_10d_pct != null ? `${twoWeekSummary.range_10d_pct.toFixed(1)}%` : '—'}
                        </strong>
                        <span className="text-[9px] text-slate-400 block">
                          Avg {(twoWeekSummary?.avg_daily_volume_10d ?? 0).toLocaleString('en-IN')}/day
                        </span>
                      </div>
                      <div className="p-2 rounded bg-[#0b111e] border border-slate-800/80">
                        <span className="text-slate-400 block">NSE EVENTS IN 2W</span>
                        <strong className={twoWeekInsight.event_sessions_count > 0 ? 'text-amber-300' : 'text-slate-200'}>
                          {twoWeekInsight.event_sessions_count} session(s)
                        </strong>
                        <span className="text-[9px] text-slate-400 block">
                          {twoWeekInsight.event_sessions_count > 0 ? 'Check Tab 6 Reactions' : 'Technical / Flow Driven'}
                        </span>
                      </div>
                    </div>

                    <p className="text-[11px] text-slate-300 leading-relaxed">{twoWeekInsight.why_its_happening}</p>

                    {twoWeekInsight.key_takeaways.length > 0 && (
                      <ul className="space-y-1 text-[11px] text-slate-300 list-disc pl-4">
                        {twoWeekInsight.key_takeaways.map((kt, idx) => (
                          <li key={idx} className={kt.startsWith('Practical Take:') ? 'text-sky-200 font-medium' : ''}>
                            {kt}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}

                {(twoWeek.institutional_identity_disclaimer || fiveSess.institutional_identity_disclaimer) && (
                  <p className="text-[10px] text-slate-400 italic">
                    {twoWeek.institutional_identity_disclaimer || fiveSess.institutional_identity_disclaimer}
                  </p>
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
              <PatternIntelligencePanel intel={patternEventIntel} loading={intelLoading} error={intelError} />

              <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase text-sky-400">Core 100-Pt Engine Breakout &amp; Multi-Timeframe Summary (v2.0.0)</h3>
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                    100-PT SCORING WEIGHTS UNALTERED · ZERO STANDALONE CANDLESTICK ENTRIES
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

          {/* TAB 6: HISTORICAL EVENT REACTIONS (412-EVENT ENGINE) */}
          {activeTab === 'event_reactions' && (
            <HistoricalEventReactionsPanel intel={patternEventIntel} loading={intelLoading} error={intelError} />
          )}

          {/* TAB 7: RULES, UNIFIED SIGNALS & DATA LINEAGE */}
          {activeTab === 'rules' && (
            <div className="space-y-3">
              {patternEventIntel?.composed_signal && (
                <div className="p-3.5 rounded-lg bg-[#0b111e] border border-sky-500/30 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-xs font-bold uppercase text-sky-400">
                      Unified Pattern + Event + 12-Method Signal Composer (v{patternEventIntel.composed_signal.model_version})
                    </h3>
                    <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                      <span className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-200 border border-sky-500/40 font-bold">
                        {patternEventIntel.composed_signal.composed_state}
                      </span>
                      <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-200 border border-amber-500/35">
                        {patternEventIntel.composed_signal.confidence_label}
                      </span>
                      <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                        Exp {patternEventIntel.composed_signal.expires_on_date || '—'}
                      </span>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-[11px]">
                    <div className="p-2.5 rounded bg-emerald-500/5 border border-emerald-500/25 space-y-1">
                      <div className="font-mono text-[10px] font-bold text-emerald-300 uppercase">
                        Supporting Evidence ({patternEventIntel.composed_signal.supporting_evidence.length})
                      </div>
                      {patternEventIntel.composed_signal.supporting_evidence.length > 0 ? (
                        <ul className="list-disc pl-4 space-y-0.5 text-slate-200">
                          {patternEventIntel.composed_signal.supporting_evidence.map((line, idx) => (
                            <li key={idx}>{line}</li>
                          ))}
                        </ul>
                      ) : (
                        <div className="text-slate-400 font-mono text-[10px]">No supporting long evidence active.</div>
                      )}
                    </div>
                    <div className="p-2.5 rounded bg-rose-500/5 border border-rose-500/25 space-y-1">
                      <div className="font-mono text-[10px] font-bold text-rose-300 uppercase">
                        Contradictions &amp; Conflicts ({patternEventIntel.composed_signal.contradicting_evidence.length + patternEventIntel.composed_signal.conflicts.length})
                      </div>
                      {(patternEventIntel.composed_signal.contradicting_evidence.length > 0 ||
                        patternEventIntel.composed_signal.conflicts.length > 0) ? (
                        <ul className="list-disc pl-4 space-y-0.5 text-rose-200">
                          {patternEventIntel.composed_signal.conflicts.map((c, idx) => (
                            <li key={`cf-${idx}`} className="text-amber-200 font-semibold">[CONFLICT] {c}</li>
                          ))}
                          {patternEventIntel.composed_signal.contradicting_evidence.map((line, idx) => (
                            <li key={`ct-${idx}`}>{line}</li>
                          ))}
                        </ul>
                      ) : (
                        <div className="text-slate-400 font-mono text-[10px]">No active contradictions recorded.</div>
                      )}
                    </div>
                  </div>
                  {patternEventIntel.composed_signal.invalidation_condition && (
                    <div className="p-2 rounded bg-[#070b12] border border-slate-800 font-mono text-[10px] text-slate-300">
                      <strong className="text-rose-300">Invalidation Condition:</strong> {patternEventIntel.composed_signal.invalidation_condition}
                    </div>
                  )}
                  {(patternEventIntel.composed_signal.promotion_checklist || []).length > 0 && (
                    <div className="p-2.5 rounded bg-[#070b12] border border-slate-800 space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
                        <strong className="text-sky-300 uppercase">
                          Paper-Entry Promotion Checklist ({(patternEventIntel.composed_signal.missing_confirmations || []).length} Missing Confirmations)
                        </strong>
                        <span className="text-slate-400">Event signatures alone NEVER trigger entry</span>
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-1 font-mono text-[10px]">
                        {(patternEventIntel.composed_signal.promotion_checklist || []).map((g) => (
                          <div
                            key={g.gate}
                            className={`px-2 py-1 rounded border flex items-start gap-1.5 ${
                              g.passed
                                ? 'bg-emerald-500/5 border-emerald-500/25 text-emerald-300'
                                : 'bg-rose-500/10 border-rose-500/30 text-rose-200'
                            }`}
                          >
                            <span className="font-bold">{g.passed ? 'PASS' : 'NEED'}</span>
                            <span className="text-slate-300">
                              <strong>{g.gate}</strong>: {g.detail}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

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
