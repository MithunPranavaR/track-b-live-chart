# PHASE 1 — Universe Registry, Market Data Ingestion & Reliability

**Project:** NSE Index-Union Swing-Trading Research Engine  
**Phase:** 1 of 7 (Phase 0 is repository inspection)  
**Status:** Implementation instructions for the coding agent  
**Scope:** Build the complete, reliable data foundation for the ten-index universe.  
**Trading mode:** Read-only market-data ingestion. No orders, no signals, no scoring.

---

## 0. Instruction to the coding agent

You are now authorized to implement **Phase 1 only** in the existing Track B repository.

Read these files before changing code:

1. `SWING_TRADING_ENGINE_BUILD_SPEC.md` — full product contract.
2. `strategy_config.yaml` — initial strategy/universe configuration.
3. `AGENT_START_HERE_ADDENDUM.md` — scope clarifications and overall completion contract.
4. This file — authoritative Phase 1 implementation details.

Use the Phase 0 repository-impact map if it exists. If it does not exist, perform a short safety preflight: inspect the repository, identify the existing database/session layer, migration tool, market-data clients, scheduler/worker, logging and tests. Do not spend Phase 1 recreating Phase 0 documentation. Record any missing map in the Phase 1 report, then proceed safely.

**Do the work in the repository.** Do not respond with only a plan, pseudocode, mock screenshots or a list of proposed files. Implement database migrations, source adapters, ingestion services, jobs, APIs, tests and documentation. Run the tests and report actual outcomes. Do not claim completion for anything not implemented and verified.

Preserve the existing Market Charts, Live Chart and Strategy Workspace. Add the new data foundation as an isolated module/feature where practical. Reuse existing FastAPI, Python, PostgreSQL, configuration, logging, testing and Podman/Docker conventions. Do not introduce a second application or an unnecessary infrastructure stack.

If an external provider credential, account entitlement, data license or exchange source is unavailable, implement the adapter contract and deterministic fixtures, mark the dependency as blocked, and keep the production path explicitly unavailable. Never fabricate or silently substitute live data.

---

## 1. Phase 1 objective

At the end of this phase, the application must be able to:

1. Maintain the live constituents of exactly the ten configured Nifty indices.
2. Deduplicate overlapping companies into one canonical stock universe while retaining all index memberships.
3. Resolve each stock to a stable identity and the configured provider instrument key.
4. Ingest at least 200 completed daily sessions of stock OHLCV history, where the provider/source makes the history available.
5. Ingest daily history for all ten selected indices.
6. Ingest available official daily delivery data for each constituent.
7. Ingest incrementally after the initial backfill, without downloading the full history every day.
8. Record source, timestamps, checksums, parser versions, validation status and data gaps.
9. Run repeatably through a scheduler and resumable workers, with checkpoints, bounded retries, rate limiting and idempotent writes.
10. Record an explicit outcome for every universe member, including data-incomplete and unresolved-instrument outcomes.
11. Recover after a worker restart, API timeout, 429 response, malformed file or temporary PostgreSQL outage without corrupting or duplicating the run.

**This phase is a data foundation, not a stock-selection engine.** It must not calculate the 100-point score or create trade recommendations.

---

## 2. Scope boundaries

### 2.1 In scope

- Ten index definitions and current constituent-list ingestion.
- Membership snapshots and effective-date history.
- Canonical NSE equity instrument registry.
- Provider instrument-key mapping.
- Upstox read-only daily OHLCV integration, subject to verified credentials and entitlements.
- Official exchange/index data source adapters where the required files/API are available and permitted.
- At least 200 completed daily stock candles and ten index daily series.
- Security-wise delivery data and its provenance.
- Initial backfill and daily incremental ingestion.
- Market calendar integration/abstraction and Asia/Kolkata session dates.
- PostgreSQL persistence and migrations.
- Job orchestration, worker isolation, retries, checkpoints, idempotency and observability.
- Operational API endpoints and a minimal ingestion-health view only if the existing UI patterns make that low-risk.
- Tests, runbook and data-source coverage report.

### 2.2 Explicitly out of scope for Phase 1

Do not implement these yet:

- Market regime, advance/decline breadth, EMA, RSI, ROC, OBV or other indicators.
- Relative-strength calculations or synthetic peer baskets.
- Breakout, momentum, gap-up continuation, ORB, VWAP, or any other setup detection.
- The 100-point ranking system or hard eligibility filters.
- News/catalyst classification, corporate-event analysis or F&O positioning analysis.
- Support/resistance calculations or chart annotations.
- Position sizing, entry, stop-loss, target, paper trading or live trading.
- New order-placement, order-modification or order-cancellation code paths.
- Scanning stocks outside the union of the ten configured indices.

Do not sneak excluded strategies or indicators into Phase 1. ATR, volatility-based screening, pullback trading and candlestick-pattern logic remain disabled under the main specification.

---

## 3. Canonical universe definition

The only allowed stock universe is the deduplicated union of these configured indices:

| Config key | Display name | Kind |
|---|---|---|
| `NIFTY_50` | Nifty 50 | Broad market |
| `NIFTY_BANK` | Nifty Bank | Sector |
| `NIFTY_FINANCIAL_SERVICES` | Nifty Financial Services | Sector |
| `NIFTY_NEXT_50` | Nifty Next 50 | Broad market |
| `NIFTY_MIDCAP_150` | Nifty Midcap 150 | Broad market |
| `NIFTY_SMALLCAP_250` | Nifty Smallcap 250 | Broad market |
| `NIFTY_IT` | Nifty IT | Sector |
| `NIFTY_AUTO` | Nifty Auto | Sector |
| `NIFTY_PHARMA` | Nifty Pharma | Sector |
| `NIFTY_METAL` | Nifty Metal | Sector |

### 3.1 Non-negotiable universe rules

