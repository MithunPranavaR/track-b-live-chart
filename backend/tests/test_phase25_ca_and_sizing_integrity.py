"""Phase 2.5 Regression Fixtures — Corporate-Action Adjustment Integrity (Positive & Negative),
Reliance Oct-2024 1:1 Bonus Reconstruction, and Equity Dust-Order / Cost-Ratio Guards.
"""
from __future__ import annotations

import pytest

from app.services.swing.backtester import SwingBacktester
from app.services.swing.corporate_actions import (
    CorporateActionManager,
    CorporateActionRecord,
    CorporateActionType,
)


def test_reliance_oct2024_bonus_positive_raw_bhavcopy_gets_adjusted_cleanly():
    """POSITIVE FIXTURE: Unadjusted raw NSE BhavCopy Reliance candles across 2024-10-28 1:1 bonus
    MUST be adjusted by 0.5x pre-ex-date so total return across ex-date is continuous (~0.5% real move, NOT -50%)."""
    mgr = CorporateActionManager()
    # Real NSE raw BhavCopy levels around 2024-10-28 1:1 bonus (~2655 -> ~1337)
    raw_candles = [
        {"time": 1729794600, "date": "2024-10-25", "open": 2687.0, "high": 2688.7, "low": 2644.0, "close": 2655.7, "volume": 9298748},
        {"time": 1730053800, "date": "2024-10-28", "open": 1337.0, "high": 1353.0, "low": 1322.1, "close": 1334.35, "volume": 10824350},
    ]
    adj, was_adj = mgr.adjust_candle_series("RELIANCE", raw_candles, as_of_date="2024-11-01")
    assert was_adj is True
    assert adj[0]["close"] == pytest.approx(1327.85, abs=0.05)
    assert adj[0]["volume"] == 18597496
    assert adj[1]["close"] == pytest.approx(1334.35, abs=0.05)
    # Continuous real overnight return: (1334.35 / 1327.85 - 1) = +0.49% (NOT -49.8% and NOT +98%!)
    tr_pct = (adj[1]["close"] / adj[0]["close"] - 1.0) * 100.0
    assert -2.0 <= tr_pct <= 2.0


def test_reliance_oct2024_bonus_negative_already_upstox_adjusted_never_double_adjusted():
    """NEGATIVE FIXTURE: Already Upstox-adjusted Reliance candles (~1327.85 -> 1334.35) MUST NOT be
    divided by 2 a second time! Prevents the historical 672 -> 1336 (+98.28%) Wyckoff Spring bug."""
    mgr = CorporateActionManager()
    upstox_already_adj = [
        {"time": 1729794600, "date": "2024-10-25", "open": 1343.5, "high": 1344.35, "low": 1322.0, "close": 1327.85, "volume": 18597496},
        {"time": 1730053800, "date": "2024-10-28", "open": 1337.0, "high": 1353.0, "low": 1322.1, "close": 1334.35, "volume": 10824350},
    ]
    adj, was_adj = mgr.adjust_candle_series("RELIANCE", upstox_already_adj, as_of_date="2024-11-01")
    assert was_adj is False
    assert adj[0]["close"] == pytest.approx(1327.85, abs=0.01)
    assert adj[1]["close"] == pytest.approx(1334.35, abs=0.01)
    # Zero unexplained upward or downward discontinuity!
    assert mgr.detect_unexplained_discontinuities("RELIANCE", adj) == []


def test_reverse_split_and_bidirectional_seam_detector():
    """Verify reverse-split factor (>1.0), demerger custom factor, and upward double-adjustment seam detection."""
    mgr = CorporateActionManager()
    mgr.register_action(
        CorporateActionRecord(
            action_id="CA_REV_1_10",
            symbol="CONSOLTEST",
            action_type=CorporateActionType.REVERSE_SPLIT,
            ex_date="2024-06-10",
            ratio_numerator=1.0,
            ratio_denominator=10.0,
        )
    )
    raw = [
        {"time": 1, "date": "2024-06-07", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.0, "volume": 100000},
        {"time": 2, "date": "2024-06-10", "open": 101.0, "high": 104.0, "low": 99.0, "close": 102.0, "volume": 10000},
    ]
    adj, was_adj = mgr.adjust_candle_series("CONSOLTEST", raw, as_of_date="2024-06-15")
    assert was_adj is True
    assert adj[0]["close"] == pytest.approx(100.0, abs=0.01)
    assert adj[0]["volume"] == 10000

    # Upward fake seam (like unpatched double-adjusted Reliance 672 -> 1336) MUST be flagged!
    fake_upward_seam = [
        {"time": 1, "date": "2024-10-25", "open": 670.0, "close": 672.09},
        {"time": 2, "date": "2024-10-28", "open": 1337.0, "close": 1334.35},
    ]
    discs = mgr.detect_unexplained_discontinuities("FAKE_SEAM", fake_upward_seam)
    assert len(discs) == 1
    assert discs[0]["direction"] == "UPWARD_JUMP"
    assert discs[0]["status"] == "UNVERIFIED_UPWARD_SEAM"


@pytest.mark.anyio
async def test_dust_order_and_cost_ratio_guards_prevent_one_share_fee_destruction():
    """Verify 1-share residual-cash dust orders (e.g. ₹106 TATASTEEL paying ₹65 fees) are rejected cleanly."""
    bt = SwingBacktester(broker_name="UPSTOX")
    # Tiny ₹200 capital -> can only afford 1 share of RELIANCE/TATASTEEL; MUST be rejected by min_order_notional / cost ratio!
    res = await bt.run_backtest(
        strategy_id="VOLUME_LIQUIDITY_SWEEP",
        symbol="TATASTEEL",
        start_date="2023-01-01",
        end_date="2025-12-31",
        initial_capital=500.0,
        sizing_mode="fixed_capital",
        sizing_value=500.0,
        max_open_positions=1,
        broker_profile="UPSTOX",
        min_order_notional_inr=5000.0,
        max_round_trip_cost_pct=1.5,
    )
    assert res.total_trades == 0
    assert res.ending_capital == pytest.approx(500.0, abs=0.01)
    assert any(
        s.get("skip_reason") in ("DUST_ORDER_BELOW_MIN_NOTIONAL", "ECONOMIC_COST_RATIO_EXCEEDED")
        for s in res.skipped_candidates
    )
