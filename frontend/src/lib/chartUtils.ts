import type { Candle, Interval } from '../types/market';

const IST_DATE_FMT = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Kolkata',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

/** Format a Unix epoch (seconds) into YYYY-MM-DD in Asia/Kolkata timezone. */
export function toIstDateStr(unixSeconds: number): string {
  return IST_DATE_FMT.format(new Date(unixSeconds * 1000));
}

/** Parse a YYYY-MM-DD string as IST noon epoch seconds to match exchange session bars cleanly. */
function isoDateMiddayIstEpoch(dateStr: string): number {
  const parsed = Date.parse(`${dateStr.slice(0, 10)}T12:00:00+05:30`);
  return Number.isFinite(parsed) ? Math.floor(parsed / 1000) : NaN;
}

/**
 * Find the candlestick corresponding to a trade entry/exit timestamp or calendar date.
 * Uses IST calendar date matching for 1d, enclosing week matching for 1w, and nearest-bar
 * matching for intraday intervals.
 */
export function findTradeCandle(
  candles: Candle[],
  ts: number | null | undefined,
  interval: Interval = '5m',
  dateHint?: string | null,
): Candle | null {
  if (!candles || candles.length === 0) return null;

  const cleanHint = dateHint && /^\d{4}-\d{2}-\d{2}/.test(dateHint) ? dateHint.slice(0, 10) : null;
  const rawTs = typeof ts === 'number' && Number.isFinite(ts) && ts > 0 ? ts : NaN;

  if (interval === '1d') {
    const targetDate = cleanHint ?? (Number.isFinite(rawTs) ? toIstDateStr(rawTs) : null);
    if (!targetDate) return null;

    const exact = candles.find((c) => toIstDateStr(c.time) === targetDate);
    if (exact) return exact;

    const targetMidday = isoDateMiddayIstEpoch(targetDate);
    if (!Number.isFinite(targetMidday)) return null;

    let closest: Candle | null = null;
    let minDiff = Infinity;
    for (const c of candles) {
      const cMidday = isoDateMiddayIstEpoch(toIstDateStr(c.time));
      const diff = Math.abs(cMidday - targetMidday);
      if (diff < minDiff) {
        minDiff = diff;
        closest = c;
      }
    }
    return minDiff <= 3 * 86400 ? closest : null;
  }

  if (interval === '1w' || interval === '1W') {
    const refTs = cleanHint ? isoDateMiddayIstEpoch(cleanHint) : rawTs;
    if (!Number.isFinite(refTs)) return null;

    for (let i = 0; i < candles.length; i += 1) {
      const cStart = candles[i].time;
      const nextStart = i + 1 < candles.length ? candles[i + 1].time : cStart + 7 * 86400;
      // Allow up to 24h before Monday candle start in case timestamp is UTC midnight.
      if (refTs >= cStart - 86400 && refTs < nextStart) {
        return candles[i];
      }
    }
    let closest: Candle | null = null;
    let minDiff = Infinity;
    for (const c of candles) {
      const diff = Math.abs(c.time - refTs);
      if (diff < minDiff) {
        minDiff = diff;
        closest = c;
      }
    }
    return minDiff <= 7 * 86400 ? closest : null;
  }

  // Intraday matching
  const targetTs = Number.isFinite(rawTs) ? rawTs : (cleanHint ? isoDateMiddayIstEpoch(cleanHint) : NaN);
  if (!Number.isFinite(targetTs)) return null;

  let closest: Candle | null = null;
  let minDiff = Infinity;
  for (const c of candles) {
    const diff = Math.abs(c.time - targetTs);
    if (diff < minDiff) {
      minDiff = diff;
      closest = c;
    }
  }
  return minDiff <= 16 * 3600 ? closest : null;
}

/** Add or subtract calendar days from a YYYY-MM-DD date string safely. */
export function shiftIsoDate(dateStr: string, deltaDays: number): string {
  const base = Date.parse(`${dateStr.slice(0, 10)}T12:00:00Z`);
  if (!Number.isFinite(base)) return dateStr;
  return new Date(base + deltaDays * 86400 * 1000).toISOString().slice(0, 10);
}

