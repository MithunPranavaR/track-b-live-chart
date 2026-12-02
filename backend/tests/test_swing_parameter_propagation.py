import sys
sys.path.insert(0, 'backend')
import pytest
import asyncio
from app.services.swing.backtester import SwingBacktester

def test_parameter_propagation():
    asyncio.run(_run_test_parameter_propagation())

async def _run_test_parameter_propagation():
    bt = SwingBacktester()
    
    # Run 1: Baseline 10% target, 3% SL, 100k capital
    r1 = await bt.run_backtest(
        symbol='RELIANCE',
        strategy_id='TREND_EMA_MOMENTUM',
        start_date='2023-01-02',
        end_date='2024-06-30',
        initial_capital=100000.0,
        target_profit_pct=10.0,
        stop_loss_pct=3.0,
        max_holding_bars=20,
    )
    
    # Run 2: Changed target to 5%
    r2 = await bt.run_backtest(
        symbol='RELIANCE',
        strategy_id='TREND_EMA_MOMENTUM',
        start_date='2023-01-02',
        end_date='2024-06-30',
        initial_capital=100000.0,
        target_profit_pct=5.0,
        stop_loss_pct=3.0,
        max_holding_bars=20,
    )
    
    # Hashes must differ
    assert r1.parameter_hash != r2.parameter_hash, "Parameter hash must change when target changes"
    
    # Run 3: Changed capital to 250k
    r3 = await bt.run_backtest(
        symbol='RELIANCE',
        strategy_id='TREND_EMA_MOMENTUM',
        start_date='2023-01-02',
        end_date='2024-06-30',
        initial_capital=250000.0,
        target_profit_pct=10.0,
        stop_loss_pct=3.0,
        max_holding_bars=20,
    )
    assert r1.parameter_hash != r3.parameter_hash, "Parameter hash must change when capital changes"
    if r1.trades and r3.trades:
        # Quantities must be scaled by ~2.5x
        assert r3.trades[0]['quantity'] > r1.trades[0]['quantity'], "Quantity must scale with base capital"
        
    # Run 4: Changed timeframe to weekly
    r4 = await bt.run_backtest(
        symbol='RELIANCE',
        strategy_id='TREND_EMA_MOMENTUM',
        start_date='2022-01-03',
        end_date='2026-11-09',
        initial_capital=100000.0,
        timeframe='1w',
    )
    assert r4.config_snapshot['timeframe'] == '1w'
    
    # End date isolation check
    for t in r1.trades:
        assert t['entry_date'] <= '2024-06-30'
        assert t['exit_date'] <= '2024-06-30'

if __name__ == '__main__':
    asyncio.run(test_parameter_propagation())
    print("ALL PARAMETER PROPAGATION TESTS PASSED!")
