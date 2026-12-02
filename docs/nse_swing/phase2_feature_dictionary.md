# Phase 2 — Feature Dictionary (`feature_set_version: 2.0.0`)

- **Configuration Source:** `backend/config/phase2_feature_config.yaml`
- **Configuration SHA-256 Hash:** `dfc5c2dade46f3bf378f5ca63fae507207de9149ad07aaa6a68f8714082b444a`
- **Registered Features (`feature_definition_registry`):** 30 canonical definitions
- **History-Depth Dependency Correction (Section 0.3):** `required_sessions_for_252d = 253` (`252` prior completed sessions strictly excluding session `t`, plus session `t`), `preferred_sessions = 300`, `fail_252d_feature_if_short = true`.
- **Forbidden Scope Guards (Enforced at Startup):** `atr_enabled=false`, `volatility_analysis_enabled=false`, `candlestick_pattern_detection_enabled=false`, `pullback_signals_enabled=false`, `mean_reversion_signals_enabled=false`, `gap_fill_signals_enabled=false`, `standalone_support_resistance_signals_enabled=false`, `scoring_enabled=false`, `ranking_enabled=false`, `eligibility_filtering_enabled=false`, `trade_entry_enabled=false`, `stop_target_enabled=false`, `paper_trading_enabled=false`, `live_order_execution_enabled=false`.

## 1. Field-Level Feature Status Contract

Every numeric or boolean feature carries an explicit `FeatureStatus` value and NEVER replaces missing/invalid inputs with `0`, `0.0`, or forward-filled prices:

| Status | Meaning |
|---|---|
| `AVAILABLE` | Validated calculation completed cleanly from final Phase 1 data |
| `INSUFFICIENT_HISTORY` | Fewer than required completed trading sessions available |
| `INSUFFICIENT_HISTORY_252` | Fewer than 253 completed sessions (200–252 available); 52-week fields kept `null` |
| `SOURCE_MISSING` | Official Phase 1 record missing for session `t` |
| `SOURCE_STALE` | Latest valid Phase 1 bar is older than target `session_date` |
| `SOURCE_NOT_FINAL` | Provisional / intraday-unfinalized Phase 1 bar excluded from EOD analytics |
| `INVALID_INPUT` | OHLCV invariant violation (e.g., `high < close`, `low > open`, negative volume) |
| `ACTION_ADJUSTMENT_UNVERIFIED` | Corporate-action adjustment missing, unverified, or mixed across series |
| `NOT_APPLICABLE` | Feature semantically not applicable (e.g., Nifty 50 self-RS; `close_location` when `high == low`) |
| `BLOCKED_UPSTREAM` | Upstream dependency missing or blocked |
| `NOT_EVALUATED_BY_SCOPE` | Excluded by bounded scope (e.g., intraday observation outside `POTENTIAL_BREAKOUT_ONLY`) |

## 2. Canonical Registered Features

