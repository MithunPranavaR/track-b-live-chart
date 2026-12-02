import type { Candle, Interval, ProviderCandle } from '../types/market';

const INTERVAL_MINUTES: Record<Interval, number> = { '1m': 1, '3m': 3, '5m': 5, '15m': 15, '30m': 30, '1h': 60, '1d': 375 };
const IST_OFFSET_SECONDS = 5 * 60 * 60 + 30 * 60;
const SESSION_OPEN_MINUTE = 9 * 60 + 15;
const SESSION_CLOSE_MINUTE = 15 * 60 + 30;

function getIstParts(epochSeconds: number) {
  // Shifting the instant by the fixed IST UTC offset lets us use UTC getters as
  // exchange-local wall-clock fields without depending on the PC timezone.
  const local = new Date((epochSeconds + IST_OFFSET_SECONDS) * 1000);
  return {
    year: local.getUTCFullYear(),
    month: local.getUTCMonth(),
    day: local.getUTCDate(),
    minuteOfDay: local.getUTCHours() * 60 + local.getUTCMinutes(),
  };
}

export function intervalBucketStart(epochSeconds: number, interval: Interval): number | null {
  const { year, month, day, minuteOfDay } = getIstParts(epochSeconds);
  if (minuteOfDay < SESSION_OPEN_MINUTE || minuteOfDay >= SESSION_CLOSE_MINUTE) return null;
  const length = INTERVAL_MINUTES[interval];
  const bucketMinute = SESSION_OPEN_MINUTE + Math.floor((minuteOfDay - SESSION_OPEN_MINUTE) / length) * length;
  const utcForIstWallClock = Date.UTC(year, month, day, Math.floor(bucketMinute / 60), bucketMinute % 60, 0) / 1000;
  return utcForIstWallClock - IST_OFFSET_SECONDS;
}

// Tracks constituent minute volumes per forming bucket timestamp to aggregate correctly without repeated double counting.
const bucketConstituentMinutes = new Map<number, Map<number, number>>();

export function resetBucketMinuteVolumes(): void {
  bucketConstituentMinutes.clear();
}

/** Merge provider I1 OHLC into the visible interval without fabricating missing bars. */
export function mergeProviderMinute(
  existing: Candle[],
  providerCandle: ProviderCandle,
  interval: Interval,
): Candle[] {
  if (providerCandle.interval !== 'I1') return existing;
  const bucketStart = interval === '1m'
    ? providerCandle.time
    : intervalBucketStart(providerCandle.time, interval);
  if (bucketStart == null) return existing;

  if (existing.length === 0) {
    if (interval !== '1m' && providerCandle.time !== bucketStart) return existing;
    let initialVolume: number | null = null;
    if (interval === '1m') {
      initialVolume = providerCandle.volume ?? null;
    } else if (providerCandle.volume != null && Number.isFinite(providerCandle.volume)) {
      const minuteMap = new Map<number, number>();
      minuteMap.set(providerCandle.time, providerCandle.volume);
      bucketConstituentMinutes.set(bucketStart, minuteMap);
      initialVolume = providerCandle.volume;
    }
    return [{ ...providerCandle, time: bucketStart, volume: initialVolume }];
  }

  const latest = existing[existing.length - 1];
  if (bucketStart < latest.time) return existing; // out-of-order live update; reconcile in the next milestone.

  if (bucketStart === latest.time) {
    let newVolume: number | null = latest.volume ?? null;
    if (interval === '1m') {
      newVolume = providerCandle.volume ?? latest.volume ?? null;
    } else if (providerCandle.volume != null && Number.isFinite(providerCandle.volume)) {
      let minuteMap = bucketConstituentMinutes.get(bucketStart);
      if (!minuteMap) {
        minuteMap = new Map<number, number>();
        bucketConstituentMinutes.set(bucketStart, minuteMap);
      }
      // Replace this constituent minute's volume (do not accumulate repeatedly on each tick)
      minuteMap.set(providerCandle.time, providerCandle.volume);
      newVolume = Array.from(minuteMap.values()).reduce((sum, v) => sum + v, 0);
    }

    const updated: Candle = interval === '1m'
      ? {
          ...latest,
          open: providerCandle.open,
          high: providerCandle.high,
          low: providerCandle.low,
          close: providerCandle.close,
          volume: newVolume,
        }
      : {
          ...latest,
          high: Math.max(latest.high, providerCandle.high),
          low: Math.min(latest.low, providerCandle.low),
          close: providerCandle.close,
          volume: newVolume,
        };
    const next = existing.slice();
    next[next.length - 1] = updated;
    return next;
  }

  // Clean up older buckets from cache
  for (const k of bucketConstituentMinutes.keys()) {
    if (k < bucketStart - 86400) bucketConstituentMinutes.delete(k);
  }

  let newBucketVolume: number | null = null;
  if (interval === '1m') {
    newBucketVolume = providerCandle.volume ?? null;
  } else if (providerCandle.volume != null && Number.isFinite(providerCandle.volume)) {
    const minuteMap = new Map<number, number>();
    minuteMap.set(providerCandle.time, providerCandle.volume);
    bucketConstituentMinutes.set(bucketStart, minuteMap);
    newBucketVolume = providerCandle.volume;
  }

  // For higher intervals, a new bucket can be appended only when the provider's
  // I1 candle begins exactly at that bucket's opening timestamp; otherwise the
  // real interval open is unknown and we intentionally leave a gap.
  if (interval !== '1m' && providerCandle.time !== bucketStart) return existing;
  const next = [...existing, {
    time: bucketStart,
    open: providerCandle.open,
    high: providerCandle.high,
    low: providerCandle.low,
    close: providerCandle.close,
    volume: newBucketVolume,
  }];
  return next;
}
/** Merge an overlapping REST snapshot after reconnect. REST is authoritative for
 * overlapping historical bars, while a live candle at the snapshot's final time
 * is preserved because it may contain a tick newer than the REST response. Gaps
 * are filled only with provider-returned candles; no flat bars are synthesized. */
export function mergeReconciledHistory(existing: Candle[], reconciled: Candle[]): Candle[] {
  if (reconciled.length === 0) return existing;
  const historyByTime = new Map<number, Candle>();
  for (const candle of reconciled) {
    if (!Number.isFinite(candle.time) || !Number.isFinite(candle.open) ||
      !Number.isFinite(candle.high) || !Number.isFinite(candle.low) ||
      !Number.isFinite(candle.close) ||
      candle.high < Math.max(candle.open, candle.close, candle.low) ||
      candle.low > Math.min(candle.open, candle.close, candle.high)) continue;
    historyByTime.set(candle.time, candle);
  }
  if (historyByTime.size === 0) return existing;
  const historyTimes = [...historyByTime.keys()].sort((a, b) => a - b);
  const lastHistoryTime = historyTimes[historyTimes.length - 1];
  const merged = new Map<number, Candle>();
  for (const candle of existing) merged.set(candle.time, candle);
  // Overlapping history repairs gaps/revisions. Existing bars later than the
  // snapshot remain because they may have arrived via the live stream mid-fetch.
  for (const [time, candle] of historyByTime) {
    if (time !== lastHistoryTime || !merged.has(time)) merged.set(time, candle);
  }
  return [...merged.values()].sort((a, b) => a.time - b.time);
}

