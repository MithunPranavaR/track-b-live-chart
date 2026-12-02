# NIFTY 50 ORB Quantitative Trade-Attribution & Capital-Sensitivity Research Pack (`2026-11-02`)

This self-contained research pack provides a complete, reproducible, read-only audit of all **`573` persisted PostgreSQL backtest runs** (`91,233` executed trades; `64,020` rejected candidate diagnostics; `1,55,253` signal-lifecycle events; `1,90,025` daily equity rows) alongside **`162` controlled in-memory single-factor simulations** and **`2,000`-iteration moving-block bootstrap / rolling walk-forward evaluations** across **`1,197` verified NSE NIFTY 50 trading sessions (`2022-01-03 → 2026-10-30`)**.

- **Read-Only Guarantee:** Generating or regenerating this pack performs **zero writes** to `backend/`, `frontend/`, or PostgreSQL (`backtest_runs` remains strictly `573` rows).

---

## 1. Complete Deliverable Manifest

### Primary Narrative Reports & Validation Proofs
| File | Description |
| :--- | :--- |
| `README.md` | Pack manifest, metric & epoch conventions, schema dictionary, and exact reproducibility instructions. |
| `strategy_research_report.md` | **Main 13-Section Quantitative Strategy Attribution Report** with integrated capital sensitivity, pro-forma NIFTY Futures statutory tax stress tests, sample sizes (`n`), block-bootstrap 95% CIs, and explicit `[VERIFIED]` / `[INFERRED]` / `[UNRESOLVED]` / `[NOT APPLICABLE]` epistemic tags. |
| `capital_sensitivity_report.md` | **Capital Sensitivity & Monetary Forensics Report** explaining the `₹1L` / `₹10L` / `₹10Cr` cohorts, exact decomposition of the `+5% to +10%` `₹10Cr` vs `₹10L` return delta, `₹1L` `36.40 pt` stop-truncation bias, Row 9 (`1h→15m`) vs Row 33 (`1h→30m`) identical `+₹1,182.50` proof, and synthetic vs futures cost scaling. |
| `india_orb_sign_reversal_analysis.md` | **Forensic Proof of the `India 15m ORB + PDH/PDL` Capital Sign Reversal** (`-17.34% / -8.55% / -10.00%` at `₹10L` → `+14.94% / +23.65% / +25.97%` at `₹10Cr`), proving how unscaled `max_daily_loss = ₹15,000.0` blocks second-attempt `Trade #2` whipsaws only at `₹10Cr`. |
| `validation_checks.md` | **Automated 7-Check Programmatic Verification Report** confirming `100%` arithmetic & row-count reconciliation across all `573` runs and `91,233` trades, plus PostgreSQL read-only invariance. |

