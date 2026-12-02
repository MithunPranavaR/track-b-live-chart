"""Canonical Phase 4 Enums, Event Taxonomy, Source Registry Specs & Reason Code Catalog."""
from __future__ import annotations

from enum import Enum
from typing import Any


class SourceTier(str, Enum):
    A1 = "A1"  # Official NSE filings, results, board meetings, surveillance, derivatives, deals
    A2 = "A2"  # Official BSE filings, results, board meetings, deals
    A3 = "A3"  # Company Investor Relations / official press release / presentation / transcript
    B = "B"    # Reputable, licensed financial-news publisher / newswire
    C = "C"    # Unverified social / message boards / rumours (NEVER score/clearance eligible!)


class SourceKind(str, Enum):
    EXCHANGE = "EXCHANGE"
    ISSUER = "ISSUER"
    LICENSED_NEWS = "LICENSED_NEWS"
    DERIVATIVES_REPORT = "DERIVATIVES_REPORT"
    DEAL_REPORT = "DEAL_REPORT"
    SURVEILLANCE = "SURVEILLANCE"


class SourceStatus(str, Enum):
    NOT_CONFIGURED = "NOT_CONFIGURED"
    QUEUED = "QUEUED"
    FETCHING = "FETCHING"
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    STALE = "STALE"
    SOURCE_MISSING = "SOURCE_MISSING"
    PARSE_FAILED = "PARSE_FAILED"
    LICENSE_BLOCKED = "LICENSE_BLOCKED"
    RETRYING = "RETRYING"


