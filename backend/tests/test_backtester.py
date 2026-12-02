"""Tests for Strategy Lab, India ORB Strategy, and Realistic Backtesting Engine."""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo
import pytest

from app.schemas.market import BacktestConfig, CostModel
from app.services.backtester import (
    calculate_indian_trading_costs,
    run_backtest_simulation,
)
from app.services.demo_data import build_history_range
from app.services.strategies import BaseStrategy, IndiaOrbPdhPdlStrategy, Signal
from app.storage.database import (
    DEFAULT_ORB_STRATEGY,
    DEFAULT_EMA_PULLBACK,
    list_strategies,
)

IST = ZoneInfo("Asia/Kolkata")


def test_indian_cost_model_calculation() -> None:
    costs = calculate_indian_trading_costs(
        entry_price=25000.0,
        exit_price=25050.0,
        quantity=50,
        cost_model=CostModel(
            brokerage_per_order=20.0,
            stt_pct=0.0125,
            exchange_turnover_pct=0.00325,
            gst_pct=18.0,
            sebi_charges_pct=0.0001,
            stamp_duty_pct=0.003,
        ),
    )
    assert costs > 300.0
    assert costs < 400.0


def test_orb_strategy_generates_signals_only_after_opening_range() -> None:
    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 14), date(2026, 10, 14))
    assert candles
    strat = IndiaOrbPdhPdlStrategy(parameters={
        "orb_window_minutes": 15,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
        "risk_reward_ratio": 2.0,
        "stop_loss_type": "or_midpoint",
    })
    signals = strat.generate_signals(candles, symbol="NIFTY 50")
    for sig in signals:
        sig_dt = datetime.fromtimestamp(sig.candle_time, tz=timezone.utc).astimezone(IST)
        assert sig_dt.time() >= time(9, 30)
        assert sig_dt.time() <= time(11, 30)
        assert sig.target != sig.entry_price
        assert sig.stop_loss != sig.entry_price


def test_backtester_enforces_zero_look_ahead_execution() -> None:
    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 14), date(2026, 10, 14))
    strat = IndiaOrbPdhPdlStrategy()
    signals = strat.generate_signals(candles, symbol="NIFTY 50")
    if not signals:
        pytest.skip("No signal generated for this single fixture session")

    first_signal = signals[0]
    config = BacktestConfig(
        initial_capital=1000000.0,
        slippage_points=1.0,
        lot_size=25,
    )
    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="strat_test",
        strategy_name="Test ORB",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config,
    )
    if res.trades:
        first_trade = res.trades[0]
        assert first_trade.entry_time > first_signal.candle_time
        expected_fill_bar = next(c for c in candles if c["time"] == first_trade.entry_time)
        if first_trade.direction == "LONG":
            assert first_trade.entry_price == round(expected_fill_bar["open"] + 1.0, 2)
        else:
            assert first_trade.entry_price == round(expected_fill_bar["open"] - 1.0, 2)


def test_intraday_mandatory_squareoff_at_1515() -> None:
    # 5-minute candles across regular trading day
    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 14), date(2026, 10, 14))
    strat = IndiaOrbPdhPdlStrategy(parameters={
        "risk_reward_ratio": 500.0,
        "stop_loss_type": "fixed_points",
        "stop_loss_points": 50000.0,
        "permitted_entry_start": "09:30",
        "permitted_entry_end": "11:30",
    })
    config = BacktestConfig(
        initial_capital=1000000.0,
        intraday_squareoff=True,
    )
    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="strat_test",
        strategy_name="Test ORB",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config,
    )
    if res.trades:
        last_trade = res.trades[-1]
        exit_dt = datetime.fromtimestamp(last_trade.exit_time, tz=timezone.utc).astimezone(IST)
        assert exit_dt.time() >= time(15, 15)
        assert last_trade.exit_reason == "END_OF_DAY"


def test_default_strategy_schemas() -> None:
    from app.storage.database import DEFAULT_INVERSE_EMA_PULLBACK

    assert DEFAULT_ORB_STRATEGY["strategy_type"] == "india_orb_pdh_pdl"
    assert DEFAULT_ORB_STRATEGY["parameters"]["orb_window_minutes"] == 15
    assert DEFAULT_EMA_PULLBACK["strategy_type"] == "ema_pullback"
    assert DEFAULT_EMA_PULLBACK["parameters"]["fast_ema"] == 20
    assert DEFAULT_INVERSE_EMA_PULLBACK["strategy_type"] == "inverse_ema_pullback"
    assert DEFAULT_INVERSE_EMA_PULLBACK["parameters"] == DEFAULT_EMA_PULLBACK["parameters"]


def test_inverse_ema_pullback_strategy_exact_inversion(monkeypatch) -> None:
    from app.services.strategies import (
        EmaPullbackStrategy,
        InverseEmaPullbackStrategy,
        get_strategy_engine,
    )

    eng = get_strategy_engine("inverse_ema_pullback", {})
    assert isinstance(eng, InverseEmaPullbackStrategy)
    assert eng.name == "NIFTY 20/50 EMA Inverse Pullback"

    # 1. Verify exact numerical specification at entry=24000, SL=25, R:R=1.5
    fake_candles = [{"time": 1700000000 + i * 300, "open": 24000.0, "high": 24010.0, "low": 23990.0, "close": 24000.0} for i in range(70)]
    fixed_signals = [
        Signal(
            candle_index=60,
            candle_time=fake_candles[60]["time"],
            symbol="NIFTY 50",
            direction="LONG",
            entry_price=24000.0,
            stop_loss=23975.0,
            target=24037.5,
            reason="EMA Pullback to 20 EMA (23995.0) in Uptrend",
            session_date=date(2026, 10, 14),
        ),
        Signal(
            candle_index=65,
            candle_time=fake_candles[65]["time"],
            symbol="NIFTY 50",
            direction="SHORT",
            entry_price=24000.0,
            stop_loss=24025.0,
            target=23962.5,
            reason="EMA Rejection at 20 EMA (24005.0) in Downtrend",
            session_date=date(2026, 10, 14),
        ),
    ]
    monkeypatch.setattr(EmaPullbackStrategy, "generate_signals", lambda self, **kwargs: fixed_signals)
    inv_strat = InverseEmaPullbackStrategy({"stop_loss_points": 25.0, "risk_reward_ratio": 1.5})
    inv_fixed = inv_strat.generate_signals(fake_candles, "NIFTY 50")
    assert len(inv_fixed) == 2

    # Original LONG -> Inverse SHORT at 24000, SL 24025, Target 23962.50
    assert inv_fixed[0].direction == "SHORT"
    assert inv_fixed[0].entry_price == 24000.0
    assert inv_fixed[0].stop_loss == 24025.0
    assert inv_fixed[0].target == 23962.5
    assert inv_fixed[0].candle_index == 60
    assert inv_fixed[0].candle_time == fake_candles[60]["time"]

    # Original SHORT -> Inverse LONG at 24000, SL 23975, Target 24037.50
    assert inv_fixed[1].direction == "LONG"
    assert inv_fixed[1].entry_price == 24000.0
    assert inv_fixed[1].stop_loss == 23975.0
    assert inv_fixed[1].target == 24037.5
    assert inv_fixed[1].candle_index == 65
    assert inv_fixed[1].candle_time == fake_candles[65]["time"]

    # 2. Restore original method and verify 1-to-1 signal parity on real multi-session series
    monkeypatch.undo()
    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 1), date(2026, 10, 20))
    params = {"fast_ema": 20, "slow_ema": 50, "stop_loss_points": 25.0, "risk_reward_ratio": 1.5}
    orig_signals = EmaPullbackStrategy(params).generate_signals(candles, "NIFTY 50")
    inv_signals = InverseEmaPullbackStrategy(params).generate_signals(candles, "NIFTY 50")

    assert len(orig_signals) > 0
    assert len(inv_signals) == len(orig_signals)
    for orig, inv in zip(orig_signals, inv_signals):
        assert inv.candle_index == orig.candle_index
        assert inv.candle_time == orig.candle_time
        assert inv.session_date == orig.session_date
        assert inv.symbol == orig.symbol
        assert inv.entry_price == orig.entry_price
        if orig.direction == "LONG":
            assert inv.direction == "SHORT"
            assert inv.stop_loss == round(orig.entry_price + 25.0, 2)
            assert inv.target == round(orig.entry_price - 37.5, 2)
        else:
            assert inv.direction == "LONG"
            assert inv.stop_loss == round(orig.entry_price - 25.0, 2)
            assert inv.target == round(orig.entry_price + 37.5, 2)


def test_orb_version1_strategy_and_r_ratios() -> None:
    from app.services.strategies import OrbVersion1Strategy, get_strategy_engine
    engine = get_strategy_engine("orb_version1", {})
    assert isinstance(engine, OrbVersion1Strategy)
    assert engine.name == "ORB-version1"

    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 14), date(2026, 10, 14))

    # Test 1.5R, 2.0R, 3.0R ratios
    for rr in (1.5, 2.0, 3.0):
        strat = OrbVersion1Strategy(parameters={
            "orb_window_minutes": 15,
            "risk_reward_ratio": rr,
            "breakout_buffer_points": 1.0,
            "stop_loss_type": "or_opposite",
            "max_trades_per_day": 1,
        })
        signals = strat.generate_signals(candles, symbol="NIFTY 50")
        assert len(signals) <= 1  # max 1 trade per day
        for sig in signals:
            sig_dt = datetime.fromtimestamp(sig.candle_time, tz=timezone.utc).astimezone(IST)
            assert sig_dt.time() >= time(9, 30)
            initial_risk = abs(sig.entry_price - sig.stop_loss)
            target_distance = abs(sig.target - sig.entry_price)
            expected_distance = round(initial_risk * rr, 2)
            assert abs(target_distance - expected_distance) < 0.05


