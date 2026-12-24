# Multibagger Lab V2 — Locked Pre-Registered Specification (`MULTIBAGGER_V2_PREREGISTERED_SPEC_V1.0`)

> **COMMIT-BEFORE-TESTING GOVERNANCE:** This specification and its machine-readable mirror `backend/app/multibagger/v2_spec.py` are locked and committed to Git **BEFORE** executing any V2 loss-filter ablation, inflection strategy backtest, or walk-forward simulation. **No parameter, threshold, weight, or pass criterion may be modified after viewing V2 test results.** If V2 fails its pre-registered criteria, it MUST be reported honestly as `V2_PREREGISTERED_GATE_FAILED`.

---

## 1. Six Pre-Registered Loss Filters (`LF1`–`LF6`)
Every filter will be ablated individually and cumulatively on the purged `2021–2026` universe (and walk-forward windows) reporting **EXACTLY how many losers (`<1x`) AND how many 5x+ winners each filter removes**:

| Code | Filter | Locked Pre-Registered Rule | Rationale |
|---|---|---|---|
| `LF1` | Liquidity & Series Floor | 20D avg daily turnover `>= ₹0.50 Cr` AND `series == 'EQ'` | Eliminates illiquid micro-traps and `BE`/`BZ` trade-to-trade surveillance. |
| `LF2` | Promoter Pledge Cap | PIT `pledged_pct <= 15.0%` (when observed) | Eliminates forced-liquidation pledge overhangs. |
| `LF3` | Non-Financial Debt Cap | PIT `debt_to_equity <= 1.50x` (non-Financials; Banks/NBFCs/Insurance exempt) | Eliminates fragile debt-heavy balance sheets. |
| `LF4` | Cash Flow vs Profit | If non-Financial PIT `ttm_pat_cr > 0` & `cfo_cr` observed: `cfo_cr > 0` AND `cfo_cr / ttm_pat_cr >= 0.40` | Eliminates accounting-only paper profits lacking cash conversion. |
| `LF5` | Auditor Resignation | Zero official NSE statutory auditor resignation disclosures in prior `24 months` (`730d`) | Eliminates major accounting/governance red flags. |
| `LF6` | Governance & Promoter Exit | Zero SEBI ban/penalty/forensic-audit/NCLT/insolvency/default/raid disclosures in prior `24 months` AND `promoter_1y_change_pct >= -5.0%` | Eliminates regulatory, insolvency, and large insider-exit traps. |

*(Missing PIT fundamental values stay `NULL` and are NEVER zero-filled; they are disclosed transparently in `Missing Data`.)*

---

## 2. Quarterly Inflection Entry & "Thesis Broken" Exit Rules
- **Quarterly Re-Scoring Dates (strictly post-Indian filing deadlines; `broadcast_date <= decision_date`):**
  - `Mar 01` (post-Q3), `Jun 05` (post-FY/Q4 with Annual BS & Cash Flow), `Sep 01` (post-Q1), `Dec 01` (post-Q2).
- **Entry Trigger (Evidence Appears — NOT fixed blind date):**
  - Must pass ALL 6 Loss Filters (`LF1`–`LF6`).
  - Valuation guardrail: if observed, `pe_ratio <= 45x` (when positive) and `ps_ratio <= 8x`.
  - Requires **`>= 2` independent PIT Inflection Signals** (OR 1 fundamental inflection + market confirmation `1Y RS vs Nifty 500 >= 0%` & within `-30%` of 52W high):
    1. `INF_EARNINGS_ACCEL`: Revenue YoY `>= +18%` OR PAT YoY `>= +25%` OR Quarterly Revenue Acceleration `>= +10%`.
    2. `INF_MARGIN_TURN`: OPM YoY expansion `>= +200 bps` OR Loss-to-Profit PAT turnaround.
    3. `INF_ORDER_CAPEX_CATALYST`: `>= 1` official NSE Order Win / Capex Expansion / Acquisition-JV disclosure in prior 6 months (excluding tax/GST/penalty/litigation orders!).
    4. `INF_DELEVERAGING`: Annual `debt_to_equity` reduced by `>= 0.20x` YoY while `<= 1.50x`.
    5. `INF_OWNERSHIP_ACCUM`: Combined FII+DII 1Y change `>= +1.5%` OR Promoter 1Y change `>= +0.5%` with `<= 0.5%` pledge.
