# Track D — Point-in-Time 10-Index Universe & Genuine 15-Minute Intraday Execution Report

**Generated:** 2026-12-07 (IST)  
**Repository:** `d:\Repository\track-b-live-chart`  
**Prior Verified Checkpoints:** `94fed9d` (`v3.1.0-verified-baseline`), `f63b83e` (Track A), `6f25cd9` (Track B), `25f8140` (Track C)  
**Database Schema Migration:** PostgreSQL 16 (`marketlab-postgres` @ `127.0.0.1:5434/marketlab`) — **Migration v18** (`018_track_d_pit_universe_and_intraday_execution`)  
**Scope & Safety Invariants:** Strictly **Paper-Only & Research-Only**, **Long-Only**, **Zero ATR in production**, **Max 5 NSE sessions**, **Zero live broker order routes**, **Zero modification to production 100-point scoring weights**, **Zero mutation of immutable Experiments v1–v3 or the 501 frozen `2026-12-04` forward paper signals**.

---

## Executive Verdicts (Strictly Separated)

| Assessment Axis | Verdict | Evidence Summary |
| :--- | :--- | :--- |
| **Engineering Release Verdict** | **ENGINEERING GO** | Schema v18 applied cleanly; **10-index PIT registry** built from **185 official monthly archives + 13 replacement press releases** (`857` effective-dated intervals, `7,610` index-session reconciliations, `109/120` historically removed members recovered with genuine Upstox 1D bars); **`1,389,607` genuine 15m OHLCV bars** persisted across `498/498` eligible equities (`0` duplicates, `0` invalid OHLC, `389,047` complete 1H bars); genuine 15m ORB/VWAP simulator & Daily-vs-15m Parity study completed (`14,432` filled trades); immutable **PIT Experiment v4** (`99ae7f9b`) completed; **35/35** backend tests passed; `tsc -b && vite build` passed (`0` errors); `security_and_scope_scan.py` passed (`0` findings / `258` files); Chrome CDP verified (`0` console/page/HTTP errors). |
| **Trading-Edge Verdict** | **TRADING-EDGE NO-GO** | **0 / 22** pre-registered hypotheses clear net-of-cost validation under genuine Point-in-Time universe enforcement (**Exp v4** `99ae7f9b`). Removing `44,720` lookahead future-entrant stock-days and restoring `25,603` historically removed-member stock-days **worsened net Ex-Nifty returns across every single factor** (e.g., `H01` `-0.5939% → -0.7011%`, `H04` Confirmed Breakout flipped to significant contrarian `-0.3635%`, `t=-2.89`, `q=0.0142`; `H16` Promoter SAST buying dropped from `+0.1894%` to `+0.0523%` net Ex-Nifty, still failing DSR). Simultaneously, genuine 15m ORB/VWAP execution yielded **`-0.1888%` net per trade** (`38.58%` win rate, `PF 0.665`), proving naive daily-bar approximation (`+0.2964%`) overstated return by **`+0.4852%` (+48.52 bps) per trade**. System MUST remain in **research-only / paper-only mode**. |

---

## Deliverable 1 — Historical 10-Index Point-in-Time Constituent Coverage Matrix

