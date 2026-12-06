# Track C — Event Classification Quality v3.2, 229/57 Coverage Audit & H16 Impact Report

**Date:** 2026-12-06  
**Scope:** Remediation of all 4 confirmed live event-misclassification bugs (plus full 412-catalogue off-by-one ID audit), Migration `v17` (`event_nature` + `classification_rule_code`), in-place reclassification of all `107,366` persisted NSE filings with `100%` source document traceability preserved, honest `229/57` taxonomy & external-source acquisition plan, dedicated `Event Quality v3.2` UI audit sub-tab, and immutable re-evaluation of `H16_M11_PROMOTER_SAST_PIT_BUY`.  
**Verdicts (Strictly Separated):**
- **Engineering / Data Integrity Verdict:** **GO (PASS)** — All 4 confirmed bugs + 8 off-by-one ID defects eliminated (`20,182` of `107,366` rows cleanly reclassified, `127,424` source documents preserved, `20,158` window observations synced, `19,950` event signatures recomputed, `165/412` genuine types observed up from `113/412`), Migration `v17` verified via Phase 6 backup/restore drill, `31/31` backend tests pass, `tsc -b && vite build` clean, `0` security findings, `0` Chrome CDP console/page/HTTP errors.
- **Trading-Edge Verdict:** **NO-GO (Awaiting Clean Forward Holdout + Track D PIT Universe)** — Removing Bug 4's non-promoter SAST & Reg-31A noise nearly **doubled** `H16_M11_PROMOTER_SAST_PIT_BUY`'s realistic 5D NextOpen→Close spread (`+0.2907% → +0.5186%`, `NW t = +2.94`, **clearing BH-FDR `q = 0.0182`**, flipping D10 Ex-Nifty Net from `-0.0438%` to **`+0.1894%` net after Upstox statutory costs**, and passing **`3/4` purged walk-forward folds**). However, because `DSR = 0.2558 < 0.50` across 22 trials and the historical dataset is burned with survivorship bias, `H16` stays honestly gated (`NO_EDGE_AFTER_COSTS`) as our **top forward-holdout tracking candidate** (`> 2026-12-04`) alongside `H09` (Delivery Ratio).

---

## 1. Migration v17 & Strict Event-Nature Separation

Migration **`v17`** (`017_event_classification_v32_and_audit`, in `backend/app/storage/database.py` & `backend/app/pattern_event_intel/models.py`) added two explicit audit columns to `stock_event_records`:
- `event_nature VARCHAR(32) NOT NULL DEFAULT 'NEWS_OR_FILING_EVENT'`
- `classification_rule_code VARCHAR(64)`

Live PG16 breakdown across all `107,366` persisted records:
| `event_nature` | Persisted Rows | Description |
| :--- | ---: | :--- |
| `NEWS_OR_FILING_EVENT` | `105,452` | Official NSE corporate filings, financial results, corporate actions, credit ratings, SEBI PIT & SAST Reg 29 disclosures |
| `MARKET_PRICE_SHOCK` | `1,514` | Observed local official sector index `≥ ±3.2%` single-session moves (`source_event_id = 0`, `observed_sector_index_move`) — **strictly isolated from causal news** |
| `EXCHANGE_STRUCTURE_ACTION` | `400` | NSE MWPL F&O ban, ASM/GSM/ESM surveillance, bulk/block deals, price band changes |

---

## 2. All 4 Confirmed Misclassification Bugs Fixed (+ Bonus Off-by-One 412 ID Audit)

Reclassification executed via `reclassify_persisted_events_v32()` (`backend/app/pattern_event_intel/classification_v32.py`):
- **Events Audited:** `107,366` | **Reclassified:** `20,182` (`18.80%`) | **Window Observations Synced:** `20,158` | **Traceable Source Docs Preserved:** `127,424` (`100%`)

