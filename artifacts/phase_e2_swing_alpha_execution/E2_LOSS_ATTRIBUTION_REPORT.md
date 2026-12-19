# Phase E2.5 — 15-Factor Loss Attribution & Execution Cost Forensics Report

- **Generated (UTC):** `2026-12-19T10:45:28.141636+00:00`
- **In-Scope Swing Experiments Diagnosed (E1 + E2):** `121`
- **Indian Broker Contract-Note Audit (`Zerodha` & `Upstox` CNC):** `6 / 6` exact statutory verification passed (`STT 0.1%` both sides, `Stamp 0.015%` buy, `NSE 0.00297%`, `IPFT 0.0001%`, `SEBI ₹10/Cr`, `GST 18%`, `DP ₹15.34 / ₹23.60`, `Brokerage ₹0 / ₹40`).

---

## 1. Aggregate 15-Factor Loss Attribution Ranking Across All Swing Experiments

| Loss Root Cause (All 15 Tracked) | Total Affected Trades / Events | Aggregate Estimated ₹ Impact |
|---|---:|---:|
| `FALSE_BREAKOUT` | 9,572 | ₹15,409,398 |
| `FAILED_VOLUME_CONFIRMATION` | 6,290 | ₹11,309,350 |
| `STRUCTURAL_STOP_HIT` | 5,220 | ₹8,951,166 |
| `INSUFFICIENT_HOLDING_TIME` | 4,400 | ₹8,113,458 |
| `WRONG_MARKET_REGIME` | 3,958 | ₹7,528,248 |
| `POSITION_OVERLAP` | 3,176 | ₹6,223,079 |
| `SLIPPAGE_DRAG` | 1,043 | ₹5,483,776 |
| `LATE_ENTRY` | 2,425 | ₹5,243,772 |
| `DELIVERY_COST_DRAG` | 926 | ₹4,984,505 |
| `WEAK_SECTOR_CONTEXT` | 2,789 | ₹4,520,842 |
| `PREMATURE_EXIT` | 1,040 | ₹1,761,838 |
| `BROKERAGE_AND_DP_DRAG` | 17,200 | ₹1,034,560 |
| `OVERNIGHT_GAP_LOSS` | 353 | ₹977,034 |
| `INSUFFICIENT_GROSS_MOVEMENT` | 2,500 | ₹445,172 |
| `CAPITAL_COMPETITION` | 37,276 | ₹0 |

---

## 2. Dominant Failure Cause Across Diagnosed Swing Strategies

| Dominant Failure Cause | Experiments Where #1 Cause |
|---|---:|
| `STRUCTURAL_STOP_HIT` | 43 |
| `FALSE_BREAKOUT` | 38 |
| `FAILED_VOLUME_CONFIRMATION` | 18 |
| `WEAK_SECTOR_CONTEXT` | 9 |
| `WRONG_MARKET_REGIME` | 7 |
| `POSITION_OVERLAP` | 3 |
| `LATE_ENTRY` | 1 |
| `SLIPPAGE_DRAG` | 1 |
| `INSUFFICIENT_HOLDING_TIME` | 1 |

---

## 3. Per-Experiment Forensic Diagnosis (Recent 25 In-Scope Swing Runs)

