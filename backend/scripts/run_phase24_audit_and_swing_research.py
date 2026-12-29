"""Phase 2.4 — Complete Strategy Classification Audit, Independent-Episode Audit, WATCH Placebo Reconciliation,
10.5-Year Breadth Washout & Turn-of-Month Study, and 10/20/40/60D Equity Swing Longer-Horizon Research.

STRICT SCIENTIFIC & GOVERNANCE SAFEGUARDS:
- Strictly PRE-HOLDOUT ONLY:
  - INDEX_FNO, EQUITY_SWING, NSE_SWING_ENGINE: `<= 2026-06-30` (ZERO access to `>= 2026-07-01` sealed holdout!)
  - MULTIBAGGER: `<= 2026-12-23` (ZERO access to `>= 2026-12-24` sealed holdout!)
- Uses real PostgreSQL PIT data including DELISTED NSE Mainboard stocks (`mb_daily_prices`, `mb_pit_financials`, `nse_swing_daily_delivery`).
- Uses exact `ResearchCostEngine` (`ZERODHA` CNC, `UPSTOX` CNC, and `COST_2X` stress) with T+1 open execution.
- Applies Benjamini-Hochberg FDR and Deflated Sharpe Ratio (DSR) across all new trials honestly.
"""
from __future__ import annotations

import bisect
import json
import math
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats as scipy_stats
from sqlalchemy import text

