# NSE Swing Engine v3.1 — Release Integrity Audit & 13-Group Event Expansion Report

**Audit Date:** 2026-12-06  
**Target Scan Session:** `2026-12-04` (`scan_id: 668e86664bf94ed2b434724f8749a6c7`)  
**Database:** Live PostgreSQL 16 (`127.0.0.1:5434/marketlab`, Schema Migration **`v15`**)  
**Universe:** `501 / 501` unique NSE constituents across all 10 indices  

---

## Executive Dual Release Verdict

| Release Gate | Verdict | Rationale |
|---|---|---|
| **1. Engineering & Platform Release** | **GO (PASS)** | All 8 audit findings fixed and verified on live PG16; Schema `v15` applied cleanly (`healthy: True`, `0` column mismatches); exact mathematical event reconciliation (`653,017` raw rows → `127,424` source docs → `107,366` canonical events across all **13/13** event groups); `72/72` chart pattern detectors implemented & unit-tested (`0` unimplemented); **`117 / 117`** backend tests pass across all 11 suites; frontend production build passes (`0` errors); live Chrome CDP verification passes (`0` console/page/HTTP errors); `0` live broker order routes. |
| **2. Research-Signal / Automated Entry Promotion Release** | **NO-GO / RESEARCH-ONLY HOLD** | **Honest scientific result after eliminating all statistical & accounting biases:** once cash-dividend TSR adjustment, split/bonus dividend scaling, Nifty/Sector UUID benchmark joins, conservative date-only T0 timing, de-nested BH-FDR (`4,442` leaf hypotheses), strict `oos_n >= 10` & `>= 0.40%` post-cost holdout materiality (`>= 2026-06-01`), and zero-leakage T0-only motif features were enforced, **0 event signatures** and **0 adaptive motifs** passed promotion to `VALIDATED`. Only **5 bearish chart patterns** passed baseline-relative 5D excess validation (all showing contrarian bounce warnings, not long entry edge). Pattern & Event Intelligence therefore remains strictly a **research, risk-context, and monitoring layer** and **NEVER promotes or triggers entries** without all 7 hard technical, delivery, liquidity, and corporate-clearance gates. |

---

## 1. Severity-Classified Audit Findings Register (Before vs. After)

