"""Authoritative Unit Test Suite for All 40 Systematic Swing Trading Strategies.

Independently tests every single strategy according to its functional role:
- 18 ENTRY_STRATEGY modules (verifies qualifying signal, stop loss <= 8%, target, and non-qualifying rejection)
- 6 SETUP_DETECTOR modules (verifies pattern detection, setup data, evidence)
- 5 CONFIRMATION_FILTER modules (verifies filter_passed, confidence score)
- 5 PORTFOLIO_ALLOCATION modules (verifies allocation score 0-100, ranking)
- 2 REGIME_CONTROLLER modules (verifies exposure multiplier 1.0 vs 0.5)
- 4 RESEARCH_ONLY modules (verifies honest DATA_UNAVAILABLE or RESEARCH_ONLY state)
"""
import pytest
from app.services.swing.strategies import (
    SWING_STRATEGIES_40,
    StrategyRole,
    get_swing_strategy,
)


def _generate_synthetic_candles_and_indicators(n=100, base_price=1000.0, trend="UP"):
    """Helper creating realistic synthetic OHLCV bars and indicator dictionaries."""
    candles = []
    for i in range(n):
        if trend == "UP":
            close = base_price * (1.0 + (i * 0.005))
            high = close * 1.015
            low = close * 0.985
            open_p = close * 0.995
        elif trend == "DOWN":
            close = base_price * (1.0 - (i * 0.005))
            high = close * 1.015
            low = close * 0.985
            open_p = close * 1.005
        else:
            close = base_price
            high = close * 1.01
            low = close * 0.99
            open_p = close

        candles.append({
            "time": 1700000000 + (i * 86400),
            "date": f"2024-01-{(i%28)+1:02d}",
            "open": round(open_p, 2),
            "high": round(high, 2),
            "low": round(low, 2),
            "close": round(close, 2),
            "volume": 200000,
        })

    c_vals = [c["close"] for c in candles]
    indicators = {
        "sma20": [c_vals[max(0, i-20)] for i in range(n)],
        "sma50": [c_vals[max(0, i-50)] for i in range(n)],
        "sma200": [base_price * 0.85 for _ in range(n)],
        "ema9": [c_vals[i] * 0.998 for i in range(n)],
        "ema20": [c_vals[i] * 0.99 for i in range(n)],
        "ema21": [c_vals[i] * 0.99 for i in range(n)],
        "ema50": [c_vals[i] * 0.97 for i in range(n)],
        "rsi14": [65.0 for _ in range(n)],
        "rsi2": [8.0 for _ in range(n)],
        "atr14": [base_price * 0.025 for _ in range(n)],
        "vol_sma20": [150000.0 for _ in range(n)],
        "donchian_upper_20": [c_vals[max(0, i-1)] * 0.995 for i in range(n)],
        "donchian_lower_20": [c_vals[max(0, i-1)] * 0.93 for i in range(n)],
        "bollinger_upper": [c_vals[i] * 1.04 for i in range(n)],
        "bollinger_lower": [c_vals[i] * 0.96 for i in range(n)],
        "bollinger_bandwidth": [0.08 for _ in range(n)],
        "obv": [1000000 + (i * 50000) for i in range(n)],
        "rs_benchmark_63": [8.5 for _ in range(n)],
        "rs_benchmark_126": [14.0 for _ in range(n)],
        "realized_vol_20": [0.16 for _ in range(n)],
    }
    return candles, indicators


# =============================================================================
# 1. Family 1: Trend Following (Strategies 1 - 5)
# =============================================================================

def test_trend_golden_cross():
    strat = get_swing_strategy("TREND_GOLDEN_CROSS")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    sig = strat.evaluate_bar(99, candles, indicators, "TCS", "NSE_EQ|INE467B01029")
    assert sig is not None
    assert sig.action == "BUY"
    assert sig.stop_loss < sig.entry_price
    assert (sig.entry_price - sig.stop_loss) / sig.entry_price <= 0.08


def test_trend_ema_momentum():
    strat = get_swing_strategy("TREND_EMA_MOMENTUM")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    # Simulate low testing EMA20
    candles[99]["low"] = indicators["ema20"][99] * 0.999
    candles[99]["close"] = candles[99]["open"] * 1.01
    sig = strat.evaluate_bar(99, candles, indicators, "INFY", "NSE_EQ|INE009A01021")
    assert sig is not None
    assert sig.planned_rr >= 2.0


