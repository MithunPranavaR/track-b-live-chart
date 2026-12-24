"""Isolated FastAPI Router for Multibagger Lab (`/api/multibagger`).

STRICT GOVERNANCE:
- Isolated research profile: `NSE_MULTIBAGGER_5Y_RESEARCH`
- Zero live broker order routes.
- Zero changes to `SWING_CNC_1_TO_5_SESSIONS` or frozen v3.0 scoring/config.
"""
from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, func, or_, select

from app.multibagger import MULTIBAGGER_PROFILE, MULTIBAGGER_VERSION
from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.models import (
    MbAuditRun,
    MbCandidateSnapshot,
    MbCommonDnaRun,
    MbCompanyDossier,
    MbCompanyMaster,
    MbCorporateAction,
    MbDailyPrice,
    MbDataQualityFlag,
    MbDemergerLink,
    MbFilingInventory,
    MbIngestionJob,
    MbMatchedControl,
    MbPitAnnouncement,
    MbPitFinancial,
    MbPitShareholding,
    MbScreenerModel,
    MbUniverseSnapshot,
    MbWealthCohort,
)
from app.multibagger.prospective_tracker import (
    evaluate_prospective_ledger,
    get_prospective_tracking_summary,
    record_prospective_snapshot,
)
from app.multibagger.reconciliation import build_canonical_reconciliation
from app.multibagger.refresh_service import run_dependency_aware_refresh
from app.multibagger.researcher import _compute_price_context, build_historical_winner_dossier, run_independent_skeptic_audit
from app.multibagger.screener_engine import apply_editable_range_rules, evaluate_selection_portfolio
from app.multibagger.step1_service import (
    get_latest_step1_audit,
    run_step1_six_benchmark_audit,
)
from app.multibagger.v2_engine import (
    build_v2_shortlist_and_paper_portfolio,
    get_v2_paper_portfolio_status,
)
from app.multibagger.v2_spec import LOSS_FILTERS_SPEC, V2_PASS_CRITERIA, V2_SPEC_VERSION
from app.multibagger.xbrl_parsers import get_pit_financial_snapshot
from app.services.nse_swing.calendar_service import IST
from app.storage.database import SessionLocal

router = APIRouter()


class EditableRuleIn(BaseModel):
    feature_key: str
    label: str | None = None
    min_val: float | None = None
    max_val: float | None = None
    enabled: bool = True


class CustomScreenerEvalIn(BaseModel):
    rules: list[EditableRuleIn] = Field(default_factory=list)
    min_match_ratio: float = Field(default=0.70, ge=0.2, le=1.0)
    cohort_type: str = Field(default="WINDOW_A_2021_TO_2026_EXACT_5Y")


def _latest_run(session, step_code: str) -> MbAuditRun | None:
    return session.scalar(
        select(MbAuditRun)
        .where(MbAuditRun.step_code == step_code)
        .order_by(desc(MbAuditRun.created_at))
        .limit(1)
    )


def _read_artifact_json(name: str) -> dict[str, Any] | None:
    p = MB_ARTIFACT_DIR / name
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


