# L6 PEAD — PRE-ACTIVATION IMPLEMENTATION CONFORMANCE REPORT & DAILY RUNNER CERTIFICATION

> **Display Name:** `L6 — Earnings Growth and Post-Announcement Drift (PEAD-inspired)`  
> **Locked Machine ID:** `L6_EARNINGS_DRIFT_PEAD` *(unchanged)*  
> **Locked YAML File:** [l6_pead_forward_spec_2026_12_29.yaml](file:///d:/Repository/track-b-live-chart/backend/config/l6_pead_forward_spec_2026_12_29.yaml) *(0 bytes modified)*  
> **Verified Immutable SHA-256:** `4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936`  
> **Production Ledger State:** `0` records · `chain_head = GENESIS` · `chain_valid = true` *(untouched; zero dummy or historical entries)*  
> **Execution Mode:** `PAPER_ONLY_ZERO_LIVE_ORDERS` · **Real Capital Approved:** `₹0`  
> **Overall Pre-Activation Readiness:** **`PASS (8 / 8 Conformance Items + Automated Daily Runner + Scratch Parity Verified)`** *(Note: Git remote push requires user remote URL — see Section 4)*

---

## 1. Eight-Point Pre-Activation Implementation Conformance Scorecard

| # | Audit Area | Status | Implementation & Verification Proof |
|---|---|---|---|
| **1** | **Filing-Time Point-in-Time Correctness** | **`PASS`** | Strictly uses official NSE Exchange Dissemination Time (`exchdisstime` / `creation_Date`), NEVER date-only timestamps or Exchange Received Time (`broadCastDate` / `filingDate`). Signal session `T` is resolved as the first NSE trading session whose `15:30:00 IST` close occurs strictly AFTER `dissemination_ts_ist` ([l6_pead_engine.py](file:///d:/Repository/track-b-live-chart/backend/app/strategy_evolution/l6_pead_engine.py)). Unit-tested across all 6 scenarios (before-market, intraday, after-market, weekend, Republic Day holiday, late exchange dissemination) plus live NSE XBRL proof (`INT:222626`, `LIBAS`, `dissemination_ts_ist = 2026-12-29T16:24:22+05:30` → rolled to `2026-12-30` with exact `document_sha256`). Revisions/amendments logged separately as `FILING_AMENDMENT_OBSERVED` and NEVER overwrite original PIT signals. |
| **2** | **Execution Conformance & Exact 60-Session Indexing** | **`PASS`** | Explicit 1-indexed holding-session sequence via `build_holding_session_sequence()` (`Holding Day 1` = `T+1` Regular Open `+ 15 bps` tick-rounded UP; `Holding Day 60` = exact `60th` NSE trading session Close `- 15 bps` tick-rounded DOWN, skipping weekends & 2027 NSE holidays). Enforces NSE tick-size rules (`₹0.01 < ₹250`, `₹0.05 >= ₹250`), integer shares, `min_order_notional_inr = ₹10,000`, `10`-slot cap, duplicate-symbol block, AND strict `[low, high]` OHLC-range & circuit-lock fill checks (zero fabricated fills; caught `9` unexecutable bars in scratch dry-run including `SUZLON` and `GVT&D` upper-circuit locks!). |
| **3** | **Suspended, Delisted & Acquired 3-State Handling** | **`PASS`** | `evaluate_paper_exit_resolution()` enforces 3 explicit outcomes: `EXIT_EXECUTED`, `CORPORATE_ACTION_SETTLEMENT` (verified official payout + circular reference), and `UNREALIZABLE_POSITION` (preserves unresolved position with `valuation_status = STALE_UNREALIZABLE` and explicit `[₹0.00, last_recorded_close]` uncertainty range — NEVER quietly books last traded close as a cash sale), plus `EXIT_DEFERRED_CIRCUIT_OR_RANGE` on lower-circuit locks. |
| **4** | **Itemised Zerodha Costs, Tax Law (2025 s.196) & Official TRI** | **`PASS`** | Full buy+sell itemised calculation verified below (`0.2499%` statutory/broker + `0.320%` slippage = `0.5703%` all-in). DP fee `₹15.34` explicitly deduplicated **once per `(sell_date, isin)`**. Tax explicitly labeled under **Income-tax Act, 2025, Section 196** (effective 1 Apr 2026, `20%` STCG) as a conservative per-positive-trade paper tax reserve assumption (NOT a full statutory annual personal tax calculation). Official **`NIFTY MIDSMALLCAP 400 TRI`** retrieved live from NiftyIndices (`1,340` historical obs + `26,479.93` on `2026-12-29`); `compute_benchmark_return_non_mixing()` hard-raises on any attempt to mix TRI and price-index observations. |
| **5** | **Signal Completeness & Deterministic Ranking Audit** | **`PASS`** | `rank_and_select_l6_candidates()` logs **EVERY qualifying candidate** (`SIGNAL_LOGGED` or `SIGNAL_REJECTED`) with exact `signal_rank`, `top250_rank`, `available_slots_before/after`, `existing_position_conflict`, and exact rejection reason (`CAPACITY_FULL_10_SLOTS`, `DUPLICATE_OPEN_SYMBOL`). Deterministic tie-break `(-day0_ret_pct, -tv60_cr, symbol)` proved invariant to input shuffling. Scratch dry-run logged all `166` qualifying signals (`27` rejected for capacity = `16.27%`). |
| **6** | **Ledger Integrity, Date Bounds & External Anchoring** | **`PASS`** | Locked YAML SHA-256 enforced fail-closed on every run. Fixed future-date bug: `signal_date > today_ist` strictly raises `FUTURE DATE FORBIDDEN`; `dissemination_ts_ist > now_ist` raises `UNPUBLISHED FILING FORBIDDEN`. Aligned lag ceiling to spec: `0..3` calendar days (`lag > 3` raises `BACKFILL FORBIDDEN`, with optional `--strict-same-session` for `lag == 0`). Idempotent restart protection via deterministic `dedup_key` (zero duplicate rows). Independent chain-head anchors written to `backend/config/l6_anchors/l6_chain_anchors.jsonl` + `~/.marketlab_anchors/l6_pead_chain_anchors.jsonl`; full-file rewrite attack proved caught by `verify_anchors_against_ledger()`. |
| **7** | **Non-Gating Statistical Diagnostics** | **`PASS`** | Preserves the exact 3 locked PASS criteria untouched (`>= 40` trades, `Ex-Top-3 > 0`, `DD <= 5 pp` worse than MS400 TRI) while outputting `unique_companies`, `unique_fiscal_quarters`, `unique_earnings_seasons`, `independent_market_episodes`, `effective_sample_size_kish_neff`, `top_3_contribution_pct_of_total_excess`, `max_single_stock_trade_share_pct`, `sector_exposure_pct`, `signal_rejection_rate_due_to_capacity_pct`, cumulative portfolio vs TRI return, and explicit independence warning that `40` trades != `40` independent observations. |
| **8** | **Operational Activation (Independent EOD Schedule)** | **`PASS`** | Dedicated Windows Scheduled Task **`MarketLab_L6_PEAD_Daily_EOD`** registered (`State = Ready`, `LogonType = Interactive`, `StartWhenAvailable = True`, Mon–Fri `18:30 IST`), completely independent of the stopped Evolution worker ([install_l6_daily_schedule.ps1](file:///d:/Repository/track-b-live-chart/backend/scripts/install_l6_daily_schedule.ps1)). Live read-only probe passed all connectors ([L6_PRE_ACTIVATION_LIVE_PROBE.json](file:///d:/Repository/track-b-live-chart/artifacts/evolution/L6_PRE_ACTIVATION_LIVE_PROBE.json)): `1,782` official NSE filings, live XBRL parse, `2,833` BhavCopy EQ stocks, official MS400 TRI `26,479.93`. Daily run log (`l6_daily_run_log.jsonl`) records every run including `0`-signal days; failures/missing data emit structured alerts (`l6_alerts.jsonl` + stderr + non-zero exit). Production ledger remains strictly at `GENESIS` (`0` records). |

---

## 2. Independent Itemised Zerodha CNC Cost & Tax Reserve Demonstration (`2027` Schedule)

Computed directly via `compute_zerodha_cnc_itemized_round_trip()` (`200` shares `INFY` `INE009A01021`, entry `2027-01-13` raw open `₹500.00` → fill `₹500.75`, exit `2027-04-12` raw close `₹560.00` → fill `₹559.15`; buy turnover `₹1,00,150.00`, sell turnover `₹1,11,830.00`):

| Charge / Accounting Component | Buy Leg (`2027-01-13`) | Sell Leg (`2027-04-12`) | Round-Trip Total | Governing Schedule |
|---|---:|---:|---:|---|
| Delivery Brokerage | `₹0.00` | `₹0.00` | `₹0.00` | Zerodha Equity Delivery (`₹0`) |
| Securities Transaction Tax (STT) | `₹100.15` | `₹111.83` | `₹211.98` | `0.10%` buy & sell |
| Stamp Duty | `₹15.02` | `₹0.00` | `₹15.02` | `0.015%` buy-only |
| NSE Exchange Transaction Charge | `₹3.0745` | `₹3.4331` | `₹6.5076` | `0.0030699%` (`>= 2026-03-01`) |
| NSE IPFT | `₹0.000100` | `₹0.000112` | `₹0.000212` | `₹0.01 / crore` |
| SEBI Turnover Fee | `₹0.1001` | `₹0.1118` | `₹0.2119` | `₹10 / crore` |
| GST (`18%` on brokerage + txn + IPFT + SEBI) | `₹0.5714` | `₹0.6381` | `₹1.21` | `18%` statutory GST |
| CDSL / Zerodha DP Charge *(once per scrip/sell-day)* | `₹0.00` | `₹15.34` | `₹15.34` | `₹15.34` once per `(sell_date, isin)`; `₹0.00` on 2nd same-day sell |
| **Total Statutory & Broker Charges** | **`₹118.92`** | **`₹131.35`** | **`₹250.27` (`0.2499%`)** | Verified unit test `test_item4_*` |
| Adverse Slippage (`15 bps/side`, tick-rounded) | `₹150.00` | `₹170.00` | `₹320.00` | Raw open `₹500.00 → ₹500.75`; raw close `₹560.00 → ₹559.15` |
| **All-In Friction** | — | — | **`₹570.27` (`0.5703%`)** | — |
| **Gross P&L (Raw Open→Close)** | — | — | **`₹12,000.00`** | — |
| **Pre-Tax Net P&L / Return** | — | — | **`₹11,429.73` (`+11.4126%`)** | — |
| **Conservative 20% Paper Tax Reserve** | — | — | **`₹2,285.95`** | **Income-tax Act, 2025, Section 196** *(per-positive-trade paper reserve assumption, NOT statutory annual tax with loss set-off)* |
| **Post-Tax Net P&L / Return** | — | — | **`₹9,143.78` (`+9.1301%`)** | — |

---

## 3. Historical Scratch-Ledger Dry-Run Parity Proof (`2021-02-01..2026-06-30`)

Full artifact: [L6_PRE_ACTIVATION_SCRATCH_DRY_RUN.json](file:///d:/Repository/track-b-live-chart/artifacts/evolution/L6_PRE_ACTIVATION_SCRATCH_DRY_RUN.json)  
Scratch ledger written strictly to `backend/.cache/l6_scratch_dry_run_ledger.jsonl` (`355` records, valid SHA-256 chain); **production ledger remained `0` records / `GENESIS`**.

| Verification Metric | Verified Result | Notes |
|---|---|---|
| Phase 2.4 Exact Signal Parity (`2021-02-01..2026-06-30`) | **`98 / 98` (`100%` exact match)** | Runner's Phase 2.4 reference pass reproduced all `98` trades identically |
| Runner Strict Conformance Overlap vs Phase 2.4 | **`97 / 98` (`98.98%`)** | Strict Holding-Day-60 (`entry_di + 59`) + OHLC/circuit fill check |
| Total Qualifying Candidates Logged (Selected + Rejected) | **`166`** (`104` selected, `27` capacity-rejected = `16.27%`) | Zero hidden signal selection bias |
| Unfilled Entries Blocked by Circuit / OHLC Range Guard | **`9`** | Included upper-circuit locks on `SUZLON` (`2025-01-30`) and `GVT&D` (`2025-07-30`, `2025-07-31`) |
| Restart Idempotency Test | **`PASS`** (`0` duplicates on replay) | Verified identical record count & chain head after restart replay |
| Benchmark Series Retrieved | **`OFFICIAL_NSE_MIDSML400_TRI`** | `1,340` actual official daily TRI observations from NiftyIndices (`0` proxy mixing) |
| Non-Gating Diagnostics (85 strict closed trades) | `56` unique cos · `20` quarters · `17` episodes · `Kish N_eff = 10.55` | `Top-3` = `52.89%` of excess; cumulative cash-dragged portfolio `+79.72%` vs 100%-invested MS400 TRI `+191.95%` *(note: `-3.67%` closed-trade DD vs `-11.46%` daily MTM DD in Phase 2.5)* |

---

## 4. External Remote Timestamp Status & Exact Push Command

- `git remote -v` returned **no configured remote** on this local repository (`d:\Repository\track-b-live-chart`).
- To anchor the locked specification commit (`2907ed4`) and this pre-activation conformance commit externally on GitHub/GitLab, run:
  ```powershell
  git remote add origin <YOUR_PRIVATE_OR_PUBLIC_GIT_REMOTE_URL>
  git push -u origin main
  ```
- **Zero locked-YAML modifications:** `l6_pead_forward_spec_2026_12_29.yaml` SHA-256 remains byte-for-byte `4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936`.
