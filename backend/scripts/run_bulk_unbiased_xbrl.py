"""Polite Bulk Date-Range Unbiased Full-Mainboard PIT XBRL Ingester (Workstream 3).

ARCHITECTURE (Zero Akamai Burst + Zero Outcome Selection Bias):
- Phase A (~45s, 1 thread, 1.1s sleep between calls): Queries NSE's official date-range
  endpoints (`corporates-financial-results`, `integrated-filing-results&size=6000`,
  `corporate-share-holdings-master`) WITHOUT symbol filtering -> indexes ALL ~2,500+
  NSE Mainboard companies (including delisted 2015–2020 companies!) in ~34 polite calls!
- Phase B (~6–10m, 4 polite keep-alive workers hitting ONLY `nsearchives.nseindia.com`
  static archives with automatic circuit-breaker backoff on any 403/429): Downloads &
  parses key PIT anchor Ind-AS Financial & Shareholding XBRLs for ALL eligible Mainboard
  companies (2015 for purged 2016-2021 TRAIN, 2019-2020 for purged 2021-2026 OOS TEST,
  and 2025-2026 for Current NSE Screener), preserving NULLs honestly.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.multibagger.models import (
    MbCompanyMaster,
    MbDailyPrice,
    MbFilingInventory,
    MbIngestionJob,
    MbPitFinancial,
    MbPitShareholding,
)
from app.multibagger.xbrl_parsers import (
    XBRL_CACHE_DIR,
    _NSE_API_HEADERS,
    _NSE_ARCHIVE_HEADERS,
    _parse_date_flex,
    _parse_dt_flex,
    _to_float,
    parse_indas_financial_xbrl_bytes,
    parse_shareholding_xbrl_bytes,
)
from app.storage import database as db

_tls = threading.local()


def _get_arch_client() -> httpx.Client:
    cli = getattr(_tls, "arch", None)
    if cli is None:
        cli = httpx.Client(
            timeout=httpx.Timeout(connect=8.0, read=16.0, write=8.0, pool=8.0),
            headers=_NSE_ARCHIVE_HEADERS,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
        )
        _tls.arch = cli
    return cli


def _download_xml_polite(url: str) -> tuple[bytes | None, int]:
    """Return `(xml_bytes, http_status)` using disk cache first; `http_status=0` means cache hit."""
    if not url or not url.startswith("http"):
        return None, -1
    # Normalize `.in` -> `.com` (official nsearchives domain)
    url_norm = url.replace("https://nsearchives.nseindia.in/", "https://nsearchives.nseindia.com/")
    XBRL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(url_norm.encode("utf-8")).hexdigest()[:24]
    cpath = XBRL_CACHE_DIR / f"{h}.xml"
    if cpath.exists() and cpath.stat().st_size > 200:
        return cpath.read_bytes(), 0
    # Also check original hash if `.in` was cached earlier
    if url_norm != url:
        h2 = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        cpath2 = XBRL_CACHE_DIR / f"{h2}.xml"
        if cpath2.exists() and cpath2.stat().st_size > 200:
            return cpath2.read_bytes(), 0
    cli = _get_arch_client()
    try:
        r = cli.get(url_norm)
        if r.status_code == 200 and len(r.content) > 200 and b"<" in r.content[:200]:
            cpath.write_bytes(r.content)
            return r.content, 200
        return None, r.status_code
    except Exception:
        return None, -2


def run_phase_a_bulk_index(session) -> dict[str, Any]:
    """Phase A: Polite single-threaded bulk date-range indexing across ALL NSE Mainboard companies."""
    # Map BOTH current symbols AND historical symbols -> company_id!
    sym_to_cid: dict[str, str] = {}
    for co in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all():
        sym_to_cid[co.current_symbol.strip().upper()] = co.company_id
        for hs in json.loads(co.historical_symbols_json or "[]"):
            hsu = str(hs or "").strip().upper()
            if hsu and hsu not in sym_to_cid:
                sym_to_cid[hsu] = co.company_id

    inv_rows: list[dict[str, Any]] = []
    shp_json_summaries: list[dict[str, Any]] = []
    api_calls = 0
    api_403 = 0

    def _add_inv(cid: str, ftype: str, pe: date, bdt: datetime | None, cons: str, aud: str | None, xurl: str | None, ep: str, raw: dict) -> None:
        inv_rows.append({
            "company_id": cid,
            "filing_type": ftype,
            "period_end_date": pe,
            "broadcast_date": bdt.date() if bdt else None,
            "broadcast_timestamp_utc": bdt,
            "consolidated": (cons or "Unknown")[:24],
            "audited": (aud or "")[:24] or None,
            "xbrl_url": xurl,
            "source_endpoint": ep,
            "raw_json": json.dumps(raw),
        })

    # Key broadcast windows covering:
    # - 2015-04..2015-12 (FY15 Mar-end Annual + Jun/Sep15 quarters -> 2016-01-01 Purged TRAIN!)
    # - 2019-04..2020-12 (FY19/FY20 Annual + 4 trailing quarters -> 2021-01-04 Purged OOS TEST!)
    # - 2021-04..2024-06 (Annual Mar-end FY21..FY24 windows -> historical winner forensics!)
    legacy_windows = [
        ("01-04-2015", "30-06-2015"),
        ("01-07-2015", "30-09-2015"),
        ("01-10-2015", "31-12-2015"),
        ("01-04-2019", "30-06-2019"),
        ("01-07-2019", "30-09-2019"),
        ("01-10-2019", "31-12-2019"),
        ("01-01-2020", "31-03-2020"),
        ("01-04-2020", "30-06-2020"),
        ("01-07-2020", "30-09-2020"),
        ("01-10-2020", "31-12-2020"),
        ("01-04-2021", "30-06-2021"),
        ("01-04-2022", "30-06-2022"),
        ("01-04-2023", "30-06-2023"),
        ("01-04-2024", "30-06-2024"),
    ]

    # Integrated Filings 2025-2026 (Current NSE Screener: latest 8 quarters + FY25 & FY26 Annuals!)
    integrated_windows = [
        ("01-01-2025", "31-03-2025"),
        ("01-04-2025", "30-06-2025"),
        ("01-07-2025", "30-09-2025"),
        ("01-10-2025", "31-12-2025"),
        ("01-01-2026", "31-03-2026"),
        ("01-04-2026", "30-06-2026"),
        ("01-07-2026", "30-09-2026"),
        ("01-10-2026", "31-12-2026"),
    ]

    # Shareholding Patterns across all 3 eras (2015 H2, 2019-2020, 2025-2026!)
    shp_windows = [
        ("01-04-2015", "31-12-2015"),
        ("01-10-2019", "31-03-2020"),
        ("01-04-2020", "31-12-2020"),
        ("01-04-2025", "31-12-2025"),
        ("01-01-2026", "30-06-2026"),
        ("01-07-2026", "31-12-2026"),
    ]

    with httpx.Client(timeout=25.0, headers=_NSE_API_HEADERS, follow_redirects=True) as cli:
        # 1. Legacy Financials
        for f_d, t_d in legacy_windows:
            time.sleep(1.1)
            api_calls += 1
            url = f"https://www.nseindia.com/api/corporates-financial-results?index=equities&from_date={f_d}&to_date={t_d}&period=Quarterly"
            try:
                r = cli.get(url)
                if r.status_code == 403:
                    api_403 += 1
                    print(f"[PHASE_A] 403 on legacy {f_d}..{t_d} — backing off 25s", flush=True)
                    time.sleep(25.0)
                    continue
                if r.status_code != 200:
                    continue
                items = r.json()
                if not isinstance(items, list):
                    continue
                matched = 0
                for x in items:
                    su = str(x.get("symbol") or "").strip().upper()
                    cid = sym_to_cid.get(su)
                    if not cid:
                        continue
                    pe = _parse_date_flex(x.get("toDate"))
                    if not pe or pe < date(2015, 1, 1):
                        continue
                    bdt = _parse_dt_flex(x.get("broadCastDate") or x.get("exchdisstime") or x.get("filingDate"))
                    _add_inv(cid, "FINANCIAL_RESULT_LEGACY", pe, bdt, str(x.get("consolidated") or "Standalone"), x.get("audited"), x.get("xbrl"), "corporates-financial-results-bulk", x)
                    matched += 1
                print(f"[PHASE_A_LEGACY] {f_d}..{t_d}: raw={len(items)} matched_mb={matched}", flush=True)
            except Exception as e:
                print(f"[PHASE_A_LEGACY] {f_d}..{t_d} err={e}", flush=True)

        # 2. Integrated Filings (2025-2026)
        for f_d, t_d in integrated_windows:
            time.sleep(1.1)
            api_calls += 1
            url = f"https://www.nseindia.com/api/integrated-filing-results?index=equities&from_date={f_d}&to_date={t_d}&size=6000"
            try:
                r = cli.get(url)
                if r.status_code == 403:
                    api_403 += 1
                    print(f"[PHASE_A] 403 on integrated {f_d}..{t_d} — backing off 25s", flush=True)
                    time.sleep(25.0)
                    continue
                if r.status_code != 200:
                    continue
                j = r.json()
                items = j.get("data") if isinstance(j, dict) else (j if isinstance(j, list) else [])
                matched = 0
                for x in (items or []):
                    xurl = str(x.get("xbrl") or "")
                    cons_v = x.get("consolidated")
                    if not cons_v and "GOVERNANCE" in xurl.upper():
                        continue
                    su = str(x.get("symbol") or "").strip().upper()
                    cid = sym_to_cid.get(su)
                    if not cid:
                        continue
                    pe = _parse_date_flex(x.get("qe_Date"))
                    if not pe:
                        continue
                    bdt = _parse_dt_flex(x.get("broadcast_Date") or x.get("creation_Date"))
                    _add_inv(cid, "INTEGRATED_FILING_FINANCIAL", pe, bdt, str(cons_v or "Unknown"), x.get("audited"), xurl or None, "integrated-filing-results-bulk", x)
                    matched += 1
                print(f"[PHASE_A_INTEGRATED] {f_d}..{t_d}: raw={len(items or [])} matched_mb={matched}", flush=True)
            except Exception as e:
                print(f"[PHASE_A_INTEGRATED] {f_d}..{t_d} err={e}", flush=True)

        # 3. Bulk Shareholding Patterns (2015, 2019-2020, 2025-2026)
        for f_d, t_d in shp_windows:
            time.sleep(1.1)
            api_calls += 1
            url = f"https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&from_date={f_d}&to_date={t_d}"
            try:
                r = cli.get(url)
                if r.status_code == 403:
                    api_403 += 1
                    print(f"[PHASE_A] 403 on SHP {f_d}..{t_d} — backing off 25s", flush=True)
                    time.sleep(25.0)
                    continue
                if r.status_code != 200:
                    continue
                items = r.json()
                if not isinstance(items, list):
                    continue
                matched = 0
                for x in items:
                    su = str(x.get("symbol") or "").strip().upper()
                    cid = sym_to_cid.get(su)
                    if not cid:
                        continue
                    pe = _parse_date_flex(x.get("date"))
                    if not pe or pe < date(2015, 1, 1):
                        continue
                    bdt = _parse_dt_flex(x.get("broadcastDate") or x.get("submissionDate") or x.get("systemDate"))
                    b_date = bdt.date() if bdt else (pe + timedelta(days=21))
                    _add_inv(cid, "SHAREHOLDING_PATTERN", pe, bdt, "Entity", None, x.get("xbrl"), "corporate-share-holdings-master-bulk", x)
                    # Immediately capture official NSE JSON promoter/public summary (`ON CONFLICT DO NOTHING` so full XBRL stays richer!)
                    pr_v = _to_float(x.get("pr_and_prgrp"))
                    pub_v = _to_float(x.get("public_val"))
                    if pr_v is not None or pub_v is not None:
                        shp_json_summaries.append({
                            "company_id": cid,
                            "symbol": su,
                            "period_end_date": pe,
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
                            "source_url": x.get("xbrl"),
                            "validation_status": "NSE_JSON_SUMMARY_ONLY",
                            "raw_meta_json": json.dumps({"note": "Bulk NSE SHP JSON promoter/public summary; XBRL enriches FII/DII/Pledge/Shares"}),
                        })
                    matched += 1
                print(f"[PHASE_A_SHP] {f_d}..{t_d}: raw={len(items)} matched_mb={matched}", flush=True)
            except Exception as e:
                print(f"[PHASE_A_SHP] {f_d}..{t_d} err={e}", flush=True)

    # Bulk upsert filing inventory
    if inv_rows:
        dedup_inv = {
            (r["company_id"], r["filing_type"], r["period_end_date"], r["consolidated"], r["source_endpoint"]): r
            for r in inv_rows
        }
        vals = list(dedup_inv.values())
        for i in range(0, len(vals), 1000):
            ins = pg_insert(MbFilingInventory).values(vals[i : i + 1000])
            session.execute(
                ins.on_conflict_do_update(
                    constraint="uq_mb_filing_key",
                    set_={"broadcast_date": ins.excluded.broadcast_date, "xbrl_url": ins.excluded.xbrl_url},
                )
            )
        session.commit()

    # Insert JSON SHP summaries (`ON CONFLICT DO NOTHING` — never overwrites richer XBRL rows!)
    if shp_json_summaries:
        dedup_s = {(r["company_id"], r["period_end_date"], r["broadcast_date"]): r for r in shp_json_summaries}
        vals = list(dedup_s.values())
        for i in range(0, len(vals), 1000):
            session.execute(
                pg_insert(MbPitShareholding).values(vals[i : i + 1000]).on_conflict_do_nothing(constraint="uq_mb_pit_shp_key")
            )
        session.commit()

    inv_cos = int(session.scalar(select(func.count(func.distinct(MbFilingInventory.company_id)))) or 0)
    shp_cos = int(session.scalar(select(func.count(func.distinct(MbPitShareholding.company_id)))) or 0)
    return {
        "api_calls": api_calls,
        "api_403_count": api_403,
        "inventory_rows_indexed": len(inv_rows),
        "distinct_companies_in_inventory": inv_cos,
        "distinct_companies_with_shp": shp_cos,
    }


def run_phase_b_polite_xbrl_parse(session, *, workers: int = 4, max_xmls: int = 18000) -> dict[str, Any]:
    """Phase B: Download & parse key anchor Financial + SHP XBRLs across ALL indexed Mainboard companies (ZERO outcome bias!)."""
    co_map = {
        c.company_id: c.current_symbol
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()
    }

    # Check already-parsed (company_id, period_end_date) in mb_pit_financials (with full balance sheet or full parse!)
    already_fin_full = set(
        session.execute(
            select(MbPitFinancial.company_id, MbPitFinancial.period_end_date)
            .where(MbPitFinancial.source_endpoint != "stock_event_records_nse_xbrl_verified")
        ).all()
    )
    already_shp_full = set(
        session.execute(
            select(MbPitShareholding.company_id, MbPitShareholding.period_end_date)
            .where(MbPitShareholding.validation_status == "PARSED_VERIFIED")
        ).all()
    )

    # Pull all Mainboard filing inventory rows with XBRL URLs, grouped by company_id
    all_invs = list(
        session.scalars(
            select(MbFilingInventory).where(
                MbFilingInventory.xbrl_url.is_not(None),
                MbFilingInventory.company_id.in_(list(co_map.keys())),
            )
        ).all()
    )

    fin_by_cid: dict[str, list[MbFilingInventory]] = defaultdict(list)
    shp_by_cid: dict[str, list[MbFilingInventory]] = defaultdict(list)
    for fi in all_invs:
        if not str(fi.xbrl_url or "").startswith("http"):
            continue
        if fi.filing_type == "SHAREHOLDING_PATTERN":
            shp_by_cid[fi.company_id].append(fi)
        else:
            fin_by_cid[fi.company_id].append(fi)

    # Select high-value anchor XMLs per company (purely by alphabetical symbol — ZERO outcome bias!):
    # Priority 1: FY25/FY26 + latest 4 quarters (Current Screener)
    # Priority 2: 2019-2020 FY + Q2/Q3 2020 (2021-01-04 Purged OOS TEST!)
    # Priority 3: 2015 FY + Q2/Q3 2015 (2016-01-01 Purged TRAIN!)
    # Priority 4: Anchor SHP XBRLs (2026 latest, 2020 Sep/Dec, 2015 Sep/Dec -> gives Total Shares for PIT Market Cap & P/E!)
    tasks: list[tuple[int, str, str, MbFilingInventory]] = []  # (priority, kind, symbol, inv)

    for cid in sorted(co_map.keys(), key=lambda c: co_map[c]):
        sym = co_map[cid]
        # Financial filings deduped by period_end_date (prefer Consolidated!)
        by_pe: dict[date, list[MbFilingInventory]] = defaultdict(list)
        for fi in fin_by_cid.get(cid, []):
            by_pe[fi.period_end_date].append(fi)

        picked_fin: list[tuple[int, MbFilingInventory]] = []
        for pe, lst in sorted(by_pe.items(), reverse=True):
            if (cid, pe) in already_fin_full:
                continue
            cons = [x for x in lst if "CONSOL" in (x.consolidated or "").upper() and "NON" not in (x.consolidated or "").upper()]
            chosen = cons[0] if cons else lst[0]
            yr = pe.year
            if yr >= 2025:
                prio = 1 if (pe.month == 3 or yr == 2026) else 2
            elif yr == 2020 and pe.month in (3, 9, 6, 12):
                prio = 1 if pe.month in (3, 9) else 2
            elif yr == 2019 and pe.month == 3:
                prio = 2
            elif yr == 2015 and pe.month in (3, 9):
                prio = 1
            elif pe.month == 3 and 2021 <= yr <= 2024:
                prio = 3
            else:
                continue
            picked_fin.append((prio, chosen))

        # Keep up to 10 most valuable Financial XMLs per company (covers 2015, 2020, 2025-2026!)
        picked_fin.sort(key=lambda x: (x[0], -x[1].period_end_date.toordinal()))
        for prio, fi in picked_fin[:10]:
            tasks.append((prio, "FIN", sym, fi))

        # Anchor SHP XMLs (latest 2026, 2020 Sep/Dec, 2015 Sep/Dec -> max 3 per company!)
        s_by_pe: dict[date, MbFilingInventory] = {}
        for sf in shp_by_cid.get(cid, []):
            s_by_pe[sf.period_end_date] = sf
        picked_shp: list[tuple[int, MbFilingInventory]] = []
        # Latest 2025/2026
        recent_s = [sf for pe, sf in sorted(s_by_pe.items(), reverse=True) if pe.year >= 2025 and (cid, pe) not in already_shp_full]
        if recent_s:
            picked_shp.append((1, recent_s[0]))
        # 2020 Sep/Jun (before 2021-01-04 entry!)
        s20 = [sf for pe, sf in sorted(s_by_pe.items(), reverse=True) if pe.year == 2020 and pe.month in (9, 6, 3) and (cid, pe) not in already_shp_full]
        if s20:
            picked_shp.append((1, s20[0]))
        # 2015 Sep/Jun (before 2016-01-01 entry!)
        s15 = [sf for pe, sf in sorted(s_by_pe.items(), reverse=True) if pe.year == 2015 and pe.month in (9, 6, 3) and (cid, pe) not in already_shp_full]
        if s15:
            picked_shp.append((2, s15[0]))
        for prio, sf in picked_shp[:3]:
            tasks.append((prio, "SHP", sym, sf))

    tasks.sort(key=lambda t: (t[0], t[2]))
    tasks = tasks[:max_xmls]
    print(f"[PHASE_B_XBRL] planned_xml_tasks={len(tasks)} workers={workers} (zero outcome bias)", flush=True)

    t0 = time.time()
    buf_fin: list[dict[str, Any]] = []
    buf_shp: list[dict[str, Any]] = []
    done = 0
    cache_hits = 0
    http_200 = 0
    http_403 = 0
    parse_ok = 0
    stop_flag = threading.Event()

    def _work(task: tuple[int, str, str, MbFilingInventory]) -> dict[str, Any]:
        if stop_flag.is_set():
            return {"status": -99, "fin": [], "shp": []}
        _, kind, sym, fi = task
        raw, status = _download_xml_polite(str(fi.xbrl_url))
        if status == 403 or status == 429:
            return {"status": status, "fin": [], "shp": []}
        if not raw:
            return {"status": status, "fin": [], "shp": []}
        if kind == "FIN":
            b_date = fi.broadcast_date or (fi.period_end_date + timedelta(days=45))
            rows = parse_indas_financial_xbrl_bytes(
                raw,
                company_id=fi.company_id,
                symbol=sym,
                broadcast_date=b_date,
                broadcast_timestamp_utc=fi.broadcast_timestamp_utc,
                fallback_statement_type=fi.consolidated or "CONSOLIDATED",
                fallback_period_end=fi.period_end_date,
                source_url=fi.xbrl_url,
                source_endpoint=fi.source_endpoint,
            )
            return {"status": status, "fin": rows, "shp": []}
        else:
            b_date = fi.broadcast_date or (fi.period_end_date + timedelta(days=21))
            rec = parse_shareholding_xbrl_bytes(
                raw,
                company_id=fi.company_id,
                symbol=sym,
                period_end_date=fi.period_end_date,
                broadcast_date=b_date,
                source_url=fi.xbrl_url,
            )
            return {"status": status, "fin": [], "shp": [rec] if rec else []}

    def _flush() -> None:
        nonlocal buf_fin, buf_shp
        if buf_fin:
            dedup_f = {
                (r["company_id"], r["period_end_date"], r["statement_type"], r["frequency"], r["broadcast_date"]): r
                for r in buf_fin
            }
            vals = list(dedup_f.values())
            for i in range(0, len(vals), 500):
                ins_f = pg_insert(MbPitFinancial).values(vals[i : i + 500])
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
                            "cfo_cr": ins_f.excluded.cfo_cr,
                            "capex_cr": ins_f.excluded.capex_cr,
                            "fcf_cr": ins_f.excluded.fcf_cr,
                            "source_endpoint": ins_f.excluded.source_endpoint,
                        },
                    )
                )
        if buf_shp:
            dedup_s = {(r["company_id"], r["period_end_date"], r["broadcast_date"]): r for r in buf_shp}
            vals = list(dedup_s.values())
            for i in range(0, len(vals), 500):
                ins_s = pg_insert(MbPitShareholding).values(vals[i : i + 500])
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
        session.commit()
        buf_fin = []
        buf_shp = []

    consecutive_403 = 0
    if tasks:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_work, t) for t in tasks]
            for fut in as_completed(futs):
                res = fut.result()
                st = res["status"]
                if st == 0:
                    cache_hits += 1
                    consecutive_403 = 0
                elif st == 200:
                    http_200 += 1
                    consecutive_403 = 0
                elif st in (403, 429):
                    http_403 += 1
                    consecutive_403 += 1
                    if consecutive_403 >= 15:
                        print(f"[PHASE_B_CIRCUIT_BREAKER] {consecutive_403} consecutive HTTP {st} — stopping politely!", flush=True)
                        stop_flag.set()
                if res["fin"] or res["shp"]:
                    parse_ok += 1
                    buf_fin.extend(res["fin"])
                    buf_shp.extend(res["shp"])
                done += 1
                if done % 250 == 0:
                    _flush()
                    dt = max(1.0, time.time() - t0)
                    rate = done / dt
                    eta_m = (len(tasks) - done) / max(0.1, rate) / 60.0
                    print(
                        f"[PHASE_B_XBRL] {done}/{len(tasks)} | ok={parse_ok} 200={http_200} cache={cache_hits} 403={http_403} | "
                        f"{rate:.1f} xml/s | ETA {eta_m:.1f}m",
                        flush=True,
                    )
        _flush()

    fin_cos = int(session.scalar(select(func.count(func.distinct(MbPitFinancial.company_id)))) or 0)
    shp_cos = int(session.scalar(select(func.count(func.distinct(MbPitShareholding.company_id)))) or 0)
    fin_rows = int(session.scalar(select(func.count()).select_from(MbPitFinancial)) or 0)
    shp_rows = int(session.scalar(select(func.count()).select_from(MbPitShareholding)) or 0)

    # Record job status cleanly
    now = datetime.now(timezone.utc)
    j = session.get(MbIngestionJob, "STEP2_BULK_UNBIASED_MAINBOARD_XBRL")
    meta = {
        "selection_policy": "FULL_MAINBOARD_BULK_DATE_RANGE_ZERO_OUTCOME_BIAS",
        "tasks_planned": len(tasks),
        "tasks_done": done,
        "parse_ok": parse_ok,
        "http_200": http_200,
        "cache_hits": cache_hits,
        "http_403": http_403,
        "total_companies_with_pit_financials": fin_cos,
        "total_companies_with_pit_shareholding": shp_cos,
        "total_pit_financial_rows": fin_rows,
        "total_pit_shareholding_rows": shp_rows,
    }
    if j is None:
        j = MbIngestionJob(
            job_name="STEP2_BULK_UNBIASED_MAINBOARD_XBRL",
            status="DONE" if not stop_flag.is_set() else "PARTIAL_RATE_LIMITED",
            total_items=len(tasks),
            completed_items=done,
            failed_items=http_403,
            meta_json=json.dumps(meta),
            started_at=now,
            updated_at=now,
        )
        session.add(j)
    else:
        j.status = "DONE" if not stop_flag.is_set() else "PARTIAL_RATE_LIMITED"
        j.total_items = len(tasks)
        j.completed_items = done
        j.failed_items = http_403
        j.meta_json = json.dumps(meta)
        j.updated_at = now
    session.commit()
    return meta


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-xmls", type=int, default=14000)
    parser.add_argument("--skip-phase-a", action="store_true")
    args = parser.parse_args()

    db.initialize_database()
    assert not db._using_sqlite_fallback and db.engine.dialect.name == "postgresql", "PostgreSQL required!"

    with db.SessionLocal() as s:
        if not args.skip_phase_a:
            res_a = run_phase_a_bulk_index(s)
            print("PHASE_A_DONE:", json.dumps(res_a, indent=2), flush=True)
        res_b = run_phase_b_polite_xbrl_parse(s, workers=args.workers, max_xmls=args.max_xmls)
        print("PHASE_B_DONE:", json.dumps(res_b, indent=2), flush=True)


if __name__ == "__main__":
    main()
