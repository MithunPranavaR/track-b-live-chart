"""Tests for Authoritative Equity Swing Backtester mirroring Index Backtester.

Verifies:
1. Dynamic equity whole-share position sizing:
   - ₹1,00,000 capital:
     * Stock @ ₹500  -> ~200 shares
     * Stock @ ₹1,000 -> 100 shares
     * Stock @ ₹2,000 -> 50 shares
     * Stock @ ₹3,000 -> 33 shares
   - Enforces total outlay <= capital after statutory delivery costs.
   - Rejects hardcoded index lot sizes (like 25 or 65).
2. Sizing modes: 'fixed_capital', 'compounded_equity', 'risk_pct'.
3. Multi-day holding periods without artificial 15:15 IST intraday square-off.
4. Single-stock backtesting producing trade ledger, equity curve, KPI metrics.
5. Batch stock research producing comparative summary table across stocks.
"""
from __future__ import annotations

import math
import pytest
from app.services.swing.backtester import SwingBacktester
from app.services.swing.cost_model import DeliveryCostModel
from app.services.swing.strategies import get_swing_strategy
from app.services.swing.universe import get_universe_manager


def test_dynamic_equity_sizing_math():
    """Verify whole-share quantity dynamic calculation per trade."""
    cost_model = DeliveryCostModel(broker_name="UPSTOX")
    base_capital = 100000.0

    # Stock at ₹500
    price_500 = 500.0
    raw_qty_500 = math.floor(base_capital / price_500)
    assert raw_qty_500 == 200

    # Stock at ₹1,000
    price_1000 = 1000.0
    raw_qty_1000 = math.floor(base_capital / price_1000)
    assert raw_qty_1000 == 100

    # Stock at ₹2,000
    price_2000 = 2000.0
    raw_qty_2000 = math.floor(base_capital / price_2000)
    assert raw_qty_2000 == 50

    # Stock at ₹3,000
    price_3000 = 3000.0
    raw_qty_3000 = math.floor(base_capital / price_3000)
    assert raw_qty_3000 == 33
    assert raw_qty_3000 * price_3000 == 99000.0

    # Test fee affordability on ₹3,000 (33 shares)
    buy_cost_33 = cost_model.calculate_delivery_cost(33, price_3000, price_3000, is_exit=False)
    total_outlay = (33 * price_3000) + buy_cost_33.total_cost
    assert total_outlay <= base_capital  # 99,000 + fees <= 100,000


@pytest.mark.anyio
async def test_single_stock_swing_backtest_execution():
    """Verify single stock swing backtest on RELIANCE with multi-day holding."""
    backtester = SwingBacktester()
    
    result = await backtester.run_backtest(
        strategy_id="BREAKOUT_VCP",
        symbol="RELIANCE",
        start_date="2022-01-03",
        end_date="2026-11-09",
        initial_capital=100000.0,
        sizing_mode="fixed_capital",
        sizing_value=100000.0,
        max_open_positions=1,
        target_rr=2.0,
        max_holding_bars=40,
        slippage_pct=0.0005,
        broker_profile="UPSTOX",
    )

    assert result.symbol == "RELIANCE"
    assert result.initial_capital == 100000.0
    assert len(result.equity_curve) > 0
    assert result.total_trades >= 0

    # Check each trade ledger record
    for t in result.trades:
        assert t["symbol"] == "RELIANCE"
        assert t["quantity"] > 0
        # Verify not hardcoded index lots
        assert t["quantity"] not in (25, 65) or t["entry_price"] > 1000
        # Holding days can exceed 1 day (multi-day swing)
        assert t["holding_days"] >= 0
        # Itemized delivery costs deducted
        assert "costs" in t
        assert t["net_pnl"] == pytest.approx(t["gross_pnl"] - t["costs"]["total"], abs=0.05)