| ID | Severity | Finding | Root Cause in v3.0.0 | Verified Fix in v3.1 | Before → After Proof |
|---|---|---|---|---|---|
| **AUD-01** | **CRITICAL** | **Cash-dividend ex-date drops misclassified as economic losses** | Upstox `adjusted_close` back-adjusts splits, bonuses, and SPOS demergers, **not** cash dividends. Ex-dividend price drops (e.g., `ABB` `2026-08-07` ₹90 special dividend, `ASTERDM` `2024-04-23` ₹118 special dividend) were scored as negative T0/T+5 returns, producing **6 bogus `VALIDATED` negative dividend signatures**. | Implemented `extract_cash_dividend_per_share` (with `"consists of"` component-breakdown guard), split/bonus multiplier scaling (`_extract_split_bonus_multiplier`), local `AdjC/C` SPOS ratio scaling, vendor-already-adjusted extraordinary dividend guard (`>=2.5%`), and Total Shareholder Return (`TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE`). | `ABB` `2026-08-07` ₹90: gap `-1.0%` → **`+0.16%`** TSR, T0..T+5 abn **`+1.17%`**; `ASTERDM` ₹118: gap `-22.7%` → **`+0.32%`** TSR; `final_dividend` (`n=3,844`): med abn **`-0.11%`**, OOS **`+0.06%`**, `q=1.0`. **All 6 bogus dividend validations eliminated (`6 → 0`).** |
| **AUD-02** | **CRITICAL** | **Look-ahead feature leakage in adaptive motif clustering** | `discover_adaptive_event_motifs` clustered on `[pre_run_t5_t1, day0_gap, day0_abn, day0_rvol, t1_t3_return_pct]` while evaluating `t0_t5_abn_nifty_pct` (`T+1..T+3` was literally inside the target `T0..T+5`, making 3 motifs tautologically significant). | Restricted clustering strictly to **T0-close causal features** (`pre_run_t5_t1_pct`, `day0_gap_pct`, `day0_intraday_pct`, `day0_abn_nifty_pct`, `day0_rel_vol_20d`) predicting strictly **disjoint future `t1_t5_abn_nifty_pct`**. | Validated motifs dropped from **`3` (leaked)** → **`0` `VALIDATED`** (`6` honest `CANDIDATE` states across `train=17,014`, `oos=3,677`). |
| **AUD-03** | **CRITICAL** | **Nifty / Sector index UUID join mismatch zeroed benchmark returns** | `NseSwingDailyIndexBar.index_id` stores UUID FK to `NseSwingIndexDefinition.id`, not the code string `'NIFTY_50'`. Index queries silently fell back to `0.0%`, forcing all regimes to `SIDEWAYS_MIXED` and blocking Group 12 sector shock generation. | Mapped `NseSwingIndexDefinition.id -> code` in both `event_engine.py` and `learning_engine.py`, then recomputed all `107,126` event studies and `1,514` Group 12 official sector-index shock events. | Regimes restored across all `107,126` studies: `UPTREND` (`31,767`), `SIDEWAYS_MIXED` (`49,420`), `RISK_OFF` (`25,939`), `UNKNOWN` (`130`); Group 12 populated (`1,514` events). |
| **AUD-04** | **HIGH** | **Date-only announcements risked T0 pre-publication look-ahead** | Announcements lacking an IST publication timestamp were anchored to `announcement_date` (`D`), potentially using session `D`'s open/close before the filing became public. | Updated `align_event_to_t0` to anchor date-only announcements conservatively to the **next NSE trading session** (`DATE_ONLY_CONSERVATIVE_NEXT_SESSION`, `timing_precision='DATE_ONLY_CONSERVATIVE'`), while keeping exact IST timestamps and scheduled ex-dates/board meetings exact. | All 6 T0 alignment scenarios verified in unit test `test_t0_alignment_all_six_scenarios_zero_lookahead`. |
| **AUD-05** | **HIGH** | **Nested parent-pool BH-FDR inflation, `oos_n = 9`, and sub-cost materiality** | Parent pools (`all_dividends`, `all_quarterly_financial_results`) were tested inside the same BH-FDR family as their child event keys; `VALIDATED` allowed `oos_n = 9` and tiny sub-cost OOS medians (e.g., `-0.18%`). | Added `fdr_eligible` column (`False` on parent pools), enforced `MIN_VALIDATED_OOS_N = 10`, and enforced `MIN_COST_MATERIALITY_PCT = 0.40%` post-cost OOS median effect on top of `clean_n >= 20`, `q <= 0.10`, and same train/OOS sign. | `4,442` de-nested leaf hypotheses tested cleanly; **0** sub-cost or under-powered signals promoted. |
| **AUD-06** | **HIGH** | **Unadjusted non-SPOS demerger & rights ex-date entitlement drops** | Rights issues (`NATCOPHARM`, `UPL`, `ADANIENT`, `SOBHA`, `TATACONSUM`, `SAMMAANCAP`) and unadjusted demergers (`STLTECH` `-29.73%`, `HINDUNILVR`) lacked SPOS adjustment factors, creating false mechanical losses. | Tagged non-SPOS demerger/rights ex-dates and unparseable dividends as `ENTITLEMENT_UNADJUSTED_EXCLUDED` and excluded them from statistical validation. | `16` unadjusted entitlement events cleanly quarantined (`ENTITLEMENT_UNADJUSTED_EXCLUDED`). |
| **AUD-07** | **HIGH** | **Quarterly result key mismatch blocked NSE XBRL proxy earnings enrichment** | `_QUARTERLY_RESULT_KEYS` checked `q1_financial_results` instead of exact CSV canonical keys (`quarterly_results_q1..q3`, `annual_results_q4_fy`, `unaudited_financial_results`), yielding `0` proxy enrichments on first pass. | Corrected canonical key set across `event_engine.py`, `learning_engine.py`, and `api.py`; queried NSE `results-comparision` across `495` stocks (`426` succeeded). | Enriched **`4,956`** official financial results across `426` stocks (`PROXY_POSITIVE_GROWTH: 1,423`, `PROXY_INLINE: 1,284`, `PROXY_NEGATIVE_CONTRACTION: 1,182`, `INSUFFICIENT_FINANCIALS: 1,067`) while keeping broker consensus honestly `SURPRISE_NOT_EVALUABLE`. |
| **AUD-08** | **MEDIUM** | **Split/bonus dividend over-scaling & `"consists of"` component double-counting** | (a) REIT/InvIT strings `"Distribution - Rs 1.55 Consists Of Rs 1.22 As Dividend"` summed to `2.77`; (b) Pre-split rupee dividends on stocks with subsequent splits/bonuses (`ANGELONE` 10:1, `HEGAM` 5:1, `HDFCBANK` 1:1, `BPCL` 1:1) or local SPOS ratios (`VEDL` `0.3742`) were unscaled against back-adjusted prices (`71` rows over-added). | Split regex before `"consists of"/"comprising"`; scaled declared dividends by `local_adj_ratio / subsequent_split_bonus_multiplier` (supporting both `Rs` and `Re 1`); added vendor-already-adjusted extraordinary dividend guard (`11` events). | `ANGELONE` yield `8.66% → 0.87%`; `HEGAM` `14.35% → 1.03%`; `VEDL 2024-09-10` gap `+7.17% → -0.10%`; `BPCL 2023-12-12` gap `+9.67% → +0.22%`; `HDFCBANK` yield `2.18% → 1.09%`. |

---

## 2. Exact Mathematical Source-to-Canonical Event Reconciliation

Persisted in `intel_backfill_reconciliations` and exposed via `GET /api/nse-swing/intel/audit/reconciliation`:

