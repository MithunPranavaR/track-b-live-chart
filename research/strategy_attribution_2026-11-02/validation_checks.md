# Automated Programmatic Validation & Reconciliation Report (`2026-11-02`)

**Overall Verification Status:** **PASS (8 / 8 CHECKS PASSED — ZERO DISCREPANCIES)**

| Check | Status | Verified Quantitative Evidence |
| :--- | :---: | :--- |
| **1. Net P&L & Rupee Formula Reconciliation (Trades -> Daily Equity -> Run Summary)** | `PASS` | `573/573` runs match within `₹0.05` (max run diff = `₹0.0000`, max daily-equity sum diff = `₹0.0000`, max trade gross formula diff = `₹0.0000`, max trade net formula diff = `₹0.0000` across `91,233` trades). |
| **2. Executed Trade Count Reconciliation** | `PASS` | `573/573` runs match exactly (`0` mismatches); `len(trade_ledger) = 91,233` == `SUM(reported_total_trades) = 91,233`. |
| **3. Equity Drawdown Reproduction (Trade-Close vs Session EOD)** | `PASS` | `573/573` runs reproduce `reported_max_dd_pct` within `0.02%` (max diff = `0.0000%`). On all `max_trades_per_day = 1` runs, `trade_close_max_dd_pct == daily_eod_max_dd_pct` (max diff `0.0000%`); `12` `max_trades_per_day = 2` (`India ORB`) runs show minor intradaily sequence vs EOD differences, both reported explicitly. |
| **4. Signal Lifecycle & Rejection Funnel Reconciliation** | `PASS` | `573/573` runs reconcile `100%` exactly: `91,233` executed events + `64,020` rejected events = `155,253` lifecycle rows (`SUM(reported_skipped_count) = 64,020`, `0` unmapped rejection reasons). |
| **5. Configuration Recovery, Capital Decomposition & Controlled In-Memory Reproducibility** | `PASS` | `0` missing R:R values (`rr_provenance`: {'VERIFIED_DB_COLUMN': 565, 'VERIFIED_FROM_TRADE_PLANNED_RR': 8}); `573/573` runs match implied capital; `10Cr - 10L` 4-part return decomposition max residual = `0.00000%`; `43` persisted `₹10L` post-fix DB runs matched controlled in-memory `run_backtest_simulation` runs with `max |Net P&L diff| = ₹0.00`. |
| **6. Historical Candle Coverage, Pre-2022 Clamping & Synthetic DEMO Isolation** | `PASS` | `370` real `NSE_INDEX|Nifty 50` runs (`2022-01-03 -> 2026-10-30`, `1,197` sessions, `0` duplicate candle timestamps, `132` pre-2022 clamped requests explicitly flagged) cleanly separated from `203` `DEMO:NIFTY50` synthetic runs (`zero_demo_contamination_in_clean_summaries = True`). |
| **7. Duplicate Run Preservation & PostgreSQL Read-Only Invariance** | `PASS` | All `573` runs audited & preserved (including coincidental `₹1L` 3-trade match `run_7e9540665cee` [`1h->15m`] and `run_b113d79b98f4` [`1h->30m`]); live PostgreSQL row counts verified unchanged (`backtest_runs = 573`, `backtest_trades = 91,233`, `backtest_candidate_diagnostics = 64,020`). |
| **8. Stage-2 Validation Deliverables & Exit/Cost/Ablation Reconciliation** | `PASS` | All `13` Stage-2 deliverables verified (`43` canonical `₹10L` runs in `synthetic_vs_futures_comparison.csv`, `exit_reason_attribution.csv` max run P&L diff = `₹0.0000`, `0` trade count mismatches, `8` paired retest comparisons, `72` Rule-E ablation runs, `65` multi-horizon block-bootstrap evaluations). |

## Duplicate Audit Classification Summary (`573` Persisted Runs)

| Audit Classification | Persisted Runs | Handling Policy |
| :--- | :---: | :--- |
| `COINCIDENTAL_METRIC_MATCH_ACROSS_DISTINCT_CONFIGS (KEEP_BOTH)` | `222` | Preserved in all core exports; both distinct configs retained in clean summaries |
| `UNIQUE_CONFIGURATION_AND_RESULT` | `143` | Preserved in all core exports; both distinct configs retained in clean summaries |
| `ZERO_TRADE_REJECTED_RUNS_SHARING_ZERO_PNL_SIGNATURE (DISTINCT_CONFIGS)` | `79` | Preserved in all core exports; both distinct configs retained in clean summaries |
| `EXACT_CONFIG_RE_EXECUTION_SEPARATE_PERSISTED_RUN_ID` | `70` | Preserved in core exports; deduplicated via `is_canonical_for_exact_config == True` in clean multi-dimensional summaries |
| `PRE_2022_DATE_CLAMPED_EFFECTIVE_REPEAT (SAME_2022_2026_CANDLES)` | `59` | Preserved in core exports; deduplicated via `is_canonical_for_exact_config == True` in clean multi-dimensional summaries |
