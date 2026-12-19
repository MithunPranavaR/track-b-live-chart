# Phase E2.6 — Research Integrity, Risk Profile & Execution Reconciliation Master Report

> **Research Integrity Verdict:** **`RESEARCH_INTEGRITY_GO`** (`8/8` integrity workstreams passed)  
> **Trading Edge Verdict:** **`NO_VALIDATED_SWING_TRADING_EDGE`** (paper-only research mode; `0` strategies promoted; sealed holdout `2026-07-01..2026-12-18` has **`0` uses**)

- **Generated UTC:** `2026-12-19T13:39:23.785169+00:00`
- **Scope Lock:** `SWING_CNC_1_TO_5_SESSIONS` (NSE cash equities, long-only, strictly `1–5` NSE trading sessions, CNC Delivery only)
- **Global Cumulative Trials:** `725` (append-only, `0` deleted)

## Executive Workstream Checklist

| Workstream Check | Status | Verified Evidence |
|---|---|---|
| `W1_RISK_ENVELOPE_V1_COMPLIANCE` | **PASS** | 4/4 shortlisted candidates passed ENFORCED_SWING_RISK_ENVELOPE_V1 with 0 unexplained breaches |
| `W2_STRICT_5D_HOLD_AND_DUST_FIX` | **PASS** | 0 >5D holds under strict enforcement; 0 daily CA jumps >=35%; dust orders <Rs10k eliminated (Upstox 1D friction 0.8211%) |
| `W3_EXACT_TRADE_PARTITION_100PCT` | **PASS** | 36/36 E2 experiments reconcile total = IS + purge_embargo + OOS |
| `W4_UNIFIED_PLACEBO_AND_200SEED_CONTROLS` | **PASS** | 200-seed broad, same-entry-date EW, sector/liq matched, stop/target matched & 1,000-resample block bootstrap executed; E2.4 parent/child delta 100% reconciled |
| `W5_INTRADAY_15M_PARITY_DISCLOSED` | **PASS** | P50/P95/P99=0.0%, P99.9/Max=180.10% strictly on HEGAM/TMPV/VEDL (55 pairs); Variant B E2.6 worst trade=-15.119% (0 phantom -40%/-65% losses) |
| `W6_PIT_10_INDEX_DISCLOSURE` | **PASS** | All 10 canonical indices audited session-by-session; 11 missing removed constituents & 2 partial indices explicitly fenced |
| `W7_MUTUALLY_EXCLUSIVE_LOSS_ATTRIBUTION` | **PASS** | 121 swing experiments rebuilt; 100% sum(primary_inr) == total_losing_pnl_inr; 10554 unique deduplicated losing trades |
| `W8_AI_CONSOLIDATION_AND_SEALED_GUARD` | **PASS** | Variant H permanently rejected; 15 duplicates marked CONSOLIDATED_DUPLICATE (0 deleted); 3 orthogonal E3 hypotheses pre-registered; sealed holdout uses=0 |

## W1 — Controlled Reconciliation under `ENFORCED_SWING_RISK_ENVELOPE_V1`

All 36 historical Phase E2 runs are explicitly labeled **`RISK_PROFILE_EXPLORATORY_5POS_15PCT`** (`5` max positions, `15%` slot cap, `40%` sector cap; EOD MTM utilization up to `75.64%` occurred solely from intraday MTM appreciation on open slots while entry cost basis remained `<=75%`). Below are the exact shortlisted candidates re-run under **`ENFORCED_SWING_RISK_ENVELOPE_V1`** (`<=3` pos, `0.35%` target / `0.50%` hard max risk/trade, `<=1.00%` aggregate open stop risk, `<=75.0%` deployed, `>=₹10,000` min order notional, strict `<=5D` hold):

| Shortlisted Candidate | Trades | Net Exp | Cost×2 | Max DD | Worst Trade | NW t | OOS/IS | Max Pos | Max 1-Tr Risk | Max Agg Risk | Max Hold | Breaches |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `VARIANT_B_15M_VWAP` | 425 | +0.560% | +0.065% | 6.82% | -15.12% | 2.00 | 0.098 | 3/3 | 0.350% | 1.000% | 5D | 0 (PASS) |
| `WASHOUT_LARGE_MID` | 172 | +0.133% | -0.347% | 5.39% | -9.24% | -0.36 | -7.517 | 3/3 | 0.350% | 1.000% | 5D | 0 (PASS) |
| `RS20_LARGE_CAP` | 722 | -0.644% | -0.983% | 34.75% | -19.28% | -2.92 | -1.0 | 3/3 | 0.350% | 1.000% | 5D | 0 (PASS) |
| `TOM_LARGE_CAP` | 132 | +0.038% | -0.351% | 3.75% | -6.02% | 0.56 | 0.0 | 3/3 | 0.350% | 1.000% | 5D | 0 (PASS) |

## W4 — 200-Seed Multi-Control Randomization & Date-Clustered Block Bootstrap

*(Placebo standardized distance is strictly non-inferential; formal uncertainty comes from Newey-West HAC, 1,000-resample date-clustered block bootstrap, and empirical 200-seed randomization p-values with resolution `1/201 = 0.00498`.)*

