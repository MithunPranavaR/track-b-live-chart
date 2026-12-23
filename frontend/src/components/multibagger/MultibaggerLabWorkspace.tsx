import React, { useCallback, useEffect, useState } from 'react';
import {
  Award,
  BarChart3,
  Bot,
  Database,
  Dna,
  FileSearch,
  Filter,
  GitCompare,
  Layers,
  LayoutDashboard,
  RefreshCw,
  Sparkles,
  Trophy,
} from 'lucide-react';
import {
  clearMbApiCache,
  getMbAiWorkspace,
  getMbCommonDna,
  getMbDataIntegrity,
  getMbOverview,
  getMbScreeners,
  triggerMbRefresh,
  type MbAiWorkspaceResponse,
  type MbCommonDnaResponse,
  type MbDataIntegrityResponse,
  type MbOverviewResponse,
  type MbScreenersResponse,
} from '../../lib/multibagger-api';
import { MbHistoricalWinnersSection, MbOverviewSection } from './MbOverviewAndWinners';
import { MbCompanyDeepDiveSection, MbCompareWinnersSection } from './MbCompanyDeepDive';
import { MbArchetypeResearchSection, MbCommonDnaSection } from './MbCommonDnaAndArchetypes';
import { MbCurrentScreenerSection } from './MbCurrentScreener';
import { MbIndividualWinnerScreenersSection, MbModelValidationSection } from './MbIndividualScreenersAndModels';
import { MbAiWorkspaceSection, MbDataIntegritySection } from './MbAiWorkspaceAndIntegrity';

type MbSection =
  | 'overview'
  | 'winners'
  | 'deep_dive'
  | 'compare'
  | 'common_dna'
  | 'archetypes'
  | 'screener'
  | 'winner_screeners'
  | 'ai_workspace'
  | 'data_integrity'
  | 'model_validation';

const MB_TABS: Array<{ id: MbSection; label: string; icon: React.FC<{ size?: number }> }> = [
  { id: 'overview', label: '1. Overview', icon: LayoutDashboard },
  { id: 'winners', label: '2. Historical Winners', icon: Trophy },
  { id: 'deep_dive', label: '3. Company Deep Dive', icon: FileSearch },
  { id: 'compare', label: '4. Compare Winners', icon: GitCompare },
  { id: 'common_dna', label: '5. Common DNA', icon: Dna },
  { id: 'archetypes', label: '6. Archetypes', icon: Layers },
  { id: 'screener', label: '7. Current Screener', icon: Sparkles },
  { id: 'winner_screeners', label: '8. Winner Screeners', icon: Filter },
  { id: 'ai_workspace', label: '9. AI Workspace', icon: Bot },
  { id: 'data_integrity', label: '10. Data Integrity', icon: Database },
  { id: 'model_validation', label: '11. Model & Validation', icon: BarChart3 },
];

