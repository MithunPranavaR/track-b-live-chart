# Phase 5 Implementation Report — Entry Confirmation, Structural Risk, Trade Planning & Paper-Trading Engine

**Safety Declaration:** **NO LIVE BROKER ORDER SUBMISSION, MODIFICATION, CANCELLATION, OR FUND-TRANSFER PATH EXISTS ANYWHERE IN THIS REPOSITORY.** (`paper_trading_only: true`, `live_order_execution_enabled: false`, `broker_order_api_enabled: false`).  
**Strategy Scope:** Locked 10-Index NSE Union · Long-Only Cash Equity · Opening Range Breakout Continuation Only (NO Pullbacks/Retests · NO ATR · NO Candlestick Patterns · NO Volatility Contraction · NO Short Selling · NO Averaging Down · NO Stop Widening).  
**Model Version / Config:** `phase5_trade_config.yaml` (`5.0.0`)

---

## 1. Repository Files & Modules Changed / Reused

### Reused Upstream Foundations (Verified in Code & Tests)
- **Phase 1 (`app.storage.nse_swing_models`, `app.services.nse_swing.calendar`):** Canonical NSE instruments, daily OHLCV bars, holiday-aware NSE trading calendar (`default_calendar`, verifying `2026-11-24` holiday exclusion).
- **Phase 2 (`app.market_features`):** Market regime & intraday/daily breakout reference levels.
- **Phase 3 (`app.screening.models`):** Persisted finalized `ScreeningRun` & `ScreeningStockResult` (`TRADE_CANDIDATE`, `/ 100` score, rank, breakout reference, overhead resistance).
- **Phase 4 (`app.research.models`):** Persisted `ResearchRun` & `ResearchReportSnapshot` (`CLEARED` / `CLEARED_WITH_CAUTION` vs `BLOCKED_NEW_LONG` / `REVIEW_REQUIRED` / `DATA_INCOMPLETE`).

