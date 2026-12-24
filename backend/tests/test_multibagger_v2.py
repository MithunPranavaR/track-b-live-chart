"""Automated Unit & Governance Tests for Multibagger Lab V2 (Locked Pre-Registered Spec, Loss Filters,
Inflection Entry/Exit, Indian Post-Tax Portfolio Simulator & Frozen V1 Immutability)."""
from __future__ import annotations

from datetime import date

import numpy as np

from app.multibagger.models import MbCompanyMaster
from app.multibagger.portfolio_sim import _apply_indian_capgains_tax
from app.multibagger.v2_engine import evaluate_inflection_and_thesis, evaluate_six_loss_filters
from app.multibagger.v2_spec import LOSS_FILTERS_SPEC, V2_MODEL_VERSION, V2_PASS_CRITERIA, WALK_FORWARD_WINDOWS


def test_v2_locked_spec_invariants() -> None:
    assert len(LOSS_FILTERS_SPEC) == 6
    assert len(WALK_FORWARD_WINDOWS) == 5
    seen_flags = [w["window_id"] for w in WALK_FORWARD_WINDOWS if w["already_seen_warning"]]
    assert seen_flags == ["WF4_2021_ALREADY_SEEN"]
    assert V2_PASS_CRITERIA["FAIL_VERDICT_LABEL"] == "V2_PREREGISTERED_GATE_FAILED"
    assert V2_MODEL_VERSION != "MULTIBAGGER_RESEARCH_SCORE_V1"


def test_six_loss_filters_block_each_hazard_and_exempt_financials_on_de_cfo() -> None:
    co_mfg = MbCompanyMaster(company_id="M1", current_symbol="MFGCO", legal_name="Mfg Co", sector="Capital Goods", series="EQ")
    co_bank = MbCompanyMaster(company_id="B1", current_symbol="BANKCO", legal_name="Bank Co", sector="Financial Services", series="EQ")

    # Clean manufacturing company passes all 6
    ok = evaluate_six_loss_filters(
        company=co_mfg,
        snap={"pledged_pct": 0.0, "debt_to_equity": 0.35, "ttm_pat_cr": 100.0, "cfo_cr": 90.0, "cash_conversion_cfo_pat": 0.9, "promoter_1y_change_pct": 0.5},
        avg_turnover_20d_cr=5.0,
        anns_24m=[(date(2025, 6, 1), "ORDER_WIN_CONTRACT", "Bagged Rs 500 Cr railway order")],
    )
    assert ok["passes_all_loss_filters"] is True

    # Trigger all 6 failures at once!
    bad = evaluate_six_loss_filters(
        company=MbCompanyMaster(company_id="X1", current_symbol="BADCO", legal_name="Bad Co", sector="Industrials", series="BE"),
        snap={"pledged_pct": 35.0, "debt_to_equity": 2.4, "ttm_pat_cr": 50.0, "cfo_cr": -10.0, "cash_conversion_cfo_pat": -0.2, "promoter_1y_change_pct": -8.0},
        avg_turnover_20d_cr=0.10,
        anns_24m=[
            (date(2025, 5, 1), "MANAGEMENT_GOVERNANCE", "Resignation of statutory auditor M/s ABC"),
            (date(2025, 6, 1), "MANAGEMENT_GOVERNANCE", "SEBI penalty and forensic audit ordered"),
        ],
    )
    assert bad["passes_all_loss_filters"] is False
    assert set(bad["failed_filter_codes"]) == set(LOSS_FILTERS_SPEC.keys())

    # Bank exempt on non-financial D/E & CFO/PAT
    bank_res = evaluate_six_loss_filters(
        company=co_bank,
        snap={"pledged_pct": 0.0, "debt_to_equity": 8.5, "ttm_pat_cr": 500.0, "cfo_cr": -200.0, "cash_conversion_cfo_pat": -0.4, "promoter_1y_change_pct": 0.0},
        avg_turnover_20d_cr=25.0,
        anns_24m=[],
    )
    assert bank_res["passes_all_loss_filters"] is True
    assert bank_res["per_filter"]["LF3_BALANCE_SHEET_DEBT"]["status"] == "EXEMPT_FINANCIAL"
    assert bank_res["per_filter"]["LF4_WEAK_CASHFLOW_VS_PAT"]["status"] == "EXEMPT_FINANCIAL"


