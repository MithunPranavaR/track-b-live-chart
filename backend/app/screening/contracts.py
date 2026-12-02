"""Canonical Phase 3 Enums, Reason Code Catalog (Section 15.2) & Strategy Extension Contracts."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class OutcomeStatus(str, Enum):
    PROVISIONAL_CANDIDATE = "PROVISIONAL_CANDIDATE"
    TRADE_CANDIDATE = "TRADE_CANDIDATE"
    PRE_BREAKOUT_WATCHLIST = "PRE_BREAKOUT_WATCHLIST"
    WATCHLIST = "WATCHLIST"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"
    DATA_INCOMPLETE = "DATA_INCOMPLETE"
    NOT_IN_UNIVERSE = "NOT_IN_UNIVERSE"
    NOT_EVALUATED = "NOT_EVALUATED"


class ScoreStatus(str, Enum):
    PROVISIONAL_PHASE_3 = "PROVISIONAL_PHASE_3"
    FINAL_PHASE_4_CLEARED = "FINAL_PHASE_4_CLEARED"
    INCOMPLETE = "INCOMPLETE"
    INVALID = "INVALID"


class ComponentStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    PENDING_PHASE_4 = "PENDING_PHASE_4"


class FilterStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ReasonSeverity(str, Enum):
    PASS = "PASS"
    INFO = "INFO"
    WARN = "WARN"
    FAIL = "FAIL"
    BLOCK = "BLOCK"
    UNKNOWN = "UNKNOWN"


class ScoreBand(str, Enum):
    STRONG_CANDIDATE = "STRONG_CANDIDATE"
    GOOD_CANDIDATE = "GOOD_CANDIDATE"
    WATCHLIST_SCORE = "WATCHLIST_SCORE"
    LOW_PRIORITY = "LOW_PRIORITY"


class ScreeningRunStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PARTIAL = "PARTIAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


# Canonical Reason Code Catalog (Section 15.2)
REASON_CATALOG: dict[str, dict[str, Any]] = {
    # Universe / security
    "UNIVERSE_NOT_MEMBER": {"category": "UNIVERSE", "default_severity": "BLOCK", "failure_type": "STRATEGY_OR_SCOPE", "title": "Not in ten-index universe"},
    "SECURITY_TYPE_NOT_ALLOWED": {"category": "ELIGIBILITY", "default_severity": "BLOCK", "failure_type": "ELIGIBILITY", "title": "Security type not permitted"},
    "SECURITY_SERIES_NOT_ALLOWED": {"category": "ELIGIBILITY", "default_severity": "BLOCK", "failure_type": "ELIGIBILITY", "title": "Trading series not permitted"},
    "SECURITY_SUSPENDED": {"category": "ELIGIBILITY", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Security suspended from trading"},
    "SECURITY_DELISTED": {"category": "ELIGIBILITY", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Security delisted"},
    # Liquidity / execution
    "LIQUIDITY_MEDIAN_TURNOVER_BELOW_MIN": {"category": "LIQUIDITY", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "20-session median traded value below ₹5 crore minimum"},
    "SPREAD_ABOVE_MAX": {"category": "LIQUIDITY", "default_severity": "BLOCK", "failure_type": "EXECUTION", "title": "Bid-ask spread exceeds configured maximum"},
    "QUOTE_STALE_OR_INVALID": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Quote/spread unavailable, stale, or invalid"},
    "REPEATED_CIRCUIT_RISK": {"category": "ELIGIBILITY", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Repeated circuit locks impair exit feasibility"},
    "EXIT_FEASIBILITY_UNACCEPTABLE": {"category": "ELIGIBILITY", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Exchange restriction impairs orderly exit"},
    # Exchange restriction / event
    "RESTRICTION_ASM_WARNING": {"category": "RESTRICTION", "default_severity": "WARN", "failure_type": "RESTRICTION", "title": "ASM surveillance warning"},
    "RESTRICTION_GSM_BLOCK": {"category": "RESTRICTION", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Blocked by GSM surveillance restriction"},
    "RESTRICTION_TRADE_TO_TRADE": {"category": "RESTRICTION", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Blocked by Trade-to-Trade (T2T) restriction"},
    "RESTRICTION_PERIODIC_CALL_AUCTION": {"category": "RESTRICTION", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Blocked by Periodic Call Auction restriction"},
    "RESTRICTION_PRICE_BAND_RISK": {"category": "RESTRICTION", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Tight price band impairs exit feasibility"},
    "RESTRICTION_SUSPENSION": {"category": "RESTRICTION", "default_severity": "BLOCK", "failure_type": "RESTRICTION", "title": "Trading suspension active"},
    "EVENT_RESULTS_BLACKOUT": {"category": "EVENT_RISK", "default_severity": "BLOCK", "failure_type": "EVENT", "title": "Scheduled results blackout window active"},
    "EVENT_CLEARANCE_PENDING": {"category": "EVENT_RISK", "default_severity": "INFO", "failure_type": "PENDING_PHASE_4", "title": "Scheduled event and catalyst clearance awaits Phase 4"},
    "PHASE4_CATALYST_OR_GOVERNANCE_BLOCK": {"category": "EVENT_RISK", "default_severity": "BLOCK", "failure_type": "EVENT", "title": "Blocked by Phase 4 verified negative catalyst or governance risk"},
    "PHASE4_REVIEW_REQUIRED": {"category": "EVENT_RISK", "default_severity": "BLOCK", "failure_type": "REVIEW_REQUIRED", "title": "Phase 4 event or governance item requires manual review before entry"},
    "PHASE4_DATA_INCOMPLETE": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Phase 4 required source data incomplete for final clearance"},
    "FNO_BAN_DERIVATIVES_ONLY": {"category": "RESTRICTION", "default_severity": "WARN", "failure_type": "INFORMATIONAL", "title": "F&O ban active (derivatives restriction only; cash equity permitted)"},
    # Data quality
    "DATA_CANDLE_MISSING": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Daily OHLCV bar missing for scan session"},
    "DATA_CANDLE_STALE": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Daily OHLCV bar is stale relative to scan session"},
    "DATA_CANDLE_NOT_FINAL": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Daily OHLCV bar is provisional / not final"},
    "DATA_INDEX_MISSING": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Required index daily feature snapshot missing or incomplete"},
    "DATA_DELIVERY_MISSING": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Official NSE delivery data missing for scan session"},
    "DATA_DELIVERY_STALE": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Official NSE delivery data stale or insufficient baseline"},
    "DATA_INSUFFICIENT_HISTORY": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "HISTORY", "title": "Insufficient daily trading history (<200 completed sessions)"},
    "DATA_CORPORATE_ACTION_UNVERIFIED": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Corporate-action price adjustment basis unresolved"},
    "DATA_BENCHMARK_UNRESOLVED": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "No valid sector, peer, or proxy benchmark resolved"},
    "DATA_FEATURE_VERSION_MISMATCH": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Phase 2 feature version mismatch"},
    "DATA_COVERAGE_BELOW_MINIMUM": {"category": "DATA_QUALITY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Market breadth coverage below configured minimum"},
    # Market / sector
    "MARKET_RISK_OFF_SUPPRESSION": {"category": "MARKET", "default_severity": "BLOCK", "failure_type": "MARKET_REGIME", "title": "Market regime suppresses new long candidate promotion"},
    "MARKET_BREADTH_WEAK": {"category": "MARKET", "default_severity": "WARN", "failure_type": "MARKET_REGIME", "title": "Selected-universe breadth weak"},
    "SECTOR_UNDERPERFORMING_NIFTY": {"category": "SECTOR", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Primary sector or peer benchmark underperformed Nifty 50"},
    "SECTOR_PROXY_USED": {"category": "SECTOR", "default_severity": "WARN", "failure_type": "BENCHMARK_PROXY", "title": "Parent-index proxy used instead of sector index or >=3 peers (capped at 8/15)"},
    "SECTOR_PEER_COUNT_INSUFFICIENT": {"category": "SECTOR", "default_severity": "WARN", "failure_type": "BENCHMARK_PROXY", "title": "Fewer than 3 valid in-universe industry peers"},
    # Setup filters
    "SETUP_5D_RETURN_NONPOSITIVE": {"category": "MOMENTUM", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "5-session return is zero or negative"},
    "SETUP_RS_NIFTY_FAIL": {"category": "RELATIVE_STRENGTH", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Underperformed Nifty 50 over five sessions"},
    "SETUP_RS_SECTOR_FAIL": {"category": "SECTOR", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Sector or synthetic peer benchmark did not outperform Nifty 50"},
    "SETUP_CLOSE_BELOW_EMA20": {"category": "TREND", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Daily close is at or below 20 EMA"},
    "SETUP_EMA20_NOT_RISING": {"category": "TREND", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "20 EMA is not rising over five sessions"},
    "SETUP_BREAKOUT_NOT_CONFIRMED": {"category": "BREAKOUT", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "No confirmed daily breakout close above valid prior reference"},
    "SETUP_BREAKOUT_VOLUME_BELOW_MIN": {"category": "VOLUME", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Breakout-session volume below 1.5x prior 20-session average"},
    "SETUP_DELIVERY_BELOW_BASELINE": {"category": "DELIVERY", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Delivery percentage below stock's own 20-session median"},
    "SETUP_DELIVERY_CONFIRMATION_MISSING": {"category": "DELIVERY", "default_severity": "UNKNOWN", "failure_type": "TEMPORARY_DATA", "title": "Delivery confirmation unavailable (missing official delivery feed)"},
    "SETUP_HH_HL_NOT_POSITIVE": {"category": "PRICE_STRUCTURE", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Higher-high and higher-low structure is not positive"},
    "SETUP_FAILED_BREAKOUT_ACTIVE": {"category": "BREAKOUT", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Active un-reclaimed failed breakout invalidates setup"},
    "SETUP_TOO_FAR_FROM_BREAKOUT": {"category": "BREAKOUT", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Price is outside breakout and 2% pre-breakout proximity band"},
    "EXTENDED_FROM_BREAKOUT_REFERENCE": {"category": "BREAKOUT", "default_severity": "WARN", "failure_type": "NO_CHASE_CONTEXT", "title": "EOD close extended more than 2.0% above breakout reference"},
    # Score / risk proxy
    "SCORE_BELOW_DISCOVERY_THRESHOLD": {"category": "SCORE", "default_severity": "FAIL", "failure_type": "STRATEGY", "title": "Provisional score below configured discovery threshold"},
    "SCORE_INPUTS_PENDING_PHASE4": {"category": "CATALYST", "default_severity": "INFO", "failure_type": "PENDING_PHASE_4", "title": "Catalyst, event, F&O, and deal score (10 pts) awaits Phase 4"},
    "RISK_PRELIMINARY_STOP_DISTANCE_OUTSIDE_LIMIT": {"category": "RISK_PROXY", "default_severity": "FAIL", "failure_type": "RISK_GEOMETRY", "title": "Preliminary structural invalidation distance outside 0.35%-2.50% range"},
    "RISK_PRELIMINARY_REWARD_RISK_BELOW_MIN": {"category": "RISK_PROXY", "default_severity": "FAIL", "failure_type": "RISK_GEOMETRY", "title": "Preliminary reward-to-risk to next overhead reference below 1.5R"},
    "RISK_OVERHEAD_REFERENCE_UNAVAILABLE": {"category": "RISK_PROXY", "default_severity": "WARN", "failure_type": "RISK_GEOMETRY", "title": "Next overhead reference unavailable for preliminary R check"},
    "RANK_NOT_COMPARABLE": {"category": "RANKING", "default_severity": "INFO", "failure_type": "COMPARABILITY", "title": "Score denominator differs from standard comparable cohort"},
    # Positive PASS / INFO reasons (Section 15.3)
    "PASS_RS_NIFTY_STRONG": {"category": "RELATIVE_STRENGTH", "default_severity": "PASS", "failure_type": "NONE", "title": "Outperformed Nifty 50 over five sessions"},
    "PASS_SECTOR_LEADERSHIP": {"category": "SECTOR", "default_severity": "PASS", "failure_type": "NONE", "title": "Primary sector or peer basket outperformed Nifty 50"},
    "PASS_CONFIRMED_BREAKOUT": {"category": "BREAKOUT", "default_severity": "PASS", "failure_type": "NONE", "title": "Confirmed daily breakout close above prior reference"},
    "PASS_VOLUME_EXPANSION": {"category": "VOLUME", "default_severity": "PASS", "failure_type": "NONE", "title": "Breakout relative volume meets >= 1.5x threshold"},
    "PASS_DELIVERY_CONFIRMATION": {"category": "DELIVERY", "default_severity": "PASS", "failure_type": "NONE", "title": "Delivery percentage exceeded stock's own 20-session median"},
    "PASS_TREND_AND_STRUCTURE": {"category": "TREND", "default_severity": "PASS", "failure_type": "NONE", "title": "Above rising 20 EMA with positive HH/HL structure"},
    "INFO_PRE_BREAKOUT_PROXIMITY": {"category": "BREAKOUT", "default_severity": "INFO", "failure_type": "NONE", "title": "Constructive setup within 0-2% below prior resistance (pre-breakout watchlist)"},
    "INFO_SYNTHETIC_PEER_BASKET": {"category": "SECTOR", "default_severity": "INFO", "failure_type": "NONE", "title": "Primary benchmark resolved to in-universe synthetic peer basket"},
}


# Isolated Strategy Extension Registry (Section 0.2 & Config `strategy_extensions`)
STRATEGY_EXTENSIONS_REGISTRY: tuple[dict[str, Any], ...] = (
    {
        "plugin_id": "gap_fill",
        "display_name": "Gap-Fill Experimental Strategy",
        "family": "EXPERIMENTAL_ISOLATED",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": "FUTURE_EXPERIMENTAL",
        "requirements": "Requires separate specification, independent score, and walk-forward net-of-cost validation before enabling.",
    },
    {
        "plugin_id": "mean_reversion",
        "display_name": "Mean-Reversion Experimental Strategy",
        "family": "EXPERIMENTAL_ISOLATED",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": "FUTURE_EXPERIMENTAL",
        "requirements": "Requires separate specification, independent score, and walk-forward net-of-cost validation before enabling.",
    },
    {
        "plugin_id": "gap_up_continuation",
        "display_name": "Gap-Up Continuation Confirmation",
        "family": "ENTRY_CONFIRMATION",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": 5,
        "requirements": "Evaluated in Phase 5 next-session entry confirmation.",
    },
    {
        "plugin_id": "vwap_reclaim_and_opening_range",
        "display_name": "VWAP Reclaim & Opening-Range Confirmation",
        "family": "ENTRY_CONFIRMATION",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": 5,
        "requirements": "Evaluated in Phase 5 entry timing using Phase 2 observational VWAP/ORB features.",
    },
    {
        "plugin_id": "anchored_vwap",
        "display_name": "Anchored VWAP Contextual Insight",
        "family": "ADVANCED_INSIGHT",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": 4,
        "requirements": "Advanced insight layer owned by Phase 4.",
    },
    {
        "plugin_id": "volume_profile",
        "display_name": "Volume Profile Contextual Insight",
        "family": "ADVANCED_INSIGHT",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": 4,
        "requirements": "Advanced insight layer owned by Phase 4.",
    },
    {
        "plugin_id": "fibonacci_extensions",
        "display_name": "Fibonacci Extensions Contextual Insight",
        "family": "ADVANCED_INSIGHT",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": 4,
        "requirements": "Advanced insight layer owned by Phase 4.",
    },
    {
        "plugin_id": "obv_rsi_divergence",
        "display_name": "OBV & RSI Divergence Warnings",
        "family": "ADVANCED_INSIGHT",
        "registered": True,
        "signal_generation_enabled": False,
        "shares_primary_breakout_score": False,
        "owner_phase": 4,
        "requirements": "Advanced insight layer owned by Phase 4.",
    },
)


@dataclass
class ReasonRecord:
    reason_code: str
    severity: str
    category: str
    title: str
    message: str
    observed_value: Any
    observed_unit: str
    threshold_operator: str
    threshold_value: Any
    source_feature: str
    source_snapshot_id: str | None
    as_of_session: str
    blocking: bool
    primary: bool = False
    method_version: str = "3.0.0"
    reconsider_when: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_reason(
    reason_code: str,
    *,
    message: str,
    observed_value: Any,
    observed_unit: str,
    threshold_operator: str,
    threshold_value: Any,
    source_feature: str,
    source_snapshot_id: str | None,
    as_of_session: str,
    blocking: bool,
    severity: str | None = None,
    category: str | None = None,
    title: str | None = None,
    primary: bool = False,
    method_version: str = "3.0.0",
    reconsider_when: str = "",
) -> ReasonRecord:
    meta = REASON_CATALOG.get(reason_code, {})
    return ReasonRecord(
        reason_code=reason_code,
        severity=severity or meta.get("default_severity", "INFO"),
        category=category or meta.get("category", "GENERAL"),
        title=title or meta.get("title", reason_code),
        message=message,
        observed_value=observed_value,
        observed_unit=observed_unit,
        threshold_operator=threshold_operator,
        threshold_value=threshold_value,
        source_feature=source_feature,
        source_snapshot_id=source_snapshot_id,
        as_of_session=as_of_session,
        blocking=blocking,
        primary=primary,
        method_version=method_version,
        reconsider_when=reconsider_when,
    )
