"""Batched Read-Only Phase 1 Data Access Layer for Phase 2 Feature Engine (ZERO N+1 Queries).

Guarantees:
- Reads ONLY persisted Phase 1 tables (`nse_swing_*`) — NEVER calls external Upstox/NSE APIs.
- Supports point-in-time index membership resolution (`as_of_date <= session_date`) so historical
  replays never suffer from survivorship bias.
- Loads all stock bars, index bars, delivery records, and intraday bars in O(1) batched SQL queries.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.services.nse_swing.adapters import normalize_symbol
from app.services.nse_swing.config_loader import ALLOWED_INDICES
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexConstituent,
    NseSwingIndexDefinition,
    NseSwingIndexSnapshot,
    NseSwingIngestionRun,
    NseSwingInstrument,
    NseSwingIntradayBar,
)
from app.services.nse_swing.universe_service import ensure_index_definitions


def load_point_in_time_universe(session: Session, session_date: date) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Return deduplicated ten-index union effective on `session_date` (point-in-time, no survivorship bias).

    Falls back to active snapshots only when no historical snapshot has `as_of_date <= session_date`.
    Returns `(members_list, snapshot_ids_by_index_code)`.
    """
    idx_defs = ensure_index_definitions(session)
    id_to_code = {v.id: k for k, v in idx_defs.items()}

    # Load all imported snapshots in a single batched query
    all_snaps = session.scalars(
        select(NseSwingIndexSnapshot)
        .where(
            NseSwingIndexSnapshot.index_id.in_(list(id_to_code.keys())),
            NseSwingIndexSnapshot.status == "IMPORTED",
        )
        .order_by(desc(NseSwingIndexSnapshot.as_of_date), desc(NseSwingIndexSnapshot.observed_at))
    ).all()

    chosen_snap_by_idx: dict[str, NseSwingIndexSnapshot] = {}
    for snap in all_snaps:
        code = id_to_code.get(snap.index_id)
        if not code or code in chosen_snap_by_idx:
            continue
        if snap.as_of_date is not None and snap.as_of_date <= session_date:
            chosen_snap_by_idx[code] = snap

    # Fallback to active snapshot if no dated snapshot <= session_date (e.g., initial single snapshot backfill)
    for snap in all_snaps:
        code = id_to_code.get(snap.index_id)
        if code and code not in chosen_snap_by_idx and snap.is_active:
            chosen_snap_by_idx[code] = snap

    if not chosen_snap_by_idx:
        return [], {}

    snap_ids = [s.id for s in chosen_snap_by_idx.values()]
    snap_id_map = {code: s.id for code, s in chosen_snap_by_idx.items()}

    const_rows = session.scalars(
        select(NseSwingIndexConstituent).where(NseSwingIndexConstituent.snapshot_id.in_(snap_ids))
    ).all()

    instr_ids = {r.instrument_id for r in const_rows if r.instrument_id}
    instr_map = (
        {
            i.id: i
            for i in session.scalars(select(NseSwingInstrument).where(NseSwingInstrument.id.in_(instr_ids))).all()
        }
        if instr_ids
        else {}
    )

    dedup: dict[str, dict[str, Any]] = {}
    for row in const_rows:
        code = id_to_code.get(row.index_id, "")
        if not code:
            continue
        if row.instrument_id and row.instrument_id in instr_map:
            instr = instr_map[row.instrument_id]
            skey = instr.id
            entry = dedup.get(skey)
            if entry is None:
                entry = {
                    "security_key": skey,
                    "instrument_id": instr.id,
                    "symbol": instr.trading_symbol,
                    "source_symbol": instr.source_symbol or row.source_symbol,
                    "company_name": instr.company_name,
                    "exchange": instr.exchange,
                    "isin": instr.isin,
                    "series": instr.series,
                    "security_type": instr.security_type or "EQUITY",
                    "industry": row.industry or instr.industry,
                    "provider_instrument_key": instr.provider_instrument_key,
                    "tick_size": float(instr.tick_size) if instr.tick_size else 0.05,
                    "lot_size": instr.lot_size or 1,
                    "instrument_status": instr.instrument_status,
                    "memberships": [],
                }
                dedup[skey] = entry
            if code not in entry["memberships"]:
                entry["memberships"].append(code)
            if not entry["industry"] and row.industry:
                entry["industry"] = row.industry
        else:
            sym = normalize_symbol(row.source_symbol)
            skey = f"UNRESOLVED:{sym}:{row.source_isin or ''}"
            entry = dedup.get(skey)
            if entry is None:
                entry = {
                    "security_key": skey,
                    "instrument_id": None,
                    "symbol": sym,
                    "source_symbol": row.source_symbol,
                    "company_name": row.source_company_name or sym,
                    "exchange": "NSE",
                    "isin": row.source_isin,
                    "series": row.source_series or "UNKNOWN",
                    "security_type": "UNRESOLVED",
                    "industry": row.industry,
                    "provider_instrument_key": None,
                    "tick_size": 0.05,
                    "lot_size": 1,
                    "instrument_status": "UNRESOLVED_INSTRUMENT",
                    "memberships": [],
                }
                dedup[skey] = entry
            if code not in entry["memberships"]:
                entry["memberships"].append(code)

    out = list(dedup.values())
    for item in out:
        item["memberships"].sort(key=lambda c: ALLOWED_INDICES.index(c) if c in ALLOWED_INDICES else 99)
    out.sort(key=lambda x: x["symbol"])
    return out, snap_id_map


