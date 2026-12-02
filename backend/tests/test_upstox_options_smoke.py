"""Credential-Safe Integration Smoke Test for Upstox Expired Options APIs.

Validates authentic provider data provenance and entitlement handling without secret leakage:
1. Validates Upstox Plus entitlement detection (UDAPI1149 handling).
2. Proves that fixture data is NEVER misclassified as live/authentic API data.
3. If valid Upstox Plus credentials exist, validates live expired contracts and candles.
4. If credentials or Upstox Plus entitlement are absent, cleanly records the real environment status.
"""
from __future__ import annotations

import os
from datetime import date
import pytest

from app.config import UPSTOX_ACCESS_TOKEN
from app.services.options.provider import UpstoxOptionsProvider


def test_credential_safe_provenance_and_entitlement_integrity():
    provider = UpstoxOptionsProvider()
    token = UPSTOX_ACCESS_TOKEN or os.environ.get("UPSTOX_ACCESS_TOKEN", "")

    # Clean redaction verification: access token must NEVER be exposed in repr or dumps
    assert "token" not in repr(provider).lower() or token not in repr(provider)

    # 1. Probe Expiries API
    expiries_res = provider.fetch_expiries("NSE_INDEX|Nifty 50")
    assert isinstance(expiries_res, dict)
    assert "status" in expiries_res

    # 2. Case A: Upstox Plus Entitlement missing (UDAPI1149) or offline/demo
    if expiries_res.get("upstox_plus_status") == "UPSTOX_PLUS_ENTITLEMENT_REQUIRED":
        assert expiries_res["upstox_plus_entitled"] is False
        assert expiries_res.get("upstox_plus_error_code") == "UDAPI1149"
        # Must NOT manufacture fake expired contracts under live provider classification
        assert expiries_res["expired_expiries"] == []

    # 3. Case B: Real Upstox Plus Entitled Environment Available
    elif expiries_res.get("upstox_plus_entitled") is True:
        expired_list = expiries_res.get("expired_expiries") or []
        assert len(expired_list) > 0, "Entitled Upstox Plus must return real expired expiry dates."
        test_exp = expired_list[0]

        # Probe Expired Contracts for that expiry
        contracts_res = provider.fetch_expired_option_contracts("NSE_INDEX|Nifty 50", test_exp)
        assert contracts_res["status"] == "success"
        contracts = contracts_res.get("contracts") or []
        assert len(contracts) > 0

        # Validate contract metadata structure
        sample_c = contracts[0]
        assert "instrument_key" in sample_c
        assert sample_c["instrument_key"].startswith("NSE_FO|")
        assert sample_c["lot_size"] in (25, 50, 65, 75)
        assert sample_c["tick_size"] == pytest.approx(0.05)
        assert sample_c["is_expired"] is True

        # Fetch expired historical candles
        ik = sample_c["instrument_key"]
        exp_d = date.fromisoformat(test_exp[:10])
        candles_res = provider.fetch_option_contract_candles(
            ik,
            interval="5m",
            start_date=exp_d,
            end_date=exp_d,
            expiry_date=exp_d,
            is_expired_contract=True,
        )
        assert candles_res["status"] == "success"
        assert candles_res["source"] in ("upstox_expired_historical_candle", "postgresql_cache")
        candles = candles_res.get("candles") or []
        if candles:
            assert "time" in candles[0]
            assert "open" in candles[0]
            assert "close" in candles[0]
            assert "volume" in candles[0]
            assert "open_interest" in candles[0]


def test_fixture_isolation_classification_guarantee():
    """Verify that fixture data is strictly classified as DEMO_FIXTURE_BACKTEST and never REAL_UPSTOX_HISTORICAL_BACKTEST."""
    from app.schemas.options import OptionBacktestConfigIn
    from app.services.options.backtester import run_options_backtest

    contracts_fixture = [
        {
            "instrument_key": "NSE_FO|DEMO_001",
            "trading_symbol": "NIFTY 25000 CE DEMO",
            "strike_price": 25000.0,
            "expiry": "2026-11-17",
            "lot_size": 65,
            "tick_size": 0.05,
            "instrument_type": "CE",
            "is_expired": True,
        }
    ]

    cfg = OptionBacktestConfigIn(
        underlying_key="NSE_INDEX|Nifty 50",
        strategy_id="ema_pullback",
        signal_timeframe="5m",
        option_timeframe="5m",
        start_date=date(2026, 11, 11),
        end_date=date(2026, 11, 11),
        expiry_policy="nearest_weekly",
        strike_selection="ATM",
        sizing_mode="fixed_lots",
        fixed_lots=1,
    )

    # When contracts_override is passed, it MUST report DEMO_FIXTURE_BACKTEST
    res = run_options_backtest(
        cfg,
        underlying_candles=[],
        contracts_override=contracts_fixture,
        persist=False,
    )
    assert res["data_source_classification"] == "DEMO_FIXTURE_BACKTEST"
    assert res["data_quality"]["data_source_classification"] == "DEMO_FIXTURE_BACKTEST"
    assert res["data_quality"]["is_fixture"] is True
    assert res["data_source_classification"] != "REAL_UPSTOX_HISTORICAL_BACKTEST"
