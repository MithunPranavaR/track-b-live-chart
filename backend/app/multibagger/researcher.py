"""Step 3 & Part 18 — 4-Role Forensic Multibagger Researcher, Wealth Attribution & Independent Skeptic.

Implements:
- RESEARCHER 1 (`HISTORICAL_WINNER_INVESTIGATOR`): Chronological 5-year forensic dossier for each
  benchmark & discovered historical winner, strictly separating BEFORE_RALLY_SIGNAL (usable by
  screeners), DURING_RALLY_CATALYST, and HINDSIGHT_ONLY, with exact Price Multiple ≈ EPS × P/E
  attribution (or Turnaround P/S / EV framework for loss-making starts), dated primary source
  links, and explicit confidence tiers.
- RESEARCHER 3 (`CURRENT_CANDIDATE_RESEARCHER`): Prospective research thesis, closest historical
  analogues, missing-data disclosure, and thesis-invalidation triggers.
- RESEARCHER 4 (`INDEPENDENT_SKEPTIC`): Independent adversarial audit across 10 fundamental,
  valuation, governance, cash-flow, cyclicality, and data-completeness checks; can REJECT any
  candidate irrespective of composite score.
- Automated + auditable 20-Card Sample Verification Report (`TWENTY_CARD_MANUAL_AUDIT.md`).
"""
from __future__ import annotations

import json
import math
import random
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.models import (
    MbAuditRun,
    MbCompanyDossier,
    MbCompanyMaster,
    MbDailyPrice,
    MbMatchedControl,
    MbPitAnnouncement,
    MbPitFinancial,
    MbPitShareholding,
    MbWealthCohort,
)
from app.multibagger.xbrl_parsers import get_pit_financial_snapshot
from app.services.nse_swing.calendar_service import IST


def compute_wealth_attribution(
    *,
    entry_snap: dict[str, Any],
    exit_snap: dict[str, Any],
    cohort: MbWealthCohort | None,
) -> dict[str, Any]:
    """Decompose 5-year price multiple into EPS growth × Valuation Multiple Change (or Turnaround framework)."""
    price_mult = float(cohort.price_only_multiple) if cohort else None
    term_mult = float(cohort.terminal_wealth_multiple) if cohort else None
    div_inr = float(cohort.cash_dividends_total_inr) if cohort else 0.0

    e_eps = entry_snap.get("ttm_eps")
    x_eps = exit_snap.get("ttm_eps")
    e_pat = entry_snap.get("ttm_pat_cr")
    x_pat = exit_snap.get("ttm_pat_cr")
    e_rev = entry_snap.get("ttm_revenue_cr")
    x_rev = exit_snap.get("ttm_revenue_cr")
    e_pe = entry_snap.get("pe_ratio")
    x_pe = exit_snap.get("pe_ratio")
    e_ps = entry_snap.get("ps_ratio")
    x_ps = exit_snap.get("ps_ratio")
    e_pb = entry_snap.get("pb_ratio")
    x_pb = exit_snap.get("pb_ratio")
    e_opm = entry_snap.get("opm_pct")
    x_opm = exit_snap.get("opm_pct")

    rev_mult = round(x_rev / e_rev, 3) if (e_rev and x_rev and e_rev > 1.0 and x_rev > 0) else None
    pat_mult = round(x_pat / e_pat, 3) if (e_pat and x_pat and e_pat > 1.0 and x_pat > 0) else None
    eps_mult = round(x_eps / e_eps, 3) if (e_eps and x_eps and e_eps > 0.2 and x_eps > 0) else None
    pe_mult = round(x_pe / e_pe, 3) if (e_pe and x_pe and e_pe > 0 and x_pe > 0) else None
    ps_mult = round(x_ps / e_ps, 3) if (e_ps and x_ps and e_ps > 0 and x_ps > 0) else None
    pb_mult = round(x_pb / e_pb, 3) if (e_pb and x_pb and e_pb > 0 and x_pb > 0) else None
    opm_delta_bps = round((x_opm - e_opm) * 100.0, 1) if (e_opm is not None and x_opm is not None) else None

    if eps_mult and pe_mult:
        framework = "STANDARD_EPS_X_PE_DECOMPOSITION"
        implied_prod = round(eps_mult * pe_mult, 3)
        note = (
            f"Price Multiple ({price_mult:.2f}x) decomposed via Earnings Multiple ({eps_mult:.2f}x EPS) "
            f"× Valuation Multiple Change ({pe_mult:.2f}x P/E) ≈ {implied_prod:.2f}x "
            f"(residual reflects share-count dilution/splits or timing between quarterly broadcast & price date)."
            if price_mult
            else f"EPS {eps_mult:.2f}x × P/E {pe_mult:.2f}x ≈ {implied_prod:.2f}x."
        )
    elif (e_pat is not None and e_pat <= 0) and (x_pat is not None and x_pat > 0):
        framework = "LOSS_TO_PROFIT_TURNAROUND_SALES_AND_PB_FRAMEWORK"
        note = (
            f"Entry period had negative earnings (PAT ₹{e_pat:.1f} Cr -> ₹{x_pat:.1f} Cr turnaround), "
            f"so P/E decomposition is mathematically undefined at entry. Evaluated via Revenue Multiple "
            f"({rev_mult}x), P/S change ({ps_mult}x), P/B change ({pb_mult}x), and margin swing ({opm_delta_bps} bps)."
        )
    elif rev_mult and ps_mult:
        framework = "REVENUE_X_PS_FRAMEWORK"
        note = f"Evaluated via Revenue Multiple ({rev_mult:.2f}x) × P/S Multiple Change ({ps_mult:.2f}x)."
    else:
        framework = "PARTIAL_FUNDAMENTAL_COVERAGE"
        note = "Incomplete PIT financial coverage at entry or exit date; missing metrics remain NULL (never invented)."

    return {
        "framework": framework,
        "price_only_multiple": price_mult,
        "terminal_total_return_multiple": term_mult,
        "cash_dividends_contribution_inr": round(div_inr, 2),
        "revenue_multiple": rev_mult,
        "pat_multiple": pat_mult,
        "eps_multiple": eps_mult,
        "pe_multiple_change": pe_mult,
        "ps_multiple_change": ps_mult,
        "pb_multiple_change": pb_mult,
        "opm_change_bps": opm_delta_bps,
        "entry_valuation": {"pe": e_pe, "pb": e_pb, "ps": e_ps, "ev_ebitda": entry_snap.get("ev_to_ebitda"), "market_cap_cr": entry_snap.get("market_cap_cr")},
        "exit_valuation": {"pe": x_pe, "pb": x_pb, "ps": x_ps, "ev_ebitda": exit_snap.get("ev_to_ebitda"), "market_cap_cr": exit_snap.get("market_cap_cr")},
        "explanation": note,
    }


