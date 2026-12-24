import React from 'react';

export const fmtInr = (v: number | null | undefined, dec = 0): string =>
  v == null || Number.isNaN(v)
    ? 'not found'
    : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;

export const fmtCr = (v: number | null | undefined, dec = 0): string =>
  v == null || Number.isNaN(v)
    ? 'not found'
    : `₹${v.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })} Cr`;

export const fmtMult = (v: number | null | undefined): string =>
  v == null || Number.isNaN(v) ? '—' : `${v.toFixed(2)}x`;

export const fmtPct = (v: number | null | undefined, dec = 1, signed = true): string => {
  if (v == null || Number.isNaN(v)) return 'not found';
  const sign = signed && v > 0 ? '+' : '';
  return `${sign}${v.toFixed(dec)}%`;
};

export const fmtNum = (v: number | null | undefined, dec = 2): string =>
  v == null || Number.isNaN(v) ? 'not found' : v.toFixed(dec);

export function fmtTierLabel(tier: string | null | undefined): string {
  const map: Record<string, string> = {
    FIVE_YEAR_TERMINAL_30X_PLUS: '30x+ Multibagger',
    FIVE_YEAR_TERMINAL_20X: '20x–30x',
    FIVE_YEAR_TERMINAL_10X: '10x–20x',
    FIVE_YEAR_TERMINAL_5X: '5x–10x',
    THREE_BAGGER: '3x–5x',
    TWO_BAGGER: '2x–3x',
    FIVE_YEAR_PATH_5X: 'Temp 5x (Faded)',
    FAILED_MULTIBAGGER_ATTEMPT: 'Failed Rally',
    FLAT_OR_UNDERPERFORMER: 'Flat / Underperf',
    CAPITAL_DESTRUCTION: 'Capital Loss',
    DELISTED_OR_SUSPENDED: 'Delisted',
  };
  return (tier && map[tier]) || (tier ? tier.replace(/_/g, ' ') : '—');
}

export function tierBadgeClass(tier: string | null | undefined): string {
  switch (tier) {
    case '30X_PLUS':
    case '20X_TO_30X':
    case 'FIVE_YEAR_TERMINAL_30X_PLUS':
    case 'FIVE_YEAR_TERMINAL_20X':
      return 'mb-badge mb-badge-violet';
    case '10X_TO_20X':
    case 'FIVE_YEAR_TERMINAL_10X':
      return 'mb-badge mb-badge-amber';
    case '5X_TO_10X':
    case 'FIVE_YEAR_TERMINAL_5X':
      return 'mb-badge mb-badge-emerald';
    case '3X_TO_5X':
    case '2X_TO_3X':
    case 'THREE_TO_FIVE_X':
    case 'TWO_TO_THREE_X':
    case 'THREE_BAGGER':
    case 'TWO_BAGGER':
      return 'mb-badge mb-badge-sky';
    case 'TEMP_5X_FAILED':
    case 'TEMP_5X_FAILED_TO_HOLD':
    case 'FIVE_YEAR_PATH_5X':
    case 'FAILED_MULTIBAGGER_ATTEMPT':
      return 'mb-badge mb-badge-orange';
    case 'CAPITAL_DESTRUCTION_50PCT_PLUS':
    case 'SEVERE_CAPITAL_DESTRUCTION':
    case 'CAPITAL_DESTRUCTION':
    case 'DELISTED_OR_SUSPENDED':
    case 'NEGATIVE':
    case 'NEGATIVE_RETURN':
      return 'mb-badge mb-badge-rose';
    default:
      return 'mb-badge';
  }
}

export function verdictBadgeClass(verdict: string | null | undefined): string {
  switch (verdict) {
    case 'HIGH_PRIORITY_RESEARCH':
    case 'VERIFIED_PRIMARY_SOURCE':
    case 'VERIFIED_HISTORICAL_CASE_STUDY':
      return 'mb-badge mb-badge-emerald';
    case 'PROMISING_BUT_UNCONFIRMED':
      return 'mb-badge mb-badge-sky';
    case 'WATCHLIST':
    case 'WATCHLIST_INCOMPLETE':
    case 'INSUFFICIENT_DATA':
    case 'CAUTION':
    case 'RESEARCH_WITH_CAUTION':
      return 'mb-badge mb-badge-amber';
    case 'HIGH_RISK':
    case 'REJECTED':
      return 'mb-badge mb-badge-rose';
    default:
      return 'mb-badge';
  }
}

