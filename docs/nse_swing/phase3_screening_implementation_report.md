# Phase 3 — Eligibility Screening, 100-Point Scoring & Explainable Ranking Completion Report

*(Structured strictly per Phase 3 Specification Section 24 items 1–14 and Section 23 Acceptance Checklist.)*

---

## 1. Summary of Implemented Phase 3 Capabilities

Implemented the deterministic, rules-driven Phase 3 screening engine (`backend/app/screening/`) consuming persisted Phase 1 & Phase 2 snapshots for every deduplicated constituent of the locked 10-index NSE union:

- **12 Hard Eligibility Gates (`ELIG-001`..`ELIG-012`)** executed strictly before scoring (hard blocks can never be rescued by any numeric score; F&O ban is `WARN_ONLY` `FNO_BAN_DERIVATIVES_ONLY` and never blocks cash equity; ASM Stage I is `WARN_ONLY` while GSM/T2T/PCA/suspension/ASM Stage II+ block; stale/crossed bid-ask quotes stay `UNKNOWN` and never default to `0.0%`).
- **12 Mandatory Bullish Setup Filters (`SETUP-001`..`SETUP-012`)** evaluated completely without short-circuiting.
- **Exact `Decimal` 100-Point Scoring Model** across all 7 categories (`10 + 15 + 15 + 25 + 15 + 10 + 10 = 100`), with strict pre-Phase 4 provisional mode (`x / 90`, never scaled to `/100`, `final_score_out_of_100 = null`, `score_band = null`, `PROVISIONAL_CANDIDATE` rather than `TRADE_CANDIDATE`), same-category-only `NOT_APPLICABLE` redistribution vs non-redistributed `UNKNOWN`, and parent-index proxy `8 / 15` cap.
- **Preliminary Structural Risk/Reward Proxy (Zero ATR)** clearly labelled as screening-only and NOT a final Phase 5 trade plan.
- **Comparable-Cohort Ranking & 6-Level Deterministic Tie-Breakers** (`rs_excess_nifty_5d -> rs_excess_benchmark_5d -> volume_ratio -> delivery_ratio -> median_traded_value_20d -> security_key`), separating mismatched available-point profiles into distinct cohorts.
- **Full-Universe Scan Ledger, 62 Canonical Reason Codes, Plain-Language Deterministic Explanations, CSV Export, Read-Only Section 18 APIs, Experimental Extensions Registry (strictly OFF), and 4-View React Screening UI.**

---

## 2. Repository Architecture Changes & Rationale

- Added isolated backend packages `backend/app/market_features/` (Phase 2) and `backend/app/screening/` (Phase 3) with dedicated YAML configs (`backend/config/phase2_feature_config.yaml`, `backend/config/phase3_screening_config.yaml`) and dedicated ORM tables (Migrations v6 & v7) so zero existing Track B (Market Charts, Live Chart, Strategy Lab, Backtesting, Options Lab) or Phase 1 tables/routes were altered or broken.
- Applied Phase 2 Section 0.3 history-depth dependency correction across `backend/app/config.py`, `backend/app/services/nse_swing/ingestion_orchestrator.py`, `backend/app/services/nse_swing/feature_engine.py`, `backend/app/api/nse_swing.py`, and `NseSwingWorkspace.tsx` (`window_sessions` default `250 -> 300`, strictly `>= 253` observations for 52-week highs).
- Mounted read-only FastAPI routers at `/api` (Phase 2) and `/api/screening` (Phase 3) in `backend/app/main.py` and added `features` and `screen` CLI subcommands in `backend/app/services/nse_swing/cli.py`.
- Added a dedicated sub-view (`Phase23ScreeningView.tsx`) inside `NseSwingWorkspace.tsx` without disturbing any existing workspace tab.

---

## 3. Every Changed & Added File

