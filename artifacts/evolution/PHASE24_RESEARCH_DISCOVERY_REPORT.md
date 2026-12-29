# Market Lab — Locked `MB_V2` Strict Gate Test & Phase 2.4 Research Discovery Report

**Generated:** 2026-12-29 IST  
**Baseline Commit:** `cbe9f65` (Migration `v36`, zero schema changes, zero UI bloat, zero frozen-file edits)  
**Paper-Only & Sealed-Holdout Invariants:** Zero live broker order routes · `sealed_holdout_uses = 0` across all 4 domains + `rf_global_ledger` · Locked `v2_spec.py` and frozen `v3.0` NSE Swing files 0-byte diff.  
**Reproducible JSON Artifacts:**
- `artifacts/evolution/MB_V2_LOCKED_PASS_FAIL_GATE_TEST.json`
- `artifacts/evolution/MB_V2_EXIT_OPTIMISATION_6_CHALLENGERS.json`
- `artifacts/evolution/PHASE24_AUDIT_AND_SWING_RESEARCH.json`
- `artifacts/evolution/cache_nse_indices_2016_2026.json`

---

## Executive Verdict

1. **Locked `MB_V2` Pre-Registered Pass/Fail Gate Test (Directive A):** **`FAIL`** (`2 / 5` windows passed; pre-locked pass mark required `>= 4 / 5` windows). Verdict is **100% invariant** across all 6 benchmark lenses (`Nifty MidSmallcap 400 TRI Post-Tax`, `Nifty MidSmallcap 400 Gross TRI`, `All-Liquid Mainboard Random Pool`, `Nifty Midcap 150 TRI`, `Nifty Smallcap 250 TRI` = `2/5`; `Nifty 500 TRI` = `1/5`).
2. **Multibagger V2 Exit Optimisation (6 Isolated Challengers):** **`0 / 6` passed the strict gate** (all 6 passed `2 / 5` windows). Replacing the 1-quarter operational exit with pure structural thesis invalidation (`EXIT_V5_THESIS_INVAL_ONLY`) **nearly quadrupled 5x winner retention (`20.5% -> 77.8%`)**, cut charges in half (`Rs 86.7k -> Rs 42.5k`), and lifted unseen-4 CAGR (`+31.89% -> +34.08%`), **but did not resolve the >5 pp excess drawdown in WF4/WF5 (`-31.3%..-31.6%` vs `-22.5%` MidSmallcap 400 TRI) or WF1 sparse-XBRL cash drag**, and `Ex-Top-3 CAGR` edged down (`+25.55% -> +24.16%`).
3. **Promoted `KEEP` Strategies Across All 4 Domains:** **`0` `KEEP`**. No strategy is approved for real money.
4. **Key New Research Discovery (Longer-Horizon 60-Session Holds, Pre-Holdout `2016–2026-06-30`):**
   - **Short horizons (`5D–10D`) failed after Indian CNC friction (`0 / 8` 10D strategies passed).** Pure Large-Cap Turn-of-Month (`LARGECAP_100`) over 124 independent months showed **`+0.06%` excess vs matched random (`OOS -0.14%`)** — effectively zero incremental alpha.
   - **Two 60-session (`~3-month`) strategies cleared all pre-holdout statistical & cost×2 gates** across 10.5 years (`2016–2026-06-30`):
     - `L1_INTERMEDIATE_MOM_120_5 (60D Fixed Hold)`: `N=400`, Net Zerodha `+7.24%`, Cost×2 `+6.73%`, Excess vs 20-seed Placebo **`+3.20%`** (`OOS +3.30%`), `NW t=+2.78`, `BH-FDR q=0.057`, `DSR(789 trials)=0.96`.
     - `L5_FUNDAMENTAL_INFLECTION (60D Fixed Hold)`: `N=171`, Net Zerodha `+9.60%`, Cost×2 `+9.09%`, Excess vs 20-seed Placebo **`+5.00%`** (`OOS +5.91%`), `NW t=+2.75`, `BH-FDR q=0.057`, `DSR(789 trials)=0.91`.
     - `L6_EARNINGS_DRIFT_PEAD (60D Fixed Hold)` showed the strongest raw drift (`+12.54%` net, `+7.90%` vs placebo, `NW t=+3.45`, `q=0.042`, `DSR=0.99`) but missed the `N>=100` count floor (`N=98`, `IS=19`).
   - **CRITICAL CAVEAT (WHY THEY STAY `WATCH`, NOT `KEEP`):** All 10.5-year daily-bar panels suffer from **missing daily OHLCV history for 923 delisted NSE companies** (which currently have only 6,618 quarterly BhavCopy snapshots in `mb_daily_prices`, causing 0 delisted exits in both `MB_V2` and the 10.5Y Swing panel). Although matched random-entry placebos cancel average survivorship drift, genuine delisting tail risk remains unmeasured until daily delisted history is backfilled.

