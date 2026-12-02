"""Deterministic Unit & Integration Tests for the ORB Quantitative Research Programme.

Covers Phase 1–5 verification gates:
1. Byte-for-byte SHA-256 immutability of legacy OrbVersion2Strategy (v0.2) and OrbVersion2_2Strategy (v2.2).
2. Zero look-ahead ATR causality at HTF setup decision timestamps (`strict_completed` vs `legacy_open_bar`).
3. End-to-end LONG & SHORT next-bar open acceptance (`require_next_open_outside_or`), buffered boundary, and ATR gap guard.
4. Clean separation of Version A vs Version B hold-candle acceptance and separate-candle Retest-and-Reclaim.
5. Separation of `max_confirm_bars` (setup-to-confirm) from Post-Entry Continuation state machine (`1/2/3` bars, MFE & OR hold).
6. Entry-bar SL/Target collision policy, bounded MFE/MAE, prospective-only multi-stage profit protection, and statutory costs.
7. Causal completed-HTF (`30m`) EMA trend filter & structural/ATR/hybrid stop-loss structures.
8. Rejected-signal counterfactual replay simulator accuracy.
"""
from __future__ import annotations

import hashlib
import inspect
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas.market import BacktestConfig, CostModel
from app.services.backtester import run_backtest_simulation
from app.services.orb_research import (
    analyze_mfe_040r_reversals,
    compare_ablation_pair,
    evaluate_run_counterfactuals,
    summarize_orb_run,
)
from app.services.strategies import (
    OrbVersion2_2Strategy,
    OrbVersion2Strategy,
    OrbVersion2Strategy_ChartReveals,
    OrbVersion2Strategy_CodeFixes,
    OrbVersion2Strategy_DirectionalTiming,
    OrbVersion2Strategy_DirectionalTiming_WF1,
    OrbVersion2Strategy_FailedBreakouts,
    OrbVersion2Strategy_FailedBreakouts_WF1,
    OrbVersion2Strategy_v2_3,
    OrbVersion2Strategy_v2_3_Pruned_WF1,
    get_strategy_engine,
)

IST = ZoneInfo("Asia/Kolkata")


def _ts(year: int, month: int, day: int, hour: int, minute: int) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=IST).astimezone(timezone.utc).timestamp())


def test_v02_and_v22_source_hash_immutability() -> None:
    """Verify legacy OrbVersion2Strategy (v0.2) and OrbVersion2_2Strategy (v2.2) are 100% untouched."""
    h02 = hashlib.sha256(inspect.getsource(OrbVersion2Strategy).encode()).hexdigest()
    h22 = hashlib.sha256(inspect.getsource(OrbVersion2_2Strategy).encode()).hexdigest()
    assert h02 == "0ccb22a2f2c44576bcd5990af4f676cf1cf9b02595bfa9d7e6b43e24e05eeb83"
    assert h22 == "4deacfe647bbe417b3aa7d12c50bb67e560ce66b1dc80ac7f6c37653f60ac771"


def test_atr_causality_no_lookahead_at_htf_decision() -> None:
    """Prove _process_htf_bar at 10:00 IST uses only completed <= 10:00 LTF bars, never the just-opened 10:00-10:15 bar."""
    # OR [09:15, 09:30): ORH = 25050, ORL = 25000 (width = 50).
    # Quiet LTF range (10 pts) during 09:15-10:00 -> completed ATR at 10:00 is ~10 pts -> 0.20 * ATR = 2.0 -> buf = max(3, 2) = 3.0 pts.
    # HTF 09:30-10:00 closes at 25056 (> 25050 + 3.0 = 25053 -> VALID HTF SETUP at 10:00!).
    # Meanwhile, the 10:00-10:15 LTF bar has an enormous future intrabar range (high=25400, low=24950 -> TR=450!).
    # If _process_htf_bar leaked 10:00-10:15 ATR at 10:00 IST, ATR would jump > 120 pts -> buf > 24 pts -> 25056 < 25074 -> setup falsely suppressed!
    entry_candles = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25050.0, "low": 25000.0, "close": 25040.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25040.0, "high": 25048.0, "low": 25038.0, "close": 25046.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25046.0, "high": 25057.0, "low": 25045.0, "close": 25056.0, "volume": 100},
        # 10:00-10:15 has huge future range (uncompleted at 10:00 IST!)
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25056.0, "high": 25400.0, "low": 25052.0, "close": 25075.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25076.0, "high": 25090.0, "low": 25070.0, "close": 25085.0, "volume": 100},
    ]
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25040.0, "high": 25057.0, "low": 25038.0, "close": 25056.0, "volume": 200},
    ]

    strat_strict = OrbVersion2Strategy_CodeFixes(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "volatility_buffer_atr_mult": 0.20,
        "max_entry_extension_points": 100.0,
        "max_entry_extension_atr_mult": 5.0,
        "atr_causality_mode": "strict_completed",
    })
    sigs_strict = strat_strict.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        symbol="NIFTY 50",
    )
    assert strat_strict.raw_htf_setups_count == 1
    assert len(sigs_strict) == 1
    diag = sigs_strict[0].diagnostics
    assert diag is not None
    assert diag["htf_atr_causal_bar_close_time"] == _ts(2026, 10, 14, 10, 0)
    assert diag["htf_atr_causal_bar_close_time"] <= diag["htf_candle_close_time"]

    # Contrast with legacy_open_bar (demonstrating why the look-ahead audit caught a real bug):
    strat_legacy = OrbVersion2Strategy_CodeFixes(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "volatility_buffer_atr_mult": 0.20,
        "max_entry_extension_points": 100.0,
        "max_entry_extension_atr_mult": 5.0,
        "atr_causality_mode": "legacy_open_bar",
    })
    strat_legacy.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=entry_candles,
        symbol="NIFTY 50",
    )
    assert strat_legacy.raw_htf_setups_count == 0