| Official Source Feed | Raw Rows Received | Out-of-Universe Skipped | Admin Noise Filtered | Rejected Invalid | Valid In-Universe Rows | Duplicate Docs Suppressed | Source Docs Persisted | Merged into Existing Canonical | Canonical Events Created | Conflicting Source Dates Flagged | Feed Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `NSE_ANNOUNCEMENTS_ARCHIVE` (2024–2026) | 534,503 | 363,984 | 57,031 | 0 | 113,488 | 0 | 113,488 | 16,719 | 96,769 | 2,426 | `COMPLETE` |
| `NSE_CREDIT_RATINGS_OFFICIAL` | 40,945 | 39,961 | 0 | 0 | 984 | 908 | 76 | 959 | 25 | 324 | `COMPLETE` |
| `NSE_INSIDER_PIT_OFFICIAL` (SEBI PIT) | 35,328 | 21,052 | 11,793 | 0 | 2,483 | 960 | 1,523 | 972 | 1,511 | 46 | `COMPLETE` |
| `NSE_FINANCIAL_RESULTS_OFFICIAL` | 18,373 | 14,081 | 0 | 0 | 4,292 | 0 | 4,292 | 2,032 | 2,260 | 7 | `COMPLETE` |
| `NSE_SAST_REG29_OFFICIAL` (SEBI SAST) | 13,910 | 10,927 | 0 | 0 | 2,983 | 0 | 2,983 | 936 | 2,047 | 167 | `COMPLETE` |
| `NSE_CORPORATE_ACTIONS_OFFICIAL` (Hist + Fwd) | 6,802 | 4,728 | 0 | 0 | 2,074 | 0 | 2,074 | 1 | 2,073 | 0 | `COMPLETE` |
| `NSE_MACRO_SECTOR_SHOCKS_LOCAL` (Official Indices) | 1,514 | 0 | 0 | 0 | 1,514 | 0 | 1,514 | 0 | 1,514 | 0 | `COMPLETE` |
| `NSE_ANNOUNCEMENTS` (Local Phase 4 Store) | 1,370 | 0 | 113 | 0 | 1,257 | 0 | 1,257 | 131 | 1,126 | 29 | `COMPLETE` |
| `NSE_BULK_BLOCK_DEALS` | 178 | 0 | 0 | 0 | 178 | 0 | 178 | 166 | 12 | 0 | `COMPLETE` |
| `NSE_BOARD_MEETINGS_FORWARD` (+ Event Cal) | 70 | 53 | 0 | 0 | 17 | 2 | 15 | 12 | 5 | 5 | `COMPLETE` |
| `NSE_SURVEILLANCE_LOCAL` (ASM/GSM/ESM/Bands) | 16 | 0 | 0 | 0 | 16 | 0 | 16 | 0 | 16 | 0 | `COMPLETE` |
| `NSE_MWPL_BAN_LIST` | 8 | 0 | 0 | 0 | 8 | 0 | 8 | 0 | 8 | 0 | `COMPLETE` |
| `NSE_RESULTS_FINANCIALS_PROXY` (`results-comparision`) | *(enrichment)* | — | — | — | *(4,956 enriched)* | — | — | — | — | — | `PARTIAL` (`426/495` syms) |
| `BSE_CORPORATE_FILINGS` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | `NOT_CONFIGURED` |
| `CONSENSUS_ESTIMATES` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | `NOT_CONFIGURED` |
| **TOTAL (Exact Mathematical Balance)** | **653,017** | **454,786** | **68,937** | **0** | **129,294** | **1,870** | **127,424** | **21,928** | **107,366** | **3,004** | **12 Active / 3 Unconfigured** |

**Exact Reconciliation Equations (Zero Unexplained Drift):**
- `653,017` raw − `454,786` out-of-universe − `68,937` admin noise − `0` invalid = **`129,294`** valid in-universe rows.
- `129,294` valid − `1,870` duplicate source docs suppressed = **`127,424`** persisted `stock_event_source_documents`.
- `129,294` valid − `21,928` cross-source/revision merges = **`107,366`** persisted `stock_event_records` (**`107,285`** historical `<= 2026-12-04` + **`81`** forward scheduled `> 2026-12-04`), covering **`501 / 501`** stocks across **`13 / 13`** event groups.

---

## 3. Complete 412-Event Coverage Audit (Honest Distinction)

Full 412-row audit matrix exported to [EVENT_COVERAGE_MATRIX_412.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/EVENT_COVERAGE_MATRIX_412.json) and served live at `GET /api/nse-swing/intel/audit/event-matrix-412`.

### Coverage Classification Summary (`412` Total Catalogue Entries)
| Honest Ingestion Status | Event Types | Share | Meaning |
|---|---:|---:|---|
| `SUPPORTED_AND_OBSERVED` | **113** | 27.4% | Active official NSE ingestion + real observed events persisted (up from `53` in v3.0.0) |
| `SUPPORTED_NOT_OBSERVED_IN_WINDOW` | **13** | 3.2% | Active classifier & feed wired, `0` occurrences in window (`results_restatement`, `revenue_guidance_revision`, `profit_warning`, `auditor_qualification`, `share_consolidation`, `spin_off`, `acquisition_deal_cancellation`, `default_rating`, `ceo_resignation`, `sebi_investigation`, `sebi_penalty`, `license_suspension`, `usd_inr_exchange_rate_movement`) |
| `SOURCE_UNAVAILABLE_NOT_CONFIGURED` | **57** | 13.8% | Requires external macro/policy/consensus/BSE feed not currently configured (RBI/CPI/WPI/CCI/broker consensus/BSE) |
| `TAXONOMY_ONLY_NO_DEDICATED_FEED` | **229** | 55.6% | Preserved in 412-entry taxonomy with no dedicated structured exchange feed; never claimed as researched |
| **TOTAL** | **412** | **100.0%** | **Zero fabricated coverage; UI displays `Observed: 113 / 412 event types`** |

### All 13 Event Groups Coverage Breakdown (13 / 13 Populated)
| # | Event Group | Catalogue Types | Observed Types | Persisted Events | Complete T0..T+5 Studies |
|---|---|---:|---:|---:|---:|
| 1 | Financial results and earnings events | 22 | 8 | 13,167 | 13,134 |
| 2 | Corporate actions | 24 | 12 | 11,535 | 11,455 |
| 3 | Mergers, acquisitions and restructuring | 24 | 9 | 7,276 | 7,224 |
| 4 | Dividend, shareholder entitlement and meeting events | 18 | 6 | 7,531 | 7,498 |
| 5 | Fundraising and capital-raising events | 22 | 6 | 1,973 | 1,948 |
| 6 | Debt, loans and credit-related events | 28 | 8 | 2,992 | 2,950 |
| 7 | Business operations and commercial developments | 52 | 14 | 3,710 | 3,656 |
| 8 | Management and corporate governance events | 32 | 11 | 9,619 | 9,539 |
| 9 | Promoter, insider and institutional ownership events | 30 | 11 | 3,703 | 3,666 |
| 10 | Legal, regulatory and government events | 42 | 8 | 2,765 | 2,739 |
| 11 | Investor relations and information events | 24 | 10 | 41,088 | 40,584 |
| 12 | Industry, sector and macroeconomic events | 57 | 1 | 1,514 | 1,482 |
| 13 | Stock exchange and market-structure events | 37 | 9 | 493 | 453 |
| **ALL** | **13 / 13 Event Groups** | **412** | **113** | **107,366** | **106,328** |

