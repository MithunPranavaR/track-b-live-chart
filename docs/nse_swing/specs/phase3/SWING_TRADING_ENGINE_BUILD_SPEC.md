# NSE Swing-Trading Stock Selection Engine
## Build specification, strategy contract, scoring model, risk rules, data pipeline and acceptance tests

**Version:** 1.0  
**Prepared:** 30 November 2026  
**Market:** NSE India, cash equities  
**Direction:** Long-only  
**Holding period:** Maximum 5 trading sessions  
**Execution mode:** Research signals + paper-trading plans only; no live order placement  
**Universe:** Constituents of the ten configured Nifty indices only

---

# 0. Non-negotiable product contract

Build a deterministic, explainable daily stock-selection engine. It must:

1. Discover and maintain the current constituents of exactly the ten configured indices.
2. Deduplicate overlapping constituents and retain every index membership for each stock.
3. Screen **every unique constituent on every NSE trading day**, not just the most liquid stocks or the top gainers.
4. Produce a persisted outcome for every stock: eligible candidate, watchlist, no setup, rejected, blocked or data-incomplete.
5. Rank candidates using the fixed 100-point model in this document, with a category-by-category score explanation.
6. Provide stock-specific market, sector, technical, volume, delivery, news, corporate-event, F&O and risk insights.
7. Give exact entry trigger, stop, targets, quantity and invalidation rules where a valid setup exists.
8. Explain every rejection with one or more named rule IDs, the measured value, required threshold, source and condition for reconsideration.
9. Fail safely. A missing feed, stale price, database outage or one bad stock must not crash or silently invalidate the whole scan.
10. Preserve reproducibility: the same data snapshot + same strategy version + same configuration must produce the same result.

The score is an **illustrative, testable ranking heuristic**, not a prediction probability and not a guarantee of returns. Do not label 85/100 as an 85% chance of success.

## 0.1 Scope lock: enabled and disabled methods

### Enabled strategy and confirmation methods

| Method | Role in v1 | Can independently generate a trade? |
|---|---|---:|
| Breakout trading | Primary setup | Yes, only after all gates and entry confirmation |
| Momentum trading | Primary selection/setup confirmation | No, must be paired with a valid breakout trigger in v1 |
| Relative strength vs Nifty and benchmark | Mandatory selection factor | No |
| Volume expansion / relative volume | Breakout confirmation | No |
| Delivery percentage vs own history | Cash-market participation confirmation | No |
| Sector rotation | Market and sector selection | No |
| 9/20/50/200 moving averages | Trend context and filters | No |
| VWAP reclaim | Intraday confirmation | No, never a standalone strategy |
| Opening-range breakout (ORB) | Next-session entry trigger for a daily breakout candidate | No, only confirms a pre-qualified daily setup |
| Gap-up continuation | Conditional next-session confirmation | No, subject to no-chase rule |
| OBV / RSI / MACD / ROC | Supporting momentum and warning indicators | No |
| Anchored VWAP / Volume Profile | Contextual chart insight, later phase | No |
| Fibonacci extensions | Optional target context, later phase | No |
| Failed breakout detection | Invalidation/rejection rule | No bearish or reversal strategy is generated |

### Explicitly disabled in v1

- Pullback trading, including controlled-pullback entries.
- Mean-reversion trading.
- Gap-fill trading.
- ATR calculations or ATR-based analysis, ranking, position sizing or stops.
- Volatility-contraction strategies or volatility-based signal generation.
- Candlestick-pattern detection or candlestick-pattern-based decisions.
- Standalone support/resistance trading.
- Automatic live order placement, modification or cancellation.

**Important distinction:** The stock detail page must still show key support/resistance reference levels because the user requested them. A prior high can define the breakout level and an overhead level can inform target feasibility. These levels are context and breakout references, not independent support/resistance trades. Do not create candlestick-pattern labels. Do not calculate ATR.

## 0.2 Universe boundary and the sector-comparison limitation

Configured indices:

1. Nifty 50
2. Nifty Bank
3. Nifty Financial Services
4. Nifty Next 50
5. Nifty Midcap 150
6. Nifty Smallcap 250
7. Nifty IT
8. Nifty Auto
9. Nifty Pharma
10. Nifty Metal

The universe is the **union of the live constituent lists**, deduplicated by canonical NSE symbol/security identifier. Never hard-code the current constituent count. Constituents and index membership change; ingest the official current list and store effective dates.

The configured list contains six sector indices and four broad-market indices. Do not claim a broad-market index is a sector benchmark. Apply this comparator hierarchy:

1. If the constituent belongs to a selected sector index, use that sector index as its primary sector benchmark: Bank, Financial Services, IT, Auto, Pharma or Metal.
2. Otherwise, construct an **in-universe synthetic peer basket** using the stock's official industry classification and only stocks in the configured ten-index universe. Use equal-weight daily returns; require at least three valid peers. Store the basket's constituent snapshot and calculation method.
3. If fewer than three peers exist, use the stock's most relevant broad parent index only as a clearly labelled **parent-index proxy**. Mark sector comparison as incomplete and do not describe it as true sector outperformance.

For a stock that belongs to multiple selected sector indices, resolve the primary benchmark from its official industry classification; retain all other benchmark memberships as secondary context. The mapping must be transparent and editable in configuration.

**Universe-only means:** Do not scan or rank shares outside the union. It does not prohibit retrieving corporate announcements, official surveillance status, delivery statistics or derivative statistics for the included constituents.

## 0.3 Excluded market inputs

India VIX is not one of the ten configured indices and is excluded from the v1 dataset and score. ATR and volatility analysis are explicitly disabled. The market-condition module instead uses the ten selected index price/trend series and breadth calculated from the selected constituents.

If the user later explicitly expands the index list, add India VIX as a separately versioned input. Do not add it silently.

---

# 1. System outcome and user workflow

## 1.1 Daily output

For each trading date, produce:

- Market regime and breadth report.
- Relative performance of all ten configured indices.
- Sector/peer leadership report.
- Complete scan ledger for every unique constituent.
- Ranked candidate list (normally top 10 for detailed review; never truncate the underlying scan ledger).
- Pre-breakout watchlist.
- Entry-ready candidates for the next session, if any.
- Blocked/rejected/no-setup list with explanations.
- A prepared trade plan for every entry-ready candidate.
- Data coverage and source-health report.

A scan that processed only 92% of constituents is **not a complete daily scan**. It may be displayed as partial, but must say which symbols and data sources are missing.

## 1.2 State model per stock

Use explicit states rather than a single pass/fail flag:

| State | Meaning |
|---|---|
| `TRADE_CANDIDATE` | Passed hard eligibility and daily setup gates; score and risk/reward qualify |
| `ENTRY_READY` | Candidate also has a next-session trigger plan; it is still not an order |
| `PRE_BREAKOUT_WATCHLIST` | Constructive trend/relative strength; near a breakout reference but not confirmed |
| `WATCHLIST` | Some strengths, but one or more non-risk setup filters are not satisfied |
| `NO_SETUP` | Valid data and eligible security, but no enabled setup exists |
| `REJECTED` | A strategy filter failed; include every applicable reason |
| `BLOCKED` | An eligibility, market-integrity, corporate-event or risk rule prohibits a new trade |
| `DATA_INCOMPLETE` | Essential data is absent, stale, inconsistent or not yet published |
| `NOT_IN_UNIVERSE` | Not in current live membership; retained only in historical records |

A blocked or rejected stock must never be shown as entry-ready, regardless of score.

---

# 2. Reference architecture

Use the existing application stack and isolate this engine from unrelated chart and live-monitor features.

## 2.1 Recommended stack

- **Frontend:** React + TypeScript + Vite.
- **Backend API:** Python + FastAPI.
- **Database:** PostgreSQL.
- **Background jobs:** Redis + Celery/RQ/Arq, or a similarly durable queue. The HTTP API must not run the entire daily scan inside a request.
- **Scheduler:** A dedicated scheduler process with an exchange-calendar check and a PostgreSQL advisory lock / distributed lock to prevent duplicate daily runs.
- **Market-data adapters:** Provider-neutral interfaces. Implement Upstox as the first broker-data adapter if the existing project already uses it; keep official NSE report ingestion as a separate adapter.
- **Raw data archive:** Local files/Parquet during development; use durable object storage in deployment. Persist source file name, checksum, received timestamp and parser version.
- **Deployment:** Separate API, scheduler, worker and database processes/containers. Podman-compatible local development is acceptable.

Do not let a browser or frontend receive API secrets. Broker tokens must remain in backend environment variables/secret storage. Never place them in Vite variables prefixed for browser exposure, source code, logs or commits.

## 2.2 Service boundaries

Create small, testable modules/services:

1. `universe_service`: downloads current index constituents, validates and versions membership.
2. `instrument_master_service`: maps NSE symbol, exchange token, ISIN, series and provider instrument key.
3. `market_data_service`: daily OHLCV, index OHLCV and intraday bars.
4. `delivery_service`: total traded quantity, deliverable quantity and delivery percentage.
5. `corporate_events_service`: announcements, board meetings, results, corporate actions and event calendar.
6. `surveillance_service`: price bands, ASM/GSM/ESM, trade-to-trade, periodic call auction and suspension status.
7. `derivatives_service`: stock futures price/OI, option-chain OI, futures basis, bulk/block deals and market-wide participant context where available.
8. `data_quality_service`: freshness, completeness, reconciliation and anomaly checks.
9. `feature_engine`: returns, relative strength, moving averages, volume, delivery and price-structure features. No ATR features.
10. `market_regime_service`: index trend, selected-universe breadth and index leadership.
11. `screening_engine`: hard gates and strategy eligibility.
12. `scoring_engine`: deterministic 100-point score with reason codes.
13. `trade_plan_engine`: next-session entry trigger, stop, target, quantity and time exit.
14. `explanation_service`: human-readable reasons from structured rule results; never invent explanations.
15. `scan_orchestrator`: checkpoints, retries, resumability and completion accounting.
16. `reporting_api`: daily dashboard, scan ledger, stock detail and history.