class EventType(str, Enum):
    # Business / operating developments
    ORDER_AWARD_OR_NEW_CONTRACT = "ORDER_AWARD_OR_NEW_CONTRACT"
    ORDER_AMENDMENT_OR_EXPANSION = "ORDER_AMENDMENT_OR_EXPANSION"
    ORDER_CANCELLATION_OR_LOSS = "ORDER_CANCELLATION_OR_LOSS"
    PROJECT_DELAY_OR_EXECUTION_UPDATE = "PROJECT_DELAY_OR_EXECUTION_UPDATE"
    PRODUCTION_OR_CAPACITY_UPDATE = "PRODUCTION_OR_CAPACITY_UPDATE"
    PRODUCT_LAUNCH_OR_APPROVAL = "PRODUCT_LAUNCH_OR_APPROVAL"
    CUSTOMER_OR_SUPPLIER_EVENT = "CUSTOMER_OR_SUPPLIER_EVENT"
    COMMODITY_OR_INPUT_COST_EXPOSURE = "COMMODITY_OR_INPUT_COST_EXPOSURE"
    EXPORT_OR_IMPORT_DEVELOPMENT = "EXPORT_OR_IMPORT_DEVELOPMENT"
    GOVERNMENT_POLICY_OR_TENDER = "GOVERNMENT_POLICY_OR_TENDER"

    # Financial performance / capital
    QUARTERLY_OR_ANNUAL_RESULTS = "QUARTERLY_OR_ANNUAL_RESULTS"
    REVENUE_OR_MARGIN_GUIDANCE = "REVENUE_OR_MARGIN_GUIDANCE"
    CAPITAL_RAISE_OR_QIP_OR_PREFERENTIAL_ISSUE = "CAPITAL_RAISE_OR_QIP_OR_PREFERENTIAL_ISSUE"
    DEBT_DEFAULT_OR_RESTRUCTURING = "DEBT_DEFAULT_OR_RESTRUCTURING"
    DIVIDEND_OR_BUYBACK = "DIVIDEND_OR_BUYBACK"
    BONUS_OR_SPLIT_OR_RIGHTS = "BONUS_OR_SPLIT_OR_RIGHTS"
    ACQUISITION_OR_MERGER_OR_DEMERGER = "ACQUISITION_OR_MERGER_OR_DEMERGER"
    ASSET_SALE_OR_DIVESTMENT = "ASSET_SALE_OR_DIVESTMENT"
    SUBSIDIARY_OR_JV_EVENT = "SUBSIDIARY_OR_JV_EVENT"
    CREDIT_RATING_ACTION = "CREDIT_RATING_ACTION"

    # Governance / regulatory / legal
    REGULATORY_APPROVAL = "REGULATORY_APPROVAL"
    REGULATORY_INVESTIGATION_OR_ORDER = "REGULATORY_INVESTIGATION_OR_ORDER"
    COURT_OR_TRIBUNAL_ORDER = "COURT_OR_TRIBUNAL_ORDER"
    TAX_OR_DUTY_ORDER = "TAX_OR_DUTY_ORDER"
    AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION = "AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION"
    DIRECTOR_OR_KEY_PERSONNEL_CHANGE = "DIRECTOR_OR_KEY_PERSONNEL_CHANGE"
    PROMOTER_PLEDGE_OR_RELEASE = "PROMOTER_PLEDGE_OR_RELEASE"
    SHAREHOLDING_OR_CONTROL_CHANGE = "SHAREHOLDING_OR_CONTROL_CHANGE"
    RELATED_PARTY_OR_MATERIAL_AGREEMENT = "RELATED_PARTY_OR_MATERIAL_AGREEMENT"
    FRAUD_OR_ALLEGATION_OR_RESTATEMENT = "FRAUD_OR_ALLEGATION_OR_RESTATEMENT"
    INSOLVENCY_OR_LIQUIDATION_OR_CIRP = "INSOLVENCY_OR_LIQUIDATION_OR_CIRP"
    EXCHANGE_OR_SEBI_SURVEILLANCE_ACTION = "EXCHANGE_OR_SEBI_SURVEILLANCE_ACTION"

    # Calendar / investor communication
    BOARD_MEETING_SCHEDULED = "BOARD_MEETING_SCHEDULED"
    BOARD_MEETING_OUTCOME = "BOARD_MEETING_OUTCOME"
    RESULTS_DATE_SCHEDULED = "RESULTS_DATE_SCHEDULED"
    AGM_OR_EGM_OR_SHAREHOLDER_MEETING = "AGM_OR_EGM_OR_SHAREHOLDER_MEETING"
    INVESTOR_OR_ANALYST_MEETING = "INVESTOR_OR_ANALYST_MEETING"
    EARNINGS_CALL_OR_TRANSCRIPT = "EARNINGS_CALL_OR_TRANSCRIPT"
    CORPORATE_ACTION_EX_DATE = "CORPORATE_ACTION_EX_DATE"
    RECORD_DATE_OR_BOOK_CLOSURE = "RECORD_DATE_OR_BOOK_CLOSURE"
    SCHEME_OR_COURT_APPROVAL_DATE = "SCHEME_OR_COURT_APPROVAL_DATE"

    # Secondary-news-only categories
    MACRO_POLICY_CONTEXT = "MACRO_POLICY_CONTEXT"
    SECTOR_NEWS_CONTEXT = "SECTOR_NEWS_CONTEXT"
    COMPETITOR_OR_PEER_EVENT = "COMPETITOR_OR_PEER_EVENT"
    BROKER_OR_ANALYST_COMMENTARY = "BROKER_OR_ANALYST_COMMENTARY"
    MEDIA_RUMOUR_UNVERIFIED = "MEDIA_RUMOUR_UNVERIFIED"


class EventDirection(str, Enum):
    POSITIVE = "POSITIVE"
    NEGATIVE = "NEGATIVE"
    MIXED = "MIXED"
    NEUTRAL = "NEUTRAL"
    UNKNOWN = "UNKNOWN"


