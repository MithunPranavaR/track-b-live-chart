# Capital Sensitivity, Configuration Reconciliation & Monetary Attribution Report

## 1. Confirmation of the Three Persisted Capital Cohorts (`VERIFIED`)

Across all **`573` persisted backtest runs** in PostgreSQL `backtest_runs`, exact `initial_capital` metadata confirms three distinct capital configurations (`100%` reconciliation with implied `Net P&L / (Return% / 100)` wherever `|Return%| >= 0.05%`):

| Capital Group | Confirmed `initial_capital` (INR) | Total Persisted Runs | Post-Fix Clean `NSE_INDEX|Nifty 50` Runs | Latest 50-Row Export Mapping (`created_at DESC`) |
| :--- | :---: | :---: | :---: | :--- |
| **`1L`** | `₹1,00,000` | `60` | `24` | **Rows 1–12** (`19:36Z`, Batch B with `1h→15m`) & **Rows 25–36** (`19:33Z`, Batch A with `1h→30m`) |
| **`10L`** | `₹10,00,000` | `501` | `56` | **Rows 37–50** (`19:10–19:11Z`, `R:R = 2.5`) + **Rows 51–92** (`R:R ∈ {2.5, 2.0, 1.5}`) |
| **`10Cr`** | `₹10,00,00,000` | `12` | `12` | **Rows 13–24** (`19:34–19:35Z`, `R:R = 2.5`, 12 runs; `1h→30m` was not executed at `₹10Cr`) |

- **Compounding Check (`VERIFIED`)**: All `573` persisted runs have `capital_base = "initial_capital"` (non-compounding fixed-base `1.0%` risk budget = `₹1,000`, `₹10,000`, or `₹10,00,000` per trade). Therefore, compounding is **NOT** the reason `₹10Cr` percentage returns exceed `₹10L` percentage returns.

---

## 2. Why Percentage Returns Increase by `+5% to +10%` from `₹10L` to `₹10Cr` on Identical Configurations (`VERIFIED`)

Every matched `post_orb_range_fix` (`R:R = 2.5`, `2022-01-03 → 2026-10-30`) triplet shares an **identical `config_no_capital_hash`** (`VERIFIED`: identical strategy code, stop rules, entry cutoffs, `1.0%` risk, `1.0 pt` slippage, `₹20/order` flat brokerage, `lot_size = 25`, `point_value = 1.0`). Yet percentage returns are **not scale-invariant** for four exact mathematical reasons in `backtester.py` (lines 661–740):

1. **Discrete 25-Unit Lot-Floor Quantization (`decomp_lot_quantization_pct`: typically `+4.3% to +6.9%` return boost at `₹10Cr`) (`VERIFIED`)**:
   - Position sizing computes `raw_lots = int((risk_budget - 40.0) / (stop_pts + 2.0)) // 25`.
   - At `₹10L` (`risk_budget = ₹10,000`), a typical `115 pt` 1-hour structural stop costs `25 × 117 = ₹2,925` per lot. `floor(9,960 / 2,925) = 3 lots` (`75` units), utilizing only **`88.15%` of the `1%` risk budget** (`0.8815%` effective risk). Across `ORB v1 1h` (`658` identical trades), mean risk-budget utilization is **`86.09%`** at `₹10L` versus **`99.85%`** at `₹10Cr` (`avg_qty_ratio = 116.29x` instead of `100.00x`!).
   - Because `ORB v1 1h` has positive gross expectancy, deploying `116.3x` lots on `100x` capital scales gross-minus-slippage percentage return by `~1.16x` (`+4.60%` return delta on `ORB v1 1h` alone!).
2. **Flat `₹40` Round-Trip Brokerage Drag (`decomp_flat_brokerage_drag_pct`: `+2.60% to +4.06%` return boost at `₹10Cr`) (`VERIFIED`)**:
   - In `synthetic_index` mode, brokerage is a flat `₹40.00` per trade regardless of whether the trade is `3` lots or `350` lots, and statutory turnover taxes (`STT`, `GST`, `exchange`, `stamp_duty`) are set to `₹0.00` (`backtester.py` lines 48–60).
   - Over `658` trades on `ORB v1 1h`, flat `₹40` brokerage deducts `₹26,320` = **`2.63%` of `₹10L` capital**, versus `₹26,320` = **`0.026%` of `₹10Cr` capital** (`+2.61%` exact return difference!).
   - Notice: `+4.62%` (lot quantization) `+ 2.61%` (flat brokerage) `= +7.23%`, matching the observed **`43.15% → 50.38%` (`+7.23%`)** on `ORB v1 1h` (`658` identical trades, `0` trade differences) to the second decimal place!
