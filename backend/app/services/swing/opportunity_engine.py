"""Authoritative Cash-Equity Opportunity Engine & 15-State Candidate Lifecycle Manager.

Manages the end-to-end opportunity state machine:
DISCOVERED -> QUALIFIED -> SETUP_FORMING -> ARMED -> TRIGGERED ->
TRADE_PROPOSED -> RISK_PENDING -> APPROVED -> ENTRY_PENDING ->
OPEN -> EXIT_PENDING -> CLOSED
Terminal/Alternate states: REJECTED, EXPIRED, INVALIDATED

Handles:
- Candidate persistence across scans
- Signal deduplication (prevents re-discovering the same candidate each run)
- Strategy conflict resolution (selects highest-conviction setup)
- Trade proposal creation with risk pre-validation
- Structured decision audit trail
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from app.services.swing.strategies import SwingSignal

logger = logging.getLogger("market_lab.swing.opportunity")


class OpportunityState(str, Enum):
    DISCOVERED = "DISCOVERED"
    QUALIFIED = "QUALIFIED"
    SETUP_FORMING = "SETUP_FORMING"
    ARMED = "ARMED"
    TRIGGERED = "TRIGGERED"
    TRADE_PROPOSED = "TRADE_PROPOSED"
    RISK_PENDING = "RISK_PENDING"
    APPROVED = "APPROVED"
    ENTRY_PENDING = "ENTRY_PENDING"
    OPEN = "OPEN"
    EXIT_PENDING = "EXIT_PENDING"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    INVALIDATED = "INVALIDATED"


@dataclass
class OpportunityRecord:
    opportunity_id: str
    symbol: str
    instrument_key: str
    company_name: str
    sector: str
    strategy_id: str
    setup_name: str
    state: OpportunityState
    quality_score: float
    entry_price: float
    stop_loss: float
    target_price: float
    planned_rr: float
    discovered_date: str
    last_updated: int = field(default_factory=lambda: int(time.time()))
    rejection_code: str | None = None
    rejection_reason: str | None = None
    notes: str = ""
    evidence_ids: list[str] = field(default_factory=list)

    def transition_to(self, new_state: OpportunityState, reason: str = "") -> None:
        self.state = new_state
        self.last_updated = int(time.time())
        if reason:
            self.notes = f"{self.notes} | {new_state.value}: {reason}".strip(" |")

    def to_dict(self) -> dict[str, Any]:
        return {
            "opportunity_id": self.opportunity_id,
            "symbol": self.symbol,
            "instrument_key": self.instrument_key,
            "company_name": self.company_name,
            "sector": self.sector,
            "strategy_id": self.strategy_id,
            "setup_name": self.setup_name,
            "state": self.state.value,
            "quality_score": round(self.quality_score, 1),
            "entry_price": round(self.entry_price, 2),
            "stop_loss": round(self.stop_loss, 2),
            "target_price": round(self.target_price, 2),
            "planned_rr": round(self.planned_rr, 2),
            "discovered_date": self.discovered_date,
            "last_updated": self.last_updated,
            "rejection_code": self.rejection_code,
            "rejection_reason": self.rejection_reason,
            "notes": self.notes,
        }


class OpportunityEngine:
    """Manages active swing candidates, deduplication, conflict resolution, and trade proposals."""

    def __init__(self):
        self._opportunities: dict[str, OpportunityRecord] = {}  # opportunity_id -> record
        self._by_symbol: dict[str, str] = {}  # symbol -> active opportunity_id

    def ingest_signal(
        self,
        signal: SwingSignal,
        company_name: str,
        sector: str,
        auto_propose: bool = True,
    ) -> OpportunityRecord:
        """Process incoming signal, handling deduplication and conflict resolution."""
        sym = signal.symbol.upper().strip()

        # Deduplication check: if symbol already has active opportunity
        existing_id = self._by_symbol.get(sym)
        if existing_id and existing_id in self._opportunities:
            existing = self._opportunities[existing_id]
            # If in terminal state, allow new discovery
            if existing.state not in (OpportunityState.CLOSED, OpportunityState.REJECTED, OpportunityState.EXPIRED, OpportunityState.INVALIDATED):
                # Conflict resolution: update if new signal has higher score
                if signal.score > existing.quality_score:
                    existing.strategy_id = signal.strategy_id
                    existing.setup_name = signal.setup_name
                    existing.quality_score = signal.score
                    existing.entry_price = signal.entry_price
                    existing.stop_loss = signal.stop_loss
                    existing.target_price = signal.target_price
                    existing.planned_rr = signal.planned_rr
                    existing.last_updated = int(time.time())
                    existing.notes = f"Updated to higher conviction signal ({signal.strategy_id}, score {signal.score:.1f})"
                return existing

        # Create new opportunity
        opp_id = f"OPP_{sym}_{uuid.uuid4().hex[:8]}"
        initial_state = OpportunityState.TRADE_PROPOSED if auto_propose else OpportunityState.TRIGGERED
        rec = OpportunityRecord(
            opportunity_id=opp_id,
            symbol=sym,
            instrument_key=signal.instrument_key,
            company_name=company_name,
            sector=sector,
            strategy_id=signal.strategy_id,
            setup_name=signal.setup_name,
            state=initial_state,
            quality_score=signal.score,
            entry_price=signal.entry_price,
            stop_loss=signal.stop_loss,
            target_price=signal.target_price,
            planned_rr=signal.planned_rr,
            discovered_date=signal.signal_date,
            notes=f"Signal triggered on {signal.signal_date} from completed daily bar.",
        )
        self._opportunities[opp_id] = rec
        self._by_symbol[sym] = opp_id
        return rec

    def reject_opportunity(self, opportunity_id: str, code: str, reason: str) -> bool:
        rec = self._opportunities.get(opportunity_id)
        if not rec:
            return False
        rec.state = OpportunityState.REJECTED
        rec.rejection_code = code
        rec.rejection_reason = reason
        rec.last_updated = int(time.time())
        return True

    def list_opportunities(
        self,
        state_filter: OpportunityState | None = None,
        strategy_id: str | None = None,
        limit: int = 50,
    ) -> list[OpportunityRecord]:
        records = list(self._opportunities.values())
        if state_filter:
            records = [r for r in records if r.state == state_filter]
        if strategy_id:
            records = [r for r in records if r.strategy_id == strategy_id]
        records.sort(key=lambda r: r.quality_score, reverse=True)
        return records[:limit]

    def get_opportunity(self, opportunity_id: str) -> OpportunityRecord | None:
        return self._opportunities.get(opportunity_id)


_GLOBAL_OPP_ENGINE: OpportunityEngine | None = None


def get_opportunity_engine() -> OpportunityEngine:
    global _GLOBAL_OPP_ENGINE
    if _GLOBAL_OPP_ENGINE is None:
        _GLOBAL_OPP_ENGINE = OpportunityEngine()
    return _GLOBAL_OPP_ENGINE

