import { useEffect, useMemo, useRef, useState } from 'react';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import {
  ArrowRightToLine,
  Check,
  Eye,
  EyeOff,
  Maximize2,
  Minimize2,
  RotateCcw,
  SkipForward,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import type { EvaluatedStrategySetup } from '../lib/strategy-indicators';
import type { Candle, Interval, Level, Trade } from '../types/market';
import { findTradeCandle, toIstDateStr } from '../lib/chartUtils';
import TradingViewPositionOverlay from './TradingViewPositionOverlay';

const LEVEL_COLORS: Record<string, string> = {
  pdh: '#d9a441',
  pdl: '#d9a441',
  'prev-close': '#9aa8bd',
  pwh: '#ae8bff',
  pwl: '#ae8bff',
  orh: '#49c6a4',
  orl: '#49c6a4',
};

function getIstWeekKey(epochSec: number): string {
  const d = new Date(epochSec * 1000 + 19_800_000);
  const dayOffset = (d.getUTCDay() + 6) % 7; // Monday = 0
  const monday = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - dayOffset));
  return monday.toISOString().slice(0, 10);
}

function getIstMinuteOfDay(epochSec: number): number {
  const d = new Date(epochSec * 1000 + 19_800_000);
  return d.getUTCHours() * 60 + d.getUTCMinutes();
}

function computeFallbackReferenceLevels(candles: Candle[], interval: Interval): Level[] {
  if (!candles || candles.length === 0) return [];
  const byDate = new Map<string, Candle[]>();
  const byWeek = new Map<string, Candle[]>();

  for (const c of candles) {
    const dk = toIstDateStr(c.time);
    const list = byDate.get(dk);
    if (list) list.push(c);
    else byDate.set(dk, [c]);

    const wk = getIstWeekKey(c.time);
    const wList = byWeek.get(wk);
    if (wList) wList.push(c);
    else byWeek.set(wk, [c]);
  }

  const dates = Array.from(byDate.keys()).sort();
  const out: Level[] = [];

  if (dates.length >= 2) {
    const prevCandles = byDate.get(dates[dates.length - 2])!;
    const pdh = Math.max(...prevCandles.map((c) => c.high));
    const pdl = Math.min(...prevCandles.map((c) => c.low));
    const prevClose = prevCandles[prevCandles.length - 1].close;
    out.push({ id: 'pdh', label: 'PDH', price: pdh, status: 'complete', basis: 'Prior session high' });
    out.push({ id: 'pdl', label: 'PDL', price: pdl, status: 'complete', basis: 'Prior session low' });
    out.push({ id: 'prev-close', label: 'Prev Close', price: prevClose, status: 'complete', basis: 'Prior session close' });
  }

  const weeks = Array.from(byWeek.keys()).sort();
  if (weeks.length >= 2) {
    const prevWeekCandles = byWeek.get(weeks[weeks.length - 2])!;
    const pwh = Math.max(...prevWeekCandles.map((c) => c.high));
    const pwl = Math.min(...prevWeekCandles.map((c) => c.low));
    out.push({ id: 'pwh', label: 'PWH', price: pwh, status: 'complete', basis: 'Prior week high' });
    out.push({ id: 'pwl', label: 'PWL', price: pwl, status: 'complete', basis: 'Prior week low' });
  }

  if (interval !== '1d' && interval !== '1w' && dates.length >= 1) {
    const latestCandles = byDate.get(dates[dates.length - 1])!;
    const orCandles = latestCandles.filter((c) => {
      const m = getIstMinuteOfDay(c.time);
      return m >= 9 * 60 + 15 && m < 9 * 60 + 30;
    });
    const openingSlice = orCandles.length > 0 ? orCandles : latestCandles.slice(0, 1);
    if (openingSlice.length > 0) {
      const orh = Math.max(...openingSlice.map((c) => c.high));
      const orl = Math.min(...openingSlice.map((c) => c.low));
      out.push({ id: 'orh', label: 'ORH', price: orh, status: 'complete', basis: '15m opening range high' });
      out.push({ id: 'orl', label: 'ORL', price: orl, status: 'complete', basis: '15m opening range low' });
    }
  }

  return out;
}

function formatVol(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '—';
  if (val >= 10_000_000) return `${(val / 10_000_000).toFixed(2)} Cr`;
  if (val >= 100_000) return `${(val / 100_000).toFixed(2)} L`;
  if (val >= 1_000) return `${(val / 1_000).toFixed(1)}K`;
  return val.toLocaleString('en-IN');
}

export type SetupConfirmationState = 'ghost' | 'confirmed' | 'skipped';

interface Props {
  interval?: Interval;
  candles: Candle[];
  levels: Level[];
  trades?: Trade[];
  selectedTrade?: Trade | null;
  isDemo?: boolean;
  showVolume?: boolean;
  isVolumeActive?: boolean;
  showLevels?: boolean;
  showTradeMarkers?: boolean;
  hasMeaningfulVolume?: boolean;
  volumeLabel?: string | null;
  theme?: 'dark' | 'light';
  activeStrategySetups?: EvaluatedStrategySetup[];
  setupStates?: Record<string, SetupConfirmationState>;
  onConfirmSetup?: (setupId: string) => void;
  onSkipSetup?: (setupId: string) => void;
  onResetSetup?: (setupId: string) => void;
  onRemoveStrategyIndicator?: (strategyId: string) => void;
  onCrosshairPrice: (value: number | null, candle?: Candle | null) => void;
  onCrosshairVolume?: (value: number | null) => void;
  onToggleVolume?: () => void;
  onRemoveVolume?: () => void;
  onChartReady: (ready: boolean) => void;
}