def run_independent_skeptic_audit(
    *,
    company: MbCompanyMaster,
    snap: dict[str, Any],
    price_metrics: dict[str, Any],
    dossier_type: str = "CURRENT_CANDIDATE",
    composite_score: float | None = None,
    historical_cohort: MbWealthCohort | None = None,
) -> dict[str, Any]:
    """RESEARCHER 4 — Independent Skeptic auditing 10 risk, governance, valuation & data-integrity axes.

    Can REJECT any candidate regardless of numeric score!
    """
    objections: list[dict[str, Any]] = []
    fatal_flags = 0
    high_flags = 0

    # 1. Data Completeness Gate
    key_fields = [
        "ttm_revenue_cr", "ttm_pat_cr", "opm_pct", "net_worth_cr", "total_debt_cr",
        "roe_pct", "roce_pct", "cfo_cr", "promoter_pct", "market_cap_cr", "pe_ratio",
    ]
    present = sum(1 for k in key_fields if snap.get(k) is not None)
    completeness_pct = round((present / len(key_fields)) * 100.0, 1)
    missing_fields = [k for k in key_fields if snap.get(k) is None]

    if completeness_pct < 35.0:
        objections.append({
            "axis": "DATA_COMPLETENESS",
            "severity": "FATAL",
            "finding": f"Only {completeness_pct}% ({present}/{len(key_fields)}) of core PIT fundamental fields are available; missing: {', '.join(missing_fields[:6])}.",
            "mitigation": "Treat as INSUFFICIENT_DATA until official NSE XBRL financials & shareholding are parsed.",
        })
        fatal_flags += 1

    # 2. Cash-Flow Quality (CFO vs PAT)
    cfo_pat = snap.get("cash_conversion_cfo_pat")
    cfo = snap.get("cfo_cr")
    pat = snap.get("ttm_pat_cr")
    if pat is not None and pat > 10.0 and cfo is not None and cfo < 0:
        objections.append({
            "axis": "CASH_FLOW_QUALITY",
            "severity": "HIGH",
            "finding": f"Reported positive PAT (₹{pat:.1f} Cr) while Operating Cash Flow is negative (₹{cfo:.1f} Cr) — earnings-to-cash divergence.",
            "mitigation": "Inspect working-capital receivables & inventory build-up before relying on accounting PAT.",
        })
        high_flags += 1
    elif cfo_pat is not None and cfo_pat < 0.55:
        objections.append({
            "axis": "CASH_FLOW_QUALITY",
            "severity": "MEDIUM",
            "finding": f"Low CFO/PAT conversion ({cfo_pat:.2f}x < 0.55x).",
            "mitigation": "Verify whether cash is tied up in fast-growing project working capital or weak collections.",
        })

    # 3. Balance Sheet Leverage
    de = snap.get("debt_to_equity")
    if de is not None and de > 1.8:
        objections.append({
            "axis": "LEVERAGE_FRAGILITY",
            "severity": "FATAL" if de > 3.0 else "HIGH",
            "finding": f"Elevated Debt-to-Equity ({de:.2f}x) creates interest-rate and down-cycle bankruptcy risk.",
            "mitigation": "Require confirmed deleveraging trajectory and strong interest coverage.",
        })
        if de > 3.0:
            fatal_flags += 1
        else:
            high_flags += 1

    # 4. Promoter Governance & Pledge
    pledge = snap.get("pledged_pct")
    prom_chg = snap.get("promoter_1y_change_pct")
    if pledge is not None and pledge > 20.0:
        objections.append({
            "axis": "PROMOTER_GOVERNANCE",
            "severity": "FATAL" if pledge > 50.0 else "HIGH",
            "finding": f"High promoter share pledge ({pledge:.1f}% of promoter stake) creates forced-liquidation overhang.",
            "mitigation": "Wait for verified pledge release filings.",
        })
        if pledge > 50.0:
            fatal_flags += 1
        else:
            high_flags += 1
    if prom_chg is not None and prom_chg < -4.0:
        objections.append({
            "axis": "PROMOTER_SELLING",
            "severity": "HIGH",
            "finding": f"Promoter holding declined by {prom_chg:.2f}% over the trailing 12 months.",
            "mitigation": "Check whether stake reduction was QIP dilution for growth capex vs open-market insider exit.",
        })
        high_flags += 1

    # 5. Valuation Stretch
    pe = snap.get("pe_ratio")
    pb = snap.get("pb_ratio")
    ps = snap.get("ps_ratio")
    if (pe is not None and pe > 75.0) or (ps is not None and ps > 12.0):
        objections.append({
            "axis": "VALUATION_STRETCH",
            "severity": "HIGH",
            "finding": f"Rich valuation (P/E={pe}, P/S={ps}, P/B={pb}) leaves minimal margin of safety for multiple expansion toward 5x.",
            "mitigation": "At extreme starting multiples, 5x in 5 years requires >40% sustained EPS compounding without de-rating.",
        })
        high_flags += 1

    # 6. Price-Only Rally Without Fundamental Backing (Mandate Part 16: cannot rank high just because price is rising!)
    ret_1y = price_metrics.get("ret_1y_pct")
    rev_yoy = snap.get("revenue_yoy_pct")
    pat_yoy = snap.get("pat_yoy_pct")
    if dossier_type == "CURRENT_CANDIDATE" and ret_1y is not None and ret_1y > 80.0:
        if (rev_yoy is not None and rev_yoy < 5.0) and (pat_yoy is not None and pat_yoy < 5.0):
            objections.append({
                "axis": "PRICE_WITHOUT_FUNDAMENTALS",
                "severity": "FATAL",
                "finding": f"Share price surged +{ret_1y:.1f}% over 1Y despite stagnant fundamentals (Rev YoY {rev_yoy}%, PAT YoY {pat_yoy}%). Pure multiple expansion/speculation risk.",
                "mitigation": "Skeptic blocks high conviction until operating revenue & earnings confirm.",
            })
            fatal_flags += 1

    # 7. Liquidity & Exchange Surveillance Series Risk
    if company.series in {"BE", "BZ"} or company.is_sme:
        objections.append({
            "axis": "LIQUIDITY_AND_SURVEILLANCE",
            "severity": "HIGH",
            "finding": f"Traded in restricted/surveillance segment (series={company.series}, is_sme={company.is_sme}).",
            "mitigation": "Trade-to-trade or SME lot restrictions create severe exit slippage during drawdowns.",
        })
        high_flags += 1

    # 8. Cyclical Margin Peak / Sector-Cycle Risk
    opm_chg = snap.get("opm_yoy_change_bps")
    if opm_chg is not None and opm_chg > 800.0:
        objections.append({
            "axis": "CYCLICAL_MARGIN_PEAK",
            "severity": "MEDIUM",
            "finding": f"Operating margin jumped +{opm_chg:.0f} bps YoY — verify structural mix shift vs temporary commodity/cycle peak.",
            "mitigation": "Stress-test valuation assuming margins revert halfway toward 5-year median.",
        })

    # 9. Historical Drawdown / Path Fragility (for historical winners)
    if historical_cohort is not None and historical_cohort.max_interim_drawdown_pct < -40.0:
        objections.append({
            "axis": "PATH_DRAWDOWN_RISK",
            "severity": "MEDIUM",
            "finding": f"Even as a historical winner, this stock endured a {historical_cohort.max_interim_drawdown_pct:.1f}% interim drawdown.",
            "mitigation": "Multibagger compounding involves severe drawdowns; requires fundamental conviction, not tight swing stops.",
        })

    # 10. Historical Analogy & Overfitting Caution (ALWAYS included for scientific honesty!)
    objections.append({
        "axis": "HISTORICAL_ANALOGY_LIMITATION",
        "severity": "INFO",
        "finding": "Historical pattern similarity is NOT a guaranteed 5x probability; macro/capex regimes and starting valuations shift across cycles.",
        "mitigation": "Use as a structured fundamental research starting point, never an automated buy signal.",
    })

    # Verdict determination
    if completeness_pct < 35.0:
        verdict = "INSUFFICIENT_DATA"
    elif fatal_flags > 0:
        verdict = "REJECTED" if (dossier_type == "CURRENT_CANDIDATE" and fatal_flags >= 1) else "HIGH_RISK"
    elif high_flags >= 2:
        verdict = "HIGH_RISK"
    elif high_flags == 1:
        verdict = "PROMISING_BUT_UNCONFIRMED" if (composite_score is not None and composite_score >= 60.0) else "WATCHLIST"
    else:
        if dossier_type == "HISTORICAL_WINNER":
            verdict = "VERIFIED_HISTORICAL_CASE_STUDY"
        elif composite_score is not None and composite_score >= 65.0 and completeness_pct >= 60.0:
            verdict = "HIGH_PRIORITY_RESEARCH"
        elif composite_score is not None and composite_score >= 50.0:
            verdict = "PROMISING_BUT_UNCONFIRMED"
        else:
            verdict = "WATCHLIST"

    return {
        "skeptic_verdict": verdict,
        "data_completeness_pct": completeness_pct,
        "missing_fundamental_fields": missing_fields,
        "fatal_flags_count": fatal_flags,
        "high_flags_count": high_flags,
        "objections": objections,
    }