def test_next_open_acceptance_and_gap_deterministic_long_and_short() -> None:
    """Prove LONG & SHORT next-bar open acceptance: outside OR accepted, on/inside OR rejected, excessive gap rejected."""
    # 1. LONG tests (ORH = 25060, ORL = 25000)
    setup_long = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
    ]
    base_ltf_long = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25070.0, "high": 25082.0, "low": 25068.0, "close": 25080.0, "volume": 100},
    ]

    for next_open, expected_trades, expected_reason in [
        (25081.0, 1, None),                        # Valid outside OR + small gap -> ACCEPTED
        (25060.0, 0, "NEXT_BAR_OPEN_INSIDE_OR"),   # Exactly on ORH boundary -> REJECTED
        (25055.0, 0, "NEXT_BAR_OPEN_INSIDE_OR"),   # Back inside OR -> REJECTED
        (25140.0, 0, "EXCESSIVE_ENTRY_GAP"),       # Gap = 60 pts > 0.75 * ATR -> REJECTED
    ]:
        strat = OrbVersion2Strategy_CodeFixes(parameters={
            "setup_timeframe": "30m",
            "entry_timeframe": "15m",
            "next_open_check_with_buffer": False,
            "max_entry_gap_atr_mult": 0.75,
            "risk_reward_ratio": 1.5,
        })
        candles = base_ltf_long + [
            {"time": _ts(2026, 10, 14, 10, 15), "open": next_open, "high": next_open + 30.0, "low": next_open - 5.0, "close": next_open + 20.0, "volume": 100},
            {"time": _ts(2026, 10, 14, 15, 15), "open": next_open + 20.0, "high": next_open + 25.0, "low": next_open + 15.0, "close": next_open + 22.0, "volume": 100},
        ]
        res = run_backtest_simulation(
            strategy=strat,
            strategy_id="strat_orb_v2_code_fixes",
            strategy_name="CodeFixes",
            strategy_version=1,
            instrument_key="NSE_INDEX|Nifty 50",
            symbol="NIFTY 50",
            timeframe="15m",
            start_date=date(2026, 10, 14),
            end_date=date(2026, 10, 14),
            candles=candles,
            setup_candles=setup_long,
            config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
        )
        assert len(res.trades) == expected_trades
        if expected_reason is not None:
            assert any(s.reason == expected_reason for s in res.skipped_trades)

    # Buffered next-open check (`next_open_check_with_buffer=True`): open at 25061.5 (> ORH 25060, < ORH + 3.0 = 25063) -> REJECTED!
    strat_buf_open = OrbVersion2Strategy_CodeFixes(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "next_open_check_with_buffer": True,
        "volatility_buffer_atr_mult": 0.0,
        "breakout_buffer_points": 3.0,
        "max_entry_gap_atr_mult": 2.0,
        "risk_reward_ratio": 1.5,
    })
    res_buf_open = run_backtest_simulation(
        strategy=strat_buf_open,
        strategy_id="strat_orb_v2_code_fixes",
        strategy_name="CodeFixesBuf",
        strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50",
        symbol="NIFTY 50",
        timeframe="15m",
        start_date=date(2026, 10, 14),
        end_date=date(2026, 10, 14),
        candles=base_ltf_long + [
            {"time": _ts(2026, 10, 14, 10, 15), "open": 25061.5, "high": 25090.0, "low": 25060.0, "close": 25085.0, "volume": 100},
            {"time": _ts(2026, 10, 14, 15, 15), "open": 25085.0, "high": 25090.0, "low": 25080.0, "close": 25088.0, "volume": 100},
        ],
        setup_candles=setup_long,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert len(res_buf_open.trades) == 0
    assert any(s.reason == "NEXT_BAR_OPEN_INSIDE_OR" for s in res_buf_open.skipped_trades)

    # 2. SHORT tests (ORH = 25060, ORL = 25000)
    setup_short = [
        {"time": _ts(2026, 10, 15, 9, 30), "open": 25010.0, "high": 25015.0, "low": 24985.0, "close": 24990.0, "volume": 200},
    ]
    base_ltf_short = [
        {"time": _ts(2026, 10, 15, 9, 15), "open": 25050.0, "high": 25060.0, "low": 25000.0, "close": 25010.0, "volume": 100},
        {"time": _ts(2026, 10, 15, 9, 30), "open": 25010.0, "high": 25015.0, "low": 24995.0, "close": 25000.0, "volume": 100},
        {"time": _ts(2026, 10, 15, 9, 45), "open": 25000.0, "high": 25002.0, "low": 24985.0, "close": 24990.0, "volume": 100},
        {"time": _ts(2026, 10, 15, 10, 0), "open": 24990.0, "high": 24992.0, "low": 24978.0, "close": 24980.0, "volume": 100},
    ]
    for next_open, expected_trades, expected_reason in [
        (24979.0, 1, None),                        # Strictly below ORL -> ACCEPTED
        (25000.0, 0, "NEXT_BAR_OPEN_INSIDE_OR"),   # Exactly on ORL boundary -> REJECTED
        (25005.0, 0, "NEXT_BAR_OPEN_INSIDE_OR"),   # Back inside OR -> REJECTED
        (24920.0, 0, "EXCESSIVE_ENTRY_GAP"),       # Excessive downward gap -> REJECTED
    ]:
        strat = OrbVersion2Strategy_CodeFixes(parameters={
            "setup_timeframe": "30m",
            "entry_timeframe": "15m",
            "next_open_check_with_buffer": False,
            "max_entry_gap_atr_mult": 0.75,
            "risk_reward_ratio": 1.5,
        })
        candles = base_ltf_short + [
            {"time": _ts(2026, 10, 15, 10, 15), "open": next_open, "high": next_open + 5.0, "low": next_open - 30.0, "close": next_open - 20.0, "volume": 100},
            {"time": _ts(2026, 10, 15, 15, 15), "open": next_open - 20.0, "high": next_open - 15.0, "low": next_open - 25.0, "close": next_open - 22.0, "volume": 100},
        ]
        res = run_backtest_simulation(
            strategy=strat,
            strategy_id="strat_orb_v2_code_fixes",
            strategy_name="CodeFixes",
            strategy_version=1,
            instrument_key="NSE_INDEX|Nifty 50",
            symbol="NIFTY 50",
            timeframe="15m",
            start_date=date(2026, 10, 15),
            end_date=date(2026, 10, 15),
            candles=candles,
            setup_candles=setup_short,
            config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
        )
        assert len(res.trades) == expected_trades
        if expected_reason is not None:
            assert any(s.reason == expected_reason for s in res.skipped_trades)


def test_version_a_vs_version_b_hold_candle_acceptance() -> None:
    """Prove Version B requires a second distinct completed LTF candle holding outside OR before entering."""
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
    ]
    # Case 1: Bar 1 (10:00) confirms at 25080; Bar 2 (10:15) holds outside OR at 25076 (note: 25076 < Bar 1 high 25082,
    # proving Bar 2 only checks OR hold rather than re-running Bar 1's prev_extreme rule!). Entry executes at 10:30 open!
    candles_hold_ok = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25070.0, "high": 25082.0, "low": 25068.0, "close": 25080.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25081.0, "low": 25062.0, "close": 25076.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 30), "open": 25077.0, "high": 25120.0, "low": 25075.0, "close": 25115.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 15, 15), "open": 25115.0, "high": 25125.0, "low": 25110.0, "close": 25120.0, "volume": 100},
    ]

    strat_va = OrbVersion2Strategy_FailedBreakouts(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_a",
    })
    strat_vb = OrbVersion2Strategy_FailedBreakouts(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_b",
    })
    res_va = run_backtest_simulation(
        strategy=strat_va, strategy_id="fb_va", strategy_name="FB_VA", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_hold_ok, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    res_vb = run_backtest_simulation(
        strategy=strat_vb, strategy_id="fb_vb", strategy_name="FB_VB", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_hold_ok, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert len(res_va.trades) == 1 and res_va.trades[0].entry_time == _ts(2026, 10, 14, 10, 15)
    assert len(res_vb.trades) == 1 and res_vb.trades[0].entry_time == _ts(2026, 10, 14, 10, 30)

    # Case 2: Bar 2 collapses back inside OR (close = 25052 < ORH 25060) -> Version B rejects with BREAKOUT_ACCEPTANCE_HOLD_FAILED!
    candles_hold_fail = candles_hold_ok[:4] + [
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25081.0, "low": 25048.0, "close": 25052.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 30), "open": 25052.0, "high": 25055.0, "low": 25020.0, "close": 25025.0, "volume": 100},
    ]
    strat_vb_fail = OrbVersion2Strategy_FailedBreakouts(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "acceptance_mode": "version_b",
    })
    res_vb_fail = run_backtest_simulation(
        strategy=strat_vb_fail, strategy_id="fb_vb_fail", strategy_name="FB_VB_FAIL", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_hold_fail, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert len(res_vb_fail.trades) == 0
    assert any(s.reason == "BREAKOUT_ACCEPTANCE_HOLD_FAILED" for s in res_vb_fail.skipped_trades)

    # Case 3: Separate-candle Retest-and-Reclaim (`entry_mode="retest_and_reclaim"`):
    # Bar 1 (10:00) touches ORH bounded zone (low=25062 <= 25060+5) AND closes strong, so same-bar reclaim is NOT allowed;
    # Bar 2 (10:15) reclaims above Bar 1 high -> entry executes at 10:30 open!
    candles_retest = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25066.0, "high": 25078.0, "low": 25062.0, "close": 25076.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25075.0, "high": 25086.0, "low": 25073.0, "close": 25084.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 30), "open": 25085.0, "high": 25120.0, "low": 25082.0, "close": 25115.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 15, 15), "open": 25115.0, "high": 25125.0, "low": 25110.0, "close": 25120.0, "volume": 100},
    ]
    strat_rr = OrbVersion2Strategy_v2_3(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "entry_mode": "retest_and_reclaim",
        "retest_tolerance_points": 5.0,
        "blocked_entry_windows": [],
        "max_entry_extension_points": 100.0,
        "max_entry_extension_atr_mult": 5.0,
    })
    res_rr = run_backtest_simulation(
        strategy=strat_rr, strategy_id="v23_rr", strategy_name="V23_RR", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_retest, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert len(res_rr.trades) == 1 and res_rr.trades[0].entry_time == _ts(2026, 10, 14, 10, 30)


def test_post_entry_continuation_state_machine_and_consolidation_protection() -> None:
    """Prove `max_confirm_bars` is separate from post-entry continuation, and `hold_protects_consolidation`
    protects slow breakouts holding outside OR while exiting stalled breakouts losing OR acceptance."""
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
    ]
    # Entry at 10:15 open = 25080 (fill = 25081, SL = 24998 -> risk = 83 pts; 0.20R = 16.6 pts -> 25097.6).
    # Holding bar 1 (10:15) & bar 2 (10:30) consolidate quietly above ORH (25060): high = 25088 (+7 pts = 0.08R < 0.20R), closes = 25084, 25085 (> ORH!).
    # Holding bar 3 (10:45) explodes to target 25210 (+1.5R TARGET)!
    candles_consolidate_then_win = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25070.0, "high": 25082.0, "low": 25068.0, "close": 25080.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25087.0, "low": 25076.0, "close": 25084.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 30), "open": 25084.0, "high": 25088.0, "low": 25078.0, "close": 25085.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 45), "open": 25085.0, "high": 25215.0, "low": 25084.0, "close": 25210.0, "volume": 100},
    ]

    # Pure mfe_only (2 bars, 0.20R) cuts this slow-consolidating winner early at bar 2 close (10:45):
    s_mfe_only = OrbVersion2Strategy_FailedBreakouts(parameters={
        "setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5,
        "continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20,
    })
    r_mfe_only = run_backtest_simulation(
        strategy=s_mfe_only, strategy_id="mfe_only", strategy_name="MFE_ONLY", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_consolidate_then_win, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert r_mfe_only.trades[0].exit_reason == "NO_FOLLOW_THROUGH"
    assert r_mfe_only.trades[0].holding_duration_bars == 2

    # Combined hold_protects_consolidation keeps it alive because closes held above ORH, capturing the +1.5R TARGET on bar 3!
    s_combined = OrbVersion2Strategy_FailedBreakouts(parameters={
        "setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5,
        "continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20,
    })
    r_combined = run_backtest_simulation(
        strategy=s_combined, strategy_id="comb", strategy_name="COMBINED", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_consolidate_then_win, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert r_combined.trades[0].exit_reason == "TARGET"
    assert r_combined.trades[0].holding_duration_bars == 3
    assert r_combined.trades[0].diagnostics["continuation_lifecycle_state"] == "WIN_TARGET_REACHED"


def test_entry_bar_collision_bounded_mfe_and_independent_profit_protection_stages() -> None:
    """Prove conservative_stop_first on entry bar, zero fake MFE on entry stop-out, and independent profit-protection stages."""
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
    ]
    # Dual touch on entry bar (10:15 touches both target 25165 and stop 25028): must exit STOP_LOSS with mfe_points == 0!
    dual_touch_candles = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25070.0, "high": 25082.0, "low": 25068.0, "close": 25080.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25200.0, "low": 25010.0, "close": 25180.0, "volume": 100},
    ]
    strat = OrbVersion2Strategy_ChartReveals(parameters={"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5})
    res_dual = run_backtest_simulation(
        strategy=strat, strategy_id="cr", strategy_name="CR", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=dual_touch_candles, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5, collision_policy="conservative_stop_first"),
    )
    assert len(res_dual.trades) == 1
    assert res_dual.trades[0].exit_reason == "STOP_LOSS"
    assert res_dual.trades[0].mfe_points == 0.0

    # Independent stage toggle test: disable breakeven/swing/lock, enable ONLY 0.40R risk-cut (-0.25R)
    strat_risk_cut_only = OrbVersion2Strategy_ChartReveals(parameters={
        "setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5,
        "enable_profit_protection": True,
        "enable_protect_stage_risk_cut": True,
        "enable_protect_stage_breakeven": False,
        "enable_protect_stage_swing_trail": False,
        "enable_protect_stage_profit_lock": False,
        "profit_protect_activation_r": 0.40,
        "profit_protect_stop_r": -0.25,
    })
    # Bar 1 (10:15) reaches +0.80R (25124), closes 25110; Bar 2 drops to 25060 -> hits -0.25R stop (~25067.75), NOT breakeven!
    stage_candles = dual_touch_candles[:4] + [
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25124.0, "low": 25078.0, "close": 25110.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 30), "open": 25105.0, "high": 25108.0, "low": 25050.0, "close": 25055.0, "volume": 100},
    ]
    res_rc = run_backtest_simulation(
        strategy=strat_risk_cut_only, strategy_id="cr_rc", strategy_name="CR_RC", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=stage_candles, setup_candles=setup_candles,
        config=BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5),
    )
    assert len(res_rc.trades) == 1
    assert res_rc.trades[0].exit_reason == "TRAILING_STOP"
    assert 25065.0 <= res_rc.trades[0].exit_price <= 25070.0
    assert abs(res_rc.metrics.expectancy_r - res_rc.trades[0].realized_r) <= 0.02


