import { useEffect, useRef, useState } from 'react';
import type { IChartApi, ISeriesApi, UTCTimestamp } from 'lightweight-charts';
import type { Candle, Interval, Trade } from '../types/market';
import { findTradeCandle, toIstDateStr } from '../lib/chartUtils';

interface Props {
  chart: IChartApi | null;
  candleSeries: ISeriesApi<'Candlestick'> | null;
  selectedTrade: Trade | null;
  candles: Candle[];
  interval?: Interval;
}

export default function TradingViewPositionOverlay({
  chart,
  candleSeries,
  selectedTrade,
  candles,
  interval = '5m',
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [, setTrigger] = useState(0);

  // Position badge placement: 'right' (outside bars, recommended), 'center', or 'compact'
  const [cardPlacement, setCardPlacement] = useState<'right' | 'center' | 'compact'>('right');
  const [isGhost, setIsGhost] = useState<boolean>(false);

  // Smoothly sync overlay with chart panning, zooming, and container resizing
  useEffect(() => {
    if (!chart) return;
    const timeScale = chart.timeScale();
    const handleRangeChange = () => setTrigger((v) => v + 1);

    timeScale.subscribeVisibleLogicalRangeChange(handleRangeChange);
    timeScale.subscribeVisibleTimeRangeChange(handleRangeChange);
    window.addEventListener('resize', handleRangeChange);

    return () => {
      try {
        timeScale.unsubscribeVisibleLogicalRangeChange(handleRangeChange);
        timeScale.unsubscribeVisibleTimeRangeChange(handleRangeChange);
      } catch {
        // ignore
      }
      window.removeEventListener('resize', handleRangeChange);
    };
  }, [chart]);

  if (!chart || !candleSeries || !selectedTrade || candles.length === 0) {
    return null;
  }

  const entryDateHint = (selectedTrade as any).entry_date || selectedTrade.session_date;
  const exitDateHint = (selectedTrade as any).exit_date;
  const entryCandle = findTradeCandle(candles, selectedTrade.entry_time, interval, entryDateHint);
  const exitCandle = findTradeCandle(candles, selectedTrade.exit_time, interval, exitDateHint);

  if (!entryCandle) return null;

  const x1 = chart.timeScale().timeToCoordinate(entryCandle.time as UTCTimestamp);
  if (x1 === null) return null;

  const rawX2 = exitCandle ? chart.timeScale().timeToCoordinate(exitCandle.time as UTCTimestamp) : null;
  const holdingBars = Math.max(1, selectedTrade.holding_duration_bars || 1);
  const fallbackWidth = Math.min(200, Math.max(80, holdingBars * 8));
  const resolvedX2 = rawX2 !== null ? Math.max(x1, rawX2) : x1 + fallbackWidth;

  const boxLeft = Math.max(0, x1 - 8);
  const boxRight = Math.max(boxLeft + 36, resolvedX2 + 8);
  const boxWidth = boxRight - boxLeft;

  const entryY = candleSeries.priceToCoordinate(selectedTrade.entry_price);
  const targetY = candleSeries.priceToCoordinate(selectedTrade.target);
  const stopY = candleSeries.priceToCoordinate(selectedTrade.stop_loss);
  const exitY = candleSeries.priceToCoordinate(selectedTrade.exit_price) ?? (selectedTrade.direction === 'LONG' ? targetY : stopY);

  if (entryY === null || targetY === null || stopY === null) {
    return null;
  }

  const isLong = selectedTrade.direction === 'LONG';
  const entryPrice = selectedTrade.entry_price;
  const targetPrice = selectedTrade.target;
  const stopPrice = selectedTrade.stop_loss;
  const qty = selectedTrade.quantity;

  // Calculate Points, Percentages, and Amounts strictly from trade plan
  const targetPts = selectedTrade.planned_reward_points ?? (isLong
    ? Math.max(0.01, targetPrice - entryPrice)
    : Math.max(0.01, entryPrice - targetPrice));
  const targetPct = (targetPts / entryPrice) * 100;
  const targetAmount = selectedTrade.planned_reward_amount ?? (targetPts * qty);

  const stopPts = selectedTrade.planned_risk_points ?? (isLong
    ? Math.max(0.01, entryPrice - stopPrice)
    : Math.max(0.01, stopPrice - entryPrice));
  const stopPct = (stopPts / entryPrice) * 100;
  const stopAmount = selectedTrade.planned_risk_amount ?? (stopPts * qty);

  const riskReward = (selectedTrade.planned_rr ?? (stopPts > 0 ? targetPts / stopPts : 2.0)).toFixed(2);
  const closedPnLStr = `${selectedTrade.net_pnl >= 0 ? '+' : ''}${selectedTrade.net_pnl.toFixed(2)}`;

  // Vertical Geometry
  let topY: number;
  let bottomY: number;
  let profitY: number;
  let profitH: number;
  let lossY: number;
  let lossH: number;
  let topPillType: 'target' | 'stop';
  let bottomPillType: 'target' | 'stop';
  let topPillText: string;
  let bottomPillText: string;

  if (isLong) {
    // LONG: Target is above entry (top), Stop is below entry (bottom)
    topY = targetY;
    bottomY = stopY;
    profitY = targetY;
    profitH = Math.max(2, entryY - targetY);
    lossY = entryY;
    lossH = Math.max(2, stopY - entryY);

    topPillType = 'target';
    topPillText = `Target: ${targetPts.toFixed(2)} (${targetPct.toFixed(3)}%) ${qty}, Amount: ${targetAmount.toFixed(2)}`;

    bottomPillType = 'stop';
    bottomPillText = `Stop: ${stopPts.toFixed(2)} (${stopPct.toFixed(3)}%) ${qty}, Amount: ${stopAmount.toFixed(2)}`;
  } else {
    // SHORT: Stop is above entry (top), Target is below entry (bottom)
    topY = stopY;
    bottomY = targetY;
    lossY = stopY;
    lossH = Math.max(2, entryY - stopY);
    profitY = entryY;
    profitH = Math.max(2, targetY - entryY);

    topPillType = 'stop';
    topPillText = `Stop: ${stopPts.toFixed(2)} (${stopPct.toFixed(3)}%) ${qty}, Amount: ${stopAmount.toFixed(2)}`;

    bottomPillType = 'target';
    bottomPillText = `Target: ${targetPts.toFixed(2)} (${targetPct.toFixed(3)}%) ${qty}, Amount: ${targetAmount.toFixed(2)}`;
  }

  // Anchor Handles (TradingView blue square handles)
  const handles = [
    { x: boxLeft, y: topY },
    { x: boxLeft, y: entryY },
    { x: boxLeft, y: bottomY },
    { x: boxRight, y: topY },
    { x: boxRight, y: entryY },
    { x: boxRight, y: bottomY },
  ];

  // Viewport bounds clamping to prevent pills and card from colliding with right Y-axis
  const containerHeight = containerRef.current?.clientHeight ?? 500;
  const containerWidth = containerRef.current?.clientWidth ?? 1000;
  const plotRight = Math.max(320, containerWidth - 110);
  const clampedTopY = Math.max(28, Math.min(containerHeight - 70, topY));
  const clampedBottomY = Math.max(28, Math.min(containerHeight - 34, bottomY));
  const pillLeft = Math.max(8, Math.min(plotRight - 220, boxLeft));
  const entryDateDisplay = entryDateHint ? String(entryDateHint).slice(0, 10) : toIstDateStr(entryCandle.time);
  const exitDateDisplay = exitDateHint
    ? String(exitDateHint).slice(0, 10)
    : exitCandle
      ? toIstDateStr(exitCandle.time)
      : toIstDateStr(selectedTrade.exit_time);

  // Compute card coordinates according to placement mode (defaults outside bars and clear of Y-axis)
  let cardX: number;
  let cardTransform: string;
  const centerCardY = Math.max(80, Math.min(containerHeight - 80, entryY));

  if (cardPlacement === 'right') {
    if (boxRight + 236 < plotRight) {
      cardX = boxRight + 14;
      cardTransform = 'translate(0, -50%)';
    } else {
      cardX = Math.max(10, Math.min(plotRight - 224, boxLeft - 228));
      cardTransform = 'translate(0, -50%)';
    }
  } else if (cardPlacement === 'compact') {
    cardX =
      boxRight + 175 < plotRight
        ? boxRight + 12
        : Math.max(10, Math.min(plotRight - 165, boxLeft - 165));
    cardTransform = 'translate(0, -50%)';
  } else {
    // Center inside the box
    cardX = Math.max(115, Math.min(plotRight - 115, boxLeft + boxWidth / 2));
    cardTransform = 'translate(-50%, -50%)';
  }

  return (
    <div ref={containerRef} className="tv-position-overlay-wrapper" aria-hidden="true">
      <svg width="100%" height="100%" style={{ position: 'absolute', top: 0, left: 0 }}>
        <defs>
          <filter id="tv-shadow" x="-20%" y="-20%" width="140%" height="140%">
            <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#000000" floodOpacity="0.5" />
          </filter>
        </defs>

        {/* Profit Zone (Green/Teal) */}
        <rect
          x={boxLeft}
          y={profitY}
          width={boxWidth}
          height={profitH}
          fill="rgba(8, 153, 129, 0.22)"
          stroke="rgba(8, 153, 129, 0.45)"
          strokeWidth="1"
        />

        {/* Loss Zone (Red) */}
        <rect
          x={boxLeft}
          y={lossY}
          width={boxWidth}
          height={lossH}
          fill="rgba(242, 54, 69, 0.22)"
          stroke="rgba(242, 54, 69, 0.45)"
          strokeWidth="1"
        />

        {/* Dashed diagonal trajectory line from Entry (x1, entryY) to Exit (resolvedX2, exitY) */}
        <line
          x1={x1}
          y1={entryY}
          x2={resolvedX2}
          y2={exitY ?? (isLong ? targetY : stopY)}
          stroke="rgba(255, 255, 255, 0.6)"
          strokeDasharray="4 4"
          strokeWidth="1.5"
        />

        {/* Anchor handles (Blue rounded squares) */}
        {handles.map((h, idx) => (
          <rect
            key={idx}
            x={h.x - 5}
            y={h.y - 5}
            width="10"
            height="10"
            rx="3"
            fill="#131722"
            stroke="#2962ff"
            strokeWidth="2"
          />
        ))}

        {/* Entry anchor circle connecting trajectory cleanly to entry price */}
        <circle
          cx={x1}
          cy={entryY}
          r="4.5"
          fill="#06b6d4"
          stroke="#ffffff"
          strokeWidth="1.75"
          filter="url(#tv-shadow)"
        />

        {/* Exit point anchor circle (detailed price/reason live on Y-axis, HUD, and card) */}
        {exitY !== null && (
          <circle
            cx={resolvedX2}
            cy={exitY}
            r="5"
            fill={selectedTrade.net_pnl >= 0 ? '#089981' : '#f23645'}
            stroke="#ffffff"
            strokeWidth="2"
            filter="url(#tv-shadow)"
          />
        )}
      </svg>

      {/* Top Pill Badge (Stop for Short, Target for Long) */}
      <div
        className={`tv-pos-pill ${topPillType === 'target' ? 'target-pill' : 'stop-pill'}`}
        style={{ left: pillLeft, top: clampedTopY - 26 }}
      >
        {topPillText}
      </div>

      {/* Bottom Pill Badge (Target for Short, Stop for Long) */}
      <div
        className={`tv-pos-pill ${bottomPillType === 'target' ? 'target-pill' : 'stop-pill'}`}
        style={{ left: pillLeft, top: clampedBottomY + 5 }}
      >
        {bottomPillText}
      </div>

      {/* Floating PnL & Position Card */}
      <div
        className={`tv-pos-center-card ${cardPlacement === 'compact' ? 'compact-mode' : ''} ${isGhost ? 'ghost-mode' : ''} ${selectedTrade.net_pnl >= 0 ? 'card-win' : 'card-loss'}`}
        style={{
          left: cardX,
          top: centerCardY,
          transform: cardTransform,
        }}
      >
        <div className="tv-card-header-bar">
          <span className="tv-card-badge-tag">
            {isLong ? 'LONG' : 'SHORT'} #{selectedTrade.trade_number}
          </span>
          <div className="tv-card-actions">
            <button
              type="button"
              className="tv-card-action-btn"
              title={cardPlacement === 'right' ? 'Move to Center of trade' : 'Move to Right (Outside Bars)'}
              onClick={(e) => {
                e.stopPropagation();
                setCardPlacement((p) => (p === 'right' ? 'center' : 'right'));
              }}
            >
              {cardPlacement === 'right' ? '⇤ Center' : '⇥ Right'}
            </button>
            <button
              type="button"
              className={`tv-card-action-btn ${isGhost ? 'active' : ''}`}
              title="Toggle Ghost Mode (Transparent so candles underneath are visible)"
              onClick={(e) => {
                e.stopPropagation();
                setIsGhost((g) => !g);
              }}
            >
              {isGhost ? 'Solid' : '👻 Ghost'}
            </button>
            <button
              type="button"
              className="tv-card-action-btn"
              title={cardPlacement === 'compact' ? 'Expand details' : 'Compact pill'}
              onClick={(e) => {
                e.stopPropagation();
                setCardPlacement((p) => (p === 'compact' ? 'right' : 'compact'));
              }}
            >
              {cardPlacement === 'compact' ? '↕' : '−'}
            </button>
          </div>
        </div>

        {cardPlacement === 'compact' ? (
          <div className="tv-pos-compact-content">
            <span className={`tv-compact-pnl ${selectedTrade.net_pnl >= 0 ? 'green-text' : 'red-text'}`}>
              {closedPnLStr}
            </span>
            <span className="tv-compact-r">
              ({selectedTrade.realized_r !== undefined ? `${selectedTrade.realized_r}R` : `${riskReward}R`})
            </span>
          </div>
        ) : (
          <>
            <span className="tv-pos-center-title">
              Closed PnL: <strong className={selectedTrade.net_pnl >= 0 ? 'green-text' : 'red-text'}>{closedPnLStr}</strong>, Qty: {qty}
            </span>
            <span className="tv-pos-center-sub">
              Target R:R: {riskReward}R {selectedTrade.realized_r !== undefined ? `· Realized: ${selectedTrade.realized_r}R` : ''}
            </span>
            {(interval === '1d' || interval === '1w') && (
              <span className="tv-pos-center-sub" style={{ marginTop: '2px', color: '#94a3b8' }}>
                {entryDateDisplay} → {exitDateDisplay} ({holdingBars}B)
              </span>
            )}
            {selectedTrade.exceeds_risk_budget && (
              <span style={{ fontSize: '10px', color: '#f59e0b', fontWeight: 600, display: 'block', marginTop: '3px' }}>
                ⚠️ Min 1-lot position exceeds risk budget
              </span>
            )}
          </>
        )}
      </div>
    </div>
  );
}
