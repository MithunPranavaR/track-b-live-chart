import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ColorType,
  LineSeries,
  createChart,
  type IChartApi,
} from 'lightweight-charts';
import {
  Play,
  TrendingUp,
  Receipt,
  FileSpreadsheet,
  Download,
  Search,
  Layers,
  Coins,
  RefreshCw,
  X,
  ChevronDown,
  Check,
  Target,
  Shield,
  Eye,
  AlertTriangle,
} from 'lucide-react';
import { runSwingBacktest, getSwingStrategies } from '../../lib/swing-api';
import type {
  SwingBacktestResult,
  SwingStrategy,
  SwingUniverse,
} from '../../types/swing';

export interface SwingBacktestCockpitProps {
  strategies?: SwingStrategy[];
  universes?: SwingUniverse[];
  onSelectStock?: (stock: { symbol: string; instrumentKey: string }) => void;
  onInspectRunInResults?: (runData: any) => void;
}

const DEFAULT_POPULAR_STOCKS = [
  { symbol: 'RELIANCE', name: 'Reliance Industries', price: 1250 },
  { symbol: 'TCS', name: 'Tata Consultancy Services', price: 4120 },
  { symbol: 'INFY', name: 'Infosys Limited', price: 1875 },
  { symbol: 'HDFCBANK', name: 'HDFC Bank Limited', price: 1740 },
  { symbol: 'ICICIBANK', name: 'ICICI Bank Limited', price: 1318 },
  { symbol: 'ITC', name: 'ITC Limited', price: 485 },
  { symbol: 'SBIN', name: 'State Bank of India', price: 820 },
  { symbol: 'BHARTIARTL', name: 'Bharti Airtel', price: 1610 },
  { symbol: 'TATAMOTORS', name: 'Tata Motors', price: 920 },
  { symbol: 'LT', name: 'Larsen & Toubro', price: 3620 },
];

const fmtCurr = (val: number | undefined | null, digits: number = 2): string => {
  if (val == null || !Number.isFinite(Number(val))) return '0.00';
  return Number(val).toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
};

const fmtNum = (val: number | undefined | null, digits: number = 0): string => {
  if (val == null || !Number.isFinite(Number(val))) return '0';
  return Number(val).toLocaleString('en-IN', { maximumFractionDigits: digits });
};

const fmtPct = (val: number | undefined | null, digits: number = 2): string => {
  if (val == null || !Number.isFinite(Number(val))) return '0.00';
  return Number(val).toFixed(digits);
};

export const FALLBACK_STRATEGIES: SwingStrategy[] = [
  {
    strategy_id: 'TREND_STAGE2_MINERVINI',
    name: 'Minervini Stage 2 Trend Template',
    category: 'PULLBACK',
    description: 'Trend template: Price > 50 SMA > 150 SMA > 200 SMA with rising 200 SMA and low near-term volatility.',
    default_target_rr: 2.0,
    max_holding_bars: 60,
  },
  {
    strategy_id: 'BREAKOUT_VCP',
    name: 'Volatility Contraction Pattern (VCP)',
    category: 'BREAKOUT',
    description: 'Mark Minervini contraction pattern with progressive compression and volume dry-up before breakout.',
    default_target_rr: 2.0,
    max_holding_bars: 45,
  },
  {
    strategy_id: 'BREAKOUT_52W_HIGH',
    name: '52-Week High Breakout',
    category: 'BREAKOUT',
    description: 'Weinstein Stage 2 breakout to new 52-week highs with heavy institutional volume expansion.',
    default_target_rr: 2.5,
    max_holding_bars: 60,
  },
  {
    strategy_id: 'TREND_EMA_MOMENTUM',
    name: '20/50 EMA Trend Momentum Pullback',
    category: 'PULLBACK',
    description: 'Classic institutional pullback to rising 20 or 50 EMA during structural uptrends.',
    default_target_rr: 2.0,
    max_holding_bars: 30,
  },
  {
    strategy_id: 'BREAKOUT_DONCHIAN_20D',
    name: 'Donchian 20D Channel Breakout',
    category: 'BREAKOUT',
    description: 'Richard Donchian classic 20-day high channel breakout with ATR-based trailing exits.',
    default_target_rr: 2.0,
    max_holding_bars: 60,
  },
  {
    strategy_id: 'MEAN_REV_RSI2_CONNORS',
    name: 'Connors 2-Period RSI Mean Reversion',
    category: 'MEAN_REVERSION',
    description: 'Larry Connors RSI-2 < 10 pullback in stocks trading above 200 SMA with quick target reversion.',
    default_target_rr: 1.5,
    max_holding_bars: 15,
  },
  {
    strategy_id: 'VOLUME_POCKET_PIVOT',
    name: 'Institutional Volume Pocket Pivot',
    category: 'MOMENTUM',
    description: 'Gil Morales & Chris Kacher pocket pivot volume accumulation signature within moving averages.',
    default_target_rr: 2.0,
    max_holding_bars: 35,
  },
];

