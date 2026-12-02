# PHASE 3 — Eligibility Screening, 100-Point Ranking & Explainable Decisions

**Document type:** Implementation contract for the coding agent  
**Project:** NSE long-only, cash-equity swing-trading research engine  
**Phase:** 3 of 7  
**Prerequisites:** Phase 0 accepted; Phase 1 and Phase 2 implemented, tested and available in the repository  
**Scope boundary:** This phase screens and ranks. It does not implement detailed news research, full F&O research, entry timing, position sizing, stop/target execution plans or live orders.

---

## 0. Mandatory instruction to the coding agent

Implement Phase 3 in the existing Track B repository. Do not build a parallel application, replace the existing database, rewrite working modules, or change existing chart/strategy functionality outside the approved integration points.

Read the master build specification, Phase 1 implementation contract, Phase 2 feature-engine contract, both phase configuration files, and this document before changing code. Existing repository code is the source of truth for naming conventions and integration patterns; the requirements in this document are the source of truth for Phase 3 behaviour. Where there is a conflict, document it and preserve existing working functionality unless a migration is demonstrably required.

This is an implementation task, not a planning-only task. Inspect first, produce a concise impact map, then implement all Phase 3 deliverables and tests. Do not stop after writing a plan unless a genuinely blocking dependency prevents safe implementation.

### 0.1 Phase 3 completion definition

Phase 3 is complete only when the engine can, for every completed trading session:

1. evaluate every unique current constituent in the deduplicated union of the ten configured indices;
2. apply hard eligibility gates before scoring;
3. evaluate each bullish setup filter individually;
4. calculate a deterministic fixed-weight score with a complete sub-score ledger;
5. rank comparable securities without hiding missing data or proxy benchmarks;
6. classify each security into an explicit outcome state;
7. provide specific evidence-based pass, warning, fail, block and data-quality reasons;
8. persist a result for every security, including rejected, blocked and data-incomplete securities;
9. expose market, sector/peer, ranking, stock and run-level read APIs;
10. pass unit, integration, replay, regression and coverage tests.

A top-10 list alone is not an implementation. The full scan ledger is mandatory.

### 0.2 Non-negotiable strategy scope

The stock universe is only the deduplicated, point-in-time union of:

- Nifty 50;
- Nifty Bank;
- Nifty Financial Services;
- Nifty Next 50;
- Nifty Midcap 150;
- Nifty Smallcap 250;
- Nifty IT;
- Nifty Auto;
- Nifty Pharma;
- Nifty Metal.

Retain all memberships for a security. Count a security once in the all-universe scan. A security appearing in more than one index is still one stock result, with all relevant index memberships attached.

**Enabled strategy family for this phase:** long-only breakout discovery, momentum confirmation, relative strength, sector/peer leadership, volume confirmation and delivery participation.

**Supporting/advanced method registry:** keep separate feature/strategy identifiers available for gap-up continuation, VWAP reclaim, opening-range breakout, anchored VWAP, Volume Profile, Fibonacci extensions, OBV divergence, RSI divergence and relative volume. Phase 3 may consume features already produced by Phase 2 or store a `NOT_EVALUATED_BY_SCOPE` status; it must not fabricate calculations that belong to another phase. These must not silently add points to the core 100-point breakout score. Gap-up continuation/ORB/VWAP may be used by Phase 5 as entry confirmation; Anchored VWAP/Volume Profile/Fibonacci and divergence insights are assigned to the advanced insight layer (Phase 4/5 according to their data dependency).

**Explicitly disabled in the primary breakout strategy:** pullback trading (including controlled pullbacks and retest entries), standalone candlestick-pattern strategies, ATR calculations or ATR-based analysis, volatility-based scoring/filters, volatility contraction, and standalone support/resistance trading.

**Experimental extension families:** gap-fill and mean-reversion were included in the user's broader method list. They must be represented by isolated, versioned strategy-plugin definitions with feature flags OFF by default. They must not alter the primary breakout gates or share its score until separately specified, implemented, and validated with walk-forward backtests and net-of-cost expectancy. Phase 3 creates the extension registry/contract only; it does not enable their signals.

Support/resistance references from Phase 2 may be displayed and may define the breakout threshold or preliminary risk geometry. They must not create a support-bounce or resistance-rejection signal. A failed breakout is an invalidation/rejection condition only, never a short or reversal signal.

No India VIX dependency is allowed. Do not add unapproved indices or stocks outside the ten-index union.

---

# 1. Phase 3 responsibilities and boundaries

## 1.1 Inputs from Phase 1

Consume persisted, versioned records through existing repositories/services, not by calling market-data providers independently from the scoring process:

- current and historical index membership snapshots;
- canonical security identity and NSE trading metadata;
- daily OHLCV and traded value;
- historical data quality and corporate-action/price-basis metadata;
- delivery quantity and delivery percentage records;
- quote/spread observations if Phase 1 provides them;
- exchange calendar and security status/restriction facts;
- source, timestamp, finality and correction/version metadata.

## 1.2 Inputs from Phase 2

Consume versioned Phase 2 snapshots:

- ten index trend and return features;
- selected-universe breadth, with coverage denominators;
- market-regime state and evidence;
- stock returns and momentum over 1D/3D/5D/10D/20D;
- stock relative strength vs Nifty 50;
- stock relative strength vs resolved sector index, synthetic peer basket or explicitly labelled parent-index proxy;
- EMA 9/20/50, SMA 200 and slopes;
- breakout references and states;
- higher-high/higher-low structure;
- volume ratios and OBV direction;
- delivery baselines and delivery state;
- Phase 2 data-quality statuses;
- support/resistance context levels and their provenance.

Phase 3 must not recalculate Phase 2 indicators independently. If a Phase 2 feature is wrong, fix it in Phase 2, increment the feature-set version, and replay Phase 3.

## 1.3 Outputs of Phase 3

For every security/session, persist:

- hard-gate results;
- each bullish setup-filter result;
- outcome status and reasons;
- category and subcategory scores;
- raw fixed-weight score;
- score completeness and comparability metadata;
- provisional rank and final rank when all inputs are resolved;
- index memberships and selected benchmark details;
- evidence values and source references;
- configuration and code/model versions;
- deterministic explanation payload.

## 1.4 Explicitly deferred to Phase 4 and Phase 5

Phase 4 owns detailed official-news/corporate-catalyst analysis, event interpretation, F&O positioning, bulk/block deal interpretation and complete stock research reports. Phase 5 owns next-session opening-range confirmation, entry trigger, final stop-loss, target, position size, portfolio risk checks and paper-trade lifecycle.

Phase 3 must define clean interfaces for the deferred data, but must not fabricate it. It may compute a provisional technical ranking before Phase 4 data is connected. It must not label that provisional result as a fully cleared trade candidate.

---

# 2. Core decision architecture

Process each stock in this order. Do not mix the stages.

1. **Universe validation** — Is it in the current point-in-time configured index union?
2. **Data-integrity validation** — Are required inputs valid, final, current and price-basis consistent?
3. **Hard eligibility gates** — Is the security tradable and suitable for this engine's operational constraints?
4. **Bullish setup-filter evaluation** — Does it meet the user's required market/sector/stock/breakout conditions?
5. **Scoring** — Calculate fixed-weight points and preserve every component.
6. **Outcome classification** — Candidate, watchlist, rejected, blocked, or incomplete.
7. **Ranking** — Rank only comparable records and keep all records in the scan ledger.
8. **Explanation** — Generate evidence-backed reasons for every outcome and score.

A hard block or critical data-quality failure cannot be overridden by score. A score is a ranking heuristic, not a probability, prediction or guarantee of profit.

## 2.1 State machine

Use the following canonical outcomes. Persist one primary outcome plus any number of reason codes.

