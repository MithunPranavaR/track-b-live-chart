"""Phase 2.4 Unit Tests — Canonical 7-State Strategy Classification, Independent-Episode Audit,
Weekday-Chaining Detection, Kish N_eff, and Block-Bootstrap CIs.
"""
from __future__ import annotations

from datetime import date, timedelta

from app.strategy_evolution.scorecard_audit import (
    STRATEGY_CLASSIFICATION_STATES,
    audit_independent_episodes,
    classify_strategy_state,
)


def test_canonical_seven_states_and_never_drop_untested_or_blocked():
    assert set(STRATEGY_CLASSIFICATION_STATES) == {
        "KEEP",
        "WATCH",
        "DROP",
        "UNTESTED",
        "BLOCKED",
        "INSUFFICIENT_SAMPLE",
        "QUARANTINED",
    }

    # Zero trades + zero skips -> UNTESTED (NEVER DROP!)
    st, _ = classify_strategy_state(n_clean_trades=0, n_skips=0)
    assert st == "UNTESTED"

    # Zero trades + risk-budget skips -> BLOCKED (NEVER DROP!)
    st, _ = classify_strategy_state(n_clean_trades=0, n_skips=1216)
    assert st == "BLOCKED"

    # Zero clean trades + quarantined holdout trades -> QUARANTINED
    st, _ = classify_strategy_state(n_clean_trades=0, n_skips=0, n_quarantined_trades=50)
    assert st == "QUARANTINED"

    # Low sample -> INSUFFICIENT_SAMPLE
    st, _ = classify_strategy_state(n_clean_trades=14, independent_blocks=4)
    assert st == "INSUFFICIENT_SAMPLE"

    # Adequately tested failing strategy -> DROP
    st, _ = classify_strategy_state(n_clean_trades=281, independent_blocks=24)
    assert st == "DROP"

    # Exploratory lead -> WATCH
    st, _ = classify_strategy_state(n_clean_trades=172, is_watch_candidate=True, independent_blocks=12)
    assert st == "WATCH"

    # Passed all strict gates -> KEEP
    st, _ = classify_strategy_state(n_clean_trades=500, passed_strict_gates=True, independent_blocks=36)
    assert st == "KEEP"


def test_episode_audit_detects_weekday_chaining_and_uses_calendar_months():
    # Simulate 2 years of consecutive weekdays (like Index F&O intraday EMA pullback!)
    # Every trade is <= 3 days apart -> gap_days=5 chains all ~500 trades into 1 giant episode!
    dates: list[date] = []
    cur = date(2023, 1, 2)
    while cur <= date(2024, 12, 31):
        if cur.weekday() < 5:
            dates.append(cur)
        cur += timedelta(days=1)

    symbols = ["NIFTY50"] * len(dates)
    returns = [(-0.05 if i % 2 == 0 else 0.03) for i in range(len(dates))]

    res = audit_independent_episodes(dates=dates, symbols=symbols, returns_pct=returns, gap_days=5)
    assert res["raw_trades"] == len(dates)
    assert res["unique_instruments"] == 1
    assert res["gap_5d_algorithm"]["episode_count"] == 1
    assert res["gap_5d_algorithm"]["weekday_chaining_artifact_detected"] is True
    assert res["calendar_month_blocks"]["block_count"] == 24
    assert res["effective_independent_blocks"] == 24
    assert res["effective_sample_size_kish_neff"] > 20.0
    assert res["confidence_grade"] == "ADEQUATE_INDEPENDENT_BLOCKS"
    assert res["block_bootstrap_ci"]["ci95_low_pct"] is not None
    assert res["block_bootstrap_ci"]["ci95_high_pct"] is not None


def test_episode_audit_downgrades_confidence_when_trades_clustered_in_two_months():
    # 60 trades all inside 2 calendar months -> MUST be downgraded to LOW_CONFIDENCE!
    dates = [date(2024, 3, 4)] * 30 + [date(2024, 9, 10)] * 30
    symbols = [f"SYM{i}" for i in range(60)]
    returns = [1.5] * 30 + [-0.5] * 30

    res = audit_independent_episodes(dates=dates, symbols=symbols, returns_pct=returns, gap_days=5)
    assert res["raw_trades"] == 60
    assert res["effective_independent_blocks"] == 2
    assert res["effective_sample_size_kish_neff"] == 2.0
    assert res["confidence_grade"] == "LOW_CONFIDENCE_FEW_INDEPENDENT_BLOCKS"