export const MultibaggerLabWorkspace: React.FC = () => {
  const [section, setSection] = useState<MbSection>('overview');
  const [selectedSymbol, setSelectedSymbol] = useState<string>('CGPOWER');
  const [compareSymbols, setCompareSymbols] = useState<string[]>(['CGPOWER', 'MAZDOCK', 'GVT&D', 'JSL']);
  const [winnerScreenerFilter, setWinnerScreenerFilter] = useState<string | undefined>(undefined);

  const [overview, setOverview] = useState<MbOverviewResponse | null>(null);
  const [commonDna, setCommonDna] = useState<MbCommonDnaResponse | null>(null);
  const [screeners, setScreeners] = useState<MbScreenersResponse | null>(null);
  const [aiWorkspace, setAiWorkspace] = useState<MbAiWorkspaceResponse | null>(null);
  const [dataIntegrity, setDataIntegrity] = useState<MbDataIntegrityResponse | null>(null);

  const [loading, setLoading] = useState<boolean>(false);
  const [refreshingMode, setRefreshingMode] = useState<string | null>(null);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadSectionData = useCallback(async (sec: MbSection, force = false) => {
    setError(null);
    setLoading(true);
    try {
      if (sec === 'overview' || !overview) {
        const ov = await getMbOverview(force);
        setOverview(ov);
      }
      if (sec === 'common_dna' || sec === 'archetypes') {
        const dna = await getMbCommonDna(force);
        setCommonDna(dna);
      } else if (sec === 'winner_screeners' || sec === 'model_validation') {
        const sc = await getMbScreeners(force);
        setScreeners(sc);
      } else if (sec === 'ai_workspace') {
        const ai = await getMbAiWorkspace(force);
        setAiWorkspace(ai);
      } else if (sec === 'data_integrity') {
        const di = await getMbDataIntegrity(force);
        setDataIntegrity(di);
      }
    } catch (e: any) {
      setError(e?.message || 'Failed to load Multibagger Lab data.');
    } finally {
      setLoading(false);
    }
  }, [overview]);

  useEffect(() => {
    loadSectionData(section, false);
  }, [section, loadSectionData]);

  const handleOpenCompany = (sym: string) => {
    setSelectedSymbol(sym.trim().toUpperCase());
    setSection('deep_dive');
  };

  const handleAddToCompare = (sym: string) => {
    const clean = sym.trim().toUpperCase();
    setCompareSymbols((prev) => (prev.includes(clean) || prev.length >= 6 ? prev : [...prev, clean]));
    setStatusBanner(`Added ${clean} to Compare Winners.`);
  };

  const handleFilterCandidatesByWinner = (sym: string) => {
    setWinnerScreenerFilter(sym.trim().toUpperCase());
    setSection('screener');
  };

  const handleTriggerRefresh = async (mode: 'DAILY' | 'QUARTERLY' | 'EVENT_DRIVEN') => {
    setRefreshingMode(mode);
    setError(null);
    setStatusBanner(null);
    try {
      const res = await triggerMbRefresh(mode);
      setStatusBanner(`${mode} refresh completed (run_id=${res.run_id || 'ok'}).`);
      clearMbApiCache();
      await loadSectionData(section, true);
    } catch (e: any) {
      setError(e?.message || `${mode} refresh failed.`);
    } finally {
      setRefreshingMode(null);
    }
  };

  return (
    <div className="space-y-3.5">
      {/* Top-Level Module Header */}
      <div className="nse-panel p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Award size={16} className="text-amber-400" />
            <h2 className="text-sm font-bold text-white tracking-tight">
              Multibagger Lab — NSE 5-Year Wealth Creation Research &amp; Discovery Engine
            </h2>
            <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30">
              {overview?.profile_code || 'NSE_MULTIBAGGER_5Y_RESEARCH'}
            </span>
            <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
              ISOLATED MODULE · ZERO LIVE ORDERS
            </span>
          </div>
          <p className="text-[11px] text-slate-400 mt-0.5">
            Dedicated 5-year wealth-creation research lab (`mb_*` schema, `/api/multibagger/*`). Completely isolated from 1–5D NSE Swing Engine.
            {overview?.last_updated_utc && (
              <span className="ml-2 font-mono text-slate-500">
                As of {overview.as_of_date} · Updated {new Date(overview.last_updated_utc).toLocaleString('en-IN')}
              </span>
            )}
          </p>
        </div>

        <button
          type="button"
          onClick={() => { clearMbApiCache(); loadSectionData(section, true); }}
          className="px-2.5 py-1.5 rounded text-xs bg-[#070b12] border border-slate-700 text-slate-200 hover:border-sky-500/50 hover:text-sky-300 flex items-center gap-1.5"
        >
          <RefreshCw size={12} className={loading ? 'animate-spin' : ''} /> Reload Section
        </button>
      </div>

      {/* 11-Section Navigation Bar */}
      <div className="nse-panel p-2 flex flex-wrap items-center gap-1.5">
        {MB_TABS.map((t) => {
          const Icon = t.icon;
          const active = section === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setSection(t.id)}
              className={`px-2.5 py-1.5 rounded text-[11px] font-medium border transition-colors flex items-center gap-1.5 ${
                active
                  ? 'bg-sky-500/20 text-sky-300 border-sky-500/50 shadow-sm'
                  : 'bg-[#070b12] text-slate-400 border-slate-800/80 hover:text-slate-200 hover:border-slate-700'
              }`}
            >
              <Icon size={12} />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {statusBanner && (
        <div className="px-3 py-2 rounded text-xs bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 flex items-center justify-between">
          <span>{statusBanner}</span>
          <button type="button" onClick={() => setStatusBanner(null)} className="text-[10px] underline">Dismiss</button>
        </div>
      )}

      {error && (
        <div className="px-3 py-2 rounded text-xs bg-rose-500/10 border border-rose-500/30 text-rose-300">
          {error}
        </div>
      )}

      {/* Active Section Content */}
      {section === 'overview' && (
        <MbOverviewSection
          overview={overview}
          refreshingMode={refreshingMode}
          onTriggerRefresh={handleTriggerRefresh}
          onOpenCompany={handleOpenCompany}
          onJumpTab={(t) => setSection(t as MbSection)}
        />
      )}

      {section === 'winners' && (
        <MbHistoricalWinnersSection
          onOpenCompany={handleOpenCompany}
          onAddToCompare={handleAddToCompare}
        />
      )}

      {section === 'deep_dive' && (
        <MbCompanyDeepDiveSection
          symbol={selectedSymbol}
          onChangeSymbol={setSelectedSymbol}
          onAddToCompare={handleAddToCompare}
        />
      )}

      {section === 'compare' && (
        <MbCompareWinnersSection
          symbols={compareSymbols}
          onSetSymbols={setCompareSymbols}
          onOpenCompany={handleOpenCompany}
        />
      )}

      {section === 'common_dna' && (
        <MbCommonDnaSection dna={commonDna} onOpenCompany={handleOpenCompany} />
      )}

      {section === 'archetypes' && (
        <MbArchetypeResearchSection dna={commonDna} onOpenCompany={handleOpenCompany} />
      )}

      {section === 'screener' && (
        <MbCurrentScreenerSection
          initialWinnerFilter={winnerScreenerFilter}
          onOpenCompany={handleOpenCompany}
        />
      )}

      {section === 'winner_screeners' && (
        <MbIndividualWinnerScreenersSection
          screeners={screeners}
          onOpenCompany={handleOpenCompany}
          onFilterCandidatesByWinner={handleFilterCandidatesByWinner}
        />
      )}

      {section === 'ai_workspace' && (
        <MbAiWorkspaceSection ai={aiWorkspace} onOpenCompany={handleOpenCompany} />
      )}

      {section === 'data_integrity' && (
        <MbDataIntegritySection integrity={dataIntegrity} />
      )}

      {section === 'model_validation' && (
        <MbModelValidationSection screeners={screeners} />
      )}
    </div>
  );
};
