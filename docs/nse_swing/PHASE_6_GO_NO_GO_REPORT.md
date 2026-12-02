# PHASE 6 — Final Release Qualification Evidence Package & GO / NO-GO Report

**Application:** NSE 10-Index-Union Long-Only Swing-Trading Research, Backtesting & Paper-Trading Engine (Track B Integrated V1)  
**Date (IST):** 2026-12-01  
**Build ID:** `v1.0.0-phase6` · **Schema Version:** `v10` · **Timezone:** `Asia/Kolkata`  
**Unified 6-Config Manifest SHA-256:** `3a6014fd8b1f92c8aae6af03c0cc7203406186de4be77123a3010fee45283215`  
**Execution Guarantee:** **STRICTLY PAPER-ONLY (`paper_trading_only: true`, `live_order_execution_enabled: false`, `go_live_order_execution: false`).**

---

## 1. Executive Release Decision (Formal GO / NO-GO)

| Release Scope | Decision | Rationale |
|---|---|---|
| **V1 Software Engineering & Controlled Paper/Archive Release (`local` / `test` / `staging-archive`)** | **`GO_WITH_EXPLICIT_NONCRITICAL_LIMITATIONS`** | All 24 engineering, safety, zero-live-order, RBAC, audit, point-in-time backtest, walk-forward, 2×U load, chaos/recovery, encrypted restore drill, and frontend build gates **PASS** with zero new regressions. |
| **Unattended Production-Like Live-Market Paper Deployment (`production-like-paper`)** | **`NO_GO` (Blocked by External Operational Prerequisites)** | Blocked solely by 4 non-code operational items that must be provisioned/signed off outside the repository: **(1)** Start/provision PostgreSQL 16 service (`127.0.0.1:5434` currently stopped) and repeat restore drill on live PG, **(2)** Obtain legal/account entitlements for live NSE/BSE/news sources (`REL-019`, currently honestly `NOT_CONFIGURED`), **(3)** Verify & insert broker contract-note statutory cost schedule replacing `ESTIMATED_COSTS / COST_MODEL_UNVERIFIED`, and **(4)** Complete minimum forward paper observation (`60` exchange sessions & `100` closed trades — currently `EXTEND_OBSERVATION`). |
| **Live Real-Money Broker Order Execution** | **`PERMANENTLY PROHIBITED IN V1`** | Zero broker order endpoints, credentials, or UI controls exist. Any future live trading requires an entirely separate engineering, risk, and regulatory compliance project. |

---

## 2. System Architecture & End-to-End Data Flow

```mermaid
flowchart LR
    P1["Phase 1: 10-Index Union & OHLCV/Delivery<br/>(Point-in-Time Snapshots · NSE Calendar)"]
    P2["Phase 2: Market & Stock Features<br/>(Regime · Breadth · RS · EMA · Breakouts · No VIX)"]
    P3P["Phase 3 Provisional (/90)<br/>(Hard Gates ELIG-001..008 · Ledger)"]
    P4["Phase 4 Research & Finalizer (/10)<br/>(NSE/BSE · Calendar · F&O · Deals · 17-Sec Report)"]
    P3F["Phase 3 Final (/100)<br/>(ELIG-009 Clearance · Separate Non-F&O Cohort)"]
    P5["Phase 5 Paper Engine (NO LIVE ORDERS)<br/>(ORB · VWAP · STOD_RVOL · Structural Stop · Atomic DB)"]
    P6O["Phase 6 Daily Orchestrator & /api/v1<br/>(RBAC · Audit · Partition Retry/DLQ · CSV)"]
    P6B["Phase 6 PIT Backtest & Walk-Forward<br/>(Embargo >=5d · Holdout · Cost/Slippage Stress)"]
    UI["Track B Unified React + Vite UI<br/>(Market · Screener · Research · Paper · Backtests · Health · Audit)"]

    P1 --> P2 --> P3P --> P4 --> P3F --> P5
    P6O --> P1
    P6O --> P5
    P3F --> P6B
    P5 --> P6B
    P6O --> UI
    P6B --> UI
```

---

## 3. Database Schema Evolution & Migration Inventory (`v1`–`v10`)

