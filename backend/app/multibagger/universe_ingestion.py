"""Full Historical NSE Universe Identity, PIT BhavCopy Membership, Sector Enrichment & Resumable Price Ingestion.

Covers the broadest verifiable NSE equity universe:
- Active NSE Mainboard (`EQUITY_L.csv`, EQ/BE/BZ excluding ETFs/REITs/InvITs/Debt)
- Separate NSE SME Emerge lane (`SME_EQUITY_L.csv`, `listing_segment='SME'`, `is_sme=True`)
- Official Delisted Companies (`delisted.csv`) + Historical Delisted/Merged/Suspended stocks recovered
  directly from official NSE BhavCopies (`2016-01-01`..`2026-12-22`) into `mb_universe_snapshots`
  and `mb_daily_prices` (`price_basis='NSE_BHAVCOPY_RAW'`)
- Official Symbol Renames (`symbolchange.csv`) into `mb_symbol_history`
- Benchmark Indices (`INDEX:NIFTY500`, `INDEX:NIFTY50`)
- Resumable, rate-limited Upstox V3 daily OHLCV ingestion tracked in `mb_ingestion_jobs`
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import re
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import config as app_config
from app.multibagger.ca_proofs import (
    MB_ARTIFACT_DIR,
    VERIFIED_NSE_DEMERGERS,
    fetch_nse_bhavcopy_any_year,
    seed_verified_demerger_links,
)
from app.multibagger.models import (
    MbCompanyMaster,
    MbDailyPrice,
    MbIngestionJob,
    MbSymbolHistory,
    MbUniverseSnapshot,
)
from app.multibagger.step1_service import NSE_MASTER_GZ_PATH, _parse_date_flex
from app.research.sources import _NSE_ARCHIVE_HEADERS
from app.services.nse_swing.calendar_service import IST

ETF_REIT_PAT = re.compile(r"\b(ETF|REIT|INVIT|EXCHANGE TRADED FUND|MUTUAL FUND|GOLD BEES|LIQUID BEES|NIFTY BEES)\b", re.I)

# Semi-annual official NSE BhavCopy checkpoints (2016..2026) to reconstruct PIT membership & delisted price paths
PIT_BHAVCOPY_DATES: list[date] = [
    date(2016, 1, 1), date(2016, 7, 1),
    date(2017, 1, 2), date(2017, 7, 3),
    date(2018, 1, 1), date(2018, 7, 2),
    date(2019, 1, 1), date(2019, 7, 1),
    date(2020, 1, 1), date(2020, 7, 1),
    date(2021, 1, 1), date(2021, 7, 1),
    date(2022, 1, 3), date(2022, 7, 1),
    date(2023, 1, 2), date(2023, 7, 3),
    date(2024, 1, 1), date(2024, 7, 1),
    date(2025, 1, 1), date(2025, 7, 1),
    date(2026, 1, 1), date(2026, 7, 1),
    date(2026, 12, 22),
]

OFFICIAL_SECTOR_CSV_URLS: list[str] = [
    "https://archives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv",
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://archives.nseindia.com/content/indices/ind_niftymicrocap250_list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
]


class SlidingWindowRateLimiter:
    """Thread-safe Upstox V3 sliding-window rate limiter (default 1,750 req / 30m, 8 req/s)."""

    def __init__(self, max_per_second: int = 8, max_per_30min: int = 1750) -> None:
        self.max_per_second = max_per_second
        self.max_per_30min = max_per_30min
        self._sec_ts: deque[float] = deque()
        self._win_ts: deque[float] = deque()
        self._lock = threading.Lock()
        self.total_requests = 0

    def acquire(self, *, stop_if_window_full: bool = False) -> bool:
        while True:
            sleep_for = 0.0
            with self._lock:
                now = time.monotonic()
                while self._sec_ts and now - self._sec_ts[0] >= 1.0:
                    self._sec_ts.popleft()
                while self._win_ts and now - self._win_ts[0] >= 1805.0:
                    self._win_ts.popleft()

                if len(self._win_ts) >= self.max_per_30min:
                    if stop_if_window_full:
                        return False
                    sleep_for = max(1.0, 1805.0 - (now - self._win_ts[0]))
                elif len(self._sec_ts) >= self.max_per_second:
                    sleep_for = max(0.05, 1.0 - (now - self._sec_ts[0]))
                else:
                    self._sec_ts.append(now)
                    self._win_ts.append(now)
                    self.total_requests += 1
                    return True
            time.sleep(min(sleep_for, 10.0))


def _upsert_job(
    session: Session,
    *,
    job_name: str,
    status: str,
    cursor_key: str | None = None,
    total_items: int = 0,
    completed_items: int = 0,
    failed_items: int = 0,
    meta: dict[str, Any] | None = None,
) -> None:
    ins = pg_insert(MbIngestionJob).values(
        job_name=job_name,
        status=status,
        cursor_key=cursor_key,
        total_items=total_items,
        completed_items=completed_items,
        failed_items=failed_items,
        meta_json=json.dumps(meta or {}),
    )
    stmt = ins.on_conflict_do_update(
        index_elements=["job_name"],
        set_={
            "status": status,
            "cursor_key": cursor_key,
            "total_items": total_items,
            "completed_items": completed_items,
            "failed_items": failed_items,
            "meta_json": json.dumps(meta or {}),
            "updated_at": datetime.now(timezone.utc),
        },
    )
    session.execute(stmt)
    session.commit()


def _load_sector_map_from_swing_and_nse(session: Session) -> dict[str, tuple[str | None, str | None]]:
    """Collect official NSE sector/industry mappings from existing PG tables + official NSE index CSVs (zero guesses)."""
    sec_map: dict[str, tuple[str | None, str | None]] = {}

    # 1. Existing NSE Swing constituent tables (already populated from official NSE index CSVs)
    for qry in (
        "SELECT DISTINCT symbol, sector, industry FROM nse_swing_stock_results WHERE sector IS NOT NULL",
        "SELECT DISTINCT symbol, sector, NULL::text AS industry FROM nse_swing_index_constituents WHERE sector IS NOT NULL",
    ):
        try:
            for sym, sec, ind in session.execute(text(qry)).all():
                if sym:
                    s_u = str(sym).strip().upper()
                    prev = sec_map.get(s_u, (None, None))
                    sec_map[s_u] = (sec or prev[0], ind or prev[1])
        except Exception:
            session.rollback()

    # 2. Official NSE broad index CSVs (Nifty Total Market 750, Nifty 500, Microcap 250)
    fetched_ok = 0
    with httpx.Client(timeout=15.0, headers=_NSE_ARCHIVE_HEADERS, follow_redirects=True) as ac:
        for url in OFFICIAL_SECTOR_CSV_URLS:
            try:
                r = ac.get(url)
                if r.status_code != 200 or "Symbol" not in r.text[:250]:
                    continue
                fetched_ok += 1
                for row in csv.DictReader(io.StringIO(r.text)):
                    norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
                    sym = norm.get("SYMBOL", "").upper()
                    ind = norm.get("INDUSTRY", "") or norm.get("MACRO SECTOR", "")
                    isin = norm.get("ISIN CODE", "").upper()
                    if sym and ind:
                        prev = sec_map.get(sym, (None, None))
                        sec_map[sym] = (prev[0] or ind, prev[1] or ind)
                    if isin and ind:
                        prev_i = sec_map.get(isin, (None, None))
                        sec_map[isin] = (prev_i[0] or ind, prev_i[1] or ind)
            except Exception:
                continue
    return sec_map


def ingest_full_nse_universe_master(session: Session) -> dict[str, Any]:
    """Expand `mb_company_master`, `mb_symbol_history`, `mb_universe_snapshots`, benchmarks & demerger links."""
    _upsert_job(session, job_name="STEP1B_UNIVERSE_MASTER", status="RUNNING")

    # 1. Load official NSE registry CSVs
    eq_rows: list[dict[str, Any]] = []
    sme_rows: list[dict[str, Any]] = []
    delisted_rows: list[dict[str, Any]] = []
    symchange_rows: list[dict[str, Any]] = []
    reg_counts: dict[str, Any] = {}

    with httpx.Client(timeout=25.0, headers=_NSE_ARCHIVE_HEADERS, follow_redirects=True) as ac:
        r_eq = ac.get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv")
        if r_eq.status_code == 200:
            for row in csv.DictReader(io.StringIO(r_eq.text)):
                norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
                sym = norm.get("SYMBOL", "").upper()
                isin = norm.get("ISIN NUMBER", "").upper()
                name = norm.get("NAME OF COMPANY", "")
                series = norm.get("SERIES", "EQ").upper()
                if not sym or not isin or series not in {"EQ", "BE", "BZ"}:
                    continue
                if ETF_REIT_PAT.search(name):
                    continue
                eq_rows.append({
                    "symbol": sym,
                    "isin": isin,
                    "name": name,
                    "series": series,
                    "listing_date": _parse_date_flex(norm.get("DATE OF LISTING")),
                    "paid_up_value": float(norm["PAID UP VALUE"]) if norm.get("PAID UP VALUE") else None,
                    "face_value": float(norm["FACE VALUE"]) if norm.get("FACE VALUE") else None,
                })
        reg_counts["EQUITY_L_eligible_mainboard"] = len(eq_rows)

        r_sme = ac.get("https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv")
        if r_sme.status_code == 200:
            for row in csv.DictReader(io.StringIO(r_sme.text)):
                norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
                sym = norm.get("SYMBOL", "").upper()
                isin = norm.get("ISIN NUMBER", "").upper() or norm.get("ISIN", "").upper()
                name = norm.get("NAME OF COMPANY", "")
                if not sym:
                    continue
                sme_rows.append({
                    "symbol": sym,
                    "isin": isin or None,
                    "name": name or sym,
                    "series": norm.get("SERIES", "SM").upper(),
                    "listing_date": _parse_date_flex(norm.get("DATE OF LISTING")),
                    "face_value": float(norm["FACE VALUE"]) if norm.get("FACE VALUE") else None,
                })
        reg_counts["SME_EQUITY_L_separate_lane"] = len(sme_rows)

        r_sc = ac.get("https://nsearchives.nseindia.com/content/equities/symbolchange.csv")
        if r_sc.status_code == 200:
            for row in csv.DictReader(io.StringIO(r_sc.text)):
                norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
                old_s = norm.get("OLD SYMBOL", "").upper()
                new_s = norm.get("NEW SYMBOL", "").upper()
                eff_d = _parse_date_flex(norm.get("EFFECTIVE DATE"))
                if old_s and new_s and eff_d:
                    symchange_rows.append({
                        "company_name": norm.get("NAME OF THE COMPANY", ""),
                        "old_symbol": old_s,
                        "new_symbol": new_s,
                        "effective_date": eff_d,
                    })
        reg_counts["symbolchange_records"] = len(symchange_rows)

        r_dl = ac.get("https://nsearchives.nseindia.com/content/equities/delisted.csv")
        if r_dl.status_code == 200:
            for row in csv.DictReader(io.StringIO(r_dl.text)):
                norm = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
                sym = norm.get("SYMBOL", "").upper()
                if not sym:
                    continue
                delisted_rows.append({
                    "symbol": sym,
                    "name": norm.get("NAME OF THE COMPANY", "") or norm.get("COMPANY NAME", "") or sym,
                    "delisting_date": _parse_date_flex(norm.get("DELISTED DATE") or norm.get("DELISTING DATE") or norm.get("EFFECTIVE DATE")),
                    "delisting_type": norm.get("DELISTING TYPE") or norm.get("REASON") or "DELISTED",
                })
        reg_counts["delisted_csv_records"] = len(delisted_rows)

    # 2. Load Upstox local master cache + official sector mappings
    upstox_by_isin: dict[str, dict[str, Any]] = {}
    upstox_by_sym: dict[str, dict[str, Any]] = {}
    if NSE_MASTER_GZ_PATH.exists():
        with gzip.open(NSE_MASTER_GZ_PATH, "rt", encoding="utf-8") as fh:
            for r in json.load(fh):
                if r.get("segment") == "NSE_EQ":
                    if r.get("isin"):
                        upstox_by_isin[str(r["isin"]).upper()] = r
                    if r.get("trading_symbol"):
                        upstox_by_sym[str(r["trading_symbol"]).upper()] = r

    sec_map = _load_sector_map_from_swing_and_nse(session)
    reg_counts["sector_mapped_keys"] = len(sec_map)

    # Index symbol-change reverse graph
    rev_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
    fwd_sym: dict[str, str] = {}
    for sc in symchange_rows:
        rev_sym[sc["new_symbol"]].append(sc)
        fwd_sym[sc["old_symbol"]] = sc["new_symbol"]

    def _trace_old_symbols(cur_sym: str) -> tuple[list[str], list[dict[str, Any]]]:
        chain = []
        seen = {cur_sym}
        q = [cur_sym]
        while q:
            node = q.pop()
            for sc in rev_sym.get(node, []):
                if sc["old_symbol"] not in seen:
                    seen.add(sc["old_symbol"])
                    chain.append(sc)
                    q.append(sc["old_symbol"])
        chain.sort(key=lambda x: x["effective_date"])
        return sorted(seen - {cur_sym}), chain

    # Preserve existing benchmark seed flags & sectors
    existing_benchmarks = {
        c.company_id: (c.is_benchmark_seed, c.sector, c.industry)
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.is_benchmark_seed.is_(True))).all()
    }

    # 3. Bulk upsert Active Mainboard companies
    active_isins: set[str] = set()
    active_isin9_to_cid: dict[str, str] = {}
    active_syms_to_cid: dict[str, str] = {}
    sym_history_rows: list[dict[str, Any]] = []
    co_rows: list[dict[str, Any]] = []

    for r in eq_rows:
        cid = r["isin"]
        sym = r["symbol"]
        active_isins.add(cid)
        if len(cid) >= 9:
            active_isin9_to_cid[cid[:9]] = cid
        active_syms_to_cid[sym] = cid
        hist_syms, chain = _trace_old_symbols(sym)
        for hs in hist_syms:
            active_syms_to_cid.setdefault(hs, cid)
            sym_history_rows.extend([
                {
                    "company_id": cid,
                    "event_type": "SYMBOL_CHANGE",
                    "old_symbol": sc["old_symbol"],
                    "new_symbol": sc["new_symbol"],
                    "old_name": sc["company_name"] or None,
                    "new_name": r["name"],
                    "effective_date": sc["effective_date"],
                    "broadcast_date": sc["effective_date"],
                    "source_ref": "NSE_SYMBOLCHANGE_CSV",
                }
                for sc in chain
            ])
        um = upstox_by_isin.get(cid) or upstox_by_sym.get(sym) or {}
        ik = um.get("instrument_key") or f"NSE_EQ|{cid}"
        is_bm, bm_sec, bm_ind = existing_benchmarks.get(cid, (False, None, None))
        sec_pair = sec_map.get(sym) or sec_map.get(cid) or (None, None)
        co_rows.append({
            "company_id": cid,
            "isin": cid,
            "current_symbol": sym,
            "legal_name": r["name"] or sym,
            "historical_symbols_json": json.dumps(hist_syms),
            "listing_segment": "MAINBOARD",
            "series": r["series"],
            "status": "ACTIVE",
            "is_sme": False,
            "is_illiquid": (r["series"] in {"BE", "BZ"}),
            "is_benchmark_seed": is_bm,
            "listing_date": r["listing_date"],
            "face_value": r["face_value"],
            "paid_up_value": r["paid_up_value"],
            "provider_instrument_key": ik,
            "sector": bm_sec or sec_pair[0],
            "industry": bm_ind or sec_pair[1],
            "source_provenance": "NSE_EQUITY_L_OFFICIAL",
            "pit_qualification": "BENCHMARK_VERIFIED" if is_bm else "MAINBOARD_OFFICIAL_REGISTRY",
        })

    # 4. Bulk upsert SME Emerge companies (STRICTLY isolated `listing_segment='SME'`, `is_sme=True`)
    seen_sme_cids: set[str] = set()
    for r in sme_rows:
        cid = r["isin"] if (r["isin"] and r["isin"] not in active_isins) else f"SME:{r['symbol']}"
        if cid in seen_sme_cids or cid in active_isins:
            continue
        seen_sme_cids.add(cid)
        um = upstox_by_isin.get(r["isin"] or "") or upstox_by_sym.get(r["symbol"]) or {}
        ik = um.get("instrument_key") or (f"NSE_EQ|{r['isin']}" if r["isin"] else None)
        co_rows.append({
            "company_id": cid,
            "isin": r["isin"] if (r["isin"] and r["isin"] not in active_isins) else None,
            "current_symbol": r["symbol"],
            "legal_name": r["name"],
            "historical_symbols_json": "[]",
            "listing_segment": "SME",
            "series": r["series"],
            "status": "ACTIVE",
            "is_sme": True,
            "is_illiquid": True,
            "is_benchmark_seed": False,
            "listing_date": r["listing_date"],
            "face_value": r["face_value"],
            "paid_up_value": None,
            "provider_instrument_key": ik,
            "sector": None,
            "industry": None,
            "source_provenance": "NSE_SME_EQUITY_L_OFFICIAL",
            "pit_qualification": "SME_SEPARATE_LANE",
        })

    # 5. Official Delisted Registry (`delisted.csv`)
    delisted_by_sym: dict[str, dict[str, Any]] = {}
    for d in delisted_rows:
        delisted_by_sym[d["symbol"]] = d
        if d["symbol"] in active_syms_to_cid:
            continue
        cid = f"DL:{d['symbol']}"
        co_rows.append({
            "company_id": cid,
            "isin": None,
            "current_symbol": d["symbol"],
            "legal_name": d["name"],
            "historical_symbols_json": "[]",
            "listing_segment": "MAINBOARD",
            "series": "EQ",
            "status": "DELISTED",
            "is_sme": False,
            "is_illiquid": True,
            "is_benchmark_seed": False,
            "listing_date": None,
            "delisting_date": d["delisting_date"],
            "delisting_type": d["delisting_type"],
            "face_value": None,
            "paid_up_value": None,
            "provider_instrument_key": None,
            "sector": None,
            "industry": None,
            "source_provenance": "NSE_DELISTED_CSV_OFFICIAL",
            "pit_qualification": "DELISTED_OFFICIAL_REGISTRY",
        })

    # 6. Benchmark Indices (`INDEX:NIFTY500` & `INDEX:NIFTY50`)
    for idx_cid, idx_sym, idx_name, idx_ik in (
        ("INDEX:NIFTY500", "NIFTY500", "Nifty 500 Benchmark Index", "NSE_INDEX|Nifty 500"),
        ("INDEX:NIFTY50", "NIFTY50", "Nifty 50 Benchmark Index", "NSE_INDEX|Nifty 50"),
    ):
        co_rows.append({
            "company_id": idx_cid,
            "isin": None,
            "current_symbol": idx_sym,
            "legal_name": idx_name,
            "historical_symbols_json": "[]",
            "listing_segment": "INDEX",
            "series": "IDX",
            "status": "ACTIVE",
            "is_sme": False,
            "is_illiquid": False,
            "is_benchmark_seed": False,
            "listing_date": date(2011, 1, 1),
            "face_value": None,
            "paid_up_value": None,
            "provider_instrument_key": idx_ik,
            "sector": "BENCHMARK_INDEX",
            "industry": "BENCHMARK_INDEX",
            "source_provenance": "UPSTOX_NSE_INDEX",
            "pit_qualification": "BENCHMARK_INDEX",
        })

    # Deduplicate company rows by company_id & isin
    dedup_co: dict[str, dict[str, Any]] = {}
    used_isins: set[str] = set()
    for row in co_rows:
        if row.get("isin"):
            if row["isin"] in used_isins and row["company_id"] not in dedup_co:
                row["isin"] = None
            else:
                used_isins.add(row["isin"])
        dedup_co[row["company_id"]] = row

    co_list = list(dedup_co.values())
    for i in range(0, len(co_list), 400):
        chunk = co_list[i : i + 400]
        ins = pg_insert(MbCompanyMaster).values(chunk)
        stmt = ins.on_conflict_do_update(
            index_elements=["company_id"],
            set_={
                "current_symbol": ins.excluded.current_symbol,
                "legal_name": ins.excluded.legal_name,
                "historical_symbols_json": ins.excluded.historical_symbols_json,
                "listing_segment": ins.excluded.listing_segment,
                "series": ins.excluded.series,
                "status": ins.excluded.status,
                "is_sme": ins.excluded.is_sme,
                "listing_date": ins.excluded.listing_date,
                "delisting_date": ins.excluded.delisting_date,
                "delisting_type": ins.excluded.delisting_type,
                "face_value": ins.excluded.face_value,
                "provider_instrument_key": ins.excluded.provider_instrument_key,
                "sector": ins.excluded.sector,
                "industry": ins.excluded.industry,
                "updated_at": datetime.now(timezone.utc),
            },
        )
        session.execute(stmt)
    session.commit()

    # Deduplicate & upsert symbol histories
    sh_dedup: dict[tuple, dict[str, Any]] = {}
    for sh in sym_history_rows:
        sh_dedup[(sh["company_id"], sh["event_type"], sh["old_symbol"], sh["new_symbol"], sh["effective_date"])] = sh
    sh_list = list(sh_dedup.values())
    for i in range(0, len(sh_list), 500):
        session.execute(
            pg_insert(MbSymbolHistory)
            .values(sh_list[i : i + 500])
            .on_conflict_do_nothing(constraint="uq_mb_sym_hist_key")
        )
    session.commit()

    # 7. Fetch Semi-Annual Official NSE BhavCopy Snapshots (2016..2026) -> `mb_universe_snapshots`
    #    AND recover EVERY delisted/merged/suspended company from 2016 & 2021 with real BhavCopy prices!
    bhav_ok = 0
    hist_delisted_recovered: dict[str, dict[str, Any]] = {}
    hist_delisted_prices: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for snap_d in PIT_BHAVCOPY_DATES:
        bdata, bst = fetch_nse_bhavcopy_any_year(snap_d, use_disk_cache=True)
        if not bst.startswith("OK") or not bdata.get("by_sym"):
            continue
        bhav_ok += 1
        snap_rows: list[dict[str, Any]] = []
        for sym, rec in bdata["by_sym"].items():
            isin = rec.get("isin") or ""
            ser = rec.get("series") or "EQ"
            is_sme = ser in {"SM", "ST"}
            # Resolve canonical company_id (exact ISIN -> 9-char split prefix -> current/renamed symbol -> DL:sym)
            cid = None
            if isin and isin in active_isins:
                cid = isin
            elif len(isin) >= 9 and isin[:9] in active_isin9_to_cid:
                cid = active_isin9_to_cid[isin[:9]]
            elif sym in active_syms_to_cid:
                cid = active_syms_to_cid[sym]
            elif sym in fwd_sym and fwd_sym[sym] in active_syms_to_cid:
                cid = active_syms_to_cid[fwd_sym[sym]]
            else:
                if is_sme:
                    cid = f"SME:{sym}" if f"SME:{sym}" in dedup_co else None
                else:
                    # Historical mainboard stock NOT active today -> Delisted / Merged / Suspended!
                    cid = f"DL:{sym}"
                    if cid not in dedup_co and cid not in hist_delisted_recovered:
                        dl_info = delisted_by_sym.get(sym) or {}
                        hist_delisted_recovered[cid] = {
                            "company_id": cid,
                            "isin": None,  # keep unique constraint safe across split/reissued ISINs
                            "current_symbol": sym,
                            "legal_name": dl_info.get("name") or f"{sym} (Historical NSE Delisted/Merged)",
                            "historical_symbols_json": json.dumps([sym]),
                            "listing_segment": "MAINBOARD",
                            "series": ser,
                            "status": "DELISTED",
                            "is_sme": False,
                            "is_illiquid": True,
                            "is_benchmark_seed": False,
                            "listing_date": None,
                            "delisting_date": dl_info.get("delisting_date"),
                            "delisting_type": dl_info.get("delisting_type") or "HISTORICAL_DELISTED_OR_MERGED_BHAVCOPY",
                            "provider_instrument_key": None,
                            "sector": sec_map.get(sym, (None, None))[0],
                            "industry": sec_map.get(sym, (None, None))[1],
                            "source_provenance": "NSE_HISTORICAL_BHAVCOPY_SURVIVORSHIP_RECOVERY",
                            "pit_qualification": "BHAVCOPY_HISTORICAL_DELISTED",
                            "metadata_json": json.dumps({"historical_isin": isin}),
                        }
                    if cid and not is_sme:
                        hist_delisted_prices[cid].append({
                            "company_id": cid,
                            "trade_date": snap_d,
                            "price_basis": "NSE_BHAVCOPY_RAW",
                            "open": rec["close"],
                            "high": rec["close"],
                            "low": rec["close"],
                            "close": rec["close"],
                            "volume": int(rec.get("volume") or 0),
                            "source_id": "nse_bhavcopy_pit",
                        })

            snap_rows.append({
                "snapshot_date": snap_d,
                "company_id": cid,
                "symbol": sym,
                "isin": isin or None,
                "series": ser,
                "close_raw": float(rec["close"]),
                "volume": int(rec.get("volume") or 0),
                "listing_segment": "SME" if is_sme else "MAINBOARD",
                "pit_confidence": "BHAVCOPY_OFFICIAL_PIT",
                "source_ref": "NSE_BHAVCOPY_OFFICIAL",
            })

        for i in range(0, len(snap_rows), 800):
            ins_s = pg_insert(MbUniverseSnapshot).values(snap_rows[i : i + 800])
            session.execute(
                ins_s.on_conflict_do_update(
                    constraint="uq_mb_univ_snap_key",
                    set_={"company_id": ins_s.excluded.company_id, "close_raw": ins_s.excluded.close_raw},
                )
            )
    session.commit()

    # Persist newly recovered historical delisted/merged companies & their raw BhavCopy price checkpoints!
    if hist_delisted_recovered:
        dl_new_list = list(hist_delisted_recovered.values())
        for i in range(0, len(dl_new_list), 400):
            session.execute(
                pg_insert(MbCompanyMaster)
                .values(dl_new_list[i : i + 400])
                .on_conflict_do_nothing(index_elements=["company_id"])
            )
        session.commit()

    dl_px_all = [r for rows in hist_delisted_prices.values() for r in rows]
    for i in range(0, len(dl_px_all), 1000):
        session.execute(
            pg_insert(MbDailyPrice)
            .values(dl_px_all[i : i + 1000])
            .on_conflict_do_nothing(constraint="uq_mb_daily_price_key")
        )
    session.commit()

    # Re-seed ALL verified NSE demerger links now that successor companies (CROMPTON, JIOFIN, etc.) are in mb_company_master!
    demerger_links_seeded = seed_verified_demerger_links(session)

    # Summary counts from PostgreSQL
    total_co = int(session.scalar(select(func.count()).select_from(MbCompanyMaster)) or 0)
    mb_active = int(
        session.scalar(
            select(func.count())
            .select_from(MbCompanyMaster)
            .where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status == "ACTIVE")
        )
        or 0
    )
    mb_delisted = int(
        session.scalar(
            select(func.count())
            .select_from(MbCompanyMaster)
            .where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status == "DELISTED")
        )
        or 0
    )
    sme_total = int(
        session.scalar(select(func.count()).select_from(MbCompanyMaster).where(MbCompanyMaster.is_sme.is_(True))) or 0
    )
    snap_total = int(session.scalar(select(func.count()).select_from(MbUniverseSnapshot)) or 0)

    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "registry_counts": reg_counts,
        "bhavcopy_snapshots_loaded": bhav_ok,
        "bhavcopy_snapshot_rows": snap_total,
        "historical_delisted_recovered_from_bhavcopy": len(hist_delisted_recovered),
        "delisted_raw_price_checkpoints_persisted": len(dl_px_all),
        "verified_demerger_links_seeded": demerger_links_seeded,
        "db_totals": {
            "total_entities": total_co,
            "mainboard_active": mb_active,
            "mainboard_delisted_or_merged": mb_delisted,
            "sme_separate_lane": sme_total,
        },
    }
    _upsert_job(
        session,
        job_name="STEP1B_UNIVERSE_MASTER",
        status="DONE",
        total_items=total_co,
        completed_items=total_co,
        meta=summary,
    )
    MB_ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    (MB_ARTIFACT_DIR / "UNIVERSE_MASTER_SUMMARY.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def ingest_universe_daily_prices_resumable(
    session: Session,
    *,
    pass_mode: str = "MATURED_10Y_FIRST",
    as_of_date: date | None = None,
    max_requests_this_run: int = 1720,
    stop_if_window_full: bool = True,
    max_workers: int = 6,
) -> dict[str, Any]:
    """Resumable, rate-limited Upstox V3 daily price ingestion for the full NSE Mainboard + Indices.

    Modes:
    - `MATURED_10Y_FIRST`: Prioritizes Nifty 500/Nifty 50 + all demerger successors + ALL active
      Mainboard stocks listed <= 2021-12-31 for exact 10Y (`2017-01-01..as_of_date`) in 1 single API call
      per stock (~1,700 calls total -> completes in ~3.5 minutes within a SINGLE 30-min Upstox window!).
    - `BACKFILL_2015_AND_RECENT_IPOS`: Resumes to fetch:
        (a) `2022..2026` post-2021 IPOs (1 call each, for broad current NSE screening), AND
        (b) `2015-01-01..2016-12-31` pre-2017 daily bars (for exact 2016-2021 daily drawdowns).
    """
    eff_as_of = as_of_date or datetime.now(IST).date()
    tok = getattr(app_config, "UPSTOX_ACCESS_TOKEN", None)
    uheaders = {"Accept": "application/json"}
    if tok:
        uheaders["Authorization"] = f"Bearer {tok}"

    job_name = f"STEP1B_PRICES_{pass_mode}"

    # Check existing date spans per company_id in `mb_daily_prices` so we NEVER redownload fresh bars!
    existing_spans: dict[str, tuple[date, date, int]] = {}
    for cid, dmin, dmax, cnt in session.execute(
        select(
            MbDailyPrice.company_id,
            func.min(MbDailyPrice.trade_date),
            func.max(MbDailyPrice.trade_date),
            func.count(MbDailyPrice.id),
        )
        .where(MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
        .group_by(MbDailyPrice.company_id)
    ).all():
        existing_spans[cid] = (dmin, dmax, int(cnt))

    # Build ordered fetch task list: (company_id, symbol, instrument_key, listing_date, start_d, end_d)
    companies = list(
        session.scalars(
            select(MbCompanyMaster)
            .where(
                MbCompanyMaster.listing_segment.in_(["MAINBOARD", "INDEX"]),
                MbCompanyMaster.status == "ACTIVE",
                MbCompanyMaster.provider_instrument_key.is_not(None),
            )
            .order_by(MbCompanyMaster.is_benchmark_seed.desc(), MbCompanyMaster.listing_date.asc().nullslast())
        ).all()
    )

    demerger_succ_isins = {d["successor_isin"] for d in VERIFIED_NSE_DEMERGERS}
    tasks: list[tuple[str, str, str, date | None, date, date]] = []
    start_10y = date(eff_as_of.year - 9, 1, 1)  # 2017-01-01 (<= 10y Upstox single-call limit!)

    if pass_mode == "MATURED_10Y_FIRST":
        # Priority order: Indices -> Demerger successors -> Matured <=2021-12-31 mainboard
        ordered = sorted(
            companies,
            key=lambda c: (
                0 if c.listing_segment == "INDEX" else (
                    1 if c.company_id in demerger_succ_isins else (
                        2 if (c.listing_date is not None and c.listing_date <= date(2021, 12, 31)) else 3
                    )
                ),
                c.current_symbol,
            ),
        )
        for c in ordered:
            is_priority = (
                c.listing_segment == "INDEX"
                or c.company_id in demerger_succ_isins
                or (c.listing_date is not None and c.listing_date <= date(2021, 12, 31))
            )
            if not is_priority:
                continue
            span = existing_spans.get(c.company_id)
            if span and span[1] >= eff_as_of - timedelta(days=5) and span[2] >= 1100:
                continue
            # For Index or demerger successors like CROMPTON (listed 2016-05-13), also ensure 2016 covered!
            if c.listing_segment == "INDEX" or c.company_id in demerger_succ_isins:
                if not span or span[0] > date(2016, 6, 1):
                    tasks.append((c.company_id, c.current_symbol, c.provider_instrument_key, c.listing_date, date(2015, 1, 1), date(2016, 12, 31)))
            tasks.append((c.company_id, c.current_symbol, c.provider_instrument_key, c.listing_date, start_10y, eff_as_of))

    elif pass_mode == "BACKFILL_2015_AND_RECENT_IPOS":
        # 1. Post-2021 IPOs (1 single call each: listing_date..eff_as_of) — critical for current NSE broad screener!
        for c in companies:
            if c.listing_segment == "MAINBOARD" and (c.listing_date is None or c.listing_date > date(2021, 12, 31)):
                span = existing_spans.get(c.company_id)
                if span and span[1] >= eff_as_of - timedelta(days=5) and span[2] >= 20:
                    continue
                s_d = max(date(2022, 1, 1), c.listing_date) if c.listing_date else date(2022, 1, 1)
                tasks.append((c.company_id, c.current_symbol, c.provider_instrument_key, c.listing_date, s_d, eff_as_of))
        # 2. Pre-2017 daily bars (2015-01-01..2016-12-31) for matured pre-2017 companies
        for c in companies:
            if c.listing_segment == "MAINBOARD" and c.listing_date is not None and c.listing_date <= date(2016, 12, 31):
                span = existing_spans.get(c.company_id)
                if span and span[0] <= max(date(2016, 1, 15), c.listing_date + timedelta(days=15)):
                    continue
                tasks.append((c.company_id, c.current_symbol, c.provider_instrument_key, c.listing_date, date(2015, 1, 1), date(2016, 12, 31)))

    elif pass_mode == "PRE2017_2015_2016_ONLY":
        # Focused single-window pass (~1,253 requests) unlocking TRUE ZERO-OVERLAP 2016-01-01 -> 2021-01-01 training + full 2015 1Y lookback!
        for c in companies:
            if c.listing_segment == "INDEX" or (
                c.listing_segment == "MAINBOARD" and (c.listing_date is None or c.listing_date <= date(2016, 12, 31))
            ):
                span = existing_spans.get(c.company_id)
                if span and span[0] <= date(2015, 2, 15):
                    continue
                if c.listing_date and span and span[0] <= c.listing_date + timedelta(days=15):
                    continue
                tasks.append((c.company_id, c.current_symbol, c.provider_instrument_key, c.listing_date, date(2015, 1, 1), date(2016, 12, 31)))

    total_planned = len(tasks)
    _upsert_job(
        session,
        job_name=job_name,
        status="RUNNING",
        total_items=total_planned,
        completed_items=0,
        meta={"pass_mode": pass_mode, "as_of_date": eff_as_of.isoformat()},
    )
    if total_planned == 0:
        _upsert_job(session, job_name=job_name, status="DONE", total_items=0, completed_items=0)
        return {"pass_mode": pass_mode, "tasks_planned": 0, "tasks_completed": 0, "bars_written": 0, "status": "ALREADY_UP_TO_DATE"}

    limiter = SlidingWindowRateLimiter(max_per_second=8, max_per_30min=max_requests_this_run)
    completed = 0
    failed = 0
    bars_written = 0
    stopped_on_quota = False
    rate_limit_hits = 0

    def _fetch_one(task: tuple[str, str, str, date | None, date, date]) -> tuple[str, str, list[dict[str, Any]], str]:
        cid, sym, ik, list_d, s_d, e_d = task
        if not limiter.acquire(stop_if_window_full=stop_if_window_full):
            return cid, sym, [], "QUOTA_PAUSE"
        enc_ik = ik.replace("|", "%7C")
        url = f"https://api.upstox.com/v3/historical-candle/{enc_ik}/days/1/{e_d.isoformat()}/{s_d.isoformat()}"
        for attempt in range(3):
            try:
                with httpx.Client(timeout=httpx.Timeout(connect=6.0, read=15.0, write=6.0, pool=6.0)) as uc:
                    r = uc.get(url, headers=uheaders)
                if r.status_code == 429:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                if r.status_code != 200:
                    return cid, sym, [], f"HTTP_{r.status_code}"
                candles = (r.json().get("data") or {}).get("candles") or []
                rows: list[dict[str, Any]] = []
                for c in candles:
                    if len(c) < 6:
                        continue
                    td = date.fromisoformat(str(c[0])[:10])
                    if list_d is not None and td < list_d:
                        continue
                    o, h, l, cl, v = float(c[1]), float(c[2]), float(c[3]), float(c[4]), int(c[5] or 0)
                    if o <= 0 or h <= 0 or l <= 0 or cl <= 0 or l > min(o, cl) + 1e-3 or h + 1e-3 < max(o, cl) or v < 0:
                        continue
                    rows.append({
                        "company_id": cid,
                        "trade_date": td,
                        "price_basis": "UPSTOX_SPLIT_BONUS_ADJUSTED",
                        "open": o,
                        "high": h,
                        "low": l,
                        "close": cl,
                        "volume": v,
                        "source_id": "upstox_v3_daily",
                    })
                return cid, sym, rows, "OK"
            except Exception as exc:
                if attempt == 2:
                    return cid, sym, [], f"ERR:{str(exc)[:60]}"
                time.sleep(0.5 * (attempt + 1))
        return cid, sym, [], "HTTP_429_RETRY_EXHAUSTED"

    # Process in clean resumable batches of 60 tasks so DB commits & checkpoints continuously!
    batch_size = 60
    for b_idx in range(0, len(tasks), batch_size):
        batch = tasks[b_idx : b_idx + batch_size]
        rows_buffer: list[dict[str, Any]] = []
        last_sym = ""
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = [pool.submit(_fetch_one, t) for t in batch]
            for fut in as_completed(futs):
                cid, sym, rows, st = fut.result()
                last_sym = sym
                if st == "QUOTA_PAUSE":
                    stopped_on_quota = True
                    continue
                if st == "OK":
                    completed += 1
                    rows_buffer.extend(rows)
                else:
                    failed += 1
                    if "429" in st:
                        rate_limit_hits += 1

        if rows_buffer:
            # Deduplicate inside buffer
            buf_dedup = {(r["company_id"], r["trade_date"], r["price_basis"]): r for r in rows_buffer}
            dedup_list = list(buf_dedup.values())
            for i in range(0, len(dedup_list), 1500):
                ins = pg_insert(MbDailyPrice).values(dedup_list[i : i + 1500])
                session.execute(
                    ins.on_conflict_do_update(
                        constraint="uq_mb_daily_price_key",
                        set_={
                            "open": ins.excluded.open,
                            "high": ins.excluded.high,
                            "low": ins.excluded.low,
                            "close": ins.excluded.close,
                            "volume": ins.excluded.volume,
                        },
                    )
                )
            session.commit()
            bars_written += len(dedup_list)

        _upsert_job(
            session,
            job_name=job_name,
            status="PAUSED_QUOTA" if stopped_on_quota else "RUNNING",
            cursor_key=last_sym,
            total_items=total_planned,
            completed_items=completed,
            failed_items=failed,
            meta={"bars_written": bars_written, "requests_sent": limiter.total_requests, "rate_limit_hits": rate_limit_hits},
        )
        print(
            f"[{job_name}] batch {b_idx//batch_size + 1}/{(len(tasks)+batch_size-1)//batch_size} | "
            f"done={completed}/{total_planned} failed={failed} bars={bars_written} reqs={limiter.total_requests}",
            flush=True,
        )
        if stopped_on_quota:
            break

    final_status = "PAUSED_QUOTA" if stopped_on_quota else "DONE"
    summary = {
        "job_name": job_name,
        "pass_mode": pass_mode,
        "status": final_status,
        "tasks_planned": total_planned,
        "tasks_completed": completed,
        "tasks_failed": failed,
        "requests_sent": limiter.total_requests,
        "bars_written": bars_written,
        "rate_limit_hits": rate_limit_hits,
    }
    _upsert_job(
        session,
        job_name=job_name,
        status=final_status,
        total_items=total_planned,
        completed_items=completed,
        failed_items=failed,
        meta=summary,
    )
    return summary