---

## 4. Event-Study T0 Timing Audit (All 6 Scenarios)

Every persisted event records both `event_anchor_type` and `timing_precision` (zero pre-public look-ahead):

| Scenario | Alignment Rule | `timing_precision` | Verified Behavior |
|---|---|---|---|
| 1. Pre-market (`< 09:15 IST` on trading day) | `BEFORE_MARKET_OPEN_SAME_SESSION` | `EXACT_IST_TIMESTAMP` | Anchored to same trading session `D` |
| 2. Intraday (`09:15–15:30 IST` on trading day) | `DURING_MARKET_SAME_SESSION` | `EXACT_IST_TIMESTAMP` | Anchored to same trading session `D` |
| 3. Post-market (`> 15:30 IST` on trading day) | `AFTER_MARKET_CLOSE_NEXT_SESSION` | `EXACT_IST_TIMESTAMP` | Anchored to next NSE trading session (`D+1` trading day) |
| 4. Weekend / NSE Holiday | `NON_TRADING_DAY_NEXT_SESSION` | `EXACT_IST_TIMESTAMP` | Anchored to next NSE trading session |
| 5. Date-only announcement (no IST time) | `DATE_ONLY_CONSERVATIVE_NEXT_SESSION` | `DATE_ONLY_CONSERVATIVE` | **Conservative next NSE trading session** (never uses same-day open/close) |
| 6. Scheduled Ex-Date / Board Meeting | `EX_DATE_SESSION` / `BOARD_MEETING_SCHEDULED_SESSION` | `SCHEDULED_EX_DATE` / `BOARD_MEETING_SCHEDULED` | Exact scheduled exchange session |

**Live PG16 Timing Distribution (`107,366` Events):** `EXACT_IST_TIMESTAMP: 103,663`, `SCHEDULED_EX_DATE: 2,108`, `MACRO_SESSION_DATE: 1,514`, `FORWARD_UPCOMING: 81`.  
**Live PG16 Anchor Distribution:** `ANNOUNCEMENT: 103,738`, `EX_DATE: 2,073`, `MACRO_SESSION: 1,514`, `EXCHANGE_EFFECTIVE: 36`, `BOARD_MEETING_SCHEDULED: 5`.

---

## 5. Corporate-Action Total-Return (TSR) Audit

### Live PG16 Return-Basis Distribution (`107,256` Observations)
| Return Basis | Count | Handling |
|---|---:|---|
| `SPLIT_BONUS_ADJUSTED_PRICE` | 105,411 | Upstox back-adjusted splits/bonuses + local verified SPOS demergers |
| `TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE` | 1,818 | Ex-date cash dividend scaled by `local_adj_ratio / subsequent_split_bonus_mult` added back into TSR numerator |
| `VENDOR_EXTRAORDINARY_DIVIDEND_ALREADY_ADJUSTED` | 11 | Large (`>=2.5%`) dividends already back-adjusted in vendor bars (e.g., `BPCL 2023-12-12`, `VEDL 2023-12-27`) — zero double-counting |
| `ENTITLEMENT_UNADJUSTED_EXCLUDED` | 16 | Unadjusted rights issues (`NATCOPHARM`, `UPL`, `ADANIENT`, `SOBHA`, `TATACONSUM`, `SAMMAANCAP`) & non-SPOS demergers (`STLTECH` `-29.73%`, `HINDUNILVR`) — excluded from statistical validation |

