# Phase 2.5 Research & Integrity Report — Real NSE Delisted Universe, Survivorship Validation, Backtest Repairs & Locked `L6` Forward Test

> **Date (IST):** `2026-12-29`  
> **Research Verdict:** **`0` KEEP STRATEGIES · `ZERO` REAL CAPITAL APPROVED · PAPER-ONLY RESEARCH MODE**  
> **Engineering & Integrity Verdict:** **`PASS`** *(2,597/2,597 official NSE BhavCopies parsed with 0 missing days; 0 fabricated candles; Reliance bonus double-adjustment & 1-share dust-order bugs repaired; locked `v2_spec.py` & frozen `v3.0` files 0-byte diff; `sealed_holdout_uses = 0`)*

---

## Executive Summary — What Actually Survived Brutal Truth

Phase 2.5 answered every open scientific question from Phase 2.4 without tuning rules, lowering thresholds, or touching sealed holdouts:

1. **Real Official NSE Delisted Universe Reconstructed (`2016-01-01..2026-06-30`):** Downloaded and parsed all **`2,597 / 2,597`** daily NSE Equity BhavCopy archives (`4,573,682` equity rows, `0` missing sessions, `0` fabricated candles). Deduplicated **`329` old pre-split ISINs** of already-covered active companies and stitched **`85` split-ISIN handoffs** (e.g., `NESTLEIND` 1:10 split), yielding **`365` genuine delisted/merged companies** (including `HDFC`, `MINDTREE`, `DHFL`, `RELCAPITAL`, `FRETAIL`, `JPASSOCIAT`, `CAIRN`, `IDFC`, `UJJIVAN`, `ORIENTBANK`, `ALBK`, `SYNDIBANK`, `SPICEJET`, `ISEC`, `GSPL`, `TV18BRDCST`, `HEXAWARE`, `KWALITY`, `RNAVAL`) plus **`737` recent active IPOs/uningested stocks** (`2,752` total NSE Mainboard stocks across `2,845` sessions).
2. **Survivorship Bias Exposed & Quantified Across Strategies:**
   - **`BW25_LARGEMID_20D` (Breadth Washout) DIED → `DROP`:** On active survivors only, buying 5-day crash losers during breadth panics looked positive (`+3.81%` avg trade, `+2.07%` vs placebo, `-30.1%` DD). Adding real delisted stocks caused it to buy `35` doomed falling knives (`DHFL -51.0%`, `KWALITY -49.3%`, `RELCAPITAL -28.6%`, `RNAVAL -15.7%`): excess vs placebo **collapsed from `+2.07%` to `+0.15%` (`NW t = +1.01`, `DSR = 0.04`)**, portfolio CAGR fell from `+7.17%` to **`+0.93%`**, and Max DD exploded from `-30.1%` to **`-82.8%`**!
   - **`L1_INTERMEDIATE_MOM_120_5` (Price-Only, 100% Survivorship-Inclusive) SURVIVED DELISTED STOCKS → `WATCH`:** Actually traded `23` genuine delisted stocks (`1` forced `EXIT_DELISTED` on `PRICOL -29.6%`) and **held its full trade edge**: `+7.51%` net Zerodha (`+3.71%` vs placebo, `OOS +3.80%`, `NW t = +3.07`, `DSR = 0.96`). **However**, post-20%-STCG `Ex-Top-3` excess vs MidSmallcap 400 TRI is only `+0.12%` (GEN) / `-0.10%` (FULL), and portfolio post-tax CAGR (`10.38%` / `10.03%`) trails buy-and-hold Nifty 500 TRI (`13.77%`) and MidSmallcap 400 TRI (`16.62%`).
   - **`L5_FUNDAMENTAL_INFLECTION` (`N = 170/168`) & `L6_EARNINGS_DRIFT_PEAD` (`N = 98/94`) → `WATCH` (WITH EXPLICIT DELISTED XBRL LIMITATION):** Both held strong excess vs survivorship-inclusive matched placebos (`L5: +5.96%/+6.29%`, `L6: +9.12%/+8.65%`) and strong `Ex-Top-3` post-tax excess vs MidSmallcap 400 TRI (`L5: +1.65%/+1.46%`, `L6: +3.19%/+2.85%`), with **`-14.1%` / `-11.5%` Max DD**. **Crucial transparency:** only `30` genuine delisted companies have PIT quarterly XBRL filings in PostgreSQL (`0` triggered `L5`/`L6`), while genuine delisted stocks average `4.97%` of the Top-250 liquid pool. Even under a severe `-25%` distress stress on the missing-XBRL delisted share, stressed excess vs placebo remains `+4.20%` (`L5`) and `+7.26%` (`L6`). `L6` remains below `N >= 100` (`Kish N_eff = 11.3`), and idle cash between earnings seasons caps unlevered portfolio CAGR (`12.84%`) below 100%-invested MidSmallcap 400 TRI (`21.95%`).
   - **`L6` Delisted Kill-Switch Verdict:** **NOT TRIGGERED** → Locked prospective paper forward test spec committed before `2027-01-08` ([L6_PEAD_LOCKED_FORWARD_SPEC_2026_12_29.md](file:///d:/Repository/track-b-live-chart/artifacts/evolution/L6_PEAD_LOCKED_FORWARD_SPEC_2026_12_29.md), SHA-256 `4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936`).
3. **Corporate-Action & Dust-Order Backtester Repairs Proved Both Legacy Equity Swing Strategies Are Negative (`DROP`):**
   - **`PRICE_ACTION_WYCKOFF_SPRING`:** Eliminating the Reliance Oct-28-2024 1:1 bonus double-adjustment (`+98.28%` fake jump) flipped Reliance from `+5.927%` to **`-0.503%`** (`PF 0.694`), and NIFTY_50 clean rerun to **`-0.231%` Zerodha (`PF 0.846`, `-5.59%` CAGR)** / **`-0.273%` Upstox** → **`DROP`**.
   - **`VOLUME_LIQUIDITY_SWEEP`:** Enforcing `min_order_notional_inr = ₹10,000`, `max_round_trip_cost_pct = 1.5%`, `5%` volume participation cap, and removing double-deducted slippage skipped `163` dust orders and lifted avg trade return by `+5.66 pp` (from `-5.743%`, `PF 0.21` to **`-0.081%` Zerodha, `PF 0.820`** / **`-0.117%` Upstox**) — still negative after costs → **`DROP`**.
4. **Multibagger V2 Exact Same-Cohort 5x Retention Resolved (All 5 Individual Windows):**
   - On the **exact same `27` identical unseen 5x-capable stocks** (`WF1+WF2+WF3+WF5`, excluding `WF4 ALREADY_SEEN`), locked `EXIT_V1_LOCKED_1Q` retained only **`4/27` (`14.8%`)** while `EXIT_V5_THESIS_INVAL_ONLY` retained **`21/27` (`77.8%`)** — confirming a real `+63.0 pp` winner-retention improvement, NOT a denominator artifact. However, even `V5` still fails the strict drawdown gate in `WF4` (`-9.11 pp` worse than MS400) and `WF5` (`-8.80 pp` worse) and trails MS400 in `WF1` (`-2.43 pp`), so **locked `MB_V2` stays strictly `FAIL` (`2/5` windows)** and `v2_spec.py` remains untouched.

---

## Item 1 — Reconstructed Official NSE Delisted Universe Audit

Source artifact: [PHASE25_DELISTED_RECONSTRUCTION_AUDIT.json](file:///d:/Repository/track-b-live-chart/artifacts/evolution/PHASE25_DELISTED_RECONSTRUCTION_AUDIT.json)  
Builder script: [backfill_delisted_nse_bhavcopy.py](file:///d:/Repository/track-b-live-chart/backend/scripts/backfill_delisted_nse_bhavcopy.py)

| Audit Metric | Verified Value | Notes |
|---|---:|---|
| Calendar NSE Sessions (`2016-01-01..2026-06-30`) | `2,597 / 2,597` (`100%`) | `0` missing sessions; `4,573,682` raw equity rows parsed |
| Sealed Holdout Accessed (`>= 2026-07-01`) | `0` rows | Strictly pre-holdout only |
| Fabricated / Forward-Filled Candles | `0` | Strictly official NSE EQ/BE/BZ/SM BhavCopy OHLCV |
| Active DB Mainboard Stocks Covered | `1,650` | Already in `mb_daily_prices` |
| Old Pre-Split Active ISINs Deduplicated Out | `329` | Prevented duplicating active split issuers (e.g., `TATASTEEL`, `BAJFINANCE`, `HDFCBANK`, `KOTAKBANK`) |
| BhavCopy Split-ISIN Handoffs Stitched (`<= 15` sessions) | `85` | e.g., `NESTLEIND` (`INE239A01016` → `INE239A01024` 1:10 split); genuine delist-then-re-IPO (`HEXAWARE` 2020→2025) kept separate |
| **Genuine Delisted / Merged Stocks (`>= 20` bars)** | **`365`** *(after 85 split stitches; 450 raw)* | `413,476` real daily bars; `78` distinct stocks entered dynamic Top-250 (`>= ₹5 Cr/day`), averaging `12.43` stocks/day (`4.97%` of Top-250; peak `55` in 2016–2017) |
| Active Recent IPOs / Uningested Mainboard Stocks | `737` | Separated cleanly from genuine delisted stocks (`last_trade_date >= 2026-06-01`) |
| Sparse Delisted ISINs (`< 20` bars) | `243` | Documented explicitly; excluded from 60D indicator panel |
| Unavailable `mb_company_master` Delisted Entries | `764` (of `1,180`) | Explicitly documented: delisted prior to `2016-01-01`, suspended, or non-EQ series |
| Genuine Delisted with PIT Quarterly XBRL in DB | **`30`** (`77` rows) | **Explicit data limitation** for fundamental strategies `L5`/`L6` |
| Genuine Delisted with PIT Shareholding in DB | `214` | Mapped cleanly via `DL:SYMBOL` join |

**Coverage by Year (Genuine Delisted/Merged Stocks Active in NSE BhavCopy):**
- `2016`: `343` stocks (`186` `>= ₹5 Cr/d`) · `2017`: `329` (`185`) · `2018`: `292` (`133`) · `2019`: `262` (`82`) · `2020`: `215` (`73`) · `2021`: `190` (`91`) · `2022`: `172` (`98`) · `2023`: `148` (`86`) · `2024`: `93` (`67`) · `2025`: `58` (`40`) · `2026 H1`: `15` (`11`).

---

## Item 2 — Survivorship-Inclusive Validation of `L1`, `L5`, `L6` (and `BW25`)

Source artifact: [PHASE25_L1_L5_L6_SURVIVORSHIP_VALIDATION.json](file:///d:/Repository/track-b-live-chart/artifacts/evolution/PHASE25_L1_L5_L6_SURVIVORSHIP_VALIDATION.json)  
Validation script: [run_phase25_survivorship_validation_l1_l5_l6.py](file:///d:/Repository/track-b-live-chart/backend/scripts/run_phase25_survivorship_validation_l1_l5_l6.py)

> **STRICT UNIT DISCIPLINE:**
> - **Avg Trade Net (`%`)**: Mean per-trade net return after Zerodha/Upstox CNC fees + `15 bps/side` slippage (NOT annualised).
> - **Portfolio Post-Tax CAGR (`%`)**: Compounded annual growth rate of `₹10L` paper account after fees, slippage, `20%` STCG tax on positive closed trades, and `0%` idle cash yield.
> - **Benchmark Excess (`%` / `pp`)**: Compared over **identical entry/exit dates** (trade-level) or **identical span** (portfolio-level).

### Table 2A — Current-Only vs Survivorship-Inclusive Comparison (Exact Unchanged Phase 2.4 Rules)

| Strategy | Universe Lens | `N` (`IS`/`OOS`) | Delisted Traded | Avg Trade Net (Z / U) | Cost×2 (Z) | 20-Seed Placebo | Full Excess vs Placebo | OOS Excess vs Placebo | Ex-Top-3 Post-Tax vs MS400 | Port Post-Tax CAGR (vs N500 / MS400 TRI) | Port Max DD (vs MS400 TRI) | Blocks / `N_eff` | Block 95% CI | NW `t` / `q` / DSR | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|
| **`L1_MOM_120_5`** *(60D, price-only)* | Current Only | `400` (`270`/`130`) | `0` | `+7.24% / +7.19%` | `+6.73%` | `+3.74%` | `+3.50%` | `+3.78%` | `-0.08%` | `10.12%` *(13.77 / 16.62)* | `-29.0%` *(-49.2%)* | `40 / 40.0` | `[+2.05, +12.47]` | `+2.92 / — / 0.95` | `WATCH` |
| **`L1_MOM_120_5`** *(60D, price-only)* | **+ Genuine Delisted** | `401` (`271`/`130`) | **`23`** *(1 delist exit)* | **`+7.51% / +7.45%`** | `+7.00%` | `+3.80%` | **`+3.71%`** | **`+3.80%`** | **`+0.12%`** | **`10.38%`** *(13.77 / 16.62)* | **`-29.0%`** *(-49.2%)* | `77 / 48.0` | `[+2.77, +12.21]` | `+3.07 / 0.0046 / 0.96` | **`WATCH`** |
| **`L1_MOM_120_5`** *(60D, price-only)* | **Full BhavCopy (2,752)** | `401` (`271`/`130`) | **`22`** *(1 delist exit)* | **`+7.22% / +7.16%`** | `+6.71%` | `+3.49%` | **`+3.73%`** | **`+3.46%`** | **`-0.10%`** | **`10.03%`** *(13.77 / 16.62)* | **`-29.0%`** *(-49.2%)* | `77 / 48.0` | `[+2.34, +11.90]` | `+2.99 / 0.0060 / 0.95` | **`WATCH`** |
| **`L5_FUND_INFLECT`** *(60D, XBRL gap)* | Current Only | `171` (`58`/`113`) | `0` | `+9.60% / +9.54%` | `+9.09%` | `+3.71%` | `+5.88%` | `+6.71%` | `+0.84%` | `11.69%` *(15.97 / 23.04)* | `-16.3%` *(-40.0%)* | `60 / 43.1` | `[+5.11, +14.61]` | `+3.34 / — / 0.91` | `WATCH` |
| **`L5_FUND_INFLECT`** *(60D, XBRL gap)* | **+ Genuine Delisted** | `170` (`57`/`113`) | `0`* | **`+10.44% / +10.38%`** | `+9.92%` | `+4.48%` | **`+5.96%`** | **`+5.97%`** | **`+1.65%`** | **`12.66%`** *(15.97 / 23.04)* | **`-14.1%`** *(-40.0%)* | `60 / 43.0` | `[+6.05, +15.31]` | `+3.87 / 0.0006 / 0.98` | **`WATCH`** |
| **`L5_FUND_INFLECT`** *(60D, XBRL gap)* | **Full BhavCopy (2,752)** | `168` (`57`/`111`) | `0`* | **`+10.10% / +10.04%`** | `+9.58%` | `+3.80%` | **`+6.29%`** | **`+6.34%`** | **`+1.46%`** | **`12.24%`** *(15.97 / 23.04)* | **`-15.1%`** *(-40.0%)* | `59 / 42.0` | `[+5.78, +14.78]` | `+3.81 / 0.0008 / 0.98` | **`WATCH`** |
| **`L6_PEAD_DRIFT`** *(60D, N<100, XBRL gap)* | Current Only | `98` (`19`/`79`) | `0` | `+12.55% / +12.49%` | `+12.03%` | `+3.22%` | `+9.32%` | `+10.45%` | `+3.19%` | `12.84%` *(14.37 / 21.95)* | `-11.5%` *(-22.5%)* | `18 / 11.3` | `[+5.62, +20.31]` | `+2.99 / — / 0.99` | `WATCH` |
| **`L6_PEAD_DRIFT`** *(60D, N<100, XBRL gap)* | **+ Genuine Delisted** | `98` (`19`/`79`) | `0`* | **`+12.55% / +12.49%`** | `+12.03%` | `+3.42%` | **`+9.12%`** | **`+10.01%`** | **`+3.19%`** | **`12.84%`** *(14.37 / 21.95)* | **`-11.5%`** *(-22.5%)* | `18 / 11.3` | `[+5.62, +20.31]` | `+2.99 / 0.0047 / 0.99` | **`WATCH`** |
| **`L6_PEAD_DRIFT`** *(60D, N<100, XBRL gap)* | **Full BhavCopy (2,752)** | `94` (`19`/`75`) | `0`* | **`+12.52% / +12.47%`** | `+12.01%` | `+3.87%` | **`+8.65%`** | **`+9.51%`** | **`+2.85%`** | **`12.44%`** *(14.37 / 21.95)* | **`-12.2%`** *(-22.5%)* | `18 / 10.9` | `[+5.12, +20.95]` | `+2.81 / 0.0079 / 0.98` | **`WATCH`** |
| **`BW25_WASHOUT`** *(20D, price-only)* | Current Only | `255` (`170`/`85`) | `0` | `+3.81% / +3.79%` | `+3.32%` | `+1.74%` | `+2.07%` | `+1.94%` | `-0.07%` | `7.17%` *(13.69 / 16.10)* | `-30.1%` *(-49.2%)* | `51 / 51.0` | `[-0.82, +8.06]` | `+2.33 / — / 0.43` | *(illusion)* |
| **`BW25_WASHOUT`** *(20D, price-only)* | **+ Genuine Delisted** | `260` (`175`/`85`) | **`35`** | **`+1.78% / +1.75%`** | `+1.29%` | `+1.63%` | **`+0.15%`** | `+2.60%` | **`-1.92%`** | **`0.93%`** *(13.69 / 16.10)* | **`-82.8%`** *(-49.2%)* | `52 / 52.0` | `[-2.37, +6.17]` | `+1.01 / 0.3125 / 0.04` | **`DROP`** |

*\*Note on `L5` and `L6`: `0` delisted stocks triggered because only `30` of `78` liquid genuine delisted stocks have PIT quarterly XBRL in PostgreSQL. Under a severe `-25%` 60D distress stress on the entire `4.97%` Top-250 delisted share, stressed excess vs placebo remains `+4.20%` (`L5`) and `+7.26%` (`L6`).*

### Table 2B — Regime Stability (`SURVIVORSHIP_INCLUSIVE_GENUINE_DELISTED`, Avg Net Trade Return Zerodha)

| Strategy | BULL Regime | SIDEWAYS Regime | BEAR Regime | IS (`<= 2022`) | OOS (`>= 2023`) | OOS/IS Ratio |
|---|---:|---:|---:|---:|---:|---:|
| `L1_INTERMEDIATE_MOM_120_5` | `+7.59%` (`N=210`) | `+4.01%` (`N=138`) | `+16.29%` (`N=53`) | `+6.67%` | `+9.25%` | `1.39` |
| `L5_FUNDAMENTAL_INFLECTION` | `+9.05%` (`N=80`) | `+8.53%` (`N=58`) | `+17.35%` (`N=32`) | `+9.40%` | `+10.96%` | `1.17` |
| `L6_EARNINGS_DRIFT_PEAD` | `+15.16%` (`N=46`) | `+13.85%` (`N=36`) | `+2.08%` (`N=16`) | `+7.33%` | `+13.80%` | `1.88` |
| `BW25_LARGEMID_20D` *(DROPPED)* | `+3.92%` (`N=65`) | **`-4.05%`** (`N=105`) | `+7.03%` (`N=90`) | `+0.56%` | `+4.28%` | `7.61` *(IS died)* |

---

## Items 3 & 4 — Corporate-Action & Position-Sizing Backtester Repairs + Clean Reruns

Code repairs: [corporate_actions.py](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/corporate_actions.py), [backtester.py](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/backtester.py)  
Regression tests: [test_phase25_ca_and_sizing_integrity.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_phase25_ca_and_sizing_integrity.py)  
Rerun artifact: [PHASE25_RERUNS_MB_COHORT_AND_SCORECARD.json](file:///d:/Repository/track-b-live-chart/artifacts/evolution/PHASE25_RERUNS_MB_COHORT_AND_SCORECARD.json)

### Exact Root Causes Repaired
1. **Reliance Oct-28-2024 1:1 Bonus Double-Adjustment:** Official NSE BhavCopy confirms raw Reliance dropped `2655.70 → 1337.00` on `2024-10-28`, while Upstox `chart_candles` ALREADY stored split/bonus-adjusted prices (`1327.85 → 1337.00`). Legacy `CorporateActionManager.adjust_candle_series()` blindly multiplied pre-`2024-10-28` candles by `0.5` a second time, fabricating a `+98.28%` overnight jump. **Fix:** `_is_action_already_reflected_in_series()` checks log-space continuity across `ex_date` before applying any adjustment, plus `REVERSE_SPLIT`, `SYMBOL_CHANGE`, `DELISTING`, `custom_price_factor`, and bidirectional discontinuity detection (`>= 20%` drops AND `>= 35%` upward jumps). Verified on live DB `RELIANCE`: `already_provider_adjusted_detected_skipped_double_adj = true`, `unexplained_discontinuities_after_fix = 0`.
2. **1-Share Dust-Order & Double-Slippage Bug:** Legacy `SwingBacktester` allocated leftover cash to 1-share trades (e.g., `TATASTEEL ₹106.70` hit `+9.94% TARGET_HIT` → `-56.75%` net after `₹65` fees) and deducted slippage twice. **Fix:** enforced `min_order_notional_inr` (`₹10,000` default for ₹5L portfolio), `max_round_trip_cost_pct = 1.5%`, `5%` daily volume partial-fill cap, duplicate open-symbol block, severe CA-seam entry guard (`>= 35%`), and single slippage deduction (`slippage_pct = 0.0` passed to `cost_model`).

### Clean Post-Repair Rerun Results (`2022-01-03..2026-06-30`, Strictly Pre-Holdout)

| Strategy & Scope | Before (Contaminated) | After (Clean Post-Repair) | Trades | Win Rate | Profit Factor | Port Return / CAGR | Max DD | Min Order Notional | Dust Skips | Verdict |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **`PRICE_ACTION_WYCKOFF_SPRING`** (RELIANCE, Upstox) | `+5.927%` *(fake +98.3% bonus)* | **`-0.503%`** avg (`-2.13%` med) | `17` | `29.4%` | `0.694` | `-9.09% / -2.10%` | `-15.85%` | `₹85,288` | `0` | **`DROP`** |
| **`PRICE_ACTION_WYCKOFF_SPRING`** (NIFTY_50, Zerodha) | *(contaminated)* | **`-0.231%`** avg (`-1.57%` med) | `109` | `32.1%` | `0.846` | `-22.73% / -5.59%` | `-31.88%` | `₹10,505` | `215` | **`DROP`** |
| **`PRICE_ACTION_WYCKOFF_SPRING`** (NIFTY_50, Upstox) | *(contaminated)* | **`-0.273%`** avg (`-1.64%` med) | `109` | `32.1%` | `0.838` | `-23.87% / -5.90%` | `-32.64%` | `₹10,002` | `215` | **`DROP`** |
| **`VOLUME_LIQUIDITY_SWEEP`** (NIFTY_50, Zerodha) | `-5.743%` (`PF 0.21`, 1-sh dust) | **`-0.081%`** avg (`-1.83%` med) | `181` | `38.1%` | `0.820` | `-36.12% / -9.50%` | `-53.38%` | `₹10,040` | `163` | **`DROP`** |
| **`VOLUME_LIQUIDITY_SWEEP`** (NIFTY_50, Upstox) | `-5.743%` (`PF 0.21`, 1-sh dust) | **`-0.117%`** avg (`-1.85%` med) | `180` | `38.3%` | `0.812` | `-37.57% / -9.97%` | `-54.08%` | `₹11,147` | `163` | **`DROP`** |

---

## Item 5 — Multibagger V2 Exact Same-Cohort 5x Winner Retention (All 5 Individual Windows)

Locked `MB_V2` (`backend/app/multibagger/v2_spec.py`) remains **100% untouched** and strictly **`FAIL` (`2/5` windows)**.

### Why Did `8/39` vs `21/27` Denominators Differ?
`EXIT_V1_LOCKED_1Q` churned slots rapidly on 1-quarter hair-trigger exits (`44–95` positions/window), rotating through `39` potential 5x stocks across the 4 unseen windows (`WF1+WF2+WF3+WF5`) yet retaining only `9/39` (`23.1%`). `EXIT_V5_THESIS_INVAL_ONLY` held positions longer (`22–34` positions/window), leaving fewer open slots to enter additional stocks — yet STILL captured **`21` total 5x winners** (more than double `V1`'s `9`!) and on the **exact identical `27`-stock common intersection entered by all 5 variants**:

| Exit Variant | Identical Common Cohort (`N = 27`, Unseen 4 Windows) | V1 Original Cohort Conditional on Entry (`N = 39` V1 Orig) |
|---|---:|---:|
| `EXIT_V1_LOCKED_1Q` *(Locked Baseline)* | **`4 / 27` (`14.8%`)** | `9 / 39` (`23.1%` entered `39`) |
| `EXIT_V2_2Q_CONFIRM` | **`10 / 27` (`37.0%`)** | `14 / 35` (`40.0%` entered `35`) |
| `EXIT_V3_3Q_CONFIRM` | **`15 / 27` (`55.6%`)** | `18 / 33` (`54.5%` entered `33`) |
| `EXIT_V4_FUNDAMENTAL_COMPOSITE` | **`12 / 27` (`44.4%`)** | `15 / 30` (`50.0%` entered `30`) |
| **`EXIT_V5_THESIS_INVAL_ONLY`** | **`21 / 27` (`77.8%`, `+63.0 pp` vs V1!)** | **`21 / 28` (`75.0%` entered `28`, `53.8%` of all `39`)** |

### All 5 Individual Walk-Forward Windows (Post-Tax CAGR, Max DD & Common-Cohort 5x Retention)

| Window (`Flag`) | Benchmarks (`N500 / MS400 TRI`, `MS400 DD`) | `V1 (1Q Locked)` CAGR / DD / Common 5x | `V2 (2Q)` CAGR / DD / Common 5x | `V3 (3Q)` CAGR / DD / Common 5x | `V4 (Composite)` CAGR / DD / Common 5x | `V5 (Thesis Inval)` CAGR / DD / Common 5x |
|---|---|---|---|---|---|---|
| **`WF1_2016_PRE_COVID`** *(Unseen)* | `14.27% / 15.77%`, `-49.15%` | `9.61%` / `-43.25%` / `0/2` (`0%`) | `13.06%` / `-43.55%` / `1/2` (`50%`) | `10.70%` / `-41.72%` / `1/2` (`50%`) | `10.91%` / `-41.13%` / `1/2` (`50%`) | `13.34%` / `-40.81%` / **`2/2` (`100%`)** |
| **`WF2_2018_MIDCAP_BEAR`** *(Unseen)* | `11.79% / 13.17%`, `-43.68%` | `28.03%` / `-43.25%` / `1/6` (`17%`) | `31.18%` / `-43.55%` / `3/6` (`50%`) | `30.11%` / `-41.72%` / `4/6` (`67%`) | `24.61%` / `-41.13%` / `2/6` (`33%`) | `31.60%` / `-40.81%` / **`5/6` (`83%`)** |
| **`WF3_2019_PRE_CRASH_PEAK`** *(Unseen)* | `18.01% / 26.94%`, `-39.97%` | `55.56%` / `-30.62%` / `1/12` (`8%`) | `58.90%` / `-32.38%` / `4/12` (`33%`) | `59.21%` / `-32.38%` / `7/12` (`58%`) | `53.71%` / `-30.62%` / `5/12` (`42%`) | `60.08%` / `-32.38%` / **`10/12` (`83%`)** |
| **`WF4_2021_ALREADY_SEEN`** *(⚠ ALREADY SEEN IN V1)* | `15.29% / 21.49%`, `-22.52%` | `54.92%` / `-35.19%` / `6/12` (`50%`) | `51.12%` / `-34.86%` / `7/12` (`58%`) | `56.67%` / `-32.96%` / `10/12` (`83%`) | `55.42%` / `-34.45%` / `11/12` (`92%`) | `57.21%` / `-31.63%` / **`12/12` (`100%`)** |
| **`WF5_2022_RATE_HIKE_TRAIL`** *(Unseen)* | `12.29% / 17.09%`, `-22.52%` | `34.35%` / `-35.13%` / `2/7` (`29%`) | `32.81%` / `-35.39%` / `2/7` (`29%`) | `33.19%` / `-33.69%` / `3/7` (`43%`) | `28.05%` / `-33.65%` / `4/7` (`57%`) | `31.29%` / `-31.32%` / **`4/7` (`57%`)** |

*Concrete stock-level examples from common cohort:* `PGEL` (`6.84x` B&H: `V1` exited at `1.39x`, `V5` held `6.80x`), `GRAVITA` (`12.11x` B&H: `V1` exited at `6.25x` on one `-546 bps` OPM quarter, `V5` held `12.05x`), `FACT` (`7.14x` B&H: `V1` exited at `2.59x`, `V5` held full run). Despite this clear exit improvement, `V5` still breaches the `<= 5 pp` drawdown cap vs MS400 in `WF4` (`-9.11 pp`) and `WF5` (`-8.80 pp`) and lags MS400 in `WF1` (`-2.43 pp`), so **`0` Multibagger variants pass the strict 4/5 gate**.

---

## Item 6 — Reconciled Full Strategy Scorecard (Corrected Monthly Blocks + Consistent Units)

All **`119`** strategies across all 4 domains reconciled cleanly in [PHASE25_RERUNS_MB_COHORT_AND_SCORECARD.json](file:///d:/Repository/track-b-live-chart/artifacts/evolution/PHASE25_RERUNS_MB_COHORT_AND_SCORECARD.json), repairing weekday-chaining on all **`12`** affected strategies (e.g., `strat_ema_trend_pullback`: `1` stale gap-5d episode → `54` monthly blocks, `N_eff = 45.9`; `DELIVERY_FLOW`: `2` → `26` blocks, `N_eff = 19.5`).

### Final Unified Classification Across Market Lab (`2026-12-29`)

| Classification | Count | Strategies / Summary |
|---|---:|---|
| **`KEEP`** | **`0`** | **Zero strategies approved for live trading or real capital.** |
| **`WATCH`** *(Research / Paper-Forward Only)* | **`4`** | `L6_EARNINGS_DRIFT_PEAD` *(60D, locked prospective forward test before 2027-01-08; `N=98/94 < 100`, XBRL delisted gap)*, `L5_FUNDAMENTAL_INFLECTION` *(60D, `N=170/168`, XBRL delisted gap)*, `L1_INTERMEDIATE_MOM_120_5` *(60D price-only, 100% survivorship-verified, trails MS400 post-tax CAGR)*, `MB_V2_INFLECTION_LOCKED` *(strict gate `FAIL` 2/5; paper-only exit research `V5` only)*. |
| **`DROP`** | **All Others** | All 1–5D NSE Swing strategies, all 10D–20D swing tests (`0/16` + **`BW25_LARGEMID_20D` killed by delisted stocks**), **`PRICE_ACTION_WYCKOFF_SPRING`** (post-repair `-0.23%`), **`VOLUME_LIQUIDITY_SWEEP`** (post-repair `-0.08%`), all Index F&O strategies (`0` surviving costs). |

---

## Governance & Integrity Verification Checklist

- **Sealed Holdout Uses:** `0` (`rf_global_ledger.sealed_holdout_used_count = 0`, `sealed_holdout_voided = False`, `180/180` registry runs `uses_sealed_holdout = False`).
- **Frozen Files Modified:** `0` bytes across `v2_spec.py`, `nse_swing/{scoring,scanner,rules_engine,config}.py`, `research_factory/spec.py`, and `research_cost_model_v1.yaml`.
- **Live Broker Order Routes:** `0`.
- **Servers / Standalone Worker:** FastAPI (`:8000`) & Vite (`:5173`) untouched; standalone Evolution worker remains `STOPPED`.
- **Backend Full Regression Suite (`58` test files):** **`593 / 593` PASSED (`0` failures, `exit code 0`)**, including new Phase 2.5 tests [test_phase25_ca_and_sizing_integrity.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_phase25_ca_and_sizing_integrity.py) and [test_l6_forward_spec_and_logger.py](file:///d:/Repository/track-b-live-chart/backend/tests/test_l6_forward_spec_and_logger.py).
- **Frontend Production Build (`tsc -b && vite build`):** `PASS` (`exit code 0`, `1,634` modules built cleanly).
- **Locked `L6` Forward Spec Integrity:** Verified via `log_l6_pead_forward_signal.py --verify` (`SHA-256: 4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936`, `chain_valid = true`, `records_logged = 0`, `chain_head = GENESIS`).