### New Phase 5 Backend Modules (`backend/app/trading/`)
- `backend/config/phase5_trade_config.yaml` — Locked Phase 5 rules (paper-only flags, 09:15–09:30 ORB, 14:30 cutoff, `STOD_RVOL >= 1.20` min 15 prior obs, 2.0%/3.0% no-chase, structural stop 0.35%–2.50%, 1.5R/2.0R targets, 0.35% default / 0.50% hard per-trade risk, 1.00% portfolio risk, 75% deployment / 25% reserve / 30% single-position / max 3 concurrent / max 1 per sector / `< 0.85` 60D correlation min 40 obs, 5-session holding clock, `STOP_FIRST` ambiguity).
- `backend/app/trading/__init__.py` — Package exports.
- `backend/app/trading/config.py` — YAML loader, SHA-256 `config_hash`, strict fail-closed validation blocking any forbidden live/ATR/pullback/short/risk-override config.
- `backend/app/trading/contracts.py` — 21 `PlanStatus` states, 11 `PaperPositionStatus` states, 5 `MonitorMode` pause states, strict transition validation (`InvalidStateTransitionError`), 60+ Section 18 reason codes with Section 2.4 severity ordering.
- `backend/app/trading/models.py` — 12 ORM tables with `Numeric`/`Decimal` monetary columns (`trading_plan_snapshots`, `trading_plan_gate_results`, `trading_opening_ranges`, `trading_trigger_evaluations`, `trading_paper_positions`, `trading_paper_fills`, `trading_paper_exits`, `trading_portfolio_snapshots`, `trading_portfolio_reservations`, `trading_cost_schedules`, `trading_state_events`, `trading_monitor_control`).
- `backend/app/trading/cost_model.py` — Effective-dated versioned `TradingCostSchedule`, editable `ESTIMATED_COSTS`/`NEEDS_VERIFICATION` default schedule, exact `Decimal` tick rounding UP/DOWN, order-scoped statutory charges (brokerage cap, STT, NSE txn, SEBI, 18% GST, stamp duty, DP), adverse slippage.
- `backend/app/trading/entry_engine.py` — Completed 09:15–09:30 IST ORB, `entry_trigger = max(ORH + tick, breakout_level + tick)`, strict `<= decision_time` session VWAP + provenance, `STOD_RVOL` excluding today, post-trigger fill hierarchy (`NEXT_TICK` -> `NEXT_1M_OPEN` -> `NEXT_15M_OPEN_APPROX`, refusing trigger-bar close fills), no-chase & 14:30 IST cutoff.
- `backend/app/trading/risk_engine.py` — Structural stop `max(breakout - max(0.20%*breakout, 2*tick), ORL - tick)` rounded DOWN, 0.35%–2.50% stop-distance bounds, T1=1.5R / T2=2.0R rounded DOWN, overhead resistance cap enforcing realistic net reward `>= 1.50R`, integer sizing across all 5 caps.
- `backend/app/trading/portfolio_allocator.py` — 60D daily-return pairwise Pearson correlation (`< 0.85`, min 40 obs), serialized atomic DB reservations across concurrent threads/workers enforcing all 10 portfolio constraints, `PortfolioDatabaseUnavailableError` with **zero in-memory fallback**.
- `backend/app/trading/paper_simulator.py` — Append-only idempotent fills/exits/state events, `STOP_FIRST` same-bar collision, gap-through-stop at `bar.open` less slippage, lower-circuit `EXIT_BLOCKED_MARKET` retaining open qty, T1 50% partial exit (100% if `qty < 2`, no auto-breakeven), failed daily breakout exit only, 5-completed-NSE-session holding clock skipping holidays/weekends, confirmed manual paper close.
- `backend/app/trading/replay.py` — Deterministic no-lookahead historical replay & `run_execution_sensitivity_suite` across `no_cost`, `1.0x`, `1.5x`, `2.0x` slippage and `NEXT_15M_OPEN_APPROX`.
- `backend/app/trading/service.py` — `Phase5TradingService` (plan generation from persisted Phase 3/4 snapshots, idempotency, `CANCELLED_UPSTREAM_CHANGE` supersession, pre-open revalidation, crash-recoverable trigger/fill, global pause/resume, portfolio summary).
- `backend/app/trading/api.py` — 15 Section 12 FastAPI endpoints mounted at `/api/trading` (ZERO live broker routes).
- `backend/app/storage/database.py`, `backend/app/main.py`, `backend/app/services/nse_swing/cli.py` — Migration v9 (`009_phase5_trading_tables`), `/api/trading` mount, and `plans` CLI subcommand.
- `backend/tests/test_phase5_trading.py` — 7 comprehensive unit, boundary, concurrency, crash-recovery, DB-outage, API, and historical replay tests.
- `frontend/src/types/phase45-research-trading.ts`, `frontend/src/lib/phase45-api.ts`, `frontend/src/components/nse_swing/Phase5PaperTradingView.tsx`, `frontend/src/components/nse_swing/NseSwingWorkspace.tsx` — Persistent `PAPER TRADING — NO REAL ORDERS` banner, Portfolio Risk & Guardrails Bar, Neutral Conditional Trade Plans table & Gate Inspector, Open Paper Positions Monitor with stale/lower-circuit badges & confirmed `Close paper position` modal, Immutable Paper Trade Journal, and Global Pause Control modal.

---

## 2. Database Migration & Rollback
- **Migration ID:** Version `9` (`009_phase5_trading_tables`) in `backend/app/storage/database.py`.
- **Verification:** Executed `python -m app.services.nse_swing.cli migrate` cleanly (exit code `0`).
- **Rollback:** Strictly additive 12 `trading_*` tables; complete rollback SQL in `docs/nse_swing/phase5_operations_runbook.md` Section 7.

---

## 3. Upstream Phase 1–4 Code Verification
- **Phase 1–2 (`test_phase2_market_features.py`):** Verified **11/11 PASSED**.
- **Phase 3 (`test_phase3_screening.py`):** Verified **6/6 PASSED** (including post-Phase-4 `ELIG-009` integration).
- **Phase 4 (`test_phase4_research.py`):** Verified **7/7 PASSED** (including 600-stock universe benchmark & 20-scenario integration).
- **Phase 5 (`test_phase5_trading.py`):** Consumes actual persisted Phase 3 `ScreeningStockResult` and Phase 4 `ResearchReportSnapshot` database rows in `test_phase5_end_to_end_integration_concurrent_reservations_crash_db_and_apis`; Phase 4 `BLOCKED_NEW_LONG` stocks are rejected (`INELIGIBLE_UPSTREAM`) regardless of high score.

---

## 4. Worked Example — Valid Conditional Plan (Exact Formulas & Provenance)
Verified in `test_phase5_entry_orb_vwap_stod_rvol_no_chase_and_fill_hierarchy` & `test_phase5_structural_stop_targets_sizing_and_cost_schedule`:
- **Inputs (Session `2026-11-23`, Tick `₹0.05`):**
  - Prior Close: `₹498.00` · Daily Breakout Level: `₹500.00` · Overhead Resistance: `₹530.00`
  - Opening Range (`09:15–09:30 IST`, completed bar): `ORH = ₹503.00`, `ORL = ₹498.00`, `Vol = 70,000`
  - First Completed Post-OR 15m Bar (`09:30–09:45 IST`): `Close = ₹503.10`, `Vol = 80,000`, `CumVol = 150,000`
  - Session VWAP (`<= 09:45 IST`, `VWAP_APPROX_15M`): `₹501.47` (`Close >= VWAP` PASS)
  - `STOD_RVOL`: `150,000 / 100,000 = 1.50x` (`>= 1.20x`, `n = 20` prior sessions excluding today — PASS)
