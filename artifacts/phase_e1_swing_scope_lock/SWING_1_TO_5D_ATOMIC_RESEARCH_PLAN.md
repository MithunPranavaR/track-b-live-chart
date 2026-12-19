# Phase E1 — Atomic `1–5D` Swing Feature Research Plan & Empirical Results

- **Generated (UTC):** `2026-12-19T10:03:57.197035+00:00`
- **Canonical Profile:** `SWING_CNC_1_TO_5_SESSIONS` (All forward outcomes strictly capped at `1D, 2D, 3D, 4D, 5D` CNC delivery; longer lookbacks like 20D/60D/12-1M/200EMA/52W High used strictly as predictors.)
- **Registered Features:** `50` total (`46` executable on live PostgreSQL + `4` transparently flagged missing/partial feeds — zero fabrication).
- **Summary Counts (Zerodha CNC Discovery `2023-11-10..2026-06-30`):**
  - Features with positive raw Net Expectancy: `7 / 46`
  - Features beating matched-horizon Random-Entry Placebo (`excess_vs_placebo_net_pct > 0%`): `12 / 46`
  - Gross-positive (`>= +0.25%`) features killed by NSE CNC delivery friction: `12`
  - Features passing ALL locked `RF_GATES_V1_STRICT` gates: `0 / 46`

---

## 1. Complete `1–5D` Atomic Feature Leaderboard (Sorted by Excess vs Matched-Horizon Placebo Net)