Keep the scoring rules and strategy configuration outside UI components. The backend is the source of truth.

## 2.3 Pipeline diagram

```text
Official index constituent files + instrument master
                    |
                    v
          Versioned universe snapshot
                    |
                    v
      Daily/index/intraday market-data ingestion
         |              |              |
         v              v              v
      Delivery       Corporate      F&O / deals /
       data           events        surveillance
         \              |              /
          \             |             /
           v            v            v
                 Data-quality gates
                       |
                       v
              Feature calculation
                       |
            +----------+----------+
            |                     |
            v                     v
      Market regime          Per-stock feature set
            |                     |
            +----------+----------+
                       v
                Hard eligibility
                       |
                       v
              Setup/filter screening
                       |
                       v
              100-point scoring
                       |
                       v
             Risk/reward + trade plan
                       |
                       v
       Persist every stock's terminal state
                       |
                       v
           API / dashboard / daily report
```

---

# 3. Data inputs, sourcing and data contracts

## 3.1 Required data per instrument

| Group | Required fields |
|---|---|
| Identity | NSE symbol, ISIN, company name, series, provider instrument key |
| Membership | index IDs, membership effective start/end, industry classification, primary benchmark |
| Daily prices | date, open, high, low, close, previous close, adjusted OHLC where available |
| Participation | traded quantity, traded value, number of trades where available |
| Delivery | deliverable quantity, delivery percentage, source date |
| Index market | daily OHLC/close for all ten configured indices |
| Intraday | 15-minute bars; 1-hour bars; session VWAP or enough trades/bars to calculate it |
| Corporate | announcement subject/body/attachment URL, timestamp, event category, results/board meeting/corporate-action date |
| Surveillance | trading status, price band, ASM/GSM/ESM stage, trade-to-trade, periodic call auction, suspension |
| Derivatives | futures close, futures OI, OI change, futures basis; option-chain OI if available and applicable |
| Deals/flows | bulk/block deal records; FII activity only as market-wide context, never as stock-specific evidence |

The engine needs at least **200 completed daily sessions** for its default indicator and liquidity history. A newly added constituent with less history is not silently dropped: record `DATA_INCOMPLETE` or a reduced-history status and explain which calculations are unavailable.

## 3.2 Source priority

1. **Index membership and methodology:** official NSE Indices constituent downloads and methodology documents.
2. **Daily OHLCV / price-volume:** official NSE final bhavcopy/security-wise archives where permitted, or a licensed broker/data vendor. Store the source and reconciliation status.
3. **Delivery:** official NSE security-wise delivery report/archive. Delivery percentage is not reliably inferred from broker candles.
4. **Corporate filings:** NSE corporate announcements and BSE announcements. Official exchange filings take priority over media summaries.
5. **Derivatives:** NSE derivatives reports / licensed provider; use only where the stock has applicable contracts.
6. **Surveillance and price bands:** official NSE surveillance / price-band files and current exchange notices.
7. **News summaries:** trusted news feeds may add context, but any material company claim must be linked back to an exchange filing or identified as unverified media reporting.

Do not scrape exchange HTML pages with brittle selectors as the only production ingestion method. Prefer permitted downloads, documented APIs or a licensed data vendor. Check data licensing, redistribution rights and each provider's terms before using the data beyond personal research.

Useful official entry points:

- NSE Indices market data and index downloads: https://www.niftyindices.com/market-data
- NSE Indices index pages / constituent downloads: https://www.niftyindices.com/indices/equity/broad-based-indices/nifty-midcap-150
- NSE all reports: https://www.nseindia.in/all-reports
- NSE historical reports: https://www.nseindia.in/static/resources/historical-reports-capital-market-daily-monthly-archives
- NSE security-wise archive: https://www.nseindia.in/report-detail/eq_security
- NSE corporate announcements: https://www.nseindia.in/companies-listing/corporate-filings-announcements
- NSE surveillance information: https://www.nse.in/static/market-data/price-bands-surveillance-actions
- NSE Clearing F&O position limits / ban-period list: https://www.nseclearing.in/risk-management/equity-derivatives/position-limits

NSE's reports page exposes daily security-wise delivery, full bhavcopy/deliverable data, price-band information and surveillance files. The security-wise archive includes close, VWAP, traded quantity, deliverable quantity and delivery percentage. Parse the official report rather than reverse-engineering delivery from candles.

## 3.3 Provider-rate-limit design

If Upstox is the configured market-data provider, use batch quote calls and the provider's current rate-limit documentation. Its published documentation currently describes up to 500 instrument keys per quote request and standard API limits of 50 requests/second, 500/minute and 2,000/30 minutes. Treat these as provider limits, not a target throughput. Apply a stricter configurable application-level token bucket, and re-check the vendor documentation before deployment.

Implementation rules:

- Fetch historical data once to establish the 200-session cache; thereafter fetch incremental missing bars only.
- Batch instruments in the largest safe supported group; never issue one quote request per symbol when a batch endpoint exists.
- Avoid repeatedly pulling full history for every daily scan.
- Cache instrument master and index membership with effective dates.
- Respect `429` responses: stop, back off with jitter, then retry within a bounded policy.
- Do not poll a market-data endpoint if a feed can provide the required stream.
- Provider limits may change; put them in configuration, not hard-coded business logic.

Upstox documentation: https://upstox.com/developer/api-documentation/rate-limiting/ and https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/

## 3.4 Time, market calendar and data finality

- Use `Asia/Kolkata` for all market-session logic and UI display.
- Store timestamps in UTC plus original exchange timestamp/source metadata.
- NSE normal equity trading is 09:15–15:30 IST on trading days, subject to exchange holidays and special sessions.
- Use an official trading calendar; never assume weekdays are trading days.
- Do not finalize the EOD scan merely because the clock says 15:30. Wait until the required final daily price and delivery files have been received and validated.
- Scheduler should poll for required files after the close, retry on expected delays, and set `PENDING_DATA` / `DATA_INCOMPLETE` with an operational alert when a mandatory source does not arrive by the configured cutoff.
- Intraday entry confirmation is live-session logic; after-market screening and next-session planning are separate stages.

## 3.5 Data quality and freshness rules

Every dataset must have:

- `source_name`, `source_as_of`, `received_at`, `checksum`, `parser_version` and `data_version`.
- A schema validation result and row count.
- Duplicate-key checks.
- Freshness checks.
- Reconciliation flags.

For a completed EOD run:

- Each constituent must have the expected daily row for the latest completed session, unless an explicit reason exists (suspension, no trade, newly listed, etc.).
- `high >= max(open, close, low)` and `low <= min(open, close, high)`.
- Volume and traded value must be non-negative.
- `deliverable_qty <= traded_qty` when the source definition uses compatible units.
- Delivery percentage must reconcile with deliverable quantity / traded quantity within rounding tolerance.
- Corporate-action adjustments must not create false breakouts or artificial returns.
- Duplicate `(instrument_id, date, interval)` rows are not allowed.
- A stale or unadjusted input must never generate an entry plan.

**Corporate actions:** use adjusted series for return/EMA/relative-strength calculations where reliably supplied, while retaining raw tradable OHLC for the actual entry and stop prices. Store the adjustment factor and source. Split/bonus/ex-rights handling must be covered by regression tests.

## 3.6 Missing-data policy

Distinguish three cases:

1. **Not applicable:** e.g. no F&O contract for a cash stock. Do not penalize it as though it failed a bullish F&O test; redistribute that subweight within the same scoring category and label it N/A.
2. **No event found:** this is a valid result from a successful official-news scan. It earns no positive catalyst points, but is not a data outage.
3. **Unavailable/stale due to source failure:** mark the affected feature as unknown. Do not treat unknown as neutral or bullish. If an essential feature is missing, set `DATA_INCOMPLETE`; if an optional feature is missing, show the missing field and reduce the coverage score. Never fabricate a value.

Expose `data_coverage_pct` and `essential_data_complete` for every stock and scan.

---

# 4. Market regime and breadth engine

This must run before individual stock ranking because the same stock setup can behave differently in a strong or weak market.

## 4.1 Market indices to monitor

Track the daily trend and 1D/3D/5D/10D returns of all ten configured indices. Nifty 50 is the primary broad-market anchor. Nifty Bank, Financial Services, Midcap 150 and Smallcap 250 are important participation/leadership checks.

## 4.2 Breadth within the selected universe

Do not claim to measure all-NSE breadth. This engine measures breadth only within the selected-index universe.

Calculate:

- Advancing, declining and unchanged constituent counts.
- Advance/decline ratio.
- Percentage of selected constituents above their 20 EMA.
- Percentage above their 50 SMA/EMA (choose one convention and keep it consistent; recommended 50 EMA for feature consistency).
- Number of selected constituents making 20-session and 52-week highs/lows.
- Breadth by each of the ten index memberships, deduplicating only for the overall-universe breadth.
- Equal-weight return of the deduplicated selected universe.

