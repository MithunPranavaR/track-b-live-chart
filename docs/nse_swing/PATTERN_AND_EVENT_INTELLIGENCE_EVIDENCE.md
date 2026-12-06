# Chart Pattern Intelligence (72 Entries) & Stock Event-Response Learning Engine (412 Entries) — Final Release Evidence Report

**Date:** December 6, 2026  
**Workspace:** `d:\Repository\track-b-live-chart`  
**Canonical Active Scan Reconciled:** `668e86664bf94ed2b434724f8749a6c7` (`2026-12-04`, `501 / 501` unique 10-index NSE constituents, `CURRENT` freshness)  
**Database:** PostgreSQL 16 (`127.0.0.1:5434/marketlab`) — Schema Migration **`v14`** (`014_pattern_and_event_response_intelligence`)  
**Engine Version:** `3.0.0` (Pattern & Event Intelligence) integrated cleanly alongside existing Stock Intelligence `v2.0.0` & 100-point scoring weights (**production weights untouched**)  
**Execution Mode:** **Long-Only · 1–5 NSE Trading Sessions · Paper-Only (Zero Live Broker Order Routes)**

---

## 1. Executive GO / NO-GO Summary & Gate A–E Verification Matrix

| Gate / Deliverable | Status | Verified Evidence |
|---|---|---|
| **Part 0: Screener UI Cleanup** | **PASS** | Removed highlighted `RUN COMPLETED · Session 2026-12-04 · PROVENANCE: LIVE_OFFICIAL` banner in `Phase23ScreeningView.tsx`; moved `Export CSV` inline on Screener header bar. Verified via live Chrome CDP (`pe_v1_screener_clean.png`). |
| **Gate A: Catalogues, Configs & Migration `v14`** | **PASS** | `72/72` chart patterns (5 families, IDs `1..72`) and `412/412` stock events (13 groups, IDs `1..412`) persisted verbatim in PG16 (`intel_pattern_catalogue`, `intel_event_catalogue`) with exact SHA-256 checksums and documented source duplicate aliases (`31/32` & `71`, `22` & `209`, `30` & `91`). All 12 ORM tables created via Migration `v14`. |
| **Gate B: 72-Entry Multi-TF Pattern Engine** | **PASS** | `5,543` deterministic detections persisted on canonical scan across `1W` (`2,384`), `1D` (`2,822`), `1H` (`174`), `15M` (`163`) and all 5 families (`65` distinct pattern IDs triggered live; all 72 entries mapped). `30,259` historical causal `+1/+3/+5` session outcomes logged in `chart_pattern_outcomes`. Zero ATR, zero look-ahead confirmed pivots, overlap deduplication, bearish = `RISK_WARNING_OR_INVALIDATE_LONG`, candlesticks = `CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY`. |
| **Gate C: 412-Event Backfill & T−5..T+5 Event Studies** | **PASS** | `5,548` canonical official NSE events persisted across `499 / 501` constituents (`4,288` official NSE quarterly results + `2,047` corporate actions + `1,370` announcements + `178` bulk/block deals + `8` MWPL ban records). `4,600` `COMPLETE` corporate-action-adjusted T−5..T+5 studies + `834` `PENDING_FUTURE_SESSIONS` (never zeroed) + `88` `INSUFFICIENT_BARS`. `53` distinct 412-catalogue event IDs observed live. |
| **Gate D: Hierarchical Learning, Adaptive Motifs & Unified Signal Composer** | **PASS** | `3,708` hierarchical signatures (`42` UNIVERSE, `394` SECTOR, `3,272` STOCK) with Empirical Bayes shrinkage, Wilson 95% CIs, Benjamini-Hochberg FDR (`401` hypotheses tested), strict sample policy (`6` `VALIDATED`, `105` `ELIGIBLE_FOR_VALIDATION`, `312` `EXPLORATORY`, `3,285` `DESCRIPTIVE_ONLY`). `6` adaptive unsupervised motifs trained strictly on `< 2026-06-01` (`n=3,793`) & tested on chronological OOS holdout `>= 2026-06-01` (`n=563`), yielding `3` OOS-`VALIDATED` motifs. `501 / 501` constituents reconciled in `stock_event_signals`. |
| **Gate E: Cached APIs, Upgraded Stock Inspect UI, Tests & Safety Audit** | **PASS** | Cached FastAPI `/api/nse-swing/intel/...` endpoints (`2.0–3.3ms` warm `HIT`, `1.9–2.9ms` ETag `304`), frontend `tsc -b && vite build` passed (`0` errors), Stock Inspect upgraded with `PatternIntelligencePanel` (SVG overlays + event pins), `HistoricalEventReactionsPanel` (signature cards + T−5..T+5 SVG overlay chart + paginated NSE filings + adaptive motifs), and `Unified Signal Composer`, live Chrome CDP `PE_V1_ALL_CDP_CHECKS_PASSED` (`0` console/page/HTTP errors), zero live broker order routes. |
| **External Unconfigured Sources (Honest Status)** | **BLOCKED (EXTERNAL / EXPECTED)** | `BSE_CORPORATE_FILINGS` (`NOT_CONFIGURED` — BSE WAF), `CONSENSUS_ESTIMATES` (`NOT_CONFIGURED` — all earnings tagged `SURPRISE_NOT_EVALUABLE`), Issuer revenue/orderbook denominator (`materiality_status = UNKNOWN`). Explicitly surfaced across API & UI; never fabricated. |