- **Trigger & Fill Formula:**
  - `entry_trigger = max(ORH + tick, breakout_level + tick) = max(503.05, 500.05) = ₹503.05` (`Close 503.10 >= 503.05` PASS)
  - Post-trigger reference (`NEXT_15M_OPEN_APPROX` at `09:45 IST` open `₹503.20`) + adverse buy slippage rounded UP to `₹0.05` tick -> simulated entry fill `₹504.00` (illustrating Section 11 sizing fixture).
  - No-Chase: `(504.00 - 500.00) / 500.00 = +0.80% <= 2.00%` PASS; Gap `(504.00 - 498.00) / 498.00 = +1.20% <= 3.00%` PASS.
- **Structural Stop (NO ATR) & Targets:**
  - `breakout_buffer = max(0.0020 × 500.00, 2 × 0.05) = max(1.00, 0.10) = ₹1.00`
  - `level_stop = 500.00 - 1.00 = ₹499.00` · `or_stop = 498.00 - 0.05 = ₹497.95`
  - `structural_stop = max(499.00, 497.95) = ₹499.00` (`BREAKOUT_LEVEL_BUFFER`, rounded DOWN to tick)
  - `stop_distance = (504.00 - 499.00) / 504.00 = 0.9921%` (within `[0.35%, 2.50%]` PASS)
  - `R = 504.00 - 499.00 = ₹5.00/sh` · `T1 = 504.00 + 1.5 × 5.00 = ₹511.50` · `T2 = 504.00 + 2.0 × 5.00 = ₹514.00`
  - Overhead Resistance (`₹530.00 > ₹514.00`) -> Realistic Net Reward `>= 1.50R` PASS.
- **Integer Sizing (`Equity ₹3,00,000`, default risk `0.35% = ₹1,050`):**
  - Risk-budget cap (`<= ₹1,050` including modeled round-trip costs & exit slippage), 30% single-position cap (`<= ₹90,000`), 75% deployment / 25% cash reserve, and volume liquidity caps produce exact integer shares strictly respecting `planned_risk_inr <= ₹1,050.00` and `planned_capital_inr <= ₹90,000.00`.

---

## 5. Worked Examples — Rejected Plans (Exact Failure Codes & Observed Values)
Verified in `test_phase5_trading.py`:
1. **No-Chase Rejection (`SKIP_NO_CHASE` / `ENTRY_TOO_FAR_ABOVE_BREAKOUT`):** Breakout `₹500.00`, post-trigger open `₹510.10` (`+2.02% > 2.00%` threshold) -> rejected; plan transitions to `SKIP_NO_CHASE`.
2. **Overhead Resistance Rejection (`INSUFFICIENT_REWARD_TO_RESISTANCE`):** Entry `₹504.00`, stop `₹499.00` (`R = ₹5.00`), overhead resistance `₹509.00` -> realistic net reward `< 1.00R < 1.50R` minimum -> rejected (`NO_TRADE_RISK_REWARD`).
3. **Stop Distance Bounds (`NO_TRADE_STOP_DISTANCE`):** Entry `₹513.00`, stop `₹499.00` (`2.73% > 2.50%` max) AND Entry `₹500.50`, stop `₹499.00` (`0.30% < 0.35%` min) -> both rejected without ever widening or shifting the structural stop.
4. **Entry Cutoff (`ENTRY_CUTOFF_PASSED`):** Trigger bar ending `14:45 IST` (`> 14:30 IST` cutoff) -> rejected.
5. **Phase 4 Upstream Block (`INELIGIBLE_UPSTREAM`):** High-scoring Phase 3 stock marked `BLOCKED_NEW_LONG` by Phase 4 -> rejected at plan generation (`NO_TRADE`), zero entry monitoring permitted.

---

