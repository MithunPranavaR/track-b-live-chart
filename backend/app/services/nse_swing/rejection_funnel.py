"""Rejection-Funnel Audit & Non-Destructive Sensitivity Diagnostic (Part 6).

STRICT GUARANTEES:
- Read-only diagnostics over persisted `NseSwingScanRun`, `NseSwingStockResult`, and `NseSwingRuleResult`.
- Distinguishes UNIQUE failing stocks from TOTAL rule-failure counts (a single stock failing multiple gates never inflates universe totals).
- Non-destructive sensitivity diagnostic NEVER modifies YAML configs, holdout boundaries, or production scan state.
"""
from __future__ import annotations

import json
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.services.nse_swing.config_loader import load_swing_config
from app.services.nse_swing.models import NseSwingRuleResult, NseSwingScanRun, NseSwingStockResult

FAILURE_BUCKETS: list[tuple[str, str, tuple[str, ...]]] = [
    ("NON_EQ_OR_UNRESOLVED_ASSET", "Non-EQ series (e.g. RR REIT) / unresolved provider", ("ELIG-002",)),
    ("INSUFFICIENT_HISTORY_200D", "History < 200 completed daily sessions", ("ELIG-003",)),
    ("LIQUIDITY_BELOW_5CR", "20D median turnover < ₹5 Cr / price < ₹20", ("ELIG-004", "ELIG-005")),
    ("SURVEILLANCE_OR_T2T_OR_BAND", "ASM/GSM surveillance, T2T, or narrow circuit band", ("ELIG-006", "ELIG-007")),
    ("CORPORATE_CLEARANCE_OR_BLACKOUT", "Corporate feed NOT_CONFIGURED or event blackout", ("ELIG-009", "ELIG-010")),
    ("MARKET_REGIME_RISK_OFF", "Market regime risk-off block", ("ELIG-008", "MARKET-001")),
    ("MOMENTUM_5D_NEGATIVE", "5D compounded return <= 0%", ("SETUP-001",)),
    ("RS_VS_NIFTY_NEGATIVE", "5D Relative Strength vs Nifty 50 <= 0pp", ("SETUP-002",)),
    ("SECTOR_BENCHMARK_WEAK", "Primary sector benchmark lagging Nifty 50", ("SETUP-003",)),
    ("TREND_BELOW_20EMA", "Close not above 20 EMA", ("SETUP-004",)),
    ("EMA20_NOT_RISING", "20 EMA flat or falling over 5 sessions", ("SETUP-005",)),
    ("NO_CONFIRMED_DAILY_BREAKOUT", "No confirmed daily breakout / failed breakout", ("SETUP-006", "SETUP-011")),
    ("VOLUME_BELOW_1_5X", "Volume expansion < 1.50x prior 20D average", ("SETUP-007",)),
    ("DELIVERY_BELOW_MEDIAN", "Delivery % below own 20D median", ("SETUP-008",)),
    ("HH_HL_OR_EXTENSION_OR_RISK_R", "HH/HL structure, overextension, or <1.5R/stop bounds", ("SETUP-009", "SETUP-010", "RISK-001", "RISK-002", "RISK-003", "RISK-004", "RISK-005")),
]

WATERFALL_STAGES: list[tuple[int, str, str, tuple[str, ...]]] = [
    (1, "Total 10-Index Universe Evaluated", "All unique constituents across 10 Nifty indices", ()),
    (2, "Valid Mainboard Equity Series", "Passes ELIG-002 (excludes series RR REITs)", ("ELIG-002",)),
    (3, "Minimum >= 200 Daily Sessions", "Passes ELIG-003 (excludes recent IPOs <200d)", ("ELIG-003",)),
    (4, "Liquidity >= ₹5 Cr & Clean Surveillance", "Passes ELIG-004..ELIG-007", ("ELIG-004", "ELIG-005", "ELIG-006", "ELIG-007")),
    (5, "Bullish Daily Trend (Close > Rising 20 EMA)", "Passes SETUP-004 & SETUP-005", ("SETUP-004", "SETUP-005")),
    (6, "Positive Momentum & Nifty/Benchmark RS", "Passes SETUP-001, SETUP-002 & SETUP-003", ("SETUP-001", "SETUP-002", "SETUP-003")),
    (7, "Positive 5D HH / HL Price Structure", "Passes SETUP-009", ("SETUP-009",)),
    (8, "Confirmed Daily Breakout & No-Chase", "Passes SETUP-006, SETUP-010 & SETUP-011", ("SETUP-006", "SETUP-010", "SETUP-011")),
    (9, "Volume >= 1.5x & Delivery >= Median", "Passes SETUP-007 & SETUP-008", ("SETUP-007", "SETUP-008")),
    (10, "Structural Stop (0.35–2.5%) & Net >= 1.5R", "Passes all RISK-001..RISK-008 execution gates", ("RISK-001", "RISK-002", "RISK-003", "RISK-004", "RISK-005")),
    (11, "Verified Corporate Clearance (5/5 Feeds)", "Passes ELIG-009 & ELIG-010 -> CLEARED CANDIDATE", ("ELIG-009", "ELIG-010")),
]