**Release Recommendation:** **GO (PAPER-ONLY RESEARCH RELEASE)** — All deterministic engineering, statistical learning, caching, UI, regression, and safety acceptance gates PASS with honest disclosure of unconfigured external feeds.

---

## 2. Changed & Created Files Inventory

### Backend (`d:\Repository\track-b-live-chart\backend\`)
- `config/pattern_event_intel/pattern_detection_config.yaml` — Verbatim persisted pattern policy & detection thresholds (zero ATR, no pullback, candlesticks `CONTEXT_ONLY`).
- `config/pattern_event_intel/event_reaction_config.yaml` — Verbatim persisted event-study, shrinkage, sample policy & 11-class signal config.
- `config/pattern_event_intel/chart_pattern_catalogue_72.csv` — Verbatim 72-pattern catalogue (`SHA-256: 5a8d7c91159087c55f4c99c0f16653d2b9fefe2e477fc6e878b459c19e786caf`).
- `config/pattern_event_intel/stock_event_catalogue_412.csv` — Verbatim 412-event catalogue across 13 groups (`SHA-256: 2db360ddff1e47de005c861b57186348cfd47c8434a144a00e83ad5fe536b5f4`).
- `app/pattern_event_intel/__init__.py` — Package version `3.0.0`.
- `app/pattern_event_intel/models.py` — 12 SQLAlchemy 2.0 ORM tables for Migration `v14`.
- `app/pattern_event_intel/catalogues.py` — Deterministic catalogue loaders, SHA-256 checksums, duplicate alias canonicalization, idempotent DB sync.
- `app/pattern_event_intel/pattern_engine.py` — Zero-ATR confirmed zigzag pivots (`1W/1D/1H/15M`), deterministic detectors covering all 72 catalogue entries, corporate-action gap exclusion, overlap clustering, causal forward `+1/+3/+5` historical outcome logger.
- `app/pattern_event_intel/event_engine.py` — Strict Asia/Kolkata T0 session alignment, 412-event rule classifier, official multi-year NSE backfill (financial results, corporate actions, announcements, bulk/block deals, MWPL ban), deduplication, ±7d overlap flagging, corporate-action-adjusted T−5..T+5 window studies.
- `app/pattern_event_intel/learning_engine.py` — Exact Wilson 95% CIs, two-sided binomial p-values, Benjamini-Hochberg FDR, Empirical Bayes hierarchical shrinkage (`STOCK -> SECTOR -> UNIVERSE`), chronological train/OOS validation, adaptive unsupervised k-means motif discovery, Unified Signal Composer, and 501-stock backfill orchestrator.
- `app/pattern_event_intel/api.py` — Cached FastAPI router mounted at `/api/nse-swing/intel`.
- `app/storage/database.py` — Added Migration `v14` (`014_pattern_and_event_response_intelligence`).
- `app/services/nse_swing/cache_service.py` — Added `intel_catalogues`, `intel_coverage`, `intel_stock_detail`, `intel_event_reactions` cache policies & `intel_latest` scan invalidation tag.
- `app/main.py` — Mounted `pattern_event_intel_router` at `/api/nse-swing/intel`.
- `tests/test_pattern_event_intelligence.py` — Dedicated unit, statistical, synthetic fixture, API cache/ETag, 501-coverage, and paper-only audit suite.
- `tests/test_phase6_release.py` — Updated schema migration version assertion from `13` to `14`.