### Core Persisted Run, Trade, Signal-Lifecycle, Daily-Equity & Coverage Datasets
| File | Rows | Granularity & Key Columns |
| :--- | :---: | :--- |
| `run_manifest.csv` | `573` | 1 row per persisted run: `run_id`, latest leaderboard rank `1..573` & prior-export rank `1..537`, `config_hash`, `config_no_capital_hash`, `config_period_hash`, UTC/IST timestamps, `engine_epoch`, `cohort_tag`, strategy/code SHA-256s, `instrument_key`, `data_source`, requested vs stored vs actual candle dates, `setup_timeframe`, `confirmation_timeframe`, `entry_timeframe`, `orb_range_source_timeframe`, `configured_rr` & `rr_provenance`, stop/entry/filter/sizing/cost/exit parameters, effective JSON & status. |
| `data_coverage.csv` | `573` | 1 row per persisted run: requested vs actual first/last candle timestamps (IST & UTC), evaluated session/candle counts, `pre_2022_request_clamped`, missing sessions vs 15m NSE reference, partial-session counts, duplicate-timestamp counts (`0`), data provider (`upstox_historical_cache` vs `demo_synthetic_procedural`), `candle_series_sha256`. |
| `trade_ledger.csv` & `trade_ledger.parquet` | `91,233` | 1 row per persisted executed trade: `run_id`, `trade_id`, `trade_number`, `session_trade_seq` (`#1` vs `#2`), UTC & `Asia/Kolkata` signal/setup/HTF-confirmed/confirmation/entry/exit timestamps, `confirmation_delay_minutes`, direction, timeframes, `signal_price`, `entry_price`, `exit_price`, `initial_stop`, `initial_target`, `actual_stop_at_exit`, `actual_target_at_exit`, `quantity`, `num_lots`, `notional_exposure_inr`, `estimated_margin_inr`, `risk_budget_utilization_pct`, `exit_reason`, `same_candle_stop_target_collision`, `gap_through_stop_gt_1_1r`, planned/realized risk & P&L, `embedded_slippage_inr`, `total_fees_inr`, **`proforma_futures_statutory_tax_inr` & `proforma_futures_net_pnl_inr`**, `realized_r_exact`, `mfe_pts/r`, `mae_pts/r`, and **strictly causal market context at entry** (`orh`, `orl`, `or_width_pts/pct`, `bar_atr14_at_signal`, `prior_daily_atr14_pts/pct`, `opening_gap_pts/pct`, `pdh`, `pdl`, `room_to_opposing_pd_pts/in_r`, `day_range_before_entry_pts`, `volatility_regime`, `volatility_tercile_causal`, `trend_regime`). |
| `signal_lifecycle.csv` & `signal_lifecycle.parquet` | `1,55,253` | Unified lifecycle ledger (`64,020` persisted rejected candidates + `91,233` executed trades) with `lifecycle_outcome`, `rejection_reason`, `rejection_stage`, `min_1lot_all_in_risk_inr`, `raw_htf_breakout_event`, `ltf_confirmation_result`, `valid_trade_candidate_produced`, and daily-limit / cutoff / missing-data flags. |
| `signal_lifecycle_summary.csv` | `573` | Per-run signal funnel across all `573` runs (`raw_htf_setups`, `confirmed_ltf_setups`, `eligible_candidates`, stage-by-stage rejection counts, `executed_trades`, `reconciles_exact = True` on `573/573` runs). |
| `daily_equity.csv` & `daily_equity.parquet` | `1,90,025` | Per-run daily session series (`starting_equity`, `ending_equity`, `daily_gross_pnl`, `daily_costs`, `daily_net_pnl`, `daily_return_pct`, `cumulative_net_pnl`, `cumulative_return_pct`, `peak_equity`, `current_drawdown_inr`, `current_drawdown_pct`, `max_drawdown_to_date_pct`, `trades_count`, `winning_trades`, `losing_trades`). |
| `run_metrics.csv` | `573` | Independently recomputed institutional metrics per run: `daily_sharpe_252`, `daily_sortino_252`, `calmar_ratio`, `engine_reported_trade_sharpe`, both `trade_close_max_dd_pct` and `daily_eod_max_dd_pct`, `max_dd_duration_sessions`, `max_recovery_sessions`, mean/median win & loss, realized R quantiles (`p10..p90`), `pct_winners_reaching_90pct_of_nominal_rr`, exit-reason P&L breakdown, `gap_through_stop_gt_1_1r_count`, `same_bar_collision_count`, and `top_5` / `top_10` trade profit concentration. |

### Capital-Sensitivity Addendum Datasets
| File | Rows | Description |
| :--- | :---: | :--- |
| `capital_run_reconciliation.csv` | `573` | Full reconciliation of `initial_capital` (`₹1L`, `₹10L`, `₹10Cr`) against implied `Net P&L / (Return% / 100)`, experiment batch groups, and configuration hashes across all `573` runs. |
| `capital_sensitivity_matrix.csv` | `13` | Like-for-like `₹1L` vs `₹10L` vs `₹10Cr` comparison (`post_orb_range_fix`, `R:R = 2.5`, `1,197` NSE sessions) with exact 4-part mathematical decomposition of `Return_10Cr% - Return_10L%` (`< 0.01%` residual). |
| `capital_trade_diff.csv` | `9,838` | Trade-by-trade outer-join diff across all matched `₹10L` vs `₹10Cr` pairs (`COMMON_IDENTICAL_PRICES_AND_EXIT`, `REMOVED_AT_10CR_BY_UNSCALED_15K_MAX_DAILY_LOSS`, `ADDED_AT_10CR_UNLOCKED_FROM_10L_MIN_LOT_REJECT`). |
| `small_capital_trade_rejections.csv` | `60` | Eligibility, `36.40 pt` max stop threshold, rejection breakdown, and narrow-stop selection-bias audit across all `60` `₹1,00,000` runs. |
| `duplicate_run_audit.csv` | `573` | Classification of every persisted run into unique configs, batch re-executions, pre-2022 date-clamped effective repeats, zero-trade shared signatures, and coincidental metric matches (`run_7e9540665cee` vs `run_b113d79b98f4`). |
| `instrument_pnl_validation.csv` | `573` | Trade-level rupee formula audit (`0` discrepancies > `₹0.05` across `91,233` trades) + pro-forma NIFTY Futures statutory tax drag per run. |

