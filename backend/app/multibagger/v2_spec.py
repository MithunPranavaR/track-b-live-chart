"""LOCKED PRE-REGISTERED SPECIFICATION — Multibagger Lab V2 (Loss Filters + Quarterly Inflection Strategy).

GOVERNANCE INVARIANT (ITEM #2):
This file MUST be committed to Git BEFORE running ANY V2 loss-filter ablation, inflection backtest,
or walk-forward test. NONE of these thresholds, weights, walk-forward start dates, or pass criteria
may be tuned or altered after viewing V2 test results!
"""
from __future__ import annotations

from datetime import date
from typing import Any

V2_SPEC_VERSION = "MULTIBAGGER_V2_PREREGISTERED_SPEC_V1.0"
V2_MODEL_VERSION = "MULTIBAGGER_V2_INFLECTION_SHORTLIST_V1"

# ---------------------------------------------------------------------------
# 1. SIX PRE-REGISTERED LOSS FILTERS (LF1..LF6)
# ---------------------------------------------------------------------------
# Financials/Banks/NBFCs are exempt from non-financial Debt/Equity (`LF3`) & standard CFO/PAT (`LF4`)
# because deposits/borrowings are raw inventory in financial intermediation.
FINANCIAL_SECTOR_KEYWORDS: tuple[str, ...] = (
    "financial services", "bank", "nbfc", "insurance", "housing finance", "microfinance", "broking", "asset management",
)

LOSS_FILTERS_SPEC: dict[str, dict[str, Any]] = {
    "LF1_LIQUIDITY_FLOOR": {
        "name": "Liquidity & Trading-Series Floor",
        "min_20d_avg_turnover_cr": 0.50,
        "allowed_series": ("EQ",),
        "rationale": "Blocks illiquid micro-traps (<₹0.50 Cr/day) and BE/BZ trade-to-trade surveillance segments.",
    },
    "LF2_PROMOTER_PLEDGE": {
        "name": "Promoter Share Pledge Cap",
        "max_pledged_pct": 15.0,
        "rationale": "Removes leveraged promoter pledge overhangs (>15% pledged) prone to forced liquidation spirals.",
    },
    "LF3_BALANCE_SHEET_DEBT": {
        "name": "Non-Financial Debt-to-Equity Cap",
        "max_debt_to_equity": 1.50,
        "exempt_financials": True,
        "rationale": "Removes fragile balance sheets (D/E > 1.50x) vulnerable to interest-rate and down-cycle distress.",
    },
    "LF4_WEAK_CASHFLOW_VS_PAT": {
        "name": "Operating Cash Flow vs Accounting Profit Check",
        "min_cfo_to_pat_ratio": 0.40,
        "require_positive_cfo_when_pat_positive": True,
        "exempt_financials": True,
        "rationale": "Removes accounting-only earnings where PAT > 0 but CFO <= 0 or CFO/PAT < 0.40x.",
    },
    "LF5_AUDITOR_RESIGNATION": {
        "name": "Auditor Resignation Red Flag (24M)",
        "lookback_days": 730,
        "regex_pattern": r"\b(auditor.{0,30}resign|resignation.{0,30}(statutory )?auditor|cessation.{0,25}auditor)\b",
        "rationale": "Removes companies with statutory auditor resignations disclosed within prior 24 months.",
    },
    "LF6_GOVERNANCE_RED_FLAGS": {
        "name": "Severe Governance, Regulatory & Insider-Exit Red Flags (24M)",
        "lookback_days": 730,
        "max_1y_promoter_drop_pct": -5.0,
        "regex_pattern": r"\b(sebi.{0,30}(ban|debar|restraint|penalty|order)|forensic audit|insolvency|cirp|nclt|default.{0,25}(loan|ncd|debenture|interest)|sfio|enforcement directorate|income tax raid|search and seizure)\b",
        "rationale": "Removes regulatory enforcement, insolvency/default, forensic audit, or >5% 1Y promoter stake dumps.",
    },
}