| Experiment ID | Strategy | Trades | Net / Tr | Excess vs PL | Dominant Cause | Cost Share of Gross Loss |
|---|---|---:|---:|---:|---|---:|
| `7617e924800a` | [E2.4 Cond] COMP_5D_20D_RANGE | Range Compression + Delive | 612 | +0.038% | +0.360% | `FAILED_VOLUME_CONFIRMATION` | 44.5% |
| `1344d53a09bb` | [E2.4 Cond] COMP_5D_20D_RANGE | Range Compression in Stron | 299 | -0.573% | -0.251% | `FAILED_VOLUME_CONFIRMATION` | 21.8% |
| `45129dd5b7f8` | [E2.4 Cond] MOM_RET_20D | 20D Momentum + Delivery Expansio | 595 | -0.102% | +0.220% | `FAILED_VOLUME_CONFIRMATION` | 30.1% |
| `89a2bc9ab9b9` | [E2.4 Cond] MOM_RET_20D | 20D Momentum in Large/Mid-Cap +  | 535 | -0.868% | -0.546% | `FALSE_BREAKOUT` | 20.6% |
| `7e500cdef46f` | [E2.4 Cond] RS_NIFTY_20D_OUTPERF | 20D RS Backed by Verifi | 481 | -0.412% | -0.089% | `FALSE_BREAKOUT` | 25.2% |
| `7a0fb79817a1` | [E2.4 Cond] RS_NIFTY_20D_OUTPERF | 20D RS Large-Cap Only ( | 627 | +0.573% | +0.895% | `FAILED_VOLUME_CONFIRMATION` | 24.2% |
| `fcde7336b057` | [E2.4 Cond] RS_NIFTY_20D_OUTPERF | 20D RS + Top-3 Sector + | 567 | -0.286% | +0.036% | `FAILED_VOLUME_CONFIRMATION` | 31.2% |
| `a7e6668f6a68` | [E2.4 Cond] RS_NIFTY_20D_OUTPERF | 20D RS Leaders When Ind | 508 | -0.547% | -0.225% | `FALSE_BREAKOUT` | 20.6% |
| `be2dfd8bd4e9` | [E2.4 Cond] RS_NIFTY_20D_OUTPERF | 20D RS Leaders After Br | 299 | +0.223% | +0.545% | `WRONG_MARKET_REGIME` | 15.3% |
| `ce2f32cf80e0` | [E2.4 Cond] CAL_TURN_OF_MONTH_SWING | Turn-of-Month + Nega | 145 | +0.756% | +1.078% | `FALSE_BREAKOUT` | 18.5% |
| `ce8956f95cf9` | [E2.4 Cond] CAL_TURN_OF_MONTH_SWING | Turn-of-Month Large- | 145 | +0.755% | +1.077% | `FALSE_BREAKOUT` | 14.5% |
| `b6e2e587f00b` | [E2.4 Cond] CAL_TURN_OF_MONTH_SWING | Turn-of-Month Strict | 60 | -1.643% | -1.321% | `FALSE_BREAKOUT` | 13.8% |
| `15fbd7a848ab` | [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | High Delivery Abso | 175 | +0.116% | +0.438% | `WRONG_MARKET_REGIME` | 23.2% |
| `890725cf7f97` | [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | Top-3 Sector RS Le | 175 | +0.645% | +0.968% | `WRONG_MARKET_REGIME` | 25.0% |
| `71bbf847a06b` | [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | Large & Mid-Cap On | 175 | +1.034% | +1.356% | `WRONG_MARKET_REGIME` | 20.0% |
| `d353102b478b` | [E2.4 Cond] REGIME_BREADTH_WASHOUT_25 | India VIX Falling  | 125 | +0.268% | +0.591% | `WRONG_MARKET_REGIME` | 17.1% |
| `acd88229b2ff` | [E2.3 Catalyst] Positive Official Event + 10D High Breakou | 292 | -0.636% | -0.082% | `STRUCTURAL_STOP_HIT` | 22.3% |
| `bd1f7e65c32d` | [E2.3 Catalyst] Top-3 Sector Leaders During Market Recover | 324 | -0.108% | +0.471% | `STRUCTURAL_STOP_HIT` | 22.8% |
| `45a03f7d08ed` | [E2.3 Catalyst] Market Breadth Washout Recovery (<30% Turn | 276 | -0.706% | -0.105% | `STRUCTURAL_STOP_HIT` | 21.8% |
| `019274c11ccd` | [E2.3 Catalyst] Relative-Strength Resilience During Broad  | 314 | -0.808% | -0.165% | `STRUCTURAL_STOP_HIT` | 20.5% |
| `5ac58d6a06a8` | [E2.3 Catalyst] Delivery Expansion (>=1.5x) Around Fresh 2 | 90 | -0.571% | -0.075% | `STRUCTURAL_STOP_HIT` | 24.8% |
| `61544546fdbf` | [E2.3 Catalyst] Volume Surge Following Verified Official F | 1031 | -0.808% | -0.223% | `STRUCTURAL_STOP_HIT` | 55.6% |
| `ad2f027376da` | [E2.3 Catalyst] Corporate-Event-Conditioned Momentum (Pos  | 655 | -0.506% | +0.044% | `STRUCTURAL_STOP_HIT` | 42.1% |
| `a58154e4197c` | [E2.3 Catalyst] Official Major Order / Contract Award Win  | 729 | -0.859% | -0.327% | `STRUCTURAL_STOP_HIT` | 36.8% |
| `8f436c3be655` | [E2.3 Catalyst] Earnings-Day Market-Implied Surprise (+3%, | 379 | -0.381% | +0.177% | `STRUCTURAL_STOP_HIT` | 27.6% |