Artifact: [`docs/nse_swing/PIT_CONSTITUENT_COVERAGE_MATRIX.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/PIT_CONSTITUENT_COVERAGE_MATRIX.json)  
Implementation: [`backend/app/quant_research/pit_universe.py`](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/pit_universe.py)  
Persisted Tables: `pit_index_membership_history` (**857** contiguous effective-dated intervals), `pit_index_session_reconciliation` (**7,610** `index × session` audit rows across `761` NSE sessions `2023-11-10..2026-12-04`).

### Primary Official Sources Ingested
- **185 direct official monthly constituent files** across 37 consecutive months (`Nov 2023..Nov 2026`) from `www.niftyindices.com`:
  - `mcwb_{mon}{yy}.zip` monthly constituent CSVs (Nifty 50, Nifty Next 50)
  - `indices_data{Mon}{YYYY}.zip` official monthly PDFs parsed with `pypdf 7.3.0` (Nifty 50, Nifty Next 50, Nifty Bank, Nifty Financial Services, Nifty IT)
- **13 official Nifty Indices semi-annual & ad-hoc replacement press release PDFs** (`/Press_Release/ind_prs*.pdf`) covering all 10 configured indices.

### 10-Index Coverage Breakdown (`2023-11-10` → `2026-12-04`, `761` Sessions)

| Configured Index | Expected | Min–Max Resolved | Unique Historical Identities | Removed (Non-Current) | Direct Monthly Files | Official PRs Applied | Pre-Reconcile Concordance | Session Coverage Status (`761` total) |
| :--- | ---: | :---: | ---: | ---: | ---: | ---: | :---: | :--- |
| **Nifty 50** | 50 | 48–51 | 61 | 2 | 37 | 3 | 96.93% | `SOURCE_VERIFIED_PIT: 761` |
| **Nifty Bank** | 14 | 12–14 | 15 | 0 | 37 | 0 | 97.86% | `SOURCE_VERIFIED_PIT: 761` |
| **Nifty Financial Services** | 20 | 19–20 | 25 | 0 | 37 | 4 | 99.32% | `SOURCE_VERIFIED_PIT: 761` |
| **Nifty IT** | 10 | 10–10 | 11 | 0 | 37 | 0 | 95.68% | `SOURCE_VERIFIED_PIT: 761` |
| **Nifty Next 50** | 50 | 44–54 | 87 | 6 | 37 | 4 | 91.51% | `SOURCE_VERIFIED_PIT: 645`, `PARTIAL_UNRECONCILED: 116` |
| **Nifty Auto** | 15 | 15–15 | 18 | 0 | 0 | 3 | PR Replay | `RECONSTRUCTED_OFFICIAL_CIRCULARS: 761` |
| **Nifty Pharma** | 20 | 20–20 | 25 | 2 | 0 | 3 | PR Replay | `RECONSTRUCTED_OFFICIAL_CIRCULARS: 761` |
| **Nifty Metal** | 15 | 15–23 | 25 | 5 | 0 | 2 | PR Replay | `RECONSTRUCTED_OFFICIAL_CIRCULARS: 417`, `PARTIAL_UNRECONCILED: 344` |
| **Nifty Midcap 150** | 150 | 143–150 | 202 | 8 | 0 | 4 | PR Replay | `RECONSTRUCTED_OFFICIAL_CIRCULARS: 761` |
| **Nifty Smallcap 250** | 250 | 237–251 | 372 | 105 | 0 | 12 | PR Replay | `RECONSTRUCTED_OFFICIAL_CIRCULARS: 761` |

### Historically Removed Members OHLCV Recovery (Zero Pollution of Production Universe)
- **120** historically removed index constituents not in the current 501 universe were identified (e.g., `BCG`, `ABFRL`, `AKUMS`, `ALKYLAMINE`, `ALOKINDS`, `BASF`, `BAYERCROP`, `BLUEDART`, `CAMPUS`, `CCAVENUE`, `CENTURYPLY`, `AARTIDRUGS`, etc.).
- **109 / 109 (100%)** still-listed removed members with active ISINs had genuine Upstox 1D OHLCV fetched and persisted into `chart_candles` (`interval='1d'`, keyed by `NSE_EQ|<ISIN>`), leaving production `nse_swing_instruments` strictly untouched at **`501`** rows.
- **11** delisted/merged historical entities lack active Upstox `NSE_EQ|<ISIN>` keys and are explicitly disclosed as **residual survivorship limitation** (never silently dropped or fabricated).

---

## Deliverable 2 — Instrument Identity Master, Mapping Audit & Track B 3-REIT Accounting

Artifacts: [`docs/nse_swing/INSTRUMENT_IDENTITY_MAPPING_AUDIT.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/INSTRUMENT_IDENTITY_MAPPING_AUDIT.json) & [`docs/nse_swing/DELIVERY_COVERAGE_MATRIX_501.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/DELIVERY_COVERAGE_MATRIX_501.json)  
Persisted Table: `pit_instrument_identity_history` (**931** canonical identity rows).

### Official NSE Master Sources Verified (`HTTP 200` + SHA-256 Checksummed)
1. `EQUITY_L.csv` — `2,641` listed securities (`sha256: 3dd29ba7fafb2d83`)
2. `symbolchange.csv` — `1,077` historical ticker renames (`sha256: 6689cfb7cb40a430`)
3. `delisted.csv` — `328` delisted securities (`sha256: 3ea822d7289b4ebe`)

### Reconciliation Accounting (`501 / 501` Exact Terminal Accounting)
- **501 / 501** current universe constituents reconciled across ISIN, series, listing status, and rename history:
  - `495` NSE `EQ` equity series
  - `3` NSE `BE` (Trade-to-Trade) equity series
  - `3` NSE `RR` non-equity REITs (`BAGMANE`, `BIRET`, `EMBASSY`)
- **140** official NSE ticker renames matched to current universe constituents (including `IIFLWAM → 360ONE`, `CENTURYTEX → ABREL`, `AMIORG → ACUTAAS`, `ADANITRANS → ADANIENSOL`, `AEGISCHEM → AEGISLOG`, `ANGELBRKG → ANGELONE`, `AMARAJABAT → ARE&M`, `ZOMATO → ETERNAL`, `MCDOWELL-N → UNITDSPR`, etc.) with **0 silent symbol-reuse collisions**.
- **Track B Accounting Closure (`464 + 34 + 3 = 501`):** Explicitly added `non_equity_or_no_bars_accounting` to `DELIVERY_COVERAGE_MATRIX_501.json` (preserving all `10/10` raw-CSV verification samples) documenting the remaining 3 constituents so zero stocks disappear from accounting:
  - `BAGMANE` (`series='RR'`, `REIT_NON_EQUITY`, `EXCLUDED_NON_EQUITY_REIT`)
  - `BIRET` (`series='RR'`, `REIT_NON_EQUITY`, `EXCLUDED_NON_EQUITY_REIT`)
  - `EMBASSY` (`series='RR'`, `REIT_NON_EQUITY`, `EXCLUDED_NON_EQUITY_REIT`)

---

## Deliverable 3 — Genuine Historical 15-Minute OHLCV Coverage & 1H Aggregation Audit

Artifact: [`docs/nse_swing/INTRADAY_15M_COVERAGE_MATRIX.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/INTRADAY_15M_COVERAGE_MATRIX.json)  
Implementation: [`backend/app/quant_research/intraday_data.py`](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/intraday_data.py)  
Persisted Tables: `nse_swing_intraday_bars` (`interval='15m'`, `source_id='upstox_v3_intraday'`) & `pit_intraday_coverage_audit` (`501` rows).