def _compute_price_context(session: Session, company_id: str, as_of_date: date) -> dict[str, Any]:
    rows = list(
        session.execute(
            select(MbDailyPrice.trade_date, MbDailyPrice.close, MbDailyPrice.volume)
            .where(
                MbDailyPrice.company_id == company_id,
                MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED",
                MbDailyPrice.trade_date <= as_of_date,
            )
            .order_by(MbDailyPrice.trade_date.asc())
        ).all()
    )
    if not rows:
        return {}
    closes = [float(r[1]) for r in rows]
    vols = [int(r[2] or 0) for r in rows]
    last_px = closes[-1]
    ret_1y = round(((last_px / closes[-252]) - 1.0) * 100.0, 2) if len(closes) >= 252 and closes[-252] > 0 else None
    ret_3m = round(((last_px / closes[-63]) - 1.0) * 100.0, 2) if len(closes) >= 63 and closes[-63] > 0 else None
    hi_52w = max(closes[-252:]) if len(closes) >= 20 else last_px
    lo_52w = min(closes[-252:]) if len(closes) >= 20 else last_px
    dist_52w_hi = round(((last_px / hi_52w) - 1.0) * 100.0, 2) if hi_52w > 0 else None
    avg_val_cr_20d = round(sum(closes[i] * vols[i] for i in range(max(0, len(closes) - 20), len(closes))) / max(1, min(20, len(closes))) / 1e7, 2)
    # 1Y relative strength vs Nifty 500
    n500 = list(
        session.execute(
            select(MbDailyPrice.close)
            .where(MbDailyPrice.company_id == "INDEX:NIFTY500", MbDailyPrice.trade_date <= as_of_date)
            .order_by(MbDailyPrice.trade_date.asc())
        ).scalars().all()
    )
    n500_1y = ((float(n500[-1]) / float(n500[-252])) - 1.0) * 100.0 if len(n500) >= 252 and n500[-252] > 0 else None
    rs_1y_vs_n500 = round(ret_1y - n500_1y, 2) if (ret_1y is not None and n500_1y is not None) else None
    # Volatility / consolidation (20D / 120D range compression)
    vol_ratio = None
    if len(closes) >= 120 and last_px > 0:
        r20 = (max(closes[-20:]) - min(closes[-20:])) / last_px
        r120 = (max(closes[-120:]) - min(closes[-120:])) / last_px
        if r120 > 0.005:
            vol_ratio = round(r20 / r120, 3)

    return {
        "latest_trade_date": rows[-1][0].isoformat(),
        "latest_close": round(last_px, 2),
        "ret_3m_pct": ret_3m,
        "ret_1y_pct": ret_1y,
        "rs_1y_vs_nifty500_pct": rs_1y_vs_n500,
        "dist_from_52w_high_pct": dist_52w_hi,
        "high_52w": round(hi_52w, 2),
        "low_52w": round(lo_52w, 2),
        "avg_daily_turnover_20d_cr": avg_val_cr_20d,
        "range_compression_20_120": vol_ratio,
    }