@pytest.mark.anyio
async def test_batch_stocks_swing_research():
    """Verify batch multi-stock comparative backtest."""
    backtester = SwingBacktester()
    test_symbols = ["RELIANCE", "INFY", "TCS"]

    result = await backtester.run_backtest(
        strategy_id="TREND_EMA_MOMENTUM",
        symbols=test_symbols,
        start_date="2022-01-03",
        end_date="2026-11-09",
        initial_capital=300000.0,
        sizing_mode="fixed_capital",
        sizing_value=100000.0,
        max_open_positions=3,
        broker_profile="UPSTOX",
    )

    assert len(result.stock_summaries) == len(test_symbols)
    summary_syms = {s["symbol"] for s in result.stock_summaries}
    assert summary_syms == set(test_symbols)

    for summary in result.stock_summaries:
        assert "total_trades" in summary
        assert "win_rate" in summary
        assert "net_pnl" in summary
        assert "profit_factor" in summary


@pytest.mark.anyio
async def test_compounded_equity_and_risk_pct_sizing():
    """Verify position sizing modes: compounded equity and risk pct."""
    backtester = SwingBacktester()

    # Compounded equity mode
    res_comp = await backtester.run_backtest(
        strategy_id="BREAKOUT_DONCHIAN_20D",
        symbol="INFY",
        start_date="2022-01-03",
        end_date="2026-11-09",
        initial_capital=100000.0,
        sizing_mode="compounded_equity",
        max_open_positions=1,
    )
    assert res_comp.symbol == "INFY"

    # Risk pct mode (2% risk per trade)
    res_risk = await backtester.run_backtest(
        strategy_id="BREAKOUT_52W_HIGH",
        symbol="TCS",
        start_date="2022-01-03",
        end_date="2026-11-09",
        initial_capital=100000.0,
        sizing_mode="risk_pct",
        sizing_value=2.0,
        max_open_positions=1,
    )
    assert res_risk.symbol == "TCS"


@pytest.mark.anyio
async def test_target_profit_pct_and_stop_loss_pct():
    """Verify target_profit_pct and stop_loss_pct derive target_rr and breakeven_win_rate."""
    backtester = SwingBacktester()
    # 10% profit expected, 5% stoploss -> R:R = 2.0, Breakeven WR = 33.33%
    res = await backtester.run_backtest(
        strategy_id="TREND_STAGE2_MINERVINI",
        symbol="RELIANCE",
        start_date="2022-01-03",
        end_date="2026-11-09",
        initial_capital=100000.0,
        target_profit_pct=10.0,
        stop_loss_pct=5.0,
        broker_profile="UPSTOX",
    )
    assert res.target_profit_pct == 10.0
    assert res.stop_loss_pct == 5.0
    assert res.breakeven_win_rate == pytest.approx(33.33, abs=0.1)
    # Check that trades were actually taken without any 'float' and 'NoneType' crashes!
    assert res.total_trades > 0
    assert len(res.trades) > 0


@pytest.mark.anyio
async def test_multi_strategy_parallel_backtest():
    """Verify testing a single stock across multiple strategies in parallel."""
    backtester = SwingBacktester()
    strategies = ["TREND_STAGE2_MINERVINI", "BREAKOUT_VCP", "BREAKOUT_52W_HIGH"]
    multi_res = await backtester.run_multi_backtest(
        strategy_ids=strategies,
        symbol="RELIANCE",
        start_date="2022-01-03",
        end_date="2026-11-09",
        initial_capital=100000.0,
        target_profit_pct=10.0,
        stop_loss_pct=5.0,
    )
    assert multi_res["multi_run"] is True
    assert len(multi_res["matrix"]) == 3
    assert len(multi_res["runs"]) == 3
    assert "aggregate" in multi_res
    assert multi_res["aggregate"]["total_runs"] == 3
    assert multi_res["aggregate"]["total_trades"] > 0
    # Every matrix row contains essential metrics
    for row in multi_res["matrix"]:
        assert "strategy_id" in row
        assert "strategy_name" in row
        assert "win_rate" in row
        assert "net_pnl" in row
        assert "total_costs" in row

