"""Phase 2 Expanded Scientific Validation Controls (Isolated In-Memory Scratch DB ONLY).

ZERO production database writes, ZERO sealed-holdout touches, ZERO gate-threshold edits!
Executes:
  1. 100 Full Optuna Search + Promotion Gate runs on pure shuffled/noise features (FPR + 95% CI).
  2. 1,000 Independent Null Strategies across 4 distributions: Gaussian, Fat-Tailed t(3),
     Correlated AR(1) Noise, and Gross-Positive/Cost-Killed Nulls (FPR + Clopper-Pearson 95% CI).
  3. Planted-Edge Power Curve at +0.05%, +0.10%, +0.20%, +0.40%, +0.60% NET (25 seeds each = 125 runs).
  4. Adversarial Statistical Illusions (Disappearing Edge, Regime Transition Failure, Pre-Cost-Only,
     Delayed-Fill Slippage Stress, Selection/Survivorship IS Mirage — 20 seeds each = 100 runs).

Persists full reproducible evidence to `artifacts/evolution/PHASE2_SCIENTIFIC_CONTROLS_REPORT.json`.
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats as scipy_stats
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.strategy_evolution.evolution_engine import (
    evaluate_challenger_walk_forward,
    run_optuna_parameter_search,
)
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoFailureAttribution,
    EvoHypothesis,
    EvoRejectedGraveyard,
    EvoStrategyVersion,
    EvoTradeMemory,
)
from app.strategy_evolution.spec import DOMAIN_SPECS, PIT_CONTEXT_VECTOR_KEYS

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = REPO_ROOT / "artifacts" / "evolution" / "PHASE2_SCIENTIFIC_CONTROLS_REPORT.json"


def _clopper_pearson_95(k: int, n: int) -> tuple[float, float]:
    """Exact Clopper-Pearson 95% binomial confidence interval (percentages 0..100)."""
    if n <= 0:
        return 0.0, 100.0
    lo = 0.0 if k == 0 else float(scipy_stats.beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(scipy_stats.beta.ppf(0.975, k + 1, n - k))
    return round(lo * 100.0, 3), round(hi * 100.0, 3)


def _make_scratch_session(initial_trials: int = 10):
    eng = create_engine("sqlite:///:memory:")
    for cls in (
        EvoDomainGovernance,
        EvoStrategyVersion,
        EvoExperiment,
        EvoTradeMemory,
        EvoFailureAttribution,
        EvoHypothesis,
        EvoRejectedGraveyard,
    ):
        cls.__table__.create(eng)
    SL = sessionmaker(bind=eng)
    spec = DOMAIN_SPECS["INDEX_FNO"]
    with SL() as s:
        s.add(
            EvoDomainGovernance(
                domain="INDEX_FNO",
                label=spec["label"],
                engine_version="PHASE2_SCRATCH_CONTROL",
                is_start=spec["is_start"],
                is_end=spec["is_end"],
                oos_start=spec["oos_start"],
                oos_end=spec["oos_end"],
                sealed_holdout_start=spec["sealed_holdout_start"],
                sealed_holdout_end=spec["sealed_holdout_end"],
                sealed_holdout_uses=0,
                total_trials_logged=initial_trials,
                ingested_historical_trials=initial_trials,
                gates_json=json.dumps(spec["gates"]),
            )
        )
        s.commit()
    return eng, SL


BASE_DATES = [
    d for d in (date(2022, 1, 3) + timedelta(days=int(i * 2.7)) for i in range(600))
    if d < date(2026, 7, 1)
]
ZERO_VEC = json.dumps([0.0] * len(PIT_CONTEXT_VECTOR_KEYS))


def _insert_trade_series(
    session,
    *,
    skey: str,
    gross_rets_pct: np.ndarray,
    cost_pct: float,
    ctx_list: list[dict[str, Any]],
) -> None:
    session.add(
        EvoStrategyVersion(
            domain="INDEX_FNO",
            strategy_key=skey,
            display_name=skey,
            version_num=1,
            status="CANDIDATE",
            config_hash=f"h_{skey}",
        )
    )
    notional = 100_000.0
    cost_inr = notional * (cost_pct / 100.0)
    objs = []
    for idx, (d, gr, ctx) in enumerate(zip(BASE_DATES, gross_rets_pct, ctx_list)):
        gr_f = float(gr)
        gross_pnl = notional * (gr_f / 100.0)
        net_pnl = gross_pnl - cost_inr
        net_ret = (net_pnl / notional) * 100.0
        objs.append(
            EvoTradeMemory(
                domain="INDEX_FNO",
                strategy_key=skey,
                source_trade_key=f"{skey}:{idx}",
                symbol="NIFTY 50",
                direction="LONG",
                timeframe="15m",
                entry_date=d,
                exit_date=d,
                actual_entry_price=20000.0,
                actual_exit_price=20000.0 * (1.0 + gr_f / 100.0),
                quantity=5.0,
                gross_pnl_inr=gross_pnl,
                charges_and_slippage_inr=cost_inr,
                net_pnl_inr=net_pnl,
                net_return_pct=net_ret,
                outcome_label="WIN" if net_pnl > 0 else "LOSS",
                exit_reason="CONTROL",
                pit_context_json=json.dumps(ctx),
                context_vector_json=ZERO_VEC,
            )
        )
    session.bulk_save_objects(objs)
    session.commit()


def _random_noise_contexts(rng: np.random.Generator, n: int) -> list[dict[str, Any]]:
    trends = rng.choice([-1.0, 0.0, 1.0], size=n)
    vixes = rng.uniform(11.0, 25.0, size=n)
    vols = rng.uniform(0.5, 2.2, size=n)
    evs = rng.integers(0, 15, size=n)
    hrs = rng.uniform(9.5, 15.0, size=n)
    return [
        {
            "nifty_trend_score": float(trends[i]),
            "india_vix_level": float(vixes[i]),
            "volume_ratio_20d": float(vols[i]),
            "days_to_nearest_event": float(evs[i]),
            "entry_hour_ist": float(hrs[i]),
        }
        for i in range(n)
    ]


def run_control_1_optuna_on_shuffled_noise(n_runs: int = 100, optuna_trials: int = 6) -> dict[str, Any]:
    """Full Optuna IS search + OOS promotion gate on 100 independent pure-noise/shuffled feature datasets."""
    t0 = time.time()
    rng = np.random.default_rng(202601)
    n = len(BASE_DATES)
    promoted = 0
    verdicts: dict[str, int] = {}
    oos_exps: list[float] = []
    wf_folds: list[float] = []

    for r_idx in range(n_runs):
        eng, SL = _make_scratch_session(initial_trials=10)
        with SL() as s:
            skey = f"OPT_NOISE_{r_idx:03d}"
            # Pure zero-edge random returns with completely independent shuffled context features!
            gross = rng.normal(loc=0.0, scale=1.5, size=n)
            ctxs = _random_noise_contexts(rng, n)
            _insert_trade_series(s, skey=skey, gross_rets_pct=gross, cost_pct=0.22, ctx_list=ctxs)
            res = run_optuna_parameter_search(s, domain="INDEX_FNO", strategy_key=skey, n_trials=optuna_trials)
            ev = res.get("oos_evaluation") or {}
            v = str(ev.get("verdict") or ev.get("status") or res.get("status") or "UNKNOWN")
            verdicts[v] = verdicts.get(v, 0) + 1
            if ev.get("passed_all_gates"):
                promoted += 1
            if ev.get("oos_metrics"):
                oos_exps.append(float(ev["oos_metrics"]["net_expectancy_pct"]))
            if ev.get("positive_wf_folds_pct") is not None:
                wf_folds.append(float(ev["positive_wf_folds_pct"]))
        eng.dispose()

    ci_lo, ci_hi = _clopper_pearson_95(promoted, n_runs)
    return {
        "name": "Full Optuna Search + Promotion Gate on Shuffled/Noise Features",
        "runs": n_runs,
        "optuna_is_trials_per_run": optuna_trials,
        "total_optuna_trials_explored": n_runs * optuna_trials,
        "false_promotions": promoted,
        "false_promotion_rate_pct": round(promoted / n_runs * 100.0, 3),
        "clopper_pearson_95_ci_pct": [ci_lo, ci_hi],
        "rejection_rate_pct": round((n_runs - promoted) / n_runs * 100.0, 2),
        "mean_oos_net_expectancy_pct": round(float(np.mean(oos_exps)), 4) if oos_exps else None,
        "mean_wf_positive_folds_pct": round(float(np.mean(wf_folds)), 2) if wf_folds else None,
        "verdict_counts": verdicts,
        "elapsed_s": round(time.time() - t0, 1),
    }


def run_control_2_thousand_nulls() -> dict[str, Any]:
    """1,000 independent null strategies across 4 distinct return distributions (250 each)."""
    t0 = time.time()
    rng = np.random.default_rng(202602)
    n = len(BASE_DATES)
    families = ("GAUSSIAN_ZERO_EDGE", "FAT_TAILED_STUDENT_T3", "CORRELATED_AR1_NOISE", "GROSS_POS_COST_EATEN")
    per_family: dict[str, Any] = {}
    tot_prom = 0
    tot_runs = 0

    for fam in families:
        prom = 0
        verdicts: dict[str, int] = {}
        oos_exps: list[float] = []
        eng, SL = _make_scratch_session(initial_trials=10)
        with SL() as s:
            for k in range(250):
                skey = f"{fam}_{k:03d}"
                if fam == "GAUSSIAN_ZERO_EDGE":
                    gross = rng.normal(0.0, 1.5, size=n)
                    cost = 0.25
                elif fam == "FAT_TAILED_STUDENT_T3":
                    gross = rng.standard_t(df=3, size=n) * 0.9
                    cost = 0.25
                elif fam == "CORRELATED_AR1_NOISE":
                    eps = rng.normal(0.0, 1.15, size=n)
                    gross = np.zeros(n, dtype=float)
                    for i in range(1, n):
                        gross[i] = 0.65 * gross[i - 1] + eps[i]
                    cost = 0.25
                else:  # GROSS_POS_COST_EATEN (+0.12% gross vs 0.25% friction -> -0.13% net!)
                    gross = rng.normal(0.12, 1.4, size=n)
                    cost = 0.25

                ctxs = _random_noise_contexts(rng, n)
                _insert_trade_series(s, skey=skey, gross_rets_pct=gross, cost_pct=cost, ctx_list=ctxs)
                # Reset trial counter per independent strategy so each test faces a realistic N=10 baseline
                gov = s.get(EvoDomainGovernance, "INDEX_FNO")
                gov.total_trials_logged = 10
                s.commit()

                res = evaluate_challenger_walk_forward(s, domain="INDEX_FNO", strategy_key=skey, patch={"max_india_vix": 22.0})
                v = str(res.get("verdict") or res.get("status") or "UNKNOWN")
                verdicts[v] = verdicts.get(v, 0) + 1
                if res.get("passed_all_gates"):
                    prom += 1
                if res.get("oos_metrics"):
                    oos_exps.append(float(res["oos_metrics"]["net_expectancy_pct"]))
                # Clean trade rows for this strategy to keep SQLite memory crisp
                s.query(EvoTradeMemory).filter(EvoTradeMemory.strategy_key == skey).delete()
                s.commit()
        eng.dispose()
        lo, hi = _clopper_pearson_95(prom, 250)
        per_family[fam] = {
            "runs": 250,
            "false_promotions": prom,
            "false_promotion_rate_pct": round(prom / 250.0 * 100.0, 3),
            "clopper_pearson_95_ci_pct": [lo, hi],
            "mean_oos_net_expectancy_pct": round(float(np.mean(oos_exps)), 4) if oos_exps else None,
            "verdict_counts": verdicts,
        }
        tot_prom += prom
        tot_runs += 250

    t_lo, t_hi = _clopper_pearson_95(tot_prom, tot_runs)
    return {
        "name": "1,000 Independent Null Strategies Across 4 Distributions",
        "total_runs": tot_runs,
        "total_false_promotions": tot_prom,
        "overall_fpr_pct": round(tot_prom / tot_runs * 100.0, 3),
        "clopper_pearson_95_ci_pct": [t_lo, t_hi],
        "overall_rejection_rate_pct": round((tot_runs - tot_prom) / tot_runs * 100.0, 2),
        "by_distribution": per_family,
        "elapsed_s": round(time.time() - t0, 1),
    }


def run_control_3_planted_edge_power_curve(seeds_per_level: int = 25) -> dict[str, Any]:
    """Detection power curve at +0.05%, +0.10%, +0.20%, +0.40%, +0.60% NET edge (25 seeds each = 125 runs)."""
    t0 = time.time()
    rng = np.random.default_rng(202603)
    n = len(BASE_DATES)
    cost_pct = 0.20
    net_levels = (0.05, 0.10, 0.20, 0.40, 0.60)
    results: dict[str, Any] = {}

    for net_edge in net_levels:
        gross_edge = net_edge + cost_pct
        passed = 0
        oos_exps: list[float] = []
        c2x_exps: list[float] = []
        dsrs: list[float] = []
        fdrs: list[float] = []
        wf_folds: list[float] = []
        top_fail_reasons: dict[str, int] = {}

        for seed_i in range(seeds_per_level):
            eng, SL = _make_scratch_session(initial_trials=10)
            with SL() as s:
                skey = f"EDGE_{int(net_edge*100):03d}_S{seed_i:02d}"
                # 2/3 of trades are low-VIX (have planted edge); 1/3 are high-VIX (-0.60% gross) so filter beats champion!
                ctxs = []
                gross = np.zeros(n, dtype=float)
                for idx in range(n):
                    low_vix = (idx % 3 != 0)
                    ctxs.append({"nifty_trend_score": 1.0, "india_vix_level": 14.0 if low_vix else 23.0})
                    gross[idx] = float(rng.normal(gross_edge, 1.05)) if low_vix else float(rng.normal(-0.60, 1.3))
                _insert_trade_series(s, skey=skey, gross_rets_pct=gross, cost_pct=cost_pct, ctx_list=ctxs)
                res = evaluate_challenger_walk_forward(s, domain="INDEX_FNO", strategy_key=skey, patch={"max_india_vix": 18.0})
                if res.get("passed_all_gates"):
                    passed += 1
                else:
                    for gf in res.get("gate_failures") or []:
                        tag = gf.split(" ")[0]
                        top_fail_reasons[tag] = top_fail_reasons.get(tag, 0) + 1
                if res.get("oos_metrics"):
                    oos_exps.append(float(res["oos_metrics"]["net_expectancy_pct"]))
                if res.get("oos_cost_2x_metrics"):
                    c2x_exps.append(float(res["oos_cost_2x_metrics"]["net_expectancy_pct"]))
                if res.get("dsr_score") is not None:
                    dsrs.append(float(res["dsr_score"]))
                if res.get("bh_fdr_q") is not None:
                    fdrs.append(float(res["bh_fdr_q"]))
                if res.get("positive_wf_folds_pct") is not None:
                    wf_folds.append(float(res["positive_wf_folds_pct"]))
            eng.dispose()

        lo, hi = _clopper_pearson_95(passed, seeds_per_level)
        results[f"+{net_edge:.2f}%_net"] = {
            "planted_net_edge_pct": net_edge,
            "planted_gross_edge_pct": round(gross_edge, 2),
            "cost_pct": cost_pct,
            "seeds": seeds_per_level,
            "passed": passed,
            "detection_power_pct": round(passed / seeds_per_level * 100.0, 1),
            "clopper_pearson_95_ci_pct": [lo, hi],
            "mean_oos_net_exp_pct": round(float(np.mean(oos_exps)), 4) if oos_exps else None,
            "mean_cost_2x_exp_pct": round(float(np.mean(c2x_exps)), 4) if c2x_exps else None,
            "mean_dsr": round(float(np.mean(dsrs)), 4) if dsrs else None,
            "mean_bh_fdr_q": round(float(np.mean(fdrs)), 4) if fdrs else None,
            "mean_wf_positive_folds_pct": round(float(np.mean(wf_folds)), 1) if wf_folds else None,
            "top_gate_failures": dict(sorted(top_fail_reasons.items(), key=lambda x: -x[1])[:4]),
        }

    return {
        "name": "Planted-Edge Detection Power Curve (Fixed Promotion Gates, Unchanged)",
        "seeds_per_level": seeds_per_level,
        "levels": results,
        "elapsed_s": round(time.time() - t0, 1),
    }


def run_control_4_adversarial_illusions(seeds_per_case: int = 20) -> dict[str, Any]:
    """Test 5 classic quant backtest illusions — a trustworthy gate MUST reject them!"""
    t0 = time.time()
    rng = np.random.default_rng(202604)
    n = len(BASE_DATES)
    is_end = DOMAIN_SPECS["INDEX_FNO"]["is_end"]
    cases = (
        "DISAPPEARING_EDGE_OOS",
        "REGIME_TRANSITION_FAILURE",
        "PRE_COST_ONLY_COST2X_FAIL",
        "DELAYED_FILL_SLIPPAGE_STRESS",
        "SURVIVORSHIP_IS_SELECTION_MIRAGE",
    )
    out: dict[str, Any] = {}

    for case in cases:
        false_pass = 0
        oos_exps: list[float] = []
        for s_i in range(seeds_per_case):
            eng, SL = _make_scratch_session(initial_trials=10)
            with SL() as s:
                skey = f"{case}_{s_i:02d}"
                ctxs = []
                gross = np.zeros(n, dtype=float)
                cost = 0.25
                for idx, d in enumerate(BASE_DATES):
                    low_vix = (idx % 3 != 0)
                    ctxs.append({"nifty_trend_score": 1.0, "india_vix_level": 14.0 if low_vix else 23.0})
                    is_in_sample = d <= is_end
                    if case == "DISAPPEARING_EDGE_OOS":
                        # Strong +0.85% gross in IS, collapses to 0.0% in OOS!
                        gross[idx] = float(rng.normal(0.85 if is_in_sample else 0.0, 1.1)) if low_vix else float(rng.normal(-0.5, 1.2))
                    elif case == "REGIME_TRANSITION_FAILURE":
                        # Works +0.85% in IS bull regime, flips to -0.45% after regime transition in OOS!
                        gross[idx] = float(rng.normal(0.85 if is_in_sample else -0.45, 1.1)) if low_vix else float(rng.normal(-0.5, 1.2))
                    elif case == "PRE_COST_ONLY_COST2X_FAIL":
                        # +0.34% gross vs 0.25% cost -> barely +0.09% net, FAILS Cost x 2 (-0.16%)!
                        gross[idx] = float(rng.normal(0.34, 0.9)) if low_vix else float(rng.normal(-0.5, 1.2))
                    elif case == "DELAYED_FILL_SLIPPAGE_STRESS":
                        # +0.40% signal gross eaten by 0.45% delayed-fill + execution slippage!
                        cost = 0.45
                        gross[idx] = float(rng.normal(0.40, 1.0)) if low_vix else float(rng.normal(-0.5, 1.2))
                    else:  # SURVIVORSHIP_IS_SELECTION_MIRAGE
                        # Survivorship inflates IS (+0.75%) while honest OOS has -0.10% gross!
                        gross[idx] = float(rng.normal(0.75 if is_in_sample else -0.10, 1.1)) if low_vix else float(rng.normal(-0.5, 1.2))

                _insert_trade_series(s, skey=skey, gross_rets_pct=gross, cost_pct=cost, ctx_list=ctxs)
                res = evaluate_challenger_walk_forward(s, domain="INDEX_FNO", strategy_key=skey, patch={"max_india_vix": 18.0})
                if res.get("passed_all_gates"):
                    false_pass += 1
                if res.get("oos_metrics"):
                    oos_exps.append(float(res["oos_metrics"]["net_expectancy_pct"]))
            eng.dispose()

        out[case] = {
            "seeds": seeds_per_case,
            "false_promotions": false_pass,
            "rejection_rate_pct": round((seeds_per_case - false_pass) / seeds_per_case * 100.0, 1),
            "mean_oos_net_exp_pct": round(float(np.mean(oos_exps)), 4) if oos_exps else None,
        }

    return {
        "name": "Adversarial Quant Illusion Rejection Suite",
        "seeds_per_case": seeds_per_case,
        "cases": out,
        "elapsed_s": round(time.time() - t0, 1),
    }


def main() -> None:
    t_all = time.time()
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database_isolation": "IN_MEMORY_SCRATCH_SQLITE_ONLY (0 production rows/trials/holdouts touched)",
        "gate_thresholds_modified": False,
        "control_1_optuna_shuffled_noise": run_control_1_optuna_on_shuffled_noise(n_runs=100, optuna_trials=6),
        "control_2_thousand_nulls": run_control_2_thousand_nulls(),
        "control_3_planted_edge_power_curve": run_control_3_planted_edge_power_curve(seeds_per_level=25),
        "control_4_adversarial_illusions": run_control_4_adversarial_illusions(seeds_per_case=20),
        "total_elapsed_s": round(time.time() - t_all, 1),
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