An individual security belonging to multiple indices appears once in total breadth but may appear in each relevant index's own breadth.

## 4.3 Market regime classification

Return one regime plus component evidence:

| Regime | Definition (initial rules; tune only after backtesting) | Long-side behavior |
|---|---|---|
| `STRONG_UPTREND` | Nifty 50 above rising 20 and 50 averages; selected-universe breadth >60% above 20 EMA; advances materially exceed declines | Normal candidate flow |
| `BROAD_RECOVERY` | Nifty trend improving and breadth improving across broad indices, with more constituents advancing | Prioritize sector leaders and early confirmed breakouts |
| `SIDEWAYS_MIXED` | Nifty around/inside its trend averages or breadth is mixed | Require stronger breakout/volume confirmation; fewer candidates |
| `WEAK_MARKET` | Nifty below falling 20/50 averages and breadth deteriorating | Suppress aggressive long entries; candidates may remain watchlist-only |
| `RISK_OFF` | Sharp index weakness plus broad selected-universe declines or multiple index breakdowns | Block new long entries unless explicitly overridden by a tested rule |

Do not use India VIX in v1. Do not calculate ATR or a volatility score. “High volatility” is not a v1 regime because volatility analysis is excluded. A future implementation may add a separately approved volatility input.

The numerical cutoffs above are starting rules, not validated market truths. Store them in config and record the exact inputs that created each regime.

## 4.4 Market score: 10 points

| Component | Points | Initial scoring |
|---|---:|---|
| Nifty 50 trend | 4 | 4 if above rising 20/50 averages; 2 if mixed; 0 if below falling averages |
| Selected-universe breadth | 4 | 4 if >60% above 20 EMA and A/D >1.5; 2 if neutral; 0 if weak |
| Cross-index confirmation | 2 | 2 if at least 6 of 10 indices have positive 5D relative trend / are above rising 20 EMA; 1 if mixed; 0 if broad weakness |
| **Total** | **10** | |

Exact threshold boundaries must be unit-tested. Do not allow a market score to override a hard market `RISK_OFF` entry block.

## 4.5 Daily market insight content

For each of the ten indices show:

- Latest close and 1D/3D/5D/10D return.
- Above/below 20 EMA and 50 EMA; 20 EMA slope.
- Number and percentage of member stocks above 20 EMA.
- Advances/declines and new 20-day/52-week highs/lows.
- Relative performance against Nifty 50.
- Leadership rank and whether participation is broad or concentrated.

For Nifty 50, Bank, Midcap 150 and Smallcap 250 explicitly show whether index strength is supported by constituent breadth or concentrated in a few weighted stocks.

---

# 5. Feature calculations

Use adjusted historical series for performance calculations when available; use raw tradable prices for the live entry plan. All lookback windows use completed sessions and are explicit in code.

## 5.1 Returns and momentum

For a stock or index:

`return_n = close[t] / close[t-n] - 1`

Calculate 1D, 3D, 5D, 10D and 20D returns. The main one-week momentum measures are 3D and 5D; 10D/20D are context.

Relative-strength excess return:

`rs_vs_nifty_5d = stock_return_5d - nifty50_return_5d`

`rs_vs_benchmark_5d = stock_return_5d - primary_benchmark_return_5d`

Also maintain ratio series:

`rs_ratio = stock_adjusted_close / benchmark_close`

An upward-sloping ratio means outperformance. Use the same date alignment and corporate-action treatment for numerator/denominator.

RSI(14), ROC and MACD histogram may be displayed as supporting momentum context. RSI >70 is not an automatic sell, and RSI <30 is not an automatic buy. None of these indicators can override the breakout and hard gates.

## 5.2 Moving averages

Calculate:

- 9 EMA: short-term momentum.
- 20 EMA: short-term trend and required filter.
- 50 EMA: intermediate trend.
- 200 SMA: long-term context.

EMA recurrence:

`EMA_t = alpha * close_t + (1 - alpha) * EMA_(t-1)`

`alpha = 2 / (period + 1)`

Use a documented warm-up method and identical implementation in backtest and live scan.

`ema20_rising = EMA20[t] > EMA20[t-5]`

Do not use a single moving-average crossover as a trade signal. Required bullish trend gate: close > 20 EMA and 20 EMA rising. Stronger context: 20 EMA > 50 EMA and 50 EMA rising.

## 5.3 Breakout detection

A breakout level must be calculated using only data available **before** the breakout session.

- `prior_20d_high = max(high[t-20 : t-1])`
- `prior_50d_high = max(high[t-50 : t-1])`
- `prior_range_high = max(high over configurable 5–20 completed sessions before t)`
- `prior_52w_high = max(high over prior 252 completed sessions)` where history exists.

Daily confirmed breakout:

- Today’s adjusted close is above the relevant prior high by at least the greater of one tick or configured small buffer (initially 0.10%).
- The close is not merely an intraday spike that settled back below the level.
- Current volume ratio meets the breakout threshold.
- Market and sector gates pass.

Use explicit breakout types: `RANGE_5_20D`, `HIGH_20D`, `HIGH_50D`, `HIGH_52W`. A 52-week high breakout should not be double-counted as four independent setups. Record the best qualifying type plus all qualifying references.

A stock within 1–2% below a relevant breakout level may enter `PRE_BREAKOUT_WATCHLIST`, but it is not an entry-ready trade. It must break and satisfy confirmation rules.

No pullback/retest entry is permitted. If the stock returns below the breakout reference and fails to reclaim it, mark the setup failed/invalidated.

## 5.4 Price structure (without candlestick-pattern recognition)

A basic higher-high/higher-low test may compare two non-overlapping five-session windows:

- Recent window: sessions `t-4` through `t`.
- Previous window: sessions `t-9` through `t-5`.
- `higher_high = max(high_recent) > max(high_previous)`.
- `higher_low = min(low_recent) > min(low_previous)`.

This is a simple trend-structure feature, not a candlestick pattern and not a standalone strategy. Add a separate 10-session check to avoid overreacting to one session. Use only completed data at the time of the decision.

## 5.5 Volume expansion and relative volume

`volume_ratio_20d = today_volume / mean(volume of prior 20 completed sessions)`

Exclude the current session from the baseline. Also display median baseline to reduce outlier sensitivity.

Breakout preference:

- `>= 2.0x`: strong participation.
- `1.5x to <2.0x`: acceptable confirmation.
- `1.0x to <1.5x`: weak confirmation; not a fully confirmed breakout.
- `<1.0x`: failed volume gate.

For intraday 15-minute volume, compare the current 15-minute bar with the same time-of-day bucket over prior sessions. Never compare a 9:30 bar directly with a full-day average.

OBV can be calculated as a supporting participation feature. OBV rising is not proof of institutional buying.

## 5.6 Delivery participation

`delivery_pct = deliverable_qty / traded_qty * 100`

Use stock-specific history, not a universal threshold. Compare today's percentage with the median of the preceding 20 completed sessions (excluding today); also display a 60-session median when available.

Initial delivery score mapping:

- At least 1.20x its prior-20-session median, with positive price action: full delivery points.
- 1.00x–1.20x: partial points.
- Below 1.00x: no bullish delivery points.
- No official delivery record: unknown/data-incomplete for the delivery feature; do not assume a positive reading.

Delivery expansion is supporting evidence, not proof of accumulation or institutional ownership.

## 5.7 VWAP and opening range

- Session VWAP must be calculated from trades or a correctly weighted intraday source. If only OHLCV bars are available, label an approximation and do not silently call it exchange-exact VWAP.
- ORB default range: first 15 minutes, 09:15–09:30 IST.
- Evaluate a break only after the opening range is complete.
- A next-session entry trigger requires a later 15-minute price bar/trade above the opening-range high and the daily breakout trigger, with price holding above session VWAP.
- Use time-of-day relative volume for confirmation.

ORB/VWAP are entry confirmation for a pre-qualified daily breakout, not standalone stock selection strategies.

## 5.8 Support/resistance insight levels

Display these as approximate reference levels only:

- Prior 20-session high/low.
- Prior 50-session high/low.
- Prior 52-week high/low.
- Previous week high/low.
- Previous month high/low.
- Last confirmed rolling swing high/low.
- Current breakout reference.
- Next overhead reference level.

Every level must show its calculation method and date. Do not label a level as guaranteed support or resistance. Do not derive levels from candlestick-pattern names. Use levels for breakout context, risk invalidation and target feasibility only.

---

# 6. Daily hard eligibility and setup filters

The engine must separate **hard eligibility blocks** from **bullish setup filters**. A stock with a failed hard eligibility rule is not rescued by a high technical score.

## 6.1 Hard eligibility gates

Initial configurable defaults:

| Rule ID | Gate | Initial rule | Outcome |
|---|---|---|---|
| `ELIG-001` | Universe membership | Must be in the current union of configured indices | Otherwise `NOT_IN_UNIVERSE` |
| `ELIG-002` | Security type | Must be eligible NSE mainboard equity in permitted series | Otherwise `BLOCKED` |
| `ELIG-003` | History | Prefer 200 completed sessions for full features | Insufficient history => `DATA_INCOMPLETE` / reduced-history watchlist |
| `ELIG-004` | Median traded value | 20-session median traded value >= ₹5 crore | Below => `REJECTED` |
| `ELIG-005` | Trading status | Not suspended, delisted or unavailable for normal trading | `BLOCKED` |
| `ELIG-006` | Severe restrictions | Block where current exchange restriction makes orderly entry/exit unacceptable | `BLOCKED` with exact restriction |
| `ELIG-007` | Data freshness | Latest completed daily price, index and required features are valid | Missing/stale => `DATA_INCOMPLETE` |
| `ELIG-008` | Corporate action integrity | No unresolved price-adjustment mismatch | `DATA_INCOMPLETE` |
| `ELIG-009` | Event risk | Default: no new entry from one session before through one session after scheduled results; configurable | `BLOCKED` during window |
| `ELIG-010` | Spread/market impact | If reliable quote data exists, prefer spread <=0.20%; otherwise mark unavailable, do not fabricate | Excess spread may reject |

