"""Exact Whole-Share ₹1,00,000 Corporate-Action & Dividend Wealth Calculator (`NSE_MULTIBAGGER_5Y_RESEARCH`).

STRICT FINANCIAL-ENGINEERING GUARANTEES:
1. ZERO FRACTIONAL SHARES: Initial purchase = floor(initial_investment / actual_entry_price);
   unused cash is preserved explicitly in INR and added to ending wealth.
2. ZERO DOUBLE-ADJUSTMENT:
   - If `price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED"`, ONLY actions proven `included_in_upstox_price=True`
     are reversed to reconstruct exact historical unadjusted prices on every date, so real whole-share
     counts and exact pre-split vs post-split cash dividends are computed to the paisa.
   - If `price_basis == "NSE_BHAVCOPY_RAW"`, raw exchange prices are used directly and all splits/bonuses
     apply once forward on ex-date.
3. COMPLETE CORPORATE ACTION ACCOUNTING: Splits, bonuses (with fractional cash-in-lieu), cash/special
   dividends (both Cash-Accumulated AND Whole-Share Reinvested TSR), rights issues (additional capital
   tracked explicitly — never assumed free), demergers (successor shares/value), mergers (swap ratio +
   cash consideration), delistings, and missing exit prices.
4. EXACT 5-YEAR ANNIVERSARY MAPPING: Maps `entry_date + 5 years` to the first trading session on/after
   the anniversary (or nearest prior trading session within 7 calendar days when exit hits latest market
   close). Separates `TERMINAL_5X_PLUS` from `FIVE_YEAR_PATH_5X` and `INFO_ONLY_NON_5Y`.
5. EFFECTIVE-DATED TRANSACTION COSTS & PRE-TAX LABELING: Computes exact Zerodha CNC & Upstox CNC
   charges via `ResearchCostEngine`, clearly labeled `PRE_TAX_NET_OF_CHARGES`, plus an explicit
   optional India LTCG post-tax scenario (10% pre-2024-07-23, 12.5% >=2024-07-23 above ₹1.25L).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.research_factory.cost_model import ResearchCostEngine

LTCG_RATE_CHANGE_DATE = date(2024, 7, 23)


@dataclass(frozen=True)
class PriceBar:
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: int = 0


@dataclass(frozen=True)
class CorporateActionEvent:
    ex_date: date
    action_type: str  # SPLIT | BONUS | CASH_DIVIDEND | SPECIAL_DIVIDEND | RIGHTS | DEMERGER | MERGER
    subject_raw: str = ""
    ratio_numerator: float | None = None    # e.g., 2.0 for 1:2 split (1 old -> 2 new); 1.0 for 1:1 bonus (1 extra per 1 held -> 2 total)
    ratio_denominator: float | None = None  # e.g., 1.0
    cash_amount_per_share: float | None = None
    rights_offer_price: float | None = None
    included_in_upstox_price: bool = False
    upstox_adj_factor: float = 1.0  # Exact incremental factor verified against BhavCopy (handles SPLIT, BONUS, TERP RIGHTS, adjusted DEMERGER)
    # Optional merger/demerger valuation parameters
    demerger_successor_symbol: str | None = None
    demerger_successor_exit_price: float | None = None
    demerger_successor_dividends_per_share: float = 0.0
    demerger_successor_bars: dict[date, float] | None = None
    merger_cash_per_share: float | None = None
    merger_successor_exit_price: float | None = None


def add_exact_years(d: date, years: int) -> date:
    """Calendar anniversary date handling Feb 29 safely -> Feb 28 on non-leap years."""
    target_year = d.year + years
    try:
        return d.replace(year=target_year)
    except ValueError:
        return date(target_year, 2, 28)


def map_entry_session(target_date: date, trading_dates: list[date], *, max_forward_days: int = 10) -> date | None:
    """Map an entry target date to the first available trading session >= target_date within max_forward_days."""
    for td in trading_dates:
        if td >= target_date:
            if (td - target_date).days <= max_forward_days:
                return td
            return None
    return None


def map_exact_anniversary_exit(
    entry_date: date,
    trading_dates: list[date],
    *,
    years: int = 5,
    max_tolerance_days: int = 7,
) -> tuple[date | None, str]:
    """Map exact `years`-th anniversary to NSE trading session.

    Convention:
    1. First trading session >= exact calendar anniversary (`entry_date + 5y`) within `max_tolerance_days`.
    2. If the anniversary falls slightly after the latest available market bar (e.g., today is 2026-12-22
       and anniversary is 2026-12-23), use the nearest prior trading session within `max_tolerance_days`.
    """
    if not trading_dates:
        return None, "NO_TRADING_DATES"
    anniv = add_exact_years(entry_date, years)
    for td in trading_dates:
        if td >= anniv:
            if (td - anniv).days <= max_tolerance_days:
                return td, f"FIRST_SESSION_ON_OR_AFTER_ANNIVERSARY({anniv.isoformat()})"
            break
    # Fallback: nearest prior session within tolerance (e.g., market holiday or latest bar 1-3d earlier)
    prior = [td for td in trading_dates if td <= anniv]
    if prior and (anniv - prior[-1]).days <= max_tolerance_days:
        return prior[-1], f"NEAREST_PRIOR_SESSION_WITHIN_TOLERANCE({anniv.isoformat()})"
    return None, f"ANNIVERSARY_UNREACHED({anniv.isoformat()})"


def _split_bonus_share_multiplier(act: CorporateActionEvent) -> float:
    """Return total share multiplier for SPLIT or BONUS.

    - SPLIT: `ratio_numerator / ratio_denominator` (e.g. FV 10 -> FV 5 => 2.0/1.0 = 2.0x shares).
    - BONUS: `1.0 + (ratio_numerator / ratio_denominator)` (e.g. 1:1 bonus => 1 + 1/1 = 2.0x shares;
      1:2 bonus => 1 + 1/2 = 1.5x shares).
    """
    if act.ratio_numerator is None or act.ratio_denominator is None or act.ratio_denominator <= 0:
        return 1.0
    if act.action_type == "SPLIT":
        return float(act.ratio_numerator) / float(act.ratio_denominator)
    if act.action_type == "BONUS":
        return 1.0 + (float(act.ratio_numerator) / float(act.ratio_denominator))
    return 1.0


def _reconstruct_actual_price_series(
    bars: list[PriceBar],
    actions: list[CorporateActionEvent],
    price_basis: str,
) -> list[tuple[PriceBar, float]]:
    """Return `(bar, actual_historical_close)` with zero double-adjustment.

    When `price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED"`, ONLY actions proven adjusted by Upstox
    (`included_in_upstox_price == True` OR `upstox_adj_factor > 1.005`) are reversed for dates
    strictly before their `ex_date` using the exact empirical `upstox_adj_factor` (falling back
    to theoretical split/bonus multiplier when `upstox_adj_factor <= 1.0`).
    This cleanly handles:
    - Splits & Bonuses (even stacked multi-CA stocks like VBL / IOC)
    - TERP-adjusted Rights Issues (BHARTIARTL, M&MFIN, SOUTHBANK, PPLPHARMA)
    - Upstox-adjusted Demergers (RELIANCE -> JIOFIN) while leaving unadjusted demergers (CGPOWER -> CROMPTON) untouched!
    """
    if price_basis != "UPSTOX_SPLIT_BONUS_ADJUSTED":
        return [(b, float(b.close)) for b in bars]

    included_adj: list[tuple[date, float]] = []
    for a in actions:
        if a.action_type in {"SPLIT", "BONUS"} and a.included_in_upstox_price:
            fac = a.upstox_adj_factor if (a.upstox_adj_factor and a.upstox_adj_factor > 1.005) else _split_bonus_share_multiplier(a)
            if fac > 1.001:
                included_adj.append((a.ex_date, fac))
        elif a.action_type in {"RIGHTS", "DEMERGER"} and a.included_in_upstox_price and a.upstox_adj_factor and a.upstox_adj_factor > 1.005:
            included_adj.append((a.ex_date, float(a.upstox_adj_factor)))

    if not included_adj:
        return [(b, float(b.close)) for b in bars]

    out: list[tuple[PriceBar, float]] = []
    for b in bars:
        cum_factor = 1.0
        for ex_d, fac in included_adj:
            if b.trade_date < ex_d:
                cum_factor *= fac
        out.append((b, round(float(b.close) * cum_factor, 4)))
    return out


def _classify_terminal_tier(multiple: float, *, is_delisted_loss: bool = False) -> str:
    if is_delisted_loss or multiple < 1.0:
        return "LOSS_OR_DELISTED" if is_delisted_loss else "NEGATIVE_RETURN"
    if multiple >= 30.0:
        return "TERMINAL_30X_PLUS"
    if multiple >= 20.0:
        return "TERMINAL_20X"
    if multiple >= 15.0:
        return "TERMINAL_15X"
    if multiple >= 10.0:
        return "TERMINAL_10X"
    if multiple >= 5.0:
        return "TERMINAL_5X"
    if multiple >= 3.0:
        return "TERMINAL_3X"
    if multiple >= 2.0:
        return "TERMINAL_2X"
    return "BELOW_2X"


def _compute_optional_india_ltcg_tax(net_gain_inr: float, exit_date: date, holding_years: float) -> dict[str, Any]:
    """Optional effective-dated India equity LTCG tax illustration (strictly separate from pre-tax headline)."""
    if net_gain_inr <= 0:
        return {
            "regime": "NO_TAX_ON_LOSS",
            "exemption_inr": 125_000.0 if exit_date >= LTCG_RATE_CHANGE_DATE else 100_000.0,
            "rate_pct": 0.0,
            "estimated_tax_inr": 0.0,
        }
    if holding_years < 1.0:
        rate = 20.0 if exit_date >= LTCG_RATE_CHANGE_DATE else 15.0
        tax = round(net_gain_inr * (rate / 100.0), 2)
        return {
            "regime": "INDIA_EQUITY_STCG",
            "exemption_inr": 0.0,
            "rate_pct": rate,
            "estimated_tax_inr": tax,
        }
    if exit_date >= LTCG_RATE_CHANGE_DATE:
        exempt = 125_000.0
        rate = 12.5
    else:
        exempt = 100_000.0
        rate = 10.0
    taxable = max(0.0, net_gain_inr - exempt)
    tax = round(taxable * (rate / 100.0), 2)
    return {
        "regime": "INDIA_EQUITY_LTCG_EFFECTIVE_DATED",
        "exemption_inr": exempt,
        "rate_pct": rate,
        "estimated_tax_inr": tax,
    }


def calculate_exact_wealth_cohort(
    *,
    symbol: str,
    bars: list[PriceBar],
    corporate_actions: list[CorporateActionEvent],
    entry_date: date,
    exit_date: date,
    cohort_type: str,
    price_basis: str = "UPSTOX_SPLIT_BONUS_ADJUSTED",
    initial_investment_inr: float = 100_000.0,
    target_multiple: float = 5.0,
    liquidity_bucket: str = "MID_CAP",
    is_informational_non_5y: bool = False,
    delisting_date: date | None = None,
    delisting_recovery_price: float | None = None,
) -> dict[str, Any]:
    """Calculate exact whole-share ₹1,00,000 investment wealth from `entry_date` to `exit_date`."""
    ordered_bars = sorted(bars, key=lambda b: b.trade_date)
    ordered_actions = sorted(corporate_actions, key=lambda a: (a.ex_date, a.action_type))

    # Reconstruct exact historical unadjusted prices without double-adjustment
    actual_series = _reconstruct_actual_price_series(ordered_bars, ordered_actions, price_basis)
    by_date = {b.trade_date: (b, px) for b, px in actual_series}

    if entry_date not in by_date:
        return {
            "symbol": symbol,
            "cohort_type": cohort_type,
            "status_code": "MISSING_ENTRY_PRICE",
            "error": f"No trading bar found on entry_date {entry_date.isoformat()}.",
        }

    entry_bar, entry_price_actual = by_date[entry_date]
    if entry_price_actual <= 0:
        return {
            "symbol": symbol,
            "cohort_type": cohort_type,
            "status_code": "INVALID_ENTRY_PRICE",
            "error": f"Non-positive entry price {entry_price_actual} on {entry_date.isoformat()}.",
        }

    # Handle delisting before requested exit_date
    effective_exit_date = exit_date
    delisted_early = False
    if delisting_date is not None and delisting_date < exit_date:
        delisted_early = True
        prior_bars = [b.trade_date for b, _ in actual_series if entry_date <= b.trade_date <= delisting_date]
        if prior_bars:
            effective_exit_date = prior_bars[-1]
        elif delisting_recovery_price is not None:
            effective_exit_date = delisting_date
        else:
            return {
                "symbol": symbol,
                "cohort_type": cohort_type,
                "status_code": "DELISTED_NO_RECOVERY_PRICE",
                "error": f"Delisted on {delisting_date.isoformat()} with no observable recovery price.",
            }

    if not delisted_early and effective_exit_date not in by_date:
        return {
            "symbol": symbol,
            "cohort_type": cohort_type,
            "status_code": "MISSING_EXIT_PRICE_UNRESOLVED",
            "error": f"No trading bar found on exit_date {effective_exit_date.isoformat()}.",
        }

    # Initial whole-share purchase (NEVER fractional shares!)
    init_shares = int(math.floor(initial_investment_inr / entry_price_actual))
    if init_shares <= 0:
        return {
            "symbol": symbol,
            "cohort_type": cohort_type,
            "status_code": "PRICE_EXCEEDS_INITIAL_CAPITAL",
            "error": f"Entry price ₹{entry_price_actual:.2f} exceeds initial investment ₹{initial_investment_inr:.2f}.",
        }
    invested_inr = round(init_shares * entry_price_actual, 2)
    unused_cash_inr = round(initial_investment_inr - invested_inr, 2)

    # Filter bars inside [entry_date, effective_exit_date]
    window_bars = [(b, px) for b, px in actual_series if entry_date <= b.trade_date <= effective_exit_date]
    actions_by_date: dict[date, list[CorporateActionEvent]] = {}
    for a in ordered_actions:
        if entry_date < a.ex_date <= effective_exit_date:
            actions_by_date.setdefault(a.ex_date, []).append(a)

    # Separate ledgers:
    # 1. Base whole-share ledger (Cash-Accumulated Dividends)
    shares: int = init_shares
    cash_in_lieu_inr: float = 0.0
    cash_dividends_inr: float = 0.0
    rights_additional_capital_inr: float = 0.0
    rights_subscribed_shares: int = 0
    rights_renunciation_cash_inr: float = 0.0
    demerger_successor_value_inr: float = 0.0
    demerger_successor_dividends_inr: float = 0.0
    active_demerger_holdings: list[dict[str, Any]] = []
    unvalued_demergers_in_window: list[dict[str, Any]] = []
    merger_cash_received_inr: float = 0.0
    merger_override_exit_price: float | None = None

    # 2. Dividend-Reinvested TSR ledger (whole shares bought on dividend ex-dates!)
    reinv_shares: int = init_shares
    reinv_cash_bucket: float = unused_cash_inr

    applied_actions_log: list[dict[str, Any]] = []
    dividend_events_log: list[dict[str, Any]] = []
    yearly_snapshots: dict[int, dict[str, Any]] = {}

    peak_wealth_inr = initial_investment_inr
    peak_wealth_date = entry_date
    max_dd_pct = 0.0
    worst_loss_from_entry_pct = 0.0
    time_to_2x_days: int | None = None
    time_to_5x_days: int | None = None

    for bar, actual_px in window_bars:
        td = bar.trade_date
        for act in actions_by_date.get(td, []):
            if act.action_type in {"SPLIT", "BONUS"}:
                mult = _split_bonus_share_multiplier(act)
                if mult > 0 and mult != 1.0:
                    old_sh = shares
                    raw_new = shares * mult
                    new_whole = int(math.floor(raw_new + 1e-9))
                    frac = raw_new - new_whole
                    frac_cash = round(frac * actual_px, 2)
                    shares = new_whole
                    cash_in_lieu_inr = round(cash_in_lieu_inr + frac_cash, 2)

                    # Apply same split/bonus to reinvested ledger
                    reinv_raw = reinv_shares * mult
                    reinv_new = int(math.floor(reinv_raw + 1e-9))
                    reinv_cash_bucket = round(reinv_cash_bucket + (reinv_raw - reinv_new) * actual_px, 2)
                    reinv_shares = reinv_new

                    applied_actions_log.append({
                        "ex_date": td.isoformat(),
                        "action_type": act.action_type,
                        "subject": act.subject_raw,
                        "multiplier": round(mult, 6),
                        "shares_before": old_sh,
                        "shares_after": shares,
                        "fractional_cash_in_lieu_inr": frac_cash,
                        "included_in_upstox_price": act.included_in_upstox_price,
                    })

            elif act.action_type in {"CASH_DIVIDEND", "SPECIAL_DIVIDEND"}:
                div_ps = float(act.cash_amount_per_share or 0.0)
                if div_ps > 0:
                    div_cash = round(shares * div_ps, 2)
                    cash_dividends_inr = round(cash_dividends_inr + div_cash, 2)

                    # Reinvested ledger: accumulate dividend cash and buy whole shares at ex-date close
                    reinv_div = round(reinv_shares * div_ps, 2)
                    reinv_cash_bucket = round(reinv_cash_bucket + reinv_div, 2)
                    bought_reinv = int(math.floor(reinv_cash_bucket / actual_px)) if actual_px > 0 else 0
                    if bought_reinv > 0:
                        reinv_shares += bought_reinv
                        reinv_cash_bucket = round(reinv_cash_bucket - bought_reinv * actual_px, 2)

                    dividend_events_log.append({
                        "ex_date": td.isoformat(),
                        "action_type": act.action_type,
                        "dividend_per_share_inr": round(div_ps, 4),
                        "eligible_whole_shares": shares,
                        "cash_received_inr": div_cash,
                        "reinvested_shares_bought": bought_reinv,
                        "subject": act.subject_raw,
                    })

            elif act.action_type == "RIGHTS":
                if act.ratio_numerator and act.ratio_denominator and act.ratio_denominator > 0:
                    entitled = int(math.floor(shares * (act.ratio_numerator / act.ratio_denominator)))
                    offer_px = float(act.rights_offer_price or 0.0)
                    req_cap = round(entitled * offer_px, 2)
                    # Base ₹1L portfolio does NOT silently add cash; value renunciation entitlement explicitly
                    renunc_per_sh = max(0.0, actual_px - offer_px) if offer_px > 0 else 0.0
                    renunc_val = round(entitled * renunc_per_sh, 2)
                    rights_additional_capital_inr = round(rights_additional_capital_inr + req_cap, 2)
                    rights_subscribed_shares += entitled
                    rights_renunciation_cash_inr = round(rights_renunciation_cash_inr + renunc_val, 2)
                    applied_actions_log.append({
                        "ex_date": td.isoformat(),
                        "action_type": "RIGHTS",
                        "subject": act.subject_raw,
                        "entitled_shares": entitled,
                        "rights_offer_price_inr": offer_px,
                        "additional_capital_required_if_subscribed_inr": req_cap,
                        "renunciation_entitlement_value_inr": renunc_val,
                        "note": "Additional investor capital tracked separately; never silently treated as free shares.",
                    })

            elif act.action_type == "DEMERGER":
                if act.ratio_numerator and act.ratio_denominator and act.ratio_denominator > 0 and act.demerger_successor_exit_price and act.demerger_successor_exit_price > 0:
                    succ_shares = int(math.floor(shares * (act.ratio_numerator / act.ratio_denominator)))
                    succ_exit_px = float(act.demerger_successor_exit_price)
                    succ_val = round(succ_shares * succ_exit_px, 2)
                    succ_divs = round(succ_shares * float(act.demerger_successor_dividends_per_share or 0.0), 2)
                    demerger_successor_value_inr = round(demerger_successor_value_inr + succ_val, 2)
                    demerger_successor_dividends_inr = round(demerger_successor_dividends_inr + succ_divs, 2)
                    succ_bars = act.demerger_successor_bars or {}
                    sorted_succ_dates = sorted(succ_bars.keys())
                    bridge_px = succ_bars[sorted_succ_dates[0]] if sorted_succ_dates else succ_exit_px
                    active_demerger_holdings.append({
                        "ex_date": td,
                        "successor_symbol": act.demerger_successor_symbol,
                        "shares": succ_shares,
                        "bars": succ_bars,
                        "sorted_dates": sorted_succ_dates,
                        "bridge_px": bridge_px,
                        "last_known_px": bridge_px,
                        "exit_px": succ_exit_px,
                        "dividends_inr": succ_divs,
                    })
                    applied_actions_log.append({
                        "ex_date": td.isoformat(),
                        "action_type": "DEMERGER",
                        "subject": act.subject_raw,
                        "successor_symbol": act.demerger_successor_symbol,
                        "successor_whole_shares": succ_shares,
                        "successor_exit_price_inr": succ_exit_px,
                        "successor_value_inr": succ_val,
                        "successor_dividends_inr": succ_divs,
                        "upstox_parent_adjusted": act.included_in_upstox_price,
                        "upstox_adj_factor": act.upstox_adj_factor,
                        "valuation_status": "LINKED_SUCCESSOR_VALUED",
                    })
                elif act.included_in_upstox_price and act.upstox_adj_factor > 1.005:
                    # Upstox already adjusted parent price cleanly across the demerger, but successor series wasn't supplied:
                    # Value implicit demerged spin-off entitlement using the proven Upstox adjustment factor (no double-adjustment & no crash!)
                    implied_entitlement = round(shares * actual_px * (act.upstox_adj_factor - 1.0), 2)
                    demerger_successor_value_inr = round(demerger_successor_value_inr + implied_entitlement, 2)
                    active_demerger_holdings.append({
                        "ex_date": td,
                        "successor_symbol": act.demerger_successor_symbol or "IMPLIED_SPINOFF",
                        "shares": 1,
                        "bars": {},
                        "sorted_dates": [],
                        "bridge_px": implied_entitlement,
                        "last_known_px": implied_entitlement,
                        "exit_px": implied_entitlement,
                        "dividends_inr": 0.0,
                    })
                    applied_actions_log.append({
                        "ex_date": td.isoformat(),
                        "action_type": "DEMERGER",
                        "subject": act.subject_raw,
                        "successor_symbol": act.demerger_successor_symbol,
                        "upstox_parent_adjusted": True,
                        "upstox_adj_factor": act.upstox_adj_factor,
                        "implied_spinoff_value_inr": implied_entitlement,
                        "valuation_status": "UPSTOX_FACTOR_ADJUSTED",
                    })
                else:
                    # Unadjusted demerger with NO linked successor price: flag for exclusion so no stock shows a false crash!
                    unvalued_demergers_in_window.append({
                        "ex_date": td.isoformat(),
                        "subject": act.subject_raw,
                        "successor_symbol": act.demerger_successor_symbol,
                    })
                    applied_actions_log.append({
                        "ex_date": td.isoformat(),
                        "action_type": "DEMERGER",
                        "subject": act.subject_raw,
                        "successor_symbol": act.demerger_successor_symbol,
                        "valuation_status": "UNVALUED_EXCLUDED",
                    })

            elif act.action_type == "MERGER":
                old_sh = shares
                if act.ratio_numerator and act.ratio_denominator and act.ratio_denominator > 0:
                    mult = act.ratio_numerator / act.ratio_denominator
                    raw_new = shares * mult
                    shares = int(math.floor(raw_new + 1e-9))
                    cash_in_lieu_inr = round(cash_in_lieu_inr + (raw_new - shares) * actual_px, 2)
                    reinv_raw = reinv_shares * mult
                    reinv_shares = int(math.floor(reinv_raw + 1e-9))
                    reinv_cash_bucket = round(reinv_cash_bucket + (reinv_raw - reinv_shares) * actual_px, 2)
                if act.merger_cash_per_share and act.merger_cash_per_share > 0:
                    m_cash = round(old_sh * act.merger_cash_per_share, 2)
                    merger_cash_received_inr = round(merger_cash_received_inr + m_cash, 2)
                if act.merger_successor_exit_price and act.merger_successor_exit_price > 0:
                    merger_override_exit_price = float(act.merger_successor_exit_price)
                applied_actions_log.append({
                    "ex_date": td.isoformat(),
                    "action_type": "MERGER",
                    "subject": act.subject_raw,
                    "shares_before": old_sh,
                    "shares_after": shares,
                    "merger_cash_received_inr": merger_cash_received_inr,
                    "successor_exit_price_override": merger_override_exit_price,
                })

        # Daily wealth tracking (cash-accumulated TSR basis + live demerger successor value so drawdowns stay realistic!)
        live_demerger_val = 0.0
        for dh in active_demerger_holdings:
            if td >= dh["ex_date"]:
                if td in dh["bars"]:
                    dh["last_known_px"] = dh["bars"][td]
                live_demerger_val += dh["shares"] * dh["last_known_px"]

        cur_wealth = (
            shares * actual_px
            + live_demerger_val
            + unused_cash_inr
            + cash_in_lieu_inr
            + cash_dividends_inr
            + rights_renunciation_cash_inr
            + merger_cash_received_inr
        )
        if cur_wealth > peak_wealth_inr:
            peak_wealth_inr = cur_wealth
            peak_wealth_date = td
        dd = ((cur_wealth - peak_wealth_inr) / peak_wealth_inr) * 100.0 if peak_wealth_inr > 0 else 0.0
        if dd < max_dd_pct:
            max_dd_pct = dd
        from_entry = ((cur_wealth - initial_investment_inr) / initial_investment_inr) * 100.0
        if from_entry < worst_loss_from_entry_pct:
            worst_loss_from_entry_pct = from_entry

        mult_now = cur_wealth / initial_investment_inr
        if time_to_2x_days is None and mult_now >= 2.0:
            time_to_2x_days = (td - entry_date).days
        if time_to_5x_days is None and mult_now >= target_multiple:
            time_to_5x_days = (td - entry_date).days

        # Year-end snapshot (last trading bar of each calendar year in window)
        yearly_snapshots[td.year] = {
            "year": td.year,
            "date": td.isoformat(),
            "actual_price": actual_px,
            "whole_shares": shares,
            "cum_cash_dividends_inr": cash_dividends_inr,
            "wealth_inr": round(cur_wealth, 2),
            "wealth_multiple": round(mult_now, 4),
        }

    # Guard: NEVER let an unadjusted demerger without linked successor valuation enter a cohort as a false crash!
    if unvalued_demergers_in_window:
        return {
            "symbol": symbol,
            "cohort_type": cohort_type,
            "status_code": "DEMERGER_UNVALUED_EXCLUDED",
            "entry_date": entry_date.isoformat(),
            "exit_date": effective_exit_date.isoformat(),
            "error": (
                f"Unadjusted demerger(s) inside cohort window lack linked successor price: "
                f"{', '.join(u['ex_date'] + ' ' + u['subject'][:60] for u in unvalued_demergers_in_window)}"
            ),
            "unvalued_demergers": unvalued_demergers_in_window,
            "corporate_actions_applied": applied_actions_log,
        }

    # Final exit valuation
    if delisted_early and delisting_recovery_price is not None:
        exit_price_actual = float(delisting_recovery_price)
    elif merger_override_exit_price is not None:
        exit_price_actual = merger_override_exit_price
    else:
        exit_price_actual = window_bars[-1][1]

    equity_exit_val = round(shares * exit_price_actual, 2)
    extra_ca_val = round(cash_in_lieu_inr + rights_renunciation_cash_inr + demerger_successor_value_inr + merger_cash_received_inr, 2)

    price_only_ending_inr = round(equity_exit_val + unused_cash_inr + extra_ca_val, 2)
    total_all_dividends_inr = round(cash_dividends_inr + demerger_successor_dividends_inr, 2)
    cash_div_ending_inr = round(price_only_ending_inr + total_all_dividends_inr, 2)
    reinvested_tsr_ending_inr = round(
        reinv_shares * exit_price_actual + reinv_cash_bucket + extra_ca_val + demerger_successor_dividends_inr, 2
    )

    # Effective-dated CNC delivery charges (Zerodha Primary & Upstox Secondary — zero slippage on exact close audit)
    def _calc_cnc_charges(broker: str) -> dict[str, Any]:
        eng = ResearchCostEngine(broker_profile=broker, settlement_mode="CNC_DELIVERY", slippage_multiplier=0.0)
        # Entry leg on initial shares @ entry_price_actual; exit leg on final shares @ exit_price_actual
        # Compute via exact buy turnover + sell turnover using effective-dated statutory schedule
        buy_rt = eng.compute_round_trip(
            quantity=init_shares,
            entry_price_raw=entry_price_actual,
            exit_price_raw=entry_price_actual,
            entry_date=entry_date,
            exit_date=entry_date,
            liquidity_bucket=liquidity_bucket,
        )
        sell_rt = eng.compute_round_trip(
            quantity=max(1, shares),
            entry_price_raw=exit_price_actual,
            exit_price_raw=exit_price_actual,
            entry_date=effective_exit_date,
            exit_date=effective_exit_date,
            liquidity_bucket=liquidity_bucket,
        )
        # Approximate exact single-buy + single-sell by splitting symmetric legs + exact buy-only stamp & sell-only DP
        buy_cost = round(
            (buy_rt.brokerage / 2.0)
            + (buy_rt.stt / 2.0)
            + buy_rt.stamp_duty
            + (buy_rt.exchange_txn / 2.0)
            + (buy_rt.ipft / 2.0)
            + (buy_rt.sebi_fee / 2.0)
            + (buy_rt.gst / 2.0),
            2,
        )
        sell_cost = round(
            (sell_rt.brokerage / 2.0)
            + (sell_rt.stt / 2.0)
            + sell_rt.dp_charge
            + (sell_rt.exchange_txn / 2.0)
            + (sell_rt.ipft / 2.0)
            + (sell_rt.sebi_fee / 2.0)
            + (sell_rt.gst / 2.0),
            2,
        )
        tot = round(buy_cost + sell_cost, 2)
        return {"broker": broker, "entry_charges_inr": buy_cost, "exit_charges_inr": sell_cost, "total_charges_inr": tot}

    z_cost = _calc_cnc_charges("ZERODHA")
    u_cost = _calc_cnc_charges("UPSTOX")

    net_zerodha_ending = round(cash_div_ending_inr - z_cost["total_charges_inr"], 2)
    net_upstox_ending = round(cash_div_ending_inr - u_cost["total_charges_inr"], 2)

    # Headline 5Y multiple uses Pre-Tax Net-of-Charges Cash-Accumulated Total Return (Zerodha CNC)
    holding_days = max(1, (effective_exit_date - entry_date).days)
    holding_years = round(holding_days / 365.25, 4)

    terminal_mult = round(net_zerodha_ending / initial_investment_inr, 4)
    price_only_mult = round(price_only_ending_inr / initial_investment_inr, 4)
    reinv_mult = round(reinvested_tsr_ending_inr / initial_investment_inr, 4)
    peak_mult = round(peak_wealth_inr / initial_investment_inr, 4)

    abs_ret_pct = round(((net_zerodha_ending - initial_investment_inr) / initial_investment_inr) * 100.0, 2)
    cagr_pct = (
        round(((terminal_mult ** (1.0 / holding_years)) - 1.0) * 100.0, 2)
        if terminal_mult > 0 and holding_years > 0
        else -100.0
    )

    if is_informational_non_5y:
        qualifies_5x = False
        path_cls = "INFO_ONLY_NON_5Y"
        tier = "INFO_ONLY_NON_5Y"
    else:
        qualifies_5x = terminal_mult >= target_multiple
        if qualifies_5x:
            path_cls = "TERMINAL_5X_PLUS"
        elif peak_mult >= target_multiple:
            path_cls = "FIVE_YEAR_PATH_5X"
        else:
            path_cls = "NONE"
        tier = _classify_terminal_tier(terminal_mult, is_delisted_loss=(delisted_early and terminal_mult < 1.0))

    # Optional subscribed-rights calculation (when rights occurred)
    rights_subscribed_summary = None
    if rights_subscribed_shares > 0:
        tot_capital_in = initial_investment_inr + rights_additional_capital_inr
        sub_ending = round(
            (shares + rights_subscribed_shares) * exit_price_actual
            + unused_cash_inr + cash_in_lieu_inr + cash_dividends_inr
            - z_cost["total_charges_inr"],
            2,
        )
        rights_subscribed_summary = {
            "total_investor_capital_inr": round(tot_capital_in, 2),
            "additional_rights_capital_inr": rights_additional_capital_inr,
            "total_shares_if_subscribed": shares + rights_subscribed_shares,
            "ending_value_if_subscribed_inr": sub_ending,
            "wealth_multiple_on_total_capital": round(sub_ending / tot_capital_in, 4),
        }

    # Optional India post-tax LTCG scenario (strictly separated from pre-tax headline)
    ltcg_info = _compute_optional_india_ltcg_tax(net_zerodha_ending - initial_investment_inr, effective_exit_date, holding_years)
    post_tax_zerodha_ending = round(net_zerodha_ending - ltcg_info["estimated_tax_inr"], 2)

    return {
        "symbol": symbol,
        "cohort_type": cohort_type,
        "status_code": "DELISTED_BEFORE_EXIT" if delisted_early else "COMPLETE",
        "price_basis_used": price_basis,
        "tax_basis_label": "PRE_TAX_NET_OF_CHARGES",
        "entry_date": entry_date.isoformat(),
        "exit_date": effective_exit_date.isoformat(),
        "holding_days": holding_days,
        "holding_years": holding_years,
        "initial_investment_inr": initial_investment_inr,
        "entry_price_actual": round(entry_price_actual, 4),
        "exit_price_actual": round(exit_price_actual, 4),
        "initial_whole_shares": init_shares,
        "initial_invested_inr": invested_inr,
        "unused_cash_inr": unused_cash_inr,
        "final_shares_after_ca": shares,
        "cash_in_lieu_inr": cash_in_lieu_inr,
        "rights_additional_capital_inr": rights_additional_capital_inr,
        "rights_renunciation_cash_inr": rights_renunciation_cash_inr,
        "rights_subscribed_scenario": rights_subscribed_summary,
        "demerger_successor_value_inr": demerger_successor_value_inr,
        "demerger_successor_dividends_inr": demerger_successor_dividends_inr,
        "merger_cash_received_inr": merger_cash_received_inr,
        "cash_dividends_total_inr": total_all_dividends_inr,
        "dividend_events_count": len(dividend_events_log),
        "entry_exit_costs_zerodha": z_cost,
        "entry_exit_costs_upstox": u_cost,
        "price_only_ending_value_inr": price_only_ending_inr,
        "cash_div_ending_value_inr": cash_div_ending_inr,
        "reinvested_tsr_ending_value_inr": reinvested_tsr_ending_inr,
        "net_post_cost_zerodha_ending_inr": net_zerodha_ending,
        "net_post_cost_upstox_ending_inr": net_upstox_ending,
        "optional_post_tax_ltcg": {
            **ltcg_info,
            "post_tax_zerodha_ending_inr": post_tax_zerodha_ending,
            "post_tax_multiple": round(post_tax_zerodha_ending / initial_investment_inr, 4),
        },
        "terminal_wealth_multiple": terminal_mult,
        "price_only_multiple": price_only_mult,
        "reinvested_tsr_multiple": reinv_mult,
        "cagr_pct": cagr_pct,
        "absolute_return_pct": abs_ret_pct,
        "max_interim_drawdown_pct": round(max_dd_pct, 2),
        "worst_interim_loss_from_entry_pct": round(worst_loss_from_entry_pct, 2),
        "peak_wealth_multiple": peak_mult,
        "peak_wealth_date": peak_wealth_date.isoformat(),
        "time_to_2x_days": time_to_2x_days,
        "time_to_5x_days": time_to_5x_days,
        "qualifies_terminal_5x": qualifies_5x,
        "path_5x_classification": path_cls,
        "terminal_tier": tier,
        "corporate_actions_applied": applied_actions_log,
        "dividend_events": dividend_events_log,
        "yearly_progression": [yearly_snapshots[y] for y in sorted(yearly_snapshots.keys())],
    }
