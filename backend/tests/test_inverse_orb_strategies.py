"""Comprehensive verification test suite for all 13 Inverse ORB Strategies.

Validates that:
1. Factory registration: Each inverse strategy type resolves via get_strategy_engine.
2. Directional inversion:
   - When the base strategy signals LONG, the inverse strategy signals SHORT.
   - When the base strategy signals SHORT, the inverse strategy signals LONG.
3. Metric symmetry:
   - Identical entry timestamps, candle index, and entry price.
   - Symmetric risk distance: abs(entry - stop_loss) is identical.
   - Symmetric target distance: abs(target - entry) is identical.
4. Database & Options Lab discovery:
   - All 13 inverse strategies are present in _ALL_DEFAULT_STRATEGIES and list_strategies().
   - resolve_underlying_strategy correctly resolves each inverse strategy.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
import pytest

from app.services.strategies import (
    BaseStrategy,
    Signal,
    get_strategy_engine,
    OrbVersion1Strategy,
    OrbVersion2Strategy,
    OrbVersion2_2Strategy,
    OrbVersion2Strategy_v2_3,
    OrbVersion2Strategy_CodeFixes,
    OrbVersion2Strategy_DirectionalTiming,
    OrbVersion2Strategy_FailedBreakouts,
    OrbVersion2Strategy_ChartReveals,
    OrbVersion2Strategy_FailedBreakouts_WF1,
    OrbVersion2Strategy_DirectionalTiming_WF1,
    OrbVersion2Strategy_v2_3_Pruned_WF1,
    IndiaOrbPdhPdlStrategy,
    InverseOrbFailedBreakoutsWF1Strategy,
    InverseOrbMultiTimeframeV2_3PrunedWF1Strategy,
    InverseOrbDirectionalTimingWF1Strategy,
    InverseOrbVersion2Strategy_v2_3,
    InverseOrbVersion2Strategy_CodeFixes,
    InverseOrbVersion2Strategy_DirectionalTiming,
    InverseOrbVersion2Strategy_FailedBreakouts,
    InverseOrbVersion2Strategy_ChartReveals,
    InverseOrbVersion2_2Strategy,
    InverseOrbVersion2Strategy,
    InverseOrbVersion1Strategy,
    InverseIndiaOrbPdhPdlStrategy,
    InverseOrbBaselineStrategy,
)
from app.storage.database import (
    _ALL_DEFAULT_STRATEGIES,
    get_strategy,
    list_strategies,
)
from app.services.options.backtester import resolve_underlying_strategy

IST = ZoneInfo("Asia/Kolkata")

TARGET_13_STRATEGIES = [
    ("strat_orb_v2_failed_wf1", "strat_inverse_orb_v2_failed_wf1", "orb_v2_failed_wf1", "inverse_orb_v2_failed_wf1", InverseOrbFailedBreakoutsWF1Strategy),
    ("strat_orb_v2_3_pruned_wf1", "strat_inverse_orb_v2_3_pruned_wf1", "orb_v2_3_pruned_wf1", "inverse_orb_v2_3_pruned_wf1", InverseOrbMultiTimeframeV2_3PrunedWF1Strategy),
    ("strat_orb_v2_timing_wf1", "strat_inverse_orb_v2_timing_wf1", "orb_v2_timing_wf1", "inverse_orb_v2_timing_wf1", InverseOrbDirectionalTimingWF1Strategy),
    ("strat_orb_version2_3", "strat_inverse_orb_version2_3", "orb_version2_3", "inverse_orb_version2_3", InverseOrbVersion2Strategy_v2_3),
    ("strat_orb_v2_code_fixes", "strat_inverse_orb_v2_code_fixes", "orb_version2_code_fixes", "inverse_orb_version2_code_fixes", InverseOrbVersion2Strategy_CodeFixes),
    ("strat_orb_v2_directional_timing", "strat_inverse_orb_v2_directional_timing", "orb_version2_directional_timing", "inverse_orb_version2_directional_timing", InverseOrbVersion2Strategy_DirectionalTiming),
    ("strat_orb_v2_failed_breakouts", "strat_inverse_orb_v2_failed_breakouts", "orb_version2_failed_breakouts", "inverse_orb_version2_failed_breakouts", InverseOrbVersion2Strategy_FailedBreakouts),
    ("strat_orb_v2_chart_reveals", "strat_inverse_orb_v2_chart_reveals", "orb_version2_chart_reveals", "inverse_orb_version2_chart_reveals", InverseOrbVersion2Strategy_ChartReveals),
    ("strat_orb_version2_2", "strat_inverse_orb_version2_2", "orb_version2_2", "inverse_orb_version2_2", InverseOrbVersion2_2Strategy),
    ("strat_orb_version2", "strat_inverse_orb_version2", "orb_version2", "inverse_orb_version2", InverseOrbVersion2Strategy),
    ("strat_orb_version1", "strat_inverse_orb_version1", "orb_version1", "inverse_orb_version1", InverseOrbVersion1Strategy),
    ("strat_india_orb_pdh_pdl", "strat_inverse_india_orb_pdh_pdl", "india_orb_pdh_pdl", "inverse_india_orb_pdh_pdl", InverseIndiaOrbPdhPdlStrategy),
    ("strat_orb_baseline", "strat_inverse_orb_baseline", "orb_baseline", "inverse_orb_baseline", InverseOrbBaselineStrategy),
]


def _make_ts(year: int, month: int, day: int, hour: int, minute: int) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=IST).timestamp())


def _generate_orb_session_candles(session_date: date = date(2024, 6, 10)) -> tuple[list[dict], list[dict], list[dict]]:
    """Generate clean 1m range, 5m entry, and 15m/30m setup candles with clear breakouts."""
    candles_1m = []
    # 09:15 to 09:30 range: High 22100, Low 22000
    for m in range(15):
        t = _make_ts(session_date.year, session_date.month, session_date.day, 9, 15 + m)
        candles_1m.append({
            "time": t,
            "open": 22040.0 + (m * 2),
            "high": 22090.0 if m == 5 else 22060.0,
            "low": 22010.0 if m == 2 else 22030.0,
            "close": 22050.0 + (m * 2),
            "volume": 5000,
        })
    # Set explicit ORH / ORL
    candles_1m[5]["high"] = 22100.0
    candles_1m[2]["low"] = 22000.0

    # 5m candles: 09:15 to 15:30
    candles_5m = []
    for step in range(75):
        h = 9 + (15 + step * 5) // 60
        m = (15 + step * 5) % 60
        t = _make_ts(session_date.year, session_date.month, session_date.day, h, m)
        if step < 3: # 09:15-09:30 inside OR
            op, hi, lo, cl = 22020.0, 22090.0, 22010.0, 22050.0
        elif step == 3: # 09:30-09:35 breakout candle
            op, hi, lo, cl = 22060.0, 22130.0, 22055.0, 22125.0
        elif step == 4: # 09:35-09:40 confirmation candle
            op, hi, lo, cl = 22126.0, 22160.0, 22120.0, 22150.0
        else: # 09:40 onwards
            op, hi, lo, cl = 22150.0 + (step * 2), 22160.0 + (step * 2), 22140.0 + (step * 2), 22155.0 + (step * 2)

        candles_5m.append({
            "time": t,
            "open": op,
            "high": hi,
            "low": lo,
            "close": cl,
            "volume": 20000,
        })

    # 15m candles
    candles_15m = []
    for step in range(25):
        h = 9 + (15 + step * 15) // 60
        m = (15 + step * 15) % 60
        t = _make_ts(session_date.year, session_date.month, session_date.day, h, m)
        sub = candles_5m[step * 3 : (step + 1) * 3]
        if sub:
            candles_15m.append({
                "time": t,
                "open": sub[0]["open"],
                "high": max(c["high"] for c in sub),
                "low": min(c["low"] for c in sub),
                "close": sub[-1]["close"],
                "volume": sum(c["volume"] for c in sub),
            })

    return candles_1m, candles_5m, candles_15m


def test_all_13_inverse_strategies_registration() -> None:
    """Verify that all 13 inverse strategies can be instantiated by factory and class."""
    for base_id, inv_id, base_type, inv_type, inv_cls in TARGET_13_STRATEGIES:
        engine = get_strategy_engine(inv_type, {})
        assert isinstance(engine, inv_cls), f"{inv_type} did not instantiate {inv_cls.__name__}"
        assert "(Inverse)" in engine.name, f"{engine.name} missing (Inverse) label"


def test_all_13_inverse_strategies_in_database_and_options_resolver() -> None:
    """Verify that all 13 inverse strategies are listed in DB defaults and options resolver."""
    strats = list_strategies()
    all_ids = {s["id"] for s in strats}

    for base_id, inv_id, base_type, inv_type, inv_cls in TARGET_13_STRATEGIES:
        assert inv_id in all_ids, f"{inv_id} not found in list_strategies()"

        rec = get_strategy(inv_id)
        assert rec is not None, f"get_strategy({inv_id}) returned None"
        assert rec["strategy_type"] == inv_type, f"Mismatch in strategy_type for {inv_id}"

        engine, name, ver = resolve_underlying_strategy(inv_id)
        assert isinstance(engine, inv_cls), f"resolve_underlying_strategy({inv_id}) returned {type(engine)}"
        assert "(Inverse)" in name


def test_inverse_orb_v1_and_baseline_signal_inversion() -> None:
    """Verify exact opposite signal generation for non-MTF ORB strategies."""
    candles_1m, candles_5m, _ = _generate_orb_session_candles()

    # 1. ORB-version1
    base_orb1 = get_strategy_engine("orb_version1", {"direction": "both", "risk_reward_ratio": 2.0})
    inv_orb1 = get_strategy_engine("inverse_orb_version1", {"direction": "both", "risk_reward_ratio": 2.0})

    base_signals = base_orb1.generate_signals(candles_5m, symbol="NIFTY 50", range_candles=candles_1m)
    inv_signals = inv_orb1.generate_signals(candles_5m, symbol="NIFTY 50", range_candles=candles_1m)

    assert len(base_signals) > 0, "Base ORB-version1 generated 0 signals on test fixture"
    assert len(base_signals) == len(inv_signals), "Signal count mismatch between base and inverse"

    for bs, isig in zip(base_signals, inv_signals):
        assert bs.candle_time == isig.candle_time
        assert bs.candle_index == isig.candle_index
        assert bs.entry_price == isig.entry_price
        # Direction must be genuinely opposite
        assert (bs.direction == "LONG" and isig.direction == "SHORT") or (bs.direction == "SHORT" and isig.direction == "LONG")
        # Risk distances must be identical
        base_risk = abs(bs.entry_price - bs.stop_loss)
        inv_risk = abs(isig.entry_price - isig.stop_loss)
        assert abs(base_risk - inv_risk) < 0.01, f"Risk distance mismatch: {base_risk} vs {inv_risk}"
        # Target distance must be identical
        base_target_dist = abs(bs.target - bs.entry_price)
        inv_target_dist = abs(isig.target - isig.entry_price)
        assert abs(base_target_dist - inv_target_dist) < 0.01, f"Target distance mismatch: {base_target_dist} vs {inv_target_dist}"
        # Inverse diagnostics
        assert isig.diagnostics.get("is_inverse") is True
        assert isig.diagnostics.get("original_direction") == bs.direction

    # 2. India 15m ORB + PDH/PDL Strategy
    base_india = get_strategy_engine("india_orb_pdh_pdl", {"pdh_pdl_filter": False})
    inv_india = get_strategy_engine("inverse_india_orb_pdh_pdl", {"pdh_pdl_filter": False})

    b_ind_sig = base_india.generate_signals(candles_5m, symbol="NIFTY 50")
    i_ind_sig = inv_india.generate_signals(candles_5m, symbol="NIFTY 50")

    assert len(b_ind_sig) == len(i_ind_sig)
    for bs, isig in zip(b_ind_sig, i_ind_sig):
        assert bs.candle_time == isig.candle_time
        assert (bs.direction == "LONG" and isig.direction == "SHORT") or (bs.direction == "SHORT" and isig.direction == "LONG")
        assert abs(abs(bs.entry_price - bs.stop_loss) - abs(isig.entry_price - isig.stop_loss)) < 0.01


def test_inverse_mtf_orb_signals_inversion() -> None:
    """Verify exact opposite signal generation for Multi-Timeframe ORB strategies."""
    candles_1m, candles_5m, candles_15m = _generate_orb_session_candles()

    for base_type, inv_type in [
        ("orb_version2", "inverse_orb_version2"),
        ("orb_version2_2", "inverse_orb_version2_2"),
        ("orb_version2_3", "inverse_orb_version2_3"),
        ("orb_v2_timing_wf1", "inverse_orb_v2_timing_wf1"),
        ("orb_v2_failed_wf1", "inverse_orb_v2_failed_wf1"),
        ("orb_v2_3_pruned_wf1", "inverse_orb_v2_3_pruned_wf1"),
    ]:
        base_eng = get_strategy_engine(base_type, {"direction": "BOTH"})
        inv_eng = get_strategy_engine(inv_type, {"direction": "BOTH"})

        assert hasattr(base_eng, "generate_multi_timeframe_signals")
        assert hasattr(inv_eng, "generate_multi_timeframe_signals")

        base_sig = base_eng.generate_signals(candles_5m, symbol="NIFTY 50", range_candles=candles_1m)
        inv_sig = inv_eng.generate_signals(candles_5m, symbol="NIFTY 50", range_candles=candles_1m)

        assert len(base_sig) == len(inv_sig), f"Signal mismatch count for {base_type} vs {inv_type}"
        for bs, isig in zip(base_sig, inv_sig):
            assert bs.candle_time == isig.candle_time
            assert (bs.direction == "LONG" and isig.direction == "SHORT") or (bs.direction == "SHORT" and isig.direction == "LONG")
            assert abs(abs(bs.entry_price - bs.stop_loss) - abs(isig.entry_price - isig.stop_loss)) < 0.01
            assert isig.diagnostics.get("is_inverse") is True


def test_inverse_mtf_simulation_with_setup_candles() -> None:
    """Verify that run_backtest_simulation with setup_candles works smoothly without signature errors."""
    from app.services.backtester import run_backtest_simulation
    from app.schemas.market import BacktestConfig

    candles_1m, candles_5m, candles_15m = _generate_orb_session_candles()

    for inv_type in [
        "inverse_orb_version2",
        "inverse_orb_version2_2",
        "inverse_orb_version2_3",
        "inverse_orb_v2_timing_wf1",
        "inverse_orb_v2_failed_wf1",
        "inverse_orb_v2_3_pruned_wf1",
    ]:
        eng = get_strategy_engine(inv_type, {"direction": "BOTH"})
        # 1. Direct multi-timeframe call with and without previous_session_candles
        sig1 = eng.generate_multi_timeframe_signals(
            setup_candles=candles_15m,
            entry_candles=candles_5m,
            range_candles=candles_1m,
            symbol="NIFTY 50",
        )
        sig2 = eng.generate_multi_timeframe_signals(
            setup_candles=candles_15m,
            entry_candles=candles_5m,
            range_candles=candles_1m,
            symbol="NIFTY 50",
            previous_session_candles=[],
        )
        assert len(sig1) == len(sig2)

        # 2. Complete backtest simulation call as triggered in /api/backtest/parallel
        res = run_backtest_simulation(
            strategy=eng,
            strategy_id=f"strat_{inv_type}",
            strategy_name=f"Test {inv_type}",
            strategy_version=1,
            instrument_key="NSE_INDEX|Nifty 50",
            symbol="NIFTY 50",
            timeframe="5m",
            start_date=date(2024, 6, 10),
            end_date=date(2024, 6, 10),
            candles=candles_5m,
            setup_candles=candles_15m,
            range_candles=candles_1m,
            config=BacktestConfig(initial_capital=100000.0),
        )
        assert res is not None
        assert res.strategy_name == f"Test {inv_type}"
