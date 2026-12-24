"""Polite Rate-Capped Full-Mainboard PIT Financials, Cash Flow, Debt & Pledge Completer (Multibagger Lab V2).

DESIGNED TO NEVER TRIP AKAMAI 403:
- Targets all 1,660 active Mainboard stocks already indexed in `mb_filing_inventory` (ZERO calls to www.nseindia.com!).
- Focuses strictly on the highest-value missing PIT anchors per company:
  1. Latest FY25/FY26 Mar-end Annual Financial XBRL (contains Balance Sheet Debt/Net Worth + Cash Flow CFO/Capex/FCF!)
  2. Latest 2025/2026 Quarterly Financial XBRL (contains recent Revenue/OPM/PAT acceleration!)
  3. Latest 2026 Shareholding Pattern XBRL (contains Promoter Pledge, FII, DII, MF, Total Shares!)
  4. Historical FY20/FY21/FY22/FY23/FY24 Mar-end Annuals + 2020 Sep SHP for walk-forward & loss-filter testing!
- Enforces strict global token-bucket pacing (~5.0 req/sec max across 2 polite workers) + automatic 90s cooldown backoff
  if any HTTP 403/429 ever occurs (resumes cleanly instead of aborting!).
- Every downloaded XML is disk-cached under `backend/.cache/nse_xbrl/` and committed every 100 XMLs.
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
    _NSE_ARCHIVE_HEADERS,
    parse_indas_financial_xbrl_bytes,
    parse_shareholding_xbrl_bytes,
)
from app.storage import database as db


class PoliteRateLimiter:
    def __init__(self, reqs_per_sec: float = 5.0) -> None:
        self._min_interval = 1.0 / max(0.5, reqs_per_sec)
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now < self._next_allowed:
                sleep_s = self._next_allowed - now
                self._next_allowed += self._min_interval
            else:
                sleep_s = 0.0
                self._next_allowed = now + self._min_interval
        if sleep_s > 0:
            time.sleep(sleep_s)

    def pause_all(self, seconds: float) -> None:
        with self._lock:
            self._next_allowed = max(self._next_allowed, time.monotonic() + seconds)


_tls = threading.local()


def _get_client() -> httpx.Client:
    cli = getattr(_tls, "cli", None)
    if cli is None:
        cli = httpx.Client(
            timeout=httpx.Timeout(connect=8.0, read=16.0, write=8.0, pool=8.0),
            headers=_NSE_ARCHIVE_HEADERS,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )
        _tls.cli = cli
    return cli


def _download_polite(url: str, limiter: PoliteRateLimiter) -> tuple[bytes | None, int]:
    if not url or not url.startswith("http"):
        return None, -1
    url_norm = url.replace("https://nsearchives.nseindia.in/", "https://nsearchives.nseindia.com/")
    XBRL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(url_norm.encode("utf-8")).hexdigest()[:24]
    cpath = XBRL_CACHE_DIR / f"{h}.xml"
    if cpath.exists() and cpath.stat().st_size > 200:
        return cpath.read_bytes(), 0
    if url_norm != url:
        h2 = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        cpath2 = XBRL_CACHE_DIR / f"{h2}.xml"
        if cpath2.exists() and cpath2.stat().st_size > 200:
            return cpath2.read_bytes(), 0

    limiter.wait()
    cli = _get_client()
    try:
        r = cli.get(url_norm)
        if r.status_code == 200 and len(r.content) > 200 and b"<" in r.content[:200]:
            cpath.write_bytes(r.content)
            return r.content, 200
        return None, r.status_code
    except Exception:
        return None, -2


def run_polite_completion(
    session,
    *,
    reqs_per_sec: float = 5.0,
    workers: int = 2,
    max_xmls: int = 7500,
    max_cooldowns: int = 4,
) -> dict[str, Any]:
    # Eligible active Mainboard stocks with daily prices (all 1,660!)
    cids_px = set(
        session.scalars(
            select(MbDailyPrice.company_id)
            .where(MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
            .distinct()
        ).all()
    )
    active_cos = list(
        session.scalars(
            select(MbCompanyMaster)
            .where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status == "ACTIVE")
            .order_by(MbCompanyMaster.current_symbol.asc())
        ).all()
    )
    co_map = {c.company_id: c.current_symbol for c in active_cos if c.company_id in cids_px}

    # Check which companies ALREADY have CFO/Debt/NetWorth/Pledge parsed!
    has_full_annual = set(
        session.execute(
            select(MbPitFinancial.company_id, MbPitFinancial.period_end_date)
            .where(
                MbPitFinancial.company_id.in_(list(co_map.keys())),
                MbPitFinancial.source_endpoint != "stock_event_records_nse_xbrl_verified",
            )
        ).all()
    )
    cids_with_cfo_debt = set(
        session.scalars(
            select(MbPitFinancial.company_id)
            .where(
                MbPitFinancial.company_id.in_(list(co_map.keys())),
                MbPitFinancial.cfo_cr.is_not(None),
                MbPitFinancial.total_debt_cr.is_not(None),
            )
            .distinct()
        ).all()
    )
    has_shp_full = set(
        session.execute(
            select(MbPitShareholding.company_id, MbPitShareholding.period_end_date)
            .where(
                MbPitShareholding.company_id.in_(list(co_map.keys())),
                MbPitShareholding.validation_status == "PARSED_VERIFIED",
            )
        ).all()
    )

    invs = list(
        session.scalars(
            select(MbFilingInventory).where(
                MbFilingInventory.xbrl_url.is_not(None),
                MbFilingInventory.company_id.in_(list(co_map.keys())),
            )
        ).all()
    )
    fin_by_cid: dict[str, list[MbFilingInventory]] = defaultdict(list)
    shp_by_cid: dict[str, list[MbFilingInventory]] = defaultdict(list)
    for fi in invs:
        if not str(fi.xbrl_url or "").startswith("http"):
            continue
        if fi.filing_type == "SHAREHOLDING_PATTERN":
            shp_by_cid[fi.company_id].append(fi)
        else:
            fin_by_cid[fi.company_id].append(fi)

    # Tiered priority across ALL 1,660 active Mainboard stocks (ZERO outcome bias — purely alphabetical within tier!):
    # Tier 1: Latest Mar-end Annual (FY25/FY26) for companies currently missing CFO/Debt!
    # Tier 2: Latest 2026 SHP XBRL (Pledge, FII, DII, Total Shares!) for companies missing 2026 PARSED_VERIFIED SHP!
    # Tier 3: Latest 2026 Quarterly Financial XBRL + Prior-Year Mar-end Annual (FY24/FY25 for YoY deleveraging & growth!)
    # Tier 4: 2020-2024 Mar-end Annuals & 2020 Sep SHP (for walk-forward Inflection & Loss-Filter historical testing!)
    tasks: list[tuple[int, str, str, MbFilingInventory]] = []

    for cid in sorted(co_map.keys(), key=lambda c: co_map[c]):
        sym = co_map[cid]
        by_pe: dict[date, list[MbFilingInventory]] = defaultdict(list)
        for fi in fin_by_cid.get(cid, []):
            by_pe[fi.period_end_date].append(fi)

        mar_filings: list[tuple[date, MbFilingInventory]] = []
        q_recent: list[tuple[date, MbFilingInventory]] = []
        for pe, lst in sorted(by_pe.items(), reverse=True):
            if (cid, pe) in has_full_annual:
                continue
            cons = [x for x in lst if "CONSOL" in (x.consolidated or "").upper() and "NON" not in (x.consolidated or "").upper()]
            chosen = cons[0] if cons else lst[0]
            if pe.month == 3:
                mar_filings.append((pe, chosen))
            elif pe.year >= 2025:
                q_recent.append((pe, chosen))

        # Tier 1: Most recent Mar-end Annual (FY26 or FY25) — gives CFO + Debt + Net Worth + full FY!
        if mar_filings:
            p0, fi0 = mar_filings[0]
            tier = 1 if (cid not in cids_with_cfo_debt) else 3
            tasks.append((tier, "FIN", sym, fi0))
            # Prior FY Mar-end (for YoY debt change & growth)
            if len(mar_filings) >= 2:
                tasks.append((3, "FIN", sym, mar_filings[1][1]))
            # Historical Mar-end FY20..FY24 for walk-forward!
            for pe_h, fi_h in mar_filings[2:]:
                if 2019 <= pe_h.year <= 2024:
                    tasks.append((4, "FIN", sym, fi_h))

        # Tier 2/3: Latest 2 recent quarters (2025-2026) for current Shortlist QoQ/YoY deltas!
        for idx_q, (_, fq) in enumerate(q_recent[:2]):
            tasks.append((2 if idx_q == 0 and cid not in cids_with_cfo_debt else 3, "FIN", sym, fq))

        # Tier 2: Latest 2025/2026 SHP XBRL (Pledge + FII/DII + Total Shares!)
        s_by_pe: dict[date, MbFilingInventory] = {sf.period_end_date: sf for sf in shp_by_cid.get(cid, [])}
        rec_shp = [sf for pe, sf in sorted(s_by_pe.items(), reverse=True) if pe.year >= 2025 and (cid, pe) not in has_shp_full]
        if rec_shp:
            tasks.append((2, "SHP", sym, rec_shp[0]))
            if len(rec_shp) >= 2:
                tasks.append((4, "SHP", sym, rec_shp[1]))
        # 2020 Sep/Jun SHP for walk-forward loss filter!
        s20 = [sf for pe, sf in sorted(s_by_pe.items(), reverse=True) if pe.year == 2020 and pe.month in (9, 6, 3) and (cid, pe) not in has_shp_full]
        if s20:
            tasks.append((4, "SHP", sym, s20[0]))

    tasks.sort(key=lambda t: (t[0], t[2]))
    tasks = tasks[:max_xmls]
    tier_counts = defaultdict(int)
    for t in tasks:
        tier_counts[t[0]] += 1
    print(
        f"[V2_POLITE_XBRL] active_mb={len(co_map)} currently_cfo_debt={len(cids_with_cfo_debt)} "
        f"planned={len(tasks)} tiers={dict(sorted(tier_counts.items()))} rate={reqs_per_sec}/s workers={workers}",
        flush=True,
    )

    limiter = PoliteRateLimiter(reqs_per_sec=reqs_per_sec)
    t0 = time.time()
    buf_fin: list[dict[str, Any]] = []
    buf_shp: list[dict[str, Any]] = []
    done = cache_hits = http_200 = http_403 = parse_ok = cooldowns = 0
    stop_flag = threading.Event()
    consec_403 = 0
    c403_lock = threading.Lock()

    def _flush() -> None:
        nonlocal buf_fin, buf_shp
        if buf_fin:
            dedup_f = {
                (r["company_id"], r["period_end_date"], r["statement_type"], r["frequency"], r["broadcast_date"]): r
                for r in buf_fin
            }
            vals = list(dedup_f.values())
            for i in range(0, len(vals), 400):
                ins_f = pg_insert(MbPitFinancial).values(vals[i : i + 400])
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
                            "source_endpoint": ins_f.excluded.source_endpoint,
                        },
                    )
                )
        if buf_shp:
            dedup_s = {(r["company_id"], r["period_end_date"], r["broadcast_date"]): r for r in buf_shp}
            vals = list(dedup_s.values())
            for i in range(0, len(vals), 400):
                ins_s = pg_insert(MbPitShareholding).values(vals[i : i + 400])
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

    def _work(task: tuple[int, str, str, MbFilingInventory]) -> dict[str, Any]:
        nonlocal consec_403, cooldowns
        if stop_flag.is_set():
            return {"status": -99, "fin": [], "shp": []}
        _, kind, sym, fi = task
        raw, status = _download_polite(str(fi.xbrl_url), limiter)
        if status in (403, 429):
            with c403_lock:
                consec_403 += 1
                if consec_403 >= 5:
                    cooldowns += 1
                    if cooldowns > max_cooldowns:
                        print(f"[V2_POLITE_XBRL] Max cooldowns ({max_cooldowns}) hit — stopping politely.", flush=True)
                        stop_flag.set()
                    else:
                        print(f"[V2_POLITE_XBRL] HTTP {status} burst detected — cooling down 90s (#{cooldowns}/{max_cooldowns})...", flush=True)
                        consec_403 = 0
                        limiter.pause_all(90.0)
            return {"status": status, "fin": [], "shp": []}
        if status in (0, 200):
            with c403_lock:
                consec_403 = 0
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

    if tasks:
        # Process in modest chunks of 100 so stop_flag terminates cleanly without queueing 7,500 futures at once!
        for start in range(0, len(tasks), 100):
            if stop_flag.is_set():
                break
            chunk = tasks[start : start + 100]
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_work, t) for t in chunk]
                for fut in as_completed(futs):
                    res = fut.result()
                    st = res["status"]
                    if st == 0:
                        cache_hits += 1
                    elif st == 200:
                        http_200 += 1
                    elif st in (403, 429):
                        http_403 += 1
                    if res["fin"] or res["shp"]:
                        parse_ok += 1
                        buf_fin.extend(res["fin"])
                        buf_shp.extend(res["shp"])
                    done += 1
            _flush()
            dt = max(1.0, time.time() - t0)
            rate = done / dt
            eta_m = (len(tasks) - done) / max(0.1, rate) / 60.0
            print(
                f"[V2_POLITE_XBRL] {done}/{len(tasks)} | ok={parse_ok} 200={http_200} cache={cache_hits} 403={http_403} | "
                f"{rate:.1f} xml/s | ETA {eta_m:.1f}m",
                flush=True,
            )

    # Final exact coverage summary across active 1,660 Mainboard stocks!
    act_ids = list(co_map.keys())
    with_fin = int(session.scalar(select(func.count(func.distinct(MbPitFinancial.company_id))).where(MbPitFinancial.company_id.in_(act_ids))) or 0)
    with_debt = int(session.scalar(select(func.count(func.distinct(MbPitFinancial.company_id))).where(MbPitFinancial.company_id.in_(act_ids), MbPitFinancial.total_debt_cr.is_not(None))) or 0)
    with_cfo = int(session.scalar(select(func.count(func.distinct(MbPitFinancial.company_id))).where(MbPitFinancial.company_id.in_(act_ids), MbPitFinancial.cfo_cr.is_not(None))) or 0)
    with_pledge = int(session.scalar(select(func.count(func.distinct(MbPitShareholding.company_id))).where(MbPitShareholding.company_id.in_(act_ids), MbPitShareholding.pledged_pct.is_not(None))) or 0)

    now = datetime.now(timezone.utc)
    meta = {
        "tasks_planned": len(tasks),
        "tasks_done": done,
        "parse_ok": parse_ok,
        "http_200": http_200,
        "cache_hits": cache_hits,
        "http_403": http_403,
        "cooldowns_triggered": cooldowns,
        "active_mb_total": len(act_ids),
        "active_mb_with_fin": with_fin,
        "active_mb_with_debt": with_debt,
        "active_mb_with_cfo": with_cfo,
        "active_mb_with_pledge": with_pledge,
        "elapsed_seconds": round(time.time() - t0, 1),
    }
    j = session.get(MbIngestionJob, "V2_POLITE_FULL_MAINBOARD_CFO_DEBT_PLEDGE")
    if j is None:
        session.add(MbIngestionJob(
            job_name="V2_POLITE_FULL_MAINBOARD_CFO_DEBT_PLEDGE",
            status="DONE" if not stop_flag.is_set() else "PARTIAL_COOLDOWN_STOPPED",
            total_items=len(tasks),
            completed_items=done,
            failed_items=http_403,
            meta_json=json.dumps(meta),
            started_at=now,
            updated_at=now,
        ))
    else:
        j.status = "DONE" if not stop_flag.is_set() else "PARTIAL_COOLDOWN_STOPPED"
        j.total_items = len(tasks)
        j.completed_items = done
        j.failed_items = http_403
        j.meta_json = json.dumps(meta)
        j.updated_at = now
    session.commit()
    return meta


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rate", type=float, default=5.0)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--max-xmls", type=int, default=5200)
    args = parser.parse_args()

    db.initialize_database()
    assert not db._using_sqlite_fallback and db.engine.dialect.name == "postgresql", "PostgreSQL required!"
    with db.SessionLocal() as s:
        res = run_polite_completion(s, reqs_per_sec=args.rate, workers=args.workers, max_xmls=args.max_xmls)
        print("V2_POLITE_XBRL_COMPLETE:", json.dumps(res, indent=2), flush=True)


if __name__ == "__main__":
    main()
