# PHASE 6 — Repository Audit & Upstream Dependency Verification Matrix

**Audit Date (IST):** 2026-12-01  
**Workspace:** `d:\Repository\track-b-live-chart` (local non-git directory; file checksums & config hashes serve as baseline identity)  
**Target Environment Audited:** Python `3.14.3` (`backend/.venv`), React + TypeScript + Vite (`frontend`), SQLAlchemy + PostgreSQL/SQLite (`marketlab.db` fallback active because local Docker PostgreSQL on `127.0.0.1:5434` is stopped).  
**Safety Audit Verdict:** **ZERO live broker order execution paths exist anywhere in the repository.**

---

## 1. Repository Architecture Inventory

| Layer | Location | Reused / Existing Capabilities |
|---|---|---|
| **Existing Track B Core** | `backend/app/main.py`, `backend/app/services/backtester.py`, `backend/app/services/strategies.py`, `backend/app/services/market_data.py`, `backend/app/api/options.py`, `backend/app/api/swing.py` | Market Charts, Strategy Workspace, Options Lab, Upstox read-only analytics/history client (`backend/app/providers/upstox.py`), rate limiter, observability metrics |
| **Phase 1 — Universe & Ingestion** | `backend/app/services/nse_swing/` (`models.py`, `calendar.py`, `universe_service.py`, `ingestion_service.py`, `cli.py`), `backend/app/api/nse_swing.py`, `backend/config/nse_swing_strategy_config.yaml` | Locked 10-index NSE union, deduplicated `nse_swing_instruments`, effective-dated snapshots, daily OHLCV + delivery ingestion, NSE holiday calendar (`2026-11-24` verified), Migration v5 |
| **Phase 2 — Market & Stock Features** | `backend/app/market_features/` (`config.py`, `models.py`, `market_regime.py`, `momentum.py`, `breakout.py`, `volume_delivery.py`, `intraday.py`, `service.py`, `api.py`), `backend/config/phase2_feature_config.yaml` | Versioned market regime (no India VIX), 10-index breadth, 1D/3D/5D/10D/20D momentum, RS vs Nifty & sector/peer benchmark, EMA 9/20/50 + SMA 200, 20D/50D/252D breakout references, delivery ratios, explicit missing-feature statuses, Migration v6 |
| **Phase 3 — Eligibility & Ranking** | `backend/app/screening/` (`config.py`, `contracts.py`, `models.py`, `hard_gates.py`, `scoring.py`, `service.py`, `api.py`), `backend/config/phase3_screening_config.yaml` | Full-universe terminal states (`TRADE_CANDIDATE`, `PROVISIONAL_CANDIDATE`, `PRE_BREAKOUT_WATCHLIST`, `WATCHLIST`, `REJECTED`, `BLOCKED`, `DATA_INCOMPLETE`), hard-gate ledger (`ELIG-001`..`ELIG-009`), 90/100-point deterministic Decimal scoring, reason codes, Migration v7 |
| **Phase 4 — News, Catalysts, F&O & Research** | `backend/app/research/` (12 modules), `backend/config/phase4_research_config.yaml` | 19 ORM tables (Migration v8), source registry & licensing honesty (`NOT_CONFIGURED`), NSE+BSE dedupe, 5-session results blackout, UDiFF F&O Bhavcopy + roll/DTE guards, `MARKET_WIDE_ONLY` participant OI, `DERIVATIVES_ONLY` F&O ban, verbatim bulk/block deal revisions, `ESTIMATED_BAR_VOLUME_PROFILE` (0 pts), exact `4+2+2+2=10` & `5+2.5+2.5=10` finalizer, 17-section stock reports, 18 `/api/research` routes |
| **Phase 5 — Conditional Trade Plans & Paper Trading** | `backend/app/trading/` (11 modules), `backend/config/phase5_trade_config.yaml` | 12 Decimal ORM tables (Migration v9), paper-only config lock, 09:15–09:30 ORB, `<= decision_time` VWAP provenance, `STOD_RVOL`, post-trigger fill hierarchy, no-chase & 14:30 cutoff, structural stop (`0.35%–2.50%`, NO ATR), T1/T2 & `>=1.50R` net R, atomic DB reservations (concurrent-safe, fail-closed on DB outage), `STOP_FIRST`, gap-through-stop, lower-circuit `EXIT_BLOCKED_MARKET`, 5-session holiday exit, 15 `/api/trading` routes |
| **Frontend Workspace** | `frontend/src/components/nse_swing/` (`NseSwingWorkspace.tsx`, `Phase23ScreeningView.tsx`, `Phase4ResearchView.tsx`, `Phase5PaperTradingView.tsx`), `frontend/src/App.tsx` | Integrated React + TypeScript + Vite SPA preserving Market Charts, Strategy Workspace & Options Lab |

---

## 2. Active Configuration Baseline & SHA-256 Checksums

