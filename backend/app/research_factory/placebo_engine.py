"""Phase E2.0 & E2.1 — Multi-Seed Distribution-Matched Placebo Engine & Isolated Macro Series (India VIX).

Strictly locked to `SWING_CNC_1_TO_5_SESSIONS` (1..5 NSE sessions, long-only CNC delivery).
Never reads or mutates the sealed holdout (2026-07-01..2026-12-18) for exploratory tuning,
and never writes to frozen v3.0 production tables (`nse_swing_*`).
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import statistics
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.research_factory.backtest_engine import PortfolioSimConfig, run_event_driven_portfolio_backtest
from app.research_factory.cost_model import SWING_CANONICAL_PROFILE, SWING_SUPPORTED_HORIZONS
from app.research_factory.data_layer import ResearchMarketPanel
from app.research_factory.models import RfMacroSeriesDaily
from app.research_factory.registry_service import ensure_global_ledger_and_backfill_trials

DEFAULT_PLACEBO_SEEDS: tuple[int, ...] = tuple(20261219 + k * 1009 for k in range(20))


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 4)
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return round(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]), 4)


def compute_multi_seed_placebo_distribution(
    session: Session,
    panel: ResearchMarketPanel,
    *,
    broker_profile: str = "ZERODHA",
    seeds: tuple[int, ...] = DEFAULT_PLACEBO_SEEDS,
    force_recompute: bool = False,
) -> dict[str, Any]:
    """Compute a multi-seed (default 20 seeds) random-entry CNC placebo distribution across 1D..5D.

    Matches identical stock eligibility, liquidity slippage, ₹300,000 capital, 25% cash reserve,
    5 max positions, 15% max position weight, 40% sector cap, circuit guard, and T+1 settlement.
    Also records regime-stratified placebo means for STRONG_UPTREND / SIDEWAYS_MIXED / WEAK_MARKET / RISK_OFF.
    """
    ledger = ensure_global_ledger_and_backfill_trials(session)
    bp = broker_profile.upper()
    cache_key = f"{panel.dataset_version}:{bp}:seeds{len(seeds)}"
    stored = json.loads(ledger.multi_seed_placebo_json or "{}")
    if not force_recompute and cache_key in stored and len(stored[cache_key].get("by_horizon", {})) == 5:
        return stored[cache_key]

    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    sim_dates = [d for d in panel.trading_dates if disc_start <= d <= disc_end]
    all_syms = sorted(panel.symbols.keys())

    # Precompute eligible symbols per date once (major speedup across 20 seeds x 5 horizons!)
    eligible_by_date: dict[date, list[str]] = {}
    for td in sim_dates[25:]:
        pool = [s for s in all_syms if td in panel.symbols[s].date_to_idx]
        if len(pool) >= 2:
            eligible_by_date[td] = pool

    by_horizon: dict[str, Any] = {}
    for h in SWING_SUPPORTED_HORIZONS:
        gross_samples: list[float] = []
        net_samples: list[float] = []
        cost_samples: list[float] = []
        wr_samples: list[float] = []
        trade_counts: list[int] = []
        regime_buckets: dict[str, list[float]] = {}

        step = max(1, h)
        for seed in seeds:
            rng = random.Random(int(seed) + h * 97)
            rand_sigs: dict[date, list[tuple[str, float]]] = {}
            for i in range(25, len(sim_dates) - h - 1, step):
                td = sim_dates[i]
                pool = eligible_by_date.get(td)
                if not pool:
                    continue
                k_pick = min(5, len(pool))
                picks = rng.sample(pool, k_pick)
                rand_sigs[td] = [(s, float(k_pick - idx)) for idx, s in enumerate(picks)]

            cfg = PortfolioSimConfig(
                initial_capital_inr=300_000.0,
                cash_reserve_pct=0.25,
                max_positions=5,
                max_position_pct=0.15,
                max_sector_pct=0.40,
                max_hold_sessions=h,
                broker_profile=bp,
                settlement_mode="CNC_DELIVERY",
                enforce_pit_membership=False,
                enforce_swing_scope=True,
                start_date=sim_dates[20] if len(sim_dates) > 20 else sim_dates[0],
                end_date=sim_dates[-1],
            )
            res = run_event_driven_portfolio_backtest(panel, rand_sigs, cfg)
            m = res["metrics"]
            gross_samples.append(float(m["gross_expectancy_pct"]))
            net_samples.append(float(m["net_expectancy_pct"]))
            cost_samples.append(float(m["avg_cost_per_trade_pct"]))
            wr_samples.append(float(m["win_rate_pct"]))
            trade_counts.append(int(m["total_trades"]))
            for reg_k, reg_v in (res.get("regime_breakdown") or {}).items():
                if int(reg_v.get("trades") or 0) >= 5:
                    regime_buckets.setdefault(reg_k, []).append(float(reg_v["net_expectancy_pct"]))

        s_net = sorted(net_samples)
        s_gross = sorted(gross_samples)
        net_mean = round(statistics.mean(net_samples), 4) if net_samples else 0.0
        net_std = round(statistics.stdev(net_samples), 4) if len(net_samples) >= 2 else 0.0
        gross_mean = round(statistics.mean(gross_samples), 4) if gross_samples else 0.0
        gross_std = round(statistics.stdev(gross_samples), 4) if len(gross_samples) >= 2 else 0.0

        by_horizon[f"{h}D"] = {
            "horizon_days": h,
            "n_seeds": len(seeds),
            "avg_trades": round(statistics.mean(trade_counts), 1) if trade_counts else 0.0,
            "gross_mean_pct": gross_mean,
            "gross_std_pct": gross_std,
            "gross_median_pct": _quantile(s_gross, 0.50),
            "net_mean_pct": net_mean,
            "net_std_pct": net_std,
            "net_median_pct": _quantile(s_net, 0.50),
            "net_p05_pct": _quantile(s_net, 0.05),
            "net_p25_pct": _quantile(s_net, 0.25),
            "net_p75_pct": _quantile(s_net, 0.75),
            "net_p95_pct": _quantile(s_net, 0.95),
            "net_min_pct": round(s_net[0], 4) if s_net else 0.0,
            "net_max_pct": round(s_net[-1], 4) if s_net else 0.0,
            "avg_cost_per_trade_pct": round(statistics.mean(cost_samples), 4) if cost_samples else 0.0,
            "avg_win_rate_pct": round(statistics.mean(wr_samples), 2) if wr_samples else 0.0,
            "regime_net_mean_pct": {
                rk: round(statistics.mean(vals), 4) for rk, vals in sorted(regime_buckets.items()) if vals
            },
            "seed_net_samples": [round(x, 4) for x in net_samples],
        }

    result = {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "dataset_version": panel.dataset_version,
        "broker_profile": bp,
        "discovery_window": [disc_start.isoformat(), disc_end.isoformat()],
        "n_seeds": len(seeds),
        "seeds": list(seeds),
        "portfolio_assumptions": {
            "initial_capital_inr": 300_000.0,
            "cash_reserve_pct": 0.25,
            "max_positions": 5,
            "max_position_pct": 0.15,
            "max_sector_pct": 0.40,
            "settlement_mode": "CNC_DELIVERY",
            "t_plus_1_settlement": True,
            "circuit_guard": True,
        },
        "by_horizon": by_horizon,
    }
    stored[cache_key] = result
    stored[bp] = result
    ledger.multi_seed_placebo_json = json.dumps(stored, sort_keys=True)
    session.flush()
    return result


def compute_holding_distribution_matched_placebo(
    trades: list[dict[str, Any]],
    multi_seed_dist: dict[str, Any],
    *,
    fallback_horizon: int = 5,
) -> dict[str, Any]:
    """Match a strategy's exact empirical holding-period distribution (1D..5D) to the multi-seed placebo.

    Fixes single-horizon mismatch when stops/targets/signal-exits close trades earlier than max_hold_sessions!
    """
    by_h = (multi_seed_dist or {}).get("by_horizon") or {}
    counts: dict[int, int] = {h: 0 for h in SWING_SUPPORTED_HORIZONS}
    for t in trades:
        hs = int(t.get("holding_sessions") or fallback_horizon)
        hs = max(1, min(5, hs))
        counts[hs] = counts.get(hs, 0) + 1
    total = sum(counts.values())
    if total == 0:
        h_key = f"{max(1, min(5, int(fallback_horizon)))}D"
        row = by_h.get(h_key) or {}
        return {
            "weights": {h_key: 1.0},
            "avg_holding_sessions": float(fallback_horizon),
            "matched_gross_mean_pct": float(row.get("gross_mean_pct") or 0.0),
            "matched_net_mean_pct": float(row.get("net_mean_pct") or 0.0),
            "matched_net_std_pct": float(row.get("net_std_pct") or 0.05),
            "matched_net_p95_pct": float(row.get("net_p95_pct") or 0.0),
        }

    weights = {f"{h}D": round(counts[h] / total, 4) for h in SWING_SUPPORTED_HORIZONS if counts[h] > 0}
    avg_hold = round(sum(h * counts[h] for h in SWING_SUPPORTED_HORIZONS) / total, 2)

    # Combine per-seed matched realizations directly to preserve cross-horizon covariance accurately!
    n_seeds = int(multi_seed_dist.get("n_seeds") or 0)
    seed_weighted_nets: list[float] = []
    if n_seeds > 0:
        for s_idx in range(n_seeds):
            w_net = 0.0
            for h in SWING_SUPPORTED_HORIZONS:
                if counts[h] == 0:
                    continue
                samples = (by_h.get(f"{h}D") or {}).get("seed_net_samples") or []
                if s_idx < len(samples):
                    w_net += (counts[h] / total) * float(samples[s_idx])
            seed_weighted_nets.append(w_net)

    matched_gross = sum((counts[h] / total) * float((by_h.get(f"{h}D") or {}).get("gross_mean_pct") or 0.0) for h in SWING_SUPPORTED_HORIZONS)
    if seed_weighted_nets:
        s_wn = sorted(seed_weighted_nets)
        matched_net_mean = round(statistics.mean(seed_weighted_nets), 4)
        matched_net_std = round(statistics.stdev(seed_weighted_nets), 4) if len(seed_weighted_nets) >= 2 else 0.05
        matched_net_p05 = _quantile(s_wn, 0.05)
        matched_net_p95 = _quantile(s_wn, 0.95)
    else:
        matched_net_mean = round(
            sum((counts[h] / total) * float((by_h.get(f"{h}D") or {}).get("net_mean_pct") or 0.0) for h in SWING_SUPPORTED_HORIZONS),
            4,
        )
        matched_net_std = 0.05
        matched_net_p05 = matched_net_mean - 0.10
        matched_net_p95 = matched_net_mean + 0.10

    return {
        "weights": weights,
        "avg_holding_sessions": avg_hold,
        "matched_gross_mean_pct": round(matched_gross, 4),
        "matched_net_mean_pct": matched_net_mean,
        "matched_net_std_pct": matched_net_std,
        "matched_net_p05_pct": matched_net_p05,
        "matched_net_p95_pct": matched_net_p95,
    }


def score_strategy_against_placebo(
    *,
    gross_expectancy_pct: float,
    net_expectancy_pct: float,
    trades: list[dict[str, Any]],
    multi_seed_dist: dict[str, Any],
    fallback_horizon: int = 5,
) -> dict[str, Any]:
    """Return exact excess vs holding-distribution-matched multi-seed placebo + z-score."""
    mp = compute_holding_distribution_matched_placebo(trades, multi_seed_dist, fallback_horizon=fallback_horizon)
    exc_gross = round(float(gross_expectancy_pct) - float(mp["matched_gross_mean_pct"]), 4)
    exc_net = round(float(net_expectancy_pct) - float(mp["matched_net_mean_pct"]), 4)
    std = max(0.02, float(mp["matched_net_std_pct"] or 0.05))
    z_score = round(exc_net / std, 3)
    beats_p95 = float(net_expectancy_pct) > float(mp["matched_net_p95_pct"])
    return {
        **mp,
        "excess_vs_placebo_gross_pct": exc_gross,
        "excess_vs_placebo_net_pct": exc_net,
        "placebo_z_score": z_score,
        "placebo_z_is_non_inferential_distance": True,
        "placebo_z_disclosure": "Standardized distance across placebo seeds only — NOT a formal statistical t-statistic or FDR p-value.",
        "beats_placebo_p95": beats_p95,
    }


def _simulate_single_stock_trade_net_pct(
    ser: Any,
    entry_idx: int,
    *,
    max_hold_sessions: int,
    stop_pct: float | None,
    target_pct: float | None,
    cost_engine: Any,
    notional_inr: float = 35_000.0,
) -> tuple[float, float, int] | None:
    """Fast deterministic zero-lookahead single-trade CNC simulator matching backtest_engine stop-first rules."""
    n = len(ser.dates)
    if entry_idx < 1 or entry_idx >= n or ser.is_circuit_day[entry_idx]:
        return None
    entry_raw = ser.open[entry_idx]
    if entry_raw <= 0:
        return None
    qty = int(notional_inr // entry_raw)
    if qty <= 0:
        return None
    liq = ser.liquidity_bucket[max(0, entry_idx - 1)]
    stop_px = entry_raw * (1.0 - stop_pct / 100.0) if stop_pct else None
    targ_px = entry_raw * (1.0 + target_pct / 100.0) if target_pct else None

    max_h = max(1, min(5, int(max_hold_sessions)))
    exit_idx = min(n - 1, entry_idx + max_h - 1)
    exit_raw = ser.close[exit_idx]
    held = (exit_idx - entry_idx) + 1

    exit_attempted_unfilled = False
    for offset in range(max_h):
        cur = entry_idx + offset
        if cur >= n:
            break
        op, hi, lo, cl = ser.open[cur], ser.high[cur], ser.low[cur], ser.close[cur]
        is_last = (offset == max_h - 1) or (cur == n - 1)
        if ser.is_circuit_day[cur]:
            if is_last or (stop_px is not None and lo <= stop_px):
                exit_attempted_unfilled = True
            continue
        if exit_attempted_unfilled:
            exit_idx, exit_raw, held = cur, op, offset + 1
            exit_attempted_unfilled = False
            break
        if stop_px is not None and op <= stop_px and offset > 0:
            exit_idx, exit_raw, held = cur, op, offset + 1
            break
        if stop_px is not None and lo <= stop_px:
            exit_idx, exit_raw, held = cur, stop_px, offset + 1
            break
        if targ_px is not None and op >= targ_px and offset > 0:
            exit_idx, exit_raw, held = cur, op, offset + 1
            break
        if targ_px is not None and hi >= targ_px:
            exit_idx, exit_raw, held = cur, targ_px, offset + 1
            break
        if is_last:
            exit_idx, exit_raw, held = cur, cl, offset + 1
            break
    if exit_attempted_unfilled:
        # Advance to first subsequent non-circuit executable Open (never fabricate synthetic circuit fill!)
        cur_f = min(n - 1, entry_idx + max_h)
        while cur_f < n - 1 and ser.is_circuit_day[cur_f]:
            cur_f += 1
        exit_idx, exit_raw, held = cur_f, ser.open[cur_f], (cur_f - entry_idx) + 1

    rt = cost_engine.compute_round_trip(
        quantity=qty,
        entry_price_raw=entry_raw,
        exit_price_raw=exit_raw,
        entry_date=ser.dates[entry_idx],
        exit_date=ser.dates[exit_idx],
        liquidity_bucket=liq,
    )
    return float(rt.gross_ret_pct), float(rt.net_ret_pct), max(1, min(5, held))


def compute_date_clustered_block_bootstrap(
    trades: list[dict[str, Any]],
    *,
    n_boot: int = 1000,
    seed: int = 20261219,
) -> dict[str, Any]:
    """Date-clustered block bootstrap over unique entry dates (handles simultaneous-date correlation honestly)."""
    by_date: dict[str, list[float]] = {}
    for t in trades:
        ed = t.get("entry_date")
        ed_key = ed.isoformat() if isinstance(ed, date) else str(ed)
        by_date.setdefault(ed_key, []).append(float(t.get("net_ret_pct") or 0.0))

    date_keys = sorted(by_date.keys())
    n_dates = len(date_keys)
    n_trades = len(trades)
    if n_dates < 5 or n_trades < 5:
        pt = round(statistics.mean([float(t.get("net_ret_pct") or 0.0) for t in trades]), 4) if trades else 0.0
        return {
            "n_trades": n_trades,
            "n_unique_entry_dates": n_dates,
            "n_boot": n_boot,
            "point_mean_net_pct": pt,
            "boot_se_pct": None,
            "ci95_lo_pct": None,
            "ci95_hi_pct": None,
            "one_sided_p_gt_zero": None,
            "inference_note": "Insufficient unique entry dates (<5) for date-clustered bootstrap.",
        }

    clusters = [(sum(by_date[dk]), len(by_date[dk])) for dk in date_keys]
    point_mean = sum(s for s, _ in clusters) / max(1, sum(c for _, c in clusters))
    rng = random.Random(int(seed))
    boot_means: list[float] = []
    for _ in range(n_boot):
        s_tot = 0.0
        c_tot = 0
        for _j in range(n_dates):
            cs, cc = clusters[rng.randrange(n_dates)]
            s_tot += cs
            c_tot += cc
        boot_means.append(s_tot / max(1, c_tot))

    boot_means.sort()
    se = statistics.stdev(boot_means) if len(boot_means) >= 2 else 0.0
    p_gt_zero = (1 + sum(1 for x in boot_means if x <= 0.0)) / (n_boot + 1)
    return {
        "n_trades": n_trades,
        "n_unique_entry_dates": n_dates,
        "n_boot": n_boot,
        "seed": seed,
        "point_mean_net_pct": round(point_mean, 4),
        "boot_mean_net_pct": round(statistics.mean(boot_means), 4),
        "boot_se_pct": round(se, 4),
        "ci95_lo_pct": _quantile(boot_means, 0.025),
        "ci95_hi_pct": _quantile(boot_means, 0.975),
        "one_sided_p_gt_zero": round(p_gt_zero, 4),
        "boot_t_equiv": round(point_mean / se, 3) if se > 1e-9 else 0.0,
    }


def run_200_seed_candidate_controls(
    panel: ResearchMarketPanel,
    candidate_trades: list[dict[str, Any]],
    *,
    broker_profile: str = "ZERODHA",
    stop_pct: float | None = None,
    target_pct: float | None = None,
    max_hold_sessions: int = 5,
    n_seeds: int = 200,
    base_seed: int = 20261219,
    seed_step: int = 7919,
    notional_inr: float = 30_000.0,
    allowed_sym_dates: set[tuple[str, date]] | None = None,
) -> dict[str, Any]:
    """Phase E2.6 Workstream 4: 5 distinct controls for a shortlisted candidate.

    Controls:
    1. Broad-universe 200-seed holding-distribution-matched placebo (seed rule + p-resolution + 20 vs 200 stability)
    2. Same-entry-dates equal-weight baseline (separating market timing from stock selection!)
    3. Same-entry-dates sector- & liquidity-bucket matched 200-seed placebo
    4. Identical stop/target/hold 200-seed broad placebo (critical when strategy uses early stop/target exits!)
    5. Date-clustered block bootstrap (1,000 resamples)
    """
    from app.research_factory.cost_model import ResearchCostEngine

    if not candidate_trades:
        return {"error": "no_candidate_trades"}

    cost_engine = ResearchCostEngine(broker_profile=broker_profile.upper(), settlement_mode="CNC_DELIVERY")
    cand_net_rets = [float(t.get("net_ret_pct") or 0.0) for t in candidate_trades]
    cand_gross_rets = [float(t.get("gross_ret_pct") or 0.0) for t in candidate_trades]
    cand_net_mean = statistics.mean(cand_net_rets)
    cand_gross_mean = statistics.mean(cand_gross_rets)
    n_tr = len(candidate_trades)

    # Pre-index eligible universe outcomes per (date, sym) cleanly for fast 200-seed execution
    entry_dates_needed: list[date] = []
    for t in candidate_trades:
        ed = t.get("entry_date")
        entry_dates_needed.append(date.fromisoformat(ed) if isinstance(ed, str) else ed)
    unique_cand_dates = sorted(set(entry_dates_needed))

    # Build cache of single-trade returns on candidate entry dates (for Same-Date EW & Sector/Liq Matched)
    cand_hold_by_trade = [max(1, min(5, int(t.get("holding_sessions") or max_hold_sessions))) for t in candidate_trades]
    mode_hold = max(1, min(5, int(max_hold_sessions)))

    # 1. Precompute ALL eligible stock outcomes on the candidate's EXACT entry dates (with same stop/target/max_hold!)
    # Keyed by (entry_date, symbol) -> (gross_pct, net_pct, sector_bucket, liquidity_bucket)
    same_date_pool: dict[date, list[tuple[str, float, float, str, str]]] = {}
    same_date_by_liq_sec: dict[tuple[date, str, str], list[float]] = {}
    same_date_by_liq: dict[tuple[date, str], list[float]] = {}
    same_date_all_nets: dict[date, list[float]] = {}
    same_date_all_gross: dict[date, list[float]] = {}

    for ed in unique_cand_dates:
        pool_rows: list[tuple[str, float, float, str, str]] = []
        for sym, ser in panel.symbols.items():
            if allowed_sym_dates is not None and (sym, ed) not in allowed_sym_dates:
                continue
            e_idx = ser.date_to_idx.get(ed)
            if e_idx is None or e_idx < 1 or ser.is_circuit_day[e_idx]:
                continue
            if ser.adv20_inr[e_idx - 1] < 50_000_000.0:
                continue
            sim = _simulate_single_stock_trade_net_pct(
                ser, e_idx, max_hold_sessions=mode_hold, stop_pct=stop_pct, target_pct=target_pct,
                cost_engine=cost_engine, notional_inr=notional_inr,
            )
            if sim is None:
                continue
            g_ret, n_ret, _hd = sim
            liq = ser.liquidity_bucket[e_idx - 1]
            sec = ser.sector_bucket
            pool_rows.append((sym, g_ret, n_ret, sec, liq))
            same_date_by_liq_sec.setdefault((ed, liq, sec), []).append(n_ret)
            same_date_by_liq.setdefault((ed, liq), []).append(n_ret)
            same_date_all_nets.setdefault(ed, []).append(n_ret)
            same_date_all_gross.setdefault(ed, []).append(g_ret)
        same_date_pool[ed] = pool_rows

    # Control B: Same-Entry-Dates Equal-Weight Baseline (weighted by exact candidate trade count per date!)
    ew_net_weighted_sum = 0.0
    ew_gross_weighted_sum = 0.0
    ew_count = 0
    for ed in entry_dates_needed:
        nets = same_date_all_nets.get(ed)
        grosses = same_date_all_gross.get(ed)
        if nets and grosses:
            ew_net_weighted_sum += statistics.mean(nets)
            ew_gross_weighted_sum += statistics.mean(grosses)
            ew_count += 1
    same_date_ew_net = (ew_net_weighted_sum / ew_count) if ew_count else 0.0
    same_date_ew_gross = (ew_gross_weighted_sum / ew_count) if ew_count else 0.0

    # Control C: Same-Entry-Dates + Sector & Liquidity-Bucket Matched 200-Seed Placebo
    sec_liq_seed_means: list[float] = []
    exact_sec_liq_hits = 0
    fallback_liq_hits = 0
    for k in range(n_seeds):
        rng = random.Random(base_seed + k * seed_step)
        s_acc = 0.0
        s_cnt = 0
        for t, ed in zip(candidate_trades, entry_dates_needed):
            liq = str(t.get("liquidity_bucket") or "MID_CAP")
            sec = str(t.get("sector_bucket") or "UNCLASSIFIED")
            bucket = same_date_by_liq_sec.get((ed, liq, sec))
            if bucket and len(bucket) >= 2:
                s_acc += bucket[rng.randrange(len(bucket))]
                s_cnt += 1
                if k == 0:
                    exact_sec_liq_hits += 1
            else:
                bucket_l = same_date_by_liq.get((ed, liq)) or same_date_all_nets.get(ed)
                if bucket_l:
                    s_acc += bucket_l[rng.randrange(len(bucket_l))]
                    s_cnt += 1
                    if k == 0:
                        fallback_liq_hits += 1
        if s_cnt > 0:
            sec_liq_seed_means.append(s_acc / s_cnt)

    # Controls A & D: Precompute broad-universe (or strictly 15m-restricted!) eligible (sym, date) pool
    span_lo = min(unique_cand_dates)
    span_hi = max(unique_cand_dates)
    span_dates = [d for d in panel.trading_dates if span_lo <= d <= span_hi]
    if len(span_dates) < 20:
        span_dates = panel.trading_dates[25:]
    all_syms = sorted(panel.symbols.keys())
    restricted_pairs_list: list[tuple[str, date]] | None = None
    if allowed_sym_dates is not None:
        restricted_pairs_list = sorted(
            (sym, td)
            for sym, td in allowed_sym_dates
            if span_lo <= td <= span_hi and sym in panel.symbols
        )

    # Cache individual simulated trade outcomes by (sym, date, mode) to make 200 seeds blazing fast!
    broad_cache_unstopped: dict[tuple[str, date, int], float | None] = {}
    broad_cache_stopped: dict[tuple[str, date], tuple[float, int] | None] = {}

    broad_unstopped_seed_means: list[float] = []
    broad_stopped_seed_means: list[float] = []
    broad_stopped_holds: list[int] = []

    for k in range(n_seeds):
        rng_a = random.Random(base_seed + k * seed_step + 13)
        rng_d = random.Random(base_seed + k * seed_step + 29)
        u_vals: list[float] = []
        s_vals: list[float] = []

        # Sample exactly `n_tr` trades matching empirical holding distribution (Control A) and identical stop/target (Control D)
        for ti in range(n_tr):
            hd = cand_hold_by_trade[ti]
            # Control A (unstopped holding-distribution matched)
            for _attempt in range(12):
                if restricted_pairs_list:
                    rs, rd = restricted_pairs_list[rng_a.randrange(len(restricted_pairs_list))]
                else:
                    rd = span_dates[rng_a.randrange(len(span_dates))]
                    rs = all_syms[rng_a.randrange(len(all_syms))]
                ck = (rs, rd, hd)
                if ck not in broad_cache_unstopped:
                    ser = panel.symbols[rs]
                    ei = ser.date_to_idx.get(rd)
                    if ei is None or ei < 1 or ser.is_circuit_day[ei] or ser.adv20_inr[ei - 1] < 50_000_000.0:
                        broad_cache_unstopped[ck] = None
                    else:
                        sim = _simulate_single_stock_trade_net_pct(
                            ser, ei, max_hold_sessions=hd, stop_pct=None, target_pct=None,
                            cost_engine=cost_engine, notional_inr=notional_inr,
                        )
                        broad_cache_unstopped[ck] = sim[1] if sim is not None else None
                val_u = broad_cache_unstopped[ck]
                if val_u is not None:
                    u_vals.append(val_u)
                    break

            # Control D (identical stop/target/max_hold broad placebo)
            for _attempt in range(12):
                if restricted_pairs_list:
                    rs, rd = restricted_pairs_list[rng_d.randrange(len(restricted_pairs_list))]
                else:
                    rd = span_dates[rng_d.randrange(len(span_dates))]
                    rs = all_syms[rng_d.randrange(len(all_syms))]
                ck2 = (rs, rd)
                if ck2 not in broad_cache_stopped:
                    ser = panel.symbols[rs]
                    ei = ser.date_to_idx.get(rd)
                    if ei is None or ei < 1 or ser.is_circuit_day[ei] or ser.adv20_inr[ei - 1] < 50_000_000.0:
                        broad_cache_stopped[ck2] = None
                    else:
                        sim = _simulate_single_stock_trade_net_pct(
                            ser, ei, max_hold_sessions=mode_hold, stop_pct=stop_pct, target_pct=target_pct,
                            cost_engine=cost_engine, notional_inr=notional_inr,
                        )
                        broad_cache_stopped[ck2] = (sim[1], sim[2]) if sim is not None else None
                val_s = broad_cache_stopped[ck2]
                if val_s is not None:
                    s_vals.append(val_s[0])
                    if k < 20:
                        broad_stopped_holds.append(val_s[1])
                    break

        if u_vals:
            broad_unstopped_seed_means.append(statistics.mean(u_vals))
        if s_vals:
            broad_stopped_seed_means.append(statistics.mean(s_vals))

    def _summarize_seed_dist(vals: list[float], label: str) -> dict[str, Any]:
        if not vals:
            return {"label": label, "n_seeds": 0}
        sv = sorted(vals)
        mu = statistics.mean(vals)
        sd = statistics.stdev(vals) if len(vals) >= 2 else 0.0
        mc_se = sd / math.sqrt(len(vals)) if len(vals) > 0 else 0.0
        emp_p = (1 + sum(1 for x in vals if x >= cand_net_mean)) / (len(vals) + 1)
        first20_mu = statistics.mean(vals[: min(20, len(vals))])
        exc = cand_net_mean - mu
        return {
            "label": label,
            "n_seeds": len(vals),
            "empirical_p_resolution": round(1.0 / (len(vals) + 1), 5),
            "mean_net_pct": round(mu, 4),
            "std_net_pct": round(sd, 4),
            "mc_se_of_mean_pct": round(mc_se, 4),
            "ci95_of_mean_pct": [round(mu - 1.96 * mc_se, 4), round(mu + 1.96 * mc_se, 4)],
            "p05_net_pct": _quantile(sv, 0.05),
            "p50_net_pct": _quantile(sv, 0.50),
            "p95_net_pct": _quantile(sv, 0.95),
            "excess_net_pct": round(exc, 4),
            "empirical_randomization_p_value": round(emp_p, 5),
            "standardized_distance_non_inferential": round(exc / max(0.02, sd), 3),
            "seed_stability_20_vs_200_delta_pct": round(mu - first20_mu, 4),
        }

    ctrl_a = _summarize_seed_dist(broad_unstopped_seed_means, "BROAD_UNIVERSE_200SEED_HOLD_MATCHED")
    ctrl_c = _summarize_seed_dist(sec_liq_seed_means, "SAME_DATE_SECTOR_LIQUIDITY_MATCHED_200SEED")
    ctrl_d = _summarize_seed_dist(broad_stopped_seed_means, f"IDENTICAL_STOP_TARGET_200SEED (stop={stop_pct}, targ={target_pct}, max={mode_hold}D)")
    ctrl_d["avg_placebo_hold_sessions"] = round(statistics.mean(broad_stopped_holds), 2) if broad_stopped_holds else float(mode_hold)
    ctrl_e = compute_date_clustered_block_bootstrap(candidate_trades, n_boot=1000, seed=base_seed)

    broad_ref = float(ctrl_a.get("mean_net_pct") or 0.0)
    return {
        "candidate_trades": n_tr,
        "candidate_unique_entry_dates": len(unique_cand_dates),
        "candidate_gross_mean_pct": round(cand_gross_mean, 4),
        "candidate_net_mean_pct": round(cand_net_mean, 4),
        "broker_profile": broker_profile.upper(),
        "restricted_to_15m_symbol_days": allowed_sym_dates is not None,
        "restricted_pool_size": len(restricted_pairs_list) if restricted_pairs_list is not None else None,
        "seed_rule": f"seed_k = {base_seed} + k * {seed_step}, k = 0..{n_seeds - 1}",
        "control_a_broad_200seed_hold_matched": ctrl_a,
        "control_b_same_entry_dates_equal_weight": {
            "label": "SAME_ENTRY_DATES_EQUAL_WEIGHT_UNIVERSE",
            "matched_entry_dates": len(unique_cand_dates),
            "same_dates_ew_gross_pct": round(same_date_ew_gross, 4),
            "same_dates_ew_net_pct": round(same_date_ew_net, 4),
            "stock_selection_alpha_vs_same_dates_pct": round(cand_net_mean - same_date_ew_net, 4),
            "market_timing_component_vs_broad_placebo_pct": round(same_date_ew_net - broad_ref, 4),
        },
        "control_c_same_date_sector_liq_200seed": {
            **ctrl_c,
            "exact_sector_liq_bucket_match_pct": round(exact_sec_liq_hits / max(1, exact_sec_liq_hits + fallback_liq_hits) * 100.0, 1),
        },
        "control_d_identical_stop_target_200seed": ctrl_d,
        "control_e_date_clustered_block_bootstrap_1000": ctrl_e,
    }


def compute_broker_horizon_friction_audit(
    panel: ResearchMarketPanel,
    *,
    start_date: date,
    end_date: date,
    seed: int = 20261219,
) -> list[dict[str, Any]]:
    """Forensic itemized friction table across ZERODHA & UPSTOX x 1D..5D, comparing pre-fix dust orders vs >=Rs10k floor."""
    sim_dates = [d for d in panel.trading_dates if start_date <= d <= end_date]
    all_syms = sorted(panel.symbols.keys())
    rows: list[dict[str, Any]] = []

    for mode_label, min_notional, max_pos, pos_wt in [
        ("LEGACY_E2_NO_MIN_NOTIONAL_5POS_15PCT", 0.0, 5, 0.15),
        ("REMEDIATED_E26_MIN10K_FLOOR_5POS_15PCT", 10_000.0, 5, 0.15),
    ]:
        for bp in ("ZERODHA", "UPSTOX"):
            for h in SWING_SUPPORTED_HORIZONS:
                rng = random.Random(seed + h * 97)
                sigs: dict[date, list[tuple[str, float]]] = {}
                step = max(1, h)
                for i in range(25, len(sim_dates) - h - 1, step):
                    td = sim_dates[i]
                    pool = [sm for sm in all_syms if td in panel.symbols[sm].date_to_idx]
                    if len(pool) >= 5:
                        picks = rng.sample(pool, 5)
                        sigs[td] = [(sm, float(5 - idx)) for idx, sm in enumerate(picks)]
                cfg = PortfolioSimConfig(
                    initial_capital_inr=300_000.0,
                    cash_reserve_pct=0.25,
                    max_positions=max_pos,
                    max_position_pct=pos_wt,
                    max_sector_pct=0.40,
                    max_hold_sessions=h,
                    broker_profile=bp,
                    settlement_mode="CNC_DELIVERY",
                    enforce_pit_membership=False,
                    enforce_swing_scope=True,
                    min_order_notional_inr=min_notional,
                    strict_max_hold_enforcement=True,
                    start_date=sim_dates[20] if len(sim_dates) > 20 else sim_dates[0],
                    end_date=sim_dates[-1],
                )
                res = run_event_driven_portfolio_backtest(panel, sigs, cfg)
                trs = res["trades"]
                n_tr = len(trs)
                if n_tr == 0:
                    continue
                nots = sorted([t["entry_price_raw"] * t["quantity"] for t in trs])
                cd = res["cost_decomposition"]
                stat_inr = cd["stt"] + cd["stamp_duty"] + cd["exchange_txn"] + cd["ipft"] + cd["sebi_fee"] + cd["gst"]
                tot_turn = max(1.0, cd["total_buy_turnover_inr"])
                rows.append({
                    "mode": mode_label,
                    "broker_profile": bp,
                    "horizon_days": h,
                    "filled_trades": n_tr,
                    "skipped_below_min_notional": int((res["metrics"].get("skipped_orders") or {}).get("below_min_order_notional") or 0),
                    "avg_notional_inr": round(statistics.mean(nots), 2),
                    "median_notional_inr": round(statistics.median(nots), 2),
                    "min_notional_inr": round(nots[0], 2),
                    "p10_notional_inr": round(nots[min(n_tr - 1, int(n_tr * 0.10))], 2),
                    "trades_below_5k_inr": sum(1 for x in nots if x < 5_000.0),
                    "equal_weighted_friction_pct": round(float(res["metrics"]["avg_cost_per_trade_pct"]), 4),
                    "value_weighted_friction_pct": round((cd["total_cost_inr"] / tot_turn) * 100.0, 4),
                    "avg_brokerage_inr_per_trade": round(cd["brokerage"] / n_tr, 2),
                    "avg_dp_inr_per_trade": round(cd["dp_charge"] / n_tr, 2),
                    "avg_statutory_inr_per_trade": round(stat_inr / n_tr, 2),
                    "avg_slippage_inr_per_trade": round(cd["slippage_cost"] / n_tr, 2),
                    "avg_total_cost_inr_per_trade": round(cd["total_cost_inr"] / n_tr, 2),
                })
    return rows


def sync_india_vix_macro_series(
    session: Session,
    *,
    start_date: date = date(2009, 1, 1),
    end_date: date = date(2026, 12, 18),
) -> dict[str, Any]:
    """Idempotently ingest official India VIX daily bars from Upstox V3 into isolated `rf_macro_series_daily`.

    Never modifies `nse_swing_*` production tables or v3.0 scan inputs.
    """
    from app.services.nse_swing.adapters import UpstoxMarketDataAdapter

    existing_dates = set(
        session.scalars(
            select(RfMacroSeriesDaily.trade_date).where(RfMacroSeriesDaily.series_code == "INDIA_VIX")
        ).all()
    )
    adapter = UpstoxMarketDataAdapter()
    bars, audit = adapter.get_daily_candles_with_audit("NSE_INDEX|India VIX", start_date, end_date)
    inserted = 0
    for b in bars:
        if b.trade_date in existing_dates:
            continue
        raw_h = hashlib.sha256(f"INDIA_VIX|{b.trade_date}|{b.open}|{b.high}|{b.low}|{b.close}".encode()).hexdigest()
        session.add(
            RfMacroSeriesDaily(
                series_code="INDIA_VIX",
                trade_date=b.trade_date,
                open=float(b.open),
                high=float(b.high),
                low=float(b.low),
                close=float(b.close),
                source_id="upstox_v3_india_vix",
                raw_hash=raw_h,
            )
        )
        existing_dates.add(b.trade_date)
        inserted += 1
    session.flush()
    return {
        "series_code": "INDIA_VIX",
        "instrument_key": "NSE_INDEX|India VIX",
        "bars_fetched": len(bars),
        "inserted_new": inserted,
        "total_stored": len(existing_dates),
        "min_date": audit.get("earliest_date"),
        "max_date": audit.get("latest_date"),
    }


def load_macro_series_map(
    session: Session,
    *,
    series_code: str = "INDIA_VIX",
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[date, float]:
    """Load close values by trade_date for an isolated macro research series (strictly bounded by end_date)."""
    q = select(RfMacroSeriesDaily.trade_date, RfMacroSeriesDaily.close).where(
        RfMacroSeriesDaily.series_code == series_code
    )
    if start_date is not None:
        q = q.where(RfMacroSeriesDaily.trade_date >= start_date)
    if end_date is not None:
        q = q.where(RfMacroSeriesDaily.trade_date <= end_date)
    rows = session.execute(q.order_by(RfMacroSeriesDaily.trade_date.asc())).all()
    return {td: float(cl) for td, cl in rows}
