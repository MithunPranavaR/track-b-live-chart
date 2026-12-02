# Phase 2 — Data Quality & Provenance Report

## 1. Data Provenance Statement (Honest Environment Disclosure)

- **Verification Data Mode:** All Phase 2 automated unit, integration, and 600-stock × 300-session scale tests executed against deterministic `SYNTHETIC_FIXTURE` datasets stored in isolated SQLite test databases (no live NSE/Upstox API calls inside tests).
- **Live PostgreSQL Status:** During this session, Docker PostgreSQL at `127.0.0.1:5434` was not running, so `cli.py migrate` verified migrations v5, v6, and v7 on the local SQLite fallback (`marketlab.db`). Live-ingested production coverage reports must be generated after starting PostgreSQL and executing `cli.py backfill --sessions 300` + `cli.py features`.

## 2. Data-Quality Policies Verified by Automated Tests

| Quality Guard | Enforced Behavior | Test Coverage |
|---|---|---|
| History-Depth Dependency Correction (Section 0.3) | `required_sessions_for_252d = 253` (`252` prior + `t`). Stocks with 200–252 sessions keep `prior_252d_high = null` with status `INSUFFICIENT_HISTORY_252`; 253+ sessions compute exact prior 252D high excluding `t`. | `test_breakouts_253_session_gate_buffer_and_failed_breakout`, `test_phase2_end_to_end_persistence_replay_recovery_and_api` |
| Price-Basis Integrity | Refuses to silently mix `SPLIT_BONUS_ADJUSTED` historical bars with unadjusted/unverified latest bars -> sets `is_valid_for_session = False` and `ACTION_ADJUSTMENT_UNVERIFIED`. | `test_returns_split_adjustment_and_mixed_basis_rejection` |
| OHLCV & Finality Gate | Rejects non-positive prices, `high < max(O,C,L)`, `low > min(O,C,H)`, negative volume -> `INVALID_INPUT`; rejects `PROVISIONAL` / unfinalized bars -> `SOURCE_NOT_FINAL`; detects older latest bar -> `SOURCE_STALE`. | `test_returns_split_adjustment_and_mixed_basis_rejection` |
| Peer-Basket Subject Exclusion & Peer-Count Floor | Subject stock is excluded defensively from its own peer basket even if supplied. Daily equal-weighted peer returns are compounded (`prod(1 + r_day) - 1`). If valid peer count drops below 3 on *any* day in a horizon, that horizon returns `null` + `SOURCE_MISSING` (never shrinks cohort or forward-fills). | `test_benchmarks_subject_excluding_compounded_peers_and_rs` |
| Breadth Deduplication & Zero-Decline Cap | Multi-index stocks counted once in `SELECTED_UNIVERSE` and once per member index. Missing/invalid stocks excluded from denominators. When `declines == 0`, A/D ratio returns `null` + `NO_DECLINES_CAPPED` (never `Infinity`). Coverage `< 90%` sets `LOW_COVERAGE` and forces `MarketRegime = DATA_INCOMPLETE`. | `test_breadth_deduplication_zero_declines_and_all_six_regimes` |
| Zero-Range Close Location | When `high == low` (circuit lock / flat bar), `close_location` returns `null` + `NOT_APPLICABLE` (zero division prevented). | `test_volume_zero_range_close_location_obv_and_delivery` |
| Delivery Cross-Check & Missingness | Cross-checks `deliverable_quantity / total_traded_quantity * 100` against published `delivery_pct`; discrepancies `> 0.50pp` emit explicit warnings while preserving both values. Missing delivery returns `null` + `MISSING_OFFICIAL_DELIVERY` (never `0%`). | `test_volume_zero_range_close_location_obv_and_delivery` |
| Intraday Observational Boundary | Non-candidates under `POTENTIAL_BREAKOUT_ONLY` return `NOT_EVALUATED_NOT_INTRADAY_CANDIDATE`. Distinguishes `TRADE_LEVEL_EXACT` vs `BAR_PROXY_TYPICAL_PRICE`. ORB strictly covers `[09:15, 09:30)` IST and reports `PENDING` before `09:30`. Zero entry/buy signals emitted. | `test_intraday_vwap_orb_same_time_rvol_and_scope` |
| Zero Look-Ahead on Pivots | 3L/3R rolling swing pivots centered at day `p` are hidden at `p`, `p+1`, and `p+2` and published strictly at `p+3` with `confirmed_at_session == bars[p+3].trade_date`. | `test_price_structure_and_no_lookahead_swing_pivots` |