### Added Backend Files (Phase 2 & Phase 3)
- `backend/config/phase2_feature_config.yaml`
- `backend/config/phase3_screening_config.yaml`
- `backend/app/market_features/__init__.py`
- `backend/app/market_features/config.py`
- `backend/app/market_features/contracts.py`
- `backend/app/market_features/models.py`
- `backend/app/market_features/feature_registry.py`
- `backend/app/market_features/quality.py`
- `backend/app/market_features/returns.py`
- `backend/app/market_features/moving_averages.py`
- `backend/app/market_features/momentum.py`
- `backend/app/market_features/benchmarks.py`
- `backend/app/market_features/relative_strength.py`
- `backend/app/market_features/breakouts.py`
- `backend/app/market_features/price_structure.py`
- `backend/app/market_features/volume_features.py`
- `backend/app/market_features/delivery_features.py`
- `backend/app/market_features/reference_levels.py`
- `backend/app/market_features/vwap_orb.py`
- `backend/app/market_features/breadth.py`
- `backend/app/market_features/market_regime.py`
- `backend/app/market_features/data_access.py`
- `backend/app/market_features/service.py`
- `backend/app/market_features/api.py`
- `backend/app/screening/__init__.py`
- `backend/app/screening/config.py`
- `backend/app/screening/contracts.py`
- `backend/app/screening/models.py`
- `backend/app/screening/hard_gates.py`
- `backend/app/screening/setup_filters.py`
- `backend/app/screening/scoring.py`
- `backend/app/screening/ranking.py`
- `backend/app/screening/service.py`
- `backend/app/screening/api.py`
- `backend/tests/test_phase2_market_features.py`
- `backend/tests/test_phase3_screening.py`

### Modified Backend Files
- `backend/app/config.py` (history backfill default `300`, `INGESTION_REQUIRED_SESSIONS_FOR_252D = 253`)
- `backend/app/storage/database.py` (added Migration v6 `006_phase2_market_features_tables` and Migration v7 `007_phase3_screening_tables`)
- `backend/app/main.py` (mounted Phase 2 & Phase 3 routers)
- `backend/app/services/nse_swing/ingestion_orchestrator.py` (300-session default + `stocks_ge_253_sessions` / `stocks_ge_300_sessions` metrics)
- `backend/app/services/nse_swing/feature_engine.py` (strict `>= 252` prior bars / 253 observations for 52W references)
- `backend/app/api/nse_swing.py` (`window_sessions` default `300`)
- `backend/app/services/nse_swing/cli.py` (added `features` and `screen` CLI subcommands)

### Added & Modified Frontend Files
- `frontend/src/types/phase23-screening.ts` (added)
- `frontend/src/lib/phase23-api.ts` (added)
- `frontend/src/components/nse_swing/Phase23ScreeningView.tsx` (added)
- `frontend/src/components/nse_swing/NseSwingWorkspace.tsx` (modified: mounted `phase23` sub-tab + updated ingestion `window_sessions` default to `300`)

### Added Documentation Files
- `docs/nse_swing/phase2_feature_dictionary.md`
- `docs/nse_swing/phase2_calculation_runbook.md`
- `docs/nse_swing/phase2_data_quality_report.md`
- `docs/nse_swing/phase2_performance_report.md`
- `docs/nse_swing/phase3_screening_implementation_report.md`

---

## 4. Database Migrations & Rollback Plan

- **Migration v6 (`006_phase2_market_features_tables`):** Creates 11 Phase 2 tables (`feature_definition_registry`, `feature_calculation_runs`, `feature_run_checkpoints`, `stock_daily_feature_snapshots`, `index_daily_feature_snapshots`, `market_breadth_snapshots`, `market_regime_snapshots`, `peer_basket_snapshots`, `stock_intraday_feature_snapshots`, `support_resistance_reference_levels`, `feature_quality_ledger`).
- **Migration v7 (`007_phase3_screening_tables`):** Creates 7 Phase 3 tables (`screening_model_registry`, `screening_runs`, `screening_run_checkpoints`, `stock_screening_results`, `stock_screening_score_components`, `stock_screening_reasons`, `screening_rank_snapshots`).
- **Rollback Plan:** Both migrations are purely additive. To roll back Phase 3 cleanly: drop the 7 Phase 3 tables in reverse FK order (`screening_rank_snapshots`, `stock_screening_reasons`, `stock_screening_score_components`, `stock_screening_results`, `screening_run_checkpoints`, `screening_runs`, `screening_model_registry`) and delete version `7` from `schema_migrations`. Zero existing Track B, Phase 1, or Phase 2 tables are affected.

---

## 5. Exact Index & Security Counts Used by Test Fixtures

*(All figures below are measured from deterministic `SYNTHETIC_FIXTURE` test databases — NOT live NSE feeds.)*

