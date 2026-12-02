# Agent Start-Here Addendum — NSE Swing-Trading Engine

**Applies to:** `SWING_TRADING_ENGINE_BUILD_SPEC.md` and `strategy_config.yaml`  
**Prepared:** 30 November 2026  
**Purpose:** Resolve scope gaps, give the coding agent an executable kickoff instruction, and identify external prerequisites.  

> Read the main build specification and strategy configuration first. This addendum is authoritative wherever it explicitly clarifies or overrides an ambiguity in those files. Do not silently omit any user-requested technique.

---

## 1. Can implementation start?

**Yes. Start with Phase 0 immediately.** The agent does not need every data-provider credential or every advanced setup threshold before inspecting the repository and building the safe foundation.

The first deliverable must be a repository-impact report, not a rewrite. Inspect the current project and report:

1. Existing frontend/backend/database/job architecture.
2. Existing market-data adapters, instrument master, candles, index data and authentication handling.
3. Existing chart, Strategy Workspace, live monitor, backtest and paper-trading modules.
4. Existing tests, migrations, environment variables and deployment/container setup.
5. Exact files/modules to reuse, extend, add or leave untouched.
6. Any conflict between existing code and the main specification.
7. A phase-by-phase file-level implementation plan with test commands and rollback notes.

Do not start by replacing existing architecture. Integrate the engine as a separately versioned, feature-flagged module. Preserve existing chart and Strategy Workspace behavior.

## 2. Corrected method scope

### 2.1 Core v1 strategy and confirmation methods

These belong in the primary daily screening and trade-plan pipeline:

- Daily price breakout: 5–20 session range, 20-day high, 50-day high and 52-week high.
- Momentum: 1D/3D/5D/10D measurements; 3D and 5D emphasized.
- Relative strength versus Nifty 50 and the mapped sector/peer benchmark.
- Sector rotation and selected-universe market breadth.
- 9/20/50 EMA and 200 SMA trend context.
- Volume expansion and relative volume versus a comparable historical baseline.
- Delivery participation versus the stock's own history.
- VWAP reclaim/hold.
- 15-minute opening-range breakout (ORB) as next-session entry confirmation.
- Gap-up continuation as a conditional confirmation, subject to the no-chase rule.
- OBV and RSI divergence as supporting confirmation/warning features.
- Failed-breakout detection as a mandatory cancellation/rejection/invalidation rule.

Momentum, relative strength, volume, delivery and sector rotation are not independent reasons to buy. The core trade must still pass its approved breakout and risk gates.

### 2.2 Requested advanced techniques — include in the architecture

The user explicitly listed these as additional methods. Do not delete them from scope. Add typed feature interfaces, stored outputs, UI insight slots, configuration flags and test placeholders for:

- Anchored VWAP.
- Volume Profile (at minimum POC, value area high and value area low when reliable volume-at-price data exists).
- Fibonacci extensions as optional target/context references.
- Gap-fill setup analysis.
- Mean-reversion setup analysis.
- Relative volume.
- OBV divergence.
- RSI divergence.
- Failed-breakout detection.

Implementation policy:

- Anchored VWAP, Volume Profile and Fibonacci extensions may initially be displayed as **contextual insights**, not automatic entry signals.
- Gap-fill and mean-reversion must be separate, versioned, experimental strategy modules with independent setup definitions, scoring/evaluation, rejection reasons and backtest reports. Keep their trade generation feature flags OFF until their definitions are implemented, their long-only behavior is explicit, and walk-forward tests show acceptable net expectancy after costs.
- The core breakout strategy must not silently inherit mean-reversion or gap-fill conditions.
- The shared 100-point core score must identify which strategy family it applies to. Do not compare an experimental mean-reversion candidate with a breakout candidate using the same score until the scoring model has been independently validated.
- No pullback entry may be introduced under another name. A breakout retest must not become an entry trigger.

**Why experimental flags are necessary:** The user's strict primary filters (positive 5D return, positive relative strength, close above rising 20 EMA, strong sector/peer, HH/HL, delivery and confirmed breakout) can conflict with mean-reversion or gap-fill setups. Keep each method's conditions isolated and explain which filter set applies. Do not weaken primary breakout gates to make a separate strategy appear eligible.

### 2.3 Explicitly forbidden in v1

- Pullback trading and pullback/retest entries.
- ATR calculations, ATR-based analysis, ATR scoring, ATR position sizing or ATR stops.
- Volatility contraction or volatility-based setup/score generation.
- Candlestick-pattern recognition or candlestick-pattern-based trade decisions.
- Standalone support/resistance trades.
- Automatic live broker order placement, modification or cancellation.

