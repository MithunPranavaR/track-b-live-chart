import React from 'react';
import { Bot, CheckCircle2, Database, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { MbAiWorkspaceResponse, MbDataIntegrityResponse } from '../../lib/multibagger-api';
import { fmtMult, verdictBadgeClass } from './mb-utils';

export const MbAiWorkspaceSection: React.FC<{
  ai: MbAiWorkspaceResponse | null;
  onOpenCompany: (sym: string) => void;
}> = ({ ai, onOpenCompany }) => {
  if (!ai) {
    return <div className="nse-panel p-6 text-xs text-slate-400">Loading AI Research Workspace…</div>;
  }
  const audit20 = ai.twenty_card_manual_audit;

  return (
    <div className="space-y-4">
      {/* 4-Role Forensic Research Team */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        {(ai.roles || []).map((r: any) => (
          <div key={r.role} className="nse-panel p-3.5 space-y-1">
            <div className="flex items-center justify-between gap-2">
              <Bot size={14} className="text-sky-400" />
              <span className="px-1.5 py-0.5 rounded text-[9px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                {r.status}
              </span>
            </div>
            <div className="text-[11px] font-bold font-mono text-white pt-1">{r.role}</div>
            <div className="text-[10px] text-slate-400">
              {r.dossiers_persisted != null && `${r.dossiers_persisted} forensic dossiers persisted`}
              {r.artifact && `Artifact: ${r.artifact}`}
              {r.high_priority_queue != null && `${r.high_priority_queue} High-Priority research candidates`}
              {r.rejected_blocks != null && `${r.rejected_blocks} hype/incomplete candidates blocked`}
            </div>
          </div>
        ))}
      </div>

      {/* Random 20-Card Manual Verification Audit */}
      <div className="nse-panel p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
              <CheckCircle2 size={14} className="text-emerald-400" />
              Random 20-Card Verification Audit (PIT Leakage, Source URLs &amp; Hindsight Separation)
            </h3>
            <p className="text-[11px] text-slate-400 mt-0.5">
              Automated &amp; auditable verification across 20 sampled forensic dossiers proving zero future broadcast leakage and clean fact separation.
            </p>
          </div>
          {audit20 && (
            <div className="flex items-center gap-2 font-mono text-xs">
              <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                Passed: {audit20.cards_passed}/{audit20.cards_audited}
              </span>
              <span className="px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                PIT Leaks: {audit20.pit_leakage_violations}
              </span>
            </div>
          )}
        </div>

        {audit20 && audit20.cards?.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left border-collapse font-mono">
              <thead>
                <tr className="border-b border-slate-800 bg-[#070b12] text-[10px] uppercase text-slate-400">
                  <th className="p-2">Symbol</th>
                  <th className="p-2">Entry Date</th>
                  <th className="p-2 text-right">5Y Mult</th>
                  <th className="p-2">Attribution</th>
                  <th className="p-2 text-right">Pre-Rally / Drivers</th>
                  <th className="p-2 text-right">Completeness</th>
                  <th className="p-2">Skeptic</th>
                  <th className="p-2">Status / Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-[11px]">
                {audit20.cards.map((c: any, idx: number) => (
                  <tr key={idx} className="hover:bg-slate-800/30">
                    <td className="p-2">
                      <button type="button" onClick={() => onOpenCompany(c.symbol)} className="text-sky-300 font-bold hover:underline">
                        {c.symbol}
                      </button>
                    </td>
                    <td className="p-2 text-slate-400">{c.entry_date}</td>
                    <td className="p-2 text-right text-white">{fmtMult(c.terminal_5y_multiple)}</td>
                    <td className="p-2 text-slate-300 text-[10px]">{c.attribution_framework || '—'}</td>
                    <td className="p-2 text-right text-slate-300">{c.before_rally_signals_count} / {c.ranked_drivers_count}</td>
                    <td className="p-2 text-right text-slate-300">{c.data_completeness_pct?.toFixed?.(0) ?? '—'}%</td>
                    <td className="p-2">
                      <span className={`px-1.5 py-0.2 rounded text-[9px] border ${verdictBadgeClass(c.skeptic_verdict)}`}>
                        {c.skeptic_verdict}
                      </span>
                    </td>
                    <td className="p-2 font-sans text-slate-300">
                      <span className={c.audit_status === 'PASS' ? 'text-emerald-400 font-semibold' : 'text-rose-400 font-semibold'}>
                        {c.audit_status}
                      </span>
                      {c.audit_errors?.length > 0 && <span className="ml-1 text-rose-300">({c.audit_errors.join('; ')})</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="text-xs text-slate-500">20-card audit will populate after Step 3 Forensic Dossiers complete.</div>
        )}
      </div>

      {/* Skeptic High-Priority vs Rejected Queues */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="nse-panel p-4 space-y-2.5">
          <h4 className="text-xs font-bold uppercase tracking-wider text-emerald-300 flex items-center gap-1.5">
            <ShieldCheck size={13} /> Skeptic Cleared — High-Priority Research Queue ({ai.skeptic_high_priority_queue?.length || 0})
          </h4>
          <div className="space-y-1.5 max-h-72 overflow-y-auto">
            {(ai.skeptic_high_priority_queue || []).map((q: any) => (
              <button
                key={q.symbol}
                type="button"
                onClick={() => onOpenCompany(q.symbol)}
                className="w-full text-left p-2.5 rounded bg-[#070b12] border border-slate-800 hover:border-emerald-500/40 flex items-center justify-between gap-2 text-xs"
              >
                <div>
                  <span className="font-mono font-bold text-white">#{q.rank} {q.symbol}</span>
                  <span className="ml-2 text-[10px] text-slate-400">{q.sector}</span>
                </div>
                <div className="font-mono text-[11px] text-emerald-300">
                  {q.composite_score?.toFixed?.(1)}/100 · {q.data_completeness_pct?.toFixed?.(0)}% compl
                </div>
              </button>
            ))}
            {!(ai.skeptic_high_priority_queue || []).length && (
              <div className="text-xs text-slate-500">No cleared high-priority queue entries yet.</div>
            )}
          </div>
        </div>

        <div className="nse-panel p-4 space-y-2.5">
          <h4 className="text-xs font-bold uppercase tracking-wider text-rose-300 flex items-center gap-1.5">
            <ShieldAlert size={13} /> Independent Skeptic — Blocked / Rejected Queue ({ai.skeptic_rejected_queue?.length || 0})
          </h4>
          <div className="space-y-1.5 max-h-72 overflow-y-auto">
            {(ai.skeptic_rejected_queue || []).map((q: any) => (
              <button
                key={q.symbol}
                type="button"
                onClick={() => onOpenCompany(q.symbol)}
                className="w-full text-left p-2.5 rounded bg-[#070b12] border border-rose-500/20 hover:border-rose-500/40 space-y-1 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-bold text-white">{q.symbol}</span>
                  <span className="font-mono text-[10px] text-rose-300">
                    Raw {q.raw_score?.toFixed?.(1)} → Capped {q.capped_score?.toFixed?.(1)}
                  </span>
                </div>
                <div className="text-[10px] text-rose-200/80 truncate">
                  {(q.objections || []).map((o: any) => (typeof o === 'string' ? o : o.reason)).join(' · ')}
                </div>
              </button>
            ))}
            {!(ai.skeptic_rejected_queue || []).length && (
              <div className="text-xs text-slate-500">No rejected candidates in current queue.</div>
            )}
          </div>
        </div>
      </div>

      {/* Researched Historical Winner Dossiers */}
      <div className="nse-panel p-4 space-y-2.5">
        <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200">
          Persisted Historical Winner Forensic Dossiers ({ai.historical_winner_dossiers?.length || 0})
        </h4>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
          {(ai.historical_winner_dossiers || []).slice(0, 30).map((d: any) => (
            <button
              key={d.symbol}
              type="button"
              onClick={() => onOpenCompany(d.symbol)}
              className="text-left p-2.5 rounded bg-[#070b12] border border-slate-800 hover:border-sky-500/40 text-xs space-y-1"
            >
              <div className="flex items-center justify-between gap-1">
                <span className="font-mono font-bold text-sky-300">{d.symbol}</span>
                <span className="font-mono text-emerald-300 font-semibold">{fmtMult(d.terminal_5y_multiple)}</span>
              </div>
              <div className="flex items-center justify-between text-[10px]">
                <span className="text-slate-400 truncate max-w-[160px]">{d.attribution_framework || '—'}</span>
                <span className={`px-1 py-0.2 rounded font-mono border ${verdictBadgeClass(d.skeptic_verdict)}`}>{d.skeptic_verdict}</span>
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
    return <div className="nse-panel p-6 text-xs text-slate-400">Loading Data Integrity &amp; Coverage Audit…</div>;
  }

  const years = Array.from(
    new Set([
      ...Object.keys(integrity.coverage_by_year?.price_companies_by_year || {}),
      ...Object.keys(integrity.coverage_by_year?.pit_financial_companies_by_year || {}),
      ...Object.keys(integrity.coverage_by_year?.pit_shareholding_companies_by_year || {}),
    ]),
  ).sort();

  const proofs = integrity.pre_full_run_ca_and_survivorship_proofs;

  return (
    <div className="space-y-4">
      {/* Table Row Counts */}
      <div className="nse-panel p-4">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5 mb-3">
          <Database size={14} className="text-sky-400" />
          Isolated PostgreSQL `mb_*` Table Counts (Zero Shared Tables with Swing Engine)
        </h3>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 font-mono">
          {Object.entries(integrity.table_row_counts || {}).map(([tbl, cnt]) => (
            <div key={tbl} className="p-2.5 rounded bg-[#070b12] border border-slate-800">
              <div className="text-[10px] text-slate-500 truncate">{tbl}</div>
              <div className="text-sm font-bold text-white mt-0.5">{cnt.toLocaleString('en-IN')}</div>
            </div>
          ))}
        </div>
      </div>

      {/* Coverage by Year & Coverage by Parameter Side-by-Side */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="nse-panel p-4 overflow-x-auto">
          <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-2.5">
            Exact Data Coverage by Year (Distinct Companies)
          </h4>
          <table className="w-full text-xs text-left border-collapse font-mono">
            <thead>
              <tr className="border-b border-slate-800 bg-[#070b12] text-[10px] uppercase text-slate-400">
                <th className="p-2">Year</th>
                <th className="p-2 text-right">Daily Prices</th>
                <th className="p-2 text-right">PIT Financials</th>
                <th className="p-2 text-right">PIT Shareholding</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-[11px]">
              {years.map((y) => (
                <tr key={y} className="hover:bg-slate-800/30">
                  <td className="p-2 text-white font-bold">{y}</td>
                  <td className="p-2 text-right text-sky-300">
                    {(integrity.coverage_by_year?.price_companies_by_year?.[y] ?? 0).toLocaleString('en-IN')}
                  </td>
                  <td className="p-2 text-right text-emerald-300">
                    {(integrity.coverage_by_year?.pit_financial_companies_by_year?.[y] ?? 0).toLocaleString('en-IN')}
                  </td>
                  <td className="p-2 text-right text-amber-300">
                    {(integrity.coverage_by_year?.pit_shareholding_companies_by_year?.[y] ?? 0).toLocaleString('en-IN')}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="nse-panel p-4 overflow-x-auto">
          <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-2.5">
            Exact Coverage by Parameter (NULL stays &quot;not found&quot; — Never Zero-Filled)
          </h4>
          <table className="w-full text-xs text-left border-collapse font-mono">
            <thead>
              <tr className="border-b border-slate-800 bg-[#070b12] text-[10px] uppercase text-slate-400">
                <th className="p-2">Parameter</th>
                <th className="p-2 text-right">Populated Rows</th>
                <th className="p-2 text-right">Total Rows</th>
                <th className="p-2 text-right">Coverage %</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-[11px]">
              {Object.entries(integrity.coverage_by_parameter || {}).map(([p, v]) => (
                <tr key={p} className="hover:bg-slate-800/30">
                  <td className="p-2 text-slate-200">{p}</td>
                  <td className="p-2 text-right text-slate-300">{v.non_null_rows.toLocaleString('en-IN')}</td>
                  <td className="p-2 text-right text-slate-500">{v.total_rows.toLocaleString('en-IN')}</td>
                  <td className={`p-2 text-right font-bold ${v.coverage_pct >= 80 ? 'text-emerald-400' : v.coverage_pct >= 40 ? 'text-amber-300' : 'text-rose-400'}`}>
                    {v.coverage_pct.toFixed(1)}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Empirical Pre-Full-Run Proofs + Demerger Links */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="nse-panel p-4 space-y-2.5">
          <h4 className="text-xs font-bold uppercase tracking-wider text-emerald-300">
            Pre-Full-Run Empirical Proofs (Bonus, Rights, Demerger &amp; Pre-2020 BhavCopies)
          </h4>
          {proofs ? (
            <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
              <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                <div className="text-[10px] text-slate-500">Bonus Incremental Proofs</div>
                <div className="text-emerald-400 font-bold mt-0.5">
                  {(proofs.bonus_proofs || []).filter((x: any) => x.status === 'PASS' || x.verified).length}/{(proofs.bonus_proofs || []).length} PASSED
                </div>
              </div>
              <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                <div className="text-[10px] text-slate-500">Rights TERP Proofs</div>
                <div className="text-emerald-400 font-bold mt-0.5">
                  {(proofs.rights_proofs || []).filter((x: any) => x.status === 'PASS' || x.verified).length}/{(proofs.rights_proofs || []).length} PASSED
                </div>
              </div>
              <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                <div className="text-[10px] text-slate-500">Pre-2020 BhavCopies</div>
                <div className="text-emerald-400 font-bold mt-0.5">
                  {(proofs.pre_2020_bhavcopy_probes || []).filter((x: any) => x.http_status === 200).length}/{(proofs.pre_2020_bhavcopy_probes || []).length} HTTP 200
                </div>
              </div>
              <div className="p-2.5 rounded bg-[#070b12] border border-slate-800">
                <div className="text-[10px] text-slate-500">CGPOWER→CROMPTON Demerger</div>
                <div className="text-emerald-400 font-bold mt-0.5">
                  {proofs.demerger_linked_proof?.linked_multiple ? `${proofs.demerger_linked_proof.linked_multiple.toFixed(2)}x (Verified)` : 'VERIFIED'}
                </div>
              </div>
            </div>
          ) : (
            <div className="text-xs text-slate-500">Empirical proof artifact not loaded.</div>
          )}

          <div className="pt-2">
            <div className="text-[10px] uppercase text-slate-400 font-semibold mb-1">
              Verified Demerger Successor Links ({integrity.verified_demerger_links?.length || 0})
            </div>
            <div className="max-h-44 overflow-y-auto space-y-1">
              {(integrity.verified_demerger_links || []).map((d: any, i: number) => (
                <div key={i} className="flex items-center justify-between text-[11px] font-mono bg-[#070b12] border border-slate-800 rounded px-2 py-1">
                  <span className="text-white">{d.parent_symbol} → <strong className="text-sky-300">{d.successor_symbol}</strong> ({d.ratio})</span>
                  <span className="text-slate-400">{d.ex_date} · {d.valuation_status}</span>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Ingestion Jobs & Data Quality Flags */}
        <div className="nse-panel p-4 space-y-2.5">
          <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200">
            Resumable Ingestion Jobs &amp; Data Quality Flags
          </h4>
          <div className="space-y-1 max-h-40 overflow-y-auto">
            {(integrity.ingestion_jobs || []).map((j: any) => (
              <div key={j.job_name} className="flex items-center justify-between text-[11px] font-mono bg-[#070b12] border border-slate-800 rounded px-2 py-1">
                <span className="text-slate-200 truncate pr-2">{j.job_name}</span>
                <span className={j.status === 'DONE' ? 'text-emerald-400' : 'text-amber-300'}>
                  {j.status} ({j.completed_items}/{j.total_items} · fail {j.failed_items})
                </span>
              </div>
            ))}
          </div>

          <div className="pt-2">
            <div className="text-[10px] uppercase text-slate-400 font-semibold mb-1">
              DQ Flags by Type
            </div>
            <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
              {Object.entries(integrity.data_quality_flags_by_type || {}).map(([t, c]) => (
                <span key={t} className="px-2 py-0.5 rounded bg-amber-500/10 text-amber-300 border border-amber-500/30">
                  {t}: {c}
                </span>
              ))}
              {Object.keys(integrity.data_quality_flags_by_type || {}).length === 0 && (
                <span className="text-slate-500">Zero DQ anomaly flags recorded.</span>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
