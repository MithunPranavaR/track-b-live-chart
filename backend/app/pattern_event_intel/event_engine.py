"""Engine B (v3.1 Audit-Hardened): 412-Event Normalization, 13-Group Multi-Year Official NSE Backfill,
Forward Event Calendar, Official NSE Financial Proxy Surprise, Strict IST T0 Timing & Total-Return Event Studies.

Hard audit guarantees enforced:
1. Preserves all 412 source event IDs across all 13 groups from stock_event_catalogue_412.csv.
2. Strict T0 timing alignment:
   - EX_DATE / EXCHANGE_EFFECTIVE / MACRO_SESSION -> scheduled session date.
   - ANNOUNCEMENT with verified IST timestamp -> <09:15 same session; 09:15..15:29 same session; >=15:30 next session.
   - ANNOUNCEMENT date-only (no verified timestamp) -> CONSERVATIVE NEXT TRADING SESSION (zero pre-public look-ahead!).
   - FORWARD_UPCOMING (board_meeting_date / ex_date > as_of_date) -> flagged is_forward_upcoming=True, no fake returns.
3. Corporate-action Total Shareholder Return (TSR) correctness:
   - Splits & Bonuses verified against Upstox adjusted_close continuity.
   - Cash Dividends add parsed cash_dividend_per_share back into TSR numerator on ex_date (TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE).
   - Demergers / Rights checked for SPOS_ADJUSTED; unadjusted entitlement drops tagged ENTITLEMENT_UNADJUSTED_EXCLUDED
     and excluded from economic validation.
4. Official NSE Proxy Earnings Surprise computed strictly from official NSE `results-comparision` XBRL numbers
   (YoY/QoQ PAT & Revenue growth) while keeping consensus_surprise_status = SURPRISE_NOT_EVALUABLE honestly.
5. Auditable source-to-canonical reconciliation ledger tracking raw, filtered, rejected, duplicate, merged & conflict counts.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timedelta, timezone
from statistics import median
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.pattern_event_intel.catalogues import load_event_catalogue_412
from app.pattern_event_intel.models import (
    StockEventRecord,
    StockEventSourceDocument,
    StockEventWindowObservation,
)
from app.research.models import ResearchBulkBlockDeal, ResearchMwplBanSnapshot, ResearchSourceItem
from app.research.sources import _NSE_API_HEADERS, _parse_nse_date
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.models import (
    NseSwingBulkBlockDeal,
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingScanRun,
    NseSwingStockResult,
    NseSwingSurveillanceDaily,
)

logger = logging.getLogger(__name__)

STUDY_VERSION = "2.0.0"

_EV_CAT_BY_ID: dict[int, dict[str, Any]] | None = None


def _get_event_cat() -> dict[int, dict[str, Any]]:
    global _EV_CAT_BY_ID
    if _EV_CAT_BY_ID is None:
        rows, _ = load_event_catalogue_412()
        _EV_CAT_BY_ID = {r["source_event_id"]: r for r in rows}
    return _EV_CAT_BY_ID


def _next_trading_day(d: date, calendar=default_calendar) -> date:
    cur = d + timedelta(days=1)
    for _ in range(20):
        if calendar.is_trading_day(cur):
            return cur
        cur += timedelta(days=1)
    return cur


def _parse_nse_dt_aware(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=IST)
    s = str(raw or "").strip()
    if not s or s in {"-", "NA", "null", "None"}:
        return None
    s_clean = s.replace(",", "").strip()
    for fmt in (
        "%d-%b-%Y %H:%M:%S",
        "%d-%b-%Y %H:%M",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%d-%b-%Y %H-%M",
    ):
        try:
            return datetime.strptime(s_clean, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    # Do NOT treat date-only strings as midnight timestamps! Return None so caller knows time is absent.
    try:
        if "T" in s or (" " in s and ":" in s):
            dt = datetime.fromisoformat(s)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=IST)
    except ValueError:
        pass
    return None


def align_event_to_t0(
    *,
    announcement_timestamp: datetime | None,
    announcement_date: date,
    event_anchor_type: str = "ANNOUNCEMENT",
    calendar=default_calendar,
) -> tuple[date, str, str]:
    """Return (t0_date, alignment_rule, timing_precision) with zero pre-public look-ahead.

    Rules:
    - EX_DATE / EXCHANGE_EFFECTIVE / MACRO_SESSION / BOARD_MEETING_SCHEDULED:
      Scheduled exchange date D is known in advance -> D if trading day else next trading session.
    - ANNOUNCEMENT with verified IST timestamp:
      * Non-trading day -> next NSE trading session (NON_TRADING_DAY_NEXT_SESSION)
      * < 09:15 IST     -> same trading session (BEFORE_MARKET_OPEN_SAME_SESSION)
      * 09:15..15:29:59 -> same trading session (DURING_MARKET_SAME_SESSION)
      * >= 15:30 IST    -> next NSE trading session (AFTER_MARKET_CLOSE_NEXT_SESSION)
    - ANNOUNCEMENT date-only (NO reliable publication timestamp):
      * CONSERVATIVE NEXT TRADING SESSION (DATE_ONLY_CONSERVATIVE_NEXT_SESSION)
        so intraday price movement on date D before unknown publication hour NEVER leaks into T0!
    """
    anchor = (event_anchor_type or "ANNOUNCEMENT").upper()

    if anchor in {"EX_DATE", "EXCHANGE_EFFECTIVE", "MACRO_SESSION", "BOARD_MEETING_SCHEDULED"}:
        if calendar.is_trading_day(announcement_date):
            rule = f"{anchor}_SESSION"
        else:
            announcement_date = _next_trading_day(announcement_date, calendar)
            rule = f"{anchor}_NEXT_TRADING_SESSION"
        prec = "SCHEDULED_EX_DATE" if anchor in {"EX_DATE", "EXCHANGE_EFFECTIVE"} else (
            "BOARD_MEETING_SCHEDULED" if anchor == "BOARD_MEETING_SCHEDULED" else "MACRO_SESSION_DATE"
        )
        return announcement_date, rule, prec

    if announcement_timestamp is not None:
        ts_ist = (
            announcement_timestamp.astimezone(IST)
            if announcement_timestamp.tzinfo is not None
            else announcement_timestamp.replace(tzinfo=timezone.utc).astimezone(IST)
        )
        d_ist = ts_ist.date()
        if not calendar.is_trading_day(d_ist):
            return _next_trading_day(d_ist, calendar), "NON_TRADING_DAY_NEXT_SESSION", "EXACT_IST_TIMESTAMP"
        t_ist = ts_ist.time()
        if t_ist < time(9, 15):
            return d_ist, "BEFORE_MARKET_OPEN_SAME_SESSION", "EXACT_IST_TIMESTAMP"
        if t_ist < time(15, 30):
            return d_ist, "DURING_MARKET_SAME_SESSION", "EXACT_IST_TIMESTAMP"
        return _next_trading_day(d_ist, calendar), "AFTER_MARKET_CLOSE_NEXT_SESSION", "EXACT_IST_TIMESTAMP"

    # Conservative rule for date-only announcements without verified publication time
    base_d = announcement_date if calendar.is_trading_day(announcement_date) else _next_trading_day(announcement_date, calendar)
    return _next_trading_day(base_d, calendar), "DATE_ONLY_CONSERVATIVE_NEXT_SESSION", "DATE_ONLY_CONSERVATIVE"


def extract_cash_dividend_per_share(text: str) -> float | None:
    """Parse exact cash dividend / distribution per share in INR from official NSE corporate action subject.

    Examples:
    - 'Dividend - Rs 6 Per Share' -> 6.0
    - 'Interim Dividend - Re 1 Per Share' -> 1.0
    - 'Special Dividend - Rs 90 Per Share' -> 90.0
    - 'Interim Dividend - Rs 19 Per Share/Special Dividend - Rs 10 Per Share' -> 29.0
    - 'Distribution - Rs 1.55 Per Unit ...' -> 1.55
    """
    low = (text or "").lower()
    if not any(w in low for w in ("dividend", "distribution")):
        return None
    # Do not confuse face-value split text with cash dividends
    if "face value" in low and "dividend" not in low:
        return None
    # Strip component breakdown clauses ('consists of ...', 'comprising ...') so totals are not double-counted
    low = re.split(r"\b(?:consists\s+of|comprising|which\s+includes|includes)\b", low)[0]
    # Match Rs / Re / INR followed by amount and 'per share' / 'per equity' / 'per unit'
    matches = re.findall(
        r"(?:rs\.?|re\.?|inr|₹)\s*([0-9]+(?:\.[0-9]+)?)\s*/?-?\s*per\s+(?:equity\s+)?(?:share|unit)",
        low,
    )
    if not matches:
        # Fallback: 'dividend - rs 6/-' without 'per share'
        matches = re.findall(r"dividend[^0-9]{0,20}(?:rs\.?|re\.?|inr|₹)\s*([0-9]+(?:\.[0-9]+)?)", low)
    if not matches:
        return None
    total = 0.0
    for m in matches:
        try:
            v = float(m)
            if 0 < v < 10000:
                total += v
        except ValueError:
            pass
    return round(total, 4) if total > 0 else None


# Administrative / non-catalyst NSE announcement descriptions excluded from event studies (tracked in reconciliation!)
_NOISE_ANNOUNCEMENT_DESCS = frozenset({
    "loss of share certificates",
    "copy of newspaper publication",
    "newspaper publication",
    "address change",
    "certificate under sebi (depositories and participants) regulations, 2018",
    "trading window",
    "closure of trading window",
    "intimation of loss of share certificate",
    "duplicate share certificate",
    "statement of deviation(s) or variation(s)",
    "reconciliation of share capital audit report",
    "compliance certificate",
    "annual secretarial compliance report",
    "intimation under regulation 39(3)",
})


# Credit-rating agency issuer names that must NEVER self-trigger credit_rating_watch_review (Bug 1 Fix!)
_RATING_AGENCY_ISSUER_SYMBOLS = frozenset({"CRISIL", "ICRA", "CARERATING"})
_CREDIT_RATING_CONTEXT_MARKERS: tuple[str, ...] = (
    "credit rating",
    "rating agency",
    "credit watch",
    "rating watch",
    "rating upgrade",
    "rating downgrade",
    "rating outlook",
    "reaffirmed",
    "reaffirmation",
    "long-term rating",
    "short-term rating",
    "long term rating",
    "short term rating",
    "issuer rating",
    "ncd rating",
    "bank loan facilities",
    "bank facilities rating",
    "assigned rating",
    "rating assigned",
    "rating withdrawn",
    "withdrawal of rating",
)

_NON_NEWS_MARKET_SHOCK_CAT: dict[str, Any] = {
    "source_event_id": 0,
    "canonical_event_key": "observed_sector_index_move",
    "source_event_group": "Observed Market / Sector Index Price Shocks (Non-News)",
    "default_attention_tier": "TIER_2_OR_3_CONTEXT_DEPENDENT",
}

# Ordered deterministic rules across ALL 13 event groups -> (source_event_id, keywords, impact_direction, confidence)
# EVERY source_event_id below is verbatim-verified against stock_event_catalogue_412.csv (v3.2 Track C Audit).
_CLASSIFICATION_RULES: list[tuple[int, tuple[str, ...], str, float]] = [
    # Group 1: Financial results & earnings
    (22, ("auditor qualification", "qualified opinion", "adverse opinion"), "NEGATIVE", 0.95),
    (16, ("restatement of financial", "restated financial"), "NEGATIVE", 0.92),
    (19, ("profit warning", "lower than expected profit"), "NEGATIVE", 0.90),
    (18, ("revenue guidance revision", "revised revenue guidance", "guidance revision"), "MIXED", 0.86),
    (17, ("earnings guidance", "revenue guidance", "ebitda guidance", "financial guidance"), "NEUTRAL", 0.82),
    (5, ("monthly business update", "business update", "monthly sales", "monthly production", "operational update", "quarterly update"), "NEUTRAL", 0.88),
    (1, ("q1", "quarter ended june", "june 30", "30-jun", "30 jun"), "NEUTRAL", 0.94),
    (2, ("q2", "quarter ended september", "september 30", "30-sep", "30 sep", "half year ended sep"), "NEUTRAL", 0.94),
    (3, ("q3", "quarter ended december", "december 31", "31-dec", "31 dec", "nine months ended dec"), "NEUTRAL", 0.94),
    (4, ("q4", "annual financial result", "year ended march", "march 31", "31-mar", "31 mar"), "NEUTRAL", 0.94),
    (12, ("audited financial result",), "NEUTRAL", 0.90),
    (13, ("unaudited financial result", "financial result updates", "financial results", "integrated filing- financial"), "NEUTRAL", 0.88),
    # Group 2: Corporate actions
    (23, ("bonus issue", "issue of bonus", "bonus shares"), "POSITIVE", 0.95),
    (24, ("stock split", "sub-division", "subdivision", "face value split"), "POSITIVE", 0.95),
    (25, ("consolidation of shares", "share consolidation"), "NEUTRAL", 0.90),
    (28, ("special dividend",), "POSITIVE", 0.95),
    (27, ("interim dividend",), "POSITIVE", 0.95),
    (26, ("final dividend", "dividend"), "POSITIVE", 0.92),
    (29, ("buyback", "buy-back"), "POSITIVE", 0.95),
    (30, ("rights issue", "right issue"), "MIXED", 0.94),
    (32, ("qualified institutional placement", " qip", "(qip)"), "MIXED", 0.94),
    (31, ("preferential allotment", "preferential issue"), "MIXED", 0.92),
    (34, ("offer for sale", " ofs"), "NEGATIVE", 0.92),
    (40, ("esop exercise", "exercise of esop", "exercise of stock option", "allotment of shares under esop", "allotment under esop"), "NEUTRAL", 0.90),
    (39, ("esop", "esos", "esps", "employee stock option"), "NEUTRAL", 0.90),
    (41, ("capital reduction", "reduction of capital"), "MIXED", 0.90),
    (46, ("change in isin", "new isin"), "NEUTRAL", 0.92),
    # Group 3: M&A & restructuring
    (56, ("demerger", "de-merger"), "MIXED", 0.94),
    (57, ("spin-off", "spinoff"), "MIXED", 0.92),
    (48, ("amalgamation",), "MIXED", 0.92),
    (69, ("merger approval", "approval of merger", "sanctioned the scheme of merger"), "POSITIVE", 0.90),
    (70, ("merger completion", "completion of merger", "effective date of merger"), "NEUTRAL", 0.90),
    (47, ("merger",), "MIXED", 0.90),
    (68, ("termination of acquisition", "cancellation of acquisition", "withdrawal of acquisition"), "NEGATIVE", 0.92),
    (65, ("dissolution of joint venture", "termination of joint venture", "exit from joint venture"), "MIXED", 0.88),
    (64, ("joint venture", "jv agreement", "arrangements for strategic"), "POSITIVE", 0.88),
    (66, ("strategic partnership", "strategic alliance", "tie up", "tie-up"), "POSITIVE", 0.86),
    (62, ("slump sale",), "MIXED", 0.92),
    (61, ("business transfer agreement", "bta agreement"), "MIXED", 0.90),
    (63, ("asset sale", "sale of asset", "sale of property", "sale of land", "sale of plant"), "MIXED", 0.88),
    (54, ("sale of stake", "stake sale", "disposal of stake", "divestment of stake"), "MIXED", 0.88),
    (55, ("divestment", "disposal of subsidiary", "disposal of undertaking"), "MIXED", 0.88),
    (52, ("acquisition of subsidiary", "wholly owned subsidiary", "acquires 100%"), "MIXED", 0.88),
    (53, ("acquisition of stake", "stake acquisition", "equity stake in", "additional stake"), "MIXED", 0.88),
    (50, ("takeover",), "MIXED", 0.90),
    (49, ("acquisition", "acquires", "acquired"), "MIXED", 0.88),
    (60, ("scheme of arrangement",), "MIXED", 0.90),
    (59, ("incorporation of subsidiary", "incorporation of a", "new subsidiary", "corporate restructuring"), "NEUTRAL", 0.85),
    # Group 4: Meetings & entitlements
    (87, ("outcome of agm", "proceedings of agm", "summary of proceedings of annual general meeting"), "NEUTRAL", 0.92),
    (88, ("outcome of egm", "proceedings of egm", "summary of proceedings of extraordinary general meeting"), "NEUTRAL", 0.92),
    (79, ("annual general meeting", " agm"), "NEUTRAL", 0.92),
    (80, ("extraordinary general meeting", " egm"), "NEUTRAL", 0.92),
    (81, ("postal ballot",), "NEUTRAL", 0.92),
    (85, ("voting results", "scrutinizer"), "NEUTRAL", 0.92),
    (75, ("bonus record date", "record date for bonus"), "NEUTRAL", 0.92),
    (76, ("split record date", "record date for sub-division", "record date for stock split"), "NEUTRAL", 0.92),
    (77, ("rights record date", "record date for rights"), "NEUTRAL", 0.92),
    (78, ("buyback record date", "record date for buyback"), "NEUTRAL", 0.92),
    (71, ("record date",), "NEUTRAL", 0.90),
    (74, ("book closure",), "NEUTRAL", 0.90),
    (82, ("amendment to aoa", "amendment to moa", "alteration of memorandum", "alteration of articles", "shareholder resolution"), "NEUTRAL", 0.85),
    # Group 5: Fundraising & capital-raising
    (104, ("non-convertible debenture", "ncd", "debenture", "debt securities", "commercial paper", "bond issue"), "NEUTRAL", 0.90),
    (101, ("conversion of warrant", "warrant conversion"), "MIXED", 0.90),
    (100, ("warrant",), "MIXED", 0.88),
    (94, ("private placement",), "MIXED", 0.88),
    (106, ("increase in authorised capital", "increase in authorized capital", "authorised share capital"), "NEUTRAL", 0.88),
    (107, ("reduction of share capital", "share capital reduction"), "MIXED", 0.88),
    (110, ("cancellation of fund raising", "withdrawal of fund raising"), "NEGATIVE", 0.88),
    (109, ("allotment of securities", "allotment of equity", "completion of fund raising"), "NEUTRAL", 0.85),
    (108, ("fund raising", "raising of funds", "fundraising"), "MIXED", 0.85),
    # Group 6: Debt & Credit Ratings (NOTE: credit rating rules require explicit rating context — NEVER bare agency name!)
    (129, ("cirp", "corporate insolvency resolution"), "NEGATIVE", 0.96),
    (128, ("insolvency", "ibc proceedings", "insolvency petition"), "NEGATIVE", 0.94),
    (125, ("interest default", "default in payment of interest"), "NEGATIVE", 0.96),
    (124, ("defaults on payment", "loan default", "default in payment"), "NEGATIVE", 0.96),
    (130, ("resolution plan approv",), "POSITIVE", 0.92),
    (138, ("rating withdrawn", "withdrawal of rating", "withdrawal of credit rating"), "NEGATIVE", 0.92),
    (133, ("rating upgrade", "credit rating upgrade", "upgraded its rating", "upgraded the rating", "rating has been upgraded", "ratings upgraded"), "POSITIVE", 0.94),
    (134, ("rating downgrade", "credit rating downgrade", "downgraded its rating", "downgraded the rating", "rating has been downgraded", "ratings downgraded"), "NEGATIVE", 0.94),
    (135, ("outlook revised", "outlook changed", "credit rating- revision", "credit rating outlook", "revision in credit rating"), "MIXED", 0.90),
    (136, ("credit rating", "rating reaffirmed", "reaffirmation of rating", "rating watch", "credit watch", "bank facilities rating"), "NEUTRAL", 0.90),
    (115, ("debt repayment", "prepayment of debt", "repayment of loan", "redemption of debenture", "redemption of ncd", "full redemption"), "POSITIVE", 0.88),
    (117, ("refinancing of debt", "debt refinancing"), "NEUTRAL", 0.86),
    (123, ("giving guarantees", "corporate guarantee", "credit facility", "credit facilities", "sanction of credit"), "NEUTRAL", 0.84),
    # Group 7: Business operations & orders
    (142, ("defence order", "defense order", "ministry of defence", "indian army", "indian navy", "indian air force"), "POSITIVE", 0.93),
    (144, ("epc contract", "epc order", "epc project"), "POSITIVE", 0.92),
    (141, ("government contract", "psu order", "nhai", "railways order", "ntpc order", "bhel order"), "POSITIVE", 0.91),
    (143, ("infrastructure project", "highway project", "metro rail project", "road project"), "POSITIVE", 0.90),
    (145, ("international order", "overseas order", "foreign order"), "POSITIVE", 0.90),
    (146, ("export order", "export contract"), "POSITIVE", 0.90),
    (148, ("letter of award", " loa"), "POSITIVE", 0.92),
    (147, ("letter of intent", " loi"), "POSITIVE", 0.90),
    (149, ("memorandum of understanding", " mou"), "POSITIVE", 0.88),
    (154, ("order cancellation", "contract cancellation", "termination of contract"), "NEGATIVE", 0.93),
    (152, ("contract extension", "extension of contract"), "POSITIVE", 0.88),
    (153, ("contract renewal", "renewal of contract"), "POSITIVE", 0.88),
    (140, ("bagging/receiving of orders", "major contract", "order worth", "awarded contract", "work order", "awarding of order", "awarding of contract"), "POSITIVE", 0.92),
    (139, ("received order", "receipt of order", "new order", "purchase order", "letter of acceptance"), "POSITIVE", 0.91),
    (166, ("commencement of commercial production", "commercial operations", "commercial production"), "POSITIVE", 0.92),
    (165, ("commissioned", "commissioning of"), "POSITIVE", 0.91),
    (163, ("new plant", "new manufacturing facility", "greenfield plant", "greenfield facility"), "POSITIVE", 0.90),
    (167, ("capacity addition", "capacity expansion", "expansion of capacity", "brownfield"), "POSITIVE", 0.91),
    (173, ("maintenance shutdown", "planned shutdown", "scheduled shutdown"), "NEUTRAL", 0.88),
    (174, ("resumption of operations", "resumption of production", "resumed operations"), "POSITIVE", 0.90),
    (172, ("closure of operations", "shutdown", "plant closure", "strike", "fire incident", "disruption of operations"), "NEGATIVE", 0.92),
    (177, ("patent granted", "usfda", "anda approval", "drug approval", "eir received", "european patent"), "POSITIVE", 0.91),
    (158, ("new product launch", "launches", "product launch", "launch of"), "POSITIVE", 0.86),
    (160, ("adoption of new line", "new line(s) of business", "new business segment"), "POSITIVE", 0.86),
    (187, ("licensing agreement", "license agreement"), "POSITIVE", 0.86),
    (184, ("distribution agreement", "supply agreement"), "POSITIVE", 0.85),
    (150, ("agreements", "long-term agreement", "master service agreement", "power purchase agreement", "ppa signed"), "POSITIVE", 0.82),
    # Group 8: Management & Governance (exact 412 IDs!)
    (191, ("appointment of ceo", "ceo appointment", "chief executive officer appointed"), "NEUTRAL", 0.92),
    (192, ("resignation of ceo", "ceo resign", "cessation of ceo", "cessation of chief executive"), "NEGATIVE", 0.92),
    (194, ("appointment of managing director", "managing director appointed", "re-appointment of managing director"), "NEUTRAL", 0.91),
    (195, ("resignation of managing director", "cessation of managing director"), "NEGATIVE", 0.91),
    (196, ("appointment of cfo", "cfo appointment", "chief financial officer appointed"), "NEUTRAL", 0.92),
    (197, ("resignation of cfo", "cfo resign", "cessation of cfo", "cessation of chief financial officer"), "NEGATIVE", 0.92),
    (199, ("resignation of company secretary", "cessation of company secretary", "resignation of compliance officer"), "NEUTRAL", 0.89),
    (198, ("company secretary", "compliance officer"), "NEUTRAL", 0.88),
    (200, ("appointment of chairman", "chairman appointed", "appointment of chairperson"), "NEUTRAL", 0.90),
    (201, ("resignation of chairman", "cessation of chairman", "retirement of chairman"), "NEUTRAL", 0.90),
    (204, ("appointment of independent director", "re-appointment of independent director"), "NEUTRAL", 0.90),
    (205, ("resignation of independent director", "cessation of independent director", "completion of tenure of independent director"), "NEUTRAL", 0.88),
    (207, ("resignation of auditor", "auditor resign", "cessation of statutory auditor"), "NEGATIVE", 0.95),
    (206, ("change in auditors", "appointment of auditor", "appointment of statutory auditor", "appointment of secretarial auditor"), "NEUTRAL", 0.90),
    (218, ("whistleblower", "whistle blower", "vigil mechanism complaint"), "NEGATIVE", 0.92),
    (219, ("internal investigation", "forensic audit"), "NEGATIVE", 0.92),
    (216, ("related party transaction",), "NEUTRAL", 0.88),
    (211, ("senior management", "smp"), "NEUTRAL", 0.86),
    (210, ("key managerial personnel", "key management personnel", "kmp", "demise", "sad demise"), "NEUTRAL", 0.86),
    (203, ("cessation", "resignation of director", "resignation"), "NEGATIVE", 0.86),
    (202, ("change in director", "change in management", "appointment of director", "appointment"), "NEUTRAL", 0.84),
    # Group 9: Ownership (Bug 4 Fix: 232/233 STRICTLY for Reg 31A Reclassification!)
    (229, ("pledge invocation", "invocation of pledge"), "NEGATIVE", 0.95),
    (227, ("pledge creation", "creation of pledge"), "NEGATIVE", 0.93),
    (228, ("pledge release", "release of pledge", "revocation of pledge"), "POSITIVE", 0.93),
    (232, ("reclassification of promoter", "promoter reclassification", "regulation 31a", "reg 31a", "re-classification of promoter"), "NEUTRAL", 0.94),
    (233, ("reclassification of promoter group", "promoter group reclassification"), "NEUTRAL", 0.94),
    (225, ("promoter open market purchase", "promoter market purchase"), "POSITIVE", 0.94),
    (226, ("promoter open market sale", "promoter market sale"), "NEGATIVE", 0.94),
    (223, ("promoter buying", "promoter acquisition", "promoter purchase", "promoter shareholding increase"), "POSITIVE", 0.92),
    (224, ("promoter selling", "promoter disposal", "promoter sale", "promoter shareholding decrease"), "NEGATIVE", 0.92),
    (234, ("insider buying", "insider purchase"), "POSITIVE", 0.90),
    (235, ("insider selling", "insider sale"), "NEGATIVE", 0.90),
    (243, ("block deal",), "NEUTRAL", 0.94),
    (244, ("bulk deal",), "NEUTRAL", 0.94),
    (251, ("completion of open offer", "open offer completion"), "NEUTRAL", 0.92),
    (249, ("open offer",), "POSITIVE", 0.94),
    (246, ("sebi takeover regulations", "substantial acquisition"), "NEUTRAL", 0.88),
    # Group 10: Legal & Regulatory (Bug 3 Fix: 270 STRICTLY Supreme Court / Apex Court ONLY!)
    (253, ("sebi investigation",), "NEGATIVE", 0.95),
    (255, ("sebi penalty", "penalty by sebi", "sebi imposes penalty", "penalty levied by sebi"), "NEGATIVE", 0.95),
    (254, ("sebi show cause", "sebi notice", "notice from sebi", "advisory letter from sebi", "warning letter from sebi"), "NEGATIVE", 0.93),
    (256, ("sebi order", "order passed by sebi", "adjudication order by sebi"), "NEGATIVE", 0.93),
    (257, ("rbi penalty", "rbi restriction", "rbi action", "monetary penalty by rbi", "penalty imposed by rbi", "reserve bank of india has imposed"), "NEGATIVE", 0.95),
    (258, ("rbi approval", "approval from rbi", "approval from reserve bank"), "POSITIVE", 0.93),
    (264, ("enforcement directorate", "directorate of enforcement"), "NEGATIVE", 0.95),
    (265, ("central bureau of investigation",), "NEGATIVE", 0.95),
    (267, ("cci approval", "competition commission of india has approved", "approval from competition commission"), "POSITIVE", 0.93),
    (266, ("cci investigation", "cci penalty", "competition commission"), "NEGATIVE", 0.92),
    (260, ("income tax search", "income tax survey", "search and seizure", "income tax department conducted search"), "NEGATIVE", 0.94),
    (261, ("income tax", "assessment order", "u/s 143", "u/s 270a", "tax demand", "direct tax", "cit(a)", "itat"), "NEGATIVE", 0.90),
    (263, ("gst penalty", "penalty under cgst", "penalty under gst", "gst demand", "cgst", "sgst", "igst", "goods and services tax"), "NEGATIVE", 0.90),
    (262, ("gst notice", "customs duty", "excise duty", "service tax", "vat demand"), "NEGATIVE", 0.88),
    (270, ("supreme court", "apex court", "hon'ble supreme court"), "MIXED", 0.95),
    (271, ("high court", "hon'ble high court"), "MIXED", 0.93),
    (274, ("nclat",), "NEUTRAL", 0.92),
    (273, ("nclt reject", "nclt dismiss"), "NEGATIVE", 0.92),
    (272, ("nclt",), "NEUTRAL", 0.90),
    (275, ("arbitration", "arbitral award", "arbitral tribunal"), "MIXED", 0.90),
    (276, ("settlement of litigation", "settlement agreement", "out of court settlement", "litigation settlement", "consent order"), "NEUTRAL", 0.88),
    (281, ("cancellation of license", "revocation of license", "surrender of license", "withdrawal of license"), "NEGATIVE", 0.90),
    (280, ("suspension of license", "license suspended"), "NEGATIVE", 0.90),
    (279, ("grant of license", "granting of license", "received license", "key licenses", "regulatory approvals"), "POSITIVE", 0.88),
    (282, ("environmental clearance",), "POSITIVE", 0.90),
    (283, ("environmental violation", "pollution control board", "ngtb", "national green tribunal"), "NEGATIVE", 0.90),
    (293, ("cybersecurity", "cyber attack", "ransomware", "cyber incident"), "NEGATIVE", 0.93),
    (294, ("data breach",), "NEGATIVE", 0.93),
    (292, ("fraud", "embezzlement", "misappropriation"), "NEGATIVE", 0.94),
    (268, ("pendency of litigation", "litigation(s)/dispute(s)", "writ petition", "lawsuit", "suit filed", "litigation"), "NEGATIVE", 0.85),
    (269, ("court order", "court judgement", "court judgment", "tribunal order", "cestat"), "MIXED", 0.85),
    (286, ("action(s) taken or orders passed", "action(s) initiated or orders passed", "delay/default in the payment of fines", "imposition of fine", "show cause notice", "penalty", "regulatory authority"), "NEGATIVE", 0.80),
    # Group 11: IR & Communications (Bonus fix: removed 316 analyst_recommendation_change pollution!)
    (296, ("outcome of board meeting",), "NEUTRAL", 0.92),
    (295, ("board meeting", "prior intimation"), "NEUTRAL", 0.92),
    (305, ("corporate presentation",), "NEUTRAL", 0.92),
    (304, ("investor presentation",), "NEUTRAL", 0.92),
    (306, ("investor day", "analyst day", "capital markets day"), "NEUTRAL", 0.92),
    (303, ("transcript",), "NEUTRAL", 0.90),
    (302, ("earnings call", "con. call", "conference call", "audio recording"), "NEUTRAL", 0.90),
    (301, ("institutional investor",), "NEUTRAL", 0.92),
    (299, ("analyst meet", "analysts/", "analysts meet"), "NEUTRAL", 0.92),
    (300, ("investor meet",), "NEUTRAL", 0.92),
    (308, ("sustainability report", "brsr", "business responsibility and sustainability", "esg report"), "NEUTRAL", 0.92),
    (307, ("annual report",), "NEUTRAL", 0.90),
    (313, ("shareholding pattern",), "NEUTRAL", 0.90),
    (315, ("corporate governance report", "regulation 27(2)", "reg 27(2)"), "NEUTRAL", 0.90),
    (309, ("corrigendum", "clarification", "disclosure of material issue", "press release", "media release", "updates"), "NEUTRAL", 0.72),
    # Group 13: Exchange & Market structure
    (390, ("f&o ban", "mwpl ban", "futures and options ban"), "NEGATIVE", 0.96),
    (396, ("additional surveillance", "asm stage", "asm framework"), "NEGATIVE", 0.94),
    (397, ("graded surveillance", "gsm stage"), "NEGATIVE", 0.94),
    (398, ("trade-to-trade", "esm surveillance"), "NEGATIVE", 0.92),
    (393, ("price band",), "NEUTRAL", 0.90),
    (401, ("delisting",), "MIXED", 0.93),
    (410, ("spurt in volume", "volume spurt", "sudden delivery"), "NEUTRAL", 0.88),
]


def _strip_issuer_tokens(text: str, symbol: str | None, company_name: str | None) -> str:
    """Remove issuer's own symbol / company name tokens so e.g. 'CRISIL Limited' never triggers credit-rating rules."""
    out = text
    tokens: list[str] = []
    if company_name:
        cn = company_name.strip().lower()
        if len(cn) >= 4:
            tokens.append(cn)
        # Also strip first significant word if it's a known rating agency (CRISIL / ICRA / CARE)
        first_w = re.split(r"[\s\-]+", cn)[0] if cn else ""
        if first_w in {"crisil", "icra"}:
            tokens.append(first_w)
    if symbol:
        su = symbol.strip().lower()
        if su in {"crisil", "icra", "carerating"}:
            tokens.append(su)
    for tok in tokens:
        out = re.sub(rf"\b{re.escape(tok)}\b", " ", out)
    return out


