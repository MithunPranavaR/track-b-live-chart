# PHASE 2 — Market Intelligence & Deterministic Stock Feature Engine

**Project:** NSE Index-Union Swing-Trading Research Engine  
**Phase:** 2 of 7 (Phase 0 is repository inspection)  
**Status:** Implementation instructions for the coding agent  
**Scope:** Calculate reproducible market, index, stock, benchmark, trend, breakout, participation and price-level features for every instrument in the configured ten-index universe.  
**Trading mode:** Read-only analytics. No eligibility decisions, 100-point ranking, trade recommendations, entries, stops, targets, paper orders or live orders in this phase.

---

## 0. Instruction to the coding agent

You are authorized to implement **Phase 2 only** in the existing Track B repository.

Read these files before changing code:

1. `SWING_TRADING_ENGINE_BUILD_SPEC.md` — master product contract and scope lock.
2. `strategy_config.yaml` — current strategy and feature configuration.
3. `AGENT_START_HERE_ADDENDUM.md` — overall implementation and acceptance contract.
4. `PHASE_1_DATA_INGESTION_IMPLEMENTATION.md` — upstream database, provider, source provenance and reliability contracts.
5. This file — authoritative Phase 2 implementation details.
6. `phase2_feature_config.yaml` — Phase 2 calculation configuration and history-depth correction.

### 0.1 Phase 2 is implementation, not planning

Implement the feature-calculation engine, database migrations/models, deterministic services, scheduled jobs, API/read interfaces, diagnostics and automated tests in the existing repository. Do not respond with only a plan, pseudocode, screenshots or proposed filenames.

Do not recreate a separate app. Reuse the existing FastAPI/Python/PostgreSQL architecture, configuration conventions, logging, scheduler/workers and test framework. Preserve existing Market Charts, Live Chart and Strategy Workspace behavior. Put the new feature engine behind a feature flag or isolated module if that is the repository's established convention.

Do not proceed to Phase 3. Do not add filters, scores, candidate rankings or reject/approve decisions. At Phase 2 completion, every valid stock should have a persisted feature record and every incomplete stock should have a persisted feature status with precise missing-data reasons.

### 0.2 Prerequisite gate

Phase 1 must have a verified completion report. Verify that:

- the ten index definitions and the deduplicated constituent union are persisted;
- historical daily OHLCV for stocks and indices is queryable;
- delivery information and source provenance are queryable where available;
- canonical security IDs, ISINs and provider instrument mappings exist;
- market sessions/dates are represented consistently in `Asia/Kolkata`;
- Phase 1 ingestion statuses and data-quality flags can be read;
- PostgreSQL migrations and tests are passing.

If Phase 1 is incomplete, do not fabricate data or build feature outputs over guessed records. Implement Phase 2 against the real Phase 1 contracts and fixtures, identify the exact upstream blocker, and mark dependent calculations `BLOCKED_UPSTREAM` or `INSUFFICIENT_HISTORY`.

### 0.3 Important history-depth correction

The master configuration includes 252-session / 52-week breakout lookbacks, but Phase 1 initially specified a minimum of 200 daily sessions. That is not sufficient to compare today's close/high against **252 prior completed sessions**.

- Minimum for a valid 252-session prior-high/low comparison on date `t`: 252 prior completed sessions plus session `t` = 253 daily observations ending on `t`.
- Preferred backfill: at least 300 daily observations per stock and index, where the provider permits it. This offers extra warm-up and resilience but does not change the defined lookback window.
- If only 200–252 observations are available, calculate all shorter-window features that have enough history, set the 52-week fields to null, and emit `INSUFFICIENT_HISTORY_252`.
- Do not use a 200-session maximum and label it as a 52-week high.
- Do not silently alter the 252-session feature into a 200-session feature.
- The agent may add a narrowly scoped Phase 1 backfill migration/job/config change to obtain the missing history. This is a dependency correction, not permission to refactor unrelated Phase 1 behavior.

---

## 1. Phase 2 objective and end-state

Phase 2 turns trusted Phase 1 market data into a deterministic, versioned analytical dataset.

At the end of Phase 2, the application must be able to:

1. Calculate market-wide context across the ten configured index series.
2. Calculate breadth across the **deduplicated selected-index universe**, not all NSE stocks.
3. Classify the market into one deterministic regime using explicit configurable thresholds and recorded evidence.
4. Calculate daily returns, momentum and relative-strength features for every stock with adequate data.
5. Resolve the correct benchmark for each stock using selected sector indices, in-universe industry peers, or a clearly labelled parent-index proxy.
6. Calculate 9/20/50 EMA and 200 SMA trend context consistently.
7. Detect prior-range and prior-high breakouts without look-ahead bias.
8. Calculate higher-high / higher-low structure without candlestick-pattern recognition.
9. Calculate volume expansion, relative volume, OBV and delivery comparisons against each stock's own history.
10. Calculate support/resistance **reference levels** for insight only.
11. Calculate VWAP/ORB-related observational features when reliable intraday bars are available, without creating an entry or order signal.
12. Persist immutable, reproducible feature snapshots with calculation version, source-data watermarks, completeness and explainable field-level states.
13. Expose market and stock features through APIs/services for Phase 3 scoring and Phase 4 research.
14. Recalculate safely after corrected source data, corporate-action adjustments or feature-code changes.

**Not the outcome:** this phase does not select stocks, assign the 100-point score, reject securities, or recommend trades. Those are later phases.

---

## 2. Strict scope lock

### 2.1 In scope

- Phase 1 data-contract integration and read-only source queries.
- Feature definitions, versioning and configuration.
- Daily stock/index feature calculations.
- Market breadth and regime calculations.
- Primary benchmark and peer-basket calculations.
- Returns, relative strength, moving averages, momentum indicators, breakout references, price structure, volume, delivery and reference levels.
- Optional intraday feature observations for daily breakout/near-breakout candidates, using bounded provider requests.
- Feature snapshots, calculation runs, provenance, coverage and diagnostics.
- Incremental recalculation and historical recomputation.
- Read-only API endpoints or service interfaces.
- Unit, integration, deterministic replay and performance tests.
- Runbook and feature dictionary.

### 2.2 Explicitly out of scope

Do **not** implement in Phase 2:

- Hard eligibility filters, liquidity exclusion decisions or regulatory eligibility decisions (Phase 3 / Phase 4).
- The 100-point score, score bands, candidate rankings or final rejection decisions (Phase 3).
- News classification, corporate-event impact scoring, result blackouts, F&O ban status, futures OI interpretation, participant-wise FII positioning, bulk/block deal interpretation or promoter/governance analysis (Phase 4).
- Anchored VWAP, Volume Profile or Fibonacci extensions as a completed product feature; keep interfaces extensible, but implement these in Phase 4 if that remains the approved roadmap.
- Trade entries, entry price, stop-loss, targets, quantities, portfolio risk, paper trades or live orders (Phase 5).
- UI redesign or dashboard replacement (Phase 6). Basic internal/admin read views are allowed only where the current app pattern makes them low-risk.
- Any instrument outside the deduplicated union of the ten selected indices.

### 2.3 Enabled analytical methods represented in Phase 2

| Method / calculation | Phase 2 behavior | Can create a trade? |
|---|---|---:|
| Market trend and breadth | Calculate and describe | No |
| Sector rotation / peer strength | Calculate relative performance and leadership | No |
| 1D/3D/5D/10D/20D momentum | Calculate and persist | No |
| Relative strength vs Nifty 50 | Calculate excess return and ratio trend | No |
| Relative strength vs primary sector/peer benchmark | Calculate excess return and ratio trend | No |
| 9/20/50 EMA, 200 SMA | Calculate levels, slopes and relationships | No |
| Breakout levels / daily breakout state | Calculate from prior completed sessions | No |
| HH/HL price structure | Calculate structural state | No |
| Volume expansion / relative volume | Calculate | No |
| Delivery percentage vs own history | Calculate where official data exists | No |
| OBV, RSI, ROC, MACD histogram | Supporting features and warnings | No |
| VWAP / ORB observations | Calculate only when supported by intraday data | No |
| Support/resistance reference levels | Display as context only | No |
| Failed-breakout flag | Mark setup as invalidated/context warning | No reversal trade |

### 2.4 Explicitly disabled

No code path in Phase 2 may generate a signal for:

- Pullback or controlled-pullback trading.
- Mean reversion.
- Gap-fill trading.
- ATR calculations or ATR-based analysis, sizing, stops or filters.
- Volatility-contraction analysis or volatility-based signals.
- Candlestick-pattern recognition or pattern-based decisions.
- Standalone support/resistance trading.
- Automatic live order placement, modification or cancellation.

