import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Search,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react';
import {
  getMbWinners,
  getMbWinnersCsvUrl,
  type MbOverviewResponse,
  type MbWinnersResponse,
} from '../../lib/multibagger-api';
import { fmtInr, fmtMult, fmtPct, fmtTierLabel, tierBadgeClass } from './mb-utils';

export const MbOverviewSection: React.FC<{
  overview: MbOverviewResponse | null;
  onOpenCompany: (symbol: string) => void;
  onJumpTab: (tab: string) => void;
}> = ({ overview, onOpenCompany, onJumpTab }) => {
  if (!overview) {
    return <div className="mb-panel mb-empty">Loading Multibagger Lab overview…</div>;
  }
  const uc = overview.universe_counts;
  const wa = overview.discovery_summary.window_a_2021_2026;
  const wb = overview.discovery_summary.window_b_trailing_5y;
  const oos17 = overview.discovery_summary.earlier_oos_2017_2022;
  const oos16 = overview.discovery_summary.earlier_oos_2016_2021;
  const audit20 = overview.twenty_card_audit_summary;
  const cands = overview.current_candidates_summary || {};
  const scopeObj = overview.discovery_summary.universe_scope;
  const ob = (w: typeof wa, k: string) => w?.outcome_breakdown?.[k] ?? 0;
  const count2x = (w: typeof wa) =>
    w ? ob(w, 'TWO_BAGGER') + ob(w, 'THREE_BAGGER') + ob(w, 'FIVE_YEAR_PATH_5X') + w.terminal_5x_plus_count : 0;
  const count10x = (w: typeof wa) =>
    w ? ob(w, 'FIVE_YEAR_TERMINAL_10X') + ob(w, 'FIVE_YEAR_TERMINAL_20X') + ob(w, 'FIVE_YEAR_TERMINAL_30X_PLUS') : 0;
  const count20x = (w: typeof wa) =>
    w ? ob(w, 'FIVE_YEAR_TERMINAL_20X') + ob(w, 'FIVE_YEAR_TERMINAL_30X_PLUS') : 0;
  const count30x = (w: typeof wa) => (w ? ob(w, 'FIVE_YEAR_TERMINAL_30X_PLUS') : 0);
  const countTempFail = (w: typeof wa) => (w ? ob(w, 'FIVE_YEAR_PATH_5X') + ob(w, 'FAILED_MULTIBAGGER_ATTEMPT') : 0);
  const countNeg = (w: typeof wa) =>
    w ? ob(w, 'CAPITAL_DESTRUCTION') + ob(w, 'NEGATIVE_RETURN') + ob(w, 'DELISTED_OR_SUSPENDED') : 0;
  const vb = (cands.skeptic_verdict_breakdown || {}) as Record<string, number>;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Slim Honest Research Status Strip */}
      <div className="mb-notice">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <AlertTriangle size={14} className="mb-amber" style={{ flexShrink: 0 }} />
          <span>
            <strong className="mb-amber">{overview.model_validation_status.overall_ranking_label}</strong>
            {' — '}Research similarity &amp; evidence ranking only (never a 5x guarantee). Exact whole-share ₹1,00,000 net-of-cost Zerodha CNC cohorts.
          </span>
        </div>
        {scopeObj?.survivorship_status_2021_2026 && (
          <span className="mb-badge mb-badge-emerald">{scopeObj.survivorship_status_2021_2026}</span>
        )}
      </div>

      {/* Executive KPI Cards */}
      <div className="mb-kpi-grid">
        <div className="mb-kpi-card">
          <div className="mb-kpi-label">NSE Universe Master</div>
          <div className="mb-kpi-value">{uc.total_entities.toLocaleString('en-IN')}</div>
          <div className="mb-kpi-sub">{uc.mainboard_active} active · {uc.mainboard_delisted_or_merged} delisted · {uc.sme_separate_lane} SME</div>
        </div>
        <div className="mb-kpi-card accent-emerald">
          <div className="mb-kpi-label">Win A (2021–26) 5x+</div>
          <div className="mb-kpi-value mb-pos">{wa ? wa.terminal_5x_plus_count : '—'}</div>
          <div className="mb-kpi-sub">{wa ? `${wa.historical_5x_base_rate_pct}% base rate of ${wa.matured_companies} cos` : 'Pending'}</div>
        </div>
        <div className="mb-kpi-card accent-amber">
          <div className="mb-kpi-label">10x / 20x / 30x+</div>
          <div className="mb-kpi-value mb-amber">{wa ? `${count10x(wa)} / ${count20x(wa)} / ${count30x(wa)}` : '—'}</div>
          <div className="mb-kpi-sub">{wa ? `Temp 5x faded / failed: ${countTempFail(wa)}` : '—'}</div>
        </div>
        <div className="mb-kpi-card">
          <div className="mb-kpi-label">Nifty 500 5Y Benchmark</div>
          <div className="mb-kpi-value mb-sky">{fmtMult(wa?.nifty_500_5y_multiple)}</div>
          <div className="mb-kpi-sub">2017–22 N500: {fmtMult(oos17?.nifty_500_5y_multiple)}</div>
        </div>
        <div className="mb-kpi-card accent-violet">
          <div className="mb-kpi-label">PIT XBRL &amp; Dossiers</div>
          <div className="mb-kpi-value">{uc.companies_with_pit_financials}</div>
          <div className="mb-kpi-sub">{uc.companies_with_pit_shareholding} SHP · {uc.researched_winner_dossiers} dossiers · {uc.individual_winner_screeners} screeners</div>
        </div>
        <div className="mb-kpi-card accent-emerald">
          <div className="mb-kpi-label">20-Card PIT Audit</div>
          <div className="mb-kpi-value mb-pos">{audit20.cards_audited > 0 ? `${audit20.cards_passed}/${audit20.cards_audited}` : '—'}</div>
          <div className="mb-kpi-sub">PIT leakage violations: {audit20.pit_leakage_violations}</div>
        </div>
        <div className="mb-kpi-card">
          <div className="mb-kpi-label">Current Mainboard Scan</div>
          <div className="mb-kpi-value">{cands.mainboard_evaluated ?? '—'}</div>
          <div className="mb-kpi-sub">{cands.combined_overlap_count ?? 0} overlap · {vb.HIGH_PRIORITY_RESEARCH ?? 0} priority · {vb.REJECTED ?? 0} rejected</div>
        </div>
      </div>

      {/* Historical 5Y Cohort Windows Table (Base Rate & Failures FIRST) */}
      <div className="mb-panel-flush">
        <div style={{ padding: '14px 16px 10px', display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div>
            <div className="mb-section-title">
              <TrendingUp size={14} className="mb-pos" />
              Matured 5-Year Historical Cohorts — Base Rates, Failures &amp; Nifty 500 Benchmark
            </div>
            <div className="mb-section-sub">
              Exact 5-year anniversary windows including delisted/merged companies and failed 5x attempts.
            </div>
          </div>
          <button type="button" onClick={() => onJumpTab('winners')} className="mb-btn mb-btn-primary">
            Explore All Winners →
          </button>
        </div>

        <div className="mb-table-wrap">
          <table className="mb-table">
            <thead>
              <tr>
                <th>Cohort Window</th>
                <th className="num">Matured N</th>
                <th className="num">5x+ Base Rate</th>
                <th className="num">2x+</th>
                <th className="num">5x+</th>
                <th className="num">10x+</th>
                <th className="num">20x+</th>
                <th className="num">Temp 5x / Failed</th>
                <th className="num">Flat / &lt;2x</th>
                <th className="num">Capital Loss</th>
                <th className="num">Nifty 500 5Y</th>
              </tr>
            </thead>
            <tbody>
              {[
                { label: 'Window A · 2021-01-01 → 2026-01-01 (Primary OOS)', w: wa },
                { label: 'Window B · Trailing Exact 5Y (2021-12 → 2026-12)', w: wb },
                { label: 'Earlier OOS · 2017-01-02 → 2022-01-03', w: oos17 },
                { label: 'Earlier OOS · 2016-01-01 → 2021-01-01 (BhavCopy)', w: oos16 },
              ].map(({ label, w }) => (
                <tr key={label}>
                  <td className="mb-bold">{label}</td>
                  <td className="num">{w ? w.matured_companies.toLocaleString('en-IN') : '—'}</td>
                  <td className="num mb-pos" style={{ fontWeight: 700 }}>{w ? `${w.historical_5x_base_rate_pct}%` : '—'}</td>
                  <td className="num mb-sky">{w ? count2x(w) : '—'}</td>
                  <td className="num mb-pos">{w ? w.terminal_5x_plus_count : '—'}</td>
                  <td className="num mb-amber">{w ? count10x(w) : '—'}</td>
                  <td className="num" style={{ color: '#c084fc' }}>{w ? count20x(w) : '—'}</td>
                  <td className="num" style={{ color: '#fb923c' }}>{w ? countTempFail(w) : '—'}</td>
                  <td className="num mb-muted">{w ? ob(w, 'FLAT_OR_UNDERPERFORMER') : '—'}</td>
                  <td className="num mb-neg">{w ? countNeg(w) : '—'}</td>
                  <td className="num mb-sky">{fmtMult(w?.nifty_500_5y_multiple)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Six Reference Benchmark Cards */}
      <div className="mb-panel">
        <div className="mb-panel-head">
          <div>
            <div className="mb-section-title">
              <ShieldCheck size={14} className="mb-amber" />
              Six Reference Benchmarks (Step 1 Exact Whole-Share ₹1,00,000 Verification Seeds)
            </div>
            <div className="mb-section-sub">Click any company card to open its full Forensic Deep Dive dossier.</div>
          </div>
        </div>
        <div className="mb-grid-3">
          {(overview.six_benchmarks_summary || []).map((b) => {
            const cA = b.window_a_2021_to_2026_exact_5y;
            const cB = b.window_b_trailing_exact_5y;
            return (
              <button
                key={b.identity.symbol}
                type="button"
                onClick={() => onOpenCompany(b.identity.symbol)}
                className="mb-card-btn"
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <span className="mb-mono mb-bold" style={{ fontSize: 13 }}>{b.identity.symbol}</span>
                  <span className={tierBadgeClass(cA?.terminal_tier)}>
                    Win A: {fmtMult(cA?.terminal_wealth_multiple)}
                  </span>
                </div>
                <div style={{ fontSize: 11.5, color: '#8fa3be', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {b.identity.legal_name}
                </div>
                <div className="mb-grid-3" style={{ gap: 6 }}>
                  <div className="mb-tile">
                    <div className="mb-tile-label">₹1L → Net</div>
                    <div className="mb-tile-val mb-pos" style={{ fontSize: 11.5 }}>{fmtInr(cA?.net_post_cost_zerodha_ending_inr)}</div>
                  </div>
                  <div className="mb-tile">
                    <div className="mb-tile-label">Win B Trail</div>
                    <div className="mb-tile-val mb-sky" style={{ fontSize: 11.5 }}>{fmtMult(cB?.terminal_wealth_multiple)}</div>
                  </div>
                  <div className="mb-tile">
                    <div className="mb-tile-label">Max DD</div>
                    <div className="mb-tile-val mb-neg" style={{ fontSize: 11.5 }}>
                      {cA?.max_interim_drawdown_pct != null ? `${cA.max_interim_drawdown_pct.toFixed(1)}%` : '—'}
                    </div>
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export const MbHistoricalWinnersSection: React.FC<{
  onOpenCompany: (symbol: string) => void;
  onAddToCompare: (symbol: string) => void;
}> = ({ onOpenCompany, onAddToCompare }) => {
  const [cohortType, setCohortType] = useState<string>('WINDOW_A_2021_TO_2026_EXACT_5Y');
  const [tier, setTier] = useState<string>('ALL');
  const [sector, setSector] = useState<string>('ALL');
  const [status, setStatus] = useState<string>('ALL');
  const [minMult, setMinMult] = useState<string>('');
  const [search, setSearch] = useState<string>('');
  const [sortBy, setSortBy] = useState<string>('terminal_wealth_multiple');
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc');
  const [page, setPage] = useState<number>(1);
  const [data, setData] = useState<MbWinnersResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getMbWinners({
        cohort_type: cohortType,
        tier,
        sector,
        status,
        min_multiple: minMult !== '' ? Number(minMult) : null,
        search: search.trim() || undefined,
        sort_by: sortBy,
        sort_dir: sortDir,
        page,
        page_size: 25,
      });
      setData(res);
    } finally {
      setLoading(false);
    }
  }, [cohortType, tier, sector, status, minMult, search, sortBy, sortDir, page]);

  useEffect(() => {
    load();
  }, [load]);

  const toggleSort = (col: string) => {
    if (sortBy === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortBy(col);
      setSortDir('desc');
    }
    setPage(1);
  };

  const totalPages = Math.max(1, Math.ceil((data?.total || 0) / (data?.page_size || 25)));

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="mb-toolbar">
        <div className="mb-toolbar-group">
          <select value={cohortType} onChange={(e) => { setCohortType(e.target.value); setPage(1); }}>
            <option value="WINDOW_A_2021_TO_2026_EXACT_5Y">Window A · 2021 → 2026 Exact 5Y</option>
            <option value="WINDOW_B_TRAILING_EXACT_5Y">Window B · Trailing Exact 5Y</option>
            <option value="EARLIER_5Y_2018_2023">Earlier OOS · 2018 → 2023 (ML Train)</option>
            <option value="EARLIER_5Y_2017_2022">Earlier OOS · 2017 → 2022</option>
            <option value="EARLIER_5Y_2016_2021">Earlier OOS · 2016 → 2021</option>
          </select>

          <select value={tier} onChange={(e) => { setTier(e.target.value); setPage(1); }}>
            <option value="ALL">All Outcome Tiers</option>
            {(data?.tiers || []).map((t) => (
              <option key={t} value={t}>{fmtTierLabel(t)}</option>
            ))}
          </select>

          <select value={sector} onChange={(e) => { setSector(e.target.value); setPage(1); }} style={{ maxWidth: 185 }}>
            <option value="ALL">All Sectors</option>
            {(data?.sectors || []).map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>

          <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="ALL">Active + Delisted</option>
            <option value="ACTIVE">Active Only</option>
            <option value="DELISTED">Delisted / Merged</option>
          </select>

          <input
            type="number"
            step="0.5"
            placeholder="Min Multiple (e.g. 5)"
            value={minMult}
            onChange={(e) => { setMinMult(e.target.value); setPage(1); }}
            style={{ width: 130 }}
          />

          <div className="mb-search-wrap">
            <Search size={12} />
            <input
              type="text"
              placeholder="Search symbol or name…"
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              className="mb-search-input"
            />
          </div>
        </div>

        <div className="mb-toolbar-group">
          <span className="mb-badge">{data ? `${data.total.toLocaleString('en-IN')} companies` : '—'}</span>
          <a href={getMbWinnersCsvUrl(cohortType, minMult !== '' ? Number(minMult) : null)} className="mb-btn mb-btn-emerald">
            <Download size={12} /> Export CSV
          </a>
        </div>
      </div>

      <div className="mb-panel-flush">
        <div className="mb-table-wrap">
          <table className="mb-table">
            <thead>
              <tr>
                <th>Company</th>
                <th>Sector</th>
                <th>Outcome Tier</th>
                <th className="num" style={{ cursor: 'pointer' }} onClick={() => toggleSort('terminal_wealth_multiple')}>
                  5Y Multiple <ArrowUpDown size={10} style={{ display: 'inline' }} />
                </th>
                <th className="num">₹1L Ending (Net)</th>
                <th className="num" style={{ cursor: 'pointer' }} onClick={() => toggleSort('cagr_pct')}>
                  CAGR <ArrowUpDown size={10} style={{ display: 'inline' }} />
                </th>
                <th className="num" style={{ cursor: 'pointer' }} onClick={() => toggleSort('peak_wealth_multiple')}>
                  Peak <ArrowUpDown size={10} style={{ display: 'inline' }} />
                </th>
                <th className="num" style={{ cursor: 'pointer' }} onClick={() => toggleSort('max_interim_drawdown_pct')}>
                  Max DD <ArrowUpDown size={10} style={{ display: 'inline' }} />
                </th>
                <th className="num">Dividends</th>
                <th className="num">Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading && !data?.items?.length ? (
                <tr><td colSpan={10} className="mb-empty">Loading historical 5-year cohorts…</td></tr>
              ) : !data?.items?.length ? (
                <tr><td colSpan={10} className="mb-empty">No companies match these filters.</td></tr>
              ) : (
                data.items.map((r) => (
                  <tr key={r.cohort_id}>
                    <td>
                      <button type="button" onClick={() => onOpenCompany(r.symbol)} className="mb-link-btn">
                        {r.symbol}
                      </button>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 5, marginTop: 2 }}>
                        <span style={{ fontSize: 10.5, color: '#7c90ac', maxWidth: 200, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {r.legal_name}
                        </span>
                        {r.is_benchmark_seed && <span className="mb-badge mb-badge-amber" style={{ padding: '0 5px', fontSize: 9 }}>BENCH</span>}
                        {r.has_forensic_dossier && <span className="mb-badge mb-badge-emerald" style={{ padding: '0 5px', fontSize: 9 }}>DOSSIER</span>}
                      </div>
                    </td>
                    <td style={{ maxWidth: 165, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: '#cbd5e1' }}>
                      {r.sector}
                    </td>
                    <td>
                      <span className={tierBadgeClass(r.terminal_tier)}>{fmtTierLabel(r.terminal_tier || r.status_code)}</span>
                      {r.status !== 'ACTIVE' && <span className="mb-neg mb-mono" style={{ fontSize: 10, marginLeft: 5 }}>({r.status})</span>}
                    </td>
                    <td className="num mb-bold">{fmtMult(r.terminal_wealth_multiple)}</td>
                    <td className="num mb-pos">{fmtInr(r.net_post_cost_zerodha_ending_inr)}</td>
                    <td className={`num ${(r.cagr_pct ?? 0) >= 0 ? 'mb-pos' : 'mb-neg'}`}>{fmtPct(r.cagr_pct)}</td>
                    <td className="num mb-amber">{fmtMult(r.peak_wealth_multiple)}</td>
                    <td className="num mb-neg">{r.max_interim_drawdown_pct != null ? `${r.max_interim_drawdown_pct.toFixed(1)}%` : '—'}</td>
                    <td className="num mb-muted">{fmtInr(r.cash_dividends_total_inr)}</td>
                    <td className="num" style={{ whiteSpace: 'nowrap' }}>
                      <button type="button" onClick={() => onOpenCompany(r.symbol)} className="mb-btn mb-btn-xs" style={{ marginRight: 5 }}>
                        Inspect <ExternalLink size={10} />
                      </button>
                      <button type="button" onClick={() => onAddToCompare(r.symbol)} className="mb-btn mb-btn-xs">
                        +Cmp
                      </button>
                    </td>
                  </tr>
                ))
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
