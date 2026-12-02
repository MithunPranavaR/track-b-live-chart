# Post-Phase-6 Deployment, Data Licensing Register & Operations Runbook (V1 Paper-Only)

**Release Scope:** NSE Cash Equities · Locked 10-Index Union · Long-Only Research, Screening, Backtesting & Paper Trading ONLY  
**Live Order Status:** **PERMANENTLY DISABLED IN V1 (`live_order_execution_enabled: false`, `go_live_order_execution: false`).**

---

## 1. Environment Matrix & Reproducible Deployment Instructions

| Environment | `APP_ENV` | Database Policy | Market Data Mode | Secret / RBAC Policy |
|---|---|---|---|---|
| **Local Dev** | `local` / `development` | PostgreSQL preferred; local SQLite (`marketlab.db`) fallback allowed for offline dev | `demo` (explicitly labelled synthetic) or read-only `upstox` | `.env` git-ignored; `.env.example` contains ZERO secrets |
| **CI / Test** | `test` | Ephemeral PostgreSQL 16 (`docker-compose.yml` / GitHub Actions service) or per-test isolated SQLite | Deterministic fixtures | Ephemeral CI tokens only |
| **Staging** | `staging` | **PostgreSQL MANDATORY** (fail-closed `RuntimeError` if unreachable; NO SQLite fallback) | Read-only sandbox / archive | `RBAC_*_TOKEN` & `BACKUP_ENCRYPTION_KEY` mandatory; ZERO broker order tokens |
| **Production-Like Paper** | `production-like-paper` | **PostgreSQL 16 MANDATORY** with encrypted backups + WAL/PITR | Entitled read-only feeds ONLY | Separate read-only tokens; RBAC enforced on all mutations; ZERO broker order credentials provisioned |

### Clean-Environment Deployment Steps
1. Copy `.env.example` to `backend/.env` and populate server-side secrets (`DATABASE_URL`, `RBAC_ADMIN_TOKEN`, `RBAC_APPROVER_TOKEN`, `RBAC_OPERATOR_TOKEN`, `RBAC_ANALYST_TOKEN`, `BACKUP_ENCRYPTION_KEY`, and read-only `UPSTOX_ACCESS_TOKEN` if entitled). **Never set any `VITE_*` secret.**
2. Start PostgreSQL 16 (`docker compose up -d db` or managed PostgreSQL 16 instance).
3. Apply database migrations (`v1`–`v10`):
   ```powershell
   & backend\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'backend'); from app.services.nse_swing.cli import main; raise SystemExit(main(['migrate']))"
   ```
4. Run static security, secret & zero-live-order verification:
   ```powershell
   & backend\.venv\Scripts\python.exe backend\scripts\security_and_scope_scan.py
   ```
5. Build frontend static assets:
   ```powershell
   npm --prefix frontend run build
   ```
6. Start backend API (`uvicorn app.main:app --host 127.0.0.1 --port 8000`) and verify readiness:
   - `GET /api/v1/system/health` -> verify `app_alive: true`, `database_ready: true`, `paper_trading_only: true`, `live_order_execution_enabled: false`.
7. Execute pre-release encrypted backup & restore drill:
   ```powershell
   & backend\.venv\Scripts\python.exe backend\scripts\backup_restore_drill.py --self-test
   ```

---

## 2. Data Provider & Source Licensing Register (REL-019)

> **Policy:** Public website accessibility does NOT imply automated collection, caching, display, or commercial redistribution rights. Every source below tracks explicit entitlement status; unentitled feeds remain `NOT_CONFIGURED` / `PENDING_ENTITLEMENT` and propagate honest `DATA_INCOMPLETE` states rather than fabricated data.

