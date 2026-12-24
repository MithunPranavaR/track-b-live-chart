import React, { useState } from 'react';
import { CalendarClock, Lock, ShieldCheck } from 'lucide-react';
import {
  triggerMbProspectiveSnapshot,
  type MbProspectiveTrackingResponse,
} from '../../lib/multibagger-api';
import { fmtNum, fmtPct, verdictBadgeClass } from './mb-utils';

export const MbProspectiveTrackingSection: React.FC<{
  prospective: MbProspectiveTrackingResponse | null;
  onReload: () => Promise<void>;
  onOpenCompany: (sym: string) => void;
}> = ({ prospective, onReload, onOpenCompany }) => {
  const [freezing, setFreezing] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const handleFreeze = async () => {
    setFreezing(true);
    setMsg(null);
    try {
      const res = await triggerMbProspectiveSnapshot();
      const ins = res?.snapshot?.inserted_new ?? 0;
      const skip = res?.snapshot?.skipped_existing_immutable ?? 0;
      setMsg(`Immutable ledger updated: +${ins} newly frozen entries (${skip} already-frozen records preserved unmodified).`);
      await onReload();
    } catch (e: any) {
      setMsg(`Snapshot failed: ${e?.message || 'unknown error'}`);
    } finally {
      setFreezing(false);
    }
  };

  if (!prospective) {
    return <div className="mb-panel mb-empty">Loading Immutable Prospective Tracking Ledger…</div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Immutability & 60-Month Governance Banner */}
      <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12, borderColor: 'rgba(16, 185, 129, 0.32)' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div>
            <div className="mb-section-title mb-pos">
              <Lock size={14} />
              Workstream 6 — Immutable Prospective Multibagger Tracking Ledger
            </div>
            <div className="mb-section-sub" style={{ marginTop: 3 }}>
              {prospective.governance_note ||
                'Append-only ledger (`ON CONFLICT DO NOTHING`): historical scores, entry prices, valuations, and skeptic verdicts are NEVER overwritten or back-edited.'}
            </div>
          </div>
          <button type="button" disabled={freezing} onClick={handleFreeze} className="mb-btn mb-btn-emerald">
            <ShieldCheck size={12} /> {freezing ? 'Freezing Snapshot…' : 'Freeze Today Snapshot & Evaluate'}
          </button>
        </div>

        {msg && <div className="mb-notice mb-notice-ok">{msg}</div>}

        <div className="mb-grid-4">
          <div className="mb-tile">
            <div className="mb-tile-label">Frozen Selection Dates</div>
            <div className="mb-tile-val mb-sky">{prospective.selection_dates?.length ?? 0}</div>
            <div className="mb-kpi-sub">First: {prospective.earliest_selection_date || '—'}</div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label">Latest Frozen Date</div>
            <div className="mb-tile-val">{prospective.latest_selection_date || 'Not Frozen'}</div>
            <div className="mb-kpi-sub">{prospective.latest_cohort_candidates?.toLocaleString('en-IN') ?? 0} Mainboard candidates</div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label">Total Immutable Entries</div>
            <div className="mb-tile-val mb-pos">{(prospective.total_frozen_records ?? 0).toLocaleString('en-IN')}</div>
            <div className="mb-kpi-sub">Zero overwrites enforced</div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label">5-Year True Proof Horizon</div>
            <div className="mb-tile-val mb-amber">60 Months</div>
            <div className="mb-kpi-sub">Tracked live vs Nifty 500 &amp; sector median</div>
          </div>
        </div>
      </div>

      {/* Multi-Horizon Maturation Schedule */}
      <div className="mb-panel-flush">
        <div style={{ padding: '14px 16px 10px' }}>
          <div className="mb-section-title">
            <CalendarClock size={14} className="mb-amber" />
            Prospective Maturation Schedule (1M · 3M · 6M · 12M · 24M · 36M · 60M)
          </div>
          <div className="mb-section-sub">
            Unmatured horizons are explicitly reported as PENDING_MATURATION (never fabricated or backfilled).
          </div>
        </div>
        <div className="mb-table-wrap">
          <table className="mb-table">
            <thead>
              <tr>
                <th>Horizon</th>
                <th>Status</th>
                <th>First Maturity</th>
                <th className="num">Matured N</th>
                <th className="num">Med Return</th>
                <th className="num">vs Nifty 500</th>
                <th className="num">vs Sector Med</th>
                <th className="num mb-neg">Avg Max DD</th>
                <th className="num mb-neg">Fail &lt;1x %</th>
                <th className="num mb-neg">Cap Dest %</th>
                <th className="num mb-pos">2x / 3x / 5x %</th>
              </tr>
            </thead>
            <tbody>
              {(prospective.horizon_schedule || []).map((h) => (
                <tr key={h.horizon_months}>
                  <td className="mb-mono mb-bold">{h.horizon_months}M</td>
                  <td>
                    <span className={h.status === 'MATURED' ? 'mb-badge mb-badge-emerald' : 'mb-badge mb-badge-amber'}>
                      {h.status === 'MATURED' ? 'MATURED' : `PENDING (${h.days_until_first_maturity ?? '—'}d)`}
                    </span>
                  </td>
                  <td className="mb-mono mb-muted">{h.first_maturity_date}</td>
                  <td className="num">{h.matured_count}</td>
                  <td className="num">{h.median_return_pct != null ? fmtPct(h.median_return_pct) : '—'}</td>
                  <td className="num mb-sky">{h.median_excess_vs_nifty500_pct != null ? fmtPct(h.median_excess_vs_nifty500_pct) : '—'}</td>
                  <td className="num">{h.median_excess_vs_sector_pct != null ? fmtPct(h.median_excess_vs_sector_pct) : '—'}</td>
                  <td className="num mb-neg">{h.avg_max_drawdown_pct != null ? `${h.avg_max_drawdown_pct.toFixed(1)}%` : '—'}</td>
                  <td className="num mb-neg">{h.failed_below_1x_pct != null ? `${h.failed_below_1x_pct.toFixed(1)}%` : '—'}</td>
                  <td className="num mb-neg">{h.capital_destruction_pct != null ? `${h.capital_destruction_pct.toFixed(1)}%` : '—'}</td>
                  <td className="num mb-pos">
                    {h.hit_2x_pct != null
                      ? `${h.hit_2x_pct.toFixed(1)}% / ${h.hit_3x_pct?.toFixed(1) ?? '0.0'}% / ${h.hit_5x_pct?.toFixed(1) ?? '0.0'}%`
                      : '—'}
                  </td>
                </tr>
              ))}
              {!(prospective.horizon_schedule || []).length && (
                <tr>
                  <td colSpan={11} className="mb-empty">Click &quot;Freeze Today Snapshot &amp; Evaluate&quot; to initialize the immutable ledger.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Latest Frozen Top-K Prospective Cohort */}
      <div className="mb-panel-flush">
        <div style={{ padding: '14px 16px 10px' }}>
          <div className="mb-section-title">
            Frozen Top-{prospective.top_tracked_candidates?.length ?? 0} Prospective Cohort ({prospective.latest_selection_date || '—'})
          </div>
          <div className="mb-section-sub">
            Exact point-in-time entry prices, scores, valuations, and skeptic verdicts locked on selection date.
          </div>
        </div>
        <div className="mb-table-wrap">
          <table className="mb-table">
            <thead>
              <tr>
                <th className="num">Rank</th>
                <th>Symbol</th>
                <th>Sector</th>
                <th className="num">Score</th>
                <th className="num">Completeness</th>
                <th>Skeptic Verdict</th>
                <th className="num">Frozen Entry ₹</th>
                <th className="num">Latest ₹</th>
                <th className="num">Live MTM %</th>
                <th className="num">PIT P/E</th>
                <th className="num">PIT ROE</th>
                <th className="num">PIT D/E</th>
              </tr>
            </thead>
            <tbody>
              {(prospective.top_tracked_candidates || []).map((c) => (
                <tr key={c.entry_id}>
                  <td className="num mb-mono mb-muted">#{c.overall_rank}</td>
                  <td>
                    <button type="button" onClick={() => onOpenCompany(c.symbol)} className="mb-link-btn">
                      {c.symbol}
                    </button>
                  </td>
                  <td className="mb-muted" style={{ fontSize: 11 }}>{c.sector}</td>
                  <td className="num mb-sky" style={{ fontWeight: 700 }}>{c.composite_score.toFixed(1)}</td>
                  <td className="num mb-muted">{c.data_completeness_pct.toFixed(0)}%</td>
                  <td><span className={verdictBadgeClass(c.skeptic_verdict)}>{c.skeptic_verdict}</span></td>
                  <td className="num mb-mono">{fmtNum(c.entry_price, 2)}</td>
                  <td className="num mb-mono">{fmtNum(c.latest_price, 2)}</td>
                  <td className={`num mb-mono ${(c.mtm_return_pct ?? 0) >= 0 ? 'mb-pos' : 'mb-neg'}`}>
                    {c.mtm_return_pct != null ? fmtPct(c.mtm_return_pct) : '—'}
                  </td>
                  <td className="num mb-mono">{fmtNum(c.pe_ratio, 1)}</td>
                  <td className="num mb-mono">{c.roe_pct != null ? `${c.roe_pct.toFixed(1)}%` : '—'}</td>
                  <td className="num mb-mono">{fmtNum(c.debt_to_equity, 2)}</td>
                </tr>
              ))}
              {!(prospective.top_tracked_candidates || []).length && (
                <tr>
                  <td colSpan={12} className="mb-empty">No prospective snapshot frozen yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
