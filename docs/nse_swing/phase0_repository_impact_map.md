# Phase 0 — Repository Impact Map & Safe Integration Plan

**Engine:** NSE Index-Union Swing-Trading Stock Selection Engine (`nse_index_union_breakout_momentum` v1.0.0)  
**Target Repository:** `d:\Repository\track-b-live-chart` (Track B Market Lab Workstation)  
**Date:** 2026-12-01  

---

## 1. Existing Architecture Summary

| Layer | Technology & Existing Modules |
|---|---|
| **Frontend** | React 19 + TypeScript 5.9 + Vite 7 + `lightweight-charts` 5 + `lucide-react`. Single-page tabbed workstation in `frontend/src/App.tsx` with 7 existing tabs: `charts`, `strategy_lab`, `backtest`, `results`, `options_lab`, `robustness`, `diagnostics`. |
| **Backend API** | Python 3.14 + FastAPI (`backend/app/main.py`) with isolated routers: `/api/swing` (`backend/app/api/swing.py`) and `/api/options` (`backend/app/api/options.py`). |
| **Database** | PostgreSQL 16 (`127.0.0.1:5434/marketlab` via `psycopg` 3 + SQLAlchemy 2.0) in `backend/app/storage/database.py` with versioned idempotent migrations `SCHEMA_MIGRATION_VERSIONS` (`v1`–`v4`). |
| **Market Data & Rate Limiting** | Read-only Upstox V3 historical & V2 quote/master client (`backend/app/providers/upstox.py`), centralized sliding-window rate limiter (`backend/app/providers/rate_limiter.py`: 10/s, 250/m, 1000/30m), IST market calendar (`backend/app/services/market_session.py`), effective-dated delivery cost model (`backend/app/services/swing/cost_model.py`). |
| **Secrets & Auth** | Backend-only `backend/.env` loaded via `python-dotenv` in `backend/app/config.py`. Zero `VITE_*` broker tokens. |
| **Testing** | Pytest suite in `backend/tests/` (266 existing tests). |

---

## 2. Files Reused, Added, Minimally Extended, and Left Untouched

### Left Strictly Untouched (Zero Disturbance)
- `frontend/src/components/MarketChart.tsx`, `TradingViewPositionOverlay.tsx`, `frontend/src/lib/live-candles.ts`, `strategy-indicators.ts`, `api.ts`
- `frontend/src/components/options/*` and `backend/app/services/options/*` and `backend/app/api/options.py`
- `frontend/src/components/swing/*` and `backend/app/services/swing/*` and `backend/app/api/swing.py`
- `backend/app/services/backtester.py`, `strategies.py`, `orb_research.py`, `market_data.py`

### Reused Read-Only
- `backend/app/providers/upstox.py` (`UpstoxClient` & master JSON download/parse logic)
- `backend/app/providers/rate_limiter.py` (`UpstoxRateLimiter` — a dedicated conservative sub-limiter is instantiated for ingestion so headroom is preserved for live Market Charts)
- `backend/app/services/swing/cost_model.py` (`DeliveryCostModel` for effective-dated NSE equity delivery charges, brokerage, STT, stamp duty, SEBI, IPFT, DP, GST)
- `backend/app/storage/database.py` (`Base`, `engine`, `SessionLocal`, `SCHEMA_MIGRATION_VERSIONS`)

### Minimally Extended (Strictly Additive)
1. `backend/app/config.py` — Add optional `INGESTION_*` and `NSE_SWING_*` settings with safe defaults (never duplicating `UPSTOX_ACCESS_TOKEN` or `DATABASE_URL`).
2. `backend/app/storage/database.py` — Import `nse_swing.models` so all `nse_swing_*` tables register on `Base`, add migration `v5: 005_nse_swing_engine_tables`.
3. `backend/app/main.py` — Mount isolated router `nse_swing_router` at `/api/nse-swing`.
4. `frontend/src/App.tsx` — Add one new independent navigation tab `nse_swing` (`NSE Swing Engine`) rendering `<NseSwingWorkspace />` without touching any other tab's state or chart bindings.
5. `backend/.env.example` — Append non-secret ingestion configuration placeholders.

### Newly Added Isolated Modules
- `backend/config/nse_swing_strategy_config.yaml`
- `backend/app/services/nse_swing/` (`config_loader.py`, `models.py`, `calendar_service.py`, `adapters.py`, `universe_service.py`, `ingestion_orchestrator.py`, `market_regime.py`, `feature_engine.py`, `screening_and_scoring.py`, `trade_plan_and_paper.py`, `scan_orchestrator.py`, `backtester.py`)
- `backend/app/api/nse_swing.py`
- `frontend/src/types/nse-swing.ts`
- `frontend/src/lib/nse-swing-api.ts`
- `frontend/src/components/nse_swing/NseSwingWorkspace.tsx` (+ sub-components)
- `backend/tests/test_nse_swing_phase1_ingestion.py` & `backend/tests/test_nse_swing_engine_e2e.py`
- `docs/nse_swing/` (`phase0_repository_impact_map.md`, `phase1_source_coverage.md`, `phase1_runbook.md`, `phase1_ingestion_report.json`)

---

## 3. Conflict Check & Resolution

| Potential Conflict | Resolution |
|---|---|
| Existing `/api/swing` uses a generic 40-strategy swing suite including ATR/pullback/mean-reversion strategies. | Complete namespace isolation: new engine lives under `backend/app/services/nse_swing/` and `/api/nse-swing` and enforces strict scope locks (`atr_enabled=False`, `pullback_signals_enabled=False`, `candlestick_pattern_signals_enabled=False`, `live_order_execution_enabled=False`). Existing `/api/swing` remains untouched. |
| No separate Redis/Celery daemon is provisioned in `docker-compose.yml`. | Implement a durable PostgreSQL-backed task queue, lease/heartbeat table (`nse_swing_ingestion_tasks`, `nse_swing_scheduler_leases`), and bounded background `ThreadPoolExecutor` worker + scheduler coordinator inside the backend process so HTTP endpoints NEVER execute scans synchronously, while surviving worker crashes and duplicate scheduler invocations via DB leases and checkpoints. |
| `backend/app/storage/database.py` falls back to SQLite if `psycopg` fails to load. | The `nse_swing` ingestion orchestrator enforces `INGESTION_DATABASE_REQUIRED=true` in production mode and fails closed (`WAITING_FOR_DATABASE` / `FAILED`) if PostgreSQL is unreachable, never silently falling back to in-memory data for real runs. |
| Addendum vs Main Spec on Gap-Fill, Mean Reversion, Anchored VWAP, Volume Profile, Fibonacci. | Follow `AGENT_START_HERE_ADDENDUM.md` as authoritative: Anchored VWAP, Volume Profile, and Fibonacci extensions are implemented as contextual insights (never automatic entry triggers); Gap-Fill and Mean-Reversion exist as strictly isolated experimental extension modules with feature flags OFF by default so they never contaminate primary breakout rankings. |
