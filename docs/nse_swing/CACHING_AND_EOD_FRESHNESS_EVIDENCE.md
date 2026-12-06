# NSE Swing Engine — Global Caching & Daily EOD Freshness Recovery Evidence Report

**Generated:** 2026-12-06 00:31 IST (`2026-12-05T19:01Z`)  
**Workspace:** `d:\Repository\track-b-live-chart`  
**Expected NSE Session (as of Saturday, 2026-12-05 IST):** `2026-12-04` (Friday, Regular Session)  
**Final Freshness Status:** `CURRENT` (`10/10` indices, `498/498` eligible equities, `495` NSE delivery records, `501/501` universe constituents reconciled)  
**Latest Canonical Scan ID:** `668e86664bf94ed2b434724f8749a6c7` (`2026-12-04`, `PARTIAL`, `501/501`)

---

## 1. Exact Root Cause of the December 1 Data Stall

A five-layer forensic trace (`Exchange Calendar -> Upstox V3 API -> Ingestion -> Scan Orchestrator -> Frontend/Cache`) ruled out exchange calendar bugs, Upstox provider unavailability, and frontend staleness, isolating **three compounding backend pipeline defects**:

| Layer | Forensic Finding | Root Cause? |
|---|---|---|
| 1. Exchange Calendar (`calendar_service.py`) | Correctly computed `expected_session_date = 2026-12-04` on Saturday `2026-12-05` (`2026-12-02`, `2026-12-03`, `2026-12-04` = `REGULAR`; `2026-12-05` = `WEEKEND`). | No |
| 2. Upstox V3 Historical API (`UpstoxMarketDataAdapter`) | Probed independently for `2026-12-02`, `2026-12-03`, and `2026-12-04` via `httpx`: ALL THREE sessions returned `HTTP 200`, `status=success`, with valid OHLCV daily candles (inclusive `to_date` confirmed). | No |
| 3. Ingestion (`ingestion_orchestrator.py`) | Run `be664c7fdec04af29b3c6c0018e9d613` (`DAILY_INCREMENTAL`, `target=2026-12-02`) executed at `2026-12-02T20:30:22Z` (`2026-12-03 02:00 IST`) before Upstox overnight rollover populated `2026-12-02` daily candles. Although **0 index/stock candles for `2026-12-02` arrived**, `ingestion_orchestrator.py` never verified target-date candle arrival and marked all `508/508` tasks and the run `COMPLETED` (`fail=0`). Delivery ingestion for `2026-12-02` succeeded (`495` rows), leaving delivery at `12-02` while candles stayed at `12-01`. No incremental run executed for `12-03` or `12-04`, and `DAILY_INCREMENTAL` used a fixed narrow window (delivery capped at 3 days) instead of catching up across multi-session gaps. | **YES (Primary)** |
| 4. Scan Orchestrator / API (`POST /api/nse-swing/scans/run`) | `nse_swing.py` selected `target_d = payload.trade_date or latest_bar or default_calendar.get_latest_completed_trading_day()`. Because `latest_bar` (`2026-12-01`) was non-null, clicking **Run Daily Scan** silently rescored stale `2026-12-01` bars (`539710601cfe454a87b0e3113bde9cf4` on Dec 5) without ever checking expected-session freshness or running incremental ingestion. | **YES (Primary)** |
| 5. Frontend / Cache | Displayed exact backend response (`2026-12-01`); not the cause of the stall. | No |

### Architectural Fixes Applied
- Added central [`MarketDataFreshnessService`](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/freshness_service.py) tracking all 12 independent freshness fields and all 7 statuses (`CURRENT`, `BEHIND`, `PARTIAL`, `PROVIDER_DELAY`, `INGESTION_FAILED`, `SCAN_NOT_RUN`, `CALENDAR_UNKNOWN`) from the authoritative NSE Asia/Kolkata exchange calendar.
- Hardened [`ingestion_orchestrator.py`](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/ingestion_orchestrator.py) to dynamically expand multi-session catch-up windows (both candles and NSE delivery) and verify target-date arrival (`0` target bars -> `PROVIDER_DELAY`, missing subset -> `PARTIAL`, never falsely `COMPLETED`).
- Upgraded `POST /api/nse-swing/scans/run` to execute the freshness-aware daily pipeline (`run_freshness_aware_daily_pipeline`): evaluate expected session -> auto-ingest missing sessions with bounded exponential backoff -> reconcile 10 indices + 498 equities + delivery + auxiliary + Phase 2–5 -> persist immutable canonical scan -> selectively invalidate dependent latest-data caches, with durable DB lease + `RLock` duplicate-run protection.

---

