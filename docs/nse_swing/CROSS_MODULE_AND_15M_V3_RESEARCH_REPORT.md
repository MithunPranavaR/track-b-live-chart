# Track B NSE Swing Engine — Cross-Module Reconciliation & 15m V3 Research Report

**Generated (UTC):** `2026-12-01T21:23:37.389030+00:00`  
**Canonical Trading Session Verified:** `2026-12-01` (Scan `a71ea183cdb74ba78478ff878428aa84`, Phase 6 `e219d70f7e774c02b3322fb03a70c37e`)  
**Frozen Strategy Config Hash:** `2e3cb081cd7e6e95` (Long-Only · 10-Index Union · 1–5 Sessions · Paper-Only · Zero ATR/Pullback/Retest)  
**Backend Pytest Result:** `93 passed, 0 failed` (8-suite full regression)  
**Chrome CDP E2E Result:** `0 console errors`, `0 page errors`  
**66-Item Checklist Tally:** **`61 PASS · 1 FAIL · 4 BLOCKED · 0 NOT TESTED`**  

---

## 1. Executive Verdict

- **Application, Data & Paper-Execution Engineering:** **PASS** across PostgreSQL 16, FastAPI, and React UI (`501/501` canonical sync, verified `nse-delivery-verified-2026-v2` statutory tariff, dual-series corporate action adjustments, localhost/bearer API guard, full `15m` backfill across signaled stocks, and Chrome CDP E2E across desktop/tablet/mobile).
- **Real-Money / Strategy Profitability Verdict:** **`FAIL` — `CONDITIONAL GO (Paper Research Only — NO-GO for Real Capital)`**
  - **V1 (`V1_FROZEN_EOD`):** `258` trades | Win Rate `29.46%` | Expectancy `-0.77R` | Net P&L `₹-119,191.45` | Max DD `39.81%`
  - **V2 (`V2_DAILY_POST_COST`):** `276` trades | Win Rate `30.07%` | Expectancy `-0.455R` | Net P&L `₹-101,657.25` | Max DD `34.06%`
  - **V3 (`V3_INTRADAY_15M_ORB_VWAP`):** `109` trades | Win Rate `22.94%` | Expectancy `-0.483R` (`95% CI [-0.6664R, -0.2874R]`, `P(>0)=0.0`) | Net P&L `₹-48,337.83` | Profit Factor `0.394` | Max DD `16.11%`

---

## 2. Milestone 1 — Cross-Module Discrepancy Reconciliation

1. **ELIG-009 vs Phase 4 Source Health (`LUPIN` verified):** Displays `PARTIAL (4/5 COMPLETE; MISSING: BSE_CORPORATE_FILINGS)` while citing active `NSE_ANNOUNCEMENTS, NSE_BOARD_MEETINGS, NSE_CORPORATE_ACTIONS, NSE_FINANCIAL_RESULTS` (`cdp['checks']['lupin_modal'] = {"action": "clicked_button:Insight Report", "has_elig009": true, "has_4_of_5": true, "has_bse_missing": true, "elig_snippet": "\u20b92,152.30\t+8.94%\t+6.80%\t1.84x / 1.01x\t84.0\tPROVISIONAL_CANDIDATE\tELIG-009: 4/5 corporate event feeds COMPLETE (NSE_ANNOUNCEMENTS, NSE_BOARD_MEETINGS, NSE_CORPORATE_ACTIONS, NSE_FIN"}`).
2. **Phase 6 Completeness & Canonical Run Sync:** `DailyPlatformOrchestrator` reports `100.0%` Terminal Coverage (`501/501`) and `97.8%` Data Completeness (`490/501` with `11` insufficient/unmapped held cleanly as `DATA_INCOMPLETE`), verified on Chrome UI (`{"button": "Phase 6 Backtests & Audit", "len": 2246, "has_100_terminal": true, "has_97_8_data": true}`).
3. **Phase 5 Refusal Semantics & Verified Cost Schedule:** `PlanStatus` expanded (`24` states including `REJECTED_UPSTREAM`, `BLOCKED_UPSTREAM`, `PROVISIONAL_PENDING_RESEARCH`); canonical `trading_plan_snapshots` (`e9646d8f...`) counts on PG: `{"REJECTED_UPSTREAM": 439, "PROVISIONAL_PENDING_RESEARCH": 46, "NO_TRADE_DATA": 11, "BLOCKED_UPSTREAM": 5}`; active tariff `nse-delivery-verified-2026-v2` (`VERIFIED_STATUTORY_COSTS`), verified on Chrome UI (`{"button": "Phase 5 Paper Plans", "len": 30186, "has_verified_costs": true, "has_refusal_statuses": true}`).
4. **Rejections Tab Distinction, Smallcap 250 CSV & Calibration Lab:** `/rejections` clearly separates `501` unique excluded evaluations vs `486` unique `REJECTED` vs `3604` failed rule evaluations; `ind_niftysmallcap250list.csv` verified at `251` rows (`2 RR + 3 BE`); Calibration Lab displays `target_model_version`, `execution_granularity`, `total_costs`, and `signal_to_entry_conversion_pct` (`{"button": "Calibration Lab", "len": 1781, "has_v3_and_v2": true}`).