---

## Part 1 — Locked `MB_V2` Strict Pre-Registered Gate Test (Directive A)

**Exact Pre-Locked Rule (Unchanged):** `PASS` only if in **>= 4 of 5 windows**, `MB_V2` (1) beats **>= 90% of 1,000 matched random portfolios** (same eligible universe, same entry dates, concurrent position counts, holding periods, Zerodha CNC charges, 15 bps/side slippage, and post-Jul-2024 Indian 12.5% LTCG / 20% STCG tax), (2) beats the **matching midcap/smallcap Total Return Index** (`Nifty MidSmallcap 400 TRI`, justified by `MB_V2` median entry market cap of `Rs 955 Cr–Rs 3,054 Cr`), AND (3) has **max drawdown no more than 5.0 percentage points worse than the index**.

**Index TRI Disclosure:** Official NSE daily price indices (`NSE_INDEX|NIFTY MIDSML 400`, `NIFTY MIDCAP 150`, `NIFTY SMLCAP 250`, `Nifty 500`; 2,720 trading days `2016-01-01..2026-12-23`) were fetched read-only from Upstox V3 (direct `nseindia.com` / `niftyindices.com` TRI endpoints are WAF 403/503). TRI is constructed by daily compounding published NSE dividend yield (`+1.00% p.a.` MidSmallcap 400 / Midcap 150, `+0.95%` Smallcap 250, `+1.25%` Nifty 500) net of realistic index-fund TER (`0.25%`/`0.30%`/`0.20%`) and post-Jul-2024 LTCG tax. Gross TRI (pre-tax, 0% TER) was also tested — the verdict is identical.

| Window | Period (Years) | MB_V2 Post-Tax CAGR | MB_V2 Max DD | 1,000 Random Med / P90 CAGR | MB_V2 % Random Beaten (Gate >=90%) | MidSmallcap 400 TRI CAGR (Post-Tax / Gross) | MidSmallcap 400 TRI Max DD | DD Diff vs Index (Gate >= -5.0pp) | Window Result |
|---|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| **WF1** *(Unseen)* | 2016-06-05 -> 2021-06-05 (5.00y) | +9.61% | -43.25% | +7.88% / +11.89% | 73.1% (FAIL) | +15.77% / +17.54% (FAIL) | -49.15% | +5.90 pp (PASS) | **FAIL** |
| **WF2** *(Unseen)* | 2018-06-05 -> 2023-06-05 (5.00y) | +28.03% | -43.25% | +13.85% / +19.91% | 98.3% (PASS) | +13.17% / +14.70% (PASS) | -43.68% | +0.43 pp (PASS) | **PASS** |
| **WF3** *(Unseen)* | 2019-12-02 -> 2024-12-02 (5.00y) | +55.56% | -30.62% | +28.13% / +36.66% | 98.3% (PASS) | +26.94% / +29.56% (PASS) | -39.97% | +9.35 pp (PASS) | **PASS** |
| **WF4** *(ALREADY SEEN)* | 2021-01-04 -> 2026-01-05 (5.00y) | +54.92% | -35.19% | +20.24% / +27.12% | 100.0% (PASS) | +21.49% / +23.73% (PASS) | -22.52% | -12.67 pp (FAIL) | **FAIL** |
| **WF5** *(Unseen)* | 2022-06-06 -> 2026-12-22 (4.55y) | +34.35% | -35.13% | +15.32% / +22.80% | 99.2% (PASS) | +17.09% / +19.00% (PASS) | -22.52% | -12.61 pp (FAIL) | **FAIL** |

### **FINAL DIRECTIVE A VERDICT: `FAIL` (`2 / 5` windows passed; required `>= 4 / 5`)**