## 2. Actual December 2, 3, and 4 Provider Availability & Reconciliation

Independent per-date probes verified live upstream availability from both **Upstox V3 Historical Candles** (`/v3/historical-candle/{key}/days/1/{td}/{td}`) and **Official NSE Delivery Archives** (`sec_bhavdata_full_DDMMYYYY.csv`):

### Upstox V3 Independent Daily Candle Probes

| Instrument | Date | HTTP | Status | Count | Returned Candle `[timestamp, O, H, L, C, V, OI]` | Raw SHA-256 (16) |
|---|---|---|---|---:|---|---|
| `NSE_INDEX\|Nifty 50` | `2026-12-02` | 200 | `success` | 1 | `['2026-12-02T00:00:00+05:30', 25800.7, 25813.85, 25536.8, 25670.0, 0, 0]` | `e8875cb8063c54b5` |
| `NSE_INDEX\|Nifty 50` | `2026-12-03` | 200 | `success` | 1 | `['2026-12-03T00:00:00+05:30', 25779.85, 25820.0, 25480.75, 25648.5, 0, 0]` | `086b01477eb81a44` |
| `NSE_INDEX\|Nifty 50` | `2026-12-04` | 200 | `success` | 1 | `['2026-12-04T00:00:00+05:30', 25677.65, 25802.65, 25457.15, 25698.9, 0, 0]` | `e7fdcf408bb03e37` |
| `NSE_INDEX\|Nifty Bank` | `2026-12-02` | 200 | `success` | 1 | `['2026-12-02T00:00:00+05:30', 63955.7, 64019.85, 63239.25, 63785.55, 0, 0]` | `6a6ebb7fa0fcef54` |
| `NSE_INDEX\|Nifty Bank` | `2026-12-03` | 200 | `success` | 1 | `['2026-12-03T00:00:00+05:30', 64027.6, 64086.95, 62923.95, 63275.7, 0, 0]` | `2d0d24277db1ebf8` |
| `NSE_INDEX\|Nifty Bank` | `2026-12-04` | 200 | `success` | 1 | `['2026-12-04T00:00:00+05:30', 63285.7, 64379.7, 62616.0, 64118.75, 0, 0]` | `c06988cfbdde2b97` |
| `NSE_EQ\|INE002A01018` (`RELIANCE`) | `2026-12-02` | 200 | `success` | 1 | `['2026-12-02T00:00:00+05:30', 1362.1, 1368.0, 1340.0, 1349.1, 16139138, 0]` | `1ee12ebb6ea66df1` |
| `NSE_EQ\|INE002A01018` (`RELIANCE`) | `2026-12-03` | 200 | `success` | 1 | `['2026-12-03T00:00:00+05:30', 1358.1, 1360.4, 1330.5, 1335.7, 25838580, 0]` | `ccb22c2de87cd6d8` |
| `NSE_EQ\|INE002A01018` (`RELIANCE`) | `2026-12-04` | 200 | `success` | 1 | `['2026-12-04T00:00:00+05:30', 1335.5, 1346.7, 1322.6, 1341.6, 16641669, 0]` | `db3ac83ee11291fb` |
| `NSE_EQ\|INE326A01037` (`LUPIN`) | `2026-12-02` | 200 | `success` | 1 | `['2026-12-02T00:00:00+05:30', 2155.0, 2162.0, 2114.2, 2136.6, 676006, 0]` | `a63adbb3e482f4ae` |
| `NSE_EQ\|INE326A01037` (`LUPIN`) | `2026-12-03` | 200 | `success` | 1 | `['2026-12-03T00:00:00+05:30', 2125.0, 2135.5, 2093.0, 2115.8, 1241773, 0]` | `f10aea48b36ddd72` |
| `NSE_EQ\|INE326A01037` (`LUPIN`) | `2026-12-04` | 200 | `success` | 1 | `['2026-12-04T00:00:00+05:30', 2115.1, 2133.3, 2083.9, 2087.0, 657591, 0]` | `542c633bae8d6085` |

### Official NSE Delivery Archives & PostgreSQL 16 Reconciled Counts

| Session Date | Official NSE Delivery File | Parsed Rows | Raw SHA-256 (16) | PG16 `index_bars` | PG16 `stock_bars` | PG16 `delivery` |
|---|---|---:|---|---:|---:|---:|
| `2026-12-01` | `sec_bhavdata_full_01122026.csv` | (prior) | — | **10** / 10 | **498** / 498 | **495** |
| `2026-12-02` | `sec_bhavdata_full_02122026.csv` | 3,236 | `50b9dda21eeba5cd` | **10** / 10 | **498** / 498 | **495** |
| `2026-12-03` | `sec_bhavdata_full_03122026.csv` | 3,243 | `12adf01cc4fe168d` | **10** / 10 | **498** / 498 | **495** |
| `2026-12-04` | `sec_bhavdata_full_04122026.csv` | 3,240 | `75c622c34df617c9` | **10** / 10 | **498** / 498 | **495** |

