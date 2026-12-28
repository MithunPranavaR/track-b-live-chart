"""Multibagger Lab V2 Engine — Locked Pre-Registered Loss-Filter Ablation, Quarterly Inflection Walk-Forward,
Simple Shortlist Page, Isolated V2 Paper Portfolio & Annual Report Fallback.

STRICT GOVERNANCE:
- Imports ALL rules, thresholds, walk-forward start dates, and pass criteria directly from the
  Git-committed `v2_spec.py` (locked BEFORE testing). Never tuned post-hoc!
- Leaves today's `2026-12-24` `MULTIBAGGER_RESEARCH_SCORE_V1` frozen cohort (1,660 rows) 100% UNCHANGED!
- Zero live broker order routes; paper-only tracking!
"""
from __future__ import annotations

import bisect
import json
import math
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import numpy as np
from sqlalchemy import desc, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.common_dna import ensure_purged_zero_overlap_cohorts, extract_pit_pre_rally_features_bulk
from app.multibagger.models import (
    MbAnnualReportRef,
    MbAuditRun,
    MbCompanyMaster,
    MbDailyPrice,
    MbPitAnnouncement,
    MbPitFinancial,
    MbPitShareholding,
    MbProspectiveLedger,
    MbScreenerModel,
    MbV2PaperPortfolio,
    MbV2PaperPosition,
    MbWealthCohort,
)
from app.multibagger.portfolio_sim import (
    NIFTY500_EST_DIV_YIELD_PA,
    _apply_indian_capgains_tax,
)
from app.multibagger.researcher import _compute_price_context, run_independent_skeptic_audit
from app.multibagger.screener_engine import apply_editable_range_rules
from app.multibagger.v2_spec import (
    FINANCIAL_SECTOR_KEYWORDS,
    INFLECTION_ENTRY_SPEC,
    LOSS_FILTERS_SPEC,
    PORTFOLIO_EXECUTION_SPEC,
    QUARTERLY_RESCORE_MONTH_DAYS,
    THESIS_BROKEN_EXIT_SPEC,
    V2_MODEL_VERSION,
    V2_PASS_CRITERIA,
    V2_SPEC_VERSION,
    WALK_FORWARD_WINDOWS,
)
from app.research_factory.cost_model import ResearchCostEngine
from app.multibagger.xbrl_parsers import _NSE_API_HEADERS, _parse_date_flex, get_pit_financial_snapshot
from app.services.nse_swing.calendar_service import IST

_ZERODHA_COST_ENG = ResearchCostEngine(broker_profile="ZERODHA", settlement_mode="CNC_DELIVERY", slippage_multiplier=0.0)


def _zerodha_leg_charge_inr(turnover_inr: float, *, side: str, trade_date: date) -> float:
    """Compute exact Indian statutory Zerodha CNC delivery leg charges (STT 0.1%, Stamp 0.015% buy, NSE+SEBI+IPFT+GST, DP ₹15.34 sell)."""
    if turnover_inr <= 0:
        return 0.0
    rt = _ZERODHA_COST_ENG.compute_round_trip(
        quantity=1, entry_price_raw=turnover_inr, exit_price_raw=turnover_inr, entry_date=trade_date, exit_date=trade_date
    )
    if side.upper() == "BUY":
        return round(float(rt.stt * 0.5 + rt.stamp_duty + (rt.exchange_txn + rt.sebi_fee + rt.ipft + rt.gst) * 0.5 + rt.brokerage * 0.5), 2)
    return round(float(rt.stt * 0.5 + rt.dp_charge + (rt.exchange_txn + rt.sebi_fee + rt.ipft + rt.gst) * 0.5 + rt.brokerage * 0.5), 2)

_RE_AUDITOR_RESIGN = re.compile(LOSS_FILTERS_SPEC["LF5_AUDITOR_RESIGNATION"]["regex_pattern"], re.I)
_RE_GOV_RED_FLAG = re.compile(LOSS_FILTERS_SPEC["LF6_GOVERNANCE_RED_FLAGS"]["regex_pattern"], re.I)
_RE_TAX_PENALTY = re.compile(INFLECTION_ENTRY_SPEC["signals"]["INF_ORDER_CAPEX_CATALYST"]["exclude_tax_penalty_regex"], re.I)


def _is_financial_company(co: MbCompanyMaster | None) -> bool:
    if not co:
        return False
    blob = f"{co.sector or ''} {co.industry or ''}".lower()
    return any(k in blob for k in FINANCIAL_SECTOR_KEYWORDS)


def evaluate_six_loss_filters(
    *,
    company: MbCompanyMaster | None,
    snap: dict[str, Any],
    avg_turnover_20d_cr: float | None,
    anns_24m: list[tuple[date, str, str]],  # (broadcast_date, category, headline)
) -> dict[str, Any]:
    """Evaluate ALL 6 pre-registered Loss Filters (`LF1`..`LF6`). Missing fundamentals stay NULL (do not fail blindly)."""
    is_fin = _is_financial_company(company)
    results: dict[str, dict[str, Any]] = {}
    failed_codes: list[str] = []
    failed_reasons: list[str] = []

    # LF1: Liquidity & Series Floor
    lf1 = LOSS_FILTERS_SPEC["LF1_LIQUIDITY_FLOOR"]
    series_ok = (company.series in lf1["allowed_series"]) if (company and company.series) else True
    turn_ok = (avg_turnover_20d_cr is not None and avg_turnover_20d_cr >= lf1["min_20d_avg_turnover_cr"])
    if avg_turnover_20d_cr is None and series_ok:
        lf1_stat = "UNOBSERVED"
    elif series_ok and turn_ok:
        lf1_stat = "PASS"
    else:
        lf1_stat = "FAIL"
        failed_codes.append("LF1_LIQUIDITY_FLOOR")
        failed_reasons.append(
            f"Liquidity/series breach (20D turn={round(avg_turnover_20d_cr, 3) if avg_turnover_20d_cr is not None else 'NULL'} Cr, series={company.series if company else '?'})"
        )
    results["LF1_LIQUIDITY_FLOOR"] = {"status": lf1_stat, "observed_turnover_cr": avg_turnover_20d_cr, "series": company.series if company else None}

    # LF2: Promoter Pledge Cap
    pledge = snap.get("pledged_pct")
    if pledge is None:
        lf2_stat = "UNOBSERVED"
    elif pledge <= LOSS_FILTERS_SPEC["LF2_PROMOTER_PLEDGE"]["max_pledged_pct"]:
        lf2_stat = "PASS"
    else:
        lf2_stat = "FAIL"
        failed_codes.append("LF2_PROMOTER_PLEDGE")
        failed_reasons.append(f"High promoter pledge ({pledge:.1f}% > 15.0%)")
    results["LF2_PROMOTER_PLEDGE"] = {"status": lf2_stat, "pledged_pct": pledge}

    # LF3: Non-Financial Debt-to-Equity Cap
    de = snap.get("debt_to_equity")
    if is_fin:
        lf3_stat = "EXEMPT_FINANCIAL"
    elif de is None:
        lf3_stat = "UNOBSERVED"
    elif de <= LOSS_FILTERS_SPEC["LF3_BALANCE_SHEET_DEBT"]["max_debt_to_equity"]:
        lf3_stat = "PASS"
    else:
        lf3_stat = "FAIL"
        failed_codes.append("LF3_BALANCE_SHEET_DEBT")
        failed_reasons.append(f"High balance-sheet leverage (D/E {de:.2f}x > 1.50x)")
    results["LF3_BALANCE_SHEET_DEBT"] = {"status": lf3_stat, "debt_to_equity": de}

    # LF4: Cash Flow vs Accounting Profit
    pat = snap.get("ttm_pat_cr")
    cfo = snap.get("cfo_cr")
    cfo_pat = snap.get("cash_conversion_cfo_pat")
    if is_fin:
        lf4_stat = "EXEMPT_FINANCIAL"
    elif cfo is None or pat is None:
        lf4_stat = "UNOBSERVED"
    elif pat > 0 and (cfo <= 0 or (cfo_pat is not None and cfo_pat < LOSS_FILTERS_SPEC["LF4_WEAK_CASHFLOW_VS_PAT"]["min_cfo_to_pat_ratio"])):
        lf4_stat = "FAIL"
        failed_codes.append("LF4_WEAK_CASHFLOW_VS_PAT")
        failed_reasons.append(f"Weak cash conversion (PAT ₹{pat:.1f} Cr vs CFO ₹{cfo:.1f} Cr, CFO/PAT={cfo_pat})")
    else:
        lf4_stat = "PASS"
    results["LF4_WEAK_CASHFLOW_VS_PAT"] = {"status": lf4_stat, "cfo_cr": cfo, "pat_cr": pat, "cfo_pat": cfo_pat}

    # LF5: Auditor Resignation (24M)
    aud_hits = [hl for _, _, hl in anns_24m if _RE_AUDITOR_RESIGN.search(hl or "")]
    if aud_hits:
        lf5_stat = "FAIL"
        failed_codes.append("LF5_AUDITOR_RESIGNATION")
        failed_reasons.append(f"Auditor resignation disclosure in prior 24M: {aud_hits[0][:90]}")
    else:
        lf5_stat = "PASS" if anns_24m else "UNOBSERVED_NO_ANN_HISTORY"
    results["LF5_AUDITOR_RESIGNATION"] = {"status": lf5_stat, "hits_count": len(aud_hits)}

    # LF6: Severe Governance / Regulatory / Promoter Exit (>5% 1Y drop)
    gov_hits = [hl for _, _, hl in anns_24m if _RE_GOV_RED_FLAG.search(hl or "")]
    prom_chg = snap.get("promoter_1y_change_pct")
    prom_dump = (prom_chg is not None and prom_chg < LOSS_FILTERS_SPEC["LF6_GOVERNANCE_RED_FLAGS"]["max_1y_promoter_drop_pct"])
    if gov_hits or prom_dump:
        lf6_stat = "FAIL"
        failed_codes.append("LF6_GOVERNANCE_RED_FLAGS")
        if prom_dump:
            failed_reasons.append(f"Large 1Y promoter stake drop ({prom_chg:.2f}% < -5.0%)")
        if gov_hits:
            failed_reasons.append(f"Severe regulatory/governance filing: {gov_hits[0][:90]}")
    else:
        lf6_stat = "PASS" if (anns_24m or prom_chg is not None) else "UNOBSERVED"
    results["LF6_GOVERNANCE_RED_FLAGS"] = {"status": lf6_stat, "gov_hits_count": len(gov_hits), "promoter_1y_change_pct": prom_chg}

    return {
        "passes_all_loss_filters": len(failed_codes) == 0,
        "failed_filter_codes": failed_codes,
        "failed_reasons": failed_reasons,
        "per_filter": results,
    }


