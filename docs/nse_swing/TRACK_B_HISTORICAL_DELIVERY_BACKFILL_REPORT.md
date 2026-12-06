# Track B — Historical NSE Delivery Data Trust Backfill & H09 Validation Report

**Date:** 2026-12-06  
**Scope:** Multi-year official NSE security-wise delivery backfill (`2023-11-10` → `2026-12-04`), 501-stock coverage reconciliation, 10 live raw-CSV verification checks, zero-lookahead Delivery Intelligence Features, and immutable re-evaluation of `H09_M05_DELIVERY_RATIO_20D`.  
**Verdicts (Strictly Separated):**
- **Engineering / Data Trust Verdict:** **GO (PASS)** — `761/761` NSE sessions populated (`354,304` rows), `0` missing archive sessions, `0` duplicate `(instrument_id, trade_date)` pairs, `0` invalid quantities, `10/10` live raw-CSV exact matches, `31/31` backend tests pass, `tsc -b && vite build` clean, `0` security findings, `0` Chrome console/page/HTTP errors.
- **Trading-Edge Verdict:** **NO-GO (Standalone Cash-Delivery Strategy)** — `H09_M05_DELIVERY_RATIO_20D` upgraded from `DATA_INSUFFICIENT` (29 sessions) to **`GROSS_RANKING_KILLED_BY_COSTS`** across `557` evaluated sessions (`254,462` stock-days). It is the **strongest positive gross cross-sectional ranking factor** among all 12 production methods (`5D NextOpen→Close D10−D1 = +0.3777%`, `NW t = +6.55`, `BH-FDR q < 0.0001`, `Rank IC = +0.0248`, `DSR = 83.1%`, positive gross in `4/4` purged walk-forward folds), **but** standalone unfiltered D10 net excess vs Nifty 50 after Upstox `0.3933%` round-trip statutory costs is `-0.3530%` (`-0.2196%` Close→Close). Production scoring weights remain **unchanged** and paper-only (`ZERO` live broker routes).

---

## 1. Official Source Discovery & Audit

- **Primary Official Source:** NSE India Security-Wise Bhavdata Full Archive (`https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{DDMMYYYY}.csv`).
- **Fallback Official Source:** NSE Security-Wise Deliverable Positions (`MTO_{DDMMYYYY}.DAT`, not needed because `732/732` sessions resolved cleanly from `sec_bhavdata_full`).
- **Coverage Gap Identified & Closed:**
  - Ground-truth trading sessions (`nse_swing_daily_index_bars`): **`761`** sessions (`2023-11-10` to `2026-12-04`).
  - Pre-Track-B delivery sessions: **`29`** (`2026-10-26` to `2026-12-04`, `14,355` rows).
  - Missing sessions backfilled: **`732 / 732` (`100.0%` archive retrieval, `0` missing sessions)**.
  - Stock-bar dates with `<350` delivery rows after backfill: **`0`**.
- **Strict Provenance:** All `732` newly retrieved CSV archives are logged in `nse_swing_source_files` with SHA-256 checksum, byte size, raw row count, and official URI.

---

## 2. Ingestion, Quality Gates & Reconciliation Summary

Implemented in `backend/app/quant_research/delivery_backfill.py` (`backfill_historical_nse_delivery`):

| Metric | Value |
| :--- | ---: |
| Expected NSE trading sessions (`2023-11-10..2026-12-04`) | `761` |
| Sessions retrieved from official `sec_bhavdata_full` | `761 / 761` (`732` new + `29` existing) |
| Sessions missing official archive | `0` |
| Raw NSE CSV rows scanned (backfill pass) | `1,829,360` |
| Persisted delivery rows in `nse_swing_daily_delivery` | **`354,304`** |
| Distinct universe symbols with delivery history | `497 / 501` |
| Duplicate `(instrument_id, trade_date)` pairs in DB | **`0`** |
| Invalid quantity rows (`trd<=0` or `deliv<0` or `deliv>trd`) | **`0`** |
| Constituents with `≥98.0%` bar-matched delivery coverage | **`464 / 501`** |
| Constituents with partial gaps (explained below) | `34 / 501` |
| Non-equity / REIT / zero-bar constituents | `3 / 501` |

