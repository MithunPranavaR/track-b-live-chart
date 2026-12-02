"""Tests for OrbVersion2Strategy (Multi-Timeframe), lookahead safeguards, and position sizing diagnostics."""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo
import pytest

from app.schemas.market import BacktestConfig, CostModel
from app.services.backtester import (
    calculate_indian_trading_costs,
    run_backtest_simulation,
)
from app.services.strategies import (
    OrbVersion1Strategy,
    OrbVersion2Strategy,
    OrbVersion2_2Strategy,
    Signal,
    get_strategy_engine,
)
from app.storage.database import (
    DEFAULT_ORB_VERSION2_STRATEGY,
    DEFAULT_ORB_VERSION2_2_STRATEGY,
    DEFAULT_ORB_VERSION1_STRATEGY,
    list_strategies,
)

IST = ZoneInfo("Asia/Kolkata")


def make_dt(year: int, month: int, day: int, hour: int, minute: int) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=IST).timestamp())


def test_orb_v2_registration_and_factory() -> None:
    """Verifies OrbVersion2Strategy is properly registered in strategy factory and unknown types raise ValueError."""
    v2_engine = get_strategy_engine("orb_version2", {"breakout_buffer_points": 1.5})
    assert isinstance(v2_engine, OrbVersion2Strategy)
    assert v2_engine.parameters["breakout_buffer_points"] == 1.5

    v1_engine = get_strategy_engine("orb_version1", {})
    assert isinstance(v1_engine, OrbVersion1Strategy)

    with pytest.raises(ValueError, match="Unknown strategy type"):
        get_strategy_engine("non_existent_strat_type", {})

    # Check default registration in DB list
    strats = list_strategies()
    ids = [s["id"] for s in strats]
    assert "strat_orb_version2" in ids
    assert "strat_orb_version1" in ids


def test_orb_v2_invalid_timeframe_combination() -> None:
    """Asserts ValueError when entry timeframe is not strictly lower than setup timeframe or unsupported."""
    with pytest.raises(ValueError, match="must be strictly lower"):
        OrbVersion2Strategy(parameters={
            "setup_timeframe": "15m",
            "entry_timeframe": "15m",
        })

    with pytest.raises(ValueError, match="must be strictly lower"):
        OrbVersion2Strategy(parameters={
            "setup_timeframe": "5m",
            "entry_timeframe": "15m",
        })

    with pytest.raises(ValueError, match="not supported"):
        OrbVersion2Strategy(parameters={
            "setup_timeframe": "1m",
        })

    with pytest.raises(ValueError, match="not supported in intraday ORB"):
        OrbVersion2Strategy(parameters={
            "setup_timeframe": "1d",
        })


def test_orb_v2_30m_setup_15m_confirmation() -> None:
    """Verifies 30m setup -> 15m confirmation dynamic timeframe execution."""
    strat = OrbVersion2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "breakout_buffer_points": 1.0,
        "structural_stop_buffer": 2.0,
        "risk_reward_ratio": 2.0,
    })

    # Range source: 09:15 to 09:30 (ORH: 25100, ORL: 25000)
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
    ]

    # Setup candles (30m):
    # 09:30-10:00: closes at 25115 (> 25101) -> 30m Setup confirmed at 10:00!
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25130.0, "low": 25040.0, "close": 25115.0, "volume": 1000},
    ]

    # Confirmation candles (15m):
    # 09:30-09:45: completes before 30m setup confirmed -> ignored
    # 09:45-10:00: completes at 10:00 (simultaneous with 30m close) -> ignored
    # 10:00-10:15: completes at 10:15 (strictly after 30m close). Open=25115, Close=25135 (> open, bullish!). Confirmed!
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25080.0, "low": 25040.0, "close": 25070.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25070.0, "high": 25120.0, "low": 25060.0, "close": 25115.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25115.0, "high": 25140.0, "low": 25110.0, "close": 25135.0, "volume": 500},
    ]

    signals = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )

    assert len(signals) == 1
    sig = signals[0]
    assert sig.direction == "LONG"
    assert sig.candle_time == make_dt(2026, 10, 14, 10, 0)
    assert sig.entry_price == 25135.0
    assert sig.setup_timeframe == "30m"
    assert sig.confirmation_timeframe == "15m"


def test_orb_v2_bullish_bearish_candle_confirmation_required() -> None:
    """Verifies Long confirmation requires a bullish candle (close > open) and Short requires bearish (close < open)."""
    strat = OrbVersion2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
    })

    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
    ]

    # 15m HTF Long setup closes at 09:45
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25120.0, "low": 25040.0, "close": 25110.0, "volume": 1000},
    ]

    # Bar 09:45: closes at 25105 (> ORH+1.0), BUT open=25120, close=25105 -> BEARISH (close < open). Not confirmed!
    # Bar 09:50: open=25105, close=25125 -> BULLISH (close > open, and close > ORH+1.0). Confirmed!
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25120.0, "high": 25125.0, "low": 25102.0, "close": 25105.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25105.0, "high": 25130.0, "low": 25100.0, "close": 25125.0, "volume": 500},
    ]

    signals = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )

    assert len(signals) == 1
    # Confirmed on the 09:50 bullish bar, NOT on the 09:45 bearish bar!
    assert signals[0].candle_time == make_dt(2026, 10, 14, 9, 50)


def test_orb_v2_exact_1m_opening_range() -> None:
    """Verifies opening range is calculated strictly from candles in [09:15, 09:30) IST."""
    candles_1m = []
    # Build 1m candles from 09:15 to 09:35
    for m in range(15, 36):
        t = make_dt(2026, 10, 14, 9, m)
        # Low between 09:15 and 09:29 is 25000, high is 25100
        # Candle at 09:30 has low 24800, high 25300 (should NOT be included in range)
        low = 24800.0 if m >= 30 else 25000.0
        high = 25300.0 if m >= 30 else 25100.0
        candles_1m.append({
            "time": t,
            "open": 25050.0,
            "high": high,
            "low": low,
            "close": 25050.0,
            "volume": 1000,
        })

    strat = OrbVersion2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
    })

    # Test internal helper
    range_info = strat._build_opening_range(candles_1m)
    assert range_info is not None
    assert range_info["orh"] == 25100.0
    assert range_info["orl"] == 25000.0


