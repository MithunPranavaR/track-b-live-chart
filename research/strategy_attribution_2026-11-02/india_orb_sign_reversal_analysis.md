# Forensic Analysis: `India 15m ORB + PDH/PDL Strategy` Capital Sign Reversal (`₹10L` vs `₹10Cr`)

> **Classification of Primary Finding**: **VERIFIED** directly from persisted PostgreSQL `backtest_runs`, `backtest_trades`, `backtest_candidate_diagnostics`, and exact engine source code (`backend/app/services/backtester.py` lines 286–287, 473–489, 661–740; `backend/app/services/strategies.py` lines 1484–1496).

## 1. Executive Verdict (`VERIFIED`)

The dramatic sign reversal of `India 15m ORB + PDH/PDL Strategy` between `₹10,00,000` (`-17.34%` on `1h`, `-8.55%` on `30m`, `-10.00%` on `15m`) and `₹10,00,00,000` (`+14.94%` on `1h`, `+23.65%` on `30m`, `+25.97%` on `15m`) is **NOT** caused by different R:R ratios, different candle dates, different code versions, or a true capital-dependent market edge.

All six matched runs execute on the **exact same `post_orb_range_fix` engine epoch**, **exact same `1,197` NSE sessions (`2022-01-03 → 2026-10-30`)**, **exact same `configured_rr = 2.5`**, and **exact same `config_no_capital_hash`**.

Instead, the sign reversal is an **accidental interaction between two non-scale-invariant rules in the strategy and sizing engine** (`VERIFIED`):

1. **Primary Driver (~80%–100% of the sign flip) — Unscaled Absolute Rupee `max_daily_loss = ₹15,000.0` Blocking Whipsaw Trade #2s Only at `₹10 Crore` (`VERIFIED`)**:
   - `IndiaOrbPdhPdlStrategy` is the **only** ORB strategy configured with `max_trades_per_day = 2` (all other ORB strategies have `max_trades_per_day = 1`) alongside a **hardcoded rupee daily loss cap `max_daily_loss = ₹15,000.0`** (`strategies.py` lines 1494–1495).
   - At **`₹10,00,000` capital** (`1%` risk budget = `₹10,000` max stop loss per trade), a full `-1.0R` stop-out on Trade #1 loses at most `~₹8,500–₹10,000`, which **never reaches `-₹15,000`**. Consequently, `MAX_DAILY_LOSS_REACHED` triggers **`0` times** at `₹10L`, and the account executes **every same-day second-attempt whipsaw/reversal trade (`Trade #2`)** after a morning stop-out! Those post-loss Trade #2 whipsaws are heavily negative-expectancy across 2022–2026.
   - At **`₹10,00,00,000` (`₹10 Cr`) capital** (`1%` risk budget = `₹10,00,000` per trade), `₹15,000` equals just **`0.015R`** (`0.015%` of equity). Thus **any losing Trade #1 immediately trips `daily_loss_tracker[c_date] <= -15000.0`** (`backtester.py` line 473) and **blocks Trade #2 for the rest of the session** via `MAX_DAILY_LOSS_REACHED`! This accidentally converts `IndiaOrbPdhPdlStrategy` at `₹10 Cr` into a *"stop trading for the day after any losing Trade #1"* rule, eliminating **`51` (`1h`), `87` (`30m`), and `112` (`15m`)** executed second-attempt whipsaw trades (generating `50`, `86`, and `134` `MAX_DAILY_LOSS_REACHED` candidate rejections across subsequent intraday bars)!
2. **Secondary Driver (Marginal: `1–2` trades across timeframes) — `RISK_BUDGET_BELOW_MINIMUM_LOT` Unlocking Ultra-Wide-Stop Sessions at `₹10 Cr` (`VERIFIED`)**:
   - At `₹10L`, 1 lot (`25` units) exceeds the `₹10,000` risk budget whenever `stop_distance > 396.40 pts`. At `₹10 Cr`, `1` (`1h`), `1` (`30m`), and `2` (`15m`) ultra-wide-OR morning breakouts unlock and contribute `+0.20%`, `+0.68%`, and `+0.14%` respectively.
