import React, { useState } from 'react';
import { Briefcase, CheckCircle2, ExternalLink, RefreshCw, ShieldAlert, Sparkles } from 'lucide-react';
import {
  refreshMbV2Shortlist,
  type MbV2ShortlistResponse,
} from '../../lib/multibagger-api';
import { fmtInr, fmtNum, fmtPct, verdictBadgeClass } from './mb-utils';

export const MbV2ShortlistSection: React.FC<{
  data: MbV2ShortlistResponse | null;
  onReload: () => Promise<void>;
  onOpenCompany: (sym: string) => void;
}> = ({ data, onReload, onOpenCompany }) => {
  const [refreshing, setRefreshing] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);

  const handleRefresh = async () => {
    setRefreshing(true);
    setBanner(null);
    try {
      await refreshMbV2Shortlist();
      setBanner('V2 Shortlist refreshed & appended under isolated MULTIBAGGER_V2_INFLECTION_SHORTLIST_V1 (V1 2026-12-24 frozen cohort unchanged).');
      await onReload();
    } catch (e: any) {
      setBanner(`Refresh failed: ${e?.message || 'error'}`);
    } finally {
      setRefreshing(false);
    }
  };

  if (!data || !data.shortlist_data) {
    return <div className="mb-panel mb-empty">Loading Multibagger Lab V2 Shortlist &amp; Paper Portfolio…</div>;
  }

  const sl = data.shortlist_data;
  const pp = data.paper_portfolio;
  const failedGate = data.overall_v2_verdict === 'V2_PREREGISTERED_GATE_FAILED';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Clean Top Summary Strip */}
      <div
        className="mb-panel"
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
          borderColor: failedGate ? 'rgba(244, 63, 94, 0.35)' : 'rgba(16, 185, 129, 0.32)',
        }}
      >
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div>
            <div className="mb-section-title">
              <Sparkles size={14} className="mb-amber" />
              Multibagger Lab V2 — Actionable Research Shortlist (Max 20 · Max 25%/Sector · 6 Loss Filters Applied)
            </div>
            <div className="mb-section-sub" style={{ marginTop: 3 }}>
              Pre-registered quarterly inflection rules ({data.spec_version}).{' '}
              <strong className={failedGate ? 'mb-neg' : 'mb-amber'}>
                Backtest Verdict: {data.overall_v2_verdict}
              </strong>{' '}
              — Paper-research shortlist ONLY, never an automated buy signal. Today&apos;s V1 2026-12-24 frozen ledger remains untouched.
            </div>
          </div>
          <button type="button" disabled={refreshing} onClick={handleRefresh} className="mb-btn mb-btn-primary">
            <RefreshCw size={11} className={refreshing ? 'animate-spin' : ''} />
            <span>{refreshing ? 'Refreshing…' : 'Refresh V2 Shortlist'}</span>
          </button>
        </div>

        {banner && <div className="mb-notice mb-notice-ok">{banner}</div>}

        <div className="mb-grid-5">
          <div className="mb-tile">
            <div className="mb-tile-label">Shortlist Picks</div>
            <div className="mb-tile-val mb-sky">{sl.shortlist_count} / 20</div>
            <div className="mb-kpi-sub">As of {sl.as_of_date}</div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label">PIT Universe Scanned</div>
            <div className="mb-tile-val">{sl.eligible_mainboard_with_pit_financials.toLocaleString('en-IN')}</div>
            <div className="mb-kpi-sub">Active Mainboard w/ PIT Fin</div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label mb-neg">Blocked by 6 Loss Filters</div>
            <div className="mb-tile-val mb-neg">{sl.rejected_by_6_loss_filters.toLocaleString('en-IN')}</div>
            <div className="mb-kpi-sub">Liquidity/Pledge/Debt/CFO/Gov</div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label">V2 Paper Value</div>
            <div className="mb-tile-val mb-pos">{pp?.current_market_value_inr ? fmtInr(pp.current_market_value_inr) : '—'}</div>
            <div className="mb-kpi-sub">
              {pp?.total_return_pct != null ? `MTM ${fmtPct(pp.total_return_pct)} vs N500 ${fmtPct(pp.nifty500_return_pct)}` : 'Initializing'}
            </div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label">Pre-Registered Gate</div>
            <div className={`mb-tile-val ${failedGate ? 'mb-neg' : 'mb-amber'}`} style={{ fontSize: 11.5 }}>
              {failedGate ? 'FAILED (RESEARCH ONLY)' : data.overall_v2_verdict}
            </div>
            <div className="mb-kpi-sub">See V2 Walk-Forward tab</div>
          </div>
        </div>
      </div>

      {/* Simple Shortlist Cards (Rank · Why Grow · Why Fail · Missing Data · Quarter Changes · Winner Screeners) */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {(sl.shortlist || []).map((item) => (
          <div key={item.company_id} className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {/* Card Header */}
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
              <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                <span className="mb-badge mb-badge-sky" style={{ fontWeight: 700 }}>#{item.rank}</span>
                <button type="button" onClick={() => onOpenCompany(item.symbol)} className="mb-link-btn" style={{ fontSize: 15 }}>
                  {item.symbol}
                </button>
                <span style={{ fontSize: 12, color: '#cbd5e1' }}>{item.legal_name}</span>
                <span className="mb-badge">{item.sector}</span>
                <span className={verdictBadgeClass(item.skeptic_verdict)}>{item.skeptic_verdict}</span>
              </div>
              <div className="mb-mono" style={{ display: 'flex', flexWrap: 'wrap', gap: 12, fontSize: 11, color: '#94a3b8' }}>
                <span>₹{fmtNum(item.entry_price, 2)}</span>
                <span>P/E: <strong style={{ color: '#e2e8f0' }}>{fmtNum(item.pe_ratio, 1)}</strong></span>
                <span>ROE: <strong style={{ color: '#34d399' }}>{item.roe_pct != null ? `${item.roe_pct.toFixed(1)}%` : '—'}</strong></span>
                <span>D/E: <strong style={{ color: '#e2e8f0' }}>{fmtNum(item.debt_to_equity, 2)}</strong></span>
                <span>CFO: <strong style={{ color: '#38bdf8' }}>{item.cfo_cr != null ? `₹${item.cfo_cr.toFixed(0)} Cr` : 'NULL'}</strong></span>
                <span>Compl: <strong>{item.data_completeness_pct.toFixed(0)}%</strong></span>
              </div>
            </div>

            {/* 4-Column Simple Breakdown */}
            <div className="mb-grid-2" style={{ gap: 10 }}>
              <div className="mb-tile" style={{ borderColor: 'rgba(16, 185, 129, 0.25)', background: 'rgba(16, 185, 129, 0.04)' }}>
                <div className="mb-pos" style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', marginBottom: 5 }}>
                  <CheckCircle2 size={11} style={{ display: 'inline', marginRight: 4 }} />
                  Why It Could Grow
                </div>
                <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11.5, color: '#e2e8f0', display: 'flex', flexDirection: 'column', gap: 3 }}>
                  {item.why_it_could_grow.map((g, i) => <li key={i}>{g}</li>)}
                </ul>
              </div>

              <div className="mb-tile" style={{ borderColor: 'rgba(244, 63, 94, 0.25)', background: 'rgba(244, 63, 94, 0.04)' }}>
                <div className="mb-neg" style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', marginBottom: 5 }}>
                  <ShieldAlert size={11} style={{ display: 'inline', marginRight: 4 }} />
                  Why It Could Fail &amp; Exit Triggers
                </div>
                <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11.5, color: '#fecdd3', display: 'flex', flexDirection: 'column', gap: 3 }}>
                  {item.why_it_could_fail.map((f, i) => <li key={i}>{f}</li>)}
                </ul>
              </div>
            </div>

            <div className="mb-grid-3" style={{ gap: 10 }}>
              <div className="mb-tile">
                <div className="mb-tile-label mb-sky">What Changed This Quarter</div>
                <div style={{ fontSize: 11, color: '#cbd5e1', marginTop: 4, lineHeight: 1.45 }}>
                  {item.what_changed_this_quarter.length > 0 ? item.what_changed_this_quarter.join(' · ') : 'No quarterly delta filings observed.'}
                </div>
              </div>

              <div className="mb-tile">
                <div className="mb-tile-label mb-amber">Missing Data (Disclosed Honestly)</div>
                <div style={{ fontSize: 11, color: '#fde68a', marginTop: 4 }}>
                  {item.missing_data.length > 0 ? item.missing_data.join(', ') : 'None — all 11 core PIT fundamental fields present.'}
                  {item.annual_report_ref && (
                    <a
                      href={item.annual_report_ref.url}
                      target="_blank"
                      rel="noreferrer"
                      style={{ marginLeft: 8, color: '#38bdf8', display: 'inline-flex', alignItems: 'center', gap: 3 }}
                    >
                      NSE AR {item.annual_report_ref.fy} <ExternalLink size={10} />
                    </a>
                  )}
                </div>
              </div>

              <div className="mb-tile">
                <div className="mb-tile-label">Matching Winner Screeners ({item.matching_winner_screeners_count})</div>
                <div className="mb-chips-wrap" style={{ marginTop: 5 }}>
                  {item.matching_winner_screeners.length > 0 ? (
                    item.matching_winner_screeners.slice(0, 6).map((w) => (
                      <button key={w.source_symbol} type="button" onClick={() => onOpenCompany(w.source_symbol)} className="mb-chip mb-chip-emerald">
                        {w.source_symbol} ({w.match_pct}%)
                      </button>
                    ))
                  ) : (
                    <span className="mb-subtle" style={{ fontSize: 11 }}>No historical winner template matched.</span>
                  )}
                </div>
              </div>
            </div>
          </div>
        ))}
        {!(sl.shortlist || []).length && (
          <div className="mb-panel mb-empty">No Mainboard companies currently satisfy all 6 Loss Filters + Inflection entry triggers.</div>
        )}
      </div>

      {/* Isolated V2 Paper Portfolio Holdings */}
      {pp && pp.status !== 'NOT_INITIALIZED' && (
        <div className="mb-panel-flush">
          <div style={{ padding: '14px 16px 10px', display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
            <div>
              <div className="mb-section-title mb-pos">
                <Briefcase size={14} />
                Isolated V2 Paper Portfolio ({pp.open_positions_count} Open · {pp.closed_positions_count} Closed · Started {pp.start_date})
              </div>
              <div className="mb-section-sub">
                Initial ₹10,00,000 paper book · Cash {fmtInr(pp.cash_inr)} · Zerodha CNC Charges Paid {fmtInr(pp.total_charges_paid_inr)} · Total Value {fmtInr(pp.current_market_value_inr)} ({fmtPct(pp.total_return_pct)})
              </div>
            </div>
            <span className="mb-badge mb-badge-emerald">PAPER ONLY · ZERO LIVE ORDERS</span>
          </div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Sector</th>
                  <th>Entry Date</th>
                  <th className="num">Shares</th>
                  <th className="num">Entry ₹</th>
                  <th className="num">Latest ₹</th>
                  <th className="num">Value ₹</th>
                  <th className="num">MTM %</th>
                  <th>Thesis Status</th>
                </tr>
              </thead>
              <tbody>
                {(pp.positions || []).map((p: any) => (
                  <tr key={p.position_id}>
                    <td>
                      <button type="button" onClick={() => onOpenCompany(p.symbol)} className="mb-link-btn">{p.symbol}</button>
                    </td>
                    <td className="mb-muted" style={{ fontSize: 11 }}>{p.sector}</td>
                    <td className="mb-mono mb-muted">{p.entry_date}</td>
                    <td className="num mb-mono">{p.shares}</td>
                    <td className="num mb-mono">{fmtNum(p.entry_price, 2)}</td>
                    <td className="num mb-mono">{fmtNum(p.latest_price, 2)}</td>
                    <td className="num mb-mono">{fmtInr(p.current_value_inr)}</td>
                    <td className={`num mb-mono ${(p.mtm_return_pct ?? 0) >= 0 ? 'mb-pos' : 'mb-neg'}`}>{fmtPct(p.mtm_return_pct)}</td>
                    <td>
                      <span className={p.thesis_status === 'INTACT' ? 'mb-badge mb-badge-emerald' : 'mb-badge mb-badge-rose'}>
                        {p.thesis_status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
