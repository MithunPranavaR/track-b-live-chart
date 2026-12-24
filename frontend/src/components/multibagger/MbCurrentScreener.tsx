import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Search,
  Sparkles,
} from 'lucide-react';
import {
  getMbCandidates,
  getMbCandidatesCsvUrl,
  type MbCandidatesResponse,
} from '../../lib/multibagger-api';
import { fmtCr, fmtMult, fmtNum, fmtPct, verdictBadgeClass } from './mb-utils';

export const MbCurrentScreenerSection: React.FC<{
  initialWinnerFilter?: string;
  onOpenCompany: (sym: string) => void;
}> = ({ initialWinnerFilter, onOpenCompany }) => {
  const [segment, setSegment] = useState<'MAINBOARD' | 'SME'>('MAINBOARD');
  const [view, setView] = useState<'ALL' | 'COMMON_PASS' | 'COMBINED_OVERLAP' | 'WINNER_SCREENER'>(
    initialWinnerFilter ? 'WINNER_SCREENER' : 'ALL',
  );
  const [winnerSym, setWinnerSym] = useState<string>(initialWinnerFilter || '');
  const [sector, setSector] = useState<string>('ALL');
  const [mcapBand, setMcapBand] = useState<string>('ALL');
  const [verdict, setVerdict] = useState<string>('ALL');
  const [minScore, setMinScore] = useState<string>('');
  const [minComp, setMinComp] = useState<string>('');
  const [search, setSearch] = useState<string>('');
  const [page, setPage] = useState<number>(1);
  const [expandedSym, setExpandedSym] = useState<string | null>(null);
  const [data, setData] = useState<MbCandidatesResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  useEffect(() => {
    if (initialWinnerFilter) {
      setView('WINNER_SCREENER');
      setWinnerSym(initialWinnerFilter);
      setPage(1);
    }
  }, [initialWinnerFilter]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getMbCandidates({
        segment,
        view,
        winner_symbol: view === 'WINNER_SCREENER' && winnerSym ? winnerSym : undefined,
        sector,
        mcap_band: mcapBand,
        skeptic_verdict: verdict,
        min_score: minScore !== '' ? Number(minScore) : null,
        min_completeness: minComp !== '' ? Number(minComp) : null,
        search: search.trim() || undefined,
        page,
        page_size: 25,
      });
      setData(res);
    } finally {
      setLoading(false);
    }
  }, [segment, view, winnerSym, sector, mcapBand, verdict, minScore, minComp, search, page]);

  useEffect(() => {
    load();
  }, [load]);

  const totalPages = Math.max(1, Math.ceil((data?.total || 0) / (data?.page_size || 25)));

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* Slim Governance Banner + Segment Toggle */}
      <div className="mb-notice">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <AlertTriangle size={14} className="mb-amber" style={{ flexShrink: 0 }} />
          <span>
            <strong className="mb-amber">{data?.ranking_label || 'EXPERIMENTAL_RESEARCH_RANKING'}</strong>
            {' '}({data?.score_version || 'MULTIBAGGER_RESEARCH_SCORE_V1'}) — 15-dimension research similarity &amp; evidence score with Skeptic override.{' '}
            <strong>Never a guaranteed 5x probability.</strong>
          </span>
        </div>
        <div className="mb-seg">
          <button
            type="button"
            onClick={() => { setSegment('MAINBOARD'); setPage(1); }}
            className={`mb-seg-btn ${segment === 'MAINBOARD' ? 'is-active' : ''}`}
          >
            Mainboard NSE
          </button>
          <button
            type="button"
            onClick={() => { setSegment('SME'); setPage(1); }}
            className={`mb-seg-btn ${segment === 'SME' ? 'is-active-violet' : ''}`}
          >
            SME Separate Lane
          </button>
        </div>
      </div>

      {/* View Modes & Filters */}
      <div className="mb-panel" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div className="mb-seg" style={{ flexWrap: 'wrap' }}>
            {(
              [
                { id: 'ALL', label: 'All Ranked' },
                { id: 'COMMON_PASS', label: 'Common DNA Pass' },
                { id: 'COMBINED_OVERLAP', label: 'Combined Overlap (Common + ≥2 Winners)' },
                { id: 'WINNER_SCREENER', label: 'By Winner Screener' },
              ] as const
            ).map((v) => (
              <button
                key={v.id}
                type="button"
                onClick={() => { setView(v.id); setPage(1); }}
                className={`mb-seg-btn ${view === v.id ? 'is-active-emerald' : ''}`}
              >
                {v.label}
              </button>
            ))}
          </div>

          <div className="mb-toolbar-group">
            <span className="mb-badge">{data ? `${data.total.toLocaleString('en-IN')} candidates` : '—'}</span>
            <a href={getMbCandidatesCsvUrl(segment)} className="mb-btn mb-btn-emerald">
              <Download size={12} /> Export CSV
            </a>
          </div>
        </div>

        <div className="mb-toolbar-group">
          {view === 'WINNER_SCREENER' && (
            <input
              type="text"
              value={winnerSym}
              onChange={(e) => { setWinnerSym(e.target.value.toUpperCase()); setPage(1); }}
              placeholder="Winner symbol (e.g. GRAVITA)"
              className="mb-mono"
              style={{ width: 175 }}
            />
          )}

          <select value={sector} onChange={(e) => { setSector(e.target.value); setPage(1); }} style={{ maxWidth: 180 }}>
            <option value="ALL">All Sectors</option>
            {(data?.sectors || []).map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>

          <select value={mcapBand} onChange={(e) => { setMcapBand(e.target.value); setPage(1); }}>
            <option value="ALL">All MCap Bands</option>
            <option value="LARGE_CAP">Large Cap (&gt;₹20k Cr)</option>
            <option value="MID_CAP">Mid Cap (₹5k–20k Cr)</option>
            <option value="SMALL_CAP">Small Cap (₹500–5k Cr)</option>
            <option value="MICRO_CAP">Micro Cap (&lt;₹500 Cr)</option>
          </select>

          <select value={verdict} onChange={(e) => { setVerdict(e.target.value); setPage(1); }}>
            <option value="ALL">All Skeptic Verdicts</option>
            {(data?.verdicts || []).map((v) => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>

          <input
            type="number"
            placeholder="Min Score"
            value={minScore}
            onChange={(e) => { setMinScore(e.target.value); setPage(1); }}
            style={{ width: 95 }}
          />

          <input
            type="number"
            placeholder="Min Compl %"
            value={minComp}
            onChange={(e) => { setMinComp(e.target.value); setPage(1); }}
            style={{ width: 108 }}
          />

          <div className="mb-search-wrap">
            <Search size={12} />
            <input
              type="text"
              placeholder="Search symbol / name…"
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              className="mb-search-input"
            />
          </div>
        </div>
      </div>

      {/* Candidate Table */}
      <div className="mb-panel-flush">
        <div className="mb-table-wrap">
          <table className="mb-table">
            <thead>
              <tr>
                <th style={{ width: 28 }}></th>
                <th>Rank</th>
                <th>Company</th>
                <th>Sector / Band</th>
                <th className="num">Market Cap</th>
                <th className="num">Research Score</th>
                <th className="num">Completeness</th>
                <th className="ctr">Common / Winners</th>
                <th>Skeptic Verdict</th>
                <th className="num">Dossier</th>
              </tr>
            </thead>
            <tbody>
              {loading && !data?.items?.length ? (
                <tr><td colSpan={10} className="mb-empty">Loading current NSE candidate rankings…</td></tr>
              ) : !data?.items?.length ? (
                <tr><td colSpan={10} className="mb-empty">No candidates match these filters in {segment}.</td></tr>
              ) : (
                data.items.map((c) => {
                  const open = expandedSym === c.symbol;
                  return (
                    <React.Fragment key={c.symbol}>
                      <tr className="is-clickable" onClick={() => setExpandedSym(open ? null : c.symbol)}>
                        <td className="mb-muted">{open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</td>
                        <td className="mb-mono mb-muted">
                          #{c.overall_rank}
                          {c.rank_change_vs_prior != null && c.rank_change_vs_prior !== 0 && (
                            <span className={c.rank_change_vs_prior > 0 ? 'mb-pos' : 'mb-neg'} style={{ fontSize: 10, marginLeft: 4 }}>
                              {c.rank_change_vs_prior > 0 ? `▲${c.rank_change_vs_prior}` : `▼${Math.abs(c.rank_change_vs_prior)}`}
                            </span>
                          )}
                        </td>
                        <td>
                          <div className="mb-mono mb-bold">{c.symbol}</div>
                          <div style={{ fontSize: 10.5, color: '#7c90ac', maxWidth: 210, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {c.legal_name}
                          </div>
                        </td>
                        <td>
                          <div style={{ fontSize: 11.5, color: '#cbd5e1', maxWidth: 165, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {c.sector}
                          </div>
                          <div className="mb-mono mb-subtle" style={{ fontSize: 9.5 }}>{c.market_cap_band || 'UNCLASSIFIED'}</div>
                        </td>
                        <td className="num">{fmtCr(c.market_cap_cr)}</td>
                        <td className="num">
                          <span className="mb-sky" style={{ fontWeight: 700, fontSize: 13 }}>{c.composite_score.toFixed(1)}</span>
                          <span className="mb-subtle">/100</span>
                        </td>
                        <td className="num">
                          <span className={c.data_completeness_pct >= 80 ? 'mb-pos' : c.data_completeness_pct >= 40 ? 'mb-amber' : 'mb-subtle'}>
                            {c.data_completeness_pct.toFixed(0)}%
                          </span>
                        </td>
                        <td className="ctr mb-mono" style={{ fontSize: 11 }}>
                          <span className={c.passes_common_screener ? 'mb-pos' : 'mb-subtle'}>
                            {c.passes_common_screener ? 'COMMON✓' : '—'}
                          </span>
                          <span className="mb-subtle"> / </span>
                          <span className="mb-amber">{c.matched_winner_screeners_count} win</span>
                        </td>
                        <td><span className={verdictBadgeClass(c.skeptic_verdict)}>{c.skeptic_verdict}</span></td>
                        <td className="num">
                          <button
                            type="button"
                            onClick={(e) => { e.stopPropagation(); onOpenCompany(c.symbol); }}
                            className="mb-btn mb-btn-xs"
                          >
                            Dossier <ExternalLink size={10} />
                          </button>
                        </td>
                      </tr>

                      {open && (
                        <tr className="mb-drawer-row">
                          <td colSpan={10} style={{ padding: 0 }}>
                            <div className="mb-drawer">
                              <div className="mb-grid-3">
                                {/* 15-Dimension Visual Bars */}
                                <div className="mb-tile" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                                  <div className="mb-sky" style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', display: 'flex', alignItems: 'center', gap: 5 }}>
                                    <Sparkles size={11} /> 15-Dimension Score Breakdown
                                  </div>
                                  <div className="mb-grid-2" style={{ gap: 5 }}>
                                    {Object.entries(c.dimension_scores || {}).map(([k, v]) => (
                                      <div key={k} className="mb-dim-row">
                                        <div className="mb-dim-top">
                                          <span className="mb-muted" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', paddingRight: 4 }}>
                                            {k.replace(/_/g, ' ')}
                                          </span>
                                          <span className={v == null ? 'mb-subtle' : v >= 70 ? 'mb-pos' : v >= 45 ? 'mb-amber' : 'mb-neg'}>
                                            {v == null ? 'N/A' : v.toFixed(0)}
                                          </span>
                                        </div>
                                        <div className="mb-bar-track">
                                          <div
                                            className="mb-bar-fill"
                                            style={{
                                              width: `${v == null ? 0 : Math.min(100, Math.max(3, v))}%`,
                                              background: v == null ? 'transparent' : v >= 70 ? '#34d399' : v >= 45 ? '#fbbf24' : '#fb7185',
                                            }}
                                          />
                                        </div>
                                      </div>
                                    ))}
                                  </div>
                                </div>

                                {/* Closest Analogues & Fundamentals */}
                                <div className="mb-tile" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                                  <div className="mb-pos" style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase' }}>
                                    Closest Historical 5x+ Analogues &amp; Current PIT Snapshot
                                  </div>
                                  <div className="mb-chips-wrap">
                                    {(c.closest_historical_analogues || []).map((a) => (
                                      <button key={a.symbol} type="button" onClick={() => onOpenCompany(a.symbol)} className="mb-chip mb-chip-emerald">
                                        <strong>{a.symbol}</strong> ({fmtMult(a.multiple_5y)})
                                      </button>
                                    ))}
                                  </div>
                                  <div className="mb-grid-3" style={{ gap: 6 }}>
                                    {[
                                      ['P/E', fmtNum(c.pit_snapshot?.pe_ratio, 1)],
                                      ['ROE %', fmtPct(c.pit_snapshot?.roe_pct, 1, false)],
                                      ['D/E', fmtNum(c.pit_snapshot?.debt_to_equity, 2)],
                                      ['Promoter %', fmtPct(c.pit_snapshot?.promoter_pct, 1, false)],
                                      ['Rev YoY', fmtPct(c.pit_snapshot?.revenue_yoy_pct, 1)],
                                      ['1Y RS vs N500', fmtPct(c.price_context?.rs_1y_vs_nifty500_pct, 1)],
                                    ].map(([lbl, val]) => (
                                      <div key={lbl} style={{ padding: '6px 8px', borderRadius: 6, background: 'rgba(15, 23, 42, 0.7)' }}>
                                        <div className="mb-tile-label">{lbl}</div>
                                        <div className="mb-mono mb-bold" style={{ fontSize: 11.5 }}>{val}</div>
                                      </div>
                                    ))}
                                  </div>
                                  {c.missing_data?.length > 0 && (
                                    <div className="mb-amber" style={{ fontSize: 10.5 }}>
                                      Missing (never zero-filled): {c.missing_data.slice(0, 6).join(', ')}
                                    </div>
                                  )}
                                </div>

                                {/* Skeptic Audit & Invalidation Triggers */}
                                <div className="mb-tile" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                                  <div className="mb-neg" style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase' }}>
                                    Skeptic Objections &amp; Thesis Invalidation Triggers
                                  </div>
                                  {(c.skeptic_report?.objections || []).length > 0 ? (
                                    <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11, color: '#fecdd3', display: 'flex', flexDirection: 'column', gap: 4 }}>
                                      {c.skeptic_report.objections.slice(0, 4).map((o: any, i: number) => (
                                        <li key={i}>{typeof o === 'string' ? o : o.reason || o.detail || JSON.stringify(o)}</li>
                                      ))}
                                    </ul>
                                  ) : (
                                    <div className="mb-pos" style={{ fontSize: 11.5 }}>No hard Skeptic rejection triggers.</div>
                                  )}
                                  {c.invalidation_triggers?.length > 0 && (
                                    <div style={{ paddingTop: 8, borderTop: '1px solid rgba(148, 163, 184, 0.14)' }}>
                                      <div className="mb-muted" style={{ fontSize: 10.5, fontWeight: 700, marginBottom: 4 }}>What Breaks This Thesis:</div>
                                      <ul style={{ margin: 0, paddingLeft: 16, fontSize: 10.5, color: '#cbd5e1', display: 'flex', flexDirection: 'column', gap: 3 }}>
                                        {c.invalidation_triggers.slice(0, 4).map((t, i) => (
                                          <li key={i}>{t}</li>
                                        ))}
                                      </ul>
                                    </div>
                                  )}
                                </div>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        <div className="mb-pager">
          <span>Page <strong className="mb-mono">{page}</strong> of <strong className="mb-mono">{totalPages}</strong></span>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} className="mb-btn mb-btn-xs">
              <ChevronLeft size={12} /> Prev
            </button>
            <button type="button" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))} className="mb-btn mb-btn-xs">
              Next <ChevronRight size={12} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
