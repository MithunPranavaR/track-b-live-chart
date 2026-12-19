# Phase E2.5 — Prioritized AI Researcher Backlog & 10-Dimension Independent Skeptic Audit

- **Generated (UTC):** `2026-12-19T10:45:28.141636+00:00`
- **Anti-Spam Discipline:** AI Researcher is capped to high-signal proposals ranked by `(economic_rationale + data_readiness + incremental_info_gain)`, strictly referencing existing `parent_experiment_id`s and E2.5 loss attribution. New proposals added in E2.5: **`8`** (duplicates skipped: `8`).

---

## 1. Independent Skeptic Audit of Top-15 In-Scope Swing Experiments (Sorted by Excess vs Placebo)

| Experiment ID | Kind | Strategy | Trades | Net / Tr | Excess vs PL | PL Z | Cost×2 | Skeptic Verdict | Primary Skeptic Challenge |
|---|---|---|---:|---:|---:|---:|---:|---|---|
| `c0f044c759e3` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry H] ORH Breakout + Market Breadth Confirm | 425 | +0.886% | +1.469% | 19.58 | +0.324% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `71bbf847a06b` | `E2_CONDITIONAL_DISCOVERY` | [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | Large & Mid- | 175 | +1.034% | +1.356% | 7.29 | +0.539% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `a1df16414a59` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry B] Confirmed 15m VWAP Acceptance (<=5D Z | 598 | +0.646% | +1.240% | 16.84 | +0.136% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `91525bbe0d75` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry G] ORH Breakout + Top-3 Sector RS Confir | 436 | +0.555% | +1.132% | 14.53 | +0.044% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `ce2f32cf80e0` | `E2_CONDITIONAL_DISCOVERY` | [E2.4 Cond] CAL_TURN_OF_MONTH_SWING | Turn-of-Month  | 145 | +0.756% | +1.078% | 5.80 | +0.264% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `ce8956f95cf9` | `E2_CONDITIONAL_DISCOVERY` | [E2.4 Cond] CAL_TURN_OF_MONTH_SWING | Turn-of-Month  | 145 | +0.755% | +1.077% | 5.79 | +0.348% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `28efa0461934` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry D] First-Hour Breakout Confirmation (> 0 | 538 | +0.499% | +1.065% | 13.45 | +0.067% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `662e9027ca3a` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry C] Confirmed 15m Opening-Range High (ORH | 562 | +0.459% | +1.039% | 13.17 | +0.022% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `890725cf7f97` | `E2_CONDITIONAL_DISCOVERY` | [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | Top-3 Sector | 175 | +0.645% | +0.968% | 5.20 | -0.113% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `a06dfdd65557` | `STAGE1_SINGLE_SIGNAL` | [Swing S1] Market Regime Gate: Oversold Breadth Wash | 175 | +0.806% | +0.906% | — | +0.319% | `REJECTED` | `—` |
| `7a0fb79817a1` | `E2_CONDITIONAL_DISCOVERY` | [E2.4 Cond] RS_NIFTY_20D_OUTPERF | 20D RS Large-Cap  | 627 | +0.573% | +0.895% | 4.81 | +0.217% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `9c51bfcd67a8` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry E] Confirmed 1-Hour Close Breakout (> Pr | 531 | +0.319% | +0.893% | 11.28 | -0.181% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `c43abd85ec35` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry F] ORH Breakout + TOD-Adjusted Relative  | 514 | +0.192% | +0.758% | 9.47 | -0.221% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `e4707e2ee1de` | `E2_SWING_ENTRY_EXECUTION` | [E2.2 Entry A] T+1 Regular Opening Price (09:15 Open | 643 | +0.140% | +0.753% | 10.51 | -0.365% | `REJECTED` | `SURVIVORSHIP_UPPER_BOUND: 11 historically removed/delisted constituents lac` |
| `a2ca72daf500` | `STAGE1_SINGLE_SIGNAL` | [Swing S1] Turn-of-Month Seasonal Window (>50 EMA, 5 | 145 | +0.556% | +0.656% | — | +0.070% | `REJECTED` | `—` |

---

## 2. Prioritized Quality-Ranked Swing Research Backlog (100% `<= 5D` CNC)

### 1. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.2 Entry H] ORH Breakout + Market Breadth Confirmati (`Priority 94.7/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `c0f044c759e3437882ef896db8ec6787`
- **Hypothesis:** Parent experiment c0f044c759 achieved +0.89% net (+1.47% vs matched placebo, n=425), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, LATE_ENTRY, FAILED_VOLUME_CONFIRMATION). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (c0f044c759) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 2. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | Large & Mid-Cap (`Priority 93.6/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `71bbf847a06b4647a1769cf3a358f2ef`
- **Hypothesis:** Parent experiment 71bbf847a0 achieved +1.03% net (+1.36% vs matched placebo, n=175), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, WRONG_MARKET_REGIME, FAILED_VOLUME_CONFIRMATION). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (71bbf847a0) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 3. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.2 Entry B] Confirmed 15m VWAP Acceptance (<=5D ZERO (`Priority 92.4/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `a1df16414a594c62888c4e290d447293`
- **Hypothesis:** Parent experiment a1df16414a achieved +0.65% net (+1.24% vs matched placebo, n=598), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, FALSE_BREAKOUT, FAILED_VOLUME_CONFIRMATION). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (a1df16414a) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 4. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.2 Entry G] ORH Breakout + Top-3 Sector RS Confirmat (`Priority 91.3/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `91525bbe0d754142b6d0945e5ddd7a40`
- **Hypothesis:** Parent experiment 91525bbe0d achieved +0.55% net (+1.13% vs matched placebo, n=436), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, LATE_ENTRY, FALSE_BREAKOUT). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (91525bbe0d) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 5. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.4 Cond] CAL_TURN_OF_MONTH_SWING | Turn-of-Month Lar (`Priority 90.8/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `ce8956f95cf94fb7a4dccbd8c48e98b7`
- **Hypothesis:** Parent experiment ce8956f95c achieved +0.76% net (+1.08% vs matched placebo, n=145), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, FALSE_BREAKOUT, FAILED_VOLUME_CONFIRMATION). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (ce8956f95c) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 6. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.4 Cond] CAL_TURN_OF_MONTH_SWING | Turn-of-Month + N (`Priority 90.8/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `ce2f32cf80e04ca38a9f5bc820349197`
- **Hypothesis:** Parent experiment ce2f32cf80 achieved +0.76% net (+1.08% vs matched placebo, n=145), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, FALSE_BREAKOUT, FAILED_VOLUME_CONFIRMATION). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (ce2f32cf80) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 7. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.2 Entry D] First-Hour Breakout Confirmation (> 09:1 (`Priority 90.7/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `28efa04619344004b0cf8ffa1e60c0ec`
- **Hypothesis:** Parent experiment 28efa04619 achieved +0.50% net (+1.07% vs matched placebo, n=538), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, LATE_ENTRY, FALSE_BREAKOUT). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (28efa04619) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 8. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.2 Entry C] Confirmed 15m Opening-Range High (ORH) B (`Priority 90.4/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `662e9027ca3a459bbb16f7da06baef33`
- **Hypothesis:** Parent experiment 662e9027ca achieved +0.46% net (+1.04% vs matched placebo, n=562), with primary drag from STRUCTURAL_STOP_HIT (top-3: STRUCTURAL_STOP_HIT, LATE_ENTRY, FALSE_BREAKOUT). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (662e9027ca) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 9. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | Top-3 Sector RS (`Priority 89.7/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `890725cf7f974b6d9c0a314ffac4ceee`
- **Hypothesis:** Parent experiment 890725cf7f achieved +0.65% net (+0.97% vs matched placebo, n=175), with primary drag from WRONG_MARKET_REGIME (top-3: WRONG_MARKET_REGIME, FAILED_VOLUME_CONFIRMATION, POSITION_OVERLAP). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (890725cf7f) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 10. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [Swing S1] Market Regime Gate: Oversold Breadth Washout (`Priority 89.1/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `a06dfdd655574cf4b37876e6435ee610`
- **Hypothesis:** Parent experiment a06dfdd655 achieved +0.81% net (+0.91% vs matched placebo, n=175), with primary drag from WRONG_MARKET_REGIME (top-3: WRONG_MARKET_REGIME, FAILED_VOLUME_CONFIRMATION, FALSE_BREAKOUT). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (a06dfdd655) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 11. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.4 Cond] RS_NIFTY_20D_OUTPERF | 20D RS Large-Cap Onl (`Priority 89.0/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `7a0fb79817a1465aadf9020787019ddb`
- **Hypothesis:** Parent experiment 7a0fb79817 achieved +0.57% net (+0.90% vs matched placebo, n=627), with primary drag from FAILED_VOLUME_CONFIRMATION (top-3: FAILED_VOLUME_CONFIRMATION, FALSE_BREAKOUT, INSUFFICIENT_HOLDING_TIME). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (7a0fb79817) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

### 12. [P1 Lead <=5D] Large/Mid-Cap + VIX Stabilization Filter on [E2.2 Entry E] Confirmed 1-Hour Close Breakout (> Prior (`Priority 88.9/100` · `READY` · `<= 5D CNC`)
- **Parent Experiment ID:** `9c51bfcd67a84085a4b7ff34f15dfa4a`
- **Hypothesis:** Parent experiment 9c51bfcd67 achieved +0.32% net (+0.89% vs matched placebo, n=531), with primary drag from LATE_ENTRY (top-3: LATE_ENTRY, STRUCTURAL_STOP_HIT, FALSE_BREAKOUT). Restricting fills to LARGE_CAP/MID_CAP (5–12.5 bps slippage vs 25 bps small-cap) while India VIX is declining from its 5D peak may lift net expectancy above Cost×2 without exceeding 5 sessions.
- **Entry:** Parent signal (9c51bfcd67) + ADV >= Rs 25 Cr (Large/Mid cap) + India VIX < 5D max VIX.
- **Exit:** Mandatory <= 5 session CNC exit, -4.0% hard stop, +6.5% target.

