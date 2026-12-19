# Phase E3.0 — Pre-Registered Replication, Data Readiness & Independent Skeptic Report

> **Trading Edge Verdict:** **`NO_VALIDATED_SWING_TRADING_EDGE`** (`0` strategies promoted; paper-only; sealed holdout `2026-07-01..2026-12-18` = **`0` uses**)  
> **Trial Ledger Accounting:** Advanced honestly from **`725` → `738`** (`+13` newly logged `ENFORCED_SWING_RISK_ENVELOPE_V1` & E3.0 replication trials; `0` off-ledger reruns, `0` deleted)

## 1. Hypothesis Readiness & Terminal Status Summary

| Hypothesis | Terminal Status | Policy Lane | Verified Reason |
|---|---|---|---|
| **`E3-H1`** — Variant B (15m VWAP Acceptance) Full-Universe Replication | **`DATA_BLOCKED`** | `CORE_5D_LONG_ONLY` | Full 493-symbol 15m replication is DATA_BLOCKED: only 65/493 (13.2%) symbols have >=120 contiguous sessions (NIFTY_50/BANK/IT from 2025-12-01), while 353/418 non-core symbols have sparse 31.1%-contiguity 15m bars downloaded strictly +-5 sessions around historical qualifying v3.0 signals (`intraday_backfill.py` selection bias!). Even on restricted 15m subsets, Variant B fails OOS/IS, NW t>=3.0, BH-FDR, and DSR gates. |
| **`E3-H2`** — Breadth Washout (<25%) + Strict Causal 15:30 IST India VIX Exhaustion | **`DATA_BLOCKED`** | `CORE_5D_LONG_ONLY` | Strictly DATA_BLOCKED without relaxing prerequisites: requires 10Y source-verified PIT (circular recon excluded), >=30 independent washout episodes (gap >=10 sessions), and >=100 unique washout entry dates. Current 3.1Y PostgreSQL warehouse contains only 13 independent washout episodes and 1 joint washout + strict-VIX date (['2026-03-17']). |
| **`E3-H3`** — Delivery Absorption (>=1.5x) + 5D/20D Range Compression (<=0.65) + Large-Cap + Anti-Chase Gap Cap | **`REJECTED`** | `EXPERIMENTAL_QUARANTINED` | Executed across 3.1Y (493 discovery universe, Large-Cap 5 bps) under ENFORCED_SWING_RISK_ENVELOPE_V1. Zerodha CNC: n=460, Net=-0.460%, Costx2=-0.857%, NW t=-2.13, Gates=1/11 (REJECTED_NO_EDGE). Upstox CNC: n=459, Net=-0.691%, Costx2=-1.389%, NW t=-3.097, Gates=1/11 (REJECTED_NO_EDGE). |

## 2. Critical Discovery — 15m Selection-Bias Provenance (`intraday_backfill.py` vs `intraday_data.py`)

- **Non-Core `353 / 418` symbols (`2024-08..2025-11`, median contiguity `31.1%`):** Populated by `backend/app/services/nse_swing/intraday_backfill.py` covering `[t-5, t+5]` **only around historical qualifying `v3.0` daily signals**. Comparing any 15m run on these 418 symbols against an unrestricted 493-stock broad placebo introduces selection bias.
- **Unselected Contiguous Liquid Core (`65 / 493 = 13.2%`, `NIFTY_50 + NIFTY_BANK + NIFTY_IT`, `2025-12-01..2026-06-30`):** Populated contiguously regardless of signals by `backend/app/quant_research/intraday_data.py` (median contiguity **`1.0`**).

## 3. Head-to-Head Variant A (`09:15 Open`) vs Variant B (`15m VWAP`) on Identical Candidate-Days (`ENFORCED_SWING_RISK_ENVELOPE_V1`, 15m-Restricted Placebos)