Do not calculate ATR “for future use.” Do not add candlestick labels such as engulfing, hammer, doji, morning star or similar. Basic OHLC and non-pattern rolling price structure are permitted.

---

## 3. Architectural placement

### 3.1 Recommended logical modules

Adapt names to the repository's actual structure; do not force an exact directory layout if an equivalent module already exists.

```text
backend/app/
  market_features/
    __init__.py
    config.py
    contracts.py
    feature_registry.py
    calculation_runs.py
    data_access.py
    calendars.py
    quality.py
    returns.py
    moving_averages.py
    momentum.py
    relative_strength.py
    benchmarks.py
    peer_baskets.py
    breadth.py
    market_regime.py
    breakouts.py
    price_structure.py
    volume_features.py
    delivery_features.py
    vwap_orb.py
    reference_levels.py
    stock_feature_service.py
    index_feature_service.py
    market_feature_service.py
    scheduler_jobs.py
    api.py
    serializers.py
    metrics.py
    tests/
```

### 3.2 Dependency direction

- Feature modules read normalized Phase 1 data contracts.
- Feature modules do not call Upstox or NSE directly; Phase 1 adapters own external I/O.
- Feature modules write only Phase 2 feature/output tables.
- API routes read persisted snapshots and run status; they must not calculate hundreds of securities synchronously inside HTTP requests.
- Phase 3 may consume Phase 2 snapshots through stable read interfaces; it must not duplicate formulas.
- Phase 5 and charts must use the same canonical calculation service or exact persisted feature values, not reimplement EMA/RS/ORB differently.

### 3.3 Avoid a second source of truth

Reuse existing candle, index, delivery, security, constituent membership and market-calendar tables. If a table already represents the needed data, extend it using a migration rather than creating a duplicate candle store.

The feature dictionary and version registry are the source of truth for formula, units, period, availability, warm-up and intended usage.

---

## 4. Input-data contract and quality gate

### 4.1 Required input fields per stock-session

At minimum, the feature service must be able to read:

- canonical security/instrument ID;
- exchange, symbol, series, ISIN if available;
- active index membership as of the feature session;
- session date and exchange calendar identity;
- raw open, high, low, close, volume and traded value where provided;
- adjusted price series or corporate-action adjustment status;
- delivery quantity, total traded quantity and delivery percentage where available;
- tick size where available;
- source/provider ID, ingestion run ID, received timestamp and source finality status;
- per-row validation flags and duplicate/correction status.

### 4.2 Required input fields per index-session

- stable configured index ID;
- session date;
- open, high, low, close and index volume/turnover where source provides them;
- source ID, ingestion run ID, received timestamp and finality status.

### 4.3 Session date and timestamps

- All exchange session keys are `date` values in `Asia/Kolkata`, not UTC dates.
- Store UTC timestamps for ingestion/calculation audit; convert only for display.
- A daily feature for session `t` may run only after required source rows for `t` are marked final according to the Phase 1 source policy.
- Do not use a partial current-day daily candle for an end-of-day feature snapshot.
- On weekends/exchange holidays, do not create a fabricated market-session row. The scheduler should report `NO_TRADING_SESSION` or not schedule a daily feature run, consistent with existing conventions.
- Use the exchange calendar to identify session offsets. `t-5` means five prior trading sessions, not five calendar days.

### 4.4 Raw versus adjusted price series

Maintain a strict distinction:

1. **Raw tradable series:** actual reported OHLC prices and volume for current price references and future trade planning.
2. **Corporate-action-adjusted analytical series:** price series adjusted using reliable split/bonus/corporate-action factors to prevent artificial jumps in performance and indicators.
3. **Total-return series:** only if a reliable source and explicitly documented methodology include dividends. Do not label a split-adjusted series total return.

Requirements:

- Persist adjustment method, factor/source, effective date and version.
- Calculate returns and long lookback indicators using the configured adjusted series where adjustment data is reliable.
- Calculate current tradable breakout trigger/reference prices using raw current prices and adjusted historical levels translated onto the current share basis as necessary.
- If a corporate action is missing, ambiguous or cannot be reconciled, mark affected performance/technical fields `ACTION_ADJUSTMENT_UNVERIFIED`; do not calculate an apparently precise but discontinuous return.
- If only raw data are available and no material action occurred in the lookback, raw features can be calculated with `price_basis=RAW_UNADJUSTED` and a visible basis label.
- Never silently mix adjusted historical closes with unadjusted current closes in one formula.

### 4.5 Minimum data-quality conditions

Before a value can be calculated, validate:

- positive close and non-negative volume;
- `high >= max(open, close, low)` and `low <= min(open, close, high)`;
- no duplicate canonical security/session rows unless a source correction is explicitly versioned;
- aligned session date and correct security identity;
- final or explicitly accepted source status;
- adjustment-factor validity if adjusted data are used;
- no unresolved currency/unit conversion.

Do not delete bad rows silently. Retain source data in Phase 1, mark the feature input invalid and produce a field-level quality reason.

### 4.6 Missing-data policy

Every feature field must distinguish:

- `AVAILABLE` — valid calculation.
- `INSUFFICIENT_HISTORY` — not enough rows for the lookback/warm-up.
- `SOURCE_MISSING` — expected source record absent.
- `SOURCE_STALE` — source data outside accepted freshness.
- `SOURCE_NOT_FINAL` — data not final for the intended calculation.
- `INVALID_INPUT` — data failed validation.
- `ACTION_ADJUSTMENT_UNVERIFIED` — corporate-action basis unresolved.
- `NOT_APPLICABLE` — concept does not apply to this instrument or source.
- `BLOCKED_UPSTREAM` — Phase 1 prerequisite did not complete.
- `NOT_EVALUATED_BY_SCOPE` — deliberately not calculated for this phase/scope.

Rules:

- Missing is `null` plus a status/reason, never zero.
- Never forward-fill stock prices, volume or delivery values to create a feature.
- A missing delivery record does not imply 0% delivery.
- A closed exchange session is not a missing-data incident.
- Index membership and benchmark history must be aligned to the correct session and effective date.
- Feature completeness is a percentage of applicable required fields; report applicability and missingness separately.

---

## 5. Feature definition registry and versioning

Implement a registry so that every output has a stable feature ID and the exact formula/config used.

Required metadata:

- `feature_id` (stable machine key, e.g. `return_5d`, `ema_20`, `breakout_20d_status`);
- display name;
- description;
- category;
- unit (`INR`, `PERCENT`, `RATIO`, `COUNT`, `BOOLEAN`, `ENUM`, `TIMESTAMP`, etc.);
- lookback/period and required input fields;
- warm-up rule;
- formula version;
- feature-set version;
- applicable instrument types;
- whether feature is daily or intraday;
- whether it is used in selection, insight or execution later (metadata only; do not implement those decisions here);
- status/missing-data semantics;
- configuration key and default.

Every calculation run must persist:

- calculation run ID;
- session date and run type (`DAILY_EOD`, `HISTORICAL_REPLAY`, `CORRECTION_REPLAY`, `INTRADAY_OBSERVATION`);
- code release/git SHA if available;
- feature-set version and config SHA-256;
- source ingestion run IDs/data watermarks;
- input row counts and eligible/invalid counts;
- started/finished timestamps;
- status, error summary and partial-failure count;
- calculation runtime and affected security/index counts.

A feature formula change must increment the appropriate feature-set/formula version and make the old result reproducible. Do not overwrite an old snapshot with a new formula while retaining the old version label.

---

## 6. Common calculation conventions

### 6.1 Session indexing

All period references use completed trading sessions. For a feature on session `t`:

- `close[t]` is session `t` close;
- `close[t-1]` is the immediately preceding trading session close;
- `prior_20_high[t]` uses sessions `t-20` through `t-1`, excluding session `t`;
- `return_5d[t] = close[t] / close[t-5] - 1`, using five session intervals;
- historical baselines exclude the current session unless explicitly defined otherwise.

Use one shared session-calendar utility. Never implement different session-offset logic in separate modules.

### 6.2 Precision and display

- Calculate using stable numeric types (`Decimal` for financial values where required by existing code; float64 is acceptable for indicator arrays if consistently tested).
- Do not round intermediate values for scoring/decision consumers.
- Store sufficient precision (at least 8 decimal places for ratios/indicator values where the DB type allows).
- Round only at API presentation according to currency/percentage formatting.
- Store raw calculated value and display-formatted value separately only if the existing application requires it.
- Tick-size rounding belongs to Phase 5 trade planning, not Phase 2 indicator math.