- **Locked Configured Indices:** Exact 10 (`NIFTY_50`, `NIFTY_BANK`, `NIFTY_FINANCIAL_SERVICES`, `NIFTY_NEXT_50`, `NIFTY_MIDCAP_150`, `NIFTY_SMALLCAP_250`, `NIFTY_IT`, `NIFTY_AUTO`, `NIFTY_PHARMA`, `NIFTY_METAL`).
- **20-Scenario Integration Fixture (`test_phase3_20_scenario_integration_replay_recovery_and_api`):** 24 deduplicated unique constituents (including multi-index overlaps such as `S01_PROVISIONAL_CAND` and `S17_FNO_BAN_OK` in both `NIFTY_50` and `NIFTY_IT`, plus 4 synthetic peer-basket stocks `PEER_CHEM_1..4` in `NIFTY_SMALLCAP_250`). Full-universe RS percentile population = `23` (23 valid including rejected stocks, excluding 1 stale `S11_STALE_DATA`).
- **Full-Universe Scale Benchmark Fixture (`test_phase3_600_stocks_scale_and_no_n_plus_1`):** **600** deduplicated unique constituents across all 10 configured indices × 260 daily sessions.

---

## 6. Score Model Version & Configuration Hash

- **Model Name:** `ten_index_long_only_breakout_screen`
- **Model Version:** `3.0.0`
- **Phase 3 Config SHA-256 Hash:** `c8aa6c409dea2b48b6f6811732ac4620525a94a50d11a7167166e67580b078cf`
- **Phase 2 Feature Set Version:** `2.0.0` (`dfc5c2dade46f3bf378f5ca63fae507207de9149ad07aaa6a68f8714082b444a`)
- **Reason Code Catalog Size:** `62` canonical codes.
- **Experimental Strategy Extensions:** `gap_fill` (`signal_generation_enabled: false`), `mean_reversion` (`signal_generation_enabled: false`), `shared_core_breakout_score_accepts_experimental_signals: false`.

---

## 7. Subweight Validation Result (100 Total Points Verified at Startup)

| Category | Max Points | Subcomponents | Subweight Sum | Valid |
|---|---:|---|---:|---|
| `market_score` | 10 | `nifty50_trend` (4) + `breadth` (4) + `cross_index_confirmation` (2) | 10 | `true` |
| `sector_peer_score` | 15 | `benchmark_excess_5d` (7) + `benchmark_trend` (4) + `peer_participation` (4) *(capped at 8/15 if proxy)* | 15 | `true` |
| `stock_relative_strength_score` | 15 | `excess_5d_vs_nifty` (7) + `excess_5d_vs_primary_benchmark` (5) + `momentum_consistency_3d_10d` (3) | 15 | `true` |
| `trend_breakout_score` | 25 | `breakout_quality` (10) + `close_acceptance` (5) + `ema20` (4) + `ema50` (3) + `higher_high_higher_low` (3) | 25 | `true` |
| `volume_delivery_score` | 15 | `breakout_relative_volume` (8) + `delivery_vs_prior_median` (5) + `obv` (2) | 15 | `true` |
| `liquidity_risk_score` | 10 | `median_traded_value_20d` (4) + `spread` (2) + `preliminary_structural_stop_distance` (2) + `preliminary_reward_risk` (2) *(ZERO ATR)* | 10 | `true` |
| `catalyst_positioning_score` | 10 | `verified_catalyst` (4) + `event_calendar` (2) + `fno_positioning` (2) + `bulk_block_deals` (2) *(Phase 4 owner; `PENDING_PHASE_4` pre-Phase 4)* | 10 | `true` |
| **TOTAL** | **100** | **Pre-Phase 4 Provisional Denominator = 90 (NEVER scaled to /100)** | **100** | **`true`** |

---

## 8. Run Coverage Summary (Test Fixtures)

- **20-Scenario Integration Fixture:** `expected_security_count = 24`, `terminal_result_count = 24` (`100%` completeness invariant passed across all 10 index buckets; overlapping stocks counted once in deduplicated totals and preserved in every member index).
- **600-Stock Scale Benchmark Fixture:** `expected_security_count = 600`, `terminal_result_count = 600` (`COMPLETED`, `candidates=0`, `pre_breakout=0`, `watchlist=0`, `rejected=600`, `blocked=0` — proving the engine cleanly says **NO** when synthetic monotonic drift bars fail confirmed breakout/spread/setup criteria).

---

## 9. Genuine Fixture Examples (1 Provisional Candidate, 1 Watchlist, 7 Distinct Rejections / Blocks / Incomplete)

*(Captured directly from `GET /api/screening/runs/{run_id}/results/{symbol}` in `test_phase3_20_scenario_integration_replay_recovery_and_api`.)*