def load_batched_phase1_inputs(
    session: Session,
    *,
    session_date: date,
    instrument_ids: list[str],
    lookback_calendar_days: int = 520,
) -> dict[str, Any]:
    """Load all index bars, stock daily bars, delivery rows, and latest Phase 1 ingestion run in O(1) queries."""
    from datetime import timedelta

    earliest_date = session_date - timedelta(days=lookback_calendar_days)
    idx_defs = ensure_index_definitions(session)
    id_to_code = {v.id: k for k, v in idx_defs.items()}

    # 1. All 10 index bars in ONE query
    idx_rows = session.scalars(
        select(NseSwingDailyIndexBar)
        .where(
            NseSwingDailyIndexBar.index_id.in_(list(id_to_code.keys())),
            NseSwingDailyIndexBar.interval == "1d",
            NseSwingDailyIndexBar.trade_date >= earliest_date,
            NseSwingDailyIndexBar.trade_date <= session_date,
        )
        .order_by(NseSwingDailyIndexBar.index_id.asc(), NseSwingDailyIndexBar.trade_date.asc())
    ).all()

    index_bars_by_code: dict[str, list[dict[str, Any]]] = {c: [] for c in ALLOWED_INDICES}
    for r in idx_rows:
        code = id_to_code.get(r.index_id)
        if not code:
            continue
        index_bars_by_code[code].append({
            "trade_date": r.trade_date,
            "open": float(r.open),
            "high": float(r.high),
            "low": float(r.low),
            "close": float(r.close),
            "volume": int(r.volume or 0),
            "source_id": r.source_id,
            "quality_status": r.quality_status,
            "raw_record_hash": r.raw_record_hash,
        })

    # 2. All stock daily bars in chunked IN batches (avoids SQLite 999 bind parameter limit)
    stock_bars_by_id: dict[str, list[dict[str, Any]]] = {iid: [] for iid in instrument_ids}
    delivery_by_id: dict[str, list[dict[str, Any]]] = {iid: [] for iid in instrument_ids}

    chunk_size = 400
    for i in range(0, len(instrument_ids), chunk_size):
        chunk = instrument_ids[i : i + chunk_size]
        s_rows = session.scalars(
            select(NseSwingDailyStockBar)
            .where(
                NseSwingDailyStockBar.instrument_id.in_(chunk),
                NseSwingDailyStockBar.interval == "1d",
                NseSwingDailyStockBar.trade_date >= earliest_date,
                NseSwingDailyStockBar.trade_date <= session_date,
            )
            .order_by(NseSwingDailyStockBar.instrument_id.asc(), NseSwingDailyStockBar.trade_date.asc())
        ).all()
        for r in s_rows:
            stock_bars_by_id[r.instrument_id].append({
                "trade_date": r.trade_date,
                "open": float(r.open),
                "high": float(r.high),
                "low": float(r.low),
                "close": float(r.close),
                "adjusted_open": float(r.adjusted_open) if r.adjusted_open is not None else None,
                "adjusted_high": float(r.adjusted_high) if r.adjusted_high is not None else None,
                "adjusted_low": float(r.adjusted_low) if r.adjusted_low is not None else None,
                "adjusted_close": float(r.adjusted_close) if r.adjusted_close is not None else None,
                "adjustment_status": r.adjustment_status,
                "volume": int(r.volume),
                "turnover": float(r.turnover) if r.turnover is not None else None,
                "source_id": r.source_id,
                "quality_status": r.quality_status,
                "raw_record_hash": r.raw_record_hash,
                "correction_count": r.correction_count,
            })

        # 3. All delivery rows in chunked IN batches (only last 120 calendar days needed for 60D median)
        deliv_earliest = session_date - timedelta(days=140)
        d_rows = session.scalars(
            select(NseSwingDailyDelivery)
            .where(
                NseSwingDailyDelivery.instrument_id.in_(chunk),
                NseSwingDailyDelivery.trade_date >= deliv_earliest,
                NseSwingDailyDelivery.trade_date <= session_date,
            )
            .order_by(NseSwingDailyDelivery.instrument_id.asc(), NseSwingDailyDelivery.trade_date.asc())
        ).all()
        for r in d_rows:
            delivery_by_id[r.instrument_id].append({
                "trade_date": r.trade_date,
                "total_traded_quantity": int(r.total_traded_quantity),
                "deliverable_quantity": int(r.deliverable_quantity),
                "published_delivery_pct": r.published_delivery_pct,
                "calculated_delivery_pct": r.calculated_delivery_pct,
                "delivery_pct": r.delivery_pct,
                "source_id": r.source_id,
                "quality_status": r.quality_status,
                "raw_record_hash": r.raw_record_hash,
            })

    # 4. Latest Phase 1 ingestion run watermark
    latest_p1_run = session.scalar(
        select(NseSwingIngestionRun)
        .where(NseSwingIngestionRun.target_trade_date <= session_date)
        .order_by(desc(NseSwingIngestionRun.started_at))
        .limit(1)
    )

    return {
        "index_id_by_code": {code: d.id for code, d in idx_defs.items()},
        "index_bars_by_code": index_bars_by_code,
        "stock_bars_by_id": stock_bars_by_id,
        "delivery_by_id": delivery_by_id,
        "phase1_run_id": latest_p1_run.id if latest_p1_run else None,
    }