### 6.3 Determinism

Given the same source row IDs/checksums, active membership snapshot, action factors, code version and config, calculation output must be byte-for-byte or numerically reproducible within the documented floating-point tolerance.

No randomization, external generative model or current-time-dependent formula is allowed in deterministic feature calculations.

### 6.4 No look-ahead bias

- All rolling breakout/reference windows exclude current session high/low unless the formula explicitly compares current value with the prior window.
- A breakout level for session `t` must have been computable using data through `t-1`.
- Future sessions must never be loaded into an as-of calculation.
- Swing pivots require later confirming bars; do not publish the pivot before its confirmation date.
- Synthetic peer baskets use only constituents and returns known for each historical session.
- Market regime on date `t` may only use index/stock information through `t` after finalization.
- Intraday features use bars timestamped at or before the feature snapshot timestamp.
- Backtests must call the same feature code with an as-of cutoff; do not calculate features on the full dataset then shift outputs incorrectly.

---

## 7. Return and momentum features

### 7.1 Required return horizons

For each stock and each of the ten configured indices, calculate:

- 1-session return;
- 3-session return;
- 5-session return;
- 10-session return;
- 20-session return.

Use the approved adjusted analytical close when valid:

`return_n[t] = adjusted_close[t] / adjusted_close[t-n] - 1`

Also retain `raw_return_n` for transparency and current market-price context. Every return must carry `price_basis`.

### 7.2 Momentum supporting indicators

Calculate, where inputs are available:

- `roc_5`, `roc_10`, `roc_20`: `close[t] / close[t-n] - 1` (same value as simple return for these horizons; expose ROC only if consumers need the named feature, and avoid duplicate independent scoring later).
- RSI(14), using Wilder's smoothing with a documented seed.
- MACD standard configuration: fast EMA 12, slow EMA 26, signal EMA 9; persist MACD line, signal line and histogram.
- OBV (see volume section).

Interpretation text must be cautious:

- RSI above 70 is not an automatic sell.
- RSI below 30 is not an automatic buy.
- Positive MACD histogram indicates the MACD line is above the signal line; it does not prove a future price rise.
- Strong momentum may persist; do not convert an overbought reading into a rejection in Phase 2.

### 7.3 Return feature status

If `n` previous session intervals do not exist, set the value to null and `INSUFFICIENT_HISTORY`. Do not substitute calendar-day returns.

---

## 8. Benchmark resolution and relative strength

### 8.1 Comparator hierarchy

For every stock, resolve a primary benchmark effective on the feature date:

1. **Selected sector index:** if the stock belongs to one or more of Nifty Bank, Nifty Financial Services, Nifty IT, Nifty Auto, Nifty Pharma or Nifty Metal, use the index that best matches its official industry classification.
2. **Synthetic in-universe industry peer basket:** if there is no directly applicable selected sector index, group only stocks inside the ten-index union using the official industry classification. Exclude the subject stock itself. Require at least 3 valid peers for each required daily return point.
3. **Parent-index proxy:** if fewer than 3 valid peers exist, use the most relevant parent selected broad index (Nifty 50, Nifty Next 50, Nifty Midcap 150 or Nifty Smallcap 250) only as a clearly labelled proxy. Record the proxy limitation and do not call it a sector index.
4. If no reliable comparator can be resolved, set benchmark features to `SOURCE_MISSING` or `NOT_APPLICABLE` as appropriate.

Keep all memberships and alternative benchmark candidates in the snapshot. Resolve the primary benchmark deterministically using official industry classification plus a versioned configurable mapping. Do not use the first list entry or arbitrary ordering as the winner.

### 8.2 Peer-basket construction

For each session:

- select eligible union constituents with the same configured/official industry group as of that session;
- exclude the subject stock;
- use point-in-time membership/industry classification;
- calculate each peer's one-session adjusted return;
- equal-weight valid peer one-session returns;
- require at least 3 valid peers for each daily basket return;
- compound daily basket returns for 3/5/10/20 sessions;
- persist constituent IDs/count and the industry-classification snapshot used.

If peer count falls below 3 on any session in the requested horizon, mark the corresponding multi-session peer return incomplete rather than silently changing the cohort or filling missing values. A separately configurable minimum coverage may be introduced only with a recorded methodological version.

Do not use the subject stock's return in its own peer-basket return.

### 8.3 Required relative-strength fields

Against Nifty 50:

- `rs_excess_1d`;
- `rs_excess_3d`;
- `rs_excess_5d`;
- `rs_excess_10d`;
- `rs_excess_20d`;
- `rs_ratio_nifty = stock_adjusted_close / nifty50_adjusted_close`;
- `rs_ratio_nifty_change_5d`;
- optional `rs_ratio_slope_5d` using a documented regression or endpoint method.

Against the primary benchmark:

- `benchmark_return_1d/3d/5d/10d/20d`;
- `rs_excess_benchmark_1d/3d/5d/10d/20d`;
- `rs_ratio_benchmark`;
- `rs_ratio_benchmark_change_5d`;
- benchmark type (`SECTOR_INDEX`, `SYNTHETIC_INDUSTRY_PEERS`, `PARENT_INDEX_PROXY`, `NONE`);
- benchmark ID and peer count/coverage.

Use percentage-point excess return, not a ratio of percentages, for `rs_excess`:

`rs_excess_5d = stock_return_5d - benchmark_return_5d`

Example: stock +4.0%, benchmark +2.0% => excess return +2.0 percentage points.

### 8.4 Benchmark limitations

- The system only observes this selected index union; it must not describe its breadth or peer basket as all-NSE breadth.
- A parent-index proxy is not sector performance.
- For a stock in multiple selected sector indices, preserve all memberships but choose one primary benchmark via official industry classification and the mapping configuration.
- Store comparator resolution explanation, such as `PRIMARY_SECTOR_INDEX:NIFTY_IT` or `SYNTHETIC_PEER_BASKET:CAPITAL_GOODS`.

---

## 9. Market index and market-regime feature engine

### 9.1 Index-level features

For all ten selected indices, calculate:

- 1D/3D/5D/10D/20D return;
- 9/20/50 EMA;
- 200 SMA;
- 20 EMA 1/3/5-session slope;
- close above/below 20 EMA, 50 EMA and 200 SMA;
- 20 EMA above/below 50 EMA;
- index 20/50/252-session high/low reference levels where enough history exists;
- relative performance vs Nifty 50 (for Nifty 50 itself mark self-comparison not applicable);
- source freshness and feature completeness.

Use the exact same functions and price-basis rules as stock features.

### 9.2 Selected-universe breadth

Calculate breadth over the deduplicated union as a whole and separately for each of the ten index memberships.

Overall universe calculations:

- advancing count: valid constituent adjusted close is higher than previous-session adjusted close;
- declining count: valid constituent adjusted close is lower than previous-session adjusted close;
- unchanged count: valid constituent adjusted close equals previous-session adjusted close within the configured price precision;
- advance/decline ratio = advances / declines; if declines = 0, return a distinct capped/null state, not infinity;
- percentage above 20 EMA;
- percentage above 50 EMA (use 50 EMA consistently, not 50 SMA);
- new 20-session high count and new 20-session low count;
- new 52-week high/low counts where 252-session history is sufficient;
- equal-weight selected-universe 1D/3D/5D return;
- breadth change over 1/3/5 sessions where history exists.

Index-specific breadth:

- calculate the same applicable statistics among the current point-in-time constituents of each index;
- a constituent belonging to multiple indices appears once in each corresponding index breadth but once only in overall deduplicated breadth.

Denominators:

- report `valid_constituent_count`, `expected_constituent_count`, `excluded_or_missing_count` and `coverage_pct`;
- do not include unresolved, invalid or missing price records as advances or declines;
- calculate percentages over valid applicable constituents and display the coverage denominator;
- if coverage falls below configured minimum, mark breadth `LOW_COVERAGE` and do not treat it as a reliable market regime input.

High/low definition:

- `new_20d_high_close`: current adjusted close exceeds the maximum adjusted daily high of the previous 20 completed sessions;
- `new_52w_high_close`: current adjusted close exceeds the maximum adjusted daily high of the previous 252 completed sessions;
- lows use the symmetric minimum prior daily low comparison;
- keep `intraday_high_touch` distinct from `confirmed_close_above_prior_high`.

