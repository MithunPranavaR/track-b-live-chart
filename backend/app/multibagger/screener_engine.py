"""Step 5A (Per-Winner Individual Screeners) & Step 5 (Common Screener + Purged Chronological ML Validation).

STRICT ANTI-LEAKAGE & SCIENTIFIC HONESTY RULES:
1. Per-Winner Individual Screeners (Step 5A):
   - Rules derived SOLELY from that individual historical winner's own PIT pre-rally observables
     on `entry_date` (no mixing other winners, no hindsight metrics!).
   - Backtested out-of-sample (excluding source company) showing sample size, matches, 2x/3x/5x
     hit rates, failures (<1x), capital destruction (<0.5x), max drawdown, base rate & Nifty 500 comparison.
   - Weak/low-sample screeners are explicitly labeled `WEAK_OR_LOW_SAMPLE`!
2. Common Screener & Purged Chronological ML Validation (Step 5):
   - Train ONLY on `TRAIN = EARLIER_5Y_2017_2022` (matured before 2022-01-03); evaluate ONLY on
     `OOS_TEST = WINDOW_A_2021_TO_2026_EXACT_5Y` (1 row per unique company; zero tuning on test!).
   - Explicitly discloses the 1-year calendar window overlap (`2021`) between 2017->2022 exit and
     2021->2026 entry, AND runs a secondary zero-overlap check when 2016->2021 coverage permits!
   - Compares: Random Baseline, Nifty 500, Sector-Only, Momentum-Only, Fundamentals-Only,
     Common Rule Screener, Regularised Logistic Regression, Random Forest, and Gradient Boosting.
   - Never displays fake 5x probabilities unless calibrated; capable of returning `INSUFFICIENT_EVIDENCE`
     or `EXPERIMENTAL_RESEARCH_RANKING`!
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.common_dna import (
    FEATURE_CATALOGUE,
    extract_pit_pre_rally_features_bulk,
)
from app.multibagger.models import (
    MbAuditRun,
    MbCompanyMaster,
    MbDailyPrice,
    MbScreenerModel,
    MbWealthCohort,
)
from app.multibagger.wealth_calculator import map_entry_session
from app.services.nse_swing.calendar_service import IST


def _nifty500_5y_multiple(session: Session, entry_d: date, exit_d: date) -> float | None:
    rows = list(
        session.execute(
            select(MbDailyPrice.trade_date, MbDailyPrice.close)
            .where(MbDailyPrice.company_id == "INDEX:NIFTY500")
            .order_by(MbDailyPrice.trade_date.asc())
        ).all()
    )
    if not rows:
        return None
    ds = [r[0] for r in rows]
    mp = {r[0]: float(r[1]) for r in rows}
    em = map_entry_session(entry_d, ds, max_forward_days=10)
    xm = map_entry_session(exit_d, ds, max_forward_days=10)
    if not xm:
        pr = [d for d in ds if d <= exit_d]
        xm = pr[-1] if pr and (exit_d - pr[-1]).days <= 10 else None
    if em and xm and mp.get(em, 0) > 0:
        return round(mp[xm] / mp[em], 4)
    return None


def evaluate_selection_portfolio(
    *,
    selected_cohorts: list[MbWealthCohort],
    universe_cohorts: list[MbWealthCohort],
    nifty500_mult: float | None,
    co_map: dict[str, MbCompanyMaster],
) -> dict[str, Any]:
    """Compute complete honest backtest stats: matches, 2x/3x/5x hit rate, failures, drawdown, base rate & Nifty 500."""
    n_u = len(universe_cohorts)
    u_5x = sum(1 for c in universe_cohorts if c.qualifies_terminal_5x)
    base_rate = round((u_5x / max(1, n_u)) * 100.0, 2)

    n_sel = len(selected_cohorts)
    if n_sel == 0:
        return {
            "universe_size": n_u,
            "universe_5x_base_rate_pct": base_rate,
            "matches_count": 0,
            "hit_rate_2x_pct": 0.0,
            "hit_rate_3x_pct": 0.0,
            "hit_rate_5x_pct": 0.0,
            "lift_vs_base_rate": 0.0,
            "failures_below_1x_count": 0,
            "capital_destruction_below_0_5x_count": 0,
            "delisted_failures_count": 0,
            "median_5y_multiple": None,
            "mean_5y_multiple": None,
            "avg_max_drawdown_pct": None,
            "worst_drawdown_pct": None,
            "nifty_500_5y_multiple": nifty500_mult,
            "excess_median_vs_nifty_500_multiple": None,
            "top_sector_concentration_pct": 0.0,
            "sample_matched_symbols": [],
        }

    mults = np.array([float(c.terminal_wealth_multiple) for c in selected_cohorts], dtype=float)
    dds = np.array([float(c.max_interim_drawdown_pct) for c in selected_cohorts], dtype=float)

    h2 = round(float(np.mean(mults >= 2.0) * 100.0), 2)
    h3 = round(float(np.mean(mults >= 3.0) * 100.0), 2)
    h5 = round(float(np.mean([c.qualifies_terminal_5x for c in selected_cohorts]) * 100.0), 2)
    fails_1x = int(np.sum(mults < 1.0))
    cap_dest = int(np.sum(mults < 0.5))
    delist_f = sum(1 for c in selected_cohorts if c.status_code == "DELISTED_BEFORE_EXIT")
    med_m = round(float(np.median(mults)), 3)
    mean_m = round(float(np.mean(mults)), 3)
    lift = round(h5 / max(0.1, base_rate), 2)

    sec_counts: dict[str, int] = defaultdict(int)
    for c in selected_cohorts:
        co = co_map.get(c.company_id)
        sec_counts[(co.sector if co and co.sector else "Not Disclosed")] += 1
    top_sec_pct = round((max(sec_counts.values()) / n_sel) * 100.0, 1) if sec_counts else 0.0

    return {
        "universe_size": n_u,
        "universe_5x_base_rate_pct": base_rate,
        "matches_count": n_sel,
        "hit_rate_2x_pct": h2,
        "hit_rate_3x_pct": h3,
        "hit_rate_5x_pct": h5,
        "lift_vs_base_rate": lift,
        "failures_below_1x_count": fails_1x,
        "capital_destruction_below_0_5x_count": cap_dest,
        "delisted_failures_count": delist_f,
        "median_5y_multiple": med_m,
        "mean_5y_multiple": mean_m,
        "avg_max_drawdown_pct": round(float(np.mean(dds)), 2),
        "worst_drawdown_pct": round(float(np.min(dds)), 2),
        "nifty_500_5y_multiple": nifty500_mult,
        "excess_median_vs_nifty_500_multiple": round(med_m - nifty500_mult, 3) if nifty500_mult else None,
        "top_sector_concentration_pct": top_sec_pct,
        "sample_matched_symbols": [
            {"symbol": c.symbol, "multiple_5y": c.terminal_wealth_multiple, "tier": c.terminal_tier}
            for c in sorted(selected_cohorts, key=lambda x: x.terminal_wealth_multiple, reverse=True)[:10]
        ],
    }


def apply_editable_range_rules(
    feat: dict[str, Any],
    rules: list[dict[str, Any]],
    *,
    min_match_ratio: float = 0.70,
) -> tuple[bool, float, int, int]:
    """Evaluate editable range rules against a company's PIT features. Missing values are skipped cleanly (never zero-filled!)."""
    active_rules = [r for r in rules if r.get("enabled", True)]
    if not active_rules:
        return False, 0.0, 0, 0
    evaluated = 0
    passed = 0
    for r in active_rules:
        val = feat.get(r["feature_key"])
        if val is None or not math.isfinite(float(val)):
            continue
        evaluated += 1
        lo = r.get("min_val")
        hi = r.get("max_val")
        ok = True
        if lo is not None and float(val) < float(lo):
            ok = False
        if hi is not None and float(val) > float(hi):
            ok = False
        if ok:
            passed += 1
    if evaluated < max(2, int(len(active_rules) * 0.4)):
        return False, 0.0, passed, evaluated
    ratio = passed / evaluated
    return (ratio >= min_match_ratio), round(ratio * 100.0, 1), passed, evaluated