def test_completed_htf_ema_causality_stop_modes_and_statutory_costs() -> None:
    """Prove completed-HTF EMA uses only completed 30m candles, and test ATR/hybrid stops + nifty_futures statutory charges."""
    # 12 rising 30m warmup candles on prior session + Oct 14 09:30-10:00 setup bar (13 completed bars >= EMA9/EMA21 warmup)
    prior_slots = [
        (9, 15), (9, 45), (10, 15), (10, 45), (11, 15), (11, 45),
        (12, 15), (12, 45), (13, 15), (13, 45), (14, 15), (14, 45),
    ]
    setup_candles = [
        {
            "time": _ts(2026, 10, 13, hh, mm),
            "open": 24400.0 + i * 50.0,
            "high": 24460.0 + i * 50.0,
            "low": 24395.0 + i * 50.0,
            "close": 24450.0 + i * 50.0,
            "volume": 200,
        }
        for i, (hh, mm) in enumerate(prior_slots)
    ] + [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25080.0, "low": 25045.0, "close": 25072.0, "volume": 200},
        # Uncompleted at 10:15 IST (closes at 10:30 IST)! Huge crash close=24000 must NOT pollute 10:15 EMA!
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25072.0, "high": 25085.0, "low": 24000.0, "close": 24000.0, "volume": 200},
    ]
    entry_candles = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25072.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25072.0, "high": 25085.0, "low": 25070.0, "close": 25082.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25083.0, "high": 25150.0, "low": 25080.0, "close": 25140.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 15, 15), "open": 25140.0, "high": 25148.0, "low": 25135.0, "close": 25145.0, "volume": 100},
    ]

    for sl_mode in ("or_midpoint", "or_opposite", "htf_setup_candle_low_high", "atr", "hybrid"):
        strat = OrbVersion2Strategy_DirectionalTiming(parameters={
            "setup_timeframe": "30m",
            "entry_timeframe": "15m",
            "trend_filter_mode": "completed_htf_ema",
            "stop_loss_mode": sl_mode,
            "risk_reward_ratio": 1.5,
        })
        res = run_backtest_simulation(
            strategy=strat, strategy_id=f"dt_{sl_mode}", strategy_name=f"DT_{sl_mode}", strategy_version=1,
            instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
            start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
            candles=entry_candles, setup_candles=setup_candles,
            config=BacktestConfig(
                initial_capital=1_000_000.0,
                target_rr=1.5,
                execution_model="nifty_futures",
                cost_model=CostModel(brokerage_per_order=20.0),
            ),
        )
        assert len(res.trades) == 1
        t = res.trades[0]
        assert t.quantity % 25 == 0
        assert t.other_charges > 0.0  # Statutory STT + exchange + GST + SEBI + stamp duty applied!
        assert t.diagnostics["htf_ema_completed_bar_close_time"] == _ts(2026, 10, 14, 10, 0)
        assert t.diagnostics["htf_ema_completed_bar_close_time"] <= t.diagnostics["ltf_confirmation_candle_close_time"]
        assert res.config_snapshot["data_hash"] is not None