### Concrete Stock-Level TSR Proofs (Verified on Live PG16)
| Stock | Ex-Date | Corporate Action | Declared Cash Div | Effective TSR Yield | Return Basis | Day-0 TSR Gap | T0..T+5 TSR | T0..T+5 Abn vs Nifty |
|---|---|---|---:|---:|---|---:|---:|---:|
| `ABB` | `2026-08-07` | Special Dividend - Rs 90 | ₹90.00 | 1.164% | `TSR_DIVIDEND_INCLUSIVE` | **+0.16%** | +0.05% | **+1.17%** |
| `ASTERDM` | `2024-04-23` | Special Dividend - Rs 118 | ₹118.00 | 22.986% | `TSR_DIVIDEND_INCLUSIVE` | **+0.32%** | -9.19% | -13.92% |
| `RELIANCE` | `2026-06-05` | Final Dividend - Rs 6 | ₹6.00 | 0.460% | `TSR_DIVIDEND_INCLUSIVE` | **+0.52%** | -0.36% | -1.21% |
| `RELIANCE` | `2024-10-28` | Bonus 1:1 | — | — | `SPLIT_BONUS_ADJUSTED_PRICE` | **+0.69%** | -1.94% | -1.16% |
| `ANGELONE` | `2025-05-30` | Final Div Rs 26 (subseq 10:1 split) | ₹26.00 | **0.866%** | `TSR_DIVIDEND_INCLUSIVE` | **+0.83%** | +8.03% | +7.29% |
| `HDFCBANK` | `2025-06-27` | Final Div Rs 22 (subseq 1:1 bonus) | ₹22.00 | **1.088%** | `TSR_DIVIDEND_INCLUSIVE` | **+0.65%** | -0.52% | -0.19% |
| `HEGAM` | `2024-07-31` | Final Div Rs 22.50 (5:1 split + SPOS) | ₹22.50 | **1.025%** | `TSR_DIVIDEND_INCLUSIVE` | **+1.22%** | -5.58% | -3.32% |
| `VEDL` | `2024-09-10` | Interim Div Rs 20 (SPOS ratio 0.3742) | ₹20.00 | **4.345%** | `TSR_DIVIDEND_INCLUSIVE` | **-0.10%** | +2.07% | +0.40% |
| `VEDL` | `2023-12-27` | Interim Div Rs 11 (vendor pre-adj) | ₹11.00 | 4.589% | `VENDOR_EXTRAORDINARY_ALREADY_ADJ` | **+0.50%** | +5.47% | +5.01% |
| `BPCL` | `2023-12-12` | Interim Div Rs 21 (1:1 bonus + vendor adj) | ₹21.00 | 4.724% | `VENDOR_EXTRAORDINARY_ALREADY_ADJ` | **+0.22%** | +1.19% | -0.97% |
| `STLTECH` | `2025-04-24` | Demerger (unadjusted entitlement) | — | — | `ENTITLEMENT_UNADJUSTED_EXCLUDED` | -29.73% | *(excluded)* | *(excluded)* |

### Dividend Universe Signatures Before vs. After TSR Fix
| Event Key | `fdr_eligible` | Sample `n` | Hit Rate | Med Abn (T0..T+5) | BH-FDR `q` | OOS `n` | OOS Med Abn | v3.0.0 Tier → **v3.1 Tier** |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `all_dividends` | `False` (nested pool) | 5,563 | 47.7% | -0.23% | *(excluded)* | 224 | -0.16% | `VALIDATED` → **`ELIGIBLE_FOR_VALIDATION`** |
| `final_dividend` | `True` | 3,844 | 49.3% | -0.11% | **1.000** | 204 | **+0.06%** | `VALIDATED` → **`ELIGIBLE_FOR_VALIDATION`** |
| `interim_dividend` | `True` | 1,652 | 41.3% | -0.78% | **0.823** | 16 | -3.21% | `VALIDATED` → **`ELIGIBLE_FOR_VALIDATION`** |
| `special_dividend` | `True` | 67 | 25.0% | -1.81% | **1.000** | 4 | -1.42% | `VALIDATED` → **`EXPLORATORY`** |

**Conclusion:** Removing the cash-dividend accounting artifact and de-nesting parent pools **completely eliminated all 6 false v3.0.0 dividend validations**.

---

## 6. All-72 Chart Pattern Detector Audit & Baseline-Relative 5D Excess Validation

Full 72-row matrix exported to [PATTERN_DETECTOR_MATRIX_72.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/PATTERN_DETECTOR_MATRIX_72.json) and served live at `GET /api/nse-swing/intel/audit/pattern-matrix-72` & `GET /api/nse-swing/intel/audit/pattern-edge`.

- **Total Detections on `2026-12-04`:** **`5,543`** across all 4 timeframes (`1W: 2,384`, `1D: 2,822`, `1H: 174`, `15M: 163`).
- **Implementation Status:** **`72 / 72` `IMPLEMENTED`**, **`0` `DETECTOR_UNIMPLEMENTED`** (`66` `DETECTED` live on `2026-12-04`; `6` `NOT_PRESENT` on `2026-12-04`).
- **Audit of the 6 Previously Untriggered IDs (`7, 15, 25, 32, 53, 66`):**
  - `#7 Island Bottom Reversal` (`island_bottom_reversal`), `#15 Island Top Reversal` (`island_top_reversal`), `#25 Bearish Rectangle` (`bearish_rectangle`, `n=64` historical outcomes!), `#32 Falling Three Methods` (`falling_three_methods`), `#53 Crab` (`crab`, harmonic gated off `15M`), and `#66 Bullish/Bearish Kicker` (`bullish_kicker_bearish_kicker`) are **all verified implemented** via synthetic positive, negative, and timeframe-compatibility fixtures in [test_pattern_event_intelligence.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_pattern_event_intelligence.py).

### Baseline-Relative De-Overlapped 5D Pattern Edge (`30,259` Outcomes, `33` Evaluated)
Every pattern's forward 5-session return is compared against the stock-and-regime matched unconditional 5D baseline (`excess_5d = directional_5d - baseline_5d`), de-overlapped (`>= 5` sessions), BH-FDR adjusted, and OOS tested (`>= 2026-06-01`, `oos_n >= 10`, `|oos_excess| >= 0.40%`):