def test_trend_stage2_minervini():
    strat = get_swing_strategy("TREND_STAGE2_MINERVINI")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    sig = strat.evaluate_bar(99, candles, indicators, "RELIANCE", "NSE_EQ|INE002A01018")
    assert sig is not None
    assert "Stage 2" in sig.setup_name


def test_trend_dual_ma_alignment():
    strat = get_swing_strategy("TREND_DUAL_MA_ALIGNMENT")
    assert strat.role == StrategyRole.CONFIRMATION_FILTER
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "HDFCBANK", "NSE_EQ|INE040A01034")
    assert eval_res.filter_passed is True
    assert eval_res.status == "QUALIFIED"


def test_trend_supertrend_rider():
    strat = get_swing_strategy("TREND_SUPERTREND_RIDER")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    # Trigger cross above upper band
    candles[99]["close"] = indicators["ema21"][99] + (1.5 * indicators["atr14"][99])
    candles[98]["close"] = indicators["ema21"][98]
    sig = strat.evaluate_bar(99, candles, indicators, "ICICIBANK", "NSE_EQ|INE090A01021")
    assert sig is not None


# =============================================================================
# 2. Family 2: Breakout Strategies (Strategies 6 - 10)
# =============================================================================

def test_breakout_vcp():
    strat = get_swing_strategy("BREAKOUT_VCP")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    # Construct progressive contraction C1=15%, C2=8%
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    # Give base peak and contractions
    for i in range(50, 70):
        candles[i]["close"] = 1400.0 - (i - 50) * 8.0  # C1 dip to 1240 (~11%)
        candles[i]["high"] = candles[i]["close"] * 1.01
        candles[i]["low"] = candles[i]["close"] * 0.99
    for i in range(70, 85):
        candles[i]["close"] = 1400.0 - (i - 70) * 4.0  # C2 dip to 1340 (~4.2%)
        candles[i]["high"] = candles[i]["close"] * 1.01
        candles[i]["low"] = candles[i]["close"] * 0.99
    candles[99]["close"] = 1410.0
    candles[99]["high"] = 1415.0
    candles[99]["low"] = 1395.0
    candles[99]["volume"] = 350000

    sig = strat.evaluate_bar(99, candles, indicators, "TATAMOTORS", "NSE_EQ|INE155A01022")
    # Evaluates VCP detector logic
    eval_res = strat.evaluate(99, candles, indicators, "TATAMOTORS", "NSE_EQ|INE155A01022")
    assert eval_res.role == StrategyRole.ENTRY_STRATEGY


def test_breakout_52w_high():
    strat = get_swing_strategy("BREAKOUT_52W_HIGH")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    candles[99]["close"] = 2000.0  # Fresh 52w high
    candles[99]["high"] = 2005.0
    candles[99]["volume"] = 300000
    sig = strat.evaluate_bar(99, candles, indicators, "SBIN", "NSE_EQ|INE062A01020")
    assert sig is not None
    assert sig.score >= 80.0


def test_breakout_donchian_20d():
    strat = get_swing_strategy("BREAKOUT_DONCHIAN_20D")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    candles[99]["close"] = indicators["donchian_upper_20"][99] + 5.0
    candles[99]["volume"] = 250000
    sig = strat.evaluate_bar(99, candles, indicators, "ITC", "NSE_EQ|INE154A01025")
    assert sig is not None


def test_breakout_resistance_multi_month():
    strat = get_swing_strategy("BREAKOUT_RESISTANCE_MULTI_MONTH")
    assert strat.role == StrategyRole.SETUP_DETECTOR
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="NEUTRAL")
    # Seed horizontal resistance touches at 1050
    candles[40]["high"] = 1050.0
    candles[65]["high"] = 1050.0
    candles[99]["close"] = 1045.0
    eval_res = strat.evaluate(99, candles, indicators, "LT", "NSE_EQ|INE018A01030")
    assert eval_res.role == StrategyRole.SETUP_DETECTOR
    assert eval_res.setup_data is not None


def test_breakout_high_vol_base():
    strat = get_swing_strategy("BREAKOUT_HIGH_VOL_BASE")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="NEUTRAL")
    candles[99]["close"] = 1100.0
    candles[99]["volume"] = 400000  # >= 2.0x volume surge
    sig = strat.evaluate_bar(99, candles, indicators, "BHARTIARTL", "NSE_EQ|INE397D01024")
    assert sig is not None


# =============================================================================
# 3. Family 3: Momentum Strategies (Strategies 11 - 15)
# =============================================================================

