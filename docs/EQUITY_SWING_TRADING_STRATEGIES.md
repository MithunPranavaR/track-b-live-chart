    # Systematic Swing Trading Strategies — Authoritative Registry
    ## Market Lab — Indian Cash Equities (NSE)

    All strategies operate on completed Day $T$ daily candles to generate actionable delivery signals for Day $T+1$ Open execution. Every signal is strictly causal and includes an explicit entry, structural stop loss, planned target, time stop, and qualification conditions.

    ---

    ## Strategy Classification by Role

    In accordance with institutional quantitative design, every strategy carries a designated functional role:

    - **ENTRY_STRATEGY**: Generates primary execution signals for multi-day swing holding.
    - **SETUP_DETECTOR**: Identifies pre-conditions (e.g. multi-week bases, volume dry-up, volatility compression).
    - **CONFIRMATION_FILTER**: Secondary validation layer to confirm or reject trade entries.
    - **PORTFOLIO_ALLOCATION**: Macro / cross-sectional ranking to distribute risk capital.
    - **REGIME_CONTROLLER**: Broad market trend and volatility filters governing portfolio exposure.
    - **RESEARCH_ONLY**: Experimental or historical exploration modules undergoing parameter validation.
    - **MULTI_LEG_STRATEGY**: Multi-tier entry or scale-out execution workflows.

    ---

    ## Complete 40-Strategy Taxonomy

    ### Family 1: Trend Following (Strategies 1–5)
    1. **TREND_GOLDEN_CROSS** (`ENTRY_STRATEGY`): 50/200-day SMA bullish crossover in secular bull markets.
    2. **TREND_EMA_MOMENTUM** (`ENTRY_STRATEGY`): 20/50 EMA dynamic alignment with trailing stop exit.
    3. **TREND_STAGE2_MINERVINI** (`ENTRY_STRATEGY`): Classic Mark Minervini Stage 2 Trend Template requiring price above rising 50, 150, and 200 SMAs with 52-week proximity.
    4. **TREND_DUAL_MA_ALIGNMENT** (`CONFIRMATION_FILTER`): Multi-timeframe trend filter ensuring weekly 10-EMA and daily 21-EMA alignment.
    5. **TREND_SUPERTREND_RIDER** (`ENTRY_STRATEGY`): Volatility-adaptive ATR trailing band trend rider for medium-term swings.

    ### Family 2: Breakout Strategies (Strategies 6–10)
    6. **BREAKOUT_VCP** (`ENTRY_STRATEGY`): Progressive Volatility Contraction Pattern with decreasing contraction depths ($C_1 > C_2 > C_3$) and volume dry-up.
    7. **BREAKOUT_52W_HIGH** (`ENTRY_STRATEGY`): Breakout to fresh 52-week highs with minimum 1.5x 20-day volume expansion.
    8. **BREAKOUT_DONCHIAN_20D** (`ENTRY_STRATEGY`): Classic Richard Dennis / Turtle 20-day upper channel breakout.
    9. **BREAKOUT_RESISTANCE_MULTI_MONTH** (`SETUP_DETECTOR`): Multi-month horizontal consolidation breakout above defined resistance clusters.
    10. **BREAKOUT_HIGH_VOL_BASE** (`ENTRY_STRATEGY`): Tight multi-week flat base breakout accompanied by institutional volume surge.

    ### Family 3: Momentum Strategies (Strategies 11–15)
    11. **MOMENTUM_RS_NIFTY500** (`PORTFOLIO_ALLOCATION`): Mansfield / O'Neil relative strength outperformance vs. NIFTY 500 index.
    12. **MOMENTUM_RMI** (`CONFIRMATION_FILTER`): Relative Momentum Index incorporating price momentum into RSI volatility calculation.
    13. **MOMENTUM_SECTOR_ROTATION** (`REGIME_CONTROLLER`): Sector leader momentum ranking allocating capital to top-performing sector constituents.
    14. **MOMENTUM_RSI14_CONTINUATION** (`ENTRY_STRATEGY`): RSI-14 momentum thrust holding above 60 with bullish flag continuation.
    15. **MOMENTUM_DUAL_ABSOLUTE_RELATIVE** (`PORTFOLIO_ALLOCATION`): Gary Antonacci dual momentum combining absolute return hurdle with relative rank.

    ### Family 4: Mean Reversion (Strategies 16–20)
    16. **MEAN_REV_RSI2_CONNORS** (`ENTRY_STRATEGY`): Larry Connors deep oversold dip ($RSI(2) \le 10$) in long-term uptrend ($Close > SMA200$).
    17. **MEAN_REV_BOLLINGER_STRETCH** (`ENTRY_STRATEGY`): Lower Bollinger Band penetration with bullish candlestick reversal trigger.
    18. **MEAN_REV_200SMA_STRETCH** (`ENTRY_STRATEGY`): Extreme negative excursion from 200-day SMA reverting toward historical mean.
    19. **MEAN_REV_NR7_COMPRESSION** (`SETUP_DETECTOR`): Narrowest Range in 7 days (NR7) compression predicting imminent directional expansion.
    20. **MEAN_REV_OVERSOLD_PULLBACK** (`ENTRY_STRATEGY`): Multi-day pullback to 21-EMA support in strong Stage-2 uptrend stocks.

    ### Family 5: Price Action & Market Structure (Strategies 21–25)
    21. **PRICE_ACTION_WYCKOFF_SPRING** (`ENTRY_STRATEGY`): Wyckoff Phase C Spring testing support with low volume rejection and rapid recovery.
    22. **PRICE_ACTION_HH_HL_STRUCTURE** (`SETUP_DETECTOR`): Systematic Higher-High and Higher-Low market structure confirmation.
    23. **PRICE_ACTION_DOUBLE_BOTTOM_DIV** (`ENTRY_STRATEGY`): Classic double bottom pattern with bullish RSI momentum divergence.
    24. **PRICE_ACTION_CUP_AND_HANDLE** (`SETUP_DETECTOR`): William O'Neil Cup-and-Handle formation with dry-up in handle.
    25. **PRICE_ACTION_RANGE_CONTRACTION** (`SETUP_DETECTOR`): Multi-session inside bar compression preceding trend resumption.

    ### Family 6: Volume & Liquidity Analytics (Strategies 26–30)
    26. **VOLUME_VSA_STOPPING** (`CONFIRMATION_FILTER`): Volume Spread Analysis (VSA) stopping volume indicating institutional absorption.
    27. **VOLUME_DRYUP_REVERSAL** (`SETUP_DETECTOR`): Extreme volume dry-up during consolidation signaling supply exhaustion.
    28. **VOLUME_SMART_MONEY_OBV** (`CONFIRMATION_FILTER`): On-Balance Volume (OBV) bullish divergence confirming institutional accumulation.
    29. **VOLUME_POCKET_PIVOT** (`ENTRY_STRATEGY`): Gil Morales / Chris Kacher pocket pivot breakout where up-volume exceeds largest down-volume of prior 10 days.
    30. **VOLUME_LIQUIDITY_SWEEP** (`ENTRY_STRATEGY`): Sweep of prior session swing low liquidity followed by aggressive reversal close.

    ### Family 7: Fundamental & Event-Driven (Strategies 31–35)
    31. **EVENT_PEAD_MOMENTUM** (`ENTRY_STRATEGY`): Post-Earnings Announcement Drift exploiting multi-week drift following earnings surprise.
    32. **FUND_DIVIDEND_ARISTOCRAT** (`PORTFOLIO_ALLOCATION`): High Return on Equity (ROE) and consistent dividend yield with low debt.
    33. **FUND_PEG_UNDERVALUATION** (`RESEARCH_ONLY`): High earnings growth at reasonable valuation (PEG ratio $< 1.0$).
    34. **EVENT_PROMOTER_STAKE_INCREASE** (`CONFIRMATION_FILTER`): Quarterly corporate disclosure tracking promoter shareholding increases.
    35. **FUND_DEBT_REDUCTION_TURNAROUND** (`RESEARCH_ONLY`): Balance sheet turnaround driven by rapid debt deleveraging and operating margin expansion.

    ### Family 8: Advanced Quantitative & Multi-Factor (Strategies 36–40)
    36. **QUANT_STAT_ARB_PAIRS** (`RESEARCH_ONLY`): Cointegrated sector pair trading (e.g. HDFC Bank vs ICICI Bank) exploiting z-score divergence.
    37. **QUANT_MULTI_FACTOR_ALPHA** (`PORTFOLIO_ALLOCATION`): Composite alpha scoring combining Momentum, Value, Quality, and Low Volatility.
    38. **QUANT_ML_FEATURE_CLASSIFIER** (`RESEARCH_ONLY`): Gradient boosted decision tree classifying high-probability swing breakouts from engineered features.
    39. **QUANT_ADAPTIVE_VOL_REGIME** (`REGIME_CONTROLLER`): Regime-conditioned exposure scaling based on GARCH / ATR volatility bands.
    40. **QUANT_CROSS_SECTIONAL_MOMENTUM** (`PORTFOLIO_ALLOCATION`): Cross-sectional monthly decile ranking long top decile equities.

    ---

    ## Backward Compatibility Aliases

    The system maintains 100% backward compatibility with original Phase 0.5 strategies:
    - `SWING_VCP_BREAKOUT_V1` $\to$ `BREAKOUT_VCP`
    - `SWING_TREND_PULLBACK_V1` $\to$ `MEAN_REV_OVERSOLD_PULLBACK`
    - `SWING_DONCHIAN_BREAKOUT_V1` $\to$ `BREAKOUT_DONCHIAN_20D`
    - `SWING_RELATIVE_STRENGTH_V1` $\to$ `MOMENTUM_RS_NIFTY500`
    - `SWING_RSI2_MEAN_REVERSION_V1` $\to$ `MEAN_REV_RSI2_CONNORS`