def classify_event_to_412_detailed(
    *,
    source_code: str,
    raw_category: str,
    headline: str,
    body: str = "",
    financial_period_hint: str | None = None,
    symbol: str | None = None,
    company_name: str | None = None,
) -> tuple[int, str, str, float, str, str]:
    """Deterministically map filing/action/deal/rating/insider/surveillance item to:
    (source_event_id, direction, status, confidence, event_nature, classification_rule_code).

    v3.2 Track C guarantees:
    - Bug 1: Issuer name stripped + explicit credit-rating context required (CRISIL Limited announcements never misfire).
    - Bug 2: Local sector/index moves return source_event_id=0 + event_nature='MARKET_PRICE_SHOCK' (never global_supply_chain_disruption).
    - Bug 3: source_event_id=270 (supreme_court_judgement) strictly restricted to explicit Supreme Court / Apex Court mentions.
    - Bug 4: SAST Reg 29 & SEBI PIT promoter acquisitions/sales map to 223/225 & 224/226; 232/233 reserved strictly for Reg 31A reclassification.
    """
    text = f"{raw_category} {headline} {body}".lower()
    src_u = source_code.upper()
    sym_u = (symbol or "").strip().upper()

    if src_u == "NSE_FINANCIAL_RESULTS_OFFICIAL":
        fp = (financial_period_hint or text).lower()
        if "q1" in fp or "jun" in fp:
            return 1, "NEUTRAL", "ANNOUNCED", 0.98, "NEWS_OR_FILING_EVENT", "V32_FIN_RES_Q1"
        if "q2" in fp or "sep" in fp:
            return 2, "NEUTRAL", "ANNOUNCED", 0.98, "NEWS_OR_FILING_EVENT", "V32_FIN_RES_Q2"
        if "q3" in fp or "dec" in fp:
            return 3, "NEUTRAL", "ANNOUNCED", 0.98, "NEWS_OR_FILING_EVENT", "V32_FIN_RES_Q3"
        if "q4" in fp or "mar" in fp or "annual" in fp or "fy" in fp:
            return 4, "NEUTRAL", "ANNOUNCED", 0.98, "NEWS_OR_FILING_EVENT", "V32_FIN_RES_Q4"
        return 13, "NEUTRAL", "ANNOUNCED", 0.92, "NEWS_OR_FILING_EVENT", "V32_FIN_RES_UNAUDITED"

    if src_u == "NSE_CORPORATE_ACTIONS_OFFICIAL":
        if "bonus" in text:
            return 23, "POSITIVE", "APPROVED", 0.98, "NEWS_OR_FILING_EVENT", "V32_CA_BONUS"
        if "split" in text or "sub-div" in text or "face value" in text:
            return 24, "POSITIVE", "APPROVED", 0.98, "NEWS_OR_FILING_EVENT", "V32_CA_SPLIT"
        if "buyback" in text or "buy-back" in text:
            return 29, "POSITIVE", "APPROVED", 0.98, "NEWS_OR_FILING_EVENT", "V32_CA_BUYBACK"
        if "rights" in text or "right" in text:
            return 30, "MIXED", "APPROVED", 0.98, "NEWS_OR_FILING_EVENT", "V32_CA_RIGHTS"
        if "demerger" in text or "spin" in text or "arrangement" in text:
            return 56, "MIXED", "APPROVED", 0.96, "NEWS_OR_FILING_EVENT", "V32_CA_DEMERGER"
        if "special dividend" in text:
            return 28, "POSITIVE", "APPROVED", 0.98, "NEWS_OR_FILING_EVENT", "V32_CA_SPEC_DIV"
        if "interim dividend" in text:
            return 27, "POSITIVE", "APPROVED", 0.98, "NEWS_OR_FILING_EVENT", "V32_CA_INT_DIV"
        if "dividend" in text or "distribution" in text:
            return 26, "POSITIVE", "APPROVED", 0.96, "NEWS_OR_FILING_EVENT", "V32_CA_FINAL_DIV"
        if "agm" in text or "annual general" in text:
            return 79, "NEUTRAL", "ANNOUNCED", 0.95, "NEWS_OR_FILING_EVENT", "V32_CA_AGM"
        if "egm" in text:
            return 80, "NEUTRAL", "ANNOUNCED", 0.95, "NEWS_OR_FILING_EVENT", "V32_CA_EGM"
        return 71, "NEUTRAL", "ANNOUNCED", 0.85, "NEWS_OR_FILING_EVENT", "V32_CA_RECORD_DATE"

    if src_u == "NSE_CREDIT_RATINGS_OFFICIAL":
        if "default" in text and "rating" in text:
            return 137, "NEGATIVE", "ANNOUNCED", 0.96, "NEWS_OR_FILING_EVENT", "V32_CR_DEFAULT"
        if "withdraw" in text or "suspend" in text:
            return 138, "NEGATIVE", "ANNOUNCED", 0.95, "NEWS_OR_FILING_EVENT", "V32_CR_WITHDRAWN"
        if "upgrade" in text:
            return 133, "POSITIVE", "ANNOUNCED", 0.97, "NEWS_OR_FILING_EVENT", "V32_CR_UPGRADE"
        if "downgrade" in text:
            return 134, "NEGATIVE", "ANNOUNCED", 0.97, "NEWS_OR_FILING_EVENT", "V32_CR_DOWNGRADE"
        if "outlook" in text or "revision" in text:
            return 135, "MIXED", "ANNOUNCED", 0.95, "NEWS_OR_FILING_EVENT", "V32_CR_OUTLOOK"
        return 136, "NEUTRAL", "ANNOUNCED", 0.95, "NEWS_OR_FILING_EVENT", "V32_CR_WATCH_REAFFIRM"

    if src_u == "NSE_INSIDER_PIT_OFFICIAL":
        if "invoke" in text or "invocation" in text:
            return 229, "NEGATIVE", "COMPLETED", 0.97, "NEWS_OR_FILING_EVENT", "V32_PIT_PLEDGE_INVOKE"
        if "revoke" in text or "revocation" in text or "release" in text:
            return 228, "POSITIVE", "COMPLETED", 0.97, "NEWS_OR_FILING_EVENT", "V32_PIT_PLEDGE_RELEASE"
        if "pledge" in text:
            return 227, "NEGATIVE", "COMPLETED", 0.96, "NEWS_OR_FILING_EVENT", "V32_PIT_PLEDGE_CREATE"
        is_prom = "promoter" in text
        is_sell = any(w in text for w in ("sell", "sale", "disposal"))
        is_open_mkt = "market purchase" in text or "market sale" in text or "open market" in text
        if is_prom:
            if is_sell:
                return (
                    (226 if is_open_mkt else 224),
                    "NEGATIVE",
                    "COMPLETED",
                    0.97,
                    "NEWS_OR_FILING_EVENT",
                    "V32_PIT_PROMOTER_OPEN_SALE" if is_open_mkt else "V32_PIT_PROMOTER_DEC",
                )
            return (
                (225 if is_open_mkt else 223),
                "POSITIVE",
                "COMPLETED",
                0.97,
                "NEWS_OR_FILING_EVENT",
                "V32_PIT_PROMOTER_OPEN_BUY" if is_open_mkt else "V32_PIT_PROMOTER_INC",
            )
        is_dir = "director" in text
        if is_dir:
            return (
                (237 if is_sell else 236),
                ("NEGATIVE" if is_sell else "POSITIVE"),
                "COMPLETED",
                0.96,
                "NEWS_OR_FILING_EVENT",
                "V32_PIT_DIRECTOR_SALE" if is_sell else "V32_PIT_DIRECTOR_BUY",
            )
        if not is_sell and ("employee" in text or "esop" in text):
            return 238, "POSITIVE", "COMPLETED", 0.94, "NEWS_OR_FILING_EVENT", "V32_PIT_EMPLOYEE_BUY"
        return (
            (235 if is_sell else 234),
            ("NEGATIVE" if is_sell else "POSITIVE"),
            "COMPLETED",
            0.96,
            "NEWS_OR_FILING_EVENT",
            "V32_PIT_INSIDER_SELL" if is_sell else "V32_PIT_INSIDER_BUY",
        )

    if src_u == "NSE_SAST_REG29_OFFICIAL":
        is_prom = "promoter" in text
        is_sell = "sale" in text or "disposal" in text
        is_open_mkt = "open market" in text or "market purchase" in text or "market sale" in text
        if is_prom:
            if is_sell:
                return (
                    (226 if is_open_mkt else 224),
                    "NEGATIVE",
                    "COMPLETED",
                    0.96,
                    "NEWS_OR_FILING_EVENT",
                    "V32_SAST_PROMOTER_SALE" if is_open_mkt else "V32_SAST_PROMOTER_DEC",
                )
            return (
                (225 if is_open_mkt else 223),
                "POSITIVE",
                "COMPLETED",
                0.96,
                "NEWS_OR_FILING_EVENT",
                "V32_SAST_PROMOTER_BUY" if is_open_mkt else "V32_SAST_PROMOTER_INC",
            )
        # Non-promoter substantial holder: distinguish MF, Insurance, FPI/FII, DII, Large Shareholder Entry/Exit
        dir_s = "NEGATIVE" if is_sell else "POSITIVE"
        if "mutual fund" in text:
            return 241, dir_s, "COMPLETED", 0.95, "NEWS_OR_FILING_EVENT", "V32_SAST_MUTUAL_FUND"
        if "insurance" in text or "life insurance corporation" in text:
            return 242, dir_s, "COMPLETED", 0.95, "NEWS_OR_FILING_EVENT", "V32_SAST_INSURANCE"
        if any(
            k in text
            for k in (
                "fpi", "fii", "foreign", "singapore", "hong kong", "mauritius", "llc", "plc",
                "europe", "global", "fidelity", "vanguard", "blackrock", "morgan stanley",
                "goldman", "norges", "ubs", "jpmorgan", "citigroup", "hsbc", "bnp", "cayman",
            )
        ):
            return 239, dir_s, "COMPLETED", 0.92, "NEWS_OR_FILING_EVENT", "V32_SAST_FII_FPI"
        if any(
            k in text
            for k in (
                "asset management", "amc", "trustee", "bank", "ventures", "aif", "uti ",
                "sbi ", "hdfc ", "icici ", "kotak ", "nippon ", "axis ", "birla ", "dsp ", "mirae ",
            )
        ):
            return 240, dir_s, "COMPLETED", 0.92, "NEWS_OR_FILING_EVENT", "V32_SAST_DII"
        return (
            (245 if is_sell else 246),
            dir_s,
            "COMPLETED",
            0.90,
            "NEWS_OR_FILING_EVENT",
            "V32_SAST_LARGE_EXIT" if is_sell else "V32_SAST_LARGE_ENTRY",
        )

    if src_u in {"NSE_BULK_BLOCK_DEALS", "NSE_BULK_DEAL"}:
        is_blk = "block" in text
        return (
            (409 if is_blk else 408),
            "NEUTRAL",
            "COMPLETED",
            0.98,
            "EXCHANGE_STRUCTURE_ACTION",
            "V32_EXCH_BLOCK_DEAL" if is_blk else "V32_EXCH_BULK_DEAL",
        )

    if src_u == "NSE_MWPL_BAN_LIST":
        return 390, "NEGATIVE", "COMPLETED", 0.98, "EXCHANGE_STRUCTURE_ACTION", "V32_EXCH_MWPL_BAN"

    if src_u == "NSE_SURVEILLANCE_LOCAL":
        if "gsm" in text:
            return 397, "NEGATIVE", "COMPLETED", 0.96, "EXCHANGE_STRUCTURE_ACTION", "V32_EXCH_GSM"
        if "asm" in text:
            return 396, "NEGATIVE", "COMPLETED", 0.96, "EXCHANGE_STRUCTURE_ACTION", "V32_EXCH_ASM"
        if "esm" in text or "trade-to-trade" in text:
            return 398, "NEGATIVE", "COMPLETED", 0.95, "EXCHANGE_STRUCTURE_ACTION", "V32_EXCH_T2T_ESM"
        return 393, "NEUTRAL", "COMPLETED", 0.92, "EXCHANGE_STRUCTURE_ACTION", "V32_EXCH_PRICE_BAND"

    if src_u == "NSE_MACRO_SECTOR_SHOCKS_LOCAL":
        # Bug 2 Fix: Observed market/sector index price moves are NEVER causal macro news (not 360 or 350!)
        dr = "POSITIVE" if "+" in text else "NEGATIVE"
        return 0, dr, "COMPLETED", 0.98, "MARKET_PRICE_SHOCK", "V32_MARKET_PRICE_SHOCK_SEPARATED"

    # Strip issuer's own name/symbol before text classification (prevents CRISIL Limited self-triggering!)
    match_text = _strip_issuer_tokens(text, symbol, company_name)
    has_cr_context = any(m in match_text for m in _CREDIT_RATING_CONTEXT_MARKERS)

    for sid, keywords, direction, conf in _CLASSIFICATION_RULES:
        # Credit-rating rules (133..138) STRICTLY require explicit credit-rating context (never bare issuer/agency name)
        if sid in {133, 134, 135, 136, 137, 138} and not has_cr_context:
            continue
        # For rating agency issuers (CRISIL/ICRA/CARERATING), require explicit own-debt rating wording
        if sid in {133, 134, 135, 136, 137, 138} and sym_u in _RATING_AGENCY_ISSUER_SYMBOLS:
            if not any(w in match_text for w in ("credit rating", "rating reaffirmed", "rating upgrade", "rating downgrade", "rating watch")):
                continue
        if any(k in match_text for k in keywords):
            ev_status = "ANNOUNCED"
            if any(w in match_text for w in ("cancelled", "withdrawn", "terminated")):
                ev_status = "CANCELLED"
            elif any(w in match_text for w in ("completed", "allotted", "commissioned")):
                ev_status = "COMPLETED"
            elif any(w in match_text for w in ("approved", "sanctioned", "granted")):
                ev_status = "APPROVED"
            elif any(w in match_text for w in ("proposed", "to consider", "intimation")):
                ev_status = "PROPOSED"
            nature = "EXCHANGE_STRUCTURE_ACTION" if sid >= 376 else "NEWS_OR_FILING_EVENT"
            return sid, direction, ev_status, conf, nature, f"V32_RULE_{sid:03d}"

    return 309, "NEUTRAL", "ANNOUNCED", 0.65, "NEWS_OR_FILING_EVENT", "V32_FALLBACK_309"


