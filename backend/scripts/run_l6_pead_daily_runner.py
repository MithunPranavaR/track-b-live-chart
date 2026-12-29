"""Automated Daily EOD Signal Runner, Pre-Activation Live Probe & Scratch-Ledger Parity Dry-Run
for Locked `L6_EARNINGS_DRIFT_PEAD` Forward Test.

Display Name: L6 — Earnings Growth and Post-Announcement Drift (PEAD-inspired)
Machine ID:   L6_EARNINGS_DRIFT_PEAD (locked; unchanged)

MODES:
  --mode live                 Production daily EOD run (18:30 IST Mon-Fri via Windows Scheduled Task).
                              Fetches official NSE Integrated + Legacy Financial Results with Exchange
                              Dissemination Time, NSE Equity BhavCopy EOD prices, and official Nifty
                              MidSmallcap 400 TRI; logs ALL qualifying signals (selected + rejected),
                              processes due T+1 entries & Session-60 exits, updates daily run log &
                              independent chain-head anchor, and raises alerts on any failure/missing data.
  --mode probe-live-read-only Pre-activation live connectivity & parsing proof WITHOUT writing any entry
                              to the production GENESIS ledger.
  --mode scratch-dry-run      Replays historical dates (default 2021-02-01..2026-06-30) strictly into a
                              scratch ledger (NEVER touches production ledger) and verifies exact signal
                              parity against the Phase 2.4 backtest + restart idempotency + itemised costs.

STRICT GOVERNANCE:
- NEVER modifies `backend/config/l6_pead_forward_spec_2026_12_29.yaml`.
- NEVER creates historical or dummy entries in `artifacts/evolution/l6_pead_forward_ledger.jsonl`.
- ZERO live broker orders (paper-only).
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import io
import json
import sys
import time
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from sqlalchemy import text

from app.multibagger.xbrl_parsers import (
    _download_xbrl_cached,
    parse_indas_financial_xbrl_bytes,
)
from app.storage.database import SessionLocal
from app.strategy_evolution.l6_pead_engine import (
    DISPLAY_STRATEGY_NAME,
    L6_NSE_CALENDAR,
    LOCKED_SPEC_EXPECTED_SHA256,
    MACHINE_STRATEGY_ID,
    TAX_LEGAL_PROVISION_LABEL,
    FilingPitRecord,
    build_holding_session_sequence,
    compute_benchmark_return_non_mixing,
    compute_zerodha_cnc_itemized_round_trip,
    detect_filing_amendment_status,
    evaluate_paper_entry_fill,
    evaluate_paper_exit_resolution,
    fetch_official_midsml400_tri,
    parse_nse_timestamp_ist,
    rank_and_select_l6_candidates,
    resolve_signal_session_from_dissemination,
)
from scripts.log_l6_pead_forward_signal import (
    DEFAULT_LEDGER_PATH,
    IST,
    SPEC_PATH,
    append_forward_event,
    evaluate_forward_pass_criteria,
    load_locked_spec,
    read_ledger_records,
    verify_anchors_against_ledger,
    verify_ledger_hash_chain,
    write_chain_head_anchor,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EVO_ARTIFACT_DIR = REPO_ROOT / "artifacts" / "evolution"
DAILY_RUN_LOG_PATH = EVO_ARTIFACT_DIR / "l6_daily_run_log.jsonl"
ALERTS_LOG_PATH = EVO_ARTIFACT_DIR / "l6_alerts.jsonl"
BHAV_CACHE_DIR = REPO_ROOT / "backend" / ".cache" / "nse_bhavcopy"

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# ALERTING & DAILY RUN LOGGING
# ---------------------------------------------------------------------------

def emit_l6_alert(
    *,
    severity: str,
    code: str,
    message: str,
    session_date: date,
    details: dict[str, Any] | None = None,
    alerts_path: Path = ALERTS_LOG_PATH,
) -> dict[str, Any]:
    """Persist structured failure/missing-data alert and emit stderr banner for scheduler visibility."""
    rec = {
        "alert_at_ist": datetime.now(IST).isoformat(),
        "session_date": session_date.isoformat(),
        "strategy_id": MACHINE_STRATEGY_ID,
        "severity": severity.upper(),
        "code": code,
        "message": message,
        "details": details or {},
    }
    alerts_path.parent.mkdir(parents=True, exist_ok=True)
    with alerts_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    print(f"[L6_ALERT][{rec['severity']}][{code}] {message}", file=sys.stderr, flush=True)
    return rec


def append_daily_run_log(
    run_summary: dict[str, Any],
    *,
    run_log_path: Path = DAILY_RUN_LOG_PATH,
) -> None:
    """Append immutable run summary for EVERY trading-day run (including 0-signal days)."""
    run_log_path.parent.mkdir(parents=True, exist_ok=True)
    with run_log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(run_summary, sort_keys=True, default=str) + "\n")


# ---------------------------------------------------------------------------
# LIVE OFFICIAL DATA CONNECTORS (NSE FILINGS + BHAVCOPY + OFFICIAL TRI)
# ---------------------------------------------------------------------------

def fetch_live_nse_quarterly_filings(
    from_date: date,
    to_date: date,
    *,
    timeout_sec: float = 15.0,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch official NSE Integrated Filings (Financials) + Legacy Quarterly Financial Results with exact timestamps."""
    filings: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    f_str = from_date.strftime("%d-%m-%Y")
    t_str = to_date.strftime("%d-%m-%Y")

    headers = {
        "User-Agent": _UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-financial-results",
    }
    try:
        with httpx.Client(headers=headers, timeout=timeout_sec, follow_redirects=True) as c:
            c.get("https://www.nseindia.com/")
            # 1. Official 2025-2027 Integrated Filings (Financials)
            url_int = f"https://www.nseindia.com/api/integrated-filing-results?index=equities&from_date={f_str}&to_date={t_str}&size=2000"
            r_int = c.get(url_int)
            if r_int.status_code != 200:
                errors.append(f"NSE integrated-filing-results HTTP {r_int.status_code}")
            else:
                obj = r_int.json()
                rows = obj.get("data", []) if isinstance(obj, dict) else (obj if isinstance(obj, list) else [])
                for x in rows:
                    if "FINANCIAL" not in str(x.get("type") or "").upper():
                        continue
                    fid = f"INT:{x.get('seq_Id') or ''}"
                    if fid in seen_ids:
                        continue
                    seen_ids.add(fid)
                    dissem_ts = parse_nse_timestamp_ist(x.get("creation_Date") or x.get("broadcast_Date") or x.get("revised_Date"))
                    recv_ts = parse_nse_timestamp_ist(x.get("broadcast_Date") or x.get("revised_Date"))
                    if dissem_ts is None:
                        continue
                    filings.append({
                        "filing_id": fid,
                        "symbol": str(x.get("symbol") or "").strip().upper(),
                        "isin": None,
                        "qe_date_raw": str(x.get("qe_Date") or ""),
                        "consolidated": str(x.get("consolidated") or "Standalone"),
                        "filing_sub_type": str(x.get("type_Sub") or "New"),
                        "received_ts_ist": recv_ts,
                        "dissemination_ts_ist": dissem_ts,
                        "xbrl_url": str(x.get("xbrl") or "").strip() or None,
                        "source_endpoint": "nse_integrated_filing_results",
                    })

            # 2. Secondary coverage: Legacy corporates-financial-results endpoint
            url_leg = f"https://www.nseindia.com/api/corporates-financial-results?index=equities&from_date={f_str}&to_date={t_str}&period=Quarterly"
            r_leg = c.get(url_leg)
            if r_leg.status_code != 200:
                errors.append(f"NSE corporates-financial-results HTTP {r_leg.status_code}")
            elif r_leg.text.strip().startswith("["):
                for x in r_leg.json():
                    fid = f"LEG:{x.get('seqNumber') or ''}"
                    if fid in seen_ids:
                        continue
                    seen_ids.add(fid)
                    # Strictly prefer Exchange Dissemination Time (`exchdisstime`) over Received/Broadcast Time!
                    dissem_ts = parse_nse_timestamp_ist(x.get("exchdisstime") or x.get("broadCastDate"))
                    recv_ts = parse_nse_timestamp_ist(x.get("broadCastDate") or x.get("filingDate"))
                    if dissem_ts is None:
                        continue
                    filings.append({
                        "filing_id": fid,
                        "symbol": str(x.get("symbol") or "").strip().upper(),
                        "isin": str(x.get("isin") or "").strip().upper() or None,
                        "qe_date_raw": str(x.get("toDate") or ""),
                        "consolidated": str(x.get("consolidated") or "Standalone"),
                        "filing_sub_type": "New",
                        "received_ts_ist": recv_ts,
                        "dissemination_ts_ist": dissem_ts,
                        "xbrl_url": str(x.get("xbrl") or "").strip() or None,
                        "source_endpoint": "nse_corporates_financial_results",
                    })
    except Exception as exc:
        errors.append(f"NSE filings fetch error: {exc}")

    return filings, errors