### 9.3 Market regime classifier

Return exactly one primary regime per completed session:

- `STRONG_UPTREND`
- `BROAD_RECOVERY`
- `SIDEWAYS_MIXED`
- `WEAK_MARKET`
- `RISK_OFF`
- `DATA_INCOMPLETE`

The classification is a structured description, not a trade permission. Phase 3/5 will apply the actual block on new long entries.

Use configurable numeric boundaries. Initial v1 defaults are in `phase2_feature_config.yaml` and may be adjusted only through versioned configuration plus tests. Evaluate regimes in this precedence order so they cannot overlap:

**A. DATA_INCOMPLETE**

Return if Nifty 50 feature set is not final or its required moving-average history is incomplete, or overall breadth coverage is below the configured minimum. Preserve the available component evidence.

**B. RISK_OFF**

Return when either condition is true:

1. Nifty 50 close is below its falling 20 EMA, and no more than 30% of the valid selected-universe constituents are above their 20 EMA, and selected-universe A/D ratio is at or below 0.67; OR
2. At least 7 of the 10 indices are below falling 20 EMA, selected-universe breadth above 20 EMA is at or below 35%, and A/D ratio is at or below 0.75.

If a required metric is missing, the condition is not considered true; report evidence missing and fall through only if the remaining classification criteria can be evaluated. If required inputs for all regimes are unavailable, return `DATA_INCOMPLETE`.

**C. STRONG_UPTREND**

All must be true:

- Nifty 50 close > 20 EMA;
- Nifty 50 close > 50 EMA;
- Nifty 50 20 EMA is rising over 5 sessions;
- at least 60% of valid selected-universe stocks are above their 20 EMA;
- A/D ratio >= 1.50;
- breadth coverage is adequate.

**D. BROAD_RECOVERY**

All must be true:

- not `RISK_OFF` or `STRONG_UPTREND`;
- Nifty 50 5-session return is positive OR it has reclaimed its 20 EMA on a completed close;
- at least 50% of valid selected-universe stocks are above their 20 EMA;
- breadth above 20 EMA has improved over the prior 3 sessions;
- at least 6 of 10 selected indices have positive 5-session return or are above a rising 20 EMA (record which test each index satisfied).

**E. WEAK_MARKET**

All must be true:

- Nifty 50 close is below both 20 EMA and 50 EMA;
- Nifty 50 20 EMA is falling over 5 sessions;
- and either breadth above 20 EMA is below 45% or A/D ratio is below 1.0.

**F. SIDEWAYS_MIXED**

Default when data is sufficient but none of the preceding regime definitions is satisfied.

Do not add India VIX or ATR/volatility metrics. “High volatility” is not a Phase 2 regime because those inputs are excluded.

### 9.4 Market score is not calculated here

The market's 10/100 score is Phase 3. Phase 2 only persists the regime and component values/evidence. Do not assign the Phase 3 points in this phase.

### 9.5 Market insight payload

Persist a concise, factual object containing:

- regime and definition/config version;
- Nifty 50 close, returns, averages and slopes;
- overall advances/declines/A-D ratio;
- percentage above 20/50 EMA and coverage;
- 20-day/52-week highs and lows;
- each of ten indices' returns, trend status, breadth and relative performance;
- cross-index leadership ordering based on an explicitly named metric;
- sector-index versus broad-index classification;
- data-quality caveats and missing sources.

Insight wording should be generated from deterministic templates or structured data. Do not use a generative model to invent market explanations.

---

## 10. Moving averages and trend features

### 10.1 Required averages

For every stock and index with enough history:

- EMA 9;
- EMA 20;
- EMA 50;
- SMA 200.

Use adjusted analytical close where reliable. Persist the price basis.

### 10.2 EMA formula and warm-up

For period `n`:

`alpha = 2 / (n + 1)`

`EMA[t] = alpha * close[t] + (1 - alpha) * EMA[t-1]`

Use an initial SMA of the first `n` valid observations as the seed unless the repository already has a documented, tested convention. If existing convention differs, preserve it only if it is internally consistent and update the feature dictionary and tests. Do not mix seeding conventions between chart, backtest and feature engine.

200 SMA:

`SMA200[t] = mean(close[t-199 : t+1])`

The current session is included for the current SMA value; it is not a breakout reference window.

### 10.3 Required average relationships/slopes

- `ema20_slope_1 = ema20[t] / ema20[t-1] - 1`;
- `ema20_slope_3 = ema20[t] / ema20[t-3] - 1`;
- `ema20_slope_5 = ema20[t] / ema20[t-5] - 1`;
- `ema50_slope_5 = ema50[t] / ema50[t-5] - 1`;
- close above/below each average;
- EMA20 above/below EMA50;
- EMA9 above/below EMA20;
- 50 EMA above/below 200 SMA.

`ema20_rising` is true only when `ema20[t] > ema20[t-5]`; preserve the actual slope percentage as well. If the comparison session is absent, status is `INSUFFICIENT_HISTORY`.

Do not create a crossover trade signal. Crossovers and alignment are descriptive context only.

---

## 11. Breakout and consolidation-reference calculations

### 11.1 Breakout reference levels

For stock session `t`, calculate references from the prior completed sessions, excluding `t`:

- `prior_5d_high` / `prior_5d_low`;
- configurable `prior_range_high` / `prior_range_low` for 5–20 session consolidation windows;
- `prior_20d_high` / `prior_20d_low`;
- `prior_50d_high` / `prior_50d_low`;
- `prior_252d_high` / `prior_252d_low` where history exists;
- prior week high/low from completed exchange weeks;
- prior month high/low from completed calendar months that contain exchange sessions.

Use adjusted historical highs/lows transformed to the current price basis when corporate actions require it. Store raw source level and normalized current-basis level with their calculation method.

### 11.2 Breakout types

Use explicit types:

- `RANGE_5_20D`;
- `HIGH_20D`;
- `HIGH_50D`;
- `HIGH_52W`.

For a session `t`, the reference level is established before the current session. A daily close is considered above the level only if:

`close[t] > reference_level[t] + max(tick_size, reference_level[t] * configured_buffer_pct)`

Default buffer: 0.10%, subject to stock tick-size rules. This is a descriptive feature and not the final Phase 3 eligibility test.

Persist:

- reference level and level date/window;
- session high/low/close;
- distance of close from level (%);
- current volume ratio;
- whether price touched/penetrated it intraday;
- whether the daily close confirmed above it;
- first observed breakout date if tracked;
- failed-breakout/invalidation state.

### 11.3 Breakout states

Allowed descriptive states:

- `NO_BREAKOUT`;
- `APPROACHING_LEVEL` — price is below a valid reference and within configurable 0–2% distance;
- `INTRADAY_PENETRATION_ONLY` — session high crossed level but close did not confirm;
- `CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME` — close above level but volume feature is weak/missing;
- `CONFIRMED_DAILY_BREAKOUT` — close above the level and required volume confirmation is present;
- `FAILED_BREAKOUT` — after a prior close-confirmed breakout, a later completed close returns below the invalidation reference according to configured rule;
- `DATA_INCOMPLETE`.

The final Phase 3 strict candidate logic may apply additional market/sector/eligibility rules. A Phase 2 `CONFIRMED_DAILY_BREAKOUT` is not itself a stock recommendation or trade.

### 11.4 Failed breakout definition

Initial descriptive invalidation rule:

- a stock has a prior `CONFIRMED_DAILY_BREAKOUT` reference;
- a later completed daily close is below the breakout level minus configured buffer;
- the reference has not been superseded by a new valid base/breakout event.

Persist the first failure date, close, level and number of sessions since breakout. This is an invalidation warning only; do not generate a short/reversal/mean-reversion signal.

### 11.5 Consolidation width (descriptive only)

A 5–20 session range may be described as narrow/range-bound only if a configurable close/high-low range measure meets an explicitly configured fixed percentage threshold. Do not calculate ATR or rolling standard-deviation/volatility contraction. This is context for locating a prior resistance reference, not a separate strategy or signal. If the range-width threshold has not been validated, display the numerical range and label it `UNCLASSIFIED_RANGE`, not “low volatility.”

---

## 12. Price structure without candlestick patterns

### 12.1 Higher-high / higher-low windows

For each daily stock feature date:

- recent five-session window = `t-4` through `t`;
- previous non-overlapping five-session window = `t-9` through `t-5`;
- `higher_high = max(high_recent) > max(high_previous)`;
- `higher_low = min(low_recent) > min(low_previous)`.

