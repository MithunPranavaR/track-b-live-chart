"""Track D — Independent Price, Fill, 1H Aggregation, PIT Membership & Execution Parity Tests."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.main import app
from app.quant_research.intraday_data import aggregate_15m_to_1h_nse_session
from app.quant_research.intraday_execution import (
    calculate_nse_intraday_statutory_cost,
    round_to_nse_tick,
    simulate_orb_vwap_session_15m,
)

IST = ZoneInfo("Asia/Kolkata")


def _bar(td: date, h: int, m: int, o: float, hi: float, lo: float, c: float, v: int = 50_000) -> dict:
    return {
        "bar_start_ist": datetime(td.year, td.month, td.day, h, m, tzinfo=IST),
        "bar_start": datetime(td.year, td.month, td.day, h, m, tzinfo=IST),
        "open": o,
        "high": hi,
        "low": lo,
        "close": c,
        "volume": v,
    }


def test_nse_tick_rounding_and_intraday_statutory_cost_reconciliation():
    # Below ₹250 -> ₹0.01 tick; at/above ₹250 -> ₹0.05 tick with adverse rounding
    assert round_to_nse_tick(123.451, "BUY") == 123.46
    assert round_to_nse_tick(123.459, "SELL") == 123.45
    assert round_to_nse_tick(1000.01, "BUY") == 1000.05
    assert round_to_nse_tick(1000.04, "SELL") == 1000.00

    # Independent statutory cost check on ₹1,00,000 intraday buy & ₹1,01,000 sell (Upstox MIS)
    c = calculate_nse_intraday_statutory_cost(qty=100, entry_price=1000.0, exit_price=1010.0, broker="UPSTOX")
    # Brokerage = ₹20 buy + ₹20 sell = ₹40.00
    assert c["brokerage"] == 40.0
    # Sell-side STT = 0.025% of ₹101,000 = ₹25.25
    assert c["stt"] == 25.25
    # Buy-side stamp = 0.003% of ₹100,000 = ₹3.00
    assert c["stamp"] == 3.0
    # Total statutory cost ~ ₹83.75 (~8.38 bps)
    assert 80.0 < c["total_inr"] < 90.0
    assert abs(c["total_inr"] - (c["brokerage"] + c["stt"] + c["exchange_sebi_ipft"] + c["stamp"] + c["gst"])) <= 0.05


def test_1h_aggregation_nse_session_grid_and_missing_slot_flagging():
    td = date(2026, 11, 20)
    # Complete 09:15..10:00 (4 bars), INCOMPLETE 10:15..11:00 (missing 10:45!), plus closing 15:15 slot (1 bar)
    bars = [
        _bar(td, 9, 15, 100, 102, 99, 101, 1000),
        _bar(td, 9, 30, 101, 104, 100, 103, 2000),
        _bar(td, 9, 45, 103, 105, 102, 104, 1500),
        _bar(td, 10, 0, 104, 106, 103, 105, 2500),
        # 10:15 bucket missing 10:45!
        _bar(td, 10, 15, 105, 107, 104, 106, 1000),
        _bar(td, 10, 30, 106, 108, 105, 107, 1000),
        _bar(td, 11, 0, 107, 109, 106, 108, 1000),
        # Closing 15:15 slot
        _bar(td, 15, 15, 110, 111, 109.5, 110.5, 3000),
    ]
    h1 = aggregate_15m_to_1h_nse_session(bars)
    assert len(h1) == 3

    # Slot 0: 09:15 complete 4/4
    assert h1[0]["is_complete"] is True
    assert h1[0]["open"] == 100 and h1[0]["high"] == 106 and h1[0]["low"] == 99 and h1[0]["close"] == 105
    assert h1[0]["volume"] == 7000

    # Slot 1: 10:15 incomplete (missing 10:45 explicitly flagged — never forward-filled!)
    assert h1[1]["is_complete"] is False
    assert h1[1]["missing_sub_bars"] == ["10:45"]
    assert h1[1]["sub_bars_present"] == 3 and h1[1]["expected_sub_bars"] == 4

    # Slot 2: 15:15 closing 15m slot complete 1/1
    assert h1[2]["slot_type"] == "CLOSING_15M_SLOT"
    assert h1[2]["is_complete"] is True


def test_orb_vwap_15m_simulator_realism_partial_unfilled_gap_and_ambiguous_stop_first():
    td = date(2026, 11, 20)
    meds = {(9, 30): 10_000.0, (9, 45): 10_000.0}

    # Case 1: Same-candle stop & target ambiguity -> MUST resolve conservatively as STOP FIRST!
    bars_ambig = [
        _bar(td, 9, 15, 1000, 1010, 1000, 1008, 40_000),  # OR = [1000, 1010]
        _bar(td, 9, 30, 1008, 1015, 1007, 1012, 30_000),  # Signal bar: close 1012 > OR_high 1010, rvol 3x
        _bar(td, 9, 45, 1012.5, 1016, 1011, 1014, 50_000),  # Entry bar: next_open = 1012.5
        _bar(td, 10, 0, 1014, 1040, 995, 1030, 50_000),  # Hits BOTH stop (~1000) AND target (~1031)!
        _bar(td, 10, 15, 1030, 1035, 1028, 1032, 30_000),
        _bar(td, 15, 0, 1032, 1033, 1030, 1031, 30_000),
    ]
    r_amb = simulate_orb_vwap_session_15m(
        symbol="SYN_AMB", trade_date=td, session_bars=bars_ambig, prev_day_close=1000.0, slot_median_volumes=meds
    )
    assert r_amb is not None
    assert r_amb["same_candle_ambiguous"] is True
    assert r_amb["exit_reason"] == "AMBIGUOUS_CONSERVATIVE_STOP_FIRST"
    assert r_amb["fill_precision_label"] == "APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST"
    assert r_amb["net_pnl_inr"] < 0
    # Naive daily approximation would have called this a TARGET WIN -> positive parity overstatement gap!
    assert r_amb["parity_gap_pct"] > 0

    # Case 2: Next bar gaps > 1.5% above OR_high -> UNFILLED_GAP_EXCEEDS_LIMIT!
    bars_chase = [
        _bar(td, 9, 15, 1000, 1010, 1000, 1008, 40_000),
        _bar(td, 9, 30, 1008, 1015, 1007, 1012, 30_000),
        _bar(td, 9, 45, 1030.0, 1035, 1028, 1032, 50_000),  # +1.98% above OR_high 1010!
        _bar(td, 10, 0, 1032, 1034, 1030, 1031, 30_000),
        _bar(td, 10, 15, 1031, 1033, 1029, 1030, 30_000),
        _bar(td, 15, 0, 1030, 1032, 1028, 1031, 30_000),
    ]
    r_ch = simulate_orb_vwap_session_15m(
        symbol="SYN_CHASE", trade_date=td, session_bars=bars_chase, prev_day_close=1000.0, slot_median_volumes=meds
    )
    assert r_ch is not None and r_ch["outcome"] == "UNFILLED_GAP_EXCEEDS_LIMIT"

    # Case 3: Thin execution bar volume -> PARTIAL_FILL (5% volume participation cap!)
    bars_part = [
        _bar(td, 9, 15, 1000, 1010, 1000, 1008, 40_000),
        _bar(td, 9, 30, 1008, 1015, 1007, 1012, 30_000),
        _bar(td, 9, 45, 1012.5, 1016, 1011, 1014, 500),  # 5% of 500 = 25 shares < desired ~98 shares!
        _bar(td, 10, 0, 1014, 1035, 1013, 1034, 40_000),  # Hits target cleanly
        _bar(td, 10, 15, 1034, 1036, 1032, 1035, 30_000),
        _bar(td, 15, 0, 1035, 1036, 1034, 1035, 30_000),
    ]
    r_pt = simulate_orb_vwap_session_15m(
        symbol="SYN_PART", trade_date=td, session_bars=bars_part, prev_day_close=1000.0, slot_median_volumes=meds
    )
    assert r_pt is not None
    assert r_pt["outcome"] == "PARTIAL_FILL"
    assert r_pt["filled_qty"] == 25 and r_pt["filled_qty"] < r_pt["desired_qty"]

    # Case 4: Gap through stop -> exit fills at bar OPEN (worse than stop price!)
    bars_gap = [
        _bar(td, 9, 15, 1000, 1010, 1000, 1008, 40_000),
        _bar(td, 9, 30, 1008, 1015, 1007, 1012, 30_000),
        _bar(td, 9, 45, 1012.5, 1016, 1011, 1014, 50_000),
        _bar(td, 10, 0, 980.0, 985, 978, 982, 50_000),  # Opens at 980 — well below stop ~1000!
        _bar(td, 10, 15, 982, 986, 980, 984, 30_000),
        _bar(td, 15, 0, 984, 986, 982, 985, 30_000),
    ]
    r_gp = simulate_orb_vwap_session_15m(
        symbol="SYN_GAP", trade_date=td, session_bars=bars_gap, prev_day_close=1000.0, slot_median_volumes=meds
    )
    assert r_gp is not None
    assert r_gp["gap_through_stop"] is True
    assert r_gp["exit_reason"] == "GAP_THROUGH_STOP"
    assert r_gp["exit_price"] <= 980.0


def test_live_track_d_integrity_api_and_pit_experiment_v4():
    client = TestClient(app)

    r = client.get("/api/nse-swing/quant-lab/track-d-integrity")
    assert r.status_code == 200
    d = r.json()

    # 1. PIT 10-index constituent registry
    pit = d["pit_universe"]
    assert pit["indices_configured"] == 10
    assert pit["total_session_reconciliation_rows"] == 7610
    assert pit["total_membership_intervals_persisted"] >= 800
    assert pit["direct_monthly_files_parsed"] >= 180
    assert pit["historical_removed_members_discovered"] >= 100
    assert pit["removed_member_daily_bars_audit"]["fetched_ok"] >= 100

    # 2. Instrument Identity Master & explicit 3 REIT accounting
    inst = d["instrument_identity_audit"]
    assert inst["universe_501_reconciled"] == 501
    assert inst["universe_rr_reit_excluded"] == ["BAGMANE", "BIRET", "EMBASSY"]
    assert inst["universe_renames_matched_count"] >= 50

    # 3. Genuine 15m OHLCV coverage & 1H aggregation
    i15 = d["intraday_15m_summary"]
    assert i15["symbols_with_15m_bars"] >= 480
    assert i15["total_15m_bars_persisted"] >= 800_000
    assert i15["duplicate_15m_candles_in_db"] == 0
    assert i15["invalid_ohlc_bars_in_db"] == 0
    assert i15["valid_complete_1h_bars_built"] >= 150_000

    # 4. Genuine 15m ORB/VWAP Execution Parity Report
    orb = d["orb_vwap_parity"]["summary"]
    assert orb["filled_trades"] >= 500
    assert orb["fill_precision_label"] == "APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST"
    assert orb["execution_parity_gap_pct"] is not None

    # 5. Corporate Actions Adjustment Audit
    ca = d["corporate_action_audit"]
    assert ca["total_corporate_action_events_in_window"] >= 1000
    assert ca["splits_and_bonuses_tested_count"] >= 4
    assert ca["splits_and_bonuses_continuous_count"] == ca["splits_and_bonuses_tested_count"]

    # 6. Before vs After PIT Backtest Comparison (v3 vs v4) + 501 frozen forward signals preserved!
    cmp = d["pit_backtest_comparison"]
    assert cmp["before_experiment_id"] is not None and cmp["after_experiment_id"] is not None
    assert cmp["before_experiment_id"] != cmp["after_experiment_id"]
    assert len(cmp["rows"]) == 22
    assert cmp["after_data_depth"]["point_in_time_constituents_available"] is True
    assert cmp["after_data_depth"]["pit_excluded_late_entrant_stock_days"] > 10_000
    assert cmp["after_data_depth"]["pit_included_removed_member_stock_days"] > 10_000

    # 7. Track B 3-REIT explicit accounting + 501 frozen forward paper signals untouched
    r_cov = client.get("/api/nse-swing/quant-lab/delivery-coverage")
    assert r_cov.status_code == 200
    assert len(r_cov.json()["summary"].get("non_equity_or_no_bars_accounting", [])) == 3

    r_ov = client.get("/api/nse-swing/quant-lab/overview")
    assert r_ov.status_code == 200
    assert r_ov.json()["forward_log"]["total_rows"] == 501
