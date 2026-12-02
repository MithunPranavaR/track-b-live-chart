"""Stage 3: Multi-Dimensional Relationship Summaries, Controlled In-Memory Single-Factor
Experiments (R:R Matrix, Stop-Method, Entry-Mode), and Chronological Walk-Forward /
Day-Block Bootstrap Robustness Validation.

Produces:
  - summary_by_strategy_timeframe.csv
  - controlled_rr_matrix.csv
  - summary_by_rr_ratio.csv
  - summary_by_period.csv
  - summary_by_direction.csv
  - summary_by_time_of_day.csv
  - summary_by_volatility_regime.csv
  - summary_by_opening_range.csv
  - robustness_walk_forward.csv

Strictly READ-ONLY against PostgreSQL. All controlled experiments run purely in-memory via
run_backtest_simulation on cached candles without inserting or mutating any DB rows.
"""
from __future__ import annotations

import json
import math
import time as pytime
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from app.schemas.market import BacktestConfig, CostModel
from app.services.backtester import run_backtest_simulation
from app.services.strategies import get_strategy_engine
from common import (
    PACK_DIR,
    REAL_KEY,
    TF_SECONDS,
    compute_proforma_futures_taxes,
    load_candles_df,
    sql_df,
    write_csv_and_parquet,
)


CONTROLLED_SETUPS: list[tuple[str, str, str, str]] = [
    ("MTF 1h -> 30m", "strat_orb_version2", "1h", "30m"),
    ("MTF 1h -> 15m", "strat_orb_version2", "1h", "15m"),
    ("MTF 30m -> 15m", "strat_orb_version2", "30m", "15m"),
    ("MTF 15m -> 5m", "strat_orb_version2", "15m", "5m"),
    ("MTF 5m -> 3m", "strat_orb_version2", "5m", "3m"),
    ("ORB Baseline 1h", "strat_orb_baseline", "1h", "1h"),
    ("ORB Baseline 30m", "strat_orb_baseline", "30m", "30m"),
    ("ORB Baseline 15m", "strat_orb_baseline", "15m", "15m"),
    ("ORB Baseline 5m", "strat_orb_baseline", "5m", "5m"),
    ("ORB v1 1h", "strat_orb_version1", "1h", "1h"),
    ("ORB v1 30m", "strat_orb_version1", "30m", "30m"),
    ("ORB v1 15m", "strat_orb_version1", "15m", "15m"),
    ("ORB v1 5m", "strat_orb_version1", "5m", "5m"),
    ("India ORB + PDH/PDL 1h", "strat_india_orb_pdh_pdl", "1h", "1h"),
    ("India ORB + PDH/PDL 30m", "strat_india_orb_pdh_pdl", "30m", "30m"),
    ("India ORB + PDH/PDL 15m", "strat_india_orb_pdh_pdl", "15m", "15m"),
    ("India ORB + PDH/PDL 5m", "strat_india_orb_pdh_pdl", "5m", "5m"),
]

RR_GRID: list[float] = [1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]


def trade_slice_stats(df: pd.DataFrame) -> dict[str, Any]:
    """Compute standardized trade-attribution statistics on any filtered slice of trade_ledger."""
    n = len(df)
    if n == 0:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": 0.0,
            "gross_pnl_inr": 0.0,
            "total_fees_inr": 0.0,
            "embedded_slippage_inr": 0.0,
            "net_pnl_inr": 0.0,
            "proforma_futures_net_pnl_inr": 0.0,
            "profit_factor": 0.0,
            "avg_win_inr": 0.0,
            "median_win_inr": 0.0,
            "avg_loss_inr": 0.0,
            "median_loss_inr": 0.0,
            "expectancy_inr": 0.0,
            "expectancy_r": 0.0,
            "median_realized_r": 0.0,
            "avg_achieved_win_r": 0.0,
            "avg_loss_r": 0.0,
            "avg_mfe_r": 0.0,
            "avg_mae_r": 0.0,
        }
    net = df["net_pnl_inr"].to_numpy(dtype=np.float64)
    gross = df["gross_pnl_inr"].to_numpy(dtype=np.float64)
    fees = df["total_fees_inr"].to_numpy(dtype=np.float64)
    slip = df["embedded_slippage_inr"].to_numpy(dtype=np.float64)
    fut_net = df["proforma_futures_net_pnl_inr"].to_numpy(dtype=np.float64)
    r_arr = df["realized_r_exact"].to_numpy(dtype=np.float64)

    wins = net[net > 0]
    losses = net[net < 0]
    wins_r = r_arr[net > 0]
    losses_r = r_arr[net < 0]

    sum_w = float(np.sum(wins)) if len(wins) > 0 else 0.0
    sum_l_abs = float(np.abs(np.sum(losses))) if len(losses) > 0 else 0.0
    pf = round(sum_w / sum_l_abs, 3) if sum_l_abs > 0 else (99.0 if sum_w > 0 else 0.0)

    return {
        "trades": int(n),
        "wins": int(len(wins)),
        "losses": int(len(losses)),
        "win_rate_pct": round((len(wins) / n) * 100.0, 2),
        "gross_pnl_inr": round(float(np.sum(gross)), 2),
        "total_fees_inr": round(float(np.sum(fees)), 2),
        "embedded_slippage_inr": round(float(np.sum(slip)), 2),
        "net_pnl_inr": round(float(np.sum(net)), 2),
        "proforma_futures_net_pnl_inr": round(float(np.sum(fut_net)), 2),
        "profit_factor": pf,
        "avg_win_inr": round(float(np.mean(wins)), 2) if len(wins) > 0 else 0.0,
        "median_win_inr": round(float(np.median(wins)), 2) if len(wins) > 0 else 0.0,
        "avg_loss_inr": round(float(np.mean(np.abs(losses))), 2) if len(losses) > 0 else 0.0,
        "median_loss_inr": round(float(np.median(np.abs(losses))), 2) if len(losses) > 0 else 0.0,
        "expectancy_inr": round(float(np.mean(net)), 2),
        "expectancy_r": round(float(np.mean(r_arr)), 4),
        "median_realized_r": round(float(np.median(r_arr)), 4),
        "avg_achieved_win_r": round(float(np.mean(wins_r)), 4) if len(wins_r) > 0 else 0.0,
        "avg_loss_r": round(float(np.mean(losses_r)), 4) if len(losses_r) > 0 else 0.0,
        "avg_mfe_r": round(float(df["mfe_r"].mean()), 3),
        "avg_mae_r": round(float(df["mae_r"].mean()), 3),
    }


