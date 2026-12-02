# Phase 1 Operational Runbook — NSE Swing-Trading Stock Selection Engine

## 1. Architecture & Isolation Overview
The **NSE Index-Union Swing-Trading Engine** (`nse_index_union_breakout_momentum` v1.0.0) runs completely isolated from existing Market Charts, Strategy Lab, Backtesting, Options Lab, Robustness Lab, and legacy `/api/swing` endpoints:

- **Database Schema**: 21 isolated `nse_swing_*` tables in PostgreSQL (`migration v5: 005_nse_swing_engine_tables` in `backend/app/storage/database.py`).
- **Configuration**: Strategy scope-locked YAML at `backend/config/nse_swing_strategy_config.yaml` + non-secret ingestion settings in `backend/.env` (template in `backend/.env.example`).
- **Scheduler / Worker Strategy**: Uses a lightweight bounded `ThreadPoolExecutor` (`_BG_EXECUTOR`, `_SCAN_EXECUTOR`) paired with **durable PostgreSQL leases** (`nse_swing_scheduler_leases`) and **per-task checkpoints** (`nse_swing_ingestion_tasks`). This avoids adding Redis/Celery infrastructure while still preventing duplicate concurrent runs across multiple FastAPI replicas and guaranteeing crash recovery.
- **Security**: Read-only broker access (`UpstoxMarketDataAdapter` has zero order placement/modification/cancellation methods). Broker credentials remain exclusively in backend `.env`, never in `VITE_*` variables, API responses, or logs.

---

## 2. Environment Setup
Ensure the following environment variables are configured in `backend/.env` (never commit `.env` to git):

```dotenv
DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5434/marketlab
UPSTOX_ACCESS_TOKEN=<backend-only-secret>

# Phase 1 Ingestion Settings
INGESTION_DATABASE_REQUIRED=true
INGESTION_ENABLED=true
INGESTION_MAX_WORKERS=4
INGESTION_BATCH_SIZE=40
INGESTION_REQUEST_TIMEOUT_SECONDS=15
INGESTION_MAX_RETRIES=3
INGESTION_BACKFILL_SESSIONS=250
INGESTION_MINIMUM_HISTORY_SESSIONS=200
INGESTION_RECENT_OVERLAP_SESSIONS=3
INGESTION_EOD_START_IST=15:45
INGESTION_EOD_CUTOFF_IST=21:00
INGESTION_ADMIN_TOKEN=<optional-admin-header-secret>
```

---

## 3. Database Migration Upgrade & Downgrade

### Upgrade Path
Migrations are automatically applied on FastAPI startup via `initialize_database()`, or explicitly from the workspace root:
```powershell
& backend\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'backend'); from app.storage.database import initialize_database; initialize_database(); print('MIGRATION_OK')"
```
This registers migration `(5, "005_nse_swing_engine_tables")` in `schema_migrations` and creates all 21 `nse_swing_*` tables idempotently without modifying any existing Track B tables.

### Downgrade & Recovery Implications
- Because all 21 tables are isolated under the `nse_swing_*` prefix with zero foreign keys pointing from existing Track B tables into `nse_swing_*`, rolling back the schema will **never** impact Market Charts, Strategy Lab, Backtesting, or Options Lab.
- **Warning**: Dropping `nse_swing_*` tables destroys immutable membership snapshots, historical daily bars, delivery archives, scan ledgers, and paper-trade history. Always run `pg_dump` before any manual rollback:
  ```powershell
  pg_dump -h 127.0.0.1 -p 5434 -U postgres -t "nse_swing_*" marketlab > nse_swing_backup.sql
  ```

---

## 4. Initial Historical Backfill (250+ Sessions)

### Via CLI / Worker Script (Recommended for First Setup)
```powershell
& backend\.venv\Scripts\python.exe -c "
import sys; sys.path.insert(0, 'backend')
from app.storage.database import initialize_database
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.ingestion_orchestrator import IngestionOrchestrator

initialize_database()
orch = IngestionOrchestrator()
td = default_calendar.get_latest_completed_trading_day()
run = orch.create_or_get_run('INITIAL_BACKFILL', td, window_sessions=250)
report = orch.execute_run(run.id, delivery_days=25, include_auxiliary=True)
print(report['status'], report['completed_count'], '/', report['expected_count'])
"
```

### Via API (Asynchronous Background Worker)
```bash
curl -X POST http://127.0.0.1:8000/api/nse-swing/ingestion/runs \
  -H "Content-Type: application/json" \
  -H "X-Admin-Token: <INGESTION_ADMIN_TOKEN>" \
  -d '{"run_type": "INITIAL_BACKFILL", "window_sessions": 250, "delivery_days": 25}'
```
Poll progress via `GET /api/nse-swing/ingestion/runs/{run_id}`.