### Verified Official NSE Symbol Renames Handled (Zero Guesswork)
Every historical ticker rename was explicitly verified before inclusion in `VERIFIED_NSE_SYMBOL_ALIASES` (removing heuristic 1-day volume matching after catching and deleting 11 single-day coincidental volume collisions):
- `ZOMATO → ETERNAL` (`351` sessions), `ICICIPRULI → ICICILIFE` (`731`), `HEG → HEGAM` (`700`), `LTIM → LTM` (`572`), `TATAMOTORS → TMPV` (`485`), `PEL → PIRAMALFIN` (`464`), `ITDCEM → CEMPRO` (`459`), `SWANENERGY → SWANCORP` (`451`), `SUVENPHAR → COHANCE` (`375`), `AMIORG → ACUTAAS` (`366`), `GMRINFRA → GMRAIRPORT` (`269`), `HBLPOWER → HBLENGINE` (`277`), `CENTURYTEX → ABREL` (`226`), `IBULHSGFIN → SAMMAANCAP` (`175`), `MCDOWELL-N → UNITDSPR` (`142`), `AEGISCHEM → AEGISLOG` (`142`), `L&TFH → LTF` (`110`), `TRIL → TARIL` (`62`), `WELSPUNIND → WELSPUNLIV` (`23`).

### Why 34 Constituents Have Honest Partial Gaps (Never Fabricated)
Raw inspection of `sec_bhavdata_full` confirmed that stocks placed in NSE's Trade-to-Trade (`BE`) surveillance segment (`SUZLON`, `CUPID`, `BBOX`, `GALLANTT`, `SCHNEIDER`, `RPOWER`, `STLTECH`, `WOCKPHARMA`, `HEGRAPHITE`, `GET&D`, etc.) have official NSE CSV values `DELIV_QTY = '-'` and `DELIV_PER = '-'`. Per Track B's non-negotiable integrity invariant (**never forward-fill missing values and never convert unavailable data to zero**), these `BE`-series dashes are left explicitly absent (`NULL` / `NOT_EVALUABLE`).

---

## 3. 501-Stock Coverage Matrix & Survivorship Disclosure

- Full machine-readable matrix exported to: `docs/nse_swing/DELIVERY_COVERAGE_MATRIX_501.json` (`501` rows with `daily_bar_sessions`, `delivery_sessions`, `missing_vs_bars`, `coverage_pct`, date spans, and flagged row counts).
- **Survivorship Bias Disclosure:** Delivery history is backfilled for the current 501-stock 10-index union (`nse_swing_index_constituents` lacks historical `effective_from`/`effective_to` dates). Stocks added to indices after November 2023 carry constituent survivorship bias until Track D point-in-time index membership is implemented.

---

## 4. 10 Independent Live Raw-CSV Verification Samples (`10/10` Exact Match)

Cross-checked live against `https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{DDMMYYYY}.csv`:

| Date | Universe Symbol | Raw NSE Symbol | Raw / DB Traded Qty | Raw / DB Deliv Qty | Raw / DB Deliv % | Archive SHA-256 (16) | Match |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- | :---: |
| `2023-11-10` | `RELIANCE` | `RELIANCE` | `3,867,477` / `3,867,477` | `2,272,363` / `2,272,363` | `58.76%` / `58.76%` | `39911bb3ce4f1333` | EXACT |
| `2024-03-15` | `TCS` | `TCS` | `3,373,143` / `3,373,143` | `2,128,963` / `2,128,963` | `63.12%` / `63.12%` | `53dcf9529760b228` | EXACT |
| `2024-06-14` | `ETERNAL` | `ZOMATO` | `29,823,712` / `29,823,712` | `18,535,476` / `18,535,476` | `62.15%` / `62.15%` | `cf0064e2f9c43c22` | EXACT |
| `2024-08-14` | `HDFCBANK` | `HDFCBANK` | `16,167,214` / `16,167,214` | `8,419,023` / `8,419,023` | `52.07%` / `52.07%` | `eefbc68dfaba5969` | EXACT |
| `2024-11-14` | `INFY` | `INFY` | `4,311,431` / `4,311,431` | `2,841,321` / `2,841,321` | `65.90%` / `65.90%` | `523a33e62862c6ad` | EXACT |
| `2025-02-14` | `ABB` | `ABB` | `296,054` / `296,054` | `101,830` / `101,830` | `34.40%` / `34.40%` | `15cb093c64188a43` | EXACT |
| `2025-05-15` | `LUPIN` | `LUPIN` | `2,268,766` / `2,268,766` | `815,005` / `815,005` | `35.92%` / `35.92%` | `a7011e0ed48a9cf1` | EXACT |
| `2025-09-15` | `HINDUNILVR` | `HINDUNILVR` | `752,745` / `752,745` | `470,609` / `470,609` | `62.52%` / `62.52%` | `85f9e25e60575b85` | EXACT |
| `2026-01-16` | `HAL` | `HAL` | `1,576,883` / `1,576,883` | `813,112` / `813,112` | `51.56%` / `51.56%` | `057224e266627e97` | EXACT |
| `2026-10-23` | `RELIANCE` | `RELIANCE` | `14,905,641` / `14,905,641` | `7,634,419` / `7,634,419` | `51.22%` / `51.22%` | `700b53eee44098ec` | EXACT |