Calculate using corporate-action-consistent analytical prices and store raw level equivalents when needed.

### 12.2 Structure state

- `HIGHER_HIGH_AND_HIGHER_LOW`;
- `HIGHER_HIGH_ONLY`;
- `HIGHER_LOW_ONLY`;
- `LOWER_HIGH_AND_LOWER_LOW`;
- `MIXED_STRUCTURE`;
- `INSUFFICIENT_HISTORY`.

Also persist the exact comparison levels and windows. Do not interpret this as a candlestick pattern or a standalone buy signal.

### 12.3 Confirmed rolling swing points

Optional swing high/low references may use a configurable pivot method (default 3 completed sessions left and 3 completed sessions right). A pivot centered on date `p` becomes knowable only after the third right-hand session has completed. Set `confirmed_at_session = p + 3 sessions`. It may be shown in an as-of feature snapshot only when `confirmed_at_session <= t`.

Do not retrospectively mark a pivot as known before it was confirmed. This prevents hidden look-ahead bias.

---

## 13. Volume participation features

### 13.1 Daily volume baselines

For stock session `t`, calculate:

- prior-20-session mean volume, excluding `t`;
- prior-20-session median volume, excluding `t`;
- prior-60-session mean/median where available;
- traded value/turnover baselines when sourced;
- `volume_ratio_20d_mean = volume[t] / mean(volume[t-20:t-1])`;
- `volume_ratio_20d_median = volume[t] / median(volume[t-20:t-1])`.

If baseline is zero, null, or invalid, set status accordingly; do not divide by zero.

### 13.2 Relative volume interpretation bands

For display only:

- `VERY_HIGH`: ratio >= 2.0x;
- `HIGH`: 1.5x <= ratio < 2.0x;
- `NORMAL`: 1.0x <= ratio < 1.5x;
- `LOW`: ratio < 1.0x;
- `UNKNOWN`: data incomplete.

Store the actual ratio. Bands do not create a trade signal or final score.

### 13.3 Close location in daily range

Calculate a numerical close-location value without candlestick-pattern recognition:

`close_location = (close - low) / (high - low)`

- 1.0 = close at high;
- 0.5 = close at range midpoint;
- 0.0 = close at low.

If high equals low, return null with `NOT_APPLICABLE` or `INVALID_INPUT` as appropriate. Do not label the bar as a named bullish/bearish candlestick pattern.

### 13.4 OBV

Use a fixed documented convention:

- if close[t] > close[t-1], OBV[t] = OBV[t-1] + volume[t];
- if close[t] < close[t-1], OBV[t] = OBV[t-1] - volume[t];
- if close[t] = close[t-1], OBV[t] = OBV[t-1].

Persist cumulative OBV and optional 5/10-session OBV direction/slope. Store initialization method and history coverage. OBV is a volume/price participation proxy, not proof of institutional accumulation.

---

## 14. Delivery participation features

### 14.1 Required source fields

Use Phase 1 official/licensed security-wise delivery values:

- traded quantity;
- deliverable quantity;
- delivery percentage;
- trade date;
- exchange and series;
- source/report ID and finality/quality status.

Calculation cross-check:

`delivery_pct_calculated = deliverable_qty / traded_qty * 100`

If source-reported delivery percentage differs from the calculated value beyond the configured rounding tolerance, create a data-quality event and preserve both values. Do not silently choose one without the source contract's documented rule.

### 14.2 Stock-specific baselines

Calculate:

- prior-20-session median delivery percentage excluding the current session;
- prior-60-session median where available;
- current delivery / prior-20 median ratio;
- change versus own prior median in percentage points;
- delivery-quantity ratio to prior-20 baseline where the denominator is valid.

Example: delivery percentage rising from a stock's own 28% median to 42% is a 1.50x comparison; it must not be compared against another stock's absolute delivery percentage as though the markets were identical.

### 14.3 Delivery state

- `ABOVE_OWN_20D_MEDIAN`;
- `NEAR_OWN_20D_MEDIAN`;
- `BELOW_OWN_20D_MEDIAN`;
- `MISSING_OFFICIAL_DELIVERY`;
- `INSUFFICIENT_HISTORY`;
- `INVALID_DELIVERY_DATA`.

Default near band can be ±5% relative to the baseline, defined in configuration. These states are descriptive only. Never label delivery expansion as confirmed institutional accumulation.

---

## 15. VWAP, opening range and intraday relative-volume observations

### 15.1 Scope limitation

These are observational features in Phase 2. Phase 5 owns entry confirmation and any trade-plan creation. Phase 2 must not publish `BUY`, `ENTER`, `ORDER_READY` or a similar state.

### 15.2 Data requirements

- Use provider-sourced intraday bars with timestamps, OHLCV and instrument identity.
- Preserve provider interval and timezone semantics.
- Reject incomplete/duplicated intervals and bars outside the regular NSE session unless an explicitly supported session type is introduced.
- Do not fabricate intraday volume from daily volume.

### 15.3 Intraday scan scope and rate limits

To prevent excessive provider calls:

- Daily stock features are calculated for every constituent in the union.
- Intraday observations are calculated for every stock only if the provider entitlement, call budget and service capacity support it.
- Initial default is `POTENTIAL_BREAKOUT_ONLY`: enqueue intraday requests for stocks whose daily feature indicates a valid prior breakout reference within the configured 2% approach band, an intraday penetration, or a confirmed daily breakout, plus any separately configured manual watchlist item within the approved ten-index universe.
- Every other stock receives `NOT_EVALUATED_NOT_INTRADAY_CANDIDATE`, not a false/neutral VWAP result.
- Candidate selection for this bounded data-fetch step uses raw feature flags only; it is not a ranking or trade recommendation.
- Queue requests with provider token-bucket limits, bounded concurrency, retry-after support and per-symbol failure isolation.

### 15.4 Session VWAP

True trade-level VWAP:

`VWAP = sum(trade_price * trade_quantity) / sum(trade_quantity)`

If the source provides only OHLCV bars, calculate a visibly labelled bar proxy:

`bar_proxy_vwap = sum(((high + low + close) / 3) * volume) / sum(volume)`

Persist `vwap_method = TRADE_LEVEL_EXACT`, `BAR_PROXY_TYPICAL_PRICE`, or `UNAVAILABLE`. Never call a bar proxy “exchange-exact VWAP.”

For intraday feature snapshots, include:

- session VWAP/proxy value;
- current/last completed bar close above/below VWAP;
- distance from VWAP in percentage;
- source and method;
- snapshot timestamp.

### 15.5 Opening range

Default opening range: 09:15:00–09:30:00 IST, first 15 minutes of regular trading.

- Prefer 1-minute bars aggregated from 09:15 through 09:29 inclusive.
- If only a provider's 15-minute bar exists, validate whether its timestamp represents the start or end boundary and confirm that it exactly covers the first 15-minute range.
- Calculate opening-range high, low and midpoint only after the range is complete.
- Store `orb_status = PENDING` before 09:30, then `AVAILABLE` or a precise missing-data state.
- Do not use bars from 09:30 onward in the opening-range high/low.

### 15.6 Same-time-of-day relative volume

For each intraday interval bucket (e.g. 09:30–09:45), compare its volume with the same interval from prior completed sessions:

`intraday_rvol_bucket = current_bucket_volume / mean(prior_same_bucket_volumes)`

Exclude the current session from its historical baseline. Store valid baseline count and interval definition. Never compare a 09:30 15-minute volume with a full-day volume baseline.

### 15.7 Intraday data status

Possible states:

- `AVAILABLE`;
- `PENDING_SESSION`;
- `NOT_EVALUATED_NOT_INTRADAY_CANDIDATE`;
- `PROVIDER_UNAVAILABLE`;
- `INSUFFICIENT_INTRADAY_HISTORY`;
- `INVALID_INTRADAY_BARS`;
- `RATE_LIMIT_DEFERRED`;
- `SOURCE_STALE`.

No entry trigger is created in Phase 2.

---

## 16. Support/resistance and reference-level insights

### 16.1 Why these values exist

The user explicitly wants important support/resistance levels on each stock's insight page. Calculate them as approximate chart references only. Do not build a standalone support/resistance strategy and do not claim that a level will hold.

### 16.2 Required reference levels

Where enough data exists, calculate and persist:

- prior 20-session high and low;
- prior 50-session high and low;
- prior 252-session high and low;
- previous completed week high and low;
- previous completed month high and low;
- last confirmed rolling swing high and low (pivot method with confirmation delay);
- current daily breakout reference(s);
- next overhead reference above current close;
- nearest lower reference below current close.

