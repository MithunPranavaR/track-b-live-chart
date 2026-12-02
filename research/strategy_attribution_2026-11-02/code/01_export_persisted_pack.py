"""Stage 1: Export all 573 persisted backtest runs, 91,233 trades, 155,253 lifecycle events,
daily equity curves, historical candle coverage, and independently recomputed run metrics.

Strictly READ-ONLY against PostgreSQL. Zero mutations to backend code or DB tables.
"""
from __future__ import annotations

import hashlib
import json
import math
import time as pytime
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from app.services.strategies import get_strategy_engine
from common import (
    BACKEND_DIR,
    CAPITAL_ADDENDUM_CUTOFF_UTC,
    DEMO_KEY,
    EXPECTED_BARS_PER_SESSION,
    IST,
    ORB_FIX_CUTOFF_UTC,
    PACK_DIR,
    REAL_KEY,
    REJECTION_STAGE_MAP,
    TF_SECONDS,
    build_causal_session_context,
    capital_group_label,
    compute_proforma_futures_taxes,
    epoch_s,
    epoch_to_ist_iso,
    epoch_to_utc_iso,
    load_candles_df,
    sha256_file,
    sha256_json,
    sql_df,
    write_csv_and_parquet,
)


def classify_entry_time_bucket(tod_str: str) -> str:
    if not isinstance(tod_str, str) or ":" not in tod_str:
        return "UNKNOWN"
    if tod_str < "09:30":
        return "09:15-09:29 (PRE_FREEZE)"
    if tod_str <= "10:00":
        return "09:30-10:00 (EARLY_MORNING)"
    if tod_str <= "10:30":
        return "10:01-10:30 (MID_MORNING_1)"
    if tod_str <= "11:00":
        return "10:31-11:00 (MID_MORNING_2)"
    if tod_str <= "11:30":
        return "11:01-11:30 (LATE_MORNING_CUTOFF)"
    return "AFTER_11:30 (POST_ORB_CUTOFF)"


