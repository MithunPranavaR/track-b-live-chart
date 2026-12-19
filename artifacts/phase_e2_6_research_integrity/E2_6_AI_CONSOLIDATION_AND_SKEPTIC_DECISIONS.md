# Phase E2.6 — Workstream 8: AI Backlog Consolidation, Skeptic Controls & Causal VIX Audit

- **Generated UTC:** `2026-12-19T13:39:23.785169+00:00`
- **Records Deleted:** `0` (strictly append-only)
- **Variant H Derivations Permanently Rejected:** `1` (`OOS/IS = 0.128 < 0.60` stability collapse)
- **Near-Duplicate E2.5 Proposals Marked `CONSOLIDATED_DUPLICATE`:** `15`

## 1. Empirical Audit of India VIX Rule Firing Rates (652 Discovery Sessions)

| Rule | Discovery Firing Rate | Assessment |
|---|---:|---|
| `India VIX[T] < 5D max VIX` (legacy AI proposal) | **75.31%** | **REJECTED (Too Loose)** — fires on 3 of every 4 sessions; does not isolate volatility spikes. |
| `India VIX[T] < 0.98 * 5D max VIX` | **62.88%** | **TOO LOOSE** — still fires on nearly two-thirds of sessions. |
| **Strict Causal VIX Exhaustion** (`5D peak >= 16.0` AND `VIX[T] <= 0.90 * peak` AND `VIX[T] < VIX[T-1]` at `15:30 IST`) | **9.05%** | **ADOPTED FOR E3-H2** — isolates genuine post-spike volatility compression without intraday lookahead. |

## 2. Three Orthogonal Pre-Registered E3 Hypotheses

1. **`[E3-H1]` Variant B (15m VWAP Acceptance) Full-Universe Replication under `ENFORCED_SWING_RISK_ENVELOPE_V1`** — Prerequisite: sync full 493-symbol 15m history (currently `65/493 = 13.2%` have `>=120` sessions). Reject if `OOS/IS < 0.60`, excess vs identical `-3.5%/+5.5%/5D` 200-seed placebo `<= 0%`, block-bootstrap 95% CI includes `0`, or Cost×2 `<= 0%`.
2. **`[E3-H2]` Breadth Washout (`<25%`) + Strict Causal India VIX Exhaustion (`9.05%` firing rate) on Large/Mid-Cap** — Prerequisite: 10Y PIT-aware history (`>=100` unique washout entry dates; only 35 exist in 3Y). Reject if stock-selection excess vs same-entry-dates EW `<= 0%` or `NW t < 3.0`.
3. **`[E3-H3]` Delivery Absorption (`>=1.5x`) + 5D/20D Range Compression on Large-Cap (`5 bps`) + Anti-Chase Open Gap Cap (`[-1.5%, +1.0%]`)** — Orthogonal non-event microstructure hypothesis testing Track B delivery (`t=+6.48` gross) & Track A range compression under low Large-Cap friction. Reject if net expectancy `< +0.30%`, excess vs sector/liq-matched 200-seed placebo `<= 0%`, Cost×2 `<= 0%`, or `DSR < 0.95`.