# ---------------------------------------------------------------------------
# 2. QUARTERLY INFLECTION ENTRY & "THESIS BROKEN" EXIT RULES (ITEM #4)
# ---------------------------------------------------------------------------
# Quarterly Indian filing seasons complete by ~Feb 15 (Q3), May 30 (Q4/FY), Aug 15 (Q1), Nov 15 (Q2).
# Re-score dates strictly follow filing deadlines with zero look-ahead (`broadcast_date <= decision_date`).
QUARTERLY_RESCORE_MONTH_DAYS: tuple[tuple[int, int], ...] = (
    (3, 1),   # Post-Q3 season
    (6, 5),   # Post-FY / Q4 season (Annual BS + Cash Flow!)
    (9, 1),   # Post-Q1 season
    (12, 1),  # Post-Q2 season
)

INFLECTION_ENTRY_SPEC: dict[str, Any] = {
    "min_inflection_signals_required": 2,
    "allow_single_fundamental_plus_market_confirm": True,
    "max_pe_ratio": 45.0,
    "max_ps_ratio": 8.0,
    "signals": {
        "INF_EARNINGS_ACCEL": {
            "min_revenue_yoy_pct": 18.0,
            "min_pat_yoy_pct": 25.0,
            "min_revenue_accel_pct": 10.0,
        },
        "INF_MARGIN_TURN": {
            "min_opm_yoy_change_bps": 200.0,
            "include_loss_to_profit_turnaround": True,
        },
        "INF_ORDER_CAPEX_CATALYST": {
            "lookback_days": 185,
            "categories": ("ORDER_WIN_CONTRACT", "CAPACITY_CAPEX_EXPANSION", "ACQUISITION_JV_PARTNERSHIP"),
            "exclude_tax_penalty_regex": r"\b(tax|gst|customs|excise|demand|penalty|show cause|litigation|tribunal|assessment)\b",
        },
        "INF_DELEVERAGING": {
            "max_de_change_yoy": -0.20,  # D/E fell by at least 0.20x YoY
            "max_current_de": 1.50,
        },
        "INF_OWNERSHIP_ACCUM": {
            "min_inst_1y_change_pct": 1.5,
            "min_promoter_1y_change_pct": 0.5,
            "max_pledge_for_promoter_signal": 0.5,
        },
    },
    "market_confirmation": {
        "min_1y_rs_vs_nifty500_pct": 0.0,
        "min_dist_from_52w_high_pct": -30.0,
    },
}

THESIS_BROKEN_EXIT_SPEC: dict[str, Any] = {
    "exit_rev_contraction_yoy_pct": -5.0,
    "exit_opm_collapse_bps": -400.0,
    "exit_debt_to_equity_breach": 2.0,
    "exit_promoter_pledge_breach_pct": 20.0,
    "exit_promoter_dump_1y_pct": -5.0,
    "exit_negative_cfo_with_positive_pat": True,
    "exit_auditor_or_governance_shock": True,
    "max_holding_years": 5.0,
    "never_sell_solely_on_price_drop": True,
    "never_average_down_on_price_drop": True,
}

PORTFOLIO_EXECUTION_SPEC: dict[str, Any] = {
    "initial_capital_inr": 1_000_000.0,
    "max_positions": 20,
    "min_slot_weight_pct": 5.0,
    "max_sector_weight_pct": 25.0,
    "slippage_bps_per_side": 15.0,
    "broker_cost_profile": "ZERODHA_CNC",
    "tax_regime": "INDIA_FINANCE_ACT_POST_JUL2024_12_5_LTCG_20_STCG",
}