---

## 5. Zero-Lookahead Delivery Intelligence Features & API

Implemented in `compute_delivery_intelligence_features()` (`backend/app/quant_research/delivery_backfill.py`) and exposed via cached FastAPI endpoints:
- `GET /api/nse-swing/quant-lab/delivery-coverage` (cold `66.4ms`, warm `26.9ms` HIT, ETag `304` in `4.6ms`)
- `GET /api/nse-swing/quant-lab/delivery-features/{symbol}` (cold `60.0ms`, warm `28.0ms` HIT, ETag `304` in `4.3ms`)

Strict causal features computed using ONLY prior observations `< as_of_date` (returning `status: "NOT_EVALUABLE"` whenever `as_of_date` delivery is missing):
- `current_delivery_pct`, `avg_5d_delivery_pct`, `avg_10d_delivery_pct`, `avg_20d_delivery_pct`, `own_prior_20d_median_pct`, `delivery_ratio_vs_baseline`
- `positive_price_delivery_expansion` (`ret_1d > 0` & `ratio >= 1.20x`)
- `negative_price_delivery_distribution` (`ret_1d < 0` & `ratio >= 1.20x`)
- `price_volume_delivery_divergence` (`ret_1d >= +0.5%`, `rvol >= 1.5x`, `deliv_ratio < 0.85x`)
- `persistence_above_baseline_days` (consecutive sessions ending `as_of_date` above trailing prior-20D median)

---

## 6. Immutable Experiment Comparison: `H09_M05_DELIVERY_RATIO_20D` BEFORE vs AFTER

Track A baseline Experiment v1 (`b2450991284f40cabb1d325e55a88a0f`) and all **`501` frozen `2026-12-04` forward-holdout signals** in `quant_forward_paper_log` were preserved completely untouched. Track B executed as immutable Experiment v2 (`40507416aa784efabb1625119d2f0395`):

