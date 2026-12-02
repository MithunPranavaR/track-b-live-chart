"""Point-in-Time Historical Option Contract & Strike Selection Engine.

Resolves the exact tradable CE/PE option contract at signal timestamp `T` using only
information available at `T` (underlying spot price at signal close, contract expiry
calendar, moneyness rules, and lot/tick specifications).
"""
from __future__ import annotations

from datetime import date
from typing import Any


def map_signal_direction_to_option_type(
    signal_direction: str,
    direction_mapping: str = "both",
) -> tuple[str | None, str | None]:
    """Map an underlying strategy signal ('LONG' or 'SHORT') to a long option purchase ('CE' or 'PE').

    Returns `(option_type, rejection_reason)`.
    """
    sig_dir = str(signal_direction or "").upper()
    mapping = str(direction_mapping or "both").lower()

    if mapping == "inverse":
        if sig_dir == "LONG":
            return "PE", None
        if sig_dir == "SHORT":
            return "CE", None
        return None, "INVALID_SIGNAL_DIRECTION"

    if sig_dir == "LONG":
        if mapping in ("both", "ce_only"):
            return "CE", None
        return None, "SKIPPED_BY_PE_ONLY_DIRECTION_FILTER"

    if sig_dir == "SHORT":
        if mapping in ("both", "pe_only"):
            return "PE", None
        return None, "SKIPPED_BY_CE_ONLY_DIRECTION_FILTER"

    return None, "INVALID_SIGNAL_DIRECTION"


def select_eligible_expiry(
    available_contracts: list[dict[str, Any]],
    signal_date: date,
    *,
    expiry_policy: str = "nearest_weekly",
    fixed_expiry_date: str | None = None,
    min_dte: int = 0,
    max_dte: int = 90,
) -> tuple[date | None, str | None]:
    """Select the target expiry date on or after `signal_date` without look-ahead bias."""
    if not available_contracts:
        return None, "NO_CONTRACTS_IN_UNIVERSE"

    exp_meta: dict[date, bool] = {}
    for c in available_contracts:
        exp_str = str(c.get("expiry") or "")[:10]
        if not exp_str:
            continue
        try:
            exp_dt = date.fromisoformat(exp_str)
        except ValueError:
            continue
        if exp_dt >= signal_date:
            exp_meta[exp_dt] = bool(c.get("weekly", True))

    if not exp_meta:
        return None, "CONTRACT_AFTER_EXPIRY_OR_HISTORICAL_EXPIRY_UNAVAILABLE"

    sorted_exps = sorted(exp_meta.keys())

    if expiry_policy == "fixed_expiry" and fixed_expiry_date:
        try:
            target_dt = date.fromisoformat(str(fixed_expiry_date)[:10])
        except ValueError:
            return None, "INVALID_FIXED_EXPIRY_DATE"
        if target_dt < signal_date:
            return None, "CONTRACT_NOT_VALID_AT_SIGNAL_TIME_ALREADY_EXPIRED"
        if (target_dt - signal_date).days > max(max_dte, 90):
            return None, "CONTRACT_NOT_LISTED_AT_SIGNAL_TIME"
        if target_dt not in exp_meta:
            return None, "FIXED_EXPIRY_NOT_FOUND_IN_CONTRACT_MASTER"
        return target_dt, None

    # Filter by DTE bounds — never match a historical signal to a contract years in the future
    dte_eligible = [dt for dt in sorted_exps if min_dte <= (dt - signal_date).days <= max_dte]
    if not dte_eligible:
        # Allow up to active listing horizon (65 days) only if user's max_dte was tighter than the nearest listed monthly
        listing_horizon_days = max(max_dte, 65)
        dte_eligible = [dt for dt in sorted_exps if min_dte <= (dt - signal_date).days <= listing_horizon_days]
    if not dte_eligible:
        return None, "NO_EXPIRY_MATCHING_DTE_CONSTRAINTS"

    if expiry_policy == "nearest_weekly":
        return dte_eligible[0], None
    if expiry_policy == "next_weekly":
        return dte_eligible[1] if len(dte_eligible) >= 2 else dte_eligible[0], None
    if expiry_policy == "current_monthly":
        monthlies = [dt for dt in dte_eligible if not exp_meta.get(dt, True)]
        return monthlies[0] if monthlies else dte_eligible[0], None
    return dte_eligible[0], None