---

## 3. Priority 1 — Dual-Series Corporate Action Adjustments & BLUESTARCO Repair

- Raw OHLCV execution columns remain **untouched** (`raw_prices_preserved = true`); `adjusted_*` series carry `SPOS_ADJUSTED` pre-ex-date adjustments with **`0.0%` continuity gap** at every demerger ex-date:
  - **VEDL** (`INE205A01025`, Ex-Date `2026-04-30`): `prev_close_raw=₹773.6`, `ex_open_raw=₹289.5`, `spos_factor=0.3742244054`, `pre_ex_adjusted_bars=611`, `gap=0.0%`
  - **HEGAM** (`INE545A01024`, Ex-Date `2026-09-07`): `prev_close_raw=₹728.25`, `ex_open_raw=₹260.0`, `spos_factor=0.357020254`, `pre_ex_adjusted_bars=700`, `gap=0.0%`
  - **SIEMENS** (`INE003A01024`, Ex-Date `2025-04-07`): `prev_close_raw=₹4928.15`, `ex_open_raw=₹2450.0`, `spos_factor=0.4971439587`, `pre_ex_adjusted_bars=349`, `gap=0.0%`
  - **TMPV** (`INE155A01022`, Ex-Date `2025-10-14`): `prev_close_raw=₹660.75`, `ex_open_raw=₹400.0`, `spos_factor=0.6053726826`, `pre_ex_adjusted_bars=478`, `gap=0.0%`
- **Non-CA Verified Move:** `POLICYBZR` (`2026-09-24`) verified non-demerger (`raw_close == adjusted_close == ₹1207.2`).
- **Data Quality Repair:** `BLUESTARCO` (`2024-07-22`) volume repaired from `0` to `179659` (`VALID`) from official `sec_bhavdata_full_22072024.csv`.

---

## 4. Priority 2 & 3 — Full-Universe Upstox V3 15m Backfill & Frozen V1 vs V2 vs V3 Comparison

### 4.1 15-Minute Intraday Backfill Coverage
- **Total Signals Evaluated:** `1328` across `425` unique instruments
- **PostgreSQL `nse_swing_intraday_bars` (15m):** `316487` genuine Upstox V3 15m bars (`425` instruments)
- **Entry-Session (`t+1`) 15m Coverage:** **`1318/1328` (`99.25%`)** | Errors: **`0`**

### 4.2 Frozen Strategy Comparison (`2024-09-02` to `2026-12-01`, `558` Sessions, `10 bps` Slippage)

| Metric | V1 (`V1_FROZEN_EOD`) | V2 (`V2_DAILY_POST_COST`) | V3 (`V3_INTRADAY_15M_ORB_VWAP`) |
|---|---|---|---|
| Execution Granularity | `DAILY_BAR_APPROXIMATION` | `DAILY_BAR_APPROXIMATION` | `INTRADAY_15M_VALIDATED` |
| Qualifying Daily Signals | `971` | `690` | `1328` |
| Executed Trades (Conv %) | `258` (`26.57%`) | `276` (`40.0%`) | `109` (`8.21%`) |
| Win Rate | `29.46%` | `30.07%` | `22.94%` |
| Expectancy (`R` / `₹`) | `-0.77R` / `₹-461.98` | `-0.455R` / `₹-368.32` | `-0.483R` / `₹-443.47` |
| Profit Factor | `0.433` | `0.478` | `0.394` |
| Max Drawdown | `39.81%` (`₹119433.26`) | `34.06%` (`₹102194.64`) | `16.11%` (`₹48337.87`) |
| Raw Gross P&L | `₹-45,512.49` | `₹-31,339.62` | `₹-16,713.39` |
| Execution Slippage | `₹26,226.95` | `₹24,033.09` | `₹11,442.72` |
| Statutory Costs | `₹47,451.85` | `₹46,284.60` | `₹20,181.72` |
| Final Net P&L | `₹-119,191.45` | `₹-101,657.25` | `₹-48,337.83` |
| Cost Identity Residual | `₹0.16` (`True`) | `₹-0.06` (`True`) | `₹0.0` (`True`) |
| Untouched Holdout (20%) | `n=46`, `₹-16,761.50` | `n=54`, `₹-22,546.69` | `n=18`, `₹-5,880.22` |

