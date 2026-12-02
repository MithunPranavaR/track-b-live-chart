# Phase 4 — News Intelligence, Corporate Catalysts, F&O Positioning & Stock Research Operations Runbook

## 1. Purpose & Scope Boundaries
This runbook covers daily operation, monitoring, incident response, source onboarding, and recovery for the **Phase 4 Research Engine** (`backend/app/research/`) of the NSE 10-Index-Union Long-Only Swing-Trading Research Platform.

- **Locked Universe**: Deduplicated union of the 10 approved NSE indices ONLY (`NIFTY_50`, `NIFTY_BANK`, `NIFTY_FINANCIAL_SERVICES`, `NIFTY_NEXT_50`, `NIFTY_MIDCAP_150`, `NIFTY_SMALLCAP_250`, `NIFTY_IT`, `NIFTY_AUTO`, `NIFTY_PHARMA`, `NIFTY_METAL`).
- **Score Scope**: Owns strictly the final **10-point Catalyst & Positioning category** (`4` Verified Corporate Catalyst + `2` Event Risk Clearance + `2` F&O Positioning + `2` Bulk/Block Deals), finalizing Phase 3's provisional `/ 90` score into the reproducible `/ 100` final score.
- **Forbidden Scope**: No ATR, volatility contraction, candlestick patterns, pullback/retest logic, live broker orders, or autonomous AI score modifications.

---

## 2. Clean-Environment Setup & Migrations
1. Ensure Python virtual environment is active (`backend\.venv\Scripts\python.exe`) and `TEMP`/`TMP` point to a disk with free space (e.g., `D:\Temp` on Windows if `C:` is full).
2. Apply database migrations (includes `008_phase4_research_tables`, creating all 19 Phase 4 tables):
   ```powershell
   $env:TEMP='D:\Temp'; $env:TMP='D:\Temp'
   & backend\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'backend'); from app.services.nse_swing.cli import main; raise SystemExit(main(['migrate']))"
   ```
3. Verify Phase 4 YAML configuration parses cleanly and sums to `10.0` points (`backend/config/phase4_research_config.yaml`).
4. Verify registered sources via API:
   ```powershell
   curl http://127.0.0.1:8000/api/research/sources
   ```
   All unconfigured external live feeds will honestly report `latest_status: "NOT_CONFIGURED"` and `license_status: "REQUIRES_OFFICIAL_ACCESS_OR_LICENSE"`.

---

## 3. Daily IST Operating Schedule
| IST Time Window | Stage | Operational Action |
|---|---|---|
| **08:15 – 08:45 IST** | Pre-Market Check | Verify overnight corporate announcements, results calendar updates, MWPL/F&O ban list (`NSE_MWPL_BAN`), and ASM/GSM/surveillance updates (`NSE_SURVEILLANCE_RESTRICTIONS`). |
| **16:00 – 17:30 IST** | EOD Phase 1–3 | Complete Phase 1 daily OHLCV + delivery ingestion, Phase 2 feature computation, and Phase 3 provisional `/ 90` screening run. |
| **17:30 – 18:15 IST** | EOD Phase 4 Research | Ingest NSE UDiFF F&O Bhavcopy, Participant-Wise OI (`MARKET_WIDE_ONLY`), Bulk/Block Deals, NSE/BSE filings & corporate calendar, then run `ResearchOrchestratorService.run_research_for_session()`. |
| **18:15 – 18:30 IST** | Coverage & Review Audit | Inspect `/api/research/runs/latest` for `status: COMPLETED`, zero `INCOMPLETE_REQUIRED_SOURCES` alerts, and triage any `REVIEW_REQUIRED` event clusters. |

### CLI Execution Command
```powershell
$env:TEMP='D:\Temp'; $env:TMP='D:\Temp'
& backend\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'backend'); from app.services.nse_swing.cli import main; raise SystemExit(main(['research', '--session', 'YYYY-MM-DD']))"
```

---

## 4. Source Registry, Licensing & Secret Redaction Policy
- **Source Registry (`research_source_registry`)**: Every source declares `source_tier` (`TIER_1_OFFICIAL`, `TIER_2_COMPANY_IR`, `TIER_3_LICENSED_NEWS`, `TIER_4_UNVERIFIED`), `license_status`, `redistribution_allowed`, `freshness_sla_minutes`, and `rate_limit_rps`.
- **Unconfigured Feed Honesty**: Never bypass `UnconfiguredSourceAdapter` with fragile web scrapers or fake empty-success payloads. Missing feeds remain `NOT_CONFIGURED` or `FAILED`, which propagates `DATA_INCOMPLETE` to clearance gates — never `CLEARED` and never awarded neutral no-event points.
- **Unlicensed Secondary Content**: Sources with `redistribution_allowed: false` store only metadata, canonical link, and short citation excerpts; full copyrighted articles are never persisted or exported.
- **Secret Redaction**: `redact_secrets()` strips `Bearer ...`, `api_key=...`, `token=...`, and `password=...` patterns before persisting `redacted_error_detail`, `ResearchEventRevision.reason`, or API outputs. Never place provider keys in `backend/config/phase4_research_config.yaml` or frontend bundles.

