"""Options Greeks & Implied Volatility Analytics Engine.

Strictly separates:
- LIVE_PROVIDER_GREEKS: Direct observations from Upstox Put/Call Option Chain or Market Data Feed V3.
- MODELLED_GREEKS: Analytical Black-Scholes-Merton estimates computed from observed option premium,
  spot price, strike, and time-to-expiry (because Upstox expired historical option candles do not include historical Greeks).
- GREEKS_UNAVAILABLE: Explicit state when required inputs are absent or invalid.
"""
from __future__ import annotations

import math
from typing import Any, Literal

GreeksSource = Literal[
    "LIVE_PROVIDER_GREEKS",
    "HISTORICAL_PROVIDER_GREEKS",
    "MODELLED_GREEKS",
    "GREEKS_UNAVAILABLE",
]

MODEL_VERSION = "black_scholes_merton_v2"
DEFAULT_RISK_FREE_RATE = 0.065  # 6.50% India benchmark proxy
DEFAULT_DIVIDEND_YIELD = 0.012  # 1.20% NIFTY 50 dividend yield proxy


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return (1.0 / math.sqrt(2.0 * math.pi)) * math.exp(-0.5 * x * x)


def bs_option_price(
    spot: float,
    strike: float,
    t_years: float,
    sigma: float,
    option_type: str,
    r: float = DEFAULT_RISK_FREE_RATE,
    q: float = DEFAULT_DIVIDEND_YIELD,
) -> float:
    if spot <= 0 or strike <= 0:
        return 0.0
    if t_years <= 1e-6 or sigma <= 1e-4:
        return max(0.0, spot - strike) if option_type.upper() == "CE" else max(0.0, strike - spot)
    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t_years) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    if option_type.upper() == "CE":
        return spot * math.exp(-q * t_years) * _norm_cdf(d1) - strike * math.exp(-r * t_years) * _norm_cdf(d2)
    return strike * math.exp(-r * t_years) * _norm_cdf(-d2) - spot * math.exp(-q * t_years) * _norm_cdf(-d1)


def solve_implied_volatility(
    market_premium: float,
    spot: float,
    strike: float,
    t_years: float,
    option_type: str,
    r: float = DEFAULT_RISK_FREE_RATE,
    q: float = DEFAULT_DIVIDEND_YIELD,
) -> float | None:
    """Solve for Black-Scholes Implied Volatility (in decimal, e.g. 0.15 = 15%) using bisection."""
    if market_premium <= 0 or spot <= 0 or strike <= 0 or t_years <= 1e-5:
        return None
    intrinsic = max(0.0, spot - strike) if option_type.upper() == "CE" else max(0.0, strike - spot)
    if market_premium < intrinsic * 0.98:
        return None

    low_vol = 0.02
    high_vol = 3.00
    for _ in range(40):
        mid_vol = 0.5 * (low_vol + high_vol)
        price = bs_option_price(spot, strike, t_years, mid_vol, option_type, r=r, q=q)
        if abs(price - market_premium) < 0.02:
            return round(mid_vol, 6)
        if price > market_premium:
            high_vol = mid_vol
        else:
            low_vol = mid_vol
    return round(0.5 * (low_vol + high_vol), 6)


