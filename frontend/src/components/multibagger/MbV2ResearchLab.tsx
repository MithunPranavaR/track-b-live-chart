import React from 'react';
import { AlertTriangle, BarChart3, Filter, Scale } from 'lucide-react';
import type { MbV2ResearchLabResponse } from '../../lib/multibagger-api';
import { fmtInr, fmtNum, fmtPct } from './mb-utils';

export const MbV2ResearchLabSection: React.FC<{
  lab: MbV2ResearchLabResponse | null;
}> = ({ lab }) => {
  if (!lab) {
    return <div className="mb-panel mb-empty">Loading Multibagger Lab V2 Pre-Registered Research &amp; Walk-Forward Results…</div>;
  }

  const prc = lab.purged_2021_2026_portfolio_reality_check;
  const abl = lab.loss_filter_ablation;
  const wf = lab.walk_forward_inflection;
  const abl21 = abl?.eras?.WINDOW_A_PURGED_2021_2026_ALREADY_SEEN;
  const abl16 = abl?.eras?.EARLIER_5Y_2016_2021_PURGED;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* 1. Purged 2021-2026 Equal-Weight Portfolio Reality Check (After Costs & Taxes + Ex-Top-3 + 1,000 Random Baskets) */}
      {prc && (
        <div className="mb-panel-flush" style={{ borderColor: 'rgba(56, 189, 248, 0.3)' }}>
          <div style={{ padding: '14px 16px 10px' }}>
            <div className="mb-section-title mb-sky">
              <Scale size={14} />
              Purged 2021–2026 Equal-Weight Portfolio Reality Check — After Zerodha Costs &amp; Indian LTCG Tax + Ex-Top-3 + 1,000 Random Baskets
            </div>
            <div className="mb-section-sub">
              {prc.cohort_tested} · {prc.universe_size_incl_delisted?.toLocaleString('en-IN')} companies incl. delisted stocks · ₹10,00,000 equal-weight basket vs Nifty 500 TRI est. &amp; 1,000 identical-size random baskets.
            </div>
          </div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Strategy Basket</th>
                  <th className="num">N (Delist)</th>
                  <th className="num">Post-Tax Final (₹10L)</th>
                  <th className="num">Post-Tax CAGR</th>
                  <th className="num mb-neg">Worst Fall</th>
                  <th className="num mb-amber">Ex-Top-3 CAGR</th>
                  <th className="num">Nifty 500 TRI CAGR</th>
                  <th className="num">1,000 Rand Med CAGR</th>
                  <th className="num">Beats Rand % (p)</th>
                </tr>
              </thead>
              <tbody>
                {(prc.baskets || []).map((b: any, i: number) => {
                  const fp = b.full_portfolio || {};
                  const ex = b.ex_top_3_portfolio || {};
                  const n5 = b.nifty_500_benchmark || {};
                  const rb = b.random_1000_baskets_same_size || {};
                  return (
                    <tr key={i}>
                      <td>
                        <div className="mb-bold" style={{ fontSize: 11.5 }}>{b.name}</div>
                        <div className="mb-subtle" style={{ fontSize: 10 }}>
                          Removed Top 3: {(b.top_3_stocks_removed || []).map((x: any) => `${x.symbol} (${x.terminal_5y_multiple}x)`).join(', ')}
                        </div>
                      </td>
                      <td className="num mb-mono">{fp.n_stocks} ({fp.delisted_count ?? 0})</td>
                      <td className="num mb-pos" style={{ fontWeight: 700 }}>{fmtInr(fp.post_tax_ending_inr)} ({fmtNum(fp.post_tax_multiple, 2)}x)</td>
                      <td className="num mb-pos">{fmtPct(fp.post_tax_cagr_pct, 1, false)}</td>
                      <td className="num mb-neg">{fp.portfolio_daily_max_drawdown_pct != null ? `${fp.portfolio_daily_max_drawdown_pct.toFixed(1)}%` : '—'}</td>
                      <td className="num mb-amber" style={{ fontWeight: 700 }}>{ex.post_tax_cagr_pct != null ? fmtPct(ex.post_tax_cagr_pct, 1, false) : '—'}</td>
                      <td className="num mb-sky">{fmtPct(n5.tri_est_post_tax_cagr_pct, 1, false)} (DD {n5.price_index_max_drawdown_pct}%)</td>
                      <td className="num mb-muted">{fmtPct(rb.median_post_tax_cagr_pct, 1, false)}</td>
                      <td className="num mb-mono">{rb.screener_beats_pct_of_random_full}% (p={rb.empirical_p_value_full})</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 2. Six Pre-Registered Loss Filters Ablation (Losers AND Winners Removed!) */}
      {abl21 && (
        <div className="mb-panel-flush">
          <div style={{ padding: '14px 16px 10px' }}>
            <div className="mb-section-title mb-amber">
              <Filter size={14} />
              Item #3 — Six Pre-Registered Loss Filters Ablation (Exact Losers &lt;1x AND 5x+ Winners Removed)
            </div>
            <div className="mb-section-sub">
              Evaluated on {abl21.universe_total} purged 2021–2026 stocks ({abl21.universe_losers_below_1x} losers &lt;1x = {abl21.universe_failure_rate_pct}%; {abl21.universe_winners_5x} 5x winners = {abl21.universe_5x_rate_pct}%).
              {abl16 ? ` Earlier 2016–2021 purged era: combined 6 filters removed ${abl16.combined_all_6_filters?.removed_losers_below_1x} losers & ${abl16.combined_all_6_filters?.removed_winners_5x} winners.` : ''}
            </div>
          </div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Pre-Registered Loss Filter</th>
                  <th className="num">Eval N</th>
                  <th className="num">Removed</th>
                  <th className="num mb-pos">Losers &lt;1x Killed (%)</th>
                  <th className="num mb-pos">Cap Dest &lt;0.5x Killed</th>
                  <th className="num mb-neg">5x Winners Killed (%)</th>
                  <th className="num">Loser/Winner Kill Ratio</th>
                  <th className="num">Rem Fail %</th>
                  <th className="num">Rem 5x %</th>
                </tr>
              </thead>
              <tbody>
                {(abl21.individual_filters || []).map((f: any) => (
                  <tr key={f.filter_code}>
                    <td>
                      <div className="mb-mono mb-bold" style={{ fontSize: 11 }}>{f.filter_code}</div>
                      <div className="mb-subtle" style={{ fontSize: 10 }}>{f.name}</div>
                    </td>
                    <td className="num mb-muted">{f.evaluated_companies}</td>
                    <td className="num">{f.removed_total}</td>
                    <td className="num mb-pos" style={{ fontWeight: 700 }}>{f.removed_losers_below_1x} ({f.pct_of_all_losers_removed}%)</td>
                    <td className="num mb-pos">{f.removed_capital_destruction_below_0_5x}</td>
                    <td className="num mb-neg">{f.removed_winners_5x} ({f.pct_of_all_winners_removed}%)</td>
                    <td className="num mb-amber" style={{ fontWeight: 700 }}>{f.loser_to_winner_kill_ratio}x</td>
                    <td className="num">{f.remaining_failure_rate_pct}%</td>
                    <td className="num mb-sky">{f.remaining_5x_rate_pct}%</td>
                  </tr>
                ))}
                {abl21.combined_all_6_filters && (
                  <tr style={{ background: 'rgba(56, 189, 248, 0.08)' }}>
                    <td className="mb-bold">ALL 6 FILTERS COMBINED</td>
                    <td className="num mb-muted">{abl21.universe_total}</td>
                    <td className="num mb-bold">{abl21.combined_all_6_filters.removed_total}</td>
                    <td className="num mb-pos" style={{ fontWeight: 700 }}>
                      {abl21.combined_all_6_filters.removed_losers_below_1x} ({abl21.combined_all_6_filters.pct_of_all_losers_removed}%)
                    </td>
                    <td className="num mb-pos">{abl21.combined_all_6_filters.removed_capital_destruction_below_0_5x}</td>
                    <td className="num mb-neg" style={{ fontWeight: 700 }}>
                      {abl21.combined_all_6_filters.removed_winners_5x} ({abl21.combined_all_6_filters.pct_of_all_winners_removed}%)
                    </td>
                    <td className="num mb-amber" style={{ fontWeight: 700 }}>{abl21.combined_all_6_filters.loser_to_winner_kill_ratio}x</td>
                    <td className="num mb-bold">{abl21.combined_all_6_filters.remaining_failure_rate_pct}%</td>
                    <td className="num mb-sky" style={{ fontWeight: 700 }}>{abl21.combined_all_6_filters.remaining_5x_rate_pct}%</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 3. Walk-Forward Quarterly Inflection Strategy Across 5 Market Phases + Locked Pass Criteria */}
      {wf && (
        <div
          className="mb-panel-flush"
          style={{ borderColor: wf.overall_v2_verdict === 'V2_PREREGISTERED_GATE_FAILED' ? 'rgba(244, 63, 94, 0.35)' : 'rgba(16, 185, 129, 0.35)' }}
        >
          <div style={{ padding: '14px 16px 10px', display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
            <div>
              <div className="mb-section-title">
                <BarChart3 size={14} className="mb-pos" />
                Items #4, #5 &amp; #6 — Quarterly Inflection Walk-Forward Across 5 Market Phases (After Costs &amp; Taxes, Incl. Delisted)
              </div>
              <div className="mb-section-sub" style={{ marginTop: 3 }}>
                <AlertTriangle size={11} style={{ display: 'inline', marginRight: 4, color: '#fbbf24' }} />
                {wf.overlap_and_seen_disclosure}
              </div>
            </div>
            <span className={wf.overall_v2_verdict === 'V2_PREREGISTERED_GATE_FAILED' ? 'mb-badge mb-badge-rose' : 'mb-badge mb-badge-emerald'}>
              VERDICT: {wf.overall_v2_verdict} ({wf.non_seen_windows_passing_all_4}/{wf.non_seen_windows_total} non-seen windows passed all 4)
            </span>
          </div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Walk-Forward Window</th>
                  <th className="num">Trades (Exits)</th>
                  <th className="num">Win % (Rand)</th>
                  <th className="num mb-neg">Fail &lt;1x % (Rand)</th>
                  <th className="num">Med Mult (N500)</th>
                  <th className="num">Post-Tax CAGR (N500)</th>
                  <th className="num">Ex-Top-3 CAGR</th>
                  <th className="num mb-neg">Max DD (N500)</th>
                  <th>C1 · C2 · C3 · C4 Gate</th>
                </tr>
              </thead>
              <tbody>
                {(wf.windows || []).map((w: any) => {
                  const ck = w.criteria_checks || {};
                  const badge = (ok: boolean, lbl: string) => (
                    <span
                      key={lbl}
                      className={ok ? 'mb-badge mb-badge-emerald' : 'mb-badge mb-badge-rose'}
                      style={{ fontSize: 9, padding: '1px 5px', marginRight: 3 }}
                    >
                      {lbl}:{ok ? '✓' : '✗'}
                    </span>
                  );
                  return (
                    <tr key={w.window_id}>
                      <td>
                        <div className="mb-mono mb-bold" style={{ fontSize: 11 }}>
                          {w.window_id}{' '}
                          {w.already_seen_warning && <span className="mb-badge mb-badge-amber" style={{ fontSize: 9 }}>ALREADY SEEN</span>}
                        </div>
                        <div className="mb-subtle" style={{ fontSize: 10 }}>{w.start_date} → {w.end_date} · {w.overlap_note}</div>
                      </td>
                      <td className="num mb-mono">{w.total_positions_entered} ({w.thesis_broken_exits} brk)</td>
                      <td className="num mb-pos">{w.strategy_winner_rate_pct}% ({w.random_winner_rate_pct}%)</td>
                      <td className="num mb-neg">{w.strategy_failure_rate_below_1x_pct}% ({w.random_failure_rate_below_1x_pct}%)</td>
                      <td className="num mb-sky">{fmtNum(w.strategy_median_position_multiple, 2)}x ({fmtNum(w.nifty500_tri_est_post_tax_multiple, 2)}x)</td>
                      <td className="num mb-bold">{fmtPct(w.post_cost_and_tax_cagr_pct, 1, false)} ({fmtPct(w.nifty500_tri_est_post_tax_cagr_pct, 1, false)})</td>
                      <td className="num mb-amber">{w.ex_top_3_cagr_pct != null ? fmtPct(w.ex_top_3_cagr_pct, 1, false) : '—'}</td>
                      <td className="num mb-neg">{w.portfolio_daily_max_drawdown_pct}% ({w.nifty500_max_drawdown_pct}%)</td>
                      <td>
                        {badge(!!ck.C1_MORE_WINNERS_THAN_RANDOM, 'C1')}
                        {badge(!!ck.C2_NO_MORE_LOSERS_THAN_RANDOM, 'C2')}
                        {badge(!!ck.C3_MEDIAN_AND_CAGR_ABOVE_NIFTY500_TRI, 'C3')}
                        {badge(!!ck.C4_SMALLER_DRAWDOWN_THAN_NIFTY500, 'C4')}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