def classify_event_to_412(
    *,
    source_code: str,
    raw_category: str,
    headline: str,
    body: str = "",
    financial_period_hint: str | None = None,
    symbol: str | None = None,
    company_name: str | None = None,
) -> tuple[int, str, str, float]:
    """Backward-compatible 4-tuple wrapper around v3.2 `classify_event_to_412_detailed`."""
    sid, direction, ev_status, conf, _nature, _rule = classify_event_to_412_detailed(
        source_code=source_code,
        raw_category=raw_category,
        headline=headline,
        body=body,
        financial_period_hint=financial_period_hint,
        symbol=symbol,
        company_name=company_name,
    )
    return sid, direction, ev_status, conf


def _extract_inr_amount(text: str) -> tuple[float | None, str | None]:
    m = re.search(r"(?:rs\.?|inr|₹)\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(crore|cr|lakh|million|billion)?", text, re.I)
    if not m:
        return None, None
    try:
        val = float(m.group(1).replace(",", ""))
        unit = (m.group(2) or "INR").upper()
        return round(val, 2), unit
    except ValueError:
        return None, None


class _ReconciliationTracker:
    """Exact per-source auditable event ingestion & deduplication ledger."""

    def __init__(self) -> None:
        self.sources: dict[str, dict[str, int]] = {}

    def bucket(self, source_code: str) -> dict[str, int]:
        if source_code not in self.sources:
            self.sources[source_code] = {
                "raw_rows_received": 0,
                "out_of_universe_skipped": 0,
                "noise_filtered": 0,
                "rejected_invalid": 0,
                "duplicate_docs_suppressed": 0,
                "merged_into_existing_canonical": 0,
                "conflicting_source_dates_flagged": 0,
                "canonical_events_created": 0,
                "source_docs_persisted": 0,
            }
        return self.sources[source_code]

    def summary(self) -> dict[str, Any]:
        totals = {
            "raw_rows_received": sum(b["raw_rows_received"] for b in self.sources.values()),
            "out_of_universe_skipped": sum(b["out_of_universe_skipped"] for b in self.sources.values()),
            "noise_filtered": sum(b["noise_filtered"] for b in self.sources.values()),
            "rejected_invalid": sum(b["rejected_invalid"] for b in self.sources.values()),
            "duplicate_docs_suppressed": sum(b["duplicate_docs_suppressed"] for b in self.sources.values()),
            "merged_into_existing_canonical": sum(b["merged_into_existing_canonical"] for b in self.sources.values()),
            "conflicting_source_dates_flagged": sum(b["conflicting_source_dates_flagged"] for b in self.sources.values()),
            "canonical_events_created": sum(b["canonical_events_created"] for b in self.sources.values()),
            "source_docs_persisted": sum(b["source_docs_persisted"] for b in self.sources.values()),
        }
        return {"totals": totals, "by_source": self.sources}


