# Phase E1 — `1–5D` Swing Strategy Zoo, Exit Ablations & Combination Report

- **Generated (UTC):** `2026-12-19T10:03:57.197035+00:00`
- **Canonical Profile:** `SWING_CNC_1_TO_5_SESSIONS` (All runs strictly `1–5` NSE sessions, CNC delivery, long-only cash equity)
- **Broker Profile:** `ZERODHA` CNC (with `Cost×2 & Slippage×2` stress test on every run)
- **Strategy Zoo + Exit Ablations + Quarantined `5D` Grid Runs:** `15`
- **Pairwise & 3-Feature Swing Combinations Tested:** `10` (correlated features preserved, never deleted; Jaccard overlap & incremental value vs best standalone parent logged)
- **Candidates Passing ALL Locked `RF_GATES_V1_STRICT` Gates:** `0` -> **`NO_VALIDATED_SWING_TRADING_EDGE`**

---

## 1. Complete `1–5D` Swing Strategy Zoo & Exit-Variant Ablations (Sorted by Excess vs Placebo Net)

| Strategy | Scope Category | Hold | Trades | Win % | Gross / Tr | Net / Tr | Excess vs PL (Net) | Cost×2 | Net Ret | Max DD | NW t | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `[Swing 5D] 12-1M Momentum Predictor -> 5D Hold (-4% Stop, ZERODHA)` | `SWING_1_TO_5D` | 5D | 552 | 35.5% | +0.374% | -0.106% | **-0.006%** | -0.624% | -5.17% | 39.9% | -0.03 | `REJECTED_KILLED_BY_COSTS` |
| `[Exit Ablation] 20D RS: Pure 3-Session Time Exit (-4% Stop) (ZERODHA)` | `SWING_1_TO_5D` | 3D | 1354 | 34.8% | -0.083% | -0.624% | **-0.051%** | -1.429% | -70.93% | 76.6% | -3.64 | `REJECTED_NO_EDGE` |
| `[Swing 5D] 3 Red Days Pullback (>200 EMA, +4.5%/-4%, ZERODHA)` | `SWING_1_TO_5D` | 5D | 972 | 46.5% | +0.158% | -0.364% | **-0.264%** | -0.921% | -39.34% | 49.7% | -2.72 | `REJECTED_KILLED_BY_COSTS` |
| `[Swing 5D] Post-Earnings Results Surge (T+1..T+5, ZERODHA)` | `SWING_1_TO_5D` | 5D | 419 | 39.1% | +0.174% | -0.374% | **-0.274%** | -0.994% | -21.25% | 24.9% | -1.03 | `REJECTED_KILLED_BY_COSTS` |
| `[Swing 5D] 5D/20D Range Compression + Delivery >=1.5x (ZERODHA)` | `SWING_1_TO_5D` | 5D | 681 | 41.9% | +0.129% | -0.404% | **-0.303%** | -0.976% | -33.58% | 40.6% | -2.80 | `REJECTED_NO_EDGE` |
| `[Exp Grid 5D] Multi-Tranche -4%/+4% Ladder (>200 EMA, 5D Cap, ZERODHA)` | `EXPERIMENTAL_GRID_SWING` | 5D | 533 | 52.0% | +0.087% | -0.480% | **-0.379%** | -1.135% | -20.42% | 22.4% | -1.88 | `REJECTED_NO_EDGE` |
| `[Swing 5D] Connors RSI(2)<10 (>200 EMA, Exit >5 EMA, ZERODHA)` | `SWING_1_TO_5D` | 5D | 850 | 49.1% | +0.065% | -0.489% | **-0.388%** | -1.095% | -34.63% | 40.5% | -2.36 | `REJECTED_NO_EDGE` |
| `[Swing 5D] 20D RS Leader + Top-3 Sector Rotation (ZERODHA)` | `SWING_1_TO_5D` | 5D | 919 | 33.6% | -0.065% | -0.672% | **-0.572%** | -1.321% | -54.01% | 65.2% | -2.29 | `REJECTED_NO_EDGE` |
| `[Swing 5D] Delivery >=1.5x + Bullish EMA Stack (ZERODHA)` | `SWING_1_TO_5D` | 5D | 518 | 38.8% | -0.138% | -0.676% | **-0.575%** | -1.239% | -38.05% | 45.1% | -1.89 | `REJECTED_NO_EDGE` |
| `[Exit Ablation] 20D RS: Signal-Reversal Close < 5 EMA (5D) (ZERODHA)` | `SWING_1_TO_5D` | 5D | 1262 | 31.3% | +0.010% | -0.684% | **-0.584%** | -1.347% | -59.65% | 66.6% | -2.84 | `REJECTED_NO_EDGE` |
| `[Swing 5D] Strong-Breadth Regime (>=60%) + 20D RS Leader (ZERODHA)` | `SWING_1_TO_5D` | 5D | 424 | 30.2% | -0.186% | -0.699% | **-0.598%** | -1.112% | -33.23% | 41.0% | -3.46 | `REJECTED_NO_EDGE` |
| `[Exp Grid 5D] -5% Dip / +4% Sell / -5% Stop (5D Cap, ZERODHA)` | `EXPERIMENTAL_GRID_SWING` | 5D | 1813 | 49.4% | -0.212% | -0.797% | **-0.697%** | -1.798% | -80.50% | 82.5% | -5.11 | `REJECTED_NO_EDGE` |
| `[Exit Ablation] 20D RS: Fixed +4% Target / -3% Stop (5D) (ZERODHA)` | `SWING_1_TO_5D` | 5D | 1878 | 38.7% | -0.258% | -0.904% | **-0.803%** | -5.056% | -90.96% | 91.0% | -7.55 | `REJECTED_NO_EDGE` |
| `[Swing 5D] 20D Breakout + 2x Volume (+6%/-3%, ZERODHA)` | `SWING_1_TO_5D` | 5D | 1239 | 31.3% | -0.381% | -1.001% | **-0.900%** | -2.017% | -83.38% | 83.5% | -6.31 | `REJECTED_NO_EDGE` |
| `[Swing 5D] Promoter Open-Market Buy + Liquid Shield (ZERODHA)` | `SWING_1_TO_5D` | 5D | 8 | 37.5% | -0.882% | -1.493% | **-1.393%** | -2.105% | -1.76% | 1.9% | -3.94 | `REJECTED_NO_EDGE` |