| Intraday Data Integrity Metric | Verified Value |
| :--- | :--- |
| **Provider & Feed** | Upstox v3 Historical Candle API (`minutes/15`), `2,706 / 2,706` chunks HTTP `200` (`0` failures) |
| **Total Genuine 15m Bars Persisted** | **`1,389,607`** (`2024-08-26` → `2026-12-04`) |
| **Eligible Equities Covered** | **`498 / 498`** (`497` `COMPLETE_GE_98PCT`, `1` `PARTIAL_GAPS` = newly listed `HEGRAPHITE` with 6 sessions / 149 bars = 99.33% within listed sessions, `3` `NON_EQUITY_REIT_EXCLUDED`: `BAGMANE`, `BIRET`, `EMBASSY`) |
| **Liquid Core (≥ 200 Sessions / 12-Month Depth)** | **`65 / 65`** (Nifty 50 + Nifty Bank + Nifty IT, `2025-12-01..2026-12-04`) |
| **Broad Universe Depth** | **`498 / 498`** eligible equities (`2026-09-01..2026-12-04` + prior stored history) |
| **Duplicate 15m Candles in DB** | **`0`** (SQL verified) |
| **Invalid OHLC Bars (`H < max(O,C)`, `L > min(O,C)`, `<=0`, negative vol)** | **`0`** |
| **Missing 15m Intervals Logged** | **`1,118`** explicitly recorded across covered sessions — **never forward-filled or fabricated** |
| **Timestamp Convention** | IST bar-start `09:15..15:15` (25 regular bars/session), persisted in UTC |
| **1H Aggregation Convention** | Documented NSE Exchange Session Grid: `09:15, 10:15, 11:15, 12:15, 13:15, 14:15` (4×15m) + `15:15` (1×15m closing slot) — **`389,047`** valid complete 1H bars built + **`73`** incomplete 1H bars explicitly flagged |

