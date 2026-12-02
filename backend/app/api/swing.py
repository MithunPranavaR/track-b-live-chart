"""Authoritative FastAPI Router for Cash-Equity Swing Trading Module.

Exposes REST endpoints for:
- Stock Universe & Custom Watchlist management
- Stock Daily / Weekly candle data and technical indicators
- EOD Multi-factor Opportunity Scanner & Rejection Engine
- Cash-Equity Portfolio Backtester & historical run reporting
- Zero-broker simulated Paper Portfolio, order execution, and trade journaling
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Query

from app.schemas.swing import (
    AllocationPreviewIn,
    BacktestRequestIn,
    PaperExitRequestIn,
    PaperOrderRequestIn,
    PortfolioConfigIn,
    ScanRequestIn,
    StockInstrumentOut,
    TrailingStopUpdateIn,
    WatchlistCreateIn,
    WatchlistOut,
)
from app.services.swing.backtester import get_swing_backtester
from app.services.swing.data_service import get_swing_data_service
from app.services.swing.indicators import compute_all_swing_indicators
from app.services.swing.paper_portfolio import PositionStatus, get_swing_portfolio
from app.services.swing.portfolio_allocator import HoldingPeriodMode, PortfolioAllocator, PortfolioConfig
from app.services.swing.scanner import get_swing_scanner
from app.services.swing.strategies import list_swing_strategies
from app.services.swing.universe import get_universe_manager
from app.storage.database import (
    get_recent_swing_scans,
    get_swing_backtest_run_by_id,
    get_swing_backtest_runs,
    save_swing_backtest_run,
    save_swing_scan,
)

logger = logging.getLogger("market_lab.api.swing")

router = APIRouter()


# =============================================================================
# Universes, Instruments & Watchlists
# =============================================================================

@router.get("/instruments", response_model=list[StockInstrumentOut])
def search_instruments(
    q: str = Query(..., min_length=1, description="Symbol or company name prefix"),
    limit: int = Query(30, ge=1, le=100),
):
    """Search active NSE cash equities by symbol or company name."""
    mgr = get_universe_manager()
    stocks = mgr.search_stocks(q, limit=limit)
    return [
        StockInstrumentOut(
            symbol=s.symbol,
            instrument_key=s.instrument_key,
            company_name=s.company_name,
            exchange=s.exchange,
            lot_size=s.lot_size,
            tick_size=s.tick_size,
            isin=s.isin,
            sector=s.sector,
            market_cap_tier=s.market_cap_tier,
        )
        for s in stocks
    ]


@router.get("/universes")
def list_universes():
    """List predefined equity universes (NIFTY 50, NIFTY 100, etc.) with metadata."""
    mgr = get_universe_manager()
    return mgr.list_universes()


@router.get("/watchlists")
def get_watchlists():
    """Get all system and custom user watchlists."""
    mgr = get_universe_manager()
    return mgr.get_watchlists()


@router.post("/watchlists")
def create_watchlist(payload: WatchlistCreateIn):
    """Create a new custom user watchlist."""
    mgr = get_universe_manager()
    wl = mgr.create_watchlist(payload.id, payload.name, payload.description, payload.symbols)
    return wl.to_dict()


@router.post("/watchlists/{watchlist_id}/symbols")
def add_symbol_to_watchlist(watchlist_id: str, symbol: str = Query(...)):
    """Add a symbol to an existing watchlist."""
    mgr = get_universe_manager()
    success = mgr.add_to_watchlist(watchlist_id, symbol)
    if not success:
        raise HTTPException(status_code=400, detail="Failed to add symbol (watchlist not found or system-locked)")
    return {"status": "ok", "watchlist_id": watchlist_id, "symbol": symbol}


@router.delete("/watchlists/{watchlist_id}/symbols/{symbol}")
def remove_symbol_from_watchlist(watchlist_id: str, symbol: str):
    """Remove a symbol from a custom watchlist."""
    mgr = get_universe_manager()
    success = mgr.remove_from_watchlist(watchlist_id, symbol)
    if not success:
        raise HTTPException(status_code=400, detail="Failed to remove symbol")
    return {"status": "ok", "watchlist_id": watchlist_id, "symbol": symbol}


# =============================================================================
# Market Data & Technical Indicators
# =============================================================================

@router.get("/stocks/{instrument_key:path}/candles")
async def get_stock_candles(
    instrument_key: str,
    interval: str = Query("1d", pattern="^(1d|1w|1M)$"),
    lookback_days: int = Query(400, ge=10, le=2000),
):
    """Fetch daily, weekly, or monthly historical candles for a cash equity."""
    data_svc = get_swing_data_service()
    raw_key = unquote(instrument_key)

    if interval == "1d":
        candles = await data_svc.get_stock_daily_candles(raw_key, lookback_days=lookback_days)
    elif interval == "1w":
        daily = await data_svc.get_stock_daily_candles(raw_key, lookback_days=lookback_days * 2)
        candles = data_svc.aggregate_weekly_candles(daily)
    elif interval == "1M":
        daily = await data_svc.get_stock_daily_candles(raw_key, lookback_days=lookback_days * 3)
        candles = data_svc.aggregate_monthly_candles(daily)
    else:
        candles = []

    return {"instrument_key": raw_key, "interval": interval, "candles": candles}


@router.get("/stocks/{instrument_key:path}/indicators")
async def get_stock_indicators(
    instrument_key: str,
    lookback_days: int = Query(400, ge=60, le=2000),
):
    """Compute swing indicators (SMA, EMA, ATR, RSI, Donchian, Bollinger, RS vs Nifty)."""
    data_svc = get_swing_data_service()
    raw_key = unquote(instrument_key)

    daily_candles = await data_svc.get_stock_daily_candles(raw_key, lookback_days=lookback_days)
    nifty_candles = await data_svc.get_stock_daily_candles("NSE_INDEX|Nifty 50", lookback_days=lookback_days)

    indicators = compute_all_swing_indicators(daily_candles, nifty_candles)
    return {
        "instrument_key": raw_key,
        "candle_count": len(daily_candles),
        "indicators": indicators,
    }


# =============================================================================
# Strategies, AI Research & Opportunity Engine
# =============================================================================

@router.get("/strategies")
def get_strategies():
    """List all 40 systematic swing trading strategies with roles and categories."""
    return list_swing_strategies()


@router.get("/strategies/{strategy_id}")
def get_strategy_detail(strategy_id: str):
    """Get metadata and parameter specification for a specific strategy."""
    strat = get_swing_strategy(strategy_id)
    if not strat:
        raise HTTPException(status_code=404, detail=f"Strategy {strategy_id} not found")
    return strat.to_dict()


@router.post("/research/{symbol}")
async def generate_ai_research_dossier(symbol: str):
    """Invoke AI Research Orchestrator and specialist agents to evaluate a stock."""
    from app.services.swing.ai_research import get_research_orchestrator
    mgr = get_universe_manager()
    stock = mgr.get_stock(symbol)
    if not stock:
        raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found in NSE master")

    data_svc = get_swing_data_service()
    candles = await data_svc.get_stock_daily_candles(stock.instrument_key, lookback_days=400)
    nifty = await data_svc.get_stock_daily_candles("NSE_INDEX|Nifty 50", lookback_days=400)

    if len(candles) < 60:
        raise HTTPException(status_code=400, detail=f"Insufficient candle history ({len(candles)} bars)")

    indicators = compute_all_swing_indicators(candles, nifty)
    scanner = get_swing_scanner()
    regime, reg_details = scanner.assess_market_regime(nifty)

    orchestrator = get_research_orchestrator()
    report = orchestrator.generate_research_report(
        symbol=stock.symbol,
        company_name=stock.company_name,
        sector=stock.sector or "Unclassified",
        candles=candles,
        indicators=indicators,
        market_regime=regime,
        regime_details=reg_details,
    )
    return report.to_dict()


@router.get("/opportunities")
def list_opportunities(
    state: Optional[str] = Query(None, description="Optional state filter"),
    strategy_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=100),
):
    """List active swing candidate opportunities and their 15-state lifecycle."""
    from app.services.swing.opportunity_engine import OpportunityState, get_opportunity_engine
    engine = get_opportunity_engine()
    st_filter = OpportunityState(state) if state else None
    opps = engine.list_opportunities(state_filter=st_filter, strategy_id=strategy_id, limit=limit)
    return [o.to_dict() for o in opps]


@router.post("/opportunities/{opportunity_id}/reject")
def reject_opportunity(opportunity_id: str, code: str = Query(...), reason: str = Query(...)):
    """Explicitly reject a proposed candidate opportunity with audit code."""
    from app.services.swing.opportunity_engine import get_opportunity_engine
    engine = get_opportunity_engine()
    success = engine.reject_opportunity(opportunity_id, code, reason)
    if not success:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return {"status": "ok", "opportunity_id": opportunity_id, "state": "REJECTED", "code": code}


@router.get("/corporate-actions/{symbol}")
def get_stock_corporate_actions(symbol: str):
    """Get recorded corporate actions and check for unexplained price discontinuities."""
    from app.services.swing.corporate_actions import get_corporate_action_manager
    ca_mgr = get_corporate_action_manager()
    actions = ca_mgr.get_actions(symbol)
    return {
        "symbol": symbol.upper(),
        "actions": [a.to_dict() for a in actions],
        "disclosure": "Raw OHLCV adjusted point-in-time on ex-dates",
    }


@router.post("/backtests/gap-sensitivity")
async def run_gap_sensitivity(
    strategy_id: str = Query(..., description="Strategy to evaluate"),
    universe: str = Query("NIFTY_50"),
):
    """Run controlled research comparison across gap thresholds: None, 1%, 2.5%, 3%, 5%."""
    backtester = get_swing_backtester()
    try:
        results = await backtester.run_gap_sensitivity_study(
            strategy_id=strategy_id,
            universe_key=universe,
        )
        return {"strategy_id": strategy_id, "universe": universe, "sensitivity_matrix": results}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/scans/run")
async def run_market_scan(payload: ScanRequestIn):
    """Run EOD Opportunity Scanner across selected universe with composite scoring."""
    scanner = get_swing_scanner()
    result = await scanner.run_scan(
        universe_key=payload.universe,
        strategy_ids=payload.strategy_ids,
        min_score=payload.min_score,
        min_price=payload.min_price,
        max_price=payload.max_price,
    )
    res_dict = result.to_dict()
    # Save scan to DB asynchronously
    try:
        save_swing_scan(res_dict)
    except Exception as exc:
        logger.warning("Failed to persist swing scan: %s", exc)
    return res_dict


@router.get("/scans/recent")
def get_recent_scans(limit: int = Query(10, ge=1, le=50)):
    """Retrieve recent scan executions from database."""
    return get_recent_swing_scans(limit=limit)


# =============================================================================
# Portfolio Backtesting
# =============================================================================

@router.post("/backtests/run")
async def run_swing_backtest(payload: BacktestRequestIn):
    """Execute multi-day cash-equity swing backtest with dynamic share sizing, expected profit %, stoploss %, and statutory delivery costs."""
    backtester = get_swing_backtester()
    strat_ids = [s for s in (payload.strategy_ids or []) if s]
    if not strat_ids and payload.strategy_id:
        strat_ids = [payload.strategy_id]
    if not strat_ids:
        strat_ids = ["TREND_EMA_MOMENTUM"]

    try:
        if len(strat_ids) > 1:
            res_dict = await backtester.run_multi_backtest(
                strategy_ids=strat_ids,
                symbol=payload.symbol,
                symbols=payload.symbols,
                universe_key=payload.universe or "NIFTY_50",
                start_date=payload.start_date,
                end_date=payload.end_date,
                initial_capital=payload.initial_capital,
                sizing_mode=payload.sizing_mode,
                sizing_value=payload.sizing_value,
                risk_per_trade_pct=payload.risk_per_trade_pct,
                max_open_positions=payload.max_open_positions,
                max_allocation_per_stock_pct=payload.max_allocation_per_stock_pct,
                max_holding_bars=payload.max_holding_bars,
                target_rr=payload.target_rr,
                target_profit_pct=payload.target_profit_pct,
                stop_loss_pct=payload.stop_loss_pct,
                slippage_pct=payload.slippage_pct,
                broker_profile=payload.broker_profile,
                timeframe=payload.timeframe,
            )
        else:
            single_strat = strat_ids[0]
            result = await backtester.run_backtest(
                strategy_id=single_strat,
                symbol=payload.symbol,
                symbols=payload.symbols,
                universe_key=payload.universe or "NIFTY_50",
                start_date=payload.start_date,
                end_date=payload.end_date,
                initial_capital=payload.initial_capital,
                sizing_mode=payload.sizing_mode,
                sizing_value=payload.sizing_value,
                risk_per_trade_pct=payload.risk_per_trade_pct,
                max_open_positions=payload.max_open_positions,
                max_allocation_per_stock_pct=payload.max_allocation_per_stock_pct,
                max_holding_bars=payload.max_holding_bars,
                target_rr=payload.target_rr,
                target_profit_pct=payload.target_profit_pct,
                stop_loss_pct=payload.stop_loss_pct,
                slippage_pct=payload.slippage_pct,
                broker_profile=payload.broker_profile,
                timeframe=payload.timeframe,
            )
            res_dict = result.to_dict()

        try:
            save_swing_backtest_run(res_dict)
        except Exception as exc:
            logger.warning("Failed to persist swing backtest: %s", exc)
        return res_dict
    except Exception as exc:
        logger.exception("Swing backtest execution error")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/backtests")
def list_backtest_runs(limit: int = Query(50, ge=1, le=100)):
    """List historical swing backtest runs."""
    return get_swing_backtest_runs(limit=limit)


@router.get("/backtests/{run_id}")
def get_backtest_detail(run_id: str):
    """Get detailed backtest run including equity curve and trade-by-trade ledger."""
    res = get_swing_backtest_run_by_id(run_id)
    if not res:
        raise HTTPException(status_code=404, detail=f"Backtest run {run_id} not found")
    return res


# =============================================================================
# Paper Portfolio & Order Management
# =============================================================================

@router.get("/portfolio")
def get_portfolio():
    """Get current paper portfolio summary, open holdings, config, and trade history."""
    portfolio = get_swing_portfolio()
    open_pos = [p.to_dict() for p in portfolio.positions.values() if p.status == PositionStatus.OPEN]
    recent_orders = [o.to_dict() for o in reversed(portfolio.orders[-50:])]
    journal_records = [j.to_dict() for j in reversed(portfolio.journal[-50:])]
    summary = portfolio.get_summary()

    initial_cap = portfolio.initial_capital
    realized_pnl = summary.get("realized_pnl", 0.0)
    total_return_pct = round((realized_pnl / initial_cap * 100.0), 2) if initial_cap > 0 else 0.0
    wins = [j for j in portfolio.journal if j.net_pnl > 0]
    win_rate = round((len(wins) / len(portfolio.journal) * 100.0), 1) if portfolio.journal else 0.0
    holdings_val = summary.get("holdings_market_value", 0.0)

    return {
        **summary,
        "config": portfolio.config.to_dict(),
        "positions": open_pos,
        "open_positions": open_pos,
        "orders": recent_orders,
        "recent_orders": recent_orders,
        "journal": journal_records,
        "invested_value": holdings_val,
        "total_pnl": realized_pnl,
        "total_return_pct": total_return_pct,
        "win_rate": win_rate,
    }


@router.post("/portfolio/config")
def update_portfolio_config(payload: PortfolioConfigIn):
    """Update user-configured portfolio capital, stock count, and holding period rules."""
    portfolio = get_swing_portfolio()
    portfolio.config.portfolio_name = payload.portfolio_name
    portfolio.config.initial_capital = payload.initial_capital
    portfolio.config.target_stock_count = payload.target_stock_count
    portfolio.config.max_stock_count = payload.max_stock_count
    portfolio.config.max_holding_sessions = payload.max_holding_sessions
    portfolio.config.holding_period_mode = HoldingPeriodMode(payload.holding_period_mode)
    portfolio.config.risk_per_trade_pct = payload.risk_per_trade_pct
    portfolio.config.max_single_stock_pct = payload.max_single_stock_pct
    portfolio.config.max_sector_pct = payload.max_sector_pct
    portfolio.config.broker_name = payload.broker_name
    portfolio.config.auto_paper_execution = payload.auto_paper_execution
    if payload.enabled_strategies:
        portfolio.config.enabled_strategies = payload.enabled_strategies

    return {"status": "ok", "config": portfolio.config.to_dict()}


@router.post("/allocator/preview")
async def preview_allocation(payload: AllocationPreviewIn):
    """Preview capital-based stock selection and sizing across qualified strategy candidates."""
    portfolio = get_swing_portfolio()
    scanner = get_swing_scanner()
    univ_mgr = get_universe_manager()

    strats = payload.strategy_ids or portfolio.config.enabled_strategies
    scan_res = await scanner.run_scan(
        universe_key=payload.universe,
        strategy_ids=strats,
    )

    # Convert scan signals to SwingSignal objects
    from app.services.swing.strategies import SwingSignal
    signals = []
    for s in scan_res.signals:
        signals.append(SwingSignal(
            signal_id=s["signal_id"],
            strategy_id=s["strategy_id"],
            strategy_name=s["strategy_name"],
            symbol=s["symbol"],
            instrument_key=s["instrument_key"],
            signal_date=s.get("signal_date") or s.get("completed_bar_date") or "",
            candle_time=int(s.get("candle_time") or 0),
            action="BUY",
            entry_price=float(s["entry_price"]),
            stop_loss=float(s["stop_loss"]),
            target_price=float(s["target_price"]),
            planned_rr=float(s.get("planned_rr") or 2.0),
            score=float(s.get("score") or 70.0),
            setup_name=s.get("setup_name") or "Strategy Setup",
            reasons=s.get("reasons") or [],
        ))

    alloc_cfg = PortfolioConfig(
        initial_capital=payload.capital or portfolio.config.initial_capital,
        target_stock_count=payload.target_stock_count or portfolio.config.target_stock_count,
        max_stock_count=portfolio.config.max_stock_count,
        max_holding_sessions=portfolio.config.max_holding_sessions,
        holding_period_mode=portfolio.config.holding_period_mode,
        risk_per_trade_pct=portfolio.config.risk_per_trade_pct,
        max_single_stock_pct=portfolio.config.max_single_stock_pct,
        max_sector_pct=portfolio.config.max_sector_pct,
    )
    allocator = PortfolioAllocator(config=alloc_cfg)

    # Build sector and adv maps
    sector_map = {}
    for sym in univ_mgr.get_universe_symbols(payload.universe):
        stk = univ_mgr.get_stock(sym)
        if stk and stk.sector:
            sector_map[sym] = stk.sector

    open_positions_dict = [p.to_dict() for p in portfolio.positions.values() if p.status == PositionStatus.OPEN]
    pending_orders_dict = [o.to_dict() for o in portfolio.orders if o.status.value == "PENDING"]

    result = allocator.allocate_candidates(
        candidates=signals,
        current_equity=portfolio.total_equity(),
        available_cash=portfolio.available_cash,
        existing_positions=open_positions_dict,
        pending_orders=pending_orders_dict,
        sector_map=sector_map,
    )
    return result.to_dict()


@router.post("/allocator/execute")
async def execute_allocation(payload: AllocationPreviewIn):
    """Run allocator and automatically stage Day T+1 pending paper buy orders with cash reservation."""
    portfolio = get_swing_portfolio()
    preview = await preview_allocation(payload)

    from app.services.swing.portfolio_allocator import SelectedAllocation
    selected = []
    for a in preview.get("selected_allocations", []):
        selected.append(SelectedAllocation(
            allocation_id=a["allocation_id"],
            symbol=a["symbol"],
            instrument_key=a["instrument_key"],
            strategy_id=a["strategy_id"],
            strategy_name=a["strategy_name"],
            quantity=int(a["quantity"]),
            entry_price=float(a["entry_price"]),
            stop_loss=float(a["stop_loss"]),
            target_price=float(a["target_price"]),
            planned_rr=float(a["planned_rr"]),
            capital_required=float(a["capital_required"]),
            estimated_costs=float(a["estimated_costs"]),
            risk_amount=float(a["risk_amount"]),
            sector=a["sector"],
            score=float(a["score"]),
            reasons=a.get("reasons", []),
            supporting_strategies=a.get("supporting_strategies", []),
        ))

    staged = portfolio.stage_allocations(selected)
    return {
        "status": "ok",
        "staged_count": len(staged),
        "staged_orders": [o.to_dict() for o in staged],
        "reserved_cash": round(portfolio.reserved_cash, 2),
        "available_cash": round(portfolio.available_cash, 2),
    }


@router.post("/paper-orders")
def place_paper_order(payload: PaperOrderRequestIn):
    """Place a paper trading order with automatic statutory delivery cost accounting."""
    portfolio = get_swing_portfolio()
    order = portfolio.place_order(
        symbol=payload.symbol,
        instrument_key=payload.instrument_key,
        action=payload.action,
        quantity=payload.quantity,
        requested_price=payload.requested_price,
        stop_loss=payload.stop_loss,
        target_price=payload.target_price,
        strategy_id=payload.strategy_id,
        auto_fill=True,
        notes=payload.notes,
    )
    return order.to_dict()


@router.post("/paper-positions/{position_id}/exit")
def close_paper_position(position_id: str, payload: PaperExitRequestIn):
    """Manually exit an open paper position and record to the trade journal."""
    portfolio = get_swing_portfolio()
    journal_entry = portfolio.close_position(
        position_id=position_id,
        exit_price=payload.exit_price,
        exit_reason=payload.exit_reason,
        notes=payload.notes,
    )
    if not journal_entry:
        raise HTTPException(status_code=404, detail="Open position not found or already closed")
    return journal_entry.to_dict()


@router.post("/paper-positions/{position_id}/trailing-stop")
def update_trailing_stop(position_id: str, payload: TrailingStopUpdateIn):
    """Update trailing stop loss price for an open position."""
    portfolio = get_swing_portfolio()
    success = portfolio.update_trailing_stop(position_id, payload.new_stop_price)
    if not success:
        raise HTTPException(status_code=400, detail="Cannot update stop (must be higher than existing stop)")
    return {"status": "ok", "position_id": position_id, "new_stop": payload.new_stop_price}


@router.get("/journal")
def get_trade_journal():
    """Retrieve closed paper trade journal."""
    portfolio = get_swing_portfolio()
    return [j.to_dict() for j in reversed(portfolio.journal)]