def test_orb_v2_mtf_setup_and_ltf_confirmation_no_lookahead() -> None:
    """Verifies HTF setup triggers at HTF close time, and LTF entry is only evaluated AFTER HTF close."""
    strat = OrbVersion2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
        "entry_mode": "breakout_confirmation",
    })

    # Range source: 09:15 to 09:30 (ORH: 25100, ORL: 25000)
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 29), "open": 25080.0, "high": 25090.0, "low": 25040.0, "close": 25070.0, "volume": 100},
    ]

    # Setup candles (15m):
    # 09:15-09:30 inside range
    # 09:30-09:45 closes above 25101.0 -> Setup confirmed at 09:45!
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25070.0, "volume": 1000},
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25120.0, "low": 25060.0, "close": 25115.0, "volume": 1000},
    ]

    # LTF candles (5m):
    # 09:35-09:40: closes above 25100, but HTF candle has NOT closed yet! Must NOT enter here.
    # 09:40-09:45: completes at 09:45 (simultaneous with HTF close).
    # 09:45-09:50: completes at 09:50 (strictly after HTF close). Closes at 25125. Entry confirmed!
    ltf_candles = [
        {"time": make_dt(2026, 10, 14, 9, 35), "open": 25090.0, "high": 25110.0, "low": 25080.0, "close": 25105.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25105.0, "high": 25118.0, "low": 25100.0, "close": 25115.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25115.0, "high": 25130.0, "low": 25110.0, "close": 25125.0, "volume": 500},
    ]

    signals = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=ltf_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )

    assert len(signals) == 1
    sig = signals[0]
    assert sig.direction == "LONG"
    # Entry confirmed on 09:45 5m bar (closes at 09:50)
    assert sig.candle_time == make_dt(2026, 10, 14, 9, 45)
    assert sig.entry_price == 25125.0
    assert strat.raw_htf_setups_count == 1
    assert strat.raw_breakout_candidates_count == 1


def test_orb_v1_lookahead_safeguard() -> None:
    """Verifies OrbVersion1Strategy rejects candles that exceed the opening range window."""
    strat = OrbVersion1Strategy(parameters={"orb_window_minutes": 15})
    # Provide 30m candles
    candles_30m = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25000.0, "high": 25100.0, "low": 24950.0, "close": 25050.0, "volume": 1000},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25050.0, "high": 25200.0, "low": 25040.0, "close": 25150.0, "volume": 1000},
    ]
    signals = strat.generate_signals(candles_30m, symbol="NIFTY 50")
    assert len(signals) == 0
    reasons = [s.reason for s in strat.skipped_setups]
    assert "TIMEFRAME_EXCEEDS_ORB_WINDOW" in reasons


def test_sizing_diagnostics_100k_vs_1000k() -> None:
    """Verifies that at 100k capital (1% risk = 1k budget), a 60pt NIFTY stop (min-lot risk ~1.5k) is rejected

    with RISK_BUDGET_BELOW_MINIMUM_LOT and explicit sizing diagnostics, while at 1000k it executes.
    """
    signal = Signal(
        candle_index=0,
        candle_time=make_dt(2026, 10, 14, 9, 45),
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25100.0,
        stop_loss=25040.0,  # 60 pts stop distance
        target=25220.0,
        reason="ORB_LONG",
        session_date=date(2026, 10, 14),
    )
    candles = [
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25100.0, "high": 25150.0, "low": 25090.0, "close": 25110.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25110.0, "high": 25180.0, "low": 25100.0, "close": 25170.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 55), "open": 25170.0, "high": 25300.0, "low": 25160.0, "close": 25250.0, "volume": 100},
    ]

    class MockStrategy:
        parameters: dict = {"max_daily_loss": 15000.0}
        rejection_breakdown: dict[str, int] = {}
        raw_breakout_candidates_count: int = 1
        raw_htf_setups_count: int = 0
        skipped_setups: list = []
        def generate_signals(self, *args, **kwargs):
            return [signal]

    cost_model = CostModel(
        brokerage_per_order=20.0,
        stt_pct=0.0125,
        exchange_turnover_pct=0.00325,
        gst_pct=18.0,
        sebi_charges_pct=0.0001,
        stamp_duty_pct=0.003,
    )

    # 1. Backtest with 100,000 capital (budget = 1,000)
    config_100k = BacktestConfig(
        initial_capital=100_000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,
        lot_size=25,
        slippage_points=0.5,
        cost_model=cost_model,
        intraday_squareoff=True,
        collision_policy="conservative_stop_first",
        skip_if_exceeds_risk_budget=True,
    )

    result_100k = run_backtest_simulation(
        strategy=MockStrategy(),
        strategy_id="strat_test",
        strategy_name="Test Strategy",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config_100k,
    )

    # 0 trades executed, 1 skipped
    assert len(result_100k.trades) == 0
    assert len(result_100k.skipped_trades) == 1
    skipped = result_100k.skipped_trades[0]
    assert skipped.reason == "RISK_BUDGET_BELOW_MINIMUM_LOT"
    assert skipped.risk_budget == 1000.0
    assert skipped.capital == 100_000.0
    assert skipped.lot_size == 25
    assert skipped.affordable_quantity == 0
    # Stop is 60 pts + 0.5 slippage = 60.5 * 25 + ~40 costs = ~1550 > 1000
    assert skipped.min_lot_risk is not None and skipped.min_lot_risk > 1500.0
    assert "Capital: ₹100,000" in skipped.details
    assert "Budget: ₹1,000.00" in skipped.details

    # 2. Backtest with 1,000,000 capital (budget = 10,000)
    config_1000k = BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,
        lot_size=25,
        slippage_points=0.5,
        cost_model=cost_model,
        intraday_squareoff=True,
        collision_policy="conservative_stop_first",
        skip_if_exceeds_risk_budget=True,
    )

    result_1000k = run_backtest_simulation(
        strategy=MockStrategy(),
        strategy_id="strat_test",
        strategy_name="Test Strategy",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config_1000k,
    )

    # 1 trade executed!
    assert len(result_1000k.trades) == 1
    trade = result_1000k.trades[0]
    assert trade.quantity >= 25
    assert len(result_1000k.skipped_trades) == 0


def test_margin_vs_risk_budget_separation() -> None:
    """Verifies that INSUFFICIENT_MARGIN_OR_CAPITAL is distinguished from RISK_BUDGET_BELOW_MINIMUM_LOT."""
    signal = Signal(
        candle_index=0,
        candle_time=make_dt(2026, 10, 14, 9, 45),
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25100.0,
        stop_loss=25095.0,  # Tight stop: 5 pts! Risk per lot = 5*25 + ~40 = ~165 INR (well below 1k budget)
        target=25150.0,
        reason="ORB_LONG",
        session_date=date(2026, 10, 14),
    )
    candles = [
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25100.0, "high": 25150.0, "low": 25090.0, "close": 25110.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25110.0, "high": 25150.0, "low": 25090.0, "close": 25110.0, "volume": 100},
    ]

    class MockStrategy:
        parameters: dict = {"max_daily_loss": 15000.0}
        rejection_breakdown: dict[str, int] = {}
        raw_breakout_candidates_count: int = 1
        raw_htf_setups_count: int = 0
        skipped_setups: list = []
        def generate_signals(self, *args, **kwargs):
            return [signal]

    # Required margin for NIFTY at 25100 * 25 * 10% = ~62,750 INR.
    # Set capital = 50,000 INR. Margin requirement cannot be satisfied!
    config_low_margin = BacktestConfig(
        initial_capital=50_000.0,
        sizing_type="risk_pct",
        sizing_value=5.0,  # 5% of 50k = 2500 INR risk budget (sufficient for 165 INR stop risk!)
        lot_size=25,
        execution_model="nifty_futures",
        slippage_points=0.0,
        cost_model=CostModel(),
        intraday_squareoff=True,
        collision_policy="conservative_stop_first",
        skip_if_exceeds_risk_budget=True,
    )

    result = run_backtest_simulation(
        strategy=MockStrategy(),
        strategy_id="strat_test",
        strategy_name="Test Strategy",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config_low_margin,
    )

    assert len(result.trades) == 0
    assert len(result.skipped_trades) == 1
    skipped = result.skipped_trades[0]
    # Sizing engine correctly reports INSUFFICIENT_MARGIN_OR_CAPITAL, NOT risk budget failure!
    assert skipped.reason == "INSUFFICIENT_MARGIN_OR_CAPITAL"
    assert "Capital: ₹50,000" in skipped.details


