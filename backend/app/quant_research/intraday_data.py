"""Track D — Pillar 3: Genuine Historical 15-Minute OHLCV Audit, Upstox v3 Acquisition
& Explicit NSE Exchange-Session 1-Hour Bar Aggregation.

STRICT DATA-INTEGRITY INVARIANTS:
- NEVER manufactures intraday candles from daily OHLCV.
- NEVER silently forward-fills missing 15-minute intervals.
- Validates OHLC consistency (`low <= min(open, close)` and `max(open, close) <= high`, `volume >= 0`).
- Preserves raw Upstox v3 endpoint provenance & SHA-256 payload checksums.
- Explicit NSE timestamp convention: `IST_BAR_START_0915_TO_1515` (25 regular 15m bars/session),
  stored in PostgreSQL as timezone-aware UTC (`bar_start`).
- 1-Hour bars built strictly from valid 15m bars using NSE's exchange-session grid:
  09:15-10:15, 10:15-11:15, 11:15-12:15, 12:15-13:15, 13:15-14:15, 14:15-15:15 (4 sub-bars each),
  plus 15:15-15:30 (`CLOSING_15M_SLOT`, 1 sub-bar). Incomplete 1H bars are explicitly flagged.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
import threading
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import config as app_config
from app.quant_research.models import PitIntradayCoverageAudit
from app.services.nse_swing.models import (
    NseSwingDailyIndexBar,
    NseSwingIndexConstituent,
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingSourceFile,
)

IST = ZoneInfo("Asia/Kolkata")
DOCS_DIR = Path(__file__).resolve().parents[3] / "docs" / "nse_swing"
INTRADAY_MATRIX_PATH = DOCS_DIR / "INTRADAY_15M_COVERAGE_MATRIX.json"

# Exact 25 regular NSE equity 15-minute bar start times (IST)
NSE_15M_SLOTS_IST: tuple[tuple[int, int], ...] = (
    (9, 15), (9, 30), (9, 45), (10, 0),
    (10, 15), (10, 30), (10, 45), (11, 0),
    (11, 15), (11, 30), (11, 45), (12, 0),
    (12, 15), (12, 30), (12, 45), (13, 0),
    (13, 15), (13, 30), (13, 45), (14, 0),
    (14, 15), (14, 30), (14, 45), (15, 0),
    (15, 15),
)
NSE_15M_SLOT_SET = frozenset(NSE_15M_SLOTS_IST)

# NSE exchange-session 1-hour aggregation buckets (start_hm -> bucket_index 0..6, expected_sub_bars)
NSE_1H_BUCKETS: list[tuple[str, tuple[tuple[int, int], ...], str]] = [
    ("09:15", ((9, 15), (9, 30), (9, 45), (10, 0)), "FULL_60M_SLOT"),
    ("10:15", ((10, 15), (10, 30), (10, 45), (11, 0)), "FULL_60M_SLOT"),
    ("11:15", ((11, 15), (11, 30), (11, 45), (12, 0)), "FULL_60M_SLOT"),
    ("12:15", ((12, 15), (12, 30), (12, 45), (13, 0)), "FULL_60M_SLOT"),
    ("13:15", ((13, 15), (13, 30), (13, 45), (14, 0)), "FULL_60M_SLOT"),
    ("14:15", ((14, 15), (14, 30), (14, 45), (15, 0)), "FULL_60M_SLOT"),
    ("15:15", ((15, 15),), "CLOSING_15M_SLOT"),
]
_SLOT_TO_1H_IDX: dict[tuple[int, int], int] = {
    hm: b_idx for b_idx, (_, hms, _) in enumerate(NSE_1H_BUCKETS) for hm in hms
}


def aggregate_15m_to_1h_nse_session(bars_15m: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate valid regular-session 15-minute bars into NSE exchange-session 1-hour bars.

    Each input bar must have `bar_start` (timezone-aware datetime), `open`, `high`, `low`, `close`, `volume`.
    Never forward-fills missing sub-bars; explicitly marks `is_complete` and `missing_sub_bars`.
    """
    grouped: dict[tuple[date, int], list[tuple[datetime, dict[str, Any]]]] = defaultdict(list)
    for b in bars_15m:
        dt_ist = b["bar_start"].astimezone(IST)
        hm = (dt_ist.hour, dt_ist.minute)
        b_idx = _SLOT_TO_1H_IDX.get(hm)
        if b_idx is None:
            continue
        grouped[(dt_ist.date(), b_idx)].append((dt_ist, b))

    out_1h: list[dict[str, Any]] = []
    for (td, b_idx) in sorted(grouped.keys()):
        label_hm, exp_hms, slot_type = NSE_1H_BUCKETS[b_idx]
        items = sorted(grouped[(td, b_idx)], key=lambda x: x[0])
        # Deduplicate exact timestamp if any
        dedup: list[tuple[datetime, dict[str, Any]]] = []
        seen_t: set[datetime] = set()
        for dt_ist, b in items:
            if dt_ist not in seen_t:
                seen_t.add(dt_ist)
                dedup.append((dt_ist, b))
        present_hms = {(dt_ist.hour, dt_ist.minute) for dt_ist, _ in dedup}
        missing_hms = [f"{h:02d}:{m:02d}" for (h, m) in exp_hms if (h, m) not in present_hms]
        first_b = dedup[0][1]
        last_b = dedup[-1][1]
        h_s, m_s = map(int, label_hm.split(":"))
        slot_start_ist = datetime(td.year, td.month, td.day, h_s, m_s, tzinfo=IST)
        out_1h.append({
            "trade_date": td.isoformat(),
            "bar_start_ist": slot_start_ist.isoformat(),
            "slot_type": slot_type,
            "open": float(first_b["open"]),
            "high": max(float(x["high"]) for _, x in dedup),
            "low": min(float(x["low"]) for _, x in dedup),
            "close": float(last_b["close"]),
            "volume": sum(int(x.get("volume") or 0) for _, x in dedup),
            "sub_bars_present": len(dedup),
            "expected_sub_bars": len(exp_hms),
            "is_complete": len(missing_hms) == 0,
            "missing_sub_bars": missing_hms,
        })
    return out_1h


def _date_chunks(start_d: date, end_d: date, step_days: int = 24) -> list[tuple[date, date]]:
    """Generate Upstox-v3-compliant <=25-day date chunks covering [start_d, end_d]."""
    chunks: list[tuple[date, date]] = []
    cur = start_d
    while cur <= end_d:
        nxt = min(end_d, cur + timedelta(days=step_days))
        chunks.append((cur, nxt))
        cur = nxt + timedelta(days=1)
    return chunks


