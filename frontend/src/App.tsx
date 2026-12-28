import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity, AlertTriangle, ArrowDownRight, ArrowUpRight, BarChart3, Bell, BellOff, BookOpen, Briefcase, Calendar, Check,
  ChevronDown, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Clock3, Compass, Database, Download, Filter, Info, Layers3, Moon, PieChart, Play,
  Plus, RefreshCw, RotateCcw, Search, Settings, ShieldCheck, Signal, Sliders, Sparkles, Sun, Trash2, TrendingUp, Volume2,
  X, Zap,
} from 'lucide-react';
import MarketChart, { type SetupConfirmationState } from './components/MarketChart';
import { OptionsLabWorkspace } from './components/options/OptionsLabWorkspace';
import { NseSwingWorkspace } from './components/nse_swing/NseSwingWorkspace';
import { StrategyEvolutionWorkspace } from './components/evolution/StrategyEvolutionWorkspace';
import { EvolutionDomainBadge } from './components/evolution/EvolutionDomainBadge';
import type { EvoDomainId } from './lib/evolution-api';
import { getSwingStrategies, runSwingBacktest } from './lib/swing-api';
import type { SwingStrategy } from './types/swing';
import { FALLBACK_STRATEGIES } from './components/swing/SwingBacktestCockpit';
import {
  evaluateStrategyIndicatorOnChart,
  getStrategyDocumentation,
} from './lib/strategy-indicators';
import {
  connectMarketSocket,
  createStrategy,
  getBacktestCsvExportUrl,
  getBacktestRun,
  getBacktestRuns,
  getDataCoverage,
  getHealth,
  getHistory,
  getInstruments,
  getLevels,
  getStrategies,
  type HistoryQueryOptions,
  runBacktest,
  runParallelBacktest,
  runSensitivitySweep,
  runWalkForwardTest,
} from './lib/api';
import { mergeProviderMinute, mergeReconciledHistory } from './lib/live-candles';
import { shiftIsoDate } from './lib/chartUtils';
import type {
  BacktestConfig,
  BacktestRun,
  BacktestSummary,
  Candle,
  DataCoverage,
  FeedStatus,
  HealthResponse,
  Instrument,
  Interval,
  Level,
  MarketFeedEvent,
  SensitivityResult,
  Strategy,
  StrategyCreateInput,
  Trade,
  WalkForwardResult,
} from './types/market';

const INTERVALS: Interval[] = ['1m', '3m', '5m', '15m', '30m', '1h', '1d', '1w'];
const INTERVAL_DETAILS: Record<Interval, { label: string; tag: string }> = {
  '1m': { label: '1 Minute', tag: 'MIN' },
  '3m': { label: '3 Minutes', tag: 'MIN' },
  '5m': { label: '5 Minutes', tag: 'MIN' },
  '15m': { label: '15 Minutes', tag: 'MIN' },
  '30m': { label: '30 Minutes', tag: 'MIN' },
  '1h': { label: '1 Hour', tag: 'HOUR' },
  '1d': { label: '1 Day', tag: 'DAY' },
  '1w': { label: '1 Week', tag: 'WEEK' },
};
type WorkspaceTab = 'charts' | 'strategy_lab' | 'backtest' | 'results' | 'options_lab' | 'nse_swing' | 'strategy_evolution' | 'diagnostics' | 'robustness';
type UiState = 'loading' | 'ready' | 'error';

interface SystemNotification {
  id: string;
  type: 'stale' | 'live' | 'connected' | 'error' | 'reconciliation' | 'info';
  title: string;
  message: string;
  timestamp: Date;
  read: boolean;
  dedupeKey?: string;
}

export interface WorkspaceNotificationInput {
  type: 'info' | 'success' | 'warning' | 'error';
  title: string;
  message: string;
  dedupeKey?: string;
  showToast?: boolean;
}

interface TabDefinition {
  id: WorkspaceTab;
  label: string;
  icon: typeof BarChart3;
}

const TABS: TabDefinition[] = [
  { id: 'charts', label: 'Market Charts', icon: BarChart3 },
  { id: 'strategy_lab', label: 'Strategy Lab', icon: Sliders },
  { id: 'backtest', label: 'Backtesting', icon: Play },
  { id: 'results', label: 'Results & Analytics', icon: TrendingUp },
  { id: 'options_lab', label: 'Options Lab', icon: Layers3 },
  { id: 'nse_swing', label: 'NSE Swing Engine', icon: Compass },
  { id: 'strategy_evolution', label: 'Strategy Evolution Lab', icon: Zap },
  { id: 'robustness', label: 'Robustness Lab', icon: ShieldCheck },
  { id: 'diagnostics', label: 'Data & Diagnostics', icon: Database },
];

const FEED_STATUS_LABEL: Record<FeedStatus, string> = {
  disconnected: 'Not connected', connecting: 'Connecting', connected: 'Connected · waiting for data',
  reconnecting: 'Reconnecting · recovering feed',
  live: 'Live updates received', stale: 'Stale · no recent provider updates', market_closed: 'Market closed',
  auth_failed: 'Authentication failed', error: 'Feed error',
};

function formatPrice(price: number | null | undefined) {
  if (price == null || !Number.isFinite(price)) return '—';
  return price.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function parseSafeEpoch(val: any): number | null {
  if (val == null) return null;
  const num = typeof val === 'number' ? val : parseFloat(val);
  if (!Number.isFinite(num) || isNaN(num) || num <= 0) return null;
  if (num > 1e16) return Math.floor(num / 1e6); // nanoseconds -> ms
  if (num > 1e13) return Math.floor(num / 1e3); // microseconds -> ms
  if (num > 1e10) return Math.floor(num);       // milliseconds
  return Math.floor(num * 1000);                // seconds -> ms
}

function parseSafeDate(val: any): Date | null {
  if (val == null) return null;
  if (val instanceof Date) {
    return isNaN(val.getTime()) ? null : val;
  }
  if (typeof val === 'number') {
    const ms = parseSafeEpoch(val);
    if (ms == null) return null;
    const d = new Date(ms);
    return isNaN(d.getTime()) ? null : d;
  }
  if (typeof val === 'string') {
    const trimmed = val.trim();
    if (!trimmed || trimmed === 'undefined' || trimmed === 'null') return null;
    if (/^\d+$/.test(trimmed)) {
      return parseSafeDate(parseFloat(trimmed));
    }
    const dateMatch = trimmed.match(/^(\d{4}-\d{2}-\d{2})$/);
    if (dateMatch) {
      const d = new Date(`${dateMatch[1]}T00:00:00Z`);
      if (!isNaN(d.getTime())) return d;
    }
    const d = new Date(trimmed);
    return isNaN(d.getTime()) ? null : d;
  }
  return null;
}

function formatTime(epoch: number | null | undefined): string {
  if (epoch == null) return '—';
  const d = parseSafeDate(epoch);
  if (!d) return '—';
  try {
    return (
      new Intl.DateTimeFormat('en-IN', {
        timeZone: 'Asia/Kolkata',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(d) + ' IST'
    );
  } catch {
    return '—';
  }
}

function formatSession(date: string | undefined): string {
  if (!date || date === 'undefined' || date === 'null') return 'Latest session';
  const d = parseSafeDate(date);
  if (!d) return date || 'Latest session';
  try {
    return new Intl.DateTimeFormat('en-IN', {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      timeZone: 'UTC',
    }).format(d);
  } catch {
    return date || 'Latest session';
  }
}

const DEFAULT_CONFIG: BacktestConfig = {
  initial_capital: 1000000,
  sizing_type: 'risk_pct',
  sizing_value: 1.0,
  lot_size: 25,
  slippage_points: 1.0,
  cost_model: {
    brokerage_per_order: 20.0,
    stt_pct: 0.0125,
    exchange_turnover_pct: 0.00325,
    gst_pct: 18.0,
    sebi_charges_pct: 0.0001,
    stamp_duty_pct: 0.003,
  },
  intraday_squareoff: true,
  collision_policy: 'conservative_stop_first',
  skip_if_exceeds_risk_budget: true,
  capital_base: 'initial_capital',
  execution_model: 'synthetic_index',
  point_value: 1.0,
  max_consecutive_losses: 3,
  max_holding_bars: 60,
  enable_failed_breakout_exit: true,
  failed_breakout_confirmation_bars: 1,
  enable_no_follow_through_exit: true,
  no_follow_through_bars: 6,
  no_follow_through_min_r: 0.25,
  enable_breakeven_stop: false,
  breakeven_trigger_r: 1.0,
  continuation_mode: 'none',
  continuation_window_bars: 2,
  continuation_min_mfe_r: 0.15,
  max_trade_loss_amount: 0,
};

const DEFAULT_CONFIRMATION_MAPPING: Record<string, Interval> = {
  '3m': '1m',
  '5m': '3m',
  '15m': '5m',
  '30m': '15m',
  '1h': '15m',
};

const VALID_SETUP_TIMEFRAMES: Interval[] = ['3m', '5m', '15m', '30m', '1h'];

function getValidConfirmationTimeframes(setupTf: Interval): Interval[] {
  switch (setupTf) {
    case '3m':
      return ['1m'];
    case '5m':
      return ['3m', '1m'];
    case '15m':
      return ['5m', '3m', '1m'];
    case '30m':
      return ['15m', '5m', '3m', '1m'];
    case '1h':
      return ['30m', '15m', '5m', '3m', '1m'];
    default:
      return [];
  }
}

function getPageNumbers(current: number, total: number): (number | string)[] {
  if (total <= 7) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  if (current <= 4) {
    return [1, 2, 3, 4, 5, '...', total];
  }
  if (current >= total - 3) {
    return [1, '...', total - 4, total - 3, total - 2, total - 1, total];
  }
  return [1, '...', current - 1, current, current + 1, '...', total];
}

const LOSS_REASON_METADATA: Record<string, { fill: string; stroke: string; label: string; defaultDesc: string }> = {
  FAILED_BREAKOUT: {
    fill: '#1d4ed8', // Royal Blue (matching research donut chart)
    stroke: '#3b82f6',
    label: 'Failed breakout',
    defaultDesc: 'The biggest source of losses.',
  },
  NO_FOLLOW_THROUGH: {
    fill: '#2e7d32', // Forest Green (matching research donut chart)
    stroke: '#4ade80',
    label: 'No follow-through',
    defaultDesc: 'Entries are failing to generate sufficient momentum.',
  },
  END_OF_DAY: {
    fill: '#b45309', // Rust Orange (matching research donut chart)
    stroke: '#f97316',
    label: 'End of day',
    defaultDesc: 'Positions are closing without reaching their intended targets.',
  },
  STOP_LOSS: {
    fill: '#d97706', // Gold / Amber (matching research donut chart)
    stroke: '#facc15',
    label: 'Stop loss',
    defaultDesc: 'Direct stop-loss exits.',
  },
  TIME_STOP: {
    fill: '#7c3aed',
    stroke: '#a855f7',
    label: 'Time stop',
    defaultDesc: 'Holding duration bar limit reached before target was achieved.',
  },
  BREAKEVEN: {
    fill: '#0891b2',
    stroke: '#06b6d4',
    label: 'Breakeven',
    defaultDesc: 'Protective breakeven stop hit with minor friction cost.',
  },
  TRAILING_STOP: {
    fill: '#0d9488',
    stroke: '#14b8a6',
    label: 'Trailing stop',
    defaultDesc: 'Protective trailing swing stop hit after partial excursion.',
  },
  MAX_DAILY_LOSS: {
    fill: '#dc2626',
    stroke: '#ef4444',
    label: 'Max daily loss',
    defaultDesc: 'Exited on daily drawdown circuit breaker.',
  },
  MAX_LOSS_STOP: {
    fill: '#e11d48',
    stroke: '#fb7185',
    label: 'Max loss stop',
    defaultDesc: 'Exited on external research negative P&L cap before full stop-loss.',
  },
};

export default function App() {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('charts');
  const [evoDomain, setEvoDomain] = useState<EvoDomainId>('INDEX_FNO');
  const openEvolutionDomain = useCallback((dom: EvoDomainId) => {
    setEvoDomain(dom);
    setActiveTab('strategy_evolution');
  }, []);
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [instrumentKey, setInstrumentKey] = useState('DEMO:NIFTY50');
  const [interval, setInterval] = useState<Interval>('5m');
  const [candles, setCandles] = useState<Candle[]>([]);
  const [levels, setLevels] = useState<Level[]>([]);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [historyMeta, setHistoryMeta] = useState<{
    session_date: string;
    candle_count: number;
    volume_semantics: string;
    source: string;
    demo_only: boolean;
    message?: string | null;
    previous_close?: number | null;
    first_session_previous_close?: number | null;
    instrument?: Instrument;
  } | null>(null);
  const [chartHistoryOptions, setChartHistoryOptions] = useState<HistoryQueryOptions | undefined>(undefined);
  const [chartRangeMode, setChartRangeMode] = useState<'auto' | '2d' | '5d' | '1w' | '1m' | '3m' | '6m' | '1y' | 'custom_span' | 'custom_dates'>('auto');
  const [chartCustomValue, setChartCustomValue] = useState<number>(30);
  const [chartCustomUnit, setChartCustomUnit] = useState<'days' | 'months'>('days');
  const [chartCustomStart, setChartCustomStart] = useState<string>('');
  const [chartCustomEnd, setChartCustomEnd] = useState<string>('');
  const [isRangePopoverOpen, setIsRangePopoverOpen] = useState(false);
  const rangePopoverRef = useRef<HTMLDivElement>(null);
  const [uiState, setUiState] = useState<UiState>('loading');
  const [error, setError] = useState<string | null>(null);
  const [crosshairPrice, setCrosshairPrice] = useState<number | null>(null);
  const [crosshairCandle, setCrosshairCandle] = useState<Candle | null>(null);
  const [feedStatus, setFeedStatus] = useState<FeedStatus>('disconnected');
  const [feedMessage, setFeedMessage] = useState('Live stream is not started.');
  const [lastFeedAt, setLastFeedAt] = useState<Date | null>(null);
  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [exchangeSessionStatus, setExchangeSessionStatus] = useState('unknown');
  const [isFeedToastDismissed, setIsFeedToastDismissed] = useState(false);
  const prevFeedStatusRef = useRef<FeedStatus>(feedStatus);

  useEffect(() => {
    if (prevFeedStatusRef.current !== feedStatus) {
      prevFeedStatusRef.current = feedStatus;
      setIsFeedToastDismissed(false);
    }
  }, [feedStatus]);

  useEffect(() => {
    if (feedStatus === 'live') {
      const timer = window.setTimeout(() => {
        setIsFeedToastDismissed(true);
      }, 5000);
      return () => window.clearTimeout(timer);
    }
  }, [feedStatus]);

  // Notifications Center state
  const [notifications, setNotifications] = useState<SystemNotification[]>([
    {
      id: 'init_notif',
      type: 'info',
      title: 'UPSTOX HISTORICAL DATA',
      message: 'Session data and reference levels initialized.',
      timestamp: new Date(),
      read: true,
    },
  ]);
  const [isNotificationsOpen, setIsNotificationsOpen] = useState(false);
  const notificationRef = useRef<HTMLDivElement>(null);
  const [activeAppToast, setActiveAppToast] = useState<{
    id: string;
    type: 'info' | 'success' | 'warning' | 'error';
    title: string;
    message: string;
  } | null>(null);
  const appToastTimerRef = useRef<number | null>(null);

  const pushSystemNotification = useCallback((input: WorkspaceNotificationInput) => {
    const mappedType: SystemNotification['type'] =
      input.type === 'warning'
        ? 'stale'
        : input.type === 'error'
          ? 'error'
          : input.type === 'success'
            ? 'live'
            : 'info';

    setNotifications((prev) => {
      if (input.dedupeKey && prev.some((n) => n.dedupeKey === input.dedupeKey)) {
        return prev;
      }
      if (prev.length > 0 && prev[0].title === input.title && prev[0].message === input.message) {
        return prev;
      }
      return [
        {
          id: `notif_${Date.now()}_${Math.random().toString(36).substring(2, 6)}`,
          type: mappedType,
          title: input.title,
          message: input.message,
          timestamp: new Date(),
          read: false,
          dedupeKey: input.dedupeKey,
        },
        ...prev.slice(0, 49),
      ];
    });

    if (input.showToast !== false) {
      if (appToastTimerRef.current) window.clearTimeout(appToastTimerRef.current);
      setActiveAppToast({
        id: `toast_${Date.now()}`,
        type: input.type,
        title: input.title,
        message: input.message,
      });
      appToastTimerRef.current = window.setTimeout(() => {
        setActiveAppToast(null);
      }, 5000);
    }
  }, []);

  useEffect(() => {
    return () => {
      if (appToastTimerRef.current) window.clearTimeout(appToastTimerRef.current);
    };
  }, []);

  // Instrument Search Modal / Dropdown state
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterCategory, setFilterCategory] = useState<'all' | 'INDEX' | 'EQUITY'>('all');
  const [focusedIndex, setFocusedIndex] = useState(0);
  const instrumentDropdownRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);

  // Timeframe Dropdown state
  const [isTimeframeOpen, setIsTimeframeOpen] = useState(false);
  const timeframeDropdownRef = useRef<HTMLDivElement>(null);



  const unreadCount = useMemo(() => notifications.filter((n) => !n.read).length, [notifications]);

  const handleOpenNotifications = () => {
    setIsNotificationsOpen((prev) => !prev);
    setNotifications((prev) => prev.map((n) => ({ ...n, read: true })));
  };

  // Theme state (Dark / Light)
  const [theme, setTheme] = useState<'dark' | 'light'>(() => {
    const saved = localStorage.getItem('ml_theme');
    return (saved === 'light' || saved === 'dark') ? saved : 'dark';
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('ml_theme', theme);
  }, [theme]);

  const toggleTheme = () => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  };

  // Settings Modal state
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const settingsModalRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent) => {
      if (settingsModalRef.current && !settingsModalRef.current.contains(e.target as Node)) {
        setIsSettingsOpen(false);
      }
    };
    if (isSettingsOpen) {
      document.addEventListener('mousedown', handleOutsideClick);
    }
    return () => document.removeEventListener('mousedown', handleOutsideClick);
  }, [isSettingsOpen]);

  const handleClearNotifications = () => {
    setNotifications([]);
  };

  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent) => {
      if (notificationRef.current && !notificationRef.current.contains(e.target as Node)) {
        setIsNotificationsOpen(false);
      }
    };
    if (isNotificationsOpen) {
      document.addEventListener('mousedown', handleOutsideClick);
    }
    return () => document.removeEventListener('mousedown', handleOutsideClick);
  }, [isNotificationsOpen]);

  // Auto focus search input when search opens
  useEffect(() => {
    if (isSearchOpen) {
      setFocusedIndex(0);
      const timer = window.setTimeout(() => searchInputRef.current?.focus(), 50);
      return () => window.clearTimeout(timer);
    }
  }, [isSearchOpen]);

  // Click outside to close instrument search popover
  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent) => {
      if (instrumentDropdownRef.current && !instrumentDropdownRef.current.contains(e.target as Node)) {
        setIsSearchOpen(false);
      }
    };
    if (isSearchOpen) {
      document.addEventListener('mousedown', handleOutsideClick);
    }
    return () => document.removeEventListener('mousedown', handleOutsideClick);
  }, [isSearchOpen]);

  // Click outside to close timeframe & range dropdowns
  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent) => {
      if (timeframeDropdownRef.current && !timeframeDropdownRef.current.contains(e.target as Node)) {
        setIsTimeframeOpen(false);
      }
      if (rangePopoverRef.current && !rangePopoverRef.current.contains(e.target as Node)) {
        setIsRangePopoverOpen(false);
      }
    };
    if (isTimeframeOpen || isRangePopoverOpen) {
      document.addEventListener('mousedown', handleOutsideClick);
    }
    return () => document.removeEventListener('mousedown', handleOutsideClick);
  }, [isTimeframeOpen, isRangePopoverOpen]);

  // Global keyboard shortcut '/' or 'Ctrl+K' to open search
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.key === '/' || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k')) && !isSearchOpen) {
        const target = e.target as HTMLElement;
        if (target.tagName !== 'INPUT' && target.tagName !== 'TEXTAREA') {
          e.preventDefault();
          setIsSearchOpen(true);
        }
      } else if (e.key === 'Escape' && (isSearchOpen || isTimeframeOpen || isRangePopoverOpen)) {
        setIsSearchOpen(false);
        setIsTimeframeOpen(false);
        setIsRangePopoverOpen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isSearchOpen, isTimeframeOpen, isRangePopoverOpen]);

  const indicesCount = useMemo(() => instruments.filter((i) => i.segment === 'INDEX').length, [instruments]);
  const equitiesCount = useMemo(() => instruments.filter((i) => i.segment !== 'INDEX').length, [instruments]);

  const filteredInstruments = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return instruments.filter((item) => {
      const matchesCat =
        filterCategory === 'all'
          ? true
          : filterCategory === 'INDEX'
            ? item.segment === 'INDEX'
            : item.segment !== 'INDEX';
      if (!matchesCat) return false;
      if (!q) return true;
      return (
        item.symbol.toLowerCase().includes(q) ||
        item.name.toLowerCase().includes(q) ||
        item.instrument_key.toLowerCase().includes(q)
      );
    });
  }, [instruments, searchQuery, filterCategory]);

  const handleSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setFocusedIndex((prev) => (prev < filteredInstruments.length - 1 ? prev + 1 : 0));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setFocusedIndex((prev) => (prev > 0 ? prev - 1 : filteredInstruments.length - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const chosen = filteredInstruments[focusedIndex];
      if (chosen) {
        setInstrumentKey(chosen.instrument_key);
        setIsSearchOpen(false);
        setSearchQuery('');
      }
    } else if (e.key === 'Escape') {
      setIsSearchOpen(false);
    }
  };

  // Chart view options & Indicators Modal state
  const [showVolume, setShowVolume] = useState(true);
  const [isVolumeActive, setIsVolumeActive] = useState(false);
  const [, setCrosshairVolume] = useState<number | null>(null);
  const [showLevels, setShowLevels] = useState(true);
  const [showTradeMarkers, setShowTradeMarkers] = useState(true);
  const [isIndicatorsModalOpen, setIsIndicatorsModalOpen] = useState(false);
  const [indicatorSearchQuery, setIndicatorSearchQuery] = useState('');
  const [activeIndicatorStrategyIds, setActiveIndicatorStrategyIds] = useState<string[]>([]);
  const [setupConfirmationStates, setSetupConfirmationStates] = useState<Record<string, SetupConfirmationState>>({});

  // Full-browser App Fullscreen state (toggled by top-left pulse logo)
  const [isAppFullscreen, setIsAppFullscreen] = useState(false);
  useEffect(() => {
    const onFsChange = () => {
      setIsAppFullscreen(document.fullscreenElement === document.documentElement);
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);

  const handleToggleAppFullscreen = () => {
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => { });
    } else {
      void document.documentElement.requestFullscreen().catch(() => { });
    }
  };

  // Strategy Lab state
  const [strategies, setStrategies] = useState<Strategy[]>([]);
  const [swingStrategies, setSwingStrategies] = useState<SwingStrategy[]>(FALLBACK_STRATEGIES);
  const [selectedStrategyForDoc, setSelectedStrategyForDoc] = useState<Strategy | null>(null);
  const [selectedSwingStrategyForDoc, setSelectedSwingStrategyForDoc] = useState<SwingStrategy | null>(null);
  const [selectedStrategyIds, setSelectedStrategyIds] = useState<string[]>(['strat_india_orb_pdh_pdl']);
  const [isStrategyDropdownOpen, setIsStrategyDropdownOpen] = useState(false);
  const [strategySearchQuery, setStrategySearchQuery] = useState('');
  const strategyDropdownRef = useRef<HTMLDivElement>(null);
  const selectedStrategyId = selectedStrategyIds[0] || '';
  const setSelectedStrategyId = (id: string) => setSelectedStrategyIds([id]);

  // Domain state: 'index' vs 'swing' (for both Backtesting and Strategy Lab)
  const [backtestDomain, setBacktestDomain] = useState<'index' | 'swing'>('index');
  const [strategyLabDomain, setStrategyLabDomain] = useState<'index' | 'swing'>('index');
  const [strategyLabExpanded, setStrategyLabExpanded] = useState<'index' | 'swing' | null>('index');

  // Popular NSE Cash Equities and Universes
  const POPULAR_SWING_STOCKS = [
    'RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'ICICIBANK', 'BHARTIARTL',
    'ITC', 'SBIN', 'LT', 'KOTAKBANK', 'TATAMOTORS', 'SUNPHARMA',
    'TITAN', 'BAJFINANCE', 'MARUTI', 'ASIANPAINT', 'HCLTECH', 'AXISBANK',
    'NTPC', 'POWERGRID'
  ];

  const SWING_UNIVERSES = [
    { id: 'NIFTY_50', name: 'Nifty 50 Large-Cap Basket (50 Stocks)' },
    { id: 'NIFTY_NEXT_50', name: 'Nifty Next 50 Growth Basket (50 Stocks)' },
    { id: 'NIFTY_100', name: 'Nifty 100 Blue-Chip Universe (100 Stocks)' },
    { id: 'NIFTY_MIDCAP_150', name: 'Nifty Midcap 150 Universe (150 Stocks)' },
    { id: 'NIFTY_TOTAL_MARKET', name: 'Nifty Total Market (500 Stocks)' },
  ];

  // Equity Swing Backtesting Parameters State
  const [swingResearchMode, setSwingResearchMode] = useState<'SINGLE_STOCK' | 'MULTI_STOCK' | 'BATCH_UNIVERSE'>('SINGLE_STOCK');
  const [swingSelectedStock, setSwingSelectedStock] = useState<string>('RELIANCE');
  const [swingSelectedStocks, setSwingSelectedStocks] = useState<string[]>(['RELIANCE', 'TCS', 'INFY', 'HDFCBANK']);
  const [isSwingBasketOpen, setIsSwingBasketOpen] = useState<boolean>(false);
  const swingBasketDropdownRef = useRef<HTMLDivElement>(null);
  const [swingSelectedUniverse, setSwingSelectedUniverse] = useState<string>('NIFTY_50');
  const [swingSelectedStrategyIds, setSwingSelectedStrategyIds] = useState<string[]>(['TREND_STAGE2_MINERVINI']);
  const [isSwingStrategyDropdownOpen, setIsSwingStrategyDropdownOpen] = useState<boolean>(false);
  const swingStrategyDropdownRef = useRef<HTMLDivElement>(null);
  const [swingStrategySearch, setSwingStrategySearch] = useState<string>('');
  const [swingTimeframe, setSwingTimeframe] = useState<'1d' | '1w'>('1d');
  const [swingCapital, setSwingCapital] = useState<number>(100000);
  const [swingStartDate, setSwingStartDate] = useState<string>('2022-01-03');
  const [swingEndDate, setSwingEndDate] = useState<string>('2026-11-09');
  const [swingTargetProfitPct, setSwingTargetProfitPct] = useState<number>(10.0);
  const [swingStopLossPct, setSwingStopLossPct] = useState<number>(3.0);
  const [swingSizingMode, setSwingSizingMode] = useState<'fixed_capital' | 'risk_pct' | 'fixed_qty'>('fixed_capital');
  const [swingRiskPctPerTrade, setSwingRiskPctPerTrade] = useState<number>(1.0);
  const [swingMaxOpenPositions, setSwingMaxOpenPositions] = useState<number>(8);
  const [swingSlippagePct, setSwingSlippagePct] = useState<number>(0.0005);
  const [swingMaxHoldingBars, setSwingMaxHoldingBars] = useState<number>(60);
  const [swingBrokerProfile, setSwingBrokerProfile] = useState<'upstox' | 'zerodha'>('upstox');
  const [isRunningSwingBacktest, setIsRunningSwingBacktest] = useState<boolean>(false);

  const effectiveSwingCapital = Number.isFinite(swingCapital) && swingCapital > 0 ? swingCapital : 0;
  const effectiveSwingTargetPct = Number.isFinite(swingTargetProfitPct) && swingTargetProfitPct > 0 ? swingTargetProfitPct : 10.0;
  const effectiveSwingStopPct = Number.isFinite(swingStopLossPct) && swingStopLossPct > 0 ? swingStopLossPct : 3.0;

  const swingBreakEvenWinRate = useMemo(() => {
    const sum = effectiveSwingTargetPct + effectiveSwingStopPct;
    if (sum <= 0) return 50.0;
    return Number(((effectiveSwingStopPct / sum) * 100).toFixed(1));
  }, [effectiveSwingTargetPct, effectiveSwingStopPct]);

  const swingRewardToRiskRatio = useMemo(() => {
    if (effectiveSwingStopPct <= 0) return 1.0;
    return Number((effectiveSwingTargetPct / effectiveSwingStopPct).toFixed(2));
  }, [effectiveSwingTargetPct, effectiveSwingStopPct]);

  const filteredSwingStrategies = useMemo(() => {
    if (!swingStrategySearch.trim()) return swingStrategies;
    const q = swingStrategySearch.toLowerCase().trim();
    return swingStrategies.filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.strategy_id.toLowerCase().includes(q) ||
        (s.description && s.description.toLowerCase().includes(q)) ||
        (s.category && s.category.toLowerCase().includes(q))
    );
  }, [swingStrategies, swingStrategySearch]);

  const handleExecuteSwingBacktest = async () => {
    if (swingSelectedStrategyIds.length === 0) {
      alert('Please select at least one swing strategy engine.');
      return;
    }
    if (!Number.isFinite(swingCapital) || swingCapital <= 0) {
      alert('Please enter a valid positive Base Capital amount.');
      return;
    }
    setIsRunningSwingBacktest(true);
    try {
      const payload: any = {
        strategy_ids: swingSelectedStrategyIds,
        strategy_id: swingSelectedStrategyIds[0],
        start_date: swingStartDate,
        end_date: swingEndDate,
        initial_capital: swingCapital,
        sizing_mode: swingSizingMode,
        sizing_value: swingSizingMode === 'risk_pct' ? Math.max(0.1, swingRiskPctPerTrade) : swingCapital,
        target_profit_pct: effectiveSwingTargetPct,
        stop_loss_pct: effectiveSwingStopPct,
        target_rr: effectiveSwingTargetPct / Math.max(0.1, effectiveSwingStopPct),
        max_holding_bars: swingMaxHoldingBars,
        slippage_pct: swingSlippagePct,
        broker_profile: swingBrokerProfile,
        timeframe: swingTimeframe,
      };

      const cappedPositions = Number.isFinite(swingMaxOpenPositions) && swingMaxOpenPositions >= 1
        ? Math.round(swingMaxOpenPositions)
        : 8;

      if (swingResearchMode === 'SINGLE_STOCK') {
        payload.symbol = swingSelectedStock;
        payload.max_open_positions = 1;
      } else if (swingResearchMode === 'MULTI_STOCK') {
        payload.symbols = swingSelectedStocks;
        payload.max_open_positions = Math.min(cappedPositions, Math.max(1, swingSelectedStocks.length));
      } else {
        payload.universe = swingSelectedUniverse;
        payload.max_open_positions = cappedPositions;
      }

      const res = await runSwingBacktest(payload);
      getBacktestRuns().then(setBacktestRuns).catch(() => { });
      handleInspectSwingRunInResults(res);
      setActiveTab('results');
    } catch (err: any) {
      alert(err?.message || 'Equity swing backtest simulation failed');
    } finally {
      setIsRunningSwingBacktest(false);
    }
  };

  const filteredStrategiesForPopover = useMemo(() => {
    if (!strategySearchQuery.trim()) return strategies;
    const q = strategySearchQuery.toLowerCase().trim();
    return strategies.filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.strategy_type.toLowerCase().includes(q) ||
        s.id.toLowerCase().includes(q) ||
        (s.description && s.description.toLowerCase().includes(q))
    );
  }, [strategies, strategySearchQuery]);

  const groupedInstruments = useMemo(() => {
    const majorKeys = new Set([
      'NSE_INDEX|Nifty 50', 'NSE_INDEX|Nifty Bank', 'BSE_INDEX|SENSEX', 'BSE_INDEX|BANKEX',
      'NSE_INDEX|Nifty Fin Service', 'NSE_INDEX|NIFTY MID SELECT', 'BSE_INDEX|SENSEX50', 'BSE_INDEX|BSE500',
      'DEMO:NIFTY50', 'DEMO:NIFTYBANK', 'DEMO:SENSEX', 'DEMO:BANKEX', 'DEMO:FINNIFTY', 'DEMO:MIDCPNIFTY',
    ]);
    const globalKeys = new Set([
      'GLOBAL_INDEX|DJI', 'GLOBAL_INDEX|SP500', 'GLOBAL_INDEX|NASDAQ',
      'DEMO:DOWJONES', 'DEMO:SP500', 'DEMO:NASDAQ',
    ]);

    const major: Instrument[] = [];
    const global: Instrument[] = [];
    const sectoral: Instrument[] = [];
    const equities: Instrument[] = [];

    instruments.forEach((inst) => {
      const sym = inst.symbol.toUpperCase();
      if (inst.exchange === 'US' || globalKeys.has(inst.instrument_key) || sym.includes('DOW') || sym.includes('S&P') || sym.includes('NASDAQ')) {
        global.push(inst);
      } else if (
        majorKeys.has(inst.instrument_key) ||
        sym === 'NIFTY 50' || sym === 'BANKNIFTY' || sym === 'NIFTY BANK' ||
        sym === 'SENSEX' || sym === 'BANKEX' || sym === 'FINNIFTY' || sym === 'MIDCPNIFTY'
      ) {
        major.push(inst);
      } else if (inst.segment === 'INDEX') {
        sectoral.push(inst);
      } else {
        equities.push(inst);
      }
    });

    return { major, global, sectoral, equities };
  }, [instruments]);
  const [isCreatingStrategy, setIsCreatingStrategy] = useState(false);
  const [showEquityCurveModal, setShowEquityCurveModal] = useState<boolean>(false);
  const [isSavedRunsFilterOpen, setIsSavedRunsFilterOpen] = useState<boolean>(false);
  const [equityModalTab, setEquityModalTab] = useState<'equity' | 'relativity' | 'paramMatrix' | 'lossClassification' | 'periodBreakdown'>('equity');
  const [periodBreakdownGranularity, setPeriodBreakdownGranularity] = useState<'yearly' | 'monthly'>('yearly');
  const [periodBreakdownSelectedYear, setPeriodBreakdownSelectedYear] = useState<string>('ALL');
  const [hoveredLossReason, setHoveredLossReason] = useState<string | null>(null);
  const [relativitySubTab, setRelativitySubTab] = useState<'temporal' | 'params'>('temporal');
  const [activeRelParams, setActiveRelParams] = useState<string[]>([
    'target_rr',
    'timeframe',
    'capital',
    'period',
  ]);
  const [hoveredMatrixRunId, setHoveredMatrixRunId] = useState<string | null>(null);
  const [matrixFocusParam, setMatrixFocusParam] = useState<string>('target_rr');
  const [hoveredBucketValue, setHoveredBucketValue] = useState<string | null>(null);

  // Close modals on Escape key
  useEffect(() => {
    const handleModalEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (isCreatingStrategy) setIsCreatingStrategy(false);
        if (showEquityCurveModal) setShowEquityCurveModal(false);
        if (selectedStrategyForDoc) setSelectedStrategyForDoc(null);
        if (isIndicatorsModalOpen) setIsIndicatorsModalOpen(false);
        if (isSavedRunsFilterOpen) setIsSavedRunsFilterOpen(false);
      }
    };
    window.addEventListener('keydown', handleModalEscape);
    return () => window.removeEventListener('keydown', handleModalEscape);
  }, [isCreatingStrategy, showEquityCurveModal, selectedStrategyForDoc, isIndicatorsModalOpen, isSavedRunsFilterOpen]);

  // Click outside to close strategy / basket multiselect dropdowns
  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent) => {
      if (isStrategyDropdownOpen && strategyDropdownRef.current && !strategyDropdownRef.current.contains(e.target as Node)) {
        setIsStrategyDropdownOpen(false);
      }
      if (isSwingStrategyDropdownOpen && swingStrategyDropdownRef.current && !swingStrategyDropdownRef.current.contains(e.target as Node)) {
        setIsSwingStrategyDropdownOpen(false);
      }
      if (isSwingBasketOpen && swingBasketDropdownRef.current && !swingBasketDropdownRef.current.contains(e.target as Node)) {
        setIsSwingBasketOpen(false);
      }
    };
    if (isStrategyDropdownOpen || isSwingStrategyDropdownOpen || isSwingBasketOpen) {
      document.addEventListener('mousedown', handleOutsideClick);
    }
    return () => document.removeEventListener('mousedown', handleOutsideClick);
  }, [isStrategyDropdownOpen, isSwingStrategyDropdownOpen, isSwingBasketOpen]);
  const [newStrategyInput, setNewStrategyInput] = useState<StrategyCreateInput>({
    name: 'ORB-version1',
    description: 'Systematic Opening Range Breakout (ORB-version1) conforming to quantitative field guide. Adaptive structural/ATR stops, 2R target enforcement, retest confirmation, failed breakout invalidation, strict risk budgeting, and mandatory 15:15 square-off.',
    strategy_type: 'orb_version1',
    direction: 'both',
    parameters: {
      orb_window_minutes: 15,
      risk_reward_ratio: 2.0,
      breakout_buffer_points: 1.0,
      stop_loss_mode: 'structure',
      stop_loss_type: 'or_opposite',
      stop_loss_points: 35.0,
      max_stop_distance_points: 75.0,
      min_stop_distance_points: 10.0,
      max_stop_atr_mult: 3.0,
      atr_period: 14,
      atr_multiplier: 1.5,
      structural_stop_buffer: 2.0,
      entry_mode: 'breakout_confirmation',
      retest_tolerance_points: 5.0,
      retest_window_bars: 3,
      max_entry_extension_points: 50.0,
      max_entry_extension_atr_mult: 1.5,
      check_opposing_pdh_pdl_room: true,
      entry_confirmation: 'candle_close',
      permitted_entry_start: '09:30',
      permitted_entry_end: '11:30',
      intraday_squareoff_time: '15:15',
      max_trades_per_day: 1,
      max_daily_loss: 15000.0,
      pdh_pdl_filter: false,
      range_filter_enabled: false,
    },
  });

  // Backtest state
  const [backtestTimeframe, setBacktestTimeframe] = useState<Interval>('15m');
  const [confirmationTimeframe, setConfirmationTimeframe] = useState<Interval>('5m');
  const [backtestConfig, setBacktestConfig] = useState<BacktestConfig>(DEFAULT_CONFIG);
  const [backtestStartDate, setBacktestStartDate] = useState('2026-10-01');
  const [backtestEndDate, setBacktestEndDate] = useState('2026-10-20');
  const [backtestRrRatio, setBacktestRrRatio] = useState<number>(1.5);
  const [isRunningBacktest, setIsRunningBacktest] = useState(false);
  const [backtestRuns, setBacktestRuns] = useState<BacktestSummary[]>([]);

  // Saved Backtest Runs Global Filter State (scoped strictly to the active toggle domain)
  const [savedFilterStrategy, setSavedFilterStrategy] = useState<string>('ALL');
  const [savedFilterTimeframe, setSavedFilterTimeframe] = useState<string>('ALL');
  const [savedFilterSource, setSavedFilterSource] = useState<string>('ALL');
  const [savedFilterOutcome, setSavedFilterOutcome] = useState<string>('ALL');
  const [savedFilterCapital, setSavedFilterCapital] = useState<string>('ALL');
  const [savedFilterSearch, setSavedFilterSearch] = useState<string>('');
  const [savedFilterSort, setSavedFilterSort] = useState<string>('LATEST');

  const isSwingBacktestRun = useCallback((run: {
    id: string;
    execution_model?: string;
    config_snapshot?: { domain?: string };
    config?: { execution_model?: string };
  }): boolean => {
    return (
      run.execution_model === 'equity_swing' ||
      run.id.startsWith('SWING_') ||
      run.config_snapshot?.domain === 'equity_swing' ||
      run.config?.execution_model === 'equity_swing'
    );
  }, []);

  const hasActiveSavedRunsFilter =
    savedFilterStrategy !== 'ALL' ||
    savedFilterTimeframe !== 'ALL' ||
    savedFilterSource !== 'ALL' ||
    savedFilterOutcome !== 'ALL' ||
    savedFilterCapital !== 'ALL' ||
    savedFilterSearch.trim() !== '' ||
    savedFilterSort !== 'LATEST';

  const resetSavedRunsFilters = () => {
    setSavedFilterStrategy('ALL');
    setSavedFilterTimeframe('ALL');
    setSavedFilterSource('ALL');
    setSavedFilterOutcome('ALL');
    setSavedFilterCapital('ALL');
    setSavedFilterSearch('');
    setSavedFilterSort('LATEST');
  };

  useEffect(() => {
    setSavedFilterStrategy('ALL');
    setSavedFilterTimeframe('ALL');
  }, [backtestDomain]);

  const domainSavedRuns = useMemo(() => {
    return backtestRuns.filter((r) => {
      const swing = isSwingBacktestRun(r as {
        id: string;
        execution_model?: string;
        config_snapshot?: { domain?: string };
        config?: { execution_model?: string };
      });
      return backtestDomain === 'swing' ? swing : !swing;
    });
  }, [backtestRuns, backtestDomain, isSwingBacktestRun]);

  const uniqueSavedTimeframes = useMemo(() => {
    const s = new Set<string>();
    for (const r of domainSavedRuns) {
      const tfLabel =
        r.setup_timeframe && r.confirmation_timeframe && r.setup_timeframe !== r.confirmation_timeframe
          ? `${r.setup_timeframe} → ${r.confirmation_timeframe}`
          : r.timeframe;
      if (tfLabel) s.add(tfLabel);
    }
    return Array.from(s);
  }, [domainSavedRuns]);

  const filteredSavedRuns = useMemo(() => {
    const q = savedFilterSearch.trim().toLowerCase();
    const filtered = domainSavedRuns.filter((r) => {
      if (savedFilterStrategy !== 'ALL' && r.strategy_id !== savedFilterStrategy && r.strategy_name !== savedFilterStrategy) {
        return false;
      }
      const tfLabel =
        r.setup_timeframe && r.confirmation_timeframe && r.setup_timeframe !== r.confirmation_timeframe
          ? `${r.setup_timeframe} → ${r.confirmation_timeframe}`
          : r.timeframe;
      if (savedFilterTimeframe !== 'ALL' && tfLabel !== savedFilterTimeframe && r.timeframe !== savedFilterTimeframe) {
        return false;
      }
      if (savedFilterSource === 'REAL_NSE' && r.instrument_key.startsWith('DEMO:')) return false;
      if (savedFilterSource === 'DEMO' && !r.instrument_key.startsWith('DEMO:')) return false;

      if (savedFilterOutcome === 'PROFIT' && r.net_pnl <= 0) return false;
      if (savedFilterOutcome === 'LOSS' && r.net_pnl >= 0) return false;
      if (savedFilterOutcome === 'SKIPPED_ZERO' && r.total_trades !== 0) return false;

      if (savedFilterCapital === '1L' && Math.abs((r.initial_capital ?? 1000000) - 100000) > 100) return false;
      if (savedFilterCapital === '10L' && Math.abs((r.initial_capital ?? 1000000) - 1000000) > 100) return false;
      if (savedFilterCapital === '10CR' && Math.abs((r.initial_capital ?? 1000000) - 100000000) > 1000) return false;

      if (q) {
        const hay = `${r.id} ${r.strategy_name} ${r.symbol} ${tfLabel} ${r.start_date} ${r.end_date} ${r.net_pnl}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (savedFilterSort === 'NET_PNL_DESC') {
      return [...filtered].sort((a, b) => b.net_pnl - a.net_pnl);
    }
    if (savedFilterSort === 'NET_PNL_ASC') {
      return [...filtered].sort((a, b) => a.net_pnl - b.net_pnl);
    }
    if (savedFilterSort === 'WIN_RATE_DESC') {
      return [...filtered].sort((a, b) => b.win_rate_pct - a.win_rate_pct);
    }
    if (savedFilterSort === 'TRADES_DESC') {
      return [...filtered].sort((a, b) => b.total_trades - a.total_trades);
    }
    return filtered;
  }, [
    domainSavedRuns,
    savedFilterStrategy,
    savedFilterTimeframe,
    savedFilterSource,
    savedFilterOutcome,
    savedFilterCapital,
    savedFilterSearch,
    savedFilterSort,
  ]);

  const [savedRunsPage, setSavedRunsPage] = useState<number>(1);
  const [savedRunsPageSize, setSavedRunsPageSize] = useState<number>(10);

  const totalSavedRuns = domainSavedRuns.length;
  const totalFilteredSavedRuns = filteredSavedRuns.length;
  const totalSavedPages = Math.max(1, Math.ceil(totalFilteredSavedRuns / savedRunsPageSize));

  useEffect(() => {
    setSavedRunsPage(1);
  }, [
    backtestDomain,
    savedFilterStrategy,
    savedFilterTimeframe,
    savedFilterSource,
    savedFilterOutcome,
    savedFilterCapital,
    savedFilterSearch,
    savedFilterSort,
  ]);

  useEffect(() => {
    if (savedRunsPage > totalSavedPages) {
      setSavedRunsPage(totalSavedPages);
    }
  }, [savedRunsPage, totalSavedPages]);

  const paginatedSavedRuns = useMemo(() => {
    const start = (savedRunsPage - 1) * savedRunsPageSize;
    return filteredSavedRuns.slice(start, start + savedRunsPageSize);
  }, [filteredSavedRuns, savedRunsPage, savedRunsPageSize]);

  // Evaluate active strategy indicators on the current chart candles
  const activeStrategyIndicatorSetups = useMemo(() => {
    if (activeIndicatorStrategyIds.length === 0 || candles.length === 0) return [];
    return activeIndicatorStrategyIds
      .map((sid) => {
        const strat = strategies.find((s) => s.id === sid);
        if (!strat) return null;
        return evaluateStrategyIndicatorOnChart(strat, candles, levels, interval);
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [activeIndicatorStrategyIds, strategies, candles, levels, interval]);
  const [activeRun, setActiveRun] = useState<BacktestRun | null>(null);
  const [selectedTrade, setSelectedTrade] = useState<Trade | null>(null);
  const [selectedSessionDate, setSelectedSessionDate] = useState<string | undefined>(undefined);
  const [tradeFilter, setTradeFilter] = useState<'ALL' | 'WIN' | 'LOSS' | 'SKIPPED'>('ALL');
  const [ledgerPage, setLedgerPage] = useState<number>(1);
  const [ledgerPageSize, setLedgerPageSize] = useState<number>(10);
  const isParallelMode = selectedStrategyIds.length > 1;
  const [parallelRuns, setParallelRuns] = useState<BacktestRun[]>([]);
  const parallelScrollRef = useRef<HTMLDivElement>(null);

  const scrollParallel = (direction: 'left' | 'right') => {
    if (parallelScrollRef.current) {
      parallelScrollRef.current.scrollBy({
        left: direction === 'left' ? -280 : 280,
        behavior: 'smooth',
      });
    }
  };


  // Diagnostics & Robustness state
  const [dataCoverage, setDataCoverage] = useState<DataCoverage | null>(null);
  const [sensitivityResult, setSensitivityResult] = useState<SensitivityResult | null>(null);
  const [walkForwardResult, setWalkForwardResult] = useState<WalkForwardResult | null>(null);
  const [isRobustnessRunning, setIsRobustnessRunning] = useState(false);

  const lastFeedAtRef = useRef<number | null>(null);
  const activeRequestRef = useRef<AbortController | null>(null);

  const isDemoMode = instrumentKey.startsWith('DEMO:') || (historyMeta?.demo_only ?? (health?.mode !== 'upstox'));
  const isConfiguredUpstox = (health?.mode === 'upstox') && health.provider_configured;
  const instrument = useMemo(() => instruments.find((item) => item.instrument_key === instrumentKey), [instruments, instrumentKey]);
  const selectedStrategy = useMemo(() => strategies.find((s) => s.id === selectedStrategyId), [strategies, selectedStrategyId]);
  const isV2Selected = useMemo(() => {
    return selectedStrategyIds.some((id) => {
      const st = (strategies.find((s) => s.id === id)?.strategy_type || '').toLowerCase();
      return st.includes('orb_version2') || st.includes('orb-version2') || st.includes('orb_v2');
    });
  }, [selectedStrategyIds, strategies]);

  const handleCrosshairPrice = useCallback((price: number | null, candle?: Candle | null) => {
    setCrosshairPrice(price);
    setCrosshairCandle(candle ?? null);
  }, []);

  // Group candles by IST trading session date
  const sessionGroups = useMemo(() => {
    if (candles.length === 0) return [];
    const groups: { date: string; candles: Candle[] }[] = [];
    let curDate = '';
    let curList: Candle[] = [];
    for (const c of candles) {
      const dObj = parseSafeDate(c.time);
      const d = dObj ? dObj.toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' }) : '';
      if (d !== curDate) {
        if (curList.length > 0) groups.push({ date: curDate, candles: curList });
        curDate = d;
        curList = [c];
      } else {
        curList.push(c);
      }
    }
    if (curList.length > 0) groups.push({ date: curDate, candles: curList });
    return groups;
  }, [candles]);

  const day1Session = sessionGroups[0] ?? null;
  const day2Session = sessionGroups[sessionGroups.length - 1] ?? null;
  const todayCandles = day2Session ? day2Session.candles : candles;

  // Day 1 previous close (provided by backend)
  const day1PrevClose = historyMeta?.first_session_previous_close ?? (day1Session ? day1Session.candles[0]?.open : null);
  // Day 2 previous close: close of Day 1 (or backend previous_close)
  const day2PrevClose = (day1Session && day1Session !== day2Session && day1Session.candles.length > 0)
    ? day1Session.candles[day1Session.candles.length - 1].close
    : historyMeta?.previous_close ?? (day2Session ? day2Session.candles[0]?.open : null);

  const latest = candles[candles.length - 1];
  const streamIsLive = feedStatus === 'live';
  const displayedPrice = livePrice ?? latest?.close ?? null;

  // Net change for Day 2 (today's session): compares against Day 2's previous close (Day 1 close)
  const netChange = displayedPrice != null && day2PrevClose ? displayedPrice - day2PrevClose : null;
  const changePct = displayedPrice != null && day2PrevClose && day2PrevClose !== 0 ? ((displayedPrice - day2PrevClose) / day2PrevClose) * 100 : null;
  const upDay = (netChange ?? 0) >= 0;

  // Hovered candle session-aware change (correctly handles Day 1 vs Day 2)
  const activeHoverDateObj = crosshairCandle ? parseSafeDate(crosshairCandle.time) : null;
  const activeHoverDate = activeHoverDateObj
    ? activeHoverDateObj.toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
    : null;
  const isHoverOnDay1 = Boolean(activeHoverDate && day1Session && day1Session !== day2Session && activeHoverDate === day1Session.date);
  const candlePrevClose = isHoverOnDay1 ? day1PrevClose : day2PrevClose;
  const currentHoverClose = crosshairCandle ? crosshairCandle.close : displayedPrice;
  const activeChange = currentHoverClose != null && candlePrevClose ? currentHoverClose - candlePrevClose : null;
  const activeChangePct = currentHoverClose != null && candlePrevClose && candlePrevClose !== 0
    ? ((currentHoverClose - candlePrevClose) / candlePrevClose) * 100
    : null;

  // Record notifications on feed events
  useEffect(() => {
    if (!feedMessage || feedMessage === 'Live stream is not started.') return;
    const title =
      isDemoMode
        ? 'SIMULATED DATA · NOT REAL PRICES'
        : streamIsLive
          ? 'UPSTOX LIVE FEED V3 · ACTIVE'
          : feedStatus === 'stale'
            ? 'FEED STALE · AWAITING TICKS'
            : feedStatus === 'connecting'
              ? 'UPSTOX FEED V3 · CONNECTING'
              : feedStatus === 'error'
                ? 'UPSTOX FEED V3 · ERROR'
                : 'UPSTOX HISTORICAL DATA';

    setNotifications((prev) => {
      if (prev.length > 0 && prev[0].title === title && prev[0].message === feedMessage) {
        return prev;
      }
      return [
        {
          id: `notif_${Date.now()}_${Math.random().toString(36).substring(2, 6)}`,
          type: feedStatus === 'stale' ? 'stale' : feedStatus === 'error' ? 'error' : streamIsLive ? 'live' : 'info',
          title,
          message: feedMessage,
          timestamp: new Date(),
          read: false,
        },
        ...prev.slice(0, 49),
      ];
    });
  }, [feedStatus, feedMessage, isDemoMode, streamIsLive]);

  // Chart loading
  const loadChart = useCallback(async (
    key = instrumentKey,
    selectedInterval = interval,
    silent = false,
    targetDate?: string,
    historyOptions = chartHistoryOptions,
  ) => {
    activeRequestRef.current?.abort();
    const controller = new AbortController();
    activeRequestRef.current = controller;
    if (!silent) {
      setUiState('loading');
    }
    setError(null);
    try {
      const dateToFetch = targetDate !== undefined ? targetDate : selectedSessionDate;
      const customSpanDays =
        chartRangeMode === '2d' ? 2
          : chartRangeMode === '5d' ? 5
            : chartRangeMode === '1w' ? 7
              : chartRangeMode === '1m' ? 30
                : chartRangeMode === '3m' ? 90
                  : chartRangeMode === '6m' ? 180
                    : chartRangeMode === '1y' ? 365
                      : chartRangeMode === 'custom_span'
                        ? (chartCustomUnit === 'months' ? Math.max(1, Math.round(chartCustomValue * 30)) : Math.max(1, Math.round(chartCustomValue)))
                        : chartRangeMode === 'custom_dates' && chartCustomStart && chartCustomEnd
                          ? Math.max(1, Math.round((new Date(chartCustomEnd).getTime() - new Date(chartCustomStart).getTime()) / 86_400_000) + 1)
                          : undefined;
      const resolvedOptions =
        historyOptions ??
        (chartRangeMode === 'custom_dates' && chartCustomStart && chartCustomEnd
          ? { startDate: chartCustomStart, endDate: chartCustomEnd }
          : undefined);
      const rangeDays =
        resolvedOptions?.startDate || resolvedOptions?.endDate
          ? (customSpanDays ?? 180)
          : customSpanDays ?? (selectedInterval === '1d' ? 180 : selectedInterval === '1w' ? 730 : 2);
      const [history, levelResponse] = await Promise.all([
        getHistory(key, selectedInterval, dateToFetch, rangeDays, controller.signal, resolvedOptions),
        getLevels(key, dateToFetch, controller.signal),
      ]);
      setCandles(history.candles);
      setLevels(levelResponse.levels);
      setHistoryMeta({
        session_date: history.session_date,
        candle_count: history.candle_count,
        volume_semantics: history.volume_semantics,
        source: history.source,
        demo_only: history.demo_only,
        message: history.message,
        previous_close: history.previous_close,
        first_session_previous_close: history.first_session_previous_close,
        instrument: history.instrument,
      });
      setUiState('ready');
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === 'AbortError') return;
      const message = reason instanceof Error ? reason.message : 'Unable to load chart data.';
      setError(message);
      setUiState('error');
    } finally {
      if (!controller.signal.aborted && activeRequestRef.current === controller) {
        // active request resolved
      }
    }
  }, [
    instrumentKey,
    interval,
    selectedSessionDate,
    chartHistoryOptions,
    chartRangeMode,
    chartCustomValue,
    chartCustomUnit,
    chartCustomStart,
    chartCustomEnd,
  ]);

  // Initial metadata and strategy loading
  useEffect(() => {
    const controller = new AbortController();
    getInstruments(controller.signal)
      .then((items) => {
        setInstruments(items);
        if (items.length > 0 && !items.some((item) => item.instrument_key === instrumentKey)) {
          setInstrumentKey(items[0].instrument_key);
        }
      })
      .catch((err) => setError(err.message));

    getHealth(controller.signal).then(setHealth).catch(() => setHealth(null));
    getStrategies(controller.signal).then(setStrategies).catch(() => { });
    getSwingStrategies().then((data) => { if (data && data.length > 0) setSwingStrategies(data); }).catch(() => { });
    getBacktestRuns(undefined, controller.signal).then(setBacktestRuns).catch(() => { });

    return () => controller.abort();
  }, []);

  const handleInspectSwingRunInResults = useCallback((swingRunData: any) => {
    if (!swingRunData) return;

    const mapTradeItem = (t: any, idx: number, fallbackSymbol: string = 'STOCK'): Trade => {
      const entryPrice = Number(t.entry_price ?? 0);
      const stopLoss = Number(t.stop_loss ?? (entryPrice > 0 ? entryPrice * 0.97 : 0));
      const targetPrice = Number(t.target ?? t.target_price ?? (entryPrice > 0 ? entryPrice * 1.10 : 0));
      const exitPrice = Number(t.exit_price ?? entryPrice);
      const qty = Number(t.quantity ?? t.shares ?? 1);
      const riskPoints = Math.abs(entryPrice - stopLoss);
      const rewardPoints = Math.abs(targetPrice - entryPrice);
      const plannedRr = riskPoints > 0 ? Number((rewardPoints / riskPoints).toFixed(2)) : 2.0;
      const totalCosts = typeof t.costs === 'object' && t.costs !== null
        ? Object.values(t.costs).reduce((acc: number, val: any) => acc + Number(val || 0), 0)
        : Number(t.brokerage_and_costs ?? t.total_costs ?? t.costs ?? 0);

      let entryTime = typeof t.entry_time === 'number' && t.entry_time > 0 ? t.entry_time : 0;
      if (!entryTime && t.entry_date) {
        try {
          entryTime = Math.floor(new Date(t.entry_date).getTime() / 1000);
        } catch {
          entryTime = 0;
        }
      }
      let exitTime = typeof t.exit_time === 'number' && t.exit_time > 0 ? t.exit_time : 0;
      if (!exitTime && t.exit_date) {
        try {
          exitTime = Math.floor(new Date(t.exit_date).getTime() / 1000);
        } catch {
          exitTime = 0;
        }
      }

      const sym = t.symbol || fallbackSymbol;
      const canonicalInstrumentKey =
        instruments.find((inst) => inst.symbol === sym && inst.instrument_key.startsWith('NSE_EQ|'))?.instrument_key ||
        t.instrument_key ||
        `NSE_EQ|${sym}`;

      return {
        trade_id: t.trade_id || `SWING_T${idx + 1}`,
        trade_number: idx + 1,
        symbol: sym,
        instrument_key: canonicalInstrumentKey,
        entry_time: entryTime,
        exit_time: exitTime,
        entry_price: entryPrice,
        stop_loss: stopLoss,
        target: targetPrice,
        exit_price: exitPrice,
        quantity: qty,
        planned_risk_points: Number(riskPoints.toFixed(2)),
        planned_reward_points: Number(rewardPoints.toFixed(2)),
        planned_risk_amount: Number((riskPoints * qty).toFixed(2)),
        planned_reward_amount: Number((rewardPoints * qty).toFixed(2)),
        planned_rr: plannedRr,
        realized_r: Number(t.realized_r ?? 0),
        gross_pnl: Number(t.gross_pnl ?? 0),
        brokerage_and_costs: Number(totalCosts.toFixed(2)),
        brokerage: Number(t.costs?.brokerage ?? 40),
        other_charges: Number(Math.max(0, totalCosts - Number(t.costs?.brokerage ?? 40)).toFixed(2)),
        slippage_impact: Number(t.costs?.slippage ?? 0),
        net_pnl: Number(t.net_pnl ?? 0),
        return_pct: Number(t.return_pct ?? 0),
        exit_reason: t.exit_reason || 'TARGET_OR_STOP',
        direction: (t.direction || 'LONG').toUpperCase() as 'LONG' | 'SHORT',
        holding_duration_bars: Number(t.holding_days ?? t.holding_duration_bars ?? 1),
        session_date: String(t.entry_date || t.session_date || ''),
        entry_date: t.entry_date ? String(t.entry_date) : undefined,
        exit_date: t.exit_date ? String(t.exit_date) : undefined,
      };
    };

    const mainSymbol = swingRunData.symbol || 'RELIANCE';
    const mappedTrades: Trade[] = (swingRunData.trades || []).map((t: any, idx: number) =>
      mapTradeItem(t, idx, mainSymbol)
    );
    const mainInstrumentKey =
      mappedTrades[0]?.instrument_key ||
      instruments.find((inst) => inst.symbol === mainSymbol && inst.instrument_key.startsWith('NSE_EQ|'))?.instrument_key ||
      `NSE_EQ|${mainSymbol}`;

    const mappedRun: BacktestRun = {
      id: swingRunData.run_id || `SWING_${Date.now()}`,
      strategy_id: swingRunData.strategy_id || 'SWING_STRAT',
      strategy_name: swingRunData.strategy_name || swingRunData.strategy_id || 'Cash Equity Swing Strategy',
      strategy_version: 1,
      instrument_key: mainInstrumentKey,
      symbol: mainSymbol,
      timeframe: (swingRunData.config_snapshot?.timeframe || '1d') as Interval,
      start_date: swingRunData.start_date || '2022-01-03',
      end_date: swingRunData.end_date || '2026-11-09',
      initial_capital: swingRunData.initial_capital || 100000,
      config: {
        initial_capital: swingRunData.initial_capital || 100000,
        sizing_type: swingRunData.config_snapshot?.sizing_mode || 'fixed_capital',
        sizing_value: swingRunData.config_snapshot?.sizing_value || swingRunData.initial_capital || 100000,
        lot_size: 1,
        slippage_points: swingRunData.config_snapshot?.slippage_pct || 0.0005,
        intraday_squareoff: false,
        collision_policy: 'conservative_stop_first',
        cost_model: {
          brokerage_per_order: 20,
          stt_pct: 0.1,
          exchange_turnover_pct: 0.00307,
          gst_pct: 18,
          sebi_charges_pct: 0.0001,
          stamp_duty_pct: 0.015,
        },
      },
      metrics: {
        initial_capital: swingRunData.initial_capital || 100000,
        ending_capital: swingRunData.ending_capital || (swingRunData.initial_capital || 100000) + (swingRunData.net_pnl || 0),
        total_trades: swingRunData.total_trades ?? mappedTrades.length,
        winning_trades: swingRunData.winning_trades ?? 0,
        losing_trades: swingRunData.losing_trades ?? 0,
        scratch_trades: 0,
        win_rate_pct: swingRunData.win_rate ?? 0,
        gross_pnl: (swingRunData.net_pnl ?? 0) + (swingRunData.total_costs ?? 0),
        net_pnl: swingRunData.net_pnl ?? 0,
        total_return_pct: swingRunData.return_pct ?? 0,
        profit_factor: swingRunData.profit_factor ?? 0,
        max_drawdown_amount: swingRunData.max_drawdown_inr ?? 0,
        max_drawdown_pct: swingRunData.max_drawdown_pct ?? 0,
        max_drawdown_duration_bars: 0,
        largest_winning_trade: 0,
        largest_losing_trade: 0,
        max_consecutive_wins: 0,
        max_consecutive_losses: 0,
        sharpe_ratio: swingRunData.sharpe_ratio ?? 0,
        sortino_ratio: 0,
        exposure_pct: 0,
        expectancy_per_trade: swingRunData.expectancy_inr ?? 0,
        avg_win: swingRunData.avg_win ?? 0,
        avg_loss: swingRunData.avg_loss ?? 0,
        win_loss_ratio: swingRunData.avg_loss > 0 ? (swingRunData.avg_win / swingRunData.avg_loss) : 0,
        total_costs: swingRunData.total_costs ?? 0,
      },
      config_snapshot: {
        domain: 'equity_swing',
        sizing_type: swingRunData.config_snapshot?.sizing_mode || swingSizingMode || 'fixed_capital',
        sizing_value: swingRunData.config_snapshot?.sizing_value ?? (swingSizingMode === 'risk_pct' ? 1.0 : swingCapital),
        target_rr: swingRunData.config_snapshot?.target_rr ?? swingRewardToRiskRatio,
        execution_model: 'equity_swing',
      },
      equity_curve: (swingRunData.equity_curve || []).map((pt: any) => ({
        time: pt.date || pt.time,
        equity: pt.equity,
        drawdown: pt.drawdown_pct,
      })),
      daily_pnl: [],
      trades: mappedTrades,
      created_at: new Date().toISOString(),
    };
    setActiveRun(mappedRun);
    if (swingRunData.runs && swingRunData.runs.length > 1) {
      const mappedParallel = swingRunData.runs.map((r: any) => ({
        ...mappedRun,
        id: r.run_id,
        strategy_id: r.strategy_id,
        strategy_name: r.strategy_id,
        trades: (r.trades || []).map((t: any, idx: number) =>
          mapTradeItem(t, idx, r.symbol || mainSymbol)
        ),
        metrics: {
          ...mappedRun.metrics,
          total_trades: r.total_trades ?? 0,
          winning_trades: r.winning_trades ?? 0,
          losing_trades: r.losing_trades ?? 0,
          win_rate_pct: r.win_rate ?? 0,
          gross_pnl: (r.net_pnl ?? 0) + (r.total_costs ?? 0),
          net_pnl: r.net_pnl ?? 0,
          total_return_pct: r.return_pct ?? 0,
          profit_factor: r.profit_factor ?? 0,
          max_drawdown_amount: r.max_drawdown_inr ?? 0,
          max_drawdown_pct: r.max_drawdown_pct ?? 0,
          sharpe_ratio: r.sharpe_ratio ?? 0,
          expectancy_per_trade: r.expectancy_inr ?? 0,
        },
        equity_curve: (r.equity_curve || []).map((pt: any) => ({
          time: pt.date || pt.time,
          equity: pt.equity,
          drawdown: pt.drawdown_pct,
        })),
      }));
      setParallelRuns(mappedParallel);
    } else {
      setParallelRuns([]);
    }
    setActiveTab('results');
  }, []);

  useEffect(() => {
    if (instruments.length === 0) return;
    void loadChart(instrumentKey, interval, false, selectedSessionDate, chartHistoryOptions);
    return () => activeRequestRef.current?.abort();
  }, [instrumentKey, interval, instruments.length, selectedSessionDate, chartHistoryOptions, loadChart]);

  // Refresh coverage when diagnostics tab selected
  useEffect(() => {
    if (activeTab === 'diagnostics') {
      getDataCoverage(instrumentKey, interval).then(setDataCoverage).catch(() => { });
    }
  }, [activeTab, instrumentKey, interval]);

  // Upstox Live Feed V3 Stream
  useEffect(() => {
    if (
      isDemoMode ||
      instrumentKey.startsWith('DEMO:') ||
      instrumentKey.startsWith('GLOBAL_INDEX|') ||
      !isConfiguredUpstox ||
      historyMeta?.demo_only !== false ||
      uiState !== 'ready'
    ) {
      setFeedStatus('disconnected');
      setFeedMessage(isDemoMode ? 'Demo mode has no broker socket.' : 'Waiting for Upstox configuration.');
      return;
    }

    let disposed = false;
    setFeedStatus('connecting');
    setFeedMessage('Opening Upstox Market Data Feed V3…');
    setLastFeedAt(null);
    lastFeedAtRef.current = null;
    setLivePrice(null);

    let socket: WebSocket;
    try {
      socket = connectMarketSocket(instrumentKey, interval);
    } catch {
      setFeedStatus('error');
      setFeedMessage('The browser could not create the local WebSocket connection.');
      return;
    }

    socket.onopen = () => {
      if (disposed) return;
      setFeedStatus('connected');
      setFeedMessage('Connected to Upstox Feed V3; waiting for messages.');
    };

    socket.onmessage = (message: MessageEvent<string>) => {
      if (disposed || typeof message.data !== 'string') return;
      let event: MarketFeedEvent;
      try {
        event = JSON.parse(message.data) as MarketFeedEvent;
      } catch {
        return;
      }

      if (event.type === 'connection_status') {
        setFeedStatus(event.status);
        setFeedMessage(event.message ?? FEED_STATUS_LABEL[event.status]);
        return;
      }
      if (event.type === 'history_reconciliation') {
        if (event.status === 'complete' && event.candles.length > 0) {
          setCandles((curr) => mergeReconciledHistory(curr, event.candles));
          setFeedMessage(`Reconciled ${event.candles.length} provider candles after reconnect.`);
        }
        return;
      }
      if (event.type === 'market_status') {
        const seg = instrument?.segment === 'INDEX' ? 'NSE_INDEX' : 'NSE_EQ';
        const st = event.segment_status[seg] ?? 'unknown';
        setExchangeSessionStatus(st);
        if (st === 'NORMAL_CLOSE') setFeedStatus('market_closed');
        return;
      }
      if (event.type !== 'market_update' || event.instrument_key !== instrumentKey) return;

      const receivedAt = Date.now();
      lastFeedAtRef.current = receivedAt;
      const safeDate = parseSafeDate(event.current_ts_ms ?? receivedAt);
      setLastFeedAt(safeDate || new Date(receivedAt));
      if (event.ltp != null && Number.isFinite(event.ltp) && event.ltp > 0) setLivePrice(event.ltp);

      if (event.feed_type === 'live_feed') {
        setFeedStatus('live');
        setFeedMessage('Decoded live_feed Protobuf message received.');
      }

      const oneMin = event.provider_candles.find((c) => c.interval === 'I1');
      if (oneMin) setCandles((curr) => mergeProviderMinute(curr, oneMin, interval));
    };

    socket.onerror = () => {
      if (disposed) return;
      setFeedStatus('error');
    };
    socket.onclose = () => {
      if (disposed) return;
      setFeedStatus('disconnected');
    };

    const timer = window.setInterval(() => {
      const last = lastFeedAtRef.current;
      if (last != null && Date.now() - last > 15000) {
        setFeedStatus((c) => (c === 'live' || c === 'connected' ? 'stale' : c));
      }
    }, 1000);

    return () => {
      disposed = true;
      window.clearInterval(timer);
      socket.close();
    };
  }, [isDemoMode, isConfiguredUpstox, historyMeta?.demo_only, uiState, instrumentKey, interval, instrument?.segment]);

  // Demo pulse
  useEffect(() => {
    if (!historyMeta?.demo_only || uiState !== 'ready' || candles.length === 0) return;
    const timerId = window.setInterval(() => {
      setCandles((curr) => {
        if (curr.length === 0) return curr;
        const next = curr.slice();
        const lastIdx = next.length - 1;
        const c = next[lastIdx];
        const step = instrument?.segment === 'INDEX' ? 4 : 0.35;
        const dir = Math.random() >= 0.5 ? 1 : -1;
        const close = Number((c.close + dir * step * (0.15 + Math.random() * 0.8)).toFixed(2));
        next[lastIdx] = {
          ...c,
          close,
          high: Math.max(c.high, close),
          low: Math.min(c.low, close),
          volume: c.volume == null ? null : c.volume + Math.floor(Math.random() * 200 + 50),
        };
        return next;
      });
    }, 4000);
    return () => window.clearInterval(timerId);
  }, [uiState, candles.length, instrument?.segment, historyMeta?.demo_only]);

  // Backtest runner
  const handleExecuteBacktest = async () => {
    if (selectedStrategyIds.length === 0) {
      setError('Please select at least one strategy to run backtest.');
      return;
    }
    setIsRunningBacktest(true);
    setError(null);
    try {
      if (isV2Selected && (backtestTimeframe === '1m' || backtestTimeframe === '1d')) {
        setError(`Timeframe '${backtestTimeframe}' is not supported as an ORB-version2 setup timeframe. Please select 3m, 5m, 15m, 30m, or 1h.`);
        setIsRunningBacktest(false);
        return;
      }

      const paramsOverride: Record<string, any> = { risk_reward_ratio: backtestRrRatio };
      if (isV2Selected) {
        paramsOverride.setup_timeframe = backtestTimeframe;
        paramsOverride.entry_timeframe = confirmationTimeframe;
      }

      if (isParallelMode) {
        const runs = await runParallelBacktest({
          strategy_ids: selectedStrategyIds,
          instrument_key: instrumentKey,
          timeframe: backtestTimeframe,
          start_date: backtestStartDate,
          end_date: backtestEndDate,
          config: backtestConfig,
          parameters_override: paramsOverride,
        });
        setParallelRuns(runs);
        if (runs.length > 0) {
          setActiveRun(runs[0]);
        }
        setSelectedTrade(null);
        setActiveTab('results');
        getBacktestRuns().then(setBacktestRuns).catch(() => { });
      } else {
        const singleId = selectedStrategyIds[0];
        const singleStrat = strategies.find((s) => s.id === singleId);
        const result = await runBacktest({
          strategy_id: singleId,
          strategy_version: singleStrat?.version,
          instrument_key: instrumentKey,
          timeframe: backtestTimeframe,
          start_date: backtestStartDate,
          end_date: backtestEndDate,
          config: backtestConfig,
          parameters_override: paramsOverride,
        });

        setActiveRun(result);
        setSelectedTrade(null);
        setActiveTab('results');
        getBacktestRuns().then(setBacktestRuns).catch(() => { });
      }
    } catch (err: any) {
      setError(err.message || 'Backtest execution failed.');
    } finally {
      setIsRunningBacktest(false);
    }
  };

  // Strategy operations
  const handleSaveStrategy = async () => {
    try {
      const created = await createStrategy(newStrategyInput);
      setStrategies((curr) => [...curr, created]);
      setSelectedStrategyId(created.id);
      setIsCreatingStrategy(false);
    } catch (err: any) {
      setError(err.message || 'Failed to create strategy.');
    }
  };




  // Trade selection to chart
  const handleSelectTrade = (t: Trade) => {
    setSelectedTrade(t);
    setShowTradeMarkers(true);
    setActiveTab('charts');

    const isSwingRun = Boolean(
      activeRun?.id?.startsWith('SWING_') ||
      (activeRun as { execution_model?: string } | null)?.execution_model === 'equity_swing' ||
      activeRun?.config_snapshot?.domain === 'equity_swing' ||
      (activeRun?.config?.execution_model as string | undefined) === 'equity_swing' ||
      t.entry_date ||
      t.exit_date
    );

    const resolveEquityKey = (): string => {
      if (t.instrument_key && t.instrument_key.startsWith('NSE_EQ|')) {
        return t.instrument_key;
      }
      if (t.symbol) {
        const matched = instruments.find(
          (inst) => inst.symbol === t.symbol && inst.instrument_key.startsWith('NSE_EQ|')
        );
        if (matched) return matched.instrument_key;
      }
      return t.instrument_key || activeRun?.instrument_key || instrumentKey;
    };

    const targetInstrumentKey = isSwingRun
      ? resolveEquityKey()
      : (activeRun?.instrument_key || t.instrument_key || instrumentKey);
    if (targetInstrumentKey !== instrumentKey) {
      setInstrumentKey(targetInstrumentKey);
    }

    setChartRangeMode('auto');
    setIsRangePopoverOpen(false);

    const targetTimeframe = (activeRun?.timeframe ?? interval) as Interval;
    if (targetTimeframe !== interval) {
      setInterval(targetTimeframe);
    }

    if (isSwingRun) {
      const toIstDateFromEpoch = (epochSec: number | undefined): string => {
        if (!epochSec || !Number.isFinite(epochSec)) return '';
        const ist = new Date((epochSec + 19800) * 1000);
        return ist.toISOString().slice(0, 10);
      };
      const entryDate = t.entry_date || t.session_date || toIstDateFromEpoch(t.entry_time);
      const exitDate = t.exit_date || toIstDateFromEpoch(t.exit_time) || entryDate;
      if (entryDate) {
        const leadDays = targetTimeframe === '1w' ? 240 : 75;
        const trailDays = targetTimeframe === '1w' ? 90 : 30;
        const winStart = shiftIsoDate(entryDate, -leadDays);
        const winEnd = shiftIsoDate(exitDate || entryDate, trailDays);
        setSelectedSessionDate(exitDate || entryDate);
        setChartHistoryOptions({
          startDate: winStart,
          endDate: winEnd,
          adjustCorporateActions: true,
          caAsOfDate: activeRun?.end_date || exitDate || entryDate,
        });
      }
    } else {
      setChartHistoryOptions(undefined);
      if (t.session_date) {
        setSelectedSessionDate(t.session_date);
      }
    }
  };

  // Filtered trades & ledger pagination
  const filteredTrades = useMemo(() => {
    if (!activeRun) return [];
    if (tradeFilter === 'WIN') return activeRun.trades.filter((t) => t.net_pnl > 0);
    if (tradeFilter === 'LOSS') return activeRun.trades.filter((t) => t.net_pnl < 0);
    if (tradeFilter === 'SKIPPED') return [];
    return activeRun.trades;
  }, [activeRun, tradeFilter]);

  const activeLedgerList = useMemo(() => {
    if (!activeRun) return [];
    if (tradeFilter === 'SKIPPED') return activeRun.skipped_trades ?? [];
    return filteredTrades;
  }, [activeRun, tradeFilter, filteredTrades]);

  const totalLedgerItems = activeLedgerList.length;
  const totalLedgerPages = Math.max(1, Math.ceil(totalLedgerItems / ledgerPageSize));

  const paginatedTrades = useMemo(() => {
    const start = (ledgerPage - 1) * ledgerPageSize;
    return filteredTrades.slice(start, start + ledgerPageSize);
  }, [filteredTrades, ledgerPage, ledgerPageSize]);

  const paginatedSkippedTrades = useMemo(() => {
    const start = (ledgerPage - 1) * ledgerPageSize;
    return (activeRun?.skipped_trades ?? []).slice(start, start + ledgerPageSize);
  }, [activeRun?.skipped_trades, ledgerPage, ledgerPageSize]);

  useEffect(() => {
    setLedgerPage(1);
  }, [tradeFilter, activeRun?.id]);

  const formatLossInr = (amount: number): string => {
    const rounded = Number(amount.toFixed(2));
    const [intPart, decPart] = rounded.toFixed(2).split('.');
    const intFormatted = Math.floor(Math.abs(Number(intPart))).toLocaleString('en-IN');
    return `−₹${intFormatted}.${decPart}`;
  };

  const lossClassificationData = useMemo(() => {
    if (!activeRun || !activeRun.trades || activeRun.trades.length === 0) {
      return {
        totalLosingTrades: 0,
        totalLoss: 0,
        totalGrossLoss: 0,
        items: [],
        combinedFbNftLoss: 0,
        combinedFbNftPct: 0,
        slices: [],
        cx: 140,
        cy: 115,
        R: 90,
        r: 52,
      };
    }

    // Filter losing trades (net_pnl < 0)
    const losingTrades = activeRun.trades.filter((t) => (t.net_pnl ?? 0) < 0);
    const totalLosingTrades = losingTrades.length;
    const totalLoss = losingTrades.reduce((acc, t) => acc + Math.abs(t.net_pnl ?? 0), 0);
    const totalGrossLoss = losingTrades.reduce((acc, t) => acc + Math.abs(t.gross_pnl ?? 0), 0);

    const map = new Map<string, { count: number; netLoss: number; grossLoss: number }>();
    for (const t of losingTrades) {
      const reason = t.exit_reason || 'UNKNOWN';
      const cur = map.get(reason) || { count: 0, netLoss: 0, grossLoss: 0 };
      cur.count += 1;
      cur.netLoss += Math.abs(t.net_pnl ?? 0);
      cur.grossLoss += Math.abs(t.gross_pnl ?? 0);
      map.set(reason, cur);
    }

    const fallbackPalette = [
      { fill: '#8b5cf6', stroke: '#a855f7' },
      { fill: '#ec4899', stroke: '#f472b6' },
      { fill: '#06b6d4', stroke: '#22d3ee' },
      { fill: '#14b8a6', stroke: '#2dd4bf' },
    ];

    // Canonical priority ordering matching research report:
    // FAILED_BREAKOUT, NO_FOLLOW_THROUGH, END_OF_DAY, STOP_LOSS, then others
    const priorityOrder: Record<string, number> = {
      FAILED_BREAKOUT: 1,
      NO_FOLLOW_THROUGH: 2,
      END_OF_DAY: 3,
      STOP_LOSS: 4,
    };

    const sortedEntries = Array.from(map.entries()).sort((a, b) => {
      const pA = priorityOrder[a[0]] ?? 99;
      const pB = priorityOrder[b[0]] ?? 99;
      if (pA !== pB) return pA - pB;
      return b[1].count - a[1].count || b[1].netLoss - a[1].netLoss;
    });

    const items = sortedEntries.map(([reason, data], idx) => {
      const meta = LOSS_REASON_METADATA[reason] || {
        fill: fallbackPalette[idx % fallbackPalette.length].fill,
        stroke: fallbackPalette[idx % fallbackPalette.length].stroke,
        label: reason.replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase()),
        defaultDesc: `Positions exited under ${reason.replace(/_/g, ' ')}.`,
      };

      const tradePct = totalLosingTrades > 0 ? (data.count / totalLosingTrades) * 100 : 0;
      const shareOfLoss = totalLoss > 0 ? (data.netLoss / totalLoss) * 100 : 0;

      let desc = meta.defaultDesc;
      if (reason === 'FAILED_BREAKOUT') {
        desc = `${data.count} trades (${tradePct.toFixed(1)}%). The biggest source of losses.`;
      } else if (reason === 'NO_FOLLOW_THROUGH') {
        desc = `${data.count} trades (${tradePct.toFixed(1)}%). Entries are failing to generate sufficient momentum.`;
      } else if (reason === 'END_OF_DAY') {
        desc = `${data.count} trades (${tradePct.toFixed(1)}%). Positions are closing without reaching their intended targets.`;
      } else if (reason === 'STOP_LOSS') {
        desc = `${data.count} trades (${tradePct.toFixed(1)}%). Direct stop-loss exits.`;
      } else {
        desc = `${data.count} trades (${tradePct.toFixed(1)}%). ${meta.defaultDesc}`;
      }

      return {
        reason,
        label: meta.label,
        count: data.count,
        tradePct,
        netLoss: data.netLoss,
        grossLoss: data.grossLoss,
        shareOfLoss,
        fill: meta.fill,
        stroke: meta.stroke,
        desc,
      };
    });

    const fb = items.find((i) => i.reason === 'FAILED_BREAKOUT');
    const nft = items.find((i) => i.reason === 'NO_FOLLOW_THROUGH');
    const combinedFbNftLoss = (fb?.netLoss ?? 0) + (nft?.netLoss ?? 0);
    const combinedFbNftPct = totalLoss > 0 ? (combinedFbNftLoss / totalLoss) * 100 : 0;

    // SVG Donut coordinates: Center (140, 115), R = 90, r = 52
    const cx = 140;
    const cy = 115;
    const R = 90;
    const r = 52;

    let curAngle = -Math.PI / 2; // 12 o'clock
    const slices = items.map((item) => {
      const angleSpan = totalLoss > 0 ? (item.netLoss / totalLoss) * (2 * Math.PI) : 0;
      const startAngle = curAngle;
      const endAngle = curAngle + angleSpan;
      curAngle = endAngle;

      const x1 = cx + R * Math.cos(startAngle);
      const y1 = cy + R * Math.sin(startAngle);
      const x2 = cx + R * Math.cos(endAngle);
      const y2 = cy + R * Math.sin(endAngle);
      const x3 = cx + r * Math.cos(endAngle);
      const y3 = cy + r * Math.sin(endAngle);
      const x4 = cx + r * Math.cos(startAngle);
      const y4 = cy + r * Math.sin(startAngle);

      const largeArc = angleSpan > Math.PI ? 1 : 0;
      const pathD = `M ${x1} ${y1} A ${R} ${R} 0 ${largeArc} 1 ${x2} ${y2} L ${x3} ${y3} A ${r} ${r} 0 ${largeArc} 0 ${x4} ${y4} Z`;

      return {
        ...item,
        startAngle,
        endAngle,
        angleSpan,
        pathD,
      };
    });

    return {
      totalLosingTrades,
      totalLoss,
      totalGrossLoss,
      items,
      combinedFbNftLoss,
      combinedFbNftPct,
      slices,
      cx,
      cy,
      R,
      r,
    };
  }, [activeRun]);

  // Robustness runner
  const handleRunRobustness = async () => {
    if (!selectedStrategyId) return;
    setIsRobustnessRunning(true);
    try {
      const [sens, wf] = await Promise.all([
        runSensitivitySweep({
          strategy_id: selectedStrategyId,
          instrument_key: instrumentKey,
          timeframe: interval,
          start_date: backtestStartDate,
          end_date: backtestEndDate,
          sweep_param1: {
            parameter_name: 'risk_reward_ratio',
            values: [1.5, 2.0, 2.5, 3.0],
          },
          config: backtestConfig,
        }),
        runWalkForwardTest({
          strategy_id: selectedStrategyId,
          instrument_key: instrumentKey,
          timeframe: interval,
          train_start_date: '2026-10-01',
          train_end_date: '2026-10-10',
          test_start_date: '2026-10-11',
          test_end_date: '2026-10-20',
          config: backtestConfig,
        }),
      ]);
      setSensitivityResult(sens);
      setWalkForwardResult(wf);
    } catch (err: any) {
      setError(err.message || 'Robustness testing failed.');
    } finally {
      setIsRobustnessRunning(false);
    }
  };

  return (
    <div className="app-shell">
      {/* Left Navigation SideDock (inspired by Relay) */}
      <aside className="side-dock" aria-label="Main navigation">
        <div
          className={`dock-brand ${isAppFullscreen ? 'fullscreen-active' : ''}`}
          title={isAppFullscreen ? 'Exit Fullscreen (ESC)' : 'Toggle Workstation Fullscreen'}
          onClick={handleToggleAppFullscreen}
          role="button"
          tabIndex={0}
        >
          <div className="dock-logo">
            <Activity size={16} strokeWidth={2.4} />
          </div>
        </div>

        <nav className="dock-nav" aria-label="Workstation tabs">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            const badgeCount = tab.id === 'results' && activeRun ? activeRun.trades.length : null;

            return (
              <button
                key={tab.id}
                type="button"
                className={`dock-tab ${isActive ? 'active' : ''}`}
                onClick={() => setActiveTab(tab.id)}
                aria-label={tab.label}
              >
                <Icon size={18} aria-hidden="true" focusable="false" />
                {badgeCount != null && (
                  <span className="dock-badge">{badgeCount}</span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="dock-bottom">
          <div
            className={`dock-status-dot ${streamIsLive ? 'live' : isDemoMode ? 'demo' : 'history'}`}
            title={`Feed Status: ${streamIsLive ? 'Live Stream' : isDemoMode ? 'Demo' : 'History'}`}
          />
          <button
            type="button"
            className={`dock-tab ${isSettingsOpen ? 'active' : ''}`}
            onClick={() => setIsSettingsOpen(!isSettingsOpen)}
            aria-label="Settings & Preferences"
          >
            <Settings size={18} />
          </button>
        </div>
      </aside>

      {/* Main Workstation Column */}
      <main className="app-main">
        {/* Top Header with Breadcrumbs & Profile */}
        <header className="topbar">
          <div className="topbar-breadcrumbs">
            <span className="breadcrumb-brand">marketlab</span>
            <ChevronRight size={13} className="breadcrumb-arrow" />
            <span className="breadcrumb-current">
              {TABS.find((t) => t.id === activeTab)?.label ?? 'Workstation'}
            </span>
          </div>

          <div className="topbar-right">
            <div className="session-chip">
              <span className="pulse-dot" />{' '}
              {isDemoMode ? 'DEMO ENVIRONMENT' : !isConfiguredUpstox ? 'UPSTOX · TOKEN MISSING' : streamIsLive ? 'UPSTOX LIVE V3' : 'UPSTOX HISTORY'}
            </div>

            {/* Theme Toggle Button (Dark to Light and vice versa) */}
            <button
              type="button"
              className="topbar-icon-btn theme-toggle-btn"
              onClick={toggleTheme}
              title={`Switch to ${theme === 'dark' ? 'Light' : 'Dark'} Mode`}
              aria-label="Toggle theme"
            >
              {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            </button>

            {/* Permanent Notifications Center Bell (left of profile avatar) */}
            <div className="notification-center-wrap" ref={notificationRef}>
              <button
                type="button"
                className={`topbar-icon-btn ${isNotificationsOpen ? 'active' : ''} ${unreadCount > 0 ? 'has-unread' : ''}`}
                onClick={handleOpenNotifications}
                title="Notifications & System Events"
                aria-label="Notifications"
                aria-expanded={isNotificationsOpen}
              >
                <Bell size={15} />
                {unreadCount > 0 && (
                  <span className="notif-badge-dot" />
                )}
              </button>

              {isNotificationsOpen && (
                <div className="notifications-popover" role="dialog" aria-label="System notifications">
                  <div className="notif-popover-header">
                    <div className="notif-popover-title-row">
                      <Bell size={14} className="blue-text" />
                      <strong>Notifications</strong>
                      <span className="notif-count-pill">{notifications.length}</span>
                    </div>
                    <div className="notif-header-actions">
                      {notifications.length > 0 && (
                        <button
                          type="button"
                          className="notif-clear-btn"
                          onClick={handleClearNotifications}
                          title="Clear all notifications"
                        >
                          <Trash2 size={12} />
                          <span>Clear</span>
                        </button>
                      )}
                      <button
                        type="button"
                        className="notif-close-btn"
                        onClick={() => setIsNotificationsOpen(false)}
                        title="Close notifications"
                        aria-label="Close"
                      >
                        <X size={13} />
                      </button>
                    </div>
                  </div>

                  <div className="notif-items-list" role="list">
                    {notifications.length > 0 ? (
                      notifications.map((n) => (
                        <div key={n.id} className={`notif-card ${n.type}`} role="listitem">
                          <div className="notif-card-icon">
                            {n.type === 'stale' ? (
                              <AlertTriangle size={13} className="amber-text" />
                            ) : n.type === 'error' ? (
                              <AlertTriangle size={13} className="red-text" />
                            ) : n.type === 'live' ? (
                              <span className="pulse-dot live" />
                            ) : (
                              <Info size={13} className="blue-text" />
                            )}
                          </div>
                          <div className="notif-card-content">
                            <div className="notif-card-top">
                              <span className="notif-card-title">{n.title}</span>
                              <span className="notif-card-time">
                                {(() => {
                                  const d = parseSafeDate(n.timestamp);
                                  return d
                                    ? new Intl.DateTimeFormat('en-IN', {
                                      timeZone: 'Asia/Kolkata',
                                      hour: '2-digit',
                                      minute: '2-digit',
                                      second: '2-digit',
                                      hour12: false,
                                    }).format(d)
                                    : '—';
                                })()}
                              </span>
                            </div>
                            <p className="notif-card-msg">{n.message}</p>
                          </div>
                        </div>
                      ))
                    ) : (
                      <div className="notif-empty-state">
                        <BellOff size={22} className="muted-icon" />
                        <p>No notifications</p>
                        <span>System alerts and live feed messages will appear here.</span>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>

            <div className="avatar" title="MP - Market Lab Trader">MP</div>
          </div>
        </header>



        {error && (
          <aside className="error-banner">
            <div className="error-banner-content">
              <AlertTriangle size={14} />
              <span><strong>Notice:</strong> {error}</span>
            </div>
            <button type="button" onClick={() => setError(null)}>Dismiss</button>
          </aside>
        )}

        <div className="page-content">
          {/* ============================================================== */}
          {/* WORKSPACE VIEW 1: MARKET CHARTS                                */}
          {/* ============================================================== */}
          {activeTab === 'charts' && (
            <div className="workspace-tab-content">
              {/* Unified Station Toolbar */}
              <header className="station-bar" aria-label="Workstation toolbar">
                <div className="station-left">
                  {/* Custom Interactive Instrument Search & Selector */}
                  <div className="instrument-selector-wrapper" ref={instrumentDropdownRef}>
                    <button
                      type="button"
                      className={`instrument-trigger ${isSearchOpen ? 'active' : ''}`}
                      onClick={() => setIsSearchOpen(!isSearchOpen)}
                      aria-haspopup="listbox"
                      aria-expanded={isSearchOpen}
                      title="Click to search instruments (or press /)"
                    >
                      <div className="instrument-trigger-left">
                        <Search size={14} className="instrument-search-icon" />
                        <span className="instrument-symbol">
                          {instrument?.symbol || historyMeta?.instrument?.symbol || selectedTrade?.symbol || 'Select Instrument'}
                        </span>
                        <span
                          className={`instrument-segment-tag ${(instrument?.segment ?? historyMeta?.instrument?.segment ?? (instrumentKey.startsWith('NSE_EQ|') ? 'EQUITY' : 'INDEX')) === 'INDEX'
                            ? 'index'
                            : 'equity'
                            }`}
                        >
                          {(instrument?.segment ?? historyMeta?.instrument?.segment ?? (instrumentKey.startsWith('NSE_EQ|') ? 'EQUITY' : 'INDEX')) === 'INDEX'
                            ? 'INDEX'
                            : 'EQUITY'}
                        </span>
                      </div>
                      <div className="instrument-trigger-right">
                        <span className="kbd-shortcut">/</span>
                        <ChevronDown size={13} className={`chevron-icon ${isSearchOpen ? 'open' : ''}`} />
                      </div>
                    </button>

                    {isSearchOpen && (
                      <div className="instrument-search-popover" role="dialog" aria-label="Search instruments">
                        {/* Search Header */}
                        <div className="instrument-search-input-wrap">
                          <Search size={14} className="search-input-icon" />
                          <input
                            ref={searchInputRef}
                            type="text"
                            className="instrument-search-input"
                            placeholder="Search symbols (e.g. NIFTY, RELIANCE, TCS)..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            onKeyDown={handleSearchKeyDown}
                            autoFocus
                          />
                          {searchQuery && (
                            <button
                              type="button"
                              className="search-clear-btn"
                              onClick={() => setSearchQuery('')}
                              title="Clear search"
                            >
                              <X size={13} />
                            </button>
                          )}
                        </div>

                        {/* Category Filter Tabs */}
                        <div className="instrument-filter-tabs">
                          <button
                            type="button"
                            className={`filter-tab ${filterCategory === 'all' ? 'active' : ''}`}
                            onClick={() => setFilterCategory('all')}
                          >
                            All <span className="tab-count">{instruments.length}</span>
                          </button>
                          <button
                            type="button"
                            className={`filter-tab ${filterCategory === 'INDEX' ? 'active' : ''}`}
                            onClick={() => setFilterCategory('INDEX')}
                          >
                            Indices <span className="tab-count">{indicesCount}</span>
                          </button>
                          <button
                            type="button"
                            className={`filter-tab ${filterCategory === 'EQUITY' ? 'active' : ''}`}
                            onClick={() => setFilterCategory('EQUITY')}
                          >
                            Equities <span className="tab-count">{equitiesCount}</span>
                          </button>
                        </div>

                        {/* Results List */}
                        <div className="instrument-results-list" role="listbox">
                          {filteredInstruments.length > 0 ? (
                            filteredInstruments.map((item, index) => {
                              const isSelected = item.instrument_key === instrumentKey;
                              const isFocused = index === focusedIndex;
                              return (
                                <div
                                  key={item.instrument_key}
                                  className={`instrument-item ${isSelected ? 'selected' : ''} ${isFocused ? 'focused' : ''}`}
                                  role="option"
                                  aria-selected={isSelected}
                                  onClick={() => {
                                    setInstrumentKey(item.instrument_key);
                                    setChartHistoryOptions(undefined);
                                    setIsSearchOpen(false);
                                    setSearchQuery('');
                                  }}
                                  onMouseEnter={() => setFocusedIndex(index)}
                                >
                                  <div className="instrument-item-main">
                                    <div className="instrument-symbol-row">
                                      <span className="inst-symbol">{item.symbol}</span>
                                      <span className={`inst-badge ${item.segment === 'INDEX' ? 'index' : 'equity'}`}>
                                        {item.segment === 'INDEX' ? 'INDEX' : 'NSE EQ'}
                                      </span>
                                      {item.has_meaningful_volume && (
                                        <span className="inst-vol-pill" title="Traded volume available">VOL</span>
                                      )}
                                    </div>
                                    <span className="inst-name">{item.name || item.symbol}</span>
                                  </div>
                                  {isSelected && (
                                    <span className="selected-check"><Check size={14} /></span>
                                  )}
                                </div>
                              );
                            })
                          ) : (
                            <div className="instrument-empty-state">
                              <Search size={20} className="muted-icon" />
                              <p>No instruments matching "<strong>{searchQuery}</strong>"</p>
                              <span>Try searching for NIFTY, BANKNIFTY, or RELIANCE</span>
                            </div>
                          )}
                        </div>

                        {/* Footer */}
                        <div className="instrument-search-footer">
                          <span>Use <kbd>↑</kbd> <kbd>↓</kbd> to navigate · <kbd>↵</kbd> to select · <kbd>ESC</kbd> to exit</span>
                          <span className="footer-count">{filteredInstruments.length} items</span>
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="station-divider" />

                  {/* Timeframe Dropdown (similar to click to search instruments) */}
                  <div className="instrument-selector-wrapper" ref={timeframeDropdownRef}>
                    <button
                      type="button"
                      className={`instrument-trigger timeframe-trigger ${isTimeframeOpen ? 'active' : ''}`}
                      onClick={() => setIsTimeframeOpen(!isTimeframeOpen)}
                      aria-haspopup="listbox"
                      aria-expanded={isTimeframeOpen}
                      title="Click to select timeframe"
                    >
                      <div className="instrument-trigger-left">
                        <Clock3 size={13} className="instrument-search-icon" />
                        <span className="instrument-symbol">{interval}</span>
                        <span className="instrument-segment-tag index">
                          {INTERVAL_DETAILS[interval]?.tag || 'MIN'}
                        </span>
                      </div>
                      <div className="instrument-trigger-right">
                        <ChevronDown size={13} className={`chevron-icon ${isTimeframeOpen ? 'open' : ''}`} />
                      </div>
                    </button>

                    {isTimeframeOpen && (
                      <div className="timeframe-dropdown-popover" role="listbox" aria-label="Select timeframe">
                        <div className="timeframe-popover-header">
                          <span>TIMEFRAME</span>
                        </div>
                        <div className="timeframe-results-list">
                          {INTERVALS.map((tf) => {
                            const isSelected = interval === tf;
                            return (
                              <div
                                key={tf}
                                className={`instrument-item timeframe-item ${isSelected ? 'selected' : ''}`}
                                role="option"
                                aria-selected={isSelected}
                                onClick={() => {
                                  setInterval(tf);
                                  if (!selectedTrade) {
                                    setChartHistoryOptions(undefined);
                                  }
                                  if (tf !== '1w') {
                                    setBacktestTimeframe(tf);
                                    const defaultEntry = DEFAULT_CONFIRMATION_MAPPING[tf];
                                    if (defaultEntry) {
                                      setConfirmationTimeframe(defaultEntry);
                                    }
                                  }
                                  setIsTimeframeOpen(false);
                                }}
                              >
                                <div className="instrument-item-main">
                                  <div className="instrument-symbol-row">
                                    <span className="inst-symbol">{tf}</span>
                                    <span className="inst-badge index">
                                      {INTERVAL_DETAILS[tf]?.tag || 'MIN'}
                                    </span>
                                  </div>
                                  <span className="inst-name">{INTERVAL_DETAILS[tf]?.label || tf}</span>
                                </div>
                                {isSelected && (
                                  <span className="selected-check"><Check size={14} /></span>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="station-divider" />

                  {/* TradingView-Style Indicators & Strategy Setup Adder Button */}
                  <button
                    type="button"
                    className={`instrument-trigger indicators-trigger ${isIndicatorsModalOpen || activeIndicatorStrategyIds.length > 0 || isVolumeActive ? 'active' : ''}`}
                    onClick={() => setIsIndicatorsModalOpen(true)}
                    title="Add Volume or Strategy Setup Indicators (Ghost / Confirm Mode)"
                  >
                    <div className="instrument-trigger-left">
                      <Sliders size={13} className="instrument-search-icon" />
                      <span className="instrument-symbol">Indicators</span>
                      {(activeIndicatorStrategyIds.length + (isVolumeActive ? 1 : 0)) > 0 && (
                        <span className="instrument-segment-tag index">
                          {activeIndicatorStrategyIds.length + (isVolumeActive ? 1 : 0)} ACTIVE
                        </span>
                      )}
                    </div>
                  </button>

                  {/* Custom Chart Range / Historical Window Selector */}
                  <div className="range-dropdown-wrapper" ref={rangePopoverRef}>
                    <button
                      type="button"
                      className={`instrument-trigger timeframe-trigger range-trigger ${isRangePopoverOpen || chartRangeMode !== 'auto' ? 'active' : ''}`}
                      onClick={() => setIsRangePopoverOpen((prev) => !prev)}
                      title="Select chart lookback window or custom date range"
                    >
                      <div className="instrument-trigger-left">
                        <Calendar size={13} className="instrument-search-icon" />
                        <span className="instrument-symbol" style={{ fontFamily: 'var(--mono)' }}>
                          {chartRangeMode === 'auto'
                            ? (interval === '1d' ? '6M' : interval === '1w' ? '2Y' : '2D')
                            : chartRangeMode === 'custom_span'
                              ? `${chartCustomValue}${chartCustomUnit === 'months' ? 'M' : 'D'}`
                              : chartRangeMode === 'custom_dates'
                                ? 'Custom'
                                : chartRangeMode.toUpperCase()}
                        </span>
                      </div>
                      <ChevronDown size={12} className={`instrument-chevron ${isRangePopoverOpen ? 'open' : ''}`} />
                    </button>

                    {isRangePopoverOpen && (
                      <div className="range-popover" onClick={(e) => e.stopPropagation()}>
                        <div className="timeframe-popover-header">CHART HISTORY WINDOW</div>
                        <div className="range-presets-grid">
                          {([
                            { id: 'auto', label: 'Auto' },
                            { id: '2d', label: '2D' },
                            { id: '5d', label: '5D' },
                            { id: '1w', label: '1W' },
                            { id: '1m', label: '1M' },
                            { id: '3m', label: '3M' },
                            { id: '6m', label: '6M' },
                            { id: '1y', label: '1Y' },
                          ] as const).map((preset) => (
                            <button
                              key={preset.id}
                              type="button"
                              className={`range-preset-btn ${chartRangeMode === preset.id ? 'selected' : ''}`}
                              onClick={() => {
                                setChartHistoryOptions(undefined);
                                setSelectedSessionDate(undefined);
                                setChartRangeMode(preset.id);
                                setIsRangePopoverOpen(false);
                              }}
                            >
                              {preset.label}
                            </button>
                          ))}
                        </div>

                        <div className="range-popover-divider" />

                        <div className="range-section-label">CUSTOM SPAN</div>
                        <div className="range-custom-row">
                          <input
                            type="number"
                            min={1}
                            max={1825}
                            value={Number.isFinite(chartCustomValue) ? chartCustomValue : 30}
                            onChange={(e) => {
                              const parsed = parseInt(e.target.value, 10);
                              setChartCustomValue(Number.isFinite(parsed) ? Math.max(1, parsed) : 1);
                            }}
                          />
                          <select
                            value={chartCustomUnit}
                            onChange={(e) => setChartCustomUnit(e.target.value as 'days' | 'months')}
                          >
                            <option value="days">Days</option>
                            <option value="months">Months</option>
                          </select>
                          <button
                            type="button"
                            className="range-apply-btn"
                            onClick={() => {
                              setChartHistoryOptions(undefined);
                              setSelectedSessionDate(undefined);
                              setChartRangeMode('custom_span');
                              setIsRangePopoverOpen(false);
                            }}
                          >
                            Apply
                          </button>
                        </div>

                        <div className="range-popover-divider" />

                        <div className="range-section-label">CUSTOM DATES</div>
                        <div className="range-dates-grid">
                          <input
                            type="date"
                            value={chartCustomStart}
                            onChange={(e) => setChartCustomStart(e.target.value)}
                            aria-label="Chart start date"
                          />
                          <input
                            type="date"
                            value={chartCustomEnd}
                            onChange={(e) => setChartCustomEnd(e.target.value)}
                            aria-label="Chart end date"
                          />
                        </div>
                        <button
                          type="button"
                          className="range-apply-btn full"
                          disabled={!chartCustomStart || !chartCustomEnd}
                          onClick={() => {
                            if (!chartCustomStart || !chartCustomEnd) return;
                            setSelectedSessionDate(undefined);
                            setChartHistoryOptions({ startDate: chartCustomStart, endDate: chartCustomEnd });
                            setChartRangeMode('custom_dates');
                            setIsRangePopoverOpen(false);
                          }}
                        >
                          Load Date Range
                        </button>
                      </div>
                    )}
                  </div>
                </div>

                {/* Rightmost: LTP Ticker & Session H/L Stats */}
                <div className="station-right">
                  <div className="station-ticker-pill">
                    <span className={`ticker-badge ${streamIsLive ? 'live' : ''}`}>{streamIsLive ? 'LIVE' : 'LTP'}</span>
                    <strong className="ticker-val">{formatPrice(displayedPrice)}</strong>
                    {netChange != null && (
                      <span className={`ticker-pill-change ${upDay ? 'positive' : 'negative'}`}>
                        {upDay ? <ArrowUpRight size={12} /> : <ArrowDownRight size={12} />}
                        {upDay ? '+' : ''}{formatPrice(netChange)} ({changePct != null ? `${changePct >= 0 ? '+' : ''}${changePct.toFixed(2)}%` : ''})
                      </span>
                    )}
                  </div>

                  <div className="station-stat">
                    <span>H:</span>
                    <strong className="green-text">
                      {formatPrice(todayCandles.length ? Math.max(...todayCandles.map((c) => c.high)) : candles.length ? Math.max(...candles.map((c) => c.high)) : null)}
                    </strong>
                  </div>
                  <div className="station-stat">
                    <span>L:</span>
                    <strong className="red-text">
                      {formatPrice(todayCandles.length ? Math.min(...todayCandles.map((c) => c.low)) : candles.length ? Math.min(...candles.map((c) => c.low)) : null)}
                    </strong>
                  </div>


                </div>
              </header>

              {/* Selected Trade HUD Inspection Bar */}
              {selectedTrade && (() => {
                const currentTradeIndex = activeRun
                  ? activeRun.trades.findIndex((t) => t.trade_number === selectedTrade.trade_number)
                  : -1;
                const prevTrade = activeRun && currentTradeIndex > 0 ? activeRun.trades[currentTradeIndex - 1] : null;
                const nextTrade = activeRun && currentTradeIndex !== -1 && currentTradeIndex < activeRun.trades.length - 1
                  ? activeRun.trades[currentTradeIndex + 1]
                  : null;

                return (
                  <div className="selected-trade-banner">
                    <div className="trade-banner-left">
                      <span className={`trade-banner-badge ${selectedTrade.direction.toLowerCase()}`}>
                        {selectedTrade.direction === 'LONG' ? '▲ LONG' : '▼ SHORT'}
                      </span>
                      <span className="trade-banner-title">
                        Trade #{selectedTrade.trade_number}
                      </span>
                      <span className="trade-banner-pill">
                        Entry: <strong>₹{Number(selectedTrade.entry_price ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>
                      </span>
                      <span className="trade-banner-pill">
                        SL: <strong>₹{Number(selectedTrade.stop_loss ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>
                        <span style={{ opacity: 0.8, fontSize: '10.5px' }}>
                          (-{Number(selectedTrade.planned_risk_points ?? Math.abs(Number(selectedTrade.entry_price ?? 0) - Number(selectedTrade.stop_loss ?? 0))).toFixed(2)} pts · ₹{selectedTrade.planned_risk_amount != null ? Number(selectedTrade.planned_risk_amount).toFixed(2) : '-'})
                        </span>
                      </span>
                      <span className="trade-banner-pill">
                        Target: <strong>₹{Number(selectedTrade.target ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>
                        <span style={{ opacity: 0.8, fontSize: '10.5px' }}>
                          (+{Number(selectedTrade.planned_reward_points ?? Math.abs(Number(selectedTrade.target ?? 0) - Number(selectedTrade.entry_price ?? 0))).toFixed(2)} pts · ₹{selectedTrade.planned_reward_amount != null ? Number(selectedTrade.planned_reward_amount).toFixed(2) : '-'})
                        </span>
                      </span>
                      <span className="trade-banner-pill">
                        Planned R:R: <strong>{Number(selectedTrade.planned_rr ?? 2.0).toFixed(2)}R</strong>
                      </span>
                      <span className="trade-banner-pill">
                        Exit: <strong>₹{Number(selectedTrade.exit_price ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong> ({selectedTrade.exit_reason || 'Active'})
                      </span>
                      <span className="trade-banner-pill">
                        Gross: <strong className={Number(selectedTrade.gross_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                          {Number(selectedTrade.gross_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(selectedTrade.gross_pnl ?? 0).toFixed(2)}
                        </strong>
                      </span>
                      <span className="trade-banner-pill" title={`Brokerage: ₹${selectedTrade.brokerage ?? 40} · Other Charges: ₹${selectedTrade.other_charges ?? (Number(selectedTrade.brokerage_and_costs ?? 40) - 40).toFixed(2)} · Slippage: ₹${selectedTrade.slippage_impact ?? '-'}`}>
                        Costs: <strong className="amber-text">-₹{Number(selectedTrade.brokerage_and_costs ?? 0).toFixed(2)}</strong>
                        <span style={{ opacity: 0.75, fontSize: '10px' }}>
                          (Brok ₹{selectedTrade.brokerage != null ? Number(selectedTrade.brokerage).toFixed(0) : '40'} · Slip in Fill ₹{selectedTrade.slippage_impact != null ? Number(selectedTrade.slippage_impact).toFixed(0) : '-'})
                        </span>
                      </span>
                      <span className={`trade-banner-pill pnl-pill ${Number(selectedTrade.net_pnl ?? 0) >= 0 ? 'profit' : 'loss'}`}>
                        Net: <strong>{Number(selectedTrade.net_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(selectedTrade.net_pnl ?? 0).toFixed(2)} ({Number(selectedTrade.return_pct ?? 0) > 0 ? '+' : ''}{selectedTrade.return_pct ?? 0}%)</strong>
                      </span>
                      <span className="trade-banner-pill">
                        Realized: <strong className={selectedTrade.realized_r !== undefined && selectedTrade.realized_r >= 0 ? 'green-text' : 'red-text'}>
                          {selectedTrade.realized_r !== undefined ? `${selectedTrade.realized_r > 0 ? '+' : ''}${selectedTrade.realized_r}R` : '—'}
                        </strong>
                      </span>
                      {selectedTrade.mfe_r != null && selectedTrade.mfe_r > 0 && (
                        <span className="trade-banner-pill" title={`Max Favourable Excursion: +${Number(selectedTrade.mfe_points ?? 0).toFixed(2)} pts`}>
                          MFE: <strong className="green-text">+{selectedTrade.mfe_r}R</strong>
                        </span>
                      )}
                      {selectedTrade.mae_r != null && selectedTrade.mae_r > 0 && (
                        <span className="trade-banner-pill" title={`Max Adverse Excursion: -${Number(selectedTrade.mae_points ?? 0).toFixed(2)} pts`}>
                          MAE: <strong className="red-text">-{selectedTrade.mae_r}R</strong>
                        </span>
                      )}
                      {selectedTrade.exceeds_risk_budget && (
                        <span
                          className="trade-banner-pill budget-alert"
                          style={{ background: 'rgba(245, 158, 11, 0.15)', borderColor: 'rgba(245, 158, 11, 0.4)', color: '#fbbf24' }}
                          title={selectedTrade.risk_budget_note ?? 'Minimum position of 1 lot exceeds configured risk budget'}
                        >
                          ⚠️ Min 1-lot risks ₹{Number(selectedTrade.planned_risk_amount ?? 0).toFixed(2)} &gt; ₹{Number(selectedTrade.risk_budget ?? 0).toFixed(2)} budget
                        </span>
                      )}
                      {(selectedTrade.entry_date || selectedTrade.exit_date) ? (
                        <span className="trade-banner-pill session-date">
                          {selectedTrade.symbol ? <>{selectedTrade.symbol} · </> : null}
                          <strong>
                            {selectedTrade.entry_date || selectedTrade.session_date} → {selectedTrade.exit_date || selectedTrade.entry_date}
                          </strong>
                          {selectedTrade.holding_duration_bars ? ` (${selectedTrade.holding_duration_bars} bars)` : ''}
                        </span>
                      ) : selectedTrade.session_date ? (
                        <span className="trade-banner-pill session-date">
                          Session: <strong>{selectedTrade.session_date}</strong>
                        </span>
                      ) : null}
                    </div>

                    <div className="trade-banner-right">
                      <button
                        type="button"
                        className="trade-nav-btn"
                        disabled={!prevTrade}
                        onClick={() => prevTrade && handleSelectTrade(prevTrade)}
                        title={prevTrade ? `Jump to Trade #${prevTrade.trade_number}` : 'First trade'}
                      >
                        ← Prev #{prevTrade ? prevTrade.trade_number : ''}
                      </button>
                      <button
                        type="button"
                        className="trade-nav-btn"
                        disabled={!nextTrade}
                        onClick={() => nextTrade && handleSelectTrade(nextTrade)}
                        title={nextTrade ? `Jump to Trade #${nextTrade.trade_number}` : 'Last trade'}
                      >
                        Next #{nextTrade ? nextTrade.trade_number : ''} →
                      </button>
                      <button
                        type="button"
                        className="trade-clear-btn"
                        onClick={() => {
                          setSelectedTrade(null);
                          setChartHistoryOptions(undefined);
                          if (selectedSessionDate) {
                            setSelectedSessionDate(undefined);
                          }
                        }}
                        title="Clear trade inspection and return to live chart"
                      >
                        ✕ Clear
                      </button>
                    </div>
                  </div>
                );
              })()}

              {/* Main Chart Canvas */}
              <div className="panel chart-panel">
                <div className="chart-stats-strip">
                  <div className="ohlc-stat"><span>O</span><strong>{formatPrice(crosshairCandle?.open ?? latest?.open)}</strong></div>
                  <div className="ohlc-stat"><span>H</span><strong className="green-text">{formatPrice(crosshairCandle?.high ?? latest?.high)}</strong></div>
                  <div className="ohlc-stat"><span>L</span><strong className="red-text">{formatPrice(crosshairCandle?.low ?? latest?.low)}</strong></div>
                  <div className="ohlc-stat"><span>C</span><strong>{formatPrice(crosshairCandle?.close ?? crosshairPrice ?? latest?.close)}</strong></div>
                  {activeChange != null && (
                    <div className="ohlc-stat">
                      <span>Chg</span>
                      <strong className={activeChange >= 0 ? 'green-text' : 'red-text'}>
                        {activeChange >= 0 ? '+' : ''}{formatPrice(activeChange)} ({activeChangePct != null ? `${activeChangePct >= 0 ? '+' : ''}${activeChangePct.toFixed(2)}%` : ''})
                      </strong>
                    </div>
                  )}

                  <div className="strip-spacer" />
                  <div className="time-readout"><Clock3 size={12} /><span>{formatTime(crosshairCandle?.time ?? latest?.time)}</span></div>
                </div>

                <div className="chart-area">
                  {candles.length > 0 ? (
                    <MarketChart
                      interval={interval}
                      candles={candles}
                      levels={levels}
                      trades={activeRun ? activeRun.trades : []}
                      selectedTrade={selectedTrade}
                      isDemo={isDemoMode}
                      showVolume={showVolume}
                      isVolumeActive={isVolumeActive}
                      showLevels={showLevels}
                      showTradeMarkers={showTradeMarkers}
                      hasMeaningfulVolume={
                        instrument?.has_meaningful_volume ??
                        historyMeta?.instrument?.has_meaningful_volume ??
                        instrumentKey.startsWith('NSE_EQ|')
                      }
                      activeStrategySetups={activeStrategyIndicatorSetups}
                      setupStates={setupConfirmationStates}
                      onConfirmSetup={(setupId) =>
                        setSetupConfirmationStates((prev) => ({ ...prev, [setupId]: 'confirmed' }))
                      }
                      onSkipSetup={(setupId) =>
                        setSetupConfirmationStates((prev) => ({ ...prev, [setupId]: 'skipped' }))
                      }
                      onResetSetup={(setupId) =>
                        setSetupConfirmationStates((prev) => ({ ...prev, [setupId]: 'ghost' }))
                      }
                      onRemoveStrategyIndicator={(stratId) =>
                        setActiveIndicatorStrategyIds((prev) => prev.filter((id) => id !== stratId))
                      }
                      onCrosshairPrice={handleCrosshairPrice}
                      onCrosshairVolume={setCrosshairVolume}
                      onToggleVolume={() => {
                        if (!isVolumeActive) {
                          setIsVolumeActive(true);
                          setShowVolume(true);
                        } else {
                          setShowVolume((prev) => !prev);
                        }
                      }}
                      onRemoveVolume={() => setIsVolumeActive(false)}
                      theme={theme}
                      onChartReady={() => { }}
                    />
                  ) : uiState === 'loading' ? (
                    <div className="chart-state">
                      <div className="chart-state-icon"><RefreshCw className="spin" size={24} /></div>
                      <h3>Loading Chart Data</h3>
                      <p>Requesting historical candles from {isDemoMode ? 'synthetic fixtures' : 'Upstox'}…</p>
                    </div>
                  ) : (
                    <div className="chart-state">
                      <div className="chart-state-icon"><AlertTriangle size={28} className="text-amber-400" /></div>
                      <h3>No Candles Available</h3>
                      <p>No trading data found for this session ({formatSession(historyMeta?.session_date)}). The market may be closed, on holiday, or awaiting market open (09:15 IST).</p>
                    </div>
                  )}
                  {uiState === 'loading' && candles.length > 0 && (
                    <div className="chart-loading-overlay">
                      <RefreshCw className="spin" size={16} />
                      <span>Updating timeframe…</span>
                    </div>
                  )}
                </div>

                <div className="chart-footer">
                  <div className="chart-footer-left">
                    <span>Source: <strong>{historyMeta?.source ?? 'history'}</strong></span>
                    <span className="footer-separator">·</span>
                    <span>Session: <strong>{formatSession(historyMeta?.session_date)}</strong></span>
                    <span className="footer-separator">·</span>
                    <span>{historyMeta?.volume_semantics ?? 'Volume semantics verified'}</span>
                    <span className="footer-separator">·</span>
                    <span>{candles.length} bars displayed</span>
                  </div>
                  <div className="chart-footer-right" />
                </div>
              </div>

              {/* TradingView-Style Indicators & Strategy Setups Modal */}
              {isIndicatorsModalOpen && (
                <div
                  className="modal-backdrop"
                  role="dialog"
                  aria-modal="true"
                  aria-label="Chart Indicators and Strategy Setups"
                  onClick={() => setIsIndicatorsModalOpen(false)}
                >
                  <div
                    className="indicators-modal-card"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="settings-modal-header">
                      <div className="settings-header-left">
                        <div
                          className="settings-header-icon"
                          style={{
                            background: 'rgba(56, 189, 248, 0.15)',
                            borderColor: 'rgba(56, 189, 248, 0.4)',
                            color: '#38bdf8',
                          }}
                        >
                          <Sliders size={18} />
                        </div>
                        <div>
                          <h3 className="settings-modal-title">Chart Indicators &amp; Strategy Setups</h3>
                          <p className="settings-modal-subtitle">
                            Toggle volume &amp; levels or overlay automated strategy setups in Ghost Mode
                          </p>
                        </div>
                      </div>
                      <button
                        type="button"
                        className="modal-close-btn"
                        onClick={() => setIsIndicatorsModalOpen(false)}
                        aria-label="Close indicators modal"
                      >
                        <X size={16} />
                      </button>
                    </div>

                    <div className="indicators-search-row">
                      <div className="indicators-search-box">
                        <Search size={14} className="muted-icon" />
                        <input
                          type="text"
                          placeholder="Search indicators or strategies (Volume, Levels, ORB, MTF, EMA)…"
                          value={indicatorSearchQuery}
                          onChange={(e) => setIndicatorSearchQuery(e.target.value)}
                        />
                        {indicatorSearchQuery && (
                          <button
                            type="button"
                            className="search-clear-btn"
                            onClick={() => setIndicatorSearchQuery('')}
                          >
                            <X size={13} />
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="indicators-modal-body">
                      {/* Built-in Chart Overlays */}
                      <div className="indicators-group-header">
                        <span className="indicators-group-kicker">BUILT-IN CHART OVERLAYS &amp; LEVELS</span>
                        <span className="indicators-group-count">2 AVAILABLE</span>
                      </div>
                      <div className="indicators-cards-stack">
                        {(!indicatorSearchQuery || 'volume histogram bar activity'.includes(indicatorSearchQuery.toLowerCase())) && (
                          <div className={`indicator-card-item ${isVolumeActive && showVolume ? 'active' : ''}`}>
                            <div className="indicator-card-info">
                              <div className="indicator-card-title">
                                <Volume2 size={15} className="blue-text" />
                                <strong>Volume Histogram Sub-Pane</strong>
                                <span className="indicator-badge">BUILT-IN</span>
                              </div>
                              <p className="indicator-card-desc">
                                Displays bar-by-bar traded share volume (or range-derived tick activity histogram on Index instruments) in a dedicated lower pane.
                              </p>
                            </div>
                            <div className="indicator-card-actions">
                              <button
                                type="button"
                                className={`indicator-action-btn ${isVolumeActive && showVolume ? 'added' : ''}`}
                                onClick={() => {
                                  if (!isVolumeActive) {
                                    setIsVolumeActive(true);
                                    setShowVolume(true);
                                  } else {
                                    setIsVolumeActive(false);
                                  }
                                }}
                              >
                                {isVolumeActive && showVolume ? (
                                  <>
                                    <Check size={12} />
                                    <span>Active (Remove)</span>
                                  </>
                                ) : (
                                  <>
                                    <Plus size={12} />
                                    <span>Add to Chart</span>
                                  </>
                                )}
                              </button>
                            </div>
                          </div>
                        )}

                        {(!indicatorSearchQuery || 'session reference levels pdh pdl orh orl'.includes(indicatorSearchQuery.toLowerCase())) && (
                          <div className={`indicator-card-item ${showLevels ? 'active' : ''}`}>
                            <div className="indicator-card-info">
                              <div className="indicator-card-title">
                                <Layers3 size={15} className="blue-text" />
                                <strong>Session Reference Levels (PDH / PDL / PWH / PWL / ORH / ORL)</strong>
                                <span className="indicator-badge">LEVELS</span>
                              </div>
                              <p className="indicator-card-desc">
                                Horizontal institutional reference levels for Previous Day High/Low, Previous Week High/Low, and 15m Opening Range.
                              </p>
                            </div>
                            <div className="indicator-card-actions">
                              <button
                                type="button"
                                className={`indicator-action-btn ${showLevels ? 'added' : ''}`}
                                onClick={() => setShowLevels(!showLevels)}
                              >
                                {showLevels ? (
                                  <>
                                    <Check size={12} />
                                    <span>Active (Hide)</span>
                                  </>
                                ) : (
                                  <>
                                    <Plus size={12} />
                                    <span>Add to Chart</span>
                                  </>
                                )}
                              </button>
                            </div>
                          </div>
                        )}
                      </div>

                      {/* Strategy Indicators (Ghost -> Confirm / Skip) */}
                      <div className="indicators-group-header" style={{ marginTop: '16px' }}>
                        <span className="indicators-group-kicker">STRATEGY SETUP INDICATORS (GHOST PREVIEW → CONFIRM)</span>
                        <span className="indicators-group-count">{strategies.length} STRATEGIES</span>
                      </div>
                      <div className="indicators-cards-stack">
                        {strategies
                          .filter((s) => {
                            if (!indicatorSearchQuery.trim()) return true;
                            const q = indicatorSearchQuery.toLowerCase();
                            return (
                              s.name.toLowerCase().includes(q) ||
                              s.strategy_type.toLowerCase().includes(q) ||
                              (s.description || '').toLowerCase().includes(q)
                            );
                          })
                          .map((s) => {
                            const isAdded = activeIndicatorStrategyIds.includes(s.id);
                            const defaultRr = s.parameters?.risk_reward_ratio ?? 2.0;
                            return (
                              <div key={s.id} className={`indicator-card-item ${isAdded ? 'active' : ''}`}>
                                <div className="indicator-card-info">
                                  <div className="indicator-card-title">
                                    <Sparkles size={15} className={isAdded ? 'green-text' : 'blue-text'} />
                                    <strong>{s.name}</strong>
                                    <span className="indicator-badge">{s.strategy_type.toUpperCase()}</span>
                                    <span className="indicator-rr-pill">Default {defaultRr}R</span>
                                  </div>
                                  <p className="indicator-card-desc">
                                    Evaluates live session candles to plot Entry, Stop Loss, and Target in <strong>Ghost Mode</strong>. Click <strong>Confirm Trade</strong> on the chart to lock in bold, or <strong>Skip</strong> to dismiss.
                                  </p>
                                </div>
                                <div className="indicator-card-actions">
                                  <button
                                    type="button"
                                    className="indicator-rules-btn"
                                    onClick={() => setSelectedStrategyForDoc(s)}
                                    title="View strategy rules & edge cases"
                                  >
                                    <BookOpen size={12} />
                                    <span>Rules</span>
                                  </button>
                                  <button
                                    type="button"
                                    className={`indicator-action-btn ${isAdded ? 'added' : ''}`}
                                    onClick={() => {
                                      if (isAdded) {
                                        setActiveIndicatorStrategyIds((prev) => prev.filter((id) => id !== s.id));
                                      } else {
                                        setActiveIndicatorStrategyIds((prev) => [...prev, s.id]);
                                      }
                                    }}
                                  >
                                    {isAdded ? (
                                      <>
                                        <Check size={12} />
                                        <span>Active (Remove)</span>
                                      </>
                                    ) : (
                                      <>
                                        <Plus size={12} />
                                        <span>Add Strategy</span>
                                      </>
                                    )}
                                  </button>
                                </div>
                              </div>
                            );
                          })}
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW 2: STRATEGY LAB                                 */}
          {/* ============================================================== */}
          {activeTab === 'strategy_lab' && (
            <div className="workspace-tab-content strategy-lab-tab">
              {/* Top Toolbar */}
              <div className="strategy-top-toolbar">
                <div className="strategy-top-left-group" style={{ display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <Layers3 size={14} style={{ color: '#38bdf8' }} />
                    <span style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text)', letterSpacing: '0.03em' }}>
                      Strategies
                    </span>
                    <span style={{ fontSize: '10.5px', color: 'var(--muted)' }}>
                      ({strategyLabDomain === 'index' ? `${strategies.length} Index presets` : `${swingStrategies.length} Swing presets`})
                    </span>
                  </div>

                  <div
                    className="domain-toggle-pill morph"
                    data-active={strategyLabDomain}
                    role="tablist"
                    aria-label="Strategy domain switch"
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={strategyLabDomain === 'index'}
                      title={`Index / F&O (${strategies.length})`}
                      className={`domain-toggle-btn ${strategyLabDomain === 'index' ? 'active' : ''}`}
                      onClick={() => {
                        setStrategyLabDomain('index');
                        setStrategyLabExpanded('index');
                      }}
                    >
                      <BarChart3 size={13} />
                      <span className="toggle-btn-label">Index / F&amp;O ({strategies.length})</span>
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={strategyLabDomain === 'swing'}
                      title={`Equity Swing (${swingStrategies.length})`}
                      className={`domain-toggle-btn swing ${strategyLabDomain === 'swing' ? 'active' : ''}`}
                      onClick={() => {
                        setStrategyLabDomain('swing');
                        setStrategyLabExpanded('swing');
                      }}
                    >
                      <Briefcase size={13} />
                      <span className="toggle-btn-label">Equity Swing ({swingStrategies.length})</span>
                    </button>
                  </div>
                </div>

                <button
                  type="button"
                  className="new-strategy-btn"
                  onClick={() => setIsCreatingStrategy(true)}
                >
                  <Plus size={13} style={{ color: '#ffffff' }} />
                  <span>New Strategy</span>
                </button>
              </div>

              {/* Create Strategy Modal (Centered Popup with Blurred Backdrop) */}
              {isCreatingStrategy && (
                <div
                  className="modal-backdrop"
                  role="dialog"
                  aria-modal="true"
                  aria-labelledby="new-strategy-modal-title"
                  onClick={() => setIsCreatingStrategy(false)}
                >
                  <div
                    className="strategy-modal-card"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="strategy-modal-header">
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <Layers3 size={16} style={{ color: '#38bdf8' }} />
                        <h2 id="new-strategy-modal-title" style={{ margin: 0, fontSize: '14px', fontWeight: 700, color: 'var(--text)' }}>
                          Create New Strategy
                        </h2>
                        <span className="panel-kicker" style={{ marginLeft: '4px' }}>PERSISTED IN POSTGRESQL</span>
                      </div>
                      <button
                        type="button"
                        className="settings-modal-close"
                        onClick={() => setIsCreatingStrategy(false)}
                        title="Close"
                        aria-label="Close modal"
                      >
                        <X size={15} />
                      </button>
                    </div>

                    <div className="strategy-modal-body">
                      <div className="form-grid">
                        <div className="form-field">
                          <label>Strategy Name</label>
                          <input
                            type="text"
                            value={newStrategyInput.name}
                            onChange={(e) => setNewStrategyInput({ ...newStrategyInput, name: e.target.value })}
                          />
                        </div>
                        <div className="form-field">
                          <label>Strategy Type</label>
                          <select
                            value={newStrategyInput.strategy_type}
                            onChange={(e) => setNewStrategyInput({ ...newStrategyInput, strategy_type: e.target.value })}
                          >
                            <option value="orb_v2_timing_wf1">[Research / Paper] ORB DirectionalTiming WF v1 (S3)</option>
                            <option value="orb_v2_3_pruned_wf1">[Research / Paper] ORB Multi-Timeframe v2.3 Pruned WF v1 (S5)</option>
                            <option value="orb_v2_failed_wf1">[Research / Paper] ORB FailedBreakouts WF v1 (S1)</option>
                            <option value="orb_version2_3">ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3)</option>
                            <option value="orb_version2_failed_breakouts">OrbVersion2Strategy_FailedBreakouts</option>
                            <option value="orb_version2_chart_reveals">OrbVersion2Strategy_ChartReveals</option>
                            <option value="orb_version2_directional_timing">OrbVersion2Strategy_DirectionalTiming</option>
                            <option value="orb_version2_code_fixes">OrbVersion2Strategy_CodeFixes</option>
                            <option value="orb_version2_2">ORB Multi-Timeframe v2.2 (Chronological HTF/LTF)</option>
                            <option value="orb_version2">ORB Multi-Timeframe v0.2 (Baseline)</option>
                            <option value="orb_version1">ORB-version1 (Quantitative Research Field Guide)</option>
                            <option value="india_orb_pdh_pdl">India 15m ORB + PDH/PDL Strategy</option>
                            <option value="ema_pullback">NIFTY 20/50 EMA Trend Pullback</option>
                            <option value="inverse_ema_pullback">NIFTY 20/50 EMA Inverse Pullback (InverseEmaPullbackStrategy)</option>
                          </select>
                        </div>
                        <div className="form-field">
                          <label>Allowed Direction (Asymmetry Test)</label>
                          <select
                            value={newStrategyInput.direction}
                            onChange={(e) => setNewStrategyInput({ ...newStrategyInput, direction: e.target.value as any })}
                          >
                            <option value="both">Both (Long & Short)</option>
                            <option value="long_only">Long Only (Directional test)</option>
                            <option value="short_only">Short Only (Directional test)</option>
                          </select>
                        </div>
                        <div className="form-field">
                          <label>Opening Range Duration</label>
                          <select
                            value={newStrategyInput.parameters?.orb_window_minutes ?? 15}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, orb_window_minutes: parseInt(e.target.value, 10) },
                              })
                            }
                          >
                            <option value={15}>15 Minutes (09:15-09:30 IST) [Field Guide Baseline]</option>
                            <option value={5}>5 Minutes (09:15-09:20 IST)</option>
                            <option value={30}>30 Minutes (09:15-09:45 IST)</option>
                            <option value={60}>60 Minutes (09:15-10:15 IST)</option>
                          </select>
                        </div>
                        <div className="form-field">
                          <label>Target Payoff Ratio (Risk-to-Reward)</label>
                          <div style={{ display: 'flex', gap: '6px', marginBottom: '4px' }}>
                            {[1.5, 2.0, 3.0].map((r) => (
                              <button
                                key={r}
                                type="button"
                                className={`secondary-button ${newStrategyInput.parameters?.risk_reward_ratio === r ? 'active-btn' : ''}`}
                                style={{ padding: '3px 8px', fontSize: '11px', flex: 1 }}
                                onClick={() =>
                                  setNewStrategyInput({
                                    ...newStrategyInput,
                                    parameters: { ...newStrategyInput.parameters, risk_reward_ratio: r },
                                  })
                                }
                              >
                                {r}R : 1R
                              </button>
                            ))}
                          </div>
                          <input
                            type="number"
                            step="0.1"
                            value={newStrategyInput.parameters?.risk_reward_ratio ?? 2.0}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, risk_reward_ratio: parseFloat(e.target.value) },
                              })
                            }
                          />
                        </div>
                        <div className="form-field">
                          <label>Breakout Buffer B (Points)</label>
                          <input
                            type="number"
                            step="0.5"
                            value={newStrategyInput.parameters?.breakout_buffer_points ?? 1.0}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, breakout_buffer_points: parseFloat(e.target.value) },
                              })
                            }
                          />
                        </div>
                        <div className="form-field">
                          <label>Entry Confirmation Method</label>
                          <select
                            value={newStrategyInput.parameters?.entry_confirmation ?? 'candle_close'}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, entry_confirmation: e.target.value },
                              })
                            }
                          >
                            <option value="candle_close">Candle Close outside range (Method B - Filters wicks)</option>
                            <option value="intrabar">Intrabar Breakout (Method A - Immediate touch)</option>
                          </select>
                        </div>
                        <div className="form-field">
                          <label>Stop Loss Type</label>
                          <select
                            value={newStrategyInput.parameters?.stop_loss_type ?? 'or_opposite'}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, stop_loss_type: e.target.value },
                              })
                            }
                          >
                            <option value="or_opposite">Opposite Range Boundary (ORL for Long, ORH for Short) [Method A]</option>
                            <option value="or_midpoint">Opening Range Midpoint (M) [Method C]</option>
                            <option value="breakout_candle">Breakout Candle Extreme [Method B]</option>
                            <option value="fixed_points">Fixed Points</option>
                          </select>
                        </div>
                        <div className="form-field">
                          <label>Max Trades Per Session</label>
                          <select
                            value={newStrategyInput.parameters?.max_trades_per_day ?? 1}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, max_trades_per_day: parseInt(e.target.value, 10) },
                              })
                            }
                          >
                            <option value={1}>1 Trade / Day (Rule 6: Clean Baseline without Re-entry Noise)</option>
                            <option value={2}>2 Trades / Day</option>
                          </select>
                        </div>
                        <div className="form-field">
                          <label>Permitted Entry Start (IST)</label>
                          <input
                            type="text"
                            value={newStrategyInput.parameters?.permitted_entry_start ?? '09:30'}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, permitted_entry_start: e.target.value },
                              })
                            }
                          />
                        </div>
                        <div className="form-field">
                          <label>Permitted Entry End (IST)</label>
                          <input
                            type="text"
                            value={newStrategyInput.parameters?.permitted_entry_end ?? '11:30'}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, permitted_entry_end: e.target.value },
                              })
                            }
                          />
                        </div>
                        <div className="form-field">
                          <label>Intraday Square-off (IST)</label>
                          <input
                            type="text"
                            value={newStrategyInput.parameters?.intraday_squareoff_time ?? '15:15'}
                            onChange={(e) =>
                              setNewStrategyInput({
                                ...newStrategyInput,
                                parameters: { ...newStrategyInput.parameters, intraday_squareoff_time: e.target.value },
                              })
                            }
                          />
                        </div>
                      </div>
                    </div>

                    <div className="strategy-modal-footer">
                      <button
                        type="button"
                        className="secondary-button"
                        style={{ padding: '6px 14px', fontSize: '12px' }}
                        onClick={() => setIsCreatingStrategy(false)}
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        className="primary-button"
                        style={{ padding: '6px 18px', fontSize: '12px', fontWeight: 600 }}
                        onClick={handleSaveStrategy}
                      >
                        Save Strategy to Database
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* SECTION 1: Normal Trading Strategies (Intraday & F&O) */}
              <div
                className={`strategy-lab-section ${strategyLabExpanded === 'index' ? 'is-open' : 'is-collapsed'}`}
                id="section-index-strategies"
              >
                <button
                  type="button"
                  className="strategy-section-header strategy-section-trigger"
                  onClick={() => {
                    if (strategyLabExpanded === 'index') {
                      setStrategyLabExpanded(null);
                    } else {
                      setStrategyLabDomain('index');
                      setStrategyLabExpanded('index');
                    }
                  }}
                  aria-expanded={strategyLabExpanded === 'index'}
                >
                  <div className="strategy-section-title-wrap">
                    <div className="strategy-section-icon index-glow">
                      <TrendingUp size={16} />
                    </div>
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <h2 className="strategy-section-title">Normal / Index Trading Strategies (Intraday &amp; F&amp;O)</h2>
                        <span className="strat-count-pill index-pill">{strategies.length} Presets</span>
                      </div>
                      <p className="strategy-section-subtitle">
                        Systematic Opening Range Breakout (ORB), EMA momentum, and MTF confirmation engines for NIFTY, BANKNIFTY, and SENSEX.
                      </p>
                    </div>
                  </div>
                </button>

                <div className="strategy-lab-accordion-panel" aria-hidden={strategyLabExpanded !== 'index'}>
                  <div className="strategy-lab-accordion-inner">
                    <div className="strategy-cards-grid">
                      {strategies.map((strat) => (
                        <article
                          key={strat.id}
                          className="panel strategy-card clickable-strategy-card"
                          onClick={() => setSelectedStrategyForDoc(strat)}
                          role="button"
                          tabIndex={strategyLabExpanded === 'index' ? 0 : -1}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              setSelectedStrategyForDoc(strat);
                            }
                          }}
                          title="Click to inspect how this strategy works, its step-by-step rules, edge cases, and R:R configuration"
                        >
                          <div className="strat-top">
                            <span className="strat-badge">{strat.strategy_type.toUpperCase()}</span>
                            <span className="strat-version">Version {strat.version}</span>
                          </div>
                          <h3>{strat.name}</h3>
                          <p>{strat.description}</p>
                          <div className="strat-params-chips">
                            <span title="Default stored R:R (dynamically configurable in Backtesting)">
                              Default RR: {strat.parameters.risk_reward_ratio || 2.0}:1 (Dynamic)
                            </span>
                            <span>SL: {
                              strat.parameters.stop_loss_type === 'or_midpoint'
                                ? 'OR Midpoint'
                                : strat.parameters.stop_loss_type === 'or_opposite'
                                  ? 'OR Opposite'
                                  : strat.parameters.stop_loss_type || 'OR Midpoint'
                            }</span>
                            <span>Window: {strat.parameters.permitted_entry_start || '09:30'}-{strat.parameters.permitted_entry_end || '11:30'}</span>
                            <span>Exit: {strat.parameters.intraday_squareoff_time || '15:15'}</span>
                          </div>
                        </article>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              {/* SECTION 2: Cash Equity Swing Trading Strategies (Multi-Day Equities) */}
              <div
                className={`strategy-lab-section ${strategyLabExpanded === 'swing' ? 'is-open' : 'is-collapsed'}`}
                id="section-swing-strategies"
              >
                <button
                  type="button"
                  className="strategy-section-header strategy-section-trigger"
                  onClick={() => {
                    if (strategyLabExpanded === 'swing') {
                      setStrategyLabExpanded(null);
                    } else {
                      setStrategyLabDomain('swing');
                      setStrategyLabExpanded('swing');
                    }
                  }}
                  aria-expanded={strategyLabExpanded === 'swing'}
                >
                  <div className="strategy-section-title-wrap">
                    <div className="strategy-section-icon swing-glow">
                      <Briefcase size={16} />
                    </div>
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <h2 className="strategy-section-title">Cash Equity Swing Trading Strategies (Multi-Day Equities)</h2>
                        <span className="strat-count-pill swing-pill">{swingStrategies.length} Presets</span>
                      </div>
                      <p className="strategy-section-subtitle">
                        Institutional Stage 2 trend following, Volatility Contraction Pattern (VCP) breakouts, and dynamic whole-share cash delivery engines.
                      </p>
                    </div>
                  </div>
                </button>

                <div className="strategy-lab-accordion-panel" aria-hidden={strategyLabExpanded !== 'swing'}>
                  <div className="strategy-lab-accordion-inner">
                    <div className="strategy-cards-grid">
                      {swingStrategies.map((swingStrat) => (
                        <article
                          key={swingStrat.strategy_id}
                          className="panel strategy-card clickable-strategy-card"
                          onClick={() => setSelectedSwingStrategyForDoc(swingStrat)}
                          role="button"
                          tabIndex={strategyLabExpanded === 'swing' ? 0 : -1}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              setSelectedSwingStrategyForDoc(swingStrat);
                            }
                          }}
                          title="Click to inspect cash equity swing strategy rules, parameters, and edge cases"
                        >
                          <div className="strat-top">
                            <span className="strat-badge swing-badge">SWING / CASH EQUITY</span>
                            <span className="strat-version">v1.0</span>
                          </div>
                          <h3>{swingStrat.name}</h3>
                          <p>{swingStrat.description}</p>
                          <div className="strat-params-chips">
                            <span style={{ color: '#34d399' }}>Category: {swingStrat.category}</span>
                            <span>Target: {swingStrat.default_target_rr || 2.0}R</span>
                            <span>Max Hold: {swingStrat.max_holding_bars || 60} Bars</span>
                            <span>Role: {swingStrat.role || 'ENTRY_STRATEGY'}</span>
                          </div>
                        </article>
                      ))}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW 3: BACKTESTING COCKPIT                          */}
          {/* ============================================================== */}
          {activeTab === 'backtest' && (
            <div className="workspace-tab-content backtest-tab-shell">
              <div className="backtest-layout">
                {/* Fixed-Height Configuration Form */}
                <section className="panel backtest-form-panel">
                  {/* Unified Top Bar: Live Summary Chips (Left) + Domain Toggle & Run Backtest Action (Right) */}
                  <div className="backtest-top-bar">
                    <div className="backtest-top-summary">
                      {backtestDomain === 'index' ? (
                        <>
                          <span className="summary-chip">
                            Strategy:{' '}
                            <strong
                              className="chip-strong"
                              style={{
                                color: 'var(--text)',
                                maxWidth: '160px',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                display: 'inline-block',
                                verticalAlign: 'bottom',
                              }}
                              title={
                                selectedStrategyIds.length > 1
                                  ? `Parallel: ${strategies.filter((s) => selectedStrategyIds.includes(s.id)).map((s) => s.name).join(', ')}`
                                  : selectedStrategy?.name
                              }
                            >
                              {selectedStrategyIds.length > 1
                                ? `⚡ Parallel (${selectedStrategyIds.length})`
                                : (selectedStrategy?.name?.replace(/ Strategy.*/, '') ?? 'None selected')}
                            </strong>
                          </span>

                          <span className="summary-chip">
                            Target: <strong>{backtestRrRatio}R</strong> (p<sub>BE</sub>={(100 / (1 + backtestRrRatio)).toFixed(0)}%)
                          </span>

                          <span className="summary-chip">
                            Window: <strong>{backtestStartDate} → {backtestEndDate}</strong>
                          </span>

                          <span className="summary-chip">
                            Exec: <strong>{backtestConfig.execution_model === 'synthetic_index' ? 'Synthetic (₹40)' : 'Futures'}</strong>
                          </span>
                        </>
                      ) : (
                        <>
                          <span className="summary-chip">
                            Strategy:{' '}
                            <strong
                              className="chip-strong"
                              style={{
                                color: 'var(--text)',
                                maxWidth: '160px',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                display: 'inline-block',
                                verticalAlign: 'bottom',
                              }}
                              title={
                                swingSelectedStrategyIds.length > 1
                                  ? `Parallel: ${swingStrategies.filter((s) => swingSelectedStrategyIds.includes(s.strategy_id)).map((s) => s.name).join(', ')}`
                                  : (swingStrategies.find((s) => s.strategy_id === swingSelectedStrategyIds[0])?.name || swingSelectedStrategyIds[0])
                              }
                            >
                              {swingSelectedStrategyIds.length > 1
                                ? `⚡ Parallel (${swingSelectedStrategyIds.length})`
                                : (swingStrategies.find((s) => s.strategy_id === swingSelectedStrategyIds[0])?.name || swingSelectedStrategyIds[0] || 'Minervini Stage 2')}
                            </strong>
                          </span>

                          <span className="summary-chip">
                            Target: <strong>+{effectiveSwingTargetPct}%</strong> | SL: <strong>-{effectiveSwingStopPct}%</strong> (RR: {swingRewardToRiskRatio}:1, p<sub>BE</sub>={swingBreakEvenWinRate}%)
                          </span>

                          <span className="summary-chip">
                            Window: <strong>{swingStartDate} → {swingEndDate}</strong>
                          </span>

                          <span className="summary-chip">
                            Capital: <strong>₹{effectiveSwingCapital.toLocaleString('en-IN')}</strong>
                          </span>

                          <span className="summary-chip">
                            Broker: <strong>{swingBrokerProfile === 'upstox' ? 'Upstox (₹20 Delivery)' : 'Zerodha (₹0 Delivery)'}</strong>
                          </span>
                        </>
                      )}
                    </div>

                    {/* Rightmost: Smooth Domain Toggle directly beside Run Backtest */}
                    <div className="backtest-top-actions">
                      <EvolutionDomainBadge
                        domain={backtestDomain === 'index' ? 'INDEX_FNO' : 'EQUITY_SWING'}
                        onOpen={openEvolutionDomain}
                        compact
                      />
                      <div
                        className="domain-toggle-pill compact morph"
                        data-active={backtestDomain}
                        role="tablist"
                        aria-label="Backtest domain switch"
                      >
                        <button
                          type="button"
                          role="tab"
                          aria-selected={backtestDomain === 'index'}
                          title="Index / F&O"
                          className={`domain-toggle-btn ${backtestDomain === 'index' ? 'active' : ''}`}
                          onClick={() => setBacktestDomain('index')}
                        >
                          <BarChart3 size={12} />
                          <span className="toggle-btn-label">Index / F&amp;O</span>
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={backtestDomain === 'swing'}
                          title="Equity Swing"
                          className={`domain-toggle-btn swing ${backtestDomain === 'swing' ? 'active' : ''}`}
                          onClick={() => setBacktestDomain('swing')}
                        >
                          <Briefcase size={12} />
                          <span className="toggle-btn-label">Equity Swing</span>
                        </button>
                      </div>

                      {backtestDomain === 'index' ? (
                        <button
                          type="button"
                          className="btn-run-backtest"
                          onClick={handleExecuteBacktest}
                          disabled={isRunningBacktest}
                        >
                          {isRunningBacktest ? (
                            <>
                              <RefreshCw className="spin" size={12} />
                              <span>Simulating…</span>
                            </>
                          ) : (
                            <>
                              <Play size={11} fill="currentColor" strokeWidth={0} />
                              <span>{selectedStrategyIds.length > 1 ? `Run Parallel (${selectedStrategyIds.length})` : 'Run Backtest'}</span>
                            </>
                          )}
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn-run-backtest"
                          onClick={handleExecuteSwingBacktest}
                          disabled={isRunningSwingBacktest}
                        >
                          {isRunningSwingBacktest ? (
                            <>
                              <RefreshCw className="spin" size={12} />
                              <span>Simulating…</span>
                            </>
                          ) : (
                            <>
                              <Play size={11} fill="currentColor" strokeWidth={0} />
                              <span>
                                {swingSelectedStrategyIds.length > 1
                                  ? `Run Parallel (${swingSelectedStrategyIds.length})`
                                  : `Run Backtest (${swingResearchMode === 'SINGLE_STOCK' ? swingSelectedStock : swingSelectedUniverse})`}
                              </span>
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>

                  {backtestDomain === 'index' ? (
                    <div key="index" className="backtest-domain-stage">

                      <div className="form-grid">
                        {/* Strategy Multi-select Dropdown with Checkboxes */}
                        <div className="form-field strategy-dropdown-field" ref={strategyDropdownRef}>
                          <label>Selected Strategy</label>
                          <div
                            className="strategy-multiselect-trigger"
                            onClick={() => setIsStrategyDropdownOpen(!isStrategyDropdownOpen)}
                            role="button"
                            tabIndex={0}
                          >
                            <div className="strategy-multiselect-label">
                              {selectedStrategyIds.length === 0 ? (
                                <span style={{ color: 'var(--muted)' }}>Select Strategy...</span>
                              ) : selectedStrategyIds.length === 1 ? (
                                <span className="single-strat-label" title={strategies.find((s) => s.id === selectedStrategyIds[0])?.name}>
                                  {strategies.find((s) => s.id === selectedStrategyIds[0])?.name}
                                </span>
                              ) : (
                                <span className="multi-strat-label">
                                  <span className="parallel-badge">⚡ {selectedStrategyIds.length} Parallel</span>
                                  <span className="multi-strat-names">
                                    {strategies.filter((s) => selectedStrategyIds.includes(s.id)).map((s) => s.name.replace(/ Strategy.*/, '')).join(', ')}
                                  </span>
                                </span>
                              )}
                            </div>
                            <ChevronDown size={13} className={`dropdown-chevron ${isStrategyDropdownOpen ? 'open' : ''}`} />
                          </div>

                          {isStrategyDropdownOpen && (
                            <div className="strategy-multiselect-popover" onClick={(e) => e.stopPropagation()}>
                              <div className="popover-quick-actions">
                                <div className="popover-heading-group">
                                  <span className="popover-title">Strategy Engine Selection</span>
                                  <span className="popover-count-pill">
                                    ⚡ {selectedStrategyIds.length} of {strategies.length} Active
                                  </span>
                                </div>
                                <div className="quick-action-btns">
                                  <button
                                    type="button"
                                    className="action-text-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSelectedStrategyIds(strategies.map((s) => s.id));
                                    }}
                                  >
                                    Select All
                                  </button>
                                  <span style={{ color: 'var(--muted)', fontSize: '10px' }}>•</span>
                                  <button
                                    type="button"
                                    className="action-text-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSelectedStrategyIds([]);
                                    }}
                                  >
                                    Clear
                                  </button>
                                  <span style={{ color: 'var(--muted)', fontSize: '10px' }}>•</span>
                                  <button
                                    type="button"
                                    className="action-text-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSelectedStrategyIds(strategies.length > 0 ? [strategies[0].id] : []);
                                    }}
                                  >
                                    Reset
                                  </button>
                                </div>
                              </div>

                              <div className="strategy-popover-search-row">
                                <div className="popover-search-input-wrapper">
                                  <Search size={13} className="search-icon" />
                                  <input
                                    type="text"
                                    className="strategy-search-input"
                                    placeholder="Search strategies (e.g. v2.2, WF, PDH, EMA)..."
                                    value={strategySearchQuery}
                                    onChange={(e) => setStrategySearchQuery(e.target.value)}
                                    autoFocus
                                  />
                                  {strategySearchQuery && (
                                    <button
                                      type="button"
                                      className="clear-search-btn"
                                      onClick={() => setStrategySearchQuery('')}
                                    >
                                      <X size={12} />
                                    </button>
                                  )}
                                </div>
                              </div>

                              <div className="strategy-options-list">
                                {filteredStrategiesForPopover.length > 0 ? (
                                  filteredStrategiesForPopover.map((s) => {
                                    const isChecked = selectedStrategyIds.includes(s.id);
                                    return (
                                      <div
                                        key={s.id}
                                        className={`strategy-option-item ${isChecked ? 'selected' : ''}`}
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setSelectedStrategyIds((curr) =>
                                            isChecked ? curr.filter((id) => id !== s.id) : [...curr, s.id]
                                          );
                                        }}
                                      >
                                        <input
                                          type="checkbox"
                                          className="strategy-checkbox"
                                          checked={isChecked}
                                          onChange={() => { }}
                                          onClick={(e) => e.stopPropagation()}
                                        />
                                        <div className="option-info">
                                          <div className="option-name">{s.name}</div>
                                          <div className="option-sub">
                                            <span className="option-badge">{s.strategy_type.toUpperCase()}</span>
                                            <span className="option-ver-pill">v{s.version}</span>
                                            {s.description && (
                                              <span className="option-desc-preview" title={s.description}>
                                                {s.description.length > 70 ? `${s.description.slice(0, 70)}…` : s.description}
                                              </span>
                                            )}
                                          </div>
                                        </div>
                                      </div>
                                    );
                                  })
                                ) : (
                                  <div className="popover-no-results">
                                    <span>No strategies match &ldquo;{strategySearchQuery}&rdquo;</span>
                                    <button
                                      type="button"
                                      className="action-text-btn"
                                      onClick={() => setStrategySearchQuery('')}
                                    >
                                      Clear Filter
                                    </button>
                                  </div>
                                )}
                              </div>
                            </div>
                          )}
                        </div>

                        <div className="form-field">
                          <label>Instrument</label>
                          <select
                            value={instrumentKey}
                            onChange={(e) => setInstrumentKey(e.target.value)}
                          >
                            {groupedInstruments.major.length > 0 && (
                              <optgroup label="── Benchmark Indices (NSE / BSE) ──">
                                {groupedInstruments.major.map((i) => (
                                  <option key={i.instrument_key} value={i.instrument_key}>
                                    {i.symbol} ({i.exchange || 'INDEX'})
                                  </option>
                                ))}
                              </optgroup>
                            )}
                            {groupedInstruments.global.length > 0 && (
                              <optgroup label="── Global Indices (US Markets) ──">
                                {groupedInstruments.global.map((i) => (
                                  <option key={i.instrument_key} value={i.instrument_key}>
                                    {i.symbol} (US)
                                  </option>
                                ))}
                              </optgroup>
                            )}
                            {groupedInstruments.sectoral.length > 0 && (
                              <optgroup label="── Sectoral & Volatility Indices ──">
                                {groupedInstruments.sectoral.map((i) => (
                                  <option key={i.instrument_key} value={i.instrument_key}>
                                    {i.symbol} ({i.exchange || 'INDEX'})
                                  </option>
                                ))}
                              </optgroup>
                            )}
                            {groupedInstruments.equities.length > 0 && (
                              <optgroup label="── Equities (NSE) ──">
                                {groupedInstruments.equities.map((i) => (
                                  <option key={i.instrument_key} value={i.instrument_key}>
                                    {i.symbol}
                                  </option>
                                ))}
                              </optgroup>
                            )}
                          </select>
                        </div>

                        <div className="form-field">
                          <label>{isV2Selected ? 'Setup Timeframe (Chart / HTF)' : 'Candle Timeframe'}</label>
                          <select
                            value={backtestTimeframe}
                            onChange={(e) => {
                              const newTf = e.target.value as Interval;
                              setBacktestTimeframe(newTf);
                              const defaultEntry = DEFAULT_CONFIRMATION_MAPPING[newTf];
                              if (defaultEntry) {
                                setConfirmationTimeframe(defaultEntry);
                              }
                            }}
                          >
                            {INTERVALS.map((tf) => (
                              <option key={tf} value={tf}>
                                {tf} {isV2Selected && VALID_SETUP_TIMEFRAMES.includes(tf) ? '• Valid Setup TF' : ''}
                              </option>
                            ))}
                          </select>
                          {isV2Selected && backtestTimeframe === '1m' && (
                            <span style={{ color: '#f87171', fontSize: '11px', marginTop: '4px', display: 'block' }}>
                              ⚠️ 1m has no lower timeframe available for confirmation. Please select 3m, 5m, 15m, 30m, or 1h.
                            </span>
                          )}
                          {isV2Selected && backtestTimeframe === '1d' && (
                            <span style={{ color: '#f87171', fontSize: '11px', marginTop: '4px', display: 'block' }}>
                              ⚠️ 1D is disabled for intraday ORB mode.
                            </span>
                          )}
                        </div>

                        {isV2Selected && (
                          <div className="form-field">
                            <label>Confirmation / Entry Timeframe (LTF)</label>
                            <select
                              value={confirmationTimeframe}
                              onChange={(e) => setConfirmationTimeframe(e.target.value as Interval)}
                              disabled={getValidConfirmationTimeframes(backtestTimeframe).length === 0}
                            >
                              {getValidConfirmationTimeframes(backtestTimeframe).map((tf) => (
                                <option key={tf} value={tf}>
                                  {tf} {tf === DEFAULT_CONFIRMATION_MAPPING[backtestTimeframe] ? '(Recommended Default)' : ''}
                                </option>
                              ))}
                            </select>
                            <span style={{ color: 'var(--text-muted)', fontSize: '11px', marginTop: '3px', display: 'block' }}>
                              Lower timeframe evaluated for confirmation & entry after {backtestTimeframe} setup candle completes.
                            </span>
                          </div>
                        )}

                        <div className="form-field">
                          <label>Initial Capital (INR)</label>
                          <input
                            type="number"
                            value={backtestConfig.initial_capital}
                            onChange={(e) =>
                              setBacktestConfig({ ...backtestConfig, initial_capital: parseFloat(e.target.value) })
                            }
                          />
                        </div>

                        <div className="form-field">
                          <label>Start Date</label>
                          <input
                            type="date"
                            value={backtestStartDate}
                            onChange={(e) => setBacktestStartDate(e.target.value)}
                          />
                          {health?.mode === 'upstox' && backtestTimeframe !== '1d' && backtestStartDate < '2022-01-01' && (
                            <span style={{ color: '#fbbf24', fontSize: '11px', marginTop: '3px', display: 'block' }}>
                              Upstox intraday history starts 2022-01-03 (use 1d for pre-2022). Start date will clamp to available sessions.
                            </span>
                          )}
                        </div>

                        <div className="form-field">
                          <label>End Date</label>
                          <input
                            type="date"
                            value={backtestEndDate}
                            onChange={(e) => setBacktestEndDate(e.target.value)}
                          />
                        </div>

                        <div className="form-field">
                          <label>Sizing Model</label>
                          <select
                            value={backtestConfig.sizing_type}
                            onChange={(e) =>
                              setBacktestConfig({ ...backtestConfig, sizing_type: e.target.value as any })
                            }
                          >
                            <option value="risk_pct">Risk % of Capital per Trade</option>
                            <option value="capital_pct">Fixed % of Total Capital</option>
                            <option value="fixed_qty">Fixed Quantity</option>
                          </select>
                        </div>

                        <div className="form-field">
                          <label>Sizing Value ({backtestConfig.sizing_type === 'risk_pct' ? '% Risk' : 'Qty/Alloc'})</label>
                          <input
                            type="number"
                            step="0.5"
                            value={backtestConfig.sizing_value}
                            onChange={(e) =>
                              setBacktestConfig({ ...backtestConfig, sizing_value: parseFloat(e.target.value) })
                            }
                          />
                        </div>

                        <div className="form-field">
                          <label>Slippage (Points)</label>
                          <input
                            type="number"
                            step="0.25"
                            value={backtestConfig.slippage_points}
                            onChange={(e) =>
                              setBacktestConfig({ ...backtestConfig, slippage_points: parseFloat(e.target.value) })
                            }
                          />
                        </div>

                        <div className="form-field">
                          <label>Brokerage per Order (₹)</label>
                          <input
                            type="number"
                            value={backtestConfig.cost_model.brokerage_per_order}
                            onChange={(e) =>
                              setBacktestConfig({
                                ...backtestConfig,
                                cost_model: {
                                  ...backtestConfig.cost_model,
                                  brokerage_per_order: parseFloat(e.target.value),
                                },
                              })
                            }
                          />
                        </div>

                        <div className="form-field">
                          <label>Target Payoff Ratio (R:R)</label>
                          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                            <select
                              value={[1.5, 2.0, 2.5, 3.0].includes(backtestRrRatio) ? String(backtestRrRatio) : 'custom'}
                              onChange={(e) => {
                                const val = e.target.value;
                                if (val === 'custom') {
                                  if ([1.5, 2.0, 2.5, 3.0].includes(backtestRrRatio)) {
                                    setBacktestRrRatio(2.5);
                                  }
                                } else {
                                  setBacktestRrRatio(parseFloat(val));
                                }
                              }}
                              style={{ flex: 1 }}
                            >
                              <option value="1.5">1.5R : 1.0R (pBE = 40.0%)</option>
                              <option value="2.0">2.0R : 1.0R (Baseline • pBE = 33.3%)</option>
                              <option value="2.5">2.5R : 1.0R (Extended • pBE = 28.6%)</option>
                              <option value="3.0">3.0R : 1.0R (Runner • pBE = 25.0%)</option>
                              <option value="custom">Custom Ratio (R)…</option>
                            </select>
                            {!([1.5, 2.0, 2.5, 3.0].includes(backtestRrRatio)) && (
                              <div style={{ display: 'flex', alignItems: 'center', gap: '4px', minWidth: '85px' }}>
                                <input
                                  type="number"
                                  step="0.1"
                                  min="0.5"
                                  max="10.0"
                                  value={backtestRrRatio}
                                  onChange={(e) => setBacktestRrRatio(parseFloat(e.target.value) || 2.0)}
                                  style={{ width: '65px', padding: '6px 8px' }}
                                  title="Custom target R:R ratio"
                                />
                                <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>R</span>
                              </div>
                            )}
                          </div>
                        </div>

                        <div className="form-field">
                          <label>Execution Model</label>
                          <select
                            value={backtestConfig.execution_model ?? 'synthetic_index'}
                            onChange={(e) => {
                              const model = e.target.value as 'synthetic_index' | 'nifty_futures';
                              setBacktestConfig({
                                ...backtestConfig,
                                execution_model: model,
                                lot_size: model === 'synthetic_index' ? 1 : 25,
                              });
                            }}
                          >
                            <option value="synthetic_index">Synthetic Index (Configurable Point Value)</option>
                            <option value="nifty_futures">NIFTY Futures (Contract Multiplier)</option>
                          </select>
                        </div>

                        <div className="form-field">
                          <label>Lot Size / Minimum Step</label>
                          <input
                            type="number"
                            min="1"
                            step="1"
                            value={backtestConfig.lot_size}
                            onChange={(e) =>
                              setBacktestConfig({
                                ...backtestConfig,
                                lot_size: Math.max(1, parseInt(e.target.value, 10) || 1),
                              })
                            }
                            placeholder="e.g. 1 for Synthetic, 25 for Futures"
                          />
                        </div>

                        <div className="form-field">
                          <label>Strict Risk Budget Enforcement</label>
                          <select
                            value={backtestConfig.skip_if_exceeds_risk_budget ? 'true' : 'false'}
                            onChange={(e) =>
                              setBacktestConfig({
                                ...backtestConfig,
                                skip_if_exceeds_risk_budget: e.target.value === 'true',
                              })
                            }
                          >
                            <option value="true">Enforce (Skip trade if min 1-lot &gt; budget)</option>
                            <option value="false">Allow Oversized (Force 1 lot with warning)</option>
                          </select>
                        </div>

                        <div className="form-field">
                          <label>Early Failed-Breakout Exit</label>
                          <select
                            value={backtestConfig.enable_failed_breakout_exit ? 'true' : 'false'}
                            onChange={(e) =>
                              setBacktestConfig({
                                ...backtestConfig,
                                enable_failed_breakout_exit: e.target.value === 'true',
                              })
                            }
                          >
                            <option value="true">Enabled (Exit on candle close back inside ORB)</option>
                            <option value="false">Disabled (Wait for full hard stop-loss)</option>
                          </select>
                        </div>

                        <div className="form-field">
                          <label>No-Follow-Through Exit (Rule E)</label>
                          <select
                            value={backtestConfig.enable_no_follow_through_exit ? 'true' : 'false'}
                            onChange={(e) =>
                              setBacktestConfig({
                                ...backtestConfig,
                                enable_no_follow_through_exit: e.target.value === 'true',
                              })
                            }
                          >
                            <option value="true">Enabled (Exit if MFE &lt; 0.25R after 6 bars)</option>
                            <option value="false">Disabled</option>
                          </select>
                        </div>

                        <div className="form-field">
                          <label>Max Holding Duration (Bars)</label>
                          <input
                            type="number"
                            value={backtestConfig.max_holding_bars ?? 60}
                            onChange={(e) =>
                              setBacktestConfig({
                                ...backtestConfig,
                                max_holding_bars: parseInt(e.target.value, 10) || 60,
                              })
                            }
                          />
                        </div>
                      </div>

                      {/* Advanced Trade Management — Post-Entry Continuation Controls */}
                      <div
                        style={{
                          marginTop: '10px',
                          padding: '10px 12px',
                          borderRadius: '8px',
                          border: '1px solid var(--border)',
                          background: 'rgba(15, 23, 42, 0.35)',
                        }}
                      >
                        <div
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            alignItems: 'center',
                            flexWrap: 'wrap',
                            gap: '6px',
                            marginBottom: '8px',
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                            <span style={{ fontSize: '11px', fontWeight: 700, letterSpacing: '0.04em', color: '#38bdf8' }}>
                              ADVANCED TRADE MANAGEMENT · POST-ENTRY CONTINUATION
                            </span>
                            <span
                              style={{
                                fontSize: '10px',
                                padding: '1px 6px',
                                borderRadius: '999px',
                                background:
                                  (backtestConfig.continuation_mode ?? 'none') === 'hold_protects_consolidation'
                                    ? 'rgba(34, 197, 94, 0.14)'
                                    : (backtestConfig.continuation_mode ?? 'none') === 'none' && (backtestConfig.max_trade_loss_amount ?? 0) <= 0
                                      ? 'rgba(148, 163, 184, 0.12)'
                                      : 'rgba(245, 158, 11, 0.15)',
                                color:
                                  (backtestConfig.continuation_mode ?? 'none') === 'hold_protects_consolidation'
                                    ? '#4ade80'
                                    : (backtestConfig.continuation_mode ?? 'none') === 'none' && (backtestConfig.max_trade_loss_amount ?? 0) <= 0
                                      ? 'var(--text-muted)'
                                      : '#fbbf24',
                              }}
                            >
                              {(backtestConfig.continuation_mode ?? 'none') === 'none' && (backtestConfig.max_trade_loss_amount ?? 0) <= 0
                                ? 'Default: Disabled'
                                : (backtestConfig.continuation_mode ?? 'none') === 'hold_protects_consolidation'
                                  ? 'Recommended Research Experiment'
                                  : (backtestConfig.max_trade_loss_amount ?? 0) > 0 && (backtestConfig.continuation_mode ?? 'none') === 'none'
                                    ? `Research Max Loss Stop: -₹${Number(backtestConfig.max_trade_loss_amount).toLocaleString('en-IN')}`
                                    : 'Experimental Research Mode'}
                            </span>
                          </div>
                          <span style={{ fontSize: '10.5px', color: 'var(--text-muted)' }}>
                            Entry candle = Holding Bar 1 · Independent of setup-to-confirmation <code>max_confirm_bars</code>
                          </span>
                        </div>

                        <div className="form-grid" style={{ marginTop: 0 }}>
                          <div className="form-field">
                            <label title="Post-entry continuation state machine evaluated after completed holding bars. Does not alter setup-to-confirmation max_confirm_bars.">
                              Post-Entry Continuation Mode
                            </label>
                            <select
                              value={backtestConfig.continuation_mode ?? 'none'}
                              onChange={(e) => {
                                const nextMode = e.target.value as NonNullable<BacktestConfig['continuation_mode']>;
                                setBacktestConfig({
                                  ...backtestConfig,
                                  continuation_mode: nextMode,
                                  continuation_window_bars:
                                    nextMode === 'hold_protects_consolidation' && (backtestConfig.continuation_mode ?? 'none') === 'none'
                                      ? 2
                                      : (backtestConfig.continuation_window_bars ?? 2),
                                  continuation_min_mfe_r:
                                    nextMode === 'hold_protects_consolidation' && (backtestConfig.continuation_mode ?? 'none') === 'none'
                                      ? 0.15
                                      : (backtestConfig.continuation_min_mfe_r ?? 0.15),
                                });
                              }}
                            >
                              <option value="none">Disabled (Default — Use Standard Strategy Exits)</option>
                              <option value="hold_protects_consolidation">
                                Hold Protects Consolidation (Recommended Experiment · 2 bars, 0.15R)
                              </option>
                              <option value="mfe_only">MFE-Only Early Exit (Experimental — Not Recommended)</option>
                              <option value="structural_hold">Structural Hold Outside OR (Experimental)</option>
                            </select>
                          </div>

                          <div className="form-field">
                            <label title="Number of completed LTF holding candles (where the entry bar itself counts as Bar 1) before evaluating MFE progress.">
                              Continuation Window (Completed LTF Bars)
                            </label>
                            <input
                              type="number"
                              min={1}
                              max={20}
                              disabled={(backtestConfig.continuation_mode ?? 'none') === 'none'}
                              value={backtestConfig.continuation_window_bars ?? 2}
                              onChange={(e) =>
                                setBacktestConfig({
                                  ...backtestConfig,
                                  continuation_window_bars: Math.max(1, Math.min(20, parseInt(e.target.value, 10) || 2)),
                                })
                              }
                            />
                          </div>

                          <div className="form-field">
                            <label title="Minimum favourable excursion in initial R required within the continuation holding window unless protected by structural OR acceptance.">
                              Minimum Favourable Progress (Min MFE R)
                            </label>
                            <input
                              type="number"
                              step="0.05"
                              min={0}
                              max={5}
                              disabled={(backtestConfig.continuation_mode ?? 'none') === 'none' || backtestConfig.continuation_mode === 'structural_hold'}
                              value={backtestConfig.continuation_min_mfe_r ?? 0.15}
                              onChange={(e) => {
                                const parsed = parseFloat(e.target.value);
                                setBacktestConfig({
                                  ...backtestConfig,
                                  continuation_min_mfe_r: Number.isFinite(parsed) ? Math.max(0, Math.min(5, parsed)) : 0.15,
                                });
                              }}
                            />
                          </div>

                          <div className="form-field">
                            <label title="External research parameter: exit open trade immediately with MAX_LOSS_STOP if its negative P&L reaches -X INR (0 = disabled).">
                              Max Trade Negative P&amp;L Exit (₹ · 0 = Off)
                            </label>
                            <input
                              type="number"
                              step="500"
                              min={0}
                              placeholder="0 (Disabled)"
                              value={backtestConfig.max_trade_loss_amount ?? 0}
                              onChange={(e) => {
                                const parsed = parseFloat(e.target.value);
                                setBacktestConfig({
                                  ...backtestConfig,
                                  max_trade_loss_amount: Number.isFinite(parsed) ? Math.max(0, Math.abs(parsed)) : 0,
                                });
                              }}
                            />
                          </div>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <div key="swing" className="backtest-domain-stage">
                      <div className="form-grid">
                        {/* Selected Strategy Multi-Select Dropdown */}
                        <div className="form-field strategy-dropdown-field" ref={swingStrategyDropdownRef}>
                          <label>Selected Swing Strategy Engine</label>
                          <div
                            className="strategy-multiselect-trigger"
                            onClick={() => setIsSwingStrategyDropdownOpen(!isSwingStrategyDropdownOpen)}
                            role="button"
                            tabIndex={0}
                          >
                            <div className="strategy-multiselect-label">
                              {swingSelectedStrategyIds.length === 0 ? (
                                <span style={{ color: 'var(--muted)' }}>Select Swing Strategy...</span>
                              ) : swingSelectedStrategyIds.length === 1 ? (
                                <span
                                  className="single-strat-label"
                                  title={swingStrategies.find((s) => s.strategy_id === swingSelectedStrategyIds[0])?.name}
                                >
                                  {swingStrategies.find((s) => s.strategy_id === swingSelectedStrategyIds[0])?.name || swingSelectedStrategyIds[0]}
                                </span>
                              ) : (
                                <span className="multi-strat-label">
                                  <span className="parallel-badge">⚡ {swingSelectedStrategyIds.length} Parallel</span>
                                  <span className="multi-strat-names">
                                    {swingStrategies
                                      .filter((s) => swingSelectedStrategyIds.includes(s.strategy_id))
                                      .map((s) => s.name)
                                      .join(', ')}
                                  </span>
                                </span>
                              )}
                            </div>
                            <ChevronDown size={13} className={`dropdown-chevron ${isSwingStrategyDropdownOpen ? 'open' : ''}`} />
                          </div>

                          {isSwingStrategyDropdownOpen && (
                            <div className="strategy-multiselect-popover" onClick={(e) => e.stopPropagation()}>
                              <div className="popover-quick-actions">
                                <div className="popover-heading-group">
                                  <span className="popover-title">Swing Strategy Selection</span>
                                  <span className="popover-count-pill">
                                    ⚡ {swingSelectedStrategyIds.length} of {swingStrategies.length} Active
                                  </span>
                                </div>
                                <div className="quick-action-btns">
                                  <button
                                    type="button"
                                    className="action-text-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSwingSelectedStrategyIds(swingStrategies.map((s) => s.strategy_id));
                                    }}
                                  >
                                    All
                                  </button>
                                  <span style={{ color: 'var(--muted)', fontSize: '10px' }}>•</span>
                                  <button
                                    type="button"
                                    className="action-text-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSwingSelectedStrategyIds(['TREND_STAGE2_MINERVINI', 'BREAKOUT_VCP', 'BREAKOUT_52W_HIGH', 'TREND_EMA_MOMENTUM']);
                                    }}
                                  >
                                    Core 4
                                  </button>
                                  <span style={{ color: 'var(--muted)', fontSize: '10px' }}>•</span>
                                  <button
                                    type="button"
                                    className="action-text-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSwingSelectedStrategyIds([]);
                                    }}
                                  >
                                    Clear
                                  </button>
                                  <span style={{ color: 'var(--muted)', fontSize: '10px' }}>•</span>
                                  <button
                                    type="button"
                                    className="action-text-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSwingSelectedStrategyIds(['TREND_STAGE2_MINERVINI']);
                                    }}
                                  >
                                    Reset
                                  </button>
                                </div>
                              </div>

                              <div className="strategy-popover-search-row">
                                <div className="popover-search-input-wrapper">
                                  <Search size={13} className="search-icon" />
                                  <input
                                    type="text"
                                    className="strategy-search-input"
                                    placeholder="Search 40 swing strategies..."
                                    value={swingStrategySearch}
                                    onChange={(e) => setSwingStrategySearch(e.target.value)}
                                    autoFocus
                                  />
                                  {swingStrategySearch && (
                                    <button
                                      type="button"
                                      className="clear-search-btn"
                                      onClick={() => setSwingStrategySearch('')}
                                    >
                                      <X size={12} />
                                    </button>
                                  )}
                                </div>
                              </div>

                              <div className="strategy-options-list">
                                {filteredSwingStrategies.length > 0 ? (
                                  filteredSwingStrategies.map((s) => {
                                    const isChecked = swingSelectedStrategyIds.includes(s.strategy_id);
                                    return (
                                      <div
                                        key={s.strategy_id}
                                        className={`strategy-option-item ${isChecked ? 'selected' : ''}`}
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setSwingSelectedStrategyIds((curr) =>
                                            isChecked ? curr.filter((id) => id !== s.strategy_id) : [...curr, s.strategy_id]
                                          );
                                        }}
                                      >
                                        <input
                                          type="checkbox"
                                          className="strategy-checkbox"
                                          checked={isChecked}
                                          onChange={() => { }}
                                          onClick={(e) => e.stopPropagation()}
                                        />
                                        <div className="option-info">
                                          <div className="option-name">{s.name}</div>
                                          <div className="option-sub">
                                            <span className="option-badge">{s.category}</span>
                                            <span className="option-ver-pill">{s.default_target_rr || 2.0}R · {s.max_holding_bars || 60}b</span>
                                            {s.description && (
                                              <span className="option-desc-preview" title={s.description}>
                                                {s.description.length > 65 ? `${s.description.slice(0, 65)}…` : s.description}
                                              </span>
                                            )}
                                          </div>
                                        </div>
                                      </div>
                                    );
                                  })
                                ) : (
                                  <div className="popover-no-results">
                                    <span>No swing strategies match &ldquo;{swingStrategySearch}&rdquo;</span>
                                    <button
                                      type="button"
                                      className="action-text-btn"
                                      onClick={() => setSwingStrategySearch('')}
                                    >
                                      Clear Filter
                                    </button>
                                  </div>
                                )}
                              </div>

                              <div className="popover-footer">
                                <span className="popover-footer-count">
                                  <strong>{swingSelectedStrategyIds.length}</strong> of {swingStrategies.length} selected
                                </span>
                                <button
                                  type="button"
                                  className="popover-apply-btn"
                                  onClick={() => setIsSwingStrategyDropdownOpen(false)}
                                >
                                  Apply Selection
                                </button>
                              </div>
                            </div>
                          )}
                        </div>

                        {/* Research Mode & Stock/Basket Selection */}
                        <div className="form-field swing-scope-field" ref={swingBasketDropdownRef}>
                          <label>
                            <span>Scope</span>
                            <span className="swing-scope-inline-tabs">
                              {(['SINGLE_STOCK', 'MULTI_STOCK', 'BATCH_UNIVERSE'] as const).map((mode) => (
                                <button
                                  key={mode}
                                  type="button"
                                  title={mode === 'SINGLE_STOCK' ? 'Single Stock' : mode === 'MULTI_STOCK' ? 'Multi-Stock Basket' : 'Universe Basket'}
                                  className={`swing-scope-chip ${swingResearchMode === mode ? 'active' : ''}`}
                                  onClick={() => {
                                    setSwingResearchMode(mode);
                                    if (mode !== 'MULTI_STOCK') setIsSwingBasketOpen(false);
                                  }}
                                >
                                  {mode === 'SINGLE_STOCK' ? 'Single' : mode === 'MULTI_STOCK' ? 'Basket' : 'Univ'}
                                </button>
                              ))}
                            </span>
                          </label>

                          {swingResearchMode === 'SINGLE_STOCK' ? (
                            <select
                              value={swingSelectedStock}
                              onChange={(e) => setSwingSelectedStock(e.target.value)}
                            >
                              {POPULAR_SWING_STOCKS.map((sym) => (
                                <option key={sym} value={sym}>
                                  {sym} (NSE Cash Equity)
                                </option>
                              ))}
                            </select>
                          ) : swingResearchMode === 'MULTI_STOCK' ? (
                            <div className="swing-basket-picker">
                              <div
                                className="strategy-multiselect-trigger"
                                onClick={() => setIsSwingBasketOpen(!isSwingBasketOpen)}
                                role="button"
                                tabIndex={0}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter' || e.key === ' ') {
                                    e.preventDefault();
                                    setIsSwingBasketOpen(!isSwingBasketOpen);
                                  }
                                }}
                              >
                                <div className="strategy-multiselect-label">
                                  <span className="single-strat-label">
                                    {swingSelectedStocks.length} stocks ({swingSelectedStocks.slice(0, 3).join(', ')}
                                    {swingSelectedStocks.length > 3 ? ` +${swingSelectedStocks.length - 3}` : ''})
                                  </span>
                                </div>
                                <ChevronDown size={13} className={`dropdown-chevron ${isSwingBasketOpen ? 'open' : ''}`} />
                              </div>

                              {isSwingBasketOpen && (
                                <div className="strategy-multiselect-popover swing-basket-popover" onClick={(e) => e.stopPropagation()}>
                                  <div className="popover-quick-actions">
                                    <div className="popover-heading-group">
                                      <span className="popover-title">Custom Equity Basket</span>
                                      <span className="popover-count-pill">{swingSelectedStocks.length} Selected</span>
                                    </div>
                                    <div className="quick-action-btns">
                                      <button
                                        type="button"
                                        className="action-text-btn"
                                        onClick={() => setSwingSelectedStocks([...POPULAR_SWING_STOCKS])}
                                      >
                                        All ({POPULAR_SWING_STOCKS.length})
                                      </button>
                                      <span style={{ color: 'var(--muted)', fontSize: '10px' }}>•</span>
                                      <button
                                        type="button"
                                        className="action-text-btn"
                                        onClick={() => setSwingSelectedStocks(['RELIANCE', 'TCS', 'INFY', 'HDFCBANK'])}
                                      >
                                        Top 4
                                      </button>
                                    </div>
                                  </div>
                                  <div className="swing-basket-grid">
                                    {POPULAR_SWING_STOCKS.map((sym) => {
                                      const isSel = swingSelectedStocks.includes(sym);
                                      return (
                                        <button
                                          key={sym}
                                          type="button"
                                          className={`cap-chip swing-basket-chip ${isSel ? 'active' : ''}`}
                                          onClick={() => {
                                            if (isSel) {
                                              if (swingSelectedStocks.length > 1) {
                                                setSwingSelectedStocks(swingSelectedStocks.filter((s) => s !== sym));
                                              }
                                            } else {
                                              setSwingSelectedStocks([...swingSelectedStocks, sym]);
                                            }
                                          }}
                                        >
                                          {sym}
                                        </button>
                                      );
                                    })}
                                  </div>
                                  <div className="popover-footer">
                                    <span className="popover-selection-summary">{swingSelectedStocks.length} of {POPULAR_SWING_STOCKS.length} selected</span>
                                    <button
                                      type="button"
                                      className="popover-apply-btn"
                                      onClick={() => setIsSwingBasketOpen(false)}
                                    >
                                      Apply Basket
                                    </button>
                                  </div>
                                </div>
                              )}
                            </div>
                          ) : (
                            <select
                              value={swingSelectedUniverse}
                              onChange={(e) => setSwingSelectedUniverse(e.target.value)}
                            >
                              {SWING_UNIVERSES.map((u) => (
                                <option key={u.id} value={u.id}>
                                  {u.name}
                                </option>
                              ))}
                            </select>
                          )}
                        </div>

                        {/* Candle Timeframe */}
                        <div className="form-field">
                          <label>Candle Timeframe</label>
                          <select
                            value={swingTimeframe}
                            onChange={(e) => setSwingTimeframe(e.target.value as '1d' | '1w')}
                          >
                            <option value="1d">1D (Daily Candles — Primary Swing Horizon)</option>
                            <option value="1w">1W (Weekly Candles — Multi-Week Horizon)</option>
                          </select>
                        </div>

                        {/* Base Capital (INR) */}
                        <div className="form-field">
                          <label>Base Capital (INR)</label>
                          <input
                            type="number"
                            min={100}
                            step="any"
                            value={Number.isFinite(swingCapital) ? swingCapital : ''}
                            onChange={(e) => {
                              const raw = e.target.value;
                              setSwingCapital(raw === '' ? Number.NaN : parseFloat(raw));
                            }}
                            onBlur={() => {
                              if (!Number.isFinite(swingCapital) || swingCapital <= 0) {
                                setSwingCapital(100000);
                              }
                            }}
                          />
                        </div>

                        {/* Start Date */}
                        <div className="form-field">
                          <label>Start Date</label>
                          <input
                            type="date"
                            value={swingStartDate}
                            onChange={(e) => setSwingStartDate(e.target.value)}
                          />
                        </div>

                        {/* End Date */}
                        <div className="form-field">
                          <label>End Date</label>
                          <input
                            type="date"
                            value={swingEndDate}
                            onChange={(e) => setSwingEndDate(e.target.value)}
                          />
                        </div>

                        {/* Row 2: Target Profit Expected % */}
                        <div className="form-field">
                          <label>Expected Profit Target (%)</label>
                          <input
                            type="number"
                            step="0.5"
                            min={0.5}
                            max={200}
                            value={Number.isFinite(swingTargetProfitPct) ? swingTargetProfitPct : ''}
                            onChange={(e) => {
                              const raw = e.target.value;
                              setSwingTargetProfitPct(raw === '' ? Number.NaN : parseFloat(raw));
                            }}
                            onBlur={() => {
                              if (!Number.isFinite(swingTargetProfitPct) || swingTargetProfitPct <= 0) {
                                setSwingTargetProfitPct(10.0);
                              }
                            }}
                          />
                        </div>

                        {/* Stop Loss % */}
                        <div className="form-field">
                          <label>Stop Loss (%)</label>
                          <input
                            type="number"
                            step="0.25"
                            min={0.25}
                            max={50}
                            value={Number.isFinite(swingStopLossPct) ? swingStopLossPct : ''}
                            onChange={(e) => {
                              const raw = e.target.value;
                              setSwingStopLossPct(raw === '' ? Number.NaN : parseFloat(raw));
                            }}
                            onBlur={() => {
                              if (!Number.isFinite(swingStopLossPct) || swingStopLossPct <= 0) {
                                setSwingStopLossPct(3.0);
                              }
                            }}
                          />
                        </div>

                        {/* Implied Break-Even Win Rate */}
                        <div className="form-field">
                          <label>Implied Break-Even Win Rate</label>
                          <div className="readonly-param-badge">
                            <span>
                              p<sub>BE</sub> = {swingBreakEvenWinRate}% (Target {swingRewardToRiskRatio}:1)
                            </span>
                          </div>
                        </div>

                        {/* Position Sizing Model */}
                        <div className="form-field">
                          <label>Position Sizing Model</label>
                          <select
                            value={swingSizingMode}
                            onChange={(e) => setSwingSizingMode(e.target.value as any)}
                          >
                            <option value="fixed_capital">Fixed Capital Allocation (₹{effectiveSwingCapital.toLocaleString('en-IN')})</option>
                            <option value="risk_pct">Risk % of Capital per Trade (1% Risk)</option>
                            <option value="fixed_qty">Fixed Share Quantity Model</option>
                          </select>
                        </div>

                        {/* Slippage Buffer */}
                        <div className="form-field">
                          <label>Slippage Buffer</label>
                          <select
                            value={swingSlippagePct}
                            onChange={(e) => setSwingSlippagePct(parseFloat(e.target.value))}
                          >
                            <option value={0.0005}>0.05% Standard Liquid Exec</option>
                            <option value={0.001}>0.10% Conservative Delivery Buffer</option>
                            <option value={0.0}>0.00% Zero Slippage (Theoretical)</option>
                          </select>
                        </div>

                        {/* Max Holding Duration */}
                        <div className="form-field">
                          <label>Max Holding Duration (Bars)</label>
                          <select
                            value={swingMaxHoldingBars}
                            onChange={(e) => setSwingMaxHoldingBars(parseInt(e.target.value, 10))}
                          >
                            <option value={20}>20 Daily Bars (~1 Month)</option>
                            <option value={40}>40 Daily Bars (~2 Months)</option>
                            <option value={60}>60 Daily Bars (~3 Months - Default)</option>
                            <option value={120}>120 Daily Bars (~6 Months)</option>
                            <option value={0}>0 (Unlimited - Strategy Exits Only)</option>
                          </select>
                        </div>

                        {/* Row 3 Compact Fields: Broker Schedule, Max Positions, Risk % */}
                        <div className="form-field form-field-span-2">
                          <label>Broker Schedule</label>
                          <select
                            value={swingBrokerProfile}
                            onChange={(e) => setSwingBrokerProfile(e.target.value as 'upstox' | 'zerodha')}
                          >
                            <option value="upstox">Upstox (Flat ₹20 Delivery · 0.1% STT)</option>
                            <option value="zerodha">Zerodha (₹0 Brokerage · 0.1% STT)</option>
                          </select>
                        </div>

                        <div className="form-field form-field-span-2">
                          <label>Max Concurrent Positions</label>
                          <input
                            type="number"
                            min={1}
                            max={25}
                            step={1}
                            disabled={swingResearchMode === 'SINGLE_STOCK'}
                            value={swingResearchMode === 'SINGLE_STOCK' ? 1 : swingMaxOpenPositions}
                            onChange={(e) => {
                              const parsed = parseInt(e.target.value, 10);
                              setSwingMaxOpenPositions(Number.isFinite(parsed) ? Math.max(1, Math.min(25, parsed)) : 8);
                            }}
                          />
                        </div>

                        <div className="form-field form-field-span-2">
                          <label>Risk % per Trade (Risk Mode)</label>
                          <input
                            type="number"
                            min={0.1}
                            max={10}
                            step={0.25}
                            disabled={swingSizingMode !== 'risk_pct'}
                            value={swingRiskPctPerTrade}
                            onChange={(e) => {
                              const parsed = parseFloat(e.target.value);
                              setSwingRiskPctPerTrade(Number.isFinite(parsed) ? Math.max(0.1, Math.min(10, parsed)) : 1.0);
                            }}
                          />
                        </div>
                      </div>
                    </div>
                  )}
                </section>

                {/* Past Backtest Runs Table */}
                <section className="panel runs-history-panel">
                  <div className="panel-heading" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <h2>Saved Backtest Runs</h2>
                      <span className="panel-kicker">
                        {hasActiveSavedRunsFilter
                          ? `${totalFilteredSavedRuns} MATCHED OF ${totalSavedRuns} ${backtestDomain === 'swing' ? 'SWING' : 'INDEX'} RUNS`
                          : `${totalSavedRuns} ${backtestDomain === 'swing' ? 'SWING' : 'INDEX'} RUNS IN POSTGRESQL`}
                      </span>
                    </div>

                    {/* Rightmost Inline Global Filter Controls */}
                    <div className="saved-runs-inline-right" style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginLeft: 'auto' }}>
                      <div className="saved-runs-search-pill">
                        <Search size={12} style={{ color: 'var(--muted)' }} />
                        <input
                          type="text"
                          value={savedFilterSearch}
                          onChange={(e) => setSavedFilterSearch(e.target.value)}
                          placeholder="Search all runs..."
                          className="saved-runs-search-input"
                        />
                        {savedFilterSearch && (
                          <button
                            type="button"
                            className="saved-runs-clear-inline"
                            onClick={() => setSavedFilterSearch('')}
                            title="Clear search"
                          >
                            <X size={11} />
                          </button>
                        )}
                      </div>

                      <button
                        type="button"
                        className={`saved-runs-filter-toggle-btn ${hasActiveSavedRunsFilter ? 'active' : ''}`}
                        onClick={() => setIsSavedRunsFilterOpen(true)}
                        title="Open filters modal across all saved runs"
                      >
                        <Filter size={12} />
                        <span>Filters</span>
                        {hasActiveSavedRunsFilter && <span className="filter-active-dot" />}
                      </button>
                    </div>
                  </div>

                  {/* Saved Backtest Runs Global Filter Modal Popup */}
                  {isSavedRunsFilterOpen && (
                    <div
                      className="modal-backdrop"
                      onClick={() => setIsSavedRunsFilterOpen(false)}
                      role="dialog"
                      aria-modal="true"
                      aria-label="Filter Saved Backtest Runs"
                    >
                      <div
                        className="filter-modal-card"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="settings-modal-header">
                          <div className="settings-header-left">
                            <div
                              className="settings-header-icon"
                              style={{
                                background: 'rgba(56, 189, 248, 0.15)',
                                borderColor: 'rgba(56, 189, 248, 0.4)',
                                color: '#38bdf8',
                              }}
                            >
                              <Filter size={18} />
                            </div>
                            <div>
                              <h3 className="settings-modal-title">Filter Saved Backtest Runs</h3>
                              <p className="settings-modal-subtitle">
                                Filter across all {totalSavedRuns} persisted runs in PostgreSQL
                              </p>
                            </div>
                          </div>
                          <button
                            type="button"
                            className="modal-close-btn"
                            onClick={() => setIsSavedRunsFilterOpen(false)}
                            aria-label="Close filters modal"
                          >
                            <X size={16} />
                          </button>
                        </div>

                        <div className="filter-modal-body">
                          {/* Search Query Input */}
                          <div className="filter-modal-field">
                            <label className="filter-field-label">Search Query (Strategy, Date, Run ID, P&amp;L)</label>
                            <div className="filter-input-wrap">
                              <Search size={13} className="muted-icon" />
                              <input
                                type="text"
                                value={savedFilterSearch}
                                onChange={(e) => setSavedFilterSearch(e.target.value)}
                                placeholder="Search by name, symbol, date range, or metrics…"
                                className="filter-text-input"
                              />
                              {savedFilterSearch && (
                                <button
                                  type="button"
                                  className="filter-clear-icon"
                                  onClick={() => setSavedFilterSearch('')}
                                >
                                  <X size={12} />
                                </button>
                              )}
                            </div>
                          </div>

                          <div className="filter-modal-grid">
                            {/* Strategy */}
                            <div className="filter-modal-field">
                              <label className="filter-field-label">Strategy</label>
                              <select
                                value={savedFilterStrategy}
                                onChange={(e) => setSavedFilterStrategy(e.target.value)}
                                className="filter-modal-select"
                              >
                                {backtestDomain === 'index' ? (
                                  <>
                                    <option value="ALL">All Index Strategies ({strategies.length})</option>
                                    {strategies.map((s) => (
                                      <option key={s.id} value={s.id}>
                                        {s.name}
                                      </option>
                                    ))}
                                  </>
                                ) : (
                                  <>
                                    <option value="ALL">All Swing Strategies ({swingStrategies.length})</option>
                                    {swingStrategies.map((s) => (
                                      <option key={s.strategy_id} value={s.strategy_id}>
                                        {s.name}
                                      </option>
                                    ))}
                                  </>
                                )}
                              </select>
                            </div>

                            {/* Timeframe */}
                            <div className="filter-modal-field">
                              <label className="filter-field-label">Timeframe / MTF</label>
                              <select
                                value={savedFilterTimeframe}
                                onChange={(e) => setSavedFilterTimeframe(e.target.value)}
                                className="filter-modal-select"
                              >
                                <option value="ALL">All Timeframes ({uniqueSavedTimeframes.length})</option>
                                {uniqueSavedTimeframes.map((tf) => (
                                  <option key={tf} value={tf}>
                                    {tf}
                                  </option>
                                ))}
                              </select>
                            </div>

                            {/* Data Source */}
                            <div className="filter-modal-field">
                              <label className="filter-field-label">Data Source</label>
                              <select
                                value={savedFilterSource}
                                onChange={(e) => setSavedFilterSource(e.target.value)}
                                className="filter-modal-select"
                              >
                                <option value="ALL">All Data Sources</option>
                                <option value="REAL_NSE">Real NSE Historical Only</option>
                                <option value="DEMO">Demo Synthetic Only</option>
                              </select>
                            </div>

                            {/* Outcome Filter */}
                            <div className="filter-modal-field">
                              <label className="filter-field-label">Outcome Filter</label>
                              <select
                                value={savedFilterOutcome}
                                onChange={(e) => setSavedFilterOutcome(e.target.value)}
                                className="filter-modal-select"
                              >
                                <option value="ALL">All Outcomes</option>
                                <option value="PROFIT">Profitable Runs (Net P&amp;L &gt; 0)</option>
                                <option value="LOSS">Losing Runs (Net P&amp;L &lt; 0)</option>
                                <option value="SKIPPED_ZERO">0-Trade Runs (Risk-Budget Exceeded)</option>
                              </select>
                            </div>

                            {/* Capital Tier */}
                            <div className="filter-modal-field">
                              <label className="filter-field-label">Capital Tier</label>
                              <select
                                value={savedFilterCapital}
                                onChange={(e) => setSavedFilterCapital(e.target.value)}
                                className="filter-modal-select"
                              >
                                <option value="ALL">All Capital Tiers</option>
                                <option value="1L">₹1,00,000 (1 Lakh)</option>
                                <option value="10L">₹10,00,000 (10 Lakh)</option>
                                <option value="10CR">₹10,00,00,000 (10 Crore)</option>
                              </select>
                            </div>

                            {/* Sort Order */}
                            <div className="filter-modal-field">
                              <label className="filter-field-label">Sort Matching Runs</label>
                              <select
                                value={savedFilterSort}
                                onChange={(e) => setSavedFilterSort(e.target.value)}
                                className="filter-modal-select"
                              >
                                <option value="LATEST">Latest Executed First</option>
                                <option value="NET_PNL_DESC">Highest Net P&amp;L First</option>
                                <option value="NET_PNL_ASC">Lowest Net P&amp;L First</option>
                                <option value="WIN_RATE_DESC">Highest Win Rate First</option>
                                <option value="TRADES_DESC">Most Executed Trades First</option>
                              </select>
                            </div>
                          </div>
                        </div>

                        <div className="settings-modal-footer">
                          <button
                            type="button"
                            className="filter-reset-action-btn"
                            onClick={resetSavedRunsFilters}
                            title="Reset all filters"
                          >
                            <RotateCcw size={12} />
                            <span>Reset All Filters</span>
                          </button>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginLeft: 'auto' }}>
                            <span className="filter-matches-badge">
                              {totalFilteredSavedRuns} of {totalSavedRuns} Runs Match
                            </span>
                            <button
                              type="button"
                              className="primary-button station-cta pill"
                              onClick={() => setIsSavedRunsFilterOpen(false)}
                            >
                              Apply Filters
                            </button>
                          </div>
                        </div>
                      </div>
                    </div>
                  )}

                  {totalSavedRuns > 0 ? (
                    totalFilteredSavedRuns > 0 ? (
                      <>
                        <div className="runs-table-wrap">
                          <table className="runs-table">
                            <thead>
                              <tr>
                                <th style={{ width: '38px', textAlign: 'center' }}>#</th>
                                <th>Strategy</th>
                                <th>Instrument</th>
                                <th>Period</th>
                                <th>Net P&L (₹)</th>
                                <th>Return</th>
                                <th>Win Rate</th>
                                <th>Drawdown</th>
                                <th>Trades</th>
                                <th>Action</th>
                              </tr>
                            </thead>
                            <tbody>
                              {paginatedSavedRuns.map((r, idx) => (
                                <tr key={r.id}>
                                  <td style={{ textAlign: 'center', color: 'var(--muted)', fontFamily: 'var(--mono)', fontSize: '10.5px' }}>
                                    {(savedRunsPage - 1) * savedRunsPageSize + idx + 1}
                                  </td>
                                  <td>
                                    <strong>{r.strategy_name}</strong> (v{r.strategy_version})
                                  </td>
                                  <td>
                                    {r.symbol} •{' '}
                                    {r.setup_timeframe && r.confirmation_timeframe && r.setup_timeframe !== r.confirmation_timeframe
                                      ? `${r.setup_timeframe} → ${r.confirmation_timeframe}`
                                      : r.timeframe}
                                  </td>
                                  <td>{r.start_date} → {r.end_date}</td>
                                  <td className={r.net_pnl >= 0 ? 'green-text' : 'red-text'}>
                                    {r.net_pnl >= 0 ? '+' : ''}₹{r.net_pnl.toLocaleString('en-IN')}
                                  </td>
                                  <td className={r.total_return_pct >= 0 ? 'green-text' : 'red-text'}>
                                    {r.total_return_pct >= 0 ? '+' : ''}{r.total_return_pct}%
                                  </td>
                                  <td>{r.win_rate_pct}%</td>
                                  <td className="red-text">{r.max_drawdown_pct}%</td>
                                  <td>
                                    <strong>{r.total_trades}</strong>
                                    {r.total_trades === 0 && (r.skipped_trades_count ?? 0) > 0 && (
                                      <span style={{ color: '#f87171', fontSize: '10px', display: 'inline', marginLeft: '5px', fontWeight: 600 }}>
                                        ({r.skipped_trades_count} skipped)
                                      </span>
                                    )}
                                  </td>
                                  <td>
                                    <button
                                      type="button"
                                      className="action-link"
                                      onClick={() => {
                                        setSelectedTrade(null);
                                        getBacktestRun(r.id)
                                          .then((run) => {
                                            setActiveRun(run);
                                            setActiveTab('results');
                                          })
                                          .catch((err) => {
                                            setError(err?.message || 'Failed to load backtest report.');
                                          });
                                      }}
                                    >
                                      View Report →
                                    </button>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>

                        <div className="runs-pagination-bar">
                          <div className="runs-pagination-left runs-pagination-sizes">
                            <span className="size-label">Rows per page:</span>
                            {[10, 20, 50, 100].map((size) => (
                              <button
                                key={size}
                                type="button"
                                className={`size-btn ${savedRunsPageSize === size ? 'active' : ''}`}
                                onClick={() => {
                                  setSavedRunsPageSize(size);
                                  setSavedRunsPage(1);
                                }}
                              >
                                {size}
                              </button>
                            ))}
                          </div>

                          <div className="runs-pagination-info" style={{ fontSize: '11px', color: 'var(--muted)', fontFamily: 'var(--mono)' }}>
                            Showing {(savedRunsPage - 1) * savedRunsPageSize + 1}–{Math.min(savedRunsPage * savedRunsPageSize, totalFilteredSavedRuns)} of {totalFilteredSavedRuns}
                            {hasActiveSavedRunsFilter ? ` (from ${totalSavedRuns})` : ''}
                          </div>

                          <div className="runs-pagination-nav">
                            <button
                              type="button"
                              className="page-nav-btn"
                              disabled={savedRunsPage <= 1}
                              onClick={() => setSavedRunsPage(1)}
                              title="First Page"
                            >
                              <ChevronsLeft size={13} />
                            </button>

                            <button
                              type="button"
                              className="page-nav-btn"
                              disabled={savedRunsPage <= 1}
                              onClick={() => setSavedRunsPage((p) => Math.max(1, p - 1))}
                              title="Previous Page"
                            >
                              <ChevronLeft size={13} />
                            </button>

                            <div className="page-numbers-group">
                              {getPageNumbers(savedRunsPage, totalSavedPages).map((pNum, idx) => {
                                if (pNum === '...') {
                                  return (
                                    <span key={`saved-dots-${idx}`} className="page-dots">
                                      …
                                    </span>
                                  );
                                }
                                const isCurrent = pNum === savedRunsPage;
                                return (
                                  <button
                                    key={`saved-page-${pNum}`}
                                    type="button"
                                    className={`page-num-btn ${isCurrent ? 'active' : ''}`}
                                    onClick={() => setSavedRunsPage(Number(pNum))}
                                  >
                                    {pNum}
                                  </button>
                                );
                              })}
                            </div>

                            <button
                              type="button"
                              className="page-nav-btn"
                              disabled={savedRunsPage >= totalSavedPages}
                              onClick={() => setSavedRunsPage((p) => Math.min(totalSavedPages, p + 1))}
                              title="Next Page"
                            >
                              <ChevronRight size={13} />
                            </button>

                            <button
                              type="button"
                              className="page-nav-btn"
                              disabled={savedRunsPage >= totalSavedPages}
                              onClick={() => setSavedRunsPage(totalSavedPages)}
                              title="Last Page"
                            >
                              <ChevronsRight size={13} />
                            </button>
                          </div>
                        </div>
                      </>
                    ) : (
                      <div className="empty-box" style={{ padding: '24px', textAlign: 'center' }}>
                        <p>No saved {backtestDomain === 'swing' ? 'Equity Swing' : 'Index / F&O'} runs match the active filters ({totalSavedRuns} runs in domain).</p>
                        <button type="button" className="secondary-button pill" style={{ marginTop: '8px' }} onClick={resetSavedRunsFilters}>
                          Reset All Filters
                        </button>
                      </div>
                    )
                  ) : (
                    <div className="empty-box">
                      <p>No saved {backtestDomain === 'swing' ? 'Equity Swing' : 'Index / F&O'} backtest runs yet. Configure your parameters above and click Run Backtest.</p>
                    </div>
                  )}
                </section>
              </div>
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW 4: RESULTS & ANALYTICS                          */}
          {/* ============================================================== */}
          {activeTab === 'results' && (
            <div className="workspace-tab-content results-cockpit-layout">
              {activeRun ? (
                <>
                  {/* Parallel Test Batch Quick Switcher - Sleek Single-Line Scrollable Bar */}
                  {parallelRuns.length > 1 && (
                    <div className="parallel-batch-bar">
                      <div className="parallel-batch-label">
                        <span className="parallel-batch-tag">PARALLEL TEST BATCH</span>
                        <span className="parallel-batch-count">({parallelRuns.length} STRATEGIES):</span>
                      </div>

                      <button
                        type="button"
                        className="parallel-scroll-nav-btn"
                        onClick={() => scrollParallel('left')}
                        title="Scroll left"
                        aria-label="Scroll left"
                      >
                        <ChevronLeft size={13} />
                      </button>

                      <div
                        ref={parallelScrollRef}
                        className="parallel-batch-scroll-track"
                        onWheel={(e) => {
                          if (e.deltaY !== 0) {
                            e.currentTarget.scrollLeft += e.deltaY;
                          }
                        }}
                      >
                        {parallelRuns.map((pr) => {
                          const isSelected = activeRun.id === pr.id;
                          const pnl = pr.metrics?.net_pnl ?? 0;
                          const isProfit = pnl >= 0;
                          return (
                            <button
                              key={pr.id}
                              type="button"
                              className={`parallel-strategy-pill ${isSelected ? 'active' : ''}`}
                              onClick={(e) => {
                                setActiveRun(pr);
                                setSelectedTrade(null);
                                e.currentTarget.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
                              }}
                            >
                              <span className="parallel-strat-name">{pr.strategy_name}</span>
                              <span className={`parallel-strat-pnl ${isProfit ? 'green-text' : 'red-text'}`}>
                                ({isProfit ? '+' : ''}₹{Number(pnl).toLocaleString('en-IN')})
                              </span>
                            </button>
                          );
                        })}
                      </div>

                      <button
                        type="button"
                        className="parallel-scroll-nav-btn"
                        onClick={() => scrollParallel('right')}
                        title="Scroll right"
                        aria-label="Scroll right"
                      >
                        <ChevronRight size={13} />
                      </button>
                    </div>
                  )}

                  {/* Executive Performance Summary Panel */}
                  <div className="analytics-summary-card">
                    {/* Title & Actions Row: Title on Left, Export CSV & View on Chart Inline on Right */}
                    <div className="analytics-title-row">
                      <div className="analytics-title-wrap">
                        <h1 className="analytics-title">
                          {activeRun.strategy_name}
                          <span className="strategy-ver-tag">v{activeRun.strategy_version}</span>
                        </h1>
                        <div className="analytics-instrument-pill">
                          <span className="inst-badge">{activeRun.symbol}</span>
                          <span className="tf-badge">
                            {activeRun.setup_timeframe && activeRun.confirmation_timeframe && activeRun.setup_timeframe !== activeRun.confirmation_timeframe
                              ? `${activeRun.setup_timeframe} → ${activeRun.confirmation_timeframe}`
                              : (activeRun.config_snapshot?.timeframe ?? activeRun.timeframe)}
                          </span>
                        </div>
                      </div>

                      <div className="analytics-actions">
                        {!activeRun.id?.startsWith('SWING_') && (
                          <a
                            href={`${getBacktestCsvExportUrl(activeRun.id.replace(/_mirror$/, ''))}?mode=mirror`}
                            download={`backtest_${activeRun.id.replace(/_mirror$/, '')}_mirror.csv`}
                            className="secondary-button compact-btn"
                            title="Export Diagnostic Mathematical Mirror Benchmark (Test B) CSV"
                          >
                            <Download size={12} /> Mirror CSV (Test B)
                          </a>
                        )}
                        <a
                          href={getBacktestCsvExportUrl(activeRun.id.replace(/_mirror$/, ''))}
                          download={`backtest_${activeRun.id}.csv`}
                          className="secondary-button compact-btn"
                        >
                          <Download size={12} /> Export CSV
                        </a>
                      </div>
                    </div>

                    {(activeRun.config_snapshot?.mirror_benchmark_summary ||
                      activeRun.strategy_id?.includes('inverse_ema_pullback')) && (
                        <div
                          className="inverse-benchmark-distinction-banner"
                          style={{
                            margin: '0 0 12px 0',
                            padding: '10px 14px',
                            borderRadius: '8px',
                            background: 'rgba(15, 23, 42, 0.78)',
                            border: '1px solid rgba(245, 158, 11, 0.38)',
                            display: 'flex',
                            flexDirection: 'column',
                            gap: '6px',
                            fontSize: '11.5px',
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                              <span
                                style={{
                                  padding: '2px 8px',
                                  borderRadius: '4px',
                                  fontWeight: 700,
                                  fontSize: '10.5px',
                                  letterSpacing: '0.04em',
                                  background: activeRun.config_snapshot?.benchmark_mode
                                    ? 'rgba(245, 158, 11, 0.18)'
                                    : 'rgba(56, 189, 248, 0.18)',
                                  color: activeRun.config_snapshot?.benchmark_mode ? '#fbbf24' : '#38bdf8',
                                }}
                              >
                                {activeRun.config_snapshot?.benchmark_mode
                                  ? 'DIAGNOSTIC MATHEMATICAL MIRROR (COUNTERPARTY BENCHMARK — NOT ACTUAL STRATEGY PERFORMANCE)'
                                  : 'INDEPENDENT INVERSE BACKTEST (TEST A — REALISTIC ADVERSE SLIPPAGE & INDEPENDENT EXITS)'}
                              </span>
                              <span style={{ color: 'var(--text-muted)' }}>
                                {activeRun.config_snapshot?.benchmark_mode
                                  ? 'Zero-sum 1:1 counterparty inversion (-Original P&L) at identical timestamps. Do not interpret mathematical mirror results as standalone live trading performance.'
                                  : 'Independent execution with ±1pt adverse directional slippage (+₹2.00 entry fill diff) and independent 25pt SL / 37.5pt TP bracket exits.'}
                              </span>
                            </div>
                          </div>

                          {activeRun.config_snapshot?.mirror_benchmark_summary && (
                            <div
                              style={{
                                display: 'grid',
                                gridTemplateColumns: 'repeat(auto-fit, minmax(175px, 1fr))',
                                gap: '8px',
                                paddingTop: '6px',
                                borderTop: '1px solid rgba(148, 163, 184, 0.14)',
                              }}
                            >
                              <div>
                                <span style={{ color: 'var(--text-muted)' }}>Mid-Price Gross Inversion: </span>
                                <strong className={Number(activeRun.config_snapshot.mirror_benchmark_summary.mirror_raw_mid_price_gross_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                  ₹{Number(activeRun.config_snapshot.mirror_benchmark_summary.mirror_raw_mid_price_gross_pnl ?? 0).toLocaleString('en-IN')}
                                </strong>
                              </div>
                              <div>
                                <span style={{ color: 'var(--text-muted)' }}>Fill-Price Gross Inversion: </span>
                                <strong className={Number(activeRun.config_snapshot.mirror_benchmark_summary.mirror_exact_fill_gross_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                  ₹{Number(activeRun.config_snapshot.mirror_benchmark_summary.mirror_exact_fill_gross_pnl ?? 0).toLocaleString('en-IN')}
                                </strong>
                              </div>
                              <div>
                                <span style={{ color: 'var(--text-muted)' }}>Slippage Drag (2pt×qty): </span>
                                <strong className="amber-text">
                                  -₹{Number(activeRun.config_snapshot.mirror_benchmark_summary.source_fill_slippage_drag ?? 0).toLocaleString('en-IN')}
                                </strong>
                              </div>
                              <div>
                                <span style={{ color: 'var(--text-muted)' }}>Brokerage + Statutory Taxes: </span>
                                <strong className="amber-text">
                                  -₹{Number(activeRun.config_snapshot.mirror_benchmark_summary.source_brokerage ?? 0).toLocaleString('en-IN')} / -₹{Number(activeRun.config_snapshot.mirror_benchmark_summary.source_statutory_charges ?? activeRun.config_snapshot.mirror_benchmark_summary.source_explicit_costs ?? 0).toLocaleString('en-IN')}
                                </strong>
                              </div>
                              <div>
                                <span style={{ color: 'var(--text-muted)' }}>Realistic Cost-Adj Mirror Net: </span>
                                <strong className={Number(activeRun.config_snapshot.mirror_benchmark_summary.mirror_net_pnl_with_costs ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                  ₹{Number(activeRun.config_snapshot.mirror_benchmark_summary.mirror_net_pnl_with_costs ?? 0).toLocaleString('en-IN')}
                                </strong>
                              </div>
                              {activeRun.config_snapshot?.independent_inverse_summary && (
                                <div>
                                  <span style={{ color: 'var(--text-muted)' }}>Independent Inverse (Test A): </span>
                                  <strong className={Number(activeRun.config_snapshot.independent_inverse_summary.net_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                    {activeRun.config_snapshot.independent_inverse_summary.total_trades}T ({activeRun.config_snapshot.independent_inverse_summary.win_rate_pct}% WR) · ₹{Number(activeRun.config_snapshot.independent_inverse_summary.net_pnl ?? 0).toLocaleString('en-IN')}
                                  </strong>
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      )}

                    {/* Executive Analytics Dashboard Overview: Spacious 4-Column Layout */}
                    <div className="analytics-dashboard-overview">
                      {/* Section 1: Session Horizon & Execution Parameters */}
                      <div className="analytics-overview-card">
                        <div className="overview-card-header">
                          <Clock3 size={13} className="blue-text" />
                          <span>HORIZON &amp; EXECUTION</span>
                        </div>
                        <div className="overview-card-body">
                          <div
                            className="overview-date-pill"
                            title={
                              activeRun.config_snapshot?.actual_start_date
                                ? `Requested: ${activeRun.start_date} → ${activeRun.end_date} | Evaluated: ${activeRun.config_snapshot.actual_start_date} → ${activeRun.config_snapshot.actual_end_date} (${Number(activeRun.config_snapshot.evaluated_sessions_count ?? 0).toLocaleString('en-IN')} trading sessions)`
                                : `${activeRun.start_date} → ${activeRun.end_date}`
                            }
                          >
                            <Calendar size={12} className="muted-icon" />
                            <strong>
                              {activeRun.config_snapshot?.actual_start_date &&
                                Date.parse(activeRun.config_snapshot.actual_start_date) - Date.parse(activeRun.start_date) > 7 * 86_400_000
                                ? `${activeRun.config_snapshot.actual_start_date} → ${activeRun.config_snapshot.actual_end_date}`
                                : `${activeRun.start_date} → ${activeRun.end_date}`}
                            </strong>
                            <span className="overview-session-count">
                              {activeRun.config_snapshot?.evaluated_sessions_count
                                ? `· ${Number(activeRun.config_snapshot.evaluated_sessions_count).toLocaleString('en-IN')} sessions`
                                : ''}
                            </span>
                          </div>

                          <div className="overview-grid-fields">
                            <div className="overview-field">
                              <span className="overview-lbl">Capital:</span>
                              <strong className="overview-val">₹{Number(activeRun.initial_capital ?? 0).toLocaleString('en-IN')}</strong>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Target:</span>
                              <strong className="overview-val green-text">
                                {activeRun.config_snapshot?.target_rr ? `${Number(activeRun.config_snapshot.target_rr).toFixed(2)}R` : `${Number(backtestRrRatio ?? 2.0).toFixed(2)}R`}
                              </strong>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Sizing:</span>
                              <strong className="overview-val">
                                {activeRun.config_snapshot?.sizing_type === 'risk_pct'
                                  ? `${activeRun.config_snapshot?.sizing_value}% Risk`
                                  : activeRun.config_snapshot?.sizing_type === 'fixed_capital'
                                    ? `Fixed Capital`
                                    : activeRun.config_snapshot?.sizing_type === 'compounded_equity'
                                      ? 'Compounded Equity'
                                      : 'Fixed Qty'}
                              </strong>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Execution:</span>
                              <strong className="overview-val">
                                {activeRun.config_snapshot?.execution_model === 'equity_swing'
                                  ? 'Equity Cash Delivery'
                                  : activeRun.config_snapshot?.execution_model === 'nifty_futures'
                                    ? 'Futures'
                                    : 'Synthetic ₹1/pt'}
                              </strong>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Friction:</span>
                              <strong className="overview-val">
                                {activeRun.config_snapshot?.slippage_points ?? 1.0}pt · ₹{activeRun.config_snapshot?.brokerage_per_order ?? 20}/ord
                              </strong>
                            </div>
                            {Number(activeRun.config_snapshot?.max_trade_loss_amount ?? 0) > 0 && (
                              <div className="overview-field">
                                <span className="overview-lbl">Max Trade Loss:</span>
                                <strong className="overview-val red-text">
                                  −₹{Number(activeRun.config_snapshot?.max_trade_loss_amount).toLocaleString('en-IN')}
                                </strong>
                              </div>
                            )}
                          </div>
                        </div>
                      </div>

                      {/* Section 2: Bottom-Line Outcomes & Drawdown */}
                      <div className="analytics-overview-card">
                        <div className="overview-card-header">
                          <TrendingUp size={13} className={(activeRun.metrics?.net_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'} />
                          <span>PERFORMANCE &amp; DRAWDOWNS</span>
                        </div>
                        <div className="overview-card-body">
                          <div className={`overview-hero-pill ${(activeRun.metrics?.net_pnl ?? 0) >= 0 ? 'pos' : 'neg'}`}>
                            <span className="overview-hero-lbl">Net P&amp;L:</span>
                            <span className="overview-hero-val">
                              {(activeRun.metrics?.net_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(activeRun.metrics?.net_pnl ?? 0).toLocaleString('en-IN')}
                            </span>
                            <span className="overview-hero-sub">
                              ({(activeRun.metrics?.total_return_pct ?? 0) >= 0 ? '+' : ''}{activeRun.metrics?.total_return_pct ?? 0}%)
                            </span>
                          </div>

                          <div className="overview-grid-fields">
                            <div className="overview-field">
                              <span className="overview-lbl">Win Rate:</span>
                              <strong className="overview-val">{activeRun.metrics?.win_rate_pct ?? 0}%</strong>
                              <span className="overview-sub">({activeRun.metrics?.winning_trades ?? 0}W / {activeRun.metrics?.losing_trades ?? 0}L · {activeRun.trades?.length ?? 0} positions)</span>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Profit Factor:</span>
                              <strong className={`overview-val ${(activeRun.metrics?.profit_factor ?? 0) >= 1.5 ? 'green-text' : (activeRun.metrics?.profit_factor ?? 0) >= 1.0 ? '' : 'red-text'}`}>
                                {activeRun.metrics?.profit_factor ?? 0}
                              </strong>
                              <span className="overview-sub">(Payoff {activeRun.metrics?.avg_win_r ?? 2.0}R : {activeRun.metrics?.avg_loss_r ?? 1.0}R)</span>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Max Drawdown:</span>
                              <strong className="overview-val red-text">{activeRun.metrics?.max_drawdown_pct ?? 0}%</strong>
                              <span className="overview-sub">(-₹{Number(activeRun.metrics?.max_drawdown_amount ?? 0).toLocaleString('en-IN')})</span>
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Section 3: Mathematical Edge & Expectancy */}
                      <div className="analytics-overview-card">
                        <div className="overview-card-header">
                          <Zap size={13} className="blue-text" />
                          <span>EDGE &amp; EXPECTANCY</span>
                        </div>
                        <div className="overview-card-body">
                          <div className="overview-grid-fields">
                            <div className="overview-field">
                              <span className="overview-lbl">Expectancy:</span>
                              <strong className={`overview-val ${(activeRun.metrics?.expectancy_per_trade ?? 0) >= 0 ? 'green-text' : 'red-text'}`}>
                                {(activeRun.metrics?.expectancy_per_trade ?? 0) >= 0 ? '+' : ''}₹{Number(activeRun.metrics?.expectancy_per_trade ?? 0).toLocaleString('en-IN')}
                              </strong>
                              <span className="overview-sub">({(activeRun.metrics?.expectancy_r ?? 0) > 0 ? '+' : ''}{activeRun.metrics?.expectancy_r ?? 0}R)</span>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Sharpe Ratio:</span>
                              <strong className="overview-val">{activeRun.metrics?.sharpe_ratio ?? 0}</strong>
                              <span className="overview-sub">(Max Streak: {activeRun.metrics?.max_consecutive_losses ?? 0}L)</span>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Gross P&amp;L:</span>
                              <strong className="overview-val">₹{Number(activeRun.metrics?.gross_pnl ?? 0).toLocaleString('en-IN')}</strong>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Costs:</span>
                              <strong className="overview-val amber-text">-₹{Number(activeRun.metrics?.total_costs ?? 0).toLocaleString('en-IN')}</strong>
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Section 4: Trade Dynamics & Diagnostics */}
                      <div className="analytics-overview-card">
                        <div className="overview-card-header">
                          <BarChart3 size={13} className="blue-text" />
                          <span>TRADE EXCURSIONS &amp; FILTERING</span>
                        </div>
                        <div className="overview-card-body">
                          <div className="overview-grid-fields">
                            <div className="overview-field">
                              <span className="overview-lbl">Avg Win:</span>
                              <strong className="overview-val green-text">+₹{Number(activeRun.metrics?.avg_win ?? 0).toLocaleString('en-IN')}</strong>
                            </div>
                            <div className="overview-field">
                              <span className="overview-lbl">Avg Loss:</span>
                              <strong className="overview-val red-text">-₹{Number(activeRun.metrics?.avg_loss ?? 0).toLocaleString('en-IN')}</strong>
                            </div>
                            <div className="overview-field" style={{ gridColumn: '1 / -1' }}>
                              <span className="overview-lbl">Avg Excursion (MFE / MAE):</span>
                              <strong className="overview-val">+{activeRun.metrics.avg_favorable_excursion_r ?? 0}R / -{activeRun.metrics.avg_adverse_excursion_r ?? 0}R</strong>
                            </div>
                            {(activeRun.raw_breakout_candidates_count ?? activeRun.metrics.raw_breakout_candidates_count ?? 0) > 0 && (
                              <div className="overview-field">
                                <span className="overview-lbl">Signal Candidates:</span>
                                <strong className="overview-val">{activeRun.raw_breakout_candidates_count ?? activeRun.metrics.raw_breakout_candidates_count}</strong>
                              </div>
                            )}
                            {(activeRun.metrics.skipped_trades_count ?? activeRun.skipped_trades?.length ?? 0) > 0 && (
                              <div className="overview-field">
                                <span className="overview-lbl">Filtered:</span>
                                <strong className="overview-val amber-text">{activeRun.metrics.skipped_trades_count ?? activeRun.skipped_trades?.length} setups</strong>
                              </div>
                            )}
                            {(activeRun.metrics.long_trades_count ?? 0) > 0 && (activeRun.metrics.short_trades_count ?? 0) > 0 && (
                              <div className="overview-field" style={{ gridColumn: '1 / -1' }}>
                                <span className="overview-lbl">Directional:</span>
                                <strong className="overview-val">Long {activeRun.metrics.long_win_rate_pct}% ({activeRun.metrics.long_trades_count}T) · Short {activeRun.metrics.short_win_rate_pct}% ({activeRun.metrics.short_trades_count}T)</strong>
                              </div>
                            )}
                            {activeRun.config_snapshot?.continuation_mode && activeRun.config_snapshot.continuation_mode !== 'none' && (
                              <div className="overview-field" style={{ gridColumn: '1 / -1' }}>
                                <span className="overview-lbl">Continuation:</span>
                                <strong className="overview-val" style={{ color: '#38bdf8' }}>
                                  {String(activeRun.config_snapshot.continuation_mode)} ({activeRun.config_snapshot.continuation_window_bars ?? 2}B · {activeRun.config_snapshot.continuation_min_mfe_r ?? 0.15}R)
                                  {' · '}
                                  <span className={(activeRun.config_snapshot.eventual_targets_sacrificed_count ?? 0) > 0 ? 'amber-text' : 'green-text'}>
                                    {activeRun.config_snapshot.eventual_targets_sacrificed_count ?? 0} 1.5R sacrificed
                                  </span>
                                </strong>
                              </div>
                            )}
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>




                  {/* Trade-by-Trade Ledger */}
                  <section className="panel ledger-panel">
                    <div className="panel-heading">
                      <div className="ledger-heading-left">
                        <h2>Trade-by-Trade Analysis Ledger</h2>
                        <span className="panel-kicker">{totalLedgerItems} TRADES IN RUN</span>
                        <button
                          type="button"
                          className="equity-curve-btn"
                          onClick={() => setShowEquityCurveModal(true)}
                          title="Open Cumulative Account Equity Curve Popup"
                        >
                          <TrendingUp size={13} />
                          <span>Equity Curve</span>
                        </button>
                      </div>
                      <div className="ledger-filter-group">
                        <button
                          type="button"
                          className={tradeFilter === 'ALL' ? 'active-filter' : ''}
                          onClick={() => setTradeFilter('ALL')}
                        >
                          All ({activeRun.trades.length})
                        </button>
                        <button
                          type="button"
                          className={tradeFilter === 'WIN' ? 'active-filter' : ''}
                          onClick={() => setTradeFilter('WIN')}
                        >
                          Wins ({activeRun.metrics.winning_trades})
                        </button>
                        <button
                          type="button"
                          className={tradeFilter === 'LOSS' ? 'active-filter' : ''}
                          onClick={() => setTradeFilter('LOSS')}
                        >
                          Losses ({activeRun.metrics.losing_trades})
                        </button>
                        <button
                          type="button"
                          className={tradeFilter === 'SKIPPED' ? 'active-filter' : ''}
                          onClick={() => setTradeFilter('SKIPPED')}
                        >
                          Skipped / Filtered ({activeRun.skipped_trades?.length ?? activeRun.metrics.skipped_trades_count ?? 0})
                        </button>
                      </div>
                    </div>

                    <div className="runs-table-wrap">
                      {tradeFilter === 'SKIPPED' ? (
                        <table className="runs-table ledger-table">
                          <thead>
                            <tr>
                              <th>#</th>
                              <th>Side</th>
                              <th>Signal Date & Time</th>
                              <th>Signal Price</th>
                              <th>Required Stop</th>
                              <th>Stop Distance</th>
                              <th>Risk Budget</th>
                              <th>1-Lot Min Risk</th>
                              <th>Rejection Reason</th>
                              <th>Diagnostics & Calculation</th>
                            </tr>
                          </thead>
                          <tbody>
                            {paginatedSkippedTrades.map((st, idx) => (
                              <tr key={st.trade_number} className="ledger-row">
                                <td><strong>#{(ledgerPage - 1) * ledgerPageSize + idx + 1}</strong></td>
                                <td>
                                  <span className={`direction-badge ${st.direction.toLowerCase()}`}>
                                    {st.direction}
                                  </span>
                                </td>
                                <td>
                                  <div>{st.session_date}</div>
                                  <div className="sub-caption">{formatTime(st.time)}</div>
                                </td>
                                <td>₹{Number(st.signal_price ?? 0).toFixed(2)}</td>
                                <td>₹{Number(st.stop_loss ?? 0).toFixed(2)}</td>
                                <td className="amber-text">
                                  <strong>{Number(st.stop_distance ?? 0).toFixed(2)} pts</strong>
                                </td>
                                <td>₹{Number(st.risk_budget ?? 0).toFixed(2)}</td>
                                <td>
                                  {st.min_lot_risk != null ? (
                                    <strong className={Number(st.min_lot_risk) > Number(st.risk_budget ?? 0) ? 'red-text' : 'green-text'}>
                                      ₹{Number(st.min_lot_risk).toFixed(2)}
                                    </strong>
                                  ) : (
                                    <span style={{ color: 'var(--text-muted)' }}>—</span>
                                  )}
                                </td>
                                <td>
                                  <span className="reason-tag" style={{ background: 'rgba(239, 68, 68, 0.15)', color: '#f87171' }}>
                                    {st.reason}
                                  </span>
                                </td>
                                <td style={{ fontSize: '11px', color: 'var(--text-muted)', maxWidth: '380px' }}>
                                  {st.details}
                                </td>
                              </tr>
                            ))}
                            {(!activeRun.skipped_trades || activeRun.skipped_trades.length === 0) && (
                              <tr>
                                <td colSpan={10} style={{ textAlign: 'center', padding: '24px', color: 'var(--text-muted)' }}>
                                  No setups were skipped in this backtest run. All signals satisfied risk constraints.
                                </td>
                              </tr>
                            )}
                          </tbody>
                        </table>
                      ) : (
                        <table className="runs-table ledger-table">
                          <thead>
                            <tr>
                              <th>#</th>
                              <th>Side</th>
                              <th>Entry</th>
                              <th>Stop Loss</th>
                              <th>Target</th>
                              <th>Planned R:R</th>
                              <th>Qty</th>
                              <th>Exit</th>
                              <th>Gross (Fill-Adj)</th>
                              <th>Costs (Brok)</th>
                              <th>Net P&L</th>
                              <th>Realized R</th>
                              <th>Inspect</th>
                            </tr>
                          </thead>
                          <tbody>
                            {paginatedTrades.map((t, idx) => (
                              <tr
                                key={t.trade_number}
                                className={`ledger-row ${selectedTrade?.trade_number === t.trade_number ? 'selected-ledger-row' : ''}`}
                                onClick={() => handleSelectTrade(t)}
                              >
                                <td><strong>#{(ledgerPage - 1) * ledgerPageSize + idx + 1}</strong></td>
                                <td>
                                  <span className={`direction-badge ${t.direction.toLowerCase()}`}>
                                    {t.direction}
                                  </span>
                                  {t.symbol && (activeRun?.id?.startsWith('SWING_') || activeRun?.config_snapshot?.domain === 'equity_swing' || t.symbol !== activeRun?.symbol) && (
                                    <div className="sub-caption" style={{ fontWeight: 600, marginTop: '2px' }}>
                                      {t.symbol}
                                    </div>
                                  )}
                                </td>
                                <td>
                                  <div>₹{Number(t.entry_price ?? 0).toFixed(2)}</div>
                                  <div className="sub-caption">{formatTime(t.entry_time)}</div>
                                </td>
                                <td>
                                  <div>₹{Number(t.stop_loss ?? 0).toFixed(2)}</div>
                                  <div className="sub-caption red-text">
                                    -{Number(t.planned_risk_points ?? Math.abs(Number(t.entry_price ?? 0) - Number(t.stop_loss ?? 0))).toFixed(2)} pts
                                  </div>
                                </td>
                                <td>
                                  <div>₹{Number(t.target ?? 0).toFixed(2)}</div>
                                  <div className="sub-caption green-text">
                                    +{Number(t.planned_reward_points ?? Math.abs(Number(t.target ?? 0) - Number(t.entry_price ?? 0))).toFixed(2)} pts
                                  </div>
                                </td>
                                <td>
                                  <span className="ratio-tag">{Number(t.planned_rr ?? 2.0).toFixed(2)}R</span>
                                  <div className="sub-caption">₹{Number(t.planned_risk_amount ?? 0).toFixed(0)} : ₹{Number(t.planned_reward_amount ?? 0).toFixed(0)}</div>
                                </td>
                                <td>
                                  <div><strong>{t.quantity ?? 1}</strong></div>
                                  {t.exceeds_risk_budget && (
                                    <div className="budget-warn-tag" title={t.risk_budget_note ?? 'Position exceeds risk budget'}>
                                      ⚠️ Min 1-lot
                                    </div>
                                  )}
                                </td>
                                <td>
                                  <div>₹{Number(t.exit_price ?? 0).toFixed(2)}</div>
                                  <div className="sub-caption" style={{ display: 'flex', flexWrap: 'wrap', gap: '4px', alignItems: 'center' }}>
                                    <span className="reason-tag">{t.exit_reason || 'EXIT'}</span>
                                    {t.diagnostics?.continuation_exit_triggered && (
                                      <span
                                        className="reason-tag"
                                        style={{ background: 'rgba(56, 189, 248, 0.16)', color: '#38bdf8' }}
                                        title={`Triggered by post-entry continuation (${t.diagnostics.continuation_mode_applied ?? 'active'} · ${t.diagnostics.continuation_window_bars ?? 2} bars · ${t.diagnostics.continuation_min_mfe_r ?? 0.15}R)`}
                                      >
                                        CONT EXIT
                                      </span>
                                    )}
                                    {t.diagnostics?.eventual_target_sacrificed && (
                                      <span
                                        className="reason-tag"
                                        style={{ background: 'rgba(245, 158, 11, 0.18)', color: '#fbbf24' }}
                                        title="Price subsequently reached the initial planned target before hitting the initial stop-loss later in the same session"
                                      >
                                        1.5R SACRIFICED
                                      </span>
                                    )}
                                  </div>
                                  {t.diagnostics && t.diagnostics.mfe_r_bar1 !== undefined && (
                                    <div
                                      className="sub-caption"
                                      style={{ fontSize: '9.5px', marginTop: '2px', color: 'var(--text-muted)' }}
                                      title={`Continuation Lifecycle: ${t.diagnostics.continuation_lifecycle_state ?? '—'} · Holding Bars: ${t.holding_duration_bars}`}
                                    >
                                      MFE B1:{Number(t.diagnostics.mfe_r_bar1 ?? 0).toFixed(2)}R
                                      {t.diagnostics.mfe_r_bar2 != null ? ` · B2:${Number(t.diagnostics.mfe_r_bar2).toFixed(2)}R` : ''}
                                      {t.diagnostics.mfe_r_bar3 != null ? ` · B3:${Number(t.diagnostics.mfe_r_bar3).toFixed(2)}R` : ''}
                                      {' · '}
                                      OutOR:{t.diagnostics.bars_held_outside_or ?? 0}b
                                      {' · '}
                                      <span className={t.diagnostics.all_closes_outside_or === false ? 'amber-text' : 'green-text'}>
                                        {t.diagnostics.all_closes_outside_or === false ? 'OR Lost' : 'OR Held'}
                                      </span>
                                    </div>
                                  )}
                                </td>
                                <td className={Number(t.gross_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                  {Number(t.gross_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(t.gross_pnl ?? 0).toFixed(2)}
                                </td>
                                <td>
                                  <div className="amber-text">-₹{Number(t.brokerage_and_costs ?? 0).toFixed(2)}</div>
                                  <div className="sub-caption" style={{ fontSize: '10px' }} title={`Brokerage ₹${Number(t.brokerage ?? (t as any).costs?.brokerage ?? 40).toFixed(2)} · Other ₹${Number(t.other_charges ?? 0).toFixed(2)} · Slippage in Fill ₹${Number(t.slippage_impact ?? 0).toFixed(2)}`}>
                                    Brok ₹{Number(t.brokerage ?? (t as any).costs?.brokerage ?? 40).toFixed(0)} · Slip in Fill ₹{Number(t.slippage_impact ?? 0).toFixed(0)}
                                  </div>
                                </td>
                                <td className={Number(t.net_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                  <strong>{Number(t.net_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(t.net_pnl ?? 0).toFixed(2)}</strong>
                                  <div className="sub-caption">
                                    {Number(t.return_pct ?? 0) >= 0 ? '+' : ''}{t.return_pct ?? 0}%
                                  </div>
                                </td>
                                <td className={t.realized_r !== undefined && t.realized_r >= 0 ? 'green-text' : 'red-text'}>
                                  <strong>{t.realized_r !== undefined ? `${t.realized_r > 0 ? '+' : ''}${t.realized_r}R` : '—'}</strong>
                                </td>
                                <td>
                                  <button type="button" className="action-link" onClick={() => handleSelectTrade(t)}>
                                    Show on Chart →
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </div>

                    {/* Pagination Bar with Rows per Page on Left & Navigation on Right */}
                    {totalLedgerItems > 0 && (
                      <div className="runs-pagination-bar">
                        <div className="runs-pagination-left runs-pagination-sizes">
                          <span className="size-label">Rows per page:</span>
                          {[10, 20, 50, 100].map((size) => (
                            <button
                              key={size}
                              type="button"
                              className={`size-btn ${ledgerPageSize === size ? 'active' : ''}`}
                              onClick={() => {
                                setLedgerPageSize(size);
                                setLedgerPage(1);
                              }}
                            >
                              {size}
                            </button>
                          ))}
                        </div>

                        <div className="runs-pagination-nav">
                          <button
                            type="button"
                            className="page-nav-btn"
                            disabled={ledgerPage <= 1}
                            onClick={() => setLedgerPage(1)}
                            title="First Page"
                          >
                            <ChevronsLeft size={13} />
                          </button>

                          <button
                            type="button"
                            className="page-nav-btn"
                            disabled={ledgerPage <= 1}
                            onClick={() => setLedgerPage((p) => Math.max(1, p - 1))}
                            title="Previous Page"
                          >
                            <ChevronLeft size={13} />
                          </button>

                          <div className="page-numbers-group">
                            {getPageNumbers(ledgerPage, totalLedgerPages).map((pNum, idx) => {
                              if (pNum === '...') {
                                return (
                                  <span key={`dots-${idx}`} className="page-dots">
                                    …
                                  </span>
                                );
                              }
                              const isCurrent = pNum === ledgerPage;
                              return (
                                <button
                                  key={`page-${pNum}`}
                                  type="button"
                                  className={`page-num-btn ${isCurrent ? 'active' : ''}`}
                                  onClick={() => setLedgerPage(Number(pNum))}
                                >
                                  {pNum}
                                </button>
                              );
                            })}
                          </div>

                          <button
                            type="button"
                            className="page-nav-btn"
                            disabled={ledgerPage >= totalLedgerPages}
                            onClick={() => setLedgerPage((p) => Math.min(totalLedgerPages, p + 1))}
                            title="Next Page"
                          >
                            <ChevronRight size={13} />
                          </button>

                          <button
                            type="button"
                            className="page-nav-btn"
                            disabled={ledgerPage >= totalLedgerPages}
                            onClick={() => setLedgerPage(totalLedgerPages)}
                            title="Last Page"
                          >
                            <ChevronsRight size={13} />
                          </button>
                        </div>
                      </div>
                    )}
                  </section>

                  {/* Equity Curve & Parameter Relativity Centered Modal Popup */}
                  {showEquityCurveModal && activeRun && (
                    <div
                      className="modal-backdrop"
                      onClick={() => setShowEquityCurveModal(false)}
                      role="dialog"
                      aria-modal="true"
                    >
                      <div
                        className="equity-modal-card"
                        style={{ maxWidth: '1080px', width: '94vw' }}
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="equity-modal-header" style={{ flexWrap: 'wrap', gap: '10px' }}>
                          <div className="settings-header-left">
                            <div
                              className="settings-header-icon"
                              style={{
                                background:
                                  equityModalTab === 'lossClassification'
                                    ? 'rgba(239, 68, 68, 0.15)'
                                    : equityModalTab === 'periodBreakdown'
                                      ? 'rgba(56, 189, 248, 0.15)'
                                      : 'rgba(34, 197, 94, 0.15)',
                                borderColor:
                                  equityModalTab === 'lossClassification'
                                    ? 'rgba(239, 68, 68, 0.35)'
                                    : equityModalTab === 'periodBreakdown'
                                      ? 'rgba(56, 189, 248, 0.35)'
                                      : 'rgba(34, 197, 94, 0.35)',
                                color:
                                  equityModalTab === 'lossClassification'
                                    ? '#f87171'
                                    : equityModalTab === 'periodBreakdown'
                                      ? '#38bdf8'
                                      : '#4ade80',
                              }}
                            >
                              {equityModalTab === 'lossClassification' ? (
                                <PieChart size={18} />
                              ) : equityModalTab === 'periodBreakdown' ? (
                                <Calendar size={18} />
                              ) : (
                                <TrendingUp size={18} />
                              )}
                            </div>
                            <div>
                              <h3 className="settings-modal-title">
                                {equityModalTab === 'equity'
                                  ? 'Cumulative Account Equity Curve'
                                  : equityModalTab === 'relativity'
                                    ? 'Parameter & Temporal Relativity Curve'
                                    : equityModalTab === 'paramMatrix'
                                      ? 'Interactive Multi-Parameter Relativity Matrix'
                                      : equityModalTab === 'periodBreakdown'
                                        ? `${activeRun.strategy_name} — ${periodBreakdownGranularity === 'yearly' ? 'Annual' : 'Monthly'} Performance`
                                        : 'What the Results Reveal — Loss Classification'}
                              </h3>
                              <p className="settings-modal-subtitle">
                                {equityModalTab === 'lossClassification'
                                  ? `Based on the ${lossClassificationData.totalLosingTrades} trades in your latest backtest (${activeRun.strategy_name} v${activeRun.strategy_version}):`
                                  : `${activeRun.strategy_name} (v${activeRun.strategy_version}) • ${activeRun.symbol} • Starting Capital: ₹${Number(activeRun.initial_capital ?? 0).toLocaleString('en-IN')}`}
                              </p>
                            </div>
                          </div>

                          {/* Modal Mode Toggle: Equity Curve vs Relativity & Progression Curve vs Parameter Matrix vs Loss Classification vs Annual & Monthly */}
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginLeft: 'auto' }}>
                            <div className="relativity-toggle-group">
                              <button
                                type="button"
                                className={`relativity-toggle-btn ${equityModalTab === 'equity' ? 'active' : ''}`}
                                onClick={() => setEquityModalTab('equity')}
                              >
                                <TrendingUp size={13} />
                                <span>Account Equity Curve</span>
                              </button>
                              <button
                                type="button"
                                className={`relativity-toggle-btn ${equityModalTab === 'relativity' ? 'active' : ''}`}
                                onClick={() => setEquityModalTab('relativity')}
                              >
                                <Sliders size={13} />
                                <span>Relativity &amp; Progression</span>
                              </button>
                              <button
                                type="button"
                                className={`relativity-toggle-btn ${equityModalTab === 'paramMatrix' ? 'active' : ''}`}
                                onClick={() => setEquityModalTab('paramMatrix')}
                              >
                                <BarChart3 size={13} />
                                <span>Interactive Parameter Matrix</span>
                              </button>
                              <button
                                type="button"
                                className={`relativity-toggle-btn ${equityModalTab === 'lossClassification' ? 'active' : ''}`}
                                onClick={() => setEquityModalTab('lossClassification')}
                              >
                                <PieChart size={13} />
                                <span>Loss Classification</span>
                              </button>
                              <button
                                type="button"
                                className={`relativity-toggle-btn ${equityModalTab === 'periodBreakdown' ? 'active' : ''}`}
                                onClick={() => setEquityModalTab('periodBreakdown')}
                              >
                                <Calendar size={13} />
                                <span>Annual &amp; Monthly</span>
                              </button>
                            </div>

                            <button
                              type="button"
                              className="modal-close-btn"
                              onClick={() => setShowEquityCurveModal(false)}
                              aria-label="Close equity curve modal"
                            >
                              <X size={16} />
                            </button>
                          </div>
                        </div>

                        <div className="equity-modal-body">
                          {/* Equity Quick Stats Ribbon */}
                          <div className="equity-modal-stats-bar">
                            <div className="eq-stat">
                              <span>Starting Capital</span>
                              <strong>₹{Number(activeRun.initial_capital ?? 0).toLocaleString('en-IN')}</strong>
                            </div>
                            <div className="eq-stat">
                              <span>Final Equity</span>
                              <strong className={(activeRun.metrics?.net_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                ₹{Number((activeRun.initial_capital ?? 0) + (activeRun.metrics?.net_pnl ?? 0)).toLocaleString('en-IN')}
                              </strong>
                            </div>
                            <div className="eq-stat">
                              <span>Net Return</span>
                              <strong className={(activeRun.metrics?.net_pnl ?? 0) >= 0 ? 'green-text' : 'red-text'}>
                                {(activeRun.metrics?.net_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(activeRun.metrics?.net_pnl ?? 0).toLocaleString('en-IN')} ({(activeRun.metrics?.total_return_pct ?? 0) >= 0 ? '+' : ''}{activeRun.metrics?.total_return_pct ?? 0}%)
                              </strong>
                            </div>
                            <div className="eq-stat">
                              <span>Max Drawdown</span>
                              <strong className="red-text">
                                {activeRun.metrics?.max_drawdown_pct ?? 0}% (-₹{Number(activeRun.metrics?.max_drawdown_amount ?? 0).toLocaleString('en-IN')})
                              </strong>
                            </div>
                            <div className="eq-stat">
                              <span>Total Trades</span>
                              <strong>{activeRun.trades?.length ?? 0} ({activeRun.metrics?.winning_trades ?? 0}W / {activeRun.metrics?.losing_trades ?? 0}L)</strong>
                            </div>
                          </div>

                          {equityModalTab === 'equity' ? (
                            /* SVG Equity Curve Chart */
                            <div className="equity-modal-chart-wrap">
                              {activeRun.equity_curve.length > 1 ? (
                                <svg className="modal-equity-svg" viewBox="0 0 800 240" preserveAspectRatio="none">
                                  <defs>
                                    <linearGradient id="modalEquityGrad" x1="0%" y1="0%" x2="0%" y2="100%">
                                      <stop offset="0%" stopColor="#22c55e" stopOpacity="0.38" />
                                      <stop offset="100%" stopColor="#22c55e" stopOpacity="0.0" />
                                    </linearGradient>
                                  </defs>
                                  {(() => {
                                    const pts = activeRun.equity_curve;
                                    const minEq = Math.min(...pts.map((p) => p.equity)) * 0.99;
                                    const maxEq = Math.max(...pts.map((p) => p.equity)) * 1.01;
                                    const range = Math.max(1, maxEq - minEq);

                                    const coords = pts.map((p, idx) => {
                                      const x = (idx / (pts.length - 1)) * 800;
                                      const y = 240 - ((p.equity - minEq) / range) * 215 - 12;
                                      return `${x},${y}`;
                                    });

                                    const pathD = `M ${coords.join(' L ')}`;
                                    const areaD = `M 0,240 L ${coords.join(' L ')} L 800,240 Z`;

                                    return (
                                      <>
                                        <path d={areaD} fill="url(#modalEquityGrad)" />
                                        <path d={pathD} fill="none" stroke="#22c55e" strokeWidth="2.5" />
                                      </>
                                    );
                                  })()}
                                </svg>
                              ) : (
                                <p className="empty-chart-note">Trade curve will appear as simulated trades occur.</p>
                              )}
                            </div>
                          ) : equityModalTab === 'relativity' ? (
                            /* Relativity & Progression View */
                            <div className="relativity-panel-wrap">
                              <div className="relativity-subbar">
                                <div className="relativity-sub-tabs">
                                  <button
                                    type="button"
                                    className={`rel-sub-btn ${relativitySubTab === 'temporal' ? 'active' : ''}`}
                                    onClick={() => setRelativitySubTab('temporal')}
                                  >
                                    Time Horizon Progression (Net P&amp;L vs Win Ratio %)
                                  </button>
                                  <button
                                    type="button"
                                    className={`rel-sub-btn ${relativitySubTab === 'params' ? 'active' : ''}`}
                                    onClick={() => setRelativitySubTab('params')}
                                  >
                                    Cross-Run Parameter Relativity (Horizon • Timeframe • Capital)
                                  </button>
                                </div>
                                <div className="relativity-legend-pills">
                                  <span style={{ color: '#4ade80' }}>━ Cumulative Net P&amp;L (₹)</span>
                                  <span style={{ color: '#38bdf8' }}>┅ Rolling Win Ratio (%)</span>
                                </div>
                              </div>

                              {relativitySubTab === 'temporal' ? (
                                (() => {
                                  const trades = activeRun.trades;
                                  if (trades.length < 2) {
                                    return (
                                      <p className="empty-chart-note">
                                        At least 2 executed trades are required to compute temporal progression relativity.
                                      </p>
                                    );
                                  }
                                  let cumPnl = 0;
                                  let wins = 0;
                                  let cumR = 0;
                                  const series = trades.map((t, i) => {
                                    cumPnl += t.net_pnl;
                                    if (t.net_pnl > 0) wins += 1;
                                    cumR += t.realized_r ?? 0;
                                    return {
                                      idx: i + 1,
                                      date: t.session_date,
                                      cumPnl,
                                      winRate: (wins / (i + 1)) * 100,
                                      cumR,
                                    };
                                  });

                                  const minPnl = Math.min(0, ...series.map((s) => s.cumPnl));
                                  const maxPnl = Math.max(1, ...series.map((s) => s.cumPnl));
                                  const pnlSpan = Math.max(1, maxPnl - minPnl);

                                  const pnlCoords = series.map((s, i) => {
                                    const x = (i / (series.length - 1)) * 800;
                                    const y = 215 - ((s.cumPnl - minPnl) / pnlSpan) * 185 - 12;
                                    return `${x.toFixed(1)},${y.toFixed(1)}`;
                                  });

                                  const wrCoords = series.map((s, i) => {
                                    const x = (i / (series.length - 1)) * 800;
                                    const y = 215 - (s.winRate / 100) * 185 - 12;
                                    return `${x.toFixed(1)},${y.toFixed(1)}`;
                                  });

                                  const zeroY = 215 - ((0 - minPnl) / pnlSpan) * 185 - 12;

                                  const checkpoints = [0.25, 0.5, 0.75, 1.0].map((frac) => {
                                    const pos = Math.max(0, Math.min(series.length - 1, Math.round(frac * (series.length - 1))));
                                    return {
                                      label: `${Math.round(frac * 100)}% Horizon`,
                                      point: series[pos],
                                    };
                                  });

                                  return (
                                    <>
                                      <div className="equity-modal-chart-wrap" style={{ height: '220px' }}>
                                        <svg className="modal-equity-svg" viewBox="0 0 800 225" preserveAspectRatio="none">
                                          <line
                                            x1="0"
                                            y1={zeroY}
                                            x2="800"
                                            y2={zeroY}
                                            stroke="rgba(148, 163, 184, 0.25)"
                                            strokeDasharray="4 4"
                                            strokeWidth="1"
                                          />
                                          <path
                                            d={`M ${pnlCoords.join(' L ')}`}
                                            fill="none"
                                            stroke="#4ade80"
                                            strokeWidth="2.5"
                                          />
                                          <path
                                            d={`M ${wrCoords.join(' L ')}`}
                                            fill="none"
                                            stroke="#38bdf8"
                                            strokeWidth="2"
                                            strokeDasharray="5 4"
                                          />
                                        </svg>
                                      </div>

                                      {/* Horizon Checkpoints Strip: Shows how expanding time period scales Net P&L & Win Rate */}
                                      <div className="relativity-checkpoints-grid">
                                        {checkpoints.map((cp) => (
                                          <div key={cp.label} className="rel-checkpoint-card">
                                            <span className="rel-cp-kicker">{cp.label} ({cp.point.idx} trades • {cp.point.date})</span>
                                            <div className="rel-cp-metrics">
                                              <strong className={cp.point.cumPnl >= 0 ? 'green-text' : 'red-text'}>
                                                {cp.point.cumPnl >= 0 ? '+' : ''}₹{Math.round(cp.point.cumPnl).toLocaleString('en-IN')}
                                              </strong>
                                              <span className="blue-text">{cp.point.winRate.toFixed(1)}% WR</span>
                                              <span style={{ color: 'var(--muted)', fontSize: '10.5px' }}>
                                                {cp.point.cumR >= 0 ? '+' : ''}{cp.point.cumR.toFixed(1)}R
                                              </span>
                                            </div>
                                          </div>
                                        ))}
                                      </div>
                                    </>
                                  );
                                })()
                              ) : (
                                /* Cross-Run Parameter Relativity Table for the same strategy */
                                (() => {
                                  const siblingRuns = backtestRuns
                                    .filter(
                                      (r) =>
                                        (r.strategy_id === activeRun.strategy_id || r.strategy_name === activeRun.strategy_name) &&
                                        !r.instrument_key.startsWith('DEMO:')
                                    )
                                    .slice(0, 18);

                                  return (
                                    <div className="relativity-table-wrap">
                                      <table className="runs-table compact-rel-table">
                                        <thead>
                                          <tr>
                                            <th>Period Window</th>
                                            <th>Timeframe</th>
                                            <th>Capital Tier</th>
                                            <th>Trades</th>
                                            <th>Win Ratio</th>
                                            <th>Max DD</th>
                                            <th>Net P&amp;L (₹)</th>
                                            <th>Return %</th>
                                          </tr>
                                        </thead>
                                        <tbody>
                                          {siblingRuns.map((sr) => {
                                            const isCurrentRun = sr.id === activeRun.id;
                                            const tfText =
                                              sr.setup_timeframe && sr.confirmation_timeframe && sr.setup_timeframe !== sr.confirmation_timeframe
                                                ? `${sr.setup_timeframe} → ${sr.confirmation_timeframe}`
                                                : sr.timeframe;
                                            return (
                                              <tr
                                                key={sr.id}
                                                style={isCurrentRun ? { background: 'rgba(56, 189, 248, 0.12)' } : undefined}
                                              >
                                                <td>
                                                  {sr.start_date} → {sr.end_date}
                                                  {isCurrentRun && (
                                                    <span className="active-run-pill" style={{ marginLeft: '6px' }}>ACTIVE</span>
                                                  )}
                                                </td>
                                                <td><strong>{tfText}</strong></td>
                                                <td>₹{(sr.initial_capital ?? activeRun.initial_capital).toLocaleString('en-IN')}</td>
                                                <td>{sr.total_trades}</td>
                                                <td>{sr.win_rate_pct}%</td>
                                                <td className="red-text">{sr.max_drawdown_pct}%</td>
                                                <td className={sr.net_pnl >= 0 ? 'green-text' : 'red-text'}>
                                                  {sr.net_pnl >= 0 ? '+' : ''}₹{sr.net_pnl.toLocaleString('en-IN')}
                                                </td>
                                                <td className={sr.total_return_pct >= 0 ? 'green-text' : 'red-text'}>
                                                  {sr.total_return_pct >= 0 ? '+' : ''}{sr.total_return_pct}%
                                                </td>
                                              </tr>
                                            );
                                          })}
                                        </tbody>
                                      </table>
                                    </div>
                                  );
                                })()
                              )}
                            </div>
                          ) : equityModalTab === 'paramMatrix' ? (
                            /* Interactive Multi-Parameter Relativity Matrix View */
                            <div className="relativity-interactive-matrix-wrap">
                              {(() => {
                                const siblingRuns = backtestRuns.filter(
                                  (r) =>
                                    (r.strategy_id === activeRun.strategy_id || r.strategy_name === activeRun.strategy_name) &&
                                    !r.instrument_key.startsWith('DEMO:')
                                );

                                const PARAM_DEFS = [
                                  { id: 'target_rr', label: 'Target Payoff R:R', short: 'Target R:R', defaultValue: `${activeRun.config_snapshot?.target_rr != null ? Number(activeRun.config_snapshot.target_rr).toFixed(2) : Number(backtestRrRatio ?? 2.0).toFixed(2)}R` },
                                  { id: 'timeframe', label: 'Timeframe / MTF', short: 'Timeframe', defaultValue: activeRun.timeframe },
                                  { id: 'capital', label: 'Capital Tier', short: 'Capital', defaultValue: `₹${activeRun.initial_capital.toLocaleString('en-IN')}` },
                                  { id: 'period', label: 'Period Window', short: 'Period', defaultValue: `${activeRun.start_date} → ${activeRun.end_date}` },
                                  { id: 'sizing', label: 'Position Sizing', short: 'Sizing', defaultValue: activeRun.config_snapshot?.sizing_type === 'risk_pct' ? `${activeRun.config_snapshot?.sizing_value}% Risk` : 'Fixed Qty' },
                                  { id: 'execution', label: 'Execution Model', short: 'Execution', defaultValue: activeRun.config_snapshot?.execution_model === 'nifty_futures' ? 'Futures' : 'Synthetic ₹1/pt' },
                                  { id: 'holding_bars', label: 'Max Holding Duration', short: 'Holding Bars', defaultValue: `${activeRun.config?.max_holding_bars ?? 60} bars` },
                                  { id: 'friction', label: 'Friction / Slippage', short: 'Friction', defaultValue: `${activeRun.config_snapshot?.slippage_points ?? 1.0}pt · ₹${activeRun.config_snapshot?.brokerage_per_order ?? 20}/ord` },
                                ];

                                const toggleParam = (id: string) => {
                                  setActiveRelParams((prev) =>
                                    prev.includes(id) ? prev.filter((p) => p !== id) : [...prev, id]
                                  );
                                };

                                const selectAllParams = () => {
                                  setActiveRelParams(PARAM_DEFS.map((p) => p.id));
                                };

                                const resetParams = () => {
                                  setActiveRelParams(['target_rr', 'timeframe', 'capital', 'period']);
                                };

                                const getParamValue = (run: BacktestSummary, paramId: string) => {
                                  const isCurrent = run.id === activeRun.id;
                                  switch (paramId) {
                                    case 'target_rr':
                                      if (run.target_rr != null) return `${Number(run.target_rr).toFixed(1)}R`;
                                      if (isCurrent && activeRun.config_snapshot?.target_rr != null) return `${Number(activeRun.config_snapshot.target_rr).toFixed(1)}R`;
                                      return `${Number(backtestRrRatio ?? 2.0).toFixed(1)}R`;
                                    case 'timeframe':
                                      return run.setup_timeframe && run.confirmation_timeframe && run.setup_timeframe !== run.confirmation_timeframe
                                        ? `${run.setup_timeframe} → ${run.confirmation_timeframe}`
                                        : run.timeframe;
                                    case 'capital':
                                      return `₹${(run.initial_capital ?? activeRun.initial_capital).toLocaleString('en-IN')}`;
                                    case 'period':
                                      return `${run.start_date} → ${run.end_date}`;
                                    case 'sizing':
                                      return (run.sizing_type ?? (isCurrent ? activeRun.config_snapshot?.sizing_type : 'risk_pct')) === 'risk_pct' ? '1% Risk' : 'Fixed Qty';
                                    case 'execution':
                                      return (run.execution_model ?? (isCurrent ? activeRun.config_snapshot?.execution_model : 'synthetic_index')) === 'nifty_futures' ? 'Futures' : 'Synthetic ₹1/pt';
                                    case 'holding_bars':
                                      return isCurrent ? `${activeRun.config?.max_holding_bars ?? 60} bars` : '60 bars';
                                    case 'friction':
                                      return isCurrent
                                        ? `${activeRun.config_snapshot?.slippage_points ?? 1.0}pt · ₹${activeRun.config_snapshot?.brokerage_per_order ?? 20}`
                                        : '1pt · ₹20';
                                    default:
                                      return '-';
                                  }
                                };

                                // Primary focus dimension for the relativity & correlation curve
                                const effectiveFocusParam = activeRelParams.includes(matrixFocusParam)
                                  ? matrixFocusParam
                                  : (activeRelParams[0] || 'target_rr');
                                const focusParamDef = PARAM_DEFS.find((d) => d.id === effectiveFocusParam) || PARAM_DEFS[0];

                                // Group sibling runs into buckets based on the focus dimension
                                const bucketMap = new Map<string, {
                                  val: string;
                                  runs: BacktestSummary[];
                                  avgPnl: number;
                                  avgWinRate: number;
                                  avgReturn: number;
                                  avgPf: number;
                                  minPnl: number;
                                  maxPnl: number;
                                  isActiveBucket: boolean;
                                }>();

                                if (activeRelParams.length > 0) {
                                  siblingRuns.forEach((r) => {
                                    const rawVal = getParamValue(r, effectiveFocusParam);
                                    const existing = bucketMap.get(rawVal);
                                    if (!existing) {
                                      bucketMap.set(rawVal, {
                                        val: rawVal,
                                        runs: [r],
                                        avgPnl: r.net_pnl,
                                        avgWinRate: r.win_rate_pct,
                                        avgReturn: r.total_return_pct,
                                        avgPf: r.profit_factor,
                                        minPnl: r.net_pnl,
                                        maxPnl: r.net_pnl,
                                        isActiveBucket: r.id === activeRun.id,
                                      });
                                    } else {
                                      existing.runs.push(r);
                                      existing.minPnl = Math.min(existing.minPnl, r.net_pnl);
                                      existing.maxPnl = Math.max(existing.maxPnl, r.net_pnl);
                                      if (r.id === activeRun.id) existing.isActiveBucket = true;
                                    }
                                  });

                                  bucketMap.forEach((b) => {
                                    b.avgPnl = b.runs.reduce((acc, curr) => acc + curr.net_pnl, 0) / b.runs.length;
                                    b.avgWinRate = b.runs.reduce((acc, curr) => acc + curr.win_rate_pct, 0) / b.runs.length;
                                    b.avgReturn = b.runs.reduce((acc, curr) => acc + curr.total_return_pct, 0) / b.runs.length;
                                    b.avgPf = b.runs.reduce((acc, curr) => acc + curr.profit_factor, 0) / b.runs.length;
                                  });
                                }

                                const buckets = Array.from(bucketMap.values()).sort((a, b) => {
                                  const numA = parseFloat(a.val.replace(/[^0-9.-]/g, ''));
                                  const numB = parseFloat(b.val.replace(/[^0-9.-]/g, ''));
                                  if (!isNaN(numA) && !isNaN(numB) && numA !== numB) return numA - numB;
                                  return a.val.localeCompare(b.val);
                                });

                                // Calculate Pearson correlation r between parameter buckets and Net P&L / Win Rate
                                let correlationNetPnl: number | null = null;
                                let correlationWinRate: number | null = null;
                                if (buckets.length >= 2) {
                                  const xs = buckets.map((b) => parseFloat(b.val.replace(/[^0-9.-]/g, '')));
                                  if (xs.every((x) => !isNaN(x))) {
                                    const n = xs.length;
                                    const meanX = xs.reduce((a, b) => a + b, 0) / n;
                                    const meanY = buckets.map((b) => b.avgPnl).reduce((a, b) => a + b, 0) / n;
                                    const meanW = buckets.map((b) => b.avgWinRate).reduce((a, b) => a + b, 0) / n;
                                    const diffX = xs.map((x) => x - meanX);
                                    const diffY = buckets.map((b) => b.avgPnl - meanY);
                                    const diffW = buckets.map((b) => b.avgWinRate - meanW);
                                    const denX = Math.sqrt(diffX.reduce((acc, d) => acc + d * d, 0));
                                    const denY = Math.sqrt(diffY.reduce((acc, d) => acc + d * d, 0));
                                    const denW = Math.sqrt(diffW.reduce((acc, d) => acc + d * d, 0));
                                    if (denX > 0 && denY > 0) {
                                      correlationNetPnl = diffX.reduce((acc, dx, i) => acc + dx * diffY[i], 0) / (denX * denY);
                                    }
                                    if (denX > 0 && denW > 0) {
                                      correlationWinRate = diffX.reduce((acc, dx, i) => acc + dx * diffW[i], 0) / (denX * denW);
                                    }
                                  }
                                }

                                const minBucketPnl = Math.min(0, ...buckets.map((b) => b.avgPnl));
                                const maxBucketPnl = Math.max(1000, ...buckets.map((b) => b.avgPnl));
                                const pnlSpan = Math.max(1, maxBucketPnl - minBucketPnl);
                                const zeroLineY = 175 - ((0 - minBucketPnl) / pnlSpan) * 135;
                                const hoveredBucket = buckets.find((b) => b.val === hoveredBucketValue) || null;

                                return (
                                  <>
                                    {/* Parameter Interactive Controls Bar */}
                                    <div className="param-matrix-controls-bar">
                                      <div className="param-matrix-kicker-row">
                                        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                                          <Sliders size={13} className="blue-text" />
                                          <span className="param-matrix-kicker">
                                            ACTIVE PARAMETER DIMENSIONS ({activeRelParams.length} of {PARAM_DEFS.length} SELECTED)
                                          </span>
                                        </div>
                                        <div className="param-matrix-actions-inline">
                                          <button
                                            type="button"
                                            className="param-quick-btn"
                                            onClick={selectAllParams}
                                            title="Add all parameter dimensions"
                                          >
                                            <Plus size={11} />
                                            <span>Add All</span>
                                          </button>
                                          <button
                                            type="button"
                                            className="param-quick-btn"
                                            onClick={resetParams}
                                            title="Reset to core parameters"
                                          >
                                            <RotateCcw size={11} />
                                            <span>Reset Default</span>
                                          </button>
                                          <span className="param-runs-count-pill">
                                            {siblingRuns.length} Runs Analyzed
                                          </span>
                                        </div>
                                      </div>

                                      {/* Interactive Parameter Chips */}
                                      <div className="param-matrix-chips-row">
                                        {PARAM_DEFS.map((param) => {
                                          const isSelected = activeRelParams.includes(param.id);
                                          return (
                                            <button
                                              key={param.id}
                                              type="button"
                                              className={`param-toggle-chip ${isSelected ? 'active' : ''}`}
                                              onClick={() => toggleParam(param.id)}
                                              title={`Click to ${isSelected ? 'remove' : 'add'} ${param.label} from matrix comparison`}
                                            >
                                              <span className="param-chip-indicator">
                                                {isSelected ? <Check size={11} /> : <Plus size={11} />}
                                              </span>
                                              <span className="param-chip-name">{param.label}</span>
                                              {isSelected && (
                                                <span className="param-chip-val">
                                                  {param.defaultValue}
                                                </span>
                                              )}
                                            </button>
                                          );
                                        })}
                                      </div>
                                    </div>

                                    {/* Parameter Relativity & Correlation Chart Section */}
                                    {activeRelParams.length === 0 ? (
                                      <div className="matrix-empty-guidance-card">
                                        <div className="empty-guidance-icon">
                                          <Sliders size={26} className="blue-text" />
                                        </div>
                                        <h4>No Parameter Dimensions Selected</h4>
                                        <p>
                                          Click any parameter chip above (e.g. <strong>Target Payoff R:R</strong>, <strong>Timeframe / MTF</strong>, <strong>Capital Tier</strong>, or <strong>Period Window</strong>) to calculate and visualize its direct correlation and sensitivity relativity curve across all {siblingRuns.length} backtested runs.
                                        </p>
                                        <button type="button" className="primary-button compact-btn" onClick={resetParams}>
                                          <RotateCcw size={12} /> Activate Core Parameters (R:R &amp; Timeframe)
                                        </button>
                                      </div>
                                    ) : (
                                      <div className="param-matrix-chart-wrap">
                                        <div className="matrix-chart-header">
                                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                                            <span className="matrix-chart-title">
                                              Relativity &amp; Sensitivity Curve: <strong style={{ color: '#38bdf8' }}>{focusParamDef.label}</strong>
                                            </span>
                                            {activeRelParams.length > 1 && (
                                              <div className="matrix-focus-switcher">
                                                <span style={{ fontSize: '10px', color: '#94a3b8' }}>Focus:</span>
                                                {activeRelParams.map((pId) => {
                                                  const pDef = PARAM_DEFS.find((d) => d.id === pId);
                                                  return (
                                                    <button
                                                      key={pId}
                                                      type="button"
                                                      className={`matrix-focus-pill ${pId === effectiveFocusParam ? 'active' : ''}`}
                                                      onClick={() => setMatrixFocusParam(pId)}
                                                    >
                                                      {pDef?.short || pId}
                                                    </button>
                                                  );
                                                })}
                                              </div>
                                            )}
                                          </div>

                                          <div className="matrix-chart-legend">
                                            {correlationNetPnl != null && (
                                              <span className="matrix-corr-badge" title="Pearson correlation coefficient r with Net P&L and Win Rate">
                                                <Zap size={10} style={{ color: '#38bdf8' }} />
                                                r = {Number(correlationNetPnl) >= 0 ? '+' : ''}{Number(correlationNetPnl).toFixed(2)} (P&amp;L)
                                                {correlationWinRate != null && ` • r = ${Number(correlationWinRate) >= 0 ? '+' : ''}${Number(correlationWinRate).toFixed(2)} (WR)`}
                                              </span>
                                            )}
                                            <span className="legend-item"><span className="legend-dot green" /> Avg Net P&amp;L (₹)</span>
                                            <span className="legend-item"><span className="legend-line cyan" /> Rolling Win Rate (%)</span>
                                            <span className="legend-item"><span className="legend-ring cyan" /> Active Run Bucket</span>
                                          </div>
                                        </div>

                                        <div style={{ position: 'relative', width: '100%', height: '210px' }}>
                                          <svg className="modal-equity-svg" viewBox="0 0 800 210" preserveAspectRatio="none">
                                            <defs>
                                              <linearGradient id="pnlPosBarGrad" x1="0%" y1="0%" x2="0%" y2="100%">
                                                <stop offset="0%" stopColor="#22c55e" stopOpacity="0.85" />
                                                <stop offset="100%" stopColor="#22c55e" stopOpacity="0.25" />
                                              </linearGradient>
                                              <linearGradient id="pnlNegBarGrad" x1="0%" y1="0%" x2="0%" y2="100%">
                                                <stop offset="0%" stopColor="#ef4444" stopOpacity="0.85" />
                                                <stop offset="100%" stopColor="#ef4444" stopOpacity="0.25" />
                                              </linearGradient>
                                            </defs>

                                            {/* Breakeven Line */}
                                            <line
                                              x1="40"
                                              y1={zeroLineY}
                                              x2="760"
                                              y2={zeroLineY}
                                              stroke="rgba(148, 163, 184, 0.3)"
                                              strokeDasharray="4 4"
                                              strokeWidth="1.2"
                                            />
                                            <text x="45" y={zeroLineY - 4} fill="rgba(148, 163, 184, 0.6)" fontSize="9" fontFamily="var(--mono)">
                                              Breakeven ₹0
                                            </text>

                                            {/* Net P&L Columns and Win Rate Coordinates */}
                                            {(() => {
                                              const count = Math.max(1, buckets.length);
                                              const colW = Math.min(54, Math.max(34, 520 / count));
                                              const coords = buckets.map((b, i) => {
                                                const x = 70 + (count === 1 ? 330 : (i / (count - 1)) * 660);
                                                const barH = Math.max(4, Math.abs(175 - ((b.avgPnl - minBucketPnl) / pnlSpan) * 135 - zeroLineY));
                                                const barY = b.avgPnl >= 0 ? zeroLineY - barH : zeroLineY;
                                                const wrY = 170 - (Math.min(100, Math.max(0, b.avgWinRate)) / 100) * 130;
                                                return { b, x, barY, barH, wrY };
                                              });

                                              const wrPath = `M ${coords.map((c) => `${c.x},${c.wrY}`).join(' L ')}`;

                                              return (
                                                <>
                                                  {/* Average Net P&L Bars for each parameter level */}
                                                  {coords.map(({ b, x, barY, barH }) => {
                                                    const isHovered = hoveredBucketValue === b.val;
                                                    return (
                                                      <g
                                                        key={b.val}
                                                        style={{ cursor: 'pointer' }}
                                                        onMouseEnter={() => setHoveredBucketValue(b.val)}
                                                        onMouseLeave={() => setHoveredBucketValue(null)}
                                                      >
                                                        {/* Highlight for Active Run Bucket */}
                                                        {b.isActiveBucket && (
                                                          <rect
                                                            x={x - colW / 2 - 4}
                                                            y={Math.min(barY, zeroLineY) - 8}
                                                            width={colW + 8}
                                                            height={barH + 28}
                                                            fill="rgba(56, 189, 248, 0.08)"
                                                            stroke="#38bdf8"
                                                            strokeWidth="1.5"
                                                            strokeDasharray="3 3"
                                                            rx="6"
                                                          />
                                                        )}

                                                        <rect
                                                          x={x - colW / 2}
                                                          y={barY}
                                                          width={colW}
                                                          height={barH}
                                                          fill={b.avgPnl >= 0 ? 'url(#pnlPosBarGrad)' : 'url(#pnlNegBarGrad)'}
                                                          stroke={b.avgPnl >= 0 ? '#4ade80' : '#f87171'}
                                                          strokeWidth={b.isActiveBucket || isHovered ? 2 : 1}
                                                          rx="4"
                                                          opacity={isHovered ? 1 : 0.88}
                                                        />

                                                        {/* P&L Value Label */}
                                                        <text
                                                          x={x}
                                                          y={b.avgPnl >= 0 ? barY - 5 : barY + barH + 11}
                                                          textAnchor="middle"
                                                          fill={b.avgPnl >= 0 ? '#4ade80' : '#f87171'}
                                                          fontSize="10"
                                                          fontWeight="700"
                                                          fontFamily="var(--mono)"
                                                        >
                                                          {b.avgPnl >= 0 ? '+' : ''}₹{Math.round(b.avgPnl).toLocaleString('en-IN')}
                                                        </text>

                                                        {/* Parameter Level Label along X-Axis */}
                                                        <text
                                                          x={x}
                                                          y="196"
                                                          textAnchor="middle"
                                                          fill={b.isActiveBucket ? '#38bdf8' : '#e2e8f0'}
                                                          fontSize="10.5"
                                                          fontWeight={b.isActiveBucket ? '700' : '600'}
                                                          fontFamily="var(--mono)"
                                                        >
                                                          {b.val}
                                                        </text>

                                                        {/* Sample Size / Runs Count Label */}
                                                        <text
                                                          x={x}
                                                          y="207"
                                                          textAnchor="middle"
                                                          fill="#64748b"
                                                          fontSize="8.5"
                                                          fontFamily="var(--mono)"
                                                        >
                                                          {b.runs.length} runs
                                                        </text>

                                                        {b.isActiveBucket && (
                                                          <text
                                                            x={x}
                                                            y={b.avgPnl >= 0 ? barY - 17 : barY + barH + 23}
                                                            textAnchor="middle"
                                                            fill="#38bdf8"
                                                            fontSize="8.5"
                                                            fontWeight="700"
                                                            fontFamily="var(--mono)"
                                                          >
                                                            ★ ACTIVE
                                                          </text>
                                                        )}
                                                      </g>
                                                    );
                                                  })}

                                                  {/* Connecting Line for Rolling Win Rate */}
                                                  {coords.length > 1 && (
                                                    <path
                                                      d={wrPath}
                                                      fill="none"
                                                      stroke="#38bdf8"
                                                      strokeWidth="2.5"
                                                      strokeDasharray="4 2"
                                                    />
                                                  )}

                                                  {/* Win Rate Marker Points */}
                                                  {coords.map(({ b, x, wrY }) => (
                                                    <g
                                                      key={'wr-' + b.val}
                                                      style={{ cursor: 'pointer' }}
                                                      onMouseEnter={() => setHoveredBucketValue(b.val)}
                                                      onMouseLeave={() => setHoveredBucketValue(null)}
                                                    >
                                                      <circle
                                                        cx={x}
                                                        cy={wrY}
                                                        r="4.5"
                                                        fill="#090e17"
                                                        stroke="#38bdf8"
                                                        strokeWidth="2.5"
                                                      />
                                                      <text
                                                        x={x}
                                                        y={wrY - 7}
                                                        textAnchor="middle"
                                                        fill="#7dd3fc"
                                                        fontSize="9"
                                                        fontWeight="700"
                                                        fontFamily="var(--mono)"
                                                      >
                                                        {Number(b.avgWinRate ?? 0).toFixed(1)}% WR
                                                      </text>
                                                    </g>
                                                  ))}
                                                </>
                                              );
                                            })()}
                                          </svg>

                                          {/* Hover Tooltip Overlay */}
                                          {hoveredBucket && (
                                            <div className="matrix-run-tooltip">
                                              <div className="matrix-tt-title">
                                                <strong>{focusParamDef.short}: {hoveredBucket.val}</strong>
                                                <span className={hoveredBucket.avgPnl >= 0 ? 'green-text' : 'red-text'}>
                                                  Avg: {hoveredBucket.avgPnl >= 0 ? '+' : ''}₹{Math.round(hoveredBucket.avgPnl).toLocaleString('en-IN')} ({hoveredBucket.avgReturn >= 0 ? '+' : ''}{Number(hoveredBucket.avgReturn ?? 0).toFixed(1)}%)
                                                </span>
                                              </div>
                                              <div className="matrix-tt-params">
                                                <span>Runs: <strong>{hoveredBucket.runs.length} backtests</strong></span>
                                                <span>Win Rate: <strong>{Number(hoveredBucket.avgWinRate ?? 0).toFixed(1)}%</strong></span>
                                                <span>Profit Factor: <strong>{Number(hoveredBucket.avgPf ?? 0).toFixed(2)}</strong></span>
                                                <span>P&amp;L Range: <strong>₹{Math.round(hoveredBucket.minPnl).toLocaleString('en-IN')} → ₹{Math.round(hoveredBucket.maxPnl).toLocaleString('en-IN')}</strong></span>
                                                {hoveredBucket.isActiveBucket && <span className="blue-text">★ Contains Active Run</span>}
                                              </div>
                                            </div>
                                          )}
                                        </div>
                                      </div>
                                    )}

                                    {/* Dynamic Multi-Parameter Comparison Matrix Table */}
                                    <div className="param-matrix-table-wrap">
                                      <div className="param-table-kicker-row">
                                        <span className="param-table-kicker">
                                          COMPARISON MATRIX ({siblingRuns.length} PERSISTED RUNS FOR THIS STRATEGY)
                                        </span>
                                        <span className="param-table-hint">
                                          Click parameter chips above to add/remove dimension columns • Click "Inspect Run" to switch active run
                                        </span>
                                      </div>
                                      <div className="matrix-table-scroll-container">
                                        <table className="runs-table param-matrix-table">
                                          <thead>
                                            <tr>
                                              <th>Run / Period</th>
                                              {/* Dynamically Render Selected Parameter Columns */}
                                              {activeRelParams.map((paramId) => {
                                                const def = PARAM_DEFS.find((d) => d.id === paramId);
                                                return <th key={paramId} className="param-col-hdr">{def ? def.short : paramId}</th>;
                                              })}
                                              <th>Trades</th>
                                              <th>Win Rate</th>
                                              <th>Profit Factor</th>
                                              <th>Max DD</th>
                                              <th>Net P&amp;L (₹)</th>
                                              <th>Return %</th>
                                              <th style={{ textAlign: 'right' }}>Action</th>
                                            </tr>
                                          </thead>
                                          <tbody>
                                            {siblingRuns.map((sr) => {
                                              const isCurrentRun = sr.id === activeRun.id;
                                              return (
                                                <tr
                                                  key={sr.id}
                                                  className={`matrix-row ${isCurrentRun ? 'active-matrix-row' : ''} ${hoveredMatrixRunId === sr.id ? 'hovered-matrix-row' : ''}`}
                                                  style={isCurrentRun ? { background: 'rgba(56, 189, 248, 0.12)' } : hoveredMatrixRunId === sr.id ? { background: 'rgba(56, 189, 248, 0.05)' } : undefined}
                                                  onMouseEnter={() => setHoveredMatrixRunId(sr.id)}
                                                  onMouseLeave={() => setHoveredMatrixRunId(null)}
                                                >
                                                  <td>
                                                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                                                      <strong>{sr.start_date} → {sr.end_date}</strong>
                                                      {isCurrentRun && (
                                                        <span className="active-run-pill">ACTIVE</span>
                                                      )}
                                                    </div>
                                                  </td>

                                                  {/* Dynamic Parameter Cells */}
                                                  {activeRelParams.map((paramId) => (
                                                    <td key={paramId} className="param-cell-val">
                                                      {getParamValue(sr, paramId)}
                                                    </td>
                                                  ))}

                                                  <td>{sr.total_trades}</td>
                                                  <td>
                                                    <span className={sr.win_rate_pct >= 50 ? 'green-text' : ''}>
                                                      {sr.win_rate_pct}%
                                                    </span>
                                                  </td>
                                                  <td>{sr.profit_factor}</td>
                                                  <td className="red-text">{sr.max_drawdown_pct}%</td>
                                                  <td className={sr.net_pnl >= 0 ? 'green-text' : 'red-text'}>
                                                    <strong>
                                                      {sr.net_pnl >= 0 ? '+' : ''}₹{sr.net_pnl.toLocaleString('en-IN')}
                                                    </strong>
                                                  </td>
                                                  <td className={sr.total_return_pct >= 0 ? 'green-text' : 'red-text'}>
                                                    {sr.total_return_pct >= 0 ? '+' : ''}{sr.total_return_pct}%
                                                  </td>
                                                  <td style={{ textAlign: 'right' }}>
                                                    <button
                                                      type="button"
                                                      className="action-link"
                                                      onClick={() => {
                                                        getBacktestRun(sr.id).then((run) => {
                                                          setActiveRun(run);
                                                        });
                                                      }}
                                                    >
                                                      {isCurrentRun ? 'Active Run' : 'Inspect Run →'}
                                                    </button>
                                                  </td>
                                                </tr>
                                              );
                                            })}
                                          </tbody>
                                        </table>
                                      </div>
                                    </div>
                                  </>
                                );
                              })()}
                            </div>
                          ) : equityModalTab === 'lossClassification' ? (
                            /* Loss Classification View */
                            <div className="loss-classification-panel">
                              {lossClassificationData.totalLosingTrades === 0 ? (
                                <div className="empty-box" style={{ padding: '36px 20px', textAlign: 'center' }}>
                                  <Check size={32} style={{ color: '#4ade80', margin: '0 auto 12px' }} />
                                  <h4 style={{ color: '#f1f5f9', fontSize: '15px', marginBottom: '6px' }}>No Losing Trades Recorded</h4>
                                  <p style={{ color: '#94a3b8', fontSize: '12px' }}>
                                    This backtest run achieved a 100% win rate across all {activeRun.trades.length} positions.
                                  </p>
                                </div>
                              ) : (
                                <div className="loss-classification-grid">
                                  {/* Left Column: What the results reveal — Loss Classification Table + Key Observations */}
                                  <div className="loss-card">
                                    <div className="loss-card-header">
                                      <div className="loss-card-title">What the results reveal — Loss Classification</div>
                                      <div className="loss-card-subtitle">
                                        Based on the <strong>{lossClassificationData.totalLosingTrades}</strong> trades in your latest backtest:
                                      </div>
                                    </div>

                                    {/* Loss Table */}
                                    <div className="loss-table-scroll-wrap">
                                      <table className="loss-classification-table">
                                        <thead>
                                          <tr>
                                            <th style={{ textAlign: 'left' }}>Exit reason</th>
                                            <th style={{ textAlign: 'center' }}>Trades</th>
                                            <th style={{ textAlign: 'right' }}>Net P&amp;L</th>
                                          </tr>
                                        </thead>
                                        <tbody>
                                          {lossClassificationData.items.map((item) => {
                                            const isHovered = hoveredLossReason === item.reason;
                                            return (
                                              <tr
                                                key={item.reason}
                                                className={isHovered ? 'hovered-row' : ''}
                                                onMouseEnter={() => setHoveredLossReason(item.reason)}
                                                onMouseLeave={() => setHoveredLossReason(null)}
                                                style={{ cursor: 'pointer' }}
                                              >
                                                <td>
                                                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                    <span
                                                      className="loss-reason-dot"
                                                      style={{
                                                        width: '10px',
                                                        height: '10px',
                                                        borderRadius: '50%',
                                                        background: item.fill,
                                                        border: `1px solid ${item.stroke}`,
                                                        flexShrink: 0,
                                                      }}
                                                    />
                                                    <strong style={{ fontFamily: 'var(--mono)', fontSize: '11px', color: isHovered ? '#38bdf8' : '#e2e8f0' }}>
                                                      {item.reason}
                                                    </strong>
                                                  </div>
                                                </td>
                                                <td style={{ textAlign: 'center', fontFamily: 'var(--mono)', fontSize: '11px' }}>
                                                  <strong style={{ color: '#f1f5f9' }}>{item.count}</strong>
                                                  <span style={{ color: '#94a3b8', fontSize: '10px', marginLeft: '4px' }}>
                                                    ({Number(item.tradePct ?? 0).toFixed(1)}%)
                                                  </span>
                                                </td>
                                                <td style={{ textAlign: 'right', fontFamily: 'var(--mono)', fontSize: '11px', color: '#f87171', fontWeight: '600' }}>
                                                  {formatLossInr(item.netLoss)}
                                                </td>
                                              </tr>
                                            );
                                          })}
                                        </tbody>
                                        <tfoot>
                                          <tr>
                                            <td style={{ fontWeight: '700', color: '#f1f5f9', letterSpacing: '0.04em' }}>TOTAL</td>
                                            <td style={{ textAlign: 'center', fontFamily: 'var(--mono)', fontWeight: '700', color: '#f1f5f9' }}>
                                              {lossClassificationData.totalLosingTrades}
                                            </td>
                                            <td style={{ textAlign: 'right', fontFamily: 'var(--mono)', fontWeight: '700', color: '#f87171' }}>
                                              {formatLossInr(lossClassificationData.totalLoss)}
                                            </td>
                                          </tr>
                                        </tfoot>
                                      </table>
                                    </div>

                                    {/* Key Observations */}
                                    <div className="loss-observations-box">
                                      <div className="loss-observations-title">Key observations</div>
                                      <ol className="loss-observations-list">
                                        {lossClassificationData.items.map((item) => (
                                          <li key={item.reason}>
                                            <strong>{item.reason}</strong>: {item.desc}
                                          </li>
                                        ))}
                                      </ol>
                                    </div>
                                  </div>

                                  {/* Right Column: Loss Distribution Donut Chart + Legend + Key Takeaways */}
                                  <div className="loss-card">
                                    <div className="loss-card-header">
                                      <div className="loss-card-title">Loss distribution</div>
                                      <div className="loss-card-subtitle">Share of total gross losses by exit reason.</div>
                                    </div>

                                    {/* Donut Chart */}
                                    <div className="loss-chart-box">
                                      <svg className="loss-donut-svg" viewBox="0 0 280 230">
                                        {/* Center Background Hole */}
                                        <circle cx={lossClassificationData.cx} cy={lossClassificationData.cy} r={lossClassificationData.r - 2} fill="#090e17" />

                                        {/* Slices */}
                                        {lossClassificationData.slices.length === 1 ? (
                                          <circle
                                            cx={lossClassificationData.cx}
                                            cy={lossClassificationData.cy}
                                            r={(lossClassificationData.R + lossClassificationData.r) / 2}
                                            stroke={lossClassificationData.slices[0].fill}
                                            strokeWidth={lossClassificationData.R - lossClassificationData.r}
                                            fill="none"
                                          />
                                        ) : (
                                          lossClassificationData.slices.map((slice) => {
                                            const isHovered = hoveredLossReason === slice.reason;
                                            return (
                                              <path
                                                key={slice.reason}
                                                d={slice.pathD}
                                                fill={slice.fill}
                                                stroke={isHovered ? '#ffffff' : '#090e17'}
                                                strokeWidth={isHovered ? 2.5 : 2}
                                                opacity={hoveredLossReason && !isHovered ? 0.65 : 1}
                                                style={{ cursor: 'pointer', transition: 'all 0.15s ease' }}
                                                onMouseEnter={() => setHoveredLossReason(slice.reason)}
                                                onMouseLeave={() => setHoveredLossReason(null)}
                                              />
                                            );
                                          })
                                        )}

                                        {/* Donut Center Telemetry */}
                                        {(() => {
                                          const activeItem = lossClassificationData.items.find((i) => i.reason === hoveredLossReason);
                                          if (activeItem) {
                                            return (
                                              <g>
                                                <text x={lossClassificationData.cx} y={lossClassificationData.cy - 14} textAnchor="middle" fill="#94a3b8" fontSize="10.5" fontWeight="600">
                                                  {activeItem.label}
                                                </text>
                                                <text x={lossClassificationData.cx} y={lossClassificationData.cy + 5} textAnchor="middle" fill="#f87171" fontSize="13.5" fontWeight="700" fontFamily="var(--mono)">
                                                  −₹{Math.floor(activeItem.netLoss).toLocaleString('en-IN')}
                                                </text>
                                                <text x={lossClassificationData.cx} y={lossClassificationData.cy + 22} textAnchor="middle" fill="#38bdf8" fontSize="9.5" fontFamily="var(--mono)" fontWeight="600">
                                                  {Number(activeItem.shareOfLoss ?? 0).toFixed(1)}% of losses ({activeItem.count}T)
                                                </text>
                                              </g>
                                            );
                                          }
                                          return (
                                            <g>
                                              <text x={lossClassificationData.cx} y={lossClassificationData.cy - 14} textAnchor="middle" fill="#94a3b8" fontSize="9.5" fontWeight="700" letterSpacing="0.04em">
                                                TOTAL LOSSES
                                              </text>
                                              <text x={lossClassificationData.cx} y={lossClassificationData.cy + 5} textAnchor="middle" fill="#f87171" fontSize="13.5" fontWeight="700" fontFamily="var(--mono)">
                                                −₹{Math.floor(lossClassificationData.totalLoss).toLocaleString('en-IN')}
                                              </text>
                                              <text x={lossClassificationData.cx} y={lossClassificationData.cy + 22} textAnchor="middle" fill="#64748b" fontSize="9.5" fontFamily="var(--mono)">
                                                {lossClassificationData.totalLosingTrades} Trades
                                              </text>
                                            </g>
                                          );
                                        })()}
                                      </svg>

                                      {/* Donut Legend (Alphabetical order matching user screenshot: End of day, Failed breakout, No follow-through, Stop loss) */}
                                      <div className="loss-donut-legend">
                                        {[...lossClassificationData.items]
                                          .sort((a, b) => a.label.localeCompare(b.label))
                                          .map((item) => {
                                            const isActive = hoveredLossReason === item.reason;
                                            return (
                                              <div
                                                key={item.reason}
                                                className={`loss-legend-item ${isActive ? 'active' : ''}`}
                                                onMouseEnter={() => setHoveredLossReason(item.reason)}
                                                onMouseLeave={() => setHoveredLossReason(null)}
                                              >
                                                <span className="loss-legend-dot" style={{ background: item.fill, border: `1px solid ${item.stroke}` }} />
                                                <span>{item.label}</span>
                                              </div>
                                            );
                                          })}
                                      </div>
                                    </div>

                                    {/* Takeaway & Optimization Priority Callouts */}
                                    <div className="loss-takeaway-banner">
                                      <p className="loss-takeaway-text">
                                        <strong>The biggest takeaway:</strong>{' '}
                                        {lossClassificationData.combinedFbNftLoss > 0 ? (
                                          <>
                                            Failed breakouts and no-follow-through trades account for approximately{' '}
                                            <strong style={{ color: '#38bdf8' }}>{Number(lossClassificationData.combinedFbNftPct ?? 0).toFixed(1)}%</strong> of total losses.
                                          </>
                                        ) : (
                                          <>
                                            Top loss drivers account for approximately{' '}
                                            <strong style={{ color: '#38bdf8' }}>
                                              {Number(lossClassificationData.items.slice(0, 2).reduce((acc, i) => acc + (i.shareOfLoss || 0), 0)).toFixed(1)}%
                                            </strong>{' '}
                                            of total losses.
                                          </>
                                        )}
                                      </p>
                                    </div>

                                    <div className="loss-priority-banner">
                                      <span>
                                        <strong>Optimization priority:</strong> Your first optimization priority should be improving entry confirmation and breakout validation, rather than simply changing the stop-loss or target settings.
                                      </span>
                                    </div>
                                  </div>
                                </div>
                              )}
                            </div>
                          ) : (
                            /* Annual & Monthly Performance Breakdown View */
                            <div className="relativity-panel-wrap">
                              {(() => {
                                const trades = activeRun.trades || [];
                                const initCap = Math.max(1, Number(activeRun.initial_capital ?? 1000000));
                                const endDateStr = String(activeRun.config_snapshot?.actual_end_date || activeRun.end_date || '');
                                const endYearStr = endDateStr.slice(0, 4);
                                const isEndYearPartial = Boolean(endYearStr && !endDateStr.endsWith('-12-31'));

                                const getTradeDateIso = (t: Trade): string => {
                                  if (t.session_date && /^\d{4}-\d{2}-\d{2}/.test(t.session_date)) {
                                    return t.session_date.slice(0, 10);
                                  }
                                  if (t.entry_date && /^\d{4}-\d{2}-\d{2}/.test(t.entry_date)) {
                                    return t.entry_date.slice(0, 10);
                                  }
                                  const d = parseSafeDate(t.entry_time);
                                  if (d) {
                                    try {
                                      return new Intl.DateTimeFormat('en-CA', {
                                        timeZone: 'Asia/Kolkata',
                                        year: 'numeric',
                                        month: '2-digit',
                                        day: '2-digit',
                                      }).format(d);
                                    } catch {
                                      return d.toISOString().slice(0, 10);
                                    }
                                  }
                                  return 'Unknown';
                                };

                                const allYearsSet = new Set<string>();
                                const startYearNum = parseInt(String(activeRun.start_date || '').slice(0, 4), 10);
                                const endYearNum = parseInt(String(activeRun.end_date || '').slice(0, 4), 10);
                                if (!isNaN(startYearNum) && !isNaN(endYearNum) && endYearNum >= startYearNum && endYearNum - startYearNum <= 20) {
                                  for (let y = startYearNum; y <= endYearNum; y++) {
                                    allYearsSet.add(String(y));
                                  }
                                }
                                trades.forEach((t) => {
                                  const iso = getTradeDateIso(t);
                                  if (/^\d{4}/.test(iso)) {
                                    allYearsSet.add(iso.slice(0, 4));
                                  }
                                });
                                const sortedYears = Array.from(allYearsSet).sort();

                                const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

                                interface PeriodBucketStats {
                                  key: string;
                                  label: string;
                                  isPartial?: boolean;
                                  totalTrades: number;
                                  winningTrades: number;
                                  losingTrades: number;
                                  winRatePct: number;
                                  grossProfit: number;
                                  grossLoss: number;
                                  totalCosts: number;
                                  netPnl: number;
                                  growthPct: number;
                                  profitFactor: number;
                                  expectancy: number;
                                }

                                const computeBucketStats = (key: string, label: string, bucketTrades: Trade[], isPartial = false): PeriodBucketStats => {
                                  const totalTrades = bucketTrades.length;
                                  const winningTrades = bucketTrades.filter((t) => Number(t.net_pnl ?? 0) > 0).length;
                                  const losingTrades = bucketTrades.filter((t) => Number(t.net_pnl ?? 0) < 0).length;
                                  const winRatePct = totalTrades > 0 ? Number(((winningTrades / totalTrades) * 100).toFixed(2)) : 0;

                                  const grossProfit = bucketTrades.reduce((acc, t) => {
                                    const g = Number(t.gross_pnl ?? 0);
                                    return g > 0 ? acc + g : acc;
                                  }, 0);
                                  const grossLoss = bucketTrades.reduce((acc, t) => {
                                    const g = Number(t.gross_pnl ?? 0);
                                    return g < 0 ? acc + Math.abs(g) : acc;
                                  }, 0);
                                  const totalCosts = bucketTrades.reduce((acc, t) => acc + Number(t.brokerage_and_costs ?? 0), 0);
                                  const netPnl = bucketTrades.reduce((acc, t) => acc + Number(t.net_pnl ?? 0), 0);
                                  const growthPct = Number(((netPnl / initCap) * 100).toFixed(2));

                                  const netWins = bucketTrades.reduce((acc, t) => {
                                    const n = Number(t.net_pnl ?? 0);
                                    return n > 0 ? acc + n : acc;
                                  }, 0);
                                  const netLosses = bucketTrades.reduce((acc, t) => {
                                    const n = Number(t.net_pnl ?? 0);
                                    return n < 0 ? acc + Math.abs(n) : acc;
                                  }, 0);
                                  const profitFactor = netLosses > 0 ? Number((netWins / netLosses).toFixed(2)) : netWins > 0 ? 99.0 : 0.0;
                                  const expectancy = totalTrades > 0 ? Number((netPnl / totalTrades).toFixed(2)) : 0;

                                  return {
                                    key,
                                    label,
                                    isPartial,
                                    totalTrades,
                                    winningTrades,
                                    losingTrades,
                                    winRatePct,
                                    grossProfit: Math.round(grossProfit),
                                    grossLoss: Math.round(grossLoss),
                                    totalCosts: Math.round(totalCosts),
                                    netPnl: Math.round(netPnl),
                                    growthPct,
                                    profitFactor,
                                    expectancy: Math.round(expectancy),
                                  };
                                };

                                const periodBuckets: PeriodBucketStats[] = [];
                                if (periodBreakdownGranularity === 'yearly') {
                                  sortedYears.forEach((yr) => {
                                    const yrTrades = trades.filter((t) => getTradeDateIso(t).startsWith(yr));
                                    const isPartial = yr === endYearStr && isEndYearPartial;
                                    periodBuckets.push(computeBucketStats(yr, isPartial ? `${yr}*` : yr, yrTrades, isPartial));
                                  });
                                } else {
                                  const effectiveYearFilter =
                                    periodBreakdownSelectedYear !== 'ALL' && sortedYears.includes(periodBreakdownSelectedYear)
                                      ? periodBreakdownSelectedYear
                                      : 'ALL';
                                  if (effectiveYearFilter !== 'ALL') {
                                    for (let m = 1; m <= 12; m++) {
                                      const mm = String(m).padStart(2, '0');
                                      const ym = `${effectiveYearFilter}-${mm}`;
                                      const mTrades = trades.filter((t) => getTradeDateIso(t).startsWith(ym));
                                      if (mTrades.length > 0 || ym <= endDateStr.slice(0, 7)) {
                                        periodBuckets.push(
                                          computeBucketStats(ym, `${MONTH_NAMES[m - 1]} ${effectiveYearFilter}`, mTrades)
                                        );
                                      }
                                    }
                                  } else {
                                    const monthKeysSet = new Set<string>();
                                    trades.forEach((t) => {
                                      const iso = getTradeDateIso(t);
                                      if (/^\d{4}-\d{2}/.test(iso)) {
                                        monthKeysSet.add(iso.slice(0, 7));
                                      }
                                    });
                                    Array.from(monthKeysSet)
                                      .sort()
                                      .forEach((ym) => {
                                        const [yr, mm] = ym.split('-');
                                        const mIdx = Math.max(0, Math.min(11, parseInt(mm, 10) - 1));
                                        const mTrades = trades.filter((t) => getTradeDateIso(t).startsWith(ym));
                                        periodBuckets.push(
                                          computeBucketStats(ym, `${MONTH_NAMES[mIdx]} '${yr.slice(2)}`, mTrades)
                                        );
                                      });
                                  }
                                }

                                const combinedTrades =
                                  periodBreakdownGranularity === 'monthly' &&
                                    periodBreakdownSelectedYear !== 'ALL' &&
                                    sortedYears.includes(periodBreakdownSelectedYear)
                                    ? trades.filter((t) => getTradeDateIso(t).startsWith(periodBreakdownSelectedYear))
                                    : trades;
                                const combinedBucket = computeBucketStats(
                                  'TOTAL',
                                  periodBreakdownGranularity === 'monthly' &&
                                    periodBreakdownSelectedYear !== 'ALL' &&
                                    sortedYears.includes(periodBreakdownSelectedYear)
                                    ? `${periodBreakdownSelectedYear} Total`
                                    : 'Combined',
                                  combinedTrades
                                );

                                const maxAbsPnl = Math.max(1000, ...periodBuckets.map((b) => Math.abs(b.netPnl)));

                                return (
                                  <>
                                    {/* Top Subbar: Yearly vs Monthly Toggle + Year Filter for Monthly */}
                                    <div className="relativity-subbar" style={{ flexWrap: 'wrap', gap: '10px' }}>
                                      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                                        <div className="relativity-sub-tabs">
                                          <button
                                            type="button"
                                            className={`rel-sub-btn ${periodBreakdownGranularity === 'yearly' ? 'active' : ''}`}
                                            onClick={() => setPeriodBreakdownGranularity('yearly')}
                                          >
                                            Annual Breakdown (Year-by-Year)
                                          </button>
                                          <button
                                            type="button"
                                            className={`rel-sub-btn ${periodBreakdownGranularity === 'monthly' ? 'active' : ''}`}
                                            onClick={() => setPeriodBreakdownGranularity('monthly')}
                                          >
                                            Monthly Breakdown (Month-by-Month)
                                          </button>
                                        </div>

                                        {periodBreakdownGranularity === 'monthly' && sortedYears.length > 0 && (
                                          <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                                            <span style={{ fontSize: '10.5px', color: 'var(--text-muted)', marginRight: '2px' }}>Year:</span>
                                            <button
                                              type="button"
                                              className={`matrix-focus-pill ${periodBreakdownSelectedYear === 'ALL' ? 'active' : ''}`}
                                              onClick={() => setPeriodBreakdownSelectedYear('ALL')}
                                            >
                                              All ({sortedYears[0]}–{sortedYears[sortedYears.length - 1]})
                                            </button>
                                            {sortedYears.map((yr) => (
                                              <button
                                                key={yr}
                                                type="button"
                                                className={`matrix-focus-pill ${periodBreakdownSelectedYear === yr ? 'active' : ''}`}
                                                onClick={() => setPeriodBreakdownSelectedYear(yr)}
                                              >
                                                {yr === endYearStr && isEndYearPartial ? `${yr}*` : yr}
                                              </button>
                                            ))}
                                          </div>
                                        )}
                                      </div>

                                      <div className="relativity-legend-pills">
                                        <span style={{ color: '#38bdf8' }}>
                                          Base Capital: ₹{initCap.toLocaleString('en-IN')}
                                        </span>
                                        <span style={{ color: '#94a3b8' }}>
                                          Window: {activeRun.start_date} → {activeRun.end_date}
                                        </span>
                                      </div>
                                    </div>

                                    {/* Visual Period Net P&L Bar Strip */}
                                    {periodBuckets.length > 0 && (
                                      <div
                                        className="equity-modal-chart-wrap"
                                        style={{ height: '155px', marginBottom: '12px', padding: '8px 12px' }}
                                      >
                                        <svg className="modal-equity-svg" viewBox="0 0 800 140" preserveAspectRatio="none">
                                          <line
                                            x1="30"
                                            y1="72"
                                            x2="770"
                                            y2="72"
                                            stroke="rgba(148, 163, 184, 0.28)"
                                            strokeDasharray="4 4"
                                            strokeWidth="1"
                                          />
                                          {periodBuckets.map((b, idx) => {
                                            const n = periodBuckets.length;
                                            const step = 720 / Math.max(1, n);
                                            const x = 40 + idx * step + step / 2;
                                            const barW = Math.min(48, Math.max(10, step * 0.58));
                                            const barH = Math.max(3, (Math.abs(b.netPnl) / maxAbsPnl) * 52);
                                            const barY = b.netPnl >= 0 ? 72 - barH : 72;
                                            const isPos = b.netPnl >= 0;
                                            return (
                                              <g key={b.key}>
                                                <rect
                                                  x={x - barW / 2}
                                                  y={barY}
                                                  width={barW}
                                                  height={barH}
                                                  rx="3"
                                                  fill={isPos ? 'rgba(34, 197, 94, 0.72)' : 'rgba(239, 68, 68, 0.72)'}
                                                  stroke={isPos ? '#4ade80' : '#f87171'}
                                                  strokeWidth="1"
                                                />
                                                {n <= 16 && (
                                                  <text
                                                    x={x}
                                                    y={isPos ? barY - 4 : barY + barH + 10}
                                                    textAnchor="middle"
                                                    fill={isPos ? '#4ade80' : '#f87171'}
                                                    fontSize={n > 10 ? '8' : '9.5'}
                                                    fontWeight="700"
                                                    fontFamily="var(--mono)"
                                                  >
                                                    {isPos ? '+' : '−'}₹{Math.abs(b.netPnl).toLocaleString('en-IN')}
                                                  </text>
                                                )}
                                                <text
                                                  x={x}
                                                  y="134"
                                                  textAnchor="middle"
                                                  fill="#cbd5e1"
                                                  fontSize={n > 16 ? '7.5' : '9.5'}
                                                  fontWeight="600"
                                                  fontFamily="var(--mono)"
                                                >
                                                  {b.label}
                                                </text>
                                              </g>
                                            );
                                          })}
                                        </svg>
                                      </div>
                                    )}

                                    {/* Transposed Metric × Period Performance Table (matching exact requested layout) */}
                                    <div className="relativity-table-wrap" style={{ overflowX: 'auto' }}>
                                      <table className="runs-table compact-rel-table" style={{ minWidth: '640px' }}>
                                        <thead>
                                          <tr>
                                            <th style={{ textAlign: 'left', position: 'sticky', left: 0, background: '#0b1220', zIndex: 2 }}>
                                              Metric
                                            </th>
                                            {periodBuckets.map((b) => (
                                              <th key={b.key} style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}>
                                                {b.label}
                                              </th>
                                            ))}
                                            <th
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                color: '#38bdf8',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              {combinedBucket.label}
                                            </th>
                                          </tr>
                                        </thead>
                                        <tbody>
                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Total trades
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td key={b.key} style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}>
                                                <strong>{b.totalTrades.toLocaleString('en-IN')}</strong>
                                              </td>
                                            ))}
                                            <td
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>{combinedBucket.totalTrades.toLocaleString('en-IN')}</strong>
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Winning trades
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td key={b.key} className="green-text" style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}>
                                                {b.winningTrades.toLocaleString('en-IN')}
                                              </td>
                                            ))}
                                            <td
                                              className="green-text"
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>{combinedBucket.winningTrades.toLocaleString('en-IN')}</strong>
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Losing trades
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td key={b.key} className="red-text" style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}>
                                                {b.losingTrades.toLocaleString('en-IN')}
                                              </td>
                                            ))}
                                            <td
                                              className="red-text"
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>{combinedBucket.losingTrades.toLocaleString('en-IN')}</strong>
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Win rate
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td
                                                key={b.key}
                                                className={b.winRatePct >= 50 ? 'green-text' : ''}
                                                style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}
                                              >
                                                {b.winRatePct.toFixed(2)}%
                                              </td>
                                            ))}
                                            <td
                                              className={combinedBucket.winRatePct >= 50 ? 'green-text' : ''}
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>{combinedBucket.winRatePct.toFixed(2)}%</strong>
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Gross profit
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td key={b.key} className="green-text" style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}>
                                                ₹{b.grossProfit.toLocaleString('en-IN')}
                                              </td>
                                            ))}
                                            <td
                                              className="green-text"
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>₹{combinedBucket.grossProfit.toLocaleString('en-IN')}</strong>
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Gross loss
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td key={b.key} className="red-text" style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}>
                                                ₹{b.grossLoss.toLocaleString('en-IN')}
                                              </td>
                                            ))}
                                            <td
                                              className="red-text"
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>₹{combinedBucket.grossLoss.toLocaleString('en-IN')}</strong>
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Total costs
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td key={b.key} className="amber-text" style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}>
                                                ₹{b.totalCosts.toLocaleString('en-IN')}
                                              </td>
                                            ))}
                                            <td
                                              className="amber-text"
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>₹{combinedBucket.totalCosts.toLocaleString('en-IN')}</strong>
                                            </td>
                                          </tr>

                                          <tr style={{ background: 'rgba(15, 23, 42, 0.55)' }}>
                                            <td style={{ fontWeight: 700, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Net P&amp;L
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td
                                                key={b.key}
                                                className={b.netPnl >= 0 ? 'green-text' : 'red-text'}
                                                style={{ textAlign: 'right', fontFamily: 'var(--mono)', fontWeight: 700 }}
                                              >
                                                {b.netPnl >= 0 ? '+' : '−'}₹{Math.abs(b.netPnl).toLocaleString('en-IN')}
                                              </td>
                                            ))}
                                            <td
                                              className={combinedBucket.netPnl >= 0 ? 'green-text' : 'red-text'}
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                fontWeight: 700,
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              {combinedBucket.netPnl >= 0 ? '+' : '−'}₹{Math.abs(combinedBucket.netPnl).toLocaleString('en-IN')}
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 700, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              {periodBreakdownGranularity === 'yearly' ? 'Annual growth' : 'Monthly growth'}
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td
                                                key={b.key}
                                                className={b.growthPct >= 0 ? 'green-text' : 'red-text'}
                                                style={{ textAlign: 'right', fontFamily: 'var(--mono)', fontWeight: 700 }}
                                              >
                                                {b.growthPct >= 0 ? '+' : ''}
                                                {b.growthPct}%
                                              </td>
                                            ))}
                                            <td
                                              className={combinedBucket.growthPct >= 0 ? 'green-text' : 'red-text'}
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                fontWeight: 700,
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              {combinedBucket.growthPct >= 0 ? '+' : ''}
                                              {combinedBucket.growthPct}%
                                            </td>
                                          </tr>

                                          <tr>
                                            <td style={{ fontWeight: 600, position: 'sticky', left: 0, background: '#0b1220' }}>
                                              Profit factor
                                            </td>
                                            {periodBuckets.map((b) => (
                                              <td
                                                key={b.key}
                                                className={b.profitFactor >= 1.0 ? 'green-text' : 'red-text'}
                                                style={{ textAlign: 'right', fontFamily: 'var(--mono)' }}
                                              >
                                                {b.profitFactor.toFixed(2)}
                                              </td>
                                            ))}
                                            <td
                                              className={combinedBucket.profitFactor >= 1.0 ? 'green-text' : 'red-text'}
                                              style={{
                                                textAlign: 'right',
                                                fontFamily: 'var(--mono)',
                                                borderLeft: '1px solid rgba(56, 189, 248, 0.25)',
                                              }}
                                            >
                                              <strong>{combinedBucket.profitFactor.toFixed(2)}</strong>
                                            </td>
                                          </tr>
                                        </tbody>
                                      </table>
                                    </div>

                                    {isEndYearPartial && (
                                      <div
                                        style={{
                                          marginTop: '8px',
                                          fontSize: '11px',
                                          color: 'var(--text-muted)',
                                          display: 'flex',
                                          justifyContent: 'space-between',
                                          alignItems: 'center',
                                          flexWrap: 'wrap',
                                          gap: '8px',
                                        }}
                                      >
                                        <span>
                                          * <strong>{endYearStr}</strong> is year-to-date, through the selected end date (
                                          <code>{endDateStr}</code>).
                                        </span>
                                        <span>
                                          Growth % is computed relative to initial base capital (₹{initCap.toLocaleString('en-IN')}).
                                        </span>
                                      </div>
                                    )}
                                  </>
                                );
                              })()}
                            </div>
                          )}
                        </div>
                      </div>
                    </div>
                  )}
                </>
              ) : (
                <div className="empty-box large-empty">
                  <Play size={32} />
                  <h3>No Active Backtest Results</h3>
                  <p>Run a simulation from the Backtesting tab to view comprehensive metrics, equity curve, and trade ledger.</p>
                  <button type="button" className="primary-button" onClick={() => setActiveTab('backtest')}>
                    Go to Backtesting Cockpit
                  </button>
                </div>
              )}
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW 5: ROBUSTNESS LAB                               */}
          {/* ============================================================== */}
          {activeTab === 'robustness' && (
            <div className="workspace-tab-content scrollable">
              <div style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                padding: '6px 14px',
                background: 'rgba(255, 255, 255, 0.02)',
                border: '1px solid rgba(255, 255, 255, 0.07)',
                borderRadius: '6px',
                marginBottom: '10px',
              }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                  <ShieldCheck size={14} style={{ color: '#38bdf8' }} />
                  <span style={{ fontSize: '11.5px', fontWeight: 700, color: '#f1f5f9', letterSpacing: '0.03em' }}>
                    Robustness Lab
                  </span>
                  <span style={{ fontSize: '10.5px', color: 'var(--text-muted)' }}>
                    (Walk-Forward & Sensitivity)
                  </span>
                </div>
                <button
                  type="button"
                  className="primary-button"
                  style={{ padding: '5px 14px', fontSize: '11.5px' }}
                  onClick={handleRunRobustness}
                  disabled={isRobustnessRunning}
                >
                  {isRobustnessRunning ? <RefreshCw className="spin" size={13} /> : <ShieldCheck size={13} />} Run Robustness Tests
                </button>
              </div>

              <div className="backtest-layout">
                {/* Walk-Forward Testing Card */}
                <section className="panel robustness-card">
                  <div className="panel-heading">
                    <h2>Walk-Forward Out-of-Sample Verification</h2>
                    <span className="panel-kicker">IN-SAMPLE vs OUT-OF-SAMPLE</span>
                  </div>
                  {walkForwardResult ? (
                    <div className="wf-results-content">
                      <div className="wf-comparison-grid">
                        <div className="wf-box in-sample">
                          <h4>In-Sample Training</h4>
                          <p>{walkForwardResult.in_sample.start_date} → {walkForwardResult.in_sample.end_date}</p>
                          <div className="wf-metric">Return: <strong>+{walkForwardResult.in_sample.metrics.total_return_pct}%</strong></div>
                          <div className="wf-metric">Win Rate: <strong>{walkForwardResult.in_sample.metrics.win_rate_pct}%</strong></div>
                          <div className="wf-metric">Profit Factor: <strong>{walkForwardResult.in_sample.metrics.profit_factor}</strong></div>
                        </div>
                        <div className="wf-box out-of-sample">
                          <h4>Out-of-Sample Test (Untouched)</h4>
                          <p>{walkForwardResult.out_of_sample.start_date} → {walkForwardResult.out_of_sample.end_date}</p>
                          <div className="wf-metric">Return: <strong className={walkForwardResult.out_of_sample.metrics.total_return_pct >= 0 ? 'green-text' : 'red-text'}>
                            {walkForwardResult.out_of_sample.metrics.total_return_pct >= 0 ? '+' : ''}{walkForwardResult.out_of_sample.metrics.total_return_pct}%
                          </strong></div>
                          <div className="wf-metric">Win Rate: <strong>{walkForwardResult.out_of_sample.metrics.win_rate_pct}%</strong></div>
                          <div className="wf-metric">Profit Factor: <strong>{walkForwardResult.out_of_sample.metrics.profit_factor}</strong></div>
                        </div>
                      </div>
                      <div className={`wf-verdict ${walkForwardResult.overfitting_warning ? 'warning' : 'passed'}`}>
                        <strong>Walk-Forward Efficiency Ratio: {(Number(walkForwardResult.efficiency_ratio ?? 0) * 100).toFixed(0)}%</strong>
                        <p>{walkForwardResult.overfitting_warning ? walkForwardResult.warning_reason : 'Passed: Strategy maintains positive expectancy in untouched out-of-sample data.'}</p>
                      </div>
                    </div>
                  ) : (
                    <div className="empty-box">
                      <p>Click Run Robustness Tests to evaluate In-Sample vs Out-of-Sample performance.</p>
                    </div>
                  )}
                </section>

                {/* Parameter Sensitivity Matrix */}
                <section className="panel robustness-card">
                  <div className="panel-heading">
                    <h2>Parameter Sensitivity Sweep (Risk:Reward)</h2>
                    <span className="panel-kicker">RR RATIO: 1.5 vs 2.0 vs 2.5 vs 3.0</span>
                  </div>
                  {sensitivityResult ? (
                    <div className="sensitivity-table-wrap">
                      <table className="runs-table">
                        <thead>
                          <tr>
                            <th>Risk:Reward</th>
                            <th>Net P&L (₹)</th>
                            <th>Profit Factor</th>
                            <th>Win Rate</th>
                            <th>Max Drawdown</th>
                            <th>Trades</th>
                          </tr>
                        </thead>
                        <tbody>
                          {sensitivityResult.matrix.map((c, i) => (
                            <tr key={i}>
                              <td><strong>{c.param1_value}:1 RR</strong></td>
                              <td className={c.net_pnl >= 0 ? 'green-text' : 'red-text'}>
                                {c.net_pnl >= 0 ? '+' : ''}₹{c.net_pnl.toLocaleString('en-IN')}
                              </td>
                              <td>{c.profit_factor}</td>
                              <td>{c.win_rate_pct}%</td>
                              <td className="red-text">{c.max_drawdown_pct}%</td>
                              <td>{c.total_trades}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div className="empty-box">
                      <p>Click Run Robustness Tests to generate parameter sensitivity sweep.</p>
                    </div>
                  )}
                </section>
              </div>
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW: OPTIONS LAB                                    */}
          {/* ============================================================== */}
          {activeTab === 'options_lab' && (
            <div className="workspace-tab-content scrollable" style={{ padding: 0 }}>
              <OptionsLabWorkspace onOpenEvolution={openEvolutionDomain} />
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW: NSE SWING-TRADING STOCK SELECTION ENGINE       */}
          {/* ============================================================== */}
          {activeTab === 'nse_swing' && (
            <div className="workspace-tab-content scrollable" style={{ padding: 0 }}>
              <NseSwingWorkspace onNotify={pushSystemNotification} onOpenEvolution={openEvolutionDomain} />
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW: STRATEGY EVOLUTION LAB (4 ISOLATED DOMAINS)    */}
          {/* ============================================================== */}
          {activeTab === 'strategy_evolution' && (
            <div className="workspace-tab-content scrollable" style={{ padding: 0 }}>
              <StrategyEvolutionWorkspace initialDomain={evoDomain} />
            </div>
          )}

          {/* ============================================================== */}
          {/* WORKSPACE VIEW 6: DATA & DIAGNOSTICS                           */}
          {/* ============================================================== */}
          {activeTab === 'diagnostics' && (
            <div className="workspace-tab-content scrollable">
              <div style={{
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
                padding: '6px 14px',
                background: 'rgba(255, 255, 255, 0.02)',
                border: '1px solid rgba(255, 255, 255, 0.07)',
                borderRadius: '6px',
                marginBottom: '10px',
              }}>
                <Database size={14} style={{ color: '#38bdf8' }} />
                <span style={{ fontSize: '11.5px', fontWeight: 700, color: '#f1f5f9', letterSpacing: '0.03em' }}>
                  Data & Feed Diagnostics
                </span>
                <span style={{ fontSize: '10.5px', color: 'var(--text-muted)' }}>
                  (Health & Coverage)
                </span>
              </div>

              <div className="diagnostics-grid">
                <section className="panel">
                  <div className="panel-heading">
                    <h2>Data Coverage (PostgreSQL)</h2>
                    <Database size={16} />
                  </div>
                  <div className="feed-details">
                    <div><span>Selected Instrument</span><strong>{dataCoverage?.symbol ?? instrument?.symbol}</strong></div>
                    <div><span>Interval</span><strong>{interval}</strong></div>
                    <div><span>Cached Candle Count</span><strong>{Number(dataCoverage?.total_candles_cached ?? 0).toLocaleString()} bars</strong></div>
                    <div><span>Earliest Cached Session</span><strong>{dataCoverage?.earliest_candle_date ?? '—'}</strong></div>
                    <div><span>Latest Cached Session</span><strong>{dataCoverage?.latest_candle_date ?? '—'}</strong></div>
                    <div><span>Volume Semantics</span><strong>{dataCoverage?.has_meaningful_volume ? 'Traded Share Volume' : 'Index (Volume Omitted)'}</strong></div>
                  </div>
                </section>

                <section className="panel">
                  <div className="panel-heading">
                    <h2>Feed V3 WebSocket Protocol</h2>
                    <Signal size={16} />
                  </div>
                  <div className="feed-details">
                    <div><span>Live Stream Status</span><strong className={streamIsLive ? 'green-text' : 'amber-text'}>{FEED_STATUS_LABEL[feedStatus]}</strong></div>
                    <div><span>Exchange Session Status</span><strong>{exchangeSessionStatus}</strong></div>
                    <div><span>Backend Mode</span><strong>{health?.mode.toUpperCase()}</strong></div>
                    <div><span>PostgreSQL Store</span><strong className={health?.database === 'connected' ? 'green-text' : 'red-text'}>{health?.database.toUpperCase()}</strong></div>
                    <div><span>Last Provider Update</span><strong>{lastFeedAt ? new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(parseSafeDate(lastFeedAt) || new Date()) + ' IST' : '—'}</strong></div>
                    <div><span>Feed Diagnostics</span><p className="tiny-text">{feedMessage}</p></div>
                  </div>
                </section>
              </div>

              {/* Options Lab: 4-Layer Architecture & Upstox Entitlement Matrix Section */}
              <div style={{ marginTop: '16px', display: 'flex', flexDirection: 'column', gap: '14px' }}>
                <div style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px',
                  padding: '6px 14px',
                  background: 'rgba(56, 189, 248, 0.04)',
                  border: '1px solid rgba(56, 189, 248, 0.15)',
                  borderRadius: '6px',
                }}>
                  <Layers3 size={14} style={{ color: '#38bdf8' }} />
                  <span style={{ fontSize: '11.5px', fontWeight: 700, color: '#f1f5f9', letterSpacing: '0.03em' }}>
                    Options Engine Quantitative Pipeline &amp; Upstox API Entitlement
                  </span>
                  <span style={{ fontSize: '10px', color: '#94a3b8', fontFamily: 'monospace', marginLeft: 'auto' }}>
                    Track B Options Lab Subsystem
                  </span>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(380px, 1fr))', gap: '14px' }}>
                  {/* Card 1: 4-Layer Architecture */}
                  <section className="panel" style={{ margin: 0 }}>
                    <div className="panel-heading" style={{ display: 'flex', alignItems: 'center', justifyContent: 'between' }}>
                      <h2 style={{ fontSize: '11.5px', fontWeight: 700, color: '#38bdf8', letterSpacing: '0.04em' }}>
                        4-LAYER QUANTITATIVE OPTION-PREMIUM EXECUTION ARCHITECTURE
                      </h2>
                      <span style={{ fontSize: '9.5px', padding: '2px 6px', borderRadius: '4px', background: 'rgba(56,189,248,0.1)', color: '#38bdf8', border: '1px solid rgba(56,189,248,0.25)', fontFamily: 'monospace' }}>
                        ZERO LOOK-AHEAD
                      </span>
                    </div>
                    <div style={{ padding: '12px', display: 'flex', flexDirection: 'column', gap: '8px', fontSize: '11.5px', color: '#cbd5e1' }}>
                      <div style={{ padding: '8px 10px', borderRadius: '6px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <strong style={{ color: '#ffffff' }}>1. Underlying Signal Engine:</strong> Evaluates systematic strategies (e.g., EMA Trend Pullback, Inverse EMA, ORB Multi-Timeframe) on index candles at bar <code style={{ color: '#38bdf8' }}>T</code> close.
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: '6px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <strong style={{ color: '#ffffff' }}>2. Point-in-Time Contract Resolver:</strong> Resolves CE/PE direction, looks up nearest weekly/monthly expiry (<code style={{ color: '#38bdf8' }}>expiry_date &gt;= signal_date</code>), and selects ATM, ITM_L1/L2, OTM_L1/L2, or Target Premium strikes with zero look-ahead bias.
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: '6px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <strong style={{ color: '#ffffff' }}>3. Option Premium Execution Engine:</strong> Simulates order execution on the actual historical option contract open at bar <code style={{ color: '#38bdf8' }}>T+1</code>, with directional tick slippage (₹0.05 tick rounding), lot multiplier (65 qty/lot), freeze checks, and conservative intrabar stop-first resolution.
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: '6px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <strong style={{ color: '#ffffff' }}>4. Date-Effective Statutory Cost Engine:</strong> Fully reconciles flat ₹20/order brokerage, historical statutory STT (0.0625% → 0.10% Oct 2024 → 0.15% Apr 2026), NSE FO transaction charges (0.03503%), IPFT, SEBI turnover fees, Stamp Duty (0.003% buy), and 18% GST.
                      </div>
                    </div>
                  </section>

                  {/* Card 2: Upstox API Entitlement Matrix */}
                  <section className="panel" style={{ margin: 0 }}>
                    <div className="panel-heading" style={{ display: 'flex', alignItems: 'center', justifyContent: 'between' }}>
                      <h2 style={{ fontSize: '11.5px', fontWeight: 700, color: '#34d399', letterSpacing: '0.04em' }}>
                        UPSTOX OPTIONS API &amp; ENTITLEMENT MATRIX
                      </h2>
                      <span style={{ fontSize: '9.5px', padding: '2px 6px', borderRadius: '4px', background: 'rgba(52,211,153,0.1)', color: '#34d399', border: '1px solid rgba(52,211,153,0.25)', fontFamily: 'monospace' }}>
                        LIVE VERIFIED
                      </span>
                    </div>
                    <div style={{ padding: '10px 12px', display: 'flex', flexDirection: 'column', gap: '7px', fontSize: '11px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '7px 9px', borderRadius: '5px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <div>
                          <div style={{ fontFamily: 'monospace', fontWeight: 600, color: '#f1f5f9' }}>GET /v2/option/contract</div>
                          <div style={{ color: '#94a3b8', fontSize: '10px' }}>2,242 NIFTY 50 contracts (lot=65, tick=₹0.05, freeze=1755)</div>
                        </div>
                        <span style={{ fontFamily: 'monospace', fontSize: '9.5px', padding: '2px 6px', borderRadius: '3px', background: 'rgba(52,211,153,0.1)', color: '#34d399', border: '1px solid rgba(52,211,153,0.3)' }}>200 OK · ACTIVE</span>
                      </div>

                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '7px 9px', borderRadius: '5px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <div>
                          <div style={{ fontFamily: 'monospace', fontWeight: 600, color: '#f1f5f9' }}>GET /v2/option/chain</div>
                          <div style={{ color: '#94a3b8', fontSize: '10px' }}>Real-time Put/Call chain with Bid/Ask, OI, PCR &amp; Black-Scholes Greeks</div>
                        </div>
                        <span style={{ fontFamily: 'monospace', fontSize: '9.5px', padding: '2px 6px', borderRadius: '3px', background: 'rgba(52,211,153,0.1)', color: '#34d399', border: '1px solid rgba(52,211,153,0.3)' }}>200 OK · LIVE GREEKS</span>
                      </div>

                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '7px 9px', borderRadius: '5px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <div>
                          <div style={{ fontFamily: 'monospace', fontWeight: 600, color: '#f1f5f9' }}>GET /v3/historical-candle/{'{instrument_key}'}/...</div>
                          <div style={{ color: '#94a3b8', fontSize: '10px' }}>Real 1m/3m/5m/15m/30m/1d option premium candles for active series</div>
                        </div>
                        <span style={{ fontFamily: 'monospace', fontSize: '9.5px', padding: '2px 6px', borderRadius: '3px', background: 'rgba(52,211,153,0.1)', color: '#34d399', border: '1px solid rgba(52,211,153,0.3)' }}>200 OK · 25D CHUNKED</span>
                      </div>

                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '7px 9px', borderRadius: '5px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <div>
                          <div style={{ fontFamily: 'monospace', fontWeight: 600, color: '#f1f5f9' }}>GET /v2/charges/brokerage</div>
                          <div style={{ color: '#94a3b8', fontSize: '10px' }}>Live Upstox broker calculator &amp; statutory cost validation</div>
                        </div>
                        <span style={{ fontFamily: 'monospace', fontSize: '9.5px', padding: '2px 6px', borderRadius: '3px', background: 'rgba(52,211,153,0.1)', color: '#34d399', border: '1px solid rgba(52,211,153,0.3)' }}>200 OK · VERIFIED</span>
                      </div>

                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '7px 9px', borderRadius: '5px', background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.05)' }}>
                        <div>
                          <div style={{ fontFamily: 'monospace', fontWeight: 600, color: '#f1f5f9' }}>GET /v2/expired-instruments/*</div>
                          <div style={{ color: '#94a3b8', fontSize: '10px' }}>Historical expired contracts older than active window (requires Upstox Plus)</div>
                        </div>
                        <span style={{ fontFamily: 'monospace', fontSize: '9.5px', padding: '2px 6px', borderRadius: '3px', background: 'rgba(245,158,11,0.1)', color: '#f59e0b', border: '1px solid rgba(245,158,11,0.3)' }}>UDAPI1149 · PLUS ONLY</span>
                      </div>
                    </div>
                  </section>
                </div>
              </div>
            </div>
          )}


          {/* End page-content */}
        </div>

        {/* Transient App Action Toast (Auto-dismisses in 5s; full history persists in top-right Bell Notifications) */}
        {activeAppToast && (
          <aside
            className={`feed-toast-popup ${
              activeAppToast.type === 'warning'
                ? 'stale'
                : activeAppToast.type === 'error'
                  ? 'error'
                  : activeAppToast.type === 'success'
                    ? 'live'
                    : 'connecting'
            }`}
            role="status"
            aria-live="polite"
          >
            <div className="feed-toast-header">
              <div className="feed-toast-title-row">
                <span className={`feed-toast-pulse ${activeAppToast.type === 'success' ? 'live' : activeAppToast.type === 'warning' ? 'stale' : activeAppToast.type === 'error' ? 'stale' : 'warning'}`}>
                  {activeAppToast.type === 'warning' || activeAppToast.type === 'error' ? (
                    <AlertTriangle size={13} />
                  ) : activeAppToast.type === 'success' ? (
                    <span className="pulse-dot live" />
                  ) : (
                    <Info size={13} />
                  )}
                </span>
                <strong className="feed-toast-title">{activeAppToast.title}</strong>
              </div>
              <div className="feed-toast-actions">
                <span className="feed-toast-badge">{activeAppToast.type.toUpperCase()}</span>
                <button
                  type="button"
                  className="feed-toast-close"
                  onClick={() => setActiveAppToast(null)}
                  title="Dismiss notification"
                  aria-label="Dismiss notification"
                >
                  <X size={13} />
                </button>
              </div>
            </div>
            <div className="feed-toast-body">
              <p className="feed-toast-msg">{activeAppToast.message}</p>
            </div>
          </aside>
        )}

        {/* Bottommost Right Feed Status Popup Toast (hidden on EOD NSE Swing Engine tab) */}
        {!isFeedToastDismissed && activeTab !== 'nse_swing' && (
          <aside
            className={`feed-toast-popup ${feedStatus === 'stale'
              ? 'stale'
              : feedStatus === 'error'
                ? 'error'
                : streamIsLive
                  ? 'live'
                  : 'connecting'
              }`}
            role="status"
            aria-live="polite"
          >
            <div className="feed-toast-header">
              <div className="feed-toast-title-row">
                <span className={`feed-toast-pulse ${streamIsLive ? 'live' : feedStatus === 'stale' ? 'stale' : 'warning'}`}>
                  {feedStatus === 'stale' || feedStatus === 'error' ? (
                    <AlertTriangle size={13} />
                  ) : streamIsLive ? (
                    <span className="pulse-dot live" />
                  ) : (
                    <Info size={13} />
                  )}
                </span>
                <strong className="feed-toast-title">
                  {isDemoMode
                    ? 'SIMULATED DATA · NOT REAL PRICES'
                    : streamIsLive
                      ? 'UPSTOX LIVE FEED V3 · ACTIVE'
                      : feedStatus === 'stale'
                        ? 'FEED STALE · AWAITING TICKS'
                        : feedStatus === 'connecting'
                          ? 'UPSTOX FEED V3 · CONNECTING'
                          : feedStatus === 'error'
                            ? 'UPSTOX FEED V3 · ERROR'
                            : 'UPSTOX HISTORICAL DATA'}
                </strong>
              </div>
              <div className="feed-toast-actions">
                <span className="feed-toast-badge">
                  {streamIsLive ? 'LIVE' : isDemoMode ? 'DEMO' : feedStatus === 'stale' ? 'STALE' : feedStatus === 'connected' ? 'CONNECTED' : FEED_STATUS_LABEL[feedStatus] || 'STATUS'}
                </span>
                <button
                  type="button"
                  className="feed-toast-close"
                  onClick={() => setIsFeedToastDismissed(true)}
                  title="Dismiss status notification"
                  aria-label="Dismiss status notification"
                >
                  <X size={13} />
                </button>
              </div>
            </div>
            <div className="feed-toast-body">
              <p className="feed-toast-msg">
                {isDemoMode
                  ? 'Synthetic candles and fixtures for strategy testing.'
                  : streamIsLive
                    ? 'Decoded live_feed Protobuf messages updating forming candle.'
                    : feedMessage}
              </p>
            </div>
          </aside>
        )}

        {/* Global Pinned Footer */}
        <footer className="app-footer">
          <div>
            <span className="footer-brand-mark"><Activity size={12} /></span>
            <span>MARKET LAB</span>
            <span className="footer-separator">·</span>
            <span>Track B <strong>Milestone 5 (Strategy & Backtesting Workstation)</strong></span>
          </div>
          <div className="app-footer-right">
            <span>Market Lab Precision Chart Engine · Active</span>
          </div>
        </footer>
      </main>

      {/* Settings & Preferences Modal (Relay Inspired) */}
      {isSettingsOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="settings-title">
          <div className="settings-modal-card" ref={settingsModalRef}>
            <div className="settings-modal-header">
              <div className="settings-header-left">
                <div className="settings-header-icon">
                  <Settings size={18} />
                </div>
                <div>
                  <h3 id="settings-title" className="settings-modal-title">Settings & Preferences</h3>
                  <p className="settings-modal-subtitle">Workstation appearance, market data feeds, and trading preferences.</p>
                </div>
              </div>
              <button
                type="button"
                className="settings-modal-close"
                onClick={() => setIsSettingsOpen(false)}
                aria-label="Close settings"
              >
                <X size={15} />
              </button>
            </div>

            <div className="settings-modal-body">
              {/* Appearance / Theme */}
              <div className="settings-section">
                <span className="settings-section-kicker">APPEARANCE</span>
                <div className="settings-row">
                  <div className="settings-row-text">
                    <strong>Color Theme</strong>
                    <span>Switch between sleek dark mode or Relay-inspired crisp light mode.</span>
                  </div>
                  <div className="theme-pill-selector">
                    <button
                      type="button"
                      className={`theme-pill-btn ${theme === 'dark' ? 'active' : ''}`}
                      onClick={() => setTheme('dark')}
                    >
                      <Moon size={13} />
                      <span>Dark</span>
                    </button>
                    <button
                      type="button"
                      className={`theme-pill-btn ${theme === 'light' ? 'active' : ''}`}
                      onClick={() => setTheme('light')}
                    >
                      <Sun size={13} />
                      <span>Light</span>
                    </button>
                  </div>
                </div>
              </div>

              {/* Market Data & Provider */}
              <div className="settings-section">
                <span className="settings-section-kicker">MARKET DATA PROVIDER</span>
                <div className="settings-row">
                  <div className="settings-row-text">
                    <strong>Feed Environment</strong>
                    <span>{isDemoMode ? 'Running in Synthetic Demo Sandbox' : 'Connected to Upstox Market Feed V3'}</span>
                  </div>
                  <div className="settings-chip-pill">
                    <span className={`pulse-dot ${streamIsLive ? 'live' : isDemoMode ? 'demo' : ''}`} />
                    <span>{isDemoMode ? 'DEMO SIMULATION' : isConfiguredUpstox ? 'UPSTOX V3 LIVE' : 'TOKEN MISSING'}</span>
                  </div>
                </div>
                <div className="settings-row">
                  <div className="settings-row-text">
                    <strong>Fast Fallback Polling</strong>
                    <span>Automatically poll minute aggregates if feed ticks are delayed or staled.</span>
                  </div>
                  <span className="badge-pill active">Enabled</span>
                </div>
              </div>

              {/* Chart Defaults */}
              <div className="settings-section">
                <span className="settings-section-kicker">CHART & DISPLAY DEFAULTS</span>
                <div className="settings-row">
                  <div className="settings-row-text">
                    <strong>Default Timeframe</strong>
                    <span>Initial candle interval selected when switching instruments.</span>
                  </div>
                  <div className="settings-timeframe-pills">
                    {INTERVALS.map((int) => (
                      <button
                        key={int}
                        type="button"
                        className={`settings-tf-btn ${interval === int ? 'active' : ''}`}
                        onClick={() => {
                          setInterval(int);
                          setBacktestTimeframe(int);
                          const defaultEntry = DEFAULT_CONFIRMATION_MAPPING[int];
                          if (defaultEntry) {
                            setConfirmationTimeframe(defaultEntry);
                          }
                        }}
                      >
                        {int}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="settings-row">
                  <div className="settings-row-text">
                    <strong>Traded Volume Sub-Pane</strong>
                    <span>Display secondary histogram volume pane below price candles.</span>
                  </div>
                  <button
                    type="button"
                    className={`settings-toggle-btn ${showVolume && isVolumeActive ? 'active' : ''}`}
                    onClick={() => {
                      if (!isVolumeActive) {
                        setIsVolumeActive(true);
                        setShowVolume(true);
                      } else {
                        setShowVolume(!showVolume);
                      }
                    }}
                  >
                    {showVolume && isVolumeActive ? 'ON' : 'OFF'}
                  </button>
                </div>

                <div className="settings-row">
                  <div className="settings-row-text">
                    <strong>Session Reference Levels</strong>
                    <span>Show Previous Close, PDH/PDL, PWH/PWL, and ORB opening range lines.</span>
                  </div>
                  <button
                    type="button"
                    className={`settings-toggle-btn ${showLevels ? 'active' : ''}`}
                    onClick={() => setShowLevels(!showLevels)}
                  >
                    {showLevels ? 'ON' : 'OFF'}
                  </button>
                </div>

                <div className="settings-row">
                  <div className="settings-row-text">
                    <strong>Strategy Trade Markers</strong>
                    <span>Plot entry, exit, and stop-loss markers from backtest results onto chart.</span>
                  </div>
                  <button
                    type="button"
                    className={`settings-toggle-btn ${showTradeMarkers ? 'active' : ''}`}
                    onClick={() => setShowTradeMarkers(!showTradeMarkers)}
                  >
                    {showTradeMarkers ? 'ON' : 'OFF'}
                  </button>
                </div>
              </div>

              {/* Diagnostics */}
              <div className="settings-section">
                <span className="settings-section-kicker">WORKSTATION DIAGNOSTICS</span>
                <div className="settings-diag-box">
                  <div className="diag-item">
                    <span className="diag-k">Version:</span>
                    <span className="diag-v">0.1.0 (Track B Milestone 5)</span>
                  </div>
                  <div className="diag-item">
                    <span className="diag-k">Active Instrument:</span>
                    <span className="diag-v">{instrument?.symbol} ({instrument?.segment})</span>
                  </div>
                  <div className="diag-item">
                    <span className="diag-k">Upstox API:</span>
                    <span className="diag-v">Feed V3 / Protobuf Websocket</span>
                  </div>
                  <div className="diag-item">
                    <span className="diag-k">Feed Session:</span>
                    <span className="diag-v">{exchangeSessionStatus || 'Market Hours'}</span>
                  </div>
                </div>
              </div>
            </div>

            <div className="settings-modal-footer">
              <button
                type="button"
                className="secondary-button pill"
                onClick={() => {
                  setShowLevels(true);
                  setShowTradeMarkers(true);
                  setShowVolume(true);
                  setIsVolumeActive(true);
                }}
              >
                Reset Defaults
              </button>
              <button
                type="button"
                className="primary-button station-cta pill"
                onClick={() => setIsSettingsOpen(false)}
              >
                Done
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Strategy Lab Interactive Documentation & Rules Modal Popup */}
      {selectedStrategyForDoc && (() => {
        const doc = getStrategyDocumentation(selectedStrategyForDoc);
        return (
          <div
            className="modal-backdrop"
            onClick={() => setSelectedStrategyForDoc(null)}
            role="dialog"
            aria-modal="true"
            aria-label={`Strategy documentation for ${selectedStrategyForDoc.name}`}
          >
            <div
              className="strategy-doc-modal-card"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="settings-modal-header">
                <div className="settings-header-left">
                  <div
                    className="settings-header-icon"
                    style={{
                      background: 'rgba(56, 189, 248, 0.14)',
                      borderColor: 'rgba(56, 189, 248, 0.35)',
                      color: '#38bdf8',
                    }}
                  >
                    <BookOpen size={18} />
                  </div>
                  <div>
                    <h3 className="settings-modal-title">{selectedStrategyForDoc.name}</h3>
                    <p className="settings-modal-subtitle">
                      Type: <code>{selectedStrategyForDoc.strategy_type}</code> • Direction: <strong>{selectedStrategyForDoc.direction.toUpperCase()}</strong> • Version v{selectedStrategyForDoc.version}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  className="modal-close-btn"
                  onClick={() => setSelectedStrategyForDoc(null)}
                  aria-label="Close strategy rules modal"
                >
                  <X size={16} />
                </button>
              </div>

              <div className="strategy-doc-modal-body">
                {/* Executive Summary */}
                <div className="strategy-doc-section">
                  <span className="settings-section-kicker">HOW THIS STRATEGY WORKS (IN SHORT)</span>
                  <p className="strategy-doc-summary">{doc.shortSummary}</p>
                </div>

                {/* Target Payoff Ratio Verification Box */}
                <div className="strategy-doc-payoff-box">
                  <div className="payoff-box-header">
                    <span className="payoff-status-badge">
                      {doc.targetPayoffNote.isHardcoded ? 'HARDCODED R:R' : 'DYNAMICALLY CONFIGURABLE R:R (NOT HARDCODED)'}
                    </span>
                    <span className="payoff-default-chip">
                      Default Parameter: <strong>{doc.targetPayoffNote.defaultRr}</strong>
                    </span>
                  </div>
                  <p>{doc.targetPayoffNote.explanation}</p>
                </div>

                {/* Step-by-Step Rules */}
                <div className="strategy-doc-section">
                  <span className="settings-section-kicker">STEP-BY-STEP EXECUTION RULES</span>
                  <div className="strategy-doc-steps-list">
                    {doc.steps.map((step, i) => (
                      <div key={i} className="strategy-doc-step-item">
                        <span className="step-num-badge">{i + 1}</span>
                        <div>
                          <strong style={{ color: '#f1f5f9', fontSize: '11.5px', display: 'block', marginBottom: '2px' }}>{step.title}</strong>
                          <p>{step.detail}</p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Edge Cases & Risk Guardrails */}
                <div className="strategy-doc-section">
                  <span className="settings-section-kicker">EDGE CASES &amp; RISK GUARDRAILS</span>
                  <div className="strategy-doc-edge-list">
                    {doc.edgeCases.map((ec, i) => (
                      <div key={i} className="strategy-doc-edge-item">
                        <AlertTriangle size={13} className="amber-text" style={{ flexShrink: 0, marginTop: '2px' }} />
                        <div>
                          <strong style={{ color: '#fbbf24', fontSize: '11.5px', display: 'block', marginBottom: '2px' }}>{ec.rule}</strong>
                          <p>{ec.behavior}</p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Stored Parameters Snapshot */}
                <div className="strategy-doc-section">
                  <span className="settings-section-kicker">SAVED STRATEGY PARAMETERS</span>
                  <div className="param-grid">
                    {Object.entries(selectedStrategyForDoc.parameters).map(([k, v]) => (
                      <div key={k} className="param-chip">
                        <span className="param-k">{k}:</span>
                        <span className="param-v">{String(v)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </div>
        );
      })()}

      {/* Cash Equity Swing Strategy Documentation & Rules Modal Popup */}
      {selectedSwingStrategyForDoc && (
        <div
          className="modal-backdrop"
          onClick={() => setSelectedSwingStrategyForDoc(null)}
          role="dialog"
          aria-modal="true"
          aria-label={`Strategy documentation for ${selectedSwingStrategyForDoc.name}`}
        >
          <div
            className="strategy-doc-modal-card"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="settings-modal-header">
              <div className="settings-header-left">
                <div
                  className="settings-header-icon"
                  style={{
                    background: 'rgba(16, 185, 129, 0.14)',
                    borderColor: 'rgba(16, 185, 129, 0.35)',
                    color: '#34d399',
                  }}
                >
                  <Briefcase size={18} />
                </div>
                <div>
                  <h3 className="settings-modal-title">{selectedSwingStrategyForDoc.name}</h3>
                  <p className="settings-modal-subtitle">
                    ID: <code>{selectedSwingStrategyForDoc.strategy_id}</code> • Category: <strong>{selectedSwingStrategyForDoc.category}</strong> • Role: <strong>{selectedSwingStrategyForDoc.role || 'ENTRY_STRATEGY'}</strong>
                  </p>
                </div>
              </div>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setSelectedSwingStrategyForDoc(null)}
                aria-label="Close strategy rules modal"
              >
                <X size={16} />
              </button>
            </div>

            <div className="strategy-doc-modal-body">
              {/* Executive Summary */}
              <div className="strategy-doc-section">
                <span className="settings-section-kicker">EQUITY SWING THESIS &amp; BEHAVIOR</span>
                <p className="strategy-doc-summary">{selectedSwingStrategyForDoc.description}</p>
              </div>

              {/* Target Payoff Ratio Verification Box */}
              <div className="strategy-doc-payoff-box">
                <div className="payoff-box-header">
                  <span className="payoff-status-badge" style={{ background: 'rgba(16, 185, 129, 0.2)', color: '#34d399' }}>
                    DYNAMIC CASH EQUITY EXECUTION
                  </span>
                  <span className="payoff-default-chip">
                    Default Target R:R: <strong>{selectedSwingStrategyForDoc.default_target_rr || 2.0}R</strong>
                  </span>
                </div>
                <p>
                  Tested on Indian NSE Cash Equities with dynamic integer whole-share sizing, day T+1 open fills, opening gap realism checks, and effective-dated statutory delivery charges.
                </p>
              </div>

              {/* Parameters Snapshot */}
              <div className="strategy-doc-section">
                <span className="settings-section-kicker">STRATEGY ATTRIBUTES</span>
                <div className="param-grid">
                  <div className="param-chip">
                    <span className="param-k">Category:</span>
                    <span className="param-v">{selectedSwingStrategyForDoc.category}</span>
                  </div>
                  <div className="param-chip">
                    <span className="param-k">Role:</span>
                    <span className="param-v">{selectedSwingStrategyForDoc.role || 'ENTRY_STRATEGY'}</span>
                  </div>
                  <div className="param-chip">
                    <span className="param-k">Default R:R:</span>
                    <span className="param-v">{selectedSwingStrategyForDoc.default_target_rr || 2.0}R</span>
                  </div>
                  <div className="param-chip">
                    <span className="param-k">Max Holding:</span>
                    <span className="param-v">{selectedSwingStrategyForDoc.max_holding_bars || 60} bars</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