> **Exit-Variant Ablation Note:** Rows tagged `[Exit Ablation]` evaluate **identical entry signals** (`RS_NIFTY_20D_OUTPERF`) across three exit policies strictly within `<= 5` sessions: (1) Pure 3-session time exit with `-4%` stop, (2) Signal-reversal exit (`close < 5 EMA`, capped at 5D), and (3) Fixed `+4%` target / `-3%` stop capped at 5D.
> **Quarantined Grid Note:** `[Exp Grid 5D]` rows test `-X%/+Y%` mechanical dip-buying strictly capped at `5` sessions CNC under `EXPERIMENTAL_GRID_SWING` (`SURVIVORSHIP_UPPER_BOUND`) — never overriding production no-averaging-down rules.

---

## 2. Pairwise (2F) & 3-Feature (3F) `1–5D` Swing Combinations (With Jaccard Overlap & Incremental Value)

| Feature Combination | Arity | Hold | Trades | Jaccard Overlap | Net / Tr | Excess vs PL (Net) | Δ Net vs Best Parent | Cost×2 | NW t | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `MR_3_RED_DAYS_UPTREND + DELIV_RATIO_1_5X + EXEC_LIQUIDITY_AND_NO_BAD_EVENT` | 3F | 5D | 90 | 0.018 | -0.260% | **-0.160%** | -0.251% | -0.796% | -0.61 | `REJECTED_KILLED_BY_COSTS` |
| `MR_DROP_5PCT_FROM_20D_HIGH + DELIV_STEALTH_ABSORPTION` | 2F | 5D | 782 | 0.012 | -0.379% | **-0.279%** | -0.329% | -0.984% | -2.16 | `REJECTED_KILLED_BY_COSTS` |
| `COMP_5D_20D_RANGE + RS_NIFTY_20D_OUTPERF` | 2F | 5D | 1156 | 0.343 | -0.381% | **-0.280%** | -0.571% | -0.989% | -1.55 | `REJECTED_NO_EDGE` |
| `COMP_5D_20D_RANGE + RS_NIFTY_20D_OUTPERF + REGIME_BREADTH_STRONG_60` | 3F | 5D | 490 | 0.343 | -0.513% | **-0.413%** | -0.704% | -0.993% | -2.10 | `REJECTED_NO_EDGE` |
| `TREND_DIST_EMA20_TIGHT + DELIV_3D_PERSISTENCE` | 2F | 5D | 541 | 0.040 | -0.517% | **-0.417%** | -0.323% | -1.049% | -2.57 | `REJECTED_NO_EDGE` |
| `TREND_DIST_EMA20_TIGHT + SECTOR_TOP3_RS_LEADER + EXEC_LIQUIDITY_AND_NO_BAD_EVENT` | 3F | 5D | 542 | 0.039 | -0.527% | **-0.426%** | -0.517% | -1.074% | -2.74 | `REJECTED_NO_EDGE` |
| `MOM_12_1M_CLASSIC + RET_1D_SHARP_DROP_3PCT` | 2F | 5D | 541 | 0.041 | -0.602% | **-0.501%** | -0.762% | -1.110% | -2.84 | `REJECTED_NO_EDGE` |
| `MR_RSI2_BELOW_10_UPTREND + DELIV_RATIO_1_5X` | 2F | 5D | 315 | 0.023 | -0.643% | **-0.542%** | -0.301% | -1.191% | -3.69 | `REJECTED_NO_EDGE` |
| `BRK_52W_HIGH_PROXIMITY + DELIV_HIGH_ABS_65PCT` | 2F | 5D | 261 | 0.023 | -0.711% | **-0.611%** | -0.691% | -1.179% | -3.32 | `REJECTED_NO_EDGE` |
| `MOM_12_1M_CLASSIC + DELIV_RATIO_1_5X + REGIME_BREADTH_STRONG_60` | 3F | 5D | 105 | 0.017 | -0.973% | **-0.873%** | -1.134% | -1.496% | -1.92 | `REJECTED_NO_EDGE` |
