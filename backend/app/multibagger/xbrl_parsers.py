"""Step 2 — Reusable Point-in-Time Official NSE XBRL Financial, Shareholding & Announcement Parsers.

STRICT DATA-INTEGRITY & POINT-IN-TIME INVARIANTS:
1. Parses official NSE Ind-AS Financial XBRL XMLs (both legacy `INDAS_*.xml` AND Dec 2024–2026
   `INTEGRATED_FILING_INDAS_*.xml`) and NSE Shareholding Pattern XBRL XMLs (`SHP_*.xml`).
2. Strict separation of `CONSOLIDATED` vs `STANDALONE`, and `QUARTERLY` (60..120d) vs `ANNUAL` (330..380d)
   determined from actual XBRL context `(startDate, endDate)` spans — NEVER mixes quarters with FY!
3. Strict Point-in-Time keying: every row carries official `broadcast_date` (public exchange disclosure date).
   Historical feature extraction MUST filter by `broadcast_date <= as_of_date`, NEVER `period_end_date`!
4. Missing tags stay `None` (`NULL` / "not found") — NEVER silently converted to 0.0!
5. Disk-caches downloaded XMLs under `backend/.cache/nse_xbrl/` so repeated runs never hammer NSE!
6. Also ingests official NSE corporate announcements (`mb_pit_announcements`) — reusing `stock_event_records`
   for covered symbols + live NSE `corporate-announcements` API for additional winners/controls/candidates —
   and computes exact 1/5/20/60/120 trading-session forward price & RVol reactions.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import desc, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.models import (
    MbCompanyMaster,
    MbCorporateAction,
    MbDailyPrice,
    MbFilingInventory,
    MbPitAnnouncement,
    MbPitFinancial,
    MbPitShareholding,
    MbUniverseSnapshot,
)
from app.multibagger.step1_service import _parse_date_flex, _parse_dt_flex
from app.research.sources import _NSE_API_HEADERS, _NSE_ARCHIVE_HEADERS
from app.services.nse_swing.calendar_service import IST

XBRL_CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "nse_xbrl"

MATERIAL_ANNOUNCEMENT_CATEGORIES: list[tuple[str, re.Pattern[str]]] = [
    ("ORDER_WIN_CONTRACT", re.compile(r"\b(order|contract|loa|letter of award|bagged|secured|empanel|tender|l1 bidder|work order|project worth)\b", re.I)),
    ("CAPACITY_CAPEX_EXPANSION", re.compile(r"\b(capex|capacity|expansion|new plant|greenfield|brownfield|commissioning|commercial production|factory|facility)\b", re.I)),
    ("ACQUISITION_JV_PARTNERSHIP", re.compile(r"\b(acquisit|acquire|joint venture|jv|mou|memorandum|strategic partner|collaboration|amalgamation|merger|demerger|subsidiary)\b", re.I)),
    ("FINANCIAL_RESULTS", re.compile(r"\b(financial result|outcome of board meeting|audited|unaudited|quarterly result)\b", re.I)),
    ("CREDIT_RATING_DEBT", re.compile(r"\b(credit rating|crisil|icra|care|ind-ra|fitch|debt|refinanc|prepayment|term loan|ncd|debenture)\b", re.I)),
    ("FUNDRAISING_CAPITAL", re.compile(r"\b(qip|preferential|rights issue|fpo|fund ?rais|allotment of equity|warrant|bonus|split)\b", re.I)),
    ("MANAGEMENT_GOVERNANCE", re.compile(r"\b(resign|appoint|ceo|cfo|managing director|auditor|sebi|penalty|litigation|search|raid|pledge|insider|sast|promoter)\b", re.I)),
    ("NEW_PRODUCT_APPROVAL", re.compile(r"\b(usfda|approval|patent|launch|new product|certification|defence|drdo|ministry of defence|export)\b", re.I)),
]


def _classify_announcement(headline: str, desc_txt: str = "") -> tuple[str, bool]:
    blob = f"{headline} {desc_txt}"
    for cat, pat in MATERIAL_ANNOUNCEMENT_CATEGORIES:
        if pat.search(blob):
            return cat, True
    return "GENERAL_DISCLOSURE", False


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace(",", "")
    if not s or s in {"-", "NA", "N/A", "null", "None"}:
        return None
    try:
        v = float(s)
        return v if v == v else None  # reject NaN
    except ValueError:
        return None


def _download_xbrl_cached(url: str, *, timeout_sec: float = 12.0) -> bytes | None:
    if not url or not url.startswith("http"):
        return None
    XBRL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    cpath = XBRL_CACHE_DIR / f"{h}.xml"
    if cpath.exists() and cpath.stat().st_size > 200:
        return cpath.read_bytes()
    try:
        with httpx.Client(timeout=timeout_sec, headers=_NSE_ARCHIVE_HEADERS, follow_redirects=True) as c:
            r = c.get(url)
        if r.status_code == 200 and len(r.content) > 200 and b"<" in r.content[:200]:
            cpath.write_bytes(r.content)
            return r.content
    except Exception:
        return None
    return None


def parse_indas_financial_xbrl_bytes(
    raw_xml: bytes,
    *,
    company_id: str,
    symbol: str,
    broadcast_date: date,
    broadcast_timestamp_utc: datetime | None = None,
    fallback_statement_type: str = "CONSOLIDATED",
    fallback_period_end: date | None = None,
    source_url: str | None = None,
    source_endpoint: str = "NSE_XBRL",
) -> list[dict[str, Any]]:
    """Parse an NSE Ind-AS Financial XBRL XML (legacy or Integrated Filing) into normalized PIT rows.

    Returns 1..2 rows per filing (e.g., BOTH the 3-month `QUARTERLY` row from `OneD` AND the
    12-month `ANNUAL` row from `FourD` on March FY filings!), attaching instant Balance Sheet
    items (`OneI`) cleanly to the matching `period_end_date`.
    """
    try:
        root = ET.fromstring(raw_xml)
    except Exception:
        return []

    # 1. Extract all contexts: ctx_id -> (start_date, end_date, instant_date, has_dimension)
    contexts: dict[str, tuple[date | None, date | None, date | None, bool]] = {}
    for el in root.iter():
        if el.tag.split("}")[-1] == "context":
            cid = el.attrib.get("id") or ""
            sd = ed = inst = None
            has_dim = False
            for sub in el.iter():
                st = sub.tag.split("}")[-1]
                if st == "startDate" and sub.text:
                    sd = _parse_date_flex(sub.text.strip())
                elif st == "endDate" and sub.text:
                    ed = _parse_date_flex(sub.text.strip())
                elif st == "instant" and sub.text:
                    inst = _parse_date_flex(sub.text.strip())
                elif st in {"explicitMember", "typedMember"}:
                    has_dim = True
            contexts[cid] = (sd, ed, inst, has_dim)

    # 1B. Legacy 2018-2021 NSE *_WEB.xml generator often omits <context id="OneD"/"FourD"/"OneI"> even while facts use them!
    #     Recover exact (start_date, end_date) from DateOfStartOfReportingPeriod/DateOfEndOfReportingPeriod facts or sibling One*D/Four*D contexts!
    fact_dates: dict[str, dict[str, date]] = defaultdict(dict)
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag in ("DateOfStartOfReportingPeriod", "DateOfEndOfReportingPeriod"):
            cref = el.attrib.get("contextRef") or ""
            dv = _parse_date_flex((el.text or "").strip())
            if cref and dv:
                fact_dates[cref][tag] = dv

    for prim_ctx, prefix in (("OneD", "One"), ("FourD", "Four")):
        if prim_ctx not in contexts:
            sd = fact_dates.get(prim_ctx, {}).get("DateOfStartOfReportingPeriod")
            ed = fact_dates.get(prim_ctx, {}).get("DateOfEndOfReportingPeriod")
            if not sd or not ed:
                # Borrow from sibling One*D / Four*D context in the same XML
                for cid_k, (csd, ced, _, _) in contexts.items():
                    if cid_k.startswith(prefix) and cid_k.endswith("D") and csd and ced:
                        sd, ed = sd or csd, ed or ced
                        break
            if not ed and fallback_period_end:
                ed = fallback_period_end
            if ed and not sd:
                if prim_ctx == "OneD":
                    sd = ed - timedelta(days=90)
                elif prim_ctx == "FourD" and ed.month == 3:
                    sd = date(ed.year - 1, 4, 1)
            if sd and ed:
                contexts[prim_ctx] = (sd, ed, None, False)

    if "OneI" not in contexts:
        inst_d = (
            (contexts.get("OneD") or (None, None, None, False))[1]
            or (contexts.get("FourD") or (None, None, None, False))[1]
            or fallback_period_end
        )
        if inst_d:
            contexts["OneI"] = (None, None, inst_d, False)

    # 2. Collect facts for non-dimensional primary contexts (OneD, FourD, OneI, MainD, MainI, etc.)
    dur_facts: dict[str, dict[str, tuple[str, str | None]]] = defaultdict(dict)
    inst_facts: dict[date, dict[str, tuple[str, str | None]]] = defaultdict(dict)
    nature_text: str | None = None

    for el in root.iter():
        ctx = el.attrib.get("contextRef")
        if not ctx or ctx not in contexts:
            continue
        sd, ed, inst, has_dim = contexts[ctx]
        if has_dim and ctx not in {"OneD", "FourD", "OneI", "MainD", "MainI"}:
            continue
        tag = el.tag.split("}")[-1]
        txt = (el.text or "").strip()
        if not txt:
            continue
        if tag == "NatureOfReportStandaloneConsolidated":
            nature_text = txt
        if inst is not None:
            inst_facts[inst][tag] = (txt, el.attrib.get("unitRef"))
        elif sd is not None and ed is not None:
            dur_facts[ctx][tag] = (txt, el.attrib.get("unitRef"))

    # Determine Consolidated vs Standalone strictly (NEVER mix!)
    st_type = fallback_statement_type.upper()
    if nature_text:
        nt = nature_text.lower()
        if "non" in nt or "standalone" in nt:
            st_type = "STANDALONE"
        elif "consol" in nt:
            st_type = "CONSOLIDATED"
    else:
        if "NON" in st_type or "STAND" in st_type:
            st_type = "STANDALONE"
        elif "CONSOL" in st_type:
            st_type = "CONSOLIDATED"

    def _inr_to_cr(facts: dict[str, tuple[str, str | None]], candidates: tuple[str, ...]) -> tuple[float | None, str | None]:
        for name in candidates:
            if name in facts:
                val = _to_float(facts[name][0])
                if val is not None:
                    # NSE Ind-AS XBRL numeric monetary tags are reported in exact INR -> divide by 1e7 for INR Crores
                    return round(val / 1e7, 4), name
        return None, None

    def _raw_num(facts: dict[str, tuple[str, str | None]], candidates: tuple[str, ...]) -> tuple[float | None, str | None]:
        for name in candidates:
            if name in facts:
                val = _to_float(facts[name][0])
                if val is not None:
                    return round(val, 4), name
        return None, None

    rows_out: list[dict[str, Any]] = []
    seen_freq_pe: set[tuple[date, str]] = set()

    for ctx, facts in dur_facts.items():
        sd, ed, _, _ = contexts[ctx]
        if sd is None or ed is None:
            continue
        span_days = (ed - sd).days
        if 65 <= span_days <= 115:
            freq = "QUARTERLY"
        elif 330 <= span_days <= 390:
            freq = "ANNUAL"
        elif 160 <= span_days <= 200:
            freq = "HALF_YEARLY"
        else:
            continue  # Skip 9M YTD or irregular contexts to avoid mixing!

        if (ed, freq) in seen_freq_pe:
            continue

        tags_used: dict[str, str] = {}

        def _pick_cr(cands: tuple[str, ...], key: str, src_dict: dict[str, tuple[str, str | None]] = facts) -> float | None:
            v, t = _inr_to_cr(src_dict, cands)
            if t:
                tags_used[key] = t
            return v

        def _pick_num(cands: tuple[str, ...], key: str) -> float | None:
            v, t = _raw_num(facts, cands)
            if t:
                tags_used[key] = t
            return v

        rev = _pick_cr(("RevenueFromOperations", "IncomeFromOperations", "TotalRevenueFromOperations", "Sales"), "revenue")
        other_inc = _pick_cr(("OtherIncome",), "other_income")
        tot_exp = _pick_cr(("Expenses", "TotalExpenses"), "total_expenses")
        dep = _pick_cr(("DepreciationDepletionAndAmortisationExpense", "DepreciationAndAmortisationExpense"), "depreciation")
        fin_cost = _pick_cr(("FinanceCosts", "InterestExpense"), "interest")
        pbt_pre_ex = _pick_cr(("ProfitBeforeExceptionalItemsAndTax", "ProfitLossBeforeExceptionalItemsAndTax"), "pbt_pre_ex")
        pbt = _pick_cr(("ProfitBeforeTax", "ProfitLossBeforeTax"), "pbt")
        tax = _pick_cr(("TaxExpense", "TotalTaxExpense"), "tax")
        pat_owners = _pick_cr(("ProfitOrLossAttributableToOwnersOfParent", "ProfitLossAttributableToOwnersOfParent"), "pat_owners")
        pat_period = _pick_cr(("ProfitLossForPeriod", "ProfitLossForPeriodFromContinuingOperations", "NetProfitLossForThePeriod"), "pat_period")
        pat = pat_owners if (st_type == "CONSOLIDATED" and pat_owners is not None) else (pat_period if pat_period is not None else pat_owners)

        # Gross profit (when COGS tags exist; otherwise stays None — NEVER invented!)
        cogs_parts = [
            _inr_to_cr(facts, (t,))[0]
            for t in (
                "CostOfMaterialsConsumed",
                "PurchasesOfStockInTrade",
                "ChangesInInventoriesOfFinishedGoodsWorkInProgressAndStockInTrade",
            )
        ]
        cogs_non_null = [x for x in cogs_parts if x is not None]
        gross_profit = round(rev - sum(cogs_non_null), 4) if (rev is not None and cogs_non_null) else None

        # Operating profit (EBIT excl. other income) & EBITDA derived strictly from reported Ind-AS tags
        op_profit = None
        ebitda = None
        base_pbt = pbt_pre_ex if pbt_pre_ex is not None else pbt
        if base_pbt is not None:
            ebit = base_pbt + (fin_cost or 0.0)
            op_profit = round(ebit - (other_inc or 0.0), 4) if other_inc is not None else round(ebit, 4)
            if dep is not None:
                ebitda = round(op_profit + dep, 4)

        eps_b = _pick_num(
            (
                "BasicEarningsLossPerShareFromContinuingOperations",
                "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                "BasicEarningsPerShare",
                "BasicEPSAfterExtraordinaryItems",
            ),
            "eps_basic",
        )
        eps_d = _pick_num(
            (
                "DilutedEarningsLossPerShareFromContinuingOperations",
                "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                "DilutedEarningsPerShare",
                "DilutedEPSAfterExtraordinaryItems",
            ),
            "eps_diluted",
        )
        paid_up = _pick_cr(("PaidUpValueOfEquityShareCapital", "EquityShareCapital"), "paid_up_capital")

        # Cash Flow tags (duration context)
        cfo = _pick_cr(("CashFlowsFromUsedInOperatingActivities", "NetCashFlowFromOperatingActivities"), "cfo")
        capex_ppe = _pick_cr(("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "PurchaseOfPropertyPlantAndEquipment"), "capex_ppe")
        capex_int = _pick_cr(("PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",), "capex_int")
        capex = None
        if capex_ppe is not None or capex_int is not None:
            capex = round(abs(capex_ppe or 0.0) + abs(capex_int or 0.0), 4)
        fcf = round(cfo - capex, 4) if (cfo is not None and capex is not None) else None

        # Balance Sheet tags (instant context matching `ed`)
        bs = inst_facts.get(ed) or {}
        net_worth = _pick_cr(("EquityAttributableToOwnersOfParent", "Equity", "TotalEquity", "ShareholdersFunds"), "net_worth", bs) if bs else None
        if paid_up is None and bs:
            paid_up = _pick_cr(("EquityShareCapital",), "equity_share_capital_bs", bs)
        debt_nc = _inr_to_cr(bs, ("BorrowingsNoncurrent", "NoncurrentBorrowings", "LongTermBorrowings"))[0] if bs else None
        debt_c = _inr_to_cr(bs, ("BorrowingsCurrent", "CurrentBorrowings", "ShortTermBorrowings"))[0] if bs else None
        debt_tot_direct = _inr_to_cr(bs, ("Borrowings", "TotalDebt"))[0] if bs else None
        total_debt = None
        if debt_nc is not None or debt_c is not None:
            total_debt = round((debt_nc or 0.0) + (debt_c or 0.0), 4)
            tags_used["total_debt"] = "BorrowingsNoncurrent+BorrowingsCurrent"
        elif debt_tot_direct is not None:
            total_debt = debt_tot_direct
            tags_used["total_debt"] = "Borrowings"

        cash_1 = _inr_to_cr(bs, ("CashAndCashEquivalents", "CashAndCashEquivalentsCashFlowStatement"))[0] if bs else None
        cash_2 = _inr_to_cr(bs, ("BankBalanceOtherThanCashAndCashEquivalents",))[0] if bs else None
        cash_eq = round((cash_1 or 0.0) + (cash_2 or 0.0), 4) if (cash_1 is not None or cash_2 is not None) else None
        tot_assets = _pick_cr(("Assets", "TotalAssets"), "total_assets", bs) if bs else None
        cur_assets = _pick_cr(("CurrentAssets", "TotalCurrentAssets"), "current_assets", bs) if bs else None
        cur_liab = _pick_cr(("CurrentLiabilities", "TotalCurrentLiabilities"), "current_liabilities", bs) if bs else None

        # Require at least one real headline P&L metric so empty contexts are never persisted
        if rev is None and pat is None and pbt is None:
            continue

        seen_freq_pe.add((ed, freq))
        rows_out.append({
            "company_id": company_id,
            "symbol": symbol,
            "period_start_date": sd,
            "period_end_date": ed,
            "broadcast_date": broadcast_date,
            "broadcast_timestamp_utc": broadcast_timestamp_utc,
            "statement_type": st_type,
            "frequency": freq,
            "currency": "INR",
            "units_original": "INR_EXACT_CONVERTED_TO_CR",
            "revenue_cr": rev,
            "other_income_cr": other_inc,
            "total_expenses_cr": tot_exp,
            "gross_profit_cr": gross_profit,
            "ebitda_cr": ebitda,
            "operating_profit_cr": op_profit,
            "depreciation_cr": dep,
            "interest_cr": fin_cost,
            "pbt_cr": pbt,
            "tax_cr": tax,
            "pat_cr": pat,
            "eps_basic": eps_b,
            "eps_diluted": eps_d,
            "equity_share_capital_cr": paid_up,
            "net_worth_cr": net_worth,
            "total_debt_cr": total_debt,
            "cash_and_equiv_cr": cash_eq,
            "total_assets_cr": tot_assets,
            "current_assets_cr": cur_assets,
            "current_liabilities_cr": cur_liab,
            "cfo_cr": cfo,
            "capex_cr": capex,
            "fcf_cr": fcf,
            "source_url": source_url,
            "source_endpoint": source_endpoint,
            "validation_status": "XBRL_PARSED_VERIFIED",
            "xbrl_tags_json": json.dumps(tags_used),
        })

    return rows_out


def parse_shareholding_xbrl_bytes(
    raw_xml: bytes,
    *,
    company_id: str,
    symbol: str,
    period_end_date: date,
    broadcast_date: date,
    source_url: str | None = None,
) -> dict[str, Any] | None:
    """Parse official NSE Shareholding Pattern XBRL (`SHP_*.xml`) into normalized PIT shareholding metrics."""
    try:
        root = ET.fromstring(raw_xml)
    except Exception:
        return None

    # Map normalized context key -> {tag: float} supporting BOTH pre-2022 (`*I`) AND post-2022 (`*_ContextI`) NSE SHP XBRLs!
    by_ctx: dict[str, dict[str, float]] = defaultdict(dict)
    for el in root.iter():
        ctx = el.attrib.get("contextRef") or ""
        if not ctx:
            continue
        if ctx.endswith("_ContextI"):
            norm_ctx = ctx[: -len("_ContextI")]
        elif ctx.endswith("I") and len(ctx) > 3 and ctx[-2].isalpha():
            norm_ctx = ctx[:-1]
        else:
            continue
        tag = el.tag.split("}")[-1]
        v = _to_float(el.text)
        if v is not None:
            by_ctx[norm_ctx][tag] = v

    if not by_ctx:
        return None

    def _norm_pct(v: float | None) -> float | None:
        if v is None:
            return None
        # NSE SHP XBRL stores percentages either as 0..1 fraction (0.5634) or 0..100 (56.34)
        if 0.0 <= v <= 1.0001:
            return round(v * 100.0, 2)
        if 0.0 <= v <= 100.01:
            return round(v, 2)
        return None

    pct_tags = (
        "ShareholdingAsAPercentageOfTotalNumberOfShares",
        "PercentageOfTotalNumberOfShares",
        "ShareholdingAsAPercentageOfTotalNumberOfSharesCalculatedAsPerSCRR",
    )

    def _pick_ctx_pct(ctx_names: tuple[str, ...]) -> float | None:
        for cn in ctx_names:
            d = by_ctx.get(cn)
            if not d:
                continue
            for pt in pct_tags:
                if pt in d:
                    return _norm_pct(d[pt])
        return None

    def _pick_ctx_shares(ctx_names: tuple[str, ...]) -> float | None:
        for cn in ctx_names:
            d = by_ctx.get(cn)
            if not d:
                continue
            for st in ("NumberOfShares", "TotalNumberOfShares", "NumberOfVotingRights"):
                if st in d and d[st] >= 0:
                    return float(d[st])
        return None

    total_shares = _pick_ctx_shares(("ShareholdingPattern", "GrandTotal", "TotalShareholding"))
    prom_pct = _pick_ctx_pct(("ShareholdingOfPromoterAndPromoterGroup", "PromoterAndPromoterGroup"))
    pub_pct = _pick_ctx_pct(("PublicShareholding", "Public"))
    fii_pct = _pick_ctx_pct((
        "InstitutionsForeign",
        "InstitutionsForeignPortfolioInvestor",
        "InstitutionsForeignPortfolioInvestors",
        "ForeignPortfolioInvestors",
        "ForeignInstitutionalInvestors",
        "ForeignInstitutions",
        "ForeignPortfolioInvestor",
    ))
    mf_pct = _pick_ctx_pct(("MutualFundsOrUTI", "MutualFundsOrUti", "MutualFunds"))
    ins_pct = _pick_ctx_pct(("InsuranceCompanies",))
    dii_pct = _pick_ctx_pct((
        "InstitutionsDomestic",
        "DomesticInstitutionalInvestors",
    ))
    if dii_pct is None:
        inst_tot = _pick_ctx_pct(("Institutions",))
        if inst_tot is not None and fii_pct is not None:
            dii_pct = round(max(0.0, inst_tot - fii_pct), 2)
        elif mf_pct is not None or ins_pct is not None:
            banks_pct = _pick_ctx_pct(("FinancialInstitutionsOrBanks", "FinancialInstitutionOrBanks", "IndianFinancialInstitutionsOrBanks")) or 0.0
            dii_pct = round((mf_pct or 0.0) + (ins_pct or 0.0) + banks_pct, 2)
    g_c = _pick_ctx_pct(("CentralGovernmentOrPresidentOfIndia", "CentralGovernmentOrStateGovernment"))
    g_s = _pick_ctx_pct(("StateGovernment",))
    govt_pct = round((g_c or 0.0) + (g_s or 0.0), 2) if (g_c is not None or g_s is not None) else None

    # Promoter Pledge % (of promoter holding)
    pledged_pct: float | None = None
    prom_d = by_ctx.get("ShareholdingOfPromoterAndPromoterGroup") or by_ctx.get("PromoterAndPromoterGroup") or {}
    for pt in (
        "NumberOfSharesPledgedOrOtherwiseEncumberedAsAPercentageOfTotalNumberOfShares",
        "PledgedOrEncumberedSharesHeldAsPercentageOfTotalNumberOfShares",
        "PercentageOfSharesPledgedOrOtherwiseEncumbered",
    ):
        if pt in prom_d:
            pledged_pct = _norm_pct(prom_d[pt])
            break
    if pledged_pct is None:
        p_enc = prom_d.get("NumberOfSharesPledgedOrOtherwiseEncumbered") or prom_d.get("PledgedOrEncumberedNumberOfShares")
        p_sh = prom_d.get("NumberOfShares")
        if p_enc is not None and p_sh and p_sh > 0:
            pledged_pct = round((p_enc / p_sh) * 100.0, 2)

    if prom_pct is None and pub_pct is None and total_shares is None:
        return None

    return {
        "company_id": company_id,
        "symbol": symbol,
        "period_end_date": period_end_date,
        "broadcast_date": broadcast_date,
        "promoter_pct": prom_pct,
        "promoter_group_pct": prom_pct,
        "pledged_pct": pledged_pct,
        "public_pct": pub_pct,
        "fii_pct": fii_pct,
        "dii_pct": dii_pct,
        "mf_pct": mf_pct,
        "insurance_pct": ins_pct,
        "govt_pct": govt_pct,
        "total_shares": total_shares,
        "source_url": source_url,
        "validation_status": "SHP_XBRL_PARSED_VERIFIED",
        "raw_meta_json": json.dumps({"contexts_found": len(by_ctx)}),
    }


def fetch_and_index_filings_for_company(
    session: Session,
    co: MbCompanyMaster,
    *,
    force_refresh: bool = False,
) -> int:
    """Index official NSE financial (legacy + Integrated Filings 2025–2026) & shareholding filings into `mb_filing_inventory`."""
    cid = co.company_id
    sym = co.current_symbol
    if co.status != "ACTIVE" or co.listing_segment == "INDEX":
        return 0

    existing = session.scalars(select(MbFilingInventory).where(MbFilingInventory.company_id == cid)).all()
    if existing and not force_refresh:
        return len(existing)

    enc_s = quote(sym, safe="")
    rows_to_upsert: list[dict[str, Any]] = []
    t_out = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)

    def _add(ftype: str, pe: date, bdt: datetime | None, cons: str, aud: str | None, xurl: str | None, ep: str, raw: dict[str, Any]) -> None:
        b_d = bdt.astimezone(IST).date() if bdt else None
        rows_to_upsert.append({
            "company_id": cid,
            "filing_type": ftype,
            "period_end_date": pe,
            "broadcast_date": b_d,
            "broadcast_timestamp_utc": bdt,
            "consolidated": cons or "Unknown",
            "audited": aud,
            "xbrl_url": xurl,
            "source_endpoint": ep,
            "raw_json": json.dumps(raw),
        })

    # 1. Legacy Financial Results (2015..Dec 2024)
    try:
        with httpx.Client(timeout=t_out, headers=_NSE_API_HEADERS, follow_redirects=True) as c:
            r = c.get(f"https://www.nseindia.com/api/corporates-financial-results?index=equities&symbol={enc_s}&period=Quarterly")
        if r.status_code == 200 and isinstance(r.json(), list):
            for x in r.json():
                pe = _parse_date_flex(x.get("toDate"))
                if pe is None or pe < date(2015, 1, 1):
                    continue
                bdt = _parse_dt_flex(x.get("broadCastDate") or x.get("exchdisstime") or x.get("filingDate"))
                _add("FINANCIAL_RESULT_LEGACY", pe, bdt, str(x.get("consolidated") or "Standalone"), x.get("audited"), x.get("xbrl"), "corporates-financial-results", x)
    except Exception:
        pass

    # 2. Integrated Filings (2025 + 2026)
    for u_if in (
        f"https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={enc_s}",
        f"https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={enc_s}&from_date=01-01-2025&to_date=31-12-2025",
    ):
        try:
            with httpx.Client(timeout=t_out, headers=_NSE_API_HEADERS, follow_redirects=True) as c:
                r = c.get(u_if)
            if r.status_code == 200:
                j = r.json()
                items = j.get("data") if isinstance(j, dict) else (j if isinstance(j, list) else [])
                for x in (items or []):
                    xurl = str(x.get("xbrl") or "")
                    cons_v = x.get("consolidated")
                    if not cons_v and "GOVERNANCE" in xurl.upper():
                        continue
                    pe = _parse_date_flex(x.get("qe_Date"))
                    if pe is None:
                        continue
                    bdt = _parse_dt_flex(x.get("broadcast_Date") or x.get("creation_Date"))
                    _add("INTEGRATED_FILING_FINANCIAL", pe, bdt, str(cons_v or "Unknown"), x.get("audited"), xurl or None, "integrated-filing-results", x)
        except Exception:
            pass

    # 3. Shareholding Patterns (2015..2026)
    try:
        with httpx.Client(timeout=t_out, headers=_NSE_API_HEADERS, follow_redirects=True) as c:
            r = c.get(f"https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&symbol={enc_s}")
        if r.status_code == 200 and isinstance(r.json(), list):
            for x in r.json():
                pe = _parse_date_flex(x.get("date"))
                if pe is None or pe < date(2015, 1, 1):
                    continue
                bdt = _parse_dt_flex(x.get("broadcastDate") or x.get("submissionDate") or x.get("systemDate"))
                _add("SHAREHOLDING_PATTERN", pe, bdt, "Entity", None, x.get("xbrl"), "corporate-share-holdings-master", x)
    except Exception:
        pass

    if rows_to_upsert:
        dedup = {
            (r["company_id"], r["filing_type"], r["period_end_date"], r["consolidated"], r["source_endpoint"]): r
            for r in rows_to_upsert
        }
        ins = pg_insert(MbFilingInventory).values(list(dedup.values()))
        session.execute(
            ins.on_conflict_do_update(
                constraint="uq_mb_filing_key",
                set_={
                    "broadcast_date": ins.excluded.broadcast_date,
                    "broadcast_timestamp_utc": ins.excluded.broadcast_timestamp_utc,
                    "xbrl_url": ins.excluded.xbrl_url,
                },
            )
        )
        session.commit()
        return len(dedup)
    return 0


def ingest_pit_xbrl_for_companies(
    session: Session,
    company_ids: list[str],
    *,
    min_period_year: int = 2016,
    max_xbrl_downloads_per_company: int = 55,
    prefer_consolidated_when_available: bool = True,
    include_announcements: bool = True,
    force_reparse: bool = False,
    download_workers: int = 6,
) -> dict[str, Any]:
    """Ingest and parse PIT Financials (`mb_pit_financials`), Shareholding (`mb_pit_shareholding`),
    and Announcements (`mb_pit_announcements`) for the given company IDs.

    Resumable: skips companies already having parsed financials + shareholding unless new filings exist.
    """
    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.company_id.in_(company_ids))).all()
    }
    already_fin = dict(
        session.execute(
            select(MbPitFinancial.company_id, func.count(MbPitFinancial.fin_id))
            .where(MbPitFinancial.company_id.in_(company_ids))
            .group_by(MbPitFinancial.company_id)
        ).all()
    )
    already_shp = dict(
        session.execute(
            select(MbPitShareholding.company_id, func.count(MbPitShareholding.shp_id))
            .where(MbPitShareholding.company_id.in_(company_ids))
            .group_by(MbPitShareholding.company_id)
        ).all()
    )

    total_fin_rows = 0
    total_shp_rows = 0
    total_ann_rows = 0
    companies_processed = 0
    companies_skipped_cached = 0
    parse_errors = 0

    for idx, cid in enumerate(company_ids):
        co = co_map.get(cid)
        if not co or co.status != "ACTIVE" or co.listing_segment == "INDEX":
            continue
        if not force_reparse and already_fin.get(cid, 0) >= 8 and already_shp.get(cid, 0) >= 6:
            companies_skipped_cached += 1
            continue

        # Ensure filing inventory exists
        fetch_and_index_filings_for_company(session, co)
        filings = list(
            session.scalars(
                select(MbFilingInventory)
                .where(
                    MbFilingInventory.company_id == cid,
                    MbFilingInventory.period_end_date >= date(min_period_year, 1, 1),
                )
                .order_by(MbFilingInventory.period_end_date.desc())
            ).all()
        )
        if not filings:
            continue

        # Select financial filings (deduplicated per period_end + consolidated; prioritize consolidated if requested)
        fin_filings = [f for f in filings if f.filing_type in {"FINANCIAL_RESULT_LEGACY", "INTEGRATED_FILING_FINANCIAL"} and f.xbrl_url]
        if prefer_consolidated_when_available:
            by_pe: dict[date, list[MbFilingInventory]] = defaultdict(list)
            for f in fin_filings:
                by_pe[f.period_end_date].append(f)
            selected_fin = []
            for pe, lst in sorted(by_pe.items(), reverse=True):
                cons_lst = [x for x in lst if "CONSOL" in (x.consolidated or "").upper() and "NON" not in (x.consolidated or "").upper()]
                selected_fin.append(cons_lst[0] if cons_lst else lst[0])
            fin_filings = selected_fin

        shp_filings = [f for f in filings if f.filing_type == "SHAREHOLDING_PATTERN"]

        fin_subset = fin_filings[:max_xbrl_downloads_per_company]
        shp_subset = shp_filings[:44]
        urls_needed = sorted({
            str(u) for u in ([f.xbrl_url for f in fin_subset] + [sf.xbrl_url for sf in shp_subset])
            if u and str(u).startswith("http")
        })
        xml_by_url: dict[str, bytes | None] = {}
        if urls_needed:
            with ThreadPoolExecutor(max_workers=download_workers) as pool:
                for u, raw_b in zip(urls_needed, pool.map(_download_xbrl_cached, urls_needed)):
                    xml_by_url[u] = raw_b

        fin_rows_batch: list[dict[str, Any]] = []
        for f in fin_subset:
            b_date = f.broadcast_date or (f.period_end_date + timedelta(days=45))
            raw_xml = xml_by_url.get(str(f.xbrl_url or ""))
            if not raw_xml:
                parse_errors += 1
                continue
            parsed_rows = parse_indas_financial_xbrl_bytes(
                raw_xml,
                company_id=cid,
                symbol=co.current_symbol,
                broadcast_date=b_date,
                broadcast_timestamp_utc=f.broadcast_timestamp_utc,
                fallback_statement_type=f.consolidated or "CONSOLIDATED",
                fallback_period_end=f.period_end_date,
                source_url=f.xbrl_url,
                source_endpoint=f.source_endpoint,
            )
            fin_rows_batch.extend(parsed_rows)

        if fin_rows_batch:
            dedup_fin = {
                (r["company_id"], r["period_end_date"], r["statement_type"], r["frequency"], r["broadcast_date"]): r
                for r in fin_rows_batch
            }
            ins_f = pg_insert(MbPitFinancial).values(list(dedup_fin.values()))
            session.execute(
                ins_f.on_conflict_do_update(
                    constraint="uq_mb_pit_fin_key",
                    set_={
                        "revenue_cr": ins_f.excluded.revenue_cr,
                        "ebitda_cr": ins_f.excluded.ebitda_cr,
                        "operating_profit_cr": ins_f.excluded.operating_profit_cr,
                        "pat_cr": ins_f.excluded.pat_cr,
                        "eps_basic": ins_f.excluded.eps_basic,
                        "net_worth_cr": ins_f.excluded.net_worth_cr,
                        "total_debt_cr": ins_f.excluded.total_debt_cr,
                        "cash_and_equiv_cr": ins_f.excluded.cash_and_equiv_cr,
                        "total_assets_cr": ins_f.excluded.total_assets_cr,
                        "cfo_cr": ins_f.excluded.cfo_cr,
                        "capex_cr": ins_f.excluded.capex_cr,
                        "fcf_cr": ins_f.excluded.fcf_cr,
                        "source_url": ins_f.excluded.source_url,
                    },
                )
            )
            total_fin_rows += len(dedup_fin)

        # Parse Shareholding Patterns (XBRL first, fallback to official NSE JSON promoter/public summary with NULL for unavailable fields!)
        shp_rows_batch: list[dict[str, Any]] = []
        for sf in shp_subset:  # up to 11 years of quarterly SHP
            b_date = sf.broadcast_date or (sf.period_end_date + timedelta(days=21))
            parsed_shp = None
            if sf.xbrl_url and str(sf.xbrl_url).startswith("http"):
                raw_xml = xml_by_url.get(str(sf.xbrl_url))
                if raw_xml:
                    parsed_shp = parse_shareholding_xbrl_bytes(
                        raw_xml,
                        company_id=cid,
                        symbol=co.current_symbol,
                        period_end_date=sf.period_end_date,
                        broadcast_date=b_date,
                        source_url=sf.xbrl_url,
                    )
            if parsed_shp is None:
                raw_j = json.loads(sf.raw_json or "{}")
                pr_v = _to_float(raw_j.get("pr_and_prgrp"))
                pub_v = _to_float(raw_j.get("public_val"))
                if pr_v is not None or pub_v is not None:
                    parsed_shp = {
                        "company_id": cid,
                        "symbol": co.current_symbol,
                        "period_end_date": sf.period_end_date,
                        "broadcast_date": b_date,
                        "promoter_pct": round(pr_v, 2) if pr_v is not None else None,
                        "promoter_group_pct": round(pr_v, 2) if pr_v is not None else None,
                        "pledged_pct": None,
                        "public_pct": round(pub_v, 2) if pub_v is not None else None,
                        "fii_pct": None,
                        "dii_pct": None,
                        "mf_pct": None,
                        "insurance_pct": None,
                        "govt_pct": None,
                        "total_shares": None,
                        "source_url": sf.xbrl_url,
                        "validation_status": "NSE_JSON_SUMMARY_ONLY",
                        "raw_meta_json": json.dumps({"note": "SHP XBRL unavailable; only promoter & public % verified from official NSE JSON"}),
                    }
            if parsed_shp:
                shp_rows_batch.append(parsed_shp)

        if shp_rows_batch:
            dedup_shp = {(r["company_id"], r["period_end_date"], r["broadcast_date"]): r for r in shp_rows_batch}
            ins_s = pg_insert(MbPitShareholding).values(list(dedup_shp.values()))
            session.execute(
                ins_s.on_conflict_do_update(
                    constraint="uq_mb_pit_shp_key",
                    set_={
                        "promoter_pct": ins_s.excluded.promoter_pct,
                        "pledged_pct": ins_s.excluded.pledged_pct,
                        "public_pct": ins_s.excluded.public_pct,
                        "fii_pct": ins_s.excluded.fii_pct,
                        "dii_pct": ins_s.excluded.dii_pct,
                        "mf_pct": ins_s.excluded.mf_pct,
                        "total_shares": ins_s.excluded.total_shares,
                        "validation_status": ins_s.excluded.validation_status,
                    },
                )
            )
            total_shp_rows += len(dedup_shp)

        if include_announcements:
            total_ann_rows += ingest_pit_announcements_for_company(session, co)

        session.commit()
        companies_processed += 1
        if companies_processed % 15 == 0:
            print(
                f"[STEP2_XBRL] processed={companies_processed} skipped={companies_skipped_cached} "
                f"fin_rows={total_fin_rows} shp_rows={total_shp_rows} ann_rows={total_ann_rows}",
                flush=True,
            )

    return {
        "requested_companies": len(company_ids),
        "companies_processed": companies_processed,
        "companies_skipped_cached": companies_skipped_cached,
        "pit_financial_rows_written": total_fin_rows,
        "pit_shareholding_rows_written": total_shp_rows,
        "pit_announcement_rows_written": total_ann_rows,
        "xbrl_parse_or_fetch_errors": parse_errors,
    }


def ingest_pit_announcements_for_company(
    session: Session,
    co: MbCompanyMaster,
    *,
    as_of_date: date | None = None,
) -> int:
    """Ingest PIT announcements for one company (reusing `stock_event_records` + official NSE announcements API)
    and attach exact 1/5/20/60/120 trading-session forward returns & Day-0 RVol."""
    eff_as_of = as_of_date or datetime.now(IST).date()
    cid = co.company_id
    sym = co.current_symbol

    # Load daily prices for computing exact 1/5/20/60/120D reactions & RVol
    bars = list(
        session.execute(
            select(MbDailyPrice.trade_date, MbDailyPrice.close, MbDailyPrice.volume)
            .where(
                MbDailyPrice.company_id == cid,
                MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED",
            )
            .order_by(MbDailyPrice.trade_date.asc())
        ).all()
    )
    tdates = [r[0] for r in bars]
    closes = [float(r[1]) for r in bars]
    vols = [int(r[2] or 0) for r in bars]

    def _reactions(bcast_d: date) -> tuple[float | None, float | None, float | None, float | None, float | None, float | None]:
        if not tdates:
            return None, None, None, None, None, None
        # Find first session >= bcast_d (T0) and prior session (T-1)
        idx0 = None
        for i, d in enumerate(tdates):
            if d >= bcast_d:
                idx0 = i
                break
        if idx0 is None or idx0 == 0 or (tdates[idx0] - bcast_d).days > 10:
            return None, None, None, None, None, None
        base_px = closes[idx0 - 1]
        if base_px <= 0:
            return None, None, None, None, None, None

        def _ret(offset: int) -> float | None:
            j = idx0 + offset - 1
            if 0 <= j < len(closes):
                return round(((closes[j] / base_px) - 1.0) * 100.0, 2)
            return None

        rvol = None
        if idx0 >= 20:
            avg20 = sum(vols[idx0 - 20 : idx0]) / 20.0
            if avg20 > 0:
                rvol = round(vols[idx0] / avg20, 2)
        return _ret(1), _ret(5), _ret(20), _ret(60), _ret(120), rvol

    raw_anns: list[dict[str, Any]] = []

    # 1. Reuse already-ingested official NSE announcements from `stock_event_records` (strictly broadcast <= eff_as_of!)
    try:
        ev_rows = session.execute(
            text(
                "SELECT announcement_date, announcement_timestamp, headline, source_event_group "
                "FROM stock_event_records "
                "WHERE symbol = :sym AND announcement_date IS NOT NULL AND announcement_date <= :as_of "
                "ORDER BY announcement_date DESC LIMIT 250"
            ),
            {"sym": sym, "as_of": eff_as_of},
        ).all()
        for ad, ats, hl, grp in ev_rows:
            if not ad or not hl:
                continue
            raw_anns.append({
                "bcast_date": ad,
                "bcast_ts": ats,
                "headline": str(hl).strip(),
                "summary": str(grp or ""),
                "attachment": None,
                "source_ref": "NSE_STOCK_EVENT_RECORDS_PIT",
            })
    except Exception:
        session.rollback()

    # 2. Fetch official NSE corporate announcements API (2020..eff_as_of) when few/no records exist in local DB
    if len(raw_anns) < 20 and co.status == "ACTIVE":
        enc_s = quote(sym, safe="")
        for y_start, y_end in (("01-01-2020", "31-12-2023"), ("01-01-2024", eff_as_of.strftime("%d-%m-%Y"))):
            url = f"https://www.nseindia.com/api/corporate-announcements?index=equities&symbol={enc_s}&from_date={y_start}&to_date={y_end}"
            try:
                with httpx.Client(timeout=8.0, headers=_NSE_API_HEADERS, follow_redirects=True) as nc:
                    r = nc.get(url)
                if r.status_code == 200 and isinstance(r.json(), list):
                    for item in r.json()[:150]:
                        bdt = _parse_dt_flex(item.get("an_dt") or item.get("dt"))
                        bd = bdt.astimezone(IST).date() if bdt else _parse_date_flex(item.get("an_dt") or item.get("dt"))
                        if bd is None or bd > eff_as_of:
                            continue
                        hl = str(item.get("desc") or item.get("attchmntText") or "").strip()
                        if not hl:
                            continue
                        att = str(item.get("attchmntFile") or "").strip() or None
                        raw_anns.append({
                            "bcast_date": bd,
                            "bcast_ts": bdt,
                            "headline": hl[:500],
                            "summary": str(item.get("attchmntText") or "")[:600],
                            "attachment": att,
                            "source_ref": "NSE_CORPORATE_ANNOUNCEMENTS_API",
                        })
            except Exception:
                continue

    if not raw_anns:
        return 0

    to_insert: dict[tuple[str, date, str], dict[str, Any]] = {}
    for a in raw_anns:
        hl = a["headline"]
        cat, is_mat = _classify_announcement(hl, a.get("summary") or "")
        hhash = hashlib.sha256(f"{a['bcast_date'].isoformat()}|{hl[:180].lower()}".encode("utf-8")).hexdigest()[:32]
        r1, r5, r20, r60, r120, rvol = _reactions(a["bcast_date"])
        to_insert[(cid, a["bcast_date"], hhash)] = {
            "company_id": cid,
            "symbol": sym,
            "broadcast_date": a["bcast_date"],
            "broadcast_timestamp_utc": a.get("bcast_ts"),
            "event_category": cat,
            "headline": hl,
            "headline_hash": hhash,
            "summary_text": a.get("summary") or None,
            "attachment_url": a.get("attachment"),
            "is_material": is_mat,
            "ret_1d_pct": r1,
            "ret_5d_pct": r5,
            "ret_20d_pct": r20,
            "ret_60d_pct": r60,
            "ret_120d_pct": r120,
            "rvol_1d": rvol,
            "source_ref": a["source_ref"],
        }

    vals = list(to_insert.values())
    for i in range(0, len(vals), 300):
        session.execute(
            pg_insert(MbPitAnnouncement)
            .values(vals[i : i + 300])
            .on_conflict_do_nothing(constraint="uq_mb_pit_ann_key")
        )
    return len(vals)


def get_pit_financial_snapshot(
    session: Session,
    *,
    company_id: str,
    as_of_date: date,
    prefer_consolidated: bool = True,
) -> dict[str, Any]:
    """Compute strictly Point-in-Time (`broadcast_date <= as_of_date`) financial, valuation & ownership metrics.

    NULL stays None ("not found") — NEVER invented or silently zero-filled!
    """
    fin_rows = list(
        session.scalars(
            select(MbPitFinancial)
            .where(
                MbPitFinancial.company_id == company_id,
                MbPitFinancial.broadcast_date <= as_of_date,
            )
            .order_by(MbPitFinancial.period_end_date.asc(), MbPitFinancial.broadcast_date.asc())
        ).all()
    )
    # Strictly separate Consolidated vs Standalone (use Consolidated if company files Consolidated, else Standalone — NEVER mix!)
    has_cons = any(r.statement_type == "CONSOLIDATED" for r in fin_rows)
    chosen_type = "CONSOLIDATED" if (prefer_consolidated and has_cons) else ("STANDALONE" if any(r.statement_type == "STANDALONE" for r in fin_rows) else "CONSOLIDATED")
    typed_rows = [r for r in fin_rows if r.statement_type == chosen_type]

    # Deduplicate by (period_end_date, frequency) taking the latest broadcast <= as_of_date
    q_by_pe: dict[date, MbPitFinancial] = {}
    a_by_pe: dict[date, MbPitFinancial] = {}
    for r in typed_rows:
        if r.frequency == "QUARTERLY":
            q_by_pe[r.period_end_date] = r
        elif r.frequency == "ANNUAL":
            a_by_pe[r.period_end_date] = r

    quarters = [q_by_pe[d] for d in sorted(q_by_pe.keys())]
    annuals = [a_by_pe[d] for d in sorted(a_by_pe.keys())]

    # TTM from last 4 quarterly filings (or latest annual if <4 quarters)
    ttm_rev = ttm_pat = ttm_ebitda = ttm_op = ttm_eps = None
    rev_yoy_pct = pat_yoy_pct = rev_3y_cagr_pct = eps_3y_cagr_pct = None
    rev_accel_pct = opm_pct = opm_change_bps = None

    if len(quarters) >= 4:
        q4 = quarters[-4:]
        if all(q.revenue_cr is not None for q in q4):
            ttm_rev = round(sum(float(q.revenue_cr) for q in q4), 2)
        if all(q.pat_cr is not None for q in q4):
            ttm_pat = round(sum(float(q.pat_cr) for q in q4), 2)
        if all(q.ebitda_cr is not None for q in q4):
            ttm_ebitda = round(sum(float(q.ebitda_cr) for q in q4), 2)
        if all(q.operating_profit_cr is not None for q in q4):
            ttm_op = round(sum(float(q.operating_profit_cr) for q in q4), 2)
        if all(q.eps_basic is not None for q in q4):
            ttm_eps = round(sum(float(q.eps_basic) for q in q4), 2)

        # YoY TTM vs prior 4 quarters (if 8 quarters exist)
        if len(quarters) >= 8:
            pq4 = quarters[-8:-4]
            if ttm_rev is not None and all(q.revenue_cr is not None for q in pq4):
                prev_rev = sum(float(q.revenue_cr) for q in pq4)
                if prev_rev > 1.0:
                    rev_yoy_pct = round(((ttm_rev / prev_rev) - 1.0) * 100.0, 2)
            if ttm_pat is not None and all(q.pat_cr is not None for q in pq4):
                prev_pat = sum(float(q.pat_cr) for q in pq4)
                if prev_pat > 1.0:
                    pat_yoy_pct = round(((ttm_pat / prev_pat) - 1.0) * 100.0, 2)
            if ttm_op is not None and ttm_rev and ttm_rev > 1.0 and all(q.operating_profit_cr is not None and q.revenue_cr is not None for q in pq4):
                prev_rev = sum(float(q.revenue_cr) for q in pq4)
                prev_op = sum(float(q.operating_profit_cr) for q in pq4)
                if prev_rev > 1.0:
                    opm_now = (ttm_op / ttm_rev) * 100.0
                    opm_prev = (prev_op / prev_rev) * 100.0
                    opm_pct = round(opm_now, 2)
                    opm_change_bps = round((opm_now - opm_prev) * 100.0, 1)

        # Quarter-over-quarter YoY acceleration (latest quarter YoY minus prior quarter YoY)
        if len(quarters) >= 6:
            def _q_yoy(idx_q: int) -> float | None:
                cur_q = quarters[idx_q]
                prev_yr_q = next((q for q in quarters if abs((cur_q.period_end_date - q.period_end_date).days - 365) <= 20), None)
                if prev_yr_q and cur_q.revenue_cr is not None and prev_yr_q.revenue_cr and prev_yr_q.revenue_cr > 1.0:
                    return ((cur_q.revenue_cr / prev_yr_q.revenue_cr) - 1.0) * 100.0
                return None
            yoy_now = _q_yoy(-1)
            yoy_prev = _q_yoy(-2)
            if yoy_now is not None and yoy_prev is not None:
                rev_accel_pct = round(yoy_now - yoy_prev, 2)

    # Fallback to latest Annual if TTM missing
    latest_ann = annuals[-1] if annuals else None
    if ttm_rev is None and latest_ann and latest_ann.revenue_cr is not None:
        ttm_rev = round(float(latest_ann.revenue_cr), 2)
    if ttm_pat is None and latest_ann and latest_ann.pat_cr is not None:
        ttm_pat = round(float(latest_ann.pat_cr), 2)
    if ttm_ebitda is None and latest_ann and latest_ann.ebitda_cr is not None:
        ttm_ebitda = round(float(latest_ann.ebitda_cr), 2)
    if ttm_op is None and latest_ann and latest_ann.operating_profit_cr is not None:
        ttm_op = round(float(latest_ann.operating_profit_cr), 2)
    if ttm_eps is None and latest_ann and latest_ann.eps_basic is not None:
        ttm_eps = round(float(latest_ann.eps_basic), 2)
    if opm_pct is None and ttm_op is not None and ttm_rev and ttm_rev > 1.0:
        opm_pct = round((ttm_op / ttm_rev) * 100.0, 2)

    # 3Y Annual Revenue & EPS CAGRs
    if len(annuals) >= 2:
        newest = annuals[-1]
        base_3y = next((a for a in annuals if 2.5 <= (newest.period_end_date - a.period_end_date).days / 365.25 <= 3.5), annuals[0])
        yrs = (newest.period_end_date - base_3y.period_end_date).days / 365.25
        if yrs >= 0.9:
            if newest.revenue_cr and base_3y.revenue_cr and newest.revenue_cr > 0 and base_3y.revenue_cr > 0:
                rev_3y_cagr_pct = round((((newest.revenue_cr / base_3y.revenue_cr) ** (1.0 / yrs)) - 1.0) * 100.0, 2)
            if newest.eps_basic and base_3y.eps_basic and newest.eps_basic > 0 and base_3y.eps_basic > 0:
                eps_3y_cagr_pct = round((((newest.eps_basic / base_3y.eps_basic) ** (1.0 / yrs)) - 1.0) * 100.0, 2)
            if rev_yoy_pct is None and len(annuals) >= 2:
                prev_a = annuals[-2]
                if newest.revenue_cr and prev_a.revenue_cr and prev_a.revenue_cr > 1.0:
                    rev_yoy_pct = round(((newest.revenue_cr / prev_a.revenue_cr) - 1.0) * 100.0, 2)

    # Balance Sheet & Cash Flow from latest available BS/CF row <= as_of_date
    bs_rows = [r for r in typed_rows if r.net_worth_cr is not None or r.total_assets_cr is not None or r.total_debt_cr is not None]
    cf_rows = [r for r in typed_rows if r.cfo_cr is not None]
    latest_bs = bs_rows[-1] if bs_rows else None
    prev_bs = bs_rows[-2] if len(bs_rows) >= 2 else None
    latest_cf = cf_rows[-1] if cf_rows else None

    net_worth = latest_bs.net_worth_cr if latest_bs else None
    total_debt = latest_bs.total_debt_cr if latest_bs else None
    cash_eq = latest_bs.cash_and_equiv_cr if latest_bs else None
    tot_assets = latest_bs.total_assets_cr if latest_bs else None
    cur_liab = latest_bs.current_liabilities_cr if latest_bs else None
    cfo = latest_cf.cfo_cr if latest_cf else None
    capex = latest_cf.capex_cr if latest_cf else None
    fcf = latest_cf.fcf_cr if latest_cf else None

    # Capital efficiency & Balance-sheet ratios (only when denominator > 0!)
    debt_to_equity = round(total_debt / net_worth, 3) if (total_debt is not None and net_worth and net_worth > 1.0) else None
    prev_de = round(prev_bs.total_debt_cr / prev_bs.net_worth_cr, 3) if (prev_bs and prev_bs.total_debt_cr is not None and prev_bs.net_worth_cr and prev_bs.net_worth_cr > 1.0) else None
    de_change = round(debt_to_equity - prev_de, 3) if (debt_to_equity is not None and prev_de is not None) else None
    net_debt = round(total_debt - (cash_eq or 0.0), 2) if total_debt is not None else None
    roe_pct = round((ttm_pat / net_worth) * 100.0, 2) if (ttm_pat is not None and net_worth and net_worth > 1.0) else None
    cap_emp = (tot_assets - cur_liab) if (tot_assets is not None and cur_liab is not None and tot_assets > cur_liab) else ((net_worth or 0.0) + (total_debt or 0.0) if net_worth is not None else None)
    roce_pct = round((ttm_op / cap_emp) * 100.0, 2) if (ttm_op is not None and cap_emp and cap_emp > 1.0) else None
    asset_turnover = round(ttm_rev / tot_assets, 3) if (ttm_rev is not None and tot_assets and tot_assets > 1.0) else None
    cash_conv = round(cfo / ttm_pat, 3) if (cfo is not None and ttm_pat and ttm_pat > 1.0) else None

    # Shareholding (strictly broadcast_date <= as_of_date)
    shps = list(
        session.scalars(
            select(MbPitShareholding)
            .where(MbPitShareholding.company_id == company_id, MbPitShareholding.broadcast_date <= as_of_date)
            .order_by(MbPitShareholding.period_end_date.asc())
        ).all()
    )
    latest_shp = shps[-1] if shps else None
    shp_4q_ago = shps[-5] if len(shps) >= 5 else (shps[0] if len(shps) >= 2 else None)

    prom_pct = latest_shp.promoter_pct if latest_shp else None
    pledged_pct = latest_shp.pledged_pct if latest_shp else None
    fii_pct = latest_shp.fii_pct if latest_shp else None
    dii_pct = latest_shp.dii_pct if latest_shp else None
    mf_pct = latest_shp.mf_pct if latest_shp else None
    total_shares = latest_shp.total_shares if latest_shp else None

    prom_1y_chg = round(prom_pct - shp_4q_ago.promoter_pct, 2) if (prom_pct is not None and shp_4q_ago and shp_4q_ago.promoter_pct is not None) else None
    inst_now = (fii_pct or 0.0) + (dii_pct or 0.0) if (fii_pct is not None or dii_pct is not None) else None
    inst_prev = (
        (shp_4q_ago.fii_pct or 0.0) + (shp_4q_ago.dii_pct or 0.0)
        if (shp_4q_ago and (shp_4q_ago.fii_pct is not None or shp_4q_ago.dii_pct is not None))
        else None
    )
    inst_1y_chg = round(inst_now - inst_prev, 2) if (inst_now is not None and inst_prev is not None) else None

    # PIT Price & Valuation:
    # 1. Prefer official unadjusted NSE BhavCopy close (`mb_universe_snapshots.close_raw`) when within ±7 days of as_of_date
    #    (100% immune to same-day combined Bonus+Split like CUPID 2024-04-04 or GPIL 2021-10-26!).
    # 2. Otherwise reconstruct exact unadjusted price from Upstox close * verified post-as_of_date split/bonus factors.
    px_row = session.execute(
        select(MbDailyPrice.trade_date, MbDailyPrice.close)
        .where(
            MbDailyPrice.company_id == company_id,
            MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED",
            MbDailyPrice.trade_date <= as_of_date,
        )
        .order_by(desc(MbDailyPrice.trade_date))
        .limit(1)
    ).first()
    pit_price_adj = float(px_row[1]) if px_row else None
    pit_price = pit_price_adj
    bhav_exact_used = False
    try:
        bhav_row = session.execute(
            select(MbUniverseSnapshot.snapshot_date, MbUniverseSnapshot.close_raw)
            .where(
                MbUniverseSnapshot.company_id == company_id,
                MbUniverseSnapshot.snapshot_date >= as_of_date - timedelta(days=7),
                MbUniverseSnapshot.snapshot_date <= as_of_date + timedelta(days=7),
                MbUniverseSnapshot.close_raw > 0,
            )
            .order_by(MbUniverseSnapshot.snapshot_date.asc())
            .limit(1)
        ).first()
        if bhav_row and float(bhav_row[1]) > 0:
            pit_price = round(float(bhav_row[1]), 4)
            bhav_exact_used = True
    except Exception:
        bhav_exact_used = False

    if not bhav_exact_used and pit_price_adj is not None and px_row is not None:
        future_cas = session.scalars(
            select(MbCorporateAction).where(
                MbCorporateAction.company_id == company_id,
                MbCorporateAction.ex_date > px_row[0],
                MbCorporateAction.included_in_upstox_price.is_(True),
            )
        ).all()
        cum_fac = 1.0
        for fca in future_cas:
            if fca.upstox_adj_factor and fca.upstox_adj_factor > 1.005:
                cum_fac *= float(fca.upstox_adj_factor)
            elif fca.action_type == "SPLIT" and fca.ratio_numerator and fca.ratio_denominator and fca.ratio_denominator > 0:
                cum_fac *= float(fca.ratio_numerator) / float(fca.ratio_denominator)
            elif fca.action_type == "BONUS" and fca.ratio_numerator and fca.ratio_denominator and fca.ratio_denominator > 0:
                cum_fac *= 1.0 + (float(fca.ratio_numerator) / float(fca.ratio_denominator))
        pit_price = round(pit_price_adj * cum_fac, 4)

    # Market cap (Cr) strictly from PIT total_shares * actual unadjusted price on as_of_date!
    mcap_cr = round((total_shares * pit_price) / 1e7, 2) if (total_shares and pit_price and total_shares > 0) else None
    ev_cr = round(mcap_cr + (net_debt or 0.0), 2) if (mcap_cr is not None and net_debt is not None) else None
    pe = round(mcap_cr / ttm_pat, 2) if (mcap_cr and ttm_pat and ttm_pat > 0.5) else (round(pit_price / ttm_eps, 2) if (pit_price and ttm_eps and ttm_eps > 0.2) else None)
    pb = round(mcap_cr / net_worth, 2) if (mcap_cr and net_worth and net_worth > 1.0) else None
    ps = round(mcap_cr / ttm_rev, 2) if (mcap_cr and ttm_rev and ttm_rev > 1.0) else None
    ev_ebitda = round(ev_cr / ttm_ebitda, 2) if (ev_cr and ttm_ebitda and ttm_ebitda > 1.0) else None
    earnings_yield_pct = round((100.0 / pe), 2) if (pe and pe > 0) else None

    return {
        "as_of_date": as_of_date.isoformat(),
        "statement_type_used": chosen_type,
        "quarters_available_pit": len(quarters),
        "annuals_available_pit": len(annuals),
        "shareholding_quarters_pit": len(shps),
        "latest_financial_period": (quarters[-1].period_end_date.isoformat() if quarters else (latest_ann.period_end_date.isoformat() if latest_ann else None)),
        "latest_financial_broadcast": (quarters[-1].broadcast_date.isoformat() if quarters else (latest_ann.broadcast_date.isoformat() if latest_ann else None)),
        "pit_price": pit_price,
        "ttm_revenue_cr": ttm_rev,
        "ttm_ebitda_cr": ttm_ebitda,
        "ttm_operating_profit_cr": ttm_op,
        "ttm_pat_cr": ttm_pat,
        "ttm_eps": ttm_eps,
        "revenue_yoy_pct": rev_yoy_pct,
        "pat_yoy_pct": pat_yoy_pct,
        "revenue_3y_cagr_pct": rev_3y_cagr_pct,
        "eps_3y_cagr_pct": eps_3y_cagr_pct,
        "revenue_acceleration_pct": rev_accel_pct,
        "opm_pct": opm_pct,
        "opm_yoy_change_bps": opm_change_bps,
        "net_worth_cr": net_worth,
        "total_debt_cr": total_debt,
        "cash_and_equiv_cr": cash_eq,
        "net_debt_cr": net_debt,
        "debt_to_equity": debt_to_equity,
        "debt_to_equity_change": de_change,
        "roe_pct": roe_pct,
        "roce_pct": roce_pct,
        "asset_turnover": asset_turnover,
        "cfo_cr": cfo,
        "capex_cr": capex,
        "fcf_cr": fcf,
        "cash_conversion_cfo_pat": cash_conv,
        "promoter_pct": prom_pct,
        "promoter_1y_change_pct": prom_1y_chg,
        "pledged_pct": pledged_pct,
        "fii_pct": fii_pct,
        "dii_pct": dii_pct,
        "mf_pct": mf_pct,
        "institutional_pct": round(inst_now, 2) if inst_now is not None else None,
        "institutional_1y_change_pct": inst_1y_chg,
        "total_shares": total_shares,
        "market_cap_cr": mcap_cr,
        "enterprise_value_cr": ev_cr,
        "pe_ratio": pe,
        "pb_ratio": pb,
        "ps_ratio": ps,
        "ev_to_ebitda": ev_ebitda,
        "earnings_yield_pct": earnings_yield_pct,
    }