def test_orb_v2_generate_signals_5m_stream() -> None:
    """Verifies OrbVersion2Strategy.generate_signals() with 5m candles:

    1. Builds OR [09:15, 09:30) with ORH=25100, ORL=25000.
    2. Forms HTF 15m setup [09:30, 09:45) closing above ORH+1.0.
    3. Confirms on completed 5m LTF candle [09:45, 09:50).
    4. Enforces structural stop at ORL - 2.0 and target at 2R.
    5. Enforces single trade per session.
    """
    strat = OrbVersion2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
        "structural_stop_buffer": 2.0,
        "risk_reward_ratio": 2.0,
        "max_trades_per_day": 1,
    })

    candles_5m = [
        # Opening range bars: 09:15 to 09:30 IST
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25080.0, "low": 25020.0, "close": 25060.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 20), "open": 25060.0, "high": 25100.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 25), "open": 25050.0, "high": 25090.0, "low": 25010.0, "close": 25040.0, "volume": 100},
        # HTF setup bucket 0 (09:30, 09:35, 09:40 -> completes at 09:45)
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25040.0, "high": 25070.0, "low": 25030.0, "close": 25060.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 35), "open": 25060.0, "high": 25090.0, "low": 25050.0, "close": 25080.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25080.0, "high": 25120.0, "low": 25070.0, "close": 25110.0, "volume": 100},
        # LTF confirmation bar (09:45 -> completes at 09:50)
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25110.0, "high": 25130.0, "low": 25105.0, "close": 25120.0, "volume": 100},
        # Subsequent bars
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25120.0, "high": 25140.0, "low": 25115.0, "close": 25130.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 55), "open": 25130.0, "high": 25150.0, "low": 25125.0, "close": 25140.0, "volume": 100},
    ]

    signals = strat.generate_signals(candles_5m, symbol="NIFTY 50")
    assert len(signals) == 1
    sig = signals[0]
    assert sig.direction == "LONG"
    assert sig.candle_time == make_dt(2026, 10, 14, 9, 45)
    assert sig.entry_price == 25120.0
    # Stop loss = ORL (25000) - 2.0 buffer = 24998.0
    assert sig.stop_loss == 24998.0
    # Target = entry (25120) + 2.0 * (25120 - 24998) = 25120 + 244 = 25364.0
    assert sig.target == 25364.0
    assert strat.raw_htf_setups_count == 1
    assert strat.raw_breakout_candidates_count == 1


def test_orb_v2_parallel_batch_endpoint() -> None:
    """Verifies /api/backtest/parallel works seamlessly with strat_orb_version1, strat_orb_version2, and strat_orb_version2_2."""
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    batch_req = {
        "strategy_ids": ["strat_orb_version1", "strat_orb_version2", "strat_orb_version2_2"],
        "instrument_key": "DEMO:NIFTY50",
        "timeframe": "15m",
        "start_date": "2026-10-01",
        "end_date": "2026-10-20",
        "config": {
            "initial_capital": 1000000.0,
            "sizing_type": "risk_pct",
            "sizing_value": 1.0,
            "execution_model": "synthetic_index",
        },
    }
    response = client.post("/api/backtest/parallel", json=batch_req)
    assert response.status_code == 200
    runs = response.json()
    assert len(runs) == 3
    strat_ids = [r["strategy_id"] for r in runs]
    assert "strat_orb_version1" in strat_ids
    assert "strat_orb_version2" in strat_ids
    assert "strat_orb_version2_2" in strat_ids


# ============================================================================
# Tests for OrbVersion2_2Strategy (v2.2 Quantitative Audit Fixes)
# ============================================================================

def test_orb_v2_2_registration_and_aliases() -> None:
    """Verifies OrbVersion2_2Strategy is registered under all v2.2 aliases while v2.0 remains untouched."""
    for alias in ("orb_version2_2", "orb_version2.2", "orb-version2.2", "orb_v2_2", "orb_v2.2"):
        eng = get_strategy_engine(alias, {"breakout_buffer_points": 1.25})
        assert isinstance(eng, OrbVersion2_2Strategy)
        assert eng.parameters["breakout_buffer_points"] == 1.25

    # Legacy v2.0 remains untouched
    legacy_eng = get_strategy_engine("orb_version2", {})
    assert isinstance(legacy_eng, OrbVersion2Strategy)
    assert not isinstance(legacy_eng, OrbVersion2_2Strategy)
    assert DEFAULT_ORB_VERSION2_2_STRATEGY["strategy_type"] == "orb_version2_2"


def test_orb_v2_2_requires_prev_ltf_extreme_break() -> None:
    """Issue 1 Fix: LTF confirmation must break the previous LTF candle's high (Long) or low (Short)."""
    strat_v22 = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
        "require_prev_ltf_extreme_break": True,
        "max_confirm_bars": 3,
    })

    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": None},
    ]
    # 15m HTF setup closes at 09:45 at 25115 (> 25101) — with volume=None as on NSE_INDEX|Nifty 50
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25060.0, "high": 25128.0, "low": 25055.0, "close": 25115.0, "volume": None},
    ]
    # LTF 5m candles:
    # 09:40-09:45: high is 25128.0, close is 25115.0
    # 09:45-09:50: bullish (open=25112, close=25122 > 25101), BUT close (25122) <= prev_high (25128.0) -> NOT confirmed!
    # 09:50-09:55: bullish (open=25122, close=25132 > prev_high 25126.0) -> CONFIRMED!
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25090.0, "high": 25128.0, "low": 25088.0, "close": 25115.0, "volume": None},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25112.0, "high": 25126.0, "low": 25110.0, "close": 25122.0, "volume": None},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25122.0, "high": 25135.0, "low": 25120.0, "close": 25132.0, "volume": None},
    ]

    signals = strat_v22.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(signals) == 1
    sig = signals[0]
    # Skipped 09:45 because 25122 <= 25128; confirmed on 09:50 where 25132 > 25126!
    assert sig.candle_time == make_dt(2026, 10, 14, 9, 50)
    assert sig.entry_price == 25132.0
    assert sig.diagnostics is not None
    assert sig.diagnostics["prev_ltf_high"] == 25126.0
    assert sig.diagnostics["setup_to_entry_delay_bars"] == 2


