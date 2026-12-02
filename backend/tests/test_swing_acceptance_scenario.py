"""Authoritative End-to-End Acceptance Scenario Test for Market Lab Equity Swing Trading.

Mandatory acceptance scenario:
1. Portfolio Configuration:
   - Starting Capital: ₹5,00,000.00
   - Target Holdings: 5 stocks
   - Maximum Holdings: 5 stocks
   - Max Holding Duration: 15 trading sessions
   - Risk per trade: 0.50% (₹2,500.00 risk budget)
   - Single stock cap: 15.0% (₹75,000.00)
   - Sector concentration cap: 30.0% (₹1,50,000.00)

2. End-to-End Lifecycle Execution:
   - Step 1: Evaluates candidates and allocates exactly 5 qualifying stocks.
   - Step 2: Stages Day T+1 Open buy orders with statutory delivery costs.
   - Step 3: Fills all 5 positions on Day T+1 Open with slippage.
   - Step 4: Position 1 exits on STOP_LOSS.
   - Step 5: Position 2 exits on TARGET_HIT (+2.0R).
   - Step 6: Position 3 exits on STRATEGY_EXIT (invalidation).
   - Step 7: Capital recycling: Freed cash is reallocated to a newly qualified 6th stock.
   - Step 8: Positions 4 & 5 reach 15 sessions and exit on TIME_EXIT.
   - Step 9: Position 6 closes on TARGET_HIT.
   - Step 10: Penny-perfect ledger reconciliation asserting Ending Cash == Initial Capital + Net P&L.
   - Step 11: Zero-signal scenario confirming 100% cash preservation.
"""
import pytest
from app.services.swing.cost_model import DeliveryCostModel
from app.services.swing.paper_portfolio import (
    OrderStatus,
    PositionStatus,
    SwingPaperPortfolio,
)
from app.services.swing.portfolio_allocator import (
    PortfolioAllocator,
    PortfolioConfig,
)
from app.services.swing.strategies import SwingSignal


def _make_signal(symbol: str, strategy_id: str, entry: float, stop: float, target: float, score: float = 85.0) -> SwingSignal:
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
        setup_name="Acceptance Setup",
        reasons=["High conviction setup"],
        score_breakdown={"technical": score},
    )


