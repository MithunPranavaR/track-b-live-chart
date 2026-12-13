import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Compass, Layers, ShieldAlert, TrendingUp, ZoomIn } from 'lucide-react';
import { getStockMultiRangeChart } from '../../lib/nse-swing-api';
import type {
  ChartPatternDetectionItem,
  ChartRangeKey,
  PatternCatalogue72Entry,
  StockMultiRangeChartResponse,
  StockPatternEventIntelResponse,
} from '../../types/nse-swing';

interface Props {
  intel: StockPatternEventIntelResponse | null;
  loading: boolean;
  error: string | null;
}

const CHART_RANGES: ChartRangeKey[] = ['1M', '3M', '6M', '1Y', '3Y', '5Y', 'MAX'];
const ACTIVE_STATES = new Set(['FORMING', 'CONFIRMED']);

type FamilyBucket = 'ALL' | 'CHART_PATTERNS' | 'PRICE_STRUCTURE' | 'CANDLESTICK';

const fmtInr = (v: number | null | undefined) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const statePillClass = (state: string) => {
  switch (state) {
    case 'CONFIRMED':
      return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
    case 'TARGET_HIT':
      return 'bg-teal-500/20 text-teal-200 border-teal-500/45';
    case 'COMPLETED_UNCONFIRMED':
      return 'bg-sky-500/20 text-sky-300 border-sky-500/40';
    case 'FORMING':
      return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
    case 'FAILED':
      return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
    case 'EXPIRED':
      return 'bg-slate-800/90 text-slate-400 border-slate-700';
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

const matchesFamilyBucket = (family: string, bucket: FamilyBucket): boolean => {
  if (bucket === 'ALL') return true;
  if (bucket === 'CHART_PATTERNS') return family === 'reversal' || family === 'continuation' || family === 'harmonic';
  if (bucket === 'PRICE_STRUCTURE') return family === 'price_structure';
  return family === 'candlestick';
};

const BOUNDARY_LINE_PATTERNS = new Set([
  'ascending_triangle',
  'descending_triangle',
  'symmetrical_triangle',
  'falling_wedge',
  'rising_wedge',
  'wedge_breakout',
  'bull_flag',
  'bear_flag',
  'bull_pennant',
  'bear_pennant',
  'bullish_rectangle',
  'bearish_rectangle',
  'ascending_channel',
  'descending_channel',
  'horizontal_channel',
  'broadening_formation',
  'broadening_top',
  'broadening_bottom',
  'megaphone_pattern',
  'diamond_bottom',
  'diamond_top',
]);

const CATALOGUE_SECTIONS: Array<{ key: string; title: string; subtitle: string }> = [
  { key: 'reversal', title: '1. Reversal Patterns (1–16)', subtitle: 'Bullish & bearish trend-reversal structures (W/M, H&S, wedges, diamonds, islands, bump-and-run)' },
  { key: 'continuation', title: '2. Continuation Patterns (17–32)', subtitle: 'Consolidation & trend-resumption breakouts (flags, pennants, triangles, rectangles, cup & handle, channels)' },
  { key: 'price_structure', title: '3. Price-Structure Patterns (33–48)', subtitle: 'Market structure, volatility contractions & failed breaks (HH/HL, compression/coil, V-bottom, SFP, inside/outside bars)' },
  { key: 'harmonic', title: '4. Harmonic Patterns (49–58)', subtitle: 'Fibonacci swing ratios (AB=CD, Gartley, Bat, Butterfly, Crab, Deep Crab, Cypher, Shark, 5-0, Three Drives)' },
  { key: 'candlestick', title: '5. Candlestick Patterns (59–72 · Context Only)', subtitle: 'Single, two, three & multi-candle formations displayed strictly as context (never standalone triggers)' },
];

type TfFilterKey = 'ALL' | '1M' | '1W' | '1D' | '1H' | '15M';
const ALL_TFS: Array<'1M' | '1W' | '1D' | '1H' | '15M'> = ['1M', '1W', '1D', '1H', '15M'];
const MIN_OVERLAY_WIDTH_PX = 40;

export const PatternIntelligencePanel: React.FC<Props> = ({ intel, loading, error }) => {
  const [selectedTf, setSelectedTf] = useState<TfFilterKey>('ALL');
  const [familyBucket, setFamilyBucket] = useState<FamilyBucket>('ALL');
  const [showAliases, setShowAliases] = useState(false);
  const [showInactive, setShowInactive] = useState(false);
  const [activeOverlayId, setActiveOverlayId] = useState<string | null>(null);
  const [overlayCleared, setOverlayCleared] = useState(false);
  const [chartRange, setChartRange] = useState<ChartRangeKey>('6M');
  const [useLogScale, setUseLogScale] = useState(false);
  const [zoomedToPattern, setZoomedToPattern] = useState(false);
  const [rangeCache, setRangeCache] = useState<Partial<Record<ChartRangeKey, StockMultiRangeChartResponse>>>({});
  const [rangeLoading, setRangeLoading] = useState(false);
  const [showEventPins, setShowEventPins] = useState(true);
  const [catalogueOpen, setCatalogueOpen] = useState(false);

  const rangeCacheRef = useRef<Partial<Record<ChartRangeKey, StockMultiRangeChartResponse>>>({});
  const reqIdRef = useRef(0);

  // Reset range cache & UI controls when switching symbols or scans
  useEffect(() => {
    reqIdRef.current += 1;
    rangeCacheRef.current = {};
    setRangeCache({});
    setChartRange('6M');
    setSelectedTf('ALL');
    setUseLogScale(false);
    setZoomedToPattern(false);
    setActiveOverlayId(null);
    setOverlayCleared(false);
    setShowInactive(false);
    setShowEventPins(true);
    setRangeLoading(false);
  }, [intel?.symbol, intel?.scan_id]);

  // Fetch multi-range chart data whenever range changes without ever leaving LOADING stuck
  useEffect(() => {
    if (!intel?.symbol) {
      setRangeLoading(false);
      return;
    }
    if (chartRange === '6M' && (intel.daily_chart_series || []).length > 0 && !rangeCacheRef.current['6M']) {
      setRangeLoading(false);
      return;
    }
    if (rangeCacheRef.current[chartRange]) {
      setRangeLoading(false);
      return;
    }
    const myReqId = ++reqIdRef.current;
    setRangeLoading(true);
    getStockMultiRangeChart(intel.symbol, chartRange, intel.scan_id)
      .then((res) => {
        if (reqIdRef.current === myReqId) {
          rangeCacheRef.current = { ...rangeCacheRef.current, [chartRange]: res };
          setRangeCache((prev) => ({ ...prev, [chartRange]: res }));
        }
      })
      .catch(() => {
        // Gracefully keep current candles on transient error
      })
      .finally(() => {
        if (reqIdRef.current === myReqId) {
          setRangeLoading(false);
        }
      });
  }, [intel?.symbol, intel?.scan_id, intel?.daily_chart_series, chartRange]);

  const byTf = intel?.patterns_by_timeframe || { '1M': [], '1W': [], '1D': [], '1H': [], '15M': [] };

  // Active 1M, 1W, and 1D structural patterns (non-candlestick) eligible as default overlays
  const activeChartablePatterns = useMemo(() => {
    const mList = (byTf['1M'] || []).filter((d) => d.is_primary_in_cluster && d.pattern_family !== 'candlestick' && ACTIVE_STATES.has(d.state));
    const dList = (byTf['1D'] || []).filter((d) => d.is_primary_in_cluster && d.pattern_family !== 'candlestick' && ACTIVE_STATES.has(d.state));
    const wList = (byTf['1W'] || []).filter((d) => d.is_primary_in_cluster && d.pattern_family !== 'candlestick' && ACTIVE_STATES.has(d.state));
    return [...dList, ...wList, ...mList];
  }, [byTf]);

  const allChartablePatterns = useMemo(() => {
    const mList = (byTf['1M'] || []).filter((d) => d.is_primary_in_cluster && d.pattern_family !== 'candlestick');
    const dList = (byTf['1D'] || []).filter((d) => d.is_primary_in_cluster && d.pattern_family !== 'candlestick');
    const wList = (byTf['1W'] || []).filter((d) => d.is_primary_in_cluster && d.pattern_family !== 'candlestick');
    return [...dList, ...wList, ...mList];
  }, [byTf]);

  const selectedOverlay: ChartPatternDetectionItem | null = useMemo(() => {
    if (overlayCleared) return null;
    if (activeOverlayId) {
      const pool = showInactive ? allChartablePatterns : activeChartablePatterns;
      const found = pool.find((d) => d.pattern_detection_id === activeOverlayId);
      if (found) return found;
    }
    if (!activeChartablePatterns.length) return null;
    return activeChartablePatterns.find((d) => d.timeframe === '1D' && d.pivots.length >= 2) || activeChartablePatterns[0];
  }, [activeChartablePatterns, allChartablePatterns, activeOverlayId, overlayCleared, showInactive]);

  const inactiveCount = useMemo(() => {
    let cnt = 0;
    for (const tf of ALL_TFS) {
      for (const d of byTf[tf] || []) {
        if (!showAliases && !d.is_primary_in_cluster) continue;
        if (!ACTIVE_STATES.has(d.state)) cnt += 1;
      }
    }
    return cnt;
  }, [byTf, showAliases]);

  const aliasCount = useMemo(() => {
    let cnt = 0;
    for (const tf of ALL_TFS) {
      for (const d of byTf[tf] || []) {
        if (!showInactive && !ACTIVE_STATES.has(d.state)) continue;
        if (!d.is_primary_in_cluster) cnt += 1;
      }
    }
    return cnt;
  }, [byTf, showInactive]);

  const allPrimaryOrAlias = useMemo(() => {
    const items: ChartPatternDetectionItem[] = [];
    for (const tf of ALL_TFS) {
      for (const d of byTf[tf] || []) {
        if (!showAliases && !d.is_primary_in_cluster) continue;
        if (!showInactive && !ACTIVE_STATES.has(d.state)) continue;
        items.push(d);
      }
    }
    return items;
  }, [byTf, showAliases, showInactive]);

  const visiblePatterns = useMemo(() => {
    return allPrimaryOrAlias.filter((d) => {
      if (selectedTf !== 'ALL' && d.timeframe !== selectedTf) return false;
      if (!matchesFamilyBucket(d.pattern_family, familyBucket)) return false;
      return true;
    });
  }, [allPrimaryOrAlias, selectedTf, familyBucket]);

  const familyCounts = useMemo(() => {
    const tfFiltered = selectedTf === 'ALL' ? allPrimaryOrAlias : allPrimaryOrAlias.filter((d) => d.timeframe === selectedTf);
    return {
      ALL: tfFiltered.length,
      CHART_PATTERNS: tfFiltered.filter((d) => matchesFamilyBucket(d.pattern_family, 'CHART_PATTERNS')).length,
      PRICE_STRUCTURE: tfFiltered.filter((d) => matchesFamilyBucket(d.pattern_family, 'PRICE_STRUCTURE')).length,
      CANDLESTICK: tfFiltered.filter((d) => matchesFamilyBucket(d.pattern_family, 'CANDLESTICK')).length,
    };
  }, [allPrimaryOrAlias, selectedTf]);

  const handleSelectRange = (rng: ChartRangeKey) => {
    setChartRange(rng);
    setZoomedToPattern(false);
    // P4: Log scale defaults ON for 5Y and MAX, OFF for shorter horizons
    setUseLogScale(rng === '5Y' || rng === 'MAX');
    // P4: Sync TF filter pill to matching range timeframe (3Y/5Y -> 1W, MAX -> 1M, shorter -> ALL)
    if (rng === 'MAX') {
      setSelectedTf('1M');
      setShowEventPins(false);
    } else if (rng === '3Y' || rng === '5Y') {
      setSelectedTf('1W');
      setShowEventPins(false);
    } else {
      setSelectedTf('ALL');
      setShowEventPins(true);
    }
  };

  const handleTogglePatternOverlay = (det: ChartPatternDetectionItem) => {
    if (det.timeframe !== '1D' && det.timeframe !== '1W' && det.timeframe !== '1M') return;
    if (!overlayCleared && selectedOverlay?.pattern_detection_id === det.pattern_detection_id) {
      setOverlayCleared(true);
      setActiveOverlayId(null);
      setZoomedToPattern(false);
      return;
    }
    setOverlayCleared(false);
    setActiveOverlayId(det.pattern_detection_id);
    setZoomedToPattern(false);
    if (det.timeframe === '1M') {
      setChartRange('MAX');
      setUseLogScale(true);
      setShowEventPins(false);
    } else if (det.timeframe === '1W' && (chartRange === '1M' || chartRange === '3M' || chartRange === '6M')) {
      setChartRange('3Y');
      setUseLogScale(false);
      setShowEventPins(false);
    } else if (det.timeframe === '1D' && (chartRange === '5Y' || chartRange === 'MAX')) {
      setChartRange('6M');
      setUseLogScale(false);
      setShowEventPins(true);
    }
  };

  const handleZoomToPattern = () => {
    if (!selectedOverlay) return;
    if (zoomedToPattern) {
      setZoomedToPattern(false);
      return;
    }
    // Ensure the underlying candle resolution matches the pattern's timeframe
    if (selectedOverlay.timeframe === '1M' && chartRange !== 'MAX') {
      setChartRange('MAX');
      setUseLogScale(true);
      setShowEventPins(false);
    } else if (selectedOverlay.timeframe === '1W' && chartRange !== '3Y' && chartRange !== '5Y') {
      setChartRange('3Y');
      setUseLogScale(false);
      setShowEventPins(false);
    } else if (selectedOverlay.timeframe === '1D' && (chartRange === '3Y' || chartRange === '5Y' || chartRange === 'MAX')) {
      setChartRange('1Y');
      setUseLogScale(false);
    }
    setZoomedToPattern(true);
  };

  const activeRangeData = rangeCache[chartRange];
  const fallbackSeries = intel?.daily_chart_series || [];
  const rawSeries = activeRangeData?.candles || fallbackSeries;

  // P4 Zoom-to-pattern slicing (must stay above early returns to obey React Rules of Hooks!)
  const series = useMemo(() => {
    if (!zoomedToPattern || !selectedOverlay || rawSeries.length < 8) return rawSeries;
    const pDates: string[] = [];
    if (selectedOverlay.formation_started_at) pDates.push(selectedOverlay.formation_started_at.slice(0, 10));
    if (selectedOverlay.formation_ended_at) pDates.push(selectedOverlay.formation_ended_at.slice(0, 10));
    if (selectedOverlay.detected_at) pDates.push(selectedOverlay.detected_at.slice(0, 10));
    if (selectedOverlay.confirmed_at) pDates.push(selectedOverlay.confirmed_at.slice(0, 10));
    for (const p of selectedOverlay.pivots || []) {
      if (p.time) pDates.push(p.time.slice(0, 10));
    }
    if (pDates.length === 0) return rawSeries;
    pDates.sort();
    const minD = pDates[0];
    const maxD = pDates[pDates.length - 1];
    let sIdx = rawSeries.findIndex((b) => b.date >= minD);
    if (sIdx < 0) sIdx = 0;
    let eIdx = rawSeries.length - 1;
    for (let i = rawSeries.length - 1; i >= 0; i--) {
      if (rawSeries[i].date <= maxD) {
        eIdx = i;
        break;
      }
    }
    if (eIdx < sIdx) eIdx = Math.min(rawSeries.length - 1, sIdx + 10);
    const patLen = Math.max(6, eIdx - sIdx + 1);
    const pad = Math.max(4, Math.round(patLen * 0.25));
    const sliceStart = Math.max(0, sIdx - pad);
    const sliceEnd = Math.min(rawSeries.length, eIdx + pad + 1);
    const sliced = rawSeries.slice(sliceStart, sliceEnd);
    return sliced.length >= 4 ? sliced : rawSeries;
  }, [rawSeries, zoomedToPattern, selectedOverlay]);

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

  const flags = activeRangeData?.event_flags_on_chart || intel.event_flags_on_chart || [];
  const candleResolution = activeRangeData?.candle_resolution || '1D';
  const seamAudit = activeRangeData?.seam_audit || intel.seam_audit || null;
  const periodRet = zoomedToPattern
    ? series.length >= 2 && series[0].open > 0
      ? Number((((series[series.length - 1].close - series[0].open) / series[0].open) * 100).toFixed(2))
      : null
    : activeRangeData?.period_return_pct ??
      (series.length >= 2 && series[0].open > 0
        ? Number((((series[series.length - 1].close - series[0].open) / series[0].open) * 100).toFixed(2))
        : null);
  const periodHigh = zoomedToPattern
    ? series.length
      ? Math.max(...series.map((b) => b.high))
      : null
    : activeRangeData?.period_high ?? (series.length ? Math.max(...series.map((b) => b.high)) : null);
  const periodLow = zoomedToPattern
    ? series.length
      ? Math.min(...series.map((b) => b.low))
      : null
    : activeRangeData?.period_low ?? (series.length ? Math.min(...series.map((b) => b.low)) : null);

  const renderOverlayChart = () => {
    if (series.length < 3) {
      return (
        <div className="p-5 text-center text-xs font-mono text-slate-400 bg-[#070b12] rounded border border-slate-800">
          Insufficient price bars to render pattern &amp; event overlay chart.
        </div>
      );
    }
    const W = 880;
    const H = 260;
    const padL = 62;
    const padR = 76;
    const padT = 22;
    const padB = 26;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const prices: number[] = [];
    for (const b of series) {
      if (b.low > 0) prices.push(b.low);
      if (b.high > 0) prices.push(b.high);
    }
    const dataMax = Math.max(...prices);
    const dataMin = Math.min(...prices);

    const dateIdx = new Map<string, number>();
    series.forEach((b, i) => dateIdx.set(b.date, i));

    // Resolve any persisted date strictly onto visible candles (returns null if outside current range)
    const resolveBarIdx = (iso: string): number | null => {
      if (!iso) return null;
      const d10 = iso.slice(0, 10);
      const exact = dateIdx.get(d10);
      if (exact != null) return exact;
      if (series.length === 0 || d10 < series[0].date || d10 > series[series.length - 1].date) return null;
      for (let i = 0; i < series.length; i++) {
        const b = series[i];
        const ps = (b as any).period_start || b.date;
        if (ps <= d10 && d10 <= b.date) return i;
        if (b.date >= d10) return i;
      }
      return null;
    };

    const getX = (i: number) => padL + (i / Math.max(1, series.length - 1)) * plotW;

    // Map ONLY persisted defining pivots, preserving original stable `p.label` (independent of visible range!)
    const rawPersistedPivots = selectedOverlay?.pivots || [];
    const mappedPivots = rawPersistedPivots
      .map((p, origIdx) => ({
        ...p,
        origIdx,
        stableLabel: p.label || `${p.kind === 'HIGH' ? 'H' : 'L'}${origIdx + 1}`,
        barIdx: resolveBarIdx(p.time),
      }))
      .filter((p): p is { time: string; price: number; kind: string; label?: string; origIdx: number; stableLabel: string; barIdx: number } => p.barIdx != null);

    // Resolve persisted boundary lines (upper_line / lower_line / neckline_points) from saved overlay JSON
    const ovlObj = (selectedOverlay?.overlay || {}) as Record<string, any>;
    const resolveLine = (pts: any): Array<{ barIdx: number; price: number }> | null => {
      if (!Array.isArray(pts) || pts.length < 2) return null;
      const mapped = pts
        .map((pt: any) => ({ barIdx: resolveBarIdx(String(pt?.time || '')), price: Number(pt?.price) }))
        .filter((pt): pt is { barIdx: number; price: number } => pt.barIdx != null && Number.isFinite(pt.price));
      return mapped.length >= 2 ? [mapped[0], mapped[mapped.length - 1]] : null;
    };

    const drawBoundaries = Boolean(selectedOverlay && BOUNDARY_LINE_PATTERNS.has(selectedOverlay.pattern_id));
    let upperLine = drawBoundaries ? resolveLine(ovlObj.upper_line) : null;
    let lowerLine = drawBoundaries ? resolveLine(ovlObj.lower_line) : null;
    if (drawBoundaries && (!upperLine || !lowerLine)) {
      const hiPivs = [...mappedPivots.filter((p) => p.kind === 'HIGH')].sort((a, b) => a.barIdx - b.barIdx);
      const loPivs = [...mappedPivots.filter((p) => p.kind === 'LOW')].sort((a, b) => a.barIdx - b.barIdx);
      if (!upperLine && hiPivs.length >= 2) upperLine = [hiPivs[0], hiPivs[hiPivs.length - 1]];
      if (!lowerLine && loPivs.length >= 2) lowerLine = [loPivs[0], loPivs[loPivs.length - 1]];
    }
    const necklinePts = resolveLine(ovlObj.neckline_points);

    // P4 40px width guard: compute overlay pixel span across visible candles
    const allOverlayBarIndices: number[] = [
      ...mappedPivots.map((p) => p.barIdx),
      ...(upperLine ? upperLine.map((p) => p.barIdx) : []),
      ...(lowerLine ? lowerLine.map((p) => p.barIdx) : []),
    ];
    if (selectedOverlay?.formation_started_at) {
      const si = resolveBarIdx(selectedOverlay.formation_started_at);
      if (si != null) allOverlayBarIndices.push(si);
    }
    if (selectedOverlay?.formation_ended_at) {
      const ei = resolveBarIdx(selectedOverlay.formation_ended_at);
      if (ei != null) allOverlayBarIndices.push(ei);
    }

    let overlayHiddenReason: string | null = null;
    let showGeometryOnPlot = Boolean(selectedOverlay);
    if (selectedOverlay) {
      if (allOverlayBarIndices.length === 0) {
        showGeometryOnPlot = false;
        overlayHiddenReason = `Selected [${selectedOverlay.timeframe}] ${selectedOverlay.pattern_name} lies outside the visible ${chartRange} window`;
      } else {
        const minX = getX(Math.min(...allOverlayBarIndices));
        const maxX = getX(Math.max(...allOverlayBarIndices));
        const widthPx = Math.abs(maxX - minX);
        if (widthPx < MIN_OVERLAY_WIDTH_PX && (mappedPivots.length >= 2 || upperLine || lowerLine)) {
          showGeometryOnPlot = false;
          overlayHiddenReason = `Selected [${selectedOverlay.timeframe}] ${selectedOverlay.pattern_name} spans only ${Math.round(widthPx)}px (< ${MIN_OVERLAY_WIDTH_PX}px) on ${chartRange}`;
        }
      }
    }

    // P0 y-domain rule: ONLY TRG and INV of an ACTIVE visible overlay may adjust y-domain (never TGT, never failed/hidden)
    const overlayIsActive = Boolean(selectedOverlay && ACTIVE_STATES.has(selectedOverlay.state) && showGeometryOnPlot);
    if (overlayIsActive && selectedOverlay?.trigger_level && selectedOverlay.trigger_level >= dataMin * 0.78 && selectedOverlay.trigger_level <= dataMax * 1.25) {
      prices.push(selectedOverlay.trigger_level);
    }
    if (overlayIsActive && selectedOverlay?.invalidation_level && selectedOverlay.invalidation_level >= dataMin * 0.78 && selectedOverlay.invalidation_level <= dataMax * 1.25) {
      prices.push(selectedOverlay.invalidation_level);
    }
    const minP = Math.max(0.05, Math.min(...prices) * 0.992);
    const maxP = Math.max(...prices) * 1.008;
    const span = Math.max(0.05, maxP - minP);

    // P4 Log-scale y projection (default ON for 5Y & MAX so multi-decade prices stay crisp & legible)
    const logActive = useLogScale && minP > 0 && maxP > minP;
    const logMin = logActive ? Math.log(minP) : 0;
    const logSpan = logActive ? Math.max(1e-6, Math.log(maxP) - logMin) : 1;
    const getY = (p: number) => {
      if (logActive) {
        const clamped = Math.max(minP * 0.5, p);
        return padT + (1 - (Math.log(clamped) - logMin) / logSpan) * plotH;
      }
      return padT + (1 - (p - minP) / span) * plotH;
    };
    const barW = Math.max(1.5, Math.min(7, plotW / series.length - 1.1));

    const levelLine = (val: number | null | undefined, color: string, tag: string, allowEdgeMarker = false) => {
      if (val == null) return null;
      if (val < minP || val > maxP) {
        if (!allowEdgeMarker) return null;
        const above = val > maxP;
        const yEdge = above ? padT + 9 : H - padB - 6;
        return (
          <g key={`${tag}-edge`}>
            <rect x={W - padR + 2} y={yEdge - 8} width={padR - 4} height={12} rx={3} fill="#0b111e" stroke={color} strokeWidth="0.9" />
            <text x={W - padR + 6} y={yEdge + 1} fontSize="8.5" fill={color} fontFamily="monospace" fontWeight="bold">
              {above ? '▲' : '▼'} {tag} {val.toFixed(0)}
            </text>
          </g>
        );
      }
      const y = getY(val);
      return (
        <g key={tag}>
          <line x1={padL} y1={y} x2={W - padR} y2={y} stroke={color} strokeWidth="1.2" strokeDasharray="4 3" />
          <text x={W - padR + 4} y={y + 3} fontSize="9" fill={color} fontFamily="monospace" fontWeight="bold">
            {tag} {val.toFixed(0)}
          </text>
        </g>
      );
    };

    // For sequential (non-boundary) patterns, connect time-sorted defining pivots only (NEVER bow-tie across boundary highs/lows!)
    const sequentialPivots = !drawBoundaries ? [...mappedPivots].sort((a, b) => a.barIdx - b.barIdx) : [];
    const pivotPoints = sequentialPivots
      .map((p) => `${getX(p.barIdx).toFixed(1)},${getY(p.price).toFixed(1)}`)
      .join(' ');

    // Subtle shaded channel polygon between persisted non-crossing boundary lines
    const boundaryPolyPoints =
      drawBoundaries && upperLine && lowerLine
        ? [
            `${getX(upperLine[0].barIdx).toFixed(1)},${getY(upperLine[0].price).toFixed(1)}`,
            `${getX(upperLine[1].barIdx).toFixed(1)},${getY(upperLine[1].price).toFixed(1)}`,
            `${getX(lowerLine[1].barIdx).toFixed(1)},${getY(lowerLine[1].price).toFixed(1)}`,
            `${getX(lowerLine[0].barIdx).toFixed(1)},${getY(lowerLine[0].price).toFixed(1)}`,
          ].join(' ')
        : null;

    const xTickIndices = Array.from(
      new Set([0, Math.floor(series.length / 4), Math.floor(series.length / 2), Math.floor((3 * series.length) / 4), series.length - 1])
    );

    return (
      <div className="space-y-1.5">
        {overlayHiddenReason && (
          <div
            className="px-2.5 py-1.5 rounded bg-sky-500/10 border border-sky-500/35 text-[10px] font-mono text-sky-200 flex flex-wrap items-center justify-between gap-2"
            data-testid="overlay-width-hint"
          >
            <span>{overlayHiddenReason} — overlay auto-hidden to prevent clutter.</span>
            <button
              type="button"
              onClick={handleZoomToPattern}
              className="px-2 py-0.5 rounded bg-sky-600/35 border border-sky-400/60 text-sky-100 font-bold hover:bg-sky-600/50 transition-colors"
            >
              Zoom to pattern
            </button>
          </div>
        )}
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-64 bg-[#070b12] rounded border border-slate-800/90" data-scale={logActive ? 'log' : 'linear'}>
          {/* Horizontal Grid (linear or geometric log ticks) */}
          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = padT + t * plotH;
            const p = logActive ? Math.exp(Math.log(maxP) - t * logSpan) : maxP - t * span;
            return (
              <g key={t}>
                <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="#1e293b" strokeWidth="0.7" />
                <text x={padL - 6} y={y + 3} textAnchor="end" fontSize="9" fill="#64748b" fontFamily="monospace">
                  ₹{p >= 1000 ? p.toFixed(0) : p >= 100 ? p.toFixed(1) : p.toFixed(2)}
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
              <g key={`${b.date}-${i}`}>
                <title>{`${b.date} (${candleResolution}${logActive ? ' · LOG' : ''})\nO: ₹${b.open.toFixed(2)}  H: ₹${b.high.toFixed(2)}\nL: ₹${b.low.toFixed(2)}  C: ₹${b.close.toFixed(2)}\nVol: ${b.volume.toLocaleString('en-IN')}`}</title>
                <line x1={x} y1={getY(b.high)} x2={x} y2={getY(b.low)} stroke={col} strokeWidth="1" opacity="0.85" />
                <rect x={x - barW / 2} y={yTop} width={barW} height={Math.max(1.2, yBot - yTop)} fill={col} opacity="0.9" />
              </g>
            );
          })}

          {/* Persisted Structural Boundary Band & Trendlines (NO crossing zig-zag lines!) */}
          {showGeometryOnPlot && boundaryPolyPoints && (
            <polygon
              points={boundaryPolyPoints}
              fill={selectedOverlay?.direction === 'BEARISH' ? '#fb7185' : '#38bdf8'}
              fillOpacity="0.08"
            />
          )}
          {showGeometryOnPlot && upperLine && (
            <line
              x1={getX(upperLine[0].barIdx)}
              y1={getY(upperLine[0].price)}
              x2={getX(upperLine[1].barIdx)}
              y2={getY(upperLine[1].price)}
              stroke="#f59e0b"
              strokeWidth="1.7"
              strokeDasharray="5 3"
            />
          )}
          {showGeometryOnPlot && lowerLine && (
            <line
              x1={getX(lowerLine[0].barIdx)}
              y1={getY(lowerLine[0].price)}
              x2={getX(lowerLine[1].barIdx)}
              y2={getY(lowerLine[1].price)}
              stroke="#38bdf8"
              strokeWidth="1.7"
              strokeDasharray="5 3"
            />
          )}
          {showGeometryOnPlot && necklinePts && (
            <line
              x1={getX(necklinePts[0].barIdx)}
              y1={getY(necklinePts[0].price)}
              x2={getX(necklinePts[1].barIdx)}
              y2={getY(necklinePts[1].price)}
              stroke="#38bdf8"
              strokeWidth="1.4"
              strokeDasharray="4 3"
            />
          )}

          {/* Sequential Defining Pivot Polyline (W, M, H&S, Triple, Harmonics, Cup/Rounding, 1-2-3, V-Bottom) */}
          {showGeometryOnPlot && sequentialPivots.length >= 2 && (
            <polyline
              points={pivotPoints}
              fill="none"
              stroke={selectedOverlay?.direction === 'BEARISH' ? '#fb7185' : '#38bdf8'}
              strokeWidth="2"
              strokeLinejoin="round"
              strokeOpacity="0.9"
            />
          )}

          {/* Defining Pivot Dots with Range-Invariant Persisted Labels */}
          {showGeometryOnPlot && mappedPivots.map((p) => {
            const cx = getX(p.barIdx);
            const cy = getY(p.price);
            return (
              <g key={`${p.time}-${p.origIdx}`}>
                <title>{`${p.stableLabel}: ₹${p.price.toFixed(2)} on ${p.time.slice(0, 10)}`}</title>
                <circle cx={cx} cy={cy} r="3.6" fill={p.kind === 'HIGH' ? '#f59e0b' : '#38bdf8'} stroke="#070b12" strokeWidth="1" />
                <text
                  x={cx}
                  y={p.kind === 'HIGH' ? cy - 6 : cy + 11}
                  textAnchor="middle"
                  fontSize="8"
                  fontWeight="bold"
                  fill={p.kind === 'HIGH' ? '#fcd34d' : '#7dd3fc'}
                  fontFamily="monospace"
                >
                  {p.stableLabel}
                </text>
              </g>
            );
          })}

          {/* Trigger / Invalidation / Measured Target Levels (shown only when overlay is visible on current range) */}
          {showGeometryOnPlot && selectedOverlay && levelLine(selectedOverlay.trigger_level, '#38bdf8', 'TRG')}
          {showGeometryOnPlot && selectedOverlay && levelLine(selectedOverlay.invalidation_level, '#f43f5e', 'INV')}
          {showGeometryOnPlot && selectedOverlay && levelLine(selectedOverlay.measured_target, '#10b981', 'TGT', true)}

          {/* Official Event Flag Pins on Chart */}
          {showEventPins && flags.map((fl) => {
            const ci = dateIdx.get(fl.date);
            if (ci == null) return null;
            const x = getX(ci);
            const bar = series[ci];
            const yTop = Math.max(padT + 6, getY(bar.high) - 10);
            const pinCol =
              fl.impact_direction === 'POSITIVE' ? '#10b981' : fl.impact_direction === 'NEGATIVE' ? '#f43f5e' : '#f59e0b';
            return (
              <g key={fl.event_id} className="cursor-pointer">
                <title>{`${fl.event_date || fl.date} · ${fl.label}\n${fl.headline}${fl.t0_t5_abn_nifty_pct != null ? `\nT0..T+5 Abn vs Nifty: ${fl.t0_t5_abn_nifty_pct >= 0 ? '+' : ''}${fl.t0_t5_abn_nifty_pct}%` : ''}`}</title>
                <line x1={x} y1={yTop + 5} x2={x} y2={H - padB} stroke={pinCol} strokeWidth="0.7" strokeDasharray="2 3" opacity="0.45" />
                <circle cx={x} cy={yTop} r="5.5" fill={pinCol} fillOpacity="0.22" stroke={pinCol} strokeWidth="1.2" />
                <text x={x} y={yTop + 3} textAnchor="middle" fontSize="7.5" fontWeight="bold" fill={pinCol} fontFamily="monospace">
                  E
                </text>
              </g>
            );
          })}

          {/* X Axis Date Labels */}
          {xTickIndices.map((idx) => (
            <text key={idx} x={getX(idx)} y={H - 8} textAnchor="middle" fontSize="9" fill="#64748b" fontFamily="monospace">
              {series[idx]?.date}
            </text>
          ))}
        </svg>
      </div>
    );
  };

  const tfCounts: Record<TfFilterKey, number> = {
    ALL: allPrimaryOrAlias.length,
    '1M': allPrimaryOrAlias.filter((d) => d.timeframe === '1M').length,
    '1W': allPrimaryOrAlias.filter((d) => d.timeframe === '1W').length,
    '1D': allPrimaryOrAlias.filter((d) => d.timeframe === '1D').length,
    '1H': allPrimaryOrAlias.filter((d) => d.timeframe === '1H').length,
    '15M': allPrimaryOrAlias.filter((d) => d.timeframe === '15M').length,
  };

  const catalogue72: PatternCatalogue72Entry[] = intel.pattern_catalogue_72 || [];
  const activeCatCount = catalogue72.filter((c) => c.status_on_stock === 'DETECTED').length;

  const netRead = intel.net_read;
  const netBiasClass = (b: string) => {
    if (b === 'BULLISH') return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/45';
    if (b === 'BEARISH') return 'bg-rose-500/20 text-rose-300 border-rose-500/45';
    if (b === 'MIXED') return 'bg-amber-500/20 text-amber-200 border-amber-500/45';
    return 'bg-slate-800 text-slate-300 border-slate-700';
  };

  return (
    <div className="space-y-4">
      {/* P1 Per-Stock Net Read Strip (Active Primaries Only — Informational, Zero Score Impact) */}
      {netRead && (
        <div
          className="p-3.5 rounded-lg bg-[#0b111e] border border-sky-500/35 space-y-2.5"
          data-testid="pattern-net-read-strip"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center font-mono" style={{ gap: '8px' }}>
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">NET READ</span>
              <span className={`px-2 py-0.5 rounded border text-[11px] font-bold ${netBiasClass(netRead.bias)}`}>
                {netRead.bias === 'BEARISH' ? 'BEARISH · RISK WARN' : netRead.bias}
              </span>
              <span className="text-xs text-slate-100 font-sans font-medium">{netRead.headline}</span>
            </div>
            <span className="text-[10px] font-mono text-slate-500">
              {netRead.active_primary_count} active primary · Bull wt {netRead.bullish_weight.toFixed(1)} · Bear risk wt {netRead.bearish_risk_weight.toFixed(1)}
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-[10px]">
            <div className="p-2 rounded bg-[#070b12] border border-slate-800 space-y-1">
              <span className="text-[9px] uppercase text-slate-500 block">KEY LEVELS (UP TO 3)</span>
              {netRead.key_levels.length > 0 ? (
                netRead.key_levels.map((kl, idx) => (
                  <div key={`${kl.kind}-${idx}`} className="flex items-center justify-between gap-2">
                    <span className="text-slate-400 truncate" title={kl.label}>{kl.label}</span>
                    <span className={kl.kind.includes('INVALIDATION') || kl.kind.includes('BEAR_BREAKDOWN') ? 'text-rose-300 font-bold' : 'text-sky-300 font-bold'}>
                      {fmtInr(kl.price)} ({kl.distance_pct >= 0 ? '+' : ''}{kl.distance_pct.toFixed(1)}%)
                    </span>
                  </div>
                ))
              ) : (
                <span className="text-slate-500">No active trigger/invalidation levels</span>
              )}
            </div>

            <div className="p-2 rounded bg-[#070b12] border border-slate-800 space-y-1">
              <span className="text-[9px] uppercase text-slate-500 block">WHAT FLIPS IT</span>
              <div className="text-slate-200 font-sans text-[11px] leading-snug">{netRead.what_flips_it}</div>
            </div>

            <div className="p-2 rounded bg-[#070b12] border border-slate-800 space-y-1">
              <span className="text-[9px] uppercase text-slate-500 block">
                CONFLICTS ({netRead.resolved_conflicts.length})
              </span>
              {netRead.resolved_conflicts.length > 0 ? (
                netRead.resolved_conflicts.slice(0, 2).map((cf, idx) => (
                  <div key={idx} className="text-[10px] leading-snug text-amber-200/90">
                    <strong>{cf.winner}</strong> vs {cf.loser} — <span className="text-slate-400">{cf.reason}</span>
                  </div>
                ))
              ) : (
                <span className="text-emerald-300/90">No directional conflicts among active primaries.</span>
              )}
            </div>
          </div>

          <div className="text-[9px] font-mono text-slate-500">{netRead.policy_note}</div>
        </div>
      )}

      {/* Policy & Timeframe Guidance Header */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase text-sky-400 flex items-center gap-1.5">
            <Compass size={14} aria-hidden="true" focusable="false" />
            <span>72-Entry Chart Pattern Intelligence (v{intel.intel_version} · Multi-Timeframe · Zero ATR)</span>
          </h3>
          <div className="flex flex-wrap font-mono text-[10px]" style={{ gap: '6px' }}>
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

        {intel.intraday_freshness?.is_stale && (
          <div className="p-2 rounded bg-amber-500/10 border border-amber-500/35 text-[10px] font-mono text-amber-200 flex items-start gap-2">
            <AlertTriangle size={13} className="shrink-0 mt-0.5 text-amber-400" aria-hidden="true" focusable="false" />
            <span>
              <strong>Intraday Feed Stale:</strong>{' '}
              {intel.intraday_freshness.warning ||
                `Latest 15M bar ${intel.intraday_freshness.latest_15m_bar_at || 'N/A'} lags scan ${intel.as_of_date} by ${intel.intraday_freshness.lag_sessions ?? '?'} NSE session(s). Stale 1H/15M detections are automatically marked EXPIRED.`}
            </span>
          </div>
        )}
      </div>

      {/* Interactive Multi-Range Chart (1M / 3M / 6M / 1Y / 3Y / 5Y / MAX) with Pattern Overlays + Event Pins */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-xs font-bold uppercase text-slate-200 flex items-center gap-1.5">
              <Layers size={13} className="text-sky-400" aria-hidden="true" focusable="false" />
              <span>Adjusted Chart with Structural Overlays &amp; Event Pins</span>
              <span className="px-1.5 py-0.5 rounded bg-slate-800 text-sky-300 text-[10px] font-mono">
                {zoomedToPattern ? 'ZOOMED' : chartRange} · {candleResolution} · {useLogScale ? 'LOG' : 'LIN'}
              </span>
              {periodRet != null && (
                <span className={`text-[11px] font-mono font-bold ${periodRet >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                  {periodRet >= 0 ? '+' : ''}{periodRet.toFixed(2)}%
                </span>
              )}
              {rangeLoading && <span className="text-[10px] font-mono text-amber-300" data-testid="chart-loading-pill">Loading…</span>}
            </div>
            <div className="text-[10px] font-mono text-slate-400 mt-0.5">
              {series.length > 0 ? `${series[0].date} → ${series[series.length - 1].date} (${series.length} ${candleResolution} bars)` : ''}
              {periodLow != null && periodHigh != null ? ` · Range ${fmtInr(periodLow)}–${fmtInr(periodHigh)}` : ''}
              {activeRangeData?.data_source === 'UPSTOX_V3_HISTORICAL_MERGED' ? ' · Upstox V3 Deep History' : ''}
              {seamAudit && seamAudit.overlap_days > 0 ? (
                <span className={seamAudit.seam_warning ? ' text-amber-300' : ' text-emerald-400/80'}>
                  {` · Seam ${seamAudit.seam_status} (max ${seamAudit.max_divergence_pct.toFixed(2)}% over ${seamAudit.overlap_days}d)`}
                </span>
              ) : null}
            </div>
          </div>

          {/* Range Switcher: 1M | 3M | 6M | 1Y | 3Y | 5Y | MAX + Log Scale + Zoom to Pattern + Event Pins */}
          <div className="flex flex-wrap items-center font-mono text-[10px]" style={{ gap: '8px' }}>
            <div className="inline-flex items-center rounded bg-[#070b12] border border-slate-800 p-0.5" style={{ gap: '2px' }}>
              {CHART_RANGES.map((rng) => (
                <button
                  key={rng}
                  type="button"
                  onClick={() => handleSelectRange(rng)}
                  className={`px-2 py-0.5 rounded transition-colors ${
                    chartRange === rng && !zoomedToPattern
                      ? 'bg-sky-600/35 text-sky-200 border border-sky-400/60 font-bold'
                      : 'text-slate-400 hover:text-slate-200 border border-transparent'
                  }`}
                >
                  {rng}
                </button>
              ))}
            </div>
            <div className="inline-flex items-center rounded bg-[#070b12] border border-slate-800 p-0.5" style={{ gap: '2px' }}>
              <button
                type="button"
                onClick={() => setUseLogScale(false)}
                className={`px-1.5 py-0.5 rounded transition-colors ${
                  !useLogScale ? 'bg-indigo-600/35 text-indigo-200 border border-indigo-400/60 font-bold' : 'text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                Lin
              </button>
              <button
                type="button"
                onClick={() => setUseLogScale(true)}
                className={`px-1.5 py-0.5 rounded transition-colors ${
                  useLogScale ? 'bg-indigo-600/35 text-indigo-200 border border-indigo-400/60 font-bold' : 'text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                Log
              </button>
            </div>
            {selectedOverlay && (
              <button
                type="button"
                onClick={handleZoomToPattern}
                className={`inline-flex items-center px-2 py-0.5 rounded border transition-colors ${
                  zoomedToPattern
                    ? 'bg-emerald-600/30 text-emerald-200 border-emerald-400/60 font-bold'
                    : 'bg-[#070b12] text-sky-300 border-sky-500/45 hover:bg-sky-500/15'
                }`}
                style={{ gap: '4px' }}
              >
                <ZoomIn size={11} aria-hidden="true" focusable="false" />
                <span>{zoomedToPattern ? 'Reset zoom' : 'Zoom to pattern'}</span>
              </button>
            )}
            <label className="inline-flex items-center text-[10px] text-slate-400 cursor-pointer select-none" style={{ gap: '5px' }}>
              <input
                type="checkbox"
                checked={showEventPins}
                onChange={(e) => setShowEventPins(e.target.checked)}
                className="rounded bg-slate-900 border-slate-700"
              />
              <span>E Pins ({flags.length})</span>
            </label>
          </div>
        </div>

        {seamAudit?.seam_warning && (
          <div className="p-2 rounded bg-amber-500/10 border border-amber-500/35 text-[10px] font-mono text-amber-200 flex items-start gap-2">
            <AlertTriangle size={12} className="shrink-0 mt-0.5 text-amber-400" aria-hidden="true" focusable="false" />
            <span><strong>History Seam Audit:</strong> {seamAudit.seam_warning}</span>
          </div>
        )}

        {/* Active Overlay Selector Pills (Active 1D & 1W Structural Patterns Only) */}
        {activeChartablePatterns.length > 0 && (
          <div className="flex flex-wrap items-center font-mono text-[10px]" style={{ gap: '6px' }}>
            <span className="text-slate-500">Active Overlay:</span>
            {activeChartablePatterns.slice(0, 7).map((dp) => {
              const isSel = selectedOverlay?.pattern_detection_id === dp.pattern_detection_id;
              return (
                <button
                  key={dp.pattern_detection_id}
                  type="button"
                  onClick={() => handleTogglePatternOverlay(dp)}
                  className={`px-2 py-0.5 rounded border transition-colors ${
                    isSel
                      ? 'bg-sky-600/30 text-sky-200 border-sky-400 font-bold'
                      : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
                  }`}
                >
                  [{dp.timeframe}] {dp.pattern_name} ({dp.state})
                </button>
              );
            })}
          </div>
        )}

        {renderOverlayChart()}

        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400">
          <span>
            {selectedOverlay ? (
              ACTIVE_STATES.has(selectedOverlay.state) ? (
                <>
                  Active Overlay: [{selectedOverlay.timeframe}] {selectedOverlay.pattern_name} ({selectedOverlay.state}) · Trigger{' '}
                  {fmtInr(selectedOverlay.trigger_level)} · Invalidation {fmtInr(selectedOverlay.invalidation_level)} · Target{' '}
                  {fmtInr(selectedOverlay.measured_target)}
                </>
              ) : (
                <span className="text-rose-300">
                  Selected Historical {selectedOverlay.state}: [{selectedOverlay.timeframe}] {selectedOverlay.pattern_name}
                  {selectedOverlay.failed_at ? ` · Failed ${selectedOverlay.failed_at.slice(0, 10)}` : ''}
                  {selectedOverlay.expired_at ? ` · Expired ${selectedOverlay.expired_at.slice(0, 10)}` : ''}
                  {selectedOverlay.target_hit_at ? ` · Target Hit ${selectedOverlay.target_hit_at.slice(0, 10)}` : ''}
                  {' · '}(Historical reference only — excluded from y-axis scaling)
                </span>
              )
            ) : (
              'No active 1D/1W structural overlay on this stock. Enable "Show failed / expired" to inspect historical formations.'
            )}
          </span>
          <span>Hover any candle or E pin for OHLCV &amp; event impact</span>
        </div>
      </div>

      {/* Multi-Timeframe & 3-Family Separated Pattern Cards */}
      <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap font-mono text-[11px]" style={{ gap: '6px' }}>
            {(['ALL', '1M', '1W', '1D', '1H', '15M'] as const).map((tf) => (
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

          <div className="flex flex-wrap items-center font-mono text-[11px] text-slate-400" style={{ gap: '12px' }}>
            <label className="flex items-center cursor-pointer select-none" style={{ gap: '6px' }}>
              <input
                type="checkbox"
                checked={showInactive}
                onChange={(e) => setShowInactive(e.target.checked)}
                className="rounded bg-slate-900 border-slate-700"
              />
              <span>Show failed / expired ({inactiveCount})</span>
            </label>
            <label className="flex items-center cursor-pointer select-none" style={{ gap: '6px' }}>
              <input
                type="checkbox"
                checked={showAliases}
                onChange={(e) => setShowAliases(e.target.checked)}
                className="rounded bg-slate-900 border-slate-700"
              />
              <span>Show clustered overlap aliases ({aliasCount})</span>
            </label>
          </div>
        </div>

        {/* 3-Family Separation Pills (Chart Patterns vs Price Structure vs Candlesticks — Zero Double-Counting) */}
        <div className="flex flex-wrap items-center font-mono text-[10px]" style={{ gap: '6px' }}>
          <span className="text-slate-500">Family:</span>
          {(
            [
              ['ALL', `All Families (${familyCounts.ALL})`],
              ['CHART_PATTERNS', `Chart Patterns · Reversal/Cont/Harmonic (${familyCounts.CHART_PATTERNS})`],
              ['PRICE_STRUCTURE', `Price Structure (${familyCounts.PRICE_STRUCTURE})`],
              ['CANDLESTICK', `Candlesticks · Context Only (${familyCounts.CANDLESTICK})`],
            ] as Array<[FamilyBucket, string]>
          ).map(([bKey, bLabel]) => (
            <button
              key={bKey}
              type="button"
              onClick={() => setFamilyBucket(bKey)}
              className={`px-2 py-0.5 rounded border transition-colors ${
                familyBucket === bKey
                  ? 'bg-indigo-600/25 text-indigo-200 border-indigo-400/55 font-bold'
                  : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
              }`}
            >
              {bLabel}
            </button>
          ))}
        </div>

        {visiblePatterns.length === 0 ? (
          <div className="p-4 rounded bg-[#070b12] border border-slate-800/80 text-xs font-mono text-slate-400">
            No confirmed or forming patterns detected for the selected filter ({selectedTf} · {familyBucket.replace(/_/g, ' ')}) as of {intel.as_of_date} (zero fabricated patterns).
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {visiblePatterns.map((d) => {
              const hrStk = d.historical_hit_rate_stock;
              const hrUni = d.historical_hit_rate_universe;
              const isCandle = d.pattern_family === 'candlestick';
              const canOverlay = (d.timeframe === '1M' || d.timeframe === '1D' || d.timeframe === '1W') && !isCandle;
              const isOnChart = selectedOverlay?.pattern_detection_id === d.pattern_detection_id;
              return (
                <div
                  key={d.pattern_detection_id}
                  onClick={() => canOverlay && handleTogglePatternOverlay(d)}
                  className={`p-3 rounded-lg bg-[#070b12] border space-y-2 transition-colors ${
                    canOverlay ? 'cursor-pointer hover:border-sky-500/60' : ''
                  } ${
                    isOnChart
                      ? 'border-sky-400 ring-1 ring-sky-400/35 bg-sky-500/5'
                      : d.direction === 'BEARISH'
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
                      {isOnChart && (
                        <span className="px-1.5 py-0.2 rounded bg-sky-500/20 text-sky-300 border border-sky-400/40 text-[9px]">
                          ON CHART
                        </span>
                      )}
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

                  {/* Historical Statistical Evidence: Trade-Level Gate + Empirical-Bayes Shrinkage (k=30) + 5D Ref */}
                  {(hrStk?.n || hrUni?.n || d.baseline_excess_edge) && (() => {
                    const gate = d.baseline_excess_edge?.gate_status || d.baseline_excess_edge?.validation_tier || 'INSUFFICIENT_DATA';
                    const gateColor =
                      gate === 'ELIGIBLE_FOR_VALIDATION'
                        ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/45'
                        : gate === 'NO_EDGE'
                          ? 'bg-rose-500/15 text-rose-300 border-rose-500/40'
                          : 'bg-slate-800 text-slate-300 border-slate-700';
                    const isBear = d.direction === 'BEARISH';
                    const hitTip =
                      d.baseline_excess_edge?.hit_definition ||
                      (isBear
                        ? 'Bearish hit = forward return strictly below regime-matched baseline (risk warning useful for long-only).'
                        : 'Bullish hit = forward trade return above regime-matched baseline.');
                    return (
                      <div className="p-2 rounded bg-[#0b111e] border border-slate-800/80 font-mono text-[10px] space-y-1">
                        {hrStk && hrStk.n > 0 && (
                          <div className="flex flex-wrap items-center justify-between gap-2 text-slate-300" title={hitTip}>
                            <span className="flex items-center gap-1 text-emerald-300">
                              <TrendingUp size={11} aria-hidden="true" focusable="false" />
                              Same-Stock {d.timeframe}
                              <span className="text-[9px] text-slate-500">(raw n={hrStk.n})</span>:
                            </span>
                            <span>
                              {hrStk.n >= 30 && hrStk.shrunk_hit_rate != null ? (
                                <>
                                  Shrunk Hit <strong>{(hrStk.shrunk_hit_rate * 100).toFixed(0)}%</strong>
                                </>
                              ) : hrStk.n >= 30 && hrStk.hit_rate_5d != null ? (
                                <>
                                  Hit <strong>{(hrStk.hit_rate_5d * 100).toFixed(0)}%</strong>
                                </>
                              ) : (
                                <span className="text-slate-400">
                                  n={hrStk.n}, insufficient
                                  {hrStk.shrunk_mean_ret_pct != null && (
                                    <> · EB Est {hrStk.shrunk_mean_ret_pct >= 0 ? '+' : ''}{hrStk.shrunk_mean_ret_pct}%</>
                                  )}
                                </span>
                              )}
                              {hrStk.n >= 30 && hrStk.median_ret_5d_pct != null && (
                                <> · 5D Ref <strong>{hrStk.median_ret_5d_pct >= 0 ? '+' : ''}{hrStk.median_ret_5d_pct}%</strong></>
                              )}
                            </span>
                          </div>
                        )}
                        {hrUni && hrUni.n > 0 && (
                          <div className="flex flex-wrap items-center justify-between gap-2 text-slate-400" title={hitTip}>
                            <span className="flex items-center gap-1">
                              <CheckCircle2 size={11} aria-hidden="true" focusable="false" />
                              Universe {d.timeframe} (n={hrUni.n}):
                            </span>
                            <span>
                              {hrUni.n >= 30 && hrUni.hit_rate_5d != null ? (
                                <>Hit <strong className="text-slate-200">{(hrUni.hit_rate_5d * 100).toFixed(0)}%</strong></>
                              ) : (
                                <span className="text-slate-500">n={hrUni.n}, insufficient</span>
                              )}
                              {hrUni.mean_r_multiple != null && (
                                <> · R <strong className="text-slate-200">{hrUni.mean_r_multiple >= 0 ? '+' : ''}{hrUni.mean_r_multiple.toFixed(2)}</strong></>
                              )}
                              {hrUni.median_ret_5d_pct != null && (
                                <> · 5D Ref <strong className="text-slate-200">{hrUni.median_ret_5d_pct >= 0 ? '+' : ''}{hrUni.median_ret_5d_pct}%</strong></>
                              )}
                              {hrUni.target_before_stop_rate != null && (
                                <> · Tgt&gt;SL {(hrUni.target_before_stop_rate * 100).toFixed(0)}%</>
                              )}
                            </span>
                          </div>
                        )}
                        {d.baseline_excess_edge && d.baseline_excess_edge.deoverlapped_n > 0 && (
                          <div
                            className="flex flex-wrap items-center justify-between gap-2 text-indigo-300 pt-1 border-t border-slate-800/70"
                            title={`${hitTip} | Gate requires n_oos >= 100, OOS directional excess > 0, bootstrap 95% CI low > 0, and BH-FDR q <= 0.10.`}
                          >
                            <span>
                              OOS Gate ({d.timeframe} · n_oos={d.baseline_excess_edge.oos_n}):
                            </span>
                            <span className="flex flex-wrap items-center" style={{ gap: '6px' }}>
                              <span>
                                OOS Exc{' '}
                                <strong>
                                  {d.baseline_excess_edge.oos_directional_mean_excess_pct != null
                                    ? `${d.baseline_excess_edge.oos_directional_mean_excess_pct >= 0 ? '+' : ''}${d.baseline_excess_edge.oos_directional_mean_excess_pct.toFixed(2)}%`
                                    : '—'}
                                </strong>
                                {d.baseline_excess_edge.bootstrap_ci_low_pct != null && (
                                  <span className="text-slate-400">
                                    {' '}
                                    [CI {d.baseline_excess_edge.bootstrap_ci_low_pct.toFixed(2)}..{d.baseline_excess_edge.bootstrap_ci_high_pct?.toFixed(2)}%]
                                  </span>
                                )}
                                {d.baseline_excess_edge.fdr_q_value != null && (
                                  <span className="text-slate-400"> · q={d.baseline_excess_edge.fdr_q_value.toFixed(3)}</span>
                                )}
                              </span>
                              <span className={`px-1.5 py-0.5 rounded border text-[9px] font-bold ${gateColor}`}>
                                {gate}
                              </span>
                            </span>
                          </div>
                        )}
                      </div>
                    );
                  })()}

                  {/* Contradictions / Risk Warnings */}
                  {d.contradictions.length > 0 && (
                    <div className="p-1.5 rounded bg-rose-500/10 border border-rose-500/30 text-[10px] text-rose-200 flex items-start gap-1.5">
                      <ShieldAlert size={12} className="shrink-0 mt-0.5 text-rose-400" aria-hidden="true" focusable="false" />
                      <span>{d.contradictions.join(' ')}</span>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] font-mono text-slate-500 pt-1 border-t border-slate-800/70">
                    <span>
                      Detected: {d.detected_at.slice(0, 16)}
                      {d.confirmed_at ? ` · Confirmed: ${d.confirmed_at.slice(0, 16)}` : ''}
                      {d.confirmed_on_detection_bar ? ' (on det. bar)' : ''}
                      {d.failed_at ? ` · Failed: ${d.failed_at.slice(0, 16)}` : ''}
                      {d.expired_at ? ` · Expired: ${d.expired_at.slice(0, 16)}` : ''}
                      {d.target_hit_at ? ` · Target Hit: ${d.target_hit_at.slice(0, 16)}` : ''}
                    </span>
                    {(d.volume_confirmed ?? d.volume_ratio) != null && (
                      <span>
                        {d.volume_confirmed != null ? `Conf Vol: ${d.volume_confirmed}x` : `Rel Vol: ${d.volume_ratio}x`}
                      </span>
                    )}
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

      {/* P2 Statistical Learning Gate Summary (72 x 4 Hypotheses · Date-Clustered Bootstrap + BH-FDR q=0.10) */}
      {intel.pattern_gate_summary && Object.keys(intel.pattern_gate_summary.gate_summary_by_tf || {}).length > 0 && (
        <div
          className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2"
          data-testid="pattern-learning-gate-summary"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-bold uppercase text-indigo-300">
              Statistical Pattern Learning Gate (Zero-Lookahead Trade Backtest · BH-FDR q={intel.pattern_gate_summary.fdr_q_max})
            </div>
            <div className="text-[10px] font-mono text-slate-400">
              Passing: <strong className="text-emerald-300">{intel.pattern_gate_summary.eligible_combinations_count}</strong> /{' '}
              {intel.pattern_gate_summary.total_hypotheses_tested_fdr} (72×4) · Min OOS n={intel.pattern_gate_summary.min_oos_n} · EB k={intel.pattern_gate_summary.shrinkage_k}
              {intel.pattern_gate_summary.holdout_start_date ? ` · OOS ≥ ${intel.pattern_gate_summary.holdout_start_date}` : ''}
            </div>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 font-mono text-[10px]">
            {(['1W', '1D', '1H', '15M'] as const).map((tf) => {
              const row = intel.pattern_gate_summary?.gate_summary_by_tf?.[tf];
              return (
                <div key={tf} className="p-2 rounded bg-[#070b12] border border-slate-800 space-y-0.5">
                  <div className="text-sky-300 font-bold">{tf} Timeframe</div>
                  <div className="text-emerald-300">Eligible: {row?.ELIGIBLE_FOR_VALIDATION ?? 0}</div>
                  <div className="text-rose-300">No Edge: {row?.NO_EDGE ?? 0}</div>
                  <div className="text-slate-400">Insuff Data: {row?.INSUFFICIENT_DATA ?? 0}</div>
                </div>
              );
            })}
          </div>
          <div className="text-[9px] font-mono text-slate-500">
            Nothing feeds any production score until ELIGIBLE_FOR_VALIDATION. Hit rates are strictly hidden whenever n &lt; 30. Bearish &ldquo;hit&rdquo; = forward return below regime-matched baseline (long-only risk warning).
          </div>
        </div>
      )}

      {/* Collapsible All-72 Chart Pattern Catalogue & Stock Evaluation Status */}
      {catalogue72.length > 0 && (
        <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800 space-y-2.5">
          <button
            type="button"
            onClick={() => setCatalogueOpen((v) => !v)}
            aria-expanded={catalogueOpen}
            className="w-full flex flex-wrap items-center justify-between gap-2 text-left"
          >
            <div>
              <div className="text-xs font-bold uppercase text-sky-400">
                All 72 Implemented Chart Patterns — Live Evaluation Matrix ({activeCatCount}/72 Active on {intel.symbol})
              </div>
              <div className="text-[10px] font-mono text-slate-400">
                Click to {catalogueOpen ? 'collapse' : 'inspect'} every pattern across Reversals (1–16), Continuations (17–32), Price Structure (33–48), Harmonics (49–58) &amp; Candlesticks (59–72)
              </div>
            </div>
            <span className="px-2 py-0.5 rounded bg-[#070b12] border border-slate-700 font-mono text-[10px] text-sky-300">
              {catalogueOpen ? 'Hide 72 Catalogue' : 'Inspect All 72'}
            </span>
          </button>

          {catalogueOpen && (
            <div className="space-y-3 pt-2 border-t border-slate-800">
              {CATALOGUE_SECTIONS.map((sec) => {
                const entries = catalogue72.filter((c) => c.pattern_family === sec.key);
                if (!entries.length) return null;
                const detCnt = entries.filter((c) => c.status_on_stock === 'DETECTED').length;
                return (
                  <div key={sec.key} className="space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <strong className="text-[11px] font-mono text-slate-200">{sec.title}</strong>
                      <span className="text-[10px] font-mono text-slate-400">
                        {detCnt}/{entries.length} active · {sec.subtitle}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-1.5 font-mono text-[10px]">
                      {entries.map((c) => {
                        const isDet = c.status_on_stock === 'DETECTED';
                        return (
                          <div
                            key={c.source_pattern_id}
                            className={`p-2 rounded border flex items-center justify-between gap-2 ${
                              isDet
                                ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-200'
                                : 'bg-[#070b12] border-slate-800/80 text-slate-400'
                            }`}
                          >
                            <div className="min-w-0">
                              <div className="truncate font-sans text-[11px] text-slate-200" title={c.pattern_name}>
                                <span className="font-mono text-slate-500 mr-1">#{c.source_pattern_id}</span>
                                {c.pattern_name}
                              </div>
                              <div className="text-[9px] text-slate-500 truncate">{c.recommended_timeframes}</div>
                              <div className="flex flex-wrap items-center mt-0.5 text-[8px] font-mono" style={{ gap: '4px' }}>
                                <span
                                  className={`px-1 py-0 rounded border ${
                                    c.implementation_status === 'CONTEXT_ONLY'
                                      ? 'bg-slate-800/70 text-slate-400 border-slate-700'
                                      : 'bg-sky-500/10 text-sky-300 border-sky-500/30'
                                  }`}
                                >
                                  {c.implementation_status === 'CONTEXT_ONLY' ? 'CONTEXT_ONLY' : 'FIXTURE_VERIFIED'}
                                </span>
                                {c.validation_gate && (
                                  <span
                                    className={`px-1 py-0 rounded border ${
                                      c.validation_gate === 'ELIGIBLE_FOR_VALIDATION'
                                        ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                                        : c.validation_gate === 'NO_EDGE'
                                        ? 'bg-rose-500/10 text-rose-300 border-rose-500/35'
                                        : 'bg-slate-900 text-slate-500 border-slate-800'
                                    }`}
                                  >
                                    GATE: {c.validation_gate === 'ELIGIBLE_FOR_VALIDATION' ? 'ELIGIBLE' : c.validation_gate === 'NO_EDGE' ? 'NO_EDGE' : 'INSUFF_DATA'}
                                  </span>
                                )}
                              </div>
                            </div>
                            <span
                              className={`shrink-0 text-[9px] px-1.5 py-0.5 rounded border ${
                                isDet
                                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/45 font-bold'
                                  : 'bg-slate-900 text-slate-500 border-slate-800'
                              }`}
                            >
                              {isDet ? c.detected_on.slice(0, 2).join(', ') : 'NOT PRESENT'}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
