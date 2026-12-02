# Phase 2 — Calculation & Operations Runbook

## 1. Architecture & Persistence (Migration v6)

Migration `006_phase2_market_features_tables` in `backend/app/storage/database.py` creates 11 dedicated Phase 2 tables without modifying any existing Track B or Phase 1 table:

1. `feature_definition_registry`
2. `feature_calculation_runs`
3. `feature_run_checkpoints`
4. `stock_daily_feature_snapshots`
5. `index_daily_feature_snapshots`
6. `market_breadth_snapshots`
7. `market_regime_snapshots`
8. `peer_basket_snapshots`
9. `stock_intraday_feature_snapshots`
10. `support_resistance_reference_levels`
11. `feature_quality_ledger`

### Rollback Plan for Migration v6
Drop only the 11 Phase 2 tables in reverse dependency order (`feature_quality_ledger`, `support_resistance_reference_levels`, `stock_intraday_feature_snapshots`, `peer_basket_snapshots`, `market_regime_snapshots`, `market_breadth_snapshots`, `index_daily_feature_snapshots`, `stock_daily_feature_snapshots`, `feature_run_checkpoints`, `feature_calculation_runs`, `feature_definition_registry`) and remove version `6` from `schema_migrations`. Zero Phase 1 or Track B tables are altered.

## 2. CLI Operations

```powershell
# Verify and apply migrations v5 (Phase 1), v6 (Phase 2), and v7 (Phase 3)
python -m app.services.nse_swing.cli migrate

# Phase 1 backfill with corrected 300-session default (>= 253 required for 252D highs)
python -m app.services.nse_swing.cli backfill --sessions 300 --delivery-days 25

# Phase 2 EOD Feature Engine run for latest completed NSE trading session
python -m app.services.nse_swing.cli features

# Phase 2 deterministic replay for a specific trading session (creates new data_revision)
python -m app.services.nse_swing.cli features --date 2026-11-20 --force-new --replay-reason "CORRECTION_REPLAY"
```

## 3. Idempotency, Revision Lineage & Worker Recovery

- **Idempotency:** `MarketFeatureEngineService.run_for_session` hashes Phase 1 membership snapshots, stock bars, index bars, and delivery watermarks. Re-running identical inputs returns `idempotent_reused: true` with zero duplicate snapshots.
- **Source-Correction Replay:** `replay_from_correction(earliest_changed_session, latest_session)` replays every trading day in sequence, increments `data_revision`, marks the prior revision `is_active = false`, and preserves all historical audited rows immutably.
- **Worker Crash / Restart Recovery:** Persistence runs in bounded checkpointed batches (`FeatureRunCheckpoint`). If a worker fails mid-batch, the run stays `PARTIAL` (never `COMPLETED`) and resumes cleanly via `resume_run_id` skipping already-completed partitions without duplicating rows.
- **Per-Stock Error Isolation:** Any exception inside one stock is isolated, recorded to `feature_quality_ledger`, persists an `INVALID_INPUT` row for that stock, and marks the run `PARTIAL` rather than aborting the universe.
- **Exchange Calendar Guard:** Non-trading days (weekends/NSE holidays) return `status: NO_TRADING_SESSION` and never fabricate feature rows.

## 4. Read-Only HTTP API Endpoints (Section 19)

All `GET` routes read persisted snapshots exclusively and never run synchronous full-universe calculations:
- `GET /api/market-features/latest` and `/api/market-features/{session_date}`
- `GET /api/market-breadth/latest`
- `GET /api/market-regime/latest`
- `GET /api/index-features/{index_code}/latest` and `/api/index-features/{index_code}?from=&to=`
- `GET /api/stocks/{security_id}/features/latest` and `/api/stocks/{security_id}/features?from=&to=`
- `GET /api/stocks/{security_id}/levels/latest`
- `GET /api/stocks/{security_id}/intraday-features/latest`
- `GET /api/feature-runs/latest`, `/api/feature-runs/{run_id}`, `/api/feature-runs/{run_id}/coverage`
- `GET /api/feature-registry`
- `POST /api/feature-runs/{session_date}/replay` (admin-token protected, asynchronous background executor)
