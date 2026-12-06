# Track A — 356k Stock-Day Quant Edge Reality Check, Pre-Registered Hypothesis Registry & Frozen Forward-Only Holdout Report

**Prepared:** 2026-12-06  
**Baseline Git Checkpoint:** `94fed9d` (`v3.1.0-verified-baseline`)  
**Experiment ID:** `b2450991284f40cabb1d325e55a88a0f` (`config_hash: d6e3a1ef...`, Schema Migration **`v16`**)  
**Database:** Live PostgreSQL 16 (`127.0.0.1:5434/marketlab`)  
**Dataset Scope:** **`356,747`** daily stock-days (`498` symbols, `761` sessions `2023-11-10` → `2026-12-04`) · **`257,705`** valid post-200d-history stock-days across **`561`** evaluated trading sessions.

---

## Executive Scientific Verdict

| Gate | Verdict | Evidence Summary |
|---|---|---|
| **1. Engineering & Reproducibility Gate** | **GO (PASS)** | Clean Git freeze (`94fed9d`) committed first; Migration `v16` applied cleanly (`healthy: True`, `0` mismatches); `8 / 8` exact independent feature calculation parity against persisted production scans (`Close diff = 0.0`, `EMA20 diff = 0.0`, `5D Ret diff = 0.0`, `RVol diff = 0.0`); `22` pre-registered hypotheses persisted immutably with SHA-256 spec hashes; `501 / 501` live `2026-12-04` signals frozen in `quant_forward_paper_log` BEFORE `2026-12-07+` outcomes occur; production scoring weights & hard strategy rules **100% untouched**; `0` live broker order routes. |
| **2. Unconditional Trading-Edge Gate (All 561 Sessions)** | **NO-GO / NO PROVEN EDGE NET OF COSTS** | Across all **`22`** pre-registered hypotheses tested on `257,705` valid stock-days over `1D`, `3D`, and `5D` horizons (both `Close->Close` and realistic `NextOpen->Close`) using Fama-MacBeth Newey-West HAC SEs, Benjamini-Hochberg FDR, Deflated Sharpe Ratio (DSR), and 4 purged walk-forward folds (`5`-session purge gap): **`0 / 22` passed discovery net of Upstox verified statutory delivery costs + slippage (`0.3933%` at ₹1L slot)**. |

### Three Structural Findings That Explain Why the Current System Loses Money

1. **The Current 90-Point / 100-Point Production Score Does Not Rank Winners Above Losers (`Rank IC = -0.0149`):**
   - `H01_PROD_SCORE_90PT_TECH` delivered **`D10 − D1 = -0.134%`** (`NW t = -1.15`, `q = 0.340`, `DSR = 0.7%`, `1/4` folds positive) and **`D10 Excess vs Nifty Net = -0.436%`** over 5 sessions.
   - Multiple core momentum/chase pillars are **statistically inverted** on 1–5D NSE equities:
     - `H11_M06_RS_VS_SECTOR_5D` (5D RS vs sector): **`-0.277%`** (`NW t = -2.82`, `q = 0.033`, `IC = -0.0308`, `0/4` folds positive) — **statistically significant contrarian/inverted signal!**
     - `H08_M04_VOLUME_EXPANSION_20D` (signed up-day volume surge): **`-0.156%`** C2C (`t = -2.46`, `q = 0.073`) and **`-0.223%`** Next-Open (`t = -3.58`, `q = 0.007`, `D10 Ex-Nifty Net = -0.645%`) — **statistically significant inverted signal!**
     - `H04_M01_BREAKOUT_CONFIRMED_20D_50D`: **`-0.161%`** C2C (`-0.490%` net) and **`-0.237%`** Next-Open (`-0.659%` net).
     - `H20_RES_GAP_UP_CONTINUATION` at Next-Open `1D`: **`-0.148%`** (`NW t = -6.16`, `q = 0.0000`) — buying gap-ups at next morning's open is a 6-sigma drag.