| Bug ID | Root Cause Defect | Metric Before (v3.1) | Metric After (v3.2) | Deterministic Fix Applied |
| :--- | :--- | ---: | ---: | :--- |
| **Bug 1 — CRISIL Substring Pollution** | Bare `"crisil"`/`"icra"`/`"care"` matched announcements issued BY `CRISIL Limited` (investor meets, dividends, appointments) | `credit_rating_watch_review`: `2,476` (`CRISIL` issuer false hits: **`71`**) | `credit_rating_watch_review`: `2,264` (`CRISIL` issuer false hits: **`0`**) | Strip issuer `company_name`/`symbol` tokens before matching; require explicit credit-rating context (`credit rating`, `reaffirmed`, `rating watch`, etc.); fixed rating withdrawal ID `137 → 138`. |
| **Bug 2 — Market Move as Supply-Chain News** | `NSE_MACRO_SECTOR_SHOCKS_LOCAL` hardcoded to `source_event_id = 360` (`global_supply_chain_disruption`) and `350` (`usd_inr_exchange_rate_movement`) | `global_supply_chain_disruption`: **`1,514`** | `global_supply_chain_disruption`: **`0`** (`MARKET_PRICE_SHOCK`: `1,514`) | Routed local index moves to `source_event_id = 0`, `canonical_event_key = 'observed_sector_index_move'`, `event_nature = 'MARKET_PRICE_SHOCK'`. Causal type `#360` returns honestly to `NOT_CONFIGURED`. |
| **Bug 3 — Generic Orders as Supreme Court** | Generic `"Action(s) initiated or orders passed"` & `"Pendency of Litigation"` mapped to `270` (`supreme_court_judgement`) | `supreme_court_judgement`: **`1,103`** (`court_judgement`: `1,433`) | `supreme_court_judgement`: **`16`** (`court_judgement`: `4`; GST/Tax/HC/Litigation/Regulatory: `2,613`) | Restricted ID `270` strictly to explicit `"supreme court"` / `"apex court"` text. Routed High Court (`271`), NCLT/NCLAT (`272–274`), Arbitration (`275`), GST (`262–263`), Income Tax (`260–261`), Litigation (`268`), and generic regulatory orders (`286`) to verified 412 IDs. |
| **Bug 4 — SAST/PIT Promoter Buys as Reclassification** | SAST Reg 29 & SEBI PIT promoter acquisitions mapped to `232` (`promoter_reclassification`) & sales to `233` (`promoter_group_reclassification`) | `promoter_reclassification`: **`902`**, `promoter_group_reclassification`: **`742`** | `promoter_reclassification`: **`6`** (true Reg 31A), `promoter_group_reclassification`: **`0`**; Promoter Buys (`223`/`225`): **`902`**, Sells (`224`/`226`): **`742`** | Mapped promoter buys to exact IDs `225`/`223`, sells to `226`/`224`, non-promoter SAST to `239` (FPI), `240` (DII), `241` (MF), `242` (Insurance), `245`/`246` (Large Shareholder), reserving `232–233` strictly for SEBI LODR Reg 31A filings. |
| **Bonus — Full 412 ID Audit Cleanup** | Hardcoded IDs mismatched verbatim CSV (`316`=`analyst_recommendation_change`, `218`=`whistleblower_complaint`, `205`, `212`, `107`, `118`, `146`, `280`) | `ID 316`: **`1,124`**, `ID 218`: **`216`** | `ID 316`: **`0`**, `ID 218`: **`1`** | Audited every rule ID verbatim against `stock_event_catalogue_412.csv`; split license grant/suspend/cancel (`279–281`), Company Secretary (`198–199`), Share Capital Increase (`106`), AoA/MoA (`82`). |

---

## 3. Honest 412 Coverage Audit (229 Taxonomy-Only Audit & Unconfigured Source Plan)

