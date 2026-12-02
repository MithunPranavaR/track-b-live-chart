# Phase 2 Agent Handoff

Start with `PHASE_2_MARKET_AND_STOCK_FEATURE_ENGINE.md`. It is the authoritative Phase 2 implementation contract.

Read the accompanying files in this order:

1. `SWING_TRADING_ENGINE_BUILD_SPEC.md` — overall product scope, strategy rules and later-phase contracts.
2. `strategy_config.yaml` — shared strategy defaults.
3. `AGENT_START_HERE_ADDENDUM.md` — original build-wide scope clarifications.
4. `PHASE_1_DATA_INGESTION_IMPLEMENTATION.md` — upstream data and persistence contracts.
5. `phase2_feature_config.yaml` — Phase 2 feature definitions, exact initial thresholds and 253/300-session history requirement.
6. `PHASE_2_MARKET_AND_STOCK_FEATURE_ENGINE.md` — implementation sequence and Phase 2 acceptance criteria.

## Agent instruction

Implement Phase 2 in the existing Track B repository. Do not return only a plan. Reuse Phase 1 market data and the existing application stack. Preserve existing application behavior. Run migrations and tests. Stop at the end of Phase 2 and report actual implementation status, test outcomes, coverage and blockers. Do not start Phase 3 scoring/ranking or Phase 4/5/6 work.

## Important boundary

Phase 2 calculates and persists market/stock features only. It does not approve or reject stocks, assign the 100-point score, create trade entries/stops/targets, paper trade or place orders. Missing data stays null with an explicit status. No ATR, volatility analysis, candlestick-pattern detection, pullback, mean-reversion or gap-fill signals are permitted.