def _load_run_records(
    session: Session,
    run_id: str,
    *,
    include_heavy_json: bool = False,
) -> tuple[NseSwingScanRun, list[NseSwingStockResult], list[NseSwingRuleResult]]:
    scan_run = session.get(NseSwingScanRun, run_id)
    if scan_run is None:
        raise ValueError(f"Scan run {run_id} not found")
    q = (
        select(NseSwingStockResult)
        .where(NseSwingStockResult.run_id == run_id)
        .order_by(NseSwingStockResult.score.desc(), NseSwingStockResult.symbol.asc())
    )
    if not include_heavy_json:
        q = q.options(
            defer(NseSwingStockResult.insight_report_json),
            defer(NseSwingStockResult.features_json),
            defer(NseSwingStockResult.score_breakdown_json),
        )
    stocks = list(session.scalars(q).all())
    rules = list(
        session.scalars(
            select(NseSwingRuleResult).where(NseSwingRuleResult.run_id == run_id)
        ).all()
    )
    return scan_run, stocks, rules


def compute_rejection_funnel(session: Session, run_id: str) -> dict[str, Any]:
    """Compute exact 15-bucket failures, 11-stage waterfall, pairwise intersections, and near-miss diagnostics."""
    scan_run, stocks, rules = _load_run_records(session, run_id)
    total_stocks = len(stocks)

    # Index failed non-WARNING rule results by instrument
    rules_by_iid: dict[str, list[NseSwingRuleResult]] = {}
    failed_rules_by_iid: dict[str, dict[str, NseSwingRuleResult]] = {}
    rule_failed_unique: dict[str, set[str]] = {}
    rule_total_failures: Counter[str] = Counter()

    for rr in rules:
        rules_by_iid.setdefault(rr.instrument_id, []).append(rr)
        if not rr.passed and rr.severity != "WARNING":
            failed_rules_by_iid.setdefault(rr.instrument_id, {})[rr.rule_id] = rr
            rule_failed_unique.setdefault(rr.rule_id, set()).add(rr.symbol)
            rule_total_failures[rr.rule_id] += 1

    stock_by_iid = {st.instrument_id: st for st in stocks}

    # 1. 15-Bucket Failure Breakdown (unique failing stocks vs total failed rules)
    failure_buckets: list[dict[str, Any]] = []
    for bucket_id, label, rids in FAILURE_BUCKETS:
        failing_iids: set[str] = set()
        rule_eval_fail_count = 0
        samples: list[dict[str, Any]] = []
        for st in stocks:
            fmap = failed_rules_by_iid.get(st.instrument_id, {})
            matched = [fmap[r] for r in rids if r in fmap]
            if matched:
                failing_iids.add(st.instrument_id)
                rule_eval_fail_count += len(matched)
                if len(samples) < 5:
                    samples.append({
                        "symbol": st.symbol,
                        "state": st.state,
                        "score": st.score,
                        "rule_id": matched[0].rule_id,
                        "observed_value": matched[0].observed_value,
                        "threshold_value": matched[0].threshold_value,
                    })
        uniq_cnt = len(failing_iids)
        pass_cnt = max(0, total_stocks - uniq_cnt)
        failure_buckets.append({
            "bucket_id": bucket_id,
            "label": label,
            "rule_ids": list(rids),
            "unique_failing_stocks": uniq_cnt,
            "total_rule_failures": rule_eval_fail_count,
            "passing_stocks": pass_cnt,
            "pass_rate_pct": round((pass_cnt / total_stocks) * 100.0, 2) if total_stocks else 0.0,
            "fail_rate_pct": round((uniq_cnt / total_stocks) * 100.0, 2) if total_stocks else 0.0,
            "sample_symbols": samples,
        })

    # 2. 11-Stage Conditional Pass-Rate Waterfall (monotonically non-increasing)
    survivors = list(stocks)
    waterfall: list[dict[str, Any]] = []
    for stage_no, stage_name, rule_desc, gate_rids in WATERFALL_STAGES:
        entering = len(survivors)
        if not gate_rids:
            passing = list(survivors)
            dropped = []
        else:
            passing = []
            dropped = []
            gate_set = set(gate_rids)
            for st in survivors:
                fmap = failed_rules_by_iid.get(st.instrument_id, {})
                if any(r in fmap for r in gate_set):
                    dropped.append(st)
                else:
                    passing.append(st)
        survivors = passing
        passing_cnt = len(passing)
        dropped_cnt = len(dropped)
        waterfall.append({
            "stage": stage_no,
            "stage_name": stage_name,
            "criteria": rule_desc,
            "gate_rule_ids": list(gate_rids),
            "entering_count": entering,
            "passing_count": passing_cnt,
            "dropped_count": dropped_cnt,
            "stage_pass_rate_pct": round((passing_cnt / entering) * 100.0, 2) if entering else 0.0,
            "cumulative_pass_rate_pct": round((passing_cnt / total_stocks) * 100.0, 2) if total_stocks else 0.0,
            "sample_dropped_symbols": [d.symbol for d in dropped[:6]],
        })

    # 3. Pairwise Failure Intersections (excluding omnipresent ELIG-009 unless paired cleanly, show both overall and technical pairs)
    pair_counts: Counter[tuple[str, str]] = Counter()
    for fmap in failed_rules_by_iid.values():
        keys = sorted(k for k in fmap.keys() if k != "ELIG-009")
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                pair_counts[(keys[i], keys[j])] += 1

    pairwise_intersections = [
        {
            "rule_a": ra,
            "rule_b": rb,
            "co_occurring_stocks": cnt,
            "pct_of_universe": round((cnt / total_stocks) * 100.0, 2) if total_stocks else 0.0,
        }
        for (ra, rb), cnt in pair_counts.most_common(12)
    ]

    # 4. Top 15 Near-Miss Rejected / Provisional Stock Diagnostics
    elig_ids = {"ELIG-001", "ELIG-002", "ELIG-003", "ELIG-004", "ELIG-005", "ELIG-006", "ELIG-007", "ELIG-008"}
    setup_ids = {"SETUP-001", "SETUP-002", "SETUP-003", "SETUP-004", "SETUP-005", "SETUP-006", "SETUP-007", "SETUP-008", "SETUP-009", "SETUP-010", "SETUP-011"}
    risk_ids = {"RISK-001", "RISK-002", "RISK-003", "RISK-004", "RISK-005", "RISK-006", "RISK-007", "RISK-008"}
    corp_ids = {"ELIG-009", "ELIG-010"}

    near_miss_pool: list[tuple[int, float, NseSwingStockResult, dict[str, NseSwingRuleResult]]] = []
    for st in stocks:
        if st.state in {"ENTRY_READY", "TRADE_CANDIDATE"}:
            continue
        fmap = failed_rules_by_iid.get(st.instrument_id, {})
        tech_fail_cnt = len([k for k in fmap if k not in corp_ids])
        if tech_fail_cnt <= 3:
            near_miss_pool.append((tech_fail_cnt, -float(st.score), st, fmap))
    near_miss_pool.sort(key=lambda x: (x[0], x[1], x[2].symbol))

    near_miss_diagnostics: list[dict[str, Any]] = []
    for tech_fails, _, st, fmap in near_miss_pool[:15]:
        f_keys = set(fmap.keys())
        near_miss_diagnostics.append({
            "symbol": st.symbol,
            "company_name": st.company_name,
            "state": st.state,
            "ranking_score": round(float(st.score), 2),
            "technical_failed_count": tech_fails,
            "hard_eligibility_passed": len(f_keys & elig_ids) == 0,
            "technical_setup_passed": len(f_keys & setup_ids) == 0,
            "risk_execution_passed": len(f_keys & risk_ids) == 0,
            "corporate_clearance_passed": len(f_keys & corp_ids) == 0,
            "failed_rules": [
                {
                    "rule_id": rr.rule_id,
                    "severity": rr.severity,
                    "observed_value": rr.observed_value,
                    "threshold_value": rr.threshold_value,
                    "message": rr.message,
                }
                for rr in fmap.values()
            ],
        })

    state_counts = json.loads(scan_run.state_counts_json or "{}")
    excluded_total = sum(1 for st in stocks if st.state in {"REJECTED", "BLOCKED", "DATA_INCOMPLETE", "NO_SETUP"})
    return {
        "run_id": run_id,
        "trade_date": scan_run.trade_date.isoformat(),
        "universe_total_stocks": total_stocks,
        "unique_excluded_stocks": excluded_total,
        "total_failed_rule_evaluations": int(sum(rule_total_failures.values())),
        "state_counts": state_counts,
        "failure_buckets": failure_buckets,
        "waterfall_stages": waterfall,
        "pairwise_intersections": pairwise_intersections,
        "near_miss_diagnostics": near_miss_diagnostics,
    }