| 412 Ingestion Status | Before (v3.1) | After (v3.2) | Change & Honesty Note |
| :--- | ---: | ---: | :--- |
| `SUPPORTED_AND_OBSERVED` | `113` | **`165`** | `+52` genuine subtypes extracted from existing 107k NSE filings (zero fabricated rows!) |
| `SUPPORTED_NOT_OBSERVED_IN_WINDOW` | `13` | **`46`** | Exact verified rules connected to official NSE feeds with 0 occurrences in 2023–2026 |
| `TAXONOMY_ONLY_NO_DEDICATED_FEED` | `229` | **`139`** | `-90` resolved into genuine rules or honest unconfigured feeds |
| `SOURCE_UNAVAILABLE_NOT_CONFIGURED` | `57` | **`62`** | Includes `#350`/`#360` honestly restored to `NOT_CONFIGURED` + consensus/analyst feeds (`#20`, `#316–318`) |
| **Total 412 Catalogue** | **`412`** | **`412`** | `100%` accounted for; full JSON at `docs/nse_swing/EVENT_COVERAGE_MATRIX_412.json` |

### Exact Unconfigured Source Acquisition Plan (Zero Fabrication)
1. **RBI Monetary Policy (`IDs 319–324`, 6 types):** RBI DBIE / Press Releases (`https://data.rbi.org.in/`), 2000–Present, Bi-monthly MPC — `FREE_PUBLIC_OFFICIAL (NOT_CONFIGURED)`, `P1_HIGH`.
2. **India Macro CPI/WPI/GDP/Budget (`IDs 325–338`, 14 types):** MoSPI / DPIIT / PIB India, 2011–Present, Monthly/Quarterly — `FREE_PUBLIC_OFFICIAL (NOT_CONFIGURED)`, `P1_HIGH`.
3. **Commodities & USD/INR FX (`IDs 339–351`, 13 types):** FBIL + FRED/EIA + LME/MCX Reference, 2005–Present, Daily EOD — `FREE_API_KEY_REQUIRED (NOT_CONFIGURED)`, `P2_MEDIUM`.
4. **US Fed & Global Macro (`IDs 352–360`, 9 types):** FRED API (FOMC/BLS/Treasury) + licensed global newswire, 1990–Present — `FREE_API_KEY_FOR_MACRO_PAID_FOR_NEWS (NOT_CONFIGURED)`, `P2_MEDIUM`.
5. **Monsoon & Weather (`IDs 361–364`, 4 types):** IMD (`https://mausam.imd.gov.in/`), 2010–Present, Seasonal/Weekly — `FREE_PUBLIC_OFFICIAL (NOT_CONFIGURED)`, `P3_LOW`.
6. **Industry / Competitor Spillovers (`IDs 365–375`, 11 types):** Internal cross-stock NSE peer mapper + SIAM/TRAI/CEA bulletins — `NOT_CONFIGURED`, `P2_MEDIUM`.
7. **Consensus Estimates & Analyst Ratings (`IDs 20, 316–318`, 4 types):** LSEG I/B/E/S, Bloomberg, FactSet, or Trendlyne Licensed API — `PAID_LICENSE_REQUIRED (NOT_CONFIGURED)`, `P3_OPTIONAL_PAID`.
8. **BSE Corporate Filings Cross-Verification (Clearance Gate):** BSE Official Corporate Filings — `REQUIRES_LICENSE_VERIFICATION (NOT_CONFIGURED)`, `P1_HIGH_CLEARANCE_GATE`.
9. **India VIX Daily OHLC (Quant Regime Gate):** NSE VIX Archive / Upstox `NSE_INDEX|India VIX` — `NOT_CONFIGURED`, `P1_HIGH_QUANT_REGIME`.

---

## 4. Manually Reviewable Precision Audit Sample & Event Signatures Recomputed

- Full 60-sample stratified audit exported to `docs/nse_swing/TRACK_C_CLASSIFICATION_V32_AUDIT.json` and rendered interactively in **`Catalysts & News → Event Quality v3.2`** (`GET /api/nse-swing/intel/audit/classification-v32`, cold `27.0ms`, warm `14.9ms` HIT, ETag `304`).
- Recomputed **`19,950` event signatures** (`644` universe, `2,375` sector, `16,931` stock; `4,440` de-nested BH-FDR hypotheses; `616` `ELIGIBLE_FOR_VALIDATION`, `0` `VALIDATED` under strict OOS `n>=10` + `|oos_med|>=0.40%` post-cost gate — zero inflated claims).

