import React, { useCallback, useEffect, useState } from 'react';
import {
  ExternalLink,
  FileText,
  GitCompare,
  Plus,
  Search,
  ShieldAlert,
  X,
} from 'lucide-react';
import {
  getMbCompanyDossier,
  getMbCompare,
  type MbCompanyDossierResponse,
} from '../../lib/multibagger-api';
import {
  evidenceBadgeClass,
  fmtCr,
  fmtInr,
  fmtMult,
  fmtNum,
  fmtPct,
  MiniPriceChart,
  tierBadgeClass,
  verdictBadgeClass,
} from './mb-utils';

export const MbCompanyDeepDiveSection: React.FC<{
  symbol: string;
  onChangeSymbol: (sym: string) => void;
  onAddToCompare: (sym: string) => void;
}> = ({ symbol, onChangeSymbol, onAddToCompare }) => {
  const [inputSym, setInputSym] = useState(symbol);
  const [data, setData] = useState<MbCompanyDossierResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    setInputSym(symbol);
  }, [symbol]);

  const load = useCallback(async () => {
    if (!symbol) return;
    setLoading(true);
    setErr(null);
    try {
      const res = await getMbCompanyDossier(symbol);
      setData(res);
    } catch (e: any) {
      setErr(e?.message || `Unable to load dossier for ${symbol}`);
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [symbol]);

  useEffect(() => {
    load();
  }, [load]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (inputSym.trim()) onChangeSymbol(inputSym.trim().toUpperCase());
  };

  const hd = data?.historical_dossier;
  const cand = data?.current_candidate;
  const wo = hd?.wealth_outcome_5y;
  const attr = hd?.wealth_creation_attribution;
  const skep = hd?.independent_skeptic_report || cand?.skeptic_report;

  return (
    <div className="space-y-4">
      {/* Symbol Search Bar */}
      <div className="nse-panel p-3.5 flex flex-wrap items-center justify-between gap-3">
        <form onSubmit={handleSubmit} className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search size={12} className="absolute left-2.5 top-2 text-slate-500" />
            <input
              type="text"
              value={inputSym}
              onChange={(e) => setInputSym(e.target.value.toUpperCase())}
              placeholder="Enter NSE symbol (e.g. CGPOWER)"
              className="pl-7 pr-3 py-1.5 w-52 bg-[#070b12] border border-slate-700 rounded text-xs font-mono text-white"
            />
          </div>
          <button
            type="submit"
            className="px-3 py-1.5 rounded text-xs font-medium bg-sky-500/20 text-sky-300 border border-sky-500/40 hover:bg-sky-500/30"
          >
            Load Forensic Dossier
          </button>
          <div className="flex flex-wrap items-center gap-1 ml-2">
            {['CGPOWER', 'MAZDOCK', 'GVT&D', 'POWERINDIA', 'JSL', 'JINDALSTEL'].map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => onChangeSymbol(s)}
                className={`px-2 py-0.5 rounded text-[10px] font-mono border ${
                  symbol === s
                    ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                    : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-white'
                }`}
              >
                {s}
              </button>
            ))}
          </div>
        </form>
        {data && (
          <button
            type="button"
            onClick={() => onAddToCompare(data.identity.symbol)}
            className="px-2.5 py-1.5 rounded text-xs bg-slate-800 text-slate-200 border border-slate-700 hover:border-amber-500/40 flex items-center gap-1"
          >
            <GitCompare size={12} /> Add to Compare
          </button>
        )}
      </div>

      {loading && <div className="nse-panel p-6 text-xs text-slate-400">Loading forensic dossier for {symbol}…</div>}
      {err && <div className="nse-panel p-4 text-xs text-rose-300 border-rose-500/30 bg-rose-500/5">{err}</div>}

      {data && !loading && (
        <>
          {/* Identity & Headline Wealth Strip */}
          <div className="nse-panel p-4 space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-base font-bold font-mono text-white">{data.identity.symbol}</h3>
                  <span className="text-xs text-slate-300">{data.identity.legal_name}</span>
                  <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-slate-800 text-slate-300 border border-slate-700">
                    {data.identity.isin}
                  </span>
                  <span className="px-2 py-0.5 rounded text-[10px] bg-sky-500/15 text-sky-300 border border-sky-500/30">
                    {data.identity.sector}
                  </span>
                  {(skep?.skeptic_verdict || skep?.verdict) && (
                    <span className={`px-2 py-0.5 rounded text-[10px] font-mono border ${verdictBadgeClass(skep.skeptic_verdict || skep.verdict)}`}>
                      Skeptic: {skep.skeptic_verdict || skep.verdict}
                    </span>
                  )}
                </div>
                <div className="text-[11px] text-slate-400 mt-1">
                  Segment: {data.identity.listing_segment} · Status: {data.identity.status} · Listed: {data.identity.listing_date || 'not found'}
                  {data.identity.historical_symbols?.length > 1 && (
                    <span className="ml-2 text-amber-300/90">
                      Prior symbols: {data.identity.historical_symbols.join(' → ')}
                    </span>
                  )}
                </div>
              </div>
              {wo && (
                <div className="flex flex-wrap items-center gap-3 font-mono text-xs bg-[#070b12] border border-slate-800 rounded px-3 py-2">
                  <div>
                    <span className="text-[10px] text-slate-500 block">Exact 5Y Multiple</span>
                    <span className="text-emerald-400 font-bold text-sm">{fmtMult(wo.terminal_wealth_multiple)}</span>
                  </div>
                  <div>
                    <span className="text-[10px] text-slate-500 block">₹1,00,000 → Net</span>
                    <span className="text-white font-bold">{fmtInr(wo.net_post_cost_zerodha_ending_inr)}</span>
                  </div>
                  <div>
                    <span className="text-[10px] text-slate-500 block">CAGR</span>
                    <span className="text-sky-300">{fmtPct(wo.cagr_pct)}</span>
                  </div>
                  <div>
                    <span className="text-[10px] text-slate-500 block">Max Interim DD</span>
                    <span className="text-rose-400">{wo.max_interim_drawdown_pct != null ? `${wo.max_interim_drawdown_pct.toFixed(1)}%` : '—'}</span>
                  </div>
                </div>
              )}
            </div>

            <MiniPriceChart
              series={data.monthly_price_series}
              entryDate={wo?.entry_date}
              exitDate={wo?.exit_date}
            />
          </div>

          {/* Wealth Creation Attribution + Independent Skeptic Side by Side */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="nse-panel p-4 space-y-2.5">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
                <FileText size={13} className="text-emerald-400" />
                Wealth Creation Attribution (Strictly Separated: Earnings vs Re-Rating)
              </h4>
              {attr ? (
                <div className="space-y-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="px-2 py-0.5 rounded font-mono text-[10px] bg-sky-500/15 text-sky-300 border border-sky-500/30">
                      {attr.framework}
                    </span>
                    <span className="text-slate-400 text-[11px]">{attr.summary}</span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 font-mono text-[11px] pt-1">
                    {Object.entries(attr)
                      .filter(([k, v]) => !['framework', 'summary', 'notes'].includes(k) && (typeof v === 'number' || typeof v === 'string'))
                      .slice(0, 9)
                      .map(([k, v]) => (
                        <div key={k} className="bg-[#070b12] border border-slate-800 rounded p-2">
                          <div className="text-[9px] text-slate-500 uppercase truncate">{k.replace(/_/g, ' ')}</div>
                          <div className="text-slate-200 font-semibold mt-0.5">
                            {typeof v === 'number' ? v.toFixed(2) : String(v)}
                          </div>
                        </div>
                      ))}
                  </div>
                </div>
              ) : (
                <p className="text-xs text-slate-500">Attribution requires both entry-date and exit-date PIT XBRL filings.</p>
              )}
            </div>

            <div className="nse-panel p-4 space-y-2.5">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
                <ShieldAlert size={13} className="text-rose-400" />
                Independent Skeptic Report (10-Axis Forensic Challenge)
              </h4>
              {skep ? (
                <div className="space-y-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`px-2 py-0.5 rounded font-mono text-[10px] border ${verdictBadgeClass(skep.skeptic_verdict || skep.verdict)}`}>
                      {skep.skeptic_verdict || skep.verdict}
                    </span>
                    <span className="font-mono text-[11px] text-slate-300">
                      Data Completeness: {skep.data_completeness_pct ?? '—'}%
                    </span>
                    {skep.hard_red_flags_count != null && (
                      <span className="font-mono text-[11px] text-rose-300">
                        Hard Red Flags: {skep.hard_red_flags_count}
                      </span>
                    )}
                  </div>
                  {skep.objections?.length > 0 ? (
                    <ul className="space-y-1 text-[11px] text-rose-200/90 list-disc pl-4">
                      {skep.objections.map((o: any, idx: number) => (
                        <li key={idx}>
                          {typeof o === 'string' ? o : `[${o.severity || o.axis}] ${o.reason || o.detail || JSON.stringify(o)}`}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-[11px] text-emerald-300/90">No hard Skeptic rejection triggers detected on currently verified PIT records.</p>
                  )}
                </div>
              ) : (
                <p className="text-xs text-slate-500">No Independent Skeptic report persisted yet for this symbol.</p>
              )}
            </div>
          </div>

          {/* Strict 3-Stage Driver Separation: Before Rally / During Rally / Hindsight */}
          {hd && (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              {[
                { title: '1. Before Rally (PIT Observable ≤ Entry)', items: hd.before_rally_knowable_signals || [], accent: 'text-emerald-400 border-emerald-500/30' },
                { title: '2. During Rally (Realized Drivers Entry→Exit)', items: hd.ranked_wealth_creation_drivers || [], accent: 'text-sky-400 border-sky-500/30' },
                { title: '3. Hindsight Only (NEVER Used in Screening)', items: hd.hindsight_only_disclosures || [], accent: 'text-amber-400 border-amber-500/30' },
              ].map((blk) => (
                <div key={blk.title} className="nse-panel p-4 space-y-2">
                  <h4 className={`text-xs font-bold uppercase tracking-wider ${blk.accent.split(' ')[0]}`}>{blk.title}</h4>
                  {blk.items.length === 0 ? (
                    <p className="text-[11px] text-slate-500">No verified records in this bucket (missing data stays &quot;not found&quot;).</p>
                  ) : (
                    <div className="space-y-1.5">
                      {blk.items.map((it: any, i: number) => (
                        <div key={i} className="p-2 rounded bg-[#070b12] border border-slate-800/80 text-[11px] space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-slate-200">{it.driver_title || it.signal || it.title || (it.knowability_phase === 'HINDSIGHT_ONLY' ? 'Hindsight Boundary' : 'Fact')}</span>
                            {it.confidence_tier && (
                              <span className={`px-1.5 py-0.2 rounded text-[9px] font-mono border ${evidenceBadgeClass(it.confidence_tier)}`}>
                                {it.confidence_tier}
                              </span>
                            )}
                          </div>
                          <div className="text-slate-300">{it.supporting_metric || it.note || it.value_display || it.evidence}</div>
                          {(it.event_or_broadcast_date || it.dated_source_link) && (
                            <div className="flex items-center justify-between text-[10px] text-slate-500 font-mono">
                              <span>{it.event_or_broadcast_date ? `Date: ${it.event_or_broadcast_date}` : ''}</span>
                              {it.dated_source_link && (
                                <a href={it.dated_source_link} target="_blank" rel="noreferrer" className="text-sky-400 hover:underline inline-flex items-center gap-0.5">
                                  NSE Source <ExternalLink size={9} />
                                </a>
                              )}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* Annual Financial Progression Table */}
          {hd && hd.annual_financial_evolution?.length > 0 && (
            <div className="nse-panel p-4 overflow-x-auto">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-2.5">
                Verified Annual PIT Financial Progression (Official NSE Ind-AS XBRL · ₹ Cr)
              </h4>
              <table className="w-full text-xs text-left border-collapse font-mono">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                    <th className="py-1.5 pr-3">Period End</th>
                    <th className="py-1.5 px-2">Broadcast</th>
                    <th className="py-1.5 px-2">Basis</th>
                    <th className="py-1.5 px-2 text-right">Revenue</th>
                    <th className="py-1.5 px-2 text-right">OPM %</th>
                    <th className="py-1.5 px-2 text-right">PAT</th>
                    <th className="py-1.5 px-2 text-right">EPS</th>
                    <th className="py-1.5 px-2 text-right">Net Worth</th>
                    <th className="py-1.5 px-2 text-right">Total Debt</th>
                    <th className="py-1.5 pl-2 text-right">CFO</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-[11px]">
                  {hd.annual_financial_evolution.map((r: any, idx: number) => (
                    <tr key={idx} className="hover:bg-slate-800/30">
                      <td className="py-1.5 pr-3 text-white">{r.period_end_date}</td>
                      <td className="py-1.5 px-2 text-slate-400">{r.broadcast_date}</td>
                      <td className="py-1.5 px-2 text-slate-400">{r.statement_type}</td>
                      <td className="py-1.5 px-2 text-right text-slate-200">{fmtCr(r.revenue_cr)}</td>
                      <td className="py-1.5 px-2 text-right text-sky-300">{fmtPct(r.opm_pct, 1, false)}</td>
                      <td className={`py-1.5 px-2 text-right ${(r.pat_cr ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'}`}>{fmtCr(r.pat_cr)}</td>
                      <td className="py-1.5 px-2 text-right text-slate-200">{fmtNum(r.eps_basic)}</td>
                      <td className="py-1.5 px-2 text-right text-slate-300">{fmtCr(r.net_worth_cr)}</td>
                      <td className="py-1.5 px-2 text-right text-amber-300">{fmtCr(r.total_debt_cr)}</td>
                      <td className="py-1.5 pl-2 text-right text-slate-300">{fmtCr(r.cfo_cr)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* Shareholding Evolution & Matched Non-Winner Controls */}
          {hd && (hd.shareholding_evolution?.length > 0 || hd.matched_non_winner_comparison?.length > 0) && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {hd.shareholding_evolution?.length > 0 && (
                <div className="nse-panel p-4 overflow-x-auto">
                  <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-2">
                    PIT Ownership Evolution (NSE SHP XBRL)
                  </h4>
                  <table className="w-full text-xs text-left border-collapse font-mono">
                    <thead>
                      <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                        <th className="py-1 pr-2">Period</th>
                        <th className="py-1 px-2 text-right">Promoter %</th>
                        <th className="py-1 px-2 text-right">Pledge %</th>
                        <th className="py-1 px-2 text-right">FII %</th>
                        <th className="py-1 px-2 text-right">DII %</th>
                        <th className="py-1 pl-2 text-right">MF %</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60 text-[11px]">
                      {hd.shareholding_evolution.slice(-10).map((s: any, idx: number) => (
                        <tr key={idx}>
                          <td className="py-1 pr-2 text-slate-300">{s.period_end_date}</td>
                          <td className="py-1 px-2 text-right text-white">{fmtPct(s.promoter_pct, 1, false)}</td>
                          <td className="py-1 px-2 text-right text-amber-300">{fmtPct(s.pledged_pct, 1, false)}</td>
                          <td className="py-1 px-2 text-right text-sky-300">{fmtPct(s.fii_pct, 1, false)}</td>
                          <td className="py-1 px-2 text-right text-emerald-300">{fmtPct(s.dii_pct, 1, false)}</td>
                          <td className="py-1 pl-2 text-right text-slate-300">{fmtPct(s.mf_pct, 1, false)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {hd.matched_non_winner_comparison?.length > 0 && (
                <div className="nse-panel p-4">
                  <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-2">
                    Matched Non-Winner Controls (Same Entry Era &amp; Sector)
                  </h4>
                  <div className="space-y-1.5 font-mono text-[11px]">
                    {hd.matched_non_winner_comparison.map((mc: any, idx: number) => (
                      <div key={idx} className="flex items-center justify-between p-2 rounded bg-[#070b12] border border-slate-800">
                        <button type="button" onClick={() => onChangeSymbol(mc.control_symbol)} className="text-sky-300 font-bold hover:underline">
                          {mc.control_symbol}
                        </button>
                        <span className="text-slate-400">{mc.control_outcome_label}</span>
                        <span className="text-rose-300 font-semibold">{fmtMult(mc.control_5y_multiple)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Material Announcements with 1/5/20/60/120D Post-Event Reactions */}
          {hd && ((hd.announcements_during_rally?.length || 0) + (hd.announcements_before_rally?.length || 0)) > 0 && (
            <div className="nse-panel p-4 overflow-x-auto">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-2.5">
                Material Official NSE Announcements &amp; Subsequent Price Reactions (1D / 5D / 20D / 60D / 120D)
              </h4>
              <table className="w-full text-xs text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                    <th className="py-1.5 pr-2">Date</th>
                    <th className="py-1.5 px-2">Category</th>
                    <th className="py-1.5 px-2">Headline</th>
                    <th className="py-1.5 px-2 text-right">1D</th>
                    <th className="py-1.5 px-2 text-right">5D</th>
                    <th className="py-1.5 px-2 text-right">20D</th>
                    <th className="py-1.5 px-2 text-right">60D</th>
                    <th className="py-1.5 pl-2 text-right">120D</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-[11px]">
                  {[...(hd.announcements_before_rally || []).slice(0, 6), ...(hd.announcements_during_rally || []).slice(0, 14)].map((a: any, i: number) => (
                    <tr key={i} className="hover:bg-slate-800/30">
                      <td className="py-1.5 pr-2 font-mono text-slate-400 whitespace-nowrap">{a.broadcast_date}</td>
                      <td className="py-1.5 px-2 font-mono text-[10px] text-amber-300 whitespace-nowrap">{a.event_category}</td>
                      <td className="py-1.5 px-2 text-slate-200 max-w-md truncate">
                        {a.attachment_url ? (
                          <a href={a.attachment_url} target="_blank" rel="noreferrer" className="hover:text-sky-300 hover:underline">
                            {a.headline}
                          </a>
                        ) : (
                          a.headline
                        )}
                      </td>
                      {(['ret_1d_pct', 'ret_5d_pct', 'ret_20d_pct', 'ret_60d_pct', 'ret_120d_pct'] as const).map((k) => (
                        <td key={k} className={`py-1.5 px-2 text-right font-mono ${(a[k] ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'}`}>
                          {a[k] != null ? fmtPct(a[k], 1) : '—'}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* All 5Y Cohorts for this Company */}
          {data.cohorts?.length > 0 && (
            <div className="nse-panel p-4 overflow-x-auto">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-200 mb-2">
                All Verified 5-Year Cohorts for {data.identity.symbol}
              </h4>
              <table className="w-full text-xs text-left border-collapse font-mono">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                    <th className="py-1.5 pr-3">Cohort</th>
                    <th className="py-1.5 px-2">Entry → Exit</th>
                    <th className="py-1.5 px-2 text-right">Multiple</th>
                    <th className="py-1.5 px-2 text-right">CAGR</th>
                    <th className="py-1.5 px-2 text-right">Peak</th>
                    <th className="py-1.5 px-2 text-right">Max DD</th>
                    <th className="py-1.5 pl-2">Tier</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-[11px]">
                  {data.cohorts.map((c, idx) => (
                    <tr key={idx}>
                      <td className="py-1.5 pr-3 font-sans text-slate-200">{c.cohort_type}</td>
                      <td className="py-1.5 px-2 text-slate-400">{c.entry_date} → {c.exit_date}</td>
                      <td className="py-1.5 px-2 text-right font-bold text-white">{fmtMult(c.terminal_wealth_multiple)}</td>
                      <td className="py-1.5 px-2 text-right text-emerald-300">{fmtPct(c.cagr_pct)}</td>
                      <td className="py-1.5 px-2 text-right text-amber-300">{fmtMult(c.peak_wealth_multiple)}</td>
                      <td className="py-1.5 px-2 text-right text-rose-300">{c.max_interim_drawdown_pct != null ? `${c.max_interim_drawdown_pct.toFixed(1)}%` : '—'}</td>
                      <td className="py-1.5 pl-2">
                        <span className={`px-1.5 py-0.5 rounded text-[10px] border ${tierBadgeClass(c.terminal_tier)}`}>
                          {c.terminal_tier || '—'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
};

export const MbCompareWinnersSection: React.FC<{
  symbols: string[];
  onSetSymbols: (syms: string[]) => void;
  onOpenCompany: (sym: string) => void;
}> = ({ symbols, onSetSymbols, onOpenCompany }) => {
  const [addInput, setAddInput] = useState('');
  const [items, setItems] = useState<MbCompanyDossierResponse[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    if (!symbols.length) {
      setItems([]);
      return;
    }
    setLoading(true);
    try {
      const res = await getMbCompare(symbols);
      setItems(res.companies || []);
    } finally {
      setLoading(false);
    }
  }, [symbols]);

  useEffect(() => {
    load();
  }, [load]);

  const addSymbol = (e: React.FormEvent) => {
    e.preventDefault();
    const s = addInput.trim().toUpperCase();
    if (!s || symbols.includes(s) || symbols.length >= 6) return;
    onSetSymbols([...symbols, s]);
    setAddInput('');
  };

  return (
    <div className="space-y-4">
      <div className="nse-panel p-3.5 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-slate-400 mr-1">Comparing ({symbols.length}/6):</span>
          {symbols.map((s) => (
            <span key={s} className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-xs font-mono bg-sky-500/15 text-sky-300 border border-sky-500/30">
              {s}
              <button type="button" onClick={() => onSetSymbols(symbols.filter((x) => x !== s))} className="hover:text-white">
                <X size={11} />
              </button>
            </span>
          ))}
        </div>
        <form onSubmit={addSymbol} className="flex items-center gap-1.5">
          <input
            type="text"
            value={addInput}
            onChange={(e) => setAddInput(e.target.value.toUpperCase())}
            placeholder="Add symbol…"
            className="w-36 px-2.5 py-1 bg-[#070b12] border border-slate-700 rounded text-xs font-mono text-white"
          />
          <button
            type="submit"
            disabled={symbols.length >= 6}
            className="px-2.5 py-1 rounded text-xs bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 disabled:opacity-40 flex items-center gap-1"
          >
            <Plus size={12} /> Add
          </button>
        </form>
      </div>

      {loading ? (
        <div className="nse-panel p-6 text-xs text-slate-400">Loading side-by-side comparison…</div>
      ) : items.length === 0 ? (
        <div className="nse-panel p-6 text-xs text-slate-500">Add 2–6 symbols above to compare pre-rally DNA, 5Y outcomes, and valuation attribution side by side.</div>
      ) : (
        <div className="nse-panel overflow-x-auto">
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-[#070b12]">
                <th className="p-2.5 text-[10px] uppercase text-slate-400 w-44">Metric</th>
                {items.map((co) => (
                  <th key={co.identity.symbol} className="p-2.5 min-w-[165px]">
                    <button type="button" onClick={() => onOpenCompany(co.identity.symbol)} className="font-mono font-bold text-sky-300 hover:underline">
                      {co.identity.symbol}
                    </button>
                    <div className="text-[10px] font-normal text-slate-400 truncate max-w-[160px]">{co.identity.sector}</div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
              {[
                { label: '5Y Terminal Multiple', fn: (c: MbCompanyDossierResponse) => fmtMult(c.historical_dossier?.wealth_outcome_5y?.terminal_wealth_multiple ?? c.cohorts?.[0]?.terminal_wealth_multiple) },
                { label: '5Y CAGR', fn: (c: MbCompanyDossierResponse) => fmtPct(c.historical_dossier?.wealth_outcome_5y?.cagr_pct ?? c.cohorts?.[0]?.cagr_pct) },
                { label: 'Max Interim Drawdown', fn: (c: MbCompanyDossierResponse) => fmtPct(c.historical_dossier?.wealth_outcome_5y?.max_interim_drawdown_pct ?? c.cohorts?.[0]?.max_interim_drawdown_pct, 1, false) },
                { label: 'Entry PIT MCap', fn: (c: MbCompanyDossierResponse) => fmtCr(c.historical_dossier?.pit_snapshot_at_entry?.market_cap_cr) },
                { label: 'Entry PIT Revenue (TTM)', fn: (c: MbCompanyDossierResponse) => fmtCr(c.historical_dossier?.pit_snapshot_at_entry?.ttm_revenue_cr) },
                { label: 'Entry PIT PAT (TTM)', fn: (c: MbCompanyDossierResponse) => fmtCr(c.historical_dossier?.pit_snapshot_at_entry?.ttm_pat_cr) },
                { label: 'Entry PIT P/E', fn: (c: MbCompanyDossierResponse) => fmtNum(c.historical_dossier?.pit_snapshot_at_entry?.pe_ratio, 1) },
                { label: 'Entry PIT ROE %', fn: (c: MbCompanyDossierResponse) => fmtPct(c.historical_dossier?.pit_snapshot_at_entry?.roe_pct, 1, false) },
                { label: 'Entry Debt / Equity', fn: (c: MbCompanyDossierResponse) => fmtNum(c.historical_dossier?.pit_snapshot_at_entry?.debt_to_equity, 2) },
                { label: 'Entry Promoter %', fn: (c: MbCompanyDossierResponse) => fmtPct(c.historical_dossier?.pit_snapshot_at_entry?.promoter_pct, 1, false) },
                { label: 'Attribution Framework', fn: (c: MbCompanyDossierResponse) => c.historical_dossier?.wealth_creation_attribution?.framework || 'not found' },
                { label: 'Skeptic Verdict', fn: (c: MbCompanyDossierResponse) => c.historical_dossier?.independent_skeptic_report?.skeptic_verdict || c.current_candidate?.skeptic_verdict || '—' },
                { label: 'Current Research Score', fn: (c: MbCompanyDossierResponse) => c.current_candidate?.composite_score != null ? `${c.current_candidate.composite_score.toFixed(1)}/100` : '—' },
              ].map((row) => (
                <tr key={row.label} className="hover:bg-slate-800/30">
                  <td className="p-2.5 font-sans text-slate-400 font-medium">{row.label}</td>
                  {items.map((co) => (
                    <td key={co.identity.symbol} className="p-2.5 text-slate-200">{row.fn(co)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