def test_orb_v2_2_chronological_htf_invalidation_blocks_stale_ltf_entry() -> None:
    """Issue 3 Fix: If the next HTF candle closes back inside ORB before LTF confirms, the setup is invalidated."""
    strat_v22 = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
        "max_confirm_bars": 10,  # Set high so we specifically test HTF return-to-range invalidation at 10:00
        "ltf_invalidation_mode": "none",
    })

    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
    ]
    # HTF 15m:
    # 09:30-09:45 closes at 25110 (> 25101) -> Setup armed at 09:45
    # 09:45-10:00 closes at 25060 (back inside ORB [25000, 25100]) -> Invalidates setup at 10:00!
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25060.0, "high": 25115.0, "low": 25055.0, "close": 25110.0, "volume": 1000},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25110.0, "high": 25112.0, "low": 25050.0, "close": 25060.0, "volume": 1000},
    ]
    # LTF 5m:
    # 09:45, 09:50, 09:55 are bearish/unconfirmed.
    # 10:00 opens AFTER the 09:45-10:00 HTF candle closed back inside the range at 10:00, and spikes to 25130.
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25110.0, "high": 25112.0, "low": 25090.0, "close": 25095.0, "volume": 300},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25095.0, "high": 25098.0, "low": 25075.0, "close": 25080.0, "volume": 300},
        {"time": make_dt(2026, 10, 14, 9, 55), "open": 25080.0, "high": 25085.0, "low": 25055.0, "close": 25060.0, "volume": 300},
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25060.0, "high": 25135.0, "low": 25058.0, "close": 25130.0, "volume": 300},
    ]

    signals = strat_v22.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    # Must NOT trigger at 10:00 because the 09:45-10:00 HTF bar invalidated the setup at 10:00!
    assert len(signals) == 0
    reasons = [s.reason for s in strat_v22.skipped_setups]
    assert "SETUP_INVALIDATED_RETURNED_TO_RANGE" in reasons


def test_orb_v2_2_setup_expiry_after_max_confirm_bars() -> None:
    """Issue 2 Fix: Setup expires if it does not confirm within max_confirm_bars LTF candles."""
    strat_v22 = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
        "max_confirm_bars": 2,
    })

    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
    ]
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25060.0, "high": 25120.0, "low": 25055.0, "close": 25115.0, "volume": 1000},
    ]
    # Bar 1 (09:45) and Bar 2 (09:50) fail to confirm -> setup expires at Bar 2!
    # Bar 3 (09:55) has a strong bullish candle, but setup is already expired.
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25115.0, "high": 25118.0, "low": 25102.0, "close": 25105.0, "volume": 300},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25105.0, "high": 25110.0, "low": 25100.0, "close": 25104.0, "volume": 300},
        {"time": make_dt(2026, 10, 14, 9, 55), "open": 25104.0, "high": 25140.0, "low": 25103.0, "close": 25135.0, "volume": 300},
    ]

    signals = strat_v22.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(signals) == 0
    reasons = [s.reason for s in strat_v22.skipped_setups]
    assert "SETUP_EXPIRED_STALE" in reasons


def test_orb_v2_2_timeframe_mismatch_guard() -> None:
    """P0 Data Pipeline Fix: Rejects mismatched candle intervals passed as entry_candles."""
    strat_v22 = OrbVersion2_2Strategy(parameters={
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
    })
    # Pass 15m candles into generate_signals when entry_timeframe is 5m
    mismatched_15m_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25000.0, "high": 25100.0, "low": 24980.0, "close": 25050.0, "volume": 1000},
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25150.0, "low": 25040.0, "close": 25120.0, "volume": 1000},
    ]
    signals = strat_v22.generate_signals(mismatched_15m_candles, symbol="NIFTY 50")
    assert len(signals) == 0
    assert len(strat_v22.skipped_setups) == 1
    assert strat_v22.skipped_setups[0].reason == "ENTRY_TIMEFRAME_DATA_MISMATCH"


def test_backtester_evaluates_entry_candle_stop_and_mfe_and_diagnostics() -> None:
    """Backtester P0 & P1 Fix: Entry candle OHLC is evaluated for MFE/MAE, Stop/Target hits, and audit diagnostics."""
    # 1. Verify entry-candle MFE prevents false NO_FOLLOW_THROUGH exit
    base_ts = make_dt(2026, 10, 14, 9, 45)
    sig = Signal(
        candle_index=0,
        candle_time=base_ts,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25100.0,
        stop_loss=25000.0,  # 100 pt stop -> 0.25R requires 25 pts MFE (25125.0)
        target=25300.0,
        reason="Test Entry Bar MFE",
        session_date=date(2026, 10, 14),
        diagnostics={"strategy_version": "orb_version2.2", "orb_high": 25090.0, "orb_low": 25000.0},
    )

    # Bar 0: signal candle
    # Bar 1 (entry bar): opens at 25100, rallies to high=25140 (+0.40R >= 0.25R!), closes at 25105
    # Bars 2..8: narrow sideways drift at 25105 (high=25110)
    candles = [
        {"time": base_ts, "open": 25090.0, "high": 25105.0, "low": 25085.0, "close": 25100.0, "volume": 100},
        {"time": base_ts + 300, "open": 25100.0, "high": 25140.0, "low": 25098.0, "close": 25105.0, "volume": 100},
    ] + [
        {"time": base_ts + i * 300, "open": 25105.0, "high": 25110.0, "low": 25100.0, "close": 25105.0, "volume": 100}
        for i in range(2, 10)
    ]

    class SingleSignalMock:
        parameters: dict = {"risk_reward_ratio": 2.0, "max_daily_loss": 15000.0}
        rejection_breakdown: dict[str, int] = {}
        raw_breakout_candidates_count: int = 1
        raw_htf_setups_count: int = 1
        skipped_setups: list = []
        def generate_signals(self, *args, **kwargs):
            return [sig]

    config = BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="fixed_qty",
        sizing_value=25,
        lot_size=25,
        slippage_points=0.0,
        enable_no_follow_through_exit=True,
        no_follow_through_bars=6,
        no_follow_through_min_r=0.25,
        max_holding_bars=8,
        intraday_squareoff=False,
    )

    res = run_backtest_simulation(
        strategy=SingleSignalMock(),
        strategy_id="strat_orb_version2_2",
        strategy_name="ORB v2.2",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config,
    )
    assert len(res.trades) == 1
    trade = res.trades[0]
    # Because Bar 1 (the entry bar) reached 25140 (+0.40R), MFE is 0.4R and NO_FOLLOW_THROUGH must NOT fire!
    assert trade.mfe_points == 40.0
    assert trade.mfe_r == 0.4
    assert trade.exit_reason != "NO_FOLLOW_THROUGH"
    assert trade.diagnostics is not None
    assert trade.diagnostics["next_bar_open_price"] == 25100.0
    assert trade.diagnostics["actual_fill_price"] == 25100.0

    # 2. Verify entry-candle STOP_LOSS is immediately caught on the entry bar
    candles_entry_stop = [
        {"time": base_ts, "open": 25090.0, "high": 25105.0, "low": 25085.0, "close": 25100.0, "volume": 100},
        # Entry bar opens at 25100, then crashes through stop 25000 down to 24980!
        {"time": base_ts + 300, "open": 25100.0, "high": 25105.0, "low": 24980.0, "close": 24990.0, "volume": 100},
        {"time": base_ts + 600, "open": 24990.0, "high": 25350.0, "low": 24990.0, "close": 25340.0, "volume": 100},
    ]
    res_stop = run_backtest_simulation(
        strategy=SingleSignalMock(),
        strategy_id="strat_orb_version2_2",
        strategy_name="ORB v2.2",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles_entry_stop,
        config=config,
    )
    assert len(res_stop.trades) == 1
    t_stop = res_stop.trades[0]
    assert t_stop.exit_reason == "STOP_LOSS"
    assert t_stop.exit_time == base_ts + 300  # Exited on the entry bar itself!
    assert t_stop.exit_price == 25000.0