### 4.3 V3 Walk-Forward & Holdout Splits
| Slice | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| Walk-Forward In-Sample (60%) | `63` | `19.05%` | `-0.592R` | `₹-34,398.39` |
| Walk-Forward Out-of-Sample (40%) | `46` | `28.26%` | `-0.333R` | `₹-13,939.44` |
| Dev Pre-Holdout | `91` | `21.98%` | `-0.508R` | `₹-42,457.61` |
| **Untouched Holdout (20%, 2026-06-23 -> 2026-12-01)** | `18` | `27.78%` | `-0.353R` | `₹-5,880.22` |

### 4.4 V3 Signal Funnel, Uncertainty & Slippage Sensitivity
| Signal Outcome | Count |
|---|---|
| `DATA_INCOMPLETE_INTRADAY` | `3` |
| `DUPLICATE_OPEN_POSITION` | `9` |
| `EXPIRED_NO_TRIGGER:BREAKOUT_NOT_BROKEN` | `327` |
| `EXPIRED_NO_TRIGGER:ORH_NOT_BROKEN` | `535` |
| `EXPIRED_NO_TRIGGER:STOD_RVOL_FAILED` | `34` |
| `NO_TRADE_PORTFOLIO_LIMIT` | `18` |
| `NO_TRADE_REWARD_RISK:POST_COST_TARGET_BLOCKED_BY_RESISTANCE` | `8` |
| `SKIP_NO_CHASE_GAP` | `17` |
| `SKIP_NO_CHASE_TRIGGER` | `268` |
| `TRIGGERED_EXECUTED` | `109` |
- **Bootstrap 95% CI (10,000 resamples):** Expectancy `-0.4826R` (`[-0.6664R, -0.2874R]`, `P(>0) = 0.0`); Net P&L/trade `₹-443.4663` (`[₹-618.7513, ₹-256.8813]`)
- **Monte Carlo Drawdown (5,000 shuffled paths on ₹300,000 capital):** P50 DD `16.49%`, P95 DD `17.52%`, P99 DD `18.16%`, `P(ending < ₹300k) = 1.0`
- **V3 Slippage Sensitivity:**
  - `5 bps`: `110` trades, `₹-47,735.43`, `-0.481R`
  - `10 bps`: `109` trades, `₹-48,337.83`, `-0.483R`
  - `20 bps`: `106` trades, `₹-54,375.62`, `-0.55R`
  - `35 bps`: `99` trades, `₹-52,381.58`, `-0.555R`

### 4.5 V3 Strategy Attribution Breakdowns
#### By Market Regime
| Regime | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| `BROAD_RECOVERY` | `19` | `26.32%` | `-0.481R` | `₹-8,306.68` |
| `SIDEWAYS_MIXED` | `54` | `22.22%` | `-0.48R` | `₹-23,455.02` |
| `STRONG_UPTREND` | `30` | `23.33%` | `-0.468R` | `₹-12,967.00` |
| `WEAK_MARKET` | `6` | `16.67%` | `-0.587R` | `₹-3,609.13` |

#### By Breakout Type
| Breakout Type | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| `HIGH_20D` | `20` | `20.0%` | `-0.61R` | `₹-11,074.70` |
| `HIGH_50D` | `55` | `23.64%` | `-0.453R` | `₹-23,248.54` |
| `HIGH_52W` | `28` | `25.0%` | `-0.377R` | `₹-9,652.97` |
| `RANGE_5_20D` | `6` | `16.67%` | `-0.825R` | `₹-4,361.62` |

#### By Year
| Year | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| `2024` | `9` | `11.11%` | `-0.655R` | `₹-6,017.77` |
| `2025` | `51` | `17.65%` | `-0.63R` | `₹-29,193.69` |
| `2026` | `49` | `30.61%` | `-0.298R` | `₹-13,126.37` |

#### By Stop Source
| Stop Source | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| `BREAKOUT_LEVEL_INVALIDATION` | `56` | `19.64%` | `-0.59R` | `₹-30,165.76` |
| `OPENING_RANGE_LOW` | `53` | `26.42%` | `-0.369R` | `₹-18,172.07` |

#### By RVOL Source
| RVOL Source | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| `STOD_RVOL_5D_MEDIAN` | `109` | `22.94%` | `-0.483R` | `₹-48,337.83` |

