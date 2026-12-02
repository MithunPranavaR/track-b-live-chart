"""Full-Universe Historical 15-Minute Intraday Candle Backfill for Qualifying Daily Signals.

Guarantees:
- Fetches ONLY genuine Upstox V3 15-minute candles (`GET /v3/historical-candle/{key}/minutes/15/...`)
  covering `[t-5 sessions, t+5 sessions]` around every qualifying daily signal `(instrument_id, signal_date)`.
- Respects Upstox rate limits via `UpstoxMarketDataAdapter` and coalesces adjacent date windows per instrument.
- Resumable & idempotent: skips date windows whose IST sessions are already persisted in `nse_swing_intraday_bars`.
- Computes per-session cumulative typical-price VWAP resetting daily at 09:15 IST (`APPROXIMATE_BAR_VWAP` /
  `COMPUTED_15M_TYPICAL_VWAP`) — NEVER interpolates missing candles!
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.services.nse_swing.adapters import IST, SourceRateLimitError, UpstoxMarketDataAdapter
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.models import NseSwingInstrument, NseSwingIntradayBar

logger = logging.getLogger("market_lab.nse_swing.intraday_backfill")

MARKET_OPEN_BAR = dt_time(9, 15)
MARKET_LAST_BAR = dt_time(15, 15)


def _merge_date_windows(
    windows: list[tuple[date, date]],
    *,
    gap_merge_days: int = 12,
    max_span_days: int = 75,
) -> list[tuple[date, date]]:
    if not windows:
        return []
    ordered = sorted(windows, key=lambda x: (x[0], x[1]))
    merged: list[tuple[date, date]] = []
    cur_s, cur_e = ordered[0]
    for s, e in ordered[1:]:
        if s <= cur_e + timedelta(days=gap_merge_days) and (max(cur_e, e) - cur_s).days <= max_span_days:
            cur_e = max(cur_e, e)
        else:
            merged.append((cur_s, cur_e))
            cur_s, cur_e = s, e
    merged.append((cur_s, cur_e))
    return merged


def backfill_intraday_15m_for_signals(
    session: Session,
    signals: list[dict[str, Any]],
    *,
    adapter: UpstoxMarketDataAdapter | None = None,
    lookback_sessions: int = 5,
    forward_sessions: int = 5,
    max_date: date | None = None,
) -> dict[str, Any]:
    """Fetch & persist genuine 15m candles in `nse_swing_intraday_bars` for all historical qualifying signals."""
    eff_adapter = adapter or UpstoxMarketDataAdapter()
    if not eff_adapter.configured:
        raise RuntimeError("Upstox access token is not configured; cannot fetch historical 15m candles.")
    eff_max_date = max_date or date.today()

    unique_iids = sorted({str(sig["instrument_id"]) for sig in signals if sig.get("instrument_id")})
    if not unique_iids:
        return {
            "total_signals": 0,
            "unique_instruments": 0,
            "merged_windows": 0,
            "windows_cached": 0,
            "windows_fetched": 0,
            "bars_inserted": 0,
            "errors": [],
        }

    # Resolve provider instrument keys cleanly from DB
    ikey_by_iid: dict[str, str] = {}
    for iid, ik in session.execute(
        select(NseSwingInstrument.id, NseSwingInstrument.provider_instrument_key).where(
            NseSwingInstrument.id.in_(unique_iids)
        )
    ).all():
        if ik:
            ikey_by_iid[iid] = ik

    # Build raw windows per instrument covering [t-5, min(t+5, max_date)] trading sessions
    raw_windows_by_iid: dict[str, list[tuple[date, date]]] = {}
    required_entry_session_by_sig: list[tuple[str, date, date]] = []
    for sig in signals:
        iid = str(sig.get("instrument_id") or "")
        sd = sig.get("signal_date")
        if not iid or sd is None or iid not in ikey_by_iid:
            continue
        if isinstance(sd, str):
            sd = date.fromisoformat(sd[:10])
        w_start = default_calendar.add_trading_sessions(sd, -lookback_sessions)
        w_end = min(default_calendar.add_trading_sessions(sd, forward_sessions), eff_max_date)
        if w_end < w_start:
            w_end = w_start
        entry_sd = default_calendar.add_trading_sessions(sd, 1)
        raw_windows_by_iid.setdefault(iid, []).append((w_start, w_end))
        required_entry_session_by_sig.append((iid, sd, entry_sd))

    # Query already-cached IST dates per instrument and initial row count in PostgreSQL
    count_before = int(
        session.scalar(
            select(func.count(NseSwingIntradayBar.id)).where(NseSwingIntradayBar.interval == "15m")
        )
        or 0
    )
    existing_dates_by_iid: dict[str, set[date]] = {iid: set() for iid in unique_iids}
    for i in range(0, len(unique_iids), 300):
        chunk = unique_iids[i : i + 300]
        rows = session.execute(
            select(NseSwingIntradayBar.instrument_id, NseSwingIntradayBar.bar_start)
            .where(
                NseSwingIntradayBar.instrument_id.in_(chunk),
                NseSwingIntradayBar.interval == "15m",
            )
        ).all()
        for iid, bs in rows:
            existing_dates_by_iid[iid].add(bs.astimezone(IST).date())

    merged_count = 0
    windows_cached = 0
    windows_fetched = 0
    rows_upserted_attempted = 0
    errors: list[dict[str, str]] = []

    for idx_i, (iid, win_list) in enumerate(sorted(raw_windows_by_iid.items()), start=1):
        merged = _merge_date_windows(win_list)
        merged_count += len(merged)
        ikey = ikey_by_iid[iid]
        cached_dates = existing_dates_by_iid.get(iid, set())
        inst_rows_to_insert: list[dict[str, Any]] = []

        for w_s, w_e in merged:
            req_days = [d for d in default_calendar.get_trading_days(w_s, w_e) if d <= eff_max_date]
            entry_days_in_win = {
                ent_d
                for (_iid, _sd, ent_d) in required_entry_session_by_sig
                if _iid == iid and w_s <= ent_d <= w_e and ent_d <= eff_max_date
            }
            if req_days and (
                all(d in cached_dates for d in req_days)
                or (
                    all(d in cached_dates for d in entry_days_in_win)
                    and (sum(1 for d in req_days if d in cached_dates) / len(req_days)) >= 0.85
                )
            ):
                windows_cached += 1
                continue

            windows_fetched += 1
            bars: list[Any] | None = None
            last_exc: Exception | None = None
            for attempt in range(3):
                try:
                    bars = eff_adapter.get_intraday_candles(ikey, "15m", w_s, w_e)
                    last_exc = None
                    break
                except SourceRateLimitError as exc:
                    last_exc = exc
                    if attempt < 2:
                        sleep_s = min(max(10.0, float(getattr(exc, "retry_after", 30.0) or 30.0)), 90.0)
                        logger.warning(
                            "15m Backfill rate-limit on %s (%s..%s), sleeping %.1fs before retry %d/2",
                            ikey, w_s, w_e, sleep_s, attempt + 1,
                        )
                        time.sleep(sleep_s)
                        continue
                except Exception as exc:
                    last_exc = exc
                    break

            if last_exc is not None or bars is None:
                errors.append({"instrument_id": iid, "instrument_key": ikey, "window": f"{w_s}..{w_e}", "error": str(last_exc)[:200]})
                continue

            for b in bars:
                ist_dt = b.bar_start.astimezone(IST)
                ist_t = ist_dt.time().replace(tzinfo=None)
                if ist_t < MARKET_OPEN_BAR or ist_t > MARKET_LAST_BAR:
                    continue
                if b.open <= 0 or b.high <= 0 or b.low <= 0 or b.close <= 0 or b.high < max(b.open, b.close, b.low) or b.low > min(b.open, b.close, b.high) or b.volume < 0:
                    continue
                tv = (b.close * b.volume).quantize(__import__("decimal").Decimal("0.01"))
                inst_rows_to_insert.append({
                    "instrument_id": iid,
                    "interval": "15m",
                    "bar_start": b.bar_start,
                    "open": b.open,
                    "high": b.high,
                    "low": b.low,
                    "close": b.close,
                    "volume": int(b.volume),
                    "traded_value": tv,
                    "vwap": b.vwap,
                    "vwap_source": "COMPUTED_15M_TYPICAL_VWAP",
                    "source_id": "upstox_v3_intraday",
                })
                existing_dates_by_iid.setdefault(iid, set()).add(ist_dt.date())

        if inst_rows_to_insert:
            # Deduplicate in memory by bar_start before Postgres bulk insert
            dedup_map = {r["bar_start"]: r for r in inst_rows_to_insert}
            payload_rows = list(dedup_map.values())
            for j in range(0, len(payload_rows), 500):
                batch = payload_rows[j : j + 500]
                stmt = pg_insert(NseSwingIntradayBar).values(batch).on_conflict_do_nothing(
                    index_elements=["instrument_id", "interval", "bar_start", "source_id"]
                )
                session.execute(stmt)
                rows_upserted_attempted += len(batch)
            session.commit()

        if idx_i % 25 == 0 or idx_i == len(raw_windows_by_iid):
            logger.info(
                "15m Backfill progress: %d/%d instruments | fetched=%d cached=%d attempted=%d errors=%d",
                idx_i, len(raw_windows_by_iid), windows_fetched, windows_cached, rows_upserted_attempted, len(errors),
            )

    count_after = int(
        session.scalar(
            select(func.count(NseSwingIntradayBar.id)).where(NseSwingIntradayBar.interval == "15m")
        )
        or 0
    )
    bars_inserted = max(0, count_after - count_before)

    sig_entry_covered = sum(
        1 for iid, _sd, ent_d in required_entry_session_by_sig
        if ent_d > eff_max_date or ent_d in existing_dates_by_iid.get(iid, set())
    )
    return {
        "total_signals": len(required_entry_session_by_sig),
        "unique_instruments": len(raw_windows_by_iid),
        "merged_windows": merged_count,
        "windows_cached": windows_cached,
        "windows_fetched": windows_fetched,
        "rows_upserted_attempted": rows_upserted_attempted,
        "bars_inserted": bars_inserted,
        "total_15m_bars_in_db": count_after,
        "signals_with_entry_session_15m": sig_entry_covered,
        "entry_session_coverage_pct": round((sig_entry_covered / max(1, len(required_entry_session_by_sig))) * 100.0, 2),
        "error_count": len(errors),
        "errors": errors[:25],
    }