- Do not hard-code current constituent counts. Membership changes; source data is authoritative.
- Do not hard-code the current list of symbols in Python/TypeScript source code.
- Download/import each configured index's constituent list from an authoritative source and persist a dated snapshot.
- Normalize symbols before matching, but retain the source-reported symbol and name for audit.
- Match stock identities primarily by ISIN where available. Use exchange + symbol + series only as a controlled fallback.
- Deduplicate the security itself, **not** its index memberships.
- A stock in three configured indices is one stock record with three active membership records.
- Preserve current and historical membership snapshots. Never overwrite a previous snapshot in place.
- Do not silently add all NSE-listed stocks or securities from an unselected index.
- NSE mainboard cash equity only for the Phase 1 stock registry. Exclude index instruments, futures, options, ETFs, debt, SME-only instruments and non-equity products from the stock scan universe unless a later signed requirement changes this.
- Store series and security type. Do not assume every same-symbol row is the same eligible equity.
- If a constituent cannot be resolved to a current eligible NSE cash-equity instrument, retain it in the membership ledger with `UNRESOLVED_INSTRUMENT`; do not delete it.

### 3.2 Source snapshot requirements

For every index constituent import, persist:

- index ID/code;
- source organization and source URL/API identifier;
- source effective/as-of date if provided;
- retrieval timestamp in UTC;
- local retrieval timestamp in `Asia/Kolkata` for operator display;
- raw file/object reference or raw payload reference;
- SHA-256 checksum of the exact source bytes;
- parser name and parser version;
- row count received, row count accepted, row count rejected;
- validation status and error details;
- import/run ID.

If an exchange/provider only exposes a current list and does not supply historical membership, record `observed_at` and the provider's stated effective date separately. Never invent a historical `effective_from` date. Historical backtests must later use point-in-time constituent data or clearly disclose that it is unavailable.

### 3.3 Membership changes

- A new file with the same content checksum may be recorded as a retrieval event without creating a duplicate logical snapshot.
- A changed file creates a new immutable snapshot.
- Keep prior membership rows and their effective dates.
- If the source supplies effective dates, apply them exactly.
- If it does not, set `effective_from` only according to a documented operational policy and mark the date as observed/inferred, not source-confirmed.
- Generate a membership diff: added, removed, unchanged, unresolved.
- A drastic/implausible membership change must enter `REVIEW_REQUIRED`; do not publish it as the new active universe until validated.
- No zero-row constituent list can be accepted as a valid replacement for an active index.

---

## 4. Data-source strategy

### 4.1 Primary broker data adapter: Upstox read-only

The existing Track B configuration uses Upstox market data first, with credentials held in backend configuration. Preserve the current credential convention and do not ask the user to paste tokens into source code or chat.

Use the current documented Upstox endpoints/SDK version verified at implementation time. Prefer the current V3 historical-candle endpoint over the deprecated V2 historical-candle endpoint.

For each request/response, retain:

- provider name and API version;
- request instrument key (never the access token);
- requested `from_date` and `to_date`;
- response timestamp/received timestamp;
- status and provider error code;
- raw response checksum or protected raw response reference;
- normalized record count;
- parser version.

Use the Upstox instrument master in JSON format where possible. Resolve `NSE_EQ` cash equity with the appropriate equity instrument type. Use `instrument_key` as the API identifier; do not treat `exchange_token` as a permanent identifier. Match by ISIN first, then controlled exchange-symbol-series mapping.

**Never hard-code example instrument keys from documentation.** Resolve them from the current instrument master/search endpoint and store the mapping with a refresh timestamp.

### 4.2 Index membership source

Use official NSE Indices/Nifty Indices constituent downloads or an officially documented source. Each index can have a different download URL, schema or file format. Implement a source registry with one parser/adapter per source format, not one brittle HTML scraper for all indices.

Do not treat a provider instrument master as the index membership source: an instrument master says what instruments exist, not which ones are constituents of a selected index.

If the official list cannot be downloaded automatically in the local environment, allow an operator-controlled import of the exact official CSV/PDF-derived constituent file with source URL, as-of date and checksum. Do not make an unofficial static list the production fallback.

### 4.3 Daily delivery source

Delivery quantity and delivery percentage must come from an exchange/security-wise delivery report or an appropriately licensed vendor feed. Do not infer delivery from Upstox candle volume, quote snapshots or OHLCV.

The adapter must parse, where supplied:

- exchange symbol;
- series;
- trade date;
- total traded quantity;
- deliverable quantity;
- delivery percentage;
- traded value/VWAP/number of trades if available;
- file publication/source metadata.

When an official file is not yet available, record the delivery dataset as pending/missing for that date. Do not copy the previous day's delivery percentage into today's record.

### 4.4 Index OHLCV/history source

Ingest daily OHLC data for all ten indices. Prefer the broker's documented index instrument key if the instrument is present and historical data is supported. Otherwise use the official NSE Indices historical index data source or an appropriately licensed vendor. Store the exact source per index series and do not combine values from multiple sources in one time series without a documented reconciliation policy.

### 4.5 Source priority and restrictions

1. Official NSE Indices constituent/history sources for index membership and official index data.
2. Upstox documented API for configured broker market data, where the required data is returned and entitled.
3. Official NSE security-wise files for delivery and final daily exchange fields.
4. A separately approved/licensed source only where an official source or Upstox does not provide the necessary field.

Do not rely on reverse-engineered private endpoints, undocumented APIs, brittle page scraping or an unapproved third-party mirror as a production source. Check data-provider and exchange licensing/terms before production use, persistent redistribution or exposing data to other users.

### 4.6 Data availability must be measured, not assumed

The agent must produce a `phase1_source_coverage.md` or machine-readable equivalent listing, for each of the ten indices and each required data type:

- source chosen;
- automated/manual ingestion method;
- API/file availability confirmed (yes/no/blocked);
- credential/entitlement needed;
- history start date available;
- latest date available;
- current latency/freshness observed;
- known gaps;
- licensing/terms review status;
- fallback source, if approved.

Do not mark a dataset complete solely because an adapter class exists.

---

## 5. Required Phase 1 data contracts

Use existing model naming conventions if they already satisfy these semantics. Extend existing tables rather than creating duplicate competing entities. The following is the minimum logical contract, not a demand to use these exact SQL names.

### 5.1 `index_definitions`

- `id` (stable primary key)
- `code` (unique: one of the ten config keys)
- `display_name`
- `index_kind` (`BROAD_MARKET` or `SECTOR`)
- `exchange` (NSE)
- `provider_instrument_key` nullable
- `is_enabled`
- `created_at`, `updated_at`

### 5.2 `instruments`

- `id` (internal stable UUID/ID)
- `exchange` (NSE)
- `segment` (`NSE_EQ` for eligible equity)
- `trading_symbol`
- `source_symbol` nullable
- `company_name`
- `isin` nullable but unique when present for relevant active NSE equity
- `series`
- `instrument_type`
- `security_type` nullable
- `provider_instrument_key` nullable
- `exchange_token` nullable and explicitly non-canonical
- `tick_size` nullable
- `lot_size` nullable
- `active_from`, `active_to` nullable
- `instrument_status` (`ACTIVE`, `SUSPENDED`, `DELISTED`, `UNRESOLVED`, `REVIEW_REQUIRED`)
- `last_master_seen_at`
- `created_at`, `updated_at`

Use uniqueness constraints that reflect real identity rules. Do not make a symbol alone globally unique. Avoid storing secrets in these tables.

### 5.3 `index_constituent_snapshots`

- `id`
- `index_id`
- `as_of_date` nullable
- `observed_at`
- `source_name`, `source_uri`
- `source_checksum`
- `parser_version`
- `row_count_received`, `row_count_accepted`, `row_count_rejected`
- `status` (`IMPORTED`, `REVIEW_REQUIRED`, `FAILED`)
- `validation_summary`
- `ingestion_run_id`

Unique/duplicate behavior must prevent repeat ingestion of the same index + source checksum + logical as-of date while preserving distinct retrieval events if needed.

### 5.4 `index_constituents`

- `snapshot_id`
- `index_id`
- `instrument_id` nullable for unresolved source row
- `source_symbol`
- `source_company_name` nullable
- `source_isin` nullable
- `weight_pct` nullable
- `industry` nullable
- `membership_resolution_status`
- `effective_from` nullable
- `effective_to` nullable
- `effective_date_confidence` (`SOURCE_CONFIRMED`, `OBSERVED_ONLY`, `INFERRED_POLICY`)

Retain unresolved rows. A snapshot should be reproducible without relying on current master data.

### 5.5 `instrument_provider_mappings`

- `id`
- `instrument_id`
- `provider`
- `provider_instrument_key`
- `provider_segment`
- `provider_instrument_type`
- `provider_symbol`
- `provider_isin` nullable
- `valid_from`, `valid_to` nullable
- `last_verified_at`
- `mapping_status` (`VERIFIED`, `AMBIGUOUS`, `UNRESOLVED`, `STALE`)
- `raw_master_version` or source checksum

Keep history when provider identifiers change. Never overwrite a previously verified mapping without audit history.

### 5.6 `daily_stock_bars`

Primary key/unique key: `(instrument_id, trade_date, interval, source_id)` or equivalent source-aware key. If one canonical bar per instrument/date is required, define a deterministic selected-source policy and preserve the raw-source version separately.

Fields:

- `instrument_id`, `trade_date`, `interval` (`1d` in Phase 1)
- `open`, `high`, `low`, `close`
- `volume`
- `turnover` nullable
- `open_interest` nullable (not expected for cash equity daily bar; do not fabricate)
- `adjustment_status` (`UNADJUSTED`, `ADJUSTED`, `UNKNOWN`)
- `source_id`, `source_as_of`, `received_at`
- `quality_status`, `quality_flags`
- `raw_record_hash`

Use fixed-precision decimal/numeric for financial prices and turnover, with documented scale; avoid binary floating-point as the persisted canonical price representation. Use integer/bigint for share volume where applicable. Keep timezone-aware timestamps where timestamp-level data is stored; the daily bar key should use the exchange trade date.

### 5.7 `daily_index_bars`

Same data contract as stock bars, keyed by `index_id`, `trade_date`, `interval`, and source. Store points for all ten selected indices and their source/version provenance.

### 5.8 `daily_delivery_records`

- `instrument_id`
- `trade_date`
- `total_traded_quantity`
- `deliverable_quantity`
- `delivery_pct` nullable if not supplied/calculable
- `traded_value` nullable
- `vwap` nullable
- `number_of_trades` nullable
- `source_id`, `source_as_of`, `received_at`
- `quality_status`, `quality_flags`
- `raw_record_hash`

If delivery percentage is calculated from quantities, store calculation version and formula. Formula: `deliverable_quantity / total_traded_quantity * 100`, only when denominator > 0. Preserve the exchange-published percentage separately if both are available.

### 5.9 `data_sources` and `source_files`

Capture:

- source name/type;
- owner/provider;
- endpoint or source URI;
- schema/version;
- parser version;
- checksum algorithm/checksum;
- file size/received row count;
- received timestamp;
- publication/as-of timestamp;
- parse/validation status;
- protected raw payload/file reference;
- error summary.

Do not retain access tokens, Authorization headers or secrets in raw request logs.

### 5.10 `ingestion_runs`, `ingestion_tasks` and checkpoints

`ingestion_runs` should include:

- run ID;
- run type (`INITIAL_BACKFILL`, `DAILY_INCREMENTAL`, `MASTER_REFRESH`, `MEMBERSHIP_REFRESH`, `MANUAL_REPAIR`);
- target trade date or history window;
- requested universe/membership snapshot ID;
- status (`QUEUED`, `RUNNING`, `WAITING_FOR_SOURCE`, `PARTIAL`, `COMPLETED`, `FAILED`, `CANCELLED`);
- started/finished timestamps;
- expected, completed, failed, skipped and unresolved counts;
- retry count;
- source coverage summary;
- last heartbeat;
- error summary.

`ingestion_tasks` should be independently retryable per source file, index, instrument or date window. Use deterministic task keys and lease/heartbeat fields so duplicate workers cannot corrupt the same task.

Persist a checkpoint after each successful bounded batch. A restarted worker must resume incomplete tasks rather than re-fetch and duplicate all completed data.

### 5.11 `data_quality_events`

Record dataset/instrument/date/run, severity, stable quality code, message, source and resolution state. Examples:

- `MISSING_HISTORY`
- `INSUFFICIENT_HISTORY`
- `STALE_BAR`
- `DUPLICATE_BAR`
- `INVALID_OHLC`
- `NEGATIVE_VOLUME`
- `DELIVERY_MISSING`
- `DELIVERY_EXCEEDS_TRADED_QTY`
- `UNKNOWN_SERIES`
- `UNRESOLVED_INSTRUMENT`
- `AMBIGUOUS_PROVIDER_MAPPING`
- `INDEX_MEMBERSHIP_PARSE_FAILED`
- `PROVIDER_RATE_LIMITED`
- `SOURCE_FILE_NOT_YET_PUBLISHED`

Do not represent all errors as a single `FAILED` string.

---

## 6. Provider adapter contracts

Create provider-specific adapters behind a common internal interface. Business logic must not import Upstox SDK response models directly.

Suggested logical methods (adapt to existing code style):

```python
class MarketDataProvider(Protocol):
    async def get_instrument_master(self) -> InstrumentMasterSnapshot: ...
    async def get_daily_candles(
        self, instrument_key: str, start_date: date, end_date: date
    ) -> list[RawDailyCandle]: ...
    async def get_quotes(self, instrument_keys: list[str]) -> dict[str, RawQuote]: ...
```

Separate source contracts should exist for:

- `IndexConstituentSource.fetch_constituents(index_code)`
- `IndexHistorySource.fetch_daily_index_bars(index_code, start_date, end_date)`
- `DeliveryDataSource.fetch_delivery_report(trade_date)`
- `TradingCalendarSource.is_trading_day(date)` / `get_previous_trading_day(date)`

A source adapter returns normalized data plus provenance, not just bare values.

### 6.1 Upstox specifics to observe

- Use the currently documented historical candle V3 route for daily bars; do not build new code against the deprecated V2 historical candle route.
- Resolve current `instrument_key` values using the documented JSON instrument master/search facility.
- Use batch quote calls where useful (current docs describe up to 500 instrument keys in one request); do not send one quote request per stock.
- The provider's currently published Standard API windows include 50 requests/second, 500/minute and 2,000/30 minutes. These are ceilings, not targets. Confirm current plan/endpoint limits at runtime/deployment and apply a stricter configurable application limiter.
- On HTTP 429 / provider rate-limit error, pause requests, apply exponential backoff with jitter and requeue the task. Do not tight-loop.
- Split historical request date ranges when required by provider restrictions.
- Keep credentials backend-only. Never put a broker token in Vite/browser environment variables, logs, exceptions, traces, screenshots, source control or fixtures.

### 6.2 Provider readiness check

At startup or explicit admin health check, verify:

- credentials configured (report configured yes/no; never reveal value);
- authentication success;
- instrument master can be read;
- a small known index/stock instrument can be resolved;
- a bounded historical daily candle test succeeds;
- response schema version is recognized;
- API limit configuration is loaded.

A failed readiness check must not take down the existing chart application. Mark ingestion provider as unavailable and surface an operational alert.

---

## 7. Historical backfill rules

### 7.1 Target

- At least 200 completed daily sessions for every eligible constituent where data availability permits.
- Daily history for every one of the ten indices over a matching date range where available.
- Delivery history for each eligible constituent over the available official/vendor date range. Delivery is not a prerequisite for storing price history.
- The default historical target should be configurable, initially 250 trading sessions to provide a buffer above the 200-session requirement. The UI/report should distinguish the 200-session minimum from the requested target.

### 7.2 Backfill algorithm

1. Import/validate current index constituent snapshots.
2. Build the deduplicated canonical universe.
3. Refresh and validate provider instrument master.
4. Resolve each stock by ISIN-first matching.
5. Create deterministic per-instrument backfill tasks.
6. Fetch historical daily bars in provider-permitted date windows.
7. Normalize and validate each response.
8. Upsert using deterministic keys; preserve source provenance.
9. Commit each bounded batch and checkpoint it.
10. Reconcile expected versus received session dates using the trading calendar.
11. Import corresponding index history.
12. Import delivery files for the available date range using the official/vendor source.
13. Generate the coverage report and terminal run status.

### 7.3 Insufficient or unavailable history

- Never fabricate candles or repeat a bar to reach 200 rows.
- A stock with only 143 valid sessions remains in the universe and receives `INSUFFICIENT_HISTORY`.
- A membership row with unresolved identity remains visible as `UNRESOLVED_INSTRUMENT`.
- A suspended security may have an expected no-trade period; record this distinctly from missing source data.
- Do not infer a trading-day gap solely by comparing calendar dates. Use the exchange calendar and security trading status.
- A data source outage is not the same as a stock having no trades.

---

## 8. Daily incremental ingestion workflow