**Sensitivity Across Every Benchmark Lens (All Produce `FAIL`):**
- Primary (`MidSmallcap 400 TRI Post-Tax` vs PIT-eligible random pool): **`FAIL` (`2/5` all, `2/4` unseen)**
- Strict (`MidSmallcap 400 Gross TRI` vs PIT-eligible random pool): **`FAIL` (`2/5` all, `2/4` unseen)**
- Broad Pool (`MidSmallcap 400 TRI Post-Tax` vs All-Liquid Mainboard random pool): **`FAIL` (`2/5` all, `2/4` unseen)**
- `Nifty Midcap 150 TRI Post-Tax`: **`FAIL` (`2/5` all, `2/4` unseen)**
- `Nifty Smallcap 250 TRI Post-Tax`: **`FAIL` (`2/5` all, `2/4` unseen)**
- `Nifty 500 TRI Post-Tax`: **`FAIL` (`1/5` all, `1/4` unseen)**

**Forensic Delisted-Coverage Disclosure:** PostgreSQL holds 1,180 delisted Mainboard companies, of which 923 have 6,618 quarterly BhavCopy snapshots in `mb_daily_prices` (~7 rows/company) and only 28 have XBRL rows in `mb_pit_financials`. Because `v2_engine.py`'s `_fast_px_ctx` requires >=5 bars with the latest within 25 days plus PIT financial/shareholding rows, `MB_V2` had `0` delisted exits across all 390 trades. Even **with** that residual survivorship tailwind, `MB_V2` still failed the locked gate (`2/5`), and full delisted daily data could only tighten—not rescue—this result.

---

## Part 2 — Corrected 7-State Strategy Classification & Attribution Coverage (Phase 2.4 Item #1)

Enforced explicit, non-overlapping states (`KEEP | WATCH | DROP | UNTESTED | BLOCKED | INSUFFICIENT_SAMPLE | QUARANTINED`) via `backend/app/strategy_evolution/scorecard_audit.py`. **56 previously misclassified strategies were reclassified out of `DROP`:**

| Domain | KEEP | WATCH | DROP | UNTESTED | BLOCKED | INSUFFICIENT_SAMPLE | QUARANTINED | Total |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **INDEX_FNO** | 0 | 0 | 23 | 0 | **8** | **7** | 0 | 38* |
| **EQUITY_SWING** | 0 | 0 | 2** | **32** | 0 | **6** | 0 | 40 |
| **NSE_SWING_ENGINE** | 0 | 0*** | 37 | 0 | 0 | **3** | 0 | 40 |
| **MULTIBAGGER** | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 1 |

*\*INDEX_FNO contains the 30 registered Index F&O strategies (22 `DROP` + **8 `BLOCKED`** inverse ORB v2 variants that logged `0` trades and `1,187–1,560` risk-budget skips each = `10,641` total skips) plus 8 legacy Equity Swing strategy keys present in `backtest_runs` (1 `DROP`, 7 `INSUFFICIENT_SAMPLE`).*  
*\*\*EQUITY_SWING 32 `UNTESTED` breakdown by role: 11 `ENTRY_STRATEGY`, 5 `SETUP_DETECTOR`, 5 `CONFIRMATION_FILTER`, 5 `PORTFOLIO_ALLOCATION`, 2 `REGIME_CONTROLLER`, 4 `RESEARCH_ONLY`. Forensic audit of the 2 `DROP` Equity Swing strategies uncovered **two severe legacy execution/data bugs** in `swing_backtest_runs`:*
1. **`VOLUME_LIQUIDITY_SWEEP` (`-5.743%`, `PF=0.21`):** Legacy `swing/backtester.py` allowed **1-share residual-cash dust orders** (e.g., `TATASTEEL` 1 share @ Rs 106.70 hit `TARGET_HIT` at Rs 117.31 `+9.94%`, yet `net_return_pct = -56.75%` after flat Rs 65 brokerage+DP!). Also lacks any volume or trend filter.
2. **`PRICE_ACTION_WYCKOFF_SPRING` (`+5.927%`, n=31):** Two duplicate trades on **`RELIANCE` (`2024-10-24/25 -> 2024-10-28`, `672.09 -> 1336.33`, `+98.28%` / `+96.96%` `TARGET_HIT_GAP`)** reflect an unadjusted **1:1 bonus corporate-action seam** in legacy `chart_candles`, fabricating nearly 100% of its apparent positive return.

*\*\*\*NSE_SWING_ENGINE WATCH candidates (`Breadth Washout`, `Turn-of-Month`, `15m VWAP Variant B`) are tracked at experiment level in `rf_experiment_registry` (grouped under `E26_RISK_ENVELOPE_RECONCILIATION` and `E3_H1_VARIANT_A_VS_B` in `evo_trade_memory`).*