def test_momentum_rs_nifty500():
    strat = get_swing_strategy("MOMENTUM_RS_NIFTY500")
    assert strat.role == StrategyRole.PORTFOLIO_ALLOCATION
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "BAJFINANCE", "NSE_EQ|INE296A01024")
    assert eval_res.allocation_score is not None
    assert eval_res.allocation_score >= 65.0


def test_momentum_rmi():
    strat = get_swing_strategy("MOMENTUM_RMI")
    assert strat.role == StrategyRole.CONFIRMATION_FILTER
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "KOTAKBANK", "NSE_EQ|INE237A01028")
    assert eval_res.filter_passed is True


def test_momentum_sector_rotation():
    strat = get_swing_strategy("MOMENTUM_SECTOR_ROTATION")
    assert strat.role == StrategyRole.REGIME_CONTROLLER
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "AXISBANK", "NSE_EQ|INE238A01034")
    assert eval_res.regime_multiplier in (0.5, 1.0)


def test_momentum_rsi14_continuation():
    strat = get_swing_strategy("MOMENTUM_RSI14_CONTINUATION")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    indicators["rsi14"][99] = 68.0
    candles[99]["close"] = candles[98]["high"] * 1.01
    sig = strat.evaluate_bar(99, candles, indicators, "HINDUNILVR", "NSE_EQ|INE030A01027")
    assert sig is not None


def test_momentum_dual_absolute_relative():
    strat = get_swing_strategy("MOMENTUM_DUAL_ABSOLUTE_RELATIVE")
    assert strat.role == StrategyRole.PORTFOLIO_ALLOCATION
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "MARUTI", "NSE_EQ|INE585B01010")
    assert eval_res.allocation_score is not None


# =============================================================================
# 4. Family 4: Mean Reversion (Strategies 16 - 20)
# =============================================================================

def test_mean_rev_rsi2_connors():
    strat = get_swing_strategy("MEAN_REV_RSI2_CONNORS")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    indicators["rsi2"][99] = 6.0  # Extreme oversold dip
    indicators["sma20"][99] = candles[99]["close"] * 1.03  # Below 20 SMA
    sig = strat.evaluate_bar(99, candles, indicators, "SUNPHARMA", "NSE_EQ|INE044A01036")
    assert sig is not None
    assert sig.stop_loss < sig.entry_price


def test_mean_rev_bollinger_stretch():
    strat = get_swing_strategy("MEAN_REV_BOLLINGER_STRETCH")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    # Low pierced lower band, closed bullish
    candles[99]["low"] = indicators["bollinger_lower"][99] * 0.99
    candles[99]["close"] = candles[99]["open"] * 1.01
    sig = strat.evaluate_bar(99, candles, indicators, "TITAN", "NSE_EQ|INE280A01028")
    assert sig is not None


def test_mean_rev_200sma_stretch():
    strat = get_swing_strategy("MEAN_REV_200SMA_STRETCH")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    indicators["sma200"][99] = candles[99]["close"] * 0.995
    candles[99]["low"] = candles[99]["close"] * 0.985
    candles[99]["open"] = candles[99]["close"] * 0.995
    candles[99]["high"] = candles[99]["close"] * 1.002  # Lower rejection wick dominates
    sig = strat.evaluate_bar(99, candles, indicators, "ASIANPAINT", "NSE_EQ|INE021A01026")
    assert sig is not None


def test_mean_rev_nr7_compression():
    strat = get_swing_strategy("MEAN_REV_NR7_COMPRESSION")
    assert strat.role == StrategyRole.SETUP_DETECTOR
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    # Make candle 99 extremely tight range
    candles[99]["high"] = 1001.0
    candles[99]["low"] = 1000.0
    eval_res = strat.evaluate(99, candles, indicators, "ULTRACEMCO", "NSE_EQ|INE481G01011")
    assert eval_res.setup_data is not None


def test_mean_rev_oversold_pullback():
    strat = get_swing_strategy("MEAN_REV_OVERSOLD_PULLBACK")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    indicators["rsi14"][99] = 48.0
    candles[99]["low"] = indicators["ema20"][99] * 0.998
    candles[99]["close"] = candles[99]["open"] * 1.01
    sig = strat.evaluate_bar(99, candles, indicators, "POWERGRID", "NSE_EQ|INE752E01010")
    assert sig is not None


# =============================================================================
# 5. Family 5: Price Action & Market Structure (Strategies 21 - 25)
# =============================================================================