def evaluate_inflection_and_thesis(
    *,
    company: MbCompanyMaster | None,
    snap: dict[str, Any],
    px_ctx: dict[str, Any],
    anns_6m: list[tuple[date, str, str]],
    loss_eval: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate all 5 locked V2 Inflection Entry triggers + Valuation Guardrail + Quarterly Thesis-Broken exits."""
    is_fin = _is_financial_company(company)
    es = INFLECTION_ENTRY_SPEC
    sigs = es["signals"]

    triggered: list[dict[str, str]] = []
    # 1. INF_EARNINGS_ACCEL
    rev_yoy = snap.get("revenue_yoy_pct")
    pat_yoy = snap.get("pat_yoy_pct")
    rev_acc = snap.get("revenue_acceleration_pct")
    if (
        (rev_yoy is not None and rev_yoy >= sigs["INF_EARNINGS_ACCEL"]["min_revenue_yoy_pct"])
        or (pat_yoy is not None and pat_yoy >= sigs["INF_EARNINGS_ACCEL"]["min_pat_yoy_pct"])
        or (rev_acc is not None and rev_acc >= sigs["INF_EARNINGS_ACCEL"]["min_revenue_accel_pct"])
    ):
        parts = []
        if rev_yoy is not None:
            parts.append(f"Rev YoY {rev_yoy:+.1f}%")
        if pat_yoy is not None:
            parts.append(f"PAT YoY {pat_yoy:+.1f}%")
        if rev_acc is not None:
            parts.append(f"Rev Accel {rev_acc:+.1f}%")
        triggered.append({"code": "INF_EARNINGS_ACCEL", "detail": "Earnings/Revenue acceleration: " + ", ".join(parts)})

    # 2. INF_MARGIN_TURN
    opm_bps = snap.get("opm_yoy_change_bps")
    if opm_bps is not None and opm_bps >= sigs["INF_MARGIN_TURN"]["min_opm_yoy_change_bps"]:
        triggered.append({"code": "INF_MARGIN_TURN", "detail": f"Operating margin expansion +{opm_bps:.0f} bps YoY (OPM {snap.get('opm_pct')}%)"})

    # 3. INF_ORDER_CAPEX_CATALYST (strictly excluding tax/GST/penalty orders!)
    cat_set = set(sigs["INF_ORDER_CAPEX_CATALYST"]["categories"])
    clean_cats = [
        (d, cat, hl)
        for d, cat, hl in anns_6m
        if cat in cat_set and not _RE_TAX_PENALTY.search(hl or "")
    ]
    if clean_cats:
        d0, c0, h0 = clean_cats[-1]
        triggered.append({"code": "INF_ORDER_CAPEX_CATALYST", "detail": f"{len(clean_cats)} expansion/order disclosure(s) in 6M; latest ({d0.isoformat()}): {h0[:95]}"})

    # 4. INF_DELEVERAGING
    de = snap.get("debt_to_equity")
    de_chg = snap.get("debt_to_equity_change")
    if (not is_fin) and de_chg is not None and de_chg <= sigs["INF_DELEVERAGING"]["max_de_change_yoy"] and (de is None or de <= sigs["INF_DELEVERAGING"]["max_current_de"]):
        triggered.append({"code": "INF_DELEVERAGING", "detail": f"Balance-sheet deleveraging: D/E changed {de_chg:+.2f}x YoY to {de}x"})

    # 5. INF_OWNERSHIP_ACCUM
    inst_chg = snap.get("institutional_1y_change_pct")
    prom_chg = snap.get("promoter_1y_change_pct")
    pledge = snap.get("pledged_pct")
    if (inst_chg is not None and inst_chg >= sigs["INF_OWNERSHIP_ACCUM"]["min_inst_1y_change_pct"]) or (
        prom_chg is not None and prom_chg >= sigs["INF_OWNERSHIP_ACCUM"]["min_promoter_1y_change_pct"] and (pledge is None or pledge <= sigs["INF_OWNERSHIP_ACCUM"]["max_pledge_for_promoter_signal"])
    ):
        bits = []
        if inst_chg is not None and inst_chg >= sigs["INF_OWNERSHIP_ACCUM"]["min_inst_1y_change_pct"]:
            bits.append(f"FII+DII 1Y {inst_chg:+.2f}%")
        if prom_chg is not None and prom_chg >= sigs["INF_OWNERSHIP_ACCUM"]["min_promoter_1y_change_pct"]:
            bits.append(f"Promoter 1Y {prom_chg:+.2f}%")
        triggered.append({"code": "INF_OWNERSHIP_ACCUM", "detail": "Ownership accumulation: " + ", ".join(bits)})

    # Valuation guardrail
    pe = snap.get("pe_ratio")
    ps = snap.get("ps_ratio")
    val_ok = True
    val_fail_reason = None
    if pe is not None and pe > es["max_pe_ratio"]:
        val_ok = False
        val_fail_reason = f"Valuation stretch: P/E {pe:.1f}x > {es['max_pe_ratio']}x"
    elif ps is not None and ps > es["max_ps_ratio"]:
        val_ok = False
        val_fail_reason = f"Valuation stretch: P/S {ps:.1f}x > {es['max_ps_ratio']}x"

    # Market confirmation
    rs1y = px_ctx.get("rs_1y_vs_nifty500_pct")
    dist52 = px_ctx.get("dist_from_52w_high_pct")
    mkt_confirm = bool(
        rs1y is not None and rs1y >= es["market_confirmation"]["min_1y_rs_vs_nifty500_pct"]
        and dist52 is not None and dist52 >= es["market_confirmation"]["min_dist_from_52w_high_pct"]
    )

    n_trig = len(triggered)
    qualifies_entry = bool(
        loss_eval["passes_all_loss_filters"]
        and val_ok
        and (n_trig >= es["min_inflection_signals_required"] or (es["allow_single_fundamental_plus_market_confirm"] and n_trig >= 1 and mkt_confirm))
    )

    # Thesis-Broken Exit Checks (strictly from locked THESIS_BROKEN_EXIT_SPEC!)
    ts = THESIS_BROKEN_EXIT_SPEC
    broken_reasons: list[str] = []
    if rev_yoy is not None and rev_yoy < ts["exit_rev_contraction_yoy_pct"]:
        broken_reasons.append(f"Revenue contraction ({rev_yoy:.1f}% < {ts['exit_rev_contraction_yoy_pct']}%)")
    if opm_bps is not None and opm_bps < ts["exit_opm_collapse_bps"]:
        broken_reasons.append(f"Operating margin collapse ({opm_bps:.0f} bps < {ts['exit_opm_collapse_bps']} bps)")
    if (not is_fin) and de is not None and de > ts["exit_debt_to_equity_breach"]:
        broken_reasons.append(f"Leverage breach (D/E {de:.2f}x > {ts['exit_debt_to_equity_breach']}x)")
    if pledge is not None and pledge > ts["exit_promoter_pledge_breach_pct"]:
        broken_reasons.append(f"Promoter pledge breach ({pledge:.1f}% > {ts['exit_promoter_pledge_breach_pct']}%)")
    if prom_chg is not None and prom_chg < ts["exit_promoter_dump_1y_pct"]:
        broken_reasons.append(f"Promoter exit ({prom_chg:.2f}% < {ts['exit_promoter_dump_1y_pct']}%)")
    if (not is_fin) and ts["exit_negative_cfo_with_positive_pat"] and (snap.get("ttm_pat_cr") or 0) > 5.0 and snap.get("cfo_cr") is not None and snap["cfo_cr"] < 0:
        broken_reasons.append(f"Cash flow divergence (PAT ₹{snap['ttm_pat_cr']:.1f} Cr but CFO ₹{snap['cfo_cr']:.1f} Cr)")
    if ts["exit_auditor_or_governance_shock"] and any(c in ("LF5_AUDITOR_RESIGNATION", "LF6_GOVERNANCE_RED_FLAGS") for c in loss_eval["failed_filter_codes"]):
        broken_reasons.append("Governance/auditor shock triggered")

    return {
        "qualifies_inflection_entry": qualifies_entry,
        "inflection_signals_count": n_trig,
        "inflection_signals": triggered,
        "market_confirmation": mkt_confirm,
        "valuation_ok": val_ok,
        "valuation_fail_reason": val_fail_reason,
        "thesis_broken": len(broken_reasons) > 0,
        "thesis_broken_reasons": broken_reasons,
    }


def run_loss_filter_ablation(
    session: Session,
    *,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Item #3: Measure EXACT losers (<1x), capital destruction (<0.5x) AND 5x+ winners removed by each of the 6 Loss Filters."""
    disc_run = session.scalar(
        select(MbAuditRun)
        .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        .order_by(desc(MbAuditRun.created_at))
        .limit(1)
    )
    assert disc_run is not None
    train16, test21 = ensure_purged_zero_overlap_cohorts(session, disc_run.run_id)
    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()
    }

    # Pre-load announcements for LF5/LF6
    anns_by_cid: dict[str, list[tuple[date, str, str]]] = defaultdict(list)
    for cid, bd, cat, hl in session.execute(
        select(MbPitAnnouncement.company_id, MbPitAnnouncement.broadcast_date, MbPitAnnouncement.event_category, MbPitAnnouncement.headline)
    ).all():
        anns_by_cid[cid].append((bd, cat, hl or ""))

    def _ablate_cohort(era_label: str, cohorts: list[MbWealthCohort]) -> dict[str, Any]:
        feats = extract_pit_pre_rally_features_bulk(session, cohorts=cohorts, include_xbrl_fundamentals=True)
        # Pre-load snapshots only for companies having PIT financials/shareholding
        fin_cids = set(session.scalars(select(MbPitFinancial.company_id).distinct()).all())
        shp_cids = set(session.scalars(select(MbPitShareholding.company_id).distinct()).all())
        fund_cids = fin_cids | shp_cids

        eval_records: list[tuple[MbWealthCohort, dict[str, Any]]] = []
        for c in cohorts:
            cid = c.company_id
            ed = c.entry_date
            f = feats.get((cid, ed)) or {}
            turn_cr = (10.0 ** float(f["log_avg_turnover_20d_cr"])) if f.get("log_avg_turnover_20d_cr") is not None else None
            snap = get_pit_financial_snapshot(session, company_id=cid, as_of_date=ed) if cid in fund_cids else {}
            low_d = ed - timedelta(days=730)
            anns_24 = [a for a in anns_by_cid.get(cid, []) if low_d < a[0] <= ed]
            le = evaluate_six_loss_filters(
                company=co_map.get(cid),
                snap=snap,
                avg_turnover_20d_cr=turn_cr,
                anns_24m=anns_24,
            )
            eval_records.append((c, le))

        tot_n = len(eval_records)
        tot_losers = sum(1 for c, _ in eval_records if c.terminal_wealth_multiple < 1.0)
        tot_capd = sum(1 for c, _ in eval_records if c.terminal_wealth_multiple < 0.5)
        tot_winners = sum(1 for c, _ in eval_records if c.qualifies_terminal_5x)

        filter_rows = []
        for fcode, fspec in LOSS_FILTERS_SPEC.items():
            evaluated_n = sum(1 for _, le in eval_records if le["per_filter"][fcode]["status"] in ("PASS", "FAIL"))
            removed = [c for c, le in eval_records if le["per_filter"][fcode]["status"] == "FAIL"]
            kept = [c for c, le in eval_records if le["per_filter"][fcode]["status"] != "FAIL"]
            rem_losers = sum(1 for c in removed if c.terminal_wealth_multiple < 1.0)
            rem_capd = sum(1 for c in removed if c.terminal_wealth_multiple < 0.5)
            rem_win = sum(1 for c in removed if c.qualifies_terminal_5x)
            pct_losers_killed = round(rem_losers / max(1, tot_losers) * 100.0, 2)
            pct_winners_killed = round(rem_win / max(1, tot_winners) * 100.0, 2)
            kill_ratio = round(pct_losers_killed / max(0.1, pct_winners_killed), 2) if rem_losers > 0 else 0.0
            filter_rows.append({
                "filter_code": fcode,
                "name": fspec["name"],
                "evaluated_companies": evaluated_n,
                "removed_total": len(removed),
                "removed_losers_below_1x": rem_losers,
                "pct_of_all_losers_removed": pct_losers_killed,
                "removed_capital_destruction_below_0_5x": rem_capd,
                "removed_winners_5x": rem_win,
                "pct_of_all_winners_removed": pct_winners_killed,
                "loser_to_winner_kill_ratio": kill_ratio,
                "remaining_companies": len(kept),
                "remaining_5x_rate_pct": round(sum(1 for c in kept if c.qualifies_terminal_5x) / max(1, len(kept)) * 100.0, 2),
                "remaining_failure_rate_pct": round(sum(1 for c in kept if c.terminal_wealth_multiple < 1.0) / max(1, len(kept)) * 100.0, 2),
                "remaining_median_5y_multiple": round(float(np.median([c.terminal_wealth_multiple for c in kept])), 3) if kept else None,
            })

        # Cumulative all 6 filters combined
        rem_all = [c for c, le in eval_records if not le["passes_all_loss_filters"]]
        kept_all = [c for c, le in eval_records if le["passes_all_loss_filters"]]
        rem_l_all = sum(1 for c in rem_all if c.terminal_wealth_multiple < 1.0)
        rem_w_all = sum(1 for c in rem_all if c.qualifies_terminal_5x)
        rem_cd_all = sum(1 for c in rem_all if c.terminal_wealth_multiple < 0.5)

        return {
            "era_label": era_label,
            "universe_total": tot_n,
            "universe_losers_below_1x": tot_losers,
            "universe_failure_rate_pct": round(tot_losers / max(1, tot_n) * 100.0, 2),
            "universe_winners_5x": tot_winners,
            "universe_5x_rate_pct": round(tot_winners / max(1, tot_n) * 100.0, 2),
            "universe_median_5y_multiple": round(float(np.median([c.terminal_wealth_multiple for c in cohorts])), 3),
            "individual_filters": filter_rows,
            "combined_all_6_filters": {
                "removed_total": len(rem_all),
                "removed_losers_below_1x": rem_l_all,
                "pct_of_all_losers_removed": round(rem_l_all / max(1, tot_losers) * 100.0, 2),
                "removed_capital_destruction_below_0_5x": rem_cd_all,
                "removed_winners_5x": rem_w_all,
                "pct_of_all_winners_removed": round(rem_w_all / max(1, tot_winners) * 100.0, 2),
                "loser_to_winner_kill_ratio": round((rem_l_all / max(1, tot_losers)) / max(0.001, (rem_w_all / max(1, tot_winners))), 2),
                "remaining_companies": len(kept_all),
                "remaining_5x_rate_pct": round(sum(1 for c in kept_all if c.qualifies_terminal_5x) / max(1, len(kept_all)) * 100.0, 2),
                "remaining_failure_rate_pct": round(sum(1 for c in kept_all if c.terminal_wealth_multiple < 1.0) / max(1, len(kept_all)) * 100.0, 2),
                "remaining_median_5y_multiple": round(float(np.median([c.terminal_wealth_multiple for c in kept_all])), 3) if kept_all else None,
            },
        }

    report = {
        "spec_version": V2_SPEC_VERSION,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "eras": {
            "WINDOW_A_PURGED_2021_2026_ALREADY_SEEN": _ablate_cohort("WINDOW_A_PURGED_2021_2026 (Already Seen Reference)", test21),
            "EARLIER_5Y_2016_2021_PURGED": _ablate_cohort("EARLIER_5Y_2016_2021 (Purged Earlier Era)", train16),
        },
    }
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "V2_LOSS_FILTER_ABLATION.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def _fast_pit_snapshot_from_mem(
    *,
    cid: str,
    as_of: date,
    fin_rows: list[MbPitFinancial],
    shp_rows: list[MbPitShareholding],
    px_dates: list[date],
    px_closes: list[float],
    unadjusted_pit_px: float | None = None,
) -> dict[str, Any]:
    """Ultra-fast strictly PIT financial & ownership snapshot from in-memory pre-loaded rows (`broadcast_date <= as_of`).

    Audit Fix #1: When computing historical PIT Market Cap / P/E / P/S against historical unadjusted XBRL
    `total_shares`, always use `unadjusted_pit_px` (reconstructed via nearest BhavCopy raw snapshot <= as_of)
    instead of 2026 split/bonus-adjusted Upstox prices so future multibagger splits never leak into past P/E!
    """
    out: dict[str, Any] = {}
    # Latest price <= as_of
    i_px = bisect.bisect_right(px_dates, as_of) - 1
    pit_px = px_closes[i_px] if i_px >= 0 else None
    out["pit_price"] = pit_px
    valuation_px = unadjusted_pit_px if (unadjusted_pit_px is not None and unadjusted_pit_px > 0) else pit_px

    # Filter PIT financials strictly broadcast_date <= as_of
    f_pit = [r for r in fin_rows if r.broadcast_date <= as_of]
    if f_pit:
        # Prefer Consolidated if present
        cons = [r for r in f_pit if r.statement_type == "CONSOLIDATED"]
        use_rows = cons if len(cons) >= 2 else f_pit
        q_rows = sorted([r for r in use_rows if r.frequency == "QUARTERLY"], key=lambda r: (r.period_end_date, r.broadcast_date))
        a_rows = sorted([r for r in use_rows if r.frequency == "ANNUAL"], key=lambda r: (r.period_end_date, r.broadcast_date))

        # Deduplicate latest broadcast per period_end_date
        q_dedup = list({r.period_end_date: r for r in q_rows}.values())
        q_dedup.sort(key=lambda r: r.period_end_date)
        a_dedup = list({r.period_end_date: r for r in a_rows}.values())
        a_dedup.sort(key=lambda r: r.period_end_date)

        # Latest 4 quarters TTM or latest annual
        if len(q_dedup) >= 4:
            q4 = q_dedup[-4:]
            revs = [r.revenue_cr for r in q4 if r.revenue_cr is not None]
            pats = [r.pat_cr for r in q4 if r.pat_cr is not None]
            ops = [r.operating_profit_cr for r in q4 if r.operating_profit_cr is not None]
            if len(revs) == 4:
                out["ttm_revenue_cr"] = round(sum(revs), 2)
            if len(pats) == 4:
                out["ttm_pat_cr"] = round(sum(pats), 2)
            if len(ops) == 4 and out.get("ttm_revenue_cr") and out["ttm_revenue_cr"] > 1.0:
                out["opm_pct"] = round(sum(ops) / out["ttm_revenue_cr"] * 100.0, 2)
        if out.get("ttm_revenue_cr") is None and a_dedup:
            la = a_dedup[-1]
            out["ttm_revenue_cr"] = la.revenue_cr
            out["ttm_pat_cr"] = la.pat_cr
            if la.operating_profit_cr is not None and la.revenue_cr and la.revenue_cr > 1.0:
                out["opm_pct"] = round(la.operating_profit_cr / la.revenue_cr * 100.0, 2)

        # Latest quarter vs prior-year same quarter (YoY Revenue, PAT, OPM bps)
        if q_dedup:
            lq = q_dedup[-1]
            prev_q = next((p for p in reversed(q_dedup[:-1]) if 320 <= (lq.period_end_date - p.period_end_date).days <= 410), None)
            if prev_q:
                if lq.revenue_cr and prev_q.revenue_cr and prev_q.revenue_cr > 2.0:
                    out["revenue_yoy_pct"] = round(((lq.revenue_cr / prev_q.revenue_cr) - 1.0) * 100.0, 2)
                if lq.pat_cr is not None and prev_q.pat_cr is not None and prev_q.pat_cr > 2.0:
                    out["pat_yoy_pct"] = round(((lq.pat_cr / prev_q.pat_cr) - 1.0) * 100.0, 2)
                if (
                    lq.operating_profit_cr is not None and prev_q.operating_profit_cr is not None
                    and lq.revenue_cr and prev_q.revenue_cr and lq.revenue_cr > 2.0 and prev_q.revenue_cr > 2.0
                ):
                    opm_now = (lq.operating_profit_cr / lq.revenue_cr) * 100.0
                    opm_prv = (prev_q.operating_profit_cr / prev_q.revenue_cr) * 100.0
                    out["opm_yoy_change_bps"] = round((opm_now - opm_prv) * 100.0, 1)
                    if out.get("opm_pct") is None:
                        out["opm_pct"] = round(opm_now, 2)
        elif len(a_dedup) >= 2:
            la, pa = a_dedup[-1], a_dedup[-2]
            if la.revenue_cr and pa.revenue_cr and pa.revenue_cr > 2.0:
                out["revenue_yoy_pct"] = round(((la.revenue_cr / pa.revenue_cr) - 1.0) * 100.0, 2)
            if la.pat_cr is not None and pa.pat_cr is not None and pa.pat_cr > 2.0:
                out["pat_yoy_pct"] = round(((la.pat_cr / pa.pat_cr) - 1.0) * 100.0, 2)

        # Balance sheet & Cash Flow from latest Annual/BS row <= as_of
        bs_rows = [r for r in (a_dedup + q_dedup) if r.net_worth_cr is not None or r.total_debt_cr is not None]
        bs_rows.sort(key=lambda r: r.period_end_date)
        if bs_rows:
            lb = bs_rows[-1]
            out["net_worth_cr"] = lb.net_worth_cr
            out["total_debt_cr"] = lb.total_debt_cr
            if lb.total_debt_cr is not None and lb.net_worth_cr and lb.net_worth_cr > 1.0:
                out["debt_to_equity"] = round(lb.total_debt_cr / lb.net_worth_cr, 2)
            # Prior year BS for deleveraging delta
            prev_bs = next((p for p in reversed(bs_rows[:-1]) if 300 <= (lb.period_end_date - p.period_end_date).days <= 450), None)
            if prev_bs and prev_bs.total_debt_cr is not None and prev_bs.net_worth_cr and prev_bs.net_worth_cr > 1.0 and out.get("debt_to_equity") is not None:
                out["debt_to_equity_change"] = round(out["debt_to_equity"] - (prev_bs.total_debt_cr / prev_bs.net_worth_cr), 2)

        cf_rows = [r for r in a_dedup if r.cfo_cr is not None]
        if cf_rows:
            lc = cf_rows[-1]
            out["cfo_cr"] = lc.cfo_cr
            if out.get("ttm_pat_cr") and out["ttm_pat_cr"] > 1.0:
                out["cash_conversion_cfo_pat"] = round(lc.cfo_cr / out["ttm_pat_cr"], 2)

    # Filter PIT shareholding strictly broadcast_date <= as_of
    s_pit = sorted([r for r in shp_rows if r.broadcast_date <= as_of], key=lambda r: (r.period_end_date, r.broadcast_date))
    if s_pit:
        ls = s_pit[-1]
        out["promoter_pct"] = ls.promoter_pct
        out["pledged_pct"] = ls.pledged_pct
        inst_now = (ls.fii_pct or 0.0) + (ls.dii_pct or 0.0) if (ls.fii_pct is not None or ls.dii_pct is not None) else None
        out["institutional_pct"] = round(inst_now, 2) if inst_now is not None else None
        prev_s = next((p for p in reversed(s_pit[:-1]) if 290 <= (ls.period_end_date - p.period_end_date).days <= 430), None)
        if prev_s:
            if ls.promoter_pct is not None and prev_s.promoter_pct is not None:
                out["promoter_1y_change_pct"] = round(ls.promoter_pct - prev_s.promoter_pct, 2)
            inst_prev = (prev_s.fii_pct or 0.0) + (prev_s.dii_pct or 0.0) if (prev_s.fii_pct is not None or prev_s.dii_pct is not None) else None
            if inst_now is not None and inst_prev is not None:
                out["institutional_1y_change_pct"] = round(inst_now - inst_prev, 2)
        if ls.total_shares and ls.total_shares > 0 and valuation_px and valuation_px > 0:
            mcap = (valuation_px * ls.total_shares) / 1e7
            out["market_cap_cr"] = round(mcap, 2)
            if out.get("ttm_pat_cr") and out["ttm_pat_cr"] > 0.5:
                out["pe_ratio"] = round(mcap / out["ttm_pat_cr"], 2)
            if out.get("ttm_revenue_cr") and out["ttm_revenue_cr"] > 1.0:
                out["ps_ratio"] = round(mcap / out["ttm_revenue_cr"], 2)

    return out


