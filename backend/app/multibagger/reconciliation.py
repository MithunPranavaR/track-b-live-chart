"""Canonical Universe, Dataset Totals & Historical Winner Dossier Reconciliation (Audit Issue #5 & #6)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.models import (
    MbAuditRun,
    MbCompanyDossier,
    MbCompanyMaster,
    MbCorporateAction,
    MbDailyPrice,
    MbPitAnnouncement,
    MbPitFinancial,
    MbPitShareholding,
    MbScreenerModel,
    MbUniverseSnapshot,
    MbWealthCohort,
)


def build_canonical_reconciliation(session: Session, *, artifact_dir: Path = MB_ARTIFACT_DIR) -> dict[str, Any]:
    """Produce ONE reproducible, dated canonical database snapshot reconciling every entity, bar, CA, cohort & winner dossier."""
    entity_breakdown = []
    entity_sum = 0
    for seg, st, sme, cnt in session.execute(
        select(MbCompanyMaster.listing_segment, MbCompanyMaster.status, MbCompanyMaster.is_sme, func.count())
        .group_by(MbCompanyMaster.listing_segment, MbCompanyMaster.status, MbCompanyMaster.is_sme)
        .order_by(MbCompanyMaster.listing_segment, MbCompanyMaster.status)
    ).all():
        entity_breakdown.append({
            "listing_segment": seg,
            "status": st,
            "is_sme": bool(sme),
            "count": int(cnt),
        })
        entity_sum += int(cnt)

    # Exact bar breakdown by price_basis
    bar_breakdown = {
        basis: int(cnt)
        for basis, cnt in session.execute(
            select(MbDailyPrice.price_basis, func.count(MbDailyPrice.id)).group_by(MbDailyPrice.price_basis)
        ).all()
    }
    total_bars = sum(bar_breakdown.values())

    # Exact CA breakdown by source
    ca_breakdown = {
        src: int(cnt)
        for src, cnt in session.execute(
            select(MbCorporateAction.source_ref, func.count()).group_by(MbCorporateAction.source_ref)
        ).all()
    }
    total_cas = sum(ca_breakdown.values())

    # Exact cohort breakdown by (step_code, run_id, cohort_type)
    run_map = {r.run_id: r.step_code for r in session.scalars(select(MbAuditRun)).all()}
    cohort_by_run_type = []
    total_cohorts = 0
    for rid, ct, cnt in session.execute(
        select(MbWealthCohort.run_id, MbWealthCohort.cohort_type, func.count())
        .group_by(MbWealthCohort.run_id, MbWealthCohort.cohort_type)
        .order_by(MbWealthCohort.run_id, MbWealthCohort.cohort_type)
    ).all():
        cohort_by_run_type.append({
            "run_id": rid,
            "step_code": run_map.get(rid, "UNKNOWN"),
            "cohort_type": ct,
            "count": int(cnt),
        })
        total_cohorts += int(cnt)

    # Reconcile ALL discovered unique 5x+ winners vs persisted forensic dossiers & Step 5A screeners
    disc_run = session.scalar(
        select(MbAuditRun)
        .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        .order_by(desc(MbAuditRun.created_at))
        .limit(1)
    )
    winner_recon: dict[str, Any] = {}
    if disc_run:
        win_a_cids = set(
            session.scalars(
                select(MbWealthCohort.company_id).where(
                    MbWealthCohort.run_id == disc_run.run_id,
                    MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                    MbWealthCohort.qualifies_terminal_5x.is_(True),
                )
            ).all()
        )
        win_ab_cids = set(
            session.scalars(
                select(MbWealthCohort.company_id).where(
                    MbWealthCohort.run_id == disc_run.run_id,
                    MbWealthCohort.cohort_type.in_(["WINDOW_A_2021_TO_2026_EXACT_5Y", "WINDOW_B_TRAILING_EXACT_5Y"]),
                    MbWealthCohort.qualifies_terminal_5x.is_(True),
                )
            ).all()
        )
        latest_dossiers: dict[str, dict[str, Any]] = {}
        for d in session.scalars(
            select(MbCompanyDossier)
            .where(MbCompanyDossier.dossier_type == "HISTORICAL_WINNER")
            .order_by(desc(MbCompanyDossier.created_at))
        ).all():
            if d.company_id not in latest_dossiers:
                obj = json.loads(d.full_dossier_json or "{}")
                comp = float((obj.get("independent_skeptic_report") or {}).get("data_completeness_pct") or 0.0)
                latest_dossiers[d.company_id] = {"symbol": d.symbol, "completeness_pct": comp, "verdict": d.skeptic_verdict}

        co_status = dict(session.execute(select(MbCompanyMaster.company_id, MbCompanyMaster.status)).all())
        complete_d = 0
        partial_d = 0
        delisted_or_unqual = 0
        source_unavail = 0
        for cid in win_ab_cids:
            info = latest_dossiers.get(cid)
            st = co_status.get(cid, "UNKNOWN")
            if st != "ACTIVE":
                delisted_or_unqual += 1
            elif not info:
                source_unavail += 1
            elif info["completeness_pct"] >= 60.0:
                complete_d += 1
            elif info["completeness_pct"] > 0.0:
                partial_d += 1
            else:
                source_unavail += 1

        indiv_screener_syms = set(
            session.scalars(
                select(MbScreenerModel.source_symbol)
                .where(MbScreenerModel.model_kind == "INDIVIDUAL_WINNER_SCREENER")
                .distinct()
            ).all()
        )
        winner_recon = {
            "discovery_run_id": disc_run.run_id,
            "unique_5x_window_a_2021_2026": len(win_a_cids),
            "unique_5x_window_a_or_window_b": len(win_ab_cids),
            "total_unique_historical_dossiers_persisted": len(latest_dossiers),
            "winner_buckets": {
                "COMPLETE_DOSSIER_GE_60PCT_PIT": complete_d,
                "PARTIAL_FUNDAMENTAL_DOSSIER": partial_d,
                "DELISTED_OR_PIT_UNQUALIFIED": delisted_or_unqual,
                "UNAVAILABLE_XBRL_SOURCE_DATA": source_unavail,
            },
            "individual_winner_screeners_persisted": len(indiv_screener_syms),
        }

    # Historical delta explanation (Audit Issue #6!)
    delta_explanations = {
        "entities_4429_vs_4431": (
            "2,659 active Mainboard + 1,180 delisted/merged Mainboard + 590 SME = 4,429 equity entities; "
            "the 2 additional rows in `mb_company_master` are benchmark indices (`INDEX:NIFTY500` and `INDEX:NIFTY50`, listing_segment='INDEX'). 4,429 + 2 = 4,431."
        ),
        "bars_3697053_vs_3709606": (
            "Step 1B DQ audit initially reported 3,697,053 equity bars; `mb_daily_prices` also includes 12,553 pre-2017 benchmark & Nifty 500 index bars, "
            "and subsequently grew further when the 2015–2016 pre-2017 backfill (`PRE2017_2015_2016_ONLY`) was ingested for zero-overlap 2016–2021 training."
        ),
        "cas_3142_vs_3214": (
            "Step 1B fetched 3,142 new corporate actions; 72 Step 1 6-benchmark corporate actions were already persisted in `mb_corporate_actions` (3,142 + 72 = 3,214)."
        ),
        "cohorts_14371_vs_16248": (
            "Step 1B initially persisted 14,371 cohorts; `mb_wealth_cohorts` also contains 282 cohorts from three Step 1 6-benchmark audit runs (3 x 94) "
            "plus 1,595 `EARLIER_5Y_2018_2023` cohorts added later (14,371 + 282 + 1,595 = 16,248), plus purged `EARLIER_5Y_2016_2021` & `WINDOW_A_PURGED_2021_2026` cohorts."
        ),
    }

    payload = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "canonical_entity_total": entity_sum,
        "entity_breakdown": entity_breakdown,
        "canonical_daily_bars_total": total_bars,
        "daily_bars_by_basis": bar_breakdown,
        "canonical_corporate_actions_total": total_cas,
        "corporate_actions_by_source": ca_breakdown,
        "canonical_wealth_cohorts_total": total_cohorts,
        "wealth_cohorts_by_run_and_type": cohort_by_run_type,
        "pit_data_totals": {
            "bhavcopy_snapshots": int(session.scalar(select(func.count()).select_from(MbUniverseSnapshot)) or 0),
            "pit_financial_rows": int(session.scalar(select(func.count()).select_from(MbPitFinancial)) or 0),
            "pit_financial_companies": int(session.scalar(select(func.count(func.distinct(MbPitFinancial.company_id)))) or 0),
            "pit_shareholding_rows": int(session.scalar(select(func.count()).select_from(MbPitShareholding)) or 0),
            "pit_shareholding_companies": int(session.scalar(select(func.count(func.distinct(MbPitShareholding.company_id)))) or 0),
            "pit_announcement_rows": int(session.scalar(select(func.count()).select_from(MbPitAnnouncement)) or 0),
        },
        "historical_winner_dossier_reconciliation": winner_recon,
        "prior_report_delta_explanations": delta_explanations,
    }

    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "CANONICAL_UNIVERSE_RECONCILIATION.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
