# Phase E2.2 — Genuine Intraday-Confirmed Swing Entry Discovery Report (Variants A–H)

- **Generated (UTC):** `2026-12-19T10:45:28.141636+00:00`
- **Canonical Profile:** `SWING_CNC_1_TO_5_SESSIONS` (Long-only NSE cash equity · CNC Delivery ONLY · Max 5 sessions · Zero MIS / Zero same-day-only exits)
- **Genuine Historical 15m Dataset:** `495,437` real 15-minute bars across `418` symbols & `430` sessions (`2024-08-26..2026-06-30`, strictly `<= 2026-06-30` discovery window, `pit_qualification = PARTIAL_INTRADAY_15M_SUBSET`).
- **Forensic Parity Audit:** Across `19,847` `(symbol, date)` 15m-vs-daily pairs, median open-price diff = **`0.0000%`**; `0` corporate-action-mismatched trades entered Variants A–H (`>2%` open-basis guard added permanently to `swing_entry_engine.py`).
- **Zero-Lookahead Fill Rule:** Every confirmation condition (`B..H`) is evaluated strictly on completed 15m bar `k` (cutoff `14:30` IST); fill price is strictly **`bar[k+1].open`** + liquidity-tier slippage, capped at `<= 2%` of bar `k+1` traded value (partial fills tracked).
- **Daily Candidate Pool (`SWING_RS_COMP_DELIV_WASHOUT_POOL`):** Identical T-close swing candidates tested apples-to-apples across all 8 variants (`A..H`).

---

## 1. Complete 15-Metric Entry Variant Comparison (Zerodha CNC, `-3.5%` Stop / `+5.5%` Target / `5D` Cap)

| Var | Entry Confirmation Method | Cands | Filled (Prob%) | Partial / Unfilled | Avg Delay | Price vs Open | 1D / 3D / 5D Net | MFE / MAE | Net Exp | Excess vs PL | Cost×2 | NW t | OOS/IS | PF | Win% / Payoff | Port Ret / Max DD |
|---|---|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|---|---|
| **`A`** | T+1 Regular Opening Price (09:15 Open) | 10461 | 643 (100.0%) | 0 / 0 | 0m | +0.0bp | -0.03% / +0.59% / +0.94% | +4.65% / -3.24% | **+0.140%** | **+0.753%** | -0.365% | 0.51 | 0.81 | 1.06 | 53.6% / 0.92 | +11.73% / 18.2% |
| **`B`** | Confirmed 15m VWAP Acceptance | 10461 | 598 (92.9%) | 6 / 747 | 48m | +27.8bp | -0.05% / +0.57% / +0.93% | +4.68% / -3.14% | **+0.646%** | **+1.240%** | +0.136% | 2.73 | 0.50 | 1.33 | 56.0% / 1.09 | +59.13% / 10.2% |
| **`C`** | Confirmed 15m Opening-Range High (ORH) Breakout | 10461 | 562 (50.9%) | 2 / 5140 | 96m | +127.4bp | -0.06% / +0.72% / +1.12% | +4.40% / -3.58% | **+0.459%** | **+1.039%** | +0.022% | 1.90 | 0.24 | 1.27 | 52.3% / 1.16 | +43.95% / 17.7% |
| **`D`** | First-Hour Breakout Confirmation (> 09:15-10:15 High) | 10461 | 538 (37.9%) | 2 / 6497 | 148m | +158.5bp | -0.10% / +0.67% / +1.07% | +4.37% / -3.75% | **+0.499%** | **+1.065%** | +0.067% | 1.92 | -0.01 | 1.24 | 54.3% / 1.09 | +37.92% / 17.1% |
| **`E`** | Confirmed 1-Hour Close Breakout (> Prior High & VWAP) | 10461 | 531 (36.0%) | 3 / 6695 | 116m | +156.6bp | -0.22% / +0.46% / +0.95% | +4.60% / -3.95% | **+0.319%** | **+0.893%** | -0.181% | 1.01 | -0.17 | 1.10 | 53.7% / 1.01 | +16.60% / 35.1% |
| **`F`** | ORH Breakout + TOD-Adjusted Relative Volume (>= 1.5x) | 10461 | 514 (38.1%) | 1 / 6478 | 113m | +148.2bp | -0.22% / +0.30% / +0.55% | +4.33% / -3.69% | **+0.192%** | **+0.758%** | -0.221% | 0.76 | -0.07 | 1.09 | 48.8% / 1.16 | +11.77% / 19.6% |
| **`G`** | ORH Breakout + Top-3 Sector RS Confirmation | 10461 | 436 (14.1%) | 2 / 8982 | 96m | +136.0bp | -0.16% / +0.68% / +1.02% | +4.39% / -3.44% | **+0.555%** | **+1.132%** | +0.044% | 2.13 | 0.22 | 1.33 | 50.2% / 1.33 | +39.08% / 11.4% |
| **`H`** | ORH Breakout + Market Breadth Confirmation | 10461 | 425 (35.9%) | 2 / 6703 | 95m | +130.7bp | -0.06% / +0.72% / +1.16% | +4.65% / -3.29% | **+0.886%** | **+1.469%** | +0.324% | 3.44 | 0.13 | 1.52 | 56.2% / 1.24 | +63.21% / 12.7% |

---

## 2. Execution Costs, Experiment IDs & Independent Skeptic Audit

| Var | Experiment ID | Total Slippage | Total CNC Charges | Skeptic Verdict | Locked Gate Verdict |
|---|---|---:|---:|---|---|
| `A` | `e4707e2ee1de` | ₹56,525 | ₹69,330 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |
| `B` | `a1df16414a59` | ₹65,507 | ₹80,009 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |
| `C` | `662e9027ca3a` | ₹56,666 | ₹72,063 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |
| `D` | `28efa0461934` | ₹54,989 | ₹69,246 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |
| `E` | `9c51bfcd67a8` | ₹53,808 | ₹64,526 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |
| `F` | `c43abd85ec35` | ₹44,280 | ₹57,158 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |
| `G` | `91525bbe0d75` | ₹45,496 | ₹56,188 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |
| `H` | `c0f044c759e3` | ₹48,949 | ₹60,062 | `REJECTED` | `REJECTED_OVERFIT_OR_FRAGILE` |

---

## 3. Forensic Empirical Entry Execution Finding (No Over-Claiming!)

- **Baseline `A` (`T+1` Open):** Net expectancy `+0.140%`, Cost×2 `-0.365%`, NW `t = 0.51`, OOS/IS = `0.81`.
- **Headline Winner `H` (ORH + Market Breadth):** Net expectancy `+0.886%`, Cost×2 `+0.324%`, NW `t = 3.44` — **BUT OOS/IS Ratio collapsed to `0.13`** (87% decay out-of-sample!), demonstrating why `RF_GATES_V1_STRICT` rightly rejected it as `REJECTED_OVERFIT_OR_FRAGILE`!
- **Most Structurally Promising Execution Lead — Variant `B` (Confirmed 15m VWAP Acceptance):** Net expectancy `+0.646%` (`+0.507%` improvement over Baseline `A` on identical candidates!), Cost×2 `+0.136%`, NW `t = 2.73`, OOS/IS = `0.50`, paying only **`+27.8 bps`** above open (vs `+127–159 bps` for ORH/1H breakouts) with `10.2%` Max DD! Still `REJECTED_OVERFIT_OR_FRAGILE` (`OOS/IS < 0.60`, `NW t < 3.0`, `DSR < 0.95`, uneven 65-symbol 12M 15m depth) — warrants top priority once uniform 15m bars are synced across all 493 symbols!