Support/resistance reference levels remain mandatory stock insights and may be used to identify a prior-high breakout trigger or check whether the next target has enough room. They must not become a standalone strategy.

## 3. Mandatory market and stock reporting

### Market-level report, before stock selection

Every scan run must publish:

- Market regime using only the ten configured index series and breadth from their deduplicated constituent union.
- 1D/3D/5D/10D index returns and trends.
- Advance/decline counts and ratio for the selected universe, not all NSE.
- Percent of selected constituents above 20 EMA and 50 EMA.
- 20-session and 52-week highs/lows among selected constituents.
- Strength ranking of the selected indices and sector/peer groups.
- Whether index strength is broad-based or concentrated.
- A statement of which strategy behavior is permitted in the current regime.

Do not add India VIX: the user did not include it in the configured index universe and volatility analysis is excluded.

### Stock-level report, for every constituent

Every stock must receive a persisted report even when rejected, blocked, or data-incomplete. Where data is available, show:

- Index membership and primary benchmark mapping.
- Market and sector/peer context.
- 1D/3D/5D/10D/20D performance and relative strength.
- 9/20/50 EMA and 200 SMA values, trend direction and exact calculation date.
- 20/50/52-week breakout references, distance to the trigger and breakout status.
- Higher-high/higher-low measurements, without candlestick labels.
- Volume, relative volume, traded value, delivery percentage and stock-specific baseline.
- VWAP and opening-range status during an active session.
- Key support/resistance reference prices with calculation method/date and a disclaimer that they are not guaranteed levels.
- Anchored VWAP, Volume Profile and Fibonacci context when data supports them; label missing/not-calculated honestly.
- OBV/RSI divergence status and why the feature fired.
- Verified news, exchange announcements, results/board-meeting/corporate-action schedule, source links and event-risk interpretation.
- F&O applicability, futures OI/basis/option OI where available, F&O ban/MWPL status, bulk/block deal details and clearly labelled market-wide FII context.
- Score breakdown, data coverage, eligibility state and every rejection/block reason.
- Entry/stop/targets/quantity only when the relevant strategy has a valid, confirmed setup. Otherwise explicitly state why no plan exists.

Never fabricate a catalyst, institutional flow, delivery record, support/resistance level or F&O observation. Every material claim must have source, source time and confidence/status.

## 4. Ranking and trade eligibility policy

Use the main specification's fixed core weights:

- Market condition: 10.
- Sector/peer strength: 15.
- Stock relative strength: 15.
- Trend and breakout setup: 25.
- Volume and delivery: 15.
- Liquidity and risk: 10.
- Catalyst and positioning: 10.
- Total: 100.

The score is a ranking heuristic, not a win probability. The score never overrides hard eligibility, event blocks, missing essential data, a failed breakout, no-chase rules, an invalid stop or reward/risk below 1.5R.

Every constituent must have exactly one primary outcome per run: candidate, entry-ready, pre-breakout watchlist, watchlist, no setup, rejected, blocked or data-incomplete. It must also keep all applicable rule results, even when multiple rejection reasons apply.

A partial scan must never be labeled complete. Completion must reconcile expected unique constituents against processed, pending and failed/data-incomplete constituents.

## 5. Entry and risk rules to preserve

For core breakout candidates:

1. After EOD data finalizes, establish the daily breakout level using only data from completed sessions before the breakout date.
2. A pre-breakout stock may enter the pre-breakout watchlist but receives no trade entry plan.
3. After the daily breakout is confirmed, observe the next session's first 15 minutes (09:15–09:30 IST).
4. Require a subsequent 15-minute close above the ORB high and daily breakout trigger, with price above session VWAP and same-time-of-day relative-volume confirmation.
5. Enforce entry cutoff and no-chase limits. Do not chase an opening gap beyond configured limits.
6. Derive a structural stop from breakout invalidation / opening-range structure. Never use ATR.
7. Reject invalid stop geometry, configured stop distance outside bounds, insufficient quantity affordability, excessive portfolio risk, or realistic post-cost reward/risk below 1.5R.
8. Calculate 1.5R and 2R targets, but check overhead reference levels and estimated charges before calling the reward realistic.
9. Expire an untriggered plan. Maximum holding period is five trading sessions. Exit on stop, target, failed breakout or time exit.
10. Paper trading only. No broker order endpoint or execution call.

Use tick-size-aware rounding and exchange lot/share constraints. Estimate brokerage, STT, exchange charges, GST, stamp duty and slippage from versioned, configurable assumptions; do not hard-code an outdated fee schedule. Show gross and estimated net outcomes separately.