### Frontend (`d:\Repository\track-b-live-chart\frontend\`)
- `src/components/nse_swing/Phase23ScreeningView.tsx` — Removed highlighted `RUN COMPLETED` provenance banner, removed unused `AlertTriangle`/`CheckCircle2` imports, moved `Export CSV` inline on Screener header bar.
- `src/types/nse-swing.ts` — Added typed interfaces for 72-pattern detections, empirical hit rates, hierarchical signatures, T−5..T+5 event studies, event-aligned overlay curves, adaptive motifs, and Unified Signal Composer.
- `src/lib/nse-swing-api.ts` — Added `getStockPatternEventIntel`, `getPatternEventCoverage`, `getPatternEventCatalogues`.
- `src/lib/nse-swing-query-cache.ts` — Added frontend cache routing policy for `/api/nse-swing/intel/`.
- `src/components/nse_swing/PatternIntelligencePanel.tsx` — Multi-timeframe (`1W/1D/1H/15M`) pattern cards, policy badges, historical 5D hit-rate lookup (`N`, hit rate, median return, target>stop), and interactive daily SVG price chart with structural overlays + official event flag pins (`E`).
- `src/components/nse_swing/HistoricalEventReactionsPanel.tsx` — Same-stock learned event signature cards (`n`, Wilson 95% CI, EB shrinkage, evidence tier), Event-Aligned T−5..T+5 SVG Overlay Chart (all instances + median curve + latest event curve), paginated official NSE event table with clickable filing links and expandable 11-session breakdown, and OOS-tested Adaptive Discovered Motifs panel.
- `src/components/nse_swing/NseSwingStockDetailModal.tsx` — Upgraded to 7 research tabs (preserving all prior v5 cleanups: icon-only Watchlist/Portfolio/HTML-Download, backdrop click-outside close, no `X`), wiring `PatternIntelligencePanel` into Tab 3, `HistoricalEventReactionsPanel` into new Tab 6, Unified Signal Composer into Tab 7, and enriching HTML report downloads.

---

## 3. Catalogue Integrity, Checksums & Duplicate Alias Documentation

- **Chart Pattern Catalogue (`72 / 72` rows, IDs `1..72`):**
  - SHA-256: `5a8d7c91159087c55f4c99c0f16653d2b9fefe2e477fc6e878b459c19e786caf`
  - Families (5): `reversal` (16), `continuation` (16), `price_structure` (16), `harmonic` (10), `candlestick` (14)
  - Documented Source Duplicates Canonicalized: Pattern IDs `31` (`Rising Three Methods`) & `32` (`Falling Three Methods`) in `continuation` explicitly preserve bidirectional aliases with ID `71` (`Rising Three Methods, Falling Three Methods`) in `candlestick` — never double-counted.
- **Stock Event Catalogue (`412 / 412` rows, IDs `1..412`, `13` groups):**
  - SHA-256: `2db360ddff1e47de005c861b57186348cfd47c8434a144a00e83ad5fe536b5f4`
  - Combined YAML `config_hash`: `162616fafaa0f143`
  - Documented Source Duplicate Aliases: Event IDs `22` & `209` (`auditor_qualification`), IDs `30` & `91` (`rights_issue`), plus cross-group lifecycle keys automatically linked via `aliases_json`.

---

## 4. Live 501-Stock Universe Backfill Evidence (`2026-12-04`)