def test_counterfactual_rejected_signal_simulator_and_api_strategies() -> None:
    """Prove rejected candidates are replayed accurately and all 11 strategies register cleanly via FastAPI."""
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
    ]
    # 10:00-10:15 candle has a small body (open=25075, close=25079, high=25105, low=25065 -> body/range = 4/40 = 0.10 < 0.30),
    # so FailedBreakouts rejects it as WEAK_BREAKOUT_CANDLE_BODY, while 10:15 bar rallies to +1.5R target (25220)!
    candles = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25075.0, "high": 25105.0, "low": 25065.0, "close": 25079.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25230.0, "low": 25078.0, "close": 25220.0, "volume": 100},
    ]
    cfg = BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5)
    strat = OrbVersion2Strategy_FailedBreakouts(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "min_body_to_range_ratio": 0.30,
        "risk_reward_ratio": 1.5,
    })
    res = run_backtest_simulation(
        strategy=strat, strategy_id="strat_orb_v2_failed_breakouts", strategy_name="FB", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles, setup_candles=setup_candles, config=cfg,
    )
    assert len(res.trades) == 0
    cf = evaluate_run_counterfactuals(strat, candles=candles, config=cfg)
    assert cf["total_rejected_opportunities"] == 1
    assert cf["total_winners_removed"] == 1
    assert cf["total_target_1_5r_removed"] == 1
    assert cf["by_reason"]["WEAK_BREAKOUT_CANDLE_BODY"]["counterfactual_net_pnl"] > 0

    # FastAPI endpoint & PostgreSQL strategy registration check
    with TestClient(app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        r_strats = client.get("/api/strategies")
        assert r_strats.status_code == 200
        strat_ids = {s["id"] for s in r_strats.json()}
        for req_id in (
            "strat_orb_version2",
            "strat_orb_version2_2",
            "strat_orb_v2_failed_breakouts",
            "strat_orb_v2_chart_reveals",
            "strat_orb_v2_directional_timing",
            "strat_orb_v2_code_fixes",
            "strat_orb_version2_3",
        ):
            assert req_id in strat_ids


def test_non_contiguous_prev_ltf_bar_rejected_in_research_base() -> None:
    """Prove missing/non-contiguous previous LTF bar is never silently bypassed when require_prev_ltf_extreme_break=True."""
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
    ]
    # 09:45-10:00 LTF bar is missing! 10:00 bar follows 09:30 directly (30-min gap instead of 15-min).
    gapped_ltf = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25070.0, "high": 25085.0, "low": 25068.0, "close": 25082.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 15, 15), "open": 25082.0, "high": 25090.0, "low": 25080.0, "close": 25088.0, "volume": 100},
    ]
    strat = OrbVersion2Strategy_CodeFixes(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "require_prev_ltf_extreme_break": True,
    })
    sigs = strat.generate_multi_timeframe_signals(
        setup_candles=setup_candles,
        entry_candles=gapped_ltf,
        symbol="NIFTY 50",
    )
    assert len(sigs) == 0
    assert any(s.reason == "MISSING_PREV_LTF_CANDLE" for s in strat.skipped_setups)


