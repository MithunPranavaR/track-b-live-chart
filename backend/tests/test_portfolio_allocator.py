"""Comprehensive Unit & Regression Tests for Systematic Portfolio Allocator.

Verifies:
- Capital scaling across ₹1L, ₹2.5L, ₹5L, and ₹10L starting capital
- Exact integer share sizing conforming to 0.5% risk budget and single stock caps
- Binding constraints: POSITION_LIMIT_REACHED, INSUFFICIENT_UNRESERVED_CASH, SECTOR_CAP_EXCEEDED
- UNCLASSIFIED sector fallback cap
- Deterministic deduplication across multiple strategy signals for the same ticker
- Zero-signal safe cash preservation
"""
import pytest
from app.services.swing.portfolio_allocator import (
    HoldingPeriodMode,
    PortfolioAllocator,
    PortfolioConfig,
)
from app.services.swing.strategies import SwingSignal


def _create_signal(symbol: str, strategy_id: str, entry: float, stop: float, target: float, score: float = 80.0) -> SwingSignal:
    return SwingSignal(
        signal_id=f"SIG_{symbol}_{strategy_id}",
        strategy_id=strategy_id,
        strategy_name=f"Strategy {strategy_id}",
        symbol=symbol,
        instrument_key=f"NSE_EQ|{symbol}",
        signal_date="2026-03-02",
        candle_time=1772409600,
        action="BUY",
        entry_price=entry,
        stop_loss=stop,
        target_price=target,
        planned_rr=round((target - entry) / max(0.01, (entry - stop)), 2),
        score=score,
        setup_name="Test Setup",
        reasons=["Test signal setup"],
        score_breakdown={"technical": score},
    )


def test_capital_scaling_1l_2p5l_5l_10l():
    """Verify position sizing scales proportionately with capital while enforcing whole integer shares."""
    capitals = [100000.0, 250000.0, 500000.0, 1000000.0]
    # Price: ₹1,000, Stop: ₹960 (4% stop distance, ₹40 risk per share)
    # Risk budget = 0.5% of capital:
    # 1L: ₹500 risk -> max 12 shares (12 * 40 = 480 <= 500; single stock cap 15% = 15k, 12k <= 15k)
    # 2.5L: ₹1,250 risk -> max 31 shares (31 * 40 = 1240 <= 1250; single stock cap 15% = 37.5k, 31k <= 37.5k)
    # 5L: ₹2,500 risk -> max 62 shares (62 * 40 = 2480 <= 2500; single stock cap 15% = 75k, 62k <= 75k)
    # 10L: ₹5,000 risk -> max 125 shares (125 * 40 = 5000 <= 5000; single stock cap 15% = 150k, 125k <= 150k)
    expected_quantities = [12, 31, 62, 125]

    for cap, exp_qty in zip(capitals, expected_quantities):
        config = PortfolioConfig(
            initial_capital=cap,
            target_stock_count=5,
            max_stock_count=5,
            risk_per_trade_pct=0.005,
            max_single_stock_pct=0.15,
        )
        allocator = PortfolioAllocator(config)
        sig = _create_signal("INFY", "BREAKOUT_VCP", entry=1000.0, stop=960.0, target=1080.0, score=85.0)

        result = allocator.allocate_candidates(
            candidates=[sig],
            current_equity=cap,
            available_cash=cap,
            existing_positions=[],
            pending_orders=[],
            sector_map={"INFY": "IT"},
            adv_map={"INFY": 500000.0},
        )

        assert len(result.selected_allocations) == 1
        alloc = result.selected_allocations[0]
        assert alloc.symbol == "INFY"
        assert alloc.quantity == exp_qty
        assert isinstance(alloc.quantity, int)
        assert alloc.risk_amount <= (cap * 0.005)
        assert (alloc.quantity * alloc.entry_price) <= (cap * 0.15)


def test_position_limit_reached():
    """Verify that when candidate count exceeds target_stock_count, the excess are rejected with POSITION_LIMIT_REACHED."""
    config = PortfolioConfig(
        initial_capital=500000.0,
        target_stock_count=3,
        max_stock_count=3,
    )
    allocator = PortfolioAllocator(config)

    symbols = ["TCS", "INFY", "WIPRO", "HCLTECH", "TECHM"]
    signals = [
        _create_signal(sym, "BREAKOUT_VCP", entry=1000.0, stop=960.0, target=1080.0, score=80.0 + i)
        for i, sym in enumerate(symbols)
    ]
    sector_map = {sym: f"SECTOR_{i}" for i, sym in enumerate(symbols)}  # Different sectors

    result = allocator.allocate_candidates(
        candidates=signals,
        current_equity=500000.0,
        available_cash=500000.0,
        existing_positions=[],
        pending_orders=[],
        sector_map=sector_map,
    )

    assert len(result.selected_allocations) == 3
    assert len(result.rejected_allocations) == 2
    # The lowest scored (TCS with 80.0 and INFY with 81.0) must be rejected because TECHM(84), HCLTECH(83), WIPRO(82) have highest scores
    rejected_reasons = [r.binding_constraint for r in result.rejected_allocations]
    assert all(r == "POSITION_LIMIT_REACHED" for r in rejected_reasons)
    selected_syms = {a.symbol for a in result.selected_allocations}
    assert selected_syms == {"TECHM", "HCLTECH", "WIPRO"}