# ---------------------------------------------------------------------------
# 3. WALK-FORWARD MULTI-REGIME START DATES (ITEM #5)
# ---------------------------------------------------------------------------
WALK_FORWARD_WINDOWS: list[dict[str, Any]] = [
    {
        "window_id": "WF1_2016_PRE_COVID",
        "label": "2016-06-05 -> 2021-06-05 (Pre-COVID / Demonetization / NBFC / COVID Crash)",
        "start_date": date(2016, 6, 5),
        "end_date": date(2021, 6, 5),
        "already_seen_warning": False,
        "overlap_note": "Zero calendar overlap with WF5; minor 5-month tail overlap with WF4 (2021-01..06).",
    },
    {
        "window_id": "WF2_2018_MIDCAP_BEAR",
        "label": "2018-06-05 -> 2023-06-05 (2018-2020 Mid/Smallcap Bear -> COVID -> Recovery)",
        "start_date": date(2018, 6, 5),
        "end_date": date(2023, 6, 5),
        "already_seen_warning": False,
        "overlap_note": "OVERLAPPING WINDOW: overlaps WF1 (2018-2021), WF3 (2019-2023), WF4 (2021-2023), WF5 (2022-2023).",
    },
    {
        "window_id": "WF3_2019_PRE_CRASH_PEAK",
        "label": "2019-12-02 -> 2024-12-02 (Pre-COVID Peak -> Crash -> Post-COVID Bull)",
        "start_date": date(2019, 12, 2),
        "end_date": date(2024, 12, 2),
        "already_seen_warning": False,
        "overlap_note": "OVERLAPPING WINDOW: overlaps WF2, WF4, WF5 across 2020-2024.",
    },
    {
        "window_id": "WF4_2021_ALREADY_SEEN",
        "label": "2021-01-04 -> 2026-01-05 (ALREADY SEEN IN V1 — Reference Only, NOT Fresh Proof!)",
        "start_date": date(2021, 1, 4),
        "end_date": date(2026, 1, 5),
        "already_seen_warning": True,
        "overlap_note": "ALREADY SEEN IN V1 DISCOVERY/AUDIT: Must NOT be counted as fresh out-of-sample proof!",
    },
    {
        "window_id": "WF5_2022_RATE_HIKE_TRAIL",
        "label": "2022-06-06 -> 2026-12-22 (4.55Y Global Rate-Hike / Sideways Entry -> Latest)",
        "start_date": date(2022, 6, 6),
        "end_date": date(2026, 12, 22),
        "already_seen_warning": False,
        "overlap_note": "OVERLAPPING WINDOW: overlaps WF3 & WF4 across 2022-2026; 4.55Y active horizon.",
    },
]

# ---------------------------------------------------------------------------
# 4. STRICT PRE-REGISTERED PASS CRITERIA (ITEM #6 — ALL 4 REQUIRED!)
# ---------------------------------------------------------------------------
V2_PASS_CRITERIA: dict[str, Any] = {
    "C1_MORE_WINNERS_THAN_RANDOM": {
        "rule": "5x (or >=3x for <5Y windows) winner hit rate > random universe base rate AND lift >= 1.25x",
        "min_lift_vs_random": 1.25,
    },
    "C2_NO_MORE_LOSERS_THAN_RANDOM": {
        "rule": "Losers (<1.0x realized multiple) percentage <= random universe failure rate at equal group size",
        "max_failure_rate_ratio_vs_random": 1.00,
    },
    "C3_MEDIAN_AND_PORTFOLIO_ABOVE_NIFTY500": {
        "rule": "Median closed/held position multiple > Nifty 500 TRI multiple AND equal-weight post-cost/tax portfolio CAGR > Nifty 500 TRI CAGR",
        "require_median_gt_nifty500_tri": True,
        "require_portfolio_cagr_gt_nifty500_tri": True,
    },
    "C4_SMALLER_DRAWDOWN": {
        "rule": "Portfolio daily max drawdown strictly shallower (less negative) than equal-weight universe / benchmark drawdown",
        "require_smaller_drawdown": True,
    },
    "MIN_NON_SEEN_WINDOWS_PASSING": 2,
    "FAIL_VERDICT_LABEL": "V2_PREREGISTERED_GATE_FAILED",
    "PASS_VERDICT_LABEL": "V2_EXPERIMENTAL_PASS_REQUIRES_PROSPECTIVE_PROOF",
}
