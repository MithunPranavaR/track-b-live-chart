import React, { useState } from 'react';
import {
  Shield,
  Edit2,
  History,
  FileText,
  Sliders,
  Play,
  CheckCircle,
  Coins,
} from 'lucide-react';
import {
  closePaperPosition,
  executeAllocation,
  previewAllocation,
  updatePortfolioConfig,
  updateTrailingStop,
} from '../../lib/swing-api';
import type {
  AllocationResult,
  PaperPortfolioSummary,
  PaperPosition,
  PortfolioConfig,
} from '../../types/swing';

interface SwingPaperPortfolioProps {
  portfolio: PaperPortfolioSummary | null;
  onRefresh: () => void;
  onSelectStock?: (stock: { symbol: string; instrumentKey: string }) => void;
}

export const SwingPaperPortfolio: React.FC<SwingPaperPortfolioProps> = ({
  portfolio,
  onRefresh,
  onSelectStock,
}) => {
  const [activeTab, setActiveTab] = useState<'positions' | 'orders' | 'journal' | 'allocator' | 'config'>('positions');
  const [editingStopId, setEditingStopId] = useState<string | null>(null);
  const [newStopPrice, setNewStopPrice] = useState<number>(0);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  // Portfolio Config State
  const initialConfig = portfolio?.config || {
    portfolio_name: 'Default Swing Portfolio',
    initial_capital: 500000,
    target_stock_count: 5,
    max_stock_count: 5,
    max_holding_sessions: 15,
    holding_period_mode: 'EARLIER_OF_BOTH' as const,
    risk_per_trade_pct: 0.005,
    max_single_stock_pct: 0.15,
    max_sector_pct: 0.30,
    max_aggregate_risk_pct: 0.03,
    max_adv_participation_pct: 0.01,
    max_stop_distance_pct: 0.08,
    broker_name: 'UPSTOX',
    auto_paper_execution: true,
    enabled_strategies: [],
  };

  const [configState, setConfigState] = useState<PortfolioConfig>(initialConfig);
  const [isSavingConfig, setIsSavingConfig] = useState(false);

  // Allocator Preview State
  const [allocationPreview, setAllocationPreview] = useState<AllocationResult | null>(null);
  const [isPreviewing, setIsPreviewing] = useState(false);
  const [isExecutingAlloc, setIsExecutingAlloc] = useState(false);

  const openPositions = portfolio?.open_positions || portfolio?.positions || [];
  const orders = portfolio?.recent_orders || portfolio?.orders || [];
  const journal = portfolio?.journal || [];

  const handleUpdateStop = async (positionId: string) => {
    setActionError(null);
    try {
      await updateTrailingStop(positionId, newStopPrice);
      setEditingStopId(null);
      setActionSuccess('Trailing stop updated successfully.');
      onRefresh();
    } catch (err: any) {
      setActionError(err?.message || 'Failed to update trailing stop');
    }
  };

  const handleClosePosition = async (pos: PaperPosition) => {
    if (!window.confirm(`Close ${pos.symbol} position (${pos.quantity} shares) at ₹${pos.current_price.toFixed(2)}?`)) {
      return;
    }
    setActionError(null);
    try {
      await closePaperPosition(pos.position_id, pos.current_price, 'MANUAL_DASHBOARD_EXIT');
      setActionSuccess(`Closed position in ${pos.symbol}. Net proceeds credited.`);
      onRefresh();
    } catch (err: any) {
      setActionError(err?.message || 'Failed to close position');
    }
  };

  const handleSaveConfig = async () => {
    setIsSavingConfig(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      await updatePortfolioConfig(configState);
      setActionSuccess('Portfolio configuration updated successfully.');
      onRefresh();
    } catch (err: any) {
      setActionError(err?.message || 'Failed to save portfolio configuration');
    } finally {
      setIsSavingConfig(false);
    }
  };

  const handlePreviewAllocation = async () => {
    setIsPreviewing(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      const res = await previewAllocation({});
      setAllocationPreview(res);
    } catch (err: any) {
      setActionError(err?.message || 'Failed to run allocator preview');
    } finally {
      setIsPreviewing(false);
    }
  };

  const handleExecuteAllocation = async () => {
    if (!allocationPreview || allocationPreview.selected_allocations.length === 0) return;
    setIsExecutingAlloc(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      const res = await executeAllocation({ allocations: allocationPreview.selected_allocations });
      setActionSuccess(`Successfully staged ${res.staged_count} Day T+1 paper buy orders!`);
      setAllocationPreview(null);
      setActiveTab('orders');
      onRefresh();
    } catch (err: any) {
      setActionError(err?.message || 'Failed to execute allocator orders');
    } finally {
      setIsExecutingAlloc(false);
    }
  };

  return (
    <div className="swing-paper-portfolio-view">
      {/* 1. Portfolio Header Stats */}
      <div className="swing-kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Total Portfolio Equity</div>
          <div className="kpi-value text-cyan-400">
            ₹{Number(portfolio?.total_equity ?? configState.initial_capital ?? 1000000).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
          <div className="kpi-sub muted">Target Holdings: {configState.target_stock_count} Stocks</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Available Unreserved Cash</div>
          <div className="kpi-value text-emerald-400">
            ₹{Number(portfolio?.cash ?? configState.initial_capital ?? 1000000).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
          <div className="kpi-sub muted">
            {portfolio?.reserved_cash ? `Reserved: ₹${Number(portfolio.reserved_cash).toLocaleString('en-IN')}` : 'Ready for New Deployments'}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Invested Holdings Value</div>
          <div className="kpi-value text-amber-400">
            ₹{Number(portfolio?.invested_value ?? 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
          <div className="kpi-sub muted">{openPositions.length} / {configState.max_stock_count} Active Slots</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Realized Closed P&L</div>
          <div className={`kpi-value ${Number(portfolio?.total_pnl ?? 0) >= 0 ? 'bull' : 'bear'}`}>
            {Number(portfolio?.total_pnl ?? 0) >= 0 ? '+' : ''}₹
            {Number(portfolio?.total_pnl ?? 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
          <div className="kpi-sub muted">
            Win Rate: {Number(portfolio?.win_rate ?? 0).toFixed(1)}% ({journal.length} trades closed)
          </div>
        </div>
      </div>

      {actionError && <div className="scanner-error mb-4 p-3 rounded bg-red-900/30 text-red-300 border border-red-700">{actionError}</div>}
      {actionSuccess && <div className="scanner-success mb-4 p-3 rounded bg-emerald-900/30 text-emerald-300 border border-emerald-700">{actionSuccess}</div>}

      {/* 2. Sub-Navigation Tabs */}
      <div className="portfolio-subtabs-bar">
        <div className="tab-buttons">
          <button
            className={`tab-btn ${activeTab === 'positions' ? 'active' : ''}`}
            onClick={() => setActiveTab('positions')}
          >
            <Shield size={14} /> Open Positions ({openPositions.length})
          </button>
          <button
            className={`tab-btn ${activeTab === 'allocator' ? 'active' : ''}`}
            onClick={() => setActiveTab('allocator')}
          >
            <Coins size={14} /> Capital Allocator
          </button>
          <button
            className={`tab-btn ${activeTab === 'orders' ? 'active' : ''}`}
            onClick={() => setActiveTab('orders')}
          >
            <History size={14} /> Order Activity ({orders.length})
          </button>
          <button
            className={`tab-btn ${activeTab === 'journal' ? 'active' : ''}`}
            onClick={() => setActiveTab('journal')}
          >
            <FileText size={14} /> Trade Journal ({journal.length})
          </button>
          <button
            className={`tab-btn ${activeTab === 'config' ? 'active' : ''}`}
            onClick={() => setActiveTab('config')}
          >
            <Sliders size={14} /> Portfolio Settings
          </button>
        </div>
      </div>

      {/* 3. Tab Content */}
      <div className="portfolio-content-card">
        {/* Open Positions Tab */}
        {activeTab === 'positions' && (
          openPositions.length === 0 ? (
            <div className="empty-state py-12 text-center">
              <p className="text-slate-300 font-medium">No open positions in paper trading portfolio.</p>
              <p className="text-xs text-slate-500 mt-1">Capital remains 100% safely in unreserved cash. Run the Capital Allocator or Scanner to deploy capital.</p>
            </div>
          ) : (
            <div className="table-responsive">
              <table className="swing-table w-full">
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Sector</th>
                    <th>Strategy</th>
                    <th>Shares</th>
                    <th>Entry Price</th>
                    <th>Current Price</th>
                    <th>Invested Value</th>
                    <th>Stop Loss</th>
                    <th>Target Price</th>
                    <th>Unrealized P&L</th>
                    <th>Sessions</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {openPositions.map((pos) => (
                    <tr key={pos.position_id}>
                      <td className="symbol-cell font-mono font-bold text-cyan-400">
                        {onSelectStock ? (
                          <button
                            className="symbol-link-btn hover:underline"
                            onClick={() =>
                              onSelectStock({
                                symbol: pos.symbol,
                                instrumentKey: pos.instrument_key,
                              })
                            }
                          >
                            {pos.symbol}
                          </button>
                        ) : (
                          pos.symbol
                        )}
                      </td>
                      <td>
                        <span className="px-2 py-0.5 rounded text-xs bg-slate-800 text-slate-300">
                          {pos.sector || 'UNCLASSIFIED'}
                        </span>
                      </td>
                      <td className="text-xs text-slate-400">{pos.strategy_id}</td>
                      <td className="font-semibold text-slate-200">{pos.quantity}</td>
                      <td>₹{Number(pos.entry_price ?? 0).toFixed(2)}</td>
                      <td className="font-semibold text-slate-100">₹{Number(pos.current_price ?? 0).toFixed(2)}</td>
                      <td>₹{(Number(pos.current_price ?? 0) * Number(pos.quantity ?? 1)).toFixed(2)}</td>

                      {/* Stop loss with edit */}
                      <td>
                        {editingStopId === pos.position_id ? (
                          <div className="inline-edit-box flex items-center gap-1">
                            <input
                              type="number"
                              value={newStopPrice}
                              onChange={(e) => setNewStopPrice(Number(e.target.value))}
                              className="edit-input w-20 px-1 py-0.5 rounded bg-slate-900 border border-cyan-500 text-xs"
                              step={0.5}
                            />
                            <button
                              className="save-btn px-1.5 py-0.5 text-xs bg-cyan-600 rounded text-white"
                              onClick={() => handleUpdateStop(pos.position_id)}
                            >
                              ✓
                            </button>
                            <button
                              className="cancel-btn px-1.5 py-0.5 text-xs bg-slate-700 rounded text-slate-300"
                              onClick={() => setEditingStopId(null)}
                            >
                              ✕
                            </button>
                          </div>
                        ) : (
                          <div className="flex items-center gap-1.5">
                            <span className="text-rose-400 font-medium">₹{Number(pos.stop_loss ?? 0).toFixed(2)}</span>
                            <button
                              className="edit-stop-btn text-slate-500 hover:text-slate-300"
                              onClick={() => {
                                setEditingStopId(pos.position_id);
                                setNewStopPrice(pos.stop_loss);
                              }}
                              title="Update Trailing Stop"
                            >
                              <Edit2 size={12} />
                            </button>
                          </div>
                        )}
                      </td>

                      <td className="target-cell text-emerald-400 font-medium">₹{Number(pos.target_price ?? 0).toFixed(2)}</td>

                      <td className={Number(pos.unrealized_pnl ?? 0) >= 0 ? 'bull font-bold text-emerald-400' : 'bear font-bold text-rose-400'}>
                        {Number(pos.unrealized_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(pos.unrealized_pnl ?? 0).toFixed(2)} (
                        {Number(pos.unrealized_pnl_pct ?? 0).toFixed(2)}%)
                      </td>
                      <td>
                        <span className="px-1.5 py-0.5 rounded text-xs bg-slate-800 text-slate-300">
                          {pos.holding_sessions || 0} / {pos.max_holding_sessions || 15} ses
                        </span>
                      </td>

                      <td>
                        <button
                          className="exit-btn px-2.5 py-1 text-xs rounded bg-rose-900/40 hover:bg-rose-900/70 border border-rose-700 text-rose-300"
                          onClick={() => handleClosePosition(pos)}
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
          )
        )}

        {/* Capital Allocator Tab */}
        {activeTab === 'allocator' && (
          <div className="allocator-view space-y-6">
            <div className="p-4 rounded-lg bg-slate-800/40 border border-slate-700/60 flex flex-wrap items-center justify-between gap-4">
              <div>
                <h4 className="text-sm font-semibold text-slate-200">Portfolio Capital Allocation Engine</h4>
                <p className="text-xs text-slate-400 mt-0.5">
                  Multi-constraint integer sizing: 0.5% risk budget, 15% single stock cap, 30% sector limit, and ADV liquidity.
                </p>
              </div>
              <button
                className="px-4 py-2 rounded bg-cyan-600 hover:bg-cyan-500 text-white font-medium text-xs flex items-center gap-2 transition"
                onClick={handlePreviewAllocation}
                disabled={isPreviewing}
              >
                <Play size={14} /> {isPreviewing ? 'Evaluating Signals...' : 'Run Allocator Preview'}
              </button>
            </div>

            {allocationPreview && (
              <div className="preview-results space-y-4">
                <div className="summary-banner p-3 rounded bg-cyan-950/40 border border-cyan-800/60 text-xs text-cyan-200">
                  {allocationPreview.summary_message}
                </div>

                {/* Selected Allocations */}
                <div>
                  <h5 className="text-xs font-bold uppercase tracking-wider text-slate-400 mb-2">
                    Approved Allocations ({allocationPreview.selected_allocations.length})
                  </h5>
                  {allocationPreview.selected_allocations.length === 0 ? (
                    <div className="p-4 text-xs text-slate-400 rounded bg-slate-800/20 text-center">
                      No candidate setups qualified for allocation. Capital preserved in cash.
                    </div>
                  ) : (
                    <div className="table-responsive">
                      <table className="swing-table w-full">
                        <thead>
                          <tr>
                            <th>Symbol</th>
                            <th>Sector</th>
                            <th>Strategy</th>
                            <th>Score</th>
                            <th>Shares</th>
                            <th>Entry</th>
                            <th>Stop Loss</th>
                            <th>Target</th>
                            <th>Required Capital</th>
                            <th>Risk (0.5%)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {allocationPreview.selected_allocations.map((a) => (
                            <tr key={a.allocation_id}>
                              <td className="font-mono font-bold text-cyan-400">{a.symbol}</td>
                              <td><span className="px-2 py-0.5 rounded text-xs bg-slate-800 text-slate-300">{a.sector}</span></td>
                              <td className="text-xs text-slate-400">{a.strategy_id}</td>
                              <td className="font-bold text-slate-200">{a.score.toFixed(1)}</td>
                              <td className="font-semibold text-emerald-400">{a.quantity}</td>
                              <td>₹{(a.entry_price ?? 0).toFixed(2)}</td>
                              <td className="text-rose-400">₹{(a.stop_loss ?? 0).toFixed(2)}</td>
                              <td className="text-emerald-400">₹{(a.target_price ?? 0).toFixed(2)}</td>
                              <td>₹{Number(a.capital_required ?? 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</td>
                              <td>₹{(a.risk_amount ?? 0).toFixed(2)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                {/* Rejected Allocations */}
                {allocationPreview.rejected_allocations.length > 0 && (
                  <div>
                    <h5 className="text-xs font-bold uppercase tracking-wider text-slate-400 mb-2">
                      Rejected Candidates ({allocationPreview.rejected_allocations.length})
                    </h5>
                    <div className="table-responsive">
                      <table className="swing-table w-full">
                        <thead>
                          <tr>
                            <th>Symbol</th>
                            <th>Strategy</th>
                            <th>Score</th>
                            <th>Binding Constraint</th>
                            <th>Constraint Details</th>
                          </tr>
                        </thead>
                        <tbody>
                          {allocationPreview.rejected_allocations.map((r, idx) => (
                            <tr key={idx}>
                              <td className="font-mono text-slate-300">{r.symbol}</td>
                              <td className="text-xs text-slate-400">{r.strategy_id}</td>
                              <td>{r.score.toFixed(1)}</td>
                              <td>
                                <span className="px-2 py-0.5 rounded text-xs bg-rose-950/50 border border-rose-800 text-rose-300">
                                  {r.binding_constraint}
                                </span>
                              </td>
                              <td className="text-xs text-slate-400">{r.details}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* Commit Action */}
                {allocationPreview.selected_allocations.length > 0 && (
                  <div className="pt-2 flex justify-end">
                    <button
                      className="px-5 py-2.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-medium text-xs flex items-center gap-2 shadow-lg transition"
                      onClick={handleExecuteAllocation}
                      disabled={isExecutingAlloc}
                    >
                      <CheckCircle size={15} />
                      {isExecutingAlloc ? 'Staging Orders...' : 'Stage Approved Buy Orders (Day T+1 Open)'}
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* Order Activity Tab */}
        {activeTab === 'orders' && (
          <div className="table-responsive">
            <table className="swing-table w-full">
              <thead>
                <tr>
                  <th>Order ID</th>
                  <th>Symbol</th>
                  <th>Action</th>
                  <th>Quantity</th>
                  <th>Requested</th>
                  <th>Filled</th>
                  <th>Status</th>
                  <th>Strategy</th>
                  <th>Created</th>
                  <th>Notes</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.order_id}>
                    <td className="font-mono text-xs text-slate-400">{o.order_id}</td>
                    <td className="symbol-cell font-mono font-bold text-slate-200">{o.symbol}</td>
                    <td>
                      <span className={`px-2 py-0.5 rounded text-xs font-semibold ${o.action === 'BUY' ? 'bg-emerald-950/60 text-emerald-400 border border-emerald-800' : 'bg-rose-950/60 text-rose-400 border border-rose-800'}`}>
                        {o.action}
                      </span>
                    </td>
                    <td className="font-medium text-slate-200">{o.quantity}</td>
                    <td>₹{o.requested_price.toFixed(2)}</td>
                    <td>{o.filled_price ? `₹${o.filled_price.toFixed(2)}` : '—'}</td>
                    <td>
                      <span className={`px-2 py-0.5 rounded text-xs ${o.status === 'FILLED' ? 'bg-emerald-900/40 text-emerald-300' : o.status === 'PENDING' ? 'bg-amber-900/40 text-amber-300' : 'bg-rose-900/40 text-rose-300'}`}>
                        {o.status}
                      </span>
                    </td>
                    <td className="text-xs text-slate-400">{o.strategy_id}</td>
                    <td className="text-xs text-slate-400">
                      {(() => {
                        if (!o.created_at) return '—';
                        try {
                          const ms = typeof o.created_at === 'number' ? (o.created_at > 1e12 ? o.created_at : o.created_at * 1000) : Date.parse(String(o.created_at));
                          if (isNaN(ms)) return String(o.created_at);
                          return new Date(ms).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
                        } catch {
                          return String(o.created_at);
                        }
                      })()}
                    </td>
                    <td className="text-xs text-slate-400">{o.notes || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Closed Trade Journal Tab */}
        {activeTab === 'journal' && (
          <div className="table-responsive">
            <table className="swing-table w-full">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Sector</th>
                  <th>Strategy</th>
                  <th>Shares</th>
                  <th>Entry</th>
                  <th>Exit</th>
                  <th>Holding</th>
                  <th>Gross P&L</th>
                  <th>Deducted Costs</th>
                  <th>Net P&L</th>
                  <th>Return %</th>
                  <th>Exit Reason</th>
                </tr>
              </thead>
              <tbody>
                {journal.map((j) => {
                  let badgeClass = 'bg-slate-800 text-slate-300';
                  if (j.exit_reason === 'TARGET_HIT') badgeClass = 'bg-emerald-950/60 text-emerald-300 border border-emerald-800';
                  else if (j.exit_reason === 'STOP_LOSS' || j.exit_reason === 'GAP_STOP_LOSS') badgeClass = 'bg-rose-950/60 text-rose-300 border border-rose-800';
                  else if (j.exit_reason === 'STRATEGY_EXIT') badgeClass = 'bg-amber-950/60 text-amber-300 border border-amber-800';
                  else if (j.exit_reason === 'TIME_EXIT') badgeClass = 'bg-cyan-950/60 text-cyan-300 border border-cyan-800';

                  return (
                    <tr key={j.journal_id}>
                      <td className="symbol-cell font-mono font-bold text-slate-200">{j.symbol}</td>
                      <td><span className="px-2 py-0.5 rounded text-xs bg-slate-800 text-slate-300">{j.sector || 'UNCLASSIFIED'}</span></td>
                      <td className="text-xs text-slate-400">{j.strategy_id}</td>
                      <td>{j.quantity}</td>
                      <td>₹{Number(j.entry_price ?? 0).toFixed(2)}</td>
                      <td>₹{Number(j.exit_price ?? 0).toFixed(2)}</td>
                      <td>{j.holding_sessions || j.days_held} ses</td>
                      <td>₹{Number(j.gross_pnl ?? 0).toFixed(2)}</td>
                      <td className="text-slate-400 text-xs">₹{Number(j.total_costs ?? 0).toFixed(2)}</td>
                      <td className={Number(j.net_pnl ?? 0) >= 0 ? 'bull font-bold text-emerald-400' : 'bear font-bold text-rose-400'}>
                        {Number(j.net_pnl ?? 0) >= 0 ? '+' : ''}₹{Number(j.net_pnl ?? 0).toFixed(2)}
                      </td>
                      <td className={Number(j.return_pct ?? 0) >= 0 ? 'bull text-emerald-400' : 'bear text-rose-400'}>
                        {Number(j.return_pct ?? 0) >= 0 ? '+' : ''}
                        {Number(j.return_pct ?? 0).toFixed(2)}%
                      </td>
                      <td>
                        <span className={`px-2 py-0.5 rounded text-xs font-semibold ${badgeClass}`}>
                          {j.exit_reason}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* Portfolio Configuration Tab */}
        {activeTab === 'config' && (
          <div className="config-form p-6 space-y-6 max-w-2xl">
            <h4 className="text-sm font-bold text-slate-200 uppercase tracking-wide">
              Portfolio & Risk Budget Configuration
            </h4>

            {/* Starting Capital Presets */}
            <div className="space-y-2">
              <label className="text-xs text-slate-300 font-medium">Starting Capital (₹)</label>
              <div className="flex gap-2">
                {[100000, 250000, 500000, 1000000].map((cap) => (
                  <button
                    key={cap}
                    type="button"
                    className={`px-3 py-1.5 rounded text-xs font-medium border transition ${
                      configState.initial_capital === cap
                        ? 'bg-cyan-600 border-cyan-500 text-white'
                        : 'bg-slate-800/60 border-slate-700 text-slate-300 hover:bg-slate-800'
                    }`}
                    onClick={() => setConfigState((prev) => ({ ...prev, initial_capital: cap }))}
                  >
                    ₹{(cap / 100000).toFixed(cap % 100000 === 0 ? 0 : 1)} Lakh
                  </button>
                ))}
              </div>
              <input
                type="number"
                value={configState.initial_capital}
                onChange={(e) => setConfigState((prev) => ({ ...prev, initial_capital: Number(e.target.value) }))}
                className="w-full mt-2 px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                step={50000}
              />
            </div>

            {/* Target Stock Count & Max Holdings */}
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <label className="text-xs text-slate-300 font-medium">Target Stock Count</label>
                <input
                  type="number"
                  value={configState.target_stock_count}
                  onChange={(e) => setConfigState((prev) => ({ ...prev, target_stock_count: Number(e.target.value) }))}
                  className="w-full px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                  min={1}
                  max={20}
                />
              </div>

              <div className="space-y-2">
                <label className="text-xs text-slate-300 font-medium">Max Simultaneous Holdings</label>
                <input
                  type="number"
                  value={configState.max_stock_count}
                  onChange={(e) => setConfigState((prev) => ({ ...prev, max_stock_count: Number(e.target.value) }))}
                  className="w-full px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                  min={1}
                  max={20}
                />
              </div>
            </div>

            {/* Holding Sessions & Mode */}
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <label className="text-xs text-slate-300 font-medium">Max Holding Sessions</label>
                <input
                  type="number"
                  value={configState.max_holding_sessions}
                  onChange={(e) => setConfigState((prev) => ({ ...prev, max_holding_sessions: Number(e.target.value) }))}
                  className="w-full px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                  min={1}
                  max={60}
                />
              </div>

              <div className="space-y-2">
                <label className="text-xs text-slate-300 font-medium">Holding Period Mode</label>
                <select
                  value={configState.holding_period_mode}
                  onChange={(e) => setConfigState((prev) => ({ ...prev, holding_period_mode: e.target.value as any }))}
                  className="w-full px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                >
                  <option value="EARLIER_OF_BOTH">Earlier of Both (Strategy or User)</option>
                  <option value="USER_DEFINED">User Defined Sessions</option>
                  <option value="STRATEGY_DEFINED">Strategy Defined Duration</option>
                </select>
              </div>
            </div>

            {/* Risk & Caps */}
            <div className="grid grid-cols-3 gap-4">
              <div className="space-y-2">
                <label className="text-xs text-slate-300 font-medium">Risk Per Trade (%)</label>
                <input
                  type="number"
                  value={configState.risk_per_trade_pct * 100}
                  onChange={(e) => setConfigState((prev) => ({ ...prev, risk_per_trade_pct: Number(e.target.value) / 100 }))}
                  className="w-full px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                  step={0.1}
                />
              </div>

              <div className="space-y-2">
                <label className="text-xs text-slate-300 font-medium">Single Stock Cap (%)</label>
                <input
                  type="number"
                  value={configState.max_single_stock_pct * 100}
                  onChange={(e) => setConfigState((prev) => ({ ...prev, max_single_stock_pct: Number(e.target.value) / 100 }))}
                  className="w-full px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                  step={1}
                />
              </div>

              <div className="space-y-2">
                <label className="text-xs text-slate-300 font-medium">Sector Cap (%)</label>
                <input
                  type="number"
                  value={configState.max_sector_pct * 100}
                  onChange={(e) => setConfigState((prev) => ({ ...prev, max_sector_pct: Number(e.target.value) / 100 }))}
                  className="w-full px-3 py-2 rounded bg-slate-900 border border-slate-700 text-sm text-slate-100"
                  step={1}
                />
              </div>
            </div>

            <button
              className="px-6 py-2.5 rounded bg-cyan-600 hover:bg-cyan-500 text-white font-medium text-xs flex items-center gap-2 transition"
              onClick={handleSaveConfig}
              disabled={isSavingConfig}
            >
              <CheckCircle size={15} /> {isSavingConfig ? 'Saving...' : 'Save Portfolio Settings'}
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