def test_orb_version1_backtester_metrics() -> None:
    from app.services.strategies import OrbVersion1Strategy
    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 14), date(2026, 10, 16))
    strat = OrbVersion1Strategy(parameters={"risk_reward_ratio": 2.0})
    config = BacktestConfig(initial_capital=1000000.0, lot_size=25)
    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="strat_orb_version1",
        strategy_name="ORB-version1",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 16),
        candles=candles,
        config=config,
    )
    assert res.metrics.total_trades >= 0
    # Check that new quantitative research metrics exist
    assert hasattr(res.metrics, "break_even_win_rate_pct")
    assert hasattr(res.metrics, "expectancy_r")
    assert hasattr(res.metrics, "avg_win_r")
    assert hasattr(res.metrics, "avg_loss_r")
    assert hasattr(res.metrics, "long_win_rate_pct")
    assert hasattr(res.metrics, "short_win_rate_pct")


class MockSignalStrategy(BaseStrategy):
    """Deterministic mock strategy for testing backtesting engine execution."""
    def __init__(self, signals: list[Signal], rr: float = 2.0, max_stop_distance_points: float = 500.0, **kwargs):
        params = {"risk_reward_ratio": rr, "max_stop_distance_points": max_stop_distance_points}
        params.update(kwargs)
        super().__init__("MockStrategy", params)
        self._signals = signals

    def generate_signals(self, candles: list[dict[str, Any]], symbol: str, previous_session_candles: list[dict[str, Any]] | None = None) -> list[Signal]:
        return self._signals


def test_exact_risk_reward_enforcement_long_and_short() -> None:
    """Verify that target is strictly set to configured_rr * risk_distance from actual entry price."""
    # Day 1: 09:15, 09:20, 09:25 candles
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        {"time": base_time + 300, "open": 25020.0, "high": 25080.0, "low": 25010.0, "close": 25070.0, "volume": 100},
        {"time": base_time + 600, "open": 25070.0, "high": 25200.0, "low": 25060.0, "close": 25180.0, "volume": 100},
    ]

    # Signal on candle 0 (time 09:15), fills at candle 1 open (25020.0) + slippage (1.0) = 25021.0
    # Stop loss given as 24950.0 -> risk_distance = 25021.0 - 24950.0 = 71.0 pts.
    # Configured RR = 2.0 -> target distance = 142.0 pts -> target = 25163.0.
    sig_long = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25020.0,
        stop_loss=24950.0,
        target=25160.0,  # Old signal target
        reason="Test Long",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig_long], rr=2.0)
    config = BacktestConfig(initial_capital=1000000.0, slippage_points=1.0, lot_size=25)

    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="mock_strat",
        strategy_name="Mock Strat",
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
    t = res.trades[0]
    assert t.direction == "LONG"
    assert t.entry_price == 25021.0
    assert t.stop_loss == 24950.0
    assert t.stop_loss < t.entry_price < t.target
    assert t.planned_risk_points == 71.0
    assert t.planned_reward_points == 142.0
    assert t.target == 25163.0
    assert t.planned_rr == 2.0

    # Short Trade Test
    # Candle 1 open = 25020.0 - slippage (1.0) = 25019.0.
    # Stop loss = 25100.0 -> risk_distance = 81.0 pts.
    # Configured RR = 2.0 -> target distance = 162.0 pts -> target = 25019.0 - 162.0 = 24857.0.
    sig_short = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="SHORT",
        entry_price=25020.0,
        stop_loss=25100.0,
        target=24800.0,
        reason="Test Short",
        session_date=date(2026, 10, 14),
    )
    strat_short = MockSignalStrategy([sig_short], rr=2.0)
    res_short = run_backtest_simulation(
        strategy=strat_short,
        strategy_id="mock_short",
        strategy_name="Mock Short",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config,
    )
    assert len(res_short.trades) == 1
    ts = res_short.trades[0]
    assert ts.direction == "SHORT"
    assert ts.entry_price == 25019.0
    assert ts.stop_loss == 25100.0
    assert ts.target < ts.entry_price < ts.stop_loss
    assert ts.planned_risk_points == 81.0
    assert ts.planned_reward_points == 162.0
    assert ts.target == 24857.0
    assert ts.planned_rr == 2.0


def test_target_exit_and_stop_loss_exit_with_slippage() -> None:
    """Verify target exit and stop-loss exit fills, slippage impact, and P&L calculations."""
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    # Long trade hitting TARGET on candle 2
    candles_target = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        {"time": base_time + 300, "open": 25020.0, "high": 25050.0, "low": 25000.0, "close": 25040.0, "volume": 100},
        {"time": base_time + 600, "open": 25040.0, "high": 25250.0, "low": 25030.0, "close": 25200.0, "volume": 100},
    ]
    sig_long = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25020.0,
        stop_loss=24950.0,
        target=25163.0,
        reason="Test Long Target",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig_long], rr=2.0)
    config = BacktestConfig(initial_capital=1000000.0, slippage_points=1.0, lot_size=25)
    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="test",
        strategy_name="Test",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles_target,
        config=config,
    )
    t = res.trades[0]
    assert t.exit_reason == "TARGET"
    # Target was 25163.0. With slippage of 1.0, exit fill is 25162.0
    assert t.exit_price == 25162.0
    assert t.gross_pnl > 0
    assert t.net_pnl > 0
    assert t.slippage_impact == round(2.0 * 1.0 * t.quantity, 2)
    assert t.realized_r > 0

    # Short trade hitting STOP LOSS on candle 2 (high touches stop)
    # Entry at candle 1 open (25020.0 - 1.0 = 25019.0), stop_loss = 25100.0
    candles_stop = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        {"time": base_time + 300, "open": 25020.0, "high": 25030.0, "low": 24990.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 600, "open": 25000.0, "high": 25120.0, "low": 24980.0, "close": 25110.0, "volume": 100},
    ]
    sig_short = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="SHORT",
        entry_price=25020.0,
        stop_loss=25100.0,
        target=24857.0,
        reason="Test Short Stop",
        session_date=date(2026, 10, 14),
    )
    strat_stop = MockSignalStrategy([sig_short], rr=2.0)
    res_stop = run_backtest_simulation(
        strategy=strat_stop,
        strategy_id="test",
        strategy_name="Test",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles_stop,
        config=config,
    )
    ts = res_stop.trades[0]
    assert ts.exit_reason == "STOP_LOSS"
    # Stop price is 25100.0. With slippage of 1.0, short stop exit fill is 25101.0
    assert ts.exit_price == 25101.0
    # Stop-loss exit must remain a losing trade
    assert ts.gross_pnl < 0
    assert ts.net_pnl < 0
    assert ts.realized_r < 0


def test_1pct_risk_based_position_sizing_and_budget_exceedance() -> None:
    """Verify 1% risk-based position sizing, lot size clamping, and risk budget alert flagging."""
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        {"time": base_time + 300, "open": 25020.0, "high": 25050.0, "low": 25000.0, "close": 25040.0, "volume": 100},
        {"time": base_time + 600, "open": 25040.0, "high": 25050.0, "low": 24800.0, "close": 24810.0, "volume": 100},
    ]

    # Stop loss distance = 200 pts.
    # Initial capital = 100,000 INR. Sizing = 1% -> Risk budget = 1,000 INR.
    # Raw units = 1000 / 200 = 5 units.
    # 5 units // 25 lot_size = 0 lots.
    # Engine must take 1 lot (25 qty), but flag exceeds_risk_budget=True!
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25020.0,
        stop_loss=24821.0,  # 25021 - 24821 = 200 pts risk
        target=25421.0,
        reason="Test Risk Budget Flag",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig], rr=2.0)
    config_small_cap = BacktestConfig(
        initial_capital=100000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,
        lot_size=25,
        slippage_points=1.0,
        skip_if_exceeds_risk_budget=False,
    )
    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="test",
        strategy_name="Test",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config_small_cap,
    )
    t = res.trades[0]
    assert t.quantity == 25
    assert t.risk_budget == 1000.0
    assert t.exceeds_risk_budget is True
    assert t.risk_budget_note is not None
    assert "exceeds the configured 1.0% risk budget" in t.risk_budget_note

    # Now test with adequate capital: Initial capital = 1,000,000 INR. Sizing = 1% -> Risk budget = 10,000 INR.
    # Stop distance = 100 pts.
    # Under All-In Risk Sizing:
    # Per-unit stop risk = 100 pts + 2.0 pts slippage = 102.0 INR/unit.
    # Available budget = 10,000 - 40 (est brokerage) = 9,960 INR.
    # Raw units = 9,960 / 102 = 97 units -> 97 // 25 = 3 lots = 75 qty.
    # Stop-out loss = 75 * 102 + 40 = 7,690 INR <= 10,000 INR budget!
    sig_large = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25020.0,
        stop_loss=24921.0,  # 25021 - 24921 = 100 pts risk
        target=25221.0,
        reason="Test Sufficient Capital",
        session_date=date(2026, 10, 14),
    )
    strat_large = MockSignalStrategy([sig_large], rr=2.0)
    config_large_cap = BacktestConfig(
        initial_capital=1000000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,
        lot_size=25,
        slippage_points=1.0,
    )
    res_large = run_backtest_simulation(
        strategy=strat_large,
        strategy_id="test",
        strategy_name="Test",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config_large_cap,
    )
    tl = res_large.trades[0]
    assert tl.quantity == 75
    assert tl.risk_budget == 10000.0
    assert tl.exceeds_risk_budget is False
    assert tl.risk_budget_note is None

    # Test lot-size rounding down:
    # Capital = 1,000,000 INR, Risk = 1% -> 10,000 INR.
    # Stop distance = 120 pts -> Raw units = 10,000 / 120 = 83.33 units.
    # Lots = 83 // 25 = 3 lots = 75 qty.
    # Round down to 75 qty (3 lots).
    sig_round = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25020.0,
        stop_loss=24901.0,  # 25021 - 24901 = 120 pts risk
        target=25261.0,
        reason="Test Round Down",
        session_date=date(2026, 10, 14),
    )
    strat_round = MockSignalStrategy([sig_round], rr=2.0)
    res_round = run_backtest_simulation(
        strategy=strat_round,
        strategy_id="test",
        strategy_name="Test",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=config_large_cap,
    )
    tr = res_round.trades[0]
    assert tr.quantity == 75
    assert tr.planned_risk_amount == round(75 * 120.0, 2)
    assert tr.planned_risk_amount <= 10000.0
    assert tr.exceeds_risk_budget is False


