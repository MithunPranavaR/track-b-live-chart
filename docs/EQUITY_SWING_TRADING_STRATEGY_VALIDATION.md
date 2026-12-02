# Equity Swing Trading — Strategy Validation & Mathematical Rules
**Project**: Market Lab | Systematic Swing Suite  
**Date**: November 9, 2026  

---

## 1. Five Systematic Cash Equity Strategies

### Strategy 1: Authentic Progressive Volatility Contraction Pattern (`SWING_VCP_BREAKOUT_V1`)
- **Philosophy**: Identifies high-conviction momentum breakouts following multi-stage volatility contractions where supply has dried up.
- **Entry Rules (Day T Completed Candle)**:
  1. **Prior Advance**: Stock must have gained at least $12\%$ leading into base creation over the prior 40–50 bars.
  2. **Contraction Structure**: Identifies consolidation peak (base high) and measures progressive contraction depths: $C_1$ (initial contraction) and $C_2$ (secondary contraction).
  3. **Progressive Contraction**: $C_1 > C_2$, with $C_1$ between $5\%$ and $35\%$.
  4. **Volume Dry-Up**: Recent consolidation volume lower than prior base average volume.
  5. **Breakout Confirmation**: Completed bar closes above 20-day Donchian Upper channel on volume $\ge 1.5\times$ 20-day SMA.
  6. **Structural Stop**: Placed strictly below $C_2$ pivot low minus 0.1 ATR. If stop distance $> 8.0\%$, the candidate is rejected.
- **Scoring Weights (0–100)**:
  - Contraction Tightness ($30$ pts)
  - Breakout Volume Expansion ($25$ pts)
  - Volume Dry-Up in Base ($20$ pts)
  - Trend Alignment ($15$ pts)
  - Risk-Reward Efficiency ($10$ pts)

---

### Strategy 2: 20/50 EMA Trend Pullback (`SWING_TREND_PULLBACK_V1`)
- **Philosophy**: Buys orderly pullbacks to institutional moving averages within established Stage-2 uptrends.
- **Entry Rules (Day T Completed Candle)**:
  1. **Trend Architecture**: Close $> \text{SMA200}$, $\text{EMA20} > \text{EMA50} > \text{SMA200}$.
  2. **Pullback Contact**: Low penetrates or tests within $1.0\%$ of EMA20 or EMA50.
  3. **Bullish Reversal**: Candle closes in top $40\%$ of its high-low range with Close $>$ Open and RSI(14) between $40$ and $65$.
  4. **Structural Stop**: Below swing low of the pullback minus $0.25$ ATR. Rejected if stop distance $> 7.0\%$.
- **Scoring Weights (0–100)**:
  - Trend Strength & Moving Average Separation ($30$ pts)
  - Pullback Precision ($25$ pts)
  - Reversal Candle Quality ($25$ pts)
  - Volume Support ($10$ pts)
  - Risk-Reward Ratio ($10$ pts)

---

### Strategy 3: 20/55 Donchian Channel Breakout (`SWING_DONCHIAN_BREAKOUT_V1`)
- **Philosophy**: Dual-horizon Turtle-style trend following adapted for liquid Indian equities.
- **Entry Rules (Day T Completed Candle)**:
  1. **Breakout Signal**: Close $> 20$-day or $55$-day Upper Donchian Channel.
  2. **Trend Filter**: Close $> \text{SMA200}$ and $\text{EMA50} > \text{SMA200}$.
  3. **Volume Surge**: Day T Volume $\ge 1.8\times$ 20-day SMA Volume.
  4. **Structural Stop**: Lower band of Donchian channel or 2.0 ATR below entry. Rejected if stop $> 8.0\%$.
- **Scoring Weights (0–100)**:
  - Breakout Magnitude ($30$ pts)
  - Volume Surge Ratio ($30$ pts)
  - Moving Average Trend Alignment ($25$ pts)
  - Risk-Reward Ratio ($15$ pts)

---

### Strategy 4: Relative Strength Leaders (`SWING_RELATIVE_STRENGTH_V1`)
- **Philosophy**: Outperforming equity leaders displaying structural alpha vs NIFTY 50 benchmark.
- **Entry Rules (Day T Completed Candle)**:
  1. **Excess Return Calculation**:
     $$\text{RS63} = (R_{\text{stock}, 63} - R_{\text{NIFTY}, 63}) \times 100$$
     $$\text{RS126} = (R_{\text{stock}, 126} - R_{\text{NIFTY}, 126}) \times 100$$
  2. **Leadership Threshold**: $\text{RS63} \ge +5.0$ percentage points and $\text{RS126} \ge +8.0$ percentage points.
  3. **Trend & Pivot**: Close $> \text{SMA200}$ and Close breaks above 20-day High on volume $> 1.3\times$ SMA20.
  4. **Structural Stop**: Placed at 10-day Low. Rejected if stop distance $> 7.5\%$.
- **Scoring Weights (0–100)**:
  - Relative Strength Alpha Magnitude ($35$ pts)
  - Alpha Consistency Across 63d and 126d ($25$ pts)
  - Benchmark Outperformance Quality ($25$ pts)
  - Volume Confirmation ($15$ pts)

---

### Strategy 5: 2-Period RSI Mean Reversion (`SWING_RSI2_MEAN_REVERSION_V1`)
- **Philosophy**: Captures temporary oversold pullbacks in strongly trending equities.
- **Entry Rules (Day T Completed Candle)**:
  1. **Major Trend Filter**: Close $> \text{SMA200}$ (ensures pullback is counter-trend within secular bull market).
  2. **Extreme Oversold**: 2-period RSI $\le 10.0$.
  3. **Bollinger Band Price Penetration**: Day Low $\le \text{BB}_{\text{lower}} \times 1.005$ (actual lower boundary touch, not bandwidth).
  4. **Structural Stop**: Placed 1.5 ATR below entry. Rejected if stop distance $> 6.0\%$.
  5. **Dynamic Exits**: Exits immediately when 2-period RSI $\ge 70.0$, or target hit ($1.5\text{R}$), or max $10$ bars held.
- **Scoring Weights (0–100)**:
  - 2-Period RSI Oversold Extremity ($35$ pts)
  - Lower Bollinger Band Penetration ($25$ pts)
  - 200 SMA Uptrend Quality ($25$ pts)
  - Risk-Reward Ratio ($15$ pts)

---

## 2. Statistical Robustness & Overfitting Guardrails

1. **Out-of-Sample Discipline**: Passing software unit tests does not imply out-of-sample statistical profitability. All backtests distinguish between computational execution correctness and alpha significance.
2. **Execution Realism**: No same-day execution; Day T completed candle triggers Day T+1 Open fill.
3. **Conservative Collision Resolution**: When both stop and target prices are touched during the same session, conservative backtesting assumes stop-loss execution first and flags the event.