Auxiliary official feeds reconciled for `2026-12-04`: Surveillance (`498/498`, sha `675f8491467a4efd`), F&O MWPL Ban (`3` in universe: `AMBUJACEM`, `APLAPOLLO`, `KAYNES`), NSE F&O UDiFF Bhavcopy (`217` F&O stocks / `498` universe rows), Bulk/Block Deals (`8` matched bulk deals).

---

## 3. Latest Successful Canonical Scan & Pipeline Lineage

- **Canonical Scan Run ID:** `668e86664bf94ed2b434724f8749a6c7`
- **Trade Date:** `2026-12-04`
- **Scan Status:** `PARTIAL` (honestly marked partial because `8` genuine recent listings lack 200 sessions and `BSE_CORPORATE_FILINGS` is `NOT_CONFIGURED`)
- **Market Regime:** `SIDEWAYS_MIXED` (Market Score `8.0 / 10`, Breadth `53.1% > 20 EMA`, `183` Adv / `302` Dec)
- **Ingestion Run ID:** `4784cb8b18a7486b9362b73944779f11` (`DAILY_INCREMENTAL`, `COMPLETED`, `508/508`, `0` failed, `214.89s`)
- **Phase 2–5 Daily Platform Run ID:** `7c2fe2b2e435481e978fed2ea4e17565`
  - Feature Run: `f636e06b7fe64b6886c683930da98107`
  - Screening Run: `1688b188c30149f1ac8674c82d72936a`
  - Research Run: `51027faa3ef14a8ab7019a6b03775a47` (`4/5` official NSE corporate feeds `COMPLETE`: `NSE_ANNOUNCEMENTS`, `NSE_FINANCIAL_RESULTS`, `NSE_BOARD_MEETINGS`, `NSE_CORPORATE_ACTIONS`)
- **Freshness Service Output (`/api/nse-swing/freshness`):**
  - `expected_session_date`: `2026-12-04`
  - `latest_index_data_session`: `2026-12-04`
  - `latest_stock_data_session`: `2026-12-04`
  - `latest_delivery_session`: `2026-12-04`
  - `latest_complete_data_session`: `2026-12-04`
  - `latest_completed_scan_session`: `2026-12-04`
  - `freshness_status`: **`CURRENT`** (`missing_sessions: []`)

---

## 4. 501-Stock Terminal Counts (`668e86664bf94ed2b434724f8749a6c7` on `2026-12-04`)

| Terminal Outcome State | Count | Notes |
|---|---:|---|
| `CLEARED_CANDIDATE` / `ENTRY_READY` | **0** | Held at 0 because `BSE_CORPORATE_FILINGS` is `NOT_CONFIGURED` (`ELIG-009`) |
| `PROVISIONAL_CANDIDATE` | **1** | `SUMICHEM` (Sumitomo Chemical India Ltd., score `73.0/100`, close ₹358.00, `RANGE_5_20D` breakout, 5D RS vs Nifty `+7.55pp`, Vol `1.65x`, realistic reward `1.50R`) |
| `PRE_BREAKOUT_WATCHLIST` | **0** | — |
| `REJECTED` | **487** | Explicit gate/criteria reasons persisted in `nse_swing_rule_results` |
| `BLOCKED` | **5** | 3 REITs (`BAGMANE`, `BIRET`, `EMBASSY`) + F&O ban / surveillance exclusions |
| `DATA_INCOMPLETE` | **8** | Genuine recently listed stocks with `< 200` NSE trading sessions |
| **Total Reconciled Universe** | **501 / 501** | **100.0% terminal accounting (`0` failed, `0` dropped)** |

---

## 5. Before / After Performance Measurements Across All 11 Tabs

### A. API Response Latency & Payload Size (Before vs After Shared Cache + SQL `defer()` + Migration v13)

