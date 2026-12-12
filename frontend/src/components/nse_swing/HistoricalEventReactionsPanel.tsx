import React, { useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Info,
  Sparkles,
} from 'lucide-react';
import type {
  EventStudySessionRow,
  StockEventSignatureItem,
  StockEventTimelineItem,
  StockPatternEventIntelResponse,
} from '../../types/nse-swing';

interface Props {
  intel: StockPatternEventIntelResponse | null;
  loading: boolean;
  error: string | null;
}

const QUARTERLY_ROLLUP_KEYS = new Set([
  'quarterly_results_q1',
  'quarterly_results_q2',
  'quarterly_results_q3',
  'annual_results_q4_fy',
  'audited_financial_results',
  'unaudited_financial_results',
]);

const DIVIDEND_ROLLUP_KEYS = new Set([
  'final_dividend',
  'interim_dividend',
  'special_dividend',
]);

const matchesSignatureKey = (eventCanonicalKey: string, sigKey: string): boolean => {
  if (sigKey === 'ALL') return true;
  if (sigKey === 'all_quarterly_financial_results') {
    return eventCanonicalKey === 'all_quarterly_financial_results' || QUARTERLY_ROLLUP_KEYS.has(eventCanonicalKey);
  }
  if (sigKey === 'all_dividends') {
    return eventCanonicalKey === 'all_dividends' || DIVIDEND_ROLLUP_KEYS.has(eventCanonicalKey);
  }
  return eventCanonicalKey === sigKey;
};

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

const calcMedian = (vals: number[]): number | null => {
  if (vals.length === 0) return null;
  const s = [...vals].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 === 0 ? (s[mid - 1] + s[mid]) / 2 : s[mid];
};

const dayNameFromIso = (iso?: string | null): string => {
  if (!iso || iso.length < 10) return '—';
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  if (!y || !m || !d) return '—';
  return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][new Date(Date.UTC(y, m - 1, d)).getUTCDay()] || '—';
};

const pearsonCorr = (xs: number[], ys: number[]): number | null => {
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
  if (denom <= 1e-12) return null;
  return num / denom;
};

const escCsv = (val: unknown): string => {
  const s = val == null ? '' : String(val);
  if (s.includes(',') || s.includes('"') || s.includes('\n')) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
};