### 4.1 Chart Pattern Coverage & Detections (`5,543` total across `65` distinct pattern IDs)
- **By Timeframe:** `1W: 2,384` · `1D: 2,822` · `1H: 174` · `15M: 163`
- **By Family:** `price_structure: 2,354` · `reversal: 1,896` · `candlestick: 730` *(100% `NONE_DISPLAY_ONLY / ENTRY_DISABLED_BY_POLICY`)* · `continuation: 451` · `harmonic: 112`
- **Pattern Coverage (501/501):** `DETECTED: 497` · `INSUFFICIENT_HISTORY: 1` (`HEGRAPHITE`) · `NOT_EVALUABLE: 3` (3 blocked REITs)
- **Realized Historical `+1/+3/+5` Session Outcomes Logged:** `30,259` closed-bar outcomes in `chart_pattern_outcomes`

### 4.2 Official Multi-Year NSE Event Source Coverage (`2024-01-01`..`2026-12-04`)

| Source Code | Status | Records Ingested | Notes |
|---|---|---|---|
| `NSE_FINANCIAL_RESULTS_OFFICIAL` | **COMPLETE** | `4,288` | Official NSE `corporates-financial-results` (Quarterly, 2024–2026) |
| `NSE_CORPORATE_ACTIONS_OFFICIAL` | **COMPLETE** | `2,047` | Official NSE `corporates-corporateActions` (Dividends, Splits, Bonuses, Buybacks, Rights, Demergers) |
| `NSE_ANNOUNCEMENTS` | **COMPLETE** | `1,370` | Official NSE Corporate Announcements filings (`research_source_items`) |
| `NSE_BULK_BLOCK_DEALS` | **COMPLETE** | `178` | Official NSE Bulk & Block Deals archives |
| `NSE_MWPL_BAN_LIST` | **COMPLETE** | `8` | Official NSE F&O Ban Period snapshots |
| `BSE_CORPORATE_FILINGS` | **NOT_CONFIGURED** | `0` | Honest status; external WAF / unconfigured feed |
| `CONSENSUS_ESTIMATES` | **NOT_CONFIGURED** | `0` | All earnings results strictly tagged `SURPRISE_NOT_EVALUABLE` |

- **Deduplicated Canonical Events Persisted:** `5,548` events across `499 / 501` constituents (`53` distinct catalogue event IDs observed)
- **T−5..T+5 Event Study Breakdown:** `COMPLETE: 4,600` · `PENDING_FUTURE_SESSIONS: 834` (recent late-Nov/Dec 2026 events with `< 5` future sessions — strictly `None`, never `0`) · `INSUFFICIENT_BARS: 88`

### 4.3 Real Source-Linked T−5..T+5 Event Study Example (`RELIANCE`, Event ID `#26`)
- **Event:** `RELIANCE` — *Dividend - Rs 6 Per Share* (`final_dividend`, `source_event_id = 26`)
- **Official Source URL:** `https://www.nseindia.com/companies-listing/corporate-filings-actions?symbol=RELIANCE`
- **Dates:** Announcement / Ex-Date = `2026-06-05`, Reaction Session (`T0`) = `2026-06-05` (`DATE_ONLY_TRADING_SESSION`)
- **Window Summary (Corporate-Action-Adjusted):** Pre-Run `T-5..T-1 = -3.47%` · Day 0 Gap `+0.06%` · Day 0 Close `-0.97%` (`RVol 1.03x`) · `T0..T+5` Stock Return `-0.82%` · `T0..T+5` Abnormal vs Nifty `-0.76%` · MFE `+0.74%` · MAE `-2.93%`
- **Session Trace (`T-1`..`T+5`):** `T-1 (2026-06-04): ₹1,303.70 (0.00%)` → `T0 (2026-06-05): ₹1,291.00 (-0.97%)` → `T+1 (2026-06-08): ₹1,263.30 (-3.10%)` → `T+2: ₹1,269.20 (-2.65%)` → `T+3: ₹1,258.80 (-3.44%)` → `T+4: ₹1,263.00 (-3.12%)` → `T+5 (2026-06-12): ₹1,293.00 (-0.82%, CAR Nifty -0.76%)`

### 4.4 Hierarchical Learned Event Signatures (`3,708` persisted · `401` BH-FDR tested)
- **Tier Counts:** `VALIDATED: 6` · `ELIGIBLE_FOR_VALIDATION: 105` · `EXPLORATORY: 312` · `DESCRIPTIVE_ONLY: 3,285`

**All 6 Statistically `VALIDATED` Signatures (`n >= 20`, BH `FDR q <= 0.10`, Chronological OOS Holdout `>= 2026-06-01` Confirmed):**

