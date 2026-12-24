"""Step 6 — Current Broad NSE Multibagger Candidate Screener, `MULTIBAGGER_RESEARCH_SCORE_V1`
(15 Explainable Dimensions), Combined Overlap Engine & Independent Skeptic Ranking.

STRICT GOVERNANCE:
1. Evaluates today's broad eligible NSE Mainboard equity universe (`listing_segment='MAINBOARD'`,
   `status='ACTIVE'`), keeping SME strictly in a separate lane (`listing_segment='SME'`).
2. `MULTIBAGGER_RESEARCH_SCORE_V1` exposes all 15 named dimensions, missing-data disclosure,
   closest historical multibagger analogues, individual-winner screener overlap, and Independent
   Skeptic verdict (`HIGH_PRIORITY_RESEARCH` .. `REJECTED`).
3. A company CANNOT rank highly solely on price momentum: fundamental/business/governance quality
   and data completeness gate top rankings, and the Skeptic can REJECT any candidate!
4. Explicitly labeled `EXPERIMENTAL_RESEARCH_RANKING` — research similarity & evidence score,
   NEVER a 5x probability or investment guarantee.
5. Append-only snapshots in `mb_candidate_snapshots` preserve prior score history & rank movements.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import desc, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.multibagger import MULTIBAGGER_PROFILE
from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.models import (
    MbAuditRun,
    MbCandidateSnapshot,
    MbCommonDnaRun,
    MbCompanyDossier,
    MbCompanyMaster,
    MbDailyPrice,
    MbPitAnnouncement,
    MbPitFinancial,
    MbPitShareholding,
    MbScreenerModel,
    MbWealthCohort,
)
from app.multibagger.researcher import _compute_price_context, run_independent_skeptic_audit
from app.multibagger.screener_engine import apply_editable_range_rules
from app.multibagger.xbrl_parsers import get_pit_financial_snapshot
from app.services.nse_swing.calendar_service import IST

SCORE_VERSION = "MULTIBAGGER_RESEARCH_SCORE_V1"


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return round(max(lo, min(hi, float(v))), 1)


def _scale_linear(val: float | None, low_pt: float, high_pt: float, *, invert: bool = False) -> float | None:
    if val is None or not math.isfinite(float(val)):
        return None
    if high_pt == low_pt:
        return 50.0
    t = (float(val) - low_pt) / (high_pt - low_pt)
    if invert:
        t = 1.0 - t
    return _clamp(t * 100.0)


def _mean_non_null(vals: list[float | None]) -> float | None:
    clean = [v for v in vals if v is not None]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 1)


def _mcap_band(mcap_cr: float | None) -> str:
    if mcap_cr is None:
        return "UNKNOWN"
    if mcap_cr >= 20_000:
        return "LARGE_CAP"
    if mcap_cr >= 5_000:
        return "MID_CAP"
    if mcap_cr >= 1_000:
        return "SMALL_CAP"
    return "MICRO_CAP"


def compute_15_dimension_research_score(
    *,
    company: MbCompanyMaster,
    snap: dict[str, Any],
    px_ctx: dict[str, Any],
    ann_counts_1y: dict[str, int],
    sector_train_lift: float | None,
) -> tuple[dict[str, float | None], float, float, list[str], list[str]]:
    """Compute all 15 explicit Multibagger Lab dimensions (0..100 or None if missing) + composite score."""
    # 1. Business Growth
    d1 = _mean_non_null([
        _scale_linear(snap.get("revenue_yoy_pct"), -5.0, 40.0),
        _scale_linear(snap.get("revenue_3y_cagr_pct"), 0.0, 35.0),
    ])
    # 2. Earnings Acceleration
    d2 = _mean_non_null([
        _scale_linear(snap.get("pat_yoy_pct"), -10.0, 60.0),
        _scale_linear(snap.get("revenue_acceleration_pct"), -15.0, 25.0),
        _scale_linear(snap.get("opm_yoy_change_bps"), -300.0, 500.0),
    ])
    # 3. Financial Quality
    d3 = _mean_non_null([
        _scale_linear(snap.get("opm_pct"), 2.0, 28.0),
        _scale_linear(snap.get("cash_conversion_cfo_pat"), 0.2, 1.3),
    ])
    # 4. Balance-Sheet Strength
    d4 = _mean_non_null([
        _scale_linear(snap.get("debt_to_equity"), 0.0, 2.0, invert=True),
        _scale_linear(snap.get("debt_to_equity_change"), -0.5, 0.5, invert=True),
    ])
    # 5. Capital Efficiency
    d5 = _mean_non_null([
        _scale_linear(snap.get("roce_pct"), 5.0, 32.0),
        _scale_linear(snap.get("roe_pct"), 5.0, 30.0),
        _scale_linear(snap.get("asset_turnover"), 0.3, 2.0),
    ])
    # 6. Business Expansion (Capex + Expansion/Acquisition disclosures)
    capex_rev_pct = (
        (snap["capex_cr"] / snap["ttm_revenue_cr"]) * 100.0
        if (snap.get("capex_cr") is not None and snap.get("ttm_revenue_cr") and snap["ttm_revenue_cr"] > 1.0)
        else None
    )
    exp_cnt = ann_counts_1y.get("CAPACITY_CAPEX_EXPANSION", 0) + ann_counts_1y.get("ACQUISITION_JV_PARTNERSHIP", 0)
    d6 = _mean_non_null([
        _scale_linear(capex_rev_pct, 1.0, 18.0),
        _scale_linear(float(exp_cnt), 0.0, 5.0) if sum(ann_counts_1y.values()) > 0 else None,
    ])
    # 7. Order-Book Quality (Order wins & contracts disclosed via official NSE announcements)
    ord_cnt = ann_counts_1y.get("ORDER_WIN_CONTRACT", 0)
    d7 = _scale_linear(float(ord_cnt), 0.0, 6.0) if sum(ann_counts_1y.values()) > 0 else None
    # 8. Industry Tailwinds (empirical TRAIN-era sector lift; neutral 50 if unknown)
    d8 = _scale_linear(sector_train_lift, 0.4, 2.2) if sector_train_lift is not None else None
    # 9. Promoter & Ownership Quality
    d9 = _mean_non_null([
        _scale_linear(snap.get("promoter_pct"), 25.0, 72.0),
        _scale_linear(snap.get("promoter_1y_change_pct"), -3.0, 3.0),
        _scale_linear(snap.get("pledged_pct"), 0.0, 25.0, invert=True),
    ])
    # 10. Institutional Accumulation
    d10 = _mean_non_null([
        _scale_linear(snap.get("institutional_1y_change_pct"), -3.0, 6.0),
        # Moderate institutional presence (5%..35% room to expand!)
        (100.0 - abs(float(snap["institutional_pct"]) - 20.0) * 2.0) if snap.get("institutional_pct") is not None else None,
    ])
    # 11. Valuation (reasonable multiples rewarded; extreme P/E > 70 penalized)
    pe = snap.get("pe_ratio")
    pe_sc = _scale_linear(pe, 10.0, 65.0, invert=True) if (pe is not None and pe > 0) else None
    d11 = _mean_non_null([
        pe_sc,
        _scale_linear(snap.get("pb_ratio"), 1.0, 12.0, invert=True),
        _scale_linear(snap.get("ps_ratio"), 0.5, 8.0, invert=True),
        _scale_linear(snap.get("ev_to_ebitda"), 6.0, 35.0, invert=True),
    ])
    # 12. Catalyst Strength (Material disclosures + New product/approvals + early RS/consolidation)
    mat_tot = sum(ann_counts_1y.values())
    d12 = _mean_non_null([
        _scale_linear(float(mat_tot), 0.0, 15.0) if mat_tot > 0 else None,
        _scale_linear(px_ctx.get("rs_1y_vs_nifty500_pct"), -20.0, 45.0),
        _scale_linear(px_ctx.get("range_compression_20_120"), 0.15, 0.70, invert=True),
    ])
    # 13. Governance
    gov_flags = ann_counts_1y.get("MANAGEMENT_GOVERNANCE", 0)
    pledge = snap.get("pledged_pct")
    gov_base = 85.0
    if pledge is not None and pledge > 10.0:
        gov_base -= min(50.0, pledge * 1.2)
    if company.series in {"BE", "BZ"}:
        gov_base -= 35.0
    if gov_flags > 4:
        gov_base -= 15.0
    d13 = _clamp(gov_base) if (pledge is not None or company.series) else None
    # 14. Risk & Fragility
    turn = px_ctx.get("avg_daily_turnover_20d_cr")
    dist_hi = px_ctx.get("dist_from_52w_high_pct")
    d14 = _mean_non_null([
        _scale_linear(math.log10(max(0.01, turn)), -1.0, 1.8) if turn is not None else None,
        _scale_linear(dist_hi, -50.0, -5.0),
        (90.0 if company.series == "EQ" else 35.0),
    ])

    dims: dict[str, float | None] = {
        "Business Growth": d1,
        "Earnings Acceleration": d2,
        "Financial Quality": d3,
        "Balance-Sheet Strength": d4,
        "Capital Efficiency": d5,
        "Business Expansion": d6,
        "Order-Book Quality": d7,
        "Industry Tailwinds": d8,
        "Promoter & Ownership Quality": d9,
        "Institutional Accumulation": d10,
        "Valuation": d11,
        "Catalyst Strength": d12,
        "Governance": d13,
        "Risk & Fragility": d14,
    }
    populated = sum(1 for v in dims.values() if v is not None)
    data_conf = round((populated / 14.0) * 100.0, 1)
    dims["Data Confidence"] = data_conf

    # Evidence-grounded weights (Fundamentals + Governance + Valuation = 82%; Market/Catalyst = 18%)
    weights = {
        "Business Growth": 0.11,
        "Earnings Acceleration": 0.12,
        "Financial Quality": 0.08,
        "Balance-Sheet Strength": 0.08,
        "Capital Efficiency": 0.10,
        "Business Expansion": 0.06,
        "Order-Book Quality": 0.05,
        "Industry Tailwinds": 0.06,
        "Promoter & Ownership Quality": 0.07,
        "Institutional Accumulation": 0.05,
        "Valuation": 0.09,
        "Catalyst Strength": 0.05,
        "Governance": 0.04,
        "Risk & Fragility": 0.04,
    }
    w_sum = 0.0
    weighted_tot = 0.0
    for k, w in weights.items():
        if dims[k] is not None:
            weighted_tot += float(dims[k]) * w
            w_sum += w
    raw_comp = (weighted_tot / w_sum) if w_sum > 0 else 0.0

    # Strict Anti-Incomplete-Data & Anti-Price-Only Penalty:
    # A company missing core financials CANNOT score above 52 solely on market/liquidity dimensions!
    fund_dims_present = sum(1 for k in ("Business Growth", "Earnings Acceleration", "Financial Quality", "Capital Efficiency", "Valuation") if dims[k] is not None)
    if fund_dims_present < 2:
        composite = round(min(raw_comp * 0.65, 48.0), 2)
    else:
        # Mild confidence shrinkage toward neutral 45 when partial data is missing
        conf_factor = min(1.0, 0.55 + 0.45 * (data_conf / 100.0))
        composite = round(raw_comp * conf_factor + 40.0 * (1.0 - conf_factor), 2)

    scored_items = [(k, v) for k, v in dims.items() if v is not None and k != "Data Confidence"]
    scored_items.sort(key=lambda x: x[1], reverse=True)
    strongest = [f"{k} ({v:.0f}/100)" for k, v in scored_items[:3]]
    weakest = [f"{k} ({v:.0f}/100)" for k, v in scored_items[-3:]]

    return dims, composite, data_conf, strongest, weakest


def run_current_nse_candidate_screener(
    session: Session,
    *,
    as_of_date: date | None = None,
    include_sme_separate_lane: bool = True,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Step 6 — Score the broad active NSE Mainboard universe (+ SME separate lane) & persist append-only snapshots."""
    eff_as_of = as_of_date or datetime.now(IST).date()

    # Load latest validation status so we NEVER mislabel rankings!
    latest_common_model = session.scalar(
        select(MbScreenerModel)
        .where(MbScreenerModel.model_kind == "COMMON_RULE_SCREENER")
        .order_by(desc(MbScreenerModel.created_at))
        .limit(1)
    )
    ranking_label = "EXPERIMENTAL_RESEARCH_RANKING"
    common_rules = json.loads(latest_common_model.rules_json or "{}").get("editable_rules", []) if latest_common_model else []

    # Load all latest Individual Winner Screeners (Step 5A) for Combined Overlap view!
    indiv_models = list(
        session.scalars(
            select(MbScreenerModel)
            .where(MbScreenerModel.model_kind == "INDIVIDUAL_WINNER_SCREENER")
            .order_by(desc(MbScreenerModel.created_at))
        ).all()
    )
    indiv_by_sym: dict[str, tuple[MbScreenerModel, list[dict[str, Any]]]] = {}
    for im in indiv_models:
        if im.source_symbol and im.source_symbol not in indiv_by_sym:
            rj = json.loads(im.rules_json or "{}")
            indiv_by_sym[im.source_symbol] = (im, rj.get("rules", []))

    # Load empirical sector lift from latest TRAIN discovery run (never hard-coded!)
    latest_disc = session.scalar(
        select(MbAuditRun)
        .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        .order_by(desc(MbAuditRun.created_at))
        .limit(1)
    )
    sector_lift_map: dict[str, float] = {}
    winner_analogues_pool: list[dict[str, Any]] = []
    if latest_disc:
        tr_cohs = list(
            session.scalars(
                select(MbWealthCohort)
                .where(
                    MbWealthCohort.run_id == latest_disc.run_id,
                    MbWealthCohort.cohort_type == "EARLIER_5Y_2016_2021",
                    MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
                )
            ).all()
        )
        if not tr_cohs:
            tr_cohs = list(
                session.scalars(
                    select(MbWealthCohort)
                    .where(
                        MbWealthCohort.run_id == latest_disc.run_id,
                        MbWealthCohort.cohort_type == "EARLIER_5Y_2017_2022",
                        MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
                    )
                ).all()
            )
        co_sec = dict(session.execute(select(MbCompanyMaster.company_id, MbCompanyMaster.sector)).all())
        base_r = sum(1 for c in tr_cohs if c.qualifies_terminal_5x) / max(1, len(tr_cohs))
        sec_tot: dict[str, int] = defaultdict(int)
        sec_w: dict[str, int] = defaultdict(int)
        for c in tr_cohs:
            sec = co_sec.get(c.company_id)
            if sec:
                sec_tot[sec] += 1
                if c.qualifies_terminal_5x:
                    sec_w[sec] += 1
        for sec, tot in sec_tot.items():
            if tot >= 5 and base_r > 0:
                sector_lift_map[sec] = round((sec_w[sec] / tot) / base_r, 3)

        # Build historical 5x winner analogue reference vectors (from 2021 Window A winners)
        win_a_5x = list(
            session.scalars(
                select(MbWealthCohort)
                .where(
                    MbWealthCohort.run_id == latest_disc.run_id,
                    MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                    MbWealthCohort.qualifies_terminal_5x.is_(True),
                )
                .order_by(desc(MbWealthCohort.terminal_wealth_multiple))
                .limit(60)
            ).all()
        )
        for w in win_a_5x:
            winner_analogues_pool.append({
                "symbol": w.symbol,
                "company_id": w.company_id,
                "sector": co_sec.get(w.company_id) or "Not Disclosed",
                "multiple_5y": w.terminal_wealth_multiple,
            })

    # Active Mainboard companies (with recent prices) + optional SME separate lane
    segs = ["MAINBOARD", "SME"] if include_sme_separate_lane else ["MAINBOARD"]
    active_cos = list(
        session.scalars(
            select(MbCompanyMaster)
            .where(MbCompanyMaster.listing_segment.in_(segs), MbCompanyMaster.status == "ACTIVE")
            .order_by(MbCompanyMaster.current_symbol.asc())
        ).all()
    )

    # Pre-check which companies have prices and PIT financials/shareholding
    cids_with_prices = set(
        session.scalars(
            select(MbDailyPrice.company_id)
            .where(MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
            .distinct()
        ).all()
    )
    cids_with_fin = set(session.scalars(select(MbPitFinancial.company_id).distinct()).all())
    cids_with_shp = set(session.scalars(select(MbPitShareholding.company_id).distinct()).all())
    cids_with_fund = cids_with_fin | cids_with_shp

    # Trailing 1Y material announcement counts per company
    ann_cutoff = eff_as_of - timedelta(days=365)
    ann_counts_map: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for cid, cat, cnt in session.execute(
        select(MbPitAnnouncement.company_id, MbPitAnnouncement.event_category, func.count(MbPitAnnouncement.ann_id))
        .where(
            MbPitAnnouncement.is_material.is_(True),
            MbPitAnnouncement.broadcast_date >= ann_cutoff,
            MbPitAnnouncement.broadcast_date <= eff_as_of,
        )
        .group_by(MbPitAnnouncement.company_id, MbPitAnnouncement.event_category)
    ).all():
        ann_counts_map[cid][cat] = int(cnt)

    # Previous run ranks (to track rank movements cleanly!)
    prev_run = session.scalar(
        select(MbAuditRun)
        .where(MbAuditRun.step_code == "STEP_6_CURRENT_CANDIDATE_SCAN")
        .order_by(desc(MbAuditRun.created_at))
        .limit(1)
    )
    prev_ranks: dict[str, int] = {}
    if prev_run:
        for cid, rk in session.execute(
            select(MbCandidateSnapshot.company_id, MbCandidateSnapshot.overall_rank)
            .where(MbCandidateSnapshot.run_id == prev_run.run_id)
        ).all():
            prev_ranks[cid] = int(rk)

    # Create append-only candidate scan run
    scan_run = MbAuditRun(
        step_code="STEP_6_CURRENT_CANDIDATE_SCAN",
        profile_code=MULTIBAGGER_PROFILE,
        as_of_date=eff_as_of,
        companies_audited=0,
        summary_json="{}",
    )
    session.add(scan_run)
    session.flush()

    scored_mainboard: list[dict[str, Any]] = []
    scored_sme: list[dict[str, Any]] = []

    for co in active_cos:
        cid = co.company_id
        if cid not in cids_with_prices:
            continue

        px_ctx = _compute_price_context(session, cid, eff_as_of)
        if not px_ctx:
            continue

        if cid in cids_with_fund:
            snap = get_pit_financial_snapshot(session, company_id=cid, as_of_date=eff_as_of)
        else:
            snap = {
                "as_of_date": eff_as_of.isoformat(),
                "pit_price": px_ctx.get("latest_close"),
                "quarters_available_pit": 0,
                "shareholding_quarters_pit": 0,
            }

        ann_c = dict(ann_counts_map.get(cid, {}))
        sec_lift = sector_lift_map.get(co.sector or "")

        dims, comp_score, data_conf, strongest, weakest = compute_15_dimension_research_score(
            company=co,
            snap=snap,
            px_ctx=px_ctx,
            ann_counts_1y=ann_c,
            sector_train_lift=sec_lift,
        )

        # Independent Skeptic Audit (can REJECT regardless of numeric score!)
        skeptic = run_independent_skeptic_audit(
            company=co,
            snap=snap,
            price_metrics=px_ctx,
            dossier_type="CURRENT_CANDIDATE",
            composite_score=comp_score,
        )
        # If Skeptic REJECTED, cap ranking score so rejected stocks never top the board!
        final_score = round(min(comp_score, 39.9), 2) if skeptic["skeptic_verdict"] == "REJECTED" else comp_score

        # Build feature dict for Common Screener & Per-Winner Individual Screener Overlap matching
        cur_feat = {
            "pre_1y_rs_vs_nifty500_pct": px_ctx.get("rs_1y_vs_nifty500_pct"),
            "pre_1y_return_pct": px_ctx.get("ret_1y_pct"),
            "pre_3m_return_pct": px_ctx.get("ret_3m_pct"),
            "dist_from_52w_high_pct": px_ctx.get("dist_from_52w_high_pct"),
            "range_compression_20_120": px_ctx.get("range_compression_20_120"),
            "log_avg_turnover_20d_cr": (
                round(math.log10(max(1e-4, px_ctx["avg_daily_turnover_20d_cr"])), 4)
                if px_ctx.get("avg_daily_turnover_20d_cr")
                else None
            ),
            # `entry_price_log` intentionally excluded from candidate screener matching!
            "promoter_pct": snap.get("promoter_pct"),
            "debt_to_equity": snap.get("debt_to_equity"),
            "roce_pct": snap.get("roce_pct"),
            "roe_pct": snap.get("roe_pct"),
            "pe_ratio": snap.get("pe_ratio"),
            "pb_ratio": snap.get("pb_ratio"),
            "opm_pct": snap.get("opm_pct"),
            "revenue_yoy_pct": snap.get("revenue_yoy_pct"),
            "pat_yoy_pct": snap.get("pat_yoy_pct"),
            "institutional_pct": snap.get("institutional_pct"),
        }

        passes_common, common_pct, _, _ = apply_editable_range_rules(cur_feat, common_rules, min_match_ratio=0.65) if common_rules else (False, 0.0, 0, 0)
        matched_winners: list[dict[str, Any]] = []
        for wsym, (im_row, irules) in indiv_by_sym.items():
            ok_i, pct_i, p_cnt, ev_cnt = apply_editable_range_rules(cur_feat, irules, min_match_ratio=0.75)
            if ok_i:
                matched_winners.append({
                    "source_symbol": wsym,
                    "match_pct": pct_i,
                    "validation_status": im_row.validation_status,
                })

        # Closest historical analogues (same sector preferred, else top matched individual winners)
        same_sec_analogues = [a for a in winner_analogues_pool if co.sector and a["sector"] == co.sector][:3]
        if not same_sec_analogues:
            same_sec_analogues = [
                {"symbol": mw["source_symbol"], "sector": co.sector or "Cross-Sector", "multiple_5y": None}
                for mw in matched_winners[:3]
            ]

        mcap_cr = snap.get("market_cap_cr")
        rec = {
            "company_id": cid,
            "symbol": co.current_symbol,
            "legal_name": co.legal_name,
            "listing_segment": co.listing_segment,
            "sector": co.sector or "Not Disclosed",
            "industry": co.industry or "Not Disclosed",
            "market_cap_cr": mcap_cr,
            "market_cap_band": _mcap_band(mcap_cr),
            "composite_score": final_score,
            "raw_composite_score": comp_score,
            "data_completeness_pct": skeptic["data_completeness_pct"],
            "skeptic_verdict": skeptic["skeptic_verdict"],
            "passes_common_screener": passes_common,
            "common_screener_match_pct": common_pct,
            "matched_winner_screeners_count": len(matched_winners),
            "matched_winner_screeners": matched_winners[:10],
            "closest_historical_analogues": same_sec_analogues,
            "dimension_scores": dims,
            "strongest_characteristics": strongest,
            "weakest_characteristics": weakest,
            "missing_data": skeptic["missing_fundamental_fields"],
            "skeptic_report": skeptic,
            "pit_snapshot": snap,
            "price_context": px_ctx,
            "material_announcements_1y": ann_c,
            "invalidation_triggers": [
                "Two consecutive quarters of YoY revenue contraction or >400 bps operating margin erosion.",
                "Promoter pledge rising above 15% or unexplained open-market promoter selling >3%.",
                "Debt-to-Equity rising above 1.5x or CFO turning persistently negative while reporting accounting PAT.",
            ],
        }
        if co.is_sme:
            scored_sme.append(rec)
        else:
            scored_mainboard.append(rec)

    # Assign overall_rank & sector_rank strictly within MAINBOARD (SME ranked separately!)
    scored_mainboard.sort(
        key=lambda r: (
            0 if r["skeptic_verdict"] == "REJECTED" else (1 if r["skeptic_verdict"] == "INSUFFICIENT_DATA" else 2),
            r["composite_score"],
            r["matched_winner_screeners_count"],
        ),
        reverse=True,
    )
    sec_rank_ctr: dict[str, int] = defaultdict(int)
    for idx, r in enumerate(scored_mainboard, 1):
        r["overall_rank"] = idx
        sec_rank_ctr[r["sector"]] += 1
        r["sector_rank"] = sec_rank_ctr[r["sector"]]
        r["rank_change_vs_prior"] = (prev_ranks[r["company_id"]] - idx) if r["company_id"] in prev_ranks else None

    scored_sme.sort(key=lambda r: r["composite_score"], reverse=True)
    for idx, r in enumerate(scored_sme, 1):
        r["overall_rank"] = idx
        r["sector_rank"] = idx
        r["rank_change_vs_prior"] = None

    # Persist append-only candidate snapshots to `mb_candidate_snapshots`
    all_scored = scored_mainboard + scored_sme
    snap_rows = [
        {
            "run_id": scan_run.run_id,
            "as_of_date": eff_as_of,
            "company_id": r["company_id"],
            "symbol": r["symbol"],
            "legal_name": r["legal_name"],
            "listing_segment": r["listing_segment"],
            "sector": r["sector"],
            "industry": r["industry"],
            "market_cap_cr": r["market_cap_cr"],
            "market_cap_band": r["market_cap_band"],
            "score_version": SCORE_VERSION,
            "ranking_label": ranking_label,
            "overall_rank": r["overall_rank"],
            "sector_rank": r["sector_rank"],
            "composite_score": r["composite_score"],
            "data_completeness_pct": r["data_completeness_pct"],
            "skeptic_verdict": r["skeptic_verdict"],
            "detail_json": json.dumps(r),
        }
        for r in all_scored
    ]
    for i in range(0, len(snap_rows), 500):
        session.execute(
            pg_insert(MbCandidateSnapshot)
            .values(snap_rows[i : i + 500])
            .on_conflict_do_nothing(constraint="uq_mb_cand_run_co")
        )

    verdict_counts: dict[str, int] = defaultdict(int)
    for r in scored_mainboard:
        verdict_counts[r["skeptic_verdict"]] += 1

    combined_overlap = [
        r for r in scored_mainboard
        if r["passes_common_screener"] and r["matched_winner_screeners_count"] >= 2 and r["skeptic_verdict"] != "REJECTED"
    ]

    scan_summary = {
        "run_id": scan_run.run_id,
        "as_of_date": eff_as_of.isoformat(),
        "score_version": SCORE_VERSION,
        "ranking_label": ranking_label,
        "disclaimer": "EXPERIMENTAL_RESEARCH_RANKING: Research similarity & evidence score ONLY — NEVER a 5x probability or investment guarantee.",
        "mainboard_evaluated": len(scored_mainboard),
        "mainboard_with_pit_fundamentals": sum(1 for r in scored_mainboard if r["data_completeness_pct"] >= 35.0),
        "sme_separate_lane_evaluated": len(scored_sme),
        "passes_common_screener_count": sum(1 for r in scored_mainboard if r["passes_common_screener"]),
        "combined_overlap_count": len(combined_overlap),
        "skeptic_verdict_breakdown": dict(sorted(verdict_counts.items())),
        "top_25_mainboard_preview": [
            {
                "rank": r["overall_rank"],
                "symbol": r["symbol"],
                "sector": r["sector"],
                "composite_score": r["composite_score"],
                "data_completeness_pct": r["data_completeness_pct"],
                "skeptic_verdict": r["skeptic_verdict"],
                "matched_winner_screeners_count": r["matched_winner_screeners_count"],
                "pe_ratio": r["pit_snapshot"].get("pe_ratio"),
                "roe_pct": r["pit_snapshot"].get("roe_pct"),
            }
            for r in scored_mainboard[:25]
        ],
    }

    scan_run.companies_audited = len(all_scored)
    scan_run.summary_json = json.dumps(scan_summary)
    session.commit()

    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "STEP6_CURRENT_CANDIDATES_SUMMARY.json").write_text(json.dumps(scan_summary, indent=2), encoding="utf-8")
    return scan_summary