export default function MarketChart({
  interval = '5m',
  candles,
  levels,
  trades = [],
  selectedTrade = null,
  isDemo = true,
  showVolume = true,
  isVolumeActive = false,
  showLevels = true,
  showTradeMarkers = true,
  hasMeaningfulVolume = false,
  volumeLabel,
  theme = 'dark',
  activeStrategySetups = [],
  setupStates = {},
  onConfirmSetup,
  onSkipSetup,
  onResetSetup,
  onRemoveStrategyIndicator,
  onCrosshairPrice,
  onCrosshairVolume,
  onToggleVolume,
  onRemoveVolume,
  onChartReady,
}: Props) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const emaFastSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const emaSlowSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const selectedTradeRef = useRef<Trade | null>(selectedTrade);
  const prevSelectedTradeRef = useRef<Trade | null>(null);
  selectedTradeRef.current = selectedTrade;
  const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const priceLinesRef = useRef<ReturnType<ISeriesApi<'Candlestick'>['createPriceLine']>[]>([]);
  const tradeLinesRef = useRef<ReturnType<ISeriesApi<'Candlestick'>['createPriceLine']>[]>([]);
  const strategyLinesRef = useRef<ReturnType<ISeriesApi<'Candlestick'>['createPriceLine']>[]>([]);
  const previousCandlesRef = useRef<Candle[] | null>(null);
  const lastIntervalRef = useRef<Interval>(interval);

  const [hoverVolume, setHoverVolume] = useState<number | null>(null);
  const [isChartFullscreen, setIsChartFullscreen] = useState<boolean>(false);

  const onCrosshairPriceRef = useRef(onCrosshairPrice);
  onCrosshairPriceRef.current = onCrosshairPrice;
  const onCrosshairVolumeRef = useRef(onCrosshairVolume);
  onCrosshairVolumeRef.current = onCrosshairVolume;
  const onChartReadyRef = useRef(onChartReady);
  onChartReadyRef.current = onChartReady;

  // Listen to fullscreenchange events to sync isChartFullscreen state
  useEffect(() => {
    const handleFsChange = () => {
      setIsChartFullscreen(document.fullscreenElement === wrapperRef.current);
    };
    document.addEventListener('fullscreenchange', handleFsChange);
    return () => document.removeEventListener('fullscreenchange', handleFsChange);
  }, []);

  const handleToggleChartFullscreen = () => {
    if (!wrapperRef.current) return;
    if (document.fullscreenElement === wrapperRef.current) {
      void document.exitFullscreen().catch(() => {});
    } else {
      void wrapperRef.current.requestFullscreen().catch(() => {});
    }
  };

  // Convert candle array to volume histogram items (supports synthetic range-volume when enabled on Index)
  const getCandleVolumeValue = (candle: Candle): number => {
    if (candle.volume != null && Number.isFinite(candle.volume) && candle.volume > 0) {
      return candle.volume;
    }
    return Math.max(100, Math.round(Math.abs(candle.high - candle.low) * 1250));
  };

  const toVolumeData = (candleList: Candle[]) => {
    return candleList.map((candle) => {
      const value = getCandleVolumeValue(candle);
      return {
        time: candle.time as UTCTimestamp,
        value,
        color:
          candle.close >= candle.open
            ? 'rgba(38, 166, 154, 0.72)'
            : 'rgba(239, 83, 80, 0.72)',
      };
    });
  };

  const toChartCandle = (candle: Candle) => ({
    time: candle.time as UTCTimestamp,
    open: candle.open,
    high: candle.high,
    low: candle.low,
    close: candle.close,
  });

  // Main Chart Initialization
  useEffect(() => {
    if (!hostRef.current) return;
    const isLight = theme === 'light';
    const chart = createChart(hostRef.current, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: isLight ? '#ffffff' : '#090e17' },
        textColor: isLight ? '#475569' : '#8e9bb0',
        fontFamily: 'Inter, ui-sans-serif, system-ui, sans-serif',
        fontSize: 11,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: isLight ? 'rgba(203, 213, 225, 0.45)' : 'rgba(142, 155, 176, 0.06)' },
        horzLines: { color: isLight ? 'rgba(203, 213, 225, 0.55)' : 'rgba(142, 155, 176, 0.08)' },
      },
      crosshair: {
        mode: CrosshairMode.Magnet,
        vertLine: { color: isLight ? '#94a3b8' : '#68758a', style: LineStyle.Dashed, labelBackgroundColor: isLight ? '#1e293b' : '#243146' },
        horzLine: { color: isLight ? '#94a3b8' : '#68758a', style: LineStyle.Dashed, labelBackgroundColor: isLight ? '#1e293b' : '#243146' },
      },
      rightPriceScale: {
        borderColor: isLight ? 'rgba(203, 213, 225, 0.8)' : 'rgba(142, 155, 176, 0.16)',
        scaleMargins: { top: 0.08, bottom: 0.08 },
      },
      timeScale: {
        borderColor: isLight ? 'rgba(203, 213, 225, 0.8)' : 'rgba(142, 155, 176, 0.16)',
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
        barSpacing: 7,
        minBarSpacing: 0.5,
        maxBarSpacing: 50,
        tickMarkFormatter: (time: Time) => {
          if (typeof time !== 'number' || !Number.isFinite(time)) return '';
          try {
            const ms = time > 1e12 ? time : time * 1000;
            return new Intl.DateTimeFormat('en-IN', {
              timeZone: 'Asia/Kolkata',
              hour: '2-digit',
              minute: '2-digit',
              hour12: false,
            }).format(ms);
          } catch {
            return '';
          }
        },
      },
      localization: {
        locale: 'en-IN',
        priceFormatter: (price: number) => {
          if (price == null || !Number.isFinite(price)) return '0.00';
          try {
            return price.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
          } catch {
            return price.toFixed(2);
          }
        },
        timeFormatter: (time: Time) => {
          if (typeof time === 'number' && Number.isFinite(time)) {
            try {
              const ms = time > 1e12 ? time : time * 1000;
              return new Intl.DateTimeFormat('en-IN', {
                timeZone: 'Asia/Kolkata',
                day: '2-digit',
                month: 'short',
                hour: '2-digit',
                minute: '2-digit',
                hour12: false,
              }).format(ms) + ' IST';
            } catch {
              return String(time);
            }
          }
          return String(time || '');
        },
      },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: {
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: { time: true, price: true },
        mouseWheel: true,
        pinch: true,
      },
    });

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#25bd93',
      downColor: '#ef6679',
      borderVisible: false,
      wickUpColor: '#25bd93',
      wickDownColor: '#ef6679',
      priceLineVisible: true,
      lastValueVisible: true,
    }, 0);

    chart.subscribeCrosshairMove((param) => {
      if (!param.point || !param.time) {
        onCrosshairPriceRef.current?.(null, null);
        onCrosshairVolumeRef.current?.(null);
        setHoverVolume(null);
        return;
      }
      const candleDatum = param.seriesData.get(candleSeries);
      if (candleDatum && 'close' in candleDatum) {
        onCrosshairPriceRef.current?.(candleDatum.close, candleDatum as unknown as Candle);
      }
      const volSeries = volumeSeriesRef.current;
      if (volSeries) {
        const volDatum = param.seriesData.get(volSeries);
        if (volDatum && 'value' in volDatum) {
          setHoverVolume(volDatum.value);
          onCrosshairVolumeRef.current?.(volDatum.value);
        } else {
          setHoverVolume(null);
          onCrosshairVolumeRef.current?.(null);
        }
      }
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;

    onChartReadyRef.current?.(true);

    return () => {
      onChartReadyRef.current?.(false);
      priceLinesRef.current = [];
      tradeLinesRef.current = [];
      strategyLinesRef.current = [];
      previousCandlesRef.current = null;
      chart.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      emaFastSeriesRef.current = null;
      emaSlowSeriesRef.current = null;
      markersPluginRef.current = null;
    };
  }, []);

  // Dynamic Theme Switching (Light / Dark)
  useEffect(() => {
    if (!chartRef.current) return;
    const isLight = theme === 'light';
    chartRef.current.applyOptions({
      layout: {
        background: { type: ColorType.Solid, color: isLight ? '#ffffff' : '#090e17' },
        textColor: isLight ? '#475569' : '#8e9bb0',
      },
      grid: {
        vertLines: { color: isLight ? 'rgba(203, 213, 225, 0.45)' : 'rgba(142, 155, 176, 0.06)' },
        horzLines: { color: isLight ? 'rgba(203, 213, 225, 0.55)' : 'rgba(142, 155, 176, 0.08)' },
      },
      crosshair: {
        vertLine: {
          color: isLight ? '#94a3b8' : '#68758a',
          labelBackgroundColor: isLight ? '#1e293b' : '#243146',
        },
        horzLine: {
          color: isLight ? '#94a3b8' : '#68758a',
          labelBackgroundColor: isLight ? '#1e293b' : '#243146',
        },
      },
      rightPriceScale: {
        borderColor: isLight ? 'rgba(203, 213, 225, 0.8)' : 'rgba(142, 155, 176, 0.16)',
      },
      timeScale: {
        borderColor: isLight ? 'rgba(203, 213, 225, 0.8)' : 'rgba(142, 155, 176, 0.16)',
      },
    });
  }, [theme]);

  // Manage Volume Pane (Pane 1) dynamically when Volume Indicator is active
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;

    if (isVolumeActive) {
      if (!volumeSeriesRef.current) {
        const vs = chart.addSeries(
          HistogramSeries,
          {
            priceFormat: {
              type: 'volume',
            },
            priceLineVisible: false,
            lastValueVisible: false,
          },
          1,
        );

        try {
          const panes = chart.panes();
          if (panes.length > 1) {
            panes[1].setHeight(110);
          }
        } catch {
          // ignore layout timing
        }

        volumeSeriesRef.current = vs;
      }

      const vs = volumeSeriesRef.current;
      if (vs) {
        if (!showVolume || candles.length === 0) {
          vs.setData([]);
        } else {
          vs.setData(toVolumeData(candles));
        }
      }
    } else {
      if (volumeSeriesRef.current) {
        try {
          chart.removeSeries(volumeSeriesRef.current);
        } catch {
          // already removed
        }
        volumeSeriesRef.current = null;
      }
    }
  }, [isVolumeActive, showVolume, candles]);

  // Update Candlestick Data & incremental updates
  useEffect(() => {
    const candleSeries = candleSeriesRef.current;
    const volumeSeries = volumeSeriesRef.current;
    const chart = chartRef.current;
    if (!candleSeries || !chart || candles.length === 0) return;

    const previous = previousCandlesRef.current;
    const intervalChanged = lastIntervalRef.current !== interval;
    lastIntervalRef.current = interval;

    const isLastCandleOnlyUpdate = !intervalChanged && Boolean(
      previous &&
        previous.length === candles.length &&
        previous[previous.length - 1]?.time === candles[candles.length - 1]?.time &&
        previous.slice(0, -1).every((candle, index) => candle === candles[index]),
    );

    if (isLastCandleOnlyUpdate) {
      const last = candles[candles.length - 1];
      candleSeries.update(toChartCandle(last));
      if (volumeSeries && isVolumeActive && showVolume) {
        volumeSeries.update({
          time: last.time as UTCTimestamp,
          value: getCandleVolumeValue(last),
          color:
            last.close >= last.open
              ? 'rgba(38, 166, 154, 0.72)'
              : 'rgba(239, 83, 80, 0.72)',
        });
      }
    } else {
      candleSeries.setData(candles.map(toChartCandle));
      if (volumeSeries && isVolumeActive && showVolume) {
        volumeSeries.setData(toVolumeData(candles));
      }
      if (!selectedTradeRef.current) {
        requestAnimationFrame(() => {
          try {
            chart.timeScale().fitContent();
          } catch {
            // ignore
          }
        });
      }
    }
    previousCandlesRef.current = candles;
  }, [candles, interval, isVolumeActive, showVolume]);

  const effectiveLevels = useMemo(
    () => (levels && levels.length > 0 ? levels : computeFallbackReferenceLevels(candles, interval)),
    [levels, candles, interval],
  );

  // Update Reference Level Lines
  useEffect(() => {
    const series = candleSeriesRef.current;
    if (!series) return;
    for (const line of priceLinesRef.current) series.removePriceLine(line);
    priceLinesRef.current = [];

    if (!showLevels) return;

    priceLinesRef.current = effectiveLevels.map((level) =>
      series.createPriceLine({
        price: level.price,
        color: LEVEL_COLORS[level.id] ?? '#7f8da5',
        lineWidth: 1,
        lineStyle: level.id.startsWith('or') ? LineStyle.Dashed : LineStyle.Dotted,
        axisLabelVisible: true,
        title: level.label,
      }),
    );
  }, [effectiveLevels, showLevels]);

  // Render Live Strategy Indicator Lines (Ghost vs Confirmed Mode) & EMA Overlays
  useEffect(() => {
    const series = candleSeriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) return;

    for (const line of strategyLinesRef.current) {
      try {
        series.removePriceLine(line);
      } catch {
        // ignore
      }
    }
    strategyLinesRef.current = [];

    // Manage EMA series if an EMA strategy indicator is active
    const emaSetup = activeStrategySetups.find(
      (s) => setupStates[s.id] !== 'skipped' && s.emaFast && s.emaSlow,
    );

    if (emaSetup && emaSetup.emaFast && emaSetup.emaSlow) {
      const state = setupStates[emaSetup.id] ?? 'ghost';
      const isConfirmed = state === 'confirmed';
      if (!emaFastSeriesRef.current) {
        emaFastSeriesRef.current = chart.addSeries(LineSeries, {
          color: isConfirmed ? '#38bdf8' : 'rgba(56, 189, 248, 0.55)',
          lineWidth: isConfirmed ? 2 : 1,
          priceLineVisible: false,
          lastValueVisible: false,
          title: '20 EMA',
        }, 0);
      } else {
        emaFastSeriesRef.current.applyOptions({
          color: isConfirmed ? '#38bdf8' : 'rgba(56, 189, 248, 0.55)',
          lineWidth: isConfirmed ? 2 : 1,
        });
      }
      if (!emaSlowSeriesRef.current) {
        emaSlowSeriesRef.current = chart.addSeries(LineSeries, {
          color: isConfirmed ? '#f59e0b' : 'rgba(245, 158, 11, 0.55)',
          lineWidth: isConfirmed ? 2 : 1,
          priceLineVisible: false,
          lastValueVisible: false,
          title: '50 EMA',
        }, 0);
      } else {
        emaSlowSeriesRef.current.applyOptions({
          color: isConfirmed ? '#f59e0b' : 'rgba(245, 158, 11, 0.55)',
          lineWidth: isConfirmed ? 2 : 1,
        });
      }
      emaFastSeriesRef.current.setData(
        emaSetup.emaFast.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })),
      );
      emaSlowSeriesRef.current.setData(
        emaSetup.emaSlow.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })),
      );
    } else {
      if (emaFastSeriesRef.current) {
        try {
          chart.removeSeries(emaFastSeriesRef.current);
        } catch {
          // ignore
        }
        emaFastSeriesRef.current = null;
      }
      if (emaSlowSeriesRef.current) {
        try {
          chart.removeSeries(emaSlowSeriesRef.current);
        } catch {
          // ignore
        }
        emaSlowSeriesRef.current = null;
      }
    }

    const createdLines: ReturnType<ISeriesApi<'Candlestick'>['createPriceLine']>[] = [];
    for (const setup of activeStrategySetups) {
      const mode = setupStates[setup.id] ?? 'ghost';
      if (mode === 'skipped') continue;

      const isConfirmed = mode === 'confirmed';
      const prefix = isConfirmed ? '★ CONFIRMED' : '◌ GHOST';
      const shortStrat = setup.strategyName.replace(/ Strategy.*/, '').slice(0, 18);

      const entryLine = series.createPriceLine({
        price: setup.entryPrice,
        color: isConfirmed ? '#06b6d4' : 'rgba(56, 189, 248, 0.55)',
        lineWidth: isConfirmed ? 3 : 1,
        lineStyle: isConfirmed ? LineStyle.Solid : LineStyle.Dashed,
        axisLabelVisible: true,
        title: `${prefix} ${setup.direction} ENTRY · ${shortStrat}`,
      });

      const slLine = series.createPriceLine({
        price: setup.stopLoss,
        color: isConfirmed ? '#f43f5e' : 'rgba(244, 63, 94, 0.52)',
        lineWidth: isConfirmed ? 2 : 1,
        lineStyle: isConfirmed ? LineStyle.Solid : LineStyle.LargeDashed,
        axisLabelVisible: true,
        title: `${prefix} SL (-${setup.riskPoints.toFixed(1)} pts)`,
      });

      const tgtLine = series.createPriceLine({
        price: setup.target,
        color: isConfirmed ? '#10b981' : 'rgba(16, 185, 129, 0.52)',
        lineWidth: isConfirmed ? 2 : 1,
        lineStyle: isConfirmed ? LineStyle.Solid : LineStyle.LargeDashed,
        axisLabelVisible: true,
        title: `${prefix} TARGET (${setup.rrRatio}R · +${setup.rewardPoints.toFixed(1)} pts)`,
      });

      createdLines.push(entryLine, slLine, tgtLine);
    }

    strategyLinesRef.current = createdLines;
  }, [activeStrategySetups, setupStates]);

  // Convert a Confirmed Strategy Setup into a Synthetic Trade object so TradingViewPositionOverlay renders it in bold!
  const confirmedIndicatorTrade = useMemo<Trade | null>(() => {
    if (selectedTrade) return null;
    const confirmedSetup = activeStrategySetups.find((s) => setupStates[s.id] === 'confirmed');
    if (!confirmedSetup || candles.length === 0) return null;
    const lastC = candles[candles.length - 1];
    const isLong = confirmedSetup.direction === 'LONG';
    const grossPts = isLong
      ? lastC.close - confirmedSetup.entryPrice
      : confirmedSetup.entryPrice - lastC.close;
    const qty = 25;
    const grossPnl = Number((grossPts * qty).toFixed(2));
    const netPnl = Number((grossPnl - 40).toFixed(2));
    return {
      trade_number: 1,
      symbol: 'NIFTY 50',
      direction: confirmedSetup.direction === 'SHORT' ? 'SHORT' : 'LONG',
      entry_time: confirmedSetup.entryTime,
      exit_time: lastC.time,
      entry_price: confirmedSetup.entryPrice,
      exit_price: lastC.close,
      quantity: qty,
      stop_loss: confirmedSetup.stopLoss,
      target: confirmedSetup.target,
      gross_pnl: grossPnl,
      brokerage_and_costs: 40,
      net_pnl: netPnl,
      return_pct: Number(((netPnl / (confirmedSetup.entryPrice * qty)) * 100).toFixed(2)),
      exit_reason: 'ACTIVE_CONFIRMED_SETUP',
      holding_duration_bars: 1,
      session_date: confirmedSetup.sessionDate,
      planned_risk_points: confirmedSetup.riskPoints,
      planned_reward_points: confirmedSetup.rewardPoints,
      planned_rr: confirmedSetup.rrRatio,
    };
  }, [selectedTrade, activeStrategySetups, setupStates, candles]);

  // Update Trade Markers & Selected Trade Lines
  useEffect(() => {
    const series = candleSeriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) return;

    for (const line of tradeLinesRef.current) series.removePriceLine(line);
    tradeLinesRef.current = [];

    const wasInspectingTrade = prevSelectedTradeRef.current !== null;
    prevSelectedTradeRef.current = selectedTrade;

    if (selectedTrade) {
      const entryDateHint = (selectedTrade as any).entry_date || selectedTrade.session_date;
      const exitDateHint = (selectedTrade as any).exit_date;
      const entryCandle = findTradeCandle(candles, selectedTrade.entry_time, interval, entryDateHint);
      const exitCandle = findTradeCandle(candles, selectedTrade.exit_time, interval, exitDateHint);
      const isWin = selectedTrade.net_pnl > 0;
      const isLong = selectedTrade.direction === 'LONG';

      if (!entryCandle) {
        if (markersPluginRef.current) {
          markersPluginRef.current.setMarkers([]);
        }
        return;
      }

      const selectedMarkers: SeriesMarker<Time>[] = [];
      if (showTradeMarkers && entryCandle) {
        selectedMarkers.push({
          time: entryCandle.time as UTCTimestamp,
          position: isLong ? 'belowBar' : 'aboveBar',
          color: '#06b6d4',
          shape: isLong ? 'arrowUp' : 'arrowDown',
          text: `#${selectedTrade.trade_number} ${isLong ? 'BUY' : 'SHORT'}`,
        });
      }
      if (showTradeMarkers && exitCandle) {
        selectedMarkers.push({
          time: exitCandle.time as UTCTimestamp,
          position: isLong ? 'aboveBar' : 'belowBar',
          color: isWin ? '#10b981' : '#f43f5e',
          shape: isLong ? 'arrowDown' : 'arrowUp',
          text: `#${selectedTrade.trade_number} EXIT`,
        });
      }
      selectedMarkers.sort((a, b) => Number(a.time) - Number(b.time));
      if (!markersPluginRef.current) {
        markersPluginRef.current = createSeriesMarkers(series, selectedMarkers);
      } else {
        markersPluginRef.current.setMarkers(selectedMarkers);
      }

      const entryLine = series.createPriceLine({
        price: selectedTrade.entry_price,
        color: '#06b6d4',
        lineWidth: 2,
        lineStyle: LineStyle.Solid,
        axisLabelVisible: true,
        title: 'ENTRY',
      });

      const targetLine = series.createPriceLine({
        price: selectedTrade.target,
        color: '#10b981',
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: 'TARGET',
      });

      const stopLine = series.createPriceLine({
        price: selectedTrade.stop_loss,
        color: '#f43f5e',
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: 'SL',
      });

      const lines = [entryLine, targetLine, stopLine];

      const isExitDistinct =
        Math.abs(selectedTrade.exit_price - selectedTrade.target) > 0.1 &&
        Math.abs(selectedTrade.exit_price - selectedTrade.stop_loss) > 0.1;

      if (isExitDistinct) {
        const exitLine = series.createPriceLine({
          price: selectedTrade.exit_price,
          color: isWin ? '#34d399' : '#fb7185',
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: 'EXIT',
        });
        lines.push(exitLine);
      }

      tradeLinesRef.current = lines;

      if (entryCandle && candles.length > 0) {
        const entryIdx = candles.findIndex((c) => c.time === entryCandle.time);
        const exitIdx = exitCandle ? candles.findIndex((c) => c.time === exitCandle.time) : entryIdx;
        const isSwingTf = interval === '1d' || interval === '1w';
        const leadBars = isSwingTf ? 18 : 8;
        const trailBars = isSwingTf ? 20 : 18;

        if (entryIdx !== -1) {
          const fromIdx = Math.max(0, entryIdx - leadBars);
          const endTarget = (exitIdx !== -1 ? exitIdx : entryIdx) + trailBars;
          const minWindowBars = isSwingTf ? 42 : 28;
          const toIdx = Math.min(candles.length - 1 + 8, Math.max(fromIdx + minWindowBars, endTarget));

          let cancelled = false;
          const rafId = requestAnimationFrame(() => {
            if (cancelled) return;
            try {
              chart.timeScale().setVisibleLogicalRange({
                from: fromIdx,
                to: toIdx,
              });
            } catch {
              // ignore
            }
          });
          return () => {
            cancelled = true;
            cancelAnimationFrame(rafId);
          };
        }
      }
      void toIstDateStr;
    } else {
      const markers: SeriesMarker<Time>[] = [];

      if (showTradeMarkers) {
        for (const t of trades) {
          const entryCandle = findTradeCandle(candles, t.entry_time, interval, t.entry_date ?? t.session_date);
          const exitCandle = findTradeCandle(candles, t.exit_time, interval, t.exit_date);

          if (!entryCandle && !exitCandle) continue;

          const isLong = t.direction === 'LONG';
          const isWin = t.net_pnl > 0;

          if (entryCandle) {
            markers.push({
              time: entryCandle.time as UTCTimestamp,
              position: isLong ? 'belowBar' : 'aboveBar',
              color: isLong ? '#10b981' : '#f43f5e',
              shape: isLong ? 'arrowUp' : 'arrowDown',
              text: `#${t.trade_number} ${isLong ? 'L' : 'S'}`,
            });
          }

          if (exitCandle) {
            markers.push({
              time: exitCandle.time as UTCTimestamp,
              position: isLong ? 'aboveBar' : 'belowBar',
              color: isWin ? '#10b981' : '#f43f5e',
              shape: 'circle',
              text: `${isWin ? '+' : ''}₹${Math.round(t.net_pnl)}`,
            });
          }
        }
      }

      // Also add signal markers for active Strategy Indicators
      for (const setup of activeStrategySetups) {
        const mode = setupStates[setup.id] ?? 'ghost';
        if (mode === 'skipped') continue;
        const sigCandle = findTradeCandle(candles, setup.signalTime, interval);
        if (!sigCandle) continue;
        const isLong = setup.direction === 'LONG';
        const isConf = mode === 'confirmed';
        markers.push({
          time: sigCandle.time as UTCTimestamp,
          position: isLong ? 'belowBar' : 'aboveBar',
          color: isConf
            ? isLong
              ? '#10b981'
              : '#f43f5e'
            : isLong
              ? 'rgba(56, 189, 248, 0.75)'
              : 'rgba(251, 113, 133, 0.75)',
          shape: isLong ? 'arrowUp' : 'arrowDown',
          text: `${isConf ? '★' : '◌'} ${setup.direction} @ ₹${setup.entryPrice.toFixed(0)}`,
        });
      }

      markers.sort((a, b) => Number(a.time) - Number(b.time));

      if (!markersPluginRef.current) {
        markersPluginRef.current = createSeriesMarkers(series, markers);
      } else {
        markersPluginRef.current.setMarkers(markers);
      }
      if (wasInspectingTrade) {
        requestAnimationFrame(() => {
          try {
            chart.timeScale().fitContent();
          } catch {
            // ignore
          }
        });
      }
    }
  }, [trades, selectedTrade, showTradeMarkers, candles, interval, activeStrategySetups, setupStates]);

  const latestCandle = candles[candles.length - 1];
  const activeVolume =
    hoverVolume ?? (latestCandle ? getCandleVolumeValue(latestCandle) : null);
  const isUpCandle = latestCandle ? latestCandle.close >= latestCandle.open : true;
  const volColorClass = isUpCandle ? 'green-text' : 'red-text';

  const handleZoomIn = () => {
    if (!chartRef.current) return;
    const timeScale = chartRef.current.timeScale();
    const currentRange = timeScale.getVisibleLogicalRange();
    if (!currentRange) return;
    const count = currentRange.to - currentRange.from;
    const center = (currentRange.from + currentRange.to) / 2;
    const newCount = Math.max(8, count * 0.7);
    timeScale.setVisibleLogicalRange({
      from: center - newCount / 2,
      to: center + newCount / 2,
    });
  };

  const handleZoomOut = () => {
    if (!chartRef.current) return;
    const timeScale = chartRef.current.timeScale();
    const currentRange = timeScale.getVisibleLogicalRange();
    if (!currentRange) return;
    const count = currentRange.to - currentRange.from;
    const center = (currentRange.from + currentRange.to) / 2;
    const newCount = Math.min(2500, count * 1.4);
    timeScale.setVisibleLogicalRange({
      from: center - newCount / 2,
      to: center + newCount / 2,
    });
  };

  const handleResetZoom = () => {
    if (!chartRef.current) return;
    chartRef.current.timeScale().resetTimeScale();
    chartRef.current.timeScale().fitContent();
  };

  const handleScrollToRealtime = () => {
    if (!chartRef.current) return;
    chartRef.current.timeScale().scrollToRealTime();
  };

  return (
    <div ref={wrapperRef} className={`chart-canvas-wrapper ${isChartFullscreen ? 'chart-fullscreen-active' : ''}`}>
      {/* Top-Left Overlay Stack: Volume Badge + Active Strategy Indicator Setup Cards */}
      <div className="tv-indicators-stack">
        {isVolumeActive && (
          <div className="tv-indicator-badge">
            <div className="tv-indicator-info">
              <span className="tv-indicator-dot" />
              <span className="tv-indicator-name">
                {volumeLabel || (hasMeaningfulVolume ? 'Vol' : 'Vol (Range Tick Activity)')}
              </span>
              <span className={`tv-indicator-val ${showVolume ? volColorClass : 'muted'}`}>
                {showVolume ? formatVol(activeVolume) : 'Hidden'}
              </span>
            </div>
            <div className="tv-indicator-actions">
              <button
                type="button"
                className={`tv-indicator-action ${!showVolume ? 'active' : ''}`}
                title={showVolume ? 'Hide Volume' : 'Show Volume'}
                onClick={onToggleVolume}
                aria-label={showVolume ? 'Hide Volume' : 'Show Volume'}
              >
                {showVolume ? <Eye size={12} /> : <EyeOff size={12} />}
              </button>
              <button
                type="button"
                className="tv-indicator-action remove"
                title="Remove Volume Indicator"
                onClick={onRemoveVolume}
                aria-label="Remove Volume Indicator"
              >
                <X size={12} />
              </button>
            </div>
          </div>
        )}

        {/* Active Strategy Indicator Cards with Ghost -> Confirm (Bold) / Skip Controls */}
        {activeStrategySetups.map((setup) => {
          const state = setupStates[setup.id] ?? 'ghost';
          const isConfirmed = state === 'confirmed';
          const isSkipped = state === 'skipped';

          return (
            <div
              key={setup.id}
              className={`tv-strategy-setup-card ${state}`}
            >
              <div className="tv-strat-card-header">
                <div className="tv-strat-card-title">
                  <Sparkles size={12} className={isConfirmed ? 'green-text' : 'blue-text'} />
                  <strong>{setup.strategyName}</strong>
                  <span className={`tv-setup-mode-pill ${state}`}>
                    {isConfirmed
                      ? '★ CONFIRMED (BOLD)'
                      : isSkipped
                        ? 'SKIPPED'
                        : '◌ GHOST SETUP'}
                  </span>
                </div>
                <button
                  type="button"
                  className="tv-indicator-action remove"
                  title="Remove strategy indicator from chart"
                  onClick={() => onRemoveStrategyIndicator?.(setup.strategyId)}
                >
                  <X size={12} />
                </button>
              </div>

              {!isSkipped ? (
                <>
                  <div className="tv-strat-card-levels">
                    <span className={`tv-dir-tag ${setup.direction.toLowerCase()}`}>
                      {setup.direction === 'LONG' ? '▲ TAKE LONG' : '▼ TAKE SHORT'}
                    </span>
                    <span className="tv-lvl-chip">
                      Entry: <strong>₹{setup.entryPrice.toLocaleString('en-IN')}</strong>
                    </span>
                    <span className="tv-lvl-chip sl">
                      SL: <strong>₹{setup.stopLoss.toLocaleString('en-IN')}</strong> (-{setup.riskPoints} pts)
                    </span>
                    <span className="tv-lvl-chip tgt">
                      Target ({setup.rrRatio}R): <strong>₹{setup.target.toLocaleString('en-IN')}</strong> (+{setup.rewardPoints} pts)
                    </span>
                  </div>
                  <div className="tv-strat-card-footer">
                    <span className="tv-strat-reason">{setup.reason}</span>
                    <div className="tv-strat-actions">
                      {state === 'ghost' ? (
                        <>
                          <button
                            type="button"
                            className="tv-setup-btn confirm"
                            onClick={() => onConfirmSetup?.(setup.id)}
                            title="Confirm trade setup — locks Entry, Stop Loss & Target in bold on the chart"
                          >
                            <Check size={11} />
                            <span>Confirm Trade</span>
                          </button>
                          <button
                            type="button"
                            className="tv-setup-btn skip"
                            onClick={() => onSkipSetup?.(setup.id)}
                            title="Skip this trade setup and hide its ghost lines"
                          >
                            <SkipForward size={11} />
                            <span>Skip</span>
                          </button>
                        </>
                      ) : (
                        <>
                          <button
                            type="button"
                            className="tv-setup-btn ghost-revert"
                            onClick={() => onResetSetup?.(setup.id)}
                            title="Revert back to Ghost preview mode"
                          >
                            <RotateCcw size={11} />
                            <span>Ghost Mode</span>
                          </button>
                          <button
                            type="button"
                            className="tv-setup-btn skip"
                            onClick={() => onSkipSetup?.(setup.id)}
                            title="Skip/dismiss this setup"
                          >
                            <SkipForward size={11} />
                            <span>Skip</span>
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                </>
              ) : (
                <div className="tv-strat-card-skipped-row">
                  <span>Setup skipped for session {setup.sessionDate}.</span>
                  <button
                    type="button"
                    className="tv-setup-btn ghost-revert"
                    onClick={() => onResetSetup?.(setup.id)}
                  >
                    <RotateCcw size={11} />
                    <span>Restore Ghost</span>
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Floating On-Chart Zoom & Fullscreen Navigation Bar */}
      <div className="chart-zoom-bar" role="toolbar" aria-label="Chart zoom and fullscreen controls">
        <button
          type="button"
          className="chart-zoom-btn"
          onClick={handleZoomIn}
          title="Zoom In (or Scroll Wheel Up inside chart)"
          aria-label="Zoom In"
        >
          <ZoomIn size={13} />
        </button>
        <button
          type="button"
          className="chart-zoom-btn"
          onClick={handleZoomOut}
          title="Zoom Out (or Scroll Wheel Down inside chart)"
          aria-label="Zoom Out"
        >
          <ZoomOut size={13} />
        </button>
        <div className="chart-zoom-divider" />
        <button
          type="button"
          className="chart-zoom-btn"
          onClick={handleResetZoom}
          title="Reset Zoom & Fit Candles"
          aria-label="Reset Zoom"
        >
          <RotateCcw size={12} />
        </button>
        <button
          type="button"
          className="chart-zoom-btn"
          onClick={handleScrollToRealtime}
          title="Scroll to Latest Bar"
          aria-label="Scroll to Latest Bar"
        >
          <ArrowRightToLine size={13} />
        </button>
        <div className="chart-zoom-divider" />
        <button
          type="button"
          className={`chart-zoom-btn ${isChartFullscreen ? 'active' : ''}`}
          onClick={handleToggleChartFullscreen}
          title={isChartFullscreen ? 'Exit Chart Fullscreen (ESC)' : 'Fullscreen Chart Only'}
          aria-label={isChartFullscreen ? 'Exit Chart Fullscreen' : 'Fullscreen Chart Only'}
        >
          {isChartFullscreen ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
        </button>
      </div>

      {/* Chart Canvas */}
      <div
        ref={hostRef}
        className="chart-host"
        role="img"
        aria-label={
          isDemo
            ? 'Synthetic demo candlestick chart with volume and strategy overlays.'
            : 'Upstox market candlestick chart with volume and strategy overlays.'
        }
      />

      {/* TradingView-Style Long / Short Position Box Overlay (for Selected Backtest Trade OR Confirmed Live Strategy Setup) */}
      {(selectedTrade || confirmedIndicatorTrade) && (
        <TradingViewPositionOverlay
          chart={chartRef.current}
          candleSeries={candleSeriesRef.current}
          selectedTrade={(selectedTrade ?? confirmedIndicatorTrade)!}
          candles={candles}
          interval={interval}
        />
      )}
    </div>
  );
}
