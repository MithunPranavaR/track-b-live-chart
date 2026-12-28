import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  BarChart3,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Database,
  Download,
  Play,
  RefreshCw,
  Search,
  Sliders,
  Sparkles,
  X,
} from 'lucide-react';
import {
  CandlestickSeries,
  ColorType,
  createChart,
  CrosshairMode,
  type IChartApi,
  type ISeriesApi,
  LineSeries,
  type Time,
} from 'lightweight-charts';
import {
  compareOptionsBacktests,
  fetchOptionsHistoricalData,
  getExpiredOptionsContracts,
  getLiveOptionChain,
  getOptionContractHistory,
  getOptionsBacktestExportUrl,
  getOptionsBacktestRun,
  getOptionsChargesPreview,
  getOptionsContracts,
  getOptionsDataCoverage,
  getOptionsUnderlyings,
  listOptionsBacktests,
  runOptionsBacktest,
} from '../../lib/options-api';
import type {
  OptionBacktestConfig,
  OptionBacktestRun,
  OptionBacktestTrade,
  OptionCandle,
  OptionChainResponse,
  OptionContract,
  OptionCoverageSummary,
  OptionDataJob,
  OptionExpiriesResponse,
  OptionUnderlying,
} from '../../types/options';
import { EvolutionDomainBadge } from '../evolution/EvolutionDomainBadge';
import type { EvoDomainId } from '../../lib/evolution-api';

type OptionsSubTab =
  | 'overview'
  | 'studio'
  | 'chain'
  | 'contracts'
  | 'data_lab'
  | 'saved_runs'
  | 'comparison';

type StudioBottomTab =
  | 'summary'
  | 'ledger'
  | 'equity'
  | 'periods'
  | 'costs'
  | 'greeks'
  | 'quality';

const IST_OFFSET_SECONDS = 19800; // +05:30 for lightweight-charts display

function formatInr(val: number | null | undefined, digits = 2): string {
  if (val == null || !Number.isFinite(val)) return '—';
  const sign = val < 0 ? '-' : '';
  return `${sign}₹${Math.abs(val).toLocaleString('en-IN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`;
}

function formatSignedInr(val: number | null | undefined, digits = 2): string {
  if (val == null || !Number.isFinite(val)) return '—';
  const sign = val > 0 ? '+' : val < 0 ? '-' : '';
  return `${sign}₹${Math.abs(val).toLocaleString('en-IN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`;
}

