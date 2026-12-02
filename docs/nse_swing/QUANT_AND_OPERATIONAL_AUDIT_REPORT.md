# NSE Swing-Trading Engine — Quantitative & Operational Correctness Audit Report

**Audit Date:** 2026-12-01 23:20 IST  
**Live Database:** PostgreSQL 16 (`127.0.0.1:5434/marketlab`, `schema_migrations = v10`)  
**Scope Lock Verification:** Strictly Long-Only NSE Cash Equity · Locked 10-Index Union · Paper-Only · Zero Live Broker Orders · Zero ATR / Pullback / Retest / Candlestick-Pattern / Short-Selling / Averaging-Down  
**Final Release Assessment:** **NO-GO FOR LIVE CAPITAL** (Research & Paper-Only Workstation; strategy has negative net post-cost expectancy `-0.125R` across 2.25 years and 5 mandatory corporate-event feeds remain `NOT_CONFIGURED`).

---

## 1. Root Causes Identified & Resolved (All 5 Mandatory Audit Areas)

| # | Audit Issue | Verified Root Cause | Permanent Fix Implemented |
| :--- | :--- | :--- | :--- |
| **1** | **501 Universe vs 498 All-Stock Ledger & `nse_swing_stock_results`** (plus `Rejections (100)` tab badge) | 3 active Nifty index constituents are **series `RR` REITs** (`BAGMANE` / `INE2OVN25015` in Nifty Smallcap 250, `BIRET` / `INE0FDU25010` in Nifty Smallcap 250, `EMBASSY` / `INE041025011` in Nifty Midcap 150) with `instrument_id = NULL` on `nse_swing_index_constituents`. `scan_orchestrator.py` lines 470–472 executed `if not iid: continue`, silently dropping all 3 from `nse_swing_stock_results`. In the UI, `NseSwingWorkspace.tsx` displayed `rejections.length` (page 1 size `100`) instead of `rejRes.total`. | `scan_orchestrator.py` now registers/links honest `instrument_status="UNRESOLVED"` (`provider_instrument_key=None`) stubs in `nse_swing_instruments` and persists explicit `DATA_INCOMPLETE` (`ELIG-002: Unsupported series or unresolved instrument (RR)`) rows in `nse_swing_stock_results` for every unmapped constituent (**501 / 501** reconciled). `NseSwingWorkspace.tsx` now binds `rejectionsTotal` (`rejRes.total`). |
| **2** | **9 `ALL GATES PASS` Candidates & 9 Trade Plans Despite Unconfigured Corporate Feeds** | `screening_and_scoring.py` computed `event_safe = (len(blackout_events) == 0)` unconditionally. With `0` rows in `nse_swing_corporate_events` (because corporate announcement/results/board-meeting/corporate-action feeds are `NOT_CONFIGURED`), `ELIG-009` falsely returned `PASS ("CLEAR")`, awarded **`event_calendar_safety = 2.0/2`** (amplified to **`2.50/10`** on cash-only stocks via `1.25x` F&O redistribution!), promoted all 9 breakouts to `TRADE_CANDIDATE`, and created 9 `NseSwingTradePlan` rows (even pushing `ESCORTS` with `73.0/90` technical score above 75). Also `/api/nse-swing/plans` did not filter to the latest scan when `run_id` was omitted. | Added strict `corporate_events_feed_verified` & `deals_feed_verified` verification in `scan_orchestrator.py` (checked against `research_source_fetch_runs` for all 5 mandatory corporate feeds) and `screening_and_scoring.py`. When unverified: `ELIG-009` fails `DATA_INCOMPLETE (NOT_CONFIGURED)`, `event_calendar_safety = 0.0/2`, NO `1.25x` inflation, technically qualified breakouts are classified strictly as **`PROVISIONAL_CANDIDATE`** with **`0`** cleared `NseSwingTradePlan` rows. Scoped `/api/nse-swing/plans` to latest scan run and separated `Cleared` vs `Provisional` vs `Pre-Breakout` panels in `NseSwingWorkspace.tsx`. |
| **3** | **EOD Scan One Session Behind (`2026-11-30` Shown on `2026-12-01` Night)** | `2026-12-01` was a normal NSE session (closed 15:30 IST). Official NSE archives (`sec_bhavdata_full_01122026.csv`, `BhavCopy_NSE_FO_0_0_0_20261201_F_0000.csv.zip`, `bulk.csv`, `block.csv`, `fo_secban.csv`) were ALL published (`HTTP 200`), while Upstox V3 `/v3/historical-candle/{key}/days/1` stops at `T-1` (`2026-11-30`) until overnight rollover — serving today's completed bar at `/v3/historical-candle/intraday/{key}/days/1`. Furthermore, the UI showed green `EOD HISTORICAL: READY` without checking `expected_session`. | Updated `UpstoxMarketDataAdapter.get_daily_candles()` in `adapters.py` to fetch today's completed bar from `/v3/historical-candle/intraday/{key}/days/1` strictly after `15:35 IST` (verified `₹0.00` price diff and `0.000%` volume diff against official NSE `sec_bhavdata_full_01122026.csv`). Added explicit 3-date `session_freshness` (`latest_expected_trading_session`, `latest_available_complete_data_session`, `latest_completed_scan_session`, `is_current`) in `ingestion_orchestrator.py`, `/api/nse-swing/universe/summary`, and `NseSwingWorkspace.tsx`. Ingested 3 full years (`2023-11-10` → `2026-12-01`, `758` sessions) and ran the full Phases 1–6 pipeline for `2026-12-01`. |
| **4** | **Losing 3-Month Backtest (`-₹12,139.56`, `-0.618R`, 19 Trades)** | Trade-by-trade autopsy uncovered 4 concrete execution/simulation bugs in `backtester.py` (ZERO weight curve-fitting): (1) **Gap-Past-Target bug**: Trade #10 (`HDFCBANK`, `2026-11-11`) gapped open at `₹810.91` — **above its own `target_1` (`₹809.50`)** — entered blindly, and exited as `"TARGET_HIT"` at `₹808.69` for a `-₹517.17` loss; (2) **Unchecked Gap-Stretched Stops & Stale EOD Qty**: Trade #02 (`SARDAEN`, stop stretched to `2.55%`, actual risk doubled to `₹2,038` → `-₹3,570.02` gap-through-stop loss) and Trade #17 (`HONASA`, stop `3.04%` > `2.50%` cap, risk doubled to `₹1,960` → `-₹2,234.21`); (3) **Missing survivorship & historical event caveats**; (4) **Only 3 months / 19 trades** (insufficient statistical power). | Fixed all `t+1` execution gates in `backtester.py` (reject `adj_entry >= active_tgt`, re-check actual stop distance `[0.35%, 2.50%]`, dynamically re-size `qty` at actual `t+1` fill price so risk never exceeds `0.35%`, re-verify post-cost `net_r >= 1.5R`, add `bisect_right` O(log N) indexing, 3-fold chronological walk-forward + 5-session embargo + untouched 20% holdout + explicit survivorship/event/daily-bar caveats). Ran 3-month before/after study and full **2.25-year (558-session) multi-regime walk-forward validation** without altering a single strategy weight. |
| **5** | **Deeper Mathematical, Recovery & Audit-Lineage Verification** | Four intermediate crashed/aborted runs from earlier debugging remained mislabelled (`c15cfc206279` marked `COMPLETED` with 0 stocks; 3 FK-crashed `research_runs` stuck `RUNNING`). Independent math verification and Upstox-vs-NSE price/volume reconciliation had not yet been documented. | Reconciled all 4 historical run statuses to `FAILED` with explicit supersession lineage; ran zero-shared-code independent financial math verification (`0/5` mismatches), Upstox-vs-NSE `2026-12-01` cross-check (`₹0.00` / `0.000%` diff), 501/501 DB-to-API reconciliation, 45/45 Phase 1+Audit pytest, 37/37 Phases 2–6 pytest, 37/37 live API checks, security scan (`0` findings), and frontend production build (`0` errors). |

