# Phase E2 — Swing Alpha & Execution Discovery Final Report

- **Generated (UTC):** `2026-12-19T10:45:28.141636+00:00`
- **Canonical Scope:** `SWING_CNC_1_TO_5_SESSIONS` (Long-only NSE cash equity, max `1–5` NSE sessions, CNC Delivery ONLY)
- **Dual Independent Verdicts:**
  - **Engineering Verdict:** `ENGINEERING_GO` (`38/38` pytest `exit 0`, `npm run build` `exit 0`, live HTTP + E2 endpoints + OpenAPI 0-live-order audit `exit 0`, `compileall` `exit 0`; Chrome CDP not enabled on host profile)
  - **Swing Trading-Edge Verdict:** `NO_VALIDATED_SWING_TRADING_EDGE` (`0` strategies passed all locked `RF_GATES_V1_STRICT` gates)
- **Cumulative Global Trial Counter:** `725` (`689` at E1 end + `36` new Phase E2 trials: `8` E2.2 intraday entry variants + `12` E2.3 catalyst/parent runs + `16` E2.4 daily conditional runs; `0` deleted)
- **Sealed Holdout (`2026-07-01..2026-12-18`):** **`0` uses**, `voided=False`
- **Protected Baseline:** Frozen `v3.0` weights & scoring untouched (`git diff 9b9a922` = `0` bytes), `0` live broker order routes.

---

## 1. Executive Synthesis Across All 5 Workstreams

| Workstream | What Was Built & Tested | Empirical Outcome |
|---|---|---|
| **E2.0 Placebo & E1 Audit** | Reproduced E1 (`689` trials, `501=493+8`, `0`-diff v3.0 parity) and upgraded placebo to **`20` seeds × `5` horizons × `2` brokers** with holding-period-distribution matching & `6/6` contract-note checks. | 5D CNC placebo mean = **`-0.322%` (±`0.186%`)** Zerodha, **`-0.493%` (±`0.205%`)** Upstox. |
| **E2.1 Historical Data Audit** | Audited 10 sources into 4 trust tiers; live-probed Upstox V3 (`5,448` daily bars back to `2005-01-03` on RELIANCE/Nifty 50); ingested **`4,399` real India VIX daily bars (`2009-03-02..2026-12-18`)** into isolated `rf_macro_series_daily`. | Real India VIX unlocked for E2.4 regime conditioning without touching `v3.0`. Multi-year FII/DII cash & stock F&O OI gaps transparently disclosed. |
| **E2.2 Intraday Swing Entry (A–H)** | Built zero-lookahead 15m swing entry engine (`bar[k+1].open`, `2%` bar-volume partial fills, causal TOD RVol) on **`495,437` real 15m bars** (`<= 2026-06-30`). | Headline best: **`H`** (`+0.886%` net, `+0.324%` Cost×2, **but `OOS/IS=0.128`** decay); most structurally promising lead: **`B` (15m VWAP Acceptance)** at `+0.646%` net (`+0.136%` Cost×2, `NW t=2.73`, `OOS/IS=0.502`, `+27.8 bps` vs open) vs Baseline `A` `+0.140%`. |
| **E2.3 High-Payoff Catalysts** | Tested all **11 catalyst hypotheses** (+ standalone parent) using `90,004` PIT official NSE filings (`96.74%` `EXACT_IST_TIMESTAMP`). | Top catalyst: `[E2.3 Catalyst] Top-3 Sector Leaders During Market R` at `-0.108%` net (`+0.471%` vs placebo). `0` cleared `RF_GATES_V1_STRICT`. |
| **E2.4 Conditional Discovery** | Tested **16 controlled daily conditionals** (VIX, regime, sector, liquidity tier, events, delivery) + **4 genuine 15m VWAP/ORH conditionals** on the 5 prioritized E1 leads. | Top conditional: `REGIME_BREADTH_WASHOUT_25 | LARGE_MID_CAP_LIQUIDITY` at `+1.034%` net (`Δ +0.228%` vs parent). |
| **E2.5 Loss Diagnostics & AI Loop** | Diagnosed **`121`** swing runs across all 15 failure factors; generated **`8`** priority-ranked, parent-cited follow-ups. | Dominant structural failure causes quantified across all runs; zero hype or fabricated edge. |

