"""Date-effective Indian Options Statutory & Brokerage Cost Engine.

Implements authoritative NSE Equity Index / Stock Options transaction cost schedules
across historical Finance Act epochs using exact Decimal arithmetic and ROUND_HALF_UP financial rounding.
Follows the official Upstox options brokerage schedule, NSE circulars, and SEBI regulations.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal


COST_MODEL_VERSION = "upstox_nse_options_effective_v3"

# Standard Indian contract-note financial rounding: 2 decimal places (paise) with ROUND_HALF_UP
PAISE = Decimal("0.01")


def _quantize_paise(val: Decimal) -> Decimal:
    return val.quantize(PAISE, rounding=ROUND_HALF_UP)


def get_historical_options_tax_rates(session_date: date) -> dict[str, Any]:
    """Return the statutory NSE Options tax rates in effect on `session_date`.

    Authoritative Indian Options Statutory Epochs:
    1. STT on Sell-Side Premium:
       - Pre-2023-04-01: 0.05%
       - 2023-04-01 to 2024-09-30 (Finance Act 2023): 0.0625%
       - 2024-10-01 to 2026-03-31 (Finance (No. 2) Act 2024): 0.10%
       - 2026-04-01 onwards: 0.15%

    2. NSE Options Transaction Charges (on premium turnover of each leg):
       - Pre-2023-04-01: 0.053% (₹53 per lakh)
       - 2023-04-01 to 2024-03-31: 0.050% (₹50 per lakh)
       - 2024-04-01 to 2024-09-30: 0.0495% (₹49.50 per lakh)
       - 2024-10-01 to 2026-02-28: 0.03503% (₹35.03 per lakh, NSE True-to-label circular)
       - 2026-03-01 onwards: 0.03553% (Upstox-published combined schedule)

    3. IPFT Contribution (Investor Protection Fund Trust):
       - Pre-2023-04-01: ₹0.01 per crore (1e-9 multiplier)
       - 2023-04-01 to 2026-02-28: ₹50 per crore = ₹0.50 per lakh (5e-6 multiplier = 0.0005%)
       - 2026-03-01 onwards: ₹0.01 per crore (1e-9 multiplier)

    4. Stamp Duty (Buy Leg Only):
       - 0.003% (3e-5 multiplier) on buy-side option premium turnover.

    5. SEBI Regulatory Turnover Fee:
       - ₹10 per crore (1e-6 multiplier = 0.0001%) on applicable premium turnover.

    6. GST:
       - 18% on (Brokerage + Exchange Transaction Charges + IPFT Charges).
       - STT, Stamp Duty, and SEBI charges are strictly excluded from the GST base.
    """
    if not isinstance(session_date, date):
        raise TypeError(f"session_date must be a datetime.date instance, got {type(session_date)} ({session_date!r})")

    # 1. STT Rate on Sell Leg
    if session_date < date(2023, 4, 1):
        stt_sell_decimal = Decimal("0.0005")  # 0.05%
        stt_epoch = "Pre-Apr 2023 (0.05% STT)"
    elif session_date <= date(2024, 9, 30):
        stt_sell_decimal = Decimal("0.000625")  # 0.0625%
        stt_epoch = "Apr 2023 – Sep 2024 (Finance Act 2023 0.0625% STT)"
    elif session_date <= date(2026, 3, 31):
        stt_sell_decimal = Decimal("0.0010")  # 0.10%
        stt_epoch = "Oct 2024 – Mar 2026 (Finance Act 2024 0.10% STT)"
    else:
        stt_sell_decimal = Decimal("0.0015")  # 0.15%
        stt_epoch = "Apr 2026 onwards (0.15% Options STT)"

    # 2. NSE Exchange Transaction Rate
    if session_date < date(2023, 4, 1):
        exchange_decimal = Decimal("0.00053")  # 0.053%
    elif session_date <= date(2024, 3, 31):
        exchange_decimal = Decimal("0.00050")  # 0.050%
    elif session_date <= date(2024, 9, 30):
        exchange_decimal = Decimal("0.000495")  # 0.0495%
    elif session_date <= date(2026, 2, 28):
        exchange_decimal = Decimal("0.0003503")  # 0.03503%
    else:
        exchange_decimal = Decimal("0.0003553")  # 0.03553%

    # 3. IPFT Rate
    if session_date < date(2023, 4, 1):
        # ₹0.01 per crore = 1e-9 of turnover
        ipft_decimal = Decimal("0.000000001")
    elif session_date <= date(2026, 2, 28):
        # ₹50 per crore = ₹0.50 per lakh = 5e-6 of turnover (0.0005%)
        ipft_decimal = Decimal("0.000005")
    else:
        # ₹0.01 per crore = 1e-9 of turnover
        ipft_decimal = Decimal("0.000000001")

    stamp_duty_decimal = Decimal("0.00003")  # 0.003%
    sebi_decimal = Decimal("0.000001")  # ₹10 per crore = 0.0001%
    gst_decimal = Decimal("0.18")  # 18%

    return {
        "session_date": session_date.isoformat(),
        "epoch": stt_epoch,
        "stt_sell_decimal": stt_sell_decimal,
        "exchange_decimal": exchange_decimal,
        "ipft_decimal": ipft_decimal,
        "stamp_duty_decimal": stamp_duty_decimal,
        "sebi_decimal": sebi_decimal,
        "gst_decimal": gst_decimal,
        "stt_sell_pct": float(stt_sell_decimal * 100),
        "exchange_turnover_pct": float(exchange_decimal * 100),
        "ipft_pct": float(ipft_decimal * 100),
        "stamp_duty_buy_pct": 0.003,
        "sebi_charges_pct": 0.0001,
        "gst_pct": 18.0,
    }


def calculate_options_leg_costs(
    execution_date: date,
    execution_price: float | Decimal,
    quantity: int,
    side: Literal["BUY", "SELL"],
    brokerage_per_order: float | Decimal = 20.0,
    num_orders: int = 1,
) -> dict[str, Any]:
    """Calculate statutory charges and brokerage for a single executed option order leg using Decimal ROUND_HALF_UP."""
    rates = get_historical_options_tax_rates(execution_date)
    is_buy = side.upper() == "BUY"

    qty = max(0, int(quantity))
    price_d = max(Decimal("0.0"), Decimal(str(execution_price)))
    turnover_d = _quantize_paise(price_d * Decimal(qty))

    num_ord = max(1, int(num_orders))
    brokerage_d = _quantize_paise(Decimal(str(brokerage_per_order)) * Decimal(num_ord))

    # Stamp duty applies strictly to the BUY leg on option premium turnover
    stamp_duty_d = _quantize_paise(turnover_d * rates["stamp_duty_decimal"]) if is_buy else Decimal("0.00")

    # STT applies strictly to the SELL leg on option premium turnover
    stt_d = _quantize_paise(turnover_d * rates["stt_sell_decimal"]) if not is_buy else Decimal("0.00")

    # Exchange transaction charges and IPFT apply to the executed turnover of this leg
    exchange_charges_d = _quantize_paise(turnover_d * rates["exchange_decimal"])
    ipft_raw_d = turnover_d * rates["ipft_decimal"]
    ipft_d = _quantize_paise(ipft_raw_d)

    # SEBI regulatory turnover fee: ₹10 per crore (0.0001% on turnover)
    sebi_fees_d = _quantize_paise(turnover_d * rates["sebi_decimal"])

    # GST: 18% on (Brokerage + Exchange Transaction Charges + IPFT Charges)
    # Do NOT include STT, Stamp Duty, or SEBI fees
    gst_base_d = brokerage_d + exchange_charges_d + ipft_d
    gst_d = _quantize_paise(gst_base_d * rates["gst_decimal"])

    total_costs_d = _quantize_paise(
        brokerage_d + stt_d + exchange_charges_d + ipft_d + sebi_fees_d + stamp_duty_d + gst_d
    )

    return {
        "side": side.upper(),
        "execution_date": execution_date.isoformat(),
        "execution_price": float(price_d),
        "quantity": qty,
        "turnover": float(turnover_d),
        "num_orders": num_ord,
        "brokerage": float(brokerage_d),
        "stt": float(stt_d),
        "exchange_charges": float(exchange_charges_d),
        "ipft": float(ipft_d),
        "ipft_raw": float(ipft_raw_d),
        "sebi_fees": float(sebi_fees_d),
        "stamp_duty": float(stamp_duty_d),
        "gst": float(gst_d),
        "total_costs": float(total_costs_d),
        "decimals": {
            "turnover": turnover_d,
            "brokerage": brokerage_d,
            "stt": stt_d,
            "exchange_charges": exchange_charges_d,
            "ipft": ipft_d,
            "sebi_fees": sebi_fees_d,
            "stamp_duty": stamp_duty_d,
            "gst": gst_d,
            "total_costs": total_costs_d,
        },
        "rates": rates,
    }


def calculate_options_trading_costs_breakdown(
    *args: Any,
    buy_execution_date: date | None = None,
    sell_execution_date: date | None = None,
    buy_execution_price: float | Decimal | None = None,
    sell_execution_price: float | Decimal | None = None,
    quantity: int | None = None,
    brokerage_per_order: float | Decimal = 20.0,
    num_buy_orders: int = 1,
    num_sell_orders: int = 1,
    # Legacy keyword parameters:
    entry_premium: float | Decimal | None = None,
    exit_premium: float | Decimal | None = None,
    session_date: date | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Calculate itemized Indian Options statutory transaction charges & brokerage per executed leg.

    Uses exact Decimal arithmetic with ROUND_HALF_UP financial rounding.
    Supports both named arguments per leg and legacy positional calling.
    """
    eff_buy_price = entry_premium if entry_premium is not None else buy_execution_price
    eff_sell_price = exit_premium if exit_premium is not None else sell_execution_price
    eff_qty = quantity
    eff_buy_date = buy_execution_date or session_date
    eff_sell_date = sell_execution_date or session_date or eff_buy_date
    eff_brokerage = brokerage_per_order

    # Unpack positional arguments if passed
    if args:
        if len(args) >= 1 and isinstance(args[0], (int, float, Decimal)):
            eff_buy_price = args[0]
            if len(args) >= 2 and isinstance(args[1], (int, float, Decimal)):
                eff_sell_price = args[1]
            if len(args) >= 3 and isinstance(args[2], (int, float, Decimal)):
                eff_qty = int(args[2])
            if len(args) >= 4:
                if isinstance(args[3], date):
                    eff_buy_date = args[3]
                    eff_sell_date = args[3]
            if len(args) >= 5:
                if isinstance(args[4], (int, float, Decimal)):
                    eff_brokerage = args[4]
                elif isinstance(args[4], date):
                    eff_sell_date = args[4]
            if len(args) >= 6 and isinstance(args[5], (int, float, Decimal)):
                eff_brokerage = args[5]
        elif len(args) >= 1 and isinstance(args[0], date):
            eff_buy_date = args[0]
            if len(args) >= 2 and isinstance(args[1], date):
                eff_sell_date = args[1]
            if len(args) >= 3 and isinstance(args[2], (int, float, Decimal)):
                eff_buy_price = args[2]
            if len(args) >= 4 and isinstance(args[3], (int, float, Decimal)):
                eff_sell_price = args[3]
            if len(args) >= 5 and isinstance(args[4], (int, float, Decimal)):
                eff_qty = int(args[4])
            if len(args) >= 6 and isinstance(args[5], (int, float, Decimal)):
                eff_brokerage = args[5]

    final_buy_price = Decimal(str(eff_buy_price or 0.0))
    final_sell_price = Decimal(str(eff_sell_price or 0.0))
    final_qty = max(0, int(eff_qty or 0))
    final_buy_date = eff_buy_date or date.today()
    final_sell_date = eff_sell_date or final_buy_date

    # Calculate Buy Leg
    buy_leg = calculate_options_leg_costs(
        execution_date=final_buy_date,
        execution_price=final_buy_price,
        quantity=final_qty,
        side="BUY",
        brokerage_per_order=eff_brokerage,
        num_orders=num_buy_orders,
    )

    # Calculate Sell Leg
    sell_leg = calculate_options_leg_costs(
        execution_date=final_sell_date,
        execution_price=final_sell_price,
        quantity=final_qty,
        side="SELL",
        brokerage_per_order=eff_brokerage,
        num_orders=num_sell_orders,
    )

    b_dec = buy_leg["decimals"]
    s_dec = sell_leg["decimals"]

    buy_turnover_d = b_dec["turnover"]
    sell_turnover_d = s_dec["turnover"]
    total_turnover_d = _quantize_paise(buy_turnover_d + sell_turnover_d)

    brokerage_d = _quantize_paise(b_dec["brokerage"] + s_dec["brokerage"])
    stt_d = s_dec["stt"]
    exchange_charges_d = _quantize_paise(b_dec["exchange_charges"] + s_dec["exchange_charges"])
    ipft_d = _quantize_paise(b_dec["ipft"] + s_dec["ipft"])
    sebi_fees_d = _quantize_paise(b_dec["sebi_fees"] + s_dec["sebi_fees"])
    stamp_duty_d = b_dec["stamp_duty"]
    gst_d = _quantize_paise(b_dec["gst"] + s_dec["gst"])

    other_charges_d = _quantize_paise(
        stt_d + exchange_charges_d + ipft_d + sebi_fees_d + stamp_duty_d + gst_d
    )
    total_costs_d = _quantize_paise(brokerage_d + other_charges_d)

    epoch_desc = (
        buy_leg["rates"]["epoch"]
        if final_buy_date == final_sell_date
        else f"Cross-Epoch: Buy [{final_buy_date.isoformat()}] → Sell [{final_sell_date.isoformat()}]"
    )

    return {
        "epoch": epoch_desc,
        "cost_model_version": COST_MODEL_VERSION,
        "rounding_policy": "DECIMAL_ROUND_HALF_UP_PER_LEG",
        "buy_execution_date": final_buy_date.isoformat(),
        "sell_execution_date": final_sell_date.isoformat(),
        "buy_premium_turnover": float(buy_turnover_d),
        "sell_premium_turnover": float(sell_turnover_d),
        "total_premium_turnover": float(total_turnover_d),
        "buy_brokerage": float(b_dec["brokerage"]),
        "sell_brokerage": float(s_dec["brokerage"]),
        "brokerage": float(brokerage_d),
        "stt": float(stt_d),
        "buy_exchange_charges": float(b_dec["exchange_charges"]),
        "sell_exchange_charges": float(s_dec["exchange_charges"]),
        "exchange_charges": float(exchange_charges_d),
        "buy_ipft": float(b_dec["ipft"]),
        "sell_ipft": float(s_dec["ipft"]),
        "ipft": float(ipft_d),
        "buy_sebi_fees": float(b_dec["sebi_fees"]),
        "sell_sebi_fees": float(s_dec["sebi_fees"]),
        "sebi_fees": float(sebi_fees_d),
        "stamp_duty": float(stamp_duty_d),
        "buy_gst": float(b_dec["gst"]),
        "sell_gst": float(s_dec["gst"]),
        "gst": float(gst_d),
        "other_charges": float(other_charges_d),
        "total_costs": float(total_costs_d),
        "buy_leg": buy_leg,
        "sell_leg": sell_leg,
    }