Use a trading-calendar-aware scheduler in `Asia/Kolkata`. Do not run a full 250-session backfill every day.

### 8.1 Suggested daily sequence

1. **Pre-session/maintenance:** refresh the Upstox instrument master when due; check provider readiness; refresh membership lists only according to source update cadence or when an updated source snapshot is detected.
2. **After regular close:** create a daily run for the latest expected exchange trade date. Do not assume every weekday is a session.
3. **Daily prices:** fetch only missing latest completed daily bars (plus a small configurable overlap window to reconcile delayed/corrected provider data).
4. **Index prices:** fetch the latest completed daily bars for all ten indices.
5. **Delivery:** wait for the relevant official delivery report; poll at a bounded configurable cadence until the configured cutoff.
6. **Validation/reconciliation:** compare source dates and row counts; check expected universe coverage.
7. **Checkpoint:** persist each source/instrument result as it completes.
8. **Run finalization:** set `COMPLETED` only when required Phase 1 datasets for the run are complete and valid. Otherwise set `PARTIAL` or `WAITING_FOR_SOURCE` with exact missing coverage.
9. **Notification/health:** publish run status, counts and actionable errors to the existing status/logging/UI mechanism.

These times/cutoffs must be configurable. Do not hard-code an assumption that an NSE report is always available at a specific minute.

### 8.2 Correction/re-fetch window

A daily incremental run should be able to re-fetch a configurable recent overlap (for example, prior 2–3 trading sessions) to detect provider corrections or late files. Do not overwrite a previous value silently. Keep source versions/checksums and record whether a row was inserted, unchanged or corrected.

### 8.3 Holidays and special sessions

- Use an exchange calendar data source/configuration and persist calendar version/source.
- Support exceptional sessions and special trading days if published.
- On an NSE holiday, do not create false missing daily bars or a normal EOD scan expectation.
- If a special session exists, treat it according to the official session calendar and record session type.

---

## 9. Reliability requirements

The agent must treat reliability as a Phase 1 feature, not future polish.

### 9.1 Idempotency

- Every logical ingestion task has a deterministic idempotency key.
- Re-running the same date/source/task must not create duplicate canonical bars or membership rows.
- Use PostgreSQL uniqueness constraints and `INSERT ... ON CONFLICT`/equivalent transaction-safe upserts.
- A corrected source record is versioned/audited; it is not an uncontrolled duplicate.
- Index snapshots are immutable after accepted import. Corrections create a new snapshot/version.

### 9.2 Checkpointing and recovery

- Checkpoint after every bounded batch, not only at job completion.
- Worker leases must expire after missed heartbeats.
- Stale running tasks can be reclaimed safely.
- Reclaimed work must check already-persisted idempotency keys before fetching/writing again.
- One failed instrument must not abort other instrument tasks.
- One failed index file must not delete or invalidate previously accepted index membership.
- A PostgreSQL outage must stop writes safely; do not silently fall back to an in-memory database for production ingestion.
- Existing demo/in-memory mode can remain available for UI development, but it must be visibly segregated from production ingestion and must never be represented as real market data.

### 9.3 Retry policy

Classify errors before retry:

- Network timeout/connection reset: retry with exponential backoff + jitter, bounded attempts.
- HTTP 429/provider rate limit: pause according to provider guidance, update limiter, bounded retry.
- HTTP 5xx: bounded retry with backoff.
- HTTP 400/invalid instrument/date/schema: do not retry blindly; mark task failed or mapping issue and alert.
- 401/403/expired token: stop repeated requests, mark provider auth unavailable and request operator action.
- Malformed source file/schema drift: quarantine raw file, mark source parser failure, alert; do not destroy the previous accepted dataset.
- Database constraint/integrity error: rollback transaction, record failure in a safe separate transaction if DB is available, alert.

Never retry indefinitely. No unbounded in-memory queue.

### 9.4 Concurrency and back-pressure

- Use bounded worker concurrency and bounded queues.
- Separate provider rate limiting from worker concurrency.
- Apply a per-provider token bucket/sliding-window limiter that respects per-second, per-minute and rolling 30-minute ceilings.
- A single run must not consume the full provider allowance; reserve headroom for the existing Track B chart functionality.
- Avoid one network call per database row when a safe batch endpoint exists.
- Avoid a large all-symbol transaction; use bounded transactions/batches.
- Configurable batch size, worker count, request timeout, maximum retries, cooldown and overlap window.
- Expose queue depth, active workers, rate-limit pauses, retries and oldest pending task age.

### 9.5 Isolation and fault containment

- Failures are isolated by source, index, instrument and date window.
- A corrupt candle for one stock cannot abort the other ~hundreds of stocks.
- Delivery report failure may leave daily price/index bars ingested, but the run must not be labeled fully complete if delivery is configured as required for Phase 1 completion.
- If one index membership import fails, preserve the previous verified membership snapshot and mark refresh stale; do not create an empty universe.
- Do not publish a partial run as a complete daily dataset.

### 9.6 No silent in-memory fallback

Because this system must retain daily scan inputs and support restart recovery, PostgreSQL persistence is required for production ingestion. If PostgreSQL is unavailable:

- ingestion writes must fail closed;
- run status should be `FAILED`/`WAITING_FOR_DATABASE` as appropriate;
- API health should identify the failed dependency;
- no real-data run should be marked complete;
- don't switch the ingestion path to memory or fixtures.

---

## 10. Data-quality validation

Validate raw data before it becomes canonical data.

### 10.1 Daily OHLCV validation

For each stock/index bar:

- date is a valid expected exchange session for the relevant instrument/index;
- open/high/low/close are finite and positive;
- `low <= min(open, close)`;
- `high >= max(open, close)`;
- `low <= high`;
- volume is non-negative and within the supported integer range;
- no duplicate instrument + date + interval + selected source logical key;
- no future trade date;
- source timestamp and receipt timestamp are retained;
- identify unexpected zero-volume/zero-range records for review rather than inventing values.

