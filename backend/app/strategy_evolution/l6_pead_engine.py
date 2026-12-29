"""L6_EARNINGS_DRIFT_PEAD — Pre-Activation Conformance & Paper Execution Engine.

Display Name: L6 — Earnings Growth and Post-Announcement Drift (PEAD-inspired)
Machine ID:   L6_EARNINGS_DRIFT_PEAD (locked; unchanged)

STRICT GOVERNANCE:
- NEVER modifies `backend/config/l6_pead_forward_spec_2026_12_29.yaml`
  (immutable SHA-256: 4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936).
- Paper-only execution; ZERO live broker order routes.
- Point-in-time filing resolution strictly uses official NSE Exchange Dissemination Time
  (`exchdisstime` / `creation_Date`), NEVER date-only timestamps or Exchange Received Time.
- Explicit 1-indexed 60-session holding sequence: Holding Day 1 (T+1 Open) -> Holding Day 60 (Close).
- Three distinct exit/position states: EXIT_EXECUTED | CORPORATE_ACTION_SETTLEMENT | UNREALIZABLE_POSITION.
- Official Nifty MidSmallcap 400 TRI primary retrieval from NiftyIndices, with strict non-mixing fallback.
- Itemised Zerodha CNC cost calculation with once-per-scrip-per-sell-day DP deduplication and
  conservative 20% per-positive-trade paper tax reserve labeled under Income-tax Act, 2025, Section 196.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import httpx

from app.services.nse_swing.calendar_service import (
    IST,
    NSE_HOLIDAYS,
    NSE_SPECIAL_SESSIONS,
    NseTradingCalendar,
    REGULAR_CLOSE_IST,
)

LOCKED_SPEC_REL_PATH = Path("backend/config/l6_pead_forward_spec_2026_12_29.yaml")
LOCKED_SPEC_EXPECTED_SHA256 = "4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936"
DISPLAY_STRATEGY_NAME = "L6 — Earnings Growth and Post-Announcement Drift (PEAD-inspired)"
MACHINE_STRATEGY_ID = "L6_EARNINGS_DRIFT_PEAD"

TAX_LEGAL_PROVISION_LABEL = (
    "CONSERVATIVE_PER_POSITIVE_TRADE_PAPER_TAX_RESERVE "
    "(20% STCG under Income-tax Act, 2025, Section 196 effective 1 Apr 2026; "
    "simplified paper-trading reserve assumption, NOT a statutory annual personal tax calculation with loss set-off)"
)

# Official NSE equity market holidays for 2027 (provisional circular baseline; runner also supports runtime override).
# Existing 2024-2026 holidays are inherited from frozen `calendar_service.NSE_HOLIDAYS`.
NSE_HOLIDAYS_2027: frozenset[date] = frozenset({
    date(2027, 1, 26),   # Republic Day
    date(2027, 3, 6),    # Mahashivratri (Saturday - non-trading regardless)
    date(2027, 3, 22),   # Holi
    date(2027, 3, 26),   # Good Friday
    date(2027, 4, 14),   # Dr. Baba Saheb Ambedkar Jayanti
    date(2027, 4, 15),   # Shri Ram Navami
    date(2027, 4, 19),   # Shri Mahavir Jayanti
    date(2027, 5, 1),    # Maharashtra Day (Saturday)
    date(2027, 5, 17),   # Bakri Id
    date(2027, 6, 16),   # Muharram
    date(2027, 8, 15),   # Independence Day (Sunday)
    date(2027, 10, 2),   # Mahatma Gandhi Jayanti (Saturday)
    date(2027, 10, 11),  # Dussehra
    date(2027, 10, 29),  # Diwali Laxmi Pujan (special Muhurat session TBD by NSE circular)
    date(2027, 11, 15),  # Prakash Gurpurb Sri Guru Nanak Dev
    date(2027, 12, 25),  # Christmas (Saturday)
})

# Historical pre-2024 major fixed Indian exchange holidays for dry-run session alignment (2020-2023)
NSE_HOLIDAYS_2020_2023: frozenset[date] = frozenset({
    date(2020, 2, 21), date(2020, 3, 10), date(2020, 4, 2), date(2020, 4, 6), date(2020, 4, 10),
    date(2020, 4, 14), date(2020, 5, 1), date(2020, 5, 25), date(2020, 10, 2), date(2020, 11, 16),
    date(2020, 11, 30), date(2020, 12, 25),
    date(2021, 1, 26), date(2021, 3, 11), date(2021, 3, 29), date(2021, 4, 2), date(2021, 4, 14),
    date(2021, 4, 21), date(2021, 5, 13), date(2021, 7, 21), date(2021, 8, 19), date(2021, 9, 10),
    date(2021, 10, 15), date(2021, 11, 4), date(2021, 11, 5), date(2021, 11, 19),
    date(2022, 1, 26), date(2022, 3, 1), date(2022, 3, 18), date(2022, 4, 14), date(2022, 4, 15),
    date(2022, 5, 3), date(2022, 8, 9), date(2022, 8, 15), date(2022, 8, 31), date(2022, 10, 5),
    date(2022, 10, 24), date(2022, 10, 26), date(2022, 11, 8),
    date(2023, 1, 26), date(2023, 3, 7), date(2023, 3, 30), date(2023, 4, 4), date(2023, 4, 7),
    date(2023, 4, 14), date(2023, 5, 1), date(2023, 6, 29), date(2023, 8, 15), date(2023, 9, 19),
    date(2023, 10, 2), date(2023, 10, 24), date(2023, 11, 14), date(2023, 11, 27), date(2023, 12, 25),
})

L6_NSE_CALENDAR = NseTradingCalendar(
    holidays=NSE_HOLIDAYS | NSE_HOLIDAYS_2027 | NSE_HOLIDAYS_2020_2023,
    special_sessions=dict(NSE_SPECIAL_SESSIONS),
)

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# 1. FILING-TIME POINT-IN-TIME RESOLUTION (EXCHANGE DISSEMINATION TIMESTAMP)
# ---------------------------------------------------------------------------

def parse_nse_timestamp_ist(raw: str | datetime | None) -> datetime | None:
    """Parse official NSE timestamp strings (e.g. '09-Jan-2025 21:40:06', '15-Nov-2026 20:51:36', ISO-8601) into IST."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=IST) if raw.tzinfo is None else raw.astimezone(IST)
    s = str(raw).strip()
    if not s or s.lower() in {"null", "none", "-", "na"}:
        return None
    for fmt in (
        "%d-%b-%Y %H:%M:%S",
        "%d-%b-%Y %H:%M",
        "%d-%B-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%d-%b-%Y",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            # If a bare date string was supplied without time, return None so caller NEVER treats date-only as intraday!
            if fmt == "%d-%b-%Y":
                return None
            return dt.replace(tzinfo=IST)
        except ValueError:
            continue
    try:
        iso = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return iso.replace(tzinfo=IST) if iso.tzinfo is None else iso.astimezone(IST)
    except ValueError:
        return None


def next_trading_session(d: date, calendar: NseTradingCalendar = L6_NSE_CALENDAR) -> date:
    """Return the first NSE trading session strictly after calendar date `d`."""
    cur = d + timedelta(days=1)
    while not calendar.is_trading_day(cur):
        cur += timedelta(days=1)
    return cur


def resolve_signal_session_from_dissemination(
    dissemination_ts_ist: datetime,
    *,
    calendar: NseTradingCalendar = L6_NSE_CALENDAR,
    market_close_ist: time = REGULAR_CLOSE_IST,
) -> tuple[date, str]:
    """Resolve the unambiguous PIT signal session T from official NSE Exchange Dissemination Time.

    Rule:
      Signal session T is the FIRST complete NSE trading session whose official closing
      timestamp (15:30:00 IST) occurs STRICTLY AFTER `dissemination_ts_ist`.

    Examples:
      - Before-market (08:30 IST on trading day D): close 15:30 > 08:30 -> T = D
      - Intraday (13:45 IST on trading day D): close 15:30 > 13:45 -> T = D
      - At/After market close (15:30:00 or 19:00 IST on D): close already passed -> T = next_trading_session(D)
      - Weekend or NSE Holiday: T = next_trading_session(D)
    """
    ts = dissemination_ts_ist.replace(tzinfo=IST) if dissemination_ts_ist.tzinfo is None else dissemination_ts_ist.astimezone(IST)
    d = ts.date()
    info = calendar.get_session_info(d)

    if not info.is_trading_day:
        return next_trading_session(d, calendar), f"NON_TRADING_DAY_{info.session_type}_ROLLED_NEXT_SESSION"

    close_dt = datetime.combine(d, market_close_ist, tzinfo=IST)
    open_dt = datetime.combine(d, time(9, 15), tzinfo=IST)
    if ts < open_dt:
        return d, "BEFORE_MARKET_SAME_SESSION"
    if ts < close_dt:
        return d, "INTRADAY_BEFORE_CLOSE_SAME_SESSION"
    return next_trading_session(d, calendar), "AT_OR_AFTER_CLOSE_ROLLED_NEXT_SESSION"


@dataclass(frozen=True)
class FilingPitRecord:
    """Immutable point-in-time filing provenance captured on first exchange dissemination."""
    filing_id: str
    symbol: str
    isin: str | None
    period_end_date: date
    consolidated: str
    filing_sub_type: str  # "New" | "Revision"
    received_ts_ist: datetime | None
    dissemination_ts_ist: datetime
    signal_session: date
    timing_classification: str
    source_endpoint: str
    xbrl_url: str | None
    document_sha256: str
    revenue_cr: float | None
    pat_cr: float | None
    prior_year_revenue_cr: float | None
    prior_year_pat_cr: float | None
    rev_yoy_pct: float | None
    pat_yoy_pct: float | None

    @property
    def canonical_quarter_key(self) -> str:
        return f"{self.symbol.upper()}|{self.period_end_date.isoformat()}|{self.consolidated.upper()}"


def detect_filing_amendment_status(
    incoming: FilingPitRecord,
    already_seen_quarters: dict[str, str],
) -> tuple[bool, str | None]:
    """Ensure NO subsequent amendment or revised filing silently overwrites an original signal's PIT information set."""
    qkey = incoming.canonical_quarter_key
    is_revision_flag = "REV" in incoming.filing_sub_type.upper() or "AMEND" in incoming.filing_sub_type.upper()
    if qkey in already_seen_quarters:
        orig_id = already_seen_quarters[qkey]
        if orig_id != incoming.filing_id:
            return True, f"AMENDMENT_OR_DUPLICATE_OF_ORIGINAL_FILING_{orig_id}"
    if is_revision_flag and qkey in already_seen_quarters:
        return True, f"REVISED_FILING_PRESERVED_ORIGINAL_{already_seen_quarters[qkey]}"
    return False, None


# ---------------------------------------------------------------------------
# 2. EXACT 60-SESSION COUNTING, TICK ROUNDING & CIRCUIT/RANGE EXECUTION CHECKS
# ---------------------------------------------------------------------------

def nse_tick_size(price: float) -> Decimal:
    """Official NSE Equity Cash tick size (NSE Circular effective Apr 2025: ₹0.01 below ₹250, ₹0.05 at/above ₹250)."""
    if price < 250.0:
        return Decimal("0.01")
    return Decimal("0.05")


def round_price_to_nse_tick(price: float, *, side: str) -> float:
    """Round execution price conservatively to valid NSE tick size (UP for BUY, DOWN for SELL)."""
    tick = nse_tick_size(price)
    d = Decimal(str(price))
    q = d / tick
    if side.upper() == "BUY":
        rounded = q.to_integral_value(rounding=ROUND_CEILING) * tick
    elif side.upper() == "SELL":
        rounded = q.to_integral_value(rounding=ROUND_FLOOR) * tick
    else:
        rounded = q.to_integral_value(rounding=ROUND_HALF_UP) * tick
    return float(rounded)


def build_holding_session_sequence(
    signal_session: date,
    *,
    holding_sessions: int = 60,
    calendar: NseTradingCalendar = L6_NSE_CALENDAR,
) -> list[date]:
    """Build exact 1-indexed holding-session sequence [Day 1 .. Day 60].

    Day 1  (index 0)  = T+1 entry session (Regular Open fill).
    Day 60 (index 59) = exact 60th NSE trading session held (Close exit).
    """
    if holding_sessions < 1:
        raise ValueError("holding_sessions must be >= 1")
    seq: list[date] = []
    cur = next_trading_session(signal_session, calendar)
    while len(seq) < holding_sessions:
        if calendar.is_trading_day(cur):
            seq.append(cur)
        cur += timedelta(days=1)
    return seq


def is_upper_circuit_locked(bar: dict[str, Any], prev_close: float | None = None) -> bool:
    o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
    vol = float(bar.get("volume") or 0.0)
    if vol <= 0:
        return True
    pc = prev_close if (prev_close and prev_close > 0) else float(bar.get("prev_close") or 0.0)
    if o == h == l == c and pc > 0 and ((o / pc) - 1.0) >= 0.048:
        return True
    return False


def is_lower_circuit_locked(bar: dict[str, Any], prev_close: float | None = None) -> bool:
    o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
    vol = float(bar.get("volume") or 0.0)
    if vol <= 0:
        return True
    pc = prev_close if (prev_close and prev_close > 0) else float(bar.get("prev_close") or 0.0)
    if o == h == l == c and pc > 0 and ((c / pc) - 1.0) <= -0.048:
        return True
    return False


@dataclass(frozen=True)
class EntryExecutionOutcome:
    executed: bool
    status: str  # EXECUTED | UNFILLED_SUSPENDED_OR_ZERO_VOL | UNFILLED_UPPER_CIRCUIT | UNFILLED_SLIPPAGE_OUT_OF_RANGE | REJECTED_MIN_NOTIONAL
    raw_open: float | None
    fill_price: float | None
    quantity: int
    notional_inr: float
    reason: str


def evaluate_paper_entry_fill(
    bar: dict[str, Any] | None,
    *,
    slot_notional_inr: float = 100_000.0,
    min_order_notional_inr: float = 10_000.0,
    slippage_bps: float = 15.0,
    prev_close: float | None = None,
) -> EntryExecutionOutcome:
    """Strictly verify T+1 Open entry fill within actual tradable [low, high] OHLC range & non-circuit conditions."""
    if not bar:
        return EntryExecutionOutcome(False, "UNFILLED_SUSPENDED_OR_ZERO_VOL", None, None, 0, 0.0, "No T+1 exchange bar (suspended or missing)")
    o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
    vol = float(bar.get("volume") or 0.0)
    if vol <= 0 or o <= 0 or h <= 0 or l <= 0 or c <= 0:
        return EntryExecutionOutcome(False, "UNFILLED_SUSPENDED_OR_ZERO_VOL", o, None, 0, 0.0, "Zero volume or invalid OHLC on T+1")
    if is_upper_circuit_locked(bar, prev_close=prev_close):
        return EntryExecutionOutcome(False, "UNFILLED_UPPER_CIRCUIT", o, None, 0, 0.0, "Locked at upper circuit (O=H=L=C, move >= +4.8%); entry not executable")

    raw_fill = o * (1.0 + slippage_bps / 10_000.0)
    fill_px = round_price_to_nse_tick(raw_fill, side="BUY")
    if fill_px > h or fill_px < l:
        return EntryExecutionOutcome(
            False,
            "UNFILLED_SLIPPAGE_OUT_OF_RANGE",
            o,
            fill_px,
            0,
            0.0,
            f"Adverse slipped entry fill Rs {fill_px:.2f} outside T+1 tradable range [Rs {l:.2f}, Rs {h:.2f}]",
        )

    qty = int(math.floor(slot_notional_inr / fill_px))
    notional = round(qty * fill_px, 2)
    if qty < 1 or notional < min_order_notional_inr:
        return EntryExecutionOutcome(
            False,
            "REJECTED_MIN_NOTIONAL",
            o,
            fill_px,
            qty,
            notional,
            f"Order notional Rs {notional:.2f} below locked minimum Rs {min_order_notional_inr:.2f}",
        )
    return EntryExecutionOutcome(True, "EXECUTED", o, fill_px, qty, notional, "T+1 open + 15 bps adverse slippage filled within daily OHLC range")


# ---------------------------------------------------------------------------
# 3. THREE-STATE EXIT / SUSPENDED / DELISTED / CORPORATE-ACTION RESOLUTION
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ExitResolutionOutcome:
    outcome_type: str  # EXIT_EXECUTED | CORPORATE_ACTION_SETTLEMENT | UNREALIZABLE_POSITION | EXIT_DEFERRED_CIRCUIT_OR_RANGE
    exit_date: date | None
    raw_close: float | None
    fill_price: float | None
    is_position_closed: bool
    valuation_status: str  # REALIZED_EXCHANGE_EXIT | REALIZED_CA_SETTLEMENT | STALE_UNREALIZABLE | PENDING_NEXT_SESSION
    valuation_uncertainty_low_inr: float | None
    valuation_uncertainty_high_inr: float | None
    settlement_reference: str | None
    reason: str


def evaluate_paper_exit_resolution(
    bar: dict[str, Any] | None,
    *,
    session_date: date,
    slippage_bps: float = 15.0,
    prev_close: float | None = None,
    last_recorded_close: float | None = None,
    corporate_action_settlement: dict[str, Any] | None = None,
    is_suspended_or_delisted: bool = False,
) -> ExitResolutionOutcome:
    """Resolve due exit cleanly into one of the three audited outcomes (NEVER books stale last close as a cash sale!)."""
    # 1. Verified Merger / Acquisition / Delisting Payout Consideration
    if corporate_action_settlement and corporate_action_settlement.get("verified_settlement_price"):
        settle_px = float(corporate_action_settlement["verified_settlement_price"])
        ref = str(corporate_action_settlement.get("circular_ref") or "VERIFIED_EXCHANGE_CIRCULAR")
        return ExitResolutionOutcome(
            outcome_type="CORPORATE_ACTION_SETTLEMENT",
            exit_date=session_date,
            raw_close=settle_px,
            fill_price=settle_px,
            is_position_closed=True,
            valuation_status="REALIZED_CA_SETTLEMENT",
            valuation_uncertainty_low_inr=None,
            valuation_uncertainty_high_inr=None,
            settlement_reference=ref,
            reason=f"Verified corporate-action settlement at Rs {settle_px:.2f} ({ref})",
        )

    # 2. Suspended / Delisted without verified payout -> UNREALIZABLE_POSITION (preserve open, disclose stale uncertainty!)
    if is_suspended_or_delisted or bar is None:
        return ExitResolutionOutcome(
            outcome_type="UNREALIZABLE_POSITION",
            exit_date=None,
            raw_close=None,
            fill_price=None,
            is_position_closed=False,
            valuation_status="STALE_UNREALIZABLE",
            valuation_uncertainty_low_inr=0.0,
            valuation_uncertainty_high_inr=round(float(last_recorded_close), 2) if last_recorded_close else None,
            settlement_reference=None,
            reason="Suspended or delisted without verified settlement payout; position preserved as UNREALIZABLE (last close NOT booked as sale)",
        )

    # 3. Lower-circuit lock or zero-volume bar -> defer to next tradable session (NO fabricated exit!)
    o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
    vol = float(bar.get("volume") or 0.0)
    if vol <= 0 or is_lower_circuit_locked(bar, prev_close=prev_close):
        return ExitResolutionOutcome(
            outcome_type="EXIT_DEFERRED_CIRCUIT_OR_RANGE",
            exit_date=None,
            raw_close=c,
            fill_price=None,
            is_position_closed=False,
            valuation_status="PENDING_NEXT_SESSION",
            valuation_uncertainty_low_inr=None,
            valuation_uncertainty_high_inr=None,
            settlement_reference=None,
            reason="Lower-circuit locked or zero volume on due exit session; exit deferred to next tradable session",
        )

    raw_fill = c * (1.0 - slippage_bps / 10_000.0)
    fill_px = round_price_to_nse_tick(raw_fill, side="SELL")
    if fill_px < l or fill_px > h:
        return ExitResolutionOutcome(
            outcome_type="EXIT_DEFERRED_CIRCUIT_OR_RANGE",
            exit_date=None,
            raw_close=c,
            fill_price=fill_px,
            is_position_closed=False,
            valuation_status="PENDING_NEXT_SESSION",
            valuation_uncertainty_low_inr=None,
            valuation_uncertainty_high_inr=None,
            settlement_reference=None,
            reason=f"Adverse slipped exit fill Rs {fill_px:.2f} outside session tradable range [Rs {l:.2f}, Rs {h:.2f}]; deferred",
        )

    return ExitResolutionOutcome(
        outcome_type="EXIT_EXECUTED",
        exit_date=session_date,
        raw_close=c,
        fill_price=fill_px,
        is_position_closed=True,
        valuation_status="REALIZED_EXCHANGE_EXIT",
        valuation_uncertainty_low_inr=None,
        valuation_uncertainty_high_inr=None,
        settlement_reference=None,
        reason="Holding Session 60 close - 15 bps adverse slippage filled within daily OHLC range",
    )


# ---------------------------------------------------------------------------
# 4. ITEMISED ZERODHA CNC COST MODEL (ONCE-PER-SCRIP-PER-SELL-DAY DP) & TAX
# ---------------------------------------------------------------------------

def _nse_txn_and_ipft_rates(trade_date: date) -> tuple[float, float]:
    """Effective-dated NSE Equity Cash transaction + IPFT rates (reconciled to NSE Circular & Zerodha schedule)."""
    if trade_date >= date(2026, 3, 1):
        return 0.000030699, 0.000000001  # 0.00307% txn + Rs 0.01/crore IPFT
    if trade_date >= date(2024, 10, 1):
        return 0.0000297, 0.0000010
    if trade_date >= date(2024, 4, 1):
        return 0.0000322, 0.0000010
    return 0.0000345, 0.0000010


def compute_zerodha_cnc_itemized_round_trip(
    *,
    symbol: str,
    isin: str,
    quantity: int,
    entry_raw_open: float,
    entry_fill_price: float,
    exit_raw_close: float,
    exit_fill_price: float,
    entry_date: date,
    exit_date: date,
    dp_already_charged_for_scrip_day: bool = False,
    broker_profile: str = "ZERODHA",
    stcg_rate: float = 0.20,
) -> dict[str, Any]:
    """Fully itemised buy-and-sell NSE CNC cost, DP-deduplicated, and Income-tax Act 2025 s.196 tax-reserve calculation."""
    bp = broker_profile.strip().upper()
    if bp not in ("ZERODHA", "UPSTOX"):
        raise ValueError(f"Unsupported broker_profile: {broker_profile}")

    buy_val = round(quantity * entry_fill_price, 2)
    sell_val = round(quantity * exit_fill_price, 2)

    txn_buy_rate, ipft_buy_rate = _nse_txn_and_ipft_rates(entry_date)
    txn_sell_rate, ipft_sell_rate = _nse_txn_and_ipft_rates(exit_date)

    # Delivery Brokerage
    if bp == "ZERODHA":
        brok_buy = 0.0
        brok_sell = 0.0
        dp_base_full = 15.34  # Rs 13.00 + 18% GST once per scrip per sell day
    else:
        brok_buy = min(20.0, round(buy_val * 0.025, 4))
        brok_sell = min(20.0, round(sell_val * 0.025, 4))
        dp_base_full = 23.60  # Rs 20.00 + 18% GST once per scrip per sell day

    # Statutory charges per leg
    stt_buy = round(buy_val * 0.001, 2)
    stt_sell = round(sell_val * 0.001, 2)
    stamp_buy = round(buy_val * 0.00015, 2)
    stamp_sell = 0.0

    nse_txn_buy = round(buy_val * txn_buy_rate, 4)
    nse_txn_sell = round(sell_val * txn_sell_rate, 4)
    ipft_buy = round(buy_val * ipft_buy_rate, 6)
    ipft_sell = round(sell_val * ipft_sell_rate, 6)
    sebi_buy = round(buy_val * 0.000001, 4)
    sebi_sell = round(sell_val * 0.000001, 4)

    # GST 18% on (brokerage + NSE txn + IPFT + SEBI) per Zerodha published schedule
    gst_buy = round(0.18 * (brok_buy + nse_txn_buy + ipft_buy + sebi_buy), 4)
    gst_sell = round(0.18 * (brok_sell + nse_txn_sell + ipft_sell + sebi_sell), 4)

    # DP charge applied strictly ONCE per (sell_date, isin)
    dp_charge_sell = 0.0 if dp_already_charged_for_scrip_day else dp_base_full

    buy_leg_charges = round(brok_buy + stt_buy + stamp_buy + nse_txn_buy + ipft_buy + sebi_buy + gst_buy, 4)
    sell_leg_charges = round(brok_sell + stt_sell + stamp_sell + nse_txn_sell + ipft_sell + sebi_sell + gst_sell + dp_charge_sell, 4)
    total_statutory_broker_charges = round(buy_leg_charges + sell_leg_charges, 2)

    # Explicit slippage measurement relative to raw open/close
    entry_slippage_inr = round((entry_fill_price - entry_raw_open) * quantity, 2)
    exit_slippage_inr = round((exit_raw_close - exit_fill_price) * quantity, 2)
    total_slippage_inr = round(entry_slippage_inr + exit_slippage_inr, 2)

    raw_notional = round(quantity * entry_raw_open, 2)
    gross_pnl_raw = round((exit_raw_close - entry_raw_open) * quantity, 2)
    pre_tax_net_pnl = round((sell_val - buy_val) - total_statutory_broker_charges, 2)
    pre_tax_net_ret_pct = round((pre_tax_net_pnl / buy_val) * 100.0, 4) if buy_val > 0 else 0.0

    # Conservative per-positive-trade 20% paper tax reserve (Income-tax Act, 2025, Section 196)
    paper_tax_reserve_inr = round(pre_tax_net_pnl * stcg_rate, 2) if pre_tax_net_pnl > 0 else 0.0
    post_tax_net_pnl = round(pre_tax_net_pnl - paper_tax_reserve_inr, 2)
    post_tax_net_ret_pct = round((post_tax_net_pnl / buy_val) * 100.0, 4) if buy_val > 0 else 0.0

    return {
        "broker_profile": bp,
        "symbol": symbol.upper(),
        "isin": isin.upper(),
        "quantity": quantity,
        "entry_date": entry_date.isoformat(),
        "exit_date": exit_date.isoformat(),
        "entry_raw_open": entry_raw_open,
        "entry_fill_price": entry_fill_price,
        "exit_raw_close": exit_raw_close,
        "exit_fill_price": exit_fill_price,
        "buy_turnover_inr": buy_val,
        "sell_turnover_inr": sell_val,
        "buy_leg": {
            "brokerage_inr": brok_buy,
            "stt_inr": stt_buy,
            "stamp_duty_inr": stamp_buy,
            "nse_txn_inr": nse_txn_buy,
            "ipft_inr": ipft_buy,
            "sebi_fee_inr": sebi_buy,
            "gst_18pct_inr": gst_buy,
            "leg_total_charges_inr": round(buy_leg_charges, 2),
        },
        "sell_leg": {
            "brokerage_inr": brok_sell,
            "stt_inr": stt_sell,
            "stamp_duty_inr": stamp_sell,
            "nse_txn_inr": nse_txn_sell,
            "ipft_inr": ipft_sell,
            "sebi_fee_inr": sebi_sell,
            "gst_18pct_inr": gst_sell,
            "dp_charge_inr": dp_charge_sell,
            "dp_deduplicated_same_scrip_day": dp_already_charged_for_scrip_day,
            "leg_total_charges_inr": round(sell_leg_charges, 2),
        },
        "totals": {
            "brokerage_inr": round(brok_buy + brok_sell, 2),
            "stt_inr": round(stt_buy + stt_sell, 2),
            "stamp_duty_inr": round(stamp_buy + stamp_sell, 2),
            "nse_txn_inr": round(nse_txn_buy + nse_txn_sell, 4),
            "ipft_inr": round(ipft_buy + ipft_sell, 6),
            "sebi_fee_inr": round(sebi_buy + sebi_sell, 4),
            "gst_inr": round(gst_buy + gst_sell, 2),
            "dp_charge_inr": dp_charge_sell,
            "statutory_and_broker_charges_inr": total_statutory_broker_charges,
            "statutory_and_broker_charges_pct": round((total_statutory_broker_charges / buy_val) * 100.0, 4) if buy_val > 0 else 0.0,
            "entry_slippage_inr": entry_slippage_inr,
            "exit_slippage_inr": exit_slippage_inr,
            "total_slippage_inr": total_slippage_inr,
            "all_in_friction_inr": round(total_statutory_broker_charges + total_slippage_inr, 2),
            "all_in_friction_pct_of_raw": round(((total_statutory_broker_charges + total_slippage_inr) / raw_notional) * 100.0, 4) if raw_notional > 0 else 0.0,
        },
        "pnl": {
            "gross_pnl_raw_inr": gross_pnl_raw,
            "pre_tax_net_pnl_inr": pre_tax_net_pnl,
            "pre_tax_net_ret_pct": pre_tax_net_ret_pct,
            "paper_tax_reserve_rate": stcg_rate,
            "paper_tax_reserve_inr": paper_tax_reserve_inr,
            "tax_methodology_label": TAX_LEGAL_PROVISION_LABEL,
            "post_tax_net_pnl_inr": post_tax_net_pnl,
            "post_tax_net_ret_pct": post_tax_net_ret_pct,
        },
    }


# ---------------------------------------------------------------------------
# 5. OFFICIAL NIFTY MIDSMALLCAP 400 TRI FETCHER (STRICT NON-MIXING GUARD)
# ---------------------------------------------------------------------------

def fetch_official_midsml400_tri(
    start_date: date,
    end_date: date,
    *,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Fetch official daily NIFTY MIDSMALLCAP 400 Total Returns Index (TRI) from NiftyIndices.

    NEVER silently mixes official TRI with price-index observations.
    Chunks requests into <= 360-day spans per NiftyIndices 1-year API limit.
    """
    records: dict[date, float] = {}
    errors: list[str] = []
    headers = {
        "User-Agent": _BROWSER_UA,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Referer": "https://www.niftyindices.com/reports/historical-data",
        "Origin": "https://www.niftyindices.com",
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        with httpx.Client(headers=headers, timeout=timeout_sec, follow_redirects=True) as nc:
            nc.get("https://www.niftyindices.com/reports/historical-data")
            cur = start_date
            while cur <= end_date:
                chunk_end = min(end_date, cur + timedelta(days=350))
                payload = {
                    "cinfo": json.dumps({
                        "name": "NIFTY MIDSMALLCAP 400",
                        "startDate": cur.strftime("%d-%b-%Y"),
                        "endDate": chunk_end.strftime("%d-%b-%Y"),
                        "indexName": "NIFTY MIDSMALLCAP 400",
                    })
                }
                r = nc.post(
                    "https://www.niftyindices.com/BackPage/getTotalReturnIndexString",
                    json=payload,
                    headers={"Content-Type": "application/json; charset=utf-8"},
                )
                if r.status_code != 200:
                    errors.append(f"HTTP {r.status_code} for {cur}..{chunk_end}")
                else:
                    raw_obj = r.json()
                    if isinstance(raw_obj, dict) and "d" in raw_obj:
                        raw_obj = json.loads(raw_obj["d"]) if isinstance(raw_obj["d"], str) else raw_obj["d"]
                    if isinstance(raw_obj, list):
                        for row in raw_obj:
                            ds = str(row.get("Date") or "").strip()
                            val_s = str(row.get("TotalReturnsIndex") or "").strip()
                            if not ds or not val_s or val_s == "-":
                                continue
                            try:
                                dt = datetime.strptime(ds, "%d %b %Y").date()
                                records[dt] = float(val_s)
                            except ValueError:
                                continue
                cur = chunk_end + timedelta(days=1)
    except Exception as exc:
        errors.append(str(exc))

    ordered = {d.isoformat(): records[d] for d in sorted(records)}
    return {
        "series_type": "OFFICIAL_NSE_MIDSML400_TRI" if ordered else "UNAVAILABLE",
        "source_url": "https://www.niftyindices.com/BackPage/getTotalReturnIndexString",
        "index_name": "NIFTY MIDSMALLCAP 400 TRI",
        "observations": len(ordered),
        "min_date": min(ordered.keys()) if ordered else None,
        "max_date": max(ordered.keys()) if ordered else None,
        "values_by_date": ordered,
        "errors": errors,
    }


def compute_benchmark_return_non_mixing(
    *,
    entry_value: float,
    exit_value: float,
    entry_series_type: str,
    exit_series_type: str,
    stcg_rate: float = 0.20,
) -> dict[str, Any]:
    """Compute matched-date benchmark return while hard-forbidding silent mixing of TRI and Price Index series."""
    if entry_series_type != exit_series_type:
        raise ValueError(
            f"BENCHMARK SERIES MIXING FORBIDDEN: entry_series_type='{entry_series_type}' "
            f"!= exit_series_type='{exit_series_type}'. Never mix TRI and price-index observations."
        )
    if entry_value <= 0 or exit_value <= 0:
        raise ValueError("Benchmark entry/exit values must be strictly positive")
    gross_ret = ((exit_value / entry_value) - 1.0) * 100.0
    post_tax_ret = gross_ret * (1.0 - stcg_rate) if gross_ret > 0 else gross_ret
    return {
        "series_type": entry_series_type,
        "entry_value": round(entry_value, 4),
        "exit_value": round(exit_value, 4),
        "gross_ret_pct": round(gross_ret, 4),
        "post_tax_ret_pct": round(post_tax_ret, 4),
    }


# ---------------------------------------------------------------------------
# 6. DETERMINISTIC RANKING & CANDIDATE SELECTION AUDIT (ALL CANDIDATES LOGGED)
# ---------------------------------------------------------------------------

def rank_and_select_l6_candidates(
    qualifying_candidates: list[dict[str, Any]],
    *,
    open_symbols: set[str],
    max_concurrent_positions: int = 10,
) -> list[dict[str, Any]]:
    """Deterministically rank ALL qualifying L6 candidates and record selection or exact rejection reason for EVERY one.

    Locked Tie-Breaker:
      1. Descending Day-0 Close-to-Close return (`day0_ret_pct`)
      2. Descending 60-day average turnover (`tv60_cr`)
      3. Ascending alphabetical symbol (`symbol`)
    """
    ordered = sorted(
        qualifying_candidates,
        key=lambda c: (
            -round(float(c["day0_ret_pct"]), 8),
            -round(float(c.get("tv60_cr") or 0.0), 8),
            str(c["symbol"]).upper(),
        ),
    )

    slots_free = max(0, int(max_concurrent_positions) - len(open_symbols))
    selected_in_batch: set[str] = set()
    audited: list[dict[str, Any]] = []

    for rank_idx, cand in enumerate(ordered, start=1):
        sym = str(cand["symbol"]).upper()
        slots_before = slots_free
        dup_open = sym in open_symbols
        dup_batch = sym in selected_in_batch

        if dup_open or dup_batch:
            decision = "REJECTED"
            reason = "DUPLICATE_OPEN_SYMBOL" if dup_open else "DUPLICATE_SIGNAL_SAME_SESSION"
        elif slots_free <= 0:
            decision = "REJECTED"
            reason = "CAPACITY_FULL_10_SLOTS"
        else:
            decision = "SELECTED_FOR_T_PLUS_1_ENTRY"
            reason = "PASSED_ALL_GATES_AND_RANK_PRIORITY"
            slots_free -= 1
            selected_in_batch.add(sym)

        audited.append({
            **cand,
            "symbol": sym,
            "signal_rank": rank_idx,
            "selection_decision": decision,
            "rejection_reason": None if decision.startswith("SELECTED") else reason,
            "available_slots_before": slots_before,
            "available_slots_after": slots_free,
            "existing_position_conflict": dup_open,
        })
    return audited


# ---------------------------------------------------------------------------
# 7. DAILY PORTFOLIO NAV & DRAWDOWN SENSITIVITY FOR UNREALIZABLE POSITIONS
# ---------------------------------------------------------------------------

def assert_no_unrealizable_in_closed_trades(closed_trades: list[dict[str, Any]]) -> None:
    """Hard guard ensuring unresolved/suspended positions NEVER enter completed-trade PASS metrics."""
    for idx, tr in enumerate(closed_trades):
        ot = str(tr.get("outcome_type") or "").upper()
        vs = str(tr.get("valuation_status") or "").upper()
        if ot == "UNREALIZABLE_POSITION" or vs == "STALE_UNREALIZABLE" or tr.get("unrealizable") is True:
            raise ValueError(
                f"UNREALIZABLE_POSITION_CONTAMINATION at closed_trades[{idx}] ({tr.get('symbol')}): "
                "Unresolved suspended/delisted positions must NEVER be counted as completed trades."
            )


def compute_portfolio_nav_and_drawdown_with_unrealizable_sensitivity(
    *,
    initial_capital_inr: float,
    realized_cumulative_pnl_by_date: dict[date, float],
    active_tradable_mtm_by_date: dict[date, float],
    unresolved_positions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute daily portfolio NAV and Max Drawdown with explicit valuation sensitivity for UNREALIZABLE positions.

    NEVER lets stale last-traded prices disguise drawdown! Reports THREE explicit daily curves:
      1. `conservative_mark_zero`: unresolved positions marked to Rs 0.00 (100% impairment until settled)
      2. `midpoint_50pct_haircut`: unresolved positions marked to 50% of last recorded close
      3. `stale_upper_bound_non_executable`: unresolved positions marked to last recorded close (explicitly labelled STALE)

    Each entry in `unresolved_positions` must provide:
      `symbol`, `quantity`, `entry_cost_inr`, `last_recorded_close`, `marked_unrealizable_date` (date or ISO str).
    """
    all_dates = sorted(set(realized_cumulative_pnl_by_date.keys()) | set(active_tradable_mtm_by_date.keys()))
    for u in unresolved_positions:
        d_raw = u.get("marked_unrealizable_date")
        if d_raw:
            all_dates.append(d_raw if isinstance(d_raw, date) else date.fromisoformat(str(d_raw)[:10]))
    all_dates = sorted(set(all_dates))

    def _run_dd(haircut_mult: float) -> tuple[float, float]:
        """Return (ending_nav_inr, max_drawdown_pct) under a given valuation multiple of last_recorded_close."""
        if not all_dates:
            return round(initial_capital_inr, 2), 0.0
        peak = initial_capital_inr
        max_dd = 0.0
        last_nav = initial_capital_inr
        for d in all_dates:
            realized = float(realized_cumulative_pnl_by_date.get(d, 0.0))
            tradable_mtm = float(active_tradable_mtm_by_date.get(d, 0.0))
            unres_pnl = 0.0
            for u in unresolved_positions:
                ud = u.get("marked_unrealizable_date")
                u_date = ud if isinstance(ud, date) else (date.fromisoformat(str(ud)[:10]) if ud else all_dates[0])
                if d >= u_date:
                    cost = float(u.get("entry_cost_inr") or 0.0)
                    qty = int(u.get("quantity") or 0)
                    lrc = float(u.get("last_recorded_close") or 0.0)
                    val = qty * lrc * haircut_mult
                    unres_pnl += (val - cost)
            nav = initial_capital_inr + realized + tradable_mtm + unres_pnl
            last_nav = nav
            if nav > peak:
                peak = nav
            if peak > 0:
                dd = ((nav - peak) / peak) * 100.0
                if dd < max_dd:
                    max_dd = dd
        return round(last_nav, 2), round(max_dd, 2)

    nav_zero, dd_zero = _run_dd(0.0)
    nav_half, dd_half = _run_dd(0.5)
    nav_stale, dd_stale = _run_dd(1.0)

    capital_at_risk = round(sum(float(u.get("entry_cost_inr") or 0.0) for u in unresolved_positions), 2)
    stale_val_total = round(sum(int(u.get("quantity") or 0) * float(u.get("last_recorded_close") or 0.0) for u in unresolved_positions), 2)

    return {
        "unresolved_position_count": len(unresolved_positions),
        "unresolved_entry_cost_at_risk_inr": capital_at_risk,
        "uncertainty_interval_unresolved_value_inr": [0.0, stale_val_total],
        "nav_uncertainty_interval_inr": [nav_zero, nav_stale],
        "max_drawdown_uncertainty_interval_pct": [dd_zero, dd_stale],
        "sensitivity_scenarios": {
            "conservative_mark_zero": {
                "ending_nav_inr": nav_zero,
                "max_drawdown_pct": dd_zero,
                "description": "Unresolved suspended/delisted positions valued at Rs 0.00 (100% impairment until verified settlement).",
            },
            "midpoint_50pct_haircut": {
                "ending_nav_inr": nav_half,
                "max_drawdown_pct": dd_half,
                "description": "Unresolved positions valued at 50% of stale last recorded close.",
            },
            "stale_upper_bound_non_executable": {
                "ending_nav_inr": nav_stale,
                "max_drawdown_pct": dd_stale,
                "description": "STALE_UNREALIZABLE upper bound only (NOT an executable liquidation value; never reported standalone).",
            },
        },
        "unresolved_positions_disclosed": [
            {
                "symbol": str(u.get("symbol") or "").upper(),
                "quantity": int(u.get("quantity") or 0),
                "entry_cost_inr": round(float(u.get("entry_cost_inr") or 0.0), 2),
                "valuation_status": "STALE_UNREALIZABLE",
                "uncertainty_range_inr": [0.0, round(int(u.get("quantity") or 0) * float(u.get("last_recorded_close") or 0.0), 2)],
                "marked_unrealizable_date": str(u.get("marked_unrealizable_date") or ""),
            }
            for u in unresolved_positions
        ],
    }

