# L6 PEAD — FINAL OPERATIONAL READINESS & INTEGRITY REPORT

> **Display Name:** `L6 — Earnings Growth and Post-Announcement Drift (PEAD-inspired)`  
> **Locked Machine ID:** `L6_EARNINGS_DRIFT_PEAD` *(unchanged)*  
> **Audit Date (IST):** `2026-12-30`  
> **Execution Mode:** `PAPER_ONLY_ZERO_LIVE_ORDERS` · **Real Capital Approved:** `₹0`  
> **Strategy Validity Notice:** *This report certifies operational & integrity readiness of the prospective paper experiment ONLY. It does **NOT** validate `L6_EARNINGS_DRIFT_PEAD` as profitable or proven; true prospective performance remains unknown until genuine live signals accumulate and all three locked PASS criteria are evaluated.*

---

## 1. Final Operational Readiness Verdict

### **`READY WITH OPERATIONAL CONDITIONS`**

Every software, data-integrity, point-in-time, execution, cost, tax-labeling, benchmark, and unresolved-position safeguard is implemented, verified, and passing regression tests. The forward experiment is classified **`READY WITH OPERATIONAL CONDITIONS`** rather than unconditionally `READY` strictly because of **two user-owned operational actions** that cannot and must not be silently performed by an agent:

1. **Windows Scheduled Task Logon Model:** `MarketLab_L6_PEAD_Daily_EOD` currently uses `LogonType = InteractiveToken` (`WakeToRun = false`), which runs reliably **only while the Windows user account is logged in and the machine is awake**. Unattended logged-out execution requires the user to run the credentialed `LogonType = Password` setup once locally (Section 10).
2. **External Tamper-Resistant Anchoring & Git Remote Push:** No Git remote is configured on this repository (`git remote -v` is empty), and both current anchor files reside on the local machine. True external timestamping requires the user to configure their own remote Git/WORM destination and push commits `2907ed4`, `373c95b`, and this closure commit (Section 10).

---

## 2. Exact Resolution of the `97 / 98` Historical Parity Discrepancy (Task 1)

Forensic inspection of `backend/.cache/l6_scratch_dry_run_ledger.jsonl` against the exact `98`-trade Phase 2.4 reference replay (`2021-02-01..2026-06-30`) identified the **single differing signal** unambiguously:

