"""Realistic Backtesting Engine for Indian Market Equities and Indices.

Guarantees:
1. Chronological bar-by-bar execution.
2. Strict zero look-ahead bias (signals generated on bar i, filled on bar i+1 open + slippage).
3. Indian regulatory cost modeling (Brokerage, STT, Exchange fees, GST, SEBI charges, Stamp Duty).
4. Dual touch collision handling (conservative stop-first policy).
5. Mandatory intraday 15:15 IST square-off.
6. Daily loss & trade frequency limits.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import math
from datetime import date, datetime, time, timezone
from typing import Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.schemas.market import (
    BacktestConfig,
    BacktestMetrics,
    BacktestRunOut,
    CostModel,
    DailyPnl,
    EquityPoint,
    Interval,
    SkippedTradeOut,
    TradeOut,
)
from app.services.strategies import BaseStrategy, Signal, get_strategy_engine

IST = ZoneInfo("Asia/Kolkata")
INTRADAY_EXIT_TIME = time(15, 15)
BACKTESTER_VERSION = "2.4.0-orb-research"


def _compute_candles_hash(candles: list[dict[str, Any]] | None) -> str | None:
    """Compute a deterministic SHA-256 fingerprint over candle timestamps and OHLC values."""
    if not candles:
        return None
    h = hashlib.sha256()
    h.update(f"count={len(candles)}|".encode("ascii"))
    for c in candles:
        h.update(
            f"{int(c['time'])}:{float(c['open']):.2f}:{float(c['high']):.2f}:{float(c['low']):.2f}:{float(c['close']):.2f};".encode(
                "ascii"
            )
        )
    return h.hexdigest()[:16]


_PAIRED_STRATEGY_MAP: dict[str, str] = {
    "strat_ema_trend_pullback": "strat_inverse_ema_pullback",
    "strat_inverse_ema_pullback": "strat_ema_trend_pullback",
    "ema_pullback": "inverse_ema_pullback",
    "inverse_ema_pullback": "ema_pullback",
}


def resolve_paired_strategy_id(strategy_id: str | None) -> str | None:
    """Return the paired inverse/original strategy ID when a canonical pair exists."""
    if not strategy_id:
        return None
    return _PAIRED_STRATEGY_MAP.get(str(strategy_id).strip())


def compute_config_hash(
    config_snapshot: dict[str, Any] | None,
    *,
    strategy_id: str | None = None,
    strategy_version: int | None = None,
    include_strategy_identity: bool = True,
) -> str:
    """Compute a deterministic 16-char SHA-256 fingerprint over execution & strategy parameters."""
    snap = dict(config_snapshot or {})
    canonical: dict[str, Any] = {
        "instrument_key": snap.get("instrument_key"),
        "symbol": snap.get("symbol"),
        "timeframe": snap.get("timeframe"),
        "start_date": str(snap.get("start_date") or ""),
        "end_date": str(snap.get("end_date") or ""),
        "initial_capital": float(snap.get("initial_capital") or 1000000.0),
        "sizing_type": snap.get("sizing_type") or "risk_pct",
        "sizing_value": float(snap.get("sizing_value") or 1.0),
        "capital_base": snap.get("capital_base") or "initial_capital",
        "execution_model": snap.get("execution_model") or "synthetic_index",
        "point_value": float(snap.get("point_value") or 1.0),
        "lot_size": int(snap.get("lot_size") or 25),
        "risk_reward_ratio": float(snap.get("risk_reward_ratio") or 1.5),
        "slippage_points": float(snap.get("slippage_points") or 1.0),
        "brokerage_per_order": float(snap.get("brokerage_per_order") or 20.0),
        "max_trades_per_day": int(snap.get("max_trades_per_day") or 3),
        "max_daily_loss": float(snap.get("max_daily_loss") or 12000.0),
        "max_trade_loss_amount": float(snap.get("max_trade_loss_amount") or 0.0),
        "max_holding_bars": int(snap.get("max_holding_bars") or 60),
        "intraday_squareoff": bool(snap.get("intraday_squareoff", True)),
        "data_hash": snap.get("data_hash"),
        "strategy_parameters": snap.get("strategy_parameters") or {},
    }
    if include_strategy_identity:
        canonical["strategy_id"] = strategy_id or snap.get("strategy_id") or ""
        canonical["strategy_version"] = int(strategy_version if strategy_version is not None else (snap.get("strategy_version") or 1))
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def get_historical_nifty_futures_lot_size(session_date: date) -> int:
    """Return the official NSE NIFTY 50 Futures contract lot size in effect on `session_date`.

    NSE Circular Schedule:
    - Up to 2024-04-25: 50 units/lot
    - 2024-04-26 to 2024-11-20 (NSE/FAOP/61415): 25 units/lot
    - 2024-11-21 to 2025-10-27 (NSE/FAOP/64629, SEBI Rs.15L minimum contract value): 75 units/lot
    - 2025-10-28 onward (NSE periodic lot revision): 65 units/lot
    """
    if session_date <= date(2024, 4, 25):
        return 50
    if session_date <= date(2024, 11, 20):
        return 25
    if session_date <= date(2025, 10, 27):
        return 75
    return 65


def get_historical_nifty_futures_tax_rates(session_date: date) -> dict[str, Any]:
    """Return the statutory F&O tax rates in effect on `session_date` for NSE Equity Index Futures.

    Statutory Epochs:
    - Up to 2023-03-31 (Pre-Finance Act 2023): Sell STT = 0.01%, NSE Exchange = 0.0019%, SEBI = 0.0001%, Buy Stamp = 0.002%, GST = 18%
    - 2023-04-01 to 2024-09-30 (Finance Act 2023): Sell STT = 0.0125%, NSE Exchange = 0.00188%, SEBI = 0.0001%, Buy Stamp = 0.002%, GST = 18%
    - 2024-10-01 onward (Finance (No. 2) Act 2024 & NSE True-to-Label Circular): Sell STT = 0.02%, NSE Exchange = 0.00173%, SEBI = 0.0001%, Buy Stamp = 0.002%, GST = 18%
    """
    if session_date <= date(2023, 3, 31):
        return {
            "epoch": "2023-Q1 (Pre-Finance Act 2023)",
            "stt_pct": 0.01,
            "exchange_turnover_pct": 0.0019,
            "sebi_charges_pct": 0.0001,
            "stamp_duty_pct": 0.002,
            "gst_pct": 18.0,
        }
    if session_date <= date(2024, 9, 30):
        return {
            "epoch": "Apr 2023 - Sep 2024 (Finance Act 2023)",
            "stt_pct": 0.0125,
            "exchange_turnover_pct": 0.00188,
            "sebi_charges_pct": 0.0001,
            "stamp_duty_pct": 0.002,
            "gst_pct": 18.0,
        }
    return {
        "epoch": "Oct 2024 onward (Finance Act 2024)",
        "stt_pct": 0.02,
        "exchange_turnover_pct": 0.00173,
        "sebi_charges_pct": 0.0001,
        "stamp_duty_pct": 0.002,
        "gst_pct": 18.0,
    }


def calculate_indian_trading_costs_breakdown(
    entry_price: float,
    exit_price: float,
    quantity: int,
    cost_model: CostModel,
    execution_model: str = "synthetic_index",
    point_value: float = 1.0,
) -> dict[str, float]:
    """Calculate realistic Indian market transaction costs & taxes for an intraday round-trip."""
    brokerage = round(cost_model.brokerage_per_order * 2.0, 2)

    if execution_model == "synthetic_index":
        # Synthetic index model: points represent synthetic price movements valued at point_value INR.
        # No actual derivative turnover or statutory transaction taxes apply. Charges are strictly configured brokerage.
        return {
            "brokerage": brokerage,
            "stt": 0.0,
            "exchange_charges": 0.0,
            "gst": 0.0,
            "sebi_fees": 0.0,
            "stamp_duty": 0.0,
            "other_charges": 0.0,
            "total_costs": brokerage,
        }

    # NIFTY Futures model: actual contract turnover
    buy_turnover = entry_price * quantity
    sell_turnover = exit_price * quantity
    total_turnover = buy_turnover + sell_turnover

    stt = round(sell_turnover * (cost_model.stt_pct / 100.0), 2)
    exchange_charges = round(total_turnover * (cost_model.exchange_turnover_pct / 100.0), 2)
    gst = round((brokerage + exchange_charges) * (cost_model.gst_pct / 100.0), 2)
    sebi_fees = round(total_turnover * (cost_model.sebi_charges_pct / 100.0), 2)
    stamp_duty = round(buy_turnover * (cost_model.stamp_duty_pct / 100.0), 2)

    other_charges = round(stt + exchange_charges + gst + sebi_fees + stamp_duty, 2)
    total_costs = round(brokerage + other_charges, 2)

    return {
        "brokerage": brokerage,
        "stt": stt,
        "exchange_charges": exchange_charges,
        "gst": gst,
        "sebi_fees": sebi_fees,
        "stamp_duty": stamp_duty,
        "other_charges": other_charges,
        "total_costs": total_costs,
    }


def calculate_indian_trading_costs(
    entry_price: float,
    exit_price: float,
    quantity: int,
    cost_model: CostModel,
    execution_model: str = "nifty_futures",
    point_value: float = 1.0,
) -> float:
    return calculate_indian_trading_costs_breakdown(
        entry_price, exit_price, quantity, cost_model, execution_model, point_value
    )["total_costs"]


class SimulatedTrade:
    def __init__(
        self,
        trade_number: int,
        symbol: str,
        direction: Literal["LONG", "SHORT"],
        entry_time: int,
        entry_price: float,
        quantity: int,
        stop_loss: float,
        target: float,
        entry_bar_idx: int,
        session_date: date,
        planned_risk_points: float = 0.0,
        planned_reward_points: float = 0.0,
        planned_rr: float = 2.0,
        risk_budget: float = 0.0,
        exceeds_risk_budget: bool = False,
        risk_budget_note: str | None = None,
        orb_high: float | None = None,
        orb_low: float | None = None,
        breakout_buffer: float = 1.0,
        point_value: float = 1.0,
        execution_model: str = "synthetic_index",
        signal_price: float = 0.0,
        diagnostics: dict[str, Any] | None = None,
    ):
        self.trade_number = trade_number
        self.symbol = symbol
        self.direction = direction
        self.entry_time = entry_time
        self.signal_price = round(signal_price if signal_price > 0 else entry_price, 2)
        self.entry_price = round(entry_price, 2)
        self.quantity = quantity
        self.initial_stop_loss = round(stop_loss, 2)
        self.stop_loss = round(stop_loss, 2)
        self.target = round(target, 2)
        self.entry_bar_idx = entry_bar_idx
        self.session_date = session_date
        self.orb_high = orb_high
        self.orb_low = orb_low
        self.breakout_buffer = breakout_buffer
        self.point_value = point_value
        self.execution_model = execution_model
        self.diagnostics = dict(diagnostics) if diagnostics else None

        self.planned_risk_points = round(planned_risk_points if planned_risk_points > 0 else abs(self.entry_price - self.stop_loss), 2)
        self.planned_reward_points = round(planned_reward_points if planned_reward_points > 0 else abs(self.target - self.entry_price), 2)
        self.planned_risk_amount = round(self.planned_risk_points * self.quantity * self.point_value, 2)
        self.planned_reward_amount = round(self.planned_reward_points * self.quantity * self.point_value, 2)
        self.planned_rr = round(
            planned_rr if planned_rr > 0 else (self.planned_reward_points / max(0.01, self.planned_risk_points)), 2
        )
        self.risk_budget = round(risk_budget, 2)
        self.exceeds_risk_budget = exceeds_risk_budget
        self.risk_budget_note = risk_budget_note

        self.exit_time: int | None = None
        self.exit_price: float | None = None
        self.exit_reason: str | None = None
        self.holding_duration_bars: int = 0
        self.gross_pnl: float = 0.0
        self.slippage_impact: float = 0.0
        self.brokerage: float = 0.0
        self.other_charges: float = 0.0
        self.brokerage_and_costs: float = 0.0
        self.net_pnl: float = 0.0
        self.return_pct: float = 0.0
        self.realized_r: float = 0.0

        # Diagnostics & excursions
        self.failed_breakout_closes: int = 0
        self.mfe_points: float = 0.0
        self.mfe_r: float = 0.0
        self.mae_points: float = 0.0
        self.mae_r: float = 0.0
        self.bar_mfe_r_history: list[float] = []
        self.made_new_fav_extreme: bool = False
        self.all_closes_outside_or: bool = True
        self.bars_held_outside_or: int = 0
        confirm_ohlc = (
            self.diagnostics.get("ltf_confirmation_candle_ohlc")
            if isinstance(self.diagnostics, dict)
            else None
        )
        if isinstance(confirm_ohlc, dict):
            ext_key = "high" if self.direction == "LONG" else "low"
            self.confirm_extreme: float = float(confirm_ohlc.get(ext_key, self.entry_price))
        else:
            self.confirm_extreme = self.entry_price

    def close(
        self,
        exit_time: int,
        exit_price: float,
        exit_reason: str,
        holding_bars: int,
        cost_model: CostModel,
        slippage_points: float = 1.0,
    ) -> None:
        self.exit_time = exit_time
        self.exit_price = round(exit_price, 2)
        self.exit_reason = exit_reason
        self.holding_duration_bars = max(1, holding_bars)

        point_mult = self.point_value
        if self.direction == "LONG":
            self.gross_pnl = round((self.exit_price - self.entry_price) * self.quantity * point_mult, 2)
        else:
            self.gross_pnl = round((self.entry_price - self.exit_price) * self.quantity * point_mult, 2)

        # Slippage impact: informational metric for fill-embedded execution drag
        self.slippage_impact = round(2.0 * slippage_points * self.quantity * point_mult, 2)

        cost_breakdown = calculate_indian_trading_costs_breakdown(
            self.entry_price,
            self.exit_price,
            self.quantity,
            cost_model,
            execution_model=self.execution_model,
            point_value=self.point_value,
        )
        self.brokerage = cost_breakdown["brokerage"]
        self.other_charges = cost_breakdown["other_charges"]
        self.brokerage_and_costs = cost_breakdown["total_costs"]

        self.net_pnl = round(self.gross_pnl - self.brokerage_and_costs, 2)

        # Strict invariant verification: net_pnl == gross_pnl - brokerage_and_costs
        assert abs(round(self.gross_pnl - self.brokerage_and_costs, 2) - self.net_pnl) < 0.01, (
            f"Trade #{self.trade_number} PnL invariant failed: "
            f"gross ({self.gross_pnl}) - costs ({self.brokerage_and_costs}) != net ({self.net_pnl})"
        )

        invested = self.entry_price * self.quantity * point_mult
        self.return_pct = round((self.net_pnl / invested) * 100.0, 3) if invested > 0 else 0.0
        self.realized_r = round(self.net_pnl / max(1.0, self.planned_risk_amount), 2) if self.planned_risk_amount > 0 else 0.0


def run_backtest_simulation(
    strategy: BaseStrategy,
    strategy_id: str,
    strategy_name: str,
    strategy_version: int,
    instrument_key: str,
    symbol: str,
    timeframe: Interval,
    start_date: date,
    end_date: date,
    candles: list[dict[str, Any]],
    config: BacktestConfig,
    setup_candles: list[dict[str, Any]] | None = None,
    range_candles: list[dict[str, Any]] | None = None,
) -> BacktestRunOut:
    """Run a strict, zero look-ahead backtest on historical candles."""
    if not candles:
        raise ValueError("No historical candles provided for backtesting period.")

    # 1. Generate strategy signals
    if setup_candles is not None and hasattr(strategy, "generate_multi_timeframe_signals"):
        signals = strategy.generate_multi_timeframe_signals(
            setup_candles=setup_candles,
            entry_candles=candles,
            range_candles=range_candles,
            symbol=symbol,
        )
    elif range_candles is not None and "range_candles" in inspect.signature(strategy.generate_signals).parameters:
        signals = strategy.generate_signals(candles, symbol=symbol, range_candles=range_candles)
    else:
        signals = strategy.generate_signals(candles, symbol=symbol)
    signals_by_bar: dict[int, Signal] = {s.candle_index: s for s in signals}

    # Collect strategy-level skipped setups & initialize execution-stage counterfactual rejection log
    all_skipped_trades: list[SkippedTradeOut] = []
    execution_rejected_candidates: list[dict[str, Any]] = []
    try:
        setattr(strategy, "_last_execution_rejections", execution_rejected_candidates)
    except Exception:
        pass
    applicable_initial_capital = float(config.initial_capital)
    initial_risk_budget = round(applicable_initial_capital * (config.sizing_value / 100.0), 2)

    for setup in getattr(strategy, "skipped_setups", []):
        all_skipped_trades.append(
            SkippedTradeOut(
                trade_number=len(all_skipped_trades) + 1,
                symbol=setup.symbol,
                direction=setup.direction,
                time=setup.candle_time,
                signal_price=round(setup.price, 2),
                stop_loss=round(setup.stop_loss, 2),
                stop_distance=round(setup.stop_distance, 2),
                risk_budget=initial_risk_budget,
                reason=setup.reason,
                details=setup.details,
                session_date=setup.session_date,
            )
        )

    # Simulation tracking
    capital = float(config.initial_capital)
    peak_capital = capital
    current_position: SimulatedTrade | None = None
    closed_trades: list[SimulatedTrade] = []
    trade_count = 0

    daily_loss_tracker: dict[date, float] = {}
    max_daily_loss = float(strategy.parameters.get("max_daily_loss", 15000.0))
    max_trades_per_day = int(strategy.parameters.get("max_trades_per_day", 1))

    current_session_date: date | None = None
    daily_completed_trades: int = 0
    consecutive_losses_today: int = 0
    consecutive_losses_streak: int = 0

    point_value = config.point_value if config.execution_model == "synthetic_index" else 1.0
    configured_rr = float(strategy.parameters.get("risk_reward_ratio", 2.0))
    if configured_rr <= 0:
        configured_rr = 2.0
    max_consec_limit = int(strategy.parameters.get("max_consecutive_losses", config.max_consecutive_losses))
    loss_streak_scope = str(strategy.parameters.get("loss_streak_scope", getattr(config, "loss_streak_scope", "session"))).lower()

    equity_curve: list[EquityPoint] = [
        EquityPoint(time=candles[0]["time"], equity=capital, drawdown_pct=0.0, net_pnl=0.0)
    ]
    daily_pnl_map: dict[date, dict[str, Any]] = {}
    evaluated_sessions: set[date] = set()

    tf_sec_map = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1d": 86400}
    bar_sec = tf_sec_map.get(str(timeframe).lower(), 300)

    # 2. Bar-by-bar chronological loop
    # Candle Timestamp Convention: `candle["time"]` is the open timestamp in UTC seconds;
    # the candle completes at `c_close_ts = c_time + bar_sec`.
    for i, candle in enumerate(candles):
        c_time = int(candle["time"])
        c_open = float(candle["open"])
        c_high = float(candle["high"])
        c_low = float(candle["low"])
        c_close = float(candle["close"])

        dt_ist = datetime.fromtimestamp(c_time, tz=timezone.utc).astimezone(IST)
        c_date = dt_ist.date()
        c_tod = dt_ist.time()
        c_close_ts = c_time + bar_sec
        dt_close_ist = datetime.fromtimestamp(c_close_ts, tz=timezone.utc).astimezone(IST)
        c_close_tod = dt_close_ist.time() if dt_close_ist.date() == c_date else time(23, 59, 59)
        evaluated_sessions.add(c_date)

        if current_session_date != c_date:
            current_session_date = c_date
            daily_completed_trades = 0
            consecutive_losses_today = 0

        # A. Check for New Entry on Previous Bar's Signal (when flat entering this bar)
        if current_position is None and i > 0 and (i - 1) in signals_by_bar:
            sig = signals_by_bar[i - 1]
            applicable_equity = capital if config.capital_base == "current_equity" else float(config.initial_capital)
            current_risk_budget = round(applicable_equity * (config.sizing_value / 100.0), 2)

            # Check daily loss limit
            if daily_loss_tracker.get(c_date, 0.0) <= -max_daily_loss:
                all_skipped_trades.append(
                    SkippedTradeOut(
                        trade_number=len(all_skipped_trades) + 1,
                        symbol=sig.symbol,
                        direction=sig.direction,
                        time=c_time,
                        signal_price=c_open,
                        stop_loss=sig.stop_loss,
                        stop_distance=abs(c_open - sig.stop_loss),
                        risk_budget=current_risk_budget,
                        reason="MAX_DAILY_LOSS_REACHED",
                        details=f"Daily loss limit reached (₹{daily_loss_tracker.get(c_date, 0.0):,.2f} <= -₹{max_daily_loss:,.2f}).",
                        session_date=c_date,
                    )
                )
                continue

            # Check consecutive loss limits
            max_consec_limit = int(strategy.parameters.get("max_consecutive_losses", config.max_consecutive_losses))
            loss_streak_scope = str(strategy.parameters.get("loss_streak_scope", getattr(config, "loss_streak_scope", "session"))).lower()

            if loss_streak_scope == "global":
                if consecutive_losses_streak >= max_consec_limit:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=c_open,
                            stop_loss=sig.stop_loss,
                            stop_distance=abs(c_open - sig.stop_loss),
                            risk_budget=current_risk_budget,
                            reason="MAX_CONSECUTIVE_LOSSES_REACHED",
                            details=f"Global consecutive loss limit reached ({consecutive_losses_streak} consecutive losses >= {max_consec_limit} limit).",
                            session_date=c_date,
                        )
                    )
                    continue
            else:
                if consecutive_losses_today >= max_consec_limit:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=c_open,
                            stop_loss=sig.stop_loss,
                            stop_distance=abs(c_open - sig.stop_loss),
                            risk_budget=current_risk_budget,
                            reason="MAX_CONSECUTIVE_LOSSES_REACHED",
                            details=f"Consecutive loss limit reached for session ({consecutive_losses_today} losses >= {max_consec_limit} limit).",
                            session_date=c_date,
                        )
                    )
                    continue

            # Check max trades per day
            if daily_completed_trades >= max_trades_per_day:
                all_skipped_trades.append(
                    SkippedTradeOut(
                        trade_number=len(all_skipped_trades) + 1,
                        symbol=sig.symbol,
                        direction=sig.direction,
                        time=c_time,
                        signal_price=c_open,
                        stop_loss=sig.stop_loss,
                        stop_distance=abs(c_open - sig.stop_loss),
                        risk_budget=current_risk_budget,
                        reason="MAX_TRADES_PER_DAY_REACHED",
                        details=f"Max trades per day ({max_trades_per_day}) already executed for session.",
                        session_date=c_date,
                    )
                )
                continue

            # Check permitted entry start & cutoff
            permitted_start_str = strategy.parameters.get("permitted_entry_start")
            if permitted_start_str:
                try:
                    start_parts = [int(p) for p in str(permitted_start_str).split(":")]
                    entry_start_time = time(start_parts[0], start_parts[1])
                except Exception:
                    entry_start_time = time(9, 30)
                if c_tod < entry_start_time:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=c_open,
                            stop_loss=sig.stop_loss,
                            stop_distance=abs(c_open - sig.stop_loss),
                            risk_budget=current_risk_budget,
                            reason="BEFORE_ENTRY_START",
                            details=f"Signal fill at {c_tod.strftime('%H:%M')} is before permitted entry start {entry_start_time.strftime('%H:%M')}.",
                            session_date=c_date,
                        )
                    )
                    continue

            permitted_end_str = strategy.parameters.get("permitted_entry_end", "11:30")
            try:
                end_parts = [int(p) for p in permitted_end_str.split(":")]
                entry_end_time = time(end_parts[0], end_parts[1])
            except Exception:
                entry_end_time = time(11, 30)

            if c_tod > entry_end_time:
                all_skipped_trades.append(
                    SkippedTradeOut(
                        trade_number=len(all_skipped_trades) + 1,
                        symbol=sig.symbol,
                        direction=sig.direction,
                        time=c_time,
                        signal_price=c_open,
                        stop_loss=sig.stop_loss,
                        stop_distance=abs(c_open - sig.stop_loss),
                        risk_budget=current_risk_budget,
                        reason="PAST_ENTRY_CUTOFF",
                        details=f"Signal filled at {c_tod.strftime('%H:%M')} which is past permitted entry cutoff {entry_end_time.strftime('%H:%M')}.",
                        session_date=c_date,
                    )
                )
                continue

            # Don't enter right at or after intraday square-off
            if config.intraday_squareoff and c_tod >= INTRADAY_EXIT_TIME:
                continue

            # Calculate actual fill price with directional slippage
            entry_price = round(
                c_open + config.slippage_points
                if sig.direction == "LONG"
                else c_open - config.slippage_points,
                2,
            )

            # Strict Risk/Reward Enforcement: Re-anchor stop & target to actual execution price
            configured_rr = float(strategy.parameters.get("risk_reward_ratio", 2.0))
            if configured_rr <= 0:
                configured_rr = 2.0

            initial_stop_loss = round(sig.stop_loss, 2)
            if sig.direction == "LONG":
                # Validate structural stop against BOTH raw open (c_open) and slippage-adjusted fill (entry_price)
                if c_open <= initial_stop_loss or entry_price <= initial_stop_loss:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=entry_price,
                            stop_loss=initial_stop_loss,
                            stop_distance=0.0,
                            risk_budget=current_risk_budget,
                            reason="INVALID_STOP_AT_FILL",
                            details=(
                                f"Next-bar open ({c_open:.2f}) or slippage-adjusted fill ({entry_price:.2f}) "
                                f"gapped at/below structural LONG stop ({initial_stop_loss:.2f})."
                            ),
                            session_date=c_date,
                        )
                    )
                    continue
                risk_distance = round(entry_price - initial_stop_loss, 2)
                target_distance = round(configured_rr * risk_distance, 2)
                target = round(entry_price + target_distance, 2)
            else:
                # Validate structural stop against BOTH raw open (c_open) and slippage-adjusted fill (entry_price)
                if c_open >= initial_stop_loss or entry_price >= initial_stop_loss:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=entry_price,
                            stop_loss=initial_stop_loss,
                            stop_distance=0.0,
                            risk_budget=current_risk_budget,
                            reason="INVALID_STOP_AT_FILL",
                            details=(
                                f"Next-bar open ({c_open:.2f}) or slippage-adjusted fill ({entry_price:.2f}) "
                                f"gapped at/above structural SHORT stop ({initial_stop_loss:.2f})."
                            ),
                            session_date=c_date,
                        )
                    )
                    continue
                risk_distance = round(initial_stop_loss - entry_price, 2)
                target_distance = round(configured_rr * risk_distance, 2)
                target = round(entry_price - target_distance, 2)

            planned_rr = round(target_distance / max(0.01, risk_distance), 2)

            def _record_exec_rejection(reason_code: str) -> None:
                diag_obj = getattr(sig, "diagnostics", None) or {}
                execution_rejected_candidates.append({
                    "strategy": strategy_name,
                    "strategy_version": diag_obj.get("strategy_version", str(strategy_version)),
                    "stage": "execution",
                    "rejection_reason": reason_code,
                    "session_date": c_date,
                    "candle_index": sig.candle_index,
                    "candle_time": sig.candle_time,
                    "confirmation_close_time": diag_obj.get("ltf_confirmation_candle_close_time", c_time),
                    "confirmation_time_ist": diag_obj.get("entry_time_window_ist", c_tod.strftime("%H:%M")),
                    "symbol": sig.symbol,
                    "direction": sig.direction,
                    "confirmation_close": round(sig.entry_price, 2),
                    "next_bar_open": round(c_open, 2),
                    "stop_loss": initial_stop_loss,
                    "stop_distance": risk_distance,
                    "stop_loss_mode": getattr(sig, "stop_loss_mode", "structure"),
                    "risk_reward_ratio": configured_rr,
                    "orb_high": getattr(sig, "orb_high", 0.0) or 0.0,
                    "orb_low": getattr(sig, "orb_low", 0.0) or 0.0,
                    "orb_mid": diag_obj.get("orb_mid", 0.0),
                    "orb_width": diag_obj.get("orb_width", 0.0),
                    "breakout_buffer": getattr(sig, "breakout_buffer", 1.0) or 1.0,
                    "body_to_range_ratio": diag_obj.get("candle_body_to_range_ratio", 0.0),
                    "close_position": diag_obj.get("candle_close_position", 0.0),
                    "atr_value": getattr(sig, "atr_value", 0.0) or 0.0,
                    "setup_confirmed_time": getattr(sig, "setup_confirmed_time", None),
                })

            # Validate next-bar opening price against breakout boundary & entry gap when enabled by strategy
            if bool(strategy.parameters.get("require_next_open_outside_or", False)):
                sig_orh = getattr(sig, "orb_high", None)
                sig_orl = getattr(sig, "orb_low", None)
                check_buf = (
                    float(getattr(sig, "breakout_buffer", 0.0) or 0.0)
                    if bool(strategy.parameters.get("next_open_check_with_buffer", False))
                    else 0.0
                )
                if sig.direction == "LONG" and sig_orh is not None and sig_orh > 0:
                    min_valid_open = round(sig_orh + check_buf, 2)
                    if (
                        c_open <= sig_orh
                        or c_open < min_valid_open
                        or entry_price <= sig_orh
                        or entry_price < min_valid_open
                    ):
                        _record_exec_rejection("NEXT_BAR_OPEN_INSIDE_OR")
                        all_skipped_trades.append(
                            SkippedTradeOut(
                                trade_number=len(all_skipped_trades) + 1,
                                symbol=sig.symbol,
                                direction=sig.direction,
                                time=c_time,
                                signal_price=entry_price,
                                stop_loss=initial_stop_loss,
                                stop_distance=risk_distance,
                                risk_budget=current_risk_budget,
                                reason="NEXT_BAR_OPEN_INSIDE_OR",
                                details=(
                                    f"Next-bar open ({c_open:.2f}) or fill ({entry_price:.2f}) returned at/below "
                                    f"LONG breakout boundary ({min_valid_open:.2f})."
                                ),
                                session_date=c_date,
                            )
                        )
                        continue
                elif sig.direction == "SHORT" and sig_orl is not None and sig_orl > 0:
                    max_valid_open = round(sig_orl - check_buf, 2)
                    if (
                        c_open >= sig_orl
                        or c_open > max_valid_open
                        or entry_price >= sig_orl
                        or entry_price > max_valid_open
                    ):
                        _record_exec_rejection("NEXT_BAR_OPEN_INSIDE_OR")
                        all_skipped_trades.append(
                            SkippedTradeOut(
                                trade_number=len(all_skipped_trades) + 1,
                                symbol=sig.symbol,
                                direction=sig.direction,
                                time=c_time,
                                signal_price=entry_price,
                                stop_loss=initial_stop_loss,
                                stop_distance=risk_distance,
                                risk_budget=current_risk_budget,
                                reason="NEXT_BAR_OPEN_INSIDE_OR",
                                details=(
                                    f"Next-bar open ({c_open:.2f}) or fill ({entry_price:.2f}) returned at/above "
                                    f"SHORT breakout boundary ({max_valid_open:.2f})."
                                ),
                                session_date=c_date,
                            )
                        )
                        continue

            sig_atr_val = float(
                getattr(sig, "atr_value", None)
                or (getattr(sig, "diagnostics", None) or {}).get("atr_at_confirmation")
                or 0.0
            )
            max_gap_pts_raw = strategy.parameters.get("max_entry_gap_points")
            max_gap_atr_raw = strategy.parameters.get("max_entry_gap_atr_mult")
            max_gap_pts = float(max_gap_pts_raw) if max_gap_pts_raw is not None else 0.0
            max_gap_atr_mult = float(max_gap_atr_raw) if max_gap_atr_raw is not None else 0.0
            if max_gap_pts > 0 or max_gap_atr_mult > 0:
                open_gap_abs = abs(c_open - sig.entry_price)
                if max_gap_pts > 0 and open_gap_abs > max_gap_pts:
                    _record_exec_rejection("EXCESSIVE_ENTRY_GAP")
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=entry_price,
                            stop_loss=initial_stop_loss,
                            stop_distance=risk_distance,
                            risk_budget=current_risk_budget,
                            reason="EXCESSIVE_ENTRY_GAP",
                            details=(
                                f"Signal close ({sig.entry_price:.2f}) to next-bar open ({c_open:.2f}) gap "
                                f"of {open_gap_abs:.2f} pts exceeds max_entry_gap_points ({max_gap_pts:.2f})."
                            ),
                            session_date=c_date,
                        )
                    )
                    continue
                if max_gap_atr_mult > 0 and sig_atr_val > 0 and open_gap_abs > max_gap_atr_mult * sig_atr_val:
                    _record_exec_rejection("EXCESSIVE_ENTRY_GAP")
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=entry_price,
                            stop_loss=initial_stop_loss,
                            stop_distance=risk_distance,
                            risk_budget=current_risk_budget,
                            reason="EXCESSIVE_ENTRY_GAP",
                            details=(
                                f"Signal close ({sig.entry_price:.2f}) to next-bar open ({c_open:.2f}) gap "
                                f"of {open_gap_abs:.2f} pts exceeds {max_gap_atr_mult:.2f}x ATR ({max_gap_atr_mult * sig_atr_val:.2f} pts)."
                            ),
                            session_date=c_date,
                        )
                    )
                    continue

            if bool(strategy.parameters.get("enforce_fill_extension_limit", False)):
                sig_orh_ext = getattr(sig, "orb_high", None)
                sig_orl_ext = getattr(sig, "orb_low", None)
                fill_ext_pts = None
                if sig.direction == "LONG" and sig_orh_ext is not None and sig_orh_ext > 0:
                    fill_ext_pts = entry_price - float(sig_orh_ext)
                elif sig.direction == "SHORT" and sig_orl_ext is not None and sig_orl_ext > 0:
                    fill_ext_pts = float(sig_orl_ext) - entry_price
                if fill_ext_pts is not None:
                    max_f_ext_raw = strategy.parameters.get("max_entry_extension_points")
                    max_f_atr_raw = strategy.parameters.get("max_entry_extension_atr_mult")
                    max_f_ext = float(max_f_ext_raw) if max_f_ext_raw is not None else 0.0
                    max_f_atr = float(max_f_atr_raw) if max_f_atr_raw is not None else 0.0
                    if (max_f_ext > 0 and fill_ext_pts > max_f_ext) or (
                        max_f_atr > 0 and sig_atr_val > 0 and fill_ext_pts > max_f_atr * sig_atr_val
                    ):
                        _record_exec_rejection("OVEREXTENDED_AT_ENTRY_OPEN")
                        all_skipped_trades.append(
                            SkippedTradeOut(
                                trade_number=len(all_skipped_trades) + 1,
                                symbol=sig.symbol,
                                direction=sig.direction,
                                time=c_time,
                                signal_price=entry_price,
                                stop_loss=initial_stop_loss,
                                stop_distance=risk_distance,
                                risk_budget=current_risk_budget,
                                reason="OVEREXTENDED_AT_ENTRY_OPEN",
                                details=f"Actual fill extension ({fill_ext_pts:.2f} pts) beyond OR exceeded configured extension limit.",
                                session_date=c_date,
                            )
                        )
                        continue

            # Validate stop distance against max and min constraints at execution fill if configured
            max_stop_param = strategy.parameters.get("max_stop_distance_points")
            if max_stop_param is not None and float(max_stop_param) > 0:
                max_stop = float(max_stop_param)
                if risk_distance > max_stop:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=entry_price,
                            stop_loss=initial_stop_loss,
                            stop_distance=risk_distance,
                            risk_budget=current_risk_budget,
                            reason="EXCEEDS_MAX_STOP_DISTANCE",
                            details=f"Required stop distance {risk_distance:.2f} pts exceeds maximum allowed {max_stop:.2f} pts after execution fill.",
                            session_date=c_date,
                        )
                    )
                    continue

            min_stop_param = strategy.parameters.get("min_stop_distance_points")
            if min_stop_param is not None and float(min_stop_param) > 0:
                min_stop = float(min_stop_param)
                if risk_distance < min_stop:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=entry_price,
                            stop_loss=initial_stop_loss,
                            stop_distance=risk_distance,
                            risk_budget=current_risk_budget,
                            reason="BELOW_MIN_STOP_DISTANCE",
                            details=f"Stop distance {risk_distance:.2f} pts is below minimum valid {min_stop:.2f} pts.",
                            session_date=c_date,
                        )
                    )
                    continue

            # All-in Risk Budget Position Sizing:
            # Guarantees stop-out loss (stop distance + 2x slippage + round-trip brokerage) <= risk budget
            point_value = config.point_value if config.execution_model == "synthetic_index" else 1.0
            lot_step = max(1, config.lot_size)
            exceeds_risk_budget = False
            risk_budget_note = None

            if config.sizing_type == "risk_pct":
                risk_budget = round(applicable_equity * (config.sizing_value / 100.0), 2)
                est_brokerage = round(config.cost_model.brokerage_per_order * 2.0, 2)
                available_risk_budget = max(0.0, risk_budget - est_brokerage)

                # Total per-unit stop-out price risk factoring in entry and exit slippage
                per_unit_stop_risk = max(0.01, (risk_distance + 2.0 * config.slippage_points) * point_value)
                raw_units = int(available_risk_budget / per_unit_stop_risk)
                raw_lots = raw_units // lot_step
                actual_risk_inr = round(lot_step * per_unit_stop_risk + est_brokerage, 2)

                # Initial margin estimation (approx 11% for NIFTY futures, 5% for synthetic index)
                margin_pct = 0.11 if config.execution_model == "nifty_futures" else 0.05
                est_margin_req = round(entry_price * lot_step * point_value * margin_pct, 2)
                available_capital = round(applicable_equity, 2)

                # 1. Check capital / margin requirement first
                if available_capital < est_margin_req:
                    all_skipped_trades.append(
                        SkippedTradeOut(
                            trade_number=len(all_skipped_trades) + 1,
                            symbol=sig.symbol,
                            direction=sig.direction,
                            time=c_time,
                            signal_price=entry_price,
                            stop_loss=initial_stop_loss,
                            stop_distance=risk_distance,
                            risk_budget=risk_budget,
                            reason="INSUFFICIENT_MARGIN_OR_CAPITAL",
                            details=(
                                f"Capital: ₹{available_capital:,.0f} | Required Margin: ₹{est_margin_req:,.2f} "
                                f"for min 1 lot ({lot_step} units at ₹{entry_price:,.2f}) exceeds available capital. Trade skipped."
                            ),
                            session_date=c_date,
                            capital=available_capital,
                            risk_pct=config.sizing_value,
                            lot_size=lot_step,
                            point_value=point_value,
                            min_lot_risk=actual_risk_inr,
                            margin_required=est_margin_req,
                            affordable_quantity=0,
                        )
                    )
                    continue

                # 2. Check risk budget affordability
                if raw_lots >= 1:
                    qty = raw_lots * lot_step
                    exceeds_risk_budget = False
                    risk_budget_note = None
                else:
                    if config.skip_if_exceeds_risk_budget:
                        all_skipped_trades.append(
                            SkippedTradeOut(
                                trade_number=len(all_skipped_trades) + 1,
                                symbol=sig.symbol,
                                direction=sig.direction,
                                time=c_time,
                                signal_price=entry_price,
                                stop_loss=initial_stop_loss,
                                stop_distance=risk_distance,
                                risk_budget=risk_budget,
                                reason="RISK_BUDGET_BELOW_MINIMUM_LOT",
                                details=(
                                    f"Capital: ₹{available_capital:,.0f} | Risk: {config.sizing_value:.1f}% | Budget: ₹{risk_budget:,.2f} | "
                                    f"Stop: {risk_distance:.2f} pts | Lot: {lot_step} units | 1-Lot Stop Risk: ₹{actual_risk_inr:,.2f} "
                                    f"({risk_distance:.2f} pts stop + {2.0 * config.slippage_points:.2f} pts slippage + ₹{est_brokerage:.2f} costs) | "
                                    f"Affordable Qty: 0 lots | Margin Status: SUFFICIENT (Req: ₹{est_margin_req:,.2f} <= Capital: ₹{available_capital:,.2f}). "
                                    f"1-lot risk exceeds the {config.sizing_value:.1f}% risk budget."
                                ),
                                session_date=c_date,
                                capital=available_capital,
                                risk_pct=config.sizing_value,
                                lot_size=lot_step,
                                point_value=point_value,
                                min_lot_risk=actual_risk_inr,
                                margin_required=est_margin_req,
                                affordable_quantity=0,
                            )
                        )
                        continue
                    else:
                        qty = lot_step
                        exceeds_risk_budget = actual_risk_inr > risk_budget
                        risk_budget_note = (
                            f"Minimum position of 1 lot ({lot_step} qty) risks ₹{actual_risk_inr:,.2f} all-in, "
                            f"which exceeds the configured {config.sizing_value:.1f}% risk budget (₹{risk_budget:,.2f})."
                        )
            elif config.sizing_type == "capital_pct":
                alloc = applicable_equity * (config.sizing_value / 100.0)
                risk_budget = round(alloc, 2)
                raw_units = int(alloc / (entry_price * point_value)) if entry_price > 0 else lot_step
                raw_lots = raw_units // lot_step
                qty = max(lot_step, raw_lots * lot_step)
            else:  # fixed_qty
                raw_lots = int(config.sizing_value) // lot_step
                qty = max(lot_step, raw_lots * lot_step)
                risk_budget = round(qty * risk_distance * point_value, 2)

            trade_diagnostics: dict[str, Any] | None = None
            raw_sig_diag = getattr(sig, "diagnostics", None)
            cfg_cont_override = str(getattr(config, "continuation_mode", "none") or "none").lower()
            raw_max_trade_loss = float(getattr(config, "max_trade_loss_amount", 0.0) or strategy.parameters.get("max_trade_loss_amount", 0.0) or 0.0)
            if isinstance(raw_sig_diag, dict) or cfg_cont_override != "none" or abs(raw_max_trade_loss) > 0:
                trade_diagnostics = dict(raw_sig_diag) if isinstance(raw_sig_diag, dict) else {}
                sig_orh_val = getattr(sig, "orb_high", None)
                sig_orl_val = getattr(sig, "orb_low", None)
                fill_to_or_ext = None
                if sig.direction == "LONG" and sig_orh_val is not None:
                    fill_to_or_ext = round(entry_price - float(sig_orh_val), 2)
                elif sig.direction == "SHORT" and sig_orl_val is not None:
                    fill_to_or_ext = round(float(sig_orl_val) - entry_price, 2)
                signed_gap = (
                    round(c_open - sig.entry_price, 2)
                    if sig.direction == "LONG"
                    else round(sig.entry_price - c_open, 2)
                )
                trade_diagnostics.update({
                    "next_bar_open_time": c_time,
                    "next_bar_open_price": round(c_open, 2),
                    "actual_fill_price": round(entry_price, 2),
                    "signal_close_to_next_open_gap": signed_gap,
                    "signal_close_to_next_open_gap_abs": round(abs(c_open - sig.entry_price), 2),
                    "actual_fill_to_or_boundary": fill_to_or_ext,
                    "entry_bar_ohlc": {
                        "open": round(c_open, 2),
                        "high": round(c_high, 2),
                        "low": round(c_low, 2),
                        "close": round(c_close, 2),
                    },
                })

            trade_count += 1
            current_position = SimulatedTrade(
                trade_number=trade_count,
                symbol=sig.symbol,
                direction=sig.direction,
                entry_time=c_time,
                entry_price=entry_price,
                quantity=qty,
                stop_loss=initial_stop_loss,
                target=target,
                entry_bar_idx=i,
                session_date=c_date,
                planned_risk_points=risk_distance,
                planned_reward_points=target_distance,
                planned_rr=planned_rr,
                risk_budget=risk_budget,
                exceeds_risk_budget=exceeds_risk_budget,
                risk_budget_note=risk_budget_note,
                orb_high=getattr(sig, "orb_high", None),
                orb_low=getattr(sig, "orb_low", None),
                breakout_buffer=getattr(sig, "breakout_buffer", 1.0),
                point_value=point_value,
                execution_model=config.execution_model,
                signal_price=sig.entry_price,
                diagnostics=trade_diagnostics,
            )
        elif current_position is not None and i > 0 and (i - 1) in signals_by_bar:
            sig = signals_by_bar[i - 1]
            applicable_equity = capital if config.capital_base == "current_equity" else float(config.initial_capital)
            current_risk_budget = round(applicable_equity * (config.sizing_value / 100.0), 2)
            all_skipped_trades.append(
                SkippedTradeOut(
                    trade_number=len(all_skipped_trades) + 1,
                    symbol=sig.symbol,
                    direction=sig.direction,
                    time=c_time,
                    signal_price=c_open,
                    stop_loss=sig.stop_loss,
                    stop_distance=round(abs(c_open - sig.stop_loss), 2),
                    risk_budget=current_risk_budget,
                    reason="IN_OPEN_POSITION",
                    details=(
                        f"Signal skipped at open of bar because Trade #{current_position.trade_number} "
                        f"({current_position.direction} entered at {current_position.entry_time}) is still open."
                    ),
                    session_date=c_date,
                )
            )

        # B. Evaluate Active Position (including the entry candle on which it just opened!)
        if current_position is not None:
            pos = current_position
            # Holding-Period Convention: Entry candle is Holding Bar 1 (`i - pos.entry_bar_idx + 1`).
            # Applied consistently across `max_holding_bars`, `no_follow_through_bars`, and `holding_duration_bars`.
            holding_bars = i - pos.entry_bar_idx + 1
            is_entry_bar = i == pos.entry_bar_idx

            # 0. Mandatory 15:15 IST Intraday Square-Off at Open:
            # If an existing position is ever active on a candle opening at or after 15:15:00 IST,
            # square off immediately at the 15:15 open without evaluating post-15:15 intrabar highs/lows.
            if config.intraday_squareoff and c_tod >= INTRADAY_EXIT_TIME:
                exit_price = c_open - config.slippage_points if pos.direction == "LONG" else c_open + config.slippage_points
                pos.close(c_time, exit_price, "END_OF_DAY", holding_bars, config.cost_model, slippage_points=config.slippage_points)
            else:
                # 1. Check Hard Stop and Target FIRST using the `pos.stop_loss` active at the START of this candle.
                #    This eliminates look-ahead bias where an intrabar MFE spike promotes `stop_loss` to breakeven
                #    and triggers a breakeven stop on the very same candle.
                raw_cfg_max_loss = float(
                    getattr(config, "max_trade_loss_amount", 0.0)
                    or strategy.parameters.get("max_trade_loss_amount", 0.0)
                    or 0.0
                )
                max_trade_loss_amt = abs(raw_cfg_max_loss)

                if pos.direction == "LONG":
                    effective_stop_loss = pos.stop_loss
                    stop_exit_reason = (
                        "BREAKEVEN"
                        if pos.stop_loss >= pos.entry_price and (pos.stop_loss - pos.entry_price) <= 5.0
                        else ("TRAILING_STOP" if pos.stop_loss > pos.initial_stop_loss else "STOP_LOSS")
                    )
                    if max_trade_loss_amt > 0 and pos.quantity > 0 and point_value > 0:
                        max_loss_pts = max_trade_loss_amt / (pos.quantity * point_value)
                        max_loss_stop_price = round(pos.entry_price - max_loss_pts, 2)
                        if max_loss_stop_price > effective_stop_loss:
                            effective_stop_loss = max_loss_stop_price
                            stop_exit_reason = "MAX_LOSS_STOP"

                    hit_target = c_high >= pos.target
                    hit_stop = c_low <= effective_stop_loss
                    stop_base_price = effective_stop_loss if is_entry_bar else min(c_open, effective_stop_loss)

                    # Collision handling: both target and stop touched inside candle
                    if hit_target and hit_stop:
                        if pos.diagnostics is None:
                            pos.diagnostics = {}
                        pos.diagnostics["intrabar_ambiguous_dual_touch"] = True
                        pos.diagnostics["collision_policy_applied"] = config.collision_policy
                        if config.collision_policy == "conservative_stop_first":
                            exit_price = stop_base_price - config.slippage_points
                            pos.close(c_time, exit_price, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                        else:
                            if c_close >= c_open:
                                exit_price = min(c_high, pos.target) - config.slippage_points
                                pos.close(c_time, exit_price, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                            else:
                                exit_price = stop_base_price - config.slippage_points
                                pos.close(c_time, exit_price, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    elif hit_stop:
                        exit_price = stop_base_price - config.slippage_points
                        pos.close(c_time, exit_price, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    elif hit_target:
                        exit_price = min(c_high, pos.target) - config.slippage_points
                        pos.close(c_time, exit_price, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)

                elif pos.direction == "SHORT":
                    effective_stop_loss = pos.stop_loss
                    stop_exit_reason = (
                        "BREAKEVEN"
                        if pos.stop_loss <= pos.entry_price and (pos.entry_price - pos.stop_loss) <= 5.0
                        else ("TRAILING_STOP" if pos.stop_loss < pos.initial_stop_loss else "STOP_LOSS")
                    )
                    if max_trade_loss_amt > 0 and pos.quantity > 0 and point_value > 0:
                        max_loss_pts = max_trade_loss_amt / (pos.quantity * point_value)
                        max_loss_stop_price = round(pos.entry_price + max_loss_pts, 2)
                        if max_loss_stop_price < effective_stop_loss:
                            effective_stop_loss = max_loss_stop_price
                            stop_exit_reason = "MAX_LOSS_STOP"

                    hit_target = c_low <= pos.target
                    hit_stop = c_high >= effective_stop_loss
                    stop_base_price = effective_stop_loss if is_entry_bar else max(c_open, effective_stop_loss)

                    if hit_target and hit_stop:
                        if pos.diagnostics is None:
                            pos.diagnostics = {}
                        pos.diagnostics["intrabar_ambiguous_dual_touch"] = True
                        pos.diagnostics["collision_policy_applied"] = config.collision_policy
                        if config.collision_policy == "conservative_stop_first":
                            exit_price = stop_base_price + config.slippage_points
                            pos.close(c_time, exit_price, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                        else:
                            if c_close <= c_open:
                                exit_price = max(c_low, pos.target) + config.slippage_points
                                pos.close(c_time, exit_price, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                            else:
                                exit_price = stop_base_price + config.slippage_points
                                pos.close(c_time, exit_price, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    elif hit_stop:
                        exit_price = stop_base_price + config.slippage_points
                        pos.close(c_time, exit_price, stop_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    elif hit_target:
                        exit_price = max(c_low, pos.target) + config.slippage_points
                        pos.close(c_time, exit_price, "TARGET", holding_bars, config.cost_model, slippage_points=config.slippage_points)

                if pos.exit_reason == "MAX_LOSS_STOP":
                    if pos.diagnostics is None:
                        pos.diagnostics = {}
                    pos.diagnostics["max_trade_loss_cap_triggered"] = True
                    pos.diagnostics["max_trade_loss_amount"] = max_trade_loss_amt
                    pos.diagnostics["max_loss_stop_price"] = effective_stop_loss

                # 2. Update MFE & MAE with bounded intrabar OHLC attribution:
                #    - Surviving bars (`pos.exit_time is None`): full candle `[c_low, c_high]` was experienced while open.
                #    - `STOP_LOSS` exit bars: OHLC cannot prove favorable extremes (`c_high` for LONG / `c_low` for SHORT)
                #      occurred prior to stop touch, so favorable excursion is bounded to the bar open (0 on entry bar),
                #      and adverse excursion is bounded to the stop touch level (`stop_base_price`).
                #    - `TARGET` exit bars: favorable excursion is bounded to `pos.target` rather than crediting post-target
                #      extremes after the trade has already exited.
                if pos.direction == "LONG":
                    if pos.exit_reason in ("STOP_LOSS", "BREAKEVEN", "TRAILING_STOP", "MAX_LOSS_STOP"):
                        fav = 0.0 if is_entry_bar else max(0.0, c_open - pos.entry_price)
                        adv = max(0.0, pos.entry_price - stop_base_price)
                    elif pos.exit_reason == "TARGET":
                        fav = max(0.0, min(c_high, pos.target) - pos.entry_price)
                        adv = max(0.0, pos.entry_price - c_low)
                    else:
                        fav = max(0.0, c_high - pos.entry_price)
                        adv = max(0.0, pos.entry_price - c_low)
                else:
                    if pos.exit_reason in ("STOP_LOSS", "BREAKEVEN", "TRAILING_STOP", "MAX_LOSS_STOP"):
                        fav = 0.0 if is_entry_bar else max(0.0, pos.entry_price - c_open)
                        adv = max(0.0, stop_base_price - pos.entry_price)
                    elif pos.exit_reason == "TARGET":
                        fav = max(0.0, pos.entry_price - max(c_low, pos.target))
                        adv = max(0.0, c_high - pos.entry_price)
                    else:
                        fav = max(0.0, pos.entry_price - c_low)
                        adv = max(0.0, c_high - pos.entry_price)

                pos.mfe_points = max(pos.mfe_points, fav)
                pos.mae_points = max(pos.mae_points, adv)
                pos.mfe_r = round(pos.mfe_points / max(0.01, pos.planned_risk_points), 2)
                pos.mae_r = round(pos.mae_points / max(0.01, pos.planned_risk_points), 2)

                # 3. If the position survived this candle's intrabar stop/target checks:
                #    - Track post-entry continuation progress (MFE trajectory, OR boundary hold, new favourable extreme).
                #    - Promote stop_loss to breakeven / multi-stage protection for SUBSEQUENT candles if MFE threshold was reached.
                #    - Evaluate end-of-bar exits (`END_OF_DAY`, `TIME_STOP`, Post-Entry Continuation, `NO_FOLLOW_THROUGH`, `FAILED_BREAKOUT`).
                if pos.exit_time is None:
                    pos.bar_mfe_r_history.append(pos.mfe_r)
                    if pos.direction == "LONG":
                        if c_high > pos.confirm_extreme:
                            pos.made_new_fav_extreme = True
                    else:
                        if c_low < pos.confirm_extreme:
                            pos.made_new_fav_extreme = True

                    cont_hold_buf = float(strategy.parameters.get("continuation_hold_buffer_points", 0.0) or 0.0)
                    if pos.direction == "LONG" and pos.orb_high is not None and pos.orb_high > 0:
                        close_outside_or = c_close > (pos.orb_high + cont_hold_buf)
                    elif pos.direction == "SHORT" and pos.orb_low is not None and pos.orb_low > 0:
                        close_outside_or = c_close < (pos.orb_low - cont_hold_buf)
                    else:
                        close_outside_or = True

                    if close_outside_or:
                        pos.bars_held_outside_or += 1
                    else:
                        pos.all_closes_outside_or = False

                    if config.enable_breakeven_stop and pos.mfe_r >= config.breakeven_trigger_r:
                        if pos.direction == "LONG":
                            pos.stop_loss = max(pos.stop_loss, pos.entry_price)
                        else:
                            pos.stop_loss = min(pos.stop_loss, pos.entry_price)

                    # Multi-Stage Profit Protection (Stage C — Independently Toggleable Stages):
                    # Applied strictly for SUBSEQUENT candles after MFE threshold is achieved on this completed bar.
                    if bool(strategy.parameters.get("enable_profit_protection", False)):
                        en_risk_cut = bool(strategy.parameters.get("enable_protect_stage_risk_cut", True))
                        en_be = bool(strategy.parameters.get("enable_protect_stage_breakeven", True))
                        en_swing = bool(strategy.parameters.get("enable_protect_stage_swing_trail", True))
                        en_lock = bool(strategy.parameters.get("enable_protect_stage_profit_lock", True))

                        protect_act_r = float(strategy.parameters.get("profit_protect_activation_r", 0.40))
                        protect_stop_r = float(strategy.parameters.get("profit_protect_stop_r", -0.45))
                        be_r = float(strategy.parameters.get("profit_protect_breakeven_r", 0.75))
                        be_offset_pts = float(strategy.parameters.get("profit_protect_be_offset_points", 2.0))
                        swing_r = float(strategy.parameters.get("swing_trail_activation_r", 0.90))
                        swing_floor_r = float(strategy.parameters.get("swing_trail_floor_r", 0.25))
                        lock_1r = float(strategy.parameters.get("profit_lock_1r_trigger", 1.00))
                        lock_1r_floor = float(strategy.parameters.get("profit_lock_1r_floor", 0.50))
                        use_swing_trail = bool(strategy.parameters.get("enable_ltf_swing_trail", False))
                        risk_pts = pos.planned_risk_points

                        if pos.direction == "LONG":
                            if en_lock and pos.mfe_r >= lock_1r:
                                pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + lock_1r_floor * risk_pts, 2))
                                if use_swing_trail:
                                    pos.stop_loss = max(pos.stop_loss, round(c_low - 2.0, 2))
                            elif en_swing and pos.mfe_r >= swing_r:
                                pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + swing_floor_r * risk_pts, 2))
                                if use_swing_trail:
                                    pos.stop_loss = max(pos.stop_loss, round(c_low - 2.0, 2))
                            elif en_be and pos.mfe_r >= be_r:
                                pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + be_offset_pts, 2))
                            elif en_risk_cut and pos.mfe_r >= protect_act_r:
                                pos.stop_loss = max(pos.stop_loss, round(pos.entry_price + protect_stop_r * risk_pts, 2))
                        else:  # SHORT
                            if en_lock and pos.mfe_r >= lock_1r:
                                pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - lock_1r_floor * risk_pts, 2))
                                if use_swing_trail:
                                    pos.stop_loss = min(pos.stop_loss, round(c_high + 2.0, 2))
                            elif en_swing and pos.mfe_r >= swing_r:
                                pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - swing_floor_r * risk_pts, 2))
                                if use_swing_trail:
                                    pos.stop_loss = min(pos.stop_loss, round(c_high + 2.0, 2))
                            elif en_be and pos.mfe_r >= be_r:
                                pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - be_offset_pts, 2))
                            elif en_risk_cut and pos.mfe_r >= protect_act_r:
                                pos.stop_loss = min(pos.stop_loss, round(pos.entry_price - protect_stop_r * risk_pts, 2))

                    cfg_cont_mode = str(getattr(config, "continuation_mode", "none") or "none").lower()
                    if cfg_cont_mode != "none":
                        cont_mode = cfg_cont_mode
                        cont_win_bars = int(getattr(config, "continuation_window_bars", 2) or 2)
                        raw_cfg_mfe = getattr(config, "continuation_min_mfe_r", 0.15)
                        cont_min_mfe_r = float(raw_cfg_mfe) if raw_cfg_mfe is not None else 0.15
                    else:
                        cont_mode = str(strategy.parameters.get("continuation_mode") or "none").lower()
                        cont_win_bars = int(strategy.parameters.get("continuation_window_bars", 2) or 2)
                        cont_min_mfe_r = float(strategy.parameters.get("continuation_min_mfe_r", 0.20) or 0.20)

                    cont_exit_reason: str | None = None
                    if cont_mode != "none":
                        if cont_mode == "mfe_only":
                            if holding_bars >= cont_win_bars and pos.mfe_r < cont_min_mfe_r:
                                cont_exit_reason = "NO_FOLLOW_THROUGH"
                        elif cont_mode == "structural_hold":
                            if not close_outside_or:
                                cont_exit_reason = "FAILED_BREAKOUT"
                        elif cont_mode == "hold_protects_consolidation":
                            if holding_bars >= cont_win_bars and pos.mfe_r < cont_min_mfe_r and (
                                not close_outside_or or not pos.all_closes_outside_or
                            ):
                                cont_exit_reason = "NO_FOLLOW_THROUGH"
                        elif cont_mode == "require_both_mfe_and_hold":
                            if holding_bars >= cont_win_bars and (pos.mfe_r < cont_min_mfe_r or not close_outside_or):
                                cont_exit_reason = "NO_FOLLOW_THROUGH"
                        elif cont_mode == "require_mfe_and_new_extreme":
                            if holding_bars >= cont_win_bars and (pos.mfe_r < cont_min_mfe_r or not pos.made_new_fav_extreme):
                                cont_exit_reason = "NO_FOLLOW_THROUGH"
                        elif cont_mode == "hold_and_new_extreme_protects":
                            if (
                                holding_bars >= cont_win_bars
                                and pos.mfe_r < cont_min_mfe_r
                                and not (close_outside_or and pos.made_new_fav_extreme)
                            ):
                                cont_exit_reason = "NO_FOLLOW_THROUGH"

                    is_intraday_squareoff = config.intraday_squareoff and c_close_tod >= INTRADAY_EXIT_TIME
                    if is_intraday_squareoff:
                        exit_price = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                        pos.close(c_close_ts, exit_price, "END_OF_DAY", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    elif holding_bars >= config.max_holding_bars:
                        exit_price = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                        pos.close(c_close_ts, exit_price, "TIME_STOP", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    elif cont_exit_reason is not None:
                        exit_price = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                        pos.close(c_close_ts, exit_price, cont_exit_reason, holding_bars, config.cost_model, slippage_points=config.slippage_points)
                        if isinstance(pos.diagnostics, dict):
                            pos.diagnostics["continuation_exit_triggered"] = True
                    elif config.enable_no_follow_through_exit and holding_bars >= config.no_follow_through_bars and pos.mfe_r < config.no_follow_through_min_r:
                        exit_price = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                        pos.close(c_close_ts, exit_price, "NO_FOLLOW_THROUGH", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                    elif (
                        config.enable_failed_breakout_exit
                        and pos.orb_high is not None
                        and pos.orb_low is not None
                        and pos.orb_high > 0
                        and pos.orb_low > 0
                    ):
                        buf = pos.breakout_buffer
                        is_inside_orb = False
                        if pos.direction == "LONG":
                            if c_close < (pos.orb_high - buf):
                                is_inside_orb = True
                        else:
                            if c_close > (pos.orb_low + buf):
                                is_inside_orb = True

                        if is_inside_orb:
                            pos.failed_breakout_closes += 1
                            if pos.failed_breakout_closes >= config.failed_breakout_confirmation_bars:
                                exit_price = c_close - config.slippage_points if pos.direction == "LONG" else c_close + config.slippage_points
                                pos.close(c_close_ts, exit_price, "FAILED_BREAKOUT", holding_bars, config.cost_model, slippage_points=config.slippage_points)
                        else:
                            pos.failed_breakout_closes = 0

            # If position was closed this bar
            if pos.exit_time is not None:
                if isinstance(pos.diagnostics, dict):
                    exit_ist_str = datetime.fromtimestamp(pos.exit_time, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
                    nb_open = float(pos.diagnostics.get("next_bar_open_price", pos.entry_price))
                    orh_d = pos.orb_high or 0.0
                    orl_d = pos.orb_low or 0.0
                    inside_or_open = (
                        (nb_open <= orh_d) if (pos.direction == "LONG" and orh_d > 0)
                        else ((nb_open >= orl_d) if (pos.direction == "SHORT" and orl_d > 0) else False)
                    )
                    if pos.net_pnl > 0:
                        failure_class = "WIN_TARGET_REACHED" if pos.exit_reason == "TARGET" else "WIN_POSITIVE_EXIT"
                    elif inside_or_open:
                        failure_class = "FAILED_NEXT_OPEN_INSIDE_OR"
                    elif pos.exit_reason == "FAILED_BREAKOUT" and pos.holding_duration_bars == 1:
                        failure_class = "FAILED_IMMEDIATE_BAR1_REVERSAL"
                    elif pos.mfe_r >= 0.40:
                        failure_class = "FAILED_GAVE_BACK_INITIAL_MFE_OVER_0.4R"
                    elif pos.mfe_r < 0.25 and pos.exit_reason in ("NO_FOLLOW_THROUGH", "FAILED_BREAKOUT"):
                        failure_class = "FAILED_NO_FOLLOW_THROUGH_UNDER_0.25R"
                    elif float(pos.diagnostics.get("candle_body_to_range_ratio", 1.0) or 1.0) < 0.35:
                        failure_class = "FAILED_WEAK_CONFIRMATION_BODY"
                    elif pos.diagnostics.get("ema_trend_context") == "COUNTER_TREND":
                        failure_class = "FAILED_COUNTER_HTF_TREND"
                    elif pos.diagnostics.get("entry_time_window_ist") in ("10:30", "10:45", "11:00", "11:30"):
                        failure_class = "FAILED_WEAK_ENTRY_TIME_WINDOW"
                    else:
                        failure_class = f"LOSS_{pos.exit_reason}"

                    if pos.net_pnl > 0:
                        lifecycle_state = "WIN_TARGET_REACHED" if pos.exit_reason == "TARGET" else "WIN_PROTECTED_OR_TIMED_EXIT"
                    elif inside_or_open or (pos.holding_duration_bars == 1 and pos.exit_reason in ("FAILED_BREAKOUT", "STOP_LOSS")):
                        lifecycle_state = "IMMEDIATE_BREAKOUT_REJECTION"
                    elif pos.mfe_r >= 0.40:
                        lifecycle_state = "PROFITABLE_EXCURSION_REVERSED"
                    elif pos.holding_duration_bars >= 2 and (not pos.all_closes_outside_or or pos.exit_reason == "FAILED_BREAKOUT") and pos.bars_held_outside_or >= 1:
                        lifecycle_state = "ACCEPTED_BREAKOUT_LOST_CONTINUATION"
                    elif pos.mfe_r < 0.25:
                        lifecycle_state = "NO_MEANINGFUL_FAVOURABLE_PROGRESS"
                    else:
                        lifecycle_state = "MODERATE_PROGRESS_STOPPED_OUT"

                    eff_cfg_cont = str(getattr(config, "continuation_mode", "none") or "none").lower()
                    if eff_cfg_cont != "none":
                        applied_cont_mode = eff_cfg_cont
                        applied_cont_win = int(getattr(config, "continuation_window_bars", 2) or 2)
                        raw_applied_mfe = getattr(config, "continuation_min_mfe_r", 0.15)
                        applied_cont_mfe = float(raw_applied_mfe) if raw_applied_mfe is not None else 0.15
                    else:
                        applied_cont_mode = str(strategy.parameters.get("continuation_mode") or "none").lower()
                        applied_cont_win = int(strategy.parameters.get("continuation_window_bars", 2) or 2)
                        applied_cont_mfe = float(strategy.parameters.get("continuation_min_mfe_r", 0.20) or 0.20)

                    # Evaluate whether an early exit sacrificed an eventual same-session initial target hit before initial SL
                    eventual_target_sacrificed = False
                    if pos.exit_reason in ("NO_FOLLOW_THROUGH", "FAILED_BREAKOUT", "TIME_STOP", "BREAKEVEN", "TRAILING_STOP", "MAX_LOSS_STOP"):
                        for fwd_idx in range(i + 1, len(candles)):
                            fc = candles[fwd_idx]
                            fc_dt = datetime.fromtimestamp(int(fc["time"]), tz=timezone.utc).astimezone(IST)
                            if fc_dt.date() != c_date:
                                break
                            if config.intraday_squareoff and fc_dt.time() >= INTRADAY_EXIT_TIME:
                                break
                            fc_open = float(fc["open"])
                            fc_high = float(fc["high"])
                            fc_low = float(fc["low"])
                            fc_close = float(fc["close"])
                            if pos.direction == "LONG":
                                f_tgt = fc_high >= pos.target
                                f_sl = fc_low <= pos.initial_stop_loss
                                if f_tgt and f_sl:
                                    if config.collision_policy == "conservative_stop_first" or fc_close < fc_open:
                                        break
                                    eventual_target_sacrificed = True
                                    break
                                elif f_sl:
                                    break
                                elif f_tgt:
                                    eventual_target_sacrificed = True
                                    break
                            else:
                                f_tgt = fc_low <= pos.target
                                f_sl = fc_high >= pos.initial_stop_loss
                                if f_tgt and f_sl:
                                    if config.collision_policy == "conservative_stop_first" or fc_close > fc_open:
                                        break
                                    eventual_target_sacrificed = True
                                    break
                                elif f_sl:
                                    break
                                elif f_tgt:
                                    eventual_target_sacrificed = True
                                    break

                    pos.diagnostics.update({
                        "mfe_points": round(pos.mfe_points, 2),
                        "mfe_r": round(pos.mfe_r, 2),
                        "mfe_r_bar1": pos.bar_mfe_r_history[0] if len(pos.bar_mfe_r_history) >= 1 else round(pos.mfe_r, 2),
                        "mfe_r_bar2": pos.bar_mfe_r_history[1] if len(pos.bar_mfe_r_history) >= 2 else None,
                        "mfe_r_bar3": pos.bar_mfe_r_history[2] if len(pos.bar_mfe_r_history) >= 3 else None,
                        "made_new_fav_extreme": pos.made_new_fav_extreme,
                        "all_closes_outside_or": pos.all_closes_outside_or,
                        "or_acceptance_failed": not pos.all_closes_outside_or,
                        "bars_held_outside_or": pos.bars_held_outside_or,
                        "continuation_mode_applied": applied_cont_mode,
                        "continuation_window_bars": applied_cont_win,
                        "continuation_min_mfe_r": applied_cont_mfe,
                        "continuation_exit_triggered": bool(pos.diagnostics.get("continuation_exit_triggered", False)),
                        "eventual_target_sacrificed": eventual_target_sacrificed,
                        "mae_points": round(pos.mae_points, 2),
                        "mae_r": round(pos.mae_r, 2),
                        "exit_time": pos.exit_time,
                        "exit_timestamp_ist": exit_ist_str,
                        "exit_reason": pos.exit_reason,
                        "realized_r": pos.realized_r,
                        "trade_failure_classification": failure_class,
                        "continuation_lifecycle_state": lifecycle_state,
                    })
                capital += pos.net_pnl
                peak_capital = max(peak_capital, capital)
                dd_pct = ((peak_capital - capital) / peak_capital) * 100.0 if peak_capital > 0 else 0.0

                closed_trades.append(pos)
                daily_loss_tracker[c_date] = daily_loss_tracker.get(c_date, 0.0) + pos.net_pnl
                daily_completed_trades += 1
                if pos.net_pnl < 0:
                    consecutive_losses_today += 1
                    consecutive_losses_streak += 1
                else:
                    consecutive_losses_today = 0
                    consecutive_losses_streak = 0

                equity_curve.append(
                    EquityPoint(
                        time=c_time,
                        equity=round(capital, 2),
                        drawdown_pct=round(dd_pct, 2),
                        net_pnl=round(capital - config.initial_capital, 2),
                    )
                )

                # Update daily pnl
                d_entry = daily_pnl_map.setdefault(
                    c_date,
                    {"date": c_date, "trades_count": 0, "gross_pnl": 0.0, "costs": 0.0, "net_pnl": 0.0},
                )
                d_entry["trades_count"] += 1
                d_entry["gross_pnl"] += pos.gross_pnl
                d_entry["costs"] += pos.brokerage_and_costs
                d_entry["net_pnl"] += pos.net_pnl

                current_position = None

    # Rejection breakdown
    rejection_breakdown: dict[str, int] = {}
    for st in all_skipped_trades:
        rejection_breakdown[st.reason] = rejection_breakdown.get(st.reason, 0) + 1
    raw_breakouts = getattr(strategy, "raw_breakout_candidates_count", 0)
    htf_setups = getattr(strategy, "raw_htf_setups_count", 0)

    # 3. Calculate Comprehensive Performance Metrics
    metrics = calculate_backtest_metrics(
        closed_trades,
        config.initial_capital,
        capital,
        skipped_trades_count=len(all_skipped_trades),
        raw_breakout_candidates_count=raw_breakouts,
        htf_setups_count=htf_setups,
        rejection_breakdown=rejection_breakdown,
    )

    # Daily P&L summary
    daily_pnl_list: list[DailyPnl] = []
    accum = 0.0
    for d, item in sorted(daily_pnl_map.items()):
        accum += item["net_pnl"]
        daily_pnl_list.append(
            DailyPnl(
                date=d,
                trades_count=item["trades_count"],
                gross_pnl=round(item["gross_pnl"], 2),
                costs=round(item["costs"], 2),
                net_pnl=round(item["net_pnl"], 2),
                accumulated_pnl=round(accum, 2),
            )
        )

    # Convert closed trades to TradeOut
    trades_out: list[TradeOut] = [
        TradeOut(
            trade_number=t.trade_number,
            symbol=t.symbol,
            direction=t.direction,
            entry_time=t.entry_time,
            exit_time=t.exit_time or t.entry_time,
            signal_price=t.signal_price,
            entry_price=t.entry_price,
            exit_price=t.exit_price or t.entry_price,
            quantity=t.quantity,
            stop_loss=t.stop_loss,
            target=t.target,
            gross_pnl=t.gross_pnl,
            brokerage_and_costs=t.brokerage_and_costs,
            net_pnl=t.net_pnl,
            return_pct=t.return_pct,
            exit_reason=t.exit_reason or "END_OF_DAY",
            holding_duration_bars=t.holding_duration_bars,
            session_date=t.session_date,
            planned_risk_points=t.planned_risk_points,
            planned_reward_points=t.planned_reward_points,
            planned_risk_amount=t.planned_risk_amount,
            planned_reward_amount=t.planned_reward_amount,
            planned_rr=t.planned_rr,
            slippage_impact=t.slippage_impact,
            brokerage=t.brokerage,
            other_charges=t.other_charges,
            realized_r=t.realized_r,
            risk_budget=t.risk_budget,
            exceeds_risk_budget=t.exceeds_risk_budget,
            risk_budget_note=t.risk_budget_note,
            point_value=t.point_value,
            mfe_points=t.mfe_points,
            mfe_r=t.mfe_r,
            mae_points=t.mae_points,
            mae_r=t.mae_r,
            diagnostics=t.diagnostics,
        )
        for t in closed_trades
    ]

    run_id = f"run_{uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)
    sorted_sessions = sorted(evaluated_sessions)
    actual_start_date = sorted_sessions[0] if sorted_sessions else start_date
    actual_end_date = sorted_sessions[-1] if sorted_sessions else end_date
    effective_start_date = actual_start_date if (actual_start_date - start_date).days > 7 else start_date
    effective_end_date = actual_end_date if (end_date - actual_end_date).days > 7 else end_date

    is_mtf_strategy = hasattr(strategy, "generate_multi_timeframe_signals")
    raw_setup_tf = strategy.parameters.get("setup_timeframe") or timeframe
    raw_entry_tf = strategy.parameters.get("entry_timeframe") or timeframe
    setup_tf = raw_setup_tf if (is_mtf_strategy and raw_setup_tf != raw_entry_tf) else None
    entry_tf = raw_entry_tf if (is_mtf_strategy and raw_setup_tf != raw_entry_tf) else None

    # Immutable Configuration Snapshot
    config_snapshot = {
        "run_id": run_id,
        "created_at": now.isoformat(),
        "strategy_id": strategy_id,
        "strategy_name": strategy_name,
        "strategy_version": strategy_version,
        "instrument_key": instrument_key,
        "symbol": symbol,
        "timeframe": timeframe,
        "start_date": str(effective_start_date),
        "end_date": str(effective_end_date),
        "requested_start_date": str(start_date),
        "requested_end_date": str(end_date),
        "actual_start_date": str(actual_start_date),
        "actual_end_date": str(actual_end_date),
        "evaluated_sessions_count": len(sorted_sessions),
        "evaluated_candles_count": len(candles),
        "initial_capital": float(config.initial_capital),
        "sizing_type": config.sizing_type,
        "sizing_value": config.sizing_value,
        "risk_percentage": config.sizing_value if config.sizing_type == "risk_pct" else None,
        "capital_base": config.capital_base,
        "execution_model": config.execution_model,
        "point_value": point_value,
        "lot_size": config.lot_size,
        "risk_reward_ratio": configured_rr,
        "stop_loss_type": strategy.parameters.get("stop_loss_type") or strategy.parameters.get("stop_loss_mode") or "structure",
        "entry_confirmation": strategy.parameters.get("entry_confirmation", "candle_close"),
        "entry_mode": strategy.parameters.get("entry_mode", "breakout_confirmation"),
        "slippage_points": config.slippage_points,
        "brokerage_per_order": config.cost_model.brokerage_per_order,
        "max_trades_per_day": max_trades_per_day,
        "max_daily_loss": max_daily_loss,
        "max_consecutive_losses": max_consec_limit,
        "loss_streak_scope": loss_streak_scope,
        "max_holding_bars": config.max_holding_bars,
        "intraday_squareoff": config.intraday_squareoff,
        "enable_failed_breakout_exit": config.enable_failed_breakout_exit,
        "failed_breakout_confirmation_bars": config.failed_breakout_confirmation_bars,
        "enable_no_follow_through_exit": config.enable_no_follow_through_exit,
        "no_follow_through_bars": config.no_follow_through_bars,
        "no_follow_through_min_r": config.no_follow_through_min_r,
        "continuation_mode": (
            str(getattr(config, "continuation_mode", "none") or "none").lower()
            if str(getattr(config, "continuation_mode", "none") or "none").lower() != "none"
            else str(strategy.parameters.get("continuation_mode") or "none").lower()
        ),
        "continuation_window_bars": (
            int(getattr(config, "continuation_window_bars", 2) or 2)
            if str(getattr(config, "continuation_mode", "none") or "none").lower() != "none"
            else int(strategy.parameters.get("continuation_window_bars", 2) or 2)
        ),
        "continuation_min_mfe_r": (
            float(getattr(config, "continuation_min_mfe_r", 0.15))
            if str(getattr(config, "continuation_mode", "none") or "none").lower() != "none"
            else float(strategy.parameters.get("continuation_min_mfe_r", 0.20) or 0.20)
        ),
        "max_trade_loss_amount": abs(
            float(
                getattr(config, "max_trade_loss_amount", 0.0)
                or strategy.parameters.get("max_trade_loss_amount", 0.0)
                or 0.0
            )
        ),
        "max_loss_stop_exits_count": sum(1 for t in closed_trades if t.exit_reason == "MAX_LOSS_STOP"),
        "eventual_targets_sacrificed_count": sum(
            1 for t in closed_trades if isinstance(t.diagnostics, dict) and t.diagnostics.get("eventual_target_sacrificed")
        ),
        "ambiguous_intrabar_collision_count": sum(
            1 for t in closed_trades if isinstance(t.diagnostics, dict) and t.diagnostics.get("intrabar_ambiguous_dual_touch")
        ),
        "collision_policy": config.collision_policy,
        "raw_breakout_candidates_count": raw_breakouts,
        "htf_setups_count": htf_setups,
        "rejection_breakdown": rejection_breakdown,
        "setup_timeframe": setup_tf,
        "confirmation_timeframe": entry_tf,
        "backtester_version": BACKTESTER_VERSION,
        "data_hash": _compute_candles_hash(candles),
        "setup_data_hash": _compute_candles_hash(setup_candles),
        "strategy_parameters": dict(strategy.parameters),
        "paired_inverse_strategy_id": resolve_paired_strategy_id(strategy_id),
    }
    config_snapshot["config_hash"] = compute_config_hash(
        config_snapshot,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        include_strategy_identity=True,
    )
    config_snapshot["shared_execution_hash"] = compute_config_hash(
        config_snapshot,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        include_strategy_identity=False,
    )

    indep_result = BacktestRunOut(
        id=run_id,
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        strategy_version=strategy_version,
        instrument_key=instrument_key,
        symbol=symbol,
        timeframe=timeframe,
        setup_timeframe=setup_tf,
        confirmation_timeframe=entry_tf,
        start_date=effective_start_date,
        end_date=effective_end_date,
        initial_capital=config.initial_capital,
        config=config,
        metrics=metrics,
        equity_curve=equity_curve,
        daily_pnl=daily_pnl_list,
        trades=trades_out,
        skipped_trades=all_skipped_trades,
        config_snapshot=config_snapshot,
        raw_breakout_candidates_count=raw_breakouts,
        htf_setups_count=htf_setups,
        rejection_breakdown=rejection_breakdown,
        created_at=now,
    )

    if (
        strategy.__class__.__name__ == "InverseEmaPullbackStrategy"
        and str(strategy.parameters.get("inversion_mode", "exact_pnl_mirror")).lower() != "independent"
    ):
        from app.services.strategies import EmaPullbackStrategy

        base_params = {k: v for k, v in strategy.parameters.items() if k != "inversion_mode"}
        orig_strat = EmaPullbackStrategy(base_params)
        orig_result = run_backtest_simulation(
            strategy=orig_strat,
            strategy_id=resolve_paired_strategy_id(strategy_id) or "strat_ema_trend_pullback",
            strategy_name=orig_strat.name,
            strategy_version=strategy_version,
            instrument_key=instrument_key,
            symbol=symbol,
            timeframe=timeframe,
            start_date=start_date,
            end_date=end_date,
            candles=candles,
            setup_candles=setup_candles,
            range_candles=range_candles,
            config=config,
        )
        mirrored = build_mirror_backtest_run(
            orig_result,
            include_costs=False,
            invert_net_pnl=True,
            override_run_id=run_id,
            override_strategy_id=strategy_id,
            override_strategy_name=strategy_name,
        )
        mirrored.config_snapshot["strategy_parameters"] = dict(strategy.parameters)
        mirrored.config_snapshot["config_hash"] = config_snapshot["config_hash"]
        mirrored.config_snapshot["shared_execution_hash"] = config_snapshot["shared_execution_hash"]
        mirrored.config_snapshot["independent_inverse_summary"] = {
            "execution_mode": "INDEPENDENT_INVERSE_BACKTEST",
            "total_trades": indep_result.metrics.total_trades,
            "winning_trades": indep_result.metrics.winning_trades,
            "losing_trades": indep_result.metrics.losing_trades,
            "win_rate_pct": indep_result.metrics.win_rate_pct,
            "gross_pnl": indep_result.metrics.gross_pnl,
            "total_costs": indep_result.metrics.total_costs,
            "net_pnl": indep_result.metrics.net_pnl,
            "total_return_pct": indep_result.metrics.total_return_pct,
            "profit_factor": indep_result.metrics.profit_factor,
            "expectancy_per_trade": indep_result.metrics.expectancy_per_trade,
            "max_drawdown_pct": indep_result.metrics.max_drawdown_pct,
            "skipped_trades_count": indep_result.metrics.skipped_trades_count,
            "rejection_breakdown": indep_result.rejection_breakdown,
            "ambiguous_intrabar_collision_count": indep_result.config_snapshot.get("ambiguous_intrabar_collision_count", 0),
        }
        return mirrored

    return indep_result


def calculate_backtest_metrics(
    trades: list[SimulatedTrade],
    initial_capital: float,
    ending_capital: float,
    skipped_trades_count: int = 0,
    raw_breakout_candidates_count: int = 0,
    htf_setups_count: int = 0,
    rejection_breakdown: dict[str, int] | None = None,
) -> BacktestMetrics:
    total_trades = len(trades)
    rejection_map = rejection_breakdown or {}
    if total_trades == 0:
        return BacktestMetrics(
            initial_capital=initial_capital,
            ending_capital=ending_capital,
            gross_pnl=0.0,
            total_costs=0.0,
            net_pnl=0.0,
            total_return_pct=0.0,
            total_trades=0,
            winning_trades=0,
            losing_trades=0,
            scratch_trades=0,
            win_rate_pct=0.0,
            profit_factor=0.0,
            expectancy_per_trade=0.0,
            avg_win=0.0,
            avg_loss=0.0,
            win_loss_ratio=0.0,
            max_drawdown_amount=0.0,
            max_drawdown_pct=0.0,
            max_drawdown_duration_bars=0,
            largest_winning_trade=0.0,
            largest_losing_trade=0.0,
            max_consecutive_wins=0,
            max_consecutive_losses=0,
            sharpe_ratio=0.0,
            sortino_ratio=0.0,
            exposure_pct=0.0,
            skipped_trades_count=skipped_trades_count,
            false_breakouts_count=0,
            no_follow_through_count=0,
            hard_stop_exits_count=0,
            target_exits_count=0,
            avg_planned_rr=0.0,
            avg_realized_rr=0.0,
            avg_favorable_excursion_r=0.0,
            avg_adverse_excursion_r=0.0,
            raw_breakout_candidates_count=raw_breakout_candidates_count,
            htf_setups_count=htf_setups_count,
            rejection_breakdown=rejection_map,
        )

    gross_pnl = sum(t.gross_pnl for t in trades)
    total_costs = sum(t.brokerage_and_costs for t in trades)
    net_pnl = sum(t.net_pnl for t in trades)

    # Invariant: Gross P&L - Total Costs == Net P&L
    assert abs(round(net_pnl, 2) - round(gross_pnl - total_costs, 2)) < 0.05, (
        f"Aggregate PnL invariant failed: net ({net_pnl}) != gross ({gross_pnl}) - costs ({total_costs})"
    )
    for t in trades:
        assert abs(round(t.gross_pnl - t.brokerage_and_costs, 2) - round(t.net_pnl, 2)) < 0.02, (
            f"Trade #{t.trade_number} invariant violation: {t.gross_pnl} - {t.brokerage_and_costs} != {t.net_pnl}"
        )
    total_return_pct = round(((ending_capital - initial_capital) / initial_capital) * 100.0, 2)

    winning_trades = [t for t in trades if t.net_pnl > 0]
    losing_trades = [t for t in trades if t.net_pnl < 0]
    scratch_trades = [t for t in trades if t.net_pnl == 0]

    win_count = len(winning_trades)
    loss_count = len(losing_trades)
    win_rate = round((win_count / total_trades) * 100.0, 2)

    gross_wins = sum(t.net_pnl for t in winning_trades)
    gross_losses = abs(sum(t.net_pnl for t in losing_trades))
    profit_factor = round(gross_wins / gross_losses, 2) if gross_losses > 0 else (99.0 if gross_wins > 0 else 0.0)

    avg_win = round(gross_wins / win_count, 2) if win_count > 0 else 0.0
    avg_loss = round(gross_losses / loss_count, 2) if loss_count > 0 else 0.0
    win_loss_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else (99.0 if avg_win > 0 else 0.0)

    expectancy = round(net_pnl / total_trades, 2)

    largest_win = max((t.net_pnl for t in trades), default=0.0)
    largest_loss = min((t.net_pnl for t in trades), default=0.0)

    # Consecutive wins and losses
    max_consec_wins = 0
    max_consec_losses = 0
    cur_wins = 0
    cur_losses = 0
    for t in trades:
        if t.net_pnl > 0:
            cur_wins += 1
            cur_losses = 0
            max_consec_wins = max(max_consec_wins, cur_wins)
        elif t.net_pnl < 0:
            cur_losses += 1
            cur_wins = 0
            max_consec_losses = max(max_consec_losses, cur_losses)

    # Drawdown calculation
    equity = initial_capital
    peak = initial_capital
    max_dd_amount = 0.0
    max_dd_pct = 0.0
    current_dd_bars = 0
    max_dd_bars = 0

    trade_returns: list[float] = []

    for t in trades:
        equity += t.net_pnl
        trade_returns.append(t.return_pct)
        if equity > peak:
            peak = equity
            current_dd_bars = 0
        else:
            dd_amt = peak - equity
            dd_pct = (dd_amt / peak) * 100.0 if peak > 0 else 0.0
            max_dd_amount = max(max_dd_amount, dd_amt)
            max_dd_pct = max(max_dd_pct, dd_pct)
            current_dd_bars += t.holding_duration_bars
            max_dd_bars = max(max_dd_bars, current_dd_bars)

    # Sharpe ratio approximation
    sharpe = 0.0
    sortino = 0.0
    if len(trade_returns) > 1:
        mean_ret = sum(trade_returns) / len(trade_returns)
        variance = sum((r - mean_ret) ** 2 for r in trade_returns) / (len(trade_returns) - 1)
        std_dev = math.sqrt(variance)
        if std_dev > 0:
            sharpe = round((mean_ret / std_dev) * math.sqrt(252), 2)

        downside_variance = sum(min(0.0, r) ** 2 for r in trade_returns) / len(trade_returns)
        downside_std = math.sqrt(downside_variance)
        if downside_std > 0:
            sortino = round((mean_ret / downside_std) * math.sqrt(252), 2)

    # Systematic Quantitative Research Metrics (always denominated in initial planned cash risk, never mutated trailing stop)
    r_multiples: list[float] = []
    for t in trades:
        cash_risk = (
            t.planned_risk_amount
            if t.planned_risk_amount > 0
            else abs(t.entry_price - t.initial_stop_loss) * t.quantity * t.point_value
        )
        if cash_risk > 0:
            r_multiples.append(t.net_pnl / cash_risk)
        else:
            r_multiples.append(0.0)

    winning_r = [r for r in r_multiples if r > 0]
    losing_r = [abs(r) for r in r_multiples if r < 0]
    avg_win_r = round(sum(winning_r) / len(winning_r), 2) if winning_r else 0.0
    avg_loss_r = round(sum(losing_r) / len(losing_r), 2) if losing_r else 0.0
    expectancy_r = round(sum(r_multiples) / len(r_multiples), 2) if r_multiples else 0.0

    break_even_win_rate = (
        round((avg_loss / (avg_win + avg_loss)) * 100.0, 2)
        if (avg_win + avg_loss) > 0
        else 0.0
    )

    long_trades = [t for t in trades if t.direction == "LONG"]
    long_wins = [t for t in long_trades if t.net_pnl > 0]
    long_count = len(long_trades)
    long_win_rate = round((len(long_wins) / long_count) * 100.0, 2) if long_count > 0 else 0.0

    short_trades = [t for t in trades if t.direction == "SHORT"]
    short_wins = [t for t in short_trades if t.net_pnl > 0]
    short_count = len(short_trades)
    short_win_rate = round((len(short_wins) / short_count) * 100.0, 2) if short_count > 0 else 0.0

    # Diagnostic counts
    false_breakouts_count = sum(1 for t in trades if t.exit_reason == "FAILED_BREAKOUT")
    no_follow_through_count = sum(1 for t in trades if t.exit_reason == "NO_FOLLOW_THROUGH")
    hard_stop_exits_count = sum(1 for t in trades if t.exit_reason in ("STOP_LOSS", "MAX_LOSS_STOP"))
    target_exits_count = sum(1 for t in trades if t.exit_reason == "TARGET")
    avg_planned_rr = round(sum(t.planned_rr for t in trades) / total_trades, 2) if total_trades > 0 else 0.0
    avg_realized_rr = round(sum(t.realized_r for t in trades) / total_trades, 2) if total_trades > 0 else 0.0
    avg_favorable_excursion_r = round(sum(t.mfe_r for t in trades) / total_trades, 2) if total_trades > 0 else 0.0
    avg_adverse_excursion_r = round(sum(t.mae_r for t in trades) / total_trades, 2) if total_trades > 0 else 0.0

    return BacktestMetrics(
        initial_capital=initial_capital,
        ending_capital=round(ending_capital, 2),
        gross_pnl=round(gross_pnl, 2),
        total_costs=round(total_costs, 2),
        net_pnl=round(net_pnl, 2),
        total_return_pct=total_return_pct,
        total_trades=total_trades,
        winning_trades=win_count,
        losing_trades=loss_count,
        scratch_trades=len(scratch_trades),
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        expectancy_per_trade=expectancy,
        avg_win=avg_win,
        avg_loss=avg_loss,
        win_loss_ratio=win_loss_ratio,
        max_drawdown_amount=round(max_dd_amount, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        max_drawdown_duration_bars=max_dd_bars,
        largest_winning_trade=round(largest_win, 2),
        largest_losing_trade=round(largest_loss, 2),
        max_consecutive_wins=max_consec_wins,
        max_consecutive_losses=max_consec_losses,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        exposure_pct=round((sum(t.holding_duration_bars for t in trades) / max(1, len(trades) * 20)) * 100.0, 1),
        break_even_win_rate_pct=break_even_win_rate,
        expectancy_r=expectancy_r,
        avg_win_r=avg_win_r,
        avg_loss_r=avg_loss_r,
        long_trades_count=long_count,
        long_win_rate_pct=long_win_rate,
        short_trades_count=short_count,
        short_win_rate_pct=short_win_rate,
        skipped_trades_count=skipped_trades_count,
        false_breakouts_count=false_breakouts_count,
        no_follow_through_count=no_follow_through_count,
        hard_stop_exits_count=hard_stop_exits_count,
        target_exits_count=target_exits_count,
        avg_planned_rr=avg_planned_rr,
        avg_realized_rr=avg_realized_rr,
        avg_favorable_excursion_r=avg_favorable_excursion_r,
        avg_adverse_excursion_r=avg_adverse_excursion_r,
        raw_breakout_candidates_count=raw_breakout_candidates_count,
        htf_setups_count=htf_setups_count,
        rejection_breakdown=rejection_map,
    )


def build_mirror_backtest_run(
    original_run: dict[str, Any] | BacktestRunOut,
    *,
    include_costs: bool = False,
    invert_net_pnl: bool = False,
    override_run_id: str | None = None,
    override_strategy_id: str | None = None,
    override_strategy_name: str | None = None,
) -> BacktestRunOut:
    """Build a diagnostic mirror-backtest run (Test B — Opposite-performance benchmark).

    Takes each executed trade from `original_run`, preserves its exact entry time, exit time,
    entry price, exit price, and quantity, reverses direction (`LONG` <-> `SHORT`), and
    calculates the exact mirrored P&L (`mirror_gross_pnl == -original_gross_pnl`, and when
    `invert_net_pnl=True`, `mirror_net_pnl == -original_net_pnl`).
    Separately decomposes gross P&L, brokerage, statutory fees, and slippage in each trade's
    `diagnostics` and `config_snapshot["mirror_benchmark_summary"]`.
    """
    src = original_run.model_dump() if isinstance(original_run, BacktestRunOut) else dict(original_run)
    src_snap = dict(src.get("config_snapshot") or {})
    src_cfg_raw = src.get("config") or {}
    cfg = src_cfg_raw if isinstance(src_cfg_raw, BacktestConfig) else BacktestConfig(**src_cfg_raw)

    initial_capital = float(src.get("initial_capital") or cfg.initial_capital or 1000000.0)
    capital = initial_capital
    equity_curve: list[EquityPoint] = []
    daily_pnl_map: dict[date, dict[str, Any]] = {}
    sim_trades: list[SimulatedTrade] = []
    trades_out: list[TradeOut] = []

    tot_src_gross = 0.0
    tot_src_slip = 0.0
    tot_src_brok = 0.0
    tot_src_other = 0.0
    tot_src_costs = 0.0
    tot_src_net = 0.0
    tot_mirror_gross = 0.0
    tot_mirror_raw_mid_gross = 0.0
    tot_mirror_adverse_slip_gross = 0.0
    tot_mirror_net_with_costs = 0.0
    tot_mirror_exact_opposite_net = 0.0

    for idx, raw_t in enumerate(src.get("trades", []), start=1):
        t = raw_t if isinstance(raw_t, dict) else raw_t.model_dump()
        orig_dir = str(t["direction"]).upper()
        mir_dir: Literal["LONG", "SHORT"] = "SHORT" if orig_dir == "LONG" else "LONG"

        entry_p = float(t["entry_price"])
        exit_p = float(t["exit_price"])
        qty = int(t["quantity"])
        pt_val = float(t.get("point_value") or src_snap.get("point_value") or 1.0)
        orig_gross = round(float(t["gross_pnl"]), 2)
        orig_slip = round(float(t.get("slippage_impact") or 0.0), 2)
        orig_brok = round(float(t.get("brokerage") or 0.0), 2)
        orig_other = round(float(t.get("other_charges") or 0.0), 2)
        orig_costs = round(float(t.get("brokerage_and_costs") or 0.0), 2)
        orig_net = round(float(t.get("net_pnl") or (orig_gross - orig_costs)), 2)

        # Exact opposite gross P&L using the identical fill prices and reversed direction
        mir_gross = round(-orig_gross, 2)
        # Pre-slippage mid-price gross P&L (if neither side suffered the 2*slippage_points fill drag)
        orig_raw_mid_gross = round(orig_gross + orig_slip, 2)
        mir_raw_mid_gross = round(-orig_raw_mid_gross, 2)
        # Adversely-slipped mirror gross P&L (if the mirror trade also paid 2*slippage_points fill drag)
        mir_adverse_slip_gross = round(mir_raw_mid_gross - orig_slip, 2)
        mir_net_with_costs = round(mir_gross - orig_costs, 2)
        mir_exact_opposite_net = round(-orig_net, 2)

        if invert_net_pnl:
            applied_brok = round(-orig_brok, 2)
            applied_other = round(-orig_other, 2)
            applied_costs = round(mir_gross - mir_exact_opposite_net, 2)
            mir_net = mir_exact_opposite_net
        elif include_costs:
            applied_brok = orig_brok
            applied_other = orig_other
            applied_costs = orig_costs
            mir_net = mir_net_with_costs
        else:
            applied_brok = 0.0
            applied_other = 0.0
            applied_costs = 0.0
            mir_net = mir_gross

        tot_src_gross += orig_gross
        tot_src_slip += orig_slip
        tot_src_brok += orig_brok
        tot_src_other += orig_other
        tot_src_costs += orig_costs
        tot_src_net += orig_net
        tot_mirror_gross += mir_gross
        tot_mirror_raw_mid_gross += mir_raw_mid_gross
        tot_mirror_adverse_slip_gross += mir_adverse_slip_gross
        tot_mirror_net_with_costs += mir_net_with_costs
        tot_mirror_exact_opposite_net += mir_exact_opposite_net

        sess_raw = t.get("session_date")
        sess_date = sess_raw if isinstance(sess_raw, date) else date.fromisoformat(str(sess_raw)[:10])
        planned_risk_amt = float(t.get("planned_risk_amount") or 0.0)
        planned_reward_amt = float(t.get("planned_reward_amount") or 0.0)
        realized_r = round(-float(t.get("realized_r") or 0.0), 2) if invert_net_pnl else (
            round(mir_net / planned_risk_amt, 2) if planned_risk_amt > 0 else round(-float(t.get("realized_r") or 0.0), 2)
        )
        ret_pct = round(-float(t.get("return_pct") or 0.0), 4) if invert_net_pnl else (
            round((mir_net / initial_capital) * 100.0, 4) if initial_capital > 0 else 0.0
        )

        orig_exit_reason = str(t.get("exit_reason") or "END_OF_DAY")
        if orig_exit_reason == "STOP_LOSS":
            mir_exit_reason = "TARGET" if invert_net_pnl else "MIRROR_OF_STOP_LOSS"
        elif orig_exit_reason == "TARGET":
            mir_exit_reason = "STOP_LOSS" if invert_net_pnl else "MIRROR_OF_TARGET"
        else:
            mir_exit_reason = orig_exit_reason if invert_net_pnl else f"MIRROR_OF_{orig_exit_reason}"

        diag = dict(t.get("diagnostics") or {})
        diag.update({
            "mirror_mode": "DIAGNOSTIC_MIRROR_BENCHMARK",
            "source_run_id": src.get("id"),
            "source_trade_number": int(t.get("trade_number") or idx),
            "source_direction": orig_dir,
            "source_exit_reason": orig_exit_reason,
            "source_gross_pnl": orig_gross,
            "source_raw_mid_price_gross_pnl": orig_raw_mid_gross,
            "source_slippage_impact": orig_slip,
            "source_brokerage": orig_brok,
            "source_statutory_charges": orig_other,
            "source_brokerage_and_costs": orig_costs,
            "source_net_pnl": orig_net,
            "mirror_exact_fill_gross_pnl": mir_gross,
            "mirror_raw_mid_price_gross_pnl": mir_raw_mid_gross,
            "mirror_adverse_slippage_gross_pnl": mir_adverse_slip_gross,
            "mirror_net_pnl_with_costs": mir_net_with_costs,
            "mirror_exact_opposite_net_pnl": mir_exact_opposite_net,
        })

        # Construct SimulatedTrade for metric computation
        st_obj = SimulatedTrade(
            trade_number=int(t.get("trade_number") or idx),
            symbol=str(t["symbol"]),
            direction=mir_dir,
            entry_time=int(t["entry_time"]),
            entry_price=entry_p,
            quantity=qty,
            stop_loss=float(t["target"]),
            target=float(t["stop_loss"]),
            entry_bar_idx=0,
            session_date=sess_date,
            planned_risk_points=float(t.get("planned_reward_points") or t.get("planned_risk_points") or 25.0),
            planned_reward_points=float(t.get("planned_risk_points") or t.get("planned_reward_points") or 37.5),
            planned_rr=float(t.get("planned_rr") or 1.5),
            risk_budget=float(t.get("risk_budget") or 0.0),
            exceeds_risk_budget=bool(t.get("exceeds_risk_budget", False)),
            risk_budget_note=t.get("risk_budget_note"),
            point_value=pt_val,
            execution_model=str(src_snap.get("execution_model") or cfg.execution_model),
            signal_price=float(t.get("signal_price") or entry_p),
            diagnostics=diag,
        )
        st_obj.exit_time = int(t["exit_time"])
        st_obj.exit_price = exit_p
        st_obj.exit_reason = mir_exit_reason
        st_obj.holding_duration_bars = int(t.get("holding_duration_bars") or 1)
        st_obj.gross_pnl = mir_gross
        st_obj.slippage_impact = orig_slip if include_costs else 0.0
        st_obj.brokerage = applied_brok
        st_obj.other_charges = applied_other
        st_obj.brokerage_and_costs = applied_costs
        st_obj.net_pnl = mir_net
        st_obj.return_pct = ret_pct
        st_obj.realized_r = realized_r
        st_obj.mfe_points = float(t.get("mae_points") or 0.0)
        st_obj.mae_points = float(t.get("mfe_points") or 0.0)
        st_obj.mfe_r = float(t.get("mae_r") or 0.0)
        st_obj.mae_r = float(t.get("mfe_r") or 0.0)
        sim_trades.append(st_obj)

        trades_out.append(
            TradeOut(
                trade_number=st_obj.trade_number,
                symbol=st_obj.symbol,
                direction=mir_dir,
                entry_time=st_obj.entry_time,
                exit_time=st_obj.exit_time,
                signal_price=st_obj.signal_price,
                entry_price=entry_p,
                exit_price=exit_p,
                quantity=qty,
                stop_loss=st_obj.stop_loss,
                target=st_obj.target,
                gross_pnl=mir_gross,
                brokerage_and_costs=applied_costs,
                net_pnl=mir_net,
                return_pct=ret_pct,
                exit_reason=mir_exit_reason,
                holding_duration_bars=st_obj.holding_duration_bars,
                session_date=sess_date,
                planned_risk_points=st_obj.planned_risk_points,
                planned_reward_points=st_obj.planned_reward_points,
                planned_risk_amount=planned_risk_amt,
                planned_reward_amount=planned_reward_amt,
                planned_rr=st_obj.planned_rr,
                slippage_impact=st_obj.slippage_impact,
                brokerage=applied_brok,
                other_charges=applied_other,
                realized_r=realized_r,
                risk_budget=st_obj.risk_budget,
                exceeds_risk_budget=st_obj.exceeds_risk_budget,
                risk_budget_note=st_obj.risk_budget_note,
                point_value=pt_val,
                mfe_points=st_obj.mfe_points,
                mfe_r=st_obj.mfe_r,
                mae_points=st_obj.mae_points,
                mae_r=st_obj.mae_r,
                diagnostics=diag,
            )
        )

        capital = round(capital + mir_net, 2)
        equity_curve.append(
            EquityPoint(
                time=st_obj.exit_time,
                equity=capital,
                drawdown_pct=0.0,
            )
        )
        bucket = daily_pnl_map.setdefault(
            sess_date,
            {"trades_count": 0, "gross_pnl": 0.0, "costs": 0.0, "net_pnl": 0.0},
        )
        bucket["trades_count"] += 1
        bucket["gross_pnl"] += mir_gross
        bucket["costs"] += applied_costs
        bucket["net_pnl"] += mir_net

    daily_pnl_list: list[DailyPnl] = []
    accum = 0.0
    for d, item in sorted(daily_pnl_map.items()):
        accum += item["net_pnl"]
        daily_pnl_list.append(
            DailyPnl(
                date=d,
                trades_count=item["trades_count"],
                gross_pnl=round(item["gross_pnl"], 2),
                costs=round(item["costs"], 2),
                net_pnl=round(item["net_pnl"], 2),
                accumulated_pnl=round(accum, 2),
            )
        )

    skipped_list = [
        s if isinstance(s, SkippedTradeOut) else SkippedTradeOut(**s)
        for s in src.get("skipped_trades", [])
    ]
    rej_map = dict(src.get("rejection_breakdown") or src_snap.get("rejection_breakdown") or {})
    metrics = calculate_backtest_metrics(
        sim_trades,
        initial_capital,
        capital,
        skipped_trades_count=len(skipped_list),
        raw_breakout_candidates_count=int(src.get("raw_breakout_candidates_count") or 0),
        htf_setups_count=int(src.get("htf_setups_count") or 0),
        rejection_breakdown=rej_map,
    )

    mirror_run_id = override_run_id or f"{src['id']}_mirror"
    eff_strat_id = override_strategy_id or f"{src['strategy_id']}_mirror"
    eff_strat_name = override_strategy_name or f"{src['strategy_name']} [Diagnostic Mirror Benchmark]"
    now = datetime.now(timezone.utc)
    mir_snap = dict(src_snap)
    mir_snap.update({
        "run_id": mirror_run_id,
        "source_run_id": src["id"],
        "strategy_id": eff_strat_id,
        "strategy_name": eff_strat_name,
        "benchmark_mode": "EXACT_INVERSE_PNL_MIRROR" if invert_net_pnl else "DIAGNOSTIC_MIRROR_BENCHMARK",
        "include_costs": include_costs,
        "invert_net_pnl": invert_net_pnl,
        "paired_inverse_strategy_id": resolve_paired_strategy_id(eff_strat_id.removesuffix("_mirror")),
        "mirror_benchmark_summary": {
            "total_trades": len(trades_out),
            "source_gross_pnl": round(tot_src_gross, 2),
            "source_raw_mid_price_gross_pnl": round(tot_src_gross + tot_src_slip, 2),
            "source_fill_slippage_drag": round(tot_src_slip, 2),
            "source_brokerage": round(tot_src_brok, 2),
            "source_statutory_charges": round(tot_src_other, 2),
            "source_explicit_costs": round(tot_src_costs, 2),
            "source_net_pnl": round(tot_src_net, 2),
            "mirror_exact_fill_gross_pnl": round(tot_mirror_gross, 2),
            "mirror_raw_mid_price_gross_pnl": round(tot_mirror_raw_mid_gross, 2),
            "mirror_adverse_slippage_gross_pnl": round(tot_mirror_adverse_slip_gross, 2),
            "mirror_net_pnl_with_costs": round(tot_mirror_net_with_costs, 2),
            "mirror_exact_opposite_net_pnl": round(tot_mirror_exact_opposite_net, 2),
            "gross_pnl_sum_check": round(tot_src_gross + tot_mirror_gross, 2),
            "net_pnl_sum_check": round(tot_src_net + tot_mirror_exact_opposite_net, 2),
            "raw_mid_price_gross_sum_check": round((tot_src_gross + tot_src_slip) + tot_mirror_raw_mid_gross, 2),
        },
    })
    mir_snap["config_hash"] = compute_config_hash(
        mir_snap,
        strategy_id=eff_strat_id,
        strategy_version=int(src.get("strategy_version") or 1),
        include_strategy_identity=True,
    )
    mir_snap["shared_execution_hash"] = compute_config_hash(
        mir_snap,
        strategy_id=eff_strat_id,
        strategy_version=int(src.get("strategy_version") or 1),
        include_strategy_identity=False,
    )

    start_d = src["start_date"] if isinstance(src["start_date"], date) else date.fromisoformat(str(src["start_date"])[:10])
    end_d = src["end_date"] if isinstance(src["end_date"], date) else date.fromisoformat(str(src["end_date"])[:10])

    return BacktestRunOut(
        id=mirror_run_id,
        strategy_id=eff_strat_id,
        strategy_name=eff_strat_name,
        strategy_version=int(src.get("strategy_version") or 1),
        instrument_key=str(src["instrument_key"]),
        symbol=str(src["symbol"]),
        timeframe=src["timeframe"],
        setup_timeframe=src.get("setup_timeframe"),
        confirmation_timeframe=src.get("confirmation_timeframe"),
        start_date=start_d,
        end_date=end_d,
        initial_capital=initial_capital,
        config=cfg,
        metrics=metrics,
        equity_curve=equity_curve,
        daily_pnl=daily_pnl_list,
        trades=trades_out,
        skipped_trades=skipped_list,
        config_snapshot=mir_snap,
        raw_breakout_candidates_count=int(src.get("raw_breakout_candidates_count") or 0),
        htf_setups_count=int(src.get("htf_setups_count") or 0),
        rejection_breakdown=rej_map,
        created_at=now,
    )


