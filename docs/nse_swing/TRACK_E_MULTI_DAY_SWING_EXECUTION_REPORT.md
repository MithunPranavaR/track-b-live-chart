# Track E — Multi-Day (1–5 Session) Swing Execution & Portfolio Validation Report

**Generated:** 2026-12-07 (IST)  
**Repository:** `d:\Repository\track-b-live-chart`  
**Prior Verified Immutable Checkpoints:** `94fed9d` (`v3.1.0-verified-baseline`), `f63b83e` (Track A), `6f25cd9` (Track B), `25f8140` (Track C), `4bee880` (Track D)  
**Database Schema Migration:** PostgreSQL 16 (`marketlab-postgres` @ `127.0.0.1:5434/marketlab`) — **Migration v19** (`019_track_e_multi_day_swing_execution`)  
**Execution Mode:** `SWING_1_TO_5_SESSION` (strictly distinct from Track D's same-day ORB square-off simulator)  
**Immutable Batch Run ID:** `0145f77c-181f-4fac-9c3f-d010bc7e0f6f` (`24` experiments, `6,075` auditable trades, `4,784` daily mark-to-market equity points persisted to PostgreSQL 16)

---

## 1. Executive Verdicts (Strictly Separated)

| Assessment Axis | Verdict | Evidence Summary |
| :--- | :--- | :--- |
| **Engineering Release Verdict** | **`ENGINEERING_GO`** | All 8 Track D evidence gaps formally reconciled from PostgreSQL 16; effective-dated NSE statutory vs parametric friction cost engine audited and reconciled; Migration `v19` applied cleanly (`3` additive `track_e_*` tables); genuine `SWING_1_TO_5_SESSION` multi-day overnight simulator with canonical portfolio constraints (`nse_swing_strategy_config.yaml`) executed across **24 immutable experiments** (`5,935` filled trades spanning all `1d..5d` holding paths, `2,620` overnight CNC delivery holds, `4,063` portfolio-constraint rejections, `190` overnight stop gaps, `110` overnight target gaps, `274` Session-5 forced exits, `26` corporate-action-held trades with `₹17,157.70` dividend TSR); Quant Lab UI Section 8 built and live Chrome CDP verified (`14/14` checks, `0` console/page/HTTP errors); `39/39` backend tests passed; `tsc -b && vite build` clean (`0` errors); static security scan clean (`0` findings / `261` files); Tracks A–D (`4` experiments) and all `501` frozen `2026-12-04` forward paper signals strictly untouched. |
| **Trading-Edge Verdict** | **`TRADING_EDGE_NO_GO`** | **0 / 24** tested trials clear net-of-cost and statistical validation (BH-FDR + DSR + Newey-West HAC lag-5 + Circular Block Bootstrap + 4 purged 5-session walk-forward folds). Every permitted 1–5 session long-only breakout, delivery-momentum, sector-rotation, gap-up continuation, and daily-breakout swing portfolio **lost net capital and underperformed cost-adjusted passive Nifty 50** under BOTH `BASE` and `CONSERVATIVE` all-in costs across BOTH the Strict 12-Month Source-Verified Core (`-10.60%` to `-70.86%` net vs Nifty `-2.12%`) and the Broad 3-Month Reconstructed Sensitivity cohort (`-4.70%` to `-57.83%` net vs Nifty `+6.51%`), as well as the 3-Year PIT multi-regime window (`-62.88%` BASE / `-74.60%` CONSERVATIVE vs Nifty `+1.36%`). System MUST remain strictly **paper-only & research-only**. |

---

## 2. Formal 8-Point Track D Data-Coverage Reconciliation

Artifact: [`docs/nse_swing/TRACK_E_DATA_COVERAGE_AUDIT.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/TRACK_E_DATA_COVERAGE_AUDIT.json)  
Implementation: [`backend/app/quant_research/track_e_audit.py`](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/track_e_audit.py)

1. **Membership interval discrepancy (`1,074` interim log vs `857` final report):** **Resolved & SQL-verified.** Actual PostgreSQL `pit_index_membership_history` row count is **exact `857`** (`NIFTY_50: 61`, `AUTO: 19`, `BANK: 15`, `FIN_SERVICES: 25`, `IT: 11`, `METAL: 25`, `MIDCAP_150: 205`, `NEXT_50: 89`, `PHARMA: 25`, `SMALLCAP_250: 382`; `7,610` index-session reconciliations; `931` identity rows). The interim `1,074` count came from Track D Run #1 before monthly snapshot deduplication/coalescing merged contiguous monthly spans into non-overlapping intervals on Run #2.
2. **Nifty Next 50 (`116` unreconciled sessions):** **Retained explicitly as `PARTIAL_UNRECONCILED` and excluded from Strict-Coverage sample.** Consists of exactly 5 contiguous spans: four semi-annual rebalance month-end boundaries (`2024-03-01..27`: 18d/45, `2025-09-01..29`: 21d/46, `2026-03-02..27`: 18d/44, `2026-09-01..29`: 20d/45) plus `2026-04-01..2026-05-29` (`39` sessions, count `54` caused by NSE's 4 temporary Vedanta demerger placeholder tickers `DUMMYVEDL1..4`).
3. **Nifty Metal (`344` unreconciled sessions):** **Retained explicitly as `PARTIAL_UNRECONCILED` and excluded from Strict-Coverage sample.** Consists of 1 contiguous span (`2023-11-10..2025-03-27`, `23` resolved vs `15` expected) where circular replay lacked a direct monthly anchor prior to March 2025.
4. **The 11 unrecovered historically removed members:** **Forensically decomposed into 7 non-tradable NSE SPOS demerger placeholders + ONLY 4 genuine delisted/merged equities:**
   - **7 NSE Demerger Placeholder Dummies (non-tradable index weight stubs):** `DUMMYHDLVR` (HUL), `DUMMYSIEMS` (Siemens), `DUMMYTATAM` (Tata Motors), `DUMMYVEDL1`, `DUMMYVEDL2`, `DUMMYVEDL3`, `DUMMYVEDL4` (Vedanta).
   - **4 Genuine Delisted/Merged Equities (retained explicitly as residual survivorship limitation):** `GSPL` (Gujarat State Petronet), `ISEC` (ICICI Securities, merged Mar 2025), `JBCHEPHARM` (J.B. Chemicals, Jul 2026), `TV18BRDCST` (TV18 Broadcast, merged Oct 2024). Genuine removed-equity OHLCV recovery rate is therefore **`109 / 113` (`96.46%`)**.
5. **Exact per-symbol 15m date coverage distribution across 501 constituents:**
   - `3` REITs excluded (`0` sessions: `BAGMANE`, `BIRET`, `EMBASSY`)
   - `1` newly listed equity with `1–59` sessions (`HEGRAPHITE`: `6` sessions `2026-11-27..2026-12-04`, `149` bars)
   - `334` equities with `60–99` sessions (common 3-month window)
   - `98` equities with `100–199` sessions
   - `65` liquid core equities with `>= 200` sessions (12-month window; eligible equity quantiles: `min=6`, `P10=64`, `P25=75`, `median=89`, `P75=108`, `P90=260`, `max=298`)
6. **Why only 65 equities have 12 months of 15m history:** Intentional API-budget tiering in Track D under Upstox v3's `<= 25`-day chunk cap (`2,706/2,706` chunks succeeded): 12-month depth (`2025-12-01..2026-12-04`) was acquired for the 65 liquid core equities (Nifty 50 + Bank + IT) and 3-month depth (`2026-09-01..2026-12-04`) across all 498 eligible equities.
7. **Track D ORB study observation-period comparability:** **Confirmed non-uniform (`comparable_observation_periods = false`)** — 65 core symbols contributed ~248 sessions each while ~432 broader equities contributed ~65–110 sessions. **Remediation in Track E:** Track E strictly isolates balanced, uniform-window cohorts:
   - **Strict-Coverage Sample (`STRICT_PIT_VERIFIED_12M_CORE`):** 4 `100% SOURCE_VERIFIED_PIT` (`761/761`) indices (`NIFTY_50`, `NIFTY_BANK`, `NIFTY_FINANCIAL_SERVICES`, `NIFTY_IT`), uniform 12-month genuine 15m window (`2025-12-01..2026-12-04`, `65` equities).
   - **Broad Reconstructed Sensitivity Sample (`RECONSTRUCTED_COMMON_3M_498`):** All 10 indices (explicitly flagging circular-reconstructed & partial-unreconciled indices), uniform 3-month genuine 15m window (`2026-09-01..2026-12-04`, `497` equities).
   - **Full 3-Year PIT Sensitivity (`FULL_3Y_PIT_DAILY_FALLBACK`):** `2024-09-02..2026-12-04` for daily-confirmed `TE05`, using genuine 15m bars whenever present and explicitly flagging `EXECUTION_FALLBACK_DAILY_OHLC_CONSERVATIVE` when 15m data is absent (never fabricating intraday bars).
8. **Exhaustive Corporate-Action Validation Coverage:** Distinguished all **`1,931`** audited events (`1,034` final div, `758` interim div, `44` bonus, `42` special div, `34` split, `12` rights, `7` demerger) from Track D's `6/6` sample, AND independently tested **ALL `78` stock splits (`34`) and bonus issues (`44`)** across the entire window: **`78 / 78` (`100%`) `CONTINUOUS_ADJUSTED`**, **`0`** discontinuities flagged, **`0`** missing bars around ex-dates.

---

## 3. Effective-Dated Execution Cost Model Audit (Statutory vs Estimated Friction)

Artifact: [`docs/nse_swing/TRACK_E_EXECUTION_COST_AUDIT.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/TRACK_E_EXECUTION_COST_AUDIT.json)

- **Effective-Dated NSE Schedules Reconciled Across 4 Historical Regimes:**
  - `< 2024-04-01`: NSE txn `0.00345%` + IPFT `0.00010%`
  - `2024-04-01..2024-09-30`: NSE txn `0.00322%` + IPFT `0.00010%`
  - `2024-10-01..2026-02-28`: NSE txn `0.00297%` + IPFT `0.00010%` (SEBI True-to-Label)
  - `>= 2026-03-01`: NSE txn `0.0030699%` + IPFT `0.0000001%` (NSE/F&A/66731)
- **Settlement-Aware Accuracy:** Automatically applies **Day-1 Intraday Cash Settlement** (`0.025%` sell-only STT, `0.003%` buy stamp, `₹0` DP, `min(₹20, 0.05%)` brokerage) when a stop/target exits on Day 1, and **Overnight CNC Equity Delivery Settlement** (`0.10%` buy & sell STT, `0.015%` buy stamp, Upstox `₹23.60` GST-inclusive DP charge on sell, `min(₹20, 2.5%)` brokerage) whenever held overnight (`>= 2` sessions). Reconciles to canonical `DeliveryCostModel` (`₹271.02` vs `₹271.05` on effective turnover for a `₹90,000` Upstox CNC trade).
- **Strict Separation of Estimated Execution Friction (Disclosed Uncertainty):** Because NSE L1/L2 bid-ask quotes and tick prints are unavailable from Upstox 15m OHLCV, friction is explicitly modeled as:
  - **`BASE`**: `10.0 bps/leg` slippage (matches `risk.slippage_bps: 10.0`) + square-root participation market impact `min(15 bps, 1.5 + 35*sqrt(order_val/bar_val))` per leg + `5 bps` gap-stop surcharge.
  - **`CONSERVATIVE`**: `20.0 bps/leg` slippage + `2x` liquidity impact (capped `30 bps/leg`) + `15 bps` gap-stop surcharge.

| Capital Scenario | Max 30% Position | Cost Scenario | Statutory (₹ / bps) | Est. Friction (₹ / bps) | All-In Round-Trip CNC (₹ / bps) |
| ---: | ---: | :---: | :---: | :---: | :---: |
| ₹1,00,000 | ₹30,000 | BASE | ₹137.55 / 45.85 bps | ₹80.50 / 26.83 bps | **₹218.05 / 72.68 bps** |
| ₹1,00,000 | ₹30,000 | CONSERVATIVE | ₹137.56 / 45.85 bps | ₹161.00 / 53.67 bps | **₹298.56 / 99.52 bps** |
| ₹3,00,000 | ₹90,000 | BASE | ₹271.05 / 30.12 bps | ₹266.77 / 29.64 bps | **₹537.82 / 59.76 bps** |
| ₹3,00,000 | ₹90,000 | CONSERVATIVE | ₹271.07 / 30.12 bps | ₹533.53 / 59.28 bps | **₹804.61 / 89.40 bps** |
| ₹5,00,000 | ₹1,50,000 | BASE | ₹404.56 / 26.97 bps | ₹473.60 / 31.57 bps | **₹878.16 / 58.54 bps** |
| ₹5,00,000 | ₹1,50,000 | CONSERVATIVE | ₹404.59 / 26.97 bps | ₹947.20 / 63.15 bps | **₹1,351.79 / 90.12 bps** |

---

## 4. Multi-Day (`SWING_1_TO_5_SESSION`) Portfolio & Walk-Forward Validation Results

Artifacts: [`docs/nse_swing/TRACK_E_PORTFOLIO_PARITY_REPORT.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/TRACK_E_PORTFOLIO_PARITY_REPORT.json) & [`docs/nse_swing/TRACK_E_WALK_FORWARD_RESULTS.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/TRACK_E_WALK_FORWARD_RESULTS.json)  
Implementation: [`backend/app/quant_research/swing_execution.py`](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/swing_execution.py)

### Canonical Portfolio Constraints Enforced (Never Relaxed)
- Max concurrent positions: **`3`** | Risk per trade: **`0.35%`** (hard max `0.50%`) | Max open portfolio risk: **`1.00%`**
- Min cash reserve: **`>= 25%`** | Max deployed capital: **`<= 75%`** | Max single position: **`<= 30%`** | Max positions per sector: **`1`**
- Structural stops (`0.35%–2.50%`, **ZERO ATR**), max hold **`5` NSE sessions**, **no averaging down**, **no stop widening**, **10 prohibited executable strategies hard-blocked via `assert_permitted_strategy_spec()`**.

### Execution Realism Proven Across All 24 Immutable Experiments
- **Aggregate Trades & Holding Paths:** `5,935` filled (`2` partial fills, `140` unfilled gap-chase/thin orders, `4,063` portfolio-constraint rejections: `2,391` max-concurrent-3, `1,328` sector-cap, `310` already-open no-averaging-down, `34` cash-reserve/deploy-cap).
- **All 1–5 Session Holding Paths Exercised:** `1d: 3,315` (`INTRADAY_SAME_DAY`), `2d: 1,477`, `3d: 500`, `4d: 237`, `5d: 406` (`2,620` overnight `CNC_DELIVERY_OVERNIGHT` multi-day holds!).
- **Exit Breakdown:** `STOP_HIT: 3,772`, `TARGET_HIT: 1,461`, `FORCED_EXIT_SESSION_5_MAX_HOLD: 274`, `OVERNIGHT_GAP_THROUGH_STOP: 190`, `OVERNIGHT_GAP_THROUGH_TARGET: 110`, `AMBIGUOUS_CONSERVATIVE_STOP_FIRST: 86`, `WINDOW_END_FORCED_EXIT: 42`.
- **Execution Data Basis Explicitly Tagged:** `4,948` `APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST` (genuine 15m bars) + `987` `EXECUTION_FALLBACK_DAILY_OHLC_CONSERVATIVE` (explicitly flagged on 2024–2025 `TE05` dates without 15m bars; zero fabricated intraday bars).
- **Corporate Actions During Multi-Day Hold:** `26` trades held through corporate-action ex-dates (`₹17,157.70` cash-dividend TSR credited cleanly).

### Complete 24-Trial Portfolio Validation Table (BH-FDR & DSR Adjusted Over All `N = 24` Trials)

| Hypothesis | Coverage Tier | Cost / Cap | Filled | Avg Hold | Gross % | Net % | Nifty BM | vs Nifty | Max DD | NW `t` | FDR `q` | DSR | Purged Folds | Verdict |
| :--- | :--- | :---: | ---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `TE01_BREAKOUT_15M_ORB_VWAP_SWING` | STRICT 12M CORE | BASE / ₹3L | 499 | 1.59d | -17.78% | **-58.77%** | -2.12% | -56.65% | -58.77% | -9.30 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE01_BREAKOUT_15M_ORB_VWAP_SWING` | STRICT 12M CORE | CONS / ₹3L | 499 | 1.59d | -15.62% | **-70.86%** | -2.12% | -68.74% | -70.86% | -10.43 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE02_DELIVERY_MOMENTUM_VWAP_SWING` | STRICT 12M CORE | BASE / ₹3L | 144 | 1.99d | -3.15% | **-19.55%** | -2.12% | -17.44% | -19.87% | -4.21 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE02_DELIVERY_MOMENTUM_VWAP_SWING` | STRICT 12M CORE | CONS / ₹3L | 144 | 1.99d | -3.16% | **-27.12%** | -2.12% | -25.01% | -27.12% | -5.38 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE03_RS_SECTOR_ROTATION_ORB_SWING` | STRICT 12M CORE | BASE / ₹3L | 212 | 2.58d | +0.68% | **-21.71%** | -2.12% | -19.59% | -24.82% | -2.73 | 0.008 | 0.0% | 1/4 | `GROSS_POSITIVE_KILLED_BY_COSTS_NO_GO` |
| `TE03_RS_SECTOR_ROTATION_ORB_SWING` | STRICT 12M CORE | CONS / ₹3L | 212 | 2.58d | +0.27% | **-31.12%** | -2.12% | -29.00% | -32.64% | -4.07 | 0.000 | 0.0% | 0/4 | `GROSS_POSITIVE_KILLED_BY_COSTS_NO_GO` |
| `TE04_GAP_UP_CONTINUATION_15M_SWING` | STRICT 12M CORE | BASE / ₹3L | 78 | 2.85d | -1.97% | **-10.60%** | -2.12% | -8.49% | -11.02% | -2.97 | 0.004 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE04_GAP_UP_CONTINUATION_15M_SWING` | STRICT 12M CORE | CONS / ₹3L | 78 | 2.85d | -1.93% | **-14.29%** | -2.12% | -12.17% | -14.29% | -3.95 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN` | STRICT 12M CORE | BASE / ₹3L | 90 | 2.03d | -5.22% | **-13.95%** | -2.12% | -11.83% | -14.05% | -3.05 | 0.003 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN` | STRICT 12M CORE | CONS / ₹3L | 90 | 2.03d | -5.25% | **-18.55%** | -2.12% | -16.43% | -18.65% | -3.89 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE01_BREAKOUT_15M_ORB_VWAP_SWING` | BROAD 3M RECON | BASE / ₹3L | 424 | 1.30d | -7.55% | **-43.31%** | +6.51% | -49.82% | -43.92% | -5.29 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE01_BREAKOUT_15M_ORB_VWAP_SWING` | BROAD 3M RECON | CONS / ₹3L | 424 | 1.30d | -6.92% | **-57.83%** | +6.51% | -64.34% | -58.21% | -6.23 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE02_DELIVERY_MOMENTUM_VWAP_SWING` | BROAD 3M RECON | BASE / ₹3L | 126 | 1.90d | -6.03% | **-19.09%** | +6.51% | -25.61% | -19.09% | -3.73 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE02_DELIVERY_MOMENTUM_VWAP_SWING` | BROAD 3M RECON | CONS / ₹3L | 126 | 1.90d | -5.86% | **-25.28%** | +6.51% | -31.79% | -25.28% | -4.45 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE03_RS_SECTOR_ROTATION_ORB_SWING` | BROAD 3M RECON | BASE / ₹3L | 127 | 2.26d | -0.09% | **-12.64%** | +6.51% | -19.15% | -12.64% | -1.96 | 0.054 | 0.0% | 2/4 | `TRADING_EDGE_NO_GO` |
| `TE03_RS_SECTOR_ROTATION_ORB_SWING` | BROAD 3M RECON | CONS / ₹3L | 127 | 2.26d | -0.05% | **-18.24%** | +6.51% | -24.75% | -18.24% | -2.81 | 0.007 | 0.0% | 1/4 | `TRADING_EDGE_NO_GO` |
| `TE04_GAP_UP_CONTINUATION_15M_SWING` | BROAD 3M RECON | BASE / ₹3L | 45 | 2.64d | -0.01% | **-4.70%** | +6.51% | -11.21% | -6.28% | -1.07 | 0.285 | 0.1% | 3/4 | `TRADING_EDGE_NO_GO` |
| `TE04_GAP_UP_CONTINUATION_15M_SWING` | BROAD 3M RECON | CONS / ₹3L | 45 | 2.64d | +0.04% | **-6.83%** | +6.51% | -13.34% | -7.75% | -1.43 | 0.159 | 0.0% | 3/4 | `GROSS_POSITIVE_KILLED_BY_COSTS_NO_GO` |
| `TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN` | BROAD 3M RECON | BASE / ₹3L | 63 | 2.05d | -3.02% | **-8.82%** | +6.51% | -15.33% | -8.82% | -2.06 | 0.045 | 0.0% | 2/4 | `TRADING_EDGE_NO_GO` |
| `TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN` | BROAD 3M RECON | CONS / ₹3L | 63 | 2.05d | -2.87% | **-11.84%** | +6.51% | -18.34% | -11.84% | -2.56 | 0.013 | 0.0% | 1/4 | `TRADING_EDGE_NO_GO` |
| `TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN` | 3Y DAILY FALLBACK | BASE / ₹3L | 664 | 1.84d | -17.94% | **-62.88%** | +1.36% | -64.24% | -63.05% | -7.85 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN` | 3Y DAILY FALLBACK | CONS / ₹3L | 661 | 1.84d | -15.21% | **-74.60%** | +1.36% | -75.96% | -74.71% | -10.09 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE01_BREAKOUT_15M_ORB_VWAP_SWING` | STRICT 12M CORE | BASE / ₹1L | 495 | 1.60d | -15.83% | **-64.27%** | -2.12% | -62.15% | -64.28% | -10.05 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |
| `TE01_BREAKOUT_15M_ORB_VWAP_SWING` | STRICT 12M CORE | BASE / ₹5L | 499 | 1.59d | -18.39% | **-56.88%** | -2.12% | -54.76% | -56.88% | -9.07 | 0.000 | 0.0% | 0/4 | `TRADING_EDGE_NO_GO` |

### Quantitative Diagnosis
1. **Why 1–5 session NSE breakouts lost net capital across all 24 portfolio simulations:** Short-horizon NSE cash-equity breakouts exhibit slight negative gross expectancy (`-0.01%` to `-18.39%` gross across windows, consistent with Track A/D where `H04` Confirmed Breakout was significantly contrarian at `t = -2.89`), while tight canonical structural stops (`0.35%–2.50%`) force average holding times of `1.3–2.9` sessions and high turnover (`31.5x–179.4x`). Even when a setup achieves positive gross return (`TE03` `+0.68%` gross on 212 trades), `~53 bps/trade` all-in BASE cost (`₹35,348` statutory + `₹31,824` estimated friction) overwhelms gross profit and converts it to `-21.71%` net.
2. **Portfolio risk constraints protected capital:** Counterfactual standalone net returns of the `4,063` candidates rejected by max-3 concurrent / sector / cash-reserve caps were consistently negative (`-0.33%` to `-1.24%` per trade).
3. **Small-ticket fee sensitivity:** At `₹1,00,000` capital (`₹30,000` max 30% position), Upstox fixed delivery brokerage + DP charges (`₹70.80` = `23.6 bps`) pushed `TE01` net return to `-64.27%` vs `-58.77%` at `₹3L` and `-56.88%` at `₹5L`.

---

## 5. Quant Research Lab UI, Tests, Security Scan & Remaining Limitations

- **Quant Research Lab UI Section 8:** Added `8. Multi-Day Swing Execution & Portfolio Validation` in [`QuantResearchLabPanel.tsx`](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/QuantResearchLabPanel.tsx) powered by cached `GET /api/nse-swing/quant-lab/track-e-swing` ([`api.py`](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/api.py): cold `656.4 ms` → warm **`25.8 ms`** `X-Cache: HIT` → ETag **`304` `6.3 ms`**). Live Chrome CDP (`1600×960`) verified **14/14** assertions, SVG portfolio equity curve vs Nifty 50, all-in cost split, purged walk-forward table, Track D 8-point reconciliation, **`0`** console errors, **`0`** page errors, **`0`** HTTP errors.
- **Automated Verification:**
  - [`test_track_e_multi_day_swing.py`](file:///d:/Repository/track-b-live-chart/backend/tests/test_track_e_multi_day_swing.py) (`4/4` passed) + full 7-suite backend regression (`39/39` passed including Migration `v19` backup/restore drill & 2x universe load benchmark).
  - Frontend production build (`npm --prefix frontend run build`, `tsc -b && vite build`): **PASSED (`0` errors, 7.54s)**.
  - Static security & scope scan (`backend/scripts/security_and_scope_scan.py`): **PASSED (`261` files scanned, `0` findings)**.
- **Explicit Remaining Limitations (Never Concealed):**
  1. **No NSE L1/L2 order-book or tick data:** Sub-15m ordering inside ambiguous bars uses `APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST` (`86` trades), and execution friction is a disclosed parametric estimate.
  2. **15m history depth asymmetry:** Full 12-month genuine 15m coverage covers `65` liquid core equities; `497`-equity broad coverage covers `3` months (`2026-09-01..2026-12-04`); earlier 2024–2025 `TE05` dates explicitly fall back to `EXECUTION_FALLBACK_DAILY_OHLC_CONSERVATIVE`.
  3. **Residual PIT limits:** `NIFTY_NEXT_50` (`116` sessions) and `NIFTY_METAL` (`344` sessions) remain `PARTIAL_UNRECONCILED` (excluded from Strict 12M Core), and `4` genuinely delisted/merged equities (`GSPL`, `ISEC`, `JBCHEPHARM`, `TV18BRDCST`) lack Upstox historical candles.
  4. **Burned Historical Holdout:** All historical data `<= 2026-12-04` is `DISCOVERY_BURNED_HOLDOUT`; any future candidate strategy requires clean forward paper validation `> 2026-12-04` via `quant_forward_paper_log` (`501` frozen baseline rows preserved untouched).

---

## 6. Rollback & Operations

- **Rollback to Track D (keep Tracks A–D):** `git checkout 4bee880`
- **Migration v19** is strictly additive (`track_e_swing_experiments`, `track_e_swing_trades`, `track_e_portfolio_equity`); zero modifications to Tracks A–D tables or production scoring weights.
- **Local Dev Server:** Restart your local `uvicorn` on port `8000` once after pulling so both `/api/nse-swing/quant-lab/track-d-integrity` and `/api/nse-swing/quant-lab/track-e-swing` are served on port `8000`.