| Outcome | Meaning | Can receive a Phase 5 entry plan? |
|---|---|---:|
| `PROVISIONAL_CANDIDATE` | Meets the Phase 3 technical candidate gates and score threshold, but Phase 4 catalyst/positioning clearance is not yet complete | No |
| `TRADE_CANDIDATE` | Meets all candidate gates and full score is complete, including Phase 4 clearance | Phase 5 may evaluate it |
| `PRE_BREAKOUT_WATCHLIST` | Constructive setup and near a valid breakout reference, but daily breakout is not confirmed | No |
| `WATCHLIST` | Eligible and worth monitoring, but one or more non-safety setup/score requirements are not met | No |
| `REJECTED` | Valid, eligible data but it fails a core bullish selection requirement or falls below the configured floor | No |
| `BLOCKED` | Exchange/tradability/event/market hard block makes a new long unsuitable | No |
| `DATA_INCOMPLETE` | Required information is missing, stale, invalid, inconsistent or not final | No |
| `NOT_IN_UNIVERSE` | Not in the current ten-index union | No |
| `NOT_EVALUATED` | Session not eligible for processing, e.g. exchange holiday or explicit operational hold | No |

`TRADE_CANDIDATE` is not a buy instruction. It means eligible for Phase 5 entry validation. There is no direct broker order action in Phase 3.

## 2.2 Primary-state precedence

When several outcomes apply, determine the primary status using this precedence:

1. `NOT_IN_UNIVERSE`;
2. `NOT_EVALUATED`;
3. `DATA_INCOMPLETE` for essential data failure;
4. `BLOCKED` for hard safety or tradability restriction;
5. `REJECTED` for failed core bullish setup requirements;
6. `PRE_BREAKOUT_WATCHLIST`;
7. `PROVISIONAL_CANDIDATE` or `TRADE_CANDIDATE`;
8. `WATCHLIST`.

Store all applicable reasons, including lower-priority failures. Example: a stock can have positive momentum but be `BLOCKED` because it is trade-to-trade; it must retain both the positive evidence and the block reason.

Do not use the precedence list to hide the reason that actually determined the decision. Set `primary_reason_code` to the highest-severity decision reason and preserve all reason codes in a separate collection.

---

# 3. Input and freshness contract

## 3.1 Session date

All decisions are keyed to the exchange trading session, not the server's local date. A completed EOD scan uses the latest finalized NSE session in the exchange calendar. Never treat a holiday/weekend as a missing market session.

The current session's EOD OHLCV, delivery and index snapshots must be final according to their respective source contracts. If a provider returns provisional/intraday data, do not use it for the EOD ranking run.

## 3.2 Essential data for a full technical candidate

Required for the Phase 3 technical eligibility decision:

- current universe membership for the session;
- canonical security identity and permitted trading series;
- finalized daily OHLCV and traded value;
- valid Nifty 50 daily series;
- resolved sector/peer comparator with correct type and coverage;
- 5D return and 5D relative-strength data;
- EMA 20 and its 5-session slope;
- prior breakout reference and current breakout state;
- prior 20-session average volume and current breakout-session volume;
- price-structure state;
- corporate-action price-basis validation.

For a strict `PROVISIONAL_CANDIDATE`, require delivery data if it is applicable and officially available for the security/session. A missing delivery feed is not 0% delivery; mark the result `DATA_INCOMPLETE` for strict-candidate classification while allowing an explicitly labelled lower-confidence watchlist record if all other core fields are valid.

## 3.3 Optional/contextual data

Spread/quote, F&O, bulk/block deals and catalyst research may not be available in Phase 3. They must have an explicit status and source timestamp. Never invent zero OI, no catalyst, no deal, a neutral spread or a clean event calendar.

## 3.4 Freshness defaults

Initial configurable rules:

- EOD security candles: latest finalized trading session, exactly aligned with the scan session;
- index candles: same session and finality;
- delivery file: same security/session, official final file or accepted licensed equivalent;
- quote/spread snapshot: identify observation timestamp and maximum allowed age; do not use a stale quote as current;
- membership snapshot: effective for the scan session, not merely latest downloaded file;
- restrictions and event feeds: effective date and source publication timestamp must be retained.

When an input's freshness threshold is exceeded, return `SOURCE_STALE`. Do not silently carry forward a stale value.

---

# 4. Hard eligibility gates

Hard gates are pass/fail/unknown and run before scoring. A failed hard gate is never rescued by the score.

Initial thresholds are configurable in `phase3_screening_config.yaml`; they're screening heuristics to validate in historical and paper testing, not universal truths or exchange regulations.

| Rule ID | Gate | Default logic | Failure outcome |
|---|---|---|---|
| `ELIG-001` | Index-universe membership | Current security must belong to at least one of the ten configured indices on the session | `NOT_IN_UNIVERSE` |
| `ELIG-002` | Security type/series | NSE mainboard cash equity in configured permitted series; exclude SME and non-equity instruments | `BLOCKED` |
| `ELIG-003` | Historical data | At least 200 completed daily sessions for standard screening; breakout type still requires its own full lookback | `DATA_INCOMPLETE` or reduced-history watchlist |
| `ELIG-004` | Liquidity | 20-session median traded value >= ₹5 crore | `REJECTED` |
| `ELIG-005` | Trading status | Not suspended, delisted or otherwise unavailable for normal trading | `BLOCKED` |
| `ELIG-006` | Exchange restrictions | Apply explicit severity rules for current ASM/GSM/ESM, trade-to-trade, auction, price-band or other restrictions | `BLOCKED` or warning according to configured rule |
| `ELIG-007` | Data freshness | All essential inputs final, current and session-aligned | `DATA_INCOMPLETE` |
| `ELIG-008` | Corporate-action integrity | No unresolved split/bonus/merger/rights adjustment issue affecting returns or breakout prices | `DATA_INCOMPLETE` |
| `ELIG-009` | Scheduled event risk | Default new-entry blackout from one trading session before to one session after scheduled results; Phase 4 must supply/clear this gate | `BLOCKED` or `CLEARANCE_PENDING` |
| `ELIG-010` | Spread/execution quality | If reliable current quote exists, spread <=0.20% by default; above threshold is blocked/rejected as configured | `BLOCKED` or `DATA_INCOMPLETE` if required quote is missing |
| `ELIG-011` | Price integrity | Valid positive OHLC, no duplicate unresolved canonical bar, permitted tick/series metadata | `DATA_INCOMPLETE` |
| `ELIG-012` | Circuit/exit feasibility | Flag securities with repeated circuit locks or an exchange restriction that makes reasonable exit impracticable | `BLOCKED` |

### 4.1 Restrictions must be classified, not blanket-filtered

- Do not automatically reject every ASM security. Read current stage, action and effective date; map to explicit warning/block severity.
- GSM/ESM, trade-to-trade, periodic call auction, suspension and price-band behaviour must be handled using current security-specific exchange facts.
- An F&O ban is a derivatives-segment restriction. It does **not automatically prohibit a cash-equity purchase**. Flag it for Phase 4 and block only derivatives actions; do not reject a cash-equity stock solely because it is in the F&O ban list.
- A security in a series not permitted by this cash strategy is blocked.
- Never infer an exchange restriction from social media or an old list.

### 4.2 Liquidity calculation

`median_traded_value_20d = median(close[d] * traded_quantity[d])` over the prior 20 completed sessions, using the agreed traded-value field if the exchange supplies it. If official traded value exists, prefer it over a derived approximation and persist the source field.

Default bands for the 4-point liquidity component:

- >= ₹20 crore: 4 points;
- >= ₹10 crore and < ₹20 crore: 3 points;
- >= ₹5 crore and < ₹10 crore: 2 points;
- < ₹5 crore: fail `ELIG-004`.

Do not combine turnover in INR with turnover in another unit without an explicit conversion.

### 4.3 Spread calculation

When a fresh best bid/ask quote is available:

`spread_pct = ((best_ask - best_bid) / ((best_ask + best_bid) / 2)) * 100`

Validate positive bid/ask, ask >= bid and a valid timestamp. If locked/crossed quotes are seen, mark quote invalid and do not give 2 spread points. A stale quote is not a current spread.

---

# 5. Mandatory bullish setup filters

These user-defined filters are evaluated individually. The result must be one of `PASS`, `FAIL`, `UNKNOWN`, `NOT_APPLICABLE`, with observed value, threshold, timestamp and reason.

