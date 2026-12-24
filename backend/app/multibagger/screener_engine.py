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
    ensure_earlier_2018_2023_cohorts,
    ensure_purged_zero_overlap_cohorts,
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
            "failures_below_1x_pct": 0.0,
            "capital_destruction_below_0_5x_count": 0,
            "capital_destruction_below_0_5x_pct": 0.0,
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
        "failures_below_1x_pct": round((fails_1x / n_sel) * 100.0, 2),
        "capital_destruction_below_0_5x_count": cap_dest,
        "capital_destruction_below_0_5x_pct": round((cap_dest / n_sel) * 100.0, 2),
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
    min_req = 1 if len(active_rules) == 1 else max(2, int(len(active_rules) * 0.4))
    if evaluated < min_req:
        return False, 0.0, passed, evaluated
    ratio = passed / evaluated
    return (ratio >= min_match_ratio), round(ratio * 100.0, 1), passed, evaluated


def build_individual_winner_screeners(
    session: Session,
    *,
    discovery_run_id: str,
    max_screeners: int = 400,
    feats_purged_train: dict[tuple[str, date], dict[str, Any]] | None = None,
    feats_purged_test: dict[tuple[str, date], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Step 5A — Derive & backtest an editable single-stock screener for ALL discovered Window A 5x+ historical winners."""
    train16_cohorts, test21_cohorts = ensure_purged_zero_overlap_cohorts(session, discovery_run_id)
    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()
    }
    n500_21 = _nifty500_5y_multiple(session, date(2021, 1, 4), date(2026, 1, 5))
    n500_16 = _nifty500_5y_multiple(session, date(2016, 1, 1), date(2021, 1, 1))

    feats_a = feats_purged_test if feats_purged_test is not None else extract_pit_pre_rally_features_bulk(session, cohorts=test21_cohorts, include_xbrl_fundamentals=True)
    feats_16 = feats_purged_train if feats_purged_train is not None else extract_pit_pre_rally_features_bulk(session, cohorts=train16_cohorts, include_xbrl_fundamentals=True)

    # Pick ALL benchmark 5x winners FIRST + ALL discovered 5x+ winners (up to max_screeners=400 -> covers all ~296!)
    bm_ids = {cid for cid, c in co_map.items() if c.is_benchmark_seed}
    winners_a = [c for c in test21_cohorts if c.qualifies_terminal_5x]
    winners_a.sort(
        key=lambda c: (
            1 if c.company_id in bm_ids else 0,
            sum(1 for v in feats_a.get((c.company_id, c.entry_date), {}).values() if v is not None),
            c.terminal_wealth_multiple,
        ),
        reverse=True,
    )
    selected_winners = winners_a[:max_screeners]

    # Compute universe feature IQRs strictly on PURGED ZERO-OVERLAP 2016-2021 so tolerance bands have ZERO test leakage!
    iqr_ref: dict[str, float] = {}
    for fspec in FEATURE_CATALOGUE:
        k = fspec["key"]
        vals = [feats_16[(c.company_id, c.entry_date)][k] for c in train16_cohorts if feats_16[(c.company_id, c.entry_date)].get(k) is not None]
        if len(vals) >= 15:
            iqr = float(np.percentile(vals, 75) - np.percentile(vals, 25))
            iqr_ref[k] = max(iqr, 1e-3)

    # Candidate pre-rally features (explicitly EXCLUDES `entry_price_log`!)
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

        # Backtest strictly leave-one-out on 2021-2026 AND on zero-overlap purged 2016-2021!
        loo_u_a = [c for c in test21_cohorts if c.company_id != w.company_id]
        matched_a = [c for c in loo_u_a if apply_editable_range_rules(feats_a[(c.company_id, c.entry_date)], rules, min_match_ratio=0.75)[0]]
        bt_a = evaluate_selection_portfolio(selected_cohorts=matched_a, universe_cohorts=loo_u_a, nifty500_mult=n500_21, co_map=co_map)

        matched_16 = [c for c in train16_cohorts if c.company_id != w.company_id and apply_editable_range_rules(feats_16[(c.company_id, c.entry_date)], rules, min_match_ratio=0.75)[0]]
        bt_16 = evaluate_selection_portfolio(selected_cohorts=matched_16, universe_cohorts=train16_cohorts, nifty500_mult=n500_16, co_map=co_map)

        # Honest confidence verdict!
        if bt_a["matches_count"] < 10 or bt_16["matches_count"] < 10:
            v_status = "WEAK_LOW_SAMPLE"
        elif bt_a["lift_vs_base_rate"] >= 1.25 and bt_16["lift_vs_base_rate"] >= 1.15:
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
            "disclaimer": "Derived solely from this company's PIT pre-rally observables (excludes nominal share price). Experimental resemblance filter — NOT a guaranteed 5x signal.",
        }
        bt_payload = {
            "window_a_2021_2026_leave_one_out": bt_a,
            "earlier_oos_2016_2021_purged": bt_16,
            "earlier_oos_2017_2022": bt_16,  # backward-compat UI key
        }
        model_row = MbScreenerModel(
            model_kind="INDIVIDUAL_WINNER_SCREENER",
            name=sc_name,
            version="v2.0_purged",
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
            "backtest_2016_2021_purged": bt_16,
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


def _evaluate_within_sector_model_lift(
    *,
    test_cohorts: list[MbWealthCohort],
    scores_by_model: dict[str, np.ndarray],
    co_map: dict[str, MbCompanyMaster],
    min_sector_companies: int = 25,
    min_sector_winners: int = 5,
) -> dict[str, Any]:
    """Audit Issue #3: Test whether Common Screener & ML models add incremental lift WITHIN each major sector."""
    sec_indices: dict[str, list[int]] = defaultdict(list)
    for i, c in enumerate(test_cohorts):
        sec = (co_map[c.company_id].sector if c.company_id in co_map and co_map[c.company_id].sector else "Not Disclosed")
        sec_indices[sec].append(i)

    major_sectors = [
        (sec, idxs)
        for sec, idxs in sorted(sec_indices.items(), key=lambda x: len(x[1]), reverse=True)
        if len(idxs) >= min_sector_companies and sum(1 for i in idxs if test_cohorts[i].qualifies_terminal_5x) >= min_sector_winners
    ]

    model_summaries: list[dict[str, Any]] = []
    sector_detail: list[dict[str, Any]] = []

    for mname, scores in scores_by_model.items():
        pooled_sel_hits = 0
        pooled_sel_n = 0
        pooled_base_hits = 0
        pooled_base_n = 0
        sec_lifts: list[float] = []
        sectors_beaten = 0

        for sec, idxs in major_sectors:
            n_s = len(idxs)
            k_top = max(5, int(round(n_s * 0.25)))
            ranked = sorted(idxs, key=lambda i: float(scores[i]), reverse=True)
            top_idxs = ranked[:k_top]
            top_hits = sum(1 for i in top_idxs if test_cohorts[i].qualifies_terminal_5x)
            sec_hits = sum(1 for i in idxs if test_cohorts[i].qualifies_terminal_5x)
            top_rate = (top_hits / k_top) * 100.0
            base_rate = (sec_hits / n_s) * 100.0
            lift = round(top_rate / max(0.1, base_rate), 3)
            sec_lifts.append(lift)
            if lift > 1.05:
                sectors_beaten += 1
            pooled_sel_hits += top_hits
            pooled_sel_n += k_top
            pooled_base_hits += sec_hits
            pooled_base_n += n_s

            if mname in ("COMMON_RULE_SCREENER_V1", "ML_LOGISTIC_REGRESSION_L2", "ML_GRADIENT_BOOSTING"):
                sector_detail.append({
                    "model_name": mname,
                    "sector": sec,
                    "sector_companies": n_s,
                    "sector_base_rate_5x_pct": round(base_rate, 2),
                    "within_sector_top25_n": k_top,
                    "within_sector_top25_5x_hit_pct": round(top_rate, 2),
                    "within_sector_lift": lift,
                })

        pooled_top_rate = round((pooled_sel_hits / max(1, pooled_sel_n)) * 100.0, 2)
        pooled_base_rate = round((pooled_base_hits / max(1, pooled_base_n)) * 100.0, 2)
        pooled_lift = round(pooled_top_rate / max(0.1, pooled_base_rate), 3)
        model_summaries.append({
            "model_name": mname,
            "sectors_tested": len(major_sectors),
            "sectors_beaten_gt_1_05x": sectors_beaten,
            "pooled_within_sector_top25_n": pooled_sel_n,
            "pooled_within_sector_top25_5x_hit_pct": pooled_top_rate,
            "pooled_sector_base_rate_5x_pct": pooled_base_rate,
            "pooled_within_sector_lift": pooled_lift,
            "median_sector_lift": round(float(np.median(sec_lifts)), 3) if sec_lifts else None,
            "adds_incremental_lift_within_sectors": bool(pooled_lift >= 1.15 and sectors_beaten >= max(1, len(major_sectors) // 2)),
        })

    return {
        "sector_metadata_pit_status": "STATIC_CURRENT_NSE_METADATA_NOT_HISTORICAL_PIT",
        "major_sectors_tested": [s for s, _ in major_sectors],
        "model_within_sector_summary": model_summaries,
        "sector_breakdown": sector_detail,
    }


def _run_split_validation_suite(
    *,
    session: Session,
    split_label: str,
    train_cohorts: list[MbWealthCohort],
    test_cohorts: list[MbWealthCohort],
    feats_train: dict[tuple[str, date], dict[str, Any]],
    feats_test: dict[tuple[str, date], dict[str, Any]],
    co_map: dict[str, MbCompanyMaster],
    n500_train: float | None,
    n500_test: float | None,
    persist_models: bool,
    model_version: str,
) -> dict[str, Any]:
    """Run all baselines + Common Screener + ML models on one chronological (TRAIN -> OOS_TEST) split with equal-N failure reporting."""
    # Exclude `entry_price_log` (nominal share price) from ALL ML & Common Screener models!
    excluded_keys = {f["key"] for f in FEATURE_CATALOGUE if f.get("excluded_from_ml_by_default")}
    all_keys = [f["key"] for f in FEATURE_CATALOGUE if f["key"] not in excluded_keys]

    usable_keys: list[str] = []
    feature_coverage_audit: dict[str, dict[str, float]] = {}
    for k in all_keys:
        cov_tr = sum(1 for c in train_cohorts if feats_train[(c.company_id, c.entry_date)].get(k) is not None) / max(1, len(train_cohorts))
        cov_te = sum(1 for c in test_cohorts if feats_test[(c.company_id, c.entry_date)].get(k) is not None) / max(1, len(test_cohorts))
        feature_coverage_audit[k] = {"train_cov_pct": round(cov_tr * 100.0, 1), "test_cov_pct": round(cov_te * 100.0, 1)}
        if cov_tr >= 0.20 and cov_te >= 0.20:
            usable_keys.append(k)

    def _to_matrix(cohs: list[MbWealthCohort], fmap: dict[tuple[str, date], dict[str, Any]], keys: list[str]) -> tuple[np.ndarray, np.ndarray]:
        X = np.full((len(cohs), len(keys)), np.nan, dtype=float)
        y = np.zeros(len(cohs), dtype=int)
        for i, c in enumerate(cohs):
            y[i] = 1 if c.qualifies_terminal_5x else 0
            fd = fmap[(c.company_id, c.entry_date)]
            for j, k in enumerate(keys):
                v = fd.get(k)
                if v is not None and math.isfinite(float(v)):
                    X[i, j] = float(v)
        return X, y

    X_tr, y_tr = _to_matrix(train_cohorts, feats_train, usable_keys)
    X_te, y_te = _to_matrix(test_cohorts, feats_test, usable_keys)
    base_rate_te = float(np.mean(y_te)) if len(y_te) else 0.0
    baseline_brier = round(float(base_rate_te * (1.0 - base_rate_te)), 5)
    n_te = len(test_cohorts)
    n_dec = max(10, int(round(n_te * 0.10)))

    # Clip extreme outliers strictly using TRAIN percentiles (1st..99th) -> zero test leakage!
    X_tr_clip = X_tr.copy()
    X_te_clip = X_te.copy()
    for j, k in enumerate(usable_keys):
        valid = X_tr[:, j][~np.isnan(X_tr[:, j])]
        if len(valid) >= 10:
            lo, hi = float(np.percentile(valid, 1)), float(np.percentile(valid, 99))
            X_tr_clip[:, j] = np.clip(X_tr_clip[:, j], lo, hi)
            X_te_clip[:, j] = np.clip(X_te_clip[:, j], lo, hi)

    def _evaluate_ranked_scores(
        name: str,
        scores: np.ndarray,
        *,
        probs: np.ndarray | None = None,
        eval_indices: list[int] | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        idxs = eval_indices if eval_indices is not None else list(range(len(test_cohorts)))
        sub_cohs = [test_cohorts[i] for i in idxs]
        sub_scores = scores[idxs]
        sub_y = y_te[idxs]
        sub_probs = probs[idxs] if probs is not None else None
        n_sub = len(sub_cohs)
        if n_sub < 20:
            return {
                "model_name": name,
                "validation_status": "INSUFFICIENT_COVERAGE",
                "oos_universe_size": n_sub,
                "oos_5x_base_rate_pct": round(float(np.mean(sub_y) * 100.0), 2) if n_sub else 0.0,
                "top_decile_size": 0,
                "top_decile_5x_hit_rate_pct": None,
                "lift_over_random": None,
                "top_decile_failures_below_1x": None,
                "top_decile_failures_below_1x_pct": None,
                "top_decile_capital_destruction": None,
                "top_decile_capital_destruction_pct": None,
                "note": note or "Insufficient PIT non-null coverage in OOS test universe.",
            }

        sub_base = float(np.mean(sub_y))
        n_d = max(10, int(round(n_sub * 0.10)))
        order = np.argsort(-sub_scores)
        top10 = [sub_cohs[i] for i in order[: min(10, n_sub)]]
        top25 = [sub_cohs[i] for i in order[: min(25, n_sub)]]
        top50 = [sub_cohs[i] for i in order[: min(50, n_sub)]]
        top_dec = [sub_cohs[i] for i in order[:n_d]]

        p10 = round(float(np.mean([c.qualifies_terminal_5x for c in top10]) * 100.0), 2) if top10 else 0.0
        p25 = round(float(np.mean([c.qualifies_terminal_5x for c in top25]) * 100.0), 2) if top25 else 0.0
        p50 = round(float(np.mean([c.qualifies_terminal_5x for c in top50]) * 100.0), 2) if top50 else 0.0
        dec_port = evaluate_selection_portfolio(selected_cohorts=top_dec, universe_cohorts=sub_cohs, nifty500_mult=n500_test, co_map=co_map)

        roc = round(float(roc_auc_score(sub_y, sub_scores)), 4) if len(np.unique(sub_y)) > 1 else None
        pr = round(float(average_precision_score(sub_y, sub_scores)), 4) if len(np.unique(sub_y)) > 1 else None
        brier = round(float(brier_score_loss(sub_y, sub_probs)), 5) if (sub_probs is not None and len(np.unique(sub_y)) > 1) else None
        cal = _calibration_bins(sub_y, sub_probs) if sub_probs is not None else []

        passes_oos = (
            dec_port["lift_vs_base_rate"] >= 1.30
            and (roc is not None and roc >= 0.58)
            and (pr is not None and pr > sub_base * 1.20)
        )
        v_label = "EXPERIMENTAL_OOS_LIFT_OBSERVED" if passes_oos else "INSUFFICIENT_EVIDENCE"

        return {
            "model_name": name,
            "validation_status": v_label,
            "oos_universe_size": n_sub,
            "oos_5x_base_rate_pct": round(sub_base * 100.0, 2),
            "precision_at_10_pct": p10,
            "precision_at_25_pct": p25,
            "precision_at_50_pct": p50,
            "top_decile_size": n_d,
            "top_decile_5x_hit_rate_pct": dec_port["hit_rate_5x_pct"],
            "lift_over_random": dec_port["lift_vs_base_rate"],
            "top_decile_2x_hit_rate_pct": dec_port["hit_rate_2x_pct"],
            "top_decile_3x_hit_rate_pct": dec_port["hit_rate_3x_pct"],
            "top_decile_failures_below_1x": dec_port["failures_below_1x_count"],
            "top_decile_failures_below_1x_pct": dec_port["failures_below_1x_pct"],
            "top_decile_capital_destruction": dec_port["capital_destruction_below_0_5x_count"],
            "top_decile_capital_destruction_pct": dec_port["capital_destruction_below_0_5x_pct"],
            "top_decile_median_5y_multiple": dec_port["median_5y_multiple"],
            "top_decile_avg_max_drawdown_pct": dec_port["avg_max_drawdown_pct"],
            "top_decile_worst_drawdown_pct": dec_port["worst_drawdown_pct"],
            "nifty_500_5y_multiple": n500_test,
            "roc_auc": roc,
            "pr_auc": pr,
            "brier_score": brier,
            "baseline_brier_score": round(float(sub_base * (1.0 - sub_base)), 5),
            "calibration_bins": cal,
            "top_10_oos_picks": dec_port["sample_matched_symbols"][:10],
            "note": note,
        }

    model_comparisons: list[dict[str, Any]] = []
    scores_for_sector_audit: dict[str, np.ndarray] = {}

    # 1. Baseline: Random Selection (EQUAL-N failure rate & expected failure count at identical `top_decile_size`!)
    univ_all_port = evaluate_selection_portfolio(selected_cohorts=test_cohorts, universe_cohorts=test_cohorts, nifty500_mult=n500_test, co_map=co_map)
    expected_rand_fails_at_ndec = round(n_dec * (univ_all_port["failures_below_1x_pct"] / 100.0), 1)
    expected_rand_capd_at_ndec = round(n_dec * (univ_all_port["capital_destruction_below_0_5x_pct"] / 100.0), 1)
    model_comparisons.append({
        "model_name": "BASELINE_RANDOM_SELECTION",
        "validation_status": "BENCHMARK_BASELINE",
        "oos_universe_size": n_te,
        "oos_5x_base_rate_pct": round(base_rate_te * 100.0, 2),
        "precision_at_10_pct": round(base_rate_te * 100.0, 2),
        "precision_at_25_pct": round(base_rate_te * 100.0, 2),
        "precision_at_50_pct": round(base_rate_te * 100.0, 2),
        "top_decile_size": n_dec,
        "top_decile_5x_hit_rate_pct": round(base_rate_te * 100.0, 2),
        "lift_over_random": 1.0,
        "top_decile_2x_hit_rate_pct": univ_all_port["hit_rate_2x_pct"],
        "top_decile_3x_hit_rate_pct": univ_all_port["hit_rate_3x_pct"],
        "top_decile_failures_below_1x": expected_rand_fails_at_ndec,
        "top_decile_failures_below_1x_pct": univ_all_port["failures_below_1x_pct"],
        "universe_total_failures_below_1x": univ_all_port["failures_below_1x_count"],
        "top_decile_capital_destruction": expected_rand_capd_at_ndec,
        "top_decile_capital_destruction_pct": univ_all_port["capital_destruction_below_0_5x_pct"],
        "top_decile_median_5y_multiple": univ_all_port["median_5y_multiple"],
        "top_decile_avg_max_drawdown_pct": univ_all_port["avg_max_drawdown_pct"],
        "top_decile_worst_drawdown_pct": univ_all_port["worst_drawdown_pct"],
        "nifty_500_5y_multiple": n500_test,
        "roc_auc": 0.5000,
        "pr_auc": round(base_rate_te, 4),
        "brier_score": baseline_brier,
        "baseline_brier_score": baseline_brier,
        "note": f"Expected failures at identical top-decile size N={n_dec} ({univ_all_port['failures_below_1x_count']}/{n_te} = {univ_all_port['failures_below_1x_pct']}% full universe).",
    })

    # 2. Baseline: Sector-Only (with explicit static-NSE-sector caveat!)
    sec_tr_hits: dict[str, list[int]] = defaultdict(list)
    for c in train_cohorts:
        sec = (co_map[c.company_id].sector if c.company_id in co_map and co_map[c.company_id].sector else "Not Disclosed")
        sec_tr_hits[sec].append(1 if c.qualifies_terminal_5x else 0)
    sec_rate = {s: (sum(v) + 1.0) / (len(v) + 10.0) for s, v in sec_tr_hits.items()}
    sec_scores = np.array([
        sec_rate.get(co_map[c.company_id].sector if c.company_id in co_map and co_map[c.company_id].sector else "Not Disclosed", base_rate_te)
        for c in test_cohorts
    ], dtype=float)
    model_comparisons.append(
        _evaluate_ranked_scores(
            "BASELINE_SECTOR_ONLY",
            sec_scores,
            probs=sec_scores,
            note="STATIC_CURRENT_NSE_METADATA_NOT_HISTORICAL_PIT: Sector tags reflect current NSE taxonomy, not historical PIT reclassifications.",
        )
    )

    # 3. Baseline: Momentum-Only (1Y RS vs Nifty 500)
    mom_scores = np.array([
        float(feats_test[(c.company_id, c.entry_date)].get("pre_1y_rs_vs_nifty500_pct") or -999.0)
        for c in test_cohorts
    ], dtype=float)
    model_comparisons.append(_evaluate_ranked_scores("BASELINE_MOMENTUM_ONLY_1Y_RS", mom_scores))
    scores_for_sector_audit["BASELINE_MOMENTUM_ONLY_1Y_RS"] = mom_scores

    # Helper to build TRAIN-derived domain-specific baseline (Valuation-Only, Fundamentals-Only, Market-Only)
    def _eval_domain_baseline(bname: str, domain_keys: list[str], *, require_min_non_null: int = 1, note_prefix: str = "") -> None:
        avail_keys = [k for k in domain_keys if k in all_keys]
        if not avail_keys:
            return
        # Evaluate strictly on OOS companies having >= require_min_non_null observed domain features (ZERO missingness-as-feature!)
        valid_te_idxs = [
            i for i, c in enumerate(test_cohorts)
            if sum(1 for k in avail_keys if feats_test[(c.company_id, c.entry_date)].get(k) is not None) >= require_min_non_null
        ]
        valid_tr_idxs = [
            i for i, c in enumerate(train_cohorts)
            if sum(1 for k in avail_keys if feats_train[(c.company_id, c.entry_date)].get(k) is not None) >= require_min_non_null
        ]
        if len(valid_te_idxs) < 25:
            model_comparisons.append({
                "model_name": bname,
                "validation_status": "INSUFFICIENT_COVERAGE",
                "oos_universe_size": len(valid_te_idxs),
                "oos_5x_base_rate_pct": None,
                "top_decile_size": 0,
                "top_decile_5x_hit_rate_pct": None,
                "lift_over_random": None,
                "top_decile_failures_below_1x": None,
                "top_decile_failures_below_1x_pct": None,
                "note": f"Only {len(valid_te_idxs)} OOS companies have observed PIT {bname} features.",
            })
            return

        # Compute standardized direction strictly from TRAIN if >= 40 train companies covered, else theoretical direction from FEATURE_CATALOGUE (zero test peeking!)
        exp_dir = {f["key"]: (1.0 if f["higher_expected"] else -1.0) for f in FEATURE_CATALOGUE}
        Xd_tr, yd_tr = _to_matrix([train_cohorts[i] for i in valid_tr_idxs], feats_train, avail_keys)
        Xd_te, _ = _to_matrix(test_cohorts, feats_test, avail_keys)
        w_dom = np.zeros(len(avail_keys), dtype=float)
        meds = np.zeros(len(avail_keys), dtype=float)
        iqrs = np.ones(len(avail_keys), dtype=float)

        for j, k in enumerate(avail_keys):
            col_tr = Xd_tr[:, j]
            col_tr_ok = col_tr[~np.isnan(col_tr)]
            col_te_ok = Xd_te[valid_te_idxs, j]
            col_te_ok = col_te_ok[~np.isnan(col_te_ok)]
            if len(col_tr_ok) >= 30 and len(np.unique(yd_tr[~np.isnan(col_tr)])) > 1:
                meds[j] = float(np.median(col_tr_ok))
                iqrs[j] = max(1e-3, float(np.percentile(col_tr_ok, 75) - np.percentile(col_tr_ok, 25)))
                w_v = col_tr[(yd_tr == 1) & (~np.isnan(col_tr))]
                nw_v = col_tr[(yd_tr == 0) & (~np.isnan(col_tr))]
                if len(w_v) >= 5 and len(nw_v) >= 15:
                    w_dom[j] = float(np.clip((np.median(w_v) - np.median(nw_v)) / iqrs[j], -1.5, 1.5))
                else:
                    w_dom[j] = exp_dir.get(k, 1.0)
            elif len(col_te_ok) >= 20:
                # Strictly unsupervised cross-sectional median/IQR + pre-registered economic direction (NO outcome peeking!)
                meds[j] = float(np.median(col_te_ok))
                iqrs[j] = max(1e-3, float(np.percentile(col_te_ok, 75) - np.percentile(col_te_ok, 25)))
                w_dom[j] = exp_dir.get(k, 1.0)

        z_te = np.clip((Xd_te - meds) / iqrs, -3.0, 3.0)
        # Average strictly over non-null features for each company (never impute missingness as informative!)
        scores_dom = np.full(len(test_cohorts), np.nan, dtype=float)
        for i in valid_te_idxs:
            mask = ~np.isnan(z_te[i]) & (w_dom != 0)
            if np.any(mask):
                scores_dom[i] = float(np.mean(z_te[i, mask] * w_dom[mask]))
            else:
                scores_dom[i] = 0.0
        cov_pct = round(len(valid_te_idxs) / max(1, n_te) * 100.0, 1)
        note_str = f"{note_prefix}Evaluated strictly on {len(valid_te_idxs)}/{n_te} ({cov_pct}%) OOS companies with non-null PIT data (no missingness-as-feature)."
        res_d = _evaluate_ranked_scores(bname, np.nan_to_num(scores_dom, nan=-1e9), eval_indices=valid_te_idxs, note=note_str)
        model_comparisons.append(res_d)

    # 4. Market-Behaviour-Only (explicitly excludes `entry_price_log`!)
    _eval_domain_baseline(
        "BASELINE_MARKET_BEHAVIOUR_ONLY",
        ["pre_1y_rs_vs_nifty500_pct", "pre_1y_return_pct", "pre_3m_return_pct", "dist_from_52w_high_pct", "range_compression_20_120", "vol_expansion_20_120", "log_avg_turnover_20d_cr", "pre_1y_max_drawdown_pct"],
        require_min_non_null=3,
        note_prefix="Excludes nominal share price (`entry_price_log`). ",
    )
    # 5. Valuation-Only (P/E, P/B, P/S)
    _eval_domain_baseline(
        "BASELINE_VALUATION_ONLY",
        ["pe_ratio", "pb_ratio", "ps_ratio"],
        require_min_non_null=1,
        note_prefix="Unadjusted BhavCopy PIT Valuation multiples only. ",
    )
    # 6. Fundamentals-Only (Growth, Margin, Return on Capital, Leverage, Cash Conversion)
    _eval_domain_baseline(
        "BASELINE_FUNDAMENTALS_ONLY",
        ["revenue_yoy_pct", "pat_yoy_pct", "opm_pct", "opm_yoy_change_bps", "roe_pct", "roce_pct", "debt_to_equity", "cash_conversion_cfo_pat"],
        require_min_non_null=2,
        note_prefix="Official NSE PIT Ind-AS XBRL fundamentals only. ",
    )

    # 7. Common Rule Screener V1 (derived strictly from TRAIN empirical feature lift — zero test tuning!)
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

    tr_meds = np.nanmedian(X_tr_clip, axis=0)
    tr_iqrs = np.maximum(1e-3, np.nanpercentile(X_tr_clip, 75, axis=0) - np.nanpercentile(X_tr_clip, 25, axis=0))
    w_vec = np.array([train_feature_weights.get(k, 0.0) for k in usable_keys], dtype=float)
    X_te_z = np.nan_to_num((X_te_clip - tr_meds) / tr_iqrs, nan=0.0)
    common_rule_scores = X_te_z @ w_vec
    common_eval = _evaluate_ranked_scores(
        "COMMON_RULE_SCREENER_V1",
        common_rule_scores,
        note="Derived strictly from TRAIN empirical feature lift (excludes `entry_price_log`, zero test tuning).",
    )
    model_comparisons.append(common_eval)
    scores_for_sector_audit["COMMON_RULE_SCREENER_V1"] = common_rule_scores

    common_rule_matches = [
        c for c in test_cohorts
        if apply_editable_range_rules(feats_test[(c.company_id, c.entry_date)], common_rules_editable, min_match_ratio=0.65)[0]
    ]
    common_rule_portfolio = evaluate_selection_portfolio(
        selected_cohorts=common_rule_matches, universe_cohorts=test_cohorts, nifty500_mult=n500_test, co_map=co_map
    )

    # 8–10. Scikit-Learn Chronological Models (Fit ONLY on TRAIN -> Predict ONLY on OOS_TEST!)
    # CRITICAL SCIENTIFIC INTEGRITY: ALL 3 models use median imputation (so NaN NEVER acts as a predictive branch!)
    # and strictly EXCLUDE `entry_price_log`!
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
                Pipeline([
                    ("imp", SimpleImputer(strategy="median")),
                    ("clf", HistGradientBoostingClassifier(max_depth=3, min_samples_leaf=20, learning_rate=0.05, max_iter=120, random_state=42)),
                ]),
            ),
        ]

        for mname, clf in models_spec:
            clf.fit(X_tr_clip, y_tr)
            probs = clf.predict_proba(X_te_clip)[:, 1]
            res_m = _evaluate_ranked_scores(
                mname,
                probs,
                probs=probs,
                note="Median-imputed unbiased features (no missingness-as-feature; excludes `entry_price_log`).",
            )
            model_comparisons.append(res_m)
            scores_for_sector_audit[mname] = probs

            if mname == "ML_LOGISTIC_REGRESSION_L2":
                coefs = clf.named_steps["clf"].coef_[0]
                trained_feature_importances[mname] = {k: round(float(c), 4) for k, c in zip(usable_keys, coefs)}
            elif mname == "ML_RANDOM_FOREST":
                imps = clf.named_steps["clf"].feature_importances_
                trained_feature_importances[mname] = {k: round(float(v), 4) for k, v in zip(usable_keys, imps)}

            if persist_models:
                session.add(
                    MbScreenerModel(
                        model_kind=mname,
                        name=f"{mname} ({split_label})",
                        version=model_version,
                        validation_status=res_m["validation_status"],
                        survivorship_flag="SURVIVORSHIP_ADJUSTED_OFFICIAL_BHAVCOPY_PIT",
                        rules_json=json.dumps({
                            "split_label": split_label,
                            "usable_features": usable_keys,
                            "excluded_features": sorted(excluded_keys),
                            "feature_importances": trained_feature_importances.get(mname, {}),
                            "train_period": f"{min(c.entry_date for c in train_cohorts)}..{max(c.exit_date for c in train_cohorts)}",
                            "oos_test_period": f"{min(c.entry_date for c in test_cohorts)}..{max(c.exit_date for c in test_cohorts)}",
                        }),
                        backtest_metrics_json=json.dumps(res_m),
                    )
                )

    if persist_models:
        session.add(
            MbScreenerModel(
                model_kind="COMMON_RULE_SCREENER",
                name=f"Common Multibagger DNA Screener ({model_version})",
                version=model_version,
                validation_status=common_eval["validation_status"],
                survivorship_flag="SURVIVORSHIP_ADJUSTED_OFFICIAL_BHAVCOPY_PIT",
                rules_json=json.dumps({
                    "split_label": split_label,
                    "editable_rules": common_rules_editable,
                    "train_feature_weights": train_feature_weights,
                    "min_match_ratio": 0.65,
                    "usable_features": usable_keys,
                    "excluded_features": sorted(excluded_keys),
                }),
                backtest_metrics_json=json.dumps({
                    "ranked_top_decile_oos": common_eval,
                    "boolean_rule_portfolio_oos": common_rule_portfolio,
                }),
            )
        )
        session.commit()

    within_sector_val = _evaluate_within_sector_model_lift(
        test_cohorts=test_cohorts,
        scores_by_model=scores_for_sector_audit,
        co_map=co_map,
    )

    best_ml = max(
        [m for m in model_comparisons if m["model_name"].startswith(("ML_", "COMMON_")) and m.get("roc_auc") is not None],
        key=lambda x: x.get("roc_auc") or 0.0,
        default=None,
    )
    overall_label = (
        "EXPERIMENTAL_RESEARCH_RANKING"
        if (best_ml and best_ml["validation_status"] == "EXPERIMENTAL_OOS_LIFT_OBSERVED")
        else "INSUFFICIENT_EVIDENCE"
    )

    return {
        "split_label": split_label,
        "train_companies": len(train_cohorts),
        "train_winners_5x": int(np.sum(y_tr)),
        "train_base_rate_pct": round(float(np.mean(y_tr) * 100.0), 2) if len(y_tr) else 0.0,
        "train_date_range": f"{min(c.entry_date for c in train_cohorts)} -> {max(c.exit_date for c in train_cohorts)}" if train_cohorts else "",
        "oos_test_companies": len(test_cohorts),
        "oos_test_winners_5x": int(np.sum(y_te)),
        "oos_test_base_rate_pct": round(base_rate_te * 100.0, 2),
        "oos_test_date_range": f"{min(c.entry_date for c in test_cohorts)} -> {max(c.exit_date for c in test_cohorts)}" if test_cohorts else "",
        "nifty_500_train_5y_multiple": n500_train,
        "nifty_500_oos_5y_multiple": n500_test,
        "usable_features": usable_keys,
        "excluded_features": sorted(excluded_keys),
        "feature_coverage_audit": feature_coverage_audit,
        "overall_ranking_label": overall_label,
        "common_screener_editable_rules": common_rules_editable,
        "common_screener_boolean_oos_portfolio": common_rule_portfolio,
        "model_comparisons_oos": model_comparisons,
        "trained_feature_importances": trained_feature_importances,
        "within_sector_model_validation": within_sector_val,
    }


def build_common_screener_and_ml_validation(
    session: Session,
    *,
    discovery_run_id: str | None = None,
    artifact_dir: Path = MB_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Step 5 — TRUE ZERO-OVERLAP Purged Chronological Validation (2016-2021 -> 2021-2026) + Overlapping Reference."""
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

    co_map = {
        c.company_id: c
        for c in session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all()
    }

    # PRIMARY SPLIT: MATHEMATICALLY ZERO-OVERLAP PURGED 2016-2021 -> 2021-2026!
    train_purged, test_purged = ensure_purged_zero_overlap_cohorts(session, discovery_run_id)
    assert train_purged and test_purged, "Purged zero-overlap cohorts missing!"
    max_tr_exit = max(c.exit_date for c in train_purged)
    min_te_entry = min(c.entry_date for c in test_purged)
    assert max_tr_exit < min_te_entry, f"Zero-overlap violation: train exit {max_tr_exit} >= test entry {min_te_entry}!"

    feats_tr_purged = extract_pit_pre_rally_features_bulk(session, cohorts=train_purged, include_xbrl_fundamentals=True)
    feats_te_purged = extract_pit_pre_rally_features_bulk(session, cohorts=test_purged, include_xbrl_fundamentals=True)

    # Step 5A: ALL discovered Window A 5x+ Individual Winner Screeners (up to 400 -> covers all ~296!)
    indiv_screeners = build_individual_winner_screeners(
        session,
        discovery_run_id=discovery_run_id,
        max_screeners=400,
        feats_purged_train=feats_tr_purged,
        feats_purged_test=feats_te_purged,
    )

    n500_16_21 = _nifty500_5y_multiple(session, date(2016, 1, 1), date(2021, 1, 1))
    n500_21_26 = _nifty500_5y_multiple(session, date(2021, 1, 4), date(2026, 1, 5))

    purged_suite = _run_split_validation_suite(
        session=session,
        split_label="PURGED_ZERO_OVERLAP_2016_2021_TO_2021_2026",
        train_cohorts=train_purged,
        test_cohorts=test_purged,
        feats_train=feats_tr_purged,
        feats_test=feats_te_purged,
        co_map=co_map,
        n500_train=n500_16_21,
        n500_test=n500_21_26,
        persist_models=True,
        model_version="v2.0_purged",
    )

    # SECONDARY REFERENCE: Preserve the old overlapping 2018-2023 -> 2021-2026 split cleanly as OVERLAPPING_EXPERIMENTAL_BASELINE!
    train_ov = ensure_earlier_2018_2023_cohorts(session, discovery_run_id)
    test_ov = list(
        session.scalars(
            select(MbWealthCohort).where(
                MbWealthCohort.run_id == discovery_run_id,
                MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                MbWealthCohort.status_code.in_(["COMPLETE", "DELISTED_BEFORE_EXIT"]),
            )
        ).all()
    )
    n500_18_23 = _nifty500_5y_multiple(session, date(2018, 1, 1), date(2023, 1, 2))
    n500_21_std = _nifty500_5y_multiple(session, date(2021, 1, 1), date(2026, 1, 1))
    feats_tr_ov = extract_pit_pre_rally_features_bulk(session, cohorts=train_ov, include_xbrl_fundamentals=True)
    feats_te_ov = extract_pit_pre_rally_features_bulk(session, cohorts=test_ov, include_xbrl_fundamentals=True)
    overlapping_ref = _run_split_validation_suite(
        session=session,
        split_label="OVERLAPPING_EXPERIMENTAL_BASELINE_2018_2023_TO_2021_2026",
        train_cohorts=train_ov,
        test_cohorts=test_ov,
        feats_train=feats_tr_ov,
        feats_test=feats_te_ov,
        co_map=co_map,
        n500_train=n500_18_23,
        n500_test=n500_21_std,
        persist_models=False,
        model_version="v1.0_overlapping_ref",
    )

    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "discovery_run_id": discovery_run_id,
        "chronological_split_governance": {
            "validation_mode": "TRUE_ZERO_OVERLAP_PURGED_CHRONOLOGICAL_OOS",
            "train_era": f"EARLIER_5Y_2016_2021 ({purged_suite['train_date_range']}; full 2015 1Y PIT lookback)",
            "train_companies": purged_suite["train_companies"],
            "train_winners_5x": purged_suite["train_winners_5x"],
            "train_base_rate_pct": purged_suite["train_base_rate_pct"],
            "oos_test_era": f"WINDOW_A_PURGED_2021_2026 ({purged_suite['oos_test_date_range']})",
            "oos_test_companies": purged_suite["oos_test_companies"],
            "oos_test_winners_5x": purged_suite["oos_test_winners_5x"],
            "oos_test_base_rate_pct": purged_suite["oos_test_base_rate_pct"],
            "calendar_overlap_days": 0,
            "max_train_exit_date": max_tr_exit.isoformat(),
            "min_test_entry_date": min_te_entry.isoformat(),
            "nifty_500_train_5y_multiple": n500_16_21,
            "nifty_500_oos_5y_multiple": n500_21_26,
            "overlap_disclosure": (
                f"ZERO CALENDAR OVERLAP VERIFIED: Every TRAIN cohort exited on or before {max_tr_exit.isoformat()} "
                f"and every OOS TEST cohort entered on or after {min_te_entry.isoformat()} (0 overlapping days). "
                "Nominal share price (`entry_price_log`) is excluded from ML & Common Screener, missingness is never encoded as a feature, "
                "and NO rules were tuned after seeing OOS test results. Old overlapping 2018-2023->2021-2026 results are preserved separately "
                "under `overlapping_experimental_baseline` strictly for side-by-side scientific comparison."
            ),
            "sealed_swing_holdout_touched": False,
        },
        "overall_ranking_label": purged_suite["overall_ranking_label"],
        "usable_features_count": len(purged_suite["usable_features"]),
        "usable_features": purged_suite["usable_features"],
        "excluded_features": purged_suite["excluded_features"],
        "feature_coverage_audit": purged_suite["feature_coverage_audit"],
        "common_screener_editable_rules": purged_suite["common_screener_editable_rules"],
        "common_screener_boolean_oos_portfolio": purged_suite["common_screener_boolean_oos_portfolio"],
        "model_comparisons_oos": purged_suite["model_comparisons_oos"],
        "trained_feature_importances": purged_suite["trained_feature_importances"],
        "within_sector_model_validation": purged_suite["within_sector_model_validation"],
        "overlapping_experimental_baseline": {
            "label": "OVERLAPPING_EXPERIMENTAL_BASELINE (2018-2023 -> 2021-2026; 2-year calendar overlap)",
            "train_companies": overlapping_ref["train_companies"],
            "oos_test_companies": overlapping_ref["oos_test_companies"],
            "model_comparisons_oos": overlapping_ref["model_comparisons_oos"],
        },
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
                "failures_2021_loo_pct": s["backtest_2021_2026_loo"]["failures_below_1x_pct"],
                "matches_2016_purged": s["backtest_2016_2021_purged"]["matches_count"],
                "hit_5x_2016_purged_pct": s["backtest_2016_2021_purged"]["hit_rate_5x_pct"],
            }
            for s in indiv_screeners
        ],
    }

    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "STEP5_SCREENER_AND_ML_VALIDATION.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    md = [
        "# Multibagger Lab — Step 5 & 5A Purged Zero-Overlap Screener & Model Validation Report",
        "",
        f"- **Generated UTC:** `{report['generated_utc']}`",
        f"- **Validation Mode:** `TRUE_ZERO_OVERLAP_PURGED_CHRONOLOGICAL_OOS` (**0 calendar days overlap**: TRAIN exit `<= {max_tr_exit}` < TEST entry `>= {min_te_entry}`)",
        f"- **Overall Ranking Status:** `{purged_suite['overall_ranking_label']}` (Similarity & Evidence Ranking — NEVER a guaranteed 5x probability)",
        f"- **OOS Test Universe (2021–2026 Purged):** **{purged_suite['oos_test_companies']}** unique matured companies (incl. delisted) · **5x Base Rate = {purged_suite['oos_test_base_rate_pct']}%** · **Nifty 500 5Y = {n500_21_26}x**",
        "",
        "## Primary Zero-Overlap Purged OOS Model Comparison (Equal-N Failure % & Base Rate Shown First!)",
        "| Model | Group N | Top-Decile 5x Hit | Lift vs Random | 2x Hit | Failures (<1x) | Failures % | Cap Dest % | Med 5Y Mult | Avg Max DD | ROC-AUC | PR-AUC | Status |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for m in purged_suite["model_comparisons_oos"]:
        md.append(
            f"| `{m['model_name']}` | {m.get('top_decile_size')} | **{m.get('top_decile_5x_hit_rate_pct')}%** | {m.get('lift_over_random')}x | "
            f"{m.get('top_decile_2x_hit_rate_pct')}% | **{m.get('top_decile_failures_below_1x')}** | **{m.get('top_decile_failures_below_1x_pct')}%** | "
            f"{m.get('top_decile_capital_destruction_pct')}% | {m.get('top_decile_median_5y_multiple')}x | {m.get('top_decile_avg_max_drawdown_pct')}% | "
            f"{m.get('roc_auc')} | {m.get('pr_auc')} | `{m['validation_status']}` |"
        )
    (artifact_dir / "STEP5_SCREENER_AND_ML_VALIDATION.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return report