# ============================================================================
# Follow-Up Audit Tests for OrbVersion2_2Strategy (HTF Alignment, OR Completeness,
# Separate-Candle Bounded Retest, Contiguous Prev-LTF, and Stream Integrity)
# ============================================================================

def test_orb_v2_2_htf_aggregation_alignment_15m_30m_1h() -> None:
    """P0 Follow-Up Fix: Post-OR HTF synthesis is anchored strictly to 09:30 IST (`orb_end_time`)
    and requires all constituent LTF bars before completing a bucket:
    - 15m HTF / 5m LTF: first complete HTF candle is 09:30–09:45 (closes 09:45), confirms >= 09:45
    - 30m HTF / 5m LTF: partial 09:30–09:45 rejected; first complete HTF candle is 09:30–10:00 (closes 10:00), confirms >= 10:00
    - 1h  HTF / 15m LTF: partial 09:30–10:15 rejected; first complete HTF candle is 09:30–10:30 (closes 10:30), confirms >= 10:30
    """
    # 1. 15m HTF / 5m LTF
    strat_15_5 = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
    })
    candles_5m_for_15m = [
        # Complete 15m OR: 09:15, 09:20, 09:25 (ORH=25100, ORL=25000)
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25040.0, "high": 25090.0, "low": 25010.0, "close": 25060.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 20), "open": 25060.0, "high": 25100.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 25), "open": 25050.0, "high": 25085.0, "low": 25020.0, "close": 25070.0, "volume": 100},
        # First 15m HTF bucket (09:30, 09:35, 09:40 -> closes 09:45 at 25115 > 25101)
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25095.0, "low": 25065.0, "close": 25090.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 35), "open": 25090.0, "high": 25110.0, "low": 25085.0, "close": 25105.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25105.0, "high": 25118.0, "low": 25100.0, "close": 25115.0, "volume": 100},
        # First valid 5m LTF confirmation bar at 09:45 (closes 09:50 at 25125 > prev_high 25118)
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25115.0, "high": 25128.0, "low": 25112.0, "close": 25125.0, "volume": 100},
    ]
    sigs_15_5 = strat_15_5.generate_signals(candles_5m_for_15m, symbol="NIFTY 50")
    assert len(sigs_15_5) == 1
    assert sigs_15_5[0].setup_candle_time == make_dt(2026, 10, 14, 9, 30)
    assert sigs_15_5[0].setup_confirmed_time == make_dt(2026, 10, 14, 9, 45)
    assert sigs_15_5[0].candle_time == make_dt(2026, 10, 14, 9, 45)

    # 2. 30m HTF / 5m LTF: verify partial 09:30–09:45 is NOT accepted and first HTF closes at 10:00
    strat_30_5 = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "30m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
    })
    # Even though 09:30, 09:35, 09:40 close above ORH+1 and 09:45 is a strong bullish bar,
    # a 30m HTF candle starting at 09:30 is NOT complete until 10:00 (6 bars: 09:30..09:55)!
    partial_30m_sigs = strat_30_5.generate_signals(candles_5m_for_15m, symbol="NIFTY 50")
    assert len(partial_30m_sigs) == 0

    candles_5m_for_30m = candles_5m_for_15m + [
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25125.0, "high": 25130.0, "low": 25118.0, "close": 25122.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 55), "open": 25122.0, "high": 25132.0, "low": 25120.0, "close": 25128.0, "volume": 100},
        # 10:00 5m LTF confirmation bar (opens at 10:00 when 09:30-10:00 30m HTF bar completes)
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25128.0, "high": 25142.0, "low": 25126.0, "close": 25138.0, "volume": 100},
    ]
    sigs_30_5 = strat_30_5.generate_signals(candles_5m_for_30m, symbol="NIFTY 50")
    assert len(sigs_30_5) == 1
    assert sigs_30_5[0].setup_candle_time == make_dt(2026, 10, 14, 9, 30)
    assert sigs_30_5[0].setup_confirmed_time == make_dt(2026, 10, 14, 10, 0)
    assert sigs_30_5[0].candle_time == make_dt(2026, 10, 14, 10, 0)

    # 3. 1h HTF / 15m LTF: first complete post-OR 1h candle is 09:30–10:30 (closes 10:30), confirms at 10:30
    strat_1h_15m = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "1h",
        "entry_timeframe": "15m",
        "breakout_buffer_points": 1.0,
    })
    candles_15m_for_1h = [
        # 09:15–09:30 OR candle (ORH=25100, ORL=25000)
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 500},
        # Four 15m bars forming the 09:30–10:30 1h HTF candle: 09:30, 09:45, 10:00, 10:15
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25080.0, "high": 25115.0, "low": 25075.0, "close": 25110.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25110.0, "high": 25125.0, "low": 25105.0, "close": 25120.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25120.0, "high": 25130.0, "low": 25112.0, "close": 25125.0, "volume": 500},
        # If we stopped here at 10:15, only 3 of 4 15m bars exist -> partial 1h bucket must not trigger!
        {"time": make_dt(2026, 10, 14, 10, 15), "open": 25125.0, "high": 25135.0, "low": 25118.0, "close": 25130.0, "volume": 500},
        # First valid 15m LTF confirmation bar at 10:30–10:45 (closes > prev 15m high 25135)
        {"time": make_dt(2026, 10, 14, 10, 30), "open": 25130.0, "high": 25148.0, "low": 25128.0, "close": 25142.0, "volume": 500},
    ]
    # Verify partial 3-bar prefix produces 0 signals
    assert len(strat_1h_15m.generate_signals(candles_15m_for_1h[:5], symbol="NIFTY 50")) == 0

    sigs_1h_15m = strat_1h_15m.generate_signals(candles_15m_for_1h, symbol="NIFTY 50")
    assert len(sigs_1h_15m) == 1
    assert sigs_1h_15m[0].setup_candle_time == make_dt(2026, 10, 14, 9, 30)
    assert sigs_1h_15m[0].setup_confirmed_time == make_dt(2026, 10, 14, 10, 30)
    assert sigs_1h_15m[0].candle_time == make_dt(2026, 10, 14, 10, 30)