### 16.3 Level metadata

Every level must include:

- `level_type`;
- raw price and adjusted/current-basis price if applicable;
- source window or pivot date;
- `known_from_session` / confirmation session;
- calculation method and formula version;
- source IDs and adjustment status;
- distance from current close in INR and percentage;
- strength label only if a later, separately defined/validated methodology is approved. In Phase 2, do not fabricate “strong” or “weak” support labels.

### 16.4 Level grouping

Multiple calculated references can cluster around similar values. If grouping is implemented, record every source level and the deterministic tolerance used. Do not merge prices with a large fixed rupee band across low-priced and high-priced stocks; use a configurable percentage/tick-aware rule. Phase 2 may simply list sorted levels without clustering.

### 16.5 Use constraints

- Prior high can serve as breakout reference.
- Overhead reference can inform target feasibility later.
- Lower reference can be displayed as downside context.
- None of these alone can create a buy/sell decision.

---

## 17. Data model and persistence contract

Reuse existing tables where appropriate. These are logical contracts; adjust naming to repository conventions without dropping required semantics.

### 17.1 `feature_definition_registry`

Suggested fields:

- `id`;
- `feature_id` unique per feature/formula version;
- display name/category/description;
- unit and value type;
- period/lookback;
- formula and formula version;
- warm-up requirement;
- source dependencies;
- applicability;
- configuration key/default;
- active flag and created timestamp.

### 17.2 `feature_calculation_runs`

Suggested fields:

- `id` UUID;
- session date;
- run type;
- status (`QUEUED`, `RUNNING`, `PARTIAL`, `COMPLETED`, `FAILED`, `CANCELLED`);
- feature-set version;
- config hash;
- code SHA/release if available;
- source watermark(s)/Phase 1 ingestion run references;
- expected, processed, successful, incomplete and failed security/index counts;
- start/end timestamps and duration;
- error summary;
- parent run/replay reason when recomputing a past session.

### 17.3 `stock_daily_feature_snapshots`

At minimum:

- stable security ID;
- session date;
- calculation run ID;
- feature-set version;
- data revision/source watermark;
- price basis and adjustment-factor version;
- returns 1/3/5/10/20;
- RSI/ROC/MACD/OBV fields;
- EMA9/20/50 and SMA200;
- moving-average slopes/relationships;
- Nifty and primary benchmark returns/relative-strength values;
- benchmark type/ID/peer count/resolution reason;
- HH/HL state and comparison levels;
- breakout references/types/status/distances;
- volume baselines/ratios/close-location;
- delivery values/baselines/ratios/status;
- feature coverage percentage;
- overall feature status and JSON quality reasons;
- created timestamp.

A normalized child table or JSONB may store variable-length breakout references/levels. Keep frequently queried values in indexed columns; do not create a huge unindexed JSON blob as the only representation.

### 17.4 `index_daily_feature_snapshots`

Persist same index-level return/EMA/SMA/high-low features and source quality fields.

### 17.5 `market_breadth_snapshots`

Persist:

- scope = `SELECTED_UNIVERSE` or `INDEX_MEMBERSHIP`;
- related index ID if applicable;
- session date/run ID;
- advancing/declining/unchanged counts;
- A/D ratio and status;
- above-20/50-EMA counts/percentages;
- new-high/new-low counts;
- expected/valid/missing counts and coverage;
- equal-weight returns;
- previous breadth comparison values.

### 17.6 `market_regime_snapshots`

Persist:

- session date/run ID;
- regime enum;
- classifier/config version;
- individual boolean tests;
- input values used;
- missing inputs and caveats;
- human-readable deterministic evidence text;
- classification timestamp.

### 17.7 `peer_basket_snapshots`

Persist:

- session date;
- subject stock ID or reusable industry basket ID;
- industry classification and source/effective date;
- member security IDs or immutable membership snapshot reference;
- valid member count;
- per-session basket return and compounded multi-session values;
- source data watermark and formula version.

### 17.8 `stock_intraday_feature_snapshots`

Persist:

- security/session/timestamp/interval;
- feature run ID and provider bar source IDs;
- VWAP value/method;
- ORB high/low/midpoint/status;
- current bar close relative to VWAP/ORB;
- same-time-of-day volume baseline/ratio;
- data status and provider rate-limit/deferred state.

### 17.9 `support_resistance_reference_levels`

Persist normalized level records with source window/pivot, current-basis/raw price, known-from session, distance, status and formula version.

### 17.10 Constraints and indexing

- Unique constraint for each entity/session/feature-set/data-revision snapshot.
- Foreign keys to canonical instrument/index and calculation run.
- Index by `(session_date, security_id)`, `(security_id, session_date DESC)`, `(feature_set_version, session_date)` and benchmark/index identifiers used in queries.
- Prevent duplicate active snapshots for the same key/version/watermark.
- Use immutable run-linked snapshots; corrections create a new data revision/run rather than unexplained in-place edits.
- Partition large timeseries tables by month/quarter only if the existing DB and retention plan support it; do not introduce premature partition complexity.
- Add retention/archival policy for raw intraday bars and derived snapshots, but do not delete source records required for backtesting/audit.

---

## 18. Calculation jobs, incremental processing and recovery

### 18.1 EOD calculation workflow

The end-of-day feature job runs only after Phase 1 reports required source inputs final, or records a partial run with precise source gaps.

Recommended stage order:

1. Resolve exchange session and active universe membership snapshot.
2. Verify Phase 1 input watermarks and coverage.
3. Calculate index features for all ten indices.
4. Calculate stock returns, moving averages and momentum.
5. Resolve primary benchmark for every stock.
6. Calculate sector index/peer basket returns and relative strength.
7. Calculate breadth and market regime.
8. Calculate breakout references/status and HH/HL structure.
9. Calculate volume and delivery features.
10. Calculate support/resistance reference levels.
11. Queue bounded intraday observations where applicable.
12. Validate output row counts, feature completeness and deterministic checks.
13. Mark the run `COMPLETED` only when all required daily stock/index rows are processed; otherwise `PARTIAL` with exact counts.

The stage order may be parallelized safely after dependencies are explicit. Do not calculate market regime before all required stock/index features and breadth inputs are complete.

### 18.2 Daily coverage rule

A stock with invalid/missing Phase 1 data still requires a Phase 2 outcome row for the session:

- `COMPLETE`;
- `PARTIAL_FEATURES`;
- `INSUFFICIENT_HISTORY`;
- `BLOCKED_UPSTREAM`;
- `INVALID_INPUT`.

No stock should disappear silently from the feature run ledger.

### 18.3 Incremental update

- On a new session, calculate only the new feature date plus necessary warm-up input history.
- For corrections to older data, find all dependent later features and enqueue a replay from the earliest changed session through the latest affected session.
- For a corporate action adjustment factor change, replay all affected lookback windows and dependent moving-average/return/benchmark/breadth values.
- For feature formula/config version changes, create a new versioned calculation history; do not rewrite old values as if they had always been calculated using the new formula.
- Persist checkpoints per partition/batch and each completed calculation stage.

### 18.4 Idempotency

- A retry for identical inputs/version must not create duplicate active output rows.
- Use deterministic uniqueness keys and upsert/replay semantics.
- Calculation run IDs distinguish attempts; source watermarks and feature versions distinguish data/result revisions.
- Re-running a completed session with identical version/data should produce the same result and an auditable no-op or superseding run.

### 18.5 Worker resilience

- No full-universe calculation inside a FastAPI request.
- Use bounded worker concurrency and batch sizes.
- Per-stock calculation exceptions must not fail all other securities.
- Retain retryable versus non-retryable failure types.
- Use bounded retry with exponential backoff and jitter for transient database/provider dependencies; the calculation stage itself should normally read normalized DB data and not call providers.
- A worker restart resumes from the last committed checkpoint.
- Do not mark a partially processed run `COMPLETED`.
- A calculation failure must not delete the last known valid snapshot; mark the new run failed/partial and make freshness visible.

---

## 19. API/service contracts

Use existing route conventions. Suggested read-only endpoints:

### 19.1 Market-level

- `GET /api/market-features/latest`
- `GET /api/market-features/{session_date}`
- `GET /api/market-breadth/latest`
- `GET /api/market-regime/latest`
- `GET /api/index-features/{index_code}/latest`
- `GET /api/index-features/{index_code}?from=YYYY-MM-DD&to=YYYY-MM-DD`

