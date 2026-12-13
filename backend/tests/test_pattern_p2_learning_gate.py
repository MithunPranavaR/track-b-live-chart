"""P2 Unit Tests: No-lookahead trade simulation, date-clustered bootstrap, BH-FDR gate, EB shrinkage & n<30 suppression."""
from __future__ import annotations

from datetime import date, timedelta

from app.pattern_event_intel.learning_engine import (
    benjamini_hochberg_fdr,
    date_clustered_bootstrap_test,
    evaluate_pattern_learning_gate,
)
from app.pattern_event_intel.pattern_config import MIN_HIT_RATE_DISPLAY_N, MIN_OOS_N, SHRINKAGE_K
from app.pattern_event_intel.pattern_engine import Bar, simulate_pattern_trade


def test_p2_no_lookahead_next_bar_open_entry_and_stop_first_ambiguity():
    # Confirmation bar idx=0 closes at 105; next bar idx=1 opens at 108 (gap up!) -> entry MUST be 108.0, NOT 105.0!
    bars = [
        Bar(time="2026-10-01", open=100.0, high=106.0, low=99.0, close=105.0, volume=200_000),
        Bar(time="2026-10-02", open=108.0, high=112.0, low=107.0, close=111.0, volume=150_000),
        # Bar idx=2 touches BOTH stop (100) AND target (120) -> conservative stop-first MUST win!
        Bar(time="2026-10-05", open=111.0, high=122.0, low=98.0, close=118.0, volume=180_000),
        Bar(time="2026-10-06", open=118.0, high=125.0, low=117.0, close=124.0, volume=160_000),
    ]
    sim = simulate_pattern_trade(
        direction="BULLISH",
        bars=bars,
        conf_idx=0,
        invalidation_level=100.0,
        measured_target=120.0,
        timeframe="1D",
    )
    assert sim is not None
    assert sim["entry_date"] == date(2026, 10, 2)
    assert sim["entry_price"] == 108.0  # Strictly next-bar open, zero lookahead!
    assert sim["exit_reason"] == "STOP"
    assert sim["exit_price"] == 100.0
    assert sim["target_before_stop"] is False
    assert sim["r_multiple"] == -1.0


def test_p2_timeframe_time_stops_15m_eod_1h_2d_1d_5d_1w_2w():
    # 15M time-stop: exits at end of entry session (same date), NOT next day!
    m15 = [
        Bar(time="2026-10-01T09:15:00+05:30", open=100, high=102, low=99, close=101, volume=50_000),
        Bar(time="2026-10-01T09:30:00+05:30", open=102, high=103, low=101, close=102.5, volume=50_000),
        Bar(time="2026-10-01T15:15:00+05:30", open=102.5, high=104, low=102, close=103.5, volume=50_000),
        Bar(time="2026-10-02T09:15:00+05:30", open=110, high=115, low=109, close=114, volume=50_000),
    ]
    s15 = simulate_pattern_trade(direction="BULLISH", bars=m15, conf_idx=0, invalidation_level=95.0, measured_target=120.0, timeframe="15M")
    assert s15 is not None
    assert s15["exit_date"] == date(2026, 10, 1)
    assert s15["exit_price"] == 103.5
    assert s15["exit_reason"] == "TIME_STOP"

    # 1W time-stop: 2 weekly bars (10 NSE trading sessions)
    w_bars = [
        Bar(time="2026-09-18", open=100, high=105, low=98, close=104, volume=1_000_000),
        Bar(time="2026-09-25", open=105, high=108, low=103, close=107, volume=1_000_000),
        Bar(time="2026-10-02", open=107, high=110, low=106, close=109, volume=1_000_000),
        Bar(time="2026-10-09", open=109, high=125, low=108, close=124, volume=1_000_000),
    ]
    s1w = simulate_pattern_trade(direction="BULLISH", bars=w_bars, conf_idx=0, invalidation_level=95.0, measured_target=130.0, timeframe="1W")
    assert s1w is not None
    assert s1w["entry_price"] == 105.0
    assert s1w["exit_date"] == date(2026, 10, 2)
    assert s1w["exit_price"] == 109.0
    assert s1w["time_stop_bars"] == 2