The ₹5 crore turnover and 0.20% spread are initial screening heuristics, not regulatory limits. Make them configurable and validate against fills/slippage in backtesting.

Do not reject every ASM stock automatically. Read the current stage and applicable action. GSM stages, trade-to-trade status, periodic call auction, ESM, price bands and other restrictions must be translated into explicit severity rules. Some restrictions are warnings; others justify a hard block. Preserve the source and effective date.

An F&O ban is a derivatives-segment restriction related to market-wide position limits. It does **not automatically prohibit a cash-equity purchase**. For this long-only cash engine, flag it as a derivatives restriction; block/suppress derivative-specific actions, not the cash trade solely because of the ban.

## 6.2 Bullish daily setup filters

The user-provided conditions must be evaluated separately and displayed individually:

1. 5-day return > 0.
2. Stock 5-day relative strength vs Nifty 50 > 0.
3. Primary sector/synthetic peer benchmark outperforms Nifty 50 over 5 sessions. If only a parent-index proxy is available, label it as a proxy and mark sector validation incomplete.
4. Daily close > 20 EMA.
5. 20 EMA is rising over the last five sessions.
6. Breakout-day volume >= 1.5x prior 20-session average.
7. Delivery percentage is above its own prior-20-session median, where official delivery data is available.
8. Higher-high and higher-low structure is positive.
9. Price is either within 1–2% below a defined breakout reference (watchlist only) or has closed above it (confirmed breakout candidate).
10. Price is not excessively extended from the breakout reference. Initial no-chase limit: do not create a fresh entry if price is more than 2.0% above the relevant breakout reference at the entry trigger; configurable and to be tested.

### Strict candidate versus watchlist

- `TRADE_CANDIDATE`: score >=75/100; all essential data and hard eligibility pass; confirmed daily breakout; positive 5D return; stock beats Nifty; benchmark/sector condition passes or is explicitly marked proxy; close > rising 20 EMA; volume >=1.5x; HH/HL positive; delivery is above its own baseline where available; no event/risk blocker.
- `PRE_BREAKOUT_WATCHLIST`: stock has the bullish trend and relative-strength conditions and is within 1–2% below a breakout reference, but has not closed above it. No entry plan and no order suggestion.
- `WATCHLIST`: score is useful but one or more non-safety filters are missing. Reasons must be shown.
- `REJECTED`: failed key bullish requirements, such as negative 5D return, underperformance, weak trend, insufficient breakout volume or failed structure.
- `BLOCKED`: hard restriction or unacceptable event risk.
- `DATA_INCOMPLETE`: source or required calculation problem.

A stock must never be treated as trade-ready merely because its numeric score crosses 75.

---

# 7. Fixed 100-point stock-ranking model

## 7.1 Category weights

| Category | Points | What it measures |
|---|---:|---|
| Overall market condition | 10 | Nifty trend and breadth |
| Sector / peer strength | 15 | Sector outperformance and participation |
| Individual stock relative strength | 15 | Stock vs Nifty and its benchmark |
| Trend and breakout setup | 25 | Confirmed breakout, trend structure and moving averages |
| Volume and delivery | 15 | Participation confirmation |
| Liquidity and risk | 10 | Tradability, spread, stop distance and realistic reward |
| Catalyst and positioning | 10 | Verified company catalysts, event risk, F&O and deals |
| **Total** | **100** | |

## 7.2 Exact subweights and initial point mapping

### A. Overall market condition — 10 points

| Feature | Points | Scoring |
|---|---:|---|
| Nifty 50 trend | 4 | Strong trend 4; mixed 2; weak 0 |
| Selected-universe breadth | 4 | Broad positive breadth 4; mixed 2; weak 0 |
| Confirmation across the other nine indices | 2 | Broad confirmation 2; mixed 1; broad weakness 0 |

A `RISK_OFF` regime may block new long entries even if some points remain.

### B. Sector / peer strength — 15 points

| Feature | Points | Scoring |
|---|---:|---|
| Primary benchmark 5D excess return vs Nifty 50 | 7 | Rank benchmark excess return across available benchmarks; top quartile 7, next quartile 5, positive but lower 3, negative 0 |
| Primary benchmark trend | 4 | Above rising 20 EMA and above 50 EMA 4; partial 2; weak 0 |
| Participation among peer constituents | 4 | >60% peers above 20 EMA and positive breadth 4; mixed 2; weak 0 |

For a synthetic peer basket, store exact members. For a parent-index proxy, cap this category at 8/15 and flag `SECTOR_PROXY_USED`.

### C. Individual stock relative strength — 15 points

| Feature | Points | Scoring |
|---|---:|---|
| 5D excess return vs Nifty 50 | 7 | Top quartile of eligible universe 7; second quartile 5; positive but lower 3; <=0 gives 0 |
| 5D excess return vs primary sector/peer benchmark | 5 | Positive and top half 5; positive but lower half 3; negative 0 |
| 3D/10D momentum consistency | 3 | Both positive 3; one positive 1; both negative 0 |

Store raw return and percentile beside every point award. Percentiles must be calculated from the full valid selected universe, not only the surviving top candidates.

### D. Trend and breakout setup — 25 points

| Feature | Points | Scoring |
|---|---:|---|
| Breakout quality | 10 | Confirmed 50D/52W breakout 10; confirmed 20D/range breakout 8; pre-breakout watchlist 0 for trade ranking (separate watchlist score may be displayed) |
| Close acceptance beyond breakout level | 5 | Close > level by configured buffer and closes in upper part of daily range 5; marginal close 2; close below level 0 |
| 20 EMA trend | 4 | Close > rising 20 EMA 4; close > flat 20 EMA 2; otherwise 0 |
| 50 EMA trend | 3 | Close > rising 50 EMA 3; partial 1; otherwise 0 |
| Higher-high / higher-low structure | 3 | Both positive 3; one positive 1; neither 0 |

The breakout reference is a rolling prior high/range level. No candlestick pattern is detected. “Close in upper part of range” is a numeric close-location measure, not a candle-pattern label.

### E. Volume and delivery — 15 points

| Feature | Points | Scoring |
|---|---:|---|
| Breakout relative volume | 8 | >=2.0x 8; 1.5x–<2.0x 6; 1.2x–<1.5x 3; <1.2x 0 |
| Delivery vs own prior-20-session median | 5 | >=1.20x and price positive 5; 1.00x–<1.20x 3; <1.00x 0 |
| OBV trend confirmation | 2 | Rising OBV 2; flat 1; falling 0 |

If delivery data is genuinely not applicable, redistribute the five points proportionally within this category and label it N/A. If the feed failed, mark data incomplete; do not redistribute.

### F. Liquidity and risk — 10 points

| Feature | Points | Scoring |
|---|---:|---|
| 20D median traded value | 4 | >=₹20cr 4; ₹10–20cr 3; ₹5–10cr 2; below ₹5cr fails `ELIG-004` |
| Spread / execution quality | 2 | <=0.10% 2; >0.10%–0.20% 1; >0.20% 0 or reject under configured rule |
| Stop distance | 2 | Valid structural stop within configured 0.35%–2.50% range 2; borderline 1; outside => no trade |
| Realistic reward to next overhead reference | 2 | >=2R 2; >=1.5R 1; <1.5R => no trade |

The stop-distance limits are starting configuration values, not universal truths. There is no ATR-based sizing or stop logic.

### G. Catalyst and positioning — 10 points

| Feature | Points | Scoring |
|---|---:|---|
| Verified positive catalyst | 4 | Material, official and current positive catalyst 4; mildly positive / confirmed but limited 2; none 0; verified negative catalyst can block |
| Event-calendar safety | 2 | No high-risk scheduled event during holding window 2; event risk => 0 and possibly `BLOCKED` |
| F&O positioning (only where applicable) | 2 | Price up + OI up / supportive futures basis with corroboration 2; mixed 1; adverse 0; N/A handled by same-category redistribution |
| Bulk/block deal context | 2 | Verified relevant accumulation context 2; neutral/no relevant deal 1; adverse/distribution context 0 |

Do not infer that a bulk/block buyer is necessarily a long-term accumulator. Display buyer/seller, date, quantity, transaction price and source.

FII participant-wise derivatives statistics are market-wide context. They do not prove that FIIs are buying an individual stock. Label them as market-wide only.

## 7.3 Score bands

| Score | Label | Default interpretation |
|---:|---|---|
| 85–100 | Strong candidate | Detailed review; entry only after live trigger and all risk gates |
| 75–84 | Good candidate | Candidate/watchlist depending on strict gates |
| 60–74 | Watchlist | Monitor; no entry unless setup later qualifies |
| Below 60 | Ignore for now | Keep result and reasons in scan ledger |

`BLOCKED`, `REJECTED` and `DATA_INCOMPLETE` states override the band. A 95-point blocked stock is still blocked.

## 7.4 Missing data and score comparability

