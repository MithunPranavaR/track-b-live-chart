import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  Download,
  FileText,
  FlaskConical,
  GitBranch,
  History,
  Play,
  Radio,
  RefreshCw,
  Search,
  ShieldCheck,
  Skull,
  Sparkles,
  Zap,
} from 'lucide-react';
import {
  createEvoShadowSignal,
  generateEvoOpsReport,
  getEvoExperiments,
  getEvoFailureIntelligence,
  getEvoHealth,
  getEvoLineage,
  getEvoMemory,
  getEvoOpsMonitor,
  getEvoOpsReports,
  getEvoOverview,
  getEvoReconciliation,
  getEvoShadowState,
  getEvoSimilarScenarios,
  triggerEvoBootstrap,
  triggerEvoChallenger,
  triggerEvoNightlyCycle,
  triggerEvoOptuna,
  triggerEvoShadowTick,
  type EvoDomainCard,
  type EvoDomainId,
  type EvoExperimentsResponse,
  type EvoFailureIntelResponse,
  type EvoLineageResponse,
  type EvoMemoryResponse,
  type EvoOperationalHealthResponse,
  type EvoOpsMonitorResponse,
  type EvoOpsReportItem,
  type EvoOverviewResponse,
  type EvoReconciliationItem,
  type EvoShadowResponse,
  type EvoSimilarResponse,
} from '../../lib/evolution-api';
import './strategy-evolution.css';

type EvoSubTab =
  | 'overview'
  | 'ops_monitor'
  | 'studio'
  | 'failure_intel'
  | 'memory'
  | 'shadow'
  | 'lineage';

const DOMAIN_ORDER: Array<{ id: EvoDomainId; label: string }> = [
  { id: 'INDEX_FNO', label: 'Index & F&O' },
  { id: 'EQUITY_SWING', label: 'Equity Swing (40)' },
  { id: 'NSE_SWING_ENGINE', label: 'NSE Swing Backtester' },
  { id: 'MULTIBAGGER', label: 'Multibagger Lab' },
];

const SUB_TABS: Array<{ id: EvoSubTab; label: string; icon: React.FC<{ size?: number }> }> = [
  { id: 'overview', label: 'Evolution Overview', icon: Cpu },
  { id: 'ops_monitor', label: '24/7 Ops & Reports', icon: Activity },
  { id: 'studio', label: 'Experiment Studio', icon: FlaskConical },
  { id: 'failure_intel', label: 'Failure Intelligence', icon: Brain },
  { id: 'memory', label: 'Strategy Memory & Graveyard', icon: Database },
  { id: 'shadow', label: 'Live Shadow Trading', icon: Radio },
  { id: 'lineage', label: 'Champion-Challenger Lineage', icon: GitBranch },
];

function fmtNum(val: number | null | undefined, digits = 2, suffix = ''): string {
  if (val == null || !Number.isFinite(val)) return '—';
  return `${val.toFixed(digits)}${suffix}`;
}

function fmtSigned(val: number | null | undefined, digits = 2, suffix = ''): string {
  if (val == null || !Number.isFinite(val)) return '—';
  const sign = val > 0 ? '+' : '';
  return `${sign}${val.toFixed(digits)}${suffix}`;
}