def daily_series_sharpe_and_dd(
    daily_pnl_arr: np.ndarray,
    initial_capital: float = 1_000_000.0,
) -> dict[str, float]:
    n_sess = len(daily_pnl_arr)
    if n_sess == 0:
        return {
            "net_pnl_inr": 0.0,
            "return_pct": 0.0,
            "max_dd_pct": 0.0,
            "daily_sharpe_252": 0.0,
            "daily_sortino_252": 0.0,
            "calmar_ratio": 0.0,
        }
    cum = np.cumsum(daily_pnl_arr)
    end_eq = initial_capital + cum
    start_eq = np.empty_like(end_eq)
    start_eq[0] = initial_capital
    if n_sess > 1:
        start_eq[1:] = end_eq[:-1]
    d_ret = np.where(start_eq > 0, (daily_pnl_arr / start_eq) * 100.0, 0.0)
    peak = np.maximum(initial_capital, np.maximum.accumulate(end_eq))
    dd_pct = np.where(peak > 0, ((peak - end_eq) / peak) * 100.0, 0.0)
    max_dd = float(np.max(dd_pct))

    sharpe = 0.0
    sortino = 0.0
    if n_sess > 2:
        m = float(np.mean(d_ret))
        sd = float(np.std(d_ret, ddof=1))
        if sd > 1e-12:
            sharpe = (m / sd) * math.sqrt(252.0)
        dn = np.minimum(0.0, d_ret)
        dsd = float(math.sqrt(np.mean(dn ** 2)))
        if dsd > 1e-12:
            sortino = (m / dsd) * math.sqrt(252.0)

    tot_net = float(cum[-1])
    ret_pct = (tot_net / initial_capital) * 100.0
    years = max(n_sess / 252.0, 1.0 / 252.0)
    ann_ret = ret_pct / years
    calmar = (ann_ret / max_dd) if max_dd > 0 else 0.0
    return {
        "net_pnl_inr": round(tot_net, 2),
        "return_pct": round(ret_pct, 2),
        "max_dd_pct": round(max_dd, 2),
        "daily_sharpe_252": round(sharpe, 3),
        "daily_sortino_252": round(sortino, 3),
        "calmar_ratio": round(calmar, 3),
    }


def moving_block_bootstrap(
    daily_pnl_arr: np.ndarray,
    block_len: int = 5,
    n_boot: int = 2000,
    initial_capital: float = 1_000_000.0,
    rng: np.random.Generator | None = None,
) -> dict[str, float]:
    """5-session moving-block bootstrap preserving intraday & multi-day autocorrelation."""
    gen = rng or np.random.default_rng(42)
    n = len(daily_pnl_arr)
    if n < block_len * 2 or np.all(daily_pnl_arr == 0.0):
        return {
            "boot_pnl_ci95_low": 0.0,
            "boot_pnl_ci95_high": 0.0,
            "boot_prob_pnl_positive_pct": 0.0,
            "boot_sharpe_ci95_low": 0.0,
            "boot_sharpe_ci95_high": 0.0,
        }
    n_blocks = int(math.ceil(n / block_len))
    max_start = n - block_len
    starts = gen.integers(0, max_start + 1, size=(n_boot, n_blocks))
    offsets = np.arange(block_len)
    idx_mat = (starts[:, :, None] + offsets[None, None, :]).reshape(n_boot, n_blocks * block_len)[:, :n]
    samples = daily_pnl_arr[idx_mat]  # shape: (n_boot, n)

    tot_pnls = np.sum(samples, axis=1)
    means = np.mean(samples / initial_capital, axis=1)
    stds = np.std(samples / initial_capital, axis=1, ddof=1)
    sharpes = np.where(stds > 1e-12, (means / stds) * math.sqrt(252.0), 0.0)

    p_lo, p_hi = np.quantile(tot_pnls, [0.025, 0.975])
    s_lo, s_hi = np.quantile(sharpes, [0.025, 0.975])
    prob_pos = float(np.mean(tot_pnls > 0.0) * 100.0)
    return {
        "boot_pnl_ci95_low": round(float(p_lo), 2),
        "boot_pnl_ci95_high": round(float(p_hi), 2),
        "boot_prob_pnl_positive_pct": round(prob_pos, 2),
        "boot_sharpe_ci95_low": round(float(s_lo), 3),
        "boot_sharpe_ci95_high": round(float(s_hi), 3),
    }