| Config File | Version | SHA-256 (16-char prefix) | Status |
|---|---|---|---|
| `backend/config/nse_swing_strategy_config.yaml` | `1.0.0` | `0ce4a3fcd7b78edf` | VERIFIED |
| `backend/config/phase2_feature_config.yaml` | `2.0.0` | `333c33990daa7ead` | VERIFIED |
| `backend/config/phase3_screening_config.yaml` | `3.0.0` | `d2da31b334b5c1aa` | VERIFIED |
| `backend/config/phase4_research_config.yaml` | `4.0.0` | `f1ea3de368d07a7d` | VERIFIED |
| `backend/config/phase5_trade_config.yaml` | `5.0.0` | `2a41fe28558e67fe` | VERIFIED |
| `backend/config/phase6_release_config.yaml` | `6.0.0` | *(Added in Phase 6.1)* | PENDING |

---

## 3. Upstream Phase 0–5 Dependency Verification Matrix

| Phase | Contract Area | Code Status | Automated Test Evidence | Blockers / Gaps Identified |
|---|---|---|---|---|
| **0** | Repository baseline & scope guards | `VERIFIED` | Audited live workspace, 0 broker order endpoints | Found real JWT token accidentally committed in `.env.example` — **remediated immediately in Phase 6.0** |
| **1** | 10-index union, canonical instruments, OHLCV, delivery, NSE calendar | `VERIFIED` | `test_nse_swing_engine.py`, `test_phase2_market_features.py` (11/11), `test_phase4_research.py` | Local PostgreSQL (`127.0.0.1:5434`) stopped; SQLite dev fallback active |
| **2** | Versioned market/stock features, regime, breadth, no-lookahead | `VERIFIED` | `test_phase2_market_features.py` (11/11 PASSED) | None in code/tests |
| **3** | Full terminal ledger, hard gates, 90/100-pt deterministic scoring | `VERIFIED` | `test_phase3_screening.py` (6/6 PASSED) | None in code/tests |
| **4** | Evidence-backed research, calendar blackout, F&O, deals, 10-pt finalizer | `VERIFIED` | `test_phase4_research.py` (7/7 PASSED; 600 stocks in `6.146s`, `77` SQL SELECTs) | External NSE/BSE/news live adapters remain `NOT_CONFIGURED` awaiting official access/licensing |
| **5** | Conditional plans, ORB/VWAP/STOD_RVOL, structural stop, atomic reservations, paper ledger | `VERIFIED` | `test_phase5_trading.py` (7/7 PASSED; concurrent thread race, DB outage, crash recovery, replay sensitivity) | Default statutory cost schedule labelled `ESTIMATED_COSTS / NEEDS_VERIFICATION` until verified against broker contract notes |
| **6** | Unified daily orchestrator, `/api/v1` RBAC + audit, point-in-time backtesting + walk-forward + holdout + embargo, unified dashboard (Backtesting, Scan History, Data/System Health, Config & Audit), 2×U load/chaos/security/backup-restore, CI/CD & GO/NO-GO report | `IN_PROGRESS` | To be built and verified sequentially across Workstreams 6.1–6.8 | — |

---

## 4. Audit Findings & Immediate Remediations

1. **CRITICAL SECURITY FINDING (Remediated in 6.0):** `.env.example` line 11 contained a raw JWT string in `UPSTOX_ACCESS_TOKEN`. Replaced with an empty placeholder and added full Phase 6 RBAC/environment template variables with zero secrets.
2. **Broker Order Surface Audit (PASSED):** Scanned all `backend/app/**/*.py`. `backend/app/providers/upstox.py` exposes strictly read-only GET/WebSocket market-data methods (`_get`/`_aget`/`authorize_market_feed`). The only occurrences of `place_order` are Track B's in-process `PaperPortfolio.place_order() -> PaperOrder` simulator and Phase 4's prompt-injection blocklist. Zero live broker order submission URLs or credentials exist.
3. **OpenAPI Duplicate Operation ID Warning:** `backend/app/api/nse_swing.py:735-737` stacked `@router.get("/paper/trades")` and `@router.get("/paper-trades")` on one handler `api_list_paper_trades`. Will give the legacy alias an explicit `operation_id` to eliminate OpenAPI warnings.
4. **Non-Dev SQLite Fallback Safety:** `backend/app/storage/database.py:1021-1034` falls back to SQLite when PostgreSQL is unreachable. Phase 6 will enforce fail-closed readiness in `staging` and `production-like-paper` environments so missing PostgreSQL never silently degrades production-like paper ledgers to local SQLite.
5. **Pre-Existing Baseline Regression Notes:** Full suite baseline prior to Phase 6 code changes is `336 passed, 4 failed` (3 PostgreSQL live-connection tests in `test_reliability_and_performance.py` while PG `127.0.0.1:5434` is stopped + 1 legacy demo-chart test in `test_swing_regression.py::test_demo_chart_history_matches_backtest_candles_across_windows`).
