"""Universe-Wide Multibagger Data-Quality Audit Engine (`mb_data_quality_flags`).

Checks EVERY company in `mb_daily_prices` against official `mb_company_master`,
`mb_corporate_actions`, and `mb_demerger_links` for:
1. `PRE_LISTING_PHANTOM_BAR`: provider bars before official NSE `listing_date` (e.g., MAZDOCK 2017-18 artifacts).
   Automatically purged from `mb_daily_prices` and logged explicitly!
2. `INVALID_OHLCV`: zero/negative prices, `low > min(open, close)`, `high < max(open, close)`, negative volume.
3. `CALENDAR_GAP_GT_15D`: trading gaps >15 calendar days (suspensions or missing provider history).
4. `UNEXPLAINED_JUMP_GT_40PCT`: single-day return >+40% or <-40% not explained by any SPLIT/BONUS/DEMERGER/RIGHTS
   within ±5 calendar days (for stocks >= ₹5). Never silently repaired!
5. `UNRESOLVED_DEMERGER_GAP`: unadjusted demerger action with no linked successor company valuation.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.multibagger.models import (
    MbCompanyMaster,
    MbCorporateAction,
    MbDailyPrice,
    MbDataQualityFlag,
    MbDemergerLink,
)

MB_ARTIFACT_DIR = Path(__file__).resolve().parents[3] / "artifacts" / "multibagger"


def run_universe_data_quality_audit(
    session: Session,
    *,
    company_ids: list[str] | None = None,
    strip_pre_listing_bars: bool = True,
    write_artifact: bool = True,
) -> dict[str, Any]:
    """Run automated data-quality checks across the entire ingested Multibagger universe."""
    q_co = select(MbCompanyMaster).where(MbCompanyMaster.listing_segment != "INDEX")
    if company_ids:
        q_co = q_co.where(MbCompanyMaster.company_id.in_(company_ids))
    companies = list(session.scalars(q_co).all())
    co_map = {c.company_id: c for c in companies}

    ca_dates_by_co: dict[str, list[date]] = defaultdict(list)
    demerger_cas_by_co: dict[str, list[MbCorporateAction]] = defaultdict(list)
    for ca in session.scalars(
        select(MbCorporateAction).where(MbCorporateAction.action_type.in_(["SPLIT", "BONUS", "DEMERGER", "RIGHTS"]))
    ).all():
        ca_dates_by_co[ca.company_id].append(ca.ex_date)
        if ca.action_type == "DEMERGER":
            demerger_cas_by_co[ca.company_id].append(ca)

    linked_demergers: set[tuple[str, date]] = set()
    for dl in session.scalars(select(MbDemergerLink)).all():
        if dl.valuation_status != "UNVALUED_EXCLUDED":
            linked_demergers.add((dl.parent_company_id, dl.ex_date))

    flags_to_upsert: list[dict[str, Any]] = []
    counts_by_type: dict[str, int] = defaultdict(int)
    counts_by_year: dict[str, int] = defaultdict(int)
    companies_with_prices = 0
    total_bars_audited = 0
    total_pre_listing_stripped = 0

    for cid, co in co_map.items():
        bars = list(
            session.execute(
                select(
                    MbDailyPrice.id,
                    MbDailyPrice.trade_date,
                    MbDailyPrice.open,
                    MbDailyPrice.high,
                    MbDailyPrice.low,
                    MbDailyPrice.close,
                    MbDailyPrice.volume,
                )
                .where(
                    MbDailyPrice.company_id == cid,
                    MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED",
                )
                .order_by(MbDailyPrice.trade_date.asc())
            ).all()
        )
        if not bars:
            continue
        companies_with_prices += 1
        total_bars_audited += len(bars)

        list_d = co.listing_date
        ca_dates = ca_dates_by_co.get(cid, [])
        clean_bars: list[tuple[date, float]] = []
        pre_listing_ids: list[int] = []
        pre_listing_first: date | None = None
        pre_listing_count = 0

        for bid, td, o, h, l, cl, v in bars:
            if list_d is not None and td < list_d:
                pre_listing_ids.append(bid)
                pre_listing_count += 1
                if pre_listing_first is None:
                    pre_listing_first = td
                continue

            if o <= 0 or h <= 0 or l <= 0 or cl <= 0 or l > min(o, cl) + 1e-3 or h + 1e-3 < max(o, cl) or (v or 0) < 0:
                flags_to_upsert.append({
                    "company_id": cid,
                    "symbol": co.current_symbol,
                    "trade_date": td,
                    "flag_type": "INVALID_OHLCV",
                    "severity": "BLOCKING",
                    "resolved_action": "FLAGGED_INVALID_OHLCV",
                    "detail_json": json.dumps({"open": o, "high": h, "low": l, "close": cl, "volume": v}),
                })
                counts_by_type["INVALID_OHLCV"] += 1
                counts_by_year[str(td.year)] += 1
                continue

            clean_bars.append((td, float(cl)))

        if pre_listing_count > 0 and pre_listing_first is not None:
            if strip_pre_listing_bars and pre_listing_ids:
                session.execute(delete(MbDailyPrice).where(MbDailyPrice.id.in_(pre_listing_ids)))
                total_pre_listing_stripped += len(pre_listing_ids)
            flags_to_upsert.append({
                "company_id": cid,
                "symbol": co.current_symbol,
                "trade_date": pre_listing_first,
                "flag_type": "PRE_LISTING_PHANTOM_BAR",
                "severity": "WARNING",
                "resolved_action": "STRIPPED_PRE_LISTING_ARTIFACTS" if strip_pre_listing_bars else "LOGGED_ONLY",
                "detail_json": json.dumps({
                    "listing_date": list_d.isoformat() if list_d else None,
                    "phantom_bars_count": pre_listing_count,
                    "stripped_from_db": strip_pre_listing_bars,
                }),
            })
            counts_by_type["PRE_LISTING_PHANTOM_BAR"] += 1
            counts_by_year[str(pre_listing_first.year)] += 1

        for i in range(1, len(clean_bars)):
            prev_d, prev_cl = clean_bars[i - 1]
            cur_d, cur_cl = clean_bars[i]
            gap_days = (cur_d - prev_d).days
            if gap_days > 15:
                flags_to_upsert.append({
                    "company_id": cid,
                    "symbol": co.current_symbol,
                    "trade_date": cur_d,
                    "flag_type": "CALENDAR_GAP_GT_15D",
                    "severity": "WARNING" if gap_days <= 60 else "BLOCKING",
                    "resolved_action": "DISCLOSED_TRADING_GAP",
                    "detail_json": json.dumps({"prev_date": prev_d.isoformat(), "cur_date": cur_d.isoformat(), "gap_days": gap_days}),
                })
                counts_by_type["CALENDAR_GAP_GT_15D"] += 1
                counts_by_year[str(cur_d.year)] += 1

            if prev_cl >= 5.0 and cur_cl > 0:
                ret = (cur_cl / prev_cl) - 1.0
                if abs(ret) > 0.40:
                    near_ca = any(abs((cur_d - cd).days) <= 5 for cd in ca_dates)
                    if not near_ca:
                        flags_to_upsert.append({
                            "company_id": cid,
                            "symbol": co.current_symbol,
                            "trade_date": cur_d,
                            "flag_type": "UNEXPLAINED_JUMP_GT_40PCT",
                            "severity": "WARNING",
                            "resolved_action": "FLAGGED_FOR_REVIEW_NEVER_FABRICATED",
                            "detail_json": json.dumps({
                                "prev_date": prev_d.isoformat(),
                                "prev_close": prev_cl,
                                "cur_close": cur_cl,
                                "pct_change": round(ret * 100.0, 2),
                            }),
                        })
                        counts_by_type["UNEXPLAINED_JUMP_GT_40PCT"] += 1
                        counts_by_year[str(cur_d.year)] += 1

        for dca in demerger_cas_by_co.get(cid, []):
            has_link = (cid, dca.ex_date) in linked_demergers
            if not dca.included_in_upstox_price and not has_link:
                flags_to_upsert.append({
                    "company_id": cid,
                    "symbol": co.current_symbol,
                    "trade_date": dca.ex_date,
                    "flag_type": "UNRESOLVED_DEMERGER_GAP",
                    "severity": "BLOCKING",
                    "resolved_action": "EXCLUDED_FROM_COHORTS_UNTIL_LINKED",
                    "detail_json": json.dumps({"subject": dca.subject_raw, "included_in_upstox": dca.included_in_upstox_price}),
                })
                counts_by_type["UNRESOLVED_DEMERGER_GAP"] += 1
                counts_by_year[str(dca.ex_date.year)] += 1

    # Deduplicate by (company_id, trade_date, flag_type)
    dedup_map: dict[tuple[str, date, str], dict[str, Any]] = {}
    for f in flags_to_upsert:
        dedup_map[(f["company_id"], f["trade_date"], f["flag_type"])] = f
    dedup_flags = list(dedup_map.values())

    for i in range(0, len(dedup_flags), 500):
        chunk = dedup_flags[i : i + 500]
        ins = pg_insert(MbDataQualityFlag).values(chunk)
        stmt = ins.on_conflict_do_update(
            constraint="uq_mb_dq_flag_key",
            set_={
                "severity": ins.excluded.severity,
                "resolved_action": ins.excluded.resolved_action,
                "detail_json": ins.excluded.detail_json,
            },
        )
        session.execute(stmt)
    session.commit()

    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "companies_evaluated": len(co_map),
        "companies_with_prices": companies_with_prices,
        "total_bars_audited": total_bars_audited,
        "total_pre_listing_bars_stripped": total_pre_listing_stripped,
        "total_flags_logged": len(dedup_flags),
        "flags_by_type": dict(sorted(counts_by_type.items())),
        "flags_by_year": dict(sorted(counts_by_year.items())),
    }
    if write_artifact:
        MB_ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
        (MB_ARTIFACT_DIR / "UNIVERSE_DQ_AUDIT_SUMMARY.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