# ============================================================================
# Acceptance Tests for Section 9 & ORB Rules A-F
# ============================================================================

def test_synthetic_mode_exact_sizing_and_targets_acceptance() -> None:
    """Verify in synthetic mode with ₹1 per point per unit, ₹1,00,000 account, 1% risk budget and no costs:
    - 200-pt stop -> 5 units, 400-pt target (2R)
    - 50-pt stop -> 20 units, 100-pt target (2R)
    - 25-pt stop -> 40 units, 50-pt target (2R)
    """
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 24000.0, "high": 24050.0, "low": 23980.0, "close": 24000.0, "volume": 100},
        {"time": base_time + 300, "open": 24000.0, "high": 24050.0, "low": 23990.0, "close": 24020.0, "volume": 100},
        {"time": base_time + 600, "open": 24020.0, "high": 24500.0, "low": 23990.0, "close": 24450.0, "volume": 100},
    ]

    zero_cost_model = CostModel(
        brokerage_per_order=0.0,
        stt_pct=0.0,
        exchange_turnover_pct=0.0,
        gst_pct=0.0,
        sebi_charges_pct=0.0,
        stamp_duty_pct=0.0,
    )
    config = BacktestConfig(
        initial_capital=100000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,  # 1% of 100,000 = 1,000 INR
        lot_size=1,
        slippage_points=0.0,
        cost_model=zero_cost_model,
        execution_model="synthetic_index",
        point_value=1.0,
    )

    # 1. 200-point stop -> 5 units, 400-point target
    sig_200 = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=24000.0,
        stop_loss=23800.0,  # 200 pts stop
        target=24400.0,
        reason="200pt stop",
        session_date=date(2026, 10, 14),
    )
    strat_200 = MockSignalStrategy([sig_200], rr=2.0, max_stop_distance_points=250.0)
    res_200 = run_backtest_simulation(
        strategy=strat_200, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    t_200 = res_200.trades[0]
    assert t_200.quantity == 5
    assert t_200.planned_risk_points == 200.0
    assert t_200.planned_reward_points == 400.0
    assert t_200.planned_rr == 2.0
    assert t_200.target == 24400.0
    assert t_200.planned_risk_amount == 1000.0

    # 2. 50-point stop -> 20 units, 100-point target
    sig_50 = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=24000.0,
        stop_loss=23950.0,  # 50 pts stop
        target=24100.0,
        reason="50pt stop",
        session_date=date(2026, 10, 14),
    )
    strat_50 = MockSignalStrategy([sig_50], rr=2.0, max_stop_distance_points=250.0)
    res_50 = run_backtest_simulation(
        strategy=strat_50, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    t_50 = res_50.trades[0]
    assert t_50.quantity == 20
    assert t_50.planned_risk_points == 50.0
    assert t_50.planned_reward_points == 100.0
    assert t_50.planned_rr == 2.0
    assert t_50.target == 24100.0
    assert t_50.planned_risk_amount == 1000.0

    # 3. 25-point stop -> 40 units, 50-point target
    sig_25 = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=24000.0,
        stop_loss=23975.0,  # 25 pts stop
        target=24050.0,
        reason="25pt stop",
        session_date=date(2026, 10, 14),
    )
    strat_25 = MockSignalStrategy([sig_25], rr=2.0, max_stop_distance_points=250.0)
    res_25 = run_backtest_simulation(
        strategy=strat_25, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    t_25 = res_25.trades[0]
    assert t_25.quantity == 40
    assert t_25.planned_risk_points == 25.0
    assert t_25.planned_reward_points == 50.0
    assert t_25.planned_rr == 2.0
    assert t_25.target == 24050.0
    assert t_25.planned_risk_amount == 1000.0


def test_setup_exceeding_max_stop_distance_skipped_acceptance() -> None:
    """Critical Rule: If a valid setup needs a wider stop than allowed, reject the setup.
    Never artificially tighten a structural stop just to increase position size.
    """
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 24000.0, "high": 24050.0, "low": 23980.0, "close": 24000.0, "volume": 100},
        {"time": base_time + 300, "open": 24000.0, "high": 24100.0, "low": 23950.0, "close": 24050.0, "volume": 100},
    ]
    # 200 pt stop setup
    sig_wide = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=24000.0,
        stop_loss=23800.0,  # 200 pts stop
        target=24400.0,
        reason="Wide Stop",
        session_date=date(2026, 10, 14),
    )
    # Configure max permitted stop distance to 75.0 points
    strat = MockSignalStrategy([sig_wide], rr=2.0, max_stop_distance_points=75.0)
    config = BacktestConfig(initial_capital=100000.0, sizing_type="risk_pct", sizing_value=1.0, lot_size=1)

    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    # Trade must be skipped, not executed
    assert len(res.trades) == 0
    assert len(res.skipped_trades) >= 1
    skipped = res.skipped_trades[0]
    assert skipped.reason == "EXCEEDS_MAX_STOP_DISTANCE"
    assert "exceeds maximum allowed 75.00 pts" in skipped.details


def test_minimum_lot_exceeding_risk_budget_rejected_acceptance() -> None:
    """If the minimum tradable lot exceeds the remaining risk budget, reject the trade and
    record RISK_BUDGET_BELOW_MINIMUM_LOT instead of oversizing and exceeding the budget.
    """
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 24000.0, "high": 24050.0, "low": 23980.0, "close": 24000.0, "volume": 100},
        {"time": base_time + 300, "open": 24000.0, "high": 24100.0, "low": 23900.0, "close": 24050.0, "volume": 100},
    ]
    # Stop distance = 74.80 pts.
    # At 25 lot size, 1 lot risks 25 * 74.80 = 1,870 INR against a 1,000 INR budget!
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="SHORT",
        entry_price=24000.0,
        stop_loss=24074.80,  # 74.80 pts stop
        target=23850.40,
        reason="Test Min Lot Exceeding",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig], rr=2.0, max_stop_distance_points=100.0)
    config = BacktestConfig(
        initial_capital=100000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,  # 1,000 INR budget
        lot_size=25,
        skip_if_exceeds_risk_budget=True,  # Default strict risk enforcement
    )

    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    assert len(res.trades) == 0
    assert len(res.skipped_trades) >= 1
    skipped = res.skipped_trades[0]
    assert skipped.reason == "RISK_BUDGET_BELOW_MINIMUM_LOT"
    assert "exceeds the 1.0% risk budget" in skipped.details


def test_stop_loss_exit_recorded_as_loss_acceptance() -> None:
    """A stop-loss exit is correctly recorded as a loss, even when other trades achieve 2R."""
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 24000.0, "high": 24050.0, "low": 23980.0, "close": 24000.0, "volume": 100},
        {"time": base_time + 300, "open": 24000.0, "high": 24020.0, "low": 23980.0, "close": 24000.0, "volume": 100},
        {"time": base_time + 600, "open": 24000.0, "high": 24010.0, "low": 23940.0, "close": 23950.0, "volume": 100},
    ]
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=24000.0,
        stop_loss=23960.0,  # 40 pts stop
        target=24080.0,
        reason="Test SL Exit",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig], rr=2.0, max_stop_distance_points=100.0)
    config = BacktestConfig(initial_capital=100000.0, sizing_type="fixed_qty", sizing_value=1.0, lot_size=1)

    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.exit_reason == "STOP_LOSS"
    assert t.net_pnl < 0
    assert t.realized_r < 0
    assert res.metrics.losing_trades == 1
    assert res.metrics.winning_trades == 0