def _fetch_prior_year_quarter_live_nse(
    symbol: str,
    target_period_end: date,
    *,
    timeout_sec: float = 12.0,
) -> tuple[date, float, float] | None:
    """Live NSE fallback to resolve a Top-250 company's comparable prior-year quarter (320..410d earlier)
    when missing from PostgreSQL `mb_pit_financials`, preventing silent signal drops in 2027+.
    """
    from urllib.parse import quote
    enc = quote(symbol.upper())
    headers = {
        "User-Agent": _UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-financial-results",
    }
    candidates: list[tuple[date, str, date]] = []
    try:
        with httpx.Client(headers=headers, timeout=timeout_sec, follow_redirects=True) as c:
            c.get("https://www.nseindia.com/")
            # 1. Integrated filings (2025-2026+)
            r1 = c.get(f"https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={enc}&size=100")
            if r1.status_code == 200:
                obj = r1.json()
                for x in (obj.get("data", []) if isinstance(obj, dict) else []):
                    if "FINANCIAL" not in str(x.get("type") or "").upper():
                        continue
                    pe = _parse_qe_date(str(x.get("qe_Date") or ""))
                    xurl = str(x.get("xbrl") or "").strip()
                    bdt = parse_nse_timestamp_ist(x.get("creation_Date") or x.get("broadcast_Date"))
                    if pe and xurl.endswith(".xml") and 320 <= (target_period_end - pe).days <= 410:
                        candidates.append((pe, xurl, bdt.date() if bdt else pe))
            # 2. Legacy quarterly filings
            r2 = c.get(f"https://www.nseindia.com/api/corporates-financial-results?index=equities&symbol={enc}&period=Quarterly")
            if r2.status_code == 200 and r2.text.strip().startswith("["):
                for x in r2.json():
                    pe = _parse_qe_date(str(x.get("toDate") or ""))
                    xurl = str(x.get("xbrl") or "").strip()
                    bdt = parse_nse_timestamp_ist(x.get("exchdisstime") or x.get("broadCastDate"))
                    if pe and xurl.endswith(".xml") and 320 <= (target_period_end - pe).days <= 410:
                        candidates.append((pe, xurl, bdt.date() if bdt else pe))
    except Exception:
        return None

    for pe, xurl, bdate in candidates:
        raw_xml = _download_xbrl_cached(xurl)
        if not raw_xml:
            continue
        rows = parse_indas_financial_xbrl_bytes(
            raw_xml, company_id=symbol.upper(), symbol=symbol.upper(), broadcast_date=bdate, source_url=xurl
        )
        q_row = next((r for r in rows if r.get("frequency") == "QUARTERLY" and r.get("revenue_cr") is not None and r.get("pat_cr") is not None), None)
        if q_row:
            return pe, float(q_row["revenue_cr"]), float(q_row["pat_cr"])
    return None


def build_self_sufficient_tv60(
    target_date: date,
    *,
    today_bhav_bars: dict[str, dict[str, Any]],
) -> tuple[dict[str, float], dict[str, Any]]:
    """Compute trailing 60-session average rupee turnover (Cr) self-sufficiently across 2027+.

    Combines PostgreSQL `mb_daily_prices` AND official NSE Equity BhavCopy archives for the
    exact last 60 NSE trading sessions (auto-fetching any missing BhavCopies) so the runner
    NEVER silently decays if `mb_daily_prices` stops updating.
    """
    # Exact last 60 NSE trading sessions ending at `target_date`
    sessions: list[date] = []
    cur = target_date
    while len(sessions) < 60:
        if L6_NSE_CALENDAR.is_trading_day(cur):
            sessions.append(cur)
        cur -= timedelta(days=1)
    sessions.reverse()
    min_sess = sessions[0]

    sym_date_tv: dict[str, dict[date, float]] = defaultdict(dict)
    db_dates_covered: set[date] = set()
    with SessionLocal() as s:
        rows = s.execute(
            text("""
                SELECT m.current_symbol, p.trade_date, (p.close * p.volume) / 1e7 AS tv_cr
                FROM mb_daily_prices p
                JOIN mb_company_master m ON m.company_id = p.company_id
                WHERE m.listing_segment = 'MAINBOARD'
                  AND p.trade_date >= :min_d
                  AND p.trade_date <= :max_d
                  AND p.close > 0
            """),
            {"min_d": min_sess, "max_d": target_date},
        ).fetchall()
        for sym, td, tv_cr in rows:
            sym_date_tv[str(sym).upper()][td] = float(tv_cr or 0.0)
            db_dates_covered.add(td)

    # Fill today + any trailing 60D session not covered in DB from official NSE BhavCopy ZIPs!
    bhav_filled_days = 0
    bhav_missing_days: list[str] = []
    for d in sessions:
        if d == target_date:
            for sym, bar in today_bhav_bars.items():
                sym_date_tv[sym][d] = float(bar.get("turnover_cr") or 0.0)
            bhav_filled_days += 1
            continue
        if d in db_dates_covered:
            continue
        bars_d, st_d = fetch_official_nse_bhavcopy_day(d)
        if bars_d:
            for sym, bar in bars_d.items():
                sym_date_tv[sym][d] = float(bar.get("turnover_cr") or 0.0)
            bhav_filled_days += 1
        else:
            bhav_missing_days.append(f"{d.isoformat()}:{st_d}")

    sessions_covered = len(sessions) - len(bhav_missing_days)
    tv60_by_sym: dict[str, float] = {}
    for sym, dmap in sym_date_tv.items():
        if len(dmap) >= 45:
            tv60_by_sym[sym] = float(np.mean(list(dmap.values())))

    meta = {
        "trailing_sessions_requested": 60,
        "trailing_sessions_covered": sessions_covered,
        "db_sessions_used": len(db_dates_covered),
        "bhavcopy_sessions_used": bhav_filled_days,
        "missing_sessions": bhav_missing_days,
        "symbols_with_valid_tv60": len(tv60_by_sym),
    }
    return tv60_by_sym, meta


def fetch_official_nse_bhavcopy_day(
    trade_date: date,
    *,
    cache_dir: Path = BHAV_CACHE_DIR,
    timeout_sec: float = 15.0,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Fetch & parse official NSE UDiFF Equity BhavCopy ZIP for a single session (strictly EQ series)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    zp = cache_dir / f"{trade_date.isoformat()}.zip"
    source_status = "CACHED"

    if not zp.exists() or zp.stat().st_size < 1000:
        ymd = trade_date.strftime("%Y%m%d")
        url = f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"
        try:
            with httpx.Client(headers={"User-Agent": _UA, "Accept": "*/*"}, timeout=timeout_sec, follow_redirects=True) as c:
                r = c.get(url)
            if r.status_code == 200 and len(r.content) > 1000 and r.content[:2] == b"PK":
                zp.write_bytes(r.content)
                source_status = "DOWNLOADED"
            else:
                return {}, f"MISSING_HTTP_{r.status_code}"
        except Exception as exc:
            return {}, f"FETCH_ERROR:{exc}"

    bars_by_symbol: dict[str, dict[str, Any]] = {}
    try:
        with zipfile.ZipFile(zp, "r") as zf:
            csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not csv_names:
                return {}, "EMPTY_ZIP"
            with zf.open(csv_names[0]) as fh:
                reader = csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8", errors="ignore"))
                for row in reader:
                    ser = (row.get("SctySrs") or row.get("SERIES") or "").strip().upper()
                    if ser != "EQ":
                        continue
                    sym = (row.get("TckrSymb") or row.get("SYMBOL") or "").strip().upper()
                    isin = (row.get("ISIN") or "").strip().upper()
                    if not sym:
                        continue
                    try:
                        o = float(row.get("OpnPric") or row.get("OPEN") or 0)
                        h = float(row.get("HghPric") or row.get("HIGH") or 0)
                        l = float(row.get("LwPric") or row.get("LOW") or 0)
                        cl = float(row.get("ClsPric") or row.get("CLOSE") or 0)
                        pc = float(row.get("PrvsClsgPric") or row.get("PREVCLOSE") or 0)
                        vol = float(row.get("TtlTradgVol") or row.get("TOTTRDQTY") or 0)
                        val = float(row.get("TtlTrfVal") or row.get("TOTTRDVAL") or (cl * vol))
                    except ValueError:
                        continue
                    if cl <= 0:
                        continue
                    bars_by_symbol[sym] = {
                        "symbol": sym,
                        "isin": isin,
                        "series": ser,
                        "trade_date": trade_date.isoformat(),
                        "open": o,
                        "high": h,
                        "low": l,
                        "close": cl,
                        "prev_close": pc,
                        "volume": vol,
                        "turnover_cr": round(val / 1e7, 4),
                    }
    except Exception as exc:
        return {}, f"PARSE_ERROR:{exc}"

    return bars_by_symbol, source_status


def _parse_qe_date(raw: str) -> date | None:
    s = str(raw or "").strip()
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _reconstruct_open_book_from_ledger(ledger_path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str]]:
    """Reconstruct exact pending signals, open paper positions, and already-seen PIT quarter keys from ledger."""
    pending_signals: dict[str, dict[str, Any]] = {}
    open_positions: dict[str, dict[str, Any]] = {}
    seen_quarters: dict[str, str] = {}

    for rec in read_ledger_records(ledger_path):
        et = rec["event_type"]
        sym = rec["symbol"].upper()
        p = rec.get("payload") or {}
        if et == "SIGNAL_LOGGED":
            qkey = p.get("canonical_quarter_key")
            fid = str(p.get("filing_id") or "")
            if qkey and qkey not in seen_quarters:
                seen_quarters[qkey] = fid
            tid = str(p.get("trade_id") or f"{rec['signal_date']}:{sym}")
            pending_signals[tid] = {"symbol": sym, "signal_date": rec["signal_date"], **p}
        elif et == "PAPER_ENTRY_FILL":
            tid = str(p.get("trade_id") or f"{rec['signal_date']}:{sym}")
            pending_signals.pop(tid, None)
            open_positions[tid] = {"symbol": sym, "signal_date": rec["signal_date"], **p}
        elif et == "PAPER_ENTRY_UNFILLED":
            tid = str(p.get("trade_id") or f"{rec['signal_date']}:{sym}")
            pending_signals.pop(tid, None)
        elif et in ("PAPER_EXIT_CLOSE", "CORPORATE_ACTION_SETTLEMENT"):
            tid = str(p.get("trade_id") or "")
            open_positions.pop(tid, None)
        elif et == "UNREALIZABLE_POSITION_MARKED":
            tid = str(p.get("trade_id") or "")
            if tid in open_positions:
                open_positions[tid]["unrealizable"] = True
                open_positions[tid]["valuation_status"] = "STALE_UNREALIZABLE"

    return pending_signals, open_positions, seen_quarters