### 19.2 Stock-level

- `GET /api/stocks/{security_id}/features/latest`
- `GET /api/stocks/{security_id}/features?from=YYYY-MM-DD&to=YYYY-MM-DD`
- `GET /api/stocks/{security_id}/levels/latest`
- `GET /api/stocks/{security_id}/intraday-features/latest`

### 19.3 Operations

- `GET /api/feature-runs/latest`
- `GET /api/feature-runs/{run_id}`
- `GET /api/feature-runs/{run_id}/coverage`
- `POST /api/feature-runs/{session_date}/replay` only if authenticated/admin-protected and consistent with existing operations controls.

### 19.4 Response envelope

Every API response should include:

- `as_of_session`;
- `calculated_at`;
- `feature_set_version`;
- `calculation_run_id`;
- `data_status`;
- `coverage`;
- `price_basis` where relevant;
- feature values plus individual status/reason for missing fields.

Do not make consumers infer missingness from a zero or absent JSON key.

### 19.5 Example stock-feature response

```json
{
  "security": {"symbol": "EXAMPLE", "exchange": "NSE", "series": "EQ"},
  "as_of_session": "2026-12-01",
  "calculated_at": "2026-12-01T11:00:00Z",
  "feature_set_version": "2.0.0",
  "calculation_run_id": "run-id",
  "data_status": "COMPLETE",
  "price_basis": "SPLIT_BONUS_ADJUSTED",
  "returns": {
    "1d": {"value": 0.012, "status": "AVAILABLE"},
    "3d": {"value": 0.026, "status": "AVAILABLE"},
    "5d": {"value": 0.041, "status": "AVAILABLE"},
    "10d": {"value": 0.052, "status": "AVAILABLE"},
    "20d": {"value": 0.083, "status": "AVAILABLE"}
  },
  "relative_strength": {
    "nifty50_excess_5d": {"value": 0.019, "status": "AVAILABLE"},
    "benchmark_type": "SECTOR_INDEX",
    "benchmark_code": "NIFTY_IT",
    "benchmark_excess_5d": {"value": 0.011, "status": "AVAILABLE"},
    "resolution_reason": "PRIMARY_SECTOR_INDEX:NIFTY_IT"
  },
  "trend": {
    "ema9": 101.2,
    "ema20": 99.8,
    "ema50": 96.4,
    "sma200": 88.5,
    "ema20_rising_5d": true,
    "close_above_ema20": true
  },
  "breakout": {
    "type": "HIGH_20D",
    "reference_level": 102.0,
    "distance_pct": 0.8,
    "state": "APPROACHING_LEVEL",
    "volume_ratio_20d": 1.12
  },
  "delivery": {
    "delivery_pct": 48.5,
    "prior_20d_median_pct": 42.0,
    "ratio_to_own_median": 1.155,
    "status": "ABOVE_OWN_20D_MEDIAN"
  },
  "price_structure": {"state": "HIGHER_HIGH_AND_HIGHER_LOW"},
  "reference_levels": [],
  "feature_coverage_pct": 96.0,
  "quality_warnings": []
}
```

This is an illustrative schema only. Do not insert these example prices/returns as production data.

---

## 20. Feature coverage and diagnostics

### 20.1 Coverage dimensions

Report separate coverage metrics for:

- all expected universe members;
- stock daily price history;
- index daily history;
- returns/momentum;
- moving averages;
- 252-session high/low features;
- benchmark resolution;
- relative strength;
- daily volume baselines;
- delivery features;
- support/resistance references;
- intraday feature observations (with not-evaluated-by-scope separate from missing).

### 20.2 Feature quality ledger

For each security/session and feature group, persist:

- required input count;
- available input count;
- missing source fields;
- warm-up limitation;
- action-adjustment warning;
- calculation error if present;
- last valid prior snapshot date;
- expected next refresh.

### 20.3 Operational metrics

At minimum:

- `feature_calculation_runs_total{status}`;
- `feature_calculation_duration_seconds`;
- `feature_securities_expected_total`;
- `feature_securities_processed_total`;
- `feature_securities_incomplete_total{reason}`;
- `feature_data_coverage_pct{feature_group}`;
- `feature_replay_jobs_total`;
- `feature_duplicate_write_prevented_total`;
- `peer_benchmark_resolution_total{type}`;
- `intraday_feature_queue_depth`;
- `intraday_provider_deferred_total{reason}`.

Do not use security symbols as high-cardinality metric labels. Put detailed per-symbol explanations in database/run reports.

### 20.4 Alerts

Alert or surface an operational warning when:

- latest feature run is absent after the expected EOD window;
- the run is partial or failed;
- fewer than expected stock/index rows are produced;
- breadth coverage falls below configured minimum;
- many stocks unexpectedly become `INSUFFICIENT_HISTORY`;
- benchmark resolution fails for a material part of the universe;
- a formula/config version changes without an accompanying migration/release note;
- feature snapshots are stale relative to the latest final Phase 1 data.

---

## 21. Performance and scale requirements

The ten index constituent lists overlap. The feature engine must process the **deduplicated union**, not process the same stock once for every index membership when calculating total-universe stock features.

Requirements:

- Batch database reads by session/security ID.
- Prefer vectorized calculations for arrays of historical bars when they remain deterministic and testable.
- Do not perform one DB query per feature per stock (avoid N+1 patterns).
- Cache immutable session calendars, index membership snapshots and benchmark mappings for one run.
- Calculate each stock's daily features once per session/feature version; reuse them for index membership breadth aggregation.
- Calculate each industry peer basket once per industry/session where possible, while still excluding the subject stock in the subject's own comparison where required.
- Persist in bounded transactions; do not hold one transaction open for the entire universe.
- Use bounded workers; avoid spawning one process per stock.
- Keep calculation and API latency metrics.

Acceptance performance target on the actual project environment (not a guessed laptop benchmark): with the current deduplicated universe, 300-session histories and production-like PostgreSQL data, complete the daily EOD feature calculation within 10 minutes on the agreed worker configuration, excluding upstream provider download time. If the environment cannot meet this, record baseline, bottleneck and a measurable optimization plan; do not hide a timeout or mark the run complete early.

The first benchmark must record hardware/container limits, DB version, row counts, worker concurrency and runtime so subsequent measurements are comparable.

---

## 22. Automated test requirements

Use deterministic fixtures with dates, session calendars, price bars, index bars, volume and delivery rows. Tests must cover formulas, boundaries, missingness, replay and no-lookahead.

### 22.1 Return tests

- Exact 1/3/5/10/20-session return values.
- No calendar-day substitution across weekends/holidays.
- Correct null/status for insufficient history.
- Correct split/bonus adjustment behavior.
- No mixing raw and adjusted series.

### 22.2 Moving-average tests

- EMA seed and recurrence for 9/20/50.
- 200 SMA rolling window.
- EMA slope 1/3/5.
- Exact equality/rounding behavior at thresholds.
- Missing session handling and warm-up states.
- Same output from full-history and incremental calculation paths.

### 22.3 Relative-strength and benchmark tests

- Excess return uses percentage-point subtraction.
- Nifty 50 self-relative status is `NOT_APPLICABLE`.
- Sector index selected when the industry mapping matches.
- Multiple sector membership resolved deterministically.
- Synthetic peer basket excludes the subject stock.
- Basket requires at least 3 valid peers per required session.
- Parent-index proxy is labelled as proxy.
- Peer basket uses point-in-time industry and membership, not current membership for past dates.
- Missing benchmark data produces null/status, not zero.

### 22.4 Breadth and market-regime tests

- Overall breadth deduplicates multi-index constituents.
- Per-index breadth includes current members of that index.
- Missing/invalid stocks are omitted from advance/decline denominator and reported in coverage.
- A/D with zero declines is not infinity.
- Each regime threshold at and just around its boundary.
- Regime precedence is deterministic: DATA_INCOMPLETE, RISK_OFF, STRONG_UPTREND, BROAD_RECOVERY, WEAK_MARKET, SIDEWAYS_MIXED.
- Insufficient coverage cannot silently classify market as strong.
- India VIX and ATR are not queried or referenced.

### 22.5 Breakout tests

- Prior high excludes current day's high.
- Current close above prior level can confirm; intraday touch with close below cannot.
- Correct 5–20D / 20D / 50D / 252D windows.
- 252D status null until 252 prior completed sessions exist.
- Buffer uses max(tick size, configured percentage buffer).
- Failed breakout only after a previous confirmed daily breakout.
- Near-level distance is signed and directionally correct.
- No future data is used.