Do not reject a bar only because it has an unusually large price move. Flag outliers for reconciliation/corporate-action review. Phase 1 does not perform unverified corporate-action adjustment.

### 10.2 Delivery validation

- total traded quantity >= 0;
- deliverable quantity >= 0;
- deliverable quantity must not exceed total traded quantity, subject to documented source conventions;
- published delivery percentage should be within 0–100% with a documented rounding tolerance;
- if calculated, denominator must be > 0;
- store published and calculated percentage distinctly when both are available;
- do not assume delivery data is present for every security/series.

### 10.3 Membership validation

- every source row has enough identity information to resolve or be explicitly unresolved;
- no duplicate constituent within one source snapshot after canonical normalization;
- no index snapshot with zero accepted rows;
- source checksum and parser version exist;
- duplicate or implausible changes are reported;
- all ten configured index codes are represented in the active universe configuration.

### 10.4 History completeness

For every stock and index, report:

- valid completed daily bar count;
- first and last available trade date;
- expected versus received session count;
- missing session dates;
- duplicate/corrected bar count;
- source and source freshness;
- data-quality status.

Possible status values:

- `COMPLETE`
- `INSUFFICIENT_HISTORY`
- `PARTIAL_HISTORY`
- `STALE`
- `MISSING`
- `UNRESOLVED_INSTRUMENT`
- `SUSPENDED_OR_NO_TRADE`
- `SOURCE_UNAVAILABLE`
- `REVIEW_REQUIRED`

Keep data status separate from later trading eligibility. A stock can be a valid member but have incomplete data.

---

## 11. Scheduling and run lifecycle

### 11.1 Scheduler requirements

- Use the existing scheduler/worker architecture if present.
- If none exists, choose the lightest reliable scheduler compatible with the current FastAPI/PostgreSQL stack; justify the dependency in the Phase 1 report.
- Scheduler must use `Asia/Kolkata` for exchange schedules and UTC for persisted instants.
- Scheduler must acquire a database-backed lock/lease before launching a daily run so multiple API replicas do not start duplicate runs.
- Manual run endpoint must use the same orchestrator and idempotency controls as the scheduled run.
- Include a `dry_run`/validation-only option for membership imports and backfill planning.

### 11.2 Run lifecycle

A run should progress through explicit states, for example:

`QUEUED -> RUNNING -> WAITING_FOR_SOURCE -> RUNNING -> PARTIAL | COMPLETED | FAILED`

`CANCELLED` is available for operator cancellation. Terminal runs are immutable except for separately recorded reconciliation events. Store state-transition timestamps.

### 11.3 Expected counts

The run should know before processing:

- configured index count (10);
- number of active index snapshots;
- raw membership row count;
- deduplicated unique security count;
- resolved/unresolved security counts;
- expected stock bar tasks;
- expected index bar tasks;
- expected delivery rows/tasks;
- successful/failed/skipped counts.

A run cannot be marked complete when its expected task count is unknown or accidentally zero.

---

## 12. API and operational interface

Use existing route conventions and authorization patterns. Do not introduce a public unauthenticated admin surface.

Recommended minimum endpoints (adapt names to existing conventions):

- `GET /api/v1/universe/summary` — configured indices, current snapshot dates, deduplicated total, unresolved count and membership freshness.
- `GET /api/v1/universe/indices` — per-index snapshot and constituent counts.
- `GET /api/v1/universe/stocks` — paginated canonical stock records and all memberships.
- `GET /api/v1/ingestion/runs` — paginated run history and statuses.
- `GET /api/v1/ingestion/runs/{run_id}` — detailed counts, source coverage and failures.
- `POST /api/v1/ingestion/runs` — authorized manual run with run type/date/window; idempotent.
- `POST /api/v1/ingestion/membership/refresh` — authorized refresh/dry-run if membership source supports it.
- `GET /api/v1/ingestion/health` — DB, provider auth readiness, source freshness, scheduler and worker health.
- `GET /api/v1/ingestion/data-quality` — filterable quality events.

API requirements:

- paginated list endpoints;
- stable response schemas;
- UTC timestamps in API representation and IST formatting in UI;
- safe error summaries without secrets;
- no huge full-history response by default;
- authorization for manual triggers and source repair actions;
- request IDs and run IDs in logs.

A minimal UI, if implemented in Phase 1, should show only ingestion operations: current universe count, ten index membership freshness, latest data date, per-source status, run progress, unresolved members, failed tasks and data-quality warnings. Do not build the final trading dashboard in this phase.

---

## 13. Observability and operational alerts

Structured logs should include:

- `run_id`, `task_id`, `source_id`, `instrument_id` or index code;
- operation and source/API version;
- attempt number and latency;
- result status and normalized error code;
- received/accepted/rejected row counts;
- checkpoint/batch number.

Never log access tokens, client secrets, raw Authorization headers or credentials.

Metrics/gauges/counters:

- active and queued runs/tasks;
- task success/failure/retry count;
- latest bar date by source and dataset;
- number of stocks with >=200 sessions;
- number with insufficient/missing history;
- number of unresolved provider mappings;
- delivery coverage percentage;
- index-history coverage for 10/10 indices;
- provider latency and HTTP status distribution;
- 429 count and rate-limit cooldown duration;
- queue depth and oldest pending task age;
- stale worker leases;
- DB connection/persistence health.

Alert conditions:

- provider auth failure;
- repeated 429 or API access suspension warning;
- index membership source unavailable or zero-row import;
- one or more configured indices missing history;
- a material drop in unique constituents;
- delivery report missing past configured cutoff;
- high unresolved-instrument percentage;
- worker heartbeat lost;
- PostgreSQL unavailable;
- daily run incomplete beyond configured operational cutoff.