| Symbol | Outcome | Score | Rank | Primary Reason Code | Plain-Language Deterministic Summary |
|---|---|---|---:|---|---|
| `S01_PROVISIONAL_CAND` | `PROVISIONAL_CANDIDATE` | `87.0 / 90` | `#2` | `PASS_CONFIRMED_BREAKOUT` | Confirmed HIGH_50D breakout closed +1.20% above prior reference ₹501.00. Delivery 64.00% is 1.33x stock's own prior-20-session median (48.00%). 5D excess return +1.68pp vs Nifty 50. Awaits Phase 4 clearance. |
| `S17_FNO_BAN_OK` | `PROVISIONAL_CANDIDATE` | `87.0 / 90` | `#1` | `PASS_CONFIRMED_BREAKOUT` | Valid cash-equity confirmed breakout despite NSE F&O ban (`FNO_BAN_DERIVATIVES_ONLY` logged as non-blocking warning; cash equity NOT blocked). |
| `S02_PRE_BREAKOUT` | `PRE_BREAKOUT_WATCHLIST` | `62.0 / 90` | `#4` | `INFO_PRE_BREAKOUT_PROXIMITY` / `RISK_PRELIMINARY_REWARD_RISK_BELOW_MIN` | Trading 0.89% below HIGH_50D reference ₹504.00 (pre-breakout proximity; daily breakout not yet confirmed). No entry plan until daily breakout confirms. |
| `S03_NEG_5D` | `REJECTED` | `31.0 / 90` | `null` | `SECTOR_UNDERPERFORMING_NIFTY` *(+ `SETUP_5D_RETURN_NONPOSITIVE`)* | Rejected due to non-positive 5-session return and underperforming sector benchmark. |
| `S08_LOW_VOL` | `REJECTED` | `69.0 / 90` | `null` | `SETUP_BREAKOUT_NOT_CONFIRMED` *(+ `SETUP_BREAKOUT_VOLUME_BELOW_MIN`)* | Daily close exceeded HIGH_50D reference ₹501.00, but breakout volume (1.05x) did not confirm (`>= 1.50x` required). |
| `S14_FAILED_BK` | `REJECTED` | `46.0 / 90` | `null` | `RISK_PRELIMINARY_REWARD_RISK_BELOW_MIN` *(+ `SETUP_FAILED_BREAKOUT_ACTIVE`)* | Prior confirmed breakout closed back below reference minus buffer; setup invalidated (no reversal/short signal). |
| `S15_SUSPENDED` | `BLOCKED` | `87.0 / 90` | `null` | `SECURITY_SUSPENDED` | **Hard block overrides 87.0/90 score:** Security is suspended from normal NSE trading. |
| `S18_RESULTS_BLK` | `BLOCKED` | `87.0 / 90` | `null` | `EVENT_RESULTS_BLACKOUT` | **Hard block overrides 87.0/90 score:** Scheduled quarterly results on `2026-11-23` within `-1/+1` session blackout. |
| `S11_STALE_DATA` | `DATA_INCOMPLETE` | `27.0 / 27` | `null` | `DATA_CANDLE_STALE` | Latest valid daily bar is stale relative to scan session `2026-11-20`. |

---

## 10. Evidence Showing Rejected Stocks Remain Persisted & Queryable

- `StockScreeningResult` enforces `terminal_result_count == expected_security_count` before a run can transition to `COMPLETED` (24/24 in the 20-scenario run; 600/600 in the scale benchmark).
- `GET /api/screening/runs/{run_id}/results?status=REJECTED` returns `200 OK` with full category breakdown, subcomponent score ledger, hard gates, setup filters, and structured blocking reasons.
- `GET /api/screening/runs/{run_id}/export.csv` returned 25 lines (1 header + all 24 securities including `REJECTED`, `BLOCKED`, and `DATA_INCOMPLETE`).

---

## 11. Commands Executed & Actual Test/Build Results

