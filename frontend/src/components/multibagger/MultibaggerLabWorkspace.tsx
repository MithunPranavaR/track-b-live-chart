import React, { useCallback, useEffect, useState } from 'react';
import {
  Award,
  BarChart3,
  Bot,
  CalendarClock,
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
  getMbProspectiveTracking,
  getMbScreeners,
  getMbV2ResearchLab,
  getMbV2Shortlist,
  triggerMbRefresh,
  type MbAiWorkspaceResponse,
  type MbCommonDnaResponse,
  type MbDataIntegrityResponse,
  type MbOverviewResponse,
  type MbProspectiveTrackingResponse,
  type MbScreenersResponse,
  type MbV2ResearchLabResponse,
  type MbV2ShortlistResponse,
} from '../../lib/multibagger-api';
import { MbHistoricalWinnersSection, MbOverviewSection } from './MbOverviewAndWinners';
import { MbCompanyDeepDiveSection, MbCompareWinnersSection } from './MbCompanyDeepDive';
import { MbArchetypeResearchSection, MbCommonDnaSection } from './MbCommonDnaAndArchetypes';
import { MbCurrentScreenerSection } from './MbCurrentScreener';
import { MbIndividualWinnerScreenersSection, MbModelValidationSection } from './MbIndividualScreenersAndModels';
import { MbAiWorkspaceSection, MbDataIntegritySection } from './MbAiWorkspaceAndIntegrity';
import { MbProspectiveTrackingSection } from './MbProspectiveTracking';
import { MbV2ShortlistSection } from './MbV2Shortlist';
import { MbV2ResearchLabSection } from './MbV2ResearchLab';
import { EvolutionDomainBadge } from '../evolution/EvolutionDomainBadge';
import type { EvoDomainId } from '../../lib/evolution-api';
import './multibagger.css';

type MbSection =
  | 'shortlist_v2'
  | 'v2_research'
  | 'overview'
  | 'winners'
  | 'deep_dive'
  | 'compare'
  | 'common_dna'
  | 'archetypes'
  | 'screener'
  | 'winner_screeners'
  | 'prospective'
  | 'ai_workspace'
  | 'data_integrity'
  | 'model_validation';

const MB_TABS: Array<{ id: MbSection; label: string; icon: React.FC<{ size?: number }> }> = [
  { id: 'shortlist_v2', label: 'V2 Shortlist', icon: Sparkles },
  { id: 'v2_research', label: 'V2 Walk-Forward', icon: BarChart3 },
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'winners', label: 'Historical Winners', icon: Trophy },
  { id: 'deep_dive', label: 'Company Deep Dive', icon: FileSearch },
  { id: 'compare', label: 'Compare', icon: GitCompare },
  { id: 'common_dna', label: 'Common DNA', icon: Dna },
  { id: 'archetypes', label: 'Archetypes', icon: Layers },
  { id: 'screener', label: 'Current Screener', icon: Filter },
  { id: 'winner_screeners', label: 'Winner Screeners', icon: Award },
  { id: 'prospective', label: 'Prospective Tracking', icon: CalendarClock },
  { id: 'ai_workspace', label: 'AI Workspace', icon: Bot },
  { id: 'data_integrity', label: 'Data Integrity', icon: Database },
  { id: 'model_validation', label: 'Model & Validation', icon: BarChart3 },
];