Never calculate `score = earned_points / available_points * 100` blindly; that can make a stock with missing evidence look stronger.

Rules:

- If a field is N/A by definition (e.g. no F&O contract), redistribute its subweight proportionally among the remaining applicable subfeatures within the same category; record the redistribution.
- If a source is unavailable or stale, mark the field unknown. If it is essential, `DATA_INCOMPLETE`; if optional, leave the point unawarded and reduce `data_coverage_pct`.
- If a category uses a synthetic benchmark, cap the sector category as specified and show the proxy.
- Persist both `raw_score`, `coverage_adjusted_score` if used, `data_coverage_pct`, and the full subscore ledger. The public rank should use the fixed-weight score, not a silently rescaled value.
- Do not rank data-incomplete stocks among trade candidates.

## 7.5 Hard gates are separate from scoring

The score ranks quality; hard gates decide whether a plan may be produced. Required trade gates:

- Current universe membership.
- Essential data complete and fresh.
- No hard eligibility block.
- Market regime is not `RISK_OFF`.
- Positive 5D return.
- Positive 5D excess return vs Nifty 50.
- Benchmark/sector performance condition passed, or a disclosed and permitted peer proxy.
- Close > rising 20 EMA.
- Confirmed daily breakout above a prior high/range level.
- Breakout volume >=1.5x prior 20D mean.
- Higher-high and higher-low structure positive.
- Delivery above its stock-specific baseline where required data exists.
- No event/corporate/surveillance blocker.
- At least 1.5R realistic reward after the next overhead reference and costs.
- Fixed-weight score is at least 75/100. A score of 85+ is a stronger review tier, not an override.
- Entry is not beyond the no-chase limit.

If a user-required gate fails, do not downgrade it to a small point deduction and still call the result `ENTRY_READY`.

---

# 8. Entry trigger, stop-loss, targets and position sizing

This section is deliberately mechanical. It is not discretionary chart commentary.

## 8.1 When to create a trade plan

After the market close and final data validation:

1. Detect a confirmed daily breakout.
2. Calculate score, eligibility, event and risk gates.
3. Produce a **next-session conditional plan** only when all daily gates pass.
4. During the next session, monitor the opening range, 15-minute bars, relative volume and VWAP.
5. Change state to `ENTRY_READY` only when the intraday trigger actually occurs.
6. If the trigger never occurs, expire the plan at the end of the session; do not convert it into an order.

An end-of-day score alone does not mean the user should buy at the next open.

## 8.2 Daily breakout reference

Set `breakout_level` to the highest-priority valid prior reference:

1. Prior 52-week high if the close confirms it.
2. Prior 50-session high if the close confirms it.
3. Prior 20-session high / range high if the close confirms it.

Persist all levels; use the highest-quality valid breakout type as the active reference. Do not choose a level using future bars.

## 8.3 Next-session entry trigger (default)

Default ORB length: first 15 minutes, 09:15–09:30 IST.

After 09:30:

- `ORH` = high of the first 15-minute opening-range bar.
- `ORL` = low of the same bar.
- `entry_trigger = max(ORH + one_tick, breakout_level + one_tick)`.
- Require a subsequent 15-minute close above `entry_trigger`, with price above session VWAP and positive same-time-of-day relative volume.
- The trigger must happen before the configured entry cutoff (initially 14:30 IST).
- Use the first valid trigger only. Do not repeatedly re-arm the same setup after it fails.

The hourly chart is context: check that the 1-hour price structure is not clearly rejecting the breakout. It is not a requirement to wait for the first full hourly candle if doing so would make the trigger unusably late. Store whether 1-hour confirmation was available at the exact decision timestamp.

**No-chase rules:**

- Do not enter if the live trigger price is >2.0% above `breakout_level` (initial configurable default).
- Do not enter if the price has already moved >3.0% from the prior close before the trigger (initial configurable default).
- Do not enter after a failed breakout / close back below the level.
- Do not enter if price is below VWAP at trigger time.
- Do not enter if an upper-circuit or market restriction makes entry/exit unreliable.

If the stock opens with a large gap, the correct result may be `SKIP_NO_CHASE`; do not invent a better entry. Gap-up continuation can be a confirmation only if these constraints still pass. Gap-fill is disabled.

## 8.4 Entry price

For a paper plan:

`planned_entry = entry_trigger`

For a recorded paper fill, use the first eligible observed trade/bar execution price after trigger plus configured slippage; never pretend the trigger price was a guaranteed fill.

If using 15-minute bars only, model the fill conservatively using the next bar's executable price convention and disclose the approximation. Avoid lookahead by not filling at a bar high before the bar closes.

## 8.5 Stop-loss (no ATR)

The stop is based on the breakout invalidation structure, not ATR.

Initial buffer:

`breakout_buffer = max(0.20% of breakout_level, 2 * tick_size)`

Candidate invalidation levels:

- `level_stop = breakout_level - breakout_buffer`
- `opening_range_stop = ORL - one_tick`

Default structural stop:

`stop_price = max(level_stop, opening_range_stop)`

This chooses the closer valid invalidation level below the entry. It must still be strictly below the planned entry. If the stop is not below entry, reject the plan.

Calculate:

`stop_distance_pct = (planned_entry - stop_price) / planned_entry * 100`

Initial permissible range: 0.35%–2.50%. If below the minimum, the stop may be too tight for the model's assumed execution noise; if above the maximum, the trade is too wide for the v1 risk envelope. Either case is `NO_TRADE_STOP_DISTANCE`, not a reason to widen the stop arbitrarily.

Store stop source: breakout-level invalidation, opening-range invalidation, or both. If exchange price bands/gaps make stop execution unreliable, add a specific warning. A stop price is not a guarantee of realized loss; overnight gaps and illiquidity can cause worse exits.

## 8.6 Targets and realistic reward-to-risk

Let:

`R = planned_entry - stop_price`

- `target_1 = planned_entry + 1.5 * R`
- `target_2 = planned_entry + 2.0 * R`

Calculate the next overhead reference from valid prior swing/20D/50D/52W highs. If a meaningful reference lies below target 1, estimate realizable reward only up to that reference (less an execution buffer).

`realistic_R = (min(target_1, next_overhead_reference_if_relevant) - planned_entry) / R`

Require `realistic_R >= 1.5` after estimated costs. Otherwise reject with `INSUFFICIENT_REWARD_TO_RESISTANCE`.

Show target 1, target 2, next overhead level and the reason for the selected target. Fibonacci extension may be shown as a secondary optional reference in a later phase; it must not override the 1.5R minimum.

## 8.7 Position sizing

Initial reference capital: ₹3,00,000, configurable. Initial risk per trade: 0.35% of capital; never exceed 0.50%.

`risk_budget = capital * configured_risk_pct`

`risk_per_share = planned_entry - stop_price + estimated_round_trip_cost_per_share`

`qty_by_risk = floor(risk_budget / risk_per_share)`

`qty_by_capital = floor(max_position_capital / planned_entry)`

`planned_qty = min(qty_by_risk, qty_by_capital, liquidity_based_qty_cap)`

Starting portfolio constraints:

| Parameter | Initial setting |
|---|---:|
| Reference capital | ₹3,00,000 |
| Configurable capital | ₹1–5 lakh initial operating range |
| Risk per trade | 0.35% |
| Hard maximum risk per trade | 0.50% |
| Maximum concurrent positions | 3 |
| Maximum open portfolio risk | 1.00% of capital |
| Maximum capital deployed | 75% |
| Cash reserve | At least 25% |
| Maximum position capital | 30% of capital per stock |
| Same-sector exposure | Default maximum one new position per sector / peer group |
| Holding period | Maximum 5 trading sessions |

All fees, taxes, exchange charges, stamp duty and slippage must be configurable by effective date and broker. Do not hard-code current statutory rates. The trade plan must show gross and estimated net reward/risk.

## 8.8 Trade management and exit

- Exit on stop invalidation.
- Exit at target according to configured paper-trading rule.
- Exit if the breakout closes back below the breakout level and fails the predefined invalidation rule.
- Maximum holding time: 5 completed trading sessions; time-based exit at the configured session close.
- Do not average down.
- Do not widen a stop to avoid a loss.
- No new position if total open planned risk exceeds 1.0% of capital.
- Correlated positions must be limited; avoid opening multiple stocks from the same sector in the same session unless a separately tested portfolio rule explicitly permits it.

Initial v1 should use a simple, versioned exit policy (fixed stop, target, failed-breakout exit, maximum holding period). Do not add discretionary trailing-stop variants until the base version has been tested.

---

# 9. Stock-specific insight report (mandatory for every stock)

Every stock detail response—candidate, watchlist, rejected or blocked—must use the same report structure. Rejected stocks still receive insights wherever valid data exists.

## 9.1 Header and decision

- Company and NSE symbol.
- Current index memberships (all ten, if multiple).
- Primary sector/peer benchmark and whether it is official selected sector index, synthetic peer basket or parent proxy.
- As-of date/time and strategy/config version.
- Overall score / 100 and rank among eligible candidates.
- State (`ENTRY_READY`, `WATCHLIST`, `REJECTED`, etc.).
- Data coverage and essential-data status.
- Concise decision: what passed, what failed, what would change the decision.

## 9.2 Market and sector context

- Nifty 50 regime and market score.
- Selected-universe breadth: advances/declines, % above 20 EMA, 20-day highs/lows.
- Stock's index membership performance.
- Primary sector/peer benchmark 1D/3D/5D/10D performance vs Nifty.
- Sector/peer breadth and number of peer constituents supporting the move.
- Clearly identify if only a parent-index proxy is available.