def test_p2_date_clustered_bootstrap_and_strict_gate_logic():
    # 1. Negative OOS excess (e.g. V-Bottom -1.78%) MUST be NO_EDGE even with n_oos=200
    d0 = date(2026, 1, 5)
    neg_pairs = [(d0 + timedelta(days=i), -1.78 + (i % 5 - 2) * 0.2) for i in range(200)]
    boot_neg = date_clustered_bootstrap_test(neg_pairs, n_resamples=500, seed=42)
    assert boot_neg["mean_excess_pct"] < 0
    assert boot_neg["ci_low_pct"] < 0
    gate_neg = evaluate_pattern_learning_gate(
        n_oos=200,
        oos_directional_mean_excess=boot_neg["mean_excess_pct"],
        bootstrap_ci_low=boot_neg["ci_low_pct"],
        bh_fdr_q=boot_neg["p_value"],
    )
    assert gate_neg == "NO_EDGE"

    # 2. Insufficient OOS sample (n_oos=50 < 100) MUST be INSUFFICIENT_DATA even if positive!
    small_pos = [(d0 + timedelta(days=i), +2.5) for i in range(50)]
    boot_sm = date_clustered_bootstrap_test(small_pos, n_resamples=500, seed=42)
    gate_sm = evaluate_pattern_learning_gate(
        n_oos=50,
        oos_directional_mean_excess=boot_sm["mean_excess_pct"],
        bootstrap_ci_low=boot_sm["ci_low_pct"],
        bh_fdr_q=0.01,
    )
    assert gate_sm == "INSUFFICIENT_DATA"

    # 3. Genuine strong positive OOS across 150 distinct dates passing BH-FDR (288 hypotheses) -> ELIGIBLE_FOR_VALIDATION
    strong_pos = [(d0 + timedelta(days=i), +1.5 + (i % 3) * 0.2) for i in range(150)]
    boot_sp = date_clustered_bootstrap_test(strong_pos, n_resamples=1000, seed=42)
    assert boot_sp["ci_low_pct"] > 0
    q_map = benjamini_hochberg_fdr([("strong_pat|1D|BULLISH", boot_sp["p_value"])], total_hypotheses=288)
    assert q_map["strong_pat|1D|BULLISH"] <= 0.10
    gate_sp_pass = evaluate_pattern_learning_gate(
        n_oos=150,
        oos_directional_mean_excess=boot_sp["mean_excess_pct"],
        bootstrap_ci_low=boot_sp["ci_low_pct"],
        bh_fdr_q=q_map["strong_pat|1D|BULLISH"],
    )
    assert gate_sp_pass == "ELIGIBLE_FOR_VALIDATION"
    # Same excess failing BH-FDR (q=0.25 > 0.10) -> NO_EDGE
    assert evaluate_pattern_learning_gate(
        n_oos=150,
        oos_directional_mean_excess=boot_sp["mean_excess_pct"],
        bootstrap_ci_low=boot_sp["ci_low_pct"],
        bh_fdr_q=0.25,
    ) == "NO_EDGE"


def test_p2_empirical_bayes_shrinkage_k30_and_n_lt_30_suppression():
    # Same-stock n=1 with 100% raw hit rate, universe prior 48% -> shrunk = (1*1.0 + 30*0.48)/31 = 0.4968
    n_s, x_s, x_u = 1, 1.0, 0.48
    shrunk = round((n_s * x_s + SHRINKAGE_K * x_u) / (n_s + SHRINKAGE_K), 4)
    assert abs(shrunk - 0.4968) < 0.001
    assert n_s < MIN_HIT_RATE_DISPLAY_N
    assert MIN_OOS_N == 100


def test_p2_outcome_evaluator_includes_failed_post_confirmation_trades_no_survivorship_bias():
    """Confirming a Double Bottom that immediately fails 2 bars later MUST STILL be logged as a STOP loss!"""
    from app.pattern_event_intel.pattern_engine import evaluate_historical_pattern_outcomes

    # Build 45 warm-up bars + Double Bottom (W) spanning 16 bars (>= 15D P3 min_dur), confirming above neckline ~114, then crashing below 100!
    seq = [122.0] * 26 + [
        120, 117, 114, 110, 106, 103, 100,                 # drop to L1=100 (idx 32)
        102, 104, 106, 108, 110, 112, 113, 114,            # rally to neckline=114 (idx 40)
        112, 110, 108, 106, 104, 102, 101.5, 100.8,        # retest L2=100.8 (idx 48, span=16 >= 15, confirmed at idx 50)
        103, 106, 109, 112, 116,                           # idx 53 confirms strictly above neckline 114.57!
        115, 96, 95, 94, 93, 92, 91, 90, 90, 90, 90, 90,   # immediate crash -> STOP loss!
    ]
    bars = []
    cur = date(2025, 1, 2)
    for c in seq:
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        bars.append(Bar(time=cur.isoformat(), open=c, high=c * 1.005, low=c * 0.995, close=c, volume=100_000))
        cur += timedelta(days=1)

    outs = evaluate_historical_pattern_outcomes(
        symbol="SYN_FAIL_W",
        instrument_id=None,
        daily_bars=bars,
        step_sessions=1,
        timeframes=("1D",),
    )
    w_outs = [o for o in outs if o["pattern_id"] == "double_bottom_w"]
    assert w_outs, "Double Bottom that failed post-confirmation was dropped (survivorship bias)!"
    assert w_outs[0]["confirmed_date"] == date.fromisoformat(bars[53].time)
    assert w_outs[0]["entry_date"] == date.fromisoformat(bars[54].time)
    assert w_outs[0]["exit_reason"] == "STOP"
    assert w_outs[0]["trade_return_pct"] < 0