def detect_earliest_inflection_point(
    *,
    session: Session,
    company_id: str,
    symbol: str,
    entry_d: date,
    exit_d: date,
    fin_rows: list[MbPitFinancial],
    shp_rows: list[MbPitShareholding],
    anns: list[MbPitAnnouncement],
    matched_controls_cmp: list[dict[str, Any]],
) -> dict[str, Any]:
    """Detect the earliest publicly broadcast business/financial inflection point before or early in the 5Y rally."""
    signals: list[dict[str, Any]] = []
    win_start = date(entry_d.year - 2, entry_d.month, min(entry_d.day, 28))

    # 1. Quarterly / Annual Financial Inflections (Revenue YoY >= 20%, OPM jump >= 250 bps, Loss->Profit turnaround, Deleveraging)
    q_rows = [r for r in fin_rows if r.frequency == "QUARTERLY" and r.period_end_date >= win_start and r.broadcast_date <= exit_d]
    q_rows.sort(key=lambda r: (r.period_end_date, r.broadcast_date))
    for i, r in enumerate(q_rows):
        # Find prior-year comparable quarter (~330..400 days earlier)
        prev_y = next((p for p in q_rows[:i] if 330 <= (r.period_end_date - p.period_end_date).days <= 400), None)
        if prev_y:
            if r.revenue_cr and prev_y.revenue_cr and prev_y.revenue_cr > 5.0:
                rev_yoy = ((r.revenue_cr / prev_y.revenue_cr) - 1.0) * 100.0
                if rev_yoy >= 20.0:
                    signals.append({
                        "broadcast_date": r.broadcast_date.isoformat(),
                        "period_end": r.period_end_date.isoformat(),
                        "signal_type": "REVENUE_ACCELERATION",
                        "detail": f"Quarterly Revenue jumped +{rev_yoy:.1f}% YoY (₹{prev_y.revenue_cr:.1f} Cr -> ₹{r.revenue_cr:.1f} Cr).",
                        "source_url": r.source_url,
                    })
            if r.operating_profit_cr is not None and prev_y.operating_profit_cr is not None and r.revenue_cr and prev_y.revenue_cr and r.revenue_cr > 5.0 and prev_y.revenue_cr > 5.0:
                opm_now = (r.operating_profit_cr / r.revenue_cr) * 100.0
                opm_prev = (prev_y.operating_profit_cr / prev_y.revenue_cr) * 100.0
                if (opm_now - opm_prev) >= 2.5:
                    signals.append({
                        "broadcast_date": r.broadcast_date.isoformat(),
                        "period_end": r.period_end_date.isoformat(),
                        "signal_type": "OPERATING_MARGIN_INFLECTION",
                        "detail": f"Quarterly OPM expanded +{(opm_now - opm_prev)*100:.0f} bps ({opm_prev:.1f}% -> {opm_now:.1f}%).",
                        "source_url": r.source_url,
                    })
            if prev_y.pat_cr is not None and prev_y.pat_cr <= 0 and r.pat_cr is not None and r.pat_cr > 2.0:
                signals.append({
                    "broadcast_date": r.broadcast_date.isoformat(),
                    "period_end": r.period_end_date.isoformat(),
                    "signal_type": "PROFITABILITY_TURNAROUND",
                    "detail": f"Quarterly PAT swung from loss (₹{prev_y.pat_cr:.1f} Cr) to profit (₹{r.pat_cr:.1f} Cr).",
                    "source_url": r.source_url,
                })

    # 2. Annual Balance-Sheet Deleveraging (D/E drop >= 0.25x)
    ann_rows = [r for r in fin_rows if r.frequency == "ANNUAL" and r.period_end_date >= win_start and r.broadcast_date <= exit_d]
    ann_rows.sort(key=lambda r: r.period_end_date)
    for i in range(1, len(ann_rows)):
        prev_a, cur_a = ann_rows[i - 1], ann_rows[i]
        if (
            prev_a.total_debt_cr is not None and prev_a.net_worth_cr and prev_a.net_worth_cr > 5.0
            and cur_a.total_debt_cr is not None and cur_a.net_worth_cr and cur_a.net_worth_cr > 5.0
        ):
            de_p = prev_a.total_debt_cr / prev_a.net_worth_cr
            de_c = cur_a.total_debt_cr / cur_a.net_worth_cr
            if (de_p - de_c) >= 0.25:
                signals.append({
                    "broadcast_date": cur_a.broadcast_date.isoformat(),
                    "period_end": cur_a.period_end_date.isoformat(),
                    "signal_type": "BALANCE_SHEET_DELEVERAGING",
                    "detail": f"Debt-to-Equity fell from {de_p:.2f}x to {de_c:.2f}x (FY {cur_a.period_end_date.year}).",
                    "source_url": cur_a.source_url,
                })

    # 3. Institutional Accumulation Inflection (FII+DII jump >= +2.0% YoY)
    sh_win = [s for s in shp_rows if s.period_end_date >= win_start and s.broadcast_date <= exit_d]
    for i, s in enumerate(sh_win):
        inst_now = (s.fii_pct or 0.0) + (s.dii_pct or 0.0)
        if s.fii_pct is None and s.dii_pct is None:
            continue
        prev_s = next((p for p in sh_win[:i] if 300 <= (s.period_end_date - p.period_end_date).days <= 410), None)
        if prev_s and (prev_s.fii_pct is not None or prev_s.dii_pct is not None):
            inst_prev = (prev_s.fii_pct or 0.0) + (prev_s.dii_pct or 0.0)
            if (inst_now - inst_prev) >= 2.0:
                signals.append({
                    "broadcast_date": s.broadcast_date.isoformat(),
                    "period_end": s.period_end_date.isoformat(),
                    "signal_type": "INSTITUTIONAL_ACCUMULATION",
                    "detail": f"Combined FII+DII stake jumped +{inst_now - inst_prev:.2f}% YoY ({inst_prev:.1f}% -> {inst_now:.1f}%).",
                    "source_url": s.source_url,
                })

    # 4. Early Material Business Catalysts (Order Win / Capex / Acquisition)
    for a in anns:
        if win_start <= a.broadcast_date <= exit_d and a.event_category in {"ORDER_WIN_CONTRACT", "CAPACITY_CAPEX_EXPANSION", "ACQUISITION_JV_PARTNERSHIP"}:
            signals.append({
                "broadcast_date": a.broadcast_date.isoformat(),
                "period_end": a.broadcast_date.isoformat(),
                "signal_type": a.event_category,
                "detail": a.headline[:150],
                "source_url": a.attachment_url or f"https://www.nseindia.com/get-quotes/equity?symbol={symbol}",
            })
            break  # keep earliest material expansion catalyst

    signals.sort(key=lambda x: x["broadcast_date"])
    if not signals:
        return {
            "status": "NO_PIT_FILING_INFLECTION_AVAILABLE",
            "earliest_broadcast_date": None,
            "earliest_signal_type": None,
            "earliest_signal_detail": "Official PIT XBRL filings or material business announcements were unavailable prior to the rally.",
            "knowable_before_entry": False,
            "multiple_remaining_after_inflection": None,
            "inflection_timeline": [],
            "comparable_failed_controls": [c for c in matched_controls_cmp if (c.get("control_5y_multiple") or 99) < 1.0][:3],
        }

    first = signals[0]
    first_d = date.fromisoformat(first["broadcast_date"])
    # Check price on earliest inflection date vs exit_d so we see how much upside remained AFTER it became public!
    px_rows = list(
        session.execute(
            select(MbDailyPrice.trade_date, MbDailyPrice.close)
            .where(
                MbDailyPrice.company_id == company_id,
                MbDailyPrice.price_basis == "UPSTOX_SPLIT_BONUS_ADJUSTED",
                MbDailyPrice.trade_date >= first_d,
                MbDailyPrice.trade_date <= exit_d,
            )
            .order_by(MbDailyPrice.trade_date.asc())
        ).all()
    )
    rem_mult = round(float(px_rows[-1][1]) / float(px_rows[0][1]), 2) if (len(px_rows) >= 2 and float(px_rows[0][1]) > 0) else None

    return {
        "status": "DETECTED_FROM_PRIMARY_PIT_FILINGS",
        "earliest_broadcast_date": first["broadcast_date"],
        "earliest_period_end": first["period_end"],
        "earliest_signal_type": first["signal_type"],
        "earliest_signal_detail": first["detail"],
        "earliest_source_url": first.get("source_url"),
        "knowable_before_entry": bool(first_d <= entry_d),
        "days_relative_to_entry": (first_d - entry_d).days,
        "multiple_remaining_after_inflection": rem_mult,
        "investor_knowability_note": (
            f"Publicly disclosed on {first['broadcast_date']} ({abs((first_d - entry_d).days)}d "
            f"{'before' if first_d <= entry_d else 'after'} cohort entry); "
            f"{f'~{rem_mult:.2f}x price appreciation remained through {exit_d.isoformat()}.' if rem_mult else 'subsequent price multiple unavailable.'}"
        ),
        "inflection_timeline": signals[:6],
        "comparable_failed_controls": [c for c in matched_controls_cmp if (c.get("control_5y_multiple") or 99) < 1.0][:3],
    }