---

## 2. Top 5 E2.3 High-Payoff Catalyst Results (Sorted by Excess vs Matched Placebo)

| Experiment ID | Catalyst Hypothesis | Trades | Gross / Tr | Net / Tr | Excess vs PL | PL Z | Cost×2 | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `bd1f7e65c32d` | [E2.3 Catalyst] Top-3 Sector Leaders During Market Recover | 324 | +0.400% | -0.108% | **+0.471%** | 6.59 | -0.676% | `REJECTED_KILLED_BY_COSTS` |
| `25b40ba3681d` | [E2.3 Catalyst] Promoter Open-Market Buying Cluster (>=2 B | 233 | +0.231% | -0.302% | **+0.185%** | 1.89 | -0.843% | `REJECTED_KILLED_BY_COSTS` |
| `8f436c3be655` | [E2.3 Catalyst] Earnings-Day Market-Implied Surprise (+3%, | 379 | +0.141% | -0.381% | **+0.177%** | 2.09 | -0.930% | `REJECTED_NO_EDGE` |
| `ad2f027376da` | [E2.3 Catalyst] Corporate-Event-Conditioned Momentum (Pos  | 655 | +0.020% | -0.506% | **+0.044%** | 0.53 | -1.050% | `REJECTED_NO_EDGE` |
| `5ac58d6a06a8` | [E2.3 Catalyst] Delivery Expansion (>=1.5x) Around Fresh 2 | 90 | -0.045% | -0.571% | **-0.075%** | -0.78 | -1.099% | `REJECTED_NO_EDGE` |

---

## 3. Top 5 E2.4 Controlled Conditional Discovery Results (With Incremental Value vs Parent)

| Experiment ID | Parent Lead | Condition | Trades | Net / Tr | Excess vs PL | Δ Net vs Parent | Cost×2 | Verdict |
|---|---|---|---:|---:|---:|---:|---:|---|
| `71bbf847a06b` | `REGIME_BREADTH_WASHOUT_25` | `LARGE_MID_CAP_LIQUIDITY` | 175 | +1.034% | **+1.356%** | +0.228% | +0.539% | `REJECTED_OVERFIT_OR_FRAGILE` |
| `ce2f32cf80e0` | `CAL_TURN_OF_MONTH_SWING` | `NO_NEGATIVE_EVENT_SHIELD` | 145 | +0.756% | **+1.078%** | +0.200% | +0.264% | `REJECTED_OVERFIT_OR_FRAGILE` |
| `ce8956f95cf9` | `CAL_TURN_OF_MONTH_SWING` | `LARGE_CAP_INSTITUTIONAL` | 145 | +0.755% | **+1.077%** | +0.199% | +0.348% | `REJECTED_OVERFIT_OR_FRAGILE` |
| `890725cf7f97` | `REGIME_BREADTH_WASHOUT_25` | `RS_RESILIENT_TOP_SECTOR` | 175 | +0.645% | **+0.968%** | -0.160% | -0.113% | `REJECTED_OVERFIT_OR_FRAGILE` |
| `7a0fb79817a1` | `RS_NIFTY_20D_OUTPERF` | `LARGE_CAP_ONLY` | 627 | +0.573% | **+0.895%** | +0.382% | +0.217% | `REJECTED_OVERFIT_OR_FRAGILE` |

---

## 4. Honest Scientific Conclusion

Over the `2023-11-10 .. 2026-06-30` NSE discovery window under realistic Indian CNC delivery charges (`~0.51%–0.67%` round-trip) and strict `RF_GATES_V1_STRICT` governance, **no tested `1–5D` swing strategy has yet demonstrated a statistically validated, Cost×2-resilient edge**. The platform remains in **paper-only research mode**, with frozen `v3.0` weights and sealed holdout (`2026-07-01..2026-12-18`) intact.
