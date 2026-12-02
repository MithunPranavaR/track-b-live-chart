# NSE Swing-Trading Engine — Data-Quality Recovery, UI Navigation Polish, 10-Tab Guides & All-Stock Insight Reports (Evidence Report)

**Generated:** 2026-12-03 IST (`2026-12-02T21:30 UTC`)  
**Workspace:** `d:\Repository\track-b-live-chart`  
**Database:** PostgreSQL 16 (`127.0.0.1:5434/marketlab`), Schema Version **`v11`** (`011_dq_lifecycle_and_provenance_columns`)  
**Scope Guardrails Verified:** Paper-only · Long-only NSE cash equity (`EQ`/`BE`, excluding `RR` REITs) · 1–5 NSE trading sessions · Zero ATR stops · Zero pullback/retest/candlestick rules · Zero averaging down · Zero live broker order routes · Zero fabricated trade plans (`0` cleared plans issued while `BSE_CORPORATE_FILINGS` remains `NOT_CONFIGURED`).

---

## 1. Executive Summary & Verification Matrix

| Workstream | Target Requirement | Status | Direct Verified Evidence |
| :--- | :--- | :---: | :--- |
| **Part A1** | Diagnose all 8 `<200`-session stocks; keep universal `>=200` gate; add separate indicator min-history rules | **DONE** | All 8 verified `GENUINE_INSUFFICIENT_LISTING_HISTORY` with `0` internal missing sessions since listing; `min_history_checks` (`20 EMA >=20`, `50 EMA >=50`, `200 SMA >=200`, `252D >=253`, `universal >=200`) persisted in every stock report |
| **Part A2** | Trace & recover `IDEA 2024-08-30` negative volume (`-81259413`); quarantine invalid bar (never silently zero) | **DONE** | Exact signed-32-bit overflow proved (`4,213,707,883 - 2^32 = -81,259,413`); raw provider anomaly retained as `QUARANTINED`; official NSE `sec_bhavdata_full_30082024.csv` bar (`V=4,213,707,883`, `C=15.64`, SHA-256 `0647822affbe5ab5...`) persisted in PG `BIGINT` |
| **Part A3** | Resolve `BIRET`, `BAGMANE`, `EMBASSY` (`RR` series REITs); retain 501 index accountability; exclude explicitly at `ELIG-002` | **DONE** | All 3 mapped to official Upstox keys (`NSE_EQ|INE0FDU25010`, `NSE_EQ|INE2OVN25015`, `NSE_EQ|INE041025011`), classified `REIT_NON_EQUITY` / `UNSUPPORTED_ASSET_CLASS`, and structurally **`BLOCKED`** at `ELIG-002` (never `DATA_INCOMPLETE`, never `TRADE_CANDIDATE`) |
| **Part A4** | Fix `'datetime.date' object has no attribute 'astimezone'` centrally; refresh all 10 index snapshots cleanly | **DONE** | Centralized `normalize_to_utc`, `normalize_session_datetime`, `normalize_session_date` across `date`, naive `datetime`, UTC `datetime`, IST `datetime`; 10/10 Nifty CSVs re-imported cleanly (`0` parse errors; all 10 prior errors transitioned to `RESOLVED`) |
| **Part A5** | Add Data-Quality Event Lifecycle (`ACTIVE`, `BLOCKING`, `QUARANTINED`, `RESOLVED`, `SUPERSEDED`) & Universe Ops UI | **DONE** | Migration `v11` applied live on PG 16; `30 ACTIVE` -> **`8 ACTIVE` (recent listings only, `0` ERROR/CRITICAL) · `1 QUARANTINED` (IDEA) · `14 RESOLVED` · `16 SUPERSEDED` (`30` historical)**; 4-tab Lifecycle Audit UI verified in Chrome CDP |
| **Part B** | Audit navigation tabs & SVG icons; zero literal `"svg"` text; `aria-hidden="true" focusable="false"` + `<span>` labels | **DONE** | Verified in Chrome CDP DOM audit: `10/10` subnav tabs + sidebar dock have `literalSvgHits = []`, `allSubnavSvgsHidden = true`, `allDockSvgsHidden = true`, `role="tablist"` / `role="tab"` / `aria-selected` |
| **Part C** | Detailed `Guide / How to Use` (all 10 sections) + `Daily 5-Step Walkthrough` accessible in ALL 10 tabs | **DONE** | `NseSwingTabGuideModal.tsx` wired across all 10 tabs via persistent context bar (`TAB 1/10`..`TAB 10/10`); all 10 tabs and all 10 modal sections + 5-step workflow verified in Chrome CDP |
| **Part D** | All-Stock Insight Reports for all 501 stocks + Historical Scan Selector reproducing exact prior scans | **DONE** | 501/501 constituents have complete persisted Insight Reports (provisional `LUPIN`, rejected `IDEA`, blocked REIT `BIRET`, incomplete `<200d` `FRACTAL` all verified); Historical Scan Selector switches across 10 persisted runs (`2026-11-30` .. `2026-12-01`) with race-safe hydration |
| **Part E** | Fix `Excluded (501)` bug & reconcile cross-module counts | **DONE** | `All-Stock Ledger (501)` vs **`Excluded (499)`** (`486 Rejected · 5 Blocked · 8 Data Incomplete`) with `2 Provisional Pending Research` explicitly separated; async filter race condition fixed (`rejectionsSeqRef` / `ledgerSeqRef` / `hydrateSeqRef`) |
| **Part F** | Preserve 1–5 NSE trading session workflow & paper-only discipline | **DONE** | NSE trading-calendar 5-session exit verified (`Fri 2026-11-27 + 4 NSE sessions = Thu 2026-12-03`); zero live broker order endpoints; `0` cleared trade plans issued |
| **Part G** | Acceptance tests, full backend pytest regression, frontend build, real Chrome CDP E2E & visual inspection | **DONE** | **101 / 101** backend tests PASS across all 9 NSE Swing suites; `tsc -b && vite build` PASS (0 errors); Chrome CDP E2E PASS (`0` console errors, `0` page errors, `0` HTTP `>=400` errors); 14 screenshots captured & inspected |