| Feature Code | Charter Group | Hold | Trades | Gross / Tr | Net / Tr | Excess vs Placebo (Net) | Cost×2 Net | NW t | Status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `REGIME_BREADTH_WASHOUT_25` | `I` | 5D | 175 | +1.287% | +0.806% | **+0.906%** | +0.319% | 0.91 | `WEAK_POSITIVE_INFORMATION` |
| `CAL_TURN_OF_MONTH_SWING` | `O` | 5D | 145 | +1.038% | +0.556% | **+0.656%** | +0.070% | 0.87 | `WEAK_POSITIVE_INFORMATION` |
| `MOM_RET_20D` | `A` | 5D | 626 | +0.689% | +0.191% | **+0.291%** | -0.327% | 0.68 | `WEAK_POSITIVE_INFORMATION` |
| `RS_NIFTY_20D_OUTPERF` | `H` | 5D | 626 | +0.689% | +0.191% | **+0.291%** | -0.327% | 0.68 | `WEAK_POSITIVE_INFORMATION` |
| `MOM_12_1M_CLASSIC` | `A` | 5D | 394 | +0.634% | +0.161% | **+0.261%** | -0.327% | 0.75 | `WEAK_POSITIVE_INFORMATION` |
| `TREND_SMA50_PERSISTENCE` | `B` | 5D | 577 | +0.552% | +0.057% | **+0.158%** | -0.473% | 0.14 | `WEAK_POSITIVE_INFORMATION` |
| `MR_RSI2_BELOW_10` | `D` | 3D | 1036 | +0.114% | -0.444% | **+0.130%** | -1.055% | -2.75 | `NO_PREDICTIVE_INFORMATION` |
| `REGIME_BREADTH_STRONG_60` | `I` | 5D | 305 | +0.519% | +0.015% | **+0.115%** | -0.484% | 0.02 | `WEAK_POSITIVE_INFORMATION` |
| `EXEC_LIQUIDITY_AND_NO_BAD_EVENT` | `G` | 5D | 625 | +0.491% | -0.009% | **+0.091%** | -0.544% | -0.06 | `REGIME_DEPENDENT` |
| `DELIV_HIGH_ABS_65PCT` | `F` | 5D | 621 | +0.581% | -0.021% | **+0.080%** | -0.618% | -0.18 | `GROSS_EDGE_KILLED_BY_COSTS` |
| `MR_DROP_5PCT_FROM_20D_HIGH` | `D` | 5D | 629 | +0.483% | -0.051% | **+0.050%** | -0.558% | -0.26 | `NO_PREDICTIVE_INFORMATION` |
| `TREND_EMA_STACK_20_50_200` | `B` | 5D | 528 | +0.409% | -0.089% | **+0.012%** | -0.628% | 0.18 | `NO_PREDICTIVE_INFORMATION` |
| `TREND_EMA20_SLOPE_RISING` | `B` | 5D | 626 | +0.384% | -0.136% | **-0.036%** | -0.703% | -0.23 | `NO_PREDICTIVE_INFORMATION` |
| `RET_2D_PULLBACK` | `A` | 4D | 710 | -0.054% | -0.574% | **-0.052%** | -1.101% | -2.37 | `WEAK_NEGATIVE_INFORMATION` |
| `COMP_5D_20D_RANGE` | `E` | 5D | 629 | +0.324% | -0.154% | **-0.054%** | -0.632% | -0.82 | `REGIME_DEPENDENT` |
| `DELIV_STEALTH_ABSORPTION` | `F` | 5D | 584 | +0.412% | -0.164% | **-0.064%** | -0.728% | -0.91 | `REGIME_DEPENDENT` |
| `MR_IBS_LOW_REVERSAL` | `D` | 3D | 908 | -0.123% | -0.650% | **-0.076%** | -1.229% | -3.06 | `NO_PREDICTIVE_INFORMATION` |
| `MR_3_RED_DAYS_UPTREND` | `A` | 5D | 537 | +0.313% | -0.191% | **-0.091%** | -0.753% | -0.81 | `NO_PREDICTIVE_INFORMATION` |
| `TREND_DIST_EMA20_TIGHT` | `B` | 5D | 597 | +0.299% | -0.194% | **-0.094%** | -0.699% | -1.01 | `REGIME_DEPENDENT` |
| `SECTOR_TOP3_RS_LEADER` | `J` | 5D | 626 | +0.353% | -0.201% | **-0.101%** | -0.750% | -0.37 | `NO_PREDICTIVE_INFORMATION` |
| `EV_PEAD_RESULTS_SURGE` | `K` | 5D | 338 | +0.343% | -0.209% | **-0.108%** | -0.793% | -0.04 | `GROSS_EDGE_KILLED_BY_COSTS` |
| `EV_POSITIVE_CATALYST_VOL` | `K` | 5D | 128 | +0.171% | -0.319% | **-0.219%** | -0.812% | -0.47 | `REGIME_DEPENDENT` |
| `MR_DROP_8PCT_UPTREND` | `D` | 5D | 548 | +0.159% | -0.337% | **-0.236%** | -0.848% | -1.03 | `NO_PREDICTIVE_INFORMATION` |
| `DELIV_RATIO_1_5X` | `F` | 5D | 625 | +0.229% | -0.342% | **-0.241%** | -0.932% | -0.57 | `NO_PREDICTIVE_INFORMATION` |
| `VOL_DRYUP_IN_UPTREND` | `E` | 5D | 591 | +0.171% | -0.358% | **-0.258%** | -0.907% | -0.91 | `NO_PREDICTIVE_INFORMATION` |
| `MOM_RSI14_BULL_ZONE_55_70` | `D` | 5D | 630 | +0.100% | -0.434% | **-0.333%** | -1.021% | -1.28 | `NO_PREDICTIVE_INFORMATION` |
| `MOM_RET_60D_LEADER` | `A` | 5D | 587 | +0.059% | -0.452% | **-0.351%** | -1.034% | -0.09 | `NO_PREDICTIVE_INFORMATION` |
| `TREND_EMA_9_20_CROSS` | `B` | 5D | 588 | +0.118% | -0.456% | **-0.356%** | -1.006% | -1.64 | `NO_PREDICTIVE_INFORMATION` |
| `COMP_NR7_TIGHT_BAR` | `E` | 5D | 598 | -0.021% | -0.482% | **-0.382%** | -0.914% | -2.59 | `NO_PREDICTIVE_INFORMATION` |
| `RET_1D_SHARP_DROP_3PCT` | `A` | 3D | 886 | -0.420% | -0.959% | **-0.385%** | -1.605% | -4.66 | `WEAK_NEGATIVE_INFORMATION` |
| `MOM_RSI7_OVERSOLD_30` | `D` | 5D | 494 | +0.019% | -0.491% | **-0.391%** | -1.008% | -1.36 | `NO_PREDICTIVE_INFORMATION` |
| `MR_RSI2_BELOW_10_UPTREND` | `D` | 5D | 537 | +0.003% | -0.508% | **-0.407%** | -1.032% | -1.82 | `NO_PREDICTIVE_INFORMATION` |
| `DELIV_3D_PERSISTENCE` | `F` | 5D | 584 | -0.011% | -0.514% | **-0.414%** | -1.058% | -1.55 | `WEAK_NEGATIVE_INFORMATION` |
| `MOM_RET_10D_LOOKBACK` | `A` | 5D | 628 | -0.072% | -0.612% | **-0.512%** | -1.163% | -1.79 | `NO_PREDICTIVE_INFORMATION` |
| `VOL_OBV_20D_BREAKOUT` | `E` | 5D | 625 | -0.027% | -0.616% | **-0.515%** | -1.295% | -1.92 | `WEAK_NEGATIVE_INFORMATION` |
| `BRK_52W_HIGH_PROXIMITY` | `C` | 5D | 445 | -0.193% | -0.664% | **-0.564%** | -1.038% | -2.14 | `NO_PREDICTIVE_INFORMATION` |
| `BRK_20D_HIGH_CLOSE` | `C` | 5D | 622 | -0.195% | -0.792% | **-0.692%** | -1.437% | -2.03 | `WEAK_NEGATIVE_INFORMATION` |
| `MOM_MACD_HIST_ACCEL` | `D` | 5D | 599 | -0.302% | -0.883% | **-0.783%** | -1.495% | -2.71 | `WEAK_NEGATIVE_INFORMATION` |
| `BRK_PREV_DAY_HIGH_VOL` | `C` | 3D | 1043 | -0.693% | -1.360% | **-0.786%** | -2.372% | -6.20 | `WEAK_NEGATIVE_INFORMATION` |
| `RS_DOWN_MARKET_RESILIENCE` | `H` | 5D | 262 | -0.351% | -0.911% | **-0.810%** | -1.481% | -1.49 | `NO_PREDICTIVE_INFORMATION` |
| `VOL_EXPANSION_2X_UP` | `E` | 5D | 626 | -0.316% | -0.919% | **-0.819%** | -1.606% | -2.83 | `WEAK_NEGATIVE_INFORMATION` |
| `RS_NIFTY_5D_OUTPERF` | `H` | 5D | 629 | -0.384% | -0.957% | **-0.856%** | -1.571% | -3.29 | `NO_PREDICTIVE_INFORMATION` |
| `BRK_10D_HIGH_CLOSE` | `C` | 5D | 623 | -0.248% | -0.960% | **-0.860%** | -1.553% | -2.70 | `WEAK_NEGATIVE_INFORMATION` |
| `MOM_RET_5D` | `A` | 5D | 629 | -0.438% | -1.005% | **-0.905%** | -1.648% | -3.71 | `NO_PREDICTIVE_INFORMATION` |
| `BRK_5D_HIGH_CLOSE` | `C` | 5D | 624 | -0.578% | -1.204% | **-1.103%** | -1.840% | -4.28 | `WEAK_NEGATIVE_INFORMATION` |
| `EV_PROMOTER_OPEN_MKT_BUY` | `M` | 5D | 10 | -1.409% | -2.023% | **-1.923%** | -2.638% | -4.09 | `INSUFFICIENT_DATA` |

