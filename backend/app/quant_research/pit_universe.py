"""Track D — Pillars 1 & 2: Effective-Dated Historical 10-Index Constituent Registry
& Historical Instrument Identity Master.

STRICT DATA-INTEGRITY INVARIANTS:
- Official NSE & NSE Indices Ltd. archives ONLY:
  1. `https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv` (ISIN, Listing Date, Series, Face Value)
  2. `https://nsearchives.nseindia.com/content/equities/symbolchange.csv` (Official NSE Symbol Changes + Effective Dates)
  3. `https://nsearchives.nseindia.com/content/equities/delisted.csv` (Official NSE Delistings + Dates)
  4. `https://www.niftyindices.com/Market_Capitalisation_Weightage_Beta_for_NIFTY_50_And_NIFTY_Next_50/mcwb_{mon}{yy}.zip`
     (37 Monthly Official CSVs for NIFTY 50 & NIFTY NEXT 50, Nov 2023..Nov 2026)
  5. `https://www.niftyindices.com/Indices_-_Market_Capitalisation_and_Weightage/indices_data{Mon}{YYYY}.zip`
     (37 Monthly Official PDFs for NIFTY BANK, NIFTY FINANCIAL SERVICES, NIFTY IT, NIFTY 50, NIFTY NEXT 50)
  6. `https://www.niftyindices.com/press-release` (`/Press_Release/ind_prs*.pdf`)
     (Official NSE Indices Semi-Annual Rebalance & Ad-Hoc Replacement Press Releases across all 10 indices!)
- Canonical instrument identity resolved by ISIN (never silently merging distinct companies that reuse a symbol).
- Historically removed/excluded members are preserved with exact effective_start_date / effective_end_date,
  and still-listed removed members have genuine Upstox daily OHLCV fetched into `chart_candles` (`1d`) without
  polluting the 501-stock production `nse_swing_instruments` table.
- Where historical membership or delisted OHLCV cannot be established, eligibility & residual survivorship are
  disclosed explicitly — zero fabrication.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from pypdf import PdfReader
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import config as app_config
from app.quant_research.delivery_backfill import VERIFIED_NSE_SYMBOL_ALIASES
from app.quant_research.models import (
    PitIndexMembershipHistory,
    PitIndexSessionReconciliation,
    PitInstrumentIdentityHistory,
)
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexConstituent,
    NseSwingIndexDefinition,
    NseSwingInstrument,
)
from app.storage.database import CandleRecord

NSE_HDR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Referer": "https://www.niftyindices.com/",
}

TEN_INDICES_META: dict[str, dict[str, Any]] = {
    "NIFTY_50": {"display": "Nifty 50", "expected": 50, "exact_names": {"nifty 50", "nifty50"}},
    "NIFTY_NEXT_50": {"display": "Nifty Next 50", "expected": 50, "exact_names": {"nifty next 50", "niftynext50"}},
    "NIFTY_MIDCAP_150": {"display": "Nifty Midcap 150", "expected": 150, "exact_names": {"nifty midcap 150"}},
    "NIFTY_SMALLCAP_250": {"display": "Nifty Smallcap 250", "expected": 250, "exact_names": {"nifty smallcap 250"}},
    "NIFTY_BANK": {"display": "Nifty Bank", "expected": 14, "expected_pre_2026": 12, "exact_names": {"nifty bank"}},
    "NIFTY_FINANCIAL_SERVICES": {
        "display": "Nifty Financial Services",
        "expected": 20,
        "exact_names": {"nifty financial services"},
    },
    "NIFTY_IT": {"display": "Nifty IT", "expected": 10, "exact_names": {"nifty it"}},
    "NIFTY_AUTO": {"display": "Nifty Auto", "expected": 15, "exact_names": {"nifty auto"}},
    "NIFTY_PHARMA": {"display": "Nifty Pharma", "expected": 20, "exact_names": {"nifty pharma"}},
    "NIFTY_METAL": {"display": "Nifty Metal", "expected": 15, "exact_names": {"nifty metal"}},
}

PIT_UNIVERSE_START = date(2023, 11, 10)
PIT_UNIVERSE_END = date(2026, 12, 4)

DOCS_DIR = Path(__file__).resolve().parents[3] / "docs" / "nse_swing"
PIT_COVERAGE_MATRIX_PATH = DOCS_DIR / "PIT_CONSTITUENT_COVERAGE_MATRIX.json"
INSTRUMENT_AUDIT_PATH = DOCS_DIR / "INSTRUMENT_IDENTITY_MAPPING_AUDIT.json"


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _parse_date_flex(s: str | None) -> date | None:
    if not s:
        return None
    clean = re.sub(r"\s+", " ", str(s).strip()).replace(",", "")
    clean = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", clean, flags=re.I)
    for fmt in (
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%B %d %Y",
        "%b %d %Y",
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(clean, fmt).date()
        except ValueError:
            continue
    return None


def _month_sequence(start_ym: tuple[int, int], end_ym: tuple[int, int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    y, m = start_ym
    while (y, m) <= end_ym:
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


# =============================================================================
# 1. Historical Instrument Identity Master (Pillar 2)
# =============================================================================


def build_historical_instrument_master(session: Session) -> dict[str, Any]:
    """Fetch official NSE EQUITY_L, symbolchange, delisted archives + reconcile PG16 501 instruments."""
    t0 = time.time()
    equity_l_url = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
    symchange_url = "https://nsearchives.nseindia.com/content/equities/symbolchange.csv"
    delisted_url = "https://nsearchives.nseindia.com/content/equities/delisted.csv"

    with httpx.Client(timeout=20.0, headers=NSE_HDR, follow_redirects=True) as cli:
        r_eq = cli.get(equity_l_url)
        r_sc = cli.get(symchange_url)
        r_dl = cli.get(delisted_url)

    eq_sha = _sha256(r_eq.content) if r_eq.status_code == 200 else ""
    sc_sha = _sha256(r_sc.content) if r_sc.status_code == 200 else ""
    dl_sha = _sha256(r_dl.content) if r_dl.status_code == 200 else ""

    # Parse EQUITY_L.csv: SYMBOL -> {isin, company, series, listing_date, face_value}
    equity_by_sym: dict[str, dict[str, Any]] = {}
    equity_by_isin: dict[str, dict[str, Any]] = {}
    if r_eq.status_code == 200:
        reader = csv.DictReader(io.StringIO(r_eq.text))
        for row in reader:
            norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
            sym = norm.get("SYMBOL", "").upper()
            isin = norm.get("ISIN NUMBER", "").upper()
            if not sym:
                continue
            item = {
                "symbol": sym,
                "company_name": norm.get("NAME OF COMPANY", ""),
                "series": norm.get("SERIES", "EQ").upper() or "EQ",
                "listing_date": _parse_date_flex(norm.get("DATE OF LISTING")),
                "isin": isin or None,
                "face_value": norm.get("FACE VALUE", ""),
            }
            equity_by_sym[sym] = item
            if isin:
                equity_by_isin[isin] = item

    # Parse symbolchange.csv: official renames (OLD SYMBOL -> NEW SYMBOL, EFFECTIVE DATE)
    official_renames: list[dict[str, Any]] = []
    old_to_new_official: dict[str, tuple[str, date | None, str]] = {}
    if r_sc.status_code == 200:
        reader = csv.DictReader(io.StringIO(r_sc.text))
        for row in reader:
            norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
            old_s = norm.get("OLD SYMBOL", "").upper()
            new_s = norm.get("NEW SYMBOL", "").upper()
            eff_d = _parse_date_flex(norm.get("EFFECTIVE DATE"))
            cname = norm.get("NAME OF THE COMPANY", "")
            if old_s and new_s and old_s != new_s:
                official_renames.append({
                    "old_symbol": old_s,
                    "new_symbol": new_s,
                    "effective_date": eff_d,
                    "company_name": cname,
                })
                old_to_new_official[old_s] = (new_s, eff_d, cname)

    # Chain multi-hop renames (e.g. MINDTREE -> LTIM -> LTM) + verified Track B renames
    all_old_to_new: dict[str, tuple[str, date | None, str, str]] = {}
    for old_s, (new_s, eff_d, cname) in old_to_new_official.items():
        all_old_to_new[old_s] = (new_s, eff_d, cname, "NSE_SYMBOLCHANGE_CSV")
    for old_s, new_s in VERIFIED_NSE_SYMBOL_ALIASES.items():
        if old_s != new_s and old_s not in all_old_to_new:
            all_old_to_new[old_s] = (new_s, None, "", "VERIFIED_NSE_BHAVDATA_ALIAS")

    def resolve_current_sym(sym: str) -> str:
        cur = sym.strip().upper()
        visited = {cur}
        while cur in all_old_to_new:
            nxt = all_old_to_new[cur][0]
            if nxt in visited:
                break
            visited.add(nxt)
            cur = nxt
        return cur

    # Parse delisted.csv
    delisted_by_sym: dict[str, dict[str, Any]] = {}
    if r_dl.status_code == 200:
        reader = csv.DictReader(io.StringIO(r_dl.text))
        for row in reader:
            norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
            sym = norm.get("SYMBOL", "").upper()
            if not sym:
                continue
            delisted_by_sym[sym] = {
                "symbol": sym,
                "company_name": norm.get("COMPANY", ""),
                "delisted_date": _parse_date_flex(norm.get("DELISTED DATE")),
                "delisting_type": norm.get("TYPE OF DELISTING", ""),
            }

    # Reconcile our 501 PG16 instruments + check for symbol reuse / ISIN mismatches
    pg_instruments = session.scalars(select(NseSwingInstrument).order_by(NseSwingInstrument.trading_symbol.asc())).all()
    pg_by_sym = {i.trading_symbol.upper(): i for i in pg_instruments}

    # Detect EQ/BE surveillance series observations from nse_swing_daily_delivery quality_flags & instrument series
    be_series_syms = {i.trading_symbol.upper() for i in pg_instruments if (i.series or "").upper() == "BE"}
    reit_syms = {
        i.trading_symbol.upper()
        for i in pg_instruments
        if (i.series or "").upper() == "RR" or "REIT" in str(i.security_type or "").upper()
    }

    # Clear & rebuild pit_instrument_identity_history cleanly (idempotent)
    session.execute(delete(PitInstrumentIdentityHistory))
    session.flush()

    records_to_add: list[dict[str, Any]] = []
    seen_uq: set[tuple[str, str, str, date]] = set()
    universe_renames_matched: list[dict[str, Any]] = []
    symbol_reuse_conflicts: list[dict[str, Any]] = []

    def _stage(rec: dict[str, Any]) -> None:
        uq = (rec["identity_id"], rec["historical_symbol"], rec["event_type"], rec["effective_from"])
        if uq in seen_uq:
            return
        seen_uq.add(uq)
        records_to_add.append(rec)

    # 1. Stage all 501 current universe instruments with ISIN-backed canonical identity_id
    for inst in pg_instruments:
        sym = inst.trading_symbol.upper()
        eq_info = equity_by_sym.get(sym)
        isin = (inst.isin or (eq_info["isin"] if eq_info else None) or "").upper() or None
        identity_id = f"ISIN:{isin}" if isin else f"INST:{inst.id}"
        list_d = eq_info["listing_date"] if eq_info and eq_info.get("listing_date") else PIT_UNIVERSE_START
        series = (inst.series or (eq_info["series"] if eq_info else "EQ") or "EQ").upper()
        if sym in reit_syms:
            elig = "NON_EQUITY_REIT"
        elif sym in be_series_syms:
            elig = "SURVEILLANCE_BE_SERIES"
        else:
            elig = "ELIGIBLE_EQUITY"

        # Detect if this symbol also appears in delisted.csv under a DIFFERENT company name (symbol reuse guard!)
        dl_check = delisted_by_sym.get(sym)
        if dl_check and dl_check.get("company_name"):
            c1 = re.sub(r"[^a-z]", "", (inst.company_name or "").lower())[:10]
            c2 = re.sub(r"[^a-z]", "", dl_check["company_name"].lower())[:10]
            if c1 and c2 and c1 != c2:
                symbol_reuse_conflicts.append({
                    "symbol": sym,
                    "active_company": inst.company_name,
                    "active_isin": isin,
                    "delisted_company": dl_check["company_name"],
                    "delisted_date": dl_check["delisted_date"].isoformat() if dl_check.get("delisted_date") else None,
                    "resolution": "SEPARATED_BY_ISIN_IDENTITY_ID",
                })

        _stage({
            "identity_id": identity_id,
            "isin": isin,
            "current_symbol": sym,
            "historical_symbol": sym,
            "company_name": inst.company_name or (eq_info["company_name"] if eq_info else sym),
            "series": series,
            "listing_date": list_d,
            "delisting_date": None,
            "effective_from": list_d,
            "effective_to": None,
            "event_type": "ACTIVE_LISTING",
            "instrument_eligibility": elig,
            "corporate_action_notes": (
                "NSE RR-series REIT excluded from cash-equity delivery screening"
                if elig == "NON_EQUITY_REIT"
                else None
            ),
            "source_name": "NSE_EQUITY_L_AND_UNIVERSE",
            "source_url": equity_l_url,
            "source_checksum": eq_sha[:32],
        })

    # 2. Stage ALL official symbol renames touching our 501 universe OR broad NSE equities
    for old_s, (new_s_direct, eff_d, cname, src_tag) in all_old_to_new.items():
        cur_s = resolve_current_sym(old_s)
        in_univ = cur_s in pg_by_sym
        eq_cur = equity_by_sym.get(cur_s)
        pg_cur = pg_by_sym.get(cur_s)
        isin = (
            (pg_cur.isin if pg_cur else None)
            or (eq_cur["isin"] if eq_cur else None)
            or ""
        ).upper() or None
        identity_id = f"ISIN:{isin}" if isin else f"RENAME:{cur_s}"
        if not in_univ and (eff_d is None or eff_d < date(2020, 1, 1)):
            continue
        list_d = eq_cur["listing_date"] if eq_cur and eq_cur.get("listing_date") else date(2015, 1, 1)
        eff_to = (eff_d - timedelta(days=1)) if eff_d else None
        _stage({
            "identity_id": identity_id,
            "isin": isin,
            "current_symbol": cur_s,
            "historical_symbol": old_s,
            "company_name": (pg_cur.company_name if pg_cur else None) or cname or (eq_cur["company_name"] if eq_cur else cur_s),
            "series": (pg_cur.series if pg_cur else "EQ") or "EQ",
            "listing_date": list_d,
            "delisting_date": None,
            "effective_from": list_d,
            "effective_to": eff_to,
            "event_type": "SYMBOL_RENAME",
            "instrument_eligibility": "ELIGIBLE_EQUITY" if in_univ else "HISTORICAL_NSE_EQUITY",
            "corporate_action_notes": f"Official symbol change {old_s} -> {new_s_direct} (current: {cur_s})",
            "source_name": src_tag,
            "source_url": symchange_url,
            "source_checksum": sc_sha[:32],
        })
        if in_univ:
            universe_renames_matched.append({
                "old_symbol": old_s,
                "new_symbol": cur_s,
                "isin": isin,
                "effective_date": eff_d.isoformat() if eff_d else "VERIFIED_BHAVDATA_ALIAS",
                "source": src_tag,
            })

    # 3. Stage official delisted securities (preserving distinct identity_id so they never collide with active symbols!)
    for dsym, dinfo in delisted_by_sym.items():
        ddate = dinfo.get("delisted_date")
        if ddate is None or ddate < date(2020, 1, 1):
            continue
        ident = f"DELISTED:{dsym}:{ddate.isoformat()}"
        _stage({
            "identity_id": ident,
            "isin": None,
            "current_symbol": dsym,
            "historical_symbol": dsym,
            "company_name": dinfo.get("company_name") or dsym,
            "series": "EQ",
            "listing_date": None,
            "delisting_date": ddate,
            "effective_from": date(2015, 1, 1),
            "effective_to": ddate,
            "event_type": "DELISTING",
            "instrument_eligibility": "DELISTED_HISTORICAL",
            "corporate_action_notes": f"Delisting type: {dinfo.get('delisting_type') or 'OFFICIAL_NSE'}",
            "source_name": "NSE_DELISTED_CSV",
            "source_url": delisted_url,
            "source_checksum": dl_sha[:32],
        })

    if records_to_add:
        for i in range(0, len(records_to_add), 1000):
            session.execute(pg_insert(PitInstrumentIdentityHistory).values(records_to_add[i : i + 1000]))
        session.commit()

    return {
        "sources": {
            "NSE_EQUITY_L": {"url": equity_l_url, "status": r_eq.status_code, "rows": len(equity_by_sym), "sha256": eq_sha[:16]},
            "NSE_SYMBOLCHANGE": {"url": symchange_url, "status": r_sc.status_code, "rows": len(official_renames), "sha256": sc_sha[:16]},
            "NSE_DELISTED": {"url": delisted_url, "status": r_dl.status_code, "rows": len(delisted_by_sym), "sha256": dl_sha[:16]},
        },
        "persisted_identity_rows": len(records_to_add),
        "universe_501_reconciled": len(pg_instruments),
        "universe_eq_series": sum(1 for i in pg_instruments if (i.series or "").upper() == "EQ"),
        "universe_be_series": len(be_series_syms),
        "universe_rr_reit_excluded": sorted(reit_syms),
        "universe_renames_matched_count": len(universe_renames_matched),
        "universe_renames_matched": sorted(universe_renames_matched, key=lambda x: x["new_symbol"]),
        "symbol_reuse_conflicts_isolated": symbol_reuse_conflicts,
        "equity_by_sym": equity_by_sym,
        "delisted_by_sym": delisted_by_sym,
        "resolve_current_sym": resolve_current_sym,
        "elapsed_seconds": round(time.time() - t0, 2),
    }


# =============================================================================
# 2. Official Monthly Snapshots + Press Release Parser for 10 Indices (Pillar 1)
# =============================================================================


def _fetch_monthly_mcwb_and_pdfs() -> dict[str, Any]:
    """Fetch ALL 37 monthly official snapshots (Nov 2023..Nov 2026) for 5 core indices."""
    months = _month_sequence((2023, 11), (2026, 11))
    mon_names = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    # snapshots[index_code][(year, month)] = {"symbols": set[str], "url": str, "sha256": str, "as_of_date": date}
    snapshots: dict[str, dict[tuple[int, int], dict[str, Any]]] = defaultdict(dict)
    source_log: list[dict[str, Any]] = []

    def _fetch_one_month(ym: tuple[int, int]) -> list[tuple[str, tuple[int, int], dict[str, Any]]]:
        y, m = ym
        mon_cap = mon_names[m]
        mon_low = mon_cap.lower()
        yy = str(y)[2:]
        # Month-end calendar date
        next_m = date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
        m_end = next_m - timedelta(days=1)
        out: list[tuple[str, tuple[int, int], dict[str, Any]]] = []

        with httpx.Client(timeout=20.0, headers=NSE_HDR, follow_redirects=True) as cli:
            # A) mcwb_{mon}{yy}.zip -> NIFTY_50 & NIFTY_NEXT_50 CSVs
            mcwb_url = f"https://www.niftyindices.com/Market_Capitalisation_Weightage_Beta_for_NIFTY_50_And_NIFTY_Next_50/mcwb_{mon_low}{yy}.zip"
            try:
                r = cli.get(mcwb_url)
                if r.status_code == 200 and r.content[:2] == b"PK":
                    sha = _sha256(r.content)
                    zf = zipfile.ZipFile(io.BytesIO(r.content))
                    for nm in zf.namelist():
                        nl = nm.lower()
                        if not nl.endswith(".csv"):
                            continue
                        icode = "NIFTY_NEXT_50" if "next50" in nl or "next_50" in nl else ("NIFTY_50" if "nifty50" in nl or "nifty_50" in nl else None)
                        if not icode:
                            continue
                        txt = zf.read(nm).decode("utf-8", errors="ignore")
                        syms: set[str] = set()
                        for line in txt.splitlines():
                            parts = [p.strip().strip('"') for p in line.split(",")]
                            if len(parts) >= 3 and parts[0].isdigit():
                                s_u = parts[1].upper()
                                if re.match(r"^[A-Z0-9&\-]{2,20}$", s_u):
                                    syms.add(s_u)
                        if len(syms) >= 40:
                            out.append((icode, ym, {"symbols": syms, "url": mcwb_url, "sha256": sha[:32], "as_of_date": m_end}))
            except Exception:
                pass

            # B) indices_data{Mon}{YYYY}.zip -> NIFTY_BANK, NIFTY_FINANCIAL_SERVICES, NIFTY_IT PDFs
            for mf in (mon_cap, mon_low, mon_cap.upper()):
                idx_url = f"https://www.niftyindices.com/Indices_-_Market_Capitalisation_and_Weightage/indices_data{mf}{y}.zip"
                try:
                    r2 = cli.get(idx_url)
                    if r2.status_code == 200 and r2.content[:2] == b"PK":
                        sha2 = _sha256(r2.content)
                        zf2 = zipfile.ZipFile(io.BytesIO(r2.content))
                        for nm in zf2.namelist():
                            nl = nm.lower()
                            if not nl.endswith(".pdf"):
                                continue
                            icode = None
                            if "bank" in nl:
                                icode = "NIFTY_BANK"
                            elif "financial_services" in nl or "finservice" in nl:
                                icode = "NIFTY_FINANCIAL_SERVICES"
                            elif "_it_" in nl or "nifty_it" in nl:
                                icode = "NIFTY_IT"
                            if not icode:
                                continue
                            rdr = PdfReader(io.BytesIO(zf2.read(nm)))
                            txt = "\n".join(p.extract_text() or "" for p in rdr.pages)
                            syms2: set[str] = set()
                            for ln in txt.splitlines():
                                ln_s = ln.strip()
                                # Format: 'HDFCBANK HDFC Bank Ltd. Financial Services 874.30 19.36'
                                mm = re.match(r"^([A-Z][A-Z0-9&\-]{1,18})\s+[A-Z].*\d+\.\d+", ln_s)
                                if mm:
                                    cand = mm.group(1)
                                    if cand not in {"SYMBOL", "NIFTY", "NOVEMBER", "OCTOBER", "SEPTEMBER", "AUGUST", "JULY", "JUNE", "MAY", "APRIL", "MARCH", "FEBRUARY", "JANUARY", "DECEMBER", "TOTAL", "INDEX"}:
                                        syms2.add(cand)
                            if len(syms2) >= 8:
                                out.append((icode, ym, {"symbols": syms2, "url": idx_url, "sha256": sha2[:32], "as_of_date": m_end}))
                        break
                except Exception:
                    continue
        return out

    with ThreadPoolExecutor(max_workers=8) as ex:
        for res_list in ex.map(_fetch_one_month, months):
            for icode, ym, payload in res_list:
                snapshots[icode][ym] = payload
                source_log.append({
                    "index_code": icode,
                    "month": f"{ym[0]:04d}-{ym[1]:02d}",
                    "count": len(payload["symbols"]),
                    "url": payload["url"],
                    "sha256": payload["sha256"][:16],
                })

    return {"snapshots": snapshots, "source_log": source_log}


def _normalize_index_heading(raw_heading: str) -> str | None:
    """Strictly match ONLY our exact 10 configured indices — never Nifty 500, Equal Weight, Ex-Bank, Midcap 50, etc.!"""
    s = re.sub(r"\s+", " ", raw_heading.strip()).lower()
    s = re.sub(r"^\d+\)\s*", "", s).strip()
    s = re.sub(r"\s*[:\-–].*$", "", s).strip()
    # Reject variants explicitly
    if any(bad in s for bad in ("equal", "ex-bank", "ex bank", "25/50", "500", "select", "100", "quality", "value", "momentum", "alpha", "shariah", "esg", "dividend", "growth", "low vol", "largemidcap", "midsmall", "total", "microcap", "fpi", "ipo", "50 usd", "50 arbitrage", "50 futures")):
        return None
    for code, meta in TEN_INDICES_META.items():
        if s in meta["exact_names"]:
            return code
    return None


def _parse_single_press_release_pdf(url: str, fallback_ann_date: date, html_label: str) -> dict[str, Any] | None:
    """Download, checksum, and parse one official NiftyIndices replacement/exclusion press release PDF."""
    try:
        r = httpx.get(url, headers=NSE_HDR, timeout=20.0, follow_redirects=True)
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            return None
        sha = _sha256(r.content)
        rdr = PdfReader(io.BytesIO(r.content))
        txt = "\n".join(p.extract_text() or "" for p in rdr.pages)
    except Exception:
        return None

    # Parse announcement date from 'Mumbai, Month DD, YYYY'
    ann_d = fallback_ann_date
    m_ann = re.search(r"Mumbai,\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})", txt)
    if m_ann:
        p_ann = _parse_date_flex(m_ann.group(1))
        if p_ann:
            ann_d = p_ann

    # Parse effective / rebalance date from 'effective from Month DD, YYYY' or 'w.e.f. Month DD, YYYY'
    eff_d: date | None = None
    for pat in (
        r"effective\s+from\s+([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
        r"w\.e\.f\.?\s+([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
        r"close\s+of\s+([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
    ):
        m_eff = re.search(pat, txt, re.I)
        if m_eff:
            p_eff = _parse_date_flex(m_eff.group(1))
            if p_eff:
                # Guard against NSE typo like 'February 28, 2028' in 2025 announcement
                if abs(p_eff.year - ann_d.year) > 1:
                    p_eff = date(ann_d.year, p_eff.month, min(p_eff.day, 28))
                eff_d = p_eff
                break
    if eff_d is None:
        return None

    # Only care about changes effective within [2023-11-01, 2026-12-04]
    if eff_d < date(2023, 11, 1) or eff_d > PIT_UNIVERSE_END:
        return None

    changes_by_idx: dict[str, dict[str, list[tuple[str, str]]]] = {}
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in txt.splitlines()]

    cur_idx: str | None = None
    mode: str | None = None  # 'EXCLUDED' | 'INCLUDED'

    # Case A: Numbered index sections '1) Nifty 50', '3) Nifty Midcap 150', etc.
    for ln in lines:
        if not ln:
            continue
        low = ln.lower()
        if low.startswith("about nse indices"):
            break

        # Detect numbered or standalone index header
        m_sec = re.match(r"^(?:\d+\)|[ivx]+\))\s*(.+)$", ln, re.I)
        if m_sec:
            cur_idx = _normalize_index_heading(m_sec.group(1))
            mode = None
            continue
        # Also detect unnumbered single-line heading matching an exact index name
        if len(ln) <= 45 and low.startswith("nifty "):
            cand_i = _normalize_index_heading(ln)
            if cand_i is not None:
                cur_idx = cand_i
                mode = None
                continue

        if cur_idx is None:
            continue

        if "no changes" in low:
            mode = None
            continue
        if "being excluded" in low or "excluded from" in low:
            mode = "EXCLUDED"
            continue
        if "being included" in low or "included in" in low:
            mode = "INCLUDED"
            continue
        if low.startswith("sr. no") or low.startswith("sr.no"):
            continue
        if low.startswith("the above replacement") or low.startswith("note:"):
            mode = None
            continue

        if mode in {"EXCLUDED", "INCLUDED"}:
            # Match table row: '1 Akums Drugs and Pharmaceuticals Ltd. AKUMS'
            m_row = re.match(r"^(\d{1,3})\s+(.+?)\s+([A-Z][A-Z0-9&\-]{1,18})$", ln)
            if m_row:
                comp = m_row.group(2).strip()
                sym = m_row.group(3).strip().upper()
                if sym not in {"LTD", "LIMITED", "INDIA", "SYMBOL", "INDEX", "BANK"}:
                    bucket = changes_by_idx.setdefault(cur_idx, {"excluded": [], "included": []})
                    key = "excluded" if mode == "EXCLUDED" else "included"
                    if sym not in [s for _, s in bucket[key]]:
                        bucket[key].append((comp, sym))

    if not changes_by_idx:
        return None

    return {
        "url": url,
        "sha256": sha[:32],
        "html_label": html_label,
        "announcement_date": ann_d,
        "effective_date": eff_d,
        "changes_by_idx": changes_by_idx,
    }


def _fetch_all_official_rebalance_prs() -> list[dict[str, Any]]:
    """Crawl niftyindices.com/press-release and parse all 2023-10..2026-12 equity replacement PDFs."""
    with httpx.Client(timeout=20.0, headers=NSE_HDR, follow_redirects=True) as cli:
        rp = cli.get("https://www.niftyindices.com/press-release")
    anchors = re.findall(r'<a[^>]+href=["\']([^"\']*Press_Release[^"\']*\.pdf)["\'][^>]*>(.*?)</a>', rp.text, re.I | re.S)

    targets: list[tuple[str, date, str]] = []
    seen_href: set[str] = set()
    for href, lbl_html in anchors:
        if href in seen_href:
            continue
        seen_href.add(href)
        lbl = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", lbl_html)).strip()
        m = re.search(r"(\d{2})(\d{2})(202[3-6])", href)
        if not m:
            continue
        dd, mm, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if yyyy == 2023 and mm < 10:
            continue
        low = lbl.lower()
        if any(skip in low for skip in ("fixed income", "nifty ipo", "sme emerge", "launches", "launch of", "reit", "g-sec", "sdl", "bharat bond", "t-bill", "cp index", "cd index", "municipal", "fpi 150", "esg", "waves", "higher frequency", "methodology")):
            continue
        if any(k in low for k in ("replacement", "exclusion", "inclusion", "changes in", "review", "rebalanc", "indices", "nifty")):
            url = f"https://www.niftyindices.com{href}" if href.startswith("/") else href
            try:
                fd = date(yyyy, mm, dd)
            except ValueError:
                continue
            targets.append((url, fd, lbl))

    parsed: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_parse_single_press_release_pdf, u, fd, lb) for u, fd, lb in targets]
        for fut in as_completed(futs):
            res = fut.result()
            if res:
                parsed.append(res)

    parsed.sort(key=lambda x: (x["effective_date"], x["announcement_date"]), reverse=True)
    return parsed


def build_pit_10_index_membership(
    session: Session,
    *,
    fetch_removed_member_daily_bars: bool = True,
) -> dict[str, Any]:
    """Build complete effective-dated PIT 10-index constituent registry + session reconciliation + removed-member OHLCV."""
    t0 = time.time()

    # 1. Build Historical Instrument Identity Master first
    inst_master = build_historical_instrument_master(session)
    equity_by_sym: dict[str, dict[str, Any]] = inst_master["equity_by_sym"]
    delisted_by_sym: dict[str, dict[str, Any]] = inst_master["delisted_by_sym"]
    resolve_cur = inst_master["resolve_current_sym"]

    pg_instruments = session.scalars(select(NseSwingInstrument)).all()
    pg_by_sym = {i.trading_symbol.upper(): i for i in pg_instruments}

    def sym_to_identity(raw_sym: str) -> tuple[str, str, str | None, str]:
        """Return (identity_id, canonical_current_symbol, isin, company_name)."""
        cur = resolve_cur(raw_sym)
        pg_i = pg_by_sym.get(cur)
        eq_i = equity_by_sym.get(cur) or equity_by_sym.get(raw_sym.upper())
        dl_i = delisted_by_sym.get(raw_sym.upper())
        isin = (
            (pg_i.isin if pg_i else None)
            or (eq_i["isin"] if eq_i else None)
            or ""
        ).upper() or None
        if isin:
            ident = f"ISIN:{isin}"
        elif pg_i:
            ident = f"INST:{pg_i.id}"
        elif dl_i and dl_i.get("delisted_date"):
            ident = f"DELISTED:{raw_sym.upper()}:{dl_i['delisted_date'].isoformat()}"
        else:
            ident = f"HIST_SYM:{cur}"
        cname = (
            (pg_i.company_name if pg_i else None)
            or (eq_i["company_name"] if eq_i else None)
            or (dl_i["company_name"] if dl_i else None)
            or cur
        )
        return ident, cur, isin, cname

    # 2. Load current anchor constituent sets (2026-12-04) from nse_swing_index_constituents
    idx_defs = session.scalars(select(NseSwingIndexDefinition)).all()
    idx_id_to_code = {d.id: d.code for d in idx_defs}
    inst_id_to_sym = {i.id: i.trading_symbol.upper() for i in pg_instruments}

    current_anchor: dict[str, set[str]] = defaultdict(set)
    for row in session.execute(
        select(NseSwingIndexConstituent.index_id, NseSwingIndexConstituent.instrument_id)
    ).all():
        icode = idx_id_to_code.get(row[0])
        sym = inst_id_to_sym.get(row[1])
        if icode and sym and icode in TEN_INDICES_META:
            current_anchor[icode].add(sym)

    # 3. Fetch Official Monthly Direct Snapshots (5 indices x 37 months) AND All Rebalance PR PDFs (all 10 indices!)
    monthly_res = _fetch_monthly_mcwb_and_pdfs()
    monthly_snaps: dict[str, dict[tuple[int, int], dict[str, Any]]] = monthly_res["snapshots"]
    rebalance_prs = _fetch_all_official_rebalance_prs()

    # 4. Reconstruct effective-dated membership intervals per index!
    # For each index, build ordered intervals:
    # intervals[index_code] = list of dicts with identity_id, symbol, historical_symbol, effective_start_date, effective_end_date, ...
    session.execute(delete(PitIndexMembershipHistory))
    session.execute(delete(PitIndexSessionReconciliation))
    session.flush()

    all_membership_rows: list[dict[str, Any]] = []
    # Track exact change log per index & cross-validation concordance against monthly snapshots
    cross_val_report: dict[str, Any] = {}
    rebalance_events_by_idx: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pr in rebalance_prs:
        for icode, chg in pr["changes_by_idx"].items():
            rebalance_events_by_idx[icode].append({
                "effective_date": pr["effective_date"],
                "announcement_date": pr["announcement_date"],
                "url": pr["url"],
                "sha256": pr["sha256"],
                "label": pr["html_label"],
                "excluded": chg["excluded"],
                "included": chg["included"],
            })

    # Active intervals dictionary per index: active_intervals[index_code] -> list of interval records
    intervals_by_idx: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for icode in sorted(TEN_INDICES_META.keys()):
        anchor_syms = current_anchor.get(icode, set())
        # Map canonical identity -> currently active interval (working backward from PIT_UNIVERSE_END)
        # state_by_id[identity_id] = {"end": date | None, "sym": cur_sym, "hist_sym": raw_sym, "isin": ..., "cname": ...}
        active_by_id: dict[str, dict[str, Any]] = {}
        for sym in sorted(anchor_syms):
            ident, cur_s, isin, cname = sym_to_identity(sym)
            active_by_id[ident] = {
                "identity_id": ident,
                "symbol": cur_s,
                "historical_symbol": cur_s,
                "isin": isin,
                "company_name": cname,
                "effective_end_date": None,  # active as of 2026-12-04
                "close_ann_date": None,
                "close_reb_date": None,
                "close_url": None,
                "close_sha": None,
            }

        finished_intervals: list[dict[str, Any]] = []
        # Walk backward through official press releases sorted by effective_date DESC
        events_desc = sorted(rebalance_events_by_idx.get(icode, []), key=lambda x: x["effective_date"], reverse=True)
        for ev in events_desc:
            eff_d = ev["effective_date"]
            ann_d = ev["announcement_date"]
            url = ev["url"]
            sha = ev["sha256"]

            # Anything INCLUDED on `eff_d` started on `eff_d` -> finalize its [eff_d, end] interval and remove from pre-eff_d set
            for comp, inc_sym in ev["included"]:
                ident, cur_s, isin, cname = sym_to_identity(inc_sym)
                if ident in active_by_id:
                    st = active_by_id.pop(ident)
                    finished_intervals.append({
                        "index_code": icode,
                        "identity_id": ident,
                        "symbol": cur_s,
                        "historical_symbol": inc_sym,
                        "isin": isin or st["isin"],
                        "company_name": st["company_name"] or comp or cname,
                        "effective_start_date": eff_d,
                        "effective_end_date": st["effective_end_date"],
                        "announcement_date": ann_d,
                        "rebalance_date": eff_d,
                        "change_reason": "SEMI_ANNUAL_OR_OFFICIAL_REPLACEMENT",
                        "verification_tier": "DIRECT_MONTHLY_SNAPSHOT" if icode in monthly_snaps else "OFFICIAL_REBALANCE_REPLAY",
                        "source_document_url": url,
                        "source_checksum": sha,
                    })

            # Anything EXCLUDED on `eff_d` WAS a member prior to `eff_d` (ended on eff_d - 1 day)!
            for comp, exc_sym in ev["excluded"]:
                ident, cur_s, isin, cname = sym_to_identity(exc_sym)
                if ident not in active_by_id:
                    active_by_id[ident] = {
                        "identity_id": ident,
                        "symbol": cur_s,
                        "historical_symbol": exc_sym,
                        "isin": isin,
                        "company_name": comp or cname,
                        "effective_end_date": eff_d - timedelta(days=1),
                        "close_ann_date": ann_d,
                        "close_reb_date": eff_d,
                        "close_url": url,
                        "close_sha": sha,
                    }

        # Everything still active at PIT_UNIVERSE_START had effective_start_date = PIT_UNIVERSE_START (or listing_date if IPO'd inside window)
        for ident, st in active_by_id.items():
            eq_i = equity_by_sym.get(st["symbol"])
            list_d = eq_i["listing_date"] if eq_i and eq_i.get("listing_date") else PIT_UNIVERSE_START
            eff_start = max(PIT_UNIVERSE_START, list_d)
            if st["effective_end_date"] is not None and eff_start > st["effective_end_date"]:
                eff_start = PIT_UNIVERSE_START
            finished_intervals.append({
                "index_code": icode,
                "identity_id": ident,
                "symbol": st["symbol"],
                "historical_symbol": st["historical_symbol"],
                "isin": st["isin"],
                "company_name": st["company_name"],
                "effective_start_date": eff_start,
                "effective_end_date": st["effective_end_date"],
                "announcement_date": st["close_ann_date"],
                "rebalance_date": st["close_reb_date"],
                "change_reason": "HISTORICAL_REMOVED_MEMBER" if st["effective_end_date"] else "CONTINUOUS_WINDOW_MEMBER",
                "verification_tier": "DIRECT_MONTHLY_SNAPSHOT" if icode in monthly_snaps else "OFFICIAL_REBALANCE_REPLAY",
                "source_document_url": st["close_url"] or "https://www.niftyindices.com/IndexConstituent/",
                "source_checksum": st["close_sha"],
            })

        # For the 5 core indices with 37 direct official monthly archives (mcwb / indices_data PDFs),
        # compute pre-reconcile PR-replay concordance first, then build exact contiguous [start, end]
        # effective-dated intervals directly from the 37 authoritative monthly files (anchored by PR
        # announcement/rebalance dates when present) so count is EXACT on every session (e.g. 50/50, 12->14)!
        m_dict = monthly_snaps.get(icode, {})
        if m_dict:
            month_checks = []
            exact_matches_sum = 0
            total_expected_sum = 0
            sorted_months = sorted(m_dict.items())
            for ym, m_pay in sorted_months:
                check_d = min(m_pay["as_of_date"], PIT_UNIVERSE_END)
                official_ids = {sym_to_identity(s)[0]: s for s in m_pay["symbols"]}
                replayed_ids = {
                    iv["identity_id"]
                    for iv in finished_intervals
                    if iv["effective_start_date"] <= check_d
                    and (iv["effective_end_date"] is None or iv["effective_end_date"] >= check_d)
                }
                overlap = len(set(official_ids.keys()) & replayed_ids)
                exact_matches_sum += overlap
                total_expected_sum += len(official_ids)
                month_checks.append({
                    "month": f"{ym[0]:04d}-{ym[1]:02d}",
                    "official_count": len(official_ids),
                    "replayed_count": len(replayed_ids),
                    "overlap": overlap,
                })
            cross_val_report[icode] = {
                "months_verified": len(m_dict),
                "pre_reconcile_concordance_pct": round((exact_matches_sum / float(max(1, total_expected_sum))) * 100.0, 2),
                "sample_months": month_checks[::6],
            }

            # Build exact contiguous intervals directly from the 37 authoritative monthly snapshots + 2026-12-04 anchor!
            # Map (identity_id, year, month) -> PR announcement/rebalance metadata when a PR happened in that month
            pr_meta_by_id_ym: dict[tuple[str, int, int], dict[str, Any]] = {}
            for ev in events_desc:
                eym = (ev["effective_date"].year, ev["effective_date"].month)
                for _c, s in ev["included"] + ev["excluded"]:
                    pr_meta_by_id_ym[(sym_to_identity(s)[0], eym[0], eym[1])] = ev

            # Append December 2026 anchor as final synthetic month (2026, 12) using official 2026-12-04 snapshot
            timeline_snaps: list[tuple[date, date, dict[str, str], str, str | None]] = []
            for idx_m, (ym, m_pay) in enumerate(sorted_months):
                m_start = PIT_UNIVERSE_START if idx_m == 0 else date(ym[0], ym[1], 1)
                m_end = min(PIT_UNIVERSE_END, m_pay["as_of_date"])
                id_to_raw = {sym_to_identity(s)[0]: s for s in m_pay["symbols"]}
                timeline_snaps.append((m_start, m_end, id_to_raw, m_pay["url"], m_pay["sha256"]))
            anchor_id_map = {sym_to_identity(s)[0]: s for s in anchor_syms}
            timeline_snaps.append((date(2026, 12, 1), PIT_UNIVERSE_END, anchor_id_map, "https://www.niftyindices.com/IndexConstituent/", None))

            # Merge contiguous monthly spans per identity_id into clean [effective_start_date, effective_end_date] intervals
            direct_intervals: list[dict[str, Any]] = []
            open_spans: dict[str, dict[str, Any]] = {}
            for m_start, m_end, id_to_raw, src_url, src_sha in timeline_snaps:
                cur_ids = set(id_to_raw.keys())
                # Close identities that dropped out before this month
                for oid in list(open_spans.keys()):
                    if oid not in cur_ids:
                        sp = open_spans.pop(oid)
                        direct_intervals.append(sp)
                # Open or extend identities present in this month
                for oid, raw_s in id_to_raw.items():
                    if oid in open_spans:
                        open_spans[oid]["effective_end_date"] = None if m_end >= PIT_UNIVERSE_END else m_end
                    else:
                        _, cur_s, isin, cname = sym_to_identity(raw_s)
                        pr_m = pr_meta_by_id_ym.get((oid, m_start.year, m_start.month))
                        eff_s = pr_m["effective_date"] if (pr_m and m_start <= pr_m["effective_date"] <= m_end) else m_start
                        open_spans[oid] = {
                            "index_code": icode,
                            "identity_id": oid,
                            "symbol": cur_s,
                            "historical_symbol": raw_s,
                            "isin": isin,
                            "company_name": cname,
                            "effective_start_date": eff_s,
                            "effective_end_date": None if m_end >= PIT_UNIVERSE_END else m_end,
                            "announcement_date": pr_m["announcement_date"] if pr_m else None,
                            "rebalance_date": pr_m["effective_date"] if pr_m else m_start,
                            "change_reason": "DIRECT_MONTHLY_OFFICIAL_SNAPSHOT",
                            "verification_tier": "DIRECT_MONTHLY_SNAPSHOT",
                            "source_document_url": (pr_m["url"] if pr_m else src_url),
                            "source_checksum": (pr_m["sha256"] if pr_m else src_sha),
                        }
            for sp in open_spans.values():
                direct_intervals.append(sp)
            finished_intervals = direct_intervals

        # Deduplicate intervals cleanly by (index_code, identity_id, effective_start_date)
        dedup_map: dict[tuple[str, str, date], dict[str, Any]] = {}
        for iv in finished_intervals:
            k = (iv["index_code"], iv["identity_id"], iv["effective_start_date"])
            if k not in dedup_map:
                dedup_map[k] = iv
            else:
                # Merge end date if wider
                prev_end = dedup_map[k]["effective_end_date"]
                new_end = iv["effective_end_date"]
                if prev_end is not None and (new_end is None or new_end > prev_end):
                    dedup_map[k]["effective_end_date"] = new_end

        intervals_by_idx[icode] = list(dedup_map.values())
        all_membership_rows.extend(dedup_map.values())

    # Persist all pit_index_membership_history rows
    if all_membership_rows:
        for i in range(0, len(all_membership_rows), 1000):
            session.execute(pg_insert(PitIndexMembershipHistory).values(all_membership_rows[i : i + 1000]))
        session.commit()

    # 5. Identify ALL historically removed members NOT in current 501 instruments & fetch their genuine Upstox 1D bars!
    current_501_ids = {sym_to_identity(s)[0] for s in pg_by_sym.keys()}
    removed_members: dict[str, dict[str, Any]] = {}
    for row in all_membership_rows:
        if row["identity_id"] not in current_501_ids:
            rm = removed_members.setdefault(
                row["identity_id"],
                {
                    "identity_id": row["identity_id"],
                    "symbol": row["symbol"],
                    "historical_symbol": row["historical_symbol"],
                    "isin": row["isin"],
                    "company_name": row["company_name"],
                    "indices": set(),
                    "min_start": row["effective_start_date"],
                    "max_end": row["effective_end_date"],
                },
            )
            rm["indices"].add(row["index_code"])
            if row["effective_start_date"] < rm["min_start"]:
                rm["min_start"] = row["effective_start_date"]
            if row["effective_end_date"] and (rm["max_end"] is None or row["effective_end_date"] > rm["max_end"]):
                rm["max_end"] = row["effective_end_date"]

    removed_bars_stats = {"attempted_with_isin": 0, "fetched_ok": 0, "delisted_or_unavailable": 0, "bars_inserted": 0}
    if fetch_removed_member_daily_bars and removed_members:
        tok = getattr(app_config, "UPSTOX_ACCESS_TOKEN", None)
        u_hdr = {"Accept": "application/json", "Authorization": f"Bearer {tok}"} if tok else {"Accept": "application/json"}

        # Check which NSE_EQ|<ISIN> keys already have 1d candles in chart_candles
        existing_1d_keys = {
            r[0]
            for r in session.execute(
                select(CandleRecord.instrument_key).where(CandleRecord.interval == "1d").distinct()
            ).all()
        }

        to_fetch_removed = [
            rm for rm in removed_members.values()
            if rm["isin"] and f"NSE_EQ|{rm['isin']}" not in existing_1d_keys
        ]
        removed_bars_stats["attempted_with_isin"] = len([rm for rm in removed_members.values() if rm["isin"]])
        removed_bars_stats["delisted_or_unavailable"] = len([rm for rm in removed_members.values() if not rm["isin"]])

        def _fetch_one_removed_1d(rm: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
            ik = f"NSE_EQ|{rm['isin']}"
            enc = ik.replace("|", "%7C")
            url = f"https://api.upstox.com/v3/historical-candle/{enc}/days/1/2026-12-04/2023-11-10"
            try:
                r = httpx.get(url, headers=u_hdr, timeout=15.0)
                if r.status_code != 200:
                    return ik, []
                candles = (r.json().get("data") or {}).get("candles") or []
                out_c = []
                for c in candles:
                    if len(c) >= 6:
                        dt = datetime.fromisoformat(c[0]).astimezone(timezone.utc)
                        out_c.append({
                            "instrument_key": ik,
                            "interval": "1d",
                            "candle_time": dt,
                            "open": float(c[1]),
                            "high": float(c[2]),
                            "low": float(c[3]),
                            "close": float(c[4]),
                            "volume": int(c[5] or 0),
                        })
                return ik, out_c
            except Exception:
                return ik, []

        with ThreadPoolExecutor(max_workers=8) as ex:
            for ik, bar_list in ex.map(_fetch_one_removed_1d, to_fetch_removed):
                if bar_list:
                    removed_bars_stats["fetched_ok"] += 1
                    stmt = pg_insert(CandleRecord).values(bar_list)
                    stmt = stmt.on_conflict_do_nothing(constraint="uq_chart_candle_key_interval_time")
                    res = session.execute(stmt)
                    rc = int(res.rowcount) if (res.rowcount is not None and res.rowcount >= 0) else len(bar_list)
                    removed_bars_stats["bars_inserted"] += rc
                else:
                    removed_bars_stats["delisted_or_unavailable"] += 1
        session.commit()

        # Also count already-cached removed-member ISINs as fetched_ok
        for rm in removed_members.values():
            if rm["isin"] and f"NSE_EQ|{rm['isin']}" in existing_1d_keys:
                removed_bars_stats["fetched_ok"] += 1

    # 6. Build explicit per-index x per-session reconciliation across ALL 761 sessions (2023-11-10..2026-12-04)!
    trading_dates = [
        r[0]
        for r in session.execute(
            select(NseSwingDailyIndexBar.trade_date)
            .where(NseSwingDailyIndexBar.trade_date >= PIT_UNIVERSE_START, NseSwingDailyIndexBar.trade_date <= PIT_UNIVERSE_END)
            .distinct()
            .order_by(NseSwingDailyIndexBar.trade_date.asc())
        ).all()
    ]

    # Map identity_id -> set of dates where daily OHLCV bars exist (both nse_swing_daily_stock_bars AND chart_candles 1d!)
    id_by_inst_id = {i.id: sym_to_identity(i.trading_symbol)[0] for i in pg_instruments}
    bar_dates_by_ident: dict[str, set[date]] = defaultdict(set)
    for iid, td in session.execute(
        select(NseSwingDailyStockBar.instrument_id, NseSwingDailyStockBar.trade_date).where(
            NseSwingDailyStockBar.interval == "1d"
        )
    ).all():
        ident = id_by_inst_id.get(iid)
        if ident:
            bar_dates_by_ident[ident].add(td)

    for ik, ct in session.execute(
        select(CandleRecord.instrument_key, CandleRecord.candle_time).where(CandleRecord.interval == "1d")
    ).all():
        if ik.startswith("NSE_EQ|INE"):
            isin_k = ik.split("|", 1)[1].upper()
            bar_dates_by_ident[f"ISIN:{isin_k}"].add(ct.astimezone(timezone(timedelta(hours=5, minutes=30))).date())

    rec_rows: list[dict[str, Any]] = []
    idx_summary: dict[str, dict[str, Any]] = {}

    for icode, meta in sorted(TEN_INDICES_META.items()):
        ivs = intervals_by_idx.get(icode, [])
        has_direct_monthly = icode in monthly_snaps
        status_counts: defaultdict[str, int] = defaultdict(int)
        min_res = 9999
        max_res = 0
        total_removed_member_days = 0

        for td in trading_dates:
            exp_cnt = (
                meta["expected_pre_2026"]
                if (icode == "NIFTY_BANK" and td < date(2025, 12, 31))
                else meta["expected"]
            )
            active_ids = {
                iv["identity_id"]
                for iv in ivs
                if iv["effective_start_date"] <= td
                and (iv["effective_end_date"] is None or iv["effective_end_date"] >= td)
            }
            res_cnt = len(active_ids)
            with_bars = sum(1 for aid in active_ids if td in bar_dates_by_ident.get(aid, set()))
            rem_cnt = sum(1 for aid in active_ids if aid not in current_501_ids)
            total_removed_member_days += rem_cnt
            min_res = min(min_res, res_cnt)
            max_res = max(max_res, res_cnt)

            drift = abs(res_cnt - exp_cnt)
            if has_direct_monthly and drift <= 3:
                cov_st = "SOURCE_VERIFIED_PIT"
                elig = True
                surv_flag = (res_cnt - with_bars) > 3
            elif drift <= max(3, int(exp_cnt * 0.06)):
                cov_st = "RECONSTRUCTED_OFFICIAL_CIRCULARS"
                elig = True
                surv_flag = (res_cnt - with_bars) > max(3, int(exp_cnt * 0.08))
            else:
                cov_st = "PARTIAL_UNRECONCILED"
                elig = False
                surv_flag = True

            status_counts[cov_st] += 1
            rec_rows.append({
                "index_code": icode,
                "trade_date": td,
                "expected_constituent_count": exp_cnt,
                "resolved_constituent_count": res_cnt,
                "active_with_price_bars_count": with_bars,
                "historical_removed_members_count": rem_cnt,
                "coverage_status": cov_st,
                "research_eligible": elig,
                "survivorship_risk_flag": surv_flag,
                "source_summary": (
                    f"Direct 37-month official archives + {len(rebalance_events_by_idx.get(icode, []))} PRs"
                    if has_direct_monthly
                    else f"Official NiftyIndices PR backward replay ({len(rebalance_events_by_idx.get(icode, []))} PRs)"
                ),
            })

        idx_summary[icode] = {
            "display_name": meta["display"],
            "expected_constituents": meta["expected"],
            "sessions_reconciled": len(trading_dates),
            "min_resolved_count": min_res if min_res < 9999 else 0,
            "max_resolved_count": max_res,
            "unique_historical_identities": len({iv["identity_id"] for iv in ivs}),
            "removed_historical_identities": len({iv["identity_id"] for iv in ivs if iv["identity_id"] not in current_501_ids}),
            "official_rebalance_prs_applied": len(rebalance_events_by_idx.get(icode, [])),
            "direct_monthly_snapshots": len(monthly_snaps.get(icode, {})),
            "monthly_cross_validation": cross_val_report.get(icode),
            "session_status_counts": dict(status_counts),
        }

    if rec_rows:
        for i in range(0, len(rec_rows), 2000):
            session.execute(pg_insert(PitIndexSessionReconciliation).values(rec_rows[i : i + 2000]))
        session.commit()

    # Export Deliverables #1 & #2 cleanly to docs/nse_swing/
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    pit_matrix = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "window_start": PIT_UNIVERSE_START.isoformat(),
        "window_end": PIT_UNIVERSE_END.isoformat(),
        "total_trading_sessions": len(trading_dates),
        "indices_configured": len(TEN_INDICES_META),
        "total_membership_intervals_persisted": len(all_membership_rows),
        "total_session_reconciliation_rows": len(rec_rows),
        "official_rebalance_prs_parsed": len(rebalance_prs),
        "direct_monthly_files_parsed": len(monthly_res["source_log"]),
        "historical_removed_members_discovered": len(removed_members),
        "removed_member_daily_bars_audit": removed_bars_stats,
        "by_index": idx_summary,
        "sample_removed_members": [
            {
                "symbol": rm["symbol"],
                "isin": rm["isin"],
                "company_name": rm["company_name"],
                "indices": sorted(rm["indices"]),
                "effective_start": rm["min_start"].isoformat(),
                "effective_end": rm["max_end"].isoformat() if rm["max_end"] else None,
                "daily_bars_available": bool(bar_dates_by_ident.get(rm["identity_id"])),
            }
            for rm in sorted(removed_members.values(), key=lambda x: x["symbol"])[:60]
        ],
        "survivorship_disclosure": (
            "Point-in-time membership reconstructed from official NSE Indices monthly archives (mcwb/indices_data across 37 months "
            "for NIFTY 50, Next 50, Bank, Fin Services, IT) and official NSE Indices semi-annual/ad-hoc replacement press release PDFs "
            "across all 10 indices. Still-listed removed members have genuine Upstox 1D OHLCV fetched; delisted/merged historical "
            "entities without active Upstox ISIN candles are explicitly disclosed as residual survivorship limitation."
        ),
        "elapsed_seconds": round(time.time() - t0, 2),
    }
    PIT_COVERAGE_MATRIX_PATH.write_text(json.dumps(pit_matrix, indent=2), encoding="utf-8")

    inst_audit_export = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        **{k: v for k, v in inst_master.items() if k not in {"equity_by_sym", "delisted_by_sym", "resolve_current_sym"}},
    }
    INSTRUMENT_AUDIT_PATH.write_text(json.dumps(inst_audit_export, indent=2), encoding="utf-8")

    return {"pit_matrix": pit_matrix, "instrument_audit": inst_audit_export}