def test_orb_v2_2_explicit_vs_synthesized_htf_equivalence() -> None:
    """P0 Follow-Up Fix: Explicit `setup_candles` and synthesized HTF candles from `entry_candles`
    produce identical HTF OHLC, setup timestamps, and signals.
    """
    params = {
        "orb_window_minutes": 15,
        "setup_timeframe": "30m",
        "entry_timeframe": "5m",
        "breakout_buffer_points": 1.0,
        "stop_loss_mode": "htf_setup_candle_low_high",
    }
    strat_synth = OrbVersion2_2Strategy(parameters=params)
    strat_explicit = OrbVersion2_2Strategy(parameters=params)

    entry_5m = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25040.0, "high": 25090.0, "low": 25010.0, "close": 25060.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 20), "open": 25060.0, "high": 25100.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 25), "open": 25050.0, "high": 25085.0, "low": 25020.0, "close": 25070.0, "volume": 100},
        # 09:30–10:00 30m bucket: open=25070, high=25132, low=25062, close=25128, vol=600
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25095.0, "low": 25062.0, "close": 25090.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 35), "open": 25090.0, "high": 25110.0, "low": 25085.0, "close": 25105.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25105.0, "high": 25118.0, "low": 25100.0, "close": 25115.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25115.0, "high": 25128.0, "low": 25112.0, "close": 25125.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25125.0, "high": 25130.0, "low": 25118.0, "close": 25122.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 55), "open": 25122.0, "high": 25132.0, "low": 25120.0, "close": 25128.0, "volume": 100},
        # 10:00 confirmation bar
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25128.0, "high": 25142.0, "low": 25126.0, "close": 25138.0, "volume": 100},
    ]
    explicit_setup_30m = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25132.0, "low": 25062.0, "close": 25128.0, "volume": 600},
    ]

    sigs_s = strat_synth.generate_signals(entry_5m, symbol="NIFTY 50")
    sigs_e = strat_explicit.generate_multi_timeframe_signals(
        setup_candles=explicit_setup_30m,
        entry_candles=entry_5m,
        symbol="NIFTY 50",
    )
    assert len(sigs_s) == 1 and len(sigs_e) == 1
    assert sigs_s[0].candle_time == sigs_e[0].candle_time
    assert sigs_s[0].setup_candle_time == sigs_e[0].setup_candle_time
    assert sigs_s[0].setup_confirmed_time == sigs_e[0].setup_confirmed_time
    assert sigs_s[0].entry_price == sigs_e[0].entry_price
    assert sigs_s[0].stop_loss == sigs_e[0].stop_loss
    assert sigs_s[0].target == sigs_e[0].target
    assert sigs_s[0].diagnostics["htf_candle_ohlc"] == sigs_e[0].diagnostics["htf_candle_ohlc"]


def test_orb_v2_2_missing_opening_range_candle_rejected() -> None:
    """P0 Follow-Up Fix: Missing any candle inside [09:15, 09:30) rejects the session with MISSING_OPENING_RANGE_DATA."""
    strat = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
    })
    # 09:20 candle is missing from the [09:15, 09:30) 5m Opening Range!
    incomplete_or_5m = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25040.0, "high": 25090.0, "low": 25010.0, "close": 25060.0, "volume": 100},
        # 09:20 missing!
        {"time": make_dt(2026, 10, 14, 9, 25), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25070.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25095.0, "low": 25065.0, "close": 25090.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 35), "open": 25090.0, "high": 25110.0, "low": 25085.0, "close": 25105.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25105.0, "high": 25118.0, "low": 25100.0, "close": 25115.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25115.0, "high": 25128.0, "low": 25112.0, "close": 25125.0, "volume": 100},
    ]
    sigs = strat.generate_signals(incomplete_or_5m, symbol="NIFTY 50")
    assert len(sigs) == 0
    assert any(s.reason == "MISSING_OPENING_RANGE_DATA" for s in strat.skipped_setups)


def test_orb_v2_2_retest_and_breakout_same_candle_rejected_and_bounded_zone() -> None:
    """P1 Follow-Up Fix: In retest_confirmation mode, retest touch and breakout reclaim must occur on
    separate completed LTF candles, and deep pullbacks breaching the bounded zone are invalidated.
    """
    strat = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "entry_mode": "retest_confirmation",
        "breakout_buffer_points": 1.0,
        "retest_tolerance_points": 3.0,
        "max_confirm_bars": 3,
    })
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
    ]
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25118.0, "low": 25065.0, "close": 25112.0, "volume": 1000},
    ]
    # Case 1: 09:45 candle wicks down to 25101.0 (within [25097, 25103] retest zone) AND closes at 25125 (> prev high 25118).
    # Same-candle retest + breakout MUST NOT confirm on 09:45; it only confirms on a subsequent bar (09:50)!
    entry_same_then_next = [
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25095.0, "high": 25118.0, "low": 25092.0, "close": 25112.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25112.0, "high": 25126.0, "low": 25101.0, "close": 25125.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25125.0, "high": 25135.0, "low": 25122.0, "close": 25132.0, "volume": 100},
    ]
    # With only 09:40 and 09:45, 0 signals may be emitted (same-candle retest+breakout rejected)
    sigs_same_only = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_same_then_next[:2],
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(sigs_same_only) == 0

    # With 09:50 included, confirmation occurs on 09:50 (separate candle after 09:45 retest touch)
    sigs_two_step = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_same_then_next,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(sigs_two_step) == 1
    assert sigs_two_step[0].candle_time == make_dt(2026, 10, 14, 9, 50)

    # Case 2: Retracement breaches below ORH - retest_tol (25100 - 3 = 25097) -> RETEST_BREACHED_BOUNDED_ZONE
    entry_breached_zone = [
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25095.0, "high": 25118.0, "low": 25092.0, "close": 25112.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25112.0, "high": 25115.0, "low": 25090.0, "close": 25105.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25105.0, "high": 25135.0, "low": 25104.0, "close": 25130.0, "volume": 100},
    ]
    sigs_breached = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_breached_zone,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(sigs_breached) == 0
    assert any(s.reason == "RETEST_BREACHED_BOUNDED_ZONE" for s in strat.skipped_setups)