| Pattern | Direction Mode | De-Overlapped `n` | Raw 5D Med | Baseline 5D Med | Excess 5D Med | Train Excess (`n`) | OOS Excess (`n`) | BH-FDR `q` | Tier |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `bear_flag` | `BEARISH` | 191 | +1.62% | -0.44% | **-1.78%** | -1.89% (152) | **-1.76% (39)** | 0.000045 | `VALIDATED` (Contrarian risk note) |
| `head_and_shoulders` | `BEARISH` | 173 | +1.05% | -0.14% | **-1.45%** | -1.45% (143) | **-1.45% (30)** | 0.000408 | `VALIDATED` (Contrarian risk note) |
| `symmetrical_triangle` | `BEARISH` | 666 | -0.33% | +0.09% | **-0.60%** | -0.57% (568) | **-0.73% (98)** | 0.004945 | `VALIDATED` (Contrarian risk note) |
| `triple_top` | `BEARISH` | 402 | +0.58% | +0.15% | **-0.52%** | -0.49% (327) | **-0.67% (75)** | 0.008801 | `VALIDATED` (Contrarian risk note) |
| `bearish_rectangle` | `BEARISH` | 64 | +1.06% | -0.16% | **-1.12%** | -1.50% (53) | **-0.41% (11)** | 0.020368 | `VALIDATED` (Contrarian risk note) |
| `swing_failure_pattern_sfp` | `BULLISH` | 1,415 | +0.10% | +0.17% | +0.30% | +0.36% (1,181) | +0.03% (234) | 0.005066 | `ELIGIBLE_FOR_VALIDATION` (OOS < 0.40%) |
| `higher_highs_and_higher_lows` | `BULLISH` | 4,885 | -0.04% | +0.16% | -0.07% | 0.00% (4,187) | -0.72% (698) | 0.015377 | `ELIGIBLE_FOR_VALIDATION` |

**Key Research Insight:** **Zero standalone bullish chart patterns passed strict baseline-relative OOS validation on 5D NSE equity returns**, confirming why chart patterns MUST remain structural/risk context inside the deterministic 100-point breakout system rather than standalone entry triggers.

---

## 7. Statistical Learning, Zero-Leakage Motifs & Official NSE XBRL Proxy Surprise

### Event Signature Tier Distribution (`18,634` Persisted Signatures; `4,442` De-Nested Leaf Hypotheses Tested)
| Evidence Tier | Count | Notes |
|---|---:|---|
| `VALIDATED` | **0** | Requires `fdr_eligible=True`, `clean_n >= 20`, `BH-FDR q <= 0.10`, `oos_n >= 10`, same sign, `|oos_med| >= 0.40%` |
| `ELIGIBLE_FOR_VALIDATION` | **619** | Sufficient clean sample (`>=20`) but did not clear full de-nested BH-FDR + OOS materiality |
| `EXPLORATORY` | **1,840** | `10 <= clean_n < 20` (or failed OOS sample floor) |
| `DESCRIPTIVE_ONLY` | **8,188** | `3 <= clean_n < 10` |
| `NOT_EVALUABLE` | **7,987** | `clean_n < 3` or overlap-confounded |

### Official NSE XBRL Proxy Earnings Growth Tiers (`4,956` Enriched Events across `426 / 495` Stocks)
| Scope / Event | Proxy Condition | `n` | Hit Rate | Med Abn (T0..T+5) | Raw `p` | BH-FDR `q` | OOS `n` | Tier |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `all_quarterly_financial_results` | `ALL` | 12,523 | 47.1% | -0.34% | 0.0238 | *(parent)* | 251 (`-1.93%`) | `ELIGIBLE_FOR_VALIDATION` |
| `all_quarterly_financial_results` | `PROXY_POSITIVE_GROWTH` | 1,423 | **53.4%** | **+0.77%** | 0.5943 | 1.000 | **0*** | `ELIGIBLE_FOR_VALIDATION` |
| `all_quarterly_financial_results` | `PROXY_NEGATIVE_CONTRACTION` | 1,182 | **33.6%** | **-2.82%** | **0.00064** | 0.407 | **0*** | `ELIGIBLE_FOR_VALIDATION` |
| `quarterly_results_q2` | `PROXY_POSITIVE_GROWTH` | 332 | **78.3%** | **+2.98%** | 0.0106 | 0.801 | **0*** | `ELIGIBLE_FOR_VALIDATION` |
| `quarterly_results_q3` | `PROXY_NEGATIVE_CONTRACTION` | 268 | **26.3%** | **-7.37%** | 0.0636 | 0.823 | **0*** | `EXPLORATORY` |

> **Transparent Known Limitation (`*OOS n = 0` on XBRL proxy tiers):** NSE's `results-comparision` endpoint returns the 5 most recent audited/filed comparative quarters (predominantly ending Mar–Jun 2026) and only partially covers Q2 FY27 (`>= 2026-06-01`), so chronological OOS counts for XBRL proxy growth slices are currently `0`. Per audit policy, the frozen `2026-06-01` holdout cutoff was **NOT** tuned or shifted; broker consensus remains honestly `SURPRISE_NOT_EVALUABLE`.

### Zero-Leakage T0-State → Disjoint Future (`T+1..T+5`) Adaptive Motifs
All 6 motifs cluster **strictly on T0-close causal features** (`pre_run_t5_t1_pct`, `day0_gap_pct`, `day0_intraday_pct`, `day0_abn_nifty_pct`, `day0_rel_vol_20d`) and predict strictly unseen **`t1_t5_abn_nifty_pct`** (`train=17,014`, `oos=3,677`):