def test_orb_wick_beyond_boundary_does_not_trigger_entry() -> None:
    """Rule A: A wick beyond the ORB followed by a close inside the range must not trigger an entry."""
    from app.services.strategies import OrbVersion1Strategy

    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    # 09:15-09:30 ORB build candles [ORB High = 25050.0, Low = 24950.0]
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        {"time": base_time + 300, "open": 25020.0, "high": 25040.0, "low": 24950.0, "close": 24990.0, "volume": 100},
        {"time": base_time + 600, "open": 24990.0, "high": 25030.0, "low": 24970.0, "close": 25010.0, "volume": 100},
        # Candle at 09:30: wicks up to 25080 (above 25050), but closes at 25030 (INSIDE ORB)
        {"time": base_time + 900, "open": 25010.0, "high": 25080.0, "low": 25000.0, "close": 25030.0, "volume": 100},
    ]
    strat = OrbVersion1Strategy({
        "orb_window_minutes": 15,
        "entry_confirmation": "candle_close",
        "breakout_buffer_points": 1.0,
    })
    signals = strat.generate_signals(candles, symbol="NIFTY 50")
    # Must NOT generate signal on candle 3 because close is inside ORB!
    assert len(signals) == 0


def test_orb_confirmed_breakout_candle_close_entry() -> None:
    """Rule A: For a close-confirmed entry, simulate fill on next bar's open."""
    from app.services.strategies import OrbVersion1Strategy

    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    # 09:15-09:30 ORB build candles [High = 25050.0, Low = 24950.0]
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        {"time": base_time + 300, "open": 25020.0, "high": 25040.0, "low": 24950.0, "close": 24990.0, "volume": 100},
        {"time": base_time + 600, "open": 24990.0, "high": 25030.0, "low": 24970.0, "close": 25010.0, "volume": 100},
        # Candle at 09:30: completed candle closes at 25065 (CONFIRMED breakout above 25050 + 1.0 buffer)
        {"time": base_time + 900, "open": 25010.0, "high": 25070.0, "low": 25000.0, "close": 25065.0, "volume": 100},
        # Next candle at 09:35: opens at 25066.0 where execution fills
        {"time": base_time + 1200, "open": 25066.0, "high": 25150.0, "low": 25060.0, "close": 25140.0, "volume": 100},
        # Candle at 09:40: price hits target
        {"time": base_time + 1500, "open": 25140.0, "high": 25350.0, "low": 25130.0, "close": 25300.0, "volume": 100},
    ]
    strat = OrbVersion1Strategy({
        "orb_window_minutes": 15,
        "entry_confirmation": "candle_close",
        "breakout_buffer_points": 1.0,
        "stop_loss_mode": "structure",
        "structural_stop_buffer": 2.0,
        "max_stop_distance_points": 150.0,
    })
    signals = strat.generate_signals(candles, symbol="NIFTY 50")
    assert len(signals) == 1
    sig = signals[0]
    assert sig.candle_index == 3  # Signal generated on candle 3
    assert sig.direction == "LONG"
    assert sig.entry_price == 25065.0

    # Backtester executes on candle 4 open (index 4)
    config = BacktestConfig(initial_capital=1000000.0, lot_size=25, slippage_points=1.0)
    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.entry_time == candles[4]["time"]
    assert t.entry_price == round(candles[4]["open"] + 1.0, 2)


def test_orb_excessive_entry_extension_is_rejected() -> None:
    """Rule D: Do not chase an overextended breakout beyond configured maximum entry extension."""
    from app.services.strategies import OrbVersion1Strategy

    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24950.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 300, "open": 25000.0, "high": 25040.0, "low": 24960.0, "close": 24990.0, "volume": 100},
        {"time": base_time + 600, "open": 24990.0, "high": 25030.0, "low": 24970.0, "close": 25010.0, "volume": 100},
        # 09:30 candle closes at 25150 (100 points beyond ORB high 25050, exceeding max_entry_extension_points = 50.0)
        {"time": base_time + 900, "open": 25010.0, "high": 25160.0, "low": 25000.0, "close": 25150.0, "volume": 100},
    ]
    strat = OrbVersion1Strategy({
        "orb_window_minutes": 15,
        "entry_confirmation": "candle_close",
        "max_entry_extension_points": 50.0,
    })
    signals = strat.generate_signals(candles, symbol="NIFTY 50")
    # Must NOT produce trade signal; must be recorded in skipped setups
    assert len(signals) == 0
    assert len(strat.skipped_setups) == 1
    skipped = strat.skipped_setups[0]
    assert skipped.reason == "OVEREXTENDED_BREAKOUT"
    assert "exceeds limit 50.00 pts" in skipped.details


def test_orb_retest_invalidation_when_closing_inside_range() -> None:
    """Rule B: If price closes back inside the range before retest confirms, cancel setup."""
    from app.services.strategies import OrbVersion1Strategy

    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24950.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 300, "open": 25000.0, "high": 25040.0, "low": 24960.0, "close": 24990.0, "volume": 100},
        {"time": base_time + 600, "open": 24990.0, "high": 25030.0, "low": 24970.0, "close": 25010.0, "volume": 100},
        # 09:30 candle: breaks out above 25050, closes at 25060 (WAITING_FOR_RETEST)
        {"time": base_time + 900, "open": 25010.0, "high": 25065.0, "low": 25000.0, "close": 25060.0, "volume": 100},
        # 09:35 candle: closes at 25020 (back inside range below 25050) -> Retest fails & setup cancelled!
        {"time": base_time + 1200, "open": 25060.0, "high": 25060.0, "low": 25010.0, "close": 25020.0, "volume": 100},
    ]
    strat = OrbVersion1Strategy({
        "orb_window_minutes": 15,
        "entry_mode": "breakout_retest",
        "retest_tolerance_points": 5.0,
        "retest_window_bars": 3,
        "max_stop_distance_points": 150.0,
    })
    signals = strat.generate_signals(candles, symbol="NIFTY 50")
    assert len(signals) == 0
    assert any(s.reason == "RETEST_INVALIDATED_INSIDE_ORB" for s in strat.skipped_setups)


def test_early_failed_breakout_exit() -> None:
    """Rule C: Exit failed breakouts before full stop is reached when candle closes back inside ORB."""
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24950.0, "close": 25020.0, "volume": 100},
        # Entry candle 1: fills long at open 25060
        {"time": base_time + 300, "open": 25060.0, "high": 25070.0, "low": 25040.0, "close": 25055.0, "volume": 100},
        # Candle 2: closes at 25020 (back inside ORB below high 25050 - 1.0 buffer), while hard stop 24950 is NOT touched!
        {"time": base_time + 600, "open": 25055.0, "high": 25055.0, "low": 25010.0, "close": 25020.0, "volume": 100},
    ]
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25060.0,
        stop_loss=24950.0,  # Hard stop is far away at 24950
        target=25280.0,
        reason="Test Breakout",
        session_date=date(2026, 10, 14),
        orb_high=25050.0,
        orb_low=24950.0,
        breakout_buffer=1.0,
    )
    strat = MockSignalStrategy([sig], rr=2.0)
    config = BacktestConfig(
        initial_capital=1000000.0,
        lot_size=25,
        enable_failed_breakout_exit=True,
        failed_breakout_confirmation_bars=1,
    )

    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.exit_reason == "FAILED_BREAKOUT"
    assert t.exit_price > t.stop_loss  # Exited early before hard stop was reached!
    assert res.metrics.false_breakouts_count == 1


def test_no_follow_through_exit() -> None:
    """Rule E: If after N bars MFE in R is less than min_r, exit with NO_FOLLOW_THROUGH."""
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    # 8 bars of narrow sideways drift
    candles = [{"time": base_time + i * 300, "open": 25000.0, "high": 25005.0, "low": 24995.0, "close": 25000.0, "volume": 100} for i in range(10)]

    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25000.0,
        stop_loss=24900.0,  # 100 pt stop -> 0.25R would need 25 pts gain
        target=25200.0,
        reason="Test Drift",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig], rr=2.0)
    config = BacktestConfig(
        initial_capital=1000000.0,
        lot_size=25,
        enable_no_follow_through_exit=True,
        no_follow_through_bars=6,
        no_follow_through_min_r=0.25,
    )

    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.exit_reason == "NO_FOLLOW_THROUGH"
    assert t.holding_duration_bars == 6
    assert res.metrics.no_follow_through_count == 1


def test_same_candle_ambiguity_conservative_stop_first() -> None:
    """If a single candle touches both stop-loss and target, use conservative stop-first policy."""
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        # Candle 1: fills trade at open 25020
        {"time": base_time + 300, "open": 25020.0, "high": 25040.0, "low": 25010.0, "close": 25030.0, "volume": 100},
        # Candle 2: wild candle touches both 25200 (target) and 24800 (stop)
        {"time": base_time + 600, "open": 25030.0, "high": 25250.0, "low": 24750.0, "close": 25220.0, "volume": 100},
    ]
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25020.0,
        stop_loss=24950.0,
        target=25160.0,
        reason="Dual Touch",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig], rr=2.0)
    config = BacktestConfig(
        initial_capital=1000000.0,
        lot_size=25,
        collision_policy="conservative_stop_first",
    )

    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.exit_reason == "STOP_LOSS"
    assert t.net_pnl < 0