@router.get("/overview")
def api_mb_overview() -> dict[str, Any]:
    """Complete Overview dashboard payload for the Top-Level Multibagger Lab."""
    with SessionLocal() as s:
        disc_run = _latest_run(s, "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        cand_run = _latest_run(s, "STEP_6_CURRENT_CANDIDATE_SCAN")
        step1_data = get_latest_step1_audit(s)
        dna_run = s.scalar(select(MbCommonDnaRun).order_by(desc(MbCommonDnaRun.created_at)).limit(1))
        common_model = s.scalar(
            select(MbScreenerModel)
            .where(MbScreenerModel.model_kind == "COMMON_RULE_SCREENER")
            .order_by(desc(MbScreenerModel.created_at))
            .limit(1)
        )

        total_entities = int(s.scalar(select(func.count()).select_from(MbCompanyMaster)) or 0)
        mb_active = int(
            s.scalar(select(func.count()).select_from(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status == "ACTIVE")) or 0
        )
        mb_delisted = int(
            s.scalar(select(func.count()).select_from(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status != "ACTIVE")) or 0
        )
        sme_count = int(
            s.scalar(select(func.count()).select_from(MbCompanyMaster).where(MbCompanyMaster.is_sme.is_(True))) or 0
        )
        cos_with_fin = int(s.scalar(select(func.count(func.distinct(MbPitFinancial.company_id)))) or 0)
        cos_with_shp = int(s.scalar(select(func.count(func.distinct(MbPitShareholding.company_id)))) or 0)
        dossiers_cnt = int(s.scalar(select(func.count(func.distinct(MbCompanyDossier.company_id)))) or 0)
        indiv_cnt = int(
            s.scalar(select(func.count()).select_from(MbScreenerModel).where(MbScreenerModel.model_kind == "INDIVIDUAL_WINNER_SCREENER")) or 0
        )

        disc_summary = json.loads(disc_run.summary_json or "{}") if disc_run else {}
        cand_summary = json.loads(cand_run.summary_json or "{}") if cand_run else {}
        step5_art = _read_artifact_json("STEP5_SCREENER_AND_ML_VALIDATION.json") or {}
        audit20_art = _read_artifact_json("TWENTY_CARD_MANUAL_AUDIT.json") or {}

        return {
            "profile_code": MULTIBAGGER_PROFILE,
            "version": MULTIBAGGER_VERSION,
            "as_of_date": (cand_run.as_of_date if cand_run else (disc_run.as_of_date if disc_run else datetime.now(IST).date())).isoformat(),
            "last_updated_utc": (cand_run.created_at if cand_run else (disc_run.created_at if disc_run else datetime.now(timezone.utc))).isoformat(),
            "universe_counts": {
                "total_entities": total_entities,
                "mainboard_active": mb_active,
                "mainboard_delisted_or_merged": mb_delisted,
                "sme_separate_lane": sme_count,
                "companies_with_pit_financials": cos_with_fin,
                "companies_with_pit_shareholding": cos_with_shp,
                "researched_winner_dossiers": dossiers_cnt,
                "individual_winner_screeners": indiv_cnt,
            },
            "discovery_summary": {
                "run_id": disc_run.run_id if disc_run else None,
                "window_a_2021_2026": disc_summary.get("window_a_2021_2026"),
                "window_b_trailing_5y": disc_summary.get("window_b_trailing_5y"),
                "earlier_oos_2017_2022": disc_summary.get("earlier_oos_2017_2022"),
                "earlier_oos_2016_2021": disc_summary.get("earlier_oos_2016_2021"),
                "unique_5x_companies_2021_windows_count": disc_summary.get("unique_5x_companies_2021_windows_count", 0),
                "universe_scope": disc_summary.get("universe_scope"),
            },
            "common_dna_summary": json.loads(dna_run.summary_json or "{}") if dna_run else None,
            "model_validation_status": {
                "overall_ranking_label": step5_art.get("overall_ranking_label", "EXPERIMENTAL_RESEARCH_RANKING"),
                "common_model_status": common_model.validation_status if common_model else "NOT_RUN",
                "disclaimer": "EXPERIMENTAL_RESEARCH_RANKING: Research similarity & evidence score — NEVER a guaranteed 5x probability.",
            },
            "current_candidates_summary": cand_summary,
            "twenty_card_audit_summary": {
                "cards_audited": audit20_art.get("cards_audited", 0),
                "cards_passed": audit20_art.get("cards_passed", 0),
                "pit_leakage_violations": audit20_art.get("pit_leakage_violations", 0),
            },
            "six_benchmarks_summary": (step1_data or {}).get("benchmarks", []),
        }


@router.get("/step1/benchmarks")
def api_mb_get_step1_benchmarks() -> dict[str, Any]:
    with SessionLocal() as s:
        data = get_latest_step1_audit(s)
        if data is None:
            return {"profile_code": MULTIBAGGER_PROFILE, "version": MULTIBAGGER_VERSION, "status": "NOT_RUN", "benchmarks": []}
        return data


@router.post("/step1/benchmarks/run")
def api_mb_run_step1_benchmarks(target_multiple: float = Query(default=5.0, ge=1.5, le=100.0)) -> dict[str, Any]:
    with SessionLocal() as s:
        return run_step1_six_benchmark_audit(s, target_multiple=target_multiple)


@router.get("/step1/benchmarks/export.csv")
def api_mb_export_step1_csv() -> StreamingResponse:
    with SessionLocal() as s:
        data = get_latest_step1_audit(s)
    if not data:
        raise HTTPException(status_code=404, detail="Step 1 benchmark audit has not been run yet.")

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "symbol", "isin", "legal_name", "listing_date", "cohort_type",
        "entry_date", "exit_date", "holding_years", "entry_price_actual", "exit_price_actual",
        "initial_whole_shares", "unused_cash_inr", "final_shares_after_ca",
        "cash_dividends_total_inr", "zerodha_charges_inr", "upstox_charges_inr",
        "net_post_cost_zerodha_ending_inr", "terminal_wealth_multiple", "cagr_pct",
        "max_interim_drawdown_pct", "peak_wealth_multiple", "qualifies_terminal_5x", "path_5x_classification",
    ])
    for b in data.get("benchmarks", []):
        ident = b.get("identity", {})
        for key in ("window_a_2021_to_2026_exact_5y", "window_b_trailing_exact_5y", "earlier_5y_oos_2016_to_2021", "info_only_2021_to_latest_non_5y"):
            c = b.get(key) or {}
            if c.get("status_code") not in {"COMPLETE", "DELISTED_BEFORE_EXIT"}:
                continue
            writer.writerow([
                ident.get("symbol"), ident.get("isin"), ident.get("legal_name"), ident.get("listing_date"),
                c.get("cohort_type"), c.get("entry_date"), c.get("exit_date"), c.get("holding_years"),
                c.get("entry_price_actual"), c.get("exit_price_actual"),
                c.get("initial_whole_shares"), c.get("unused_cash_inr"), c.get("final_shares_after_ca"),
                c.get("cash_dividends_total_inr"),
                (c.get("entry_exit_costs_zerodha") or {}).get("total_charges_inr"),
                (c.get("entry_exit_costs_upstox") or {}).get("total_charges_inr"),
                c.get("net_post_cost_zerodha_ending_inr"), c.get("terminal_wealth_multiple"), c.get("cagr_pct"),
                c.get("max_interim_drawdown_pct"), c.get("peak_wealth_multiple"), c.get("qualifies_terminal_5x"),
                c.get("path_5x_classification"),
            ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="multibagger_step1_benchmarks.csv"'},
    )


@router.get("/winners")
def api_mb_list_historical_winners(
    cohort_type: str = Query(default="WINDOW_A_2021_TO_2026_EXACT_5Y"),
    min_multiple: float | None = Query(default=None),
    max_multiple: float | None = Query(default=None),
    tier: str | None = Query(default=None),
    sector: str | None = Query(default=None),
    status: str | None = Query(default=None),  # ACTIVE | DELISTED
    search: str | None = Query(default=None),
    max_drawdown_worse_than: float | None = Query(default=None),
    sort_by: str = Query(default="terminal_wealth_multiple"),
    sort_dir: str = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=5, le=200),
) -> dict[str, Any]:
    """Paginated, multi-filter Historical Multibagger Explorer across ALL matured NSE 5Y cohorts."""
    with SessionLocal() as s:
        disc_run = _latest_run(s, "STEP_1B_FULL_UNIVERSE_DISCOVERY") or _latest_run(s, "STEP_1_SIX_BENCHMARK_AUDIT")
        if not disc_run:
            return {"total": 0, "page": page, "page_size": page_size, "items": [], "sectors": [], "tiers": []}

        q = (
            select(MbWealthCohort, MbCompanyMaster)
            .join(MbCompanyMaster, MbCompanyMaster.company_id == MbWealthCohort.company_id)
            .where(
                MbWealthCohort.run_id == disc_run.run_id,
                MbWealthCohort.cohort_type == cohort_type,
            )
        )
        if min_multiple is not None:
            q = q.where(MbWealthCohort.terminal_wealth_multiple >= min_multiple)
        if max_multiple is not None:
            q = q.where(MbWealthCohort.terminal_wealth_multiple <= max_multiple)
        if tier and tier != "ALL":
            q = q.where(MbWealthCohort.terminal_tier == tier)
        if sector and sector != "ALL":
            if sector == "Not Disclosed":
                q = q.where(MbCompanyMaster.sector.is_(None))
            else:
                q = q.where(MbCompanyMaster.sector == sector)
        if status and status != "ALL":
            q = q.where(MbCompanyMaster.status == status)
        if max_drawdown_worse_than is not None:
            q = q.where(MbWealthCohort.max_interim_drawdown_pct >= max_drawdown_worse_than)
        if search and search.strip():
            pat = f"%{search.strip()}%"
            q = q.where(or_(MbWealthCohort.symbol.ilike(pat), MbCompanyMaster.legal_name.ilike(pat), MbCompanyMaster.sector.ilike(pat)))

        # Distinct filter facets from this run+cohort_type
        sectors = sorted([
            r[0] for r in s.execute(
                select(func.coalesce(MbCompanyMaster.sector, "Not Disclosed"))
                .join(MbWealthCohort, MbWealthCohort.company_id == MbCompanyMaster.company_id)
                .where(MbWealthCohort.run_id == disc_run.run_id, MbWealthCohort.cohort_type == cohort_type)
                .distinct()
            ).all() if r[0]
        ])
        tiers = sorted([
            r[0] for r in s.execute(
                select(MbWealthCohort.terminal_tier)
                .where(MbWealthCohort.run_id == disc_run.run_id, MbWealthCohort.cohort_type == cohort_type)
                .distinct()
            ).all() if r[0]
        ])

        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        sort_cols = {
            "terminal_wealth_multiple": MbWealthCohort.terminal_wealth_multiple,
            "cagr_pct": MbWealthCohort.cagr_pct,
            "max_interim_drawdown_pct": MbWealthCohort.max_interim_drawdown_pct,
            "peak_wealth_multiple": MbWealthCohort.peak_wealth_multiple,
            "time_to_5x_days": MbWealthCohort.time_to_5x_days,
            "symbol": MbWealthCohort.symbol,
        }
        col = sort_cols.get(sort_by, MbWealthCohort.terminal_wealth_multiple)
        q = q.order_by(desc(col).nullslast() if sort_dir.lower() == "desc" else asc(col).nullslast())
        rows = s.execute(q.offset((page - 1) * page_size).limit(page_size)).all()

        # Check which companies have researched dossiers
        cids_page = [c.company_id for c, _ in rows]
        has_dossier = set(
            s.scalars(select(MbCompanyDossier.company_id).where(MbCompanyDossier.company_id.in_(cids_page)).distinct()).all()
        ) if cids_page else set()

        items = [
            {
                "cohort_id": c.cohort_id,
                "company_id": c.company_id,
                "symbol": c.symbol,
                "legal_name": co.legal_name,
                "sector": co.sector or "Not Disclosed",
                "industry": co.industry or "Not Disclosed",
                "listing_segment": co.listing_segment,
                "status": co.status,
                "is_benchmark_seed": co.is_benchmark_seed,
                "pit_qualification": co.pit_qualification,
                "cohort_type": c.cohort_type,
                "entry_date": c.entry_date.isoformat(),
                "exit_date": c.exit_date.isoformat(),
                "holding_years": c.holding_years,
                "entry_price_actual": c.entry_price_actual,
                "exit_price_actual": c.exit_price_actual,
                "cash_dividends_total_inr": c.cash_dividends_total_inr,
                "net_post_cost_zerodha_ending_inr": c.net_post_cost_zerodha_ending_inr,
                "terminal_wealth_multiple": c.terminal_wealth_multiple,
                "reinvested_tsr_multiple": c.reinvested_tsr_multiple,
                "cagr_pct": c.cagr_pct,
                "max_interim_drawdown_pct": c.max_interim_drawdown_pct,
                "peak_wealth_multiple": c.peak_wealth_multiple,
                "time_to_2x_days": c.time_to_2x_days,
                "time_to_5x_days": c.time_to_5x_days,
                "qualifies_terminal_5x": c.qualifies_terminal_5x,
                "path_5x_classification": c.path_5x_classification,
                "terminal_tier": c.terminal_tier,
                "status_code": c.status_code,
                "has_forensic_dossier": c.company_id in has_dossier,
            }
            for c, co in rows
        ]
        return {
            "run_id": disc_run.run_id,
            "cohort_type": cohort_type,
            "total": total,
            "page": page,
            "page_size": page_size,
            "sectors": sectors,
            "tiers": tiers,
            "items": items,
        }