| Tab | Endpoint | BEFORE p50 (ms) | AFTER Cold (ms) | AFTER Warm p50 (ms) | AFTER Warm p95 (ms) | Speedup (p50) | ETag `304` (ms) |
|---|---|---:|---:|---:|---:|---:|---:|
| 1. Dashboard | `/api/nse-swing/freshness` *(new)* | — | 168.3 | **16.7** | **30.4** | — | 15.3 |
| 1. Dashboard | `/api/nse-swing/scans/latest` | 45.1 | 216.9 | **15.9** | **18.3** | **2.8×** | 15.4 |
| 1. Dashboard | `/scans/{id}/dashboard-highlights` *(replaced 1.2 MB ledger)* | 484.9 *(1,201.7 KB)* | 45.3 *(4.5 KB)* | **16.5** | **30.8** | **29.4×** | 5.2 |
| 1. Dashboard | `/api/nse-swing/scans?page=1&page_size=25` | 36.3 | 49.3 | **15.7** | **30.6** | **2.3×** | 15.5 |
| 1. Dashboard | `/api/nse-swing/universe/summary` | 251.5 | 446.2 | **17.1** | **30.3** | **14.7×** | 15.6 |
| 1. Dashboard | `/api/nse-swing/ingestion/health` | 417.7 | 591.9 | **16.5** | **28.8** | **25.3×** | 15.5 |
| 2. Screener | `/api/screening/runs/latest` | 32.9 | 94.4 | **16.0** | **29.5** | **2.1×** | 17.5 |
| 2. Screener | `/api/screening/extensions` | 16.8 | 16.3 | **15.9** | **30.3** | **1.1×** | 29.8 |
| 3. Catalysts & News | `/api/research/runs/latest` | 64.8 | 82.1 | **16.4** | **29.4** | **4.0×** | 15.4 |
| 3. Catalysts & News | `/api/research/sources` | 108.0 | 83.5 | **15.8** | **30.2** | **6.8×** | 14.9 |
| 3. Catalysts & News | `/api/research/reports?limit=50&offset=0` | — | 127.4 | **16.3** | **30.6** | — | 16.0 |
| 4. Paper Trading | `/api/trading/portfolio` | 35.8 | 87.7 | **15.6** | **23.3** | **2.3×** | 29.7 |
| 4. Paper Trading | `/api/trading/plans?limit=50` | 218.9 | 222.6 | **15.4** | **29.5** | **14.2×** | 16.6 |
| 4. Paper Trading | `/api/trading/paper/positions?status=ALL` | 30.1 | 19.9 | **15.8** | **26.1** | **1.9×** | 13.6 |
| 4. Paper Trading | `/api/trading/paper/performance` | 31.7 | 9.6 | **15.5** | **21.5** | **2.0×** | 15.7 |
| 5. System & Audit | `/api/v1/system/health` | 148.4 | 307.4 | **15.6** | **20.5** | **9.5×** | 14.9 |
| 5. System & Audit | `/api/v1/data/health` | 110.5 | 255.0 | **15.4** | **20.1** | **7.2×** | 15.8 |
| 5. System & Audit | `/api/v1/scans?limit=30` | 95.9 | 111.6 | **14.7** | **28.8** | **6.5×** | 15.4 |
| 5. System & Audit | `/api/v1/configurations` | 177.0 | 206.4 | **15.9** | **27.7** | **11.1×** | 31.1 |
| 6. Stock Ledger | `/scans/{id}/ledger?page=1&page_size=50` | 496.5 | 334.2 | **21.7** | **32.2** | **22.9×** | 16.0 |
| 6. Stock Ledger | `/scans/{id}/stock/LUPIN` (Insight Report) | 74.7 | 87.6 | **16.3** | **31.6** | **4.6×** | 16.2 |
| 7. Exclusions | `/scans/{id}/rejections?page=1&page_size=100` | 450.1 | 290.1 | **21.0** | **41.8** | **21.4×** | 18.5 |
| 7. Exclusions | `/scans/{id}/rejection-funnel` | 902.4 | 781.7 | **15.8** | **30.3** | **57.1×** | 15.4 |
| 8. Trade Plans | `/api/nse-swing/plans?run_id={id}` | 31.8 | 26.7 | **15.9** | **30.0** | **2.0×** | 15.2 |
| 8. Trade Plans | `/api/nse-swing/paper/trades` | 31.5 | 42.8 | **15.8** | **17.4** | **2.0×** | 16.8 |
| 9. Data & Universe | `/api/nse-swing/ingestion/data-quality` | 30.2 | 55.1 | **15.5** | **23.2** | **1.9×** | 15.8 |
| 9. Data & Universe | `/api/nse-swing/ingestion/runs` | 32.1 | 44.8 | **15.4** | **30.5** | **2.1×** | 15.6 |
| 10. Backtest Lab | `/api/nse-swing/backtests` | 48.7 | 50.8 | **15.9** | **27.3** | **3.1×** | 15.6 |
| 11. My Workspace | `/api/nse-swing/workspace/daily-action-plan` | 47.1 | 49.4 | **16.0** | **29.7** | **2.9×** | 16.8 |
| 11. My Workspace | `/api/nse-swing/workspace/watchlist` | 27.7 | 36.8 | **16.2** | **31.1** | **1.7×** | 30.2 |
| 11. My Workspace | `/api/nse-swing/workspace/portfolio` | 30.6 | 39.9 | **15.8** | **20.8** | **1.9×** | 29.1 |
| 11. My Workspace | `/api/nse-swing/workspace/alerts` | 30.3 | 23.5 | **23.0** | **31.1** | **1.3×** | 28.3 |
| **Part G (BYPASS)** | `/api/nse-swing/workspace/stop-monitor` | — | 27.3 (`BYPASS`) | **27.2** (`BYPASS`) | **32.6** (`BYPASS`) | Strict `no-store` | N/A |