def test_orb_v2_2_missing_prev_ltf_candle_rejected() -> None:
    """P1 Follow-Up Fix: When require_prev_ltf_extreme_break=True, a missing or non-contiguous
    previous LTF candle must NOT silently pass confirmation (`MISSING_PREV_LTF_CANDLE`).
    """
    strat = OrbVersion2_2Strategy(parameters={
        "orb_window_minutes": 15,
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "require_prev_ltf_extreme_break": True,
        "max_confirm_bars": 1,
    })
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
    ]
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25118.0, "low": 25065.0, "close": 25112.0, "volume": 1000},
    ]
    # 09:40 5m candle is missing! 09:30 and 09:35 establish 5m stream, followed directly by 09:45 (10m gap)
    entry_missing_prev = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25070.0, "high": 25095.0, "low": 25065.0, "close": 25090.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 35), "open": 25090.0, "high": 25110.0, "low": 25085.0, "close": 25105.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25112.0, "high": 25130.0, "low": 25110.0, "close": 25125.0, "volume": 100},
    ]
    sigs = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_missing_prev,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(sigs) == 0
    assert any(s.reason == "MISSING_PREV_LTF_CANDLE" for s in strat.skipped_setups)


def test_orb_v2_2_unsorted_duplicate_and_irregular_stream_rejected() -> None:
    """P1 Follow-Up Fix: Stream integrity validator rejects unsorted, duplicate, and irregular-interval streams."""
    strat = OrbVersion2_2Strategy(parameters={
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
    })

    # 1. Unsorted timestamps
    unsorted_candles = [
        {"time": make_dt(2026, 10, 14, 9, 20), "open": 25000.0, "high": 25050.0, "low": 24990.0, "close": 25020.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25000.0, "high": 25050.0, "low": 24990.0, "close": 25020.0, "volume": 100},
    ]
    assert len(strat.generate_signals(unsorted_candles, symbol="NIFTY 50")) == 0
    assert strat.skipped_setups[0].reason == "UNSORTED_CANDLE_STREAM"

    # 2. Duplicate timestamps
    duplicate_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25000.0, "high": 25050.0, "low": 24990.0, "close": 25020.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25030.0, "volume": 100},
    ]
    assert len(strat.generate_signals(duplicate_candles, symbol="NIFTY 50")) == 0
    assert strat.skipped_setups[0].reason == "DUPLICATE_CANDLE_TIMESTAMP"

    # 3. Irregular candle intervals (5m followed by 7m)
    irregular_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25000.0, "high": 25050.0, "low": 24990.0, "close": 25020.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 20), "open": 25020.0, "high": 25060.0, "low": 25010.0, "close": 25030.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 27), "open": 25030.0, "high": 25070.0, "low": 25020.0, "close": 25040.0, "volume": 100},
    ]
    assert len(strat.generate_signals(irregular_candles, symbol="NIFTY 50")) == 0
    assert strat.skipped_setups[0].reason == "IRREGULAR_CANDLE_INTERVAL"


def test_five_new_orb_v2_research_strategies_inheritance_and_factory() -> None:
    """Verifies all 5 new ORB v2 research strategies subclass OrbVersion2Strategy, are wired into get_strategy_engine,
    and leave OrbVersion2Strategy and OrbVersion2_2Strategy completely untouched."""
    from app.services.strategies import (
        OrbVersion2Strategy_FailedBreakouts,
        OrbVersion2Strategy_ChartReveals,
        OrbVersion2Strategy_DirectionalTiming,
        OrbVersion2Strategy_CodeFixes,
        OrbVersion2Strategy_v2_3,
    )

    mappings = [
        ("orb_version2_failed_breakouts", OrbVersion2Strategy_FailedBreakouts),
        ("orb_version2_chart_reveals", OrbVersion2Strategy_ChartReveals),
        ("orb_version2_directional_timing", OrbVersion2Strategy_DirectionalTiming),
        ("orb_version2_code_fixes", OrbVersion2Strategy_CodeFixes),
        ("orb_version2_3", OrbVersion2Strategy_v2_3),
    ]
    for slug, cls in mappings:
        assert issubclass(cls, OrbVersion2Strategy)
        eng = get_strategy_engine(slug, {"setup_timeframe": "30m", "entry_timeframe": "15m"})
        assert isinstance(eng, cls)
        assert isinstance(eng, OrbVersion2Strategy)

    # Confirm DB / default list includes all 5 new strategies alongside immutable v0.2 and v2.2
    ids = {s["id"] for s in list_strategies()}
    for expected_id in (
        "strat_orb_version2",
        "strat_orb_version2_2",
        "strat_orb_v2_failed_breakouts",
        "strat_orb_v2_chart_reveals",
        "strat_orb_v2_directional_timing",
        "strat_orb_v2_code_fixes",
        "strat_orb_version2_3",
    ):
        assert expected_id in ids


def test_orb_v2_3_next_bar_open_inside_or_and_gap_rejection() -> None:
    """Priority 0 / Fix B: Next-bar opening price back inside OR or excessive gap is rejected before fill."""
    from app.services.strategies import OrbVersion2Strategy_v2_3

    strat = OrbVersion2Strategy_v2_3(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "min_or_width_points": 20.0,
        "max_or_width_points": 120.0,
        "risk_reward_ratio": 1.5,
    })

    # OR [09:15, 09:30): ORH = 25060, ORL = 25000 (width = 60 pts)
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
    ]
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25080.0, "low": 25040.0, "close": 25075.0, "volume": 1000},
    ]
    # 10:00 15m bar confirms at 10:15 (close = 25082 > prev high 25078, ext = 22 <= 35).
    # BUT next 15m bar at 10:15 opens at 25055 (back inside ORH 25060)!
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25068.0, "low": 25040.0, "close": 25062.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25062.0, "high": 25078.0, "low": 25058.0, "close": 25075.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25074.0, "high": 25085.0, "low": 25070.0, "close": 25082.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 15), "open": 25055.0, "high": 25060.0, "low": 25010.0, "close": 25015.0, "volume": 500},
    ]

    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="strat_orb_version2_3",
        strategy_name="ORB v2.3",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=entry_candles,
        setup_candles=setup_candles,
        range_candles=range_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert len(res.trades) == 0
    assert any(s.reason == "NEXT_BAR_OPEN_INSIDE_OR" for s in res.skipped_trades)


