"""Part 20 — Dependency-Aware Automated Update & Research Tracking Service (`NSE_MULTIBAGGER_5Y_RESEARCH`).

Three cleanly isolated refresh modes (append-only; NEVER overwrites historical snapshots or
blindly retrains historical models on every filing!):
1. `DAILY`: Refresh recent prices (trailing 15d), ingest new NSE announcements, recompute
   current valuations & append a new `MbCandidateSnapshot` run tracking rank movements.
2. `QUARTERLY`: Index & parse newly broadcast NSE Integrated Filings (Financials) & Shareholding
   XBRLs, recompute PIT fundamental metrics, and re-score affected candidates.
3. `EVENT_DRIVEN`: Scan latest material announcements (Order Wins, Capex, Acquisitions, Pledge/Governance)
   and automatically trigger a fresh candidate dossier + Independent Skeptic review for affected symbols.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.multibagger.candidate_engine import run_current_nse_candidate_screener
from app.multibagger.models import (
    MbAuditRun,
    MbCompanyDossier,
    MbCompanyMaster,
    MbIngestionJob,
    MbPitAnnouncement,
)
from app.multibagger.prospective_tracker import evaluate_prospective_ledger, record_prospective_snapshot
from app.multibagger.researcher import _compute_price_context, run_independent_skeptic_audit
from app.multibagger.universe_ingestion import _upsert_job
from app.multibagger.xbrl_parsers import (
    get_pit_financial_snapshot,
    ingest_pit_announcements_for_company,
    ingest_pit_xbrl_for_companies,
)
from app.services.nse_swing.calendar_service import IST


def run_dependency_aware_refresh(
    session: Session,
    *,
    mode: str = "DAILY",
    target_symbols: list[str] | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Execute dependency-aware Multibagger Lab refresh (`DAILY` | `QUARTERLY` | `EVENT_DRIVEN`)."""
    eff_as_of = as_of_date or datetime.now(IST).date()
    m = mode.strip().upper()
    job_name = f"REFRESH_{m}"
    _upsert_job(session, job_name=job_name, status="RUNNING", meta={"as_of_date": eff_as_of.isoformat()})

    if target_symbols:
        syms = [s.strip().upper() for s in target_symbols if s.strip()]
        target_cos = list(
            session.scalars(
                select(MbCompanyMaster).where(
                    MbCompanyMaster.current_symbol.in_(syms),
                    MbCompanyMaster.status == "ACTIVE",
                )
            ).all()
        )
    else:
        # Prioritize benchmarks + top 40 tracked candidates for interactive refresh speed
        target_cos = list(
            session.scalars(
                select(MbCompanyMaster)
                .where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status == "ACTIVE")
                .order_by(MbCompanyMaster.is_benchmark_seed.desc(), MbCompanyMaster.current_symbol.asc())
                .limit(40)
            ).all()
        )

    result: dict[str, Any] = {
        "mode": m,
        "as_of_date": eff_as_of.isoformat(),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "historical_models_retrained": False,  # Governance invariant: never silently retrain historical models!
        "companies_targeted": len(target_cos),
    }

    if m == "DAILY":
        ann_added = 0
        for co in target_cos[:25]:
            ann_added += ingest_pit_announcements_for_company(session, co, as_of_date=eff_as_of)
        session.commit()
        cand_sum = run_current_nse_candidate_screener(session, as_of_date=eff_as_of)
        prosp_rec = record_prospective_snapshot(session, scan_run_id=cand_sum["run_id"], selection_date=eff_as_of)
        prosp_eval = evaluate_prospective_ledger(session, as_of_date=eff_as_of)
        result["announcements_ingested"] = ann_added
        result["candidate_scan_run_id"] = cand_sum["run_id"]
        result["mainboard_candidates_scored"] = cand_sum["mainboard_evaluated"]
        result["prospective_ledger_snapshot"] = prosp_rec
        result["prospective_ledger_evaluation"] = prosp_eval

    elif m == "QUARTERLY":
        cids = [c.company_id for c in target_cos]
        xbrl_stats = ingest_pit_xbrl_for_companies(
            session,
            cids,
            min_period_year=max(2024, eff_as_of.year - 2),
            max_xbrl_downloads_per_company=12,
            prefer_consolidated_when_available=True,
            include_announcements=True,
            force_reparse=True,
        )
        cand_sum = run_current_nse_candidate_screener(session, as_of_date=eff_as_of)
        prosp_rec = record_prospective_snapshot(session, scan_run_id=cand_sum["run_id"], selection_date=eff_as_of)
        prosp_eval = evaluate_prospective_ledger(session, as_of_date=eff_as_of)
        result["xbrl_refresh_stats"] = xbrl_stats
        result["candidate_scan_run_id"] = cand_sum["run_id"]
        result["prospective_ledger_snapshot"] = prosp_rec
        result["prospective_ledger_evaluation"] = prosp_eval

    elif m == "EVENT_DRIVEN":
        # Trigger fresh Skeptic & candidate reassessment for stocks with recent material announcements (last 30 days)
        since_d = eff_as_of - timedelta(days=30)
        recent_mat = list(
            session.scalars(
                select(MbPitAnnouncement)
                .where(
                    MbPitAnnouncement.is_material.is_(True),
                    MbPitAnnouncement.broadcast_date >= since_d,
                    MbPitAnnouncement.broadcast_date <= eff_as_of,
                )
                .order_by(desc(MbPitAnnouncement.broadcast_date))
                .limit(100)
            ).all()
        )
        by_cid: dict[str, list[MbPitAnnouncement]] = {}
        for a in recent_mat:
            by_cid.setdefault(a.company_id, []).append(a)

        triggered_dossiers = []
        for cid, evs in list(by_cid.items())[:20]:
            co = session.get(MbCompanyMaster, cid)
            if not co or co.status != "ACTIVE":
                continue
            snap = get_pit_financial_snapshot(session, company_id=cid, as_of_date=eff_as_of)
            px = _compute_price_context(session, cid, eff_as_of)
            sk = run_independent_skeptic_audit(company=co, snap=snap, price_metrics=px, dossier_type="CURRENT_CANDIDATE")
            prev_v = session.scalar(
                select(MbCompanyDossier.version)
                .where(MbCompanyDossier.company_id == cid, MbCompanyDossier.dossier_type == "EVENT_TRIGGERED_REVIEW")
                .order_by(desc(MbCompanyDossier.version))
                .limit(1)
            )
            payload = {
                "symbol": co.current_symbol,
                "trigger_events": [
                    {
                        "broadcast_date": e.broadcast_date.isoformat(),
                        "category": e.event_category,
                        "headline": e.headline,
                        "attachment_url": e.attachment_url,
                    }
                    for e in evs[:5]
                ],
                "pit_snapshot": snap,
                "price_context": px,
                "independent_skeptic_report": sk,
                "generated_utc": datetime.now(timezone.utc).isoformat(),
            }
            session.add(
                MbCompanyDossier(
                    company_id=cid,
                    symbol=co.current_symbol,
                    dossier_type="EVENT_TRIGGERED_REVIEW",
                    as_of_date=eff_as_of,
                    version=int(prev_v or 0) + 1,
                    skeptic_verdict=sk["skeptic_verdict"],
                    confidence_label="EVENT_DRIVEN_PIT_REVIEW",
                    full_dossier_json=json.dumps(payload),
                )
            )
            triggered_dossiers.append({"symbol": co.current_symbol, "events_count": len(evs), "skeptic_verdict": sk["skeptic_verdict"]})
        session.commit()
        result["event_triggered_reviews_count"] = len(triggered_dossiers)
        result["event_triggered_reviews"] = triggered_dossiers
    else:
        raise ValueError(f"Unsupported refresh mode: {mode}. Use DAILY, QUARTERLY, or EVENT_DRIVEN.")

    _upsert_job(
        session,
        job_name=job_name,
        status="DONE",
        total_items=len(target_cos),
        completed_items=len(target_cos),
        meta=result,
    )
    return result
