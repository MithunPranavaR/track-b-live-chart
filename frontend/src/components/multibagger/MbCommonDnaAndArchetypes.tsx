import React, { useState } from 'react';
import { ChevronDown, ChevronRight, Dna, Layers } from 'lucide-react';
import type { MbCommonDnaResponse } from '../../lib/multibagger-api';
import { evidenceBadgeClass, fmtMult, fmtNum, fmtPct } from './mb-utils';

export const MbCommonDnaSection: React.FC<{
  dna: MbCommonDnaResponse | null;
  onOpenCompany: (sym: string) => void;
}> = ({ dna, onOpenCompany }) => {
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [catFilter, setCatFilter] = useState<string>('ALL');

  if (!dna || dna.status === 'NOT_RUN') {
    return <div className="mb-panel mb-empty">Common Multibagger DNA analysis has not been run yet.</div>;
  }

  const cats = Array.from(new Set(dna.feature_lift_table.map((r) => r.family))).sort();
  const rows = dna.feature_lift_table.filter((r) => catFilter === 'ALL' || r.family === catFilter);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="mb-toolbar">
        <div>
          <div className="mb-section-title">
            <Dna size={14} className="mb-pos" />
            Common Multibagger DNA — Zero-Overlap Purged Winner vs Non-Winner Lift Table
          </div>
          <div className="mb-section-sub">
            {dna.winners_count} unique 5x+ winners vs {dna.controls_count} non-winners across ZERO-OVERLAP purged eras (2016–2021 vs 2021–2026; BH-FDR adjusted).{' '}
            <strong className="mb-sky">Click any row to inspect supporting winners &amp; lacking non-winners.</strong>
          </div>
        </div>
        <select value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
          <option value="ALL">All Families ({dna.feature_lift_table.length})</option>
          {cats.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
      </div>

      {/* Audit Issue #1 & #3 Side-by-Side Cards: Split Look-Ahead Audit & Within-Sector Audit */}
      {(dna.entry_price_and_size_audit || dna.sector_pit_and_within_sector_audit) && (
        <div className="mb-grid-2">
          {dna.entry_price_and_size_audit && (
            <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10, borderColor: 'rgba(245, 158, 11, 0.3)' }}>
              <div className="mb-section-title mb-amber">
                Split/Bonus Look-Ahead Audit (`entry_price_log`) &amp; Size Controls
              </div>
              <div className="mb-section-sub">
                Post-entry split/bonus rate: <strong className="mb-neg">{dna.entry_price_and_size_audit.post_entry_split_or_bonus_rate_pct?.winners_5x_pct}%</strong> in 5x+ winners vs{' '}
                <strong>{dna.entry_price_and_size_audit.post_entry_split_or_bonus_rate_pct?.non_winners_pct}%</strong> in non-winners ({dna.entry_price_and_size_audit.post_entry_split_or_bonus_rate_pct?.ratio_winners_vs_non_winners}x).
                Split-adjusted Cliff&apos;s δ = <strong>{fmtNum(dna.entry_price_and_size_audit.contaminated_upstox_split_adjusted_price?.cliffs_delta, 4)}</strong> → Unadjusted BhavCopy PIT δ ={' '}
                <strong className="mb-sky">{fmtNum(dna.entry_price_and_size_audit.clean_unadjusted_bhavcopy_pit_price?.cliffs_delta, 4)}</strong>.
              </div>
              <div className="mb-badge mb-badge-amber" style={{ alignSelf: 'flex-start' }}>
                EXCLUDED FROM ML &amp; COMMON SCREENER (Nominal ₹/share proxies size/liquidity)
              </div>
              {(dna.entry_price_and_size_audit.within_turnover_size_quartiles || []).length > 0 && (
                <div className="mb-table-wrap">
                  <table className="mb-table">
                    <thead>
                      <tr>
                        <th>Turnover Size Quartile</th>
                        <th className="num">N (5x)</th>
                        <th className="num">Base %</th>
                        <th className="num">Raw Price δ</th>
                        <th className="num">Raw Lift</th>
                      </tr>
                    </thead>
                    <tbody>
                      {dna.entry_price_and_size_audit.within_turnover_size_quartiles.map((q: any) => (
                        <tr key={q.quartile}>
                          <td className="mb-mono" style={{ fontSize: 10.5 }}>{q.quartile}</td>
                          <td className="num mb-muted">{q.companies} ({q.winners_5x})</td>
                          <td className="num">{q.base_rate_5x_pct}%</td>
                          <td className="num mb-sky">{fmtNum(q.raw_price_cliffs_delta, 3)}</td>
                          <td className="num mb-amber">{q.raw_price_lift_below_med != null ? `${q.raw_price_lift_below_med}x` : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {dna.sector_pit_and_within_sector_audit && (
            <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10, borderColor: 'rgba(56, 189, 248, 0.28)' }}>
              <div className="mb-section-title mb-sky">
                Sector PIT Provenance &amp; Within-Sector Feature Lift ({dna.sector_pit_and_within_sector_audit.sectors_audited_count} Major Sectors)
              </div>
              <div className="mb-section-sub">
                <strong className="mb-amber">{dna.sector_pit_and_within_sector_audit.sector_metadata_pit_status}:</strong>{' '}
                {dna.sector_pit_and_within_sector_audit.sector_pit_disclosure}
              </div>
              {(dna.sector_pit_and_within_sector_audit.within_sector_feature_summary || []).length > 0 && (
                <div className="mb-table-wrap">
                  <table className="mb-table">
                    <thead>
                      <tr>
                        <th>Feature</th>
                        <th className="num">Sectors</th>
                        <th className="num">Med Within-Sec Lift</th>
                        <th className="num">&ge;1.10x / &lt;0.95x</th>
                      </tr>
                    </thead>
                    <tbody>
                      {dna.sector_pit_and_within_sector_audit.within_sector_feature_summary.map((f: any) => (
                        <tr key={f.feature_key}>
                          <td className="mb-mono" style={{ fontSize: 10.5 }}>{f.feature_key}</td>
                          <td className="num mb-muted">{f.sectors_tested}</td>
                          <td className={`num ${f.median_within_sector_lift >= 1.15 ? 'mb-pos' : 'mb-amber'}`} style={{ fontWeight: 700 }}>
                            {f.median_within_sector_lift?.toFixed?.(2)}x
                          </td>
                          <td className="num mb-muted">{f.sectors_with_lift_gt_1_1x} / {f.sectors_with_lift_lt_0_95x}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      <div className="mb-panel-flush">
        <div className="mb-table-wrap">
          <table className="mb-table">
            <thead>
              <tr>
                <th style={{ width: 28 }}></th>
                <th>Pre-Rally Characteristic</th>
                <th>Family</th>
                <th className="num">Win / Non-Win N</th>
                <th className="num">Winner Med</th>
                <th className="num">Non-Win Med</th>
                <th className="num">2021–26 Lift</th>
                <th className="num">2016–21 Purged</th>
                <th className="num">Cliff&apos;s δ</th>
                <th className="num">BH-FDR q</th>
                <th>Evidence Tier</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const isOpen = expandedKey === r.feature_key;
                return (
                  <React.Fragment key={r.feature_key}>
                    <tr className="is-clickable" onClick={() => setExpandedKey(isOpen ? null : r.feature_key)}>
                      <td className="mb-muted">{isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</td>
                      <td>
                        <div className="mb-bold" style={{ fontSize: 12 }}>{r.label}</div>
                        {r.empirical_direction && (
                          <div className="mb-mono mb-subtle" style={{ fontSize: 10, marginTop: 2 }}>
                            {r.empirical_direction} · Win {r.winner_pass_pct ?? '—'}% vs Non-Win {r.non_winner_pass_pct ?? '—'}%
                          </div>
                        )}
                      </td>
                      <td><span className="mb-badge">{r.family}</span></td>
                      <td className="num mb-muted">{r.n_winners_2021} / {r.n_non_winners_2021}</td>
                      <td className="num mb-pos">{fmtNum(r.winner_median)}</td>
                      <td className="num mb-muted">{fmtNum(r.non_winner_median)}</td>
                      <td className="num mb-amber" style={{ fontWeight: 700 }}>{r.lift_ratio != null ? `${r.lift_ratio.toFixed(2)}x` : '—'}</td>
                      <td className="num mb-sky">{r.oos_2017_lift_ratio != null ? `${r.oos_2017_lift_ratio.toFixed(2)}x` : '—'}</td>
                      <td className="num mb-sky">{fmtNum(r.cliffs_delta, 3)}</td>
                      <td className="num">{r.bh_fdr_q != null ? r.bh_fdr_q.toFixed(4) : '—'}</td>
                      <td>
                        <span className={evidenceBadgeClass(r.evidence_tier || r.status)}>
                          {(r.evidence_tier || r.status).replace(/_/g, ' ')}
                        </span>
                      </td>
                    </tr>
                    {isOpen && (
                      <tr className="mb-drawer-row">
                        <td colSpan={11} style={{ padding: 0 }}>
                          <div className="mb-drawer">
                            <div className="mb-grid-2">
                              <div className="mb-tile" style={{ borderColor: 'rgba(16, 185, 129, 0.25)', background: 'rgba(16, 185, 129, 0.05)' }}>
                                <div className="mb-pos" style={{ fontSize: 11, fontWeight: 700, marginBottom: 8 }}>
                                  Supporting Historical 5x+ Winners ({r.supporting_winners?.length || 0} shown)
                                </div>
                                <div className="mb-chips-wrap">
                                  {(r.supporting_winners || []).map((w) => (
                                    <button
                                      key={w.symbol}
                                      type="button"
                                      onClick={(e) => { e.stopPropagation(); onOpenCompany(w.symbol); }}
                                      className="mb-chip mb-chip-emerald"
                                    >
                                      <strong>{w.symbol}</strong> · {fmtNum(w.metric_value)} · {fmtMult(w.terminal_5y_multiple)}
                                    </button>
                                  ))}
                                </div>
                              </div>
                              <div className="mb-tile" style={{ borderColor: 'rgba(244, 63, 94, 0.25)', background: 'rgba(244, 63, 94, 0.05)' }}>
                                <div className="mb-neg" style={{ fontSize: 11, fontWeight: 700, marginBottom: 8 }}>
                                  Lacking Non-Winner Controls ({r.lacking_non_winners?.length || 0} shown)
                                </div>
                                <div className="mb-chips-wrap">
                                  {(r.lacking_non_winners || []).map((c) => (
                                    <button
                                      key={c.symbol}
                                      type="button"
                                      onClick={(e) => { e.stopPropagation(); onOpenCompany(c.symbol); }}
                                      className="mb-chip mb-chip-rose"
                                    >
                                      <strong>{c.symbol}</strong> · {fmtNum(c.metric_value)} · {fmtMult(c.terminal_5y_multiple)}
                                    </button>
                                  ))}
                                </div>
                              </div>
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

export const MbArchetypeResearchSection: React.FC<{
  dna: MbCommonDnaResponse | null;
  onOpenCompany: (sym: string) => void;
}> = ({ dna, onOpenCompany }) => {
  const arches = dna?.empirical_archetypes || [];
  if (!arches.length) {
    return <div className="mb-panel mb-empty">Empirical archetypes have not been computed yet.</div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="mb-panel">
        <div className="mb-section-title">
          <Layers size={14} className="mb-amber" />
          Empirical Multibagger Archetypes — Hit Rates, Failures &amp; Two-Era Lift vs Base Rate
        </div>
        <div className="mb-section-sub">
          Evaluated strictly on unique historical companies using PIT entry observables across BOTH 2021–2026 and 2018–2023.
        </div>
      </div>

      <div className="mb-grid-2">
        {arches.map((a) => (
          <div key={a.archetype_id} className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 10 }}>
              <div>
                <div className="mb-bold" style={{ fontSize: 13 }}>{a.name}</div>
                <div className="mb-section-sub" style={{ marginTop: 3 }}>{a.description}</div>
              </div>
              <span className="mb-badge mb-badge-amber">
                2021 Lift: {a.window_a_lift_vs_base_rate != null ? `${a.window_a_lift_vs_base_rate.toFixed(2)}x` : '—'}
              </span>
            </div>

            <div className="mb-grid-5">
              <div className="mb-tile">
                <div className="mb-tile-label">Matched</div>
                <div className="mb-tile-val">{a.window_a_matched_companies}</div>
              </div>
              <div className="mb-tile">
                <div className="mb-tile-label">5x Hit %</div>
                <div className="mb-tile-val mb-pos">{fmtPct(a.window_a_hit_rate_5x_pct, 1, false)}</div>
              </div>
              <div className="mb-tile">
                <div className="mb-tile-label">2x Hit %</div>
                <div className="mb-tile-val mb-sky">{fmtPct(a.window_a_hit_rate_2x_pct, 1, false)}</div>
              </div>
              <div className="mb-tile">
                <div className="mb-tile-label">Fail &lt;1x</div>
                <div className="mb-tile-val mb-neg">{a.window_a_failures_below_1x}</div>
              </div>
              <div className="mb-tile">
                <div className="mb-tile-label">2018 Lift</div>
                <div className="mb-tile-val mb-amber">
                  {a.oos_2017_lift_vs_base_rate != null ? `${a.oos_2017_lift_vs_base_rate.toFixed(2)}x` : '—'}
                </div>
              </div>
            </div>

            <div>
              <div className="mb-pos" style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', marginBottom: 6 }}>
                Supporting 5x+ Winners ({a.window_a_winners_5x} total)
              </div>
              <div className="mb-chips-wrap">
                {(a.supporting_winners || []).slice(0, 12).map((w) => (
                  <button key={w.symbol} type="button" onClick={() => onOpenCompany(w.symbol)} className="mb-chip mb-chip-emerald">
                    <strong>{w.symbol}</strong> ({fmtMult(w.terminal_5y_multiple)})
                  </button>
                ))}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