class Materiality(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NOT_MATERIAL = "NOT_MATERIAL"
    UNKNOWN = "UNKNOWN"


class ImpactHorizon(str, Enum):
    INTRADAY = "INTRADAY"
    ONE_TO_FIVE_SESSIONS = "1_5_SESSIONS"
    SIX_TO_TWENTY_SESSIONS = "6_20_SESSIONS"
    LONGER_TERM = "LONGER_TERM"
    CALENDAR_ONLY = "CALENDAR_ONLY"
    UNKNOWN = "UNKNOWN"


class EventStatus(str, Enum):
    SCHEDULED = "SCHEDULED"
    ANNOUNCED = "ANNOUNCED"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"
    SUPERSEDED = "SUPERSEDED"
    DISPUTED = "DISPUTED"
    UNVERIFIED = "UNVERIFIED"


class EventNovelty(str, Enum):
    NEW = "NEW"
    UPDATE = "UPDATE"
    REPEAT = "REPEAT"
    CORRECTION = "CORRECTION"
    UNKNOWN = "UNKNOWN"


class ReviewStatus(str, Enum):
    AUTO_STRUCTURED = "AUTO_STRUCTURED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    HUMAN_VERIFIED = "HUMAN_VERIFIED"
    REJECTED_EXTRACTION = "REJECTED_EXTRACTION"


class RiskSeverity(str, Enum):
    NONE = "NONE"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ProceduralStatus(str, Enum):
    ALLEGATION = "ALLEGATION"
    SHOW_CAUSE_NOTICE = "SHOW_CAUSE_NOTICE"
    INVESTIGATION = "INVESTIGATION"
    INTERIM_ORDER = "INTERIM_ORDER"
    FINAL_ORDER = "FINAL_ORDER"
    APPEAL = "APPEAL"
    PENALTY = "PENALTY"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class FnoQuadrant(str, Enum):
    LONG_BUILDUP = "LONG_BUILDUP"
    SHORT_BUILDUP = "SHORT_BUILDUP"
    SHORT_COVERING = "SHORT_COVERING"
    LONG_UNWINDING = "LONG_UNWINDING"
    NEUTRAL_OR_AMBIGUOUS = "NEUTRAL_OR_AMBIGUOUS"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    DATA_INCOMPLETE = "DATA_INCOMPLETE"


class ClearanceState(str, Enum):
    CLEARED = "CLEARED"
    CLEARED_WITH_WARNINGS = "CLEARED_WITH_WARNINGS"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCKED_NEW_LONG = "BLOCKED_NEW_LONG"
    DATA_INCOMPLETE = "DATA_INCOMPLETE"
    NOT_APPLICABLE_WITH_REDISTRIBUTION = "NOT_APPLICABLE_WITH_REDISTRIBUTION"


class Phase5HandoffAction(str, Enum):
    REVIEW_FOR_PHASE5 = "REVIEW_FOR_PHASE5"
    WATCHLIST_ONLY = "WATCHLIST_ONLY"
    BLOCKED = "BLOCKED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    DATA_INCOMPLETE = "DATA_INCOMPLETE"


class GovernanceFlagLevel(str, Enum):
    INFO = "INFO"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCK_NEW_LONG = "BLOCK_NEW_LONG"


class ResearchRunStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PARTIAL = "PARTIAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


DEFAULT_SOURCE_REGISTRY_SPECS: tuple[dict[str, Any], ...] = (
    {
        "source_code": "NSE_ANNOUNCEMENTS",
        "source_name": "NSE Official Corporate Filings & Announcements",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.EXCHANGE.value,
        "official_base_url": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
        "access_method": "OFFICIAL_EXCHANGE_DOWNLOAD_OR_MANUAL_IMPORT",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 180,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "Requires approved NSE session/feed or controlled archive import; anti-bot bypass prohibited.",
    },
    {
        "source_code": "NSE_FINANCIAL_RESULTS",
        "source_name": "NSE Corporate Filings — Financial Results",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.EXCHANGE.value,
        "official_base_url": "https://www.nseindia.com/companies-listing/corporate-filings-financial-results",
        "access_method": "OFFICIAL_EXCHANGE_DOWNLOAD_OR_MANUAL_IMPORT",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 180,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "Official quarterly/annual results filings and XBRL disclosures.",
    },
    {
        "source_code": "NSE_BOARD_MEETINGS",
        "source_name": "NSE Corporate Filings — Board Meetings",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.EXCHANGE.value,
        "official_base_url": "https://www.nseindia.com/companies-listing/corporate-filings-board-meetings",
        "access_method": "OFFICIAL_EXCHANGE_DOWNLOAD_OR_MANUAL_IMPORT",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 180,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "Tracks scheduled board meetings and disclosed agendas.",
    },
    {
        "source_code": "NSE_CORPORATE_ACTIONS",
        "source_name": "NSE Integrated Corporate Actions & Calendar",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.EXCHANGE.value,
        "official_base_url": "https://www.nseindia.com/companies-listing/corporate-integrated-filing",
        "access_method": "OFFICIAL_EXCHANGE_DOWNLOAD_OR_MANUAL_IMPORT",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 180,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "Dividends, splits, bonuses, rights, mergers, record/ex dates.",
    },
    {
        "source_code": "NSE_FO_UDIFF_BHAVCOPY",
        "source_name": "NSE F&O UDiFF Common Bhavcopy (Post-Jul-2024 Schema)",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.DERIVATIVES_REPORT.value,
        "official_base_url": "https://www.nse.in/all-reports-derivatives",
        "access_method": "OFFICIAL_UDIFF_CSV_DOWNLOAD",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 360,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "Uses current UDiFF schema (legacy format discontinued 8 Jul 2024).",
    },
    {
        "source_code": "NSE_FO_PARTICIPANT_OI",
        "source_name": "NSE Participant-Wise Open Interest (Market-Wide Only)",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.DERIVATIVES_REPORT.value,
        "official_base_url": "https://www.nse.in/all-reports-derivatives",
        "access_method": "OFFICIAL_CSV_DOWNLOAD",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 360,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": False,
        "coverage_notes": "Market-wide context ONLY; never attributed to individual stocks.",
    },
    {
        "source_code": "NSE_FO_FII_DERIVATIVES_STATS",
        "source_name": "NSE FII Derivatives Statistics (Market-Wide Only)",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.DERIVATIVES_REPORT.value,
        "official_base_url": "https://www.nse.in/all-reports-derivatives",
        "access_method": "OFFICIAL_XLS_CSV_DOWNLOAD",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 360,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": False,
        "coverage_notes": "Market-wide context ONLY; never attributed to individual stocks.",
    },
    {
        "source_code": "NSE_MWPL_BAN_LIST",
        "source_name": "NSE MWPL & Securities in F&O Ban Period",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.SURVEILLANCE.value,
        "official_base_url": "https://www.nseindia.com/static/products-services/equity-derivatives-risk-management-sec-ban",
        "access_method": "OFFICIAL_CSV_DOWNLOAD",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 720,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "95% MWPL derivatives ban rule; derivatives-only warning, does not block cash equity.",
    },
    {
        "source_code": "NSE_BULK_BLOCK_DEALS",
        "source_name": "NSE Bulk & Block Deals Archive (Revision-Aware)",
        "source_tier": SourceTier.A1.value,
        "source_owner": "NSE India",
        "source_kind": SourceKind.DEAL_REPORT.value,
        "official_base_url": "https://www.nseindia.com/report-detail/display-bulk-and-block-deals",
        "access_method": "OFFICIAL_CSV_DOWNLOAD",
        "license_status": "PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 360,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "Preserves exact published client names and exchange revisions.",
    },
    {
        "source_code": "BSE_CORPORATE_FILINGS",
        "source_name": "BSE Independent Corporate Filings & Announcements",
        "source_tier": SourceTier.A2.value,
        "source_owner": "BSE India",
        "source_kind": SourceKind.EXCHANGE.value,
        "official_base_url": "https://www.bseindia.com/corporates.html",
        "access_method": "LICENSED_OR_OFFICIAL_IMPORT",
        "license_status": "REQUIRES_LICENSE_VERIFICATION",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 180,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": True,
        "coverage_notes": "Independent exchange corroboration; reports NOT_CONFIGURED if live adapter unconfigured.",
    },
    {
        "source_code": "BSE_FINANCIAL_RESULTS",
        "source_name": "BSE Financial Results Filings",
        "source_tier": SourceTier.A2.value,
        "source_owner": "BSE India",
        "source_kind": SourceKind.EXCHANGE.value,
        "official_base_url": "https://www.bseindia.com/corporates/Comp_Resultsnew.aspx",
        "access_method": "LICENSED_OR_OFFICIAL_IMPORT",
        "license_status": "REQUIRES_LICENSE_VERIFICATION",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 180,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": False,
        "coverage_notes": "Corroborates quarterly/annual financial disclosures.",
    },
    {
        "source_code": "ISSUER_INVESTOR_RELATIONS",
        "source_name": "Company Investor Relations & Press Releases",
        "source_tier": SourceTier.A3.value,
        "source_owner": "Listed Issuers",
        "source_kind": SourceKind.ISSUER.value,
        "official_base_url": "https://issuer-ir.registry.local",
        "access_method": "CONTROLLED_IMPORT",
        "license_status": "ISSUER_PUBLIC_DISCLOSURE",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 360,
        "rate_limit_rps": 1.0,
        "is_enabled": True,
        "required_for_clearance": False,
        "coverage_notes": "Optional issuer presentations, earnings releases, and call transcripts.",
    },
    {
        "source_code": "LICENSED_SECONDARY_NEWS",
        "source_name": "Licensed Secondary Financial Newswire (Optional)",
        "source_tier": SourceTier.B.value,
        "source_owner": "Licensed Newswire",
        "source_kind": SourceKind.LICENSED_NEWS.value,
        "official_base_url": "https://licensed-news.unconfigured.local",
        "access_method": "NOT_CONFIGURED",
        "license_status": "NOT_LICENSED_OR_NOT_CONFIGURED",
        "redistribution_allowed": False,
        "freshness_sla_minutes": 60,
        "rate_limit_rps": 1.0,
        "is_enabled": False,
        "required_for_clearance": False,
        "coverage_notes": "Disabled by default until a licensed financial news provider is configured.",
    },
)


PHASE4_REASON_CATALOG: dict[str, dict[str, str]] = {
    "CATALYST_VERIFIED_POSITIVE": {"severity": "PASS", "title": "Verified positive material catalyst"},
    "CATALYST_NO_RELEVANT_EVENT_NEUTRAL": {"severity": "INFO", "title": "Complete source check: no material catalyst"},
    "CATALYST_VERIFIED_NEGATIVE_BLOCK": {"severity": "BLOCK", "title": "Verified critical/high negative catalyst blocks new long"},
    "CATALYST_REVIEW_REQUIRED": {"severity": "WARN", "title": "High-impact or ambiguous catalyst requires human review"},
    "CATALYST_MOVE_EXTENDED": {"severity": "WARN", "title": "Post-announcement price move already extended"},
    "CATALYST_SOURCE_INCOMPLETE": {"severity": "UNKNOWN", "title": "Authoritative news/announcement source incomplete"},
    "EVENT_RESULTS_WITHIN_HOLDING_WINDOW": {"severity": "BLOCK", "title": "Verified results scheduled inside 5-session holding window"},
    "BOARD_MEETING_WITHIN_HOLDING_WINDOW": {"severity": "WARN", "title": "Non-results board meeting scheduled within holding window"},
    "EVENT_DATE_UNCERTAIN": {"severity": "WARN", "title": "Material event date tentative or conflicting — review required"},
    "EVENT_CALENDAR_SOURCE_INCOMPLETE": {"severity": "UNKNOWN", "title": "Authoritative event calendar incomplete or stale"},
    "ACTION_ADJUSTMENT_UNVERIFIED": {"severity": "UNKNOWN", "title": "Corporate-action adjustment unverified"},
    "FNO_NOT_APPLICABLE_REDISTRIBUTED": {"severity": "INFO", "title": "Confirmed non-F&O stock; 2 pts redistributed within Category 7 (5/2.5/2.5)"},
    "FNO_DATA_MISSING_FOR_ELIGIBLE_STOCK": {"severity": "UNKNOWN", "title": "F&O-eligible stock missing required derivatives data (no redistribution)"},
    "CONTRACT_ROLL_COMPARISON_LIMITED": {"severity": "WARN", "title": "Front-month expiry roll; same-contract OI comparison limited"},
    "FNO_BAN_DERIVATIVES_ONLY": {"severity": "WARN", "title": "In NSE F&O ban (>95% MWPL); derivatives-only restriction, cash equity allowed"},
    "FNO_LONG_BUILDUP_SUPPORTIVE": {"severity": "PASS", "title": "Same-contract futures long build-up observed"},
    "FNO_SHORT_BUILDUP_ADVERSE": {"severity": "WARN", "title": "Same-contract futures short build-up observed"},
    "NO_REPORTED_BULK_BLOCK_DEAL": {"severity": "INFO", "title": "Complete deal check: no bulk/block deal reported in 5-session window"},
    "DEAL_SOURCE_INCOMPLETE": {"severity": "UNKNOWN", "title": "Official bulk/block deal source missing or incomplete"},
    "DEAL_NET_BUY_REPORTED": {"severity": "PASS", "title": "Material net disclosed bulk/block buying reported (identity not assumed)"},
    "DEAL_NET_SELL_REPORTED": {"severity": "WARN", "title": "Net disclosed bulk/block selling reported"},
    "GOVERNANCE_CRITICAL_BLOCK": {"severity": "BLOCK", "title": "Verified critical governance/insolvency/regulatory block"},
    "GOVERNANCE_REVIEW_REQUIRED": {"severity": "WARN", "title": "Material governance/regulatory/pledge flag requires human review"},
    "UNVERIFIED_RUMOUR_IGNORED": {"severity": "INFO", "title": "Unverified rumour excluded from score and clearance"},
    "PROMPT_INJECTION_BLOCKED": {"severity": "WARN", "title": "Potential prompt injection detected and neutralized in untrusted source text"},
}