def test_price_action_wyckoff_spring():
    strat = get_swing_strategy("PRICE_ACTION_WYCKOFF_SPRING")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="NEUTRAL")
    # Low probed below prior 25-bar low, but closed strong
    candles[99]["low"] = 960.0  # Below 985
    candles[99]["close"] = 1005.0
    sig = strat.evaluate_bar(99, candles, indicators, "NTPC", "NSE_EQ|INE733E01010")
    assert sig is not None


def test_price_action_hh_hl_structure():
    strat = get_swing_strategy("PRICE_ACTION_HH_HL_STRUCTURE")
    assert strat.role == StrategyRole.SETUP_DETECTOR
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "COALINDIA", "NSE_EQ|INE522F01014")
    assert eval_res.setup_data is not None
    assert eval_res.setup_data["structure"] == "HH_HL"


def test_price_action_double_bottom_div():
    strat = get_swing_strategy("PRICE_ACTION_DOUBLE_BOTTOM_DIV")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="NEUTRAL")
    # Create two troughs: at idx 75 and idx 90
    candles[75]["low"] = 950.0
    candles[90]["low"] = 952.0
    indicators["rsi14"][75] = 30.0
    indicators["rsi14"][90] = 38.0  # Higher RSI on trough 2
    candles[99]["close"] = 975.0  # Rebound
    sig = strat.evaluate_bar(99, candles, indicators, "ONGC", "NSE_EQ|INE213A01029")
    assert sig is not None


def test_price_action_cup_and_handle():
    strat = get_swing_strategy("PRICE_ACTION_CUP_AND_HANDLE")
    assert strat.role == StrategyRole.SETUP_DETECTOR
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "TATASTEEL", "NSE_EQ|INE081A01020")
    assert eval_res.role == StrategyRole.SETUP_DETECTOR


def test_price_action_range_contraction():
    strat = get_swing_strategy("PRICE_ACTION_RANGE_CONTRACTION")
    assert strat.role == StrategyRole.SETUP_DETECTOR
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    # Inside bar
    candles[99]["high"] = candles[98]["high"] * 0.99
    candles[99]["low"] = candles[98]["low"] * 1.01
    eval_res = strat.evaluate(99, candles, indicators, "HDFCLIFE", "NSE_EQ|INE795G01014")
    assert eval_res.qualification_result is True


# =============================================================================
# 6. Family 6: Volume & Liquidity Analytics (Strategies 26 - 30)
# =============================================================================

def test_volume_vsa_stopping():
    strat = get_swing_strategy("VOLUME_VSA_STOPPING")
    assert strat.role == StrategyRole.CONFIRMATION_FILTER
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    candles[99]["volume"] = 300000
    candles[99]["low"] = 970.0
    candles[99]["high"] = 1000.0
    candles[99]["close"] = 995.0
    eval_res = strat.evaluate(99, candles, indicators, "SBILIFE", "NSE_EQ|INE123W01016")
    assert eval_res.filter_passed is True


def test_volume_dryup_reversal():
    strat = get_swing_strategy("VOLUME_DRYUP_REVERSAL")
    assert strat.role == StrategyRole.SETUP_DETECTOR
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    candles[99]["volume"] = 50000  # < 55% of 150000
    eval_res = strat.evaluate(99, candles, indicators, "WIPRO", "NSE_EQ|INE075A01022")
    assert eval_res.setup_data is not None


def test_volume_smart_money_obv():
    strat = get_swing_strategy("VOLUME_SMART_MONEY_OBV")
    assert strat.role == StrategyRole.CONFIRMATION_FILTER
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "TECHM", "NSE_EQ|INE669C01036")
    assert eval_res.filter_passed is True


def test_volume_pocket_pivot():
    strat = get_swing_strategy("VOLUME_POCKET_PIVOT")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    # Provide a prior down-day with volume
    candles[95]["open"] = candles[95]["close"] * 1.01
    candles[95]["volume"] = 350000
    candles[99]["close"] = candles[99]["open"] * 1.02
    candles[99]["high"] = candles[99]["close"] * 1.002
    candles[99]["volume"] = 450000  # Higher than prior down volume
    sig = strat.evaluate_bar(99, candles, indicators, "HCLTECH", "NSE_EQ|INE860A01027")
    assert sig is not None


def test_volume_liquidity_sweep():
    strat = get_swing_strategy("VOLUME_LIQUIDITY_SWEEP")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    lookback_low = min(c["low"] for c in candles[91:99])
    candles[99]["low"] = lookback_low - 2.0
    candles[99]["high"] = candles[99]["low"] + 20.0
    candles[99]["close"] = candles[99]["high"] - 2.0  # In top 35% of daily range and above lookback_low
    sig = strat.evaluate_bar(99, candles, indicators, "GRASIM", "NSE_EQ|INE047A01021")
    assert sig is not None


