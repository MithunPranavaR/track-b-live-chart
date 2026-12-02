import React from 'react';
import {
  TrendingUp,
  Wallet,
  PieChart,
  ShieldAlert,
  Sparkles,
  Search,
  Activity,
  Layers,
} from 'lucide-react';
import type { PaperPortfolioSummary, ScanResult, SwingSignal } from '../../types/swing';

interface SwingDashboardProps {
  portfolio: PaperPortfolioSummary | null;
  latestScan: ScanResult | null;
  onNavigateTab: (tab: string) => void;
  onSelectStock: (stock: { symbol: string; instrumentKey: string; companyName?: string }) => void;
  onClosePosition: (positionId: string, currentPrice: number) => void;
  onOpenPaperTrade: (signal: SwingSignal) => void;
}

export const SwingDashboard: React.FC<SwingDashboardProps> = ({
  portfolio,
  latestScan,
  onNavigateTab,
  onSelectStock,
  onClosePosition,
  onOpenPaperTrade,
}) => {
  const equity = portfolio?.total_equity || 1000000;
  const cash = portfolio?.cash || 1000000;
  const invested = portfolio?.invested_value || 0;
  const unrealized = portfolio?.unrealized_pnl || 0;
  const totalReturn = portfolio?.total_return_pct || 0;
  const winRate = portfolio?.win_rate || 0;
  const openPositions = portfolio?.open_positions || portfolio?.positions || [];

  const marketRegime = latestScan?.market_regime || 'BULLISH';
  const regimeDetails = latestScan?.market_regime_details;

  return (
    <div className="swing-dashboard-layout">
      {/* 1. Market Regime & Macro Status Bar */}
      <div className={`swing-regime-banner ${marketRegime.toLowerCase()}`}>
        <div className="regime-left">
          <div className="regime-icon">
            <Activity size={20} />
          </div>
          <div>
            <div className="regime-title">
              NIFTY 50 BENCHMARK REGIME: <span className="regime-tag">{marketRegime}</span>
            </div>
            <div className="regime-desc">
              {regimeDetails?.description ||
                'NIFTY 50 is trading in Stage 2 Uptrend (Close > SMA50 > SMA200). Breakout and momentum swing setups have institutional tailwind.'}
            </div>
          </div>
        </div>
        <div className="regime-actions">
          <button className="scan-now-btn" onClick={() => onNavigateTab('scanner')}>
            <Search size={14} /> Run EOD Scanner
          </button>
        </div>
      </div>

      {/* 2. Top Portfolio Metrics KPIs */}
      <div className="swing-kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">
            <Wallet size={14} /> Total Portfolio Equity
          </div>
          <div className="kpi-value">₹{Number(equity || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</div>
          <div className={`kpi-sub ${totalReturn >= 0 ? 'bull' : 'bear'}`}>
            {totalReturn >= 0 ? '+' : ''}
            {Number(totalReturn || 0).toFixed(2)}% Net Return
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <PieChart size={14} /> Available Cash
          </div>
          <div className="kpi-value">₹{Number(cash || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</div>
          <div className="kpi-sub muted">
            {((Number(cash || 0) / Math.max(1, Number(equity || 1))) * 100).toFixed(1)}% of Capital Unallocated
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <Layers size={14} /> Active Equity Exposure
          </div>
          <div className="kpi-value">₹{Number(invested || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</div>
          <div className="kpi-sub muted">
            {openPositions.length} Open Positions (Max 8)
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <TrendingUp size={14} /> Unrealized P&L
          </div>
          <div className={`kpi-value ${unrealized >= 0 ? 'bull' : 'bear'}`}>
            {unrealized >= 0 ? '+' : ''}₹{Number(unrealized || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
          <div className="kpi-sub muted">
            Win Rate: <span className="bull">{winRate.toFixed(1)}%</span> ({portfolio?.closed_trades_count || 0} closed)
          </div>
        </div>
      </div>

      {/* 3. Main Dashboard Content Grid */}
      <div className="swing-dashboard-sections">
        {/* Left Column: Active Holdings */}
        <div className="section-card active-holdings-card">
          <div className="section-header">
            <div className="title">
              <ShieldAlert size={16} /> Open Paper Holdings ({openPositions.length})
            </div>
            <button className="view-all-link" onClick={() => onNavigateTab('portfolio')}>
              Full Portfolio Ledger →
            </button>
          </div>

          {openPositions.length === 0 ? (
            <div className="empty-state">
              <p>No active swing positions open currently.</p>
              <button className="cta-btn" onClick={() => onNavigateTab('scanner')}>
                Discover Candidates in Stock Scanner
              </button>
            </div>
          ) : (
            <div className="table-responsive">
              <table className="swing-table">
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Shares</th>
                    <th>Entry</th>
                    <th>Current</th>
                    <th>Stop Loss</th>
                    <th>Target</th>
                    <th>Unrealized P&L</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {openPositions.map((pos) => (
                    <tr key={pos.position_id}>
                      <td className="symbol-cell font-mono">
                        <button
                          className="symbol-link-btn"
                          onClick={() =>
                            onSelectStock({
                              symbol: pos.symbol,
                              instrumentKey: pos.instrument_key,
                            })
                          }
                        >
                          {pos.symbol}
                        </button>
                      </td>
                      <td>{pos.quantity}</td>
                      <td>₹{pos.entry_price.toFixed(2)}</td>
                      <td className="font-semibold">₹{pos.current_price.toFixed(2)}</td>
                      <td className="stop-cell">₹{pos.stop_loss.toFixed(2)}</td>
                      <td className="target-cell">₹{pos.target_price.toFixed(2)}</td>
                      <td className={pos.unrealized_pnl >= 0 ? 'bull' : 'bear'}>
                        {pos.unrealized_pnl >= 0 ? '+' : ''}₹{pos.unrealized_pnl.toFixed(2)} (
                        {pos.unrealized_pnl_pct.toFixed(2)}%)
                      </td>
                      <td>
                        <button
                          className="exit-btn"
                          onClick={() => onClosePosition(pos.position_id, pos.current_price)}
                          title="Manual Exit"
                        >
                          Close
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Right Column: Today's Qualified Setups */}
        <div className="section-card signals-teaser-card">
          <div className="section-header">
            <div className="title">
              <Sparkles size={16} className="text-emerald-400" /> Top Ranked Swing Setups
            </div>
            <button className="view-all-link" onClick={() => onNavigateTab('scanner')}>
              Open Scanner ({latestScan?.qualified_count || 0}) →
            </button>
          </div>

          {(!latestScan || !latestScan.signals || latestScan.signals.length === 0) ? (
            <div className="empty-state">
              <p>No active signals loaded. Run the EOD scan to evaluate the market.</p>
              <button className="cta-btn" onClick={() => onNavigateTab('scanner')}>
                Run EOD Scan Now
              </button>
            </div>
          ) : (
            <div className="signals-list">
              {latestScan.signals.slice(0, 4).map((sig) => (
                <div key={sig.signal_id} className="signal-teaser-item">
                  <div className="teaser-top">
                    <div className="sym-info">
                      <span className="sym font-mono font-bold">{sig.symbol}</span>
                      <span className="strat-tag">{sig.setup_name}</span>
                    </div>
                    <div className="score-badge">
                      <span className="score-val">{sig.score.toFixed(0)}</span>
                      <span className="score-lbl">Score</span>
                    </div>
                  </div>
                  <div className="teaser-metrics">
                    <div>
                      <span className="lbl">Entry:</span> ₹{sig.entry_price.toFixed(2)}
                    </div>
                    <div>
                      <span className="lbl">Stop:</span> ₹{sig.stop_loss.toFixed(2)}
                    </div>
                    <div>
                      <span className="lbl">Target:</span> ₹{sig.target_price.toFixed(2)} ({sig.planned_rr}R)
                    </div>
                  </div>
                  <div className="teaser-actions">
                    <button
                      className="inspect-btn"
                      onClick={() =>
                        onSelectStock({
                          symbol: sig.symbol,
                          instrumentKey: sig.instrument_key,
                          companyName: sig.company_name,
                        })
                      }
                    >
                      Chart Deep Dive
                    </button>
                    <button className="trade-btn" onClick={() => onOpenPaperTrade(sig)}>
                      Paper Trade
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