---

## 5. Worker Crash, Idempotency & Resume SOP
- **Idempotency**:
  - `ResearchSourceItem` deduplicates by `(source_code, external_id)` and payload checksum.
  - `ResearchEventCluster` deduplicates cross-exchange NSE + BSE disclosures into one canonical cluster while retaining all `ResearchEventEvidence` rows.
  - `ResearchBulkBlockDeal` preserves full revision chains (`revision_number`, `is_current`).
  - `ResearchReportSnapshot` enforces uniqueness per `(research_run_id, security_id)`.
- **Crash & Resume Recovery**:
  1. If a Phase 4 worker crashes mid-universe (leaving `ResearchRun.status == 'RUNNING'` or `'PARTIAL'`), re-run `run_research_for_session(session_date, resume_run_id=<run_id>)` (or trigger with identical session/inputs).
  2. Already-persisted `ResearchReportSnapshot` rows for that `run_id` are skipped without duplicating reports, score components, or events.
  3. Stage 4 Phase 3 finalization runs with `force_new=False`, reusing the existing final Phase 3 run if inputs and `phase4_digest` match, and preserving the original provisional `/ 90` Phase 3 run immutably.

---

## 6. Malformed Document Quarantine & Reviewer Override SOP
- **Quarantine**: Malformed PDFs, broken HTML, or schema-invalid optional LLM extractions are quarantined with `QUARANTINED_MALFORMED_DOCUMENT` / `LLM_EXTRACTION_INVALID` without halting evaluation of other securities. Prompt-injection strings in filings are logged as untrusted content; the optional LLM helper has zero tool-calling or direct score-writing capabilities.
- **Authorized Reviewer Override (`POST /api/research/events/{event_id}/review`)**:
  - Requires `X-Admin-Token` (when `INGESTION_ADMIN_TOKEN` is configured) AND `X-Reviewer-Actor` + non-empty `rationale`.
  - Every override appends an immutable `ResearchEventRevision` row (`prior_status` -> `new_status`, `changed_fields_json`, `actor`, `reason`, timestamp).
  - After approving or dismissing a `REVIEW_REQUIRED` event, call `POST /api/research/runs/{run_id}/recompute` (with `force_new: true`) to generate a superseding versioned Phase 4 & final Phase 3 snapshot while retaining the historical snapshot for audit.

---

## 7. Rollback Notes (Migration `008_phase4_research_tables`)
Migration `008_phase4_research_tables` is strictly additive (19 new `research_*` and `screening_catalyst_positioning_components` tables) and does not modify any Phase 1–3, Track B, or Options Lab table schemas.
To roll back Phase 4 tables safely in a non-production/maintenance window:
```sql
DROP TABLE IF EXISTS screening_catalyst_positioning_components;
DROP TABLE IF EXISTS research_report_snapshots;
DROP TABLE IF EXISTS research_chart_insights;
DROP TABLE IF EXISTS research_restriction_snapshots;
DROP TABLE IF EXISTS research_bulk_block_deals;
DROP TABLE IF EXISTS research_participant_derivatives_context;
DROP TABLE IF EXISTS research_mwpl_ban_snapshots;
DROP TABLE IF EXISTS research_option_chain_snapshots;
DROP TABLE IF EXISTS research_fno_contract_observations;
DROP TABLE IF EXISTS research_event_clearances;
DROP TABLE IF EXISTS research_corporate_calendar;
DROP TABLE IF EXISTS research_event_revisions;
DROP TABLE IF EXISTS research_event_evidence;
DROP TABLE IF EXISTS research_event_clusters;
DROP TABLE IF EXISTS research_source_items;
DROP TABLE IF EXISTS research_source_fetch_runs;
DROP TABLE IF EXISTS research_runs;
DROP TABLE IF EXISTS research_issuer_aliases;
DROP TABLE IF EXISTS research_source_registry;
DELETE FROM nse_swing_schema_migrations WHERE version = 8;
```