| Filter ID | Filter | Pass condition | Strict-candidate requirement |
|---|---|---|---|
| `SETUP-001` | 5-day return | Stock 5D return > 0% | Required |
| `SETUP-002` | Relative strength vs Nifty | Stock 5D excess return vs Nifty 50 > 0 percentage points | Required |
| `SETUP-003` | Sector/peer leadership | Primary sector index or synthetic peer basket 5D return > Nifty 50 5D return | Required |
| `SETUP-004` | Price vs 20 EMA | Latest finalized close > 20 EMA | Required |
| `SETUP-005` | Rising 20 EMA | 20 EMA now > 20 EMA five completed sessions earlier | Required |
| `SETUP-006` | Breakout volume | Breakout-session volume >= 1.5x prior 20-session average volume | Required for confirmed breakout candidate |
| `SETUP-007` | Delivery confirmation | Delivery % > stock's prior 20-session median delivery %, same cash-equity security and session | Required when applicable and data is available; unknown cannot pass |
| `SETUP-008` | Price structure | Higher-high AND higher-low structure positive | Required |
| `SETUP-009` | Breakout proximity/confirmation | Confirmed daily close above valid prior reference; if 0–2% below reference, pre-breakout watchlist only | Confirmed for candidate |
| `SETUP-010` | Failed breakout check | No active un-reclaimed failed-breakout state for the current setup | Required |
| `SETUP-011` | Benchmark identity | Sector index or valid synthetic peer basket; parent-index proxy must be explicitly flagged | Synthetic/official sector required for strict candidate; proxy => watchlist pending review |
| `SETUP-012` | Market regime | Regime not `RISK_OFF`; `WEAK_MARKET` suppresses new candidate promotions unless specifically overridden by approved config | Required |

### 5.1 Delivery definition

`delivery_pct = deliverable_quantity / traded_quantity * 100` for the same exchange security and session. Reject invalid denominators, values outside valid source bounds, wrong series or misaligned session dates.

Baseline: median of prior 20 completed sessions, excluding the current session. Delivery is confirmed when current delivery percentage is greater than that baseline. A configurable stronger confirmation ratio (default 1.20x baseline) earns full delivery points.

Delivery percentage is not proof of institutional accumulation. Compare with the stock's own history and display deliverable quantity, traded quantity, current percentage, historical median and ratio.

### 5.2 Breakout definitions

The breakout reference is calculated by Phase 2 from prior completed sessions, excluding the current breakout session. Use only the reference types from Phase 2: `RANGE_5_20D`, `HIGH_20D`, `HIGH_50D`, `HIGH_52W`.

Daily close confirmation requires:

`close > prior_reference + max(tick_size, prior_reference * breakout_buffer_pct)`

Default `breakout_buffer_pct = 0.10%`, subject to the valid tick-size increment. Breakout volume uses the volume on the breakout session versus the mean volume of the prior 20 completed sessions; never include current volume in the baseline.

A stock 0–2.0% below a prior resistance/breakout reference may be `PRE_BREAKOUT_WATCHLIST` if its other required trend and relative-strength conditions pass. It is not a confirmed breakout and cannot receive a trade entry plan.

A close above resistance without required volume is `INTRADAY_PENETRATION_ONLY` or `CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME`, not a confirmed breakout candidate.

### 5.3 No-chase condition

Phase 3 records distance from breakout reference. Phase 5 owns exact entry-trigger price checks. Initial no-chase rule for Phase 5: do not issue a new entry trigger more than 2.0% above the relevant breakout reference. Phase 3 can flag `EXTENDED_FROM_BREAKOUT_REFERENCE` where the EOD close is already beyond the configured threshold, but must not compute an intraday entry.

### 5.4 No pullback and no candlestick pattern logic

Do not create pullback/retest states, pullback scores, support-bounce logic or bullish candle-pattern recognition. A prior resistance level may be shown as context; only a close-confirmed breakout can qualify under the primary strategy. Gap-fill and mean-reversion must be evaluated only by their own experimental strategy plugins, never by relaxing these primary breakout conditions.

---

# 6. Market regime and market score — 10 points

Phase 2 provides market regime and breadth evidence; Phase 3 maps it to points. Use only the ten configured indices and breadth across their deduplicated constituent union. Do not call it all-NSE market breadth.

## 6.1 Component weights

| Component | Points | Initial mapping |
|---|---:|---|
| Nifty 50 trend state | 4 | `STRONG_UPTREND` = 4; `BROAD_RECOVERY` = 3; `SIDEWAYS_MIXED` = 2; `WEAK_MARKET` = 0; unresolved = unknown |
| Selected-universe breadth | 4 | >=60% above rising 20 EMA and advances/declines ratio >=1.5 = 4; >=50% and ratio >=1.0 = 3; mixed but not weak = 1; <40% above 20 EMA or ratio <0.67 = 0 |
| Cross-index confirmation | 2 | >=6 of 10 indices above rising 20 EMA = 2; 4–5 = 1; <=3 = 0 |

Breadth denominators must include only securities with valid data for the relevant feature and show `valid_count / expected_count`. If coverage is below configured minimum (default 90%), the component is `UNKNOWN`, not 0.

## 6.2 Market hard suppression

A `RISK_OFF`/`WEAK_MARKET` state does not necessarily prevent the engine from ranking or watching individual stocks; it suppresses promotion to an entry-ready path. For Phase 3, classify otherwise-strong securities as `WATCHLIST` or `PROVISIONAL_CANDIDATE_MARKET_SUPPRESSED`, with a visible market reason. The default configuration must not promote new `TRADE_CANDIDATE` in `WEAK_MARKET`/`RISK_OFF`.

No India VIX, ATR, volatility or external unselected index input may alter the market score.

---

# 7. Sector / peer strength — 15 points

## 7.1 Benchmark resolution

Use the Phase 2 point-in-time primary benchmark resolution:

1. Official selected sector index that fits the security's industry classification;
2. synthetic in-universe industry peer basket with at least 3 valid peers;
3. parent selected broad index only as a labelled proxy;
4. no reliable comparator => unknown.

Never label Nifty 50, Nifty Next 50, Midcap 150 or Smallcap 250 as a sector index. Never use a parent proxy as though it validates sector outperformance.

## 7.2 Subscores

| Component | Points | Initial mapping |
|---|---:|---|
| Primary benchmark 5D excess return vs Nifty 50 | 7 | Top quartile of valid selected benchmarks = 7; second quartile = 5; positive below median = 3; <=0 = 0 |
| Primary benchmark trend | 4 | Benchmark close > rising 20 EMA and > 50 EMA = 4; only one condition = 2; neither = 0 |
| Peer participation | 4 | >60% of valid peers above rising 20 EMA = 4; 50–60% = 2; <50% = 0 |

For a parent-index proxy, cap the category at 8/15, set `SECTOR_PROXY_USED`, and do not pass `SETUP-003` on the strength of a proxy alone. The stock can remain in the watchlist. A valid synthetic peer basket or official sector index is required for strict sector validation.

Store benchmark type, ID, source, peer count, all returns, percentile population and proxy explanation.

---

# 8. Individual stock relative strength — 15 points

| Component | Points | Initial mapping |
|---|---:|---|
| 5D excess return vs Nifty 50 | 7 | Top quartile of full valid selected universe = 7; second quartile = 5; positive but below median = 3; <=0 = 0 |
| 5D excess return vs primary sector/peer benchmark | 5 | Positive and top half = 5; positive but lower half = 3; <=0 = 0 |
| 3D/10D momentum consistency | 3 | Both 3D and 10D excess returns vs Nifty positive = 3; only one positive = 1; neither positive = 0 |

Percentile rules:

- Compute percentiles on all valid securities in the full deduplicated configured universe for that session, not only the survivors of hard gates or the top candidates.
- Exclude invalid/missing data from the percentile population and store population size/coverage.
- Use a deterministic percentile method (document the exact method, e.g. pandas `rank(pct=True, method="average")`) and preserve it in model version.
- Same value, same tie handling across runs.
- Use percentage-point excess return: stock 5D return minus comparator 5D return.

