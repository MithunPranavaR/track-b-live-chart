"""Authoritative Indian Cash Equity Delivery Transaction Cost Model.

Supports broker-specific profiles (Upstox, Zerodha, Custom) and historical
effective-dated NSE transaction fee and IPFT schedules:
- Prior to 2024-04-01:
    * NSE Transaction: 0.00345% (₹345 / crore)
    * IPFT: 0.0001% (₹10 / crore)
- 2024-04-01 to 2024-09-30:
    * NSE Transaction: 0.00322% (₹322 / crore)
    * IPFT: 0.0001% (₹10 / crore)
- 2024-10-01 to 2026-02-28:
    * NSE Transaction: 0.00297% (₹297 / crore)
    * IPFT: 0.0001% (₹10 / crore)
- 2026-03-01 onwards (NSE Circular NSE/F&A/66731):
    * NSE Transaction: 0.0030699% (₹306.99 / crore)
    * IPFT: 0.0000001% (₹0.01 / crore)
    * Combined outflow: 0.0030700% (₹307.00 / crore)

Broker Profiles:
- UPSTOX:
    * Brokerage: Flat ₹20 per executed delivery order (or 2.5% whichever lower, capped at ₹20)
    * DP Charges on Sell: ₹20.00 + 18% GST = ₹23.60 per scrip per day
    * GST Base: 18% on (Brokerage + Exchange txn charges + SEBI fees + IPFT + DP base)
- ZERODHA:
    * Brokerage: ₹0 for equity delivery
    * DP Charges on Sell: ₹13.00 + 18% GST = ₹15.34 inclusive per scrip per day
    * GST Base: 18% on (Brokerage + Exchange txn charges + SEBI fees)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("market_lab.swing.cost_model")


def parse_trade_date(trade_date: date | datetime | str | None) -> date:
    """Safely parse trade date into a date object."""
    if trade_date is None:
        return date.today()
    if isinstance(trade_date, date) and not isinstance(trade_date, datetime):
        return trade_date
    if isinstance(trade_date, datetime):
        return trade_date.date()
    if isinstance(trade_date, str):
        try:
            return datetime.fromisoformat(trade_date[:10]).date()
        except Exception:
            return date.today()
    return date.today()


def get_nse_charge_components(trade_date: date | datetime | str | None = None) -> Tuple[float, float]:
    """Return effective (nse_txn_rate, ipft_rate) for the given trade date.

    Exact reconciliation:
    - Pre-March 2026: IPFT is ₹10 / crore (0.0001000%), with tiered txn rates.
    - March 1, 2026 onwards: Txn is ₹306.99 / crore (0.0030699%), IPFT is ₹0.01 / crore (0.0000001%).
      Total outflow = 0.0030700% (₹307 / crore).
    """
    d = parse_trade_date(trade_date)

    if d < date(2024, 4, 1):
        return 0.0000345, 0.0000010  # 0.00345% txn, ₹10/cr IPFT
    elif d <= date(2024, 9, 30):
        return 0.0000322, 0.0000010  # 0.00322% txn, ₹10/cr IPFT
    elif d <= date(2026, 2, 28):
        return 0.0000297, 0.0000010  # 0.00297% txn, ₹10/cr IPFT
    else:
        # Effective 1 March 2026
        return 0.000030699, 0.000000001  # ₹306.99/cr txn, ₹0.01/cr IPFT -> sum = ₹307/cr (0.00307%)


def get_nse_transaction_charge_rate(trade_date: date | datetime | str | None = None) -> float:
    """Return effective NSE transaction fee rate (excluding IPFT) for backward compatibility."""
    txn_rate, _ = get_nse_charge_components(trade_date)
    return txn_rate


def get_nse_combined_rate(trade_date: date | datetime | str | None = None) -> float:
    """Return combined NSE transaction + IPFT rate."""
    txn_rate, ipft_rate = get_nse_charge_components(trade_date)
    return txn_rate + ipft_rate


@dataclass(frozen=True)
class SingleLegCost:
    turnover: float
    brokerage: float
    stt: float
    stamp_duty: float
    exchange_turnover_charges: float
    ipft_charges: float
    sebi_charges: float
    gst: float
    dp_charges: float
    slippage: float
    total_cost: float
    broker_name: str = "UPSTOX"
    effective_rate_nse: float = 0.000030699
    effective_rate_ipft: float = 0.000000001

    def to_dict(self) -> dict[str, Any]:
        return {
            "turnover": round(self.turnover, 2),
            "brokerage": round(self.brokerage, 2),
            "stt": round(self.stt, 2),
            "stamp_duty": round(self.stamp_duty, 2),
            "exchange_turnover_charges": round(self.exchange_turnover_charges, 2),
            "ipft_charges": round(self.ipft_charges, 4),
            "sebi_charges": round(self.sebi_charges, 2),
            "gst": round(self.gst, 2),
            "dp_charges": round(self.dp_charges, 2),
            "slippage": round(self.slippage, 2),
            "total_cost": round(self.total_cost, 2),
            "broker_name": self.broker_name,
            "effective_rate_nse": self.effective_rate_nse,
            "effective_rate_ipft": self.effective_rate_ipft,
        }


@dataclass(frozen=True)
class DeliveryCostBreakdown:
    buy_turnover: float
    sell_turnover: float
    gross_pnl: float
    brokerage: float
    stt: float
    stamp_duty: float
    exchange_charges: float
    ipft_charges: float
    sebi_charges: float
    gst: float
    dp_charges: float
    slippage: float
    total_costs: float
    net_pnl: float
    broker_name: str = "UPSTOX"

    def to_dict(self) -> dict[str, Any]:
        return {
            "buy_turnover": round(self.buy_turnover, 2),
            "sell_turnover": round(self.sell_turnover, 2),
            "gross_pnl": round(self.gross_pnl, 2),
            "brokerage": round(self.brokerage, 2),
            "stt": round(self.stt, 2),
            "stamp_duty": round(self.stamp_duty, 2),
            "exchange_charges": round(self.exchange_charges, 2),
            "ipft_charges": round(self.ipft_charges, 4),
            "sebi_charges": round(self.sebi_charges, 2),
            "gst": round(self.gst, 2),
            "dp_charges": round(self.dp_charges, 2),
            "slippage": round(self.slippage, 2),
            "total_costs": round(self.total_costs, 2),
            "net_pnl": round(self.net_pnl, 2),
            "broker_name": self.broker_name,
        }


class DeliveryCostModel:
    """Calculates comprehensive, effective-dated transaction costs for Indian cash equities."""

    def __init__(
        self,
        broker_name: str = "UPSTOX",
        delivery_brokerage_per_order: float | None = None,
        dp_charge_per_scrip: float | None = None,
        default_slippage_pct: float = 0.0005,  # 0.05%
    ):
        self.broker_name = broker_name.upper()
        self.default_slippage_pct = default_slippage_pct

        # Statutory standard rates (NSE)
        self.stt_rate = 0.001  # 0.10% on both buy & sell delivery
        self.stamp_duty_rate = 0.00015  # 0.015% on buy turnover only
        self.sebi_rate = 0.000001  # ₹10 per crore (0.0001%)
        self.gst_rate = 0.18  # 18% GST

        # Broker-specific configurations
        if self.broker_name == "ZERODHA":
            # Zerodha: ₹0 delivery brokerage, ₹13.00 + 18% GST = ₹15.34 DP charge inclusive per scrip on sell
            self.brokerage_per_order = 0.0 if delivery_brokerage_per_order is None else delivery_brokerage_per_order
            self.dp_charge_base = 13.00 if dp_charge_per_scrip is None else dp_charge_per_scrip
            self.dp_charge_total = round(self.dp_charge_base * (1.0 + self.gst_rate), 2)  # ₹15.34
        else:
            # Upstox (default): ₹20 flat per executed delivery order, ₹20 base DP charge + 18% GST = ₹23.60
            self.brokerage_per_order = 20.0 if delivery_brokerage_per_order is None else delivery_brokerage_per_order
            self.dp_charge_base = 20.0 if dp_charge_per_scrip is None else dp_charge_per_scrip
            self.dp_charge_total = round(self.dp_charge_base * (1.0 + self.gst_rate), 2)  # ₹23.60

    def calculate_delivery_cost(
        self,
        quantity: int,
        entry_price: float,
        exit_price: float | None = None,
        is_exit: bool = False,
        trade_date: date | datetime | str | None = None,
        slippage_pct: float | None = None,
    ) -> SingleLegCost:
        """Calculate itemized costs for a single order leg (BUY entry or SELL exit)."""
        price = exit_price if (is_exit and exit_price is not None) else entry_price
        turnover = price * quantity
        if quantity <= 0 or price <= 0:
            return SingleLegCost(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, self.broker_name)

        eff_slip_pct = slippage_pct if slippage_pct is not None else self.default_slippage_pct
        slippage = turnover * eff_slip_pct

        # 1. Brokerage
        brokerage = self.brokerage_per_order

        # 2. STT: 0.1% on buy and 0.1% on sell delivery
        stt = turnover * self.stt_rate

        # 3. Stamp duty: 0.015% on buyer side only
        stamp_duty = turnover * self.stamp_duty_rate if not is_exit else 0.0

        # 4. Exchange transaction charges & IPFT (effective-dated)
        nse_txn_rate, ipft_rate = get_nse_charge_components(trade_date)
        exchange_charges = turnover * nse_txn_rate
        ipft_charges = turnover * ipft_rate

        # 5. SEBI turnover fee (₹10/crore = 0.0001%)
        sebi_charges = turnover * self.sebi_rate

        # 6. DP charges & GST: Broker-specific treatment
        if self.broker_name == "ZERODHA":
            # In Zerodha contract notes:
            # - Brokerage is ₹0
            # - GST is 18% on (Exchange charges + SEBI charges)
            # - DP charge is ₹15.34 (inclusive of 18% GST: ₹13 base + ₹2.34 GST)
            dp_charges = self.dp_charge_total if is_exit else 0.0
            gst_base = brokerage + exchange_charges + sebi_charges
            gst = gst_base * self.gst_rate
        else:
            # Upstox:
            # - Brokerage is ₹20 flat per executed delivery order
            # - DP charge is ₹20.00 base + 18% GST (₹3.60) = ₹23.60 inclusive on sell
            # - Contract note GST applies to: brokerage (₹20) + exchange txn charges + sebi charges + ipft charges
            # - The DP charge of ₹23.60 is already inclusive of its own 18% GST, so DP GST is not double-added
            dp_charges = self.dp_charge_total if is_exit else 0.0
            gst_base = brokerage + exchange_charges + sebi_charges + ipft_charges
            gst = gst_base * self.gst_rate

        total_cost = (
            brokerage
            + stt
            + stamp_duty
            + exchange_charges
            + ipft_charges
            + sebi_charges
            + dp_charges
            + gst
            + slippage
        )

        return SingleLegCost(
            turnover=round(turnover, 2),
            brokerage=round(brokerage, 2),
            stt=round(stt, 2),
            stamp_duty=round(stamp_duty, 2),
            exchange_turnover_charges=round(exchange_charges, 2),
            ipft_charges=round(ipft_charges, 4),
            sebi_charges=round(sebi_charges, 2),
            gst=round(gst, 2),
            dp_charges=round(dp_charges, 2),
            slippage=round(slippage, 2),
            total_cost=round(total_cost, 2),
            broker_name=self.broker_name,
            effective_rate_nse=nse_txn_rate,
            effective_rate_ipft=ipft_rate,
        )

    def compute_trade_costs(
        self,
        quantity: int,
        entry_price: float,
        exit_price: float,
        entry_date: date | datetime | str | None = None,
        exit_date: date | datetime | str | None = None,
    ) -> DeliveryCostBreakdown:
        """Compute full round-trip delivery costs across BUY and SELL legs."""
        buy_leg = self.calculate_delivery_cost(quantity, entry_price, is_exit=False, trade_date=entry_date)
        sell_leg = self.calculate_delivery_cost(quantity, entry_price, exit_price, is_exit=True, trade_date=exit_date)

        buy_turnover = buy_leg.turnover
        sell_turnover = sell_leg.turnover
        gross_pnl = sell_turnover - buy_turnover

        tot_brokerage = buy_leg.brokerage + sell_leg.brokerage
        tot_stt = buy_leg.stt + sell_leg.stt
        tot_stamp = buy_leg.stamp_duty + sell_leg.stamp_duty
        tot_exchange = buy_leg.exchange_turnover_charges + sell_leg.exchange_turnover_charges
        tot_ipft = buy_leg.ipft_charges + sell_leg.ipft_charges
        tot_sebi = buy_leg.sebi_charges + sell_leg.sebi_charges
        tot_gst = buy_leg.gst + sell_leg.gst
        tot_dp = sell_leg.dp_charges
        tot_slippage = buy_leg.slippage + sell_leg.slippage

        total_costs = (
            tot_brokerage
            + tot_stt
            + tot_stamp
            + tot_exchange
            + tot_ipft
            + tot_sebi
            + tot_gst
            + tot_dp
            + tot_slippage
        )
        net_pnl = gross_pnl - total_costs

        return DeliveryCostBreakdown(
            buy_turnover=buy_turnover,
            sell_turnover=sell_turnover,
            gross_pnl=gross_pnl,
            brokerage=tot_brokerage,
            stt=tot_stt,
            stamp_duty=tot_stamp,
            exchange_charges=tot_exchange,
            ipft_charges=tot_ipft,
            sebi_charges=tot_sebi,
            gst=tot_gst,
            dp_charges=tot_dp,
            slippage=tot_slippage,
            total_costs=total_costs,
            net_pnl=net_pnl,
            broker_name=self.broker_name,
        )
