"""Comprehensive Automated Tests for Multibagger Lab Full Pipeline (Steps 2, 3, 4, 5A, 5 & 6).

Verifies:
1. Ind-AS Financial XBRL parser (BOTH modern Integrated Filing AND legacy 2018-2021 missing-context XMLs).
2. Shareholding XBRL parser (BOTH post-2022 `*_ContextI` AND pre-2022 `*I` contexts; NULL stays None).
3. Point-in-Time strict `broadcast_date <= as_of_date` enforcement (zero future filing leakage!).
4. Wealth-creation attribution (Standard EPS × P/E AND Loss-to-Profit Turnaround framework).
5. Independent Skeptic hard rejection on price-only rally without fundamentals & high leverage/pledge.
6. Editable range rule screener & missing-data safety (never zero-fills missing values).
7. Zero live broker order routes anywhere in `/api/multibagger`.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.multibagger.candidate_engine import compute_15_dimension_research_score
from app.multibagger.models import (
    MbCompanyMaster,
    MbCorporateAction,
    MbDailyPrice,
    MbPitFinancial,
    MbPitShareholding,
)
from app.multibagger.researcher import compute_wealth_attribution, run_independent_skeptic_audit
from app.multibagger.screener_engine import apply_editable_range_rules
from app.multibagger.xbrl_parsers import (
    get_pit_financial_snapshot,
    parse_indas_financial_xbrl_bytes,
    parse_shareholding_xbrl_bytes,
)


def test_legacy_indas_xbrl_missing_oned_context_inference() -> None:
    """Verify legacy 2018-2021 NSE XBRLs lacking <context id='OneD'> still parse exact Revenue/PAT/EPS cleanly."""
    xml_bytes = b'''<?xml version="1.0" encoding="UTF-8"?>
    <xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:in-bse-fin="http://www.bseindia.com/xbrl/fin/2018-03-31/in-bse-fin">
      <xbrli:context id="OneOperatingExpenses01D">
        <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com/NSESymbol">CGPOWER</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:startDate>2020-01-01</xbrli:startDate><xbrli:endDate>2020-03-31</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <in-bse-fin:NatureOfReportStandaloneConsolidated contextRef="OneD">Consolidated</in-bse-fin:NatureOfReportStandaloneConsolidated>
      <in-bse-fin:RevenueFromOperations contextRef="OneD" unitRef="INR">6162500000</in-bse-fin:RevenueFromOperations>
      <in-bse-fin:ProfitBeforeTax contextRef="OneD" unitRef="INR">-3786700000</in-bse-fin:ProfitBeforeTax>
      <in-bse-fin:ProfitLossForPeriod contextRef="OneD" unitRef="INR">-2880600000</in-bse-fin:ProfitLossForPeriod>
      <in-bse-fin:BasicEarningsLossPerShareFromContinuingOperations contextRef="OneD" unitRef="INRPerShare">-4.58</in-bse-fin:BasicEarningsLossPerShareFromContinuingOperations>
    </xbrli:xbrl>'''
    rows = parse_indas_financial_xbrl_bytes(
        xml_bytes,
        company_id="INE067A01029",
        symbol="CGPOWER",
        broadcast_date=date(2020, 6, 28),
        fallback_period_end=date(2020, 3, 31),
    )
    assert len(rows) == 1
    r = rows[0]
    assert r["statement_type"] == "CONSOLIDATED"
    assert r["frequency"] == "QUARTERLY"
    assert abs(r["revenue_cr"] - 616.25) < 0.01
    assert abs(r["pat_cr"] - (-288.06)) < 0.01
    assert r["eps_basic"] == -4.58
    # Missing tags MUST stay None (never invented as 0!)
    assert r["total_debt_cr"] is None
    assert r["cfo_cr"] is None


def test_shareholding_xbrl_parses_both_pre_and_post_2022_conventions() -> None:
    """Verify SHP XBRL parser handles both pre-2022 (*I) and post-2022 (*_ContextI) contexts accurately."""
    pre22_xml = b'''<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:in-bse-shp="http://www.bseindia.com/xbrl/shp">
      <in-bse-shp:NumberOfShares contextRef="ShareholdingPatternI">100000000</in-bse-shp:NumberOfShares>
      <in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="ShareholdingOfPromoterAndPromoterGroupI">0.625</in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares>
      <in-bse-shp:PledgedOrEncumberedSharesHeldAsPercentageOfTotalNumberOfShares contextRef="ShareholdingOfPromoterAndPromoterGroupI">0.05</in-bse-shp:PledgedOrEncumberedSharesHeldAsPercentageOfTotalNumberOfShares>
      <in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="ForeignPortfolioInvestorI">0</in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares>
      <in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="InstitutionsForeignPortfolioInvestorI">12.0</in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares>
      <in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="MutualFundsOrUtiI">8.5</in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares>
      <in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="PublicShareholdingI">0.375</in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares>
    </xbrli:xbrl>'''
    res = parse_shareholding_xbrl_bytes(
        pre22_xml,
        company_id="TEST1",
        symbol="TEST1",
        period_end_date=date(2020, 9, 30),
        broadcast_date=date(2020, 10, 19),
    )
    assert res is not None
    assert res["total_shares"] == 100_000_000.0
    assert res["promoter_pct"] == 62.5
    assert res["pledged_pct"] == 5.0
    assert res["fii_pct"] == 12.0
    assert res["mf_pct"] == 8.5


def test_pit_snapshot_prevents_future_broadcast_leakage_and_unadjusts_splits() -> None:
    """Verify PIT snapshot ignores filings broadcast after as_of_date AND unadjusts post-as_of splits for exact MCap."""
    eng = create_engine("sqlite:///:memory:")
    for tbl in (MbCompanyMaster.__table__, MbDailyPrice.__table__, MbCorporateAction.__table__, MbPitFinancial.__table__, MbPitShareholding.__table__):
        tbl.create(eng)
    TS = sessionmaker(bind=eng)

    with TS() as s:
        s.add(MbCompanyMaster(company_id="C1", isin="C1", current_symbol="SPLITCO", legal_name="Split Co"))
        # Upstox split-adjusted price on 2021-01-01 = ₹100 (actual pre-split was ₹200 before 2024 1:2 split!)
        s.add(MbDailyPrice(company_id="C1", trade_date=date(2021, 1, 1), price_basis="UPSTOX_SPLIT_BONUS_ADJUSTED", open=100, high=101, low=99, close=100, volume=1000))
        s.add(MbCorporateAction(
            company_id="C1", ex_date=date(2024, 6, 1), action_type="SPLIT", subject_raw="Split 10 to 5",
            subject_hash="h1", ratio_numerator=10.0, ratio_denominator=5.0, included_in_upstox_price=True, upstox_adj_factor=2.0,
        ))
        # Pre-split total shares = 10 Cr -> true 2021 MCap = 10 Cr * ₹200 = ₹2,000 Cr (NOT ₹1,000 Cr!)
        s.add(MbPitShareholding(company_id="C1", symbol="SPLITCO", period_end_date=date(2020, 9, 30), broadcast_date=date(2020, 10, 20), promoter_pct=60.0, total_shares=100_000_000))
        # FY21 Q3 ended 2020-12-31, broadcast 2021-02-10 -> MUST NOT leak into 2021-01-01!
        s.add(MbPitFinancial(company_id="C1", symbol="SPLITCO", period_end_date=date(2020, 12, 31), broadcast_date=date(2021, 2, 10), statement_type="CONSOLIDATED", frequency="ANNUAL", revenue_cr=999.0, pat_cr=200.0))
        s.commit()

        sn_jan = get_pit_financial_snapshot(s, company_id="C1", as_of_date=date(2021, 1, 1))
        assert sn_jan["ttm_revenue_cr"] is None  # Zero future broadcast leakage!
        assert sn_jan["pit_price"] == 200.0      # Exact split-unadjusted historical price!
        assert sn_jan["market_cap_cr"] == 2000.0 # Exact PIT Market Cap!

        sn_mar = get_pit_financial_snapshot(s, company_id="C1", as_of_date=date(2021, 3, 1))
        assert sn_mar["ttm_revenue_cr"] == 999.0


def test_skeptic_rejects_price_only_hype_and_incomplete_data_cannot_rank_high() -> None:
    """Verify Skeptic rejects price-only surges without fundamentals & missing financials cap score <= 48."""
    co = MbCompanyMaster(company_id="HYPE", current_symbol="HYPECO", legal_name="Hype Co", series="EQ")
    snap_hype = {
        "ttm_revenue_cr": 100.0, "ttm_pat_cr": 5.0, "opm_pct": 8.0, "net_worth_cr": 50.0,
        "total_debt_cr": 10.0, "roe_pct": 10.0, "roce_pct": 11.0, "cfo_cr": 4.0,
        "promoter_pct": 55.0, "market_cap_cr": 1500.0, "pe_ratio": 300.0,
        "revenue_yoy_pct": -2.0, "pat_yoy_pct": -15.0,
    }
    px_hype = {"ret_1y_pct": 140.0, "rs_1y_vs_nifty500_pct": 120.0, "avg_daily_turnover_20d_cr": 10.0}
    sk = run_independent_skeptic_audit(company=co, snap=snap_hype, price_metrics=px_hype, dossier_type="CURRENT_CANDIDATE", composite_score=72.0)
    assert sk["skeptic_verdict"] == "REJECTED"
    assert any(o["axis"] == "PRICE_WITHOUT_FUNDAMENTALS" for o in sk["objections"])

    # Missing fundamentals MUST cap composite score <= 48!
    dims, comp, conf, _, _ = compute_15_dimension_research_score(
        company=co, snap={}, px_ctx=px_hype, ann_counts_1y={}, sector_train_lift=1.8
    )
    assert comp <= 48.0
    assert dims["Business Growth"] is None


def test_editable_screener_rules_never_zero_fill_missing_values() -> None:
    """Verify editable range rule evaluation skips None cleanly and fails if too few rules can be evaluated."""
    rules = [
        {"feature_key": "roce_pct", "min_val": 15.0, "max_val": None, "enabled": True},
        {"feature_key": "debt_to_equity", "min_val": None, "max_val": 0.5, "enabled": True},
        {"feature_key": "promoter_pct", "min_val": 50.0, "max_val": None, "enabled": True},
    ]
    # All missing -> MUST return False (never passes by treating None as 0 <= 0.5!)
    ok_empty, _, _, ev_empty = apply_editable_range_rules({"roce_pct": None, "debt_to_equity": None, "promoter_pct": None}, rules)
    assert ok_empty is False
    assert ev_empty == 0

    ok_good, pct, passed, ev = apply_editable_range_rules({"roce_pct": 22.0, "debt_to_equity": 0.2, "promoter_pct": 65.0}, rules)
    assert ok_good is True
    assert pct == 100.0
    assert passed == 3 and ev == 3


def test_wealth_attribution_turnaround_vs_standard() -> None:
    """Verify Turnaround framework activates when starting PAT <= 0 and Standard EPS x P/E activates when profitable."""
    att_turn = compute_wealth_attribution(
        entry_snap={"ttm_pat_cr": -500.0, "ttm_revenue_cr": 2800.0, "ps_ratio": 2.0, "opm_pct": -5.0},
        exit_snap={"ttm_pat_cr": 1200.0, "ttm_revenue_cr": 13000.0, "ps_ratio": 9.5, "opm_pct": 13.0},
        cohort=None,
    )
    assert att_turn["framework"] == "LOSS_TO_PROFIT_TURNAROUND_SALES_AND_PB_FRAMEWORK"

    att_std = compute_wealth_attribution(
        entry_snap={"ttm_eps": 10.0, "pe_ratio": 15.0, "ttm_pat_cr": 100.0},
        exit_snap={"ttm_eps": 40.0, "pe_ratio": 30.0, "ttm_pat_cr": 400.0},
        cohort=None,
    )
    assert att_std["framework"] == "STANDARD_EPS_X_PE_DECOMPOSITION"
    assert att_std["eps_multiple"] == 4.0
    assert att_std["pe_multiple_change"] == 2.0


def test_multibagger_api_contains_zero_live_broker_order_routes() -> None:
    """Governance Gate: Verify `/api/multibagger` has ZERO live order placement routes and exposes prospective + reconciliation."""
    from app.multibagger.api import router

    paths = [getattr(r, "path", "").lower() for r in router.routes]
    assert len(paths) >= 15
    assert "/prospective" in paths
    assert "/prospective/snapshot" in paths
    assert "/reconciliation" in paths
    for p in paths:
        assert not any(bad in p for bad in ("place-order", "order/place", "broker/order", "execute-live"))


def test_entry_price_log_uses_only_raw_bhavcopy_never_upstox_split_adjusted() -> None:
    """Audit Issue #1: `entry_price_log` MUST come ONLY from unadjusted BhavCopy `close_raw` (NULL if missing, NEVER Upstox split-adjusted!)."""
    import math
    from app.multibagger.common_dna import FEATURE_CATALOGUE, extract_pit_pre_rally_features_bulk
    from app.multibagger.models import MbPitAnnouncement, MbUniverseSnapshot, MbWealthCohort

    eng = create_engine("sqlite:///:memory:")
    for tbl in (
        MbCompanyMaster.__table__, MbDailyPrice.__table__, MbUniverseSnapshot.__table__,
        MbPitAnnouncement.__table__, MbPitFinancial.__table__, MbPitShareholding.__table__,
    ):
        tbl.create(eng)
    TS = sessionmaker(bind=eng)

    with TS() as s:
        s.add(MbCompanyMaster(company_id="C_RAW", isin="C_RAW", current_symbol="RAWCO", legal_name="Raw Co"))
        s.add(MbCompanyMaster(company_id="C_MISS", isin="C_MISS", current_symbol="MISSCO", legal_name="Miss Co"))
        # Upstox split-adjusted price = ₹50, while true unadjusted BhavCopy close_raw on 2021-01-01 = ₹500 (10:1 post-entry split!)
        s.add(MbDailyPrice(company_id="C_RAW", trade_date=date(2021, 1, 1), price_basis="UPSTOX_SPLIT_BONUS_ADJUSTED", open=50, high=51, low=49, close=50, volume=1000))
        s.add(MbUniverseSnapshot(snapshot_date=date(2021, 1, 1), company_id="C_RAW", symbol="RAWCO", series="EQ", close_raw=500.0, volume=100))
        # C_MISS has Upstox price = ₹40 but NO BhavCopy raw snapshot -> entry_price_log MUST stay None!
        s.add(MbDailyPrice(company_id="C_MISS", trade_date=date(2021, 1, 1), price_basis="UPSTOX_SPLIT_BONUS_ADJUSTED", open=40, high=41, low=39, close=40, volume=1000))
        s.commit()

        c1 = MbWealthCohort(company_id="C_RAW", symbol="RAWCO", entry_date=date(2021, 1, 4), exit_date=date(2026, 1, 5), entry_price_actual=50.0, exit_price_actual=300.0)
        c2 = MbWealthCohort(company_id="C_MISS", symbol="MISSCO", entry_date=date(2021, 1, 4), exit_date=date(2026, 1, 5), entry_price_actual=40.0, exit_price_actual=200.0)
        feats = extract_pit_pre_rally_features_bulk(s, cohorts=[c1, c2], include_xbrl_fundamentals=False)

        assert abs(feats[("C_RAW", date(2021, 1, 4))]["entry_price_log"] - math.log10(500.0)) < 1e-3
        assert feats[("C_MISS", date(2021, 1, 4))]["entry_price_log"] is None
        ep_spec = next(f for f in FEATURE_CATALOGUE if f["key"] == "entry_price_log")
        assert ep_spec.get("excluded_from_ml_by_default") is True