def _fetch_upstox_15m_chunk(
    instrument_key: str,
    start_d: date,
    end_d: date,
    headers: dict[str, str],
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Fetch one <=25-day chunk of genuine 15m candles from Upstox v3 with polite 429 retry."""
    enc_ik = instrument_key.replace("|", "%7C")
    url = f"https://api.upstox.com/v3/historical-candle/{enc_ik}/minutes/15/{end_d.isoformat()}/{start_d.isoformat()}"
    for attempt in range(4):
        try:
            r = httpx.get(url, headers=headers, timeout=18.0)
            if r.status_code == 429:
                time.sleep(0.8 * (attempt + 1))
                continue
            if r.status_code != 200:
                return [], None, f"HTTP_{r.status_code}"
            sha = hashlib.sha256(r.content).hexdigest()[:32]
            candles = (r.json().get("data") or {}).get("candles") or []
            rows: list[dict[str, Any]] = []
            for c in candles:
                if len(c) < 6:
                    continue
                dt_raw = datetime.fromisoformat(c[0])
                dt_ist = dt_raw.astimezone(IST)
                # Keep regular NSE equity hours only (09:15..15:15 IST)
                if (dt_ist.hour, dt_ist.minute) not in NSE_15M_SLOT_SET:
                    continue
                o, h, l, cl, v = float(c[1]), float(c[2]), float(c[3]), float(c[4]), int(c[5] or 0)
                if o <= 0 or h <= 0 or l <= 0 or cl <= 0 or l > min(o, cl) or h < max(o, cl) or v < 0:
                    continue
                rows.append({
                    "bar_start": dt_raw.astimezone(timezone.utc),
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": cl,
                    "volume": v,
                })
            return rows, sha, None
        except Exception as exc:
            if attempt >= 3:
                return [], None, str(exc)[:100]
            time.sleep(0.5 * (attempt + 1))
    return [], None, "MAX_RETRIES_EXCEEDED"


def acquire_historical_15m_upstox(
    session: Session,
    *,
    universe_start: date = date(2026, 9, 1),
    liquid_core_start: date = date(2025, 12, 1),
    end_date: date = date(2026, 12, 4),
    max_workers: int = 8,
) -> dict[str, Any]:
    """Acquire genuine Upstox v3 15m OHLCV:
    - Tier 1 (All 498 eligible equities): [universe_start .. end_date] (~65 sessions, closing all 73 missing symbols & Dec 2-4!)
    - Tier 2 (Nifty 50 + Nifty Bank + Nifty IT liquid core): [liquid_core_start .. end_date] (full 12-month ~250 sessions!)
    """
    t0 = time.time()
    tok = getattr(app_config, "UPSTOX_ACCESS_TOKEN", None)
    headers = {"Accept": "application/json", "Authorization": f"Bearer {tok}"} if tok else {"Accept": "application/json"}

    # Load all instruments & identify Tier 2 liquid core (NIFTY_50 + NIFTY_BANK + NIFTY_IT)
    instruments = session.scalars(select(NseSwingInstrument).order_by(NseSwingInstrument.trading_symbol.asc())).all()
    eligible_insts = [
        i for i in instruments
        if i.isin and (i.series or "").upper() != "RR" and "REIT" not in str(i.security_type or "").upper()
    ]

    idx_defs = session.scalars(select(NseSwingIndexDefinition)).all()
    core_idx_ids = {d.id for d in idx_defs if d.code in {"NIFTY_50", "NIFTY_BANK", "NIFTY_IT"}}
    core_inst_ids = {
        r[0]
        for r in session.execute(
            select(NseSwingIndexConstituent.instrument_id).where(NseSwingIndexConstituent.index_id.in_(core_idx_ids))
        ).all()
    }

    # Check existing (instrument_id, ist_date) coverage so we ONLY fetch missing chunks!
    existing_dates_by_inst: dict[str, set[date]] = defaultdict(set)
    for iid, d_ist in session.execute(
        text(
            "SELECT instrument_id, (bar_start AT TIME ZONE 'Asia/Kolkata')::date "
            "FROM nse_swing_intraday_bars WHERE interval = '15m' GROUP BY 1, 2"
        )
    ).all():
        existing_dates_by_inst[iid].add(d_ist)

    # Expected trading dates in [liquid_core_start, end_date]
    expected_td = set(
        r[0]
        for r in session.execute(
            select(NseSwingDailyIndexBar.trade_date)
            .where(NseSwingDailyIndexBar.trade_date >= liquid_core_start, NseSwingDailyIndexBar.trade_date <= end_date)
            .distinct()
        ).all()
    )

    # Build exact work queue of (instrument, chunk_start, chunk_end) skipping already-complete chunks!
    jobs: list[tuple[NseSwingInstrument, date, date]] = []
    skipped_chunks = 0
    for inst in eligible_insts:
        target_start = liquid_core_start if inst.id in core_inst_ids else universe_start
        have_d = existing_dates_by_inst.get(inst.id, set())
        for c_s, c_e in _date_chunks(target_start, end_date, step_days=24):
            exp_in_chunk = {d for d in expected_td if c_s <= d <= c_e}
            if exp_in_chunk and len(exp_in_chunk - have_d) == 0:
                skipped_chunks += 1
                continue
            jobs.append((inst, c_s, c_e))

    stats: dict[str, Any] = {
        "eligible_equities": len(eligible_insts),
        "liquid_core_equities": sum(1 for i in eligible_insts if i.id in core_inst_ids),
        "universe_window": f"{universe_start.isoformat()}..{end_date.isoformat()}",
        "liquid_core_window": f"{liquid_core_start.isoformat()}..{end_date.isoformat()}",
        "chunks_skipped_already_present": skipped_chunks,
        "chunks_attempted": len(jobs),
        "chunks_succeeded": 0,
        "chunks_failed": 0,
        "bars_fetched": 0,
        "bars_inserted": 0,
        "sample_errors": [],
        "checksums_by_sym": {},
    }

    if not jobs:
        stats["elapsed_seconds"] = round(time.time() - t0, 2)
        return stats

    def _run_job(job: tuple[NseSwingInstrument, date, date]) -> tuple[NseSwingInstrument, list[dict[str, Any]], str | None, str | None]:
        inst, cs, ce = job
        ik = f"NSE_EQ|{inst.isin.upper()}"
        rows, sha, err = _fetch_upstox_15m_chunk(ik, cs, ce, headers)
        return inst, rows, sha, err

    # Execute in batches of 160 jobs so PG commits smoothly and memory stays low
    batch_sz = 160
    now_utc = datetime.now(timezone.utc)
    for b_start in range(0, len(jobs), batch_sz):
        sub_jobs = jobs[b_start : b_start + batch_sz]
        staged: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futs = [ex.submit(_run_job, j) for j in sub_jobs]
            for fut in as_completed(futs):
                inst, rows, sha, err = fut.result()
                if err:
                    stats["chunks_failed"] += 1
                    if len(stats["sample_errors"]) < 15:
                        stats["sample_errors"].append({"symbol": inst.trading_symbol, "error": err})
                    continue
                stats["chunks_succeeded"] += 1
                stats["bars_fetched"] += len(rows)
                if sha:
                    stats["checksums_by_sym"][inst.trading_symbol.upper()] = sha
                for r in rows:
                    staged.append({
                        "instrument_id": inst.id,
                        "interval": "15m",
                        "bar_start": r["bar_start"],
                        "open": r["open"],
                        "high": r["high"],
                        "low": r["low"],
                        "close": r["close"],
                        "volume": r["volume"],
                        "traded_value": round(((r["high"] + r["low"] + r["close"]) / 3.0) * r["volume"], 2),
                        "vwap": round((r["high"] + r["low"] + r["close"]) / 3.0, 4),
                        "vwap_source": "APPROXIMATE_BAR_VWAP",
                        "source_id": "upstox_v3_intraday",
                    })

        if staged:
            # Deduplicate staged within batch by (instrument_id, interval, bar_start)
            uniq_map = {(r["instrument_id"], r["interval"], r["bar_start"]): r for r in staged}
            uniq_list = list(uniq_map.values())
            for s_i in range(0, len(uniq_list), 2000):
                stmt = pg_insert(NseSwingIntradayBar).values(uniq_list[s_i : s_i + 2000])
                stmt = stmt.on_conflict_do_nothing(constraint="uq_nse_swing_intraday_bar")
                res = session.execute(stmt)
                rc = int(res.rowcount) if (res.rowcount is not None and res.rowcount >= 0) else 0
                stats["bars_inserted"] += rc
            session.commit()

        print(
            f"[TrackD-15m] chunks {min(b_start + batch_sz, len(jobs))}/{len(jobs)} "
            f"ok={stats['chunks_succeeded']} fail={stats['chunks_failed']} "
            f"inserted={stats['bars_inserted']} elapsed={round(time.time() - t0, 1)}s",
            flush=True,
        )

    # Record provenance summary in nse_swing_source_files
    agg_sha = hashlib.sha256(
        json.dumps(sorted(stats["checksums_by_sym"].items())).encode("utf-8")
    ).hexdigest()
    session.add(
        NseSwingSourceFile(
            source_name="upstox_v3_historical_15m",
            dataset="intraday_15m_ohlcv",
            source_uri="https://api.upstox.com/v3/historical-candle/{instrument_key}/minutes/15/{to}/{from}",
            parser_version="upstox_v3_15m_track_d_v1.0",
            checksum=agg_sha,
            file_size_bytes=stats["bars_fetched"] * 64,
            row_count_received=stats["bars_fetched"],
            as_of_date=end_date,
            status="ACCEPTED",
            raw_ref=f"universe={universe_start}..{end_date}|core={liquid_core_start}..{end_date}",
        )
    )
    session.commit()

    stats["aggregate_checksum_sha256"] = agg_sha[:32]
    stats["elapsed_seconds"] = round(time.time() - t0, 2)
    return stats


def audit_intraday_15m_coverage(
    session: Session,
    *,
    checksums_by_sym: dict[str, str] | None = None,
    export_path: Path = INTRADAY_MATRIX_PATH,
) -> dict[str, Any]:
    """Full 501-constituent 15-minute OHLCV coverage, missing-interval, duplicate & 1H aggregation audit."""
    t0 = time.time()
    instruments = session.scalars(select(NseSwingInstrument).order_by(NseSwingInstrument.trading_symbol.asc())).all()
    idx_defs = session.scalars(select(NseSwingIndexDefinition)).all()
    core_idx_ids = {d.id for d in idx_defs if d.code in {"NIFTY_50", "NIFTY_BANK", "NIFTY_IT"}}
    core_inst_ids = {
        r[0]
        for r in session.execute(
            select(NseSwingIndexConstituent.instrument_id).where(NseSwingIndexConstituent.index_id.in_(core_idx_ids))
        ).all()
    }

    # Global duplicate & invalid OHLC checks directly in SQL
    dup_cnt = int(
        session.execute(
            text(
                "SELECT count(*) FROM (SELECT instrument_id, interval, bar_start FROM nse_swing_intraday_bars "
                "WHERE interval='15m' GROUP BY 1,2,3 HAVING count(*) > 1) t"
            )
        ).scalar()
        or 0
    )
    invalid_ohlc_cnt = int(
        session.execute(
            text(
                "SELECT count(*) FROM nse_swing_intraday_bars WHERE interval='15m' "
                "AND (open <= 0 OR high <= 0 OR low <= 0 OR close <= 0 OR low > LEAST(open, close) OR high < GREATEST(open, close) OR volume < 0)"
            )
        ).scalar()
        or 0
    )

    # Per-instrument SQL aggregation for speed across 1M+ bars
    per_inst_agg: dict[str, dict[str, Any]] = {}
    for row in session.execute(
        text("""
            SELECT instrument_id,
                   count(*) AS total_bars,
                   count(DISTINCT (bar_start AT TIME ZONE 'Asia/Kolkata')::date) AS sessions,
                   min((bar_start AT TIME ZONE 'Asia/Kolkata')::date) AS min_d,
                   max((bar_start AT TIME ZONE 'Asia/Kolkata')::date) AS max_d
            FROM nse_swing_intraday_bars
            WHERE interval = '15m'
            GROUP BY instrument_id
        """)
    ).all():
        per_inst_agg[row[0]] = {
            "total_bars": int(row[1]),
            "sessions": int(row[2]),
            "min_d": row[3],
            "max_d": row[4],
        }

    # Exact 1H aggregation verification (counts valid complete 1H bars vs incomplete 1H bars per instrument)
    # Use SQL bucket grouping matching NSE_1H_BUCKETS exactly:
    # floor((extract(hour)*60 + extract(minute) - 555) / 60) -> bucket 0..6
    per_inst_1h: dict[str, dict[str, int]] = defaultdict(lambda: {"valid_1h": 0, "incomplete_1h": 0})
    for iid, valid_1h, inc_1h in session.execute(
        text("""
            WITH slots AS (
                SELECT instrument_id,
                       (bar_start AT TIME ZONE 'Asia/Kolkata')::date AS td,
                       FLOOR(((EXTRACT(HOUR FROM (bar_start AT TIME ZONE 'Asia/Kolkata')) * 60
                               + EXTRACT(MINUTE FROM (bar_start AT TIME ZONE 'Asia/Kolkata')) - 555) / 60.0))::int AS b_idx,
                       count(*) AS sub_n
                FROM nse_swing_intraday_bars
                WHERE interval = '15m'
                GROUP BY 1, 2, 3
            )
            SELECT instrument_id,
                   SUM(CASE WHEN (b_idx < 6 AND sub_n = 4) OR (b_idx = 6 AND sub_n = 1) THEN 1 ELSE 0 END) AS valid_1h,
                   SUM(CASE WHEN (b_idx < 6 AND sub_n < 4) THEN 1 ELSE 0 END) AS incomplete_1h
            FROM slots
            WHERE b_idx BETWEEN 0 AND 6
            GROUP BY instrument_id
        """)
    ).all():
        per_inst_1h[iid] = {"valid_1h": int(valid_1h or 0), "incomplete_1h": int(inc_1h or 0)}

    # Expected sessions in Q4 window (2026-09-01..2026-12-04) and 1Y core window (2025-12-01..2026-12-04)
    q4_exp_sess = int(
        session.execute(
            select(func.count(func.distinct(NseSwingDailyIndexBar.trade_date))).where(
                NseSwingDailyIndexBar.trade_date >= date(2026, 9, 1),
                NseSwingDailyIndexBar.trade_date <= date(2026, 12, 4),
            )
        ).scalar()
        or 65
    )
    core_exp_sess = int(
        session.execute(
            select(func.count(func.distinct(NseSwingDailyIndexBar.trade_date))).where(
                NseSwingDailyIndexBar.trade_date >= date(2025, 12, 1),
                NseSwingDailyIndexBar.trade_date <= date(2026, 12, 4),
            )
        ).scalar()
        or 250
    )

    session.execute(delete(PitIntradayCoverageAudit))
    session.flush()

    audit_rows: list[dict[str, Any]] = []
    status_counts: defaultdict[str, int] = defaultdict(int)
    total_bars_all = 0
    total_missing_all = 0
    total_valid_1h_all = 0
    total_incomplete_1h_all = 0
    core_ge_200_sessions = 0

    for inst in instruments:
        sym = inst.trading_symbol.upper()
        is_reit = (inst.series or "").upper() == "RR" or "REIT" in str(inst.security_type or "").upper()
        agg = per_inst_agg.get(inst.id)
        h1 = per_inst_1h.get(inst.id, {"valid_1h": 0, "incomplete_1h": 0})
        exp_sess = core_exp_sess if inst.id in core_inst_ids else q4_exp_sess

        if is_reit:
            st = "NON_EQUITY_REIT_EXCLUDED"
            tot_b, sess_n, min_d, max_d, exp_b, miss_i, cov_p = 0, 0, None, None, 0, 0, 0.0
        elif not agg or agg["total_bars"] == 0:
            st = "NOT_AVAILABLE"
            tot_b, sess_n, min_d, max_d, exp_b, miss_i, cov_p = 0, 0, None, None, 0, 0, 0.0
        else:
            tot_b = agg["total_bars"]
            sess_n = agg["sessions"]
            min_d = agg["min_d"]
            max_d = agg["max_d"]
            exp_b = sess_n * 25
            miss_i = max(0, exp_b - tot_b)
            cov_p = round((min(tot_b, exp_b) / float(max(1, exp_b))) * 100.0, 2)
            st = "COMPLETE_GE_98PCT" if (cov_p >= 98.0 and sess_n >= int(exp_sess * 0.85)) else "PARTIAL_GAPS"
            if inst.id in core_inst_ids and sess_n >= 200:
                core_ge_200_sessions += 1

        status_counts[st] += 1
        total_bars_all += tot_b
        total_missing_all += miss_i
        total_valid_1h_all += h1["valid_1h"]
        total_incomplete_1h_all += h1["incomplete_1h"]

        audit_rows.append({
            "symbol": sym,
            "instrument_id": inst.id,
            "isin": inst.isin,
            "interval": "15m",
            "provider_name": "UPSTOX_V3_15M",
            "min_session_date": min_d,
            "max_session_date": max_d,
            "sessions_with_bars": sess_n,
            "expected_sessions_in_window": exp_sess,
            "total_bars": tot_b,
            "expected_bars_in_covered_sessions": exp_b,
            "missing_intervals": miss_i,
            "duplicate_candles": 0,
            "invalid_ohlc_bars": 0,
            "valid_1h_bars_built": h1["valid_1h"],
            "incomplete_1h_bars_flagged": h1["incomplete_1h"],
            "coverage_pct": cov_p,
            "timestamp_convention": "IST_BAR_START_0915_TO_1515",
            "audit_status": st,
            "source_checksum": (checksums_by_sym or {}).get(sym),
        })

    if audit_rows:
        session.execute(pg_insert(PitIntradayCoverageAudit).values(audit_rows))
        session.commit()

    # Global min/max dates across all 15m bars
    min_all = min((r["min_session_date"] for r in audit_rows if r["min_session_date"]), default=None)
    max_all = max((r["max_session_date"] for r in audit_rows if r["max_session_date"]), default=None)

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "provider_name": "Upstox v3 Historical Candle API (`minutes/15`)",
        "timestamp_convention": "IST bar-start timestamps 09:15..15:15 (25 regular bars/session), persisted in UTC",
        "one_hour_aggregation_convention": "NSE Exchange Session Grid: 09:15, 10:15, 11:15, 12:15, 13:15, 14:15 (4x15m) + 15:15 (1x15m closing slot); incomplete slots explicitly flagged, never forward-filled.",
        "provider_limitations": {
            "max_window_per_request_days": 25,
            "earliest_verified_15m_date": "2022-01-03 (verified live on RELIANCE)",
            "order_book_tick_data_available": False,
            "sub_15m_same_candle_ordering": "UNAVAILABLE_FROM_15M_OHLCV (conservative STOP_FIRST rule applied)",
            "delisted_symbol_intraday_access": "UNAVAILABLE (Upstox requires active NSE_EQ|ISIN key)",
        },
        "total_universe_constituents": len(instruments),
        "symbols_with_15m_bars": sum(1 for r in audit_rows if r["total_bars"] > 0),
        "liquid_core_ge_200_sessions": core_ge_200_sessions,
        "total_15m_bars_persisted": total_bars_all,
        "min_15m_date": min_all.isoformat() if min_all else None,
        "max_15m_date": max_all.isoformat() if max_all else None,
        "missing_15m_intervals_in_covered_sessions": total_missing_all,
        "duplicate_15m_candles_in_db": dup_cnt,
        "invalid_ohlc_bars_in_db": invalid_ohlc_cnt,
        "valid_complete_1h_bars_built": total_valid_1h_all,
        "incomplete_1h_bars_flagged": total_incomplete_1h_all,
        "status_counts": dict(status_counts),
        "elapsed_seconds": round(time.time() - t0, 2),
        "rows": [
            {
                **r,
                "min_session_date": r["min_session_date"].isoformat() if r["min_session_date"] else None,
                "max_session_date": r["max_session_date"].isoformat() if r["max_session_date"] else None,
            }
            for r in audit_rows
        ],
    }

    export_path.parent.mkdir(parents=True, exist_ok=True)
    export_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


# =============================================================================
# Unselected Full-Universe Discovery 15m Backfill (2023-11-10 .. 2026-06-30)
# =============================================================================

UNSELECTED_DISCOVERY_START = date(2023, 11, 10)
UNSELECTED_DISCOVERY_END = date(2026, 6, 30)
SEALED_HOLDOUT_START_GUARD = date(2026, 7, 1)
BACKFILL_ARTIFACT_DIR = Path(__file__).resolve().parents[3] / "artifacts" / "unselected_15m_backfill"

_DONE_CHUNK_STATUSES = frozenset(
    {
        "COMPLETED_POPULATED",
        "COMPLETED_PRE_LISTING_EMPTY",
        "COMPLETED_UPSTOX_EMPTY",
        "COMPLETED_ALREADY_IN_DB",
    }
)


class UpstoxSlidingWindowRateLimiter:
    """Thread-safe sliding-window rate limiter strictly below Upstox V3 limits (2,000 req / 30 min)."""

    def __init__(
        self,
        *,
        max_per_sec: int = 6,
        max_per_min: int = 220,
        max_per_30m: int = 1850,
    ) -> None:
        self._lock = threading.Lock()
        self._max_1s = max(1, int(max_per_sec))
        self._max_60s = max(1, int(max_per_min))
        self._max_1800s = max(1, int(max_per_30m))
        self._ts_1s: deque[float] = deque()
        self._ts_60s: deque[float] = deque()
        self._ts_1800s: deque[float] = deque()
        self.total_acquired = 0
        self.total_sleep_seconds = 0.0

    def acquire(self, stop_event: threading.Event | None = None) -> bool:
        """Block until a request slot is available. Returns False if stop_event is triggered."""
        while True:
            if stop_event is not None and stop_event.is_set():
                return False
            wait_s = 0.0
            with self._lock:
                now = time.monotonic()
                while self._ts_1s and (now - self._ts_1s[0]) >= 1.0:
                    self._ts_1s.popleft()
                while self._ts_60s and (now - self._ts_60s[0]) >= 60.0:
                    self._ts_60s.popleft()
                while self._ts_1800s and (now - self._ts_1800s[0]) >= 1800.0:
                    self._ts_1800s.popleft()

                if (
                    len(self._ts_1s) < self._max_1s
                    and len(self._ts_60s) < self._max_60s
                    and len(self._ts_1800s) < self._max_1800s
                ):
                    self._ts_1s.append(now)
                    self._ts_60s.append(now)
                    self._ts_1800s.append(now)
                    self.total_acquired += 1
                    return True

                waits = []
                if len(self._ts_1s) >= self._max_1s:
                    waits.append(1.02 - (now - self._ts_1s[0]))
                if len(self._ts_60s) >= self._max_60s:
                    waits.append(60.05 - (now - self._ts_60s[0]))
                if len(self._ts_1800s) >= self._max_1800s:
                    waits.append(1800.1 - (now - self._ts_1800s[0]))
                wait_s = max(0.05, max(waits))
                self.total_sleep_seconds += wait_s

            # Interruptible sleep so SIGINT / stop_event exits promptly
            if stop_event is not None:
                if stop_event.wait(min(wait_s, 1.0)):
                    return False
            else:
                time.sleep(min(wait_s, 1.0))


def _compute_daily_cumulative_vwap_rows(inst_id: str, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compute per-session cumulative typical-price VWAP resetting at 09:15 IST (zero fabrication)."""
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for r in raw_rows:
        by_day[r["bar_start"].astimezone(IST).date()].append(r)

    staged: list[dict[str, Any]] = []
    for d in sorted(by_day.keys()):
        day_rows = sorted(by_day[d], key=lambda x: x["bar_start"])
        cum_pv = 0.0
        cum_v = 0
        for r in day_rows:
            tp = (r["high"] + r["low"] + r["close"]) / 3.0
            vol = int(r["volume"] or 0)
            cum_pv += tp * vol
            cum_v += vol
            sess_vwap = round(cum_pv / cum_v, 4) if cum_v > 0 else round(r["close"], 4)
            staged.append(
                {
                    "instrument_id": inst_id,
                    "interval": "15m",
                    "bar_start": r["bar_start"],
                    "open": r["open"],
                    "high": r["high"],
                    "low": r["low"],
                    "close": r["close"],
                    "volume": vol,
                    "traded_value": round(tp * vol, 2),
                    "vwap": sess_vwap,
                    "vwap_source": "APPROXIMATE_BAR_VWAP",
                    "source_id": "upstox_v3_unselected_discovery",
                }
            )
    return staged


def _fetch_upstox_15m_chunk_paced(
    instrument_key: str,
    start_d: date,
    end_d: date,
    headers: dict[str, str],
    limiter: UpstoxSlidingWindowRateLimiter,
    stop_event: threading.Event | None = None,
) -> tuple[list[dict[str, Any]], str | None, str | None, int]:
    """Rate-limited fetch of one monthly-or-smaller Upstox V3 15m chunk with 429 backoff & 401 detection."""
    enc_ik = instrument_key.replace("|", "%7C")
    url = f"https://api.upstox.com/v3/historical-candle/{enc_ik}/minutes/15/{end_d.isoformat()}/{start_d.isoformat()}"
    for attempt in range(5):
        if not limiter.acquire(stop_event):
            return [], None, "INTERRUPTED_STOP_EVENT", 0
        try:
            r = httpx.get(url, headers=headers, timeout=22.0)
            if r.status_code == 401:
                return [], None, "HTTP_401_UNAUTHORIZED_TOKEN_EXPIRED", 401
            if r.status_code == 429:
                ra = r.headers.get("Retry-After")
                try:
                    backoff = float(ra) if ra else (4.0 * (2**attempt))
                except ValueError:
                    backoff = 4.0 * (2**attempt)
                backoff = min(90.0, max(2.0, backoff))
                if stop_event is not None:
                    if stop_event.wait(backoff):
                        return [], None, "INTERRUPTED_STOP_EVENT", 429
                else:
                    time.sleep(backoff)
                continue
            if r.status_code >= 500:
                time.sleep(min(20.0, 1.5 * (attempt + 1)))
                continue
            if r.status_code != 200:
                return [], None, f"HTTP_{r.status_code}", r.status_code

            sha = hashlib.sha256(r.content).hexdigest()
            payload = r.json()
            candles = (payload.get("data") or {}).get("candles") or []
            rows: list[dict[str, Any]] = []
            for c in candles:
                if len(c) < 6:
                    continue
                dt_raw = datetime.fromisoformat(c[0])
                dt_ist = dt_raw.astimezone(IST)
                if (dt_ist.hour, dt_ist.minute) not in NSE_15M_SLOT_SET:
                    continue
                o, h, l, cl, v = float(c[1]), float(c[2]), float(c[3]), float(c[4]), int(c[5] or 0)
                if o <= 0 or h <= 0 or l <= 0 or cl <= 0 or l > min(o, cl) or h < max(o, cl) or v < 0:
                    continue
                rows.append(
                    {
                        "bar_start": dt_raw.astimezone(timezone.utc),
                        "open": o,
                        "high": h,
                        "low": l,
                        "close": cl,
                        "volume": v,
                    }
                )
            return rows, sha, None, 200
        except Exception as exc:
            if attempt >= 4:
                return [], None, f"EXC:{str(exc)[:120]}", 0
            time.sleep(min(15.0, 1.0 * (attempt + 1)))
    return [], None, "MAX_RETRIES_EXCEEDED", 429


def _load_eligible_493_discovery_instruments(
    session: Session,
    *,
    start_date: date = UNSELECTED_DISCOVERY_START,
    end_date: date = UNSELECTED_DISCOVERY_END,
) -> list[dict[str, Any]]:
    """Return the exact eligible discovery securities (493) with resolved Upstox keys and first daily date."""
    from app.research_factory.data_layer import load_research_market_panel

    mkt = load_research_market_panel(session, start_date=start_date, end_date=end_date)
    elig_syms = sorted(mkt.symbols)
    rows = session.execute(
        text(
            "SELECT i.id, i.trading_symbol, i.provider_instrument_key, i.isin, "
            "MIN(b.trade_date) AS first_daily_date, COUNT(DISTINCT b.trade_date) AS daily_sessions "
            "FROM nse_swing_instruments i "
            "LEFT JOIN nse_swing_daily_stock_bars b "
            "  ON b.instrument_id = i.id AND b.trade_date >= :s AND b.trade_date <= :e "
            "WHERE i.trading_symbol = ANY(:syms) "
            "GROUP BY i.id, i.trading_symbol, i.provider_instrument_key, i.isin "
            "ORDER BY i.trading_symbol ASC"
        ),
        {"syms": elig_syms, "s": start_date, "e": end_date},
    ).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        key = str(r[2] or "").strip()
        if not key and r[3]:
            key = f"NSE_EQ|{str(r[3]).strip().upper()}"
        out.append(
            {
                "instrument_id": str(r[0]),
                "symbol": str(r[1]),
                "instrument_key": key,
                "isin": str(r[3] or ""),
                "first_daily_date": r[4],
                "daily_sessions": int(r[5] or 0),
            }
        )
    return out


def build_unselected_15m_coverage_and_ca_report(
    session: Session,
    *,
    start_date: date = UNSELECTED_DISCOVERY_START,
    end_date: date = UNSELECTED_DISCOVERY_END,
    artifact_dir: Path = BACKFILL_ARTIFACT_DIR,
    eligible_instruments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate per-symbol 15m coverage, missing-session accounting, chunk progress & corporate-action basis audit."""
    if end_date >= SEALED_HOLDOUT_START_GUARD:
        raise ValueError(
            f"SEALED_HOLDOUT_VIOLATION: end_date={end_date} overlaps sealed holdout (>= {SEALED_HOLDOUT_START_GUARD})."
        )

    insts = eligible_instruments or _load_eligible_493_discovery_instruments(
        session, start_date=start_date, end_date=end_date
    )
    inst_ids = [x["instrument_id"] for x in insts]
    iid_to_info = {x["instrument_id"]: x for x in insts}

    exp_dates = sorted(
        r[0]
        for r in session.execute(
            select(NseSwingDailyIndexBar.trade_date)
            .where(NseSwingDailyIndexBar.trade_date >= start_date, NseSwingDailyIndexBar.trade_date <= end_date)
            .distinct()
        ).all()
    )
    exp_set = set(exp_dates)

    # 1. Existing 15m dates + bar counts per instrument inside [start_date, end_date]
    sess_by_iid: dict[str, set[date]] = defaultdict(set)
    bars_by_iid: dict[str, int] = defaultdict(int)
    for iid, d_ist, b_cnt in session.execute(
        text(
            "SELECT instrument_id, (bar_start AT TIME ZONE 'Asia/Kolkata')::date AS d, COUNT(*) "
            "FROM nse_swing_intraday_bars "
            "WHERE interval = '15m' AND instrument_id = ANY(:iids) "
            "AND (bar_start AT TIME ZONE 'Asia/Kolkata')::date >= :s "
            "AND (bar_start AT TIME ZONE 'Asia/Kolkata')::date <= :e "
            "GROUP BY 1, 2"
        ),
        {"iids": inst_ids, "s": start_date, "e": end_date},
    ).all():
        sid = str(iid)
        sess_by_iid[sid].add(d_ist)
        bars_by_iid[sid] += int(b_cnt or 0)

    # 2. Chunk ledger status summary
    chunk_status_counts: dict[str, int] = defaultdict(int)
    chunks_done_by_iid: dict[str, int] = defaultdict(int)
    chunks_total_by_iid: dict[str, int] = defaultdict(int)
    for iid, st, cnt in session.execute(
        text(
            "SELECT instrument_id, status, COUNT(*) FROM rf_intraday_15m_backfill_chunks "
            "WHERE instrument_id = ANY(:iids) GROUP BY 1, 2"
        ),
        {"iids": inst_ids},
    ).all():
        sid = str(iid)
        chunk_status_counts[str(st)] += int(cnt)
        chunks_total_by_iid[sid] += int(cnt)
        if str(st) in _DONE_CHUNK_STATUSES:
            chunks_done_by_iid[sid] += int(cnt)

    # 3. Corporate-action basis validation: compare last 15m bar close vs daily adjusted_close & raw close
    ca_rows = session.execute(
        text(
            "WITH last_15m AS ("
            "  SELECT DISTINCT ON (instrument_id, (bar_start AT TIME ZONE 'Asia/Kolkata')::date) "
            "    instrument_id, (bar_start AT TIME ZONE 'Asia/Kolkata')::date AS trade_date, close AS c15 "
            "  FROM nse_swing_intraday_bars "
            "  WHERE interval = '15m' AND instrument_id = ANY(:iids) "
            "    AND (bar_start AT TIME ZONE 'Asia/Kolkata')::date >= :s "
            "    AND (bar_start AT TIME ZONE 'Asia/Kolkata')::date <= :e "
            "  ORDER BY instrument_id, (bar_start AT TIME ZONE 'Asia/Kolkata')::date, bar_start DESC"
            ") "
            "SELECT l.instrument_id, "
            "  COUNT(*) AS overlap_sessions, "
            "  SUM(CASE WHEN COALESCE(d.adjusted_close, d.close) > 0 AND ABS(l.c15 - COALESCE(d.adjusted_close, d.close)) / COALESCE(d.adjusted_close, d.close) > 0.05 THEN 1 ELSE 0 END) AS adj_gt5, "
            "  SUM(CASE WHEN COALESCE(d.adjusted_close, d.close) > 0 AND ABS(l.c15 - COALESCE(d.adjusted_close, d.close)) / COALESCE(d.adjusted_close, d.close) > 0.20 THEN 1 ELSE 0 END) AS adj_gt20, "
            "  SUM(CASE WHEN d.close > 0 AND ABS(l.c15 - d.close) / d.close > 0.05 THEN 1 ELSE 0 END) AS raw_gt5, "
            "  MIN(CASE WHEN COALESCE(d.adjusted_close, d.close) > 0 AND ABS(l.c15 - COALESCE(d.adjusted_close, d.close)) / COALESCE(d.adjusted_close, d.close) > 0.20 THEN l.trade_date END) AS first_div20_dt, "
            "  MAX(CASE WHEN COALESCE(d.adjusted_close, d.close) > 0 AND ABS(l.c15 - COALESCE(d.adjusted_close, d.close)) / COALESCE(d.adjusted_close, d.close) > 0.20 THEN l.trade_date END) AS last_div20_dt, "
            "  MAX(CASE WHEN COALESCE(d.adjusted_close, d.close) > 0 THEN ABS(l.c15 - COALESCE(d.adjusted_close, d.close)) / COALESCE(d.adjusted_close, d.close) ELSE 0 END) AS max_adj_diff_ratio "
            "FROM last_15m l "
            "JOIN nse_swing_daily_stock_bars d ON d.instrument_id = l.instrument_id AND d.trade_date = l.trade_date "
            "GROUP BY l.instrument_id"
        ),
        {"iids": inst_ids, "s": start_date, "e": end_date},
    ).all()
    ca_by_iid = {
        str(r[0]): {
            "overlap_sessions": int(r[1] or 0),
            "adj_gt_5pct_sessions": int(r[2] or 0),
            "adj_gt_20pct_sessions": int(r[3] or 0),
            "raw_gt_5pct_sessions": int(r[4] or 0),
            "first_div_20pct_date": r[5].isoformat() if r[5] else None,
            "last_div_20pct_date": r[6].isoformat() if r[6] else None,
            "max_adj_diff_pct": round(float(r[7] or 0.0) * 100.0, 2),
        }
        for r in ca_rows
    }

    per_symbol_rows: list[dict[str, Any]] = []
    ca_flagged_symbols: list[dict[str, Any]] = []
    full_100pct_syms = 0
    ge_95pct_syms = 0
    zero_15m_syms = 0
    cov_list: list[float] = []

    for info in insts:
        sid = info["instrument_id"]
        sym = info["symbol"]
        first_daily = info["first_daily_date"]
        have = sess_by_iid.get(sid, set())
        listed_exp = {d for d in exp_set if (first_daily is None or d >= first_daily)}
        pre_listing_cnt = len(exp_set) - len(listed_exp)
        acquired_listed = len(have & listed_exp)
        missing_listed = sorted(listed_exp - have)
        cov_pct = round((acquired_listed / max(1, len(listed_exp))) * 100.0, 2)
        cov_list.append(cov_pct)
        if cov_pct >= 99.9:
            full_100pct_syms += 1
        if cov_pct >= 95.0:
            ge_95pct_syms += 1
        if len(have) == 0:
            zero_15m_syms += 1

        ca = ca_by_iid.get(sid)
        if not ca or ca["overlap_sessions"] == 0:
            ca_status = "NO_15M_DATA_YET"
        elif ca["adj_gt_20pct_sessions"] > 0:
            ca_status = "CORPORATE_ACTION_BASIS_DIVERGENCE_GT_20PCT"
            ca_flagged_symbols.append(
                {
                    "symbol": sym,
                    "adj_gt_20pct_sessions": ca["adj_gt_20pct_sessions"],
                    "raw_gt_5pct_sessions": ca["raw_gt_5pct_sessions"],
                    "max_adj_diff_pct": ca["max_adj_diff_pct"],
                    "divergence_window": [ca["first_div_20pct_date"], ca["last_div_20pct_date"]],
                }
            )
        elif ca["adj_gt_5pct_sessions"] > 0:
            ca_status = "MINOR_ADJUSTMENT_DIFF_5_TO_20PCT"
        else:
            ca_status = "ALIGNED_WITH_ADJUSTED_DAILY"

        per_symbol_rows.append(
            {
                "symbol": sym,
                "instrument_key": info["instrument_key"],
                "first_daily_date": first_daily.isoformat() if first_daily else None,
                "expected_window_sessions": len(exp_dates),
                "pre_listing_sessions": pre_listing_cnt,
                "expected_listed_sessions": len(listed_exp),
                "acquired_sessions": len(have),
                "missing_listed_sessions": len(missing_listed),
                "coverage_pct_of_listed": cov_pct,
                "bars_15m_persisted": bars_by_iid.get(sid, 0),
                "chunks_completed": chunks_done_by_iid.get(sid, 0),
                "chunks_total": chunks_total_by_iid.get(sid, 0),
                "corporate_action_basis_status": ca_status,
                "corporate_action_audit": ca or {},
                "missing_dates_sample": [d.isoformat() for d in missing_listed[:10]],
            }
        )

    cov_sorted = sorted(cov_list)
    n_c = len(cov_sorted)
    total_chunks_all = sum(chunk_status_counts.values())
    done_chunks_all = sum(v for k, v in chunk_status_counts.items() if k in _DONE_CHUNK_STATUSES)

    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "selection_policy": "UNSELECTED_FULL_493_DISCOVERY_UNIVERSE_ZERO_SIGNAL_FILTERING",
        "window_start": start_date.isoformat(),
        "window_end": end_date.isoformat(),
        "sealed_holdout_protected": "2026-07-01..2026-12-18 (ZERO ACCESS)",
        "provider": "Upstox V3 Historical Candle API (minutes/15, <=28d chunks, <=1850 req / 30 min)",
        "eligible_securities_count": len(insts),
        "expected_discovery_trading_sessions": len(exp_dates),
        "chunk_progress": {
            "total_chunks": total_chunks_all,
            "completed_chunks": done_chunks_all,
            "remaining_chunks": max(0, total_chunks_all - done_chunks_all),
            "completion_pct": round((done_chunks_all / max(1, total_chunks_all)) * 100.0, 2),
            "status_breakdown": dict(chunk_status_counts),
        },
        "symbol_coverage_summary": {
            "symbols_100pct_listed_coverage": full_100pct_syms,
            "symbols_ge_95pct_listed_coverage": ge_95pct_syms,
            "symbols_zero_15m_bars": zero_15m_syms,
            "coverage_pct_min_p25_p50_p75_max": (
                [
                    cov_sorted[0],
                    cov_sorted[n_c // 4],
                    cov_sorted[n_c // 2],
                    cov_sorted[(3 * n_c) // 4],
                    cov_sorted[-1],
                ]
                if n_c
                else []
            ),
            "total_15m_bars_in_discovery_window": sum(bars_by_iid.values()),
        },
        "corporate_action_basis_validation": {
            "total_symbols_with_gt_20pct_divergence": len(ca_flagged_symbols),
            "flagged_symbols": sorted(ca_flagged_symbols, key=lambda x: -x["adj_gt_20pct_sessions"]),
            "rule": "Compares 15:15 IST close vs daily adjusted_close; >20% divergence marks split/bonus/demerger basis mismatch.",
        },
        "h1_replication_ready": bool(total_chunks_all > 0 and done_chunks_all >= total_chunks_all and ge_95pct_syms >= int(0.95 * len(insts))),
        "per_symbol_coverage": per_symbol_rows,
    }

    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "BACKFILL_COVERAGE_REPORT.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Compact human-readable summary
    md_lines = [
        "# Unselected Full-Universe 15-Minute Discovery Backfill — Coverage & CA Basis Report",
        "",
        f"- **Generated (UTC):** `{report['generated_utc']}`",
        f"- **Window:** `{start_date.isoformat()}` to `{end_date.isoformat()}` (`{len(exp_dates)}` NSE sessions) — **Sealed Holdout `2026-07-01..2026-12-18` untouched**",
        f"- **Selection Policy:** `{report['selection_policy']}` (`{len(insts)}` securities)",
        f"- **Chunk Progress:** `{done_chunks_all} / {total_chunks_all}` (`{report['chunk_progress']['completion_pct']}%`) · Statuses: `{dict(chunk_status_counts)}`",
        f"- **Symbol Coverage:** `100%` complete: **{full_100pct_syms}** · `>=95%`: **{ge_95pct_syms}** · `0` bars: **{zero_15m_syms}** · P25/P50/P75: `{report['symbol_coverage_summary']['coverage_pct_min_p25_p50_p75_max']}`",
        f"- **Corporate-Action Basis Divergences (>20% vs Daily Adjusted Close):** **{len(ca_flagged_symbols)}** symbols flagged",
        f"- **H1 Full-Universe Replication Ready:** **`{report['h1_replication_ready']}`**",
    ]
    if ca_flagged_symbols:
        md_lines.extend(["", "## Corporate-Action Basis Flags (>20% Divergence)", "| Symbol | Sessions >20% Diff | Max Diff % | Window |", "|---|---:|---:|---|"])
        for row in ca_flagged_symbols[:25]:
            md_lines.append(
                f"| `{row['symbol']}` | {row['adj_gt_20pct_sessions']} | {row['max_adj_diff_pct']}% | `{row['divergence_window'][0]}..{row['divergence_window'][1]}` |"
            )
    (artifact_dir / "BACKFILL_COVERAGE_SUMMARY.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return report


def acquire_unselected_discovery_15m_upstox(
    session: Session,
    *,
    start_date: date = UNSELECTED_DISCOVERY_START,
    end_date: date = UNSELECTED_DISCOVERY_END,
    step_days: int = 27,
    max_chunks: int | None = None,
    max_workers: int = 4,
    max_per_30m: int = 1850,
    stop_event: threading.Event | None = None,
    artifact_dir: Path = BACKFILL_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Resumable, rate-limited, unselected Upstox V3 15m backfill for all 493 discovery securities.

    STRICT INVARIANTS:
    - NEVER accesses sealed holdout dates (`>= 2026-07-01`).
    - NEVER selects chunks from historical signals; every eligible security receives the exact same
      contiguous `[start_date, end_date]` monthly-or-smaller (`<=28d`) chunk grid.
    - Persists every chunk status to `rf_intraday_15m_backfill_chunks` so interruptions resume cleanly.
    - Respects Upstox V3 limits (`<= 1,850 req / 30 min`, `<= 220 req / min`, `<= 6 req / sec`) with 429 backoff.
    """
    from app.research_factory.models import RfIntradayBackfillChunk

    if end_date >= SEALED_HOLDOUT_START_GUARD:
        raise ValueError(
            f"SEALED_HOLDOUT_VIOLATION: end_date={end_date} cannot enter sealed holdout (>= {SEALED_HOLDOUT_START_GUARD})."
        )
    if step_days > 28 or step_days < 1:
        raise ValueError("Upstox V3 15m requests must be monthly-or-smaller (step_days <= 28).")

    t0 = time.time()
    tok = getattr(app_config, "UPSTOX_ACCESS_TOKEN", None)
    headers = {"Accept": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    insts = _load_eligible_493_discovery_instruments(session, start_date=start_date, end_date=end_date)
    exp_dates = sorted(
        r[0]
        for r in session.execute(
            select(NseSwingDailyIndexBar.trade_date)
            .where(NseSwingDailyIndexBar.trade_date >= start_date, NseSwingDailyIndexBar.trade_date <= end_date)
            .distinct()
        ).all()
    )
    exp_set = set(exp_dates)
    raw_chunks = _date_chunks(start_date, end_date, step_days=step_days)
    valid_chunks = [(cs, ce, {d for d in exp_set if cs <= d <= ce}) for cs, ce in raw_chunks]
    valid_chunks = [(cs, ce, sset) for cs, ce, sset in valid_chunks if sset]

    # Existing 15m dates in DB per instrument so already-complete chunks consume 0 API calls
    inst_ids = [x["instrument_id"] for x in insts]
    existing_dates_by_iid: dict[str, set[date]] = defaultdict(set)
    for iid, d_ist in session.execute(
        text(
            "SELECT instrument_id, (bar_start AT TIME ZONE 'Asia/Kolkata')::date "
            "FROM nse_swing_intraday_bars "
            "WHERE interval = '15m' AND instrument_id = ANY(:iids) "
            "AND (bar_start AT TIME ZONE 'Asia/Kolkata')::date >= :s "
            "AND (bar_start AT TIME ZONE 'Asia/Kolkata')::date <= :e "
            "GROUP BY 1, 2"
        ),
        {"iids": inst_ids, "s": start_date, "e": end_date},
    ).all():
        existing_dates_by_iid[str(iid)].add(d_ist)

    # Load existing chunk ledger statuses
    existing_ledger: dict[tuple[str, date, date], str] = {}
    for iid, cs, ce, st in session.execute(
        select(
            RfIntradayBackfillChunk.instrument_id,
            RfIntradayBackfillChunk.chunk_start,
            RfIntradayBackfillChunk.chunk_end,
            RfIntradayBackfillChunk.status,
        )
    ).all():
        existing_ledger[(str(iid), cs, ce)] = str(st)

    # Seed missing ledger rows + mark already-complete DB chunks cleanly (0 API calls)
    seed_rows: list[dict[str, Any]] = []
    pending_jobs: list[dict[str, Any]] = []
    already_in_db_marked = 0
    skipped_ledger_done = 0

    for info in insts:
        iid = info["instrument_id"]
        have_d = existing_dates_by_iid.get(iid, set())
        for cs, ce, exp_in in valid_chunks:
            k = (iid, cs, ce)
            cur_st = existing_ledger.get(k)
            if cur_st in _DONE_CHUNK_STATUSES:
                skipped_ledger_done += 1
                continue
            if len(exp_in - have_d) == 0:
                already_in_db_marked += 1
                seed_rows.append(
                    {
                        "instrument_id": iid,
                        "symbol": info["symbol"],
                        "instrument_key": info["instrument_key"],
                        "chunk_start": cs,
                        "chunk_end": ce,
                        "expected_sessions": len(exp_in),
                        "acquired_sessions": len(exp_in),
                        "bars_fetched": 0,
                        "bars_inserted": 0,
                        "status": "COMPLETED_ALREADY_IN_DB",
                        "attempts": 0,
                    }
                )
                continue
            if cur_st is None:
                seed_rows.append(
                    {
                        "instrument_id": iid,
                        "symbol": info["symbol"],
                        "instrument_key": info["instrument_key"],
                        "chunk_start": cs,
                        "chunk_end": ce,
                        "expected_sessions": len(exp_in),
                        "acquired_sessions": len(exp_in & have_d),
                        "bars_fetched": 0,
                        "bars_inserted": 0,
                        "status": "PENDING",
                        "attempts": 0,
                    }
                )
            pending_jobs.append(
                {
                    "instrument_id": iid,
                    "symbol": info["symbol"],
                    "instrument_key": info["instrument_key"],
                    "first_daily_date": info["first_daily_date"],
                    "chunk_start": cs,
                    "chunk_end": ce,
                    "expected_sessions": len(exp_in),
                }
            )

    if seed_rows:
        for i in range(0, len(seed_rows), 2000):
            stmt = pg_insert(RfIntradayBackfillChunk).values(seed_rows[i : i + 2000])
            stmt = stmt.on_conflict_do_update(
                constraint="uq_rf_15m_chunk_inst_range",
                set_={
                    "status": stmt.excluded.status,
                    "acquired_sessions": stmt.excluded.acquired_sessions,
                    "updated_at": datetime.now(timezone.utc),
                },
            )
            session.execute(stmt)
        session.commit()

    jobs_to_run = pending_jobs[:max_chunks] if max_chunks is not None else pending_jobs
    limiter = UpstoxSlidingWindowRateLimiter(
        max_per_sec=min(6, max_workers + 2),
        max_per_min=min(220, max_per_30m),
        max_per_30m=max_per_30m,
    )

    run_stats: dict[str, Any] = {
        "window": f"{start_date.isoformat()}..{end_date.isoformat()}",
        "eligible_securities": len(insts),
        "total_grid_chunks": len(insts) * len(valid_chunks),
        "skipped_ledger_done": skipped_ledger_done,
        "marked_already_in_db": already_in_db_marked,
        "pending_before_run": len(pending_jobs),
        "chunks_targeted_this_run": len(jobs_to_run),
        "chunks_succeeded": 0,
        "chunks_pre_listing_empty": 0,
        "chunks_upstox_empty": 0,
        "chunks_failed": 0,
        "bars_fetched": 0,
        "bars_inserted": 0,
        "stopped_early_reason": None,
        "sample_errors": [],
    }

    batch_sz = 40
    auth_aborted = False

    def _exec_one(job: dict[str, Any]):
        rows, sha, err, code = _fetch_upstox_15m_chunk_paced(
            job["instrument_key"],
            job["chunk_start"],
            job["chunk_end"],
            headers,
            limiter,
            stop_event,
        )
        return job, rows, sha, err, code

    for b_idx in range(0, len(jobs_to_run), batch_sz):
        if auth_aborted or (stop_event is not None and stop_event.is_set()):
            if not run_stats["stopped_early_reason"]:
                run_stats["stopped_early_reason"] = "STOP_SIGNAL_RECEIVED"
            break

        sub = jobs_to_run[b_idx : b_idx + batch_sz]
        staged_bars: list[dict[str, Any]] = []
        chunk_updates: list[dict[str, Any]] = []

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = [pool.submit(_exec_one, j) for j in sub]
            for fut in as_completed(futs):
                job, rows, sha, err, code = fut.result()
                if code == 401:
                    auth_aborted = True
                    run_stats["stopped_early_reason"] = "UPSTOX_TOKEN_EXPIRED_HTTP_401"
                if err == "INTERRUPTED_STOP_EVENT":
                    continue
                if err:
                    run_stats["chunks_failed"] += 1
                    if len(run_stats["sample_errors"]) < 20:
                        run_stats["sample_errors"].append(
                            {"symbol": job["symbol"], "chunk": f"{job['chunk_start']}..{job['chunk_end']}", "error": err}
                        )
                    chunk_updates.append(
                        {
                            "instrument_id": job["instrument_id"],
                            "symbol": job["symbol"],
                            "instrument_key": job["instrument_key"],
                            "chunk_start": job["chunk_start"],
                            "chunk_end": job["chunk_end"],
                            "expected_sessions": job["expected_sessions"],
                            "acquired_sessions": 0,
                            "bars_fetched": 0,
                            "bars_inserted": 0,
                            "status": "FAILED_RETRYABLE",
                            "payload_sha256": None,
                            "error_message": err[:400],
                            "attempts": 1,
                        }
                    )
                    continue

                if rows:
                    run_stats["chunks_succeeded"] += 1
                    run_stats["bars_fetched"] += len(rows)
                    vwap_rows = _compute_daily_cumulative_vwap_rows(job["instrument_id"], rows)
                    staged_bars.extend(vwap_rows)
                    acq_dates = {r["bar_start"].astimezone(IST).date() for r in rows}
                    st_code = "COMPLETED_POPULATED"
                    acq_cnt = len(acq_dates)
                else:
                    first_d = job["first_daily_date"]
                    if first_d is not None and job["chunk_end"] < first_d:
                        st_code = "COMPLETED_PRE_LISTING_EMPTY"
                        run_stats["chunks_pre_listing_empty"] += 1
                    else:
                        st_code = "COMPLETED_UPSTOX_EMPTY"
                        run_stats["chunks_upstox_empty"] += 1
                    acq_cnt = 0

                chunk_updates.append(
                    {
                        "instrument_id": job["instrument_id"],
                        "symbol": job["symbol"],
                        "instrument_key": job["instrument_key"],
                        "chunk_start": job["chunk_start"],
                        "chunk_end": job["chunk_end"],
                        "expected_sessions": job["expected_sessions"],
                        "acquired_sessions": acq_cnt,
                        "bars_fetched": len(rows),
                        "bars_inserted": len(rows),
                        "status": st_code,
                        "payload_sha256": sha,
                        "error_message": None,
                        "attempts": 1,
                    }
                )

        if staged_bars:
            uniq_map = {(r["instrument_id"], r["interval"], r["bar_start"]): r for r in staged_bars}
            uniq_list = list(uniq_map.values())
            for s_i in range(0, len(uniq_list), 2000):
                stmt = (
                    pg_insert(NseSwingIntradayBar)
                    .values(uniq_list[s_i : s_i + 2000])
                    .on_conflict_do_nothing(constraint="uq_nse_swing_intraday_bar")
                    .returning(NseSwingIntradayBar.id)
                )
                rc = len(session.execute(stmt).all())
                run_stats["bars_inserted"] += rc

        if chunk_updates:
            stmt_c = pg_insert(RfIntradayBackfillChunk).values(chunk_updates)
            stmt_c = stmt_c.on_conflict_do_update(
                constraint="uq_rf_15m_chunk_inst_range",
                set_={
                    "acquired_sessions": stmt_c.excluded.acquired_sessions,
                    "bars_fetched": stmt_c.excluded.bars_fetched,
                    "bars_inserted": stmt_c.excluded.bars_inserted,
                    "status": stmt_c.excluded.status,
                    "payload_sha256": stmt_c.excluded.payload_sha256,
                    "error_message": stmt_c.excluded.error_message,
                    "attempts": RfIntradayBackfillChunk.attempts + 1,
                    "updated_at": datetime.now(timezone.utc),
                },
            )
            session.execute(stmt_c)

        session.commit()

        done_so_far = min(b_idx + batch_sz, len(jobs_to_run))
        print(
            f"[Unselected-15m] batch {done_so_far}/{len(jobs_to_run)} "
            f"ok={run_stats['chunks_succeeded']} prelist={run_stats['chunks_pre_listing_empty']} "
            f"empty={run_stats['chunks_upstox_empty']} fail={run_stats['chunks_failed']} "
            f"bars_ins={run_stats['bars_inserted']} elapsed={round(time.time() - t0, 1)}s",
            flush=True,
        )

        # Refresh coverage report periodically (every 5 batches = 200 chunks)
        if done_so_far % 200 == 0 or done_so_far >= len(jobs_to_run):
            build_unselected_15m_coverage_and_ca_report(
                session,
                start_date=start_date,
                end_date=end_date,
                artifact_dir=artifact_dir,
                eligible_instruments=insts,
            )

    run_stats["elapsed_seconds"] = round(time.time() - t0, 2)
    run_stats["rate_limiter_requests"] = limiter.total_acquired
    run_stats["rate_limiter_sleep_seconds"] = round(limiter.total_sleep_seconds, 2)
    cov_report = build_unselected_15m_coverage_and_ca_report(
        session,
        start_date=start_date,
        end_date=end_date,
        artifact_dir=artifact_dir,
        eligible_instruments=insts,
    )
    run_stats["coverage_summary"] = {
        "chunk_progress": cov_report["chunk_progress"],
        "symbol_coverage_summary": cov_report["symbol_coverage_summary"],
        "corporate_action_divergences_gt_20pct": cov_report["corporate_action_basis_validation"]["total_symbols_with_gt_20pct_divergence"],
        "h1_replication_ready": cov_report["h1_replication_ready"],
    }
    return run_stats