def _upsert_normalized_event(
    session: Session,
    *,
    tracker: _ReconciliationTracker,
    existing_by_dedupe: dict[str, StockEventRecord],
    existing_docs: set[tuple[str, str, int]],
    inst_by_sym: dict[str, NseSwingInstrument],
    symbol: str,
    source_code: str,
    source_external_id: str,
    source_event_id: int,
    headline: str,
    announcement_timestamp: datetime | None,
    announcement_date: date,
    event_anchor_type: str = "ANNOUNCEMENT",
    as_of_cutoff: date = date(2026, 12, 4),
    impact_direction: str = "UNKNOWN",
    event_status: str = "ANNOUNCED",
    classification_confidence: float = 0.85,
    exposure_relation: str = "DIRECT_ISSUER",
    source_url: str | None = None,
    attachment_url: str | None = None,
    raw_excerpt: str | None = None,
    board_meeting_date: date | None = None,
    ex_date: date | None = None,
    record_date: date | None = None,
    book_closure_date: date | None = None,
    financial_period: str | None = None,
    accounting_basis: str | None = None,
    cash_dividend_per_share: float | None = None,
    extracted_facts: dict[str, Any] | None = None,
    event_nature: str | None = None,
    classification_rule_code: str | None = None,
) -> tuple[StockEventRecord, bool]:
    b = tracker.bucket(source_code)
    cat_map = _get_event_cat()
    if source_event_id == 0:
        cat = _NON_NEWS_MARKET_SHOCK_CAT
    else:
        cat = cat_map.get(source_event_id) or cat_map[309]
    resolved_nature = event_nature or (
        "MARKET_PRICE_SHOCK"
        if source_event_id == 0 or source_code.upper() == "NSE_MACRO_SECTOR_SHOCKS_LOCAL"
        else ("EXCHANGE_STRUCTURE_ACTION" if source_event_id >= 376 else "NEWS_OR_FILING_EVENT")
    )
    sym_u = symbol.strip().upper()
    inst = inst_by_sym.get(sym_u)

    anchor_date = (
        ex_date if (event_anchor_type == "EX_DATE" and ex_date is not None)
        else (board_meeting_date if (event_anchor_type == "BOARD_MEETING_SCHEDULED" and board_meeting_date is not None) else announcement_date)
    )
    t0_date, t0_rule, timing_prec = align_event_to_t0(
        announcement_timestamp=announcement_timestamp if event_anchor_type == "ANNOUNCEMENT" else None,
        announcement_date=anchor_date,
        event_anchor_type=event_anchor_type,
    )
    is_forward = t0_date > as_of_cutoff
    if is_forward:
        timing_prec = "FORWARD_UPCOMING"

    anchor_extra = financial_period or (ex_date.isoformat() if ex_date else "") or event_anchor_type
    dedupe_raw = f"{sym_u}|{cat['canonical_event_key']}|{t0_date.isoformat()}|{anchor_extra}"
    dedupe_key = hashlib.sha256(dedupe_raw.encode("utf-8")).hexdigest()[:40]
    cluster_id = f"cl_{dedupe_key[:16]}"

    amt, unit = _extract_inr_amount(f"{headline} {raw_excerpt or ''}")
    rec = existing_by_dedupe.get(dedupe_key)
    created = False
    if rec is None:
        rec = StockEventRecord(
            event_id=uuid4().hex,
            dedupe_key=dedupe_key,
            instrument_id=inst.id if inst else None,
            symbol=sym_u,
            isin=inst.isin if inst else None,
            company_name=inst.company_name if inst else None,
            source_event_id=cat["source_event_id"],
            canonical_event_key=cat["canonical_event_key"],
            source_event_group=cat["source_event_group"],
            attention_tier=cat["default_attention_tier"],
            headline=headline[:600],
            announcement_timestamp=announcement_timestamp,
            announcement_date=announcement_date,
            reaction_session_date=t0_date,
            t0_alignment_rule=t0_rule,
            event_date=ex_date or board_meeting_date or announcement_date,
            board_meeting_date=board_meeting_date,
            ex_date=ex_date,
            record_date=record_date,
            book_closure_date=book_closure_date,
            financial_period=financial_period,
            accounting_basis=accounting_basis,
            surprise_status="SURPRISE_NOT_EVALUABLE",
            materiality_status="UNKNOWN",
            amount_value=amt,
            amount_unit=unit,
            event_status=event_status,
            impact_direction=impact_direction,
            exposure_relation=exposure_relation,
            cluster_id=cluster_id,
            overlap_flag=False,
            source_code=source_code,
            primary_source_url=source_url,
            extracted_facts_json=json.dumps(extracted_facts or {}, default=str),
            event_anchor_type=event_anchor_type,
            timing_precision=timing_prec,
            classification_confidence=round(float(classification_confidence), 3),
            cash_dividend_per_share=cash_dividend_per_share,
            proxy_surprise_tier="INSUFFICIENT_FINANCIALS" if cat["source_event_group"].startswith("Financial results") else "NOT_APPLICABLE",
            is_forward_upcoming=is_forward,
            event_nature=resolved_nature,
            classification_rule_code=classification_rule_code,
        )
        session.add(rec)
        existing_by_dedupe[dedupe_key] = rec
        b["canonical_events_created"] += 1
        created = True
    else:
        b["merged_into_existing_canonical"] += 1
        if rec.announcement_date != announcement_date:
            b["conflicting_source_dates_flagged"] += 1
        # Upgrade metadata if new record carries richer fields (e.g. exact timestamp or cash dividend)
        if rec.cash_dividend_per_share is None and cash_dividend_per_share is not None:
            rec.cash_dividend_per_share = cash_dividend_per_share
        if rec.announcement_timestamp is None and announcement_timestamp is not None:
            rec.announcement_timestamp = announcement_timestamp
            rec.timing_precision = timing_prec
        if is_forward:
            rec.is_forward_upcoming = True

    doc_key = (source_code, source_external_id[:150], 1)
    if doc_key not in existing_docs:
        chk = hashlib.sha256(f"{source_code}|{source_external_id}|{headline}|{source_url}".encode("utf-8")).hexdigest()[:32]
        session.add(
            StockEventSourceDocument(
                event_id=rec.event_id,
                source_code=source_code,
                source_external_id=source_external_id[:150],
                revision_number=1,
                publisher="NSE India Official",
                source_tier="A1",
                license_status="PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH",
                source_url=source_url,
                attachment_url=attachment_url,
                published_at=announcement_timestamp,
                checksum=chk,
                raw_excerpt=(raw_excerpt or headline)[:1200],
            )
        )
        existing_docs.add(doc_key)
        b["source_docs_persisted"] += 1
    else:
        b["duplicate_docs_suppressed"] += 1
    return rec, created


def _quarter_chunks(start_d: date, end_d: date, step_days: int = 90) -> list[tuple[date, date]]:
    chunks: list[tuple[date, date]] = []
    cur = start_d
    while cur <= end_d:
        nxt = min(end_d, cur + timedelta(days=step_days - 1))
        chunks.append((cur, nxt))
        cur = nxt + timedelta(days=1)
    return chunks