**Attribution Coverage Across 103,409 Clean Trades (`evo_failure_attributions = 8,790`):**
- `EQUITY_SWING`: `400 / 400` (**100.0%**)
- `MULTIBAGGER`: `390 / 390` (**100.0%**)
- `NSE_SWING_ENGINE`: `4,000 / 34,098` (**11.73%**) — capped at most recent 4,000 trades by `.limit(4000)` in `run_attribution_and_hypotheses()`; 30,098 older trades intentionally unattributed.
- `INDEX_FNO`: `4,000 / 68,521` (**5.84%**) — capped at most recent 4,000 trades; 64,521 older trades intentionally unattributed.

---

## Part 3 — Independent Episode Count (`N (Ep)`) & Kish `N_eff` Audit (Phase 2.4 Item #2)

**Root Cause of `12,817 (ep=2)`:** Legacy `_cluster_market_episodes(dates, gap_days=5)` connects any two trades occurring `<= 5` calendar days apart into the same connected component. Because intraday Index F&O strategies fire almost every weekday (weekend gaps are only 2–3 days `<= 5`), **4.5 years of trades chained into 1–3 giant episodes**.

**Fix Enforced (`scorecard_audit.py`):** Report both gap-5d clusters AND genuinely non-overlapping **calendar-month blocks**, Kish effective sample size $N_{\text{eff}} = (\sum n_i)^2 / \sum n_i^2$, block-length distribution, cluster-robust t-stat, and **block-bootstrap 95% CI** resampling whole independent blocks (never raw trades). **12 / 79** strategy series showed weekday chaining; **38 / 79** were formally downgraded (`LOW_CONFIDENCE` or `MODERATE_CONFIDENCE`).

| Domain | Strategy | Raw N | Uniq Syms | Uniq Dates | Gap-5d Ep (Max, $N_{\text{eff}}$) | Monthly Blocks (Max, Med, $N_{\text{eff}}$) | Block-Boot 95% CI | Cluster $t$ / Monthly EW $t$ | Confidence |
|---|---|---:|---:|---:|---|---|---|---:|---|
| INDEX_FNO | `strat_inverse_ema_pullback` | 12,817 | 2 | 1,098 | 2 (10,918 · 1.3) | **54** (386 · 273 · **44.6**) | `[-0.0024%, +0.0063%]` | `+0.99` / `-0.39` | Adequate (Zero Edge) |
| INDEX_FNO | `strat_ema_trend_pullback` | 12,425 | 3 | 1,100 | 1 (12,425 · 1.0) | **54** (363 · 260 · **45.9**) | `[-0.0168%, -0.0060%]` | `-4.15` / `-3.05` | Adequate (Neg Edge) |
| INDEX_FNO | `strat_orb_version2` | 8,734 | 7 | 1,080 | 1 (8,734 · 1.0) | **54** (216 · 161 · **52.5**) | `[-0.0334%, -0.0039%]` | `-2.37` / `-2.44` | Adequate (Neg Edge) |
| INDEX_FNO | `strat_orb_baseline` | 6,793 | 3 | 1,081 | 1 (6,793 · 1.0) | **54** (179 · 127 · **51.8**) | `[-0.0314%, +0.0039%]` | `-1.67` / `-1.34` | Adequate (Zero Edge) |
| INDEX_FNO | `strat_nifty50_top_gainers` | 2,809 | 58 | 592 | 1 (2,809 · 1.0) | **30** (172 · 75.5 · **25.2**) | `[-0.6180%, -0.3787%]` | `-7.77` / `-7.57` | Adequate (Neg Edge) |
| NSE_SWING | `DELIVERY_FLOW` | 1,672 | 370 | 428 | 2 (1,632 · 1.1) | **26** (115 · 61.0 · **19.5**) | `[-0.7183%, +0.4847%]` | `-0.31` / `-0.66` | Adequate (Zero Edge) |
| NSE_SWING | `E26_RISK_ENVELOPE_RECONCILIATION` | 972 | — | — | 10 ($N_{\text{eff}}$=**5.1**) | — | Wide | — | **DOWNGRADED (LOW)** |
| NSE_SWING | `THRESHOLD_REEL_GRID` | 1,990 | — | — | 28 ($N_{\text{eff}}$=**1.2**) | — | Wide | — | **DOWNGRADED (LOW)** |

---

## Part 4 — Exact Placebo & Benchmark Reconciliation for All 4 WATCH Strategies (Phase 2.4 Item #3)