function fmtInr(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '—';
  const sign = val < 0 ? '-' : val > 0 ? '+' : '';
  return `${sign}₹${Math.abs(val).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
}

function verdictBadgeClass(verdict: string): string {
  const v = (verdict || '').toUpperCase();
  if (v.includes('PROMOTED') || v.includes('PASS') || v === 'ACTIVE_CHAMPION') return 'evo-badge evo-badge-emerald';
  if (v.includes('REJECT') || v.includes('FAIL') || v.includes('BLOCK')) return 'evo-badge evo-badge-rose';
  if (v.includes('PROPOSED') || v.includes('SHADOW')) return 'evo-badge evo-badge-amber';
  return 'evo-badge evo-badge-sky';
}

interface StrategyEvolutionWorkspaceProps {
  initialDomain?: EvoDomainId;
}

export const StrategyEvolutionWorkspace: React.FC<StrategyEvolutionWorkspaceProps> = ({
  initialDomain = 'INDEX_FNO',
}) => {
  const [domain, setDomain] = useState<EvoDomainId>(initialDomain);
  const [subTab, setSubTab] = useState<EvoSubTab>('overview');

  useEffect(() => {
    setDomain(initialDomain);
  }, [initialDomain]);

  // Core state
  const [overview, setOverview] = useState<EvoOverviewResponse | null>(null);
  const [health, setHealth] = useState<EvoOperationalHealthResponse | null>(null);
  const [reconciliation, setReconciliation] = useState<EvoReconciliationItem[]>([]);
  const [experiments, setExperiments] = useState<EvoExperimentsResponse | null>(null);
  const [failureIntel, setFailureIntel] = useState<EvoFailureIntelResponse | null>(null);
  const [memory, setMemory] = useState<EvoMemoryResponse | null>(null);
  const [shadow, setShadow] = useState<EvoShadowResponse | null>(null);
  const [lineage, setLineage] = useState<EvoLineageResponse | null>(null);
  const [opsMonitor, setOpsMonitor] = useState<EvoOpsMonitorResponse | null>(null);
  const [opsReports, setOpsReports] = useState<EvoOpsReportItem[]>([]);
  const [selectedReportId, setSelectedReportId] = useState<string | null>(null);

  const [loading, setLoading] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Filters & Pagination
  const [expPage, setExpPage] = useState(1);
  const [expVerdict, setExpVerdict] = useState('ALL');
  const [memPage, setMemPage] = useState(1);
  const [memOutcome, setMemOutcome] = useState('ALL');
  const [memCause, setMemCause] = useState('ALL');
  const [memSearch, setMemSearch] = useState('');
  const [expandedMemId, setExpandedMemId] = useState<string | null>(null);
  const [similarDrawer, setSimilarDrawer] = useState<EvoSimilarResponse | null>(null);
  const [similarLoading, setSimilarLoading] = useState(false);

  // Experiment Studio Controls
  const [studioStrategyKey, setStudioStrategyKey] = useState('');
  const [optunaTrials, setOptunaTrials] = useState(10);
  const [patchNiftyAligned, setPatchNiftyAligned] = useState(true);
  const [patchMaxVix, setPatchMaxVix] = useState<string>('18');
  const [patchMinVolRatio, setPatchMinVolRatio] = useState<string>('1.1');
  const [patchMinDelivery, setPatchMinDelivery] = useState<string>('');
  const [patchMinRs20, setPatchMinRs20] = useState<string>('');
  const [patchAvoidEventsDays, setPatchAvoidEventsDays] = useState<string>('2');
  const [patchMaxEntryHour, setPatchMaxEntryHour] = useState<string>('14.5');
  const [studioResult, setStudioResult] = useState<Record<string, any> | null>(null);

  // Paper Shadow Signal Form
  const [shSymbol, setShSymbol] = useState('RELIANCE');
  const [shInstrumentKey, setShInstrumentKey] = useState('NSE_EQ|INE002A01018');
  const [shDirection, setShDirection] = useState('LONG');
  const [shPrice, setShPrice] = useState('1285');
  const [shStop, setShStop] = useState('1235');
  const [shTarget, setShTarget] = useState('1370');
  const [shQty, setShQty] = useState('10');

  const activeDomainCard: EvoDomainCard | null = useMemo(() => {
    if (!overview) return null;
    return overview.domains.find((d) => d.domain === domain) ?? overview.domains[0] ?? null;
  }, [overview, domain]);

  const loadActiveView = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, hl, rc] = await Promise.all([
        getEvoOverview(),
        getEvoHealth().catch(() => null),
        getEvoReconciliation('ALL').catch(() => null),
      ]);
      setOverview(ov);
      if (hl) setHealth(hl);
      if (rc) setReconciliation(rc.items || []);

      if (subTab === 'studio') {
        const res = await getEvoExperiments({ domain, page: expPage, page_size: 15, verdict: expVerdict });
        setExperiments(res);
        if (res.strategies.length > 0 && !res.strategies.some((s) => s.strategy_key === studioStrategyKey)) {
          setStudioStrategyKey(res.strategies[0].strategy_key);
        }
      } else if (subTab === 'failure_intel') {
        const res = await getEvoFailureIntelligence(domain);
        setFailureIntel(res);
      } else if (subTab === 'memory') {
        const res = await getEvoMemory({
          domain,
          outcome: memOutcome,
          cause: memCause,
          search: memSearch,
          page: memPage,
          page_size: 15,
        });
        setMemory(res);
      } else if (subTab === 'shadow') {
        const res = await getEvoShadowState(domain);
        setShadow(res);
      } else if (subTab === 'ops_monitor') {
        const [mon, reps] = await Promise.all([
          getEvoOpsMonitor(),
          getEvoOpsReports(undefined, true),
        ]);
        setOpsMonitor(mon);
        setOpsReports(reps.items || []);
        if ((reps.items || []).length > 0) {
          setSelectedReportId((prev) => prev || reps.items[0].report_id);
        }
      } else if (subTab === 'lineage') {
        const res = await getEvoLineage(domain);
        setLineage(res);
      }
    } catch (e: any) {
      setError(e?.message || 'Failed to load Strategy Evolution Lab data.');
    } finally {
      setLoading(false);
    }
  }, [domain, subTab, expPage, expVerdict, memOutcome, memCause, memSearch, memPage, studioStrategyKey]);

  useEffect(() => {
    loadActiveView();
  }, [loadActiveView]);

  const handleSwitchDomain = (nextDom: EvoDomainId) => {
    setDomain(nextDom);
    setExpPage(1);
    setMemPage(1);
    setStudioResult(null);
    setSimilarDrawer(null);
    setExpandedMemId(null);
  };

  const handleRunNightlyCycle = async () => {
    setActionBusy('nightly');
    setError(null);
    setBanner(null);
    try {
      const res = await triggerEvoNightlyCycle([domain], Boolean(overview?.ollama_status?.available));
      setBanner(`Nightly evolution cycle completed for ${domain} (${res?.domains?.[domain]?.status || 'OK'}). Sealed holdout untouched.`);
      await loadActiveView();
    } catch (e: any) {
      setError(e?.message || 'Nightly evolution cycle failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleGenerateOpsReport = async (kind: 'DAILY' | 'WEEKLY') => {
    setActionBusy(`report_${kind}`);
    setError(null);
    setBanner(null);
    try {
      const rep = await generateEvoOpsReport(kind, true);
      setBanner(`Generated ${kind} Ops & Research Report (${rep.period_key}) — integrity=${rep.integrity_clean ? 'CLEAN' : 'ALERT'}.`);
      setSelectedReportId(rep.report_id);
      await loadActiveView();
    } catch (e: any) {
      setError(e?.message || `Failed to generate ${kind} report.`);
    } finally {
      setActionBusy(null);
    }
  };

  const handleDownloadReportMarkdown = (rep: EvoOpsReportItem) => {
    const content = rep.markdown_body || `# ${rep.title}\n`;
    const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `marketlab_${rep.report_kind.toLowerCase()}_${rep.period_key}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleRunBootstrap = async () => {
    setActionBusy('bootstrap');
    setError(null);
    setBanner(null);
    try {
      const res = await triggerEvoBootstrap([domain], 1200, false);
      const ing = res?.ingest?.[domain];
      setBanner(
        `Historical memory sync for ${domain} completed (+${ing?.experiments_added ?? 0} experiments, +${ing?.trades_added ?? 0} trades).`
      );
      await loadActiveView();
    } catch (e: any) {
      setError(e?.message || 'Memory bootstrap failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleRunChallenger = async (customStrategyKey?: string, customPatch?: Record<string, any>, hypothesisId?: string) => {
    const skey = customStrategyKey || studioStrategyKey || activeDomainCard?.active_champion?.strategy_key;
    if (!skey) return;
    setActionBusy('challenger');
    setError(null);
    setBanner(null);
    try {
      const patch: Record<string, any> = customPatch ? { ...customPatch } : {};
      if (!customPatch) {
        if (patchNiftyAligned) patch.require_nifty_trend_aligned = true;
        if (patchMaxVix.trim()) patch.max_india_vix = parseFloat(patchMaxVix);
        if (patchMinVolRatio.trim()) patch.min_volume_ratio_20d = parseFloat(patchMinVolRatio);
        if (patchMinDelivery.trim()) patch.min_delivery_pct = parseFloat(patchMinDelivery);
        if (patchMinRs20.trim()) patch.min_rs_20d_pct = parseFloat(patchMinRs20);
        if (patchAvoidEventsDays.trim()) patch.min_days_from_event = parseInt(patchAvoidEventsDays, 10);
        if (patchMaxEntryHour.trim()) patch.max_entry_hour_ist = parseFloat(patchMaxEntryHour);
      }
      const res = await triggerEvoChallenger({
        domain,
        strategy_key: skey,
        patch,
        hypothesis_id: hypothesisId ?? null,
      });
      setStudioResult(res);
      setBanner(
        `Challenger v${res.version_num ?? '?'} evaluated for ${skey}: ${res.verdict} (Trial #${res.trial_number ?? '—'}, Sealed Holdout Untouched).`
      );
      await loadActiveView();
    } catch (e: any) {
      setError(e?.message || 'Challenger evaluation failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleRunOptuna = async () => {
    const skey = studioStrategyKey || activeDomainCard?.active_champion?.strategy_key;
    if (!skey) return;
    setActionBusy('optuna');
    setError(null);
    setBanner(null);
    try {
      const res = await triggerEvoOptuna({ domain, strategy_key: skey, n_trials: optunaTrials });
      setStudioResult(res);
      const oos = res?.oos_evaluation;
      setBanner(
        `Optuna explored ${res.optuna_trials_explored} IS trials for ${skey} → OOS verdict: ${oos?.verdict ?? 'COMPLETED'} (Trial #${oos?.trial_number ?? '—'}).`
      );
      await loadActiveView();
    } catch (e: any) {
      setError(e?.message || 'Optuna search failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleOpenSimilar = async (memoryId: string) => {
    setSimilarLoading(true);
    setError(null);
    try {
      const res = await getEvoSimilarScenarios(memoryId, 35);
      setSimilarDrawer(res);
    } catch (e: any) {
      setError(e?.message || 'Failed to run k-NN similarity lookup.');
    } finally {
      setSimilarLoading(false);
    }
  };

  const handleShadowTick = async () => {
    setActionBusy('shadow_tick');
    setError(null);
    setBanner(null);
    try {
      const res = await triggerEvoShadowTick();
      setBanner(`Shadow MTM tick completed (${res.status || 'OK'}, open positions updated: ${res.positions_updated ?? 0}, closed: ${res.positions_closed ?? 0}).`);
      await loadActiveView();
    } catch (e: any) {
      setError(e?.message || 'Shadow MTM tick failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleLogShadowSignal = async (e: React.FormEvent) => {
    e.preventDefault();
    const px = parseFloat(shPrice);
    if (!Number.isFinite(px) || px <= 0) {
      setError('Signal price must be a positive number.');
      return;
    }
    setActionBusy('shadow_signal');
    setError(null);
    setBanner(null);
    try {
      const res = await createEvoShadowSignal({
        domain,
        strategy_key: activeDomainCard?.active_champion?.strategy_key || 'MANUAL_PAPER_SHADOW',
        symbol: shSymbol.trim().toUpperCase(),
        instrument_key: shInstrumentKey.trim(),
        direction: shDirection,
        signal_price: px,
        stop_loss: shStop.trim() ? parseFloat(shStop) : null,
        target_price: shTarget.trim() ? parseFloat(shTarget) : null,
        quantity: shQty.trim() ? parseFloat(shQty) : 1,
      });
      setBanner(`Logged PAPER-ONLY shadow signal ${res.position_id?.slice(0, 8)} @ ₹${res.simulated_fill_price} (Zero live orders).`);
      await loadActiveView();
    } catch (err: any) {
      setError(err?.message || 'Failed to log paper shadow signal.');
    } finally {
      setActionBusy(null);
    }
  };

  return (
    <div className="evo-root">
      {/* Top Shell Header + 4-Domain Switcher + 6 Sub-Views */}
      <div className="evo-shell-header">
        <div className="evo-shell-top">
          <div className="evo-title-block">
            <div className="evo-title-icon">
              <Zap size={16} />
            </div>
            <div>
              <div className="evo-title-row">
                <h2 className="evo-title">Strategy Evolution Lab</h2>
                <span className="evo-badge evo-badge-sky">4 ISOLATED DOMAINS</span>
                <span className="evo-badge evo-badge-emerald">PAPER-ONLY · 0 LIVE ORDER ROUTES</span>
                {health && (
                  <span
                    className={
                      health.execution_state === 'RUNNING'
                        ? 'evo-badge evo-badge-emerald'
                        : health.execution_state === 'ERROR' || health.execution_state === 'STOPPED'
                          ? 'evo-badge evo-badge-rose'
                          : 'evo-badge evo-badge-amber'
                    }
                    title={`Standalone Worker ${health.worker_id || 'offline'} | Lease: ${health.lease_status} | Fencing Token: ${health.fencing_token ?? '—'} | WS: ${health.ws_connection_state}`}
                  >
                    Worker: {health.execution_state}
                    {health.pid ? ` · PID ${health.pid}` : ''}
                    {health.fencing_token != null ? ` · Token #${health.fencing_token}` : ''}
                  </span>
                )}
                <span className="evo-badge evo-badge-violet">
                  {overview?.cadence_mode || 'MARKET_SHADOW_AND_NIGHTLY'}
                </span>
                {overview?.ollama_status?.available ? (
                  <span className="evo-badge evo-badge-emerald" title="Local Ollama LLM connected for narrative failure explanations">
                    Ollama: {overview.ollama_status.model || 'llama3.1'}
                  </span>
                ) : (
                  <span className="evo-badge" title="Deterministic rule engine active; Ollama optional">
                    Ollama: Offline (Deterministic Active)
                  </span>
                )}
              </div>
              <div className="evo-subtitle">
                Autonomous walk-forward research, 18-cause failure intelligence, 24-D cross-app PIT Strategy Memory &amp; anti-overfit Champion-Challenger governance.
              </div>
            </div>
          </div>

          <div className="evo-actions">
            <button
              type="button"
              className="evo-btn"
              disabled={actionBusy !== null}
              onClick={handleRunBootstrap}
              title="Idempotently sync latest PostgreSQL backtest runs & enrich 24-D cross-app PIT context"
            >
              <Database size={12} />
              <span>{actionBusy === 'bootstrap' ? 'Syncing…' : 'Sync Memory'}</span>
            </button>
            <button
              type="button"
              className="evo-btn evo-btn-violet"
              disabled={actionBusy !== null}
              onClick={handleRunNightlyCycle}
              title="Run full attribution, hypothesis mining, Optuna/Challenger OOS check & graveyard filing for active domain"
            >
              <Sparkles size={12} />
              <span>{actionBusy === 'nightly' ? 'Evolving…' : 'Run Evolution Cycle'}</span>
            </button>
            <button
              type="button"
              className="evo-btn evo-btn-primary"
              disabled={loading}
              onClick={loadActiveView}
            >
              <RefreshCw size={12} />
              <span>{loading ? 'Loading…' : 'Reload'}</span>
            </button>
          </div>
        </div>

        {/* 4-Domain Switcher Strip */}
        <div className="evo-domain-bar">
          <div className="evo-domain-pills" role="group" aria-label="Isolated Strategy Domains">
            {DOMAIN_ORDER.map((d) => {
              const card = overview?.domains.find((x) => x.domain === d.id);
              const active = domain === d.id;
              return (
                <button
                  key={d.id}
                  type="button"
                  className={`evo-domain-pill ${active ? 'is-active' : ''}`}
                  onClick={() => handleSwitchDomain(d.id)}
                >
                  <span>{d.label}</span>
                  {card && (
                    <span className="evo-domain-pill-count">
                      {card.total_trials_logged.toLocaleString()}T · {card.memory_trades.toLocaleString()}M
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {activeDomainCard && (
            <div className="evo-chip-wrap">
              <span className="evo-badge evo-badge-sky">
                IS: {activeDomainCard.is_window[0]} → {activeDomainCard.is_window[1]}
              </span>
              <span className="evo-badge evo-badge-amber">
                OOS: {activeDomainCard.oos_window[0]} → {activeDomainCard.oos_window[1]}
              </span>
              <span className="evo-badge evo-badge-emerald">
                <ShieldCheck size={10} />
                Sealed Holdout ({activeDomainCard.sealed_holdout[0]}..{activeDomainCard.sealed_holdout[1]}): {activeDomainCard.sealed_holdout_uses} uses
              </span>
            </div>
          )}
        </div>

        {/* 6 Workspace Sub-Views */}
        <nav className="evo-subnav" role="tablist" aria-label="Strategy Evolution Views">
          {SUB_TABS.map((t) => {
            const Icon = t.icon;
            const active = subTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                className={`evo-subtab ${active ? 'is-active' : ''}`}
                onClick={() => setSubTab(t.id)}
              >
                <Icon size={13} />
                <span>{t.label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      {error && (
        <div className="evo-banner evo-banner-err">
          <span>
            <AlertTriangle size={13} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 6 }} />
            {error}
          </span>
          <button type="button" className="evo-btn" onClick={() => setError(null)}>Dismiss</button>
        </div>
      )}

      {banner && (
        <div className="evo-banner evo-banner-info">
          <span>
            <CheckCircle2 size={13} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 6 }} />
            {banner}
          </span>
          <button type="button" className="evo-btn" onClick={() => setBanner(null)}>Dismiss</button>
        </div>
      )}

      {/* ================================================================= */}
      {/* VIEW 1: EVOLUTION OVERVIEW                                        */}
      {/* ================================================================= */}
      {subTab === 'overview' && overview && (
        <>
          <div className="evo-grid-kpi">
            <div className="evo-kpi-card">
              <div className="evo-kpi-label">Stored Experiments</div>
              <div className="evo-kpi-value">{overview.totals.experiments_stored.toLocaleString()}</div>
              <div className="evo-kpi-sub">Across all 4 isolated domains</div>
            </div>
            <div className="evo-kpi-card">
              <div className="evo-kpi-label">PIT Memory Trades</div>
              <div className="evo-kpi-value">{overview.totals.memory_trades.toLocaleString()}</div>
              <div className="evo-kpi-sub">Enriched with 24-D cross-app context</div>
            </div>
            <div className="evo-kpi-card">
              <div className="evo-kpi-label">Skipped Signals Logged</div>
              <div className="evo-kpi-value">{overview.totals.skipped_signals.toLocaleString()}</div>
              <div className="evo-kpi-sub">Risk-budget &amp; filter diagnostics</div>
            </div>
            <div className="evo-kpi-card">
              <div className="evo-kpi-label">Mined Hypotheses</div>
              <div className="evo-kpi-value">{overview.totals.hypotheses}</div>
              <div className="evo-kpi-sub">IS-only, guarded by n ≥ 30</div>
            </div>
            <div className="evo-kpi-card">
              <div className="evo-kpi-label">Graveyard Dead-Ends</div>
              <div className="evo-kpi-value">{overview.totals.graveyard_dead_ends}</div>
              <div className="evo-kpi-sub">Blocked from repeat trials</div>
            </div>
            <div className="evo-kpi-card">
              <div className="evo-kpi-label">Live Shadow Open</div>
              <div className="evo-kpi-value">{overview.totals.live_shadow_open}</div>
              <div className="evo-kpi-sub">
                {overview.market_hours_ist_now ? 'NSE Market Hours Active' : 'Outside NSE Market Hours'}
              </div>
            </div>
          </div>

          {/* 4 Isolated Domain Cards */}
          <div className="evo-grid-4">
            {overview.domains.map((d) => (
              <div
                key={d.domain}
                className={`evo-domain-card ${d.domain === domain ? 'is-selected' : ''}`}
                onClick={() => handleSwitchDomain(d.domain)}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <strong style={{ fontSize: 13, color: '#f8fafc' }}>{d.label}</strong>
                  <span className="evo-badge evo-badge-emerald">
                    Holdout: {d.sealed_holdout_uses}
                  </span>
                </div>
                <div style={{ fontSize: 11, color: 'var(--evo-muted)', lineHeight: 1.4 }}>{d.description}</div>
                <div className="evo-domain-stat-grid">
                  <div className="evo-mini-stat">
                    <div className="evo-mini-stat-label">Trials</div>
                    <div className="evo-mini-stat-val">{d.total_trials_logged.toLocaleString()}</div>
                  </div>
                  <div className="evo-mini-stat">
                    <div className="evo-mini-stat-label">Memory</div>
                    <div className="evo-mini-stat-val">{d.memory_trades.toLocaleString()}</div>
                  </div>
                  <div className="evo-mini-stat">
                    <div className="evo-mini-stat-label">Versions</div>
                    <div className="evo-mini-stat-val">{d.strategy_versions}</div>
                  </div>
                  <div className="evo-mini-stat">
                    <div className="evo-mini-stat-label">Proposed</div>
                    <div className="evo-mini-stat-val evo-warn">{d.hypotheses_proposed}</div>
                  </div>
                  <div className="evo-mini-stat">
                    <div className="evo-mini-stat-label">Graveyard</div>
                    <div className="evo-mini-stat-val evo-neg">{d.graveyard_count}</div>
                  </div>
                  <div className="evo-mini-stat">
                    <div className="evo-mini-stat-label">Skips</div>
                    <div className="evo-mini-stat-val">{d.skipped_signals}</div>
                  </div>
                </div>
                <div style={{ fontSize: 10.5, color: 'var(--evo-subtle)', borderTop: '1px solid rgba(148,163,184,0.1)', paddingTop: 6 }}>
                  <div><strong>Champion:</strong> {d.active_champion?.display_name || 'None'} (v{d.active_champion?.version_num ?? 1})</div>
                  <div><strong>Cost Basis:</strong> {d.cost_model_label}</div>
                </div>
              </div>
            ))}
          </div>

          {/* Cross-App Intelligence Sources + Heartbeats & Jobs */}
          <div className="evo-grid-2">
            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <Database size={14} style={{ color: '#38bdf8' }} />
                  Cross-App PIT Intelligence Feeds Fused Into Strategy Memory
                </h3>
                <span className="evo-badge evo-badge-sky">Zero Look-Ahead</span>
              </div>
              <div className="evo-grid-kpi">
                {Object.entries(overview.cross_app_intelligence_sources).map(([k, v]) => (
                  <div key={k} className="evo-mini-stat">
                    <div className="evo-mini-stat-label">{k.replace(/_/g, ' ')}</div>
                    <div className="evo-mini-stat-val">{Number(v).toLocaleString()}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <Activity size={14} style={{ color: '#34d399' }} />
                  Standalone Worker Operational Health &amp; Recent Autonomous Jobs
                </h3>
                {health && (
                  <span className={health.worker_alive ? 'evo-badge evo-badge-emerald' : 'evo-badge evo-badge-rose'}>
                    {health.worker_alive ? `Lease ACTIVE · Age ${health.heartbeat_age_seconds ?? 0}s` : `Worker ${health.execution_state}`}
                  </span>
                )}
              </div>
              {health && (
                <div className="evo-chip-wrap" style={{ marginBottom: 10 }}>
                  <span className="evo-badge evo-badge-sky">State: {health.execution_state}</span>
                  <span className="evo-badge">Host: {health.hostname || '—'} · PID: {health.pid ?? '—'}</span>
                  <span className="evo-badge evo-badge-violet">Fencing Token: #{health.fencing_token ?? '—'}</span>
                  <span className="evo-badge evo-badge-amber">WS: {health.ws_connection_state}</span>
                  <span className="evo-badge">Last Tick: {health.last_received_tick_utc ? health.last_received_tick_utc.slice(0, 19) + 'Z' : 'None (Market Closed / Idle)'}</span>
                  <span className="evo-badge">PIT: {health.pit_feature_version}</span>
                  <span className="evo-badge">Failures: {health.consecutive_failures}</span>
                </div>
              )}
              <div className="evo-chip-wrap" style={{ marginBottom: 10 }}>
                {overview.heartbeats.map((h) => (
                  <span
                    key={h.component}
                    className={
                      (h.execution_state || h.status) === 'RUNNING' || h.status === 'HEALTHY'
                        ? 'evo-badge evo-badge-emerald'
                        : (h.execution_state || h.status) === 'ERROR' || (h.execution_state || h.status) === 'STOPPED'
                          ? 'evo-badge evo-badge-rose'
                          : 'evo-badge evo-badge-amber'
                    }
                  >
                    {h.component}: {h.execution_state || h.status}
                  </span>
                ))}
              </div>
              <div className="evo-table-wrap">
                <table className="evo-table">
                  <thead>
                    <tr>
                      <th>Domain</th>
                      <th>Job Type</th>
                      <th>Trigger</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {overview.recent_jobs.length === 0 ? (
                      <tr><td colSpan={4} style={{ color: 'var(--evo-muted)' }}>No scheduler jobs recorded yet.</td></tr>
                    ) : (
                      overview.recent_jobs.slice(0, 6).map((j) => (
                        <tr key={j.job_id}>
                          <td className="evo-mono">{j.domain}</td>
                          <td>{j.job_type}</td>
                          <td>{j.trigger_source}</td>
                          <td><span className={verdictBadgeClass(j.status)}>{j.status}</span></td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
          {/* Ingestion Reconciliation & 100% Row-Level PIT Zero-Leak Audit Table */}
          {reconciliation.length > 0 && (
            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <ShieldCheck size={14} style={{ color: '#34d399' }} />
                  4-Domain Ingestion Reconciliation, Deduplication &amp; 100% Row-Level PIT Zero-Leak Audit
                </h3>
                <span className="evo-badge evo-badge-emerald">
                  PIT Leaks: {reconciliation.reduce((acc, r) => acc + (r.pit_leak_violations_count || 0), 0)}
                </span>
              </div>
              <div className="evo-table-wrap">
                <table className="evo-table">
                  <thead>
                    <tr>
                      <th>Domain</th>
                      <th>Source &amp; Kind</th>
                      <th>Raw Source</th>
                      <th>Duplicates</th>
                      <th>Ingested</th>
                      <th>Excluded (Holdout)</th>
                      <th>Pending</th>
                      <th>Unrecoverable</th>
                      <th>Date Span</th>
                      <th>PIT Leaks</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reconciliation.map((r) => (
                      <tr key={r.reconciliation_id} title={r.exclusion_reason || r.notes || ''}>
                        <td className="evo-mono" style={{ fontWeight: 700 }}>{r.domain}</td>
                        <td>
                          <div>{r.source_name}</div>
                          <div style={{ fontSize: 10, color: 'var(--evo-subtle)' }}>{r.record_kind} · {r.checkpoint_cursor || '—'}</div>
                        </td>
                        <td className="evo-mono">{r.source_row_count.toLocaleString()}</td>
                        <td className="evo-mono">{r.duplicate_count.toLocaleString()}</td>
                        <td className="evo-mono evo-pos">{r.ingested_count.toLocaleString()}</td>
                        <td className="evo-mono evo-warn">{(r.explicitly_excluded_count ?? 0).toLocaleString()}</td>
                        <td className="evo-mono">{(r.pending_count ?? 0).toLocaleString()}</td>
                        <td className="evo-mono">{r.missing_data_count.toLocaleString()}</td>
                        <td className="evo-mono" style={{ fontSize: 10.5 }}>{r.earliest_ts || '—'} → {r.latest_ts || '—'}</td>
                        <td>
                          <span className={r.pit_leak_violations_count === 0 ? 'evo-badge evo-badge-emerald' : 'evo-badge evo-badge-rose'}>
                            {r.pit_leak_violations_count}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}

      {/* ================================================================= */}
      {/* VIEW 1B: 24/7 OPERATIONS & RESEARCH MONITOR + DAILY/WEEKLY REPORTS */}
      {/* ================================================================= */}
      {subTab === 'ops_monitor' && opsMonitor && (() => {
        const m = opsMonitor.metrics;
        const w = m['1_worker_uptime_and_restarts'];
        const ex = m['2_experiment_executions'];
        const cov = m['3_source_data_ingestion_coverage'];
        const tk = m['4_last_genuine_market_tick'];
        const ws = m['5_websocket_connection_duration'];
        const evf = m['6_strategy_evaluation_frequency'];
        const pt = m['7_paper_trades_created_and_completed'];
        const dbh = m['8_database_health'];
        const rec = m['9_stale_jobs_and_recovery_events'];
        const integ = m['10_holdout_and_pit_integrity'];
        const cert = opsMonitor.certification_progress;
        const activeRep = opsReports.find((r) => r.report_id === selectedReportId) || opsReports[0] || null;
        return (
          <>
            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <Activity size={13} />
                  24/7 Operations &amp; Research Monitor — Honest Certification &amp; 10 Core Telemetry Dimensions
                </h3>
                <div className="evo-chip-wrap">
                  <span className={integ.integrity_clean ? 'evo-badge evo-badge-emerald' : 'evo-badge evo-badge-rose'}>
                    Integrity: {integ.integrity_clean ? 'CLEAN (0 violations)' : `${integ.total_violations} VIOLATION(S)`}
                  </span>
                  <span className={cert.certified_24x7 ? 'evo-badge evo-badge-emerald' : 'evo-badge evo-badge-amber'}>
                    24/7 Cert: {cert.certified_24x7 ? 'CERTIFIED' : `PENDING (${cert.continuous_uptime_hours}h / 72h)`}
                  </span>
                  <span className="evo-badge evo-badge-sky">{opsMonitor.generated_at_ist}</span>
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(235px, 1fr))', gap: 10 }}>
                <div className="evo-card">
                  <div className="evo-card-label">1. Worker Uptime &amp; Restarts</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {w.execution_state} · {w.estimated_uptime_pct_24h}% (24h)
                  </div>
                  <div className="evo-card-sub">
                    Alive: {w.worker_alive ? `YES (PID ${w.pid}, tok=${w.fencing_token})` : 'NO'} · Uptime: {w.current_uptime_hours}h · Restarts 24h/7d: {w.restart_count_24h}/{w.restart_count_7d} · Gaps 7d: {w.heartbeat_gaps_7d}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">2. Experiment Executions</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {ex.succeeded_total} OK / {ex.failed_total} Failed
                  </div>
                  <div className="evo-card-sub">
                    24h: {ex.last_24h_succeeded} OK / {ex.last_24h_failed} Fail · Invalidated: {ex.invalidated_total} · Promotions: {ex.promotions_total}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">3. Source Ingestion Coverage</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {cov.exact_conservation_sources}/{cov.total_sources} Exact · Pending {cov.pending_eligible_total}
                  </div>
                  <div className="evo-card-sub">
                    Trades: {cov.ingested_trades_total.toLocaleString()} · Skips: {cov.ingested_skips_total.toLocaleString()} · Holdout Excl: {cov.excluded_holdout_total.toLocaleString()}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">4. Last Genuine Market Tick</div>
                  <div className="evo-card-value" style={{ fontSize: 15 }}>
                    {tk.honest_feed_status}
                  </div>
                  <div className="evo-card-sub">
                    Last Tick: {tk.last_received_tick_utc || 'NONE YET'} · 24h/7d/Tot: {tk.genuine_ticks_24h}/{tk.genuine_ticks_7d}/{tk.genuine_ticks_total}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">5. WebSocket Duration</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {ws.ws_connection_state} · {ws.connected_minutes_7d}m (7d)
                  </div>
                  <div className="evo-card-sub">
                    24h: {ws.connected_seconds_24h}s · Disconnects 24h/7d: {ws.disconnect_count_24h}/{ws.disconnect_count_7d} · Reconnects: {ws.reconnect_count_total}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">6. Strategy Evaluation Freq</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {evf.nightly_cycles_completed_7d} Nightly · {evf.signals_evaluated_7d} Sigs (7d)
                  </div>
                  <div className="evo-card-sub">
                    Exp/day (7d): {evf.experiments_per_day_7d} · Shadow Sessions 7d: {evf.shadow_sessions_7d} · Clean Proposed Hyps: {evf.active_proposed_hypotheses}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">7. Paper Trades (Paper-Only)</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {pt.created_total} Created · {pt.completed_total} Closed
                  </div>
                  <div className="evo-card-sub">
                    Open: {pt.open_now} · Realized PnL: {fmtInr(pt.realized_net_pnl_inr)} · Live Orders: {pt.live_broker_order_routes}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">8. Database Health</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {dbh.healthy ? 'HEALTHY' : 'ERROR'} · {dbh.latency_ms}ms
                  </div>
                  <div className="evo-card-sub">
                    {dbh.dialect} · Schema v{dbh.max_schema_version ?? '—'} · Size: {dbh.db_size_mb ?? '—'} MB · Conns: {dbh.active_connections ?? '—'}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">9. Stale Jobs &amp; Recoveries</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {rec.abandoned_recovered_total} Recovered · {rec.dead_letter_total} DLQ
                  </div>
                  <div className="evo-card-sub">
                    Lease Recoveries: {rec.stale_lease_recoveries_total} · Total Heartbeat Gaps: {rec.heartbeat_gaps_total}
                  </div>
                </div>

                <div className="evo-card">
                  <div className="evo-card-label">10. Holdout &amp; PIT Guard</div>
                  <div className="evo-card-value" style={{ fontSize: 16 }}>
                    {integ.total_violations} Violations
                  </div>
                  <div className="evo-card-sub">
                    Entry: {integ.trade_entry_in_holdout} · Exit: {integ.trade_exit_in_holdout} · Skips: {integ.skip_in_holdout} · Uses: {integ.domain_sealed_holdout_uses_total}+{integ.rf_global_ledger_holdout_uses} · Overlaps: {integ.boundary_overlap_errors}
                  </div>
                </div>
              </div>

              <div className="evo-banner" style={{ marginTop: 12, background: 'rgba(14,165,233,0.08)', borderColor: 'rgba(56,189,248,0.28)' }}>
                <span>
                  <strong>24/7 Certification Gate Checklist:</strong>{' '}
                  Reboot Recovery: <strong>{cert.reboot_recovery_verified ? 'VERIFIED' : 'PENDING'}</strong> ·{' '}
                  Live NSE Ticks (09:15–15:30 IST): <strong>{cert.live_nse_tick_capture_verified ? 'VERIFIED' : 'PENDING'}</strong> ·{' '}
                  72h Continuous Uptime: <strong>{cert.continuous_uptime_hours}h / 72h ({cert.uptime_progress_pct}%)</strong> ·{' '}
                  Holdout/PIT Clean: <strong>{cert.integrity_clean_verified ? 'VERIFIED' : 'FAILED'}</strong>
                </span>
              </div>

              {cov.empty_by_design_sources.length > 0 && (
                <div style={{ marginTop: 10, fontSize: 11.5, color: 'var(--evo-subtle)' }}>
                  <strong>Empty-by-Design Discovery Sources (do not draw conclusions):</strong>{' '}
                  {cov.empty_by_design_sources.map((eb) => `${eb.domain}/${eb.source_name} (${eb.record_kind}: 0 ingested, ${eb.excluded_holdout} holdout-quarantined)`).join(' · ')}
                </div>
              )}
            </div>

            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <FileText size={13} />
                  Automated Daily Research &amp; Weekly Strategy-Evolution Reports ({opsReports.length})
                </h3>
                <div className="evo-actions">
                  <button
                    type="button"
                    className="evo-btn evo-btn-primary"
                    disabled={actionBusy !== null}
                    onClick={() => handleGenerateOpsReport('DAILY')}
                  >
                    <Sparkles size={12} />
                    <span>{actionBusy === 'report_DAILY' ? 'Generating…' : 'Generate Daily Report'}</span>
                  </button>
                  <button
                    type="button"
                    className="evo-btn evo-btn-violet"
                    disabled={actionBusy !== null}
                    onClick={() => handleGenerateOpsReport('WEEKLY')}
                  >
                    <Sparkles size={12} />
                    <span>{actionBusy === 'report_WEEKLY' ? 'Generating…' : 'Generate Weekly Report'}</span>
                  </button>
                  {activeRep && (
                    <button
                      type="button"
                      className="evo-btn"
                      onClick={() => handleDownloadReportMarkdown(activeRep)}
                    >
                      <Download size={12} />
                      <span>Download .md</span>
                    </button>
                  )}
                </div>
              </div>

              {opsReports.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--evo-subtle)' }}>
                  No reports generated yet. Click &quot;Generate Daily Report&quot; or wait for the automatic post-close 16:15 IST schedule.
                </div>
              ) : (
                <div style={{ display: 'grid', gridTemplateColumns: 'minmax(260px, 320px) 1fr', gap: 12 }}>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 380, overflowY: 'auto' }}>
                    {opsReports.map((rep) => (
                      <button
                        key={rep.report_id}
                        type="button"
                        onClick={() => setSelectedReportId(rep.report_id)}
                        className="evo-card"
                        style={{
                          textAlign: 'left',
                          cursor: 'pointer',
                          borderColor: activeRep?.report_id === rep.report_id ? 'rgba(56,189,248,0.65)' : undefined,
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                          <span className={rep.report_kind === 'DAILY' ? 'evo-badge evo-badge-sky' : 'evo-badge evo-badge-amber'}>
                            {rep.report_kind} · {rep.period_key}
                          </span>
                          <span className={rep.integrity_clean ? 'evo-badge evo-badge-emerald' : 'evo-badge evo-badge-rose'}>
                            {rep.integrity_clean ? 'CLEAN' : 'ALERT'}
                          </span>
                        </div>
                        <div style={{ fontSize: 11, color: 'var(--evo-subtle)', marginTop: 4 }}>
                          Uptime: {rep.uptime_pct ?? 0}% · Restarts: {rep.restart_count} · Ticks: {rep.genuine_ticks_count}
                        </div>
                      </button>
                    ))}
                  </div>
                  <div className="evo-card" style={{ maxHeight: 380, overflowY: 'auto' }}>
                    <pre className="evo-mono" style={{ fontSize: 11, whiteSpace: 'pre-wrap', margin: 0, lineHeight: 1.5 }}>
                      {activeRep?.markdown_body || 'Select a report to preview.'}
                    </pre>
                  </div>
                </div>
              )}
            </div>

            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <History size={13} />
                  Recent Operational, Restart, Gap &amp; Recovery Events ({rec.recent_events.length})
                </h3>
              </div>
              <div className="evo-table-wrap">
                <table className="evo-table">
                  <thead>
                    <tr>
                      <th>Time (UTC)</th>
                      <th>Event</th>
                      <th>Severity</th>
                      <th>Component</th>
                      <th>Duration / Value</th>
                      <th>Details</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rec.recent_events.length === 0 ? (
                      <tr>
                        <td colSpan={6} style={{ textAlign: 'center', color: 'var(--evo-subtle)' }}>
                          No operational events logged yet.
                        </td>
                      </tr>
                    ) : (
                      rec.recent_events.map((ev) => (
                        <tr key={ev.event_id}>
                          <td className="evo-mono" style={{ fontSize: 10.5 }}>{ev.event_time_utc?.slice(0, 19).replace('T', ' ')}</td>
                          <td className="evo-mono" style={{ fontWeight: 700 }}>{ev.event_type}</td>
                          <td>
                            <span className={ev.severity === 'CRITICAL' ? 'evo-badge evo-badge-rose' : ev.severity === 'WARN' ? 'evo-badge evo-badge-amber' : 'evo-badge evo-badge-sky'}>
                              {ev.severity}
                            </span>
                          </td>
                          <td className="evo-mono">{ev.component}</td>
                          <td className="evo-mono">
                            {ev.duration_seconds != null ? `${ev.duration_seconds}s` : (ev.numeric_value != null ? ev.numeric_value : '—')}
                          </td>
                          <td style={{ fontSize: 11 }}>{ev.message}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        );
      })()}

      {/* ================================================================= */}
      {/* VIEW 2: EXPERIMENT STUDIO (WALK-FORWARD + OPTUNA 5.1)             */}
      {/* ================================================================= */}
      {subTab === 'studio' && (
        <>
          <div className="evo-panel">
            <div className="evo-panel-header">
              <h3 className="evo-panel-title">
                <FlaskConical size={14} style={{ color: '#38bdf8' }} />
                Walk-Forward Challenger &amp; Optuna 5.1 IS-Only Search ({activeDomainCard?.short_label})
              </h3>
              <span className="evo-badge evo-badge-amber">
                Every trial logged into DSR &amp; BH-FDR denominator · Holdout Sealed
              </span>
            </div>

            <div className="evo-form-grid">
              <div className="evo-field">
                <label>Base Strategy</label>
                <select
                  className="evo-select"
                  value={studioStrategyKey}
                  onChange={(e) => setStudioStrategyKey(e.target.value)}
                >
                  {(experiments?.strategies || []).map((s) => (
                    <option key={s.strategy_key} value={s.strategy_key}>
                      {s.display_name} ({s.strategy_key})
                    </option>
                  ))}
                </select>
              </div>
              <div className="evo-field">
                <label>NIFTY Trend Regime</label>
                <select
                  className="evo-select"
                  value={patchNiftyAligned ? 'YES' : 'NO'}
                  onChange={(e) => setPatchNiftyAligned(e.target.value === 'YES')}
                >
                  <option value="YES">Require Trend-Aligned</option>
                  <option value="NO">No Regime Filter</option>
                </select>
              </div>
              <div className="evo-field">
                <label>Max India VIX</label>
                <input className="evo-input" type="number" step="0.5" value={patchMaxVix} onChange={(e) => setPatchMaxVix(e.target.value)} placeholder="e.g. 18" />
              </div>
              <div className="evo-field">
                <label>Min 20D Volume Ratio</label>
                <input className="evo-input" type="number" step="0.1" value={patchMinVolRatio} onChange={(e) => setPatchMinVolRatio(e.target.value)} placeholder="e.g. 1.1" />
              </div>
              <div className="evo-field">
                <label>Min Delivery %</label>
                <input className="evo-input" type="number" step="1" value={patchMinDelivery} onChange={(e) => setPatchMinDelivery(e.target.value)} placeholder="Optional e.g. 45" />
              </div>
              <div className="evo-field">
                <label>Min 20D RS vs Index (%)</label>
                <input className="evo-input" type="number" step="0.5" value={patchMinRs20} onChange={(e) => setPatchMinRs20(e.target.value)} placeholder="Optional e.g. 0" />
              </div>
              <div className="evo-field">
                <label>Event Buffer (Days)</label>
                <input className="evo-input" type="number" step="1" value={patchAvoidEventsDays} onChange={(e) => setPatchAvoidEventsDays(e.target.value)} placeholder="e.g. 2" />
              </div>
              <div className="evo-field">
                <label>Max Entry Hour (IST)</label>
                <input className="evo-input" type="number" step="0.25" value={patchMaxEntryHour} onChange={(e) => setPatchMaxEntryHour(e.target.value)} placeholder="e.g. 14.5" />
              </div>
              <div className="evo-field">
                <label>Optuna IS Trials (4–24)</label>
                <input
                  className="evo-input"
                  type="number"
                  min={4}
                  max={24}
                  value={optunaTrials}
                  onChange={(e) => setOptunaTrials(Math.max(4, Math.min(24, Number(e.target.value) || 8)))}
                />
              </div>
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 12 }}>
              <button
                type="button"
                className="evo-btn evo-btn-primary"
                disabled={actionBusy !== null || !studioStrategyKey}
                onClick={() => handleRunChallenger()}
              >
                <Play size={12} />
                <span>{actionBusy === 'challenger' ? 'Evaluating Challenger…' : 'Evaluate Challenger Walk-Forward'}</span>
              </button>
              <button
                type="button"
                className="evo-btn evo-btn-violet"
                disabled={actionBusy !== null || !studioStrategyKey}
                onClick={handleRunOptuna}
              >
                <Sparkles size={12} />
                <span>{actionBusy === 'optuna' ? 'Running Optuna 5.1…' : `Run Optuna Search (${optunaTrials} IS Trials → 1 OOS Check)`}</span>
              </button>
            </div>

            {studioResult && (
              <div style={{ marginTop: 12 }}>
                <div className="evo-panel-header" style={{ marginBottom: 6 }}>
                  <strong style={{ fontSize: 12 }}>Latest Evaluation Output</strong>
                  <span className={verdictBadgeClass(studioResult.verdict || studioResult.oos_evaluation?.verdict || '')}>
                    {studioResult.verdict || studioResult.oos_evaluation?.verdict || 'DONE'}
                  </span>
                </div>
                <div className="evo-code-box">{JSON.stringify(studioResult, null, 2)}</div>
              </div>
            )}
          </div>

          {/* Paginated Experiment Ledger */}
          <div className="evo-panel">
            <div className="evo-panel-header">
              <h3 className="evo-panel-title">
                <History size={14} style={{ color: '#c084fc' }} />
                Experiment Ledger ({experiments?.total?.toLocaleString() ?? 0} runs in {activeDomainCard?.short_label})
              </h3>
              <select
                className="evo-select"
                value={expVerdict}
                onChange={(e) => { setExpVerdict(e.target.value); setExpPage(1); }}
              >
                <option value="ALL">All Verdicts</option>
                <option value="CHALLENGER_PASS">Challenger Pass</option>
                <option value="REJECTED_OVERFIT">Rejected Overfit</option>
                <option value="REJECTED_GATES">Rejected Gates</option>
                <option value="REJECTED_LOW_SAMPLE">Rejected Low Sample</option>
                <option value="RECORDED">Historical Recorded</option>
              </select>
            </div>

            <div className="evo-table-wrap">
              <table className="evo-table">
                <thead>
                  <tr>
                    <th>Strategy &amp; Scope</th>
                    <th>Kind / Split</th>
                    <th>Trades (Skips)</th>
                    <th>Win %</th>
                    <th>Net Exp %</th>
                    <th>Cost×2 %</th>
                    <th>PF</th>
                    <th>Max DD</th>
                    <th>OOS/IS</th>
                    <th>DSR / FDR q / PBO</th>
                    <th>Verdict</th>
                  </tr>
                </thead>
                <tbody>
                  {(experiments?.items || []).map((r) => (
                    <tr key={r.experiment_id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{r.strategy_key}</div>
                        <div style={{ fontSize: 10.5, color: 'var(--evo-muted)' }}>
                          {r.instrument_scope} · {r.timeframe} · {r.start_date || '—'} → {r.end_date || '—'}
                        </div>
                      </td>
                      <td>
                        <div>{r.run_kind}</div>
                        <div style={{ fontSize: 10, color: 'var(--evo-subtle)' }}>{r.split_tag}</div>
                      </td>
                      <td className="evo-mono">
                        {r.total_trades} {r.skipped_signals > 0 ? <span className="evo-warn">({r.skipped_signals} sk)</span> : null}
                      </td>
                      <td className="evo-mono">{fmtNum(r.win_rate_pct, 1, '%')}</td>
                      <td className={`evo-mono ${(r.net_expectancy_pct ?? 0) > 0 ? 'evo-pos' : (r.net_expectancy_pct ?? 0) < 0 ? 'evo-neg' : ''}`}>
                        {fmtSigned(r.net_expectancy_pct, 3, '%')}
                      </td>
                      <td className={`evo-mono ${(r.cost_2x_expectancy_pct ?? 0) > 0 ? 'evo-pos' : (r.cost_2x_expectancy_pct ?? 0) < 0 ? 'evo-neg' : ''}`}>
                        {fmtSigned(r.cost_2x_expectancy_pct, 3, '%')}
                      </td>
                      <td className="evo-mono">{fmtNum(r.profit_factor, 2)}</td>
                      <td className="evo-mono">{fmtNum(r.max_drawdown_pct, 2, '%')}</td>
                      <td className="evo-mono">{fmtNum(r.oos_to_is_ratio, 2)}</td>
                      <td className="evo-mono" style={{ fontSize: 10.5 }}>
                        {fmtNum(r.dsr_score, 2)} / {fmtNum(r.bh_fdr_q, 3)} / {fmtNum(r.pbo_score, 2)}
                      </td>
                      <td>
                        <span className={verdictBadgeClass(r.verdict)} title={r.gate_failures.join('; ')}>
                          {r.verdict}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {experiments && experiments.total > experiments.page_size && (
              <div className="evo-pagination">
                <span>
                  Page {experiments.page} of {Math.ceil(experiments.total / experiments.page_size)} ({experiments.total} total)
                </span>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button type="button" className="evo-btn" disabled={expPage <= 1} onClick={() => setExpPage((p) => p - 1)}>Prev</button>
                  <button
                    type="button"
                    className="evo-btn"
                    disabled={expPage * experiments.page_size >= experiments.total}
                    onClick={() => setExpPage((p) => p + 1)}
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        </>
      )}

      {/* ================================================================= */}
      {/* VIEW 3: FAILURE INTELLIGENCE (18-CAUSE + HYPOTHESES QUEUE)        */}
      {/* ================================================================= */}
      {subTab === 'failure_intel' && failureIntel && (
        <div className="evo-grid-2">
          <div className="evo-panel">
            <div className="evo-panel-header">
              <h3 className="evo-panel-title">
                <Brain size={14} style={{ color: '#fb7185' }} />
                18-Cause Failure &amp; Success Attribution ({activeDomainCard?.short_label})
              </h3>
            </div>
            <div className="evo-table-wrap">
              <table className="evo-table">
                <thead>
                  <tr>
                    <th>Attribution Cause</th>
                    <th>Outcome</th>
                    <th>Trades</th>
                    <th>Avg Net %</th>
                    <th>MFE / MAE (R)</th>
                  </tr>
                </thead>
                <tbody>
                  {failureIntel.causes_breakdown.map((c, idx) => (
                    <tr key={`${c.cause_code}-${c.outcome_label}-${idx}`}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{c.label}</div>
                        <div style={{ fontSize: 10, color: 'var(--evo-subtle)' }}>{c.cause_code} · {c.category}</div>
                      </td>
                      <td>
                        <span className={c.outcome_label === 'WIN' ? 'evo-badge evo-badge-emerald' : c.outcome_label === 'LOSS' ? 'evo-badge evo-badge-rose' : 'evo-badge'}>
                          {c.outcome_label}
                        </span>
                      </td>
                      <td className="evo-mono">{c.count.toLocaleString()}</td>
                      <td className={`evo-mono ${c.avg_net_return_pct >= 0 ? 'evo-pos' : 'evo-neg'}`}>
                        {fmtSigned(c.avg_net_return_pct, 2, '%')}
                      </td>
                      <td className="evo-mono">
                        {fmtNum(c.avg_mfe_r, 2)} / {fmtNum(c.avg_mae_r, 2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="evo-panel">
            <div className="evo-panel-header">
              <h3 className="evo-panel-title">
                <Sparkles size={14} style={{ color: '#fbbf24' }} />
                IS-Mined Research Hypotheses (Min Sample n ≥ 30 Guard)
              </h3>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {failureIntel.hypotheses.length === 0 ? (
                <div style={{ color: 'var(--evo-muted)', fontSize: 12 }}>No hypotheses mined yet for this domain. Click "Run Evolution Cycle" above.</div>
              ) : (
                failureIntel.hypotheses.map((h) => (
                  <div key={h.hypothesis_id} className="evo-kpi-card" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                      <strong style={{ fontSize: 12.5, color: '#f8fafc' }}>{h.title}</strong>
                      <span className={verdictBadgeClass(h.status)}>{h.status}</span>
                    </div>
                    <div style={{ fontSize: 11.5, color: 'var(--evo-muted)', lineHeight: 1.45 }}>{h.rationale}</div>
                    <div className="evo-chip-wrap">
                      <span className="evo-badge evo-badge-sky">n = {h.supporting_sample_n}</span>
                      {h.cluster_loss_rate_pct != null && (
                        <span className="evo-badge evo-badge-rose">
                          Cluster Loss: {h.cluster_loss_rate_pct.toFixed(1)}% vs Base {fmtNum(h.baseline_loss_rate_pct, 1, '%')}
                        </span>
                      )}
                      {h.p_value_is != null && (
                        <span className="evo-badge evo-badge-violet">IS p = {h.p_value_is.toFixed(4)}</span>
                      )}
                      <span className="evo-badge">{h.proposed_mutation_type}</span>
                    </div>
                    <div className="evo-code-box" style={{ fontSize: 10.5 }}>
                      Patch: {JSON.stringify(h.proposed_patch)}
                    </div>
                    {h.ollama_notes && (
                      <div style={{ fontSize: 11, color: '#a7f3d0', background: 'rgba(16,185,129,0.08)', border: '1px solid rgba(52,211,153,0.25)', borderRadius: 6, padding: '6px 8px' }}>
                        <strong>Ollama Local Critique:</strong> {h.ollama_notes}
                      </div>
                    )}
                    {h.status === 'PROPOSED' && (
                      <div>
                        <button
                          type="button"
                          className="evo-btn evo-btn-primary"
                          disabled={actionBusy !== null}
                          onClick={() => handleRunChallenger(h.strategy_key, h.proposed_patch, h.hypothesis_id)}
                        >
                          <Play size={11} />
                          <span>Test Challenger Out-of-Sample</span>
                        </button>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* VIEW 4: STRATEGY MEMORY + k-NN SIMILAR SCENARIOS + GRAVEYARD      */}
      {/* ================================================================= */}
      {subTab === 'memory' && memory && (
        <>
          <div className="evo-panel">
            <div className="evo-panel-header">
              <h3 className="evo-panel-title">
                <Database size={14} style={{ color: '#38bdf8' }} />
                Permanent 24-D PIT Trade Memory ({memory.total.toLocaleString()} trades)
              </h3>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                <input
                  className="evo-input"
                  style={{ width: 170 }}
                  placeholder="Search symbol / strategy…"
                  value={memSearch}
                  onChange={(e) => { setMemSearch(e.target.value); setMemPage(1); }}
                />
                <select className="evo-select" value={memOutcome} onChange={(e) => { setMemOutcome(e.target.value); setMemPage(1); }}>
                  <option value="ALL">All Outcomes</option>
                  <option value="WIN">Wins</option>
                  <option value="LOSS">Losses</option>
                  <option value="BREAKEVEN">Breakeven</option>
                </select>
                <select className="evo-select" value={memCause} onChange={(e) => { setMemCause(e.target.value); setMemPage(1); }}>
                  <option value="ALL">All Causes</option>
                  <option value="ADVERSE_INDEX_REGIME">Adverse Index Regime</option>
                  <option value="HIGH_VIX_VOLATILITY_SHOCK">High VIX / Volatility Shock</option>
                  <option value="LOW_VOLUME_FAKE_BREAKOUT">Low Volume / Fake Breakout</option>
                  <option value="WEAK_SECTOR_RS">Weak Stock / Sector RS</option>
                  <option value="COST_FRICTION_DRAG">Cost Friction Drag</option>
                  <option value="GAP_THROUGH_STOP">Gap Through Stop</option>
                  <option value="CORPORATE_EVENT_SHOCK">Corporate Event Shock</option>
                  <option value="GAVE_BACK_LARGE_MFE">Profit Giveback (MFE → Loss)</option>
                  <option value="OVER_TURNOVER_EARLY_EXIT">Premature Early Exit</option>
                  <option value="UNKNOWN_OR_AMBIGUOUS">Unknown / Ambiguous</option>
                  <option value="CLEAN_ALPHA_WIN">Clean Alpha Win</option>
                </select>
              </div>
            </div>

            <div className="evo-table-wrap">
              <table className="evo-table">
                <thead>
                  <tr>
                    <th>Symbol &amp; Strategy</th>
                    <th>Dates</th>
                    <th>Outcome</th>
                    <th>Net P&amp;L / Ret %</th>
                    <th>Charges</th>
                    <th>Primary Cause</th>
                    <th>k-NN Sim</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {memory.trades.map((t) => {
                    const isOpen = expandedMemId === t.memory_id;
                    return (
                      <React.Fragment key={t.memory_id}>
                        <tr>
                          <td>
                            <div style={{ fontWeight: 700 }}>{t.symbol} <span style={{ fontWeight: 400, color: 'var(--evo-muted)' }}>({t.direction})</span></div>
                            <div style={{ fontSize: 10.5, color: 'var(--evo-subtle)' }}>{t.strategy_key} · {t.sector || '—'}</div>
                          </td>
                          <td className="evo-mono" style={{ fontSize: 11 }}>
                            {t.entry_date} → {t.exit_date || '—'}
                          </td>
                          <td>
                            <span className={t.outcome_label === 'WIN' ? 'evo-badge evo-badge-emerald' : t.outcome_label === 'LOSS' ? 'evo-badge evo-badge-rose' : 'evo-badge'}>
                              {t.outcome_label}
                            </span>
                          </td>
                          <td className={`evo-mono ${t.net_return_pct >= 0 ? 'evo-pos' : 'evo-neg'}`}>
                            <div>{fmtSigned(t.net_return_pct, 2, '%')}</div>
                            <div style={{ fontSize: 10, color: 'var(--evo-muted)' }}>{fmtInr(t.net_pnl_inr)}</div>
                          </td>
                          <td className="evo-mono" style={{ fontSize: 11 }}>{fmtInr(-Math.abs(t.charges_and_slippage_inr))}</td>
                          <td>
                            <span className="evo-badge evo-badge-sky">{t.primary_cause || 'UNATTRIBUTED'}</span>
                            {t.confidence_tier && (
                              <span className="evo-badge" style={{ marginLeft: 4 }}>
                                {t.confidence_tier} ({Math.round((t.attribution_confidence ?? 0.5) * 100)}%)
                              </span>
                            )}
                            {t.secondary_causes?.length > 0 && (
                              <div style={{ fontSize: 9.5, color: 'var(--evo-muted)', marginTop: 2 }}>
                                +{t.secondary_causes.slice(0, 2).join(', ')}
                              </div>
                            )}
                            <div style={{ fontSize: 10, color: 'var(--evo-subtle)', marginTop: 2 }}>{t.exit_reason}</div>
                          </td>
                          <td className="evo-mono" style={{ fontSize: 10.5 }}>
                            {t.similar_loss_rate_pct != null ? `${t.similar_loss_rate_pct.toFixed(0)}%L (n=${t.similar_count})` : '—'}
                          </td>
                          <td>
                            <div style={{ display: 'flex', gap: 5 }}>
                              <button
                                type="button"
                                className="evo-btn"
                                onClick={() => setExpandedMemId(isOpen ? null : t.memory_id)}
                              >
                                {isOpen ? 'Hide PIT' : '24-D PIT'}
                              </button>
                              <button
                                type="button"
                                className="evo-btn evo-btn-primary"
                                onClick={() => handleOpenSimilar(t.memory_id)}
                              >
                                <Search size={11} />
                                <span>k-NN</span>
                              </button>
                            </div>
                          </td>
                        </tr>
                        {isOpen && (
                          <tr>
                            <td colSpan={8} style={{ background: 'rgba(5, 9, 17, 0.95)' }}>
                              <div style={{ fontSize: 11, fontWeight: 600, marginBottom: 6, color: '#7dd3fc' }}>
                                Strictly Point-in-Time Cross-App Context (known ≤ {t.entry_date}):
                              </div>
                              <div className="evo-chip-wrap">
                                {Object.entries(t.pit_context || {}).map(([k, v]) => (
                                  <span key={k} className="evo-badge">
                                    {k}: {typeof v === 'object' ? JSON.stringify(v) : String(v ?? '—')}
                                  </span>
                                ))}
                              </div>
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {memory.total > memory.page_size && (
              <div className="evo-pagination">
                <span>
                  Page {memory.page} of {Math.ceil(memory.total / memory.page_size)} ({memory.total.toLocaleString()} trades)
                </span>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button type="button" className="evo-btn" disabled={memPage <= 1} onClick={() => setMemPage((p) => p - 1)}>Prev</button>
                  <button
                    type="button"
                    className="evo-btn"
                    disabled={memPage * memory.page_size >= memory.total}
                    onClick={() => setMemPage((p) => p + 1)}
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Interactive k-NN Similar Historical Scenarios Drawer */}
          {(similarLoading || similarDrawer) && (
            <div className="evo-panel" style={{ borderColor: 'rgba(56, 189, 248, 0.45)' }}>
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <Search size={14} style={{ color: '#38bdf8' }} />
                  Pattern Memory — Similar Historical Scenarios (24-D Cosine k-NN)
                </h3>
                <button type="button" className="evo-btn" onClick={() => setSimilarDrawer(null)}>Close</button>
              </div>
              {similarLoading ? (
                <div style={{ fontSize: 12, color: 'var(--evo-muted)' }}>Computing 24-D cosine similarity across domain memory…</div>
              ) : similarDrawer ? (
                <>
                  <div className="evo-chip-wrap" style={{ marginBottom: 10 }}>
                    <span className="evo-badge evo-badge-sky">
                      Anchor: {similarDrawer.symbol} ({similarDrawer.entry_date}) · {similarDrawer.outcome_label} ({fmtSigned(similarDrawer.net_return_pct, 2, '%')})
                    </span>
                    <span className="evo-badge evo-badge-amber">
                      Raw n = {similarDrawer.pattern_memory.similar_count} · Episodes = {similarDrawer.pattern_memory.independent_episodes ?? '—'} · N_eff = {fmtNum(similarDrawer.pattern_memory.effective_sample_size, 1)}
                    </span>
                    <span className="evo-badge">
                      Symbols: {similarDrawer.pattern_memory.unique_instruments ?? '—'} · Dates: {similarDrawer.pattern_memory.unique_dates ?? '—'}
                    </span>
                    <span className="evo-badge evo-badge-rose">
                      Loss: {fmtNum(similarDrawer.pattern_memory.loss_rate_pct, 1, '%')} · Block-Boot 95% CI: [{fmtNum(similarDrawer.pattern_memory.time_blocked_bootstrap_ci_pct?.[0], 1, '%')}–{fmtNum(similarDrawer.pattern_memory.time_blocked_bootstrap_ci_pct?.[1], 1, '%')}]
                    </span>
                    {similarDrawer.pattern_memory.is_vs_oos_breakdown && (
                      <span className="evo-badge evo-badge-violet">
                        IS: n={similarDrawer.pattern_memory.is_vs_oos_breakdown.is_n} ({fmtNum(similarDrawer.pattern_memory.is_vs_oos_breakdown.is_loss_rate_pct, 0, '%')}L) · OOS: n={similarDrawer.pattern_memory.is_vs_oos_breakdown.oos_n} ({fmtNum(similarDrawer.pattern_memory.is_vs_oos_breakdown.oos_loss_rate_pct, 0, '%')}L)
                      </span>
                    )}
                    <span className={similarDrawer.pattern_memory.sample_reliability === 'CLUSTER_ADEQUATE_EXPLORATORY' ? 'evo-badge evo-badge-emerald' : 'evo-badge evo-badge-amber'}>
                      {similarDrawer.pattern_memory.sample_reliability}
                    </span>
                  </div>
                  {similarDrawer.pattern_memory.reliability_note && (
                    <div style={{ fontSize: 11, color: 'var(--evo-muted)', marginBottom: 8 }}>
                      {similarDrawer.pattern_memory.reliability_note}
                    </div>
                  )}
                  <div className="evo-table-wrap">
                    <table className="evo-table">
                      <thead>
                        <tr>
                          <th>Symbol</th>
                          <th>Strategy</th>
                          <th>Entry Date</th>
                          <th>Similarity</th>
                          <th>Outcome</th>
                          <th>Net Ret %</th>
                          <th>Primary Cause</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(similarDrawer.pattern_memory.nearest_scenarios || []).slice(0, 12).map((nb) => (
                          <tr key={nb.memory_id}>
                            <td style={{ fontWeight: 600 }}>{nb.symbol}</td>
                            <td style={{ fontSize: 11 }}>{nb.strategy_key}</td>
                            <td className="evo-mono">{nb.entry_date}</td>
                            <td className="evo-mono">{(nb.similarity * 100).toFixed(1)}%</td>
                            <td><span className={nb.outcome_label === 'WIN' ? 'evo-badge evo-badge-emerald' : 'evo-badge evo-badge-rose'}>{nb.outcome_label}</span></td>
                            <td className={`evo-mono ${nb.net_return_pct >= 0 ? 'evo-pos' : 'evo-neg'}`}>{fmtSigned(nb.net_return_pct, 2, '%')}</td>
                            <td><span className="evo-badge">{nb.primary_cause || '—'}</span></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : null}
            </div>
          )}

          {/* Rejected Experiment Graveyard + Skipped Signals Diagnostics */}
          <div className="evo-grid-2">
            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <Skull size={14} style={{ color: '#fb7185' }} />
                  Permanent Rejected Experiment Graveyard ({memory.graveyard.length})
                </h3>
                <span className="evo-badge evo-badge-rose">Never Repeat Dead-Ends</span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {memory.graveyard.length === 0 ? (
                  <div style={{ fontSize: 12, color: 'var(--evo-muted)' }}>No graveyard records in this domain yet.</div>
                ) : (
                  memory.graveyard.map((g) => (
                    <div key={g.graveyard_id} className="evo-kpi-card">
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                        <strong style={{ fontSize: 12 }}>{g.strategy_key}</strong>
                        <span className="evo-badge evo-badge-rose">Blocked ×{g.times_blocked}</span>
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--evo-text)', marginTop: 4 }}>{g.summary}</div>
                      <div style={{ fontSize: 10.5, color: '#fda4af', marginTop: 4 }}>{g.failure_reasons.join(' · ')}</div>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <AlertTriangle size={14} style={{ color: '#fbbf24' }} />
                  Skipped Signal Diagnostics ({activeDomainCard?.skipped_signals.toLocaleString() ?? 0})
                </h3>
              </div>
              {memory.skip_reasons.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--evo-muted)' }}>No skipped-signal diagnostics recorded for this domain.</div>
              ) : (
                <div className="evo-table-wrap">
                  <table className="evo-table">
                    <thead>
                      <tr>
                        <th>Skip / Rejection Reason</th>
                        <th>Signals Skipped</th>
                      </tr>
                    </thead>
                    <tbody>
                      {memory.skip_reasons.map((sr) => (
                        <tr key={sr.skip_reason}>
                          <td>{sr.skip_reason}</td>
                          <td className="evo-mono evo-warn">{sr.count.toLocaleString()}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </>
      )}

      {/* ================================================================= */}
      {/* VIEW 5: LIVE SHADOW TRADING (PAPER-ONLY / READ-ONLY UPSTOX V3)    */}
      {/* ================================================================= */}
      {subTab === 'shadow' && shadow && (
        <>
          <div className="evo-grid-2">
            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <Radio size={14} style={{ color: '#34d399' }} />
                  Live Shadow Feed Sessions (Read-Only Upstox V3)
                </h3>
                <button
                  type="button"
                  className="evo-btn evo-btn-emerald"
                  disabled={actionBusy !== null}
                  onClick={handleShadowTick}
                >
                  <Clock size={12} />
                  <span>{actionBusy === 'shadow_tick' ? 'Updating MTM…' : 'Run Shadow MTM Tick'}</span>
                </button>
              </div>
              <div className="evo-table-wrap">
                <table className="evo-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Feed Mode</th>
                      <th>Status</th>
                      <th>Ticks</th>
                      <th>Opened / Closed</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shadow.sessions.length === 0 ? (
                      <tr><td colSpan={5} style={{ color: 'var(--evo-muted)' }}>No shadow sessions yet. Click "Run Shadow MTM Tick".</td></tr>
                    ) : (
                      shadow.sessions.map((ss) => (
                        <tr key={ss.session_id}>
                          <td className="evo-mono">{ss.session_date}</td>
                          <td>{ss.feed_mode}</td>
                          <td><span className={verdictBadgeClass(ss.status)}>{ss.status}</span></td>
                          <td className="evo-mono">{ss.ticks_received}</td>
                          <td className="evo-mono">{ss.positions_opened} / {ss.positions_closed}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="evo-panel">
              <div className="evo-panel-header">
                <h3 className="evo-panel-title">
                  <ShieldCheck size={14} style={{ color: '#38bdf8' }} />
                  Log Paper-Only Shadow Signal ({activeDomainCard?.short_label})
                </h3>
                <span className="evo-badge evo-badge-emerald">0 Live Orders</span>
              </div>
              <form onSubmit={handleLogShadowSignal} className="evo-form-grid">
                <div className="evo-field">
                  <label>Symbol</label>
                  <input className="evo-input" value={shSymbol} onChange={(e) => setShSymbol(e.target.value)} required />
                </div>
                <div className="evo-field">
                  <label>Instrument Key</label>
                  <input className="evo-input" value={shInstrumentKey} onChange={(e) => setShInstrumentKey(e.target.value)} required />
                </div>
                <div className="evo-field">
                  <label>Direction</label>
                  <select className="evo-select" value={shDirection} onChange={(e) => setShDirection(e.target.value)}>
                    <option value="LONG">LONG</option>
                    <option value="SHORT">SHORT</option>
                  </select>
                </div>
                <div className="evo-field">
                  <label>Signal Price (₹)</label>
                  <input className="evo-input" type="number" step="0.05" value={shPrice} onChange={(e) => setShPrice(e.target.value)} required />
                </div>
                <div className="evo-field">
                  <label>Stop Loss (₹)</label>
                  <input className="evo-input" type="number" step="0.05" value={shStop} onChange={(e) => setShStop(e.target.value)} />
                </div>
                <div className="evo-field">
                  <label>Target (₹)</label>
                  <input className="evo-input" type="number" step="0.05" value={shTarget} onChange={(e) => setShTarget(e.target.value)} />
                </div>
                <div className="evo-field">
                  <label>Paper Qty</label>
                  <input className="evo-input" type="number" step="1" value={shQty} onChange={(e) => setShQty(e.target.value)} />
                </div>
                <div className="evo-field" style={{ justifyContent: 'flex-end' }}>
                  <button type="submit" className="evo-btn evo-btn-primary" disabled={actionBusy !== null}>
                    <Play size={12} />
                    <span>{actionBusy === 'shadow_signal' ? 'Logging…' : 'Open Paper Shadow'}</span>
                  </button>
                </div>
              </form>
            </div>
          </div>

          <div className="evo-panel">
            <div className="evo-panel-header">
              <h3 className="evo-panel-title">Simulated Shadow Paper Positions ({shadow.positions.length})</h3>
            </div>
            <div className="evo-table-wrap">
              <table className="evo-table">
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Strategy</th>
                    <th>Dir / Status</th>
                    <th>Fill → LTP</th>
                    <th>Stop / Target</th>
                    <th>MFE / MAE %</th>
                    <th>Est. Costs</th>
                    <th>Net P&amp;L / Ret %</th>
                  </tr>
                </thead>
                <tbody>
                  {shadow.positions.length === 0 ? (
                    <tr><td colSpan={8} style={{ color: 'var(--evo-muted)' }}>No shadow paper positions logged for {domain} yet.</td></tr>
                  ) : (
                    shadow.positions.map((p) => (
                      <tr key={p.position_id}>
                        <td style={{ fontWeight: 700 }}>{p.symbol}</td>
                        <td style={{ fontSize: 11 }}>{p.strategy_key}</td>
                        <td>
                          <span className={verdictBadgeClass(p.status)}>{p.direction} · {p.status}</span>
                        </td>
                        <td className="evo-mono">₹{p.simulated_fill_price.toFixed(2)} → {p.latest_ltp != null ? `₹${p.latest_ltp.toFixed(2)}` : '—'}</td>
                        <td className="evo-mono">{p.stop_loss ?? '—'} / {p.target_price ?? '—'}</td>
                        <td className="evo-mono">
                          <span className="evo-pos">{fmtSigned(p.mfe_pct, 2, '%')}</span> / <span className="evo-neg">{fmtSigned(p.mae_pct, 2, '%')}</span>
                        </td>
                        <td className="evo-mono">{fmtInr(-(p.estimated_charges_inr + p.estimated_slippage_inr))}</td>
                        <td className={`evo-mono ${p.net_return_pct >= 0 ? 'evo-pos' : 'evo-neg'}`}>
                          {fmtInr(p.unrealized_or_net_pnl_inr)} ({fmtSigned(p.net_return_pct, 2, '%')})
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {/* ================================================================= */}
      {/* VIEW 6: CHAMPION-CHALLENGER LINEAGE                               */}
      {/* ================================================================= */}
      {subTab === 'lineage' && lineage && (
        <div className="evo-panel">
          <div className="evo-panel-header">
            <h3 className="evo-panel-title">
              <GitBranch size={14} style={{ color: '#c084fc' }} />
              Champion–Challenger Strategy Version Lineage ({activeDomainCard?.short_label})
            </h3>
            <div className="evo-chip-wrap">
              <span className="evo-badge evo-badge-sky">Cumulative Trials: {lineage.total_trials_logged.toLocaleString()}</span>
              <span className="evo-badge evo-badge-emerald">Sealed Holdout Uses: {lineage.sealed_holdout_uses}</span>
            </div>
          </div>

          <div className="evo-table-wrap">
            <table className="evo-table">
              <thead>
                <tr>
                  <th>Version &amp; Strategy</th>
                  <th>Status</th>
                  <th>Rule Patch Diff</th>
                  <th>OOS Net Exp %</th>
                  <th>Cost×2 %</th>
                  <th>DSR / FDR q / PBO</th>
                  <th>Promotion / Rejection Audit</th>
                </tr>
              </thead>
              <tbody>
                {lineage.versions.map((v) => (
                  <tr key={v.version_id}>
                    <td>
                      <div style={{ fontWeight: 700 }}>
                        v{v.version_num} · {v.display_name}
                      </div>
                      <div style={{ fontSize: 10.5, color: 'var(--evo-subtle)' }}>{v.strategy_key}</div>
                    </td>
                    <td>
                      <span className={verdictBadgeClass(v.is_active_champion ? 'ACTIVE_CHAMPION' : v.status)}>
                        {v.is_active_champion ? 'ACTIVE CHAMPION' : v.status}
                      </span>
                    </td>
                    <td>
                      <div className="evo-mono" style={{ fontSize: 10.5, maxWidth: 260, whiteSpace: 'pre-wrap' }}>
                        {Object.keys(v.rule_patch || {}).length > 0 ? JSON.stringify(v.rule_patch) : 'Baseline v1'}
                      </div>
                    </td>
                    <td className={`evo-mono ${(v.latest_eval?.net_expectancy_pct ?? 0) > 0 ? 'evo-pos' : (v.latest_eval?.net_expectancy_pct ?? 0) < 0 ? 'evo-neg' : ''}`}>
                      {fmtSigned(v.latest_eval?.net_expectancy_pct, 3, '%')}
                    </td>
                    <td className={`evo-mono ${(v.latest_eval?.cost_2x_expectancy_pct ?? 0) > 0 ? 'evo-pos' : (v.latest_eval?.cost_2x_expectancy_pct ?? 0) < 0 ? 'evo-neg' : ''}`}>
                      {fmtSigned(v.latest_eval?.cost_2x_expectancy_pct, 3, '%')}
                    </td>
                    <td className="evo-mono" style={{ fontSize: 10.5 }}>
                      {v.latest_eval
                        ? `${fmtNum(v.latest_eval.dsr_score, 2)} / ${fmtNum(v.latest_eval.bh_fdr_q, 3)} / ${fmtNum(v.latest_eval.pbo_score, 2)}`
                        : '—'}
                    </td>
                    <td style={{ fontSize: 11, maxWidth: 300 }}>
                      {v.latest_eval?.gate_failures?.length
                        ? <span className="evo-neg">{v.latest_eval.gate_failures.join('; ')}</span>
                        : (v.promotion_reason || 'Baseline / Pending OOS challenger')}
                    </td>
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