---

## Deliverable 4 — Official Data-Source & Provider Limitation Report

1. **NSE Archives (`nsearchives.nseindia.com`):** Public equity master (`EQUITY_L.csv`), rename (`symbolchange.csv`), and delisted (`delisted.csv`) feeds provide authoritative ISIN/symbol identity lineage, checksummed per run.
2. **Nifty Indices Public Archives (`www.niftyindices.com`):** Provide complete 37-month official constituent files for 5 core indices (`Nifty 50`, `Nifty Next 50`, `Nifty Bank`, `Nifty Financial Services`, `Nifty IT`). The remaining 5 indices (`Auto`, `Pharma`, `Metal`, `Midcap 150`, `Smallcap 250`) are reconstructed deterministically from official replacement press releases; `Nifty Metal` (`344` sessions) and `Nifty Next 50` (`116` sessions) carry explicit `PARTIAL_UNRECONCILED` flags where historical circular deltas left minor count variance.
3. **Upstox v3 `minutes/15` Entitlement Limitations:**
   - **Chunk limit:** Maximum `<= 25–30` calendar days per API request (`HTTP 400 UDAPI1148` above 30 days) — handled deterministically via 24-day chunking.
   - **Historical depth:** Verified live back to `2022-01-03` on active NSE equities (`RELIANCE`); current local warehouse covers 12 months (`2025-12-01..2026-12-04`) across all 65 liquid core stocks and ≥3 months across all 498 eligible equities (`1,389,607` bars).
   - **No L1/L2 order-book or tick data:** Sub-15-minute ordering within a single bar is unknowable from OHLCV candles; any bar touching both stop and target is explicitly labeled `APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST`.
   - **Delisted symbols:** Upstox requires an active `NSE_EQ|<ISIN>` instrument key; `11` delisted/merged historical constituents have no Upstox historical candles (residual survivorship disclosure).
   - **Price basis:** Upstox returns split/bonus-adjusted OHLCV directly while **not** back-adjusting cash dividends (audited independently in Deliverable 6B below).

---

## Deliverable 5 — Backtest Comparison: Before vs After Point-in-Time Correction

Immutable Experiments in PostgreSQL 16 (all 4 preserved chronologically — zero overwrites):
1. `b2450991` — Track A (`STOCK_DAY_DECILE_STUDY`, `356,747` daily bars, `257,705` valid stock-days, 29 delivery sessions)
2. `40507416` — Track B (`STOCK_DAY_DECILE_STUDY`, `356,747` daily bars, `257,705` valid stock-days, 761 delivery sessions)
3. `21a429ed` — Track C (`STOCK_DAY_DECILE_STUDY`, `356,747` daily bars, `257,705` valid stock-days, v3.2 event classification)
4. **`99ae7f9b`** — **Track D (`PIT_UNIVERSE_DECILE_STUDY`)**: **`435,963`** daily bars across **`607`** symbols (`498` current + `109` removed historical members), **`270,567`** valid post-200D stock-days across `561` evaluated sessions — **`44,720` lookahead future-entrant stock-days excluded** and **`25,603` historically removed-member stock-days added**!