| Scope | Key | Event Type | `n` | Hit Rate (Wilson 95% CI) | Med Abn `T0..T+5` | BH FDR `q` | OOS `n` / Med Abn | Classification |
|---|---|---|---:|---|---:|---:|---:|---|
| `UNIVERSE` | `ALL_501` | `all_dividends` | 1,811 | 43.0% `[40.7%–45.3%]` | `-0.72%` | `0.0000` | `452` / `-0.46%` | `NO_MEANINGFUL_REACTION_OR_POSSIBLY_PRICED_IN` |
| `UNIVERSE` | `ALL_501` | `final_dividend` | 1,009 | 44.5% `[41.5%–47.6%]` | `-0.50%` | `0.0390` | `318` / `-0.13%` | `NO_MEANINGFUL_REACTION_OR_POSSIBLY_PRICED_IN` |
| `UNIVERSE` | `ALL_501` | `interim_dividend` | 760 | 42.2% `[38.8%–45.8%]` | `-1.01%` | `0.0042` | `125` / `-0.71%` | `EVENT_REACTION_INCONSISTENT` |
| `SECTOR` | `PEER_BASKET:FMCG` | `all_dividends` | 129 | 32.8% `[25.3%–41.3%]` | `-1.32%` | `0.0167` | `31` / `-1.46%` | `RECURRING_NEGATIVE_POST_EVENT_RESPONSE` |
| `SECTOR` | `PEER_BASKET:FMCG` | `final_dividend` | 59 | 27.1% `[17.4%–39.6%]` | `-1.25%` | `0.0390` | `18` / `-2.18%` | `RECURRING_NEGATIVE_POST_EVENT_RESPONSE` |
| `UNIVERSE` | `ALL_501` | `special_dividend` | 42 | 21.4% `[11.7%–35.9%]` | `-2.00%` | `0.0273` | `9` / `-2.47%` | `PRE_EVENT_DRIFT` |

**Representative Same-Stock `EXPLORATORY` Signatures (with Empirical Bayes Shrinkage):**
- `PFC · all_dividends`: `n=15`, Hit `46.7%` `[24.8%–69.9%]`, Med Abn `-1.47%`, EB Shrunk `-1.10%` (`w=65.2%`), Worst MAE `-8.76%`
- `RECLTD · all_dividends`: `n=14`, Hit `35.7%` `[16.3%–61.2%]`, Med Abn `-2.13%`, EB Shrunk `-1.50%` (`w=63.6%`), Worst MAE `-8.78%`
- `CAMS · all_dividends`: `n=12`, Hit `58.3%` `[32.0%–80.7%]`, Med Abn `+1.66%`, EB Shrunk `+0.64%` (`w=60.0%`), Worst MAE `-9.88%`

### 4.5 Adaptive Unsupervised Discovered Motifs (Train `< 2026-06-01`, `n=3,793` · OOS Holdout `>= 2026-06-01`, `n=563`)