| Command | Actual Result |
|---|---|
| `pytest -o pythonpath=backend backend/tests/test_phase2_market_features.py -v -s` | **11 passed in 94.01s** (clean 600×300 scale run: `12.361s`, `26` SQL `SELECT`s/run, `815.86 MB` peak heap) |
| `pytest -o pythonpath=backend backend/tests/test_phase3_screening.py -v -s` | **6 passed** (unit + 20-scenario integration: `7.54s`; 600-stock scale run: **`3.915s`**, **`93.9 MB`** peak heap, **`37`** SQL `SELECT`s/run) |
| `pytest -o pythonpath=backend backend/tests -q` | **322 passed, 4 failed** (ZERO new regressions; the 4 failures are strictly pre-existing: 3 PostgreSQL live-connection tests in `test_reliability_and_performance.py` when Docker PG on `127.0.0.1:5434` is stopped, and 1 pre-existing demo chart parity test in `test_swing_regression.py::test_demo_chart_history_matches_backtest_candles_across_windows`) |
| `python -m app.services.nse_swing.cli migrate` | **Exit Code 0** (`Database migrations verified and applied cleanly` for v5, v6, v7 on SQLite fallback; live PG unreachable because Docker PG was stopped) |
| `npm --prefix frontend run build` (`tsc -b && vite build`) | **Exit Code 0** (`1601 modules transformed`, 0 TypeScript errors, `built in 5.10s`) |

---

## 12. Known Source / Data & Environment Limitations

1. **PostgreSQL Service Stopped Locally:** Docker PostgreSQL (`127.0.0.1:5434`) was not running during verification; migrations and all 17 new Phase 2 & Phase 3 tests ran against SQLite. Running migrations and the 3 PostgreSQL schema tests against live PostgreSQL requires starting Docker Compose (`docker compose up -d db`).
2. **Synthetic Test Fixtures vs Live NSE Ingestion:** End-to-end tests used deterministic `SYNTHETIC_FIXTURE` data. Live NSE constituent snapshots, 300-session Upstox daily OHLCV history, and official NSE delivery reports require running `cli.py backfill --sessions 300`, `cli.py features`, and `cli.py screen` against live credentials.
3. **EOD Spread Quotes:** Without live market-hours bid/ask snapshots, `ELIG-010` marks spread `MISSING` (`UNKNOWN`), keeping spread points (`2/10`) unavailable (`88/90`) and preventing strict `PROVISIONAL_CANDIDATE` promotion when `spread_required_for_strict_candidate: true`.

---

## 13. Unresolved Phase 4 & Phase 5 Interfaces (Intentionally Out of Scope Here)

- **Phase 4 Interface (`catalyst_positioning_score` — 10 points):** `compute_stock_score_ledger(..., phase4_inputs=...)` and `evaluate_hard_gates(..., phase4_clearance=...)` already implement the exact integration contract (`verified_catalyst`, `event_calendar`, `fno_positioning`, `bulk_block_deals`, and `negative_event_block`). Until Phase 4 populates these records, Category 7 remains `PENDING_PHASE_4` (`0/10` available, `10` unknown), scores stay provisional `/ 90`, and qualified stocks stop at `PROVISIONAL_CANDIDATE`.
- **Phase 5 Interface (Execution, Final Stop/Target, Position Sizing & Paper Trading):** Live/next-session entry confirmation (`gap_up_continuation`, `vwap_reclaim_and_opening_range`), final stop/target sizing, and paper-trade execution remain owned by Phase 5.

---

## 14. Explicit Acceptance-Checklist Status (Section 23)

- **Functional (13 / 13):** `[x]` ALL PASSED and verified by automated tests.
- **Data Integrity & Reliability (7 / 7):** `[x]` ALL PASSED and verified by automated tests.
- **Quality (7 / 8 full, 1 environmental caveat):**
  - `[x]` Hard-gate & setup-filter boundary unit tests passed.
  - `[x]` Exact Decimal score arithmetic, provisional `/ 90`, N/A vs UNKNOWN, proxy cap & 6-level tie-breakers passed.
  - `[x]` 20-scenario full-run integration fixture passed.
  - `[x]` Worker restart/replay & per-stock error isolation tests passed.
  - `[x]` 600-stock performance & non-N+1 SQL query count benchmark recorded.
  - `[x]` API (all 14 Section 18 endpoints + CSV export) and React UI (`Phase23ScreeningView.tsx`, 0 TS errors) verified.
  - `[x]` Implementation report completed with exact files, migrations, tests, coverage, and blockers.
  - `[!]` **Existing Regression Suite & Live DB Caveat:** Zero regressions introduced (322 passed, 17/17 new Phase 2/3 tests green); however, 3 pre-existing PostgreSQL schema tests require starting Docker PostgreSQL (`127.0.0.1:5434`), and 1 pre-existing Track B demo chart test (`test_demo_chart_history_matches_backtest_candles_across_windows`) remains pre-existing failed outside Phase 2/3 scope.
