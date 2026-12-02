import React, { useEffect, useRef, useState } from 'react';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  type IChartApi,
  type UTCTimestamp,
} from 'lightweight-charts';
import {
  RefreshCw,
  ShoppingBag,
} from 'lucide-react';
import { getStockCandles, getStockIndicators } from '../../lib/swing-api';
import type { StockCandle, SwingIndicatorsResponse } from '../../types/swing';

interface SwingChartProps {
  instrumentKey: string;
  symbol: string;
  companyName?: string;
  onOpenPaperTrade?: (stock: { symbol: string; instrumentKey: string; price: number }) => void;
}

export const SwingChart: React.FC<SwingChartProps> = ({
  instrumentKey,
  symbol,
  companyName,
  onOpenPaperTrade,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);

  const [interval, setInterval] = useState<'1d' | '1w' | '1M'>('1d');
  const [candles, setCandles] = useState<StockCandle[]>([]);
  const [indicators, setIndicators] = useState<SwingIndicatorsResponse['indicators'] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Indicator Visibility Toggles
  const [showEma20, setShowEma20] = useState(true);
  const [showEma50, setShowEma50] = useState(true);
  const [showSma200, setShowSma200] = useState(true);
  const [showDonchian, setShowDonchian] = useState(false);
  const [showVolume, setShowVolume] = useState(true);
  const [showRsi, setShowRsi] = useState(true);

  // Load Data
  const fetchData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [candleRes, indRes] = await Promise.all([
        getStockCandles(instrumentKey, interval, 500),
        getStockIndicators(instrumentKey, 500),
      ]);
      setCandles(candleRes.candles || []);
      setIndicators(indRes.indicators || null);
    } catch (err: any) {
      setError(err?.message || 'Failed to load chart data');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (instrumentKey) {
      fetchData();
    }
  }, [instrumentKey, interval]);

  // Chart Rendering
  useEffect(() => {
    if (!containerRef.current || candles.length === 0) return;

    // Clear previous chart
    if (chartRef.current) {
      chartRef.current.remove();
      chartRef.current = null;
    }

    const chart = createChart(containerRef.current, {
      width: containerRef.current.clientWidth,
      height: 560,
      layout: {
        background: { type: ColorType.Solid, color: '#090d16' },
        textColor: '#94a3b8',
        fontSize: 12,
        fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
      },
      grid: {
        vertLines: { color: 'rgba(30, 41, 59, 0.45)' },
        horzLines: { color: 'rgba(30, 41, 59, 0.45)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderColor: 'rgba(51, 65, 85, 0.6)',
        scaleMargins: {
          top: 0.1,
          bottom: showVolume || showRsi ? 0.25 : 0.1,
        },
      },
      timeScale: {
        borderColor: 'rgba(51, 65, 85, 0.6)',
        timeVisible: true,
        secondsVisible: false,
      },
    });

    chartRef.current = chart;

    // 1. Candlestick Series
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#10b981',
      downColor: '#ef4444',
      borderVisible: false,
      wickUpColor: '#10b981',
      wickDownColor: '#ef4444',
    });

    const candleData = candles.map((c) => ({
      time: c.time as UTCTimestamp,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));
    candleSeries.setData(candleData);

    // 2. Volume Series (Pane 1 if separate or overlay)
    if (showVolume) {
      const volumeSeries = chart.addSeries(HistogramSeries, {
        priceFormat: { type: 'volume' },
        priceScaleId: 'volume',
      });
      chart.priceScale('volume').applyOptions({
        scaleMargins: { top: 0.8, bottom: 0 },
      });
      const volData = candles.map((c) => ({
        time: c.time as UTCTimestamp,
        value: c.volume || 0,
        color: c.close >= c.open ? 'rgba(16, 185, 129, 0.35)' : 'rgba(239, 68, 68, 0.35)',
      }));
      volumeSeries.setData(volData);
    }

    // 3. Technical Indicator Overlays
    if (indicators && interval === '1d') {
      // EMA 20 (Cyan)
      if (showEma20 && indicators.ema20) {
        const ema20Series = chart.addSeries(LineSeries, {
          color: '#06b6d4',
          lineWidth: 2,
          title: 'EMA 20',
        });
        const d = candles
          .map((c, i) => ({ time: c.time as UTCTimestamp, value: indicators.ema20[i] }))
          .filter((pt): pt is { time: UTCTimestamp; value: number } => pt.value !== null && pt.value !== undefined);
        ema20Series.setData(d);
      }

      // EMA 50 (Orange)
      if (showEma50 && indicators.ema50) {
        const ema50Series = chart.addSeries(LineSeries, {
          color: '#f97316',
          lineWidth: 2,
          title: 'EMA 50',
        });
        const d = candles
          .map((c, i) => ({ time: c.time as UTCTimestamp, value: indicators.ema50[i] }))
          .filter((pt): pt is { time: UTCTimestamp; value: number } => pt.value !== null && pt.value !== undefined);
        ema50Series.setData(d);
      }

      // SMA 200 (Purple)
      if (showSma200 && indicators.sma200) {
        const sma200Series = chart.addSeries(LineSeries, {
          color: '#a855f7',
          lineWidth: 2,
          title: 'SMA 200',
        });
        const d = candles
          .map((c, i) => ({ time: c.time as UTCTimestamp, value: indicators.sma200[i] }))
          .filter((pt): pt is { time: UTCTimestamp; value: number } => pt.value !== null && pt.value !== undefined);
        sma200Series.setData(d);
      }

      // Donchian 20 High/Low
      if (showDonchian && indicators.donchian_upper_20 && indicators.donchian_lower_20) {
        const upSeries = chart.addSeries(LineSeries, {
          color: 'rgba(52, 211, 153, 0.8)',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          title: 'DC 20 Upper',
        });
        const lowSeries = chart.addSeries(LineSeries, {
          color: 'rgba(248, 113, 113, 0.8)',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          title: 'DC 20 Lower',
        });
        const upData = candles
          .map((c, i) => ({ time: c.time as UTCTimestamp, value: indicators.donchian_upper_20[i] }))
          .filter((pt): pt is { time: UTCTimestamp; value: number } => pt.value !== null && pt.value !== undefined);
        const lowData = candles
          .map((c, i) => ({ time: c.time as UTCTimestamp, value: indicators.donchian_lower_20[i] }))
          .filter((pt): pt is { time: UTCTimestamp; value: number } => pt.value !== null && pt.value !== undefined);
        upSeries.setData(upData);
        lowSeries.setData(lowData);
      }
    }

    chart.timeScale().fitContent();

    // Resize observer
    const handleResize = () => {
      if (containerRef.current && chartRef.current) {
        chartRef.current.applyOptions({ width: containerRef.current.clientWidth });
      }
    };
    window.addEventListener('resize', handleResize);

    return () => {
      window.removeEventListener('resize', handleResize);
      if (chartRef.current) {
        chartRef.current.remove();
        chartRef.current = null;
      }
    };
  }, [candles, indicators, showEma20, showEma50, showSma200, showDonchian, showVolume]);

  const lastCandle = candles[candles.length - 1];
  const prevCandle = candles[candles.length - 2];
  const priceChange = lastCandle && prevCandle ? lastCandle.close - prevCandle.close : 0;
  const pctChange = prevCandle && prevCandle.close > 0 ? (priceChange / prevCandle.close) * 100 : 0;

  return (
    <div className="swing-chart-container">
      {/* Top Header Bar */}
      <div className="swing-chart-header">
        <div className="stock-info">
          <div className="symbol-row">
            <span className="stock-symbol">{symbol}</span>
            <span className="exchange-badge">NSE CASH</span>
            {lastCandle && (
              <span className={`price-quote ${priceChange >= 0 ? 'bull' : 'bear'}`}>
                ₹{lastCandle.close.toFixed(2)}
                <span className="price-diff">
                  {priceChange >= 0 ? '+' : ''}
                  {priceChange.toFixed(2)} ({pctChange.toFixed(2)}%)
                </span>
              </span>
            )}
          </div>
          {companyName && <div className="company-name">{companyName}</div>}
        </div>

        {/* Timeframe selector */}
        <div className="chart-controls">
          <div className="timeframe-buttons">
            <button
              className={`tf-btn ${interval === '1d' ? 'active' : ''}`}
              onClick={() => setInterval('1d')}
            >
              1D
            </button>
            <button
              className={`tf-btn ${interval === '1w' ? 'active' : ''}`}
              onClick={() => setInterval('1w')}
            >
              1W
            </button>
            <button
              className={`tf-btn ${interval === '1M' ? 'active' : ''}`}
              onClick={() => setInterval('1M')}
            >
              1M
            </button>
          </div>

          {/* Indicator toggles */}
          <div className="indicator-pills">
            <button
              className={`ind-pill ${showEma20 ? 'active cyan' : ''}`}
              onClick={() => setShowEma20(!showEma20)}
            >
              EMA 20
            </button>
            <button
              className={`ind-pill ${showEma50 ? 'active orange' : ''}`}
              onClick={() => setShowEma50(!showEma50)}
            >
              EMA 50
            </button>
            <button
              className={`ind-pill ${showSma200 ? 'active purple' : ''}`}
              onClick={() => setShowSma200(!showSma200)}
            >
              SMA 200
            </button>
            <button
              className={`ind-pill ${showDonchian ? 'active green' : ''}`}
              onClick={() => setShowDonchian(!showDonchian)}
            >
              Donchian 20
            </button>
            <button
              className={`ind-pill ${showVolume ? 'active' : ''}`}
              onClick={() => setShowVolume(!showVolume)}
            >
              Volume
            </button>
            <button
              className={`ind-pill ${showRsi ? 'active' : ''}`}
              onClick={() => setShowRsi(!showRsi)}
            >
              RSI 14
            </button>
          </div>

          {/* Actions */}
          <button className="chart-action-btn" onClick={fetchData} title="Refresh Data">
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
          </button>

          {lastCandle && onOpenPaperTrade && (
            <button
              className="paper-trade-btn"
              onClick={() =>
                onOpenPaperTrade({
                  symbol,
                  instrumentKey,
                  price: lastCandle.close,
                })
              }
            >
              <ShoppingBag size={14} /> Paper Trade
            </button>
          )}
        </div>
      </div>

      {/* Main Chart Canvas */}
      <div className="chart-canvas-wrapper" ref={containerRef}>
        {loading && <div className="chart-loading-overlay">Loading chart data...</div>}
        {error && <div className="chart-error-overlay">{error}</div>}
      </div>

      {/* Footer Technical Bar */}
      {lastCandle && indicators && (
        <div className="chart-footer-stats">
          <div className="stat-item">
            <span className="lbl">Open:</span> ₹{lastCandle.open.toFixed(2)}
          </div>
          <div className="stat-item">
            <span className="lbl">High:</span> ₹{(lastCandle.high ?? 0).toFixed(2)}
          </div>
          <div className="stat-item">
            <span className="lbl">Low:</span> ₹{(lastCandle.low ?? 0).toFixed(2)}
          </div>
          <div className="stat-item">
            <span className="lbl">Volume:</span> {Number(lastCandle.volume || 0).toLocaleString()}
          </div>
          {indicators.atr14 && indicators.atr14[indicators.atr14.length - 1] && (
            <div className="stat-item">
              <span className="lbl">ATR(14):</span> ₹{indicators.atr14[indicators.atr14.length - 1]?.toFixed(2)}
            </div>
          )}
          {indicators.rsi14 && indicators.rsi14[indicators.rsi14.length - 1] && (
            <div className="stat-item">
              <span className="lbl">RSI(14):</span> {indicators.rsi14[indicators.rsi14.length - 1]?.toFixed(1)}
            </div>
          )}
          {indicators.rs63 && indicators.rs63[indicators.rs63.length - 1] !== null && (
            <div className="stat-item">
              <span className="lbl">RS vs Nifty (63D):</span>{' '}
              <span className={(indicators.rs63[indicators.rs63.length - 1] || 0) >= 0 ? 'bull' : 'bear'}>
                {(indicators.rs63[indicators.rs63.length - 1] || 0) >= 0 ? '+' : ''}
                {indicators.rs63[indicators.rs63.length - 1]?.toFixed(1)}%
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