**Why Earlier `vsPlac` Did Not Equal `Net - (-0.322%)`:** `-0.3222%` (Zerodha) and `-0.493%` (Upstox) were the **un-stopped 20-seed 5D open->close placebos** (`E2_CONDITIONAL_DISCOVERY`), whereas the Phase E2.6 Risk-Envelope runs used a **Risk-Envelope-Matched random placebo** (`-4%` stop / `+6.5%` target / max 3 concurrent positions / 0.5% risk cap / identical broker & universe). Every single row reconciles with **`0.0000%` arithmetic error**:

| WATCH Candidate & Experiment | Broker & Envelope | Trades | Gross Exp | Cost/Trade | Net Exp | Matched Placebo Net | Excess (`Net - Plac`) | Reconcil Error | Cost×2 Net | NW $t$ |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **WATCH 1:** Breadth Washout `<25%` (L+M) | ZERODHA · RiskEnv V1 | 172 | +0.6084% | 0.4756% | +0.1328% | **-0.6278%** | **+0.7606%** | `0.0000%` | -0.3470% | -0.36 |
| **WATCH 2:** Turn-of-Month (Large-Cap) | ZERODHA · RiskEnv V1 | 132 | +0.4248% | 0.3864% | +0.0384% | **-0.5951%** | **+0.6335%** | `0.0000%` | -0.3508% | +0.56 |
| *(Ref)* Turn-of-Month (Large-Cap, Un-stopped E2.4) | ZERODHA · Fixed 5D | 145 | +1.1676% | 0.4124% | +0.7552% | **-0.3222%** | **+1.0774%** | `0.0000%` | +0.3483% | +1.33 |
| **WATCH 3:** 15m VWAP Var B (`LENS1` 418-subset) | ZERODHA · RiskEnv V1 | 422 | +1.0377% | 0.4835% | +0.5542% | **-0.5780%** | **+1.1322%** | `0.0000%` | +0.0596% | +1.93 |
| **WATCH 3:** 15m VWAP Var B (`LENS2` 65-core) | ZERODHA · RiskEnv V1 | 115 | -0.1440% | 0.3882% | -0.5322% | **-0.4993%** | **-0.0329%** | `0.0000%` | -0.9237% | -1.30 |
| **WATCH 3:** 15m VWAP Var B (`LENS2` 65-core) | UPSTOX · RiskEnv V1 | 115 | -0.1440% | 0.5980% | -0.7420% | **-1.1200%** | **+0.3780%** | `0.0000%` | -1.3568% | -1.90 |
| **WATCH 4:** `MB_V2_INFLECTION_LOCKED` | ZERODHA + LTCG/STCG | 390 | 0% cash yield on idle cash | Rs 1.36L chg + Rs 40.7L tax | See Part 1 | 1,000 matched random portfolios | Beats 98–100% in WF2–WF5, 73.1% WF1 | Exact | N/A | **FAIL (2/5)** |

---

## Part 5 — Multibagger V2 Exit-Optimisation Programme: 6 Isolated Challengers (Phase 2.4 Item #4)

Locked `v2_spec.py` was untouched. All 6 exit variants were evaluated identically across `WF1..WF5` (with `WF4` excluded from `Unseen-4` averages; sealed holdout `>= 2026-12-24` untouched):

| Variant | Unseen-4 Avg CAGR | Unseen-4 Ex-Top-3 CAGR | Excess vs N500 TRI / MS400 TRI | Unseen-4 Avg / Worst DD | 5x Winner Retention (Unseen-4) | Avg Hold (Yrs) | Unseen-4 Pos / Exits | Charges / Tax (Unseen-4) | Avg % of 1,000 Random Beaten | Strict Gate Passes | Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|---|
| **1. `EXIT_V1_LOCKED_1Q`** | +31.89% | +25.55% | +17.80 / +13.64 pp | -38.06% / -43.25% | 8/39 (**20.5%**) | 0.95 | 295 / 215 | Rs 86.7k / Rs 25.9L | 92.2% | 2 / 5 | **REJECTED** |
| **2. `EXIT_V2_2Q_CONFIRM`** | +33.99% | **+25.62%** | +19.90 / +15.75 pp | -38.72% / -43.55% | 14/32 (**43.8%**) | 1.54 | 185 / 105 | Rs 58.2k / Rs 24.4L | **97.0%** | 2 / 5 | **REJECTED** |
| **3. `EXIT_V3_3Q_CONFIRM`** | +33.30% | +25.55% | +19.21 / +15.06 pp | -37.38% / -41.72% | 19/32 (**59.4%**) | 1.83 | 157 / 77 | Rs 50.7k / Rs 22.9L | 91.2% | 2 / 5 | **REJECTED** |
| **4. `EXIT_V4_FUNDAMENTAL_COMPOSITE`** | +29.32% | +21.99% | +15.23 / +11.08 pp | -36.63% / -41.13% | 11/30 (**36.7%**) | 1.77 | 160 / 81 | Rs 43.0k / Rs 18.7L | 91.0% | 2 / 5 | **REJECTED** |
| **5. `EXIT_V5_THESIS_INVAL_ONLY`** | **+34.08%** | +24.16% | **+19.99 / +15.84 pp** | **-36.33% / -40.81%** | **21/27 (77.8%)** | **2.51** | 114 / 35 | **Rs 42.5k / Rs 22.6L** | 96.0% | 2 / 5 | **REJECTED** |
| **6. `EXIT_V6_TRAILING_PROFIT_LOCK`** | +31.31% | +24.43% | +17.22 / +13.07 pp | -37.22% / -40.81% | 15/33 (**45.5%**) | 1.80 | 161 / 81 | Rs 58.5k / Rs 21.7L | 93.5% | 2 / 5 | **REJECTED** |