def test_orb_v2_directional_timing_blocks_chop_windows_and_admits_prime_wave() -> None:
    """Section 5: OrbVersion2Strategy_DirectionalTiming blocks 10:30/10:45 IST chop while admitting 10:15 IST expansion."""
    from app.services.strategies import OrbVersion2Strategy_DirectionalTiming

    strat = OrbVersion2Strategy_DirectionalTiming(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
    })

    # Session 1 (Oct 14): HTF setup completes at 10:00, LTF confirms on 10:00-10:15 bar (10:15 IST -> ADMITTED!)
    # Session 2 (Oct 15): HTF setup completes at 10:30, LTF confirms on 10:30-10:45 bar (10:45 IST -> BLOCKED!)
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
        {"time": make_dt(2026, 10, 15, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
    ]
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25040.0, "close": 25070.0, "volume": 1000},
        {"time": make_dt(2026, 10, 15, 9, 30), "open": 25030.0, "high": 25055.0, "low": 25020.0, "close": 25045.0, "volume": 1000},
        {"time": make_dt(2026, 10, 15, 10, 0), "open": 25045.0, "high": 25075.0, "low": 25040.0, "close": 25070.0, "volume": 1000},
    ]
    entry_candles = [
        # Oct 14 -> confirms at 10:15 IST
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25040.0, "close": 25060.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25055.0, "close": 25070.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25069.0, "high": 25085.0, "low": 25065.0, "close": 25082.0, "volume": 500},
        # Oct 15 -> confirms at 10:45 IST (inside blocked 10:25-11:05 window)
        {"time": make_dt(2026, 10, 15, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
        {"time": make_dt(2026, 10, 15, 9, 30), "open": 25030.0, "high": 25050.0, "low": 25020.0, "close": 25040.0, "volume": 500},
        {"time": make_dt(2026, 10, 15, 9, 45), "open": 25040.0, "high": 25055.0, "low": 25035.0, "close": 25045.0, "volume": 500},
        {"time": make_dt(2026, 10, 15, 10, 0), "open": 25045.0, "high": 25060.0, "low": 25040.0, "close": 25055.0, "volume": 500},
        {"time": make_dt(2026, 10, 15, 10, 15), "open": 25055.0, "high": 25075.0, "low": 25050.0, "close": 25070.0, "volume": 500},
        {"time": make_dt(2026, 10, 15, 10, 30), "open": 25069.0, "high": 25085.0, "low": 25065.0, "close": 25082.0, "volume": 500},
    ]

    sigs = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(sigs) == 1
    assert sigs[0].session_date == date(2026, 10, 14)
    assert any(s.reason == "BLOCKED_WEAK_ENTRY_TIME_WINDOW" and s.session_date == date(2026, 10, 15) for s in strat.skipped_setups)


def test_chart_reveals_profit_protection_and_close_exit_timestamps() -> None:
    """Section 4 & 6B: Multi-stage MFE profit protection locks breakeven/reduced risk on subsequent bars,
    and close-based exits record candle completion timestamp + trade_failure_classification."""
    from app.services.strategies import OrbVersion2Strategy_ChartReveals

    strat = OrbVersion2Strategy_ChartReveals(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "risk_reward_ratio": 1.5,
    })
    # ORH=25060, ORL=25000, Mid=25030
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
    ]
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25078.0, "low": 25040.0, "close": 25072.0, "volume": 1000},
    ]
    # Signal on 10:00 bar (close=25080). Entry at 10:15 open=25080 (fill=25081 with 1pt slip; SL=25028 -> risk=53 pts).
    # 10:15 bar rallies to 25125 (+44 pts = +0.83R >= 0.75R breakeven trigger!), closes at 25115.
    # 10:30 bar reverses down to 25070 -> hits protected BREAKEVEN stop (25081 + 2 = 25083) instead of full 25028 stop!
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25040.0, "close": 25060.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25076.0, "low": 25055.0, "close": 25072.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 0), "open": 25071.0, "high": 25082.0, "low": 25068.0, "close": 25080.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25125.0, "low": 25078.0, "close": 25115.0, "volume": 500},
        {"time": make_dt(2026, 10, 14, 10, 30), "open": 25110.0, "high": 25112.0, "low": 25070.0, "close": 25072.0, "volume": 500},
    ]

    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="strat_orb_v2_chart_reveals",
        strategy_name="Chart Reveals",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=entry_candles,
        setup_candles=setup_candles,
        range_candles=range_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert len(res.trades) == 1
    tr = res.trades[0]
    assert tr.exit_reason == "BREAKEVEN"
    assert tr.exit_price > 25080.0  # Stopped near breakeven + offset, NOT down at 25028!
    assert tr.diagnostics is not None
    assert "orb_width" in tr.diagnostics
    assert "candle_body_to_range_ratio" in tr.diagnostics
    assert "trade_failure_classification" in tr.diagnostics


def test_separate_candle_retest_and_reclaim_mode() -> None:
    """Section 9.3: Separate-candle retest_and_reclaim requires bar k1 pullback to ORH/ORL and strictly subsequent bar k2 > k1 reclaim."""
    from app.services.strategies import OrbVersion2Strategy_v2_3

    strat = OrbVersion2Strategy_v2_3(parameters={
        "setup_timeframe": "15m",
        "entry_timeframe": "5m",
        "entry_mode": "retest_and_reclaim",
        "retest_tolerance_points": 5.0,
        "retest_window_bars": 4,
        "blocked_entry_windows": [],
        "permitted_entry_end": "11:30",
    })
    range_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 500},
    ]
    setup_candles = [
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 1000},
    ]
    # 09:45 5m bar pulls back to 25062 (within ORH 25060 + 5pt tolerance) and closes at 25066 (bar k1: retest!)
    # 09:50 5m bar reclaims above retest high (25068) and closes bullish at 25074 (bar k2 > k1: reclaim!)
    entry_candles = [
        {"time": make_dt(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25040.0, "low": 25000.0, "close": 25035.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 20), "open": 25035.0, "high": 25055.0, "low": 25030.0, "close": 25048.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 25), "open": 25048.0, "high": 25060.0, "low": 25040.0, "close": 25050.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25064.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 35), "open": 25060.0, "high": 25070.0, "low": 25058.0, "close": 25066.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 40), "open": 25066.0, "high": 25075.0, "low": 25064.0, "close": 25070.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 45), "open": 25068.0, "high": 25068.0, "low": 25062.0, "close": 25066.0, "volume": 100},
        {"time": make_dt(2026, 10, 14, 9, 50), "open": 25066.0, "high": 25076.0, "low": 25065.0, "close": 25074.0, "volume": 100},
    ]
    sigs = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        range_candles=range_candles,
        symbol="NIFTY 50",
    )
    assert len(sigs) == 1
    assert sigs[0].candle_time == make_dt(2026, 10, 14, 9, 50)




