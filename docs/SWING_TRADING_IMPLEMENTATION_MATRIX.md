# Market Lab — Systematic Equity Swing Trading Implementation Matrix

## 1. Executive Summary

This matrix authoritative defines the implementation status, functional roles, execution engines, and test coverage across all **40 Systematic Swing Trading Strategies** in the Market Lab platform for Indian Equity Markets (NSE).

### Quantitative Engine Integrity Principles
- **No Mock Strategies**: Every registered strategy has an authoritative execution engine class inheriting from `BaseSwingStrategy` and conforming to the `StrategyEvaluation` contract.
- **Strict Role Segregation**:
  - `ENTRY_STRATEGY` (18 strategies): Authorized to generate actionable buy orders with verified entry, structural stop-loss, and multi-R target prices.
  - `SETUP_DETECTOR` (6 strategies): Identifies chart patterns, volume contractions, and price-action structures, providing structured setup data without placing independent orders.
  - `CONFIRMATION_FILTER` (5 strategies): Validates trade confluence (dual-MA alignment, RMI, stopping volume, OBV) without independently initiating positions.
  - `PORTFOLIO_ALLOCATION` (5 strategies): Computes cross-sectional alpha and relative-strength scores (0–100) to rank and allocate capital.
  - `REGIME_CONTROLLER` (2 strategies): Modulates portfolio risk exposure (1.0 vs 0.5) based on broad market trend and volatility regimes.
  - `RESEARCH_ONLY` (4 strategies): Honestly report `RESEARCH_ONLY` or `DATA_UNAVAILABLE` until institutional fundamentals or ML pipelines are provisioned.
- **Sizing Realism**: Whole integer share sizing conforming to 0.5% risk budget, 15% single stock cap, 30% sector cap (including `UNCLASSIFIED`), and 1% ADV limit.
- **Statutory Cost Realism**: Flat ₹20 Upstox delivery brokerage, ₹23.60 inclusive DP charges, 0.10% delivery STT, 0.00307% NSE transaction rate (effective 1 March 2026), 0.0001% SEBI, 18% GST without double-counting DP GST.

---

## 2. All 40 Strategies Authoritative Matrix

