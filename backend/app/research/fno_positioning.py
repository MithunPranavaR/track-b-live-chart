"""Phase 4 Stock-Specific F&O Positioning, Basis, Option Chain, Participant Context & MWPL Ban (Section 6).

Non-negotiable rules:
- Confirmed non-F&O stock -> `NOT_APPLICABLE` (triggers approved 5/2.5/2.5 redistribution within Category 7).
- F&O-eligible stock with missing/stale/invalid data -> `DATA_INCOMPLETE` (NEVER `NOT_APPLICABLE`, NO redistribution!).
- Same-contract OI comparison ONLY (`expiry_date` must match prior session's `expiry_date`).
  On contract roll, emit `CONTRACT_ROLL_COMPARISON_LIMITED` — never fabricate organic OI delta across expiries!
- Guarded annualized basis ONLY when `days_to_expiry > 0`.
- Option-chain PCR strictly uses ONE expiry and `ATM ± 5` strikes; OI concentrations are context only.
- Market-wide FII/participant reports remain `MARKET_WIDE_ONLY` and NEVER attribute stock-specific buying.
- NSE F&O ban (>95% MWPL) is `FNO_BAN_DERIVATIVES_ONLY` warning ONLY — NEVER blocks cash-equity purchase!
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.research.config import Phase4Config
from app.research.contracts import FnoQuadrant


def _dec(v: Any) -> Decimal | None:
    if v is None:
        return None
    return Decimal(str(v))


def _q4(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.0001"))


def evaluate_stock_fno_positioning(
    *,
    session_date: date,
    is_fno_eligible: bool,
    contract_master_verified: bool,
    current_contract: dict[str, Any] | None,
    prior_same_contract: dict[str, Any] | None,
    spot_close: Decimal | None,
    option_chain: dict[str, Any] | None,
    mwpl_ban: dict[str, Any] | None,
    cfg: Phase4Config,
) -> dict[str, Any]:
    """Compute stock-specific futures quadrant, basis, option-chain context, and MWPL ban warning."""
    fno_score_cfg = cfg.catalyst_positioning_score["components"]["fno_positioning"]
    min_px_pct = Decimal(str(fno_score_cfg.get("min_price_change_pct", 0.50)))
    min_oi_pct = Decimal(str(fno_score_cfg.get("min_open_interest_change_pct", 5.00)))
    ann_days = Decimal(str((cfg.fno.get("basis") or {}).get("annualization_days", 365)))

    in_fno_ban = bool((mwpl_ban or {}).get("in_fno_ban"))
    mwpl_pct = _dec((mwpl_ban or {}).get("mwpl_utilization_pct"))
    reasons: list[str] = []
    if in_fno_ban:
        reasons.append("FNO_BAN_DERIVATIVES_ONLY")

    # 1. Confirmed non-F&O security -> NOT_APPLICABLE (approved redistribution within Category 7!)
    if not is_fno_eligible:
        if not contract_master_verified:
            reasons.append("FNO_DATA_MISSING_FOR_ELIGIBLE_STOCK")
            return {
                "applicability": "UNKNOWN",
                "status": "DATA_INCOMPLETE",
                "quadrant": FnoQuadrant.DATA_INCOMPLETE.value,
                "roll_status": "CONTRACT_MASTER_UNVERIFIED",
                "in_fno_ban": in_fno_ban,
                "cash_equity_blocked_by_fno_ban": False,
                "mwpl_utilization_pct": float(mwpl_pct) if mwpl_pct is not None else None,
                "basis_pct": None,
                "annualized_basis_pct": None,
                "price_change_pct": None,
                "oi_change_pct": None,
                "option_context": None,
                "basis_option_verdict": "UNKNOWN",
                "reason_codes": reasons,
                "explanation": "Official derivatives contract master unavailable; F&O eligibility cannot be confirmed.",
            }
        reasons.append("FNO_NOT_APPLICABLE_REDISTRIBUTED")
        return {
            "applicability": "NOT_APPLICABLE",
            "status": "NOT_APPLICABLE",
            "quadrant": FnoQuadrant.NOT_APPLICABLE.value,
            "roll_status": "NOT_APPLICABLE",
            "in_fno_ban": False,
            "cash_equity_blocked_by_fno_ban": False,
            "mwpl_utilization_pct": None,
            "basis_pct": None,
            "annualized_basis_pct": None,
            "price_change_pct": None,
            "oi_change_pct": None,
            "option_context": None,
            "basis_option_verdict": "NOT_APPLICABLE",
            "reason_codes": reasons,
            "explanation": "Official contract master confirms no stock derivative contract; 2 F&O points redistributed within Category 7 (5/2.5/2.5).",
        }

    # 2. F&O-eligible stock: missing/stale contract or spot price -> DATA_INCOMPLETE (NEVER NOT_APPLICABLE!)
    if not current_contract or spot_close is None or spot_close <= 0:
        reasons.append("FNO_DATA_MISSING_FOR_ELIGIBLE_STOCK")
        return {
            "applicability": "APPLICABLE",
            "status": "DATA_INCOMPLETE",
            "quadrant": FnoQuadrant.DATA_INCOMPLETE.value,
            "roll_status": "SOURCE_MISSING",
            "in_fno_ban": in_fno_ban,
            "cash_equity_blocked_by_fno_ban": False,
            "mwpl_utilization_pct": float(mwpl_pct) if mwpl_pct is not None else None,
            "basis_pct": None,
            "annualized_basis_pct": None,
            "price_change_pct": None,
            "oi_change_pct": None,
            "option_context": None,
            "basis_option_verdict": "UNKNOWN",
            "reason_codes": reasons,
            "explanation": "F&O-eligible stock is missing required futures contract or aligned spot price; remains DATA_INCOMPLETE (no N/A redistribution).",
        }

    fut_close = _dec(current_contract.get("futures_close"))
    oi_units = current_contract.get("open_interest_units")
    lot_size = int(current_contract.get("lot_size") or 0)
    exp_date = current_contract.get("expiry_date")
    if isinstance(exp_date, str):
        exp_date = date.fromisoformat(exp_date[:10])
    if fut_close is None or fut_close <= 0 or oi_units is None or int(oi_units) < 0 or lot_size <= 0 or not isinstance(exp_date, date):
        reasons.append("FNO_DATA_MISSING_FOR_ELIGIBLE_STOCK")
        return {
            "applicability": "APPLICABLE",
            "status": "DATA_INCOMPLETE",
            "quadrant": FnoQuadrant.DATA_INCOMPLETE.value,
            "roll_status": "INVALID_CONTRACT_DATA",
            "in_fno_ban": in_fno_ban,
            "cash_equity_blocked_by_fno_ban": False,
            "mwpl_utilization_pct": float(mwpl_pct) if mwpl_pct is not None else None,
            "basis_pct": None,
            "annualized_basis_pct": None,
            "price_change_pct": None,
            "oi_change_pct": None,
            "option_context": None,
            "basis_option_verdict": "UNKNOWN",
            "reason_codes": reasons,
            "explanation": "Futures contract failed price/OI/lot-size validation.",
        }

    oi_units_int = int(oi_units)
    oi_contracts = oi_units_int // lot_size
    dte = (exp_date - session_date).days

    # Futures basis & guarded annualization (ONLY if dte > 0!)
    basis_pct = _q4(((fut_close / spot_close) - Decimal("1")) * Decimal("100"))
    ann_basis_pct = _q4(basis_pct * (ann_days / Decimal(dte))) if dte > 0 else None

    # Strictly SAME-CONTRACT comparison check!
    roll_status = "SAME_CONTRACT_COMPARABLE"
    price_chg_pct: Decimal | None = None
    oi_chg_units: int | None = None
    oi_chg_pct: Decimal | None = None
    quadrant = FnoQuadrant.NEUTRAL_OR_AMBIGUOUS.value

    if prior_same_contract is None:
        roll_status = "CONTRACT_ROLL_COMPARISON_LIMITED"
        reasons.append("CONTRACT_ROLL_COMPARISON_LIMITED")
    else:
        prior_exp = prior_same_contract.get("expiry_date")
        if isinstance(prior_exp, str):
            prior_exp = date.fromisoformat(prior_exp[:10])
        if prior_exp != exp_date:
            # REFUSE to compare OI across different expiries!
            roll_status = "CONTRACT_ROLL_COMPARISON_LIMITED"
            reasons.append("CONTRACT_ROLL_COMPARISON_LIMITED")
        else:
            p_close = _dec(prior_same_contract.get("futures_close"))
            p_oi = prior_same_contract.get("open_interest_units")
            if p_close is not None and p_close > 0 and p_oi is not None and int(p_oi) > 0:
                price_chg_pct = _q4(((fut_close / p_close) - Decimal("1")) * Decimal("100"))
                oi_chg_units = oi_units_int - int(p_oi)
                oi_chg_pct = _q4((Decimal(oi_chg_units) / Decimal(int(p_oi))) * Decimal("100"))

                if price_chg_pct >= min_px_pct and oi_chg_pct >= min_oi_pct:
                    quadrant = FnoQuadrant.LONG_BUILDUP.value
                    reasons.append("FNO_LONG_BUILDUP_SUPPORTIVE")
                elif price_chg_pct <= -min_px_pct and oi_chg_pct >= min_oi_pct:
                    quadrant = FnoQuadrant.SHORT_BUILDUP.value
                    reasons.append("FNO_SHORT_BUILDUP_ADVERSE")
                elif price_chg_pct >= min_px_pct and oi_chg_pct <= -min_oi_pct:
                    quadrant = FnoQuadrant.SHORT_COVERING.value
                elif price_chg_pct <= -min_px_pct and oi_chg_pct <= -min_oi_pct:
                    quadrant = FnoQuadrant.LONG_UNWINDING.value
                else:
                    quadrant = FnoQuadrant.NEUTRAL_OR_AMBIGUOUS.value
            else:
                roll_status = "CONTRACT_ROLL_COMPARISON_LIMITED"
                reasons.append("CONTRACT_ROLL_COMPARISON_LIMITED")

    # Option-chain context (STRICTLY same expiry & ATM ± 5 strikes!)
    opt_summary = compute_option_chain_context(
        option_chain=option_chain,
        spot_price=spot_close,
        expected_expiry=exp_date,
        atm_each_side=int((cfg.fno.get("option_chain") or {}).get("atm_strikes_each_side", 5)),
    )

    # Basis & option combined context verdict
    if basis_pct > Decimal("0") and (opt_summary is None or opt_summary["status"] != "VALID" or (opt_summary["pcr_window_oi"] is not None and opt_summary["pcr_window_oi"] >= 0.85)):
        basis_verdict = "SUPPORTIVE"
    elif basis_pct < Decimal("-0.25") or (opt_summary and opt_summary["status"] == "VALID" and opt_summary["pcr_window_oi"] is not None and opt_summary["pcr_window_oi"] < 0.55):
        basis_verdict = "ADVERSE"
    else:
        basis_verdict = "NEUTRAL"

    return {
        "applicability": "APPLICABLE",
        "status": "AVAILABLE",
        "contract_id": current_contract.get("contract_id"),
        "contract_type": current_contract.get("contract_type", "FUTSTK"),
        "expiry_date": exp_date.isoformat(),
        "days_to_expiry": dte,
        "lot_size": lot_size,
        "lot_size_version": current_contract.get("lot_size_version", "effective_dated"),
        "spot_close": float(spot_close),
        "futures_close": float(fut_close),
        "price_change_pct": float(price_chg_pct) if price_chg_pct is not None else None,
        "open_interest_units": oi_units_int,
        "open_interest_contracts": oi_contracts,
        "prev_same_contract_oi_units": int(prior_same_contract["open_interest_units"]) if (prior_same_contract and roll_status == "SAME_CONTRACT_COMPARABLE") else None,
        "oi_change_units": oi_chg_units,
        "oi_change_pct": float(oi_chg_pct) if oi_chg_pct is not None else None,
        "basis_pct": float(basis_pct),
        "annualized_basis_pct": float(ann_basis_pct) if ann_basis_pct is not None else None,
        "annualization_disclaimer": "Simple annualized basis comparison only; not an arbitrage yield or guaranteed return.",
        "quadrant": quadrant,
        "quadrant_thresholds": {"min_price_change_pct": float(min_px_pct), "min_oi_change_pct": float(min_oi_pct)},
        "roll_status": roll_status,
        "option_context": opt_summary,
        "basis_option_verdict": basis_verdict,
        "in_fno_ban": in_fno_ban,
        "cash_equity_blocked_by_fno_ban": False,
        "mwpl_utilization_pct": float(mwpl_pct) if mwpl_pct is not None else None,
        "reason_codes": reasons,
        "explanation": (
            f"Same-contract {exp_date.isoformat()} futures quadrant={quadrant}, "
            f"price_chg={price_chg_pct}%, oi_chg={oi_chg_pct}%, basis={basis_pct}% "
            f"(conventional interpretation only; not proof of participant identity)."
        ),
    }


def compute_option_chain_context(
    *,
    option_chain: dict[str, Any] | None,
    spot_price: Decimal,
    expected_expiry: date | None = None,
    atm_each_side: int = 5,
) -> dict[str, Any] | None:
    """Compute same-expiry ATM ± N strike window PCR and call/put OI concentrations (context only)."""
    if not option_chain:
        return None
    strikes = list(option_chain.get("strikes") or [])
    if not strikes:
        return {"status": "UNAVAILABLE", "pcr_window_oi": None, "reason": "No option strikes present."}

    expiries = {str(s.get("expiry_date") or option_chain.get("expiry_date") or "")[:10] for s in strikes}
    expiries.discard("")
    if len(expiries) > 1:
        return {"status": "INVALID_MIXED_EXPIRY", "pcr_window_oi": None, "reason": f"Mixed expiries detected in option chain: {sorted(expiries)}."}

    chain_exp = next(iter(expiries), None)
    if expected_expiry and chain_exp and chain_exp != expected_expiry.isoformat():
        return {"status": "EXPIRY_MISMATCH", "pcr_window_oi": None, "reason": f"Option expiry {chain_exp} != near futures expiry {expected_expiry.isoformat()}."}

    unique_strikes = sorted({Decimal(str(s["strike_price"])) for s in strikes if s.get("strike_price") is not None})
    if not unique_strikes:
        return {"status": "UNAVAILABLE", "pcr_window_oi": None, "reason": "No valid strike prices."}

    atm_idx = min(range(len(unique_strikes)), key=lambda i: abs(unique_strikes[i] - spot_price))
    lo = max(0, atm_idx - atm_each_side)
    hi = min(len(unique_strikes), atm_idx + atm_each_side + 1)
    window_strikes = set(unique_strikes[lo:hi])

    ce_oi = 0
    pe_oi = 0
    ce_by_strike: dict[Decimal, int] = {}
    pe_by_strike: dict[Decimal, int] = {}
    for s in strikes:
        sp = Decimal(str(s["strike_price"]))
        if sp not in window_strikes:
            continue
        oi = int(s.get("open_interest") or 0)
        if oi < 0:
            continue
        ot = str(s.get("option_type") or "").upper()
        if ot == "CE":
            ce_oi += oi
            ce_by_strike[sp] = ce_by_strike.get(sp, 0) + oi
        elif ot == "PE":
            pe_oi += oi
            pe_by_strike[sp] = pe_by_strike.get(sp, 0) + oi

    if ce_oi == 0 and pe_oi == 0:
        return {"status": "ILLIQUID_ZERO_OI", "pcr_window_oi": None, "reason": "All window option strikes have zero OI; no fake levels generated."}

    pcr = float(_q4(Decimal(pe_oi) / Decimal(ce_oi))) if ce_oi > 0 else None
    max_ce_strike = max(ce_by_strike.items(), key=lambda kv: kv[1])[0] if ce_by_strike and max(ce_by_strike.values()) > 0 else None
    max_pe_strike = max(pe_by_strike.items(), key=lambda kv: kv[1])[0] if pe_by_strike and max(pe_by_strike.values()) > 0 else None

    return {
        "status": "VALID",
        "expiry_date": chain_exp,
        "snapshot_at": option_chain.get("snapshot_at"),
        "atm_strike": float(unique_strikes[atm_idx]),
        "strike_window_each_side": atm_each_side,
        "valid_strike_count": len(window_strikes),
        "window_call_oi": ce_oi,
        "window_put_oi": pe_oi,
        "pcr_window_oi": pcr,
        "max_call_oi_strike": float(max_ce_strike) if max_ce_strike is not None else None,
        "max_put_oi_strike": float(max_pe_strike) if max_pe_strike is not None else None,
        "context_disclaimer": "Option OI concentrations are observational context ONLY — never guaranteed support/resistance.",
    }