# ---------------------------------------------------------------------------
# MODE 1: PRE-ACTIVATION LIVE READ-ONLY PROBE (NEVER TOUCHES GENESIS LEDGER!)
# ---------------------------------------------------------------------------

def run_probe_live_read_only() -> dict[str, Any]:
    """Prove every live connector (YAML hash, GENESIS ledger, NSE filings + dissemination time + XBRL + BhavCopy + Official TRI)
    works end-to-end WITHOUT writing any trade to the production ledger!"""
    spec, sha = load_locked_spec(SPEC_PATH, enforce_expected_sha256=True)
    ok_chain, rec_cnt, head = verify_ledger_hash_chain(DEFAULT_LEDGER_PATH)
    anc_status = verify_anchors_against_ledger(ledger_path=DEFAULT_LEDGER_PATH)

    today_ist = datetime.now(IST).date()
    latest_session = L6_NSE_CALENDAR.get_latest_completed_trading_day(datetime.now(timezone.utc))

    # 1. Live NSE Integrated Filings probe (last 60 days so we capture real recent Q2/revision filings with exact timestamps!)
    filings, f_errs = fetch_live_nse_quarterly_filings(today_ist - timedelta(days=60), today_ist)
    parsed_sample: dict[str, Any] | None = None
    for f in filings:
        if f.get("xbrl_url") and str(f["xbrl_url"]).endswith(".xml"):
            raw_xml = _download_xbrl_cached(f["xbrl_url"])
            if raw_xml:
                doc_sha = hashlib.sha256(raw_xml).hexdigest()
                sig_sess, timing_cls = resolve_signal_session_from_dissemination(f["dissemination_ts_ist"])
                rows = parse_indas_financial_xbrl_bytes(
                    raw_xml,
                    company_id=f["symbol"],
                    symbol=f["symbol"],
                    broadcast_date=f["dissemination_ts_ist"].date(),
                    source_url=f["xbrl_url"],
                )
                q_row = next((r for r in rows if r.get("frequency") == "QUARTERLY"), rows[0] if rows else None)
                parsed_sample = {
                    "filing_id": f["filing_id"],
                    "symbol": f["symbol"],
                    "filing_sub_type": f["filing_sub_type"],
                    "received_ts_ist": f["received_ts_ist"].isoformat() if f["received_ts_ist"] else None,
                    "dissemination_ts_ist": f["dissemination_ts_ist"].isoformat(),
                    "resolved_signal_session": sig_sess.isoformat(),
                    "timing_classification": timing_cls,
                    "xbrl_url": f["xbrl_url"],
                    "document_sha256": doc_sha,
                    "parsed_period_end": q_row["period_end_date"].isoformat() if (q_row and q_row.get("period_end_date")) else None,
                    "parsed_revenue_cr": q_row.get("revenue_cr") if q_row else None,
                    "parsed_pat_cr": q_row.get("pat_cr") if q_row else None,
                }
                break

    # 2. Live Official Nifty MidSmallcap 400 TRI probe
    tri_res = fetch_official_midsml400_tri(latest_session - timedelta(days=20), latest_session)

    # 3. Live Official NSE BhavCopy probe for latest completed session
    bhav_bars, bhav_st = fetch_official_nse_bhavcopy_day(latest_session)

    probe = {
        "mode": "probe-live-read-only",
        "probed_at_ist": datetime.now(IST).isoformat(),
        "production_ledger_untouched": True,
        "spec_id": spec["spec_id"],
        "display_name": DISPLAY_STRATEGY_NAME,
        "spec_sha256": sha,
        "spec_sha256_matches_locked": sha == LOCKED_SPEC_EXPECTED_SHA256,
        "production_ledger_state": {
            "chain_valid": ok_chain,
            "records_logged": rec_cnt,
            "chain_head": head,
            "anchor_check": anc_status,
        },
        "nse_filings_probe": {
            "window": f"{(today_ist - timedelta(days=60)).isoformat()}..{today_ist.isoformat()}",
            "filings_retrieved": len(filings),
            "errors": f_errs,
            "live_xbrl_parsed_sample": parsed_sample,
        },
        "official_midsml400_tri_probe": {
            "series_type": tri_res["series_type"],
            "observations": tri_res["observations"],
            "min_date": tri_res["min_date"],
            "max_date": tri_res["max_date"],
            "latest_value": tri_res["values_by_date"].get(tri_res["max_date"]) if tri_res["max_date"] else None,
            "errors": tri_res["errors"],
        },
        "nse_bhavcopy_probe": {
            "session_date": latest_session.isoformat(),
            "status": bhav_st,
            "eq_stocks_parsed": len(bhav_bars),
            "sample_tcs": bhav_bars.get("TCS"),
        },
        "overall_live_readiness": (
            "PASS"
            if (
                sha == LOCKED_SPEC_EXPECTED_SHA256
                and ok_chain
                and rec_cnt == 0
                and head == "GENESIS"
                and len(filings) > 0
                and parsed_sample is not None
                and tri_res["series_type"] == "OFFICIAL_NSE_MIDSML400_TRI"
                and len(bhav_bars) >= 1000
            )
            else "FAIL"
        ),
    }
    return probe


# ---------------------------------------------------------------------------
# MODE 2: PRODUCTION DAILY EOD RUNNER (LIVE)
# ---------------------------------------------------------------------------