const shortArchetype = (raw?: string | null): { label: string; cls: string } => {
  if (!raw) return { label: '—', cls: 'text-slate-500' };
  const map: Record<string, { label: string; cls: string }> = {
    EVENT_CLUSTER_OR_OVERLAP_RISK: { label: 'Overlap Cluster', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/35' },
    RUN_UP_SELL_THE_NEWS: { label: 'Run-Up Fade', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/35' },
    GAP_AND_GO: { label: 'Gap & Go', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' },
    GAP_AND_FADE: { label: 'Gap & Fade', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/35' },
    POST_EVENT_DRIFT_UP: { label: 'Drift Up', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' },
    POST_EVENT_DRIFT_DOWN: { label: 'Drift Down', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/35' },
    POST_EVENT_CONTINUATION: { label: 'Continuation', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' },
    DIP_AND_RECOVER: { label: 'Dip & Recover', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/35' },
    MUTED_REACTION: { label: 'Muted', cls: 'bg-slate-800 text-slate-300 border-slate-700' },
    PENDING_FUTURE_SESSIONS: { label: 'Pending', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/35' },
  };
  if (map[raw]) return map[raw];
  return {
    label: raw.replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase()).slice(0, 18),
    cls: 'bg-slate-800 text-slate-300 border-slate-700',
  };
};

const extendSessionsTo21Client = (
  rawSessions: EventStudySessionRow[],
  t0Iso: string,
  dailySeries?: Array<{ date: string; open: number; high: number; low: number; close: number; volume: number }>,
): EventStudySessionRow[] => {
  const byOff = new Map<number, EventStudySessionRow>();
  rawSessions.forEach((s) => byOff.set(s.offset, { ...s }));
  const series = dailySeries || [];
  const idxByDate = new Map<string, number>();
  series.forEach((b, idx) => idxByDate.set(b.date.slice(0, 10), idx));

  // If backend already returned full T-10..T+10 (21 sessions), just ensure weekday & volume fallback are populated
  const hasExtended = byOff.has(-10) || byOff.has(10) || rawSessions.length >= 16;
  if (hasExtended) {
    return rawSessions.map((s) => {
      const td = s.trade_date?.slice(0, 10);
      const bi = td ? idxByDate.get(td) : undefined;
      return {
        ...s,
        day_of_week: s.day_of_week || dayNameFromIso(s.trade_date),
        volume: s.volume ?? (bi != null ? series[bi].volume : null),
      };
    });
  }

  // Client-side fallback for un-restarted backend: extend T-10..T-6 and T+6..T+10 from daily_chart_series (120 bars)
  let t0Idx = idxByDate.get(t0Iso.slice(0, 10));
  if (t0Idx == null) {
    const s0 = byOff.get(0);
    if (s0?.trade_date) t0Idx = idxByDate.get(s0.trade_date.slice(0, 10));
  }
  const tm1Close =
    (t0Idx != null && t0Idx > 0 ? series[t0Idx - 1].close : undefined) ??
    byOff.get(-1)?.close_adj;

  const out: EventStudySessionRow[] = [];
  for (let off = -10; off <= 10; off++) {
    const label = off < 0 ? `T${off}` : off > 0 ? `T+${off}` : 'T0';
    const existing = byOff.get(off);
    if (existing && existing.status === 'AVAILABLE') {
      const td = existing.trade_date?.slice(0, 10);
      const bi = td ? idxByDate.get(td) : undefined;
      out.push({
        ...existing,
        day_of_week: existing.day_of_week || dayNameFromIso(existing.trade_date),
        volume: existing.volume ?? (bi != null ? series[bi].volume : null),
      });
      continue;
    }
    if (t0Idx == null) {
      if (existing) out.push({ ...existing, day_of_week: existing.day_of_week || dayNameFromIso(existing.trade_date) });
      continue;
    }
    const bi = t0Idx + off;
    if (bi < 0) {
      out.push({ offset: off, label, status: 'INSUFFICIENT_HISTORY' });
      continue;
    }
    if (bi >= series.length) {
      out.push({ offset: off, label, status: 'PENDING_FUTURE_SESSION' });
      continue;
    }
    const bar = series[bi];
    const prevC = bi > 0 ? series[bi - 1].close : null;
    const adjRet = prevC && prevC > 0 ? Number((((bar.close - prevC) / prevC) * 100).toFixed(2)) : undefined;
    const cumRet = tm1Close && tm1Close > 0 ? Number((((bar.close - tm1Close) / tm1Close) * 100).toFixed(2)) : undefined;
    const priorVols = series.slice(Math.max(0, bi - 20), bi).map((x) => x.volume).filter((v) => v > 0);
    const rvol = priorVols.length ? Number((bar.volume / (priorVols.reduce((a, b) => a + b, 0) / priorVols.length)).toFixed(2)) : null;
    out.push({
      offset: off,
      label,
      trade_date: bar.date,
      day_of_week: dayNameFromIso(bar.date),
      status: 'AVAILABLE',
      close_adj: bar.close,
      raw_return_pct: adjRet,
      adj_return_pct: adjRet,
      cum_return_from_tm1_pct: cumRet,
      volume: bar.volume,
      rel_vol_20d: rvol,
    });
  }
  return out;
};

const getPre10ReturnPct = (sessions?: EventStudySessionRow[]): number | null => {
  if (!sessions || sessions.length === 0) return null;
  const sM10 = sessions.find((s) => s.offset === -10 && s.status === 'AVAILABLE' && s.close_adj != null);
  const sM1 = sessions.find((s) => s.offset === -1 && s.status === 'AVAILABLE' && s.close_adj != null);
  if (sM10?.close_adj && sM1?.close_adj && sM10.close_adj > 0) {
    return ((sM1.close_adj - sM10.close_adj) / sM10.close_adj) * 100;
  }
  return null;
};

const getPost10ReturnPct = (sessions?: EventStudySessionRow[]): number | null => {
  if (!sessions || sessions.length === 0) return null;
  const sP10 = sessions.find((s) => s.offset === 10 && s.status === 'AVAILABLE' && s.cum_return_from_tm1_pct != null);
  return sP10?.cum_return_from_tm1_pct ?? null;
};

const buildSingleEventInsight = (ev: StockEventTimelineItem, sessions21: EventStudySessionRow[]) => {
  const st = ev.study;
  if (!st || sessions21.length === 0) return null;
  const avail = sessions21.filter((s: EventStudySessionRow) => s.status === 'AVAILABLE' && s.adj_return_pct != null);
  const xs: number[] = [];
  const ys: number[] = [];
  avail.forEach((s) => {
    if (s.adj_return_pct != null && s.rel_vol_20d != null) {
      xs.push(s.adj_return_pct);
      ys.push(s.rel_vol_20d);
    }
  });
  const pvCorr = pearsonCorr(xs, ys);
  const upVols = avail.filter((s) => (s.adj_return_pct ?? 0) > 0 && s.rel_vol_20d != null).map((s) => s.rel_vol_20d!);
  const dnVols = avail.filter((s) => (s.adj_return_pct ?? 0) < 0 && s.rel_vol_20d != null).map((s) => s.rel_vol_20d!);
  const avgUpVol = upVols.length ? upVols.reduce((a, b) => a + b, 0) / upVols.length : null;
  const avgDnVol = dnVols.length ? dnVols.reduce((a, b) => a + b, 0) / dnVols.length : null;

  const sM10 = sessions21.find((s) => s.offset === -10 && s.status === 'AVAILABLE');
  const sM1 = sessions21.find((s) => s.offset === -1 && s.status === 'AVAILABLE');
  const sP10 = sessions21.find((s) => s.offset === 10 && s.status === 'AVAILABLE');
  const pre10 = (sM10?.close_adj && sM1?.close_adj && sM10.close_adj > 0)
    ? ((sM1.close_adj - sM10.close_adj) / sM10.close_adj) * 100
    : null;
  const post10 = sP10?.cum_return_from_tm1_pct ?? null;

  const pre = st.pre_run_t5_t1_pct;
  const post5 = st.t0_t5_return_pct;
  const abn5 = st.t0_t5_abn_nifty_pct;
  const rvol0 = st.day0_rel_vol_20d;

  let take = '';
  if ((pre ?? 0) >= 2.0 && (post5 ?? 0) < 0) {
    take = `Classic sell-the-news fade: stock rallied ${fmtPct(pre)} before T0 (10D pre ${fmtPct(pre10)}) and dropped ${fmtPct(post5)} over T0..T+5 (${fmtPct(abn5)} vs Nifty)${post10 != null ? `, sitting at ${fmtPct(post10)} by T+10` : ''}.`;
  } else if ((post5 ?? 0) >= 2.0 && (rvol0 ?? 0) >= 1.5) {
    take = `Volume-backed post-event advance: Day-0 RVol ${rvol0?.toFixed(1)}x carried into ${fmtPct(post5)} by T+5 (${fmtPct(abn5)} vs Nifty, MFE ${fmtPct(st.mfe_t5_pct)})${post10 != null ? ` and ${fmtPct(post10)} by T+10` : ''}.`;
  } else if ((post5 ?? 0) <= -2.0) {
    take = `Post-event downside pressure (${fmtPct(post5)} at T+5 / ${fmtPct(abn5)} abnormal, max 5D drawdown ${fmtPct(st.mae_t5_pct)}${post10 != null ? `; ${fmtPct(post10)} by T+10` : ''})${ev.overlap_flag ? ' alongside overlapping corporate events' : ''}.`;
  } else {
    take = `Balanced reaction across the full window: 10D Pre ${fmtPct(pre10)} (5D Pre ${fmtPct(pre)}) → T0..T+5 ${fmtPct(post5)} (Abn ${fmtPct(abn5)})${post10 != null ? ` → T+10 ${fmtPct(post10)}` : ''}.`;
  }
  const corrNote = pvCorr != null
    ? `${avail.length}-session Price–RelVol correlation r = ${pvCorr >= 0 ? '+' : ''}${pvCorr.toFixed(2)} (${pvCorr >= 0.3 ? 'volume expanded on up-days' : pvCorr <= -0.3 ? 'heavier volume on down-days / distribution' : 'mixed volume conviction'}${avgUpVol != null && avgDnVol != null ? `; up-day avg ${avgUpVol.toFixed(2)}x vs down-day ${avgDnVol.toFixed(2)}x` : ''}).`
    : 'Insufficient volume series for window correlation.';

  return { pvCorr, avgUpVol, avgDnVol, pre10, post10, take, corrNote };
};

type OutcomeFilter = 'ALL' | 'POSITIVE' | 'NEGATIVE' | 'PENDING';
type SortMode = 'NEWEST' | 'BEST_ABN' | 'WORST_ABN' | 'HIGHEST_RVOL';

export const HistoricalEventReactionsPanel: React.FC<Props> = ({ intel, loading, error }) => {
  // Single unified selection driven directly by clicking any Same-Stock Signature Card (click again to deselect!)
  const [selectedEventKey, setSelectedEventKey] = useState<string | null>(null);
  const [userDeselected, setUserDeselected] = useState<boolean>(false);
  const [sigGroupFilter, setSigGroupFilter] = useState<string>('ALL');
  const [showAllSignatures, setShowAllSignatures] = useState<boolean>(false);
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>('ALL');
  const [sortMode, setSortMode] = useState<SortMode>('NEWEST');
  const [page, setPage] = useState(1);
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null);
  const [showAllCondSlices, setShowAllCondSlices] = useState<boolean>(false);
  const [csvNotice, setCsvNotice] = useState<string | null>(null);
  const pageSize = 8;

  const sameStockSigs = intel?.same_stock_signatures || [];
  const seriesMap = intel?.event_aligned_series || {};
  const timeline = intel?.events_timeline || [];

  // Auto-select top signature on load; clicking the active card again deselects it cleanly (returns null -> All Events)!
  const activeKey = useMemo(() => {
    if (userDeselected) return null;
    if (selectedEventKey) return selectedEventKey;
    if (sameStockSigs.some((s) => s.canonical_event_key === 'all_quarterly_financial_results') && seriesMap['all_quarterly_financial_results']) {
      return 'all_quarterly_financial_results';
    }
    const firstWithSeries = sameStockSigs.find((s) => Boolean(seriesMap[s.canonical_event_key]));
    if (firstWithSeries) return firstWithSeries.canonical_event_key;
    if (sameStockSigs.length > 0) return sameStockSigs[0].canonical_event_key;
    const keys = Object.keys(seriesMap);
    return keys[0] || null;
  }, [userDeselected, selectedEventKey, sameStockSigs, seriesMap]);

  const activeSig = useMemo(
    () => sameStockSigs.find((s) => s.canonical_event_key === activeKey) || null,
    [sameStockSigs, activeKey]
  );

  const sigGroups = useMemo(() => {
    const set = new Set<string>();
    sameStockSigs.forEach((s) => {
      if (s.source_event_group) set.add(s.source_event_group);
    });
    return ['ALL', ...Array.from(set).sort()];
  }, [sameStockSigs]);

  const visibleSignatures = useMemo(() => {
    const base = sigGroupFilter === 'ALL'
      ? sameStockSigs
      : sameStockSigs.filter((s) => s.source_event_group === sigGroupFilter);
    return showAllSignatures ? base : base.slice(0, 8);
  }, [sameStockSigs, sigGroupFilter, showAllSignatures]);

  const totalMatchingSigsInGroup = useMemo(() => {
    return sigGroupFilter === 'ALL'
      ? sameStockSigs.length
      : sameStockSigs.filter((s) => s.source_event_group === sigGroupFilter).length;
  }, [sameStockSigs, sigGroupFilter]);

  // Events strictly matching the active card (used BOTH for the chart insight AND auto-filtered table!)
  const activeCardEvents = useMemo(() => {
    if (!activeKey) return timeline;
    return timeline.filter((e) => matchesSignatureKey(e.canonical_event_key, activeKey));
  }, [timeline, activeKey]);

  const filteredEvents = useMemo(() => {
    let rows = !activeKey ? [...timeline] : [...activeCardEvents];
    if (outcomeFilter === 'POSITIVE') {
      rows = rows.filter((e) => e.study?.study_status !== 'PENDING_FUTURE_SESSIONS' && (e.study?.t0_t5_abn_nifty_pct ?? e.study?.t0_t5_return_pct ?? -1) > 0);
    } else if (outcomeFilter === 'NEGATIVE') {
      rows = rows.filter((e) => e.study?.study_status !== 'PENDING_FUTURE_SESSIONS' && (e.study?.t0_t5_abn_nifty_pct ?? e.study?.t0_t5_return_pct ?? 1) < 0);
    } else if (outcomeFilter === 'PENDING') {
      rows = rows.filter((e) => e.study?.study_status === 'PENDING_FUTURE_SESSIONS');
    }

    if (sortMode === 'BEST_ABN') {
      rows.sort((a, b) => (b.study?.t0_t5_abn_nifty_pct ?? -999) - (a.study?.t0_t5_abn_nifty_pct ?? -999));
    } else if (sortMode === 'WORST_ABN') {
      rows.sort((a, b) => (a.study?.t0_t5_abn_nifty_pct ?? 999) - (b.study?.t0_t5_abn_nifty_pct ?? 999));
    } else if (sortMode === 'HIGHEST_RVOL') {
      rows.sort((a, b) => (b.study?.day0_rel_vol_20d ?? -1) - (a.study?.day0_rel_vol_20d ?? -1));
    } else {
      rows.sort((a, b) => b.reaction_session_date.localeCompare(a.reaction_session_date));
    }
    return rows;
  }, [timeline, activeCardEvents, activeKey, outcomeFilter, sortMode]);

  const totalPages = Math.max(1, Math.ceil(filteredEvents.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pageRows = filteredEvents.slice((safePage - 1) * pageSize, safePage * pageSize);

  // Clicking an active card again cleanly deselects it (returns to All Events without an extra filter pill!)
  const handleSelectSignatureCard = (canonicalKey: string) => {
    if (activeKey === canonicalKey) {
      setUserDeselected(true);
      setSelectedEventKey(null);
    } else {
      setUserDeselected(false);
      setSelectedEventKey(canonicalKey);
    }
    setPage(1);
    setExpandedEventId(null);
  };

  const triggerCsvDownload = (filename: string, csvLines: string[]) => {
    const blob = new Blob([csvLines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setCsvNotice(`Downloaded ${filename}`);
    window.setTimeout(() => setCsvNotice(null), 3500);
  };

  const handleDownloadEventsTableCsv = () => {
    if (!intel) return;
    const headers = [
      'T0_Date',
      'T0_Day',
      'Announcement_Date',
      'Event_ID',
      'Event_Type',
      'Headline',
      'Pre_10D_Pct',
      'Pre_T5_T1_Pct',
      'Day0_Gap_Pct',
      'Day0_Ret_Pct',
      'T0_T5_Stock_Pct',
      'T0_T10_Stock_Pct',
      'T0_T5_Abn_Nifty_Pct',
      'Day0_RVol_x',
      'Day0_Delivery_Pct',
      'MFE_T5_Pct',
      'MAE_T5_Pct',
      'Archetype',
      'Overlap',
    ];
    const lines = [headers.join(',')];
    filteredEvents.forEach((ev) => {
      const st = ev.study;
      lines.push(
        [
          ev.reaction_session_date,
          dayNameFromIso(ev.reaction_session_date),
          ev.announcement_date,
          ev.source_event_id,
          ev.canonical_event_key,
          ev.headline,
          getPre10ReturnPct(st?.sessions)?.toFixed(2) ?? '',
          st?.pre_run_t5_t1_pct ?? '',
          st?.day0_gap_pct ?? '',
          st?.day0_return_pct ?? '',
          st?.t0_t5_return_pct ?? '',
          getPost10ReturnPct(st?.sessions)?.toFixed(2) ?? '',
          st?.t0_t5_abn_nifty_pct ?? '',
          st?.day0_rel_vol_20d ?? '',
          st?.day0_delivery_pct ?? '',
          st?.mfe_t5_pct ?? '',
          st?.mae_t5_pct ?? '',
          st?.reaction_archetype ?? '',
          ev.overlap_flag ? 'YES' : 'NO',
        ].map(escCsv).join(',')
      );
    });
    const tag = activeKey || 'all_events';
    triggerCsvDownload(`${intel.symbol}_${tag}_events.csv`, lines);
  };

  const handleDownloadSingleEvent2WCsv = (ev: StockEventTimelineItem, sessions21: EventStudySessionRow[]) => {
    if (!intel || !ev.study) return;
    const insight = buildSingleEventInsight(ev, sessions21);
    const headers = [
      'Offset',
      'Date',
      'Day',
      'Close_Adj',
      '1D_Pct',
      'Cum_From_Tm1_Pct',
      'Abn_Vs_Nifty_Pct',
      'Volume_Shares',
      'Rel_Vol_20D_x',
      'Delivery_Pct',
      'Status',
    ];
    const lines = [headers.join(',')];
    sessions21.forEach((s) => {
      lines.push(
        [
          s.label,
          s.trade_date || '',
          s.day_of_week || dayNameFromIso(s.trade_date),
          s.close_adj != null ? s.close_adj.toFixed(2) : '',
          s.adj_return_pct != null ? s.adj_return_pct.toFixed(2) : '',
          s.cum_return_from_tm1_pct != null ? s.cum_return_from_tm1_pct.toFixed(2) : '',
          s.abn_nifty_pct != null ? s.abn_nifty_pct.toFixed(2) : '',
          s.volume ?? '',
          s.rel_vol_20d != null ? s.rel_vol_20d.toFixed(2) : '',
          s.delivery_pct != null ? s.delivery_pct.toFixed(1) : '',
          s.status,
        ].map(escCsv).join(',')
      );
    });
    if (insight) {
      lines.push('');
      lines.push(['Event_Window_Insight', ev.headline].map(escCsv).join(','));
      lines.push(['Pre_10D_Pct', insight.pre10 != null ? insight.pre10.toFixed(2) : 'N/A'].map(escCsv).join(','));
      lines.push(['Post_10D_Cum_Pct', insight.post10 != null ? insight.post10.toFixed(2) : 'N/A'].map(escCsv).join(','));
      lines.push(['Price_RelVol_Corr_r', insight.pvCorr != null ? insight.pvCorr.toFixed(2) : 'N/A'].map(escCsv).join(','));
      lines.push(['Takeaway', insight.take].map(escCsv).join(','));
      lines.push(['Correlation_Note', insight.corrNote].map(escCsv).join(','));
    }
    triggerCsvDownload(`${intel.symbol}_${ev.reaction_session_date}_${ev.canonical_event_key}_T-10_to_T+10_study.csv`, lines);
  };

  // Actionable plain-English event insight derived strictly from activeCardEvents + activeSig!
  const eventInsight = useMemo(() => {
    if (!activeKey) return null;
    const completed = activeCardEvents.filter(
      (e) => e.study && e.study.study_status !== 'PENDING_FUTURE_SESSIONS' && e.study.return_basis !== 'ENTITLEMENT_UNADJUSTED_EXCLUDED'
    );
    const pre10s = completed.map((e) => getPre10ReturnPct(e.study?.sessions)).filter((v): v is number => v != null);
    const preRuns = completed.map((e) => e.study?.pre_run_t5_t1_pct).filter((v): v is number => v != null);
    const day0s = completed.map((e) => e.study?.day0_return_pct).filter((v): v is number => v != null);
    const post5s = completed.map((e) => e.study?.t0_t5_return_pct).filter((v): v is number => v != null);
    const post10s = completed.map((e) => getPost10ReturnPct(e.study?.sessions)).filter((v): v is number => v != null);
    const abn5s = completed.map((e) => e.study?.t0_t5_abn_nifty_pct).filter((v): v is number => v != null);
    const maes = completed.map((e) => e.study?.mae_t5_pct).filter((v): v is number => v != null);

    const medPre10 = calcMedian(pre10s);
    const medPre = calcMedian(preRuns);
    const medD0 = calcMedian(day0s);
    const medT5 = calcMedian(post5s);
    const medT10 = calcMedian(post10s);
    const medAbnAll = calcMedian(abn5s);
    const hitRateAll = abn5s.length > 0 ? abn5s.filter((v) => v > 0).length / abn5s.length : null;
    const medAbnClean = activeSig?.median_abn_nifty_pct ?? null;
    const worstMae = maes.length > 0 ? Math.min(...maes) : activeSig?.worst_mae_pct ?? null;
    const sampleN = completed.length || activeSig?.sample_n || 0;
    const cleanN = activeSig?.clean_non_overlap_n ?? completed.filter((e) => !e.overlap_flag).length;
    // Align insight stance with full plotted curve when clean non-overlapping count is tiny (<3)
    const medAbn = (cleanN >= 3 && medAbnClean != null) ? medAbnClean : (medAbnAll ?? medAbnClean);
    const hitRate = (cleanN >= 3 && activeSig?.hit_rate != null) ? activeSig.hit_rate : (hitRateAll ?? activeSig?.hit_rate ?? null);

    // Volume-surge vs dry-volume conditional split on THIS stock's history for this event!
    const hiVolAbn = completed
      .filter((e) => (e.study?.day0_rel_vol_20d ?? 0) >= 1.5 && e.study?.t0_t5_abn_nifty_pct != null)
      .map((e) => e.study!.t0_t5_abn_nifty_pct!);
    const loVolAbn = completed
      .filter((e) => e.study?.day0_rel_vol_20d != null && e.study.day0_rel_vol_20d < 1.5 && e.study?.t0_t5_abn_nifty_pct != null)
      .map((e) => e.study!.t0_t5_abn_nifty_pct!);
    const medHiVol = calcMedian(hiVolAbn);
    const medLoVol = calcMedian(loVolAbn);

    // Pre-run-up (>+2%) vs muted pre-run check (detects sell-the-news!)
    const stretchedAbn = completed
      .filter((e) => (e.study?.pre_run_t5_t1_pct ?? 0) >= 2.0 && e.study?.t0_t5_abn_nifty_pct != null)
      .map((e) => e.study!.t0_t5_abn_nifty_pct!);
    const mutedAbn = completed
      .filter((e) => e.study?.pre_run_t5_t1_pct != null && e.study.pre_run_t5_t1_pct < 2.0 && e.study?.t0_t5_abn_nifty_pct != null)
      .map((e) => e.study!.t0_t5_abn_nifty_pct!);
    const medStretched = calcMedian(stretchedAbn);
    const medMuted = calcMedian(mutedAbn);

    let stanceLabel = 'NEUTRAL / MIXED — NO CLEAR EDGE';
    let stanceClass = 'bg-slate-800 text-slate-200 border-slate-700';
    let takeaway = '';

    if (sampleN < 5) {
      stanceLabel = 'SMALL SAMPLE — DESCRIPTIVE ONLY';
      stanceClass = 'bg-slate-800 text-slate-300 border-slate-700';
      takeaway = `Only ${sampleN} completed observation(s) exist for ${prettyKey(activeKey)}. Too few events to trade on statistically — use the individual traces below only as qualitative context.`;
    } else if ((medAbn ?? 0) <= -0.75 || ((hitRate ?? 0.5) <= 0.35 && sampleN >= 5)) {
      stanceLabel = 'STAY AWAY / DOWNSIDE RISK WARNING';
      stanceClass = 'bg-rose-500/20 text-rose-300 border-rose-500/40';
      takeaway = `Historically, ${prettyKey(activeKey)} has tended to underperform on ${intel?.symbol} (all n=${sampleN} median abnormal ${fmtPct(medAbnAll)}, hit rate ${fmtRate(hitRateAll)}, worst 5-day drawdown ${fmtPct(worstMae)}). Practical use: avoid fresh long entries right before or into this event.`;
    } else if ((medPre ?? 0) >= 1.5 && (medAbn ?? 0) < 0) {
      stanceLabel = 'PRE-RUN / SELL-THE-NEWS CAUTION';
      stanceClass = 'bg-amber-500/20 text-amber-300 border-amber-500/40';
      takeaway = `Stock typically ran up before T0 (${fmtPct(medPre)}) and gave back gains after the announcement (all n=${sampleN} median abnormal ${fmtPct(medAbnAll)}). Avoid buying event-day spikes after a pre-event rally.`;
    } else if ((medAbn ?? 0) >= 0.75 && (hitRate ?? 0) >= 0.6) {
      stanceLabel = activeSig?.evidence_tier === 'VALIDATED'
        ? 'VALIDATED POSITIVE RESPONSE'
        : 'EXPLORATORY POSITIVE DRIFT — AWAIT CONFIRMATION';
      stanceClass = 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40';
      takeaway = `Historically leaned positive (${fmtRate(hitRate)} hit rate, median abnormal ${fmtPct(medAbn)} across n=${sampleN}), but remains ${activeSig?.evidence_tier || 'EXPLORATORY'} (not a standalone buy trigger; worst 5D MAE was ${fmtPct(worstMae)}). Require confirmed post-event price & volume breakout before risking capital.`;
    } else {
      takeaway = `Mixed historical reaction around ${prettyKey(activeKey)} (all n=${sampleN} median abnormal ${fmtPct(medAbnAll)}, hit rate ${fmtRate(hitRateAll)}${cleanN < sampleN && medAbnClean != null ? `; clean non-overlapping ${cleanN}/${sampleN}: ${fmtPct(medAbnClean)}` : ''}). No standalone directional edge — monitor risk and worst-case MAE (${fmtPct(worstMae)}).`;
    }

    const bullets: string[] = [];
    bullets.push(
      `T-10..T+10 Timeline (all n=${sampleN} medians): Pre-10D ${fmtPct(medPre10)} (Pre-5D ${fmtPct(medPre)}) → Day-0 ${fmtPct(medD0)} → T0..T+5 Raw ${fmtPct(medT5)} / Abn ${fmtPct(medAbnAll)} → T0..T+10 Raw ${fmtPct(medT10)}${cleanN < sampleN && medAbnClean != null ? ` (Clean ${cleanN}/${sampleN}: ${fmtPct(medAbnClean)})` : ''}.`
    );
    if (medT5 != null && medT10 != null) {
      const tailDelta = medT10 - medT5;
      bullets.push(
        `T+5 → T+10 follow-through: Median move from T+5 to T+10 was ${fmtPct(tailDelta)} (${tailDelta >= 0.5 ? 'continued higher past the 5D swing window' : tailDelta <= -0.5 ? 'gave back / faded after T+5' : 'mostly consolidated between T+5 and T+10'}).`
      );
    }
    if (hiVolAbn.length >= 2 && loVolAbn.length >= 2) {
      bullets.push(
        `Volume confirmation clue: When Day-0 RVol >= 1.5x (n=${hiVolAbn.length}), median T0..T+5 abnormal was ${fmtPct(medHiVol)} vs ${fmtPct(medLoVol)} on low-volume days (n=${loVolAbn.length}).`
      );
    }
    if (stretchedAbn.length >= 2 && mutedAbn.length >= 2) {
      bullets.push(
        `Priced-in / run-up clue: After a >= +2% pre-run (n=${stretchedAbn.length}), post-event median abnormal was ${fmtPct(medStretched)} vs ${fmtPct(medMuted)} when entering from a flat/muted base (n=${mutedAbn.length}).`
      );
    }
    if (cleanN < sampleN) {
      bullets.push(
        `Overlap caution: ${sampleN - cleanN} of ${sampleN} historical events clustered near other announcements (e.g. results + board meeting/call within days), so isolate clean reactions carefully.`
      );
    }

    return {
      stanceLabel,
      stanceClass,
      takeaway,
      bullets,
      sampleN,
      medPre,
      medD0,
      medT5,
      medAbn,
      hitRate,
      worstMae,
    };
  }, [activeKey, activeCardEvents, activeSig, intel?.symbol]);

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

  const upcomingEvents = intel.upcoming_events || [];
  const allCondSigs = intel.conditional_universe_signatures || [];
  const matchingCondSigs = activeKey
    ? allCondSigs.filter((cs) => matchesSignatureKey(cs.canonical_event_key, activeKey))
    : [];
  const condSigsToShow = !showAllCondSlices && matchingCondSigs.length > 0
    ? matchingCondSigs.slice(0, 6)
    : allCondSigs.slice(0, 6);

  const cov412 = intel.event_coverage_412_summary?.ingestion_status_counts || {};
  const obsTypes412 = cov412['SUPPORTED_AND_OBSERVED'] ?? 0;
  const sectorMap = new Map<string, StockEventSignatureItem>();
  (intel.sector_priors || []).forEach((s) => sectorMap.set(s.canonical_event_key, s));
  const univMap = new Map<string, StockEventSignatureItem>();
  (intel.universe_priors || []).forEach((s) => univMap.set(s.canonical_event_key, s));

  const renderEventAlignedChart = () => {
    if (!activeKey) {
      return (
        <div className="p-4 rounded bg-[#070b12] border border-slate-800 text-xs font-mono text-slate-400">
          No signature card selected — showing all <strong>{timeline.length}</strong> events below. Click any signature card above to plot its isolated T-5..T+5 trajectory &amp; insight.
        </div>
      );
    }
    const bundle = seriesMap[activeKey] || null;
    if (!bundle || bundle.instances.length === 0) {
      return (
        <div className="p-4 rounded bg-[#070b12] border border-slate-800 text-xs font-mono text-slate-400">
          No completed multi-session T-5..T+5 price curves available for <strong>{prettyKey(activeKey)}</strong> (events may be pending future sessions or excluded as unadjusted entitlements).
        </div>
      );
    }

    const W = 900;
    const H = 265;
    const padL = 58;
    const padR = 52;
    const padT = 26;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const allVals: number[] = [0];
    bundle.instances.forEach((inst) => inst.points.forEach((p) => allVals.push(p.cum_ret_pct)));
    bundle.median_curve.forEach((m) => {
      allVals.push(m.median_cum_ret_pct);
      if (m.p25_cum_ret_pct != null) allVals.push(m.p25_cum_ret_pct);
      if (m.p75_cum_ret_pct != null) allVals.push(m.p75_cum_ret_pct);
    });

    const rawMin = Math.min(...allVals);
    const rawMax = Math.max(...allVals);
    const padVal = Math.max(1.2, (rawMax - rawMin) * 0.14);
    const minV = rawMin - padVal;
    const maxV = rawMax + padVal;
    const spanV = Math.max(0.5, maxV - minV);

    const medCurve = bundle.median_curve;
    const allOffsets = medCurve.map((m) => m.offset);
    const isExtended21 = allOffsets.some((o) => o < -5 || o > 5);
    const minOff = isExtended21 ? -10 : -5;
    const maxOff = isExtended21 ? 10 : 5;
    const offSpan = maxOff - minOff;
    const tickOffsets = isExtended21
      ? [-10, -8, -6, -4, -2, 0, 2, 4, 6, 8, 10]
      : [-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5];

    const getX = (off: number) => padL + ((off - minOff) / offSpan) * plotW;
    const getY = (val: number) => padT + (1 - (val - minV) / spanV) * plotH;
    const zeroY = getY(0);
    const t0X = getX(0);

    const medPath = medCurve
      .map((m) => `${getX(m.offset).toFixed(1)},${getY(m.median_cum_ret_pct).toFixed(1)}`)
      .join(' ');

    // Shaded P25–P75 Interquartile Band polygon
    const iqrPts = medCurve.filter((m) => m.p25_cum_ret_pct != null && m.p75_cum_ret_pct != null);
    const iqrPolygon = iqrPts.length >= 2
      ? [
          ...iqrPts.map((m) => `${getX(m.offset).toFixed(1)},${getY(m.p75_cum_ret_pct!).toFixed(1)}`),
          ...[...iqrPts].reverse().map((m) => `${getX(m.offset).toFixed(1)},${getY(m.p25_cum_ret_pct!).toFixed(1)}`),
        ].join(' ')
      : null;

    const latestInst = bundle.instances.find((x) => x.event_id === bundle.latest_event_id) || bundle.instances[bundle.instances.length - 1];
    const medEndPt = medCurve.find((m) => m.offset === maxOff) || medCurve[medCurve.length - 1];
    const medT0Pt = medCurve.find((m) => m.offset === 0);

    return (
      <div className="space-y-2.5">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-64 bg-[#060a12] rounded-lg border border-slate-800/90">
          {/* Subtle Post-Event Window Shading */}
          <rect x={t0X} y={padT} width={W - padR - t0X} height={plotH} fill="rgba(56, 189, 248, 0.035)" />

          {/* Y-axis Gridlines */}
          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = padT + t * plotH;
            const v = maxV - t * spanV;
            return (
              <g key={t}>
                <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="#1e293b" strokeWidth="0.8" />
                <text x={padL - 7} y={y + 3} textAnchor="end" fontSize="9.5" fill="#64748b" fontFamily="monospace">
                  {v >= 0 ? '+' : ''}{v.toFixed(1)}%
                </text>
              </g>
            );
          })}

          {/* Zero Baseline */}
          <line x1={padL} y1={zeroY} x2={W - padR} y2={zeroY} stroke="#475569" strokeWidth="1.1" strokeDasharray="3 3" />

          {/* T0 Event Vertical Line */}
          <line x1={t0X} y1={padT} x2={t0X} y2={H - padB} stroke="#f59e0b" strokeWidth="1.5" strokeDasharray="4 3" />
          <text x={t0X} y={padT - 8} textAnchor="middle" fontSize="9.5" fill="#fbbf24" fontFamily="monospace" fontWeight="bold">
            T0 EVENT SESSION
          </text>
          <text x={padL + 6} y={padT + 12} fontSize="8.5" fill="#64748b" fontFamily="monospace">
            {isExtended21 ? 'PRE-EVENT (T-10..T-1)' : 'PRE-EVENT (T-5..T-1)'}
          </text>
          <text x={t0X + 8} y={padT + 12} fontSize="8.5" fill="#38bdf8" fontFamily="monospace">
            {isExtended21 ? 'POST-EVENT DRIFT (T0..T+10)' : 'POST-EVENT DRIFT (T0..T+5)'}
          </text>

          {/* P25–P75 Interquartile Band */}
          {iqrPolygon && (
            <polygon points={iqrPolygon} fill="rgba(56, 189, 248, 0.13)" stroke="none" />
          )}

          {/* Individual Historical Event Traces (ONLY for the selected card!) */}
          {bundle.instances.map((inst) => {
            const isLatest = inst.event_id === bundle.latest_event_id;
            if (isLatest) return null; // draw latest on top of peers
            const ptsStr = inst.points
              .map((p) => `${getX(p.offset).toFixed(1)},${getY(p.cum_ret_pct).toFixed(1)}`)
              .join(' ');
            const finalRet = inst.t0_t5_return_pct ?? 0;
            return (
              <polyline
                key={inst.event_id}
                points={ptsStr}
                fill="none"
                stroke={finalRet >= 0 ? '#10b981' : '#f43f5e'}
                strokeWidth="1.0"
                strokeOpacity="0.28"
              >
                <title>{`${inst.reaction_session_date} · ${inst.headline}\nPre T-5..T-1: ${fmtPct(inst.pre_run_t5_t1_pct)} | Day-0: ${fmtPct(inst.day0_return_pct)} | T0..T+5: ${fmtPct(inst.t0_t5_return_pct)} (Abn ${fmtPct(inst.t0_t5_abn_nifty_pct)}) | RVol ${inst.day0_rel_vol_20d != null ? `${inst.day0_rel_vol_20d.toFixed(1)}x` : '—'}`}</title>
              </polyline>
            );
          })}

          {/* Bold Median Trajectory */}
          {medCurve.length >= 2 && (
            <polyline points={medPath} fill="none" stroke="#38bdf8" strokeWidth="3" strokeLinejoin="round" />
          )}
          {medCurve.map((m) => (
            <circle key={m.offset} cx={getX(m.offset)} cy={getY(m.median_cum_ret_pct)} r="3.2" fill="#0ea5e9" stroke="#060a12" strokeWidth="1">
              <title>{`${m.label} Median: ${fmtPct(m.median_cum_ret_pct)} (IQR ${fmtPct(m.p25_cum_ret_pct)} to ${fmtPct(m.p75_cum_ret_pct)}, n=${m.n})`}</title>
            </circle>
          ))}

          {/* Latest Event Highlight Trace */}
          {latestInst && latestInst.points.length >= 2 && (
            <g>
              <polyline
                points={latestInst.points.map((p) => `${getX(p.offset).toFixed(1)},${getY(p.cum_ret_pct).toFixed(1)}`).join(' ')}
                fill="none"
                stroke="#f59e0b"
                strokeWidth="2.2"
                strokeDasharray="5 2.5"
              >
                <title>{`LATEST (${latestInst.reaction_session_date}): ${latestInst.headline}\nT0..T+5: ${fmtPct(latestInst.t0_t5_return_pct)} | Abn: ${fmtPct(latestInst.t0_t5_abn_nifty_pct)}`}</title>
              </polyline>
              {latestInst.points.map((p) => (
                <circle key={`latest-${p.offset}`} cx={getX(p.offset)} cy={getY(p.cum_ret_pct)} r="2.6" fill="#fbbf24" />
              ))}
            </g>
          )}

          {/* T+5 Swing Boundary Reference Line (shown on T-10..T+10 view) */}
          {isExtended21 && (
            <g>
              <line x1={getX(5)} y1={padT} x2={getX(5)} y2={H - padB} stroke="#6366f1" strokeWidth="1" strokeDasharray="3 3" strokeOpacity="0.55" />
              <text x={getX(5)} y={padT + 12} textAnchor="middle" fontSize="8" fill="#818cf8" fontFamily="monospace">
                T+5 (5D)
              </text>
            </g>
          )}

          {/* Direct Value Callouts on Median T0, T+5 and Endpoint */}
          {medT0Pt && (
            <g>
              <rect
                x={getX(0) + 5}
                y={getY(medT0Pt.median_cum_ret_pct) - 18}
                width="82"
                height="15"
                rx="3"
                fill="#060a12"
                fillOpacity="0.9"
                stroke="#1e293b"
                strokeWidth="0.7"
              />
              <text
                x={getX(0) + 9}
                y={getY(medT0Pt.median_cum_ret_pct) - 7}
                fontSize="9"
                fill="#7dd3fc"
                fontFamily="monospace"
                fontWeight="bold"
              >
                Med T0: {fmtPct(medT0Pt.median_cum_ret_pct, 1)}
              </text>
            </g>
          )}
          {isExtended21 && (() => {
            const medT5 = medCurve.find((m) => m.offset === 5);
            if (!medT5) return null;
            return (
              <g>
                <rect
                  x={getX(5) - 34}
                  y={getY(medT5.median_cum_ret_pct) - 20}
                  width="68"
                  height="14"
                  rx="3"
                  fill="#060a12"
                  fillOpacity="0.9"
                  stroke="#312e81"
                  strokeWidth="0.7"
                />
                <text
                  x={getX(5)}
                  y={getY(medT5.median_cum_ret_pct) - 10}
                  textAnchor="middle"
                  fontSize="8.5"
                  fill="#a5b4fc"
                  fontFamily="monospace"
                  fontWeight="bold"
                >
                  T+5: {fmtPct(medT5.median_cum_ret_pct, 1)}
                </text>
              </g>
            );
          })()}
          {medEndPt && (
            <text
              x={getX(medEndPt.offset) + 6}
              y={getY(medEndPt.median_cum_ret_pct) + 3}
              fontSize="10"
              fill={medEndPt.median_cum_ret_pct >= 0 ? '#6ee7b7' : '#fda4af'}
              fontFamily="monospace"
              fontWeight="bold"
            >
              {fmtPct(medEndPt.median_cum_ret_pct, 1)}
            </text>
          )}

          {/* X-axis Session Offsets */}
          {tickOffsets.map((off) => (
            <text
              key={off}
              x={getX(off)}
              y={H - 12}
              textAnchor="middle"
              fontSize="9.5"
              fill={off === 0 ? '#fbbf24' : '#94a3b8'}
              fontWeight={off === 0 ? 'bold' : 'normal'}
              fontFamily="monospace"
            >
              {off < 0 ? `T${off}` : off === 0 ? 'T0' : `T+${off}`}
            </text>
          ))}
        </svg>

        {/* Clean Chart Legend with Explicit Inline Spacing */}
        <div className="flex flex-wrap items-center justify-between text-[10px] font-mono text-slate-400" style={{ gap: '10px' }}>
          <div className="flex flex-wrap items-center" style={{ gap: '16px' }}>
            <span className="inline-flex items-center" style={{ gap: '6px' }}>
              <svg width="16" height="8" viewBox="0 0 16 8" aria-hidden="true"><line x1="0" y1="4" x2="16" y2="4" stroke="#38bdf8" strokeWidth="2.6" /></svg>
              <span>Median Path ({bundle.instance_count} events)</span>
            </span>
            <span className="inline-flex items-center" style={{ gap: '6px' }}>
              <svg width="16" height="10" viewBox="0 0 16 10" aria-hidden="true"><rect x="1" y="1" width="14" height="8" rx="1.5" fill="rgba(56, 189, 248, 0.22)" stroke="rgba(56, 189, 248, 0.55)" strokeWidth="1" /></svg>
              <span>P25–P75 Spread Band</span>
            </span>
            <span className="inline-flex items-center" style={{ gap: '6px' }}>
              <svg width="16" height="8" viewBox="0 0 16 8" aria-hidden="true"><line x1="0" y1="4" x2="16" y2="4" stroke="#f59e0b" strokeWidth="2.2" strokeDasharray="4 2" /></svg>
              <span>Latest Event ({latestInst?.reaction_session_date})</span>
            </span>
            <span className="inline-flex items-center" style={{ gap: '6px' }}>
              <svg width="18" height="8" viewBox="0 0 18 8" aria-hidden="true"><line x1="0" y1="2.5" x2="18" y2="2.5" stroke="#10b981" strokeWidth="1.4" strokeOpacity="0.75" /><line x1="0" y1="6" x2="18" y2="6" stroke="#f43f5e" strokeWidth="1.4" strokeOpacity="0.75" /></svg>
              <span>Past Events (Green/Red)</span>
            </span>
          </div>
          <span>Cumulative adjusted return from T-1 close (%)</span>
        </div>

        {/* Plain-English Actionable Insight directly under the chart */}
        {eventInsight && (
          <div className="p-3 rounded-lg bg-[#070b12] border border-slate-800 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-[11px] font-mono">
                <strong className="text-sky-300 uppercase">Event-Response Insight — {prettyKey(activeKey)}</strong>
                <span className={`px-2 py-0.5 rounded border text-[10px] font-bold ${eventInsight.stanceClass}`}>
                  {eventInsight.stanceLabel}
                </span>
              </div>
              <span className="text-[10px] font-mono text-slate-400">
                n={eventInsight.sampleN} · Hit {fmtRate(eventInsight.hitRate)} · Worst 5D MAE {fmtPct(eventInsight.worstMae)}
              </span>
            </div>
            <p className="text-xs text-slate-200 leading-relaxed">{eventInsight.takeaway}</p>
            <ul className="space-y-1 text-[11px] text-slate-400 list-disc pl-4">
              {eventInsight.bullets.map((b, i) => (
                <li key={i}>{b}</li>
              ))}
            </ul>
          </div>
        )}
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

      {/* Upcoming Forward Event Calendar Strip */}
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

      {/* 1. Same-Stock Historical Event Signatures — Clicking ANY card drives BOTH the chart AND the events table below! */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-xs font-bold uppercase text-sky-400 flex items-center gap-1.5">
              <Activity size={13} aria-hidden="true" focusable="false" />
              <span>Same-Stock Learned Event Signatures ({sameStockSigs.length}) · Benchmark {intel.sector_benchmark_id}</span>
            </h3>
            <span className="text-[10px] font-mono text-slate-400">
              Click any card to focus both the T-10..T+10 chart &amp; events table below · Click the active card again to deselect
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
            {sigGroups.length > 2 && (
              <select
                value={sigGroupFilter}
                onChange={(e) => setSigGroupFilter(e.target.value)}
                aria-label="Filter signature cards by group"
                className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200 text-[11px]"
              >
                {sigGroups.map((g) => (
                  <option key={g} value={g}>
                    {g === 'ALL' ? `All Groups (${sameStockSigs.length})` : g}
                  </option>
                ))}
              </select>
            )}
            {totalMatchingSigsInGroup > 8 && (
              <button
                type="button"
                onClick={() => setShowAllSignatures((v) => !v)}
                className="px-2.5 py-1 rounded bg-[#070b12] border border-slate-700 hover:border-sky-500/50 text-sky-300 text-[11px]"
              >
                {showAllSignatures ? 'Show Top 8' : `Show All (${totalMatchingSigsInGroup})`}
              </button>
            )}
          </div>
        </div>

        {sameStockSigs.length === 0 ? (
          <div className="p-3 rounded bg-[#070b12] border border-slate-800 text-xs font-mono text-slate-400">
            No completed T0..T+5 historical events recorded for {intel.symbol} yet (NOT_EVALUABLE).
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            {visibleSignatures.map((s) => {
              const secPrior = sectorMap.get(s.canonical_event_key);
              const uniPrior = univMap.get(s.canonical_event_key);
              const isSelected = activeKey === s.canonical_event_key;
              return (
                <button
                  key={s.signature_id}
                  type="button"
                  onClick={() => handleSelectSignatureCard(s.canonical_event_key)}
                  className={`flex flex-col items-stretch w-full text-left p-3 rounded-lg bg-[#070b12] border transition-colors gap-2 ${
                    isSelected
                      ? 'border-sky-400 ring-1 ring-sky-400/40 bg-sky-500/5'
                      : 'border-slate-800 hover:border-slate-600'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-1.5 font-mono">
                    <div>
                      <strong className="text-white text-xs flex items-center gap-1.5">
                        <span>{prettyKey(s.canonical_event_key)}</span>
                        {isSelected && (
                          <span className="text-[9px] px-1.5 py-0.2 rounded bg-sky-500/20 text-sky-300 border border-sky-400/40">
                            ACTIVE
                          </span>
                        )}
                      </strong>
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

      {/* 2. Event-Aligned T-5..T+5 Professional Chart (Auto-driven strictly by selected card above — NO redundant selector!) */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-xs font-bold uppercase text-indigo-300">
              Event-Aligned T-10..T+10 Trajectory — {activeKey ? prettyKey(activeKey) : 'Select a Signature Card Above'}
            </h3>
            <span className="text-[10px] font-mono text-slate-400">
              10 working days before &amp; 10 working days after T0 · Automatically synced to selected signature card
            </span>
          </div>
          {activeSig && (
            <span className={`text-[10px] font-mono px-2 py-0.5 rounded border ${tierBadgeClass(activeSig.evidence_tier)}`}>
              {activeSig.evidence_tier} · n={activeSig.sample_n} · Hit {fmtRate(activeSig.hit_rate)}
            </span>
          )}
        </div>
        {renderEventAlignedChart()}
      </div>

      {/* 3. Auto-Synced & Structured-Filter Historical Official Events Table */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-xs font-bold uppercase text-sky-400">
              Historical Official Events &amp; Window Studies ({filteredEvents.length})
            </h3>
            <span className="text-[10px] font-mono text-slate-400">
              Click any event row to expand 10 working days before &amp; 10 working days after (T-10..T+10) with Price, %, Volume, Day, Insight &amp; CSV
            </span>
          </div>

          {/* Structured Filters + Export CSV */}
          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
            <select
              value={activeKey || 'ALL'}
              onChange={(e) => {
                const v = e.target.value;
                if (v === 'ALL') {
                  setUserDeselected(true);
                  setSelectedEventKey(null);
                } else {
                  setUserDeselected(false);
                  setSelectedEventKey(v);
                }
                setPage(1);
                setExpandedEventId(null);
              }}
              aria-label="Filter by event type"
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
            >
              <option value="ALL">All Event Types ({timeline.length})</option>
              {sameStockSigs.map((s) => (
                <option key={s.canonical_event_key} value={s.canonical_event_key}>
                  {prettyKey(s.canonical_event_key)} ({s.sample_n})
                </option>
              ))}
            </select>

            <select
              value={outcomeFilter}
              onChange={(e) => {
                setOutcomeFilter(e.target.value as OutcomeFilter);
                setPage(1);
              }}
              aria-label="Filter by outcome direction"
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
            >
              <option value="ALL">All Outcomes</option>
              <option value="POSITIVE">Positive T0..T+5</option>
              <option value="NEGATIVE">Negative T0..T+5</option>
              <option value="PENDING">Pending Future</option>
            </select>

            <select
              value={sortMode}
              onChange={(e) => {
                setSortMode(e.target.value as SortMode);
                setPage(1);
              }}
              aria-label="Sort events"
              className="bg-[#070b12] border border-slate-700 rounded px-2 py-1 text-slate-200"
            >
              <option value="NEWEST">Newest First</option>
              <option value="BEST_ABN">Best T0..T+5 Abn</option>
              <option value="WORST_ABN">Worst T0..T+5 Abn</option>
              <option value="HIGHEST_RVOL">Highest Day-0 RVol</option>
            </select>

            <button
              type="button"
              onClick={handleDownloadEventsTableCsv}
              className="inline-flex items-center gap-1 px-2 py-1 rounded bg-[#070b12] border border-slate-700 hover:border-sky-500/60 text-sky-300"
              title="Download filtered events table as CSV"
            >
              <Download size={11} aria-hidden="true" focusable="false" />
              <span>CSV</span>
            </button>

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

        {csvNotice && (
          <div className="px-2.5 py-1.5 rounded bg-emerald-500/15 border border-emerald-500/35 text-[11px] font-mono text-emerald-300">
            {csvNotice}
          </div>
        )}

        {pageRows.length === 0 ? (
          <div className="p-3 rounded bg-[#070b12] border border-slate-800 text-xs font-mono text-slate-400">
            No events match the active filters. Try switching Outcome to "All Outcomes" or clicking the active card again to deselect.
          </div>
        ) : (
          <div className="w-full" style={{ overflow: 'hidden' }}>
            <table className="w-full text-[11px] font-mono" style={{ tableLayout: 'fixed', width: '100%' }}>
              <colgroup>
                <col style={{ width: '112px' }} />
                <col />
                <col style={{ width: '78px' }} />
                <col style={{ width: '90px' }} />
                <col style={{ width: '82px' }} />
                <col style={{ width: '68px' }} />
                <col style={{ width: '46px' }} />
                <col style={{ width: '104px' }} />
              </colgroup>
              <thead>
                <tr className="text-slate-400 border-b border-slate-800 text-left">
                  <th className="py-1.5 px-1.5">T0 Session</th>
                  <th className="py-1.5 px-1.5">Event (412-Cat) &amp; Source</th>
                  <th className="py-1.5 px-1 text-right">Pre 10D/5D</th>
                  <th className="py-1.5 px-1 text-right">D0 Gap/Ret</th>
                  <th className="py-1.5 px-1 text-right">T+5 / T+10</th>
                  <th className="py-1.5 px-1 text-right">5D Abn</th>
                  <th className="py-1.5 px-1 text-right">RVol</th>
                  <th className="py-1.5 px-1.5 text-right">Archetype</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {pageRows.map((ev: StockEventTimelineItem) => {
                  const st = ev.study;
                  const isExp = expandedEventId === ev.event_id;
                  const arch = shortArchetype(st?.reaction_archetype);
                  const sessions21 = isExp && st ? extendSessionsTo21Client(st.sessions, ev.reaction_session_date, intel.daily_chart_series) : [];
                  const singleInsight = isExp ? buildSingleEventInsight(ev, sessions21) : null;
                  return (
                    <React.Fragment key={ev.event_id}>
                      <tr
                        onClick={() => setExpandedEventId(isExp ? null : ev.event_id)}
                        className={`hover:bg-slate-800/35 cursor-pointer transition-colors ${isExp ? 'bg-sky-500/5' : ''}`}
                      >
                        <td className="py-1.5 px-1.5 whitespace-nowrap align-top">
                          <div className="text-white font-bold flex items-center gap-1">
                            {isExp ? (
                              <ChevronDown size={11} className="text-sky-400 shrink-0" aria-hidden="true" />
                            ) : (
                              <ChevronRight size={11} className="text-slate-500 shrink-0" aria-hidden="true" />
                            )}
                            <span>{ev.reaction_session_date}</span>
                          </div>
                          <div className="text-[9px] text-slate-500 pl-3.5">
                            {dayNameFromIso(ev.reaction_session_date)} · Ann {ev.announcement_date.slice(5)}
                          </div>
                        </td>
                        <td className="py-1.5 px-1.5 align-top" style={{ overflow: 'hidden', minWidth: 0 }}>
                          <div className="font-sans text-slate-200 truncate" style={{ maxWidth: '100%' }} title={ev.headline}>
                            {ev.headline}
                          </div>
                          <div className="flex flex-wrap items-center gap-1 text-[9px] text-slate-400 mt-0.5">
                            <span className="truncate max-w-[180px]">#{ev.source_event_id} · {prettyKey(ev.canonical_event_key)}</span>
                            {ev.study?.return_basis === 'TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE' && (
                              <span className="px-1 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">TSR +₹{ev.cash_dividend_per_share}</span>
                            )}
                            {ev.study?.return_basis === 'ENTITLEMENT_UNADJUSTED_EXCLUDED' && (
                              <span className="px-1 rounded bg-amber-500/20 text-amber-300 border border-amber-500/35">UNADJ</span>
                            )}
                            {ev.proxy_surprise_tier && ev.proxy_surprise_tier.startsWith('PROXY_') && (
                              <span className="px-1 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/35">{ev.proxy_surprise_tier.replace('PROXY_', '')}</span>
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
                                NSE <ExternalLink size={9} />
                              </a>
                            )}
                          </div>
                        </td>
                        <td className="py-1.5 px-1 text-right text-slate-300 align-top whitespace-nowrap">
                          {(() => {
                            const p10 = getPre10ReturnPct(st?.sessions);
                            return (
                              <>
                                <div>{p10 != null ? fmtPct(p10, 1) : fmtPct(st?.pre_run_t5_t1_pct, 1)}</div>
                                <div className="text-[9px] text-slate-500">5D {fmtPct(st?.pre_run_t5_t1_pct, 1)}</div>
                              </>
                            );
                          })()}
                        </td>
                        <td className="py-1.5 px-1 text-right text-slate-300 align-top whitespace-nowrap">
                          {fmtPct(st?.day0_gap_pct, 1)}/
                          <span className={(st?.day0_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}>
                            {fmtPct(st?.day0_return_pct, 1)}
                          </span>
                        </td>
                        <td className="py-1.5 px-1 text-right align-top whitespace-nowrap">
                          {(() => {
                            const p10 = getPost10ReturnPct(st?.sessions);
                            return (
                              <>
                                <div className={`font-bold ${(st?.t0_t5_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                  {st?.study_status === 'PENDING_FUTURE_SESSIONS' ? 'PEND' : fmtPct(st?.t0_t5_return_pct, 1)}
                                </div>
                                <div className={`text-[9px] ${p10 == null ? 'text-slate-500' : p10 >= 0 ? 'text-emerald-300/80' : 'text-rose-300/80'}`}>
                                  10D {p10 != null ? fmtPct(p10, 1) : '—'}
                                </div>
                              </>
                            );
                          })()}
                        </td>
                        <td className={`py-1.5 px-1 text-right font-bold align-top whitespace-nowrap ${(st?.t0_t5_abn_nifty_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-300'}`}>
                          {st?.study_status === 'PENDING_FUTURE_SESSIONS' ? 'PEND' : fmtPct(st?.t0_t5_abn_nifty_pct)}
                        </td>
                        <td className="py-1.5 px-1 text-right text-slate-300 align-top whitespace-nowrap">
                          {st?.day0_rel_vol_20d != null ? `${st.day0_rel_vol_20d.toFixed(1)}x` : '—'}
                        </td>
                        <td className="py-1.5 px-1.5 text-right align-top whitespace-nowrap">
                          <span
                            title={st?.reaction_archetype || ''}
                            className={`inline-block text-[9px] px-1.5 py-0.5 rounded border ${arch.cls}`}
                          >
                            {arch.label}
                          </span>
                        </td>
                      </tr>
                      {isExp && st && sessions21.length > 0 && (
                        <tr className="bg-[#070b12]">
                          <td colSpan={8} className="p-3 space-y-2.5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div>
                                <div className="text-[11px] text-sky-300 font-bold">
                                  Event Window Study (T-10..T+10 · 10 Working Days Before &amp; After · {sessions21.length} Sessions) — {intel.symbol} · T0 {ev.reaction_session_date} ({dayNameFromIso(ev.reaction_session_date)})
                                </div>
                                <div className="text-[10px] text-slate-400">
                                  Regime {st.market_regime || '—'} · 5D MFE {fmtPct(st.mfe_t5_pct)} / MAE {fmtPct(st.mae_t5_pct)} · Day-0 Delivery {st.day0_delivery_pct != null ? `${st.day0_delivery_pct.toFixed(1)}%` : '—'}
                                </div>
                              </div>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleDownloadSingleEvent2WCsv(ev, sessions21);
                                }}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-[#0b111e] border border-sky-500/40 hover:border-sky-400 text-[10px] text-sky-300"
                              >
                                <Download size={11} aria-hidden="true" focusable="false" />
                                <span>Download T-10..T+10 CSV</span>
                              </button>
                            </div>

                            <div className="rounded border border-slate-800 overflow-hidden">
                              <table className="w-full text-[10px] font-mono">
                                <thead>
                                  <tr className="bg-[#0b111e] text-slate-400 border-b border-slate-800 text-left">
                                    <th className="py-1.5 px-2">Session</th>
                                    <th className="py-1.5 px-2">Date</th>
                                    <th className="py-1.5 px-2">Day</th>
                                    <th className="py-1.5 px-2 text-right">Close (₹)</th>
                                    <th className="py-1.5 px-2 text-right">1D %</th>
                                    <th className="py-1.5 px-2 text-right">Cum % (vs T-1)</th>
                                    <th className="py-1.5 px-2 text-right">Abn vs Nifty</th>
                                    <th className="py-1.5 px-2 text-right">Volume</th>
                                    <th className="py-1.5 px-2 text-right">Rel Vol</th>
                                    <th className="py-1.5 px-2 text-right">Delivery %</th>
                                  </tr>
                                </thead>
                                <tbody className="divide-y divide-slate-800/60">
                                  {sessions21.map((s) => {
                                    const isT0 = s.offset === 0;
                                    const avail = s.status === 'AVAILABLE';
                                    return (
                                      <tr key={s.label} className={isT0 ? 'bg-amber-500/10' : 'hover:bg-slate-800/25'}>
                                        <td className={`py-1 px-2 font-bold ${isT0 ? 'text-amber-300' : s.offset < 0 ? 'text-slate-300' : 'text-sky-200'}`}>
                                          {s.label}{isT0 ? ' ★' : ''}{s.offset === 5 ? <span className="ml-1 text-[8px] px-1 rounded bg-indigo-500/20 text-indigo-300">5D</span> : null}
                                        </td>
                                        <td className="py-1 px-2 text-slate-300">{s.trade_date || '—'}</td>
                                        <td className="py-1 px-2 text-sky-300">{s.day_of_week || dayNameFromIso(s.trade_date)}</td>
                                        <td className="py-1 px-2 text-right text-white">
                                          {avail && s.close_adj != null ? `₹${s.close_adj.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—'}
                                        </td>
                                        <td className={`py-1 px-2 text-right font-bold ${!avail ? 'text-amber-300' : (s.adj_return_pct ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                          {avail ? fmtPct(s.adj_return_pct, 2) : (s.status === 'PENDING_FUTURE_SESSION' ? 'PENDING' : '—')}
                                        </td>
                                        <td className={`py-1 px-2 text-right ${(s.cum_return_from_tm1_pct ?? 0) >= 0 ? 'text-emerald-200' : 'text-rose-200'}`}>
                                          {avail ? fmtPct(s.cum_return_from_tm1_pct, 2) : '—'}
                                        </td>
                                        <td className={`py-1 px-2 text-right ${(s.abn_nifty_pct ?? 0) >= 0 ? 'text-sky-300' : 'text-rose-300'}`}>
                                          {avail ? fmtPct(s.abn_nifty_pct, 2) : '—'}
                                        </td>
                                        <td className="py-1 px-2 text-right text-slate-300">
                                          {avail && s.volume != null ? s.volume.toLocaleString('en-IN') : '—'}
                                        </td>
                                        <td className={`py-1 px-2 text-right ${(s.rel_vol_20d ?? 0) >= 1.5 ? 'text-sky-300 font-bold' : 'text-slate-300'}`}>
                                          {avail && s.rel_vol_20d != null ? `${s.rel_vol_20d.toFixed(2)}x` : '—'}
                                        </td>
                                        <td className="py-1 px-2 text-right text-slate-300">
                                          {avail && s.delivery_pct != null ? `${s.delivery_pct.toFixed(1)}%` : '—'}
                                        </td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>

                            {singleInsight && (
                              <div className="p-2.5 rounded bg-[#0b111e] border border-slate-800 space-y-1 text-[11px]">
                                <div className="font-mono text-[10px] font-bold uppercase text-indigo-300">
                                  Event T-10..T+10 Price, Volume &amp; Correlation Takeaway
                                </div>
                                <p className="font-sans text-slate-200 leading-relaxed">{singleInsight.take}</p>
                                <p className="font-mono text-[10px] text-slate-400">{singleInsight.corrNote}</p>
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 4. Universe Conditional Event-Response Slices (with plain-English explainer & card sync!) */}
      {allCondSigs.length > 0 && (
        <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-bold uppercase text-emerald-300 flex items-center gap-1.5">
                <Info size={13} aria-hidden="true" focusable="false" />
                <span>Universe Conditional Event-Response Slices (Growth Proxy, Pre-Run-Up, Volume &amp; Regime)</span>
              </h3>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Pools all 501 stocks to test how <strong>pre-event conditions known before T+1</strong> (XBRL YoY/QoQ growth, pre-run rally vs flat base, Day-0 volume surge, and market regime) change post-event T0..T+5 drift.
              </p>
            </div>
            <div className="flex items-center gap-2 font-mono text-[10px]">
              {matchingCondSigs.length > 0 && (
                <button
                  type="button"
                  onClick={() => setShowAllCondSlices((v) => !v)}
                  className="px-2 py-0.5 rounded bg-[#070b12] border border-slate-700 text-sky-300 hover:border-sky-500/50"
                >
                  {showAllCondSlices ? `Focus on ${prettyKey(activeKey || '')}` : `Show All Universe Slices (${allCondSigs.length})`}
                </button>
              )}
              <span className="text-slate-400">BH-FDR · OOS n &gt;= 10</span>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-[10px]">
            {condSigsToShow.map((cs) => (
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

      {/* 5. Zero-Leakage T0 -> T+1..T+5 Adaptive Motifs (with plain-English explainer!) */}
      {(intel.adaptive_motifs || []).length > 0 && (
        <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-bold uppercase text-purple-300 flex items-center gap-1.5">
                <Sparkles size={13} aria-hidden="true" focusable="false" />
                <span>Zero-Leakage T0-State → Future (T+1..T+5) Adaptive Motifs (OOS Holdout Tested)</span>
              </h3>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Unsupervised clusters built strictly from <strong>T0 observable state</strong> (pre-run, Day-0 gap/return, RVol, delivery — zero post-event leakage) and evaluated on unseen future T+1..T+5 outcomes in chronological OOS holdout.
              </p>
            </div>
            <span className="text-[10px] font-mono text-slate-400">Never alters 100-pt weights</span>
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