def test_inflection_excludes_gst_tax_orders_and_triggers_thesis_broken_exit() -> None:
    co = MbCompanyMaster(company_id="C1", current_symbol="INFCO", legal_name="Inf Co", sector="Capital Goods", series="EQ")
    loss_ok = {"passes_all_loss_filters": True, "failed_filter_codes": [], "failed_reasons": []}

    # GST tax demand order MUST NOT count as an Order Win inflection!
    res_gst = evaluate_inflection_and_thesis(
        company=co,
        snap={"revenue_yoy_pct": 5.0, "pe_ratio": 20.0},
        px_ctx={"rs_1y_vs_nifty500_pct": 10.0, "dist_from_52w_high_pct": -10.0},
        anns_6m=[(date(2026, 10, 1), "ORDER_WIN_CONTRACT", "Company received GST tax demand order and penalty from tax officer")],
        loss_eval=loss_ok,
    )
    assert res_gst["inflection_signals_count"] == 0
    assert res_gst["qualifies_inflection_entry"] is False

    # Genuine Earnings Acceleration + Margin Turn qualifies cleanly!
    res_good = evaluate_inflection_and_thesis(
        company=co,
        snap={"revenue_yoy_pct": 28.0, "pat_yoy_pct": 45.0, "opm_yoy_change_bps": 320.0, "opm_pct": 18.0, "pe_ratio": 22.0, "debt_to_equity": 0.2},
        px_ctx={"rs_1y_vs_nifty500_pct": 15.0, "dist_from_52w_high_pct": -8.0},
        anns_6m=[],
        loss_eval=loss_ok,
    )
    assert res_good["inflection_signals_count"] >= 2
    assert res_good["qualifies_inflection_entry"] is True
    assert res_good["thesis_broken"] is False

    # Margin collapse & revenue contraction triggers Thesis Broken exit!
    res_brk = evaluate_inflection_and_thesis(
        company=co,
        snap={"revenue_yoy_pct": -12.0, "opm_yoy_change_bps": -550.0, "debt_to_equity": 2.4},
        px_ctx={"rs_1y_vs_nifty500_pct": -20.0, "dist_from_52w_high_pct": -45.0},
        anns_6m=[],
        loss_eval=loss_ok,
    )
    assert res_brk["thesis_broken"] is True
    assert len(res_brk["thesis_broken_reasons"]) >= 3


def test_indian_post_jul2024_ltcg_and_stcg_tax_calculation() -> None:
    # ₹10L invested equally in 2 stocks (₹5L each): stock A doubles over 5Y (+₹5L LTCG), stock B flat (0)
    # Taxable LTCG = ₹5,00,000 - ₹1,25,000 = ₹3,75,000; tax @ 12.5% = ₹46,875 -> post-tax ending = ₹14,53,125
    end_val, tax = _apply_indian_capgains_tax(
        alloc_per_stock=500_000.0,
        pre_tax_mults=np.array([2.0, 1.0]),
        holding_years=np.array([5.0, 5.0]),
        apply_exemption=True,
    )
    assert abs(tax - 46_875.0) < 1e-2
    assert abs(end_val - 1_453_125.0) < 1e-2


def test_v2_routes_registered_with_zero_live_broker_order_routes() -> None:
    from app.multibagger.api import router
    from app.multibagger.v2_engine import _zerodha_leg_charge_inr

    buy_chg = _zerodha_leg_charge_inr(50_000.0, side="BUY", trade_date=date(2026, 12, 24))
    sell_chg = _zerodha_leg_charge_inr(50_000.0, side="SELL", trade_date=date(2026, 12, 24))
    assert buy_chg > 40.0 and sell_chg > 55.0  # STT + Stamp on buy; STT + DP on sell

    paths = [getattr(r, "path", "").lower() for r in router.routes]
    assert "/v2/shortlist" in paths
    assert "/v2/shortlist/refresh" in paths
    assert "/v2/research-lab" in paths
    assert "/v2/paper-portfolio" in paths
    for p in paths:
        assert not any(bad in p for bad in ("place-order", "order/place", "broker/order", "execute-live"))