| Motif Key | Learned Motif Label | Train `n` / Med Abn | OOS `n` / Med Abn | Promotion Status |
|---|---|---:|---:|---|
| `MOTIF_01` | Gap-Up Expansion & Follow-Through (#1) | `270` / `+6.81%` | `7` / `+4.95%` | `CANDIDATE` *(OOS n < 10)* |
| `MOTIF_02` | Post-Event Supply & Pullback (#2) | `1,254` / `-1.65%` | `238` / `-0.92%` | **`VALIDATED`** |
| `MOTIF_03` | Post-Event Positive Drift & Continuation (#3) | `801` / `+4.02%` | `151` / `+3.33%` | **`VALIDATED`** |
| `MOTIF_04` | Pre-Event Run-Up & Sell-the-News Fade (#4) | `996` / `-3.25%` | `155` / `-2.34%` | **`VALIDATED`** |
| `MOTIF_05` | Post-Event Supply & Pullback (#5) | `190` / `-6.86%` | `8` / `-3.94%` | `CANDIDATE` *(OOS n < 10)* |
| `MOTIF_06` | Post-Event Supply & Pullback (#6) | `282` / `-0.46%` | `4` / `-3.33%` | `CANDIDATE` *(OOS n < 10)* |

> **Governance Guarantee:** `production_weights_altered = false` persisted in `intel_model_versions`; discovered motifs are strictly research-layer evidence and never auto-modify the production 100-point scoring weights.

### 4.6 Full-Universe Unified Signal Composer (`501 / 501` Constituents Reconciled)
- `SETUP_DEVELOPING: 1` · `WATCH: 426` · `INVALIDATED: 61` · `BLOCKED: 5` · `NOT_EVALUABLE: 8` (**Total = `501 / 501`**)
- Event Coverage (`501 / 501`): `RECENT_EVENTS_ANALYZED: 413` · `HISTORICAL_EVENTS_ONLY: 86` · `NO_STOCK_EVENTS_RECORDED: 2`

---

## 5. Verification, Performance, Caching & Visual Evidence

### 5.1 Live API Cache & ETag Benchmarks (`http://127.0.0.1:8000`)

| Endpoint | Cold (`X-Cache-Bypass: 1`) | Warm (`X-Cache: HIT`) | Conditional (`If-None-Match` → `304`) | Speedup |
|---|---:|---:|---:|---:|
| `/api/nse-swing/intel/catalogues` | `62.1 ms` | **`3.1 ms`** | **`2.9 ms`** | **20x** |
| `/api/nse-swing/intel/coverage` | `81.7 ms` | **`3.3 ms`** | **`2.7 ms`** | **25x** |
| `/api/nse-swing/intel/stock/RELIANCE` | `452.1 ms` | **`2.5 ms`** | **`2.3 ms`** | **180x** |

### 5.2 Automated Regression, Build & Browser CDP Verification
- **Frontend Production Build (`tsc -b && vite build`):** **PASS** (`1,613` modules, `0` TypeScript/Vite errors, `5.75s`).
- **Backend Regression (All 11 NSE Swing & Pattern/Event Suites):** **PASS — `117 passed, 0 failed`** (`test_pattern_event_intelligence.py`, `test_nse_swing_phase1_ingestion.py`, `test_nse_swing_engine_e2e.py`, `test_nse_swing_freshness_and_caching.py`, `test_phase2_market_features.py`, `test_phase3_screening.py`, `test_phase4_research.py`, `test_phase5_trading.py`, `test_phase6_release.py`, `test_swing_intelligence_workspace_acceptance.py`, `test_dq_recovery_and_workflow_acceptance.py`).
- **Live Chrome CDP E2E (`verify_pattern_event_cdp.py`):** **PASS** (`PE_V1_ALL_CDP_CHECKS_PASSED`, `0` console errors, `0` page errors, `0` HTTP >= 400 errors; verified Screener cleanup + inline `Export CSV`, Stock Inspect Tabs 3, 6 & 7 on `HINDUNILVR`, icon-only header controls, and backdrop click-outside dismissal).
- **Captured & Visually Inspected Screenshots (Artifacts Directory):**
  - `pe_v1_screener_clean.png` — Screener without highlighted green banner, `Export CSV` inline on header.
  - `pe_v1_inspect_patterns.png` — Tab 3 (`Patterns & Timeframes`) with 72-entry policy strip + daily adjusted SVG overlay chart (`Compression / Coil` Trigger/Invalidation/Target + `E` event pins).
  - `pe_v1_inspect_event_reactions.png` — Tab 6 top: descriptive policy notice + clean 2-column Same-Stock Learned Event Signature cards.
  - `pe_v1_inspect_event_reactions_mid.png` — Tab 6 mid: Event-Aligned T−5..T+5 SVG Overlay Chart (historical curves + median + latest) + paginated Official Events table with clickable `NSE Filing` links.
  - `pe_v1_inspect_event_reactions_lower.png` — Tab 6 lower: 6 Adaptive Unsupervised Event-Response Motifs with Train vs OOS Holdout metrics.
  - `pe_v1_inspect_rules_signals.png` — Tab 7: Unified Signal Composer (Supporting Evidence, Contradictions & Conflicts, Invalidation Condition) above Complete Measured Rule Audit.
- **Paper-Only Safety Audit:** Verified programmatically in `test_pattern_event_intelligence.py` — **0** live broker order placement routes exist across the entire FastAPI router table.
