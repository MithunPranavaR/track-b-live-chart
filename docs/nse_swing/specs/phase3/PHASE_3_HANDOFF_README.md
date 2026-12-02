# Phase 3 Handoff — Read Me First

Package contents:

1. `PHASE_3_ELIGIBILITY_RANKING_IMPLEMENTATION.md` — full implementation contract and acceptance tests.
2. `phase3_screening_config.yaml` — versioned single source of truth for index universe, gates, scoring weights and thresholds.
3. `SWING_TRADING_ENGINE_BUILD_SPEC.md` — master product/architecture contract.
4. `PHASE_1_DATA_INGESTION_IMPLEMENTATION.md` — upstream data/universe contract.
5. `PHASE_2_MARKET_AND_STOCK_FEATURE_ENGINE.md` — upstream feature contract.
6. `phase2_feature_config.yaml` — Phase 2 feature definitions/configuration.
7. `strategy_config.yaml` — master strategy/risk configuration.

## Agent execution instruction

Implement Phase 3 in the existing Track B repository. Read this file and every document in the package before coding. Phase 1 and Phase 2 must be implemented and their outputs available; if not, report the exact missing prerequisite and stop only the dependent portion. Do not fabricate fixtures as production data. Fixtures are permitted only for tests and local development, clearly labelled.

Build the actual eligibility, setup-filter, scoring, ranking, reason-code, persistence, API, dashboard and test implementation. The full stock scan ledger is mandatory; top-N results alone are not sufficient.

## Important scoring boundary

The agreed model totals 100 points. Phase 3 supplies up to 90 points. Catalyst, event-calendar, F&O and bulk/block deal evidence (10 points) is owned by Phase 4. Until Phase 4 is integrated, expose a provisional fixed-weight score such as `68 / 90`, not a normalized `75.6 / 100`. Do not assign final score bands or `TRADE_CANDIDATE` status before the 10 Phase 4 points and their risk clearance are resolved.

## Scope exclusions

Do not add pullback, ATR, volatility analysis/contraction, candlestick-pattern strategies, standalone support/resistance trades, India VIX or stocks outside the ten-index union. Gap-fill and mean-reversion must be registered as separate experimental plugins but remain OFF by default and must not contaminate the primary breakout score. Failed breakout is an invalidation/rejection signal only. No live orders.

## Completion rule

Do not report Phase 3 complete until all acceptance items in Section 23 are checked with actual test output. Preserve existing Track B functionality and show changed files, migrations, test commands/results, complete-universe coverage and outstanding blockers.