| Field | Forensic Detail |
|---|---|
| **Strategy ID** | `L6_EARNINGS_DRIFT_PEAD` |
| **Runner Signal ID / Seq** | `DRY-2025-11-14-BDL` (`seq = 288`, `dedup_key = SIGNAL_REJECTED:DRY-2025-11-14-BDL`) |
| **Symbol & ISIN** | `BDL` (Bharat Dynamics Ltd., `INE171Z01026`) |
| **Signal Date / Broadcast Date** | `signal_date = 2025-11-14` · `broadcast_date = 2025-11-13` · `period_end = 2025-09-30` |
| **Qualifying Metrics** | `Rev YoY = +110.55%`, `PAT YoY = +76.19%`, `Day-0 Ret = +6.3179%`, `Top-250 Rank = 86`, `Signal Rank = 1` |
| **Phase 2.4 Expected Output** | **`SELECTED`** (`entry_date = 2025-11-17`, `exit_date = 2026-02-11`; Phase 2.4 had `9` open positions → `1` free slot) |
| **L6 Runner Actual Output** | **`SIGNAL_REJECTED`** (`rejection_reason = CAPACITY_FULL_10_SLOTS`, `available_slots_before = 0`) |
| **Exact Root Cause** | Two sessions earlier on **`2025-11-12`**, `6` portfolio slots were free and `6` qualifying candidates appeared (`CUPID` #1, `BLS` #2, `BIOCON` #3, `BSE` #4, `ASIANPAINT` #5, **`BAJAJFINSV` #6**). Phase 2.4's research script contained an undocumented daily slice `ord_c[:5]` (taking at most `5` picks per day), leaving slot #10 open (`9/10`) for `BDL` on `2025-11-14`. In contrast, the **locked YAML** (`l6_pead_forward_spec_2026_12_29.yaml`) specifies *"top qualifying signals fill free portfolio slots"* up to `max_concurrent_positions: 10` with **no 5-per-day cap**. The L6 runner filled all `6` free slots on `2025-11-12` (including `BAJAJFINSV` rank #6), bringing the portfolio to `10/10` and legitimately rejecting `BDL` on `2025-11-14` due to full capacity. |
| **Other 6 Extra Runner Signals** | `BEL` (`2025-01-30`), `GVT&D` (`2025-07-30`), `BSE` (`2025-08-07`, `2022-02-09`), `SIEMENS` (`2023-05-11`), and `ADANIGREEN` (`2025-04-28`) entered slots freed by the locked OHLC-range / upper-circuit fill guards (`SUZLON`, `GVT&D`, etc.) and exact Holding-Day-60 release (`entry_di + 59` vs Phase 2.4's `entry_di + 60`). |
| **Classification** | **Legitimate consequence of faithful locked-YAML & execution-realism conformance — NOT an implementation defect.** |

**Reporting Discipline:** Both metrics are retained explicitly and never conflated:
- **Phase 2.4 reference script parity:** `98 / 98` (`100%` reproduced under Phase 2.4's exact `[:5]` / `entry_di + 60` loop).
- **Strict locked-YAML runner overlap with Phase 2.4:** `97 / 98` (`98.98%`) — `98/98` is **NOT** described as strict runner parity.

---

## 3. Windows Scheduled Task Configuration & Real Execution Evidence (Task 2)

Inspected via `Export-ScheduledTask -TaskName 'MarketLab_L6_PEAD_Daily_EOD'`:

| Setting | Verified Value | Operational Implication |
|---|---|---|
| **Task Name & State** | `MarketLab_L6_PEAD_Daily_EOD` · `Ready` | Registered independently of the stopped Evolution worker |
| **Schedule Trigger** | Weekly Mon–Fri `18:30:00+05:30` (IST) | Runs after NSE 15:30 close, BhavCopy (~17:30), and EOD filings |
| **Principal LogonType** | **`InteractiveToken`** | **CANNOT run while logged out.** Runs ONLY when user is logged into Windows |
| **StartWhenAvailable / WakeToRun** | `StartWhenAvailable = true` · `WakeToRun = false` | Missed triggers run **after** machine wakes AND user is logged in; does NOT wake a sleeping PC or run logged out |
| **Working Directory & Interpreter** | `D:\Repository\track-b-live-chart` · `backend\.venv\Scripts\python.exe` | Verified correct with `$env:PYTHONPATH = 'D:\Repository\track-b-live-chart\backend'` |
| **Log File Redirection** | `artifacts\evolution\logs\l6_daily_runner.log` | Verified writable under Task Scheduler context |

### Real Non-Destructive Scheduled Execution Evidence (`2026-12-30 IST`)
1. **Production Task (`MarketLab_L6_PEAD_Daily_EOD`) via `Start-ScheduledTask` (pre-market `2026-12-30 00:40:36 IST`):**
   - `LastRunTime = 2026-12-30 00:40:36` · `LastTaskResult = 1`
   - Confirmed Windows Task Scheduler invoked PowerShell → venv Python → `run_l6_pead_daily_runner.py --mode live` → live outbound HTTPS to NSE & NiftyIndices → detected missing pre-market `2026-12-30` BhavCopy (`MISSING_HTTP_404`) and TRI → wrote `MISSING_EOD_BHAVCOPY` (`ERROR`) & `MISSING_OFFICIAL_MS400_TRI` (`WARNING`) alerts to `artifacts/evolution/l6_alerts.jsonl` → wrote `FAILED_DATA_INCOMPLETE` to `artifacts/evolution/l6_daily_run_log.jsonl` → exited `1` (**refused to log a false `OK` 0-signal run**) → left production ledger untouched (`0` records / `GENESIS`).
2. **Read-Only Live Probe Task (`MarketLab_L6_PEAD_Scheduler_Probe`, immediately unregistered post-test):**
   - `LastRunTime = 2026-12-30 00:40:45` · **`LastTaskResult = 0`**
   - Confirmed full outbound HTTPS connectivity and permissions under Task Scheduler: retrieved `1,782` live NSE filings, parsed `2,833` BhavCopy `EQ` stocks, retrieved official `NIFTY MIDSMALLCAP 400 TRI = 26,479.93`, returned `overall_live_readiness = PASS`, and left production ledger at `0` records / `GENESIS`.

---

## 4. Local vs Independent External Anchor Limitations (Task 3)

| Integrity Layer | What Tampering It Detects | What It CANNOT Prevent |
|---|---|---|
| **1. Ledger Hash Chain** (`l6_pead_forward_ledger.jsonl`) | Partial line edits, single-row deletion/insertion, accidental corruption | Full-file rewrite + hash recomputation by a local user with write access |
| **2. Chained Local Anchor Files** (`backend/config/l6_anchors/l6_chain_anchors.jsonl` + `~/.marketlab_anchors/l6_pead_chain_anchors.jsonl`) | Full rewrite or truncation of the ledger alone; deletion/alteration of any prior anchor line (now chained via `prev_anchor_sha256` and explicitly tagged `LOCAL_TAMPER_EVIDENCE_ONLY_NOT_EXTERNAL_IMMUTABLE` with `locking_commit_sha = 2907ed49036cadbc92825a2c68180d4a1994eb21`) | **Coordinated rewrite of both the ledger AND both local anchor files on the same machine by the same Windows user.** Local anchors are NOT external or immutable proof. |
| **3. User-Configured External Attestation** (`--export-external-anchor-bundle`) | Independently proves `spec_sha256`, `locking_commit_sha`, `ledger_records`, `ledger_chain_head`, and `bundle_sha256` existed at an external third-party timestamp | Requires the user to push/publish to an external repository or WORM service (not yet configured). |

Verified live bundle export (`--export-external-anchor-bundle`): `spec_sha256 = 4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936`, `locking_commit_sha = 2907ed49036cadbc92825a2c68180d4a1994eb21`, `ledger_records = 0`, `ledger_chain_head = GENESIS`.

---

## 5. Unrealizable-Position NAV & Drawdown Treatment (Task 4)

Implemented in [l6_pead_engine.py](file:///d:/Repository/track-b-live-chart/backend/app/strategy_evolution/l6_pead_engine.py) (`assert_no_unrealizable_in_closed_trades`, `compute_portfolio_nav_and_drawdown_with_unrealizable_sensitivity`) and wired into `evaluate_forward_pass_criteria()` in [log_l6_pead_forward_signal.py](file:///d:/Repository/track-b-live-chart/backend/scripts/log_l6_pead_forward_signal.py) without modifying the three locked PASS criteria:

- **Completed-Trade Contamination Guard:** Any attempt to pass an `UNREALIZABLE_POSITION` or `STALE_UNREALIZABLE` record into `closed_trades` raises `ValueError("UNREALIZABLE_POSITION_CONTAMINATION")`. Unresolved positions are **never** counted as completed sales or included in mean-trade / `Ex-Top-3` PASS statistics.
- **No Fabricated Settlement Price:** Suspended/delisted holdings without verified `CORPORATE_ACTION_SETTLEMENT` consideration remain open as `UNREALIZABLE_POSITION` (`valuation_status = STALE_UNREALIZABLE`), preserving uncertainty range `[₹0.00, quantity × last_recorded_close]`.
- **Three-Band Daily NAV & Drawdown Sensitivity (verified in `test_task4_*`):**
  1. `conservative_mark_zero`: Unresolved positions marked to `₹0.00` (100% impairment until verified settlement — prevents stale prices from disguising drawdown; e.g., a ₹1L suspended slot out of ₹10.2L NAV exposes `-9.80%` drawdown vs `0.0%` stale).
  2. `midpoint_50pct_haircut`: Unresolved positions marked to `50% × last_recorded_close`.
  3. `stale_upper_bound_non_executable`: Explicitly labeled non-executable upper bound only; never presented standalone.

---

## 6. Data-Source, Exchange-Calendar & Fail-Safe Safeguards (Task 5)

Audit of [run_l6_pead_daily_runner.py](file:///d:/Repository/track-b-live-chart/backend/scripts/run_l6_pead_daily_runner.py) identified and remediated two real 2027 operational risks **without altering any locked strategy rule**:

1. **Self-Sufficient Trailing 60-Session `TV60` (`build_self_sufficient_tv60`):** Audit revealed `mb_daily_prices` ended at `2026-12-23`, which would have caused the runner's Top-250 universe to decay in 2027 if `mb_daily_prices` were not refreshed. The runner now combines `mb_daily_prices` with official NSE Equity BhavCopy ZIPs across the exact trailing 60 NSE trading sessions (auto-downloading missing BhavCopies). Verified live on `2026-12-29`: **`60 / 60` trailing sessions covered** (`57` DB + `3` official BhavCopies `2026-12-24..29`, `0` missing, `1,653` symbols with valid `TV60`, `822` eligible stocks).
2. **Prior-Year Comparable Quarter Live Fallback (`_fetch_prior_year_quarter_live_nse`):** Audit revealed `mb_pit_financials` had only `413` companies cached for Q3 FY26 (`2025-12-31`). When a Top-250 stock files Q3 FY27 results and lacks its prior-year quarter in PostgreSQL, the runner now live-fetches the comparable prior-year XBRL directly from NSE (`integrated-filing-results` + `corporates-financial-results`), and emits an explicit `MISSING_PRIOR_YEAR_QUARTER` warning alert if still unavailable so no Top-250 filing is silently skipped.
3. **Hard Fail-Safe Data-Completeness Gate:** If BhavCopy is missing (`< 1,000` EQ bars), either NSE filings endpoint returns non-200, trailing `TV60` covers `< 55 / 60` sessions, or `top250_count < 200`, the runner **aborts safely** (`status = FAILED_DATA_INCOMPLETE`, exit code `1`, `ERROR` alert in `l6_alerts.jsonl`) instead of logging a false `OK` 0-signal day.
4. **Calendar & Holiday Handling:** Uses `L6_NSE_CALENDAR` (inheriting frozen `calendar_service.NSE_HOLIDAYS` + official 2027 NSE holiday schedule); unit-tested that Republic Day `2027-01-26` returns `NON_TRADING_DAY_SKIPPED` (exit `0`, run log written, zero ledger writes).

---

## 7. Regression-Test Results (Task 6)

- **14-File Core Regression Suite** (`test_l6_pre_activation_conformance.py`, `test_l6_forward_spec_and_logger.py`, `test_phase25_ca_and_sizing_integrity.py`, `test_multibagger_v2.py`, `test_multibagger_step1.py`, `test_equity_swing_backtester.py`, `test_swing_trading.py`, `test_swing_regression.py`, `test_swing_acceptance_scenario.py`, `test_swing_parameter_propagation.py`, `test_swing_intelligence_workspace_acceptance.py`, `test_nse_swing_engine_e2e.py`, `test_nse_swing_freshness_and_caching.py`, `test_track_e_multi_day_swing.py`): **`95 / 95 PASSED` (`0` failures, `42.80s`)**.
- **10-File Evolution + L6 + Multibagger + Phase 2.5 Batch:** **`81 / 81 PASSED` (`0` failures, `11.03s`)**.
- **Frontend Code Changed:** None (`0` files modified; prior `tsc -b && vite build` passed cleanly).
- **Frozen Files Modified:** **`0` bytes** across `l6_pead_forward_spec_2026_12_29.yaml`, `v2_spec.py`, `research_factory/spec.py`, `research_cost_model_v1.yaml`, and all Intraday/Index/Options/NSE Swing/Multibagger strategy engines.
- **Live Broker Order Routes:** **`0`**.

---

## 8. Locked YAML SHA-256 Verification

- **Path:** [l6_pead_forward_spec_2026_12_29.yaml](file:///d:/Repository/track-b-live-chart/backend/config/l6_pead_forward_spec_2026_12_29.yaml)
- **Verified SHA-256:** `4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936` (`spec_matches_expected_locked_hash = true`, `0` bytes changed).

---

## 9. Production-Ledger Verification

- **Path:** `artifacts/evolution/l6_pead_forward_ledger.jsonl` (`exists = False` — awaiting first genuine prospective signal)
- **Records Logged:** **`0`** · **Chain Head:** **`GENESIS`** · **Chain Valid:** **`true`**
- **Historical / Synthetic / Test Contamination:** **`0` records**.

---

## 10. Remaining Manual Actions for User (Before 8 January 2027)

1. **Choose Windows Scheduled Task Operating Model:**
   - *Option A (Logged-In Model — active today):* Keep your Windows account logged in and PC awake around `18:30 IST` Mon–Fri (no extra setup required; `MarketLab_L6_PEAD_Daily_EOD` is already active).
   - *Option B (Unattended Logged-Out Execution):* Run this locally in PowerShell (prompts securely via native Windows `Get-Credential`; password is never stored in scripts or chat):
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File d:\Repository\track-b-live-chart\backend\scripts\install_l6_daily_schedule.ps1 -UnattendedPasswordLogon -WakeToRun
     ```
     Then test once while logged out or via `Start-ScheduledTask` and verify outbound HTTPS succeeds in `artifacts\evolution\logs\l6_daily_runner.log`.
2. **Configure Your Own External Git Remote & Anchor Destination:**
   ```powershell
   git remote add origin <YOUR_PRIVATE_OR_PUBLIC_GIT_REMOTE_URL>
   git push -u origin main
   ```
   To generate a periodic external anchor attestation bundle for external timestamping (Git tag/commit, WORM cloud bucket, or signed email):
   ```powershell
   D:\Repository\track-b-live-chart\backend\.venv\Scripts\python.exe backend\scripts\log_l6_pead_forward_signal.py --export-external-anchor-bundle
   ```
3. **Ongoing Governance Routine (Starting Jan 2027):**
   - **Weekly:** Check `artifacts\evolution\l6_daily_run_log.jsonl` and `artifacts\evolution\l6_alerts.jsonl` to confirm every NSE trading session ran with `status = OK`.
   - **Quarterly:** Run `evaluate_forward_pass_criteria()` alongside non-gating diagnostics and unrealizable-position sensitivity; **never tune parameters** or risk real capital (`₹0`) until `>= 40` closed prospective trades clear all three locked PASS criteria.