| Experiment | Delivery Depth | Horizon & Entry Basis | Valid Dates / Stock-Days | D10−D1 Gross | NW t-stat | BH-FDR q | Rank IC | D10 Ex-Nifty Net | DSR | Pos Folds | Verdict |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :--- |
| **v1 (`b2450991`)** | 29 sess | 5D Close→Close | `23` / `11,215` | `+0.5337%` | `+2.24` | N/A | `+0.0260` | `-1.5845%` | `30.8%` | `0/4` | `DATA_INSUFFICIENT` |
| **v1 (`b2450991`)** | 29 sess | 5D NextOpen→Close | `23` / `11,215` | `+0.4995%` | `+2.03` | N/A | `+0.0251` | `-1.7812%` | `26.4%` | `0/4` | `DATA_INSUFFICIENT` |
| **v2 (`40507416`)** | **761 sess** | **1D Close→Close** | `561` / `256,414` | **`+0.1378%`** | **`+5.87`** | **`0.0000`** | `+0.0212` | `-0.3253%` | `99.99%` | `0/4` | `GROSS_RANKING_KILLED_BY_COSTS` |
| **v2 (`40507416`)** | **761 sess** | **1D NextOpen→Close** | `561` / `256,414` | **`+0.1358%`** | **`+5.80`** | **`0.0000`** | `+0.0224` | `-0.4586%` | `99.99%` | `0/4` | `GROSS_RANKING_KILLED_BY_COSTS` |
| **v2 (`40507416`)** | **761 sess** | **3D Close→Close** | `559` / `255,438` | **`+0.2936%`** | **`+6.74`** | **`0.0000`** | `+0.0234` | `-0.2551%` | `96.5%` | `0/4` | `GROSS_RANKING_KILLED_BY_COSTS` |
| **v2 (`40507416`)** | **761 sess** | **3D NextOpen→Close** | `559` / `255,438` | **`+0.2914%`** | **`+6.78`** | **`0.0000`** | `+0.0244` | `-0.3892%` | `96.9%` | `0/4` | `GROSS_RANKING_KILLED_BY_COSTS` |
| **v2 (`40507416`)** | **761 sess** | **5D Close→Close** | `557` / `254,462` | **`+0.3794%`** | **`+6.48`** | **`0.0000`** | **`+0.0241`** | `-0.2196%` | **`82.0%`** | `1/4` | `GROSS_RANKING_KILLED_BY_COSTS` |
| **v2 (`40507416`)** | **761 sess** | **5D NextOpen→Close** | `557` / `254,462` | **`+0.3777%`** | **`+6.55`** | **`0.0000`** | **`+0.0248`** | `-0.3530%` | **`83.1%`** | `0/4` | `GROSS_RANKING_KILLED_BY_COSTS` |

### Purged 4-Fold Walk-Forward Breakdown for `H09` (5D NextOpen→Close, 5-Session Purge Gap)
- **Fold 1 (`2024-08-30..2025-03-19`, 139 sess):** `D10−D1 = +0.2916%` (`NW t = +2.01`), `Ex-Nifty Net = -0.5699%`
- **Fold 2 (`2025-03-27..2025-10-10`, 134 sess):** `D10−D1 = +0.3568%` (`NW t = +3.38`), `Ex-Nifty Net = -0.1284%`
- **Fold 3 (`2025-10-20..2026-05-07`, 134 sess):** `D10−D1 = +0.4297%` (`NW t = +3.89`), `Ex-Nifty Net = -0.0490%` (`+0.1036%` C2C!)
- **Fold 4 (`2026-05-15..2026-11-27`, 135 sess):** `D10−D1 = +0.5122%` (`NW t = +5.81`), `Ex-Nifty Net = -0.5419%`

**Scientific Conclusion:** Delivery buying ratio (`M05`) is a genuinely persistent, statistically overwhelming cross-sectional ranking factor (`t = +6.55`, `q < 0.0001`, positive gross across all 4 folds, near-monotonic D1→D10 ramp), AND backfilling it modestly improved composite `H01` Rank IC (`-0.0149 → -0.0123`). However, as a standalone 5-session cash-equity signal, India's `0.3933%` round-trip statutory cost exceeds D10's standalone gross excess vs Nifty 50.

---

## 7. UI, Tests & Rollback Instructions

- **UI Upgrade:** Added Section **`6. Delivery Trust & H09/H16`** inside `Backtest Lab → Quant Research Lab` (`frontend/src/components/nse_swing/QuantResearchLabPanel.tsx`) and upgraded the top governance Delivery Depth badge to emerald (`761 sessions`). Verified live in Chrome CDP with `0` console, page, or HTTP errors.
- **Verification:** `backend/tests/test_track_b_delivery_backfill.py` + `test_quant_research_lab.py` + `test_phase6_release.py` (`31/31` passed), `npm run build` (`0` errors), `security_and_scope_scan.py` (`0` findings).
- **Schema:** No destructive schema change required for Track B (`nse_swing_daily_delivery` and `nse_swing_source_files` already supported multi-year provenance; Migration `v17` belongs cleanly to Track C).
- **Rollback:** To revert to Track A baseline (`f63b83e`) or v3.1 baseline (`94fed9d` / tag `v3.1.0-verified-baseline`), run `git checkout f63b83e` (or `git revert <track_bc_commit>`). Historical delivery rows and Experiment v2/v3 rows are purely additive and never overwrite v1 (`b2450991284f40cabb1d325e55a88a0f`) or the 501 frozen `2026-12-04` forward paper signals.