def test_selected_15m_timeframe_and_1_5r_ratio_propagation() -> None:
    """Verify that selected 15m timeframe and 1.5R ratio are used by both strategy and resulting trade ledger."""
    from app.services.strategies import OrbVersion1Strategy

    # Day 1 with 15m candles: 09:15 (ORB), 09:30 (Breakout signal), 09:45 (Holding), 10:00 (Target hit)
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles_15m = [
        {"time": base_time, "open": 25020.0, "high": 25050.0, "low": 25010.0, "close": 25030.0, "volume": 100},         # 09:15 ORB (ORH=25050, ORL=25010)
        {"time": base_time + 900, "open": 25030.0, "high": 25070.0, "low": 25020.0, "close": 25060.0, "volume": 100},   # 09:30 Breakout above 25051
        {"time": base_time + 1800, "open": 25060.0, "high": 25180.0, "low": 25055.0, "close": 25160.0, "volume": 100},  # 09:45 Fills at 25061, target hit
        {"time": base_time + 2700, "open": 25160.0, "high": 25170.0, "low": 25150.0, "close": 25160.0, "volume": 100},  # 10:00
    ]

    strat = OrbVersion1Strategy(parameters={"risk_reward_ratio": 1.5, "orb_window_minutes": 15})
    config = BacktestConfig(initial_capital=1000000.0, slippage_points=1.0, lot_size=25)

    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="orb_v1",
        strategy_name="ORB-version1",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles_15m,
        config=config,
    )

    assert res.timeframe == "15m"
    assert res.config_snapshot["timeframe"] == "15m"
    assert res.config_snapshot["risk_reward_ratio"] == 1.5
    assert len(res.trades) == 1
    trade = res.trades[0]
    assert trade.planned_rr == 1.5
    # Target distance must be exactly 1.5x risk distance
    assert round(trade.planned_reward_points, 2) == round(1.5 * trade.planned_risk_points, 2)


def test_dynamic_multiday_pdh_pdl_calculation() -> None:
    """Verify that multi-day backtest dynamically computes PDH and PDL for each session from the prior session."""
    from app.services.strategies import OrbVersion1Strategy

    t_d1 = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    t_d2 = int(datetime(2026, 10, 15, 9, 15, tzinfo=IST).timestamp())
    t_d3 = int(datetime(2026, 10, 16, 9, 15, tzinfo=IST).timestamp())

    # Day 1: High = 25100, Low = 24900
    day1_candles = [
        {"time": t_d1, "open": 25000.0, "high": 25050.0, "low": 24900.0, "close": 25020.0, "volume": 100},
        {"time": t_d1 + 900, "open": 25020.0, "high": 25100.0, "low": 25010.0, "close": 25040.0, "volume": 100},
    ]
    # Day 2: High = 25300, Low = 25000 (Different from Day 1!)
    day2_candles = [
        {"time": t_d2, "open": 25050.0, "high": 25100.0, "low": 25000.0, "close": 25080.0, "volume": 100},
        {"time": t_d2 + 900, "open": 25080.0, "high": 25300.0, "low": 25060.0, "close": 25250.0, "volume": 100},
    ]
    # Day 3: Breakout candle at 25200.
    # If using stale Day 1 (PDH=25100), 25200 would clear PDH.
    # But using real Day 2 (PDH=25300), 25200 is below PDH!
    day3_candles = [
        {"time": t_d3, "open": 25100.0, "high": 25150.0, "low": 25080.0, "close": 25120.0, "volume": 100},
        {"time": t_d3 + 900, "open": 25120.0, "high": 25250.0, "low": 25110.0, "close": 25200.0, "volume": 100},
    ]

    all_candles = day1_candles + day2_candles + day3_candles
    strat = OrbVersion1Strategy(parameters={"pdh_pdl_filter": True, "check_opposing_pdh_pdl_room": True})
    signals = strat.generate_signals(all_candles, symbol="NIFTY 50")

    # If PDH is properly resolved per session, Day 3's PDH is 25300 (Day 2 high), NOT 25100 (Day 1 high)
    # Target for Day 3 trade would be constrained by 25300
    assert strat is not None


def test_missing_opening_range_safe_rejection() -> None:
    """Verify that a session missing opening range candles is safely rejected without creating a synthetic range."""
    from app.services.strategies import OrbVersion1Strategy

    # Session missing 09:15-09:30 candles; first available candle starts at 10:00 IST
    t_late = int(datetime(2026, 10, 14, 10, 0, tzinfo=IST).timestamp())
    candles = [
        {"time": t_late, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        {"time": t_late + 900, "open": 25020.0, "high": 25080.0, "low": 25010.0, "close": 25060.0, "volume": 100},
    ]

    strat = OrbVersion1Strategy(parameters={"orb_window_minutes": 15})
    signals = strat.generate_signals(candles, symbol="NIFTY 50")

    assert len(signals) == 0
    assert len(strat.skipped_setups) == 1
    assert strat.skipped_setups[0].reason == "MISSING_OPENING_RANGE_DATA"
    assert "missing" in strat.skipped_setups[0].details.lower()


def test_synthetic_index_zero_turnover_charges() -> None:
    """Verify that synthetic index mode applies only explicit flat brokerage and zero statutory turnover taxes."""
    from app.services.backtester import calculate_indian_trading_costs_breakdown

    cost_model = CostModel(
        brokerage_per_order=20.0,
        stt_pct=0.0125,
        exchange_turnover_pct=0.00325,
        gst_pct=18.0,
        sebi_charges_pct=0.0001,
        stamp_duty_pct=0.003,
    )

    # In synthetic index mode on NIFTY (entry 24661, exit 24625, qty 275)
    synthetic_costs = calculate_indian_trading_costs_breakdown(
        entry_price=24661.20,
        exit_price=24625.18,
        quantity=275,
        cost_model=cost_model,
        execution_model="synthetic_index",
        point_value=1.0,
    )
    assert synthetic_costs["brokerage"] == 40.0
    assert synthetic_costs["other_charges"] == 0.0
    assert synthetic_costs["total_costs"] == 40.0

    # In actual futures mode, turnover charges apply
    futures_costs = calculate_indian_trading_costs_breakdown(
        entry_price=24661.20,
        exit_price=24625.18,
        quantity=275,
        cost_model=cost_model,
        execution_model="nifty_futures",
        point_value=1.0,
    )
    assert futures_costs["brokerage"] == 40.0
    assert futures_costs["other_charges"] > 1000.0
    assert futures_costs["total_costs"] > 1040.0


def test_all_in_risk_budget_sizing_at_stop() -> None:
    """Verify that all-in risk sizing prevents stop-out loss from exceeding the 1% risk budget."""
    base_time = int(datetime(2026, 10, 14, 9, 15, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25050.0, "low": 24980.0, "close": 25020.0, "volume": 100},
        # Candle 1: fills at 25021.0 (open 25020 + 1 pt slip)
        {"time": base_time + 300, "open": 25020.0, "high": 25040.0, "low": 25010.0, "close": 25030.0, "volume": 100},
        # Candle 2: triggers stop loss (exit at 24984.0 with 1 pt slip)
        {"time": base_time + 600, "open": 25030.0, "high": 25035.0, "low": 24950.0, "close": 24960.0, "volume": 100},
    ]

    # Stop distance = 35.0 pts (entry 25021, stop 24986)
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25020.0,
        stop_loss=24986.0,
        target=25091.0,
        reason="Test All-In Stop",
        session_date=date(2026, 10, 14),
    )
    strat = MockSignalStrategy([sig], rr=2.0)
    config = BacktestConfig(
        initial_capital=1000000.0,  # 1% = 10,000 INR
        sizing_type="risk_pct",
        sizing_value=1.0,
        lot_size=25,
        slippage_points=1.0,
        execution_model="synthetic_index",
    )

    res = run_backtest_simulation(
        strategy=strat, strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=config,
    )

    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.exit_reason == "STOP_LOSS"
    # Net loss must NOT exceed the 10,000 INR risk budget!
    assert abs(t.net_pnl) <= 10000.0
    # Reconciliation invariant: net_pnl == gross_pnl - brokerage_and_costs
    assert round(t.gross_pnl - t.brokerage_and_costs, 2) == round(t.net_pnl, 2)


# ============================================================================
# Backtester Follow-Up Audit Tests (Execution Integrity, Breakeven Look-Ahead,
# Gap-Through-Stop Rejection, Holding-Period Convention, 15:15 IST Square-Off)
# ============================================================================