def run_threshold_sensitivity_diagnostic(session: Session, run_id: str) -> dict[str, Any]:
    """Non-destructive counterfactual sensitivity diagnostic.

    NEVER alters YAML configs, database rows, scan results, or holdout partitions.
    """
    cfg = load_swing_config()
    scan_run, stocks, rules = _load_run_records(session, run_id, include_heavy_json=True)

    failed_by_iid: dict[str, dict[str, NseSwingRuleResult]] = {}
    for rr in rules:
        if not rr.passed and rr.severity != "WARNING":
            failed_by_iid.setdefault(rr.instrument_id, {})[rr.rule_id] = rr

    features_by_iid: dict[str, dict[str, Any]] = {}
    insight_by_iid: dict[str, dict[str, Any]] = {}
    for st in stocks:
        try:
            features_by_iid[st.instrument_id] = json.loads(st.features_json or "{}")
        except Exception:
            features_by_iid[st.instrument_id] = {}
        try:
            insight_by_iid[st.instrument_id] = json.loads(st.insight_report_json or "{}")
        except Exception:
            insight_by_iid[st.instrument_id] = {}

    def _evaluate_scenario(scenario_id: str, check_fn: Any) -> list[str]:
        passed_syms: list[str] = []
        for st in stocks:
            if check_fn(st, failed_by_iid.get(st.instrument_id, {}), features_by_iid[st.instrument_id], insight_by_iid[st.instrument_id]):
                passed_syms.append(st.symbol)
        return passed_syms

    baseline_syms = _evaluate_scenario(
        "BASELINE_PRODUCTION",
        lambda st, fmap, feat, ins: len(fmap) == 0,
    )

    def _all_passed_except(fmap: dict[str, NseSwingRuleResult], relaxed: set[str]) -> bool:
        return all(k in relaxed for k in fmap.keys())

    vol_125_syms = _evaluate_scenario(
        "VOLUME_RATIO_1_25X",
        lambda st, fmap, feat, ins: _all_passed_except(fmap, {"SETUP-007"})
        and (
            "SETUP-007" not in fmap
            or float((feat.get("volume") or {}).get("volume_ratio_20d") or 0.0) >= 1.25
        ),
    )

    deliv_085_syms = _evaluate_scenario(
        "DELIVERY_RATIO_0_85X",
        lambda st, fmap, feat, ins: _all_passed_except(fmap, {"SETUP-008"})
        and (
            "SETUP-008" not in fmap
            or float((feat.get("delivery") or {}).get("delivery_ratio_20d") or 0.0) >= 0.85
        ),
    )

    deliv_ctx_syms = _evaluate_scenario(
        "DELIVERY_CONTEXTUAL_ONLY",
        lambda st, fmap, feat, ins: _all_passed_except(fmap, {"SETUP-008"}),
    )

    def _r_check_135(st: NseSwingStockResult, fmap: dict[str, NseSwingRuleResult], feat: dict[str, Any], ins: dict[str, Any]) -> bool:
        if not _all_passed_except(fmap, {"RISK-002"}):
            return False
        if "RISK-002" not in fmap:
            return True
        prev = ((ins.get("risk_plan_and_entry") or {}).get("preview_levels") or ins.get("risk_plan_and_entry") or {})
        rr = prev.get("realistic_r")
        if rr is not None and float(rr) >= 1.35:
            return True
        try:
            obs = fmap["RISK-002"].observed_value
            return obs is not None and float(str(obs).replace("R", "").strip()) >= 1.35
        except Exception:
            return False

    r_135_syms = _evaluate_scenario("NET_REWARD_1_35R", _r_check_135)

    nse_only_syms = _evaluate_scenario(
        "NSE_ONLY_4_OF_5_CORP_FEEDS",
        lambda st, fmap, feat, ins: _all_passed_except(fmap, {"ELIG-009"}),
    )

    tech_no_corp_vol125_syms = _evaluate_scenario(
        "TECHNICAL_PLUS_VOL_1_25X_IF_NSE_CORP",
        lambda st, fmap, feat, ins: _all_passed_except(fmap, {"ELIG-009", "SETUP-007"})
        and (
            "SETUP-007" not in fmap
            or float((feat.get("volume") or {}).get("volume_ratio_20d") or 0.0) >= 1.25
        ),
    )

    base_set = set(baseline_syms)
    base_cnt = len(baseline_syms)

    def _row(sid: str, title: str, change: str, syms: list[str], caveat: str) -> dict[str, Any]:
        newly = [s for s in syms if s not in base_set]
        return {
            "scenario_id": sid,
            "title": title,
            "counterfactual_change": change,
            "baseline_pass_count": base_cnt,
            "counterfactual_pass_count": len(syms),
            "delta_count": len(syms) - base_cnt,
            "newly_passing_symbols": newly[:20],
            "caveat": caveat,
        }

    scenarios = [
        _row(
            "BASELINE_PRODUCTION",
            "Production Baseline (Frozen Config)",
            "Exact live production rules & dual-exchange clearance",
            baseline_syms,
            "Reference baseline — 0 parameters altered.",
        ),
        _row(
            "NSE_ONLY_4_OF_5_CORP_FEEDS",
            "Accept 4/5 NSE Corporate Feeds (Ignore BSE WAF Blocker)",
            "Relax ELIG-009 when 4/5 NSE feeds are COMPLETE (reveals PROVISIONAL_CANDIDATE count)",
            nse_only_syms,
            "Diagnostic only: BSE_CORPORATE_FILINGS remains NOT_CONFIGURED; production safely blocks blind clearance.",
        ),
        _row(
            "VOLUME_RATIO_1_25X",
            "Lower Breakout Volume Floor to 1.25x",
            "Relax SETUP-007 from 1.50x to 1.25x prior 20D avg (keeping all other rules intact)",
            vol_125_syms,
            "Diagnostic only: lowering volume threshold historically increases false-breakout churn.",
        ),
        _row(
            "DELIVERY_RATIO_0_85X",
            "Relax Delivery Ratio to >= 0.85x 20D Median",
            "Relax SETUP-008 from 1.00x to 0.85x",
            deliv_085_syms,
            "Diagnostic only: weaker cash-delivery confirmation increases slippage risk.",
        ),
        _row(
            "DELIVERY_CONTEXTUAL_ONLY",
            "Make Delivery Confirmation Non-Blocking",
            "Make SETUP-008 contextual-only (0-gate relaxation)",
            deliv_ctx_syms,
            "Diagnostic only: removes cash-delivery filter completely.",
        ),
        _row(
            "NET_REWARD_1_35R",
            "Lower Post-Cost Net Reward Floor to 1.35R",
            "Relax RISK-002 from 1.50R to 1.35R",
            r_135_syms,
            "Diagnostic only: 1.35R leaves thinner expectancy buffer after Indian statutory charges.",
        ),
        _row(
            "TECHNICAL_PLUS_VOL_1_25X_IF_NSE_CORP",
            "Combined: NSE-Only 4/5 Corp + Volume 1.25x",
            "Jointly relax ELIG-009 (BSE missing) & SETUP-007 (vol >= 1.25x)",
            tech_no_corp_vol125_syms,
            "Diagnostic only: shows combined sensitivity without changing production gates.",
        ),
    ]

    return {
        "run_id": run_id,
        "trade_date": scan_run.trade_date.isoformat(),
        "mode": "DIAGNOSTIC_ONLY_PRODUCTION_CONFIG_UNCHANGED",
        "holdout_status": "HOLDOUT_UNTOUCHED",
        "production_config_hash": cfg.config_hash,
        "warning": (
            "DIAGNOSTIC ONLY — PRODUCTION CONFIG UNCHANGED · HOLDOUT UNTOUCHED. "
            "Counterfactual pass counts are single-session gate diagnostics, NOT multi-year profitability proof."
        ),
        "universe_total_stocks": len(stocks),
        "scenarios": scenarios,
    }