def test_insufficient_unreserved_cash():
    """Verify that candidate is rejected with INSUFFICIENT_UNRESERVED_CASH when available cash cannot cover execution."""
    config = PortfolioConfig(
        initial_capital=100000.0,
        target_stock_count=5,
        max_stock_count=5,
    )
    allocator = PortfolioAllocator(config)

    sig = _create_signal("MRF", "BREAKOUT_VCP", entry=50000.0, stop=48000.0, target=54000.0, score=90.0)

    # Only ₹5,000 cash available, but 1 share of MRF is ₹50,000
    result = allocator.allocate_candidates(
        candidates=[sig],
        current_equity=100000.0,
        available_cash=5000.0,
        existing_positions=[],
        pending_orders=[],
    )

    assert len(result.selected_allocations) == 0
    assert len(result.rejected_allocations) == 1
    assert result.rejected_allocations[0].binding_constraint in ("INSUFFICIENT_UNRESERVED_CASH", "CAPITAL_EXHAUSTED", "INSUFFICIENT_CASH")


def test_sector_concentration_cap_and_unclassified():
    """Verify that sector allocation cannot exceed 30%, including for UNCLASSIFIED stocks."""
    config = PortfolioConfig(
        initial_capital=500000.0,
        target_stock_count=5,
        max_stock_count=5,
        max_sector_pct=0.30,  # 30% max sector = ₹1,50,000
    )
    allocator = PortfolioAllocator(config)

    # 3 stocks all in IT sector, each sized to ₹75,000 (15% single stock cap)
    # Stock 1: 25 shares * 3000 = 75k (IT=75k, 15% <= 30%)
    # Stock 2: 25 shares * 3000 = 75k (IT=150k, 30% <= 30%)
    # Stock 3: 0 sector capacity left -> REJECTED with SECTOR_CAP_EXCEEDED
    signals = [
        _create_signal("TCS", "BREAKOUT_VCP", entry=3000.0, stop=2900.0, target=3200.0, score=92.0),
        _create_signal("INFY", "BREAKOUT_VCP", entry=3000.0, stop=2900.0, target=3200.0, score=91.0),
        _create_signal("WIPRO", "BREAKOUT_VCP", entry=3000.0, stop=2900.0, target=3200.0, score=90.0),
    ]

    result = allocator.allocate_candidates(
        candidates=signals,
        current_equity=500000.0,
        available_cash=500000.0,
        existing_positions=[],
        pending_orders=[],
        sector_map={"TCS": "IT", "INFY": "IT", "WIPRO": "IT"},
    )

    assert len(result.selected_allocations) == 2
    assert len(result.rejected_allocations) == 1
    assert result.rejected_allocations[0].symbol == "WIPRO"
    assert result.rejected_allocations[0].binding_constraint == "SECTOR_CAP_EXCEEDED"

    # Now verify UNCLASSIFIED stocks also respect the 30% sector cap
    result_unclass = allocator.allocate_candidates(
        candidates=signals,
        current_equity=500000.0,
        available_cash=500000.0,
        existing_positions=[],
        pending_orders=[],
        sector_map={},  # All default to UNCLASSIFIED
    )
    assert len(result_unclass.selected_allocations) == 2
    assert len(result_unclass.rejected_allocations) == 1
    assert result_unclass.rejected_allocations[0].binding_constraint == "SECTOR_CAP_EXCEEDED"


def test_deduplication_multi_strategy_conflict():
    """Verify that multiple strategies firing for the same symbol are deduplicated without double-sizing."""
    config = PortfolioConfig(initial_capital=500000.0, target_stock_count=5)
    allocator = PortfolioAllocator(config)

    sig1 = _create_signal("RELIANCE", "BREAKOUT_VCP", entry=2500.0, stop=2400.0, target=2700.0, score=88.0)
    sig2 = _create_signal("RELIANCE", "TREND_EMA_MOMENTUM", entry=2500.0, stop=2410.0, target=2680.0, score=82.0)
    sig3 = _create_signal("RELIANCE", "MOMENTUM_RSI14_CONTINUATION", entry=2500.0, stop=2405.0, target=2690.0, score=79.0)

    result = allocator.allocate_candidates(
        candidates=[sig1, sig2, sig3],
        current_equity=500000.0,
        available_cash=500000.0,
        existing_positions=[],
        pending_orders=[],
        sector_map={"RELIANCE": "ENERGY"},
    )

    # Exactly 1 allocation made for RELIANCE
    assert len(result.selected_allocations) == 1
    alloc = result.selected_allocations[0]
    assert alloc.symbol == "RELIANCE"
    # Highest scoring strategy won
    assert alloc.strategy_id == "BREAKOUT_VCP"
    assert alloc.score == 88.0
    # Other strategies recorded as supporting
    assert "TREND_EMA_MOMENTUM" in alloc.supporting_strategies
    assert "MOMENTUM_RSI14_CONTINUATION" in alloc.supporting_strategies


def test_zero_candidates_cash_preservation():
    """Verify that zero candidates leaves 100% in unreserved cash without errors."""
    config = PortfolioConfig(initial_capital=500000.0, target_stock_count=5)
    allocator = PortfolioAllocator(config)

    result = allocator.allocate_candidates(
        candidates=[],
        current_equity=500000.0,
        available_cash=500000.0,
        existing_positions=[],
        pending_orders=[],
    )

    assert len(result.selected_allocations) == 0
    assert len(result.rejected_allocations) == 0
    assert result.remaining_unreserved_cash == 500000.0
    assert "remains safely in cash" in result.summary_message