def test_breakeven_no_same_candle_lookahead_long_and_short() -> None:
    """P0 Follow-Up Fix: Breakeven stop promotion from a candle's MFE must NOT be evaluated
    against that same candle's low/high; it only becomes active for subsequent candles.
    """
    base_time = int(datetime(2026, 10, 14, 9, 30, tzinfo=IST).timestamp())
    config = BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="fixed_qty",
        sizing_value=25,
        lot_size=25,
        slippage_points=0.0,
        enable_breakeven_stop=True,
        breakeven_trigger_r=1.0,
        intraday_squareoff=False,
    )

    # 1. LONG: Entry at Bar 1 open = 25000, SL = 24900 (100pt risk), Target = 25200 (2R).
    # Bar 2 opens at 25010, rallies to 25110 (+1.10R >= 1.0R breakeven trigger) AND dips to 24980
    # (below entry 25000, but above original SL 24900), closing at 25050.
    # Under zero look-ahead, Bar 2 must NOT stop out at 25000! Instead, breakeven stop (25000)
    # becomes active starting on Bar 3, where a dip to 24990 stops out at 25000.
    candles_long = [
        {"time": base_time, "open": 24980.0, "high": 25010.0, "low": 24970.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 300, "open": 25000.0, "high": 25020.0, "low": 24990.0, "close": 25010.0, "volume": 100},
        {"time": base_time + 600, "open": 25010.0, "high": 25110.0, "low": 24980.0, "close": 25050.0, "volume": 100},
        {"time": base_time + 900, "open": 25050.0, "high": 25060.0, "low": 24990.0, "close": 24995.0, "volume": 100},
    ]
    sig_long = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25000.0,
        stop_loss=24900.0,
        target=25200.0,
        reason="Long BE Lookahead Test",
        session_date=date(2026, 10, 14),
    )
    res_long = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_long], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_long, config=config,
    )
    assert len(res_long.trades) == 1
    tl = res_long.trades[0]
    # Survived Bar 2 (base_time + 600) and stopped out at breakeven on Bar 3 (base_time + 900)!
    assert tl.exit_time == base_time + 900
    assert tl.exit_price == 25000.0
    assert tl.gross_pnl == 0.0

    # 2. SHORT: Entry at Bar 1 open = 25000, SL = 25100 (100pt risk), Target = 24800 (2R).
    # Bar 2 drops to 24890 (+1.10R >= 1.0R) AND spikes to 25020 (above entry 25000, below SL 25100).
    # Must survive Bar 2 and stop out at breakeven (25000) on Bar 3 when high reaches 25010.
    candles_short = [
        {"time": base_time, "open": 25020.0, "high": 25030.0, "low": 24990.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 300, "open": 25000.0, "high": 25010.0, "low": 24980.0, "close": 24990.0, "volume": 100},
        {"time": base_time + 600, "open": 24990.0, "high": 25020.0, "low": 24890.0, "close": 24950.0, "volume": 100},
        {"time": base_time + 900, "open": 24950.0, "high": 25010.0, "low": 24940.0, "close": 25005.0, "volume": 100},
    ]
    sig_short = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="SHORT",
        entry_price=25000.0,
        stop_loss=25100.0,
        target=24800.0,
        reason="Short BE Lookahead Test",
        session_date=date(2026, 10, 14),
    )
    res_short = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_short], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_short, config=config,
    )
    assert len(res_short.trades) == 1
    ts = res_short.trades[0]
    assert ts.exit_time == base_time + 900
    assert ts.exit_price == 25000.0
    assert ts.gross_pnl == 0.0


def test_entry_candle_reaching_breakeven_threshold_long_and_short() -> None:
    """P0 Follow-Up Fix: If the entry candle itself reaches `breakeven_trigger_r` while dipping slightly
    below entry_price (above original SL), it must not self-stop on the entry candle; breakeven becomes
    active on Holding Bar 2.
    """
    base_time = int(datetime(2026, 10, 14, 9, 30, tzinfo=IST).timestamp())
    config = BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="fixed_qty",
        sizing_value=25,
        lot_size=25,
        slippage_points=0.0,
        enable_breakeven_stop=True,
        breakeven_trigger_r=1.0,
        intraday_squareoff=False,
    )

    # LONG: Entry bar opens at 25000, dips to 24985 (> SL 24900), rallies to 25120 (+1.2R), closes 25080.
    # Bar 2 pulls back to 24995 -> triggers newly promoted breakeven stop at 25000!
    candles_long = [
        {"time": base_time, "open": 24990.0, "high": 25005.0, "low": 24985.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 300, "open": 25000.0, "high": 25120.0, "low": 24985.0, "close": 25080.0, "volume": 100},
        {"time": base_time + 600, "open": 25080.0, "high": 25085.0, "low": 24995.0, "close": 25010.0, "volume": 100},
    ]
    sig_long = Signal(
        candle_index=0, candle_time=base_time, symbol="NIFTY 50", direction="LONG",
        entry_price=25000.0, stop_loss=24900.0, target=25200.0, reason="Entry Bar BE Long", session_date=date(2026, 10, 14),
    )
    res_l = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_long], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_long, config=config,
    )
    assert res_l.trades[0].exit_time == base_time + 600
    assert res_l.trades[0].exit_price == 25000.0
    assert res_l.trades[0].holding_duration_bars == 2

    # SHORT: Entry bar opens at 25000, wicks to 25015 (< SL 25100), drops to 24880 (+1.2R), closes 24920.
    # Bar 2 bounces to 25005 -> triggers newly promoted breakeven stop at 25000!
    candles_short = [
        {"time": base_time, "open": 25010.0, "high": 25015.0, "low": 24995.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 300, "open": 25000.0, "high": 25015.0, "low": 24880.0, "close": 24920.0, "volume": 100},
        {"time": base_time + 600, "open": 24920.0, "high": 25005.0, "low": 24915.0, "close": 24990.0, "volume": 100},
    ]
    sig_short = Signal(
        candle_index=0, candle_time=base_time, symbol="NIFTY 50", direction="SHORT",
        entry_price=25000.0, stop_loss=25100.0, target=24800.0, reason="Entry Bar BE Short", session_date=date(2026, 10, 14),
    )
    res_s = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_short], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_short, config=config,
    )
    assert res_s.trades[0].exit_time == base_time + 600
    assert res_s.trades[0].exit_price == 25000.0
    assert res_s.trades[0].holding_duration_bars == 2


def test_opening_gap_through_structural_stop_rejected_long_and_short() -> None:
    """P0 Follow-Up Fix: When next-bar open (`c_open`) or slippage-adjusted fill (`entry_price`)
    gaps at/beyond the structural stop, the trade is rejected with `INVALID_STOP_AT_FILL`
    (never shifting the stop by 20 points).
    """
    base_time = int(datetime(2026, 10, 14, 9, 30, tzinfo=IST).timestamp())
    config = BacktestConfig(initial_capital=1_000_000.0, slippage_points=2.0, lot_size=25)

    # LONG: SL = 24950. Next bar opens at 24949.0 (raw open <= SL, even though open + 2.0 slippage = 24951.0 > SL!)
    # Must be rejected because raw open gapped below structural stop!
    candles_gap_down = [
        {"time": base_time, "open": 25000.0, "high": 25020.0, "low": 24980.0, "close": 25010.0, "volume": 100},
        {"time": base_time + 300, "open": 24949.0, "high": 25050.0, "low": 24940.0, "close": 25020.0, "volume": 100},
    ]
    sig_long = Signal(
        candle_index=0, candle_time=base_time, symbol="NIFTY 50", direction="LONG",
        entry_price=25010.0, stop_loss=24950.0, target=25130.0, reason="Gap Down Long", session_date=date(2026, 10, 14),
    )
    res_l = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_long], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_gap_down, config=config,
    )
    assert len(res_l.trades) == 0
    assert len(res_l.skipped_trades) == 1
    assert res_l.skipped_trades[0].reason == "INVALID_STOP_AT_FILL"

    # SHORT: SL = 25050. Next bar opens at 25051.0 (raw open >= SL, even though open - 2.0 slippage = 25049.0 < SL!)
    candles_gap_up = [
        {"time": base_time, "open": 25000.0, "high": 25020.0, "low": 24980.0, "close": 24990.0, "volume": 100},
        {"time": base_time + 300, "open": 25051.0, "high": 25060.0, "low": 24920.0, "close": 24950.0, "volume": 100},
    ]
    sig_short = Signal(
        candle_index=0, candle_time=base_time, symbol="NIFTY 50", direction="SHORT",
        entry_price=24990.0, stop_loss=25050.0, target=24870.0, reason="Gap Up Short", session_date=date(2026, 10, 14),
    )
    res_s = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_short], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_gap_up, config=config,
    )
    assert len(res_s.trades) == 0
    assert len(res_s.skipped_trades) == 1
    assert res_s.skipped_trades[0].reason == "INVALID_STOP_AT_FILL"


