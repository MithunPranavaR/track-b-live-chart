import React, { useEffect, useState } from 'react';
import {
  LayoutDashboard,
  Search,
  LineChart,
  PlaySquare,
  Briefcase,
  X,
  ShoppingBag,
} from 'lucide-react';
import {
  closePaperPosition,
  getSwingPortfolio,
  getSwingStrategies,
  getSwingUniverses,
  getSwingWatchlists,
  placePaperOrder,
  searchSwingInstruments,
} from '../../lib/swing-api';
import type {
  PaperPortfolioSummary,
  ScanResult,
  StockInstrument,
  SwingSignal,
  SwingStrategy,
  SwingUniverse,
  SwingWatchlist,
} from '../../types/swing';
import { SwingBacktestCockpit } from './SwingBacktestCockpit';
import { SwingChart } from './SwingChart';
import { SwingDashboard } from './SwingDashboard';
import { SwingPaperPortfolio } from './SwingPaperPortfolio';
import { SwingScanner } from './SwingScanner';

export const SwingWorkspace: React.FC = () => {
  const [activeTab, setActiveTab] = useState<'dashboard' | 'scanner' | 'chart' | 'backtester' | 'portfolio'>('dashboard');

  // Metadata
  const [universes, setUniverses] = useState<SwingUniverse[]>([]);
  const [watchlists, setWatchlists] = useState<SwingWatchlist[]>([]);
  const [strategies, setStrategies] = useState<SwingStrategy[]>([]);
  const [portfolio, setPortfolio] = useState<PaperPortfolioSummary | null>(null);
  const [latestScan, setLatestScan] = useState<ScanResult | null>(null);

  // Selected Stock for Chart Deep Dive
  const [selectedStock, setSelectedStock] = useState<{
    symbol: string;
    instrumentKey: string;
    companyName?: string;
  }>({
    symbol: 'RELIANCE',
    instrumentKey: 'NSE_EQ|INE002A01018',
    companyName: 'Reliance Industries Limited',
  });

  // Stock Search in header
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<StockInstrument[]>([]);
  const [showSearchDropdown, setShowSearchDropdown] = useState(false);

  // Paper Trade Modal
  const [paperTradeModal, setPaperTradeModal] = useState<{
    open: boolean;
    symbol: string;
    instrumentKey: string;
    price: number;
    stopLoss: number;
    targetPrice: number;
    strategyId: string;
    quantity: number;
  }>({
    open: false,
    symbol: '',
    instrumentKey: '',
    price: 0,
    stopLoss: 0,
    targetPrice: 0,
    strategyId: 'MANUAL',
    quantity: 10,
  });

  const loadInitialData = async () => {
    try {
      const [uRes, wRes, sRes, pRes] = await Promise.all([
        getSwingUniverses(),
        getSwingWatchlists(),
        getSwingStrategies(),
        getSwingPortfolio(),
      ]);
      setUniverses(uRes);
      setWatchlists(wRes);
      setStrategies(sRes);
      setPortfolio(pRes);
    } catch (err) {
      console.error('Failed to load swing workspace data:', err);
    }
  };

  useEffect(() => {
    loadInitialData();
  }, []);

  // Search Debounce
  useEffect(() => {
    if (!searchQuery.trim()) {
      setSearchResults([]);
      setShowSearchDropdown(false);
      return;
    }
    const timer = setTimeout(async () => {
      try {
        const res = await searchSwingInstruments(searchQuery, 10);
        setSearchResults(res);
        setShowSearchDropdown(true);
      } catch {
        // ignore
      }
    }, 200);
    return () => clearTimeout(timer);
  }, [searchQuery]);

  const handleSelectSearchResult = (stock: StockInstrument) => {
    setSelectedStock({
      symbol: stock.symbol,
      instrumentKey: stock.instrument_key,
      companyName: stock.company_name,
    });
    setSearchQuery('');
    setShowSearchDropdown(false);
    setActiveTab('chart');
  };

  const handleStockSelection = (stock: { symbol: string; instrumentKey: string; companyName?: string }) => {
    setSelectedStock(stock);
    setActiveTab('chart');
  };

  const handleOpenPaperTradeFromSignal = (sig: SwingSignal) => {
    // Sizing suggestion: risk ₹5000 / risk per share
    const riskPerShare = Math.max(1, sig.entry_price - sig.stop_loss);
    const suggestedQty = Math.max(1, Math.floor(5000 / riskPerShare));

    setPaperTradeModal({
      open: true,
      symbol: sig.symbol,
      instrumentKey: sig.instrument_key,
      price: sig.entry_price,
      stopLoss: sig.stop_loss,
      targetPrice: sig.target_price,
      strategyId: sig.strategy_id,
      quantity: suggestedQty,
    });
  };

  const handleOpenPaperTradeGeneric = (stock: { symbol: string; instrumentKey: string; price: number }) => {
    setPaperTradeModal({
      open: true,
      symbol: stock.symbol,
      instrumentKey: stock.instrumentKey,
      price: stock.price,
      stopLoss: Number((stock.price * 0.95).toFixed(2)),
      targetPrice: Number((stock.price * 1.10).toFixed(2)),
      strategyId: 'MANUAL',
      quantity: 10,
    });
  };

  const handleExecutePaperTrade = async () => {
    try {
      await placePaperOrder({
        symbol: paperTradeModal.symbol,
        instrument_key: paperTradeModal.instrumentKey,
        action: 'BUY',
        quantity: paperTradeModal.quantity,
        requested_price: paperTradeModal.price,
        stop_loss: paperTradeModal.stopLoss,
        target_price: paperTradeModal.targetPrice,
        strategy_id: paperTradeModal.strategyId,
      });
      setPaperTradeModal((prev) => ({ ...prev, open: false }));
      // Reload portfolio
      const p = await getSwingPortfolio();
      setPortfolio(p);
      setActiveTab('portfolio');
    } catch (err: any) {
      alert(`Paper trade error: ${err?.message || 'Failed'}`);
    }
  };

  const handleClosePositionQuick = async (positionId: string, currentPrice: number) => {
    try {
      await closePaperPosition(positionId, currentPrice, 'QUICK_DASHBOARD_EXIT');
      const p = await getSwingPortfolio();
      setPortfolio(p);
    } catch (err: any) {
      alert(`Exit error: ${err?.message || 'Failed'}`);
    }
  };

  return (
    <div className="swing-workspace-root">
      {/* 1. Swing Trading Navigation & Search Header */}
      <div className="swing-nav-header">
        <div className="nav-tabs">
          <button
            className={`nav-tab-btn ${activeTab === 'dashboard' ? 'active' : ''}`}
            onClick={() => setActiveTab('dashboard')}
          >
            <LayoutDashboard size={15} /> Dashboard & Overview
          </button>
          <button
            className={`nav-tab-btn ${activeTab === 'scanner' ? 'active' : ''}`}
            onClick={() => setActiveTab('scanner')}
          >
            <Search size={15} /> Opportunity Scanner
            {latestScan && (latestScan.qualified_count || 0) > 0 && (
              <span className="tab-counter-badge">{latestScan.qualified_count}</span>
            )}
          </button>
          <button
            className={`nav-tab-btn ${activeTab === 'chart' ? 'active' : ''}`}
            onClick={() => setActiveTab('chart')}
          >
            <LineChart size={15} /> Stock Chart ({selectedStock.symbol})
          </button>
          <button
            className={`nav-tab-btn ${activeTab === 'backtester' ? 'active' : ''}`}
            onClick={() => setActiveTab('backtester')}
          >
            <PlaySquare size={15} /> Portfolio Backtester
          </button>
          <button
            className={`nav-tab-btn ${activeTab === 'portfolio' ? 'active' : ''}`}
            onClick={() => setActiveTab('portfolio')}
          >
            <Briefcase size={15} /> Paper Portfolio
            {portfolio && ((portfolio.open_positions?.length || portfolio.positions?.length || 0) > 0) && (
              <span className="tab-counter-badge">
                {portfolio.open_positions?.length || portfolio.positions?.length || 0}
              </span>
            )}
          </button>
        </div>

        {/* Global Stock Search */}
        <div className="search-box-wrapper">
          <div className="search-input-box">
            <Search size={14} className="text-slate-400" />
            <input
              type="text"
              placeholder="Search NSE Equities (e.g. INFY, RELIANCE, TATA)..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="swing-search-input"
            />
            {searchQuery && (
              <button className="clear-search-btn" onClick={() => setSearchQuery('')}>
                <X size={13} />
              </button>
            )}
          </div>

          {showSearchDropdown && searchResults.length > 0 && (
            <div className="search-dropdown-menu">
              {searchResults.map((s) => (
                <div
                  key={s.instrument_key}
                  className="search-item-row"
                  onClick={() => handleSelectSearchResult(s)}
                >
                  <div className="item-symbol font-mono font-bold text-cyan-400">{s.symbol}</div>
                  <div className="item-name text-xs text-slate-300">{s.company_name}</div>
                  <div className="item-sector text-xs text-slate-500">{s.market_cap_tier}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* 2. Workspace Body Rendering */}
      <div className="swing-workspace-body">
        {activeTab === 'dashboard' && (
          <SwingDashboard
            portfolio={portfolio}
            latestScan={latestScan}
            onNavigateTab={(t: any) => setActiveTab(t)}
            onSelectStock={handleStockSelection}
            onClosePosition={handleClosePositionQuick}
            onOpenPaperTrade={handleOpenPaperTradeFromSignal}
          />
        )}

        {activeTab === 'scanner' && (
          <SwingScanner
            universes={universes}
            watchlists={watchlists}
            strategies={strategies}
            latestScan={latestScan}
            onScanCompleted={(res) => setLatestScan(res)}
            onSelectStock={handleStockSelection}
            onOpenPaperTrade={handleOpenPaperTradeFromSignal}
          />
        )}

        {activeTab === 'chart' && (
          <SwingChart
            instrumentKey={selectedStock.instrumentKey}
            symbol={selectedStock.symbol}
            companyName={selectedStock.companyName}
            onOpenPaperTrade={handleOpenPaperTradeGeneric}
          />
        )}

        {activeTab === 'backtester' && (
          <SwingBacktestCockpit
            strategies={strategies}
            universes={universes}
            onSelectStock={handleStockSelection}
          />
        )}

        {activeTab === 'portfolio' && (
          <SwingPaperPortfolio
            portfolio={portfolio}
            onRefresh={async () => {
              const p = await getSwingPortfolio();
              setPortfolio(p);
            }}
            onSelectStock={handleStockSelection}
          />
        )}
      </div>

      {/* 3. Paper Trade Order Modal */}
      {paperTradeModal.open && (
        <div className="paper-modal-backdrop">
          <div className="paper-modal-card">
            <div className="modal-header">
              <div className="title flex items-center gap-2">
                <ShoppingBag size={18} className="text-emerald-400" />
                Place Simulated Cash Delivery Order
              </div>
              <button
                className="close-modal-btn"
                onClick={() => setPaperTradeModal((prev) => ({ ...prev, open: false }))}
              >
                <X size={16} />
              </button>
            </div>

            <div className="modal-body">
              <div className="stock-summary-banner">
                <span className="font-mono font-bold text-lg text-cyan-400">{paperTradeModal.symbol}</span>
                <span className="text-slate-400 text-xs">NSE Cash Delivery • Long-Only</span>
              </div>

              <div className="form-grid">
                <div className="form-item">
                  <label>Order Action</label>
                  <input type="text" value="BUY (Delivery)" disabled className="modal-input disabled" />
                </div>

                <div className="form-item">
                  <label>Quantity (Integer Shares)</label>
                  <input
                    type="number"
                    min={1}
                    value={paperTradeModal.quantity}
                    onChange={(e) =>
                      setPaperTradeModal((prev) => ({ ...prev, quantity: Math.max(1, Number(e.target.value)) }))
                    }
                    className="modal-input font-bold"
                  />
                </div>

                <div className="form-item">
                  <label>Entry Price (INR)</label>
                  <input
                    type="number"
                    step={0.1}
                    value={paperTradeModal.price}
                    onChange={(e) =>
                      setPaperTradeModal((prev) => ({ ...prev, price: Number(e.target.value) }))
                    }
                    className="modal-input"
                  />
                </div>

                <div className="form-item">
                  <label>Stop Loss (INR)</label>
                  <input
                    type="number"
                    step={0.1}
                    value={paperTradeModal.stopLoss}
                    onChange={(e) =>
                      setPaperTradeModal((prev) => ({ ...prev, stopLoss: Number(e.target.value) }))
                    }
                    className="modal-input border-red-500/50"
                  />
                </div>

                <div className="form-item">
                  <label>Target Price (INR)</label>
                  <input
                    type="number"
                    step={0.1}
                    value={paperTradeModal.targetPrice}
                    onChange={(e) =>
                      setPaperTradeModal((prev) => ({ ...prev, targetPrice: Number(e.target.value) }))
                    }
                    className="modal-input border-emerald-500/50"
                  />
                </div>

                <div className="form-item">
                  <label>Strategy Attribution</label>
                  <input
                    type="text"
                    value={paperTradeModal.strategyId}
                    disabled
                    className="modal-input disabled text-xs"
                  />
                </div>
              </div>

              {/* Cost & Capital Breakdown Preview */}
              <div className="order-cost-preview">
                <div className="preview-row">
                  <span>Gross Capital Required:</span>
                  <strong>₹{(paperTradeModal.quantity * paperTradeModal.price).toFixed(2)}</strong>
                </div>
                <div className="preview-row">
                  <span>Estimated Delivery Fees (STT, DP, GST):</span>
                  <span>~₹{(paperTradeModal.quantity * paperTradeModal.price * 0.0015 + 20).toFixed(2)}</span>
                </div>
                <div className="preview-row total">
                  <span>Total Capital Outlay:</span>
                  <span className="text-emerald-400 font-bold">
                    ₹{(paperTradeModal.quantity * paperTradeModal.price * 1.0015 + 20).toFixed(2)}
                  </span>
                </div>
              </div>
            </div>

            <div className="modal-footer">
              <button
                className="cancel-btn"
                onClick={() => setPaperTradeModal((prev) => ({ ...prev, open: false }))}
              >
                Cancel
              </button>
              <button className="confirm-btn" onClick={handleExecutePaperTrade}>
                Execute Paper Buy Order
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