from app.research_factory.cost_model import ResearchCostEngine
from app.services.swing.strategies import SWING_STRATEGIES_40
from app.storage.database import SessionLocal
from app.strategy_evolution.scorecard_audit import (
    STRATEGY_CLASSIFICATION_STATES,
    audit_independent_episodes,
    classify_strategy_state,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EVO_ARTIFACT_DIR = REPO_ROOT / "artifacts" / "evolution"
OUT_JSON = EVO_ARTIFACT_DIR / "PHASE24_AUDIT_AND_SWING_RESEARCH.json"

SWING_SEALED_CUTOFF = date(2026, 6, 30)  # STRICT: NEVER touch >= 2026-07-01!
IS_END_10Y = date(2022, 12, 31)
OOS_START_10Y = date(2023, 1, 1)


def _benjamini_hochberg_q(p_values: list[float]) -> list[float]:
    m = len(p_values)
    if m == 0:
        return []
    order = np.argsort(p_values)
    qs = np.ones(m, dtype=float)
    running_min = 1.0
    for rank_rev in range(m - 1, -1, -1):
        idx = int(order[rank_rev])
        rank = rank_rev + 1
        q = min(running_min, float(p_values[idx]) * m / rank)
        running_min = q
        qs[idx] = min(1.0, max(0.0, q))
    return [round(float(x), 4) for x in qs]


def _deflated_sharpe_ratio(returns: np.ndarray, n_trials: int, trades_per_year: float) -> float:
    """Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio probability."""
    n = len(returns)
    if n < 10:
        return 0.0
    sd = float(np.std(returns, ddof=1))
    if sd < 1e-12:
        return 0.0
    sr = float(np.mean(returns)) / sd
    skew = float(scipy_stats.skew(returns)) if n >= 15 else 0.0
    kurt = float(scipy_stats.kurtosis(returns, fisher=False)) if n >= 15 else 3.0
    # Expected max SR under null across n_trials
    gamma = 0.5772156649
    nt = max(2, int(n_trials))
    sr0 = math.sqrt(1.0 / max(1, n - 1)) * (
        (1.0 - gamma) * float(scipy_stats.norm.ppf(1.0 - 1.0 / nt))
        + gamma * float(scipy_stats.norm.ppf(1.0 - 1.0 / (nt * math.e)))
    )
    denom_var = max(1e-9, (1.0 - skew * sr + ((kurt - 1.0) / 4.0) * (sr ** 2)) / max(1, n - 1))
    z = (sr - sr0) / math.sqrt(denom_var)
    return round(float(scipy_stats.norm.cdf(z)), 4)


def _newey_west_t(returns: np.ndarray, max_lag: int | None = None) -> tuple[float, float]:
    """HAC Newey-West t-statistic & two-sided p-value for serially correlated/overlapping trades."""
    n = len(returns)
    if n < 5:
        return 0.0, 1.0
    mu = float(np.mean(returns))
    e = returns - mu
    lag = max_lag if max_lag is not None else max(1, int(math.floor(4.0 * ((n / 100.0) ** (2.0 / 9.0)))))
    lag = min(lag, n - 2)
    gamma0 = float(np.dot(e, e)) / n
    lrv = gamma0
    for l in range(1, lag + 1):
        w = 1.0 - l / (lag + 1.0)
        gl = float(np.dot(e[l:], e[:-l])) / n
        lrv += 2.0 * w * gl
    se = math.sqrt(max(1e-12, lrv / n))
    t = mu / se
    p = float(2.0 * (1.0 - scipy_stats.t.cdf(abs(t), df=max(1, n - 1))))
    return round(float(t), 3), round(float(p), 5)


# =============================================================================
# PARTS 1, 2 & 3: STRATEGY CLASSIFICATION, EPISODE AUDIT, PLACEBO RECONCILIATION
# =============================================================================
def run_parts_1_to_3_db_audits() -> dict[str, Any]:
    t0 = time.perf_counter()
    print("=== [Part 1-3] Running Strategy Classification, Episode Audit & WATCH Placebo Reconciliation ===", flush=True)
    with SessionLocal() as s:
        # 1. Load all clean trades from evo_trade_memory
        tm_rows = s.execute(
            text("""
                SELECT domain, strategy_key, symbol, entry_date, exit_date, net_return_pct,
                       gross_pnl_inr, charges_and_slippage_inr, net_pnl_inr, quantity, exit_reason, outcome_label
                FROM evo_trade_memory
                ORDER BY domain, strategy_key, entry_date
            """)
        ).fetchall()

        by_dom_strat: dict[tuple[str, str], list[Any]] = defaultdict(list)
        for r in tm_rows:
            by_dom_strat[(r[0], r[1])].append(r)

        # 2. Load skip counts per (domain, strategy_key)
        skips_by_dom_strat: dict[tuple[str, str], int] = {}
        for d, sk, cnt in s.execute(
            text("SELECT domain, strategy_key, COUNT(*) FROM evo_signal_skips_memory GROUP BY domain, strategy_key")
        ).fetchall():
            skips_by_dom_strat[(d, sk)] = int(cnt)

        # 3. Attribution coverage audit
        attr_counts = {
            d: int(c)
            for d, c in s.execute(text("SELECT domain, COUNT(*) FROM evo_failure_attributions GROUP BY domain")).fetchall()
        }
        trade_counts = {
            d: int(c)
            for d, c in s.execute(text("SELECT domain, COUNT(*) FROM evo_trade_memory GROUP BY domain")).fetchall()
        }
        attribution_coverage = {}
        for dom, tot in sorted(trade_counts.items()):
            att = attr_counts.get(dom, 0)
            attribution_coverage[dom] = {
                "clean_trades": tot,
                "attributed_trades": att,
                "unattributed_older_trades": max(0, tot - att),
                "coverage_pct": round(att / max(1, tot) * 100.0, 2),
                "reason": (
                    "100% covered."
                    if att >= tot
                    else "Capped at most recent 4,000 trades per domain by `run_attribution_and_hypotheses()` `.limit(4000)`."
                ),
            }

        # 4. Registered strategies in INDEX_FNO (strategies table)
        fno_registered = s.execute(text("SELECT id, name, strategy_type FROM strategies ORDER BY id")).fetchall()

        # 5. Backtest runs quarantine / holdout counts for zero-trade F&O strategies
        fno_run_stats = {
            r[0]: {"runs": int(r[1]), "sum_trades": int(r[2] or 0)}
            for r in s.execute(text("SELECT strategy_id, COUNT(*), COALESCE(SUM(total_trades), 0) FROM backtest_runs GROUP BY strategy_id")).fetchall()
        }

        # 6. WATCH strategies from rf_experiment_registry & rf_global_ledger
        watch_rf_rows = s.execute(
            text("""
                SELECT experiment_id, title, strategy_family, broker_profile, holding_horizon_days,
                       total_trades, win_rate_pct, gross_expectancy_pct, total_cost_drag_pct,
                       net_expectancy_pct, net_profit_factor, max_drawdown_pct,
                       placebo_matched_net_pct, excess_vs_placebo_net_pct,
                       newey_west_t, newey_west_p, oos_to_is_ratio, cost_2x_expectancy_pct,
                       start_date, end_date, gate_verdict, config_json, metrics_json, cost_decomposition_json
                FROM rf_experiment_registry
                WHERE experiment_id IN (
                    'd351619ad7b24de9a2d543b3694721c9',
                    '5739a532e09d41579e68c804d6a81fc5',
                    'e48fee6bb46547fe831be64f8c0a8dc7',
                    '1cbef7c998d646ddad996300b8d5a8aa',
                    'ab2060242783452884d44a35163a6de7',
                    '03205f28314f475d965181f47820cbe7',
                    '3474197f4b1246e692fe8745b71e3fe3',
                    'ce8956f95cf94fb7a4dccbd8c48e98b7',
                    'ce2f32cf80e04ca38a9f5bc820349197'
                )
                ORDER BY created_at DESC
            """)
        ).fetchall()

        ledger_row = s.execute(
            text("SELECT total_trials_count, sealed_holdout_used_count, placebo_benchmarks_json, multi_seed_placebo_json FROM rf_global_ledger LIMIT 1")
        ).fetchone()

        # 7. Audit VOLUME_LIQUIDITY_SWEEP trades specifically
        vls_trades = s.execute(
            text("""
                SELECT symbol, entry_date, exit_date, actual_entry_price, actual_exit_price,
                       gross_pnl_inr, charges_and_slippage_inr, net_pnl_inr, net_return_pct, exit_reason
                FROM evo_trade_memory
                WHERE domain='EQUITY_SWING' AND strategy_key='VOLUME_LIQUIDITY_SWEEP'
                ORDER BY entry_date
            """)
        ).fetchall()

    # Build Complete Corrected Strategy Classification & Episode Audit across ALL 4 domains!
    WATCH_KEYS = {
        ("NSE_SWING_ENGINE", "RF_E26_BREADTH_WASHOUT"),
        ("NSE_SWING_ENGINE", "RF_E26_TURN_OF_MONTH"),
        ("NSE_SWING_ENGINE", "RF_E3_H1_VWAP_VARIANT_B"),
        ("MULTIBAGGER", "MB_V2_INFLECTION_LOCKED"),
    }

    classified_rows: list[dict[str, Any]] = []
    episode_audit_rows: list[dict[str, Any]] = []

    def _summarize_trades(dom: str, skey: str, rows: list[Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        dates = [r[3] for r in rows]
        syms = [str(r[2]) for r in rows]
        rets = [float(r[5]) for r in rows]
        ep_audit = audit_independent_episodes(dates=dates, symbols=syms, returns_pct=rets, gap_days=5)
        wins = [x for x in rets if x > 0]
        losses = [x for x in rets if x < 0]
        pf_pct = round(sum(wins) / max(1e-9, abs(sum(losses))), 3) if losses else (99.0 if wins else 0.0)
        metrics = {
            "n_clean_trades": len(rows),
            "avg_net_ret_pct": round(float(np.mean(rets)), 4),
            "median_net_ret_pct": round(float(np.median(rets)), 4),
            "win_rate_pct": round(len(wins) / max(1, len(rows)) * 100.0, 2),
            "pf_equal_size_pct": pf_pct,
            "unique_symbols": ep_audit["unique_instruments"],
            "unique_dates": ep_audit["unique_trading_dates"],
            "gap_5d_episodes": ep_audit["gap_5d_algorithm"]["episode_count"],
            "calendar_month_blocks": ep_audit["calendar_month_blocks"]["block_count"],
            "kish_neff": ep_audit["effective_sample_size_kish_neff"],
            "chaining_artifact": ep_audit["gap_5d_algorithm"]["weekday_chaining_artifact_detected"],
            "block_boot_95ci": [
                ep_audit["block_bootstrap_ci"].get("ci95_low_pct"),
                ep_audit["block_bootstrap_ci"].get("ci95_high_pct"),
            ],
            "cluster_robust_t": ep_audit["block_bootstrap_ci"].get("cluster_robust_t_stat"),
            "monthly_ew_t": ep_audit["block_bootstrap_ci"].get("monthly_block_ew_t_stat"),
            "confidence_grade": ep_audit["confidence_grade"],
        }
        return metrics, ep_audit

    # Domain 1: INDEX_FNO (all 30 registered + any extra keys in memory)
    fno_keys_seen = set()
    for st_id, st_name, st_type in fno_registered:
        fno_keys_seen.add(st_id)
        rows = by_dom_strat.get(("INDEX_FNO", st_id), [])
        n_skips = skips_by_dom_strat.get(("INDEX_FNO", st_id), 0)
        run_info = fno_run_stats.get(st_id, {"runs": 0, "sum_trades": 0})
        if rows:
            m, ep = _summarize_trades("INDEX_FNO", st_id, rows)
            episode_audit_rows.append({"domain": "INDEX_FNO", "strategy_key": st_id, "name": st_name, **ep})
            st_cls, reason = classify_strategy_state(
                n_clean_trades=len(rows),
                n_skips=n_skips,
                passed_strict_gates=False,
                is_watch_candidate=False,
                min_adequate_trades=30,
                min_independent_blocks=6,
                independent_blocks=ep["effective_independent_blocks"],
            )
        else:
            m = {"n_clean_trades": 0, "n_skips": n_skips, "total_backtest_runs": run_info["runs"], "raw_run_trades": run_info["sum_trades"]}
            # Distinguish BLOCKED (skips > 0 and 0 executed trades) vs QUARANTINED (had trades only in holdout) vs UNTESTED
            st_cls, reason = classify_strategy_state(
                n_clean_trades=0,
                n_skips=n_skips,
                n_quarantined_trades=run_info["sum_trades"] if run_info["sum_trades"] > 0 else 0,
            )
        classified_rows.append({
            "domain": "INDEX_FNO",
            "strategy_key": st_id,
            "name": st_name,
            "classification": st_cls,
            "previous_scorecard_label": "DROP",
            "reclassified": st_cls != "DROP",
            "reason": reason,
            "n_skips": n_skips,
            "metrics": m,
        })

    # Any extra INDEX_FNO keys in evo_trade_memory not in strategies table
    for (dom, skey), rows in sorted(by_dom_strat.items()):
        if dom == "INDEX_FNO" and skey not in fno_keys_seen:
            m, ep = _summarize_trades(dom, skey, rows)
            episode_audit_rows.append({"domain": dom, "strategy_key": skey, "name": skey, **ep})
            st_cls, reason = classify_strategy_state(
                n_clean_trades=len(rows),
                n_skips=skips_by_dom_strat.get((dom, skey), 0),
                independent_blocks=ep["effective_independent_blocks"],
            )
            classified_rows.append({
                "domain": dom, "strategy_key": skey, "name": skey,
                "classification": st_cls, "previous_scorecard_label": "DROP",
                "reclassified": st_cls != "DROP", "reason": reason,
                "n_skips": skips_by_dom_strat.get((dom, skey), 0), "metrics": m,
            })

    # Domain 2: EQUITY_SWING (all 40 registered strategies in SWING_STRATEGIES_40!)
    # Map legacy alias keys in evo_trade_memory back to canonical 40-registry keys!
    EQS_ALIAS_TO_CANON = {
        "SWING_VCP_BREAKOUT_V1": "BREAKOUT_VCP",
        "SWING_TREND_PULLBACK_V1": "MEAN_REV_OVERSOLD_PULLBACK",
        "SWING_DONCHIAN_BREAKOUT_V1": "BREAKOUT_DONCHIAN_20D",
        "SWING_RELATIVE_STRENGTH_V1": "MOMENTUM_RS_NIFTY500",
        "SWING_RSI2_MEAN_REVERSION_V1": "MEAN_REV_RSI2_CONNORS",
    }
    eqs_rows_by_canon: dict[str, list[Any]] = defaultdict(list)
    for (dom, skey), rows in by_dom_strat.items():
        if dom == "EQUITY_SWING":
            eqs_rows_by_canon[EQS_ALIAS_TO_CANON.get(skey, skey)].extend(rows)

    eqs_keys_seen = set()
    for skey, strat_obj in SWING_STRATEGIES_40.items():
        eqs_keys_seen.add(skey)
        rows = eqs_rows_by_canon.get(skey, [])
        role_val = strat_obj.role.value if hasattr(strat_obj, "role") else "ENTRY_STRATEGY"
        non_entry = role_val != "ENTRY_STRATEGY"
        if rows:
            m, ep = _summarize_trades("EQUITY_SWING", skey, rows)
            episode_audit_rows.append({"domain": "EQUITY_SWING", "strategy_key": skey, "name": strat_obj.name, **ep})
            st_cls, reason = classify_strategy_state(
                n_clean_trades=len(rows),
                min_adequate_trades=30,
                min_independent_blocks=6,
                independent_blocks=ep["effective_independent_blocks"],
            )
        else:
            m = {"n_clean_trades": 0, "role": role_val}
            st_cls, reason = classify_strategy_state(n_clean_trades=0, non_entry_role=non_entry)
        classified_rows.append({
            "domain": "EQUITY_SWING",
            "strategy_key": skey,
            "name": strat_obj.name,
            "role": role_val,
            "classification": st_cls,
            "previous_scorecard_label": "DROP",
            "reclassified": st_cls != "DROP",
            "reason": reason,
            "metrics": m,
        })

    # Domain 3: NSE_SWING_ENGINE (all strategy keys in evo_trade_memory)
    for (dom, skey), rows in sorted(by_dom_strat.items()):
        if dom != "NSE_SWING_ENGINE":
            continue
        m, ep = _summarize_trades(dom, skey, rows)
        episode_audit_rows.append({"domain": dom, "strategy_key": skey, "name": skey, **ep})
        is_w = (
            ("washout" in skey.lower() and "e26" in skey.lower())
            or ("turn" in skey.lower() and "e26" in skey.lower())
            or ("vwap" in skey.lower() and "variant_b" in skey.lower())
            or (dom, skey) in WATCH_KEYS
        )
        st_cls, reason = classify_strategy_state(
            n_clean_trades=len(rows),
            is_watch_candidate=is_w,
            min_adequate_trades=30,
            min_independent_blocks=6,
            independent_blocks=ep["effective_independent_blocks"],
        )
        classified_rows.append({
            "domain": dom,
            "strategy_key": skey,
            "name": skey,
            "classification": st_cls,
            "previous_scorecard_label": "WATCH" if is_w else "DROP",
            "reclassified": (st_cls != ("WATCH" if is_w else "DROP")),
            "reason": reason,
            "metrics": m,
        })

    # Domain 4: MULTIBAGGER
    for (dom, skey), rows in sorted(by_dom_strat.items()):
        if dom != "MULTIBAGGER":
            continue
        m, ep = _summarize_trades(dom, skey, rows)
        episode_audit_rows.append({"domain": dom, "strategy_key": skey, "name": skey, **ep})
        classified_rows.append({
            "domain": dom,
            "strategy_key": skey,
            "name": skey,
            "classification": "WATCH",
            "previous_scorecard_label": "WATCH",
            "reclassified": False,
            "reason": "Evaluated in strict Directive A 1,000-random-portfolio + MidSmallcap 400 TRI gate test.",
            "metrics": m,
        })

    # Classification Summary Matrix by Domain x State
    cls_matrix: dict[str, dict[str, int]] = {}
    for dom in ("INDEX_FNO", "EQUITY_SWING", "NSE_SWING_ENGINE", "MULTIBAGGER"):
        c = Counter(r["classification"] for r in classified_rows if r["domain"] == dom)
        cls_matrix[dom] = {st: int(c.get(st, 0)) for st in STRATEGY_CLASSIFICATION_STATES}
        cls_matrix[dom]["TOTAL"] = sum(c.values())

    # Exact Placebo & Benchmark Reconciliation for all WATCH rows
    placebo_multi = json.loads(ledger_row[3] or "{}") if ledger_row and ledger_row[3] else {}
    placebo_20seed_summary = {}
    for k, v in placebo_multi.items():
        if isinstance(v, dict) and "by_horizon" in v:
            h5 = v["by_horizon"].get("5D", {})
            placebo_20seed_summary[k] = {
                "broker": v.get("broker_profile"),
                "5D_gross_pct": h5.get("gross_expectancy_pct"),
                "5D_cost_pct": h5.get("avg_cost_per_trade_pct"),
                "5D_net_pct": h5.get("net_expectancy_pct"),
                "5D_avg_trades": h5.get("avg_trades"),
            }

    watch_reconciliation = []
    for r in watch_rf_rows:
        gross = float(r[7]) if r[7] is not None else None
        net = float(r[9]) if r[9] is not None else None
        plac = float(r[12]) if r[12] is not None else None
        exc = float(r[13]) if r[13] is not None else None
        per_trade_cost = round(gross - net, 4) if (gross is not None and net is not None) else None
        recomputed_exc = round(net - plac, 4) if (net is not None and plac is not None) else None
        arith_diff = round(abs(recomputed_exc - exc), 6) if (recomputed_exc is not None and exc is not None) else None
        cfg = json.loads(r[21] or "{}") if r[21] else {}
        mets = json.loads(r[22] or "{}") if r[22] else {}
        watch_reconciliation.append({
            "experiment_id": r[0],
            "title": r[1],
            "family": r[2],
            "broker": r[3],
            "horizon_days": r[4],
            "date_window": f"{r[18]}..{r[19]}",
            "trades": r[5],
            "win_rate_pct": r[6],
            "gross_expectancy_pct": gross,
            "implied_cost_per_trade_pct": per_trade_cost,
            "cumulative_equity_cost_drag_pct": r[8],
            "net_expectancy_pct": net,
            "matched_placebo_net_pct": plac,
            "reported_excess_vs_placebo_pct": exc,
            "recomputed_net_minus_placebo_pct": recomputed_exc,
            "reconciliation_error_pct": arith_diff,
            "newey_west_t": r[14],
            "newey_west_p": r[15],
            "oos_to_is_ratio": r[16],
            "cost_2x_net_pct": r[17],
            "gate_verdict": r[20],
            "risk_envelope_note": (
                "RiskEnv V1 (-4% stop / +6.5% target / max 3 concurrent positions / 0.5% risk cap) — matched placebo uses IDENTICAL RiskEnv V1 & broker!"
                if "RiskEnv" in str(r[1])
                else "Un-stopped fixed-horizon 5D placebo (-0.3222% Zerodha / -0.493% Upstox 20-seed random open->5D close)."
            ),
            "config_keys_sample": {k: cfg[k] for k in list(cfg.keys())[:8]} if isinstance(cfg, dict) else {},
            "placebo_meta": {k: mets[k] for k in ("placebo_p_value", "placebo_seeds", "universe_size", "max_positions") if k in mets} if isinstance(mets, dict) else {},
        })

    # Volume Liquidity Sweep forensic audit
    vls_audit = {
        "n_trades": len(vls_trades),
        "avg_net_ret_pct": round(float(np.mean([float(x[8]) for x in vls_trades])), 3) if vls_trades else None,
        "median_net_ret_pct": round(float(np.median([float(x[8]) for x in vls_trades])), 3) if vls_trades else None,
        "exit_reason_counts": dict(Counter(str(x[9]) for x in vls_trades)),
        "unique_symbols": len({x[0] for x in vls_trades}),
        "date_range": f"{vls_trades[0][1]}..{vls_trades[-1][1]}" if vls_trades else None,
        "worst_5_trades": [
            {"symbol": x[0], "entry": str(x[1]), "exit": str(x[2]), "net_ret_pct": round(float(x[8]), 2), "reason": x[9]}
            for x in sorted(vls_trades, key=lambda r: float(r[8]))[:5]
        ],
    }

    print(f"  [Part 1-3] Done in {time.perf_counter()-t0:.1f}s | Classified {len(classified_rows)} strategies, audited {len(episode_audit_rows)} episode series.", flush=True)
    return {
        "classification_matrix": cls_matrix,
        "classified_strategies": classified_rows,
        "attribution_coverage": attribution_coverage,
        "episode_audit": episode_audit_rows,
        "watch_placebo_reconciliation": {
            "unstopped_20seed_placebo_baselines": placebo_20seed_summary,
            "reconciled_watch_experiments": watch_reconciliation,
        },
        "volume_liquidity_sweep_audit": vls_audit,
    }


# =============================================================================
# PARTS 5 & 6: 10.5-YEAR BREADTH WASHOUT, TURN-OF-MONTH & 10/20/40/60D SWING LAB
# =============================================================================
def run_parts_5_and_6_10y_swing_research() -> dict[str, Any]:
    t0 = time.perf_counter()
    print("\n=== [Part 5-6] Loading 10.5-Year Pre-Holdout NSE Mainboard History (2015-01-01..2026-06-30, incl. Delisted) ===", flush=True)
    with SessionLocal() as s:
        # Load ALL Mainboard companies (ACTIVE + DELISTED)
        cos = s.execute(
            text("SELECT company_id, current_symbol, status, series FROM mb_company_master WHERE listing_segment='MAINBOARD'")
        ).fetchall()
        co_sym = {r[0]: r[1] for r in cos}
        co_status = {r[0]: r[2] for r in cos}
        co_series = {r[0]: r[3] for r in cos}

        # Load Nifty 500 calendar strictly <= 2026-06-30
        n5_rows = s.execute(
            text("""
                SELECT trade_date, open, high, low, close
                FROM mb_daily_prices
                WHERE company_id='INDEX:NIFTY500' AND trade_date >= '2015-01-01' AND trade_date <= '2026-06-30'
                ORDER BY trade_date
            """)
        ).fetchall()
        cal_dates = [r[0] for r in n5_rows]
        n5_close = np.array([float(r[4]) for r in n5_rows], dtype=float)
        date_to_idx = {d: i for i, d in enumerate(cal_dates)}
        n_days = len(cal_dates)

        # Load all Mainboard daily OHLCV bars strictly <= 2026-06-30 via fast raw DBAPI cursor (no unneeded ORDER BY!)
        raw_cur = s.connection().connection.cursor()
        raw_cur.execute("""
            SELECT p.company_id, p.trade_date, p.open, p.high, p.low, p.close, p.volume
            FROM mb_daily_prices p
            JOIN mb_company_master m ON m.company_id = p.company_id
            WHERE m.listing_segment = 'MAINBOARD'
              AND p.trade_date >= '2015-01-01'
              AND p.trade_date <= '2026-06-30'
              AND p.close > 0
        """)
        bar_rows = raw_cur.fetchall()
        raw_cur.close()

        # Load PIT Financials strictly broadcast_date <= 2026-06-30 for Fundamental Inflection & PEAD!
        fin_rows = s.execute(
            text("""
                SELECT company_id, period_end_date, broadcast_date, frequency, statement_type,
                       revenue_cr, pat_cr, operating_profit_cr
                FROM mb_pit_financials
                WHERE broadcast_date >= '2015-01-01' AND broadcast_date <= '2026-06-30'
                  AND frequency = 'QUARTERLY'
                ORDER BY company_id, period_end_date, broadcast_date
            """)
        ).fetchall()

        # Load real NSE delivery data (2023-11-10..2026-06-30, strictly pre-holdout!)
        deliv_rows = s.execute(
            text("""
                SELECT i.trading_symbol, d.trade_date, d.delivery_pct, d.deliverable_quantity
                FROM nse_swing_daily_delivery d
                JOIN nse_swing_instruments i ON i.id = d.instrument_id
                WHERE d.trade_date >= '2023-11-10' AND d.trade_date <= '2026-06-30'
                  AND d.delivery_pct IS NOT NULL
            """)
        ).fetchall()

    print(f"  Loaded {len(bar_rows):,} daily bars across {n_days} sessions ({cal_dates[0]}..{cal_dates[-1]}), "
          f"{len(fin_rows):,} PIT quarterly financials, {len(deliv_rows):,} delivery rows in {time.perf_counter()-t0:.1f}s", flush=True)

    # Pack into dense float32 matrices [N_STOCKS x N_DAYS] for blazing-fast vectorized backtesting!
    by_cid_bars: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    for cid, td, op, hi, lo, cl, vol in bar_rows:
        di = date_to_idx.get(td)
        if di is not None:
            o = float(op) if (op is not None and float(op) > 0) else float(cl)
            h = float(hi) if (hi is not None and float(hi) > 0) else float(cl)
            l = float(lo) if (lo is not None and float(lo) > 0) else float(cl)
            by_cid_bars[cid].append((di, o, h, l, float(cl), float(vol or 0)))

    # Keep stocks with >= 60 bars (includes active AND delisted stocks that traded >= 3 months!)
    cids = sorted([c for c, lst in by_cid_bars.items() if len(lst) >= 60])
    cid_to_row = {c: i for i, c in enumerate(cids)}
    sym_to_row = {co_sym[c]: i for i, c in enumerate(cids) if c in co_sym}
    n_st = len(cids)
    n_delisted_in_panel = sum(1 for c in cids if co_status.get(c) != "ACTIVE")

    O = np.full((n_st, n_days), np.nan, dtype=np.float32)
    H = np.full((n_st, n_days), np.nan, dtype=np.float32)
    L = np.full((n_st, n_days), np.nan, dtype=np.float32)
    C = np.full((n_st, n_days), np.nan, dtype=np.float32)
    V = np.full((n_st, n_days), 0.0, dtype=np.float32)
    last_bar_idx = np.zeros(n_st, dtype=np.int32)

    for si, cid in enumerate(cids):
        lst = by_cid_bars[cid]
        for di, o, h, l, cl, vo in lst:
            O[si, di] = o
            H[si, di] = h
            L[si, di] = l
            C[si, di] = cl
            V[si, di] = vo
            if di > last_bar_idx[si]:
                last_bar_idx[si] = di

    # Map delivery % into [n_st x n_days]
    DELIV = np.full((n_st, n_days), np.nan, dtype=np.float32)
    for sym, td, dpct, _ in deliv_rows:
        si = sym_to_row.get(sym)
        di = date_to_idx.get(td)
        if si is not None and di is not None:
            DELIV[si, di] = float(dpct)

    # Pre-compute rolling helpers strictly causal (using <= t ONLY!)
    # Turnover in Cr = C * V / 1e7
    TV = np.where(np.isfinite(C), (C * V) / 1e7, 0.0).astype(np.float32)

    def _rolling_mean_2d(mat: np.ndarray, win: int) -> np.ndarray:
        valid = np.isfinite(mat).astype(np.float32)
        filled = np.where(np.isfinite(mat), mat, 0.0).astype(np.float64)
        cs_v = np.cumsum(filled, axis=1)
        cs_c = np.cumsum(valid.astype(np.float64), axis=1)
        out_v = cs_v.copy()
        out_c = cs_c.copy()
        out_v[:, win:] = cs_v[:, win:] - cs_v[:, :-win]
        out_c[:, win:] = cs_c[:, win:] - cs_c[:, :-win]
        with np.errstate(divide="ignore", invalid="ignore"):
            res = np.where(out_c >= max(1, int(win * 0.75)), out_v / out_c, np.nan)
        return res.astype(np.float32)

    t1 = time.perf_counter()
    SMA20 = _rolling_mean_2d(C, 20)
    SMA50 = _rolling_mean_2d(C, 50)
    SMA100 = _rolling_mean_2d(C, 100)
    SMA200 = _rolling_mean_2d(C, 200)
    TV60 = _rolling_mean_2d(np.where(np.isfinite(C), TV, np.nan), 60)
    VOL20 = _rolling_mean_2d(np.where(np.isfinite(C), V, np.nan), 20)

    # True Range / High-Low 20D & 60D range + 60D High
    HI20 = np.full_like(C, np.nan)
    LO20 = np.full_like(C, np.nan)
    HI60 = np.full_like(C, np.nan)
    LO60 = np.full_like(C, np.nan)
    # Fast vectorized stride tricks for rolling max/min on valid prices
    C_hi = np.where(np.isfinite(H), H, -1.0)
    C_lo = np.where(np.isfinite(L), L, 1e12)
    from numpy.lib.stride_tricks import sliding_window_view
    w20_hi = sliding_window_view(C_hi, 20, axis=1).max(axis=2)
    w20_lo = sliding_window_view(C_lo, 20, axis=1).min(axis=2)
    HI20[:, 19:] = np.where(w20_hi > 0, w20_hi, np.nan)
    LO20[:, 19:] = np.where(w20_lo < 1e11, w20_lo, np.nan)
    w60_hi = sliding_window_view(C_hi, 60, axis=1).max(axis=2)
    w60_lo = sliding_window_view(C_lo, 60, axis=1).min(axis=2)
    HI60[:, 59:] = np.where(w60_hi > 0, w60_hi, np.nan)
    LO60[:, 59:] = np.where(w60_lo < 1e11, w60_lo, np.nan)

    # Returns strictly causal (close[t] / close[t-k] - 1)
    def _ret_k(mat: np.ndarray, k: int) -> np.ndarray:
        out = np.full_like(mat, np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            out[:, k:] = (mat[:, k:] / mat[:, :-k] - 1.0) * 100.0
        return out

    RET5 = _ret_k(C, 5)
    RET20 = _ret_k(C, 20)
    RET60 = _ret_k(C, 60)
    RET120 = _ret_k(C, 120)
    RET120_SKIP5 = np.full_like(C, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        RET120_SKIP5[:, 120:] = (C[:, 115:-5] / C[:, :-120] - 1.0) * 100.0

    # Nifty 500 causal SMA200, 20D & 60D return, and daily Regime (BULL / SIDEWAYS / BEAR)
    n5_sma200 = np.full(n_days, np.nan)
    for i in range(199, n_days):
        n5_sma200[i] = float(np.mean(n5_close[i - 199 : i + 1]))
    n5_ret20 = np.full(n_days, np.nan)
    n5_ret60 = np.full(n_days, np.nan)
    n5_ret20[20:] = (n5_close[20:] / n5_close[:-20] - 1.0) * 100.0
    n5_ret60[60:] = (n5_close[60:] / n5_close[:-60] - 1.0) * 100.0

    regime_by_day = ["SIDEWAYS"] * n_days
    for i in range(200, n_days):
        if n5_close[i] > n5_sma200[i] and n5_ret60[i] > 3.0:
            regime_by_day[i] = "BULL"
        elif n5_close[i] < n5_sma200[i] and n5_ret60[i] < -3.0:
            regime_by_day[i] = "BEAR"
        else:
            regime_by_day[i] = "SIDEWAYS"

    # Build PIT dynamic Top-100 (Large-Cap), Top-250 (Large+Midcap), and Top-500 Liquid masks per day `t` (>= 2016-01-01)
    # Using ONLY trailing 60D average rupee turnover (`TV60[:, t] >= 5.0 Cr` & `C[:, t] >= 20.0`) — ZERO survivorship bias!
    start_idx_2016 = bisect.bisect_left(cal_dates, date(2016, 1, 1))
    breadth_20d = np.full(n_days, np.nan, dtype=float)
    top100_by_day: dict[int, np.ndarray] = {}
    top250_by_day: dict[int, np.ndarray] = {}

    for t in range(start_idx_2016, n_days):
        elig = np.where(np.isfinite(C[:, t]) & (C[:, t] >= 20.0) & np.isfinite(TV60[:, t]) & (TV60[:, t] >= 2.0))[0]
        if len(elig) < 50:
            continue
        order = elig[np.argsort(-TV60[elig, t])]
        top500 = order[: min(500, len(order))]
        top250 = order[: min(250, len(order))]
        top100 = order[: min(100, len(order))]
        # Enforce >= 5 Cr/day liquidity for tradeable Top-250/Top-100
        top250 = top250[TV60[top250, t] >= 5.0]
        top100 = top100[TV60[top100, t] >= 10.0]
        top250_by_day[t] = top250
        top100_by_day[t] = top100
        valid_sma = np.isfinite(SMA20[top500, t])
        if np.sum(valid_sma) >= 50:
            breadth_20d[t] = float(np.mean(C[top500[valid_sma], t] > SMA20[top500[valid_sma], t]) * 100.0)

    # Pre-build PIT Quarterly Fundamental Inflection & PEAD triggers mapped to (si, di)!
    # Strictly `broadcast_date <= cal_dates[di]`!
    pit_fin_by_cid: dict[str, list[tuple[date, date, float | None, float | None, float | None]]] = defaultdict(list)
    for cid, ped, bd, freq, stype, rev, pat, op in fin_rows:
        if cid in cid_to_row:
            pit_fin_by_cid[cid].append((ped, bd, float(rev) if rev is not None else None, float(pat) if pat is not None else None, float(op) if op is not None else None))

    # Build sparse matrices:
    # `FUND_INFLECT[si, t]` = True if latest known quarter <= t has Rev YoY >= 18% AND (PAT YoY >= 25% or OPM +200bps)
    # `PEAD_TRIGGER[si, t]` = True if a quarter was broadcast within [t-1, t] with PAT YoY >= 25% & Rev YoY >= 12%
    FUND_INFLECT = np.zeros((n_st, n_days), dtype=bool)
    PEAD_TRIGGER = np.zeros((n_st, n_days), dtype=bool)
    for cid, rows_f in pit_fin_by_cid.items():
        si = cid_to_row[cid]
        # Deduplicate per period_end_date keeping earliest broadcast_date (first public filing)
        dedup_map: dict[date, tuple[date, date, float | None, float | None, float | None]] = {}
        for rec in rows_f:
            if rec[0] not in dedup_map or rec[1] < dedup_map[rec[0]][1]:
                dedup_map[rec[0]] = rec
        q_list = sorted(dedup_map.values(), key=lambda x: x[0])
        for qi, (ped, bd, rev, pat, op) in enumerate(q_list):
            prev = next((p for p in reversed(q_list[:qi]) if 320 <= (ped - p[0]).days <= 410), None)
            if not prev:
                continue
            _, _, p_rev, p_pat, p_op = prev
            rev_yoy = ((rev / p_rev) - 1.0) * 100.0 if (rev and p_rev and p_rev > 5.0) else None
            pat_yoy = ((pat / p_pat) - 1.0) * 100.0 if (pat is not None and p_pat is not None and p_pat > 2.0) else None
            opm_bps = None
            if op is not None and p_op is not None and rev and p_rev and rev > 5.0 and p_rev > 5.0:
                opm_bps = ((op / rev) - (p_op / p_rev)) * 10000.0
            is_inf = bool(
                rev_yoy is not None and rev_yoy >= 18.0
                and ((pat_yoy is not None and pat_yoy >= 25.0) or (opm_bps is not None and opm_bps >= 200.0))
            )
            is_pead = bool(
                rev_yoy is not None and rev_yoy >= 12.0
                and pat_yoy is not None and pat_yoy >= 25.0
            )
            di_bd = bisect.bisect_left(cal_dates, bd)
            if di_bd < n_days:
                if is_inf:
                    # Active for next 60 trading days until next quarter
                    FUND_INFLECT[si, di_bd : min(n_days, di_bd + 65)] = True
                if is_pead:
                    PEAD_TRIGGER[si, di_bd : min(n_days, di_bd + 2)] = True

    print(f"  Built vectorized 10.5Y panel ({n_st} stocks incl. {n_delisted_in_panel} delisted x {n_days} sessions) in {time.perf_counter()-t1:.1f}s", flush=True)

    # Cost Engines (exact `ResearchCostEngine`!)
    cost_z = ResearchCostEngine(broker_profile="ZERODHA", settlement_mode="CNC_DELIVERY", cost_multiplier=1.0, slippage_multiplier=1.0)
    cost_u = ResearchCostEngine(broker_profile="UPSTOX", settlement_mode="CNC_DELIVERY", cost_multiplier=1.0, slippage_multiplier=1.0)
    cost_z2 = ResearchCostEngine(broker_profile="ZERODHA", settlement_mode="CNC_DELIVERY", cost_multiplier=2.0, slippage_multiplier=2.0)

    SLOT_NOTIONAL = 100_000.0

    def _simulate_strategy_trades(
        *,
        name: str,
        family: str,
        horizon: int,
        signal_days_and_picks: list[tuple[int, list[int]]],  # [(signal_day_idx, [stock_row_idxs sorted by priority])]
        max_positions: int = 10,
        stop_loss_pct: float | None = None,
        trail_trigger_pct: float | None = None,
        trail_drop_pct: float | None = None,
        liquidity_bucket: str = "MID_CAP",
        pool_by_day_for_placebo: dict[int, np.ndarray] | None = None,
        n_placebo_seeds: int = 20,
        seed_base: int = 202601,
    ) -> dict[str, Any]:
        """Strictly causal T+1 open -> T+1+H close (or stop/delisting exit) portfolio simulator with Zerodha, Upstox, Costx2 & 20-seed matched placebo!"""
        # Open positions: list of dicts {si, entry_di, exit_di_target, entry_px, stop_px, peak_px, liq_bucket}
        open_pos: list[dict[str, Any]] = []
        sig_map = {t: picks for t, picks in signal_days_and_picks}
        trades: list[dict[str, Any]] = []

        # Helper to simulate one trade exit given (si, entry_di, horizon, stop/trail)
        def _resolve_trade(si: int, entry_di: int) -> tuple[int, float, float, str] | None:
            if entry_di >= n_days - 1:
                return None
            ep = float(O[si, entry_di]) if np.isfinite(O[si, entry_di]) and O[si, entry_di] > 0 else float(C[si, entry_di])
            if not np.isfinite(ep) or ep <= 0:
                return None
            tgt_di = min(n_days - 1, entry_di + horizon)
            lb = int(last_bar_idx[si])
            peak = ep
            stop_p = ep * (1.0 - stop_loss_pct / 100.0) if stop_loss_pct else None
            for d in range(entry_di, min(tgt_di, lb) + 1):
                if not np.isfinite(C[si, d]):
                    continue
                if d > entry_di and stop_p is not None and np.isfinite(L[si, d]) and float(L[si, d]) <= stop_p:
                    # Realistic gap-through-stop fill: min(open, stop_p)
                    op_d = float(O[si, d]) if np.isfinite(O[si, d]) and O[si, d] > 0 else float(C[si, d])
                    xp = min(op_d, stop_p)
                    return d, ep, max(0.05, xp), "STOP_LOSS"
                if float(H[si, d]) > peak:
                    peak = float(H[si, d])
                if trail_trigger_pct and trail_drop_pct and peak >= ep * (1.0 + trail_trigger_pct / 100.0):
                    tr_stop = peak * (1.0 - trail_drop_pct / 100.0)
                    if d > entry_di and np.isfinite(L[si, d]) and float(L[si, d]) <= tr_stop:
                        op_d = float(O[si, d]) if np.isfinite(O[si, d]) and O[si, d] > 0 else float(C[si, d])
                        xp = min(op_d, tr_stop)
                        return d, ep, max(0.05, xp), "TRAILING_STOP"
            if lb < tgt_di:
                # Delisted during hold: exit at last traded close!
                xp = float(C[si, lb]) if np.isfinite(C[si, lb]) else ep
                return lb, ep, max(0.05, xp), "EXIT_DELISTED"
            # Normal time exit at tgt_di close (back up to latest valid close <= tgt_di if holiday/halt)
            xd = tgt_di
            while xd > entry_di and not np.isfinite(C[si, xd]):
                xd -= 1
            xp = float(C[si, xd]) if np.isfinite(C[si, xd]) else ep
            return xd, ep, max(0.05, xp), "TIME_EXIT"

        # Walk chronologically through signal days respecting max_positions cap!
        active_exits: list[tuple[int, int]] = []  # (exit_di, si)
        entry_schedule: list[tuple[int, int, int]] = []  # (sig_day, entry_di, n_opened) for EXACT matched random placebo!

        for sig_t in sorted(sig_map.keys()):
            entry_di = sig_t + 1
            if entry_di >= n_days - 1:
                continue
            # Clear positions exited strictly before entry_di
            active_exits = [(ex_d, s_i) for ex_d, s_i in active_exits if ex_d >= entry_di]
            open_sis = {s_i for _, s_i in active_exits}
            slots_free = max_positions - len(active_exits)
            if slots_free <= 0:
                continue
            opened_today = 0
            for si in sig_map[sig_t]:
                if slots_free <= 0:
                    break
                if si in open_sis:
                    continue
                res = _resolve_trade(si, entry_di)
                if not res:
                    continue
                xd, ep, xp, xreason = res
                qty = max(1, int(SLOT_NOTIONAL // ep))
                d_in, d_out = cal_dates[entry_di], cal_dates[xd]
                rz = cost_z.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket=liquidity_bucket)
                ru = cost_u.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket=liquidity_bucket)
                rz2 = cost_z2.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket=liquidity_bucket)
                trades.append({
                    "si": si,
                    "symbol": co_sym.get(cids[si], cids[si]),
                    "sig_di": sig_t,
                    "entry_date": d_in,
                    "exit_date": d_out,
                    "regime": regime_by_day[sig_t],
                    "gross_ret_pct": rz.gross_ret_pct,
                    "net_z_pct": rz.net_ret_pct,
                    "net_u_pct": ru.net_ret_pct,
                    "net_z2_pct": rz2.net_ret_pct,
                    "cost_z_pct": rz.total_cost_pct,
                    "cost_u_pct": ru.total_cost_pct,
                    "exit_reason": xreason,
                    "is_oos": d_in >= OOS_START_10Y,
                })
                active_exits.append((xd, si))
                open_sis.add(si)
                slots_free -= 1
                opened_today += 1
            if opened_today > 0:
                entry_schedule.append((sig_t, entry_di, opened_today))

        if not trades:
            return {"name": name, "family": family, "horizon": horizon, "trades": 0, "status": "NO_TRADES"}

        gross_arr = np.array([t["gross_ret_pct"] for t in trades], dtype=float)
        z_arr = np.array([t["net_z_pct"] for t in trades], dtype=float)
        u_arr = np.array([t["net_u_pct"] for t in trades], dtype=float)
        z2_arr = np.array([t["net_z2_pct"] for t in trades], dtype=float)

        is_z = np.array([t["net_z_pct"] for t in trades if not t["is_oos"]], dtype=float)
        oos_z = np.array([t["net_z_pct"] for t in trades if t["is_oos"]], dtype=float)
        oos_u = np.array([t["net_u_pct"] for t in trades if t["is_oos"]], dtype=float)
        oos_z2 = np.array([t["net_z2_pct"] for t in trades if t["is_oos"]], dtype=float)

        # Matched 20-seed random-entry placebo on EXACT SAME entry dates, slot counts, horizon, stops & universe!
        plac_z_means = []
        plac_u_means = []
        plac_oos_z_means = []
        if pool_by_day_for_placebo is not None and entry_schedule:
            rng = np.random.default_rng(seed_base)
            for _ in range(n_placebo_seeds):
                p_z, p_u, p_oz = [], [], []
                for sig_t, entry_di, k_open in entry_schedule:
                    pool = pool_by_day_for_placebo.get(sig_t)
                    if pool is None or len(pool) == 0:
                        continue
                    picks = rng.choice(pool, size=min(k_open, len(pool)), replace=False)
                    for si in picks:
                        res = _resolve_trade(int(si), entry_di)
                        if not res:
                            continue
                        xd, ep, xp, _ = res
                        qty = max(1, int(SLOT_NOTIONAL // ep))
                        d_in, d_out = cal_dates[entry_di], cal_dates[xd]
                        rz = cost_z.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket=liquidity_bucket)
                        ru = cost_u.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket=liquidity_bucket)
                        p_z.append(rz.net_ret_pct)
                        p_u.append(ru.net_ret_pct)
                        if d_in >= OOS_START_10Y:
                            p_oz.append(rz.net_ret_pct)
                if p_z:
                    plac_z_means.append(float(np.mean(p_z)))
                    plac_u_means.append(float(np.mean(p_u)))
                if p_oz:
                    plac_oos_z_means.append(float(np.mean(p_oz)))

        plac_z = round(float(np.mean(plac_z_means)), 4) if plac_z_means else None
        plac_u = round(float(np.mean(plac_u_means)), 4) if plac_u_means else None
        plac_oos_z = round(float(np.mean(plac_oos_z_means)), 4) if plac_oos_z_means else None
        plac_p_val = round(float((sum(1 for pm in plac_z_means if pm >= float(np.mean(z_arr))) + 1) / (len(plac_z_means) + 1)), 4) if plac_z_means else None

        # Independent episode & block-bootstrap audit
        ep_audit = audit_independent_episodes(
            dates=[t["entry_date"] for t in trades],
            symbols=[t["symbol"] for t in trades],
            returns_pct=[t["net_z_pct"] for t in trades],
            gap_days=max(5, horizon),
        )
        nw_t, nw_p = _newey_west_t(z_arr, max_lag=max(3, horizon))
        oos_nw_t, oos_nw_p = _newey_west_t(oos_z, max_lag=max(3, horizon)) if len(oos_z) >= 5 else (0.0, 1.0)

        # Regime breakdown (BULL / SIDEWAYS / BEAR)
        reg_bd = {}
        for rg in ("BULL", "SIDEWAYS", "BEAR"):
            r_tr = [t["net_z_pct"] for t in trades if t["regime"] == rg]
            reg_bd[rg] = {
                "trades": len(r_tr),
                "net_z_pct": round(float(np.mean(r_tr)), 3) if r_tr else None,
                "win_rate_pct": round(sum(1 for x in r_tr if x > 0) / len(r_tr) * 100.0, 1) if r_tr else None,
            }

        is_mean = float(np.mean(is_z)) if len(is_z) > 0 else 0.0
        oos_mean = float(np.mean(oos_z)) if len(oos_z) > 0 else 0.0
        oos_is_ratio = round(oos_mean / is_mean, 3) if abs(is_mean) > 1e-4 else (1.0 if oos_mean > 0 else -1.0)
        wins_z = z_arr[z_arr > 0]
        loss_z = z_arr[z_arr < 0]
        pf_z = round(float(np.sum(wins_z) / max(1e-9, abs(float(np.sum(loss_z))))), 3) if len(loss_z) else 99.0

        return {
            "name": name,
            "family": family,
            "horizon_days": horizon,
            "date_window": f"{trades[0]['entry_date']}..{trades[-1]['exit_date']}",
            "trades_total": len(trades),
            "trades_is": len(is_z),
            "trades_oos": len(oos_z),
            "delisted_exits": sum(1 for t in trades if t["exit_reason"] == "EXIT_DELISTED"),
            "independent_blocks": ep_audit["effective_independent_blocks"],
            "gap_episodes": ep_audit["gap_5d_algorithm"]["episode_count"],
            "calendar_months": ep_audit["calendar_month_blocks"]["block_count"],
            "kish_neff": ep_audit["effective_sample_size_kish_neff"],
            "gross_exp_pct": round(float(np.mean(gross_arr)), 4),
            "avg_cost_z_pct": round(float(np.mean([t["cost_z_pct"] for t in trades])), 4),
            "avg_cost_u_pct": round(float(np.mean([t["cost_u_pct"] for t in trades])), 4),
            "net_z_exp_pct": round(float(np.mean(z_arr)), 4),
            "net_u_exp_pct": round(float(np.mean(u_arr)), 4),
            "cost_2x_z_exp_pct": round(float(np.mean(z2_arr)), 4),
            "win_rate_z_pct": round(float(np.mean(z_arr > 0) * 100.0), 2),
            "pf_z": pf_z,
            "is_net_z_pct": round(is_mean, 4),
            "oos_net_z_pct": round(oos_mean, 4),
            "oos_net_u_pct": round(float(np.mean(oos_u)), 4) if len(oos_u) else None,
            "oos_cost_2x_z_pct": round(float(np.mean(oos_z2)), 4) if len(oos_z2) else None,
            "oos_to_is_ratio": oos_is_ratio,
            "placebo_20seed_net_z_pct": plac_z,
            "placebo_20seed_net_u_pct": plac_u,
            "excess_vs_placebo_z_pct": round(float(np.mean(z_arr)) - plac_z, 4) if plac_z is not None else None,
            "oos_placebo_net_z_pct": plac_oos_z,
            "oos_excess_vs_placebo_z_pct": round(oos_mean - plac_oos_z, 4) if plac_oos_z is not None else None,
            "placebo_empirical_p": plac_p_val,
            "newey_west_t": nw_t,
            "newey_west_p": nw_p,
            "oos_newey_west_t": oos_nw_t,
            "oos_newey_west_p": oos_nw_p,
            "block_boot_95ci": [ep_audit["block_bootstrap_ci"].get("ci95_low_pct"), ep_audit["block_bootstrap_ci"].get("ci95_high_pct")],
            "cluster_robust_t": ep_audit["block_bootstrap_ci"].get("cluster_robust_t_stat"),
            "regime_breakdown": reg_bd,
            "_raw_z_returns": z_arr,  # stripped before JSON save
        }

    # -------------------------------------------------------------------------
    # ITEM #5: 10.5-YEAR EXPANDED STUDY — BREADTH WASHOUT & TURN-OF-MONTH
    # -------------------------------------------------------------------------
    print("\n=== [Part 5] Running 10.5-Year Breadth Washout & Turn-of-Month Studies (5D, 10D, 15D, 20D) ===", flush=True)
    part5_results: list[dict[str, Any]] = []

    # 5A. Breadth Washout (< 25% of Top-500 above SMA20) on PIT Large+Midcap Top-250 (ranked by oversold 5D return or RS resilience)
    washout_days_25 = [t for t in range(start_idx_2016, n_days - 2) if np.isfinite(breadth_20d[t]) and breadth_20d[t] < 25.0 and t in top250_by_day]
    washout_days_20 = [t for t in range(start_idx_2016, n_days - 2) if np.isfinite(breadth_20d[t]) and breadth_20d[t] < 20.0 and t in top250_by_day]
    print(f"  10.5Y Breadth Washout sessions: <25% = {len(washout_days_25)} days, <20% = {len(washout_days_20)} days", flush=True)

    for thresh_lbl, w_days in [("BW25_LARGEMID", washout_days_25), ("BW20_LARGEMID", washout_days_20)]:
        sig_picks_bw = []
        for t in w_days:
            pool = top250_by_day[t]
            # Pick most oversold liquid Large+Midcap stocks (lowest 5D return, valid SMA200 or price)
            r5 = RET5[pool, t]
            ok = np.isfinite(r5)
            cand = pool[ok]
            if len(cand) == 0:
                continue
            order = cand[np.argsort(r5[ok])]  # most oversold first
            sig_picks_bw.append((t, [int(x) for x in order[:15]]))
        for h in (5, 10, 15, 20):
            res = _simulate_strategy_trades(
                name=f"Breadth Washout ({thresh_lbl}) {h}D",
                family="BREADTH_WASHOUT_10Y",
                horizon=h,
                signal_days_and_picks=sig_picks_bw,
                max_positions=5,
                liquidity_bucket="MID_CAP",
                pool_by_day_for_placebo=top250_by_day,
                n_placebo_seeds=20,
                seed_base=5000 + h * 31 + (100 if "20" in thresh_lbl else 0),
            )
            part5_results.append(res)

    # 5B. Turn-of-Month (last 2 trading days of month + first 2 trading days of next month -> entry on next open)
    # Build exact NSE trading-day-of-month index strictly from `cal_dates`!
    tom_days = []
    for t in range(start_idx_2016, n_days - 2):
        m_cur = cal_dates[t].month
        # Check if t is within last 2 trading days of month OR first 1 trading day (entry is t+1 -> covers T-1..T+3)
        is_last2 = (t + 2 < n_days and cal_dates[t + 2].month != m_cur) or (t + 1 < n_days and cal_dates[t + 1].month != m_cur)
        is_first1 = (t - 1 >= 0 and cal_dates[t - 1].month != m_cur)
        if (is_last2 or is_first1) and t in top100_by_day:
            tom_days.append(t)

    # Enter ONLY once per month on the penultimate trading day of month (clean non-overlapping monthly ToM!) + also multi-day ToM
    tom_monthly_once = [
        t for t in range(start_idx_2016, n_days - 2)
        if (t + 2 < n_days and cal_dates[t + 2].month != cal_dates[t].month and cal_dates[t + 1].month == cal_dates[t].month)
        and t in top100_by_day
    ]
    print(f"  10.5Y Turn-of-Month sessions: monthly-anchor = {len(tom_monthly_once)} months, window-days = {len(tom_days)}", flush=True)

    for uni_lbl, pool_map, liq_bkt in [("LARGECAP_100", top100_by_day, "LARGE_CAP"), ("LARGEMID_250", top250_by_day, "MID_CAP")]:
        sig_picks_tom = []
        for t in tom_monthly_once:
            pool = pool_map.get(t)
            if pool is None or len(pool) == 0:
                continue
            # Rank by 60D RS vs Nifty 500 (institutional flow preference)
            r60 = RET60[pool, t]
            ok = np.isfinite(r60)
            cand = pool[ok]
            order = cand[np.argsort(-r60[ok])]
            sig_picks_tom.append((t, [int(x) for x in order[:10]]))
        for h in (5, 10, 15, 20):
            res = _simulate_strategy_trades(
                name=f"Turn-of-Month ({uni_lbl}) {h}D",
                family="TURN_OF_MONTH_10Y",
                horizon=h,
                signal_days_and_picks=sig_picks_tom,
                max_positions=5,
                liquidity_bucket=liq_bkt,
                pool_by_day_for_placebo=pool_map,
                n_placebo_seeds=20,
                seed_base=6000 + h * 37 + (200 if "250" in uni_lbl else 0),
            )
            part5_results.append(res)

    for r in part5_results:
        print(
            f"  [P5] {r['name']:36s} | N={r['trades_total']:4d} (Ep={r['independent_blocks']:3d}) | "
            f"Gross={r['gross_exp_pct']:+.2f}% NetZ={r['net_z_exp_pct']:+.2f}% NetU={r['net_u_exp_pct']:+.2f}% C2x={r['cost_2x_z_exp_pct']:+.2f}% | "
            f"vsPlac={r['excess_vs_placebo_z_pct']:+.2f}% | OOS={r['oos_net_z_pct']:+.2f}% | t={r['newey_west_t']:+.2f}",
            flush=True,
        )

    # -------------------------------------------------------------------------
    # ITEM #6: EQUITY SWING LONGER-HORIZON RESEARCH (10D, 20D, 40D, 60D)
    # -------------------------------------------------------------------------
    print("\n=== [Part 6] Running Equity Swing Longer-Horizon Research (7 Families x 10D/20D/40D/60D, 2016..2026-06-30) ===", flush=True)
    # Rebalance / scan every 5 trading days (weekly signal cadence for 10D-60D holds — eliminates daily micro-churn noise!)
    scan_days = [t for t in range(start_idx_2016, n_days - 2, 5) if t in top250_by_day]
    daily_scan_days = [t for t in range(start_idx_2016, n_days - 2) if t in top250_by_day]

    # Build signal schedules for ALL 7 required families strictly causally!
    def _build_family_signals() -> dict[str, list[tuple[int, list[int]]]]:
        out: dict[str, list[tuple[int, list[int]]]] = {
            "L1_INTERMEDIATE_MOM_120_5": [],
            "L2_RS_PERSISTENCE_60_20": [],
            "L3A_VOL_ACCUM_10Y": [],
            "L3B_REAL_DELIVERY_ACCUM_2023_26": [],
            "L4_MULTI_MONTH_CONSOL_BO": [],
            "L5_FUNDAMENTAL_INFLECTION": [],
            "L6_EARNINGS_DRIFT_PEAD": [],
            "L7_TREND_PULLBACK_EMA": [],
        }

        for t in scan_days:
            pool = top250_by_day[t]
            if len(pool) < 30:
                continue

            # L1: Intermediate Momentum (120D skip-5D top decile + close > SMA100)
            m120 = RET120_SKIP5[pool, t]
            ok1 = np.isfinite(m120) & np.isfinite(SMA100[pool, t]) & (C[pool, t] > SMA100[pool, t])
            c1 = pool[ok1]
            if len(c1) >= 10:
                ord1 = c1[np.argsort(-m120[ok1])]
                out["L1_INTERMEDIATE_MOM_120_5"].append((t, [int(x) for x in ord1[:10]]))

            # L2: Relative Strength Persistence (60D RS > +10% vs Nifty500 AND 20D RS > +3% vs Nifty500)
            if np.isfinite(n5_ret60[t]) and np.isfinite(n5_ret20[t]):
                rs60 = RET60[pool, t] - n5_ret60[t]
                rs20 = RET20[pool, t] - n5_ret20[t]
                ok2 = np.isfinite(rs60) & np.isfinite(rs20) & (rs60 >= 10.0) & (rs20 >= 3.0)
                c2 = pool[ok2]
                if len(c2) > 0:
                    ord2 = c2[np.argsort(-(rs60[ok2] + rs20[ok2]))]
                    out["L2_RS_PERSISTENCE_60_20"].append((t, [int(x) for x in ord2[:10]]))

            # L3A: Volume Accumulation (10Y): Vol >= 1.8x 20D avg + Up Close (> Open & > prev close) + above SMA50
            vr = np.where(VOL20[pool, t] > 0, V[pool, t] / VOL20[pool, t], np.nan)
            up_day = (C[pool, t] > O[pool, t]) & (C[pool, t] > C[pool, t - 1])
            ok3 = np.isfinite(vr) & (vr >= 1.8) & up_day & np.isfinite(SMA50[pool, t]) & (C[pool, t] > SMA50[pool, t])
            c3 = pool[ok3]
            if len(c3) > 0:
                ord3 = c3[np.argsort(-vr[ok3])]
                out["L3A_VOL_ACCUM_10Y"].append((t, [int(x) for x in ord3[:10]]))

            # L4: Multi-Month Consolidation Breakout: tight 20D/60D range <= 0.55 & close >= 0.98 * HI60 & vol >= 1.4x
            r20 = np.where(LO20[pool, t] > 0, (HI20[pool, t] - LO20[pool, t]) / LO20[pool, t], np.nan)
            r60 = np.where(LO60[pool, t] > 0, (HI60[pool, t] - LO60[pool, t]) / LO60[pool, t], np.nan)
            comp = np.where(r60 > 0.02, r20 / r60, np.nan)
            ok4 = (
                np.isfinite(comp) & (comp <= 0.55)
                & np.isfinite(HI60[pool, t]) & (C[pool, t] >= 0.98 * HI60[pool, t])
                & np.isfinite(vr) & (vr >= 1.4)
            )
            c4 = pool[ok4]
            if len(c4) > 0:
                ord4 = c4[np.argsort(comp[ok4])]
                out["L4_MULTI_MONTH_CONSOL_BO"].append((t, [int(x) for x in ord4[:10]]))

            # L5: PIT Fundamental Inflection (Rev YoY >= 18% & PAT >= 25% or OPM +200bps) + close > SMA50
            ok5 = FUND_INFLECT[pool, t] & np.isfinite(SMA50[pool, t]) & (C[pool, t] > SMA50[pool, t])
            c5 = pool[ok5]
            if len(c5) > 0:
                r60_5 = np.nan_to_num(RET60[c5, t], nan=-999.0)
                ord5 = c5[np.argsort(-r60_5)]
                out["L5_FUNDAMENTAL_INFLECTION"].append((t, [int(x) for x in ord5[:10]]))

            # L7: Long-Term Trend Continuation Pullback (Close > SMA50 > SMA200, SMA200 rising, pulled back near SMA20 [-3%..+1.5%], green close)
            s20_dist = np.where(SMA20[pool, t] > 0, (C[pool, t] / SMA20[pool, t] - 1.0) * 100.0, np.nan)
            ok7 = (
                np.isfinite(SMA50[pool, t]) & np.isfinite(SMA200[pool, t]) & np.isfinite(SMA200[pool, t - 20])
                & (SMA50[pool, t] > SMA200[pool, t]) & (SMA200[pool, t] > SMA200[pool, t - 20])
                & np.isfinite(s20_dist) & (s20_dist >= -3.0) & (s20_dist <= 1.5)
                & (C[pool, t] > O[pool, t])
            )
            c7 = pool[ok7]
            if len(c7) > 0:
                r60_7 = np.nan_to_num(RET60[c7, t], nan=-999.0)
                ord7 = c7[np.argsort(-r60_7)]
                out["L7_TREND_PULLBACK_EMA"].append((t, [int(x) for x in ord7[:10]]))

        # Daily event-triggered scans: L6 (PEAD Earnings Drift) & L3B (Real NSE Delivery >= 60% + Vol >= 1.5x, 2023-11..2026-06)
        for t in daily_scan_days:
            pool = top250_by_day[t]
            # L6: PEAD — earnings broadcast in [t-1, t] with Rev>=12%, PAT>=25% + Day-0 positive jump (+2%..+12%)
            day_ret = np.where(C[pool, t - 1] > 0, (C[pool, t] / C[pool, t - 1] - 1.0) * 100.0, np.nan)
            ok6 = PEAD_TRIGGER[pool, t] & np.isfinite(day_ret) & (day_ret >= 2.0) & (day_ret <= 12.0)
            c6 = pool[ok6]
            if len(c6) > 0:
                ord6 = c6[np.argsort(-day_ret[ok6])]
                out["L6_EARNINGS_DRIFT_PEAD"].append((t, [int(x) for x in ord6[:5]]))

            # L3B: Real NSE Delivery Accumulation (2023-11-10..2026-06-30)
            if cal_dates[t] >= date(2023, 11, 10):
                dv = DELIV[pool, t]
                vr = np.where(VOL20[pool, t] > 0, V[pool, t] / VOL20[pool, t], np.nan)
                ok3b = np.isfinite(dv) & (dv >= 60.0) & np.isfinite(vr) & (vr >= 1.5) & (C[pool, t] > O[pool, t])
                c3b = pool[ok3b]
                if len(c3b) > 0:
                    ord3b = c3b[np.argsort(-dv[ok3b])]
                    out["L3B_REAL_DELIVERY_ACCUM_2023_26"].append((t, [int(x) for x in ord3b[:5]]))

        return out

    fam_signals = _build_family_signals()
    part6_results: list[dict[str, Any]] = []
    trial_idx = 0
    for fam_code, sig_list in fam_signals.items():
        for h in (10, 20, 40, 60):
            trial_idx += 1
            res = _simulate_strategy_trades(
                name=f"{fam_code} ({h}D Fixed Hold)",
                family=fam_code,
                horizon=h,
                signal_days_and_picks=sig_list,
                max_positions=10,
                liquidity_bucket="MID_CAP",
                pool_by_day_for_placebo=top250_by_day,
                n_placebo_seeds=20,
                seed_base=7000 + trial_idx * 41,
            )
            part6_results.append(res)

    # Also compare Exit Configuration (Fixed Time vs -8% Stop + 15%->8% Trail) on the top 2 IS-leading families at 40D & 60D!
    # Pick strictly by IN-SAMPLE net expectancy (ZERO OOS peeking!)
    valid_p6 = [r for r in part6_results if r.get("trades_total", 0) >= 50 and r["family"] != "L3B_REAL_DELIVERY_ACCUM_2023_26"]
    top_is_leads = sorted(valid_p6, key=lambda r: r.get("is_net_z_pct", -999.0), reverse=True)[:3]
    exit_config_comparisons: list[dict[str, Any]] = []
    for lead in top_is_leads:
        fam_code = lead["family"]
        h = lead["horizon_days"]
        res_stop = _simulate_strategy_trades(
            name=f"{fam_code} ({h}D + -8% Stop / +15% Trail)",
            family=f"{fam_code}_RISK_MANAGED",
            horizon=h,
            signal_days_and_picks=fam_signals[fam_code],
            max_positions=10,
            stop_loss_pct=8.0,
            trail_trigger_pct=15.0,
            trail_drop_pct=8.0,
            liquidity_bucket="MID_CAP",
            pool_by_day_for_placebo=top250_by_day,
            n_placebo_seeds=20,
            seed_base=9000 + h * 19,
        )
        exit_config_comparisons.append(res_stop)

    # Multiple-testing correction (BH-FDR & DSR) across ALL Part 5 + Part 6 trials!
    all_swing_trials = part5_results + part6_results + exit_config_comparisons
    n_new_trials = len(all_swing_trials)
    # Use full cumulative trial count (738 existing RF trials + n_new_trials) for honest DSR!
    cumulative_trials_denom = 738 + n_new_trials
    p_vals = [float(r.get("newey_west_p", 1.0)) if r.get("net_z_exp_pct", -1) > 0 else 1.0 for r in all_swing_trials]
    bh_qs = _benjamini_hochberg_q(p_vals)

    for r, qv in zip(all_swing_trials, bh_qs):
        raw_z = r.pop("_raw_z_returns", None)
        if raw_z is not None and len(raw_z) >= 10:
            dsr_batch = _deflated_sharpe_ratio(raw_z, n_trials=n_new_trials, trades_per_year=max(10.0, len(raw_z) / 10.5))
            dsr_cum = _deflated_sharpe_ratio(raw_z, n_trials=cumulative_trials_denom, trades_per_year=max(10.0, len(raw_z) / 10.5))
        else:
            dsr_batch, dsr_cum = 0.0, 0.0
        r["bh_fdr_q"] = qv
        r["dsr_batch_trials"] = dsr_batch
        r["dsr_cumulative_trials"] = dsr_cum
        # Strict validation check: NetZ > 0, NetU > 0, Cost2x > 0, OOS > 0, Excess vs Placebo > 0 (full AND OOS), BH-FDR q <= 0.10, DSR >= 0.90!
        passes_strict = bool(
            r.get("trades_total", 0) >= 100
            and r.get("trades_oos", 0) >= 30
            and (r.get("net_z_exp_pct") or -1) > 0.15
            and (r.get("net_u_exp_pct") or -1) > 0.0
            and (r.get("cost_2x_z_exp_pct") or -1) > 0.0
            and (r.get("oos_net_z_pct") or -1) > 0.0
            and (r.get("excess_vs_placebo_z_pct") or -1) > 0.0
            and (r.get("oos_excess_vs_placebo_z_pct") or -1) > 0.0
            and (r.get("oos_to_is_ratio") or -1) >= 0.60
            and qv <= 0.10
            and dsr_cum >= 0.90
        )
        r["strict_gate_verdict"] = "CANDIDATE_WATCH_WORTH_PROSPECTIVE_TEST" if passes_strict else "REJECTED_NO_VALIDATED_EDGE"

    print("\n--- Part 6 Longer-Horizon Summary (Sorted by OOS Excess vs Placebo) ---", flush=True)
    for r in sorted(part6_results + exit_config_comparisons, key=lambda x: x.get("excess_vs_placebo_z_pct") or -99.0, reverse=True):
        if r.get("trades_total", 0) == 0:
            continue
        print(
            f"  [P6] {r['name']:42s} | N={r['trades_total']:4d} (OOS={r['trades_oos']:3d}) | "
            f"Gross={r['gross_exp_pct']:+.2f}% NetZ={r['net_z_exp_pct']:+.2f}% C2x={r['cost_2x_z_exp_pct']:+.2f}% | "
            f"vsPlac={r['excess_vs_placebo_z_pct']:+.2f}% (OOSvsP={r['oos_excess_vs_placebo_z_pct'] if r['oos_excess_vs_placebo_z_pct'] is not None else 0:+.2f}%) | "
            f"NWt={r['newey_west_t']:+.2f} q={r['bh_fdr_q']:.3f} DSR={r['dsr_cumulative_trials']:.2f} | {r['strict_gate_verdict']}",
            flush=True,
        )

    return {
        "data_scope": {
            "start_date": "2016-01-01",
            "end_date": "2026-06-30",
            "sealed_holdout_untouched": "2026-07-01..2026-12-28 (ZERO ACCESS)",
            "is_window": "2016-01-01..2022-12-31",
            "oos_window": "2023-01-01..2026-06-30",
            "stocks_in_panel": n_st,
            "delisted_stocks_in_panel": n_delisted_in_panel,
            "trading_sessions": n_days,
            "new_trials_counted": n_new_trials,
            "cumulative_trials_dsr_denominator": cumulative_trials_denom,
        },
        "part5_washout_and_tom_10y": part5_results,
        "part6_longer_horizon_10_60d": part6_results,
        "part6_exit_config_comparisons": exit_config_comparisons,
    }


def main() -> None:
    t_all = time.perf_counter()
    EVO_ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    p13 = run_parts_1_to_3_db_audits()
    p56 = run_parts_5_and_6_10y_swing_research()
    out = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "sealed_holdout_uses": 0,
        "parts_1_to_3_audits": p13,
        "parts_5_and_6_swing_research": p56,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"\nALL PARTS 1-3 & 5-6 COMPLETE in {time.perf_counter()-t_all:.1f}s -> {OUT_JSON}", flush=True)


if __name__ == "__main__":
    main()