---

## 14. Security and configuration

- All broker credentials stay server-side in the existing `.env`/secret manager approach.
- Never prefix a secret with `VITE_` or expose it to the browser.
- Never commit `.env`, tokens, cookies, private account details or downloaded licensed market data.
- Add/update `.env.example` with placeholder names only.
- Validate configuration at application startup but do not crash the existing chart app solely because an optional ingestion provider is unavailable.
- Production ingestion requires PostgreSQL; test and demo fixtures must be explicitly labelled.
- Restrict manual ingestion/repair endpoints to authorized users.
- Keep a dependency/source-license note for datasets and APIs.
- Use TLS for external API calls and standard certificate validation.

Suggested environment/config variables (fit them to existing settings names; don't duplicate existing ones):

```dotenv
MARKET_DATA_PROVIDER=upstox
UPSTOX_ACCESS_TOKEN=<backend-only-secret>
INGESTION_DATABASE_REQUIRED=true
INGESTION_ENABLED=true
INGESTION_MAX_WORKERS=<small-bounded-integer>
INGESTION_BATCH_SIZE=<bounded-integer>
INGESTION_REQUEST_TIMEOUT_SECONDS=<integer>
INGESTION_MAX_RETRIES=<integer>
INGESTION_BACKFILL_SESSIONS=250
INGESTION_MINIMUM_HISTORY_SESSIONS=200
INGESTION_RECENT_OVERLAP_SESSIONS=3
INGESTION_EOD_START_IST=15:45
INGESTION_EOD_CUTOFF_IST=<configurable-time>
```

Do not introduce duplicate credentials or change the existing token mechanism without documenting why. Never store secret values in YAML committed to the repository.

---

## 15. Testing requirements — mandatory

Use the project's existing pytest structure. Add unit, integration and fault-injection tests. Use deterministic fixtures for tests; fixture data must be clearly identified as synthetic and never mix with production tables without explicit source labels.

### 15.1 Unit tests

1. Parse each of the ten index constituent formats.
2. Normalize symbol, ISIN, series and company-name fields.
3. Deduplicate the same instrument appearing in multiple indices while retaining all memberships.
4. Handle repeated symbols with different ISIN/series without merging them incorrectly.
5. Resolve provider instruments by ISIN first and safely handle ambiguity.
6. Parse Upstox instrument master JSON and recognize schema drift.
7. Normalize daily candle responses and validate OHLCV invariants.
8. Parse delivery report rows and calculate delivery percentage safely.
9. Validate index daily bars.
10. Verify date/session logic across weekends, exchange holidays and special sessions.
11. Calculate content checksums deterministically.
12. Verify source/parser version provenance is retained.

### 15.2 Integration tests

1. Import all ten index fixtures and create a deduplicated universe.
2. Import 250-session stock history for multiple instruments.
3. Import all ten index histories.
4. Import delivery history and reconcile coverage.
5. Run the same membership import twice; no duplicate logical membership rows.
6. Run the same historical backfill twice; no duplicate canonical bars.
7. Re-fetch a corrected record; preserve correction/audit history.
8. Resume an interrupted run from its last checkpoint.
9. Verify manual run and scheduled run share idempotency controls.
10. Verify all API endpoints paginate and do not expose secrets.

### 15.3 Fault-injection tests

1. Upstox 429 response pauses the queue and retries after the configured cooldown.
2. Provider 5xx times out and retries within the configured bound.
3. Invalid instrument key is not retried forever.
4. Expired token stops the provider queue and marks provider unavailable.
5. One corrupt instrument payload does not stop other instruments.
6. One malformed delivery report is quarantined; previous accepted report remains available.
7. Worker process killed mid-batch resumes without duplicating rows.
8. Database disconnected mid-run causes safe rollback/no false completion.
9. Two scheduler instances attempt the same daily run; only one acquires the run lease.
10. Stale worker lease is reclaimed safely.
11. Empty/zero-row index source cannot replace the last good membership snapshot.
12. Source schema change produces a clear error/alert rather than silently parsing wrong columns.

### 15.4 Scale/performance test

Build a deterministic fixture with at least 600 unique mock instruments plus ten index histories (the actual configured union may be lower/higher). Demonstrate:

- bounded memory use;
- bounded network concurrency;
- provider throttling behavior;
- batch database writes;
- checkpoint progress;
- no per-stock full-history download on incremental runs;
- restart recovery;
- completion time and resource usage under the local development environment.

Do not claim a universal production SLA from a local test. Record environment and measurements.

### 15.5 Required regression

Run the complete existing test suite and existing Track B chart/strategy tests before and after Phase 1. Existing behavior must remain unchanged. Do not suppress, delete or weaken a failing pre-existing test to make the phase pass.

---

## 16. Phase 1 acceptance criteria (definition of done)

Phase 1 is complete only when all applicable checks below are demonstrably true:

### Universe

- [ ] All ten configured index definitions exist and are enabled.
- [ ] A source snapshot/import result exists for all ten indices, or an explicit source blocker is recorded for each unavailable one.
- [ ] The current constituent union is deduplicated by canonical security identity.
- [ ] Every stock preserves every configured-index membership.
- [ ] No security outside the configured ten-index union is present in the scan universe.
- [ ] Unresolved members remain visible with exact reasons.
- [ ] Membership snapshots and changes are versioned/auditable.

### Historical data

- [ ] Every resolved eligible constituent has a history coverage record.
- [ ] At least 200 completed daily sessions are stored for every constituent where the provider/source supplies them.
- [ ] Insufficient/missing history is explicit; no synthetic bars were created.
- [ ] Daily history exists for all ten indices or each missing series is explicitly blocked with source evidence.
- [ ] Delivery data is sourced independently of broker OHLCV and has per-date coverage status.
- [ ] Every stored bar has source, date, receipt time, quality status and raw/source version provenance.

### Reliability

- [ ] Daily and backfill tasks are bounded, resumable and idempotent.
- [ ] Retry/backoff/rate-limit logic has tests.
- [ ] A worker restart resumes from checkpoints.
- [ ] A DB outage does not create an in-memory false success.
- [ ] An instrument/source failure does not stop unrelated tasks.
- [ ] Zero-row/invalid membership files cannot replace good snapshots.
- [ ] Duplicate scheduled runs are prevented by a durable lease/lock.
- [ ] Secrets are not in frontend bundles, logs or commits.

### Verification

- [ ] All new Phase 1 unit/integration/fault tests pass.
- [ ] All pre-existing relevant Track B tests pass.
- [ ] Migration upgrade path is tested; downgrade/recovery implications documented.
- [ ] `phase1_source_coverage.md` is generated with observed evidence.
- [ ] `phase1_runbook.md` documents setup, initial backfill, daily operation, failure recovery and manual repair.
- [ ] A sample `phase1_ingestion_report.json` is generated from an actual run or explicitly labelled synthetic test run.
- [ ] The agent lists every changed file and reports exact test commands/results.

**A blocked external source is not a passing acceptance criterion.** The feature can be implemented with a clear blocker and adapter tests, but Phase 1 must be reported as `PARTIALLY BLOCKED`, not fully complete, until real source coverage is verified.

---

## 17. Required Phase 1 deliverables

The agent must commit these deliverables in the repository (names may follow existing conventions):

1. Database migration(s) and ORM/domain models.
2. Universe/index constituent source adapters for the ten configured indices.
3. Upstox instrument-master and daily-candle adapter using current documented API versions.
4. Index history adapter(s).
5. Delivery report source adapter and parser.
6. Canonical instrument mapping/resolution service.
7. Initial history backfill command/job.
8. Daily incremental ingestion job.
9. Scheduler/worker integration with bounded retries and checkpointing.
10. API endpoints for universe and ingestion run/health status.
11. Unit, integration, failure-recovery and scale tests.
12. `.env.example`/configuration updates without secrets.
13. `phase1_source_coverage.md`.
14. `phase1_runbook.md`.
15. `phase1_ingestion_report.json`.
16. Updated repository-impact map and changed-file summary.

---

## 18. Exact agent execution prompt

Copy this prompt to the coding agent after attaching the complete project handoff package and repository:

> Implement **Phase 1 — Universe Registry, Market Data Ingestion & Reliability** using `PHASE_1_DATA_INGESTION_IMPLEMENTATION.md` as the Phase 1 task contract and `SWING_TRADING_ENGINE_BUILD_SPEC.md`, `strategy_config.yaml`, and `AGENT_START_HERE_ADDENDUM.md` as the overarching product contract.
>
> Do not stop after analysis or a plan. Inspect the existing Phase 0 impact map, then implement Phase 1 in the existing repository. Preserve existing Track B functionality. Build the migrations/models, official constituent import, deduplicated universe, Upstox read-only adapter, index daily histories, official/licensed delivery adapter, 200+ session historical backfill, incremental daily ingestion, durable jobs/checkpoints, retry/rate limiting, quality validation, operational APIs, runbook and tests.
>
> Do not implement Phase 2 indicators, Phase 3 ranking, Phase 4 news/F&O insight scoring, Phase 5 entries/stops or Phase 6 final dashboard/backtesting in this task. Do not create live order execution.
>
> Use actual source data only when credentials, entitlements and permitted source access are verified. Use synthetic fixtures only in tests and label them. Never fabricate data, leak tokens, or mark a partial run complete. If a source cannot be accessed, finish the adapter and tests, document the exact external blocker and report Phase 1 as partially blocked.
>
> Run the full existing and new test suites. Provide: changed-file list, migrations, exact commands/results, source coverage by index/data type, actual number of current unique constituents, number with >=200 daily sessions, delivery coverage, unresolved mappings, failed tasks, measured scale-test results, known blockers and a strict Phase 1 acceptance checklist. Do not claim anything you did not execute and verify.

---

## 19. Implementation notes and source references

Use official documentation at implementation time; API limits, URL paths, file formats, provider entitlements and exchange publication processes can change.

- Upstox rate limits: https://upstox.com/developer/api-documentation/rate-limiting/
- Upstox Historical Candle Data V3: https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/
- Upstox instruments JSON/master: https://upstox.com/developer/api-documentation/instruments/
- Upstox Full Market Quotes: https://upstox.com/developer/api-documentation/get-full-market-quote/
- Upstox instrument search: https://upstox.com/developer/api-documentation/instrument-search/
- NSE Indices market data: https://www.niftyindices.com/market-data
- NSE Indices index pages/constituent downloads: https://www.niftyindices.com/indices/equity/broad-based-indices/nifty-midcap-150
- NSE All Reports: https://www.nseindia.in/all-reports/
- NSE security-wise price-volume/delivery archive: https://www.nseindia.in/report-detail/eq_security
- NSE historical reports: https://www.nseindia.in/static/resources/historical-reports-capital-market-daily-monthly-archives

**Important provider facts to verify at deployment:** Upstox's current documentation describes the historical-candle API rate windows as 50 requests/second, 500/minute and 2,000/30 minutes for the standard API group, and documents a maximum of 500 instrument keys for a full-market-quote request. Treat these as maximum provider ceilings, not target throughput. Build configurable conservative throttling and re-check the current limits, plan and endpoint-specific entitlements before production.

---

## Final Phase 1 rule

**Every selected-index constituent must be accounted for, every ingested value must have provenance, and every failure must be visible.** A failed stock must not crash the scan; a failed source must not silently produce stale/bullish data; and a retry must not corrupt or duplicate previously completed work.