## 6. Worked Example — Full Paper Trade Lifecycle (Partial T1 + Full T2)
Verified in `test_phase5_exits_gap_stop_ambiguity_circuit_partial_and_5_session_holidays` (`TRGT01`):
- **Entry (`2026-11-20 09:45 IST`):** `100 sh` filled at `₹504.00` (ref `₹503.75`, slippage `₹0.25/sh`, `NEXT_15M_OPEN_APPROX`, `ESTIMATED_COSTS / NEEDS_VERIFICATION`), active structural stop `₹499.00`, `T1 = ₹511.50`, `T2 = ₹514.00`, `max_exit_session = 2026-11-27` (5 NSE sessions skipping weekend & NSE holiday `2026-11-24`).
- **T1 Partial Exit (`2026-11-23 11:00 IST`, bar high `₹512.00 >= ₹511.50`):** Exits **50 shares** (`50%`), remaining `open_qty = 50`, status `PARTIALLY_EXITED`, **active stop remains `₹499.00`** (no auto-breakeven).
- **T2 Final Exit (`2026-11-25 11:00 IST`, bar high `₹515.00 >= ₹514.00`):** Exits remaining **50 shares**, `open_qty = 0`, status `CLOSED_TARGET_2`, all buy/sell brokerage, STT, NSE txn, SEBI, GST, stamp, DP charges & adverse slippage deducted to produce positive `realized_net_pnl_inr` in immutable `trading_paper_exits` & `trading_paper_fills`.
- **Single-Share Edge Case (`ONE001`, `qty = 1`):** `target_2 = None`; exits `100%` (1 share) cleanly at `T1` (`CLOSED_TARGET_1`).

---

## 7. Simultaneous Multi-Worker Portfolio Limit Verification
Verified in `test_phase5_end_to_end_integration_concurrent_reservations_crash_db_and_apis`:
- Launched **2 concurrent threads** simultaneously competing to enter two stocks in the **same sector (`Information Technology`)** (`LEAD_A1` and `LEAD_A2`, violating `max_positions_per_sector = 1`).
- **Measured Result:** Atomic serialized DB reservation (`reserve_portfolio_slot_atomic`) allowed **exactly 1 fill** and rejected the second worker deterministically with `SECTOR_EXPOSURE_LIMIT` / `PORTFOLIO_RESERVATION_CONFLICT`.
- Additional verified caps: Pairwise 60D correlation `r = 0.99 >= 0.85` (50 observations) blocked entry with `CORRELATION_LIMIT`; simulated DB outage raised `PortfolioDatabaseUnavailableError` with **0 in-memory fills created**; simulated crash after trigger before fill resumed cleanly with **exactly 1 `TradingPaperPosition` and 1 `TradingPaperFill`**.

---

## 8. Gap-Through-Stop, Same-Bar Ambiguity & Circuit-Lock Results
Verified in `test_phase5_exits_gap_stop_ambiguity_circuit_partial_and_5_session_holidays`:
- **Same-Bar Stop + Target Collision (`AMBIG1`, Open `505`, High `520 >= T1/T2`, Low `498 <= Stop 499`):** Resolved conservatively as `CLOSED_STOP_LOSS` with `ohlc_ambiguity_stop_first = True`.
- **Gap-Through-Stop (`GAPST1`, Open `₹488.00 < Stop ₹499.00`):** Filled at `₹488.00` less adverse slippage (`< ₹488.00`, NEVER at `₹499.00`), flagged `gap_through_stop = True`.
- **Lower-Circuit Lock (`CIRC01`, `is_lower_circuit_or_halted = True`):** Returned `EXIT_BLOCKED_MARKET`, retained `open_qty = 100` unchanged, and kept position risk counted in portfolio limits.
- **Failed Daily Breakout (`FAILBK`, daily close `₹499.50 < breakout ₹500.00`, still above stop `₹499.00`):** Exited at session close as `CLOSED_FAILED_BREAKOUT` (exit-only, never short).
- **5-Completed-Session Time Exit (`TIME05`):** Entry `2026-11-20` -> exited `2026-11-27` (`holding_session_count = 5`, skipping weekend & NSE holiday `2026-11-24`); replaying the exit bar created **0 duplicate exit rows**.

---

## 9. Historical Replay & Execution Sensitivity Results
Verified in `test_phase5_historical_replay_no_lookahead_and_slippage_sensitivity` (deterministic synthetic fixture across 6 setups, 5 filled, 1 gap-through-stop, strict no-lookahead check verifying mutated future bars do not alter decisions):