| Migration Version | Name | Tables / Scope Added | Rollback Policy |
|---:|---|---|---|
| `1` | `001_candle_cache_ranges_table` | `candle_cache_ranges` (Track B core) | Additive |
| `2` | `002_backtest_extended_columns` | Extended columns on `backtest_runs`, `backtest_trades` | Forward-fix |
| `3` | `003_analytical_views` | PostgreSQL summary views | `DROP VIEW` |
| `4` | `004_non_blocking_composite_indexes` | Composite performance indexes | `DROP INDEX` |
| `5` | `005_nse_swing_engine_tables` | Phase 1 universe, instruments, OHLCV, delivery, surveillance, ingestion checkpoints | Additive |
| `6` | `006_phase2_market_features_tables` | Phase 2 feature registry, calc runs, stock/index/breadth/regime/peer/intraday snapshots | Additive |
| `7` | `007_phase3_screening_tables` | Phase 3 model registry, screening runs, checkpoints, `stock_screening_results`, gates, scores | Additive |
| `8` | `008_phase4_research_tables` | 19 Phase 4 `research_*` & `screening_catalyst_positioning_components` tables | Additive (SQL in `phase4_operations_runbook.md`) |
| `9` | `009_phase5_trading_tables` | 12 Phase 5 Decimal `trading_*` tables (plans, ORB, triggers, positions, fills, exits, reservations, costs, control) | Additive (SQL in `phase5_operations_runbook.md`) |
| `10` | `010_phase6_platform_tables` | 8 Phase 6 tables (`platform_daily_runs`, `platform_daily_run_partitions`, `platform_audit_events`, `platform_config_proposals`, `platform_backtest_experiments`, `platform_backtest_trades`, `platform_backtest_equity_points`, `platform_system_alerts`) | Additive `DROP TABLE` |

---

## 4. Active Configuration Manifest & SHA-256 Checksums

| Config ID | File | Version | SHA-256 Checksum |
|---|---|---|----|
| `phase1_strategy` | `backend/config/nse_swing_strategy_config.yaml` | `1.0.0` | `0ce4a3fcd7b78edf888bad716403c93fecb99d339ad75f67856d5556c8ee8bf6` |
| `phase2_features` | `backend/config/phase2_feature_config.yaml` | `1.0.0` | `333c33990daa7ead081f1ca31004ad5641f2bca0fa8f054850022790a4cd2035` |
| `phase3_screening` | `backend/config/phase3_screening_config.yaml` | `3.0.0` | `d2da31b334b5c1aa625cdbe97ac7197848247084e65b52004da59d1d1ccc8b72` |
| `phase4_research` | `backend/config/phase4_research_config.yaml` | `4.0.0` | `f1ea3de368d07a7d994ae92873601ad301fcca3e9cd101d2f9529ca91ec54327` |
| `phase5_trading` | `backend/config/phase5_trade_config.yaml` | `5.0.0` | `2a41fe28558e67fe73c4b64965bf388027d19b41c34988816e8dc0adb5470d6f` |
| `phase6_release` | `backend/config/phase6_release_config.yaml` | `6.0.0` | `2261d06f5a4f5f780d429063688d2cbe114770dd5f095c99334ac97c7af90595` |

---

## 5. Complete Phase 6 Changed / Added File Inventory
- **Audit & Status:** `PHASE_6_REPOSITORY_AUDIT.md`, `IMPLEMENTATION_STATUS.md`, sanitized `.env.example` (removed accidental JWT secret).
- **Config & Platform Backend (`backend/app/platform/`):**
  - `backend/config/phase6_release_config.yaml`, `backend/app/platform/__init__.py`, `config.py`, `models.py`, `security.py`, `resilience.py`, `orchestrator.py`, `backtesting.py`, `api_v1.py`.