def test_gate0_htf_ema_bucket_alignment_and_synthesis_parity() -> None:
    """Prove `exchange_clock` (09:15-anchored) vs `orb_anchored` (09:30-anchored) completed-HTF EMA
    bar timestamps are strictly causal and 100% identical whether `setup_candles` is passed or `None`."""
    # Build 2 prior days of 15m candles (including 15:15 and 15:30 settlement bar) + Oct 14 breakout at 10:15 IST
    ltf_candles: list[dict[str, float | int]] = []
    htf_exchange_30m: list[dict[str, float | int]] = []
    base_px = 24500.0
    for day_num in (12, 13):
        day_15m_slots = [
            (9, 15), (9, 30), (9, 45), (10, 0), (10, 15), (10, 30), (10, 45), (11, 0),
            (11, 15), (11, 30), (11, 45), (12, 0), (12, 15), (12, 30), (12, 45), (13, 0),
            (13, 15), (13, 30), (13, 45), (14, 0), (14, 15), (14, 30), (14, 45), (15, 0), (15, 15),
        ]
        for hh, mm in day_15m_slots:
            base_px += 4.0
            ltf_candles.append({
                "time": _ts(2026, 10, day_num, hh, mm),
                "open": base_px - 2.0, "high": base_px + 3.0, "low": base_px - 4.0, "close": base_px, "volume": 100,
            })
        # Add 15:30 post-close settlement bar with distorted close (must NEVER contaminate 15:15-15:30 30m synthesis!)
        ltf_candles.append({
            "time": _ts(2026, 10, day_num, 15, 30),
            "open": base_px + 90.0, "high": base_px + 95.0, "low": base_px + 85.0, "close": base_px + 92.0, "volume": 10,
        })
        # Corresponding Upstox 09:15-anchored 30m bars (09:15, 09:45, ..., 15:15)
        for b_idx in range(13):
            om = 9 * 60 + 15 + b_idx * 30
            b_open_ts = _ts(2026, 10, day_num, om // 60, om % 60)
            b_end_ts = _ts(2026, 10, day_num, 15, 30) if b_idx == 12 else b_open_ts + 1800
            sub = [c for c in ltf_candles if b_open_ts <= int(c["time"]) < b_end_ts]
            htf_exchange_30m.append({
                "time": b_open_ts,
                "open": float(sub[0]["open"]),
                "high": max(float(x["high"]) for x in sub),
                "low": min(float(x["low"]) for x in sub),
                "close": float(sub[-1]["close"]),
                "volume": 200,
            })

    # Target session Oct 14: OR [09:15, 09:30) = 25000..25060, HTF 09:30-10:00 breaks above ORH at 25072,
    # LTF 10:00-10:15 confirms at 25082 (closing at 10:15 IST).
    oct14_ltf = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25072.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25072.0, "high": 25085.0, "low": 25070.0, "close": 25082.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25083.0, "high": 25150.0, "low": 25080.0, "close": 25140.0, "volume": 100},
    ]
    oct14_htf_ex = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25065.0, "low": 25000.0, "close": 25060.0, "volume": 200},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25085.0, "low": 25058.0, "close": 25082.0, "volume": 200},
        # Forming 10:15-10:45 bar must NOT be visible at 10:15 IST!
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25083.0, "high": 25150.0, "low": 23000.0, "close": 23000.0, "volume": 200},
    ]
    all_ltf = ltf_candles + oct14_ltf
    all_htf = htf_exchange_30m + oct14_htf_ex

    # 1. exchange_clock mode: at 10:15 IST confirmation close, 09:45-10:15 is the latest completed 30m bar (close_time == 10:15)
    s_ex_with = OrbVersion2Strategy_DirectionalTiming_WF1(parameters={"htf_ema_alignment": "exchange_clock"})
    s_ex_none = OrbVersion2Strategy_DirectionalTiming_WF1(parameters={"htf_ema_alignment": "exchange_clock"})
    sigs_ex_with = s_ex_with.generate_multi_timeframe_signals(all_htf, all_ltf, symbol="NIFTY 50")
    sigs_ex_none = s_ex_none.generate_multi_timeframe_signals(None, all_ltf, symbol="NIFTY 50")
    assert len(sigs_ex_with) == 1 and len(sigs_ex_none) == 1
    assert sigs_ex_with[0].diagnostics["htf_ema_completed_bar_open_time"] == _ts(2026, 10, 14, 9, 45)
    assert sigs_ex_with[0].diagnostics["htf_ema_completed_bar_close_time"] == _ts(2026, 10, 14, 10, 15)
    assert sigs_ex_with[0].diagnostics["htf_ema_fast_value"] == sigs_ex_none[0].diagnostics["htf_ema_fast_value"]

    # 2. orb_anchored mode: at 10:15 IST confirmation close, 10:00-10:30 is still forming, so 09:30-10:00 is latest completed (close_time == 10:00)
    s_orb_with = OrbVersion2Strategy_DirectionalTiming_WF1(parameters={"htf_ema_alignment": "orb_anchored"})
    s_orb_none = OrbVersion2Strategy_DirectionalTiming_WF1(parameters={"htf_ema_alignment": "orb_anchored"})
    sigs_orb_with = s_orb_with.generate_multi_timeframe_signals(all_htf, all_ltf, symbol="NIFTY 50")
    sigs_orb_none = s_orb_none.generate_multi_timeframe_signals(None, all_ltf, symbol="NIFTY 50")
    assert len(sigs_orb_with) == 1 and len(sigs_orb_none) == 1
    assert sigs_orb_with[0].diagnostics["htf_ema_completed_bar_open_time"] == _ts(2026, 10, 14, 9, 30)
    assert sigs_orb_with[0].diagnostics["htf_ema_completed_bar_close_time"] == _ts(2026, 10, 14, 10, 0)
    assert sigs_orb_with[0].diagnostics["htf_ema_fast_value"] == sigs_orb_none[0].diagnostics["htf_ema_fast_value"]