---

## 2. Transparently Flagged Missing / Partial Data Feeds (Never Fabricated)

| Feature Code | Charter Group | Feed Status | Required Official Source | Honest Scope Note |
|---|---|---|---|---|
| `INTRADAY_VWAP_ORB_EXECUTION_SUBSYSTEM` | `G` | `EXECUTION_SUBSYSTEM_PARTIAL` | nse_swing_intraday_bars | Genuine 15m/1H intraday candle subsystem for swing entry timing & fill verification (NOT standalone MIS). |
| `REGIME_INDIA_VIX_FII_CASH` | `I` | `DATA_UNAVAILABLE_PENDING_BACKFILL` | NOT_YET_INGESTED_UPSTOX_VIX_AND_NSE_FII_CASH | India VIX volatility regime & daily FII/DII cash equity flow filter. |
| `FUND_PIT_EARNINGS_ACCEL_ROCE` | `L` | `DATA_UNAVAILABLE_PENDING_BACKFILL` | NOT_YET_INGESTED_PIT_XBRL_FUNDAMENTALS | Quarterly YoY/QoQ PAT & sales acceleration plus ROCE anchored strictly to filing announcement timestamp. |
| `FNO_STOCK_OI_BUILDUP_BASIS` | `N` | `DATA_UNAVAILABLE_PENDING_BACKFILL` | nse_swing_derivatives_daily (starts 2026-11-30 only) | Per-stock futures OI buildup (Long Buildup / Short Covering) as contextual filter for cash swing trades. |

---

## 3. Research Takeaways & Next Data-Acquisition Roadmap

1. **Delivery Friction Ceiling on `1–5D` Holds:** Under Zerodha CNC (`~0.35%–0.43%` round-trip) and Upstox CNC (`~0.50%–0.65%`), random `5D` entries earn `+0.414%` gross and `-0.100%` net (Zerodha) / `-0.258%` net (Upstox). A genuine `1–5D` swing edge must beat BOTH zero AND the matched-horizon placebo after `Cost×2` stress.
2. **Next Data Milestones (In Order, Preserving Frozen v3.0 & Sealed Holdout):**
   - Sync genuine 15-minute intraday bars from `2026-12-04` to latest session to evaluate `EXEC_15M_ORB_VWAP` as a strictly `1–5D` swing entry-timing execution filter (reducing slippage & entry chasing).
   - Backfill official NSE India VIX & daily FII/DII cash/derivatives participant flows to evaluate `MKT_INDIA_VIX_FII_DII` regime conditioning.
   - Before any multi-decade (`2006–2023`) daily backfill, lock point-in-time index membership (or label upper-bound survivorship) and execute the 3 frozen pre-registered replication specs (`MOM_12_1M_CLASSIC`, `RS_NIFTY_20D_OUTPERF`, `COMP+RS`) strictly once each.