### Complete 22-Hypothesis Before (`Exp v3 21a429ed`) vs After (`Exp v4 99ae7f9b PIT`) Table — 5D Realistic `NEXT_OPEN_TO_CLOSE`

| Hypothesis | Before Spread | PIT Spread | Before → PIT NW `t` | Before → PIT BH-FDR `q` | Before → PIT Net Ex-Nifty | Before → PIT Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `H01_PROD_SCORE_90PT_TECH` | `-0.1462%` | `-0.1465%` | `-1.31 → -1.40` | `0.3361 → 0.2076` | `-0.5939% → -0.7011%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H02_PROD_SCORE_WITH_EVENTS` | `-0.1448%` | `-0.1504%` | `-1.29 → -1.43` | `0.3361 → 0.2076` | `-0.5846% → -0.6998%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H03_M01_BREAKOUT_PROXIMITY` | `-0.2329%` | `-0.2270%` | `-1.77 → -1.72` | `0.2110 → 0.1439` | `-0.5942% → -0.7106%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H04_M01_BREAKOUT_CONFIRMED_20D_50D` | `-0.2368%` | **`-0.3635%`** | `-1.92 → -2.89` | `0.1716 → 0.0142` | `-0.6590% → -0.9016%` | `NO_EDGE_AFTER_COSTS → INVERTED_SIGNAL_CONTRARIAN` |
| `H05_M02_PULLBACK_IN_UPTREND_RESEARCH` | `+0.2611%` | **`+0.4410%`** | `+1.41 → +2.44` | `0.3361 → 0.0356` | `-0.2983% → -0.4127%` | `NO_EDGE_AFTER_COSTS → GROSS_RANKING_KILLED_BY_COSTS` |
| `H06_M03_MOMENTUM_5D_RETURN` | `-0.1480%` | **`-0.2636%`** | `-1.24 → -2.25` | `0.3361 → 0.0458` | `-0.5070% → -0.7306%` | `NO_EDGE_AFTER_COSTS → INVERTED_SIGNAL_CONTRARIAN` |
| `H07_M03_MOMENTUM_RSI14` | `-0.0849%` | `-0.2070%` | `-0.59 → -1.51` | `0.6315 → 0.1923` | `-0.4761% → -0.6520%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H08_M04_VOLUME_EXPANSION_20D` | `-0.2231%` | **`-0.2812%`** | `-3.59 → -4.64` | `0.0037 → 0.0000` | `-0.6448% → -0.7924%` | `INVERTED_SIGNAL_CONTRARIAN → INVERTED_SIGNAL_CONTRARIAN` |
| `H09_M05_DELIVERY_RATIO_20D` | `+0.3777%` | **`+0.3945%`** | `+6.55 → +6.73` | `0.0000 → 0.0000` | `-0.3530% → -0.4004%` | `GROSS_RANKING_KILLED_BY_COSTS → GROSS_RANKING_KILLED_BY_COSTS` |
| `H10_M06_RS_VS_NIFTY_5D` | `-0.1480%` | **`-0.2636%`** | `-1.24 → -2.25` | `0.3361 → 0.0458` | `-0.5070% → -0.7306%` | `NO_EDGE_AFTER_COSTS → INVERTED_SIGNAL_CONTRARIAN` |
| `H11_M06_RS_VS_SECTOR_5D` | `-0.2255%` | **`-0.3383%`** | `-2.40 → -3.66` | `0.0610 → 0.0014` | `-0.5463% → -0.7745%` | `INVERTED_SIGNAL_CONTRARIAN → INVERTED_SIGNAL_CONTRARIAN` |
| `H12_M07_TREND_EMA_ALIGNMENT` | `-0.1111%` | `-0.2284%` | `-0.76 → -1.61` | `0.6152 → 0.1686` | `-0.4789% → -0.6882%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H13_M08_SR_HEADROOM_RESEARCH` | `+0.0501%` | `+0.0063%` | `+0.27 → +0.03` | `0.7906 → 0.9732` | `-0.3605% → -0.5010%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H14_M09_LOW_VOL_ATR_RESEARCH` | `-0.1168%` | `+0.1286%` | `-0.57 → +0.65` | `0.6315 → 0.5422` | `-0.4777% → -0.4866%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H15_M10_OFFICIAL_NSE_EVENT_CATALYST` | `+0.0549%` | `+0.1182%` | `+0.62 → +1.28` | `0.6315 → 0.2439` | `-0.3694% → -0.3953%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H16_M11_PROMOTER_SAST_PIT_BUY` | `+0.5186%` | **`+0.4582%`** | `+2.94 → +2.58` | `0.0182 → 0.0270` | **`+0.1894% → +0.0523%`** | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H17_M12_SECTOR_ROTATION_RS_5D` | `+0.1536%` | `+0.1061%` | `+1.20 → +0.87` | `0.3361 → 0.4227` | `-0.4279% → -0.4997%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H18_RES_WEEKLY_REVERSAL_5D` | `+0.1480%` | **`+0.2628%`** | `+1.23 → +2.24` | `0.3361 → 0.0458` | `-0.3624% → -0.4675%` | `NO_EDGE_AFTER_COSTS → GROSS_RANKING_KILLED_BY_COSTS` |
| `H19_RES_1D_SHORT_REVERSAL` | `+0.2049%` | **`+0.2308%`** | `+2.79 → +3.20` | `0.0232 → 0.0060` | `-0.4016% → -0.5456%` | `GROSS_RANKING_KILLED_BY_COSTS → GROSS_RANKING_KILLED_BY_COSTS` |
| `H20_RES_GAP_UP_CONTINUATION` | `-0.0325%` | `-0.1460%` | `-0.54 → -2.68` | `0.6315 → 0.0229` | `-0.5012% → -0.6919%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |
| `H21_RES_RANGE_COMPRESSION_5D_20D` | `+0.2651%` | **`+0.3068%`** | `+3.04 → +3.88` | `0.0172 → 0.0008` | `-0.3994% → -0.4859%` | `GROSS_RANKING_KILLED_BY_COSTS → GROSS_RANKING_KILLED_BY_COSTS` |
| `H22_RES_20D_MEDIUM_MOMENTUM` | `-0.0775%` | `-0.1790%` | `-0.52 → -1.25` | `0.6315 → 0.2439` | `-0.4148% → -0.6264%` | `NO_EDGE_AFTER_COSTS → NO_EDGE_AFTER_COSTS` |