The engine must store the stock return, benchmark return, excess return and percentile that explain every point award.

---

# 9. Trend and breakout setup — 25 points

| Component | Points | Initial mapping |
|---|---:|---|
| Breakout quality | 10 | Confirmed 50D/52W breakout = 10; confirmed 20D/range breakout = 8; pre-breakout = 0 in trade score; no breakout = 0 |
| Close acceptance beyond breakout level | 5 | Close beyond configured buffer and close-location-in-range >=0.70 = 5; confirmed close but location 0.50–<0.70 = 3; marginal penetration/close = 1; close below level = 0 |
| 20 EMA trend | 4 | Close > rising 20 EMA (5-session slope positive) = 4; close > flat 20 EMA = 2; otherwise 0 |
| 50 EMA trend | 3 | Close > rising 50 EMA = 3; close > flat 50 EMA = 1; otherwise 0 |
| Higher-high / higher-low structure | 3 | Both positive = 3; exactly one positive = 1; neither positive = 0 |

Notes:

- Do not reward multiple overlapping breakout references as multiple trades. One security/session gets one breakout-quality award, using the strongest valid breakout type; preserve all other qualifying references for insight.
- A 52-week breakout requires the complete prior 252-session reference and valid corporate-action adjustment basis.
- Price close-location is a numerical ratio from the Phase 2 OHLC range feature, not a candlestick-pattern label.
- A pre-breakout watchlist score is displayed separately if useful, but must never be conflated with the trade-candidate score.
- No MA crossover strategy. EMA relationships are trend context only.

---

# 10. Volume and delivery — 15 points

| Component | Points | Initial mapping |
|---|---:|---|
| Breakout relative volume | 8 | >=2.0x prior 20-session mean = 8; >=1.5x and <2.0x = 6; >=1.2x and <1.5x = 3; <1.2x = 0 |
| Delivery vs own prior-20-session median | 5 | >=1.20x baseline with positive price return = 5; >=1.00x and <1.20x with positive price = 3; <1.00x or non-positive price = 0 |
| OBV trend confirmation | 2 | Rising OBV over configured 5-session comparison = 2; flat = 1; falling = 0 |

Rules:

- Volume baseline excludes the current session.
- Delivery baseline excludes the current session.
- Delivery % is not proof of institutional buying or accumulation.
- If delivery is genuinely `NOT_APPLICABLE` by instrument/security type, redistribute those 5 points proportionally inside this same category to the other applicable components and show the redistribution. For ordinary NSE cash-equity stocks, delivery should normally be applicable.
- If delivery source data is missing/stale for an applicable stock, do not redistribute. Mark unknown and block strict candidate promotion.
- If an indicator is unknown due to source failure, do not convert unknown to 0 or N/A.

---

# 11. Liquidity and risk-screening proxy — 10 points

Phase 3 only performs screening-level risk feasibility. Phase 5 calculates final live entry, stop, target and position size. No ATR is used.

| Component | Points | Initial mapping |
|---|---:|---|
| 20D median traded value | 4 | >=₹20 crore = 4; >=₹10 crore and <₹20 crore = 3; >=₹5 crore and <₹10 crore = 2; <₹5 crore fails hard gate |
| Spread/execution quality | 2 | <=0.10% = 2; >0.10% and <=0.20% = 1; >0.20% = 0 and apply configured hard reject/block; unavailable = unknown |
| Structural stop-distance feasibility | 2 | Preliminary structure-based invalidation distance falls inside configured range = 2; borderline = 1; outside range = no trade candidate |
| Reward to next overhead reference | 2 | Preliminary upside room / structural risk >=2.0R = 2; >=1.5R and <2.0R = 1; <1.5R = no trade candidate |

### 11.1 Preliminary structural risk geometry

This is a feasibility estimate only, not the final stop-loss plan. Use Phase 2 structure and breakout references. Candidate invalidation anchor may be the relevant breakout-level failure threshold or the nearest confirmed pre-breakout range boundary that makes the breakout thesis invalid. Record exact level, date, method and price basis.

Calculate:

`preliminary_risk_per_share = reference_entry_price - structural_invalidation_price`

`preliminary_reward_per_share = next_overhead_reference_price - reference_entry_price`

`preliminary_R = preliminary_reward_per_share / preliminary_risk_per_share`

For screening, `reference_entry_price` is the confirmed daily breakout reference plus the configured breakout buffer or the daily breakout close, as specified in configuration; pick one deterministic method and version it. Do not choose whichever produces the more attractive R. If no valid overhead reference exists, upside room is unknown; do not award the 2 points or promote to candidate.

Do not turn support/resistance into standalone strategies. Do not use ATR, a volatility multiplier or arbitrary percentage-only stop placement. Phase 5 may reject a candidate after exact 15-minute/1-hour entry data and stop rules are evaluated.

Initial structural distance bounds in config: minimum 0.35%, maximum 2.50% from reference entry. These are tunable heuristic values, not guaranteed optimal thresholds. A structural stop beyond the configured maximum is not moved closer artificially; it makes the candidate unsuitable under current risk settings.

---

# 12. Catalyst and positioning — 10 points; Phase 4 integration boundary

This category is part of the agreed 100-point model, but its evidence is supplied by Phase 4. Phase 3 must implement the scoring interface and persist its unresolved state without fabricating values.

| Component | Points | Evidence requirement |
|---|---:|---|
| Verified positive/negative catalyst | 4 | Official/credible company or exchange disclosure with type, published time, effective date, source and interpretation status |
| Event-calendar safety | 2 | Results, board meeting, corporate action and other material scheduled event within configured holding window |
| F&O positioning (only applicable securities) | 2 | Futures price, OI change, basis and option-chain context where available; clearly label conventional interpretation, not certainty |
| Bulk/block deal context | 2 | Verified exchange deal records with buyer/seller, quantity, price and date; avoid claiming intent without evidence |

Phase 3 behaviour before Phase 4 exists:

- return `PENDING_PHASE_4` for each unresolved subcomponent;
- store `available_points=0`, `unknown_points=10` for this category, unless a valid data field has already been provided by an implemented Phase 1 source;
- calculate and expose `provisional_points_earned` from the 90 technical/market/liquidity points only;
- expose `provisional_points_available=90` and `score_coverage_pct` separately;
- do not calculate a fake `score_out_of_100` by assigning zeros to unknown catalyst/positioning inputs;
- do not scale 90 points to 100;
- do not assign final score bands (85–100, 75–84, etc.) until Phase 4 supplies or marks all four subcomponents `AVAILABLE`, `NOT_APPLICABLE` with justified redistribution, or explicitly reviewed neutral;
- classify a technically qualified result as `PROVISIONAL_CANDIDATE`, not `TRADE_CANDIDATE`;
- do not produce an entry plan.

When Phase 4 is integrated, recompute the final score deterministically from all 100 points and rerun final candidate classification. Keep the original Phase 3 provisional score and its model version for audit.

### 12.1 Catalyst interpretation safeguards

- Positive headline alone does not earn points: evaluate materiality, source, effective date, and whether the price already reacted.
- A negative material event can `BLOCK` a new candidate even if the score is high.
- A missing news feed is `SOURCE_MISSING`, not "no news".
- An official no-event/no-scheduled-results confirmation can be represented as `AVAILABLE_NEUTRAL` only when the source actually supports that statement.
- Market-wide FII derivatives statistics are context, not proof of stock-specific FII buying.
- F&O OI quadrants are conventional interpretations, not guaranteed participant intent.

---

# 13. Scoring engine: arithmetic, comparability and rank

## 13.1 Fixed category weights

| Category | Weight |
|---|---:|
| Overall market condition | 10 |
| Sector / peer strength | 15 |
| Individual stock relative strength | 15 |
| Trend and breakout setup | 25 |
| Volume and delivery | 15 |
| Liquidity and risk | 10 |
| Catalyst and positioning | 10 |
| **Total** | **100** |