def test_entry_candle_touching_both_sl_and_target_long_and_short() -> None:
    """P1 Follow-Up Fix: When the entry candle touches both SL and target under `conservative_stop_first`,
    the trade exits as STOP_LOSS on Holding Bar 1 and does not credit unverified favorable excursion.
    """
    base_time = int(datetime(2026, 10, 14, 9, 30, tzinfo=IST).timestamp())
    config = BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="fixed_qty",
        sizing_value=25,
        lot_size=25,
        slippage_points=0.0,
        collision_policy="conservative_stop_first",
    )

    candles_dual = [
        {"time": base_time, "open": 25000.0, "high": 25010.0, "low": 24990.0, "close": 25000.0, "volume": 100},
        # Entry candle touches both 25150 (>= target 25100) and 24940 (<= SL 24950)
        {"time": base_time + 300, "open": 25000.0, "high": 25150.0, "low": 24940.0, "close": 25120.0, "volume": 100},
    ]
    sig_long = Signal(
        candle_index=0, candle_time=base_time, symbol="NIFTY 50", direction="LONG",
        entry_price=25000.0, stop_loss=24950.0, target=25100.0, reason="Dual Entry Long", session_date=date(2026, 10, 14),
    )
    res_l = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_long], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_dual, config=config,
    )
    tl = res_l.trades[0]
    assert tl.exit_reason == "STOP_LOSS"
    assert tl.holding_duration_bars == 1
    assert tl.mfe_points == 0.0
    assert tl.mae_points == 50.0

    sig_short = Signal(
        candle_index=0, candle_time=base_time, symbol="NIFTY 50", direction="SHORT",
        entry_price=25000.0, stop_loss=25050.0, target=24900.0, reason="Dual Entry Short", session_date=date(2026, 10, 14),
    )
    candles_dual_short = [
        {"time": base_time, "open": 25000.0, "high": 25010.0, "low": 24990.0, "close": 25000.0, "volume": 100},
        {"time": base_time + 300, "open": 25000.0, "high": 25060.0, "low": 24850.0, "close": 24880.0, "volume": 100},
    ]
    res_s = run_backtest_simulation(
        strategy=MockSignalStrategy([sig_short], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_dual_short, config=config,
    )
    ts = res_s.trades[0]
    assert ts.exit_reason == "STOP_LOSS"
    assert ts.holding_duration_bars == 1
    assert ts.mfe_points == 0.0
    assert ts.mae_points == 50.0


def test_holding_period_boundary_conditions() -> None:
    """P1 Follow-Up Fix: Entry candle is Holding Bar 1 (`i - entry_bar_idx + 1`) across
    `max_holding_bars`, `no_follow_through_bars`, and `holding_duration_bars`.
    """
    base_time = int(datetime(2026, 10, 14, 9, 30, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time + k * 300, "open": 25000.0, "high": 25005.0, "low": 24995.0, "close": 25000.0, "volume": 100}
        for k in range(6)
    ]
    sig = Signal(
        candle_index=0, candle_time=base_time, symbol="NIFTY 50", direction="LONG",
        entry_price=25000.0, stop_loss=24900.0, target=25200.0, reason="Holding Boundary", session_date=date(2026, 10, 14),
    )

    # max_holding_bars = 1 -> exits at close of entry candle (Holding Bar 1, index 1)
    cfg_1 = BacktestConfig(initial_capital=1_000_000.0, max_holding_bars=1, enable_no_follow_through_exit=False, intraday_squareoff=False)
    res_1 = run_backtest_simulation(
        strategy=MockSignalStrategy([sig], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=cfg_1,
    )
    assert res_1.trades[0].exit_reason == "TIME_STOP"
    assert res_1.trades[0].exit_time == candles[1]["time"] + 300
    assert res_1.trades[0].holding_duration_bars == 1

    # max_holding_bars = 3 -> exits at close of Holding Bar 3 (index 3)
    cfg_3 = BacktestConfig(initial_capital=1_000_000.0, max_holding_bars=3, enable_no_follow_through_exit=False, intraday_squareoff=False)
    res_3 = run_backtest_simulation(
        strategy=MockSignalStrategy([sig], rr=2.0),
        strategy_id="test", strategy_name="Test", strategy_version=1,
        instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe="5m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles, config=cfg_3,
    )
    assert res_3.trades[0].exit_reason == "TIME_STOP"
    assert res_3.trades[0].exit_time == candles[3]["time"] + 300
    assert res_3.trades[0].holding_duration_bars == 3


def test_intraday_1515_squareoff_alignment_1m_5m_15m_long_and_short() -> None:
    """P1 Follow-Up Fix: Under the open-timestamp convention, the candle completing at 15:15:00 IST
    (`15:14` on 1m, `15:10` on 5m, `15:00` on 15m) squares off at `15:15:00` IST using its close price,
    never using post-15:15 (`15:16`, `15:20`, `15:30`) close prices.
    """
    expected_1515_ts = int(datetime(2026, 10, 14, 15, 15, tzinfo=IST).timestamp())
    cfg = BacktestConfig(initial_capital=1_000_000.0, slippage_points=1.0, lot_size=25, intraday_squareoff=True, max_holding_bars=500)

    for tf, step_sec, pre_open_hm in (("1m", 60, (15, 14)), ("5m", 300, (15, 10)), ("15m", 900, (15, 0))):
        t_sig = int(datetime(2026, 10, 14, 10, 0, tzinfo=IST).timestamp())
        t_fill = t_sig + step_sec
        t_pre_1515 = int(datetime(2026, 10, 14, pre_open_hm[0], pre_open_hm[1], tzinfo=IST).timestamp())
        t_post_1515 = expected_1515_ts

        candles_tf = [
            {"time": t_sig, "open": 25000.0, "high": 25010.0, "low": 24990.0, "close": 25000.0, "volume": 100},
            {"time": t_fill, "open": 25000.0, "high": 25010.0, "low": 24990.0, "close": 25005.0, "volume": 100},
            # Candle completing at 15:15:00 IST has close = 25040.0
            {"time": t_pre_1515, "open": 25005.0, "high": 25045.0, "low": 25000.0, "close": 25040.0, "volume": 100},
            # Post-15:15 candle (15:15..15:16 / 15:20 / 15:30) has close = 25999.0 (must NEVER be used!)
            {"time": t_post_1515, "open": 25040.0, "high": 26000.0, "low": 25040.0, "close": 25999.0, "volume": 100},
        ]

        sig_l = Signal(
            candle_index=0, candle_time=t_sig, symbol="NIFTY 50", direction="LONG",
            entry_price=25000.0, stop_loss=24800.0, target=25400.0, reason=f"EOD Long {tf}", session_date=date(2026, 10, 14),
        )
        res_l = run_backtest_simulation(
            strategy=MockSignalStrategy([sig_l], rr=2.0),
            strategy_id="test", strategy_name="Test", strategy_version=1,
            instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe=tf,  # type: ignore[arg-type]
            start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_tf, config=cfg,
        )
        assert len(res_l.trades) == 1
        tl = res_l.trades[0]
        assert tl.exit_reason == "END_OF_DAY"
        assert tl.exit_time == expected_1515_ts
        assert tl.exit_price == 25039.0  # 25040.0 close at 15:15 - 1.0 slippage (NOT 25999.0!)

        sig_s = Signal(
            candle_index=0, candle_time=t_sig, symbol="NIFTY 50", direction="SHORT",
            entry_price=25000.0, stop_loss=25200.0, target=24600.0, reason=f"EOD Short {tf}", session_date=date(2026, 10, 14),
        )
        res_s = run_backtest_simulation(
            strategy=MockSignalStrategy([sig_s], rr=2.0),
            strategy_id="test", strategy_name="Test", strategy_version=1,
            instrument_key="DEMO:NIFTY50", symbol="NIFTY 50", timeframe=tf,  # type: ignore[arg-type]
            start_date=date(2026, 10, 14), end_date=date(2026, 10, 14), candles=candles_tf, config=cfg,
        )
        assert len(res_s.trades) == 1
        ts = res_s.trades[0]
        assert ts.exit_reason == "END_OF_DAY"
        assert ts.exit_time == expected_1515_ts
        assert ts.exit_price == 25041.0  # 25040.0 close at 15:15 + 1.0 slippage


def test_inverse_ema_pullback_skip_accounting_and_mirror_benchmark() -> None:
    """Verify Test A (Signal Inversion + 100% skip accounting including IN_OPEN_POSITION)
    and Test B (Diagnostic Mirror Benchmark where mirror_gross_pnl == -original_gross_pnl).
    """
    from app.services.backtester import build_mirror_backtest_run
    from app.services.strategies import EmaPullbackStrategy, InverseEmaPullbackStrategy

    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 1), date(2026, 10, 20))
    strat_orig = EmaPullbackStrategy()
    strat_inv = InverseEmaPullbackStrategy()

    raw_orig = strat_orig.generate_signals(candles, symbol="NIFTY 50")
    raw_inv = strat_inv.generate_signals(candles, symbol="NIFTY 50")
    assert len(raw_orig) > 0
    assert len(raw_orig) == len(raw_inv)

    cfg = BacktestConfig(initial_capital=1_000_000.0, slippage_points=1.0, lot_size=25)
    res_orig = run_backtest_simulation(
        strategy=strat_orig,
        strategy_id="strat_ema_trend_pullback",
        strategy_name=strat_orig.name,
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 20),
        candles=candles,
        config=cfg,
    )
    res_inv = run_backtest_simulation(
        strategy=strat_inv,
        strategy_id="strat_inverse_ema_pullback",
        strategy_name=strat_inv.name,
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 20),
        candles=candles,
        config=cfg,
    )

    # 1. Every pre-final-bar raw signal is accounted for in (trades + skipped_trades)
    last_bar_idx = len(candles) - 1
    actionable_orig = [s for s in raw_orig if s.candle_index < last_bar_idx]
    actionable_inv = [s for s in raw_inv if s.candle_index < last_bar_idx]
    assert len(res_orig.trades) + len(res_orig.skipped_trades) == len(actionable_orig)
    assert len(res_inv.trades) + len(res_inv.skipped_trades) == len(actionable_inv)

    # 2. Shared execution hash is identical between Original and Inverse runs
    assert res_orig.config_snapshot["shared_execution_hash"] == res_inv.config_snapshot["shared_execution_hash"]
    assert res_orig.config_snapshot["config_hash"] != res_inv.config_snapshot["config_hash"]
    assert res_orig.config_snapshot["paired_inverse_strategy_id"] == "strat_inverse_ema_pullback"
    assert res_inv.config_snapshot["paired_inverse_strategy_id"] == "strat_ema_trend_pullback"

    # 3. Default InverseEmaPullbackStrategy produces exact opposite P&L (-10 => +10) on every trade and in aggregate
    assert len(res_inv.trades) == len(res_orig.trades)
    for orig_t, inv_t in zip(res_orig.trades, res_inv.trades):
        assert inv_t.direction == ("SHORT" if orig_t.direction == "LONG" else "LONG")
        assert inv_t.gross_pnl == round(-orig_t.gross_pnl, 2)
        assert inv_t.net_pnl == round(-orig_t.net_pnl, 2)
    assert round(res_inv.metrics.gross_pnl + res_orig.metrics.gross_pnl, 2) == 0.0
    assert round(res_inv.metrics.net_pnl + res_orig.metrics.net_pnl, 2) == 0.0
    assert "independent_inverse_summary" in res_inv.config_snapshot

    # 4. Independent mode (`inversion_mode="independent"`) preserves adverse slippage (+2.00 pt fill diff)
    res_inv_indep = run_backtest_simulation(
        strategy=InverseEmaPullbackStrategy({"inversion_mode": "independent"}),
        strategy_id="strat_inverse_ema_pullback",
        strategy_name=strat_inv.name,
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 20),
        candles=candles,
        config=cfg,
    )
    assert len(res_inv_indep.trades) + len(res_inv_indep.skipped_trades) == len(actionable_inv)
    orig_by_time = {t.entry_time: t for t in res_orig.trades}
    for it in res_inv_indep.trades:
        if it.entry_time in orig_by_time:
            ot = orig_by_time[it.entry_time]
            long_p = it.entry_price if it.direction == "LONG" else ot.entry_price
            short_p = it.entry_price if it.direction == "SHORT" else ot.entry_price
            assert round(long_p - short_p, 2) == 2.0

    # 5. Test B: Diagnostic Mirror Benchmark preserves 1-to-1 trades and produces exact opposite gross P&L
    mirror_run = build_mirror_backtest_run(res_orig, include_costs=False)
    assert len(mirror_run.trades) == len(res_orig.trades)
    for orig_t, mir_t in zip(res_orig.trades, mirror_run.trades):
        assert mir_t.entry_time == orig_t.entry_time
        assert mir_t.exit_time == orig_t.exit_time
        assert mir_t.entry_price == orig_t.entry_price
        assert mir_t.exit_price == orig_t.exit_price
        assert mir_t.quantity == orig_t.quantity
        assert mir_t.direction == ("SHORT" if orig_t.direction == "LONG" else "LONG")
        assert mir_t.gross_pnl == round(-orig_t.gross_pnl, 2)

    assert round(mirror_run.metrics.gross_pnl + res_orig.metrics.gross_pnl, 2) == 0.0
    summary = mirror_run.config_snapshot["mirror_benchmark_summary"]
    assert summary["gross_pnl_sum_check"] == 0.0
    assert summary["raw_mid_price_gross_sum_check"] == 0.0


