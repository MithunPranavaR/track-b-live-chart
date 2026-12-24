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
  fmtTierLabel,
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
  const skepVerdict = skep?.skeptic_verdict || skep?.verdict;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Symbol Picker Bar */}
      <div className="mb-toolbar">
        <form onSubmit={handleSubmit} className="mb-toolbar-group">
          <div className="mb-search-wrap">
            <Search size={12} />
            <input
              type="text"
              value={inputSym}
              onChange={(e) => setInputSym(e.target.value.toUpperCase())}
              placeholder="NSE Symbol (e.g. CGPOWER)"
              className="mb-search-input mb-mono"
            />
          </div>
          <button type="submit" className="mb-btn mb-btn-primary">Load Dossier</button>
          <div className="mb-chips-wrap" style={{ marginLeft: 4 }}>
            {['CGPOWER', 'MAZDOCK', 'GVT&D', 'POWERINDIA', 'JSL', 'JINDALSTEL', 'CUPID'].map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => onChangeSymbol(s)}
                className={`mb-chip ${symbol === s ? 'mb-chip-active' : ''}`}
              >
                {s}
              </button>
            ))}
          </div>
        </form>
        {data && (
          <button type="button" onClick={() => onAddToCompare(data.identity.symbol)} className="mb-btn">
            <GitCompare size={12} /> Add to Compare
          </button>
        )}
      </div>

      {loading && <div className="mb-panel mb-empty">Loading forensic dossier for {symbol}…</div>}
      {err && <div className="mb-notice mb-notice-err">{err}</div>}

      {data && !loading && (
        <>
          {/* Identity + Headline 5Y Strip + Price Chart */}
          <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
              <div>
                <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                  <h3 className="mb-mono mb-bold" style={{ fontSize: 17 }}>{data.identity.symbol}</h3>
                  <span style={{ fontSize: 13, color: '#cbd5e1' }}>{data.identity.legal_name}</span>
                  <span className="mb-badge">{data.identity.isin}</span>
                  <span className="mb-badge mb-badge-sky">{data.identity.sector}</span>
                  {skepVerdict && <span className={verdictBadgeClass(skepVerdict)}>Skeptic: {skepVerdict}</span>}
                </div>
                <div className="mb-subtitle" style={{ marginTop: 4 }}>
                  {data.identity.listing_segment} · {data.identity.status} · Listed: {data.identity.listing_date || 'not found'}
                  {data.identity.historical_symbols?.length > 1 && (
                    <span className="mb-amber" style={{ marginLeft: 10 }}>
                      Prior symbols: {data.identity.historical_symbols.join(' → ')}
                    </span>
                  )}
                </div>
              </div>

              {wo && (
                <div className="mb-grid-4" style={{ minWidth: 390, gap: 8 }}>
                  <div className="mb-tile">
                    <div className="mb-tile-label">Exact 5Y Multiple</div>
                    <div className="mb-tile-val mb-pos" style={{ fontSize: 15 }}>{fmtMult(wo.terminal_wealth_multiple)}</div>
                  </div>
                  <div className="mb-tile">
                    <div className="mb-tile-label">₹1L → Net</div>
                    <div className="mb-tile-val">{fmtInr(wo.net_post_cost_zerodha_ending_inr)}</div>
                  </div>
                  <div className="mb-tile">
                    <div className="mb-tile-label">5Y CAGR</div>
                    <div className="mb-tile-val mb-sky">{fmtPct(wo.cagr_pct)}</div>
                  </div>
                  <div className="mb-tile">
                    <div className="mb-tile-label">Max Interim DD</div>
                    <div className="mb-tile-val mb-neg">{wo.max_interim_drawdown_pct != null ? `${wo.max_interim_drawdown_pct.toFixed(1)}%` : '—'}</div>
                  </div>
                </div>
              )}
            </div>

            <MiniPriceChart series={data.monthly_price_series} entryDate={wo?.entry_date} exitDate={wo?.exit_date} />
          </div>

          {/* Attribution & Independent Skeptic */}
          <div className="mb-grid-2">
            <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="mb-section-title">
                <FileText size={14} className="mb-pos" />
                Wealth Creation Attribution (Earnings vs Re-Rating)
              </div>
              {attr ? (
                <>
                  <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                    <span className="mb-badge mb-badge-sky">{attr.framework}</span>
                    <span style={{ fontSize: 11.5, color: '#94a3b8' }}>{attr.summary}</span>
                  </div>
                  <div className="mb-grid-3" style={{ gap: 8 }}>
                    {Object.entries(attr)
                      .filter(([k, v]) => !['framework', 'summary', 'notes'].includes(k) && (typeof v === 'number' || typeof v === 'string'))
                      .slice(0, 9)
                      .map(([k, v]) => (
                        <div key={k} className="mb-tile">
                          <div className="mb-tile-label" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {k.replace(/_/g, ' ')}
                          </div>
                          <div className="mb-tile-val" style={{ fontSize: 12 }}>
                            {typeof v === 'number' ? v.toFixed(2) : String(v)}
                          </div>
                        </div>
                      ))}
                  </div>
                </>
              ) : (
                <div className="mb-muted" style={{ fontSize: 12 }}>Attribution requires both entry-date and exit-date PIT XBRL filings.</div>
              )}
            </div>

            <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="mb-section-title">
                <ShieldAlert size={14} className="mb-neg" />
                Independent Skeptic Report (10-Axis Challenge)
              </div>
              {skep ? (
                <>
                  <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                    <span className={verdictBadgeClass(skepVerdict)}>{skepVerdict}</span>
                    <span className="mb-badge">Completeness: {skep.data_completeness_pct ?? '—'}%</span>
                    {skep.hard_red_flags_count != null && (
                      <span className="mb-badge mb-badge-rose">Hard Red Flags: {skep.hard_red_flags_count}</span>
                    )}
                  </div>
                  {skep.objections?.length > 0 ? (
                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 11.5, color: '#fecdd3', display: 'flex', flexDirection: 'column', gap: 5 }}>
                      {skep.objections.map((o: any, idx: number) => (
                        <li key={idx}>
                          {typeof o === 'string' ? o : `[${o.severity || o.axis}] ${o.reason || o.detail || JSON.stringify(o)}`}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <div className="mb-pos" style={{ fontSize: 12 }}>No hard Skeptic rejection triggers detected on verified PIT filings.</div>
                  )}
                </>
              ) : (
                <div className="mb-muted" style={{ fontSize: 12 }}>No Skeptic report persisted yet for this symbol.</div>
              )}
            </div>
          </div>

          {/* Earliest Publicly-Knowable Inflection Point (Workstream 4) */}
          {hd?.earliest_inflection_point && (
            <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10, borderColor: 'rgba(16, 185, 129, 0.28)' }}>
              <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div className="mb-section-title mb-pos">
                  Earliest Publicly-Knowable Business / Financial Inflection Point
                </div>
                <span className={hd.earliest_inflection_point.status === 'DETECTED_FROM_PRIMARY_PIT_FILINGS' ? 'mb-badge mb-badge-emerald' : 'mb-badge mb-badge-amber'}>
                  {hd.earliest_inflection_point.earliest_signal_type || hd.earliest_inflection_point.status}
                </span>
              </div>
              <div style={{ fontSize: 12, color: '#e2e8f0', lineHeight: 1.5 }}>
                {hd.earliest_inflection_point.earliest_signal_detail}
              </div>
              {hd.earliest_inflection_point.investor_knowability_note && (
                <div className="mb-mono mb-sky" style={{ fontSize: 11 }}>
                  {hd.earliest_inflection_point.investor_knowability_note}
                </div>
              )}
              {(hd.earliest_inflection_point.inflection_timeline || []).length > 1 && (
                <div className="mb-grid-3" style={{ gap: 8 }}>
                  {hd.earliest_inflection_point.inflection_timeline.slice(0, 6).map((sig: any, idx: number) => (
                    <div key={idx} className="mb-tile">
                      <div className="mb-mono mb-amber" style={{ fontSize: 10 }}>{sig.broadcast_date} · {sig.signal_type}</div>
                      <div style={{ fontSize: 11, color: '#cbd5e1', marginTop: 3 }}>{sig.detail}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 3-Column Knowability Separation */}
          {hd && (
            <div className="mb-grid-3">
              {[
                { title: '1. Before Rally (PIT ≤ Entry)', color: '#34d399', items: hd.before_rally_knowable_signals || [] },
                { title: '2. During Rally (Realized Drivers)', color: '#38bdf8', items: hd.ranked_wealth_creation_drivers || [] },
                { title: '3. Hindsight Only (Never Screened)', color: '#fbbf24', items: hd.hindsight_only_disclosures || [] },
              ].map((blk) => (
                <div key={blk.title} className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div style={{ fontSize: 11.5, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em', color: blk.color }}>
                    {blk.title}
                  </div>
                  {blk.items.length === 0 ? (
                    <div className="mb-subtle" style={{ fontSize: 11.5 }}>No verified records in this bucket (missing stays &quot;not found&quot;).</div>
                  ) : (
                    blk.items.map((it: any, i: number) => (
                      <div key={i} className="mb-tile" style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                          <span style={{ fontSize: 11.5, fontWeight: 600, color: '#f1f5f9' }}>
                            {it.driver_title || it.signal || it.title || 'Hindsight Boundary'}
                          </span>
                          {it.confidence_tier && (
                            <span className={evidenceBadgeClass(it.confidence_tier)} style={{ fontSize: 9, padding: '1px 6px' }}>
                              {it.confidence_tier}
                            </span>
                          )}
                        </div>
                        <div style={{ fontSize: 11.5, color: '#cbd5e1', lineHeight: 1.45 }}>
                          {it.supporting_metric || it.note || it.value_display || it.evidence}
                        </div>
                        {(it.event_or_broadcast_date || it.dated_source_link) && (
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 10, color: '#647892' }} className="mb-mono">
                            <span>{it.event_or_broadcast_date || ''}</span>
                            {it.dated_source_link && (
                              <a href={it.dated_source_link} target="_blank" rel="noreferrer" className="mb-sky">
                                NSE Filing <ExternalLink size={9} />
                              </a>
                            )}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>
              ))}
            </div>
          )}

          {/* Annual Financial Progression */}
          {hd && hd.annual_financial_evolution?.length > 0 && (
            <div className="mb-panel-flush">
              <div style={{ padding: '12px 16px' }} className="mb-section-title">
                Verified Annual PIT Financial Progression (Official NSE Ind-AS XBRL · ₹ Cr)
              </div>
              <div className="mb-table-wrap">
                <table className="mb-table">
                  <thead>
                    <tr>
                      <th>Period End</th>
                      <th>Broadcast</th>
                      <th>Basis</th>
                      <th className="num">Revenue</th>
                      <th className="num">OPM %</th>
                      <th className="num">PAT</th>
                      <th className="num">EPS</th>
                      <th className="num">Net Worth</th>
                      <th className="num">Total Debt</th>
                      <th className="num">CFO</th>
                    </tr>
                  </thead>
                  <tbody>
                    {hd.annual_financial_evolution.map((r: any, idx: number) => (
                      <tr key={idx}>
                        <td className="mb-mono mb-bold">{r.period_end_date}</td>
                        <td className="mb-mono mb-muted">{r.broadcast_date}</td>
                        <td className="mb-mono mb-muted">{r.statement_type}</td>
                        <td className="num">{fmtCr(r.revenue_cr)}</td>
                        <td className="num mb-sky">{fmtPct(r.opm_pct, 1, false)}</td>
                        <td className={`num ${(r.pat_cr ?? 0) >= 0 ? 'mb-pos' : 'mb-neg'}`}>{fmtCr(r.pat_cr)}</td>
                        <td className="num">{fmtNum(r.eps_basic)}</td>
                        <td className="num">{fmtCr(r.net_worth_cr)}</td>
                        <td className="num mb-amber">{fmtCr(r.total_debt_cr)}</td>
                        <td className="num">{fmtCr(r.cfo_cr)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Shareholding & Matched Controls */}
          {hd && (hd.shareholding_evolution?.length > 0 || hd.matched_non_winner_comparison?.length > 0) && (
            <div className="mb-grid-2">
              {hd.shareholding_evolution?.length > 0 && (
                <div className="mb-panel-flush">
                  <div style={{ padding: '12px 16px' }} className="mb-section-title">PIT Ownership Evolution (NSE SHP XBRL)</div>
                  <div className="mb-table-wrap">
                    <table className="mb-table">
                      <thead>
                        <tr>
                          <th>Period</th>
                          <th className="num">Promoter</th>
                          <th className="num">Pledge</th>
                          <th className="num">FII</th>
                          <th className="num">DII</th>
                          <th className="num">MF</th>
                        </tr>
                      </thead>
                      <tbody>
                        {hd.shareholding_evolution.slice(-10).map((s: any, idx: number) => (
                          <tr key={idx}>
                            <td className="mb-mono mb-muted">{s.period_end_date}</td>
                            <td className="num mb-bold">{fmtPct(s.promoter_pct, 1, false)}</td>
                            <td className="num mb-amber">{fmtPct(s.pledged_pct, 1, false)}</td>
                            <td className="num mb-sky">{fmtPct(s.fii_pct, 1, false)}</td>
                            <td className="num mb-pos">{fmtPct(s.dii_pct, 1, false)}</td>
                            <td className="num">{fmtPct(s.mf_pct, 1, false)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {hd.matched_non_winner_comparison?.length > 0 && (
                <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div className="mb-section-title">Matched Non-Winner Controls (Same Era &amp; Sector)</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {hd.matched_non_winner_comparison.map((mc: any, idx: number) => (
                      <div key={idx} className="mb-tile" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                        <button type="button" onClick={() => onChangeSymbol(mc.control_symbol)} className="mb-link-btn">
                          {mc.control_symbol}
                        </button>
                        <span className="mb-badge">{fmtTierLabel(mc.control_outcome_label)}</span>
                        <span className="mb-mono mb-neg" style={{ fontWeight: 700 }}>{fmtMult(mc.control_5y_multiple)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Material Announcements */}
          {hd && ((hd.announcements_during_rally?.length || 0) + (hd.announcements_before_rally?.length || 0)) > 0 && (
            <div className="mb-panel-flush">
              <div style={{ padding: '12px 16px' }} className="mb-section-title">
                Material Official NSE Announcements &amp; Post-Event Reactions (1D / 5D / 20D / 60D / 120D)
              </div>
              <div className="mb-table-wrap">
                <table className="mb-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Category</th>
                      <th>Headline</th>
                      <th className="num">1D</th>
                      <th className="num">5D</th>
                      <th className="num">20D</th>
                      <th className="num">60D</th>
                      <th className="num">120D</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...(hd.announcements_before_rally || []).slice(0, 6), ...(hd.announcements_during_rally || []).slice(0, 14)].map((a: any, i: number) => (
                      <tr key={i}>
                        <td className="mb-mono mb-muted" style={{ whiteSpace: 'nowrap' }}>{a.broadcast_date}</td>
                        <td><span className="mb-badge mb-badge-amber">{a.event_category}</span></td>
                        <td style={{ maxWidth: 420, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {a.attachment_url ? (
                            <a href={a.attachment_url} target="_blank" rel="noreferrer" className="mb-sky">{a.headline}</a>
                          ) : (
                            a.headline
                          )}
                        </td>
                        {(['ret_1d_pct', 'ret_5d_pct', 'ret_20d_pct', 'ret_60d_pct', 'ret_120d_pct'] as const).map((k) => (
                          <td key={k} className={`num ${(a[k] ?? 0) >= 0 ? 'mb-pos' : 'mb-neg'}`}>
                            {a[k] != null ? fmtPct(a[k], 1) : '—'}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* All Verified 5Y Cohorts */}
          {data.cohorts?.length > 0 && (
            <div className="mb-panel-flush">
              <div style={{ padding: '12px 16px' }} className="mb-section-title">All Verified 5-Year Cohorts for {data.identity.symbol}</div>
              <div className="mb-table-wrap">
                <table className="mb-table">
                  <thead>
                    <tr>
                      <th>Cohort</th>
                      <th>Entry → Exit</th>
                      <th className="num">Multiple</th>
                      <th className="num">CAGR</th>
                      <th className="num">Peak</th>
                      <th className="num">Max DD</th>
                      <th>Tier</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.cohorts.map((c, idx) => (
                      <tr key={idx}>
                        <td className="mb-bold">{c.cohort_type}</td>
                        <td className="mb-mono mb-muted">{c.entry_date} → {c.exit_date}</td>
                        <td className="num mb-bold">{fmtMult(c.terminal_wealth_multiple)}</td>
                        <td className="num mb-pos">{fmtPct(c.cagr_pct)}</td>
                        <td className="num mb-amber">{fmtMult(c.peak_wealth_multiple)}</td>
                        <td className="num mb-neg">{c.max_interim_drawdown_pct != null ? `${c.max_interim_drawdown_pct.toFixed(1)}%` : '—'}</td>
                        <td><span className={tierBadgeClass(c.terminal_tier)}>{fmtTierLabel(c.terminal_tier)}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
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
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="mb-toolbar">
        <div className="mb-toolbar-group">
          <span className="mb-muted" style={{ fontSize: 12 }}>Comparing ({symbols.length}/6):</span>
          {symbols.map((s) => (
            <span key={s} className="mb-badge mb-badge-sky" style={{ padding: '3px 8px' }}>
              {s}
              <button
                type="button"
                onClick={() => onSetSymbols(symbols.filter((x) => x !== s))}
                style={{ background: 'transparent', border: 'none', padding: 0, color: 'inherit', marginLeft: 3 }}
              >
                <X size={11} />
              </button>
            </span>
          ))}
        </div>
        <form onSubmit={addSymbol} className="mb-toolbar-group">
          <input
            type="text"
            value={addInput}
            onChange={(e) => setAddInput(e.target.value.toUpperCase())}
            placeholder="Add symbol…"
            className="mb-mono"
            style={{ width: 135 }}
          />
          <button type="submit" disabled={symbols.length >= 6} className="mb-btn mb-btn-emerald">
            <Plus size={12} /> Add
          </button>
        </form>
      </div>

      {loading ? (
        <div className="mb-panel mb-empty">Loading side-by-side comparison…</div>
      ) : items.length === 0 ? (
        <div className="mb-panel mb-empty">Add 2–6 symbols above to compare pre-rally DNA, 5Y outcomes, and valuation attribution side by side.</div>
      ) : (
        <div className="mb-panel-flush">
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th style={{ width: 190 }}>Metric</th>
                  {items.map((co) => (
                    <th key={co.identity.symbol} style={{ minWidth: 160 }}>
                      <button type="button" onClick={() => onOpenCompany(co.identity.symbol)} className="mb-link-btn">
                        {co.identity.symbol}
                      </button>
                      <div style={{ fontSize: 10, color: '#7c90ac', fontWeight: 400, marginTop: 2 }}>{co.identity.sector}</div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {[
                  { label: '5Y Terminal Multiple', fn: (c: MbCompanyDossierResponse) => fmtMult(c.historical_dossier?.wealth_outcome_5y?.terminal_wealth_multiple ?? c.cohorts?.[0]?.terminal_wealth_multiple) },
                  { label: '5Y CAGR', fn: (c: MbCompanyDossierResponse) => fmtPct(c.historical_dossier?.wealth_outcome_5y?.cagr_pct ?? c.cohorts?.[0]?.cagr_pct) },
                  { label: 'Max Interim Drawdown', fn: (c: MbCompanyDossierResponse) => fmtPct(c.historical_dossier?.wealth_outcome_5y?.max_interim_drawdown_pct ?? c.cohorts?.[0]?.max_interim_drawdown_pct, 1, false) },
                  { label: 'Entry PIT Market Cap', fn: (c: MbCompanyDossierResponse) => fmtCr(c.historical_dossier?.pit_snapshot_at_entry?.market_cap_cr) },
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
                  <tr key={row.label}>
                    <td className="mb-muted" style={{ fontWeight: 600 }}>{row.label}</td>
                    {items.map((co) => (
                      <td key={co.identity.symbol} className="mb-mono">{row.fn(co)}</td>
                    ))}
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