Every category's subweights must sum exactly to the category weight. YAML is the source of truth; do not hardcode a second set in frontend components.

## 13.2 Score fields

Persist separate fields:

- `fixed_weight_points_earned`: sum of actual points earned from known values;
- `fixed_weight_points_available`: maximum points currently evaluable, after justified N/A redistributions;
- `unknown_points`: points blocked by missing/unavailable required evidence;
- `score_coverage_pct = fixed_weight_points_available / 100 * 100`;
- `provisional_score_points`: fixed-weight earned points before Phase 4 category is resolved;
- `provisional_score_available_points`: 90 in normal pre-Phase-4 mode, less any other unknown category points;
- `final_score_out_of_100`: populated only when all 100 points are resolved or valid N/A redistributions are justified;
- `score_status`: `PROVISIONAL_PHASE_3`, `FINAL_PHASE_4_CLEARED`, `INCOMPLETE`, `INVALID`;
- `score_model_version` and config hash.

Do not convert unknown into zero. Do not use `earned / available * 100` as the official fixed-weight score. If a diagnostic normalized ratio is useful, label it explicitly and never rank or display it as the agreed score.

## 13.3 Score bands (only for complete 100-point scores)

| Final score | Label | Interpretation |
|---:|---|---|
| 85–100 | `STRONG_CANDIDATE` | Detailed review; still requires Phase 5 entry confirmation |
| 75–84 | `GOOD_CANDIDATE` | Candidate/watchlist depending on strict gates |
| 60–74 | `WATCHLIST_SCORE` | Monitor; no entry |
| <60 | `LOW_PRIORITY` | Ignore for now, but retain record |

A `BLOCKED`, `REJECTED` or `DATA_INCOMPLETE` record cannot become trade-ready because its score crosses a band.

## 13.4 Provisional Phase 3 ranking

Before Phase 4 is connected, rank only within comparable provisional cohorts:

- same session;
- same score model/config version;
- same 90-point available category profile;
- all essential technical filters known;
- same required data coverage profile.

Order by provisional fixed points descending. If two records have different available-point profiles, do not directly compare their numeric points as though they were on the same denominator. Place them in separate comparison cohorts or mark rank as `NOT_COMPARABLE`.

Do not scale a 90-point subtotal to 100. Display `provisional 71 / 90`, not `78.9 / 100`.

## 13.5 Final ranking tie-breakers

For equal final scores, use this deterministic sequence:

1. better 5D excess return vs Nifty 50;
2. better 5D excess return vs primary sector/peer benchmark;
3. stronger breakout relative volume;
4. higher delivery ratio vs own 20-session median;
5. higher 20D median traded value;
6. canonical security ID ascending as final stable tie-breaker.

Persist the tie-break values used. Never rely on database row order.

## 13.6 Percentile population and survivorship

Percentile scores must use the full valid point-in-time selected universe, not only stocks that passed filters. Rejected stocks remain in the percentile population if the input values are valid. This avoids inflating the scores of survivors by changing the population after filtering.

For historical backtests/replays, use historical index constituents and historical classifications as effective on that past date. Never use today's constituents to compute a past universe. Avoid survivorship bias.

---

# 14. Candidate and watchlist classification rules

## 14.1 `PROVISIONAL_CANDIDATE`

Before Phase 4 is integrated, assign this only when all are true:

- all hard eligibility gates pass;
- all essential data is complete/fresh/final;
- `SETUP-001` through `SETUP-010` pass;
- benchmark is an official sector index or valid synthetic peer basket, not a parent proxy;
- confirmed daily breakout exists;
- technical subscore meets configured Phase 3 threshold (default provisional threshold 60 fixed points out of the 90 available, explicitly labelled as a discovery threshold, not final 75/100 score);
- no Phase 3 market risk suppression applies;
- the preliminary risk geometry is valid and provides at least 1.5R potential;
- Phase 4 catalyst/positioning remains pending, so outcome is provisional only.

This 60/90 discovery threshold is a temporary screening threshold and must be independently configurable. It is not the final score band and must not be represented as equivalent to 75/100.

## 14.2 `TRADE_CANDIDATE`

Only after Phase 4 integration. Requires:

- all hard eligibility gates pass;
- complete, comparable final 100-point score >=75;
- all strict bullish setup filters pass;
- official sector/synthetic peer strength validated;
- catalyst and event clearance resolved, no blocking negative catalyst;
- no market-risk suppression;
- preliminary structural reward/risk >=1.5R;
- no active failed-breakout condition.

Phase 5 still must generate and validate actual entry conditions. `TRADE_CANDIDATE` is not a buy order.

## 14.3 `PRE_BREAKOUT_WATCHLIST`

Use when:

- hard eligibility passes;
- data is complete enough for the stated insights;
- 5D return and relative strength vs Nifty are positive;
- close is above rising 20 EMA and structure is positive;
- price is within 0–2.0% below valid prior resistance;
- breakout has not yet closed/confirmed.

No entry price, stop-loss, target or order suggestion is created in Phase 3.

## 14.4 `WATCHLIST`

Use for an eligible, valid-data stock with partial positive evidence but insufficient strict candidate conditions. It must contain the exact unmet conditions and measured values.

## 14.5 `REJECTED`

Use when valid data proves an important strategy filter fails, for example:

- 5D return <= 0;
- stock underperforms Nifty 50 over 5D;
- valid sector/peer benchmark underperforms Nifty;
- close <=20 EMA or 20 EMA is not rising;
- breakout volume <1.5x;
- higher-high/higher-low structure is not positive;
- active failed breakout;
- no valid breakout and stock is not near one;
- preliminary reward/risk <1.5R;
- score below configured discovery floor.

Do not reject due to unavailable data; use `DATA_INCOMPLETE`.

## 14.6 `BLOCKED`

Use only for a hard market/trading restriction or risk prohibition. Include exact restriction, source, effective date, expiry/next-check date if known, and operational consequence.

## 14.7 `DATA_INCOMPLETE`

Use when essential data cannot be trusted. Include every missing/stale/invalid feature and whether the problem is source-level, stock-level or session-level. The stock must not receive a candidate ranking.

---

# 15. Explainability and rejection-reason system

This is a mandatory product requirement. Every stock in the scan ledger must have a readable explanation. A bare status like `REJECTED` is not enough.

## 15.1 Reason object contract

Each reason must contain:

```json
{
  "reason_code": "SETUP_RS_NIFTY_FAIL",
  "severity": "FAIL",
  "category": "RELATIVE_STRENGTH",
  "title": "Underperformed Nifty 50 over five sessions",
  "message": "The stock returned -1.20% over five sessions while Nifty 50 returned +0.80%, giving -2.00 percentage points of excess return.",
  "observed_value": -2.0,
  "observed_unit": "percentage_points",
  "threshold_operator": ">",
  "threshold_value": 0,
  "source_feature": "rs_excess_5d_nifty",
  "source_snapshot_id": "feature-snapshot-id",
  "as_of_session": "YYYY-MM-DD",
  "blocking": true,
  "primary": true,
  "method_version": "3.0.0"
}
```

Messages must be deterministic and derived from stored values. Do not use an LLM to invent a rejection explanation. UI wording can be templated; numerical facts must remain machine-readable.

## 15.2 Required reason-code families

At minimum implement the following stable codes (additional codes are welcome when documented):

**Universe/security**

- `UNIVERSE_NOT_MEMBER`
- `SECURITY_TYPE_NOT_ALLOWED`
- `SECURITY_SERIES_NOT_ALLOWED`
- `SECURITY_SUSPENDED`
- `SECURITY_DELISTED`

**Liquidity/execution**

- `LIQUIDITY_MEDIAN_TURNOVER_BELOW_MIN`
- `SPREAD_ABOVE_MAX`
- `QUOTE_STALE_OR_INVALID`
- `REPEATED_CIRCUIT_RISK`
- `EXIT_FEASIBILITY_UNACCEPTABLE`

**Exchange restriction/event**