**Key Quantitative Takeaway:** Correcting survivorship bias did **not** uncover hidden breakout alpha — it **sharpened the evidence that 5-day NSE equity breakouts/momentum/volume spikes mean-revert** (`5` factors now statistically significant contrarian signals) while shaving **13.7 bps** off `H16` Promoter SAST buying (`+0.1894% → +0.0523%` Net Ex-Nifty) and leaving **0 / 22** strategies profitable after statutory Upstox delivery costs (`0.393%` RT).

---

## Deliverable 6 — Genuine 15-Minute ORB/VWAP Execution Parity & Corporate-Action Audit

### 6A. 15-Minute ORB/VWAP Execution Reconstruction vs Daily-Bar Approximation

Artifact: [`docs/nse_swing/ORB_VWAP_EXECUTION_PARITY_REPORT.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/ORB_VWAP_EXECUTION_PARITY_REPORT.json)  
Implementation: [`backend/app/quant_research/intraday_execution.py`](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/intraday_execution.py)  
Persisted Table: `pit_intraday_execution_runs` (`1` immutable run, `config_hash: 74eb6a446d79c4cd`).

| Metric | Value | Notes |
| :--- | :---: | :--- |
| **Window & Scope** | `2025-12-01..2026-12-04` | `497` symbols, `43,162` symbol-sessions evaluated |
| **Precision Label** | `APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST` | Honest 15m OHLCV precision — never claims tick/L2 accuracy |
| **Total Breakout Signals** | **`15,075`** | 09:15–09:30 ORH + session VWAP confirmation, trigger on next bar open |
| **Filled Trades** | **`14,432`** | `14,068` `FULL_FILL` + `364` `PARTIAL_FILL` (volume-capped at 5% bar volume) |
| **Unfilled / Skipped Orders** | **`643`** | `610` `UNFILLED_GAP_EXCEEDS_LIMIT` + `12` `UNFILLED_ZERO_LIQUIDITY` + `21` `CIRCUIT_OR_HALT_SKIP` |
| **Exit Distribution** | `14,432` exits | `2,029` Target, `4,312` Stop, `8,077` EOD 15:00 Squareoff, **`8` Ambiguous Stop-First (`0.06%`)**, **`5` Gap-Through-Stop**, `1` Gap-Through-Target |
| **Genuine 15m Conservative Return** | **Gross `-0.1047%` · Net `-0.1888%`** | Win rate **`38.58%`**, Profit Factor **`0.665`**, Avg Statutory Cost **`8.41 bps`** (NSE Intraday STT/Exch/SEBI/Stamp/GST) |
| **Naive Daily-Bar Approximation** | **Gross `+0.3805%` · Net `+0.2964%`** | Assumes ideal fills, ignores gap-chase rejections, partial volume caps, stop gaps & same-bar ambiguity |
| **Execution Parity Gap (Overstatement Bias)** | **`+0.4852%` / trade** | Naive daily simulation turned a genuine `-18.88 bps` losing strategy into a fake `+29.64 bps` winner! |

### 6B. Corporate-Action Historical Consistency Verification

Artifact: [`docs/nse_swing/TRACK_D_CORPORATE_ACTION_ADJUSTMENT_AUDIT.json`](file:///d:/Repository/track-b-live-chart/docs/nse_swing/TRACK_D_CORPORATE_ACTION_ADJUSTMENT_AUDIT.json) (legacy `corporate_action_adjustment_audit.json` preserved untouched).

- **`1,931`** corporate actions audited across `2023-11-10..2026-12-04`: `1,034` final dividends, `758` interim dividends, `44` bonus issues, `42` special dividends, `34` stock splits, `12` rights issues, `7` demergers.
- **`6 / 6`** tested splits & bonus ex-dates verified 100% continuous (`CONCORDBIO` Bonus 1:1 `2026-11-04`, `ZFCVINDIA` Bonus 5:1 `2026-06-24`, `BRIGADE` Bonus 1:3 `2026-06-17`, `TDPOWERSYS` 2→1 Split `2026-08-24`, `ANGELONE` 10→1 Split `2026-02-26`, `KOTAKBANK` 5→1 Split `2026-01-14`), plus demergers (`HEGAM`, `VEDL`, `HINDUNILVR`), rights issues (`OLAELEC`, `NATCOPHARM`, `ADANIENT`), and cash dividends (`NMDC`, `IGL`, `SAIL`, `ABB`, `LINDEINDIA`, `INTELLECT`) where independent Total Shareholder Return (TSR) adds cash dividend back without distorting raw price series.

---

## Deliverable 7 — Independent Tests, Production Build & Security Scan

- **Track D Dedicated Suite** ([`backend/tests/test_track_d_pit_and_intraday.py`](file:///d:/Repository/track-b-live-chart/backend/tests/test_track_d_pit_and_intraday.py)): **4 / 4 PASSED** (NSE tick rounding, intraday statutory cost reconciliation, 1H NSE session grid + missing-slot flagging, 15m ORB/VWAP partial/unfilled/gap-stop/ambiguous-stop-first simulation, and live `/api/nse-swing/quant-lab/track-d-integrity` + `501` frozen forward log + Track B 3-REIT contract).
- **Full Regression Suite (`6` suites, `35` tests):** **35 / 35 PASSED** (`test_track_d_pit_and_intraday.py`, `test_track_b_delivery_backfill.py`, `test_track_c_event_classification_v32.py`, `test_quant_research_lab.py`, `test_pattern_event_intelligence.py`, and `test_phase6_release.py` including schema v18 encrypted backup/restore drill & 2x universe latency benchmark).
- **Frontend Production Build:** `npm --prefix frontend run build` (`tsc -b && vite build`) — **PASSED (`0` errors, 5.33s)**.
- **Static Security & Scope Scan:** `backend/scripts/security_and_scope_scan.py` — **PASSED (`258` files scanned, `0` findings, zero live broker routes)**.

---

## Deliverable 8 — Updated Quant Research Lab UI & Live Chrome CDP Verification

Updated [`QuantResearchLabPanel.tsx`](file:///d:/Repository/track-b-live-chart/frontend/src/components/nse_swing/QuantResearchLabPanel.tsx), [`nse-swing.ts`](file:///d:/Repository/track-b-live-chart/frontend/src/types/nse-swing.ts), [`nse-swing-api.ts`](file:///d:/Repository/track-b-live-chart/frontend/src/lib/nse-swing-api.ts), and [`backend/app/quant_research/api.py`](file:///d:/Repository/track-b-live-chart/backend/app/quant_research/api.py) (`GET /api/nse-swing/quant-lab/track-d-integrity` + `_latest_experiment` upgraded to serve PIT Exp v4):
- Top banner upgraded to emerald **`PIT Constituents: YES (10-Index Official PIT)`** alongside `Daily Bars: 435,963`, `Delivery Depth: 761 sessions`, and `8-Stock Parity: 8/8 Exact Match`. *(Note: immutable Exp v4's stored `holdout_disclosure` text retains the legacy baseline phrase because we do not mutate completed experiment rows; `decile_engine.py` uses explicit PIT wording on future runs.)*
- New Section **`7. PIT Universe & 15m ORB/VWAP`** renders KPI strip, 10-index PIT coverage matrix, Before-vs-After PIT Backtest Comparison (with `Show All 22 Hypotheses` toggle), Genuine 15m ORB/VWAP Execution Parity Report (`APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST`), and Instrument Identity / Corporate-Action Audit strip.
- **Live Chrome CDP Verification (`1600×960`):** **ALL 14 / 14 UI assertions PASSED**, **`0` console errors**, **`0` uncaught page errors**, **`0` HTTP 4xx/5xx errors**.
- **Cache & ETag Latency Verified:**
  - `/api/nse-swing/quant-lab/track-d-integrity`: cold `341.2 ms` (`200`) → warm **`4.9 ms`** (`X-Cache: HIT`) → ETag **`304 Not Modified`** (`18.7 ms`)
  - `/api/nse-swing/quant-lab/delivery-coverage`: cold `55.7 ms` → warm `23.1 ms` (`X-Cache: HIT`) → ETag `304`
  - `/api/nse-swing/quant-lab/overview`: cold `30.9 ms` → warm `29.9 ms` (`X-Cache: HIT`) → ETag `304`

---

## Deliverable 9 — Rollback & Operational Notes

- **Local Dev Server Note:** If an older `uvicorn` process on port `8000` was started without `--reload`, restart it once so `http://127.0.0.1:8000/api/nse-swing/quant-lab/track-d-integrity` is served on port `8000`.
- **Clean Git Rollback Targets:**
  - Roll back Track D only (keep Tracks A, B, C): `git checkout 25f8140`
  - Roll back to Track B: `git checkout 6f25cd9`
  - Roll back to Track A: `git checkout f63b83e`
  - Roll back to pre-Quant-Lab v3.1 baseline: `git checkout 94fed9d`
- **Database Safety:** Migration v18 is strictly additive (5 new `pit_*` tables; zero destructive changes to existing tables, `nse_swing_instruments` remains `501`, `quant_forward_paper_log` remains `501`, and Experiments v1–v3 remain immutable).