### Multi-Dimensional Attribution, Single-Factor Controlled Sweep & Robustness Datasets
| File | Rows | Description |
| :--- | :---: | :--- |
| `summary_by_strategy_timeframe.csv` | `42` | Clean deduplicated `post_fix_real_nse` (`1,197` sessions) summary grouped by `(capital_group, strategy, setup_tf, entry_tf)`. |
| `controlled_rr_matrix.csv` | `162` | In-memory single-factor experiments at fixed `₹10L` on `2022–2026` NSE candles: `17 × 7 = 119` R:R sweep (`1.0 → 3.0`), plus single-factor Stop-Method (`24`), `max_trades_per_day=1` (`3`), Entry-Mode `retest_confirmation` (`8`), and Early-Exit Rule Ablations (`8`). |
| `summary_by_rr_ratio.csv` | `119` | `17 × 7` R:R matrix cross-reconciled against persisted `₹10L` DB runs (`max |diff| = ₹0.00`). |
| `summary_by_period.csv` | `462` | Yearly (`2022–2026`), quarterly (`2022Q1–2026Q4`), and sub-period (`Dev 2022–23`, `2023–26`, `OOS 2025–26`, `Jun–Oct 2026`, `Oct 2026`) attribution on clean canonical `₹10L` runs. |
| `summary_by_direction.csv` | `32` | `LONG` vs `SHORT` trade attribution across all clean canonical `₹10L` strategy-timeframe setups. |
| `summary_by_time_of_day.csv` | `59` | Causal IST entry time-bucket attribution (`09:30–10:00`, `10:01–10:30`, `10:31–11:00`, `11:01–11:30`) + MTF confirmation-delay buckets (`0–5m`, `6–15m`, `16–30m`, `>30m`). |
| `summary_by_volatility_regime.csv` | `175` | Causal prior-day `ATR14%` regimes, causal expanding volatility terciles (`T1_LOW`, `T2_MID`, `T3_HIGH`), and causal prior-day `SMA20/SMA50` trend regimes. |
| `summary_by_opening_range.csv` | `202` | Causal `[09:15, 09:30)` 15m OR width quartiles, opening-gap buckets, causal opposing `PDH`/`PDL` room buckets (`<=0R`, `<1R`, `1–2R`, `>2R`), and intraday trade sequence (`#1` vs `#2`). |
| `robustness_walk_forward.csv` | `68` | Fixed-parameter chronological `Dev (2022–23)` / `Val (2024)` / `OOS (2025–26)` splits (`R:R ∈ {1.5, 2.0, 2.5}`), rolling annual expanding walk-forward OOS (`2024–2026`), and `2,000`-iteration 5-session moving-block bootstrap 95% CIs (`seed = 42`). |

---

## 2. Exact Reproducibility Instructions (Windows PowerShell)

From the repository root (`d:\Repository\track-b-live-chart`), with PostgreSQL running and read-only accessible via `backend/.env`:

```powershell
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = 'backend;research\.deps;research\strategy_attribution_2026-11-02\code'

.\backend\.venv\Scripts\python.exe research\strategy_attribution_2026-11-02\code\01_export_persisted_pack.py
.\backend\.venv\Scripts\python.exe research\strategy_attribution_2026-11-02\code\02_capital_and_anomaly_forensics.py
.\backend\.venv\Scripts\python.exe research\strategy_attribution_2026-11-02\code\03_summaries_controlled_rr_and_robustness.py
.\backend\.venv\Scripts\python.exe research\strategy_attribution_2026-11-02\code\04_validate_and_package.py
```

Total end-to-end execution time is approximately **`~115` seconds** on a standard workstation. All bootstrap confidence intervals use deterministic `numpy.random.default_rng(42)` for exact bit-for-bit reproducibility.

