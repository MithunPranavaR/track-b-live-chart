"""Workstream 6 — Immutable Prospective Multibagger Tracking Ledger & Multi-Horizon Evaluator.

STRICT GOVERNANCE:
- Every screening date appends immutable candidate records to `mb_prospective_ledger` using
  `ON CONFLICT DO NOTHING` — past candidate scores, valuations, analogues, and verdicts are
  NEVER overwritten or back-edited!
- Evaluates realized performance across 1, 3, 6, 12, 24, 36, and 60-month horizons where matured:
  returns vs Nifty 500, returns vs sector median, max drawdown, capital destruction (<-50%),
  2x/3x/5x outcomes, failures (<1x), and rank stability.
- Horizons that have not yet reached maturity are explicitly reported as `PENDING_MATURATION`
  (never fabricated!).
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
from sqlalchemy import desc, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.multibagger.models import (
    MbAuditRun,
    MbCandidateSnapshot,
    MbDailyPrice,
    MbProspectiveEvaluation,
    MbProspectiveLedger,
)
from app.services.nse_swing.calendar_service import IST

PROSPECTIVE_HORIZONS_MONTHS = (1, 3, 6, 12, 24, 36, 60)


def _add_months(d: date, months: int) -> date:
    y = d.year + (d.month - 1 + months) // 12
    m = ((d.month - 1 + months) % 12) + 1
    day = min(d.day, 28)
    return date(y, m, day)


def record_prospective_snapshot(
    session: Session,
    *,
    scan_run_id: str | None = None,
    selection_date: date | None = None,
    listing_segment: str = "MAINBOARD",
) -> dict[str, Any]:
    """Append-only freeze of ALL eligible current candidates into `mb_prospective_ledger` (never overwrites!)."""
    if scan_run_id:
        scan_run = session.get(MbAuditRun, scan_run_id)
    else:
        scan_run = session.scalar(
            select(MbAuditRun)
            .where(MbAuditRun.step_code == "STEP_6_CURRENT_CANDIDATE_SCAN")
            .order_by(desc(MbAuditRun.created_at))
            .limit(1)
        )
    if not scan_run:
        return {"status": "NO_CANDIDATE_SCAN", "inserted": 0}

    sel_date = selection_date or scan_run.as_of_date
    cands = list(
        session.scalars(
            select(MbCandidateSnapshot)
            .where(
                MbCandidateSnapshot.run_id == scan_run.run_id,
                MbCandidateSnapshot.listing_segment == listing_segment,
            )
            .order_by(MbCandidateSnapshot.overall_rank.asc())
        ).all()
    )
    if not cands:
        return {"status": "EMPTY_SCAN", "inserted": 0}

    existing_keys = set(
        session.execute(
            select(MbProspectiveLedger.company_id, MbProspectiveLedger.model_version)
            .where(MbProspectiveLedger.selection_date == sel_date)
        ).all()
    )

    to_insert: list[dict[str, Any]] = []
    for c in cands:
        mver = c.score_version or "MULTIBAGGER_RESEARCH_SCORE_V1"
        if (c.company_id, mver) in existing_keys:
            continue  # IMMUTABLE: never overwrite an already-frozen selection date!
        det = json.loads(c.detail_json or "{}")
        sn = det.get("pit_snapshot") or {}
        px = det.get("price_context") or {}
        entry_px = px.get("latest_close") or sn.get("pit_price")
        to_insert.append({
            "selection_date": sel_date,
            "run_id": scan_run.run_id,
            "company_id": c.company_id,
            "symbol": c.symbol,
            "legal_name": c.legal_name,
            "listing_segment": c.listing_segment,
            "sector": c.sector,
            "model_version": mver,
            "ranking_label": c.ranking_label,
            "overall_rank": c.overall_rank,
            "sector_rank": c.sector_rank,
            "composite_score": c.composite_score,
            "data_completeness_pct": c.data_completeness_pct,
            "skeptic_verdict": c.skeptic_verdict,
            "entry_price": float(entry_px) if entry_px else None,
            "market_cap_cr": c.market_cap_cr,
            "pe_ratio": sn.get("pe_ratio"),
            "pb_ratio": sn.get("pb_ratio"),
            "roe_pct": sn.get("roe_pct"),
            "roce_pct": sn.get("roce_pct"),
            "debt_to_equity": sn.get("debt_to_equity"),
            "top_characteristics_json": json.dumps(det.get("strongest_characteristics") or []),
            "analogues_json": json.dumps(det.get("closest_historical_analogues") or []),
            "financial_snapshot_json": json.dumps({
                "ttm_revenue_cr": sn.get("ttm_revenue_cr"),
                "ttm_pat_cr": sn.get("ttm_pat_cr"),
                "opm_pct": sn.get("opm_pct"),
                "revenue_yoy_pct": sn.get("revenue_yoy_pct"),
                "promoter_pct": sn.get("promoter_pct"),
                "pledged_pct": sn.get("pledged_pct"),
                "institutional_pct": sn.get("institutional_pct"),
                "cfo_cr": sn.get("cfo_cr"),
                "fcf_cr": sn.get("fcf_cr"),
                "passes_common_screener": det.get("passes_common_screener"),
                "matched_winner_screeners_count": det.get("matched_winner_screeners_count"),
            }),
        })

    for i in range(0, len(to_insert), 500):
        session.execute(
            pg_insert(MbProspectiveLedger)
            .values(to_insert[i : i + 500])
            .on_conflict_do_nothing(constraint="uq_mb_prosp_date_co_ver")
        )
    session.commit()
    return {
        "status": "RECORDED_IMMUTABLE",
        "selection_date": sel_date.isoformat(),
        "run_id": scan_run.run_id,
        "inserted_new": len(to_insert),
        "skipped_existing_immutable": len(cands) - len(to_insert),
        "total_frozen_for_date": len(cands),
    }


def evaluate_prospective_ledger(
    session: Session,
    *,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Evaluate all frozen prospective entries across 1M, 3M, 6M, 12M, 24M, 36M, 60M horizons where matured."""
    eff_date = as_of_date or datetime.now(IST).date()
    entries = list(
        session.scalars(
            select(MbProspectiveLedger).order_by(MbProspectiveLedger.selection_date.asc(), MbProspectiveLedger.overall_rank.asc())
        ).all()
    )
    if not entries:
        return {"status": "EMPTY_LEDGER", "evaluations_written": 0}

    min_sel = min(e.selection_date for e in entries)
    cids = sorted({e.company_id for e in entries}) + ["INDEX:NIFTY500"]

    px_by_cid: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for cid, td, cl in session.execute(
        select(MbDailyPrice.company_id, MbDailyPrice.trade_date, MbDailyPrice.close)
        .where(
            MbDailyPrice.company_id.in_(cids),
            MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED",
            MbDailyPrice.trade_date >= min_sel - timedelta(days=10),
            MbDailyPrice.trade_date <= eff_date,
        )
        .order_by(MbDailyPrice.company_id.asc(), MbDailyPrice.trade_date.asc())
    ).all():
        px_by_cid[cid].append((td, float(cl)))

    def _px_on_or_before(cid: str, target_d: date) -> tuple[date | None, float | None]:
        rows = px_by_cid.get(cid)
        if not rows:
            return None, None
        best = None
        for d, cl in rows:
            if d <= target_d:
                best = (d, cl)
            else:
                break
        return best if best else (None, None)

    def _max_dd(cid: str, start_d: date, end_d: date) -> float | None:
        rows = [cl for d, cl in px_by_cid.get(cid, []) if start_d <= d <= end_d]
        if len(rows) < 2:
            return None
        pk = rows[0]
        mdd = 0.0
        for v in rows:
            if v > pk:
                pk = v
            if pk > 0:
                dd = ((v - pk) / pk) * 100.0
                if dd < mdd:
                    mdd = dd
        return round(mdd, 2)

    # Latest ranks per company_id for rank stability tracking
    latest_date = max(e.selection_date for e in entries)
    latest_ranks = {e.company_id: e.overall_rank for e in entries if e.selection_date == latest_date}

    # Pre-compute sector median returns per (selection_date, horizon_months)
    raw_returns: dict[tuple[date, int, str], list[float]] = defaultdict(list)
    entry_calcs: list[tuple[MbProspectiveLedger, int, date, bool, float | None, float | None, float | None, float | None, float | None]] = []

    for e in entries:
        _, n500_start = _px_on_or_before("INDEX:NIFTY500", e.selection_date)
        _, p_start = _px_on_or_before(e.company_id, e.selection_date)
        if not p_start or p_start <= 0:
            p_start = e.entry_price
        for h in PROSPECTIVE_HORIZONS_MONTHS:
            mat_d = _add_months(e.selection_date, h)
            is_mat = eff_date >= mat_d
            if not is_mat:
                continue
            eval_d, p_end = _px_on_or_before(e.company_id, mat_d)
            _, n500_end = _px_on_or_before("INDEX:NIFTY500", mat_d)
            if p_start and p_end and p_start > 0:
                ret_pct = round(((p_end / p_start) - 1.0) * 100.0, 2)
                mult = round(p_end / p_start, 4)
                n500_ret = round(((n500_end / n500_start) - 1.0) * 100.0, 2) if (n500_start and n500_end and n500_start > 0) else None
                mdd = _max_dd(e.company_id, e.selection_date, eval_d or mat_d)
                sec_k = e.sector or "Not Disclosed"
                raw_returns[(e.selection_date, h, sec_k)].append(ret_pct)
                entry_calcs.append((e, h, eval_d or mat_d, True, p_start, p_end, ret_pct, mult, n500_ret if n500_ret is not None else None))

    sec_medians = {k: round(float(np.median(v)), 2) for k, v in raw_returns.items() if v}

    eval_rows: list[dict[str, Any]] = []
    for e, h, ev_d, is_mat, p_start, p_end, ret_pct, mult, n500_ret in entry_calcs:
        sec_med = sec_medians.get((e.selection_date, h, e.sector or "Not Disclosed"))
        mdd = _max_dd(e.company_id, e.selection_date, ev_d)
        eval_rows.append({
            "entry_id": e.entry_id,
            "selection_date": e.selection_date,
            "eval_date": ev_d,
            "horizon_months": h,
            "is_matured": is_mat,
            "entry_price": p_start,
            "eval_price": p_end,
            "stock_return_pct": ret_pct,
            "stock_multiple": mult,
            "nifty500_return_pct": n500_ret,
            "excess_vs_nifty500_pct": round(ret_pct - n500_ret, 2) if (ret_pct is not None and n500_ret is not None) else None,
            "sector_median_return_pct": sec_med,
            "excess_vs_sector_pct": round(ret_pct - sec_med, 2) if (ret_pct is not None and sec_med is not None) else None,
            "max_drawdown_pct": mdd,
            "reached_2x": bool(mult is not None and mult >= 2.0),
            "reached_3x": bool(mult is not None and mult >= 3.0),
            "reached_5x": bool(mult is not None and mult >= 5.0),
            "capital_destruction_50pct": bool(mult is not None and mult <= 0.5),
            "failed_below_1x": bool(mult is not None and mult < 1.0),
            "rank_stability_delta": (e.overall_rank - latest_ranks[e.company_id]) if e.company_id in latest_ranks else None,
        })

    for i in range(0, len(eval_rows), 500):
        session.execute(
            pg_insert(MbProspectiveEvaluation)
            .values(eval_rows[i : i + 500])
            .on_conflict_do_nothing(constraint="uq_mb_prosp_eval_key")
        )
    session.commit()
    return {
        "status": "EVALUATED",
        "as_of_date": eff_date.isoformat(),
        "total_ledger_entries": len(entries),
        "matured_evaluations_written": len(eval_rows),
    }


