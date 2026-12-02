"""Authoritative Cash-Equity Swing Scanner & Rejection Engine.

Scans universes (NIFTY 50, NIFTY 100, custom watchlists) at End-of-Day (EOD)
or on demand. Enforces explicit common eligibility gates, strategy-specific scoring
without cross-strategy distortion, and records detailed rejection audit codes.
Strictly operates on completed daily bars (Day T) for Day T+1 Open execution.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.services.swing.data_service import SwingDataService, get_swing_data_service
from app.services.swing.indicators import compute_all_swing_indicators
from app.services.swing.strategies import SWING_STRATEGIES, SWING_STRATEGIES_40, StrategyRole, SwingSignal, get_swing_strategy
from app.services.swing.universe import SwingUniverseManager, get_universe_manager

logger = logging.getLogger("market_lab.swing.scanner")


@dataclass
class ScanResult:
    scan_id: str
    scan_time: int
    universe: str
    execution_timing: str  # "DAY_T_PLUS_1_OPEN"
    total_scanned: int
    qualified_count: int
    disqualified_count: int
    market_regime: str  # "BULLISH", "NEUTRAL", "BEARISH"
    market_regime_details: dict[str, Any]
    signals: list[dict[str, Any]]
    disqualified: list[dict[str, Any]]
    duration_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "scan_id": self.scan_id,
            "scan_time": self.scan_time,
            "universe": self.universe,
            "execution_timing": self.execution_timing,
            "total_scanned": self.total_scanned,
            "qualified_count": self.qualified_count,
            "disqualified_count": self.disqualified_count,
            "market_regime": self.market_regime,
            "market_regime_details": self.market_regime_details,
            "signals": self.signals,
            "disqualified": self.disqualified,
            "duration_ms": round(self.duration_ms, 1),
        }


class SwingScanner:
    """EOD Stock Scanner and Opportunity Discovery Engine."""

    def __init__(
        self,
        universe_mgr: SwingUniverseManager | None = None,
        data_service: SwingDataService | None = None,
    ):
        self.universe_mgr = universe_mgr or get_universe_manager()
        self.data_service = data_service or get_swing_data_service()

    def assess_market_regime(self, benchmark_candles: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        """Assess NIFTY 50 market regime based on 50 EMA and 200 SMA on completed Day T bar."""
        if not benchmark_candles or len(benchmark_candles) < 200:
            return "NEUTRAL", {"reason": "Insufficient benchmark history (< 200 bars)"}

        closes = [float(c["close"]) for c in benchmark_candles]
        curr_close = closes[-1]
        sma50 = sum(closes[-50:]) / 50.0
        sma200 = sum(closes[-200:]) / 200.0

        if curr_close > sma50 > sma200:
            regime = "BULLISH"
            desc = "NIFTY 50 in Stage 2 Uptrend (Close > SMA50 > SMA200)"
        elif curr_close < sma50 < sma200:
            regime = "BEARISH"
            desc = "NIFTY 50 in Stage 4 Downtrend (Close < SMA50 < SMA200)"
        else:
            regime = "NEUTRAL"
            desc = "NIFTY 50 Consolidating / Mixed Regimes"

        return regime, {
            "regime": regime,
            "description": desc,
            "nifty_close": round(curr_close, 2),
            "nifty_sma50": round(sma50, 2),
            "nifty_sma200": round(sma200, 2),
            "as_of_date": str(benchmark_candles[-1].get("date") or benchmark_candles[-1].get("time"))[:10],
        }

    async def run_scan(
        self,
        universe_key: str = "NIFTY_50",
        strategy_ids: list[str] | None = None,
        min_score: float = 60.0,
        min_price: float = 50.0,
        max_price: float = 50000.0,
        min_turnover_cr: float = 2.5,  # ₹2.5 Crores median 20-day turnover gate
    ) -> ScanResult:
        """Run scan across selected universe.
        
        Evaluates strictly on the latest completed daily bar (Day T) for Day T+1 Open execution.
        Applies explicit common eligibility gates before strategy evaluation.
        Uses strategy-specific scoring to avoid cross-strategy distortions.
        """
        start_t = time.perf_counter()
        scan_id = f"SCAN_{uuid.uuid4().hex[:8]}"
        scan_epoch = int(time.time())

        # 1. Resolve stocks in universe
        symbols = self.universe_mgr.get_universe_symbols(universe_key)
        if not symbols:
            symbols = self.universe_mgr.get_universe_symbols("NIFTY_50")

        # 2. Get NIFTY 50 benchmark candles
        nifty_candles = await self.data_service.get_stock_daily_candles(
            "NSE_INDEX|Nifty 50", lookback_days=500
        )
        market_regime, regime_details = self.assess_market_regime(nifty_candles)

        # 3. Determine active strategies
        active_strategies = []
        if strategy_ids:
            for s_id in strategy_ids:
                strat = get_swing_strategy(s_id)
                if strat:
                    active_strategies.append(strat)
        if not active_strategies:
            active_strategies = list(SWING_STRATEGIES_40.values())
        # Filter for entry strategies only (setup detectors and confirmation filters do not independently generate buy orders)
        entry_strategies = [s for s in active_strategies if s.role == StrategyRole.ENTRY_STRATEGY]

        qualified_signals: list[dict[str, Any]] = []
        disqualified_stocks: list[dict[str, Any]] = []

        # 4. Scan each symbol
        for sym in symbols:
            stock = self.universe_mgr.get_stock(sym)
            if not stock:
                disqualified_stocks.append({
                    "symbol": sym,
                    "rejection_code": "INSTRUMENT_NOT_FOUND",
                    "reason": "Instrument not found in NSE equity master",
                })
                continue

            inst_key = stock.instrument_key
            candles = await self.data_service.get_stock_daily_candles(inst_key, lookback_days=400)

            # Gate 1: History sufficiency
            if len(candles) < 60:
                disqualified_stocks.append({
                    "symbol": sym,
                    "company_name": stock.company_name,
                    "rejection_code": "INSUFFICIENT_HISTORY",
                    "reason": f"Insufficient history ({len(candles)} bars < 60 required)",
                })
                continue

            last_idx = len(candles) - 1
            last_candle = candles[last_idx]
            close = float(last_candle["close"])
            bar_date = str(last_candle.get("date") or last_candle.get("time"))[:10]

            # Gate 2: Absolute price bounds
            if close < min_price or close > max_price:
                disqualified_stocks.append({
                    "symbol": sym,
                    "company_name": stock.company_name,
                    "close": close,
                    "rejection_code": "PRICE_OUT_OF_BOUNDS",
                    "reason": f"Closing price ₹{close:.2f} out of permitted bounds [₹{min_price:.0f}, ₹{max_price:.0f}]",
                })
                continue

            # Compute indicators
            indicators = compute_all_swing_indicators(candles, nifty_candles)

            # Gate 3: Liquidity / Turnover gate
            vol_sma20 = indicators["vol_sma20"][last_idx]
            if vol_sma20 is not None:
                turnover_cr = (vol_sma20 * close) / 10000000.0  # ₹ Crores
                if turnover_cr < min_turnover_cr:
                    disqualified_stocks.append({
                        "symbol": sym,
                        "company_name": stock.company_name,
                        "close": close,
                        "turnover_cr": round(turnover_cr, 2),
                        "rejection_code": "INSUFFICIENT_LIQUIDITY",
                        "reason": f"20-day avg turnover ₹{turnover_cr:.2f} Cr below minimum ₹{min_turnover_cr:.2f} Cr gate",
                    })
                    continue

            # Evaluate strategies
            matched_signal: SwingSignal | None = None
            strategy_rejections: list[str] = []

            for strat in entry_strategies:
                # Gate 4: Market regime compatibility check
                # Trend-following breakouts require non-bearish benchmark
                if strat.strategy_id in ("SWING_VCP_BREAKOUT_V1", "SWING_DONCHIAN_BREAKOUT_V1") and market_regime == "BEARISH":
                    strategy_rejections.append(f"{strat.strategy_id}: Market regime BEARISH blocks breakout setups")
                    continue

                sig = strat.evaluate_bar(last_idx, candles, indicators, sym, inst_key)
                if sig:
                    matched_signal = sig
                    break
                else:
                    strategy_rejections.append(f"{strat.strategy_id}: Setup criteria not met")

            if matched_signal:
                # Use strategy-specific score directly
                strat_score = matched_signal.score
                sig_dict = matched_signal.to_dict()
                sig_dict["company_name"] = stock.company_name
                sig_dict["sector"] = stock.sector or "N/A"
                sig_dict["market_regime"] = market_regime
                sig_dict["completed_bar_date"] = bar_date
                sig_dict["execution_timing"] = "DAY_T_PLUS_1_OPEN"

                if strat_score >= min_score:
                    qualified_signals.append(sig_dict)
                else:
                    disqualified_stocks.append({
                        "symbol": sym,
                        "company_name": stock.company_name,
                        "close": close,
                        "strategy_id": matched_signal.strategy_id,
                        "score": round(strat_score, 1),
                        "rejection_code": "SCORE_BELOW_THRESHOLD",
                        "reason": f"Strategy quality score {strat_score:.1f} below threshold {min_score:.1f}",
                    })
            else:
                # Structured diagnosis for why no setup triggered
                sma200 = indicators["sma200"][last_idx]
                if sma200 and close < sma200:
                    diag = f"Below 200 SMA (₹{close:.2f} < ₹{sma200:.2f})"
                    code = "BELOW_200_SMA"
                elif indicators["donchian_upper_20"][last_idx] and close <= indicators["donchian_upper_20"][last_idx]:
                    diag = "Inside 20-day range (No breakout)"
                    code = "RANGE_BOUND"
                else:
                    diag = "No active strategy triggered on completed Day T bar"
                    code = "NO_STRATEGY_TRIGGER"

                disqualified_stocks.append({
                    "symbol": sym,
                    "company_name": stock.company_name,
                    "close": close,
                    "rejection_code": code,
                    "reason": diag,
                    "strategy_diagnostics": strategy_rejections[:3],
                })

        # Sort qualified signals by strategy quality score descending
        qualified_signals.sort(key=lambda s: s["score"], reverse=True)

        duration = (time.perf_counter() - start_t) * 1000.0
        result = ScanResult(
            scan_id=scan_id,
            scan_time=scan_epoch,
            universe=universe_key,
            execution_timing="DAY_T_PLUS_1_OPEN",
            total_scanned=len(symbols),
            qualified_count=len(qualified_signals),
            disqualified_count=len(disqualified_stocks),
            market_regime=market_regime,
            market_regime_details=regime_details,
            signals=qualified_signals,
            disqualified=disqualified_stocks[:100],  # Structured audit list
            duration_ms=duration,
        )
        return result


_GLOBAL_SCANNER: SwingScanner | None = None


def get_swing_scanner() -> SwingScanner:
    global _GLOBAL_SCANNER
    if _GLOBAL_SCANNER is None:
        _GLOBAL_SCANNER = SwingScanner()
    return _GLOBAL_SCANNER