def enrich_financial_results_proxy_surprise(
    session: Session,
    *,
    symbols: list[str] | None = None,
    max_workers: int = 8,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Fetch official NSE `results-comparision` XBRL financials to compute YoY/QoQ PAT & Revenue Proxy Surprise.

    HONESTY RULE: Consensus estimates remain SURPRISE_NOT_EVALUABLE. This computes a strictly factual
    fundamental growth & acceleration proxy (YoY PAT %, QoQ PAT %, YoY Revenue %) from official NSE filings!
    """
    q = select(StockEventRecord).where(
        StockEventRecord.canonical_event_key.in_([
            "quarterly_results_q1",
            "quarterly_results_q2",
            "quarterly_results_q3",
            "annual_results_q4_fy",
            "audited_financial_results",
            "unaudited_financial_results",
        ])
    )
    if symbols:
        q = q.where(StockEventRecord.symbol.in_([s.upper() for s in symbols]))
    res_events = session.scalars(q).all()
    if not res_events:
        return {"symbols_queried": 0, "symbols_succeeded": 0, "events_enriched": 0}

    by_sym: dict[str, list[StockEventRecord]] = {}
    for ev in res_events:
        by_sym.setdefault(ev.symbol.upper(), []).append(ev)

    sym_list = sorted(by_sym.keys())

    def _to_float(val: Any) -> float | None:
        if val is None or str(val).strip() in {"", "-", "null"}:
            return None
        try:
            return float(str(val).replace(",", ""))
        except ValueError:
            return None

    def _fetch_one(sym: str) -> tuple[str, list[dict[str, Any]]]:
        try:
            with httpx.Client(timeout=timeout, headers=_NSE_API_HEADERS, follow_redirects=True) as c:
                r = c.get(f"https://www.nseindia.com/api/results-comparision?symbol={sym}")
                if r.status_code != 200:
                    return sym, []
                js = r.json()
                rows = js.get("resCmpData") if isinstance(js, dict) else []
                return sym, (rows if isinstance(rows, list) else [])
        except Exception:
            return sym, []

    fetched: dict[str, list[dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(_fetch_one, s): s for s in sym_list}
        for fut in as_completed(futs):
            sym_r, rows_r = fut.result()
            if rows_r:
                fetched[sym_r] = rows_r

    enriched = 0
    tier_counts: dict[str, int] = {}
    for sym, rows in fetched.items():
        # Parse quarters sorted ascending by re_to_dt
        parsed: list[dict[str, Any]] = []
        for r in rows:
            to_d = _parse_nse_date(r.get("re_to_dt"))
            if to_d is None:
                continue
            cr_d = _parse_nse_date(r.get("re_create_dt"))
            pat = _to_float(r.get("re_net_profit")) or _to_float(r.get("re_con_pro_loss")) or _to_float(r.get("re_proloss_ord_act"))
            rev = _to_float(r.get("re_net_sale")) or _to_float(r.get("re_total_inc")) or _to_float(r.get("re_tot_inc"))
            eps = _to_float(r.get("re_basic_eps_for_cont_dic_opr")) or _to_float(r.get("re_basic_eps"))
            parsed.append({"to_date": to_d, "create_date": cr_d, "pat": pat, "rev": rev, "eps": eps})
        parsed.sort(key=lambda x: x["to_date"])
        by_to = {p["to_date"]: idx for idx, p in enumerate(parsed)}

        for ev in by_sym.get(sym, []):
            fp_d = _parse_nse_date(ev.financial_period)
            i = by_to.get(fp_d) if fp_d is not None else None
            if i is None:
                # Fallback: match by filing create_date within +-4 days of announcement_date
                for idx_c, pc in enumerate(parsed):
                    if pc["create_date"] is not None and abs((pc["create_date"] - ev.announcement_date).days) <= 4:
                        i = idx_c
                        break
            if i is None:
                continue
            cur = parsed[i]
            if cur["pat"] is None:
                continue
            # Match QoQ (previous quarter ~90d earlier) and YoY (~365d earlier)
            qoq_pat_pct = None
            yoy_pat_pct = None
            yoy_rev_pct = None
            if i >= 1 and parsed[i - 1]["pat"] and abs(parsed[i - 1]["pat"]) > 1e-6:
                if 60 <= (cur["to_date"] - parsed[i - 1]["to_date"]).days <= 120:
                    qoq_pat_pct = round(((cur["pat"] - parsed[i - 1]["pat"]) / abs(parsed[i - 1]["pat"])) * 100.0, 2)
            for j in range(i - 1, -1, -1):
                dd = (cur["to_date"] - parsed[j]["to_date"]).days
                if 340 <= dd <= 390:
                    if parsed[j]["pat"] and abs(parsed[j]["pat"]) > 1e-6:
                        yoy_pat_pct = round(((cur["pat"] - parsed[j]["pat"]) / abs(parsed[j]["pat"])) * 100.0, 2)
                    if cur["rev"] and parsed[j]["rev"] and parsed[j]["rev"] > 0:
                        yoy_rev_pct = round(((cur["rev"] - parsed[j]["rev"]) / parsed[j]["rev"]) * 100.0, 2)
                    break

            # Classify transparent fundamental proxy growth tier
            metric_primary = yoy_pat_pct if yoy_pat_pct is not None else qoq_pat_pct
            if metric_primary is None:
                tier = "INSUFFICIENT_FINANCIALS"
            elif cur["pat"] < 0 or metric_primary <= -10.0:
                tier = "PROXY_NEGATIVE_CONTRACTION"
            elif metric_primary >= 15.0 and (qoq_pat_pct is None or qoq_pat_pct >= -5.0):
                tier = "PROXY_POSITIVE_GROWTH"
            else:
                tier = "PROXY_INLINE"

            ev.proxy_surprise_tier = tier
            # Keep consensus surprise_status strictly SURPRISE_NOT_EVALUABLE (never fabricate consensus!)
            facts = {}
            try:
                facts = json.loads(ev.extracted_facts_json or "{}")
            except Exception:
                facts = {}
            facts["official_nse_financials"] = {
                "pat_lakhs": cur["pat"],
                "revenue_lakhs": cur["rev"],
                "eps_inr": cur["eps"],
                "yoy_pat_growth_pct": yoy_pat_pct,
                "qoq_pat_growth_pct": qoq_pat_pct,
                "yoy_rev_growth_pct": yoy_rev_pct,
                "proxy_surprise_tier": tier,
                "consensus_note": "Official NSE XBRL fundamental growth proxy ONLY; broker consensus = SURPRISE_NOT_EVALUABLE.",
            }
            ev.extracted_facts_json = json.dumps(facts, default=str)
            tier_counts[tier] = tier_counts.get(tier, 0) + 1
            enriched += 1

    session.commit()
    return {
        "symbols_queried": len(sym_list),
        "symbols_succeeded": len(fetched),
        "events_enriched": enriched,
        "proxy_tier_counts": tier_counts,
    }


def backfill_official_nse_events(
    session: Session,
    *,
    start_date: date = date(2023, 11, 20),
    end_date: date = date(2026, 12, 4),
    forward_days: int = 60,
    fetch_remote_nse: bool = True,
    fetch_results_financials: bool = True,
    clean_rebuild: bool = False,
) -> dict[str, Any]:
    """Ingest & normalize multi-year official NSE events across ALL 13 event groups + forward calendar."""
    from sqlalchemy import delete

    if clean_rebuild:
        session.execute(delete(StockEventWindowObservation))
        session.execute(delete(StockEventSourceDocument))
        session.execute(delete(StockEventRecord))
        session.flush()

    instruments = session.scalars(select(NseSwingInstrument)).all()
    inst_by_sym = {i.trading_symbol.upper(): i for i in instruments}
    inst_by_id = {i.id: i for i in instruments}
    inst_by_isin = {(i.isin or "").strip().upper(): i for i in instruments if i.isin}
    allowed_syms = set(inst_by_sym.keys())

    existing_by_dedupe = {r.dedupe_key: r for r in session.scalars(select(StockEventRecord)).all()}
    existing_docs = {
        (d.source_code, d.source_external_id, d.revision_number)
        for d in session.scalars(select(StockEventSourceDocument)).all()
    }
    tracker = _ReconciliationTracker()
    fwd_end = end_date + timedelta(days=forward_days)

    source_status: dict[str, str] = {
        "NSE_ANNOUNCEMENTS": "COMPLETE",
        "NSE_ANNOUNCEMENTS_ARCHIVE": "SKIPPED" if not fetch_remote_nse else "PENDING",
        "NSE_FINANCIAL_RESULTS_OFFICIAL": "SKIPPED" if not fetch_remote_nse else "PENDING",
        "NSE_RESULTS_FINANCIALS_PROXY": "SKIPPED" if not (fetch_remote_nse and fetch_results_financials) else "PENDING",
        "NSE_CORPORATE_ACTIONS_OFFICIAL": "SKIPPED" if not fetch_remote_nse else "PENDING",
        "NSE_CREDIT_RATINGS_OFFICIAL": "SKIPPED" if not fetch_remote_nse else "PENDING",
        "NSE_INSIDER_PIT_OFFICIAL": "SKIPPED" if not fetch_remote_nse else "PENDING",
        "NSE_SAST_REG29_OFFICIAL": "SKIPPED" if not fetch_remote_nse else "PENDING",
        "NSE_BOARD_MEETINGS_FORWARD": "SKIPPED" if not fetch_remote_nse else "PENDING",
        "NSE_BULK_BLOCK_DEALS": "COMPLETE",
        "NSE_MWPL_BAN_LIST": "COMPLETE",
        "NSE_SURVEILLANCE_LOCAL": "COMPLETE",
        "NSE_MACRO_SECTOR_SHOCKS_LOCAL": "COMPLETE",
        "BSE_CORPORATE_FILINGS": "NOT_CONFIGURED",
        "CONSENSUS_ESTIMATES": "NOT_CONFIGURED",
        "LICENSED_SECONDARY_NEWS": "NOT_CONFIGURED",
    }

    # 1. Local Phase 4 official NSE announcements
    for it in session.scalars(select(ResearchSourceItem)).all():
        b = tracker.bucket("NSE_ANNOUNCEMENTS")
        b["raw_rows_received"] += 1
        sym = (it.symbol or "").strip().upper()
        if not sym or sym not in allowed_syms:
            b["out_of_universe_skipped"] += 1
            continue
        raw_cat_low = (it.raw_category or "").strip().lower()
        if raw_cat_low in _NOISE_ANNOUNCEMENT_DESCS:
            b["noise_filtered"] += 1
            continue
        ts = it.exchange_broadcast_at or it.source_published_at or it.event_occurred_at
        ann_d = ts.astimezone(IST).date() if (ts and ts.tzinfo) else (ts.date() if ts else end_date)
        sid, direction, ev_st, conf = classify_event_to_412(
            source_code="NSE_ANNOUNCEMENTS",
            raw_category=it.raw_category or "",
            headline=it.title or "",
            body=it.concise_excerpt or "",
        )
        _upsert_normalized_event(
            session,
            tracker=tracker,
            existing_by_dedupe=existing_by_dedupe,
            existing_docs=existing_docs,
            inst_by_sym=inst_by_sym,
            symbol=sym,
            source_code="NSE_ANNOUNCEMENTS",
            source_external_id=it.source_external_id or it.id,
            source_event_id=sid,
            headline=it.title or it.raw_category or "Corporate Announcement",
            announcement_timestamp=ts,
            announcement_date=ann_d,
            event_anchor_type="ANNOUNCEMENT",
            as_of_cutoff=end_date,
            impact_direction=direction,
            event_status=ev_st,
            classification_confidence=conf,
            source_url=it.source_url,
            attachment_url=it.attachment_url,
            raw_excerpt=it.concise_excerpt,
            extracted_facts={"raw_category": it.raw_category},
        )

    # 2. Local Bulk / Block Deals (Exchange effective on trade_date)
    for drow in session.scalars(select(ResearchBulkBlockDeal)).all():
        b = tracker.bucket("NSE_BULK_BLOCK_DEALS")
        b["raw_rows_received"] += 1
        sym = (drow.symbol or "").strip().upper()
        if sym not in allowed_syms:
            b["out_of_universe_skipped"] += 1
            continue
        sid = 409 if "BLOCK" in (drow.deal_type or "").upper() else 408
        hl = f"{drow.deal_type} {drow.side}: {drow.client_name_exact} ({int(drow.quantity):,} sh @ ₹{float(drow.price):.2f})"
        _upsert_normalized_event(
            session,
            tracker=tracker,
            existing_by_dedupe=existing_by_dedupe,
            existing_docs=existing_docs,
            inst_by_sym=inst_by_sym,
            symbol=sym,
            source_code="NSE_BULK_BLOCK_DEALS",
            source_external_id=drow.deal_external_id or drow.id,
            source_event_id=sid,
            headline=hl,
            announcement_timestamp=drow.published_at,
            announcement_date=drow.trade_date,
            event_anchor_type="EXCHANGE_EFFECTIVE",
            as_of_cutoff=end_date,
            impact_direction="POSITIVE" if (drow.side or "").upper() == "BUY" else "NEGATIVE",
            event_status="COMPLETED",
            classification_confidence=0.98,
            source_url=drow.source_url,
            raw_excerpt=hl,
        )

    for drow in session.scalars(select(NseSwingBulkBlockDeal)).all():
        b = tracker.bucket("NSE_BULK_BLOCK_DEALS")
        b["raw_rows_received"] += 1
        inst_d = inst_by_id.get(drow.instrument_id)
        if inst_d is None or inst_d.trading_symbol.upper() not in allowed_syms:
            b["out_of_universe_skipped"] += 1
            continue
        sym = inst_d.trading_symbol.upper()
        sid = 409 if "BLOCK" in (drow.deal_type or "").upper() else 408
        party = (drow.buyer or drow.seller or "Exchange Disclosed Client").strip()
        hl = f"{drow.deal_type} {drow.side}: {party} ({int(drow.quantity):,} sh @ ₹{float(drow.price):.2f})"
        _upsert_normalized_event(
            session,
            tracker=tracker,
            existing_by_dedupe=existing_by_dedupe,
            existing_docs=existing_docs,
            inst_by_sym=inst_by_sym,
            symbol=sym,
            source_code="NSE_BULK_BLOCK_DEALS",
            source_external_id=f"SWING_DEAL_{drow.id}",
            source_event_id=sid,
            headline=hl,
            announcement_timestamp=None,
            announcement_date=drow.trade_date,
            event_anchor_type="EXCHANGE_EFFECTIVE",
            as_of_cutoff=end_date,
            impact_direction="POSITIVE" if (drow.side or "").upper() == "BUY" else "NEGATIVE",
            event_status="COMPLETED",
            classification_confidence=0.98,
            source_url="https://nsearchives.nseindia.com/content/equities/bulk.csv",
            raw_excerpt=hl,
        )

    # 3. Local MWPL F&O Ban Snapshots (Exchange effective)
    for bsnap in session.scalars(select(ResearchMwplBanSnapshot)).all():
        b = tracker.bucket("NSE_MWPL_BAN_LIST")
        b["raw_rows_received"] += 1
        sym = (bsnap.symbol or "").strip().upper()
        if sym not in allowed_syms or not bsnap.in_fno_ban:
            b["out_of_universe_skipped"] += 1
            continue
        mwpl_s = f"{float(bsnap.mwpl_utilization_pct):.1f}%" if bsnap.mwpl_utilization_pct is not None else "—"
        hl = f"NSE F&O Ban Period Active (MWPL {mwpl_s})"
        _upsert_normalized_event(
            session,
            tracker=tracker,
            existing_by_dedupe=existing_by_dedupe,
            existing_docs=existing_docs,
            inst_by_sym=inst_by_sym,
            symbol=sym,
            source_code="NSE_MWPL_BAN_LIST",
            source_external_id=f"MWPL_{sym}_{bsnap.effective_session.isoformat()}",
            source_event_id=390,
            headline=hl,
            announcement_timestamp=None,
            announcement_date=bsnap.effective_session,
            event_anchor_type="EXCHANGE_EFFECTIVE",
            as_of_cutoff=end_date,
            impact_direction="NEGATIVE",
            event_status="COMPLETED",
            classification_confidence=0.98,
            source_url="https://nsearchives.nseindia.com/content/fo/fo_secban.csv",
            raw_excerpt=hl,
        )

    # 4. Local Official Surveillance Events (ASM / GSM / ESM / T2T / Tight Price Band -> Group 13)
    for sv in session.scalars(select(NseSwingSurveillanceDaily)).all():
        if not (sv.asm_stage or sv.gsm_stage or sv.esm_flag or sv.trade_to_trade or (sv.band_pct is not None and sv.band_pct <= 5.0)):
            continue
        b = tracker.bucket("NSE_SURVEILLANCE_LOCAL")
        b["raw_rows_received"] += 1
        inst_s = inst_by_id.get(sv.instrument_id)
        if inst_s is None or inst_s.trading_symbol.upper() not in allowed_syms:
            b["out_of_universe_skipped"] += 1
            continue
        sym = inst_s.trading_symbol.upper()
        if sv.gsm_stage:
            sid, lbl = 397, f"NSE GSM Surveillance Stage {sv.gsm_stage}"
        elif sv.asm_stage:
            sid, lbl = 396, f"NSE ASM Surveillance Stage {sv.asm_stage}"
        elif sv.esm_flag or sv.trade_to_trade:
            sid, lbl = 398, f"NSE Surveillance ESM/T2T Active"
        else:
            sid, lbl = 393, f"NSE Tight Price Band ({sv.band_pct}%)"
        _upsert_normalized_event(
            session,
            tracker=tracker,
            existing_by_dedupe=existing_by_dedupe,
            existing_docs=existing_docs,
            inst_by_sym=inst_by_sym,
            symbol=sym,
            source_code="NSE_SURVEILLANCE_LOCAL",
            source_external_id=f"SURV_{sym}_{sv.trade_date.isoformat()}_{sid}",
            source_event_id=sid,
            headline=lbl,
            announcement_timestamp=None,
            announcement_date=sv.trade_date,
            event_anchor_type="EXCHANGE_EFFECTIVE",
            as_of_cutoff=end_date,
            impact_direction="NEGATIVE" if sid in {396, 397, 398} else "NEUTRAL",
            event_status="COMPLETED",
            classification_confidence=0.95,
            source_url="https://www.nseindia.com/reports/asm",
            raw_excerpt=sv.remarks or lbl,
        )

    # 5. Deterministic Official Sector & Macro Shock Events from local NSE Index Bars (Group 12)
    latest_scan = session.scalar(select(NseSwingScanRun).order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.created_at.desc()))
    sym_by_bench: dict[str, list[str]] = {}
    if latest_scan is not None:
        for sym_r, b_id in session.execute(
            select(NseSwingStockResult.symbol, NseSwingStockResult.primary_benchmark_id)
            .where(NseSwingStockResult.run_id == latest_scan.id)
        ).all():
            if b_id and b_id.startswith("NIFTY_"):
                sym_by_bench.setdefault(b_id, []).append(sym_r.upper())

    idx_code_by_id = {
        r[0]: r[1]
        for r in session.execute(select(NseSwingIndexDefinition.id, NseSwingIndexDefinition.code)).all()
    }
    target_idx_codes = {"NIFTY_50", "NIFTY_BANK", "NIFTY_IT", "NIFTY_PHARMA", "NIFTY_AUTO", "NIFTY_METAL", "NIFTY_FINANCIAL_SERVICES"}
    idx_bars_q = session.execute(
        select(NseSwingDailyIndexBar.index_id, NseSwingDailyIndexBar.trade_date, NseSwingDailyIndexBar.close)
        .where(
            NseSwingDailyIndexBar.interval == "1d",
            NseSwingDailyIndexBar.trade_date >= start_date,
            NseSwingDailyIndexBar.trade_date <= end_date,
        )
        .order_by(NseSwingDailyIndexBar.index_id.asc(), NseSwingDailyIndexBar.trade_date.asc())
    ).all()
    idx_seq: dict[str, list[tuple[date, float]]] = {}
    for iid, td, cl in idx_bars_q:
        code = idx_code_by_id.get(iid) or iid
        if code in target_idx_codes:
            idx_seq.setdefault(code, []).append((td, float(cl)))

    # Attach extreme sector shock sessions (>= +-3.2% single-day official sector index move) to direct sector constituents
    for iid, seq in idx_seq.items():
        if iid == "NIFTY_50":
            continue
        target_syms = sym_by_bench.get(iid, [])
        if not target_syms:
            continue
        for i in range(1, len(seq)):
            td, cl = seq[i]
            prev_cl = seq[i - 1][1]
            if prev_cl <= 0:
                continue
            pct = (cl / prev_cl - 1.0) * 100.0
            if abs(pct) >= 3.2:
                dr = "POSITIVE" if pct > 0 else "NEGATIVE"
                hl = f"Official Sector Index Shock: {iid} {pct:+.2f}% single-session move"
                for sym in target_syms:
                    b = tracker.bucket("NSE_MACRO_SECTOR_SHOCKS_LOCAL")
                    b["raw_rows_received"] += 1
                    _upsert_normalized_event(
                        session,
                        tracker=tracker,
                        existing_by_dedupe=existing_by_dedupe,
                        existing_docs=existing_docs,
                        inst_by_sym=inst_by_sym,
                        symbol=sym,
                        source_code="NSE_MACRO_SECTOR_SHOCKS_LOCAL",
                        source_external_id=f"SEC_SHOCK_{iid}_{sym}_{td.isoformat()}",
                        source_event_id=0,
                        headline=hl,
                        announcement_timestamp=None,
                        announcement_date=td,
                        event_anchor_type="MACRO_SESSION",
                        as_of_cutoff=end_date,
                        impact_direction=dr,
                        event_status="COMPLETED",
                        classification_confidence=0.98,
                        exposure_relation="SECTOR_INDEX_SHOCK",
                        source_url="https://www.nseindia.com/market-data/live-market-indices",
                        raw_excerpt=hl,
                        extracted_facts={"index_id": iid, "index_1d_return_pct": round(pct, 2)},
                        event_nature="MARKET_PRICE_SHOCK",
                        classification_rule_code="V32_MARKET_PRICE_SHOCK_SEPARATED",
                    )

    # 6. Multi-Year Official Live NSE Feeds across ALL 13 Event Groups + Forward Calendar
    if fetch_remote_nse:
        f_str = start_date.strftime("%d-%m-%Y")
        t_str = end_date.strftime("%d-%m-%Y")
        fwd_f_str = (end_date + timedelta(days=1)).strftime("%d-%m-%Y")
        fwd_t_str = fwd_end.strftime("%d-%m-%Y")

        try:
            with httpx.Client(timeout=30.0, headers=_NSE_API_HEADERS, follow_redirects=True) as client:
                try:
                    client.get("https://www.nseindia.com/")
                except Exception:
                    pass

                # 6a. Quarterly Financial Results (2023-11-20 .. 2026-12-04) — exact IST broadcast timestamps!
                url_fr = f"https://www.nseindia.com/api/corporates-financial-results?index=equities&from_date={f_str}&to_date={t_str}&period=Quarterly"
                r_fr = client.get(url_fr)
                if r_fr.status_code == 200 and isinstance(r_fr.json(), list):
                    for item in r_fr.json():
                        b = tracker.bucket("NSE_FINANCIAL_RESULTS_OFFICIAL")
                        b["raw_rows_received"] += 1
                        sym = str(item.get("symbol") or "").strip().upper()
                        if sym not in allowed_syms:
                            b["out_of_universe_skipped"] += 1
                            continue
                        bcast_raw = item.get("broadCastDate") or item.get("exchdisstime") or item.get("filingDate")
                        bcast_ts = _parse_nse_dt_aware(bcast_raw)
                        ann_d = (
                            bcast_ts.astimezone(IST).date()
                            if bcast_ts is not None
                            else (_parse_nse_date(item.get("filingDate")) or _parse_nse_date(item.get("toDate")))
                        )
                        if ann_d is None or ann_d < start_date or ann_d > end_date:
                            b["rejected_invalid"] += 1
                            continue
                        to_dt_str = str(item.get("toDate") or "")
                        fy_str = str(item.get("financialYear") or "")
                        cons_str = str(item.get("consolidated") or "").strip() or "UNKNOWN"
                        aud_str = str(item.get("audited") or "").strip() or "Unaudited"
                        sid, direction, ev_st, conf = classify_event_to_412(
                            source_code="NSE_FINANCIAL_RESULTS_OFFICIAL",
                            raw_category="Financial Results",
                            headline=f"{aud_str} {cons_str} Financial Results (Period ended {to_dt_str})",
                            financial_period_hint=f"{to_dt_str} {fy_str}",
                        )
                        xbrl_url = str(item.get("xbrl") or "").strip() or None
                        src_url = xbrl_url or f"https://www.nseindia.com/companies-listing/corporate-filings-financial-results?symbol={sym}"
                        ext_id = f"NSE_FR_{sym}_{to_dt_str}_{cons_str}_{str(item.get('seqNumber') or item.get('filingDate') or '')}"
                        hl = f"{aud_str} {cons_str} Financial Results — Period Ended {to_dt_str}"
                        _upsert_normalized_event(
                            session,
                            tracker=tracker,
                            existing_by_dedupe=existing_by_dedupe,
                            existing_docs=existing_docs,
                            inst_by_sym=inst_by_sym,
                            symbol=sym,
                            source_code="NSE_FINANCIAL_RESULTS_OFFICIAL",
                            source_external_id=ext_id,
                            source_event_id=sid,
                            headline=hl,
                            announcement_timestamp=bcast_ts,
                            announcement_date=ann_d,
                            event_anchor_type="ANNOUNCEMENT",
                            as_of_cutoff=end_date,
                            impact_direction=direction,
                            event_status=ev_st,
                            classification_confidence=conf,
                            source_url=src_url,
                            attachment_url=xbrl_url,
                            raw_excerpt=f"NSE Filing: {hl} | Broadcast: {bcast_raw} | Relating to: {item.get('relatingTo') or 'Quarterly'}",
                            financial_period=to_dt_str[:32] or None,
                            accounting_basis=cons_str[:32],
                            extracted_facts={"to_date": to_dt_str, "audited": aud_str, "consolidated": cons_str, "broadcast_raw": bcast_raw},
                        )
                    source_status["NSE_FINANCIAL_RESULTS_OFFICIAL"] = "COMPLETE"
                else:
                    source_status["NSE_FINANCIAL_RESULTS_OFFICIAL"] = f"UNAVAILABLE_HTTP_{r_fr.status_code}"

                # 6b. Official Corporate Actions (Historical + FORWARD UPCOMING!) — explicitly EX_DATE anchored with parsed cash dividend!
                ca_urls = [
                    f"https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date={f_str}&to_date={t_str}",
                    f"https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date={fwd_f_str}&to_date={fwd_t_str}",
                ]
                ca_ok = False
                for url_ca in ca_urls:
                    r_ca = client.get(url_ca)
                    if r_ca.status_code == 200 and isinstance(r_ca.json(), list):
                        ca_ok = True
                        for item in r_ca.json():
                            b = tracker.bucket("NSE_CORPORATE_ACTIONS_OFFICIAL")
                            b["raw_rows_received"] += 1
                            sym = str(item.get("symbol") or "").strip().upper()
                            if sym not in allowed_syms:
                                b["out_of_universe_skipped"] += 1
                                continue
                            ex_d = _parse_nse_date(item.get("exDate"))
                            rec_d = _parse_nse_date(item.get("recDate"))
                            bc_d = _parse_nse_date(item.get("bcStartDate"))
                            bcast_d = _parse_nse_date(item.get("caBroadcastDate"))
                            eff_d = ex_d or rec_d or bcast_d
                            if eff_d is None or eff_d < start_date or eff_d > fwd_end:
                                b["rejected_invalid"] += 1
                                continue
                            subj = str(item.get("subject") or "Corporate Action").strip()
                            sid, direction, ev_st, conf = classify_event_to_412(
                                source_code="NSE_CORPORATE_ACTIONS_OFFICIAL",
                                raw_category="Corporate Action",
                                headline=subj,
                            )
                            cash_div = extract_cash_dividend_per_share(subj) if sid in {26, 27, 28} else None
                            ext_id = f"NSE_CA_{sym}_{eff_d.isoformat()}_{hashlib.sha256(subj.encode()).hexdigest()[:10]}"
                            src_url = f"https://www.nseindia.com/companies-listing/corporate-filings-actions?symbol={sym}"
                            _upsert_normalized_event(
                                session,
                                tracker=tracker,
                                existing_by_dedupe=existing_by_dedupe,
                                existing_docs=existing_docs,
                                inst_by_sym=inst_by_sym,
                                symbol=sym,
                                source_code="NSE_CORPORATE_ACTIONS_OFFICIAL",
                                source_external_id=ext_id,
                                source_event_id=sid,
                                headline=subj,
                                announcement_timestamp=None,
                                announcement_date=bcast_d or eff_d,
                                event_anchor_type="EX_DATE",
                                as_of_cutoff=end_date,
                                impact_direction=direction,
                                event_status=ev_st,
                                classification_confidence=conf,
                                source_url=src_url,
                                raw_excerpt=f"Ex-Date: {ex_d} | Record Date: {rec_d} | Cash Div/sh: {cash_div} | Subject: {subj}",
                                ex_date=ex_d or eff_d,
                                record_date=rec_d,
                                book_closure_date=bc_d,
                                cash_dividend_per_share=cash_div,
                                extracted_facts={"subject": subj, "face_val": item.get("faceVal"), "cash_dividend_per_share": cash_div},
                            )
                source_status["NSE_CORPORATE_ACTIONS_OFFICIAL"] = "COMPLETE" if ca_ok else "UNAVAILABLE"

                # 6c. Multi-Year Official NSE Corporate Announcements (ALL 13 groups — Orders, M&A, Fundraising, Mgmt, Legal, IR!)
                ann_ok = 0
                ann_chunks = _quarter_chunks(date(2024, 1, 1), end_date, step_days=90)
                for c_start, c_end in ann_chunks:
                    url_ann = (
                        "https://www.nseindia.com/api/corporate-announcements?index=equities"
                        f"&from_date={c_start.strftime('%d-%m-%Y')}&to_date={c_end.strftime('%d-%m-%Y')}"
                    )
                    r_ann = client.get(url_ann)
                    if r_ann.status_code != 200:
                        continue
                    rows_ann = r_ann.json()
                    if not isinstance(rows_ann, list):
                        continue
                    ann_ok += 1
                    for item in rows_ann:
                        b = tracker.bucket("NSE_ANNOUNCEMENTS_ARCHIVE")
                        b["raw_rows_received"] += 1
                        sym = str(item.get("symbol") or "").strip().upper()
                        if sym not in allowed_syms:
                            b["out_of_universe_skipped"] += 1
                            continue
                        desc_raw = str(item.get("desc") or "").strip()
                        if desc_raw.lower() in _NOISE_ANNOUNCEMENT_DESCS:
                            b["noise_filtered"] += 1
                            continue
                        body_txt = str(item.get("attchmntText") or "").strip()
                        hl = f"{desc_raw}: {body_txt[:220]}" if body_txt and body_txt.lower() != desc_raw.lower() else (desc_raw or "Corporate Announcement")
                        bcast_ts = _parse_nse_dt_aware(item.get("an_dt") or item.get("exchdisstime") or item.get("sort_date"))
                        ann_d = (
                            bcast_ts.astimezone(IST).date()
                            if bcast_ts is not None
                            else _parse_nse_date(str(item.get("an_dt") or "")[:11])
                        )
                        if ann_d is None or ann_d < start_date or ann_d > end_date:
                            b["rejected_invalid"] += 1
                            continue
                        sid, direction, ev_st, conf = classify_event_to_412(
                            source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
                            raw_category=desc_raw,
                            headline=hl,
                            body=body_txt,
                        )
                        # Skip generic low-confidence fallback unless headline clearly indicates a catalyst
                        if sid == 309 and desc_raw.lower() in {"general updates", "updates", "press release", "intimation"}:
                            b["noise_filtered"] += 1
                            continue
                        att = str(item.get("attchmntFile") or "").strip() or None
                        src_url = att or f"https://www.nseindia.com/companies-listing/corporate-filings-announcements?symbol={sym}"
                        ext_id = f"NSE_ANN_{str(item.get('seq_id') or hashlib.sha256(f'{sym}|{ann_d}|{desc_raw}'.encode()).hexdigest()[:16])}"
                        _upsert_normalized_event(
                            session,
                            tracker=tracker,
                            existing_by_dedupe=existing_by_dedupe,
                            existing_docs=existing_docs,
                            inst_by_sym=inst_by_sym,
                            symbol=sym,
                            source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
                            source_external_id=ext_id,
                            source_event_id=sid,
                            headline=hl,
                            announcement_timestamp=bcast_ts,
                            announcement_date=ann_d,
                            event_anchor_type="ANNOUNCEMENT",
                            as_of_cutoff=end_date,
                            impact_direction=direction,
                            event_status=ev_st,
                            classification_confidence=conf,
                            source_url=src_url,
                            attachment_url=att,
                            raw_excerpt=body_txt or desc_raw,
                            extracted_facts={"nse_desc": desc_raw},
                        )
                source_status["NSE_ANNOUNCEMENTS_ARCHIVE"] = "COMPLETE" if ann_ok > 0 else "UNAVAILABLE"

                # 6d. Multi-Year Official NSE Credit Ratings (Group 6: Upgrades / Downgrades / Outlook / Reaffirm)
                cr_ok = 0
                for c_start, c_end in _quarter_chunks(date(2024, 1, 1), end_date, step_days=180):
                    url_cr = (
                        "https://www.nseindia.com/api/corporate-credit-rating?index=equities"
                        f"&from_date={c_start.strftime('%d-%m-%Y')}&to_date={c_end.strftime('%d-%m-%Y')}"
                    )
                    r_cr = client.get(url_cr)
                    if r_cr.status_code != 200 or not isinstance(r_cr.json(), list):
                        continue
                    cr_ok += 1
                    for item in r_cr.json():
                        b = tracker.bucket("NSE_CREDIT_RATINGS_OFFICIAL")
                        b["raw_rows_received"] += 1
                        sym = str(item.get("Symbol") or "").strip().upper()
                        if not sym or sym not in allowed_syms:
                            isin_u = str(item.get("ISIN") or "").strip().upper()
                            inst_m = inst_by_isin.get(isin_u)
                            if inst_m is None:
                                b["out_of_universe_skipped"] += 1
                                continue
                            sym = inst_m.trading_symbol.upper()
                        action = str(item.get("RatingAction") or "Credit Rating").strip()
                        agency = str(item.get("NameOfCRAgency") or "Rating Agency").strip()
                        rating = str(item.get("CreditRating") or "").strip()
                        bcast_ts = _parse_nse_dt_aware(item.get("BroadcastDateTime") or item.get("TimeStamp"))
                        ann_d = (
                            bcast_ts.astimezone(IST).date()
                            if bcast_ts is not None
                            else _parse_nse_date(item.get("DateofCR"))
                        )
                        if ann_d is None or ann_d < start_date or ann_d > end_date:
                            b["rejected_invalid"] += 1
                            continue
                        hl = f"{agency}: {action} ({rating})"
                        sid, direction, ev_st, conf = classify_event_to_412(
                            source_code="NSE_CREDIT_RATINGS_OFFICIAL",
                            raw_category="Credit Rating",
                            headline=f"{action} {item.get('Subject') or ''}",
                        )
                        xbrl_u = str(item.get("XbrlFileName") or "").strip() or None
                        src_url = xbrl_u or f"https://www.nseindia.com/companies-listing/corporate-filings-credit-rating?symbol={sym}"
                        ext_id = f"NSE_CR_{item.get('AppID') or hashlib.sha256(f'{sym}|{ann_d}|{action}|{rating}'.encode()).hexdigest()[:12]}"
                        _upsert_normalized_event(
                            session,
                            tracker=tracker,
                            existing_by_dedupe=existing_by_dedupe,
                            existing_docs=existing_docs,
                            inst_by_sym=inst_by_sym,
                            symbol=sym,
                            source_code="NSE_CREDIT_RATINGS_OFFICIAL",
                            source_external_id=ext_id,
                            source_event_id=sid,
                            headline=hl,
                            announcement_timestamp=bcast_ts,
                            announcement_date=ann_d,
                            event_anchor_type="ANNOUNCEMENT",
                            as_of_cutoff=end_date,
                            impact_direction=direction,
                            event_status=ev_st,
                            classification_confidence=conf,
                            source_url=src_url,
                            attachment_url=xbrl_u,
                            raw_excerpt=f"{agency} {action} {rating} (DateofCR: {item.get('DateofCR')})",
                            extracted_facts={"agency": agency, "action": action, "rating": rating},
                        )
                source_status["NSE_CREDIT_RATINGS_OFFICIAL"] = "COMPLETE" if cr_ok > 0 else "UNAVAILABLE"

                # 6e. Multi-Year Official NSE SEBI PIT Insider Trading & Pledge Disclosures (Group 9)
                pit_ok = 0
                for c_start, c_end in _quarter_chunks(date(2024, 1, 1), end_date, step_days=120):
                    url_pit = (
                        "https://www.nseindia.com/api/corporates-pit?index=equities"
                        f"&from_date={c_start.strftime('%d-%m-%Y')}&to_date={c_end.strftime('%d-%m-%Y')}"
                    )
                    r_pit = client.get(url_pit)
                    if r_pit.status_code != 200 or not isinstance(r_pit.json(), dict):
                        continue
                    pit_rows = r_pit.json().get("data") or []
                    if not isinstance(pit_rows, list):
                        continue
                    pit_ok += 1
                    for item in pit_rows:
                        b = tracker.bucket("NSE_INSIDER_PIT_OFFICIAL")
                        b["raw_rows_received"] += 1
                        sym = str(item.get("symbol") or "").strip().upper()
                        if sym not in allowed_syms:
                            b["out_of_universe_skipped"] += 1
                            continue
                        pcat = str(item.get("personCategory") or "").strip()
                        mode = str(item.get("acqMode") or "").strip()
                        tx = str(item.get("tdpTransactionType") or "").strip()
                        # Focus on high-signal Promoters, Promoter Group, Directors, KMPs & Pledge actions (skip routine small ESOPs)
                        pcat_l = pcat.lower()
                        mode_l = mode.lower()
                        tx_l = tx.lower()
                        is_pledge = "pledge" in mode_l or "pledge" in tx_l
                        is_key_insider = any(k in pcat_l for k in ("promoter", "director", "key managerial"))
                        if not (is_pledge or (is_key_insider and mode_l not in {"esop", "gift", "inter-se-transfer"})):
                            b["noise_filtered"] += 1
                            continue
                        bcast_ts = _parse_nse_dt_aware(item.get("date"))
                        ann_d = (
                            bcast_ts.astimezone(IST).date()
                            if bcast_ts is not None
                            else _parse_nse_date(item.get("intimDt") or item.get("acqtoDt"))
                        )
                        if ann_d is None or ann_d < start_date or ann_d > end_date:
                            b["rejected_invalid"] += 1
                            continue
                        qty_s = str(item.get("secAcq") or item.get("buyQuantity") or item.get("sellquantity") or "0")
                        val_s = str(item.get("secVal") or item.get("buyValue") or item.get("sellValue") or "0")
                        acq_name = str(item.get("acqName") or "Insider").strip()
                        hl = f"SEBI PIT {pcat}: {acq_name} — {tx} ({mode}, Qty {qty_s}, Val ₹{val_s})"
                        sid, direction, ev_st, conf = classify_event_to_412(
                            source_code="NSE_INSIDER_PIT_OFFICIAL",
                            raw_category=f"{pcat} {mode} {tx}",
                            headline=hl,
                        )
                        xbrl_u = str(item.get("xbrl") or "").strip() or None
                        src_url = xbrl_u or f"https://www.nseindia.com/companies-listing/corporate-filings-insider-trading?symbol={sym}"
                        ext_id = f"NSE_PIT_{item.get('pid') or item.get('did') or hashlib.sha256(f'{sym}|{ann_d}|{acq_name}|{qty_s}'.encode()).hexdigest()[:12]}"
                        _upsert_normalized_event(
                            session,
                            tracker=tracker,
                            existing_by_dedupe=existing_by_dedupe,
                            existing_docs=existing_docs,
                            inst_by_sym=inst_by_sym,
                            symbol=sym,
                            source_code="NSE_INSIDER_PIT_OFFICIAL",
                            source_external_id=ext_id,
                            source_event_id=sid,
                            headline=hl,
                            announcement_timestamp=bcast_ts,
                            announcement_date=ann_d,
                            event_anchor_type="ANNOUNCEMENT",
                            as_of_cutoff=end_date,
                            impact_direction=direction,
                            event_status=ev_st,
                            classification_confidence=conf,
                            source_url=src_url,
                            attachment_url=xbrl_u,
                            raw_excerpt=hl,
                            extracted_facts={"person_category": pcat, "mode": mode, "tx_type": tx, "qty": qty_s, "val_inr": val_s},
                        )
                source_status["NSE_INSIDER_PIT_OFFICIAL"] = "COMPLETE" if pit_ok > 0 else "UNAVAILABLE"

                # 6f. Multi-Year Official NSE SEBI SAST Reg 29 Substantial Acquisitions & Promoter Stake Changes (Group 9)
                sast_ok = 0
                for c_start, c_end in _quarter_chunks(date(2024, 1, 1), end_date, step_days=180):
                    url_sast = (
                        "https://www.nseindia.com/api/corporate-sast-reg29?index=equities"
                        f"&from_date={c_start.strftime('%d-%m-%Y')}&to_date={c_end.strftime('%d-%m-%Y')}"
                    )
                    r_sast = client.get(url_sast)
                    if r_sast.status_code != 200 or not isinstance(r_sast.json(), dict):
                        continue
                    s_rows = r_sast.json().get("data") or []
                    if not isinstance(s_rows, list):
                        continue
                    sast_ok += 1
                    for item in s_rows:
                        b = tracker.bucket("NSE_SAST_REG29_OFFICIAL")
                        b["raw_rows_received"] += 1
                        sym = str(item.get("symbol") or "").strip().upper()
                        if sym not in allowed_syms:
                            b["out_of_universe_skipped"] += 1
                            continue
                        bcast_ts = _parse_nse_dt_aware(item.get("timestamp") or item.get("sysTime") or item.get("time"))
                        ann_d = bcast_ts.astimezone(IST).date() if bcast_ts is not None else _parse_nse_date(str(item.get("acquirerDate") or "")[:11])
                        if ann_d is None or ann_d < start_date or ann_d > end_date:
                            b["rejected_invalid"] += 1
                            continue
                        prom_flag = "Promoter" if str(item.get("promoterType") or "").upper() == "Y" else "Substantial Holder"
                        acq_sale = str(item.get("acqSaleType") or "Disclosure").strip()
                        name = str(item.get("acquirerName") or "Acquirer").strip()
                        pct = item.get("totAcqShare") or item.get("totSaleShare") or "—"
                        hl = f"SAST Reg 29 ({prom_flag}) {acq_sale}: {name} ({pct}% stake, {item.get('acquisitionMode') or 'Market'})"
                        sid, direction, ev_st, conf = classify_event_to_412(
                            source_code="NSE_SAST_REG29_OFFICIAL",
                            raw_category=f"{prom_flag} {acq_sale}",
                            headline=hl,
                        )
                        att = str(item.get("attachement") or "").strip() or None
                        src_url = att or f"https://www.nseindia.com/companies-listing/corporate-filings-regulation-29?symbol={sym}"
                        ext_id = f"NSE_SAST_{item.get('application_no') or hashlib.sha256(f'{sym}|{ann_d}|{name}'.encode()).hexdigest()[:12]}"
                        _upsert_normalized_event(
                            session,
                            tracker=tracker,
                            existing_by_dedupe=existing_by_dedupe,
                            existing_docs=existing_docs,
                            inst_by_sym=inst_by_sym,
                            symbol=sym,
                            source_code="NSE_SAST_REG29_OFFICIAL",
                            source_external_id=ext_id,
                            source_event_id=sid,
                            headline=hl,
                            announcement_timestamp=bcast_ts,
                            announcement_date=ann_d,
                            event_anchor_type="ANNOUNCEMENT",
                            as_of_cutoff=end_date,
                            impact_direction=direction,
                            event_status=ev_st,
                            classification_confidence=conf,
                            source_url=src_url,
                            attachment_url=att,
                            raw_excerpt=hl,
                        )
                source_status["NSE_SAST_REG29_OFFICIAL"] = "COMPLETE" if sast_ok > 0 else "UNAVAILABLE"

                # 6g. FORWARD Event Calendar: Upcoming Board Meetings (Results / Fundraising / Dividends) + NSE Event Calendar
                bm_ok = False
                r_bm = client.get(
                    f"https://www.nseindia.com/api/corporate-board-meetings?index=equities&from_date={fwd_f_str}&to_date={fwd_t_str}"
                )
                if r_bm.status_code == 200 and isinstance(r_bm.json(), list):
                    bm_ok = True
                    for item in r_bm.json():
                        b = tracker.bucket("NSE_BOARD_MEETINGS_FORWARD")
                        b["raw_rows_received"] += 1
                        sym = str(item.get("bm_symbol") or "").strip().upper()
                        if sym not in allowed_syms:
                            b["out_of_universe_skipped"] += 1
                            continue
                        bm_d = _parse_nse_date(item.get("bm_date"))
                        if bm_d is None:
                            b["rejected_invalid"] += 1
                            continue
                        bcast_ts = _parse_nse_dt_aware(item.get("bm_timestamp") or item.get("sysTime"))
                        ann_d = bcast_ts.astimezone(IST).date() if bcast_ts else end_date
                        purpose = str(item.get("bm_purpose") or "Board Meeting").strip()
                        desc = str(item.get("bm_desc") or purpose).strip()
                        hl = f"UPCOMING Board Meeting ({bm_d.isoformat()}): {purpose} — {desc[:180]}"
                        att = str(item.get("ixbrl") or item.get("attachment") or "").strip() or None
                        src_url = att or f"https://www.nseindia.com/companies-listing/corporate-filings-board-meetings?symbol={sym}"
                        ext_id = f"NSE_BM_FWD_{sym}_{bm_d.isoformat()}_{hashlib.sha256(desc.encode()).hexdigest()[:10]}"
                        _upsert_normalized_event(
                            session,
                            tracker=tracker,
                            existing_by_dedupe=existing_by_dedupe,
                            existing_docs=existing_docs,
                            inst_by_sym=inst_by_sym,
                            symbol=sym,
                            source_code="NSE_BOARD_MEETINGS_FORWARD",
                            source_external_id=ext_id,
                            source_event_id=295,  # Board Meeting Scheduled (strictly distinct from outcome announcement!)
                            headline=hl,
                            announcement_timestamp=bcast_ts,
                            announcement_date=ann_d,
                            event_anchor_type="BOARD_MEETING_SCHEDULED",
                            as_of_cutoff=end_date,
                            impact_direction="NEUTRAL",
                            event_status="SCHEDULED_UPCOMING",
                            classification_confidence=0.97,
                            source_url=src_url,
                            attachment_url=att,
                            raw_excerpt=desc,
                            board_meeting_date=bm_d,
                            extracted_facts={"purpose": purpose, "scheduled_board_meeting_date": bm_d.isoformat()},
                        )
                r_ec = client.get("https://www.nseindia.com/api/event-calendar")
                if r_ec.status_code == 200 and isinstance(r_ec.json(), list):
                    bm_ok = True
                    for item in r_ec.json():
                        b = tracker.bucket("NSE_BOARD_MEETINGS_FORWARD")
                        b["raw_rows_received"] += 1
                        sym = str(item.get("symbol") or "").strip().upper()
                        if sym not in allowed_syms:
                            b["out_of_universe_skipped"] += 1
                            continue
                        ev_d = _parse_nse_date(item.get("date"))
                        if ev_d is None:
                            b["rejected_invalid"] += 1
                            continue
                        purpose = str(item.get("purpose") or "Event Calendar").strip()
                        desc = str(item.get("bm_desc") or purpose).strip()
                        hl = f"UPCOMING Event ({ev_d.isoformat()}): {purpose} — {desc[:180]}"
                        ext_id = f"NSE_EC_FWD_{sym}_{ev_d.isoformat()}_{hashlib.sha256(desc.encode()).hexdigest()[:10]}"
                        _upsert_normalized_event(
                            session,
                            tracker=tracker,
                            existing_by_dedupe=existing_by_dedupe,
                            existing_docs=existing_docs,
                            inst_by_sym=inst_by_sym,
                            symbol=sym,
                            source_code="NSE_BOARD_MEETINGS_FORWARD",
                            source_external_id=ext_id,
                            source_event_id=295,
                            headline=hl,
                            announcement_timestamp=None,
                            announcement_date=end_date,
                            event_anchor_type="BOARD_MEETING_SCHEDULED",
                            as_of_cutoff=end_date,
                            impact_direction="NEUTRAL",
                            event_status="SCHEDULED_UPCOMING",
                            classification_confidence=0.97,
                            source_url=f"https://www.nseindia.com/companies-listing/corporate-filings-event-calendar",
                            raw_excerpt=desc,
                            board_meeting_date=ev_d,
                        )
                source_status["NSE_BOARD_MEETINGS_FORWARD"] = "COMPLETE" if bm_ok else "UNAVAILABLE"

        except Exception as exc:
            logger.warning("Official NSE historical event backfill partial error: %s", exc)
            source_status["REMOTE_BACKFILL_WARNING"] = str(exc)[:180]

    session.flush()

    # 7. Flag overlapping historical events within +-7 calendar (~5 trading) days per symbol
    all_events = session.scalars(
        select(StockEventRecord).order_by(StockEventRecord.symbol.asc(), StockEventRecord.reaction_session_date.asc())
    ).all()
    by_sym: dict[str, list[StockEventRecord]] = {}
    for ev in all_events:
        by_sym.setdefault(ev.symbol, []).append(ev)
    for sym, evs in by_sym.items():
        for i, ev in enumerate(evs):
            if ev.is_forward_upcoming:
                ev.overlap_flag = False
                continue
            has_ov = False
            for j in range(max(0, i - 8), min(len(evs), i + 9)):
                if i == j or evs[j].is_forward_upcoming:
                    continue
                if abs((evs[j].reaction_session_date - ev.reaction_session_date).days) <= 7:
                    has_ov = True
                    break
            ev.overlap_flag = has_ov

    session.commit()

    # 8. Enrich quarterly financial results with official NSE XBRL YoY/QoQ growth Proxy Surprise
    proxy_res: dict[str, Any] = {"skipped": True}
    if fetch_remote_nse and fetch_results_financials:
        proxy_res = enrich_financial_results_proxy_surprise(session)
        source_status["NSE_RESULTS_FINANCIALS_PROXY"] = "COMPLETE" if proxy_res.get("events_enriched", 0) > 0 else "PARTIAL"

    # Compute exact database traceability proof
    total_docs_db = len(session.scalars(select(StockEventSourceDocument.doc_id)).all())
    forward_count = sum(1 for e in all_events if e.is_forward_upcoming)
    return {
        "reconciliation": tracker.summary(),
        "total_events_persisted": len(all_events),
        "historical_events_persisted": len(all_events) - forward_count,
        "forward_upcoming_events_persisted": forward_count,
        "total_source_documents_persisted": total_docs_db,
        "symbols_with_events": len(by_sym),
        "distinct_event_ids_observed": len({e.source_event_id for e in all_events}),
        "distinct_event_groups_observed": len({e.source_event_group for e in all_events}),
        "proxy_surprise_enrichment": proxy_res,
        "source_status": source_status,
    }


def _extract_split_bonus_multiplier(canonical_key: str, headline: str | None) -> float | None:
    """Parse NSE split/bonus share-count multiplier (>1.0) so prior cash dividends scale cleanly onto back-adjusted prices."""
    if not headline:
        return None
    low = headline.lower()
    if canonical_key == "stock_split":
        m = re.search(r"from\s+r[se]\.?\s*([0-9]+(?:\.[0-9]+)?)\s*/?-?\s*.*?to\s+r[se]\.?\s*([0-9]+(?:\.[0-9]+)?)", low)
        if m:
            fv_old, fv_new = float(m.group(1)), float(m.group(2))
            if fv_old > fv_new > 0:
                return fv_old / fv_new
    elif canonical_key == "bonus_issue":
        m = re.search(r"bonus\s+([0-9]+(?:\.[0-9]+)?)\s*:\s*([0-9]+(?:\.[0-9]+)?)", low)
        if m:
            num, den = float(m.group(1)), float(m.group(2))
            if num > 0 and den > 0:
                return (num + den) / den
    return None


def _classify_event_archetype(
    *,
    pre_run: float | None,
    day0_gap: float | None,
    day0_ret: float | None,
    t1_t3: float | None,
    t1_t5: float | None,
    t0_t5_abn: float | None,
    gap_held: bool | None,
    gap_filled: bool | None,
    overlap_confounded: bool,
    return_basis: str = "SPLIT_BONUS_ADJUSTED_PRICE",
) -> str:
    if return_basis == "ENTITLEMENT_UNADJUSTED_EXCLUDED":
        return "ENTITLEMENT_UNADJUSTED_EXCLUDED"
    if overlap_confounded:
        return "EVENT_CLUSTER_OR_OVERLAP_RISK"
    if t0_t5_abn is None or day0_ret is None:
        return "PENDING_FUTURE_SESSIONS"
    if (pre_run or 0.0) >= 2.5 and (t1_t5 or 0.0) <= -1.5:
        return "RUN_UP_SELL_THE_NEWS"
    if (day0_gap or 0.0) >= 1.5 and gap_held and (t1_t3 or 0.0) >= 0.5:
        return "EVENT_GAP_HOLD"
    if (day0_gap or 0.0) >= 1.5 and gap_filled and (t1_t3 or 0.0) <= -0.8:
        return "EVENT_GAP_FADE"
    if day0_ret <= -1.5 and (t1_t5 or 0.0) >= 2.0 and t0_t5_abn > 0:
        return "DIP_AND_RECOVER"
    if day0_ret >= 1.2 and (t1_t5 or 0.0) >= 1.2 and t0_t5_abn >= 1.5:
        return "POST_EVENT_CONTINUATION"
    if (pre_run or 0.0) >= 2.5 and abs(t1_t5 or 0.0) < 1.5:
        return "PRE_EVENT_DRIFT"
    if t0_t5_abn <= -2.0:
        return "RECURRING_NEGATIVE_POST_EVENT_RESPONSE"
    if t0_t5_abn >= 2.0:
        return "RECURRING_POSITIVE_POST_EVENT_RESPONSE"
    if abs(t0_t5_abn) <= 1.2 and abs(day0_ret) <= 1.2:
        return "NO_MEANINGFUL_REACTION_OR_POSSIBLY_PRICED_IN"
    return "EVENT_REACTION_INCONSISTENT"


def compute_all_event_window_studies(
    session: Session,
    *,
    symbols: list[str] | None = None,
    recompute_existing: bool = True,
) -> dict[str, Any]:
    """Compute reproducible T-5..T+5 Total-Shareholder-Return (TSR) event studies for persisted events."""
    ev_q = (
        select(StockEventRecord)
        .where(StockEventRecord.is_forward_upcoming.is_(False))
        .order_by(StockEventRecord.symbol.asc(), StockEventRecord.reaction_session_date.asc())
    )
    if symbols:
        ev_q = ev_q.where(StockEventRecord.symbol.in_([s.upper() for s in symbols]))
    events = session.scalars(ev_q).all()
    if not events:
        return {"events_processed": 0, "complete_studies": 0, "pending_studies": 0, "insufficient_studies": 0}

    existing_obs = {
        r.event_id: r
        for r in session.scalars(
            select(StockEventWindowObservation).where(StockEventWindowObservation.study_version == STUDY_VERSION)
        ).all()
    }

    inst_rows = session.scalars(select(NseSwingInstrument)).all()
    inst_by_sym = {i.trading_symbol.upper(): i for i in inst_rows}
    latest_scan = session.scalar(select(NseSwingScanRun).order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.created_at.desc()))
    bench_by_sym: dict[str, str] = {}
    if latest_scan is not None:
        for sr in session.execute(
            select(NseSwingStockResult.symbol, NseSwingStockResult.primary_benchmark_id)
            .where(NseSwingStockResult.run_id == latest_scan.id)
        ).all():
            bench_by_sym[sr[0].upper()] = sr[1] or "NIFTY_50"

    idx_code_by_id_st = {
        r[0]: r[1]
        for r in session.execute(select(NseSwingIndexDefinition.id, NseSwingIndexDefinition.code)).all()
    }
    idx_rets: dict[str, dict[date, float]] = {}
    idx_regime: dict[date, str] = {}
    idx_rows = session.execute(
        select(NseSwingDailyIndexBar.index_id, NseSwingDailyIndexBar.trade_date, NseSwingDailyIndexBar.close)
        .where(NseSwingDailyIndexBar.interval == "1d")
        .order_by(NseSwingDailyIndexBar.index_id.asc(), NseSwingDailyIndexBar.trade_date.asc())
    ).all()
    by_idx: dict[str, list[tuple[date, float]]] = {}
    for iid, td, cl in idx_rows:
        code = idx_code_by_id_st.get(iid) or iid
        by_idx.setdefault(code, []).append((td, float(cl)))
    for iid, seq in by_idx.items():
        r_map: dict[date, float] = {}
        for i, (td, cl) in enumerate(seq):
            if i > 0 and seq[i - 1][1] > 0:
                r_map[td] = (cl / seq[i - 1][1] - 1.0) * 100.0
            if iid == "NIFTY_50" and i >= 20:
                ma20 = sum(x[1] for x in seq[i - 19 : i + 1]) / 20.0
                ma20_prev = sum(x[1] for x in seq[max(0, i - 24) : max(1, i - 4)]) / max(1, len(seq[max(0, i - 24) : max(1, i - 4)]))
                if cl > ma20 * 1.01 and ma20 > ma20_prev:
                    idx_regime[td] = "UPTREND"
                elif cl < ma20 * 0.99 and ma20 < ma20_prev:
                    idx_regime[td] = "RISK_OFF"
                else:
                    idx_regime[td] = "SIDEWAYS_MIXED"
        idx_rets[iid] = r_map
    nifty_rets = idx_rets.get("NIFTY_50", {})

    ev_by_sym: dict[str, list[StockEventRecord]] = {}
    for ev in events:
        ev_by_sym.setdefault(ev.symbol.upper(), []).append(ev)

    stats = {
        "events_processed": 0,
        "complete_studies": 0,
        "pending_studies": 0,
        "insufficient_studies": 0,
        "dividend_tsr_adjusted_count": 0,
        "entitlement_unadjusted_excluded_count": 0,
    }

    for sym, sym_events in ev_by_sym.items():
        if not recompute_existing and all(
            (e.event_id in existing_obs and existing_obs[e.event_id].study_status == "COMPLETE")
            for e in sym_events
        ):
            continue

        inst = inst_by_sym.get(sym)
        if inst is None:
            continue
        bar_rows = session.execute(
            select(
                NseSwingDailyStockBar.trade_date,
                NseSwingDailyStockBar.open,
                NseSwingDailyStockBar.high,
                NseSwingDailyStockBar.low,
                NseSwingDailyStockBar.close,
                NseSwingDailyStockBar.adjusted_open,
                NseSwingDailyStockBar.adjusted_high,
                NseSwingDailyStockBar.adjusted_low,
                NseSwingDailyStockBar.adjusted_close,
                NseSwingDailyStockBar.volume,
                NseSwingDailyStockBar.adjustment_status,
            )
            .where(NseSwingDailyStockBar.instrument_id == inst.id, NseSwingDailyStockBar.interval == "1d")
            .order_by(NseSwingDailyStockBar.trade_date.asc())
        ).all()
        if not bar_rows:
            continue

        dates_list = [r[0] for r in bar_rows]
        date_to_idx = {d: i for i, d in enumerate(dates_list)}
        deliv_map = {
            r[0]: float(r[1])
            for r in session.execute(
                select(NseSwingDailyDelivery.trade_date, NseSwingDailyDelivery.delivery_pct)
                .where(NseSwingDailyDelivery.instrument_id == inst.id, NseSwingDailyDelivery.delivery_pct.is_not(None))
            ).all()
        }
        all_delivs = list(deliv_map.values())
        stock_deliv_med = median(all_delivs) if len(all_delivs) >= 5 else None

        bench_id = bench_by_sym.get(sym, "NIFTY_50")
        sec_rets = idx_rets.get(bench_id, nifty_rets)
        ev_t0_dates = [e.reaction_session_date for e in sym_events]
        # Collect subsequent split/bonus multipliers to scale as-declared historical cash dividends onto Upstox back-adjusted prices
        sym_split_bonuses: list[tuple[date, float]] = []
        for se in sym_events:
            if se.event_anchor_type == "EX_DATE" and se.canonical_event_key in {"stock_split", "bonus_issue"} and se.ex_date:
                mult = _extract_split_bonus_multiplier(se.canonical_event_key, se.headline)
                if mult is not None and mult > 1.0:
                    sym_split_bonuses.append((se.ex_date, mult))

        def _adj(row):
            o = float(row[5] if row[5] is not None else row[1])
            h = float(row[6] if row[6] is not None else row[2])
            lo = float(row[7] if row[7] is not None else row[3])
            c = float(row[8] if row[8] is not None else row[4])
            return o, h, lo, c, int(row[9] or 0), str(row[10] or "ADJUSTED")

        for ev in sym_events:
            if not recompute_existing and ev.event_id in existing_obs and existing_obs[ev.event_id].study_status == "COMPLETE":
                continue

            t0_d = ev.reaction_session_date
            t0_i = date_to_idx.get(t0_d)
            if t0_i is None:
                for offset_d in range(1, 5):
                    cand_i = date_to_idx.get(t0_d + timedelta(days=offset_d))
                    if cand_i is not None:
                        t0_i = cand_i
                        break
            if t0_i is None or t0_i < 6:
                stats["insufficient_studies"] += 1
                if ev.event_id not in existing_obs:
                    session.add(
                        StockEventWindowObservation(
                            event_id=ev.event_id,
                            instrument_id=inst.id,
                            symbol=sym,
                            canonical_event_key=ev.canonical_event_key,
                            source_event_group=ev.source_event_group,
                            reaction_session_date=t0_d,
                            study_version=STUDY_VERSION,
                            study_status="INSUFFICIENT_BARS",
                            sector_benchmark_id=bench_id,
                            reaction_archetype="NOT_EVALUABLE",
                            proxy_surprise_tier=ev.proxy_surprise_tier,
                        )
                    )
                continue

            ov_cnt = sum(1 for od in ev_t0_dates if od != t0_d and abs((od - t0_d).days) <= 7)
            ov_conf = ov_cnt >= 2

            _, _, _, c_tm1, _, adj_st_tm1 = _adj(bar_rows[t0_i - 1])
            raw_c_tm1 = float(bar_rows[t0_i - 1][4])
            o_t0, _, _, c_t0, _, _ = _adj(bar_rows[t0_i])

            # Corporate-Action Total Shareholder Return (TSR) Audit
            cash_div = 0.0
            div_yield_pct: float | None = None
            return_basis = "SPLIT_BONUS_ADJUSTED_PRICE"

            if ev.event_anchor_type == "EX_DATE":
                if ev.canonical_event_key in {"final_dividend", "interim_dividend", "special_dividend"}:
                    parsed_div = ev.cash_dividend_per_share or extract_cash_dividend_per_share(ev.headline)
                    if parsed_div is not None and parsed_div > 0 and c_tm1 > 0:
                        # 1. Convert as-declared pre-split rupee dividend onto Upstox back-adjusted close scale
                        subseq_mult = 1.0
                        for sb_date, sb_factor in sym_split_bonuses:
                            if sb_date > t0_d:
                                subseq_mult *= sb_factor
                        # 2. Apply local SPOS/adjusted_close-to-close ratio on T-1 (e.g., VEDL/HEGAM demerger scaling)
                        local_adj_ratio = (c_tm1 / raw_c_tm1) if raw_c_tm1 > 0 else 1.0
                        scaled_div = float(parsed_div) * local_adj_ratio / subseq_mult
                        cand_yield_pct = round((scaled_div / c_tm1) * 100.0, 3)
                        # 3. Guard against double-counting extraordinary (>2.5%) dividends already back-adjusted by vendor feed
                        if cand_yield_pct >= 2.5 and o_t0 >= (c_tm1 - 0.15 * scaled_div):
                            cash_div = 0.0
                            div_yield_pct = cand_yield_pct
                            return_basis = "VENDOR_EXTRAORDINARY_DIVIDEND_ALREADY_ADJUSTED"
                        else:
                            cash_div = scaled_div
                            div_yield_pct = cand_yield_pct
                            return_basis = "TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE"
                            stats["dividend_tsr_adjusted_count"] += 1
                    else:
                        # Dividend ex-date without parseable cash payout cannot be trusted as price-only!
                        return_basis = "ENTITLEMENT_UNADJUSTED_EXCLUDED"
                        stats["entitlement_unadjusted_excluded_count"] += 1
                elif ev.canonical_event_key in {"demerger", "spin_off", "rights_issue", "scheme_of_arrangement"}:
                    # Only economically valid if T-1 carries verified SPOS_ADJUSTED factor; otherwise mechanical spin-off drop!
                    if adj_st_tm1 != "SPOS_ADJUSTED":
                        return_basis = "ENTITLEMENT_UNADJUSTED_EXCLUDED"
                        stats["entitlement_unadjusted_excluded_count"] += 1
                elif ev.canonical_event_key in {"stock_split", "bonus_issue"}:
                    # Continuity sanity check: split/bonus must not show an unadjusted >35% mechanical cliff on T0
                    if c_tm1 > 0 and abs(o_t0 / c_tm1 - 1.0) >= 0.35:
                        return_basis = "ENTITLEMENT_UNADJUSTED_EXCLUDED"
                        stats["entitlement_unadjusted_excluded_count"] += 1

            sessions_payload: list[dict[str, Any]] = []
            car_nifty = 0.0
            car_sector = 0.0

            for rel in range(-5, 6):
                bi = t0_i + rel
                label = f"T{rel}" if rel < 0 else (f"T+{rel}" if rel > 0 else "T0")
                if bi < 1 or bi >= len(bar_rows):
                    sessions_payload.append({"offset": rel, "label": label, "status": "PENDING_FUTURE_SESSION" if rel > 0 else "MISSING"})
                    continue
                td = bar_rows[bi][0]
                o, h, lo, c, vol, _ = _adj(bar_rows[bi])
                _, _, _, prev_c, _, _ = _adj(bar_rows[bi - 1])
                raw_c = float(bar_rows[bi][4])
                raw_prev_c = float(bar_rows[bi - 1][4])
                raw_ret = ((raw_c / raw_prev_c) - 1.0) * 100.0 if raw_prev_c > 0 else 0.0

                # On ex-dividend T0, add cash dividend back to numerator so TSR reflects true shareholder return!
                if rel == 0 and cash_div > 0 and prev_c > 0:
                    adj_ret = (((c + cash_div) / prev_c) - 1.0) * 100.0
                    gap_pct = (((o + cash_div) / prev_c) - 1.0) * 100.0
                else:
                    adj_ret = ((c / prev_c) - 1.0) * 100.0 if prev_c > 0 else 0.0
                    gap_pct = ((o / prev_c) - 1.0) * 100.0 if prev_c > 0 else 0.0
                intra_pct = ((c / o) - 1.0) * 100.0 if o > 0 else 0.0

                n_ret = nifty_rets.get(td, 0.0)
                s_ret = sec_rets.get(td, n_ret)
                abn_n = adj_ret - n_ret
                abn_s = adj_ret - s_ret
                if rel >= 0:
                    car_nifty += abn_n
                    car_sector += abn_s
                # Cumulative return from T-1 close (dividend-inclusive for rel >= 0)
                cum_num = (c + cash_div) if (rel >= 0 and cash_div > 0) else c
                cum_stock_from_tm1 = ((cum_num / c_tm1) - 1.0) * 100.0 if c_tm1 > 0 else 0.0

                prior_vols = [int(bar_rows[j][9] or 0) for j in range(max(0, bi - 20), bi) if int(bar_rows[j][9] or 0) > 0]
                rvol = round(vol / (sum(prior_vols) / len(prior_vols)), 2) if len(prior_vols) >= 5 and vol > 0 else None
                dp = deliv_map.get(td)
                dp_ratio = round(dp / stock_deliv_med, 2) if (dp is not None and stock_deliv_med and stock_deliv_med > 0) else None

                sessions_payload.append({
                    "offset": rel,
                    "label": label,
                    "trade_date": td.isoformat(),
                    "status": "AVAILABLE",
                    "close_adj": round(c, 2),
                    "raw_return_pct": round(raw_ret, 2),
                    "adj_return_pct": round(adj_ret, 2),
                    "cum_return_from_tm1_pct": round(cum_stock_from_tm1, 2),
                    "gap_pct": round(gap_pct, 2),
                    "intraday_pct": round(intra_pct, 2),
                    "nifty_return_pct": round(n_ret, 2),
                    "sector_return_pct": round(s_ret, 2),
                    "abn_nifty_pct": round(abn_n, 2),
                    "abn_sector_pct": round(abn_s, 2),
                    "car_nifty_pct": round(car_nifty, 2) if rel >= 0 else None,
                    "car_sector_pct": round(car_sector, 2) if rel >= 0 else None,
                    "rel_vol_20d": rvol,
                    "delivery_pct": round(dp, 1) if dp is not None else None,
                    "delivery_vs_median": dp_ratio,
                })

            by_off = {s["offset"]: s for s in sessions_payload if s.get("status") == "AVAILABLE"}
            has_t5 = 5 in by_off
            study_status = "COMPLETE" if has_t5 else "PENDING_FUTURE_SESSIONS"
            if has_t5:
                stats["complete_studies"] += 1
            else:
                stats["pending_studies"] += 1

            _, _, _, c_tm6, _, _ = _adj(bar_rows[t0_i - 6])
            pre_run = round((c_tm1 / c_tm6 - 1.0) * 100.0, 2) if c_tm6 > 0 else None
            pre_n = sum(by_off[k]["nifty_return_pct"] for k in range(-5, 0) if k in by_off)
            pre_abn = round(pre_run - pre_n, 2) if pre_run is not None else None

            s0 = by_off.get(0)
            d0_gap = s0["gap_pct"] if s0 else None
            d0_intra = s0["intraday_pct"] if s0 else None
            d0_ret = s0["adj_return_pct"] if s0 else None
            d0_abn_n = s0["abn_nifty_pct"] if s0 else None
            d0_abn_s = s0["abn_sector_pct"] if s0 else None
            d0_rvol = s0["rel_vol_20d"] if s0 else None
            d0_dp = s0["delivery_pct"] if s0 else None
            d0_dp_r = s0["delivery_vs_median"] if s0 else None

            t1_ret = by_off[1]["adj_return_pct"] if 1 in by_off else None
            t1_t3 = round((_adj(bar_rows[t0_i + 3])[3] / c_t0 - 1.0) * 100.0, 2) if (t0_i + 3 < len(bar_rows) and c_t0 > 0) else None
            t0_t5 = round((((_adj(bar_rows[t0_i + 5])[3] + cash_div) / c_tm1) - 1.0) * 100.0, 2) if (has_t5 and c_tm1 > 0) else None
            t1_t5 = round((_adj(bar_rows[t0_i + 5])[3] / c_t0 - 1.0) * 100.0, 2) if (has_t5 and c_t0 > 0) else None
            t0_t5_abn_n = round(sum(by_off[k]["abn_nifty_pct"] for k in range(0, 6)), 2) if has_t5 else None
            t0_t5_abn_s = round(sum(by_off[k]["abn_sector_pct"] for k in range(0, 6)), 2) if has_t5 else None
            t1_t5_abn_n = round(sum(by_off[k]["abn_nifty_pct"] for k in range(1, 6)), 2) if has_t5 else None

            mfe_t5 = mae_t5 = None
            gap_held = gap_filled = None
            if t0_i + 1 < len(bar_rows) and c_t0 > 0:
                fut_rows = bar_rows[t0_i + 1 : min(len(bar_rows), t0_i + 6)]
                if has_t5:
                    mfe_t5 = round((max(_adj(fr)[1] for fr in fut_rows) / c_t0 - 1.0) * 100.0, 2)
                    mae_t5 = round((min(_adj(fr)[2] for fr in fut_rows) / c_t0 - 1.0) * 100.0, 2)
                if d0_gap is not None and abs(d0_gap) >= 1.0:
                    f3 = bar_rows[t0_i + 1 : min(len(bar_rows), t0_i + 4)]
                    ref_parity = max(0.05, c_tm1 - cash_div)
                    if d0_gap > 0 and f3:
                        gap_filled = any(_adj(fr)[2] <= ref_parity for fr in f3)
                        gap_held = not gap_filled
                    elif d0_gap < 0 and f3:
                        gap_filled = any(_adj(fr)[1] >= ref_parity for fr in f3)
                        gap_held = not gap_filled

            vol_exp = (d0_rvol is not None and d0_rvol >= 1.5) or (1 in by_off and (by_off[1]["rel_vol_20d"] or 0) >= 1.5)
            deliv_exp = (d0_dp_r is not None and d0_dp_r >= 1.1) or (1 in by_off and (by_off[1]["delivery_vs_median"] or 0) >= 1.1)
            mkt_reg = idx_regime.get(bar_rows[t0_i][0], "SIDEWAYS_MIXED")
            arch = _classify_event_archetype(
                pre_run=pre_run, day0_gap=d0_gap, day0_ret=d0_ret, t1_t3=t1_t3, t1_t5=t1_t5,
                t0_t5_abn=t0_t5_abn_n, gap_held=gap_held, gap_filled=gap_filled,
                overlap_confounded=ov_conf, return_basis=return_basis,
            )

            obs = existing_obs.get(ev.event_id)
            if obs is None:
                obs = StockEventWindowObservation(
                    event_id=ev.event_id,
                    instrument_id=inst.id,
                    symbol=sym,
                    canonical_event_key=ev.canonical_event_key,
                    source_event_group=ev.source_event_group,
                    reaction_session_date=t0_d,
                    study_version=STUDY_VERSION,
                    study_status=study_status,
                )
                session.add(obs)
                existing_obs[ev.event_id] = obs

            obs.study_status = study_status
            obs.pre_run_t5_t1_pct = pre_run
            obs.pre_run_abn_nifty_pct = pre_abn
            obs.day0_gap_pct = d0_gap
            obs.day0_intraday_pct = d0_intra
            obs.day0_return_pct = d0_ret
            obs.day0_abn_nifty_pct = d0_abn_n
            obs.day0_abn_sector_pct = d0_abn_s
            obs.day0_rel_vol_20d = d0_rvol
            obs.day0_delivery_pct = d0_dp
            obs.day0_delivery_vs_med = d0_dp_r
            obs.t1_return_pct = t1_ret
            obs.t1_t3_return_pct = t1_t3
            obs.t0_t5_return_pct = t0_t5
            obs.t1_t5_return_pct = t1_t5
            obs.t0_t5_abn_nifty_pct = t0_t5_abn_n
            obs.t0_t5_abn_sector_pct = t0_t5_abn_s
            obs.t1_t5_abn_nifty_pct = t1_t5_abn_n
            obs.mfe_t5_pct = mfe_t5
            obs.mae_t5_pct = mae_t5
            obs.gap_held = gap_held
            obs.gap_filled_within_3d = gap_filled
            obs.volume_expanded = vol_exp
            obs.delivery_expanded = deliv_exp
            obs.market_regime = mkt_reg
            obs.sector_benchmark_id = bench_id
            obs.overlap_count = ov_cnt
            obs.overlap_confounded = ov_conf
            obs.reaction_archetype = arch
            obs.return_basis = return_basis
            obs.cash_dividend_yield_pct = div_yield_pct
            obs.proxy_surprise_tier = ev.proxy_surprise_tier
            obs.sessions_json = json.dumps(sessions_payload)
            stats["events_processed"] += 1

    session.commit()
    return stats