def get_prospective_tracking_summary(session: Session, *, top_k: int = 50) -> dict[str, Any]:
    """Return full immutable prospective ledger cohorts, horizon maturity schedule, and live top-K tracking."""
    eff_today = datetime.now(IST).date()
    sel_dates = list(
        session.scalars(
            select(MbProspectiveLedger.selection_date)
            .distinct()
            .order_by(desc(MbProspectiveLedger.selection_date))
        ).all()
    )
    if not sel_dates:
        return {
            "status": "NOT_INITIALIZED",
            "governance_note": "Immutable append-only prospective ledger: past candidate scores are never overwritten. True 5-year proof requires 60 months of prospective maturation.",
            "selection_dates": [],
            "horizon_schedule": [],
            "top_tracked_candidates": [],
        }

    latest_sel = sel_dates[0]
    earliest_sel = sel_dates[-1]
    total_frozen = int(session.scalar(select(func.count()).select_from(MbProspectiveLedger)) or 0)
    latest_cnt = int(
        session.scalar(select(func.count()).select_from(MbProspectiveLedger).where(MbProspectiveLedger.selection_date == latest_sel)) or 0
    )

    # Horizon maturity schedule & aggregated realized stats (for matured cohorts only!)
    horizon_schedule = []
    for h in PROSPECTIVE_HORIZONS_MONTHS:
        next_mat = _add_months(earliest_sel, h)
        matured_rows = list(
            session.scalars(
                select(MbProspectiveEvaluation).where(
                    MbProspectiveEvaluation.horizon_months == h,
                    MbProspectiveEvaluation.is_matured.is_(True),
                )
            ).all()
        )
        if matured_rows:
            rets = [r.stock_return_pct for r in matured_rows if r.stock_return_pct is not None]
            ex_n500 = [r.excess_vs_nifty500_pct for r in matured_rows if r.excess_vs_nifty500_pct is not None]
            ex_sec = [r.excess_vs_sector_pct for r in matured_rows if r.excess_vs_sector_pct is not None]
            dds = [r.max_drawdown_pct for r in matured_rows if r.max_drawdown_pct is not None]
            n = len(matured_rows)
            horizon_schedule.append({
                "horizon_months": h,
                "status": "MATURED",
                "first_maturity_date": next_mat.isoformat(),
                "matured_count": n,
                "median_return_pct": round(float(np.median(rets)), 2) if rets else None,
                "median_excess_vs_nifty500_pct": round(float(np.median(ex_n500)), 2) if ex_n500 else None,
                "median_excess_vs_sector_pct": round(float(np.median(ex_sec)), 2) if ex_sec else None,
                "avg_max_drawdown_pct": round(float(np.mean(dds)), 2) if dds else None,
                "hit_2x_pct": round(sum(1 for r in matured_rows if r.reached_2x) / n * 100.0, 2),
                "hit_3x_pct": round(sum(1 for r in matured_rows if r.reached_3x) / n * 100.0, 2),
                "hit_5x_pct": round(sum(1 for r in matured_rows if r.reached_5x) / n * 100.0, 2),
                "failed_below_1x_pct": round(sum(1 for r in matured_rows if r.failed_below_1x) / n * 100.0, 2),
                "capital_destruction_pct": round(sum(1 for r in matured_rows if r.capital_destruction_50pct) / n * 100.0, 2),
            })
        else:
            days_left = max(0, (next_mat - eff_today).days)
            horizon_schedule.append({
                "horizon_months": h,
                "status": "PENDING_MATURATION",
                "first_maturity_date": next_mat.isoformat(),
                "days_until_first_maturity": days_left,
                "matured_count": 0,
                "median_return_pct": None,
                "median_excess_vs_nifty500_pct": None,
                "median_excess_vs_sector_pct": None,
                "avg_max_drawdown_pct": None,
                "hit_2x_pct": None,
                "hit_3x_pct": None,
                "hit_5x_pct": None,
                "failed_below_1x_pct": None,
                "capital_destruction_pct": None,
            })

    # Latest frozen top-K tracked candidates with live current price vs selection price
    top_rows = list(
        session.scalars(
            select(MbProspectiveLedger)
            .where(MbProspectiveLedger.selection_date == latest_sel)
            .order_by(MbProspectiveLedger.overall_rank.asc())
            .limit(top_k)
        ).all()
    )
    top_cids = [r.company_id for r in top_rows]
    latest_px_map: dict[str, tuple[date, float]] = {}
    if top_cids:
        sub = (
            select(MbDailyPrice.company_id, func.max(MbDailyPrice.trade_date).label("mx"))
            .where(MbDailyPrice.company_id.in_(top_cids), MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
            .group_by(MbDailyPrice.company_id)
            .subquery()
        )
        for cid, td, cl in session.execute(
            select(MbDailyPrice.company_id, MbDailyPrice.trade_date, MbDailyPrice.close)
            .join(sub, (MbDailyPrice.company_id == sub.c.company_id) & (MbDailyPrice.trade_date == sub.c.mx))
            .where(MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
        ).all():
            latest_px_map[cid] = (td, float(cl))

    tracked = []
    for r in top_rows:
        lp_d, lp = latest_px_map.get(r.company_id, (None, None))
        mtm_pct = round(((lp / r.entry_price) - 1.0) * 100.0, 2) if (lp and r.entry_price and r.entry_price > 0) else None
        tracked.append({
            "entry_id": r.entry_id,
            "selection_date": r.selection_date.isoformat(),
            "overall_rank": r.overall_rank,
            "sector_rank": r.sector_rank,
            "symbol": r.symbol,
            "legal_name": r.legal_name,
            "sector": r.sector or "Not Disclosed",
            "model_version": r.model_version,
            "ranking_label": r.ranking_label,
            "composite_score": r.composite_score,
            "data_completeness_pct": r.data_completeness_pct,
            "skeptic_verdict": r.skeptic_verdict,
            "entry_price": r.entry_price,
            "latest_price": lp,
            "latest_price_date": lp_d.isoformat() if lp_d else None,
            "mtm_return_pct": mtm_pct,
            "market_cap_cr": r.market_cap_cr,
            "pe_ratio": r.pe_ratio,
            "roe_pct": r.roe_pct,
            "debt_to_equity": r.debt_to_equity,
            "top_characteristics": json.loads(r.top_characteristics_json or "[]"),
            "analogues": json.loads(r.analogues_json or "[]"),
            "financial_snapshot": json.loads(r.financial_snapshot_json or "{}"),
        })

    return {
        "status": "ACTIVE_IMMUTABLE_TRACKING",
        "governance_note": (
            "Append-only prospective ledger: every selection date is permanently frozen on write and NEVER overwritten. "
            "Genuine 5-year validation requires 60 months of prospective maturation; unmatured horizons are reported honestly as PENDING_MATURATION."
        ),
        "earliest_selection_date": earliest_sel.isoformat(),
        "latest_selection_date": latest_sel.isoformat(),
        "selection_dates_count": len(sel_dates),
        "selection_dates": [d.isoformat() for d in sel_dates[:30]],
        "total_frozen_records": total_frozen,
        "latest_cohort_size": latest_cnt,
        "latest_cohort_candidates": latest_cnt,
        "horizon_schedule": horizon_schedule,
        "top_tracked_candidates": tracked,
    }
