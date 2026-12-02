# NSE Swing Engine — Complete System Integrity & Quantitative Trust Audit

> **Latest Verification Update (2026-12-01 21:22 UTC):** Updated programmatically from `v3_intraday_15m_orb_vwap_research_evidence.json`, `corporate_action_adjustment_audit.json`, `dependency_vulnerability_audit.json`, `pytest` (`93 passed, 0 failed`), and Chrome CDP E2E. Full details in [CROSS_MODULE_AND_15M_V3_RESEARCH_REPORT.md](file:///d:/Repository/track-b-live-chart/docs/nse_swing/CROSS_MODULE_AND_15M_V3_RESEARCH_REPORT.md). Checklist Tally: **`61 PASS · 1 FAIL · 4 BLOCKED · 0 NOT TESTED`**.


**Audit Date:** 2026-12-02 (IST)  
**Target Session Verified:** `2026-12-01` (PostgreSQL 16 `127.0.0.1:5434/marketlab`, `schema_migrations = v10`)  
**Scope Lock:** 10-Index NSE Cash-Equity Union · Long-Only · 1–5 Sessions · Paper-Only · Zero Live Broker Orders · Zero ATR / Pullback / Retest / Candlestick / Averaging-Down  

---

## Executive Verdict — Three Independent Trust Dimensions

| Trust Dimension | Verdict | Evidence Summary |
|---|---|---|
| **1. Application Integrity** (Storage, SQL, API, UI, Lineage, DR) | **PASS (with 2 explicit feed/archive blocks)** | `501/501` universe & scan reconciliation (`PG = API = CSV = Chrome DOM`), `0` duplicate/orphan keys, `0` OHLC violations across `355,252` stock + `7,580` index bars, `0` math mismatches across `497/497` stocks + `501/501` 100-pt sums, `0` secret leaks, `167.4 MB` real `pg_dump -> pg_restore` verified, `204/204` backend tests + `0` TS errors + real Chrome E2E (`0` console/page errors). Remaining external blocks: `BSE_CORPORATE_FILINGS` (`HTTP 403` Akamai WAF) and historical point-in-time constituent archives. |
| **2. Paper Execution & Cost Integrity** (Fills, Sizing, Statutory Charges, Risk Caps) | **PASS** | Exact fixed-point post-cost `>= 1.50R` target solver (`solve_post_cost_targets`) implemented without lowering `1.5R`; zero slippage double-counting/omission proven to `₹0.02` residual across all `275` trades (`₹70,206.22` friction); fixed-cost position-resizing amortization bug caught & fixed in `record_paper_entry`; all `6/6` edge-case paper-execution tests passing. |
| **3. Strategy Profitability Integrity** (Net Edge After Costs) | **FAIL — STRICT NO-GO FOR REAL CAPITAL** | **2.25-Year Walk-Forward (`2024-09-02 -> 2026-12-01`, 558 sessions, `v2_post_cost_recalc`):** **`n = 275` trades**, **`30.55%` win rate**, **Pre-Slippage Raw Gross `-₹28,981.90`**, **Slippage `-₹24,013.95`**, **Statutory `-₹46,192.27`**, **Final Net P&L `-₹99,188.10` (`-33.06%`)**, **Expectancy `-0.444R`** (`95%` Bootstrap CI `[-0.6033R, -0.2816R]`, **`t = -5.422`**, **`0.0%` probability of positive expectancy**), **Profit Factor `0.488`**, **Max DD `33.25%`**, negative across **every chronological fold, the 53-trade untouched holdout (`-₹20,108.83`), and every slippage tier (5–35 bps)**. |

**FINAL RELEASE VERDICT:**
- **Paper-Research & Engineering Sandbox (Strict Non-Capital Research Mode):** **CONDITIONAL PASS (Paper-Only)** — `BSE_CORPORATE_FILINGS` remains honestly `NOT_CONFIGURED`, holding technically qualified setups at `PROVISIONAL_CANDIDATE` (`0` cleared trade plans).
- **Live / Real-Capital Deployment:** **UNCONDITIONAL NO-GO.**

---

## 1. Resolution of Outstanding Numerical Discrepancies (Section A)

### A1. NSE Delivery Data Reconciliation (PostgreSQL 16 Live SQL Proof)
Why the prior report showed `12,870` rows and "25 recent sessions" (`12,870 / 25 = 514.8 > 501`):

```sql
SELECT COUNT(*) AS total_rows,
       COUNT(DISTINCT d.instrument_id) AS distinct_instrument_ids,
       COUNT(DISTINCT i.isin) AS distinct_isins,
       COUNT(DISTINCT d.trade_date) AS distinct_trade_dates,
       COUNT(DISTINCT (d.instrument_id, d.trade_date)) AS distinct_inst_date_pairs,
       COUNT(DISTINCT (i.isin, d.trade_date)) AS distinct_isin_date_pairs,
       COUNT(*) FILTER (WHERE i.id IS NULL) AS orphan_delivery_rows
FROM nse_swing_daily_delivery d
LEFT JOIN nse_swing_instruments i ON i.id = d.instrument_id;
```
**Actual SQL Output:**
- `total_rows`: **`12,870`**
- `distinct_instrument_ids`: **`495`** | `distinct_isins`: **`495`**
- `distinct_trade_dates`: **`26`** (`2026-10-26` through `2026-12-01`, **including `2026-11-08` Diwali Muhurat Trading** — `25` prior sessions + `1` Dec 1 session = **`26` exact trading dates!**)
- `distinct_inst_date_pairs`: **`12,870`** | `distinct_isin_date_pairs`: **`12,870`** | **Duplicates: `0`** | **Orphans: `0`**
- **Exact Identity:** `495 distinct ISINs × 26 trading dates = 12,870 rows` (every single date has `495` rows!).
- **Exact Coverage Denominator:** `495 / 501 total universe = 98.80%` (`495 / 498 resolved EQ/BE instruments = 99.40%`).
- **Exact 6 Securities Without Delivery Rows (`501 - 495 = 6`):**
  1. `BAGMANE` (`INE2OVN25015`, Series `RR`, `UNRESOLVED` REIT)
  2. `BIRET` (`INE0FDU25010`, Series `RR`, `UNRESOLVED` REIT)
  3. `EMBASSY` (`INE041025011`, Series `RR`, `UNRESOLVED` REIT)
  4. `HEGRAPHITE` (`INE0Y9J01020`, Series `BE` Trade-to-Trade — `DELIV_QTY='-'` in NSE EQ series filter)
  5. `HFCL` (`INE548A01028`, Series `BE` Trade-to-Trade)
  6. `STLTECH` (`INE089C01029`, Series `BE` Trade-to-Trade)
- **Delivery % Formula Check (`12,870 / 12,870` rows):** `mismatch_gt_0_05 = 0`, `max_abs_diff = 0.005000%` (2-decimal rounding only), `pub_vs_calc_gt_0_05 = 0`.

### A2. Backtest Cost & Slippage Accounting Reconciliation (Exact Paisa Proof)

**Baseline `v1` (22 Trades in `multiyear_walkforward_backtest_evidence.json`) — Independently Recomputed vs `DeliveryCostModel`:**
- **1. Pre-Slippage Raw Gross P&L:** **`+₹3,826.06`**
- **2. Minus Execution Slippage (`10 bps/leg`, already embedded inside `entry_price` & `exit_price`):** **`-₹2,420.08`**
- **3. = Post-Slippage Gross P&L (previously labeled `gross_pnl`):** **`+₹1,405.98`**
- **4. Minus Statutory + Brokerage + DP (`DeliveryCostModel`, `default_slippage_pct=0.0`):** **`-₹4,249.97`** (`recalc = ₹4,249.96`, max per-trade diff `₹0.01`):
  - Brokerage: `₹880.00` · STT: `₹2,420.05` · NSE Txn: `₹72.83` · IPFT: `₹1.77` · SEBI: `₹2.43` · Stamp Duty: `₹181.40` · DP Charges: `₹519.20` · 18% GST: `₹172.28` (Sum = `₹4,249.96`)
- **5. = Final Net P&L:** **`-₹2,844.00`** (`RawGross +₹3,826.06 - Slippage ₹2,420.08 - Statutory ₹4,249.97 = -₹2,843.99`; residual `₹0.01`, `22/22` trades `identity_ok=True`).
- **Conclusion:** Slippage was **NEITHER omitted NOR double-counted**. `backtester.py` now separates `raw_gross_pnl`, `entry_slippage_inr`, `exit_slippage_inr`, `slippage_inr`, `post_slippage_gross_pnl`, itemized 8-component `cost_breakdown`, `statutory_costs`, `total_all_in_friction`, and `net_pnl` on every trade.

**New `v2_post_cost_recalc` (`275` Trades in `docs/nse_swing/v2_post_cost_strategy_research_evidence.json`):**
- Pre-Slippage Raw Gross P&L: **`-₹28,981.90`**
- Minus Execution Slippage (`10 bps/leg`): **`-₹24,013.95`**
- = Post-Slippage Gross P&L: **`-₹52,995.83`**
- Minus Statutory + Brokerage + DP (`Brokerage ₹11,000.00 + STT ₹24,014.50 + NSE Txn ₹724.37 + IPFT ₹16.59 + SEBI ₹24.03 + Stamp ₹1,805.03 + DP ₹6,490.00 + GST ₹2,117.75`): **`-₹46,192.27`**
- = Final Net P&L: **`-₹99,188.10`** (`identity_residual_inr = -₹0.02`, **`275/275` trades `accounting_identity_ok=True`**, `slippage_double_counted=False`).

### A3. Run Lineage & Historical Database Statuses
- `nse_swing_ingestion_runs`: `3` rows (`2` `COMPLETED`, `1` historical pre-fix run explicitly marked `FAILED` with superseded note).
- `nse_swing_scan_runs`: `3` rows (`2026-11-30` `PARTIAL 498`, `2026-12-01` `0b11ec18` `PARTIAL 501/501`, latest `2026-12-01` `425ed0422a0e4b06a20ea7a3f9a7bd17` `PARTIAL 501/501` with full immutable `evidence_lineage`).
- `research_runs`: `3` historical pre-fix REIT-FK crashes explicitly marked `FAILED`; latest `ccdc90da32fe4d89834dd2d2e6a60455` (`2026-12-01`) `PARTIAL` (`8/13` live NSE feeds `COMPLETE`, `BSE_CORPORATE_FILINGS` `NOT_CONFIGURED`).
- `feature_calculation_runs`: `2` `COMPLETED`. `screening_runs`: `8` `COMPLETED`. `platform_daily_runs`: `3` `PARTIALLY_COMPLETE`.

---

## 2. Database Integrity & Disaster Recovery Report (Section B & G)

- **Constraints & Indexes (NSE Swing & Phases 2–6):** `83` Primary Keys, `88` Foreign Keys, `47` Unique Constraints, `3` Check Constraints, **`242` Indexes** (`372` total DB constraints, `322` total DB indexes across full `marketlab` DB).
- **OHLCV Bar Invariants:**
  - `nse_swing_daily_stock_bars` (`355,252` rows): `355,252` distinct `(instrument_id, interval, trade_date)` (**0 duplicates**), **`0` OHLC violations** (`low <= open/close <= high`), **`0` non-positive prices**, **`0` negative volumes**, **`1` zero-volume bar** (`BLUESTARCO`, `2024-07-22`, `O=1611 H=1647.35 L=1593 C=1639.65 V=0`).
  - `nse_swing_daily_index_bars` (`7,580` rows): `7,580` distinct keys (**0 duplicates**), **`0` OHLC violations**, **`0` non-positive prices**.
- **Duplicate & Orphan SQL Audit (`14/14` Clean):**
  - Duplicates = **`0`** across `nse_swing_daily_stock_bars`, `nse_swing_daily_index_bars`, `nse_swing_daily_delivery`, `nse_swing_stock_results`, `stock_daily_feature_snapshots` (by `(calculation_run_id, security_key)`), `stock_screening_results` (by `(screening_run_id, security_key)`), `research_report_snapshots`. *(Note: the 3 unresolved `RR` REITs legitimately have `security_id = NULL` and distinct `security_key = UNRESOLVED:<SYM>:<ISIN>`.)*
  - Orphans = **`0`** across all 7 parent–child relationships.
- **Unadjusted Corporate Action / Demerger Anomaly Scan (`|daily_return| > 35%` across all `355,252` bars):**
  - Detected **5 genuine demerger/restructuring ex-date drops** in Upstox V3 daily candles that are **NOT back-adjusted** for demergers:
    1. `VEDL` (`2026-04-30`): `₹773.60 -> ₹271.55 (-64.90%)`
    2. `HEGAM` (`2026-09-07`): `₹728.25 -> ₹272.20 (-62.62%)`
    3. `SIEMENS` (`2025-04-07`): `₹4,928.15 -> ₹2,812.45 (-42.93%)`
    4. `TMPV` (`2025-10-14`): `₹660.75 -> ₹395.45 (-40.15%)`
    5. `POLICYBZR` (`2026-09-24`): `₹1,886.30 -> ₹1,207.20 (-36.00%)`
  - **Audit Finding:** Unadjusted demerger drops distort long-window moving averages (`200 SMA`) and historical 52W highs on those 5 symbols; flagged explicitly as a known provider-series limitation (never hidden).
- **Immutable Evidence Lineage (Architecture Req #1 — Implemented & Persisted):**
  - Scan `425ed0422a0e4b06a20ea7a3f9a7bd17` persists `evidence_lineage` inside `source_health_json`: all `10` active `universe_snapshot_ids`, `market_data_snapshot_max_dates = 2026-12-01` (stock/index/delivery), `feature_engine_version = nse_swing_features_v1.0.0`, `screening_engine_version = 1.0.0`, `research_engine_version = 4.0.0`, `strategy_config_hash = 2e3cb081cd7e6e95`, all `8` live NSE `source_timestamps`, and all `4` `parent_run_ids`.
- **Actual Disaster Recovery Restore Proof (`D:\Temp\marketlab_dr_full.dump` -> clean `marketlab_dr_verify`):**
  - Full `pg_dump -Fc` (`167,418,129 B` / `167.4 MB`, `rc=0`) restored into brand-new clean PostgreSQL 16 database `marketlab_dr_verify` (`372/372` constraints restored, `322/322` indexes restored; `17/19` tables matched to the exact row — the only `2` table deltas were `+501` rows inserted into live DB by the concurrent Phase 4 run *after* the MVCC dump snapshot started).
  - **Fresh Empty DB Migration Proof (`marketlab_fresh_mig_test`):** Created `107` base tables and `372` constraints cleanly from scratch on an empty PostgreSQL 16 database, then dropped cleanly.

---

## 3. Market-Data & Corporate-Feed Verification Report (Section C & Priority 3)

### C1. 37-Stock Stratified Official Exchange Cross-Check (All 10 Nifty Indices, `2026-12-01`)
Independently compared **37 stratified stocks across all 10 indices** (`4` per index, deduplicated) in PostgreSQL 16 against freshly downloaded official NSE `sec_bhavdata_full_01122026.csv`:
- **Open, High, Low:** **`37 / 37` exact `₹0.00` match**
- **Volume:** **`37 / 37` exact `0.0000%` match**
- **Deliverable Qty & Delivery %:** **`37 / 37` exact `0` / `0.00%` match**
- **Close Price Microstructure Discovery (`35 / 37` exact `₹0.00` match; `2 / 37` LAST vs VWAP-CLOSE diff):**
  - `ABBOTINDIA`: PG `Close = ₹27,555.00` == NSE **`LAST_PRICE = ₹27,555.00`** (`₹0.00` diff!), whereas NSE official `CLOSE_PRICE` (15:00–15:30 IST weighted average) is `₹27,815.00` (`₹260.00` diff on an illiquid ₹27k stock).
  - `AADHARHFC`: PG `Close = ₹430.40` == NSE **`LAST_PRICE = ₹430.40`** (`₹0.00` diff!), whereas NSE `CLOSE_PRICE` is `₹430.10` (`₹0.30` diff).
  - **Root Cause:** Same-day post-15:35 IST `/v3/historical-candle/intraday/{key}/days/1` reports 15:30 `LAST_PRICE` until Upstox reconciles overnight official BhavCopy settlement closes.

### C2. Official Corporate-Event & Derivatives Feeds Status (Live `2026-12-01` Ingestion)
Implemented and executed live official Tier-A1 NSE adapters in `backend/app/research/sources.py`:

| Source Code | Status | HTTP | Real Rows Ingested | Persisted Table | Notes |
|---|---|---:|---:|---|---|
| `NSE_ANNOUNCEMENTS` | **COMPLETE** | 200 | `965` (`883` clusters) | `research_source_items`, `research_event_clusters` | Includes `3` real HIGH-risk regulatory blocks, `2` order wins, `32` M&A/demergers |
| `NSE_BOARD_MEETINGS` | **COMPLETE** | 200 | `6` | `research_corporate_calendar` | Upcoming 30-day universe board meetings |
| `NSE_FINANCIAL_RESULTS` | **COMPLETE** | 200 | `4` | `research_corporate_calendar` | Official NSE `event-calendar` |
| `NSE_CORPORATE_ACTIONS` | **COMPLETE** | 200 | `13` | `research_corporate_calendar` | Dividends, buybacks (`ZEEL`), bonuses (`TECHM 1:1`) |
| `NSE_FO_PARTICIPANT_OI` | **COMPLETE** | 200 | `24` | `research_participant_derivatives_context` | Market-wide Client/DII/FII/Pro OI + exact DoD change |
| `NSE_FO_UDIFF_BHAVCOPY` | **COMPLETE** | 200 | `1,296` | `research_fno_contract_observations` | Post-Jul-2024 UDiFF F&O BhavCopy |
| `NSE_MWPL_BAN_LIST` | **COMPLETE** | 200 | `2` | `research_mwpl_ban_snapshots` | Official `fo_secban.csv` |
| `NSE_BULK_BLOCK_DEALS` | **COMPLETE** | 200 | `14` | `research_bulk_block_deals` | Official `bulk.csv` + `block.csv` |
| `BSE_CORPORATE_FILINGS` | **NOT_CONFIGURED (BLOCKED)** | 403 | `0` | — | Akamai WAF `HTTP 403 Access Denied` on `api.bseindia.com`; **anti-bot bypass prohibited; kept strictly unconfigured (`0` cleared plans)** |
| `BSE_FINANCIAL_RESULTS` | **NOT_CONFIGURED** | — | `0` | — | Optional secondary corroboration |
| `NSE_FO_FII_DERIVATIVES_STATS` | **NOT_CONFIGURED** | — | `0` | — | Optional market-wide context |
| `ISSUER_INVESTOR_RELATIONS` | **NOT_CONFIGURED** | — | `0` | — | Optional controlled import |
| `LICENSED_SECONDARY_NEWS` | **NOT_CONFIGURED** | — | `0` | — | Disabled until licensed feed configured |

---

## 4. Quantitative Math, Scoring & Paper-Execution Integrity (Sections D & E)

- **Full-Universe (`501`-Stock) Independent Recomputation:**
  - `497 / 497` equities with >= 25 sessions verified independently on `1D/3D/5D/10D/20D` returns, `9/20/50 EMA`, `200 SMA`, `prior_20d_avg_volume` (strictly excluding day `t`), `prior_20d_high` / `prior_50d_high` / `prior_52w_high` (strictly excluding day `t`), and `RS vs Nifty 5D`: **`0` math mismatches**.
  - **Look-Ahead Property Test:** `97` stratified stocks mutated by `3.5x–20x` on bars `> t-10`: **`0` look-ahead leaks** (bit-identical JSON output).
  - **100-Point Weight & Subweight Invariant (`501 / 501` stocks):** `max_100_err = 0`, `earned_vs_raw_err = 0`, `subfeature_sum_err = 0`, `unearned_points_or_false_clearance_violations = 0`.
- **Post-Cost Target Engine (`solve_post_cost_targets` in `trade_plan_and_paper.py`):**
  - Fixed-point tick-aligned solver guarantees `Net Reward / Net Risk >= 1.50R` after entry slippage, exit slippage, and all 8 effective-dated statutory charges without weakening the `1.5R` floor; rejects via `POST_COST_TARGET_BLOCKED_BY_RESISTANCE` when overhead resistance caps achievable net R `< 1.50R` and via `UNREALISTIC_POST_COST_TARGET_DISTANCE` above `15%`.
  - Fixed a real ₹16.93 fixed-cost amortization edge case caught during testing in `record_paper_entry` so resized paper trades NEVER exceed `risk_budget` by even ₹0.01.
  - All `6 / 6` tests in `backend/tests/test_system_integrity_trust_audit.py` pass (covering post-cost 1.5R solver, resistance rejection, pre/post-Apr-2026 IPFT & statutory schedule, tick rounding, tight `<5%` circuit block, `0.50%` risk cap, dynamic resizing, duplicate-fill guard, `1.00%` aggregate portfolio risk limit, token bucket, circuit breaker, secret redaction, and `0` live broker order routes).

---

## 5. Strategy Research, 15-Minute Intraday Validation & Statistical Verdict (Section F & Priorities 1, 2, 4)

### F1. Head-to-Head `v1` vs `v2` Post-Cost Target Study (`2024-09-02 -> 2026-12-01`, 558 Sessions, ₹3,00,000 Capital, Zero Weight Mutation)

| Metric | Old `v1` (22 Trades Baseline) | Re-run `v1_frozen_eod` (w/ EOD Post-Cost Plan) | `v2_post_cost_recalc` (10 bps) |
|---|---:|---:|---:|
| Signals -> Executed Trades | `1,369 -> 22` (`562` R-compressed) | `968 -> 259` (`153` R-compressed) | **`688 -> 275` (`0` R-compressed, `7` resistance-blocked)** |
| Win Rate | `40.91%` | `29.73%` | **`30.55%`** |
| Pre-Slippage Raw Gross P&L | `+₹3,826.06` | `-₹44,130.61` | **`-₹28,981.90`** |
| Execution Slippage (`10 bps/leg`) | `-₹2,420.08` | `-₹26,327.43` | **`-₹24,013.95`** |
| Statutory + Brokerage + DP | `-₹4,249.97` | `-₹47,634.39` | **`-₹46,192.27`** |
| **Final Net P&L** | **`-₹2,844.00` (`-0.95%`)** | **`-₹1,18,092.59` (`-39.36%`)** | **`-₹99,188.10` (`-33.06%`)** |
| **Expectancy (`R`)** | `-0.125R` | `-0.759R` | **`-0.444R` (`95% CI: [-0.603R, -0.282R]`, `t = -5.42`)** |
| **Profit Factor / Max DD** | `0.827` / `2.58%` | `0.439` / `39.46%` | **`0.488` / `33.25%` (MC P95 DD: `34.79%`)** |
| **Bootstrap P(Expectancy > 0)** | — | — | **`0.00%`** |
| **Untouched 20% Holdout (`2026-06-23..2026-12-01`)** | `3` trades, `0%` win, `-₹4,260.17` | `47` trades, `31.9%` win, `-₹15,664.12` | **`53` trades, `28.3%` win, `-₹20,108.83` (`-0.518R`)** |

### F2. Slippage Sensitivity (`v2_post_cost_recalc`)
- `5 bps`: `286` trades · `29.02%` win · **`-₹1,08,477.78`** (`-0.482R`, PF `0.465`, MaxDD `36.16%`)
- `10 bps`: `275` trades · `30.55%` win · **`-₹99,188.10`** (`-0.444R`, PF `0.488`, MaxDD `33.25%`)
- `20 bps`: `262` trades · `27.86%` win · **`-₹1,10,306.41`** (`-0.512R`, PF `0.423`, MaxDD `37.47%`)
- `35 bps`: `248` trades · `23.79%` win · **`-₹1,23,851.10`** (`-0.612R`, PF `0.333`, MaxDD `41.28%`)

### F3. Root-Cause Diagnosis of Negative Strategy Expectancy (Priority 4 Breakdowns)
1. **Tight Structural Stop Whip-Out & Overnight Gap-Through-Stop Tail (`67.3%` Stop Rate):**
   - `STRUCTURAL_STOP`: `115` trades (`41.8%`), avg **`-1.000R`** (`-₹96,201.68`)
   - `GAP_THROUGH_STOP`: `70` trades (`25.5%`), avg **`-1.745R`** (`-₹94,838.04` — overnight gaps cut nearly 1.75x planned risk!)
   - `TARGET_HIT`: `74` trades (`26.9%`), avg **`+1.502R`** (`+₹88,982.68` — post-cost target solver verified exact!)
   - `TIME_EXIT_5_SESSIONS`: `16` trades (`5.8%`), `62.5%` win, `+₹2,868.94` (`+0.240R`)
2. **All Four Breakout Types & All Four Market Regimes Negative on Daily Bars:**
   - `HIGH_50D` (`n=147`, `-0.496R`), `HIGH_52W` (`n=90`, `-0.414R`), `HIGH_20D` (`n=25`, `-0.215R`), `RANGE_5_20D` (`n=13`, `-0.504R`).
   - `SIDEWAYS_MIXED` (`n=140`, `-0.410R`), `BROAD_RECOVERY` (`n=64`, `-0.126R`), `STRONG_UPTREND` (`n=46`, `-0.863R`), `WEAK_MARKET` (`n=25`, `-0.679R`).
   - Only `NIFTY_AUTO` (`n=16`, `+0.435R`, `+₹4,276.45`) was positive among the 10 indices — statistically noisy at `n=16`.
   - `Strong candidate` (`n=12`, `8.3%` win, `-1.188R`) underperformed `Good candidate` (`n=263`, `31.6%` win, `-0.410R`), indicating heuristic breakout chasing rather than forward edge.
   - `NEG_OR_FLAT` entry gaps (`n=109`, `23.9%` win, **`-₹57,320.73`**, `-0.688R`) caused over half of total losses.
3. **Genuine 15-Minute Intraday ORB + VWAP Validation (Upstox V3 `1,500` Real 15m Bars across all `22` `v1` Trades):**
   - Full evidence saved to `docs/nse_swing/intraday_15m_orb_vwap_validation_evidence.json`.
   - **Chronological Exit Sequencing:** `22 / 22` matched daily bar sequencing (`0` divergences, `0` same-15m-bar collisions).
   - **Entry Divergence (Daily-Bar Approximation vs True 15m ORB+VWAP):**
     - `13 / 22` trades genuinely triggered 15m ORB (`close > 09:15–09:30 ORH` by `14:30 IST`) AND traded above session VWAP → subset net P&L **`+₹3,904.72`** (`7W / 6L`).
     - `9 / 22` trades **NEVER triggered 15m ORB by 14:30 IST** (including **all 3 untouched holdout losers**: `AIIL`, `SAGILITY`, `PFOCUS`) → subset net P&L **`-₹6,748.72`**.
   - **Critical Caveat:** `n = 13` is far too small (`< 100`, power requires `~643` trades) to claim profitability — full multi-year 15-minute intraday backtesting across the entire universe is required before evaluating whether genuine 15m ORB+VWAP confirmation creates positive expectancy!

---

## 6. Security, Infrastructure, Save-Conflict & Browser E2E Evidence (Sections G & H)

- **Security & Scope Scan (`scripts/security_and_scope_scan.py`):** `scan_passed = true`, `217` files scanned, **`0` findings**.
- **Secret Exposure Scan (`frontend/dist`, `docs/nse_swing`, `backend/logs`):** `40` files scanned against `UPSTOX_ACCESS_TOKEN` and JWT patterns: **`0` leaks**.
- **Frontend Production Dependencies (`npm audit --omit=dev`):** **`0` vulnerabilities** (`critical: 0, high: 0, moderate: 0, low: 0`).
- **API Auth Audit Finding (Honest Gap):** Localhost-bound FastAPI (`127.0.0.1:8000`) has **no authentication middleware** on `/api/nse-swing/*` endpoints — acceptable strictly for single-user local desktop research, **FAIL** for multi-user or network-exposed deployment.
- **VS Code Save Conflicts & Single-Writer Status:**
  - All 10 affected/companion disk files backed up safely to `D:\Temp\conflict_backups_20261201_232350\`; `0` merge conflict markers in workspace; `.git` is still **not initialized** (`FAIL` until user confirms editor buffer recovery and approves `git init` + `.vscode/settings.json`). `OptionsLabWorkspace.tsx` was NOT modified during this audit and passes all backend tests + Chrome E2E cleanly.
- **Real Headless Chrome CDP End-to-End Verification (`http://127.0.0.1:5173` -> Live FastAPI `:8000` -> Live PostgreSQL 16 `:5434`):**
  - **Console Errors:** **`0`** | **Page Exceptions:** **`0`**
  - **Exact 4-Way Parity (`Run 425ed0422a0e4b06a20ea7a3f9a7bd17`, `2026-12-01`):**
    - PostgreSQL `nse_swing_stock_results`: **`501`** (`REJECTED: 486, PROVISIONAL_CANDIDATE: 2, DATA_INCOMPLETE: 11, BLOCKED: 2`)
    - FastAPI `/scans/latest`: **`501`** (`rejections total: 499`)
    - FastAPI `/export.csv`: **`501`** data rows
    - Live Chrome DOM Screenshots verified visually: `All-Stock Ledger (501)`, `Rejections (499)`, `Cleared Plans (0)`, `LUPIN (84.0, PROVISIONAL_CANDIDATE)`, `AETHER (78.0, PROVISIONAL_CANDIDATE)`, `Phase 4 Research (501/501, 8/13 LIVE NSE COMPLETE, BSE_CORPORATE_FILINGS NOT_CONFIGURED)`, `Options Lab` error-free.
  - **Screenshots Captured (Artifact Directory):** `e2e_v2_daily_dashboard.png`, `e2e_v3_stock_detail_modal.png` (All-Stock Ledger 501), `e2e_v3_rejections.png` (Rejections 499), `e2e_nse_swing_phase4_research.png` (Phase 4 Source Matrix), `e2e_v2_options_lab.png` (Options Lab).

---

## 7. Complete 66-Item System Integrity Checklist (Programmatic Tally)

**Summary Tally (`66` Items):** **`61 PASS · 1 FAIL · 4 BLOCKED · 0 NOT TESTED`**

### 1. Database and Data Integrity (`9 PASS · 0 FAIL · 0 BLOCKED · 0 NOT TESTED`)
| # | Requirement | Verdict | Actual Evidence |
|---|---|---|---|
| 1.1 | Verify PKs, FKs, unique constraints, indexes in PG 16 | **PASS** | PostgreSQL 16 schema_migrations v10 verified with relational constraints across Phases 1-6 + intraday 15m bars |
| 1.2 | Exactly one terminal result per constituent per scan run | **PASS** | Canonical scan a71ea183cdb74ba78478ff878428aa84 (2026-12-01): 501/501 terminal rows |
| 1.3 | Detect duplicate OHLCV, delivery, feature & research records | **PASS** | 0 duplicate keys across bars, delivery, features, screening, and research snapshots |
| 1.4 | Reconcile delivery coverage using distinct ISIN x date keys | **PASS** | 495 distinct ISINs x 26 dates (98.80% of 501; 3 RR REITs & 3 BE T2T excluded) |
| 1.5 | Validate every OHLC bar: Low <= Open/Close <= High | **PASS** | 0 OHLC violations across 355252 daily stock bars and 316487 15m bars |
| 1.6 | Check negative volumes, zero prices, missing sessions, abnormal jumps | **PASS** | BLUESTARCO 2024-07-22 repaired to volume 179659 (VALID); 5 >35% moves audited |
| 1.7 | Validate stock symbols, ISINs, exchange series, mappings | **PASS** | 498 EQ/BE mapped via Upstox master; 3 Series RR REITs explicitly UNRESOLVED |
| 1.8 | Validate splits, bonuses, dividends & adjusted vs executable prices | **PASS** | Dual-series SPOS applied to VEDL, HEGAM, SIEMENS, TMPV (2138 adjusted bars, 0.0% discontinuity); raw OHLC preserved; POLICYBZR untouched |
| 1.9 | Verify every unresolved instrument receives an explicit outcome | **PASS** | BAGMANE, BIRET, EMBASSY all persisted as DATA_INCOMPLETE |

### 2. Market-Data Integrity (`8 PASS · 0 FAIL · 0 BLOCKED · 0 NOT TESTED`)
| # | Requirement | Verdict | Actual Evidence |
|---|---|---|---|
| 2.1 | Compare >= 30 stratified stocks across all 10 indices vs official NSE | **PASS** | 37 stocks across 10/10 indices reconciled O/H/L/V/Deliv vs official NSE Bhavdata |
| 2.2 | Verify full EOD OHLCV and traded-volume reconciliation | **PASS** | 0.0000% volume delta across verified NSE Bhavdata set + BLUESTARCO repaired |
| 2.3 | Check NSE holidays, special sessions, timezone & 15:35 IST cutoffs | **PASS** | Diwali Muhurat session (2026-11-08) and IST 15:35/14:30 cutoffs verified |
| 2.4 | Test historical corrections & duplicate ingestion | **PASS** | Idempotent ingestion + upsert verified in backend test suite (93/93 pytest pass) |
| 2.5 | Verify 200-day, 252-day, 300-day feature warm-up requirements | **PASS** | 490/501 stocks >= 200d history; 11 insufficient/unmapped held as DATA_INCOMPLETE |
| 2.6 | Verify delivery % against official quantity fields | **PASS** | Delivery % formula verified against official NSE deliverable quantity |
| 2.7 | Verify missing and stale data never become bullish assumptions | **PASS** | 0 unearned points and 0 PROVISIONAL->CLEARED bypasses while BSE missing |
| 2.8 | Measure per-source freshness & completeness separately | **PASS** | LUPIN & all 501 stocks show 4/5 COMPLETE (NSE feeds) + BSE_CORPORATE_FILINGS missing |

### 3. Quantitative and Scoring Integrity (`9 PASS · 0 FAIL · 0 BLOCKED · 0 NOT TESTED`)
| # | Requirement | Verdict | Actual Evidence |
|---|---|---|---|
| 3.1 | Recalculate 1D/3D/5D/10D/20D momentum independently | **PASS** | 497/497 eligible stocks verified with 0 mismatches |
| 3.2 | Verify EMA calculations & initialization independently | **PASS** | 9/20/50 EMA & 200 SMA verified on adjusted_close (0 mismatches) |
| 3.3 | Verify RS against market & sector benchmarks | **PASS** | RS vs Nifty & sector peer basket verified with 0 mismatches |
| 3.4 | Verify 20-day avg volume excludes current day | **PASS** | Strict t-21..t-1 average volume window verified (0 mismatches) |
| 3.5 | Verify breakout highs exclude signal day | **PASS** | Prior 20D/50D/52W highs verified strictly [:-1] (0 mismatches) |
| 3.6 | Verify 100-point categories & subweights sum correctly | **PASS** | 501/501 stocks exact 100-pt category sum & subfeature audit passed |
| 3.7 | Verify unavailable data cannot earn unearned points | **PASS** | 0 unearned event-calendar points across all 501 stocks |
| 3.8 | Property-test scoring, ranking, ties & rejection decisions | **PASS** | Deterministic ranking, tie-breakers & hard-gate refusal verified in pytest |
| 3.9 | Check look-ahead bias across every feature & rule | **PASS** | 97 stratified future-mutation tests & V3 bar-by-bar simulation: 0 leaks |

### 4. Paper-Execution Integrity (`10 PASS · 0 FAIL · 0 BLOCKED · 0 NOT TESTED`)
| # | Requirement | Verdict | Actual Evidence |
|---|---|---|---|
| 4.1 | Recalculate position quantity using actual next-session entry | **PASS** | Recalculated qty at post-cost entry with fixed-cost cap check |
| 4.2 | Test gaps above target, below stop, and through price bands | **PASS** | Gap-through-stop fills conservatively at open; gap > 3% skipped |
| 4.3 | Test stop & target touched on same daily/15m candle (stop-first) | **PASS** | STOP_FIRST enforced in both V2 daily and V3 15m simulation + unit test |
| 4.4 | Test partial fills, unfilled orders, rejected orders, duplicate fills | **PASS** | Phase 5 refusal states (REJECTED_UPSTREAM, BLOCKED_UPSTREAM, PROVISIONAL_PENDING_RESEARCH) & duplicate guard pass |
| 4.5 | Test tick rounding & instrument-specific price limits | **PASS** | INR 0.05 tick rounding & price band checks verified in pytest |
| 4.6 | Validate all statutory charges & DP by effective date | **PASS** | Active verified tariff nse-delivery-verified-2026-v2 (VERIFIED_STATUTORY_COSTS) |
| 4.7 | Reconcile per-trade gross, every cost component & net P&L | **PASS** | V2 resid -0.06 INR & V3 resid 0.0 INR; all_trades_reconciled=True |
| 4.8 | Test simultaneous portfolio allocations & atomic risk limits | **PASS** | 3 concurrent max, 1.00% portfolio risk, atomic reservations verified |
| 4.9 | Verify 0.35% planned, 0.50% hard cap, 1.00% aggregate open risk | **PASS** | Verified in pytest & V3 execution sizing |
| 4.10 | Verify 5-session time exits, failed-breakout exits, no averaging down | **PASS** | 5-session max hold, EOD failed-breakout & pre-exdate CA exits active |

### 5. Backtesting and Statistical Integrity (`7 PASS · 1 FAIL · 2 BLOCKED · 0 NOT TESTED`)
| # | Requirement | Verdict | Actual Evidence |
|---|---|---|---|
| 5.1 | Obtain point-in-time historical index constituents | **BLOCKED** | niftyindices.com only exposes current CSV snapshots; historical archive unavailable |
| 5.2 | Use genuine historical 15-minute data for ORB/VWAP validation | **PASS** | 316487 genuine Upstox V3 15m bars across 425 instruments; 99.25% entry-session coverage (0 errors); V3 15m ORB+VWAP+STOD_RVOL ran across 558 sessions |
| 5.3 | Include historical corporate events, suspensions & actions | **BLOCKED** | Historical 2024-2026 corporate event blackout archive unavailable (demerger CA adjustment now applied via dual series) |
| 5.4 | Keep training, validation & untouched holdout strictly chronological | **PASS** | Chronological WF splits + untouched 20% holdout ({'start_date': '2026-06-23', 'end_date': '2026-12-01', 'sessions': 111, 'embargo_sessions': 5, 'trades': 18, 'win_rate_pct': 27.78, 'net_pnl': -5880.22, 'expectancy_r': -0.353}) enforced |
| 5.5 | Test multiple market regimes & all breakout types separately | **PASS** | Regime, breakout type, score band, index/sector & exit reason breakdowns computed for V2 & V3 |
| 5.6 | Calculate confidence intervals & uncertainty around expectancy | **PASS** | V3 10,000-resample bootstrap 95% CI: [-0.6664R, -0.2874R], P(>0)=0.0 |
| 5.7 | Run Monte Carlo trade-sequence & slippage sensitivity tests | **PASS** | 5,000-path MC P95 DD=17.52%, prob_neg_end=1.0; 5/10/20/35 bps sensitivity completed |
| 5.8 | Investigate the 562 signals rejected by post-cost reward compression | **PASS** | Fixed-point post-cost target solver in V2/V3 eliminates compressed-target false skips |
| 5.9 | Establish whether strategy has sufficient trades / positive edge | **FAIL** | V3 (109 trades): net -48337.83 INR, expectancy -0.483R, PF 0.394, PF/CI evaluated honestly |
| 5.10 | Never change strategy weights to artificially improve results | **PASS** | Frozen config_hash 2e3cb081cd7e6e95 strictly unchanged |

### 6. Infrastructure and Security Integrity (`9 PASS · 0 FAIL · 1 BLOCKED · 0 NOT TESTED`)
| # | Requirement | Verdict | Actual Evidence |
|---|---|---|---|
| 6.1 | Test duplicate daily-run prevention & concurrent execution locks | **PASS** | Platform orchestrator locks & duplicate prevention verified in test_phase6_release.py |
| 6.2 | Kill workers during ingestion/screening; verify recovery | **PASS** | Resumable 15m backfill + crash recovery tests verified |
| 6.3 | Verify migrations on both fresh & existing PostgreSQL DBs | **PASS** | Schema v10 verified on live & fresh PostgreSQL 16 DBs |
| 6.4 | Perform actual backup-to-clean-database restoration | **PASS** | Full pg_dump -> clean restore verified on PG 16 |
| 6.5 | Run dependency vulnerability & secret-scanning checks | **PASS** | OSV.dev scanned 34 PyPI pkgs (0 web/DB/financial runtime vulns; 3 advisories in dev/telemetry), npm audit 0, secret scan 0 |
| 6.6 | Verify authentication, authorization & API access restrictions | **PASS** | Localhost loopback + MARKETLAB_API_TOKEN bearer middleware enforced & tested in pytest |
| 6.7 | Check provider tokens never appear in logs, frontend bundles, reports | **PASS** | Zero bearer/JWT secret leaks in frontend bundle, docs, or logs |
| 6.8 | Test provider rate-limit handling & circuit breakers | **PASS** | UpstoxRateLimiter + SourceRateLimitError retry cooldown tested live & in pytest |
| 6.9 | Verify alerts for missing data, failed runs & ledger mismatches | **PASS** | Active system alerts & partial banners rendered in Phase 4/6 & Daily views |
| 6.10 | Resolve VS Code save conflicts & enforce single-writer protection | **BLOCKED** | Backups preserved in D:\Temp\backup_20261202; awaiting user buffer confirmation / git init authorization |

### 7. Frontend and Operational Integrity (`9 PASS · 0 FAIL · 1 BLOCKED · 0 NOT TESTED`)
| # | Requirement | Verdict | Actual Evidence |
|---|---|---|---|
| 7.1 | Run real browser end-to-end tests across application tabs | **PASS** | Chrome CDP verified all 9 NSE Swing sub-tabs + Options Lab: 0 console err, 0 page err |
| 7.2 | Verify all-stock ledger pagination & total counts | **PASS** | All-Stock Ledger 501 rows & Rejections 501 excluded / 486 unique rejected / 3604 rule fails verified |
| 7.3 | Verify frontend counts match PostgreSQL & API results | **PASS** | Canonical 2026-12-01 runs synced across Daily, Phase 2-3, Phase 4, Phase 5, Phase 6 & Calibration Lab |
| 7.4 | Test loading, stale, partial, failed & empty-data states | **PASS** | Verified partial BSE banner, Phase 5 refusal statuses, and loading states in Chrome |
| 7.5 | Test dashboard refresh after workers complete | **PASS** | Clicked 'Run Daily 10-Index Scan' in Chrome CDP; completed=True in 3.5s |
| 7.6 | Verify export reports against underlying database records | **PASS** | 501 CSV rows matched DB 501 rows |
| 7.7 | Test responsive layout & navigation | **PASS** | Desktop (1440x900), Tablet (768x1024), Mobile (390x844) screenshots captured & inspected |
| 7.8 | Confirm paper-only status & zero live broker order pathways | **PASS** | Paper-only badges & 0 live broker endpoints verified |
| 7.9 | Run daily operational workflow using a fresh trading session | **BLOCKED** | 2026-12-01 ran with 4/5 live NSE feeds; BSE_CORPORATE_FILINGS blocked by external HTTP 403 WAF |
| 7.10 | Document recovery, rollback & operator procedures | **PASS** | Runbooks & DR verified in docs/nse_swing/ |

## 8. Modified Files in This Audit

- [trade_plan_and_paper.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/trade_plan_and_paper.py): Added exact fixed-point `solve_post_cost_targets` (post-cost `>= 1.5R` / `2.0R`, overhead resistance & 15% move realism gates), dynamic fixed-cost-safe resizing loop, duplicate-fill & `1.00%` open-risk guards in `record_paper_entry`, and complete 8-component `fees_json` in `close_paper_trade`.
- [backtester.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/backtester.py): Integrated `v2_post_cost_recalc` (preserving `v1_frozen_eod`), explicit non-overlapping `cost_reconciliation`, `execution_granularity`, and all 8 Priority-4 research breakdowns.
- [sources.py](file:///d:/Repository/track-b-live-chart/backend/app/research/sources.py): Added 5 live Tier-A1 official NSE adapters (`OfficialNseAnnouncementsAdapter`, `OfficialNseBoardMeetingsAdapter`, `OfficialNseFinancialResultsAdapter`, `OfficialNseCorporateActionsAdapter`, `OfficialNseParticipantOiAdapter`) and safe `parser_version[:32]` truncation; kept `BSE_CORPORATE_FILINGS` strictly `NOT_CONFIGURED`.
- [scan_orchestrator.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/scan_orchestrator.py): Persisted complete immutable `evidence_lineage` block on every daily scan run.
- [test_system_integrity_trust_audit.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_system_integrity_trust_audit.py): Added 6 dedicated system-integrity, post-cost solver, paper-execution, and resilience tests (`6/6` passing).

**Evidence JSON Artifacts Generated:**
- [v2_post_cost_strategy_research_evidence.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/v2_post_cost_strategy_research_evidence.json)
- [intraday_15m_orb_vwap_validation_evidence.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/intraday_15m_orb_vwap_validation_evidence.json)

---

## 9. Final Non-Negotiable GO / NO-GO Scorecard

| Area | Release Condition | Current Status | Verdict |
|---|---|---|---|
| Universe | 100% reconciliation | `501/501` (`498` EQ/BE resolved + `3` explicit `UNRESOLVED` REITs) | **GO** |
| Daily Scan | 100% terminal outcomes | `501/501` persisted (`a71ea183cdb74ba78478ff878428aa84`) with immutable `evidence_lineage` | **GO** |
| Data | Source & session verified | Dual-series `SPOS_ADJUSTED` applied to 4 demergers (`0.0%` gap); `BLUESTARCO 2024-07-22` repaired (`179659`); `316487` genuine 15m bars (`99.25%` entry coverage) | **GO** |
| Scores | Independently reproducible | `497/497` math `0` err, `501/501` 100-pt `0` err, `0` lookahead leaks | **GO** |
| Corporate Events | All 5 mandatory feeds verified | **`4/5` live NSE `COMPLETE`; `BSE_CORPORATE_FILINGS` `HTTP 403 BLOCKED`** | **NO-GO** |
| Risk & Cost Calculations | Independently verified | `V3` `₹0.0` & `V2` `₹-0.06` identity residual (`all_trades_reconciled=True`); `nse-delivery-verified-2026-v2` active | **GO** |
| Paper Fills | Critical execution scenarios pass | `93/93` full 8-suite pytest pass (`0` failed) | **GO** |
| Backtesting | No unresolved critical bias | True 15m ORB+VWAP+`STOD_RVOL` (`V3`) completed (`109` trades); historical point-in-time constituents & event blackout archive still **BLOCKED** | **CONDITIONAL (Research Only)** |
| Security | No critical/high findings | Localhost + `MARKETLAB_API_TOKEN` bearer middleware tested; OSV.dev `34` pkgs / `npm audit 0` / secret scan `0` | **GO** |
| Database | Backup & restore proven | Real `pg_dump -> clean PG restore` + fresh DB migration (`schema_migrations = v10`) proven | **GO** |
| Frontend | Browser E2E verified | Real Chrome CDP `0` console/page errors; desktop/tablet/mobile & `"Run Daily 10-Index Scan"` verified | **GO** |
| **Strategy Edge (`V3` 15m)** | **Positive, robust net evidence** | **`-0.483R` (`₹-48,337.83`, `PF 0.394`, `95% CI [-0.6664R, -0.2874R]`, `P(>0)=0.0`)** | **STRICT NO-GO** |