def test_promoted_wf1_presets_registration_and_untouched_baselines() -> None:
    """Verify S1, S3, and S5 WF v1 presets are registered as separate presets without altering parent baselines."""
    s3_wf = get_strategy_engine("orb_v2_timing_wf1", {})
    s5_wf = get_strategy_engine("orb_v2_3_pruned_wf1", {})
    s1_wf = get_strategy_engine("orb_v2_failed_wf1", {})
    assert isinstance(s3_wf, OrbVersion2Strategy_DirectionalTiming_WF1)
    assert isinstance(s5_wf, OrbVersion2Strategy_v2_3_Pruned_WF1)
    assert isinstance(s1_wf, OrbVersion2Strategy_FailedBreakouts_WF1)

    # S3 WF v1 defaults
    assert s3_wf.parameters["trend_filter_mode"] == "completed_htf_ema"
    assert s3_wf.parameters["htf_ema_alignment"] == "exchange_clock"
    assert s3_wf.parameters["ema_fast_period"] == 9
    assert s3_wf.parameters["ema_slow_period"] == 21
    # Parent S3 remains untouched (`trend_filter_mode="none"`)
    s3_parent = OrbVersion2Strategy_DirectionalTiming()
    assert s3_parent.parameters["trend_filter_mode"] == "none"

    # S5 WF v1 defaults: pruned V23-B & V23-G, retains OR midpoint (does NOT promote V23-SL-HYB!)
    assert s5_wf.parameters["volatility_buffer_atr_mult"] == 0.0
    assert s5_wf.parameters["enable_profit_protection"] is False
    assert s5_wf.parameters["stop_loss_mode"] == "or_midpoint"
    # Parent v2.3 remains untouched
    v23_parent = OrbVersion2Strategy_v2_3()
    assert v23_parent.parameters["volatility_buffer_atr_mult"] == 0.12
    assert v23_parent.parameters["enable_profit_protection"] is True

    # S1 WF v1 defaults
    assert s1_wf.parameters["min_body_to_range_ratio"] == 0.35
    assert s1_wf.parameters["volatility_buffer_atr_mult"] == 0.08
    s1_parent = OrbVersion2Strategy_FailedBreakouts()
    assert s1_parent.parameters["min_body_to_range_ratio"] == 0.30
    assert s1_parent.parameters["volatility_buffer_atr_mult"] == 0.0

    with TestClient(app) as client:
        r_strats = client.get("/api/strategies")
        assert r_strats.status_code == 200
        by_id = {s["id"]: s for s in r_strats.json()}
        assert "strat_orb_v2_timing_wf1" in by_id
        assert "strat_orb_v2_3_pruned_wf1" in by_id
        assert "strat_orb_v2_failed_wf1" in by_id
        # S2 and S4 WF candidates were intentionally held back from promotion
        assert "strat_orb_v2_chart_wf1" not in by_id
        assert "strat_orb_v2_code_wf1" not in by_id