**Conclusions:**
1. The premature-exit hypothesis was **empirically confirmed**: `EXIT_V5` raised 5x retention from `20.5% -> 77.8%`, cut failure rate (`<1x`) in WF4 from `24.2% -> 6.45%` and WF3 from `30.9% -> 11.8%`, and halved brokerage/STT charges.
2. Adding a `-25%` trailing profit lock (`EXIT_V6`) **degraded** returns (`+31.31%`, WF5 dropped to `+24.32%`, WF4 drawdown worsened to `-37.59%`).
3. **Why ALL 6 challengers remain `REJECTED`:** None passed `>= 4/5` windows (every variant still failed WF1 vs MidSmallcap 400 TRI due to sparse 2016–2018 XBRL cash drag AND failed WF4/WF5 max drawdown by `-8.8 pp` to `-15.1 pp` vs MidSmallcap 400 TRI `-22.52%`), and `MB_V2`'s 0-delisted-exit data gap remains unresolved.

---

## Part 6 — Expanded 10.5-Year Breadth Washout & Turn-of-Month Study (Phase 2.4 Item #5)

**Scope:** Strictly pre-holdout `2016-01-01..2026-06-30` (2,845 sessions; IS `2016–2022`, OOS `2023–2026-06-30`; ZERO access to `>= 2026-07-01`). Dynamic PIT Top-100 (`>= Rs 10 Cr/day`) & Top-250 (`>= Rs 5 Cr/day`) liquid Mainboard stocks, T+1 open execution, `ResearchCostEngine` Zerodha CNC, Upstox CNC, Cost×2, and 20-seed matched random-entry placebos.

| Strategy & Horizon | Trades (Ep) | Gross | Net ZERODHA | Net UPSTOX | Cost×2 ZER | 20-Seed Placebo | Excess vs Plac (Full / OOS) | IS / OOS Net Z | NW $t$ | BH-FDR $q$ / DSR | Regime Net Z (Bull / Side / Bear) | Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| **Breadth Washout `<25%` 5D** | 470 (60) | +1.75% | +1.26% | +1.20% | +0.77% | +0.05% | +1.21% / **-0.07%** | +1.56% / +0.61% | +1.85 | 0.165 / 0.09 | +1.65 / +0.73 / +1.58% | **REJECTED** |
| **Breadth Washout `<25%` 15D** | 290 (54) | +4.16% | +3.66% | +3.60% | +3.16% | +1.52% | +2.14% / +2.05% | +3.43% / +4.13% | +2.18 | 0.111 / 0.52 | +6.26 / +0.76 / +5.60% | **REJECTED** |
| **Breadth Washout `<25%` 20D** | 255 (51) | +4.30% | +3.81% | +3.75% | +3.31% | +1.64% | **+2.16% / +2.28%** | +3.57% / +4.27% | +2.83 | **0.057** / 0.43 | +5.63 / -0.77 / +8.06% | **WATCH (Low DSR)** |
| **Breadth Washout `<20%` 20D** | 200 (40) | +2.42% | +1.93% | +1.88% | +1.44% | +0.92% | +1.01% / **-2.01%** | +2.67% / +0.20% | +1.16 | 0.402 / 0.04 | +4.34 / +1.53 / +0.83% | **REJECTED (Fragile)** |
| **Turn-of-Month (Large-Cap 100) 5D** | 620 (124) | +0.98% | +0.64% | +0.58% | +0.30% | +0.58% | **+0.06% / -0.14%** | +0.73% / +0.45% | +1.36 | 0.320 / 0.09 | +1.12 / -0.14 / +0.48% | **REJECTED (No Alpha)** |
| **Turn-of-Month (Large-Cap 100) 10–20D** | 425–620 | +0.38..+0.76% | +0.04..+0.42% | -0.02..+0.36% | -0.30..+0.08% | +0.58..+0.94% | **-0.23%..-0.90%** | Neg OOS | <=0.71 | >0.32 / 0.00 | Weak | **REJECTED** |
| **Turn-of-Month (Large+Mid 250 RS) 5D** | 620 (124) | +1.91% | +1.42% | +1.36% | +0.93% | +0.52% | +0.90% / **+0.02%** | +1.90% / +0.45% | +2.51 | 0.082 / 0.60 | +1.60 / +1.20 / +1.22% | **REJECTED (OOS Decay)** |
| **Turn-of-Month (Large+Mid 250 RS) 10D** | 620 (124) | +2.13% | +1.64% | +1.58% | +1.15% | +0.78% | +0.86% / **-0.29%** | +2.21% / +0.49% | +2.17 | 0.111 / 0.46 | +2.10 / +0.54 / +2.14% | **REJECTED (OOS Decay)** |