---

## 2. Files Changed & Created

### Backend
- [calendar_service.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/calendar_service.py) — Added `normalize_session_datetime`, `normalize_to_utc`, `normalize_session_date`; hardened `get_latest_completed_trading_day`.
- [models.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/models.py) — Added `lifecycle_status`, `diagnostic_category`, `resolution_note`, `resolved_at`, `superseded_by_run_id`, and `ix_nse_swing_dq_lifecycle` index on `NseSwingDataQualityEvent`.
- [database.py](file:///d:/Repository/track-b-live-chart/backend/app/storage/database.py) — Added idempotent schema migration `v11` (`011_dq_lifecycle_and_provenance_columns`) for PostgreSQL & SQLite.
- [adapters.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/adapters.py) — Added `parse_sec_bhavdata_ohlcv_bytes` and `fetch_bhavdata_ohlcv` on `NseDeliveryAdapter` for official 64-bit NSE Bhavdata bar recovery.
- [universe_service.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/universe_service.py) — Safe date normalization on index import; auto-resolves prior `INDEX_MEMBERSHIP_PARSE_FAILED` events; recognizes official NSE `RR`/`IV` non-equity series (`REIT_NON_EQUITY`, `UNSUPPORTED_ASSET_CLASS`), resolves Upstox master keys, auto-resolves legacy `UNKNOWN_SERIES` DQ events, and reports `unsupported_asset_class_count`.
- [ingestion_orchestrator.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/ingestion_orchestrator.py) — Added `classify_history_insufficiency` (with NSE calendar fallback), `recover_quarantined_bar_from_nse_bhavdata`, auto-superseding of duplicate `INSUFFICIENT_HISTORY` DQ rows, skipping Stage 5 equity fetch for `UNSUPPORTED_ASSET_CLASS` REITs, and automatic cleanup of superseded `upstox_v3_intraday_eod` bars on official daily rollover (`0` bar duplicates).
- [feature_engine.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/feature_engine.py) — Added explicit `min_history_checks` (`ema_20_ready`, `ema_50_ready`, `sma_200_ready`, `breakout_252d_ready`, `universal_eligibility_ready`).
- [screening_and_scoring.py](file:///d:/Repository/track-b-live-chart/backend/app/services/nse_swing/screening_and_scoring.py) — Enhanced `ELIG-002` explanation for `RR` REITs; placed `ELIG-002` `BLOCKED` precedence ahead of `DATA_INCOMPLETE`; enriched `insight_report` with `series`, `security_type`, `instrument_status`, `provider_instrument_key`, `min_history_checks`, and `data_lineage_and_versions`.
- [ranking.py](file:///d:/Repository/track-b-live-chart/backend/app/screening/ranking.py) — Aligned Phase 3 terminal state precedence so `ELIG-002` disallowed asset classes (`RR` REITs / `SM` / `BE`) resolve as `BLOCKED` rather than `DATA_INCOMPLETE`.
- [nse_swing.py](file:///d:/Repository/track-b-live-chart/backend/app/api/nse_swing.py) — Added DQ lifecycle filters & counts to `/ingestion/data-quality`; updated `/ingestion/health` to count only `ACTIVE`/`BLOCKING` critical errors; fixed `/scans/{run_id}/rejections` to exclude `PROVISIONAL_CANDIDATE` and `PRE_BREAKOUT_WATCHLIST` (`499`, never `501`) with explicit bucket counts and `state` filter; added `sort_by`/`sort_dir` on `/scans/{run_id}/ledger`; enriched `/scans/{run_id}/stock/{symbol}`.

### Frontend
- [NseSwingTabGuideModal.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/NseSwingTabGuideModal.tsx) — **Created**: Full 10-tab reference guides (all 10 mandatory sections per tab), interactive tab quick-switcher, `First-Time Walkthrough & Daily 5-Step Routine`, and `TabGuideButton`.
- [NseSwingWorkspace.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/NseSwingWorkspace.tsx) — Upgraded accessible `.nse-swing-subnav` (`role="tablist"`, `role="tab"`, `aria-hidden="true" focusable="false"` icons, `<span>` labels), persistent Tab Context + Historical Scan Selector + Guide/Walkthrough bar across all 10 tabs, All-Stock Insight Reports (501) search/state-chips/breakout/sort controls, Excluded (`499`) state filter pills & separated provisional disclosure, Universe & Ops DQ Lifecycle Audit tabs, and sequence-ref guards (`hydrateSeqRef`, `ledgerSeqRef`, `rejectionsSeqRef`) eliminating async filter races.
- [NseSwingStockDetailModal.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/NseSwingStockDetailModal.tsx) — Added ISIN/series/security_type/regime/run_id header metadata, 10D/20D momentum, 20D/50D/252D breakout status with `min_history_checks` badges, `data_lineage_and_versions`, and `aria-hidden="true" focusable="false"` icons.
- [nse-swing.ts](file:///d:/Repository/track-b-live-chart/frontend/src/types/nse-swing.ts) & [nse-swing-api.ts](file:///d:/Repository/track-b-live-chart/frontend/src/lib/nse-swing-api.ts) — Added DQ lifecycle types/params, `getNseSwingScanById`, ledger sort params, and separated rejection metadata fields.
- [App.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/App.tsx), [Phase23ScreeningView.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/Phase23ScreeningView.tsx), [Phase4ResearchView.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/Phase4ResearchView.tsx), [Phase5PaperTradingView.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/Phase5PaperTradingView.tsx), [Phase6PlatformHubView.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/Phase6PlatformHubView.tsx) — Added `aria-hidden="true" focusable="false"` and `<span>` labels on navigation and action icons.

### Tests & Audit Artifacts
- [test_dq_recovery_and_workflow_acceptance.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_dq_recovery_and_workflow_acceptance.py) — **Created**: 8 dedicated acceptance tests covering Parts A–F.
- [test_nse_swing_engine_e2e.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_nse_swing_engine_e2e.py) & [test_phase6_release.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_phase6_release.py) — Aligned 2 legacy assertions with REIT `BLOCKED` precedence and schema version `v11`.
- [data_quality_recovery_audit.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/data_quality_recovery_audit.json) — Machine-readable audit dump from live PostgreSQL 16 recovery.

---

## 3. Data-Quality Event Recovery (Before vs After — Live PostgreSQL 16)

### 3.1 Lifecycle Audit Transition (`30 ACTIVE` -> `8 ACTIVE` Warnings, `0` Active `ERROR`/`CRITICAL`)

| Event Class | Before (Raw Legacy State) | After (`schema v11` Lifecycle) | Root Cause & Resolution Proof |
| :--- | :--- | :--- | :--- |
| `INDEX_MEMBERSHIP_PARSE_FAILED` (10 indices) | `10 ACTIVE` (`ERROR`) | **`10 RESOLVED`** | Fixed `datetime.date.astimezone()` crash centrally via `calendar_service.py`; all 10 official Nifty CSVs re-imported cleanly (`2026-12-02 20:29:06–10 UTC`) with SHA-256 verification |
| `UNKNOWN_SERIES` (`BIRET`, `BAGMANE`, `EMBASSY`) | `3 ACTIVE` (`WARNING`) | **`3 RESOLVED`** | Recognized NSE official `RR` REIT series (`REIT_NON_EQUITY`, `UNSUPPORTED_ASSET_CLASS`), resolved Upstox keys (`0` unresolved mappings), retained 501 index memberships, explicitly excluded at `ELIG-002` (`BLOCKED`) |
| `NEGATIVE_VOLUME` (`IDEA 2024-08-30`) | `1 ACTIVE` (`ERROR`) | **`1 RESOLVED`** + **`1 QUARANTINED`** | Proved Upstox V3 signed 32-bit int overflow (`4,213,707,883 - 2^32 = -81,259,413`). Raw invalid bar preserved as `QUARANTINED`; recovered official NSE `sec_bhavdata_full_30082024.csv` bar (`O=16.44 H=16.44 L=15.39 C=15.64 V=4,213,707,883`, SHA-256 `0647822affbe5ab58b007f8cc419b82075124793c9b0d6e358bce8dbc74afe4d`) persisted in PG (`quality_status=VALID`, `source_id=nse_sec_bhavdata_full_recovery`) |
| `INSUFFICIENT_HISTORY` (8 recent listings) | `16 ACTIVE` (8 dupes across 11-30 & 12-01) | **`8 ACTIVE`** (`WARNING`, `GENUINE_INSUFFICIENT_LISTING_HISTORY`) + **`16 SUPERSEDED`** | Verified all 8 have `0` missing sessions since NSE listing; deduplicated prior runs into `SUPERSEDED` while keeping universal `>=200`-session gate strictly enforced |
| **Total Audit Rows** | **30 (`30 ACTIVE`, `11 ERROR`)** | **39 (`8 ACTIVE` warnings, `0 BLOCKING`, `0` active `ERROR`/`CRITICAL`, `1 QUARANTINED`, `14 RESOLVED`, `16 SUPERSEDED`)** | Historical audit trail 100% preserved — zero deleted audit history |

Also resolved during ingestion verification: removed `498` stock + `10` index superseded provisional `upstox_v3_intraday_eod` rows on `2026-12-01` and hardened `upsert_daily_stock_bars` / `upsert_daily_index_bars` to automatically delete provisional `upstox_v3_intraday_eod` bars when official `upstox_v3_daily` / `upstox_v3_index` bars arrive (**remaining duplicate bars: `0` stock, `0` index**).

### 3.2 All 8 Insufficient-History Constituents (Exact Diagnostics)

| Symbol | ISIN | Provider Key | Sessions | First Session | Last Session | Internal Gaps | Diagnostic Category |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `FRACTAL` | `INE212S01015` | `NSE_EQ\|INE212S01015` | 195 | `2026-02-16` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |
| `CLEANMAX` | `INE647U01026` | `NSE_EQ\|INE647U01026` | 185 | `2026-03-02` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |
| `CMPDI` | `INE05HV01027` | `NSE_EQ\|INE05HV01027` | 167 | `2026-03-30` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |
| `VAML` | `INE1CDF01017` | `NSE_EQ\|INE1CDF01017` | 117 | `2026-06-15` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |
| `VEDPOWER` | `INE694L01019` | `NSE_EQ\|INE694L01019` | 117 | `2026-06-15` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |
| `VISL` | `INE1CLE01013` | `NSE_EQ\|INE1CLE01013` | 117 | `2026-06-15` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |
| `VOGL` | `INE704J01044` | `NSE_EQ\|INE704J01044` | 117 | `2026-06-15` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |
| `HEGRAPHITE` | `INE0Y9J01020` | `NSE_EQ\|INE0Y9J01020` | 3 | `2026-11-27` | `2026-12-01` | 0 | `GENUINE_INSUFFICIENT_LISTING_HISTORY` |

### 3.3 All 10 Refreshed Nifty Index Snapshots (`2026-12-02` UTC)

| Index Code | Display Name | Constituents | SHA-256 Prefix | Observed (UTC) | Status |
| :--- | :--- | :---: | :--- | :--- | :---: |
| `NIFTY_50` | Nifty 50 | 50 | `f5ba4027d935ae72` | `2026-12-02T20:29:06Z` | `IMPORTED` |
| `NIFTY_BANK` | Nifty Bank | 14 | `eac5d4d5a1d9cfdb` | `2026-12-02T20:29:07Z` | `IMPORTED` |
| `NIFTY_FINANCIAL_SERVICES` | Nifty Financial Services | 20 | `2940005fd8c544b7` | `2026-12-02T20:29:07Z` | `IMPORTED` |
| `NIFTY_NEXT_50` | Nifty Next 50 | 50 | `b05337532e755953` | `2026-12-02T20:29:07Z` | `IMPORTED` |
| `NIFTY_MIDCAP_150` | Nifty Midcap 150 | 150 | `c99b7ef386cd421c` | `2026-12-02T20:29:08Z` | `IMPORTED` |
| `NIFTY_SMALLCAP_250` | Nifty Smallcap 250 | 251 (`CSV verified`) | `0b0fcf96c6f2967e` | `2026-12-02T20:29:08Z` | `IMPORTED` |
| `NIFTY_IT` | Nifty IT | 10 | `22d3781a4d27ac42` | `2026-12-02T20:29:09Z` | `IMPORTED` |
| `NIFTY_AUTO` | Nifty Auto | 15 | `6dd41b7a227ceb08` | `2026-12-02T20:29:10Z` | `IMPORTED` |
| `NIFTY_PHARMA` | Nifty Pharma | 20 | `9013c84ddc85388d` | `2026-12-02T20:29:10Z` | `IMPORTED` |
| `NIFTY_METAL` | Nifty Metal | 15 | `44e0ab7b8278fdd4` | `2026-12-02T20:29:10Z` | `IMPORTED` |

- **Raw memberships:** `595` -> **Deduplicated unique constituents:** `501` (`498` mainboard equities + `3` `RR` REITs; `89` multi-index overlaps; **`0` unresolved mappings**).
- **Ingestion Run (`DAILY_INCREMENTAL`):** `be664c7fdec04af29b3c6c0018e9d613` — `COMPLETED` (`508/508`, `0` failed, `0` unresolved).

---

## 4. Canonical `2026-12-01` Scan & Cross-Module Reconciliation

| Engine / Endpoint | Run ID | Status | Universe | Cleared | Provisional | Watchlist | Rejected | Blocked | Data Incomplete | Unique Excluded |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **ScanOrchestrator (Dashboard / Ledger / Excluded)** | `5d96e0128627404695e0049e31d8ef43` | `PARTIAL` (`100%` terminal) | `501/501` | `0` | `2` (`LUPIN`, `AETHER`) | `0` | `486` | `5` (`3` RR REITs + `STLTECH`, `HFCL`) | `8` (exact 8 `<200d` listings) | **`499`** (`!= 501`) |
| **Phase 6 DailyPlatformOrchestrator (`LIVE_OFFICIAL`)** | `ae025a79d85c47338c7bb14a73a920f6` | `PARTIALLY_COMPLETE` | `501/501` (`100%` terminal, `98.6%` EOD data) | `0` | — | `46` | `439` | `9` (incl. `RR` REITs & `BE`) | `7` | `455` |

### Verified Stock-Level Insight Report Spot Checks (`run_id=5d96e0128627404695e0049e31d8ef43`)
1. **Provisional Candidate — `LUPIN`** (`INE326A01037`, `EQ`, `MAINBOARD_EQUITY`, `NIFTY_MIDCAP_150` / `NIFTY_PHARMA`): `PROVISIONAL_CANDIDATE`, Score `84.0/100` (`Tech 81.0/90 + Positioning 3.0/10`), `HIGH_50D` breakout above `₹2,135.0`, `5D +8.94%`, `RS5D +6.80pp`, `Vol 1.84x`, `Delivery 56.56%`, `F&O Long build-up`, `No Trade Plan Created` (`ELIG-009`: missing `BSE_CORPORATE_FILINGS`).
2. **Unsupported Asset Class — `BIRET`** (`INE0FDU25010`, `RR`, `REIT_NON_EQUITY`, `NIFTY_SMALLCAP_250`): **`BLOCKED`** (`ELIG-002`: non-equity `RR` REIT excluded from mainboard cash-equity strategy; retained in 501-constituent union for accountability).
3. **Genuine `<200d` Listing — `FRACTAL`** (`INE212S01015`, `EQ`, `MAINBOARD_EQUITY`, `NIFTY_SMALLCAP_250`): **`DATA_INCOMPLETE`** (`195 < 200` sessions; `ELIG-003`; `20 EMA`/`50 EMA` ready, `200 SMA`/`252D` not ready; `0` missing internal sessions since `2026-02-16`).
4. **Recovered Historical Bar — `IDEA`** (`INE669E01016`, `EQ`, `MAINBOARD_EQUITY`, `NIFTY_NEXT_50`): **`REJECTED`** (`758` valid continuous sessions including recovered `2024-08-30` NSE Bhavdata bar; rejected on technical setup rules rather than corrupted data).

---

## 5. Automated Test, Build & Real Browser Verification Evidence

### 5.1 Backend Pytest Regression — **101 / 101 PASSED (`0` Failed)**

| Suite | Tests | Result | Notes |
| :--- | :---: | :---: | :--- |
| `test_dq_recovery_and_workflow_acceptance.py` | 8 | **PASS** | Date normalization (all 4 types), 10-index import, history diagnostic classification, separate min-history checks, `IDEA` quarantine+NSE recovery, `RR` REIT `BLOCKED` (`ELIG-002`), `499 != 501` excluded count + historical scan replay, 5-trading-session NSE calendar & zero live order routes |
| `test_nse_swing_phase1_ingestion.py` | 35 | **PASS** | Full Phase 1 ingestion, durability, fault injection & 600-instrument scale benchmark |
| `test_nse_swing_engine_e2e.py` | 8 | **PASS** | End-to-end daily scan, REIT `BLOCKED` reconciliation, provisional gating, backtest caveats |
| `test_phase2_market_features.py` | 11 | **PASS** | Indicators, market regime precedence, breadth, peer baskets |
| `test_phase3_screening.py` | 11 | **PASS** | Hard gates, setup filters, ranking, tie-breakers |
| `test_phase4_research.py` | 10 | **PASS** | Catalysts, F&O positioning, news evidence, source health |
| `test_phase5_trading.py` | 6 | **PASS** | Paper-only execution, structural stop, cost solver, 5-session exit |
| `test_phase6_release.py` | 8 | **PASS** | Platform orchestration, resilience, encrypted backup/restore drill (`schema_v=11`), 2x load benchmark |
| `test_system_integrity_trust_audit.py` | 4 | **PASS** | Quantitative integrity & accounting identity audit |
| **Total** | **101** | **101 PASS / 0 FAIL** | Zero regressions across all phases |

### 5.2 Frontend Production Build
- Command: `npm --prefix d:\Repository\track-b-live-chart\frontend run build` (`tsc -b && vite build`)
- Result: **PASS (Exit 0, `✓ 1608 modules transformed`, built in `4.76s`)**

### 5.3 Real Headless Chrome CDP Verification (`D:\Temp\e2e_cdp_part_g_verify.py`)
- **Console Errors:** `0`
- **Uncaught Page Errors:** `0`
- **API HTTP `>= 400` Errors:** `0`
- **Part B Nav DOM Audit:** `tabCount=10`, `tablistRole="tablist"`, `literalSvgHits=[]`, `allSubnavSvgsHidden=true`, `allDockSvgsHidden=true`, `All-Stock Ledger (501)`, `Excluded (499)`, `Cleared Plans (0)`
- **Part C All-10-Tab Guides:** Verified `Guide / How to Use` & `5-Step Walkthrough` buttons present on every single tab (`TAB 1/10`..`TAB 10/10`), all 10 reference guide sections rendered cleanly, and `Daily 5-Step Walkthrough` (`1–5 NSE trading sessions`) verified
- **Part D Insight Reports & Historical Scan Replay:** Verified modal Insight Reports for `LUPIN`, `BIRET`, `FRACTAL`, `IDEA`; verified Historical Scan Selector lists `10` persisted scans, switches to `2026-11-30` (`e054be46`), and restores `2026-12-01` (`5d96e012`) via `Latest`
- **Part E Excluded Reconciliation:** Verified `Unique Excluded Securities: 499 / 501` (`486 Rejected · 5 Blocked · 8 Data Incomplete · 2 Provisional separate`); clicking `Blocked (5)` renders exact 5 blocked stocks (`STLTECH`, `EMBASSY`, `BAGMANE`, `BIRET`, `HFCL`) with `ELIG-002` / `ELIG-006`
- **Part A5 DQ Lifecycle UI:** Verified `Current Unresolved (8)`, `Active ERROR/CRITICAL: 0`, `Quarantined (1)` (`IDEA` `4,213,707,883` recovery proof), and `Historical Resolved/Superseded (30)`
- **Visual Screenshots Inspected:** `e2e_partg_tab01_dashboard.png`, `e2e_partg_guide_modal.png`, `e2e_partg_walkthrough.png`, `e2e_partg_tab06_ledger_501.png`, `e2e_partg_insight_lupin.png`, `e2e_partg_insight_biret.png`, `e2e_partg_insight_fractal.png`, `e2e_partg_tab07_excluded_499.png`, `e2e_partg_tab07_blocked5.png`, `e2e_partg_tab09_ops_dq_current.png`, `e2e_partg_tab09_ops_dq_quarantined.png`, `e2e_partg_tab05_phase6.png`

---

## 6. Transparently Disclosed Remaining External Blockers (Unchanged & Honest)

1. **`BSE_CORPORATE_FILINGS` (`NOT_CONFIGURED`):** `api.bseindia.com` enforces HTTP 403 Akamai/WAF restrictions without a sanctioned commercial/licensed BSE corporate filings feed. Per safety policy, this gate is **NOT bypassed**, so 4/5 NSE corporate feeds are `COMPLETE` and technically qualified setups (`LUPIN`, `AETHER`) remain honestly held at `PROVISIONAL_CANDIDATE` with **`0` cleared trade plans**.
2. **Upstox V3 Overnight Rollover Window (`02:00 IST`):** At `2026-12-03 ~02:05–03:00 IST`, Upstox V3 historical `days/1` latest settled bar is `2026-12-01` while intraday `days/1` resets before `2026-12-02` publishes into historical daily candles. Freshness transparently displays `BEHIND EXPECTED SESSION (2026-12-02) · Complete Data: 2026-12-01`; running `DAILY_INCREMENTAL` once Upstox publishes `2026-12-02` daily candles advances both data and scan cleanly.
3. **Historical Point-in-Time Index Constituents & Strategy Edge:** Multi-year backtests remain subject to survivorship caveat (`niftyindices.com` provides current snapshots only) and negative empirical net expectancy across frozen V1/V2/V3 — real-money deployment remains strictly **NO-GO / PAPER ONLY**.
4. **Git Repository:** Workspace does not have `.git` initialized; left untouched per workspace constraints.