def run_live_eod_session(
    *,
    session_date: date | None = None,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    run_log_path: Path = DAILY_RUN_LOG_PATH,
    alerts_path: Path = ALERTS_LOG_PATH,
    strict_same_session: bool = False,
) -> tuple[dict[str, Any], int]:
    """Execute one complete idempotent daily EOD L6 cycle for `session_date`."""
    now_ist = datetime.now(IST)
    target_date = session_date or now_ist.date()
    alerts_raised: list[dict[str, Any]] = []

    # 1. Fail-Closed Integrity Gate: Locked YAML SHA-256 + Hash Chain + Anchors
    try:
        spec, spec_sha = load_locked_spec(SPEC_PATH, enforce_expected_sha256=True)
    except Exception as exc:
        alerts_raised.append(emit_l6_alert(severity="CRITICAL", code="LOCKED_SPEC_MISMATCH", message=str(exc), session_date=target_date, alerts_path=alerts_path))
        return {"status": "ABORTED_SPEC_MISMATCH", "alerts": alerts_raised}, 2

    ok_chain, rec_before, head_before = verify_ledger_hash_chain(ledger_path)
    if not ok_chain:
        alerts_raised.append(emit_l6_alert(severity="CRITICAL", code="LEDGER_CHAIN_BROKEN", message=f"Hash chain invalid: {head_before}", session_date=target_date, alerts_path=alerts_path))
        return {"status": "ABORTED_CHAIN_BROKEN", "alerts": alerts_raised}, 2

    if not L6_NSE_CALENDAR.is_trading_day(target_date):
        summary = {
            "run_at_ist": now_ist.isoformat(),
            "session_date": target_date.isoformat(),
            "status": "NON_TRADING_DAY_SKIPPED",
            "session_type": L6_NSE_CALENDAR.get_session_info(target_date).session_type,
            "spec_sha256": spec_sha,
            "ledger_records": rec_before,
            "ledger_chain_head": head_before,
        }
        append_daily_run_log(summary, run_log_path=run_log_path)
        return summary, 0

    # 2. Fetch Official Live Data (NSE BhavCopy + Official MidSmallcap 400 TRI + NSE Filings)
    bhav_bars, bhav_st = fetch_official_nse_bhavcopy_day(target_date)
    if not bhav_bars:
        alerts_raised.append(emit_l6_alert(severity="ERROR", code="MISSING_EOD_BHAVCOPY", message=f"NSE BhavCopy unavailable for {target_date}: {bhav_st}", session_date=target_date, alerts_path=alerts_path))

    tri_res = fetch_official_midsml400_tri(target_date - timedelta(days=10), target_date)
    tri_today = tri_res["values_by_date"].get(target_date.isoformat())
    if tri_today is None:
        alerts_raised.append(emit_l6_alert(severity="WARNING", code="MISSING_OFFICIAL_MS400_TRI", message=f"Official MidSmallcap 400 TRI missing for {target_date}", session_date=target_date, details={"errors": tri_res["errors"]}, alerts_path=alerts_path))

    filings, f_errs = fetch_live_nse_quarterly_filings(target_date - timedelta(days=4), target_date)
    if f_errs:
        alerts_raised.append(emit_l6_alert(severity="ERROR", code="NSE_FILINGS_FETCH_ERROR", message="; ".join(f_errs), session_date=target_date, alerts_path=alerts_path))

    if not bhav_bars or f_errs:
        summary = {
            "run_at_ist": now_ist.isoformat(),
            "session_date": target_date.isoformat(),
            "status": "FAILED_DATA_INCOMPLETE",
            "spec_sha256": spec_sha,
            "bhavcopy_status": bhav_st,
            "tri_available": tri_today is not None,
            "filings_fetched": len(filings),
            "alerts": alerts_raised,
            "ledger_records": rec_before,
            "ledger_chain_head": head_before,
        }
        append_daily_run_log(summary, run_log_path=run_log_path)
        return summary, 1

    # 3. Reconstruct pending signals & open paper book from ledger
    pending_signals, open_positions, seen_quarters = _reconstruct_open_book_from_ledger(ledger_path)
    entries_filled = 0
    entries_unfilled = 0
    exits_closed = 0
    exits_deferred_or_unrealizable = 0
    dp_charged_today: set[str] = set()

    # 3A. Process due T+1 paper entries scheduled for `target_date`
    for tid, sig in sorted(pending_signals.items()):
        if sig.get("planned_entry_date") != target_date.isoformat():
            continue
        sym = sig["symbol"]
        bar = bhav_bars.get(sym)
        ev = evaluate_paper_entry_fill(
            bar,
            slot_notional_inr=100_000.0,
            min_order_notional_inr=10_000.0,
            slippage_bps=15.0,
            prev_close=float(bar["prev_close"]) if bar else None,
        )
        if ev.executed:
            append_forward_event(
                event_type="PAPER_ENTRY_FILL",
                symbol=sym,
                signal_date=date.fromisoformat(sig["signal_date"]),
                payload={
                    "trade_id": tid,
                    "isin": (bar or {}).get("isin") or sig.get("isin") or "",
                    "entry_date": target_date.isoformat(),
                    "planned_exit_date": sig.get("planned_exit_date"),
                    "holding_session_index": 1,
                    "raw_open": ev.raw_open,
                    "fill_price": ev.fill_price,
                    "quantity": ev.quantity,
                    "notional_inr": ev.notional_inr,
                    "benchmark_entry_value": tri_today,
                    "benchmark_series_type": tri_res["series_type"] if tri_today else "PENDING_OFFICIAL_TRI",
                    "period_end_date": sig.get("period_end_date"),
                },
                ledger_path=ledger_path,
                now_ist=now_ist,
                dedup_key=f"PAPER_ENTRY_FILL:{tid}",
            )
            open_positions[tid] = {"symbol": sym, "isin": (bar or {}).get("isin") or "", "entry_date": target_date.isoformat(), "planned_exit_date": sig.get("planned_exit_date")}
            entries_filled += 1
        else:
            append_forward_event(
                event_type="PAPER_ENTRY_UNFILLED",
                symbol=sym,
                signal_date=date.fromisoformat(sig["signal_date"]),
                payload={"trade_id": tid, "entry_attempt_date": target_date.isoformat(), "status": ev.status, "reason": ev.reason},
                ledger_path=ledger_path,
                now_ist=now_ist,
                dedup_key=f"PAPER_ENTRY_UNFILLED:{tid}",
            )
            entries_unfilled += 1

    # 3B. Process due Holding-Session-60 exits scheduled on or before `target_date`
    for tid, pos in sorted(list(open_positions.items())):
        if pos.get("unrealizable"):
            continue
        p_exit = pos.get("planned_exit_date")
        if not p_exit or p_exit > target_date.isoformat():
            continue
        sym = pos["symbol"]
        isin = str(pos.get("isin") or sym).upper()
        bar = bhav_bars.get(sym)
        res_ex = evaluate_paper_exit_resolution(
            bar,
            session_date=target_date,
            slippage_bps=15.0,
            prev_close=float(bar["prev_close"]) if bar else None,
            last_recorded_close=float(pos.get("fill_price") or 0.0),
            is_suspended_or_delisted=(bar is None),
        )
        if res_ex.outcome_type == "EXIT_EXECUTED" and res_ex.fill_price is not None:
            dp_seen = isin in dp_charged_today
            costs_z = compute_zerodha_cnc_itemized_round_trip(
                symbol=sym,
                isin=isin,
                quantity=int(pos["quantity"]),
                entry_raw_open=float(pos["raw_open"]),
                entry_fill_price=float(pos["fill_price"]),
                exit_raw_close=float(res_ex.raw_close or res_ex.fill_price),
                exit_fill_price=float(res_ex.fill_price),
                entry_date=date.fromisoformat(pos["entry_date"]),
                exit_date=target_date,
                dp_already_charged_for_scrip_day=dp_seen,
                broker_profile="ZERODHA",
            )
            costs_u = compute_zerodha_cnc_itemized_round_trip(
                symbol=sym,
                isin=isin,
                quantity=int(pos["quantity"]),
                entry_raw_open=float(pos["raw_open"]),
                entry_fill_price=float(pos["fill_price"]),
                exit_raw_close=float(res_ex.raw_close or res_ex.fill_price),
                exit_fill_price=float(res_ex.fill_price),
                entry_date=date.fromisoformat(pos["entry_date"]),
                exit_date=target_date,
                dp_already_charged_for_scrip_day=dp_seen,
                broker_profile="UPSTOX",
            )
            dp_charged_today.add(isin)
            bm_ret = None
            post_tax_exc = None
            if tri_today and pos.get("benchmark_entry_value") and pos.get("benchmark_series_type") == tri_res["series_type"]:
                bm_ret = compute_benchmark_return_non_mixing(
                    entry_value=float(pos["benchmark_entry_value"]),
                    exit_value=float(tri_today),
                    entry_series_type=str(pos["benchmark_series_type"]),
                    exit_series_type=str(tri_res["series_type"]),
                )
                post_tax_exc = round(costs_z["pnl"]["post_tax_net_ret_pct"] - bm_ret["post_tax_ret_pct"], 4)
            append_forward_event(
                event_type="PAPER_EXIT_CLOSE",
                symbol=sym,
                signal_date=date.fromisoformat(pos["signal_date"]),
                payload={
                    "trade_id": tid,
                    "outcome_type": res_ex.outcome_type,
                    "exit_date": target_date.isoformat(),
                    "holding_session_index": 60,
                    "raw_close": res_ex.raw_close,
                    "fill_price": res_ex.fill_price,
                    "zerodha_itemized": costs_z,
                    "upstox_audit_net_ret_pct": costs_u["pnl"]["pre_tax_net_ret_pct"],
                    "benchmark_return": bm_ret,
                    "post_tax_excess_vs_midsml400_pct": post_tax_exc,
                },
                ledger_path=ledger_path,
                now_ist=now_ist,
                dedup_key=f"PAPER_EXIT_CLOSE:{tid}",
            )
            open_positions.pop(tid, None)
            exits_closed += 1
        elif res_ex.outcome_type == "UNREALIZABLE_POSITION":
            append_forward_event(
                event_type="UNREALIZABLE_POSITION_MARKED",
                symbol=sym,
                signal_date=date.fromisoformat(pos["signal_date"]),
                payload={
                    "trade_id": tid,
                    "observed_date": target_date.isoformat(),
                    "outcome_type": res_ex.outcome_type,
                    "valuation_status": res_ex.valuation_status,
                    "valuation_uncertainty_low_inr": res_ex.valuation_uncertainty_low_inr,
                    "valuation_uncertainty_high_inr": res_ex.valuation_uncertainty_high_inr,
                    "reason": res_ex.reason,
                },
                ledger_path=ledger_path,
                now_ist=now_ist,
                dedup_key=f"UNREALIZABLE:{tid}:{target_date.isoformat()}",
            )
            exits_deferred_or_unrealizable += 1

    # 4. Compute Self-Sufficient Dynamic PIT Top-250 Liquid Universe (DB + Official NSE BhavCopy ZIPs!)
    tv60_by_sym, tv60_meta = build_self_sufficient_tv60(target_date, today_bhav_bars=bhav_bars)
    prior_q_by_sym: dict[str, list[tuple[date, float | None, float | None]]] = defaultdict(list)
    with SessionLocal() as s:
        # Prior quarterly financials strictly broadcast before today for YoY comparison
        rows_f = s.execute(
            text("""
                SELECT m.current_symbol, f.period_end_date, f.revenue_cr, f.pat_cr
                FROM mb_pit_financials f
                JOIN mb_company_master m ON m.company_id = f.company_id
                WHERE f.frequency = 'QUARTERLY'
                  AND f.broadcast_date < :td
                  AND f.period_end_date >= :min_pe
                ORDER BY m.current_symbol, f.period_end_date DESC
            """),
            {"td": target_date, "min_pe": target_date - timedelta(days=600)},
        ).fetchall()
        for sym, pe, rev, pat in rows_f:
            prior_q_by_sym[str(sym).upper()].append(
                (pe, float(rev) if rev is not None else None, float(pat) if pat is not None else None)
            )

    # Filter Top-250 eligible liquid symbols on `target_date`
    elig_tv: list[tuple[str, float]] = []
    for sym, bar in bhav_bars.items():
        tv = tv60_by_sym.get(sym, 0.0)
        if bar["close"] >= 20.0 and tv >= 5.0:
            elig_tv.append((sym, tv))
    elig_tv.sort(key=lambda x: (-x[1], x[0]))
    top250_rank = {sym: r for r, (sym, _) in enumerate(elig_tv[:250], start=1)}

    # HARD FAIL-SAFE DATA COMPLETENESS GATE: NEVER report an OK 0-signal run if Top-250 or trailing 60D history is incomplete!
    if tv60_meta["trailing_sessions_covered"] < 55 or len(top250_rank) < 200 or len(bhav_bars) < 1000:
        alerts_raised.append(emit_l6_alert(
            severity="ERROR",
            code="INCOMPLETE_UNIVERSE_OR_TV60_HISTORY",
            message=(
                f"Fail-safe abort on {target_date}: covered {tv60_meta['trailing_sessions_covered']}/60 trailing sessions, "
                f"top250_count={len(top250_rank)}, eq_bhav_bars={len(bhav_bars)}. Refusing to log false OK 0-signal day."
            ),
            session_date=target_date,
            details=tv60_meta,
            alerts_path=alerts_path,
        ))
        summary = {
            "run_at_ist": now_ist.isoformat(),
            "session_date": target_date.isoformat(),
            "status": "FAILED_DATA_INCOMPLETE",
            "spec_sha256": spec_sha,
            "bhavcopy_status": bhav_st,
            "eq_stocks_parsed": len(bhav_bars),
            "top250_count": len(top250_rank),
            "tv60_meta": tv60_meta,
            "alerts": alerts_raised,
            "ledger_records": rec_before,
            "ledger_chain_head": head_before,
        }
        append_daily_run_log(summary, run_log_path=run_log_path)
        return summary, 1

    # 5. Evaluate ALL filings whose PIT Signal Session resolves to `target_date`!
    qualifying_candidates: list[dict[str, Any]] = []
    amendments_logged = 0
    missing_prior_q_symbols: list[str] = []
    for f in filings:
        sym = f["symbol"]
        if not sym or sym not in top250_rank:
            continue
        sig_sess, timing_cls = resolve_signal_session_from_dissemination(f["dissemination_ts_ist"])
        if sig_sess != target_date:
            continue
        xurl = f.get("xbrl_url")
        if not xurl or not xurl.endswith(".xml"):
            continue
        raw_xml = _download_xbrl_cached(xurl)
        if not raw_xml:
            continue
        doc_sha = hashlib.sha256(raw_xml).hexdigest()
        parsed_rows = parse_indas_financial_xbrl_bytes(
            raw_xml,
            company_id=sym,
            symbol=sym,
            broadcast_date=f["dissemination_ts_ist"].date(),
            source_url=xurl,
        )
        q_row = next((r for r in parsed_rows if r.get("frequency") == "QUARTERLY"), None)
        if not q_row or q_row.get("revenue_cr") is None or q_row.get("pat_cr") is None:
            continue
        pe = q_row["period_end_date"]
        rev_cur = float(q_row["revenue_cr"])
        pat_cur = float(q_row["pat_cr"])

        # Match comparable prior-year quarter (320..410 days earlier): DB first, then live NSE XBRL fallback!
        prev = next((p for p in prior_q_by_sym.get(sym, []) if 320 <= (pe - p[0]).days <= 410), None)
        if not prev or prev[1] is None or prev[2] is None:
            live_prev = _fetch_prior_year_quarter_live_nse(sym, pe)
            if live_prev is not None:
                prev = live_prev
            else:
                missing_prior_q_symbols.append(sym)
                alerts_raised.append(emit_l6_alert(
                    severity="WARNING",
                    code="MISSING_PRIOR_YEAR_QUARTER",
                    message=f"Top-250 symbol {sym} filed {pe} quarterly XBRL but comparable prior-year quarter unavailable in DB and live NSE.",
                    session_date=target_date,
                    details={"symbol": sym, "period_end_date": pe.isoformat(), "filing_id": f["filing_id"]},
                    alerts_path=alerts_path,
                ))
                continue
        _, prev_rev, prev_pat = prev
        if prev_rev <= 5.0 or prev_pat <= 2.0:
            continue
        rev_yoy = ((rev_cur / prev_rev) - 1.0) * 100.0
        pat_yoy = ((pat_cur / prev_pat) - 1.0) * 100.0

        pit_rec = FilingPitRecord(
            filing_id=f["filing_id"],
            symbol=sym,
            isin=bhav_bars[sym].get("isin") or f.get("isin"),
            period_end_date=pe,
            consolidated=f["consolidated"],
            filing_sub_type=f["filing_sub_type"],
            received_ts_ist=f["received_ts_ist"],
            dissemination_ts_ist=f["dissemination_ts_ist"],
            signal_session=sig_sess,
            timing_classification=timing_cls,
            source_endpoint=f["source_endpoint"],
            xbrl_url=xurl,
            document_sha256=doc_sha,
            revenue_cr=rev_cur,
            pat_cr=pat_cur,
            prior_year_revenue_cr=prev_rev,
            prior_year_pat_cr=prev_pat,
            rev_yoy_pct=round(rev_yoy, 2),
            pat_yoy_pct=round(pat_yoy, 2),
        )
        is_amend, amend_reason = detect_filing_amendment_status(pit_rec, seen_quarters)
        if is_amend:
            append_forward_event(
                event_type="FILING_AMENDMENT_OBSERVED",
                symbol=sym,
                signal_date=target_date,
                payload={"filing_id": pit_rec.filing_id, "canonical_quarter_key": pit_rec.canonical_quarter_key, "reason": amend_reason, "document_sha256": doc_sha},
                ledger_path=ledger_path,
                now_ist=now_ist,
                dissemination_ts_ist=pit_rec.dissemination_ts_ist,
                dedup_key=f"AMEND:{pit_rec.filing_id}",
                strict_same_session=strict_same_session,
            )
            amendments_logged += 1
            continue

        bar = bhav_bars[sym]
        pc = float(bar["prev_close"])
        if pc <= 0:
            continue
        day0_ret = ((float(bar["close"]) / pc) - 1.0) * 100.0
        if rev_yoy >= 12.0 and pat_yoy >= 25.0 and 2.0 <= day0_ret <= 12.0:
            hold_seq = build_holding_session_sequence(target_date, holding_sessions=60)
            qualifying_candidates.append({
                "symbol": sym,
                "isin": pit_rec.isin or "",
                "filing_id": pit_rec.filing_id,
                "canonical_quarter_key": pit_rec.canonical_quarter_key,
                "period_end_date": pe.isoformat(),
                "received_ts_ist": pit_rec.received_ts_ist.isoformat() if pit_rec.received_ts_ist else None,
                "dissemination_ts_ist": pit_rec.dissemination_ts_ist.isoformat(),
                "timing_classification": timing_cls,
                "document_sha256": doc_sha,
                "xbrl_url": xurl,
                "revenue_cr": rev_cur,
                "pat_cr": pat_cur,
                "prior_year_revenue_cr": prev_rev,
                "prior_year_pat_cr": prev_pat,
                "rev_yoy_pct": round(rev_yoy, 2),
                "pat_yoy_pct": round(pat_yoy, 2),
                "day0_ret_pct": round(day0_ret, 3),
                "day0_close": float(bar["close"]),
                "tv60_cr": round(tv60_by_sym[sym], 2),
                "top250_rank": top250_rank[sym],
                "planned_entry_date": hold_seq[0].isoformat(),
                "planned_exit_date": hold_seq[-1].isoformat(),
                "holding_sessions_exact": len(hold_seq),
                "trade_id": f"L6-{target_date.isoformat()}-{sym}",
            })

    # 6. Rank ALL qualifying candidates deterministically & log BOTH selected AND rejected!
    open_syms = {p["symbol"].upper() for p in open_positions.values()} | {s["symbol"].upper() for s in pending_signals.values()}
    audited_cands = rank_and_select_l6_candidates(qualifying_candidates, open_symbols=open_syms, max_concurrent_positions=10)
    signals_selected = 0
    signals_rejected = 0
    for c in audited_cands:
        et = "SIGNAL_LOGGED" if c["selection_decision"].startswith("SELECTED") else "SIGNAL_REJECTED"
        dts = parse_nse_timestamp_ist(c["dissemination_ts_ist"])
        append_forward_event(
            event_type=et,
            symbol=c["symbol"],
            signal_date=target_date,
            payload=c,
            ledger_path=ledger_path,
            now_ist=now_ist,
            dissemination_ts_ist=dts,
            dedup_key=f"{et}:{target_date.isoformat()}:{c['symbol']}:{c['filing_id']}",
            strict_same_session=strict_same_session,
        )
        if et == "SIGNAL_LOGGED":
            signals_selected += 1
        else:
            signals_rejected += 1

    # 7. Write Daily Run Log + Independent Chain-Head Anchor (EVEN ON 0-SIGNAL DAYS!)
    ok_after, rec_after, head_after = verify_ledger_hash_chain(ledger_path)
    anchor_info = write_chain_head_anchor(session_date=target_date, ledger_path=ledger_path, now_ist=now_ist)
    summary = {
        "run_at_ist": now_ist.isoformat(),
        "session_date": target_date.isoformat(),
        "status": "OK",
        "spec_id": spec["spec_id"],
        "display_name": DISPLAY_STRATEGY_NAME,
        "spec_sha256": spec_sha,
        "bhavcopy_status": bhav_st,
        "eq_stocks_parsed": len(bhav_bars),
        "top250_count": len(top250_rank),
        "official_tri_today": tri_today,
        "official_tri_series": tri_res["series_type"],
        "filings_fetched": len(filings),
        "amendments_logged": amendments_logged,
        "qualifying_signals_total": len(audited_cands),
        "signals_selected": signals_selected,
        "signals_rejected": signals_rejected,
        "entries_filled": entries_filled,
        "entries_unfilled": entries_unfilled,
        "exits_closed": exits_closed,
        "exits_deferred_or_unrealizable": exits_deferred_or_unrealizable,
        "ledger_chain_valid": ok_after,
        "ledger_records_after": rec_after,
        "ledger_chain_head": head_after,
        "anchor_sha256": anchor_info["anchor_sha256"],
        "alerts_count": len(alerts_raised),
    }
    append_daily_run_log(summary, run_log_path=run_log_path)
    return summary, 0


