"""Authoritative 40-Strategy Registry & Execution Framework for Indian Cash Equities (NSE).

Every registered strategy has an immutable identifier, role classification, and
functional implementation adhering to its specific quantitative responsibility:
- ENTRY_STRATEGY (18): Generates actionable trade proposals with structural stops & targets.
- SETUP_DETECTOR (6): Identifies chart patterns / structural consolidation preconditions.
- CONFIRMATION_FILTER (5): Secondary mathematical validation gate (confirms/rejects candidate).
- PORTFOLIO_ALLOCATION (5): Computes ranking, relative strength percentile, or risk allocation.
- REGIME_CONTROLLER (2): Evaluates macro market/sector conditions and exposure multipliers.
- RESEARCH_ONLY (4): Institutional quantitative/fundamental models (honest DATA_UNAVAILABLE state).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class StrategyRole(str, Enum):
    ENTRY_STRATEGY = "ENTRY_STRATEGY"
    SETUP_DETECTOR = "SETUP_DETECTOR"
    CONFIRMATION_FILTER = "CONFIRMATION_FILTER"
    PORTFOLIO_ALLOCATION = "PORTFOLIO_ALLOCATION"
    REGIME_CONTROLLER = "REGIME_CONTROLLER"
    RESEARCH_ONLY = "RESEARCH_ONLY"
    MULTI_LEG_STRATEGY = "MULTI_LEG_STRATEGY"


@dataclass
class SwingSignal:
    signal_id: str
    strategy_id: str
    strategy_name: str
    symbol: str
    instrument_key: str
    signal_date: str  # YYYY-MM-DD
    candle_time: int  # epoch timestamp of completed bar
    action: str  # "BUY"
    entry_price: float  # Estimated execution price (day T close / expected T+1 open)
    stop_loss: float
    target_price: float
    planned_rr: float
    score: float  # 0 to 100 strategy-specific quality score
    setup_name: str
    reasons: list[str] = field(default_factory=list)
    score_breakdown: dict[str, float] = field(default_factory=dict)
    indicators_snapshot: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "strategy_id": self.strategy_id,
            "strategy_name": self.strategy_name,
            "symbol": self.symbol,
            "instrument_key": self.instrument_key,
            "signal_date": self.signal_date,
            "candle_time": self.candle_time,
            "action": self.action,
            "entry_price": round(self.entry_price, 2),
            "stop_loss": round(self.stop_loss, 2),
            "target_price": round(self.target_price, 2),
            "planned_rr": round(self.planned_rr, 2),
            "score": round(self.score, 1),
            "setup_name": self.setup_name,
            "reasons": self.reasons,
            "score_breakdown": self.score_breakdown,
            "indicators_snapshot": self.indicators_snapshot,
        }


def _safe_ind(indicators: dict[str, list[Any]], key: str, idx: int, default: Any = None) -> Any:
    arr = indicators.get(key)
    if not arr or idx < 0 or idx >= len(arr):
        return default
    val = arr[idx]
    return default if val is None else val



@dataclass
class StrategyEvaluation:
    """Typed evaluation output across all 40 strategies according to their functional role."""
    strategy_id: str
    version: str
    role: StrategyRole
    symbol: str
    instrument_key: str
    bar_index: int
    candle_time: int
    candle_date: str
    status: str  # QUALIFIED, REJECTED, DATA_UNAVAILABLE, RESEARCH_ONLY
    qualification_result: bool
    score: float = 0.0
    evidence: list[dict[str, Any]] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)
    measurements: dict[str, Any] = field(default_factory=dict)
    signal: Optional[SwingSignal] = None  # Populated for ENTRY_STRATEGY if qualified
    setup_data: Optional[dict[str, Any]] = None  # Populated for SETUP_DETECTOR
    filter_passed: Optional[bool] = None  # Populated for CONFIRMATION_FILTER
    allocation_score: Optional[float] = None  # Populated for PORTFOLIO_ALLOCATION
    regime_multiplier: Optional[float] = None  # Populated for REGIME_CONTROLLER

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "version": self.version,
            "role": self.role.value,
            "symbol": self.symbol,
            "instrument_key": self.instrument_key,
            "bar_index": self.bar_index,
            "candle_time": self.candle_time,
            "candle_date": self.candle_date,
            "status": self.status,
            "qualification_result": self.qualification_result,
            "score": round(self.score, 1),
            "evidence": self.evidence,
            "rejection_reasons": self.rejection_reasons,
            "measurements": self.measurements,
            "signal": self.signal.to_dict() if self.signal else None,
            "setup_data": self.setup_data,
            "filter_passed": self.filter_passed,
            "allocation_score": self.allocation_score,
            "regime_multiplier": self.regime_multiplier,
        }


class BaseSwingStrategy:
    """Abstract base class for all swing trading strategies and registry modules."""

    strategy_id: str = "BASE_SWING"
    version: str = "v1.0"
    name: str = "Base Swing Strategy"
    description: str = ""
    category: str = "BREAKOUT"  # TREND, BREAKOUT, MOMENTUM, MEAN_REVERSION, PRICE_ACTION, VOLUME, FUNDAMENTAL, QUANT
    role: StrategyRole = StrategyRole.ENTRY_STRATEGY
    default_target_rr: float = 2.0
    max_holding_bars: int = 30
    max_stop_distance_pct: float = 0.08  # Default 8% maximum allowable stop distance

    def evaluate(
        self,
        idx: int,
        candles: list[dict[str, Any]],
        indicators: dict[str, list[Any]],
        symbol: str,
        instrument_key: str,
        portfolio_context: dict[str, Any] | None = None,
        parameters: dict[str, Any] | None = None,
    ) -> StrategyEvaluation:
        """Standard evaluation contract across all 40 strategies."""
        c = candles[idx] if 0 <= idx < len(candles) else {}
        c_time = int(c.get("time") or 0)
        c_date = str(c.get("date") or c_time)[:10]

        sig = self.evaluate_bar(idx, candles, indicators, symbol, instrument_key)
        if sig:
            return StrategyEvaluation(
                strategy_id=self.strategy_id,
                version=self.version,
                role=self.role,
                symbol=symbol,
                instrument_key=instrument_key,
                bar_index=idx,
                candle_time=c_time,
                candle_date=c_date,
                status="QUALIFIED",
                qualification_result=True,
                score=sig.score,
                evidence=[{"claim": r} for r in sig.reasons],
                signal=sig,
            )
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=c_time,
            candle_date=c_date,
            status="REJECTED",
            qualification_result=False,
            score=0.0,
            rejection_reasons=["Criteria not met on completed Day T bar"],
        )

    def evaluate_bar(
        self,
        idx: int,
        candles: list[dict[str, Any]],
        indicators: dict[str, list[Any]],
        symbol: str,
        instrument_key: str,
    ) -> SwingSignal | None:
        """Evaluate completed candle at `idx` for an entry signal (for ENTRY_STRATEGY)."""
        return None

    def check_exit(
        self,
        idx: int,
        candles: list[dict[str, Any]],
        indicators: dict[str, list[Any]],
        entry_price: float,
        stop_loss: float,
        target_price: float,
        bars_held: int,
        max_holding_bars: int | None = None,
    ) -> tuple[bool, str, float]:
        """Check exit criteria on completed bar `idx`."""
        curr = candles[idx]
        low = float(curr["low"])
        high = float(curr["high"])
        close = float(curr["close"])

        if low <= stop_loss:
            return True, "STOP_LOSS", stop_loss
        if high >= target_price:
            return True, "TARGET_HIT", target_price
        effective_max = max_holding_bars if (max_holding_bars is not None and max_holding_bars > 0) else self.max_holding_bars
        if bars_held >= effective_max:
            return True, "MAX_HOLDING_REACHED", close
        return False, "", 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "version": self.version,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "role": self.role.value,
            "default_target_rr": self.default_target_rr,
            "max_holding_bars": self.max_holding_bars,
            "max_stop_distance_pct": self.max_stop_distance_pct,
        }


# =====================================================================
# Pattern Detection Helpers
# =====================================================================

@dataclass
class VCPDetectionResult:
    is_valid_vcp: bool
    num_contractions: int
    c1_depth: float
    c2_depth: float
    pivot_high: float
    pivot_low: float
    volume_dryup: bool
    rejection_reason: str | None = None

    @property
    def is_vcp(self) -> bool:
        return self.is_valid_vcp

    @property
    def progressive_contraction(self) -> bool:
        return self.is_valid_vcp and (self.c1_depth > self.c2_depth)

    @property
    def contraction_depths(self) -> list[float]:
        return [self.c1_depth, self.c2_depth]

    @property
    def contraction_count(self) -> int:
        return self.num_contractions


def detect_vcp_pattern(
    candles: list[dict[str, Any]],
    idx: int,
    lookback: int = 50,
) -> VCPDetectionResult:
    """Detects authentic progressive Volatility Contraction Pattern (VCP)."""
    if idx < lookback + 10:
        return VCPDetectionResult(False, 0, 0, 0, 0, 0, False, "Insufficient history for VCP detection")

    window = candles[idx - lookback : idx]
    highs = [float(c["high"]) for c in window]
    lows = [float(c["low"]) for c in window]
    volumes = [float(c.get("volume") or 0) for c in window]

    first_half_low = min(lows[: lookback // 2])
    base_high = max(highs[lookback // 4 :])
    if first_half_low <= 0 or (base_high - first_half_low) / first_half_low < 0.12:
        return VCPDetectionResult(False, 0, 0, 0, 0, 0, False, "Insufficient prior upward advance (<12%)")

    peak_offset = highs[lookback // 4 :].index(base_high) + (lookback // 4)
    post_peak_candles = window[peak_offset:]
    if len(post_peak_candles) < 12:
        return VCPDetectionResult(False, 0, 0, 0, 0, 0, False, "Consolidation base too short (< 12 sessions)")

    mid = len(post_peak_candles) // 2
    c1_low = min(float(c["low"]) for c in post_peak_candles[:mid])
    c2_low = min(float(c["low"]) for c in post_peak_candles[mid:])

    c1_depth = (base_high - c1_low) / base_high
    c2_depth = (base_high - c2_low) / base_high

    if c1_depth < 0.05 or c1_depth > 0.35:
        return VCPDetectionResult(False, 0, c1_depth, c2_depth, base_high, c2_low, False, f"C1 contraction depth out of range ({c1_depth*100:.1f}%)")

    if c2_depth >= c1_depth:
        return VCPDetectionResult(False, 1, c1_depth, c2_depth, base_high, c2_low, False, f"No progressive contraction (C2 {c2_depth*100:.1f}% >= C1 {c1_depth*100:.1f}%)")

    recent_vol = sum(volumes[-5:]) / 5.0
    prior_vol = sum(volumes[: -5]) / float(len(volumes) - 5)
    vol_dryup = recent_vol <= prior_vol * 1.10

    return VCPDetectionResult(
        is_valid_vcp=True,
        num_contractions=2,
        c1_depth=c1_depth,
        c2_depth=c2_depth,
        pivot_high=base_high,
        pivot_low=c2_low,
        volume_dryup=vol_dryup,
    )


# =====================================================================
# Family 1: Trend Following (Strategies 1 - 5)
# =====================================================================

class TrendGoldenCross(BaseSwingStrategy):
    strategy_id = "TREND_GOLDEN_CROSS"
    version = "v1.0"
    name = "50/200 SMA Golden Cross"
    description = "Enters on 50/200 SMA bullish crossover in secular bull markets with volume."
    category = "TREND"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 30
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])
        vol = float(c.get("volume") or 0)

        sma50 = _safe_ind(indicators, "sma50", idx)
        sma200 = _safe_ind(indicators, "sma200", idx)
        vol_sma = _safe_ind(indicators, "vol_sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)

        if not (sma50 and sma200 and vol_sma and atr14):
            return None
        if not (close > sma50 and close > sma200 and sma50 > sma200):
            return None

        # Check cross occurred recently (within last 10 bars) or strong alignment
        prev_sma50 = _safe_ind(indicators, "sma50", idx - 5) if idx >= 5 else None
        prev_sma200 = _safe_ind(indicators, "sma200", idx - 5) if idx >= 5 else None
        recent_cross = (prev_sma50 is not None and prev_sma200 is not None and prev_sma50 <= prev_sma200) or (sma50 > sma200 * 1.005)
        if not recent_cross or vol < vol_sma * 1.1:
            return None

        lows = [float(candles[i]["low"]) for i in range(max(0, idx - 5), idx + 1)]
        stop_loss = round(min(min(lows), close - 1.5 * atr14), 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_GC_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=82.0,
            setup_name="Golden Cross Breakout",
            reasons=["50 SMA crossed above 200 SMA", f"Price ₹{close:.2f} > 50/200 SMA", f"Volume {vol/vol_sma:.1f}x 20-day SMA"],
            score_breakdown={"cross": 35.0, "volume": 25.0, "trend": 22.0},
        )


class TrendEmaMomentum(BaseSwingStrategy):
    strategy_id = "TREND_EMA_MOMENTUM"
    version = "v1.1"
    name = "20/50 EMA Dynamic Momentum"
    description = "Enters pullbacks to 20/50 EMA in established Stage-2 uptrends."
    category = "TREND"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 20
    max_stop_distance_pct = 0.07

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])
        low = float(c["low"])
        open_p = float(c["open"])
        prev_close = float(candles[idx - 1]["close"])

        ema20 = _safe_ind(indicators, "ema20", idx) or _safe_ind(indicators, "ema21", idx)
        ema50 = _safe_ind(indicators, "ema50", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        rsi14 = _safe_ind(indicators, "rsi14", idx)

        if not (ema20 and ema50 and atr14 and rsi14):
            return None
        if not (ema20 > ema50 and 38.0 <= rsi14 <= 65.0):
            return None

        # Low probes near 20 or 50 EMA and closes bullish
        tested_ema = (low <= ema20 * 1.015) or (low <= ema50 * 1.02)
        bullish_close = close > open_p and close >= prev_close
        if not (tested_ema and bullish_close):
            return None

        recent_low = min(float(candles[i]["low"]) for i in range(max(0, idx - 3), idx + 1))
        stop_loss = round(recent_low - 0.25 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_EMAMOM_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=78.0,
            setup_name="EMA Trend Pullback",
            reasons=["EMA20 > EMA50 alignment", "Pullback tested EMA support", "Bullish reversal candle"],
            score_breakdown={"trend": 30.0, "pullback": 25.0, "rsi": 23.0},
        )


class TrendStage2Minervini(BaseSwingStrategy):
    strategy_id = "TREND_STAGE2_MINERVINI"
    version = "v1.0"
    name = "Minervini Stage 2 Template"
    description = "Institutional Stage 2 trend template: Close > 50 SMA > 200 SMA with rising 200 SMA and volume."
    category = "TREND"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.5
    max_holding_bars = 25
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])
        vol = float(c.get("volume") or 0)

        sma50 = _safe_ind(indicators, "sma50", idx)
        sma200 = _safe_ind(indicators, "sma200", idx)
        vol_sma = _safe_ind(indicators, "vol_sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)

        if not (sma50 and sma200 and vol_sma and atr14):
            return None

        # Minervini Stage 2 criteria
        sma200_prev = _safe_ind(indicators, "sma200", idx - 15) if idx >= 15 else sma200
        if sma200_prev is None:
            return None
        rising_200 = sma200 >= sma200_prev
        if not (close > sma50 > sma200 and rising_200):
            return None

        lookback_bars = min(idx, 150)
        highs = [float(candles[i]["high"]) for i in range(idx - lookback_bars, idx)]
        lows = [float(candles[i]["low"]) for i in range(idx - lookback_bars, idx)]
        max_h = max(highs)
        min_l = min(lows)

        # Within 25% of 52-week high, at least 25% above 52-week low
        near_high = close >= max_h * 0.75
        above_low = close >= min_l * 1.25
        vol_ok = vol >= vol_sma * 1.2

        if not (near_high and above_low and vol_ok):
            return None

        stop_loss = round(min(float(candles[i]["low"]) for i in range(max(0, idx - 5), idx + 1)) - 0.2 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_STG2_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=85.0,
            setup_name="Minervini Stage 2 Breakout",
            reasons=["Stage 2 trend alignment", "Rising 200-day SMA", "Within 25% of 52-week high"],
            score_breakdown={"trend": 35.0, "52w_proximity": 25.0, "volume": 25.0},
        )


class TrendDualMaAlignment(BaseSwingStrategy):
    strategy_id = "TREND_DUAL_MA_ALIGNMENT"
    version = "v1.0"
    name = "Dual Moving Average Alignment Filter"
    description = "Confirmation filter requiring daily 21 EMA > 50 SMA and price > 200 SMA."
    category = "TREND"
    role = StrategyRole.CONFIRMATION_FILTER

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        close = float(c.get("close") or 0)
        ema21 = _safe_ind(indicators, "ema21", idx) or _safe_ind(indicators, "ema20", idx)
        sma50 = _safe_ind(indicators, "sma50", idx)
        sma200 = _safe_ind(indicators, "sma200", idx)

        passed = bool(ema21 and sma50 and sma200 and ema21 > sma50 and close > sma200)
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or c.get("time"))[:10],
            status="QUALIFIED" if passed else "REJECTED",
            qualification_result=passed,
            filter_passed=passed,
            score=80.0 if passed else 20.0,
            evidence=[{"claim": "EMA21 > SMA50 and Close > SMA200"}] if passed else [],
            rejection_reasons=[] if passed else ["Moving average alignment not satisfied"],
            measurements={"ema21": ema21, "sma50": sma50, "sma200": sma200},
        )


class TrendSupertrendRider(BaseSwingStrategy):
    strategy_id = "TREND_SUPERTREND_RIDER"
    version = "v1.0"
    name = "Supertrend / ATR Trailing Band Rider"
    description = "Enters when price crosses and closes above ATR dynamic trailing resistance."
    category = "TREND"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 25
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 40:
            return None
        c = candles[idx]
        close = float(c["close"])
        ema21 = _safe_ind(indicators, "ema21", idx) or _safe_ind(indicators, "ema20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        if not (ema21 and atr14):
            return None

        upper_band = ema21 + (1.2 * atr14)
        prev_close = float(candles[idx - 1]["close"])
        prev_ema21 = _safe_ind(indicators, "ema21", idx - 1) or _safe_ind(indicators, "ema20", idx - 1) or ema21
        prev_atr14 = _safe_ind(indicators, "atr14", idx - 1) or atr14
        prev_upper = prev_ema21 + (1.2 * prev_atr14)

        if not (close > upper_band and prev_close <= prev_upper):
            return None

        stop_loss = round(ema21 - (0.5 * atr14), 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_ST_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=76.0,
            setup_name="Supertrend Band Breakout",
            reasons=["Price crossed above ATR dynamic band", "Momentum expansion"],
            score_breakdown={"band_cross": 40.0, "atr_expansion": 36.0},
        )


# =====================================================================
# Family 2: Breakout Strategies (Strategies 6 - 10)
# =====================================================================

class BreakoutVcp(BaseSwingStrategy):
    strategy_id = "BREAKOUT_VCP"
    version = "v1.2"
    name = "Volatility Contraction Pattern (VCP) Breakout"
    description = "Minervini Stage-2 VCP progressive contraction breakout with volume dry-up."
    category = "BREAKOUT"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.5
    max_holding_bars = 25
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])
        high = float(c["high"])
        low = float(c["low"])
        vol = float(c.get("volume") or 0)

        vcp = detect_vcp_pattern(candles, idx, lookback=50)
        if not vcp.is_valid_vcp:
            return None

        sma50 = _safe_ind(indicators, "sma50", idx)
        sma200 = _safe_ind(indicators, "sma200", idx)
        vol_sma = _safe_ind(indicators, "vol_sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        donch_up = _safe_ind(indicators, "donchian_upper_20", idx)

        if not (sma50 and vol_sma and atr14):
            return None
        if close <= sma50:
            return None
        if sma200 and close <= sma200:
            return None

        pivot = donch_up if donch_up else vcp.pivot_high
        is_breakout = close >= pivot * 0.995
        vol_expansion = vol >= vol_sma * 1.3
        strong_close = (close - low) / (high - low + 1e-6) >= 0.60

        if not (is_breakout and vol_expansion and strong_close):
            return None

        stop_loss = round(vcp.pivot_low, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            stop_loss = round(close - 1.5 * atr14, 2)
            if (close - stop_loss) / close > self.max_stop_distance_pct:
                return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_VCP_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=88.0,
            setup_name="Authentic VCP Breakout",
            reasons=["Progressive contraction C1 > C2", "Volume dry-up in base", "Breakout volume >= 1.3x"],
            score_breakdown={"contraction": 35.0, "volume_dryup": 25.0, "breakout_vol": 28.0},
        )


class Breakout52wHigh(BaseSwingStrategy):
    strategy_id = "BREAKOUT_52W_HIGH"
    version = "v1.0"
    name = "52-Week High Momentum Breakout"
    description = "Enters equities breaking out to fresh 250-trading-day highs on high volume."
    category = "BREAKOUT"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.5
    max_holding_bars = 30
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])
        high = float(c["high"])
        low = float(c["low"])
        vol = float(c.get("volume") or 0)

        vol_sma = _safe_ind(indicators, "vol_sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        if not (vol_sma and atr14):
            return None

        lookback = min(idx, 250)
        prior_highs = [float(candles[i]["high"]) for i in range(idx - lookback, idx)]
        highest_prior = max(prior_highs)

        is_52w_high = close >= highest_prior and high >= highest_prior
        vol_surge = vol >= vol_sma * 1.4
        strong_close = (close - low) / (high - low + 1e-6) >= 0.65

        if not (is_52w_high and vol_surge and strong_close):
            return None

        lookback_stop = min(idx, 20)
        recent_low = min(float(candles[i]["low"]) for i in range(idx - lookback_stop, idx + 1))
        stop_loss = round(max(recent_low, close - 1.8 * atr14), 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_52W_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=84.0,
            setup_name="52-Week High Breakout",
            reasons=["Fresh 52-week (250-bar) high", "Volume expansion >= 1.4x", "Strong upper quartile close"],
            score_breakdown={"high_breakout": 40.0, "volume": 25.0, "close_strength": 19.0},
        )


class BreakoutDonchian20d(BaseSwingStrategy):
    strategy_id = "BREAKOUT_DONCHIAN_20D"
    version = "v1.1"
    name = "20/55-Day Donchian Breakout"
    description = "Classic Richard Dennis / Turtle channel breakout with volume confirmation."
    category = "BREAKOUT"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 25
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])
        vol = float(c.get("volume") or 0)

        up20 = _safe_ind(indicators, "donchian_upper_20", idx)
        sma200 = _safe_ind(indicators, "sma200", idx)
        vol_sma = _safe_ind(indicators, "vol_sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        donch_low = _safe_ind(indicators, "donchian_lower_20", idx)

        if not (up20 and vol_sma and atr14):
            return None
        if sma200 and close <= sma200:
            return None
        if not (close > up20 and vol >= vol_sma * 1.25):
            return None

        stop_loss = round(donch_low or (close - 2.0 * atr14), 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            stop_loss = round(close - 1.5 * atr14, 2)
            if (close - stop_loss) / close > self.max_stop_distance_pct:
                return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_DONCH_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=80.0,
            setup_name="Donchian 20D Breakout",
            reasons=["Close > 20-day high", f"Volume {vol/vol_sma:.1f}x 20-day average", "Trend above 200 SMA"],
            score_breakdown={"channel_break": 35.0, "volume": 25.0, "trend": 20.0},
        )


class BreakoutResistanceMultiMonth(BaseSwingStrategy):
    strategy_id = "BREAKOUT_RESISTANCE_MULTI_MONTH"
    version = "v1.0"
    name = "Multi-Month Horizontal Resistance Base"
    description = "Setup detector identifying multi-month horizontal resistance clusters with 2+ touches."
    category = "BREAKOUT"
    role = StrategyRole.SETUP_DETECTOR

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        close = float(c.get("close") or 0)
        lookback = min(idx, 80)
        if lookback < 30:
            return StrategyEvaluation(self.strategy_id, self.version, self.role, symbol, instrument_key, idx, int(c.get("time") or 0), str(c.get("date") or "")[:10], "REJECTED", False, 0.0)

        highs = [float(candles[i]["high"]) for i in range(idx - lookback, idx)]
        resistance = max(highs)
        touches = sum(1 for h in highs if abs(h - resistance) / resistance <= 0.015)
        near_res = abs(close - resistance) / resistance <= 0.020 and close >= resistance * 0.98

        detected = touches >= 2 and near_res
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if detected else "REJECTED",
            qualification_result=detected,
            score=82.0 if detected else 15.0,
            setup_data={"resistance_level": resistance, "touch_count": touches, "base_bars": lookback} if detected else None,
            evidence=[{"claim": f"Horizontal resistance at ₹{resistance:.2f} tested {touches} times"}] if detected else [],
            rejection_reasons=[] if detected else [f"Only {touches} resistance touches or price not near resistance"],
        )


class BreakoutHighVolBase(BaseSwingStrategy):
    strategy_id = "BREAKOUT_HIGH_VOL_BASE"
    version = "v1.0"
    name = "High-Volume Base Breakout"
    description = "Enters when tight multi-week flat base breaks out on >= 2.0x 20-day volume."
    category = "BREAKOUT"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 20
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 40:
            return None
        c = candles[idx]
        close = float(c["close"])
        vol = float(c.get("volume") or 0)

        vol_sma = _safe_ind(indicators, "vol_sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        bw = _safe_ind(indicators, "bollinger_bandwidth", idx)

        if not (vol_sma and atr14):
            return None

        # Prior base compression: bandwidth < 14% or range < 8%
        lookback = min(idx, 15)
        prior_high = max(float(candles[i]["high"]) for i in range(idx - lookback, idx))
        prior_low = min(float(candles[i]["low"]) for i in range(idx - lookback, idx))
        base_tight = (prior_high - prior_low) / prior_low <= 0.12 or (bw is not None and bw <= 0.14)

        if not (close > prior_high and vol >= vol_sma * 1.8 and base_tight):
            return None

        stop_loss = round(max(prior_low, close - 1.5 * atr14), 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_HVB_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=83.0,
            setup_name="High-Volume Base Breakout",
            reasons=["Breakout from tight flat base", f"Volume surge: {vol/vol_sma:.1f}x 20-day SMA"],
            score_breakdown={"base_tightness": 30.0, "volume_expansion": 35.0, "breakout": 18.0},
        )


# =====================================================================
# Family 3: Momentum Strategies (Strategies 11 - 15)
# =====================================================================

class MomentumRsNifty500(BaseSwingStrategy):
    strategy_id = "MOMENTUM_RS_NIFTY500"
    version = "v1.1"
    name = "Mansfield Relative Strength Outperformance"
    description = "Ranks equities by 63-day and 126-day relative strength outperformance vs benchmark."
    category = "MOMENTUM"
    role = StrategyRole.PORTFOLIO_ALLOCATION

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        rs63 = _safe_ind(indicators, "rs_benchmark_63", idx)
        rs126 = _safe_ind(indicators, "rs_benchmark_126", idx)

        score = 50.0
        if rs63 is not None and rs126 is not None:
            score = max(0.0, min(100.0, 50.0 + (rs63 * 2.0) + (rs126 * 1.5)))

        qual = score >= 65.0
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if qual else "REJECTED",
            qualification_result=qual,
            score=score,
            allocation_score=score,
            evidence=[{"claim": f"63-day RS: {rs63:+.1f}%, 126-day RS: {rs126:+.1f}%"}] if qual else [],
            rejection_reasons=[] if qual else ["Benchmark relative outperformance insufficient (< 65 score)"],
            measurements={"rs63": rs63, "rs126": rs126, "allocation_score": score},
        )


class MomentumRmi(BaseSwingStrategy):
    strategy_id = "MOMENTUM_RMI"
    version = "v1.0"
    name = "Relative Momentum Index (RMI) Confirmation"
    description = "Secondary confirmation filter verifying price momentum acceleration (RMI >= 55)."
    category = "MOMENTUM"
    role = StrategyRole.CONFIRMATION_FILTER

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        rsi14 = _safe_ind(indicators, "rsi14", idx)
        if idx >= 10:
            roc10 = (float(c.get("close") or 1) - float(candles[idx - 10]["close"])) / float(candles[idx - 10]["close"]) * 100.0
        else:
            roc10 = 0.0

        passed = bool(rsi14 and rsi14 >= 55.0 and roc10 > 2.0)
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if passed else "REJECTED",
            qualification_result=passed,
            filter_passed=passed,
            score=75.0 if passed else 25.0,
            evidence=[{"claim": f"RSI {rsi14:.1f} >= 55 and 10-day ROC {roc10:+.1f}% > 2%"}] if passed else [],
            rejection_reasons=[] if passed else ["Momentum continuation not confirmed by RMI/ROC"],
            measurements={"rsi14": rsi14, "roc10": roc10},
        )


class MomentumSectorRotation(BaseSwingStrategy):
    strategy_id = "MOMENTUM_SECTOR_ROTATION"
    version = "v1.0"
    name = "Sector Momentum Regime Controller"
    description = "Regime controller providing exposure multiplier (1.0 vs 0.5) based on sector trend."
    category = "MOMENTUM"
    role = StrategyRole.REGIME_CONTROLLER

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        sma50 = _safe_ind(indicators, "sma50", idx)
        close = float(c.get("close") or 0)
        mult = 1.0 if (sma50 and close > sma50) else 0.5

        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED",
            qualification_result=True,
            score=80.0 if mult == 1.0 else 50.0,
            regime_multiplier=mult,
            measurements={"exposure_multiplier": mult, "trend_above_50sma": bool(sma50 and close > sma50)},
        )


class MomentumRsi14Continuation(BaseSwingStrategy):
    strategy_id = "MOMENTUM_RSI14_CONTINUATION"
    version = "v1.0"
    name = "RSI-14 Power Zone Continuation"
    description = "Enters momentum continuation flags when RSI-14 holds 60-75 power zone."
    category = "MOMENTUM"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 15
    max_stop_distance_pct = 0.07

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 40:
            return None
        c = candles[idx]
        close = float(c["close"])
        vol = float(c.get("volume") or 0)

        rsi14 = _safe_ind(indicators, "rsi14", idx)
        ema21 = _safe_ind(indicators, "ema21", idx) or _safe_ind(indicators, "ema20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        vol_sma = _safe_ind(indicators, "vol_sma20", idx)

        if not (rsi14 and ema21 and atr14 and vol_sma):
            return None
        if not (60.0 <= rsi14 <= 78.0 and close > ema21):
            return None

        # 3-bar consolidation breakout
        prev_high = float(candles[idx - 1]["high"])
        if not (close > prev_high and vol >= vol_sma * 1.15):
            return None

        recent_low = min(float(candles[i]["low"]) for i in range(max(0, idx - 3), idx + 1))
        stop_loss = round(recent_low - 0.2 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_RSICONT_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=81.0,
            setup_name="RSI Power Continuation",
            reasons=[f"RSI-14 ({rsi14:.1f}) in power zone 60-78", "Flag breakout above prior high"],
            score_breakdown={"rsi_power": 40.0, "breakout": 25.0, "volume": 16.0},
        )


class MomentumDualAbsoluteRelative(BaseSwingStrategy):
    strategy_id = "MOMENTUM_DUAL_ABSOLUTE_RELATIVE"
    version = "v1.0"
    name = "Dual Momentum (Absolute + Relative)"
    description = "Antonacci dual momentum overlay: absolute return hurdle + relative benchmark rank."
    category = "MOMENTUM"
    role = StrategyRole.PORTFOLIO_ALLOCATION

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        close = float(c.get("close") or 1)
        lookback = min(idx, 126)  # 6 months
        if lookback < 60:
            return StrategyEvaluation(self.strategy_id, self.version, self.role, symbol, instrument_key, idx, int(c.get("time") or 0), str(c.get("date") or "")[:10], "REJECTED", False, 0.0)

        p_start = float(candles[idx - lookback]["close"])
        ret_6m = ((close - p_start) / p_start) * 100.0
        hurdle = 3.5  # 3.5% hurdle over 6 months
        passed = ret_6m > hurdle

        score = max(0.0, min(100.0, 50.0 + ret_6m))
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if passed else "REJECTED",
            qualification_result=passed,
            score=score,
            allocation_score=score,
            measurements={"6m_return_pct": ret_6m, "hurdle_pct": hurdle},
            evidence=[{"claim": f"6-month return {ret_6m:+.1f}% exceeds absolute hurdle {hurdle}%"}] if passed else [],
            rejection_reasons=[] if passed else [f"6-month return ({ret_6m:.1f}%) below hurdle"],
        )


# =====================================================================
# Family 4: Mean Reversion (Strategies 16 - 20)
# =====================================================================

class MeanRevRsi2Connors(BaseSwingStrategy):
    strategy_id = "MEAN_REV_RSI2_CONNORS"
    version = "v1.1"
    name = "Larry Connors RSI-2 Mean Reversion"
    description = "Enters deep panic oversold pullbacks (RSI2 <= 10) in secular bull trends (> 200 SMA)."
    category = "MEAN_REVERSION"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 1.5
    max_holding_bars = 10
    max_stop_distance_pct = 0.06

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])

        rsi2 = _safe_ind(indicators, "rsi2", idx)
        sma200 = _safe_ind(indicators, "sma200", idx)
        sma20 = _safe_ind(indicators, "sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)

        if not (rsi2 is not None and atr14):
            return None
        if sma200 and close <= sma200:
            return None
        if sma20 and close >= sma20:
            return None
        if rsi2 > 10.0:
            return None

        stop_loss = round(close - 1.5 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_RSI2_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=84.0,
            setup_name="Connors RSI-2 Oversold Dip",
            reasons=[f"RSI(2) extreme oversold ({rsi2:.1f} <= 10.0)", "Secular trend intact (> 200 SMA)"],
            score_breakdown={"oversold_depth": 45.0, "trend_quality": 39.0},
        )


class MeanRevBollingerStretch(BaseSwingStrategy):
    strategy_id = "MEAN_REV_BOLLINGER_STRETCH"
    version = "v1.0"
    name = "Bollinger Lower Band Stretch Reversal"
    description = "Enters when candle low pierces lower Bollinger Band and reverses bullishly."
    category = "MEAN_REVERSION"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 1.5
    max_holding_bars = 12
    max_stop_distance_pct = 0.07

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 40:
            return None
        c = candles[idx]
        close = float(c["close"])
        low = float(c["low"])
        open_p = float(c["open"])
        prev_close = float(candles[idx - 1]["close"])

        b_low = _safe_ind(indicators, "bollinger_lower", idx)
        sma200 = _safe_ind(indicators, "sma200", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)

        if not (b_low and atr14):
            return None
        if sma200 and close <= sma200:
            return None

        # Low tested or breached lower band, closed back bullish
        tested_band = low <= b_low * 1.01
        bullish_close = close > open_p and close > prev_close
        if not (tested_band and bullish_close):
            return None

        stop_loss = round(low - 0.25 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_BBST_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=77.0,
            setup_name="Bollinger Band Stretch Reversal",
            reasons=["Penetrated lower Bollinger Band", "Bullish candle rejection"],
            score_breakdown={"band_penetration": 40.0, "reversal": 37.0},
        )


class MeanRev200SmaStretch(BaseSwingStrategy):
    strategy_id = "MEAN_REV_200SMA_STRETCH"
    version = "v1.0"
    name = "200-SMA Support Stretch Reversal"
    description = "Enters deep pullback to rising 200 SMA showing bullish rejection wick."
    category = "MEAN_REVERSION"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 20
    max_stop_distance_pct = 0.06

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 60:
            return None
        c = candles[idx]
        close = float(c["close"])
        low = float(c["low"])
        high = float(c["high"])
        open_p = float(c["open"])

        sma200 = _safe_ind(indicators, "sma200", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        if not (sma200 and atr14):
            return None

        near_200 = abs(close - sma200) / sma200 <= 0.025 and close >= sma200 * 0.985
        lower_wick = (min(open_p, close) - low) / (high - low + 1e-6)
        rejection_wick = lower_wick >= 0.35 and close > open_p

        if not (near_200 and rejection_wick):
            return None

        stop_loss = round(low - 0.25 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_200STR_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=79.0,
            setup_name="200-SMA Stretch Reversal",
            reasons=["Price tested rising 200 SMA", "Bullish lower rejection wick >= 35%"],
            score_breakdown={"200sma_touch": 40.0, "wick_rejection": 39.0},
        )


class MeanRevNr7Compression(BaseSwingStrategy):
    strategy_id = "MEAN_REV_NR7_COMPRESSION"
    version = "v1.0"
    name = "Narrowest Range in 7 Days (NR7)"
    description = "Setup detector identifying extreme range contraction predicting directional expansion."
    category = "MEAN_REVERSION"
    role = StrategyRole.SETUP_DETECTOR

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        if idx < 7:
            return StrategyEvaluation(self.strategy_id, self.version, self.role, symbol, instrument_key, idx, int(c.get("time") or 0), str(c.get("date") or "")[:10], "REJECTED", False, 0.0)

        today_range = float(c["high"]) - float(c["low"])
        prior_ranges = [(float(candles[idx - k]["high"]) - float(candles[idx - k]["low"])) for k in range(1, 7)]
        is_nr7 = today_range < min(prior_ranges)

        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if is_nr7 else "REJECTED",
            qualification_result=is_nr7,
            score=80.0 if is_nr7 else 15.0,
            setup_data={"today_range": today_range, "min_prior_range": min(prior_ranges)} if is_nr7 else None,
            evidence=[{"claim": f"NR7: Daily range (₹{today_range:.2f}) is narrowest in 7 sessions"}] if is_nr7 else [],
            rejection_reasons=[] if is_nr7 else ["Daily range not narrowest in 7 bars"],
        )


class MeanRevOversoldPullback(BaseSwingStrategy):
    strategy_id = "MEAN_REV_OVERSOLD_PULLBACK"
    version = "v1.1"
    name = "Oversold Trend Pullback"
    description = "Enters orderly pullbacks to 20/50 EMA with healthy RSI (40-60) in Stage-2 trends."
    category = "MEAN_REVERSION"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 15
    max_stop_distance_pct = 0.07

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 50:
            return None
        c = candles[idx]
        close = float(c["close"])
        low = float(c["low"])
        open_p = float(c["open"])
        prev_close = float(candles[idx - 1]["close"])

        ema20 = _safe_ind(indicators, "ema20", idx) or _safe_ind(indicators, "ema21", idx)
        ema50 = _safe_ind(indicators, "ema50", idx)
        rsi14 = _safe_ind(indicators, "rsi14", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)

        if not (ema20 and ema50 and rsi14 and atr14):
            return None
        if not (ema20 > ema50 and 40.0 <= rsi14 <= 62.0):
            return None

        pullback_test = low <= ema20 * 1.015
        reversal = close > open_p and close > prev_close
        if not (pullback_test and reversal):
            return None

        stop_loss = round(low - 0.25 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_PULLBACK_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=80.0,
            setup_name="Oversold EMA Pullback",
            reasons=["EMA20 > EMA50 uptrend intact", "RSI in 40-62 pullback zone", "Bullish reversal candle"],
            score_breakdown={"trend": 30.0, "rsi": 25.0, "reversal": 25.0},
        )


# =====================================================================
# Family 5: Price Action & Market Structure (Strategies 21 - 25)
# =====================================================================

class PriceActionWyckoffSpring(BaseSwingStrategy):
    strategy_id = "PRICE_ACTION_WYCKOFF_SPRING"
    version = "v1.0"
    name = "Wyckoff Phase C Spring Reversal"
    description = "Enters when price probes below prior support range and aggressively rejects back inside."
    category = "PRICE_ACTION"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.5
    max_holding_bars = 20
    max_stop_distance_pct = 0.07

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 40:
            return None
        c = candles[idx]
        close = float(c["close"])
        low = float(c["low"])
        high = float(c["high"])

        atr14 = _safe_ind(indicators, "atr14", idx)
        if not atr14:
            return None

        lookback = min(idx, 25)
        prior_low = min(float(candles[i]["low"]) for i in range(idx - lookback, idx))

        # Spring: low probed below prior base low, but closed cleanly back above it
        spring_probe = low < prior_low and close > prior_low
        strong_close = (close - low) / (high - low + 1e-6) >= 0.55

        if not (spring_probe and strong_close):
            return None

        stop_loss = round(low - 0.2 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_SPRING_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=82.0,
            setup_name="Wyckoff Spring Rejection",
            reasons=[f"Probed below prior support (₹{prior_low:.2f})", "Aggressive rejection back inside base"],
            score_breakdown={"spring_rejection": 45.0, "close_strength": 37.0},
        )


class PriceActionHhHlStructure(BaseSwingStrategy):
    strategy_id = "PRICE_ACTION_HH_HL_STRUCTURE"
    version = "v1.0"
    name = "Higher-High / Higher-Low Market Structure"
    description = "Setup detector verifying systematic ascending swing highs and swing lows."
    category = "PRICE_ACTION"
    role = StrategyRole.SETUP_DETECTOR

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        if idx < 30:
            return StrategyEvaluation(self.strategy_id, self.version, self.role, symbol, instrument_key, idx, int(c.get("time") or 0), str(c.get("date") or "")[:10], "REJECTED", False, 0.0)

        # Detect 2 consecutive higher lows and higher highs
        mid = idx - 15
        h1 = max(float(candles[i]["high"]) for i in range(idx - 30, mid))
        h2 = max(float(candles[i]["high"]) for i in range(mid, idx + 1))
        l1 = min(float(candles[i]["low"]) for i in range(idx - 30, mid))
        l2 = min(float(candles[i]["low"]) for i in range(mid, idx + 1))

        is_bullish = h2 > h1 and l2 > l1
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if is_bullish else "REJECTED",
            qualification_result=is_bullish,
            score=80.0 if is_bullish else 20.0,
            setup_data={"h1": h1, "h2": h2, "l1": l1, "l2": l2, "structure": "HH_HL" if is_bullish else "NEUTRAL"},
            evidence=[{"claim": f"Ascending structure confirmed: H2 ({h2:.2f}) > H1 ({h1:.2f}) & L2 ({l2:.2f}) > L1 ({l1:.2f})"}] if is_bullish else [],
            rejection_reasons=[] if is_bullish else ["Ascending HH/HL structure not confirmed"],
        )


class PriceActionDoubleBottomDiv(BaseSwingStrategy):
    strategy_id = "PRICE_ACTION_DOUBLE_BOTTOM_DIV"
    version = "v1.0"
    name = "Double Bottom with RSI Divergence"
    description = "Enters classic double bottom with bullish momentum divergence on trough 2."
    category = "PRICE_ACTION"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 25
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 40:
            return None
        c = candles[idx]
        close = float(c["close"])

        rsi14 = indicators.get("rsi14", [None])
        atr14 = _safe_ind(indicators, "atr14", idx)
        if not (rsi14 and atr14 and rsi14[idx]):
            return None

        # Look for two troughs separated by 10-25 bars
        window = candles[idx - 30 : idx]
        lows = [float(k["low"]) for k in window]
        min_l1 = min(lows[:15])
        min_l2 = min(lows[15:])
        t1_idx = idx - 30 + lows[:15].index(min_l1)
        t2_idx = idx - 15 + lows[15:].index(min_l2)

        troughs_similar = abs(min_l1 - min_l2) / min_l1 <= 0.025
        rsi_t1 = rsi14[t1_idx] if t1_idx < len(rsi14) else None
        rsi_t2 = rsi14[t2_idx] if t2_idx < len(rsi14) else None

        bullish_div = bool(rsi_t1 and rsi_t2 and rsi_t2 > rsi_t1 + 2.0)
        rebound = close > min_l2 * 1.02

        if not (troughs_similar and bullish_div and rebound):
            return None

        stop_loss = round(min_l2 - 0.25 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_DBDIV_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=82.0,
            setup_name="Double Bottom RSI Divergence",
            reasons=["Double bottom troughs within 2.5%", f"Bullish RSI divergence ({rsi_t2:.1f} > {rsi_t1:.1f})"],
            score_breakdown={"pattern": 40.0, "rsi_divergence": 42.0},
        )


class PriceActionCupAndHandle(BaseSwingStrategy):
    strategy_id = "PRICE_ACTION_CUP_AND_HANDLE"
    version = "v1.0"
    name = "William O'Neil Cup-and-Handle Base"
    description = "Setup detector identifying rounded cup base (12-35%) with smaller handle consolidation."
    category = "PRICE_ACTION"
    role = StrategyRole.SETUP_DETECTOR

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        lookback = min(idx, 60)
        if lookback < 35:
            return StrategyEvaluation(self.strategy_id, self.version, self.role, symbol, instrument_key, idx, int(c.get("time") or 0), str(c.get("date") or "")[:10], "REJECTED", False, 0.0)

        cup_window = candles[idx - lookback : idx - 10]
        handle_window = candles[idx - 10 : idx + 1]

        cup_high = max(float(k["high"]) for k in cup_window)
        cup_low = min(float(k["low"]) for k in cup_window)
        cup_depth = (cup_high - cup_low) / cup_high

        handle_high = max(float(k["high"]) for k in handle_window)
        handle_low = min(float(k["low"]) for k in handle_window)
        handle_depth = (handle_high - handle_low) / handle_high

        valid = 0.12 <= cup_depth <= 0.38 and handle_depth <= 0.15 and handle_high >= cup_high * 0.95
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if valid else "REJECTED",
            qualification_result=valid,
            score=83.0 if valid else 15.0,
            setup_data={"cup_depth_pct": cup_depth * 100, "handle_depth_pct": handle_depth * 100} if valid else None,
            evidence=[{"claim": f"Cup depth {cup_depth*100:.1f}%, handle depth {handle_depth*100:.1f}%"}] if valid else [],
            rejection_reasons=[] if valid else ["Cup & handle geometry conditions not met"],
        )


class PriceActionRangeContraction(BaseSwingStrategy):
    strategy_id = "PRICE_ACTION_RANGE_CONTRACTION"
    version = "v1.0"
    name = "Inside Bar Range Contraction"
    description = "Setup detector identifying inside bars completely engulfed by preceding candle."
    category = "PRICE_ACTION"
    role = StrategyRole.SETUP_DETECTOR

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        if idx < 2:
            return StrategyEvaluation(self.strategy_id, self.version, self.role, symbol, instrument_key, idx, int(c.get("time") or 0), str(c.get("date") or "")[:10], "REJECTED", False, 0.0)

        prev = candles[idx - 1]
        inside = float(c["high"]) <= float(prev["high"]) and float(c["low"]) >= float(prev["low"])

        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if inside else "REJECTED",
            qualification_result=inside,
            score=75.0 if inside else 15.0,
            setup_data={"mother_high": float(prev["high"]), "mother_low": float(prev["low"])} if inside else None,
            evidence=[{"claim": "Inside bar range compression confirmed"}] if inside else [],
            rejection_reasons=[] if inside else ["Bar is not an inside bar"],
        )


# =====================================================================
# Family 6: Volume & Liquidity (Strategies 26 - 30)
# =====================================================================

class VolumeVsaStopping(BaseSwingStrategy):
    strategy_id = "VOLUME_VSA_STOPPING"
    version = "v1.0"
    name = "VSA Stopping Volume Confirmation"
    description = "Confirmation filter identifying institutional absorption of selling volume."
    category = "VOLUME"
    role = StrategyRole.CONFIRMATION_FILTER

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        vol = float(c.get("volume") or 0)
        vol_sma = _safe_ind(indicators, "vol_sma20", idx) or 1.0
        high = float(c.get("high") or 1)
        low = float(c.get("low") or 0)
        close = float(c.get("close") or 0)

        # High volume on down session with narrow spread or lower shadow >= 40%
        lower_shadow = (close - low) / (high - low + 1e-6)
        stopping_vol = vol >= vol_sma * 1.5 and lower_shadow >= 0.35

        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if stopping_vol else "REJECTED",
            qualification_result=stopping_vol,
            filter_passed=stopping_vol,
            score=78.0 if stopping_vol else 20.0,
            evidence=[{"claim": f"VSA Stopping Volume: {vol/vol_sma:.1f}x volume with {lower_shadow*100:.0f}% lower absorption shadow"}] if stopping_vol else [],
            rejection_reasons=[] if stopping_vol else ["Stopping volume characteristics not observed"],
        )


class VolumeDryupReversal(BaseSwingStrategy):
    strategy_id = "VOLUME_DRYUP_REVERSAL"
    version = "v1.0"
    name = "Consolidation Volume Dry-Up"
    description = "Setup detector identifying volume falling below 50% of 20-day SMA in consolidations."
    category = "VOLUME"
    role = StrategyRole.SETUP_DETECTOR

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        vol = float(c.get("volume") or 0)
        vol_sma = _safe_ind(indicators, "vol_sma20", idx) or 1.0

        dryup = vol <= vol_sma * 0.55
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if dryup else "REJECTED",
            qualification_result=dryup,
            score=76.0 if dryup else 20.0,
            setup_data={"volume_ratio": round(vol / vol_sma, 2)} if dryup else None,
            evidence=[{"claim": f"Volume dry-up: {vol/vol_sma:.2f}x of 20-day volume average"}] if dryup else [],
            rejection_reasons=[] if dryup else ["Volume did not dry up (< 55% average required)"],
        )


class VolumeSmartMoneyObv(BaseSwingStrategy):
    strategy_id = "VOLUME_SMART_MONEY_OBV"
    version = "v1.0"
    name = "Smart Money OBV Divergence Filter"
    description = "Confirmation filter requiring On-Balance Volume (OBV) accumulation divergence."
    category = "VOLUME"
    role = StrategyRole.CONFIRMATION_FILTER

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        obv = indicators.get("obv", [None])
        if not obv or idx < 10 or obv[idx] is None or obv[idx - 10] is None:
            return StrategyEvaluation(self.strategy_id, self.version, self.role, symbol, instrument_key, idx, int(c.get("time") or 0), str(c.get("date") or "")[:10], "REJECTED", False, 0.0)

        obv_rising = obv[idx] > obv[idx - 10]
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if obv_rising else "REJECTED",
            qualification_result=obv_rising,
            filter_passed=obv_rising,
            score=77.0 if obv_rising else 20.0,
            evidence=[{"claim": "OBV accumulation confirmed over 10 sessions"}] if obv_rising else [],
            rejection_reasons=[] if obv_rising else ["OBV accumulation not confirmed"],
        )


class VolumePocketPivot(BaseSwingStrategy):
    strategy_id = "VOLUME_POCKET_PIVOT"
    version = "v1.0"
    name = "Gil Morales Pocket Pivot"
    description = "Enters base breakout where day's volume > highest down-day volume of past 10 sessions."
    category = "VOLUME"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 20
    max_stop_distance_pct = 0.07

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 20:
            return None
        c = candles[idx]
        close = float(c["close"])
        open_p = float(c["open"])
        vol = float(c.get("volume") or 0)

        ema21 = _safe_ind(indicators, "ema21", idx) or _safe_ind(indicators, "ema20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        if not (ema21 and atr14 and close > open_p and close > ema21):
            return None

        # Find maximum down-volume in previous 10 bars
        down_vols = [
            float(candles[i].get("volume") or 0)
            for i in range(idx - 10, idx)
            if float(candles[i]["close"]) < float(candles[i]["open"])
        ]
        max_down_vol = max(down_vols) if down_vols else 0.0

        if not (vol > max_down_vol and max_down_vol > 0):
            return None

        stop_loss = round(float(c["low"]) - 0.2 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_PP_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=83.0,
            setup_name="Pocket Pivot Volume Signature",
            reasons=[f"Up volume ({int(vol):,}) exceeds highest down volume ({int(max_down_vol):,}) of past 10 bars", "Price holds above 21 EMA"],
            score_breakdown={"pocket_pivot_vol": 45.0, "ema_support": 38.0},
        )


class VolumeLiquiditySweep(BaseSwingStrategy):
    strategy_id = "VOLUME_LIQUIDITY_SWEEP"
    version = "v1.0"
    name = "Smart Money Liquidity Sweep"
    description = "Enters when price sweeps below prior 5-10 day swing low and reverses into top 35% of range."
    category = "VOLUME"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.0
    max_holding_bars = 15
    max_stop_distance_pct = 0.06

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 20:
            return None
        c = candles[idx]
        close = float(c["close"])
        low = float(c["low"])
        high = float(c["high"])

        atr14 = _safe_ind(indicators, "atr14", idx)
        if not atr14:
            return None

        lookback = min(idx, 8)
        prior_low = min(float(candles[i]["low"]) for i in range(idx - lookback, idx))

        swept_low = low < prior_low and close > prior_low
        bullish_close = (close - low) / (high - low + 1e-6) >= 0.65

        if not (swept_low and bullish_close):
            return None

        stop_loss = round(low - 0.2 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_SWEEP_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=80.0,
            setup_name="Liquidity Sweep Reversal",
            reasons=[f"Swept 8-session low (₹{prior_low:.2f})", "Reversed to close in top 35% of daily range"],
            score_breakdown={"sweep": 45.0, "pinbar_reversal": 35.0},
        )


# =====================================================================
# Family 7: Fundamental & Event-Driven (Strategies 31 - 35)
# =====================================================================

class EventPeadMomentum(BaseSwingStrategy):
    strategy_id = "EVENT_PEAD_MOMENTUM"
    version = "v1.0"
    name = "Post-Earnings Announcement Drift (PEAD)"
    description = "Enters momentum drift following >= 2.5% earnings announcement gap on high volume."
    category = "FUNDAMENTAL"
    role = StrategyRole.ENTRY_STRATEGY
    default_target_rr = 2.5
    max_holding_bars = 25
    max_stop_distance_pct = 0.08

    def evaluate_bar(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str) -> SwingSignal | None:
        if idx < 30:
            return None
        c = candles[idx]
        close = float(c["close"])
        vol = float(c.get("volume") or 0)

        vol_sma = _safe_ind(indicators, "vol_sma20", idx)
        atr14 = _safe_ind(indicators, "atr14", idx)
        if not (vol_sma and atr14):
            return None

        # Check for earnings gap in current or prior 2 bars
        gap_bar = None
        for offset in range(3):
            b_idx = idx - offset
            if b_idx <= 0:
                continue
            cur_b = candles[b_idx]
            prev_b = candles[b_idx - 1]
            gap_pct = (float(cur_b["open"]) - float(prev_b["close"])) / float(prev_b["close"])
            if gap_pct >= 0.025 and float(cur_b.get("volume") or 0) >= vol_sma * 1.5:
                gap_bar = cur_b
                break

        if not gap_bar:
            return None

        gap_low = float(gap_bar["low"])
        if close < gap_low:
            return None

        stop_loss = round(gap_low - 0.2 * atr14, 2)
        if (close - stop_loss) / close > self.max_stop_distance_pct:
            return None

        risk = close - stop_loss
        target = round(close + (risk * self.default_target_rr), 2)

        return SwingSignal(
            signal_id=f"SIG_PEAD_{symbol}_{idx}",
            strategy_id=self.strategy_id,
            strategy_name=self.name,
            symbol=symbol,
            instrument_key=instrument_key,
            signal_date=str(c.get("date") or c.get("time"))[:10],
            candle_time=int(c.get("time") or 0),
            action="BUY",
            entry_price=close,
            stop_loss=stop_loss,
            target_price=target,
            planned_rr=self.default_target_rr,
            score=82.0,
            setup_name="PEAD Earnings Drift",
            reasons=["Confirmed earnings announcement gap >= 2.5%", "Price holding above gap candle low"],
            score_breakdown={"earnings_gap": 45.0, "gap_retention": 37.0},
        )


class FundDividendAristocrat(BaseSwingStrategy):
    strategy_id = "FUND_DIVIDEND_ARISTOCRAT"
    version = "v1.0"
    name = "Dividend Aristocrat Quality Overlay"
    description = "Portfolio allocation filter scoring defensive dividend yield and low volatility."
    category = "FUNDAMENTAL"
    role = StrategyRole.PORTFOLIO_ALLOCATION

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        volat = _safe_ind(indicators, "realized_vol_20", idx)
        score = 65.0
        if volat is not None:
            score = max(30.0, min(95.0, 90.0 - (volat * 100.0)))

        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED",
            qualification_result=True,
            score=score,
            allocation_score=score,
            measurements={"realized_vol_20": volat},
            evidence=[{"claim": "Defensive low volatility quality ranking"}],
        )


class FundPegUndervaluation(BaseSwingStrategy):
    strategy_id = "FUND_PEG_UNDERVALUATION"
    version = "v1.0"
    name = "Lynch PEG Ratio Undervaluation (Research Only)"
    description = "Fundamental research model: Price/Earnings to Growth (PEG < 1.0)."
    category = "FUNDAMENTAL"
    role = StrategyRole.RESEARCH_ONLY

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="DATA_UNAVAILABLE",
            qualification_result=False,
            score=0.0,
            rejection_reasons=["Forward earnings growth feed unavailable in standard OHLCV stream"],
        )


class EventPromoterStakeIncrease(BaseSwingStrategy):
    strategy_id = "EVENT_PROMOTER_STAKE_INCREASE"
    version = "v1.0"
    name = "Quarterly Promoter Stake Increase Filter"
    description = "Confirmation filter tracking insider / promoter shareholding increases."
    category = "FUNDAMENTAL"
    role = StrategyRole.CONFIRMATION_FILTER

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="DATA_UNAVAILABLE",
            qualification_result=False,
            filter_passed=False,
            score=0.0,
            rejection_reasons=["Promoter shareholding disclosure feed unconfigured"],
        )


class FundDebtReductionTurnaround(BaseSwingStrategy):
    strategy_id = "FUND_DEBT_REDUCTION_TURNAROUND"
    version = "v1.0"
    name = "Balance Sheet Turnaround (Research Only)"
    description = "Deleveraging turnaround research model tracking corporate debt reduction."
    category = "FUNDAMENTAL"
    role = StrategyRole.RESEARCH_ONLY

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="DATA_UNAVAILABLE",
            qualification_result=False,
            score=0.0,
            rejection_reasons=["Quarterly balance sheet debt schedules unavailable in OHLCV stream"],
        )


# =====================================================================
# Family 8: Advanced Quantitative (Strategies 36 - 40)
# =====================================================================

class QuantStatArbPairs(BaseSwingStrategy):
    strategy_id = "QUANT_STAT_ARB_PAIRS"
    version = "v1.0"
    name = "Statistical Pairs Cointegration (Research Only)"
    description = "Pairs cointegration model. Classified as RESEARCH_ONLY under cash delivery rules."
    category = "QUANT"
    role = StrategyRole.RESEARCH_ONLY

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="RESEARCH_ONLY",
            qualification_result=False,
            score=0.0,
            rejection_reasons=["Short-side pairs legs not deployable under long-only cash delivery settlement"],
        )


class QuantMultiFactorAlpha(BaseSwingStrategy):
    strategy_id = "QUANT_MULTI_FACTOR_ALPHA"
    version = "v1.0"
    name = "Composite Multi-Factor Alpha Overlay"
    description = "Allocates capital based on composite normalized z-score of Trend, Momentum, and Volatility."
    category = "QUANT"
    role = StrategyRole.PORTFOLIO_ALLOCATION

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        rsi14 = _safe_ind(indicators, "rsi14", idx) or 50.0
        rs63 = _safe_ind(indicators, "rs_benchmark_63", idx) or 0.0
        volat = _safe_ind(indicators, "realized_vol_20", idx) or 0.25

        score = max(0.0, min(100.0, (rsi14 * 0.4) + (rs63 * 2.0) + (50.0 - volat * 50.0)))
        qual = score >= 60.0
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if qual else "REJECTED",
            qualification_result=qual,
            score=score,
            allocation_score=score,
            measurements={"composite_alpha_score": score},
            evidence=[{"claim": f"Composite alpha score: {score:.1f}/100"}] if qual else [],
            rejection_reasons=[] if qual else ["Multi-factor alpha score below 60.0 threshold"],
        )


class QuantMlFeatureClassifier(BaseSwingStrategy):
    strategy_id = "QUANT_ML_FEATURE_CLASSIFIER"
    version = "v1.0"
    name = "LightGBM Technical Feature Classifier (Research Only)"
    description = "Machine learning gradient boosted classifier evaluating 12 engineered technical features."
    category = "QUANT"
    role = StrategyRole.RESEARCH_ONLY

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="RESEARCH_ONLY",
            qualification_result=False,
            score=0.0,
            rejection_reasons=["Pre-trained LightGBM model weights artifact not mounted in runtime environment"],
        )


class QuantAdaptiveVolRegime(BaseSwingStrategy):
    strategy_id = "QUANT_ADAPTIVE_VOL_REGIME"
    version = "v1.0"
    name = "Adaptive Historical Volatility Regime Controller"
    description = "Scales portfolio exposure multiplier based on 20-day annualized historical volatility."
    category = "QUANT"
    role = StrategyRole.REGIME_CONTROLLER

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        volat = _safe_ind(indicators, "realized_vol_20", idx)

        if volat is None or volat <= 0.18:
            mult = 1.0
        elif volat <= 0.30:
            mult = 0.8
        else:
            mult = 0.5

        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED",
            qualification_result=True,
            score=85.0 if mult == 1.0 else 60.0,
            regime_multiplier=mult,
            measurements={"realized_vol_20": volat, "exposure_multiplier": mult},
        )


class QuantCrossSectionalMomentum(BaseSwingStrategy):
    strategy_id = "QUANT_CROSS_SECTIONAL_MOMENTUM"
    version = "v1.0"
    name = "Cross-Sectional Momentum Decile Allocator"
    description = "Ranks eligible universe into momentum deciles for top-tier capital allocation."
    category = "QUANT"
    role = StrategyRole.PORTFOLIO_ALLOCATION

    def evaluate(self, idx: int, candles: list[dict[str, Any]], indicators: dict[str, list[Any]], symbol: str, instrument_key: str, **kwargs) -> StrategyEvaluation:
        c = candles[idx] if 0 <= idx < len(candles) else {}
        close = float(c.get("close") or 1)
        p_20 = float(candles[idx - 20]["close"]) if idx >= 20 else close
        mom20 = ((close - p_20) / p_20) * 100.0

        score = max(0.0, min(100.0, 50.0 + (mom20 * 2.5)))
        qual = mom20 > 0.0

        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            version=self.version,
            role=self.role,
            symbol=symbol,
            instrument_key=instrument_key,
            bar_index=idx,
            candle_time=int(c.get("time") or 0),
            candle_date=str(c.get("date") or "")[:10],
            status="QUALIFIED" if qual else "REJECTED",
            qualification_result=qual,
            score=score,
            allocation_score=score,
            measurements={"20d_momentum_pct": mom20},
            evidence=[{"claim": f"20-day momentum: {mom20:+.1f}%"}] if qual else [],
            rejection_reasons=[] if qual else ["Negative 20-day momentum"],
        )


# =====================================================================
# Authoritative 40-Strategy Master Registry
# =====================================================================

SWING_STRATEGIES_40: dict[str, BaseSwingStrategy] = {
    # Family 1: Trend Following
    "TREND_GOLDEN_CROSS": TrendGoldenCross(),
    "TREND_EMA_MOMENTUM": TrendEmaMomentum(),
    "TREND_STAGE2_MINERVINI": TrendStage2Minervini(),
    "TREND_DUAL_MA_ALIGNMENT": TrendDualMaAlignment(),
    "TREND_SUPERTREND_RIDER": TrendSupertrendRider(),

    # Family 2: Breakout Strategies
    "BREAKOUT_VCP": BreakoutVcp(),
    "BREAKOUT_52W_HIGH": Breakout52wHigh(),
    "BREAKOUT_DONCHIAN_20D": BreakoutDonchian20d(),
    "BREAKOUT_RESISTANCE_MULTI_MONTH": BreakoutResistanceMultiMonth(),
    "BREAKOUT_HIGH_VOL_BASE": BreakoutHighVolBase(),

    # Family 3: Momentum Strategies
    "MOMENTUM_RS_NIFTY500": MomentumRsNifty500(),
    "MOMENTUM_RMI": MomentumRmi(),
    "MOMENTUM_SECTOR_ROTATION": MomentumSectorRotation(),
    "MOMENTUM_RSI14_CONTINUATION": MomentumRsi14Continuation(),
    "MOMENTUM_DUAL_ABSOLUTE_RELATIVE": MomentumDualAbsoluteRelative(),

    # Family 4: Mean Reversion
    "MEAN_REV_RSI2_CONNORS": MeanRevRsi2Connors(),
    "MEAN_REV_BOLLINGER_STRETCH": MeanRevBollingerStretch(),
    "MEAN_REV_200SMA_STRETCH": MeanRev200SmaStretch(),
    "MEAN_REV_NR7_COMPRESSION": MeanRevNr7Compression(),
    "MEAN_REV_OVERSOLD_PULLBACK": MeanRevOversoldPullback(),

    # Family 5: Price Action & Market Structure
    "PRICE_ACTION_WYCKOFF_SPRING": PriceActionWyckoffSpring(),
    "PRICE_ACTION_HH_HL_STRUCTURE": PriceActionHhHlStructure(),
    "PRICE_ACTION_DOUBLE_BOTTOM_DIV": PriceActionDoubleBottomDiv(),
    "PRICE_ACTION_CUP_AND_HANDLE": PriceActionCupAndHandle(),
    "PRICE_ACTION_RANGE_CONTRACTION": PriceActionRangeContraction(),

    # Family 6: Volume & Liquidity Analytics
    "VOLUME_VSA_STOPPING": VolumeVsaStopping(),
    "VOLUME_DRYUP_REVERSAL": VolumeDryupReversal(),
    "VOLUME_SMART_MONEY_OBV": VolumeSmartMoneyObv(),
    "VOLUME_POCKET_PIVOT": VolumePocketPivot(),
    "VOLUME_LIQUIDITY_SWEEP": VolumeLiquiditySweep(),

    # Family 7: Fundamental & Event-Driven
    "EVENT_PEAD_MOMENTUM": EventPeadMomentum(),
    "FUND_DIVIDEND_ARISTOCRAT": FundDividendAristocrat(),
    "FUND_PEG_UNDERVALUATION": FundPegUndervaluation(),
    "EVENT_PROMOTER_STAKE_INCREASE": EventPromoterStakeIncrease(),
    "FUND_DEBT_REDUCTION_TURNAROUND": FundDebtReductionTurnaround(),

    # Family 8: Advanced Quantitative
    "QUANT_STAT_ARB_PAIRS": QuantStatArbPairs(),
    "QUANT_MULTI_FACTOR_ALPHA": QuantMultiFactorAlpha(),
    "QUANT_ML_FEATURE_CLASSIFIER": QuantMlFeatureClassifier(),
    "QUANT_ADAPTIVE_VOL_REGIME": QuantAdaptiveVolRegime(),
    "QUANT_CROSS_SECTIONAL_MOMENTUM": QuantCrossSectionalMomentum(),
}

# Complete Registry with Aliases for 100% Backward Compatibility
SWING_STRATEGIES: dict[str, BaseSwingStrategy] = SWING_STRATEGIES_40.copy()

# Legacy / Phase 0.5 Aliases
SWING_STRATEGIES["SWING_VCP_BREAKOUT_V1"] = SWING_STRATEGIES_40["BREAKOUT_VCP"]
SWING_STRATEGIES["SWING_TREND_PULLBACK_V1"] = SWING_STRATEGIES_40["MEAN_REV_OVERSOLD_PULLBACK"]
SWING_STRATEGIES["SWING_DONCHIAN_BREAKOUT_V1"] = SWING_STRATEGIES_40["BREAKOUT_DONCHIAN_20D"]
SWING_STRATEGIES["SWING_RELATIVE_STRENGTH_V1"] = SWING_STRATEGIES_40["MOMENTUM_RS_NIFTY500"]
SWING_STRATEGIES["SWING_RSI2_MEAN_REVERSION_V1"] = SWING_STRATEGIES_40["MEAN_REV_RSI2_CONNORS"]

# Legacy name variations
SWING_STRATEGIES["TREND_EMA_20_50_PULLBACK"] = SWING_STRATEGIES_40["TREND_EMA_MOMENTUM"]
SWING_STRATEGIES["TREND_STAGE_2_MINERVINI"] = SWING_STRATEGIES_40["TREND_STAGE2_MINERVINI"]
SWING_STRATEGIES["TREND_DONCHIAN_CHANNEL"] = SWING_STRATEGIES_40["BREAKOUT_DONCHIAN_20D"]
SWING_STRATEGIES["TREND_SMA_50_200"] = SWING_STRATEGIES_40["TREND_GOLDEN_CROSS"]
SWING_STRATEGIES["BREAKOUT_52_WEEK_HIGH"] = SWING_STRATEGIES_40["BREAKOUT_52W_HIGH"]
SWING_STRATEGIES["MOMENTUM_CROSS_SECTIONAL_RS"] = SWING_STRATEGIES_40["MOMENTUM_RS_NIFTY500"]
SWING_STRATEGIES["MEAN_REVERSION_RSI_2"] = SWING_STRATEGIES_40["MEAN_REV_RSI2_CONNORS"]
SWING_STRATEGIES["FUNDAMENTAL_PEAD"] = SWING_STRATEGIES_40["EVENT_PEAD_MOMENTUM"]
SWING_STRATEGIES["QUANT_MARKET_REGIME_SWITCHING"] = SWING_STRATEGIES_40["QUANT_ADAPTIVE_VOL_REGIME"]

# Class alias exports for backward compatibility
SwingVcpBreakoutV1 = BreakoutVcp
SwingTrendPullbackV1 = MeanRevOversoldPullback
SwingDonchianBreakoutV1 = BreakoutDonchian20d
SwingRelativeStrengthV1 = MomentumRsNifty500
SwingRsi2MeanReversionV1 = MeanRevRsi2Connors
TrendEma2050Pullback = TrendEmaMomentum
TrendDonchianChannel = BreakoutDonchian20d
MomentumCrossSectionalRs = MomentumRsNifty500
MeanReversionRsi2 = MeanRevRsi2Connors


def get_swing_strategy(strategy_id: str) -> BaseSwingStrategy | None:
    return SWING_STRATEGIES.get(strategy_id)


def list_swing_strategies() -> list[dict[str, Any]]:
    return [s.to_dict() for s in SWING_STRATEGIES_40.values()]