@router.get("/winners/export.csv")
def api_mb_export_winners_csv(
    cohort_type: str = Query(default="WINDOW_A_2021_TO_2026_EXACT_5Y"),
    min_multiple: float | None = Query(default=None),
) -> StreamingResponse:
    with SessionLocal() as s:
        disc_run = _latest_run(s, "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        if not disc_run:
            raise HTTPException(status_code=404, detail="Discovery run not available.")
        q = (
            select(MbWealthCohort, MbCompanyMaster)
            .join(MbCompanyMaster, MbCompanyMaster.company_id == MbWealthCohort.company_id)
            .where(MbWealthCohort.run_id == disc_run.run_id, MbWealthCohort.cohort_type == cohort_type)
            .order_by(desc(MbWealthCohort.terminal_wealth_multiple))
        )
        if min_multiple is not None:
            q = q.where(MbWealthCohort.terminal_wealth_multiple >= min_multiple)
        rows = s.execute(q).all()

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "symbol", "legal_name", "sector", "status", "entry_date", "exit_date", "holding_years",
        "entry_price_actual", "exit_price_actual", "cash_dividends_inr", "net_zerodha_ending_inr",
        "terminal_wealth_multiple", "cagr_pct", "max_interim_drawdown_pct", "peak_wealth_multiple",
        "time_to_5x_days", "terminal_tier", "status_code",
    ])
    for c, co in rows:
        w.writerow([
            c.symbol, co.legal_name, co.sector or "Not Disclosed", co.status,
            c.entry_date.isoformat(), c.exit_date.isoformat(), c.holding_years,
            c.entry_price_actual, c.exit_price_actual, c.cash_dividends_total_inr,
            c.net_post_cost_zerodha_ending_inr, c.terminal_wealth_multiple, c.cagr_pct,
            c.max_interim_drawdown_pct, c.peak_wealth_multiple, c.time_to_5x_days,
            c.terminal_tier, c.status_code,
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="multibagger_winners_{cohort_type}.csv"'},
    )


@router.get("/company/{symbol}/dossier")
def api_mb_company_dossier(symbol: str) -> dict[str, Any]:
    """Full Forensic Company Deep Dive (cached historical dossier + current candidate score + price chart series)."""
    sym = symbol.strip().upper()
    with SessionLocal() as s:
        co = s.scalar(select(MbCompanyMaster).where(MbCompanyMaster.current_symbol == sym).limit(1))
        if not co:
            raise HTTPException(status_code=404, detail=f"Company '{sym}' not found in Multibagger Lab.")

        # Latest cached historical dossier (or build on-demand if a matured cohort exists!)
        d_row = s.scalar(
            select(MbCompanyDossier)
            .where(MbCompanyDossier.company_id == co.company_id, MbCompanyDossier.dossier_type == "HISTORICAL_WINNER")
            .order_by(desc(MbCompanyDossier.created_at))
            .limit(1)
        )
        dossier = json.loads(d_row.full_dossier_json) if d_row else None
        if dossier is None:
            disc_run = _latest_run(s, "STEP_1B_FULL_UNIVERSE_DISCOVERY")
            coh = s.scalar(
                select(MbWealthCohort)
                .where(
                    MbWealthCohort.company_id == co.company_id,
                    MbWealthCohort.cohort_type.in_(["WINDOW_A_2021_TO_2026_EXACT_5Y", "WINDOW_B_TRAILING_EXACT_5Y", "EARLIER_5Y_2017_2022"]),
                )
                .order_by(desc(MbWealthCohort.created_at))
                .limit(1)
            )
            if coh:
                dossier = build_historical_winner_dossier(s, company=co, cohort=coh)
                s.commit()

        # Latest current candidate snapshot if active
        cand_row = s.scalar(
            select(MbCandidateSnapshot)
            .where(MbCandidateSnapshot.company_id == co.company_id)
            .order_by(desc(MbCandidateSnapshot.created_at))
            .limit(1)
        )
        cand_detail = json.loads(cand_row.detail_json) if cand_row else None

        # Monthly downsampled price series for clean deep-dive chart (1 point/month from 2016..2026)
        px_rows = list(
            s.execute(
                select(MbDailyPrice.trade_date, MbDailyPrice.close)
                .where(MbDailyPrice.company_id == co.company_id)
                .order_by(MbDailyPrice.trade_date.asc())
            ).all()
        )
        monthly_px = []
        seen_ym = set()
        for td, cl in px_rows:
            ym = (td.year, td.month)
            if ym not in seen_ym:
                seen_ym.add(ym)
                monthly_px.append({"date": td.isoformat(), "close": round(float(cl), 2)})
        if px_rows and (not monthly_px or monthly_px[-1]["date"] != px_rows[-1][0].isoformat()):
            monthly_px.append({"date": px_rows[-1][0].isoformat(), "close": round(float(px_rows[-1][1]), 2)})

        # All wealth cohorts for this company from latest discovery run
        disc_run = _latest_run(s, "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        cohorts = []
        if disc_run:
            for c in s.scalars(
                select(MbWealthCohort)
                .where(MbWealthCohort.run_id == disc_run.run_id, MbWealthCohort.company_id == co.company_id)
                .order_by(MbWealthCohort.cohort_type.asc(), MbWealthCohort.entry_date.asc())
            ).all():
                cohorts.append({
                    "cohort_type": c.cohort_type,
                    "entry_date": c.entry_date.isoformat(),
                    "exit_date": c.exit_date.isoformat(),
                    "terminal_wealth_multiple": c.terminal_wealth_multiple,
                    "cagr_pct": c.cagr_pct,
                    "max_interim_drawdown_pct": c.max_interim_drawdown_pct,
                    "peak_wealth_multiple": c.peak_wealth_multiple,
                    "cash_dividends_total_inr": c.cash_dividends_total_inr,
                    "terminal_tier": c.terminal_tier,
                })

        return {
            "identity": {
                "company_id": co.company_id,
                "isin": co.isin,
                "symbol": co.current_symbol,
                "legal_name": co.legal_name,
                "sector": co.sector or "Not Disclosed",
                "industry": co.industry or "Not Disclosed",
                "listing_segment": co.listing_segment,
                "status": co.status,
                "listing_date": co.listing_date.isoformat() if co.listing_date else None,
                "delisting_date": co.delisting_date.isoformat() if co.delisting_date else None,
                "historical_symbols": json.loads(co.historical_symbols_json or "[]"),
            },
            "historical_dossier": dossier,
            "current_candidate": cand_detail,
            "cohorts": cohorts,
            "monthly_price_series": monthly_px,
        }


@router.get("/compare")
def api_mb_compare_companies(symbols: str = Query(..., description="Comma-separated symbols, e.g. CGPOWER,MAZDOCK,GVT&D")) -> dict[str, Any]:
    """Side-by-Side Comparison of up to 6 historical winners / companies."""
    sym_list = [x.strip().upper() for x in symbols.split(",") if x.strip()][:6]
    items = []
    for sym in sym_list:
        try:
            items.append(api_mb_company_dossier(sym))
        except HTTPException:
            continue
    return {"symbols_requested": sym_list, "companies": items}


@router.get("/common-dna")
def api_mb_common_dna() -> dict[str, Any]:
    """Return latest Common Multibagger DNA lift table, split/size audit, within-sector audit & empirical archetypes."""
    with SessionLocal() as s:
        dna = s.scalar(select(MbCommonDnaRun).order_by(desc(MbCommonDnaRun.created_at)).limit(1))
        if not dna:
            return {"status": "NOT_RUN", "feature_lift_table": [], "empirical_archetypes": []}
        summ = json.loads(dna.summary_json or "{}")
        return {
            "dna_run_id": dna.dna_run_id,
            "as_of_date": dna.as_of_date.isoformat(),
            "created_at": dna.created_at.isoformat(),
            "universe_scope": dna.universe_scope,
            "survivorship_flag": dna.survivorship_flag,
            "winners_count": dna.winners_count,
            "controls_count": dna.controls_count,
            "summary": summ,
            "entry_price_and_size_audit": summ.get("entry_price_and_size_audit"),
            "sector_pit_and_within_sector_audit": summ.get("sector_pit_and_within_sector_audit"),
            "feature_lift_table": json.loads(dna.feature_lift_json or "[]"),
            "empirical_archetypes": json.loads(dna.archetypes_json or "[]"),
        }


@router.get("/screeners")
def api_mb_list_screeners() -> dict[str, Any]:
    """Return Step 5A Individual Winner Screeners + Step 5 Common Screener & Chronological ML Model Validation."""
    with SessionLocal() as s:
        all_models = list(s.scalars(select(MbScreenerModel).order_by(desc(MbScreenerModel.created_at))).all())
        indiv: list[dict[str, Any]] = []
        seen_indiv = set()
        common = None
        ml_models: list[dict[str, Any]] = []
        seen_ml = set()

        for m in all_models:
            if m.model_kind == "INDIVIDUAL_WINNER_SCREENER":
                if m.source_symbol in seen_indiv:
                    continue
                seen_indiv.add(m.source_symbol)
                indiv.append({
                    "model_id": m.model_id,
                    "name": m.name,
                    "source_symbol": m.source_symbol,
                    "version": m.version,
                    "validation_status": m.validation_status,
                    "survivorship_flag": m.survivorship_flag,
                    "rules": json.loads(m.rules_json or "{}"),
                    "backtest": json.loads(m.backtest_metrics_json or "{}"),
                    "created_at": m.created_at.isoformat(),
                })
            elif m.model_kind == "COMMON_RULE_SCREENER" and common is None:
                common = {
                    "model_id": m.model_id,
                    "name": m.name,
                    "version": m.version,
                    "validation_status": m.validation_status,
                    "survivorship_flag": m.survivorship_flag,
                    "rules": json.loads(m.rules_json or "{}"),
                    "backtest": json.loads(m.backtest_metrics_json or "{}"),
                    "created_at": m.created_at.isoformat(),
                }
            elif m.model_kind.startswith("ML_") and m.model_kind not in seen_ml:
                seen_ml.add(m.model_kind)
                ml_models.append({
                    "model_id": m.model_id,
                    "model_kind": m.model_kind,
                    "name": m.name,
                    "version": m.version,
                    "validation_status": m.validation_status,
                    "rules": json.loads(m.rules_json or "{}"),
                    "backtest": json.loads(m.backtest_metrics_json or "{}"),
                    "created_at": m.created_at.isoformat(),
                })

        step5_art = _read_artifact_json("STEP5_SCREENER_AND_ML_VALIDATION.json") or {}
        return {
            "overall_ranking_label": step5_art.get("overall_ranking_label", "EXPERIMENTAL_RESEARCH_RANKING"),
            "chronological_split_governance": step5_art.get("chronological_split_governance"),
            "model_comparisons_oos": step5_art.get("model_comparisons_oos", []),
            "overlapping_experimental_baseline": step5_art.get("overlapping_experimental_baseline"),
            "within_sector_model_validation": step5_art.get("within_sector_model_validation"),
            "feature_coverage_audit": step5_art.get("feature_coverage_audit", {}),
            "excluded_features": step5_art.get("excluded_features", []),
            "trained_feature_importances": step5_art.get("trained_feature_importances", {}),
            "common_screener": common,
            "individual_winner_screeners": indiv,
            "ml_models": ml_models,
        }


@router.post("/screeners/evaluate-custom")
def api_mb_evaluate_custom_screener(req: CustomScreenerEvalIn) -> dict[str, Any]:
    """Live interactive editable-rule evaluator: test user-adjusted thresholds on current NSE candidates & historical cohorts."""
    with SessionLocal() as s:
        cand_run = _latest_run(s, "STEP_6_CURRENT_CANDIDATE_SCAN")
        if not cand_run:
            raise HTTPException(status_code=404, detail="Current candidate scan not available.")

        rules_dicts = [r.model_dump() for r in req.rules]
        cands = list(
            s.scalars(
                select(MbCandidateSnapshot)
                .where(MbCandidateSnapshot.run_id == cand_run.run_id, MbCandidateSnapshot.listing_segment == "MAINBOARD")
                .order_by(MbCandidateSnapshot.overall_rank.asc())
            ).all()
        )
        matched_current = []
        for c in cands:
            det = json.loads(c.detail_json or "{}")
            snap = det.get("pit_snapshot") or {}
            px = det.get("price_context") or {}
            feat = {
                **snap,
                "pre_1y_rs_vs_nifty500_pct": px.get("rs_1y_vs_nifty500_pct"),
                "pre_1y_return_pct": px.get("ret_1y_pct"),
                "pre_3m_return_pct": px.get("ret_3m_pct"),
                "dist_from_52w_high_pct": px.get("dist_from_52w_high_pct"),
                "range_compression_20_120": px.get("range_compression_20_120"),
                "log_avg_turnover_20d_cr": (
                    round(__import__("math").log10(max(1e-4, px["avg_daily_turnover_20d_cr"])), 4)
                    if px.get("avg_daily_turnover_20d_cr")
                    else None
                ),
            }
            ok, pct, passed, ev = apply_editable_range_rules(feat, rules_dicts, min_match_ratio=req.min_match_ratio)
            if ok:
                matched_current.append({
                    "symbol": c.symbol,
                    "legal_name": c.legal_name,
                    "sector": c.sector,
                    "composite_score": c.composite_score,
                    "skeptic_verdict": c.skeptic_verdict,
                    "rule_match_pct": pct,
                    "rules_passed": passed,
                    "rules_evaluated": ev,
                })
        return {
            "rules_count": len([r for r in rules_dicts if r.get("enabled", True)]),
            "min_match_ratio": req.min_match_ratio,
            "current_matches_count": len(matched_current),
            "current_matches": matched_current[:100],
        }


@router.get("/candidates")
def api_mb_list_current_candidates(
    segment: str = Query(default="MAINBOARD"),  # MAINBOARD | SME
    view: str = Query(default="ALL"),  # ALL | COMMON_PASS | COMBINED_OVERLAP | WINNER_SCREENER
    winner_symbol: str | None = Query(default=None),
    sector: str | None = Query(default=None),
    mcap_band: str | None = Query(default=None),
    skeptic_verdict: str | None = Query(default=None),
    min_score: float | None = Query(default=None),
    min_completeness: float | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=5, le=200),
) -> dict[str, Any]:
    """Paginated Current NSE Candidate Screener (`MULTIBAGGER_RESEARCH_SCORE_V1`, SME strictly separated)."""
    with SessionLocal() as s:
        cand_run = _latest_run(s, "STEP_6_CURRENT_CANDIDATE_SCAN")
        if not cand_run:
            return {"total": 0, "page": page, "page_size": page_size, "items": [], "sectors": [], "verdicts": []}

        q = select(MbCandidateSnapshot).where(
            MbCandidateSnapshot.run_id == cand_run.run_id,
            MbCandidateSnapshot.listing_segment == segment.upper(),
        )
        if sector and sector != "ALL":
            q = q.where(MbCandidateSnapshot.sector == sector)
        if mcap_band and mcap_band != "ALL":
            q = q.where(MbCandidateSnapshot.market_cap_band == mcap_band)
        if skeptic_verdict and skeptic_verdict != "ALL":
            q = q.where(MbCandidateSnapshot.skeptic_verdict == skeptic_verdict)
        if min_score is not None:
            q = q.where(MbCandidateSnapshot.composite_score >= min_score)
        if min_completeness is not None:
            q = q.where(MbCandidateSnapshot.data_completeness_pct >= min_completeness)
        if search and search.strip():
            pat = f"%{search.strip()}%"
            q = q.where(or_(MbCandidateSnapshot.symbol.ilike(pat), MbCandidateSnapshot.legal_name.ilike(pat), MbCandidateSnapshot.sector.ilike(pat)))

        rows = list(s.scalars(q.order_by(MbCandidateSnapshot.overall_rank.asc())).all())
        parsed = []
        for r in rows:
            det = json.loads(r.detail_json or "{}")
            if view == "COMMON_PASS" and not det.get("passes_common_screener"):
                continue
            if view == "COMBINED_OVERLAP" and not (det.get("passes_common_screener") and (det.get("matched_winner_screeners_count") or 0) >= 2 and r.skeptic_verdict != "REJECTED"):
                continue
            if view == "WINNER_SCREENER" and winner_symbol:
                ws = winner_symbol.strip().upper()
                if not any(m.get("source_symbol") == ws for m in (det.get("matched_winner_screeners") or [])):
                    continue
            parsed.append({
                "company_id": r.company_id,
                "symbol": r.symbol,
                "legal_name": r.legal_name,
                "listing_segment": r.listing_segment,
                "sector": r.sector,
                "industry": r.industry,
                "market_cap_cr": r.market_cap_cr,
                "market_cap_band": r.market_cap_band,
                "overall_rank": r.overall_rank,
                "sector_rank": r.sector_rank,
                "rank_change_vs_prior": det.get("rank_change_vs_prior"),
                "composite_score": r.composite_score,
                "score_version": r.score_version,
                "ranking_label": r.ranking_label,
                "data_completeness_pct": r.data_completeness_pct,
                "skeptic_verdict": r.skeptic_verdict,
                "passes_common_screener": det.get("passes_common_screener"),
                "matched_winner_screeners_count": det.get("matched_winner_screeners_count", 0),
                "matched_winner_screeners": det.get("matched_winner_screeners", []),
                "closest_historical_analogues": det.get("closest_historical_analogues", []),
                "strongest_characteristics": det.get("strongest_characteristics", []),
                "weakest_characteristics": det.get("weakest_characteristics", []),
                "missing_data": det.get("missing_data", []),
                "dimension_scores": det.get("dimension_scores", {}),
                "pit_snapshot": det.get("pit_snapshot", {}),
                "price_context": det.get("price_context", {}),
                "skeptic_report": det.get("skeptic_report", {}),
                "invalidation_triggers": det.get("invalidation_triggers", []),
            })

        sectors = sorted({r.sector for r in rows if r.sector})
        verdicts = sorted({r.skeptic_verdict for r in rows if r.skeptic_verdict})
        total = len(parsed)
        start = (page - 1) * page_size
        return {
            "run_id": cand_run.run_id,
            "as_of_date": cand_run.as_of_date.isoformat(),
            "score_version": "MULTIBAGGER_RESEARCH_SCORE_V1",
            "ranking_label": "EXPERIMENTAL_RESEARCH_RANKING",
            "disclaimer": "Research Similarity & Evidence Score ONLY — NEVER a 5x probability or investment recommendation.",
            "segment": segment.upper(),
            "view": view,
            "total": total,
            "page": page,
            "page_size": page_size,
            "sectors": sectors,
            "verdicts": verdicts,
            "items": parsed[start : start + page_size],
        }


@router.get("/candidates/export.csv")
def api_mb_export_candidates_csv(segment: str = Query(default="MAINBOARD")) -> StreamingResponse:
    with SessionLocal() as s:
        cand_run = _latest_run(s, "STEP_6_CURRENT_CANDIDATE_SCAN")
        if not cand_run:
            raise HTTPException(status_code=404, detail="Current candidate scan not available.")
        rows = list(
            s.scalars(
                select(MbCandidateSnapshot)
                .where(MbCandidateSnapshot.run_id == cand_run.run_id, MbCandidateSnapshot.listing_segment == segment.upper())
                .order_by(MbCandidateSnapshot.overall_rank.asc())
            ).all()
        )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "rank", "symbol", "legal_name", "sector", "mcap_cr", "mcap_band",
        "composite_score", "ranking_label", "data_completeness_pct", "skeptic_verdict",
        "pe_ratio", "pb_ratio", "roe_pct", "roce_pct", "debt_to_equity", "promoter_pct",
    ])
    for r in rows:
        det = json.loads(r.detail_json or "{}")
        sn = det.get("pit_snapshot") or {}
        w.writerow([
            r.overall_rank, r.symbol, r.legal_name, r.sector, r.market_cap_cr, r.market_cap_band,
            r.composite_score, r.ranking_label, r.data_completeness_pct, r.skeptic_verdict,
            sn.get("pe_ratio"), sn.get("pb_ratio"), sn.get("roe_pct"), sn.get("roce_pct"),
            sn.get("debt_to_equity"), sn.get("promoter_pct"),
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="multibagger_current_candidates_{segment.lower()}.csv"'},
    )


@router.get("/ai-workspace")
def api_mb_ai_workspace() -> dict[str, Any]:
    """4-Role AI Research Workspace + 20-Card Manual Verification Audit + Skeptic Queue."""
    with SessionLocal() as s:
        dossiers = list(
            s.scalars(select(MbCompanyDossier).order_by(desc(MbCompanyDossier.created_at)).limit(450)).all()
        )
        seen = set()
        hist_cards = []
        ev_cards = []
        for d in dossiers:
            key = (d.company_id, d.dossier_type)
            if key in seen:
                continue
            seen.add(key)
            obj = json.loads(d.full_dossier_json or "{}")
            if d.dossier_type == "HISTORICAL_WINNER":
                hist_cards.append({
                    "symbol": d.symbol,
                    "as_of_date": d.as_of_date.isoformat(),
                    "version": d.version,
                    "skeptic_verdict": d.skeptic_verdict,
                    "confidence_label": d.confidence_label,
                    "terminal_5y_multiple": (obj.get("wealth_outcome_5y") or {}).get("terminal_wealth_multiple"),
                    "attribution_framework": (obj.get("wealth_creation_attribution") or {}).get("framework"),
                    "top_driver": ((obj.get("ranked_wealth_creation_drivers") or [{}])[0]).get("driver_title"),
                    "data_completeness_pct": (obj.get("independent_skeptic_report") or {}).get("data_completeness_pct"),
                })
            else:
                ev_cards.append({
                    "symbol": d.symbol,
                    "dossier_type": d.dossier_type,
                    "as_of_date": d.as_of_date.isoformat(),
                    "skeptic_verdict": d.skeptic_verdict,
                    "trigger_events": obj.get("trigger_events", []),
                })

        cand_run = _latest_run(s, "STEP_6_CURRENT_CANDIDATE_SCAN")
        skeptic_rejected = []
        skeptic_priority = []
        if cand_run:
            for r in s.scalars(
                select(MbCandidateSnapshot)
                .where(MbCandidateSnapshot.run_id == cand_run.run_id, MbCandidateSnapshot.listing_segment == "MAINBOARD", MbCandidateSnapshot.skeptic_verdict == "REJECTED")
                .order_by(desc(MbCandidateSnapshot.composite_score))
                .limit(20)
            ).all():
                det = json.loads(r.detail_json or "{}")
                skeptic_rejected.append({
                    "symbol": r.symbol,
                    "sector": r.sector,
                    "raw_score": det.get("raw_composite_score"),
                    "capped_score": r.composite_score,
                    "objections": (det.get("skeptic_report") or {}).get("objections", [])[:3],
                })
            for r in s.scalars(
                select(MbCandidateSnapshot)
                .where(MbCandidateSnapshot.run_id == cand_run.run_id, MbCandidateSnapshot.listing_segment == "MAINBOARD", MbCandidateSnapshot.skeptic_verdict == "HIGH_PRIORITY_RESEARCH")
                .order_by(MbCandidateSnapshot.overall_rank.asc())
                .limit(20)
            ).all():
                det = json.loads(r.detail_json or "{}")
                skeptic_priority.append({
                    "rank": r.overall_rank,
                    "symbol": r.symbol,
                    "sector": r.sector,
                    "composite_score": r.composite_score,
                    "data_completeness_pct": r.data_completeness_pct,
                    "strongest_characteristics": det.get("strongest_characteristics", []),
                })

        return {
            "roles": [
                {"role": "RESEARCHER_1_HISTORICAL_WINNER_INVESTIGATOR", "status": "ACTIVE", "dossiers_persisted": len(hist_cards)},
                {"role": "RESEARCHER_2_COMMON_DNA_SCIENTIST", "status": "ACTIVE", "artifact": "COMMON_DNA_LIFT_REPORT.json"},
                {"role": "RESEARCHER_3_CURRENT_CANDIDATE_RESEARCHER", "status": "ACTIVE", "high_priority_queue": len(skeptic_priority)},
                {"role": "RESEARCHER_4_INDEPENDENT_SKEPTIC", "status": "ACTIVE", "rejected_blocks": len(skeptic_rejected)},
            ],
            "twenty_card_manual_audit": _read_artifact_json("TWENTY_CARD_MANUAL_AUDIT.json"),
            "historical_winner_dossiers": hist_cards,
            "event_driven_reviews": ev_cards,
            "skeptic_high_priority_queue": skeptic_priority,
            "skeptic_rejected_queue": skeptic_rejected,
        }


@router.get("/data-integrity")
def api_mb_data_integrity() -> dict[str, Any]:
    """Complete Data Integrity, Coverage by Year & Parameter, CA Proofs, Demerger Links & DQ Flags."""
    with SessionLocal() as s:
        # Coverage by year (read cached price_coverage_by_year_companies from latest Step 1B discovery to avoid 3.7M-row scan!)
        disc_run = _latest_run(s, "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        disc_sum = json.loads(disc_run.summary_json or "{}") if disc_run else {}
        px_by_yr = disc_sum.get("price_coverage_by_year_companies")
        if not px_by_yr:
            px_by_yr = {
                str(int(yr)): int(cnt)
                for yr, cnt in s.execute(
                    select(func.extract("year", MbDailyPrice.trade_date), func.count(func.distinct(MbDailyPrice.company_id)))
                    .group_by(func.extract("year", MbDailyPrice.trade_date))
                    .order_by(func.extract("year", MbDailyPrice.trade_date))
                ).all()
                if yr is not None
            }
        fin_by_yr = {
            str(int(yr)): int(cnt)
            for yr, cnt in s.execute(
                select(func.extract("year", MbPitFinancial.period_end_date), func.count(func.distinct(MbPitFinancial.company_id)))
                .group_by(func.extract("year", MbPitFinancial.period_end_date))
                .order_by(func.extract("year", MbPitFinancial.period_end_date))
            ).all()
            if yr is not None
        }
        shp_by_yr = {
            str(int(yr)): int(cnt)
            for yr, cnt in s.execute(
                select(func.extract("year", MbPitShareholding.period_end_date), func.count(func.distinct(MbPitShareholding.company_id)))
                .group_by(func.extract("year", MbPitShareholding.period_end_date))
                .order_by(func.extract("year", MbPitShareholding.period_end_date))
            ).all()
            if yr is not None
        }

        # Parameter-level non-null coverage in `mb_pit_financials` and `mb_pit_shareholding`
        tot_fin = int(s.scalar(select(func.count()).select_from(MbPitFinancial)) or 0)
        tot_shp = int(s.scalar(select(func.count()).select_from(MbPitShareholding)) or 0)
        param_cov = {}
        if tot_fin > 0:
            for col_name, col_attr in (
                ("revenue_cr", MbPitFinancial.revenue_cr),
                ("operating_profit_cr", MbPitFinancial.operating_profit_cr),
                ("ebitda_cr", MbPitFinancial.ebitda_cr),
                ("pat_cr", MbPitFinancial.pat_cr),
                ("eps_basic", MbPitFinancial.eps_basic),
                ("net_worth_cr", MbPitFinancial.net_worth_cr),
                ("total_debt_cr", MbPitFinancial.total_debt_cr),
                ("cfo_cr", MbPitFinancial.cfo_cr),
                ("capex_cr", MbPitFinancial.capex_cr),
            ):
                nn = int(s.scalar(select(func.count()).select_from(MbPitFinancial).where(col_attr.is_not(None))) or 0)
                param_cov[col_name] = {"non_null_rows": nn, "total_rows": tot_fin, "coverage_pct": round((nn / tot_fin) * 100.0, 1)}
        if tot_shp > 0:
            for col_name, col_attr in (
                ("promoter_pct", MbPitShareholding.promoter_pct),
                ("pledged_pct", MbPitShareholding.pledged_pct),
                ("fii_pct", MbPitShareholding.fii_pct),
                ("dii_pct", MbPitShareholding.dii_pct),
                ("mf_pct", MbPitShareholding.mf_pct),
                ("total_shares", MbPitShareholding.total_shares),
            ):
                nn = int(s.scalar(select(func.count()).select_from(MbPitShareholding).where(col_attr.is_not(None))) or 0)
                param_cov[col_name] = {"non_null_rows": nn, "total_rows": tot_shp, "coverage_pct": round((nn / tot_shp) * 100.0, 1)}

        dq_by_type = {
            ft: int(cnt)
            for ft, cnt in s.execute(
                select(MbDataQualityFlag.flag_type, func.count(MbDataQualityFlag.flag_id)).group_by(MbDataQualityFlag.flag_type)
            ).all()
        }
        recent_dq = [
            {
                "symbol": f.symbol,
                "trade_date": f.trade_date.isoformat(),
                "flag_type": f.flag_type,
                "severity": f.severity,
                "resolved_action": f.resolved_action,
                "detail": json.loads(f.detail_json or "{}"),
            }
            for f in s.scalars(select(MbDataQualityFlag).order_by(desc(MbDataQualityFlag.created_at)).limit(40)).all()
        ]
        demergers = [
            {
                "parent_symbol": d.parent_symbol,
                "successor_symbol": d.successor_symbol,
                "ex_date": d.ex_date.isoformat(),
                "ratio": f"{d.ratio_numerator}:{d.ratio_denominator}",
                "upstox_parent_adjusted": d.upstox_parent_adjusted,
                "valuation_status": d.valuation_status,
                "notes": d.notes,
            }
            for d in s.scalars(select(MbDemergerLink).order_by(desc(MbDemergerLink.ex_date))).all()
        ]
        jobs = [
            {
                "job_name": j.job_name,
                "status": j.status,
                "completed_items": j.completed_items,
                "total_items": j.total_items,
                "failed_items": j.failed_items,
                "updated_at": j.updated_at.isoformat(),
            }
            for j in s.scalars(select(MbIngestionJob).order_by(desc(MbIngestionJob.updated_at))).all()
        ]

        return {
            "table_row_counts": {
                "mb_company_master": int(s.scalar(select(func.count()).select_from(MbCompanyMaster)) or 0),
                "mb_daily_prices": int(s.scalar(select(func.count()).select_from(MbDailyPrice)) or 0),
                "mb_corporate_actions": int(s.scalar(select(func.count()).select_from(MbCorporateAction)) or 0),
                "mb_universe_snapshots": int(s.scalar(select(func.count()).select_from(MbUniverseSnapshot)) or 0),
                "mb_filing_inventory": int(s.scalar(select(func.count()).select_from(MbFilingInventory)) or 0),
                "mb_pit_financials": tot_fin,
                "mb_pit_shareholding": tot_shp,
                "mb_pit_announcements": int(s.scalar(select(func.count()).select_from(MbPitAnnouncement)) or 0),
                "mb_wealth_cohorts": int(s.scalar(select(func.count()).select_from(MbWealthCohort)) or 0),
                "mb_matched_controls": int(s.scalar(select(func.count()).select_from(MbMatchedControl)) or 0),
            },
            "coverage_by_year": {
                "price_companies_by_year": px_by_yr,
                "pit_financial_companies_by_year": fin_by_yr,
                "pit_shareholding_companies_by_year": shp_by_yr,
            },
            "coverage_by_parameter": param_cov,
            "pre_full_run_ca_and_survivorship_proofs": _read_artifact_json("PRE_FULL_RUN_CA_AND_SURVIVORSHIP_PROOFS.json"),
            "verified_demerger_links": demergers,
            "data_quality_flags_by_type": dq_by_type,
            "recent_data_quality_flags": recent_dq,
            "ingestion_jobs": jobs,
            "canonical_reconciliation": _read_artifact_json("CANONICAL_UNIVERSE_RECONCILIATION.json"),
            "step1_future_events_pit_audit": (get_latest_step1_audit(s) or {}).get("future_dated_events_pit_audit"),
        }


@router.get("/prospective")
def api_mb_prospective_tracking(top_k: int = Query(default=50, ge=10, le=250)) -> dict[str, Any]:
    """Workstream 6 — Immutable Prospective Multibagger Tracking Ledger & Multi-Horizon Maturation."""
    with SessionLocal() as s:
        return get_prospective_tracking_summary(s, top_k=top_k)


@router.post("/prospective/snapshot")
def api_mb_record_prospective_snapshot() -> dict[str, Any]:
    """Freeze today's current candidate rankings into the immutable append-only ledger & evaluate matured horizons."""
    with SessionLocal() as s:
        rec = record_prospective_snapshot(s)
        ev = evaluate_prospective_ledger(s)
        return {"snapshot": rec, "evaluation": ev}


@router.get("/reconciliation")
def api_mb_canonical_reconciliation(refresh: bool = Query(default=False)) -> dict[str, Any]:
    """Canonical universe, bars, corporate actions, cohorts & historical winner dossier reconciliation."""
    if not refresh:
        cached = _read_artifact_json("CANONICAL_UNIVERSE_RECONCILIATION.json")
        if cached:
            return cached
    with SessionLocal() as s:
        return build_canonical_reconciliation(s)


@router.get("/v2/shortlist")
def api_mb_v2_shortlist() -> dict[str, Any]:
    """Item #7 & #8 — Simple Multibagger Lab V2 Shortlist Page + Live Isolated V2 Paper Portfolio."""
    cached = _read_artifact_json("V2_CURRENT_SHORTLIST.json")
    wf = _read_artifact_json("V2_WALK_FORWARD_INFLECTION_REPORT.json")
    with SessionLocal() as s:
        paper = get_v2_paper_portfolio_status(s)
        if not cached:
            cached = build_v2_shortlist_and_paper_portfolio(s)
            paper = get_v2_paper_portfolio_status(s)
    return {
        "spec_version": V2_SPEC_VERSION,
        "overall_v2_verdict": (wf or {}).get("overall_v2_verdict", "V2_PENDING_EVALUATION"),
        "shortlist_data": cached,
        "paper_portfolio": paper,
    }


@router.post("/v2/shortlist/refresh")
def api_mb_v2_shortlist_refresh() -> dict[str, Any]:
    """Re-evaluate V2 Shortlist & append under isolated V2 model_version (NEVER modifies V1 2026-12-24 frozen cohort!)."""
    with SessionLocal() as s:
        sl = build_v2_shortlist_and_paper_portfolio(s)
        paper = get_v2_paper_portfolio_status(s)
    return {"shortlist_data": sl, "paper_portfolio": paper}


@router.get("/v2/research-lab")
def api_mb_v2_research_lab() -> dict[str, Any]:
    """Items #2, #3, #4, #5, #6 — Locked Pre-Registered Spec, 6 Loss-Filter Ablation, 5-Phase Walk-Forward & Purged Equal-Weight 1,000-Basket Reality Check."""
    return {
        "spec_version": V2_SPEC_VERSION,
        "loss_filters_spec": LOSS_FILTERS_SPEC,
        "pass_criteria_locked": V2_PASS_CRITERIA,
        "loss_filter_ablation": _read_artifact_json("V2_LOSS_FILTER_ABLATION.json"),
        "walk_forward_inflection": _read_artifact_json("V2_WALK_FORWARD_INFLECTION_REPORT.json"),
        "purged_2021_2026_portfolio_reality_check": _read_artifact_json("PURGED_2021_2026_EQUAL_WEIGHT_PORTFOLIO_REALITY_CHECK.json"),
    }


@router.get("/v2/paper-portfolio")
def api_mb_v2_paper_portfolio() -> dict[str, Any]:
    """Item #8 — Live Mark-to-Market Isolated V2 Paper Portfolio (Zero Live Orders)."""
    with SessionLocal() as s:
        return get_v2_paper_portfolio_status(s)


@router.post("/refresh")
def api_mb_trigger_refresh(
    mode: str = Query(default="DAILY", pattern="^(DAILY|QUARTERLY|EVENT_DRIVEN)$"),
    symbols: str | None = Query(default=None),
) -> dict[str, Any]:
    """Dependency-aware Daily / Quarterly / Event-Driven refresh (append-only; never retrains historical models!)."""
    sym_list = [x.strip().upper() for x in symbols.split(",") if x.strip()] if symbols else None
    with SessionLocal() as s:
        return run_dependency_aware_refresh(s, mode=mode, target_symbols=sym_list)


@router.get("/runs")
def api_mb_list_runs() -> dict[str, Any]:
    with SessionLocal() as s:
        rows = s.scalars(select(MbAuditRun).order_by(desc(MbAuditRun.created_at)).limit(40)).all()
        return {
            "profile_code": MULTIBAGGER_PROFILE,
            "runs": [
                {
                    "run_id": r.run_id,
                    "step_code": r.step_code,
                    "as_of_date": r.as_of_date.isoformat(),
                    "companies_audited": r.companies_audited,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
        }