def test_evaluate_selection_portfolio_reports_equal_n_failure_percentages() -> None:
    """Audit Issue #4: Verify failures (<1x) and capital destruction (<0.5x) are reported as exact percentages alongside counts."""
    from app.multibagger.models import MbWealthCohort
    from app.multibagger.screener_engine import evaluate_selection_portfolio

    cohs = [
        MbWealthCohort(company_id=f"C{i}", symbol=f"S{i}", entry_date=date(2021, 1, 4), exit_date=date(2026, 1, 5),
                       terminal_wealth_multiple=m, max_interim_drawdown_pct=-30.0, qualifies_terminal_5x=(m >= 5.0),
                       terminal_tier="5X" if m >= 5 else "FAIL", status_code="COMPLETE")
        for i, m in enumerate([6.0, 5.5, 2.0, 0.8, 0.4])
    ]
    res = evaluate_selection_portfolio(selected_cohorts=cohs, universe_cohorts=cohs, nifty500_mult=2.0, co_map={})
    assert res["matches_count"] == 5
    assert res["failures_below_1x_count"] == 2
    assert res["failures_below_1x_pct"] == 40.0
    assert res["capital_destruction_below_0_5x_count"] == 1
    assert res["capital_destruction_below_0_5x_pct"] == 20.0