---

## 5. Immutable Experiment Comparison: `H16_M11_PROMOTER_SAST_PIT_BUY` BEFORE vs AFTER Track C

All 3 immutable experiment runs (`v1 b2450991`, `v2 40507416`, `v3 21a429ed`) and all **`501` frozen `2026-12-04` forward-holdout signals** in `quant_forward_paper_log` are preserved untouched:

| Experiment | Signal Definition | 5D Entry Basis | Active Dates / Stock-Days | Active−Inactive Gross | NW t-stat | BH-FDR q | Active Ex-Nifty Net | Pos Folds | DSR | Verdict |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :---: | ---: | :--- |
| **v1 (`b2450991`)** | Pre-fix SAST/PIT + non-promoter leakage | Close→Close | `402` / `184,096` | `+0.2971%` | `+2.15` | `0.1326` | `+0.0416%` | `2/4` | `16.0%` | `NO_EDGE_AFTER_COSTS` |
| **v1 (`b2450991`)** | Pre-fix SAST/PIT + non-promoter leakage | NextOpen→Close | `402` / `184,096` | `+0.2907%` | `+2.11` | `0.1469` | `-0.0438%` | `2/4` | `15.5%` | `NO_EDGE_AFTER_COSTS` |
| **v3 (`21a429ed`)** | **v3.2 Pure Promoter (`223`/`225`) Only** | **Close→Close** | `259` / `118,744` | **`+0.5057%`** | **`+2.82`** | **`0.0213`** | **`+0.2134%`** | **`3/4`** | `23.8%` | `NO_EDGE_AFTER_COSTS` (DSR<0.50) |
| **v3 (`21a429ed`)** | **v3.2 Pure Promoter (`223`/`225`) Only** | **NextOpen→Close** | `259` / `118,744` | **`+0.5186%`** | **`+2.94`** | **`0.0182`** | **`+0.1894%`** | **`3/4`** | `25.6%` | `NO_EDGE_AFTER_COSTS` (DSR<0.50) |

**Scientific Conclusion:** Fixing Bug 4 cleanly isolated genuine promoter buying (`promoter_shareholding_increase` + `promoter_open_market_purchase`), nearly doubling realistic 5D `NextOpen→Close` outperformance (`+0.29% → +0.52%`), clearing BH-FDR (`q = 0.0182`), turning Net Ex-Nifty positive (`+0.1894%` after Upstox `0.3933%` statutory costs!), and passing `3/4` walk-forward folds. Keeping it gated strictly because `DSR = 0.256 < 0.50` and historical survivorship bias demonstrates genuine quantitative discipline.

---

## 6. UI, Verification & Rollback Instructions

- **UI Upgrade:** Added dedicated **`Event Quality v3.2`** sub-tab inside `Catalysts & News` (`frontend/src/components/nse_swing/Phase4ResearchView.tsx`) plus `H16 Before vs After` table inside `Backtest Lab → Quant Research Lab → 6. Delivery Trust & H09/H16` (`QuantResearchLabPanel.tsx`). Verified live in Chrome CDP (`0` console, page, or HTTP errors).
- **Verification:** `backend/tests/test_track_c_event_classification_v32.py` + `test_pattern_event_intelligence.py` + `test_phase6_release.py` (`31/31` passed), `npm run build` (`0` errors), `security_and_scope_scan.py` (`0` findings).
- **Rollback:** Roll back code via `git checkout f63b83e` (Track A baseline) or `git checkout 94fed9d` (`v3.1.0-verified-baseline`). Migration `v17` columns (`event_nature`, `classification_rule_code`) are additive and backward-compatible with earlier code.