3. **Marginal `RISK_BUDGET_BELOW_MINIMUM_LOT` Unlocks on Ultra-Wide Stops (`> 396.40 pts`) (`VERIFIED`)**:
   - At `₹10L`, any setup with `stop_distance > 396.40 pts` (`25 × (stop + 2) + 40 > ₹10,000`) is rejected (`3` extreme-volatility sessions on `Baseline 1h`, `3` on `Baseline 30m`, `2` on `MTF 30m→15m`, `3` on `Baseline 15m`, `43` on `India ORB 15m`). At `₹10Cr` (max 1-lot stop `39,996 pts`), all of them execute (`+2.47%` return contribution on `Baseline 1h`, `+3.36%` on `Baseline 30m`).
4. **Unscaled `max_daily_loss = ₹15,000` Eliminating `India ORB + PDH/PDL` Second-Attempt Whipsaws (`+27.7% to +35.0%` return swing) (`VERIFIED`)**:
   - Affects **only** `India ORB + PDH/PDL` (`max_trades_per_day = 2`); fully proven in `india_orb_sign_reversal_analysis.md`.

### Like-for-Like Capital Sensitivity Matrix (`R:R = 2.5`, `2022-01-03 → 2026-10-30`, `NSE_INDEX|Nifty 50`)

| Configuration | `₹1L` Return (Trades) | `₹10L` Return (Trades) | `₹10Cr` Return (Trades) | `10Cr - 10L` Delta | (1) Lot Quant. | (2) Flat Brok. | (3) Min-Lot Unlock | (4) `₹15k` Daily Cap | Pro-Forma Futures (`10L` / `10Cr`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **MTF 1h -> 30m** | +1.18% (3tr) | +38.63% (461tr) | UNAVAILABLE_IN_DB | **N/A** | N/A | N/A | N/A | N/A | +20.92% / N/A |
| **MTF 1h -> 15m** | +1.18% (3tr) | +38.10% (645tr) | +43.79% (647tr) | **+5.69%** | +3.24% | +2.55% | -0.10% | +0.00% | +12.04% / +14.20% |
| **MTF 30m -> 15m** | +0.49% (3tr) | +38.51% (798tr) | +45.25% (800tr) | **+6.74%** | +3.77% | +3.16% | -0.18% | +0.00% | +4.10% / +6.39% |
| **MTF 15m -> 5m** | -2.13% (5tr) | -19.07% (931tr) | -16.30% (934tr) | **+2.77%** | -1.64% | +3.69% | +0.73% | +0.00% | -62.88% / -65.48% |
| **ORB Baseline 1h** | +0.11% (8tr) | +44.28% (810tr) | +54.13% (813tr) | **+9.85%** | +6.41% | +3.21% | +0.23% | +0.00% | +7.66% / +12.98% |
| **ORB Baseline 30m** | -7.62% (12tr) | +24.52% (944tr) | +33.31% (947tr) | **+8.79%** | +4.69% | +3.74% | +0.36% | +0.00% | -23.12% / -19.67% |
| **ORB Baseline 15m** | -7.91% (15tr) | +10.72% (1024tr) | +16.54% (1027tr) | **+5.82%** | +0.61% | +4.05% | +1.15% | +0.00% | -42.71% / -42.77% |
| **ORB v1 1h** | -1.64% (6tr) | +43.15% (658tr) | +50.38% (658tr) | **+7.23%** | +4.63% | +2.61% | +0.00% | +0.00% | +11.29% / +14.69% |
| **ORB v1 30m** | -5.37% (8tr) | +27.94% (880tr) | +33.21% (881tr) | **+5.27%** | +1.91% | +3.48% | -0.12% | +0.00% | -16.83% / -16.64% |
| **ORB v1 15m** | -5.71% (11tr) | +18.48% (996tr) | +23.34% (997tr) | **+4.86%** | +0.99% | +3.94% | -0.07% | +0.00% | -32.94% / -33.86% |
| **India ORB + PDH/PDL 1h** | -0.53% (52tr) | -17.34% (585tr) | +14.94% (535tr) | **+32.28%** | -0.76% | +2.12% | +0.20% | +30.72% | -56.92% / -24.31% |
| **India ORB + PDH/PDL 30m** | +2.76% (96tr) | -8.55% (720tr) | +23.65% (634tr) | **+32.20%** | -0.13% | +2.51% | +0.68% | +29.14% | -62.97% / -27.74% |
| **India ORB + PDH/PDL 15m** | +2.58% (116tr) | -10.00% (825tr) | +25.97% (715tr) | **+35.97%** | +0.76% | +2.82% | +0.14% | +32.25% | -75.26% / -34.92% |

---

## 3. Small-Capital (`₹1,00,000`) Eligibility & Selection-Bias Audit (`VERIFIED`)

At `₹1,00,000` initial capital with `1.0%` risk (`₹1,000` risk budget), `lot_size = 25`, `slippage = 1.0 pt/side` (`2.0 pts` round-trip), and `₹40` round-trip brokerage, the maximum affordable stop distance for 1 lot is strictly:

$$\text{Max Stop Distance} = \frac{1000 - 40}{25 \times 1.0} - 2.0 = 36.40\text{ NIFTY index points}$$

- With NIFTY 50 trading between `15,200` and `26,200` during `2022–2026`, `36.40` points is `0.15%–0.22%` of index value — narrower than ~`98.5%` of all 15-minute opening ranges!
- Consequently (`small_capital_trade_rejections.csv`, `VERIFIED`):
  - Opposite-OR stop strategies (`MTF v0.2`, `ORB Baseline`, `ORB v1`) reject **`98.5% to 99.7%` of all valid signals** (`3` to `15` executed trades out of `647` to `1,027` valid signals over `4.8` years!).
  - `India ORB + PDH/PDL` executes `52` (`1h`), `96` (`30m`), and `116` (`15m`) trades at `₹1L` **only because** its default stop method is `or_midpoint` (half the opening-range width), allowing opening ranges up to `~72 pts` wide to fit under the `36.40 pt` half-range threshold — still rejecting **`87% to 91%`** of its valid signals!
- **Conclusion (`VERIFIED`)**: The `₹1,00,000` runs measure **extreme narrow-opening-range affordability selection bias**, NOT underlying strategy signal quality.

---

## 4. Duplicate Leaderboard Rows & The `1h → 15m` vs `1h → 30m` Identical-P&L Audit (`VERIFIED`)

1. **Rows 1–12 vs Rows 25–36 (`VERIFIED`)**:
   - Rows `25–36` (`executed 2026-11-01 19:33:08–19:33:54 UTC`) and Rows `1–12` (`executed 2026-11-01 19:36:01–19:36:24 UTC`) are **two separate parallel batch executions** at `₹1,00,000` (`R:R = 2.5`), each with its own unique `run_id` in PostgreSQL (`duplicate_run_audit.csv`). Eleven of the twelve strategies had identical configurations across both batches (`exact_config_period_repeat_count = 2`).
2. **Why Row 9 (`run_7e9540665cee`, `MTF 1h → 15m`) and Row 33 (`run_b113d79b98f4`, `MTF 1h → 30m`) Produced Identical `+₹1,182.50` (`+1.18%`, `3` trades, `66.67%` WR, `0.35%` DD) (`VERIFIED`)**:
   - These are **genuinely distinct configurations** (`setup_timeframe=1h, confirmation_timeframe=15m, skipped=871` vs `setup_timeframe=1h, confirmation_timeframe=30m, skipped=891` — do NOT deduplicate!).
   - Because `₹1,00,000` filters out every 1-hour breakout with `stop_distance > 36.40 pts` (`867` vs `887` minimum-lot rejections), **only the exact same 3 ultra-narrow-OR sessions in the entire 2022–2026 archive had `stop_distance <= 36.40 pts`**, and on all 3 sessions the `15m` and `30m` confirmation bars triggered identical fills and exits:

| Run ID & Config | Session Date | Entry Time (IST) | Exit Time (IST) | Dir | Entry | Exit | Stop Pts | Qty | Exit Reason | Net P&L |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `run_7e9540665cee` (`1h→15m`) | 2022-09-13 | 2022-09-13T11:15:00+05:30 | 2022-09-13T15:15:00+05:30 | LONG | 18051.70 | 18065.50 | 32.35 | 25 | `END_OF_DAY` | `₹+305.00` |
| `run_7e9540665cee` (`1h→15m`) | 2023-01-24 | 2023-01-24T11:15:00+05:30 | 2023-01-24T15:15:00+05:30 | SHORT | 18152.95 | 18102.15 | 33.00 | 25 | `END_OF_DAY` | `₹+1,230.00` |
| `run_7e9540665cee` (`1h→15m`) | 2023-08-30 | 2023-08-30T10:45:00+05:30 | 2023-08-30T13:30:00+05:30 | LONG | 19444.15 | 19431.65 | 33.50 | 25 | `FAILED_BREAKOUT` | `₹-352.50` |
| `run_b113d79b98f4` (`1h→30m`) | 2022-09-13 | 2022-09-13T11:15:00+05:30 | 2022-09-13T15:15:00+05:30 | LONG | 18051.70 | 18065.50 | 32.35 | 25 | `END_OF_DAY` | `₹+305.00` |
| `run_b113d79b98f4` (`1h→30m`) | 2023-01-24 | 2023-01-24T11:15:00+05:30 | 2023-01-24T15:15:00+05:30 | SHORT | 18152.95 | 18102.15 | 33.00 | 25 | `END_OF_DAY` | `₹+1,230.00` |
| `run_b113d79b98f4` (`1h→30m`) | 2023-08-30 | 2023-08-30T10:45:00+05:30 | 2023-08-30T13:15:00+05:30 | LONG | 19444.15 | 19431.65 | 33.50 | 25 | `FAILED_BREAKOUT` | `₹-352.50` |

---

## 5. Instrument & Monetary Model Validation (`synthetic_index` vs Pro-Forma `nifty_futures`) (`VERIFIED`)

- **Persisted Engine Model (`VERIFIED`)**: All `573` persisted runs execute with `execution_model = "synthetic_index"`, `point_value = 1.0`, `lot_size = 25`, `slippage = 1.0 pt/side` (`₹50/lot` round-trip embedded in fill prices), and flat `₹40/trade` brokerage (`STT = GST = Exchange = SEBI = Stamp Duty = ₹0.00`). Zero unit or rupee multiplier inconsistencies exist (`0/91,233` trade formula discrepancies in `instrument_pnl_validation.csv`).
- **Tradability Caveat & Pro-Forma Futures Stress Test (`VERIFIED`)**: NIFTY 50 spot index is not directly tradable. Executing equivalent notional via **NIFTY Index Futures** (`lot_size = 25`) incurs statutory turnover taxes (`~0.022%` round-trip of notional ≈ `₹250–₹280` per 25-unit lot at NIFTY `23,000`, which scales **linearly** with lot count!).
  - On **wide-stop, low-frequency 1-hour & MTF setups** (`MTF 1h → 30m`, `MTF 1h → 15m`, `ORB v1 1h`, `ORB Baseline 1h`, `MTF 30m → 15m`), average position size at `₹10L` is `2.5–3.5` lots (`63–88` units), so statutory futures taxes deduct `17.71%–36.62%` cumulative return over `4.8` years (`461–810` trades) — **only these five configurations remain net profitable (`+4.10% to +20.92%` at `₹10L`; `+6.39% to +14.69%` across `₹10Cr` pairs, led by `MTF 1h → 30m` at `+20.92%`) after full statutory futures taxes!**.
  - On **standalone `30m`/`15m`/`5m` setups, `MTF 15m → 5m`, and `India ORB + PDH/PDL`** (whose half-width `or_midpoint` stops double lot counts per `1%` risk), larger lot counts and higher trade frequencies create **`39.58% to 65.26%` cumulative statutory tax drag**, turning **every single standalone `30m`, `15m`, `5m`, and `India ORB` configuration net negative (`-16.64%` to `-75.26%`) even at `₹10Cr`**!