export const SwingBacktestCockpit: React.FC<SwingBacktestCockpitProps> = ({
  strategies,
  universes,
  onSelectStock,
  onInspectRunInResults,
}) => {
  // 1. Research Mode: Single Stock vs Multi-Stock Basket vs Benchmark Universe
  const [researchMode, setResearchMode] = useState<'SINGLE_STOCK' | 'MULTI_STOCK' | 'BATCH_UNIVERSE'>('SINGLE_STOCK');

  // Stock selections
  const [selectedStockSymbol, setSelectedStockSymbol] = useState<string>('RELIANCE');
  const [selectedStockSymbols, setSelectedStockSymbols] = useState<string[]>(['RELIANCE', 'TCS', 'INFY', 'HDFCBANK']);
  const [selectedUniverse, setSelectedUniverse] = useState<string>('NIFTY_50');

  // Internal fetched strategies if not provided via props
  const [internalStrategies, setInternalStrategies] = useState<SwingStrategy[]>([]);
  useEffect(() => {
    if (!strategies || strategies.length === 0) {
      getSwingStrategies().then((data) => {
        if (data && data.length > 0) setInternalStrategies(data);
      }).catch(() => {});
    }
  }, [strategies]);

  // Strategy Selections (Multi-Strategy Support)
  const allStrategies = useMemo(() => {
    if (strategies && strategies.length > 0) return strategies;
    if (internalStrategies.length > 0) return internalStrategies;
    return FALLBACK_STRATEGIES;
  }, [strategies, internalStrategies]);

  const entryStrategies = useMemo(() => {
    return allStrategies.filter((s) => !s.role || s.role === 'ENTRY_STRATEGY');
  }, [allStrategies]);

  const [selectedStrategyIds, setSelectedStrategyIds] = useState<string[]>([
    'TREND_STAGE2_MINERVINI',
    'BREAKOUT_VCP',
    'BREAKOUT_52W_HIGH',
    'TREND_EMA_MOMENTUM',
  ]);
  const [isStrategyDrawerOpen, setIsStrategyDrawerOpen] = useState<boolean>(false);
  const [strategySearchQuery, setStrategySearchQuery] = useState<string>('');
  const [strategyCategoryFilter, setStrategyCategoryFilter] = useState<string>('ALL');

  // Timeframe & Dates
  const [timeframe, setTimeframe] = useState<string>('1d');
  const [startDate, setStartDate] = useState<string>('2022-01-03');
  const [endDate, setEndDate] = useState<string>('2026-11-09');

  // Base Capital & Sizing Mode
  const [baseCapital, setBaseCapital] = useState<number>(100000);
  const [sizingMode, setSizingMode] = useState<'fixed_capital' | 'compounded_equity' | 'risk_pct'>('fixed_capital');
  const [riskPct, setRiskPct] = useState<number>(1.0);

  // Expected Target Profit % & Stop Loss % (Derived Break-Even Win Rate & Payoff Ratio)
  const [targetProfitPct, setTargetProfitPct] = useState<number>(10.0);
  const [stopLossPct, setStopLossPct] = useState<number>(5.0);

  // Live Calculated Payoff Ratio and Implied Break-Even Win Rate
  const { targetRr, breakevenWinRate } = useMemo(() => {
    const sl = Math.max(0.1, stopLossPct);
    const tp = Math.max(0.1, targetProfitPct);
    const rr = Number((tp / sl).toFixed(2));
    const be = Number(((sl / (tp + sl)) * 100).toFixed(1));
    return { targetRr: rr, breakevenWinRate: be };
  }, [targetProfitPct, stopLossPct]);

  // Operational Constraints
  const [maxHoldingBars, setMaxHoldingBars] = useState<number>(60);
  const [slippagePct, setSlippagePct] = useState<number>(0.0005); // 0.05%
  const [brokerProfile, setBrokerProfile] = useState<'UPSTOX' | 'ZERODHA'>('UPSTOX');

  // Execution & Results State
  const [running, setRunning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SwingBacktestResult | null>(null);
  const [activeRunIndex, setActiveRunIndex] = useState<number>(0);

  // Active individual run displayed in charts & ledger
  const activeResult: SwingBacktestResult | null = useMemo(() => {
    if (!result) return null;
    if (result.runs && result.runs.length > 0) {
      return result.runs[activeRunIndex] || result.runs[0] || null;
    }
    return result.run_id ? result : null;
  }, [result, activeRunIndex]);

  // Ledger filters
  const [tradeFilter, setTradeFilter] = useState<'ALL' | 'WINS' | 'LOSSES'>('ALL');
  const [ledgerSearch, setLedgerSearch] = useState<string>('');

  // Lightweight Chart References
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);

  // Dynamic Quantity Sizing Breakdown
  const sizingPreview = useMemo(() => {
    const examples = [
      { price: 500, label: 'Stock @ ₹500' },
      { price: 1000, label: 'Stock @ ₹1,000' },
      { price: 2000, label: 'Stock @ ₹2,000' },
      { price: 3000, label: 'Stock @ ₹3,000' },
    ];
    return examples.map((ex) => {
      const shares = Math.floor(baseCapital / ex.price);
      const outlay = shares * ex.price;
      return { ...ex, shares, outlay };
    });
  }, [baseCapital]);

  // Filtered strategies for Drawer
  const filteredStrategiesForDrawer = useMemo(() => {
    return allStrategies.filter((s) => {
      if (strategyCategoryFilter !== 'ALL' && s.category !== strategyCategoryFilter) {
        return false;
      }
      if (strategySearchQuery.trim()) {
        const q = strategySearchQuery.toLowerCase();
        return (
          s.name.toLowerCase().includes(q) ||
          s.strategy_id.toLowerCase().includes(q) ||
          (s.description && s.description.toLowerCase().includes(q))
        );
      }
      return true;
    });
  }, [allStrategies, strategyCategoryFilter, strategySearchQuery]);

  // Core 5 preset strategies for quick reset
  const handleResetCoreStrategies = () => {
    const core = ['TREND_STAGE2_MINERVINI', 'BREAKOUT_VCP', 'BREAKOUT_52W_HIGH', 'TREND_EMA_MOMENTUM', 'BREAKOUT_DONCHIAN_20D'];
    setSelectedStrategyIds(core.filter((id) => allStrategies.some((s) => s.strategy_id === id)));
  };

  // Stock Basket selection toggle
  const toggleStockInBasket = (sym: string) => {
    setSelectedStockSymbols((curr) =>
      curr.includes(sym) ? (curr.length > 1 ? curr.filter((s) => s !== sym) : curr) : [...curr, sym]
    );
  };

  // Run Backtest Execution
  const handleRunBacktest = async () => {
    if (selectedStrategyIds.length === 0) {
      setError('Please select at least one strategy engine.');
      return;
    }
    setRunning(true);
    setError(null);
    try {
      const payload: any = {
        strategy_ids: selectedStrategyIds,
        strategy_id: selectedStrategyIds[0],
        start_date: startDate,
        end_date: endDate,
        initial_capital: baseCapital,
        sizing_mode: sizingMode,
        sizing_value: sizingMode === 'risk_pct' ? riskPct : baseCapital,
        target_profit_pct: targetProfitPct,
        stop_loss_pct: stopLossPct,
        target_rr: targetRr,
        max_holding_bars: maxHoldingBars,
        slippage_pct: slippagePct,
        broker_profile: brokerProfile,
        timeframe,
      };

      if (researchMode === 'SINGLE_STOCK') {
        payload.symbol = selectedStockSymbol;
        payload.max_open_positions = 1;
      } else if (researchMode === 'MULTI_STOCK') {
        payload.symbols = selectedStockSymbols;
        payload.max_open_positions = Math.min(8, selectedStockSymbols.length);
      } else {
        payload.universe = selectedUniverse;
        payload.max_open_positions = 8;
      }

      const res = await runSwingBacktest(payload);
      setResult(res);
      setActiveRunIndex(0);
    } catch (err: any) {
      setError(err?.message || 'Backtest execution failed');
    } finally {
      setRunning(false);
    }
  };

  // Equity Curve Chart Rendering
  useEffect(() => {
    if (!chartContainerRef.current || !activeResult || !activeResult.equity_curve || activeResult.equity_curve.length === 0) {
      return;
    }

    if (chartRef.current) {
      chartRef.current.remove();
      chartRef.current = null;
    }

    const chart = createChart(chartContainerRef.current, {
      width: chartContainerRef.current.clientWidth,
      height: 340,
      layout: {
        background: { type: ColorType.Solid, color: '#090e17' },
        textColor: '#94a3b8',
        fontSize: 11,
        fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
      },
      grid: {
        vertLines: { color: 'rgba(30, 41, 59, 0.45)' },
        horzLines: { color: 'rgba(30, 41, 59, 0.45)' },
      },
      rightPriceScale: {
        borderColor: 'rgba(51, 65, 85, 0.6)',
      },
      timeScale: {
        borderColor: 'rgba(51, 65, 85, 0.6)',
      },
    });

    chartRef.current = chart;

    const equitySeries = chart.addSeries(LineSeries, {
      color: '#10b981',
      lineWidth: 2,
      title: `${activeResult.strategy_id} Equity (₹)`,
    });

    const eqData = activeResult.equity_curve.map((pt) => ({
      time: pt.date,
      value: pt.equity,
    }));
    equitySeries.setData(eqData as any);

    chart.timeScale().fitContent();

    const handleResize = () => {
      if (chartContainerRef.current && chartRef.current) {
        chartRef.current.applyOptions({ width: chartContainerRef.current.clientWidth });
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
  }, [activeResult]);

  // Export trade ledger to CSV
  const handleExportCsv = () => {
    if (!activeResult || !activeResult.trades || activeResult.trades.length === 0) return;

    const headers = [
      'Trade ID',
      'Symbol',
      'Strategy',
      'Entry Date',
      'Entry Price',
      'Quantity (Shares)',
      'Exit Date',
      'Exit Price',
      'Holding Days',
      'Brokerage',
      'STT',
      'DP Charges',
      'Total Costs',
      'Gross P&L',
      'Net P&L (INR)',
      'Return %',
      'Realized R',
      'Exit Reason',
    ];

    const rows = activeResult.trades.map((t) => [
      t.trade_id,
      t.symbol,
      t.strategy_id,
      t.entry_date,
      t.entry_price,
      t.quantity,
      t.exit_date,
      t.exit_price,
      t.holding_days,
      t.costs?.brokerage ?? 0,
      t.costs?.stt ?? 0,
      t.costs?.dp_charges ?? 0,
      t.costs?.total ?? 0,
      t.gross_pnl,
      t.net_pnl,
      t.return_pct,
      t.realized_r,
      `"${t.exit_reason}"`,
    ]);

    const csvContent = [headers.join(','), ...rows.map((r) => r.join(','))].join('\n');
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.setAttribute('download', `swing_backtest_${activeResult.run_id}_${activeResult.symbol || 'portfolio'}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  const filteredTrades = (activeResult?.trades || []).filter((t) => {
    if (tradeFilter === 'WINS' && t.net_pnl <= 0) return false;
    if (tradeFilter === 'LOSSES' && t.net_pnl > 0) return false;
    if (ledgerSearch.trim()) {
      const q = ledgerSearch.toLowerCase();
      return (
        t.symbol.toLowerCase().includes(q) ||
        t.exit_reason.toLowerCase().includes(q) ||
        t.entry_date.includes(q)
      );
    }
    return true;
  });

  return (
    <div className="swing-backtest-cockpit">
      {/* 1. Header Navigation & Execution Summary Strip */}
      <div className="backtest-top-bar">
        <div className="backtest-top-summary">
          <span className="summary-chip">
            Strategy:{' '}
            <strong
              className="chip-strong"
              style={{
                color: 'var(--text)',
                maxWidth: '180px',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                display: 'inline-block',
                verticalAlign: 'bottom',
              }}
              title={
                selectedStrategyIds.length > 1
                  ? `Parallel: ${allStrategies.filter((s) => selectedStrategyIds.includes(s.strategy_id)).map((s) => s.name).join(', ')}`
                  : allStrategies.find((s) => s.strategy_id === selectedStrategyIds[0])?.name
              }
            >
              {selectedStrategyIds.length > 1
                ? `⚡ Parallel (${selectedStrategyIds.length})`
                : (allStrategies.find((s) => s.strategy_id === selectedStrategyIds[0])?.name?.replace(/ Strategy.*/, '') ?? 'None selected')}
            </strong>
          </span>

          <span className="summary-chip target-chip">
            Target: <strong>+{targetProfitPct}%</strong> / SL: <strong>-{stopLossPct}%</strong> (p<sub>BE</sub>={breakevenWinRate}%)
          </span>

          <span className="summary-chip">
            Stock:{' '}
            <strong>
              {researchMode === 'SINGLE_STOCK'
                ? selectedStockSymbol
                : researchMode === 'MULTI_STOCK'
                ? `${selectedStockSymbols.length} Basket`
                : selectedUniverse}
            </strong>
          </span>

          <span className="summary-chip">
            Window: <strong>{startDate} → {endDate}</strong>
          </span>

          <span className="summary-chip">
            Capital: <strong>₹{fmtNum(baseCapital)}</strong>
          </span>

          <span className="summary-chip">
            Costs: <strong>{brokerProfile} Delivery</strong>
          </span>
        </div>

        {/* Primary High-Contrast Execution Action Button */}
        <div style={{ flexShrink: 0 }}>
          <button
            type="button"
            className="btn-run-backtest"
            onClick={handleRunBacktest}
            disabled={running || selectedStrategyIds.length === 0}
          >
            {running ? (
              <>
                <RefreshCw className="spin" size={12} />
                <span>Simulating Multi-Day Swing…</span>
              </>
            ) : (
              <>
                <Play size={11} fill="currentColor" strokeWidth={0} />
                <span>
                  {selectedStrategyIds.length > 1
                    ? `Run Parallel (${selectedStrategyIds.length})`
                    : `Run Backtest (${researchMode === 'SINGLE_STOCK' ? selectedStockSymbol : `${selectedStockSymbols.length} Stocks`})`}
                </span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* 2. Primary Configuration Panel */}
      <div className="backtest-controls-card">
        {/* Mode Selector Tabs */}
        <div className="mode-tabs-row" style={{ display: 'flex', gap: '8px', marginBottom: '14px' }}>
          <button
            type="button"
            className={`pill-btn ${researchMode === 'SINGLE_STOCK' ? 'active' : ''}`}
            onClick={() => setResearchMode('SINGLE_STOCK')}
          >
            Single Stock Backtest
          </button>
          <button
            type="button"
            className={`pill-btn ${researchMode === 'MULTI_STOCK' ? 'active' : ''}`}
            onClick={() => setResearchMode('MULTI_STOCK')}
          >
            Multiple Stocks (Custom Basket)
          </button>
          <button
            type="button"
            className={`pill-btn ${researchMode === 'BATCH_UNIVERSE' ? 'active' : ''}`}
            onClick={() => setResearchMode('BATCH_UNIVERSE')}
          >
            Benchmark Universe
          </button>
        </div>

        <div className="controls-grid">
          {/* 1. Stock / Universe Selector */}
          {researchMode === 'SINGLE_STOCK' ? (
            <div className="ctrl-item">
              <label>NSE Equity Stock</label>
              <select
                value={selectedStockSymbol}
                onChange={(e) => setSelectedStockSymbol(e.target.value)}
                className="swing-select font-mono font-bold"
                style={{ color: '#38bdf8' }}
              >
                {DEFAULT_POPULAR_STOCKS.map((s) => (
                  <option key={s.symbol} value={s.symbol}>
                    {s.symbol} — {s.name} (~₹{s.price})
                  </option>
                ))}
              </select>
            </div>
          ) : researchMode === 'MULTI_STOCK' ? (
            <div className="ctrl-item" style={{ gridColumn: 'span 2' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <label>Select Stock Basket ({selectedStockSymbols.length} selected)</label>
                <div style={{ display: 'flex', gap: '6px' }}>
                  <button
                    type="button"
                    className="drawer-action-btn"
                    onClick={() => setSelectedStockSymbols(['RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'ICICIBANK'])}
                  >
                    Top 5
                  </button>
                  <button
                    type="button"
                    className="drawer-action-btn"
                    onClick={() => setSelectedStockSymbols(DEFAULT_POPULAR_STOCKS.map((s) => s.symbol))}
                  >
                    Top 10
                  </button>
                  <button
                    type="button"
                    className="drawer-action-btn"
                    onClick={() => setSelectedStockSymbols(['RELIANCE'])}
                  >
                    Reset
                  </button>
                </div>
              </div>
              <div className="stock-pills-row">
                {DEFAULT_POPULAR_STOCKS.map((s) => {
                  const isActive = selectedStockSymbols.includes(s.symbol);
                  return (
                    <button
                      key={s.symbol}
                      type="button"
                      className={`stock-pill-btn ${isActive ? 'active' : ''}`}
                      onClick={() => toggleStockInBasket(s.symbol)}
                    >
                      {isActive && <Check size={11} style={{ marginRight: '4px', verticalAlign: 'middle' }} />}
                      {s.symbol}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="ctrl-item">
              <label>Benchmark Universe</label>
              <select
                value={selectedUniverse}
                onChange={(e) => setSelectedUniverse(e.target.value)}
                className="swing-select"
              >
                {(universes || []).map((u) => (
                  <option key={u.key} value={u.key}>
                    {u.name} ({u.count} stocks)
                  </option>
                ))}
              </select>
            </div>
          )}

          {/* 2. Strategy Engine Multi-Select Trigger (Opens Drawer) */}
          <div className="ctrl-item">
            <label>Selected Strategy Engine</label>
            <div
              className="strategy-multiselect-trigger"
              style={{ height: '34px', padding: '6px 10px', fontSize: '12px' }}
              onClick={() => setIsStrategyDrawerOpen(true)}
              role="button"
              tabIndex={0}
            >
              <div className="strategy-multiselect-label">
                {selectedStrategyIds.length === 0 ? (
                  <span style={{ color: 'var(--muted)' }}>Select Strategies…</span>
                ) : selectedStrategyIds.length === 1 ? (
                  <span className="single-strat-label" title={allStrategies.find((s) => s.strategy_id === selectedStrategyIds[0])?.name}>
                    {allStrategies.find((s) => s.strategy_id === selectedStrategyIds[0])?.name}
                  </span>
                ) : (
                  <span className="multi-strat-label" style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <span className="drawer-count-badge" style={{ padding: '2px 6px', fontSize: '10px' }}>
                      ⚡ {selectedStrategyIds.length} Parallel
                    </span>
                    <span style={{ fontSize: '11px', color: '#cbd5e1' }}>
                      {allStrategies.filter((s) => selectedStrategyIds.includes(s.strategy_id)).map((s) => s.name.replace(/ Strategy.*/, '')).slice(0, 2).join(', ')}
                      {selectedStrategyIds.length > 2 ? ` +${selectedStrategyIds.length - 2} more` : ''}
                    </span>
                  </span>
                )}
              </div>
              <ChevronDown size={14} className="dropdown-chevron" />
            </div>
          </div>

          {/* 3. Expected Target Profit (%) Input with Preset Chips */}
          <div className="ctrl-item">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label>Expected Target Profit (%)</label>
              <span className="text-emerald-400 font-mono font-bold" style={{ fontSize: '11px' }}>
                +{targetProfitPct}%
              </span>
            </div>
            <input
              type="number"
              min={1}
              max={100}
              step={0.5}
              value={targetProfitPct}
              onChange={(e) => setTargetProfitPct(Math.max(0.5, Number(e.target.value)))}
              className="swing-input font-bold"
            />
            <div className="preset-chips">
              {[5, 8, 10, 15, 20, 25].map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => setTargetProfitPct(p)}
                  className={targetProfitPct === p ? 'active' : ''}
                >
                  +{p}%
                </button>
              ))}
            </div>
          </div>

          {/* 4. Stop Loss (%) Input with Preset Chips */}
          <div className="ctrl-item">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label>Stop Loss (%)</label>
              <span className="text-red-400 font-mono font-bold" style={{ fontSize: '11px' }}>
                -{stopLossPct}%
              </span>
            </div>
            <input
              type="number"
              min={0.5}
              max={30}
              step={0.5}
              value={stopLossPct}
              onChange={(e) => setStopLossPct(Math.max(0.5, Number(e.target.value)))}
              className="swing-input font-bold"
            />
            <div className="preset-chips">
              {[3, 4, 5, 7, 8, 10].map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setStopLossPct(s)}
                  className={stopLossPct === s ? 'active' : ''}
                >
                  -{s}%
                </button>
              ))}
            </div>
          </div>

          {/* 5. Base Capital with In-Theme Dark Preset Chips */}
          <div className="ctrl-item">
            <label>Base Capital (₹)</label>
            <input
              type="number"
              value={baseCapital}
              onChange={(e) => setBaseCapital(Math.max(10000, Number(e.target.value)))}
              className="swing-input font-bold"
              step={25000}
            />
            <div className="preset-chips">
              <button type="button" onClick={() => setBaseCapital(100000)} className={baseCapital === 100000 ? 'active' : ''}>₹1L</button>
              <button type="button" onClick={() => setBaseCapital(250000)} className={baseCapital === 250000 ? 'active' : ''}>₹2.5L</button>
              <button type="button" onClick={() => setBaseCapital(500000)} className={baseCapital === 500000 ? 'active' : ''}>₹5L</button>
              <button type="button" onClick={() => setBaseCapital(1000000)} className={baseCapital === 1000000 ? 'active' : ''}>₹10L</button>
            </div>
          </div>

          {/* 6. Timeframe & Dates */}
          <div className="ctrl-item">
            <label>Timeframe</label>
            <select
              value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)}
              className="swing-select"
            >
              <option value="1d">1D (Daily Candles - Primary Swing)</option>
              <option value="1w">1W (Weekly Candles - Multi-Week Swing)</option>
            </select>
          </div>

          <div className="ctrl-item">
            <label>Start Date</label>
            <input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="swing-input"
            />
          </div>

          <div className="ctrl-item">
            <label>End Date</label>
            <input
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="swing-input"
            />
          </div>

          {/* 7. Position Sizing Model */}
          <div className="ctrl-item">
            <label>Position Sizing Model</label>
            <select
              value={sizingMode}
              onChange={(e) => setSizingMode(e.target.value as any)}
              className="swing-select"
            >
              <option value="fixed_capital">Fixed Capital per Trade (₹{fmtNum(baseCapital)})</option>
              <option value="compounded_equity">Compounded Equity (Reinvest All)</option>
              <option value="risk_pct">Risk Percentage ({riskPct}% Risk / Trade)</option>
            </select>
            {sizingMode === 'risk_pct' && (
              <div style={{ marginTop: '4px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                <input
                  type="number"
                  min={0.1}
                  max={10}
                  step={0.1}
                  value={riskPct}
                  onChange={(e) => setRiskPct(Number(e.target.value))}
                  className="swing-input"
                  style={{ width: '80px', padding: '2px 6px', fontSize: '11px' }}
                />
                <span style={{ fontSize: '11px', color: '#64748b' }}>% Account Risk</span>
              </div>
            )}
          </div>

          {/* 8. Slippage Buffer */}
          <div className="ctrl-item">
            <label>Slippage Buffer</label>
            <select
              value={slippagePct}
              onChange={(e) => setSlippagePct(Number(e.target.value))}
              className="swing-select"
            >
              <option value={0.0005}>0.05% (Standard Liquid Stocks)</option>
              <option value={0.001}>0.10% (Mid/Small Cap Equities)</option>
              <option value={0}>0.00% (Zero Slippage)</option>
            </select>
          </div>

          {/* 9. Max Holding Duration */}
          <div className="ctrl-item">
            <label>Max Holding Duration (Bars)</label>
            <select
              value={maxHoldingBars}
              onChange={(e) => setMaxHoldingBars(Number(e.target.value))}
              className="swing-select"
            >
              <option value={20}>20 Daily Bars (~1 Month)</option>
              <option value={40}>40 Daily Bars (~2 Months)</option>
              <option value={60}>60 Daily Bars (~3 Months - Default)</option>
              <option value={90}>90 Daily Bars (~4.5 Months)</option>
            </select>
          </div>

          {/* 10. Statutory Delivery Costs Schedule */}
          <div className="ctrl-item">
            <label>Statutory Broker Schedule</label>
            <select
              value={brokerProfile}
              onChange={(e) => setBrokerProfile(e.target.value as any)}
              className="swing-select"
            >
              <option value="UPSTOX">Upstox (Flat ₹20 Delivery, ₹23.60 DP, 0.00307% NSE Circular)</option>
              <option value="ZERODHA">Zerodha (₹0 Delivery, ₹15.34 DP, 0.00307% NSE Circular)</option>
            </select>
          </div>
        </div>

        {/* Live Implied Break-Even Win Rate & Payoff Ratio Banner */}
        <div className="profit-sl-live-banner">
          <div className="live-metrics-group">
            <div className="live-metric-item">
              <Target size={15} className="text-emerald-400" />
              <span className="lbl">Target Profit:</span>
              <span className="val text-emerald-400">+{targetProfitPct}%</span>
            </div>
            <div className="live-metric-item">
              <Shield size={15} className="text-red-400" />
              <span className="lbl">Stop Loss:</span>
              <span className="val text-red-400">-{stopLossPct}%</span>
            </div>
            <div className="live-metric-item">
              <span className="lbl">Payoff Ratio (R:R):</span>
              <span className="val text-cyan-400">{targetRr}R</span>
            </div>
            <div className="live-metric-item">
              <span className="lbl">Implied Break-Even Win Rate:</span>
              <span className="val text-amber-300 font-bold">{breakevenWinRate}%</span>
              <span style={{ fontSize: '10.5px', color: '#64748b' }}>
                (p<sub>BE</sub> = SL / (T + SL))
              </span>
            </div>
          </div>
        </div>

        {/* Dynamic Whole-Share Sizing Rule & Preview */}
        <div className="dynamic-sizing-info-banner" style={{ marginTop: '12px' }}>
          <div className="info-title flex items-center gap-2">
            <Coins size={14} className="text-amber-400" />
            <span>Dynamic Whole-Share Sizing Rule:</span>
            <code className="text-cyan-400 font-mono">quantity = floor(base_capital / simulated_entry_price)</code>
          </div>
          <div className="sizing-preview-grid">
            {sizingPreview.map((ex) => (
              <div key={ex.price} className="preview-chip">
                <span className="lbl">{ex.label}:</span>
                <span className="val text-cyan-400 font-bold">{ex.shares} shares</span>
                <span className="sub">(₹{fmtNum(ex.outlay)})</span>
              </div>
            ))}
          </div>
        </div>

        {error && (
          <div className="swing-backtest-error">
            <AlertTriangle size={16} />
            <span>{error}</span>
          </div>
        )}
      </div>

      {/* 3. Strategy Engine Selection Drawer / Modal */}
      {isStrategyDrawerOpen && (
        <>
          <div
            className="strategy-drawer-backdrop"
            onClick={() => setIsStrategyDrawerOpen(false)}
          />
          <aside
            className="strategy-drawer-panel"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="strategy-drawer-header">
              <div className="drawer-header-top">
                <div className="drawer-title-group">
                  <div className="drawer-title-row">
                    <h3 className="drawer-title">Strategy Engine Selection</h3>
                    <span className="drawer-count-badge">
                      ⚡ {selectedStrategyIds.length} of {allStrategies.length} Active
                    </span>
                  </div>
                  <p className="drawer-subtitle">
                    Select one or multiple strategies to test concurrently across cash equities.
                  </p>
                </div>
                <button
                  type="button"
                  className="drawer-close-btn"
                  onClick={() => setIsStrategyDrawerOpen(false)}
                  title="Close (Esc)"
                >
                  <X size={16} />
                </button>
              </div>

              {/* Search Bar */}
              <div className="drawer-search-row">
                <div className="drawer-search-input-wrapper">
                  <Search size={14} className="drawer-search-icon" />
                  <input
                    type="text"
                    className="drawer-search-input"
                    placeholder="Search strategies (e.g. Minervini, VCP, EMA)..."
                    value={strategySearchQuery}
                    onChange={(e) => setStrategySearchQuery(e.target.value)}
                    autoFocus
                  />
                  {strategySearchQuery && (
                    <button
                      type="button"
                      className="drawer-clear-search-btn"
                      onClick={() => setStrategySearchQuery('')}
                    >
                      <X size={12} />
                    </button>
                  )}
                </div>
              </div>

              {/* Quick Actions & Category Chips */}
              <div className="drawer-toolbar">
                <div className="drawer-quick-actions">
                  <button
                    type="button"
                    className="drawer-action-btn"
                    onClick={() => setSelectedStrategyIds(entryStrategies.map((s) => s.strategy_id))}
                  >
                    Select All Entry ({entryStrategies.length})
                  </button>
                  <span className="drawer-action-dot">•</span>
                  <button
                    type="button"
                    className="drawer-action-btn"
                    onClick={() => setSelectedStrategyIds([])}
                  >
                    Clear
                  </button>
                  <span className="drawer-action-dot">•</span>
                  <button
                    type="button"
                    className="drawer-action-btn"
                    onClick={handleResetCoreStrategies}
                  >
                    Reset Core (5)
                  </button>
                </div>

                <div className="drawer-category-chips">
                  {[
                    { id: 'ALL', label: 'All' },
                    { id: 'BREAKOUT', label: 'Breakout' },
                    { id: 'PULLBACK', label: 'Pullback' },
                    { id: 'TREND', label: 'Trend' },
                    { id: 'MEAN_REVERSION', label: 'Mean Reversion' },
                    { id: 'MOMENTUM', label: 'Momentum' },
                  ].map((cat) => (
                    <button
                      key={cat.id}
                      type="button"
                      className={`drawer-cat-chip ${strategyCategoryFilter === cat.id ? 'active' : ''}`}
                      onClick={() => setStrategyCategoryFilter(cat.id)}
                    >
                      {cat.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {/* Scrollable Strategy Card List */}
            <div className="strategy-drawer-list">
              {filteredStrategiesForDrawer.map((s) => {
                const isChecked = selectedStrategyIds.includes(s.strategy_id);
                return (
                  <div
                    key={s.strategy_id}
                    className={`strategy-drawer-card ${isChecked ? 'selected' : ''}`}
                    onClick={() => {
                      setSelectedStrategyIds((curr) =>
                        isChecked ? curr.filter((id) => id !== s.strategy_id) : [...curr, s.strategy_id]
                      );
                    }}
                  >
                    <div className="drawer-card-checkbox-wrapper">
                      <input
                        type="checkbox"
                        className="drawer-card-checkbox"
                        checked={isChecked}
                        onChange={() => {}}
                        onClick={(e) => e.stopPropagation()}
                      />
                    </div>
                    <div className="drawer-card-body">
                      <div className="drawer-card-header">
                        <span className="drawer-card-title">{s.name}</span>
                        <span className="drawer-card-version">v1.0</span>
                      </div>
                      <div className="drawer-card-badges">
                        <span className="drawer-badge-type">{s.category}</span>
                        {s.default_target_rr && (
                          <span className="drawer-badge-family">{s.default_target_rr}R Target</span>
                        )}
                        {s.max_holding_bars && (
                          <span className="drawer-badge-family">Max {s.max_holding_bars}d</span>
                        )}
                      </div>
                      {s.description && (
                        <p className="drawer-card-description">{s.description}</p>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Drawer Footer */}
            <div className="strategy-drawer-footer">
              <span style={{ fontSize: '12px', color: '#94a3b8' }}>
                {selectedStrategyIds.length} strategies active for parallel testing
              </span>
              <button
                type="button"
                className="btn-run-backtest"
                onClick={() => setIsStrategyDrawerOpen(false)}
              >
                Apply Selection
              </button>
            </div>
          </aside>
        </>
      )}

      {/* 4. Multi-Strategy / Multi-Stock Matrix Overview */}
      {result && result.matrix && result.matrix.length > 1 && (
        <div className="section-card batch-matrix-card">
          <div className="section-header">
            <div className="title flex items-center gap-2">
              <Layers size={16} className="text-cyan-400" />
              <span>Comparative Strategy Performance Matrix ({result.matrix.length} Tested Runs)</span>
            </div>
            <div className="text-xs text-slate-400">
              Click "Inspect Run" on any strategy to view its detailed Equity Curve and Trade Ledger.
            </div>
          </div>

          {/* Aggregate KPI Strip */}
          <div className="aggregate-kpi-bar">
            <div className="agg-kpi-item">
              <span className="agg-kpi-label">Tested Runs</span>
              <span className="agg-kpi-val text-cyan-400">⚡ {result.aggregate?.total_runs || result.matrix.length} Strategies</span>
            </div>
            <div className="agg-kpi-item">
              <span className="agg-kpi-label">Total Trades</span>
              <span className="agg-kpi-val">{result.aggregate?.total_trades || 0}</span>
            </div>
            <div className="agg-kpi-item">
              <span className="agg-kpi-label">Overall Win Rate</span>
              <span className="agg-kpi-val text-emerald-400">{result.aggregate?.overall_win_rate || 0}%</span>
            </div>
            <div className="agg-kpi-item">
              <span className="agg-kpi-label">Aggregate Net P&L</span>
              <span className={`agg-kpi-val ${(result.aggregate?.total_net_pnl || 0) >= 0 ? 'bull' : 'bear'}`}>
                {(result.aggregate?.total_net_pnl || 0) >= 0 ? '+' : ''}₹{fmtCurr(result.aggregate?.total_net_pnl)}
              </span>
            </div>
            <div className="agg-kpi-item">
              <span className="agg-kpi-label">Total Taxes & Brokerage</span>
              <span className="agg-kpi-val text-slate-400">₹{fmtCurr(result.aggregate?.total_costs)}</span>
            </div>
          </div>

          <div className="table-responsive">
            <table className="swing-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Strategy Engine</th>
                  <th>Category</th>
                  <th>Symbol / Basket</th>
                  <th>Trades</th>
                  <th>Win Rate (W/L)</th>
                  <th>Gross P&L</th>
                  <th>Taxes & Fees</th>
                  <th>Net P&L (₹)</th>
                  <th>Return %</th>
                  <th>Profit Factor</th>
                  <th>Max DD %</th>
                  <th>Expectancy</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {result.matrix.map((row, idx) => {
                  const isInspecting = activeRunIndex === idx;
                  return (
                    <tr key={row.strategy_id} style={{ background: isInspecting ? 'rgba(56, 189, 248, 0.08)' : undefined }}>
                      <td>#{idx + 1}</td>
                      <td className="symbol-cell font-mono font-bold text-cyan-400">{row.strategy_name}</td>
                      <td>
                        <span className="drawer-badge-type">{row.category}</span>
                      </td>
                      <td className="font-mono text-slate-300">{row.symbol}</td>
                      <td>{row.total_trades}</td>
                      <td>
                        {fmtPct(row.win_rate, 1)}% ({row.winning_trades ?? 0}W / {row.losing_trades ?? 0}L)
                      </td>
                      <td className="text-slate-300">₹{fmtNum(row.gross_pnl)}</td>
                      <td className="text-slate-400">₹{fmtNum(row.total_costs)}</td>
                      <td className={(row.net_pnl ?? 0) >= 0 ? 'bull font-bold' : 'bear font-bold'}>
                        {(row.net_pnl ?? 0) >= 0 ? '+' : ''}₹{fmtCurr(row.net_pnl)}
                      </td>
                      <td className={(row.return_pct ?? 0) >= 0 ? 'bull' : 'bear'}>
                        {(row.return_pct ?? 0) >= 0 ? '+' : ''}{fmtPct(row.return_pct)}%
                      </td>
                      <td>{fmtPct(row.profit_factor)}</td>
                      <td className="bear">{fmtPct(row.max_drawdown_pct)}%</td>
                      <td>+₹{fmtNum(row.expectancy_inr)} ({fmtPct(row.expectancy_r)}R)</td>
                      <td>
                        <button
                          type="button"
                          className={`matrix-inspect-btn ${isInspecting ? 'active' : ''}`}
                          onClick={() => {
                            setActiveRunIndex(idx);
                            if (onInspectRunInResults) {
                              const selectedRun = (result.runs && result.runs[idx]) || result;
                              onInspectRunInResults(selectedRun);
                            }
                          }}
                        >
                          <Eye size={12} style={{ marginRight: '4px', verticalAlign: 'middle' }} />
                          {isInspecting ? 'Inspecting' : 'Inspect Run'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 5. Detailed Simulation Results (For Active Run) */}
      {activeResult && (
        <div className="backtest-results-wrapper">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px', flexWrap: 'wrap', gap: '8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <span style={{ fontSize: '12px', fontWeight: 700, color: '#38bdf8', letterSpacing: '0.04em' }}>
                DETAILED RUN RESULTS: {activeResult.strategy_id} ({activeResult.symbol || 'PORTFOLIO'})
              </span>
            </div>
            {onInspectRunInResults && (
              <button
                type="button"
                className="btn-inspect-results"
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '6px',
                  padding: '5px 12px',
                  fontSize: '11px',
                  fontWeight: 600,
                  background: 'rgba(56, 189, 248, 0.15)',
                  color: '#38bdf8',
                  border: '1px solid rgba(56, 189, 248, 0.4)',
                  borderRadius: '6px',
                  cursor: 'pointer',
                  transition: 'all 0.16s ease',
                }}
                onClick={() => onInspectRunInResults(activeResult)}
              >
                <TrendingUp size={13} />
                <span>Open in Results &amp; Analytics Tab &rarr;</span>
              </button>
            )}
          </div>
          {/* Top KPI Summary Cards */}
          <div className="bt-kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Net Profit / Loss ({activeResult.strategy_id})</div>
              <div className={`kpi-value ${(activeResult.net_pnl ?? 0) >= 0 ? 'bull' : 'bear'}`}>
                {(activeResult.net_pnl ?? 0) >= 0 ? '+' : ''}₹{fmtCurr(activeResult.net_pnl)}
              </div>
              <div className={`kpi-sub ${(activeResult.return_pct ?? 0) >= 0 ? 'bull' : 'bear'}`}>
                {(activeResult.return_pct ?? 0) >= 0 ? '+' : ''}
                {fmtPct(activeResult.return_pct)}% Net Return
              </div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Win Rate & Expectancy</div>
              <div className="kpi-value">
                {fmtPct(activeResult.win_rate, 1)}%
                <span className="text-xs text-slate-400 font-normal ml-1">
                  ({activeResult.winning_trades ?? 0}W / {activeResult.losing_trades ?? 0}L)
                </span>
              </div>
              <div className="kpi-sub text-slate-300">
                {(activeResult.win_rate ?? 0) >= (activeResult.breakeven_win_rate || breakevenWinRate) ? (
                  <span className="bull">
                    +{((activeResult.win_rate ?? 0) - (activeResult.breakeven_win_rate || breakevenWinRate)).toFixed(1)}% edge over {activeResult.breakeven_win_rate || breakevenWinRate}% Breakeven
                  </span>
                ) : (
                  <span className="bear">
                    {((activeResult.win_rate ?? 0) - (activeResult.breakeven_win_rate || breakevenWinRate)).toFixed(1)}% below {activeResult.breakeven_win_rate || breakevenWinRate}% Breakeven
                  </span>
                )}
              </div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Profit Factor & Sharpe</div>
              <div className="kpi-value">{fmtPct(activeResult.profit_factor)}</div>
              <div className="kpi-sub text-slate-300">
                Sharpe Ratio: {fmtPct(activeResult.sharpe_ratio)}
              </div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Max Drawdown</div>
              <div className="kpi-value text-red-400">
                {fmtPct(activeResult.max_drawdown_pct)}%
              </div>
              <div className="kpi-sub bear">
                -₹{fmtNum(activeResult.max_drawdown_inr)}
              </div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Avg Win / Loss & Duration</div>
              <div className="kpi-value">
                <span className="bull">+₹{fmtNum(activeResult.avg_win)}</span>
                <span className="text-slate-500 mx-1">/</span>
                <span className="bear">-₹{fmtNum(activeResult.avg_loss)}</span>
              </div>
              <div className="kpi-sub text-slate-300">
                Avg Holding: {fmtPct(activeResult.avg_holding_days, 1)} sessions
              </div>
            </div>
          </div>

          {/* Statutory Indian Delivery Transaction Costs Breakdown Card */}
          <div className="section-card costs-card">
            <div className="section-header">
              <div className="title flex items-center gap-2">
                <Receipt size={16} className="text-cyan-400" />
                <span>Statutory Indian Delivery Costs Deducted (Total: ₹{fmtCurr(activeResult.total_costs)})</span>
              </div>
              <div className="text-xs text-slate-400">
                Broker Schedule: {brokerProfile} • NSE 0.00307% Circular
              </div>
            </div>
            <div className="costs-grid">
              <div className="cost-item">
                <span className="lbl">Brokerage:</span> ₹{fmtCurr(activeResult.costs_breakdown?.brokerage)}
              </div>
              <div className="cost-item">
                <span className="lbl">STT (0.1% Buy + 0.1% Sell):</span> ₹{fmtCurr(activeResult.costs_breakdown?.stt)}
              </div>
              <div className="cost-item">
                <span className="lbl">DP Charges ({brokerProfile === 'UPSTOX' ? '₹23.60' : '₹15.34'} / sell):</span> ₹{fmtCurr(activeResult.costs_breakdown?.dp_charges)}
              </div>
              <div className="cost-item">
                <span className="lbl">Stamp Duty (0.015% Buy):</span> ₹{fmtCurr(activeResult.costs_breakdown?.stamp_duty)}
              </div>
              <div className="cost-item">
                <span className="lbl">Exchange Turnover & SEBI:</span> ₹{fmtCurr(activeResult.costs_breakdown?.exchange_fees)}
              </div>
              <div className="cost-item">
                <span className="lbl">GST (18% on fees):</span> ₹{fmtCurr(activeResult.costs_breakdown?.gst)}
              </div>
              <div className="cost-item">
                <span className="lbl">Slippage Impact (0.05%):</span> ₹{fmtCurr(activeResult.costs_breakdown?.slippage)}
              </div>
            </div>
          </div>

          {/* Interactive Equity Curve Canvas */}
          <div className="section-card equity-curve-card">
            <div className="section-header">
              <div className="title flex items-center gap-2">
                <TrendingUp size={16} className="text-emerald-400" />
                <span>Portfolio Equity Curve ({activeResult.strategy_id} — Mark-to-Market Delivery Simulation)</span>
              </div>
              <div className="text-xs text-slate-400">
                Starting: ₹{fmtNum(activeResult.initial_capital)} → Ending: ₹{fmtNum(activeResult.ending_capital)}
              </div>
            </div>
            <div className="chart-canvas-wrapper" ref={chartContainerRef} />
          </div>

          {/* Complete Trade-by-Trade Execution Ledger */}
          <div className="section-card trades-ledger-card">
            <div className="section-header">
              <div className="title flex items-center gap-2">
                <FileSpreadsheet size={16} className="text-emerald-400" />
                <span>Trade-by-Trade Execution Ledger ({activeResult.total_trades} total trades)</span>
              </div>
              <div className="ledger-actions flex items-center gap-3">
                <div className="ledger-search-box">
                  <Search size={13} className="text-slate-400" />
                  <input
                    type="text"
                    placeholder="Search trades..."
                    value={ledgerSearch}
                    onChange={(e) => setLedgerSearch(e.target.value)}
                    className="ledger-search-input"
                  />
                </div>
                <div className="ledger-filter-pills">
                  <button
                    type="button"
                    className={`pill-btn ${tradeFilter === 'ALL' ? 'active' : ''}`}
                    onClick={() => setTradeFilter('ALL')}
                  >
                    All ({activeResult.total_trades})
                  </button>
                  <button
                    type="button"
                    className={`pill-btn ${tradeFilter === 'WINS' ? 'active' : ''}`}
                    onClick={() => setTradeFilter('WINS')}
                  >
                    Wins ({activeResult.winning_trades})
                  </button>
                  <button
                    type="button"
                    className={`pill-btn ${tradeFilter === 'LOSSES' ? 'active' : ''}`}
                    onClick={() => setTradeFilter('LOSSES')}
                  >
                    Losses ({activeResult.losing_trades})
                  </button>
                </div>
                <button
                  type="button"
                  className="btn-export-csv flex items-center gap-1.5"
                  onClick={handleExportCsv}
                  title="Export to CSV"
                >
                  <Download size={13} />
                  <span>Export CSV</span>
                </button>
              </div>
            </div>

            <div className="table-responsive">
              <table className="swing-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Symbol</th>
                    <th>Strategy</th>
                    <th>Entry Date</th>
                    <th>Entry Price</th>
                    <th>Shares</th>
                    <th>Exit Date</th>
                    <th>Exit Price</th>
                    <th>Days</th>
                    <th>Costs</th>
                    <th>Net P&L</th>
                    <th>Return %</th>
                    <th>Realized R</th>
                    <th>Exit Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredTrades.map((t, idx) => (
                    <tr key={t.trade_id || idx}>
                      <td>#{idx + 1}</td>
                      <td className="symbol-cell font-mono font-bold text-cyan-400">
                        {onSelectStock ? (
                          <button
                            type="button"
                            className="symbol-link-btn"
                            onClick={() =>
                              onSelectStock({
                                symbol: t.symbol,
                                instrumentKey: t.instrument_key,
                              })
                            }
                          >
                            {t.symbol}
                          </button>
                        ) : (
                          t.symbol
                        )}
                      </td>
                      <td className="font-mono text-xs text-slate-400">{t.strategy_id}</td>
                      <td>{t.entry_date}</td>
                      <td>₹{fmtCurr(t.entry_price)}</td>
                      <td className="font-bold text-slate-100">{t.quantity}</td>
                      <td>{t.exit_date}</td>
                      <td>₹{fmtCurr(t.exit_price)}</td>
                      <td>{t.holding_days}d</td>
                      <td className="text-slate-400">₹{fmtCurr(t.costs?.total, 1)}</td>
                      <td className={(t.net_pnl ?? 0) >= 0 ? 'bull font-bold' : 'bear font-bold'}>
                        {(t.net_pnl ?? 0) >= 0 ? '+' : ''}₹{fmtCurr(t.net_pnl)}
                      </td>
                      <td className={(t.return_pct ?? 0) >= 0 ? 'bull' : 'bear'}>
                        {(t.return_pct ?? 0) >= 0 ? '+' : ''}
                        {fmtPct(t.return_pct)}%
                      </td>
                      <td className={(t.realized_r ?? 0) >= 0 ? 'bull' : 'bear'}>
                        {(t.realized_r ?? 0) >= 0 ? '+' : ''}
                        {fmtPct(t.realized_r)}R
                      </td>
                      <td>
                        <span className={`reason-tag ${t.exit_reason.toLowerCase().includes('stop') ? 'stop-tag' : t.exit_reason.toLowerCase().includes('target') ? 'target-tag' : ''}`}>
                          {t.exit_reason}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
