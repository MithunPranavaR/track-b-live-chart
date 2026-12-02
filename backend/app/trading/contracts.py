"""Phase 5 Canonical State Machines, Valid Transition Maps & Reason-Code Catalogue (Sections 1.2, 2.4, 15.3, 18)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class InvalidStateTransitionError(ValueError):
    """Raised whenever code attempts an illegal Phase 5 Plan or Paper-Position transition."""


# =============================================================================
# 1. Plan Lifecycle (21 States — Strictly Separate from Paper-Position States!)
# =============================================================================


class PlanStatus(str, Enum):
    INELIGIBLE_UPSTREAM = "INELIGIBLE_UPSTREAM"
    REJECTED_UPSTREAM = "REJECTED_UPSTREAM"
    BLOCKED_UPSTREAM = "BLOCKED_UPSTREAM"
    PROVISIONAL_PENDING_RESEARCH = "PROVISIONAL_PENDING_RESEARCH"
    PLAN_CREATED = "PLAN_CREATED"
    WAITING_FOR_SESSION = "WAITING_FOR_SESSION"
    PREOPEN_REVALIDATION = "PREOPEN_REVALIDATION"
    WAITING_FOR_OPENING_RANGE = "WAITING_FOR_OPENING_RANGE"
    WAITING_FOR_TRIGGER = "WAITING_FOR_TRIGGER"
    TRIGGER_CONFIRMED = "TRIGGER_CONFIRMED"
    ENTRY_SIMULATED = "ENTRY_SIMULATED"
    EXPIRED_NO_TRIGGER = "EXPIRED_NO_TRIGGER"
    CANCELLED_UPSTREAM_CHANGE = "CANCELLED_UPSTREAM_CHANGE"
    CANCELLED_MARKET_RISK_OFF = "CANCELLED_MARKET_RISK_OFF"
    CANCELLED_EVENT_OR_RESTRICTION = "CANCELLED_EVENT_OR_RESTRICTION"
    CANCELLED_FAILED_BREAKOUT = "CANCELLED_FAILED_BREAKOUT"
    SKIP_NO_CHASE = "SKIP_NO_CHASE"
    NO_TRADE_STOP_DISTANCE = "NO_TRADE_STOP_DISTANCE"
    NO_TRADE_REWARD_RISK = "NO_TRADE_REWARD_RISK"
    NO_TRADE_PORTFOLIO_LIMIT = "NO_TRADE_PORTFOLIO_LIMIT"
    NO_TRADE_DATA = "NO_TRADE_DATA"
    NO_TRADE_LIQUIDITY = "NO_TRADE_LIQUIDITY"
    NO_TRADE_PRICE_BAND = "NO_TRADE_PRICE_BAND"
    NO_TRADE_MANUAL_PAUSE = "NO_TRADE_MANUAL_PAUSE"


TERMINAL_PLAN_STATUSES: frozenset[str] = frozenset({
    PlanStatus.INELIGIBLE_UPSTREAM.value,
    PlanStatus.REJECTED_UPSTREAM.value,
    PlanStatus.BLOCKED_UPSTREAM.value,
    PlanStatus.PROVISIONAL_PENDING_RESEARCH.value,
    PlanStatus.ENTRY_SIMULATED.value,
    PlanStatus.EXPIRED_NO_TRIGGER.value,
    PlanStatus.CANCELLED_UPSTREAM_CHANGE.value,
    PlanStatus.CANCELLED_MARKET_RISK_OFF.value,
    PlanStatus.CANCELLED_EVENT_OR_RESTRICTION.value,
    PlanStatus.CANCELLED_FAILED_BREAKOUT.value,
    PlanStatus.SKIP_NO_CHASE.value,
    PlanStatus.NO_TRADE_STOP_DISTANCE.value,
    PlanStatus.NO_TRADE_REWARD_RISK.value,
    PlanStatus.NO_TRADE_PORTFOLIO_LIMIT.value,
    PlanStatus.NO_TRADE_DATA.value,
    PlanStatus.NO_TRADE_LIQUIDITY.value,
    PlanStatus.NO_TRADE_PRICE_BAND.value,
    PlanStatus.NO_TRADE_MANUAL_PAUSE.value,
})

_NON_ENTRY_CANCEL_SET: frozenset[str] = frozenset({
    PlanStatus.EXPIRED_NO_TRIGGER.value,
    PlanStatus.CANCELLED_UPSTREAM_CHANGE.value,
    PlanStatus.CANCELLED_MARKET_RISK_OFF.value,
    PlanStatus.CANCELLED_EVENT_OR_RESTRICTION.value,
    PlanStatus.CANCELLED_FAILED_BREAKOUT.value,
    PlanStatus.SKIP_NO_CHASE.value,
    PlanStatus.NO_TRADE_STOP_DISTANCE.value,
    PlanStatus.NO_TRADE_REWARD_RISK.value,
    PlanStatus.NO_TRADE_PORTFOLIO_LIMIT.value,
    PlanStatus.NO_TRADE_DATA.value,
    PlanStatus.NO_TRADE_LIQUIDITY.value,
    PlanStatus.NO_TRADE_PRICE_BAND.value,
    PlanStatus.NO_TRADE_MANUAL_PAUSE.value,
})

VALID_PLAN_TRANSITIONS: dict[str, frozenset[str]] = {
    PlanStatus.PLAN_CREATED.value: frozenset({PlanStatus.WAITING_FOR_SESSION.value, PlanStatus.PREOPEN_REVALIDATION.value}) | _NON_ENTRY_CANCEL_SET,
    PlanStatus.WAITING_FOR_SESSION.value: frozenset({PlanStatus.PREOPEN_REVALIDATION.value, PlanStatus.WAITING_FOR_OPENING_RANGE.value}) | _NON_ENTRY_CANCEL_SET,
    PlanStatus.PREOPEN_REVALIDATION.value: frozenset({PlanStatus.WAITING_FOR_OPENING_RANGE.value}) | _NON_ENTRY_CANCEL_SET,
    PlanStatus.WAITING_FOR_OPENING_RANGE.value: frozenset({PlanStatus.WAITING_FOR_TRIGGER.value}) | _NON_ENTRY_CANCEL_SET,
    PlanStatus.WAITING_FOR_TRIGGER.value: frozenset({PlanStatus.TRIGGER_CONFIRMED.value}) | _NON_ENTRY_CANCEL_SET,
    PlanStatus.TRIGGER_CONFIRMED.value: frozenset({PlanStatus.ENTRY_SIMULATED.value}) | _NON_ENTRY_CANCEL_SET,
    # All terminal states have ZERO outgoing transitions (e.g., EXPIRED_NO_TRIGGER -> ENTRY_SIMULATED is IMPOSSIBLE!)
    **{st: frozenset() for st in TERMINAL_PLAN_STATUSES},
}


# =============================================================================
# 2. Paper-Position Lifecycle (11 States)
# =============================================================================


class PaperPositionStatus(str, Enum):
    OPEN = "OPEN"
    PARTIALLY_EXITED = "PARTIALLY_EXITED"
    CLOSED_STOP_LOSS = "CLOSED_STOP_LOSS"
    CLOSED_TARGET_1 = "CLOSED_TARGET_1"
    CLOSED_TARGET_2 = "CLOSED_TARGET_2"
    CLOSED_FAILED_BREAKOUT = "CLOSED_FAILED_BREAKOUT"
    CLOSED_MARKET_RISK_OFF = "CLOSED_MARKET_RISK_OFF"
    CLOSED_EVENT_RISK = "CLOSED_EVENT_RISK"
    CLOSED_TIME_EXIT = "CLOSED_TIME_EXIT"
    CLOSED_MANUAL_PAPER_ACTION = "CLOSED_MANUAL_PAPER_ACTION"
    CLOSED_DATA_INTEGRITY = "CLOSED_DATA_INTEGRITY"


OPEN_POSITION_STATUSES: frozenset[str] = frozenset({
    PaperPositionStatus.OPEN.value,
    PaperPositionStatus.PARTIALLY_EXITED.value,
})

CLOSED_POSITION_STATUSES: frozenset[str] = frozenset({
    PaperPositionStatus.CLOSED_STOP_LOSS.value,
    PaperPositionStatus.CLOSED_TARGET_1.value,
    PaperPositionStatus.CLOSED_TARGET_2.value,
    PaperPositionStatus.CLOSED_FAILED_BREAKOUT.value,
    PaperPositionStatus.CLOSED_MARKET_RISK_OFF.value,
    PaperPositionStatus.CLOSED_EVENT_RISK.value,
    PaperPositionStatus.CLOSED_TIME_EXIT.value,
    PaperPositionStatus.CLOSED_MANUAL_PAPER_ACTION.value,
    PaperPositionStatus.CLOSED_DATA_INTEGRITY.value,
})

VALID_POSITION_TRANSITIONS: dict[str, frozenset[str]] = {
    PaperPositionStatus.OPEN.value: frozenset({PaperPositionStatus.PARTIALLY_EXITED.value}) | CLOSED_POSITION_STATUSES,
    PaperPositionStatus.PARTIALLY_EXITED.value: CLOSED_POSITION_STATUSES,
    **{st: frozenset() for st in CLOSED_POSITION_STATUSES},
}


def validate_plan_transition(prior_state: str, new_state: str) -> None:
    allowed = VALID_PLAN_TRANSITIONS.get(prior_state, frozenset())
    if new_state not in allowed:
        raise InvalidStateTransitionError(
            f"Illegal Phase 5 Plan state transition: {prior_state} -> {new_state}."
        )


def validate_position_transition(prior_state: str, new_state: str) -> None:
    allowed = VALID_POSITION_TRANSITIONS.get(prior_state, frozenset())
    if new_state not in allowed:
        raise InvalidStateTransitionError(
            f"Illegal Phase 5 Paper-Position state transition: {prior_state} -> {new_state}."
        )


# =============================================================================
# 3. Global Pause & Kill-Switch Modes (Section 15.3)
# =============================================================================


class MonitorMode(str, Enum):
    RUNNING = "RUNNING"
    PAUSE_NEW_ENTRIES = "PAUSE_NEW_ENTRIES"
    PAUSE_ALL_SIMULATION = "PAUSE_ALL_SIMULATION"
    DATA_DEGRADED = "DATA_DEGRADED"
    RESUME_PENDING = "RESUME_PENDING"


class ActorType(str, Enum):
    SYSTEM = "SYSTEM"
    USER_PAPER_CONTROL = "USER_PAPER_CONTROL"
    REPLAY_ENGINE = "REPLAY_ENGINE"


class FillMethod(str, Enum):
    POST_TRIGGER_TRADE_OR_TICK = "POST_TRIGGER_TRADE_OR_TICK"
    POST_TRIGGER_1M_BAR = "POST_TRIGGER_1M_BAR"
    NEXT_15M_OPEN_APPROX = "NEXT_15M_OPEN_APPROX"


# =============================================================================
# 4. Canonical Section 18 Reason-Code Catalogue & Section 2.4 Severity Hierarchy
# =============================================================================

NO_TRADE_SEVERITY_RANK: dict[str, int] = {
    # 1. Upstream / event
    "UPSTREAM_NOT_TRADE_CANDIDATE": 10,
    "PHASE3_SCORE_INCOMPLETE": 11,
    "PHASE4_NOT_CLEARED": 12,
    "UNRESOLVED_CRITICAL_EVENT": 13,
    "UPSTREAM_SNAPSHOT_STALE": 14,
    "BREAKOUT_NOT_CONFIRMED_DAILY": 15,
    # 2. Market risk-off
    "MARKET_RISK_OFF": 20,
    # 3. Security restriction / price band
    "SECURITY_RESTRICTED": 30,
    "NO_TRADE_PRICE_BAND": 31,
    "MANUAL_ENTRY_PAUSE": 32,
    # 4. Data / clock / session
    "DATA_STALE": 40,
    "DATA_INCOMPLETE": 41,
    "INTRADAY_FEED_UNAVAILABLE": 42,
    "OPENING_RANGE_INCOMPLETE": 43,
    "VWAP_UNKNOWN": 44,
    "STOD_RVOL_UNKNOWN": 45,
    "INSUFFICIENT_STOD_HISTORY": 46,
    "BAR_SEQUENCE_INVALID": 47,
    "TICK_SIZE_UNKNOWN": 48,
    "SESSION_CLOSED_OR_SPECIAL_SESSION_UNSUPPORTED": 49,
    # 5. Failed breakout
    "FAILED_BREAKOUT": 50,
    # 6. No-chase
    "GAP_ABOVE_MAX": 60,
    "ENTRY_TOO_FAR_ABOVE_BREAKOUT": 61,
    "SKIP_NO_CHASE": 62,
    "ESTIMATED_SLIPPAGE_EXCEEDS_LIMIT": 63,
    # 7. Trigger / VWAP / RVOL
    "TRIGGER_BAR_NOT_CLOSED": 70,
    "ORH_NOT_BROKEN": 71,
    "BREAKOUT_LEVEL_NOT_BROKEN": 72,
    "VWAP_CONFIRMATION_FAILED": 73,
    "STOD_RVOL_BELOW_THRESHOLD": 74,
    "PAPER_FILL_NOT_EXECUTABLE": 75,
    # 8. Stop / reward-risk
    "NO_TRADE_STOP_INVALID": 80,
    "NO_TRADE_STOP_DISTANCE": 81,
    "NO_TRADE_REWARD_RISK": 82,
    "INSUFFICIENT_REWARD_TO_RESISTANCE": 83,
    "COST_SCHEDULE_UNVERIFIED": 84,
    # 9. Portfolio / sizing / liquidity
    "NO_TRADE_LIQUIDITY": 90,
    "DUPLICATE_OPEN_POSITION": 91,
    "PORTFOLIO_RESERVATION_CONFLICT": 92,
    "PORTFOLIO_POSITION_LIMIT": 93,
    "PORTFOLIO_OPEN_RISK_LIMIT": 94,
    "PORTFOLIO_DEPLOYMENT_LIMIT": 95,
    "PORTFOLIO_CASH_RESERVE_LIMIT": 96,
    "POSITION_CAPITAL_LIMIT": 97,
    "SECTOR_EXPOSURE_LIMIT": 98,
    "CORRELATION_LIMIT": 99,
    "NO_TRADE_SIZE_TOO_SMALL": 100,
    # 10. Cutoff / lifecycle
    "ENTRY_CUTOFF_PASSED": 110,
    "PLAN_EXPIRED": 111,
    "CANCELLED_UPSTREAM_CHANGE": 112,
    "EXIT_BLOCKED_MARKET": 113,
    "EXIT_PENDING_DATA": 114,
    "STOP_GAP_THROUGH": 115,
    "TARGET_PARTIAL_EXIT": 116,
    "TIME_EXIT_FIVE_SESSIONS": 117,
    "PROCESS_RECOVERY_REPLAYED": 118,
}

PHASE5_REASON_CATALOG: dict[str, dict[str, str]] = {
    code: {
        "reason_code": code,
        "severity": (
            "INFO"
            if code in {"TARGET_PARTIAL_EXIT", "TIME_EXIT_FIVE_SESSIONS", "PROCESS_RECOVERY_REPLAYED", "COST_SCHEDULE_UNVERIFIED"}
            else ("UNKNOWN" if "UNKNOWN" in code or "INCOMPLETE" in code or "STALE" in code or "UNAVAILABLE" in code or "INSUFFICIENT_STOD" in code else "BLOCK")
        ),
        "title": code.replace("_", " ").title(),
    }
    for code in NO_TRADE_SEVERITY_RANK
}


@dataclass
class GateEvaluation:
    gate_code: str
    status: str  # PASS | INFO | WARN | FAIL | BLOCK | UNKNOWN
    severity: str
    reason_code: str | None
    measured_value: Any
    expected_threshold: Any
    unit: str
    explanation: str
    source_id: str = "phase5_engine"
    evaluated_at: str = ""

    def __post_init__(self) -> None:
        if not self.evaluated_at:
            self.evaluated_at = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sort_reason_codes_by_hierarchy(codes: list[str]) -> list[str]:
    unique = set(c for c in codes if c)
    return sorted(unique, key=lambda c: (NO_TRADE_SEVERITY_RANK.get(c, 500), c))