export const MultibaggerLabWorkspace: React.FC<{ onOpenEvolution?: (domain: EvoDomainId) => void }> = ({ onOpenEvolution }) => {
  const [section, setSection] = useState<MbSection>('shortlist_v2');
  const [selectedSymbol, setSelectedSymbol] = useState<string>('CGPOWER');
  const [compareSymbols, setCompareSymbols] = useState<string[]>(['CGPOWER', 'MAZDOCK', 'GVT&D', 'JSL']);
  const [winnerScreenerFilter, setWinnerScreenerFilter] = useState<string | undefined>(undefined);

  const [overview, setOverview] = useState<MbOverviewResponse | null>(null);
  const [commonDna, setCommonDna] = useState<MbCommonDnaResponse | null>(null);
  const [screeners, setScreeners] = useState<MbScreenersResponse | null>(null);
  const [aiWorkspace, setAiWorkspace] = useState<MbAiWorkspaceResponse | null>(null);
  const [dataIntegrity, setDataIntegrity] = useState<MbDataIntegrityResponse | null>(null);
  const [prospective, setProspective] = useState<MbProspectiveTrackingResponse | null>(null);
  const [v2Shortlist, setV2Shortlist] = useState<MbV2ShortlistResponse | null>(null);
  const [v2Research, setV2Research] = useState<MbV2ResearchLabResponse | null>(null);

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
      } else if (sec === 'prospective') {
        const pr = await getMbProspectiveTracking(50, force);
        setProspective(pr);
      } else if (sec === 'shortlist_v2') {
        const sl = await getMbV2Shortlist(force);
        setV2Shortlist(sl);
      } else if (sec === 'v2_research') {
        const vr = await getMbV2ResearchLab(force);
        setV2Research(vr);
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
      setStatusBanner(`${mode} refresh completed (run ${(res.run_id || '').slice(0, 8) || 'ok'}).`);
      clearMbApiCache();
      await loadSectionData(section, true);
    } catch (e: any) {
      setError(e?.message || `${mode} refresh failed.`);
    } finally {
      setRefreshingMode(null);
    }
  };

  return (
    <div className="mb-root">
      {/* Unified Institutional Header + Sleek 11-Section Sub-Navigation */}
      <div className="mb-shell-header">
        <div className="mb-shell-top">
          <div style={{ display: 'flex', alignItems: 'center', gap: 11 }}>
            <div className="mb-title-icon">
              <Award size={15} />
            </div>
            <div>
              <div className="mb-title-row">
                <h2 className="mb-title">Multibagger Lab</h2>
                <span className="mb-badge mb-badge-amber">5Y WEALTH RESEARCH</span>
                <span className="mb-badge mb-badge-emerald">ISOLATED · ZERO LIVE ORDERS</span>
                {overview?.as_of_date && (
                  <span className="mb-badge">As of {overview.as_of_date}</span>
                )}
              </div>
              <div className="mb-subtitle">
                Exact whole-share ₹1,00,000 5-year NSE discovery, PIT XBRL forensics, Common DNA &amp; current candidate screening.
              </div>
            </div>
          </div>

          <div className="mb-action-group">
            <EvolutionDomainBadge domain="MULTIBAGGER" onOpen={onOpenEvolution} compact />
            {(['DAILY', 'QUARTERLY', 'EVENT_DRIVEN'] as const).map((m) => (
              <button
                key={m}
                type="button"
                disabled={refreshingMode !== null}
                onClick={() => handleTriggerRefresh(m)}
                className="mb-btn"
                title={`Run dependency-aware ${m} refresh (append-only, never retrains frozen historical models)`}
              >
                <RefreshCw size={11} className={refreshingMode === m ? 'animate-spin' : ''} />
                <span>{m === 'EVENT_DRIVEN' ? 'Event' : `${m[0]}${m.slice(1).toLowerCase()}`}</span>
              </button>
            ))}
            <button
              type="button"
              onClick={() => { clearMbApiCache(); loadSectionData(section, true); }}
              className="mb-btn mb-btn-primary"
            >
              <RefreshCw size={11} className={loading ? 'animate-spin' : ''} />
              <span>Reload</span>
            </button>
          </div>
        </div>

        <nav className="mb-subnav" role="tablist" aria-label="Multibagger Lab Sections">
          {MB_TABS.map((t) => {
            const Icon = t.icon;
            const active = section === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSection(t.id)}
                className={`mb-subtab ${active ? 'is-active' : ''}`}
              >
                <Icon size={12} />
                <span>{t.label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      {statusBanner && (
        <div className="mb-notice mb-notice-ok">
          <span>{statusBanner}</span>
          <button type="button" onClick={() => setStatusBanner(null)} className="mb-btn mb-btn-xs">
            Dismiss
          </button>
        </div>
      )}

      {error && (
        <div className="mb-notice mb-notice-err">
          <span>{error}</span>
        </div>
      )}

      {/* Active Section */}
      {section === 'shortlist_v2' && (
        <MbV2ShortlistSection
          data={v2Shortlist}
          onReload={() => loadSectionData('shortlist_v2', true)}
          onOpenCompany={handleOpenCompany}
        />
      )}

      {section === 'v2_research' && (
        <MbV2ResearchLabSection lab={v2Research} />
      )}

      {section === 'overview' && (
        <MbOverviewSection
          overview={overview}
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

      {section === 'prospective' && (
        <MbProspectiveTrackingSection
          prospective={prospective}
          onReload={() => loadSectionData('prospective', true)}
          onOpenCompany={handleOpenCompany}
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