| `source_id` | Owner | Data Domain | Official URL | Entitlement Status | Permitted Use / Redistribution | App Rate Limit | Retention & Freshness SLA | Fallback | Status |
|---|---|---|---|---|---|---|---|---|---|
| `UPSTOX_READONLY_MARKET_DATA` | Upstox | Historical OHLCV, intraday candles, quotes, option chain | `https://api.upstox.com` | Read-only Analytics Token (NO order scope) | Internal research/charting; no public redistribution | 3 req/s · 180/m · 750/30m | Session cache + Postgres; 15m intraday SLA | None (fail-closed `DATA_STALE`) | `CONFIGURED_LOCAL_ONLY` |
| `NSE_INDEX_CONSTITUENTS` | NSE Indices | 10-index constituent snapshots | `https://www.niftyindices.com` | Pending official data agreement | Internal point-in-time membership snapshots only | 1 req/s | Effective-dated immutable snapshots; daily pre-open | Approved archive import | `PENDING_ENTITLEMENT` |
| `NSE_BHAVCOPY_DELIVERY` | NSE India | Daily cash OHLCV & delivery qty/% | `https://www.nseindia.com/all-reports` | Public archive / pending commercial terms | Internal EOD verification; no redistribution | 1 req/s | Immutable daily bars; 18:30 IST finality | Upstox OHLCV (delivery remains `DATA_INCOMPLETE`) | `PENDING_ENTITLEMENT` |
| `NSE_ANNOUNCEMENTS` | NSE India | Corporate announcements & filings | `https://www.nseindia.com/companies-listing/corporate-filings-announcements` | Requires official feed/access | Metadata + citation link only | 1 req/s | Checksummed raw metadata; 30m SLA | BSE cross-exchange filing | `NOT_CONFIGURED` |
| `BSE_CORPORATE_FILINGS` | BSE India | Independent exchange disclosures | `https://www.bseindia.com/corporates/ann.html` | Requires official feed/access | Metadata + citation link only | 1 req/s | Cross-exchange dedupe cluster; 30m SLA | NSE announcements | `NOT_CONFIGURED` |
| `NSE_FINANCIAL_RESULTS` | NSE India | Quarterly results & filing calendar | `https://www.nseindia.com/companies-listing/corporate-filings-financial-results` | Requires official feed/access | Internal 5-session blackout enforcement | 1 req/s | Revision-chained; 60m SLA | None (`DATA_INCOMPLETE` if missing) | `NOT_CONFIGURED` |
| `NSE_BOARD_MEETINGS` | NSE India | Board meeting notices & agendas | `https://www.nseindia.com/companies-listing/corporate-filings-event-calendar` | Requires official feed/access | Internal clearance check | 1 req/s | Revision-chained; 60m SLA | None (`DATA_INCOMPLETE` if missing) | `NOT_CONFIGURED` |
| `NSE_CORPORATE_ACTIONS` | NSE India | Dividends, splits, bonuses, mergers | `https://www.nseindia.com/companies-listing/corporate-filings-actions` | Requires official feed/access | Adjustment factor & ex-date audit | 1 req/s | Immutable corporate-action ledger; 60m SLA | None | `NOT_CONFIGURED` |
| `NSE_FO_UDIFF_BHAVCOPY` | NSE India | Stock futures close, OI, expiry, lot size | `https://www.nseindia.com/all-reports-derivatives` | Official public archive / pending terms | Internal F&O quadrant & basis context | 1 req/s | Daily EOD archive; 19:00 IST finality | None (F&O-eligible missing stays `DATA_INCOMPLETE`) | `NOT_CONFIGURED` |
| `NSE_OPTION_CHAIN` | NSE India | Single-expiry stock option OI & PCR | `https://www.nseindia.com/option-chain` | Requires official feed/access | Internal ATM±5 OI context only | 0.5 req/s | Snapshot timestamped; 60m SLA | Optional context | `NOT_CONFIGURED` |
| `NSE_MWPL_BAN_LIST` | NSE India | MWPL utilization & F&O ban list | `https://www.nseindia.com/all-reports-derivatives` | Official public archive / pending terms | `DERIVATIVES_ONLY` warning (never blocks cash equity alone) | 1 req/s | Daily pre-open effective date | None | `NOT_CONFIGURED` |
| `NSE_FO_PARTICIPANT_OI` | NSE India | FII/DII/Pro/Client derivatives OI | `https://www.nseindia.com/all-reports-derivatives` | Official public archive / pending terms | `MARKET_WIDE_ONLY` (0 individual stock score points) | 1 req/s | Daily EOD; 19:30 IST | Optional market context | `NOT_CONFIGURED` |
| `NSE_BULK_BLOCK_DEALS` | NSE India | Exchange bulk & block deal disclosures | `https://www.nseindia.com/report-detail/display-bulk-and-block-deals` | Official public archive / pending terms | Verbatim counterparty names only; no intent inference | 1 req/s | Revision-chained; 19:00 IST | None | `NOT_CONFIGURED` |
| `LICENSED_SECONDARY_NEWS` | Licensed Vendor | Verified financial news metadata | Vendor-specific | `LICENSED_METADATA_ONLY_NO_REDISTRIBUTION` | `redistribution_allowed: false` (link + short citation only) | Per contract | Metadata only; 15m SLA | Primary exchange filings | `NOT_CONFIGURED` |

