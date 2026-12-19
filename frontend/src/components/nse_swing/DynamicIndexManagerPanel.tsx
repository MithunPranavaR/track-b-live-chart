import React, { useEffect, useMemo, useState } from 'react';
import { Check, Lock, Plus, RefreshCw, Search, Trash2 } from 'lucide-react';
import {
  addNseSwingUniverseIndex,
  enableNseSwingUniverseIndex,
  getNseSwingIndexCatalog,
  removeNseSwingUniverseIndex,
} from '../../lib/nse-swing-api';
import { nseSwingQueryCache } from '../../lib/nse-swing-query-cache';
import { notifyActiveIndicesChanged } from '../../lib/useActiveIndices';
import type { NseSwingIndexCatalogItem } from '../../types/nse-swing';
import type { NseSwingNotifyFn } from './NseSwingWorkspace';

interface Props {
  onUniverseChanged: () => void;
  onNotify?: NseSwingNotifyFn;
}

const KIND_FILTERS = ['ALL', 'BROAD_MARKET', 'SECTOR', 'THEMATIC', 'STRATEGY'] as const;

export const DynamicIndexManagerPanel: React.FC<Props> = ({ onUniverseChanged, onNotify }) => {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [kindFilter, setKindFilter] = useState<string>('ALL');
  const [items, setItems] = useState<NseSwingIndexCatalogItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyCode, setBusyCode] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Custom official niftyindices.com CSV form
  const [showCustom, setShowCustom] = useState(false);
  const [customCode, setCustomCode] = useState('');
  const [customName, setCustomName] = useState('');
  const [customKind, setCustomKind] = useState<'BROAD_MARKET' | 'SECTOR' | 'THEMATIC' | 'STRATEGY'>('THEMATIC');
  const [customCsvUrl, setCustomCsvUrl] = useState('');

  const loadCatalog = async () => {
    setLoading(true);
    setErr(null);
    try {
      const res = await getNseSwingIndexCatalog();
      setItems(res.items || []);
    } catch (e: any) {
      setErr(e?.message || 'Failed loading official NSE index catalog');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open && items.length === 0) {
      void loadCatalog();
    }
  }, [open]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return items.filter((it) => {
      if (kindFilter !== 'ALL' && it.index_kind !== kindFilter) return false;
      if (!q) return true;
      return `${it.index_code} ${it.display_name} ${it.index_kind} ${it.description}`.toLowerCase().includes(q);
    });
  }, [items, search, kindFilter]);

  const afterMutation = async (title: string, message: string) => {
    nseSwingQueryCache.invalidateAllSummaries();
    notifyActiveIndicesChanged();
    await loadCatalog();
    onUniverseChanged();
    onNotify?.({ type: 'success', title, message, showToast: true });
  };

  const handleAddOrEnable = async (item: NseSwingIndexCatalogItem) => {
    setBusyCode(item.index_code);
    setErr(null);
    try {
      const res = item.is_added
        ? await enableNseSwingUniverseIndex(item.index_code, true, !item.is_core)
        : await addNseSwingUniverseIndex({ index_code: item.index_code, fetch_constituents_now: true, experimental_opt_in: !item.is_core });
      await afterMutation(
        `Added ${res.display_name}`,
        `${res.constituents_imported} constituents (${res.net_new_instruments_added} net-new stocks, ${res.overlap_with_existing_universe} overlap). Active across all ${res.configured_index_count} indices (${res.deduplicated_unique_count} unique stocks).`
      );
    } catch (e: any) {
      const m = e?.message || `Failed onboarding ${item.index_code}`;
      setErr(m);
      onNotify?.({ type: 'error', title: 'Index Onboarding Failed', message: m, showToast: true });
    } finally {
      setBusyCode(null);
    }
  };

  const handleRemove = async (item: NseSwingIndexCatalogItem) => {
    if (item.is_benchmark_locked) return;
    setBusyCode(item.index_code);
    setErr(null);
    try {
      const res = await removeNseSwingUniverseIndex(item.index_code);
      await afterMutation(
        `Removed ${res.display_name}`,
        `Soft-disabled from active universe (historical scans & snapshots preserved). Active: ${res.configured_index_count} indices · ${res.deduplicated_unique_count} unique stocks.`
      );
    } catch (e: any) {
      const m = e?.message || `Failed removing ${item.index_code}`;
      setErr(m);
      onNotify?.({ type: 'error', title: 'Index Removal Failed', message: m, showToast: true });
    } finally {
      setBusyCode(null);
    }
  };

  const handleCustomSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!customCode.trim() || !customCsvUrl.trim()) return;
    const normCode = customCode.trim().toUpperCase().replace(/[^A-Z0-9_]+/g, '_');
    setBusyCode(normCode);
    setErr(null);
    try {
      const res = await addNseSwingUniverseIndex({
        index_code: normCode,
        display_name: customName.trim() || undefined,
        index_kind: customKind,
        csv_url: customCsvUrl.trim(),
        fetch_constituents_now: true,
        experimental_opt_in: true,
      });
      setCustomCode('');
      setCustomName('');
      setCustomCsvUrl('');
      setShowCustom(false);
      await afterMutation(
        `Added Custom Index ${res.display_name}`,
        `Validated CSV & onboarded ${res.constituents_imported} constituents (${res.net_new_instruments_added} net-new). Propagated across all NSE Swing tabs.`
      );
    } catch (e2: any) {
      const m = e2?.message || 'Custom index validation failed';
      setErr(m);
      onNotify?.({ type: 'error', title: 'Custom Index Failed', message: m, showToast: true });
    } finally {
      setBusyCode(null);
    }
  };

  return (
    <div className="nse-panel p-3.5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-white">Canonical 10-Index Lock &amp; Experimental NSE Index Catalog</h3>
          <p className="text-[11px] text-slate-400">
            The original 10 NSE indices remain the canonical baseline. Additional indices from the 42-index catalog require explicit opt-in and never modify historical PIT snapshots or frozen scans.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            className="nse-primary-btn text-xs"
            style={{ height: 30 }}
          >
            <Plus size={13} aria-hidden="true" />
            <span>{open ? 'Hide Index Catalog' : 'Search & Add NSE Index'}</span>
          </button>
        </div>
      </div>

      {open && (
        <div className="space-y-3 pt-2 border-t border-slate-800/80">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-[220px]">
              <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search NSE indices (e.g., FMCG, Defence, Energy, Realty, PSU Bank, Nifty 500, Momentum...)"
                className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-[#070b12] border border-slate-700 text-xs text-slate-100 placeholder:text-slate-500"
              />
            </div>
            <div className="flex flex-wrap items-center gap-1 text-[11px] font-mono">
              {KIND_FILTERS.map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setKindFilter(k)}
                  className={`px-2 py-1 rounded border transition-colors ${
                    kindFilter === k
                      ? 'bg-sky-500/20 text-sky-300 border-sky-500/45'
                      : 'bg-[#070b12] text-slate-400 border-slate-800 hover:text-slate-200'
                  }`}
                >
                  {k.replace(/_/g, ' ')}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => setShowCustom((v) => !v)}
              className="nse-ghost-btn text-[11px]"
            >
              {showCustom ? 'Close Custom CSV' : '+ Custom CSV URL'}
            </button>
          </div>

          {err && (
            <div className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300 font-mono">
              {err}
            </div>
          )}

          {showCustom && (
            <form onSubmit={handleCustomSubmit} className="p-3 rounded-lg bg-[#070b12] border border-slate-800 grid grid-cols-1 md:grid-cols-5 gap-2 text-xs">
              <input
                type="text"
                required
                value={customCode}
                onChange={(e) => setCustomCode(e.target.value)}
                placeholder="Code (e.g. NIFTY_EV)"
                className="px-2.5 py-1.5 rounded bg-[#0b111e] border border-slate-700 text-slate-100 font-mono"
              />
              <input
                type="text"
                value={customName}
                onChange={(e) => setCustomName(e.target.value)}
                placeholder="Display Name (e.g. Nifty EV)"
                className="px-2.5 py-1.5 rounded bg-[#0b111e] border border-slate-700 text-slate-100"
              />
              <select
                value={customKind}
                onChange={(e) => setCustomKind(e.target.value as any)}
                className="px-2.5 py-1.5 rounded bg-[#0b111e] border border-slate-700 text-slate-100 font-mono"
              >
                <option value="BROAD_MARKET">BROAD MARKET</option>
                <option value="SECTOR">SECTOR</option>
                <option value="THEMATIC">THEMATIC</option>
                <option value="STRATEGY">STRATEGY</option>
              </select>
              <input
                type="url"
                required
                value={customCsvUrl}
                onChange={(e) => setCustomCsvUrl(e.target.value)}
                placeholder="https://www.niftyindices.com/IndexConstituent/..."
                className="px-2.5 py-1.5 rounded bg-[#0b111e] border border-slate-700 text-slate-100 font-mono"
              />
              <button
                type="submit"
                disabled={busyCode !== null}
                className="nse-primary-btn text-xs justify-center"
              >
                {busyCode ? 'Validating...' : 'Validate & Add'}
              </button>
            </form>
          )}

          {loading ? (
            <div className="py-6 text-center text-xs text-slate-400 font-mono">Loading official NSE index catalog...</div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2 max-h-80 overflow-y-auto pr-1">
              {filtered.map((item) => {
                const isBusy = busyCode === item.index_code;
                return (
                  <div
                    key={item.index_code}
                    className={`p-2.5 rounded-lg border flex flex-col justify-between gap-2 ${
                      item.is_enabled
                        ? 'bg-emerald-500/5 border-emerald-500/30'
                        : 'bg-[#070b12] border-slate-800 hover:border-slate-700'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                          <span>{item.display_name}</span>
                          {item.is_core && (
                            <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                              CORE
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] font-mono text-slate-500">
                          {item.index_code} · {item.index_kind.replace(/_/g, ' ')}
                        </div>
                      </div>
                      {item.is_enabled ? (
                        item.is_benchmark_locked ? (
                          <span
                            title="Core market-regime benchmark cannot be removed"
                            className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700"
                          >
                            <Lock size={10} /> Benchmark
                          </span>
                        ) : (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleRemove(item)}
                            className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-1 rounded bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/35"
                          >
                            {isBusy ? <RefreshCw size={10} className="animate-spin" /> : <Trash2 size={10} />}
                            <span>Remove</span>
                          </button>
                        )
                      ) : (
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => handleAddOrEnable(item)}
                          className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-1 rounded bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/35"
                        >
                          {isBusy ? <RefreshCw size={10} className="animate-spin" /> : <Plus size={10} />}
                          <span>{isBusy ? 'Importing...' : item.is_added ? 'Re-enable' : 'Add & Import'}</span>
                        </button>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-400 leading-snug">{item.description}</div>
                    {item.is_enabled && (
                      <div className="text-[10px] font-mono text-emerald-300/90 flex items-center gap-1">
                        <Check size={10} /> Active · {item.constituent_count} constituents
                        {item.provider_instrument_key ? ` · ${item.provider_instrument_key}` : ''}
                      </div>
                    )}
                  </div>
                );
              })}
              {filtered.length === 0 && (
                <div className="col-span-full py-6 text-center text-xs text-slate-500 font-mono">
                  No catalog indices match &ldquo;{search}&rdquo;. Use &ldquo;+ Custom CSV URL&rdquo; to add any official niftyindices.com index.
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