#### By Exit Reason
| Exit Reason | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| `GAP_THROUGH_STOP` | `3` | `0.0%` | `-1.954R` | `₹-5,117.13` |
| `STRUCTURAL_STOP` | `80` | `0.0%` | `-1.002R` | `₹-74,346.98` |
| `TARGET_HIT` | `21` | `100.0%` | `1.5R` | `₹29,302.65` |
| `TIME_EXIT_5_SESSIONS` | `5` | `80.0%` | `0.389R` | `₹1,823.63` |

#### By Sector Benchmark
| Benchmark | Trades | Win Rate | Expectancy (R) | Net P&L (INR) |
|---|---|---|---|---|
| `NIFTY_AUTO` | `3` | `0.0%` | `-1.002R` | `₹-2,570.28` |
| `NIFTY_BANK` | `4` | `0.0%` | `-1.002R` | `₹-3,762.62` |
| `NIFTY_FINANCIAL_SERVICES` | `4` | `25.0%` | `-0.386R` | `₹-1,303.48` |
| `NIFTY_IT` | `3` | `0.0%` | `-1.482R` | `₹-3,738.30` |
| `NIFTY_METAL` | `2` | `50.0%` | `0.249R` | `₹515.36` |
| `NIFTY_PHARMA` | `9` | `11.11%` | `-0.725R` | `₹-5,943.63` |
| `PEER_BASKET:AUTOMOBILE_AND_AUTO_COMPONENTS` | `5` | `40.0%` | `-0.167R` | `₹-848.61` |
| `PEER_BASKET:CAPITAL_GOODS` | `15` | `33.33%` | `-0.173R` | `₹-2,547.73` |
| `PEER_BASKET:CHEMICALS` | `6` | `16.67%` | `-0.585R` | `₹-3,566.65` |
| `PEER_BASKET:CONSTRUCTION` | `2` | `0.0%` | `-1.001R` | `₹-1,536.66` |
| `PEER_BASKET:CONSTRUCTION_MATERIALS` | `1` | `100.0%` | `1.5R` | `₹1,563.36` |
| `PEER_BASKET:CONSUMER_DURABLES` | `3` | `0.0%` | `-1.001R` | `₹-3,048.00` |
| `PEER_BASKET:CONSUMER_SERVICES` | `3` | `0.0%` | `-1.005R` | `₹-2,800.03` |
| `PEER_BASKET:FAST_MOVING_CONSUMER_GOODS` | `4` | `75.0%` | `0.557R` | `₹2,025.79` |
| `PEER_BASKET:FINANCIAL_SERVICES` | `17` | `23.53%` | `-0.492R` | `₹-7,880.14` |
| `PEER_BASKET:HEALTHCARE` | `5` | `20.0%` | `-0.685R` | `₹-3,403.36` |
| `PEER_BASKET:INFORMATION_TECHNOLOGY` | `4` | `0.0%` | `-1.002R` | `₹-3,726.60` |
| `PEER_BASKET:MEDIA_ENTERTAINMENT_PUBLICATION` | `1` | `0.0%` | `-1.0R` | `₹-894.45` |
| `PEER_BASKET:METALS_MINING` | `1` | `0.0%` | `-1.002R` | `₹-978.29` |
| `PEER_BASKET:OIL_GAS_CONSUMABLE_FUELS` | `3` | `33.33%` | `-0.17R` | `₹-303.83` |
| `PEER_BASKET:POWER` | `3` | `66.67%` | `0.666R` | `₹1,845.80` |
| `PEER_BASKET:REALTY` | `7` | `28.57%` | `-0.286R` | `₹-1,846.11` |
| `PEER_BASKET:SERVICES` | `2` | `0.0%` | `-1.002R` | `₹-1,808.21` |
| `PEER_BASKET:TELECOMMUNICATION` | `2` | `0.0%` | `-1.007R` | `₹-1,781.16` |

---

## 5. Security, Pytest & Real Chrome CDP Verification

- **API Guard & Dependency Audit:** Localhost + optional `MARKETLAB_API_TOKEN` bearer middleware tested in `test_localhost_and_bearer_api_access_guard_middleware`. OSV.dev scanned `34` installed Python packages (`3` advisories in `opentelemetry-api` & `pytest`, zero in web/DB/financial runtime).
- **Options Lab (`fast_ema`) Runtime Reproduction Check:** Inspected live in Chrome CDP (`{"button": "Options Lab", "rendered_len": 4131, "interact": {"sec7_clicked": true, "select_count": 10, "crashed": false}}`) — zero runtime exceptions (`OptionsLabWorkspace.tsx` left untouched).
- **Responsive Screenshots Inspected:** Desktop (`1440x900`), LUPIN Modal, Phase 5 Plans, Phase 6 Audit, Calibration Lab, Tablet (`768x1024`), Mobile (`390x844`), Options Lab.
