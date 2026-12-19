# Phase E2.0 — Phase E1 Reproduction & Multi-Seed Placebo Methodology Audit

- **Generated (UTC):** `2026-12-19T10:45:28.141636+00:00`
- **Canonical Profile:** `SWING_CNC_1_TO_5_SESSIONS` (1–5 NSE sessions, CNC Delivery ONLY)
- **Discovery Window:** `2023-11-10 .. 2026-06-30` (`493` eligible EQ/BE equities from `501` canonical 10-index securities; `8` exclusions accounted 100%)
- **Sealed Holdout Status:** `2026-07-01 .. 2026-12-18` — **`0` uses**, `voided=False`

---

## 1. Phase E1 Baseline Reproduction & Provenance Check

| E1 Audited Item | Verified Value in PostgreSQL | Status |
|---|---|---|
| Cumulative Global Trial Ledger (E1 End → E2 End) | `689` at E1 end (`564` backfilled + `125` E1 Research Factory) → **`725`** after `36` Phase E2 trials (`0` deleted) | `VERIFIED` |
| Scope Classification Counts (E1 End) | `{"SWING_1_TO_5D": 124, "INTRADAY_OUT_OF_SCOPE": 1, "POSITIONAL_OUT_OF_SCOPE": 40, "EXPERIMENTAL_GRID_SWING": 2}` (`0` deleted, `0` unclassified) | `VERIFIED` |
| Canonical 10-Index Accounting | `501 = 493 + 8` (`canonical_10_indices_locked=True`) | `VERIFIED` |
| Frozen `v3.0` 10-Index Scan Parity | `0` diffs across `501` stocks (`config_hash=2e3cb081cd7e6e95`), `git diff 9b9a922` = `0` bytes | `VERIFIED` |

### Top Phase E1 Atomic Leads Reproduced Directly from `rf_experiment_registry`
| Experiment ID | Title | Trades | Net / Tr | Excess vs E1 PL | NW t | Verdict |
|---|---|---:|---:|---:|---:|---|
| `6464831e1433` | [S1] NR7 Narrowest Range of 7 Sessions (5D ZERODHA) | 598 | -0.482% | — | -2.59 | `REJECTED_NO_EDGE` |
| `346be74fadf7` | [S1] Positive Return on Red Nifty Day (RS Resilience) (5D ZERODHA) | 262 | -0.911% | — | -1.49 | `REJECTED_NO_EDGE` |
| `0013e26ffb13` | [S1] Volume Surge >= 2.0x 20D Median on Up Close (5D ZERODHA) | 626 | -0.919% | — | -2.83 | `REJECTED_NO_EDGE` |
| `3ffa7eb7db27` | [S1] 20-Session Momentum Continuation (5D ZERODHA) | 626 | +0.191% | — | 0.68 | `REJECTED_OVERFIT_OR_FRAGILE` |
| `9ece19304794` | [S1] Execution & Risk Shield: ADV >= Rs 5Cr + No Negative Event (5D ZERODHA) | 625 | -0.009% | — | -0.06 | `REJECTED_KILLED_BY_COSTS` |

---

## 2. Upgraded Multi-Seed (`20` Seeds) Matched-Horizon CNC Placebo Distribution

Rather than relying on a single random seed, Phase E2 runs **`20` deterministic seeds** (`20261219 + k*1009`, `k=0..19`) across every holding period (`1D, 2D, 3D, 4D, 5D`) under identical portfolio rules (`₹300,000` capital, `25%` cash reserve, `5` max positions, `15%` max position size, `40%` sector cap, circuit guard, T+1 settlement, exact CNC statutory + broker + liquidity-bucket slippage).

For every strategy whose stops/targets/signal-exits close trades earlier than `5D`, Phase E2 computes an **empirical holding-period-distribution-matched placebo** by combining the exact per-seed placebo realizations weighted by the strategy's observed `1D..5D` holding-period frequencies (`w_1..w_5`), reporting exact `placebo_matched_net_pct`, `excess_vs_placebo_net_pct`, and `placebo_z_score`.