---

## 2. Files Changed

| File | Summary of Changes |
| :--- | :--- |
| [adapters.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/adapters.py) | Widened Upstox V3 `days/1` chunk window to `1200d` (3+ years in 1 call/stock); added post-15:35 IST current-session EOD bar retrieval via `/v3/historical-candle/intraday/{key}/days/1`. |
| [cli.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/cli.py) | Adjusted backfill rate-limiter ceiling to `4/s`, `200/min`, `1500/30min` (still well below Upstox official `50/s`, `500/min`, `2000/30min`) for 3-year + post-close dual-call backfills. |
| [screening_and_scoring.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/screening_and_scoring.py) | Added `corporate_events_feed_verified` & `deals_feed_verified`; enforced `ELIG-009: DATA_INCOMPLETE (NOT_CONFIGURED)` and `event_calendar_safety = 0.0/2` when unconfigured; prohibited `1.25x` inflation on unverified feeds; separated `PROVISIONAL_CANDIDATE` from cleared `TRADE_CANDIDATE`/`ENTRY_READY`. |
| [scan_orchestrator.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/scan_orchestrator.py) | Eliminated `if not iid: continue` drop (registers honest `UNRESOLVED` instrument stubs so `501/501` persist); verified corporate/deal feed completeness against DB; persisted `NseSwingTradePlan` strictly for cleared candidates only (`0` while corporate feeds `NOT_CONFIGURED`). |
| [ingestion_orchestrator.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/ingestion_orchestrator.py) | Added explicit 3-date `session_freshness` block (`latest_expected_trading_session`, `latest_available_complete_data_session`, `latest_completed_scan_session`, `is_current`, `freshness_status`) to `get_history_completeness_summary()`. |
| [nse_swing.py](file:///d:/Repository/track-b-live-chart/backend/app/api/nse_swing.py) | Surfaced `session_freshness` in `/api/nse-swing/universe/summary`; scoped `/api/nse-swing/plans` to latest scan run when `run_id` is omitted. |
| [backtester.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/backtester.py) | Fixed `t+1` gap-above-target, stop-distance bounds, dynamic `qty` re-sizing, and post-cost `R >= 1.5` execution gates; added `signal_date`, `skipped_execution_gates`, 3-fold chronological walk-forward + untouched 20% holdout + 5-session embargo, honest survivorship/event/daily-bar caveats, and `bisect_right` indexing. |
| [nse-swing.ts](file:///d:/Repository/track-b-live-chart/frontend/src/types/nse-swing.ts) | Added `NseSwingSessionFreshness` TypeScript interface. |
| [NseSwingWorkspace.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/NseSwingWorkspace.tsx) | Added 3-date session freshness header & honest `EOD CURRENT` vs `BEHIND EXPECTED SESSION` badge; fixed `Rejections (N)` badge to use `rejRes.total`; replaced `"ALL GATES PASS"` with explicit `Cleared` vs `Technically Qualified — Provisional Only (Awaiting Corporate Feeds)` vs `Pre-Breakout` separation. |
| [test_nse_swing_engine_e2e.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_nse_swing_engine_e2e.py) | Added 2 audit regression tests proving unmapped series `RR` REITs reconcile 100%, unconfigured corporate feeds produce `PROVISIONAL_CANDIDATE` + `0` plans + `0.0` event safety pts, and backtester emits caveats + prevents `TARGET_HIT` losses. |

---

## 3. Before / After Evidence & Live PostgreSQL 16 SQL Row Counts

### 3.1 Before vs After Reconciliation Summary

| Metric | Before Audit (`2026-11-30`) | After Audit (`2026-12-01`) | Status |
| :--- | :--- | :--- | :--- |
| Active Index Snapshots | `10 / 10` | `10 / 10` | Reconciled |
| Unique Universe Constituents | `501` | `501` | Reconciled |
| `nse_swing_stock_results` (Latest Scan) | **`498`** (3 REITs dropped) | **`501`** (`BAGMANE`, `BIRET`, `EMBASSY` persisted `DATA_INCOMPLETE`) | **FIXED (100%)** |
| All-Stock Ledger API `total` | `498` | **`501`** | **FIXED (100%)** |
| Rejections Tab Badge | `100` (page 1 slice) | **`499`** (`rejRes.total`, matches `486 REJECTED + 2 BLOCKED + 11 DATA_INCOMPLETE`) | **FIXED** |
| Latest Expected / Complete Data / Completed Scan | `2026-12-01` / `2026-11-30` / `2026-11-30` (behind!) | **`2026-12-01` / `2026-12-01` / `2026-12-01` (`is_current = true`)** | **FIXED** |
| Falsely Cleared Candidates (`ALL GATES PASS`) | **`9`** (with `NOT_CONFIGURED` corporate feeds!) | **`0` cleared** (`2 PROVISIONAL_CANDIDATE`: `LUPIN`, `AETHER`) | **FIXED** |
| Latest Scan Cleared Trade Plans (`/api/nse-swing/plans`) | **`9`** | **`0`** (strictly withheld until corporate feeds verified) | **FIXED** |
| Historical OHLCV Depth (`nse_swing_daily_stock_bars`) | `144,996` rows (~300 sessions) | **`355,252` rows (`2023-11-10` → `2026-12-01`, `758` sessions)** | **UPGRADED (3 Years)** |
| Stale/Crashed Historical Runs (`nse_swing_ingestion_runs` / `research_runs`) | `1` mislabelled `COMPLETED`, `3` stuck `RUNNING` | **`0` stuck/mislabelled** (all 4 marked `FAILED` with supersession notes) | **FIXED** |

### 3.2 Live PostgreSQL 16 Row Counts (Post-Recovery & 3-Year Backfill)

| PostgreSQL Table | Total Rows | Latest `2026-12-01` Run / Notes |
| :--- | ---: | :--- |
| `nse_swing_index_definitions` / `nse_swing_index_snapshots` | `10` / `10` | All 10 official `niftyindices.com` CSVs (`200 OK`) |
| `nse_swing_index_constituents` | `595` | Deduplicates cleanly to `501` unique securities |
| `nse_swing_instruments` / `nse_swing_provider_mappings` | `501` / `498` | `498` mapped Upstox EQ + `3` honest `UNRESOLVED` series `RR` REITs |
| `nse_swing_daily_index_bars` | `7,580` | `10` indices × `758` sessions (`2023-11-10` → `2026-12-01`) |
| `nse_swing_daily_stock_bars` | `355,252` | `490` equities with `>= 200` sessions (`2023-11-10` → `2026-12-01`) |
| `nse_swing_daily_delivery` | `12,870` | 25 recent trading days through `2026-12-01` (`98.8%` coverage) |
| `nse_swing_surveillance_daily` / `nse_swing_derivatives_daily` | `996` / `996` | `498` (`2026-11-30`) + `498` (`2026-12-01`) |
| `nse_swing_bulk_block_deals` / `research_bulk_block_deals` | `28` / `14` | Official NSE `bulk.csv` + `block.csv` exact published client names |
| `nse_swing_stock_results` (latest scan `0b11ec18752f`) | `501` (`999` cumulative) | `501/501`: `2 PROVISIONAL_CANDIDATE`, `486 REJECTED`, `2 BLOCKED`, `11 DATA_INCOMPLETE` |
| `nse_swing_trade_plans` (latest scan `0b11ec18752f`) | **`0`** (`9` on old superseded Nov 30 scan) | `/api/nse-swing/plans` returns `count = 0` |
| `stock_daily_feature_snapshots` (latest P2) | `501` (`1,002` cumulative) | `100%` of universe |
| `stock_screening_results` (latest P3 `ed63e26b256f`) | `501` (`4,008` cumulative) | `100%` terminal coverage |
| `research_report_snapshots` (latest P4 `abf7f36d6a44`) | `501` (`2,403` cumulative) | Real UDiFF F&O (`2026-12-01` vs `2026-11-30`): `3` Long Buildup, `1` Short Covering, `5` Short Buildup, `2` Long Unwinding, `206` Neutral, `284` Cash-Only |
| `trading_plan_snapshots` (latest P5 `2026-12-01`) | `501` (`1,503` cumulative) | `0` eligible plans created; `501` explicit refusal/audit snapshots |
| `platform_daily_runs` / `platform_daily_run_partitions` | `3` / `15` | Latest `e415a6cf4778` (`2026-12-01`): `5/5` partitions `COMPLETED` in `60.89s` |
| `nse_swing_backtest_runs` | `2` | Original 3M pre-fix (`5e18b15e944c`) + New 2.25-Year WF (`5911ff5b38d3`) |

---

## 4. Candidate-by-Candidate Score Evidence (Before vs After Fix)

### 4.1 BEFORE Fix (`2026-11-30` Scan — Why 9 Stocks Were Falsely Labelled `ALL GATES PASS`)

Every single one of the 9 candidates below received **`event_calendar_safety = 2.0/2`** despite `0` corporate feeds being configured (amplified to `2.50` on the 6 cash-only stocks via `1.25x` F&O redistribution):

| Symbol | Old Total | Tech `/90` (M / S / RS / TB / VD / LR) | Old Cat `/10` | Pos Cat `/4` | **False Event Safety `/2`** | F&O `/2` | Deals `/2` | Inflation Note |
| :--- | ---: | :--- | ---: | ---: | ---: | :--- | ---: | :--- |
| `ABDL` | `90.75` | `87.0` (`10 / 15 / 15 / 25 / 15 / 7`) | `3.75` | `0.0` | **`2.0` (FALSE)** | `N/A` | `1.0` | `1.25x` boosted false event pts to `+2.50` |
| `LTTS` | `88.75` | `85.0` (`10 / 15 / 15 / 25 / 13 / 7`) | `3.75` | `0.0` | **`2.0` (FALSE)** | `N/A` | `1.0` | `1.25x` boosted false event pts to `+2.50` |
| `EIHOTEL` | `84.75` | `81.0` (`10 / 13 / 15 / 25 / 13 / 5`) | `3.75` | `0.0` | **`2.0` (FALSE)** | `N/A` | `1.0` | `1.25x` boosted false event pts to `+2.50` |
| `GLAXO` | `83.75` | `80.0` (`10 / 15 / 15 / 20 / 13 / 7`) | `3.75` | `0.0` | **`2.0` (FALSE)** | `N/A` | `1.0` | `1.25x` boosted false event pts to `+2.50` |
| `PHOENIXLTD` | `83.00` | `79.0` (`10 / 15 / 8 / 25 / 15 / 6`) | `4.00` | `0.0` | **`2.0` (FALSE)** | `1.0` (Long buildup) | `1.0` | False `+2.0` event safety |
| `MANKIND` | `83.00` | `78.0` (`10 / 15 / 8 / 25 / 13 / 7`) | `5.00` | `0.0` | **`2.0` (FALSE)** | `2.0` (Long buildup) | `1.0` | False `+2.0` event safety |
| `GLAND` | `81.75` | `78.0` (`10 / 15 / 10 / 25 / 11 / 7`) | `3.75` | `0.0` | **`2.0` (FALSE)** | `N/A` | `1.0` | `1.25x` boosted false event pts to `+2.50` |
| `FORTIS` | `80.00` | `76.0` (`10 / 15 / 8 / 23 / 13 / 7`) | `4.00` | `0.0` | **`2.0` (FALSE)** | `1.0` (Short covering) | `1.0` | False `+2.0` event safety |
| `ESCORTS` | `76.75` | `73.0` (`10 / 11 / 15 / 17 / 13 / 7`) | `3.75` | `0.0` | **`2.0` (FALSE)** | `N/A` | `1.0` | Only crossed 75 via false `+2.50` event pts |

### 4.2 AFTER Fix (`2026-12-01` Scan — Strict Honest Provisional Classification, `0` Cleared Plans)

| Symbol | New State | Total | Tech `/90` (M / S / RS / TB / VD / LR) | Verified Cat `/10` | Pos Cat `/4` | Event Safety `/2` | F&O `/2` | Deals `/2` | Clearance / Plan |
| :--- | :--- | ---: | :--- | ---: | :--- | :--- | :--- | :--- | :--- |
| `LUPIN` | `PROVISIONAL_CANDIDATE` | `84.0` | `81.0` (`8 / 15 / 15 / 25 / 11 / 7`) | `3.0` | `0.0` (`NOT_CONFIGURED`) | **`0.0` (`NOT_CONFIGURED`)** | `2.0` (Real Long buildup) | `1.0` (Verified 0 deals) | `AWAITING_CORPORATE_FEEDS` · **0 Plan** |
| `AETHER` | `PROVISIONAL_CANDIDATE` | `78.0` | `77.0` (`8 / 11 / 15 / 25 / 11 / 7`) | `1.0` | `0.0` (`NOT_CONFIGURED`) | **`0.0` (`NOT_CONFIGURED`)** | `N/A` (No `1.25x` boost!) | `1.0` (Verified 0 deals) | `AWAITING_CORPORATE_FEEDS` · **0 Plan** |

---

## 5. Backtest Diagnostics & 2.25-Year Multi-Regime Walk-Forward Validation (Zero Curve-Fitting)

### 5.1 Root-Cause Autopsy of Original 19-Trade Backtest (`-₹12,139.56`)

1. **Trade #10 (`HDFCBANK`, `2026-11-11`)**: Opened at `₹810.91` — **above its own EOD `target_1` (`₹809.50`)**. Unchecked entry bought at `₹810.91` and exited on `2026-11-12` at `₹808.69` tagged `TARGET_HIT` for a **`-₹517.17` net loss**.
2. **Trades #02 (`SARDAEN`) & #17 (`HONASA`)**: Next-day opening gaps stretched actual stop distances to **`2.55%`** and **`3.04%`** (violating `RISK-003 <= 2.50%`), while stale EOD share quantities doubled real trade risk from `₹1,050` (`0.35%`) to `₹2,038` / `₹1,960` — producing **`-₹3,570.02`** (gap-through-stop) and **`-₹2,234.21`** losses (**47.8% of total loss from just 2 broken-sizing trades!**).
3. **Structural Cost-Drag vs Tight Stop Geometry**: On `0.36%–1.35%` structural stops, Indian delivery statutory charges (~`0.24%` round-trip including 0.1% buy + 0.1% sell STT) plus `0.20%` round-trip slippage = **`0.44%` total friction**, consuming **`0.33R–0.65R` on every trade**. Because `target_1` was pinned right at the `1.50R` post-cost minimum at day `t` EOD (`1.50R–1.52R`), any `0.10%` next-day opening gap or slippage compressed net reward below `1.50R`.

### 5.2 Before vs After Execution Bug-Fix & 2.25-Year Multi-Regime Walk-Forward Results

Full machine-readable evidence saved in [multiyear_walkforward_backtest_evidence.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/multiyear_walkforward_backtest_evidence.json). **Zero strategy weights or filter thresholds were altered.**

| Study | Window & Sessions | Signals → Trades | Win Rate | Gross P&L | Statutory Costs (+ Slippage) | Net P&L | Expectancy (R) | Profit Factor | Max DD |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Original 3M (Pre-Fix)** | `2026-09-01 → 2026-11-30` (61d) | `42 → 19` | `36.84%` | `-₹8,191.83` | `₹3,947.73` | **`-₹12,139.56`** | **`-0.618R`** | `0.295` | `4.05%` |
| **3M (Post-Exec-Fix)** | `2026-09-01 → 2026-11-30` (61d) | `42 → 1` (`25` R-compressed, `5` stop>2.5%, `2` above-target) | `0.00%` | `-₹1,102.72` | `₹196.12` (`₹112.57` slip) | **`-₹1,298.84`** | **`-1.241R`** | `0.000` | `0.43%` |
| **2.25-Year Multi-Regime WF** (`5911ff5b38d3`) | **`2024-09-02 → 2026-12-01` (558d)** | **`1,369 → 22`** (`1.61%` conv.; `562` R-compressed, `90` stop>2.5%, `16` above-target, `49` untriggered, `9` gap>3%) | **`40.91%`** (`+1.455R` avg win / `-1.218R` avg loss) | **`+₹1,405.98`** | **`₹4,249.97`** (`₹2,420.08` slip) | **`-₹2,844.00`** (`-0.95%`) | **`-0.125R`** | **`0.827`** | **`2.58%`** (`₹7,867.47`) |

#### 2.25-Year Chronological Walk-Forward, Untouched Holdout & Regime Breakdown (`558` Sessions, `0` Lookahead Violations)

- **In-Sample (`2024-09-02 → 2026-01-05`)**: `15` trades, `46.67%` win rate, `+₹108.72` (`+0.004R`).
- **Out-of-Sample (`2026-01-05 → 2026-12-01`)**: `7` trades, `28.57%` win rate, **`-₹2,952.72` (`-0.400R`)**.
- **Chronological Walk-Forward Folds (5-Session Embargo)**:
  - `WF_FOLD_1` (`2025-02-13 → 2025-07-25`, 110d): `4` trades, `75.0%` win, `+₹3,288.26` (`+0.786R`)
  - `WF_FOLD_2` (`2025-07-28 → 2026-01-05`, 110d): `8` trades, `25.0%` win, `-₹4,914.76` (`-0.594R`)
  - `WF_FOLD_3` (`2026-01-06 → 2026-06-15`, 107d): `4` trades, `50.0%` win, `+₹1,307.45` (`+0.319R`)
- **Untouched 20% Out-of-Sample Holdout (`2026-06-23 → 2026-12-01`, 111d, 5d embargo)**: `3` trades, `0.0%` win, **`-₹4,260.17` (`-1.359R`)**.
- **By Year**: `2024`: `3` trades (`+₹1,735.22`, `+0.554R`) · `2025`: `11` trades (`-₹570.57`, `-0.055R`) · `2026`: `8` trades (`-₹4,008.65`, `-0.476R`).
- **By Market Regime**: `SIDEWAYS_MIXED`: `10` trades (`+₹3,560.96`, `+0.351R`) · `BROAD_RECOVERY`: `4` trades (`-₹1,477.46`, `-0.363R`) · `STRONG_UPTREND`: `4` trades (`-₹2,235.56`, `-0.553R`) · `WEAK_MARKET`: `4` trades (`-₹2,691.94`, `-0.648R`).
- **By Exit Reason**: `TARGET_HIT`: `9` trades (`+₹13,625.56`, `+1.455R`) · `STRUCTURAL_STOP`: `9` trades (`-₹11,489.28`, `-1.227R`) · `GAP_THROUGH_STOP`: `2` trades (`-₹3,536.43`, `-1.679R`) · `TIME_EXIT_5_SESSIONS`: `2` trades (`-₹1,443.85`, `-0.719R`).
- **Mandatory Quantitative Caveats**:
  1. **Survivorship Bias Present**: Active `2026-12-01` 10-index constituent lists are applied retroactively because `niftyindices.com` does not publish historical point-in-time constituent archives.
  2. **Unverified Historical Corporate Events**: Historical corporate announcements/results blackouts were unavailable during simulation.
  3. **Daily-Bar Intrabar Approximation**: Daily OHLC bars cannot verify 15-minute ORB/VWAP/ToD-volume confirmation.
  4. **Insufficient Sample Size**: `22 < 100` closed trades across 2.25 years (`562` of `1,369` signals rejected by `t+1` `R >= 1.5` compression against a `1.50R` EOD target!).

---

## 6. Independent Verification & Automated Test Outputs

| Verification Check | Command / Scope | Exact Verified Result |
| :--- | :--- | :--- |
| **Independent Financial Math Audit** | Zero-shared-code recomputation of 1D/5D ret, 5D RS vs Nifty, 20 EMA, 200 SMA, 20D Vol Ratio, `deliv_qty/trd_qty`, and 7-category score sum on `RELIANCE`, `HDFCBANK`, `TCS`, `LTTS`, `ABDL` (`2026-12-01`) | **`0 / 5` mismatches (100% exact match)** |
| **Upstox V3 `2026-12-01` vs Official NSE `sec_bhavdata_full_01122026.csv`** | Close price & total traded volume parity on `RELIANCE`, `HDFCBANK`, `TCS`, `INFY`, `SBIN` | **`₹0.00` price diff · `0.000%` volume diff (5/5 exact)** |
| **Live FastAPI Contract & Reconciliation Check** | All 37 frontend Phase 1–6 HTTP endpoints against live PostgreSQL 16 (`2026-12-01`) | **`37 / 37 HTTP 200 OK`**, `ledger.total == 501`, `plans.count == 0`, `session_freshness.is_current == True` |
| **Phase 1 Ingestion, Crash/Recovery, Scale & Audit Pytest** | `pytest backend/tests/test_nse_swing_engine_e2e.py backend/tests/test_nse_swing_phase1_ingestion.py -v` | **`45 / 45 PASSED`** (including mid-batch crash/resume, stale lease reclaim, 600-stock scale, unmapped REIT 100% reconciliation, unconfigured corporate feed holdback, and backtester caveats) |
| **Phases 2–6 Regression Suite Pytest** | `pytest test_phase2..test_phase6` (including 1,200-stock 2xU benchmark & backup/restore drill) | **`37 / 37 PASSED`** |
| **Frontend Production Build** | `npm --prefix frontend run build` (`tsc -b && vite build`) | **`0` TypeScript / CSS / Vite errors** |
| **Security & Scope Compliance Scanner** | `backend/scripts/security_and_scope_scan.py` | **`216` files scanned, `0` findings** |
| **Automated Chrome Visual Audit** | Chrome remote debugging (`DevToolsActivePort`) | **Unavailable in host Chrome session** (`chrome://inspect/#remote-debugging` inactive); requires manual browser refresh on `http://127.0.0.1:5173` (and backend restart if `uvicorn` is running without `--reload`). |

---

## 7. Outstanding Feed Dependencies

1. **Mandatory Corporate Clearance Feeds (`NOT_CONFIGURED` — blocks all cleared trade plans)**:
   - `NSE_ANNOUNCEMENTS`, `BSE_CORPORATE_FILINGS`, `NSE_FINANCIAL_RESULTS`, `NSE_BOARD_MEETINGS`, `NSE_CORPORATE_ACTIONS`.
2. **Optional Secondary Context Feeds (`NOT_CONFIGURED`)**:
   - `NSE_OPTION_CHAIN` (stock option chains), `NSE_FO_PARTICIPANT_OI` (market-wide participant OI), `ISSUER_INVESTOR_RELATIONS`, `LICENSED_SECONDARY_NEWS`, and live Level-1 bid-ask spread quotes (`ELIG-010`).
3. **Historical Point-in-Time Index Constituent Archives (`UNAVAILABLE`)**:
   - Required to eliminate survivorship bias from multi-year backtests.
4. **Historical 15-Minute Intraday OHLCV Archive (`UNAVAILABLE` beyond 25-day rolling windows)**:
   - Required to validate 15-minute ORB/VWAP/ToD-volume execution fidelity over multi-year backtests.

---

## 8. Final GO / NO-GO Assessment

- **Technical Data Pipeline, Universe Reconciliation (501/501), EOD Freshness (`2026-12-01`), Honest Gate Enforcement & Paper-Only Safety Controls:** **OPERATIONAL (Research & Paper-Only Workstation)**.
- **Live Trading / Real Capital Deployment:** **STRICT NO-GO**.
  1. Multi-year walk-forward validation (`2024-09-02` → `2026-12-01`, `558` sessions) shows **negative post-cost expectancy (`-0.125R`, `-₹2,844.00` net, `-1.359R` on untouched holdout)** with only **`22`** executed trades — Indian delivery statutory costs (`₹4,249.97`) + slippage (`₹2,420.08`) overwhelm the modest `+₹1,405.98` pre-cost gross profit, and pinning `target_1` at `1.50R` EOD rejects `562 / 1,369` signals on `t+1` R-compression.
  2. All 5 mandatory corporate announcement / results calendar feeds remain `NOT_CONFIGURED`, so zero setups can be cleared for trade plans.
  3. Historical survivorship bias and daily-bar intrabar approximations remain active in backtests.