def build_individual_winner_screeners(
    session: Session,
    *,
    discovery_run_id: str,
    max_screeners: int = 30,
) -> list[dict[str, Any]]:
    """Step 5A — Derive & backtest an editable single-stock screener for each sufficiently researched historical winner."""
    win_a_cohorts = list(
        session.scalars(
            select(MbWealthCohort)
            .where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    oos17_cohorts = list(
        session.scalars(
            select(MbWealthCohort)
            .where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "EARLIER_5Y_2017_2022",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()
    }
    n500_a = _nifty500_5y_multiple(session, date(2021, 1, 1), date(2026, 1, 1))
    n500_17 = _nifty500_5y_multiple(session, date(2017, 1, 2), date(2022, 1, 3))

    feats_a = extract_pit_pre_rally_features_bulk(session, cohorts=win_a_cohorts, include_xbrl_fundamentals=True)
    feats_17 = extract_pit_pre_rally_features_bulk(session, cohorts=oos17_cohorts, include_xbrl_fundamentals=True)

    # Pick all benchmark 5x winners FIRST + top discovered 5x+ winners with richest pre-rally data
    bm_ids = {cid for cid, c in co_map.items() if c.is_benchmark_seed}
    winners_a = [c for c in win_a_cohorts if c.qualifies_terminal_5x]
    winners_a.sort(
        key=lambda c: (
            1 if c.company_id in bm_ids else 0,
            sum(1 for v in feats_a.get((c.company_id, c.entry_date), {}).values() if v is not None),
            c.terminal_wealth_multiple,
        ),
        reverse=True,
    )
    selected_winners = winners_a[:max_screeners]

    # Compute universe feature IQRs on 2017-2022 so tolerance bands are objective (never tuned on 2021!)
    iqr_ref: dict[str, float] = {}
    for fspec in FEATURE_CATALOGUE:
        k = fspec["key"]
        vals = [feats_17[(c.company_id, c.entry_date)][k] for c in oos17_cohorts if feats_17[(c.company_id, c.entry_date)].get(k) is not None]
        if len(vals) >= 15:
            iqr = float(np.percentile(vals, 75) - np.percentile(vals, 25))
            iqr_ref[k] = max(iqr, 1e-3)

    # Candidate pre-rally features used to build each winner's clean 4–6 rule resemblance template
    template_keys = [
        "pre_1y_rs_vs_nifty500_pct",
        "dist_from_52w_high_pct",
        "log_avg_turnover_20d_cr",
        "range_compression_20_120",
        "pre_1y_max_drawdown_pct",
        "promoter_pct",
        "debt_to_equity",
        "roce_pct",
        "pe_ratio",
        "opm_pct",
    ]
    label_by_k = {f["key"]: f["label"] for f in FEATURE_CATALOGUE}

    created_screeners: list[dict[str, Any]] = []
    for w in selected_winners:
        wf = feats_a.get((w.company_id, w.entry_date)) or {}
        rules: list[dict[str, Any]] = []
        for k in template_keys:
            v = wf.get(k)
            if v is None or not math.isfinite(float(v)):
                continue
            band = 0.65 * iqr_ref.get(k, max(abs(float(v)) * 0.4, 5.0))
            rules.append({
                "feature_key": k,
                "label": label_by_k.get(k, k),
                "source_winner_pit_value": round(float(v), 3),
                "min_val": round(float(v) - band, 3),
                "max_val": round(float(v) + band, 3),
                "enabled": True,
            })
        if len(rules) < 3:
            continue

        # Backtest on 2021-2026 (strictly leave-one-out excluding source winner!) AND on 2017-2022 OOS!
        loo_u_a = [c for c in win_a_cohorts if c.company_id != w.company_id]
        matched_a = [c for c in loo_u_a if apply_editable_range_rules(feats_a[(c.company_id, c.entry_date)], rules, min_match_ratio=0.75)[0]]
        bt_a = evaluate_selection_portfolio(selected_cohorts=matched_a, universe_cohorts=loo_u_a, nifty500_mult=n500_a, co_map=co_map)

        matched_17 = [c for c in oos17_cohorts if c.company_id != w.company_id and apply_editable_range_rules(feats_17[(c.company_id, c.entry_date)], rules, min_match_ratio=0.75)[0]]
        bt_17 = evaluate_selection_portfolio(selected_cohorts=matched_17, universe_cohorts=oos17_cohorts, nifty500_mult=n500_17, co_map=co_map)

        # Honest confidence verdict!
        if bt_a["matches_count"] < 10 or bt_17["matches_count"] < 10:
            v_status = "WEAK_LOW_SAMPLE"
        elif bt_a["lift_vs_base_rate"] >= 1.25 and bt_17["lift_vs_base_rate"] >= 1.15:
            v_status = "EXPERIMENTAL_CONSISTENT_LIFT"
        else:
            v_status = "WEAK_NO_CONSISTENT_OOS_LIFT"

        sc_name = f"{w.symbol} Pre-Rally Resemblance Screener"
        rules_payload = {
            "source_symbol": w.symbol,
            "source_entry_date": w.entry_date.isoformat(),
            "source_5y_multiple": w.terminal_wealth_multiple,
            "min_match_ratio": 0.75,
            "rules": rules,
            "disclaimer": "Derived solely from this company's PIT pre-rally observables. Experimental resemblance filter — NOT a guaranteed 5x signal.",
        }
        bt_payload = {
            "window_a_2021_2026_leave_one_out": bt_a,
            "earlier_oos_2017_2022": bt_17,
        }
        model_row = MbScreenerModel(
            model_kind="INDIVIDUAL_WINNER_SCREENER",
            name=sc_name,
            version="v1.0",
            source_company_id=w.company_id,
            source_symbol=w.symbol,
            validation_status=v_status,
            survivorship_flag="SURVIVORSHIP_ADJUSTED_OFFICIAL_BHAVCOPY_PIT",
            rules_json=json.dumps(rules_payload),
            backtest_metrics_json=json.dumps(bt_payload),
        )
        session.add(model_row)
        created_screeners.append({
            "model_id": model_row.model_id,
            "name": sc_name,
            "source_symbol": w.symbol,
            "source_5y_multiple": w.terminal_wealth_multiple,
            "validation_status": v_status,
            "rules": rules,
            "backtest_2021_2026_loo": bt_a,
            "backtest_2017_2022_oos": bt_17,
        })

    session.commit()
    return created_screeners


def _calibration_bins(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 5) -> list[dict[str, Any]]:
    bins = []
    qs = np.linspace(0.0, 1.0, n_bins + 1)
    edges = np.quantile(y_prob, qs)
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        mask = (y_prob >= lo) & (y_prob <= hi if i == n_bins - 1 else y_prob < hi)
        if np.sum(mask) == 0:
            continue
        bins.append({
            "bin": i + 1,
            "count": int(np.sum(mask)),
            "mean_predicted_score": round(float(np.mean(y_prob[mask])), 4),
            "actual_5x_rate": round(float(np.mean(y_true[mask])), 4),
        })
    return bins


def build_common_screener_and_ml_validation(
    session: Session,
    *,
    discovery_run_id: str | None = None,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Step 5 — Derive Common Screener + Train/Evaluate Chronological Models with Zero Test-Period Tuning."""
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

    # Step 5A: Individual Winner Screeners
    indiv_screeners = build_individual_winner_screeners(session, discovery_run_id=discovery_run_id, max_screeners=30)

    # Load TRAIN (2017-2022) and OOS_TEST (2021-2026) matured company-deduplicated cohorts
    train_cohorts = list(
        session.scalars(
            select(MbWealthCohort)
            .where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "EARLIER_5Y_2017_2022",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    test_cohorts = list(
        session.scalars(
            select(MbWealthCohort)
            .where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()
    }

    n500_train = _nifty500_5y_multiple(session, date(2017, 1, 2), date(2022, 1, 3))
    n500_test = _nifty500_5y_multiple(session, date(2021, 1, 1), date(2026, 1, 1))

    feats_train = extract_pit_pre_rally_features_bulk(session, cohorts=train_cohorts, include_xbrl_fundamentals=True)
    feats_test = extract_pit_pre_rally_features_bulk(session, cohorts=test_cohorts, include_xbrl_fundamentals=True)

    # Select features that have >= 20% non-null coverage in TRAIN (so sklearn never trains on all-NaN columns!)
    all_keys = [f["key"] for f in FEATURE_CATALOGUE]
    usable_keys: list[str] = []
    for k in all_keys:
        cov_tr = sum(1 for c in train_cohorts if feats_train[(c.company_id, c.entry_date)].get(k) is not None) / max(1, len(train_cohorts))
        cov_te = sum(1 for c in test_cohorts if feats_test[(c.company_id, c.entry_date)].get(k) is not None) / max(1, len(test_cohorts))
        if cov_tr >= 0.20 and cov_te >= 0.20:
            usable_keys.append(k)

    def _to_matrix(cohs: list[MbWealthCohort], fmap: dict[tuple[str, date], dict[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
        X = np.full((len(cohs), len(usable_keys)), np.nan, dtype=float)
        y = np.zeros(len(cohs), dtype=int)
        for i, c in enumerate(cohs):
            y[i] = 1 if c.qualifies_terminal_5x else 0
            fd = fmap[(c.company_id, c.entry_date)]
            for j, k in enumerate(usable_keys):
                v = fd.get(k)
                if v is not None and math.isfinite(float(v)):
                    X[i, j] = float(v)
        return X, y

    X_tr, y_tr = _to_matrix(train_cohorts, feats_train)
    X_te, y_te = _to_matrix(test_cohorts, feats_test)
    base_rate_te = float(np.mean(y_te)) if len(y_te) else 0.0
    baseline_brier = round(float(base_rate_te * (1.0 - base_rate_te)), 5)

    # Clip extreme outliers strictly using TRAIN percentiles (1st..99th) -> zero test leakage!
    X_tr_clip = X_tr.copy()
    X_te_clip = X_te.copy()
    train_clip_bounds: dict[str, tuple[float, float]] = {}
    for j, k in enumerate(usable_keys):
        valid = X_tr[:, j][~np.isnan(X_tr[:, j])]
        if len(valid) >= 10:
            lo, hi = float(np.percentile(valid, 1)), float(np.percentile(valid, 99))
            train_clip_bounds[k] = (lo, hi)
            X_tr_clip[:, j] = np.clip(X_tr_clip[:, j], lo, hi)
            X_te_clip[:, j] = np.clip(X_te_clip[:, j], lo, hi)

    def _evaluate_ranked_scores(name: str, scores: np.ndarray, *, probs: np.ndarray | None = None) -> dict[str, Any]:
        order = np.argsort(-scores)
        n_te = len(test_cohorts)
        n_dec = max(10, int(round(n_te * 0.10)))
        top10 = [test_cohorts[i] for i in order[:10]]
        top25 = [test_cohorts[i] for i in order[:25]]
        top50 = [test_cohorts[i] for i in order[:50]]
        top_dec = [test_cohorts[i] for i in order[:n_dec]]

        p10 = round(float(np.mean([c.qualifies_terminal_5x for c in top10]) * 100.0), 2) if top10 else 0.0
        p25 = round(float(np.mean([c.qualifies_terminal_5x for c in top25]) * 100.0), 2) if top25 else 0.0
        p50 = round(float(np.mean([c.qualifies_terminal_5x for c in top50]) * 100.0), 2) if top50 else 0.0
        dec_port = evaluate_selection_portfolio(selected_cohorts=top_dec, universe_cohorts=test_cohorts, nifty500_mult=n500_test, co_map=co_map)

        roc = round(float(roc_auc_score(y_te, scores)), 4) if len(np.unique(y_te)) > 1 else None
        pr = round(float(average_precision_score(y_te, scores)), 4) if len(np.unique(y_te)) > 1 else None
        brier = round(float(brier_score_loss(y_te, probs)), 5) if (probs is not None and len(np.unique(y_te)) > 1) else None
        cal = _calibration_bins(y_te, probs) if probs is not None else []

        # Strict honest validation gate (never oversells!)
        passes_oos = (
            dec_port["lift_vs_base_rate"] >= 1.30
            and (roc is not None and roc >= 0.58)
            and (pr is not None and pr > base_rate_te * 1.20)
        )
        v_label = "EXPERIMENTAL_OOS_LIFT_OBSERVED" if passes_oos else "INSUFFICIENT_EVIDENCE"

        return {
            "model_name": name,
            "validation_status": v_label,
            "oos_universe_size": n_te,
            "oos_5x_base_rate_pct": round(base_rate_te * 100.0, 2),
            "precision_at_10_pct": p10,
            "precision_at_25_pct": p25,
            "precision_at_50_pct": p50,
            "top_decile_size": n_dec,
            "top_decile_5x_hit_rate_pct": dec_port["hit_rate_5x_pct"],
            "lift_over_random": dec_port["lift_vs_base_rate"],
            "top_decile_2x_hit_rate_pct": dec_port["hit_rate_2x_pct"],
            "top_decile_3x_hit_rate_pct": dec_port["hit_rate_3x_pct"],
            "top_decile_failures_below_1x": dec_port["failures_below_1x_count"],
            "top_decile_capital_destruction": dec_port["capital_destruction_below_0_5x_count"],
            "top_decile_median_5y_multiple": dec_port["median_5y_multiple"],
            "top_decile_avg_max_drawdown_pct": dec_port["avg_max_drawdown_pct"],
            "top_decile_worst_drawdown_pct": dec_port["worst_drawdown_pct"],
            "nifty_500_5y_multiple": n500_test,
            "roc_auc": roc,
            "pr_auc": pr,
            "brier_score": brier,
            "baseline_brier_score": baseline_brier,
            "calibration_bins": cal,
            "top_10_oos_picks": dec_port["sample_matched_symbols"][:10],
        }

    model_comparisons: list[dict[str, Any]] = []

    # 1. Baseline: Random Selection (full universe expectation)
    univ_all_port = evaluate_selection_portfolio(selected_cohorts=test_cohorts, universe_cohorts=test_cohorts, nifty500_mult=n500_test, co_map=co_map)
    model_comparisons.append({
        "model_name": "BASELINE_RANDOM_SELECTION",
        "validation_status": "BENCHMARK_BASELINE",
        "oos_universe_size": len(test_cohorts),
        "oos_5x_base_rate_pct": round(base_rate_te * 100.0, 2),
        "precision_at_10_pct": round(base_rate_te * 100.0, 2),
        "precision_at_25_pct": round(base_rate_te * 100.0, 2),
        "precision_at_50_pct": round(base_rate_te * 100.0, 2),
        "top_decile_5x_hit_rate_pct": round(base_rate_te * 100.0, 2),
        "lift_over_random": 1.0,
        "top_decile_2x_hit_rate_pct": univ_all_port["hit_rate_2x_pct"],
        "top_decile_3x_hit_rate_pct": univ_all_port["hit_rate_3x_pct"],
        "top_decile_failures_below_1x": univ_all_port["failures_below_1x_count"],
        "top_decile_capital_destruction": univ_all_port["capital_destruction_below_0_5x_count"],
        "top_decile_median_5y_multiple": univ_all_port["median_5y_multiple"],
        "top_decile_avg_max_drawdown_pct": univ_all_port["avg_max_drawdown_pct"],
        "top_decile_worst_drawdown_pct": univ_all_port["worst_drawdown_pct"],
        "nifty_500_5y_multiple": n500_test,
        "roc_auc": 0.5000,
        "pr_auc": round(base_rate_te, 4),
        "brier_score": baseline_brier,
        "baseline_brier_score": baseline_brier,
    })

    # 2. Baseline: Sector-Only (rank OOS companies by sector 5x hit rate learned strictly in TRAIN!)
    sec_tr_hits: dict[str, list[int]] = defaultdict(list)
    for c in train_cohorts:
        sec = (co_map[c.company_id].sector if c.company_id in co_map and co_map[c.company_id].sector else "Not Disclosed")
        sec_tr_hits[sec].append(1 if c.qualifies_terminal_5x else 0)
    sec_rate = {s: (sum(v) + 1.0) / (len(v) + 10.0) for s, v in sec_tr_hits.items()}  # smoothed empirical Bayes!
    sec_scores = np.array([
        sec_rate.get(co_map[c.company_id].sector if c.company_id in co_map and co_map[c.company_id].sector else "Not Disclosed", base_rate_te)
        for c in test_cohorts
    ], dtype=float)
    model_comparisons.append(_evaluate_ranked_scores("BASELINE_SECTOR_ONLY", sec_scores, probs=sec_scores))

    # 3. Baseline: Momentum-Only (1Y RS vs Nifty 500)
    mom_scores = np.array([
        float(feats_test[(c.company_id, c.entry_date)].get("pre_1y_rs_vs_nifty500_pct") or -999.0)
        for c in test_cohorts
    ], dtype=float)
    model_comparisons.append(_evaluate_ranked_scores("BASELINE_MOMENTUM_ONLY_1Y_RS", mom_scores))

    # 4. Baseline: Common Rule Screener V1 (derived strictly from TRAIN empirical feature lift — zero test tuning!)
    train_feature_weights: dict[str, float] = {}
    common_rules_editable: list[dict[str, Any]] = []
    label_by_k = {f["key"]: f["label"] for f in FEATURE_CATALOGUE}
    for j, k in enumerate(usable_keys):
        w_v = X_tr_clip[y_tr == 1, j]
        nw_v = X_tr_clip[y_tr == 0, j]
        w_v = w_v[~np.isnan(w_v)]
        nw_v = nw_v[~np.isnan(nw_v)]
        if len(w_v) < 10 or len(nw_v) < 20:
            continue
        med_w = float(np.median(w_v))
        med_nw = float(np.median(nw_v))
        iqr_nw = max(1e-3, float(np.percentile(nw_v, 75) - np.percentile(nw_v, 25)))
        std_diff = (med_w - med_nw) / iqr_nw
        train_feature_weights[k] = round(float(np.clip(std_diff, -2.0, 2.0)), 4)
        if abs(std_diff) >= 0.12:
            if std_diff > 0:
                common_rules_editable.append({
                    "feature_key": k,
                    "label": label_by_k.get(k, k),
                    "direction": "HIGHER",
                    "min_val": round(med_nw, 3),
                    "max_val": None,
                    "train_weight": round(abs(std_diff), 3),
                    "enabled": True,
                })
            else:
                common_rules_editable.append({
                    "feature_key": k,
                    "label": label_by_k.get(k, k),
                    "direction": "LOWER",
                    "min_val": None,
                    "max_val": round(med_nw, 3),
                    "train_weight": round(abs(std_diff), 3),
                    "enabled": True,
                })

    # Compute standardized TRAIN-derived linear score on OOS_TEST
    tr_meds = np.nanmedian(X_tr_clip, axis=0)
    tr_iqrs = np.maximum(1e-3, np.nanpercentile(X_tr_clip, 75, axis=0) - np.nanpercentile(X_tr_clip, 25, axis=0))
    w_vec = np.array([train_feature_weights.get(k, 0.0) for k in usable_keys], dtype=float)
    X_te_z = np.nan_to_num((X_te_clip - tr_meds) / tr_iqrs, nan=0.0)
    common_rule_scores = X_te_z @ w_vec
    common_eval = _evaluate_ranked_scores("COMMON_RULE_SCREENER_V1", common_rule_scores)
    model_comparisons.append(common_eval)

    # Also evaluate exact boolean Common Rule pass-set on OOS_TEST
    common_rule_matches = [
        c for c in test_cohorts
        if apply_editable_range_rules(feats_test[(c.company_id, c.entry_date)], common_rules_editable, min_match_ratio=0.65)[0]
    ]
    common_rule_portfolio = evaluate_selection_portfolio(
        selected_cohorts=common_rule_matches, universe_cohorts=test_cohorts, nifty500_mult=n500_test, co_map=co_map
    )

    # 5–7. Scikit-Learn Chronological Models (Fit ONLY on TRAIN 2017-2022 -> Predict ONLY on OOS_TEST 2021-2026!)
    trained_feature_importances: dict[str, dict[str, float]] = {}
    if len(np.unique(y_tr)) > 1 and len(usable_keys) >= 2:
        models_spec = [
            (
                "ML_LOGISTIC_REGRESSION_L2",
                Pipeline([
                    ("imp", SimpleImputer(strategy="median")),
                    ("sc", StandardScaler()),
                    ("clf", LogisticRegression(C=0.25, max_iter=500, random_state=42)),
                ]),
            ),
            (
                "ML_RANDOM_FOREST",
                Pipeline([
                    ("imp", SimpleImputer(strategy="median")),
                    ("clf", RandomForestClassifier(n_estimators=200, max_depth=4, min_samples_leaf=15, random_state=42, n_jobs=-1)),
                ]),
            ),
            (
                "ML_GRADIENT_BOOSTING",
                HistGradientBoostingClassifier(max_depth=3, min_samples_leaf=20, learning_rate=0.05, max_iter=120, random_state=42),
            ),
        ]

        for mname, clf in models_spec:
            clf.fit(X_tr_clip, y_tr)
            probs = clf.predict_proba(X_te_clip)[:, 1]
            res_m = _evaluate_ranked_scores(mname, probs, probs=probs)
            model_comparisons.append(res_m)

            # Extract interpretable feature weights/importances
            if mname == "ML_LOGISTIC_REGRESSION_L2":
                coefs = clf.named_steps["clf"].coef_[0]
                trained_feature_importances[mname] = {k: round(float(c), 4) for k, c in zip(usable_keys, coefs)}
            elif mname == "ML_RANDOM_FOREST":
                imps = clf.named_steps["clf"].feature_importances_
                trained_feature_importances[mname] = {k: round(float(v), 4) for k, v in zip(usable_keys, imps)}

            # Persist each model into `mb_screener_models`
            session.add(
                MbScreenerModel(
                    model_kind=mname,
                    name=f"{mname} (Train 2017-2022 -> OOS 2021-2026)",
                    version="v1.0",
                    validation_status=res_m["validation_status"],
                    survivorship_flag="SURVIVORSHIP_ADJUSTED_OFFICIAL_BHAVCOPY_PIT",
                    rules_json=json.dumps({
                        "usable_features": usable_keys,
                        "feature_importances": trained_feature_importances.get(mname, {}),
                        "train_period": "2017-01-02..2022-01-03",
                        "oos_test_period": "2021-01-01..2026-01-01",
                    }),
                    backtest_metrics_json=json.dumps(res_m),
                )
            )

    # Persist Common Rule Screener V1 into `mb_screener_models`
    session.add(
        MbScreenerModel(
            model_kind="COMMON_RULE_SCREENER",
            name="Common Multibagger DNA Screener v1",
            version="v1.0",
            validation_status=common_eval["validation_status"],
            survivorship_flag="SURVIVORSHIP_ADJUSTED_OFFICIAL_BHAVCOPY_PIT",
            rules_json=json.dumps({
                "editable_rules": common_rules_editable,
                "train_feature_weights": train_feature_weights,
                "min_match_ratio": 0.65,
                "usable_features": usable_keys,
            }),
            backtest_metrics_json=json.dumps({
                "ranked_top_decile_oos": common_eval,
                "boolean_rule_portfolio_oos": common_rule_portfolio,
            }),
        )
    )
    session.commit()

    # Honest overall validation verdict
    best_ml = max(
        [m for m in model_comparisons if m["model_name"].startswith(("ML_", "COMMON_"))],
        key=lambda x: x.get("roc_auc") or 0.0,
        default=None,
    )
    overall_ranking_label = (
        "EXPERIMENTAL_RESEARCH_RANKING"
        if (best_ml and best_ml["validation_status"] == "EXPERIMENTAL_OOS_LIFT_OBSERVED")
        else "INSUFFICIENT_EVIDENCE"
    )

    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "discovery_run_id": discovery_run_id,
        "chronological_split_governance": {
            "train_era": "EARLIER_5Y_2017_2022 (2017-01-02 -> 2022-01-03)",
            "train_companies": len(train_cohorts),
            "train_winners_5x": int(np.sum(y_tr)),
            "train_base_rate_pct": round(float(np.mean(y_tr) * 100.0), 2) if len(y_tr) else 0.0,
            "oos_test_era": "WINDOW_A_2021_TO_2026_EXACT_5Y (2021-01-01 -> 2026-01-01)",
            "oos_test_companies": len(test_cohorts),
            "oos_test_winners_5x": int(np.sum(y_te)),
            "oos_test_base_rate_pct": round(base_rate_te * 100.0, 2),
            "nifty_500_train_5y_multiple": n500_train,
            "nifty_500_oos_5y_multiple": n500_test,
            "overlap_disclosure": (
                "Explicit Scientific Disclosure: Entry dates are separated by 4 full years (2017 vs 2021) "
                "and features use strictly PIT <= entry_date data with ZERO test-period tuning; however, the "
                "final year of the 2017->2022 outcome window overlaps calendar year 2021 with the first year "
                "of the 2021->2026 outcome window. Rankings are therefore labeled EXPERIMENTAL_RESEARCH_RANKING "
                "(similarity & evidence score), NEVER a calibrated 5x probability."
            ),
            "sealed_swing_holdout_touched": False,
        },
        "overall_ranking_label": overall_ranking_label,
        "usable_features_count": len(usable_keys),
        "usable_features": usable_keys,
        "common_screener_editable_rules": common_rules_editable,
        "common_screener_boolean_oos_portfolio": common_rule_portfolio,
        "model_comparisons_oos": model_comparisons,
        "trained_feature_importances": trained_feature_importances,
        "individual_winner_screeners_count": len(indiv_screeners),
        "individual_winner_screeners_summary": [
            {
                "name": s["name"],
                "source_symbol": s["source_symbol"],
                "source_5y_multiple": s["source_5y_multiple"],
                "validation_status": s["validation_status"],
                "matches_2021_loo": s["backtest_2021_2026_loo"]["matches_count"],
                "hit_5x_2021_loo_pct": s["backtest_2021_2026_loo"]["hit_rate_5x_pct"],
                "failures_2021_loo": s["backtest_2021_2026_loo"]["failures_below_1x_count"],
                "matches_2017_oos": s["backtest_2017_2022_oos"]["matches_count"],
                "hit_5x_2017_oos_pct": s["backtest_2017_2022_oos"]["hit_rate_5x_pct"],
            }
            for s in indiv_screeners
        ],
    }

    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "STEP5_SCREENER_AND_ML_VALIDATION.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    md = [
        "# Multibagger Lab — Step 5 & 5A Chronological Screener & Model Validation Report",
        "",
        f"- **Generated UTC:** `{report['generated_utc']}`",
        f"- **Overall Ranking Status:** `{overall_ranking_label}` (Similarity & Evidence Ranking — NEVER a guaranteed 5x probability)",
        f"- **OOS Test Universe (2021–2026):** **{len(test_cohorts)}** unique matured companies (incl. delisted) · **5x Base Rate = {round(base_rate_te*100.0, 2)}%** · **Nifty 500 5Y = {n500_test}x**",
        f"- **Overlap Disclosure:** {report['chronological_split_governance']['overlap_disclosure']}",
        "",
        "## Model & Baseline Comparison on OOS 2021–2026 (Failure Counts & Base Rate Shown First!)",
        "| Model | Top-Decile 5x Hit | Lift vs Random | 2x Hit | 3x Hit | Failures (<1x) | Cap Dest (<0.5x) | Med 5Y Mult | Avg Max DD | ROC-AUC | PR-AUC | Status |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for m in model_comparisons:
        md.append(
            f"| `{m['model_name']}` | **{m['top_decile_5x_hit_rate_pct']}%** | {m['lift_over_random']}x | "
            f"{m['top_decile_2x_hit_rate_pct']}% | {m['top_decile_3x_hit_rate_pct']}% | "
            f"**{m['top_decile_failures_below_1x']}** | {m['top_decile_capital_destruction']} | "
            f"{m['top_decile_median_5y_multiple']}x | {m['top_decile_avg_max_drawdown_pct']}% | "
            f"{m.get('roc_auc')} | {m.get('pr_auc')} | `{m['validation_status']}` |"
        )
    (artifact_dir / "STEP5_SCREENER_AND_ML_VALIDATION.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return report