**Verdict on Item #5:**
- **Turn-of-Month (Large-Cap 100)** is **convincingly rejected** across 124 independent months (`+0.06%` excess at 5D, negative at 10–20D; `OOS -0.14%`).
- **Breadth Washout (`<25%`)** failed at 5D (`OOS vs placebo -0.07%`), improved markedly at 20D (`+3.81%` net, `+2.16%` vs placebo, `OOS +2.28%`), **but collapsed under `<20%` threshold sensitivity (`OOS vs placebo -2.01%`) and failed DSR (`0.43`)** — stays exploratory `WATCH`, not promoted.

---

## Part 7 — Equity Swing Longer-Horizon Research: `10D`, `20D`, `40D`, `60D` (Phase 2.4 Item #6)

**Scope:** 7 alpha families (+ real NSE delivery `2023-11..2026-06` sub-study + risk-managed exit comparisons) = **51 new trials** across `2016-01-01..2026-06-30` (cumulative DSR denominator = `738 + 51 = 789` trials!).

| Strategy & Horizon | Trades (IS / OOS) | Indep Ep ($N_{\text{eff}}$) | Gross | Net Z / U | Cost×2 Z | 20-Seed Plac | Excess vs Plac (Full / OOS) | OOS / IS Ratio | NW $t$ | BH-FDR $q$ | DSR (789) | Regime Net Z (B / S / Be) | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| **L1 Intermediate Mom 120-5 (60D Fixed)** | 400 (270/130) | 40 (40.0) | +7.75% | +7.24 / +7.19% | +6.73% | +4.04% | **+3.20% / +3.30%** | **1.28** | +2.78 | **0.057** | **0.96** | +6.3 / +5.8 / +15.4% | **WATCH LEAD*** |
| **L5 PIT Fundamental Inflection (60D Fixed)** | 171 (58/113) | 60 (43.1) | +10.11% | +9.60 / +9.54% | +9.09% | +4.59% | **+5.00% / +5.91%** | **1.61** | +2.75 | **0.057** | **0.91** | +7.3 / +8.6 / +17.5% | **WATCH LEAD*** |
| **L6 PIT Earnings Drift PEAD (60D Fixed)** | 98 (19/79) | 18 (11.3) | +13.06% | +12.54 / +12.49% | +12.03% | +4.65% | **+7.90% / +8.96%** | **1.88** | +3.45 | **0.042** | **0.99** | +15.2 / +13.8 / +2.1% | **WATCH (N=98<100)*** |
| L5 Fundamental Inflection (40D Fixed) | 239 (75/164) | 7 (3.1) | +6.21% | +5.71 / +5.65% | +5.21% | +2.80% | +2.91% / +3.96% | 1.85 | +2.83 | 0.057 | 0.86 | +4.8 / +4.2 / +11.8% | REJECTED (Low $N_{\text{eff}}$/DSR) |
| L3B Real NSE Delivery >=60% (60D, 2023–26) | 110 (0/110) | 11 (11.0) | +5.19% | +4.69 / +4.63% | +4.19% | +3.20% | +1.49% / +1.49% | N/A | +3.06 | 0.057 | 0.55 | +5.6 / +3.9 / +3.5% | REJECTED (No IS / DSR) |
| L4 Multi-Month Consol BO (60D Fixed) | 368 (242/126) | 13 (5.6) | +5.29% | +4.79 / +4.74% | +4.29% | +3.19% | +1.61% / +3.11% | 2.52 | +2.14 | 0.112 | 0.80 | +8.4 / -3.5 / +10.9% | REJECTED |
| L2 RS Persistence 60/20 (60D Fixed) | 400 (270/130) | 40 (40.0) | +5.64% | +5.14 / +5.08% | +4.64% | +3.82% | +1.31% / +2.97% | 2.30 | +2.01 | 0.134 | 0.57 | +5.1 / -0.8 / +19.0% | REJECTED |
| All 10D & 20D Fixed Holds (16 trials) | 115–1,730 | — | -0.08..+4.43% | -0.57..+3.93% | Mostly <0 | — | Mostly <=0 | Unstable | <2.42 | >0.088 | <=0.72 | — | **ALL 16 REJECTED** |
| **Exit Config Test:** L5 60D + `-8%` Stop/`+15%` Trail | 463 (137/326) | 69 (52.8) | +0.20% | **-0.29%** | -0.77% | +0.04% | **-0.33% / -0.16%** | -0.06 | -0.34 | 1.000 | 0.00 | -0.5 / -1.1 / +1.7% | **STOP DESTROYED EDGE** |
| **Exit Config Test:** L6 60D + `-8%` Stop/`+15%` Trail | 121 (20/101) | 17 (8.8) | -1.33% | **-1.81%** | -2.30% | -1.17% | **-0.65% / -1.38%** | -1.34 | -1.94 | 1.000 | 0.00 | -0.3 / -1.8 / -4.7% | **STOP DESTROYED EDGE** |

