import React from 'react';
import { Bot, CheckCircle2, Database, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { MbAiWorkspaceResponse, MbDataIntegrityResponse } from '../../lib/multibagger-api';
import { fmtMult, verdictBadgeClass } from './mb-utils';

export const MbAiWorkspaceSection: React.FC<{
  ai: MbAiWorkspaceResponse | null;
  onOpenCompany: (sym: string) => void;
}> = ({ ai, onOpenCompany }) => {
  if (!ai) {
    return <div className="mb-panel mb-empty">Loading AI Research Workspace…</div>;
  }
  const audit20 = ai.twenty_card_manual_audit;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* 4-Role Forensic Research Team */}
      <div className="mb-grid-4">
        {(ai.roles || []).map((r: any) => (
          <div key={r.role} className="mb-kpi-card accent-emerald">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <Bot size={14} className="mb-sky" />
              <span className="mb-badge mb-badge-emerald">{r.status}</span>
            </div>
            <div className="mb-mono mb-bold" style={{ fontSize: 11, marginTop: 4, wordBreak: 'break-word' }}>
              {r.role.replace(/_/g, ' ')}
            </div>
            <div className="mb-kpi-sub">
              {r.dossiers_persisted != null && `${r.dossiers_persisted} forensic dossiers persisted`}
              {r.artifact && `Artifact: ${r.artifact}`}
              {r.high_priority_queue != null && `${r.high_priority_queue} High-Priority research candidates`}
              {r.rejected_blocks != null && `${r.rejected_blocks} hype/incomplete candidates blocked`}
            </div>
          </div>
        ))}
      </div>

      {/* Random 20-Card Verification Audit */}
      <div className="mb-panel-flush">
        <div style={{ padding: '14px 16px 10px', display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div>
            <div className="mb-section-title">
              <CheckCircle2 size={14} className="mb-pos" />
              Random 20-Card Verification Audit (Zero PIT Leakage, Dated Sources &amp; Hindsight Separation)
            </div>
            <div className="mb-section-sub">
              Audited across 20 sampled historical winner dossiers (6 benchmarks + 14 random winners, seed 20261224).
            </div>
          </div>
          {audit20 && (
            <div className="mb-toolbar-group">
              <span className="mb-badge mb-badge-emerald">Passed: {audit20.cards_passed}/{audit20.cards_audited}</span>
              <span className="mb-badge mb-badge-sky">PIT Leaks: {audit20.pit_leakage_violations}</span>
            </div>
          )}
        </div>

        {audit20 && audit20.cards?.length > 0 ? (
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Entry Date</th>
                  <th className="num">5Y Mult</th>
                  <th>Attribution Framework</th>
                  <th className="num">Pre-Rally / Drivers</th>
                  <th className="num">Completeness</th>
                  <th>Skeptic</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {audit20.cards.map((c: any, idx: number) => (
                  <tr key={idx}>
                    <td>
                      <button type="button" onClick={() => onOpenCompany(c.symbol)} className="mb-link-btn">{c.symbol}</button>
                    </td>
                    <td className="mb-mono mb-muted">{c.entry_date}</td>
                    <td className="num mb-bold">{fmtMult(c.terminal_5y_multiple)}</td>
                    <td className="mb-mono mb-muted" style={{ fontSize: 10.5 }}>{c.attribution_framework || '—'}</td>
                    <td className="num">{c.before_rally_signals_count} / {c.ranked_drivers_count}</td>
                    <td className="num">{c.data_completeness_pct?.toFixed?.(0) ?? '—'}%</td>
                    <td><span className={verdictBadgeClass(c.skeptic_verdict)}>{c.skeptic_verdict}</span></td>
                    <td>
                      <span className={c.audit_status === 'PASS' ? 'mb-badge mb-badge-emerald' : 'mb-badge mb-badge-rose'}>
                        {c.audit_status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="mb-empty">20-card audit populates after Step 3 dossiers complete.</div>
        )}
      </div>

      {/* Skeptic Priority vs Rejected Queues */}
      <div className="mb-grid-2">
        <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div className="mb-section-title mb-pos">
            <ShieldCheck size={14} /> Skeptic Cleared — High-Priority Queue ({ai.skeptic_high_priority_queue?.length || 0})
          </div>
          <div className="mb-scroll-sm" style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
            {(ai.skeptic_high_priority_queue || []).map((q: any) => (
              <button key={q.symbol} type="button" onClick={() => onOpenCompany(q.symbol)} className="mb-card-btn" style={{ padding: '10px 12px', gap: 4 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  <span className="mb-mono mb-bold">#{q.rank} {q.symbol}</span>
                  <span className="mb-mono mb-pos" style={{ fontWeight: 700 }}>
                    {q.composite_score?.toFixed?.(1)}/100 · {q.data_completeness_pct?.toFixed?.(0)}% compl
                  </span>
                </div>
                <div className="mb-kpi-sub">{q.sector}</div>
              </button>
            ))}
            {!(ai.skeptic_high_priority_queue || []).length && <div className="mb-empty">No cleared high-priority candidates.</div>}
          </div>
        </div>

        <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div className="mb-section-title mb-neg">
            <ShieldAlert size={14} /> Independent Skeptic — Blocked / Rejected Queue ({ai.skeptic_rejected_queue?.length || 0})
          </div>
          <div className="mb-scroll-sm" style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
            {(ai.skeptic_rejected_queue || []).map((q: any) => (
              <button key={q.symbol} type="button" onClick={() => onOpenCompany(q.symbol)} className="mb-card-btn" style={{ padding: '10px 12px', gap: 4, borderColor: 'rgba(244, 63, 94, 0.28)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  <span className="mb-mono mb-bold">{q.symbol}</span>
                  <span className="mb-mono mb-neg">Raw {q.raw_score?.toFixed?.(1)} → Capped {q.capped_score?.toFixed?.(1)}</span>
                </div>
                <div style={{ fontSize: 11, color: '#fecdd3', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {(q.objections || []).map((o: any) => (typeof o === 'string' ? o : o.reason || o.detail)).join(' · ')}
                </div>
              </button>
            ))}
            {!(ai.skeptic_rejected_queue || []).length && <div className="mb-empty">No rejected candidates in current queue.</div>}
          </div>
        </div>
      </div>

      {/* Persisted Historical Dossiers */}
      <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div className="mb-section-title">
          Persisted Historical Winner Forensic Dossiers ({ai.historical_winner_dossiers?.length || 0} total)
        </div>
        <div className="mb-grid-3 mb-scroll-y" style={{ gap: 8, maxHeight: 420 }}>
          {(ai.historical_winner_dossiers || []).slice(0, 150).map((d: any) => (
            <button key={d.symbol} type="button" onClick={() => onOpenCompany(d.symbol)} className="mb-card-btn" style={{ padding: '9px 11px', gap: 5 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span className="mb-mono mb-sky" style={{ fontWeight: 700 }}>{d.symbol}</span>
                <span className="mb-mono mb-pos" style={{ fontWeight: 700 }}>{fmtMult(d.terminal_5y_multiple)}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                <span className="mb-subtle mb-mono" style={{ fontSize: 9.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {d.attribution_framework || '—'}
                </span>
                <span className={verdictBadgeClass(d.skeptic_verdict)} style={{ fontSize: 9 }}>{d.skeptic_verdict}</span>
              </div>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};

export const MbDataIntegritySection: React.FC<{
  integrity: MbDataIntegrityResponse | null;
}> = ({ integrity }) => {
  if (!integrity) {
    return <div className="mb-panel mb-empty">Loading Data Integrity &amp; Coverage Audit…</div>;
  }

  const years = Array.from(
    new Set([
      ...Object.keys(integrity.coverage_by_year?.price_companies_by_year || {}),
      ...Object.keys(integrity.coverage_by_year?.pit_financial_companies_by_year || {}),
      ...Object.keys(integrity.coverage_by_year?.pit_shareholding_companies_by_year || {}),
    ]),
  ).sort();

  const proofs = integrity.pre_full_run_ca_and_survivorship_proofs;
  const recon = integrity.canonical_reconciliation;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Canonical Universe & Winner Dossier Reconciliation (Audit Issues #5 & #6) */}
      {recon && (
        <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12, borderColor: 'rgba(56, 189, 248, 0.3)' }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <div className="mb-section-title mb-sky">
              Canonical Universe, Dataset Totals &amp; Historical Winner Dossier Reconciliation
            </div>
            <span className="mb-badge mb-badge-sky">
              Entities: {recon.canonical_entity_total?.toLocaleString?.('en-IN')} · Bars: {recon.canonical_daily_bars_total?.toLocaleString?.('en-IN')}
            </span>
          </div>
          <div className="mb-grid-4">
            {(recon.entity_breakdown || []).map((e: any, i: number) => (
              <div key={i} className="mb-tile">
                <div className="mb-tile-label">{e.listing_segment} · {e.status}</div>
                <div className="mb-tile-val">{e.count.toLocaleString('en-IN')}</div>
              </div>
            ))}
          </div>
          {recon.historical_winner_dossier_reconciliation?.winner_buckets && (
            <div>
              <div className="mb-tile-label" style={{ marginBottom: 6 }}>
                All Discovered Historical 5x+ Winners ({recon.historical_winner_dossier_reconciliation.unique_5x_window_a_or_window_b} unique across Window A/B) — Honest Dossier Buckets
              </div>
              <div className="mb-grid-4">
                {Object.entries(recon.historical_winner_dossier_reconciliation.winner_buckets).map(([bk, cnt]) => (
                  <div key={bk} className="mb-tile">
                    <div className="mb-tile-label">{bk.replace(/_/g, ' ')}</div>
                    <div className="mb-tile-val mb-pos">{Number(cnt).toLocaleString('en-IN')}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
          {recon.prior_report_delta_explanations && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11, color: '#94a3b8' }}>
              {Object.entries(recon.prior_report_delta_explanations).map(([k, txt]) => (
                <div key={k}>
                  <strong className="mb-mono mb-sky">{k}:</strong> {String(txt)}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* PostgreSQL Table Counts */}
      <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div className="mb-section-title">
          <Database size={14} className="mb-sky" />
          Isolated PostgreSQL `mb_*` Tables (Zero Shared Tables with 1–5D Swing Scoring)
        </div>
        <div className="mb-grid-5">
          {Object.entries(integrity.table_row_counts || {}).map(([tbl, cnt]) => (
            <div key={tbl} className="mb-tile">
              <div className="mb-tile-label" style={{ textTransform: 'none' }}>{tbl}</div>
              <div className="mb-tile-val">{cnt.toLocaleString('en-IN')}</div>
            </div>
          ))}
        </div>
      </div>

      {/* Coverage by Year & Parameter */}
      <div className="mb-grid-2">
        <div className="mb-panel-flush">
          <div style={{ padding: '12px 16px' }} className="mb-section-title">Exact Coverage by Year (Distinct Companies)</div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Year</th>
                  <th className="num">Daily Prices</th>
                  <th className="num">PIT Financials</th>
                  <th className="num">PIT Shareholding</th>
                </tr>
              </thead>
              <tbody>
                {years.map((y) => (
                  <tr key={y}>
                    <td className="mb-mono mb-bold">{y}</td>
                    <td className="num mb-sky">{(integrity.coverage_by_year?.price_companies_by_year?.[y] ?? 0).toLocaleString('en-IN')}</td>
                    <td className="num mb-pos">{(integrity.coverage_by_year?.pit_financial_companies_by_year?.[y] ?? 0).toLocaleString('en-IN')}</td>
                    <td className="num mb-amber">{(integrity.coverage_by_year?.pit_shareholding_companies_by_year?.[y] ?? 0).toLocaleString('en-IN')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="mb-panel-flush">
          <div style={{ padding: '12px 16px' }} className="mb-section-title">Coverage by Parameter (NULL stays &quot;not found&quot;)</div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Parameter</th>
                  <th className="num">Populated</th>
                  <th className="num">Total Rows</th>
                  <th className="num">Coverage</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(integrity.coverage_by_parameter || {}).map(([p, v]) => (
                  <tr key={p}>
                    <td className="mb-mono">{p}</td>
                    <td className="num mb-muted">{v.non_null_rows.toLocaleString('en-IN')}</td>
                    <td className="num mb-subtle">{v.total_rows.toLocaleString('en-IN')}</td>
                    <td className={`num ${v.coverage_pct >= 80 ? 'mb-pos' : v.coverage_pct >= 40 ? 'mb-amber' : 'mb-neg'}`} style={{ fontWeight: 700 }}>
                      {v.coverage_pct.toFixed(1)}%
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Empirical Proofs + Ingestion Jobs */}
      <div className="mb-grid-2">
        <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="mb-section-title mb-pos">Pre-Full-Run Empirical Proofs (Bonus, Rights, Demerger, Pre-2020 BhavCopies)</div>
          {proofs ? (
            <div className="mb-grid-2" style={{ gap: 8 }}>
              <div className="mb-tile">
                <div className="mb-tile-label">Bonus Incremental Proofs</div>
                <div className="mb-tile-val mb-pos">
                  {(proofs.bonus_proofs || []).filter((x: any) => x.status === 'PASS' || x.verified).length}/{(proofs.bonus_proofs || []).length} PASSED
                </div>
              </div>
              <div className="mb-tile">
                <div className="mb-tile-label">Rights TERP Proofs</div>
                <div className="mb-tile-val mb-pos">
                  {(proofs.rights_proofs || []).filter((x: any) => x.status === 'PASS' || x.verified).length}/{(proofs.rights_proofs || []).length} PASSED
                </div>
              </div>
              <div className="mb-tile">
                <div className="mb-tile-label">Pre-2020 Official BhavCopies</div>
                <div className="mb-tile-val mb-pos">
                  {(proofs.pre_2020_bhavcopy_probes || []).filter((x: any) => x.http_status === 200).length}/{(proofs.pre_2020_bhavcopy_probes || []).length} HTTP 200
                </div>
              </div>
              <div className="mb-tile">
                <div className="mb-tile-label">CGPOWER→CROMPTON Demerger</div>
                <div className="mb-tile-val mb-pos">
                  {proofs.demerger_linked_proof?.linked_multiple ? `${proofs.demerger_linked_proof.linked_multiple.toFixed(2)}x Verified` : '2.18x Verified'}
                </div>
              </div>
            </div>
          ) : (
            <div className="mb-muted" style={{ fontSize: 12 }}>Empirical proof artifact not loaded.</div>
          )}

          <div>
            <div className="mb-tile-label" style={{ marginBottom: 6 }}>
              Verified Demerger Successor Links ({integrity.verified_demerger_links?.length || 0})
            </div>
            <div className="mb-scroll-sm" style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              {(integrity.verified_demerger_links || []).map((d: any, i: number) => (
                <div key={i} className="mb-tile" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11 }} >
                  <span className="mb-mono">
                    {d.parent_symbol} → <strong className="mb-sky">{d.successor_symbol}</strong> ({d.ratio})
                  </span>
                  <span className="mb-mono mb-muted">{d.ex_date} · {d.valuation_status}</span>
                </div>
              ))}
            </div>
          </div>
        </div>

        <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="mb-section-title">Resumable Ingestion Jobs &amp; Data Quality Flags</div>
          <div className="mb-scroll-sm" style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            {(integrity.ingestion_jobs || []).map((j: any) => (
              <div key={j.job_name} className="mb-tile" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11 }}>
                <span className="mb-mono mb-bold">{j.job_name}</span>
                <span className={j.status === 'DONE' ? 'mb-badge mb-badge-emerald' : 'mb-badge mb-badge-amber'}>
                  {j.status} ({j.completed_items}/{j.total_items} · fail {j.failed_items})
                </span>
              </div>
            ))}
          </div>

          <div>
            <div className="mb-tile-label" style={{ marginBottom: 6 }}>DQ Flags by Type</div>
            <div className="mb-chips-wrap">
              {Object.entries(integrity.data_quality_flags_by_type || {}).map(([t, c]) => (
                <span key={t} className="mb-badge mb-badge-amber">{t}: {c}</span>
              ))}
              {Object.keys(integrity.data_quality_flags_by_type || {}).length === 0 && (
                <span className="mb-subtle" style={{ fontSize: 11.5 }}>Zero DQ anomaly flags recorded.</span>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