- **Portfolio Construction & Realism:**
  - Equal-weight up to **20 positions** (`5%` target slot each), **max `25%` per sector**, Zerodha CNC statutory delivery costs + `15 bps` slippage per side + Indian Finance Act (post-Jul 2024) capital gains tax (`12.5%` LTCG above ₹1.25L exemption; `20%` STCG for `<1Y` holds).
  - Delisted stocks are ALWAYS included and realized at their actual last/delisting outcome.
- **Quarterly "Thesis Broken" Exit Rules (evaluated every quarter strictly on PIT filings):**
  - Revenue contraction (`< -5%` YoY) OR OPM collapse (`< -400 bps` YoY) OR Profit-to-Loss swing
  - Debt-to-Equity breach (`> 2.0x` non-financial) OR Promoter pledge breach (`> 20%`)
  - Promoter 1Y dump (`< -5%`) OR Auditor resignation / severe governance shock
  - Negative annual CFO while reporting positive PAT
  - 5-year holding maturity (or delisting)
  - **Strict Discipline:** Never exit solely on share-price drops; never average down on share-price drops.

---

## 3. Multi-Regime Walk-Forward Windows (Explicit Overlap & Already-Seen Disclosures)
1. **`WF1_2016_PRE_COVID`**: `2016-06-05 → 2021-06-05` (5Y; pre-COVID, Demonetization, NBFC crisis, COVID crash & recovery)
2. **`WF2_2018_MIDCAP_BEAR`**: `2018-06-05 → 2023-06-05` (5Y; 2018–2020 mid/smallcap bear → COVID → recovery — *overlaps WF1/WF3/WF4/WF5*)
3. **`WF3_2019_PRE_CRASH_PEAK`**: `2019-12-02 → 2024-12-02` (5Y; pre-COVID peak → crash → bull — *overlaps WF2/WF4/WF5*)
4. **`WF4_2021_ALREADY_SEEN`**: `2021-01-04 → 2026-01-05` (5Y; **EXPLICITLY MARKED ALREADY SEEN IN V1 — REFERENCE ONLY, NOT FRESH PROOF!**)
5. **`WF5_2022_RATE_HIKE_TRAIL`**: `2022-06-06 → 2026-12-22` (4.55Y; rate-hike/sideways entry → latest — *overlaps WF3/WF4*)

---

## 4. Strict Pre-Registered Pass Criteria (ALL 4 Must Pass!)
1. **More winners than random:** Winner hit rate `> random base rate` with `>= 1.25x` lift.
2. **No more losers than random:** Losers (`<1.0x`) rate `<= random universe failure rate` at equal basket size.
3. **Median & Portfolio above Nifty 500 TRI:** Median position multiple `> Nifty 500 TRI multiple` **AND** post-cost/post-tax equal-weight portfolio CAGR `> Nifty 500 TRI CAGR`.
4. **Smaller drawdown:** Daily portfolio max drawdown strictly shallower than equal-weight universe / benchmark drawdown.

If ANY criterion fails across the non-seen walk-forward windows, status MUST be reported as **`V2_PREREGISTERED_GATE_FAILED`**.

---

## 5. Frozen Ledger & Architecture Protections
- **Keep `Multibagger Lab` inside `NSE Swing Engine`.**
- **Leave today's `2026-12-24` frozen `MULTIBAGGER_RESEARCH_SCORE_V1` cohort (`1,660` rows in `mb_prospective_ledger`) 100% UNCHANGED.**
- V2 prospective snapshots write strictly under `model_version = 'MULTIBAGGER_V2_INFLECTION_SHORTLIST_V1'`, alongside an isolated V2 paper portfolio (`mb_v2_paper_portfolio`, `mb_v2_paper_trades`).
- Zero live broker order routes; zero changes to frozen `v3.0` swing files.