---

## 3. Key Conventions & Definitions

- **Timezone Convention:** All intraday session logic, opening-range windows (`09:15–09:30`), entry cutoffs (`11:30` / `14:00`), and square-offs (`15:15`) use **`Asia/Kolkata` (`IST`, `UTC+05:30`)**. Core ledgers include both ISO-8601 `IST` (`+05:30`) and `UTC` (`Z`) timestamps.
- **Engine Epochs:**
  - `pre_orb_range_fix` (`execution_timestamp_utc < 2026-11-01T18:49:00Z`, `473` runs): Legacy epoch prior to decoupling 15-minute `range_candles` for `30m`/`1h` timeframes.
  - `post_orb_range_fix` (`execution_timestamp_utc >= 2026-11-01T18:49:00Z`, `100` runs): Patched epoch where every timeframe constructs its `[09:15, 09:30)` opening range from true 15-minute NSE candles (`92` real `NSE_INDEX|Nifty 50` runs + `8` `DEMO:NIFTY50` runs).
- **Risk-Adjusted Return Convention:** `daily_sharpe_252` and `daily_sortino_252` in `run_metrics.csv`, `controlled_rr_matrix.csv`, and `robustness_walk_forward.csv` are computed from periodic daily percentage equity returns across **all `1,197` trading sessions** (including flat zero-trade days), assuming `0%` risk-free rate and `sqrt(252)` annualization.


## Stage-2 Quantitative Validation Deliverables (`13` Additional Files)

| File | Description |
| :--- | :--- |
| `stage2_validation_report.md` | Master Stage-2 synthesis across all 7 validation dimensions with epistemic tags. |
| `futures_cost_model_audit.md` | Audit of codebase `CostModel` vs historical `2022–2026` NIFTY Futures lot sizes (`25/75/65`) & statutory levies. |
| `effective_dated_nifty_contracts.csv` | Effective-dated NIFTY 50 Futures lot size schedule (`25`, `75`, `65`) and `₹10L` max stop-distance bounds. |
| `effective_dated_statutory_charges.csv` | Effective-dated Futures STT (`0.01%..0.05%`), NSE exchange tariff (`0.0019%..0.00173%`), SEBI, Stamp, and GST schedule. |
| `synthetic_vs_futures_comparison.csv` | 5-model P&L comparison across all canonical `₹10L` runs (Synthetic, Codebase Const Futures, Effective-Dated Taxes Fixed-25, Effective-Dated Lot `₹10L`, Effective-Dated Lot `₹30L`). |
| `exit_reason_attribution.csv` | Per-run × exit-reason breakdown (`TARGET`, `END_OF_DAY`, `STOP_LOSS`, `NO_FOLLOW_THROUGH`, `FAILED_BREAKOUT`). |
| `trade_concentration_analysis.csv` | Top-1/3/5/10 trade removal survival, Gini coefficient of winning trades, and calendar-year (`2022–2026`) consistency. |
| `rr_exit_behavior_analysis.csv` | Anatomy of why achieved winner R (`~0.98R–1.26R`) differs from nominal R:R (`15:15` square-off dilution vs MFE tail capture). |
| `retest_confirmation_paired_analysis.csv` | Session-by-session paired decomposition of `breakout_confirmation` vs `retest_confirmation` (common days vs missed trend days). |
| `no_follow_through_ablation.csv` | Controlled in-memory ablation grid across `no_follow_through_bars ∈ {3,6,9,12}` × `min_r ∈ {0.10,0.25,0.50}` + `NFT_DISABLED`. |
| `bootstrap_block_sensitivity.csv` | Moving-block bootstrap sensitivity across block lengths `5, 10, 20, 40, 60` trading sessions (`1` wk to `3` mos). |
| `walk_forward_selection_bias.md` | Ex-ante vs ex-post R:R selection regret and Bailey–López de Prado Deflated Sharpe multiple-testing audit. |
| `execution_timing_audit.md` | Code-verified audit of `09:30` OR freeze, HTF->LTF bar-close alignment, `fill_idx + 1` exit loop, and `collision_policy` / `2x` slippage sensitivity. |
| `code/05_stage2_validation.py` | Deterministic Stage-2 generator script (strictly read-only against PostgreSQL). |