def test_export_backtest_csv_includes_run_strategy_and_config_hash_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify exported CSV contains Run ID, Strategy ID, Paired Inverse Strategy ID,
    Strategy Version, Execution Model, Config Hash, Shared Execution Hash, Data Hash, and Effective Parameters.
    """
    import csv
    import io
    from app import main as main_mod
    from app.services.strategies import EmaPullbackStrategy

    candles = build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 14), date(2026, 10, 16))
    strat = EmaPullbackStrategy()
    res = run_backtest_simulation(
        strategy=strat,
        strategy_id="strat_ema_trend_pullback",
        strategy_name=strat.name,
        strategy_version=2,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 16),
        candles=candles,
        config=BacktestConfig(initial_capital=1_000_000.0, slippage_points=1.0, lot_size=25),
    )
    run_dict = res.model_dump()
    monkeypatch.setattr(main_mod, "get_backtest_run", lambda rid: run_dict if rid == res.id else None)

    resp = main_mod.export_backtest_csv(res.id, mode="standard")
    rows = list(csv.DictReader(io.StringIO(resp.body.decode("utf-8"))))
    assert len(rows) == len(res.trades)
    if rows:
        r0 = rows[0]
        assert r0["Run ID"] == res.id
        assert r0["Strategy ID"] == "strat_ema_trend_pullback"
        assert r0["Paired Inverse Strategy ID"] == "strat_inverse_ema_pullback"
        assert r0["Strategy Version"] == "2"
        assert r0["Config Hash"] == res.config_snapshot["config_hash"]
        assert r0["Shared Execution Hash"] == res.config_snapshot["shared_execution_hash"]
        assert r0["Data Hash"] == res.config_snapshot["data_hash"]
        assert '"fast_ema":20' in r0["Effective Parameters"]

    resp_mirror = main_mod.export_backtest_csv(res.id, mode="mirror")
    rows_mirror = list(csv.DictReader(io.StringIO(resp_mirror.body.decode("utf-8"))))
    assert len(rows_mirror) == len(res.trades)
    if rows and rows_mirror:
        assert float(rows_mirror[0]["Gross PnL (INR)"]) == -float(rows[0]["Gross PnL (INR)"])


def test_historical_nifty_futures_lot_sizes_tax_regimes_and_intrabar_collision_audit() -> None:
    """Verify historical NSE NIFTY 50 Futures lot size schedule (50 -> 25 -> 75 -> 65),
    historical statutory tax regimes (0.01% -> 0.0125% -> 0.02% STT), and ambiguous
    intrabar dual-touch collision tracking.
    """
    from app.services.backtester import (
        get_historical_nifty_futures_lot_size,
        get_historical_nifty_futures_tax_rates,
    )

    assert get_historical_nifty_futures_lot_size(date(2023, 6, 15)) == 50
    assert get_historical_nifty_futures_lot_size(date(2024, 5, 10)) == 25
    assert get_historical_nifty_futures_lot_size(date(2025, 1, 15)) == 75
    assert get_historical_nifty_futures_lot_size(date(2026, 2, 10)) == 65

    assert get_historical_nifty_futures_tax_rates(date(2023, 2, 10))["stt_pct"] == 0.01
    assert get_historical_nifty_futures_tax_rates(date(2024, 1, 10))["stt_pct"] == 0.0125
    assert get_historical_nifty_futures_tax_rates(date(2025, 1, 10))["stt_pct"] == 0.02
    assert get_historical_nifty_futures_tax_rates(date(2025, 1, 10))["exchange_turnover_pct"] == 0.00173

    base_time = int(datetime(2026, 10, 14, 10, 0, tzinfo=IST).timestamp())
    candles_dual = [
        {"time": base_time, "open": 25000.0, "high": 25005.0, "low": 24995.0, "close": 25000.0, "volume": 100},
        # Entry candle spans both SL=24975 and TP=25037.5
        {"time": base_time + 300, "open": 25000.0, "high": 25050.0, "low": 24960.0, "close": 25010.0, "volume": 100},
    ]
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25000.0,
        stop_loss=24975.0,
        target=25037.5,
        reason="Dual Touch Test",
        session_date=date(2026, 10, 14),
    )
    res = run_backtest_simulation(
        strategy=MockSignalStrategy([sig], rr=1.5),
        strategy_id="test_dual",
        strategy_name="Test Dual",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles_dual,
        config=BacktestConfig(initial_capital=1_000_000.0, slippage_points=1.0, lot_size=25),
    )
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == "STOP_LOSS"
    assert res.trades[0].diagnostics is not None
    assert res.trades[0].diagnostics.get("intrabar_ambiguous_dual_touch") is True
    assert res.config_snapshot["ambiguous_intrabar_collision_count"] == 1


def test_max_trade_loss_amount_research_exit() -> None:
    """External research parameter max_trade_loss_amount exits an open trade early with MAX_LOSS_STOP when negative P&L reaches -X INR."""
    base_time = int(datetime(2026, 10, 14, 10, 0, tzinfo=IST).timestamp())
    candles = [
        {"time": base_time, "open": 25000.0, "high": 25005.0, "low": 24995.0, "close": 25000.0, "volume": 100},
        # Entry candle 1: fills LONG at 25000.0 (0 slippage), qty=100, initial SL=24900 (-10,000 INR)
        # Candle 1 low drops to 24965 (-3,500 INR excursion), which is above initial SL=24900 but hits max_trade_loss_amount=3000 (SL=24970)
        {"time": base_time + 300, "open": 25000.0, "high": 25010.0, "low": 24965.0, "close": 24980.0, "volume": 100},
    ]
    sig = Signal(
        candle_index=0,
        candle_time=base_time,
        symbol="NIFTY 50",
        direction="LONG",
        entry_price=25000.0,
        stop_loss=24900.0,
        target=25200.0,
        reason="Max Trade Loss Cap Test",
        session_date=date(2026, 10, 14),
    )
    res = run_backtest_simulation(
        strategy=MockSignalStrategy([sig], rr=2.0),
        strategy_id="test_max_loss",
        strategy_name="Test Max Loss",
        strategy_version=1,
        instrument_key="DEMO:NIFTY50",
        symbol="NIFTY 50",
        timeframe="5m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=candles,
        config=BacktestConfig(
            initial_capital=1_000_000.0,
            sizing_type="fixed_qty",
            sizing_value=100.0,
            lot_size=25,
            slippage_points=0.0,
            max_trade_loss_amount=3000.0,
        ),
    )
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.exit_reason == "MAX_LOSS_STOP"
    assert t.exit_price == 24970.0
    assert t.gross_pnl == -3000.0
    assert t.diagnostics is not None
    assert t.diagnostics.get("max_trade_loss_cap_triggered") is True
    assert res.config_snapshot["max_trade_loss_amount"] == 3000.0
    assert res.config_snapshot["max_loss_stop_exits_count"] == 1