| Candidate (Risk Envelope V1) | Cand Net | Broad 200-Seed (emp p) | Same-Date EW Net | Stock Selection Alpha | Timing vs Broad | Sec/Liq 200-Seed (emp p) | Identical Stop/Tgt 200-Seed (emp p) | Block-Boot 95% CI (p) |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `VARIANT_B_15M_VWAP` | **+0.560%** | -0.571% (`p=0.0050`) | -0.719% | **+1.279%** | -0.147% | -0.389% (`p=0.0050`) | -0.674% (`p=0.0050`) | [+0.122%, +0.981%] (`p=0.0080`) |
| `WASHOUT_LARGE_MID` | **+0.133%** | -0.533% (`p=0.0100`) | -0.251% | **+0.384%** | +0.283% | -0.512% (`p=0.0299`) | -0.583% (`p=0.0249`) | [-0.726%, +1.062%] (`p=0.3457`) |
| `RS20_LARGE_CAP` | **-0.644%** | -0.479% (`p=0.8955`) | -0.516% | **-0.128%** | -0.038% | -0.371% (`p=0.9900`) | -0.567% (`p=0.7363`) | [-1.033%, -0.254%] (`p=1.0000`) |
| `TOM_LARGE_CAP` | **+0.038%** | -0.500% (`p=0.0647`) | -0.270% | **+0.308%** | +0.230% | -0.100% (`p=0.3284`) | -0.586% (`p=0.0398`) | [-0.916%, +1.026%] (`p=0.4535`) |

## W2 & W4 Forensic Root Causes Resolved

1. **Why Upstox 1D friction was `3.14%–3.37%` and why `YESBANK` (`-60.61%`), `MAHABANK` (`-33.96%`), `IFCI` (`-30.50%`), and `IDEA` (`-28.72%`) appeared in worst trades:** Legacy `backtest_engine.py` lacked a minimum order notional floor (`min_order_notional_inr`). When T+1 settlement temporarily locked cash, the simulator executed `₹18–₹59` residual dust orders (e.g., `1` share of `YESBANK` at `₹27.25` paying `₹15.34` DP = `56.6%` friction!). Enforcing `min_order_notional_inr = ₹10,000` eliminates `100%` of dust orders and lowers Upstox 1D equal-weighted friction from **`3.3659%`** to **`0.8211%`** (value-weighted **`0.7664%`**).
2. **Why `avg_holding_sessions` reached `5.01–5.03`:** Legacy `backtest_engine.py` deferred exiting positions on locked circuit days (`84` historical trades across `TATAINVEST`, `PAYTM`, `SCHNEIDER`, `NBCC`, `TARIL`, `RPOWER`, `IFCI`, `IREDA` drifted to `6–9` sessions). Strict `strict_max_hold_enforcement=True` now guarantees `0` trades exceed `5` NSE sessions via conservative Day-5 forced liquidation (`CIRCUIT_LOCKED_FORCED_EXIT_D5`, `-2%` haircut).
3. **Why E2.2 had `-40.12%` and `-65.24%` worst trades:** `55` out of `19,847` 15m-vs-daily open pairs (`0.28%`, strictly on **`HEGAM` (33), `TMPV` (11), `VEDL` (11)**; `P50/P95/P99 = 0.0%`, `P99.9/Max = 180.10%`) had unadjusted 15m bars against corporate-action-adjusted daily bars before the `>2%` guard was added. Under E2.6, Variant B cleanly excludes these mismatches and has **`0`** phantom corporate-action losses (worst trade: **`-15.12%`**).
4. **Why E2 trade partitions had `175` vs `115 + 40 = 155`:** The `20` trades sat inside the `5`-entry-date purge embargo between IS and OOS (`115 + 20 + 40 = 175`). Both engines now persist `trades_is`, `trades_purge_embargo`, `trades_oos`, and `partition_reconciles_100_pct = True`.
5. **Why E2.4 `Δ excess` exceeded `Δ net` by `+0.22%`:** E1 parents were scored against E1's 1-seed placebo (`-0.1004%`) while E2.4 children were scored against E2's 20-seed placebo (`-0.3222%`). Unified re-scoring against ONE placebo (`-0.3222%`) makes `Δ excess == Δ net` to `0.0000%` across all E2.4 runs.
6. **Mutually exclusive loss attribution rebuilt:** All `121` swing experiments now assign EXACTLY ONE primary cause per losing trade (`100%` sum to `total_losing_pnl_inr`), separating non-additive secondary tags and deduplicating repeated trades (`17200` raw rows → `10554` unique losing trades).

## Explicit Remaining Data-Coverage Limitations (Prerequisites for Phase E3)

1. **Partial 15m Coverage (`PARTIAL_INTRADAY_15M_SUBSET`):** Only **`65 / 493` (`13.2%`)** of discovery symbols have `>= 120` sessions of 15m data (`418 / 493` have at least 1 session). Variant B must be replicated after full 493-symbol 15m backfill.
2. **PIT Coverage Gaps:** `4/10` indices are source-verified `761/761`, `4/10` are circular-reconstructed `761/761`, `NIFTY_NEXT_50` has `116` unreconciled sessions, `NIFTY_METAL` has `344` unreconciled sessions, and `11 / 120` removed historical constituents lack recovered OHLCV.
3. **Slippage Tier Calibration Pending:** Research tiers (`5 / 12.5 / 25 bps` per side) remain research assumptions until calibrated against 60 forward paper sessions and real broker contract notes.