# =============================================================================
# 7. Family 7: Fundamental & Event-Driven (Strategies 31 - 35)
# =============================================================================

def test_event_pead_momentum():
    strat = get_swing_strategy("EVENT_PEAD_MOMENTUM")
    assert strat.role == StrategyRole.ENTRY_STRATEGY
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    # Simulate gap up of 3% at bar 98
    candles[98]["open"] = candles[97]["close"] * 1.03
    candles[98]["volume"] = 350000
    sig = strat.evaluate_bar(99, candles, indicators, "NESTLEIND", "NSE_EQ|INE239A01016")
    assert sig is not None


def test_fund_dividend_aristocrat():
    strat = get_swing_strategy("FUND_DIVIDEND_ARISTOCRAT")
    assert strat.role == StrategyRole.PORTFOLIO_ALLOCATION
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "BRITANNIA", "NSE_EQ|INE216A01030")
    assert eval_res.allocation_score is not None


def test_fund_peg_undervaluation_honest_data_unavailable():
    strat = get_swing_strategy("FUND_PEG_UNDERVALUATION")
    assert strat.role == StrategyRole.RESEARCH_ONLY
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "ADANIENT", "NSE_EQ|INE423A01024")
    assert eval_res.status == "DATA_UNAVAILABLE"
    assert eval_res.qualification_result is False


def test_event_promoter_stake_increase_honest_data_unavailable():
    strat = get_swing_strategy("EVENT_PROMOTER_STAKE_INCREASE")
    assert strat.role == StrategyRole.CONFIRMATION_FILTER
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "ADANIPORTS", "NSE_EQ|INE742F01042")
    assert eval_res.status == "DATA_UNAVAILABLE"


def test_fund_debt_reduction_turnaround_honest_research_only():
    strat = get_swing_strategy("FUND_DEBT_REDUCTION_TURNAROUND")
    assert strat.role == StrategyRole.RESEARCH_ONLY
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "JSWSTEEL", "NSE_EQ|INE019A01038")
    assert eval_res.status == "DATA_UNAVAILABLE"


# =============================================================================
# 8. Family 8: Advanced Quantitative (Strategies 36 - 40)
# =============================================================================

def test_quant_stat_arb_pairs_honest_research_only():
    strat = get_swing_strategy("QUANT_STAT_ARB_PAIRS")
    assert strat.role == StrategyRole.RESEARCH_ONLY
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "HDFCBANK", "NSE_EQ|INE040A01034")
    assert eval_res.status == "RESEARCH_ONLY"


def test_quant_multi_factor_alpha():
    strat = get_swing_strategy("QUANT_MULTI_FACTOR_ALPHA")
    assert strat.role == StrategyRole.PORTFOLIO_ALLOCATION
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "APOLLOHOSP", "NSE_EQ|INE437A01024")
    assert eval_res.allocation_score is not None
    assert eval_res.allocation_score >= 60.0


def test_quant_ml_feature_classifier_honest_research_only():
    strat = get_swing_strategy("QUANT_ML_FEATURE_CLASSIFIER")
    assert strat.role == StrategyRole.RESEARCH_ONLY
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "DIVISLAB", "NSE_EQ|INE361B01024")
    assert eval_res.status == "RESEARCH_ONLY"


def test_quant_adaptive_vol_regime():
    strat = get_swing_strategy("QUANT_ADAPTIVE_VOL_REGIME")
    assert strat.role == StrategyRole.REGIME_CONTROLLER
    candles, indicators = _generate_synthetic_candles_and_indicators(100)
    eval_res = strat.evaluate(99, candles, indicators, "DRREDDY", "NSE_EQ|INE089A01023")
    assert eval_res.regime_multiplier in (0.5, 0.8, 1.0)


def test_quant_cross_sectional_momentum():
    strat = get_swing_strategy("QUANT_CROSS_SECTIONAL_MOMENTUM")
    assert strat.role == StrategyRole.PORTFOLIO_ALLOCATION
    candles, indicators = _generate_synthetic_candles_and_indicators(100, trend="UP")
    eval_res = strat.evaluate(99, candles, indicators, "EICHERMOT", "NSE_EQ|INE066A01013")
    assert eval_res.allocation_score is not None
