import React, { useEffect, useState } from 'react';
import { Sparkles } from 'lucide-react';
import {
  getEvoBadgeSummary,
  type EvoDomainBadgeInfo,
  type EvoDomainId,
} from '../../lib/evolution-api';
import './strategy-evolution.css';

interface EvolutionDomainBadgeProps {
  domain: EvoDomainId;
  onOpen?: (domain: EvoDomainId) => void;
  compact?: boolean;
}

export const EvolutionDomainBadge: React.FC<EvolutionDomainBadgeProps> = ({
  domain,
  onOpen,
  compact = false,
}) => {
  const [info, setInfo] = useState<EvoDomainBadgeInfo | null>(null);

  useEffect(() => {
    let alive = true;
    getEvoBadgeSummary()
      .then((map) => {
        if (alive && map && map[domain]) {
          setInfo(map[domain]);
        }
      })
      .catch(() => {
        // Non-blocking badge: silently degrade if backend is busy
      });
    return () => {
      alive = false;
    };
  }, [domain]);

  const title = info
    ? `Open Strategy Evolution Lab (${info.short_label}) — ${info.total_trials.toLocaleString()} cumulative trials, ${info.memory_trades.toLocaleString()} trades in PIT memory, ${info.proposed_hypotheses} proposed hypotheses, ${info.graveyard_blocked} graveyard dead-ends blocked, sealed holdout uses: ${info.sealed_holdout_uses}`
    : `Open Strategy Evolution Lab (${domain})`;

  return (
    <button
      type="button"
      className="evo-domain-badge"
      onClick={() => onOpen?.(domain)}
      title={title}
    >
      <span className="evo-domain-badge-dot" aria-hidden="true" />
      <Sparkles size={11} aria-hidden="true" style={{ color: '#7dd3fc' }} />
      <span>{compact ? 'Evolution' : 'Evolution Lab'}</span>
      {info && (
        <>
          <span className="evo-domain-badge-meta">
            {info.total_trials.toLocaleString()}T · {info.memory_trades.toLocaleString()}M
          </span>
          {info.proposed_hypotheses > 0 && (
            <span className="evo-domain-badge-hyp">{info.proposed_hypotheses} hyp</span>
          )}
        </>
      )}
    </button>
  );
};