export function evidenceBadgeClass(grade: string | null | undefined): string {
  switch (grade) {
    case 'STRONG_EMPIRICAL_SEPARATION':
    case 'STATISTICALLY_SUPPORTED_BOTH_ERAS':
    case 'VERIFIED_PRIMARY_SOURCE':
    case 'DIRECT_VERIFIED_FACT':
    case 'EXPERIMENTAL_CONSISTENT_LIFT':
    case 'EXPERIMENTAL_OOS_LIFT_OBSERVED':
    case 'VALIDATED_OOS':
      return 'mb-badge mb-badge-emerald';
    case 'MODERATE_EXPLORATORY_LIFT':
    case 'SIGNIFICANT_SINGLE_ERA_ONLY':
    case 'DERIVED_PIT_METRIC':
    case 'EXPLORATORY_RESEARCH_ONLY':
    case 'BENCHMARK_BASELINE':
      return 'mb-badge mb-badge-amber';
    case 'WEAK_OR_NO_SEPARATION':
    case 'WEAK_LOW_SAMPLE':
    case 'WEAK_NO_CONSISTENT_OOS_LIFT':
    case 'WEAK_OR_LOW_SAMPLE':
    case 'DESCRIPTIVE_OR_NO_PROVEN_LIFT':
    case 'INSUFFICIENT_EVIDENCE':
      return 'mb-badge mb-badge-rose';
    default:
      return 'mb-badge mb-badge-sky';
  }
}

export const MiniPriceChart: React.FC<{
  series: Array<{ date: string; close: number }>;
  entryDate?: string;
  exitDate?: string;
  height?: number;
}> = ({ series, entryDate, exitDate, height = 210 }) => {
  if (!series || series.length < 2) {
    return (
      <div className="mb-chart-box mb-empty">
        Insufficient historical price bars to render chart.
      </div>
    );
  }
  const w = 780;
  const h = height;
  const padL = 62;
  const padR = 18;
  const padT = 18;
  const padB = 28;
  const vals = series.map((d) => d.close);
  const minV = Math.min(...vals);
  const maxV = Math.max(...vals);
  const span = Math.max(1e-6, maxV - minV);
  const xFor = (i: number) => padL + (i / (series.length - 1)) * (w - padL - padR);
  const yFor = (v: number) => padT + (1 - (v - minV) / span) * (h - padT - padB);

  const pts = series.map((d, i) => `${xFor(i).toFixed(1)},${yFor(d.close).toFixed(1)}`).join(' ');
  const areaPts = `${xFor(0).toFixed(1)},${(h - padB).toFixed(1)} ${pts} ${xFor(series.length - 1).toFixed(1)},${(h - padB).toFixed(1)}`;

  const findIdx = (dt?: string) => {
    if (!dt) return -1;
    const ym = dt.slice(0, 7);
    return series.findIndex((p) => p.date.slice(0, 7) >= ym);
  };
  const entryIdx = findIdx(entryDate);
  const exitIdx = findIdx(exitDate);

  const yTicks = [minV, minV + span * 0.33, minV + span * 0.67, maxV];
  const xTickIdxs = [0, Math.floor(series.length * 0.25), Math.floor(series.length * 0.5), Math.floor(series.length * 0.75), series.length - 1];

  return (
    <div className="mb-chart-box">
      <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', height: 'auto', minWidth: 460, display: 'block' }}>
        <defs>
          <linearGradient id="mbPriceGrad" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.32" />
            <stop offset="100%" stopColor="#38bdf8" stopOpacity="0.01" />
          </linearGradient>
        </defs>
        {yTicks.map((t, idx) => (
          <g key={idx}>
            <line x1={padL} y1={yFor(t)} x2={w - padR} y2={yFor(t)} stroke="#1e293b" strokeDasharray="3 3" />
            <text x={padL - 8} y={yFor(t) + 3.5} textAnchor="end" fontSize="10" fill="#7c90ac" fontFamily="monospace">
              ₹{t >= 1000 ? `${(t / 1000).toFixed(1)}k` : t.toFixed(0)}
            </text>
          </g>
        ))}
        {entryIdx >= 0 && (
          <g>
            <line x1={xFor(entryIdx)} y1={padT} x2={xFor(entryIdx)} y2={h - padB} stroke="#10b981" strokeDasharray="4 3" strokeWidth="1.3" />
            <text x={xFor(entryIdx) + 4} y={padT + 10} fontSize="9.5" fill="#34d399" fontFamily="monospace">
              Entry {series[entryIdx].date.slice(0, 7)}
            </text>
          </g>
        )}
        {exitIdx >= 0 && exitIdx !== entryIdx && (
          <g>
            <line x1={xFor(exitIdx)} y1={padT} x2={xFor(exitIdx)} y2={h - padB} stroke="#f59e0b" strokeDasharray="4 3" strokeWidth="1.3" />
            <text x={Math.min(w - 102, xFor(exitIdx) + 4)} y={padT + 22} fontSize="9.5" fill="#fbbf24" fontFamily="monospace">
              5Y Exit {series[exitIdx].date.slice(0, 7)}
            </text>
          </g>
        )}
        <polygon points={areaPts} fill="url(#mbPriceGrad)" />
        <polyline fill="none" stroke="#38bdf8" strokeWidth="2" points={pts} />
        {xTickIdxs.map((i, idx) => (
          <text key={idx} x={xFor(i)} y={h - 8} textAnchor="middle" fontSize="10" fill="#7c90ac" fontFamily="monospace">
            {series[i].date.slice(0, 7)}
          </text>
        ))}
      </svg>
    </div>
  );
};