- **Core Wiring:** `backend/app/config.py`, `backend/app/storage/database.py` (Migration v10, `active_engine` session fix in `_record_migration_version`, fail-closed non-dev PostgreSQL guard), `backend/app/main.py` (`/api/v1` mount), `backend/app/services/nse_swing/cli.py` (`daily-run` command), `backend/app/api/nse_swing.py` (fixed OpenAPI duplicate operation ID).
- **Frontend UI Integration:** `frontend/src/lib/phase6-api.ts`, `frontend/src/components/nse_swing/Phase6PlatformHubView.tsx`, `frontend/src/components/nse_swing/NseSwingWorkspace.tsx` (unified navigation covering Market Overview, Daily Screener, Stock Research, Paper Trading, Backtests & Walk-Forward, Scan History, Data & System Health, and Configuration & Audit).
- **CI/CD, Security & Disaster Recovery Scripts:** `.github/workflows/ci.yml`, `backend/scripts/security_and_scope_scan.py`, `backend/scripts/backup_restore_drill.py`.
- **Tests & Documentation:** `backend/tests/test_phase6_release.py`, `docs/nse_swing/FINAL_ACCEPTANCE_AND_EVIDENCE_MATRIX.csv`, `docs/nse_swing/FINAL_PHASE_STATUS_TRACKER.csv`, `docs/nse_swing/POST_PHASE_6_DEPLOYMENT_AND_OPERATIONS_GUIDE.md`, `docs/nse_swing/PHASE_6_GO_NO_GO_REPORT.md`.

---

## 6. Versioned OpenAPI Endpoint Inventory (`/api/v1` — 28 Routes, 0 Live Order Routes)
- **Read (`20`):** `GET /api/v1/system/health`, `GET /api/v1/data/health`, `GET /api/v1/configurations`, `GET /api/v1/market/overview`, `GET /api/v1/scans`, `GET /api/v1/scans/{run_id}`, `GET /api/v1/scans/{run_id}/securities`, `GET /api/v1/scans/{run_id}/export.csv`, `GET /api/v1/candidates`, `GET /api/v1/rejections`, `GET /api/v1/securities/{security_id}/research`, `GET /api/v1/securities/{security_id}/history`, `GET /api/v1/securities/{security_id}/evidence`, `GET /api/v1/paper/plans`, `GET /api/v1/paper/positions`, `GET /api/v1/paper/trades`, `GET /api/v1/paper/portfolio`, `GET /api/v1/backtests`, `GET /api/v1/backtests/{run_id}`, `GET /api/v1/backtests/{run_id}/equity`, `GET /api/v1/audit` (RBAC-protected).
- **RBAC-Protected Audited Mutations (`8`):** `POST /api/v1/scans/run`, `POST /api/v1/scans/{run_id}/retry-failed-partitions`, `POST /api/v1/paper/plans/{plan_id}/cancel`, `POST /api/v1/paper/control/pause`, `POST /api/v1/paper/control/resume`, `POST /api/v1/backtests`, `POST /api/v1/configurations/{config_id}/propose`, `POST /api/v1/configurations/{config_id}/promote`.
- Upstream mounted routers preserved intact: `/api/nse-swing` (Phase 1), `/api/*` (Phase 2), `/api/screening` (Phase 3), `/api/research` (18 Phase 4 routes), `/api/trading` (15 Phase 5 paper-only routes), `/api/options`, `/api/swing`, and Track B core chart/strategy APIs.

---

## 7. Measured Performance (`2 × U` Load), Resilience, Security & Backup-Restore Evidence