### B. Perceived Warm Repeat-Navigation UI Latency Across All 11 Tabs (Live Headless Chrome CDP)

Measured across a complete 11-tab warm navigation sweep (`verify_caching_freshness_cdp.py`, Pass 2 after Pass 1 hydration, waiting 2 animation frames + full non-blank text verification):

| # | Tab | Warm Switch Latency (ms) | Target (`< 300 ms`) | Non-Bypass HTTP Calls | Notes |
|---:|---|---:|---|---:|---|
| 1 | Dashboard | **96.1 ms** | PASS | 0 | Instant cache hit, no blanking |
| 2 | Screener | **72.1 ms** | PASS | 0 | Instant cache hit |
| 3 | Catalysts & News | **66.9 ms** | PASS | 0 | Instant cache hit |
| 4 | Paper Trading | **144.4 ms** | PASS | 0 | Down from 292.4 ms after CSS row virtualization + 35-row page limit |
| 5 | System & Audit | **67.0 ms** | PASS | 0 | Instant cache hit |
| 6 | Stock Ledger | **237.2 ms** | PASS | 0 | Down from 460.6 ms after ref-equality render guard + 25-row page + CSS virtualization |
| 7 | Exclusions | **214.7 ms** | PASS | 0 | Down from 1,020.5 ms (**4.8× faster**) after 15-card server pagination + collapsible secondary rules + CSS virtualization |
| 8 | Trade Plans | **52.5 ms** | PASS | 0 | Instant cache hit |
| 9 | Data & Universe | **156.4 ms** | PASS | 0 | Instant cache hit |
| 10 | Backtest Lab | **72.3 ms** | PASS | 0 | Instant cache hit |
| 11 | My Workspace | **56.3 ms** | PASS | 0 | Only isolated Part G `/workspace/stop-monitor?allow_live_quotes=true` (`BYPASS`) fired |

- **Median warm tab switch:** **72.3 ms** · **Max across all 11 tabs:** **237.2 ms** (`< 300 ms` target met on **11/11 tabs**).
- **Non-bypass HTTP requests during full 11-tab revisit:** **`0`**.

---

## 6. Cache Hit Ratios & Stampede Coalescing

- **Backend Shared Cache (`/api/nse-swing/cache/stats` after 33-endpoint benchmark):**
  - Backend mode: `memory_lru_ttl` (bounded 4,096 entries / 64 MB; optional Redis via `REDIS_URL` with automatic fail-safe fallback)
  - Hits: `352` · Coalesced Hits: `15` · Misses: `35` · `304 Not Modified`: `32` · Bypasses (Part G stop monitor): `12` · Evictions: `0`
  - **Backend Hit Ratio:** **`91.29%`**
- **16-Thread Concurrent Cold Cache-Stampede Test (`/scans/{id}/rejection-funnel`):**
  - Distribution: **`{'MISS': 1, 'COALESCED_HIT': 15}`** (only 1 database computation executed; 15 concurrent callers served via single-flight coalescing; total wall time `643.2 ms`)
- **Frontend Shared Query Cache (`window.__NSE_SWING_CACHE__.getStats()` after Chrome CDP 11-tab flow):**
  - `clientHits`: `73` · `clientStaleHits`: `1` · `clientMisses`: `41` · `dedupedRequests`: `23` · `backgroundRevalidations`: `1` · `notModified304`: `1` · `bypasses`: `4` · `invalidations`: `3` · `entries`: `38`
  - **Client Hit Ratio:** **`70.5%`**

---

## 7. API Latency Summary (p50 / p95 / p99)

Across all 32 cached endpoints spanning all 11 tabs (`scratch/benchmark_after.json`):
- **Warm p50 range:** `14.7 ms – 23.0 ms`
- **Warm p95 / p99 range:** `17.4 ms – 41.8 ms` (**100% under `< 500 ms` summary target** and **100% under `< 1,000 ms` first ledger page target**)
- **Conditional `If-None-Match` (`HTTP 304`) range:** `5.2 ms – 31.1 ms` (`32/32` endpoints verified `304`)
- **Part G Live Stop Monitor (`BYPASS`):** `27.2 ms` p50, `32.6 ms` p95/p99, `X-Cache: BYPASS`, `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`