### 22.6 Price-structure and pivot tests

- Non-overlapping five-session windows are correct.
- HH/HL classifications are correct on known fixtures.
- Pivot becomes available only after all right-side confirmation bars complete.
- A backdated pivot is not visible in snapshots earlier than `known_from_session`.
- No candlestick-pattern detector exists or is called.

### 22.7 Volume and delivery tests

- Today's volume excluded from its 20-session baseline.
- Mean, median and ratios correct.
- Same-time intraday bucket compared with the same bucket only.
- OBV add/subtract/flat convention.
- Close-location undefined for zero-range bars.
- Delivery percent calculation and provider comparison.
- Delivery baseline excludes current date.
- Missing delivery never becomes zero or bullish.

### 22.8 VWAP and ORB tests

- True trade-level versus bar-proxy VWAP labels are distinct.
- Bar-proxy formula correct.
- 09:15–09:30 range excludes bars starting at/after 09:30.
- Provider start/end timestamp semantics are normalized correctly.
- ORB remains pending before 09:30.
- Relative-volume baseline is same time-of-day and excludes current session.
- Non-candidate stocks show `NOT_EVALUATED_NOT_INTRADAY_CANDIDATE`.
- No Phase 2 entry/buy/order-ready state is returned.

### 22.9 Support/resistance tests

- Each listed level has a calculation window/date and source.
- Previous week/month use completed periods.
- Pivot level is unavailable before confirmation date.
- Levels are not labelled guaranteed support/resistance or standalone signals.

### 22.10 Persistence/replay/API tests

- Unique constraints prevent duplicate active snapshots.
- Same-input replay is idempotent and deterministic.
- Corrected older input triggers downstream replay.
- New formula version does not overwrite old formula results.
- Every universe member gets an outcome row even if data is missing.
- API includes `as_of_session`, run/version, coverage and field-level status.
- API routes do not trigger full-universe calculations synchronously.
- Existing regression suite remains green.

### 22.11 Performance tests

- Run against the actual deduplicated union size plus a 20% safety margin.
- Measure query counts and prove there is no N+1 read pattern.
- Confirm bounded worker count and memory use.
- Verify EOD feature completion target or document an evidence-based bottleneck.

---

## 23. Acceptance criteria — all required

Phase 2 may be marked complete only when:

1. Feature calculation is implemented in the existing Track B backend.
2. Phase 1 source contracts are reused; no duplicate market-data pipeline was created.
3. Returns 1/3/5/10/20 are calculated using trading sessions and a declared price basis.
4. 9/20/50 EMA and 200 SMA are calculated consistently with documented warm-up.
5. RSI(14), MACD(12,26,9), ROC and OBV supporting features are calculated where available.
6. Relative strength versus Nifty 50 and the resolved primary benchmark is calculated with the correct percentage-point formula.
7. Benchmark resolution distinguishes sector index, synthetic in-universe peers and parent-index proxy.
8. Peer baskets exclude the subject stock and use point-in-time constituents.
9. Breadth is calculated for the deduplicated selected universe and separately for each selected index.
10. All ten index feature series are generated.
11. Market regime returns exactly one documented state per valid session and includes evidence.
12. Breakout references exclude current-session data from the prior window.
13. HH/HL structure is calculated without candlestick-pattern logic.
14. Volume and delivery comparisons use each stock's own prior historical baseline.
15. Support/resistance references are shown as context only and include provenance.
16. VWAP/ORB observations are correctly labelled, rate-limited and do not create entry signals.
17. No ATR, volatility, pullback, mean-reversion, gap-fill or candlestick-pattern code was introduced.
18. Every universe member receives a complete/partial/incomplete feature outcome.
19. Feature versions, data watermarks, coverage and replay lineage are persisted.
20. Worker retries/restarts and historical corrections are tested.
21. Unit/integration/API/performance tests pass; existing application tests remain green.
22. Phase 2 runbook and feature dictionary are complete.
23. No Phase 3 scoring/ranking, Phase 4 catalyst interpretation or Phase 5 trading logic has been implemented.

If any criterion is blocked by a source, entitlement, licence or environment dependency, state `BLOCKED` with evidence. Do not mark Phase 2 fully complete.

---

## 24. Required coding-agent deliverables

At completion, produce:

1. Actual source-code changes in the existing repository.
2. Database migrations and rollback notes.
3. Feature definition registry and versioned configuration.
4. Daily/incremental/replay calculation jobs.
5. Read-only APIs/services.
6. Unit and integration test files.
7. Test command output and test summary.
8. `phase2_feature_dictionary.md` with formula, unit, lookback, warm-up, price basis and missing-data semantics for every feature.
9. `phase2_calculation_runbook.md` with schedule, rerun, correction replay and failure-recovery instructions.
10. `phase2_data_quality_report.md` with coverage by feature group, stock and index; list of missing/invalid data and reasons.
11. `phase2_performance_report.md` with environment, volume, runtime, query counts and resource measurements.
12. Changed-file list, schema diff and known limitations.
13. Explicit confirmation that no trade score, stock ranking, entry/stop/target or live order code was added.

### 24.1 Required final report format

```text
PHASE 2 IMPLEMENTATION REPORT
Status: COMPLETE | PARTIAL | BLOCKED
Repository commit:
Feature set version:
Config hash:
Database migrations:

Universe:
- Expected unique stocks:
- Processed stocks:
- Complete feature rows:
- Partial/incomplete rows:
- Missing/unresolved inputs:

Market/index:
- Index series processed: /10
- Breadth status:
- Market regime status:

Feature coverage:
- Returns:
- EMA/SMA:
- Relative strength/benchmark:
- Breakout/price structure:
- Volume/OBV:
- Delivery:
- Support/resistance references:
- Intraday VWAP/ORB:

Tests:
- Unit:
- Integration:
- API:
- Regression:
- Performance:

Performance:
- Runtime:
- Worker count:
- DB query count:
- Peak memory:

Failures and blockers:
Known limitations:
Out-of-scope items confirmed absent:
Acceptance criteria passed/failed:
```

---

## 25. Exact implementation order

Follow this order to reduce rework:

1. Phase 1 integration check and history-depth correction (253 minimum / 300 preferred).
2. Feature registry, configuration loader, calculation-run model and status enums.
3. Session/date utilities and raw/adjusted price-basis utilities.
4. Returns and momentum feature functions.
5. EMA/SMA and slope functions.
6. Benchmark resolution and synthetic peer-basket engine.
7. Relative-strength calculations.
8. Ten-index daily features, selected-universe breadth and per-index breadth.
9. Deterministic market-regime classifier and evidence object.
10. Breakout references and breakout descriptive state.
11. HH/HL structure and confirmed rolling swing pivots.
12. Volume, relative volume, close-location and OBV.
13. Delivery history comparisons.
14. Support/resistance reference-level persistence.
15. Bounded intraday VWAP/ORB and same-time-volume observations.
16. Orchestration, incremental replay, idempotency and fault isolation.
17. Read-only APIs and diagnostics.
18. Formula, integration, replay, no-lookahead, regression and performance tests.
19. Feature dictionary, runbook, data-quality and performance reports.

Do not begin Phase 3 until this Phase 2 acceptance report is delivered and verified.

---

## 26. Non-negotiable principles

- Calculate every configured stock; never silently drop a symbol.
- Do not confuse missing data with a bearish or bullish value.
- Do not call selected-universe breadth “all NSE breadth.”
- Do not call a parent index a sector index.
- Do not include a stock in its own synthetic peer basket.
- Do not mix adjusted and raw prices silently.
- Do not use future data in a historical feature snapshot.
- Do not claim a 52-week feature from fewer than 252 prior sessions.
- Do not infer delivery from volume.
- Do not call proxy VWAP exact VWAP.
- Do not calculate ATR or volatility features.
- Do not detect candlestick patterns.
- Do not generate pullback, mean-reversion or gap-fill signals.
- Do not generate scores, rankings, recommendations, entries, stops, targets or orders in Phase 2.
- Persist feature version, source watermark and missing-data explanation.
- Reuse the exact same calculation implementation for live features and future backtesting.
- A partial run must never be labelled complete.

**Definition of Phase 2 done:** every stock in the deduplicated ten-index universe and all ten index series has a versioned, reproducible, quality-labelled feature outcome for each supported completed session; market regime and selected-universe breadth are evidenced; calculations pass no-lookahead, replay, regression and performance tests; and no later-phase scoring/trading behavior has leaked into this phase.