### Dry-Run Membership Validation
Validate all 10 official Nifty Indices constituent CSVs and view added/removed diffs without modifying active snapshots:
```bash
curl -X POST "http://127.0.0.1:8000/api/nse-swing/ingestion/membership/refresh?dry_run=true" \
  -H "X-Admin-Token: <INGESTION_ADMIN_TOKEN>"
```

---

## 5. Daily Incremental Operation (Post-Close EOD Workflow)
1. **15:45 IST (Post NSE Close)**: Trigger `DAILY_INCREMENTAL` run (`window_sessions=250`, fetches only a 5-session overlap window per stock + 10 indices + NSE `sec_bhavdata_full` delivery + `sec_list.csv` surveillance + `fo_secban.csv` + UDiFF F&O BhavCopy + `bulk.csv`/`block.csv`):
   ```bash
   curl -X POST http://127.0.0.1:8000/api/nse-swing/ingestion/runs \
     -H "Content-Type: application/json" \
     -d '{"run_type": "DAILY_INCREMENTAL", "delivery_days": 3}'
   ```
2. **Non-Trading Days**: If `target_trade_date` is an NSE weekend or official exchange holiday (checked via `NseTradingCalendar`), `DAILY_INCREMENTAL` marks itself `COMPLETED` with an explicit holiday skip note and generates zero false missing-data alarms.
3. **Post-Ingestion Daily Scan**: Trigger full-universe scan via UI (**NSE Swing Engine -> Run Daily Scan**) or `POST /api/nse-swing/scans/run`.

---

## 6. Failure Recovery & Manual Repair

| Failure Mode | System Behavior | Operator Recovery Procedure |
|---|---|---|
| **Upstox Token Expired (`401`/`403`)** | Auth circuit opens immediately (`_auth_broken=True`); run stops as `FAILED` without tight-looping remaining symbols. | Refresh `UPSTOX_ACCESS_TOKEN` in `backend/.env`, restart backend, and re-submit the exact same `run_id` / `idempotency_key` (completed tasks are skipped automatically). |
| **Upstox Rate Limit (`429`)** | Conservative limiter (`6/s · 180/m · 750/30m`) cools down and retries boundedly (`INGESTION_MAX_RETRIES`). Failed stocks are isolated and run ends `PARTIAL`. | Re-run the `PARTIAL` run ID or trigger `MANUAL_REPAIR`; completed symbols are skipped via `nse_swing_ingestion_tasks` checkpoints. |
| **Worker Process Crash Mid-Batch** | In-flight task leases expire (`lease_expires_at` / `reclaim_stale_seconds=300`). | Re-invoke `execute_run(run_id)`; orchestrator reclaims stale `RUNNING` tasks and finishes remaining batches with zero duplicate bars. |
| **Stale Scheduler Lease Stuck** | Duplicate concurrent invocation returns `LEASE_HELD_BY_ANOTHER_WORKER`. | Wait for TTL expiry or inspect `nse_swing_scheduler_leases`; expired leases are reclaimed automatically. |
| **NSE Delivery File Not Yet Published** | Raises `SourceNotPublishedError` (empty `<80` bytes or HTTP 404); logs `SOURCE_FILE_NOT_YET_PUBLISHED` warning and marks run `PARTIAL`. | Re-run `DAILY_INCREMENTAL` after NSE publishes `sec_bhavdata_full_{DDMMYYYY}.csv` (typically 18:00–19:30 IST). |
| **Malformed Delivery or Constituent CSV** | Schema validator raises `SourceSchemaDriftError`; raw file is logged as `QUARANTINED` in `nse_swing_source_files` and prior valid snapshot/data is preserved. | Check `GET /api/nse-swing/ingestion/data-quality`; inspect upstream CSV headers before triggering `MANUAL_REPAIR`. |
| **Drastic Constituent Drop (>40%)** | New snapshot stored with `status='REVIEW_REQUIRED'` and `is_active=False`; previous verified snapshot remains active. | Verify whether NSE genuinely rebalanced the index; inspect `diff_summary_json` on `nse_swing_index_snapshots`. |
| **PostgreSQL Unavailable** | Fails closed with `WAITING_FOR_DATABASE` (`INGESTION_DATABASE_REQUIRED=true`); never reports in-memory fake success. | Restore PostgreSQL (`127.0.0.1:5434/marketlab`), confirm `GET /api/nse-swing/ingestion/health` shows `database_connected: true`, then resume. |