def calculate_modelled_greeks(
    *,
    spot_price: float,
    strike_price: float,
    option_premium: float,
    option_type: str,
    time_to_expiry_years: float,
    calculation_timestamp: int | None = None,
    dte: int | None = None,
    expiry_date: str | None = None,
    risk_free_rate: float = DEFAULT_RISK_FREE_RATE,
    dividend_yield: float = DEFAULT_DIVIDEND_YIELD,
) -> dict[str, Any]:
    """Compute analytical option Greeks explicitly tagged as MODELLED_GREEKS with complete quantitative provenance."""
    t_eff = max(1.0 / (365.0 * 24.0), float(time_to_expiry_years))
    if spot_price <= 0 or strike_price <= 0 or option_premium <= 0:
        return {
            "source": "GREEKS_UNAVAILABLE",
            "model_type": "BlackScholesMerton",
            "model_version": MODEL_VERSION,
            "calculation_timestamp": calculation_timestamp,
            "underlying_price": round(spot_price, 2) if spot_price > 0 else None,
            "strike_price": round(strike_price, 2) if strike_price > 0 else None,
            "time_to_expiry_years": round(t_eff, 6),
            "dte": dte,
            "expiry_date": expiry_date,
            "delta": None,
            "gamma": None,
            "theta": None,
            "vega": None,
            "rho": None,
            "iv": None,
            "iv_pct": None,
            "assumptions": {
                "model": "BlackScholesMerton",
                "risk_free_rate": risk_free_rate,
                "dividend_yield": dividend_yield,
                "calculation_version": MODEL_VERSION,
            },
        }

    sigma = solve_implied_volatility(
        option_premium,
        spot_price,
        strike_price,
        t_eff,
        option_type,
        r=risk_free_rate,
        q=dividend_yield,
    )
    if sigma is None or sigma <= 0:
        return {
            "source": "GREEKS_UNAVAILABLE",
            "model_type": "BlackScholesMerton",
            "model_version": MODEL_VERSION,
            "calculation_timestamp": calculation_timestamp,
            "underlying_price": round(spot_price, 2),
            "strike_price": round(strike_price, 2),
            "time_to_expiry_years": round(t_eff, 6),
            "dte": dte,
            "expiry_date": expiry_date,
            "delta": None,
            "gamma": None,
            "theta": None,
            "vega": None,
            "rho": None,
            "iv": None,
            "iv_pct": None,
            "assumptions": {
                "model": "BlackScholesMerton",
                "risk_free_rate": risk_free_rate,
                "dividend_yield": dividend_yield,
                "calculation_version": MODEL_VERSION,
            },
        }

    sqrt_t = math.sqrt(t_eff)
    d1 = (math.log(spot_price / strike_price) + (risk_free_rate - dividend_yield + 0.5 * sigma * sigma) * t_eff) / (
        sigma * sqrt_t
    )
    d2 = d1 - sigma * sqrt_t
    pdf_d1 = _norm_pdf(d1)
    disc_q = math.exp(-dividend_yield * t_eff)
    disc_r = math.exp(-risk_free_rate * t_eff)

    is_call = option_type.upper() == "CE"
    delta = disc_q * _norm_cdf(d1) if is_call else -disc_q * _norm_cdf(-d1)
    gamma = (disc_q * pdf_d1) / (spot_price * sigma * sqrt_t)
    vega = (spot_price * disc_q * pdf_d1 * sqrt_t) / 100.0  # per 1% IV change

    term1 = -(spot_price * disc_q * pdf_d1 * sigma) / (2.0 * sqrt_t)
    if is_call:
        theta_annual = (
            term1
            - risk_free_rate * strike_price * disc_r * _norm_cdf(d2)
            + dividend_yield * spot_price * disc_q * _norm_cdf(d1)
        )
        rho = (strike_price * t_eff * disc_r * _norm_cdf(d2)) / 100.0
    else:
        theta_annual = (
            term1
            + risk_free_rate * strike_price * disc_r * _norm_cdf(-d2)
            - dividend_yield * spot_price * disc_q * _norm_cdf(-d1)
        )
        rho = -(strike_price * t_eff * disc_r * _norm_cdf(-d2)) / 100.0

    theta_daily = theta_annual / 365.0

    return {
        "source": "MODELLED_GREEKS",
        "model_type": "BlackScholesMerton",
        "model_version": MODEL_VERSION,
        "calculation_timestamp": calculation_timestamp,
        "underlying_price": round(spot_price, 2),
        "strike_price": round(strike_price, 2),
        "option_premium": round(option_premium, 2),
        "option_type": option_type.upper(),
        "time_to_expiry_years": round(t_eff, 6),
        "dte": dte,
        "expiry_date": expiry_date,
        "iv": round(sigma * 100.0, 2),
        "iv_pct": round(sigma * 100.0, 2),
        "delta": round(delta, 4),
        "gamma": round(gamma, 6),
        "theta": round(theta_daily, 4),
        "vega": round(vega, 4),
        "rho": round(rho, 4),
        "assumptions": {
            "model": "BlackScholesMerton",
            "risk_free_rate": risk_free_rate,
            "dividend_yield": dividend_yield,
            "time_to_expiry_years": round(t_eff, 6),
            "calculation_version": MODEL_VERSION,
        },
    }


def normalize_live_provider_greeks(raw_greeks: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize Upstox option chain Greeks and tag them explicitly as LIVE_PROVIDER_GREEKS."""
    if not isinstance(raw_greeks, dict) or not raw_greeks:
        return {
            "source": "GREEKS_UNAVAILABLE",
            "delta": None,
            "gamma": None,
            "theta": None,
            "vega": None,
            "iv": None,
            "iv_pct": None,
            "pop": None,
            "pop_pct": None,
        }
    iv_val = float(raw_greeks["iv"]) if raw_greeks.get("iv") is not None else None
    pop_val = float(raw_greeks["pop"]) if raw_greeks.get("pop") is not None else None
    return {
        "source": "LIVE_PROVIDER_GREEKS",
        "delta": float(raw_greeks["delta"]) if raw_greeks.get("delta") is not None else None,
        "gamma": float(raw_greeks["gamma"]) if raw_greeks.get("gamma") is not None else None,
        "theta": float(raw_greeks["theta"]) if raw_greeks.get("theta") is not None else None,
        "vega": float(raw_greeks["vega"]) if raw_greeks.get("vega") is not None else None,
        "iv": iv_val,
        "iv_pct": iv_val,
        "pop": pop_val,
        "pop_pct": pop_val,
    }


extract_live_provider_greeks = normalize_live_provider_greeks
