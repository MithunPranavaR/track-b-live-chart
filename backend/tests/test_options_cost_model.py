"""Comprehensive Unit & Regression Tests for Upstox Options Cost Engine.

Verifies:
1. Exact Decimal ROUND_HALF_UP financial rounding policy.
2. Boundary half-paise cases (e.g. ₹6.435 -> ₹6.44).
3. The 7 benchmark dates under the corrected NSE transaction and IPFT schedules.
4. The 10 mandatory regression tests for effective-date transitions and multi-order handling.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import pytest

from app.services.options.cost_model import (
    COST_MODEL_VERSION,
    calculate_options_leg_costs,
    calculate_options_trading_costs_breakdown,
    get_historical_options_tax_rates,
    _quantize_paise,
)


def test_cost_model_version():
    assert COST_MODEL_VERSION == "upstox_nse_options_effective_v3"


# ---------------------------------------------------------------------------
# Section 3: Financial Rounding Boundary Verification
# ---------------------------------------------------------------------------
def test_financial_rounding_half_paise_boundary():
    """Verify that half-paise cases round half-up as required by Indian accounting standards."""
    # 6.435 must round up to 6.44 (not 6.43 as with banker's rounding)
    assert _quantize_paise(Decimal("6.435")) == Decimal("6.44")
    assert _quantize_paise(Decimal("6.434")) == Decimal("6.43")
    assert _quantize_paise(Decimal("6.436")) == Decimal("6.44")
    assert _quantize_paise(Decimal("10.15625")) == Decimal("10.16")
    assert _quantize_paise(Decimal("0.065")) == Decimal("0.07")
    assert _quantize_paise(Decimal("0.08125")) == Decimal("0.08")


# ---------------------------------------------------------------------------
# Section 1 & 4: Benchmark Dates Under Corrected Schedule
# ---------------------------------------------------------------------------
def test_options_cost_2023_06_15_corrected_schedule():
    """15 June 2023: 0.0625% STT, corrected 0.050% NSE transaction charge, ₹50/crore IPFT."""
    d = date(2023, 6, 15)
    rates = get_historical_options_tax_rates(d)
    assert rates["stt_sell_pct"] == pytest.approx(0.0625)
    # Corrected rate: 0.050% (₹50 per lakh)
    assert rates["exchange_turnover_pct"] == pytest.approx(0.050)
    assert rates["ipft_pct"] == pytest.approx(0.0005)  # ₹50 per crore = 0.0005%

    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res["brokerage"] == 40.0
    assert res["stt"] == 10.16
    assert res["stamp_duty"] == 0.39
    # Buy exchange: 13,000 * 0.00050 = 6.50; Sell exchange: 16,250 * 0.00050 = 8.125 -> 8.13; Total = 14.63
    assert res["buy_exchange_charges"] == 6.50
    assert res["sell_exchange_charges"] == 8.13
    assert res["exchange_charges"] == 14.63
    assert res["buy_ipft"] == 0.07
    assert res["sell_ipft"] == 0.08
    assert res["ipft"] == 0.15
    assert res["sebi_fees"] == 0.03
    # GST: Buy (18% of 26.57 = 4.78) + Sell (18% of 28.21 = 5.08) = 9.86
    assert res["buy_gst"] == 4.78
    assert res["sell_gst"] == 5.08
    assert res["gst"] == 9.86
    # Total costs: 40.00 + 10.16 + 14.63 + 0.15 + 0.03 + 0.39 + 9.86 = 75.22
    assert res["total_costs"] == 75.22
    assert res["total_costs"] == round(
        res["brokerage"] + res["stt"] + res["exchange_charges"] + res["ipft"] + res["sebi_fees"] + res["stamp_duty"] + res["gst"], 2
    )


def test_options_cost_2024_08_15_half_paise_quantization():
    """15 August 2024: 0.0495% NSE transaction charge produces 6.435 -> rounds to 6.44."""
    d = date(2024, 8, 15)
    rates = get_historical_options_tax_rates(d)
    assert rates["stt_sell_pct"] == pytest.approx(0.0625)
    assert rates["exchange_turnover_pct"] == pytest.approx(0.0495)
    assert rates["ipft_pct"] == pytest.approx(0.0005)

    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res["brokerage"] == 40.0
    assert res["stt"] == 10.16
    assert res["stamp_duty"] == 0.39
    # 13,000 * 0.000495 = 6.435 -> strictly 6.44 under ROUND_HALF_UP!
    assert res["buy_exchange_charges"] == 6.44
    assert res["sell_exchange_charges"] == 8.04
    assert res["exchange_charges"] == 14.48
    assert res["ipft"] == 0.15
    assert res["sebi_fees"] == 0.03
    # GST: Buy (18% of 26.51 = 4.77) + Sell (18% of 28.12 = 5.06) = 9.83
    assert res["gst"] == 9.83
    assert res["total_costs"] == 75.04


def test_options_cost_2025_01_15():
    d = date(2025, 1, 15)
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res["brokerage"] == 40.0
    assert res["stt"] == 16.25
    assert res["stamp_duty"] == 0.39
    assert res["exchange_charges"] == 10.24
    assert res["ipft"] == 0.15
    assert res["sebi_fees"] == 0.03
    assert res["gst"] == 9.07
    assert res["total_costs"] == 76.13


def test_options_cost_2026_02_15():
    d = date(2026, 2, 15)
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res["total_costs"] == 76.13


def test_options_cost_2026_03_15():
    d = date(2026, 3, 15)
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res["brokerage"] == 40.0
    assert res["stt"] == 16.25
    assert res["exchange_charges"] == 10.39
    assert res["ipft"] == 0.00
    assert res["sebi_fees"] == 0.03
    assert res["stamp_duty"] == 0.39
    assert res["gst"] == 9.07
    assert res["total_costs"] == 76.13


def test_options_cost_2026_04_15():
    d = date(2026, 4, 15)
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res["brokerage"] == 40.0
    assert res["stt"] == 24.38
    assert res["exchange_charges"] == 10.39
    assert res["ipft"] == 0.00
    assert res["sebi_fees"] == 0.03
    assert res["stamp_duty"] == 0.39
    assert res["gst"] == 9.07
    assert res["total_costs"] == 84.26


def test_options_cross_epoch_overnight_trade():
    buy_date = date(2026, 3, 31)
    sell_date = date(2026, 4, 1)

    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=buy_date,
        sell_execution_date=sell_date,
        brokerage_per_order=20.0,
    )
    assert res["brokerage"] == 40.0
    assert res["stt"] == 24.38  # 0.15% STT on 1 April sell date
    assert res["exchange_charges"] == 10.39
    assert res["ipft"] == 0.00
    assert res["sebi_fees"] == 0.03
    assert res["stamp_duty"] == 0.39
    assert res["gst"] == 9.07
    assert res["total_costs"] == 84.26
    assert res["total_costs"] == round(res["buy_leg"]["total_costs"] + res["sell_leg"]["total_costs"], 2)


# ---------------------------------------------------------------------------
# Section 4: The 10 Mandatory Regression Tests
# ---------------------------------------------------------------------------
def test_regression_1_boundary_2023_03_31_vs_2023_04_01():
    """Test 1: 31 March 2023 (0.053% NSE, ₹0.01/cr IPFT, 0.05% STT) vs 1 April 2023 (0.050% NSE, ₹50/cr IPFT, 0.0625% STT)."""
    r_old = get_historical_options_tax_rates(date(2023, 3, 31))
    r_new = get_historical_options_tax_rates(date(2023, 4, 1))

    assert r_old["stt_sell_pct"] == pytest.approx(0.05)
    assert r_old["exchange_turnover_pct"] == pytest.approx(0.053)
    assert r_old["ipft_pct"] == pytest.approx(1e-7)  # ₹0.01 per crore

    assert r_new["stt_sell_pct"] == pytest.approx(0.0625)
    assert r_new["exchange_turnover_pct"] == pytest.approx(0.050)
    assert r_new["ipft_pct"] == pytest.approx(0.0005)  # ₹50 per crore


def test_regression_2_boundary_2024_03_31_vs_2024_04_01():
    """Test 2: 31 March 2024 (0.050% NSE) vs 1 April 2024 (0.0495% NSE)."""
    r_old = get_historical_options_tax_rates(date(2024, 3, 31))
    r_new = get_historical_options_tax_rates(date(2024, 4, 1))

    assert r_old["exchange_turnover_pct"] == pytest.approx(0.050)
    assert r_new["exchange_turnover_pct"] == pytest.approx(0.0495)


def test_regression_3_boundary_2024_09_30_vs_2024_10_01():
    """Test 3: 30 September 2024 (0.0625% STT, 0.0495% NSE) vs 1 October 2024 (0.10% STT, 0.03503% NSE)."""
    r_old = get_historical_options_tax_rates(date(2024, 9, 30))
    r_new = get_historical_options_tax_rates(date(2024, 10, 1))

    assert r_old["stt_sell_pct"] == pytest.approx(0.0625)
    assert r_old["exchange_turnover_pct"] == pytest.approx(0.0495)

    assert r_new["stt_sell_pct"] == pytest.approx(0.10)
    assert r_new["exchange_turnover_pct"] == pytest.approx(0.03503)


def test_regression_4_boundary_2026_02_28_vs_2026_03_01():
    """Test 4: 28 February 2026 (0.03503% NSE, ₹50/cr IPFT) vs 1 March 2026 (0.03553% NSE, ₹0.01/cr IPFT)."""
    r_old = get_historical_options_tax_rates(date(2026, 2, 28))
    r_new = get_historical_options_tax_rates(date(2026, 3, 1))

    assert r_old["exchange_turnover_pct"] == pytest.approx(0.03503)
    assert r_old["ipft_pct"] == pytest.approx(0.0005)

    assert r_new["exchange_turnover_pct"] == pytest.approx(0.03553)
    assert r_new["ipft_pct"] == pytest.approx(1e-7)


def test_regression_5_boundary_2026_03_31_vs_2026_04_01():
    """Test 5: 31 March 2026 (0.10% STT) vs 1 April 2026 (0.15% STT)."""
    r_old = get_historical_options_tax_rates(date(2026, 3, 31))
    r_new = get_historical_options_tax_rates(date(2026, 4, 1))

    assert r_old["stt_sell_pct"] == pytest.approx(0.10)
    assert r_new["stt_sell_pct"] == pytest.approx(0.15)


def test_regression_6_buy_sell_opposite_sides_of_boundary():
    """Test 6: Buy on 31 March 2023 (0.053% NSE, ₹0.01/cr IPFT) and sell on 1 April 2023 (0.050% NSE, 0.0625% STT)."""
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=date(2023, 3, 31),
        sell_execution_date=date(2023, 4, 1),
        brokerage_per_order=20.0,
    )
    assert res["buy_leg"]["exchange_charges"] == 6.89  # 13,000 * 0.00053 = 6.89
    assert res["buy_leg"]["ipft"] == 0.00  # ₹0.01/cr rounds to 0.00
    assert res["sell_leg"]["exchange_charges"] == 8.13  # 16,250 * 0.00050 = 8.125 -> 8.13
    assert res["sell_leg"]["stt"] == 10.16  # 16,250 * 0.000625 = 10.16
    assert res["total_costs"] == round(res["buy_leg"]["total_costs"] + res["sell_leg"]["total_costs"], 2)


def test_regression_7_same_date_execution():
    """Test 7: Buy and sell both executed on the same date."""
    d = date(2025, 6, 10)
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=150.0,
        sell_execution_price=180.0,
        quantity=130,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res["buy_execution_date"] == res["sell_execution_date"] == "2025-06-10"
    assert res["brokerage"] == 40.0
    assert res["total_costs"] > 40.0


def test_regression_8_multiple_executed_orders():
    """Test 8: Multiple executed orders scaling brokerage and GST proportionally."""
    d = date(2025, 1, 15)
    # 3 buy orders (scaling in) and 2 sell orders (scaling out)
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
        num_buy_orders=3,
        num_sell_orders=2,
    )
    # Total brokerage = 20 * (3 + 2) = ₹100.00
    assert res["buy_brokerage"] == 60.0
    assert res["sell_brokerage"] == 40.0
    assert res["brokerage"] == 100.0
    # GST scales with the increased brokerage
    assert res["gst"] > 16.0
    assert res["total_costs"] == round(res["buy_leg"]["total_costs"] + res["sell_leg"]["total_costs"], 2)


def test_regression_9_zero_and_invalid_inputs():
    """Test 9: Zero quantity and edge cases."""
    d = date(2025, 1, 15)
    # Zero quantity
    res_zero = calculate_options_trading_costs_breakdown(
        buy_execution_price=200.0,
        sell_execution_price=250.0,
        quantity=0,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    assert res_zero["buy_premium_turnover"] == 0.0
    assert res_zero["sell_premium_turnover"] == 0.0
    assert res_zero["stt"] == 0.0
    assert res_zero["stamp_duty"] == 0.0
    assert res_zero["exchange_charges"] == 0.0
    # Brokerage still billed for executed order routing
    assert res_zero["brokerage"] == 40.0
    assert res_zero["total_costs"] == round(40.0 + (40.0 * 0.18), 2)  # 40 + 7.20 GST = 47.20


def test_regression_10_rounding_invariants_and_net_pnl():
    """Test 10: Strict mathematical reconciliation: Total Costs == sum(components) and Net == Gross - Costs."""
    d = date(2026, 11, 11)
    res = calculate_options_trading_costs_breakdown(
        buy_execution_price=150.50,
        sell_execution_price=217.75,
        quantity=65,
        buy_execution_date=d,
        sell_execution_date=d,
        brokerage_per_order=20.0,
    )
    # Verify strict equality
    component_sum = round(
        res["brokerage"]
        + res["stt"]
        + res["exchange_charges"]
        + res["ipft"]
        + res["sebi_fees"]
        + res["stamp_duty"]
        + res["gst"],
        2,
    )
    assert res["total_costs"] == component_sum

    # Gross & Net PnL check
    gross_pnl = round((217.75 - 150.50) * 65, 2)
    net_pnl = round(gross_pnl - res["total_costs"], 2)
    assert round(net_pnl + res["total_costs"], 2) == gross_pnl