def test_full_acceptance_scenario_500k_5_stocks_15_sessions():
    initial_capital = 500000.0
    config = PortfolioConfig(
        initial_capital=initial_capital,
        target_stock_count=5,
        max_stock_count=5,
        max_holding_sessions=15,
        risk_per_trade_pct=0.005,  # 0.5% = ₹2,500
        max_single_stock_pct=0.15,  # 15% = ₹75,000
        max_sector_pct=0.30,  # 30% = ₹1,50,000
        broker_name="UPSTOX",
    )
    allocator = PortfolioAllocator(config)
    portfolio = SwingPaperPortfolio(initial_capital=initial_capital, config=config)

    assert portfolio.cash == initial_capital
    assert portfolio.available_cash == initial_capital

    # -------------------------------------------------------------------------
    # STEP 1: Scan & Allocate Initial 5 Stocks Across Distinct Sectors
    # -------------------------------------------------------------------------
    # S1: TCS (IT), 3000 entry, 2900 stop (risk 100/sh) -> 25 sh (cost 75,000, risk 2,500)
    # S2: RELIANCE (ENERGY), 2500 entry, 2400 stop (risk 100/sh) -> 25 sh (cost 62,500, risk 2,500)
    # S3: HDFCBANK (FINANCE), 1600 entry, 1550 stop (risk 50/sh) -> 46 sh (single stock cap ₹75k limits to 46 sh * 1600 = 73,600, risk 2,300)
    # S4: TITAN (CONSUMER), 3200 entry, 3100 stop (risk 100/sh) -> 23 sh (cost 73,600, risk 2,300)
    # S5: LT (INFRA), 3500 entry, 3400 stop (risk 100/sh) -> 21 sh (cost 73,500, risk 2,100)
    signals = [
        _make_signal("TCS", "BREAKOUT_VCP", 3000.0, 2900.0, 3200.0, score=95.0),
        _make_signal("RELIANCE", "TREND_EMA_MOMENTUM", 2500.0, 2400.0, 2700.0, score=92.0),
        _make_signal("HDFCBANK", "BREAKOUT_DONCHIAN_20D", 1600.0, 1550.0, 1700.0, score=89.0),
        _make_signal("TITAN", "MEAN_REV_RSI2_CONNORS", 3200.0, 3100.0, 3400.0, score=86.0),
        _make_signal("LT", "PRICE_ACTION_WYCKOFF_SPRING", 3500.0, 3400.0, 3700.0, score=83.0),
    ]
    sector_map = {
        "TCS": "IT",
        "RELIANCE": "ENERGY",
        "HDFCBANK": "FINANCE",
        "TITAN": "CONSUMER",
        "LT": "INFRA",
    }

    alloc_res = allocator.allocate_candidates(
        candidates=signals,
        current_equity=portfolio.total_equity(),
        available_cash=portfolio.available_cash,
        existing_positions=[],
        pending_orders=[],
        sector_map=sector_map,
    )

    assert len(alloc_res.selected_allocations) == 5
    assert len(alloc_res.rejected_allocations) == 0

    # -------------------------------------------------------------------------
    # STEP 2 & 3: Stage Day T+1 Orders & Fill on Open
    # -------------------------------------------------------------------------
    staged_orders = portfolio.stage_allocations(alloc_res.selected_allocations)
    assert len(staged_orders) == 5
    assert all(o.status == OrderStatus.PENDING for o in staged_orders)
    assert portfolio.reserved_cash > 0

    # Execute Day T+1 Open for all 5
    trade_date = "2026-03-03"
    open_prices = {
        "TCS": 3000.0,
        "RELIANCE": 2500.0,
        "HDFCBANK": 1600.0,
        "TITAN": 3200.0,
        "LT": 3500.0,
    }
    for sym, op in open_prices.items():
        filled_order = portfolio.execute_session_open(sym, open_price=op, trade_date=trade_date)
        assert filled_order is not None
        assert filled_order.status == OrderStatus.FILLED

    assert portfolio.reserved_cash == 0.0
    open_positions = {p.symbol: p for p in portfolio.positions.values() if p.status == PositionStatus.OPEN}
    assert len(open_positions) == 5

    # -------------------------------------------------------------------------
    # STEP 4: Session 2 — Position 1 (TCS) Exits on STOP_LOSS
    # -------------------------------------------------------------------------
    tcs_pos = open_positions["TCS"]
    tcs_candle = {"open": 2980.0, "high": 2990.0, "low": 2890.0, "close": 2895.0}  # low hits <= stop 2900
    j1 = portfolio.process_session_candle(tcs_pos.position_id, tcs_candle, trade_date="2026-03-04")
    assert j1 is not None
    assert j1.exit_reason == "STOP_LOSS"
    assert j1.net_pnl < 0  # Realized loss
    assert tcs_pos.status == PositionStatus.CLOSED

    # -------------------------------------------------------------------------
    # STEP 5: Session 3 — Position 2 (RELIANCE) Exits on TARGET_HIT (+2.0R)
    # -------------------------------------------------------------------------
    rel_pos = open_positions["RELIANCE"]
    rel_candle = {"open": 2550.0, "high": 2715.0, "low": 2540.0, "close": 2705.0}  # high hits >= target 2700
    j2 = portfolio.process_session_candle(rel_pos.position_id, rel_candle, trade_date="2026-03-05")
    assert j2 is not None
    assert j2.exit_reason == "TARGET_HIT"
    assert j2.net_pnl > 0  # Realized profit
    assert rel_pos.status == PositionStatus.CLOSED

    # -------------------------------------------------------------------------
    # STEP 6: Session 4 — Position 3 (HDFCBANK) Exits on STRATEGY_EXIT (Invalidation)
    # -------------------------------------------------------------------------
    hdfc_pos = open_positions["HDFCBANK"]
    hdfc_candle = {"open": 1610.0, "high": 1620.0, "low": 1590.0, "close": 1595.0}
    j3 = portfolio.process_session_candle(hdfc_pos.position_id, hdfc_candle, trade_date="2026-03-06", strategy_exit_triggered=True)
    assert j3 is not None
    assert j3.exit_reason == "STRATEGY_EXIT"
    assert hdfc_pos.status == PositionStatus.CLOSED

    # -------------------------------------------------------------------------
    # STEP 7: Capital Recycling — Reallocate Freed Cash into 6th Stock (BHARTIARTL)
    # -------------------------------------------------------------------------
    # Active holdings: 2 (TITAN, LT). Slots available: 3.
    new_signal = _make_signal("BHARTIARTL", "VOLUME_POCKET_PIVOT", 1200.0, 1160.0, 1280.0, score=91.0)
    sector_map["BHARTIARTL"] = "TELECOM"

    existing_dicts = [p.to_dict() for p in portfolio.positions.values()]
    recycle_res = allocator.allocate_candidates(
        candidates=[new_signal],
        current_equity=portfolio.total_equity(),
        available_cash=portfolio.available_cash,
        existing_positions=existing_dicts,
        pending_orders=[],
        sector_map=sector_map,
    )
    assert len(recycle_res.selected_allocations) == 1
    realloc = recycle_res.selected_allocations[0]
    assert realloc.symbol == "BHARTIARTL"

    # Stage and execute BHARTIARTL on Day T+1
    bharti_order = portfolio.stage_allocations([realloc])[0]
    portfolio.execute_session_open("BHARTIARTL", open_price=1200.0, trade_date="2026-03-07")
    bharti_pos = [p for p in portfolio.positions.values() if p.symbol == "BHARTIARTL" and p.status == PositionStatus.OPEN][0]
    assert bharti_pos.status == PositionStatus.OPEN

    # -------------------------------------------------------------------------
    # STEP 8: Sessions 5 to 17 — Positions 4 & 5 (TITAN, LT) Reach 15 Sessions -> TIME_EXIT
    # -------------------------------------------------------------------------
    titan_pos = open_positions["TITAN"]
    lt_pos = open_positions["LT"]

    neutral_candle_titan = {"open": 3250.0, "high": 3280.0, "low": 3220.0, "close": 3260.0}
    neutral_candle_lt = {"open": 3550.0, "high": 3580.0, "low": 3520.0, "close": 3560.0}

    # Advance sessions until holding_sessions reaches 15
    for s_idx in range(1, 16):
        s_date = f"2026-03-{s_idx+4:02d}"
        if titan_pos.status == PositionStatus.OPEN:
            j_t = portfolio.process_session_candle(titan_pos.position_id, neutral_candle_titan, trade_date=s_date)
        if lt_pos.status == PositionStatus.OPEN:
            j_l = portfolio.process_session_candle(lt_pos.position_id, neutral_candle_lt, trade_date=s_date)

    assert titan_pos.status == PositionStatus.CLOSED
    assert lt_pos.status == PositionStatus.CLOSED
    assert titan_pos.holding_sessions == 15
    assert lt_pos.holding_sessions == 15

    time_exits = [j for j in portfolio.journal if j.exit_reason == "TIME_EXIT"]
    assert len(time_exits) == 2
    time_exit_syms = {j.symbol for j in time_exits}
    assert time_exit_syms == {"TITAN", "LT"}

    # -------------------------------------------------------------------------
    # STEP 9: BHARTIARTL Exits on TARGET_HIT
    # -------------------------------------------------------------------------
    bharti_target_candle = {"open": 1250.0, "high": 1285.0, "low": 1245.0, "close": 1282.0}
    j6 = portfolio.process_session_candle(bharti_pos.position_id, bharti_target_candle, trade_date="2026-03-20")
    assert j6 is not None
    assert j6.exit_reason == "TARGET_HIT"
    assert bharti_pos.status == PositionStatus.CLOSED

    # -------------------------------------------------------------------------
    # STEP 10: Penny-Perfect Ledger & Cash Reconciliation
    # -------------------------------------------------------------------------
    assert len(portfolio.journal) == 6
    all_reasons = {j.exit_reason for j in portfolio.journal}
    assert "STOP_LOSS" in all_reasons
    assert "TARGET_HIT" in all_reasons
    assert "STRATEGY_EXIT" in all_reasons
    assert "TIME_EXIT" in all_reasons

    # All positions closed: total portfolio equity must equal cash
    assert all(p.status == PositionStatus.CLOSED for p in portfolio.positions.values())
    assert portfolio.total_equity() == round(portfolio.cash, 2)

    total_net_pnl = sum(j.net_pnl for j in portfolio.journal)
    expected_ending_cash = round(initial_capital + total_net_pnl, 2)
    actual_ending_cash = round(portfolio.cash, 2)

    # Penny-perfect cash reconciliation
    assert abs(actual_ending_cash - expected_ending_cash) < 0.01

    # Verify every trade's ledger mathematics
    for j in portfolio.journal:
        assert isinstance(j.quantity, int)
        assert j.gross_pnl == round((j.exit_price - j.entry_price) * j.quantity, 2)
        assert j.net_pnl == round(j.gross_pnl - j.total_costs, 2)
        assert j.total_costs > 0  # Delivery brokerage, STT, exchange, stamp, SEBI, IPFT, GST paid


def test_zero_candidates_remains_100pct_cash():
    """Verify that when 0 setups qualify, portfolio remains 100% in cash with 0 orders placed."""
    initial_capital = 500000.0
    config = PortfolioConfig(initial_capital=initial_capital)
    allocator = PortfolioAllocator(config)
    portfolio = SwingPaperPortfolio(initial_capital=initial_capital, config=config)

    res = allocator.allocate_candidates(
        candidates=[],
        current_equity=portfolio.total_equity(),
        available_cash=portfolio.available_cash,
        existing_positions=[],
        pending_orders=[],
    )

    assert len(res.selected_allocations) == 0
    assert len(res.rejected_allocations) == 0
    assert "remains safely in cash" in res.summary_message

    staged = portfolio.stage_allocations(res.selected_allocations)
    assert len(staged) == 0
    assert len(portfolio.positions) == 0
    assert len(portfolio.orders) == 0
    assert len(portfolio.journal) == 0
    assert portfolio.cash == initial_capital
    assert portfolio.total_equity() == initial_capital