- `RESTRICTION_ASM_WARNING`
- `RESTRICTION_GSM_BLOCK`
- `RESTRICTION_TRADE_TO_TRADE`
- `RESTRICTION_PERIODIC_CALL_AUCTION`
- `RESTRICTION_PRICE_BAND_RISK`
- `RESTRICTION_SUSPENSION`
- `EVENT_RESULTS_BLACKOUT`
- `EVENT_CLEARANCE_PENDING`
- `FNO_BAN_DERIVATIVES_ONLY`

**Data quality**

- `DATA_CANDLE_MISSING`
- `DATA_CANDLE_STALE`
- `DATA_CANDLE_NOT_FINAL`
- `DATA_INDEX_MISSING`
- `DATA_DELIVERY_MISSING`
- `DATA_DELIVERY_STALE`
- `DATA_INSUFFICIENT_HISTORY`
- `DATA_CORPORATE_ACTION_UNVERIFIED`
- `DATA_BENCHMARK_UNRESOLVED`
- `DATA_FEATURE_VERSION_MISMATCH`
- `DATA_COVERAGE_BELOW_MINIMUM`

**Market/sector**

- `MARKET_RISK_OFF_SUPPRESSION`
- `MARKET_BREADTH_WEAK`
- `SECTOR_UNDERPERFORMING_NIFTY`
- `SECTOR_PROXY_USED`
- `SECTOR_PEER_COUNT_INSUFFICIENT`

**Setup filters**

- `SETUP_5D_RETURN_NONPOSITIVE`
- `SETUP_RS_NIFTY_FAIL`
- `SETUP_RS_SECTOR_FAIL`
- `SETUP_CLOSE_BELOW_EMA20`
- `SETUP_EMA20_NOT_RISING`
- `SETUP_BREAKOUT_NOT_CONFIRMED`
- `SETUP_BREAKOUT_VOLUME_BELOW_MIN`
- `SETUP_DELIVERY_BELOW_BASELINE`
- `SETUP_DELIVERY_CONFIRMATION_MISSING`
- `SETUP_HH_HL_NOT_POSITIVE`
- `SETUP_FAILED_BREAKOUT_ACTIVE`
- `SETUP_TOO_FAR_FROM_BREAKOUT`

**Score/risk proxy**

- `SCORE_BELOW_DISCOVERY_THRESHOLD`
- `SCORE_INPUTS_PENDING_PHASE4`
- `RISK_PRELIMINARY_STOP_DISTANCE_OUTSIDE_LIMIT`
- `RISK_PRELIMINARY_REWARD_RISK_BELOW_MIN`
- `RISK_OVERHEAD_REFERENCE_UNAVAILABLE`
- `RANK_NOT_COMPARABLE`

## 15.3 Explain good stocks too

For selected and watchlisted stocks, show both why they ranked highly and what still prevents promotion. Use `PASS` and `INFO` reasons as well as `FAIL` and `BLOCK` reasons.

Example:

- Pass: `5D excess return +3.4 percentage points vs Nifty 50`.
- Pass: `Breakout closed 0.65% above 20-session high on 1.82x prior volume`.
- Pass: `Delivery 1.24x own prior-20-session median`.
- Warning: `Primary benchmark is synthetic peer basket, 7 peers`.
- Pending: `Catalyst/F&O clearance awaits Phase 4`.

## 15.4 Rejection summary

Every `REJECTED`/`BLOCKED`/`DATA_INCOMPLETE` stock must display:

- primary reason in plain language;
- all secondary reason codes;
- exact observed data and threshold;
- source and as-of session;
- whether the failure is likely temporary (e.g. stale data) or a strategy failure (e.g. underperformance);
- what would need to change before it can be reconsidered, without promising that it will become a candidate.

---

# 16. Daily full-universe screening workflow

## 16.1 Job sequence

1. Resolve latest finalized exchange session.
2. Resolve the exact current ten-index membership snapshot and deduplicated union.
3. Confirm Phase 1 ingestion run complete for the session.
4. Confirm Phase 2 feature run complete and matching feature/config versions.
5. Freeze immutable input snapshot IDs for the screening run.
6. Validate all per-stock inputs.
7. Build full-universe percentile populations from valid features.
8. Evaluate market and benchmark scores once per session/benchmark, then attach results to stocks.
9. Evaluate per-stock hard gates.
10. Evaluate all setup filters for every stock that can be evaluated; do not stop gathering evidence after first failure.
11. Calculate score ledgers for eligible stocks and diagnostic score evidence for rejected stocks where possible.
12. Classify outcome, reason list and comparability cohort.
13. Rank provisional cohorts.
14. Persist scan rows and aggregate run metrics transactionally/in idempotent batches.
15. Publish run as `COMPLETED` only after all expected securities have a final row or an explicit terminal data/status row.
16. Expose API/dashboard updates only after commit; never show a partially committed run as final.

## 16.2 Completeness invariant

For the scan session:

`expected_security_count = count(distinct current security_id in ten-index union)`

`terminal_result_count = count(distinct security_id with persisted terminal scan row)`

The run can be `COMPLETED` only if `terminal_result_count == expected_security_count` and every row carries a terminal status. A stock with failed provider data still gets `DATA_INCOMPLETE`; it must not disappear from the denominator.

If the worker crashes after partial completion, resume the same run ID or create a clearly linked replay run. Do not duplicate records or reset successful rows without reason.

## 16.3 Idempotency

Recommended unique key:

`(scan_session, security_id, screening_model_version, screening_config_hash, input_snapshot_bundle_id)`

If a Phase 1/2 source correction changes inputs, create a replay/revision with explicit `supersedes_run_id` and preserve the original. Never overwrite an auditable prior decision silently.

## 16.4 Operational failure handling

- Per-security errors must not crash the entire universe run.
- Per-benchmark errors must mark dependent stocks incomplete, not delete their rows.
- Use bounded retry with exponential backoff and jitter only for transient errors.
- Do not retry deterministic validation errors.
- Persist failure reason and stage.
- Worker restart must resume from committed batches.
- Do not hold a database transaction open while fetching external data.
- Use bounded concurrency and respect provider limits.
- If expected coverage drops below threshold at universe level, mark the run `PARTIAL/FAILED`, never `COMPLETED`.
- Send a clear operational alert for a missed scan deadline or failed Phase 1/2 prerequisite.

## 16.5 Scan schedule

Run EOD screening only after the configured EOD data finality checks confirm finalized stock/index/delivery inputs. The scheduler must use the NSE exchange calendar, not a weekday cron assumption. Run can be retried by an authorized operator using immutable inputs. Phase 3 does not generate live intraday trade entries; Phase 5 owns next-session intraday confirmation.

---

# 17. Persistence model

Adapt these logical entities to existing SQLAlchemy/PostgreSQL conventions. Do not duplicate Phase 1/2 tables.

## 17.1 `screening_model_registry`

Fields:

- `id` primary key;
- `model_version` (semantic version);
- `config_hash`;
- `config_json` or immutable config artifact reference;
- `effective_from_session`;
- `created_at`;
- `created_by`;
- `change_summary`;
- `is_active`.

## 17.2 `screening_runs`

Fields:

- `id` UUID;
- `scan_session`;
- `status` (`PENDING`, `RUNNING`, `PARTIAL`, `COMPLETED`, `FAILED`, `CANCELLED`);
- `expected_security_count`;
- `terminal_result_count`;
- `eligible_count`;
- `candidate_count`;
- `watchlist_count`;
- `rejected_count`;
- `blocked_count`;
- `data_incomplete_count`;
- `input_snapshot_bundle_id`;
- `phase1_run_id`;
- `phase2_run_id`;
- `model_version`;
- `config_hash`;
- `started_at`, `completed_at`;
- `supersedes_run_id` nullable;
- `error_summary` nullable.

## 17.3 `stock_screening_results`

Unique key per run/security.

Fields:

- `id` UUID;
- `screening_run_id` FK;
- `security_id` FK to canonical security;
- `scan_session`;
- `outcome_status`;
- `primary_reason_code` nullable;
- `fixed_weight_points_earned` numeric;
- `fixed_weight_points_available` numeric;
- `unknown_points` numeric;
- `score_coverage_pct` numeric;
- `provisional_score_points` numeric nullable;
- `provisional_score_available_points` numeric nullable;
- `final_score_out_of_100` numeric nullable;
- `score_status`;
- `score_band` nullable;
- `rank` nullable;
- `rank_cohort_id` nullable;
- `rank_comparability_status`;
- `hard_gate_summary_json`;
- `setup_filter_summary_json`;
- `benchmark_resolution_json`;
- `evidence_summary_json`;
- `feature_snapshot_id`;
- `phase1_snapshot_bundle_id`;
- `model_version`;
- `config_hash`;
- `calculated_at`.

## 17.4 `stock_screening_score_components`

One row per result/category/subcomponent.

Fields:

- `screening_result_id` FK;
- `category_code`;
- `component_code`;
- `max_points`;
- `awarded_points` nullable;
- `available_points`;
- `unknown_points`;
- `input_value_json`;
- `threshold_json`;
- `feature_snapshot_id`;
- `component_status` (`AVAILABLE`, `UNKNOWN`, `NOT_APPLICABLE`, `PENDING_PHASE_4`);
- `explanation_template_code`;
- `method_version`.

## 17.5 `stock_screening_reasons`

Fields:

- `id`;
- `screening_result_id` FK;
- `reason_code`;
- `severity` (`PASS`, `INFO`, `WARN`, `FAIL`, `BLOCK`, `UNKNOWN`);
- `category`;
- `title`;
- `message`;
- `observed_value_json`;
- `threshold_json`;
- `source_feature`;
- `source_snapshot_id`;
- `blocking`;
- `is_primary`;
- `created_at`.

Unique constraint should prevent duplicate identical reason rows for the same result/code/source evidence.

## 17.6 `screening_rank_snapshots`

Fields:

- `screening_run_id`;
- `rank_cohort_id`;
- `security_id`;
- `rank`;
- `rank_score_points`;
- `rank_available_points`;
- `rank_method`;
- tie-break evidence JSON.

## 17.7 Indexes and constraints

At minimum:

- unique `(screening_run_id, security_id)`;
- index `(scan_session, outcome_status)`;
- index `(screening_run_id, rank)`;
- index `(security_id, scan_session DESC)`;
- index `(reason_code, severity)`;
- FK integrity to Phase 1/2 snapshot records;
- numeric score checks preventing category points above maximum;
- run invariant validation before `COMPLETED`.

Use `NUMERIC`/Decimal for scores and percentage thresholds where exact boundaries matter. Do not use binary floating point for final score sums or currency quantities.

---

# 18. Service and API contract

Follow the existing FastAPI router/service conventions. All endpoints below are read-only except authorized run creation/replay operations. Never expose credential-bearing provider data.

## 18.1 Screening run APIs

- `GET /api/screening/runs/latest`
- `GET /api/screening/runs`
- `GET /api/screening/runs/{run_id}`
- `GET /api/screening/runs/{run_id}/coverage`
- `POST /api/screening/runs/{session_date}/replay` (admin-protected; records a new revision and reason)

## 18.2 Ranked list and scan ledger

- `GET /api/screening/runs/{run_id}/ranked?status=PROVISIONAL_CANDIDATE&limit=50&offset=0`
- `GET /api/screening/runs/{run_id}/results?status=REJECTED&reason_code=SETUP_RS_NIFTY_FAIL`
- `GET /api/screening/runs/{run_id}/results/{security_id}`
- `GET /api/screening/results/{security_id}/history?from=YYYY-MM-DD&to=YYYY-MM-DD`
- `GET /api/screening/reasons/catalog`

No API may return only top candidates without a way to inspect the full universe, including rejected and incomplete results.

## 18.3 Market and benchmark score APIs

- `GET /api/screening/runs/{run_id}/market-score`
- `GET /api/screening/runs/{run_id}/benchmarks`
- `GET /api/screening/runs/{run_id}/coverage-by-index`

## 18.4 Response envelope

Every result response contains:

- `run_id`;
- `scan_session`;
- `security` with canonical ID, symbol, exchange and series;
- `index_memberships` array;
- `outcome_status`;
- `primary_reason`;
- `all_reasons`;
- `score` with earned, available, unknown, coverage, provisional/final status and category breakdown;
- `rank` and cohort/comparability state;
- `benchmark` with type, ID, peer count and proxy flag;
- key filter outcomes;
- data source snapshot IDs and feature-set version;
- calculated timestamp.

Do not omit an unknown field: return explicit `null` plus `status` and `reason`.

## 18.5 Pagination and filters

Use server-side pagination, indexed filters and bounded limits. Never fetch the entire historical scan ledger into the browser. Sorting must be stable and deterministic. Filters should include status, score band, index membership, sector/benchmark, reason code and 5D relative-strength sign.

---

# 19. UI / insight requirements for Phase 3

Phase 3 may add/extend the existing Strategy Workspace, but do not disturb existing Market Charts/Live Chart components.

## 19.1 Daily scan dashboard

Show:

- scan session and run status;
- expected universe size and terminal processed count;
- coverage by each of ten indices;
- unique stock count and overlap/deduplication count;
- provisional candidates, pre-breakout watchlist, watchlist, rejected, blocked and data-incomplete totals;
- market regime and market score evidence;
- strongest official sector indices/synthetic peer baskets;
- data quality/provider warnings;
- last successful Phase 1/2 run IDs.

Do not show a green "complete" state if any stock is missing a terminal result.

## 19.2 Ranked candidates table

Columns:

- rank (or `NOT_COMPARABLE`);
- symbol and all index memberships;
- outcome;
- provisional/final score with denominator;
- score coverage;
- 1D/3D/5D return;
- 5D excess vs Nifty;
- primary benchmark and type;
- close vs EMA20/50;
- EMA20 slope;
- breakout type and distance from reference;
- breakout relative volume;
- delivery % and ratio vs baseline;
- preliminary R multiple/status;
- top positive reason;
- primary blocker/warning;
- Phase 4 clearance status.

## 19.3 All-stock scan ledger

The user must be able to search every security and see its outcome. Rejected securities must not disappear from view. Provide reason-code facets and export of the selected run, subject to app security.

## 19.4 Individual stock screening report

At minimum:

1. outcome and plain-language decision;
2. score breakdown and denominator;
3. every hard gate with pass/fail/unknown;
4. every bullish setup filter with observed value and threshold;
5. breakout references and confirmation state;
6. trend/relative-strength/volume/delivery evidence;
7. benchmark resolution and any proxy limitation;
8. preliminary structural risk/reward feasibility (clearly marked as not final);
9. why it ranked where it did;
10. why it was rejected/blocked/incomplete, if applicable;
11. source timestamps and feature/config versions.

No generated certainty language such as "will rise", "guaranteed breakout" or "institutional accumulation confirmed".

---

# 20. Configuration contract

Create `phase3_screening_config.yaml` as the single source of truth for thresholds, subweights, status thresholds, restriction policy, comparability, reason codes and feature requirements. Validate it at startup with Pydantic or the project's existing config validation pattern.

The supplied configuration file is part of this handoff. Do not hardcode the weights or thresholds in the React frontend.

All threshold changes must:

- update `config_hash`;
- increment model/config version as appropriate;
- be recorded in the run;
- be included in replay/backtest metadata;
- have a test for threshold boundary behaviour.

---

# 21. Logging, observability and failure handling

Structured logs should include `screening_run_id`, `security_id`, `scan_session`, `stage`, `reason_code`, `model_version` and `config_hash` where applicable.

Metrics:

- expected/processed/terminal securities;
- counts by status;
- counts by index membership (memberships may overlap; label this metric accordingly);
- Phase 1/2 dependency latency and status;
- feature missingness by input;
- scoring duration and per-stock duration;
- category score distributions;
- number of non-comparable records;
- worker retries/errors;
- run duration;
- rows persisted vs expected;
- replay count and superseded runs.

Alert when:

- current membership list is missing or stale;
- Phase 1/2 run is not complete;
- expected universe count changes unexpectedly;
- required feature coverage falls below threshold;
- fewer/more rows are persisted than expected;
- a benchmark/peer basket is unresolved;
- all or nearly all securities unexpectedly receive identical scores/statuses;
- a score category sums beyond its maximum;
- run fails or is not complete by configured deadline.

Per-stock calculation exceptions must be isolated. Never swallow exceptions silently; create a `DATA_INCOMPLETE` terminal row if the stock can be identified.

---

# 22. Testing and validation plan

All tests use deterministic fixtures and frozen session dates. No live provider call in unit tests.

## 22.1 Unit tests — hard gates

Test each `ELIG-*` boundary:

- exact ₹5 crore turnover passes the threshold if configured as `>=`;
- just below ₹5 crore fails;
- allowed/disallowed series;
- current/historical membership date correctness;
- stale/current/final/provisional source states;
- corporate-action adjustment resolved/unresolved;
- every restriction severity mapping;
- F&O ban alone does not block a cash equity purchase;
- stale spread is unknown, never treated as a valid 0% spread.

## 22.2 Unit tests — setup filters

For each `SETUP-*`:

- positive, zero and negative 5D return;
- positive, zero and negative excess return vs Nifty;
- sector index/synthetic peer/proxy comparator;
- close above/equal/below EMA20;
- EMA20 slope positive/zero/negative at five-session boundary;
- breakout close at exact tick/buffer boundary;
- volume at 1.49x, 1.50x and 1.99x/2.00x boundaries;
- delivery at 0.99x, 1.00x, 1.19x and 1.20x baseline boundaries;
- structure with both/neither/one of HH/HL positive;
- near breakout 0–2%, exactly 2%, >2%;
- failed breakout is rejection/invalidation only, never a short signal.

## 22.3 Unit tests — score arithmetic

- all subweights sum to category weights;
- all category weights sum to exactly 100;
- maximum score never exceeds 100;
- no negative score;
- exact threshold boundary and Decimal rounding behaviour;
- score explanation matches awarded points;
- N/A redistribution only within same category;
- unknown data never receives points and never causes an N/A redistribution;
- Phase 3 provisional score is displayed as x/90, not normalized to /100;
- no final score band until all 100 points resolved;
- a blocked/rejected/incomplete stock cannot be trade-ready regardless of score;
- ties use specified deterministic tie-breakers.

## 22.4 Ranking and universe tests

- ten configured index membership lists imported from fixed snapshots;
- overlapping constituent appears once in run ledger;
- all memberships remain attached;
- percentile population includes valid rejected stocks and excludes invalid rows;
- historical membership replay uses point-in-time constituents;
- two identical runs with same inputs/model/config yield identical outcomes/scores/ranks/reasons;
- changed feature snapshot creates a new replay/revision without overwriting old run;
- non-comparable score profiles are separated and marked.

## 22.5 Full-run integration tests

Fixture should include at least:

1. high-quality confirmed breakout;
2. near-breakout watchlist;
3. negative 5D return;
4. positive return but underperforming Nifty;
5. sector underperformance;
6. close below EMA20;
7. 20 EMA not rising;
8. breakout volume insufficient;
9. delivery below own baseline;
10. missing delivery feed;
11. missing/stale index data;
12. parent-index proxy only;
13. synthetic peer basket with fewer than 3 peers;
14. active failed breakout;
15. suspended security;
16. trade-to-trade security;
17. F&O-ban stock with otherwise valid cash eligibility;
18. scheduled result blackout;
19. insufficient 252-session history for 52-week breakout;
20. provider/worker failure mid-run.

Assert every expected security receives one terminal scan result, with all proper reasons and no false candidate promotion.

## 22.6 Regression/performance tests

- Run the full existing test suite.
- Preserve existing Track B Market Charts, Live Chart, Strategy Workspace, demo fixtures, broker-data read-only behaviour and paper-trading/backtesting code.
- Benchmark a full-universe run using the actual deduplicated membership count from a frozen constituent fixture.
- Use bounded batch processing; do not load all raw candles into browser memory.
- Measure DB query count and prevent N+1 queries.
- Replay the same input twice and prove idempotency.
- Kill a worker mid-batch, restart it and prove recovery.
- Verify a failed one-stock record does not terminate the whole run.

---

# 23. Acceptance checklist — do not mark Phase 3 complete without this

### Functional

- [ ] All unique current constituents of ten configured indices receive one scan row per completed session.
- [ ] All index memberships are preserved for each result.
- [ ] Hard gates run before scoring.
- [ ] Every mandatory setup filter has a PASS/FAIL/UNKNOWN/NOT_APPLICABLE result.
- [ ] Fixed category weights sum to 100 and all subweights match.
- [ ] Full score ledger and evidence persist for each evaluable stock.
- [ ] Phase 3 pre-Phase-4 score is explicitly provisional and denominated out of 90; no fake /100 normalization.
- [ ] No final score band until the Phase 4 category resolves.
- [ ] Rejected/blocked/data-incomplete stocks remain visible with precise reasons.
- [ ] Near-breakout watchlist is not treated as a confirmed breakout.
- [ ] No pullback/mean-reversion/gap-fill/ATR/candlestick strategy logic exists.
- [ ] No India VIX or unselected index dependency exists.
- [ ] No broker order execution exists.

### Data integrity and reliability

- [ ] All decisions reference immutable Phase 1/2 snapshot IDs.
- [ ] Data missingness, staleness, finality and price basis are explicit.
- [ ] Percentiles use the full valid point-in-time configured universe.
- [ ] Historical replays use historical index membership.
- [ ] Run is completed only when every expected security has a terminal result.
- [ ] Replays are idempotent and preserve prior revisions.
- [ ] Per-security exceptions are isolated.

### Quality

- [ ] Unit tests cover all hard-gate and setup-filter boundaries.
- [ ] Score arithmetic and N/A/unknown policies are tested.
- [ ] Full-run integration fixture passes.
- [ ] Worker restart/replay tests pass.
- [ ] Existing regression suite passes.
- [ ] Performance benchmark is recorded.
- [ ] API and UI show the full ledger and individual explanations.
- [ ] Implementation report lists changed files, migrations, tests, coverage and unresolved blockers.

---

# 24. Required Phase 3 completion report from the agent

The final report must contain:

1. summary of implemented Phase 3 capabilities;
2. repository architecture changes and why they were needed;
3. every changed/added file;
4. database migrations and rollback plan;
5. exact index/security counts used by test fixture (do not invent live counts);
6. score model version and configuration hash;
7. subweight validation result showing 100 total points;
8. run coverage by index and outcome state;
9. examples of one provisional candidate, one watchlist and at least five distinct rejection/block/data-incomplete cases;
10. evidence showing rejected stocks remain persisted;
11. unit/integration/regression/performance test commands and actual results;
12. known source/data limitations;
13. unresolved Phase 4/5 interfaces;
14. explicit acceptance-checklist status.

Do not state "Phase 3 complete" if any mandatory acceptance criterion is unchecked. State `BLOCKED` or `PARTIAL` and explain the exact blocker.

---

# 25. Expected output at the end of Phase 3

At the end of this phase, the product should be able to answer these questions for every stock in the ten-index universe:

- Was it eligible to be screened?
- If not, why exactly?
- Is the market supportive for long candidates?
- Is its sector or valid peer group outperforming Nifty?
- Is the stock itself outperforming Nifty and its benchmark?
- Is it above a rising 20 EMA?
- Has it made a valid daily breakout?
- Was volume at least 1.5x its prior 20-session average?
- Is delivery above its own historical baseline?
- Is its higher-high/higher-low structure positive?
- What is its score, denominator, category breakdown and rank cohort?
- Why did it receive each point?
- Why was it rejected, blocked, placed on a watchlist or provisionally promoted?
- What data is missing, stale, proxy-based or awaiting Phase 4?

**Phase 3 output:** a complete, auditable, explainable daily screening ledger and provisional ranked shortlist. Detailed stock research/catalysts are Phase 4. Exact entry, stop-loss, target, sizing and paper execution are Phase 5.
