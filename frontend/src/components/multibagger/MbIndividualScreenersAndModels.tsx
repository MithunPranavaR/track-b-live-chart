import React, { useEffect, useState } from 'react';
import { AlertTriangle, BarChart3, Filter, Play, SlidersHorizontal } from 'lucide-react';
import {
  evaluateCustomMbScreener,
  type MbEditableRule,
  type MbScreenersResponse,
} from '../../lib/multibagger-api';
import { evidenceBadgeClass, fmtMult, fmtNum, fmtPct, verdictBadgeClass } from './mb-utils';

export const MbIndividualWinnerScreenersSection: React.FC<{
  screeners: MbScreenersResponse | null;
  onOpenCompany: (sym: string) => void;
  onFilterCandidatesByWinner: (sym: string) => void;
}> = ({ screeners, onOpenCompany, onFilterCandidatesByWinner }) => {
  const list = screeners?.individual_winner_screeners || [];
  const [selectedSym, setSelectedSym] = useState<string>('');
  const [searchTerm, setSearchTerm] = useState<string>('');
  const [editableRules, setEditableRules] = useState<MbEditableRule[]>([]);
  const [minMatchRatio, setMinMatchRatio] = useState<number>(0.7);
  const [customResult, setCustomResult] = useState<{
    rules_count: number;
    current_matches_count: number;
    current_matches: Array<Record<string, any>>;
  } | null>(null);
  const [evaluating, setEvaluating] = useState(false);

  const filteredList = searchTerm.trim()
    ? list.filter((s) => (s.source_symbol || '').toUpperCase().includes(searchTerm.trim().toUpperCase()))
    : list;
  const selected = filteredList.find((s) => s.source_symbol === selectedSym) || list.find((s) => s.source_symbol === selectedSym) || filteredList[0] || list[0];

  useEffect(() => {
    if (!selected) return;
    if (!selectedSym && selected.source_symbol) setSelectedSym(selected.source_symbol);
    const rawRules = selected.rules?.rules || selected.rules?.editable_rules || [];
    const rulesArr: MbEditableRule[] = rawRules.map((r: any) => ({
      feature_key: r.feature_key,
      label: r.label || r.feature_key,
      min_val: r.min_val ?? null,
      max_val: r.max_val ?? null,
      enabled: r.enabled !== false,
    }));
    setEditableRules(rulesArr);
    setCustomResult(null);
  }, [selected?.model_id]);

  const handleRunCustom = async () => {
    setEvaluating(true);
    try {
      const res = await evaluateCustomMbScreener({
        rules: editableRules,
        min_match_ratio: minMatchRatio,
      });
      setCustomResult(res);
    } finally {
      setEvaluating(false);
    }
  };

  if (!list.length) {
    return <div className="mb-panel mb-empty">Step 5A Per-Winner Individual Screeners have not been generated yet.</div>;
  }

  const bt = selected?.backtest?.window_a_2021_2026_leave_one_out || selected?.backtest || {};
  const bt17 = selected?.backtest?.earlier_oos_2017_2022 || null;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="mb-panel">
        <div className="mb-section-title">
          <Filter size={14} className="mb-amber" />
          Step 5A — Individual Historical Winner Screeners (Leave-One-Out OOS + Editable Live Sandbox)
        </div>
        <div className="mb-section-sub">
          Each screener encodes ONLY that individual winner&apos;s own pre-rally PIT observables. Weak or low-sample screeners are flagged explicitly.
        </div>
      </div>

      <div className="mb-split-1-2">
        {/* Left List */}
        <div className="mb-panel" style={{ padding: 12 }}>
          <div className="mb-tile-label" style={{ marginBottom: 6, paddingLeft: 4 }}>
            Persisted Winner Screeners ({filteredList.length} / {list.length})
          </div>
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search winner symbol…"
            className="mb-mono"
            style={{ width: '100%', marginBottom: 8 }}
          />
          <div className="mb-scroll-y" style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
            {filteredList.slice(0, 120).map((s) => {
              const active = selected?.model_id === s.model_id;
              const b = s.backtest?.window_a_2021_2026_leave_one_out || s.backtest || {};
              return (
                <button
                  key={s.model_id}
                  type="button"
                  onClick={() => setSelectedSym(s.source_symbol || '')}
                  className={`mb-card-btn ${active ? 'is-selected' : ''}`}
                  style={{ padding: '10px 12px', gap: 6 }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                    <span className="mb-mono mb-bold" style={{ fontSize: 12.5 }}>{s.source_symbol}</span>
                    <span className={evidenceBadgeClass(s.validation_status)} style={{ fontSize: 9 }}>
                      {s.validation_status.replace(/_/g, ' ')}
                    </span>
                  </div>
                  <div className="mb-mono" style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5, color: '#8fa3be' }}>
                    <span>N: {b.matches_count ?? 0}</span>
                    <span className="mb-pos">5x: {fmtPct(b.hit_rate_5x_pct, 1, false)}</span>
                    <span className="mb-neg">Fail: {b.failures_below_1x_count ?? 0}</span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Right Detail & Sandbox */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {selected && (
            <>
              <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                  <div>
                    <div className="mb-mono mb-bold" style={{ fontSize: 14 }}>{selected.name}</div>
                    <div className="mb-subtitle">
                      Source Winner:{' '}
                      <button type="button" onClick={() => onOpenCompany(selected.source_symbol || '')} className="mb-link-btn">
                        {selected.source_symbol}
                      </button>
                      {' '}· Version {selected.version}
                    </div>
                  </div>
                  <div className="mb-toolbar-group">
                    <span className={evidenceBadgeClass(selected.validation_status)}>{selected.validation_status}</span>
                    <button
                      type="button"
                      onClick={() => onFilterCandidatesByWinner(selected.source_symbol || '')}
                      className="mb-btn mb-btn-primary"
                    >
                      View Current Matches →
                    </button>
                  </div>
                </div>

                {/* Failure Counts & Base Rate FIRST */}
                <div className="mb-grid-4">
                  <div className="mb-tile">
                    <div className="mb-tile-label">OOS Matches</div>
                    <div className="mb-tile-val">{bt.matches_count ?? 0}</div>
                    <div className="mb-kpi-sub">Base 5x: {fmtPct(bt.universe_5x_base_rate_pct, 1, false)}</div>
                  </div>
                  <div className="mb-tile" style={{ borderColor: 'rgba(244, 63, 94, 0.28)' }}>
                    <div className="mb-tile-label mb-neg">Failures (&lt;1x / &lt;0.5x)</div>
                    <div className="mb-tile-val mb-neg">
                      {bt.failures_below_1x_count ?? 0} / {bt.capital_destruction_below_0_5x_count ?? 0}
                    </div>
                    <div className="mb-kpi-sub">Avg DD: {bt.avg_max_drawdown_pct != null ? `${bt.avg_max_drawdown_pct.toFixed(1)}%` : '—'}</div>
                  </div>
                  <div className="mb-tile" style={{ borderColor: 'rgba(16, 185, 129, 0.28)' }}>
                    <div className="mb-tile-label mb-pos">Hit (5x / 3x / 2x)</div>
                    <div className="mb-tile-val mb-pos" style={{ fontSize: 12 }}>
                      {fmtPct(bt.hit_rate_5x_pct, 1, false)} / {fmtPct(bt.hit_rate_3x_pct, 1, false)} / {fmtPct(bt.hit_rate_2x_pct, 1, false)}
                    </div>
                    <div className="mb-kpi-sub">Lift vs Base: {fmtNum(bt.lift_vs_base_rate, 2)}x</div>
                  </div>
                  <div className="mb-tile" style={{ borderColor: 'rgba(56, 189, 248, 0.28)' }}>
                    <div className="mb-tile-label mb-sky">Med 5Y vs Nifty 500</div>
                    <div className="mb-tile-val">{fmtMult(bt.median_5y_multiple)} / {fmtMult(bt.nifty_500_5y_multiple)}</div>
                    <div className="mb-kpi-sub">
                      {bt17 ? `2018 OOS 5x: ${fmtPct(bt17.hit_rate_5x_pct, 1, false)}` : `Worst DD: ${bt.worst_drawdown_pct?.toFixed?.(1) ?? '—'}%`}
                    </div>
                  </div>
                </div>
              </div>

              {/* Editable Sandbox */}
              <div className="mb-panel-flush">
                <div style={{ padding: '12px 16px', display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                  <div className="mb-section-title">
                    <SlidersHorizontal size={14} className="mb-sky" />
                    Editable Rule Threshold Sandbox (Test Live on Current NSE Mainboard)
                  </div>
                  <div className="mb-toolbar-group">
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11.5, color: '#94a3b8' }}>
                      Min Match %
                      <input
                        type="number"
                        min={20}
                        max={100}
                        step={5}
                        value={Math.round(minMatchRatio * 100)}
                        onChange={(e) => setMinMatchRatio(Math.min(1, Math.max(0.2, Number(e.target.value) / 100)))}
                        className="mb-mono"
                        style={{ width: 64 }}
                      />
                    </label>
                    <button type="button" disabled={evaluating} onClick={handleRunCustom} className="mb-btn mb-btn-emerald">
                      <Play size={11} /> {evaluating ? 'Evaluating…' : 'Run Editable Filter'}
                    </button>
                  </div>
                </div>

                <div className="mb-table-wrap">
                  <table className="mb-table">
                    <thead>
                      <tr>
                        <th style={{ width: 46 }}>On</th>
                        <th>PIT Feature</th>
                        <th>Min Threshold</th>
                        <th>Max Threshold</th>
                      </tr>
                    </thead>
                    <tbody>
                      {editableRules.map((r, idx) => (
                        <tr key={r.feature_key}>
                          <td>
                            <input
                              type="checkbox"
                              checked={r.enabled}
                              onChange={(e) => {
                                const next = [...editableRules];
                                next[idx] = { ...r, enabled: e.target.checked };
                                setEditableRules(next);
                              }}
                            />
                          </td>
                          <td className="mb-mono">{r.label || r.feature_key}</td>
                          <td>
                            <input
                              type="number"
                              step="any"
                              value={r.min_val ?? ''}
                              placeholder="None"
                              onChange={(e) => {
                                const next = [...editableRules];
                                next[idx] = { ...r, min_val: e.target.value === '' ? null : Number(e.target.value) };
                                setEditableRules(next);
                              }}
                              className="mb-mono"
                              style={{ width: 120 }}
                            />
                          </td>
                          <td>
                            <input
                              type="number"
                              step="any"
                              value={r.max_val ?? ''}
                              placeholder="None"
                              onChange={(e) => {
                                const next = [...editableRules];
                                next[idx] = { ...r, max_val: e.target.value === '' ? null : Number(e.target.value) };
                                setEditableRules(next);
                              }}
                              className="mb-mono"
                              style={{ width: 120 }}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {customResult && (
                  <div className="mb-drawer">
                    <div className="mb-pos" style={{ fontSize: 12, fontWeight: 700, marginBottom: 8 }}>
                      Live Sandbox Result: {customResult.current_matches_count} current Mainboard companies matched ({customResult.rules_count} active rules)
                    </div>
                    <div className="mb-chips-wrap">
                      {customResult.current_matches.slice(0, 30).map((m: any) => (
                        <button key={m.symbol} type="button" onClick={() => onOpenCompany(m.symbol)} className="mb-chip">
                          <strong className="mb-sky">{m.symbol}</strong> · {m.rule_match_pct}% · Score {m.composite_score?.toFixed?.(0)}{' '}
                          <span className={verdictBadgeClass(m.skeptic_verdict)} style={{ fontSize: 9, padding: '0 5px' }}>{m.skeptic_verdict}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export const MbModelValidationSection: React.FC<{
  screeners: MbScreenersResponse | null;
}> = ({ screeners }) => {
  if (!screeners) {
    return <div className="mb-panel mb-empty">Model &amp; validation results are not available yet.</div>;
  }
  const gov = screeners.chronological_split_governance || {};
  const comps = screeners.model_comparisons_oos || [];
  const overlapRef = screeners.overlapping_experimental_baseline;
  const withinSec = screeners.within_sector_model_validation;
  const featImp = screeners.trained_feature_importances || {};

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Chronological Split Governance */}
      <div className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12, borderColor: 'rgba(16, 185, 129, 0.32)' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div className="mb-section-title mb-pos">
            <AlertTriangle size={14} />
            TRUE ZERO-OVERLAP Purged Chronological Validation ({gov.calendar_overlap_days ?? 0} Overlapping Calendar Days)
          </div>
          <span className="mb-badge mb-badge-amber">{screeners.overall_ranking_label}</span>
        </div>
        <div className="mb-grid-3">
          <div className="mb-tile">
            <div className="mb-tile-label">Purged Training Window (Zero Test Tuning)</div>
            <div className="mb-mono" style={{ fontSize: 11.5, color: '#e2e8f0', marginTop: 4 }}>
              {gov.train_era || 'EARLIER_5Y_2016_2021'}
            </div>
            <div className="mb-kpi-sub">{gov.train_companies ?? '—'} companies · {gov.train_base_rate_pct ?? '—'}% base 5x · Max Exit {gov.max_train_exit_date || '2021-01-01'}</div>
          </div>
          <div className="mb-tile">
            <div className="mb-tile-label">Purged Out-of-Sample Test Window</div>
            <div className="mb-mono" style={{ fontSize: 11.5, color: '#e2e8f0', marginTop: 4 }}>
              {gov.oos_test_era || 'WINDOW_A_PURGED_2021_2026'}
            </div>
            <div className="mb-kpi-sub">{gov.oos_test_companies ?? '—'} companies · {gov.oos_test_base_rate_pct ?? '—'}% base 5x · Min Entry {gov.min_test_entry_date || '2021-01-04'}</div>
          </div>
          <div className="mb-tile" style={{ borderColor: 'rgba(16, 185, 129, 0.28)' }}>
            <div className="mb-tile-label mb-pos">Anti-Leakage &amp; Zero-Overlap Verification</div>
            <div style={{ fontSize: 11, color: '#cbd5e1', marginTop: 4, lineHeight: 1.45 }}>
              {gov.overlap_disclosure || 'Train exits strictly precede Test entries (0 overlapping days).'}
            </div>
          </div>
        </div>
      </div>

      {/* Model Benchmark Table — EQUAL-N FAILURE % & BASE RATE FIRST */}
      <div className="mb-panel-flush">
        <div style={{ padding: '14px 16px 10px' }}>
          <div className="mb-section-title">
            <BarChart3 size={14} className="mb-sky" />
            Primary Zero-Overlap Purged OOS Comparison — Failures (% at Equal Group Size N), Drawdowns &amp; Base Rate FIRST
          </div>
          <div className="mb-section-sub">
            Every model &amp; baseline (including Random Selection) reports failures &lt;1x as BOTH count and % at the exact same top-decile group size N. `entry_price_log` excluded; missingness never used as a feature.
          </div>
        </div>
        <div className="mb-table-wrap">
          <table className="mb-table">
            <thead>
              <tr>
                <th>Model / Baseline</th>
                <th className="num">Group N</th>
                <th className="num mb-neg">Fail &lt;1x (Count · %)</th>
                <th className="num mb-neg">Cap Loss &lt;0.5x %</th>
                <th className="num mb-neg">Avg Max DD</th>
                <th className="num">5x Hit (Base)</th>
                <th className="num">Lift</th>
                <th className="num">Med 5Y / N500</th>
                <th className="num">ROC-AUC</th>
                <th className="num">PR-AUC</th>
              </tr>
            </thead>
            <tbody>
              {comps.map((m: any, idx: number) => (
                <tr key={idx}>
                  <td>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <span className="mb-bold">{m.model_name || m.name}</span>
                      {m.validation_status && (
                        <span className={evidenceBadgeClass(m.validation_status)} style={{ fontSize: 9.5 }}>
                          {m.validation_status.replace(/_/g, ' ')}
                        </span>
                      )}
                    </div>
                    {m.note && <div className="mb-subtle" style={{ fontSize: 10, marginTop: 2 }}>{m.note}</div>}
                  </td>
                  <td className="num mb-muted">{m.top_decile_size ?? m.oos_universe_size ?? '—'}</td>
                  <td className="num mb-neg" style={{ fontWeight: 700 }}>
                    {m.top_decile_failures_below_1x ?? '—'}
                    {m.top_decile_failures_below_1x_pct != null && ` (${m.top_decile_failures_below_1x_pct.toFixed(1)}%)`}
                  </td>
                  <td className="num mb-neg">
                    {m.top_decile_capital_destruction_pct != null ? `${m.top_decile_capital_destruction_pct.toFixed(1)}%` : (m.top_decile_capital_destruction ?? '—')}
                  </td>
                  <td className="num mb-neg">{m.top_decile_avg_max_drawdown_pct != null ? `${m.top_decile_avg_max_drawdown_pct.toFixed(1)}%` : '—'}</td>
                  <td className="num mb-pos">
                    {m.top_decile_5x_hit_rate_pct != null ? `${m.top_decile_5x_hit_rate_pct.toFixed(1)}%` : '—'}
                    {m.oos_5x_base_rate_pct != null && <span className="mb-subtle"> ({m.oos_5x_base_rate_pct.toFixed(1)}%)</span>}
                  </td>
                  <td className="num mb-amber" style={{ fontWeight: 700 }}>{m.lift_over_random != null ? `${m.lift_over_random.toFixed(2)}x` : '—'}</td>
                  <td className="num mb-sky">{fmtMult(m.top_decile_median_5y_multiple)} / {fmtMult(m.nifty_500_5y_multiple)}</td>
                  <td className="num">{m.roc_auc != null ? m.roc_auc.toFixed(3) : '—'}</td>
                  <td className="num">{m.pr_auc != null ? m.pr_auc.toFixed(3) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Audit Issue #3: Within-Sector Incremental Model Validation */}
      {withinSec && (withinSec.model_within_sector_summary || []).length > 0 && (
        <div className="mb-panel-flush">
          <div style={{ padding: '14px 16px 10px' }}>
            <div className="mb-section-title mb-sky">
              Within-Sector Incremental Lift Test ({withinSec.major_sectors_tested?.length ?? 0} Major Sectors · Static Sector Metadata Caveat)
            </div>
            <div className="mb-section-sub">
              Tests whether top-25% picks of each model beat each sector&apos;s own 5x base rate INSIDE the same sector (controlling for sector tailwinds).
            </div>
          </div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th className="num">Sectors Beaten (&gt;1.05x)</th>
                  <th className="num">Pooled Top-25% N</th>
                  <th className="num">Pooled Top-25% 5x %</th>
                  <th className="num">Pooled Sector Base %</th>
                  <th className="num">Within-Sector Lift</th>
                  <th>Adds Within-Sector Edge?</th>
                </tr>
              </thead>
              <tbody>
                {withinSec.model_within_sector_summary.map((w: any) => (
                  <tr key={w.model_name}>
                    <td className="mb-mono mb-bold">{w.model_name}</td>
                    <td className="num mb-muted">{w.sectors_beaten_gt_1_05x} / {w.sectors_tested}</td>
                    <td className="num mb-muted">{w.pooled_within_sector_top25_n}</td>
                    <td className="num mb-pos">{w.pooled_within_sector_top25_5x_hit_pct?.toFixed?.(1)}%</td>
                    <td className="num mb-muted">{w.pooled_sector_base_rate_5x_pct?.toFixed?.(1)}%</td>
                    <td className="num mb-amber" style={{ fontWeight: 700 }}>{w.pooled_within_sector_lift?.toFixed?.(2)}x</td>
                    <td>
                      <span className={w.adds_incremental_lift_within_sectors ? 'mb-badge mb-badge-emerald' : 'mb-badge mb-badge-rose'}>
                        {w.adds_incremental_lift_within_sectors ? 'YES (MODEST LIFT)' : 'NO PROVEN WITHIN-SECTOR LIFT'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Old Overlapping Experimental Baseline Preserved Side-by-Side */}
      {overlapRef && (overlapRef.model_comparisons_oos || []).length > 0 && (
        <div className="mb-panel-flush" style={{ borderColor: 'rgba(245, 158, 11, 0.25)' }}>
          <div style={{ padding: '12px 16px 8px' }}>
            <div className="mb-section-title mb-amber">
              Reference Only — Old Overlapping Experimental Baseline ({overlapRef.label || '2018–2023 → 2021–2026'})
            </div>
            <div className="mb-section-sub">
              Preserved strictly for transparent Old vs New comparison (2-year calendar overlap in 2021–2022). Not used for production decisions.
            </div>
          </div>
          <div className="mb-table-wrap">
            <table className="mb-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th className="num">Fail &lt;1x %</th>
                  <th className="num">5x Hit %</th>
                  <th className="num">Lift</th>
                  <th className="num">ROC-AUC</th>
                </tr>
              </thead>
              <tbody>
                {(overlapRef.model_comparisons_oos || []).map((m: any, i: number) => (
                  <tr key={i}>
                    <td className="mb-mono">{m.model_name}</td>
                    <td className="num mb-neg">{m.top_decile_failures_below_1x_pct != null ? `${m.top_decile_failures_below_1x_pct.toFixed(1)}%` : '—'}</td>
                    <td className="num mb-pos">{m.top_decile_5x_hit_rate_pct != null ? `${m.top_decile_5x_hit_rate_pct.toFixed(1)}%` : '—'}</td>
                    <td className="num mb-amber">{m.lift_over_random != null ? `${m.lift_over_random.toFixed(2)}x` : '—'}</td>
                    <td className="num">{m.roc_auc != null ? m.roc_auc.toFixed(3) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Feature Importances */}
      {Object.keys(featImp).length > 0 && (
        <div className="mb-grid-2">
          {Object.entries(featImp).map(([mName, impDict]) => {
            const sortedPairs = Object.entries(impDict || {})
              .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
              .slice(0, 12);
            const maxAbs = Math.max(0.001, ...sortedPairs.map(([, v]) => Math.abs(v)));
            return (
              <div key={mName} className="mb-panel" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                <div className="mb-section-title">{mName} — Top PIT Feature Weights</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {sortedPairs.map(([fKey, fVal]) => (
                    <div key={fKey} className="mb-dim-row">
                      <div className="mb-dim-top">
                        <span className="mb-muted">{fKey}</span>
                        <span className={fVal >= 0 ? 'mb-pos' : 'mb-neg'}>{fmtNum(fVal, 4)}</span>
                      </div>
                      <div className="mb-bar-track">
                        <div
                          className="mb-bar-fill"
                          style={{
                            width: `${Math.min(100, (Math.abs(fVal) / maxAbs) * 100)}%`,
                            background: fVal >= 0 ? '#38bdf8' : '#fb7185',
                          }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