def precompute_htf_setup_times(
    setup_df: pd.DataFrame,
    setup_tf: str,
    session_ctx: pd.DataFrame,
    buffer_pts: float = 1.0,
) -> dict[tuple[str, str, str], tuple[int, int]]:
    """Map (engine_epoch, session_date, direction) -> (htf_open_epoch, htf_close_epoch) for MTF runs."""
    setup_sec = TF_SECONDS[setup_tf]
    or_map = session_ctx.set_index("session_date")[["orh_15m", "orl_15m"]].to_dict("index")
    result: dict[tuple[str, str, str], tuple[int, int]] = {}

    for s_date, grp in setup_df.groupby("session_date", sort=False):
        or_info = or_map.get(s_date)
        if not or_info or pd.isna(or_info["orh_15m"]):
            continue
        upper = float(or_info["orh_15m"]) + buffer_pts
        lower = float(or_info["orl_15m"]) - buffer_pts

        times = grp["time"].to_numpy(dtype=np.int64)
        closes = grp["close"].to_numpy(dtype=np.float64)
        tod_mins = grp["tod_min"].to_numpy(dtype=np.int64)

        for epoch_tag in ("post_orb_range_fix", "pre_orb_range_fix"):
            found_l = False
            found_s = False
            for t_open, c_val, tod_m in zip(times, closes, tod_mins):
                close_min = tod_m + (setup_sec // 60)
                if epoch_tag == "post_orb_range_fix":
                    # Causal rule: close_time > 09:30 and close_time <= 11:30
                    if close_min <= (9 * 60 + 30) or close_min > (11 * 60 + 30):
                        continue
                else:
                    # Pre-fix legacy rule skipped HTF bars that opened before 09:30
                    if tod_m < (9 * 60 + 30) or close_min > (11 * 60 + 30):
                        continue
                t_close = int(t_open + setup_sec)
                if not found_l and c_val > upper:
                    result[(epoch_tag, s_date, "LONG")] = (int(t_open), t_close)
                    found_l = True
                if not found_s and c_val < lower:
                    result[(epoch_tag, s_date, "SHORT")] = (int(t_open), t_close)
                    found_s = True
                if found_l and found_s:
                    break
    return result


def main() -> None:
    t0 = pytime.perf_counter()
    print("[01] Loading strategies and persisted backtest_runs from PostgreSQL (read-only)...")

    strategies_sha = sha256_file(BACKEND_DIR / "app" / "services" / "strategies.py")
    backtester_sha = sha256_file(BACKEND_DIR / "app" / "services" / "backtester.py")

    strat_df = sql_df(
        "SELECT id, name, strategy_type, version, parameters_json, created_at, updated_at FROM strategies"
    )
    strat_reg: dict[str, dict[str, Any]] = {}
    for _, row in strat_df.iterrows():
        strat_reg[str(row["id"])] = {
            "name": str(row["name"]),
            "strategy_type": str(row["strategy_type"]),
            "version": int(row["version"]),
            "params": json.loads(row["parameters_json"] or "{}"),
            "created_at": pd.Timestamp(row["created_at"]).tz_convert("UTC"),
            "updated_at": pd.Timestamp(row["updated_at"]).tz_convert("UTC"),
            "immutable": pd.Timestamp(row["created_at"]) == pd.Timestamp(row["updated_at"]),
        }

    runs_raw = sql_df("SELECT * FROM backtest_runs ORDER BY created_at DESC, id ASC")
    n_runs = len(runs_raw)
    print(f"[01] Loaded {n_runs} persisted runs ({pytime.perf_counter() - t0:.2f}s)")

    # Load all cached real NSE candle intervals
    candles_by_tf: dict[str, pd.DataFrame] = {}
    candle_sha_by_tf: dict[str, str] = {}
    for tf in ("3m", "5m", "15m", "30m", "1h"):
        cdf = load_candles_df(tf, REAL_KEY)
        candles_by_tf[tf] = cdf
        payload = cdf[["time", "open", "high", "low", "close"]].to_csv(index=False).encode("utf-8")
        candle_sha_by_tf[tf] = hashlib.sha256(payload).hexdigest()[:16]

    df_15m = candles_by_tf["15m"]
    session_ctx = build_causal_session_context(df_15m)
    ref_sessions = session_ctx["session_date"].tolist()
    ref_sessions_arr = np.array(ref_sessions, dtype="U10")
    print(
        f"[01] Built causal session context across {len(ref_sessions)} NSE sessions "
        f"({ref_sessions[0]} -> {ref_sessions[-1]}) ({pytime.perf_counter() - t0:.2f}s)"
    )

    htf_lookup_by_tf: dict[str, dict[tuple[str, str, str], tuple[int, int]]] = {}
    for stf in ("5m", "15m", "30m", "1h"):
        htf_lookup_by_tf[stf] = precompute_htf_setup_times(candles_by_tf[stf], stf, session_ctx)

    # Load trades to also help verify/cross-check legacy R:R and avg position sizes
    trades_raw = sql_df(
        """
        SELECT *
        FROM backtest_trades
        ORDER BY run_id ASC, trade_number ASC
        """
    )
    print(f"[01] Loaded {len(trades_raw)} persisted executed trades ({pytime.perf_counter() - t0:.2f}s)")

    trade_rr_by_run = (
        trades_raw.groupby("run_id")["planned_rr"].median().to_dict() if not trades_raw.empty else {}
    )
    trade_qty_by_run = (
        trades_raw.groupby("run_id")["quantity"].mean().to_dict() if not trades_raw.empty else {}
    )
    trade_risk_pts_by_run = (
        trades_raw.groupby("run_id")["planned_risk_points"].mean().to_dict() if not trades_raw.empty else {}
    )
    trade_rew_pts_by_run = (
        trades_raw.groupby("run_id")["planned_reward_points"].mean().to_dict() if not trades_raw.empty else {}
    )

    # Compute prior-export rank (1..537 for runs created before the 36 capital-addendum runs at 19:33Z)
    created_utc_series = pd.to_datetime(runs_raw["created_at"], utc=True)
    prior_mask = created_utc_series < CAPITAL_ADDENDUM_CUTOFF_UTC
    prior_ranks: dict[str, int | None] = {}
    p_counter = 0
    for rid, is_prior in zip(runs_raw["id"], prior_mask):
        if is_prior:
            p_counter += 1
            prior_ranks[str(rid)] = p_counter
        else:
            prior_ranks[str(rid)] = None

    # -------------------------------------------------------------------------
    # 1. Build run_manifest.csv & data_coverage.csv
    # -------------------------------------------------------------------------
    manifest_rows: list[dict[str, Any]] = []
    coverage_rows: list[dict[str, Any]] = []
    run_meta_map: dict[str, dict[str, Any]] = {}

    for rank_idx, (_, r) in enumerate(runs_raw.iterrows(), start=1):
        rid = str(r["id"])
        sid = str(r["strategy_id"])
        s_info = strat_reg.get(sid, {})
        stype = s_info.get("strategy_type", "unknown")
        reg_params = dict(s_info.get("params", {}))

        cfg_raw = json.loads(r["config_json"] or "{}")
        snap = cfg_raw.get("config_snapshot") or {}

        created_utc = pd.Timestamp(r["created_at"]).tz_convert("UTC")
        created_ist = created_utc.tz_convert(IST)
        engine_epoch = "post_orb_range_fix" if created_utc >= ORB_FIX_CUTOFF_UTC else "pre_orb_range_fix"

        inst_key = str(r["instrument_key"])
        is_real = inst_key == REAL_KEY
        data_source = "upstox_historical" if is_real else "demo_synthetic"
        if not is_real:
            cohort_tag = "synthetic_demo"
        elif engine_epoch == "post_orb_range_fix":
            cohort_tag = "post_fix_real_nse"
        else:
            cohort_tag = "pre_fix_real_nse"

        disp_tf = str(r["timeframe"])
        raw_setup_tf = r["setup_timeframe"] if pd.notna(r["setup_timeframe"]) else snap.get("setup_timeframe")
        raw_conf_tf = (
            r["confirmation_timeframe"]
            if pd.notna(r["confirmation_timeframe"])
            else snap.get("confirmation_timeframe")
        )
        is_mtf = stype == "orb_version2"

        if is_mtf:
            eff_setup_tf = str(raw_setup_tf or reg_params.get("setup_timeframe") or "15m")
            eff_conf_tf = str(raw_conf_tf or disp_tf)
            eff_entry_tf = disp_tf
            label_status = "mtf_clean"
        else:
            eff_setup_tf = disp_tf
            eff_conf_tf = disp_tf
            eff_entry_tf = disp_tf
            if raw_setup_tf or raw_conf_tf:
                label_status = "single_tf_legacy_polluted_mtf_label"
            else:
                label_status = "single_tf_clean"

        # Determine orb_range_source_timeframe accurately by epoch & timeframe
        if not is_real:
            orb_range_src = eff_entry_tf
        elif stype == "ema_pullback":
            orb_range_src = "not_applicable_ema"
        elif is_mtf:
            if TF_SECONDS.get(eff_entry_tf, 900) <= 900:
                orb_range_src = eff_entry_tf
            else:
                orb_range_src = "15m" if engine_epoch == "post_orb_range_fix" else "missing_blocked_pre_fix"
        else:
            if TF_SECONDS.get(eff_entry_tf, 900) <= 900:
                orb_range_src = eff_entry_tf
            else:
                if engine_epoch == "post_orb_range_fix":
                    orb_range_src = "15m"
                else:
                    orb_range_src = (
                        f"{eff_entry_tf}_lookahead_legacy"
                        if stype == "india_orb_pdh_pdl"
                        else "missing_blocked_pre_fix"
                    )

        affected_by_fix = bool(
            is_real
            and engine_epoch == "pre_orb_range_fix"
            and (
                (is_mtf and TF_SECONDS.get(eff_setup_tf, 900) > 900)
                or ((not is_mtf) and stype != "ema_pullback" and TF_SECONDS.get(eff_entry_tf, 900) > 900)
            )
        )

        # Recover configured R:R with strict provenance
        if pd.notna(r["target_rr"]) and float(r["target_rr"]) > 0:
            rr_val = round(float(r["target_rr"]), 4)
            rr_prov = "VERIFIED_DB_COLUMN"
        elif snap.get("risk_reward_ratio") is not None:
            rr_val = round(float(snap["risk_reward_ratio"]), 4)
            rr_prov = "VERIFIED_CONFIG_SNAPSHOT"
        elif rid in trade_rr_by_run and pd.notna(trade_rr_by_run[rid]):
            rr_val = round(float(trade_rr_by_run[rid]), 4)
            rr_prov = "VERIFIED_FROM_TRADE_PLANNED_RR"
        else:
            rr_val = round(float(reg_params.get("risk_reward_ratio", 2.0)), 4)
            rr_prov = "INFERRED_IMMUTABLE_REGISTRY_DEFAULT"

        # Reconstruct exact effective parameters dictionary via strategy constructor
        override_params = dict(reg_params)
        override_params["risk_reward_ratio"] = rr_val
        if is_mtf:
            override_params["setup_timeframe"] = eff_setup_tf
            override_params["entry_timeframe"] = eff_entry_tf
        try:
            strat_instance = get_strategy_engine(stype, override_params)
            eff_params = dict(strat_instance.parameters)
        except Exception:
            eff_params = override_params

        if snap and s_info.get("immutable", False):
            params_prov = "VERIFIED (config_snapshot + immutable strategies registry row)"
        elif s_info.get("immutable", False):
            params_prov = "INFERRED (immutable strategies registry row; pre-snapshot run)"
        else:
            params_prov = "INFERRED (registry updated after creation)"

        # Dates & actual candle coverage
        stored_start = str(r["start_date"])
        stored_end = str(r["end_date"])
        req_start = str(snap.get("requested_start_date") or stored_start)
        req_end = str(snap.get("requested_end_date") or stored_end)

        if is_real and eff_entry_tf in candles_by_tf:
            cdf = candles_by_tf[eff_entry_tf]
            sub = cdf[(cdf["session_date"] >= req_start) & (cdf["session_date"] <= req_end)]
            if sub.empty:
                sub = cdf[(cdf["session_date"] >= stored_start) & (cdf["session_date"] <= stored_end)]
            if not sub.empty:
                act_start_date = str(sub["session_date"].iloc[0])
                act_end_date = str(sub["session_date"].iloc[-1])
                first_ts = int(sub["time"].iloc[0])
                last_ts = int(sub["time"].iloc[-1])
                act_first_ist = datetime.fromtimestamp(first_ts, tz=IST).strftime("%Y-%m-%dT%H:%M:%S+05:30")
                act_last_ist = datetime.fromtimestamp(last_ts, tz=IST).strftime("%Y-%m-%dT%H:%M:%S+05:30")
                act_first_utc = datetime.fromtimestamp(first_ts, tz= datetime.now().astimezone().tzinfo).astimezone(pd.Timestamp(0, tz="UTC").tz).strftime("%Y-%m-%dT%H:%M:%SZ")
                act_first_utc = pd.Timestamp(first_ts, unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
                act_last_utc = pd.Timestamp(last_ts, unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
                entry_bar_cnt = int(len(sub))
                actual_sessions = sorted(sub["session_date"].unique().tolist())
                dup_cnt = int(sub["time"].duplicated().sum())
                exp_bars = EXPECTED_BARS_PER_SESSION.get(eff_entry_tf, 25)
                bars_per_sess = sub.groupby("session_date").size()
                incomplete_sess = int((bars_per_sess < exp_bars).sum())
                missing_bars = int(np.maximum(0, exp_bars - bars_per_sess).sum())
                # Opening range missing sessions in [09:15, 09:30)
                if TF_SECONDS.get(eff_entry_tf, 900) <= 900:
                    or_sess_cnt = sub[(sub["tod_min"] >= 555) & (sub["tod_min"] < 570)]["session_date"].nunique()
                else:
                    sub_15 = df_15m[(df_15m["session_date"] >= act_start_date) & (df_15m["session_date"] <= act_end_date)]
                    or_sess_cnt = sub_15[(sub_15["tod_min"] >= 555) & (sub_15["tod_min"] < 570)]["session_date"].nunique()
                missing_or_sess = int(len(actual_sessions) - or_sess_cnt)
            else:
                act_start_date = stored_start
                act_end_date = stored_end
                act_first_ist = act_last_ist = act_first_utc = act_last_utc = ""
                entry_bar_cnt = 0
                actual_sessions = []
                dup_cnt = incomplete_sess = missing_bars = missing_or_sess = 0

            ref_in_win = [s for s in ref_sessions if max(req_start, "2022-01-03") <= s <= req_end]
            missing_sess_vs_ref = int(len(set(ref_in_win) - set(actual_sessions)))

            if is_mtf and eff_setup_tf in candles_by_tf:
                sdf = candles_by_tf[eff_setup_tf]
                ssub = sdf[(sdf["session_date"] >= act_start_date) & (sdf["session_date"] <= act_end_date)]
                setup_bar_cnt = int(len(ssub))
            else:
                setup_bar_cnt = entry_bar_cnt
            c_sha = candle_sha_by_tf.get(eff_entry_tf, "")
        else:
            # DEMO:NIFTY50 synthetic series
            daily_json_list = json.loads(r["daily_pnl_json"] or "[]")
            act_start_date = str(snap.get("actual_start_date") or stored_start)
            act_end_date = str(snap.get("actual_end_date") or stored_end)
            act_first_ist = f"{act_start_date}T09:15:00+05:30"
            act_last_ist = f"{act_end_date}T15:15:00+05:30"
            act_first_utc = f"{act_start_date}T03:45:00Z"
            act_last_utc = f"{act_end_date}T09:45:00Z"
            entry_bar_cnt = int(snap.get("evaluated_candles_count") or 0)
            setup_bar_cnt = entry_bar_cnt
            actual_sessions = [str(d.get("date")) for d in daily_json_list if d.get("date")]
            ref_in_win = actual_sessions
            missing_sess_vs_ref = 0
            incomplete_sess = 0
            missing_bars = 0
            missing_or_sess = 0
            dup_cnt = 0
            c_sha = "synthetic_demo_procedural_seed"

        pre_2022_clamped = bool(is_real and req_start < "2022-01-01" and act_start_date >= "2022-01-01")
        date_clamped = bool(
            pre_2022_clamped or (act_start_date and abs((pd.Timestamp(act_start_date) - pd.Timestamp(req_start)).days) > 5)
        )

        init_cap = float(r["initial_capital"])
        cap_grp = capital_group_label(init_cap)
        sizing_type = str(r["sizing_type"] or cfg_raw.get("sizing_type", "risk_pct"))
        sizing_val = float(r["sizing_value"] if pd.notna(r["sizing_value"]) else cfg_raw.get("sizing_value", 1.0))
        cap_base = str(cfg_raw.get("capital_base") or snap.get("capital_base") or "initial_capital")
        skip_exceeds = bool(cfg_raw.get("skip_if_exceeds_risk_budget", True))
        lot_sz = int(r["lot_size"] if pd.notna(r["lot_size"]) else cfg_raw.get("lot_size", 25))
        pt_val = float(r["point_value"] if pd.notna(r["point_value"]) else cfg_raw.get("point_value", 1.0))
        exec_model = str(r["execution_model"] or cfg_raw.get("execution_model", "synthetic_index"))
        slip_pts = float(r["slippage_points"] if pd.notna(r["slippage_points"]) else cfg_raw.get("slippage_points", 1.0))
        brok_order = float(
            r["brokerage_per_order"]
            if pd.notna(r["brokerage_per_order"])
            else (cfg_raw.get("cost_model", {}).get("brokerage_per_order", 20.0))
        )
        cost_model_dict = cfg_raw.get("cost_model") or {
            "brokerage_per_order": brok_order,
            "stt_pct": 0.0125,
            "exchange_turnover_pct": 0.00325,
            "gst_pct": 18.0,
            "sebi_charges_pct": 0.0001,
            "stamp_duty_pct": 0.003,
        }
        collision_pol = str(cfg_raw.get("collision_policy", "conservative_stop_first"))
        intra_sq = bool(cfg_raw.get("intraday_squareoff", True))
        max_hold = int(cfg_raw.get("max_holding_bars", 60))
        en_fb = bool(cfg_raw.get("enable_failed_breakout_exit", True))
        fb_bars = int(cfg_raw.get("failed_breakout_confirmation_bars", 1))
        en_nft = bool(cfg_raw.get("enable_no_follow_through_exit", True))
        nft_bars = int(cfg_raw.get("no_follow_through_bars", 6))
        nft_min_r = float(cfg_raw.get("no_follow_through_min_r", 0.25))
        en_be = bool(cfg_raw.get("enable_breakeven_stop", False))
        be_trig_r = float(cfg_raw.get("breakeven_trigger_r", 1.0))
        max_consec = int(eff_params.get("max_consecutive_losses", cfg_raw.get("max_consecutive_losses", 3)))
        streak_scope = str(eff_params.get("loss_streak_scope", cfg_raw.get("loss_streak_scope", "session")))

        stop_method = str(
            eff_params.get("stop_loss_mode") or eff_params.get("stop_loss_type") or snap.get("stop_loss_type") or "or_opposite"
        )
        tot_tr = int(r["total_trades"])
        tot_sk = int(r["skipped_trades_count"] or 0)
        if tot_tr > 0:
            run_status = "COMPLETED_WITH_TRADES"
        elif tot_sk > 0:
            run_status = "COMPLETED_ZERO_TRADES_ALL_REJECTED"
        else:
            run_status = "COMPLETED_NO_SIGNALS"

        # Deterministic configuration hashes:
        # 1) config_no_capital_hash: identical across capital-sensitivity triplets!
        base_cfg_spec = {
            "strategy_id": sid,
            "strategy_version": int(r["strategy_version"]),
            "engine_epoch": engine_epoch,
            "instrument_key": inst_key,
            "setup_tf": eff_setup_tf,
            "entry_tf": eff_entry_tf,
            "effective_params": eff_params,
            "sizing_type": sizing_type,
            "sizing_value": sizing_val,
            "capital_base": cap_base,
            "skip_if_exceeds_risk_budget": skip_exceeds,
            "execution_model": exec_model,
            "point_value": pt_val,
            "lot_size": lot_sz,
            "slippage_points": slip_pts,
            "brokerage_per_order": brok_order,
            "collision_policy": collision_pol,
            "intraday_squareoff": intra_sq,
            "max_holding_bars": max_hold,
            "enable_failed_breakout_exit": en_fb,
            "failed_breakout_confirmation_bars": fb_bars,
            "enable_no_follow_through_exit": en_nft,
            "no_follow_through_bars": nft_bars,
            "no_follow_through_min_r": nft_min_r,
            "enable_breakeven_stop": en_be,
        }
        config_no_cap_hash = sha256_json(base_cfg_spec)
        config_hash = sha256_json({**base_cfg_spec, "initial_capital": init_cap})
        config_period_hash = sha256_json(
            {
                **base_cfg_spec,
                "initial_capital": init_cap,
                "actual_start_date": act_start_date,
                "actual_end_date": act_end_date,
            }
        )

        avg_qty = round(float(trade_qty_by_run.get(rid, 0.0)), 2) if tot_tr > 0 else 0.0
        avg_lots = round(avg_qty / max(1, lot_sz), 2) if tot_tr > 0 else 0.0
        avg_stop_pts = round(float(trade_risk_pts_by_run.get(rid, 0.0)), 2) if tot_tr > 0 else 0.0
        avg_tgt_pts = round(float(trade_rew_pts_by_run.get(rid, 0.0)), 2) if tot_tr > 0 else 0.0

        manifest_rows.append({
            "run_id": rid,
            "leaderboard_rank_latest_573": rank_idx,
            "leaderboard_rank_prior_export": prior_ranks[rid],
            "config_hash": config_hash,
            "config_no_capital_hash": config_no_cap_hash,
            "config_period_hash": config_period_hash,
            "execution_timestamp_utc": created_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "execution_timestamp_ist": created_ist.strftime("%Y-%m-%dT%H:%M:%S.%f+05:30"),
            "engine_epoch": engine_epoch,
            "result_affected_by_orb_range_fix": affected_by_fix,
            "cohort_tag": cohort_tag,
            "strategy_id": sid,
            "strategy_name": str(r["strategy_name"]),
            "strategy_version": int(r["strategy_version"]),
            "strategy_type": stype,
            "code_commit": "unavailable: workspace is not a git repository",
            "strategies_py_sha256": strategies_sha[:16],
            "backtester_py_sha256": backtester_sha[:16],
            "registry_updated_at_utc": s_info["updated_at"].strftime("%Y-%m-%dT%H:%M:%SZ") if s_info else "",
            "registry_immutable_verified": bool(s_info.get("immutable", False)),
            "instrument_key": inst_key,
            "displayed_symbol": str(r["symbol"]),
            "data_source": data_source,
            "tradable_instrument_type": "synthetic_spot_index_points_x_multiplier (spot index not directly executable)",
            "execution_model": exec_model,
            "point_value": pt_val,
            "lot_size": lot_sz,
            "margin_rate_pct": 5.0 if exec_model == "synthetic_index" else 11.0,
            "requested_start_date": req_start,
            "requested_end_date": req_end,
            "stored_start_date": stored_start,
            "stored_end_date": stored_end,
            "actual_candle_start_date": act_start_date,
            "actual_candle_end_date": act_end_date,
            "actual_first_candle_ist": act_first_ist,
            "actual_last_candle_ist": act_last_ist,
            "evaluated_sessions_count": len(actual_sessions),
            "evaluated_candles_count": entry_bar_cnt,
            "date_range_clamped_flag": date_clamped,
            "displayed_timeframe": disp_tf,
            "setup_timeframe": eff_setup_tf,
            "confirmation_timeframe": eff_conf_tf,
            "entry_timeframe": eff_entry_tf,
            "orb_range_source_timeframe": orb_range_src,
            "is_mtf_strategy": is_mtf,
            "timeframe_label_status": label_status,
            "configured_rr": rr_val,
            "rr_provenance": rr_prov,
            "avg_planned_stop_pts": avg_stop_pts,
            "avg_planned_target_pts": avg_tgt_pts,
            "stop_method": stop_method,
            "structural_stop_buffer": eff_params.get("structural_stop_buffer"),
            "fixed_stop_points": eff_params.get("stop_loss_points"),
            "atr_period": eff_params.get("atr_period"),
            "atr_multiplier": eff_params.get("atr_multiplier"),
            "min_stop_distance_points": eff_params.get("min_stop_distance_points"),
            "max_stop_distance_points": eff_params.get("max_stop_distance_points"),
            "max_stop_atr_mult": eff_params.get("max_stop_atr_mult"),
            "entry_mode": eff_params.get("entry_mode", "breakout_confirmation"),
            "entry_confirmation": eff_params.get("entry_confirmation", "candle_close"),
            "breakout_buffer_points": eff_params.get("breakout_buffer_points", 0.0),
            "max_entry_extension_points": eff_params.get("max_entry_extension_points", 0.0),
            "orb_window_minutes": eff_params.get("orb_window_minutes"),
            "permitted_entry_start": eff_params.get("permitted_entry_start"),
            "permitted_entry_end": eff_params.get("permitted_entry_end"),
            "filter_pdh_pdl": bool(eff_params.get("pdh_pdl_filter", False)),
            "pdh_pdl_buffer_pct": eff_params.get("pdh_pdl_buffer_pct"),
            "filter_opposing_pdh_pdl_room": bool(eff_params.get("check_opposing_pdh_pdl_room", False)),
            "filter_range_width": bool(eff_params.get("range_filter_enabled", False)),
            "min_range_points": eff_params.get("min_range_points"),
            "max_range_points": eff_params.get("max_range_points"),
            "filter_ema_fast": eff_params.get("fast_ema"),
            "filter_ema_slow": eff_params.get("slow_ema"),
            "filter_vwap": False,
            "filter_volume": False,
            "initial_capital": init_cap,
            "capital_group": cap_grp,
            "sizing_type": sizing_type,
            "risk_pct": sizing_val if sizing_type == "risk_pct" else None,
            "capital_base": cap_base,
            "skip_if_exceeds_risk_budget": skip_exceeds,
            "avg_quantity_units": avg_qty,
            "avg_lots": avg_lots,
            "brokerage_per_order_inr": brok_order,
            "round_trip_brokerage_inr": round(brok_order * 2.0, 2),
            "slippage_points_per_side": slip_pts,
            "round_trip_slippage_points": round(slip_pts * 2.0, 2),
            "statutory_taxes_applied_in_engine": exec_model != "synthetic_index",
            "cost_model_json": json.dumps(cost_model_dict, sort_keys=True),
            "fill_assumption": "next_bar_open_plus_directional_slippage",
            "collision_policy": collision_pol,
            "intraday_squareoff": intra_sq,
            "intraday_squareoff_time": eff_params.get("intraday_squareoff_time", "15:15"),
            "max_trades_per_day": int(eff_params.get("max_trades_per_day", 1)),
            "max_daily_loss_inr": float(eff_params.get("max_daily_loss", 15000.0)),
            "max_consecutive_losses": max_consec,
            "loss_streak_scope": streak_scope,
            "max_holding_bars": max_hold,
            "enable_failed_breakout_exit": en_fb,
            "failed_breakout_confirmation_bars": fb_bars,
            "enable_no_follow_through_exit": en_nft,
            "no_follow_through_bars": nft_bars,
            "no_follow_through_min_r": nft_min_r,
            "enable_breakeven_stop": en_be,
            "breakeven_trigger_r": be_trig_r,
            "effective_strategy_params_json": json.dumps(eff_params, sort_keys=True),
            "params_provenance": params_prov,
            "status": run_status,
            "reported_total_trades": tot_tr,
            "reported_skipped_count": tot_sk,
            "reported_raw_breakout_candidates": int(r["raw_breakout_candidates_count"] or 0),
            "reported_htf_setups": int(r["htf_setups_count"] or 0),
            "reported_gross_pnl": float(r["gross_pnl"]),
            "reported_total_costs": float(r["total_costs"]),
            "reported_net_pnl": float(r["net_pnl"]),
            "reported_return_pct": float(r["total_return_pct"]),
            "reported_win_rate_pct": float(r["win_rate_pct"]),
            "reported_max_dd_pct": float(r["max_drawdown_pct"]),
            "reported_max_dd_amount": float(r["max_drawdown_amount"]),
            "reported_trade_level_sharpe": float(r["sharpe_ratio"]),
        })

        coverage_rows.append({
            "run_id": rid,
            "instrument_key": inst_key,
            "displayed_symbol": str(r["symbol"]),
            "data_provider": data_source,
            "timezone": "Asia/Kolkata (UTC+05:30)",
            "session_open_ist": "09:15",
            "session_close_ist": "15:30",
            "intraday_squareoff_ist": "15:15",
            "requested_start_date": req_start,
            "requested_end_date": req_end,
            "stored_start_date": stored_start,
            "stored_end_date": stored_end,
            "actual_first_candle_ist": act_first_ist,
            "actual_last_candle_ist": act_last_ist,
            "actual_first_candle_utc": act_first_utc,
            "actual_last_candle_utc": act_last_utc,
            "pre_2022_request_clamped": pre_2022_clamped,
            "date_range_mismatch_flag": date_clamped,
            "entry_timeframe": eff_entry_tf,
            "entry_candle_count": entry_bar_cnt,
            "setup_timeframe": eff_setup_tf,
            "setup_candle_count": setup_bar_cnt,
            "orb_range_source_timeframe": orb_range_src,
            "reference_15m_sessions_in_post2022_window": len(ref_in_win),
            "actual_sessions_evaluated": len(actual_sessions),
            "missing_sessions_vs_15m_reference": missing_sess_vs_ref,
            "sessions_with_incomplete_bars": incomplete_sess,
            "total_missing_candle_intervals": missing_bars,
            "sessions_missing_0915_0930_opening_range": missing_or_sess,
            "duplicate_candle_timestamps": dup_cnt,
            "candle_series_sha256": c_sha,
        })

        run_meta_map[rid] = {
            **manifest_rows[-1],
            "_actual_sessions": actual_sessions,
            "_daily_pnl_json": r["daily_pnl_json"],
        }

    manifest_df = pd.DataFrame(manifest_rows)
    coverage_df = pd.DataFrame(coverage_rows)
    print(f"[01] Built run_manifest ({len(manifest_df)}) & data_coverage ({len(coverage_df)}) ({pytime.perf_counter() - t0:.2f}s)")

    # -------------------------------------------------------------------------
    # 2. Build trade_ledger.csv & trade_ledger.parquet (Vectorized)
    # -------------------------------------------------------------------------
    tr = trades_raw.copy()
    tr["session_date_str"] = tr["session_date"].astype(str)
    tr["entry_epoch"] = epoch_s(tr["entry_time"])
    tr["exit_epoch"] = epoch_s(tr["exit_time"])
    tr["entry_time_utc"] = epoch_to_utc_iso(tr["entry_epoch"])
    tr["exit_time_utc"] = epoch_to_utc_iso(tr["exit_epoch"])
    tr["entry_time_ist"] = epoch_to_ist_iso(tr["entry_epoch"])
    tr["exit_time_ist"] = epoch_to_ist_iso(tr["exit_epoch"])
    tr["entry_tod_ist"] = tr["entry_time_ist"].str.slice(11, 16)
    tr["entry_time_bucket"] = tr["entry_tod_ist"].map(classify_entry_time_bucket)

    # Sequence number of trade within (run_id, session_date) -> Trade #1 vs Trade #2 on same day!
    tr["session_trade_seq"] = tr.groupby(["run_id", "session_date_str"]).cumcount() + 1

    # Attach run-level metadata columns cleanly
    m_cols = [
        "run_id",
        "strategy_id",
        "strategy_name",
        "strategy_version",
        "strategy_type",
        "engine_epoch",
        "cohort_tag",
        "instrument_key",
        "data_source",
        "setup_timeframe",
        "confirmation_timeframe",
        "entry_timeframe",
        "is_mtf_strategy",
        "initial_capital",
        "capital_group",
        "configured_rr",
        "lot_size",
        "point_value",
        "execution_model",
        "slippage_points_per_side",
        "brokerage_per_order_inr",
        "collision_policy",
        "enable_breakeven_stop",
        "breakeven_trigger_r",
    ]
    tr = tr.merge(manifest_df[m_cols], on="run_id", how="left", suffixes=("_trade_db", ""))

    # Vectorized candle-level context lookup for real NSE trades by entry_timeframe
    n_tr = len(tr)
    sig_epoch_arr = np.zeros(n_tr, dtype=np.int64)
    bar_atr_arr = np.full(n_tr, np.nan, dtype=np.float64)
    day_rng_before_arr = np.full(n_tr, np.nan, dtype=np.float64)
    collision_arr = np.zeros(n_tr, dtype=bool)
    actual_stop_exit_arr = tr["stop_loss"].to_numpy(dtype=np.float64).copy()

    # Check if breakeven stop moved stop_loss to entry_price on any trade
    be_enabled_arr = tr["enable_breakeven_stop"].to_numpy(dtype=bool)
    be_trig_arr = tr["breakeven_trigger_r"].to_numpy(dtype=np.float64)
    mfe_r_arr = tr["mfe_r"].to_numpy(dtype=np.float64)
    ep_arr = tr["entry_price"].to_numpy(dtype=np.float64)
    dir_is_long = (tr["direction"] == "LONG").to_numpy()

    be_moved = be_enabled_arr & (mfe_r_arr >= be_trig_arr)
    if np.any(be_moved):
        actual_stop_exit_arr = np.where(
            be_moved & dir_is_long,
            np.maximum(actual_stop_exit_arr, ep_arr),
            np.where(be_moved & (~dir_is_long), np.minimum(actual_stop_exit_arr, ep_arr), actual_stop_exit_arr),
        )

    tgt_arr = tr["target"].to_numpy(dtype=np.float64)
    real_mask = (tr["instrument_key"] == REAL_KEY).to_numpy()
    slip_init_arr = tr["slippage_points_per_side"].to_numpy(dtype=np.float64)
    sig_price_arr = np.round(ep_arr - np.where(dir_is_long, slip_init_arr, -slip_init_arr), 2)

    for tf, cdf in candles_by_tf.items():
        mask = np.flatnonzero(real_mask & (tr["entry_timeframe"].to_numpy() == tf))
        if len(mask) == 0 or cdf.empty:
            continue
        c_times = cdf["time"].to_numpy(dtype=np.int64)
        c_close = cdf["close"].to_numpy(dtype=np.float64)
        c_high = cdf["high"].to_numpy(dtype=np.float64)
        c_low = cdf["low"].to_numpy(dtype=np.float64)
        c_atr = cdf["bar_atr14"].to_numpy(dtype=np.float64)
        c_drng = cdf["day_range_before_bar"].to_numpy(dtype=np.float64)

        e_epochs = tr["entry_epoch"].to_numpy(dtype=np.int64)[mask]
        x_epochs = tr["exit_epoch"].to_numpy(dtype=np.int64)[mask]

        e_idx = np.clip(np.searchsorted(c_times, e_epochs), 0, len(c_times) - 1)
        s_idx = np.maximum(0, e_idx - 1)
        x_idx = np.clip(np.searchsorted(c_times, x_epochs), 0, len(c_times) - 1)

        sig_epoch_arr[mask] = c_times[s_idx]
        sig_price_arr[mask] = c_close[s_idx]
        bar_atr_arr[mask] = c_atr[s_idx]
        day_rng_before_arr[mask] = c_drng[e_idx]

        xh = c_high[x_idx]
        xl = c_low[x_idx]
        sub_long = dir_is_long[mask]
        sub_tgt = tgt_arr[mask]
        sub_sl = actual_stop_exit_arr[mask]
        hit_t = np.where(sub_long, xh >= sub_tgt, xl <= sub_tgt)
        hit_s = np.where(sub_long, xl <= sub_sl, xh >= sub_sl)
        collision_arr[mask] = hit_t & hit_s

    # For DEMO:NIFTY50 trades, derive signal_epoch = entry_epoch - tf_sec
    demo_idx = np.flatnonzero(~real_mask)
    if len(demo_idx) > 0:
        demo_tfs = tr["entry_timeframe"].iloc[demo_idx].map(lambda x: TF_SECONDS.get(str(x), 900)).to_numpy(dtype=np.int64)
        sig_epoch_arr[demo_idx] = tr["entry_epoch"].to_numpy(dtype=np.int64)[demo_idx] - demo_tfs

    tr["signal_time_utc"] = epoch_to_utc_iso(sig_epoch_arr)
    tr["signal_time_ist"] = epoch_to_ist_iso(sig_epoch_arr)

    # Reconstruct setup_candle_time_ist and confirmation_time_ist
    entry_tf_sec_arr = tr["entry_timeframe"].map(lambda x: TF_SECONDS.get(str(x), 900)).to_numpy(dtype=np.int64)
    conf_close_epoch_arr = sig_epoch_arr + entry_tf_sec_arr
    setup_open_epoch_arr = sig_epoch_arr.copy()
    htf_conf_epoch_arr = conf_close_epoch_arr.copy()

    mtf_real_idx = np.flatnonzero(real_mask & tr["is_mtf_strategy"].to_numpy(dtype=bool))
    if len(mtf_real_idx) > 0:
        stf_vals = tr["setup_timeframe"].to_numpy()
        ep_tags = tr["engine_epoch"].to_numpy()
        sd_vals = tr["session_date_str"].to_numpy()
        dir_vals = tr["direction"].to_numpy()
        for idx_pos in mtf_real_idx:
            stf = str(stf_vals[idx_pos])
            lkp = htf_lookup_by_tf.get(stf, {})
            hit = lkp.get((str(ep_tags[idx_pos]), str(sd_vals[idx_pos]), str(dir_vals[idx_pos])))
            if hit is not None:
                setup_open_epoch_arr[idx_pos] = hit[0]
                htf_conf_epoch_arr[idx_pos] = hit[1]

    tr["setup_candle_time_ist"] = epoch_to_ist_iso(setup_open_epoch_arr)
    tr["htf_setup_confirmed_time_ist"] = epoch_to_ist_iso(htf_conf_epoch_arr)
    tr["confirmation_time_ist"] = epoch_to_ist_iso(conf_close_epoch_arr)
    tr["confirmation_delay_minutes"] = np.where(
        tr["is_mtf_strategy"].to_numpy(dtype=bool),
        np.maximum(0.0, np.round((conf_close_epoch_arr - htf_conf_epoch_arr) / 60.0, 1)),
        0.0,
    )
    tr["timing_provenance"] = np.where(
        real_mask,
        "entry/exit VERIFIED_DB; signal/setup/confirmation RECONSTRUCTED_CAUSALLY_FROM_CACHED_CANDLES",
        "entry/exit VERIFIED_DB; signal DERIVED_SYNTHETIC_DEMO",
    )

    tr["signal_price"] = np.round(sig_price_arr, 2)
    tr["actual_stop_at_exit"] = np.round(actual_stop_exit_arr, 2)
    tr["actual_target_at_exit"] = np.round(tgt_arr, 2)
    tr["same_candle_stop_target_collision"] = collision_arr
    tr["bar_atr14_at_signal"] = bar_atr_arr
    tr["day_range_before_entry_pts"] = day_rng_before_arr

    # Join causal session context ONLY onto real NSE trades!
    ctx_for_join = session_ctx.copy()
    ctx_for_join["instrument_key"] = REAL_KEY
    tr = tr.merge(
        ctx_for_join,
        left_on=["instrument_key", "session_date_str"],
        right_on=["instrument_key", "session_date"],
        how="left",
        suffixes=("", "_ctx"),
    )

    # Position, risk, notional, margin, pro-forma futures costs, ORB & PDH/PDL distances
    qty_arr = tr["quantity"].to_numpy(dtype=np.float64)
    lot_arr = np.maximum(1.0, tr["lot_size"].to_numpy(dtype=np.float64))
    pv_arr = tr["point_value"].to_numpy(dtype=np.float64)
    xp_arr = tr["exit_price"].to_numpy(dtype=np.float64)
    slip_side_arr = tr["slippage_points_per_side"].to_numpy(dtype=np.float64)
    brok_side_arr = tr["brokerage_per_order_inr"].to_numpy(dtype=np.float64)

    tr["num_lots"] = np.round(qty_arr / lot_arr, 2)
    tr["notional_exposure_inr"] = np.round(ep_arr * qty_arr * pv_arr, 2)
    margin_pct_arr = np.where(tr["execution_model"] == "nifty_futures", 0.11, 0.05)
    tr["estimated_margin_inr"] = np.round(tr["notional_exposure_inr"] * margin_pct_arr, 2)

    risk_pts_arr = tr["planned_risk_points"].to_numpy(dtype=np.float64)
    all_in_risk_arr = np.round(
        qty_arr * (risk_pts_arr + 2.0 * slip_side_arr) * pv_arr + (2.0 * brok_side_arr), 2
    )
    tr["all_in_stop_risk_inr"] = all_in_risk_arr
    rb_arr = tr["risk_budget"].to_numpy(dtype=np.float64)
    rb_valid = np.isfinite(rb_arr) & (rb_arr > 0)
    tr["risk_budget_utilization_pct"] = np.round(
        np.divide(all_in_risk_arr * 100.0, rb_arr, out=np.full_like(rb_arr, np.nan), where=rb_valid), 2
    )

    tr["actual_price_move_pts"] = np.round(
        np.where(dir_is_long, xp_arr - ep_arr, ep_arr - xp_arr), 2
    )
    tr["holding_minutes"] = np.round((tr["exit_epoch"] - tr["entry_epoch"]) / 60.0, 1)

    # Exact realized R-multiple (unrounded 4-decimal + DB 2-decimal)
    pr_amt_arr = tr["planned_risk_amount"].to_numpy(dtype=np.float64)
    net_pnl_arr = tr["net_pnl"].to_numpy(dtype=np.float64)
    gross_pnl_arr = tr["gross_pnl"].to_numpy(dtype=np.float64)
    pr_valid = np.isfinite(pr_amt_arr) & (pr_amt_arr > 0)
    tr["realized_r_exact"] = np.round(
        np.divide(net_pnl_arr, pr_amt_arr, out=np.zeros_like(net_pnl_arr), where=pr_valid), 4
    )
    tr["gross_r_exact"] = np.round(
        np.divide(gross_pnl_arr, pr_amt_arr, out=np.zeros_like(gross_pnl_arr), where=pr_valid), 4
    )
    tr["gap_through_stop_gt_1_1r"] = tr["realized_r_exact"] < -1.10

    # Pro-forma NIFTY Futures statutory taxes (to test if edges survive real derivative turnover taxes)
    fut_tax_other, fut_total_costs = compute_proforma_futures_taxes(ep_arr, xp_arr, qty_arr, brokerage_per_order=20.0)
    tr["proforma_futures_statutory_tax_inr"] = fut_tax_other
    tr["proforma_futures_total_cost_inr"] = fut_total_costs
    tr["proforma_futures_net_pnl_inr"] = np.round(gross_pnl_arr - fut_total_costs, 2)

    # ORB breakout distance & causal PDH/PDL room at entry
    orh_arr = tr["orh_15m"].to_numpy(dtype=np.float64)
    orl_arr = tr["orl_15m"].to_numpy(dtype=np.float64)
    tr["breakout_distance_from_or_pts"] = np.round(
        np.where(dir_is_long, ep_arr - orh_arr, orl_arr - ep_arr), 2
    )
    pdh_arr = tr["pdh"].to_numpy(dtype=np.float64)
    pdl_arr = tr["pdl"].to_numpy(dtype=np.float64)
    # Positive room = distance remaining before hitting PDH (for LONG) or PDL (for SHORT);
    # Negative value means price has ALREADY cleared above PDH (LONG) or below PDL (SHORT)!
    room_pts = np.where(dir_is_long, pdh_arr - ep_arr, ep_arr - pdl_arr)
    tr["room_to_opposing_pd_pts"] = np.round(room_pts, 2)
    rp_valid = np.isfinite(risk_pts_arr) & (risk_pts_arr > 0)
    tr["room_to_opposing_pd_in_r"] = np.round(
        np.divide(room_pts, risk_pts_arr, out=np.full_like(room_pts, np.nan), where=rp_valid), 3
    )
    tr["already_beyond_pd_at_entry"] = np.where(
        np.isnan(room_pts), False, room_pts <= 0.0
    )

    ledger_cols = [
        "run_id",
        "id",
        "trade_number",
        "session_trade_seq",
        "strategy_id",
        "strategy_name",
        "strategy_version",
        "strategy_type",
        "engine_epoch",
        "cohort_tag",
        "instrument_key",
        "data_source",
        "initial_capital",
        "capital_group",
        "configured_rr",
        "session_date_str",
        "signal_time_ist",
        "signal_time_utc",
        "setup_candle_time_ist",
        "htf_setup_confirmed_time_ist",
        "confirmation_time_ist",
        "entry_time_ist",
        "entry_time_utc",
        "exit_time_ist",
        "exit_time_utc",
        "entry_tod_ist",
        "entry_time_bucket",
        "confirmation_delay_minutes",
        "timing_provenance",
        "direction",
        "setup_timeframe",
        "confirmation_timeframe",
        "entry_timeframe",
        "signal_price",
        "entry_price",
        "exit_price",
        "stop_loss",
        "target",
        "actual_stop_at_exit",
        "actual_target_at_exit",
        "quantity",
        "lot_size",
        "num_lots",
        "point_value",
        "notional_exposure_inr",
        "estimated_margin_inr",
        "risk_budget",
        "all_in_stop_risk_inr",
        "risk_budget_utilization_pct",
        "exceeds_risk_budget",
        "exit_reason",
        "same_candle_stop_target_collision",
        "collision_policy",
        "gap_through_stop_gt_1_1r",
        "planned_risk_points",
        "planned_risk_amount",
        "actual_price_move_pts",
        "planned_reward_points",
        "planned_reward_amount",
        "planned_rr",
        "gross_pnl",
        "slippage_impact",
        "brokerage",
        "other_charges",
        "brokerage_and_costs",
        "net_pnl",
        "proforma_futures_statutory_tax_inr",
        "proforma_futures_total_cost_inr",
        "proforma_futures_net_pnl_inr",
        "realized_r",
        "realized_r_exact",
        "gross_r_exact",
        "holding_minutes",
        "holding_duration_bars",
        "mfe_points",
        "mfe_r",
        "mae_points",
        "mae_r",
        "orh_15m",
        "orl_15m",
        "or_width_15m_pts",
        "or_width_15m_pct",
        "or_width_over_prior_atr14",
        "or_width_bucket",
        "breakout_distance_from_or_pts",
        "bar_atr14_at_signal",
        "prior_daily_atr14_pts",
        "prior_daily_atr14_pct",
        "opening_gap_pts",
        "opening_gap_pct",
        "gap_bucket",
        "pdh",
        "pdl",
        "room_to_opposing_pd_pts",
        "room_to_opposing_pd_in_r",
        "already_beyond_pd_at_entry",
        "day_range_before_entry_pts",
        "volatility_regime",
        "volatility_tercile_causal",
        "trend_regime",
    ]
    ledger_df = tr[ledger_cols].rename(
        columns={
            "id": "trade_id",
            "session_date_str": "session_date",
            "stop_loss": "initial_stop",
            "target": "initial_target",
            "risk_budget": "risk_budget_inr",
            "collision_policy": "collision_resolution_policy",
            "planned_risk_points": "planned_risk_pts",
            "planned_risk_amount": "planned_risk_inr",
            "planned_reward_points": "planned_reward_pts",
            "planned_reward_amount": "planned_reward_inr",
            "gross_pnl": "gross_pnl_inr",
            "slippage_impact": "embedded_slippage_inr",
            "brokerage": "brokerage_inr",
            "other_charges": "other_charges_inr",
            "brokerage_and_costs": "total_fees_inr",
            "net_pnl": "net_pnl_inr",
            "holding_duration_bars": "holding_bars",
            "mfe_points": "mfe_pts",
            "mae_points": "mae_pts",
            "orh_15m": "orh",
            "orl_15m": "orl",
            "or_width_15m_pts": "or_width_pts",
            "or_width_15m_pct": "or_width_pct",
        }
    )
    print(f"[01] Built trade_ledger ({len(ledger_df)} rows) ({pytime.perf_counter() - t0:.2f}s)")

    # -------------------------------------------------------------------------
    # 3. Build signal_lifecycle.csv + .parquet & signal_lifecycle_summary.csv
    # -------------------------------------------------------------------------
    diag_raw = sql_df(
        """
        SELECT id, run_id, candidate_time, session_date, symbol, direction,
               trigger_price, rejection_reason, details_json
        FROM backtest_candidate_diagnostics
        ORDER BY run_id ASC, candidate_time ASC, id ASC
        """
    )
    print(f"[01] Loaded {len(diag_raw)} persisted rejected candidate diagnostics ({pytime.perf_counter() - t0:.2f}s)")

    # Parse stop_loss, stop_distance, risk_budget from details_json quickly
    sl_vals = np.zeros(len(diag_raw), dtype=np.float64)
    sd_vals = np.zeros(len(diag_raw), dtype=np.float64)
    rb_vals = np.zeros(len(diag_raw), dtype=np.float64)
    for idx_d, dj in enumerate(diag_raw["details_json"]):
        if dj:
            try:
                obj = json.loads(dj)
                sl_vals[idx_d] = float(obj.get("stop_loss") or 0.0)
                sd_vals[idx_d] = float(obj.get("stop_distance") or 0.0)
                rb_vals[idx_d] = float(obj.get("risk_budget") or 0.0)
            except Exception:
                pass

    diag_epochs = epoch_s(diag_raw["candidate_time"])
    diag_df = pd.DataFrame({
        "run_id": diag_raw["run_id"].astype(str),
        "event_id": diag_raw["id"].astype(str),
        "session_date": diag_raw["session_date"].astype(str),
        "event_time_ist": epoch_to_ist_iso(diag_epochs),
        "event_time_utc": epoch_to_utc_iso(diag_epochs),
        "direction": diag_raw["direction"].astype(str),
        "lifecycle_outcome": "REJECTED",
        "rejection_reason": diag_raw["rejection_reason"].astype(str),
        "rejection_stage": diag_raw["rejection_reason"].map(
            lambda x: REJECTION_STAGE_MAP.get(str(x), "OTHER_REJECTION")
        ),
        "price": diag_raw["trigger_price"].astype(float),
        "stop_loss": np.round(sl_vals, 2),
        "stop_distance_pts": np.round(sd_vals, 2),
        "risk_budget_inr": np.round(rb_vals, 2),
        "executed_quantity": 0,
        "realized_net_pnl_inr": 0.0,
        "realized_r_exact": np.nan,
    })

    exec_events_df = pd.DataFrame({
        "run_id": ledger_df["run_id"].astype(str),
        "event_id": ledger_df["trade_id"].astype(str),
        "session_date": ledger_df["session_date"].astype(str),
        "event_time_ist": ledger_df["entry_time_ist"].astype(str),
        "event_time_utc": ledger_df["entry_time_utc"].astype(str),
        "direction": ledger_df["direction"].astype(str),
        "lifecycle_outcome": "EXECUTED",
        "rejection_reason": "NONE",
        "rejection_stage": "EXECUTED",
        "price": ledger_df["entry_price"].astype(float),
        "stop_loss": ledger_df["initial_stop"].astype(float),
        "stop_distance_pts": ledger_df["planned_risk_pts"].astype(float),
        "risk_budget_inr": ledger_df["risk_budget_inr"].astype(float),
        "executed_quantity": ledger_df["quantity"].astype(int),
        "realized_net_pnl_inr": ledger_df["net_pnl_inr"].astype(float),
        "realized_r_exact": ledger_df["realized_r_exact"].astype(float),
    })

    lifecycle_df = pd.concat([diag_df, exec_events_df], ignore_index=True)
    lc_meta_cols = [
        "run_id",
        "strategy_id",
        "strategy_name",
        "engine_epoch",
        "cohort_tag",
        "instrument_key",
        "setup_timeframe",
        "confirmation_timeframe",
        "entry_timeframe",
        "is_mtf_strategy",
        "initial_capital",
        "capital_group",
        "configured_rr",
        "lot_size",
        "point_value",
        "slippage_points_per_side",
        "brokerage_per_order_inr",
    ]
    lifecycle_df = lifecycle_df.merge(manifest_df[lc_meta_cols], on="run_id", how="left")

    # Compute 1-lot minimum all-in risk and lifecycle stage flags
    lc_sd = lifecycle_df["stop_distance_pts"].to_numpy(dtype=np.float64)
    lc_lot = lifecycle_df["lot_size"].to_numpy(dtype=np.float64)
    lc_pv = lifecycle_df["point_value"].to_numpy(dtype=np.float64)
    lc_slip = lifecycle_df["slippage_points_per_side"].to_numpy(dtype=np.float64)
    lc_brok = lifecycle_df["brokerage_per_order_inr"].to_numpy(dtype=np.float64)
    lifecycle_df["min_1lot_all_in_risk_inr"] = np.where(
        lc_sd > 0,
        np.round(lc_lot * (lc_sd + 2.0 * lc_slip) * lc_pv + 2.0 * lc_brok, 2),
        0.0,
    )

    stage_s = lifecycle_df["rejection_stage"]
    rsn_s = lifecycle_df["rejection_reason"]
    is_mtf_lc = lifecycle_df["is_mtf_strategy"].to_numpy(dtype=bool)

    lifecycle_df["raw_htf_breakout_event"] = stage_s != "DATA_OR_TIMEFRAME_GUARD"
    lifecycle_df["ltf_confirmation_result"] = np.where(
        stage_s == "DATA_OR_TIMEFRAME_GUARD",
        "NOT_EVALUATED_MISSING_DATA_OR_TF_GUARD",
        np.where(
            stage_s == "LTF_CONFIRMATION_FAILURE",
            "FAILED_OR_INVALIDATED",
            np.where(is_mtf_lc, "CONFIRMED_LTF", "SINGLE_TF_DIRECT"),
        ),
    )
    lifecycle_df["valid_trade_candidate_produced"] = stage_s.isin([
        "EXECUTED",
        "RISK_MINIMUM_LOT",
        "RISK_MARGIN",
        "RISK_DAILY_LOSS_LIMIT",
        "RISK_CONSECUTIVE_LOSS_LIMIT",
        "SESSION_CUTOFF_OR_DAILY_TRADE_LIMIT",
    ])
    lifecycle_df["blocked_by_daily_limit"] = rsn_s.isin([
        "MAX_DAILY_LOSS_REACHED",
        "MAX_TRADES_PER_DAY_REACHED",
        "MAX_CONSECUTIVE_LOSSES_REACHED",
    ])
    lifecycle_df["blocked_by_session_cutoff"] = rsn_s == "PAST_ENTRY_CUTOFF"
    lifecycle_df["blocked_by_missing_data"] = rsn_s.isin([
        "MISSING_OPENING_RANGE_DATA",
        "TIMEFRAME_EXCEEDS_ORB_WINDOW",
    ])

    lifecycle_df = lifecycle_df.sort_values(["run_id", "event_time_utc", "event_id"]).reset_index(drop=True)

    # Build signal_lifecycle_summary.csv (1 row per run across all 573 runs)
    stage_piv = (
        lifecycle_df.groupby(["run_id", "rejection_stage"]).size().unstack(fill_value=0)
        if not lifecycle_df.empty
        else pd.DataFrame()
    )
    lc_summary_rows: list[dict[str, Any]] = []
    for _, mrow in manifest_df.iterrows():
        rid = str(mrow["run_id"])
        counts = stage_piv.loc[rid].to_dict() if rid in stage_piv.index else {}
        c_exec = int(counts.get("EXECUTED", 0))
        c_min_lot = int(counts.get("RISK_MINIMUM_LOT", 0))
        c_margin = int(counts.get("RISK_MARGIN", 0))
        c_dloss = int(counts.get("RISK_DAILY_LOSS_LIMIT", 0))
        c_closs = int(counts.get("RISK_CONSECUTIVE_LOSS_LIMIT", 0))
        c_stopf = int(counts.get("RISK_STOP_DISTANCE_FILTER", 0))
        c_cutoff = int(counts.get("SESSION_CUTOFF_OR_DAILY_TRADE_LIMIT", 0))
        c_ltf_fail = int(counts.get("LTF_CONFIRMATION_FAILURE", 0))
        c_strat_f = int(counts.get("STRATEGY_BREAKOUT_OR_PDH_FILTER", 0))
        c_data_g = int(counts.get("DATA_OR_TIMEFRAME_GUARD", 0))
        c_other = int(counts.get("OTHER_REJECTION", 0))

        tot_risk_rej = c_min_lot + c_margin + c_dloss + c_closs + c_stopf
        tot_rej = tot_risk_rej + c_cutoff + c_ltf_fail + c_strat_f + c_data_g + c_other
        elig_cand = c_exec + c_min_lot + c_margin + c_dloss + c_closs + c_cutoff
        rep_htf = int(mrow["reported_htf_setups"])
        rep_raw_bo = int(mrow["reported_raw_breakout_candidates"])
        raw_htf = rep_htf if mrow["is_mtf_strategy"] and rep_htf > 0 else (elig_cand + c_stopf + c_strat_f + c_ltf_fail)
        conf_ltf = rep_raw_bo if rep_raw_bo > 0 else (elig_cand + c_stopf)

        lc_summary_rows.append({
            "run_id": rid,
            "leaderboard_rank_latest_573": int(mrow["leaderboard_rank_latest_573"]),
            "strategy_id": mrow["strategy_id"],
            "strategy_name": mrow["strategy_name"],
            "engine_epoch": mrow["engine_epoch"],
            "cohort_tag": mrow["cohort_tag"],
            "instrument_key": mrow["instrument_key"],
            "setup_timeframe": mrow["setup_timeframe"],
            "entry_timeframe": mrow["entry_timeframe"],
            "initial_capital": mrow["initial_capital"],
            "capital_group": mrow["capital_group"],
            "configured_rr": mrow["configured_rr"],
            "raw_htf_setups": raw_htf,
            "confirmed_ltf_setups": conf_ltf,
            "eligible_candidates": elig_cand,
            "risk_min_lot_rejections": c_min_lot,
            "risk_margin_rejections": c_margin,
            "risk_daily_loss_rejections": c_dloss,
            "risk_consec_loss_rejections": c_closs,
            "risk_stop_filter_rejections": c_stopf,
            "total_risk_rejections": tot_risk_rej,
            "session_cutoff_rejections": c_cutoff,
            "ltf_confirmation_rejections": c_ltf_fail,
            "strategy_filter_rejections": c_strat_f,
            "data_or_tf_guard_rejections": c_data_g,
            "other_rejections": c_other,
            "total_rejected_setups": tot_rej,
            "executed_trades": c_exec,
            "reported_skipped_count": int(mrow["reported_skipped_count"]),
            "reported_total_trades": int(mrow["reported_total_trades"]),
            "reconciles_exact": (tot_rej == int(mrow["reported_skipped_count"]))
            and (c_exec == int(mrow["reported_total_trades"])),
        })
    lc_summary_df = pd.DataFrame(lc_summary_rows)
    print(
        f"[01] Built signal_lifecycle ({len(lifecycle_df)}) & summary ({len(lc_summary_df)}); "
        f"exact reconciliation={lc_summary_df['reconciles_exact'].all()} ({pytime.perf_counter() - t0:.2f}s)"
    )

    # -------------------------------------------------------------------------
    # 4. Build daily_equity.csv + .parquet & run_metrics.csv (Independent Recomputation)
    # -------------------------------------------------------------------------
    # Pre-group trade ledger by run_id for fast O(N) per-run metrics & daily series
    ledger_With_win = ledger_df.copy()
    ledger_With_win["is_win"] = (ledger_With_win["net_pnl_inr"] > 0).astype(int)
    ledger_With_win["is_loss"] = (ledger_With_win["net_pnl_inr"] < 0).astype(int)

    daily_trade_agg = (
        ledger_With_win.groupby(["run_id", "session_date"], sort=False)
        .agg(
            trades_count=("net_pnl_inr", "size"),
            winning_trades=("is_win", "sum"),
            losing_trades=("is_loss", "sum"),
            daily_gross_pnl=("gross_pnl_inr", "sum"),
            daily_costs=("total_fees_inr", "sum"),
            daily_net_pnl=("net_pnl_inr", "sum"),
        )
        .reset_index()
    )
    daily_agg_by_run: dict[str, pd.DataFrame] = {
        str(k): grp for k, grp in daily_trade_agg.groupby("run_id", sort=False)
    }
    trades_by_run: dict[str, pd.DataFrame] = {
        str(k): grp for k, grp in ledger_df.groupby("run_id", sort=False)
    }

    daily_chunks: list[pd.DataFrame] = []
    metrics_rows: list[dict[str, Any]] = []

    for _, mrow in manifest_df.iterrows():
        rid = str(mrow["run_id"])
        meta = run_meta_map[rid]
        init_cap = float(mrow["initial_capital"])
        act_sessions = meta["_actual_sessions"]
        r_trades = trades_by_run.get(rid)
        r_dagg = daily_agg_by_run.get(rid)

        if not act_sessions:
            if r_dagg is not None and not r_dagg.empty:
                act_sessions = sorted(r_dagg["session_date"].unique().tolist())
            else:
                act_sessions = [str(mrow["actual_candle_start_date"] or mrow["stored_start_date"])]
        elif r_dagg is not None and not r_dagg.empty:
            act_sessions = sorted(set(act_sessions) | set(r_dagg["session_date"].tolist()))

        n_sess = len(act_sessions)
        sess_df = pd.DataFrame({"session_date": act_sessions})
        if r_dagg is not None and not r_dagg.empty:
            sess_df = sess_df.merge(r_dagg, on="session_date", how="left")
        else:
            sess_df["trades_count"] = 0
            sess_df["winning_trades"] = 0
            sess_df["losing_trades"] = 0
            sess_df["daily_gross_pnl"] = 0.0
            sess_df["daily_costs"] = 0.0
            sess_df["daily_net_pnl"] = 0.0

        for ic in ("trades_count", "winning_trades", "losing_trades"):
            sess_df[ic] = sess_df[ic].fillna(0).astype(int)
        for fc in ("daily_gross_pnl", "daily_costs", "daily_net_pnl"):
            sess_df[fc] = np.round(sess_df[fc].fillna(0.0).to_numpy(dtype=np.float64), 2)

        d_net = sess_df["daily_net_pnl"].to_numpy(dtype=np.float64)
        cum_net = np.round(np.cumsum(d_net), 2)
        end_eq = np.round(init_cap + cum_net, 2)
        start_eq = np.empty_like(end_eq)
        start_eq[0] = init_cap
        if len(end_eq) > 1:
            start_eq[1:] = end_eq[:-1]

        d_ret_pct = np.where(start_eq > 0, (d_net / start_eq) * 100.0, 0.0)
        cum_ret_pct = np.round((cum_net / init_cap) * 100.0, 4) if init_cap > 0 else np.zeros_like(cum_net)
        peak_eq = np.maximum(init_cap, np.maximum.accumulate(end_eq))
        cur_dd_inr = np.round(peak_eq - end_eq, 2)
        cur_dd_pct = np.where(peak_eq > 0, (cur_dd_inr / peak_eq) * 100.0, 0.0)
        max_dd_to_date_pct = np.maximum.accumulate(cur_dd_pct)

        chunk = pd.DataFrame({
            "run_id": rid,
            "session_date": sess_df["session_date"],
            "starting_equity": np.round(start_eq, 2),
            "ending_equity": end_eq,
            "daily_gross_pnl": sess_df["daily_gross_pnl"],
            "daily_costs": sess_df["daily_costs"],
            "daily_net_pnl": d_net,
            "daily_return_pct": np.round(d_ret_pct, 5),
            "cumulative_net_pnl": cum_net,
            "cumulative_return_pct": cum_ret_pct,
            "peak_equity": np.round(peak_eq, 2),
            "current_drawdown_inr": cur_dd_inr,
            "current_drawdown_pct": np.round(cur_dd_pct, 4),
            "max_drawdown_to_date_pct": np.round(max_dd_to_date_pct, 4),
            "trades_count": sess_df["trades_count"],
            "winning_trades": sess_df["winning_trades"],
            "losing_trades": sess_df["losing_trades"],
        })
        daily_chunks.append(chunk)

        # Daily equity risk & return ratios (strictly periodic daily return series, rf=0%, sqrt(252))
        eod_max_dd_pct = float(np.max(cur_dd_pct)) if len(cur_dd_pct) > 0 else 0.0
        eod_max_dd_inr = float(np.max(cur_dd_inr)) if len(cur_dd_inr) > 0 else 0.0

        # Drawdown duration & time-to-recovery in trading sessions
        in_dd = cur_dd_inr > 0.0
        max_dd_dur_sess = 0
        max_recov_sess = 0
        cur_dur = 0
        for flag in in_dd:
            if flag:
                cur_dur += 1
                if cur_dur > max_dd_dur_sess:
                    max_dd_dur_sess = cur_dur
            else:
                if cur_dur > max_recov_sess:
                    max_recov_sess = cur_dur
                cur_dur = 0

        # Longest losing streak in sessions (consecutive losing active-trade days)
        max_losing_days_streak = 0
        cur_ld = 0
        for dn in d_net:
            if dn < 0:
                cur_ld += 1
                if cur_ld > max_losing_days_streak:
                    max_losing_days_streak = cur_ld
            elif dn > 0:
                cur_ld = 0

        worst_day_inr = float(np.min(d_net)) if len(d_net) > 0 else 0.0
        worst_day_pct = float(np.min(d_ret_pct)) if len(d_ret_pct) > 0 else 0.0
        best_day_inr = float(np.max(d_net)) if len(d_net) > 0 else 0.0

        daily_sharpe = 0.0
        daily_sortino = 0.0
        if len(d_ret_pct) > 2:
            m_ret = float(np.mean(d_ret_pct))
            sd_ret = float(np.std(d_ret_pct, ddof=1))
            if sd_ret > 1e-12:
                daily_sharpe = round((m_ret / sd_ret) * math.sqrt(252.0), 3)
            downside = np.minimum(0.0, d_ret_pct)
            dd_std = float(math.sqrt(np.mean(downside ** 2)))
            if dd_std > 1e-12:
                daily_sortino = round((m_ret / dd_std) * math.sqrt(252.0), 3)

        years_span = max(n_sess / 252.0, 1.0 / 252.0)

        # Trade-level independent recomputation
        if r_trades is None or r_trades.empty:
            metrics_rows.append({
                "run_id": rid,
                "leaderboard_rank_latest_573": int(mrow["leaderboard_rank_latest_573"]),
                "strategy_id": mrow["strategy_id"],
                "strategy_name": mrow["strategy_name"],
                "engine_epoch": mrow["engine_epoch"],
                "cohort_tag": mrow["cohort_tag"],
                "instrument_key": mrow["instrument_key"],
                "setup_timeframe": mrow["setup_timeframe"],
                "entry_timeframe": mrow["entry_timeframe"],
                "initial_capital": init_cap,
                "capital_group": mrow["capital_group"],
                "configured_rr": mrow["configured_rr"],
                "evaluated_sessions": n_sess,
                "total_trades": 0,
                "winning_trades": 0,
                "losing_trades": 0,
                "win_rate_pct": 0.0,
                "gross_pnl_inr": 0.0,
                "total_fees_inr": 0.0,
                "embedded_slippage_inr": 0.0,
                "net_pnl_inr": 0.0,
                "proforma_futures_total_cost_inr": 0.0,
                "proforma_futures_net_pnl_inr": 0.0,
                "proforma_futures_return_pct": 0.0,
                "total_return_pct": 0.0,
                "annualized_return_simple_pct": 0.0,
                "profit_factor": 0.0,
                "avg_win_inr": 0.0,
                "median_win_inr": 0.0,
                "avg_loss_inr": 0.0,
                "median_loss_inr": 0.0,
                "payoff_ratio_avg_win_loss": 0.0,
                "expectancy_inr": 0.0,
                "expectancy_r": 0.0,
                "avg_achieved_r_winners": 0.0,
                "median_achieved_r_winners": 0.0,
                "avg_achieved_r_losers": 0.0,
                "pct_winners_reaching_90pct_of_nominal_rr": 0.0,
                "realized_r_p10": 0.0,
                "realized_r_p25": 0.0,
                "realized_r_p50": 0.0,
                "realized_r_p75": 0.0,
                "realized_r_p90": 0.0,
                "trade_close_max_dd_pct": 0.0,
                "trade_close_max_dd_inr": 0.0,
                "daily_eod_max_dd_pct": 0.0,
                "daily_eod_max_dd_inr": 0.0,
                "max_dd_duration_sessions": 0,
                "max_recovery_sessions": 0,
                "longest_losing_streak_trades": 0,
                "longest_losing_streak_days": 0,
                "worst_trade_inr": 0.0,
                "worst_trade_r": 0.0,
                "worst_day_inr": 0.0,
                "worst_day_pct": 0.0,
                "best_day_inr": 0.0,
                "tail_loss_p5_r": 0.0,
                "worst_5_trades_pct_of_gross_loss": 0.0,
                "daily_sharpe_252": 0.0,
                "daily_sortino_252": 0.0,
                "calmar_ratio": 0.0,
                "engine_reported_trade_sharpe": float(mrow["reported_trade_level_sharpe"]),
                "avg_slippage_per_trade_inr": 0.0,
                "fees_pct_of_gross_profit": np.nan,
                "all_in_friction_pct_of_gross_profit": np.nan,
                "avg_holding_minutes": 0.0,
                "median_holding_minutes": 0.0,
                "avg_holding_bars": 0.0,
                "total_roundtrip_turnover_inr": 0.0,
                "turnover_multiple_of_capital": 0.0,
                "trades_per_session": 0.0,
                "trades_per_month_21d": 0.0,
                "avg_risk_budget_utilization_pct": np.nan,
                "avg_mfe_r": 0.0,
                "avg_mae_r": 0.0,
                "gap_through_stop_gt_1_1r_count": 0,
                "same_bar_collision_count": 0,
                "exit_target_count": 0,
                "exit_target_net_pnl": 0.0,
                "exit_stop_loss_count": 0,
                "exit_stop_loss_net_pnl": 0.0,
                "exit_eod_count": 0,
                "exit_eod_net_pnl": 0.0,
                "exit_failed_breakout_count": 0,
                "exit_failed_breakout_net_pnl": 0.0,
                "exit_no_follow_through_count": 0,
                "exit_no_follow_through_net_pnl": 0.0,
                "exit_time_stop_count": 0,
                "exit_time_stop_net_pnl": 0.0,
                "top_5_trades_pct_of_gross_wins": 0.0,
                "top_10_trades_pct_of_gross_wins": 0.0,
                "top_5_trades_pct_of_net_pnl": np.nan,
                "top_10_trades_pct_of_net_pnl": np.nan,
            })
            continue

        t_net = r_trades["net_pnl_inr"].to_numpy(dtype=np.float64)
        t_gross = r_trades["gross_pnl_inr"].to_numpy(dtype=np.float64)
        t_fees = r_trades["total_fees_inr"].to_numpy(dtype=np.float64)
        t_slip = r_trades["embedded_slippage_inr"].to_numpy(dtype=np.float64)
        t_r = r_trades["realized_r_exact"].to_numpy(dtype=np.float64)
        t_hold_m = r_trades["holding_minutes"].to_numpy(dtype=np.float64)
        t_hold_b = r_trades["holding_bars"].to_numpy(dtype=np.float64)
        t_notional = r_trades["notional_exposure_inr"].to_numpy(dtype=np.float64)
        t_fut_cost = r_trades["proforma_futures_total_cost_inr"].to_numpy(dtype=np.float64)
        t_fut_net = r_trades["proforma_futures_net_pnl_inr"].to_numpy(dtype=np.float64)

        n_t = len(t_net)
        wins = t_net[t_net > 0]
        losses = t_net[t_net < 0]
        wins_r = t_r[t_net > 0]
        losses_r = t_r[t_net < 0]

        sum_net = round(float(np.sum(t_net)), 2)
        sum_gross = round(float(np.sum(t_gross)), 2)
        sum_fees = round(float(np.sum(t_fees)), 2)
        sum_slip = round(float(np.sum(t_slip)), 2)
        sum_wins = float(np.sum(wins)) if len(wins) > 0 else 0.0
        sum_losses_abs = float(np.abs(np.sum(losses))) if len(losses) > 0 else 0.0

        pf = round(sum_wins / sum_losses_abs, 3) if sum_losses_abs > 0 else (99.0 if sum_wins > 0 else 0.0)
        avg_w = round(float(np.mean(wins)), 2) if len(wins) > 0 else 0.0
        med_w = round(float(np.median(wins)), 2) if len(wins) > 0 else 0.0
        avg_l = round(float(np.mean(np.abs(losses))), 2) if len(losses) > 0 else 0.0
        med_l = round(float(np.median(np.abs(losses))), 2) if len(losses) > 0 else 0.0
        payoff = round(avg_w / avg_l, 3) if avg_l > 0 else 0.0

        tot_ret_pct = round((sum_net / init_cap) * 100.0, 2) if init_cap > 0 else 0.0
        ann_ret_pct = round(tot_ret_pct / years_span, 3)

        # Trade-close equity curve drawdown (exact reproduction of backtester.py lines 1055-1077)
        tc_eq = init_cap + np.cumsum(t_net)
        tc_peak = np.maximum(init_cap, np.maximum.accumulate(tc_eq))
        tc_dd_inr = tc_peak - tc_eq
        tc_dd_pct = np.where(tc_peak > 0, (tc_dd_inr / tc_peak) * 100.0, 0.0)
        tc_max_dd_pct = round(float(np.max(tc_dd_pct)), 2)
        tc_max_dd_inr = round(float(np.max(tc_dd_inr)), 2)

        calmar = round(ann_ret_pct / tc_max_dd_pct, 3) if tc_max_dd_pct > 0 else 0.0

        # Longest consecutive losing streak in trades
        max_ls_tr = 0
        cur_ls = 0
        for v in t_net:
            if v < 0:
                cur_ls += 1
                if cur_ls > max_ls_tr:
                    max_ls_tr = cur_ls
            elif v > 0:
                cur_ls = 0

        nom_rr = float(mrow["configured_rr"])
        pct_win_nom = (
            round(float(np.mean(wins_r >= 0.90 * nom_rr) * 100.0), 2) if len(wins_r) > 0 else 0.0
        )
        q10, q25, q50, q75, q90 = np.quantile(t_r, [0.10, 0.25, 0.50, 0.75, 0.90])
        tail_p5_r = float(np.quantile(t_r, 0.05))

        sorted_desc = np.sort(t_net)[::-1]
        sorted_asc = np.sort(t_net)
        top5_sum = float(np.sum(np.maximum(0.0, sorted_desc[:5])))
        top10_sum = float(np.sum(np.maximum(0.0, sorted_desc[:10])))
        worst5_loss_abs = float(np.abs(np.sum(np.minimum(0.0, sorted_asc[:5]))))

        # Exit reason breakdown
        ex_grp = r_trades.groupby("exit_reason")["net_pnl_inr"].agg(["count", "sum"]).to_dict("index")

        def _ex(name: str) -> tuple[int, float]:
            d = ex_grp.get(name)
            return (int(d["count"]), round(float(d["sum"]), 2)) if d else (0, 0.0)

        c_tgt, p_tgt = _ex("TARGET")
        c_sl, p_sl = _ex("STOP_LOSS")
        c_eod, p_eod = _ex("END_OF_DAY")
        c_fb, p_fb = _ex("FAILED_BREAKOUT")
        c_nft, p_nft = _ex("NO_FOLLOW_THROUGH")
        c_ts, p_ts = _ex("TIME_STOP")

        gross_pos_trades = float(np.sum(np.maximum(0.0, t_gross)))
        roundtrip_turnover = round(float(np.sum(t_notional) * 2.0), 2)

        metrics_rows.append({
            "run_id": rid,
            "leaderboard_rank_latest_573": int(mrow["leaderboard_rank_latest_573"]),
            "strategy_id": mrow["strategy_id"],
            "strategy_name": mrow["strategy_name"],
            "engine_epoch": mrow["engine_epoch"],
            "cohort_tag": mrow["cohort_tag"],
            "instrument_key": mrow["instrument_key"],
            "setup_timeframe": mrow["setup_timeframe"],
            "entry_timeframe": mrow["entry_timeframe"],
            "initial_capital": init_cap,
            "capital_group": mrow["capital_group"],
            "configured_rr": nom_rr,
            "evaluated_sessions": n_sess,
            "total_trades": n_t,
            "winning_trades": int(len(wins)),
            "losing_trades": int(len(losses)),
            "win_rate_pct": round((len(wins) / n_t) * 100.0, 2),
            "gross_pnl_inr": sum_gross,
            "total_fees_inr": sum_fees,
            "embedded_slippage_inr": sum_slip,
            "net_pnl_inr": sum_net,
            "proforma_futures_total_cost_inr": round(float(np.sum(t_fut_cost)), 2),
            "proforma_futures_net_pnl_inr": round(float(np.sum(t_fut_net)), 2),
            "proforma_futures_return_pct": round((float(np.sum(t_fut_net)) / init_cap) * 100.0, 2),
            "total_return_pct": tot_ret_pct,
            "annualized_return_simple_pct": ann_ret_pct,
            "profit_factor": pf,
            "avg_win_inr": avg_w,
            "median_win_inr": med_w,
            "avg_loss_inr": avg_l,
            "median_loss_inr": med_l,
            "payoff_ratio_avg_win_loss": payoff,
            "expectancy_inr": round(sum_net / n_t, 2),
            "expectancy_r": round(float(np.mean(t_r)), 4),
            "avg_achieved_r_winners": round(float(np.mean(wins_r)), 4) if len(wins_r) > 0 else 0.0,
            "median_achieved_r_winners": round(float(np.median(wins_r)), 4) if len(wins_r) > 0 else 0.0,
            "avg_achieved_r_losers": round(float(np.mean(losses_r)), 4) if len(losses_r) > 0 else 0.0,
            "pct_winners_reaching_90pct_of_nominal_rr": pct_win_nom,
            "realized_r_p10": round(float(q10), 3),
            "realized_r_p25": round(float(q25), 3),
            "realized_r_p50": round(float(q50), 3),
            "realized_r_p75": round(float(q75), 3),
            "realized_r_p90": round(float(q90), 3),
            "trade_close_max_dd_pct": tc_max_dd_pct,
            "trade_close_max_dd_inr": tc_max_dd_inr,
            "daily_eod_max_dd_pct": round(eod_max_dd_pct, 2),
            "daily_eod_max_dd_inr": round(eod_max_dd_inr, 2),
            "max_dd_duration_sessions": max_dd_dur_sess,
            "max_recovery_sessions": max_recov_sess,
            "longest_losing_streak_trades": max_ls_tr,
            "longest_losing_streak_days": max_losing_days_streak,
            "worst_trade_inr": round(float(np.min(t_net)), 2),
            "worst_trade_r": round(float(np.min(t_r)), 3),
            "worst_day_inr": round(worst_day_inr, 2),
            "worst_day_pct": round(worst_day_pct, 3),
            "best_day_inr": round(best_day_inr, 2),
            "tail_loss_p5_r": round(tail_p5_r, 3),
            "worst_5_trades_pct_of_gross_loss": round((worst5_loss_abs / sum_losses_abs) * 100.0, 2)
            if sum_losses_abs > 0
            else 0.0,
            "daily_sharpe_252": daily_sharpe,
            "daily_sortino_252": daily_sortino,
            "calmar_ratio": calmar,
            "engine_reported_trade_sharpe": float(mrow["reported_trade_level_sharpe"]),
            "avg_slippage_per_trade_inr": round(sum_slip / n_t, 2),
            "fees_pct_of_gross_profit": round((sum_fees / gross_pos_trades) * 100.0, 2)
            if gross_pos_trades > 0
            else np.nan,
            "all_in_friction_pct_of_gross_profit": round(((sum_fees + sum_slip) / gross_pos_trades) * 100.0, 2)
            if gross_pos_trades > 0
            else np.nan,
            "avg_holding_minutes": round(float(np.mean(t_hold_m)), 1),
            "median_holding_minutes": round(float(np.median(t_hold_m)), 1),
            "avg_holding_bars": round(float(np.mean(t_hold_b)), 2),
            "total_roundtrip_turnover_inr": roundtrip_turnover,
            "turnover_multiple_of_capital": round(roundtrip_turnover / init_cap, 2) if init_cap > 0 else 0.0,
            "trades_per_session": round(n_t / max(1, n_sess), 4),
            "trades_per_month_21d": round((n_t / max(1, n_sess)) * 21.0, 2),
            "avg_risk_budget_utilization_pct": round(
                float(r_trades["risk_budget_utilization_pct"].dropna().mean()), 2
            )
            if r_trades["risk_budget_utilization_pct"].notna().any()
            else np.nan,
            "avg_mfe_r": round(float(r_trades["mfe_r"].mean()), 3),
            "avg_mae_r": round(float(r_trades["mae_r"].mean()), 3),
            "gap_through_stop_gt_1_1r_count": int(r_trades["gap_through_stop_gt_1_1r"].sum()),
            "same_bar_collision_count": int(r_trades["same_candle_stop_target_collision"].sum()),
            "exit_target_count": c_tgt,
            "exit_target_net_pnl": p_tgt,
            "exit_stop_loss_count": c_sl,
            "exit_stop_loss_net_pnl": p_sl,
            "exit_eod_count": c_eod,
            "exit_eod_net_pnl": p_eod,
            "exit_failed_breakout_count": c_fb,
            "exit_failed_breakout_net_pnl": p_fb,
            "exit_no_follow_through_count": c_nft,
            "exit_no_follow_through_net_pnl": p_nft,
            "exit_time_stop_count": c_ts,
            "exit_time_stop_net_pnl": p_ts,
            "top_5_trades_pct_of_gross_wins": round((top5_sum / sum_wins) * 100.0, 2) if sum_wins > 0 else 0.0,
            "top_10_trades_pct_of_gross_wins": round((top10_sum / sum_wins) * 100.0, 2) if sum_wins > 0 else 0.0,
            "top_5_trades_pct_of_net_pnl": round((top5_sum / sum_net) * 100.0, 2) if sum_net > 0 else np.nan,
            "top_10_trades_pct_of_net_pnl": round((top10_sum / sum_net) * 100.0, 2) if sum_net > 0 else np.nan,
        })

    daily_df = pd.concat(daily_chunks, ignore_index=True)
    metrics_df = pd.DataFrame(metrics_rows)
    print(
        f"[01] Built daily_equity ({len(daily_df)} rows) & run_metrics ({len(metrics_df)} rows) "
        f"({pytime.perf_counter() - t0:.2f}s)"
    )

    # -------------------------------------------------------------------------
    # 5. Write Stage-1 CSV & Parquet Deliverables
    # -------------------------------------------------------------------------
    print("[01] Writing CSV & Parquet deliverables...")
    write_csv_and_parquet(manifest_df, PACK_DIR / "run_manifest.csv")
    write_csv_and_parquet(coverage_df, PACK_DIR / "data_coverage.csv")
    write_csv_and_parquet(
        ledger_df,
        PACK_DIR / "trade_ledger.csv",
        PACK_DIR / "trade_ledger.parquet",
    )
    write_csv_and_parquet(
        lifecycle_df,
        PACK_DIR / "signal_lifecycle.csv",
        PACK_DIR / "signal_lifecycle.parquet",
    )
    write_csv_and_parquet(lc_summary_df, PACK_DIR / "signal_lifecycle_summary.csv")
    write_csv_and_parquet(
        daily_df,
        PACK_DIR / "daily_equity.csv",
        PACK_DIR / "daily_equity.parquet",
    )
    write_csv_and_parquet(metrics_df, PACK_DIR / "run_metrics.csv")
    print(f"[01] Stage 1 complete in {pytime.perf_counter() - t0:.2f}s!")


if __name__ == "__main__":
    main()
