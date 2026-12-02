import React, { useState } from 'react';
import {
  Search,
  Sparkles,
  AlertTriangle,
  ShoppingBag,
} from 'lucide-react';
import { runSwingScan } from '../../lib/swing-api';
import type {
  ScanResult,
  SwingSignal,
  SwingStrategy,
  SwingUniverse,
  SwingWatchlist,
} from '../../types/swing';

interface SwingScannerProps {
  universes: SwingUniverse[];
  watchlists: SwingWatchlist[];
  strategies: SwingStrategy[];
  latestScan: ScanResult | null;
  onScanCompleted: (result: ScanResult) => void;
  onSelectStock: (stock: { symbol: string; instrumentKey: string; companyName?: string }) => void;
  onOpenPaperTrade: (signal: SwingSignal) => void;
}

export const SwingScanner: React.FC<SwingScannerProps> = ({
  universes,
  watchlists,
  strategies,
  latestScan,
  onScanCompleted,
  onSelectStock,
  onOpenPaperTrade,
}) => {
  const [selectedUniverse, setSelectedUniverse] = useState<string>('NIFTY_50');
  const [minScore, setMinScore] = useState<number>(60);
  const [selectedStrategies, setSelectedStrategies] = useState<string[]>([]);
  const [scanning, setScanning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'qualified' | 'disqualified'>('qualified');

  const handleRunScan = async () => {
    setScanning(true);
    setError(null);
    try {
      const res = await runSwingScan({
        universe: selectedUniverse,
        strategy_ids: selectedStrategies.length > 0 ? selectedStrategies : undefined,
        min_score: minScore,
      });
      onScanCompleted(res);
      setActiveTab('qualified');
    } catch (err: any) {
      setError(err?.message || 'Scan execution failed');
    } finally {
      setScanning(false);
    }
  };

  const getScoreBadgeClass = (score: number) => {
    if (score >= 80) return 'score-high';
    if (score >= 70) return 'score-mid';
    return 'score-low';
  };

  return (
    <div className="swing-scanner-view">
      {/* 1. Control Toolbar */}
      <div className="scanner-toolbar">
        <div className="toolbar-row">
          {/* Universe Selector */}
          <div className="control-group">
            <label>Universe / Watchlist</label>
            <select
              value={selectedUniverse}
              onChange={(e) => setSelectedUniverse(e.target.value)}
              className="swing-select"
            >
              <optgroup label="System Benchmark Universes">
                {universes.map((u) => (
                  <option key={u.key} value={u.key}>
                    {u.name} ({u.count} stocks)
                  </option>
                ))}
              </optgroup>
              {watchlists.length > 0 && (
                <optgroup label="Custom Watchlists">
                  {watchlists.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name} ({w.symbols.length} stocks)
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
          </div>

          {/* Min Score Threshold */}
          <div className="control-group">
            <label>Min Institutional Score: {minScore}</label>
            <input
              type="range"
              min={50}
              max={90}
              step={5}
              value={minScore}
              onChange={(e) => setMinScore(Number(e.target.value))}
              className="swing-slider"
            />
          </div>

          {/* Strategy pills */}
          {strategies.length > 0 && (
            <div className="control-group">
              <label>Strategy Filter ({selectedStrategies.length === 0 ? 'All' : selectedStrategies.length})</label>
              <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                {strategies.slice(0, 4).map((s) => {
                  const isSel = selectedStrategies.includes(s.strategy_id);
                  return (
                    <button
                      key={s.strategy_id}
                      type="button"
                      className={`pill-btn ${isSel ? 'active' : ''}`}
                      onClick={() => {
                        if (isSel) {
                          setSelectedStrategies(selectedStrategies.filter((x) => x !== s.strategy_id));
                        } else {
                          setSelectedStrategies([...selectedStrategies, s.strategy_id]);
                        }
                      }}
                    >
                      {s.category}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Scan Action Button */}
          <div className="control-group action-group">
            <label>&nbsp;</label>
            <button
              className="run-scan-btn"
              onClick={handleRunScan}
              disabled={scanning}
            >
              <Search size={15} className={scanning ? 'animate-spin' : ''} />
              {scanning ? 'Scanning NSE Cash Master...' : 'Run EOD Opportunity Scan'}
            </button>
          </div>
        </div>

        {error && <div className="scanner-error">{error}</div>}
      </div>

      {/* 2. Scan Results Summary Header */}
      {latestScan && (
        <div className="scan-summary-bar">
          <div className="summary-left">
            <span className="summary-stat">
              Universe: <strong>{latestScan.universe}</strong>
            </span>
            <span className="summary-divider">•</span>
            <span className="summary-stat">
              Scanned: <strong>{latestScan.total_scanned} stocks</strong>
            </span>
            <span className="summary-divider">•</span>
            <span className="summary-stat">
              Market Regime:{' '}
              <span className={`regime-tag ${latestScan.market_regime.toLowerCase()}`}>
                {latestScan.market_regime}
              </span>
            </span>
            <span className="summary-divider">•</span>
            <span className="summary-stat">
              Execution: <strong>{latestScan.duration_ms.toFixed(0)}ms</strong>
            </span>
          </div>

          {/* Tabs switch */}
          <div className="scan-tabs">
            <button
              className={`tab-btn ${activeTab === 'qualified' ? 'active' : ''}`}
              onClick={() => setActiveTab('qualified')}
            >
              <Sparkles size={14} /> Qualified Opportunities ({latestScan.qualified_count || (latestScan.signals || []).length})
            </button>
            <button
              className={`tab-btn ${activeTab === 'disqualified' ? 'active' : ''}`}
              onClick={() => setActiveTab('disqualified')}
            >
              <AlertTriangle size={14} /> Rejections & Disqualified ({latestScan.disqualified_count || (latestScan.disqualified || []).length})
            </button>
          </div>
        </div>
      )}

      {/* 3. Main Data Tables */}
      <div className="scanner-results-container">
        {!latestScan ? (
          <div className="scanner-empty-prompt">
            <Search size={36} className="text-slate-500 mb-2" />
            <h3>No Scan Results in Current Session</h3>
            <p>Select a universe and click "Run EOD Opportunity Scan" to discover high-probability setups.</p>
          </div>
        ) : activeTab === 'qualified' ? (
          (!latestScan.signals || latestScan.signals.length === 0) ? (
            <div className="scanner-empty-prompt">
              <AlertTriangle size={36} className="text-amber-500 mb-2" />
              <h3>No Setups Passed All Verification Filters</h3>
              <p>Try lowering the minimum score threshold or scanning a broader universe like NIFTY 100.</p>
            </div>
          ) : (
            <div className="table-responsive">
              <table className="swing-table">
                <thead>
                  <tr>
                    <th>Symbol & Company</th>
                    <th>Strategy & Setup</th>
                    <th>Score</th>
                    <th>Entry (T+1 Open)</th>
                    <th>Stop Loss</th>
                    <th>Target (R:R)</th>
                    <th>Key Rationales</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {latestScan.signals.map((sig) => (
                    <tr key={sig.signal_id} className="signal-row">
                      <td className="symbol-cell font-mono">
                        <div className="stock-title font-bold text-cyan-400">{sig.symbol}</div>
                        {sig.company_name && <div className="text-xs text-slate-400">{sig.company_name}</div>}
                      </td>
                      <td>
                        <div className="font-semibold text-slate-200">{sig.setup_name}</div>
                        <div className="text-xs text-slate-400">{sig.strategy_id}</div>
                      </td>
                      <td>
                        <span className={`score-badge-pill ${getScoreBadgeClass(sig.score)}`}>
                          {sig.score.toFixed(0)}/100
                        </span>
                      </td>
                      <td className="font-bold text-slate-100">₹{sig.entry_price.toFixed(2)}</td>
                      <td className="stop-cell">₹{sig.stop_loss.toFixed(2)}</td>
                      <td className="target-cell">
                        ₹{sig.target_price.toFixed(2)}{' '}
                        <span className="rr-tag">({sig.planned_rr}R)</span>
                      </td>
                      <td>
                        <ul className="reasons-list">
                          {sig.reasons.slice(0, 2).map((r, i) => (
                            <li key={i}>{r}</li>
                          ))}
                        </ul>
                      </td>
                      <td className="actions-cell">
                        <button
                          className="chart-link-btn"
                          onClick={() =>
                            onSelectStock({
                              symbol: sig.symbol,
                              instrumentKey: sig.instrument_key,
                              companyName: sig.company_name,
                            })
                          }
                          title="Open Chart Deep Dive"
                        >
                          Chart
                        </button>
                        <button
                          className="trade-action-btn"
                          onClick={() => onOpenPaperTrade(sig)}
                          title="Place Paper Order"
                        >
                          <ShoppingBag size={13} /> Trade
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : (
          /* Disqualified / Rejection Ledger */
          <div className="table-responsive">
            <table className="swing-table disqualified-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Company Name</th>
                  <th>Last Close</th>
                  <th>Primary Disqualification Reason</th>
                </tr>
              </thead>
              <tbody>
                {(latestScan.disqualified || []).map((item, idx) => (
                  <tr key={idx}>
                    <td className="symbol-cell font-mono font-bold text-slate-300">{item.symbol}</td>
                    <td className="text-slate-400 text-xs">{item.company_name || '—'}</td>
                    <td>{item.close ? `₹${item.close.toFixed(2)}` : '—'}</td>
                    <td className="text-red-400 text-xs font-mono">{item.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