def select_option_contract_at_signal(
    available_contracts: list[dict[str, Any]],
    *,
    signal_date: date,
    signal_spot_price: float,
    option_type: str,
    expiry_policy: str = "nearest_weekly",
    fixed_expiry_date: str | None = None,
    min_dte: int = 0,
    max_dte: int = 90,
    strike_selection: str = "ATM",
    strike_offset_steps: int = 0,
    target_premium: float = 150.0,
    known_pre_signal_premiums: dict[str, float] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Select the exact tradable CE/PE option contract at the signal timestamp `T`.

    Moneyness convention:
    - `ATM`: strike nearest to `signal_spot_price`
    - `ITM_1`: 1 strike step In-The-Money (lower strike for CE, higher strike for PE)
    - `ITM_2`: 2 strike steps In-The-Money
    - `OTM_1`: 1 strike step Out-Of-The-Money (higher strike for CE, lower strike for PE)
    - `OTM_2`: 2 strike steps Out-Of-The-Money
    - `STRIKE_OFFSET`: `strike_offset_steps` where `+k` = `k` steps OTM and `-k` = `k` steps ITM
    """
    if signal_spot_price <= 0:
        return None, "INVALID_UNDERLYING_SPOT_PRICE"

    target_expiry, exp_err = select_eligible_expiry(
        available_contracts,
        signal_date,
        expiry_policy=expiry_policy,
        fixed_expiry_date=fixed_expiry_date,
        min_dte=min_dte,
        max_dte=max_dte,
    )
    if target_expiry is None:
        return None, exp_err or "HISTORICAL_EXPIRY_UNAVAILABLE"

    exp_iso = target_expiry.isoformat()
    opt_type = option_type.upper()
    candidates = [
        c
        for c in available_contracts
        if str(c.get("expiry") or "")[:10] == exp_iso
        and str(c.get("instrument_type") or "").upper() == opt_type
        and float(c.get("strike_price") or 0.0) > 0
        and int(c.get("lot_size") or 0) > 0
    ]
    if not candidates:
        return None, "EXPIRED_CONTRACT_NOT_FOUND"

    candidates.sort(key=lambda c: float(c["strike_price"]))
    strikes = [float(c["strike_price"]) for c in candidates]

    atm_idx = min(range(len(strikes)), key=lambda idx: abs(strikes[idx] - signal_spot_price))

    mode = str(strike_selection or "ATM").upper()
    if mode == "TARGET_PREMIUM":
        if not known_pre_signal_premiums:
            return candidates[atm_idx], None
        valid_Prem = [
            (c, abs(known_pre_signal_premiums[c["instrument_key"]] - target_premium))
            for c in candidates
            if c["instrument_key"] in known_pre_signal_premiums and known_pre_signal_premiums[c["instrument_key"]] > 0
        ]
        if not valid_Prem:
            return None, "TARGET_PREMIUM_QUOTES_UNAVAILABLE_AT_SIGNAL_TIME"
        valid_Prem.sort(key=lambda pair: pair[1])
        return valid_Prem[0][0], None

    offset_otm_steps = 0
    if mode == "ATM":
        offset_otm_steps = 0
    elif mode == "ITM_1":
        offset_otm_steps = -1
    elif mode == "ITM_2":
        offset_otm_steps = -2
    elif mode == "OTM_1":
        offset_otm_steps = 1
    elif mode == "OTM_2":
        offset_otm_steps = 2
    elif mode == "STRIKE_OFFSET":
        offset_otm_steps = int(strike_offset_steps)

    # For CE: OTM (+1) means higher strike index (+1); ITM (-1) means lower strike index (-1).
    # For PE: OTM (+1) means lower strike index (-1); ITM (-1) means higher strike index (+1).
    if opt_type == "CE":
        chosen_idx = atm_idx + offset_otm_steps
    else:
        chosen_idx = atm_idx - offset_otm_steps

    if chosen_idx < 0 or chosen_idx >= len(candidates):
        return None, "STRIKE_OFFSET_OUT_OF_AVAILABLE_CHAIN_BOUNDS"

    chosen = dict(candidates[chosen_idx])
    chosen["moneyness"] = (
        "ATM"
        if offset_otm_steps == 0
        else (f"OTM+{offset_otm_steps}" if offset_otm_steps > 0 else f"ITM{offset_otm_steps}")
    )
    chosen["atm_strike_at_signal"] = strikes[atm_idx]
    return chosen, None