| Group | Feature Code | Formula / Definition | Minimum Sessions | No-Lookahead Rule |
|---|---|---|---:|---|
| Returns | `return_1d`, `return_3d`, `return_5d`, `return_10d`, `return_20d` | `close[t] / close[t-k] - 1` on consistent price basis (`SPLIT_BONUS_ADJUSTED` or clean `RAW_UNADJUSTED`), plus `raw_returns` preserved alongside | `k + 1` | Trading-session offsets `<= t` |
| ROC | `roc_5`, `roc_10`, `roc_20` | Identical trading-session percentage change over 5/10/20 sessions | `k + 1` | `<= t` |
| Moving Averages | `ema_9`, `ema_20`, `ema_50` | `alpha = 2 / (n + 1)` seeded with SMA of first `n` valid closes; exact parity with `ema_incremental_step` | `9`, `20`, `50` | `<= t` |
| Moving Averages | `sma_200` | Arithmetic mean of `close[t-199 : t+1]` | `200` | `<= t` |
| MA Slopes | `ema20_slope_1`, `ema20_slope_3`, `ema20_slope_5`, `ema50_slope_5`, `ema20_rising_5d` | `ema[t] / ema[t-k] - 1`; `ema20_rising_5d = (ema20[t] > ema20[t-5])` | `25` (`55` for EMA50) | `<= t` |
| Momentum | `rsi_14`, `macd_line`, `macd_signal`, `macd_histogram` | Wilder smoothing RSI(14); MACD(12, 26, 9) | `15` / `34` | `<= t` |
| Benchmarks | `benchmark_resolution` | Tier 1 Official Sector Index -> Tier 2 Subject-Excluding Compounded Synthetic Peer Basket (`>= 3` valid peers every day) -> Tier 3 Parent-Index Proxy (`is_proxy=true`) -> Tier 4 `NONE` | Point-in-time snapshot | `as_of_date <= t` |
| Relative Strength | `rs_excess_nifty_{1,3,5,10,20}d`, `rs_excess_benchmark_5d`, `rs_ratio_nifty*` | Percentage-point subtraction `r_stock - r_benchmark`; Nifty 50 self-RS = `NOT_APPLICABLE` | `k + 1` | `<= t` |
| Breakouts | `prior_5d_high`, `prior_range_5_20d_high`, `prior_20d_high`, `prior_50d_high`, `prior_252d_high`, `breakout_state` | Prior highs strictly from `bars[:-1]`; confirmation `close[t] > ref + max(tick, ref * 0.10%)`; 7 descriptive states; `FAILED_BREAKOUT` only after prior confirmed breakout closes `< ref - buffer` | `21` / `51` / **strictly `253` for 252D** | Strictly excludes `t` from prior high |
| Price Structure | `price_structure_state`, `confirmed_swing_high`, `confirmed_swing_low` | Non-overlapping 5-session HH/HL windows (`t-4..t` vs `t-9..t-5`); 3L/3R rolling pivots visible strictly when `confirmed_at_session <= t` | `10` / `7` | Zero look-ahead on right bars |
| Volume & OBV | `volume_ratio_20d_mean`, `volume_ratio_20d_median`, `median_traded_value_20d_inr`, `close_location`, `obv`, `obv_slope_5d` | Prior 20D/60D volume excludes `t`; `close_location = (C-L)/(H-L)` (`null` + `NOT_APPLICABLE` if `H==L`); standard OBV recurrence | `21` (`61` for 60D) | Excludes `t` from baseline |
| Delivery | `delivery_pct`, `delivery_pct_calculated`, `delivery_ratio_20d`, `delivery_delta_20d_pp`, `delivery_state` | Official NSE delivery vs own prior 20D/60D median excluding `t`; cross-checks `deliv_qty / trd_qty * 100` vs published (`> 0.50pp` discrepancy emits warning) | `21` | Excludes `t` from baseline |
| Reference Levels | `support_resistance_reference_levels` | Provenanced prior 20D/50D/252D highs/lows, completed prior ISO week/month extremes, confirmed pivots, `NEXT_OVERHEAD_REFERENCE`, `NEAREST_LOWER_REFERENCE`; zero fabricated strength labels | Varies by level | `known_from_session <= t` |
| Intraday Observations | `vwap_value`, `vwap_method`, `orb_high`, `orb_low`, `intraday_rvol_bucket` | Observational ONLY under `POTENTIAL_BREAKOUT_ONLY` scope; distinguishes `TRADE_LEVEL_EXACT` vs `BAR_PROXY_TYPICAL_PRICE`; ORB strictly `[09:15, 09:30)` IST; same-time RVOL excludes today | Intraday bars `<= as_of` | Zero entry/buy states |
| Breadth & Regime | `market_breadth_snapshots`, `market_regime_snapshots` | Deduplicated `SELECTED_UNIVERSE` + 10 `INDEX_MEMBERSHIP` breadth (`declines==0` -> `NO_DECLINES_CAPPED`; `<90%` -> `LOW_COVERAGE`); exact 6-state precedence `DATA_INCOMPLETE -> RISK_OFF -> STRONG_UPTREND -> BROAD_RECOVERY -> WEAK_MARKET -> SIDEWAYS_MIXED`; zero India VIX / ATR / Phase 3 score | `>= 90%` coverage | `<= t` |