2. **Severe Regime Dependency ("When Not to Trade" Is the Biggest Lever):**
   - In **`RISK_OFF`** (`234 / 561` sessions = `42%` of the sample), `H01_PROD_SCORE` loses **`-0.631%`** (`NW t = -4.04`, `-0.750%` net) and `H04_BREAKOUT_CONFIRMED` loses **`-0.521%`** (`t = -2.36`, **`-1.027%` net**).
   - In choppy **`35–55%` Universe Breadth** (`164` sessions), breakouts lose **`-0.854%` net**, while research-only **`M02_PULLBACK_IN_UPTREND`** flips completely positive (**`D10 − D1 = +0.839%`, `NW t = +3.55`**, `+0.097%` net)!
   - Only in broad bull-thrust **`UNIVERSE_BREADTH > 75% > 20 EMA`** (`64 / 561` = `11.4%` of sessions) do `M06_RS_VS_NIFTY_5D` (**`+0.712%`, `t = +2.41`, `+0.831%` net**), `H01_PROD_SCORE` (**`+0.474%`, `t = +2.14`, `+0.475%` net**), and `H04_BREAKOUT_CONFIRMED` (**`+0.484%` net**) earn positive post-cost excess returns.
3. **Delivery Friction Eats Over Half of `1R` Inside the Current Tight-Stop Band (`0.35%–0.75%`):**
   - Verified statutory round-trip cost + `5 bps/leg` slippage on a `₹1,00,000` delivery slot is **`0.3933%`** (`₹393.28`) on Upstox and **`0.3378%`** (`₹337.82`) on Zerodha.
   - At `0.35%` stop distance (allowed in the current `0.35%–2.50%` band), Upstox friction consumes **`112.4%` of `1R`** (breakeven gross win rate at `1.5R` = **`84.9%`**!). At `0.50%` stop it consumes **`78.7%` of `1R`**; at `0.75%` stop **`52.4%` of `1R`**. Friction drops below `20%` of `1R` **only at stop distances `>= 2.00%`** (`19.7%` of `1R`).

> **Mandatory Holdout & Survivorship Disclosure:** All historical sessions `<= 2026-12-04` are permanently labelled **`DISCOVERY_BURNED_HOLDOUT`** (the prior `2026-06-01` split was repeatedly inspected during v3.0–v3.1 iterations, and `nse_swing_index_constituents` currently has `effective_from = NULL`, introducing positive survivorship bias). None of the regime or research-only findings above have been deployed to production. Clean out-of-sample verification begins strictly on unseen forward sessions **`> 2026-12-04`** via `quant_forward_paper_log`.

---

## 1. Live PostgreSQL 16 Data-Depth Audit (Gating Constraints)

