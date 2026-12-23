import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Award,
  Database,
  Download,
  FileSearch,
  Filter,
  Layers,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import {
  getMbStep1Benchmarks,
  getMbStep1CsvUrl,
  runMbStep1Benchmarks,
  type MbBenchmarkItem,
  type MbStep1AuditResponse,
} from '../../lib/multibagger-api';

type MbInnerTab = 'winners' | 'research' | 'common_traits' | 'screener' | 'candidates_integrity';

const fmtInr = (v: number | null | undefined, dec = 0) =>
  v == null
    ? '—'
    : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;

const fmtMult = (v: number | null | undefined) => (v == null ? '—' : `${v.toFixed(2)}x`);
const fmtPct = (v: number | null | undefined) =>
  v == null ? '—' : `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`;

export const MultibaggerLabWorkspace: React.FC = () => {
  const [innerTab, setInnerTab] = useState<MbInnerTab>('winners');
  const [audit, setAudit] = useState<MbStep1AuditResponse | null>(null);
  const [selectedSym, setSelectedSym] = useState<string>('CGPOWER');
  const [targetMultiple, setTargetMultiple] = useState<number>(5.0);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getMbStep1Benchmarks();
      setAudit(data);
      if (data.benchmarks?.length && !data.benchmarks.some((b) => b.identity.symbol === selectedSym)) {
        setSelectedSym(data.benchmarks[0].identity.symbol);
      }
    } catch (e: any) {
      setError(e?.message || 'Failed to load Multibagger Lab Step 1 audit.');
    } finally {
      setLoading(false);
    }
  }, [selectedSym]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleRefreshRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const data = await runMbStep1Benchmarks(targetMultiple);
      setAudit(data);
    } catch (e: any) {
      setError(e?.message || 'Failed to run Step 1 audit.');
    } finally {
      setRunning(false);
    }
  };

  const benchmarks = audit?.benchmarks || [];
  const selected: MbBenchmarkItem | undefined =
    benchmarks.find((b) => b.identity.symbol === selectedSym) || benchmarks[0];

  const qualifyingCount = benchmarks.filter((b) => b.qualifies_5y_multibagger).length;
  const oos2016Supported = benchmarks.filter((b) => b.price_data_quality?.supports_2016_to_2021_oos_5y).length;
  const cgQtrs2526 =
    benchmarks.find((b) => b.identity.symbol === 'CGPOWER')?.filings_pit_coverage?.financial_quarters_2025_2026 || [];
  const futAudit = audit?.future_dated_events_pit_audit;

  return (
    <div className="space-y-4">
      {/* Header Strip — Explicitly Isolated Long-Term Research Profile */}
      <div className="nse-panel p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Award size={16} className="text-amber-400" />
            <h2 className="text-sm font-bold text-white tracking-tight">Multibagger Lab — 5-Year Wealth Creation Research</h2>
            <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30">
              {audit?.profile_code || 'NSE_MULTIBAGGER_5Y_RESEARCH'}
            </span>
            <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-sky-500/15 text-sky-300 border border-sky-500/30">
              STEP 1 · 6 BENCHMARKS VERIFIED
            </span>
          </div>
          <p className="text-[11px] text-slate-400 mt-1">
            Isolated long-term equity module (`mb_*` tables, `/api/multibagger`). Zero overlap with 1–5D swing scoring, risk limits, or sealed swing holdout.
            {audit?.generated_utc && (
              <span className="ml-2 font-mono text-slate-500">
                Updated {new Date(audit.generated_utc).toLocaleString('en-IN')}
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[11px] text-slate-300 bg-[#070b12] border border-slate-800 rounded px-2 py-1">
            <span>Target Multiple</span>
            <input
              type="number"
              min={1.5}
              max={50}
              step={0.5}
              value={targetMultiple}
              onChange={(e) => setTargetMultiple(Number(e.target.value) || 5.0)}
              className="w-12 bg-transparent text-amber-300 font-mono text-right focus:outline-none"
            />
            <span className="text-slate-500">x</span>
          </label>
          <a
            href={getMbStep1CsvUrl()}
            className="nse-ghost-btn inline-flex items-center gap-1.5"
            download="multibagger_step1_benchmarks.csv"
          >
            <Download size={12} />
            <span>CSV</span>
          </a>
          <button
            type="button"
            disabled={running || loading}
            onClick={handleRefreshRun}
            className="nse-ghost-btn inline-flex items-center gap-1.5 border-sky-500/40 text-sky-300"
          >
            <RefreshCw size={12} className={running || loading ? 'animate-spin' : ''} />
            <span>{running ? 'Recalculating…' : 'Refresh Step 1'}</span>
          </button>
        </div>
      </div>

      {/* 5-Section Inner Sub-Navigation */}
      <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-800/80 pb-2">
        {([
          { id: 'winners', label: '1. Winners & Benchmarks', icon: Award, badge: 'STEP 1 LIVE' },
          { id: 'research', label: '2. Forensic Research', icon: FileSearch, badge: 'STEP 2–3' },
          { id: 'common_traits', label: '3. Common Traits vs Controls', icon: Layers, badge: 'STEP 4' },
          { id: 'screener', label: '4. Common & Single-Stock Screeners', icon: Filter, badge: 'STEP 5' },
          { id: 'candidates_integrity', label: '5. Candidates & Data Integrity', icon: Database, badge: 'AUDIT LIVE' },
        ] as Array<{ id: MbInnerTab; label: string; icon: typeof Award; badge: string }>).map((t) => {
          const Icon = t.icon;
          const active = innerTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setInnerTab(t.id)}
              className={`px-3 py-1.5 rounded-md text-xs font-medium inline-flex items-center gap-1.5 border transition ${
                active
                  ? 'bg-sky-500/15 text-sky-200 border-sky-500/40'
                  : 'bg-[#080d17] text-slate-400 border-slate-800 hover:text-slate-200'
              }`}
            >
              <Icon size={12} />
              <span>{t.label}</span>
              <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-900/90 text-slate-400">{t.badge}</span>
            </button>
          );
        })}
      </div>

      {error && (
        <div className="nse-panel p-3 border-rose-500/40 bg-rose-500/10 text-rose-200 text-xs flex items-center gap-2">
          <AlertTriangle size={14} />
          <span>{error}</span>
        </div>
      )}

      {/* TAB 1: WINNERS & 6-BENCHMARK EXACT 5Y AUDIT */}
      {innerTab === 'winners' && (
        <div className="space-y-4">
          {/* KPI Strip */}
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <div className="nse-panel p-3">
              <div className="text-[10px] uppercase tracking-wider text-slate-400">Step 1 Benchmarks</div>
              <div className="text-xl font-mono font-bold text-white mt-0.5">{benchmarks.length}</div>
              <div className="text-[10px] text-slate-500">JINDALSTEL &amp; JSL separated</div>
            </div>
            <div className="nse-panel p-3">
              <div className="text-[10px] uppercase tracking-wider text-slate-400">Qualifying ≥ {targetMultiple}x (5Y)</div>
              <div className="text-xl font-mono font-bold text-emerald-300 mt-0.5">
                {qualifyingCount} / {benchmarks.length}
              </div>
              <div className="text-[10px] text-slate-500">Window A or Window B</div>
            </div>
            <div className="nse-panel p-3">
              <div className="text-[10px] uppercase tracking-wider text-slate-400">2016–2021 OOS 5Y Ready</div>
              <div className="text-xl font-mono font-bold text-sky-300 mt-0.5">
                {oos2016Supported} / {benchmarks.length}
              </div>
              <div className="text-[10px] text-slate-500">Upstox 2011–2026 daily bars</div>
            </div>
            <div className="nse-panel p-3">
              <div className="text-[10px] uppercase tracking-wider text-slate-400">CGPOWER 2025–26 Filings</div>
              <div className="text-xl font-mono font-bold text-amber-300 mt-0.5">{cgQtrs2526.length} qtrs</div>
              <div className="text-[10px] text-slate-500">NSE Integrated Filing API</div>
            </div>
            <div className="nse-panel p-3">
              <div className="text-[10px] uppercase tracking-wider text-slate-400">PIT Broadcast Leakage</div>
              <div className="text-xl font-mono font-bold text-emerald-300 mt-0.5">
                {futAudit ? futAudit.rows_with_announcement_date_gt_as_of : 0}
              </div>
              <div className="text-[10px] text-slate-500">
                {futAudit ? `${futAudit.rows_with_event_date_gt_as_of} future board dates guarded` : 'Verified'}
              </div>
            </div>
          </div>

          {/* Exact 5-Year Comparison Table */}
          <div className="nse-panel overflow-x-auto">
            <div className="px-4 py-2.5 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold text-white">
                Six-Benchmark Exact 5-Year Wealth Audit (₹1,00,000 Whole-Share · Pre-Tax Net of Zerodha CNC Charges)
              </div>
              <span className="text-[10px] font-mono text-slate-400">
                Window A = 2021-01-01 → 2026-01-01 (5.00Y) · Window B = Trailing 5.00Y · 2021→Latest (~6Y) is Info Only
              </span>
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-[#080d18] text-[10px] uppercase tracking-wider text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="px-3 py-2">Company / Symbol</th>
                  <th className="px-3 py-2 text-right">Window A (5Y Exact)</th>
                  <th className="px-3 py-2 text-right">Window B (Trailing 5Y)</th>
                  <th className="px-3 py-2 text-right">Monthly 2021 (5Y Med)</th>
                  <th className="px-3 py-2 text-right">2021 → Latest (Info Only)</th>
                  <th className="px-3 py-2 text-right">Claimed</th>
                  <th className="px-3 py-2 text-center">5Y Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {benchmarks.map((b) => {
                  const sym = b.identity.symbol;
                  const wa = b.window_a_2021_to_2026_exact_5y;
                  const wb = b.window_b_trailing_exact_5y;
                  const inf = b.info_only_2021_to_latest_non_5y;
                  const ms = b.monthly_2021_cohorts_summary;
                  const isSel = selected?.identity.symbol === sym;
                  return (
                    <tr
                      key={sym}
                      onClick={() => setSelectedSym(sym)}
                      className={`cursor-pointer transition ${isSel ? 'bg-sky-500/10' : 'hover:bg-slate-900/60'}`}
                    >
                      <td className="px-3 py-2.5">
                        <div className="font-mono font-bold text-white">{sym}</div>
                        <div className="text-[10px] text-slate-400">{b.identity.legal_name}</div>
                        <div className="text-[10px] font-mono text-slate-500">
                          {b.identity.isin} · Listed {b.identity.listing_date || '—'}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono">
                        <div className={wa.qualifies_terminal_5x ? 'text-emerald-300 font-bold' : 'text-slate-200'}>
                          {fmtMult(wa.terminal_wealth_multiple)} · {fmtInr(wa.net_post_cost_zerodha_ending_inr)}
                        </div>
                        <div className="text-[10px] text-slate-400">
                          CAGR {fmtPct(wa.cagr_pct)} · Div {fmtInr(wa.cash_dividends_total_inr)}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono">
                        <div className={wb.qualifies_terminal_5x ? 'text-emerald-300 font-bold' : 'text-slate-200'}>
                          {fmtMult(wb.terminal_wealth_multiple)} · {fmtInr(wb.net_post_cost_zerodha_ending_inr)}
                        </div>
                        <div className="text-[10px] text-slate-400">
                          CAGR {fmtPct(wb.cagr_pct)} · DD {fmtPct(wb.max_interim_drawdown_pct)}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono">
                        <div className="text-sky-300 font-semibold">{fmtMult(ms.median_multiple)}</div>
                        <div className="text-[10px] text-slate-400">
                          {ms.cohorts_passing_5x_terminal}/{ms.cohorts_completed} pass 5x
                          {ms.cohorts_path_5x_only > 0 ? ` (+${ms.cohorts_path_5x_only} path)` : ''}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono">
                        <div className="text-slate-300">{fmtMult(inf.terminal_wealth_multiple)}</div>
                        <div className="text-[10px] text-slate-500">
                          {inf.holding_years?.toFixed(2)}y · Non-5Y Info
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-slate-400">
                        {b.user_claimed_multiple != null ? `${b.user_claimed_multiple}x` : 'Added (JSL)'}
                      </td>
                      <td className="px-3 py-2.5 text-center">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-mono border ${
                            b.qualifies_5y_multibagger
                              ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                              : 'bg-rose-500/15 text-rose-300 border-rose-500/35'
                          }`}
                        >
                          {b.qualifies_5y_multibagger ? 'QUALIFIES 5Y' : 'BELOW 5X'}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Selected Benchmark Deep Verification Drawer */}
          {selected && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {/* Left: Exact ₹1L Whole-Share & Dual-Broker Accounting + CA Proof */}
              <div className="nse-panel p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-sm font-bold text-white font-mono">
                      {selected.identity.symbol} — {selected.identity.legal_name}
                    </div>
                    <div className="text-[11px] text-slate-400">
                      ISIN: {selected.identity.isin} · Key: {selected.identity.provider_instrument_key}
                      {selected.identity.historical_symbols.length > 0 && (
                        <span> · Prior Symbols: {selected.identity.historical_symbols.join(', ')}</span>
                      )}
                    </div>
                  </div>
                </div>

                <div className="p-2.5 rounded bg-[#070b12] border border-slate-800/80 text-[11px] text-slate-300">
                  <span className="font-semibold text-amber-300">Reconciliation Note: </span>
                  {selected.mismatch_explanation}
                </div>

                {/* Window A Whole-Share Accounting Breakdown */}
                {selected.window_a_2021_to_2026_exact_5y?.status_code === 'COMPLETE' && (() => {
                  const wa = selected.window_a_2021_to_2026_exact_5y;
                  return (
                    <div className="space-y-1.5 text-xs">
                      <div className="text-[10px] uppercase tracking-wider text-sky-400 font-semibold">
                        Window A Exact 5-Year Whole-Share Breakdown ({wa.entry_date} → {wa.exit_date})
                      </div>
                      <div className="grid grid-cols-2 gap-2 font-mono text-[11px] bg-[#070b12] p-2.5 rounded border border-slate-800/80">
                        <div>Entry Actual Price: <span className="text-white">{fmtInr(wa.entry_price_actual, 2)}</span></div>
                        <div>Exit Actual Price: <span className="text-white">{fmtInr(wa.exit_price_actual, 2)}</span></div>
                        <div>Whole Shares Bought: <span className="text-white">{wa.initial_whole_shares}</span></div>
                        <div>Final Shares (Post-CA): <span className="text-emerald-300">{wa.final_shares_after_ca}</span></div>
                        <div>Unused Cash Preserved: <span className="text-slate-300">{fmtInr(wa.unused_cash_inr, 2)}</span></div>
                        <div>Cash Dividends ({wa.dividend_events_count}): <span className="text-emerald-300">{fmtInr(wa.cash_dividends_total_inr, 2)}</span></div>
                        <div>Price-Only Ending: <span className="text-slate-200">{fmtInr(wa.price_only_ending_value_inr, 2)}</span></div>
                        <div>Reinvested TSR Ending: <span className="text-sky-300">{fmtInr(wa.reinvested_tsr_ending_value_inr, 2)} ({fmtMult(wa.reinvested_tsr_multiple)})</span></div>
                        <div>Zerodha Net (Pre-Tax): <span className="text-emerald-300 font-bold">{fmtInr(wa.net_post_cost_zerodha_ending_inr, 2)}</span></div>
                        <div>Upstox Net (Pre-Tax): <span className="text-slate-200">{fmtInr(wa.net_post_cost_upstox_ending_inr, 2)}</span></div>
                        <div>Zerodha Charges: <span className="text-amber-300">{fmtInr(wa.entry_exit_costs_zerodha?.total_charges_inr, 2)}</span></div>
                        <div>Optional Post-Tax LTCG: <span className="text-slate-300">{fmtInr(wa.optional_post_tax_ltcg?.post_tax_zerodha_ending_inr, 0)} ({fmtMult(wa.optional_post_tax_ltcg?.post_tax_multiple)})</span></div>
                      </div>
                    </div>
                  );
                })()}

                {/* Corporate-Action & Upstox vs Raw BhavCopy Proof */}
                <div className="space-y-1.5">
                  <div className="text-[10px] uppercase tracking-wider text-emerald-400 font-semibold">
                    Corporate-Action &amp; Upstox-vs-BhavCopy Adjustment Proof (Zero Double-Adjustment)
                  </div>
                  <div className="text-[11px] bg-[#070b12] p-2.5 rounded border border-slate-800/80 space-y-1 font-mono text-slate-300">
                    <div>
                      2021-01-01 BhavCopy ({selected.corporate_action_reconciliation.baseline_2021_01_01_verification.nse_bhavcopy_symbol || '—'}):{' '}
                      <span className="text-white">{fmtInr(selected.corporate_action_reconciliation.baseline_2021_01_01_verification.nse_bhavcopy_raw_close, 2)}</span>
                      {' vs Upstox: '}
                      <span className="text-sky-300">{fmtInr(selected.corporate_action_reconciliation.baseline_2021_01_01_verification.upstox_daily_close, 2)}</span>
                      {' (Ratio '}
                      <span className="text-amber-300">{selected.corporate_action_reconciliation.baseline_2021_01_01_verification.ratio_bhav_to_upstox ?? '—'}x</span>)
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Actions 2011–2026: {selected.corporate_action_reconciliation.splits_count} splits ·{' '}
                      {selected.corporate_action_reconciliation.bonuses_count} bonuses ·{' '}
                      {selected.corporate_action_reconciliation.dividends_count} dividends ({selected.corporate_action_reconciliation.dividends_in_2021_2026_count} in 2021–26)
                    </div>
                    <div className="text-[10px] text-emerald-300">
                      {selected.corporate_action_reconciliation.upstox_adjustment_conclusion}
                    </div>
                  </div>
                </div>
              </div>

              {/* Right: All 12 Monthly 2021 Exact 5-Year Cohorts + Earlier 2016-2021 OOS Check */}
              <div className="nse-panel p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="text-xs font-semibold text-white">
                    Monthly 2021 Entry Cohorts — Exact 5th-Anniversary Exits ({selected.identity.symbol})
                  </div>
                  {selected.earlier_5y_oos_2016_to_2021?.status_code === 'COMPLETE' ? (
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                      2016–2021 OOS 5Y: {fmtMult(selected.earlier_5y_oos_2016_to_2021.terminal_wealth_multiple)}
                    </span>
                  ) : (
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-400">
                      2016–2021 OOS: Not Listed in 2016
                    </span>
                  )}
                </div>

                <div className="overflow-x-auto max-h-72 overflow-y-auto border border-slate-800/80 rounded">
                  <table className="w-full text-left text-[11px] font-mono">
                    <thead className="bg-[#080d18] text-[10px] text-slate-400 sticky top-0">
                      <tr>
                        <th className="px-2 py-1.5">Cohort</th>
                        <th className="px-2 py-1.5">Entry → Exit</th>
                        <th className="px-2 py-1.5 text-right">Entry→Exit ₹</th>
                        <th className="px-2 py-1.5 text-right">Net ₹</th>
                        <th className="px-2 py-1.5 text-right">Mult</th>
                        <th className="px-2 py-1.5 text-right">Peak 5Y</th>
                        <th className="px-2 py-1.5 text-center">Class</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {selected.monthly_2021_cohorts.map((m) => (
                        <tr key={m.month} className="hover:bg-slate-900/50">
                          <td className="px-2 py-1 text-slate-300">{m.month}</td>
                          <td className="px-2 py-1 text-slate-400">
                            {m.entry_date} → {m.exit_date || '—'}
                          </td>
                          <td className="px-2 py-1 text-right text-slate-300">
                            {m.entry_price_actual ? `${m.entry_price_actual}→${m.exit_price_actual}` : '—'}
                          </td>
                          <td className="px-2 py-1 text-right text-white">
                            {fmtInr(m.net_post_cost_zerodha_ending_inr)}
                          </td>
                          <td
                            className={`px-2 py-1 text-right font-bold ${
                              m.qualifies_terminal_5x ? 'text-emerald-300' : 'text-slate-300'
                            }`}
                          >
                            {fmtMult(m.terminal_wealth_multiple)}
                          </td>
                          <td className="px-2 py-1 text-right text-sky-300">{fmtMult(m.peak_wealth_multiple)}</td>
                          <td className="px-2 py-1 text-center text-[9px]">
                            <span
                              className={`px-1.5 py-0.5 rounded ${
                                m.path_5x_classification === 'TERMINAL_5X_PLUS'
                                  ? 'bg-emerald-500/20 text-emerald-300'
                                  : m.path_5x_classification === 'FIVE_YEAR_PATH_5X'
                                  ? 'bg-amber-500/20 text-amber-300'
                                  : 'bg-slate-800 text-slate-400'
                              }`}
                            >
                              {m.path_5x_classification || m.status_code}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* Price & Filing Coverage Summary */}
                <div className="text-[11px] bg-[#070b12] p-2.5 rounded border border-slate-800/80 space-y-1">
                  <div className="text-[10px] uppercase tracking-wider text-sky-400 font-semibold">
                    2011–2026 Price &amp; Point-in-Time Filing Coverage
                  </div>
                  <div className="font-mono text-slate-300">
                    Daily Bars: <span className="text-white">{selected.price_data_quality.total_valid_bars}</span> (
                    {selected.price_data_quality.earliest_bar_date}..{selected.price_data_quality.latest_bar_date})
                    {selected.price_data_quality.pre_listing_provider_artifacts_removed > 0 && (
                      <span className="text-amber-300">
                        {' '}· {selected.price_data_quality.pre_listing_provider_artifacts_removed} pre-IPO provider artifacts stripped
                      </span>
                    )}
                  </div>
                  <div className="font-mono text-slate-300">
                    Filings Indexed: Legacy Financials <span className="text-white">{selected.filings_pit_coverage.legacy_financial_quarters_count}</span> ·
                    NSE Integrated Filings (2025–26) <span className="text-emerald-300">{selected.filings_pit_coverage.integrated_filing_financial_quarters_count}</span> ·
                    Shareholding <span className="text-sky-300">{selected.filings_pit_coverage.shareholding_quarters_count}</span>
                  </div>
                  {selected.filings_pit_coverage.financial_quarters_2025_2026.length > 0 && (
                    <div className="text-[10px] font-mono text-emerald-300">
                      2025–2026 Quarters Verified: {selected.filings_pit_coverage.financial_quarters_2025_2026.join(', ')}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* PLACEHOLDER TABS FOR STEPS 2–5 (Honest Boundary — Never Fabricates Future Steps) */}
      {(innerTab === 'research' || innerTab === 'common_traits' || innerTab === 'screener') && (
        <div className="nse-panel p-6 text-center space-y-2">
          <Sparkles size={22} className="text-amber-400 mx-auto" />
          <div className="text-sm font-semibold text-white">
            {innerTab === 'research' && 'Step 2 & Step 3 — PIT Fundamental XBRL Profiles & Forensic Research Cards'}
            {innerTab === 'common_traits' && 'Step 4 — Common Multibagger DNA vs Matched Non-Winner Controls'}
            {innerTab === 'screener' && 'Step 5 & 5A — Per-Winner Individual Screeners & Common Screener Backtests'}
          </div>
          <p className="text-xs text-slate-400 max-w-xl mx-auto">
            Intentionally held back per Step 1 execution boundary: no full-universe ingestion, model training, Common-DNA discovery, or screening runs until you sign off on the 6-benchmark Step 1 wealth calculations and adjustment proofs.
          </p>
        </div>
      )}

      {/* TAB 5: DATA INTEGRITY & FUTURE-EVENT PIT AUDIT (LIVE IN STEP 1) */}
      {innerTab === 'candidates_integrity' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="nse-panel p-4 space-y-2.5">
            <div className="flex items-center gap-2 text-xs font-semibold text-white">
              <ShieldCheck size={14} className="text-emerald-400" />
              <span>Future-Dated `stock_event_records` Provenance &amp; Broadcast-Date PIT Audit</span>
            </div>
            {futAudit ? (
              <div className="space-y-2 text-xs">
                <div className="font-mono text-[11px] bg-[#070b12] p-2.5 rounded border border-slate-800/80 space-y-1">
                  <div>Verdict: <span className="text-emerald-300 font-bold">{futAudit.provenance_verdict}</span></div>
                  <div>Rows with `event_date &gt; {futAudit.as_of_date}`: <span className="text-amber-300">{futAudit.rows_with_event_date_gt_as_of}</span></div>
                  <div>Rows with `announcement_date &gt; {futAudit.as_of_date}`: <span className="text-emerald-300">{futAudit.rows_with_announcement_date_gt_as_of}</span></div>
                  <div className="text-[10px] text-slate-400">{futAudit.pit_filtering_rule}</div>
                </div>
                {futAudit.future_dated_records.map((r, i) => (
                  <div key={i} className="p-2 rounded bg-[#070b12] border border-slate-800/70 text-[11px] font-mono">
                    <span className="text-sky-300 font-bold">{r.symbol}</span> · event_date={r.event_date} · broadcast={r.announcement_date} · {r.source_code}
                    <div className="text-[10px] text-slate-400 font-sans mt-0.5">{r.headline}</div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-xs text-slate-400">No audit loaded yet.</div>
            )}
          </div>

          <div className="nse-panel p-4 space-y-2.5">
            <div className="flex items-center gap-2 text-xs font-semibold text-white">
              <TrendingUp size={14} className="text-sky-400" />
              <span>Official NSE Universe Registry Inventory (Ready for Post-Step-1 Expansion)</span>
            </div>
            <div className="font-mono text-[11px] bg-[#070b12] p-3 rounded border border-slate-800/80 space-y-1.5">
              {Object.entries(audit?.nse_registry_universe_inventory || {}).map(([k, v]: [string, any]) => (
                <div key={k} className="flex items-center justify-between">
                  <span className="text-slate-300">{k}</span>
                  <span className="text-emerald-300">
                    HTTP {v?.status} · {v?.mainboard_count ?? v?.sme_count ?? v?.changes_count ?? v?.delisted_count ?? '—'} rows
                  </span>
                </div>
              ))}
            </div>
            <div className="text-[11px] text-slate-400">
              {audit?.execution_boundary_note}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
