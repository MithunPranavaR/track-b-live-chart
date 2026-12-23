"""Comprehensive Automated Unit Tests for Multibagger Lab Step 1 (`NSE_MULTIBAGGER_5Y_RESEARCH`).

Covers ALL 15 required test areas + zero double-adjustment + PIT broadcast-date leakage prevention:
1. Whole-share purchase arithmetic & ₹1,00,000 unused cash treatment
2. Splits (raw BhavCopy forward split + Upstox split-adjusted zero double-adjustment & exact pre/post-split dividends)
3. Bonus shares (including fractional bonus whole-share floor + cash-in-lieu)
4. Rights issues (additional capital tracked separately + renunciation value vs subscribed scenario)
5. Cash dividends (cash-accumulated TSR)
6. Dividend reinvestment (whole-share ex-date reinvestment, zero fractional shares)
7. Demergers (successor shares + valuation)
8. Mergers (swap ratio + cash consideration + successor exit price)
9. Renamed securities (canonical ISIN continuity across symbol changes)
10. Delisting (early exit on delisting date + loss classification)
11. Missing exit prices (`MISSING_EXIT_PRICE_UNRESOLVED` — never fabricated)
12. Entry & exit trading-session mapping (holidays, weekend shift)
13. Five-year anniversary calculations (leap-year Feb 29 -> Feb 28, Terminal 5x vs Path 5x vs Info-Only non-5Y)
14. Effective-dated transaction charges (Zerodha CNC vs Upstox CNC separated + optional India LTCG pre/post 2024-07-23)
15. Point-in-time broadcast-date leakage prevention (`broadcast_date <= as_of_date`, NEVER `period_end_date` / `event_date`)
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.multibagger.models import MbCompanyMaster, MbFilingInventory, MbSymbolHistory
from app.multibagger.step1_service import query_filings_strictly_pit
from app.multibagger.wealth_calculator import (
    CorporateActionEvent,
    PriceBar,
    add_exact_years,
    calculate_exact_wealth_cohort,
    map_entry_session,
    map_exact_anniversary_exit,
)


def _make_bars(points: list[tuple[date, float]]) -> list[PriceBar]:
    return [PriceBar(trade_date=d, open=p, high=p * 1.01, low=p * 0.99, close=p, volume=100_000) for d, p in points]


def test_whole_share_purchase_and_unused_cash() -> None:
    """1 & 15: Exact whole-share floor(100000 / entry) and explicit unused cash preservation."""
    bars = _make_bars([
        (date(2021, 1, 1), 333.0),
        (date(2023, 6, 1), 666.0),
        (date(2026, 1, 1), 1665.0),
    ])
    res = calculate_exact_wealth_cohort(
        symbol="WHOLE",
        bars=bars,
        corporate_actions=[],
        entry_date=date(2021, 1, 1),
        exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y",
        price_basis="NSE_BHAVCOPY_RAW",
    )
    assert res["status_code"] == "COMPLETE"
    assert res["initial_whole_shares"] == 300  # floor(100000 / 333) = 300
    assert res["initial_invested_inr"] == 99_900.0
    assert res["unused_cash_inr"] == 100.0
    # 300 * 1665 + 100 unused cash = 499,600 price-only
    assert res["price_only_ending_value_inr"] == 499_600.0
    assert res["tax_basis_label"] == "PRE_TAX_NET_OF_CHARGES"


def test_split_raw_vs_upstox_zero_double_adjustment_and_pre_post_dividends() -> None:
    """2: Proves Upstox split-adjusted series matches raw BhavCopy EXACTLY with zero double-adjustment and exact pre/post-split dividends."""
    # Scenario mimicking MAZDOCK 1:2 split on 2024-12-27:
    # Actual market prices: 2021-01-01 = ₹200, 2023-06-01 = ₹1000 (pre-split div ₹10/sh),
    # 2024-12-26 = ₹4000, 2024-12-27 (ex-split 1:2) = ₹2000, 2025-06-01 = ₹2500 (post-split div ₹5/sh), 2026-01-01 = ₹2200
    raw_bars = _make_bars([
        (date(2021, 1, 1), 200.0),
        (date(2023, 6, 1), 1000.0),
        (date(2024, 12, 26), 4000.0),
        (date(2024, 12, 27), 2000.0),
        (date(2025, 6, 1), 2500.0),
        (date(2026, 1, 1), 2200.0),
    ])
    # Upstox split-adjusted prices divide pre-split dates by 2.0:
    upstox_bars = _make_bars([
        (date(2021, 1, 1), 100.0),
        (date(2023, 6, 1), 500.0),
        (date(2024, 12, 26), 2000.0),
        (date(2024, 12, 27), 2000.0),
        (date(2025, 6, 1), 2500.0),
        (date(2026, 1, 1), 2200.0),
    ])
    cas_raw = [
        CorporateActionEvent(ex_date=date(2023, 6, 1), action_type="CASH_DIVIDEND", cash_amount_per_share=10.0),
        CorporateActionEvent(ex_date=date(2024, 12, 27), action_type="SPLIT", ratio_numerator=10.0, ratio_denominator=5.0, included_in_upstox_price=False),
        CorporateActionEvent(ex_date=date(2025, 6, 1), action_type="CASH_DIVIDEND", cash_amount_per_share=5.0),
    ]
    cas_upstox = [
        CorporateActionEvent(ex_date=date(2023, 6, 1), action_type="CASH_DIVIDEND", cash_amount_per_share=10.0),
        CorporateActionEvent(ex_date=date(2024, 12, 27), action_type="SPLIT", ratio_numerator=10.0, ratio_denominator=5.0, included_in_upstox_price=True),
        CorporateActionEvent(ex_date=date(2025, 6, 1), action_type="CASH_DIVIDEND", cash_amount_per_share=5.0),
    ]
    res_raw = calculate_exact_wealth_cohort(
        symbol="SPLITTEST", bars=raw_bars, corporate_actions=cas_raw,
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    res_up = calculate_exact_wealth_cohort(
        symbol="SPLITTEST", bars=upstox_bars, corporate_actions=cas_upstox,
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="UPSTOX_SPLIT_BONUS_ADJUSTED",
    )

    # Identical to the exact paisa!
    assert res_raw["entry_price_actual"] == 200.0
    assert res_up["entry_price_actual"] == 200.0
    assert res_raw["initial_whole_shares"] == 500
    assert res_up["initial_whole_shares"] == 500
    assert res_raw["final_shares_after_ca"] == 1000
    assert res_up["final_shares_after_ca"] == 1000
    # Pre-split dividend: 500 * ₹10 = ₹5,000; Post-split dividend: 1000 * ₹5 = ₹5,000 => Total ₹10,000 (NOT double-counted!)
    assert res_raw["cash_dividends_total_inr"] == 10_000.0
    assert res_up["cash_dividends_total_inr"] == 10_000.0
    assert res_raw["net_post_cost_zerodha_ending_inr"] == res_up["net_post_cost_zerodha_ending_inr"]


def test_bonus_fractional_cash_in_lieu() -> None:
    """3: Bonus 1:3 on 100 shares -> 133 whole shares + 0.3333 fractional cash-in-lieu."""
    bars = _make_bars([
        (date(2021, 1, 1), 1000.0),
        (date(2023, 3, 1), 900.0),
        (date(2026, 1, 1), 1500.0),
    ])
    cas = [CorporateActionEvent(ex_date=date(2023, 3, 1), action_type="BONUS", ratio_numerator=1.0, ratio_denominator=3.0)]
    res = calculate_exact_wealth_cohort(
        symbol="BONUSTEST", bars=bars, corporate_actions=cas,
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    assert res["initial_whole_shares"] == 100
    assert res["final_shares_after_ca"] == 133
    assert abs(res["cash_in_lieu_inr"] - 300.0) <= 0.1  # (1/3) * 900 = 300


def test_cash_dividends_vs_whole_share_reinvestment() -> None:
    """5 & 6: Cash-accumulated vs whole-share dividend reinvestment TSR."""
    bars = _make_bars([
        (date(2021, 1, 1), 100.0),
        (date(2022, 6, 1), 100.0),
        (date(2026, 1, 1), 500.0),
    ])
    # 1000 shares * ₹10 div = ₹10,000 cash -> buys 100 whole extra shares at ₹100 -> grows 5x to ₹50,000!
    cas = [CorporateActionEvent(ex_date=date(2022, 6, 1), action_type="CASH_DIVIDEND", cash_amount_per_share=10.0)]
    res = calculate_exact_wealth_cohort(
        symbol="DIVTEST", bars=bars, corporate_actions=cas,
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    assert res["cash_dividends_total_inr"] == 10_000.0
    assert res["cash_div_ending_value_inr"] == 510_000.0
    assert res["reinvested_tsr_ending_value_inr"] == 550_000.0
    assert res["reinvested_tsr_multiple"] == 5.5


def test_rights_issue_tracks_additional_capital_separately() -> None:
    """4: Rights issue tracks additional subscription capital separately; never treats rights shares as free."""
    bars = _make_bars([
        (date(2021, 1, 1), 500.0),
        (date(2023, 5, 1), 600.0),
        (date(2026, 1, 1), 1200.0),
    ])
    # 200 shares, 1:4 rights at ₹400 offer price -> 50 entitled shares requiring ₹20,000 extra capital
    # Renunciation value = 50 * (600 - 400) = ₹10,000 without adding cash
    cas = [CorporateActionEvent(ex_date=date(2023, 5, 1), action_type="RIGHTS", ratio_numerator=1.0, ratio_denominator=4.0, rights_offer_price=400.0)]
    res = calculate_exact_wealth_cohort(
        symbol="RIGHTSTEST", bars=bars, corporate_actions=cas,
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    assert res["final_shares_after_ca"] == 200  # Base ₹1L share count NOT silently inflated!
    assert res["rights_additional_capital_inr"] == 20_000.0
    assert res["rights_renunciation_cash_inr"] == 10_000.0
    assert res["rights_subscribed_scenario"]["total_investor_capital_inr"] == 120_000.0
    assert res["rights_subscribed_scenario"]["total_shares_if_subscribed"] == 250


def test_demerger_and_merger_accounting() -> None:
    """7 & 8: Demerger successor shares valuation & Merger swap ratio + cash consideration."""
    bars_dm = _make_bars([
        (date(2021, 1, 1), 200.0),
        (date(2023, 3, 15), 120.0),
        (date(2026, 1, 1), 300.0),
    ])
    cas_dm = [
        CorporateActionEvent(
            ex_date=date(2023, 3, 15),
            action_type="DEMERGER",
            ratio_numerator=1.0,
            ratio_denominator=1.0,
            demerger_successor_symbol="SPINCO",
            demerger_successor_exit_price=400.0,
        )
    ]
    res_dm = calculate_exact_wealth_cohort(
        symbol="DEMERG", bars=bars_dm, corporate_actions=cas_dm,
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    # 500 parent shares @ ₹300 = ₹1.5L + 500 SPINCO shares @ ₹400 = ₹2.0L => ₹3.5L
    assert res_dm["demerger_successor_value_inr"] == 200_000.0
    assert res_dm["price_only_ending_value_inr"] == 350_000.0

    # Merger: 500 shares -> swap 1:2 (250 new shares) + ₹20/sh cash (₹10,000) + successor exit price ₹1000
    bars_mg = _make_bars([
        (date(2021, 1, 1), 200.0),
        (date(2024, 4, 1), 250.0),
        (date(2026, 1, 1), 250.0),
    ])
    cas_mg = [
        CorporateActionEvent(
            ex_date=date(2024, 4, 1),
            action_type="MERGER",
            ratio_numerator=1.0,
            ratio_denominator=2.0,
            merger_cash_per_share=20.0,
            merger_successor_exit_price=1000.0,
        )
    ]
    res_mg = calculate_exact_wealth_cohort(
        symbol="MERGCO", bars=bars_mg, corporate_actions=cas_mg,
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    assert res_mg["final_shares_after_ca"] == 250
    assert res_mg["merger_cash_received_inr"] == 10_000.0
    assert res_mg["price_only_ending_value_inr"] == 260_000.0


def test_delisting_and_missing_exit_price_handling() -> None:
    """10 & 11: Delisting collapses cleanly with LOSS_OR_DELISTED; missing exit is never fabricated."""
    bars = _make_bars([
        (date(2021, 1, 1), 100.0),
        (date(2022, 6, 1), 25.0),
        (date(2023, 2, 10), 4.0),
    ])
    res_dl = calculate_exact_wealth_cohort(
        symbol="FAILEDCO", bars=bars, corporate_actions=[],
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
        delisting_date=date(2023, 2, 15), delisting_recovery_price=3.5,
    )
    assert res_dl["status_code"] == "DELISTED_BEFORE_EXIT"
    assert res_dl["terminal_tier"] == "LOSS_OR_DELISTED"
    assert res_dl["qualifies_terminal_5x"] is False
    assert res_dl["price_only_ending_value_inr"] == 3_500.0

    res_miss = calculate_exact_wealth_cohort(
        symbol="MISSINGEXIT", bars=bars, corporate_actions=[],
        entry_date=date(2021, 1, 1), exit_date=date(2026, 1, 1),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    assert res_miss["status_code"] == "MISSING_EXIT_PRICE_UNRESOLVED"


def test_anniversary_mapping_path_5x_vs_terminal_and_charges_ltcg() -> None:
    """12, 13 & 14: Exact 5Y anniversary (incl. leap year), Path-5x vs Terminal-5x, Info-Only separation, Zerodha vs Upstox charges & LTCG."""
    # Leap year anniversary: 2020-02-29 + 5y -> 2025-02-28
    assert add_exact_years(date(2020, 2, 29), 5) == date(2025, 2, 28)

    tdates = [date(2021, 1, 4), date(2023, 8, 1), date(2026, 1, 5), date(2026, 12, 22)]
    assert map_entry_session(date(2021, 1, 2), tdates) == date(2021, 1, 4)
    ex_d, _ = map_exact_anniversary_exit(date(2021, 1, 4), tdates, years=5)
    assert ex_d == date(2026, 1, 5)

    # Stock hits 6.0x mid-window (2023-08-01) then drops to 3.5x at 5Y exit -> MUST be FIVE_YEAR_PATH_5X, NOT TERMINAL_5X_PLUS!
    bars = _make_bars([
        (date(2021, 1, 4), 100.0),
        (date(2023, 8, 1), 600.0),
        (date(2026, 1, 5), 350.0),
        (date(2026, 12, 22), 550.0),
    ])
    res_5y = calculate_exact_wealth_cohort(
        symbol="PATHONLY", bars=bars, corporate_actions=[],
        entry_date=date(2021, 1, 4), exit_date=date(2026, 1, 5),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="NSE_BHAVCOPY_RAW",
    )
    assert res_5y["qualifies_terminal_5x"] is False
    assert res_5y["path_5x_classification"] == "FIVE_YEAR_PATH_5X"
    assert res_5y["peak_wealth_multiple"] == 6.0
    assert res_5y["entry_exit_costs_upstox"]["total_charges_inr"] > res_5y["entry_exit_costs_zerodha"]["total_charges_inr"]
    assert res_5y["optional_post_tax_ltcg"]["rate_pct"] == 12.5
    assert res_5y["optional_post_tax_ltcg"]["exemption_inr"] == 125_000.0

    # Informational ~6Y window NEVER qualifies as 5Y multibagger even when ending > 5x!
    res_info = calculate_exact_wealth_cohort(
        symbol="PATHONLY", bars=bars, corporate_actions=[],
        entry_date=date(2021, 1, 4), exit_date=date(2026, 12, 22),
        cohort_type="INFO_ONLY_2021_TO_LATEST", price_basis="NSE_BHAVCOPY_RAW",
        is_informational_non_5y=True,
    )
    assert res_info["qualifies_terminal_5x"] is False
    assert res_info["path_5x_classification"] == "INFO_ONLY_NON_5Y"
    assert res_info["terminal_tier"] == "INFO_ONLY_NON_5Y"


def test_renamed_entity_continuity_and_pit_broadcast_date_guard() -> None:
    """9 & 15: Canonical ISIN continuity across symbol renames + PIT queries strictly filter by broadcast_date (never period_end_date)."""
    eng = create_engine("sqlite:///:memory:")
    for tbl in (MbCompanyMaster.__table__, MbSymbolHistory.__table__, MbFilingInventory.__table__):
        tbl.create(eng)
    TestSess = sessionmaker(bind=eng)

    with TestSess() as s:
        s.add(MbCompanyMaster(
            company_id="INE200A01026",
            isin="INE200A01026",
            current_symbol="GVT&D",
            legal_name="GE Vernova T&D India Limited",
            historical_symbols_json='["ALSTOMT&D", "GET&D"]',
        ))
        s.add(MbSymbolHistory(
            company_id="INE200A01026",
            event_type="SYMBOL_CHANGE",
            old_symbol="GET&D",
            new_symbol="GVT&D",
            effective_date=date(2024, 11, 22),
            broadcast_date=date(2024, 11, 22),
        ))
        # Q3 Dec 2020 result: period_end = 2020-12-31, but publicly broadcast on 2021-02-05!
        # On as_of_date = 2021-01-01, it MUST NOT be visible! On 2021-02-05, it IS visible!
        s.add(MbFilingInventory(
            company_id="INE200A01026",
            filing_type="FINANCIAL_RESULT_LEGACY",
            period_end_date=date(2020, 12, 31),
            broadcast_date=date(2021, 2, 5),
            consolidated="Standalone",
            source_endpoint="corporates-financial-results",
        ))
        s.commit()

        assert len(query_filings_strictly_pit(s, company_id="INE200A01026", as_of_date=date(2021, 1, 1))) == 0
        assert len(query_filings_strictly_pit(s, company_id="INE200A01026", as_of_date=date(2021, 2, 5))) == 1


def test_split_isin_change_bhavcopy_matcher() -> None:
    """Verify face-value split ISIN change (e.g. MAZDOCK INE249Z01012 -> INE249Z01020) resolves via 9-char SEBI prefix."""
    from app.multibagger.step1_service import _lookup_bhav_row

    bhav_2021 = {
        "by_isin": {"INE249Z01012": {"symbol": "MAZDOCK", "close": 227.65, "isin": "INE249Z01012"}},
        "by_isin9": {"INE249Z01": {"symbol": "MAZDOCK", "close": 227.65, "isin": "INE249Z01012"}},
        "by_sym": {"MAZDOCK": {"symbol": "MAZDOCK", "close": 227.65, "isin": "INE249Z01012"}},
    }
    hit = _lookup_bhav_row(bhav_2021, isin="INE249Z01020", symbol="MAZDOCK")
    assert hit is not None
    assert hit["close"] == 227.65
    assert hit["isin"] == "INE249Z01012"


def test_incremental_ca_ratio_handles_stacked_multi_ca_and_terp_rights() -> None:
    """Prove incremental ratio catches VBL/IOC stacked bonuses AND M&MFIN TERP-adjusted rights without double-adjustment."""
    from app.multibagger.ca_proofs import verify_ca_incremental_ratio

    # VBL Bonus 1:2 (1.5x) followed later by 5.0x splits -> ratio_pre=7.5014, ratio_ex=5.0003 => incremental=1.5002
    vbl_proof = verify_ca_incremental_ratio(
        action_type="BONUS",
        raw_bhav_pre=1100.45,
        upstox_pre=146.70,
        raw_bhav_ex=733.05,
        upstox_ex=146.60,
        expected_multiplier=1.5,
    )
    assert vbl_proof["proven_included_in_upstox"] is True
    assert abs(vbl_proof["effective_upstox_adj_factor"] - 1.5) < 0.01

    # M&MFIN Rights 1:1 @ Rs 50 -> exact TERP adjustment 1.6402 in Upstox
    mm_proof = verify_ca_incremental_ratio(
        action_type="RIGHTS",
        raw_bhav_pre=227.90,
        upstox_pre=138.95,
        raw_bhav_ex=153.85,
        upstox_ex=153.85,
    )
    assert mm_proof["proven_included_in_upstox"] is True
    assert abs(mm_proof["effective_upstox_adj_factor"] - 1.6402) < 0.005

    # Reconstructing M&MFIN pre-rights entry from Upstox restores true ₹227.90 (not TERP ₹138.95)
    up_bars = _make_bars([
        (date(2020, 7, 21), 138.95),
        (date(2020, 7, 22), 153.85),
        (date(2025, 7, 21), 300.0),
    ])
    cas = [
        CorporateActionEvent(
            ex_date=date(2020, 7, 22),
            action_type="RIGHTS",
            ratio_numerator=1.0,
            ratio_denominator=1.0,
            rights_offer_price=50.0,
            included_in_upstox_price=True,
            upstox_adj_factor=mm_proof["effective_upstox_adj_factor"],
        )
    ]
    res = calculate_exact_wealth_cohort(
        symbol="M&MFIN", bars=up_bars, corporate_actions=cas,
        entry_date=date(2020, 7, 21), exit_date=date(2025, 7, 21),
        cohort_type="WINDOW_A_2021_TO_2026_EXACT_5Y", price_basis="UPSTOX_SPLIT_BONUS_ADJUSTED",
    )
    assert abs(res["entry_price_actual"] - 227.90) < 0.15


def test_unlinked_demerger_is_excluded_and_linked_demerger_prevents_false_crash() -> None:
    """Unadjusted demerger without linked successor MUST return DEMERGER_UNVALUED_EXCLUDED (never false crash)."""
    bars = _make_bars([
        (date(2016, 1, 1), 195.0),
        (date(2016, 3, 14), 155.0),
        (date(2016, 3, 15), 44.0),   # CGPOWER drops -71.6% ex-CROMPTON demerger
        (date(2021, 1, 1), 44.45),
    ])
    # 1. Without linked successor -> MUST be excluded!
    res_excl = calculate_exact_wealth_cohort(
        symbol="CGPOWER", bars=bars,
        corporate_actions=[CorporateActionEvent(ex_date=date(2016, 3, 15), action_type="DEMERGER", included_in_upstox_price=False)],
        entry_date=date(2016, 1, 1), exit_date=date(2021, 1, 1),
        cohort_type="EARLIER_5Y_2016_2021", price_basis="UPSTOX_SPLIT_BONUS_ADJUSTED",
    )
    assert res_excl["status_code"] == "DEMERGER_UNVALUED_EXCLUDED"

    # 2. With linked successor CROMPTON (1:1, ₹125 at listing -> ₹381.45 at exit) -> positive ~2.18x, NO false -71% crash!
    succ_bars = {date(2016, 5, 13): 125.0, date(2021, 1, 1): 381.45}
    res_ok = calculate_exact_wealth_cohort(
        symbol="CGPOWER", bars=bars,
        corporate_actions=[
            CorporateActionEvent(
                ex_date=date(2016, 3, 15),
                action_type="DEMERGER",
                ratio_numerator=1.0,
                ratio_denominator=1.0,
                included_in_upstox_price=False,
                demerger_successor_symbol="CROMPTON",
                demerger_successor_exit_price=381.45,
                demerger_successor_bars=succ_bars,
            )
        ],
        entry_date=date(2016, 1, 1), exit_date=date(2021, 1, 1),
        cohort_type="EARLIER_5Y_2016_2021", price_basis="UPSTOX_SPLIT_BONUS_ADJUSTED",
    )
    assert res_ok["status_code"] == "COMPLETE"
    assert res_ok["terminal_wealth_multiple"] > 2.10
    assert res_ok["max_interim_drawdown_pct"] > -25.0  # No false -71.6% demerger drawdown!