## 9.3 Price and momentum

- 1D, 3D, 5D, 10D, 20D stock returns.
- 5D relative strength vs Nifty and vs sector/peer benchmark.
- Relative-strength ratio trend.
- RSI(14), ROC and MACD histogram as supporting context.
- 9/20/50 EMA and 200 SMA values; close vs each; slope of 20/50 EMA.
- Higher-high/higher-low result and exact calculation window.

## 9.4 Setup and breakout detail

- Setup type, if any.
- Active breakout reference and source lookback.
- Previous 20D/50D/52W highs and lows.
- Distance to breakout level (% and ₹).
- Whether breakout is pre-breakout, intraday-only or daily-close confirmed.
- Breakout close above level (₹ and %).
- Price extension from breakout reference.
- Volume ratio and threshold.
- Opening-range high/low and VWAP status during live trigger, when available.
- Failed-breakout/invalidation status.

## 9.5 Volume and delivery

- Today's volume, prior-20-session average and relative-volume ratio.
- Traded value and 20-session median traded value.
- Deliverable quantity, traded quantity, delivery %, prior-20-session median and ratio to baseline.
- OBV direction.
- Explicit statement: delivery/volume is confirmation, not proof of institutional accumulation.

## 9.6 Support and resistance context

Show a compact table with:

| Level | Price | Method | Reference date | Role |
|---|---:|---|---|---|
| Near support | ₹… | Prior swing/rolling low | … | Context / possible invalidation |
| Major support | ₹… | 20D/50D/previous-week low | … | Context only |
| Breakout level | ₹… | Prior 20D/50D/52W high | … | Active breakout trigger |
| Next overhead reference | ₹… | Prior swing/high | … | Reward feasibility |

Use “reference level” and “potential supply/demand area,” not certainty language. Levels can fail or gap through.

## 9.7 News and corporate catalysts

Monitor and classify:

- Large order / contract win or loss.
- Quarterly results and management guidance.
- Regulatory approval, investigation, penalty or notice.
- Government policy changes affecting the company/industry.
- M&A, merger, demerger, acquisition or divestment.
- Promoter pledge, release, stake sale/purchase, governance disclosures.
- Board meetings, dividends, buybacks, splits, bonus, rights issue and record dates.
- Auditor resignation/qualification, key management changes, material litigation.
- Commodity/FX movement only when clearly relevant to the company's economics.

For each event show:

- Source/exchange, exact link and announcement timestamp.
- Event date/effective date.
- Classification: positive / negative / mixed / unverified.
- Materiality: high / medium / low.
- Expected relevance to a 1–5-session holding period.
- Evidence excerpt/summary and confidence.
- Whether the event is already reflected in price (cannot be known with certainty; describe observable price response instead).

Official NSE/BSE filings are preferred. Do not use WhatsApp/Telegram rumor as a fact. If media is used, label it media-reported and link it. Never invent a catalyst.

Important event guard: identify results scheduled during the planned holding window. The initial default is to block new entries from one session before through one session after scheduled results. Corporate actions with ex-date/record date inside the holding period must be clearly shown and handled for adjusted prices.

## 9.8 F&O and institutional context

For F&O-eligible stocks:

| Price | OI | Conventional interpretation |
|---|---|---|
| Rising | Rising | Long build-up |
| Falling | Rising | Short build-up |
| Rising | Falling | Short covering |
| Falling | Falling | Long unwinding |

Also show:

- Futures premium/discount to spot and change.
- Futures OI and OI change.
- Option-chain call/put OI concentrations at relevant strikes, when reliable.
- F&O ban status and MWPL utilization where available.
- Bulk/block deals: buyer, seller, quantity, price and date.
- FII participant activity only as market-wide context, explicitly not stock-specific ownership evidence.

These are conventional interpretations, not proof of who traded or what will happen next. Cash-market long eligibility is not automatically blocked solely because the stock is in the F&O ban period.

## 9.9 Risk plan and entry

For a valid candidate show:

- Daily setup confirmation.
- Next-session ORB trigger conditions.
- Planned entry trigger and price.
- Stop price and exact invalidation method.
- Stop distance in ₹ and %.
- Target 1 (1.5R), target 2 (2R), next overhead reference.
- Realistic R after costs.
- Quantity based on configured capital/risk.
- Maximum rupee loss estimate including estimated costs.
- Capital used and cash remaining.
- Maximum hold date/session.
- Conditions that cancel the plan.

For a rejected/watchlist stock show **why no entry plan was created**, not fabricated entry/stop numbers.

---

# 10. Rejection explanation engine

A rejection is a first-class result, not a missing row.

## 10.1 Required rejection schema

Each rejection item must contain:

```json
{
  "rule_id": "SETUP-005",
  "category": "relative_strength",
  "severity": "REJECT",
  "message": "The stock underperformed Nifty 50 over the last five sessions.",
  "observed_value": -0.014,
  "threshold": 0.0,
  "unit": "decimal_return_excess",
  "as_of": "2026-11-30",
  "source_refs": ["market_bars:...", "index_bars:..."],
  "reconsider_when": "5D excess return turns positive and the other setup gates pass."
}
```

Do not make the human explanation the only stored representation. Save the rule ID, values and source references so the UI can generate consistent wording.

## 10.2 Required rule IDs

At minimum implement:

- `ELIG-001` not in configured universe.
- `ELIG-002` unsupported security type/series.
- `ELIG-003` insufficient history.
- `ELIG-004` median turnover below minimum.
- `ELIG-005` suspended/delisted/not tradable.
- `ELIG-006` exchange surveillance/restriction block.
- `ELIG-007` stale/missing required market data.
- `ELIG-008` corporate-action adjustment mismatch.
- `ELIG-009` results/event blackout.
- `ELIG-010` unacceptable spread/market impact.
- `MKT-001` market regime is `RISK_OFF`.
- `SETUP-001` 5D return <=0.
- `SETUP-002` 5D relative strength vs Nifty <=0.
- `SETUP-003` sector/peer benchmark underperforms Nifty.
- `SETUP-004` close <=20 EMA.
- `SETUP-005` 20 EMA is not rising.
- `SETUP-006` no confirmed daily breakout.
- `SETUP-007` breakout volume <1.5x baseline.
- `SETUP-008` delivery below own baseline.
- `SETUP-009` higher-high/higher-low structure fails.
- `SETUP-010` price too far below/above breakout reference.
- `SETUP-011` failed breakout / price closed back below reference.
- `RISK-001` stop is not below entry.
- `RISK-002` stop distance below configured minimum.
- `RISK-003` stop distance above configured maximum.
- `RISK-004` realistic reward <1.5R.
- `RISK-005` no-chase limit breached.
- `RISK-006` open portfolio risk limit reached.
- `RISK-007` sector concentration limit reached.
- `RISK-008` upper/lower circuit or liquidity makes exit unreliable.
- `DATA-001` source unavailable.
- `DATA-002` invalid OHLCV row.
- `DATA-003` delivery reconciliation failure.
- `DATA-004` benchmark/peer mapping unavailable.

A stock can have multiple reasons. Return all relevant reasons, ordered: hard eligibility, market risk, setup failures, execution/risk failures, data warnings.

## 10.3 Example rejection explanation

> **Rejected — not a trade candidate.** The stock rose 2.1% over five sessions, but Nifty 50 rose 2.8%, so its five-day excess return was -0.7 percentage points (`SETUP-002`). It also closed below its rising/falling 20 EMA filter (`SETUP-004`). Breakout volume was only 1.12x its 20-day average, below the required 1.50x (`SETUP-007`). Reconsider only after relative strength turns positive, price closes above a rising 20 EMA and a confirmed breakout occurs with at least 1.5x volume.

Do not write generic reasons such as “technical weakness” when the engine can show the actual measured failures.

---

# 11. Database and persistence design

Use PostgreSQL with migrations. The following is a logical schema; adapt naming to the existing repository, but do not collapse the scan history into one mutable stock row.

## 11.1 Core tables

### Reference data

- `indices(index_id, index_code, name, index_type, is_enabled, effective_from, effective_to)`
- `index_constituent_snapshots(snapshot_id, index_id, as_of_date, source, source_checksum, imported_at)`
- `index_constituents(snapshot_id, instrument_id, effective_from, effective_to, industry, weight_pct nullable)`
- `instruments(instrument_id, nse_symbol, isin, company_name, series, exchange_token, provider_key, active_from, active_to)`
- `instrument_benchmarks(instrument_id, primary_benchmark_id, benchmark_type, mapping_reason, effective_from, effective_to)`

### Market data

- `daily_bars(instrument_id, trade_date, open, high, low, close, adjusted_open, adjusted_high, adjusted_low, adjusted_close, volume, traded_value, vwap, source_id, quality_status)`
- `index_daily_bars(index_id, trade_date, open, high, low, close, source_id, quality_status)`
- `intraday_bars(instrument_id, interval, bar_start, open, high, low, close, volume, traded_value, vwap, source_id)`
- `delivery_daily(instrument_id, trade_date, traded_qty, deliverable_qty, delivery_pct, source_id, quality_status)`

### Events and controls

