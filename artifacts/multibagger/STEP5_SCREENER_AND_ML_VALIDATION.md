# Multibagger Lab — Step 5 & 5A Chronological Screener & Model Validation Report

- **Generated UTC:** `2026-12-23T20:56:02.158866+00:00`
- **Overall Ranking Status:** `EXPERIMENTAL_RESEARCH_RANKING` (Similarity & Evidence Ranking — NEVER a guaranteed 5x probability)
- **OOS Test Universe (2021–2026):** **1658** unique matured companies (incl. delisted) · **5x Base Rate = 17.85%** · **Nifty 500 5Y = 2.0656x**
- **Overlap Disclosure:** Explicit Scientific Disclosure: Entry dates are separated by 3 full years (2018-01-01 vs 2021-01-01) so every TRAIN company has full 1-year prior 2017 daily price lookback and ZERO test-period tuning is performed; however, calendar years 2021-2022 overlap between the 2018->2023 outcome window and the 2021->2026 outcome window. Rankings are therefore labeled EXPERIMENTAL_RESEARCH_RANKING (similarity & evidence score), NEVER a calibrated 5x probability.

## Model & Baseline Comparison on OOS 2021–2026 (Failure Counts & Base Rate Shown First!)
| Model | Top-Decile 5x Hit | Lift vs Random | 2x Hit | 3x Hit | Failures (<1x) | Cap Dest (<0.5x) | Med 5Y Mult | Avg Max DD | ROC-AUC | PR-AUC | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `BASELINE_RANDOM_SELECTION` | **17.85%** | 1.0x | 51.93% | 33.05% | **334** | 102 | 2.086x | -52.74% | 0.5 | 0.1785 | `BENCHMARK_BASELINE` |
| `BASELINE_SECTOR_ONLY` | **37.35%** | 2.09x | 73.49% | 53.01% | **11** | 1 | 3.238x | -50.49% | 0.6241 | 0.252 | `EXPERIMENTAL_OOS_LIFT_OBSERVED` |
| `BASELINE_MOMENTUM_ONLY_1Y_RS` | **18.07%** | 1.01x | 46.39% | 34.94% | **39** | 13 | 1.876x | -64.07% | 0.5361 | 0.1907 | `INSUFFICIENT_EVIDENCE` |
| `COMMON_RULE_SCREENER_V1` | **25.9%** | 1.45x | 58.43% | 44.58% | **30** | 11 | 2.498x | -67.33% | 0.6121 | 0.2343 | `EXPERIMENTAL_OOS_LIFT_OBSERVED` |
| `ML_LOGISTIC_REGRESSION_L2` | **24.1%** | 1.35x | 59.04% | 43.37% | **25** | 10 | 2.306x | -67.3% | 0.6091 | 0.2288 | `EXPERIMENTAL_OOS_LIFT_OBSERVED` |
| `ML_RANDOM_FOREST` | **20.48%** | 1.15x | 51.81% | 40.36% | **40** | 12 | 2.144x | -62.39% | 0.6048 | 0.2236 | `INSUFFICIENT_EVIDENCE` |
| `ML_GRADIENT_BOOSTING` | **21.69%** | 1.22x | 61.45% | 44.58% | **21** | 7 | 2.489x | -62.87% | 0.5948 | 0.2165 | `INSUFFICIENT_EVIDENCE` |