def test_portfolio_constrained_counterfactual_decomposition() -> None:
    """Prove Population 3 (`portfolio_constrained`) excludes rejected setups conflicting with executed trades
    or earlier accepted rejected setups on the same session while retaining non-conflicting sessions."""
    # Day 1 (Oct 14): 10:00 weak body rejected -> 10:30 strong body EXECUTED! (max_trades_per_day=1 -> Day 1 rejected conflicts with executed trade!)
    # Day 2 (Oct 15): 10:00 weak body rejected AND 10:30 weak body rejected (0 executed trades -> first rejected is portfolio_executable=True,
    # second rejected is CONFLICTS_WITH_EARLIER_REJECTED_SETUP!).
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25065.0, "high": 25082.0, "low": 25062.0, "close": 25078.0, "volume": 200},
        {"time": _ts(2026, 10, 15, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
        {"time": _ts(2026, 10, 15, 10, 0), "open": 25065.0, "high": 25082.0, "low": 25062.0, "close": 25078.0, "volume": 200},
    ]
    candles = [
        # Day 1: 10:00 weak body (rejected), 10:30 strong body (executed at 10:45 open!)
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25074.0, "high": 25095.0, "low": 25062.0, "close": 25076.0, "volume": 100},  # body 2/33 = 0.06 -> rejected
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25076.0, "high": 25080.0, "low": 25065.0, "close": 25078.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 30), "open": 25078.0, "high": 25094.0, "low": 25077.0, "close": 25092.0, "volume": 100},  # strong body -> executed!
        {"time": _ts(2026, 10, 14, 10, 45), "open": 25093.0, "high": 25240.0, "low": 25090.0, "close": 25230.0, "volume": 100},
        # Day 2: 10:00 weak body (rejected #1) AND 10:30 weak body (rejected #2), 0 executed trades
        {"time": _ts(2026, 10, 15, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 15, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 15, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 15, 10, 0), "open": 25074.0, "high": 25095.0, "low": 25062.0, "close": 25076.0, "volume": 100},  # rejected #1 on Day 2
        {"time": _ts(2026, 10, 15, 10, 15), "open": 25076.0, "high": 25079.0, "low": 25065.0, "close": 25077.0, "volume": 100},
        {"time": _ts(2026, 10, 15, 10, 30), "open": 25080.0, "high": 25105.0, "low": 25065.0, "close": 25082.0, "volume": 100},  # rejected #2 on Day 2
        {"time": _ts(2026, 10, 15, 10, 45), "open": 25083.0, "high": 25230.0, "low": 25080.0, "close": 25220.0, "volume": 100},
    ]
    cfg = BacktestConfig(initial_capital=1_000_000.0, target_rr=1.5, max_trades_per_day=1)
    strat = OrbVersion2Strategy_FailedBreakouts(parameters={
        "setup_timeframe": "30m",
        "entry_timeframe": "15m",
        "min_body_to_range_ratio": 0.35,
        "max_confirm_bars": 2,
        "risk_reward_ratio": 1.5,
    })
    run = run_backtest_simulation(
        strategy=strat, strategy_id="fb", strategy_name="FB", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 15),
        candles=candles, setup_candles=setup_candles, config=cfg,
    )
    assert len(run.trades) == 1 and str(run.trades[0].session_date) == "2026-10-14"

    cf = evaluate_run_counterfactuals(
        strat,
        candles=candles,
        config=cfg,
        executed_session_dates=set(),
        executed_trades=run.trades,
    )
    # Unconstrained Population 2 has >= 3 rejected setups across Day 1 and Day 2,
    # whereas Portfolio-Constrained Population 3 allows ONLY 1 (the first rejected setup on Day 2)!
    pcf = cf["portfolio_constrained"]
    assert cf["total_executable_counterfactuals"] >= 3
    assert pcf["executable_opportunities"] == 1
    assert pcf["conflict_breakdown"]["CONFLICTS_WITH_EXECUTED_TRADE"] >= 1
    assert pcf["conflict_breakdown"]["CONFLICTS_WITH_EARLIER_REJECTED_SETUP"] >= 1


