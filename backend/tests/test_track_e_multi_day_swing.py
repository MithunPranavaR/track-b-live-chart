"""Track E Backend Tests: Multi-Day (1-5 Session) Swing Execution, Effective-Dated Costs,
Portfolio Constraints, Prohibited Strategy Guards & Immutable PostgreSQL Verification."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.quant_research.swing_execution import (
    EXECUTION_MODE,
    PROHIBITED_EXECUTABLE_METHODS,
    assert_permitted_strategy_spec,
    circular_block_bootstrap_mean,
    simulate_multi_day_position_1_to_5_sessions,
)
from app.quant_research.track_e_audit import compute_effective_dated_swing_trade_cost


def test_prohibited_strategies_blocked_strictly():
    for bad in PROHIBITED_EXECUTABLE_METHODS:
        with pytest.raises(ValueError):
            assert_permitted_strategy_spec((bad,))
    # Permitted combination passes cleanly
    assert_permitted_strategy_spec(
        ("breakout_confirmation", "delivery_buying", "intraday_15m_orb_confirmation", "intraday_vwap_confirmation")
    )


def test_effective_dated_cost_schedules_statutory_vs_friction_and_intraday_vs_delivery():
    # Pre-Apr 2024 vs Oct 2024 vs Mar 2026+ NSE effective-dated txn fee separation
    c_old = compute_effective_dated_swing_trade_cost(
        quantity=100,
        raw_entry_price=1000.0,
        raw_exit_price=1020.0,
        entry_date=date(2024, 1, 15),
        exit_date=date(2024, 1, 18),
        broker_profile="UPSTOX",
        cost_scenario="BASE",
        entry_bar_value_inr=10_000_000.0,
        exit_bar_value_inr=10_000_000.0,
    )
    c_new = compute_effective_dated_swing_trade_cost(
        quantity=100,
        raw_entry_price=1000.0,
        raw_exit_price=1020.0,
        entry_date=date(2026, 11, 2),
        exit_date=date(2026, 11, 5),
        broker_profile="UPSTOX",
        cost_scenario="BASE",
        entry_bar_value_inr=10_000_000.0,
        exit_bar_value_inr=10_000_000.0,
    )
    assert c_old.settlement_type == "CNC_DELIVERY_OVERNIGHT"
    assert c_new.settlement_type == "CNC_DELIVERY_OVERNIGHT"
    assert c_old.nse_txn_inr > c_new.nse_txn_inr  # 0.00345% pre-Apr 2024 > 0.0030699% Mar 2026+
    assert c_new.dp_charges_inr == 23.60
    assert c_new.statutory_total_inr > 0 and c_new.friction_total_inr > 0
    assert abs((c_new.statutory_total_inr + c_new.friction_total_inr) - c_new.all_in_cost_inr) < 0.05

    # Day-1 same-day exit uses NSE intraday settlement (₹0 DP, 0.025% sell-only STT)
    c_day1 = compute_effective_dated_swing_trade_cost(
        quantity=100,
        raw_entry_price=1000.0,
        raw_exit_price=985.0,
        entry_date=date(2026, 11, 2),
        exit_date=date(2026, 11, 2),
        broker_profile="UPSTOX",
        cost_scenario="BASE",
        entry_bar_value_inr=10_000_000.0,
        exit_bar_value_inr=10_000_000.0,
    )
    assert c_day1.settlement_type == "INTRADAY_SAME_DAY"
    assert c_day1.dp_charges_inr == 0.0
    assert c_day1.stt_inr < c_new.stt_inr * 0.2

    # Conservative cost scenario strictly exceeds Base friction
    c_cons = compute_effective_dated_swing_trade_cost(
        quantity=100,
        raw_entry_price=1000.0,
        raw_exit_price=1020.0,
        entry_date=date(2026, 11, 2),
        exit_date=date(2026, 11, 5),
        broker_profile="UPSTOX",
        cost_scenario="CONSERVATIVE",
        entry_bar_value_inr=10_000_000.0,
        exit_bar_value_inr=10_000_000.0,
        gap_through_stop=True,
    )
    assert c_cons.friction_total_inr > c_new.friction_total_inr * 2.0


def test_multi_day_swing_overnight_gaps_forced_session5_partial_fill_ca_and_ambiguous():
    def _bar(ts_str: str, hhmm: str, o: float, h: float, l: float, c: float, v: int = 50000):
        return {
            "bar_start_ist_str": ts_str,
            "hhmm": hhmm,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
        }

    # Case 1: Overnight hold through Day 1 & Day 2 -> Day 3 overnight GAP_THROUGH_STOP + cash dividend TSR credited!
    r_gap = simulate_multi_day_position_1_to_5_sessions(
        symbol="RELIANCE",
        sector_bucket="ENERGY",
        signal_date=date(2026, 11, 2),
        signal_ts_ist="2026-11-02 09:45 IST",
        trigger_ts_ist="2026-11-02 09:45 IST",
        order_ts_ist="2026-11-02 10:00 IST",
        entry_date=date(2026, 11, 2),
        raw_entry_price=1000.0,
        trigger_ref_price=998.0,
        stop_price=985.0,
        target_price=1030.0,
        requested_qty=50,
        entry_bar_volume=800,  # 5% = 40 shares -> PARTIAL_FILL!
        entry_bar_open=1000.0,
        entry_bar_high=1005.0,
        entry_bar_low=995.0,
        entry_bar_close=1003.0,
        entry_session_remaining_15m=[_bar("2026-11-02 15:00 IST", "15:00", 1002.0, 1008.0, 999.0, 1006.0)],
        subsequent_sessions=[
            {
                "trade_date": date(2026, 11, 3),
                "daily_bar": {"open": 1005.0, "high": 1015.0, "low": 998.0, "close": 1010.0, "volume": 500000},
                "bars_15m": [_bar("2026-11-03 09:15 IST", "09:15", 1005.0, 1012.0, 1000.0, 1009.0)],
                "corporate_actions": [{"event_type": "interim_dividend", "cash_dividend_per_share": 5.0}],
            },
            {
                "trade_date": date(2026, 11, 4),
                "daily_bar": {"open": 970.0, "high": 975.0, "low": 965.0, "close": 968.0, "volume": 800000},
                "bars_15m": [_bar("2026-11-04 09:15 IST", "09:15", 970.0, 974.0, 965.0, 969.0)],
                "corporate_actions": [],
            },
        ],
        cost_scenario="BASE",
    )
    assert r_gap["fill_status"] == "PARTIAL_FILL"
    assert r_gap["filled_qty"] == 40
    assert r_gap["holding_sessions"] == 3
    assert r_gap["overnight_gaps_count"] == 2
    assert r_gap["exit_reason"] == "OVERNIGHT_GAP_THROUGH_STOP"
    assert r_gap["raw_exit_price"] == 970.0
    assert r_gap["cash_dividend_tsr_inr"] == 200.0  # 40 shares * ₹5
    assert r_gap["settlement_type"] == "CNC_DELIVERY_OVERNIGHT"

    # Case 2: Position survives all 5 sessions -> FORCED_EXIT_SESSION_5_MAX_HOLD at Day 5 15:00 IST!
    sub_5 = [
        {
            "trade_date": date(2026, 11, 3 + i),
            "daily_bar": {"open": 1005.0, "high": 1015.0, "low": 995.0, "close": 1012.0, "volume": 500000},
            "bars_15m": [
                _bar(f"2026-11-0{3+i} 09:15 IST", "09:15", 1005.0, 1012.0, 998.0, 1009.0),
                _bar(f"2026-11-0{3+i} 15:00 IST", "15:00", 1010.0, 1016.0, 1006.0, 1014.0),
            ],
            "corporate_actions": [],
        }
        for i in range(4)
    ]
    r_s5 = simulate_multi_day_position_1_to_5_sessions(
        symbol="TCS",
        sector_bucket="IT",
        signal_date=date(2026, 11, 2),
        signal_ts_ist="2026-11-02 09:45 IST",
        trigger_ts_ist="2026-11-02 09:45 IST",
        order_ts_ist="2026-11-02 10:00 IST",
        entry_date=date(2026, 11, 2),
        raw_entry_price=1000.0,
        trigger_ref_price=998.0,
        stop_price=980.0,
        target_price=1040.0,
        requested_qty=20,
        entry_bar_volume=10000,
        entry_bar_open=1000.0,
        entry_bar_high=1004.0,
        entry_bar_low=997.0,
        entry_bar_close=1002.0,
        entry_session_remaining_15m=[_bar("2026-11-02 15:00 IST", "15:00", 1002.0, 1005.0, 998.0, 1004.0)],
        subsequent_sessions=sub_5,
        cost_scenario="BASE",
    )
    assert r_s5["fill_status"] == "FULL_FILL"
    assert r_s5["holding_sessions"] == 5
    assert r_s5["overnight_gaps_count"] == 4
    assert r_s5["exit_reason"] == "FORCED_EXIT_SESSION_5_MAX_HOLD"
    assert r_s5["raw_exit_price"] == 1014.0

    # Case 3: Ambiguous same-candle stop+target touch -> conservative STOP_FIRST
    r_amb = simulate_multi_day_position_1_to_5_sessions(
        symbol="INFY",
        sector_bucket="IT",
        signal_date=date(2026, 11, 2),
        signal_ts_ist="2026-11-02 09:45 IST",
        trigger_ts_ist="2026-11-02 09:45 IST",
        order_ts_ist="2026-11-02 10:00 IST",
        entry_date=date(2026, 11, 2),
        raw_entry_price=1000.0,
        trigger_ref_price=998.0,
        stop_price=990.0,
        target_price=1020.0,
        requested_qty=20,
        entry_bar_volume=10000,
        entry_bar_open=1000.0,
        entry_bar_high=1004.0,
        entry_bar_low=997.0,
        entry_bar_close=1001.0,
        entry_session_remaining_15m=[_bar("2026-11-02 11:00 IST", "11:00", 1002.0, 1025.0, 985.0, 1015.0)],
        subsequent_sessions=[],
        cost_scenario="BASE",
    )
    assert r_amb["same_candle_ambiguous"] is True
    assert r_amb["exit_reason"] == "AMBIGUOUS_CONSERVATIVE_STOP_FIRST"
    assert r_amb["holding_sessions"] == 1
    assert r_amb["settlement_type"] == "INTRADAY_SAME_DAY"

    # Case 4: Deterministic block bootstrap sanity
    b = circular_block_bootstrap_mean([0.1, -0.2, 0.05, -0.1, 0.02] * 10, block_length=5, n_resamples=200, seed=42)
    assert b["n_days"] == 50
    assert b["ci95_low_pct"] is not None and b["ci95_high_pct"] is not None


def test_live_track_e_api_and_tracks_a_through_d_preserved():
    client = TestClient(app)

    r = client.get("/api/nse-swing/quant-lab/track-e-swing")
    assert r.status_code == 200
    d = r.json()
    assert d["execution_mode"] == EXECUTION_MODE
    assert d["db_persistence"]["experiments_persisted"] >= 20
    assert d["db_persistence"]["trades_persisted"] >= 100
    assert d["db_persistence"]["equity_points_persisted"] >= 1000

    # Verify Track D 8-point reconciliation populated cleanly
    r8 = d["data_coverage_audit"]["track_d_reconciliation_8_points"]
    assert r8["1_membership_interval_discrepancy"]["final_report_and_postgresql_count"] == 857
    assert r8["2_nifty_next_50_unreconciled_116"]["unreconciled_sessions"] == 116
    assert r8["3_nifty_metal_unreconciled_344"]["unreconciled_sessions"] == 344
    assert r8["4_removed_delisted_11_without_ohlcv"]["unrecovered_genuine_delisted_or_merged_count"] == 4
    assert r8["8_corporate_actions_exhaustive_split_bonus_audit"]["exhaustive_continuous_adjusted"] == 78

    # Verify Track E portfolio parity & walk-forward reports populated & multi-day overnight trades occurred
    exps = d["portfolio_report"]["experiments"]
    assert len(exps) >= 20
    assert any(e["overnight_trades_count"] > 0 for e in exps)
    assert any(e["holding_period_path_counts"].get("5d", 0) > 0 for e in exps)
    assert d["portfolio_report"]["engineering_verdict"] == "ENGINEERING_GO"
    assert d["walk_forward_results"]["purge_gap_sessions"] == 5
    assert d["walk_forward_results"]["total_trials_evaluated"] == len(exps)

    # Verify Tracks A-D immutable experiments & 501 frozen forward signals untouched!
    r_ov = client.get("/api/nse-swing/quant-lab/overview")
    assert r_ov.status_code == 200
    assert r_ov.json()["forward_log"]["total_rows"] == 501

    r_cov = client.get("/api/nse-swing/quant-lab/delivery-coverage")
    assert r_cov.status_code == 200
    assert r_cov.json()["experiments_count"] == 4
