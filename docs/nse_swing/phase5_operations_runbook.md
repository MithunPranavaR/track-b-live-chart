# Phase 5 — Conditional Trade Planning & Paper-Trading Engine Operations Runbook

## 1. Mandatory Safety Declaration
**PHASE 5 IS STRICTLY PAPER-TRADING SIMULATION ONLY.**
- `paper_trading_only: true`
- `live_order_execution_enabled: false`
- `broker_order_api_enabled: false`
- There are **ZERO** live broker order submission, order modification, order cancellation, or fund transfer code paths or API routes anywhere in `backend/app/trading/` or `frontend/src/components/nse_swing/Phase5PaperTradingView.tsx`.
- Config validation (`load_phase5_config()`) hard-fails on startup if any safety switch (`live_order_execution_enabled`, `broker_order_api_enabled`, `use_atr_stops`, `allow_pullback_entries`, `allow_short_selling`, `allow_averaging_down`, `allow_widening_stop`) is set to `true` or if `hard_max_risk_per_trade_pct > 0.50` / `max_open_portfolio_risk_pct > 1.00`.

---

## 2. Clean-Environment Setup & Migrations
1. Apply database migrations (`009_phase5_trading_tables`, creating all 12 `trading_*` tables with `Numeric`/`Decimal` monetary precision):
   ```powershell
   $env:TEMP='D:\Temp'; $env:TMP='D:\Temp'
   & backend\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'backend'); from app.services.nse_swing.cli import main; raise SystemExit(main(['migrate']))"
   ```
2. Verify cost schedule status via `GET /api/trading/portfolio`:
   - Default seeded schedule is `NSE_EQUITY_DELIVERY_EST_V1` labelled `ESTIMATED_COSTS` / `NEEDS_VERIFICATION`.
   - Before treating simulated net P&L as production-calibrated, insert a broker-verified effective-dated row into `trading_cost_schedules` with `verification_status='VERIFIED'` and exact contract-note rates (brokerage, STT, NSE transaction fee, SEBI fee, GST, stamp duty, DP charges).

---

## 3. Daily IST Operating Workflow (Start / Stop Monitor)
### 3.1 Post-Close Plan Generation (18:30 IST, Session T -> Target Session T+1)
Generate immutable conditional trade plans from persisted Phase 3 (`TRADE_CANDIDATE`) & Phase 4 (`CLEARED` / `CLEARED_WITH_CAUTION`) snapshots:
```powershell
$env:TEMP='D:\Temp'; $env:TMP='D:\Temp'
& backend\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'backend'); from app.services.nse_swing.cli import main; raise SystemExit(main(['plans', '--session', 'YYYY-MM-DD']))"
```
Or via authenticated API:
```powershell
curl -X POST "http://127.0.0.1:8000/api/trading/plans/generate?session_date=YYYY-MM-DD" -H "X-Paper-Actor: OPS_SCHEDULER" -H "X-Admin-Token: <token>"
```
- **Idempotency**: Re-running with identical Phase 3/4 snapshots & config hash returns existing plans without creating duplicates.
- **Upstream Supersession**: If Phase 3/4 outputs change (e.g., breakout level changes or an overnight event shifts clearance), existing pre-entry plans transition to `CANCELLED_UPSTREAM_CHANGE` and a new linked replacement snapshot is created.

### 3.2 Pre-Open Revalidation & Monitor Start (09:00 – 09:14 IST)
1. Revalidate each `PLANNED_FOR_NEXT_SESSION` plan (`POST /api/trading/plans/{plan_id}/revalidate`) against current market regime, feed health, overnight Phase 4 clearance, surveillance restrictions, and price-band limits. Valid plans advance to `WAITING_FOR_OPENING_RANGE`.
2. Start / recover session monitor:
   ```powershell
   curl -X POST "http://127.0.0.1:8000/api/trading/sessions/YYYY-MM-DD/start-monitor" -H "X-Paper-Actor: OPS_SCHEDULER" -H "X-Admin-Token: <token>"
   ```
3. Check session health: `GET /api/trading/sessions/YYYY-MM-DD/health`.

### 3.3 Intraday Evaluation Windows (09:15 – 15:30 IST)
- **09:15 – 09:30 IST**: Opening Range formation (`ORH`, `ORL`, volume). Zero triggers permitted before 09:30 IST completion.
- **09:30 – 14:30 IST**: Completed 15-minute bar evaluation (`entry_trigger = max(ORH + tick, breakout_level + tick)`, session VWAP with strict `<= decision_time` provenance, `STOD_RVOL >= 1.20` with `>= 15` historical observations excluding today, no-chase `<= 2.0%` above breakout & `<= 3.0%` gap, structural stop `0.35%–2.50%`, realistic net R `>= 1.50R`, atomic DB portfolio reservation).
- **After 14:30 IST**: No new paper entries allowed (`ENTRY_CUTOFF_PASSED`).
- **09:15 – 15:30 IST**: Open paper position monitoring — structural stop-loss (with gap-through-stop & conservative `STOP_FIRST` same-bar OHLC resolution), T1 50% partial exit at `1.5R` (100% if `qty < 2`, no automatic breakeven move), T2 full exit at `2.0R`, failed daily breakout exit at close (exit-only, never short), and 5-completed-NSE-session time exit (skipping weekends and NSE holidays).

---

## 4. Global Pause / Kill-Switch & Resume Procedures
Use `POST /api/trading/control/mode` (or the **Pause / Mode Control** modal in the Phase 5 UI) with mandatory `X-Paper-Actor` and `reason`:

| Mode | Effect on New Paper Entries | Effect on Open Paper Positions |
|---|---|---|
| `RUNNING` | Allowed (subject to all gates & caps) | Active monitoring & simulated exits |
| `PAUSE_NEW_ENTRIES` | **BLOCKED** (`MANUAL_ENTRY_PAUSE`) | Exits & stops remain actively monitored |
| `PAUSE_ALL_SIMULATION` | **BLOCKED** | All simulation halted; marks flagged `STALE` |
| `DATA_DEGRADED` | **BLOCKED** | Marks flagged `STALE`; exit evaluation fails safe |
| `RESUME_PENDING` | **BLOCKED** until feed verified healthy | Transition staging state before `RUNNING` |

**Safe Resume Rule**: Attempting to switch back to `RUNNING` while `feed_healthy: false` is rejected (`400 Bad Request`) by the control service. Always verify feed health and reconcile open positions before resuming `RUNNING`.

---

## 5. Incident Response Runbooks

### 5.1 Stale / Degraded Market Data Feed
1. Switch monitor mode to `DATA_DEGRADED` (`feed_healthy: false`).
2. All new entries block immediately (`DATA_STALE` / `MANUAL_ENTRY_PAUSE`).
3. Open paper positions display `mark_freshness_status: STALE` in `/api/trading/paper/positions` and the UI; unrealized P&L is visibly flagged stale and never silently presented as live.
4. Once feed watermarks recover, verify opening range / bar completeness and switch back to `RUNNING` (`feed_healthy: true`).

### 5.2 Database Outage / Unavailability
- **Strict Fail-Closed Policy**: `PortfolioDatabaseUnavailableError` is raised immediately whenever the database is unreachable during reservation or fill persistence.
- **Zero In-Memory Fallback**: Phase 5 NEVER opens paper positions in memory when the DB is down, preventing untracked risk or split-brain portfolio state.
- **Recovery**: Restore DB connectivity, confirm `trading_portfolio_reservations` has no orphaned expired locks (reservations expire automatically via `expires_at`), and run `POST /api/trading/sessions/{date}/start-monitor` to inspect state.

### 5.3 Worker Crash & Deterministic Replay Recovery
- **Crash after trigger, before fill**: Re-running `process_plan_trigger_and_fill()` checks `TradingPaperPosition` by `source_plan_id` and `TradingPaperFill` by `idempotency_key`. If no position exists yet, it cleanly completes the atomic reservation and single fill; if the position already exists, it returns `idempotent_reused: true` with zero duplicate fills or reservations.
- **Crash during exit**: `TradingPaperExit` enforces a unique `idempotency_key` (`exit:{position_id}:{reason}:{session}`). Replaying the same exit bar returns `duplicate_ignored: true` with zero double-counting of realized P&L.

### 5.4 Lower-Circuit / Locked Market (`EXIT_BLOCKED_MARKET`)
- When a position hits a lower-circuit bar (`lower_circuit_locked: true` or `high == low` locked with zero liquidity), the exit engine marks `exitability_status = EXIT_BLOCKED_MARKET` and **retains `open_qty` unchanged** (never fabricating an impossible exit fill).
- Portfolio risk calculations continue counting the position's open risk and slot until an unlocked exit bar executes on a subsequent bar/session.

### 5.5 Manual Paper Position Close
- Allowed ONLY via `POST /api/trading/paper/positions/{position_id}/close` (UI button explicitly labelled **`Close paper position`** — never "Sell").
- Requires authenticated actor (`X-Paper-Actor`), positive simulated `mark_price`, and explicit `reason` (min 3 chars). Recorded immutably as `MANUAL_PAPER_CLOSE` in `trading_paper_exits` and `trading_state_events`.

---

## 6. Paper Account Reset Policy
- **Immutable Ledger Rule**: Closed `trading_paper_positions`, `trading_paper_fills`, `trading_paper_exits`, and `trading_state_events` MUST NEVER be mutated in place or silently deleted to hide losing trades.
- To start a new paper testing epoch cleanly:
  1. Archive or export the existing `trading_*` tables for historical audit.
  2. Pause the monitor (`PAUSE_ALL_SIMULATION`), ensure zero open positions remain, and update `reference_capital_inr` / epoch configuration in a versioned config change or isolated database schema rather than deleting closed ledger records.

---

## 7. Rollback Notes (Migration `009_phase5_trading_tables`)
Migration `009_phase5_trading_tables` is strictly additive (12 new `trading_*` tables) and preserves all Phase 1–4, Track B, and Options Lab tables unchanged.
To roll back Phase 5 tables in a maintenance window:
```sql
DROP TABLE IF EXISTS trading_monitor_control;
DROP TABLE IF EXISTS trading_state_events;
DROP TABLE IF EXISTS trading_cost_schedules;
DROP TABLE IF EXISTS trading_portfolio_reservations;
DROP TABLE IF EXISTS trading_portfolio_snapshots;
DROP TABLE IF EXISTS trading_paper_exits;
DROP TABLE IF EXISTS trading_paper_fills;
DROP TABLE IF EXISTS trading_paper_positions;
DROP TABLE IF EXISTS trading_trigger_evaluations;
DROP TABLE IF EXISTS trading_opening_ranges;
DROP TABLE IF EXISTS trading_plan_gate_results;
DROP TABLE IF EXISTS trading_plan_snapshots;
DELETE FROM nse_swing_schema_migrations WHERE version = 9;
```