def main() -> None:
    t0 = pytime.perf_counter()
    print("[03] Loading Stage-1 & Stage-2 data...")
    manifest = pd.read_csv(PACK_DIR / "run_manifest.csv")
    metrics = pd.read_csv(PACK_DIR / "run_metrics.csv")
    dup_audit = pd.read_csv(PACK_DIR / "duplicate_run_audit.csv")
    ledger = pd.read_parquet(PACK_DIR / "trade_ledger.parquet")

    mm = manifest.merge(
        metrics.drop(columns=[c for c in metrics.columns if c in manifest.columns and c != "run_id"]),
        on="run_id",
        how="left",
    ).merge(
        dup_audit[["run_id", "is_canonical_for_exact_config"]],
        on="run_id",
        how="left",
    )

    # Canonical deduplicated post_orb_range_fix, real NSE, full-archive (1197 sessions) runs
    canon_post = mm[
        (mm["cohort_tag"] == "post_fix_real_nse")
        & (mm["evaluated_sessions_count"] == 1197)
        & (mm["is_canonical_for_exact_config"] == True)
    ].copy()
    print(f"[03] Canonical deduplicated post-fix full-sample NSE runs: {len(canon_post)}")

    # -------------------------------------------------------------------------
    # 1. summary_by_strategy_timeframe.csv
    # -------------------------------------------------------------------------
    stf_rows: list[dict[str, Any]] = []
    for (cap_grp, sid, sname, stf, etf), grp in canon_post.groupby(
        ["capital_group", "strategy_id", "strategy_name", "setup_timeframe", "entry_timeframe"],
        sort=True,
    ):
        grp_s = grp.sort_values("configured_rr")
        best_r = grp_s.sort_values("daily_sharpe_252", ascending=False).iloc[0]
        r15 = grp_s[np.isclose(grp_s["configured_rr"], 1.5)]
        r20 = grp_s[np.isclose(grp_s["configured_rr"], 2.0)]
        r25 = grp_s[np.isclose(grp_s["configured_rr"], 2.5)]

        stf_rows.append({
            "capital_group": cap_grp,
            "initial_capital": float(grp_s["initial_capital"].iloc[0]),
            "strategy_id": sid,
            "strategy_name": sname,
            "setup_timeframe": stf,
            "entry_timeframe": etf,
            "is_mtf": bool(grp_s["is_mtf_strategy"].iloc[0]),
            "persisted_rr_variants_count": len(grp_s),
            "persisted_rr_values": ",".join(str(x) for x in grp_s["configured_rr"].tolist()),
            "representative_run_id": str(best_r["run_id"]),
            "representative_rr": float(best_r["configured_rr"]),
            "trades_min": int(grp_s["total_trades"].min()),
            "trades_max": int(grp_s["total_trades"].max()),
            "skipped_setups_rep": int(best_r["reported_skipped_count"]),
            "net_pnl_min_inr": float(grp_s["net_pnl_inr"].min()),
            "net_pnl_max_inr": float(grp_s["net_pnl_inr"].max()),
            "return_rr1_5_pct": float(r15["total_return_pct"].iloc[0]) if not r15.empty else np.nan,
            "return_rr2_0_pct": float(r20["total_return_pct"].iloc[0]) if not r20.empty else np.nan,
            "return_rr2_5_pct": float(r25["total_return_pct"].iloc[0]) if not r25.empty else np.nan,
            "proforma_futures_return_rep_pct": float(best_r["proforma_futures_return_pct"]),
            "win_rate_min_pct": float(grp_s["win_rate_pct"].min()),
            "win_rate_max_pct": float(grp_s["win_rate_pct"].max()),
            "max_dd_min_pct": float(grp_s["trade_close_max_dd_pct"].min()),
            "max_dd_max_pct": float(grp_s["trade_close_max_dd_pct"].max()),
            "profit_factor_rep": float(best_r["profit_factor"]),
            "expectancy_inr_rep": float(best_r["expectancy_inr"]),
            "expectancy_r_rep": float(best_r["expectancy_r"]),
            "avg_achieved_win_r_rep": float(best_r["avg_achieved_r_winners"]),
            "avg_loss_r_rep": float(best_r["avg_achieved_r_losers"]),
            "daily_sharpe_252_rep": float(best_r["daily_sharpe_252"]),
            "daily_sortino_252_rep": float(best_r["daily_sortino_252"]),
            "calmar_ratio_rep": float(best_r["calmar_ratio"]),
            "top_10_trades_pct_of_net_pnl_rep": best_r["top_10_trades_pct_of_net_pnl"],
        })
    stf_df = pd.DataFrame(stf_rows).sort_values(
        ["initial_capital", "daily_sharpe_252_rep"], ascending=[True, False]
    )
    write_csv_and_parquet(stf_df, PACK_DIR / "summary_by_strategy_timeframe.csv")
    print(f"[03] Wrote summary_by_strategy_timeframe.csv ({len(stf_df)} rows)")

    # -------------------------------------------------------------------------
    # 2. Controlled Single-Factor In-Memory Simulations (Section 7.G)
    # -------------------------------------------------------------------------
    print("[03] Loading cached NSE candles into memory for controlled single-factor experiments...")
    strat_db = sql_df("SELECT id, name, strategy_type, version, parameters_json FROM strategies")
    strat_meta: dict[str, dict[str, Any]] = {}
    for _, sr in strat_db.iterrows():
        strat_meta[str(sr["id"])] = {
            "name": str(sr["name"]),
            "strategy_type": str(sr["strategy_type"]),
            "version": int(sr["version"]),
            "params": json.loads(sr["parameters_json"] or "{}"),
        }

    candle_dicts: dict[str, list[dict[str, Any]]] = {}
    candle_dfs: dict[str, pd.DataFrame] = {}
    for tf in ("3m", "5m", "15m", "30m", "1h"):
        cdf = load_candles_df(tf, REAL_KEY)
        candle_dfs[tf] = cdf
        candle_dicts[tf] = cdf[["time", "open", "high", "low", "close", "volume"]].to_dict("records")

    ref_sessions = sorted(candle_dfs["15m"]["session_date"].unique().tolist())
    sess_idx_map = {s: i for i, s in enumerate(ref_sessions)}
    n_ref_sess = len(ref_sessions)
    range_15m_dicts = candle_dicts["15m"]

    fixed_cfg_10l = BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,
        lot_size=25,
        slippage_points=1.0,
        cost_model=CostModel(brokerage_per_order=20.0),
        intraday_squareoff=True,
        collision_policy="conservative_stop_first",
        skip_if_exceeds_risk_budget=True,
        capital_base="initial_capital",
        execution_model="synthetic_index",
        point_value=1.0,
        max_consecutive_losses=3,
        max_holding_bars=60,
        enable_failed_breakout_exit=True,
        failed_breakout_confirmation_bars=1,
        enable_no_follow_through_exit=True,
        no_follow_through_bars=6,
        no_follow_through_min_r=0.25,
        enable_breakeven_stop=False,
        breakeven_trigger_r=1.0,
    )

    def execute_in_memory(
        exp_family: str,
        varied_factor_name: str,
        varied_factor_value: str,
        setup_label: str,
        sid: str,
        stf: str,
        etf: str,
        param_overrides: dict[str, Any] | None = None,
        cfg_override: BacktestConfig | None = None,
    ) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
        sm = strat_meta[sid]
        stype = sm["strategy_type"]
        p = dict(sm["params"])
        if stype == "orb_version2":
            p["setup_timeframe"] = stf
            p["entry_timeframe"] = etf
        if param_overrides:
            p.update(param_overrides)
        strat_obj = get_strategy_engine(stype, p)
        cfg_use = cfg_override or fixed_cfg_10l

        entry_c = candle_dicts[etf]
        setup_c = candle_dicts[stf] if stype == "orb_version2" else None
        need_range_15m = (stype == "orb_version2" and TF_SECONDS[etf] > 900) or (
            stype != "orb_version2" and TF_SECONDS[etf] > 900
        )
        range_c = range_15m_dicts if need_range_15m else None

        res = run_backtest_simulation(
            strategy=strat_obj,
            strategy_id=sid,
            strategy_name=sm["name"],
            strategy_version=sm["version"],
            instrument_key=REAL_KEY,
            symbol="NIFTY 50",
            timeframe=etf,  # type: ignore[arg-type]
            start_date=date(2022, 1, 3),
            end_date=date(2026, 11, 1),
            candles=entry_c,
            config=cfg_use,
            setup_candles=setup_c,
            range_candles=range_c,
        )

        # Build daily P&L array across all 1,197 sessions & trade-level R distribution
        daily_net = np.zeros(n_ref_sess, dtype=np.float64)
        daily_fut_net = np.zeros(n_ref_sess, dtype=np.float64)

        tr_list = res.trades
        n_t = len(tr_list)
        if n_t > 0:
            ep_a = np.array([t.entry_price for t in tr_list], dtype=np.float64)
            xp_a = np.array([t.exit_price for t in tr_list], dtype=np.float64)
            qty_a = np.array([t.quantity for t in tr_list], dtype=np.float64)
            gp_a = np.array([t.gross_pnl for t in tr_list], dtype=np.float64)
            np_a = np.array([t.net_pnl for t in tr_list], dtype=np.float64)
            pr_a = np.array([t.planned_risk_amount for t in tr_list], dtype=np.float64)
            slp_a = np.array([t.slippage_impact for t in tr_list], dtype=np.float64)
            ex_rsns = [t.exit_reason for t in tr_list]
            sd_strs = [str(t.session_date) for t in tr_list]

            _, fut_tot_c = compute_proforma_futures_taxes(ep_a, xp_a, qty_a, brokerage_per_order=20.0)
            fut_np_a = np.round(gp_a - fut_tot_c, 2)
            r_exact_a = np.divide(np_a, pr_a, out=np.zeros_like(np_a), where=pr_a > 0)

            for sd_s, nv, fnv in zip(sd_strs, np_a, fut_np_a):
                ix_s = sess_idx_map.get(sd_s)
                if ix_s is not None:
                    daily_net[ix_s] += nv
                    daily_fut_net[ix_s] += fnv

            wins_r = r_exact_a[np_a > 0]
            losses_r = r_exact_a[np_a < 0]
            nom_rr = float(p.get("risk_reward_ratio", 2.0))
            pct_reach_nom = float(np.mean(wins_r >= 0.90 * nom_rr) * 100.0) if len(wins_r) > 0 else 0.0
            q10, q25, q50, q75, q90 = np.quantile(r_exact_a, [0.10, 0.25, 0.50, 0.75, 0.90])
            sum_fut_net = round(float(np.sum(fut_np_a)), 2)
            sum_slip = round(float(np.sum(slp_a)), 2)
            c_tgt = sum(1 for x in ex_rsns if x == "TARGET")
            c_sl = sum(1 for x in ex_rsns if x == "STOP_LOSS")
            c_eod = sum(1 for x in ex_rsns if x == "END_OF_DAY")
            c_fb = sum(1 for x in ex_rsns if x == "FAILED_BREAKOUT")
            c_nft = sum(1 for x in ex_rsns if x == "NO_FOLLOW_THROUGH")
            avg_win_r = round(float(np.mean(wins_r)), 4) if len(wins_r) > 0 else 0.0
            med_win_r = round(float(np.median(wins_r)), 4) if len(wins_r) > 0 else 0.0
            avg_loss_r = round(float(np.mean(losses_r)), 4) if len(losses_r) > 0 else 0.0
            exp_r = round(float(np.mean(r_exact_a)), 4)
        else:
            q10 = q25 = q50 = q75 = q90 = 0.0
            pct_reach_nom = 0.0
            sum_fut_net = 0.0
            sum_slip = 0.0
            c_tgt = c_sl = c_eod = c_fb = c_nft = 0
            avg_win_r = med_win_r = avg_loss_r = exp_r = 0.0

        ds = daily_series_sharpe_and_dd(daily_net, initial_capital=cfg_use.initial_capital)
        nom_rr_val = float(p.get("risk_reward_ratio", 2.0))
        theo_be_wr = round((1.0 / (1.0 + nom_rr_val)) * 100.0, 2)

        row_out = {
            "experiment_family": exp_family,
            "varied_factor_name": varied_factor_name,
            "varied_factor_value": varied_factor_value,
            "setup_label": setup_label,
            "strategy_id": sid,
            "strategy_name": sm["name"],
            "setup_timeframe": stf,
            "entry_timeframe": etf,
            "initial_capital": cfg_use.initial_capital,
            "configured_rr": nom_rr_val,
            "stop_method": str(p.get("stop_loss_mode") or p.get("stop_loss_type") or "or_opposite"),
            "entry_mode": str(p.get("entry_mode", "breakout_confirmation")),
            "max_trades_per_day": int(p.get("max_trades_per_day", 1)),
            "enable_failed_breakout_exit": cfg_use.enable_failed_breakout_exit,
            "enable_no_follow_through_exit": cfg_use.enable_no_follow_through_exit,
            "total_trades": n_t,
            "skipped_setups": res.metrics.skipped_trades_count,
            "win_rate_pct": res.metrics.win_rate_pct,
            "theoretical_breakeven_wr_before_costs_pct": theo_be_wr,
            "realized_breakeven_wr_pct": res.metrics.break_even_win_rate_pct,
            "gross_pnl_inr": res.metrics.gross_pnl,
            "total_fees_inr": res.metrics.total_costs,
            "embedded_slippage_inr": sum_slip,
            "net_pnl_inr": res.metrics.net_pnl,
            "total_return_pct": res.metrics.total_return_pct,
            "proforma_futures_net_pnl_inr": sum_fut_net,
            "proforma_futures_return_pct": round((sum_fut_net / cfg_use.initial_capital) * 100.0, 2),
            "profit_factor": res.metrics.profit_factor,
            "expectancy_inr": res.metrics.expectancy_per_trade,
            "expectancy_r": exp_r,
            "avg_achieved_win_r": avg_win_r,
            "median_achieved_win_r": med_win_r,
            "avg_loss_r": avg_loss_r,
            "pct_winners_reaching_90pct_of_nominal_rr": round(pct_reach_nom, 2),
            "realized_r_p10": round(float(q10), 3),
            "realized_r_p25": round(float(q25), 3),
            "realized_r_p50": round(float(q50), 3),
            "realized_r_p75": round(float(q75), 3),
            "realized_r_p90": round(float(q90), 3),
            "trade_close_max_dd_pct": res.metrics.max_drawdown_pct,
            "daily_eod_max_dd_pct": ds["max_dd_pct"],
            "daily_sharpe_252": ds["daily_sharpe_252"],
            "daily_sortino_252": ds["daily_sortino_252"],
            "calmar_ratio": ds["calmar_ratio"],
            "target_exit_pct": round((c_tgt / n_t) * 100.0, 2) if n_t > 0 else 0.0,
            "stop_loss_exit_pct": round((c_sl / n_t) * 100.0, 2) if n_t > 0 else 0.0,
            "eod_exit_pct": round((c_eod / n_t) * 100.0, 2) if n_t > 0 else 0.0,
            "failed_breakout_exit_pct": round((c_fb / n_t) * 100.0, 2) if n_t > 0 else 0.0,
            "no_follow_through_exit_pct": round((c_nft / n_t) * 100.0, 2) if n_t > 0 else 0.0,
        }
        return row_out, daily_net, daily_fut_net

    exp_rows: list[dict[str, Any]] = []
    # Store daily P&L arrays for (setup_label, rr) to run exact walk-forward & bootstrap without re-simulating!
    daily_cache: dict[tuple[str, float], tuple[dict[str, Any], np.ndarray, np.ndarray]] = {}

    print(f"[03] Running 17 x 7 = 119 controlled single-factor R:R simulations in memory...")
    for setup_lbl, sid, stf, etf in CONTROLLED_SETUPS:
        for rr_v in RR_GRID:
            r_dict, d_net, d_fut = execute_in_memory(
                exp_family="SINGLE_FACTOR_RR_SWEEP",
                varied_factor_name="risk_reward_ratio",
                varied_factor_value=f"{rr_v:.2f}",
                setup_label=setup_lbl,
                sid=sid,
                stf=stf,
                etf=etf,
                param_overrides={"risk_reward_ratio": rr_v},
            )
            exp_rows.append(r_dict)
            daily_cache[(setup_lbl, rr_v)] = (r_dict, d_net, d_fut)

    # Single-factor Experiment B: Stop-Loss Method (holding R:R=2.0 fixed!)
    print("[03] Running controlled single-factor Stop-Method & Entry-Mode experiments...")
    for setup_lbl, sid, stf, etf in [
        ("ORB v1 1h", "strat_orb_version1", "1h", "1h"),
        ("ORB v1 30m", "strat_orb_version1", "30m", "30m"),
        ("ORB v1 15m", "strat_orb_version1", "15m", "15m"),
    ]:
        for sl_m in ("or_opposite", "or_midpoint", "breakout_candle", "atr", "fixed_points"):
            r_dict, _, _ = execute_in_memory(
                exp_family="SINGLE_FACTOR_STOP_METHOD",
                varied_factor_name="stop_loss_mode",
                varied_factor_value=sl_m,
                setup_label=setup_lbl,
                sid=sid,
                stf=stf,
                etf=etf,
                param_overrides={"risk_reward_ratio": 2.0, "stop_loss_mode": sl_m, "stop_loss_type": sl_m},
            )
            exp_rows.append(r_dict)

    for setup_lbl, sid, stf, etf in [
        ("India ORB + PDH/PDL 1h", "strat_india_orb_pdh_pdl", "1h", "1h"),
        ("India ORB + PDH/PDL 30m", "strat_india_orb_pdh_pdl", "30m", "30m"),
        ("India ORB + PDH/PDL 15m", "strat_india_orb_pdh_pdl", "15m", "15m"),
    ]:
        for sl_m in ("or_midpoint", "or_opposite", "fixed_points"):
            r_dict, _, _ = execute_in_memory(
                exp_family="SINGLE_FACTOR_STOP_METHOD",
                varied_factor_name="stop_loss_type",
                varied_factor_value=sl_m,
                setup_label=setup_lbl,
                sid=sid,
                stf=stf,
                etf=etf,
                param_overrides={"risk_reward_ratio": 2.0, "stop_loss_type": sl_m},
            )
            exp_rows.append(r_dict)
        # Single-factor test of max_trades_per_day = 1 vs 2 on India ORB at ₹10L (R:R=2.5)
        r_dict_t1, _, _ = execute_in_memory(
            exp_family="SINGLE_FACTOR_MAX_DAILY_TRADES",
            varied_factor_name="max_trades_per_day",
            varied_factor_value="1",
            setup_label=setup_lbl,
            sid=sid,
            stf=stf,
            etf=etf,
            param_overrides={"risk_reward_ratio": 2.5, "max_trades_per_day": 1},
        )
        exp_rows.append(r_dict_t1)

    # Single-factor Experiment C: Entry Mode & Early-Exit Rule Ablation (especially diagnosing MTF 15m->5m!)
    for setup_lbl, sid, stf, etf in [
        ("MTF 1h -> 30m", "strat_orb_version2", "1h", "30m"),
        ("MTF 1h -> 15m", "strat_orb_version2", "1h", "15m"),
        ("MTF 30m -> 15m", "strat_orb_version2", "30m", "15m"),
        ("MTF 15m -> 5m", "strat_orb_version2", "15m", "5m"),
    ]:
        for em in ("breakout_confirmation", "retest_confirmation"):
            r_dict, _, _ = execute_in_memory(
                exp_family="SINGLE_FACTOR_ENTRY_MODE",
                varied_factor_name="entry_mode",
                varied_factor_value=em,
                setup_label=setup_lbl,
                sid=sid,
                stf=stf,
                etf=etf,
                param_overrides={"risk_reward_ratio": 2.0, "entry_mode": em},
            )
            exp_rows.append(r_dict)

        # Single-factor early-exit ablation (holding R:R=2.0 and entry_mode=breakout_confirmation fixed)
        cfg_no_fb = fixed_cfg_10l.model_copy(update={"enable_failed_breakout_exit": False})
        r_nofb, _, _ = execute_in_memory(
            exp_family="SINGLE_FACTOR_EARLY_EXIT_ABLATION",
            varied_factor_name="enable_failed_breakout_exit",
            varied_factor_value="False",
            setup_label=setup_lbl,
            sid=sid,
            stf=stf,
            etf=etf,
            param_overrides={"risk_reward_ratio": 2.0},
            cfg_override=cfg_no_fb,
        )
        exp_rows.append(r_nofb)

        cfg_no_nft = fixed_cfg_10l.model_copy(update={"enable_no_follow_through_exit": False})
        r_nonft, _, _ = execute_in_memory(
            exp_family="SINGLE_FACTOR_EARLY_EXIT_ABLATION",
            varied_factor_name="enable_no_follow_through_exit",
            varied_factor_value="False",
            setup_label=setup_lbl,
            sid=sid,
            stf=stf,
            etf=etf,
            param_overrides={"risk_reward_ratio": 2.0},
            cfg_override=cfg_no_nft,
        )
        exp_rows.append(r_nonft)

    ctrl_df = pd.DataFrame(exp_rows)
    write_csv_and_parquet(ctrl_df, PACK_DIR / "controlled_rr_matrix.csv")
    print(f"[03] Wrote controlled_rr_matrix.csv ({len(ctrl_df)} in-memory experiment rows) ({pytime.perf_counter() - t0:.2f}s)")

    # -------------------------------------------------------------------------
    # 3. summary_by_rr_ratio.csv (Persisted DB Runs + Controlled 7-Point R:R Sweep reconciled)
    # -------------------------------------------------------------------------
    persisted_10l = canon_post[np.isclose(canon_post["initial_capital"], 1_000_000.0)].copy()
    persisted_lookup = {
        (str(r["strategy_id"]), str(r["setup_timeframe"]), str(r["entry_timeframe"]), round(float(r["configured_rr"]), 2)): r
        for _, r in persisted_10l.iterrows()
    }

    rr_sum_rows: list[dict[str, Any]] = []
    rr_sweep_only = ctrl_df[ctrl_df["experiment_family"] == "SINGLE_FACTOR_RR_SWEEP"].copy()
    for _, cr in rr_sweep_only.iterrows():
        key = (
            str(cr["strategy_id"]),
            str(cr["setup_timeframe"]),
            str(cr["entry_timeframe"]),
            round(float(cr["configured_rr"]), 2),
        )
        p_match = persisted_lookup.get(key)
        persisted_rid = str(p_match["run_id"]) if p_match is not None else "CONTROLLED_IN_MEMORY_ONLY"
        persisted_pnl_diff = (
            round(float(cr["net_pnl_inr"]) - float(p_match["net_pnl_inr"]), 2)
            if p_match is not None
            else np.nan
        )
        rr_sum_rows.append({
            "setup_label": cr["setup_label"],
            "strategy_id": cr["strategy_id"],
            "strategy_name": cr["strategy_name"],
            "setup_timeframe": cr["setup_timeframe"],
            "entry_timeframe": cr["entry_timeframe"],
            "initial_capital": cr["initial_capital"],
            "configured_rr": cr["configured_rr"],
            "source_cohort": "PERSISTED_DB_AND_CONTROLLED_VERIFIED" if p_match is not None else "CONTROLLED_IN_MEMORY_SWEEP",
            "persisted_run_id": persisted_rid,
            "persisted_vs_controlled_net_pnl_diff_inr": persisted_pnl_diff,
            "total_trades": cr["total_trades"],
            "win_rate_pct": cr["win_rate_pct"],
            "theoretical_breakeven_wr_pct": cr["theoretical_breakeven_wr_before_costs_pct"],
            "realized_breakeven_wr_pct": cr["realized_breakeven_wr_pct"],
            "net_pnl_inr": cr["net_pnl_inr"],
            "total_return_pct": cr["total_return_pct"],
            "proforma_futures_return_pct": cr["proforma_futures_return_pct"],
            "profit_factor": cr["profit_factor"],
            "expectancy_inr": cr["expectancy_inr"],
            "expectancy_r": cr["expectancy_r"],
            "avg_achieved_win_r": cr["avg_achieved_win_r"],
            "median_achieved_win_r": cr["median_achieved_win_r"],
            "avg_loss_r": cr["avg_loss_r"],
            "pct_winners_reaching_90pct_nominal_rr": cr["pct_winners_reaching_90pct_of_nominal_rr"],
            "realized_r_p25": cr["realized_r_p25"],
            "realized_r_p50": cr["realized_r_p50"],
            "realized_r_p75": cr["realized_r_p75"],
            "realized_r_p90": cr["realized_r_p90"],
            "trade_close_max_dd_pct": cr["trade_close_max_dd_pct"],
            "daily_sharpe_252": cr["daily_sharpe_252"],
            "daily_sortino_252": cr["daily_sortino_252"],
            "calmar_ratio": cr["calmar_ratio"],
            "target_exit_pct": cr["target_exit_pct"],
            "stop_loss_exit_pct": cr["stop_loss_exit_pct"],
            "eod_exit_pct": cr["eod_exit_pct"],
            "failed_breakout_exit_pct": cr["failed_breakout_exit_pct"],
            "no_follow_through_exit_pct": cr["no_follow_through_exit_pct"],
        })
    rr_sum_df = pd.DataFrame(rr_sum_rows)
    write_csv_and_parquet(rr_sum_df, PACK_DIR / "summary_by_rr_ratio.csv")
    print(
        f"[03] Wrote summary_by_rr_ratio.csv ({len(rr_sum_df)} rows; "
        f"max persisted diff={rr_sum_df['persisted_vs_controlled_net_pnl_diff_inr'].abs().max()})"
    )

    # -------------------------------------------------------------------------
    # 4-8. Build 5 Conditional Attribution Summaries on Canonical ₹10L Post-Fix Runs
    # -------------------------------------------------------------------------
    # Select 1 canonical representative persisted ₹10L run per (strategy_id, setup_tf, entry_tf):
    # Prefer R:R = 2.0 where persisted (all 1h, 30m, 15m setups), else R:R = 1.5 (the 5m setups).
    rep_runs_list: list[pd.Series] = []
    for (_, _, _), grp in persisted_10l.groupby(["strategy_id", "setup_timeframe", "entry_timeframe"], sort=True):
        m20 = grp[np.isclose(grp["configured_rr"], 2.0)]
        if not m20.empty:
            rep_runs_list.append(m20.iloc[0])
        else:
            rep_runs_list.append(grp.sort_values("configured_rr", ascending=False).iloc[0])
    rep_runs_df = pd.DataFrame(rep_runs_list)
    rep_run_ids = set(rep_runs_df["run_id"].astype(str).tolist())

    clean_tr = ledger[ledger["run_id"].isin(rep_run_ids)].copy()
    clean_tr["setup_label"] = np.where(
        clean_tr["setup_timeframe"] != clean_tr["entry_timeframe"],
        "MTF " + clean_tr["setup_timeframe"] + " -> " + clean_tr["entry_timeframe"],
        clean_tr["strategy_name"] + " (" + clean_tr["entry_timeframe"] + ")",
    )
    clean_tr["year"] = clean_tr["session_date"].str.slice(0, 4)
    dt_s = pd.to_datetime(clean_tr["session_date"])
    clean_tr["quarter"] = dt_s.dt.year.astype(str) + "Q" + dt_s.dt.quarter.astype(str)

    # PDH/PDL room bucket (strictly causal at entry!)
    room_r = clean_tr["room_to_opposing_pd_in_r"].to_numpy(dtype=np.float64)
    beyond_pd = clean_tr["already_beyond_pd_at_entry"].to_numpy(dtype=bool)
    pd_room_bkt = []
    for bp, rr_rem in zip(beyond_pd, room_r):
        if bp:
            pd_room_bkt.append("01_ALREADY_CLEARED_PDH_OR_PDL (<=0R obstacle)")
        elif np.isnan(rr_rem):
            pd_room_bkt.append("UNKNOWN_FIRST_SESSION")
        elif rr_rem < 1.0:
            pd_room_bkt.append("02_TIGHT_OBSTACLE (<1.0R to PDH/PDL)")
        elif rr_rem <= 2.0:
            pd_room_bkt.append("03_MODERATE_ROOM (1.0R-2.0R to PDH/PDL)")
        else:
            pd_room_bkt.append("04_OPEN_SPACE (>2.0R to PDH/PDL)")
    clean_tr["pd_room_bucket"] = pd_room_bkt

    id_group_cols = [
        "run_id",
        "strategy_id",
        "strategy_name",
        "setup_timeframe",
        "entry_timeframe",
        "configured_rr",
    ]

    # A) summary_by_period.csv (Yearly + Quarterly + User-Highlighted Sub-Periods)
    period_rows: list[dict[str, Any]] = []
    for g_vals, grp in clean_tr.groupby(id_group_cols + ["year"], sort=True):
        st = trade_slice_stats(grp)
        period_rows.append({
            **dict(zip(id_group_cols, g_vals[:6])),
            "period_type": "YEAR",
            "period_label": g_vals[6],
            **st,
        })
    for g_vals, grp in clean_tr.groupby(id_group_cols + ["quarter"], sort=True):
        st = trade_slice_stats(grp)
        period_rows.append({
            **dict(zip(id_group_cols, g_vals[:6])),
            "period_type": "QUARTER",
            "period_label": g_vals[6],
            **st,
        })
    special_windows = [
        ("SUBPERIOD_2022_2023_DEV", "2022-01-01", "2023-12-31"),
        ("SUBPERIOD_2023_2026", "2023-01-01", "2026-11-01"),
        ("SUBPERIOD_2025_2026_OOS", "2025-01-01", "2026-11-01"),
        ("SUBPERIOD_2026_JUN_OCT", "2026-06-01", "2026-11-01"),
        ("SUBPERIOD_2026_OCT_ONLY", "2026-10-01", "2026-11-01"),
    ]
    for g_vals, grp in clean_tr.groupby(id_group_cols, sort=True):
        for w_lbl, d_lo, d_hi in special_windows:
            w_sub = grp[(grp["session_date"] >= d_lo) & (grp["session_date"] <= d_hi)]
            st = trade_slice_stats(w_sub)
            period_rows.append({
                **dict(zip(id_group_cols, g_vals)),
                "period_type": "SPECIAL_WINDOW",
                "period_label": w_lbl,
                **st,
            })
    write_csv_and_parquet(pd.DataFrame(period_rows), PACK_DIR / "summary_by_period.csv")

    # B) summary_by_direction.csv
    dir_rows: list[dict[str, Any]] = []
    for g_vals, grp in clean_tr.groupby(id_group_cols + ["direction"], sort=True):
        dir_rows.append({
            **dict(zip(id_group_cols, g_vals[:6])),
            "direction": g_vals[6],
            **trade_slice_stats(grp),
        })
    write_csv_and_parquet(pd.DataFrame(dir_rows), PACK_DIR / "summary_by_direction.csv")

    # C) summary_by_time_of_day.csv (IST Entry Time Bucket + MTF Confirmation Delay Bucket)
    tod_rows: list[dict[str, Any]] = []
    for g_vals, grp in clean_tr.groupby(id_group_cols + ["entry_time_bucket"], sort=True):
        tod_rows.append({
            **dict(zip(id_group_cols, g_vals[:6])),
            "dimension_type": "ENTRY_TIME_BUCKET_IST",
            "bucket_label": g_vals[6],
            **trade_slice_stats(grp),
        })
    mtf_only = clean_tr[clean_tr["setup_timeframe"] != clean_tr["entry_timeframe"]].copy()
    if not mtf_only.empty:
        delay_m = mtf_only["confirmation_delay_minutes"].to_numpy(dtype=np.float64)
        mtf_only["delay_bucket"] = np.where(
            delay_m <= 5.0,
            "DELAY_0_TO_5_MIN (IMMEDIATE_FIRST_BAR)",
            np.where(
                delay_m <= 15.0,
                "DELAY_6_TO_15_MIN",
                np.where(delay_m <= 30.0, "DELAY_16_TO_30_MIN", "DELAY_GT_30_MIN (LATE_CONFIRMATION)"),
            ),
        )
        for g_vals, grp in mtf_only.groupby(id_group_cols + ["delay_bucket"], sort=True):
            tod_rows.append({
                **dict(zip(id_group_cols, g_vals[:6])),
                "dimension_type": "MTF_CONFIRMATION_DELAY",
                "bucket_label": g_vals[6],
                **trade_slice_stats(grp),
            })
    write_csv_and_parquet(pd.DataFrame(tod_rows), PACK_DIR / "summary_by_time_of_day.csv")

    # D) summary_by_volatility_regime.csv (Prior-Day ATR% Regime + CausalExpanding Tercile + Prior Trend Regime)
    vol_rows: list[dict[str, Any]] = []
    for dim_col, dim_name in [
        ("volatility_regime", "PRIOR_DAY_ATR14_PCT_REGIME"),
        ("volatility_tercile_causal", "CAUSAL_EXPANDING_ATR_TERCILE"),
        ("trend_regime", "PRIOR_DAY_SMA20_SMA50_TREND_REGIME"),
    ]:
        for g_vals, grp in clean_tr.groupby(id_group_cols + [dim_col], sort=True):
            vol_rows.append({
                **dict(zip(id_group_cols, g_vals[:6])),
                "regime_dimension": dim_name,
                "regime_bucket": g_vals[6],
                **trade_slice_stats(grp),
            })
    write_csv_and_parquet(pd.DataFrame(vol_rows), PACK_DIR / "summary_by_volatility_regime.csv")

    # E) summary_by_opening_range.csv (Opening Range Width + Opening Gap + PDH/PDL Room + Same-Day Trade Seq)
    or_rows: list[dict[str, Any]] = []
    for dim_col, dim_name in [
        ("or_width_bucket", "OPENING_RANGE_15M_WIDTH_PCT"),
        ("gap_bucket", "OPENING_GAP_PCT_VS_PREV_CLOSE"),
        ("pd_room_bucket", "CAUSAL_ROOM_TO_OPPOSING_PDH_PDL"),
        ("session_trade_seq", "INTRADAY_TRADE_SEQUENCE_NUMBER"),
    ]:
        for g_vals, grp in clean_tr.groupby(id_group_cols + [dim_col], sort=True):
            or_rows.append({
                **dict(zip(id_group_cols, g_vals[:6])),
                "context_dimension": dim_name,
                "context_bucket": str(g_vals[6]),
                **trade_slice_stats(grp),
            })
    write_csv_and_parquet(pd.DataFrame(or_rows), PACK_DIR / "summary_by_opening_range.csv")
    print(f"[03] Wrote all 5 conditional summary CSVs ({pytime.perf_counter() - t0:.2f}s)")

    # -------------------------------------------------------------------------
    # 9. robustness_walk_forward.csv (Chronological Dev / Val / OOS + Walk-Forward + Day-Block Bootstrap)
    # -------------------------------------------------------------------------
    print("[03] Computing chronological Dev/Val/OOS splits, rolling walk-forward, and 2,000x day-block bootstrap...")
    ref_arr = np.array(ref_sessions)
    mask_dev = (ref_arr >= "2022-01-03") & (ref_arr <= "2023-12-31")
    mask_val = (ref_arr >= "2024-01-01") & (ref_arr <= "2024-12-31")
    mask_oos = (ref_arr >= "2025-01-01") & (ref_arr <= "2026-10-30")
    mask_y22 = (ref_arr >= "2022-01-01") & (ref_arr <= "2022-12-31")
    mask_y23 = (ref_arr >= "2023-01-01") & (ref_arr <= "2023-12-31")
    mask_y24 = mask_val
    mask_y25 = (ref_arr >= "2025-01-01") & (ref_arr <= "2025-12-31")
    mask_y26 = (ref_arr >= "2026-01-01") & (ref_arr <= "2026-10-30")

    rng = np.random.default_rng(42)
    wf_rows: list[dict[str, Any]] = []

    for setup_lbl, sid, stf, etf in CONTROLLED_SETUPS:
        # 1) Fixed-parameter stability & bootstrap for R:R in {1.5, 2.0, 2.5}
        for rr_v in (1.5, 2.0, 2.5):
            r_meta, d_net, d_fut = daily_cache[(setup_lbl, rr_v)]
            s_full = daily_series_sharpe_and_dd(d_net)
            s_dev = daily_series_sharpe_and_dd(d_net[mask_dev])
            s_val = daily_series_sharpe_and_dd(d_net[mask_val])
            s_oos = daily_series_sharpe_and_dd(d_net[mask_oos])
            s_oos_fut = daily_series_sharpe_and_dd(d_fut[mask_oos])

            b_full = moving_block_bootstrap(d_net, block_len=5, n_boot=2000, rng=rng)
            b_full_fut = moving_block_bootstrap(d_fut, block_len=5, n_boot=2000, rng=rng)
            b_oos = moving_block_bootstrap(d_net[mask_oos], block_len=5, n_boot=2000, rng=rng)

            y22_ret = round(float(np.sum(d_net[mask_y22])) / 10_000.0, 2)
            y23_ret = round(float(np.sum(d_net[mask_y23])) / 10_000.0, 2)
            y24_ret = round(float(np.sum(d_net[mask_y24])) / 10_000.0, 2)
            y25_ret = round(float(np.sum(d_net[mask_y25])) / 10_000.0, 2)
            y26_ret = round(float(np.sum(d_net[mask_y26])) / 10_000.0, 2)
            pos_years = sum(1 for yr in (y22_ret, y23_ret, y24_ret, y25_ret, y26_ret) if yr > 0)

            if s_full["net_pnl_inr"] <= 0:
                rob_class = "UNPROFITABLE_FULL_SAMPLE"
            elif b_full["boot_pnl_ci95_low"] > 0 and s_dev["net_pnl_inr"] > 0 and s_val["net_pnl_inr"] > 0 and s_oos["net_pnl_inr"] > 0:
                rob_class = "ROBUST_ALL_THREE_EPOCHS_POSITIVE_AND_95CI_GT_0"
            elif b_full["boot_pnl_ci95_low"] > 0 and pos_years >= 4:
                rob_class = "MODERATELY_ROBUST_95CI_GT_0_MINOR_LATE_SAMPLE_DECAY"
            elif s_dev["net_pnl_inr"] > 0 and s_val["net_pnl_inr"] > 0 and s_oos["net_pnl_inr"] <= 0:
                rob_class = "REGIME_DEPENDENT_2022_2024_POSITIVE_2025_2026_FLAT_OR_NEGATIVE"
            else:
                rob_class = "FRAGILE_95CI_SPANS_ZERO"

            wf_rows.append({
                "evaluation_mode": "FIXED_PARAMETER_CHRONOLOGICAL_SPLIT",
                "setup_label": setup_lbl,
                "strategy_id": sid,
                "setup_timeframe": stf,
                "entry_timeframe": etf,
                "configured_rr_or_rule": str(rr_v),
                "full_2022_2026_sessions": int(n_ref_sess),
                "full_trades": int(r_meta["total_trades"]),
                "full_net_pnl_inr": s_full["net_pnl_inr"],
                "full_return_pct": s_full["return_pct"],
                "full_proforma_futures_return_pct": r_meta["proforma_futures_return_pct"],
                "full_max_dd_pct": r_meta["trade_close_max_dd_pct"],
                "full_daily_sharpe_252": s_full["daily_sharpe_252"],
                "dev_2022_2023_return_pct": s_dev["return_pct"],
                "dev_2022_2023_sharpe": s_dev["daily_sharpe_252"],
                "val_2024_return_pct": s_val["return_pct"],
                "val_2024_sharpe": s_val["daily_sharpe_252"],
                "oos_2025_2026_return_pct": s_oos["return_pct"],
                "oos_2025_2026_proforma_futures_return_pct": s_oos_fut["return_pct"],
                "oos_2025_2026_max_dd_pct": s_oos["max_dd_pct"],
                "oos_2025_2026_sharpe": s_oos["daily_sharpe_252"],
                "ret_2022_pct": y22_ret,
                "ret_2023_pct": y23_ret,
                "ret_2024_pct": y24_ret,
                "ret_2025_pct": y25_ret,
                "ret_2026_ytd_pct": y26_ret,
                "positive_calendar_years_out_of_5": pos_years,
                "full_boot_pnl_ci95_low_inr": b_full["boot_pnl_ci95_low"],
                "full_boot_pnl_ci95_high_inr": b_full["boot_pnl_ci95_high"],
                "full_boot_prob_positive_pct": b_full["boot_prob_pnl_positive_pct"],
                "full_boot_sharpe_ci95_low": b_full["boot_sharpe_ci95_low"],
                "full_boot_sharpe_ci95_high": b_full["boot_sharpe_ci95_high"],
                "full_proforma_futures_prob_positive_pct": b_full_fut["boot_prob_pnl_positive_pct"],
                "oos_boot_pnl_ci95_low_inr": b_oos["boot_pnl_ci95_low"],
                "oos_boot_pnl_ci95_high_inr": b_oos["boot_pnl_ci95_high"],
                "oos_boot_prob_positive_pct": b_oos["boot_prob_pnl_positive_pct"],
                "robustness_classification": rob_class,
            })

        # 2) Rolling Annual Expanding Walk-Forward OOS (2024, 2025, 2026) selecting R:R from RR_GRID
        # strictly on prior training years (zero look-ahead!)
        wf_oos_daily = np.zeros(n_ref_sess, dtype=np.float64)
        wf_oos_fut = np.zeros(n_ref_sess, dtype=np.float64)
        chosen_rrs: list[str] = []
        for test_yr, train_mask, test_mask in [
            ("2024", mask_dev, mask_y24),
            ("2025", mask_dev | mask_y24, mask_y25),
            ("2026", mask_dev | mask_y24 | mask_y25, mask_y26),
        ]:
            best_rr = 2.0
            best_tr_sh = -999.0
            for cand_rr in RR_GRID:
                _, cand_d, _ = daily_cache[(setup_lbl, cand_rr)]
                tr_sh = daily_series_sharpe_and_dd(cand_d[train_mask])["daily_sharpe_252"]
                if tr_sh > best_tr_sh:
                    best_tr_sh = tr_sh
                    best_rr = cand_rr
            chosen_rrs.append(f"{test_yr}:RR={best_rr}")
            _, best_d, best_f = daily_cache[(setup_lbl, best_rr)]
            wf_oos_daily[test_mask] = best_d[test_mask]
            wf_oos_fut[test_mask] = best_f[test_mask]

        mask_wf_all = mask_y24 | mask_y25 | mask_y26
        s_wf_all = daily_series_sharpe_and_dd(wf_oos_daily[mask_wf_all])
        s_wf_24 = daily_series_sharpe_and_dd(wf_oos_daily[mask_y24])
        s_wf_2526 = daily_series_sharpe_and_dd(wf_oos_daily[mask_oos])
        s_wf_2526_fut = daily_series_sharpe_and_dd(wf_oos_fut[mask_oos])
        b_wf = moving_block_bootstrap(wf_oos_daily[mask_wf_all], block_len=5, n_boot=2000, rng=rng)
        b_wf_fut = moving_block_bootstrap(wf_oos_fut[mask_wf_all], block_len=5, n_boot=2000, rng=rng)
        b_wf_2526 = moving_block_bootstrap(wf_oos_daily[mask_oos], block_len=5, n_boot=2000, rng=rng)

        wf_y24 = round(float(np.sum(wf_oos_daily[mask_y24])) / 10_000.0, 2)
        wf_y25 = round(float(np.sum(wf_oos_daily[mask_y25])) / 10_000.0, 2)
        wf_y26 = round(float(np.sum(wf_oos_daily[mask_y26])) / 10_000.0, 2)
        wf_pos_yrs = sum(1 for x in (wf_y24, wf_y25, wf_y26) if x > 0)

        wf_rows.append({
            "evaluation_mode": "ROLLING_WALK_FORWARD_OOS_2024_2026",
            "setup_label": setup_lbl,
            "strategy_id": sid,
            "setup_timeframe": stf,
            "entry_timeframe": etf,
            "configured_rr_or_rule": " | ".join(chosen_rrs),
            "full_2022_2026_sessions": int(np.sum(mask_wf_all)),
            "full_trades": -1,
            "full_net_pnl_inr": s_wf_all["net_pnl_inr"],
            "full_return_pct": s_wf_all["return_pct"],
            "full_proforma_futures_return_pct": round(float(np.sum(wf_oos_fut[mask_wf_all])) / 10_000.0, 2),
            "full_max_dd_pct": s_wf_all["max_dd_pct"],
            "full_daily_sharpe_252": s_wf_all["daily_sharpe_252"],
            "dev_2022_2023_return_pct": np.nan,
            "dev_2022_2023_sharpe": np.nan,
            "val_2024_return_pct": s_wf_24["return_pct"],
            "val_2024_sharpe": s_wf_24["daily_sharpe_252"],
            "oos_2025_2026_return_pct": s_wf_2526["return_pct"],
            "oos_2025_2026_proforma_futures_return_pct": s_wf_2526_fut["return_pct"],
            "oos_2025_2026_max_dd_pct": s_wf_2526["max_dd_pct"],
            "oos_2025_2026_sharpe": s_wf_2526["daily_sharpe_252"],
            "ret_2022_pct": np.nan,
            "ret_2023_pct": np.nan,
            "ret_2024_pct": wf_y24,
            "ret_2025_pct": wf_y25,
            "ret_2026_ytd_pct": wf_y26,
            "positive_calendar_years_out_of_5": wf_pos_yrs,
            "full_boot_pnl_ci95_low_inr": b_wf["boot_pnl_ci95_low"],
            "full_boot_pnl_ci95_high_inr": b_wf["boot_pnl_ci95_high"],
            "full_boot_prob_positive_pct": b_wf["boot_prob_pnl_positive_pct"],
            "full_boot_sharpe_ci95_low": b_wf["boot_sharpe_ci95_low"],
            "full_boot_sharpe_ci95_high": b_wf["boot_sharpe_ci95_high"],
            "full_proforma_futures_prob_positive_pct": b_wf_fut["boot_prob_pnl_positive_pct"],
            "oos_boot_pnl_ci95_low_inr": b_wf_2526["boot_pnl_ci95_low"],
            "oos_boot_pnl_ci95_high_inr": b_wf_2526["boot_pnl_ci95_high"],
            "oos_boot_prob_positive_pct": b_wf_2526["boot_prob_pnl_positive_pct"],
            "robustness_classification": (
                "WALK_FORWARD_OOS_POSITIVE" if s_wf_all["net_pnl_inr"] > 0 else "WALK_FORWARD_OOS_NEGATIVE"
            ),
        })

    wf_df = pd.DataFrame(wf_rows)
    write_csv_and_parquet(wf_df, PACK_DIR / "robustness_walk_forward.csv")
    print(f"[03] Stage 3 complete in {pytime.perf_counter() - t0:.2f}s!")


if __name__ == "__main__":
    main()