| # | Strategy ID | Functional Role | Category | Execution Class | Operational Status | Unit Test Status |
|---|---|---|---|---|---|---|
| 1 | `TREND_GOLDEN_CROSS` | `ENTRY_STRATEGY` | TREND | `TrendGoldenCrossStrategy` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 2 | `TREND_EMA_MOMENTUM` | `ENTRY_STRATEGY` | TREND | `TrendEmaMomentumStrategy` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 3 | `TREND_STAGE2_MINERVINI` | `ENTRY_STRATEGY` | TREND | `TrendStage2Minervini` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 4 | `TREND_DUAL_MA_ALIGNMENT` | `CONFIRMATION_FILTER` | TREND | `TrendDualMaAlignment` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 5 | `TREND_SUPERTREND_RIDER` | `ENTRY_STRATEGY` | TREND | `TrendSupertrendRider` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 6 | `BREAKOUT_VCP` | `ENTRY_STRATEGY` | BREAKOUT | `BreakoutVcpStrategy` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 7 | `BREAKOUT_52W_HIGH` | `ENTRY_STRATEGY` | BREAKOUT | `Breakout52wHighStrategy` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 8 | `BREAKOUT_DONCHIAN_20D` | `ENTRY_STRATEGY` | BREAKOUT | `BreakoutDonchian20dStrategy` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 9 | `BREAKOUT_RESISTANCE_MULTI_MONTH` | `SETUP_DETECTOR` | BREAKOUT | `BreakoutResistanceMultiMonth` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 10 | `BREAKOUT_HIGH_VOL_BASE` | `ENTRY_STRATEGY` | BREAKOUT | `BreakoutHighVolBase` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 11 | `MOMENTUM_RS_NIFTY500` | `PORTFOLIO_ALLOCATION` | MOMENTUM | `MomentumRsNifty500` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 12 | `MOMENTUM_RMI` | `CONFIRMATION_FILTER` | MOMENTUM | `MomentumRmi` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 13 | `MOMENTUM_SECTOR_ROTATION` | `REGIME_CONTROLLER` | MOMENTUM | `MomentumSectorRotation` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 14 | `MOMENTUM_RSI14_CONTINUATION` | `ENTRY_STRATEGY` | MOMENTUM | `MomentumRsi14Continuation` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 15 | `MOMENTUM_DUAL_ABSOLUTE_RELATIVE` | `PORTFOLIO_ALLOCATION` | MOMENTUM | `MomentumDualAbsoluteRelative` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 16 | `MEAN_REV_RSI2_CONNORS` | `ENTRY_STRATEGY` | MEAN_REVERSION | `MeanRevRsi2ConnorsStrategy` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 17 | `MEAN_REV_BOLLINGER_STRETCH` | `ENTRY_STRATEGY` | MEAN_REVERSION | `MeanRevBollingerStretchStrategy` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 18 | `MEAN_REV_200SMA_STRETCH` | `ENTRY_STRATEGY` | MEAN_REVERSION | `MeanRev200SmaStretch` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 19 | `MEAN_REV_NR7_COMPRESSION` | `SETUP_DETECTOR` | MEAN_REVERSION | `MeanRevNr7Compression` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 20 | `MEAN_REV_OVERSOLD_PULLBACK` | `ENTRY_STRATEGY` | MEAN_REVERSION | `MeanRevOversoldPullback` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 21 | `PRICE_ACTION_WYCKOFF_SPRING` | `ENTRY_STRATEGY` | PRICE_ACTION | `PriceActionWyckoffSpring` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 22 | `PRICE_ACTION_HH_HL_STRUCTURE` | `SETUP_DETECTOR` | PRICE_ACTION | `PriceActionHhHlStructure` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 23 | `PRICE_ACTION_DOUBLE_BOTTOM_DIV` | `ENTRY_STRATEGY` | PRICE_ACTION | `PriceActionDoubleBottomDiv` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 24 | `PRICE_ACTION_CUP_AND_HANDLE` | `SETUP_DETECTOR` | PRICE_ACTION | `PriceActionCupAndHandle` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 25 | `PRICE_ACTION_RANGE_CONTRACTION` | `SETUP_DETECTOR` | PRICE_ACTION | `PriceActionRangeContraction` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 26 | `VOLUME_VSA_STOPPING` | `CONFIRMATION_FILTER` | VOLUME | `VolumeVsaStopping` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 27 | `VOLUME_DRYUP_REVERSAL` | `SETUP_DETECTOR` | VOLUME | `VolumeDryupReversal` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 28 | `VOLUME_SMART_MONEY_OBV` | `CONFIRMATION_FILTER` | VOLUME | `VolumeSmartMoneyObv` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 29 | `VOLUME_POCKET_PIVOT` | `ENTRY_STRATEGY` | VOLUME | `VolumePocketPivot` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 30 | `VOLUME_LIQUIDITY_SWEEP` | `ENTRY_STRATEGY` | VOLUME | `VolumeLiquiditySweep` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 31 | `EVENT_PEAD_MOMENTUM` | `ENTRY_STRATEGY` | FUNDAMENTAL | `EventPeadMomentum` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 32 | `FUND_DIVIDEND_ARISTOCRAT` | `PORTFOLIO_ALLOCATION` | FUNDAMENTAL | `FundDividendAristocrat` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 33 | `FUND_PEG_UNDERVALUATION` | `RESEARCH_ONLY` | FUNDAMENTAL | `FundPegUndervaluation` | `DATA_UNAVAILABLE` | `PASSED` |
| 34 | `EVENT_PROMOTER_STAKE_INCREASE` | `CONFIRMATION_FILTER` | FUNDAMENTAL | `EventPromoterStakeIncrease` | `DATA_UNAVAILABLE` | `PASSED` |
| 35 | `FUND_DEBT_REDUCTION_TURNAROUND` | `RESEARCH_ONLY` | FUNDAMENTAL | `FundDebtReductionTurnaround` | `RESEARCH_ONLY` | `PASSED` |
| 36 | `QUANT_STAT_ARB_PAIRS` | `RESEARCH_ONLY` | QUANTITATIVE | `QuantStatArbPairs` | `RESEARCH_ONLY` | `PASSED` |
| 37 | `QUANT_MULTI_FACTOR_ALPHA` | `PORTFOLIO_ALLOCATION` | QUANTITATIVE | `QuantMultiFactorAlpha` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 38 | `QUANT_ML_FEATURE_CLASSIFIER` | `RESEARCH_ONLY` | QUANTITATIVE | `QuantMlFeatureClassifier` | `RESEARCH_ONLY` | `PASSED` |
| 39 | `QUANT_ADAPTIVE_VOL_REGIME` | `REGIME_CONTROLLER` | QUANTITATIVE | `QuantAdaptiveVolRegime` | `IMPLEMENTED_AND_TESTED` | `PASSED` |
| 40 | `QUANT_CROSS_SECTIONAL_MOMENTUM` | `PORTFOLIO_ALLOCATION` | QUANTITATIVE | `QuantCrossSectionalMomentum` | `IMPLEMENTED_AND_TESTED` | `PASSED` |

---

## 3. Summary of Roles

- **Total Registered & Implemented Engines**: 40
- **Entry Strategies**: 18
- **Setup Detectors**: 6
- **Confirmation Filters**: 5
- **Portfolio Allocation Strategies**: 5
- **Regime Controllers**: 2
- **Research Only / Data Blocked**: 4
- **Unit Test Coverage**: 100% (40 / 40 passing unit tests in `backend/tests/test_all_40_strategies.py`)

