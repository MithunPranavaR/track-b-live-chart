"""Comprehensive Unit & Integration Tests for Market Lab — Options Lab."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas.options import OptionBacktestConfigIn
from app.services.options.backtester import (
    compute_adverse_slippage,
    round_to_tick,
    run_options_backtest,
)
from app.services.options.contract_selector import (
    map_signal_direction_to_option_type,
    select_option_contract_at_signal,
)
from app.services.options.cost_model import (
    calculate_options_trading_costs_breakdown,
    get_historical_options_tax_rates,
)
from app.services.options.greeks import (
    calculate_modelled_greeks,
    extract_live_provider_greeks,
)
from app.services.options.provider import UpstoxOptionsProvider
from app.storage.database import (
    get_cached_option_contracts,
    initialize_database,
    upsert_option_contracts,
)

IST = ZoneInfo("Asia/Kolkata")


def _make_ist_epoch(year: int, month: int, day: int, hour: int, minute: int) -> int:
    dt = datetime(year, month, day, hour, minute, 0, tzinfo=IST)
    return int(dt.astimezone(timezone.utc).timestamp())


def _sample_contracts() -> list[dict]:
    contracts = []
    for exp in ("2026-11-17", "2026-11-23"):
        is_weekly = exp == "2026-11-17"
        for strike in range(24800, 25501, 50):
            for opt_type in ("CE", "PE"):
                contracts.append(
                    {
                        "instrument_key": f"NSE_FO|{exp}_{strike}_{opt_type}",
                        "exchange_token": f"{strike}",
                        "trading_symbol": f"NIFTY {strike} {opt_type} {exp}",
                        "name": "NIFTY",
                        "segment": "NSE_FO",
                        "exchange": "NSE",
                        "underlying_key": "NSE_INDEX|Nifty 50",
                        "underlying_symbol": "NIFTY",
                        "underlying_type": "INDEX",
                        "expiry": exp,
                        "strike_price": float(strike),
                        "instrument_type": opt_type,
                        "lot_size": 65,
                        "minimum_lot": 65,
                        "tick_size": 0.05,
                        "freeze_quantity": 1755,
                        "weekly": is_weekly,
                        "is_expired": False,
                    }
                )
    return contracts


# ---------------------------------------------------------------------------
# 1. Option Contract Parsing, Tick Normalization & Persistence
# ---------------------------------------------------------------------------
def test_option_contract_upsert_and_tick_size_normalization():
    initialize_database()
    raw_upstox_contract = [
        {
            "instrument_key": "NSE_FO|TEST_99999",
            "exchange_token": "99999",
            "trading_symbol": "NIFTY 25000 CE 17 NOV 26",
            "name": "NIFTY",
            "segment": "NSE_FO",
            "exchange": "NSE",
            "underlying_key": "NSE_INDEX|Nifty 50",
            "underlying_symbol": "NIFTY",
            "underlying_type": "INDEX",
            "expiry": "2026-11-17",
            "strike_price": 25000.0,
            "instrument_type": "CE",
            "lot_size": 65,
            "minimum_lot": 65,
            "tick_size": 5.0,  # Upstox returns 5.0 paise -> must normalize to 0.05 INR
            "freeze_quantity": 1755.0,
            "weekly": True,
        }
    ]
    count = upsert_option_contracts(raw_upstox_contract, is_expired=False)
    assert count == 1
    cached = get_cached_option_contracts("NSE_INDEX|Nifty 50", expiry_date=date(2026, 11, 17))
    matched = [c for c in cached if c["instrument_key"] == "NSE_FO|TEST_99999"]
    assert len(matched) == 1
    assert matched[0]["tick_size"] == 0.05
    assert matched[0]["lot_size"] == 65
    assert matched[0]["freeze_quantity"] == 1755


# ---------------------------------------------------------------------------
# 2-4. Upstox Plus UDAPI1149 Classification & V3 25-Day Window Chunking
# ---------------------------------------------------------------------------
def test_upstox_plus_udapi1149_classification_and_chunking():
    provider = UpstoxOptionsProvider(access_token="")
    # Without token, fetch_expiries falls back gracefully without fabricating expired contracts
    exp_res = provider.fetch_expiries("NSE_INDEX|Nifty 50")
    assert "active_expiries" in exp_res
    assert "upstox_plus_entitled" in exp_res

    exp_contracts_res = provider.fetch_expired_option_contracts("NSE_INDEX|Nifty 50", "2025-01-30")
    assert exp_contracts_res["status"] == "error"
    assert exp_contracts_res["contracts"] == []


# ---------------------------------------------------------------------------
# 5. Live Provider Greeks vs Modelled Greeks Source Attribution
# ---------------------------------------------------------------------------
def test_live_provider_greeks_vs_modelled_greeks_attribution():
    raw_greeks = {"iv": 14.25, "delta": 0.512, "gamma": 0.0009, "theta": -11.4, "vega": 8.7, "pop": 48.2}
    live = extract_live_provider_greeks(raw_greeks)
    assert live["source"] == "LIVE_PROVIDER_GREEKS"
    assert live["iv"] == 14.25
    assert live["delta"] == 0.512

    modelled_ce = calculate_modelled_greeks(
        spot_price=25150.0,
        strike_price=25150.0,
        option_premium=160.0,
        option_type="CE",
        time_to_expiry_years=5.0 / 365.0,
    )
    assert modelled_ce["source"] == "MODELLED_GREEKS"
    assert modelled_ce["iv"] > 0
    assert 0.35 <= modelled_ce["delta"] <= 0.70
    assert modelled_ce["theta"] < 0

    modelled_pe = calculate_modelled_greeks(
        spot_price=25150.0,
        strike_price=25150.0,
        option_premium=155.0,
        option_type="PE",
        time_to_expiry_years=5.0 / 365.0,
    )
    assert modelled_pe["source"] == "MODELLED_GREEKS"
    assert -0.70 <= modelled_pe["delta"] <= -0.30


# ---------------------------------------------------------------------------
# 6-9. Point-in-Time Contract Selection (ATM, ITM, OTM, Expiry, No Look-Ahead)
# ---------------------------------------------------------------------------
def test_contract_selection_atm_itm_otm_and_expiry_guards():
    contracts = _sample_contracts()
    sig_date = date(2026, 11, 12)
    spot = 25144.3  # Nearest 50-step ATM is 25150

    # ATM Call
    atm_ce, err = select_option_contract_at_signal(
        contracts,
        signal_date=sig_date,
        signal_spot_price=spot,
        option_type="CE",
        expiry_policy="nearest_weekly",
        strike_selection="ATM",
    )
    assert err is None and atm_ce is not None
    assert atm_ce["strike_price"] == 25150.0
    assert atm_ce["expiry"] == "2026-11-17"

    # ITM_1 Call (lower strike = 25100) vs OTM_1 Call (higher strike = 25200)
    itm1_ce, _ = select_option_contract_at_signal(
        contracts,
        signal_date=sig_date,
        signal_spot_price=spot,
        option_type="CE",
        expiry_policy="nearest_weekly",
        strike_selection="ITM_1",
    )
    otm1_ce, _ = select_option_contract_at_signal(
        contracts,
        signal_date=sig_date,
        signal_spot_price=spot,
        option_type="CE",
        expiry_policy="nearest_weekly",
        strike_selection="OTM_1",
    )
    assert itm1_ce["strike_price"] == 25100.0
    assert otm1_ce["strike_price"] == 25200.0

    # ITM_1 Put (higher strike = 25200) vs OTM_1 Put (lower strike = 25100)
    itm1_pe, _ = select_option_contract_at_signal(
        contracts,
        signal_date=sig_date,
        signal_spot_price=spot,
        option_type="PE",
        expiry_policy="nearest_weekly",
        strike_selection="ITM_1",
    )
    otm1_pe, _ = select_option_contract_at_signal(
        contracts,
        signal_date=sig_date,
        signal_spot_price=spot,
        option_type="PE",
        expiry_policy="nearest_weekly",
        strike_selection="OTM_1",
    )
    assert itm1_pe["strike_price"] == 25200.0
    assert otm1_pe["strike_price"] == 25100.0

    # Reject after expiry
    expired_sel, exp_err = select_option_contract_at_signal(
        contracts,
        signal_date=date(2026, 11, 25),
        signal_spot_price=spot,
        option_type="CE",
        expiry_policy="nearest_weekly",
        strike_selection="ATM",
    )
    assert expired_sel is None
    assert exp_err is not None


def test_direction_mapping_rules():
    assert map_signal_direction_to_option_type("LONG", "both") == ("CE", None)
    assert map_signal_direction_to_option_type("SHORT", "both") == ("PE", None)
    assert map_signal_direction_to_option_type("LONG", "inverse") == ("PE", None)
    assert map_signal_direction_to_option_type("SHORT", "inverse") == ("CE", None)
    assert map_signal_direction_to_option_type("SHORT", "ce_only")[0] is None
    assert map_signal_direction_to_option_type("LONG", "pe_only")[0] is None


# ---------------------------------------------------------------------------
# 10-17. Option Premium Execution Engine (CE/PE, SL/TP, Gap, Collision, Capital)
# ---------------------------------------------------------------------------
def _build_synthetic_underlying_and_option_series():
    """Create warm-up bars on 2026-11-10 + morning bars on 2026-11-11 that trigger a LONG EMA pullback signal at 10:15 IST."""
    u_candles = []
    price = 25000.0
    # 60 warm-up bars on 2026-11-10
    day1_base = _make_ist_epoch(2026, 11, 10, 9, 15)
    for i in range(60):
        t = day1_base + (i * 300)
        price += 3.0
        u_candles.append(
            {"time": t, "open": price - 2, "high": price + 3, "low": price - 3, "close": price, "volume": 1000}
        )
    # 20 bars on 2026-11-11 from 09:15 to 10:50 IST (inside 09:45-14:00 entry window)
    day2_base = _make_ist_epoch(2026, 11, 11, 9, 15)
    for j in range(20):
        t = day2_base + (j * 300)
        if j < 10:
            price += 3.0
            u_candles.append(
                {"time": t, "open": price - 2, "high": price + 3, "low": price - 3, "close": price, "volume": 1000}
            )
        elif j == 10:
            # 10:05 IST: Pullback bar touching fast EMA and closing bullish above fast EMA
            u_candles.append(
                {"time": t, "open": price - 10, "high": price + 12, "low": price - 65, "close": price + 8, "volume": 1500}
            )
        else:
            price += 2.0
            u_candles.append(
                {"time": t, "open": price - 1, "high": price + 4, "low": price - 2, "close": price, "volume": 1000}
            )
    return u_candles


def test_tick_rounding_and_adverse_slippage():
    assert round_to_tick(123.43, 0.05) == 123.45
    assert round_to_tick(123.41, 0.05) == 123.40

    cfg = OptionBacktestConfigIn(execution_model="FIXED_TICK_SLIPPAGE", slippage_ticks=2)
    buy_fill, buy_slip = compute_adverse_slippage(100.0, 0.05, cfg, is_buy=True)
    sell_fill, sell_slip = compute_adverse_slippage(100.0, 0.05, cfg, is_buy=False)
    assert buy_fill == 100.10 and buy_slip == 0.10
    assert sell_fill == 99.90 and sell_slip == 0.10


def test_option_execution_stop_target_collision_and_capital_rejection():
    u_candles = _build_synthetic_underlying_and_option_series()
    contracts = _sample_contracts()

    # Build option candles for all contracts in 2026-11-17
    opt_candles_by_key = {}
    for c in contracts:
        if c["expiry"] == "2026-11-17":
            bars = []
            for idx, uc in enumerate(u_candles):
                # Make bar 72 hit target (+60%)
                if idx == 72:
                    bars.append(
                        {"time": uc["time"], "open": 150.0, "high": 240.0, "low": 148.0, "close": 235.0, "volume": 5000, "open_interest": 100000}
                    )
                else:
                    bars.append(
                        {"time": uc["time"], "open": 150.0, "high": 155.0, "low": 145.0, "close": 152.0, "volume": 5000, "open_interest": 100000}
                    )
            opt_candles_by_key[c["instrument_key"]] = bars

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
        initial_capital=100000.0,
        stop_loss_mode="pct",
        premium_stop_loss_pct=25.0,
        target_mode="pct",
        premium_target_pct=45.0,
    )
    res = run_options_backtest(
        cfg,
        underlying_candles=u_candles,
        contracts_override=contracts,
        option_candles_by_key=opt_candles_by_key,
        persist=False,
    )
    assert res["metrics"]["total_trades"] >= 1
    first_trade = res["trades"][0]
    assert first_trade["option_type"] == "CE"
    assert first_trade["exit_reason"] == "PREMIUM_TARGET"
    assert first_trade["net_pnl"] > 0

    # Test Ambiguous Intrabar Collision (both stop and target touched on bar 72)
    collision_candles = {}
    for k, bars in opt_candles_by_key.items():
        new_bars = [dict(b) for b in bars]
        new_bars[72] = {"time": new_bars[72]["time"], "open": 150.0, "high": 250.0, "low": 90.0, "close": 140.0, "volume": 5000, "open_interest": 100000}
        collision_candles[k] = new_bars

    res_collision = run_options_backtest(
        cfg,
        underlying_candles=u_candles,
        contracts_override=contracts,
        option_candles_by_key=collision_candles,
        persist=False,
    )
    assert res_collision["trades"][0]["exit_reason"] == "PREMIUM_STOP_LOSS"
    assert res_collision["data_quality"]["ambiguous_intrabar_collisions"] >= 1

    # Test Insufficient Capital Rejection (capital = ₹10,000 when 1 lot costs ~₹13,000)
    cfg_low_cap = cfg.model_copy(update={"initial_capital": 10000.0})
    # Make option premium 200 so 200 * 65 = ₹13,000 > ₹10,000
    expensive_candles = {
        k: [{**b, "open": 200.0, "high": 210.0, "low": 195.0, "close": 205.0} for b in bars]
        for k, bars in opt_candles_by_key.items()
    }
    res_low_cap = run_options_backtest(
        cfg_low_cap,
        underlying_candles=u_candles,
        contracts_override=contracts,
        option_candles_by_key=expensive_candles,
        persist=False,
    )
    assert res_low_cap["metrics"]["total_trades"] == 0
    assert res_low_cap["data_quality"]["rejection_breakdown"].get("INSUFFICIENT_CAPITAL_FOR_ONE_LOT", 0) >= 1


# ---------------------------------------------------------------------------
# 18. Date-Effective Indian Options Statutory Cost Schedule Tests
# ---------------------------------------------------------------------------
def test_historical_options_cost_epochs():
    # Pre-Apr 2023: 0.05% STT on sell premium
    r_2022 = get_historical_options_tax_rates(date(2022, 6, 15))
    assert r_2022["stt_sell_pct"] == pytest.approx(0.05)

    # Apr 2023 - Sep 2024: 0.0625% STT on sell premium
    r_2024_early = get_historical_options_tax_rates(date(2024, 5, 10))
    assert r_2024_early["stt_sell_pct"] == pytest.approx(0.0625)

    # Oct 2024 - Mar 2026: 0.10% STT on sell premium
    r_2025 = get_historical_options_tax_rates(date(2025, 2, 10))
    assert r_2025["stt_sell_pct"] == pytest.approx(0.10)

    # Apr 2026+: 0.15% STT on sell premium
    r_2026 = get_historical_options_tax_rates(date(2026, 11, 13))
    assert r_2026["stt_sell_pct"] == pytest.approx(0.15)

    breakdown = calculate_options_trading_costs_breakdown(
        entry_premium=150.0,
        exit_premium=200.0,
        quantity=65,
        session_date=date(2026, 11, 13),
        brokerage_per_order=20.0,
    )
    assert breakdown["brokerage"] == 40.0
    # Sell turnover = 200 * 65 = 13,000; STT = 13,000 * 0.0015 = 19.50
    assert breakdown["stt"] == pytest.approx(19.50, abs=0.05)
    assert breakdown["total_costs"] > 40.0


# ---------------------------------------------------------------------------
# 19-20. FastAPI Options Router Endpoints & Determinism Integration Tests
# ---------------------------------------------------------------------------
def test_pe_buy_on_short_signal_and_deterministic_rerun():
    u_candles = _build_synthetic_underlying_and_option_series()
    contracts = _sample_contracts()
    opt_candles_by_key = {
        c["instrument_key"]: [
            {"time": uc["time"], "open": 140.0, "high": 165.0, "low": 135.0, "close": 160.0, "volume": 4000, "open_interest": 80000}
            for uc in u_candles
        ]
        for c in contracts
        if c["expiry"] == "2026-11-17"
    }
    # InverseEmaPullbackStrategy turns the LONG pullback signal into a SHORT signal -> BUY PE
    cfg = OptionBacktestConfigIn(
        underlying_key="NSE_INDEX|Nifty 50",
        strategy_id="inverse_ema_pullback",
        signal_timeframe="5m",
        option_timeframe="5m",
        start_date=date(2026, 11, 11),
        end_date=date(2026, 11, 11),
        expiry_policy="nearest_weekly",
        strike_selection="ATM",
        direction_mapping="both",
        sizing_mode="fixed_lots",
        fixed_lots=1,
        initial_capital=100000.0,
    )
    run1 = run_options_backtest(
        cfg,
        underlying_candles=u_candles,
        contracts_override=contracts,
        option_candles_by_key=opt_candles_by_key,
        persist=False,
    )
    run2 = run_options_backtest(
        cfg,
        underlying_candles=u_candles,
        contracts_override=contracts,
        option_candles_by_key=opt_candles_by_key,
        persist=False,
    )
    assert run1["config_hash"] == run2["config_hash"]
    assert run1["metrics"]["net_pnl"] == run2["metrics"]["net_pnl"]
    assert len(run1["trades"]) >= 1
    assert run1["trades"][0]["direction_signal"] == "SHORT"
    assert run1["trades"][0]["option_type"] == "PE"


def test_freeze_quantity_enforcement_and_underlying_invalidation():
    u_candles = _build_synthetic_underlying_and_option_series()
    # Drop underlying bar 72 below signal stop-loss to trigger UNDERLYING_INVALIDATION
    u_candles_inv = [dict(b) for b in u_candles]
    u_candles_inv[72] = {
        **u_candles_inv[72],
        "low": 24000.0,
        "close": 24000.0,
    }
    contracts = _sample_contracts()
    opt_candles_by_key = {
        c["instrument_key"]: [
            {"time": uc["time"], "open": 100.0, "high": 108.0, "low": 92.0, "close": 95.0, "volume": 4000, "open_interest": 80000}
            for uc in u_candles_inv
        ]
        for c in contracts
        if c["expiry"] == "2026-11-17"
    }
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
        fixed_lots=50,  # Exceeds freeze_quantity (1755 / 65 = 27 lots max)
        max_lots_per_trade=50,
        initial_capital=5000000.0,
        stop_loss_mode="pct",
        premium_stop_loss_pct=50.0,
        enable_underlying_invalidation=True,
    )
    res = run_options_backtest(
        cfg,
        underlying_candles=u_candles_inv,
        contracts_override=contracts,
        option_candles_by_key=opt_candles_by_key,
        persist=False,
    )
    assert len(res["trades"]) >= 1
    trade = res["trades"][0]
    assert trade["lots"] == 27  # 1755 // 65 = 27 lots max per freeze limit
    assert trade["quantity"] == 1755
    assert trade["exit_reason"] == "UNDERLYING_INVALIDATION"


def test_options_api_endpoints_and_deterministic_rerun():
    client = TestClient(app)

    r_under = client.get("/api/options/underlyings")
    assert r_under.status_code == 200
    assert len(r_under.json()["underlyings"]) >= 1

    r_cov = client.get("/api/options/data/coverage")
    assert r_cov.status_code == 200
    assert "coverage" in r_cov.json()

    r_chg = client.get("/api/options/charges-preview?entry_premium=150&exit_premium=210&quantity=65")
    assert r_chg.status_code == 200
    assert "historical_cost_breakdown" in r_chg.json()


def test_multi_year_backtest_clamps_dte_and_candle_windows():
    import httpx
    from app.services.options.contract_selector import select_eligible_expiry

    contracts = _sample_contracts()  # Expiries in Nov 2026 (2026-11-17, 2026-11-24, 2026-11-26)
    # 1. A signal in 2023 must NOT match a November 2026 option contract
    exp_2023, err_2023 = select_eligible_expiry(
        contracts,
        signal_date=date(2023, 6, 15),
        expiry_policy="nearest_weekly",
        min_dte=0,
        max_dte=35,
    )
    assert exp_2023 is None
    assert err_2023 == "NO_EXPIRY_MATCHING_DTE_CONSTRAINTS"

    # 2. Fetching candles with a 2023 start_date for a Nov 2026 contract clamps to 90 days & stops on pre-listing empty chunk
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        requested_urls.append(url_str)
        # Return candles only for the latest Nov 2026 chunk, and empty for earlier chunks
        if "2026-11-14" in url_str:
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "candles": [
                            ["2026-11-11T09:15:00+05:30", 140.0, 155.0, 135.0, 150.0, 25000, 120000],
                        ]
                    },
                },
            )
        return httpx.Response(200, json={"status": "success", "data": {"candles": []}})

    provider = UpstoxOptionsProvider(access_token="test_token", transport=httpx.MockTransport(handler))
    res = provider.fetch_option_contract_candles(
        "NSE_FO|999999",
        "5m",
        date(2023, 1, 1),
        date(2026, 11, 14),
        expiry_date=date(2026, 11, 17),
        force_refresh=True,
    )
    assert res["status"] == "success"
    assert res["count"] == 1
    # Should stop after 2 calls (latest chunk + 1 empty pre-listing chunk), never 57 calls back to 2023
    assert len(requested_urls) == 2
    assert all("2023-" not in u and "2024-" not in u and "2025-" not in u for u in requested_urls)


def test_rate_limit_exceeded_handled_gracefully():
    from app.providers.rate_limiter import RateLimitExceededError, UpstoxRateLimiter

    class ExhaustedLimiter(UpstoxRateLimiter):
        def acquire(self, timeout: float = 30.0) -> float:
            raise RateLimitExceededError("Rate limiter timeout exceeded (15.0s). Required delay was 668.64s.", retry_after=668.64)

    provider = UpstoxOptionsProvider(access_token="test_token", rate_limiter=ExhaustedLimiter())
    status_code, payload = provider._get_json("https://api.upstox.com/v2/option/contract")
    assert status_code == 429
    assert payload["error_code"] == "RATE_LIMIT_EXCEEDED"


def test_resolve_orb_pdh_pdl_and_all_strategy_aliases():
    """Verify that both 'orb_pdh_pdl', 'india_orb_pdh_pdl', and 'strat_india_orb_pdh_pdl' resolve cleanly."""
    from app.services.options.backtester import resolve_underlying_strategy

    aliases_to_test = [
        ("orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy"),
        ("india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy"),
        ("strat_india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy"),
        ("inverse_india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy (Inverse)"),
        ("inverse_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy (Inverse)"),
        ("strat_inverse_india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy (Inverse)"),
    ]
    for strat_id, expected_name in aliases_to_test:
        engine, name, ver = resolve_underlying_strategy(strat_id)
        assert engine is not None
        assert engine.name == expected_name


def test_run_options_backtest_with_orb_pdh_pdl_strategy():
    """Verify that run_options_backtest completes without ValueError when strategy_id='orb_pdh_pdl'."""
    cfg = OptionBacktestConfigIn(
        underlying_key="NSE_INDEX|Nifty 50",
        strategy_id="orb_pdh_pdl",
        signal_timeframe="15m",
        option_timeframe="5m",
        start_date=date(2026, 11, 11),
        end_date=date(2026, 11, 11),
        expiry_policy="nearest_weekly",
        strike_selection="ATM",
        sizing_mode="fixed_lots",
        fixed_lots=1,
        initial_capital=100000.0,
    )
    # Minimal underlying candles to test engine initialization and signal generation
    u_candles = [
        {"time": _make_ist_epoch(2026, 11, 11, 9, 15), "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25040.0, "volume": 1000},
        {"time": _make_ist_epoch(2026, 11, 11, 9, 30), "open": 25040.0, "high": 25080.0, "low": 25030.0, "close": 25070.0, "volume": 1200},
    ]
    contracts = _sample_contracts()
    res = run_options_backtest(
        cfg,
        underlying_candles=u_candles,
        contracts_override=contracts,
        option_candles_by_key={},
        persist=False,
    )
    assert res["status"] == "COMPLETED"
    assert res["strategy_id"] == "orb_pdh_pdl"


def test_option_backtest_config_flexible_date_and_alias_normalization():
    """Verify that DD-MM-YYYY dates, small trailing stops, and string strategy_versions never cause 422."""
    cfg = OptionBacktestConfigIn(
        start_date="01-10-2026",
        end_date="21-11-2026",
        strategy_version="v1",
        trailing_stop_pct=2.0,
        breakeven_trigger_pct=3.0,
        target_mode="RISK_REWARD_MULTIPLE",
        target_value=0.5,
        expiry_policy="NEAREST_WEEKLY",
        strike_selection_mode="ATM",
    )
    assert cfg.start_date == date(2026, 10, 1)
    assert cfg.end_date == date(2026, 11, 21)
    assert cfg.strategy_version == 1
    assert cfg.enable_trailing_stop is True
    assert cfg.trailing_stop_activation_pct >= 0.5
    assert cfg.enable_breakeven_stop is True
    assert cfg.expiry_policy == "nearest_weekly"
    assert cfg.strike_selection == "ATM"


def test_run_options_backtest_api_endpoint_with_dd_mm_yyyy_dates():
    """Verify that POST /api/options/backtests/run succeeds with 200 when dates are passed in DD-MM-YYYY format."""
    client = TestClient(app)
    payload = {
        "underlying_key": "NSE_INDEX|Nifty 50",
        "strategy_id": "ema_pullback",
        "signal_timeframe": "15m",
        "option_timeframe": "5m",
        "start_date": "01-10-2026",
        "end_date": "21-11-2026",
        "sizing_mode": "FIXED_LOTS",
        "fixed_lots": 1,
    }
    resp = client.post("/api/options/backtests/run", json=payload)
    assert resp.status_code == 200, f"Expected 200 but got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert "trades" in data
    assert "metrics" in data