| Scenario | Slippage Multiplier | Costs Enabled | Filled Setups | Gap-Through-Stops | Simulated Net P&L (INR) |
|---|---:|---|---:|---:|---:|
| No-Cost Diagnostic | `0.0x` | No | `5` | `1` | `-1,948.65` |
| Baseline (`1.0x`) | `1.0x` | Yes (`ESTIMATED_COSTS`) | `5` | `1` | `-3,135.82` |
| Stressed (`1.5x`) | `1.5x` | Yes (`ESTIMATED_COSTS`) | `5` | `1` | `-3,231.69` |
| Severe (`2.0x`) | `2.0x` | Yes (`ESTIMATED_COSTS`) | `5` | `1` | `-3,314.81` |

> **Mandatory Sample-Size Honesty:** This deterministic 6-setup synthetic replay verifies no-lookahead determinism, cost degradation monotonicity (`no_cost > 1.0x > 1.5x > 2.0x`), and gap-through-stop accounting ONLY. **A sample size `< 100` setups cannot and does not validate live market profitability.**

---

## 10. Test Commands & Actual Pass/Fail Counts
1. **Phase 5 Comprehensive Suite (`backend/tests/test_phase5_trading.py`):**
   - Command: `$env:TEMP='D:\Temp'; $env:TMP='D:\Temp'; & backend\.venv\Scripts\python.exe -m pytest -o pythonpath=backend backend\tests\test_phase5_trading.py -v -s`
   - Result: **7 passed, 0 failed** (`6.61s`).
2. **Frontend Production Build:**
   - Command: `$env:TEMP='D:\Temp'; $env:TMP='D:\Temp'; npm --prefix frontend run build`
   - Result: **0 TypeScript errors**, built cleanly (`✓ 1604 modules transformed`, `4.56s`).
3. **Full Backend Regression Suite (`backend/tests/`):**
   - Command: `$env:TEMP='D:\Temp'; $env:TMP='D:\Temp'; & backend\.venv\Scripts\python.exe -m pytest -o pythonpath=backend backend\tests -q`
   - Result: **336 passed, 4 pre-existing unrelated failures, 0 new regressions** (`375.82s`). The 4 pre-existing failures are unchanged from pre-Phase-4/5 baseline: 3 PostgreSQL live-connection tests in `test_reliability_and_performance.py` (local PG `127.0.0.1:5434` stopped) and 1 legacy demo-chart test (`test_swing_regression.py::test_demo_chart_history_matches_backtest_candles_across_windows`).

---

## 11. Operational Runbook Reference
Complete operational SOP (start/stop monitor, global pause/resume modes, crash recovery, stale feed, DB outage fail-closed behavior, cost-schedule verification, immutable paper reset policy, and Migration v9 rollback) is documented in `docs/nse_swing/phase5_operations_runbook.md`.

---

## 12. Explicit Live-Order Non-Existence Statement
Inspected all mounted OpenAPI routes (`fastapi_app.openapi()["paths"].keys()`) in `test_phase5_config_scope_guards_and_zero_live_broker_paths`:
- **0 live broker order placement, modification, cancellation, or fund routes exist** under `/api/trading` or anywhere in Phase 5.
- Every `/api/trading/*` response returns `paper_trading_only: true`, `live_order_execution_enabled: false`, and `broker_order_api_enabled: false`.
- Frontend displays a persistent **`PAPER TRADING — NO REAL ORDERS`** banner and uses neutral plan statuses (`WAITING`, `NO TRADE`, `TRIGGER CONFIRMED (PAPER)`, `OPEN PAPER POSITION`) and confirmed **`Close paper position`** controls only.

---

## 13. Acceptance Checklist Verdict (Section 19.4) & Remaining Blockers
- **All 17 Section 19.4 Acceptance Items:** **PASS** in automated verification (paper-only isolation, Phase 3/4 gated plan creation, reason ledger, ORB/VWAP/STOD_RVOL/no-chase/cutoff, zero ATR/pullback/candlestick/volatility strategies, structural stop & 0.35%–2.50% bounds, net R `>= 1.50R`, 0.35%/0.50% risk & portfolio caps, versioned `ESTIMATED_COSTS`, conservative idempotent fills/exits, `STOP_FIRST`, 5-session holiday clock, pause/stale/DB-outage/crash recovery, immutable net-P&L journal, frontend build & regression preservation).
- **Remaining Operational Prerequisites Before Production Paper-Run:**
  1. Replace default `ESTIMATED_COSTS / NEEDS_VERIFICATION` cost schedule row with broker-verified contract-note rates (`verification_status='VERIFIED'`).
  2. Connect live Phase 1 intraday 1m/15m quote/bar feeds & live Phase 4 official NSE/BSE sources (currently `NOT_CONFIGURED` / fixture-verified).
  3. Start PostgreSQL service if deploying against PostgreSQL instead of the SQLite local dev database.