*\*Held strictly in `WATCH` (zero `KEEP` promotions!) pending: (1) full daily OHLCV backfill for the 923 delisted NSE companies to eliminate residual survivorship bias, and (2) single pre-registered evaluation on the untouched `2026-07-01..2026-12-28` sealed holdout or live paper forward ledger.*

---

## Remaining Data Gaps (Actionable Only If Resuming Research)

1. **Delisted Daily OHLCV History (Highest Impact):** 923 delisted NSE Mainboard companies currently have only quarterly BhavCopy snapshots (6,618 rows) in `mb_daily_prices`, and only 28 have PIT financials. Without daily delisted bars + XBRL history, any multi-month or multi-year backtest retains residual survivorship bias.
2. **Official Daily NSE Total Return Index (TRI) Archive:** `nseindia.com` / `niftyindices.com` historical TRI endpoints return HTTP 403/503; current TRI benchmarks compound published NSE dividend yields onto official Upstox NSE price indices.
3. **Legacy `swing_backtest_runs` Artifacts:** The 1-share residual-cash dust-order sizing defect (`VOLUME_LIQUIDITY_SWEEP`) and RELIANCE Oct-2024 1:1 bonus seam (`PRICE_ACTION_WYCKOFF_SPRING`) taint legacy Equity Swing records; the 32 `UNTESTED` Equity Swing strategies should only be evaluated on clean CA-adjusted bars with a minimum notional floor.
4. **Full Unselected 15m Backfill:** 15m VWAP Variant B remains blocked from promotion while the unselected 493-stock 15m backfill is incomplete.

---

## Verification Gate (All Passed)

- **Full Backend Regression (`pytest tests` — all 56 files incl. Strategy Evolution, Multibagger V1/V2, PIT, Walk-Forward & Phase 2.4 unit tests):** **`586 passed, 0 failed`** (`exit code 0`).
- **Frontend Production Build (`tsc -b && vite build`):** **`PASS`** (`exit code 0`).
- **Frozen-Baseline Diff (`v2_spec.py`, `scoring.py`, `scanner.py`, `rules_engine.py`, `config.py`, `spec.py`, `research_cost_model_v1.yaml`):** **`0 bytes changed`**.
- **Sealed-Holdout Access (`evo_domain_governance` all 4 domains + `rf_global_ledger`):** **`0 uses`**.
- **Live Broker Order Routes:** **`0`** (paper-only / read-only Upstox APIs enforced).
- **Standalone Evolution Worker:** **`STOPPED`** (no background mutations; FastAPI `:8000` and Vite `:5173` untouched).