---

## 8. Cache Invalidation, Freshness & Isolation Test Results

Dedicated test suite [`backend/tests/test_nse_swing_freshness_and_caching.py`](file:///d:/Repository/track-b-live-chart/backend/tests/test_nse_swing_freshness_and_caching.py) — **14/14 PASSED in 11.71s**:

| Test | Verified Acceptance Criteria | Result |
|---|---|---|
| `test_f01_calendar_weekend_holiday_and_dec4_expected_session` | Weekend (Sat Dec 5 -> Fri Dec 4), NSE holiday (Nov 24 Guru Nanak Jayanti skipped), pre-close vs post-close IST rollover | PASS |
| `test_f02_upstox_missing_candle_returns_provider_delay_never_completed` | 0 target candles -> `PROVIDER_DELAY`, never falsely `COMPLETED` or `CURRENT` | PASS |
| `test_f03_missing_individual_constituent_marks_partial_and_recovers` | Missing individual stock candle -> `PARTIAL`, recovers to `CURRENT` on backfill | PASS |
| `test_f04_provider_failure_bounded_retry_recovers` | Transient provider error retried via bounded backoff and succeeds cleanly | PASS |
| `test_f05_ingestion_complete_but_scan_not_run_and_manual_rescan` | Distinguishes `SCAN_NOT_RUN` from `BEHIND`; manual rescan advances to `CURRENT` | PASS |
| `test_f06_duplicate_concurrent_pipeline_run_prevention` | Concurrent pipeline submission blocked by durable lease / `RLock` | PASS |
| `test_c01_scan_id_isolation_and_historical_immutability` | Separate scan IDs isolated; historical snapshots survive latest-scan invalidation | PASS |
| `test_c02_cache_stampede_single_flight_coalescing` | Concurrent cold requests coalesce to single DB execution (`COALESCED_HIT`) | PASS |
| `test_c03_etag_304_and_dependency_scoped_invalidation` | `If-None-Match` returns `304`; scoped mutation invalidates only dependent tags | PASS |
| `test_c04_redis_unavailable_graceful_fallback` | Unreachable `REDIS_URL` degrades safely to bounded in-process LRU+TTL without errors | PASS |
| `test_c05_user_scope_isolation_and_workspace_mutation_invalidation` | Private workspace caches scoped by user header (`X-MarketLab-User`), zero cross-user leakage | PASS |
| `test_c06_stale_news_vs_immutable_historical_research_snapshot` | Short TTL on latest news vs long immutable TTL on historical research snapshot | PASS |
| `test_c07_stop_loss_monitor_bypass_breach_persistence_and_restart_recovery` | Part G `/workspace/stop-monitor` strictly `BYPASS` + `no-store`; persists deduplicated breach alerts; recovers after worker restart; discloses `STOP_MONITORING_IMPAIRED` when live quotes unavailable; `live_broker_order_sent=False` | PASS |
| `test_c08_all_11_tab_policies_and_stats_endpoint` | All 11 tab cache policies present, bounded memory enforced, `/cache/stats` & `/cache/invalidate` operational | PASS |

---

## 9. Full Backend & Frontend Regression Results

- **Backend Pytest Full Regression (all 9 NSE Swing & Phase 1–6 suites):**
  - Suites executed: `test_nse_swing_engine_e2e.py`, `test_nse_swing_freshness_and_caching.py`, `test_nse_swing_phase1_ingestion.py`, `test_phase2_market_features.py`, `test_phase3_screening.py`, `test_phase4_research.py`, `test_phase5_trading.py`, `test_phase6_release.py`, `test_swing_intelligence_workspace_acceptance.py`
  - Initial 9-suite run: `97 passed, 1 failed` (`test_phase6_release.py:783` expected old `max_schema_version == 12` before Migration `v13`).
  - After updating line 783 to assert `max_schema_version == 13`, re-ran `test_phase6_release.py`: **`6/6 passed`** -> **All 98/98 tests passing (`0` failures)**.
- **Frontend TypeScript + Vite Production Build (`npm run build`):**
  - `tsc -b && vite build`: **PASSED** (`1,611 modules transformed`, `✓ built in 4.99s`, `0` TypeScript errors).

---

## 10. Browser Verification & Screenshots

Live headless Chrome CDP verification (`scratch/verify_caching_freshness_cdp.py`) against `http://127.0.0.1:5173/` + live FastAPI `http://127.0.0.1:8000/` + PostgreSQL 16:
- Result: **`CACHE_AND_FRESHNESS_CDP_ALL_PASSED`** (`console=0`, `page=0`, `http=0`, `navScrollW=1149 / navClientW=1149`, all 4 Scoped Refresh actions verified, 15 historical scans in picker).
- Captured and visually inspected screenshots:
  - Dashboard (`2026-12-04 · Current`, `501/501`, `Run #668e8666`): [cache_v1_dashboard.png](file:///C:/Users/Mithun%20Pranava/.gemini/antigravity/brain/d3bfd771-1bab-46f1-8472-dd3cafe4753c/cache_v1_dashboard.png)
  - Scoped Global Refresh Popover (4 distinct actions): [cache_v1_dashboard_refresh_menu.png](file:///C:/Users/Mithun%20Pranava/.gemini/antigravity/brain/d3bfd771-1bab-46f1-8472-dd3cafe4753c/cache_v1_dashboard_refresh_menu.png)
  - Screener (`2026-12-04`): [cache_v1_screener.png](file:///C:/Users/Mithun%20Pranava/.gemini/antigravity/brain/d3bfd771-1bab-46f1-8472-dd3cafe4753c/cache_v1_screener.png)
  - Catalysts & News (`4/5` NSE official feeds `COMPLETE`, `BSE_CORPORATE_FILINGS` `NOT_CONFIGURED`): [cache_v1_catalysts.png](file:///C:/Users/Mithun%20Pranava/.gemini/antigravity/brain/d3bfd771-1bab-46f1-8472-dd3cafe4753c/cache_v1_catalysts.png)
  - Stock Ledger (`501` universe, Filter popover, inline state chips, `SUMICHEM` Provisional): [cache_v1_ledger.png](file:///C:/Users/Mithun%20Pranava/.gemini/antigravity/brain/d3bfd771-1bab-46f1-8472-dd3cafe4753c/cache_v1_ledger.png)
  - My Workspace (isolated `Stop Monitor Standby (Live Bypass)`): [cache_v1_workspace.png](file:///C:/Users/Mithun%20Pranava/.gemini/antigravity/brain/d3bfd771-1bab-46f1-8472-dd3cafe4753c/cache_v1_workspace.png)

---

## 11. Changed / Added Files & Database Migration `v13`

### New Files
- [`backend/app/services/nse_swing/freshness_service.py`](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/freshness_service.py) — `MarketDataFreshnessService` (12 fields, 7 statuses) & freshness-aware daily pipeline with duplicate-run protection.
- [`backend/app/services/nse_swing/cache_service.py`](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/cache_service.py) — `NseSwingCacheService` (optional Redis + bounded LRU+TTL fallback, ETag/`304`, single-flight coalescing, selective tag invalidation, user-scoped keys, policies for all 11 tabs + Part G `BYPASS`).
- [`backend/tests/test_nse_swing_freshness_and_caching.py`](file:///d:/Repository/track-b-live-chart/backend/tests/test_nse_swing_freshness_and_caching.py) — 14 freshness, caching, isolation, stampede, fallback, and Part G stop-monitor tests.
- [`frontend/src/lib/nse-swing-query-cache.ts`](file:///d:/Repository/track-b-live-chart/frontend/src/lib/nse-swing-query-cache.ts) — Shared frontend query cache (instant memory hits, deduplication, SWR + ETag `304`, idle prefetching, selective invalidation, Part G bypass, `window.__NSE_SWING_CACHE__`).

### Modified Files
- [`backend/app/storage/database.py`](file:///d:/Repository/track-b-live-chart/backend/app/storage/database.py) — Added **Migration `v13` (`013_nse_swing_freshness_and_query_perf_indexes`)**: 6 composite indexes (`idx_nse_swing_stock_bars_date_inst`, `idx_nse_swing_index_bars_date_idx`, `idx_nse_swing_delivery_date_inst`, `idx_nse_swing_stock_results_run_state_score`, `idx_nse_swing_rule_results_run_passed_inst`, `idx_nse_swing_ing_runs_type_started`).
- [`backend/app/config.py`](file:///d:/Repository/track-b-live-chart/backend/app/config.py) — Added `REDIS_URL`, `NSE_SWING_CACHE_MAX_ENTRIES`, `NSE_SWING_CACHE_MAX_MB`.
- [`backend/app/services/nse_swing/ingestion_orchestrator.py`](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/ingestion_orchestrator.py) — Multi-session catch-up window, strict target-session arrival verification, unified freshness summary, selective cache invalidation.
- [`backend/app/services/nse_swing/workspace_service.py`](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/workspace_service.py) — Isolated Part G `get_live_stop_monitor_snapshot()` (heartbeat, last tick, feed freshness, persistent deduplicated breach alerts, restart recovery, `STOP_MONITORING_IMPAIRED`, zero broker orders).
- [`backend/app/services/nse_swing/rejection_funnel.py`](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/rejection_funnel.py) — Deferred large JSON columns (`defer()`) for fast funnel aggregation.
- [`backend/app/api/nse_swing.py`](file:///d:/Repository/track-b-live-chart/backend/app/api/nse_swing.py), [`backend/app/screening/api.py`](file:///d:/Repository/track-b-live-chart/backend/app/screening/api.py), [`backend/app/research/api.py`](file:///d:/Repository/track-b-live-chart/backend/app/research/api.py), [`backend/app/trading/api.py`](file:///d:/Repository/track-b-live-chart/backend/app/trading/api.py), [`backend/app/platform/api_v1.py`](file:///d:/Repository/track-b-live-chart/backend/app/platform/api_v1.py) — Wired `nse_swing_cache`, ETag/`304`, `defer()`, selective mutation invalidations, `/freshness`, `/pipeline/status`, `/cache/stats`, `/cache/invalidate`, `/dashboard-highlights`, and Part G `/workspace/stop-monitor`.
- [`frontend/src/lib/nse-swing-api.ts`](file:///d:/Repository/track-b-live-chart/frontend/src/lib/nse-swing-api.ts), [`frontend/src/lib/phase23-api.ts`](file:///d:/Repository/track-b-live-chart/frontend/src/lib/phase23-api.ts), [`frontend/src/lib/phase45-api.ts`](file:///d:/Repository/track-b-live-chart/frontend/src/lib/phase45-api.ts), [`frontend/src/lib/phase6-api.ts`](file:///d:/Repository/track-b-live-chart/frontend/src/lib/phase6-api.ts) — Routed all 11 tabs through `nseSwingQueryCache` with mutation-scoped invalidation.
- [`frontend/src/components/nse_swing/NseSwingWorkspace.tsx`](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/NseSwingWorkspace.tsx), [`frontend/src/components/nse_swing/MySwingWorkspaceView.tsx`](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/MySwingWorkspaceView.tsx), [`frontend/src/components/nse_swing/Phase5PaperTradingView.tsx`](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/Phase5PaperTradingView.tsx), [`frontend/src/components/nse_swing/nse-swing.css`](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/nse-swing.css) — Lean `/dashboard-highlights` boot, lazy tab loading, idle prefetching, Scoped Refresh popover, unified freshness + cache chips, isolated Part G live stop monitor badge, Exclusions & Ledger server-side pagination, render-dedup guards, and CSS `content-visibility: auto` row virtualization.
- [`backend/tests/test_phase6_release.py`](file:///d:/Repository/track-b-live-chart/backend/tests/test_phase6_release.py) — Updated backup/restore drill assertion to verify schema Migration `v13`.

---

## 12. Remaining Honest Blockers & Disclosures

1. **`BSE_CORPORATE_FILINGS` remains `NOT_CONFIGURED`:** All 4 official NSE corporate feeds (`NSE_ANNOUNCEMENTS`, `NSE_FINANCIAL_RESULTS`, `NSE_BOARD_MEETINGS`, `NSE_CORPORATE_ACTIONS`) are `COMPLETE` for `2026-12-04`, but because BSE corporate filings require an accredited/non-WAF-blocked adapter, dual-exchange corporate blackout clearance (`ELIG-009`) honestly holds `SUMICHEM` at `PROVISIONAL_CANDIDATE` with **`0` cleared trade plans** rather than silently bypassing event verification.
2. **Optional Auxiliary Feeds Unconfigured:** `NSE_FO_FII_DERIVATIVES_STATS`, `BSE_FINANCIAL_RESULTS`, and `ISSUER_INVESTOR_RELATIONS` remain explicitly labeled `NOT_CONFIGURED` in Source Health.
3. **Live Stop-Loss Monitoring Outside Market Hours:** Upstox live quotes are unavailable on weekends / outside NSE market hours (`09:15–15:30 IST`). When live quotes cannot be retrieved for open holdings, `/api/nse-swing/workspace/stop-monitor` honestly reports `STOP_MONITORING_IMPAIRED` and never masks stale prices as live protection.
4. **Redis Deployment Optional:** `redis-py` and a local Redis daemon are not installed in this single-worker workstation environment. `NseSwingCacheService` currently runs in bounded in-process `memory_lru_ttl` mode (`4,096` entries / `64 MB`) and automatically enables shared Redis when `REDIS_URL` and `redis-py` are provisioned, falling back safely if Redis disconnects.
