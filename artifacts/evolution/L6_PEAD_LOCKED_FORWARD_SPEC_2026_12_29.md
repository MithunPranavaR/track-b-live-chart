# LOCKED PROSPECTIVE FORWARD-TEST SPECIFICATION — `L6_EARNINGS_DRIFT_PEAD`

> **STATUS:** `LOCKED & COMMITTED (PAPER-ONLY · ZERO REAL CAPITAL)`  
> **Committed Date (IST):** `2026-12-29` *(strictly prior to `2027-01-08` Q3 FY27 NSE earnings season)*  
> **Machine Spec File:** [l6_pead_forward_spec_2026_12_29.yaml](file:///d:/Repository/track-b-live-chart/backend/config/l6_pead_forward_spec_2026_12_29.yaml)  
> **SHA-256 Digest (Immutable):** `4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936`  
> **Append-Only Hash-Chained Logger:** [log_l6_pead_forward_signal.py](file:///d:/Repository/track-b-live-chart/backend/scripts/log_l6_pead_forward_signal.py)  
> **Ledger File:** `artifacts/evolution/l6_pead_forward_ledger.jsonl` *(append-only; backfill and deletion forbidden)*

---

## 1. Non-Negotiable Governance Rules

1. **Zero Tuning:** Not a single entry filter, holding period, stop rule, universe threshold, cost assumption, or sizing rule may be modified once committed. Any edit changes the YAML SHA-256 digest and **invalidates this forward test**, forcing a brand-new forward test from `0` trades.
2. **Paper-Only / Zero Live Orders:** All trades are recorded strictly in the append-only paper ledger. Zero real money may be risked until all three locked PASS criteria are met.
3. **Zero Backfill / Zero Deletion:** Every qualifying signal MUST be logged on its actual signal date (`T`, EOD after official exchange filing broadcast). Signals older than 3 calendar days are rejected by the logger unless explicitly rejected as invalid backfill; entries cannot be edited or deleted without breaking the SHA-256 hash chain.
4. **Sealed Holdout Untouched:** `sealed_holdout_uses = 0` across all 4 Evolution domains and `rf_global_ledger` (`2026-07-01..2026-12-18` untouched).

---

## 2. Pre-Activation Delisted-Rerun Kill-Switch Check (`2026-12-29`)

Before green-lighting this prospective paper test, `L6_EARNINGS_DRIFT_PEAD` was re-tested on the reconstructed 10.5-year official NSE Equity BhavCopy panel (`2,597/2,597` sessions, `2016-01-01..2026-06-30`, `365` genuine delisted/merged stocks + `737` recent IPO/stitched stocks; see [PHASE25_L1_L5_L6_SURVIVORSHIP_VALIDATION.json](file:///d:/Repository/track-b-live-chart/artifacts/evolution/PHASE25_L1_L5_L6_SURVIVORSHIP_VALIDATION.json)):

| Universe Lens | Trades | Delisted Traded | Avg Trade Net (Zerodha) | 20-Seed Matched Placebo | Full Excess vs Placebo | OOS Excess vs Placebo | Ex-Top-3 Post-Tax Excess vs MS400 TRI | Portfolio Max DD vs MS400 TRI | NW `t` | DSR (`793` trials) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `CURRENT_UNIVERSE_ONLY` (1,650 active) | 98 | 0 | `+12.55%` | `+3.22%` | `+9.32%` | `+10.45%` | `+3.19%` | `-11.46%` vs `-22.52%` (`+11.06 pp`) | `+2.99` | `0.99` |
| `SURVIVORSHIP_INCLUSIVE_GENUINE_DELISTED` (+365 genuine delisted) | 98 | 0 | `+12.55%` | `+3.42%` | `+9.12%` | `+10.01%` | `+3.19%` | `-11.46%` vs `-22.52%` (`+11.06 pp`) | `+2.99` | `0.99` |
| `SURVIVORSHIP_INCLUSIVE_FULL_NSE_BHAVCOPY` (2,752 total stocks) | 94 | 0 | `+12.52%` | `+3.87%` | `+8.65%` | `+9.51%` | `+2.85%` | `-12.21%` vs `-22.52%` (`+10.31 pp`) | `+2.81` | `0.98` |

**Honest Limitation & Distress Stress Bound:**
- Only `30` genuine delisted companies have PIT quarterly XBRL records in PostgreSQL (`77` rows), while genuine delisted stocks average `4.97%` of the dynamic Top-250 liquid pool (`78` distinct delisted names). Consequently, `0` delisted companies triggered `L6` historically.
- Under a severe worst-case stress assuming the entire `4.97%` missing-XBRL delisted share triggered at the same rate and suffered `-25%` 60-day distress returns, stressed `L6` net return is `+10.68%` and stressed excess vs matched placebo remains **`+7.26%`**.
- **Kill-Switch Verdict:** **`NOT TRIGGERED — PROCEED WITH LOCKED PAPER FORWARD TEST BEFORE 2027-01-08`**. Live prospective logging is the **only** method that permanently eliminates historical delisted-XBRL survivorship bias.
- **Current Classification:** Strictly **`WATCH`** (`N = 98` / `94` remains below the `N >= 100` historical floor; `Kish N_eff = 11.3`, `18` independent 60D blocks). Zero real capital.

---

## 3. Exact Locked Strategy Rules (Unchanged from Phase 2.4)

| Parameter | Locked Value |
|---|---|
| **Exchange & Segment** | NSE Mainboard Cash Equity (`EQ` series only) |
| **Dynamic PIT Universe** | Daily Top-250 stocks by trailing 60-session average rupee turnover, requiring `TV60 >= ₹5.0 Cr/day` and `Close >= ₹20.0` |
| **Fundamental Trigger** | Official quarterly result XBRL/filing (`broadcast_date` within `[T-1, T]` sessions): `Revenue YoY >= +12.0%` (prior-year revenue `> ₹5.0 Cr`) **AND** `PAT YoY >= +25.0%` (prior-year PAT `> ₹2.0 Cr`) |
| **Day-0 Market Filter** | Close-to-close Day-0 return on signal day `T` strictly in `[+2.0%, +12.0%]` |
| **Ranking Tiebreaker** | Descending Day-0 return (fill free slots only; no duplicate open symbols) |
| **Paper Entry Fill** | Next NSE trading session (`T+1`) Regular Open `+ 15 bps` adverse slippage |
| **Holding Period** | Strictly **`60` NSE trading sessions** fixed hold |
| **Stop-Loss / Trailing / Target Cap** | **`NONE`** (`null`) — Phase 2.4 proved an `-8%` stop destroys the drift edge |
| **Paper Exit Fill** | Close of session `(entry_session + 60) - 15 bps` adverse slippage (or actual last traded close if suspended/delisted/acquired) |
| **Portfolio & Sizing** | `₹10,00,000` paper capital, max `10` concurrent equal-weight slots (`10%` notional per slot, integer shares, `min_order_notional_inr = ₹10,000`, `0%` idle cash yield) |
| **Costs & Tax** | Primary: **Zerodha CNC** (effective-dated STT `0.1%` each side, Stamp `0.015%` buy, NSE txn + IPFT + SEBI + `18%` GST, DP `₹15.34` sell, `15 bps/side` slippage). Secondary audit: **Upstox CNC**. Tax: **20% India STCG** on net positive closed trades (`60` sessions `< 1` year). |
| **Primary Benchmark** | **Nifty MidSmallcap 400 TRI** (`NSE_INDEX|NIFTY MIDSML 400` + `1.00%` dividend yield − `0.25%` TER if TRI unavailable), matched on **exact same entry and exit dates**, post-cost and post-20% STCG |

---

## 4. Exact Locked Pass Criteria (Evaluated Quarterly)

The prospective forward test is judged **PASS** if and **only** if ALL THREE conditions hold simultaneously upon review:

1. **Minimum Sample Size:** At least **`40` closed prospective trades** logged in real time (zero backfilled rows).
2. **Concentration-Proof Benchmark Excess:** Mean post-cost, post-20%-STCG trade excess over matched-date Nifty MidSmallcap 400 TRI **excluding the top 3 winning trades (`Ex-Top-3 Excess`) `> 0.00%`**.
3. **Drawdown Control:** Realized paper portfolio daily max drawdown is **no more than `5.0` percentage points worse** than Nifty MidSmallcap 400 TRI max drawdown over the identical forward period (`portfolio_dd - ms400_dd >= -5.0 pp`).

If **any** of the 3 conditions fails after `>= 40` closed trades, the strategy verdict is **`FAIL / DROP`**.

---

## 5. Append-Only Logger Operations

```powershell
# Verify immutable spec SHA-256 digest & append-only ledger hash-chain integrity:
D:\Repository\track-b-live-chart\backend\.venv\Scripts\python.exe backend\scripts\log_l6_pead_forward_signal.py --verify
```

**Programmatic API (`backend/scripts/log_l6_pead_forward_signal.py`):**
- `append_forward_event(event_type="SIGNAL_LOGGED" | "PAPER_ENTRY_FILL" | "PAPER_EXIT_CLOSE" | "QUARTERLY_REVIEW", symbol=..., signal_date=..., payload=...)` — enforces `signal_date >= today_ist` (rejects historical backfill), embeds immutable `spec_sha256`, and links `prev_sha256` → `record_sha256`.
- `verify_ledger_hash_chain()` — validates unbroken SHA-256 chain from `GENESIS` across every line.
- `evaluate_forward_pass_criteria(closed_trades, portfolio_max_dd_pct=..., index_max_dd_pct=...)` — evaluates the exact 3 locked PASS criteria (`>= 40` trades, `Ex-Top-3 excess > 0`, `portfolio_dd - ms400_dd >= -5.0 pp`).