## 6. Inputs the agent may need from the project owner

These are environment/data decisions, not reasons to delay repository inspection:

1. The current repository ZIP or access to its working tree.
2. Whether the existing Upstox market-data connection is available in the runtime and which entitlement/token type it supports. Reuse the existing backend adapter where possible.
3. A locally configured `.env` with required API credentials. Do not ask the owner to paste secrets into chat or commit them.
4. Confirmation of the permitted data source/licence for historical daily bars, intraday bars, index constituents, delivery files, corporate announcements and F&O data. An API key alone does not establish exchange redistribution rights.
5. Whether corporate-news summaries may use a licensed third-party provider; exchange announcements should remain the verification source.
6. Deployment target and expected scan completion deadline. Until supplied, use local Podman-compatible services and make the deadline configurable.

If any feed is not available, build the provider adapter contract, fixture data, explicit `DATA_INCOMPLETE` behavior and tests. Do not substitute fabricated or scraped data and pretend it is production-ready.

## 7. Recommended implementation environment assumptions

Unless repository inspection proves otherwise, prefer the existing application stack:

- React + TypeScript + Vite frontend.
- Python + FastAPI backend.
- PostgreSQL persistence.
- Background workers and scheduler separated from HTTP request handlers.
- Podman-compatible local containers where the repository already uses Podman.
- Upstox read-only market-data adapter only if currently supported by the existing setup.

Keep broker credentials in backend-only environment variables / secret storage. Never expose them through frontend environment variables, API responses, logs, screenshots or commits.

## 8. Testing and release rules

The agent must create tests before declaring each phase complete. Minimum expectations:

- Unit tests for every indicator, formula, boundary and scoring subcomponent.
- Golden-data tests for indicator parity between backtest and live paths.
- Tests for missing, stale, duplicated, malformed and delayed feeds.
- Tests for symbol overlap across indices and changing index constituents.
- Tests for corporate actions and adjusted/unadjusted price handling.
- Tests for every rejection code and multiple simultaneous rejection causes.
- Worker termination/restart, duplicate scheduler invocation and database outage recovery tests.
- Tests proving no future-data/lookahead leakage.
- Tests proving disabled methods cannot generate signals.
- Tests proving experimental modules remain disabled until explicitly enabled.
- Full-universe run simulation with processed/failed/pending reconciliation.
- Backtest with realistic brokerage, statutory charges, slippage, gaps and conservative fill assumptions.
- Walk-forward and out-of-sample results; no parameter tuning on the final holdout period.

Do not call the model profitable or production-ready based on a few hand-picked examples. Report expectancy, average win/loss in R, win rate, profit factor, max drawdown, trade count, exposure, turnover, slippage sensitivity and performance by market regime and index/sector.

## 9. Copy-paste kickoff instruction for the coding agent

> Read `SWING_TRADING_ENGINE_BUILD_SPEC.md`, `strategy_config.yaml` and `AGENT_START_HERE_ADDENDUM.md` completely. Treat them as the agreed product contract. The addendum resolves any scope conflicts. Start with Phase 0 repository inspection; do not rewrite or disturb existing market-chart, live-chart, Strategy Workspace, broker data or backtest functionality. Produce a file-level impact map and implementation plan first, then implement in small independently tested phases. The primary v1 strategy is long-only daily breakout with momentum/relative-strength/sector/volume/delivery confirmation and next-session ORB/VWAP entry confirmation. Every unique constituent of the ten configured index union must get a persisted outcome and explainable score/state every trading day. All rejections must have measured rule IDs and evidence. Include requested advanced-method extension modules without allowing unvalidated gap-fill or mean-reversion logic to contaminate the primary breakout strategy. Never implement pullback, ATR/volatility, candlestick-pattern or standalone support/resistance trades. Never implement live order execution. Make the scan resumable, idempotent, rate-limited, observable and safe under partial data/provider/database/worker failures. Run tests after every phase and do not claim completion until all acceptance criteria in the main specification pass. If a requirement cannot be implemented because a data source, entitlement, licence or repository capability is missing, report the exact blocker and implement an explicit safe incomplete-data state rather than guessing.

---

## 10. What this package does and does not provide

This handoff package provides the product contract, initial strategy configuration, architecture, logic, risk rules, output requirements, failure policy, test expectations and agent kickoff instructions.

It does **not** provide the user's source repository, credentials, paid data entitlements, exchange redistribution permissions, deployment environment or proof of profitability. Those must be validated in the target environment. The coding agent must not claim that the application has been built or tested merely because these specification files exist.