- `corporate_events(event_id, instrument_id, event_type, title, summary, sentiment, materiality, event_date, announced_at, source_name, source_url, verification_status, confidence)`
- `surveillance_daily(instrument_id, trade_date, price_band_low, price_band_high, asm_stage, gsm_stage, esm_flag, trade_to_trade, periodic_call_auction, suspended, source_id)`
- `derivatives_daily(instrument_id, trade_date, futures_close, spot_close, futures_oi, oi_change, futures_basis_pct, ban_flag, mwpl_utilization, source_id)`
- `option_oi_snapshots(instrument_id, trade_date, expiry, strike, option_type, oi, oi_change, source_id)`
- `bulk_block_deals(deal_id, instrument_id, trade_date, buyer, seller, quantity, price, deal_type, source_id)`

### Engine outputs

- `scan_runs(run_id, trade_date, strategy_version, config_hash, universe_snapshot_id, status, started_at, completed_at, expected_instruments, processed_instruments, failed_instruments, source_health_json)`
- `scan_run_checkpoints(run_id, stage, partition_key, status, attempt_count, last_error, updated_at)`
- `feature_snapshots(run_id, instrument_id, features_json, feature_version, data_coverage_pct)`
- `stock_scan_results(run_id, instrument_id, state, score, score_breakdown_json, rank, primary_benchmark_id, benchmark_type, data_coverage_pct, decision_summary, created_at)`
- `stock_rule_results(run_id, instrument_id, rule_id, severity, passed, observed_value, threshold_value, unit, message, source_refs_json, reconsider_when)`
- `trade_plans(plan_id, run_id, instrument_id, plan_state, breakout_type, breakout_level, orb_high, orb_low, vwap_at_trigger, entry_trigger, planned_entry, stop_price, target_1, target_2, planned_qty, risk_budget, estimated_costs, realistic_r, expires_at, invalidation_json)`
- `paper_trades(paper_trade_id, plan_id, entry_time, entry_price, qty, exit_time, exit_price, exit_reason, gross_pnl, net_pnl, slippage, fees_json, status)`
- `data_ingestion_runs(ingestion_id, source_name, dataset, as_of_date, received_at, checksum, status, row_count, parser_version, error_json)`
- `strategy_versions(strategy_version, config_hash, activated_at, retired_at, changelog, code_commit)`

## 11.2 Database constraints and idempotency

- Unique `(instrument_id, trade_date)` on daily bars and delivery rows per source/version policy.
- Unique `(instrument_id, interval, bar_start)` on intraday bars.
- Unique `(run_id, instrument_id)` on feature snapshot and scan result.
- Unique `(run_id, instrument_id, rule_id)` where rule is one result per instrument; if multiple occurrences are needed, add `occurrence_key`.
- Upsert only after validating the source version; preserve raw source records separately.
- Store each scan as immutable historical output. Do not overwrite yesterday's score with today's score.
- Use foreign keys for instrument, index and run identifiers.
- Keep the config hash and code commit for every run.

---

# 12. Fault tolerance, resilience and operational safety

The requirement is not “never fail” (no production system can guarantee that); it is **a local error must not take down the entire daily scan, and failure must be visible and recoverable**.

## 12.1 Never run the full scan in a FastAPI request

- API serves persisted results and control/status endpoints.
- Scheduler creates a run and enqueues work.
- Workers ingest/process bounded partitions.
- Database stores checkpoints and results.
- Frontend polls status or subscribes to updates; it never owns execution state.

## 12.2 Idempotent resumable stages

Each stage receives `run_id`, `trade_date`, `strategy_version`, `config_hash` and partition key. Re-running a completed partition must not create duplicate rows or duplicate trade plans.

Persist checkpoints after each successful partition. If a worker crashes, restart only incomplete work. The orchestrator should calculate expected instrument count from the universe snapshot and reconcile processed + failed + pending counts.

## 12.3 Retries and rate limiting

- Retry transient network errors, 429s and 5xx with exponential backoff + jitter.
- Do not retry permanent 4xx/authentication/schema errors indefinitely.
- Use per-provider token-bucket rate limits and concurrency caps.
- Add request timeout, total retry deadline and circuit breaker.
- Open circuit after repeated provider failures; continue independent stages and mark dependent features incomplete.
- Dead-letter failed tasks with enough context to replay safely.
- Never log secrets or complete auth headers.

## 12.4 Partial failures

A single stock with corrupt bars must be isolated and recorded as `DATA_INCOMPLETE`; it must not abort other stocks. A failed delivery file may prevent final trade qualification, but the market/index analysis can still complete and be published as partial with a visible warning.

Define mandatory vs optional source dependencies. The daily report must show:

- Expected constituents.
- Fully processed constituents.
- Rejected/blocked/no-setup counts.
- Data-incomplete count.
- Pending count.
- Missing source names.
- Scan completion percentage.

Never publish an incomplete run as “100% complete.”

## 12.5 Database and worker safeguards

- Bounded database connection pools.
- Batch inserts/upserts; avoid one transaction per field.
- Short transactions; do not hold DB locks while calling external APIs.
- Database health check and connection retry with bounded backoff.
- Worker memory/time limits; batch feature calculation by a configurable number of symbols.
- Scheduler distributed lock so only one final scan is created per trading date/config version.
- Process termination must leave checkpoints consistent.
- Backups and migrations tested before production.

## 12.6 Observability

Structured logs must include `run_id`, `stage`, `partition`, `instrument_id` where applicable, provider, attempt and error category. Add metrics:

- scan duration per stage;
- data freshness lag;
- request count, latency and 429 count per provider;
- queue depth and retry count;
- processed/failed/pending symbol count;
- database pool usage and query latency;
- worker memory and CPU;
- data-quality failures;
- number of generated candidates and blocks.

Alerts for incomplete daily run, stale market data, authentication failure, repeated provider 429, database unavailable, worker crash loop and unexpected membership-count changes.

## 12.7 Failure behavior

- Provider down: stop that provider's calls, use an approved alternate source only if reconciled; otherwise mark dependent data incomplete.
- Database down: stop accepting new work, retain safe queue state, reconnect and resume; do not claim scan success.
- Queue down: scheduler must not create an untracked partial scan; record failure and alert.
- Index member file missing: do not use a stale membership as current without marking it; keep last known snapshot with `STALE_UNIVERSE` and do not claim full current-universe coverage.
- Delivery report late: publish market/technical partial analysis, but keep delivery-dependent trade gate unresolved; final candidates remain pending/incomplete.
- One symbol parse error: isolate symbol, preserve the original file, record the reason and process remaining symbols.

---

# 13. Frontend requirements

## 13.1 Main dashboard

Top area:

- Scan date and status: `Complete`, `Partial`, `Pending data`, `Failed`.
- Universe counts: expected, processed, candidate, watchlist, rejected, blocked, data incomplete.
- Market regime and 10-point market score.
- Ten-index performance heatmap/table.
- Selected-universe breadth.
- Leading and lagging sector/peer benchmarks.

Main panels:

1. Strong candidates (score >=85 and all hard gates pass).
2. Good candidates (75–84 and all hard gates pass).
3. Pre-breakout watchlist.
4. Watchlist / no setup.
5. Rejected / blocked / data-incomplete ledger.

Provide filters by index membership, score, sector/peer benchmark, setup type, market-cap segment, state and rejection reason.

## 13.2 All-stock scan ledger

Must show every unique constituent, including rejected stocks. Columns:

- Rank (candidate rank only; not fake rank for blocked stocks).
- Symbol and name.
- Index memberships.
- Primary benchmark and benchmark type.
- Price and 1D/5D return.
- 5D RS vs Nifty.
- 5D sector/peer excess return.
- Close vs 20 EMA.
- Breakout state and distance to reference.
- Volume ratio.
- Delivery ratio.
- Score /100.
- State.
- Top rejection/warning reasons.
- Data coverage.

## 13.3 Stock detail page

Use the mandatory insight-report sections from Section 9. Show a chart with daily, 1-hour and 15-minute timeframes. Keep existing Market Charts / Live Chart functionality isolated; do not rebind their interval state or alter other pages as part of this feature.

## 13.4 Rejection ledger

A dedicated view must permit the user to inspect why every stock was excluded. Show all reasons, not only the first. Include observed value, threshold, date, source and “reconsider when” text. Provide CSV export for audit.

## 13.5 Score explanation

Every score must be expandable into category scores and subfeature points. A score without a traceable breakdown is invalid.

---

# 14. Backtesting, validation and calibration

Do not call this strategy profitable until it has been tested out of sample with realistic costs and slippage.

## 14.1 Backtest integrity

- Use historical point-in-time index constituent snapshots to prevent survivorship bias.
- Use only data that was actually available at the decision timestamp.
- Apply corporate-action adjustments correctly.
- Avoid lookahead in rolling highs, EMA values, opening ranges, event data and intraday fill assumptions.
- Model missing/delayed delivery data realistically.
- Use the same feature and scoring code in backtest and production.
- Include brokerage, STT, exchange charges, GST, stamp duty, SEBI charges and slippage using effective-date configuration and actual broker assumptions. Do not hard-code rates from memory.
- Model gaps through stop levels conservatively; stop-loss is not guaranteed at the requested price.

## 14.2 Required report metrics

- Number of signals, number of trades and exposure days.
- Win rate.
- Average win, average loss and expectancy in rupees and R.
- Profit factor.
- Median and mean holding period.
- Maximum drawdown and recovery time.
- Maximum adverse excursion (MAE) and maximum favourable excursion (MFE).
- Gross P&L vs net P&L after costs.
- Slippage distribution.
- Results by index membership, market regime, sector/peer, breakout type and score band.
- Results by year and rolling out-of-sample period.
- Candidate count per day and fraction that became valid entries.