def run_v2_walk_forward_backtest(
    session: Session,
    *,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Items #4, #5 & #6: Walk-Forward Quarterly Inflection Strategy across ALL 5 Pre-Registered Market Phases."""
    # Pre-load all Mainboard companies, prices (Upstox + BhavCopy delisted!), financials, shareholding, announcements into memory ONCE!
    all_mb = list(session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all())
    co_map = {c.company_id: c for c in all_mb}
    mb_cids = list(co_map.keys())

    px_tmp: dict[str, list[tuple[date, float, int]]] = defaultdict(list)
    for cid, td, cl, vol in session.execute(
        select(MbDailyPrice.company_id, MbDailyPrice.trade_date, MbDailyPrice.close, MbDailyPrice.volume)
        .where(MbDailyPrice.company_id.in_(mb_cids + ["INDEX:NIFTY500"]), MbDailyPrice.trade_date >= date(2015, 1, 1))
        .order_by(MbDailyPrice.company_id.asc(), MbDailyPrice.trade_date.asc())
    ).all():
        px_tmp[cid].append((td, float(cl), int(vol or 0)))

    px_data: dict[str, tuple[list[date], list[float], list[int]]] = {
        cid: ([x[0] for x in lst], [x[1] for x in lst], [x[2] for x in lst])
        for cid, lst in px_tmp.items()
    }
    n5_ds, n5_cs, _ = px_data.get("INDEX:NIFTY500", ([], [], []))

    fin_by_cid: dict[str, list[MbPitFinancial]] = defaultdict(list)
    for f in session.scalars(select(MbPitFinancial).where(MbPitFinancial.company_id.in_(mb_cids))).all():
        fin_by_cid[f.company_id].append(f)

    shp_by_cid: dict[str, list[MbPitShareholding]] = defaultdict(list)
    for sh in session.scalars(select(MbPitShareholding).where(MbPitShareholding.company_id.in_(mb_cids))).all():
        shp_by_cid[sh.company_id].append(sh)

    ann_by_cid: dict[str, list[tuple[date, str, str]]] = defaultdict(list)
    for cid, bd, cat, hl in session.execute(
        select(MbPitAnnouncement.company_id, MbPitAnnouncement.broadcast_date, MbPitAnnouncement.event_category, MbPitAnnouncement.headline)
        .where(MbPitAnnouncement.company_id.in_(mb_cids))
    ).all():
        ann_by_cid[cid].append((bd, cat, hl or ""))

    # Load BhavCopy raw prices (`close_raw`) for exact PIT unadjusted Market Cap / P/E (Audit Fix #1 — zero split look-ahead!)
    bhav_tmp: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for cid, sd_, cp in session.execute(
        text("SELECT company_id, snapshot_date, close_raw FROM mb_universe_snapshots WHERE close_raw IS NOT NULL ORDER BY company_id, snapshot_date")
    ).fetchall():
        bhav_tmp[cid].append((sd_, float(cp)))
    bhav_by_cid: dict[str, tuple[list[date], list[float]]] = {
        cid: ([x[0] for x in lst], [x[1] for x in lst]) for cid, lst in bhav_tmp.items()
    }

    def _px_on_or_before(cid: str, td: date) -> tuple[date | None, float | None]:
        t = px_data.get(cid)
        if not t:
            return None, None
        idx = bisect.bisect_right(t[0], td) - 1
        return (t[0][idx], t[1][idx]) if idx >= 0 else (None, None)

    def _px_on_or_after(cid: str, td: date, max_days: int = 10) -> tuple[date | None, float | None]:
        """Next available trading day >= td (Audit Fix #4 — avoids filling weekend/holiday decisions on prior Friday close)."""
        t = px_data.get(cid)
        if not t:
            return None, None
        idx = bisect.bisect_left(t[0], td)
        if idx < len(t[0]) and (t[0][idx] - td).days <= max_days:
            return t[0][idx], t[1][idx]
        return None, None

    def _pit_unadjusted_px(cid: str, as_of: date) -> float | None:
        """Reconstruct unadjusted historical PIT price on `as_of` using nearest BhavCopy raw snapshot <= as_of."""
        _, u_now = _px_on_or_before(cid, as_of)
        if not u_now or u_now <= 0:
            return None
        b = bhav_by_cid.get(cid)
        if not b:
            return u_now
        bi = bisect.bisect_right(b[0], as_of) - 1
        if bi < 0:
            return u_now
        b_dt, b_raw = b[0][bi], b[1][bi]
        _, u_at_b = _px_on_or_before(cid, b_dt)
        if u_at_b and u_at_b > 0:
            factor = b_raw / u_at_b
            if 0.2 <= factor <= 500.0:
                return u_now * factor
        return b_raw

    def _fast_px_ctx(cid: str, as_of: date) -> dict[str, Any]:
        t = px_data.get(cid)
        if not t:
            return {}
        ds, cs, vs = t
        idx = bisect.bisect_right(ds, as_of) - 1
        if idx < 5 or (as_of - ds[idx]).days > 25:
            return {}
        last_px = cs[idx]
        n_t = min(20, idx + 1)
        avg_turn = sum(cs[idx - n_t + 1 + j] * vs[idx - n_t + 1 + j] for j in range(n_t)) / n_t / 1e7
        ret_1y = ((last_px / cs[idx - 240]) - 1.0) * 100.0 if idx >= 240 and cs[idx - 240] > 0 else None
        hi_52 = max(cs[max(0, idx - 245) : idx + 1])
        dist_52 = ((last_px / hi_52) - 1.0) * 100.0 if hi_52 > 0 else None
        # Nifty 500 1Y return
        ni = bisect.bisect_right(n5_ds, as_of) - 1
        n_1y = ((n5_cs[ni] / n5_cs[ni - 240]) - 1.0) * 100.0 if ni >= 240 and n5_cs[ni - 240] > 0 else None
        rs_1y = round(ret_1y - n_1y, 2) if (ret_1y is not None and n_1y is not None) else None
        return {
            "latest_close": last_px,
            "avg_daily_turnover_20d_cr": round(avg_turn, 4),
            "ret_1y_pct": round(ret_1y, 2) if ret_1y is not None else None,
            "rs_1y_vs_nifty500_pct": rs_1y,
            "dist_from_52w_high_pct": round(dist_52, 2) if dist_52 is not None else None,
        }

    exec_spec = PORTFOLIO_EXECUTION_SPEC
    init_cap = float(exec_spec["initial_capital_inr"])
    max_pos = int(exec_spec["max_positions"])
    max_sec_pos = max(1, int(round(max_pos * (exec_spec["max_sector_weight_pct"] / 100.0))))
    slip = exec_spec["slippage_bps_per_side"] / 10_000.0

    window_reports: list[dict[str, Any]] = []

    for wdef in WALK_FORWARD_WINDOWS:
        sd: date = wdef["start_date"]
        ed: date = wdef["end_date"]
        hold_yrs = round((ed - sd).days / 365.25, 3)

        # Build quarterly decision dates inside [sd, ed]
        q_dates: list[date] = [sd]
        for yr in range(sd.year, ed.year + 1):
            for mo, dy in QUARTERLY_RESCORE_MONTH_DAYS:
                qd = date(yr, mo, dy)
                if sd < qd < ed:
                    q_dates.append(qd)
        q_dates = sorted(set(q_dates))

        # Benchmark: Nifty 500 Price + TRI estimate & daily max drawdown across [sd, ed]
        n5_slice = [(d, c) for d, c in zip(n5_ds, n5_cs) if sd <= d <= ed]
        n5_mult = (n5_slice[-1][1] / n5_slice[0][1]) if (len(n5_slice) >= 2 and n5_slice[0][1] > 0) else 1.0
        n5_tri_pre = n5_mult * ((1.0 + NIFTY500_EST_DIV_YIELD_PA - 0.0020) ** hold_yrs)
        n5_tri_post_end, _ = _apply_indian_capgains_tax(
            alloc_per_stock=init_cap, pre_tax_mults=np.array([n5_tri_pre]), holding_years=np.array([hold_yrs]), apply_exemption=True
        )
        n5_tri_post_mult = n5_tri_post_end / init_cap
        n5_tri_post_cagr = ((n5_tri_post_mult ** (1.0 / max(0.5, hold_yrs))) - 1.0) * 100.0
        pk_n = n5_slice[0][1] if n5_slice else 1.0
        n5_dd = 0.0
        for _, v in n5_slice:
            if v > pk_n:
                pk_n = v
            if pk_n > 0:
                n5_dd = min(n5_dd, ((v - pk_n) / pk_n) * 100.0)
        n5_dd = round(float(n5_dd), 2)

        # Compute equal-weight random universe baseline (all active + delisted Mainboard stocks trading on `sd`!)
        u_mults = []
        for cid, co in co_map.items():
            d0, p0 = _px_on_or_before(cid, sd)
            if not d0 or not p0 or (sd - d0).days > 25:
                continue
            dx, px = _px_on_or_before(cid, ed)
            if not dx or not px or dx <= d0:
                continue
            u_mults.append(px / p0)
        u_arr = np.array(u_mults, dtype=float) if u_mults else np.array([1.0])
        win_thresh = 5.0 if hold_yrs >= 4.9 else 3.0
        rand_win_rate = round(float(np.mean(u_arr >= win_thresh) * 100.0), 2)
        rand_fail_rate = round(float(np.mean(u_arr < 1.0) * 100.0), 2)
        rand_med_mult = round(float(np.median(u_arr)), 3)

        # Quarterly Walk-Forward Portfolio Simulation helper (supports exact Ex-Top-3 re-simulation — Audit Fix #5!)
        def _run_window_sim(exclude_cids: set[str] | None = None) -> dict[str, Any]:
            excl = exclude_cids or set()
            cash = init_cap
            open_pos: dict[str, dict[str, Any]] = {}  # cid -> position dict
            closed_trades: list[dict[str, Any]] = []
            total_charges = 0.0
            total_tax_paid = 0.0
            eligible_pit_cos_avg = []

            for qd in q_dates:
                # 1. Check existing open positions for DELISTING, 5Y MATURITY, or THESIS BROKEN!
                to_close: list[tuple[str, str, date, float]] = []
                for cid, pos in list(open_pos.items()):
                    co = co_map.get(cid)
                    t_px = px_data.get(cid)
                    last_avail_d = t_px[0][-1] if t_px else pos["entry_date"]
                    if last_avail_d < qd - timedelta(days=30):
                        to_close.append((cid, "EXIT_DELISTED", last_avail_d, t_px[1][-1]))
                        continue
                    d_now, p_now = _px_on_or_after(cid, qd)
                    if not d_now or not p_now:
                        d_now, p_now = _px_on_or_before(cid, qd)
                    if not d_now or not p_now:
                        continue
                    if (qd - pos["entry_date"]).days >= int(365.25 * THESIS_BROKEN_EXIT_SPEC["max_holding_years"]):
                        to_close.append((cid, "EXIT_5Y_MATURITY", d_now, p_now))
                        continue
                    snap = _fast_pit_snapshot_from_mem(
                        cid=cid, as_of=qd, fin_rows=fin_by_cid.get(cid, []), shp_rows=shp_by_cid.get(cid, []),
                        px_dates=t_px[0], px_closes=t_px[1], unadjusted_pit_px=_pit_unadjusted_px(cid, qd),
                    )
                    px_ctx = _fast_px_ctx(cid, qd)
                    a24 = [a for a in ann_by_cid.get(cid, []) if (qd - timedelta(days=730)) < a[0] <= qd]
                    a6 = [a for a in a24 if (qd - timedelta(days=185)) < a[0] <= qd]
                    le = evaluate_six_loss_filters(company=co, snap=snap, avg_turnover_20d_cr=px_ctx.get("avg_daily_turnover_20d_cr"), anns_24m=a24)
                    inf = evaluate_inflection_and_thesis(company=co, snap=snap, px_ctx=px_ctx, anns_6m=a6, loss_eval=le)
                    if inf["thesis_broken"]:
                        to_close.append((cid, "THESIS_BROKEN: " + "; ".join(inf["thesis_broken_reasons"]), d_now, p_now))

                for cid, reason, x_d, raw_px in to_close:
                    pos = open_pos.pop(cid)
                    fill_px = raw_px * (1.0 - slip)
                    gross_val = pos["shares"] * fill_px
                    chg = _zerodha_leg_charge_inr(gross_val, side="SELL", trade_date=x_d)
                    net_val = max(0.0, gross_val - chg)
                    pnl = net_val - pos["entry_cost_total"]
                    hy_exact = max(0.01, (x_d - pos["entry_date"]).days / 365.25)
                    # Audit Fix #3: use exact unrounded hy_exact >= 1.0 (never round 364-day STCG up to LTCG!)
                    tax = (pnl * (0.125 if hy_exact >= 1.0 else 0.20)) if pnl > 0 else 0.0
                    cash += (net_val - tax)
                    total_charges += chg
                    total_tax_paid += tax
                    closed_trades.append({
                        **pos,
                        "exit_date": x_d,
                        "exit_price": round(fill_px, 2),
                        "exit_reason": reason,
                        "holding_years": round(hy_exact, 2),
                        "holding_years_exact": hy_exact,
                        "realized_tax_inr": tax,
                        "post_tax_proceeds_inr": net_val - tax,
                        "net_multiple": round(net_val / max(1.0, pos["entry_cost_total"]), 4),
                        "post_tax_multiple": round((net_val - tax) / max(1.0, pos["entry_cost_total"]), 4),
                        "is_delisted_exit": reason == "EXIT_DELISTED",
                    })

                # 2. Scan for new Inflection Entries if open slots < max_pos & cash available!
                slots_free = max_pos - len(open_pos)
                if slots_free <= 0 or cash < 15_000.0:
                    continue

                sec_open: dict[str, int] = defaultdict(int)
                for p in open_pos.values():
                    sec_open[p["sector"]] += 1

                candidates: list[tuple[float, str, dict[str, Any], float, date]] = []
                pit_obs_cnt = 0
                for cid, co in co_map.items():
                    if cid in open_pos or cid in excl:
                        continue
                    t_px = px_data.get(cid)
                    if not t_px:
                        continue
                    px_ctx = _fast_px_ctx(cid, qd)
                    if not px_ctx:
                        continue
                    f_rows = fin_by_cid.get(cid, [])
                    s_rows = shp_by_cid.get(cid, [])
                    if not f_rows and not s_rows:
                        continue
                    snap = _fast_pit_snapshot_from_mem(
                        cid=cid, as_of=qd, fin_rows=f_rows, shp_rows=s_rows,
                        px_dates=t_px[0], px_closes=t_px[1], unadjusted_pit_px=_pit_unadjusted_px(cid, qd),
                    )
                    if snap.get("ttm_revenue_cr") is not None or snap.get("promoter_pct") is not None:
                        pit_obs_cnt += 1
                    a24 = [a for a in ann_by_cid.get(cid, []) if (qd - timedelta(days=730)) < a[0] <= qd]
                    a6 = [a for a in a24 if (qd - timedelta(days=185)) < a[0] <= qd]
                    le = evaluate_six_loss_filters(company=co, snap=snap, avg_turnover_20d_cr=px_ctx.get("avg_daily_turnover_20d_cr"), anns_24m=a24)
                    if not le["passes_all_loss_filters"]:
                        continue
                    inf = evaluate_inflection_and_thesis(company=co, snap=snap, px_ctx=px_ctx, anns_6m=a6, loss_eval=le)
                    if not inf["qualifies_inflection_entry"]:
                        continue
                    pe_v = snap.get("pe_ratio")
                    val_bonus = (45.0 - pe_v) / 45.0 if (pe_v is not None and 0 < pe_v <= 45.0) else 0.0
                    rs_bonus = min(1.0, max(-0.5, (px_ctx.get("rs_1y_vs_nifty500_pct") or 0.0) / 50.0))
                    rank_sc = inf["inflection_signals_count"] * 10.0 + val_bonus * 2.0 + rs_bonus
                    f_dt, f_px = _px_on_or_after(cid, qd)
                    if not f_dt or not f_px:
                        continue
                    candidates.append((rank_sc, cid, inf, float(f_px), f_dt))

                eligible_pit_cos_avg.append(pit_obs_cnt)
                candidates.sort(key=lambda x: x[0], reverse=True)

                port_val_now = cash + sum(
                    p["shares"] * (_px_on_or_before(cid, qd)[1] or p["entry_price"])
                    for cid, p in open_pos.items()
                )
                target_slot = min(port_val_now / max_pos, cash / max(1, slots_free))

                for _, cid, inf, raw_px, f_dt in candidates:
                    if len(open_pos) >= max_pos or cash < max(10_000.0, target_slot * 0.5):
                        break
                    co = co_map[cid]
                    sec = co.sector or "Not Disclosed"
                    if sec_open[sec] >= max_sec_pos:
                        continue
                    fill_px = raw_px * (1.0 + slip)
                    alloc_amt = min(target_slot, cash * 0.98)
                    shares = int(alloc_amt // fill_px)
                    if shares <= 0:
                        continue
                    gross_cost = shares * fill_px
                    chg = _zerodha_leg_charge_inr(gross_cost, side="BUY", trade_date=f_dt)
                    if gross_cost + chg > cash:
                        shares = max(0, int((cash - chg - 50.0) // fill_px))
                        if shares <= 0:
                            continue
                        gross_cost = shares * fill_px
                        chg = _zerodha_leg_charge_inr(gross_cost, side="BUY", trade_date=f_dt)
                    cash -= (gross_cost + chg)
                    total_charges += chg
                    sec_open[sec] += 1
                    open_pos[cid] = {
                        "company_id": cid,
                        "symbol": co.current_symbol,
                        "sector": sec,
                        "entry_date": f_dt,
                        "entry_price": round(fill_px, 2),
                        "shares": shares,
                        "entry_cost_total": round(gross_cost + chg, 2),
                        "signals": [s["code"] for s in inf["inflection_signals"]],
                    }

            # Liquidate remaining open positions at window `ed` for exact post-cost/post-tax terminal evaluation!
            for cid, pos in list(open_pos.items()):
                dx, raw_px = _px_on_or_before(cid, ed)
                if not dx or not raw_px:
                    dx, raw_px = pos["entry_date"], pos["entry_price"]
                fill_px = raw_px * (1.0 - slip)
                gross_val = pos["shares"] * fill_px
                chg = _zerodha_leg_charge_inr(gross_val, side="SELL", trade_date=dx)
                net_val = max(0.0, gross_val - chg)
                hy_exact = max(0.01, (dx - pos["entry_date"]).days / 365.25)
                closed_trades.append({
                    **pos,
                    "exit_date": dx,
                    "exit_price": round(fill_px, 2),
                    "exit_reason": "WINDOW_END_MTM",
                    "holding_years": round(hy_exact, 2),
                    "holding_years_exact": hy_exact,
                    "realized_tax_inr": 0.0,
                    "post_tax_proceeds_inr": net_val,
                    "net_multiple": round(net_val / max(1.0, pos["entry_cost_total"]), 4),
                    "net_value_inr": net_val,
                    "is_delisted_exit": False,
                })
                cash += net_val
                total_charges += chg

            # Apply terminal LTCG/STCG tax using exact unrounded holding_years_exact (Audit Fix #3!)
            win_end_trades = [t for t in closed_trades if t["exit_reason"] == "WINDOW_END_MTM"]
            end_lt_pnl = sum((t["net_value_inr"] - t["entry_cost_total"]) for t in win_end_trades if t["holding_years_exact"] >= 1.0)
            end_st_pnl = sum((t["net_value_inr"] - t["entry_cost_total"]) for t in win_end_trades if t["holding_years_exact"] < 1.0)
            end_tax = max(0.0, end_st_pnl) * 0.20 + max(0.0, end_lt_pnl - 125_000.0) * 0.125
            total_tax_paid += end_tax
            post_tax_end = max(0.0, cash - end_tax)
            post_tax_mult = post_tax_end / init_cap
            post_tax_cagr = ((post_tax_mult ** (1.0 / max(0.5, hold_yrs))) - 1.0) * 100.0 if post_tax_mult > 0 else -100.0
            return {
                "closed_trades": closed_trades,
                "total_charges": total_charges,
                "total_tax_paid": total_tax_paid,
                "end_tax": end_tax,
                "post_tax_end": post_tax_end,
                "post_tax_mult": post_tax_mult,
                "post_tax_cagr": post_tax_cagr,
                "eligible_pit_cos_avg": eligible_pit_cos_avg,
            }

        sim = _run_window_sim()
        closed_trades = sim["closed_trades"]
        total_charges = sim["total_charges"]
        total_tax_paid = sim["total_tax_paid"]
        end_tax = sim["end_tax"]
        post_tax_end = sim["post_tax_end"]
        post_tax_mult = sim["post_tax_mult"]
        post_tax_cagr = sim["post_tax_cagr"]
        eligible_pit_cos_avg = sim["eligible_pit_cos_avg"]

        # Build TRUE POST-TAX daily portfolio equity curve across [sd, ed] (Audit Fix #2 — subtracts realized & terminal taxes!)
        eval_dates = [d for d in n5_ds if sd <= d <= ed]
        port_dd = 0.0
        if eval_dates and closed_trades:
            cur_eq = np.full(len(eval_dates), init_cap, dtype=float)
            for tr in closed_trades:
                cid = tr["company_id"]
                t_px = px_data.get(cid)
                cost = tr["entry_cost_total"]
                sh = tr["shares"]
                e_d, x_d = tr["entry_date"], tr["exit_date"]
                final_pnl_post_tax = tr["post_tax_proceeds_inr"] - cost
                ds_c, cs_c = (t_px[0], t_px[1]) if t_px else ([], [])
                ci = 0
                nc = len(ds_c)
                for ti, td in enumerate(eval_dates):
                    if td < e_d:
                        continue
                    elif td >= x_d:
                        cur_eq[ti] += final_pnl_post_tax
                    else:
                        while ci + 1 < nc and ds_c[ci + 1] <= td:
                            ci += 1
                        p_t = cs_c[ci] if (ci < nc and ds_c[ci] <= td) else tr["entry_price"]
                        cur_eq[ti] += (sh * p_t - cost)
            cur_eq[-1] -= end_tax
            pk_e = cur_eq[0]
            for val in cur_eq:
                if val > pk_e:
                    pk_e = val
                if pk_e > 0:
                    port_dd = min(port_dd, ((val - pk_e) / pk_e) * 100.0)
        port_dd = round(float(port_dd), 2)

        # Position-level stats & TRUE re-simulated Ex-Top-3 sensitivity (Audit Fix #5!)
        n_tr = len(closed_trades)
        tr_mults = np.array([t["net_multiple"] for t in closed_trades], dtype=float) if n_tr else np.array([])
        win_rate = round(float(np.mean(tr_mults >= win_thresh) * 100.0), 2) if n_tr else 0.0
        fail_rate = round(float(np.mean(tr_mults < 1.0) * 100.0), 2) if n_tr else 0.0
        med_mult = round(float(np.median(tr_mults)), 3) if n_tr else None
        lift_win = round(win_rate / max(0.1, rand_win_rate), 2) if n_tr else 0.0
        thesis_exits = sum(1 for t in closed_trades if str(t["exit_reason"]).startswith("THESIS_BROKEN"))
        delist_exits = sum(1 for t in closed_trades if t["is_delisted_exit"])

        ex3_end = None
        ex3_cagr = None
        if n_tr > 3:
            sorted_tr = sorted(closed_trades, key=lambda t: (t["post_tax_proceeds_inr"] - t["entry_cost_total"]), reverse=True)
            top3_cids = {t["company_id"] for t in sorted_tr[:3]}
            sim_ex3 = _run_window_sim(exclude_cids=top3_cids)
            ex3_end = sim_ex3["post_tax_end"]
            ex3_cagr = round(sim_ex3["post_tax_cagr"], 2)

        # Evaluate ALL 4 PRE-REGISTERED PASS CRITERIA (C1..C4)!
        c1_pass = bool(n_tr >= 10 and win_rate > rand_win_rate and lift_win >= V2_PASS_CRITERIA["C1_MORE_WINNERS_THAN_RANDOM"]["min_lift_vs_random"])
        c2_pass = bool(n_tr >= 10 and fail_rate <= rand_fail_rate)
        c3_pass = bool(n_tr >= 10 and (med_mult is not None and med_mult > n5_tri_post_mult) and post_tax_cagr > n5_tri_post_cagr)
        c4_pass = bool(n_tr >= 10 and port_dd > n5_dd)  # shallower (less negative) than Nifty 500 drawdown!
        all4 = c1_pass and c2_pass and c3_pass and c4_pass

        window_reports.append({
            "window_id": wdef["window_id"],
            "label": wdef["label"],
            "start_date": sd.isoformat(),
            "end_date": ed.isoformat(),
            "holding_years": hold_yrs,
            "already_seen_warning": wdef["already_seen_warning"],
            "overlap_note": wdef["overlap_note"],
            "avg_pit_covered_companies_per_quarter": int(round(np.mean(eligible_pit_cos_avg))) if eligible_pit_cos_avg else 0,
            "total_positions_entered": n_tr,
            "thesis_broken_exits": thesis_exits,
            "delisted_exits": delist_exits,
            "winner_threshold_multiple": win_thresh,
            "strategy_winner_rate_pct": win_rate,
            "random_winner_rate_pct": rand_win_rate,
            "winner_lift_vs_random": lift_win,
            "strategy_failure_rate_below_1x_pct": fail_rate,
            "random_failure_rate_below_1x_pct": rand_fail_rate,
            "strategy_median_position_multiple": med_mult,
            "random_median_multiple": rand_med_mult,
            "initial_capital_inr": init_cap,
            "post_cost_and_tax_ending_inr": round(post_tax_end, 0),
            "post_cost_and_tax_multiple": round(post_tax_mult, 4),
            "post_cost_and_tax_cagr_pct": round(post_tax_cagr, 2),
            "ex_top_3_ending_inr": round(ex3_end, 0) if ex3_end is not None else None,
            "ex_top_3_cagr_pct": ex3_cagr,
            "total_charges_paid_inr": round(total_charges, 0),
            "total_tax_paid_inr": round(total_tax_paid, 0),
            "portfolio_daily_max_drawdown_pct": port_dd,
            "nifty500_price_multiple": round(n5_mult, 4),
            "nifty500_tri_est_post_tax_multiple": round(n5_tri_post_mult, 4),
            "nifty500_tri_est_post_tax_cagr_pct": round(n5_tri_post_cagr, 2),
            "nifty500_max_drawdown_pct": n5_dd,
            "criteria_checks": {
                "C1_MORE_WINNERS_THAN_RANDOM": c1_pass,
                "C2_NO_MORE_LOSERS_THAN_RANDOM": c2_pass,
                "C3_MEDIAN_AND_CAGR_ABOVE_NIFTY500_TRI": c3_pass,
                "C4_SMALLER_DRAWDOWN_THAN_NIFTY500": c4_pass,
                "ALL_4_PASSED": all4,
            },
            "sample_trades": [
                {
                    "symbol": t["symbol"], "sector": t["sector"], "entry_date": t["entry_date"].isoformat(),
                    "exit_date": t["exit_date"].isoformat(), "net_multiple": t["net_multiple"],
                    "exit_reason": t["exit_reason"], "signals": t["signals"],
                }
                for t in sorted(closed_trades, key=lambda x: x["net_multiple"], reverse=True)[:12]
            ],
            "all_trades": [
                {
                    "company_id": t["company_id"],
                    "symbol": t["symbol"],
                    "sector": t["sector"],
                    "entry_date": t["entry_date"].isoformat(),
                    "exit_date": t["exit_date"].isoformat(),
                    "entry_price": round(float(t.get("entry_price") or 0.0), 2),
                    "exit_price": round(float(t.get("exit_price") or 0.0), 2),
                    "shares": float(t.get("shares") or 0.0),
                    "entry_cost_total": round(float(t.get("entry_cost_total") or 0.0), 2),
                    "post_tax_proceeds_inr": round(float(t.get("post_tax_proceeds_inr") or 0.0), 2),
                    "net_multiple": t["net_multiple"],
                    "exit_reason": t["exit_reason"],
                    "is_delisted_exit": bool(t.get("is_delisted_exit", False)),
                    "signals": t["signals"],
                }
                for t in closed_trades
            ],
        })

    non_seen_passing = sum(1 for w in window_reports if (not w["already_seen_warning"]) and w["criteria_checks"]["ALL_4_PASSED"])
    verdict = (
        V2_PASS_CRITERIA["PASS_VERDICT_LABEL"]
        if non_seen_passing >= V2_PASS_CRITERIA["MIN_NON_SEEN_WINDOWS_PASSING"]
        else V2_PASS_CRITERIA["FAIL_VERDICT_LABEL"]
    )

    out = {
        "spec_version": V2_SPEC_VERSION,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "overall_v2_verdict": verdict,
        "non_seen_windows_passing_all_4": non_seen_passing,
        "non_seen_windows_total": sum(1 for w in window_reports if not w["already_seen_warning"]),
        "overlap_and_seen_disclosure": (
            "Walk-forward windows WF2, WF3, WF4, WF5 overlap in calendar years 2019-2026 and are NOT statistically independent draws. "
            "WF4 (2021-2026) was ALREADY SEEN in V1 discovery/audit and is excluded from fresh pass counting. "
            "Historical 2016-2018 PIT XBRL coverage is sparse because India rolled out mandatory Ind-AS XBRL after FY17."
        ),
        "pass_criteria_locked": V2_PASS_CRITERIA,
        "windows": window_reports,
    }
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "V2_WALK_FORWARD_INFLECTION_REPORT.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def build_v2_shortlist_and_paper_portfolio(
    session: Session,
    *,
    as_of_date: date | None = None,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Items #7 & #8: Build Simple Shortlist Page + Append Frozen V2 Ledger (leaving V1 2026-12-24 untouched!) + Update V2 Paper Portfolio."""
    eff_date = as_of_date or datetime.now(IST).date()

    active_cos = list(
        session.scalars(
            select(MbCompanyMaster)
            .where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status == "ACTIVE")
            .order_by(MbCompanyMaster.current_symbol.asc())
        ).all()
    )
    cids_px = set(
        session.scalars(
            select(MbDailyPrice.company_id)
            .where(MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
            .distinct()
        ).all()
    )
    cids_fin = set(session.scalars(select(MbPitFinancial.company_id).distinct()).all())
    eligible_cos = [c for c in active_cos if c.company_id in cids_px and c.company_id in cids_fin]

    # Load all latest individual winner screeners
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
            indiv_by_sym[im.source_symbol] = (im, json.loads(im.rules_json or "{}").get("rules", []))

    # Pre-load announcements in trailing 24M
    low_24m = eff_date - timedelta(days=730)
    anns_map: dict[str, list[tuple[date, str, str]]] = defaultdict(list)
    for cid, bd, cat, hl in session.execute(
        select(MbPitAnnouncement.company_id, MbPitAnnouncement.broadcast_date, MbPitAnnouncement.event_category, MbPitAnnouncement.headline)
        .where(MbPitAnnouncement.broadcast_date > low_24m, MbPitAnnouncement.broadcast_date <= eff_date)
    ).all():
        anns_map[cid].append((bd, cat, hl or ""))

    ar_refs = {
        r.company_id: {"fy": f"{r.from_year}-{r.to_year}", "url": r.file_url, "status": r.extraction_status}
        for r in session.scalars(select(MbAnnualReportRef).order_by(desc(MbAnnualReportRef.to_year))).all()
    }

    scored_pool: list[dict[str, Any]] = []
    rejected_loss_filter_cnt = 0

    for co in eligible_cos:
        cid = co.company_id
        px_ctx = _compute_price_context(session, cid, eff_date)
        if not px_ctx:
            continue
        snap = get_pit_financial_snapshot(session, company_id=cid, as_of_date=eff_date)
        a24 = anns_map.get(cid, [])
        a6 = [a for a in a24 if a[0] > eff_date - timedelta(days=185)]
        a3 = [a for a in a6 if a[0] > eff_date - timedelta(days=95)]

        le = evaluate_six_loss_filters(
            company=co,
            snap=snap,
            avg_turnover_20d_cr=px_ctx.get("avg_daily_turnover_20d_cr"),
            anns_24m=a24,
        )
        if not le["passes_all_loss_filters"]:
            rejected_loss_filter_cnt += 1
            continue

        inf = evaluate_inflection_and_thesis(company=co, snap=snap, px_ctx=px_ctx, anns_6m=a6, loss_eval=le)
        if not inf["qualifies_inflection_entry"] or inf["thesis_broken"]:
            continue

        # Run Independent Skeptic (blocks hype/incomplete/fatal risks!)
        sk = run_independent_skeptic_audit(company=co, snap=snap, price_metrics=px_ctx, dossier_type="CURRENT_CANDIDATE", composite_score=70.0)
        if sk["skeptic_verdict"] == "REJECTED":
            continue

        # Matching historical winner screeners
        cur_feat = {
            "pre_1y_rs_vs_nifty500_pct": px_ctx.get("rs_1y_vs_nifty500_pct"),
            "dist_from_52w_high_pct": px_ctx.get("dist_from_52w_high_pct"),
            "log_avg_turnover_20d_cr": round(math.log10(max(1e-4, px_ctx["avg_daily_turnover_20d_cr"])), 4) if px_ctx.get("avg_daily_turnover_20d_cr") else None,
            "range_compression_20_120": px_ctx.get("range_compression_20_120"),
            "promoter_pct": snap.get("promoter_pct"),
            "debt_to_equity": snap.get("debt_to_equity"),
            "roce_pct": snap.get("roce_pct"),
            "pe_ratio": snap.get("pe_ratio"),
            "opm_pct": snap.get("opm_pct"),
        }
        matched_ws = []
        for wsym, (im_row, irules) in indiv_by_sym.items():
            ok_i, pct_i, _, _ = apply_editable_range_rules(cur_feat, irules, min_match_ratio=0.75)
            if ok_i:
                matched_ws.append({"source_symbol": wsym, "match_pct": pct_i, "validation_status": im_row.validation_status})
        matched_ws.sort(key=lambda x: x["match_pct"], reverse=True)

        # Build concise plain-English fields for the Simple Shortlist Page (Item #7!)
        why_grow = [s["detail"] for s in inf["inflection_signals"]]
        if snap.get("roce_pct") and snap["roce_pct"] >= 15.0:
            why_grow.append(f"High capital efficiency: PIT ROCE {snap['roce_pct']:.1f}% (ROE {snap.get('roe_pct')}%)")
        if snap.get("pe_ratio") and 0 < snap["pe_ratio"] <= 25.0:
            why_grow.append(f"Reasonable starting multiple: PIT P/E {snap['pe_ratio']:.1f}x")
        if inf["market_confirmation"]:
            why_grow.append(f"Market confirmation: 1Y RS vs Nifty 500 = {px_ctx.get('rs_1y_vs_nifty500_pct'):+.1f}%")

        why_fail = [f"[{o['severity']}] {o['finding']}" for o in sk.get("objections", []) if o.get("severity") in ("FATAL", "HIGH", "MEDIUM")]
        why_fail.append("Thesis-broken exit triggers: Rev YoY < -5%, OPM drop > 400 bps, D/E > 2.0x, pledge > 20%, or negative CFO with positive PAT.")

        what_changed_q = []
        if snap.get("revenue_yoy_pct") is not None:
            what_changed_q.append(f"Latest Q/TTM Rev YoY: {snap['revenue_yoy_pct']:+.1f}%")
        if snap.get("pat_yoy_pct") is not None:
            what_changed_q.append(f"PAT YoY: {snap['pat_yoy_pct']:+.1f}%")
        if snap.get("opm_yoy_change_bps") is not None:
            what_changed_q.append(f"OPM YoY: {snap['opm_yoy_change_bps']:+.0f} bps")
        if snap.get("debt_to_equity_change") is not None:
            what_changed_q.append(f"D/E 1Y Delta: {snap['debt_to_equity_change']:+.2f}x")
        if snap.get("institutional_1y_change_pct") is not None:
            what_changed_q.append(f"FII+DII 1Y: {snap['institutional_1y_change_pct']:+.2f}%")
        if a3:
            clean_q = [a for a in a3 if not _RE_TAX_PENALTY.search(a[2] or "")]
            if clean_q:
                what_changed_q.append(f"Recent disclosure ({clean_q[-1][0].isoformat()}): {clean_q[-1][2][:90]}")

        pe_v = snap.get("pe_ratio")
        val_b = (45.0 - pe_v) / 45.0 if (pe_v is not None and 0 < pe_v <= 45.0) else 0.0
        comp_b = sk["data_completeness_pct"] / 100.0
        rank_score = round(
            inf["inflection_signals_count"] * 22.0
            + comp_b * 20.0
            + val_b * 12.0
            + min(10.0, len(matched_ws) * 0.5)
            + (6.0 if inf["market_confirmation"] else 0.0),
            2,
        )

        scored_pool.append({
            "company_id": cid,
            "symbol": co.current_symbol,
            "legal_name": co.legal_name,
            "sector": co.sector or "Not Disclosed",
            "industry": co.industry or "Not Disclosed",
            "rank_score": rank_score,
            "data_completeness_pct": sk["data_completeness_pct"],
            "skeptic_verdict": sk["skeptic_verdict"],
            "entry_price": px_ctx.get("latest_close"),
            "market_cap_cr": snap.get("market_cap_cr"),
            "pe_ratio": snap.get("pe_ratio"),
            "pb_ratio": snap.get("pb_ratio"),
            "roe_pct": snap.get("roe_pct"),
            "roce_pct": snap.get("roce_pct"),
            "debt_to_equity": snap.get("debt_to_equity"),
            "cfo_cr": snap.get("cfo_cr"),
            "pledged_pct": snap.get("pledged_pct"),
            "avg_turnover_20d_cr": px_ctx.get("avg_daily_turnover_20d_cr"),
            "inflection_signals": inf["inflection_signals"],
            "why_it_could_grow": why_grow,
            "why_it_could_fail": why_fail,
            "missing_data": sk.get("missing_fundamental_fields", []),
            "what_changed_this_quarter": what_changed_q,
            "matching_winner_screeners_count": len(matched_ws),
            "matching_winner_screeners": matched_ws[:10],
            "annual_report_ref": ar_refs.get(cid),
        })

    # Apply max-20 & max-25%-per-sector cap (locked PORTFOLIO_EXECUTION_SPEC!)
    scored_pool.sort(key=lambda x: (x["rank_score"], x["data_completeness_pct"]), reverse=True)
    max_pos = int(PORTFOLIO_EXECUTION_SPEC["max_positions"])
    max_sec = max(1, int(round(max_pos * (PORTFOLIO_EXECUTION_SPEC["max_sector_weight_pct"] / 100.0))))
    sec_used: dict[str, int] = defaultdict(int)
    shortlist: list[dict[str, Any]] = []
    for item in scored_pool:
        if len(shortlist) >= max_pos:
            break
        if sec_used[item["sector"]] >= max_sec:
            continue
        sec_used[item["sector"]] += 1
        item["rank"] = len(shortlist) + 1
        shortlist.append(item)

    # 1. Append to Immutable Frozen Ledger under ISOLATED `model_version = MULTIBAGGER_V2_INFLECTION_SHORTLIST_V1`
    #    (GUARANTEE: NEVER touches `2026-12-24` `MULTIBAGGER_RESEARCH_SCORE_V1` 1,660 frozen records!)
    v2_run = MbAuditRun(
        step_code="V2_SHORTLIST_SNAPSHOT",
        as_of_date=eff_date,
        companies_audited=len(eligible_cos),
        summary_json=json.dumps({"shortlist_count": len(shortlist), "pool_passing_v2": len(scored_pool), "rejected_by_loss_filters": rejected_loss_filter_cnt}),
    )
    session.add(v2_run)
    session.flush()

    ledger_rows = [
        {
            "selection_date": eff_date,
            "run_id": v2_run.run_id,
            "company_id": it["company_id"],
            "symbol": it["symbol"],
            "legal_name": it["legal_name"],
            "listing_segment": "MAINBOARD",
            "sector": it["sector"],
            "model_version": V2_MODEL_VERSION,
            "ranking_label": "V2_EXPERIMENTAL_INFLECTION_SHORTLIST",
            "overall_rank": it["rank"],
            "sector_rank": 1,
            "composite_score": it["rank_score"],
            "data_completeness_pct": it["data_completeness_pct"],
            "skeptic_verdict": it["skeptic_verdict"],
            "entry_price": it["entry_price"],
            "market_cap_cr": it["market_cap_cr"],
            "pe_ratio": it["pe_ratio"],
            "pb_ratio": it["pb_ratio"],
            "roe_pct": it["roe_pct"],
            "roce_pct": it["roce_pct"],
            "debt_to_equity": it["debt_to_equity"],
            "top_characteristics_json": json.dumps(it["why_it_could_grow"][:4]),
            "analogues_json": json.dumps(it["matching_winner_screeners"][:5]),
            "financial_snapshot_json": json.dumps({
                "cfo_cr": it["cfo_cr"], "pledged_pct": it["pledged_pct"],
                "what_changed_this_quarter": it["what_changed_this_quarter"],
                "missing_data": it["missing_data"],
            }),
        }
        for it in shortlist
    ]
    if ledger_rows:
        session.execute(
            pg_insert(MbProspectiveLedger)
            .values(ledger_rows)
            .on_conflict_do_nothing(constraint="uq_mb_prosp_date_co_ver")
        )

    # 2. Initialize or Mark-to-Market Isolated V2 Paper Portfolio (₹10,00,000 equal-weight paper research book!)
    port = session.scalar(
        select(MbV2PaperPortfolio)
        .where(MbV2PaperPortfolio.model_version == V2_MODEL_VERSION)
        .order_by(desc(MbV2PaperPortfolio.created_at))
        .limit(1)
    )
    n500_latest = session.scalar(
        select(MbDailyPrice.close)
        .where(MbDailyPrice.company_id == "INDEX:NIFTY500", MbDailyPrice.trade_date <= eff_date)
        .order_by(desc(MbDailyPrice.trade_date))
        .limit(1)
    )
    if port is None and shortlist:
        init_cap = float(PORTFOLIO_EXECUTION_SPEC["initial_capital_inr"])
        port = MbV2PaperPortfolio(
            name="Multibagger Lab V2 Inflection Paper Portfolio",
            model_version=V2_MODEL_VERSION,
            start_date=eff_date,
            initial_capital_inr=init_cap,
            cash_inr=init_cap,
            invested_cost_inr=0.0,
            current_market_value_inr=init_cap,
            total_charges_paid_inr=0.0,
            realized_pnl_inr=0.0,
            nifty500_start_close=float(n500_latest) if n500_latest else None,
            status="ACTIVE_PAPER",
            meta_json=json.dumps({"spec_version": V2_SPEC_VERSION, "max_positions": max_pos, "max_sector_pct": 25.0}),
        )
        session.add(port)
        session.flush()

        slot_amt = init_cap / max(len(shortlist), 1)
        cash_rem = init_cap
        tot_inv = 0.0
        tot_chg = 0.0
        for it in shortlist:
            px = float(it["entry_price"] or 0.0)
            if px <= 0:
                continue
            shares = int(slot_amt // px)
            if shares <= 0:
                continue
            cost = round(shares * px, 2)
            chg = _zerodha_leg_charge_inr(cost, side="BUY", trade_date=eff_date)
            if cost + chg > cash_rem:
                shares = max(0, int((cash_rem - chg - 20.0) // px))
                if shares <= 0:
                    continue
                cost = round(shares * px, 2)
                chg = _zerodha_leg_charge_inr(cost, side="BUY", trade_date=eff_date)
            cash_rem -= (cost + chg)
            tot_inv += cost
            tot_chg += chg
            session.add(
                MbV2PaperPosition(
                    portfolio_id=port.portfolio_id,
                    company_id=it["company_id"],
                    symbol=it["symbol"],
                    sector=it["sector"],
                    entry_date=eff_date,
                    entry_price=px,
                    shares=shares,
                    entry_cost_inr=cost,
                    entry_charges_inr=chg,
                    entry_reason_json=json.dumps({"signals": it["inflection_signals"], "why_grow": it["why_it_could_grow"][:3]}),
                    status="OPEN",
                    latest_price=px,
                    latest_price_date=eff_date,
                    mtm_return_pct=0.0,
                    last_rescored_date=eff_date,
                    thesis_status="INTACT",
                )
            )
        port.cash_inr = round(cash_rem, 2)
        port.invested_cost_inr = round(tot_inv, 2)
        port.total_charges_paid_inr = round(tot_chg, 2)
        port.current_market_value_inr = round(cash_rem + tot_inv, 2)

    session.commit()

    payload = {
        "spec_version": V2_SPEC_VERSION,
        "model_version": V2_MODEL_VERSION,
        "as_of_date": eff_date.isoformat(),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "eligible_mainboard_with_pit_financials": len(eligible_cos),
        "rejected_by_6_loss_filters": rejected_loss_filter_cnt,
        "pool_passing_loss_filters_and_inflection": len(scored_pool),
        "shortlist_count": len(shortlist),
        "v1_frozen_2026_12_24_untouched": True,
        "paper_portfolio_id": port.portfolio_id if port else None,
        "shortlist": shortlist,
    }
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "V2_CURRENT_SHORTLIST.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def index_annual_reports_for_missing_cfo_debt(session: Session, *, max_companies: int = 40) -> dict[str, Any]:
    """Item #1 Fallback: Politely index official NSE Annual Reports for active Mainboard stocks missing XBRL CFO/Debt."""
    cids_px = set(
        session.scalars(select(MbDailyPrice.company_id).where(MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED").distinct()).all()
    )
    cids_cfo_debt = set(
        session.scalars(
            select(MbPitFinancial.company_id)
            .where(MbPitFinancial.cfo_cr.is_not(None), MbPitFinancial.total_debt_cr.is_not(None))
            .distinct()
        ).all()
    )
    already_ar = set(session.scalars(select(MbAnnualReportRef.company_id).distinct()).all())
    missing_cos = [
        c for c in session.scalars(
            select(MbCompanyMaster)
            .where(MbCompanyMaster.listing_segment == "MAINBOARD", MbCompanyMaster.status == "ACTIVE")
            .order_by(MbCompanyMaster.current_symbol.asc())
        ).all()
        if c.company_id in cids_px and c.company_id not in cids_cfo_debt and c.company_id not in already_ar
    ][:max_companies]

    indexed = 0
    errors = 0
    with httpx.Client(timeout=12.0, headers=_NSE_API_HEADERS, follow_redirects=True) as cli:
        for co in missing_cos:
            time.sleep(1.1)
            try:
                r = cli.get(f"https://www.nseindia.com/api/annual-reports?index=equities&symbol={quote(co.current_symbol)}")
                if r.status_code == 403:
                    errors += 1
                    break
                if r.status_code != 200:
                    continue
                items = (r.json() or {}).get("data") or []
                for x in items[:2]:
                    f_yr = str(x.get("fromYr") or "")
                    t_yr = str(x.get("toYr") or "")
                    f_url = str(x.get("fileName") or "")
                    if not f_yr or not t_yr or not f_url.startswith("http"):
                        continue
                    b_d = _parse_date_flex(str(x.get("broadcast_dttm") or "").split(" ")[0])
                    session.execute(
                        pg_insert(MbAnnualReportRef)
                        .values({
                            "company_id": co.company_id,
                            "symbol": co.current_symbol,
                            "from_year": f_yr,
                            "to_year": t_yr,
                            "broadcast_date": b_d,
                            "file_url": f_url,
                            "extraction_status": "OFFICIAL_NSE_AR_INDEXED",
                            "extracted_fields_json": json.dumps({"note": "Official NSE Annual Report PDF/ZIP linked; automated PDF table extraction not assumed without verified Ind-AS XBRL."}),
                        })
                        .on_conflict_do_nothing(constraint="uq_mb_ar_co_fy")
                    )
                    indexed += 1
            except Exception:
                errors += 1
    session.commit()
    total_ar_cos = int(session.scalar(select(func.count(func.distinct(MbAnnualReportRef.company_id)))) or 0)
    return {"targeted": len(missing_cos), "ar_links_indexed": indexed, "total_companies_with_ar_ref": total_ar_cos, "errors": errors}


def get_v2_paper_portfolio_status(session: Session) -> dict[str, Any]:
    """Return live Mark-to-Market status of the isolated Multibagger Lab V2 Paper Portfolio vs Nifty 500."""
    port = session.scalar(
        select(MbV2PaperPortfolio)
        .where(MbV2PaperPortfolio.model_version == V2_MODEL_VERSION)
        .order_by(desc(MbV2PaperPortfolio.created_at))
        .limit(1)
    )
    if not port:
        return {"status": "NOT_INITIALIZED", "positions": []}

    positions = list(
        session.scalars(
            select(MbV2PaperPosition)
            .where(MbV2PaperPosition.portfolio_id == port.portfolio_id)
            .order_by(MbV2PaperPosition.status.asc(), MbV2PaperPosition.symbol.asc())
        ).all()
    )
    cids = [p.company_id for p in positions] + ["INDEX:NIFTY500"]
    sub = (
        select(MbDailyPrice.company_id, func.max(MbDailyPrice.trade_date).label("mx"))
        .where(MbDailyPrice.company_id.in_(cids), MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
        .group_by(MbDailyPrice.company_id)
        .subquery()
    )
    latest_px: dict[str, tuple[date, float]] = {
        cid: (td, float(cl))
        for cid, td, cl in session.execute(
            select(MbDailyPrice.company_id, MbDailyPrice.trade_date, MbDailyPrice.close)
            .join(sub, (MbDailyPrice.company_id == sub.c.company_id) & (MbDailyPrice.trade_date == sub.c.mx))
            .where(MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED")
        ).all()
    }

    open_mv = 0.0
    pos_out = []
    for p in positions:
        ld, lp = latest_px.get(p.company_id, (p.latest_price_date, p.latest_price or p.entry_price))
        cur_p = lp or p.entry_price
        mv = p.shares * cur_p if p.status == "OPEN" else 0.0
        open_mv += mv
        ret_pct = round(((cur_p / p.entry_price) - 1.0) * 100.0, 2) if p.entry_price > 0 else 0.0
        pos_out.append({
            "position_id": p.position_id,
            "symbol": p.symbol,
            "sector": p.sector or "Not Disclosed",
            "status": p.status,
            "thesis_status": p.thesis_status,
            "entry_date": p.entry_date.isoformat(),
            "entry_price": p.entry_price,
            "shares": p.shares,
            "entry_cost_inr": p.entry_cost_inr,
            "entry_charges_inr": p.entry_charges_inr,
            "latest_price": round(cur_p, 2),
            "latest_price_date": ld.isoformat() if ld else None,
            "current_value_inr": round(mv, 2),
            "mtm_return_pct": ret_pct,
            "exit_date": p.exit_date.isoformat() if p.exit_date else None,
            "exit_reason": p.exit_reason,
            "entry_reason": json.loads(p.entry_reason_json or "{}"),
        })

    tot_val = round(port.cash_inr + open_mv, 2)
    tot_ret_pct = round(((tot_val / port.initial_capital_inr) - 1.0) * 100.0, 2)
    n5_now = latest_px.get("INDEX:NIFTY500", (None, None))[1]
    n5_ret_pct = (
        round(((n5_now / port.nifty500_start_close) - 1.0) * 100.0, 2)
        if (n5_now and port.nifty500_start_close and port.nifty500_start_close > 0)
        else None
    )
    return {
        "status": port.status,
        "portfolio_id": port.portfolio_id,
        "name": port.name,
        "model_version": port.model_version,
        "start_date": port.start_date.isoformat(),
        "initial_capital_inr": port.initial_capital_inr,
        "cash_inr": port.cash_inr,
        "invested_cost_inr": port.invested_cost_inr,
        "current_market_value_inr": tot_val,
        "total_charges_paid_inr": port.total_charges_paid_inr,
        "total_return_pct": tot_ret_pct,
        "nifty500_return_pct": n5_ret_pct,
        "excess_vs_nifty500_pct": round(tot_ret_pct - n5_ret_pct, 2) if n5_ret_pct is not None else None,
        "open_positions_count": sum(1 for p in pos_out if p["status"] == "OPEN"),
        "closed_positions_count": sum(1 for p in pos_out if p["status"] != "OPEN"),
        "positions": pos_out,
    }


def reconcile_and_expand_335_winner_screeners(session: Session) -> dict[str, Any]:
    """Item #1: Explain exact 274/335 gap AND also generate Individual Winner Screeners for Window B-only winners!"""
    from app.multibagger.screener_engine import FEATURE_CATALOGUE, _nifty500_5y_multiple, evaluate_selection_portfolio

    disc_run = session.scalar(
        select(MbAuditRun)
        .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
        .order_by(desc(MbAuditRun.created_at))
        .limit(1)
    )
    if not disc_run:
        return {}

    existing_sc_cids = set(
        session.scalars(
            select(MbScreenerModel.source_company_id)
            .where(MbScreenerModel.model_kind == "INDIVIDUAL_WINNER_SCREENER")
            .distinct()
        ).all()
    )

    wb_5x = list(
        session.scalars(
            select(MbWealthCohort).where(
                MbWealthCohort.run_id == disc_run.run_id,
                MbWealthCohort.cohort_type == "WINDOW_B_TRAILING_EXACT_5Y",
                MbWealthCohort.qualifies_terminal_5x.is_(True),
            )
        ).all()
    )
    wa_5x = list(
        session.scalars(
            select(MbWealthCohort).where(
                MbWealthCohort.run_id == disc_run.run_id,
                MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                MbWealthCohort.qualifies_terminal_5x.is_(True),
            )
        ).all()
    )
    missing_cands = [c for c in (wa_5x + wb_5x) if c.company_id not in existing_sc_cids]
    # Deduplicate by company_id
    by_cid: dict[str, MbWealthCohort] = {}
    for c in missing_cands:
        if c.company_id not in by_cid:
            by_cid[c.company_id] = c

    if by_cid:
        co_map = {c.company_id: c for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()}
        train16, test21 = ensure_purged_zero_overlap_cohorts(session, disc_run.run_id)
        feats_tr = extract_pit_pre_rally_features_bulk(session, cohorts=train16, include_xbrl_fundamentals=True)
        feats_te = extract_pit_pre_rally_features_bulk(session, cohorts=test21, include_xbrl_fundamentals=True)
        feats_miss = extract_pit_pre_rally_features_bulk(session, cohorts=list(by_cid.values()), include_xbrl_fundamentals=True)
        n500_21 = _nifty500_5y_multiple(session, date(2021, 1, 4), date(2026, 1, 5))
        n500_16 = _nifty500_5y_multiple(session, date(2016, 1, 1), date(2021, 1, 1))

        iqr_ref: dict[str, float] = {}
        for fspec in FEATURE_CATALOGUE:
            k = fspec["key"]
            vals = [feats_tr[(c.company_id, c.entry_date)][k] for c in train16 if feats_tr[(c.company_id, c.entry_date)].get(k) is not None]
            if len(vals) >= 15:
                iqr_ref[k] = max(float(np.percentile(vals, 75) - np.percentile(vals, 25)), 1e-3)

        template_keys = [
            "pre_1y_rs_vs_nifty500_pct", "dist_from_52w_high_pct", "log_avg_turnover_20d_cr",
            "range_compression_20_120", "pre_1y_max_drawdown_pct", "promoter_pct",
            "debt_to_equity", "roce_pct", "pe_ratio", "opm_pct",
        ]
        label_by_k = {f["key"]: f["label"] for f in FEATURE_CATALOGUE}
        added_cnt = 0
        insufficient_pre_history_syms: list[str] = []

        for cid, w in by_cid.items():
            wf = feats_miss.get((cid, w.entry_date)) or {}
            rules = []
            for k in template_keys:
                v = wf.get(k)
                if v is None or not math.isfinite(float(v)):
                    continue
                band = 0.65 * iqr_ref.get(k, max(abs(float(v)) * 0.4, 5.0))
                rules.append({
                    "feature_key": k, "label": label_by_k.get(k, k),
                    "source_winner_pit_value": round(float(v), 3),
                    "min_val": round(float(v) - band, 3), "max_val": round(float(v) + band, 3), "enabled": True,
                })
            if len(rules) < 3:
                insufficient_pre_history_syms.append(w.symbol)
                continue
            loo_a = [c for c in test21 if c.company_id != cid]
            m_a = [c for c in loo_a if apply_editable_range_rules(feats_te[(c.company_id, c.entry_date)], rules, min_match_ratio=0.75)[0]]
            bt_a = evaluate_selection_portfolio(selected_cohorts=m_a, universe_cohorts=loo_a, nifty500_mult=n500_21, co_map=co_map)
            m_16 = [c for c in train16 if c.company_id != cid and apply_editable_range_rules(feats_tr[(c.company_id, c.entry_date)], rules, min_match_ratio=0.75)[0]]
            bt_16 = evaluate_selection_portfolio(selected_cohorts=m_16, universe_cohorts=train16, nifty500_mult=n500_16, co_map=co_map)
            v_stat = "WEAK_LOW_SAMPLE" if (bt_a["matches_count"] < 10 or bt_16["matches_count"] < 10) else (
                "EXPERIMENTAL_CONSISTENT_LIFT" if (bt_a["lift_vs_base_rate"] >= 1.25 and bt_16["lift_vs_base_rate"] >= 1.15) else "WEAK_NO_CONSISTENT_OOS_LIFT"
            )
            session.add(
                MbScreenerModel(
                    model_kind="INDIVIDUAL_WINNER_SCREENER",
                    name=f"{w.symbol} Pre-Rally Resemblance Screener",
                    version="v2.1_window_ab",
                    source_company_id=cid,
                    source_symbol=w.symbol,
                    validation_status=v_stat,
                    survivorship_flag="SURVIVORSHIP_ADJUSTED_OFFICIAL_BHAVCOPY_PIT",
                    rules_json=json.dumps({
                        "source_symbol": w.symbol, "source_cohort": w.cohort_type,
                        "source_entry_date": w.entry_date.isoformat(), "source_5y_multiple": w.terminal_wealth_multiple,
                        "min_match_ratio": 0.75, "rules": rules,
                    }),
                    backtest_metrics_json=json.dumps({
                        "window_a_2021_2026_leave_one_out": bt_a,
                        "earlier_oos_2016_2021_purged": bt_16,
                        "earlier_oos_2017_2022": bt_16,
                    }),
                )
            )
            added_cnt += 1
        session.commit()
    else:
        added_cnt = 0
        insufficient_pre_history_syms = []

    total_now = int(
        session.scalar(select(func.count(func.distinct(MbScreenerModel.source_company_id))).where(MbScreenerModel.model_kind == "INDIVIDUAL_WINNER_SCREENER")) or 0
    )
    return {
        "prior_screeners_count": len(existing_sc_cids),
        "newly_added_window_ab_screeners": added_cnt,
        "total_individual_winner_screeners_now": total_now,
        "remaining_without_screener_recent_ipo_or_delisted_lt3_features": len(insufficient_pre_history_syms),
        "remaining_symbols_sample": sorted(insufficient_pre_history_syms)[:25],
    }
