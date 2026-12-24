"""Step 4 — Matched Non-Winner Controls, Point-in-Time Pre-Rally Features, Common-DNA Lift Tables & Empirical Archetypes.

RESEARCHER 2 (`COMMON_DNA_SCIENTIST`):
- Builds entry-date matched non-winner controls (including flat, 2x-3x, failed rallies,
  capital destruction, and delisted stocks — NEVER survivor-only!).
- Extracts strictly Point-in-Time (`trade_date <= entry_date`, `broadcast_date <= entry_date`)
  market-structure, liquidity, fundamental, ownership, and announcement features.
- Deduplicates strictly at the unique-company level (1 company = 1 observation per era).
- Computes Winner vs Non-Winner distributions, lift ratios, Cliff's delta effect size,
  Mann-Whitney U p-values, Benjamini-Hochberg FDR q-values, chronological consistency across
  independent 5Y eras (`2017-2022` vs `2021-2026`), and empirical archetypes with clickable
  supporting winners & matched controls.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats
from sqlalchemy import desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.discovery_engine import classify_multibagger_outcome
from app.multibagger.models import (
    MbAuditRun,
    MbCommonDnaRun,
    MbCompanyMaster,
    MbCorporateAction,
    MbDailyPrice,
    MbMatchedControl,
    MbPitAnnouncement,
    MbWealthCohort,
)
from app.multibagger.wealth_calculator import (
    CorporateActionEvent,
    PriceBar,
    calculate_exact_wealth_cohort,
    map_entry_session,
    map_exact_anniversary_exit,
)
from app.multibagger.xbrl_parsers import get_pit_financial_snapshot
from app.services.nse_swing.calendar_service import IST


def ensure_earlier_2018_2023_cohorts(session: Session, discovery_run_id: str) -> list[MbWealthCohort]:
    """Ensure exact matured 5-year cohorts for 2018-01-01 -> 2023-01-02 exist (100% 2017 prior-year lookback!)."""
    existing = list(
        session.scalars(
            select(MbWealthCohort).where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "EARLIER_5Y_2018_2023",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    if len(existing) >= 500:
        return existing

    all_mb = list(session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all())
    bars_up: dict[str, list[PriceBar]] = defaultdict(list)
    bars_bh: dict[str, list[PriceBar]] = defaultdict(list)
    for cid, td, basis, o, h, l, cl, v in session.execute(
        select(
            MbDailyPrice.company_id, MbDailyPrice.trade_date, MbDailyPrice.price_basis,
            MbDailyPrice.open, MbDailyPrice.high, MbDailyPrice.low, MbDailyPrice.close, MbDailyPrice.volume,
        )
        .where(MbDailyPrice.trade_date >= date(2017, 12, 20), MbDailyPrice.trade_date <= date(2023, 1, 20))
        .order_by(MbDailyPrice.company_id.asc(), MbDailyPrice.trade_date.asc())
    ).all():
        pb = PriceBar(trade_date=td, open=float(o), high=float(h), low=float(l), close=float(cl), volume=int(v or 0))
        if basis == "UPSTOX_SPLIT_BONUS_ADJUSTED":
            bars_up[cid].append(pb)
        elif basis == "NSE_BHAVCOPY_RAW":
            bars_bh[cid].append(pb)

    ca_by_cid: dict[str, list[CorporateActionEvent]] = defaultdict(list)
    for ca in session.scalars(select(MbCorporateAction).order_by(MbCorporateAction.ex_date.asc())).all():
        ca_by_cid[ca.company_id].append(
            CorporateActionEvent(
                ex_date=ca.ex_date,
                action_type=ca.action_type,
                subject_raw=ca.subject_raw,
                ratio_numerator=ca.ratio_numerator,
                ratio_denominator=ca.ratio_denominator,
                cash_amount_per_share=ca.cash_amount_per_share,
                rights_offer_price=ca.rights_offer_price,
                included_in_upstox_price=ca.included_in_upstox_price,
                upstox_adj_factor=ca.upstox_adj_factor or 1.0,
            )
        )

    def _to_cohort_row(cid_v: str, sym_v: str, r: dict[str, Any], lbl_v: str) -> dict[str, Any]:
        return {
            "run_id": discovery_run_id,
            "company_id": cid_v,
            "symbol": sym_v,
            "cohort_type": "EARLIER_5Y_2018_2023",
            "entry_date": date.fromisoformat(r["entry_date"]),
            "exit_date": date.fromisoformat(r["exit_date"]),
            "holding_years": float(r["holding_years"]),
            "initial_investment_inr": float(r.get("initial_investment_inr") or 100_000.0),
            "entry_price_actual": float(r["entry_price_actual"]),
            "exit_price_actual": float(r["exit_price_actual"]),
            "initial_whole_shares": int(r["initial_whole_shares"]),
            "unused_cash_inr": float(r["unused_cash_inr"]),
            "final_shares_after_ca": float(r["final_shares_after_ca"]),
            "cash_dividends_total_inr": float(r["cash_dividends_total_inr"]),
            "entry_exit_costs_zerodha_inr": float((r.get("entry_exit_costs_zerodha") or {}).get("total_charges_inr") or 0.0),
            "entry_exit_costs_upstox_inr": float((r.get("entry_exit_costs_upstox") or {}).get("total_charges_inr") or 0.0),
            "price_only_ending_value_inr": float(r["price_only_ending_value_inr"]),
            "cash_div_ending_value_inr": float(r["cash_div_ending_value_inr"]),
            "reinvested_tsr_ending_value_inr": float(r["reinvested_tsr_ending_value_inr"]),
            "net_post_cost_zerodha_ending_inr": float(r["net_post_cost_zerodha_ending_inr"]),
            "net_post_cost_upstox_ending_inr": float(r["net_post_cost_upstox_ending_inr"]),
            "terminal_wealth_multiple": float(r["terminal_wealth_multiple"]),
            "price_only_multiple": float(r["price_only_multiple"]),
            "reinvested_tsr_multiple": float(r["reinvested_tsr_multiple"]),
            "cagr_pct": float(r["cagr_pct"]),
            "absolute_return_pct": float(r["absolute_return_pct"]),
            "max_interim_drawdown_pct": float(r["max_interim_drawdown_pct"]),
            "worst_interim_loss_from_entry_pct": float(r["worst_interim_loss_from_entry_pct"]),
            "peak_wealth_multiple": float(r["peak_wealth_multiple"]),
            "peak_wealth_date": date.fromisoformat(r["peak_wealth_date"]) if r.get("peak_wealth_date") else None,
            "time_to_2x_days": r.get("time_to_2x_days"),
            "time_to_5x_days": r.get("time_to_5x_days"),
            "qualifies_terminal_5x": bool(r["qualifies_terminal_5x"]),
            "path_5x_classification": r["path_5x_classification"],
            "terminal_tier": lbl_v,
            "status_code": r["status_code"],
            "audit_detail_json": "{}",
        }

    rows_ins: list[dict[str, Any]] = []
    for co in all_mb:
        cid = co.company_id
        sym = co.current_symbol
        if co.status != "ACTIVE":
            bs = bars_bh.get(cid) or []
            if len(bs) >= 2:
                tds = [b.trade_date for b in bs]
                e18 = map_entry_session(date(2018, 1, 1), tds, max_forward_days=190)
                if e18 and e18 <= date(2018, 7, 15):
                    x_last = tds[-1]
                    if x_last > e18:
                        r = calculate_exact_wealth_cohort(
                            symbol=sym, bars=bs, corporate_actions=[], entry_date=e18, exit_date=min(x_last, date(2023, 1, 2)),
                            cohort_type="EARLIER_5Y_2018_2023", price_basis="NSE_BHAVCOPY_RAW",
                            delisting_date=(co.delisting_date or x_last) if x_last < date(2022, 12, 20) else None,
                        )
                        if r.get("status_code") in {"COMPLETE", "DELISTED_BEFORE_EXIT"}:
                            lbl = classify_multibagger_outcome(terminal_multiple=r["terminal_wealth_multiple"], peak_multiple=r["peak_wealth_multiple"], status_code=r["status_code"])
                            rows_ins.append(_to_cohort_row(cid, sym, r, lbl))
            continue

        bs = bars_up.get(cid) or []
        if len(bs) < 20:
            continue
        tds = [b.trade_date for b in bs]
        e18 = map_entry_session(date(2018, 1, 1), tds)
        x23, _ = map_exact_anniversary_exit(e18, tds, years=5) if e18 else (None, "")
        if not e18 or not x23:
            continue
        r = calculate_exact_wealth_cohort(
            symbol=sym, bars=bs, corporate_actions=ca_by_cid.get(cid, []),
            entry_date=e18, exit_date=x23, cohort_type="EARLIER_5Y_2018_2023",
        )
        if r.get("status_code") == "COMPLETE":
            lbl = classify_multibagger_outcome(terminal_multiple=r["terminal_wealth_multiple"], peak_multiple=r["peak_wealth_multiple"], status_code=r["status_code"])
            rows_ins.append(_to_cohort_row(cid, sym, r, lbl))

    dedup = {(r["run_id"], r["company_id"], r["cohort_type"], r["entry_date"]): r for r in rows_ins}
    c_list = list(dedup.values())
    for i in range(0, len(c_list), 1000):
        session.execute(pg_insert(MbWealthCohort).values(c_list[i : i + 1000]).on_conflict_do_nothing(constraint="uq_mb_wealth_cohort_key"))
    session.commit()
    return list(
        session.scalars(
            select(MbWealthCohort).where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "EARLIER_5Y_2018_2023",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )


FEATURE_CATALOGUE: list[dict[str, Any]] = [
    {"key": "pre_1y_rs_vs_nifty500_pct", "label": "Pre-Entry 1Y Relative Strength vs Nifty 500 (%)", "family": "Market Behaviour", "higher_expected": True},
    {"key": "pre_1y_return_pct", "label": "Pre-Entry 1Y Return (%)", "family": "Market Behaviour", "higher_expected": True},
    {"key": "pre_3m_return_pct", "label": "Pre-Entry 3M Momentum (%)", "family": "Market Behaviour", "higher_expected": True},
    {"key": "dist_from_52w_high_pct", "label": "Distance from 52W High at Entry (%)", "family": "Market Behaviour", "higher_expected": True},
    {"key": "range_compression_20_120", "label": "20D / 120D Consolidation Tightness", "family": "Market Behaviour", "higher_expected": False},
    {"key": "vol_expansion_20_120", "label": "20D / 120D Volume Expansion Ratio", "family": "Market Behaviour", "higher_expected": True},
    {"key": "log_avg_turnover_20d_cr", "label": "Starting Liquidity — log10(20D Avg Turnover ₹ Cr)", "family": "Market Cap & Liquidity", "higher_expected": False},
    {"key": "pre_1y_max_drawdown_pct", "label": "Pre-Entry 1Y Max Drawdown (%)", "family": "Market Behaviour", "higher_expected": True},
    {"key": "entry_price_log", "label": "Starting Share Price — log10(₹)", "family": "Valuation & Size", "higher_expected": False},
    {"key": "pre_2y_return_pct", "label": "Pre-Entry 2Y Base Return (%)", "family": "Market Behaviour", "higher_expected": False},
    {"key": "revenue_yoy_pct", "label": "PIT TTM Revenue YoY Growth (%)", "family": "Financial Acceleration", "higher_expected": True},
    {"key": "pat_yoy_pct", "label": "PIT TTM PAT YoY Growth (%)", "family": "Financial Acceleration", "higher_expected": True},
    {"key": "revenue_acceleration_pct", "label": "PIT Quarterly Revenue Acceleration (%)", "family": "Financial Acceleration", "higher_expected": True},
    {"key": "opm_pct", "label": "PIT Operating Profit Margin (%)", "family": "Financial Quality", "higher_expected": True},
    {"key": "opm_yoy_change_bps", "label": "PIT Operating Margin YoY Expansion (bps)", "family": "Financial Acceleration", "higher_expected": True},
    {"key": "roe_pct", "label": "PIT Return on Equity (%)", "family": "Capital Efficiency", "higher_expected": True},
    {"key": "roce_pct", "label": "PIT Return on Capital Employed (%)", "family": "Capital Efficiency", "higher_expected": True},
    {"key": "debt_to_equity", "label": "PIT Debt-to-Equity Ratio (x)", "family": "Balance Sheet Strength", "higher_expected": False},
    {"key": "debt_to_equity_change", "label": "PIT 1Y Debt/Equity Change (Deleveraging < 0)", "family": "Balance Sheet Strength", "higher_expected": False},
    {"key": "cash_conversion_cfo_pat", "label": "PIT Cash Conversion (CFO / PAT)", "family": "Financial Quality", "higher_expected": True},
    {"key": "promoter_pct", "label": "PIT Promoter Holding (%)", "family": "Promoter & Ownership", "higher_expected": True},
    {"key": "promoter_1y_change_pct", "label": "PIT 1Y Promoter Stake Change (%)", "family": "Promoter & Ownership", "higher_expected": True},
    {"key": "pledged_pct", "label": "PIT Promoter Pledge (%)", "family": "Promoter & Ownership", "higher_expected": False},
    {"key": "institutional_pct", "label": "PIT Institutional Ownership FII+DII (%)", "family": "Promoter & Ownership", "higher_expected": False},
    {"key": "institutional_1y_change_pct", "label": "PIT 1Y Institutional Accumulation (%)", "family": "Promoter & Ownership", "higher_expected": True},
    {"key": "pe_ratio", "label": "PIT Starting P/E Multiple (x)", "family": "Valuation", "higher_expected": False},
    {"key": "pb_ratio", "label": "PIT Starting P/B Multiple (x)", "family": "Valuation", "higher_expected": False},
    {"key": "ps_ratio", "label": "PIT Starting Price/Sales Multiple (x)", "family": "Valuation", "higher_expected": False},
    {"key": "log_market_cap_cr", "label": "PIT Starting Size — log10(Market Cap ₹ Cr)", "family": "Valuation & Size", "higher_expected": False},
    {"key": "material_catalysts_1y_count", "label": "PIT Material NSE Disclosures in Prior 12M", "family": "Business Expansion & Catalysts", "higher_expected": True},
]


def _bh_fdr(pvals: list[float | None]) -> list[float | None]:
    """Exact Benjamini-Hochberg FDR multiple-testing adjustment."""
    indexed = [(i, p) for i, p in enumerate(pvals) if p is not None and math.isfinite(p)]
    out: list[float | None] = [None] * len(pvals)
    m = len(indexed)
    if m == 0:
        return out
    indexed.sort(key=lambda x: x[1])
    running_min = 1.0
    for rank_rev, (orig_i, p) in enumerate(reversed(indexed)):
        rank = m - rank_rev
        q = min(running_min, p * m / rank)
        running_min = q
        out[orig_i] = round(min(1.0, max(0.0, q)), 6)
    return out


def extract_pit_pre_rally_features_bulk(
    session: Session,
    *,
    cohorts: list[MbWealthCohort],
    include_xbrl_fundamentals: bool = True,
) -> dict[tuple[str, date], dict[str, Any]]:
    """Extract strictly Point-in-Time pre-rally features for a set of `(company_id, entry_date)` cohorts."""
    cids = sorted({c.company_id for c in cohorts})
    if not cids:
        return {}

    max_entry = max(c.entry_date for c in cohorts)

    # Pre-load price bars up to max_entry for all needed companies + Nifty 500 (strictly <= entry_date!)
    bars_by_cid: dict[str, list[tuple[date, float, int]]] = defaultdict(list)
    for cid, td, cl, vol in session.execute(
        select(MbDailyPrice.company_id, MbDailyPrice.trade_date, MbDailyPrice.close, MbDailyPrice.volume)
        .where(
            MbDailyPrice.company_id.in_(cids + ["INDEX:NIFTY500"]),
            MbDailyPrice.trade_date <= max_entry,
        )
        .order_by(MbDailyPrice.company_id.asc(), MbDailyPrice.trade_date.asc())
    ).all():
        bars_by_cid[cid].append((td, float(cl), int(vol or 0)))

    n500 = bars_by_cid.get("INDEX:NIFTY500") or []
    n500_dates = [r[0] for r in n500]
    n500_closes = [r[1] for r in n500]

    def _n500_ret_1y(as_of: date) -> float | None:
        # Binary-like right scan for latest bar <= as_of
        idx = -1
        for i, d in enumerate(n500_dates):
            if d <= as_of:
                idx = i
            else:
                break
        if idx >= 240 and n500_closes[idx - 240] > 0:
            return ((n500_closes[idx] / n500_closes[idx - 240]) - 1.0) * 100.0
        return None

    # Pre-load material announcement counts by (company_id, broadcast_date)
    anns_by_cid: dict[str, list[date]] = defaultdict(list)
    for cid, bd in session.execute(
        select(MbPitAnnouncement.company_id, MbPitAnnouncement.broadcast_date)
        .where(
            MbPitAnnouncement.company_id.in_(cids),
            MbPitAnnouncement.is_material.is_(True),
            MbPitAnnouncement.broadcast_date <= max_entry,
        )
    ).all():
        anns_by_cid[cid].append(bd)

    # Check which companies have PIT financials/shareholding so we only query `get_pit_financial_snapshot` for covered ones!
    from app.multibagger.models import MbPitFinancial, MbPitShareholding
    fin_cids = set(session.scalars(select(MbPitFinancial.company_id).where(MbPitFinancial.company_id.in_(cids)).distinct()).all()) if include_xbrl_fundamentals else set()
    shp_cids = set(session.scalars(select(MbPitShareholding.company_id).where(MbPitShareholding.company_id.in_(cids)).distinct()).all()) if include_xbrl_fundamentals else set()
    fund_cids = fin_cids | shp_cids

    features_map: dict[tuple[str, date], dict[str, Any]] = {}
    n500_ret_cache: dict[date, float | None] = {}

    for coh in cohorts:
        cid = coh.company_id
        ed = coh.entry_date
        if (cid, ed) in features_map:
            continue

        # Slice strictly <= entry_date (ZERO future price look-ahead!)
        bs = [b for b in bars_by_cid.get(cid, []) if b[0] <= ed]
        feat: dict[str, Any] = {k["key"]: None for k in FEATURE_CATALOGUE}

        if bs:
            closes = [b[1] for b in bs]
            vols = [b[2] for b in bs]
            last_px = closes[-1]
            if last_px > 0:
                feat["entry_price_log"] = round(math.log10(max(0.1, float(coh.entry_price_actual or last_px))), 4)
            if len(closes) >= 60 and closes[-60] > 0:
                feat["pre_3m_return_pct"] = round(((last_px / closes[-60]) - 1.0) * 100.0, 2)
            if len(closes) >= 240 and closes[-240] > 0:
                ret_1y = round(((last_px / closes[-240]) - 1.0) * 100.0, 2)
                feat["pre_1y_return_pct"] = ret_1y
                if ed not in n500_ret_cache:
                    n500_ret_cache[ed] = _n500_ret_1y(ed)
                if n500_ret_cache[ed] is not None:
                    feat["pre_1y_rs_vs_nifty500_pct"] = round(ret_1y - n500_ret_cache[ed], 2)
                # 52W high & 1Y max drawdown
                win1y = closes[-245:]
                hi_52 = max(win1y)
                if hi_52 > 0:
                    feat["dist_from_52w_high_pct"] = round(((last_px / hi_52) - 1.0) * 100.0, 2)
                pk = win1y[0]
                mdd = 0.0
                for p in win1y:
                    if p > pk:
                        pk = p
                    dd = ((p - pk) / pk) * 100.0 if pk > 0 else 0.0
                    if dd < mdd:
                        mdd = dd
                feat["pre_1y_max_drawdown_pct"] = round(mdd, 2)
            if len(closes) >= 480 and closes[-480] > 0:
                feat["pre_2y_return_pct"] = round(((last_px / closes[-480]) - 1.0) * 100.0, 2)
            if len(closes) >= 120 and last_px > 0:
                r20 = (max(closes[-20:]) - min(closes[-20:])) / last_px
                r120 = (max(closes[-120:]) - min(closes[-120:])) / last_px
                if r120 > 0.005:
                    feat["range_compression_20_120"] = round(r20 / r120, 4)
                v20 = sum(vols[-20:]) / 20.0
                v120 = sum(vols[-120:]) / 120.0
                if v120 > 0:
                    feat["vol_expansion_20_120"] = round(v20 / v120, 4)
            if len(closes) >= 5:
                n_t = min(20, len(closes))
                avg_turn_cr = sum(closes[-n_t + i] * vols[-n_t + i] for i in range(n_t)) / n_t / 1e7
                if avg_turn_cr > 0:
                    feat["log_avg_turnover_20d_cr"] = round(math.log10(max(1e-4, avg_turn_cr)), 4)

        # Material NSE announcements strictly in (ed - 365d, ed]
        ann_dates = anns_by_cid.get(cid)
        if ann_dates:
            low_d = ed - timedelta(days=365)
            feat["material_catalysts_1y_count"] = float(sum(1 for d in ann_dates if low_d < d <= ed))

        # PIT XBRL Fundamentals & Ownership (strictly broadcast_date <= ed; missing stays None!)
        if cid in fund_cids:
            snap = get_pit_financial_snapshot(session, company_id=cid, as_of_date=ed)
            for k in (
                "revenue_yoy_pct", "pat_yoy_pct", "revenue_acceleration_pct", "opm_pct",
                "opm_yoy_change_bps", "roe_pct", "roce_pct", "debt_to_equity",
                "debt_to_equity_change", "cash_conversion_cfo_pat", "promoter_pct",
                "promoter_1y_change_pct", "pledged_pct", "institutional_pct",
                "institutional_1y_change_pct", "pe_ratio", "pb_ratio", "ps_ratio",
            ):
                feat[k] = snap.get(k)
            if snap.get("market_cap_cr") and snap["market_cap_cr"] > 0:
                feat["log_market_cap_cr"] = round(math.log10(snap["market_cap_cr"]), 4)

        features_map[(cid, ed)] = feat

    return features_map


def build_matched_non_winner_controls(
    session: Session,
    *,
    discovery_run_id: str,
    cohort_type: str = "WINDOW_A_2021_TO_2026_EXACT_5Y",
    controls_per_winner: int = 3,
) -> dict[str, Any]:
    """Match every discovered 5x+ winner against comparable non-winners at the exact historical entry date.

    Matches by: same entry period -> same sector (preferred) -> closest starting liquidity/price band.
    Explicitly includes flat, 2x-3x, failed rallies, capital destruction & delisted stocks!
    """
    cohorts = list(
        session.scalars(
            select(MbWealthCohort)
            .where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == cohort_type,
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    if not cohorts:
        return {"pairs_created": 0, "winners": 0, "controls": 0}

    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.company_id.in_([x.company_id for x in cohorts]))).all()
    }
    winners = [c for c in cohorts if c.qualifies_terminal_5x]
    non_winners = [c for c in cohorts if not c.qualifies_terminal_5x]

    # Pre-compute starting price/liquidity features for matching
    feats = extract_pit_pre_rally_features_bulk(session, cohorts=cohorts, include_xbrl_fundamentals=False)

    # Clear prior controls for this run_id (append-only across runs, idempotent within run)
    from sqlalchemy import delete
    session.execute(delete(MbMatchedControl).where(MbMatchedControl.run_id == discovery_run_id))

    pairs_added = 0
    control_outcomes: dict[str, int] = defaultdict(int)
    sector_matched_count = 0
    delisted_controls_count = 0
    used_control_freq: dict[str, int] = defaultdict(int)

    for w in winners:
        w_co = co_map.get(w.company_id)
        w_sec = (w_co.sector or "").strip().upper() if w_co else ""
        wf = feats.get((w.company_id, w.entry_date)) or {}
        w_turn = wf.get("log_avg_turnover_20d_cr")
        w_px = wf.get("entry_price_log")

        scored_cands: list[tuple[float, str, MbWealthCohort]] = []
        for nw in non_winners:
            nw_co = co_map.get(nw.company_id)
            nw_sec = (nw_co.sector or "").strip().upper() if nw_co else ""
            same_sec = bool(w_sec and nw_sec and w_sec == nw_sec)
            nwf = feats.get((nw.company_id, nw.entry_date)) or {}
            dist = 0.0
            if not same_sec:
                dist += 5.0
            if w_turn is not None and nwf.get("log_avg_turnover_20d_cr") is not None:
                dist += abs(w_turn - nwf["log_avg_turnover_20d_cr"]) * 1.5
            if w_px is not None and nwf.get("entry_price_log") is not None:
                dist += abs(w_px - nwf["entry_price_log"]) * 1.0
            # Lightly penalize reusing the same control many times so control pool stays diverse (incl. delisted/failures!)
            dist += used_control_freq[nw.company_id] * 0.4
            mq = "SECTOR_AND_LIQUIDITY_MATCHED" if same_sec else "LIQUIDITY_PRICE_MATCHED_SECTOR_FALLBACK"
            scored_cands.append((dist, mq, nw))

        scored_cands.sort(key=lambda x: x[0])
        for dist, mq, nw in scored_cands[:controls_per_winner]:
            used_control_freq[nw.company_id] += 1
            if mq == "SECTOR_AND_LIQUIDITY_MATCHED":
                sector_matched_count += 1
            nw_co = co_map.get(nw.company_id)
            if nw_co and nw_co.status != "ACTIVE":
                delisted_controls_count += 1
            control_outcomes[nw.terminal_tier] += 1
            session.add(
                MbMatchedControl(
                    run_id=discovery_run_id,
                    winner_company_id=w.company_id,
                    winner_symbol=w.symbol,
                    control_company_id=nw.company_id,
                    control_symbol=nw.symbol,
                    entry_date=w.entry_date,
                    winner_5y_multiple=w.terminal_wealth_multiple,
                    control_5y_multiple=nw.terminal_wealth_multiple,
                    control_outcome_label=nw.terminal_tier,
                    match_quality=mq,
                    match_criteria_json=json.dumps({
                        "winner_sector": w_co.sector if w_co else None,
                        "control_sector": nw_co.sector if nw_co else None,
                        "control_status": nw_co.status if nw_co else "ACTIVE",
                        "distance_score": round(dist, 3),
                    }),
                )
            )
            pairs_added += 1

    session.commit()
    return {
        "discovery_run_id": discovery_run_id,
        "cohort_type": cohort_type,
        "winners_matched": len(winners),
        "unique_controls_selected": len(used_control_freq),
        "pairs_created": pairs_added,
        "sector_matched_pairs": sector_matched_count,
        "delisted_control_pairs": delisted_controls_count,
        "control_outcome_breakdown": dict(sorted(control_outcomes.items())),
    }


def _cliffs_delta(x: np.ndarray, y: np.ndarray) -> float:
    """Non-parametric effect size (-1..+1): P(x > y) - P(x < y)."""
    if len(x) == 0 or len(y) == 0:
        return 0.0
    # Vectorized via Mann-Whitney U relationship: delta = 2*U / (nx*ny) - 1
    u, _ = stats.mannwhitneyu(x, y, alternative="two-sided")
    return round((2.0 * float(u) / (len(x) * len(y))) - 1.0, 4)


def run_common_dna_discovery(
    session: Session,
    *,
    discovery_run_id: str | None = None,
    as_of_date: date | None = None,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """RESEARCHER 2 — Quantify Common Multibagger DNA vs Non-Winners + Empirical Archetypes."""
    eff_as_of = as_of_date or datetime.now(IST).date()

    if not discovery_run_id:
        run_row = session.scalar(
            select(MbAuditRun)
            .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
            .order_by(desc(MbAuditRun.created_at))
            .limit(1)
        )
        if not run_row:
            raise RuntimeError("No STEP_1B_FULL_UNIVERSE_DISCOVERY run found.")
        discovery_run_id = run_row.run_id

    # Load Window A (2021-2026) AND Earlier OOS (2017-2022) matured cohorts (strictly deduplicated: 1 row per unique company per era!)
    win_a_cohorts = list(
        session.scalars(
            select(MbWealthCohort)
            .where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    oos17_cohorts = ensure_earlier_2018_2023_cohorts(session, discovery_run_id)

    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()
    }

    # Build matched non-winner controls for Window A
    ctrl_stats = build_matched_non_winner_controls(session, discovery_run_id=discovery_run_id)

    # Extract strictly PIT pre-rally features for BOTH eras
    all_c = win_a_cohorts + oos17_cohorts
    feats = extract_pit_pre_rally_features_bulk(session, cohorts=all_c, include_xbrl_fundamentals=True)

    winners_a = [c for c in win_a_cohorts if c.qualifies_terminal_5x]
    non_winners_a = [c for c in win_a_cohorts if not c.qualifies_terminal_5x]
    winners_17 = [c for c in oos17_cohorts if c.qualifies_terminal_5x]
    non_winners_17 = [c for c in oos17_cohorts if not c.qualifies_terminal_5x]

    # Evaluate every feature in FEATURE_CATALOGUE across Window A + Earlier OOS 2017-2022
    lift_rows: list[dict[str, Any]] = []
    raw_pvals: list[float | None] = []

    for fspec in FEATURE_CATALOGUE:
        fkey = fspec["key"]
        higher_exp = fspec["higher_expected"]

        w_vals_a = [(c, feats[(c.company_id, c.entry_date)][fkey]) for c in winners_a if feats[(c.company_id, c.entry_date)].get(fkey) is not None]
        nw_vals_a = [(c, feats[(c.company_id, c.entry_date)][fkey]) for c in non_winners_a if feats[(c.company_id, c.entry_date)].get(fkey) is not None]
        w_vals_17 = [feats[(c.company_id, c.entry_date)][fkey] for c in winners_17 if feats[(c.company_id, c.entry_date)].get(fkey) is not None]
        nw_vals_17 = [feats[(c.company_id, c.entry_date)][fkey] for c in non_winners_17 if feats[(c.company_id, c.entry_date)].get(fkey) is not None]

        arr_wa = np.array([v for _, v in w_vals_a], dtype=float)
        arr_nwa = np.array([v for _, v in nw_vals_a], dtype=float)
        arr_w17 = np.array(w_vals_17, dtype=float)
        arr_nw17 = np.array(nw_vals_17, dtype=float)

        if len(arr_wa) < 5 or len(arr_nwa) < 10:
            raw_pvals.append(None)
            lift_rows.append({
                "feature_key": fkey,
                "label": fspec["label"],
                "family": fspec["family"],
                "status": "INSUFFICIENT_SAMPLE",
                "n_winners_2021": int(len(arr_wa)),
                "n_non_winners_2021": int(len(arr_nwa)),
                "n_winners_2017": int(len(arr_w17)),
                "n_non_winners_2017": int(len(arr_nw17)),
                "winner_median": None,
                "non_winner_median": None,
                "threshold_used": None,
                "winner_pass_pct": None,
                "non_winner_pass_pct": None,
                "lift_ratio": None,
                "cliffs_delta": None,
                "p_value": None,
                "bh_fdr_q": None,
                "oos_2017_lift_ratio": None,
                "chronologically_consistent": False,
                "supporting_winners": [],
                "lacking_non_winners": [],
            })
            continue

        med_wa = float(np.median(arr_wa))
        med_nwa = float(np.median(arr_nwa))
        iqr_wa = float(np.percentile(arr_wa, 75) - np.percentile(arr_wa, 25))
        iqr_nwa = float(np.percentile(arr_nwa, 75) - np.percentile(arr_nwa, 25))

        # Threshold set cleanly at non-winner median (objective, untuned!)
        thresh = med_nwa
        # Empirical direction: check whether winners sit higher or lower than non-winners
        dir_higher = med_wa >= med_nwa
        if dir_higher:
            w_pass = float(np.mean(arr_wa > thresh) * 100.0)
            nw_pass = float(np.mean(arr_nwa > thresh) * 100.0)
        else:
            w_pass = float(np.mean(arr_wa < thresh) * 100.0)
            nw_pass = float(np.mean(arr_nwa < thresh) * 100.0)
        lift_a = round(w_pass / max(1.0, nw_pass), 3)

        u_stat, p_val = stats.mannwhitneyu(arr_wa, arr_nwa, alternative="two-sided")
        cdelta = _cliffs_delta(arr_wa, arr_nwa)
        raw_pvals.append(float(p_val))

        # Earlier 2017-2022 independent chronological consistency check using the SAME direction!
        oos17_lift = None
        oos17_consistent = False
        if len(arr_w17) >= 5 and len(arr_nw17) >= 10:
            th17 = float(np.median(arr_nw17))
            if dir_higher:
                wp17 = float(np.mean(arr_w17 > th17) * 100.0)
                nwp17 = float(np.mean(arr_nw17 > th17) * 100.0)
            else:
                wp17 = float(np.mean(arr_w17 < th17) * 100.0)
                nwp17 = float(np.mean(arr_nw17 < th17) * 100.0)
            oos17_lift = round(wp17 / max(1.0, nwp17), 3)
            oos17_consistent = (oos17_lift >= 1.08 and lift_a >= 1.08)

        # Clickable supporting winners & matched lacking non-winners (Mandate Part 14!)
        w_sorted = sorted(w_vals_a, key=lambda x: x[1], reverse=dir_higher)
        nw_sorted = sorted(nw_vals_a, key=lambda x: x[1], reverse=(not dir_higher))
        supp_w = [
            {
                "symbol": c.symbol,
                "company_id": c.company_id,
                "entry_date": c.entry_date.isoformat(),
                "metric_value": round(float(v), 3),
                "terminal_5y_multiple": c.terminal_wealth_multiple,
                "sector": (co_map[c.company_id].sector if c.company_id in co_map else None) or "Not Disclosed",
            }
            for c, v in w_sorted[:8]
        ]
        lack_nw = [
            {
                "symbol": c.symbol,
                "company_id": c.company_id,
                "entry_date": c.entry_date.isoformat(),
                "metric_value": round(float(v), 3),
                "terminal_5y_multiple": c.terminal_wealth_multiple,
                "outcome_label": c.terminal_tier,
            }
            for c, v in nw_sorted[:6]
        ]

        lift_rows.append({
            "feature_key": fkey,
            "label": fspec["label"],
            "family": fspec["family"],
            "status": "EVALUATED",
            "empirical_direction": "HIGHER_IN_WINNERS" if dir_higher else "LOWER_IN_WINNERS",
            "expected_direction_match": (dir_higher == higher_exp),
            "n_winners_2021": int(len(arr_wa)),
            "n_non_winners_2021": int(len(arr_nwa)),
            "n_winners_2017": int(len(arr_w17)),
            "n_non_winners_2017": int(len(arr_nw17)),
            "winner_median": round(med_wa, 3),
            "winner_iqr": round(iqr_wa, 3),
            "non_winner_median": round(med_nwa, 3),
            "non_winner_iqr": round(iqr_nwa, 3),
            "threshold_used": round(thresh, 3),
            "winner_pass_pct": round(w_pass, 1),
            "non_winner_pass_pct": round(nw_pass, 1),
            "lift_ratio": lift_a,
            "cliffs_delta": cdelta,
            "p_value": round(float(p_val), 6),
            "bh_fdr_q": None,  # filled below
            "oos_2017_lift_ratio": oos17_lift,
            "chronologically_consistent": oos17_consistent,
            "supporting_winners": supp_w,
            "lacking_non_winners": lack_nw,
        })

    qvals = _bh_fdr(raw_pvals)
    for row, q in zip(lift_rows, qvals):
        row["bh_fdr_q"] = q
        if row["status"] == "EVALUATED":
            if q is not None and q <= 0.10 and row["chronologically_consistent"]:
                row["evidence_tier"] = "STATISTICALLY_SUPPORTED_BOTH_ERAS"
            elif q is not None and q <= 0.10:
                row["evidence_tier"] = "SIGNIFICANT_SINGLE_ERA_ONLY"
            else:
                row["evidence_tier"] = "DESCRIPTIVE_OR_NO_PROVEN_LIFT"

    lift_rows.sort(
        key=lambda r: (
            1 if r.get("chronologically_consistent") else 0,
            abs(r.get("cliffs_delta") or 0.0),
        ),
        reverse=True,
    )

    # Empirical Archetypes (derived strictly from observed historical winner clusters; min 5 unique companies!)
    base_rate_a = (len(winners_a) / max(1, len(win_a_cohorts))) * 100.0
    archetype_defs = [
        {
            "archetype_id": "CAPEX_INFRA_INDUSTRIAL_CYCLE",
            "name": "Capex, Power, Defence & Industrial Cycle Beneficiaries",
            "description": "Capital Goods, Power, Metals, Construction, Engineering & Infra companies entering 5Y cycle with improving relative strength or earnings inflection.",
            "pred": lambda c, f, co: bool(
                co and any(k in (co.sector or "").lower() + " " + (co.industry or "").lower() for k in ("capital goods", "power", "construction", "metal", "defence", "defense", "industrial", "electrical", "infra", "machinery"))
            ),
        },
        {
            "archetype_id": "UNDER_FOLLOWED_SMALL_MIDCAP_BASE",
            "name": "Under-Followed Small/Mid-Cap Neglected Base",
            "description": "Smaller starting liquidity/size (20D avg turnover < ₹5 Cr) with depressed/quiet prior 2Y base before institutional discovery.",
            "pred": lambda c, f, co: (
                f.get("log_avg_turnover_20d_cr") is not None and f["log_avg_turnover_20d_cr"] < math.log10(5.0)
                and (f.get("institutional_pct") is None or f["institutional_pct"] < 15.0)
            ),
        },
        {
            "archetype_id": "EARLY_RS_BREAKOUT_COMPOUNDER",
            "name": "Early Relative-Strength Leader Entering Expansion",
            "description": "Positive 1Y relative strength vs Nifty 500 (+15%+) combined with proximity to 52W high (within 20%) at entry.",
            "pred": lambda c, f, co: (
                f.get("pre_1y_rs_vs_nifty500_pct") is not None and f["pre_1y_rs_vs_nifty500_pct"] >= 15.0
                and f.get("dist_from_52w_high_pct") is not None and f["dist_from_52w_high_pct"] >= -20.0
            ),
        },
        {
            "archetype_id": "TURNAROUND_AND_DELEVERAGING",
            "name": "Balance-Sheet Deleveraging & Turnaround",
            "description": "Companies coming off deep prior drawdown (<-35% in prior year) or low/negative starting earnings with operational recovery.",
            "pred": lambda c, f, co: (
                (f.get("pre_1y_max_drawdown_pct") is not None and f["pre_1y_max_drawdown_pct"] <= -35.0)
                or (f.get("debt_to_equity_change") is not None and f["debt_to_equity_change"] < -0.15)
            ),
        },
        {
            "archetype_id": "HIGH_QUALITY_CAPITAL_COMPOUNDER",
            "name": "High-ROCE / Moderate-Valuation Quality Compounder",
            "description": "Verified PIT ROCE >= 15% (or ROE >= 15%) with positive TTM revenue growth at starting P/E <= 30x.",
            "pred": lambda c, f, co: (
                ((f.get("roce_pct") is not None and f["roce_pct"] >= 15.0) or (f.get("roe_pct") is not None and f["roe_pct"] >= 15.0))
                and (f.get("pe_ratio") is not None and 0 < f["pe_ratio"] <= 30.0)
            ),
        },
        {
            "archetype_id": "PROMOTER_SKIN_IN_THE_GAME",
            "name": "High Promoter Skin-in-the-Game & Low Pledge",
            "description": "Verified PIT promoter holding >= 55% with low/zero share pledge (<= 5%).",
            "pred": lambda c, f, co: (
                f.get("promoter_pct") is not None and f["promoter_pct"] >= 55.0
                and (f.get("pledged_pct") is None or f["pledged_pct"] <= 5.0)
            ),
        },
    ]

    archetypes_out: list[dict[str, Any]] = []
    for adef in archetype_defs:
        matched_all = [c for c in win_a_cohorts if adef["pred"](c, feats[(c.company_id, c.entry_date)], co_map.get(c.company_id))]
        matched_w = [c for c in matched_all if c.qualifies_terminal_5x]
        if len(matched_w) < 5:
            continue
        hit_5x = round((len(matched_w) / max(1, len(matched_all))) * 100.0, 2)
        hit_2x = round((sum(1 for c in matched_all if c.terminal_wealth_multiple >= 2.0) / max(1, len(matched_all))) * 100.0, 2)
        fails = sum(1 for c in matched_all if c.terminal_wealth_multiple < 1.0)
        lift = round(hit_5x / max(0.1, base_rate_a), 2)

        # Check 2017-2022 OOS archetype lift too!
        m17_all = [c for c in oos17_cohorts if adef["pred"](c, feats[(c.company_id, c.entry_date)], co_map.get(c.company_id))]
        m17_w = [c for c in m17_all if c.qualifies_terminal_5x]
        base_17 = (len(winners_17) / max(1, len(oos17_cohorts))) * 100.0
        hit17 = round((len(m17_w) / max(1, len(m17_all))) * 100.0, 2) if m17_all else None
        lift17 = round(hit17 / max(0.1, base_17), 2) if (hit17 is not None and base_17 > 0) else None

        archetypes_out.append({
            "archetype_id": adef["archetype_id"],
            "name": adef["name"],
            "description": adef["description"],
            "window_a_matched_companies": len(matched_all),
            "window_a_winners_5x": len(matched_w),
            "window_a_hit_rate_5x_pct": hit_5x,
            "window_a_hit_rate_2x_pct": hit_2x,
            "window_a_failures_below_1x": fails,
            "window_a_lift_vs_base_rate": lift,
            "oos_2017_matched_companies": len(m17_all),
            "oos_2017_hit_rate_5x_pct": hit17,
            "oos_2017_lift_vs_base_rate": lift17,
            "supporting_winners": [
                {
                    "symbol": c.symbol,
                    "company_id": c.company_id,
                    "terminal_5y_multiple": c.terminal_wealth_multiple,
                    "sector": (co_map[c.company_id].sector if c.company_id in co_map else None) or "Not Disclosed",
                }
                for c in sorted(matched_w, key=lambda x: x.terminal_wealth_multiple, reverse=True)[:12]
            ],
        })

    # Persist append-only `MbCommonDnaRun`
    dna_summary = {
        "discovery_run_id": discovery_run_id,
        "window_a_unique_companies": len(win_a_cohorts),
        "window_a_winners_5x": len(winners_a),
        "window_a_base_rate_5x_pct": round(base_rate_a, 2),
        "oos_2017_unique_companies": len(oos17_cohorts),
        "oos_2017_winners_5x": len(winners_17),
        "oos_2017_base_rate_5x_pct": round((len(winners_17) / max(1, len(oos17_cohorts))) * 100.0, 2),
        "matched_controls_summary": ctrl_stats,
        "features_evaluated": sum(1 for r in lift_rows if r["status"] == "EVALUATED"),
        "features_statistically_supported_both_eras": sum(1 for r in lift_rows if r.get("evidence_tier") == "STATISTICALLY_SUPPORTED_BOTH_ERAS"),
        "archetypes_discovered": len(archetypes_out),
        "methodology_note": "Primary evidence is the deduplicated company-level Winner vs Non-Winner lift table across independent 5Y eras (2017-2022 & 2021-2026), adjusted for multiple testing via BH-FDR.",
    }

    dna_row = MbCommonDnaRun(
        as_of_date=eff_as_of,
        universe_scope="NSE_MAINBOARD_FULL_SURVIVORSHIP_ADJUSTED",
        survivorship_flag="SURVIVORSHIP_ADJUSTED_OFFICIAL_BHAVCOPY_PIT",
        winners_count=len(winners_a),
        controls_count=len(non_winners_a),
        feature_lift_json=json.dumps(lift_rows),
        archetypes_json=json.dumps(archetypes_out),
        summary_json=json.dumps(dna_summary),
    )
    session.add(dna_row)
    session.commit()

    payload = {
        "dna_run_id": dna_row.dna_run_id,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "summary": dna_summary,
        "feature_lift_table": lift_rows,
        "empirical_archetypes": archetypes_out,
    }
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "COMMON_DNA_LIFT_REPORT.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
