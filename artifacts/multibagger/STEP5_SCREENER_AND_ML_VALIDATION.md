# Multibagger Lab — Step 5 & 5A Purged Zero-Overlap Screener & Model Validation Report

- **Generated UTC:** `2026-12-24T08:21:43.672099+00:00`
- **Validation Mode:** `TRUE_ZERO_OVERLAP_PURGED_CHRONOLOGICAL_OOS` (**0 calendar days overlap**: TRAIN exit `<= 2021-01-01` < TEST entry `>= 2021-01-04`)
- **Overall Ranking Status:** `EXPERIMENTAL_RESEARCH_RANKING` (Similarity & Evidence Ranking — NEVER a guaranteed 5x probability)
- **OOS Test Universe (2021–2026 Purged):** **1679** unique matured companies (incl. delisted) · **5x Base Rate = 17.27%** · **Nifty 500 5Y = 2.0577x**

## Primary Zero-Overlap Purged OOS Model Comparison (Equal-N Failure % & Base Rate Shown First!)
| Model | Group N | Top-Decile 5x Hit | Lift vs Random | 2x Hit | Failures (<1x) | Failures % | Cap Dest % | Med 5Y Mult | Avg Max DD | ROC-AUC | PR-AUC | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `BASELINE_RANDOM_SELECTION` | 168 | **17.27%** | 1.0x | 50.74% | **32.7** | **19.48%** | 6.31% | 2.026x | -53.02% | 0.5 | 0.1727 | `BENCHMARK_BASELINE` |
| `BASELINE_SECTOR_ONLY` | 168 | **35.12%** | 2.03x | 69.05% | **15** | **8.93%** | 1.79% | 2.962x | -48.6% | 0.6229 | 0.2481 | `EXPERIMENTAL_OOS_LIFT_OBSERVED` |
| `BASELINE_MOMENTUM_ONLY_1Y_RS` | 168 | **17.26%** | 1.0x | 45.83% | **41** | **24.4%** | 7.74% | 1.815x | -64.37% | 0.5467 | 0.1837 | `INSUFFICIENT_EVIDENCE` |
| `BASELINE_MARKET_BEHAVIOUR_ONLY` | 141 | **24.82%** | 1.28x | 48.94% | **44** | **31.21%** | 14.18% | 1.942x | -68.75% | 0.5764 | 0.2388 | `INSUFFICIENT_EVIDENCE` |
| `BASELINE_VALUATION_ONLY` | 33 | **39.39%** | 1.61x | 63.64% | **2** | **6.06%** | 0.0% | 2.949x | -59.99% | 0.6764 | 0.3734 | `EXPERIMENTAL_OOS_LIFT_OBSERVED` |
| `BASELINE_FUNDAMENTALS_ONLY` | 20 | **20.0%** | 0.71x | 50.0% | **6** | **30.0%** | 5.0% | 1.86x | -54.78% | 0.4001 | 0.2365 | `INSUFFICIENT_EVIDENCE` |
| `COMMON_RULE_SCREENER_V1` | 168 | **22.62%** | 1.31x | 48.21% | **53** | **31.55%** | 13.69% | 1.905x | -68.37% | 0.6083 | 0.2191 | `EXPERIMENTAL_OOS_LIFT_OBSERVED` |
| `ML_LOGISTIC_REGRESSION_L2` | 168 | **21.43%** | 1.24x | 52.98% | **41** | **24.4%** | 11.31% | 2.096x | -64.53% | 0.5383 | 0.2066 | `INSUFFICIENT_EVIDENCE` |
| `ML_RANDOM_FOREST` | 168 | **20.83%** | 1.21x | 52.98% | **42** | **25.0%** | 13.69% | 2.095x | -64.63% | 0.5942 | 0.2124 | `INSUFFICIENT_EVIDENCE` |
| `ML_GRADIENT_BOOSTING` | 168 | **16.07%** | 0.93x | 53.57% | **31** | **18.45%** | 5.95% | 2.136x | -59.04% | 0.5286 | 0.1749 | `INSUFFICIENT_EVIDENCE` |