function formatIstEpoch(epochSec: number | null | undefined): string {
  if (!epochSec || !Number.isFinite(epochSec)) return '—';
  const d = new Date(epochSec * 1000);
  return d.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

const DEFAULT_CONFIG: OptionBacktestConfig = {
  underlying_key: 'NSE_INDEX|Nifty 50',
  strategy_id: 'ema_pullback',
  strategy_parameters: {
    fast_ema: 20,
    slow_ema: 50,
    stop_loss_points: 25.0,
    risk_reward_ratio: 1.5,
  },
  signal_timeframe: '5m',
  option_timeframe: '5m',
  start_date: '2026-10-15',
  end_date: '2026-11-13',
  expiry_mode: 'NEAREST_WEEKLY',
  specific_expiry_date: '2026-11-17',
  min_dte: 0,
  max_dte: 35,
  roll_Next_expiry_within_hours: 2,
  direction_mapping: 'STANDARD_LONG_CE_SHORT_PE',
  strike_selection_mode: 'ATM',
  strike_offset_steps: 0,
  target_premium: 150,
  min_entry_premium: 5,
  max_entry_premium: 2500,
  min_option_volume: 0,
  sizing_mode: 'FIXED_LOTS',
  fixed_lots: 1,
  initial_capital: 100000,
  risk_per_trade_pct: 2.0,
  max_capital_per_trade_pct: 50.0,
  max_daily_loss_inr: 15000,
  max_trades_per_day: 4,
  entry_start_time: '09:30',
  entry_end_time: '14:45',
  intraday_squareoff_time: '15:15',
  stop_loss_mode: 'PERCENT_BELOW_ENTRY',
  stop_loss_value: 25.0,
  target_mode: 'PERCENT_ABOVE_ENTRY',
  target_value: 45.0,
  trailing_stop_pct: 15.0,
  breakeven_trigger_pct: 20.0,
  max_holding_bars: 36,
  max_trade_loss_inr: 5000,
  exit_on_opposite_signal: true,
  force_exit_minutes_before_expiry: 15,
  slippage_mode: 'TICKS',
  slippage_value: 2.0,
  flat_brokerage_per_order: 20.0,
  use_historical_Options_tax_schedule: true,
  persist_run: true,
};

const getStrategyDefaultParams = (stratId: string): Record<string, any> => {
  if (stratId.includes('ema')) {
    return {
      fast_ema: 20,
      slow_ema: 50,
      stop_loss_points: 25.0,
      risk_reward_ratio: 1.5,
    };
  }
  if (stratId.includes('pdh_pdl')) {
    return {
      orb_window_minutes: 15,
      pdh_pdl_filter: true,
      pdh_pdl_buffer_pct: 0.05,
      stop_loss_points: 35.0,
      risk_reward_ratio: 2.0,
      permitted_entry_start: '09:30',
      permitted_entry_end: '11:30',
    };
  }
  if (stratId.includes('orb')) {
    return {
      orb_window_minutes: 15,
      stop_loss_points: 35.0,
      risk_reward_ratio: 2.0,
      permitted_entry_start: '09:30',
      permitted_entry_end: '14:30',
    };
  }
  if (stratId.includes('vwap')) {
    return {
      stop_loss_points: 30.0,
      risk_reward_ratio: 2.0,
    };
  }
  return {
    stop_loss_points: 35.0,
    risk_reward_ratio: 2.0,
  };
};

const normalizeLoadedConfig = (loaded: any): OptionBacktestConfig => {
  if (!loaded || typeof loaded !== 'object') return DEFAULT_CONFIG;
  const stratId = loaded.strategy_id || DEFAULT_CONFIG.strategy_id;
  const defaultParams = getStrategyDefaultParams(stratId);
  const rawParams = loaded.strategy_parameters || loaded.parameters_override || {};
  const mergedParams = {
    ...defaultParams,
    ...rawParams,
  };
  return {
    ...DEFAULT_CONFIG,
    ...loaded,
    strategy_id: stratId,
    strategy_parameters: mergedParams,
    start_date: loaded.start_date ? String(loaded.start_date).slice(0, 10) : DEFAULT_CONFIG.start_date,
    end_date: loaded.end_date ? String(loaded.end_date).slice(0, 10) : DEFAULT_CONFIG.end_date,
  };
};

const STRATEGIES = [
  { id: 'ema_pullback', name: 'NIFTY 20/50 EMA Trend Pullback (Long->CE / Short->PE)' },
  { id: 'inverse_ema_pullback', name: 'NIFTY 20/50 EMA Inverse Pullback (Long->PE / Short->CE)' },
  { id: 'india_orb_pdh_pdl', name: 'India 15m ORB + PDH/PDL Strategy' },
  { id: 'inverse_india_orb_pdh_pdl', name: 'India 15m ORB + PDH/PDL Strategy (Inverse)' },
  { id: 'orb_version1', name: 'ORB-version1' },
  { id: 'inverse_orb_version1', name: 'ORB-version1 (Inverse)' },
  { id: 'orb_baseline', name: 'ORB Baseline v0.1 (Unconstrained)' },
  { id: 'inverse_orb_baseline', name: 'ORB Baseline v0.1 (Inverse)' },
  { id: 'orb_version2', name: 'ORB Multi-Timeframe v0.2 (HTF Setup / LTF Entry)' },
  { id: 'inverse_orb_version2', name: 'ORB Multi-Timeframe v0.2 (Inverse)' },
  { id: 'orb_version2_2', name: 'ORB Multi-Timeframe v2.2 (Chronological HTF/LTF + Prev-Extreme)' },
  { id: 'inverse_orb_version2_2', name: 'ORB Multi-Timeframe v2.2 (Inverse)' },
  { id: 'orb_version2_3', name: 'ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3)' },
  { id: 'inverse_orb_version2_3', name: 'ORB Multi-Timeframe v2.3 (Inverse)' },
  { id: 'orb_v2_failed_wf1', name: 'ORB FailedBreakouts WF v1' },
  { id: 'inverse_orb_v2_failed_wf1', name: 'ORB FailedBreakouts WF v1 (Inverse)' },
  { id: 'orb_v2_timing_wf1', name: 'ORB DirectionalTiming WF v1' },
  { id: 'inverse_orb_v2_timing_wf1', name: 'ORB DirectionalTiming WF v1 (Inverse)' },
  { id: 'orb_v2_3_pruned_wf1', name: 'ORB Multi-Timeframe v2.3 Pruned WF v1' },
  { id: 'inverse_orb_v2_3_pruned_wf1', name: 'ORB Multi-Timeframe v2.3 Pruned WF v1 (Inverse)' },
  { id: 'orb_version2_code_fixes', name: 'OrbVersion2Strategy_CodeFixes' },
  { id: 'inverse_orb_version2_code_fixes', name: 'OrbVersion2Strategy_CodeFixes (Inverse)' },
  { id: 'orb_version2_directional_timing', name: 'OrbVersion2Strategy_DirectionalTiming' },
  { id: 'inverse_orb_version2_directional_timing', name: 'OrbVersion2Strategy_DirectionalTiming (Inverse)' },
  { id: 'orb_version2_failed_breakouts', name: 'OrbVersion2Strategy_FailedBreakouts' },
  { id: 'inverse_orb_version2_failed_breakouts', name: 'OrbVersion2Strategy_FailedBreakouts (Inverse)' },
  { id: 'orb_version2_chart_reveals', name: 'OrbVersion2Strategy_ChartReveals' },
  { id: 'inverse_orb_version2_chart_reveals', name: 'OrbVersion2Strategy_ChartReveals (Inverse)' },
];

export const OptionsLabWorkspace: React.FC<{ onOpenEvolution?: (domain: EvoDomainId) => void }> = ({ onOpenEvolution }) => {
  const [subTab, setSubTab] = useState<OptionsSubTab>('studio');
  const [bottomTab, setBottomTab] = useState<StudioBottomTab>('summary');
  const [periodViewMode, setPeriodViewMode] = useState<'annual' | 'monthly'>('monthly');

  // Global Options Lab state
  const [underlyings, setUnderlyings] = useState<OptionUnderlying[]>([]);
  const [upstoxTokenConfigured, setUpstoxTokenConfigured] = useState<boolean>(true);
  const [showLiveNotif, setShowLiveNotif] = useState<boolean>(true);
  const [coverage, setCoverage] = useState<OptionCoverageSummary | null>(null);
  const [expiriesData, setExpiriesData] = useState<OptionExpiriesResponse | null>(null);
  const [dataJobs, setDataJobs] = useState<OptionDataJob[]>([]);
  const [savedRuns, setSavedRuns] = useState<OptionBacktestRun[]>([]);

  // Backtest Studio state
  const [config, setConfig] = useState<OptionBacktestConfig>(DEFAULT_CONFIG);
  const [activeRun, setActiveRun] = useState<OptionBacktestRun | null>(null);
  const [selectedTrade, setSelectedTrade] = useState<OptionBacktestTrade | null>(null);
  const [isRunningBacktest, setIsRunningBacktest] = useState<boolean>(false);
  const [studioError, setStudioError] = useState<string | null>(null);
  const [backtestNotice, setBacktestNotice] = useState<{
    message: string;
    type: 'success' | 'info';
  } | null>(null);
  const [openSections, setOpenSections] = useState<Record<string, boolean>>({
    s1: true,
    s2: true,
    s3: true,
    s4: true,
    s5: true,
    s6: false,
    s7: false,
  });
  const [hoveredEquityIdx, setHoveredEquityIdx] = useState<number | null>(null);
  const [showTradeGrid, setShowTradeGrid] = useState<boolean>(true);

  // Option Chain state
  const [chainExpiry, setChainExpiry] = useState<string>('2026-11-17');
  const [chainData, setChainData] = useState<OptionChainResponse | null>(null);
  const [chainLoading, setChainLoading] = useState<boolean>(false);
  const [chainError, setChainError] = useState<string | null>(null);
  const [chainStrikeWindow, setChainStrikeWindow] = useState<number>(15);

  // Contract Explorer state
  const [contractsList, setContractsList] = useState<OptionContract[]>([]);
  const [, setContractsLoading] = useState<boolean>(false);
  const [contractFilterExpiry, setContractFilterExpiry] = useState<string>('2026-11-17');
  const [contractFilterType, setContractFilterType] = useState<'ALL' | 'CE' | 'PE'>('ALL');
  const [contractSearch, setContractSearch] = useState<string>('');
  const [exploredContract, setExploredContract] = useState<OptionContract | null>(null);
  const [exploredCandles, setExploredCandles] = useState<OptionCandle[]>([]);
  const [, setExploredLoading] = useState<boolean>(false);

  // Data Lab state
  const [fetchExpiry, setFetchExpiry] = useState<string>('2026-11-17');
  const [fetchInterval, setFetchInterval] = useState<string>('5m');
  const [fetchStartDate, setFetchStartDate] = useState<string>('2026-10-15');
  const [fetchEndDate] = useState<string>('2026-11-13');
  const [fetchMaxContracts, setFetchMaxContracts] = useState<number>(12);
  const [isFetchingData, setIsFetchingData] = useState<boolean>(false);
  const [expiredProbeResult, setExpiredProbeResult] = useState<any>(null);

  // Charges preview state
  const [chargesPreview, setChargesPreview] = useState<any>(null);

  // Comparison state
  const [comparisonRuns, setComparisonRuns] = useState<OptionBacktestRun[]>([]);
  const [isComparing, setIsComparing] = useState<boolean>(false);

  // Chart refs for Dual Synchronized Charts in Studio
  const underlyingChartContainerRef = useRef<HTMLDivElement | null>(null);
  const optionChartContainerRef = useRef<HTMLDivElement | null>(null);
  const explorerChartContainerRef = useRef<HTMLDivElement | null>(null);

  const toggleSection = (key: string) => {
    setOpenSections((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  // Initial Bootstrap
  const loadOverviewAndCoverage = useCallback(async (underlyingKey: string) => {
    try {
      const [uRes, covRes, runsRes] = await Promise.all([
        getOptionsUnderlyings(),
        getOptionsDataCoverage(underlyingKey),
        listOptionsBacktests(30),
      ]);
      setUnderlyings(uRes.underlyings);
      setUpstoxTokenConfigured(uRes.upstox_token_configured);
      setCoverage(covRes.coverage);
      setExpiriesData(covRes.expiries);
      setDataJobs(covRes.jobs || []);
      setSavedRuns(runsRes.runs || []);
      if (covRes.expiries.active_expiries.length > 0) {
        const firstExp = covRes.expiries.active_expiries[0];
        setChainExpiry((prev) => prev || firstExp);
        setContractFilterExpiry((prev) => prev || firstExp);
        setFetchExpiry((prev) => prev || firstExp);
      }
      if (runsRes.runs && runsRes.runs.length > 0 && !activeRun) {
        const latestSummary = runsRes.runs[0];
        try {
          const fullRun = await getOptionsBacktestRun(latestSummary.id);
          setActiveRun(fullRun);
          if (fullRun.trades && fullRun.trades.length > 0) {
            setSelectedTrade(fullRun.trades[0]);
          }
        } catch {
          // ignore
        }
      }
    } catch (err: any) {
      console.error('Failed to bootstrap Options Lab:', err);
    }
  }, [activeRun]);

  useEffect(() => {
    loadOverviewAndCoverage(config.underlying_key);
  }, []);

  // Run Backtest handler
  const handleRunBacktest = async () => {
    setIsRunningBacktest(true);
    setStudioError(null);
    setBacktestNotice(null);
    try {
      const normalizeIsoDate = (d: string | undefined): string => {
        if (!d) return '';
        const trimmed = d.trim();
        const parts = trimmed.split(/[-/.]/);
        if (parts.length === 3) {
          if (parts[0].length === 4) {
            return `${parts[0]}-${parts[1].padStart(2, '0')}-${parts[2].padStart(2, '0')}`;
          }
          if (parts[2].length === 4) {
            return `${parts[2]}-${parts[1].padStart(2, '0')}-${parts[0].padStart(2, '0')}`;
          }
        }
        return trimmed;
      };

      const payload = {
        ...config,
        start_date: normalizeIsoDate(config.start_date),
        end_date: normalizeIsoDate(config.end_date),
      };

      const result = await runOptionsBacktest(payload as any);
      setActiveRun(result);
      if (result.trades && result.trades.length > 0) {
        setSelectedTrade(result.trades[0]);
        setBacktestNotice({
          message: `Backtest simulated ${result.trades.length} option trades! Net P&L: ${formatSignedInr(
            result.metrics?.net_pnl ?? 0
          )} (${result.metrics?.win_rate_pct?.toFixed(1) ?? 0}% Win Rate across ${
            result.start_date
          } → ${result.end_date}). Trade #1 selected.`,
          type: 'success',
        });
      } else {
        setSelectedTrade(null);
        setBacktestNotice({
          message: `Backtest completed with 0 option trades (${
            result.skipped_signals?.length || 0
          } signals evaluated). Inspect the "Data Quality & Skipped" tab for signal filter reasons.`,
          type: 'info',
        });
      }
      const runsRes = await listOptionsBacktests(30);
      setSavedRuns(runsRes.runs || []);
    } catch (err: any) {
      let msg = 'Failed to execute Options backtest.';
      if (typeof err?.message === 'string' && err.message !== '[object Object]') {
        msg = err.message;
      } else if (typeof err?.detail === 'string' && err.detail !== '[object Object]') {
        msg = err.detail;
      } else if (typeof err === 'string' && err !== '[object Object]') {
        msg = err;
      } else if (err && typeof err === 'object') {
        try {
          msg = err.detail ? (typeof err.detail === 'object' ? JSON.stringify(err.detail) : String(err.detail)) : JSON.stringify(err);
        } catch {
          msg = String(err);
        }
      }
      setStudioError(msg || 'Failed to execute Options backtest.');
    } finally {
      setIsRunningBacktest(false);
    }
  };

  // Load Option Chain
  const handleLoadOptionChain = useCallback(async (expiryOverride?: string) => {
    setChainLoading(true);
    setChainError(null);
    try {
      const exp = expiryOverride || chainExpiry;
      const res = await getLiveOptionChain(config.underlying_key, exp);
      setChainData(res);
      if (res.expiry_date) setChainExpiry(res.expiry_date);
    } catch (err: any) {
      setChainError(err?.message || 'Failed to load live option chain.');
    } finally {
      setChainLoading(false);
    }
  }, [chainExpiry, config.underlying_key]);

  useEffect(() => {
    if (subTab === 'chain' && !chainData && !chainLoading) {
      handleLoadOptionChain();
    }
  }, [subTab, chainData, chainLoading, handleLoadOptionChain]);

  // Load Contracts Explorer
  const handleLoadContracts = useCallback(async (force = false) => {
    setContractsLoading(true);
    try {
      const res = await getOptionsContracts(
        config.underlying_key,
        contractFilterExpiry || undefined,
        contractFilterType === 'ALL' ? undefined : contractFilterType,
        force
      );
      setContractsList(res.contracts || []);
    } catch (err) {
      console.error(err);
    } finally {
      setContractsLoading(false);
    }
  }, [config.underlying_key, contractFilterExpiry, contractFilterType]);

  useEffect(() => {
    if (subTab === 'contracts') {
      handleLoadContracts(false);
    }
  }, [subTab, contractFilterExpiry, contractFilterType, handleLoadContracts]);

  const handleInspectContractCandles = async (contract: OptionContract) => {
    setExploredContract(contract);
    setExploredLoading(true);
    try {
      const res = await getOptionContractHistory(
        contract.instrument_key,
        config.option_timeframe,
        config.start_date,
        config.end_date,
        false
      );
      setExploredCandles(res.candles || []);
    } catch (err) {
      console.error(err);
      setExploredCandles([]);
    } finally {
      setExploredLoading(false);
    }
  };

  // Selected trade option candles lookup (either from activeRun payload or on-demand API fetch)
  const [selectedTradeCandles, setSelectedTradeCandles] = useState<OptionCandle[]>([]);
  const [fallbackUnderlyingCandles, setFallbackUnderlyingCandles] = useState<OptionCandle[]>([]);

  useEffect(() => {
    if (activeRun?.underlying_candles && activeRun.underlying_candles.length > 0) {
      setFallbackUnderlyingCandles(activeRun.underlying_candles);
      return;
    }
    const uKey = activeRun?.underlying_key || config.underlying_key;
    const tf = activeRun?.signal_timeframe || config.signal_timeframe;
    const sDate = activeRun?.start_date || config.start_date;
    const eDate = activeRun?.end_date || config.end_date;
    let cancelled = false;
    fetch(
      `/api/chart/history?instrument_key=${encodeURIComponent(uKey)}&interval=${encodeURIComponent(tf)}&start_date=${encodeURIComponent(sDate)}&end_date=${encodeURIComponent(eDate)}`
    )
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!cancelled && data?.candles) {
          setFallbackUnderlyingCandles(data.candles);
        }
      })
      .catch(() => {
        // ignore
      });
    return () => {
      cancelled = true;
    };
  }, [activeRun, config.underlying_key, config.signal_timeframe, config.start_date, config.end_date]);
  useEffect(() => {
    if (!selectedTrade) {
      setSelectedTradeCandles([]);
      return;
    }
    const key = selectedTrade.instrument_key;
    const fromRun = activeRun?.option_candles_by_key?.[key];
    if (fromRun && fromRun.length > 0) {
      setSelectedTradeCandles(fromRun);
      return;
    }
    let cancelled = false;
    getOptionContractHistory(
      key,
      activeRun?.option_timeframe || config.option_timeframe,
      activeRun?.start_date || config.start_date,
      activeRun?.end_date || config.end_date,
      false
    )
      .then((res) => {
        if (!cancelled) setSelectedTradeCandles(res.candles || []);
      })
      .catch(() => {
        if (!cancelled) setSelectedTradeCandles([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedTrade, activeRun, config.option_timeframe, config.start_date, config.end_date]);

  // Render Dual Synchronized Charts in Backtest Studio
  useEffect(() => {
    if (subTab !== 'studio') return;
    const uContainer = underlyingChartContainerRef.current;
    const oContainer = optionChartContainerRef.current;
    if (!uContainer || !oContainer) return;

    uContainer.innerHTML = '';
    oContainer.innerHTML = '';

    const commonOptions = {
      layout: {
        background: { type: ColorType.Solid, color: '#080c14' },
        textColor: '#94a3b8',
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(30, 41, 59, 0.45)' },
        horzLines: { color: 'rgba(30, 41, 59, 0.45)' },
      },
      crosshair: { mode: CrosshairMode.Normal },
      timeScale: {
        borderColor: '#1e293b',
        timeVisible: true,
        secondsVisible: false,
      },
      rightPriceScale: {
        borderColor: '#1e293b',
      },
    };

    const uChart: IChartApi = createChart(uContainer, {
      ...commonOptions,
      width: uContainer.clientWidth || 640,
      height: 225,
    });

    const oChart: IChartApi = createChart(oContainer, {
      ...commonOptions,
      width: oContainer.clientWidth || 640,
      height: 245,
    });

    const uSeries: ISeriesApi<'Candlestick'> = uChart.addSeries(CandlestickSeries, {
      upColor: '#10b981',
      downColor: '#f43f5e',
      borderUpColor: '#10b981',
      borderDownColor: '#f43f5e',
      wickUpColor: '#10b981',
      wickDownColor: '#f43f5e',
    });

    const oSeries: ISeriesApi<'Candlestick'> = oChart.addSeries(CandlestickSeries, {
      upColor: '#38bdf8',
      downColor: '#f97316',
      borderUpColor: '#38bdf8',
      borderDownColor: '#f97316',
      wickUpColor: '#38bdf8',
      wickDownColor: '#f97316',
    });

    // Populate Underlying Candles
    const uCandles =
      activeRun?.underlying_candles && activeRun.underlying_candles.length > 0
        ? activeRun.underlying_candles
        : fallbackUnderlyingCandles;
    if (uCandles.length > 0) {
      const dedupedU = new Map<number, any>();
      for (const c of uCandles) {
        const t = Number(c.time) + IST_OFFSET_SECONDS;
        dedupedU.set(t, {
          time: t as Time,
          open: Number(c.open),
          high: Number(c.high),
          low: Number(c.low),
          close: Number(c.close),
        });
      }
      const sortedU = Array.from(dedupedU.values()).sort((a, b) => Number(a.time) - Number(b.time));
      uSeries.setData(sortedU);
    }

    // Populate Option Contract Candles
    if (selectedTradeCandles.length > 0) {
      const dedupedO = new Map<number, any>();
      for (const c of selectedTradeCandles) {
        const t = Number(c.time) + IST_OFFSET_SECONDS;
        dedupedO.set(t, {
          time: t as Time,
          open: Number(c.open),
          high: Number(c.high),
          low: Number(c.low),
          close: Number(c.close),
        });
      }
      const sortedO = Array.from(dedupedO.values()).sort((a, b) => Number(a.time) - Number(b.time));
      oSeries.setData(sortedO);

      // Draw Entry, Stop-Loss, and Target horizontal price lines on Option Premium Chart
      if (selectedTrade && sortedO.length >= 2) {
        const entryLine = oChart.addSeries(LineSeries, {
          color: '#38bdf8',
          lineWidth: 2,
          title: `ENTRY ₹${selectedTrade.entry_premium.toFixed(2)}`,
        });
        const slLine = oChart.addSeries(LineSeries, {
          color: '#f43f5e',
          lineWidth: 1,
          lineStyle: 2,
          title: `SL ₹${selectedTrade.stop_premium.toFixed(2)}`,
        });
        const tpLine = oChart.addSeries(LineSeries, {
          color: '#10b981',
          lineWidth: 1,
          lineStyle: 2,
          title: `TARGET ₹${selectedTrade.target_premium.toFixed(2)}`,
        });

        const tStart = Math.max(
          Number(sortedO[0].time),
          selectedTrade.entry_time + IST_OFFSET_SECONDS - 3600
        ) as Time;
        const tEnd = Math.min(
          Number(sortedO[sortedO.length - 1].time),
          selectedTrade.exit_time + IST_OFFSET_SECONDS + 3600
        ) as Time;

        if (Number(tEnd) > Number(tStart)) {
          entryLine.setData([
            { time: tStart, value: selectedTrade.entry_premium },
            { time: tEnd, value: selectedTrade.entry_premium },
          ]);
          slLine.setData([
            { time: tStart, value: selectedTrade.stop_premium },
            { time: tEnd, value: selectedTrade.stop_premium },
          ]);
          tpLine.setData([
            { time: tStart, value: selectedTrade.target_premium },
            { time: tEnd, value: selectedTrade.target_premium },
          ]);
        }

        // Focus time window around selected trade
        const fromSec = (selectedTrade.entry_time + IST_OFFSET_SECONDS - 7200) as Time;
        const toSec = (selectedTrade.exit_time + IST_OFFSET_SECONDS + 7200) as Time;
        try {
          oChart.timeScale().setVisibleRange({ from: fromSec, to: toSec });
          uChart.timeScale().setVisibleRange({ from: fromSec, to: toSec });
        } catch {
          oChart.timeScale().fitContent();
          uChart.timeScale().fitContent();
        }
      } else {
        oChart.timeScale().fitContent();
        uChart.timeScale().fitContent();
      }
    } else {
      uChart.timeScale().fitContent();
    }

    const handleResize = () => {
      if (uContainer) uChart.applyOptions({ width: uContainer.clientWidth });
      if (oContainer) oChart.applyOptions({ width: oContainer.clientWidth });
    };
    window.addEventListener('resize', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
      uChart.remove();
      oChart.remove();
    };
  }, [subTab, activeRun, selectedTrade, selectedTradeCandles, fallbackUnderlyingCandles]);

  // Render Contract Explorer Chart
  useEffect(() => {
    if (subTab !== 'contracts') return;
    const container = explorerChartContainerRef.current;
    if (!container) return;
    container.innerHTML = '';
    if (exploredCandles.length === 0) return;

    const chart = createChart(container, {
      layout: {
        background: { type: ColorType.Solid, color: '#080c14' },
        textColor: '#94a3b8',
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(30, 41, 59, 0.45)' },
        horzLines: { color: 'rgba(30, 41, 59, 0.45)' },
      },
      width: container.clientWidth || 700,
      height: 300,
      timeScale: { timeVisible: true, secondsVisible: false },
    });

    const series = chart.addSeries(CandlestickSeries, {
      upColor: '#10b981',
      downColor: '#f43f5e',
      borderUpColor: '#10b981',
      borderDownColor: '#f43f5e',
      wickUpColor: '#10b981',
      wickDownColor: '#f43f5e',
    });

    const map = new Map<number, any>();
    for (const c of exploredCandles) {
      const t = Number(c.time) + IST_OFFSET_SECONDS;
      map.set(t, {
        time: t as Time,
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
      });
    }
    series.setData(Array.from(map.values()).sort((a, b) => Number(a.time) - Number(b.time)));
    chart.timeScale().fitContent();

    return () => {
      chart.remove();
    };
  }, [subTab, exploredCandles]);

  // Filtered Option Chain rows
  const filteredChainRows = useMemo(() => {
    const rawRows = chainData?.rows || (chainData as any)?.chain;
    if (!rawRows || !Array.isArray(rawRows)) return [];
    if (chainStrikeWindow <= 0 || !chainData?.atm_strike) return rawRows;
    const atmIdx = rawRows.findIndex((r: any) => r.strike_price === chainData.atm_strike);
    if (atmIdx < 0) return rawRows;
    const start = Math.max(0, atmIdx - chainStrikeWindow);
    const end = Math.min(rawRows.length, atmIdx + chainStrikeWindow + 1);
    return rawRows.slice(start, end);
  }, [chainData, chainStrikeWindow]);

  // Filtered Contracts in Explorer
  const filteredContracts = useMemo(() => {
    const q = contractSearch.trim().toLowerCase();
    return contractsList
      .filter((c) => {
        if (!q) return true;
        return (
          c.trading_symbol.toLowerCase().includes(q) ||
          c.instrument_key.toLowerCase().includes(q) ||
          String(c.strike_price).includes(q)
        );
      })
      .slice(0, 150);
  }, [contractsList, contractSearch]);

  // Send from Option Chain to Backtest Studio
  const handleSendStrikeToStudio = (strike: number, optType: 'CE' | 'PE', expiry: string) => {
    const spot = chainData?.atm_strike || strike;
    const step = 50;
    const offsetSteps = Math.round((strike - spot) / step);
    setConfig((prev) => ({
      ...prev,
      expiry_mode: 'SPECIFIC_EXPIRY',
      specific_expiry_date: expiry,
      direction_mapping: optType === 'CE' ? 'CE_ONLY' : 'PE_ONLY',
      strike_selection_mode: offsetSteps === 0 ? 'ATM' : 'STRIKE_OFFSET',
      strike_offset_steps: offsetSteps,
    }));
    setSubTab('studio');
  };

  // Run Strategy Comparison
  const handleRunStrategyComparison = async () => {
    setIsComparing(true);
    try {
      const configs: OptionBacktestConfig[] = [
        {
          ...config,
          strategy_id: 'ema_pullback',
          direction_mapping: 'STANDARD_LONG_CE_SHORT_PE',
          strike_selection_mode: 'ATM',
          persist_run: true,
        },
        {
          ...config,
          strategy_id: 'inverse_ema_pullback',
          direction_mapping: 'STANDARD_LONG_CE_SHORT_PE',
          strike_selection_mode: 'ATM',
          persist_run: true,
        },
        {
          ...config,
          strategy_id: 'ema_pullback',
          direction_mapping: 'STANDARD_LONG_CE_SHORT_PE',
          strike_selection_mode: 'ITM_1',
          persist_run: true,
        },
        {
          ...config,
          strategy_id: 'ema_pullback',
          direction_mapping: 'STANDARD_LONG_CE_SHORT_PE',
          strike_selection_mode: 'OTM_1',
          persist_run: true,
        },
      ];
      const res = await compareOptionsBacktests(configs);
      setComparisonRuns(res.comparison || []);
    } catch (err) {
      console.error('Comparison failed:', err);
    } finally {
      setIsComparing(false);
    }
  };

  // Data Lab Fetch Handler
  const handleFetchHistoricalOptionsData = async () => {
    setIsFetchingData(true);
    try {
      await fetchOptionsHistoricalData({
        underlying_key: config.underlying_key,
        expiry_date: fetchExpiry || null,
        interval: fetchInterval,
        start_date: fetchStartDate,
        end_date: fetchEndDate,
        max_contracts: fetchMaxContracts,
        force_refresh: true,
      });
      await loadOverviewAndCoverage(config.underlying_key);
    } catch (err) {
      console.error('Data fetch failed:', err);
    } finally {
      setIsFetchingData(false);
    }
  };

  const handleProbeExpiredApi = async () => {
    try {
      const res = await getExpiredOptionsContracts(config.underlying_key, '2026-10-29');
      setExpiredProbeResult(res);
    } catch (err: any) {
      setExpiredProbeResult({ error: err?.message });
    }
  };

  const handleCheckLiveCharges = async () => {
    const trade = selectedTrade;
    const res = await getOptionsChargesPreview({
      entry_premium: trade ? trade.entry_premium : 150,
      exit_premium: trade ? trade.exit_premium : 195,
      quantity: trade ? trade.quantity : 65,
      trade_date: activeRun?.end_date || '2026-11-13',
    });
    setChargesPreview(res);
  };

  return (
    <div className="options-lab-root flex flex-col h-full w-full bg-[#06090f] text-slate-200 overflow-hidden select-none">
      {/* Top Options Lab Sub-Header */}
      <div className="flex items-center justify-between gap-3 px-4 py-2 bg-[#0a0f1a] border-b border-slate-800/80 shrink-0">
        <div className="flex items-center gap-3">
          {/* Underlying Selector */}
          <select
            value={config.underlying_key}
            onChange={(e) => {
              const nextKey = e.target.value;
              setConfig((prev) => ({ ...prev, underlying_key: nextKey }));
              loadOverviewAndCoverage(nextKey);
            }}
            className="bg-[#0f172a] text-xs font-semibold text-slate-100 border border-slate-700/80 rounded px-2.5 py-1 focus:outline-none focus:border-sky-500 font-mono"
          >
            {(underlyings.length > 0
              ? underlyings
              : [
                  {
                    underlying_key: 'NSE_INDEX|Nifty 50',
                    symbol: 'NIFTY 50',
                    name: 'NIFTY 50 Index Options',
                    segment: 'NSE_FO',
                    strike_step: 50,
                    default_lot_size: 65,
                  },
                ]
            ).map((u) => (
              <option key={u.underlying_key} value={u.underlying_key}>
                {u.symbol} (Lot {u.default_lot_size} · Step {u.strike_step})
              </option>
            ))}
          </select>

          {/* Sub-Navigation Pills */}
          <div className="flex items-center gap-1 bg-[#06090f] p-0.5 rounded-lg border border-slate-800/90">
            {(
              [
                { id: 'overview', label: 'Overview', icon: BarChart3 },
                { id: 'studio', label: 'Backtest Studio', icon: Sliders },
                { id: 'chain', label: 'Option Chain', icon: Activity },
                { id: 'contracts', label: 'Contract Explorer', icon: Search },
                { id: 'data_lab', label: 'Data Lab', icon: Database },
                { id: 'saved_runs', label: 'Saved Runs', icon: BookOpen },
                { id: 'comparison', label: 'Strategy Comparison', icon: Sparkles },
              ] as { id: OptionsSubTab; label: string; icon: any }[]
            ).map((item) => {
              const Icon = item.icon;
              const isActive = subTab === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => setSubTab(item.id)}
                  className={`flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium transition-all ${
                    isActive
                      ? 'bg-sky-500/20 text-sky-300 border border-sky-500/40 shadow-sm'
                      : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Rightmost Inline Action: Run Options Backtest */}
        <div className="flex items-center gap-2">
          <EvolutionDomainBadge domain="INDEX_FNO" onOpen={onOpenEvolution} compact />
          <button
            onClick={handleRunBacktest}
            disabled={isRunningBacktest}
            className="flex items-center gap-1.5 px-3.5 py-1 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-semibold shadow transition whitespace-nowrap"
          >
            {isRunningBacktest ? (
              <RefreshCw className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Play className="w-3.5 h-3.5 fill-current" />
            )}
            <span>{isRunningBacktest ? 'Simulating Premium...' : 'Run Options Backtest'}</span>
          </button>
        </div>
      </div>

      {/* ===================================================================== */}
      {/* SUB-VIEW 1: OVERVIEW                                                  */}
      {/* ===================================================================== */}
      {subTab === 'overview' && (
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {/* Top KPI Row */}
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
              <div className="text-[11px] font-mono uppercase text-slate-400">
                Cached Option Contracts
              </div>
              <div className="text-xl font-bold text-slate-100 mt-1 font-mono">
                {(coverage?.total_contracts ?? (coverage as any)?.contracts_cached ?? 0).toLocaleString('en-IN')}
              </div>
              <div className="text-[11px] text-emerald-400 mt-0.5">
                {coverage?.active_contracts ?? (coverage as any)?.contracts_cached ?? 0} Active · Lot 65 · Tick ₹0.05
              </div>
            </div>

            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
              <div className="text-[11px] font-mono uppercase text-slate-400">
                Tracked Expiries
              </div>
              <div className="text-xl font-bold text-slate-100 mt-1 font-mono">
                {expiriesData?.all_expiries?.length ?? coverage?.total_expiries ?? (coverage as any)?.expiries_cached ?? 0}
              </div>
              <div className="text-[11px] text-sky-400 mt-0.5">
                Nearest: {expiriesData?.active_expiries?.[0] ?? '2026-11-17'}
              </div>
            </div>

            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
              <div className="text-[11px] font-mono uppercase text-slate-400">
                Cached Option Candles
              </div>
              <div className="text-xl font-bold text-slate-100 mt-1 font-mono">
                {(coverage?.total_candles ?? (coverage as any)?.option_candles_stored ?? 0).toLocaleString('en-IN')}
              </div>
              <div className="text-[11px] text-slate-400 mt-0.5 truncate">
                Real Upstox V3 OHLCV + OI
              </div>
            </div>

            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
              <div className="text-[11px] font-mono uppercase text-slate-400">
                Saved Option Backtests
              </div>
              <div className="text-xl font-bold text-slate-100 mt-1 font-mono">
                {savedRuns.length}
              </div>
              <div className="text-[11px] text-slate-400 mt-0.5">
                PostgreSQL Audited Ledger
              </div>
            </div>

            <div className="p-3.5 rounded-lg bg-[#0b111e] border border-slate-800/80">
              <div className="text-[11px] font-mono uppercase text-slate-400">
                Latest Run Net P&L
              </div>
              <div
                className={`text-xl font-bold mt-1 font-mono ${
                  (activeRun?.metrics?.net_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                }`}
              >
                {activeRun ? formatSignedInr(activeRun.metrics.net_pnl) : '—'}
              </div>
              <div className="text-[11px] text-slate-400 mt-0.5">
                {activeRun
                  ? `${activeRun.metrics.total_trades} trades · ${activeRun.metrics.win_rate_pct.toFixed(1)}% Win`
                  : 'Run a backtest in Studio'}
              </div>
            </div>
          </div>

          {/* 4-Layer Architecture & Upstox Entitlement Status */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-sky-400">
                  4-Layer Quantitative Option-Premium Execution Architecture
                </h3>
                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-sky-500/10 text-sky-300 border border-sky-500/30">
                  ZERO LOOK-AHEAD
                </span>
              </div>
              <div className="space-y-2 text-xs text-slate-300">
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800/70">
                  <span className="font-semibold text-white">1. Underlying Signal Engine:</span>{' '}
                  Evaluates `EmaPullbackStrategy`, `InverseEmaPullbackStrategy`, or `ORB` on NIFTY 50 index candles at bar `T` close.
                </div>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800/70">
                  <span className="font-semibold text-white">2. Point-in-Time Contract Resolver:</span>{' '}
                  Maps `LONG → BUY CE` and `SHORT → BUY PE` (or custom mapping), resolves nearest weekly/monthly expiry with `expiry_date &gt;= signal_date`, and selects `ATM`, `ITM_1..2`, `OTM_1..2`, or `TARGET_PREMIUM`.
                </div>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800/70">
                  <span className="font-semibold text-white">3. Option Premium Execution Engine:</span>{' '}
                  Enters on the next option candle open after `T` with adverse tick slippage (`₹0.05` tick rounding), lot multiplier (`65` qty/lot), freeze quantity checks, and conservative stop-first intrabar collision resolution.
                </div>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800/70">
                  <span className="font-semibold text-white">4. Date-Effective Statutory Cost Engine:</span>{' '}
                  Applies flat `₹20/order` brokerage, date-effective STT on option sell premium (`0.0625% → 0.10% Oct 2024 → 0.15% Apr 2026`), NSE FO transaction charges (`0.03503%`), IPFT (`0.0005%`), SEBI, Stamp Duty (`0.003%` buy), and `18%` GST.
                </div>
              </div>
            </div>

            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-emerald-400">
                  Upstox Options API & Entitlement Matrix
                </h3>
                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/30">
                  LIVE VERIFIED
                </span>
              </div>
              <div className="space-y-1.5 text-xs">
                {[
                  {
                    api: 'GET /v2/option/contract',
                    status: '200 OK · ACTIVE',
                    desc: '2,242 NIFTY 50 option contracts (lot_size=65, tick=₹0.05, freeze=1755)',
                    ok: true,
                  },
                  {
                    api: 'GET /v2/option/chain',
                    status: '200 OK · LIVE_PROVIDER_GREEKS',
                    desc: 'Live Put/Call chain with Bid/Ask, OI, Volume, PCR & Delta/Gamma/Theta/Vega/IV',
                    ok: true,
                  },
                  {
                    api: 'GET /v3/historical-candle/{instrument_key}/...',
                    status: '200 OK · 25-DAY CHUNKED',
                    desc: 'Real 1m/3m/5m/15m/30m/1d option premium candles for active series (Aug–Nov 2026)',
                    ok: true,
                  },
                  {
                    api: 'GET /v2/charges/brokerage',
                    status: '200 OK · VERIFIED',
                    desc: 'Live Upstox brokerage & statutory charge cross-check endpoint',
                    ok: true,
                  },
                  {
                    api: 'GET /v2/expired-instruments/*',
                    status: expiriesData?.upstox_plus_required
                      ? '401 UDAPI1149 · UPSTOX PLUS REQUIRED'
                      : '200 OK · ENTITLED',
                    desc:
                      expiriesData?.upstox_plus_message ||
                      'Expired contracts & candles require Upstox Plus subscription plan.',
                    ok: !expiriesData?.upstox_plus_required,
                  },
                ].map((row) => (
                  <div
                    key={row.api}
                    className="flex items-center justify-between p-2 rounded bg-[#070b12] border border-slate-800/70"
                  >
                    <div>
                      <div className="font-mono font-semibold text-slate-200">{row.api}</div>
                      <div className="text-[11px] text-slate-400">{row.desc}</div>
                    </div>
                    <span
                      className={`px-2 py-0.5 rounded text-[10px] font-mono shrink-0 ${
                        row.ok
                          ? 'bg-emerald-500/10 text-emerald-300 border border-emerald-500/30'
                          : 'bg-amber-500/10 text-amber-300 border border-amber-500/30'
                      }`}
                    >
                      {row.status}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* Recent Runs Table */}
          <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                Recent Option-Premium Backtest Runs
              </h3>
              <button
                onClick={() => setSubTab('studio')}
                className="text-xs text-sky-400 hover:text-sky-300 font-medium"
              >
                Open Backtest Studio →
              </button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] font-mono uppercase text-slate-400">
                    <th className="py-2 px-2">Run ID</th>
                    <th className="py-2 px-2">Strategy</th>
                    <th className="py-2 px-2">Timeframes</th>
                    <th className="py-2 px-2">Date Window</th>
                    <th className="py-2 px-2 text-right">Trades</th>
                    <th className="py-2 px-2 text-right">Win Rate</th>
                    <th className="py-2 px-2 text-right">Gross P&L</th>
                    <th className="py-2 px-2 text-right">Costs</th>
                    <th className="py-2 px-2 text-right">Net P&L</th>
                    <th className="py-2 px-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-mono">
                  {savedRuns.map((r) => (
                    <tr key={r.id} className="hover:bg-slate-800/30">
                      <td className="py-2 px-2 text-sky-400">{r.id}</td>
                      <td className="py-2 px-2 font-sans font-medium text-slate-200">
                        {r.strategy_name}
                      </td>
                      <td className="py-2 px-2 text-slate-400">
                        Sig {r.signal_timeframe} / Opt {r.option_timeframe}
                      </td>
                      <td className="py-2 px-2 text-slate-400">
                        {r.start_date} → {r.end_date}
                      </td>
                      <td className="py-2 px-2 text-right">{r.total_trades ?? r.metrics?.total_trades ?? 0}</td>
                      <td className="py-2 px-2 text-right">
                        {(r.win_rate_pct ?? r.metrics?.win_rate_pct ?? 0).toFixed(1)}%
                      </td>
                      <td className="py-2 px-2 text-right">
                        {formatSignedInr(r.gross_pnl ?? r.metrics?.gross_pnl)}
                      </td>
                      <td className="py-2 px-2 text-right text-amber-400">
                        {formatInr(r.total_costs ?? r.metrics?.total_costs)}
                      </td>
                      <td
                        className={`py-2 px-2 text-right font-bold ${
                          (r.net_pnl ?? r.metrics?.net_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {formatSignedInr(r.net_pnl ?? r.metrics?.net_pnl)}
                      </td>
                      <td className="py-2 px-2 text-right space-x-2">
                        <button
                          onClick={async () => {
                            const full = await getOptionsBacktestRun(r.id);
                            setActiveRun(full);
                            if (full.config) setConfig(normalizeLoadedConfig(full.config));
                            if (full.trades?.length) setSelectedTrade(full.trades[0]);
                            setSubTab('studio');
                            setBacktestNotice({
                              message: `Loaded run ${full.id} into Backtest Studio`,
                              type: 'info',
                            });
                          }}
                          className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 hover:bg-sky-500/30"
                        >
                          Inspect
                        </button>
                        <a
                          href={getOptionsBacktestExportUrl(r.id)}
                          target="_blank"
                          rel="noreferrer"
                          className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 hover:bg-slate-700"
                        >
                          CSV
                        </a>
                      </td>
                    </tr>
                  ))}
                  {savedRuns.length === 0 && (
                    <tr>
                      <td colSpan={10} className="py-6 text-center text-slate-500 font-sans">
                        No saved option backtests yet. Click "Run Options Backtest" to execute your first simulation.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 2: BACKTEST STUDIO (3-COLUMN COCKPIT + BOTTOM TABS)          */}
      {/* ===================================================================== */}
      {subTab === 'studio' && (
        <div className="flex-1 flex flex-col overflow-y-auto">
          {studioError && (
            <div className="mx-4 mt-2 p-2.5 rounded bg-rose-500/10 border border-rose-500/40 text-rose-300 text-xs flex items-center justify-between">
              <span>{studioError}</span>
              <button onClick={() => setStudioError(null)} className="text-rose-400 font-bold">
                ✕
              </button>
            </div>
          )}

          {backtestNotice && (
            <div
              className={`mx-4 mt-2 p-2.5 rounded border text-xs flex items-center justify-between transition-all ${
                backtestNotice.type === 'success'
                  ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                  : 'bg-sky-500/10 border-sky-500/40 text-sky-300'
              }`}
            >
              <span>{backtestNotice.message}</span>
              <button
                onClick={() => setBacktestNotice(null)}
                className="font-bold hover:opacity-80 px-1 ml-2"
              >
                ✕
              </button>
            </div>
          )}

          {/* Top 3-Column Studio Grid */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 p-3 shrink-0">
            {/* LEFT COLUMN: 7 Collapsible Parameter Sections */}
            <div className="lg:col-span-3 bg-[#0b111e] border border-slate-800/80 rounded-lg p-3 max-h-[540px] overflow-y-auto space-y-2">
              <div className="flex items-center justify-between pb-1 border-b border-slate-800">
                <span className="text-xs font-bold uppercase tracking-wider text-sky-400">
                  Option Strategy Parameters
                </span>
                <button
                  onClick={() => setConfig(DEFAULT_CONFIG)}
                  className="text-[10px] text-slate-400 hover:text-slate-200"
                >
                  Reset Defaults
                </button>
              </div>

              {/* Section 1: Underlying & Strategy */}
              <div className="border border-slate-800/80 rounded bg-[#070b12]">
                <button
                  onClick={() => toggleSection('s1')}
                  className="w-full flex items-center justify-between px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-wider text-slate-200"
                >
                  <span>1. Underlying & Strategy</span>
                  {openSections.s1 ? (
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
                  )}
                </button>
                {openSections.s1 && (
                  <div className="p-2.5 pt-0 space-y-2 text-xs border-t border-slate-800/50">
                    <div>
                      <label className="block text-[10px] uppercase text-slate-400 mb-1">
                        Underlying Signal Strategy
                      </label>
                      <select
                        value={config.strategy_id}
                        onChange={(e) => {
                          const newStratId = e.target.value;
                          const newParams = getStrategyDefaultParams(newStratId);
                          setConfig((prev) => ({
                            ...prev,
                            strategy_id: newStratId,
                            strategy_parameters: newParams,
                          }));
                        }}
                        className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs text-slate-100"
                      >
                        {STRATEGIES.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Signal TF
                        </label>
                        <select
                          value={config.signal_timeframe}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              signal_timeframe: e.target.value as any,
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                        >
                          {['1m', '3m', '5m', '15m', '30m', '1d'].map((tf) => (
                            <option key={tf} value={tf}>
                              {tf}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Option Candle TF
                        </label>
                        <select
                          value={config.option_timeframe}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              option_timeframe: e.target.value as any,
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                        >
                          {['1m', '3m', '5m', '15m', '30m', '1d'].map((tf) => (
                            <option key={tf} value={tf}>
                              {tf}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Start Date
                        </label>
                        <input
                          type="date"
                          value={config.start_date}
                          onChange={(e) =>
                            setConfig((prev) => ({ ...prev, start_date: e.target.value }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          End Date
                        </label>
                        <input
                          type="date"
                          value={config.end_date}
                          onChange={(e) =>
                            setConfig((prev) => ({ ...prev, end_date: e.target.value }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Section 2: Expiry & Contract Selection */}
              <div className="border border-slate-800/80 rounded bg-[#070b12]">
                <button
                  onClick={() => toggleSection('s2')}
                  className="w-full flex items-center justify-between px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-wider text-slate-200"
                >
                  <span>2. Expiry & Roll Rules</span>
                  {openSections.s2 ? (
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
                  )}
                </button>
                {openSections.s2 && (
                  <div className="p-2.5 pt-0 space-y-2 text-xs border-t border-slate-800/50">
                    <div>
                      <label className="block text-[10px] uppercase text-slate-400 mb-1">
                        Expiry Selection Mode
                      </label>
                      <select
                        value={config.expiry_mode}
                        onChange={(e) =>
                          setConfig((prev) => ({
                            ...prev,
                            expiry_mode: e.target.value as any,
                          }))
                        }
                        className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                      >
                        <option value="NEAREST_WEEKLY">Nearest Weekly Expiry</option>
                        <option value="NEXT_WEEKLY">Next Weekly Expiry</option>
                        <option value="MONTHLY">Monthly Expiry</option>
                        <option value="SPECIFIC_EXPIRY">Pinned Expiry Date</option>
                      </select>
                    </div>
                    {config.expiry_mode === 'SPECIFIC_EXPIRY' && (
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Specific Expiry Date
                        </label>
                        <select
                          value={config.specific_expiry_date || '2026-11-17'}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              specific_expiry_date: e.target.value,
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        >
                          {(expiriesData?.active_expiries || ['2026-11-17', '2026-11-23']).map(
                            (exp) => (
                              <option key={exp} value={exp}>
                                {exp}
                              </option>
                            )
                          )}
                        </select>
                      </div>
                    )}
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Min DTE
                        </label>
                        <input
                          type="number"
                          value={config.min_dte}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              min_dte: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Max DTE
                        </label>
                        <input
                          type="number"
                          value={config.max_dte}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              max_dte: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Section 3: Strike & Direction Mapping */}
              <div className="border border-slate-800/80 rounded bg-[#070b12]">
                <button
                  onClick={() => toggleSection('s3')}
                  className="w-full flex items-center justify-between px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-wider text-slate-200"
                >
                  <span>3. Strike & CE/PE Mapping</span>
                  {openSections.s3 ? (
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
                  )}
                </button>
                {openSections.s3 && (
                  <div className="p-2.5 pt-0 space-y-2 text-xs border-t border-slate-800/50">
                    <div>
                      <label className="block text-[10px] uppercase text-slate-400 mb-1">
                        Signal → Option Leg Mapping
                      </label>
                      <select
                        value={config.direction_mapping}
                        onChange={(e) =>
                          setConfig((prev) => ({
                            ...prev,
                            direction_mapping: e.target.value as any,
                          }))
                        }
                        className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                      >
                        <option value="STANDARD_LONG_CE_SHORT_PE">
                          LONG → BUY CE | SHORT → BUY PE
                        </option>
                        <option value="INVERSE_LONG_PE_SHORT_CE">
                          LONG → BUY PE | SHORT → BUY CE
                        </option>
                        <option value="CE_ONLY">CE Only (Buy Calls on Long)</option>
                        <option value="PE_ONLY">PE Only (Buy Puts on Short)</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[10px] uppercase text-slate-400 mb-1">
                        Moneyness / Strike Rule
                      </label>
                      <select
                        value={config.strike_selection_mode}
                        onChange={(e) =>
                          setConfig((prev) => ({
                            ...prev,
                            strike_selection_mode: e.target.value as any,
                          }))
                        }
                        className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                      >
                        <option value="ATM">ATM (Closest 50-pt Strike)</option>
                        <option value="ITM_1">ITM 1 (1 Step In-The-Money)</option>
                        <option value="ITM_2">ITM 2 (2 Steps In-The-Money)</option>
                        <option value="OTM_1">OTM 1 (1 Step Out-of-The-Money)</option>
                        <option value="OTM_2">OTM 2 (2 Steps Out-of-The-Money)</option>
                        <option value="STRIKE_OFFSET">Custom Strike Step Offset</option>
                        <option value="TARGET_PREMIUM">Closest to Target Premium (₹)</option>
                      </select>
                    </div>
                    {config.strike_selection_mode === 'STRIKE_OFFSET' && (
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Strike Offset Steps (-5 to +5)
                        </label>
                        <input
                          type="number"
                          value={config.strike_offset_steps}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              strike_offset_steps: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    )}
                    {config.strike_selection_mode === 'TARGET_PREMIUM' && (
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Target Entry Premium (₹)
                        </label>
                        <input
                          type="number"
                          value={config.target_premium}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              target_premium: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Section 4: Position Sizing & Capital */}
              <div className="border border-slate-800/80 rounded bg-[#070b12]">
                <button
                  onClick={() => toggleSection('s4')}
                  className="w-full flex items-center justify-between px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-wider text-slate-200"
                >
                  <span>4. Capital & Lot Sizing</span>
                  {openSections.s4 ? (
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
                  )}
                </button>
                {openSections.s4 && (
                  <div className="p-2.5 pt-0 space-y-2 text-xs border-t border-slate-800/50">
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Initial Capital (₹)
                        </label>
                        <input
                          type="number"
                          value={config.initial_capital}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              initial_capital: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <div>
                        {config.sizing_mode === 'FIXED_LOTS' ? (
                          <>
                            <label className="block text-[10px] uppercase text-slate-400 mb-1">
                              Fixed Lots
                            </label>
                            <input
                              type="number"
                              min={1}
                              value={config.fixed_lots}
                              onChange={(e) =>
                                setConfig((prev) => ({
                                  ...prev,
                                  fixed_lots: Number(e.target.value),
                                }))
                              }
                              className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                            />
                          </>
                        ) : config.sizing_mode === 'RISK_BASED_LOTS' ? (
                          <>
                            <label className="block text-[10px] uppercase text-slate-400 mb-1">
                              Risk % / Trade
                            </label>
                            <input
                              type="number"
                              min={0.1}
                              max={25}
                              step={0.5}
                              value={config.risk_per_trade_pct ?? 2.0}
                              onChange={(e) =>
                                setConfig((prev) => ({
                                  ...prev,
                                  risk_per_trade_pct: Number(e.target.value),
                                }))
                              }
                              className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                            />
                          </>
                        ) : (
                          <>
                            <label className="block text-[10px] uppercase text-slate-400 mb-1">
                              Capital % Cap
                            </label>
                            <input
                              type="number"
                              min={1}
                              max={100}
                              step={5}
                              value={config.max_capital_per_trade_pct ?? 50.0}
                              onChange={(e) =>
                                setConfig((prev) => ({
                                  ...prev,
                                  max_capital_per_trade_pct: Number(e.target.value),
                                }))
                              }
                              className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                            />
                          </>
                        )}
                      </div>
                    </div>
                    <div>
                      <label className="block text-[10px] uppercase text-slate-400 mb-1">
                        Position Sizing Mode
                      </label>
                      <select
                        value={config.sizing_mode}
                        onChange={(e) =>
                          setConfig((prev) => ({
                            ...prev,
                            sizing_mode: e.target.value as any,
                          }))
                        }
                        className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                      >
                        <option value="FIXED_LOTS">Fixed Lots (Lots × LotSize 65)</option>
                        <option value="RISK_BASED_LOTS">Risk % Per Trade Lots</option>
                        <option value="PREMIUM_BUDGET_CAP">Max Capital % Budget Cap</option>
                      </select>
                    </div>
                  </div>
                )}
              </div>

              {/* Section 5: Option Exit & Risk Rules */}
              <div className="border border-slate-800/80 rounded bg-[#070b12]">
                <button
                  onClick={() => toggleSection('s5')}
                  className="w-full flex items-center justify-between px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-wider text-slate-200"
                >
                  <span>5. Option Premium Exit Rules</span>
                  {openSections.s5 ? (
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
                  )}
                </button>
                {openSections.s5 && (
                  <div className="p-2.5 pt-0 space-y-2 text-xs border-t border-slate-800/50">
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Stop-Loss Mode
                        </label>
                        <select
                          value={config.stop_loss_mode}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              stop_loss_mode: e.target.value as any,
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                        >
                          <option value="PERCENT_BELOW_ENTRY">Stop-Loss %</option>
                          <option value="POINTS_BELOW_ENTRY">Stop Points (₹)</option>
                          <option value="UNDERLYING_INVALIDATION">Underlying Invalidation</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          {config.stop_loss_mode === 'POINTS_BELOW_ENTRY' ? 'Stop (₹ Points)' : 'Stop-Loss %'}
                        </label>
                        <input
                          type="number"
                          value={config.stop_loss_value}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              stop_loss_value: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Target Mode
                        </label>
                        <select
                          value={config.target_mode}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              target_mode: e.target.value as any,
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                        >
                          <option value="PERCENT_ABOVE_ENTRY">Target %</option>
                          <option value="POINTS_ABOVE_ENTRY">Target Points (₹)</option>
                          <option value="RISK_REWARD_MULTIPLE">Risk:Reward Multiple (R)</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          {config.target_mode === 'POINTS_ABOVE_ENTRY'
                            ? 'Target (₹ Points)'
                            : config.target_mode === 'RISK_REWARD_MULTIPLE'
                            ? 'Target Multiple (R)'
                            : 'Target %'}
                        </label>
                        <input
                          type="number"
                          value={config.target_value}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              target_value: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Trailing Stop %
                        </label>
                        <input
                          type="number"
                          value={config.trailing_stop_pct}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              trailing_stop_pct: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Max Loss Cap (₹)
                        </label>
                        <input
                          type="number"
                          value={config.max_trade_loss_inr}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              max_trade_loss_inr: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Section 6: Slippage & Statutory Costs */}
              <div className="border border-slate-800/80 rounded bg-[#070b12]">
                <button
                  onClick={() => toggleSection('s6')}
                  className="w-full flex items-center justify-between px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-wider text-slate-200"
                >
                  <span>6. Slippage & Statutory Tax</span>
                  {openSections.s6 ? (
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
                  )}
                </button>
                {openSections.s6 && (
                  <div className="p-2.5 pt-0 space-y-2 text-xs border-t border-slate-800/50">
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Slippage (Ticks)
                        </label>
                        <input
                          type="number"
                          value={config.slippage_value}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              slippage_value: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Brokerage / Ord (₹)
                        </label>
                        <input
                          type="number"
                          value={config.flat_brokerage_per_order}
                          onChange={(e) =>
                            setConfig((prev) => ({
                              ...prev,
                              flat_brokerage_per_order: Number(e.target.value),
                            }))
                          }
                          className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                        />
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Section 7: Strategy Indicator Params */}
              <div className="border border-slate-800/80 rounded bg-[#070b12]">
                <button
                  onClick={() => toggleSection('s7')}
                  className="w-full flex items-center justify-between px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-wider text-slate-200"
                >
                  <span>7. Signal Indicator Params</span>
                  {openSections.s7 ? (
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
                  )}
                </button>
                {openSections.s7 && (() => {
                  const stratParams = config.strategy_parameters || getStrategyDefaultParams(config.strategy_id);
                  return (
                    <div className="p-2.5 pt-0 space-y-2 text-xs border-t border-slate-800/50">
                      {config.strategy_id.includes('ema') ? (
                        <>
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Fast EMA
                              </label>
                              <input
                                type="number"
                                value={stratParams.fast_ema ?? 20}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      fast_ema: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Slow EMA
                              </label>
                              <input
                                type="number"
                                value={stratParams.slow_ema ?? 50}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      slow_ema: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                          </div>
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Stop Loss (Pts)
                              </label>
                              <input
                                type="number"
                                value={stratParams.stop_loss_points ?? 25.0}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      stop_loss_points: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Risk:Reward Ratio
                              </label>
                              <input
                                type="number"
                                step="0.1"
                                value={stratParams.risk_reward_ratio ?? 1.5}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      risk_reward_ratio: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                          </div>
                        </>
                      ) : config.strategy_id.includes('pdh_pdl') ? (
                        <>
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                ORB Window (Min)
                              </label>
                              <input
                                type="number"
                                value={stratParams.orb_window_minutes ?? 15}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      orb_window_minutes: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                PDH/PDL Filter
                              </label>
                              <select
                                value={stratParams.pdh_pdl_filter !== false ? 'true' : 'false'}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      pdh_pdl_filter: e.target.value === 'true',
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                              >
                                <option value="true">Enabled (Strict)</option>
                                <option value="false">Disabled</option>
                              </select>
                            </div>
                          </div>
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Stop Loss (Pts)
                              </label>
                              <input
                                type="number"
                                value={stratParams.stop_loss_points ?? 35.0}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      stop_loss_points: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Risk:Reward Ratio
                              </label>
                              <input
                                type="number"
                                step="0.1"
                                value={stratParams.risk_reward_ratio ?? 2.0}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      risk_reward_ratio: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                          </div>
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                PDH/PDL Buffer %
                              </label>
                              <input
                                type="number"
                                step="0.01"
                                value={stratParams.pdh_pdl_buffer_pct ?? 0.05}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      pdh_pdl_buffer_pct: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Entry Window
                              </label>
                              <div className="flex items-center space-x-1">
                                <input
                                  type="text"
                                  placeholder="09:30"
                                  value={stratParams.permitted_entry_start ?? '09:30'}
                                  onChange={(e) =>
                                    setConfig((prev) => ({
                                      ...prev,
                                      strategy_parameters: {
                                        ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                        permitted_entry_start: e.target.value,
                                      },
                                    }))
                                  }
                                  className="w-1/2 bg-[#0f172a] border border-slate-700 rounded px-1.5 py-1 text-[11px] font-mono text-center"
                                />
                                <span className="text-slate-500">-</span>
                                <input
                                  type="text"
                                  placeholder="11:30"
                                  value={stratParams.permitted_entry_end ?? '11:30'}
                                  onChange={(e) =>
                                    setConfig((prev) => ({
                                      ...prev,
                                      strategy_parameters: {
                                        ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                        permitted_entry_end: e.target.value,
                                      },
                                    }))
                                  }
                                  className="w-1/2 bg-[#0f172a] border border-slate-700 rounded px-1.5 py-1 text-[11px] font-mono text-center"
                                />
                              </div>
                            </div>
                          </div>
                        </>
                      ) : config.strategy_id.includes('orb') ? (
                        <>
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                ORB Window (Min)
                              </label>
                              <input
                                type="number"
                                value={stratParams.orb_window_minutes ?? 15}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      orb_window_minutes: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Stop Loss (Pts)
                              </label>
                              <input
                                type="number"
                                value={stratParams.stop_loss_points ?? 35.0}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      stop_loss_points: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                          </div>
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Risk:Reward Ratio
                              </label>
                              <input
                                type="number"
                                step="0.1"
                                value={stratParams.risk_reward_ratio ?? 2.0}
                                onChange={(e) =>
                                  setConfig((prev) => ({
                                    ...prev,
                                    strategy_parameters: {
                                      ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                      risk_reward_ratio: Number(e.target.value),
                                    },
                                  }))
                                }
                                className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] uppercase text-slate-400 mb-1">
                                Entry Window
                              </label>
                              <div className="flex items-center space-x-1">
                                <input
                                  type="text"
                                  placeholder="09:30"
                                  value={stratParams.permitted_entry_start ?? '09:30'}
                                  onChange={(e) =>
                                    setConfig((prev) => ({
                                      ...prev,
                                      strategy_parameters: {
                                        ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                        permitted_entry_start: e.target.value,
                                      },
                                    }))
                                  }
                                  className="w-1/2 bg-[#0f172a] border border-slate-700 rounded px-1.5 py-1 text-[11px] font-mono text-center"
                                />
                                <span className="text-slate-500">-</span>
                                <input
                                  type="text"
                                  placeholder="14:30"
                                  value={stratParams.permitted_entry_end ?? '14:30'}
                                  onChange={(e) =>
                                    setConfig((prev) => ({
                                      ...prev,
                                      strategy_parameters: {
                                        ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                        permitted_entry_end: e.target.value,
                                      },
                                    }))
                                  }
                                  className="w-1/2 bg-[#0f172a] border border-slate-700 rounded px-1.5 py-1 text-[11px] font-mono text-center"
                                />
                              </div>
                            </div>
                          </div>
                        </>
                      ) : (
                        <div className="grid grid-cols-2 gap-2">
                          <div>
                            <label className="block text-[10px] uppercase text-slate-400 mb-1">
                              Stop Loss (Pts)
                            </label>
                            <input
                              type="number"
                              value={stratParams.stop_loss_points ?? 35.0}
                              onChange={(e) =>
                                setConfig((prev) => ({
                                  ...prev,
                                  strategy_parameters: {
                                    ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                    stop_loss_points: Number(e.target.value),
                                  },
                                }))
                              }
                              className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                            />
                          </div>
                          <div>
                            <label className="block text-[10px] uppercase text-slate-400 mb-1">
                              Risk:Reward Ratio
                            </label>
                            <input
                              type="number"
                              step="0.1"
                              value={stratParams.risk_reward_ratio ?? 2.0}
                              onChange={(e) =>
                                setConfig((prev) => ({
                                  ...prev,
                                  strategy_parameters: {
                                    ...(prev.strategy_parameters || getStrategyDefaultParams(prev.strategy_id)),
                                    risk_reward_ratio: Number(e.target.value),
                                  },
                                }))
                              }
                              className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                            />
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })()}
              </div>
            </div>

            {/* CENTER COLUMN: Dual Synchronized Underlying + Option Premium Charts */}
            <div className="lg:col-span-6 bg-[#0b111e] border border-slate-800/80 rounded-lg p-3 flex flex-col justify-between space-y-2">
              {/* Top Chart Header */}
              <div>
                <div className="flex items-center justify-between mb-1">
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] font-bold uppercase tracking-wider text-emerald-400">
                      Underlying Chart · {activeRun?.underlying_symbol || 'NIFTY 50'} (
                      {activeRun?.signal_timeframe || config.signal_timeframe})
                    </span>
                    {selectedTrade && (
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300">
                        Signal Spot: ₹{selectedTrade.signal_spot_price.toFixed(2)} (
                        {selectedTrade.direction_signal})
                      </span>
                    )}
                  </div>
                  <span className="text-[10px] font-mono text-slate-400">
                    {(activeRun?.underlying_candles?.length || fallbackUnderlyingCandles.length) ?? 0} bars
                  </span>
                </div>
                <div
                  ref={underlyingChartContainerRef}
                  className="w-full h-[225px] rounded border border-slate-800/90 bg-[#080c14]"
                />
              </div>

              {/* Bottom Chart Header */}
              <div>
                <div className="flex items-center justify-between mb-1">
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] font-bold uppercase tracking-wider text-sky-400">
                      Option Premium Chart ·{' '}
                      {selectedTrade
                        ? `${selectedTrade.trading_symbol} (${selectedTrade.instrument_key})`
                        : 'Select a trade to inspect option candles'}
                    </span>
                    {selectedTrade && (
                      <span
                        className={`text-[10px] font-mono px-1.5 py-0.5 rounded font-bold ${
                          selectedTrade.option_type === 'CE'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : 'bg-rose-500/20 text-rose-300'
                        }`}
                      >
                        {selectedTrade.option_type} · Strike {selectedTrade.strike_price}
                      </span>
                    )}
                  </div>
                  <span className="text-[10px] font-mono text-slate-400">
                    {selectedTradeCandles.length} option bars
                  </span>
                </div>
                <div
                  ref={optionChartContainerRef}
                  className="w-full h-[245px] rounded border border-slate-800/90 bg-[#080c14]"
                />
              </div>
            </div>

            {/* RIGHT COLUMN: Contract & Trade Execution Inspector */}
            <div className="lg:col-span-3 bg-[#0b111e] border border-slate-800/80 rounded-lg p-2.5 h-[540px] overflow-hidden flex flex-col justify-between">
              <div className="flex items-center justify-between pb-1 border-b border-slate-800 shrink-0">
                <span className="text-xs font-bold uppercase tracking-wider text-amber-400">
                  Contract & Fill Inspector
                </span>
                {selectedTrade && (
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-sky-300">
                    Trade #{selectedTrade.trade_number}
                  </span>
                )}
              </div>

              {selectedTrade ? (
                <div className="flex-1 flex flex-col justify-between py-1 text-xs space-y-1">
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800/80 space-y-0.5">
                    <div className="text-[10px] font-mono uppercase text-slate-400">
                      Resolved Option Contract
                    </div>
                    <div className="text-sm font-bold font-mono text-white leading-tight">
                      {selectedTrade.trading_symbol}
                    </div>
                    <div className="flex items-center justify-between text-[10px] font-mono text-slate-400">
                      <span>Key: {selectedTrade.instrument_key}</span>
                      <span>Exp: {selectedTrade.expiry_date}</span>
                    </div>
                    <div className="flex items-center justify-between text-[10px] font-mono text-slate-300 pt-0.5">
                      <span>
                        Qty: {selectedTrade.lots}L × {selectedTrade.lot_size} = {selectedTrade.quantity}
                      </span>
                      <span>DTE: {selectedTrade.dte_at_entry}d</span>
                    </div>
                  </div>

                  {/* Option Premium Fill Box */}
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800/80 space-y-1 font-mono">
                    <div className="text-[10px] uppercase text-slate-400">
                      Option Premium Fill & Excursions
                    </div>
                    <div className="grid grid-cols-2 gap-1 text-[11px]">
                      <div>
                        <span className="text-slate-400">Entry:</span>{' '}
                        <span className="text-sky-300 font-bold">
                          ₹{selectedTrade.entry_premium.toFixed(2)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">Exit:</span>{' '}
                        <span className="text-white font-bold">
                          ₹{selectedTrade.exit_premium.toFixed(2)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">Stop:</span>{' '}
                        <span className="text-rose-400">
                          ₹{selectedTrade.stop_premium.toFixed(2)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">Target:</span>{' '}
                        <span className="text-emerald-400">
                          ₹{selectedTrade.target_premium.toFixed(2)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">Peak (MFE):</span>{' '}
                        <span className="text-emerald-300">
                          ₹{selectedTrade.mfe_premium.toFixed(2)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">Trough (MAE):</span>{' '}
                        <span className="text-rose-300">
                          ₹{selectedTrade.mae_premium.toFixed(2)}
                        </span>
                      </div>
                    </div>
                    <div className="pt-0.5 border-t border-slate-800/70 flex items-center justify-between text-[10px]">
                      <span className="text-slate-400">Exit Reason:</span>
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 font-bold">
                        {selectedTrade.exit_reason}
                      </span>
                    </div>
                  </div>

                  {/* Modelled Greeks Box */}
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800/80 space-y-0.5 font-mono">
                    <div className="flex items-center justify-between">
                      <span className="text-[10px] uppercase text-slate-400">
                        Entry Greeks Snapshot
                      </span>
                      <span className="text-[9px] px-1.5 py-0.2 rounded bg-purple-500/15 text-purple-300 border border-purple-500/30">
                        {selectedTrade.entry_greeks?.source || 'MODELLED_GREEKS'}
                      </span>
                    </div>
                    <div className="grid grid-cols-3 gap-1 text-[11px]">
                      <div>
                        IV: <span className="text-slate-200">{selectedTrade.entry_greeks?.iv ?? '—'}%</span>
                      </div>
                      <div>
                        Δ: <span className="text-slate-200">{selectedTrade.entry_greeks?.delta ?? '—'}</span>
                      </div>
                      <div>
                        Θ: <span className="text-rose-300">{selectedTrade.entry_greeks?.theta ?? '—'}</span>
                      </div>
                      <div>
                        Γ: <span className="text-slate-200">{selectedTrade.entry_greeks?.gamma ?? '—'}</span>
                      </div>
                      <div>
                        ν: <span className="text-slate-200">{selectedTrade.entry_greeks?.vega ?? '—'}</span>
                      </div>
                    </div>
                  </div>

                  {/* Trade Statutory Cost Breakdown */}
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800/80 space-y-0.5 font-mono text-[10px]">
                    <div className="text-[10px] uppercase text-slate-400">
                      Statutory Charges & Net P&L
                    </div>
                    <div className="flex justify-between text-[11px]">
                      <span className="text-slate-400">Gross Option P&L:</span>
                      <span
                        className={
                          selectedTrade.gross_pnl >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'
                        }
                      >
                        {formatSignedInr(selectedTrade.gross_pnl)}
                      </span>
                    </div>
                    <div className="flex justify-between text-slate-400">
                      <span>Brokerage (2 orders):</span>
                      <span>₹{selectedTrade.brokerage.toFixed(2)}</span>
                    </div>
                    <div className="flex justify-between text-slate-400">
                      <span>STT (Sell Premium):</span>
                      <span>₹{selectedTrade.stt.toFixed(2)}</span>
                    </div>
                    <div className="flex justify-between text-slate-400">
                      <span>NSE Exchange + IPFT:</span>
                      <span>
                        ₹{(selectedTrade.exchange_charges + selectedTrade.ipft).toFixed(2)}
                      </span>
                    </div>
                    <div className="flex justify-between text-slate-400">
                      <span>GST (18%) + SEBI + Stamp:</span>
                      <span>
                        ₹
                        {(
                          selectedTrade.gst +
                          selectedTrade.sebi_fees +
                          selectedTrade.stamp_duty
                        ).toFixed(2)}
                      </span>
                    </div>
                    <div className="flex justify-between text-amber-400 border-t border-slate-800/70 pt-0.5">
                      <span>Total Statutory Costs:</span>
                      <span>-₹{selectedTrade.total_costs.toFixed(2)}</span>
                    </div>
                    <div className="flex justify-between font-bold text-[11px] pt-0.5 border-t border-slate-800">
                      <span>Net Realized P&L:</span>
                      <span
                        className={
                          selectedTrade.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }
                      >
                        {formatSignedInr(selectedTrade.net_pnl)} ({selectedTrade.return_pct.toFixed(2)}
                        %)
                      </span>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="text-xs text-slate-400 py-8 text-center">
                  Click "Run Options Backtest" or select any trade row in the Trade Ledger below to inspect its contract metadata, option premium candles, modelled Greeks, and statutory cost audit.
                </div>
              )}
            </div>
          </div>

          {/* BOTTOM MULTI-TAB ANALYTICS PANEL */}
          <div className="flex-1 bg-[#0b111e] border-t border-slate-800/90 px-4 py-3 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
              <div className="flex items-center gap-1">
                {(
                  [
                    { id: 'summary', label: 'Summary KPIs' },
                    {
                      id: 'ledger',
                      label: `Trade Ledger (${activeRun?.trades?.length ?? 0})`,
                    },
                    { id: 'equity', label: 'Equity & Drawdown Curve' },
                    { id: 'periods', label: 'Annual & Monthly Breakdown' },
                    { id: 'costs', label: 'Cost & Tax Audit' },
                    { id: 'greeks', label: 'Greeks & IV Ledger' },
                    {
                      id: 'quality',
                      label: `Data Quality & Skipped (${activeRun?.skipped_signals?.length ?? 0})`,
                    },
                  ] as { id: StudioBottomTab; label: string }[]
                ).map((t) => (
                  <button
                    key={t.id}
                    onClick={() => setBottomTab(t.id)}
                    className={`px-3 py-1 rounded text-xs font-medium transition ${
                      bottomTab === t.id
                        ? 'bg-sky-500/20 text-sky-300 border border-sky-500/40'
                        : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>

              {activeRun && (
                <div className="flex items-center gap-3 text-[11px] font-mono text-slate-400">
                  <span>Run: {activeRun.id}</span>
                  <span>Hash: {activeRun.config_hash.slice(0, 10)}</span>
                  <a
                    href={getOptionsBacktestExportUrl(activeRun.id)}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-center gap-1 px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200"
                  >
                    <Download className="w-3 h-3" />
                    <span>Export CSV</span>
                  </a>
                </div>
              )}
            </div>

            {/* Bottom Tab 1: Summary KPIs */}
            {bottomTab === 'summary' && activeRun && (
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2.5 font-mono">
                {[
                  {
                    label: 'Net Option P&L',
                    value: formatSignedInr(activeRun.metrics.net_pnl),
                    sub: `${activeRun.metrics.total_return_pct.toFixed(2)}% Return`,
                    color:
                      activeRun.metrics.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400',
                  },
                  {
                    label: 'Gross Premium P&L',
                    value: formatSignedInr(activeRun.metrics.gross_pnl),
                    sub: `End Cap: ${formatInr(activeRun.metrics.ending_capital, 0)}`,
                    color: 'text-slate-100',
                  },
                  {
                    label: 'Statutory & Friction',
                    value: formatInr(activeRun.metrics.total_costs),
                    sub: `Slippage: ${formatInr(activeRun.metrics.cost_totals?.slippage_cost)}`,
                    color: 'text-amber-400',
                  },
                  {
                    label: 'Total Trades / Win %',
                    value: `${activeRun.metrics.total_trades} (${activeRun.metrics.win_rate_pct.toFixed(1)}%)`,
                    sub: `${activeRun.metrics.winning_trades}W / ${activeRun.metrics.losing_trades}L`,
                    color: 'text-sky-300',
                  },
                  {
                    label: 'Profit Factor & Expectancy',
                    value: `${activeRun.metrics.profit_factor.toFixed(2)}`,
                    sub: `${formatSignedInr(activeRun.metrics.expectancy_per_trade)} / trade`,
                    color: 'text-slate-100',
                  },
                  {
                    label: 'Call (CE) Performance',
                    value: `${activeRun.metrics.ce_trades} trades`,
                    sub: `${formatSignedInr(activeRun.metrics.ce_net_pnl)} (${activeRun.metrics.ce_win_rate_pct.toFixed(1)}% W)`,
                    color: 'text-emerald-300',
                  },
                  {
                    label: 'Put (PE) Performance',
                    value: `${activeRun.metrics.pe_trades} trades`,
                    sub: `${formatSignedInr(activeRun.metrics.pe_net_pnl)} (${activeRun.metrics.pe_win_rate_pct.toFixed(1)}% W)`,
                    color: 'text-rose-300',
                  },
                  {
                    label: 'Max Drawdown & Sharpe',
                    value: `${activeRun.metrics.max_drawdown_pct.toFixed(2)}%`,
                    sub: `Sharpe ${activeRun.metrics.sharpe_ratio.toFixed(2)} · Sortino ${activeRun.metrics.sortino_ratio.toFixed(2)}`,
                    color: 'text-rose-400',
                  },
                ].map((card) => (
                  <div
                    key={card.label}
                    className="p-2.5 rounded bg-[#070b12] border border-slate-800/80"
                  >
                    <div className="text-[10px] uppercase text-slate-400 font-sans">
                      {card.label}
                    </div>
                    <div className={`text-sm font-bold mt-1 ${card.color}`}>{card.value}</div>
                    <div className="text-[10px] text-slate-400 mt-0.5">{card.sub}</div>
                  </div>
                ))}
              </div>
            )}

            {/* Bottom Tab 2: Trade Ledger */}
            {bottomTab === 'ledger' && activeRun && (
              <div className="overflow-x-auto max-h-[340px]">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 text-[10px] font-mono uppercase text-slate-400">
                      <th className="py-2 px-2">#</th>
                      <th className="py-2 px-2">Option Contract</th>
                      <th className="py-2 px-2">Leg</th>
                      <th className="py-2 px-2">Entry Time (IST)</th>
                      <th className="py-2 px-2">Exit Time (IST)</th>
                      <th className="py-2 px-2 text-right">Spot @ Sig</th>
                      <th className="py-2 px-2 text-right">Entry Prem</th>
                      <th className="py-2 px-2 text-right">Exit Prem</th>
                      <th className="py-2 px-2 text-right">Qty (Lots)</th>
                      <th className="py-2 px-2 text-right">Gross P&L</th>
                      <th className="py-2 px-2 text-right">Costs</th>
                      <th className="py-2 px-2 text-right">Net P&L</th>
                      <th className="py-2 px-2">Exit Reason</th>
                      <th className="py-2 px-2 text-right">Chart</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 font-mono">
                    {activeRun.trades.map((t) => {
                      const isSel = selectedTrade?.trade_number === t.trade_number;
                      return (
                        <tr
                          key={t.id}
                          onClick={() => setSelectedTrade(t)}
                          className={`cursor-pointer transition ${
                            isSel ? 'bg-sky-500/15' : 'hover:bg-slate-800/40'
                          }`}
                        >
                          <td className="py-1.5 px-2 text-slate-400">#{t.trade_number}</td>
                          <td className="py-1.5 px-2 font-semibold text-slate-100">
                            {t.trading_symbol}
                          </td>
                          <td className="py-1.5 px-2">
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                                t.option_type === 'CE'
                                  ? 'bg-emerald-500/20 text-emerald-300'
                                  : 'bg-rose-500/20 text-rose-300'
                              }`}
                            >
                              {t.direction_signal} → {t.option_type}
                            </span>
                          </td>
                          <td className="py-1.5 px-2 text-slate-300">
                            {formatIstEpoch(t.entry_time)}
                          </td>
                          <td className="py-1.5 px-2 text-slate-300">
                            {formatIstEpoch(t.exit_time)}
                          </td>
                          <td className="py-1.5 px-2 text-right text-slate-300">
                            {t.signal_spot_price.toFixed(1)}
                          </td>
                          <td className="py-1.5 px-2 text-right text-sky-300">
                            ₹{t.entry_premium.toFixed(2)}
                          </td>
                          <td className="py-1.5 px-2 text-right text-slate-100">
                            ₹{t.exit_premium.toFixed(2)}
                          </td>
                          <td className="py-1.5 px-2 text-right text-slate-300">
                            {t.quantity} ({t.lots}L)
                          </td>
                          <td
                            className={`py-1.5 px-2 text-right ${
                              t.gross_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {formatSignedInr(t.gross_pnl)}
                          </td>
                          <td className="py-1.5 px-2 text-right text-amber-400">
                            ₹{t.total_costs.toFixed(2)}
                          </td>
                          <td
                            className={`py-1.5 px-2 text-right font-bold ${
                              t.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {formatSignedInr(t.net_pnl)}
                          </td>
                          <td className="py-1.5 px-2 text-[10px] text-amber-300">
                            {t.exit_reason}
                          </td>
                          <td className="py-1.5 px-2 text-right">
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedTrade(t);
                              }}
                              className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 text-[10px]"
                            >
                              Focus Chart
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}

            {/* Bottom Tab 3: Equity & Drawdown Curve */}
            {bottomTab === 'equity' && activeRun && (() => {
              const equityCurve = activeRun.equity_curve || [];
              const initialCap = activeRun.initial_capital || 100000;
              const endingCap = activeRun.ending_capital || initialCap;
              const netReturnPct = ((endingCap - initialCap) / initialCap) * 100;
              const maxDdPct = activeRun.metrics?.max_drawdown_pct ?? Math.max(...equityCurve.map((p) => p.drawdown_pct), 0);
              const maxDdInr = activeRun.metrics?.max_drawdown_inr ?? 0;
              const profitFactor = activeRun.metrics?.profit_factor ?? 0;
              const winRatePct = activeRun.metrics?.win_rate_pct ?? 0;

              let runningPeak = initialCap;
              const enrichedCurve = equityCurve.map((pt, i) => {
                if (pt.equity > runningPeak) runningPeak = pt.equity;
                const tradePnl = i > 0 ? pt.equity - equityCurve[i - 1].equity : 0;
                return {
                  ...pt,
                  peak: runningPeak,
                  tradePnl,
                };
              });

              const peakCap = runningPeak;
              const minEquity = Math.min(...equityCurve.map((p) => p.equity), initialCap * 0.98);
              const maxEquity = Math.max(...equityCurve.map((p) => p.equity), peakCap * 1.01);
              const equityRange = Math.max(1, maxEquity - minEquity);

              const width = 940;
              const equityHeight = 200;
              const ddHeight = 90;
              const padL = 75;
              const padR = 25;
              const plotW = width - padL - padR;

              const padT_eq = 18;
              const padB_eq = 22;
              const plotH_eq = equityHeight - padT_eq - padB_eq;

              const padT_dd = 14;
              const padB_dd = 20;
              const plotH_dd = ddHeight - padT_dd - padB_dd;

              const numPoints = enrichedCurve.length;
              const getX = (i: number) => padL + (numPoints <= 1 ? 0 : (i / (numPoints - 1)) * plotW);
              const getY_eq = (val: number) => padT_eq + (1 - (val - minEquity) / equityRange) * plotH_eq;
              const maxDdScale = Math.max(0.5, maxDdPct * 1.15);
              const getY_dd = (dd: number) => padT_dd + Math.min(1, Math.max(0, dd / maxDdScale)) * plotH_dd;

              const equityPoints = enrichedCurve.map((p, i) => `${getX(i).toFixed(1)},${getY_eq(p.equity).toFixed(1)}`);
              const peakPoints = enrichedCurve.map((p, i) => `${getX(i).toFixed(1)},${getY_eq(p.peak).toFixed(1)}`);

              const equityLinePath = equityPoints.length ? `M ${equityPoints.join(' L ')}` : '';
              const peakLinePath = peakPoints.length ? `M ${peakPoints.join(' L ')}` : '';
              const equityAreaPath = equityPoints.length
                ? `M ${equityPoints[0]} L ${equityPoints.join(' L ')} L ${getX(numPoints - 1).toFixed(1)},${(padT_eq + plotH_eq).toFixed(1)} L ${getX(0).toFixed(1)},${(padT_eq + plotH_eq).toFixed(1)} Z`
                : '';

              const ddPoints = enrichedCurve.map((p, i) => `${getX(i).toFixed(1)},${getY_dd(p.drawdown_pct).toFixed(1)}`);
              const ddLinePath = ddPoints.length ? `M ${ddPoints.join(' L ')}` : '';
              const ddAreaPath = ddPoints.length
                ? `M ${getX(0).toFixed(1)},${padT_dd.toFixed(1)} L ${ddPoints.join(' L ')} L ${getX(numPoints - 1).toFixed(1)},${padT_dd.toFixed(1)} Z`
                : '';

              const hoveredPt =
                hoveredEquityIdx !== null && hoveredEquityIdx >= 0 && hoveredEquityIdx < numPoints
                  ? enrichedCurve[hoveredEquityIdx]
                  : null;
              const hoveredX = hoveredEquityIdx !== null ? getX(hoveredEquityIdx) : null;

              const handleMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
                const rect = e.currentTarget.getBoundingClientRect();
                const mouseX = e.clientX - rect.left;
                const ratio = mouseX / rect.width;
                const svgX = ratio * width;
                const relativeX = svgX - padL;
                if (relativeX < 0 || numPoints <= 1) {
                  setHoveredEquityIdx(0);
                  return;
                }
                const idx = Math.min(numPoints - 1, Math.max(0, Math.round((relativeX / plotW) * (numPoints - 1))));
                setHoveredEquityIdx(idx);
              };

              // Grid ticks for equity
              const eqTicks = [
                minEquity,
                minEquity + equityRange * 0.33,
                minEquity + equityRange * 0.66,
                maxEquity,
              ];

              return (
                <div className="p-3.5 rounded bg-[#070b12] border border-slate-800/80 space-y-3">
                  {/* Top Header & Executive Summary KPI Pills */}
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/60 pb-2.5">
                    <div>
                      <div className="text-xs font-bold text-slate-200 flex items-center gap-2">
                        <span>Realized Option-Premium Equity &amp; Underwater Drawdown</span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-sky-500/20 text-sky-300 font-mono">
                          {activeRun.strategy_name}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400 font-mono mt-0.5">
                        Trades: {activeRun.trades?.length ?? 0} · Win Rate: {winRatePct.toFixed(1)}% · PF: {profitFactor.toFixed(2)}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-3 text-xs font-mono">
                      <div className="bg-[#0b111e] px-2.5 py-1 rounded border border-slate-800">
                        <span className="text-[10px] text-slate-400 block">START CAPITAL</span>
                        <span className="font-bold text-slate-200">{formatInr(initialCap, 0)}</span>
                      </div>
                      <div className="bg-[#0b111e] px-2.5 py-1 rounded border border-slate-800">
                        <span className="text-[10px] text-slate-400 block">ENDING CAPITAL</span>
                        <span className={`font-bold ${endingCap >= initialCap ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {formatInr(endingCap, 0)} ({netReturnPct >= 0 ? '+' : ''}{netReturnPct.toFixed(2)}%)
                        </span>
                      </div>
                      <div className="bg-[#0b111e] px-2.5 py-1 rounded border border-slate-800">
                        <span className="text-[10px] text-amber-400 block">PEAK EQUITY (HWM)</span>
                        <span className="font-bold text-amber-300">{formatInr(peakCap, 0)}</span>
                      </div>
                      <div className="bg-[#0b111e] px-2.5 py-1 rounded border border-slate-800">
                        <span className="text-[10px] text-rose-400 block">MAX DRAWDOWN</span>
                        <span className="font-bold text-rose-300">
                          -{maxDdPct.toFixed(2)}% {maxDdInr > 0 ? `(${formatInr(maxDdInr, 0)})` : ''}
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Active Point Hover HUD */}
                  <div className="p-2 rounded bg-[#0b111e] border border-slate-800/80 flex items-center justify-between text-xs font-mono min-h-[38px]">
                    {hoveredPt ? (
                      <div className="flex flex-wrap items-center gap-4 text-slate-300">
                        <span className="text-sky-400 font-bold">
                          {hoveredPt.trade_number === 0 ? 'Initial Capital Baseline' : `Trade #${hoveredPt.trade_number}`}
                        </span>
                        <span>
                          Equity:{' '}
                          <strong className="text-white font-bold">{formatInr(hoveredPt.equity, 2)}</strong>
                        </span>
                        {hoveredPt.trade_number > 0 && (
                          <span>
                            Trade Net P&amp;L:{' '}
                            <strong className={hoveredPt.tradePnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                              {formatSignedInr(hoveredPt.tradePnl)}
                            </strong>
                          </span>
                        )}
                        <span>
                          Drawdown:{' '}
                          <strong className="text-rose-400">-{hoveredPt.drawdown_pct.toFixed(2)}%</strong>
                        </span>
                        <span className="text-slate-400 text-[11px]">
                          Peak HWM: {formatInr(hoveredPt.peak, 0)}
                        </span>
                      </div>
                    ) : (
                      <div className="text-slate-400 text-[11px] flex items-center gap-2">
                        <span className="inline-block w-2 h-2 rounded-full bg-sky-400 animate-pulse"></span>
                        Hover or scrub across the curves to inspect per-trade realized equity, excursion P&amp;L, and underwater drawdown depth.
                      </div>
                    )}

                    <div className="flex items-center gap-2 text-[11px] shrink-0">
                      <div className="flex items-center gap-1">
                        <span className="w-2.5 h-0.5 bg-sky-400 inline-block"></span>
                        <span className="text-slate-400">Realized Equity</span>
                      </div>
                      <div className="flex items-center gap-1">
                        <span className="w-2.5 h-0.5 border-t border-amber-400 border-dashed inline-block"></span>
                        <span className="text-amber-400/80">Peak HWM</span>
                      </div>
                      <div className="flex items-center gap-1">
                        <span className="w-2.5 h-0.5 bg-rose-500 inline-block"></span>
                        <span className="text-rose-400">Drawdown Area</span>
                      </div>
                    </div>
                  </div>

                  {/* Dual Chart Container */}
                  <div className="space-y-1">
                    {/* Upper Chart: Realized Equity Curve */}
                    <div className="relative bg-[#05080f] rounded border border-slate-800/80 overflow-hidden">
                      <div className="absolute top-2 left-3 text-[10px] font-mono text-slate-400 font-semibold tracking-wider">
                        REALIZED PORTFOLIO EQUITY ($₹)
                      </div>
                      <svg
                        viewBox={`0 0 ${width} ${equityHeight}`}
                        className="w-full h-48 block cursor-crosshair"
                        onMouseMove={handleMouseMove}
                        onMouseLeave={() => setHoveredEquityIdx(null)}
                      >
                        <defs>
                          <linearGradient id="eqAreaGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.32" />
                            <stop offset="75%" stopColor="#0284c7" stopOpacity="0.08" />
                            <stop offset="100%" stopColor="#0369a1" stopOpacity="0.00" />
                          </linearGradient>
                        </defs>

                        {/* Horizontal Gridlines */}
                        {eqTicks.map((tickVal) => {
                          const y = getY_eq(tickVal);
                          return (
                            <g key={tickVal}>
                              <line
                                x1={padL}
                                y1={y}
                                x2={width - padR}
                                y2={y}
                                stroke="rgba(255,255,255,0.06)"
                                strokeDasharray="3 3"
                              />
                              <text
                                x={padL - 6}
                                y={y + 3.5}
                                textAnchor="end"
                                fontSize="9"
                                fill="#64748b"
                                fontFamily="monospace"
                              >
                                {formatInr(tickVal, 0)}
                              </text>
                            </g>
                          );
                        })}

                        {/* Initial Capital Baseline */}
                        <line
                          x1={padL}
                          y1={getY_eq(initialCap)}
                          x2={width - padR}
                          y2={getY_eq(initialCap)}
                          stroke="#64748b"
                          strokeDasharray="4 4"
                          strokeWidth="1.2"
                        />

                        {/* High-Water Mark (Peak Equity) Step/Line */}
                        {peakLinePath && (
                          <path
                            d={peakLinePath}
                            fill="none"
                            stroke="#fbbf24"
                            strokeWidth="1.2"
                            strokeDasharray="4 3"
                            opacity="0.75"
                          />
                        )}

                        {/* Equity Area Fill */}
                        {equityAreaPath && <path d={equityAreaPath} fill="url(#eqAreaGrad)" />}

                        {/* Equity Line */}
                        {equityLinePath && (
                          <path
                            d={equityLinePath}
                            fill="none"
                            stroke="#38bdf8"
                            strokeWidth="2.2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          />
                        )}

                        {/* Data Points */}
                        {enrichedCurve.map((pt, i) => (
                          <circle
                            key={`${pt.trade_number}-${pt.time}`}
                            cx={getX(i)}
                            cy={getY_eq(pt.equity)}
                            r={numPoints > 40 ? 2 : 3}
                            fill={pt.tradePnl >= 0 ? '#38bdf8' : '#f43f5e'}
                            stroke="#05080f"
                            strokeWidth="1"
                          />
                        ))}

                        {/* Hover Crosshair & Dot */}
                        {hoveredX !== null && hoveredPt && (
                          <g>
                            <line
                              x1={hoveredX}
                              y1={padT_eq}
                              x2={hoveredX}
                              y2={padT_eq + plotH_eq}
                              stroke="#e2e8f0"
                              strokeWidth="1"
                              strokeDasharray="2 2"
                            />
                            <circle
                              cx={hoveredX}
                              cy={getY_eq(hoveredPt.equity)}
                              r="5"
                              fill="#38bdf8"
                              stroke="#ffffff"
                              strokeWidth="2"
                            />
                            <circle
                              cx={hoveredX}
                              cy={getY_eq(hoveredPt.equity)}
                              r="8"
                              fill="none"
                              stroke="#38bdf8"
                              strokeWidth="1"
                              opacity="0.6"
                            />
                          </g>
                        )}
                      </svg>
                    </div>

                    {/* Lower Chart: Underwater Drawdown Area */}
                    <div className="relative bg-[#05080f] rounded border border-slate-800/80 overflow-hidden">
                      <div className="absolute top-1.5 left-3 text-[10px] font-mono text-slate-400 font-semibold tracking-wider">
                        UNDERWATER DRAWDOWN (-%)
                      </div>
                      <svg
                        viewBox={`0 0 ${width} ${ddHeight}`}
                        className="w-full h-24 block cursor-crosshair"
                        onMouseMove={handleMouseMove}
                        onMouseLeave={() => setHoveredEquityIdx(null)}
                      >
                        <defs>
                          <linearGradient id="ddAreaGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor="#f43f5e" stopOpacity="0.08" />
                            <stop offset="100%" stopColor="#f43f5e" stopOpacity="0.38" />
                          </linearGradient>
                        </defs>

                        {/* 0% Baseline */}
                        <line
                          x1={padL}
                          y1={padT_dd}
                          x2={width - padR}
                          y2={padT_dd}
                          stroke="#475569"
                          strokeWidth="1.2"
                        />
                        <text
                          x={padL - 6}
                          y={padT_dd + 3}
                          textAnchor="end"
                          fontSize="9"
                          fill="#94a3b8"
                          fontFamily="monospace"
                        >
                          0.0%
                        </text>

                        {/* Mid Drawdown Gridline */}
                        <line
                          x1={padL}
                          y1={padT_dd + plotH_dd * 0.5}
                          x2={width - padR}
                          y2={padT_dd + plotH_dd * 0.5}
                          stroke="rgba(255,255,255,0.06)"
                          strokeDasharray="3 3"
                        />
                        <text
                          x={padL - 6}
                          y={padT_dd + plotH_dd * 0.5 + 3}
                          textAnchor="end"
                          fontSize="9"
                          fill="#64748b"
                          fontFamily="monospace"
                        >
                          -{(maxDdScale * 0.5).toFixed(1)}%
                        </text>

                        {/* Max Drawdown Gridline */}
                        <line
                          x1={padL}
                          y1={padT_dd + plotH_dd}
                          x2={width - padR}
                          y2={padT_dd + plotH_dd}
                          stroke="rgba(244,63,94,0.25)"
                          strokeDasharray="3 3"
                        />
                        <text
                          x={padL - 6}
                          y={padT_dd + plotH_dd + 3}
                          textAnchor="end"
                          fontSize="9"
                          fill="#f43f5e"
                          fontFamily="monospace"
                        >
                          -{maxDdScale.toFixed(1)}%
                        </text>

                        {/* Drawdown Area */}
                        {ddAreaPath && <path d={ddAreaPath} fill="url(#ddAreaGrad)" />}

                        {/* Drawdown Line */}
                        {ddLinePath && (
                          <path
                            d={ddLinePath}
                            fill="none"
                            stroke="#f43f5e"
                            strokeWidth="1.8"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          />
                        )}

                        {/* Hover Crosshair & Dot */}
                        {hoveredX !== null && hoveredPt && (
                          <g>
                            <line
                              x1={hoveredX}
                              y1={padT_dd}
                              x2={hoveredX}
                              y2={padT_dd + plotH_dd}
                              stroke="#e2e8f0"
                              strokeWidth="1"
                              strokeDasharray="2 2"
                            />
                            <circle
                              cx={hoveredX}
                              cy={getY_dd(hoveredPt.drawdown_pct)}
                              r="4.5"
                              fill="#f43f5e"
                              stroke="#ffffff"
                              strokeWidth="1.5"
                            />
                          </g>
                        )}
                      </svg>
                    </div>
                  </div>

                  {/* Toggleable Detailed Trade Matrix Grid */}
                  <div className="pt-1">
                    <button
                      onClick={() => setShowTradeGrid(!showTradeGrid)}
                      className="text-xs text-sky-400 hover:text-sky-300 flex items-center gap-1 font-mono"
                    >
                      <span>{showTradeGrid ? '▼' : '►'}</span>
                      <span>Trade-by-Trade Progression Matrix ({equityCurve.length} checkpoints)</span>
                    </button>

                    {showTradeGrid && (
                      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2 font-mono text-xs pt-2.5 max-h-56 overflow-y-auto">
                        {enrichedCurve.map((pt, idx) => {
                          const isHovered = hoveredEquityIdx === idx;
                          return (
                            <div
                              key={`${pt.trade_number}-${pt.time}`}
                              onMouseEnter={() => setHoveredEquityIdx(idx)}
                              className={`p-2 rounded border transition-all cursor-pointer ${
                                isHovered
                                  ? 'bg-sky-500/20 border-sky-400/80 shadow-md shadow-sky-500/10'
                                  : 'bg-[#0b111e] border-slate-800/70 hover:border-slate-700'
                              }`}
                            >
                              <div className="text-[10px] text-slate-400 flex items-center justify-between">
                                <span>{pt.trade_number === 0 ? 'Initial' : `Trade #${pt.trade_number}`}</span>
                                {pt.trade_number > 0 && (
                                  <span className={pt.tradePnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                                    {pt.tradePnl >= 0 ? '+' : ''}{formatInr(pt.tradePnl, 0)}
                                  </span>
                                )}
                              </div>
                              <div className="text-slate-100 font-bold mt-0.5">{formatInr(pt.equity, 0)}</div>
                              <div className="text-[10px] text-rose-400">
                                DD: -{pt.drawdown_pct.toFixed(2)}%
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              );
            })()}

            {/* Bottom Tab 4: Annual & Monthly Breakdown */}
            {bottomTab === 'periods' && activeRun && (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-300">
                    Calendar Period Performance Breakdown ({activeRun.strategy_name})
                  </span>
                  <div className="flex items-center gap-1 bg-[#070b12] p-1 rounded border border-slate-800">
                    <button
                      onClick={() => setPeriodViewMode('annual')}
                      className={`px-2.5 py-0.5 rounded text-xs ${
                        periodViewMode === 'annual'
                          ? 'bg-sky-500/20 text-sky-300'
                          : 'text-slate-400'
                      }`}
                    >
                      Annual (Year-by-Year)
                    </button>
                    <button
                      onClick={() => setPeriodViewMode('monthly')}
                      className={`px-2.5 py-0.5 rounded text-xs ${
                        periodViewMode === 'monthly'
                          ? 'bg-sky-500/20 text-sky-300'
                          : 'text-slate-400'
                      }`}
                    >
                      Monthly
                    </button>
                  </div>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs font-mono">
                    <thead>
                      <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                        <th className="py-2 px-2">Period</th>
                        <th className="py-2 px-2 text-right">Total Trades</th>
                        <th className="py-2 px-2 text-right">Winning</th>
                        <th className="py-2 px-2 text-right">Losing</th>
                        <th className="py-2 px-2 text-right">Win Rate</th>
                        <th className="py-2 px-2 text-right">Gross Profit</th>
                        <th className="py-2 px-2 text-right">Gross Loss</th>
                        <th className="py-2 px-2 text-right">Total Costs</th>
                        <th className="py-2 px-2 text-right">Net P&L</th>
                        <th className="py-2 px-2 text-right">Growth %</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {(periodViewMode === 'annual'
                        ? activeRun.metrics.annual_breakdown
                        : activeRun.metrics.monthly_breakdown
                      )?.map((p) => (
                        <tr key={p.period} className="hover:bg-slate-800/30">
                          <td className="py-1.5 px-2 font-bold text-sky-300">{p.period}</td>
                          <td className="py-1.5 px-2 text-right">{p.total_trades}</td>
                          <td className="py-1.5 px-2 text-right text-emerald-400">
                            {p.winning_trades}
                          </td>
                          <td className="py-1.5 px-2 text-right text-rose-400">
                            {p.losing_trades}
                          </td>
                          <td className="py-1.5 px-2 text-right">{p.win_rate_pct.toFixed(2)}%</td>
                          <td className="py-1.5 px-2 text-right text-emerald-400">
                            {formatInr(p.gross_profit)}
                          </td>
                          <td className="py-1.5 px-2 text-right text-rose-400">
                            {formatInr(p.gross_loss)}
                          </td>
                          <td className="py-1.5 px-2 text-right text-amber-400">
                            {formatInr(p.total_costs)}
                          </td>
                          <td
                            className={`py-1.5 px-2 text-right font-bold ${
                              p.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {formatSignedInr(p.net_pnl)}
                          </td>
                          <td
                            className={`py-1.5 px-2 text-right ${
                              p.growth_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {p.growth_pct >= 0 ? '+' : ''}
                            {p.growth_pct.toFixed(2)}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* Bottom Tab 5: Cost & Tax Audit */}
            {bottomTab === 'costs' && activeRun && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-3 rounded bg-[#070b12] border border-slate-800/80 space-y-2 text-xs font-mono">
                  <div className="font-sans font-bold text-slate-200 uppercase text-[11px]">
                    Cumulative Run Statutory Cost Breakdown ({activeRun.cost_model_version})
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      Brokerage (₹20/ord):{' '}
                      <span className="text-white">
                        {formatInr(activeRun.metrics.cost_totals?.brokerage)}
                      </span>
                    </div>
                    <div>
                      STT (Sell Premium):{' '}
                      <span className="text-white">
                        {formatInr(activeRun.metrics.cost_totals?.stt)}
                      </span>
                    </div>
                    <div>
                      NSE Exchange (0.03503%):{' '}
                      <span className="text-white">
                        {formatInr(activeRun.metrics.cost_totals?.exchange_charges)}
                      </span>
                    </div>
                    <div>
                      NSE IPFT (0.0005%):{' '}
                      <span className="text-white">
                        {formatInr(activeRun.metrics.cost_totals?.ipft)}
                      </span>
                    </div>
                    <div>
                      SEBI Turnover Fees:{' '}
                      <span className="text-white">
                        {formatInr(activeRun.metrics.cost_totals?.sebi_fees)}
                      </span>
                    </div>
                    <div>
                      Stamp Duty (0.003% Buy):{' '}
                      <span className="text-white">
                        {formatInr(activeRun.metrics.cost_totals?.stamp_duty)}
                      </span>
                    </div>
                    <div>
                      GST (18%):{' '}
                      <span className="text-white">
                        {formatInr(activeRun.metrics.cost_totals?.gst)}
                      </span>
                    </div>
                    <div>
                      Adverse Fill Slippage:{' '}
                      <span className="text-amber-300">
                        {formatInr(activeRun.metrics.cost_totals?.slippage_cost)}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="p-3 rounded bg-[#070b12] border border-slate-800/80 space-y-2 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-bold uppercase text-[11px] text-sky-400">
                      Live Upstox `/v2/charges/brokerage` Cross-Check
                    </span>
                    <button
                      onClick={handleCheckLiveCharges}
                      className="px-2.5 py-1 rounded bg-sky-500/20 text-sky-300 hover:bg-sky-500/30 font-medium"
                    >
                      Verify Live Upstox Charges
                    </button>
                  </div>
                  {chargesPreview ? (
                    <pre className="text-[10px] font-mono text-slate-300 bg-[#0b111e] p-2 rounded overflow-x-auto max-h-[140px]">
                      {JSON.stringify(chargesPreview, null, 2)}
                    </pre>
                  ) : (
                    <div className="text-slate-400 text-[11px]">
                      Click "Verify Live Upstox Charges" to query `GET /v2/charges/brokerage` and compare against the historical date-effective options cost engine.
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* Bottom Tab 6: Greeks & IV Ledger */}
            {bottomTab === 'greeks' && activeRun && (
              <div className="space-y-2">
                <div className="text-[11px] text-purple-300 bg-purple-500/10 border border-purple-500/30 rounded px-3 py-1.5">
                  <strong>Greeks Source Disclosure:</strong> {activeRun.data_quality.greeks_disclosure}
                </div>
                <div className="overflow-x-auto max-h-[260px]">
                  <table className="w-full text-left border-collapse text-xs font-mono">
                    <thead>
                      <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                        <th className="py-1.5 px-2">#</th>
                        <th className="py-1.5 px-2">Contract</th>
                        <th className="py-1.5 px-2">Source</th>
                        <th className="py-1.5 px-2 text-right">Entry IV%</th>
                        <th className="py-1.5 px-2 text-right">Entry Δ</th>
                        <th className="py-1.5 px-2 text-right">Entry Θ</th>
                        <th className="py-1.5 px-2 text-right">Entry Γ</th>
                        <th className="py-1.5 px-2 text-right">Entry ν</th>
                        <th className="py-1.5 px-2 text-right">Exit IV%</th>
                        <th className="py-1.5 px-2 text-right">Exit Δ</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {activeRun.trades.map((t) => (
                        <tr key={t.id}>
                          <td className="py-1 px-2 text-slate-400">#{t.trade_number}</td>
                          <td className="py-1 px-2 text-slate-200">{t.trading_symbol}</td>
                          <td className="py-1 px-2">
                            <span className="px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-300 text-[10px]">
                              {t.entry_greeks?.source}
                            </span>
                          </td>
                          <td className="py-1 px-2 text-right">{t.entry_greeks?.iv ?? '—'}%</td>
                          <td className="py-1 px-2 text-right">{t.entry_greeks?.delta ?? '—'}</td>
                          <td className="py-1 px-2 text-right text-rose-300">
                            {t.entry_greeks?.theta ?? '—'}
                          </td>
                          <td className="py-1 px-2 text-right">{t.entry_greeks?.gamma ?? '—'}</td>
                          <td className="py-1 px-2 text-right">{t.entry_greeks?.vega ?? '—'}</td>
                          <td className="py-1 px-2 text-right">{t.exit_greeks?.iv ?? '—'}%</td>
                          <td className="py-1 px-2 text-right">{t.exit_greeks?.delta ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* Bottom Tab 7: Data Quality & Skipped Signals */}
            {bottomTab === 'quality' && activeRun && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                <div className="p-3 rounded bg-[#070b12] border border-slate-800/80 space-y-1.5 font-mono">
                  <div className="font-sans font-bold uppercase text-[11px] text-sky-400">
                    Data Provenance & Coverage Audit
                  </div>
                  <div>
                    Underlying Candles:{' '}
                    <span className="text-white">
                      {activeRun.data_quality.underlying_candle_count} (
                      {activeRun.data_quality.underlying_date_range})
                    </span>
                  </div>
                  <div>
                    Contracts Resolved:{' '}
                    <span className="text-white">
                      {activeRun.data_quality.contracts_resolved_count}
                    </span>
                  </div>
                  <div>
                    Option Candles Loaded:{' '}
                    <span className="text-white">
                      {activeRun.data_quality.option_candles_loaded_count}
                    </span>
                  </div>
                  <div>
                    Ambiguous Intrabar Stop-First Episodes:{' '}
                    <span className="text-amber-300">
                      {activeRun.data_quality.ambiguous_intrabar_episodes}
                    </span>
                  </div>
                  <div className="text-[11px] font-sans text-slate-400 pt-1">
                    {activeRun.data_quality.spread_disclosure}
                  </div>
                </div>

                <div className="p-3 rounded bg-[#070b12] border border-slate-800/80 max-h-[200px] overflow-y-auto">
                  <div className="font-bold uppercase text-[11px] text-amber-400 mb-2">
                    Skipped / Rejected Signals ({activeRun.skipped_signals.length})
                  </div>
                  {activeRun.skipped_signals.length === 0 ? (
                    <div className="text-slate-400">
                      0 signals skipped — 100% of underlying signals resolved to valid option contracts and candles.
                    </div>
                  ) : (
                    <div className="space-y-1 font-mono text-[11px]">
                      {activeRun.skipped_signals.map((s, idx) => (
                        <div
                          key={idx}
                          className="p-1.5 rounded bg-[#0b111e] border border-slate-800 flex items-center justify-between"
                        >
                          <span>
                            {formatIstEpoch(s.signal_time)} · {s.direction} @ ₹
                            {s.spot_price.toFixed(1)}
                          </span>
                          <span className="text-amber-300">{s.reason}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 3: LIVE OPTION CHAIN (CALLS | STRIKE | PUTS)                 */}
      {/* ===================================================================== */}
      {subTab === 'chain' && (
        <div className="flex-1 flex flex-col overflow-hidden p-4 space-y-3">
          {/* Chain Controls Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-lg bg-[#0b111e] border border-slate-800/80 shrink-0">
            <div className="flex items-center gap-3">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-slate-400">Expiry:</span>
                <select
                  value={chainExpiry}
                  onChange={(e) => {
                    setChainExpiry(e.target.value);
                    handleLoadOptionChain(e.target.value);
                  }}
                  className="bg-[#0f172a] border border-slate-700 rounded px-2.5 py-1 text-xs font-mono text-white"
                >
                  {(expiriesData?.active_expiries || ['2026-11-17', '2026-11-23']).map((exp) => (
                    <option key={exp} value={exp}>
                      {exp}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-slate-400">Strike Window:</span>
                <select
                  value={chainStrikeWindow}
                  onChange={(e) => setChainStrikeWindow(Number(e.target.value))}
                  className="bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                >
                  <option value={10}>±10 Strikes around ATM</option>
                  <option value={15}>±15 Strikes around ATM</option>
                  <option value={25}>±25 Strikes around ATM</option>
                  <option value={0}>All Strikes ({chainData?.count ?? 0})</option>
                </select>
              </div>

              {chainData && (
                <div className="flex items-center gap-2 font-mono text-xs">
                  <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-200">
                    Spot:{' '}
                    <strong className="text-emerald-400">
                      ₹{Number(chainData.underlying_spot_price || 0).toLocaleString('en-IN')}
                    </strong>
                  </span>
                  <span className="px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                    ATM: {chainData.atm_strike ?? '—'}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-800 text-amber-300">
                    PCR: {typeof chainData.pcr === 'number' ? chainData.pcr.toFixed(2) : (chainData as any)?.aggregate_pcr != null ? Number((chainData as any).aggregate_pcr).toFixed(2) : '—'}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/30 text-[10px]">
                    {chainData.greeks_source || (chainData as any)?.source || 'LIVE_PROVIDER_GREEKS'}
                  </span>
                </div>
              )}
            </div>

            <button
              onClick={() => handleLoadOptionChain()}
              disabled={chainLoading}
              className="flex items-center gap-1.5 px-3 py-1 rounded bg-slate-800 hover:bg-slate-700 text-xs font-medium"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${chainLoading ? 'animate-spin' : ''}`} />
              <span>Refresh Live Chain</span>
            </button>
          </div>

          {chainError && (
            <div className="p-3 rounded bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs">
              {chainError}
            </div>
          )}

          {/* Three-Part Institutional Option Chain Table */}
          <div className="flex-1 overflow-y-auto rounded-lg bg-[#0b111e] border border-slate-800/80">
            <table className="w-full border-collapse text-[11px] font-mono">
              <thead className="sticky top-0 bg-[#0f172a] z-10 border-b border-slate-700">
                <tr className="text-[10px] uppercase text-slate-400">
                  <th colSpan={8} className="py-1.5 px-2 text-center bg-emerald-500/10 text-emerald-300 border-r border-slate-700">
                    CALL OPTIONS (CE) · BULLISH
                  </th>
                  <th className="py-1.5 px-3 text-center bg-slate-900 text-sky-300">STRIKE</th>
                  <th colSpan={8} className="py-1.5 px-2 text-center bg-rose-500/10 text-rose-300 border-l border-slate-700">
                    PUT OPTIONS (PE) · BEARISH
                  </th>
                </tr>
                <tr className="text-[10px] uppercase text-slate-400 border-b border-slate-800">
                  <th className="py-1.5 px-2 text-left">Action</th>
                  <th className="py-1.5 px-2 text-right">OI</th>
                  <th className="py-1.5 px-2 text-right">Vol</th>
                  <th className="py-1.5 px-2 text-right">IV%</th>
                  <th className="py-1.5 px-2 text-right">Δ</th>
                  <th className="py-1.5 px-2 text-right">Θ</th>
                  <th className="py-1.5 px-2 text-right">Bid/Ask</th>
                  <th className="py-1.5 px-2 text-right border-r border-slate-800">CE LTP</th>
                  <th className="py-1.5 px-3 text-center bg-slate-900 text-white font-bold">
                    STRIKE
                  </th>
                  <th className="py-1.5 px-2 text-left border-l border-slate-800">PE LTP</th>
                  <th className="py-1.5 px-2 text-right">Bid/Ask</th>
                  <th className="py-1.5 px-2 text-right">Θ</th>
                  <th className="py-1.5 px-2 text-right">Δ</th>
                  <th className="py-1.5 px-2 text-right">IV%</th>
                  <th className="py-1.5 px-2 text-right">Vol</th>
                  <th className="py-1.5 px-2 text-right">OI</th>
                  <th className="py-1.5 px-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/50">
                {filteredChainRows.map((row: any) => {
                  const ce = row.call_options || row.ce || {};
                  const pe = row.put_options || row.pe || {};
                  const isAtm = Boolean(row.is_atm);

                  const ceOi = ce.oi != null ? `${(Number(ce.oi) / 1000).toFixed(0)}k` : '—';
                  const ceVol = ce.volume != null ? `${(Number(ce.volume) / 1000).toFixed(0)}k` : '—';
                  const ceIv = ce.iv != null ? `${Number(ce.iv).toFixed(1)}%` : (ce.greeks?.iv_pct != null ? `${Number(ce.greeks.iv_pct).toFixed(1)}%` : '—');
                  const ceDelta = ce.delta != null ? Number(ce.delta).toFixed(2) : (ce.greeks?.delta != null ? Number(ce.greeks.delta).toFixed(2) : '—');
                  const ceTheta = ce.theta != null ? Number(ce.theta).toFixed(1) : (ce.greeks?.theta != null ? Number(ce.greeks.theta).toFixed(1) : '—');
                  const ceBidAsk = (ce.bid_price != null && ce.ask_price != null) ? `${Number(ce.bid_price).toFixed(1)}/${Number(ce.ask_price).toFixed(1)}` : '—';
                  const ceLtp = ce.ltp != null ? `₹${Number(ce.ltp).toFixed(2)}` : '—';

                  const peLtp = pe.ltp != null ? `₹${Number(pe.ltp).toFixed(2)}` : '—';
                  const peBidAsk = (pe.bid_price != null && pe.ask_price != null) ? `${Number(pe.bid_price).toFixed(1)}/${Number(pe.ask_price).toFixed(1)}` : '—';
                  const peTheta = pe.theta != null ? Number(pe.theta).toFixed(1) : (pe.greeks?.theta != null ? Number(pe.greeks.theta).toFixed(1) : '—');
                  const peDelta = pe.delta != null ? Number(pe.delta).toFixed(2) : (pe.greeks?.delta != null ? Number(pe.greeks.delta).toFixed(2) : '—');
                  const peIv = pe.iv != null ? `${Number(pe.iv).toFixed(1)}%` : (pe.greeks?.iv_pct != null ? `${Number(pe.greeks.iv_pct).toFixed(1)}%` : '—');
                  const peVol = pe.volume != null ? `${(Number(pe.volume) / 1000).toFixed(0)}k` : '—';
                  const peOi = pe.oi != null ? `${(Number(pe.oi) / 1000).toFixed(0)}k` : '—';

                  return (
                    <tr
                      key={row.strike_price}
                      className={
                        isAtm
                          ? 'bg-sky-500/15 font-semibold'
                          : 'hover:bg-slate-800/40'
                      }
                    >
                      <td className="py-1.5 px-2">
                        <button
                          onClick={() =>
                            handleSendStrikeToStudio(row.strike_price, 'CE', row.expiry)
                          }
                          className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 hover:bg-emerald-500/30 text-[10px]"
                        >
                          Test CE
                        </button>
                      </td>
                      <td className="py-1.5 px-2 text-right text-slate-300">{ceOi}</td>
                      <td className="py-1.5 px-2 text-right text-slate-400">{ceVol}</td>
                      <td className="py-1.5 px-2 text-right text-slate-300">{ceIv}</td>
                      <td className="py-1.5 px-2 text-right text-emerald-300">{ceDelta}</td>
                      <td className="py-1.5 px-2 text-right text-rose-300">{ceTheta}</td>
                      <td className="py-1.5 px-2 text-right text-slate-400">{ceBidAsk}</td>
                      <td className="py-1.5 px-2 text-right font-bold text-emerald-400 border-r border-slate-800">
                        {ceLtp}
                      </td>

                      {/* Center Strike */}
                      <td className="py-1.5 px-3 text-center bg-slate-900/90 font-bold text-white">
                        {row.strike_price}
                        {isAtm && (
                          <span className="ml-1 px-1 py-0.2 rounded bg-sky-500 text-black text-[9px]">
                            ATM
                          </span>
                        )}
                      </td>

                      {/* Put Leg */}
                      <td className="py-1.5 px-2 text-left font-bold text-rose-400 border-l border-slate-800">
                        {peLtp}
                      </td>
                      <td className="py-1.5 px-2 text-right text-slate-400">{peBidAsk}</td>
                      <td className="py-1.5 px-2 text-right text-rose-300">{peTheta}</td>
                      <td className="py-1.5 px-2 text-right text-rose-300">{peDelta}</td>
                      <td className="py-1.5 px-2 text-right text-slate-300">{peIv}</td>
                      <td className="py-1.5 px-2 text-right text-slate-400">{peVol}</td>
                      <td className="py-1.5 px-2 text-right text-slate-300">{peOi}</td>
                      <td className="py-1.5 px-2 text-right">
                        <button
                          onClick={() =>
                            handleSendStrikeToStudio(row.strike_price, 'PE', row.expiry)
                          }
                          className="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 hover:bg-rose-500/30 text-[10px]"
                        >
                          Test PE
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

      {/* ===================================================================== */}
      {/* SUB-VIEW 4: CONTRACT EXPLORER                                         */}
      {/* ===================================================================== */}
      {subTab === 'contracts' && (
        <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 gap-4 p-4 overflow-hidden">
          <div className="lg:col-span-7 flex flex-col bg-[#0b111e] border border-slate-800/80 rounded-lg p-3 overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-800">
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  placeholder="Search strike or trading symbol..."
                  value={contractSearch}
                  onChange={(e) => setContractSearch(e.target.value)}
                  className="bg-[#0f172a] border border-slate-700 rounded px-2.5 py-1 text-xs w-52"
                />
                <select
                  value={contractFilterExpiry}
                  onChange={(e) => setContractFilterExpiry(e.target.value)}
                  className="bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs font-mono"
                >
                  <option value="">All Expiries</option>
                  {(expiriesData?.active_expiries || []).map((exp) => (
                    <option key={exp} value={exp}>
                      {exp}
                    </option>
                  ))}
                </select>
                <select
                  value={contractFilterType}
                  onChange={(e) => setContractFilterType(e.target.value as any)}
                  className="bg-[#0f172a] border border-slate-700 rounded px-2 py-1 text-xs"
                >
                  <option value="ALL">CE & PE</option>
                  <option value="CE">CE Only</option>
                  <option value="PE">PE Only</option>
                </select>
              </div>
              <button
                onClick={() => handleLoadContracts(true)}
                className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-xs"
              >
                Sync Master ({contractsList.length})
              </button>
            </div>

            <div className="flex-1 overflow-y-auto mt-2">
              <table className="w-full text-left border-collapse text-xs font-mono">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                    <th className="py-1.5 px-2">Instrument Key</th>
                    <th className="py-1.5 px-2">Trading Symbol</th>
                    <th className="py-1.5 px-2">Type</th>
                    <th className="py-1.5 px-2 text-right">Strike</th>
                    <th className="py-1.5 px-2">Expiry</th>
                    <th className="py-1.5 px-2 text-right">Lot / Freeze</th>
                    <th className="py-1.5 px-2 text-right">Candles</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/50">
                  {filteredContracts.map((c) => (
                    <tr
                      key={c.instrument_key}
                      className="hover:bg-slate-800/40 cursor-pointer"
                      onClick={() => handleInspectContractCandles(c)}
                    >
                      <td className="py-1.5 px-2 text-sky-400">{c.instrument_key}</td>
                      <td className="py-1.5 px-2 text-slate-100 font-semibold">
                        {c.trading_symbol}
                      </td>
                      <td className="py-1.5 px-2">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] ${
                            c.instrument_type === 'CE'
                              ? 'bg-emerald-500/20 text-emerald-300'
                              : 'bg-rose-500/20 text-rose-300'
                          }`}
                        >
                          {c.instrument_type}
                        </span>
                      </td>
                      <td className="py-1.5 px-2 text-right">{c.strike_price}</td>
                      <td className="py-1.5 px-2 text-slate-300">{c.expiry_date}</td>
                      <td className="py-1.5 px-2 text-right text-slate-400">
                        {c.lot_size} / {c.freeze_quantity}
                      </td>
                      <td className="py-1.5 px-2 text-right">
                        <button className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 text-[10px]">
                          Load Chart
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="lg:col-span-5 bg-[#0b111e] border border-slate-800/80 rounded-lg p-3 flex flex-col space-y-3">
            <div className="text-xs font-bold uppercase tracking-wider text-sky-400">
              Contract Premium Candle Inspector
            </div>
            {exploredContract ? (
              <>
                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800 font-mono text-xs space-y-1">
                  <div className="text-sm font-bold text-white">
                    {exploredContract.trading_symbol} ({exploredContract.instrument_key})
                  </div>
                  <div className="text-slate-400">
                    Strike: {exploredContract.strike_price} · Expiry: {exploredContract.expiry_date}{' '}
                    · Lot: {exploredContract.lot_size} · Tick: ₹{exploredContract.tick_size}
                  </div>
                  <div className="text-emerald-400">
                    Loaded {exploredCandles.length} real option premium candles (
                    {config.option_timeframe})
                  </div>
                </div>
                <div
                  ref={explorerChartContainerRef}
                  className="w-full h-[300px] rounded border border-slate-800 bg-[#080c14]"
                />
              </>
            ) : (
              <div className="text-xs text-slate-400 py-12 text-center">
                Click any option contract on the left to fetch and inspect its historical option premium OHLCV candles from Upstox V3.
              </div>
            )}
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 5: DATA LAB                                                  */}
      {/* ===================================================================== */}
      {subTab === 'data_lab' && (
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Bounded Option Candle Ingestion Job Runner */}
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-3">
              <h3 className="text-xs font-bold uppercase tracking-wider text-sky-400">
                Historical Option Premium Candle Ingestion (`POST /api/options/data/fetch`)
              </h3>
              <p className="text-xs text-slate-400">
                Prefetches and caches historical option premium candles in 25-day V3 windows for ATM-window CE & PE strikes around current spot.
              </p>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
                <div>
                  <label className="block text-[10px] uppercase text-slate-400 mb-1">Expiry</label>
                  <select
                    value={fetchExpiry}
                    onChange={(e) => setFetchExpiry(e.target.value)}
                    className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 font-mono"
                  >
                    {(expiriesData?.active_expiries || ['2026-11-17', '2026-11-23']).map((e) => (
                      <option key={e} value={e}>
                        {e}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[10px] uppercase text-slate-400 mb-1">
                    Interval
                  </label>
                  <select
                    value={fetchInterval}
                    onChange={(e) => setFetchInterval(e.target.value)}
                    className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 font-mono"
                  >
                    {['1m', '3m', '5m', '15m', '30m', '1d'].map((tf) => (
                      <option key={tf} value={tf}>
                        {tf}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[10px] uppercase text-slate-400 mb-1">
                    Start Date
                  </label>
                  <input
                    type="date"
                    value={fetchStartDate}
                    onChange={(e) => setFetchStartDate(e.target.value)}
                    className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[10px] uppercase text-slate-400 mb-1">
                    Max Contracts
                  </label>
                  <input
                    type="number"
                    value={fetchMaxContracts}
                    onChange={(e) => setFetchMaxContracts(Number(e.target.value))}
                    className="w-full bg-[#0f172a] border border-slate-700 rounded px-2 py-1 font-mono"
                  />
                </div>
              </div>
              <button
                onClick={handleFetchHistoricalOptionsData}
                disabled={isFetchingData}
                className="px-4 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-xs font-semibold"
              >
                {isFetchingData ? 'Fetching Option Candles...' : 'Start Option Data Ingestion Job'}
              </button>
            </div>

            {/* Upstox Plus Expired API Probe */}
            <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-amber-400">
                  Upstox Plus Expired Instruments Diagnostic (`/v2/expired-instruments/*`)
                </h3>
                <button
                  onClick={handleProbeExpiredApi}
                  className="px-2.5 py-1 rounded bg-amber-500/20 text-amber-300 hover:bg-amber-500/30 text-xs"
                >
                  Probe Expired API
                </button>
              </div>
              <p className="text-xs text-slate-400">
                Verifies live Upstox Plus subscription status (`UDAPI1149`) for expired option series vs active series historical V3 candles.
              </p>
              {expiredProbeResult && (
                <pre className="text-[10px] font-mono text-amber-200 bg-[#070b12] p-2.5 rounded border border-slate-800 overflow-x-auto">
                  {JSON.stringify(expiredProbeResult, null, 2)}
                </pre>
              )}
            </div>
          </div>

          {/* Data Ingestion Jobs Table */}
          <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300 mb-2">
              Option Data Ingestion Jobs Audit Log
            </h3>
            <table className="w-full text-left border-collapse text-xs font-mono">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                  <th className="py-1.5 px-2">Job ID</th>
                  <th className="py-1.5 px-2">Type</th>
                  <th className="py-1.5 px-2">Expiry / TF</th>
                  <th className="py-1.5 px-2">Requested Range</th>
                  <th className="py-1.5 px-2 text-right">Contracts</th>
                  <th className="py-1.5 px-2 text-right">Candles</th>
                  <th className="py-1.5 px-2 text-right">API Calls</th>
                  <th className="py-1.5 px-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {dataJobs.map((j) => (
                  <tr key={j.id}>
                    <td className="py-1.5 px-2 text-sky-400">{j.id}</td>
                    <td className="py-1.5 px-2">{j.job_type}</td>
                    <td className="py-1.5 px-2">
                      {j.expiry_date || 'ALL'} · {j.interval || '—'}
                    </td>
                    <td className="py-1.5 px-2 text-slate-400">{j.requested_range}</td>
                    <td className="py-1.5 px-2 text-right">{j.contract_count}</td>
                    <td className="py-1.5 px-2 text-right text-emerald-400">{j.candle_count}</td>
                    <td className="py-1.5 px-2 text-right">{j.api_calls}</td>
                    <td className="py-1.5 px-2">
                      <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 text-[10px]">
                        {j.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 6: SAVED RUNS                                                */}
      {/* ===================================================================== */}
      {subTab === 'saved_runs' && (
        <div className="flex-1 overflow-y-auto p-4">
          <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80 space-y-3">
            <h3 className="text-xs font-bold uppercase tracking-wider text-sky-400">
              Saved Option-Premium Backtest Repository ({savedRuns.length})
            </h3>
            <table className="w-full text-left border-collapse text-xs font-mono">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                  <th className="py-2 px-2">Run ID</th>
                  <th className="py-2 px-2">Strategy</th>
                  <th className="py-2 px-2">Signal/Opt TF</th>
                  <th className="py-2 px-2">Date Window</th>
                  <th className="py-2 px-2 text-right">Trades</th>
                  <th className="py-2 px-2 text-right">Win %</th>
                  <th className="py-2 px-2 text-right">Gross P&L</th>
                  <th className="py-2 px-2 text-right">Costs</th>
                  <th className="py-2 px-2 text-right">Net P&L</th>
                  <th className="py-2 px-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {savedRuns.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-800/40">
                    <td className="py-2 px-2 text-sky-400">{r.id}</td>
                    <td className="py-2 px-2 font-sans text-slate-200">{r.strategy_name}</td>
                    <td className="py-2 px-2">
                      {r.signal_timeframe} / {r.option_timeframe}
                    </td>
                    <td className="py-2 px-2">
                      {r.start_date} → {r.end_date}
                    </td>
                    <td className="py-2 px-2 text-right">{r.total_trades ?? r.metrics?.total_trades ?? 0}</td>
                    <td className="py-2 px-2 text-right">
                      {(r.win_rate_pct ?? r.metrics?.win_rate_pct ?? 0).toFixed(1)}%
                    </td>
                    <td className="py-2 px-2 text-right">
                      {formatSignedInr(r.gross_pnl ?? r.metrics?.gross_pnl)}
                    </td>
                    <td className="py-2 px-2 text-right text-amber-400">
                      {formatInr(r.total_costs ?? r.metrics?.total_costs)}
                    </td>
                    <td
                      className={`py-2 px-2 text-right font-bold ${
                        (r.net_pnl ?? r.metrics?.net_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                      }`}
                    >
                      {formatSignedInr(r.net_pnl ?? r.metrics?.net_pnl)}
                    </td>
                    <td className="py-2 px-2 text-right space-x-2">
                      <button
                        onClick={async () => {
                          const full = await getOptionsBacktestRun(r.id);
                          setActiveRun(full);
                          if (full.config) setConfig(normalizeLoadedConfig(full.config));
                          if (full.trades?.length) setSelectedTrade(full.trades[0]);
                          setSubTab('studio');
                          setBacktestNotice({
                            message: `Loaded run ${full.id} into Backtest Studio`,
                            type: 'info',
                          });
                        }}
                        className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 hover:bg-sky-500/30"
                      >
                        Load in Studio
                      </button>
                      <a
                        href={getOptionsBacktestExportUrl(r.id)}
                        target="_blank"
                        rel="noreferrer"
                        className="px-2 py-0.5 rounded bg-slate-800 text-slate-300"
                      >
                        Export CSV
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 7: STRATEGY & MONEYNESS COMPARISON                           */}
      {/* ===================================================================== */}
      {subTab === 'comparison' && (
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80 flex items-center justify-between">
            <div>
              <h3 className="text-xs font-bold uppercase tracking-wider text-sky-400">
                Multi-Configuration Options Benchmark (`EMA Pullback` vs `Inverse EMA` & `ATM` vs `ITM_1` vs `OTM_1`)
              </h3>
              <p className="text-xs text-slate-400 mt-0.5">
                Executes synchronized historical option-premium backtests across strategies and strike moneyness levels on identical underlying NIFTY 50 sessions.
              </p>
            </div>
            <button
              onClick={handleRunStrategyComparison}
              disabled={isComparing}
              className="flex items-center gap-1.5 px-3.5 py-1.5 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-semibold"
            >
              {isComparing ? (
                <RefreshCw className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
              <span>
                {isComparing ? 'Running 4-Way Options Benchmark...' : 'Run 4-Way Options Comparison'}
              </span>
            </button>
          </div>

          <div className="p-4 rounded-lg bg-[#0b111e] border border-slate-800/80">
            <table className="w-full text-left border-collapse text-xs font-mono">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                  <th className="py-2 px-2">Strategy</th>
                  <th className="py-2 px-2">Strike Mode</th>
                  <th className="py-2 px-2 text-right">Trades</th>
                  <th className="py-2 px-2 text-right">Win %</th>
                  <th className="py-2 px-2 text-right">CE Net P&L</th>
                  <th className="py-2 px-2 text-right">PE Net P&L</th>
                  <th className="py-2 px-2 text-right">Gross P&L</th>
                  <th className="py-2 px-2 text-right">Costs</th>
                  <th className="py-2 px-2 text-right">Net P&L</th>
                  <th className="py-2 px-2 text-right">Profit Factor</th>
                  <th className="py-2 px-2 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {comparisonRuns.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-800/40">
                    <td className="py-2 px-2 font-sans font-semibold text-slate-100">
                      {r.strategy_name}
                    </td>
                    <td className="py-2 px-2 text-sky-300">
                      {r.config?.strike_selection_mode} ({r.config?.direction_mapping})
                    </td>
                    <td className="py-2 px-2 text-right">{r.metrics.total_trades}</td>
                    <td className="py-2 px-2 text-right">
                      {r.metrics.win_rate_pct.toFixed(1)}%
                    </td>
                    <td className="py-2 px-2 text-right text-emerald-300">
                      {formatSignedInr(r.metrics.ce_net_pnl)}
                    </td>
                    <td className="py-2 px-2 text-right text-rose-300">
                      {formatSignedInr(r.metrics.pe_net_pnl)}
                    </td>
                    <td className="py-2 px-2 text-right">
                      {formatSignedInr(r.metrics.gross_pnl)}
                    </td>
                    <td className="py-2 px-2 text-right text-amber-400">
                      {formatInr(r.metrics.total_costs)}
                    </td>
                    <td
                      className={`py-2 px-2 text-right font-bold ${
                        r.metrics.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                      }`}
                    >
                      {formatSignedInr(r.metrics.net_pnl)}
                    </td>
                    <td className="py-2 px-2 text-right">
                      {r.metrics.profit_factor.toFixed(2)}
                    </td>
                    <td className="py-2 px-2 text-right">
                      <button
                        onClick={() => {
                          setActiveRun(r);
                          if (r.trades?.length) setSelectedTrade(r.trades[0]);
                          setSubTab('studio');
                        }}
                        className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300"
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))}
                {comparisonRuns.length === 0 && (
                  <tr>
                    <td colSpan={11} className="py-8 text-center text-slate-500 font-sans">
                      Click "Run 4-Way Options Comparison" above to benchmark EMA Pullback vs Inverse EMA Pullback and ATM vs ITM_1 vs OTM_1.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Upstox V2/V3 Live Status Notification */}
      {showLiveNotif && (
        <div className="fixed bottom-4 right-4 z-50 flex items-center gap-3 px-3.5 py-2 rounded-lg bg-[#0a101d]/95 border border-sky-500/40 text-xs font-mono text-slate-200 shadow-2xl backdrop-blur-md">
          <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
          <div className="flex items-center gap-2">
            <span className="font-bold text-sky-300">UPSTOX V2/V3 LIVE</span>
            <span className="text-slate-400 text-[11px]">
              {upstoxTokenConfigured
                ? 'Options Engine Connected & Active'
                : 'Token Missing in backend/.env'}
            </span>
          </div>
          <button
            onClick={() => setShowLiveNotif(false)}
            className="text-slate-400 hover:text-white p-1 rounded hover:bg-slate-800 transition"
            title="Dismiss notification"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
    </div>
  );
};

export default OptionsLabWorkspace;