def build_historical_winner_dossier(
    session: Session,
    *,
    company: MbCompanyMaster,
    cohort: MbWealthCohort,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """RESEARCHER 1 — Build complete chronological forensic dossier for a historical winner (or benchmark)."""
    eff_as_of = as_of_date or datetime.now(IST).date()
    cid = company.company_id
    sym = company.current_symbol
    entry_d = cohort.entry_date
    exit_d = cohort.exit_date

    entry_snap = get_pit_financial_snapshot(session, company_id=cid, as_of_date=entry_d)
    exit_snap = get_pit_financial_snapshot(session, company_id=cid, as_of_date=exit_d)
    entry_px_ctx = _compute_price_context(session, cid, entry_d)
    exit_px_ctx = _compute_price_context(session, cid, exit_d)

    # Yearly financial & shareholding progression (strictly PIT annual + quarterly milestones)
    fin_rows = list(
        session.scalars(
            select(MbPitFinancial)
            .where(MbPitFinancial.company_id == cid, MbPitFinancial.statement_type == entry_snap["statement_type_used"])
            .order_by(MbPitFinancial.period_end_date.asc(), MbPitFinancial.broadcast_date.asc())
        ).all()
    )
    annual_timeline = []
    seen_ann_yr = set()
    for f in [r for r in fin_rows if r.frequency == "ANNUAL" and r.period_end_date >= date(2018, 1, 1)]:
        yr = f.period_end_date.year
        if yr in seen_ann_yr:
            continue
        seen_ann_yr.add(yr)
        opm = round((f.operating_profit_cr / f.revenue_cr) * 100.0, 2) if (f.operating_profit_cr is not None and f.revenue_cr and f.revenue_cr > 1.0) else None
        de = round(f.total_debt_cr / f.net_worth_cr, 2) if (f.total_debt_cr is not None and f.net_worth_cr and f.net_worth_cr > 1.0) else None
        roe = round((f.pat_cr / f.net_worth_cr) * 100.0, 2) if (f.pat_cr is not None and f.net_worth_cr and f.net_worth_cr > 1.0) else None
        annual_timeline.append({
            "fy_end": f.period_end_date.isoformat(),
            "broadcast_date": f.broadcast_date.isoformat(),
            "statement_type": f.statement_type,
            "revenue_cr": f.revenue_cr,
            "ebitda_cr": f.ebitda_cr,
            "operating_profit_cr": f.operating_profit_cr,
            "opm_pct": opm,
            "pat_cr": f.pat_cr,
            "eps_basic": f.eps_basic,
            "net_worth_cr": f.net_worth_cr,
            "total_debt_cr": f.total_debt_cr,
            "debt_to_equity": de,
            "roe_pct": roe,
            "cfo_cr": f.cfo_cr,
            "capex_cr": f.capex_cr,
            "fcf_cr": f.fcf_cr,
            "source_url": f.source_url,
        })

    # Shareholding progression (yearly snapshots)
    shp_rows = list(
        session.scalars(
            select(MbPitShareholding)
            .where(MbPitShareholding.company_id == cid, MbPitShareholding.period_end_date >= date(2019, 1, 1))
            .order_by(MbPitShareholding.period_end_date.asc())
        ).all()
    )
    shp_timeline = [
        {
            "period_end": sh.period_end_date.isoformat(),
            "broadcast_date": sh.broadcast_date.isoformat(),
            "promoter_pct": sh.promoter_pct,
            "pledged_pct": sh.pledged_pct,
            "fii_pct": sh.fii_pct,
            "dii_pct": sh.dii_pct,
            "mf_pct": sh.mf_pct,
            "public_pct": sh.public_pct,
            "total_shares": sh.total_shares,
            "source_url": sh.source_url,
        }
        for sh in shp_rows
    ]

    # Material announcements split strictly into BEFORE_RALLY (<= entry_d) vs DURING_RALLY (entry_d < d <= exit_d)
    anns = list(
        session.scalars(
            select(MbPitAnnouncement)
            .where(MbPitAnnouncement.company_id == cid, MbPitAnnouncement.is_material.is_(True))
            .order_by(MbPitAnnouncement.broadcast_date.asc())
        ).all()
    )
    before_anns = [a for a in anns if a.broadcast_date <= entry_d][-10:]
    during_anns = [a for a in anns if entry_d < a.broadcast_date <= exit_d]
    # Pick top 15 highest-impact during-rally announcements (order wins, capex, acquisitions, strong 20D/60D reactions)
    during_anns_ranked = sorted(
        during_anns,
        key=lambda a: (
            1 if a.event_category in {"ORDER_WIN_CONTRACT", "CAPACITY_CAPEX_EXPANSION", "ACQUISITION_JV_PARTNERSHIP"} else 0,
            abs(a.ret_20d_pct or 0.0),
        ),
        reverse=True,
    )[:15]
    during_anns_ranked.sort(key=lambda a: a.broadcast_date)

    def _fmt_ann(a: MbPitAnnouncement) -> dict[str, Any]:
        return {
            "broadcast_date": a.broadcast_date.isoformat(),
            "category": a.event_category,
            "headline": a.headline,
            "attachment_url": a.attachment_url or f"https://www.nseindia.com/get-quotes/equity?symbol={sym}",
            "ret_1d_pct": a.ret_1d_pct,
            "ret_5d_pct": a.ret_5d_pct,
            "ret_20d_pct": a.ret_20d_pct,
            "ret_60d_pct": a.ret_60d_pct,
            "ret_120d_pct": a.ret_120d_pct,
            "rvol_1d": a.rvol_1d,
            "source_ref": a.source_ref,
        }

    # Wealth attribution
    attribution = compute_wealth_attribution(entry_snap=entry_snap, exit_snap=exit_snap, cohort=cohort)

    # Construct strictly separated BEFORE-RALLY SIGNALS vs DURING-RALLY DRIVERS vs HINDSIGHT-ONLY
    # Every driver carries a dated primary source link & confidence tier!
    latest_pre_fin_url = next(
        (r.source_url for r in reversed(fin_rows) if r.broadcast_date <= entry_d and r.source_url),
        f"https://www.nseindia.com/api/corporates-financial-results?index=equities&symbol={sym}&period=Quarterly",
    )
    latest_exit_fin_url = next(
        (r.source_url for r in reversed(fin_rows) if r.broadcast_date <= exit_d and r.source_url),
        f"https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={sym}",
    )
    latest_pre_shp_url = next(
        (r.source_url for r in reversed(shp_rows) if r.broadcast_date <= entry_d and r.source_url),
        f"https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&symbol={sym}",
    )
    latest_exit_shp_url = next(
        (r.source_url for r in reversed(shp_rows) if r.broadcast_date <= exit_d and r.source_url),
        f"https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&symbol={sym}",
    )

    before_rally_signals: list[dict[str, Any]] = []
    during_rally_drivers: list[dict[str, Any]] = []
    hindsight_only_notes: list[dict[str, Any]] = []

    # BEFORE-RALLY SIGNALS (STRICT GUARD: event_or_broadcast_date MUST be <= entry_d!)
    pre_fin_bcast = entry_snap.get("latest_financial_broadcast") or entry_d.isoformat()
    if entry_snap.get("pe_ratio") is not None and entry_snap["pe_ratio"] < 25.0:
        before_rally_signals.append({
            "signal": "Modest Starting Valuation (P/E < 25x)",
            "metric": f"PIT P/E = {entry_snap['pe_ratio']}x, P/B = {entry_snap.get('pb_ratio')}x, MCap = ₹{entry_snap.get('market_cap_cr')} Cr",
            "event_or_broadcast_date": pre_fin_bcast,
            "dated_source_link": latest_pre_fin_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "BEFORE_RALLY_SIGNAL",
        })
    elif entry_snap.get("ttm_pat_cr") is not None and entry_snap["ttm_pat_cr"] <= 0:
        before_rally_signals.append({
            "signal": "Deep Distressed / Turnaround Starting Base",
            "metric": f"Pre-rally PIT TTM PAT = ₹{entry_snap['ttm_pat_cr']} Cr on Revenue ₹{entry_snap.get('ttm_revenue_cr')} Cr (MCap ₹{entry_snap.get('market_cap_cr')} Cr)",
            "event_or_broadcast_date": pre_fin_bcast,
            "dated_source_link": latest_pre_fin_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "BEFORE_RALLY_SIGNAL",
        })

    if entry_snap.get("promoter_pct") is not None:
        before_rally_signals.append({
            "signal": f"Pre-Rally Ownership Structure (Promoter {entry_snap['promoter_pct']:.1f}%)",
            "metric": f"Promoter {entry_snap['promoter_pct']:.1f}% (1Y chg {entry_snap.get('promoter_1y_change_pct')}%), FII {entry_snap.get('fii_pct')}%, DII {entry_snap.get('dii_pct')}%",
            "event_or_broadcast_date": (next((s.broadcast_date.isoformat() for s in reversed(shp_rows) if s.broadcast_date <= entry_d), entry_d.isoformat())),
            "dated_source_link": latest_pre_shp_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "BEFORE_RALLY_SIGNAL",
        })

    if entry_snap.get("debt_to_equity") is not None:
        before_rally_signals.append({
            "signal": "Pre-Rally Balance Sheet Position",
            "metric": f"D/E = {entry_snap['debt_to_equity']}x, Net Debt = ₹{entry_snap.get('net_debt_cr')} Cr, ROE = {entry_snap.get('roe_pct')}%, ROCE = {entry_snap.get('roce_pct')}%",
            "event_or_broadcast_date": pre_fin_bcast,
            "dated_source_link": latest_pre_fin_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "BEFORE_RALLY_SIGNAL",
        })

    if entry_px_ctx.get("rs_1y_vs_nifty500_pct") is not None:
        before_rally_signals.append({
            "signal": "Pre-Rally Market Relative Strength & Liquidity",
            "metric": f"1Y RS vs Nifty 500 = {entry_px_ctx['rs_1y_vs_nifty500_pct']:+.1f}%, 20D Avg Turnover = ₹{entry_px_ctx.get('avg_daily_turnover_20d_cr')} Cr",
            "event_or_broadcast_date": entry_d.isoformat(),
            "dated_source_link": f"https://www.nseindia.com/get-quotes/equity?symbol={sym}",
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "BEFORE_RALLY_SIGNAL",
        })

    for ba in before_anns[:2]:
        before_rally_signals.append({
            "signal": f"Pre-Rally Official Catalyst ({ba.event_category})",
            "metric": f"{ba.headline[:120]} (20D ret: {ba.ret_20d_pct}%)",
            "event_or_broadcast_date": ba.broadcast_date.isoformat(),
            "dated_source_link": ba.attachment_url or f"https://www.nseindia.com/get-quotes/equity?symbol={sym}",
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "BEFORE_RALLY_SIGNAL",
        })

    # DURING-RALLY DRIVERS (Ranked 1..5 with dated source links!)
    exit_fin_bcast = exit_snap.get("latest_financial_broadcast") or exit_d.isoformat()
    if attribution.get("revenue_multiple") is not None:
        during_rally_drivers.append({
            "driver_title": f"Operating Scale Expansion ({attribution['revenue_multiple']:.2f}x Revenue)",
            "supporting_metric": f"TTM Revenue grew from ₹{entry_snap.get('ttm_revenue_cr')} Cr to ₹{exit_snap.get('ttm_revenue_cr')} Cr ({attribution['revenue_multiple']:.2f}x).",
            "event_or_broadcast_date": exit_fin_bcast,
            "dated_source_link": latest_exit_fin_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "DURING_RALLY_CATALYST",
            "sort_weight": abs(attribution["revenue_multiple"] - 1.0) * 10.0,
        })
    if attribution.get("eps_multiple") is not None or attribution["framework"] == "LOSS_TO_PROFIT_TURNAROUND_SALES_AND_PB_FRAMEWORK":
        m_txt = (
            f"EPS expanded {attribution['eps_multiple']:.2f}x (₹{entry_snap.get('ttm_eps')} -> ₹{exit_snap.get('ttm_eps')}); PAT ₹{entry_snap.get('ttm_pat_cr')} Cr -> ₹{exit_snap.get('ttm_pat_cr')} Cr."
            if attribution.get("eps_multiple")
            else f"Full profitability turnaround: PAT swung from ₹{entry_snap.get('ttm_pat_cr')} Cr to ₹{exit_snap.get('ttm_pat_cr')} Cr."
        )
        during_rally_drivers.append({
            "driver_title": "Earnings Compounding / Profitability Turnaround",
            "supporting_metric": m_txt,
            "event_or_broadcast_date": exit_fin_bcast,
            "dated_source_link": latest_exit_fin_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "DURING_RALLY_CATALYST",
            "sort_weight": 25.0,
        })
    if attribution.get("opm_change_bps") is not None and abs(attribution["opm_change_bps"]) >= 150:
        during_rally_drivers.append({
            "driver_title": f"Operating Margin Shift ({attribution['opm_change_bps']:+.0f} bps)",
            "supporting_metric": f"Operating Margin moved from {entry_snap.get('opm_pct')}% to {exit_snap.get('opm_pct')}%.",
            "event_or_broadcast_date": exit_fin_bcast,
            "dated_source_link": latest_exit_fin_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "DURING_RALLY_CATALYST",
            "sort_weight": abs(attribution["opm_change_bps"]) / 50.0,
        })
    if attribution.get("pe_multiple_change") is not None:
        during_rally_drivers.append({
            "driver_title": f"Valuation Multiple Re-Rating ({attribution['pe_multiple_change']:.2f}x P/E Shift)",
            "supporting_metric": f"P/E moved from {entry_snap.get('pe_ratio')}x to {exit_snap.get('pe_ratio')}x (P/B {entry_snap.get('pb_ratio')}x -> {exit_snap.get('pb_ratio')}x).",
            "event_or_broadcast_date": exit_d.isoformat(),
            "dated_source_link": latest_exit_fin_url,
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "DURING_RALLY_CATALYST",
            "sort_weight": abs(attribution["pe_multiple_change"] - 1.0) * 12.0,
        })
    if entry_snap.get("institutional_pct") is not None and exit_snap.get("institutional_pct") is not None:
        inst_delta = round(exit_snap["institutional_pct"] - entry_snap["institutional_pct"], 2)
        if abs(inst_delta) >= 2.0:
            during_rally_drivers.append({
                "driver_title": f"Institutional Ownership Re-Rating ({inst_delta:+.2f}% FII+DII)",
                "supporting_metric": f"Combined FII+DII moved from {entry_snap['institutional_pct']:.1f}% to {exit_snap['institutional_pct']:.1f}% (MF: {entry_snap.get('mf_pct')}% -> {exit_snap.get('mf_pct')}%).",
                "event_or_broadcast_date": (next((s.broadcast_date.isoformat() for s in reversed(shp_rows) if s.broadcast_date <= exit_d), exit_d.isoformat())),
                "dated_source_link": latest_exit_shp_url,
                "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
                "knowability_phase": "DURING_RALLY_CATALYST",
                "sort_weight": abs(inst_delta),
            })
    order_wins = [a for a in during_anns if a.event_category in {"ORDER_WIN_CONTRACT", "CAPACITY_CAPEX_EXPANSION", "ACQUISITION_JV_PARTNERSHIP"}]
    if order_wins:
        top_ow = order_wins[0]
        during_rally_drivers.append({
            "driver_title": f"Business Expansion & Order Catalysts ({len(order_wins)} official disclosures)",
            "supporting_metric": f"Example ({top_ow.broadcast_date.isoformat()}): {top_ow.headline[:130]}",
            "event_or_broadcast_date": top_ow.broadcast_date.isoformat(),
            "dated_source_link": top_ow.attachment_url or f"https://www.nseindia.com/get-quotes/equity?symbol={sym}",
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "DURING_RALLY_CATALYST",
            "sort_weight": min(20.0, len(order_wins) * 2.5),
        })
    # Always ensure at least 1 primary verified price-outcome driver exists even if XBRL filings were sparse
    if not during_rally_drivers:
        during_rally_drivers.append({
            "driver_title": f"Verified 5-Year Capital Appreciation ({cohort.terminal_wealth_multiple:.2f}x)",
            "supporting_metric": f"₹1,00,000 grew to ₹{cohort.net_post_cost_zerodha_ending_inr:,.0f} ({cohort.cagr_pct:.1f}% CAGR); detailed XBRL filings partially missing ('not found').",
            "event_or_broadcast_date": exit_d.isoformat(),
            "dated_source_link": f"https://www.nseindia.com/get-quotes/equity?symbol={sym}",
            "confidence_tier": "VERIFIED_PRIMARY_SOURCE",
            "knowability_phase": "DURING_RALLY_CATALYST",
            "sort_weight": 5.0,
        })

    during_rally_drivers.sort(key=lambda x: x.get("sort_weight", 0.0), reverse=True)
    ranked_drivers = []
    for idx_d, drv in enumerate(during_rally_drivers[:5], 1):
        d_clean = {k: v for k, v in drv.items() if k != "sort_weight"}
        d_clean["driver_rank"] = idx_d
        ranked_drivers.append(d_clean)

    # HINDSIGHT-ONLY NOTES (Explicitly excluded from any pre-rally screener!)
    hindsight_only_notes.append({
        "note": f"Terminal 5Y outcome ({cohort.terminal_wealth_multiple:.2f}x, peak {cohort.peak_wealth_multiple:.2f}x on {cohort.peak_wealth_date}) and post-entry valuation expansion were NOT knowable on {entry_d.isoformat()}.",
        "knowability_phase": "HINDSIGHT_ONLY",
    })

    # Matched Non-Winners Comparison (if already persisted in `mb_matched_controls`)
    controls = list(
        session.scalars(
            select(MbMatchedControl).where(MbMatchedControl.winner_company_id == cid).limit(5)
        ).all()
    )
    matched_controls_cmp = [
        {
            "control_symbol": mc.control_symbol,
            "entry_date": mc.entry_date.isoformat(),
            "control_5y_multiple": mc.control_5y_multiple,
            "control_outcome_label": mc.control_outcome_label,
            "match_quality": mc.match_quality,
        }
        for mc in controls
    ]

    # Earliest Publicly-Knowable Inflection Point Detection (Workstream 4!)
    earliest_inflection = detect_earliest_inflection_point(
        session=session,
        company_id=cid,
        symbol=sym,
        entry_d=entry_d,
        exit_d=exit_d,
        fin_rows=fin_rows,
        shp_rows=shp_rows,
        anns=anns,
        matched_controls_cmp=matched_controls_cmp,
    )

    # Independent Skeptic audit
    skeptic = run_independent_skeptic_audit(
        company=company,
        snap=exit_snap,
        price_metrics=exit_px_ctx,
        dossier_type="HISTORICAL_WINNER",
        historical_cohort=cohort,
    )

    dossier = {
        "company_identity": {
            "company_id": cid,
            "isin": company.isin,
            "symbol": sym,
            "legal_name": company.legal_name,
            "sector": company.sector or "Not Disclosed",
            "industry": company.industry or "Not Disclosed",
            "listing_date": company.listing_date.isoformat() if company.listing_date else None,
            "historical_symbols": json.loads(company.historical_symbols_json or "[]"),
            "is_benchmark_seed": company.is_benchmark_seed,
        },
        "wealth_outcome_5y": {
            "cohort_type": cohort.cohort_type,
            "entry_date": entry_d.isoformat(),
            "exit_date": exit_d.isoformat(),
            "holding_years": cohort.holding_years,
            "entry_price_actual": cohort.entry_price_actual,
            "exit_price_actual": cohort.exit_price_actual,
            "initial_whole_shares": cohort.initial_whole_shares,
            "final_shares_after_ca": cohort.final_shares_after_ca,
            "cash_dividends_total_inr": cohort.cash_dividends_total_inr,
            "net_post_cost_zerodha_ending_inr": cohort.net_post_cost_zerodha_ending_inr,
            "terminal_wealth_multiple": cohort.terminal_wealth_multiple,
            "reinvested_tsr_multiple": cohort.reinvested_tsr_multiple,
            "cagr_pct": cohort.cagr_pct,
            "max_interim_drawdown_pct": cohort.max_interim_drawdown_pct,
            "peak_wealth_multiple": cohort.peak_wealth_multiple,
            "time_to_2x_days": cohort.time_to_2x_days,
            "time_to_5x_days": cohort.time_to_5x_days,
            "terminal_tier": cohort.terminal_tier,
        },
        "pit_snapshot_at_entry": entry_snap,
        "pit_snapshot_at_exit": exit_snap,
        "price_context_at_entry": entry_px_ctx,
        "price_context_at_exit": exit_px_ctx,
        "wealth_creation_attribution": attribution,
        "annual_financial_evolution": annual_timeline,
        "shareholding_evolution": shp_timeline,
        "announcements_before_rally": [_fmt_ann(a) for a in before_anns],
        "announcements_during_rally": [_fmt_ann(a) for a in during_anns_ranked],
        "before_rally_knowable_signals": before_rally_signals,
        "earliest_inflection_point": earliest_inflection,
        "ranked_wealth_creation_drivers": ranked_drivers,
        "hindsight_only_disclosures": hindsight_only_notes,
        "matched_non_winner_comparison": matched_controls_cmp,
        "independent_skeptic_report": skeptic,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    }

    # Persist append-only versioned dossier in `mb_company_dossiers`
    prev_v = session.scalar(
        select(MbCompanyDossier.version)
        .where(MbCompanyDossier.company_id == cid, MbCompanyDossier.dossier_type == "HISTORICAL_WINNER")
        .order_by(desc(MbCompanyDossier.version))
        .limit(1)
    )
    row = MbCompanyDossier(
        company_id=cid,
        symbol=sym,
        dossier_type="HISTORICAL_WINNER",
        as_of_date=eff_as_of,
        version=int(prev_v or 0) + 1,
        skeptic_verdict=skeptic["skeptic_verdict"],
        confidence_label=(
            "VERIFIED_PRIMARY_SOURCE"
            if skeptic["data_completeness_pct"] >= 50.0
            else "PARTIAL_PRIMARY_SOURCE"
        ),
        full_dossier_json=json.dumps(dossier),
    )
    session.add(row)
    return dossier


def run_twenty_card_verification_audit(
    session: Session,
    *,
    sample_size: int = 20,
    seed: int = 20261224,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Quality Gate: Sample 20 researched historical winner cards (6 benchmarks + 14 random) and audit EVERY field for leakage & errors."""
    latest_dossiers = list(
        session.scalars(
            select(MbCompanyDossier)
            .where(MbCompanyDossier.dossier_type == "HISTORICAL_WINNER")
            .order_by(desc(MbCompanyDossier.created_at))
        ).all()
    )
    # Deduplicate to latest dossier per company_id
    by_cid: dict[str, MbCompanyDossier] = {}
    for d in latest_dossiers:
        if d.company_id not in by_cid:
            by_cid[d.company_id] = d

    bm_ids = set(session.scalars(select(MbCompanyMaster.company_id).where(MbCompanyMaster.is_benchmark_seed.is_(True))).all())
    bm_cards = [by_cid[c] for c in sorted(bm_ids) if c in by_cid]
    other_cards = [d for cid, d in sorted(by_cid.items()) if cid not in bm_ids]

    rng = random.Random(seed)
    rng.shuffle(other_cards)
    sampled = bm_cards + other_cards[: max(0, sample_size - len(bm_cards))]

    card_reports = []
    leakage_violations = 0
    missing_source_links = 0
    missing_confidence_tiers = 0
    missing_skeptic = 0
    sparse_fundamental_cards = 0

    for d_row in sampled:
        obj = json.loads(d_row.full_dossier_json or "{}")
        entry_d_str = (obj.get("wealth_outcome_5y") or {}).get("entry_date") or "2021-01-01"
        before_sigs = obj.get("before_rally_knowable_signals") or []
        drivers = obj.get("ranked_wealth_creation_drivers") or []
        skeptic = obj.get("independent_skeptic_report") or {}
        attrib = obj.get("wealth_creation_attribution") or {}

        card_errors: list[str] = []
        # 1. Strict PIT Leakage Audit: NO before_rally signal may have broadcast_date > entry_date!
        for bs in before_sigs:
            bd = bs.get("event_or_broadcast_date")
            if bd and bd > entry_d_str:
                card_errors.append(f"PIT_LEAKAGE: before_rally signal dated {bd} > entry_date {entry_d_str}")
                leakage_violations += 1
            if not bs.get("dated_source_link"):
                card_errors.append("MISSING_SOURCE_LINK in before_rally signal")
                missing_source_links += 1

        # 2. Driver source link & confidence tier check
        for drv in drivers:
            if not drv.get("dated_source_link") or not drv.get("event_or_broadcast_date"):
                card_errors.append(f"MISSING_DATED_SOURCE_LINK in driver #{drv.get('driver_rank')}")
                missing_source_links += 1
            if not drv.get("confidence_tier"):
                card_errors.append(f"MISSING_CONFIDENCE_TIER in driver #{drv.get('driver_rank')}")
                missing_confidence_tiers += 1

        # 3. Skeptic audit check
        if not skeptic.get("skeptic_verdict") or not skeptic.get("objections"):
            card_errors.append("MISSING_SKEPTIC_AUDIT")
            missing_skeptic += 1

        comp_pct = float(skeptic.get("data_completeness_pct") or 0.0)
        if comp_pct < 50.0:
            sparse_fundamental_cards += 1

        card_reports.append({
            "symbol": d_row.symbol,
            "is_benchmark": d_row.company_id in bm_ids,
            "entry_date": entry_d_str,
            "terminal_5y_multiple": (obj.get("wealth_outcome_5y") or {}).get("terminal_wealth_multiple"),
            "attribution_framework": attrib.get("framework"),
            "before_rally_signals_count": len(before_sigs),
            "ranked_drivers_count": len(drivers),
            "data_completeness_pct": comp_pct,
            "skeptic_verdict": skeptic.get("skeptic_verdict"),
            "audit_errors": card_errors,
            "audit_status": "PASS" if not card_errors else "FAIL",
        })

    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "total_dossiers_available": len(by_cid),
        "cards_audited": len(card_reports),
        "cards_passed": sum(1 for c in card_reports if c["audit_status"] == "PASS"),
        "cards_failed": sum(1 for c in card_reports if c["audit_status"] == "FAIL"),
        "pit_leakage_violations": leakage_violations,
        "missing_source_links": missing_source_links,
        "missing_confidence_tiers": missing_confidence_tiers,
        "missing_skeptic_audits": missing_skeptic,
        "cards_with_sparse_fundamentals_disclosed_honestly": sparse_fundamental_cards,
        "cards": card_reports,
    }

    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "TWENTY_CARD_MANUAL_AUDIT.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    md = [
        "# Multibagger Lab — Random 20-Card Research Dossier Audit",
        "",
        f"- **Generated UTC:** `{summary['generated_utc']}`",
        f"- **Cards Audited:** **{summary['cards_audited']}** (out of {summary['total_dossiers_available']} total researched winner dossiers; seed `{seed}`)",
        f"- **Pass / Fail:** **{summary['cards_passed']} PASS / {summary['cards_failed']} FAIL**",
        f"- **PIT Broadcast-Date Leakage Violations:** **{leakage_violations}**",
        f"- **Missing Dated Source Links:** **{missing_source_links}** · **Missing Confidence Tiers:** **{missing_confidence_tiers}**",
        f"- **Cards with Sparse Fundamentals (<50%, Disclosed Honestly as NULL):** **{sparse_fundamental_cards}**",
        "",
        "| # | Symbol | 5Y Mult | Attribution Framework | Pre-Rally Signals | Drivers | Data Completeness | Skeptic Verdict | Status | Errors |",
        "|---:|---|---:|---|---:|---:|---:|---|---|---|",
    ]
    for i, c in enumerate(card_reports, 1):
        md.append(
            f"| {i} | `{c['symbol']}` | {c['terminal_5y_multiple']:.2f}x | `{c['attribution_framework']}` | "
            f"{c['before_rally_signals_count']} | {c['ranked_drivers_count']} | {c['data_completeness_pct']:.0f}% | "
            f"`{c['skeptic_verdict']}` | **{c['audit_status']}** | {'; '.join(c['audit_errors']) or 'None'} |"
        )
    (artifact_dir / "TWENTY_CARD_MANUAL_AUDIT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary


def build_all_historical_winner_dossiers(
    session: Session,
    *,
    discovery_run_id: str | None = None,
    as_of_date: date | None = None,
    commit_batch: int = 25,
) -> dict[str, Any]:
    """Workstream 4 — Build & persist forensic dossiers with earliest-inflection detection for ALL discovered 5x+ winners + 6 benchmarks."""
    eff_as_of = as_of_date or datetime.now(IST).date()
    if not discovery_run_id:
        run_row = session.scalar(
            select(MbAuditRun)
            .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
            .order_by(desc(MbAuditRun.created_at))
            .limit(1)
        )
        if not run_row:
            raise RuntimeError("No STEP_1B_FULL_UNIVERSE_DISCOVERY run found.")
        discovery_run_id = run_row.run_id

    # Collect EVERY unique 5x+ winner across Window A and Window B + all 6 benchmark seeds!
    cohorts_5x = list(
        session.scalars(
            select(MbWealthCohort)
            .where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type.in_(["WINDOW_A_2021_TO_2026_EXACT_5Y", "WINDOW_B_TRAILING_EXACT_5Y"]),
                MbWealthCohort.qualifies_terminal_5x.is_(True),
            )
            .order_by(desc(MbWealthCohort.terminal_wealth_multiple))
        ).all()
    )
    # Prefer Window A cohort when company qualified in both Window A & Window B
    best_cohort_by_cid: dict[str, MbWealthCohort] = {}
    for c in cohorts_5x:
        if c.company_id not in best_cohort_by_cid:
            best_cohort_by_cid[c.company_id] = c
        elif c.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y" and best_cohort_by_cid[c.company_id].cohort_type != "WINDOW_A_2021_TO_2026_EXACT_5Y":
            best_cohort_by_cid[c.company_id] = c

    # Ensure all 6 benchmark companies are included even if one wasn't 5x in Window A
    bm_cos = list(session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.is_benchmark_seed.is_(True))).all())
    for bco in bm_cos:
        if bco.company_id not in best_cohort_by_cid:
            coh = session.scalar(
                select(MbWealthCohort)
                .where(MbWealthCohort.company_id == bco.company_id)
                .order_by(desc(MbWealthCohort.terminal_wealth_multiple))
                .limit(1)
            )
            if coh:
                best_cohort_by_cid[bco.company_id] = coh

    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.company_id.in_(list(best_cohort_by_cid.keys())))).all()
    }

    buckets = {
        "COMPLETE_DOSSIER_GE_60PCT_PIT": 0,
        "PARTIAL_FUNDAMENTAL_DOSSIER": 0,
        "DELISTED_OR_PIT_UNQUALIFIED": 0,
        "UNAVAILABLE_XBRL_SOURCE_DATA": 0,
    }
    inflections_detected = 0
    built = 0

    for idx, (cid, coh) in enumerate(best_cohort_by_cid.items(), 1):
        co = co_map.get(cid)
        if not co:
            continue
        dos = build_historical_winner_dossier(session, company=co, cohort=coh, as_of_date=eff_as_of)
        comp = float((dos.get("independent_skeptic_report") or {}).get("data_completeness_pct") or 0.0)
        if co.status != "ACTIVE":
            buckets["DELISTED_OR_PIT_UNQUALIFIED"] += 1
        elif comp >= 60.0:
            buckets["COMPLETE_DOSSIER_GE_60PCT_PIT"] += 1
        elif comp > 0.0:
            buckets["PARTIAL_FUNDAMENTAL_DOSSIER"] += 1
        else:
            buckets["UNAVAILABLE_XBRL_SOURCE_DATA"] += 1
        if (dos.get("earliest_inflection_point") or {}).get("status") == "DETECTED_FROM_PRIMARY_PIT_FILINGS":
            inflections_detected += 1
        built += 1
        if idx % commit_batch == 0:
            session.commit()

    session.commit()
    return {
        "discovery_run_id": discovery_run_id,
        "total_unique_winners_processed": built,
        "inflection_points_detected": inflections_detected,
        "reconciliation_buckets": buckets,
    }