def test_backtest_config_continuation_override_and_sacrificed_target_diagnostics() -> None:
    """Prove `BacktestConfig.continuation_mode` overrides strategy default `'none'`, flags `eventual_target_sacrificed`
    when `mfe_only` cuts a slow winner, and preserves the +1.5R target under `hold_protects_consolidation`."""
    setup_candles = [
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25075.0, "low": 25045.0, "close": 25070.0, "volume": 200},
    ]
    candles_consolidate_then_win = [
        {"time": _ts(2026, 10, 14, 9, 15), "open": 25010.0, "high": 25060.0, "low": 25000.0, "close": 25050.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 30), "open": 25050.0, "high": 25065.0, "low": 25045.0, "close": 25060.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 9, 45), "open": 25060.0, "high": 25075.0, "low": 25058.0, "close": 25070.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 0), "open": 25070.0, "high": 25082.0, "low": 25068.0, "close": 25080.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 15), "open": 25080.0, "high": 25087.0, "low": 25076.0, "close": 25084.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 30), "open": 25084.0, "high": 25088.0, "low": 25078.0, "close": 25085.0, "volume": 100},
        {"time": _ts(2026, 10, 14, 10, 45), "open": 25085.0, "high": 25220.0, "low": 25084.0, "close": 25215.0, "volume": 100},
    ]

    # Strategy has default continuation_mode="none", overridden by BacktestConfig(continuation_mode="mfe_only")
    strat_a = OrbVersion2Strategy_FailedBreakouts_WF1()
    res_mfe = run_backtest_simulation(
        strategy=strat_a, strategy_id="strat_orb_v2_failed_wf1", strategy_name="S1_WF1", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_consolidate_then_win, setup_candles=setup_candles,
        config=BacktestConfig(
            initial_capital=1_000_000.0,
            target_rr=1.5,
            continuation_mode="mfe_only",
            continuation_window_bars=2,
            continuation_min_mfe_r=0.20,
        ),
    )
    assert len(res_mfe.trades) == 1
    t_mfe = res_mfe.trades[0]
    assert t_mfe.exit_reason == "NO_FOLLOW_THROUGH"
    assert t_mfe.diagnostics["continuation_mode_applied"] == "mfe_only"
    assert t_mfe.diagnostics["continuation_exit_triggered"] is True
    assert t_mfe.diagnostics["eventual_target_sacrificed"] is True
    assert res_mfe.config_snapshot["eventual_targets_sacrificed_count"] == 1

    # Now override with BacktestConfig(continuation_mode="hold_protects_consolidation"): protects slow consolidation!
    strat_b = OrbVersion2Strategy_FailedBreakouts_WF1()
    res_hold = run_backtest_simulation(
        strategy=strat_b, strategy_id="strat_orb_v2_failed_wf1", strategy_name="S1_WF1", strategy_version=1,
        instrument_key="NSE_INDEX|Nifty 50", symbol="NIFTY 50", timeframe="15m",
        start_date=date(2026, 10, 14), end_date=date(2026, 10, 14),
        candles=candles_consolidate_then_win, setup_candles=setup_candles,
        config=BacktestConfig(
            initial_capital=1_000_000.0,
            target_rr=1.5,
            continuation_mode="hold_protects_consolidation",
            continuation_window_bars=2,
            continuation_min_mfe_r=0.20,
        ),
    )
    assert len(res_hold.trades) == 1
    t_hold = res_hold.trades[0]
    assert t_hold.exit_reason == "TARGET"
    assert t_hold.diagnostics["continuation_mode_applied"] == "hold_protects_consolidation"
    assert t_hold.diagnostics["continuation_exit_triggered"] is False
    assert t_hold.diagnostics["eventual_target_sacrificed"] is False
    assert res_hold.config_snapshot["eventual_targets_sacrificed_count"] == 0