---

## 3. Daily Operator Checklist (IST)

### Pre-Open (`08:15 – 09:10 IST`)
- [ ] Verify today is a valid NSE trading session (check exchange calendar & special sessions).
- [ ] Verify `GET /api/v1/system/health` (`database_ready: true`, `open_critical_alerts: 0`, `live_order_execution_enabled: false`).
- [ ] Confirm read-only market-data entitlements valid and zero live broker order credentials exist.
- [ ] Confirm 10-index constituent snapshots & surveillance/MWPL restrictions are current.
- [ ] Review open paper positions (`GET /api/v1/paper/positions?status=OPEN`) and any `EXIT_BLOCKED_MARKET` or stale marks.
- [ ] Review overnight corporate announcements / calendar blackouts (`GET /api/v1/data/health`).
- [ ] Confirm global paper monitor mode (`RUNNING` or intentionally `PAUSE_NEW_ENTRIES`).

### Post-Close (`16:00 – 19:00 IST`)
- [ ] Confirm mandatory source finality before invoking `daily-run` (if sources are not final, run stays `WAITING_FOR_SOURCE`).
- [ ] Execute E2E workflow (`cli.py daily-run --date YYYY-MM-DD` or `POST /api/v1/scans/run`).
- [ ] Inspect `terminal_coverage_pct` (`100%`) AND `data_completeness_pct` separately (`GET /api/v1/scans/{run_id}`).
- [ ] Triage any `FAILED_RETRYABLE` or `DEAD_LETTER` partitions; retry ONLY via `POST /api/v1/scans/{run_id}/retry-failed-partitions`.
- [ ] Review market regime, candidate rankings, **rejected & data-incomplete ledgers**, and next-session conditional plans.
- [ ] Export reproducible daily scan CSV (`GET /api/v1/scans/{run_id}/export.csv`) and verify immutable audit log (`GET /api/v1/audit`).

---

## 4. Incident Response Playbooks

| Incident | Immediate Action | Recovery & Audit Rule |
|---|---|---|
| **A. Data source unavailable / stale** | Switch paper monitor to `DATA_DEGRADED` (`POST /api/v1/paper/control/pause`). Never substitute zeros or silent fallback data. | Verify source recovery; re-run or create superseding snapshot; resume via `POST /api/v1/paper/control/resume` (`feed_healthy: true`). |
| **B. Database unavailable / ledger mismatch** | New paper fills block automatically (`PortfolioDatabaseUnavailableError`, zero in-memory fallback). Pause monitor immediately. | Restore via encrypted backup (`backup_restore_drill.py` procedure); reconcile plan/fill/exit IDs & cash ledger before resuming. |
| **C. Duplicate plan / fill / exit detected** | Treat as `CRITICAL`; pause new paper entries immediately. | Inspect `idempotency_key` & `platform_audit_events`; never delete raw rows — record compensating audited event and add regression test. |
| **D. Risk limit breach / impossible state** | Pause new paper entries; never widen stops or average down. | Recompute from immutable snapshots using Decimal arithmetic; resume only after independent sign-off. |
| **E. Security incident / secret exposure** | Rotate affected credential immediately; run `backend/scripts/security_and_scope_scan.py` across repo & `frontend/dist`. | Preserve redacted audit trail; verify zero secrets in logs, DB, frontend bundle, or backups. |

---

## 5. Paper Validation Cadence & Configuration Change Control
- **Weekly Review**: Review `GET /api/v1/paper/portfolio` (`paper_validation`), closed trades, net vs gross P&L, costs, slippage vs assumptions, gap-through-stop events, and rejection reason stability. No mid-review ad hoc tuning.
- **Monthly Review**: Run walk-forward & holdout checks via `POST /api/v1/backtests`, check concentration (`top_symbol_profit_share_pct`), run encrypted backup-restore drill, and re-verify source licensing.
- **Paper Validation Gate**: Minimum **`60` exchange sessions** AND **`100` closed paper trades** AND **`0` unresolved critical alerts**. If unmet, status remains `EXTEND_OBSERVATION`. Passing is a review trigger ONLY — **V1 never enables live broker execution**.
- **Config Change Control**: Every change must be staged via `POST /api/v1/configurations/{config_id}/propose` (`OPERATOR`/`APPROVER`/`ADMIN`) and can ONLY be promoted via `POST /api/v1/configurations/{config_id}/promote` by an `APPROVER`/`ADMIN` referencing a `COMPLETED` historical backtest experiment ID.