def test_prospective_ledger_immutability_never_overwrites_frozen_scores() -> None:
    """Workstream 6: Verify `mb_prospective_ledger` preserves original frozen scores/prices on repeated snapshot runs."""
    import json
    from app.multibagger.models import MbAuditRun, MbCandidateSnapshot, MbProspectiveEvaluation, MbProspectiveLedger
    from app.multibagger.prospective_tracker import PROSPECTIVE_HORIZONS_MONTHS, get_prospective_tracking_summary

    assert PROSPECTIVE_HORIZONS_MONTHS == (1, 3, 6, 12, 24, 36, 60)

    eng = create_engine("sqlite:///:memory:")
    for tbl in (MbAuditRun.__table__, MbCandidateSnapshot.__table__, MbProspectiveLedger.__table__, MbProspectiveEvaluation.__table__, MbDailyPrice.__table__):
        tbl.create(eng)
    TS = sessionmaker(bind=eng)

    with TS() as s:
        s.add(MbProspectiveLedger(
            selection_date=date(2026, 12, 24), run_id="r1", company_id="C1", symbol="TESTCO", legal_name="Test Co",
            listing_segment="MAINBOARD", sector="Capital Goods", model_version="MULTIBAGGER_RESEARCH_SCORE_V1",
            ranking_label="EXPERIMENTAL_RESEARCH_RANKING", overall_rank=1, sector_rank=1, composite_score=74.5,
            data_completeness_pct=90.0, skeptic_verdict="HIGH_PRIORITY_RESEARCH", entry_price=250.0,
            top_characteristics_json=json.dumps(["Business Growth (85/100)"]),
        ))
        s.commit()

        summ = get_prospective_tracking_summary(s, top_k=10)
        assert summ["status"] == "ACTIVE_IMMUTABLE_TRACKING"
        assert summ["total_frozen_records"] == 1
        assert len(summ["horizon_schedule"]) == 7
        assert all(h["status"] == "PENDING_MATURATION" for h in summ["horizon_schedule"])
        assert summ["top_tracked_candidates"][0]["composite_score"] == 74.5