### Zerodha CNC (`₹0` Brokerage + `₹15.34` DP) — 20-Seed Distribution
| Horizon | Seeds | Avg Trades | Gross Mean | Net Mean | Net Std | P05 Net | P95 Net | Avg Friction |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `1D` | 20 | 2895.1 | -0.091% | **-0.828%** | ±0.086% | -0.935% | -0.711% | 0.737% |
| `2D` | 20 | 1515.8 | -0.111% | **-0.674%** | ±0.073% | -0.758% | -0.537% | 0.563% |
| `3D` | 20 | 1013.1 | -0.071% | **-0.612%** | ±0.148% | -0.828% | -0.372% | 0.540% |
| `4D` | 20 | 764.1 | +0.069% | **-0.458%** | ±0.137% | -0.612% | -0.333% | 0.527% |
| `5D` | 20 | 613.8 | +0.199% | **-0.322%** | ±0.186% | -0.560% | -0.069% | 0.521% |

### Upstox CNC (`₹20/order` Brokerage + `₹23.60` DP) — 20-Seed Distribution
| Horizon | Seeds | Avg Trades | Gross Mean | Net Mean | Net Std | P05 Net | P95 Net | Avg Friction |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `1D` | 20 | 1854.2 | -0.089% | **-3.225%** | ±0.241% | -3.555% | -2.868% | 3.136% |
| `2D` | 20 | 1497 | -0.110% | **-1.223%** | ±0.163% | -1.433% | -0.969% | 1.113% |
| `3D` | 20 | 1010.4 | -0.071% | **-0.891%** | ±0.196% | -1.182% | -0.580% | 0.820% |
| `4D` | 20 | 763 | +0.070% | **-0.647%** | ±0.159% | -0.836% | -0.516% | 0.717% |
| `5D` | 20 | 613.3 | +0.199% | **-0.493%** | ±0.205% | -0.733% | -0.258% | 0.692% |

---

## 3. Broker Contract-Note Statutory Verification (`6/6` Verified)

| Broker | Representative Trade | Brokerage | STT | Stamp | DP | Slippage | Total Friction | Check |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `ZERODHA` | Small Position (₹10,000 buy -> ₹10,300 sell, +3.0% gross) | ₹0.00 | ₹20.30 | ₹1.50 | ₹15.34 | ₹25.38 | **₹63.28 (0.63%)** | `PASS` |
| `ZERODHA` | Standard Swing Slot (₹45,000 buy -> ₹46,350 sell, +3.0% gross) | ₹0.00 | ₹91.35 | ₹6.75 | ₹15.34 | ₹45.67 | **₹162.53 (0.36%)** | `PASS` |
| `ZERODHA` | Large Position (₹100,000 buy -> ₹102,000 sell, +2.0% gross) | ₹0.00 | ₹202.00 | ₹15.01 | ₹15.34 | ₹101.00 | **₹340.90 (0.34%)** | `PASS` |
| `UPSTOX` | Small Position (₹10,000 buy -> ₹10,300 sell, +3.0% gross) | ₹40.00 | ₹20.30 | ₹1.50 | ₹23.60 | ₹25.38 | **₹118.74 (1.19%)** | `PASS` |
| `UPSTOX` | Standard Swing Slot (₹45,000 buy -> ₹46,350 sell, +3.0% gross) | ₹40.00 | ₹91.35 | ₹6.75 | ₹23.60 | ₹45.67 | **₹217.99 (0.48%)** | `PASS` |
| `UPSTOX` | Large Position (₹100,000 buy -> ₹102,000 sell, +2.0% gross) | ₹40.00 | ₹202.00 | ₹15.01 | ₹23.60 | ₹101.00 | **₹396.36 (0.40%)** | `PASS` |