| Key | Motif Label | Train `n` | Train Med (`T+1..T+5`) | OOS `n` | OOS Med (`T+1..T+5`) | Status |
|---|---|---:|---:|---:|---:|---|
| `T0_MOTIF_01` | T0 Heavy Distribution / Shock Drop State (#1) | 362 | -0.25% | 77 | -2.57% | **`CANDIDATE`** |
| `T0_MOTIF_02` | T0 Contained / Priced-In State (#2) | 7,430 | -0.06% | 1,790 | -0.19% | **`CANDIDATE`** |
| `T0_MOTIF_03` | T0 Heavy Distribution / Shock Drop State (#3) | 2,197 | +0.30% | 460 | -0.73% | **`CANDIDATE`** |
| `T0_MOTIF_04` | T0 Positive Accumulation Close State (#4) | 2,955 | -0.04% | 607 | -0.79% | **`CANDIDATE`** |
| `T0_MOTIF_05` | T0 Contained / Priced-In State (#5) | 3,462 | 0.00% | 607 | -0.40% | **`CANDIDATE`** |
| `T0_MOTIF_06` | T0 High-Volume Gap-Up Breakout State (#6) | 608 | -0.38% | 136 | -2.02% | **`CANDIDATE`** |

**Conclusion:** Removing `t1_t3_return_pct` leakage revealed that Day-0 price/volume states alone do **not** reliably predict positive `T+1..T+5` continuation (`0 / 6` validated).

---

## 8. Top Non-Dividend Conditional Discoveries & Real Examples Across All 13 Groups

### Notable Non-Dividend Conditional Signals (Tracked as `ELIGIBLE_FOR_VALIDATION`, Not Promoted)
| Scope | Event Key | Event Group | Condition | Clean `n` | Hit Rate (95% CI) | Med Abn | OOS `n` | OOS Med | Raw `p` | BH-FDR `q` |
|---|---|---|---|---:|---|---:|---:|---:|---:|---:|
| Universe | `sudden_delivery_volume_surge` | Market Structure | `PRE_RUN_UP_GE_3PCT` | 179 | 34.6% `[28.1–41.9%]` | -2.16% | 24 | -3.49% | 0.000048 | 0.138 |
| Sector (`CAPITAL_GOODS`) | `acquisition` | M&A / Restructuring | `ALL` | 219 | 62.6% `[56.0–68.7%]` | +1.32% | 32 | +0.40% | 0.000263 | 0.234 |
| Universe | `acquisition` | M&A / Restructuring | `PRE_RUN_PULLBACK_LE_N3PCT` | 295 | 60.0% `[54.3–65.4%]` | +0.90% | 41 | +1.15% | 0.000733 | 0.407 |
| Universe | `acquisition` | M&A / Restructuring | `VOLUME_SURGE_GE_2X` | 131 | 64.9% `[56.4–72.5%]` | +1.90% | 24 | +1.61% | 0.000832 | 0.411 |
| Universe | `earnings_conference_call` | Investor Relations | `VOLUME_SURGE_GE_2X` | 328 | 59.2% `[53.8–64.3%]` | +1.39% | 61 | +2.14% | 0.001123 | 0.448 |
| Universe | `memorandum_of_understanding_mou` | Business Ops / Orders | `VOLUME_SURGE_GE_2X` | 27 | 81.5% `[63.3–91.8%]` | +2.74% | 4 | +3.16% | 0.001514 | 0.457 |
| Universe | `cfo_appointment` | Management / Gov | `ALL` | 98 | 34.7% `[26.0–44.5%]` | -0.99% | 23 | -0.88% | 0.003189 | 0.542 |

### Concrete Real Persisted Events Across All 13 Event Groups + Forward Calendar (`81` Upcoming)
- **Group 1 (Financial Results):** `HFCL` (`2026-12-03`) — `quarterly_results_q2` (`ID #2`), *Reply to Clarification - Financial results*
- **Group 2 (Corporate Actions):** `GROWW` (`2026-12-04`) — `employee_stock_option_esop` (`ID #39`), *ESOP/ESOS/ESPS*
- **Group 3 (M&A / Restructuring):** `HSCL` (`2026-12-04`) — `acquisition` (`ID #49`), *Acquisition*
- **Group 4 (Dividends / Meetings):** `JUBLINGREA` (`2026-12-04`) — `postal_ballot` (`ID #81`), *Postal Ballot*
- **Group 5 (Fundraising):** `AFCONS` (`2026-12-04`) — `non_convertible_debentures_ncd` (`ID #104`), *NCD Update*
- **Group 6 (Debt / Credit Ratings):** `CANBK` (`2026-12-04`) — `credit_rating_watch_review` (`ID #136`), *Credit Rating*
- **Group 7 (Business Ops / Orders):** `NBCC` (`2026-12-04`) — `memorandum_of_understanding_mou` (`ID #149`), *MoU / Commercial Update*
- **Group 8 (Management / Governance):** `AZAD` (`2026-12-04`) — `board_director_resignation` (`ID #203`), *Resignation of Director/KMP/SMP*
- **Group 9 (Promoter / Insider / SAST):** `INOXINDIA` (`2026-12-02`) — `promoter_reclassification` (`ID #232`), *SAST Reg 29 (Promoter) Acquisition: Shreyasi Goenka (2% stake, Inter-se transfer)*
- **Group 10 (Legal / Regulatory):** `PINELABS` (`2026-12-04`) — `supreme_court_judgement` (`ID #270`), *Pendency of Litigation(s)/dispute(s)*
- **Group 11 (Investor Relations):** `BALKRISIND` (`2026-12-04`) — `business_outlook_update` (`ID #309`), *Business Outlook Update*
- **Group 12 (Industry / Sector / Macro):** `TECHM` (`2026-11-26`) — `global_supply_chain_disruption` (`ID #360`), *Official Sector Index Shock: NIFTY_IT +3.66% single-session move*
- **Group 13 (Exchange / Market Structure):** `AMBUJACEM` (`2026-12-04`) — `futures_and_options_ban` (`ID #390`), *NSE F&O Ban Period Active*
- **Forward Scheduled Calendar (`81` Events `> 2026-12-04`):** `ADANIPOWER` (`2026-12-07`, EGM), `IDFCFIRSTB` (`2026-12-07`, EGM), `UNIONBANK` (`2026-12-07`, Credit Rating), `BHARTIHEXA` (`2026-12-07`, Investor Meet), `POONAWALLA` (`2026-12-07`, QIP), `HINDUNILVR` (`2026-12-07`, Investor Meet — verified live in UI!).

---

## 9. Signal Lifecycle Clarity, 501-Stock Reconciliation & Policy Guardrails

- **501 / 501 Unified Signal Reconciliation (`2026-12-04`):**
  - `WATCH`: **`426`**
  - `INVALIDATED`: **`61`**
  - `NOT_EVALUABLE`: **`8`** (genuine recent listings `< 200` sessions)
  - `BLOCKED`: **`5`** (REITs / blocked surveillance / F&O bans)
  - `SETUP_DEVELOPING`: **`1`**
  - `PAPER_ENTRY_READY`: **`0`** (zero silent promotions!)
- **Explicit 7-Gate Paper-Entry Promotion Checklist (`promotion_checklist` + `missing_confirmations` in Tab 7):**
  1. `G1_HARD_ELIGIBILITY_AND_LIQUIDITY`
  2. `G2_CORPORATE_AND_EVENT_CLEARANCE` (requires full clearance & no `<= 5d` blackout event)
  3. `G3_CONFIRMED_BREAKOUT_STRUCTURE` (breakout + confirmed daily structure)
  4. `G4_VOLUME_EXPANSION_GE_1_5X`
  5. `G5_DELIVERY_ABOVE_OWN_20D_MEDIAN`
  6. `G6_NO_HIGHER_TF_BEARISH_CONFLICT`
  7. `G7_EVENT_ONLY_GUARDRAIL` (**explicitly enforces: event signatures alone NEVER trigger or promote an entry**)
- **Hard Policies Preserved 100%:** Long-only; max 5 NSE sessions; zero ATR; no pullback trading; candlesticks & S/R context-only; bearish patterns risk warning only; paper-only with **0 live broker order routes**; production 100-point scoring weights untouched.

---

## 10. Changed Files, Migration `v15`, Automated Tests & Live Chrome Evidence

### Key Files Updated / Added
- **Database Migration `v15`:** [database.py](file:///d:/Repository/track-b-live-chart/backend/app/storage/database.py) (`015_pattern_event_integrity_audit_and_tsr` — audit columns on `stock_event_records`, `stock_event_window_observations`, `stock_event_signatures`, `stock_event_signals` + new `intel_backfill_reconciliations` table), [models.py](file:///d:/Repository/track-b-live-chart/backend/app/pattern_event_intel/models.py)
- **Core Intelligence Engines & APIs:** [event_engine.py](file:///d:/Repository/track-b-live-chart/backend/app/pattern_event_intel/event_engine.py), [learning_engine.py](file:///d:/Repository/track-b-live-chart/backend/app/pattern_event_intel/learning_engine.py), [api.py](file:///d:/Repository/track-b-live-chart/backend/app/pattern_event_intel/api.py)
- **Exported Audit Matrices:** [EVENT_COVERAGE_MATRIX_412.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/EVENT_COVERAGE_MATRIX_412.json), [PATTERN_DETECTOR_MATRIX_72.json](file:///d:/Repository/track-b-live-chart/docs/nse_swing/PATTERN_DETECTOR_MATRIX_72.json)
- **Frontend UI & Types:** [nse-swing.ts](file:///d:/Repository/track-b-live-chart/frontend/src/types/nse-swing.ts), [PatternIntelligencePanel.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/PatternIntelligencePanel.tsx), [HistoricalEventReactionsPanel.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/HistoricalEventReactionsPanel.tsx), [NseSwingStockDetailModal.tsx](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/NseSwingStockDetailModal.tsx)
- **Tests:** [test_pattern_event_intelligence.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_pattern_event_intelligence.py) (11 comprehensive audit/synthetic tests), [test_phase6_release.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_phase6_release.py) (schema version asserted at `15`)

### Verification Summary
| Verification Check | Result | Details |
|---|---|---|
| Full 11-Suite Backend Regression (`pytest`) | **117 / 117 PASSED** | Includes `test_pattern_event_intelligence.py` (`11/11` covering all 6 T0 scenarios, dividend TSR + split/bonus scaling, all 6 untriggered pattern IDs, de-nested FDR / `oos_n>=10` / `>=0.40%` materiality, zero-leakage motifs, 7-gate checklist, 0 live broker routes) + `test_phase6_release.py` (`v15`) + all 9 other suites (`0` failed) |
| Frontend Production Build (`vite build`) | **PASS (`0` errors)** | Built cleanly in `5.69s` |
| Live Chrome CDP UI Verification (`verify_pattern_event_cdp.py`) | **ALL CHECKS PASSED** | Verified Screener cleanup, Tab 3 Patterns (Zero ATR / Pullback Disabled / 53 SVGs), Tab 6 Event Reactions (TSR banner, `Observed: 113 / 412 event types` badge, `Upcoming Forward Scheduled Events` strip, conditional slices, Zero-Leakage T0-State motifs all honestly labeled `CANDIDATE`, NSE Filing links), Tab 7 Rules & Signals (7-gate Paper-Entry Promotion Checklist + `Event signatures alone NEVER trigger entry`), API cache `HIT`/`304` (`2.0–8.2ms`), backdrop close, **`0` console errors, `0` page errors, `0` HTTP errors**. |