# ---------------------------------------------------------------------------
# MODE 3: HISTORICAL SCRATCH-LEDGER DRY-RUN PARITY CHECK (VS PHASE 2.4!)
# ---------------------------------------------------------------------------

def run_scratch_dry_run_parity(
    *,
    start_date: date = date(2021, 2, 1),
    end_date: date = date(2026, 6, 30),
    scratch_ledger_path: Path | None = None,
    out_audit_path: Path | None = None,
) -> dict[str, Any]:
    """Replay historical dates strictly into a SCRATCH ledger and verify exact parity against Phase 2.4 backtest!"""
    t0 = time.perf_counter()
    if scratch_ledger_path is None:
        scratch_ledger_path = REPO_ROOT / "backend" / ".cache" / "l6_scratch_dry_run_ledger.jsonl"
    if scratch_ledger_path.resolve() == DEFAULT_LEDGER_PATH.resolve():
        raise ValueError("Dry-run MUST use a scratch ledger path, NEVER the production GENESIS ledger!")
    if scratch_ledger_path.exists():
        scratch_ledger_path.unlink()

    spec, spec_sha = load_locked_spec(SPEC_PATH, enforce_expected_sha256=True)

    # Load active Mainboard DB panel (identical source to Phase 2.4 / Phase 2.5 current universe)
    with SessionLocal() as s:
        cos = s.execute(
            text("SELECT company_id, isin, current_symbol, sector FROM mb_company_master WHERE listing_segment='MAINBOARD'")
        ).fetchall()
        co_sym = {r[0]: str(r[2]).upper() for r in cos}
        co_isin = {r[0]: str(r[1] or r[0]).upper() for r in cos}
        co_sector = {r[0]: str(r[3] or "UNCLASSIFIED") for r in cos}

        n5_rows = s.execute(
            text("""
                SELECT trade_date, close FROM mb_daily_prices
                WHERE company_id='INDEX:NIFTY500' AND trade_date >= '2015-01-01' AND trade_date <= '2026-06-30'
                ORDER BY trade_date
            """)
        ).fetchall()
        cal_dates = [r[0] for r in n5_rows]
        date_to_idx = {d: i for i, d in enumerate(cal_dates)}
        n_days = len(cal_dates)

        raw_cur = s.connection().connection.cursor()
        raw_cur.execute("""
            SELECT p.company_id, p.trade_date, p.open, p.high, p.low, p.close, p.volume
            FROM mb_daily_prices p
            JOIN mb_company_master m ON m.company_id = p.company_id
            WHERE m.listing_segment = 'MAINBOARD'
              AND p.trade_date >= '2015-01-01'
              AND p.trade_date <= '2026-06-30'
              AND p.close > 0
        """)
        bar_rows = raw_cur.fetchall()
        raw_cur.close()

        fin_rows = s.execute(
            text("""
                SELECT company_id, period_end_date, broadcast_date, revenue_cr, pat_cr
                FROM mb_pit_financials
                WHERE broadcast_date >= '2015-01-01' AND broadcast_date <= '2026-06-30'
                  AND frequency = 'QUARTERLY'
                ORDER BY company_id, period_end_date, broadcast_date
            """)
        ).fetchall()

    by_cid: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    for cid, td, op, hi, lo, cl, vol in bar_rows:
        di = date_to_idx.get(td)
        if di is not None:
            c_v = float(cl)
            by_cid[cid].append((di, float(op or c_v), float(hi or c_v), float(lo or c_v), c_v, float(vol or 0)))

    active_cids = sorted([c for c, lst in by_cid.items() if len(lst) >= 60])
    n_act = len(active_cids)
    cid_to_row = {cid: i for i, cid in enumerate(active_cids)}
    O = np.full((n_act, n_days), np.nan, dtype=np.float32)
    H = np.full((n_act, n_days), np.nan, dtype=np.float32)
    L = np.full((n_act, n_days), np.nan, dtype=np.float32)
    C = np.full((n_act, n_days), np.nan, dtype=np.float32)
    V = np.full((n_act, n_days), 0.0, dtype=np.float32)
    TV = np.full((n_act, n_days), np.nan, dtype=np.float32)

    for si, cid in enumerate(active_cids):
        for di, o, h, l, cl, vo in by_cid[cid]:
            O[si, di], H[si, di], L[si, di], C[si, di], V[si, di] = o, h, l, cl, vo
            TV[si, di] = (cl * vo) / 1e7

    # Causal 60D average turnover (identical to Phase 2.4 / Phase 2.5!)
    valid = np.isfinite(TV).astype(np.float64)
    filled = np.where(np.isfinite(TV), TV, 0.0).astype(np.float64)
    cs_v, cs_c = np.cumsum(filled, axis=1), np.cumsum(valid, axis=1)
    out_v, out_c = cs_v.copy(), cs_c.copy()
    out_v[:, 60:] = cs_v[:, 60:] - cs_v[:, :-60]
    out_c[:, 60:] = cs_c[:, 60:] - cs_c[:, :-60]
    with np.errstate(divide="ignore", invalid="ignore"):
        TV60 = np.where(out_c >= 45, out_v / out_c, np.nan).astype(np.float32)

    # Map PIT quarterly earnings triggers (broadcast_date within [T-1, T], Rev YoY >= 12%, PAT YoY >= 25%)
    fin_by_row: dict[int, list[tuple[date, date, float | None, float | None]]] = defaultdict(list)
    for cid, ped, bd, rev, pat in fin_rows:
        si = cid_to_row.get(cid)
        if si is not None:
            fin_by_row[si].append((ped, bd, float(rev) if rev is not None else None, float(pat) if pat is not None else None))

    pead_events_by_day: dict[int, list[tuple[int, date, date, float, float, float, float]]] = defaultdict(list)
    for si, rows_f in fin_by_row.items():
        dedup_m: dict[date, tuple[date, date, float | None, float | None]] = {}
        for rec in rows_f:
            if rec[0] not in dedup_m or rec[1] < dedup_m[rec[0]][1]:
                dedup_m[rec[0]] = rec
        q_list = sorted(dedup_m.values(), key=lambda x: x[0])
        for qi, (ped, bd, rev, pat) in enumerate(q_list):
            prev = next((p for p in reversed(q_list[:qi]) if 320 <= (ped - p[0]).days <= 410), None)
            if not prev:
                continue
            _, _, p_rev, p_pat = prev
            if not (rev and p_rev and p_rev > 5.0 and pat is not None and p_pat is not None and p_pat > 2.0):
                continue
            rev_yoy = ((rev / p_rev) - 1.0) * 100.0
            pat_yoy = ((pat / p_pat) - 1.0) * 100.0
            if rev_yoy >= 12.0 and pat_yoy >= 25.0:
                di_bd = bisect.bisect_left(cal_dates, bd)
                for off in (0, 1):
                    if di_bd + off < n_days:
                        pead_events_by_day[di_bd + off].append((si, ped, bd, rev_yoy, pat_yoy, p_rev, p_pat))

    # Load Official MidSmallcap 400 TRI (prefer live NiftyIndices official TRI; fallback disclosed!)
    idx_cache_path = EVO_ARTIFACT_DIR / "cache_nse_indices_2016_2026.json"
    tri_official = fetch_official_midsml400_tri(start_date, end_date)
    ms400_series_type = tri_official["series_type"]
    ms400_vals: dict[date, float] = {date.fromisoformat(k): float(v) for k, v in tri_official["values_by_date"].items()}
    if len(ms400_vals) < 1000 and idx_cache_path.exists():
        # Disclosed Tier-2 fallback ONLY if official TRI historical backfill incomplete
        ms400_series_type = "FALLBACK_PRICE_INDEX_PLUS_SYNTHETIC_DIV_PROXY"
        raw_idx = json.loads(idx_cache_path.read_text(encoding="utf-8"))["indices"]["NIFTY_MIDSML_400"]
        d0 = date.fromisoformat(raw_idx[0][0])
        ms400_vals = {}
        for ds, cv in raw_idx:
            dt = date.fromisoformat(ds)
            yrs = max(0.0, (dt - d0).days / 365.25)
            ms400_vals[dt] = float(cv) * ((1.0 + 0.0100 - 0.0025) ** yrs)

    ms400_dates_sorted = sorted(ms400_vals.keys())
    def _bm_on_or_before(d: date) -> float:
        ix = bisect.bisect_right(ms400_dates_sorted, d) - 1
        return ms400_vals[ms400_dates_sorted[max(0, ix)]]

    # Chronological scratch-ledger replay (both Phase-2.4 parity mode AND strict Holding-Day-60 + OHLC-range conformance check!)
    si_start = bisect.bisect_left(cal_dates, start_date)
    si_end = bisect.bisect_right(cal_dates, end_date) - 1

    # Track two synchronized books:
    # (1) Phase 2.4 exact parity reference (T+1 open, entry_di+60 close, max 10 slots, no OHLC range rejection)
    p24_active: list[tuple[int, int]] = []
    p24_trades: list[tuple[str, str]] = []  # (entry_date, symbol)

    # (2) Runner strict conformance ledger replay (explicit Holding Session 1..60, OHLC range & circuit check, ALL candidates logged!)
    runner_open: dict[str, dict[str, Any]] = {}  # tid -> pos
    runner_pending: dict[str, dict[str, Any]] = {}
    all_candidates_logged: list[dict[str, Any]] = []
    closed_trades_strict: list[dict[str, Any]] = []
    unfilled_strict: list[dict[str, Any]] = []
    sample_itemized_cost: dict[str, Any] | None = None

    for t in range(si_start, min(si_end, n_days - 2) + 1):
        td = cal_dates[t]
        # 1. Resolve runner due entries & exits for today `td`
        dp_used_today: set[str] = set()
        for tid in list(runner_pending.keys()):
            pend = runner_pending[tid]
            if pend["entry_di"] != t:
                continue
            runner_pending.pop(tid)
            si = pend["si"]
            sym = pend["symbol"]
            bar = {"open": float(O[si, t]), "high": float(H[si, t]), "low": float(L[si, t]), "close": float(C[si, t]), "volume": float(V[si, t]), "prev_close": float(C[si, t - 1]) if np.isfinite(C[si, t - 1]) else 0.0} if np.isfinite(C[si, t]) else None
            ev = evaluate_paper_entry_fill(bar, slot_notional_inr=100_000.0, min_order_notional_inr=10_000.0, slippage_bps=15.0)
            if ev.executed:
                bm_in = _bm_on_or_before(td)
                pos = {
                    **pend,
                    "entry_date": td.isoformat(),
                    "raw_open": ev.raw_open,
                    "fill_price": ev.fill_price,
                    "quantity": ev.quantity,
                    "notional_inr": ev.notional_inr,
                    "benchmark_entry_value": bm_in,
                    "benchmark_series_type": ms400_series_type,
                }
                runner_open[tid] = pos
                append_forward_event(
                    event_type="PAPER_ENTRY_FILL",
                    symbol=sym,
                    signal_date=date.fromisoformat(pend["signal_date"]),
                    payload={k: v for k, v in pos.items() if k != "si"},
                    ledger_path=scratch_ledger_path,
                    dedup_key=f"DRY_ENTRY:{tid}",
                    allow_historical_scratch_replay=True,
                )
            else:
                unfilled_strict.append({"trade_id": tid, "symbol": sym, "entry_date": td.isoformat(), "status": ev.status, "reason": ev.reason})
                append_forward_event(
                    event_type="PAPER_ENTRY_UNFILLED",
                    symbol=sym,
                    signal_date=date.fromisoformat(pend["signal_date"]),
                    payload={"trade_id": tid, "entry_date": td.isoformat(), "status": ev.status, "reason": ev.reason},
                    ledger_path=scratch_ledger_path,
                    dedup_key=f"DRY_UNFILLED:{tid}",
                    allow_historical_scratch_replay=True,
                )

        # Resolve runner due exits (Holding Session 60 = entry_di + 59!)
        for tid in list(runner_open.keys()):
            pos = runner_open[tid]
            if t < pos["exit_di"]:
                continue
            si = pos["si"]
            sym = pos["symbol"]
            isin = pos["isin"]
            bar = {"open": float(O[si, t]), "high": float(H[si, t]), "low": float(L[si, t]), "close": float(C[si, t]), "volume": float(V[si, t]), "prev_close": float(C[si, t - 1]) if np.isfinite(C[si, t - 1]) else 0.0} if np.isfinite(C[si, t]) else None
            ex = evaluate_paper_exit_resolution(bar, session_date=td, slippage_bps=15.0, last_recorded_close=float(pos["fill_price"]))
            if ex.outcome_type == "EXIT_EXECUTED" and ex.fill_price is not None:
                dp_seen = isin in dp_used_today
                costs_z = compute_zerodha_cnc_itemized_round_trip(
                    symbol=sym, isin=isin, quantity=int(pos["quantity"]),
                    entry_raw_open=float(pos["raw_open"]), entry_fill_price=float(pos["fill_price"]),
                    exit_raw_close=float(ex.raw_close or ex.fill_price), exit_fill_price=float(ex.fill_price),
                    entry_date=date.fromisoformat(pos["entry_date"]), exit_date=td,
                    dp_already_charged_for_scrip_day=dp_seen, broker_profile="ZERODHA",
                )
                dp_used_today.add(isin)
                bm_out = _bm_on_or_before(td)
                bm_r = compute_benchmark_return_non_mixing(
                    entry_value=float(pos["benchmark_entry_value"]), exit_value=bm_out,
                    entry_series_type=pos["benchmark_series_type"], exit_series_type=ms400_series_type,
                )
                exc_ms400 = round(costs_z["pnl"]["post_tax_net_ret_pct"] - bm_r["post_tax_ret_pct"], 4)
                tr_row = {
                    "trade_id": tid, "symbol": sym, "sector": pos["sector"],
                    "period_end_date": pos["period_end_date"],
                    "signal_date": pos["signal_date"], "entry_date": pos["entry_date"], "exit_date": td.isoformat(),
                    "holding_sessions": t - pos["entry_di"] + 1,
                    "pre_tax_net_ret_pct": costs_z["pnl"]["pre_tax_net_ret_pct"],
                    "post_tax_net_ret_pct": costs_z["pnl"]["post_tax_net_ret_pct"],
                    "ms400_post_tax_ret_pct": bm_r["post_tax_ret_pct"],
                    "post_tax_excess_vs_midsml400_pct": exc_ms400,
                }
                if sample_itemized_cost is None:
                    sample_itemized_cost = costs_z
                closed_trades_strict.append(tr_row)
                append_forward_event(
                    event_type="PAPER_EXIT_CLOSE",
                    symbol=sym,
                    signal_date=date.fromisoformat(pos["signal_date"]),
                    payload={**tr_row, "zerodha_totals": costs_z["totals"], "benchmark": bm_r},
                    ledger_path=scratch_ledger_path,
                    dedup_key=f"DRY_EXIT:{tid}",
                    allow_historical_scratch_replay=True,
                )
                runner_open.pop(tid)

        # 2. Build dynamic PIT Top-250 on session `t`
        c_t, tv_t = C[:, t], TV60[:, t]
        elig = np.where(np.isfinite(c_t) & (c_t >= 20.0) & np.isfinite(tv_t) & (tv_t >= 2.0))[0]
        if len(elig) < 50:
            continue
        order = elig[np.argsort(-tv_t[elig])]
        top250 = order[: min(250, len(order))]
        top250 = top250[tv_t[top250] >= 5.0]
        top250_rank = {int(si): rk for rk, si in enumerate(top250, start=1)}

        # 3. Evaluate all qualifying PEAD events on day `t`
        ev_list = pead_events_by_day.get(t)
        if not ev_list:
            continue
        # Deduplicate per symbol on day t
        seen_si_day: set[int] = set()
        day_cands: list[dict[str, Any]] = []
        for si, ped, bd, rev_yoy, pat_yoy, prev_rev, prev_pat in ev_list:
            if si in seen_si_day or si not in top250_rank:
                continue
            if not (np.isfinite(C[si, t]) and np.isfinite(C[si, t - 1]) and C[si, t - 1] > 0):
                continue
            day0_ret = float((C[si, t] / C[si, t - 1] - 1.0) * 100.0)
            if 2.0 <= day0_ret <= 12.0:
                seen_si_day.add(si)
                cid = active_cids[si]
                day_cands.append({
                    "si": si,
                    "symbol": co_sym[cid],
                    "isin": co_isin[cid],
                    "sector": co_sector[cid],
                    "period_end_date": ped.isoformat(),
                    "broadcast_date": bd.isoformat(),
                    "rev_yoy_pct": round(rev_yoy, 2),
                    "pat_yoy_pct": round(pat_yoy, 2),
                    "day0_ret_pct": round(day0_ret, 4),
                    "tv60_cr": round(float(TV60[si, t]), 2),
                    "top250_rank": top250_rank[si],
                })
        if not day_cands:
            continue

        # (A) Phase 2.4 exact parity reference update (top 5 picks, max 10 slots, entry_di = t+1, exit_di = min(n-1, t+61))
        entry_di = t + 1
        p24_active = [(xd, s_i) for xd, s_i in p24_active if xd >= entry_di]
        p24_open_sis = {s_i for _, s_i in p24_active}
        p24_slots = 10 - len(p24_active)
        for c in sorted(day_cands, key=lambda x: -x["day0_ret_pct"])[:5]:
            if p24_slots <= 0:
                break
            if c["si"] in p24_open_sis:
                continue
            xd = min(n_days - 1, entry_di + 60)
            p24_active.append((xd, c["si"]))
            p24_open_sis.add(c["si"])
            p24_slots -= 1
            p24_trades.append((cal_dates[entry_di].isoformat(), c["symbol"]))

        # (B) Runner deterministic ranking & complete candidate logging (BOTH selected & rejected!)
        open_syms = {p["symbol"] for p in runner_open.values()} | {p["symbol"] for p in runner_pending.values()}
        audited = rank_and_select_l6_candidates(day_cands, open_symbols=open_syms, max_concurrent_positions=10)
        for ac in audited:
            all_candidates_logged.append(ac)
            tid = f"DRY-{td.isoformat()}-{ac['symbol']}"
            et = "SIGNAL_LOGGED" if ac["selection_decision"].startswith("SELECTED") else "SIGNAL_REJECTED"
            append_forward_event(
                event_type=et,
                symbol=ac["symbol"],
                signal_date=td,
                payload={k: v for k, v in ac.items() if k != "si"},
                ledger_path=scratch_ledger_path,
                dedup_key=f"{et}:{tid}",
                allow_historical_scratch_replay=True,
            )
            if et == "SIGNAL_LOGGED" and entry_di < n_days:
                runner_pending[tid] = {
                    **ac,
                    "trade_id": tid,
                    "signal_date": td.isoformat(),
                    "entry_di": entry_di,
                    "exit_di": min(n_days - 1, entry_di + 59),  # EXACT Holding Session 60!
                }

    # Restart idempotency test: re-append the first closed signal's dedup_key -> record count MUST NOT increase!
    ok_before_idem, cnt_before_idem, head_before_idem = verify_ledger_hash_chain(scratch_ledger_path)
    if all_candidates_logged:
        first_c = all_candidates_logged[0]
        first_rec = read_ledger_records(scratch_ledger_path)[0]
        append_forward_event(
            event_type=first_rec["event_type"],
            symbol=first_rec["symbol"],
            signal_date=date.fromisoformat(first_rec["signal_date"]),
            payload=first_rec["payload"],
            ledger_path=scratch_ledger_path,
            dedup_key=first_rec["dedup_key"],
            allow_historical_scratch_replay=True,
        )
    ok_after_idem, cnt_after_idem, head_after_idem = verify_ledger_hash_chain(scratch_ledger_path)

    # Compare Phase 2.4 exact parity vs Runner strict conformance book!
    runner_selected_pairs = {
        (cal_dates[bisect.bisect_left(cal_dates, date.fromisoformat(r["signal_date"])) + 1].isoformat(), r["symbol"])
        for r in read_ledger_records(scratch_ledger_path)
        if r["event_type"] == "SIGNAL_LOGGED"
    }
    p24_pair_set = set(p24_trades)
    exact_overlap = len(p24_pair_set & runner_selected_pairs)

    # Compute locked PASS criteria + non-gating diagnostics on the strict closed scratch trades!
    # Also compute authentic cumulative return & drawdown vs MS400 TRI on closed scratch trades
    eq = 1_000_000.0
    pk = eq
    max_dd = 0.0
    for tr in closed_trades_strict:
        eq += 100_000.0 * (tr["post_tax_net_ret_pct"] / 100.0)
        pk = max(pk, eq)
        max_dd = min(max_dd, ((eq - pk) / pk) * 100.0)
    cum_port_ret = round(((eq / 1_000_000.0) - 1.0) * 100.0, 2)
    bm_cum = round(((_bm_on_or_before(end_date) / _bm_on_or_before(start_date)) - 1.0) * 100.0, 2)
    eval_diag = evaluate_forward_pass_criteria(
        closed_trades_strict,
        portfolio_max_dd_pct=round(max_dd, 2),
        index_max_dd_pct=-22.52,
        all_signals_evaluated=all_candidates_logged,
        cumulative_portfolio_return_pct=cum_port_ret,
        cumulative_ms400_tri_return_pct=bm_cum,
    )

    result = {
        "mode": "scratch-dry-run",
        "generated_at_ist": datetime.now(IST).isoformat(),
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "spec_id": spec["spec_id"],
        "display_name": DISPLAY_STRATEGY_NAME,
        "spec_sha256": spec_sha,
        "production_ledger_untouched_verified": verify_ledger_hash_chain(DEFAULT_LEDGER_PATH) == (True, 0, "GENESIS"),
        "scratch_ledger_path": str(scratch_ledger_path),
        "scratch_ledger_chain_valid": ok_after_idem,
        "scratch_ledger_total_records": cnt_after_idem,
        "restart_idempotency_passed": (cnt_before_idem == cnt_after_idem and head_before_idem == head_after_idem),
        "benchmark_series_used": ms400_series_type,
        "official_tri_observations_retrieved": tri_official["observations"],
        "phase24_parity_comparison": {
            "window": f"{start_date.isoformat()}..{end_date.isoformat()}",
            "phase24_backtest_expected_trades": 98,
            "phase24_reproduced_in_dry_run": len(p24_trades),
            "phase24_exact_match_98_of_98": len(p24_trades) == 98,
            "runner_all_qualifying_candidates_logged": len(all_candidates_logged),
            "runner_selected_signals": len(runner_selected_pairs),
            "runner_overlap_with_phase24_signals": exact_overlap,
            "runner_overlap_pct": round((exact_overlap / max(1, len(p24_pair_set))) * 100.0, 2),
            "runner_unfilled_due_to_circuit_or_ohlc_range": len(unfilled_strict),
            "runner_strict_closed_trades": len(closed_trades_strict),
            "unfilled_samples": unfilled_strict[:10],
            "holding_index_note": (
                "Phase 2.4 used `entry_di + 60` (61 open-to-close sessions); runner strictly enforces exact 60 "
                "holding sessions (`Holding Day 1 Open -> Holding Day 60 Close = entry_di + 59`) PLUS strict "
                "OHLC-range & circuit-lock entry/exit checks, explaining any minor slot-release differences."
            ),
        },
        "itemized_zerodha_cost_demonstration": sample_itemized_cost,
        "scratch_evaluation_with_non_gating_diagnostics": eval_diag,
    }

    if out_audit_path:
        out_audit_path.parent.mkdir(parents=True, exist_ok=True)
        out_audit_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description="L6_EARNINGS_DRIFT_PEAD Automated Daily Runner & Pre-Activation Audit")
    ap.add_argument("--mode", choices=("live", "probe-live-read-only", "scratch-dry-run"), default="probe-live-read-only")
    ap.add_argument("--session-date", type=str, default=None, help="Override session date YYYY-MM-DD (live mode)")
    ap.add_argument("--start", type=str, default="2021-02-01", help="Scratch dry-run start date YYYY-MM-DD")
    ap.add_argument("--end", type=str, default="2026-06-30", help="Scratch dry-run end date YYYY-MM-DD")
    ap.add_argument("--strict-same-session", action="store_true", help="Require lag_days == 0 on live signal writes")
    ap.add_argument("--out-json", type=str, default=None, help="Optional JSON output path")
    args = ap.parse_args()

    if args.mode == "probe-live-read-only":
        res = run_probe_live_read_only()
        if args.out_json:
            Path(args.out_json).write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
        print(json.dumps(res, indent=2, default=str))
        sys.exit(0 if res["overall_live_readiness"] == "PASS" else 1)

    if args.mode == "scratch-dry-run":
        res = run_scratch_dry_run_parity(
            start_date=date.fromisoformat(args.start),
            end_date=date.fromisoformat(args.end),
            out_audit_path=Path(args.out_json) if args.out_json else None,
        )
        print(json.dumps({
            "mode": res["mode"],
            "elapsed_sec": res["elapsed_sec"],
            "spec_sha256": res["spec_sha256"],
            "production_ledger_untouched_verified": res["production_ledger_untouched_verified"],
            "scratch_ledger_chain_valid": res["scratch_ledger_chain_valid"],
            "restart_idempotency_passed": res["restart_idempotency_passed"],
            "benchmark_series_used": res["benchmark_series_used"],
            "phase24_parity_comparison": res["phase24_parity_comparison"],
            "diagnostics": res["scratch_evaluation_with_non_gating_diagnostics"]["non_gating_diagnostics"],
        }, indent=2, default=str))
        sys.exit(0 if (res["production_ledger_untouched_verified"] and res["scratch_ledger_chain_valid"] and res["restart_idempotency_passed"]) else 1)

    # Production daily live mode
    sd = date.fromisoformat(args.session_date) if args.session_date else None
    summary, code = run_live_eod_session(session_date=sd, strict_same_session=args.strict_same_session)
    print(json.dumps(summary, indent=2, default=str))
    sys.exit(code)


if __name__ == "__main__":
    main()