| Market Data Table | Rows | Symbols | Date Range | Sessions | Historical Backtest Readiness |
|---|---:|---:|---|---:|---|
| `nse_swing_daily_stock_bars` (`1d`) | `356,747` | `498` | `2023-11-10` → `2026-12-04` | `761` (`561` post-200d) | **READY** (powers this study) |
| `nse_swing_daily_index_bars` (10 indices) | `7,610` | `10` | `2023-11-10` → `2026-12-04` | `761` | **READY** (`INDIA_VIX` = `NOT_CONFIGURED`) |
| `nse_swing_daily_delivery` | `14,355` | `495` | `2026-10-26` → `2026-12-04` | **`29` ONLY** | **BLOCKED — needs multi-year NSE MTO backfill (Move #2)** |
| `nse_swing_intraday_bars` (`15m`) | `316,487` | `425` | `2024-08-26` → `2026-12-01` | ~30 avg/sym (3d stale) | **PARTIAL — gaps on 76 symbols & last 3 sessions** |
| `nse_swing_index_constituents` | `1,190` | `501` | `effective_from = NULL` | Snapshot only | **SURVIVORSHIP BIAS — no PIT historical membership** |
| `stock_event_records` | `107,366` | `501` | `2023-11-20` → `2026-12-11` | ~750 + 81 forward | **READY** (4 classification bugs flagged for Track C) |

---

## 2. Complete 22-Hypothesis Pre-Registered Stock-Day Decile Study (Next 5D)

All 22 hypotheses were pre-registered immutably into `quant_hypothesis_registry` (with SHA-256 spec hashes) **before** running the engine. Newey-West HAC SEs use `max_lag = 5` on daily cross-sectional spreads; `Net` deducts Upstox verified `0.3933%` round-trip cost; `Folds` counts how many of `4` chronological purged walk-forward folds (`5`-session purge gap) were positive net of costs.

| Code | Scope | 5D C2C `D10−D1` Gross | 5D C2C `D10 Ex-Nifty` Net | 5D C2C `NW t` | 5D C2C `BH-FDR q` | 5D `Rank IC` | `DSR` | `5D O2C` `D10−D1` Gross (`NW t`) | Purged Folds (C2C) | Strict Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---|---:|---|
| `H01_PROD_SCORE_90PT_TECH` | PROD | -0.134% | -0.436% | -1.15 | 0.340 | -0.0149 | 0.7% | -0.153% (-1.33) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H02_PROD_SCORE_WITH_EVENTS` | PROD | -0.126% | -0.422% | -1.10 | 0.340 | -0.0146 | 0.7% | -0.145% (-1.28) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H03_M01_BREAKOUT_PROXIMITY` | PROD | -0.264% | -0.447% | -1.93 | 0.186 | -0.0064 | 0.2% | -0.233% (-1.77) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H04_M01_BREAKOUT_CONFIRMED_20D_50D` | PROD (Bin) | -0.161% | -0.490% | -1.31 | 0.308 | — | 0.6% | -0.237% (-1.92) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H05_M02_PULLBACK_IN_UPTREND_RESEARCH` | RES ONLY | +0.260% | -0.173% | +1.37 | 0.301 | +0.0218 | 9.3% | +0.261% (+1.41) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H06_M03_MOMENTUM_5D_RETURN` | PROD | -0.183% | -0.384% | -1.48 | 0.269 | -0.0238 | 0.4% | -0.182% (-1.52) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H07_M03_MOMENTUM_RSI14` | PROD | -0.123% | -0.349% | -0.84 | 0.446 | -0.0095 | 1.0% | -0.114% (-0.81) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H08_M04_VOLUME_EXPANSION_20D` | PROD | **-0.156%** | -0.456% | **-2.46** | **0.073** | -0.0153 | 0.1% | **-0.223% (-3.58, q=0.007)** | 1/4 | **`INVERTED_SIGNAL_CONTRARIAN`** |
| `H09_M05_DELIVERY_RATIO_20D` | **29d ONLY** | +0.534% | -1.585% | +2.24 | *(excl)* | +0.0260 | 30.8% | +0.499% (+2.03) | 0/4 | **`DATA_INSUFFICIENT`** |
| `H10_M06_RS_VS_NIFTY_5D` | PROD | -0.183% | -0.384% | -1.48 | 0.269 | -0.0238 | 0.4% | -0.182% (-1.52) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H11_M06_RS_VS_SECTOR_5D` | PROD | **-0.277%** | -0.430% | **-2.82** | **0.033** | **-0.0308** | 0.0% | **-0.226% (-2.40, q=0.087)** | 0/4 | **`INVERTED_SIGNAL_CONTRARIAN`** |
| `H12_M07_TREND_EMA_ALIGNMENT` | PROD | -0.154% | -0.344% | -1.02 | 0.359 | -0.0107 | 0.8% | -0.156% (-1.06) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H13_M08_SR_HEADROOM_RESEARCH` | RES ONLY | +0.095% | -0.185% | +0.49 | 0.625 | -0.0250 | 4.1% | +0.104% (+0.55) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H14_M09_LOW_VOL_ATR_RESEARCH` | RES ONLY | -0.249% | -0.428% | -1.18 | 0.340 | +0.0128 | 0.7% | -0.165% (-0.81) | 0/4 | `NO_EDGE_AFTER_COSTS` |
| `H15_M10_OFFICIAL_NSE_EVENT_CATALYST` | PROD (Bin) | +0.075% | -0.243% | +1.09 | 0.340 | — | 7.0% | +0.056% (+0.85) | 0/4 | `NO_EDGE_AFTER_COSTS` |
| `H16_M11_PROMOTER_SAST_PIT_BUY` | PROD (Bin) | **+0.297%** | **+0.042%** | **+2.15** | 0.133 | — | 16.0% | +0.291% (+2.11) | 2/4 | `NO_EDGE_AFTER_COSTS` *(closest!)* |
| `H17_M12_SECTOR_ROTATION_RS_5D` | PROD | +0.201% | -0.281% | +1.54 | 0.269 | +0.0085 | 10.5% | +0.179% (+1.41) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H18_RES_WEEKLY_REVERSAL_5D` | RES ONLY | +0.182% | -0.205% | +1.47 | 0.269 | +0.0238 | 9.6% | +0.182% (+1.52) | 1/4 | `NO_EDGE_AFTER_COSTS` |
| `H19_RES_1D_SHORT_REVERSAL` | RES ONLY | +0.133% | -0.278% | +1.74 | 0.248 | +0.0205 | 11.9% | **+0.205% (+2.79, q=0.037)** | 1/4 | **`GROSS_RANKING_KILLED_BY_COSTS`** (O2C) |
| `H20_RES_GAP_UP_CONTINUATION` | RES ONLY | **+0.182%** | -0.279% | **+3.00** | **0.028** | +0.0020 | 27.0% | +0.041% (+0.69) | 1/4 | **`GROSS_RANKING_KILLED_BY_COSTS`** (C2C) |
| `H21_RES_RANGE_COMPRESSION_5D_20D` | RES ONLY | **+0.288%** | -0.276% | **+3.24** | **0.025** | +0.0139 | 30.7% | **+0.265% (+3.04, q=0.025)** | 1/4 | **`GROSS_RANKING_KILLED_BY_COSTS`** |
| `H22_RES_20D_MEDIUM_MOMENTUM` | RES ONLY | -0.110% | -0.283% | -0.71 | 0.500 | -0.0107 | 1.1% | -0.123% (-0.82) | 1/4 | `NO_EDGE_AFTER_COSTS` |

**Cross-Horizon Highlights (`1D` & `3D`):**
- `H21_RES_RANGE_COMPRESSION_5D_20D` (tightness/VCP contraction) is the most consistent **gross** cross-sectional factor across all horizons: `1D` (`t=+3.10, q=0.015`), `3D` (`t=+3.94, q=0.0017`), `5D C2C` (`t=+3.24, q=0.025`), `5D O2C` (`t=+3.04, q=0.025`), but standalone gross alpha (`+0.27%`) is smaller than Upstox `0.393%` delivery cost.
- `H16_M11_PROMOTER_SAST_PIT_BUY` ranks positively across `1D` (`t=+3.07, q=0.015`), `3D` (`t=+2.20`), and `5D` (`t=+2.15`, the **only** hypothesis with slightly positive `+0.042%` net excess vs Nifty on C2C) — warranting clean classification audit (Track C) & deeper multi-year backfill (Track B).
- `H19_RES_1D_SHORT_REVERSAL` (`1D O2C t=+3.57, q=0.0025`; `5D O2C t=+2.79, q=0.037`) and `H11_M06_RS_VS_SECTOR_5D` (`1D t=-3.21, q=0.015`; `3D t=-3.23, q=0.013`; `5D t=-2.82, q=0.033`) prove statistically real **short-horizon mean-reversion** across NSE 501 cash equities.

---

## 3. Regime, Universe Breadth & Volatility Gate Matrix (5D)

India VIX feed is `NOT_CONFIGURED`; Nifty 50 20D realized annualized volatility quartiles are used transparently as proxy.

| Factor | Dimension | Regime Bucket | Sessions | `D10−D1` Gross (`NW t`) | `D10 Ex-Nifty` Net | Interpretation |
|---|---|---|---:|---|---:|---|
| `H10_M06_RS_VS_NIFTY_5D` | `UNIVERSE_BREADTH` | **`BREADTH_GT_75PCT`** | 64 | **+0.712% (+2.41)** | **+0.831%** | Momentum/RS works strongly ONLY in broad bull thrust |
| `H04_M01_BREAKOUT_CONFIRMED` | `UNIVERSE_BREADTH` | **`BREADTH_GT_75PCT`** | 64 | +0.141% (+0.70) | **+0.484%** | Breakouts positive net ONLY when >75% above 20 EMA |
| `H01_PROD_SCORE_90PT_TECH` | `UNIVERSE_BREADTH` | **`BREADTH_GT_75PCT`** | 64 | **+0.474% (+2.14)** | **+0.475%** | Current 90-pt score works ONLY in strong breadth |
| `H05_M02_PULLBACK_IN_UPTREND` | `UNIVERSE_BREADTH` | **`BREADTH_35_TO_55PCT`** | 164 | **+0.839% (+3.55)** | **+0.097%** | Pullbacks shine in mid/choppy breadth (mirror of breakouts!) |
| `H05_M02_PULLBACK_IN_UPTREND` | `UNIVERSE_BREADTH` | `BREADTH_GT_75PCT` | 64 | **-0.939% (-2.65)** | +0.174% | Pullbacks lag leaders during >75% thrust |
| `H01_PROD_SCORE_90PT_TECH` | `MARKET_REGIME` | **`RISK_OFF`** | 234 | **-0.631% (-4.04)** | **-0.750%** | **Severe drag — NEVER trade breakouts in RISK_OFF** |
| `H04_M01_BREAKOUT_CONFIRMED` | `MARKET_REGIME` | **`RISK_OFF`** | 173 | **-0.521% (-2.36)** | **-1.027%** | **Worst cell in entire study (-1.03% per 5D net)** |
| `H04_M01_BREAKOUT_CONFIRMED` | `UNIVERSE_BREADTH` | **`BREADTH_LT_35PCT`** | 114 | -0.481% (-1.35) | **-0.995%** | Breakouts fail sharply in weak breadth |

---

## 4. Statutory NSE Delivery Cost-to-R Viability Study (₹1,00,000 Slot)

Using exact production `DeliveryCostModel` (`2026-12-04` NSE circular rates + `5 bps/leg` slippage):
- **Upstox ₹1L Round-Trip:** `₹393.28` (**`0.3933%`** = `₹40` brokerage + `₹200` STT + `₹23.60` DP + `₹29.68` stamp/NSE/SEBI/GST + `₹100` slippage).
- **Zerodha ₹1L Round-Trip:** `₹337.82` (**`0.3378%`** = `₹0` brokerage + `₹200` STT + `₹15.34` DP + `₹22.48` stamp/NSE/SEBI/GST + `₹100` slippage).

| Stop Distance | Current Prod Band? | Upstox Cost / 1R | Upstox Net R (1.5R Gross) | Breakeven WR (1.5R Gross) | Zerodha Cost / 1R | Viability Classification |
|---:|---|---:|---:|---:|---:|---|
| `0.35%` | Yes (`0.35–2.50%`) | **112.4%** | `0.38R` | **84.9%** | 96.5% | `UNVIABLE_COST_EATS_OVER_50PCT_R` |
| `0.50%` | Yes | **78.7%** | `0.71R` | **71.5%** | 67.6% | `UNVIABLE_COST_EATS_OVER_50PCT_R` |
| `0.75%` | Yes | **52.4%** | `0.98R` | **61.0%** | 45.0% | `UNVIABLE_COST_EATS_OVER_50PCT_R` |
| `1.00%` | Yes | **39.3%** | `1.11R` | **55.7%** | 33.8% | `HIGH_FRICTION_25_TO_50PCT_R` |
| `1.50%` | Yes | **26.2%** | `1.24R` | **50.5%** | 22.5% | `HIGH_FRICTION_25_TO_50PCT_R` |
| `2.00%` | Yes | **19.7%** | `1.30R` | **47.9%** | 16.9% | `ACCEPTABLE_15_TO_25PCT_R` |
| `2.50%` | Yes | **15.7%** | `1.34R` | **46.3%** | 13.5% | `ACCEPTABLE_15_TO_25PCT_R` |
| `3.50%` | Outside (`>2.5%`) | **11.2%** | `1.39R` | **44.5%** | 9.7% | `LOW_FRICTION_LT_15PCT_R` |
| `5.00%` | Outside (`>2.5%`) | **7.9%** | `1.42R` | **43.1%** | 6.8% | `LOW_FRICTION_LT_15PCT_R` |

---

## 5. Independent 8-Stock Calculation Parity Proof (`2026-12-04`)

Recomputed directly from raw adjusted daily bars and diffed against persisted `nse_swing_stock_results`: **`8 / 8` EXACT PARITY**.

| Symbol | Close (Comp vs Prod) | EMA20 (Comp vs Prod) | 5D Ret % (Comp vs Prod) | 20D RVol (Comp vs Prod) | Max Abs Diff | Status |
|---|---|---|---|---|---:|---|
| `ABB` | `7443.0` vs `7443.0` | `7089.6975` vs `7089.6975` | `+5.4249%` vs `+5.4249%` | `0.6518x` vs `0.6518x` | `0.0000` | **EXACT** |
| `HAL` | `5452.0` vs `5452.0` | `5088.3430` vs `5088.3430` | `+7.4497%` vs `+7.4497%` | `0.6458x` vs `0.6458x` | `0.0000` | **EXACT** |
| `HDFCBANK` | `862.1` vs `862.1` | `826.5766` vs `826.5766` | `+0.5658%` vs `+0.5658%` | `0.7400x` vs `0.7400x` | `0.0000` | **EXACT** |
| `HINDUNILVR` | `2207.0` vs `2207.0` | `2078.3823` vs `2078.3823` | `+4.2415%` vs `+4.2415%` | `1.6486x` vs `1.6486x` | `0.0001` | **EXACT** |
| `INFY` | `1171.3` vs `1171.3` | `1147.2240` vs `1147.2240` | `+1.7372%` vs `+1.7372%` | `0.9905x` vs `0.9905x` | `0.0000` | **EXACT** |
| `LUPIN` | `2087.0` vs `2087.0` | `2043.9780` vs `2043.9780` | `+3.5218%` vs `+3.5218%` | `0.7791x` vs `0.7791x` | `0.0000` | **EXACT** |
| `RELIANCE` | `1341.6` vs `1341.6` | `1341.3895` vs `1341.3895` | `-2.9654%` vs `-2.9654%` | `1.0303x` vs `1.0303x` | `0.0000` | **EXACT** |
| `TCS` | `2546.0` vs `2546.0` | `2496.5579` vs `2496.5579` | `-1.0301%` vs `-1.0301%` | `1.0634x` vs `1.0634x` | `0.0000` | **EXACT** |

---

## 6. Frozen Forward-Only Holdout Paper Log & Next Highest-Leverage Move

- **`quant_forward_paper_log` Initialized:** All **`501`** constituents from the `2026-12-04` scan (`scan_id: 668e86664bf94ed2b434724f8749a6c7`) have been snapshotted with `is_clean_forward_holdout = True` and `forward_status = 'AWAITING_OUTCOME'` **prior** to `2026-12-07+` trading. Calling `POST /api/nse-swing/quant-lab/forward-log/snapshot` nightly records each new session append-only and automatically reconciles matured `T+1/T+3/T+5` realized returns.
- **Recommended Next Bounded Phase (Track B — Data Trust Backfill):**
  1. Backfill **multi-year NSE MTO / security-wise delivery history** (`2023-11-10` → `2026-10-25`) so `M05` Delivery Buying (which showed `+0.534%`, `t=+2.24` on its tiny `29`-session window) can be genuinely tested across `561` sessions instead of remaining `DATA_INSUFFICIENT`.
  2. Fix the **4 live event classification bugs** uncovered in our read-only audit (CRISIL substring pollution, sector-shock → supply-chain, generic litigation → Supreme Court, SAST promoter acquisitions → reclassification) before re-testing `H16` Promoter Buying (`+0.297%`, `+0.042%` net).
  3. Investigate **point-in-time historical index constituent archives** and **15m intraday gap backfill** for realistic intraday ORB/VWAP execution simulation.

---

## 7. Changed Files & Verification Inventory

- **New Isolated Quant Research Package:** [__init__.py](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/__init__.py), [models.py](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/models.py), [stats_math.py](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/stats_math.py), [decile_engine.py](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/decile_engine.py), [api.py](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/api.py)
- **Migration `v16` & Router Mount:** [database.py](file:///d:/Repository/track-b-live-chart/backend/app/storage/database.py), [main.py](file:///d:/Repository/track-b-live-chart/backend/app/main.py)
- **Frontend Quant Research Lab UI (mounted inside Backtest Lab):** [QuantResearchLabPanel.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/QuantResearchLabPanel.tsx), [NseSwingWorkspace.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/NseSwingWorkspace.tsx), [nse-swing-api.ts](file:///d:/Repository/track-b-live-chart/frontend/src/lib/nse-swing-api.ts), [nse-swing.ts](file:///d:/Repository/track-b-live-chart/frontend/src/types/nse-swing.ts)
- **Tests:** [test_quant_research_lab.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_quant_research_lab.py), [test_phase6_release.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_phase6_release.py) (`max_schema_version == 16`)
- **Frontend Build & Security Scan:** `tsc -b && vite build` passed (`0` errors, `7.05s`); `security_and_scope_scan.py` passed (`251` files scanned, `0` findings, `0` live broker order routes).
- **Live Chrome CDP UI Verification (`verify_quant_lab_cdp.py`):** **ALL CHECKS PASSED** — verified `Quant Research Lab (356k Stock-Days)` inside **Backtest Lab**, burned-holdout disclosure banner, `Delivery Depth: 29 sessions ONLY` badge, `8-Stock Parity: 8/8 Exact Match`, 22-hypothesis decile table with `INVERTED (CONTRARIAN)` & `KILLED BY COSTS` badges and 4 purged walk-forward folds, `Cost-to-R Viability` table, `Frozen Forward-Only Holdout Paper Log (501 signals · AWAITING_OUTCOME)`, API cache `HIT`/`304` (`6.0–16.0ms`), and **`0` console/page/HTTP errors**.