| Lens | Broker | Var A (Trades / Net / Cost×2 / NW t / OOS:IS) | Var B (Trades / Net / Cost×2 / NW t / OOS:IS) | Δ (B − A) Net | B Delay / vs Open | B vs 15m-Restricted Stop/Tgt 200s p | B Block-Boot 95% CI |
|---|---|---|---|---:|---|---:|---|
| `LENS1_418_SIGNAL_SUBSET` | `ZERODHA` | 463 / +0.398% / -0.103% / t=1.34 / -0.23 | 422 / **+0.554%** / +0.060% / t=1.93 / 0.031 | **+0.157%** | 48m / +27.8bp | `p=0.3085` | [+0.12%, +0.99%] |
| `LENS1_418_SIGNAL_SUBSET` | `UPSTOX` | 463 / +0.209% / -0.565% / t=0.71 / -0.69 | 422 / **+0.373%** / -0.372% / t=1.31 / -0.203 | **+0.163%** | 48m / +27.8bp | `p=0.2836` | [-0.07%, +0.80%] |
| `LENS2_65_CONTIGUOUS_CORE` | `ZERODHA` | 122 / -0.680% / -1.069% / t=-2.09 / 0.123 | 115 / **-0.532%** / -0.924% / t=-1.30 / 0.189 | **+0.148%** | 52m / +12.6bp | `p=0.4428` | [-1.21%, +0.21%] |
| `LENS2_65_CONTIGUOUS_CORE` | `UPSTOX` | 122 / -0.893% / -1.512% / t=-2.68 / 0.287 | 115 / **-0.742%** / -1.357% / t=-1.90 / 0.38 | **+0.151%** | 52m / +12.6bp | `p=0.4677` | [-1.42%, +0.01%] |

## 4. `E3-H3` (`EXPERIMENTAL_QUARANTINED`) — Delivery `>=1.5x` + 5D/20D Compression `<=0.65` + Large-Cap + Open Gap `[-1.5%, +1.0%]`

| Broker Profile | Trades (IS / Purge / OOS) | Gross / Net / Cost×2 | Net PF | Max DD | Worst | NW t (BH-FDR q) | DSR | OOS/IS | Stop/Tgt 200s p | Block-Boot 95% CI | Gates | Skeptic |
|---|---:|---|---:|---:|---:|---|---:|---:|---:|---|---|---|
| `ZERODHA` | 460 (304/4/152) | -0.079% / **-0.460%** / -0.857% | 0.785 | 21.33% | -7.45% | -2.13 (`q=1.0`) | 0.0 | -1.0 | `p=0.2786` | [-0.83%, -0.05%] | 1/11 (`REJECTED_NO_EDGE`) | **`REJECTED`** |
| `UPSTOX` | 459 (303/4/152) | -0.084% / **-0.691%** / -1.389% | 0.705 | 27.63% | -7.72% | -3.10 (`q=1.0`) | 0.0 | -1.0 | `p=0.3682` | [-1.09%, -0.26%] | 1/11 (`REJECTED_NO_EDGE`) | **`REJECTED`** |

## 5. Execution & Tail-Risk Honesty Controls (Zero Synthetic Day-5 Circuit Fills)

- **Planned vs Realized Risk Strictly Separated:** Every run reports `planned_stop_distance_risk` (`<=0.35%` target / `<=0.50%` hard / `<=1.00%` aggregate) separately from `realized_tail_and_gap_risk` (`gap_risk_exceedances_count`, `trades_exceeding_hard_0_50pct_equity_loss_count`, `P95/P99/Max` equity loss).
- **Zero Synthetic Circuit Fills:** All `CIRCUIT_LOCKED_FORCED_EXIT_D5` (`-2%` haircut) logic was removed from `backtest_engine.py`, `swing_entry_engine.py`, and `placebo_engine.py`. Locked exits are now recorded as `CIRCUIT_LOCKED_ORDER_UNFILLED`, carried to the first executable non-circuit Open (`CIRCUIT_DELAYED_ACTUAL_OPEN_EXIT`), flagged `excluded_from_pass_fail_hold_metric = True`, or marked unresolved at actual last price.
- **Broker Separation & Slippage Disclosure:** Zerodha CNC and Upstox CNC remain strictly separate; `5 / 12.5 / 25 bps` slippage tiers remain explicitly labeled `UNVERIFIED_RESEARCH_ASSUMPTION` until 60-session forward paper & contract-note calibration.