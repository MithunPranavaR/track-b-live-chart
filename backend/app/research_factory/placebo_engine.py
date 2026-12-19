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
        "beats_placebo_p95": beats_p95,
    }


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