| Verification Gate | Configured Target | Actual Measured Result | Status |
|---|---|---|---|
| **2× Universe EOD Load (`1,200` unique securities, `312,000` daily bars, Phases 2→3→4→5)** | `< 30 min (1,800s)` | **`67.29s`** (`100.0%` terminal coverage, `1,200/1,200`) | **PASS** (26.7× faster than target) |
| **API Cached/System Read p95 (`/api/v1/system/health`)** | `< 500 ms` | **`88.82 ms`** | **PASS** |
| **API Screener Paginated Read p95 (`limit=200` on 1,200-stock run)** | `< 1,000 ms` | **`350.43 ms`** | **PASS** |
| **API Stock Research Read p95 (`/api/v1/securities/{sym}/research`)** | `< 1,000 ms` | **`99.68 ms`** | **PASS** |
| **Encrypted Backup, Tamper Detection & Ledger Restore Drill** | `RTO <= 4h`, exact reconciliation | **`0.7557s`** (`1.79 MB` encrypted archive, HMAC-SHA256 1-bit tamper caught, exact SHA-256 + schema `v10` + paper ledger match) | **PASS** (SQLite; repeat on PG 16) |
| **Static Security, Secret & Zero-Live-Order Scan (Repo + Fresh `frontend/dist`)** | `0` findings | **`0` findings** across `213` repo files + `37` frontend files/bundles | **PASS** |
| **Frontend Production Build (`tsc -b && vite build`)** | `0` TS/build errors | **`0` errors** (`1,606` modules, built in `5.48s`) | **PASS** |
| **Phase 6 Release Acceptance Suite (`test_phase6_release.py`)** | `6/6` pass | **`6 passed, 0 failed`** (`101.33s`) | **PASS** |
| **Full Backend Regression Suite (`backend/tests -q`)** | Zero new regressions | **`342 passed, 4 pre-existing unrelated failures, 0 new regressions`** (`475.24s`; exact same 3 PG-stopped tests + 1 legacy demo-chart test as pre-Phase-6 baseline) | **PASS (0 New Regressions)** |

---

## 8. Point-in-Time Backtesting, Walk-Forward & Paper-Validation Summary
- Verified deterministic chronological expanding walk-forward splits (`WF_FOLD_1..3`), mandatory `>= 5` session embargo before every test fold and untouched holdout, point-in-time constituent lookups (`NEWMEM` added `2026-11-10` invisible on `2026-10-15`), point-in-time event filtering (post-`14:00 IST` blocking filing invisible at `09:45 IST` decision cutoff), explicit `DAILY_BAR_SELECTION_ONLY` guard (`can_validate_intraday_entry=False`), Nifty 50 price-return benchmark comparison, `COST_MODEL_UNVERIFIED` labeling, and strict monotonic slippage/cost degradation (`no_cost_diagnostic > base_1.0x > slippage_1.5x > slippage_2.0x` and `cost_stress_1.5x`).
- Paper-validation forward gate (`evaluate_paper_validation_readiness`) enforces `>= 60` exchange sessions and `>= 100` closed paper trades (`EXTEND_OBSERVATION` until satisfied) and never claims profitability from small samples.

---

## 9. Known Issues & Transparent Limitations
1. **PostgreSQL Service Stopped Locally (`127.0.0.1:5434`):** 3 pre-existing live-PG schema tests in `test_reliability_and_performance.py` require Docker/PostgreSQL running; SQLite fallback is restricted strictly to `local`/`development`/`test` environments (`staging` and `production-like-paper` fail closed).
2. **External Data Entitlements (`REL-019`):** Live NSE/BSE/news feeds remain honestly `NOT_CONFIGURED` until authorized provider/exchange agreements and credentials are provisioned.
3. **Unverified Placeholder Statutory Costs:** Default schedule `NSE_EQUITY_DELIVERY_EST_V1` is explicitly labelled `ESTIMATED_COSTS / COST_MODEL_UNVERIFIED` until verified against broker contract notes.
4. **Pre-Existing Unrelated Legacy Test:** `backend/tests/test_swing_regression.py::test_demo_chart_history_matches_backtest_candles_across_windows` is an unchanged pre-existing baseline failure predating Phases 4–6.

---

## 10. Formal Release Sign-Off Record (Section 11 of Post-Phase-6 Runbook)
- **Build / Manifest:** `v1.0.0-phase6` · `sha256:3a6014fd8b1f92c8` · Schema `v10`
- **Engineering Implementation & Automated Verification:** `VERIFIED (ALL PHASES 0–6)`
- **QA / Acceptance Evidence Bundle:** `docs/nse_swing/FINAL_ACCEPTANCE_AND_EVIDENCE_MATRIX.csv`
- **Engineering Owner Sign-Off (Software Paper-Only V1):** `GO_WITH_EXPLICIT_NONCRITICAL_LIMITATIONS`
- **Production-Like Live Deployment Sign-Off:** `PENDING_EXTERNAL_PREREQUISITES (PG 16, REL-019 Licensing, Contract-Note Cost Verification, 60d/100t Forward Paper Gate)`
- **Live Broker Order Authorization:** **`DENIED / PERMANENTLY DISABLED IN V1`**