3. **Tertiary Driver — Lot-Floor Quantization & Flat `₹40` Brokerage Scaling (`VERIFIED`)**:
   - Common trades at `₹10 Cr` experience `~99.7%` risk-budget utilization (vs `~83%–88%` at `₹10L`) and near-zero flat `₹40` brokerage drag (`0.03%` vs `3.3%` of capital).
   - **Critical Warning on Pro-Forma Futures Taxes (`VERIFIED`)**: Under realistic `nifty_futures` statutory turnover taxes (STT, exchange turnover, GST, SEBI, stamp duty), `IndiaOrbPdhPdlStrategy` (which uses tighter `or_midpoint` stops and therefore trades **2x larger lot sizes** per `1%` risk than opposite-OR strategies!) suffers severe turnover tax drag, cutting the `₹10 Cr` pro-forma return dramatically (see table below).

---

## 2. Exact Trade-by-Trade Reconciliation (`₹10L` vs `₹10Cr`, `R:R = 2.5`, `2022-01-03 → 2026-10-30`)

| Timeframe | Matched Run IDs (`10L` / `10Cr`) | Executed Trades `10L` (`T1` + `T2`) | Executed Trades `10Cr` (`T1` + `T2`) | Common Trades | Removed at `10Cr` by `MAX_DAILY_LOSS_REACHED` (`-₹15k`) | Unlocked at `10Cr` from `10L` Min-Lot Skip | Return `10L` → `10Cr` (Pro-Forma Futures `10Cr`) |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| **1h** | `run_f93efc62f77d` / `run_b6409f177737` | 585 (450 T1 + 135 T2) | 535 (451 T1 + 84 T2) | 534 | **51** (`₹-307,208.00` at 10L, WR=19.6%, avg R=-0.701R) | **1** (`₹202,797.50` at 10Cr, WR=100.0%, avg R=+0.205R) | -17.34% → **+14.94%** (Fut: -24.31%) |
| **30m** | `run_7c2c40dd2dca` / `run_2d66a9bedaf1` | 720 (515 T1 + 205 T2) | 634 (516 T1 + 118 T2) | 633 | **87** (`₹-291,435.50` at 10L, WR=27.6%, avg R=-0.382R) | **1** (`₹679,145.00` at 10Cr, WR=100.0%, avg R=+0.686R) | -8.55% → **+23.65%** (Fut: -27.74%) |
| **15m** | `run_24fecba47d47` / `run_15bd515583f3` | 825 (578 T1 + 247 T2) | 715 (579 T1 + 136 T2) | 713 | **112** (`₹-322,511.50` at 10L, WR=29.5%, avg R=-0.328R) | **2** (`₹134,842.50` at 10Cr, WR=50.0%, avg R=+0.068R) | -10.00% → **+25.97%** (Fut: -34.92%) |

---

## 3. Exact Percentage-Return Decomposition (`Return_10Cr% - Return_10L%`)

From `capital_sensitivity_matrix.csv` (every row reconciles to `< 0.01%` residual):

| Timeframe | `10L` Return % | `10Cr` Return % | Total Return Swing | (1) Eliminated `MAX_DAILY_LOSS` Whipsaw T2s | (2) Unlocked Min-Lot Wide-Stop Trades | (3) Lot-Floor Quantization Scaling on Common | (4) Flat `₹40` Brokerage Drag Eliminated |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1h** | -17.34% | +14.94% | **+32.28%** | **+30.72%** | +0.20% | -0.76% | +2.12% |
| **30m** | -8.55% | +23.65% | **+32.20%** | **+29.14%** | +0.68% | -0.13% | +2.51% |
| **15m** | -10.00% | +25.97% | **+35.97%** | **+32.25%** | +0.14% | +0.76% | +2.82% |

---

## 4. Research Implications & Classification

- **Is `₹10 Crore` capital genuinely making `India ORB + PDH/PDL` profitable?** **NO (`VERIFIED`)**. If `max_daily_loss` were expressed as `1.5%` of capital (`₹15,000` at `₹10L` → `₹15,00,000` at `₹10Cr`), `₹10Cr` would execute the exact same losing second-attempt whipsaw trades as `₹10L` and lose money!
- **Actionable Discovery for Strategy Redesign (`VERIFIED`)**: What the `₹10Cr` accident *actually* uncovered is that **second-attempt same-day entries after a losing first trade (`Trade #2` following a `Trade #1` loss) destroy the expectancy of `India ORB + PDH/PDL`**. Restricting `India ORB + PDH/PDL` to `max_trades_per_day = 1` (or blocking re-entry after a losing Trade #1 at *all* capital tiers) is a legitimate structural hypothesis for future out-of-sample testing — subject to replacing `or_midpoint` stops if pro-forma futures turnover taxes remain too high.