def load_batched_intraday_bars(
    session: Session,
    *,
    instrument_ids: list[str],
    session_date: date,
    interval: str = "15m",
    prior_calendar_days: int = 30,
) -> dict[str, dict[date, list[dict[str, Any]]]]:
    """Load persisted Phase 1 intraday bars for bounded candidate set in O(1) queries."""
    from datetime import timedelta, timezone

    if not instrument_ids:
        return {}
    start_dt = datetime.combine(session_date - timedelta(days=prior_calendar_days), datetime.min.time(), tzinfo=timezone.utc)
    end_dt = datetime.combine(session_date + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)

    rows = session.scalars(
        select(NseSwingIntradayBar)
        .where(
            NseSwingIntradayBar.instrument_id.in_(instrument_ids),
            NseSwingIntradayBar.interval == interval,
            NseSwingIntradayBar.bar_start >= start_dt,
            NseSwingIntradayBar.bar_start <= end_dt,
        )
        .order_by(NseSwingIntradayBar.instrument_id.asc(), NseSwingIntradayBar.bar_start.asc())
    ).all()

    from app.services.nse_swing.calendar_service import IST

    out: dict[str, dict[date, list[dict[str, Any]]]] = {iid: {} for iid in instrument_ids}
    for r in rows:
        dt_ist = r.bar_start.astimezone(IST) if r.bar_start.tzinfo else r.bar_start.replace(tzinfo=IST)
        out[r.instrument_id].setdefault(dt_ist.date(), []).append({
            "id": r.id,
            "bar_start": r.bar_start,
            "open": float(r.open),
            "high": float(r.high),
            "low": float(r.low),
            "close": float(r.close),
            "volume": int(r.volume),
            "vwap": float(r.vwap) if r.vwap is not None else None,
            "vwap_source": r.vwap_source,
            "source_id": r.source_id,
        })
    return out