A 100-setup sample is only an initial sanity check. Seek a materially larger sample across different market regimes before relying on results. Use walk-forward/out-of-sample testing; do not optimize only for win rate.

## 14.3 Calibration policy

- Version every score weight, threshold and strategy rule.
- Change one family of parameters at a time.
- Compare the new version out of sample to the previous version.
- Track performance drift monthly/quarterly.
- Do not automatically retrain/reweight the strategy each day.
- Run a paper-trading period before considering any real execution integration.

---

# 15. Testing plan and acceptance criteria

## 15.1 Unit tests

- Current and historical constituent import, overlapping memberships and deduplication.
- Benchmark mapping: selected sector index, synthetic peer basket and parent proxy.
- Return/relative-strength calculations with aligned dates.
- EMA warm-up and rising/falling logic.
- Rolling 20D/50D/52W highs excluding the current session.
- Breakout close buffer and failed-breakout detection.
- HH/HL windows with no lookahead.
- Volume ratio excludes current session from its baseline.
- Delivery percentage and prior-20 median excludes today.
- RSI/ROC/MACD support calculations.
- ORB first-15-minute window and next-bar trigger.
- VWAP weighting and approximate-VWAP label.
- Entry trigger, no-chase, stop, target and quantity boundaries.
- Score total exactly 100 when all components are applicable.
- N/A weight redistribution vs source outage behavior.
- Every rejection rule emits a stable rule ID, observed value and threshold.
- No ATR feature, pullback-entry signal or candlestick-pattern strategy is reachable in v1.

## 15.2 Integration tests

- Provider 429, 5xx, timeout, malformed response and expired token.
- NSE daily file arrives late or is missing.
- Delivery feed unavailable while price feed is healthy.
- Corporate action creates adjusted/raw-price discontinuity.
- Database disconnect during one partition.
- Worker process killed mid-run and resumed.
- Scheduler invoked twice for the same trade date.
- Duplicate source file ingested twice.
- One invalid symbol does not prevent other symbols from completing.
- Index constituent count changes and constituent overlap changes.
- F&O data N/A for non-F&O stock.
- Surveillance stage changes between sessions.

## 15.3 End-to-end tests

For a complete simulated market day:

1. Import ten index memberships.
2. Deduplicate and persist the universe snapshot.
3. Ingest daily prices, indices and delivery.
4. Ingest official announcements and applicable F&O/surveillance feeds.
5. Validate every feed.
6. Compute market regime and breadth.
7. Compute all stock features.
8. Run all hard gates.
9. Score eligible stocks.
10. Create trade plans only for qualifying daily breakouts.
11. Persist a result for every unique constituent.
12. Verify UI counts match backend counts.
13. Verify all rejected/blocked/incomplete stocks show explanations.

## 15.4 Release acceptance criteria

The release is not complete until all of the following are true:

- 100% of the current deduplicated universe has a terminal result or an explicitly visible pending/data-incomplete state.
- No stock outside the ten-index union appears as a candidate.
- Every symbol retains all current index memberships.
- Duplicate runs do not duplicate results or plans.
- A worker crash can resume without restarting already completed partitions.
- A feed outage never silently creates a bullish score or entry plan.
- Every numeric score has a complete point ledger.
- Every rejection has one or more exact rule reasons.
- Every entry plan has a trigger, stop, target, quantity, R calculation and expiration.
- No trade is issued when realistic reward is below 1.5R.
- No plan is created for a pre-breakout stock that has not confirmed a breakout.
- No pullback, ATR, volatility-contraction, candlestick-pattern or mean-reversion signal is generated.
- There is no live order-placement code path in v1.
- Backtest and live calculations pass parity tests on identical historical inputs.

---

# 16. Phased implementation plan

Implement in this order. Do not skip foundational data work to build a flashy dashboard.

## Phase 0 — Repository inspection and safe integration

- Inspect current project architecture, migrations, API routes, chart components and background processes.
- Identify reusable candle, instrument, index and strategy code.
- Preserve existing Market Charts, Live Chart and Strategy Workspace behavior.
- Write a short repository-impact map before changing files.
- Add the new engine as a separately versioned module/feature flag.

**Exit criteria:** architecture map, migration plan, feature-flagged module skeleton and tests still passing.

## Phase 1 — Universe and reliable ingestion

- Import the ten index constituent lists.
- Deduplicate symbols and preserve memberships/effective dates.
- Resolve instrument IDs/ISIN/provider keys.
- Load 200+ daily sessions and index histories.
- Ingest daily delivery data and source metadata.
- Add scheduler, worker, checkpoints, retries and scan-run status.

**Exit criteria:** all unique members get an ingestion/data-quality status; reruns are idempotent.

## Phase 2 — Market and stock feature engine

- Implement market regime and selected-universe breadth.
- Implement returns, relative strength, EMA, breakout levels, HH/HL, volume and delivery.
- Implement selected-sector/synthetic-peer benchmark logic.
- Add feature snapshots and deterministic unit tests.

**Exit criteria:** reproducible feature values for every valid constituent and explicit missing-data states.

## Phase 3 — Eligibility, scoring and rejection explanations

- Implement hard eligibility rules.
- Implement strict bullish setup filters.
- Implement exact 100-point model and missing-data policy.
- Persist every score and every rejection reason.

**Exit criteria:** deterministic complete daily stock ledger; no unexplained pass/fail rows.

## Phase 4 — Insights, catalysts and F&O context

- Add company announcements, corporate-event calendar and risk classification.
- Add F&O/OI, futures basis, deals and surveillance status where applicable.
- Add mandatory stock insight report.

**Exit criteria:** candidate and rejected-stock detail pages have source-linked evidence and risk context.

## Phase 5 — Entry, stop, target and paper trading

- Add ORB/VWAP confirmation.
- Implement no-chase rules, structural stop (no ATR), 1.5R/2R targets and quantity sizing.
- Add plan expiry and 5-session time exit.
- Connect to paper-trading journal only; no live orders.

**Exit criteria:** every entry-ready plan is fully calculated, explainable and simulated conservatively.

## Phase 6 — UI, audit and hardening

- Build dashboard, all-stock ledger, insight detail and rejection ledger.
- Add CSV export, monitoring, operational alerts and run history.
- Load/chaos test and backtest the full workflow.

**Exit criteria:** release acceptance criteria in Section 15.4 pass.

---

# 17. Instructions to the coding agent

Treat this document as the source of truth. Before coding, inspect the existing repository and produce a file-level implementation plan. Then implement the phases in order, running tests after each phase.

**Mandatory coding-agent rules:**

1. Do not expand the universe beyond the ten configured indices.
2. Do not silently add India VIX or unselected indices.
3. Do not implement pullback, mean-reversion, gap-fill, ATR, volatility-contraction, candlestick-pattern or standalone support/resistance trading.
4. Support/resistance values are insight/context only; a rolling previous high may be used as a breakout reference.
5. Do not create live order endpoints, broker order calls or automatic execution.
6. Never put broker tokens in frontend code, logs or commits.
7. Never run the whole scan synchronously in FastAPI request handlers.
8. Never let one symbol/feed failure crash the full scan.
9. Never hide missing/stale data; use explicit data-incomplete state.
10. Never create a score or trade plan from future data or lookahead.
11. Never emit a candidate without a traceable score breakdown and passing hard gates.
12. Never emit a rejection without actual rule IDs and measured evidence.
13. Never hard-code index membership, provider rate limits, costs, tick sizes or exchange restrictions as permanent truth; ingest/configure and version them.
14. Do not alter unrelated chart state bindings, timeframe selectors or existing Strategy Workspace behavior.
15. Add migrations, typing, logging, tests and operational documentation with each feature.
16. If the repository's current implementation conflicts with this specification, report the exact conflict and propose a minimal migration; do not quietly change the strategy.
17. Keep each implementation phase independently testable and resumable.

## Final definition of done

The project is complete only when it can prove, from a saved daily run, that every stock in the current ten-index union was processed; every stock received a score/state or an explicit data error; every candidate has an explainable entry/stop/target/risk plan; every rejected stock has exact reasons; and a failed worker/provider/database connection can be recovered without corrupting or duplicating the run.

---

# 18. Official reference links

These links are implementation references, not a claim that every endpoint is a free or redistributable data API. Verify current terms, file formats and licensing before deployment.

1. NSE Indices market data: https://www.niftyindices.com/market-data
2. NSE Indices dashboard: https://www.niftyindices.com/reports/index-dashboard
3. Nifty Midcap 150 constituent download/methodology page: https://www.niftyindices.com/indices/equity/broad-based-indices/nifty-midcap-150
4. NSE All Reports: https://www.nseindia.in/all-reports
5. NSE historical reports archive: https://www.nseindia.in/static/resources/historical-reports-capital-market-daily-monthly-archives
6. NSE security-wise price-volume/delivery archive: https://www.nseindia.in/report-detail/eq_security
7. NSE corporate announcements: https://www.nseindia.in/companies-listing/corporate-filings-announcements
8. NSE price bands and surveillance actions: https://www.nse.in/static/market-data/price-bands-surveillance-actions
9. NSE Clearing F&O position limits / ban-period list: https://www.nseclearing.in/risk-management/equity-derivatives/position-limits
10. NSE market timings and holidays: https://www.nseindia.in/resources/exchange-communication-holidays
11. Upstox API rate limits: https://upstox.com/developer/api-documentation/rate-limiting/
12. Upstox Historical Candle Data V3: https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/

