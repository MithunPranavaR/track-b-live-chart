import { useEffect, useState } from 'react';
import { getNseSwingUniverseIndices } from './nse-swing-api';
import type { NseSwingIndexSnapshotRow } from '../types/nse-swing';

export const DEFAULT_CORE_INDEX_CODES: string[] = [
  'NIFTY_50',
  'NIFTY_BANK',
  'NIFTY_FINANCIAL_SERVICES',
  'NIFTY_NEXT_50',
  'NIFTY_MIDCAP_150',
  'NIFTY_SMALLCAP_250',
  'NIFTY_IT',
  'NIFTY_AUTO',
  'NIFTY_PHARMA',
  'NIFTY_METAL',
];

type Listener = (rows: NseSwingIndexSnapshotRow[]) => void;

let _cachedIndices: NseSwingIndexSnapshotRow[] | null = null;
let _inFlight: Promise<NseSwingIndexSnapshotRow[]> | null = null;
const _listeners = new Set<Listener>();

function _emit(rows: NseSwingIndexSnapshotRow[]) {
  _cachedIndices = rows;
  _listeners.forEach((fn) => fn(rows));
}

export async function refreshActiveIndices(force = false): Promise<NseSwingIndexSnapshotRow[]> {
  if (!force && _cachedIndices !== null) {
    return _cachedIndices;
  }
  if (!force && _inFlight) {
    return _inFlight;
  }
  _inFlight = getNseSwingUniverseIndices()
    .then((res) => {
      const rows = Array.isArray(res?.indices) ? res.indices : [];
      _emit(rows);
      return rows;
    })
    .catch(() => _cachedIndices ?? [])
    .finally(() => {
      _inFlight = null;
    });
  return _inFlight;
}

export function notifyActiveIndicesChanged(): void {
  _cachedIndices = null;
  void refreshActiveIndices(true);
}

/**
 * Shared dynamic active NSE index registry hook consumed by ALL 11 NSE Swing tabs.
 * Automatically updates across every mounted tab when an index is added or removed in Data & Universe.
 */
export function useActiveIndices() {
  const [indices, setIndices] = useState<NseSwingIndexSnapshotRow[]>(() => _cachedIndices ?? []);

  useEffect(() => {
    const listener: Listener = (rows) => setIndices(rows);
    _listeners.add(listener);
    if (_cachedIndices === null) {
      void refreshActiveIndices(false);
    } else {
      setIndices(_cachedIndices);
    }
    return () => {
      _listeners.delete(listener);
    };
  }, []);

  const codes = indices.length > 0 ? indices.map((r) => r.index_code) : DEFAULT_CORE_INDEX_CODES;
  const count = codes.length;
  const labelMap: Record<string, string> = {};
  for (const r of indices) {
    labelMap[r.index_code] = r.display_name;
  }

  return {
    indices,
    codes,
    count,
    labelMap,
    formatIndexLabel: (code: string) => labelMap[code] || code.replace(/_/g, ' '),
    refresh: () => refreshActiveIndices(true),
  };
}
