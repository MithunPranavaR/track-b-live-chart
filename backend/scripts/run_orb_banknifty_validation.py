"""Workstream 4 — Frozen Cross-Instrument Validation on BANKNIFTY + Actual NSE_FO Futures Execution Study.

Executes two strictly separated studies without modifying or tuning any NIFTY-calibrated parameters:

Part A — Frozen Cross-Instrument Validation on `NSE_INDEX|Nifty Bank` (2022-01-03 to 2026-11-06):
- Verifies 15m and 30m candle stream integrity (monotonicity, session parity, 09:15-09:30 OR completeness).
- Evaluates frozen `S1-CANDIDATE`, `S3-CANDIDATE` (both `exchange_clock` and `orb_anchored`), and `S5-CANDIDATE`
  alongside their parent baselines (`S1-BASE`, `S1-BUF-C`, `S3-BASE`, `V23-A`) and immutable controls (`v0.2`, `v2.2`).
- Reports all 5 transfer dimensions:
  (A) Failure prevention (`FAILED_BREAKOUT`, `NO_FOLLOW_THROUGH`, `FB+NFT`, `MFE < 0.25R`, `1.5R` targets)
  (B) Directional `LONG` vs `SHORT` consistency (`completed_htf_ema` portability)
  (C) Entry-time window consistency (`10:15` & `11:15` vs `10:30-11:00` chop)
  (D) Volatility & price-scale portability (NIFTY fixed-point OR width & extension gates vs ATR-scaled rules)
  (E) Risk-adjusted metrics, chronological splits (`2022-23`, `2024`, `2025`, `2026`), and 3-population counterfactuals.

Part B — Separate BANKNIFTY & NIFTY Futures Execution Study:
- B.1 Full 2022-2026 statutory futures cost & NSE contract lot-size (`lot_size=30` + historical `25/15/30` schedule) study.
- B.2 Direct OHLC backtest on actual traded `NSE_FO` futures candles (`NSE_FO|61466` BANKNIFTY FUT 23 NOV 26, `lot_size=30`,
  and `NSE_FO|61471` NIFTY FUT 23 NOV 26, `lot_size=65`) vs simultaneous spot index candles over their active traded sessions,
  measuring futures-to-spot basis, Opening Range width divergence, signal concordance, risk-budget sizing, and statutory charges.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import inspect
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import config as app_config  # noqa: E402
from app.providers.upstox import UpstoxClient  # noqa: E402
from app.schemas.market import BacktestConfig, BacktestRunOut, CostModel, TradeOut  # noqa: E402
from app.services.backtester import calculate_indian_trading_costs_breakdown, run_backtest_simulation  # noqa: E402
from app.services.market_data import get_historical_candles_coalesced, shutdown_market_data  # noqa: E402
from app.services.orb_research import (  # noqa: E402
    compare_ablation_pair,
    evaluate_run_counterfactuals,
    summarize_orb_run,
)
from app.services.strategies import (  # noqa: E402
    OrbVersion2_2Strategy,
    OrbVersion2Strategy,
    OrbVersion2Strategy_DirectionalTiming,
    OrbVersion2Strategy_DirectionalTiming_WF1,
    OrbVersion2Strategy_FailedBreakouts,
    OrbVersion2Strategy_FailedBreakouts_WF1,
    OrbVersion2Strategy_v2_3,
    OrbVersion2Strategy_v2_3_Pruned_WF1,
)

IST = ZoneInfo("Asia/Kolkata")
START_DATE = date(2022, 1, 3)
END_DATE = date(2026, 11, 6)

BN_INSTRUMENT_KEY = "NSE_INDEX|Nifty Bank"
BN_SYMBOL = "BANKNIFTY"

NIFTY_INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"
NIFTY_SYMBOL = "NIFTY 50"

ACTIVE_FUTURES_CONTRACTS = [
    {
        "code": "BANKNIFTY_NOV26_FUT",
        "futures_key": "NSE_FO|61466",
        "futures_symbol": "BANKNIFTY FUT 23 NOV 26",
        "spot_key": BN_INSTRUMENT_KEY,
        "spot_symbol": BN_SYMBOL,
        "lot_size": 30,
        "fetch_start": date(2026, 8, 1),
        "fetch_end": END_DATE,
    },
    {
        "code": "NIFTY_NOV26_FUT",
        "futures_key": "NSE_FO|61471",
        "futures_symbol": "NIFTY FUT 23 NOV 26",
        "spot_key": NIFTY_INSTRUMENT_KEY,
        "spot_symbol": NIFTY_SYMBOL,
        "lot_size": 65,
        "fetch_start": date(2026, 8, 1),
        "fetch_end": END_DATE,
    },
]


def verify_control_immutability() -> dict[str, str]:
    h02 = hashlib.sha256(inspect.getsource(OrbVersion2Strategy).encode()).hexdigest()
    h22 = hashlib.sha256(inspect.getsource(OrbVersion2_2Strategy).encode()).hexdigest()
    assert h02 == "0ccb22a2f2c44576bcd5990af4f676cf1cf9b02595bfa9d7e6b43e24e05eeb83", f"v0.2 hash mismatch: {h02}"
    assert h22 == "4deacfe647bbe417b3aa7d12c50bb67e560ce66b1dc80ac7f6c37653f60ac771", f"v2.2 hash mismatch: {h22}"
    return {"OrbVersion2Strategy_sha256": h02, "OrbVersion2_2Strategy_sha256": h22}


def build_frozen_config(
    execution_model: str = "synthetic_index",
    lot_size: int = 25,
) -> BacktestConfig:
    return BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,
        capital_base="initial_capital",
        lot_size=lot_size,
        skip_if_exceeds_risk_budget=True,
        slippage_points=1.0,
        target_rr=1.5,
        execution_model=execution_model,  # type: ignore[arg-type]
        point_value=1.0,
        cost_model=CostModel(brokerage_per_order=20.0),
        collision_policy="conservative_stop_first",
        max_trades_per_day=1,
        enable_failed_breakout_exit=True,
        failed_breakout_confirmation_bars=1,
        enable_no_follow_through_exit=True,
        no_follow_through_bars=6,
        no_follow_through_min_r=0.25,
        intraday_squareoff=True,
        max_holding_bars=60,
    )


def verify_stream_integrity(
    ltf_15m: list[dict[str, Any]],
    htf_30m: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify monotonic timestamps, zero duplicates, session parity, and 09:15-09:30 OR statistics."""
    t15 = [int(c["time"]) for c in ltf_15m]
    t30 = [int(c["time"]) for c in htf_30m]
    mono_15 = all(t15[i] < t15[i + 1] for i in range(len(t15) - 1))
    mono_30 = all(t30[i] < t30[i + 1] for i in range(len(t30) - 1))
    assert mono_15 and mono_30, "Timestamp monotonicity or duplicate check failed on BANKNIFTY streams!"

    sessions_15: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in ltf_15m:
        dt_ist = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST)
        sessions_15[dt_ist.date().isoformat()].append(c)

    sessions_30: set[str] = set()
    for c in htf_30m:
        dt_ist = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST)
        sessions_30.add(dt_ist.date().isoformat())

    or_widths: list[float] = []
    sessions_with_0915 = 0
    for s_date, bars in sessions_15.items():
        first_dt = datetime.fromtimestamp(int(bars[0]["time"]), tz=timezone.utc).astimezone(IST)
        if first_dt.hour == 9 and first_dt.minute == 15:
            sessions_with_0915 += 1
            or_widths.append(float(bars[0]["high"]) - float(bars[0]["low"]))

    sorted_widths = sorted(or_widths)
    n_w = len(sorted_widths)
    p25 = round(sorted_widths[int(0.25 * n_w)], 2) if n_w else 0.0
    p50 = round(sorted_widths[int(0.50 * n_w)], 2) if n_w else 0.0
    p75 = round(sorted_widths[int(0.75 * n_w)], 2) if n_w else 0.0
    pct_over_120 = round((sum(1 for w in sorted_widths if w > 120.0) / n_w) * 100.0, 2) if n_w else 0.0
    pct_over_130 = round((sum(1 for w in sorted_widths if w > 130.0) / n_w) * 100.0, 2) if n_w else 0.0

    return {
        "ltf_15m_candles": len(ltf_15m),
        "htf_30m_candles": len(htf_30m),
        "strictly_monotonic_15m": mono_15,
        "strictly_monotonic_30m": mono_30,
        "sessions_15m": len(sessions_15),
        "sessions_30m": len(sessions_30),
        "session_set_parity": set(sessions_15.keys()) == sessions_30,
        "sessions_with_0915_or_bar": sessions_with_0915,
        "banknifty_0915_15m_or_width_pts": {
            "min": round(min(sorted_widths), 2) if n_w else 0.0,
            "p25": p25,
            "median_p50": p50,
            "p75": p75,
            "max": round(max(sorted_widths), 2) if n_w else 0.0,
            "mean": round(sum(sorted_widths) / n_w, 2) if n_w else 0.0,
            "pct_sessions_exceeding_nifty_120pt_cap": pct_over_120,
            "pct_sessions_exceeding_nifty_130pt_cap": pct_over_130,
        },
    }


def _subset_metrics(trades: list[TradeOut]) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "trades": 0,
            "wins": 0,
            "win_rate_pct": 0.0,
            "net_pnl": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "fb_plus_nft_rate_pct": 0.0,
        }
    wins = sum(1 for t in trades if t.net_pnl > 0)
    gp = sum(t.net_pnl for t in trades if t.net_pnl > 0)
    gl = abs(sum(t.net_pnl for t in trades if t.net_pnl < 0))
    pf = round(gp / gl, 2) if gl > 0 else (99.99 if gp > 0 else 0.0)
    fb_nft = sum(1 for t in trades if t.exit_reason in ("FAILED_BREAKOUT", "NO_FOLLOW_THROUGH"))
    return {
        "trades": n,
        "wins": wins,
        "win_rate_pct": round((wins / n) * 100.0, 2),
        "net_pnl": round(sum(t.net_pnl for t in trades), 2),
        "profit_factor": pf,
        "expectancy_r": round(sum(t.realized_r for t in trades) / n, 3),
        "fb_plus_nft_rate_pct": round((fb_nft / n) * 100.0, 2),
    }


def compute_five_transfer_dimensions(run: BacktestRunOut, summary: dict[str, Any]) -> dict[str, Any]:
    """Compute all 5 cross-instrument transfer dimensions for a BANKNIFTY run."""
    trades = run.trades
    # Dimension B: Directional LONG vs SHORT breakdown
    long_trades = [t for t in trades if t.direction == "LONG"]
    short_trades = [t for t in trades if t.direction == "SHORT"]

    # Dimension C: Entry-time IST bucket & exact-slot breakdown
    by_window: dict[str, list[TradeOut]] = defaultdict(list)
    by_exact_slot: dict[str, list[TradeOut]] = defaultdict(list)
    for t in trades:
        et = datetime.fromtimestamp(t.entry_time, tz=timezone.utc).astimezone(IST)
        mins = et.hour * 60 + et.minute
        slot_str = f"{et.hour:02d}:{et.minute:02d}"
        by_exact_slot[slot_str].append(t)
        if mins < 600:
            w = "09:45-10:00"
        elif mins < 630:
            w = "10:00-10:29"
        elif mins <= 665:
            w = "10:30-11:05_chop"
        elif mins <= 690:
            w = "11:06-11:30"
        else:
            w = "11:31+"
        by_window[w].append(t)

    # Dimension D: Volatility & Fixed-Point vs ATR Scale Diagnostics
    rej = dict(run.rejection_breakdown or {})
    total_rej = sum(rej.values())
    atr_vals = [
        float((t.diagnostics or {}).get("atr_value") or 0.0)
        for t in trades
        if (t.diagnostics or {}).get("atr_value") is not None
    ]
    buf_vals = [
        float((t.diagnostics or {}).get("effective_breakout_buffer") or 0.0)
        for t in trades
        if (t.diagnostics or {}).get("effective_breakout_buffer") is not None
    ]
    or_vals = [
        float((t.diagnostics or {}).get("orb_width") or 0.0)
        for t in trades
        if (t.diagnostics or {}).get("orb_width") is not None
    ]

    return {
        "dimension_a_failure_prevention": {
            "failed_breakout_exits": summary["failed_breakout_exits"],
            "failed_breakout_rate_pct": summary["failed_breakout_rate_pct"],
            "no_follow_through_exits": summary["no_follow_through_exits"],
            "no_follow_through_rate_pct": summary["no_follow_through_rate_pct"],
            "fb_plus_nft_exits": summary["fb_plus_nft_exits"],
            "fb_plus_nft_rate_pct": summary["fb_plus_nft_rate_pct"],
            "fb_plus_nft_share_of_losing_pnl_pct": summary["fb_plus_nft_share_of_losing_pnl_pct"],
            "mfe_under_025r_pct": summary["mfe_under_025r_pct"],
            "target_hit_rate_pct": summary["target_hit_rate_pct"],
        },
        "dimension_b_directional_consistency": {
            "LONG": _subset_metrics(long_trades),
            "SHORT": _subset_metrics(short_trades),
        },
        "dimension_c_timing_consistency": {
            "regime_windows": {
                k: _subset_metrics(by_window[k])
                for k in ("09:45-10:00", "10:00-10:29", "10:30-11:05_chop", "11:06-11:30", "11:31+")
                if k in by_window
            },
            "exact_ist_slots": {
                k: _subset_metrics(by_exact_slot[k])
                for k in sorted(by_exact_slot.keys())
            },
        },
        "dimension_d_volatility_scale_portability": {
            "total_rejections": total_rej,
            "or_too_wide_rejections": rej.get("OR_TOO_WIDE", 0),
            "or_too_narrow_rejections": rej.get("OR_TOO_NARROW", 0),
            "overextended_breakout_rejections": rej.get("OVEREXTENDED_BREAKOUT", 0),
            "breakout_buffer_not_cleared_rejections": rej.get("BREAKOUT_BUFFER_NOT_CLEARED", 0),
            "risk_budget_exceeded_skips": rej.get("RISK_BUDGET_EXCEEDED", 0),
            "avg_executed_orb_width_pts": round(sum(or_vals) / len(or_vals), 2) if or_vals else 0.0,
            "avg_executed_atr_pts": round(sum(atr_vals) / len(atr_vals), 2) if atr_vals else 0.0,
            "avg_effective_breakout_buffer_pts": round(sum(buf_vals) / len(buf_vals), 2) if buf_vals else 0.0,
            "avg_entry_extension_pts": summary["avg_entry_extension_pts"],
            "avg_stop_distance_pts": summary["avg_stop_distance_pts"],
        },
        "dimension_e_risk_adjusted_and_splits": {
            "trades": summary["trades"],
            "net_pnl": summary["net_pnl"],
            "win_rate_pct": summary["win_rate_pct"],
            "profit_factor": summary["profit_factor"],
            "expectancy_r": summary["expectancy_r"],
            "max_drawdown_pct": summary["max_drawdown_pct"],
            "avg_mfe_r": summary["avg_mfe_r"],
            "avg_mae_r": summary["avg_mae_r"],
            "walk_forward": summary["walk_forward"],
        },
    }


FROZEN_VALIDATION_SPECS: list[dict[str, Any]] = [
    {
        "code": "CTRL-V02",
        "family": "controls",
        "tier": "control",
        "ref_code": None,
        "desc": "Frozen ORB v0.2 control",
        "cls": OrbVersion2Strategy,
        "params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    {
        "code": "CTRL-V22",
        "family": "controls",
        "tier": "control",
        "ref_code": "CTRL-V02",
        "desc": "Frozen ORB v2.2 control",
        "cls": OrbVersion2_2Strategy,
        "params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    {
        "code": "S1-BASE",
        "family": "failed_breakouts",
        "tier": "baseline",
        "ref_code": "CTRL-V22",
        "desc": "FailedBreakouts parent baseline (frozen NIFTY params)",
        "cls": OrbVersion2Strategy_FailedBreakouts,
        "params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    {
        "code": "S1-BUF-C",
        "family": "failed_breakouts",
        "tier": "ablation_check",
        "ref_code": "S1-BASE",
        "desc": "FailedBreakouts + standalone BUF-C (0.08x ATR buffer, body>=0.30)",
        "cls": OrbVersion2Strategy_FailedBreakouts,
        "params": {
            "setup_timeframe": "30m",
            "entry_timeframe": "15m",
            "risk_reward_ratio": 1.5,
            "min_breakout_buffer_points": 3.0,
            "volatility_buffer_atr_mult": 0.08,
        },
    },
    {
        "code": "S1-CANDIDATE",
        "family": "failed_breakouts",
        "tier": "combined_candidate",
        "ref_code": "S1-BASE",
        "desc": "Promoted ORB FailedBreakouts WF v1 (FB-G body>=0.35 + BUF-C 0.08x ATR)",
        "cls": OrbVersion2Strategy_FailedBreakouts_WF1,
        "params": {},
    },
    {
        "code": "S3-BASE",
        "family": "directional_timing",
        "tier": "baseline",
        "ref_code": "CTRL-V22",
        "desc": "DirectionalTiming parent baseline (frozen NIFTY params)",
        "cls": OrbVersion2Strategy_DirectionalTiming,
        "params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    {
        "code": "S3-CANDIDATE",
        "family": "directional_timing",
        "tier": "combined_candidate",
        "ref_code": "S3-BASE",
        "desc": "Promoted ORB DirectionalTiming WF v1 (completed 30m EMA20, exchange_clock)",
        "cls": OrbVersion2Strategy_DirectionalTiming_WF1,
        "params": {},
    },
    {
        "code": "S3-CAND-ORB0930",
        "family": "directional_timing",
        "tier": "alignment_check",
        "ref_code": "S3-BASE",
        "desc": "ORB DirectionalTiming WF v1 with 09:30 orb_anchored 30m EMA20",
        "cls": OrbVersion2Strategy_DirectionalTiming_WF1,
        "params": {"htf_ema_alignment": "orb_anchored"},
    },
    {
        "code": "V23-A",
        "family": "v2_3",
        "tier": "baseline",
        "ref_code": "CTRL-V22",
        "desc": "ORB Multi-Timeframe v2.3 parent baseline (frozen NIFTY params)",
        "cls": OrbVersion2Strategy_v2_3,
        "params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    {
        "code": "S5-CANDIDATE",
        "family": "v2_3",
        "tier": "combined_candidate",
        "ref_code": "V23-A",
        "desc": "Promoted ORB Multi-Timeframe v2.3 Pruned WF v1 (Prune V23-B & V23-G, OR Midpoint)",
        "cls": OrbVersion2Strategy_v2_3_Pruned_WF1,
        "params": {},
    },
]


def _historical_banknifty_lot_size(session_date: date) -> int:
    """Official NSE BANKNIFTY futures lot-size schedule across 2022-2026."""
    if session_date <= date(2023, 7, 13):
        return 25
    if session_date <= date(2024, 11, 19):
        return 15
    return 30


def simulate_historical_lot_schedule_pnl(
    trades: list[TradeOut],
    risk_budget_inr: float = 10_000.0,
) -> dict[str, Any]:
    """Re-price executed BANKNIFTY trades under NSE's exact historical lot-size schedule (25 -> 15 -> 30)
    with full statutory futures charges (`nifty_futures`) and `skip_if_exceeds_risk_budget=True`.
    """
    exec_count = 0
    skipped_risk = 0
    total_net = 0.0
    total_charges = 0.0
    wins = 0
    for t in trades:
        lot = _historical_banknifty_lot_size(t.session_date)
        risk_per_lot = t.planned_risk_points * lot
        if risk_per_lot > risk_budget_inr or risk_per_lot <= 0:
            skipped_risk += 1
            continue
        lots = max(1, int(risk_budget_inr // risk_per_lot))
        qty = lots * lot
        raw_pts = (t.exit_price - t.entry_price) if t.direction == "LONG" else (t.entry_price - t.exit_price)
        gross = round(raw_pts * qty, 2)
        buy_p = t.entry_price if t.direction == "LONG" else t.exit_price
        sell_p = t.exit_price if t.direction == "LONG" else t.entry_price
        c_brk = calculate_indian_trading_costs_breakdown(
            entry_price=buy_p,
            exit_price=sell_p,
            quantity=qty,
            cost_model=CostModel(brokerage_per_order=20.0),
            execution_model="nifty_futures",
        )
        tot_c = float(c_brk["total_costs"])
        net = round(gross - tot_c, 2)
        exec_count += 1
        total_net += net
        total_charges += tot_c
        if net > 0:
            wins += 1
    return {
        "executed_trades": exec_count,
        "risk_budget_skips_from_lot_rounding": skipped_risk,
        "win_rate_pct": round((wins / exec_count) * 100.0, 2) if exec_count else 0.0,
        "net_pnl": round(total_net, 2),
        "total_statutory_charges": round(total_charges, 2),
    }


async def load_all_streams() -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, dict[str, list[dict[str, Any]]]],
]:
    client = UpstoxClient(
        app_config.UPSTOX_ACCESS_TOKEN,
        api_base_url=app_config.UPSTOX_API_BASE_URL,
        instrument_master_url=app_config.UPSTOX_INSTRUMENT_MASTER_URL,
        timeout_seconds=app_config.UPSTOX_HTTP_TIMEOUT_SECONDS,
    )
    try:
        (bn_15m, _), (bn_30m, _) = await asyncio.gather(
            get_historical_candles_coalesced(BN_INSTRUMENT_KEY, "15m", START_DATE, END_DATE, upstox_client=client),
            get_historical_candles_coalesced(BN_INSTRUMENT_KEY, "30m", START_DATE, END_DATE, upstox_client=client),
        )
        futures_streams: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for cspec in ACTIVE_FUTURES_CONTRACTS:
            f_key = cspec["futures_key"]
            s_key = cspec["spot_key"]
            fs, fe = cspec["fetch_start"], cspec["fetch_end"]
            (f15, _), (f30, _), (s15, _), (s30, _) = await asyncio.gather(
                get_historical_candles_coalesced(f_key, "15m", fs, fe, upstox_client=client),
                get_historical_candles_coalesced(f_key, "30m", fs, fe, upstox_client=client),
                get_historical_candles_coalesced(s_key, "15m", fs, fe, upstox_client=client),
                get_historical_candles_coalesced(s_key, "30m", fs, fe, upstox_client=client),
            )
            futures_streams[cspec["code"]] = {
                "futures_15m": [dict(x) for x in f15],
                "futures_30m": [dict(x) for x in f30],
                "spot_15m": [dict(x) for x in s15],
                "spot_30m": [dict(x) for x in s30],
            }
        return [dict(c) for c in bn_15m], [dict(c) for c in bn_30m], futures_streams
    finally:
        await client.aclose()
        await shutdown_market_data()


def run_actual_futures_ohlc_study(
    futures_streams: dict[str, dict[str, list[dict[str, Any]]]],
) -> dict[str, Any]:
    """Compare direct backtests on actual traded NSE_FO futures OHLC candles vs spot index OHLC candles."""
    study_specs = [s for s in FROZEN_VALIDATION_SPECS if s["code"] in (
        "S1-BASE", "S1-CANDIDATE", "S3-BASE", "S3-CANDIDATE", "V23-A", "S5-CANDIDATE"
    )]
    out: dict[str, Any] = {
        "provider_historical_futures_note": (
            "Upstox API V2 `/v2/expired-instruments/expiries` returns HTTP 401 (`UDAPI1149`, Upstox Plus subscription required "
            "for expired futures contracts prior to Aug 2026). Active NSE_FO contracts (`NSE_FO|61466` BANKNIFTY FUT 23 NOV 26 "
            "and `NSE_FO|61471` NIFTY FUT 23 NOV 26) serve full 15m & 30m traded OHLC + contract volume via Upstox V3 and are "
            "evaluated directly below alongside full 2022-2026 statutory futures cost & lot-size stress tests."
        ),
        "contracts": {},
    }

    for cspec in ACTIVE_FUTURES_CONTRACTS:
        code = cspec["code"]
        streams = futures_streams[code]
        f15_raw = streams["futures_15m"]
        f30_raw = streams["futures_30m"]
        s15_raw = streams["spot_15m"]
        s30_raw = streams["spot_30m"]

        # Restrict both spot and futures to the exact intersection of sessions with >=10 15m bars (liquid active window)
        f_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in f15_raw:
            d_iso = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST).date().isoformat()
            f_by_day[d_iso].append(c)
        s_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in s15_raw:
            d_iso = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST).date().isoformat()
            s_by_day[d_iso].append(c)

        shared_liquid_days = sorted(
            d for d in (set(f_by_day.keys()) & set(s_by_day.keys()))
            if len(f_by_day[d]) >= 10 and len(s_by_day[d]) >= 10
        )
        shared_set = set(shared_liquid_days)

        def _filter_days(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [
                b for b in bars
                if datetime.fromtimestamp(int(b["time"]), tz=timezone.utc).astimezone(IST).date().isoformat() in shared_set
            ]

        f15 = _filter_days(f15_raw)
        f30 = _filter_days(f30_raw)
        s15 = _filter_days(s15_raw)
        s30 = _filter_days(s30_raw)

        # Compute futures-to-spot 09:15 basis and OR width comparison across shared liquid sessions
        basis_open_pts: list[float] = []
        or_width_diff_pts: list[float] = []
        for d in shared_liquid_days:
            fb0 = f_by_day[d][0]
            sb0 = s_by_day[d][0]
            basis_open_pts.append(float(fb0["open"]) - float(sb0["open"]))
            f_or = float(fb0["high"]) - float(fb0["low"])
            s_or = float(sb0["high"]) - float(sb0["low"])
            or_width_diff_pts.append(f_or - s_or)

        win_start = date.fromisoformat(shared_liquid_days[0])
        win_end = date.fromisoformat(shared_liquid_days[-1])
        lot_sz = int(cspec["lot_size"])

        fut_cfg = build_frozen_config(execution_model="nifty_futures", lot_size=lot_sz)
        spot_fut_cost_cfg = build_frozen_config(execution_model="nifty_futures", lot_size=lot_sz)
        spot_syn_cfg = build_frozen_config(execution_model="synthetic_index", lot_size=25)

        strat_comparisons: dict[str, Any] = {}
        for spec in study_specs:
            s_code = spec["code"]
            strat_f = spec["cls"](parameters=dict(spec["params"]))
            run_fut = run_backtest_simulation(
                strategy=strat_f,
                strategy_id=s_code,
                strategy_name=f"{s_code} [Actual Futures OHLC]",
                strategy_version=1,
                instrument_key=cspec["futures_key"],
                symbol=cspec["futures_symbol"],
                timeframe="15m",
                start_date=win_start,
                end_date=win_end,
                candles=f15,
                setup_candles=f30,
                config=fut_cfg,
            )
            strat_sf = spec["cls"](parameters=dict(spec["params"]))
            run_spot_fut_cost = run_backtest_simulation(
                strategy=strat_sf,
                strategy_id=s_code,
                strategy_name=f"{s_code} [Spot OHLC + Futures Lot/Costs]",
                strategy_version=1,
                instrument_key=cspec["spot_key"],
                symbol=cspec["spot_symbol"],
                timeframe="15m",
                start_date=win_start,
                end_date=win_end,
                candles=s15,
                setup_candles=s30,
                config=spot_fut_cost_cfg,
            )
            strat_ss = spec["cls"](parameters=dict(spec["params"]))
            run_spot_syn = run_backtest_simulation(
                strategy=strat_ss,
                strategy_id=s_code,
                strategy_name=f"{s_code} [Spot OHLC + Synthetic Lot25]",
                strategy_version=1,
                instrument_key=cspec["spot_key"],
                symbol=cspec["spot_symbol"],
                timeframe="15m",
                start_date=win_start,
                end_date=win_end,
                candles=s15,
                setup_candles=s30,
                config=spot_syn_cfg,
            )

            fut_dates = {str(t.session_date): t for t in run_fut.trades}
            spot_dates = {str(t.session_date): t for t in run_spot_fut_cost.trades}
            shared_trade_dates = sorted(set(fut_dates.keys()) & set(spot_dates.keys()))
            s_fut_sum = summarize_orb_run(run_fut, label=s_code, tier="futures_ohlc")
            s_spot_fut_sum = summarize_orb_run(run_spot_fut_cost, label=s_code, tier="spot_fut_cost")
            s_spot_syn_sum = summarize_orb_run(run_spot_syn, label=s_code, tier="spot_syn")

            strat_comparisons[s_code] = {
                "actual_futures_ohlc": {
                    "trades": s_fut_sum["trades"],
                    "net_pnl": s_fut_sum["net_pnl"],
                    "win_rate_pct": s_fut_sum["win_rate_pct"],
                    "profit_factor": s_fut_sum["profit_factor"],
                    "expectancy_r": s_fut_sum["expectancy_r"],
                    "total_charges": round(sum(t.brokerage_and_costs for t in run_fut.trades), 2),
                    "risk_budget_skips": (run_fut.rejection_breakdown or {}).get("RISK_BUDGET_EXCEEDED", 0),
                    "or_too_wide_rejections": (run_fut.rejection_breakdown or {}).get("OR_TOO_WIDE", 0),
                    "trade_dates": sorted(fut_dates.keys()),
                },
                "spot_ohlc_with_futures_lot_and_costs": {
                    "trades": s_spot_fut_sum["trades"],
                    "net_pnl": s_spot_fut_sum["net_pnl"],
                    "win_rate_pct": s_spot_fut_sum["win_rate_pct"],
                    "profit_factor": s_spot_fut_sum["profit_factor"],
                    "expectancy_r": s_spot_fut_sum["expectancy_r"],
                    "total_charges": round(sum(t.brokerage_and_costs for t in run_spot_fut_cost.trades), 2),
                    "risk_budget_skips": (run_spot_fut_cost.rejection_breakdown or {}).get("RISK_BUDGET_EXCEEDED", 0),
                    "or_too_wide_rejections": (run_spot_fut_cost.rejection_breakdown or {}).get("OR_TOO_WIDE", 0),
                    "trade_dates": sorted(spot_dates.keys()),
                },
                "spot_ohlc_synthetic_lot25_reference": {
                    "trades": s_spot_syn_sum["trades"],
                    "net_pnl": s_spot_syn_sum["net_pnl"],
                    "expectancy_r": s_spot_syn_sum["expectancy_r"],
                },
                "shared_executed_dates_futures_vs_spot": shared_trade_dates,
            }

        out["contracts"][code] = {
            "futures_instrument_key": cspec["futures_key"],
            "futures_symbol": cspec["futures_symbol"],
            "spot_instrument_key": cspec["spot_key"],
            "lot_size": lot_sz,
            "shared_liquid_window_start": str(win_start),
            "shared_liquid_window_end": str(win_end),
            "shared_liquid_sessions_count": len(shared_liquid_days),
            "futures_15m_candles": len(f15),
            "futures_30m_candles": len(f30),
            "avg_0915_futures_minus_spot_basis_pts": round(sum(basis_open_pts) / len(basis_open_pts), 2),
            "min_0915_basis_pts": round(min(basis_open_pts), 2),
            "max_0915_basis_pts": round(max(basis_open_pts), 2),
            "avg_0915_or_width_futures_minus_spot_pts": round(sum(or_width_diff_pts) / len(or_width_diff_pts), 2),
            "strategy_comparisons": strat_comparisons,
        }

    return out


def main() -> None:
    t0 = time.perf_counter()
    hashes = verify_control_immutability()
    print("Verified v0.2 & v2.2 SHA-256 immutability.")

    bn_15m, bn_30m, futures_streams = asyncio.run(load_all_streams())
    integrity = verify_stream_integrity(bn_15m, bn_30m)
    print(
        f"BANKNIFTY Stream Integrity OK: 15m={integrity['ltf_15m_candles']}, 30m={integrity['htf_30m_candles']}, "
        f"sessions={integrity['sessions_15m']}, median_OR_width={integrity['banknifty_0915_15m_or_width_pts']['median_p50']} pts "
        f"({integrity['banknifty_0915_15m_or_width_pts']['pct_sessions_exceeding_nifty_130pt_cap']}% > 130 pts)"
    )

    syn_lot25_cfg = build_frozen_config("synthetic_index", lot_size=25)
    syn_lot30_cfg = build_frozen_config("synthetic_index", lot_size=30)
    fut_lot30_cfg = build_frozen_config("nifty_futures", lot_size=30)

    results_by_code: dict[str, dict[str, Any]] = {}
    ordered_codes: list[str] = []

    print("\n=== PART A: FROZEN BANKNIFTY CROSS-INSTRUMENT VALIDATION (2022-01-03 -> 2026-11-06, lot_size=25 parity) ===")
    for spec in FROZEN_VALIDATION_SPECS:
        code = spec["code"]
        strat_inst = spec["cls"](parameters=dict(spec["params"]))
        run = run_backtest_simulation(
            strategy=strat_inst,
            strategy_id=code,
            strategy_name=f"{spec['desc']} [BANKNIFTY]",
            strategy_version=1,
            instrument_key=BN_INSTRUMENT_KEY,
            symbol=BN_SYMBOL,
            timeframe="15m",
            start_date=START_DATE,
            end_date=END_DATE,
            candles=bn_15m,
            setup_candles=bn_30m,
            config=syn_lot25_cfg,
        )
        summary = summarize_orb_run(run, label=code, tier=spec["tier"])
        cf = evaluate_run_counterfactuals(
            strat_inst,
            candles=bn_15m,
            config=syn_lot25_cfg,
            executed_session_dates={t.session_date for t in run.trades},
            executed_trades=run.trades,
        )
        dims = compute_five_transfer_dimensions(run, summary)

        # Also evaluate lot_size=30 synthetic + lot_size=30 statutory futures + historical 25/15/30 lot schedule
        strat_l30 = spec["cls"](parameters=dict(spec["params"]))
        run_l30 = run_backtest_simulation(
            strategy=strat_l30,
            strategy_id=code,
            strategy_name=f"{spec['desc']} [BANKNIFTY lot30]",
            strategy_version=1,
            instrument_key=BN_INSTRUMENT_KEY,
            symbol=BN_SYMBOL,
            timeframe="15m",
            start_date=START_DATE,
            end_date=END_DATE,
            candles=bn_15m,
            setup_candles=bn_30m,
            config=syn_lot30_cfg,
        )
        strat_f30 = spec["cls"](parameters=dict(spec["params"]))
        run_f30 = run_backtest_simulation(
            strategy=strat_f30,
            strategy_id=code,
            strategy_name=f"{spec['desc']} [BANKNIFTY futures lot30]",
            strategy_version=1,
            instrument_key=BN_INSTRUMENT_KEY,
            symbol=BN_SYMBOL,
            timeframe="15m",
            start_date=START_DATE,
            end_date=END_DATE,
            candles=bn_15m,
            setup_candles=bn_30m,
            config=fut_lot30_cfg,
        )
        hist_lot_sim = simulate_historical_lot_schedule_pnl(run.trades, risk_budget_inr=10_000.0)

        results_by_code[code] = {
            "spec": spec,
            "run": run,
            "summary": summary,
            "counterfactuals": cf,
            "transfer_dimensions": dims,
            "lot30_synthetic_summary": summarize_orb_run(run_l30, label=f"{code}-L30", tier=spec["tier"]),
            "lot30_futures_summary": summarize_orb_run(run_f30, label=f"{code}-FUT30", tier=spec["tier"]),
            "lot30_futures_total_charges": round(sum(t.brokerage_and_costs for t in run_f30.trades), 2),
            "lot30_risk_budget_skips": (run_f30.rejection_breakdown or {}).get("RISK_BUDGET_EXCEEDED", 0),
            "historical_nse_lot_schedule_25_15_30_futures": hist_lot_sim,
        }
        ordered_codes.append(code)
        wf = summary["walk_forward"]
        d_scale = dims["dimension_d_volatility_scale_portability"]
        print(
            f"{code:<16} | Trades={summary['trades']:3d} | Net=INR {summary['net_pnl']:10.2f} | "
            f"WR={summary['win_rate_pct']:5.2f}% | PF={summary['profit_factor']:4.2f} | "
            f"ExpR={summary['expectancy_r']:+.3f}R | FB+NFT={summary['fb_plus_nft_rate_pct']:5.2f}% | "
            f"OR_Wide_Rej={d_scale['or_too_wide_rejections']:4d} | "
            f"22-23={wf['discovery_2022_2023']['expectancy_r']:+.3f}R, "
            f"24={wf['val1_2024']['expectancy_r']:+.3f}R, "
            f"25={wf['val2_2025']['expectancy_r']:+.3f}R, "
            f"26={wf['holdout_2026']['expectancy_r']:+.3f}R"
        )

    for code in ordered_codes:
        ref = results_by_code[code]["spec"].get("ref_code")
        if ref and ref in results_by_code:
            results_by_code[code]["ablation_pair"] = compare_ablation_pair(
                reference_run=results_by_code[ref]["run"],
                candidate_run=results_by_code[code]["run"],
            )

    print("\n=== PART A.2: NON-PROMOTED DIMENSIONLESS / ATR-GOVERNED PORTABILITY DIAGNOSTIC (Fixed-Point Caps Removed, lot_size=15) ===")
    print("(Diagnostic only — NOT promoted: disables NIFTY fixed-point caps so existing ATR/EMA/timing rules can be evaluated across Dimensions A-C)")
    atr_diag_cfg = build_frozen_config("synthetic_index", lot_size=15)
    atr_diag_results: dict[str, Any] = {}
    for spec in FROZEN_VALIDATION_SPECS:
        code = spec["code"]
        if code in ("CTRL-V02", "CTRL-V22"):
            continue
        p_uncapped = {
            **spec["params"],
            "min_or_width_points": 0.0,
            "max_or_width_points": 0.0,
            "max_entry_extension_points": 9999.0,
            "max_stop_distance_points": 9999.0,
        }
        d_strat = spec["cls"](parameters=p_uncapped)
        d_run = run_backtest_simulation(
            strategy=d_strat,
            strategy_id=f"{code}_ATR_DIAG",
            strategy_name=f"{spec['desc']} [Dimensionless/ATR Diagnostic]",
            strategy_version=1,
            instrument_key=BN_INSTRUMENT_KEY,
            symbol=BN_SYMBOL,
            timeframe="15m",
            start_date=START_DATE,
            end_date=END_DATE,
            candles=bn_15m,
            setup_candles=bn_30m,
            config=atr_diag_cfg,
        )
        d_sum = summarize_orb_run(d_run, label=f"{code}_ATR_DIAG", tier="diagnostic")
        d_dims = compute_five_transfer_dimensions(d_run, d_sum)
        atr_diag_results[code] = {
            "summary": d_sum,
            "transfer_dimensions": d_dims,
            "rejection_breakdown": d_run.rejection_breakdown,
        }
        dwf = d_sum["walk_forward"]
        print(
            f"{code:<16} | Trades={d_sum['trades']:3d} | Net=INR {d_sum['net_pnl']:10.2f} | "
            f"WR={d_sum['win_rate_pct']:5.2f}% | PF={d_sum['profit_factor']:4.2f} | "
            f"ExpR={d_sum['expectancy_r']:+.3f}R | FB+NFT={d_sum['fb_plus_nft_rate_pct']:5.2f}% | "
            f"22-23={dwf['discovery_2022_2023']['expectancy_r']:+.3f}R, "
            f"24={dwf['val1_2024']['expectancy_r']:+.3f}R, "
            f"25={dwf['val2_2025']['expectancy_r']:+.3f}R, "
            f"26={dwf['holdout_2026']['expectancy_r']:+.3f}R"
        )

    print("\n=== PART B: ACTUAL NSE_FO FUTURES OHLC EXECUTION STUDY (Aug-Nov 2026) ===")
    futures_ohlc_study = run_actual_futures_ohlc_study(futures_streams)
    for c_key, c_data in futures_ohlc_study["contracts"].items():
        print(
            f"\nContract {c_key} ({c_data['futures_instrument_key']}, lot={c_data['lot_size']}) | "
            f"Window={c_data['shared_liquid_window_start']}..{c_data['shared_liquid_window_end']} "
            f"({c_data['shared_liquid_sessions_count']} sessions) | "
            f"Avg 09:15 Basis={c_data['avg_0915_futures_minus_spot_basis_pts']:+.2f} pts | "
            f"Avg OR Width Diff={c_data['avg_0915_or_width_futures_minus_spot_pts']:+.2f} pts"
        )
        for scode, scomp in c_data["strategy_comparisons"].items():
            af = scomp["actual_futures_ohlc"]
            sf = scomp["spot_ohlc_with_futures_lot_and_costs"]
            print(
                f"  {scode:<14} | FutOHLC: Trades={af['trades']:2d}, Net=INR {af['net_pnl']:9.2f}, "
                f"Charges=INR {af['total_charges']:7.2f}, RiskSkips={af['risk_budget_skips']:2d} | "
                f"SpotOHLC(FutCost): Trades={sf['trades']:2d}, Net=INR {sf['net_pnl']:9.2f} | "
                f"SharedDates={len(scomp['shared_executed_dates_futures_vs_spot'])}"
            )

    # Export all BANKNIFTY & Futures study artifacts to backend/research_outputs/
    out_dir = BACKEND_DIR / "research_outputs"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. orb_banknifty_validation_matrix.csv
    bn_matrix_path = out_dir / "orb_banknifty_validation_matrix.csv"
    bn_fields = [
        "code", "family", "tier", "description", "ref_code",
        "htf_setups", "ltf_confirmations", "trades", "net_pnl", "win_rate_pct", "profit_factor",
        "expectancy_inr", "expectancy_r", "max_drawdown_pct", "max_drawdown_inr",
        "failed_breakout_exits", "failed_breakout_rate_pct",
        "no_follow_through_exits", "no_follow_through_rate_pct",
        "fb_plus_nft_exits", "fb_plus_nft_rate_pct", "fb_plus_nft_share_of_losing_pnl_pct",
        "mfe_under_025r_pct", "target_hits", "target_hit_rate_pct",
        "long_trades", "long_wr_pct", "long_exp_r",
        "short_trades", "short_wr_pct", "short_exp_r",
        "or_too_wide_rejections", "overextended_breakout_rejections", "risk_budget_skips_lot25",
        "avg_executed_orb_width_pts", "avg_executed_atr_pts", "avg_effective_buffer_pts", "avg_stop_distance_pts",
        "disc_22_23_trades", "disc_22_23_exp_r",
        "val_2024_trades", "val_2024_exp_r",
        "val_2025_trades", "val_2025_exp_r",
        "holdout_2026_trades", "holdout_2026_exp_r",
        "oos_24_26_trades", "oos_24_26_exp_r",
        "pair_removed_entries", "pair_removed_winners", "pair_removed_losers_avoided", "pair_removed_cf_net_pnl",
        "cf_unconstrained_opportunities", "cf_unconstrained_net_pnl",
        "cf_portfolio_exec_opportunities", "cf_portfolio_net_pnl", "cf_portfolio_net_value_saved_inr",
        "lot30_futures_trades", "lot30_futures_net_pnl", "lot30_futures_pf", "lot30_futures_charges", "lot30_risk_skips",
        "hist_lot_25_15_30_futures_trades", "hist_lot_25_15_30_futures_net_pnl",
    ]
    with bn_matrix_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=bn_fields)
        writer.writeheader()
        for code in ordered_codes:
            item = results_by_code[code]
            spec = item["spec"]
            s = item["summary"]
            wf = s["walk_forward"]
            dims = item["transfer_dimensions"]
            dim_b = dims["dimension_b_directional_consistency"]
            dim_d = dims["dimension_d_volatility_scale_portability"]
            pair = item.get("ablation_pair") or {}
            cf = item["counterfactuals"]
            pcf = cf["portfolio_constrained"]
            f30 = item["lot30_futures_summary"]
            hlot = item["historical_nse_lot_schedule_25_15_30_futures"]
            writer.writerow({
                "code": code,
                "family": spec["family"],
                "tier": spec["tier"],
                "description": spec["desc"],
                "ref_code": spec.get("ref_code") or "",
                "htf_setups": s["htf_setups"],
                "ltf_confirmations": s["ltf_confirmations"],
                "trades": s["trades"],
                "net_pnl": s["net_pnl"],
                "win_rate_pct": s["win_rate_pct"],
                "profit_factor": s["profit_factor"],
                "expectancy_inr": s["expectancy_inr"],
                "expectancy_r": s["expectancy_r"],
                "max_drawdown_pct": s["max_drawdown_pct"],
                "max_drawdown_inr": s["max_drawdown_inr"],
                "failed_breakout_exits": s["failed_breakout_exits"],
                "failed_breakout_rate_pct": s["failed_breakout_rate_pct"],
                "no_follow_through_exits": s["no_follow_through_exits"],
                "no_follow_through_rate_pct": s["no_follow_through_rate_pct"],
                "fb_plus_nft_exits": s["fb_plus_nft_exits"],
                "fb_plus_nft_rate_pct": s["fb_plus_nft_rate_pct"],
                "fb_plus_nft_share_of_losing_pnl_pct": s["fb_plus_nft_share_of_losing_pnl_pct"],
                "mfe_under_025r_pct": s["mfe_under_025r_pct"],
                "target_hits": s["target_hits"],
                "target_hit_rate_pct": s["target_hit_rate_pct"],
                "long_trades": dim_b["LONG"]["trades"],
                "long_wr_pct": dim_b["LONG"]["win_rate_pct"],
                "long_exp_r": dim_b["LONG"]["expectancy_r"],
                "short_trades": dim_b["SHORT"]["trades"],
                "short_wr_pct": dim_b["SHORT"]["win_rate_pct"],
                "short_exp_r": dim_b["SHORT"]["expectancy_r"],
                "or_too_wide_rejections": dim_d["or_too_wide_rejections"],
                "overextended_breakout_rejections": dim_d["overextended_breakout_rejections"],
                "risk_budget_skips_lot25": dim_d["risk_budget_exceeded_skips"],
                "avg_executed_orb_width_pts": dim_d["avg_executed_orb_width_pts"],
                "avg_executed_atr_pts": dim_d["avg_executed_atr_pts"],
                "avg_effective_buffer_pts": dim_d["avg_effective_breakout_buffer_pts"],
                "avg_stop_distance_pts": dim_d["avg_stop_distance_pts"],
                "disc_22_23_trades": wf["discovery_2022_2023"]["trades"],
                "disc_22_23_exp_r": wf["discovery_2022_2023"]["expectancy_r"],
                "val_2024_trades": wf["val1_2024"]["trades"],
                "val_2024_exp_r": wf["val1_2024"]["expectancy_r"],
                "val_2025_trades": wf["val2_2025"]["trades"],
                "val_2025_exp_r": wf["val2_2025"]["expectancy_r"],
                "holdout_2026_trades": wf["holdout_2026"]["trades"],
                "holdout_2026_exp_r": wf["holdout_2026"]["expectancy_r"],
                "oos_24_26_trades": wf["combined_oos_2024_2026"]["trades"],
                "oos_24_26_exp_r": wf["combined_oos_2024_2026"]["expectancy_r"],
                "pair_removed_entries": pair.get("removed_entries_count", 0),
                "pair_removed_winners": pair.get("removed_winners", 0),
                "pair_removed_losers_avoided": pair.get("removed_losers_avoided", 0),
                "pair_removed_cf_net_pnl": pair.get("removed_counterfactual_net_pnl", 0.0),
                "cf_unconstrained_opportunities": cf["total_rejected_opportunities"],
                "cf_unconstrained_net_pnl": cf["total_counterfactual_net_pnl"],
                "cf_portfolio_exec_opportunities": pcf["executable_opportunities"],
                "cf_portfolio_net_pnl": pcf["counterfactual_net_pnl"],
                "cf_portfolio_net_value_saved_inr": pcf["net_value_saved_inr"],
                "lot30_futures_trades": f30["trades"],
                "lot30_futures_net_pnl": f30["net_pnl"],
                "lot30_futures_pf": f30["profit_factor"],
                "lot30_futures_charges": item["lot30_futures_total_charges"],
                "lot30_risk_skips": item["lot30_risk_budget_skips"],
                "hist_lot_25_15_30_futures_trades": hlot["executed_trades"],
                "hist_lot_25_15_30_futures_net_pnl": hlot["net_pnl"],
            })

    # 2. orb_banknifty_trades.csv
    bn_trades_path = out_dir / "orb_banknifty_trades.csv"
    t_fields = [
        "code", "family", "tier", "trade_number", "session_date", "direction",
        "entry_time_ist", "exit_time_ist", "entry_price", "exit_price", "stop_loss", "target",
        "quantity", "planned_risk_points", "planned_risk_amount", "net_pnl", "realized_r",
        "mfe_r", "mae_r", "holding_duration_bars", "exit_reason",
        "orb_width", "effective_breakout_buffer", "extension_points", "entry_time_window_ist",
        "htf_ema_alignment", "htf_ema_completed_bar_close_time",
    ]
    with bn_trades_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=t_fields)
        writer.writeheader()
        for code in ordered_codes:
            item = results_by_code[code]
            spec = item["spec"]
            for t in item["run"].trades:
                diag = t.diagnostics or {}
                et_ist = datetime.fromtimestamp(t.entry_time, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M")
                xt_ist = datetime.fromtimestamp(t.exit_time, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M")
                writer.writerow({
                    "code": code,
                    "family": spec["family"],
                    "tier": spec["tier"],
                    "trade_number": t.trade_number,
                    "session_date": str(t.session_date),
                    "direction": t.direction,
                    "entry_time_ist": et_ist,
                    "exit_time_ist": xt_ist,
                    "entry_price": t.entry_price,
                    "exit_price": t.exit_price,
                    "stop_loss": t.stop_loss,
                    "target": t.target,
                    "quantity": t.quantity,
                    "planned_risk_points": t.planned_risk_points,
                    "planned_risk_amount": t.planned_risk_amount,
                    "net_pnl": t.net_pnl,
                    "realized_r": t.realized_r,
                    "mfe_r": t.mfe_r,
                    "mae_r": t.mae_r,
                    "holding_duration_bars": t.holding_duration_bars,
                    "exit_reason": t.exit_reason,
                    "orb_width": diag.get("orb_width"),
                    "effective_breakout_buffer": diag.get("effective_breakout_buffer"),
                    "extension_points": diag.get("extension_points"),
                    "entry_time_window_ist": diag.get("entry_time_window_ist"),
                    "htf_ema_alignment": diag.get("htf_ema_alignment"),
                    "htf_ema_completed_bar_close_time": diag.get("htf_ema_completed_bar_close_time"),
                })

    # 3. orb_banknifty_counterfactuals.csv
    bn_cf_path = out_dir / "orb_banknifty_counterfactuals.csv"
    cf_fields = [
        "code", "family", "tier", "stage", "rejection_reason", "session_date",
        "direction", "confirmation_time_ist", "orb_width", "atr_value",
        "counterfactual_executable", "non_executable_reason",
        "portfolio_executable", "portfolio_conflict_reason",
        "counterfactual_net_pnl", "counterfactual_realized_r", "reached_target_1_5r",
    ]
    with bn_cf_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=cf_fields)
        writer.writeheader()
        for code in ordered_codes:
            item = results_by_code[code]
            spec = item["spec"]
            for rec in item["counterfactuals"]["records"]:
                row = {k: rec.get(k) for k in cf_fields if k not in ("code", "family", "tier")}
                row["code"] = code
                row["family"] = spec["family"]
                row["tier"] = spec["tier"]
                writer.writerow(row)

    # 4. orb_banknifty_validation_summary.json & orb_futures_ohlc_execution_study.json
    fut_json_path = out_dir / "orb_futures_ohlc_execution_study.json"
    fut_json_path.write_text(json.dumps(futures_ohlc_study, indent=2), encoding="utf-8")

    summary_payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "immutability_hashes": hashes,
        "banknifty_stream_integrity": integrity,
        "frozen_validation_runs": {
            code: {
                "description": results_by_code[code]["spec"]["desc"],
                "strategy_parameters": results_by_code[code]["run"].config_snapshot.get("strategy_parameters", {}),
                "summary_lot25_parity": results_by_code[code]["summary"],
                "transfer_dimensions": results_by_code[code]["transfer_dimensions"],
                "ablation_pair_vs_ref": results_by_code[code].get("ablation_pair"),
                "counterfactual_totals": {
                    k: v
                    for k, v in results_by_code[code]["counterfactuals"].items()
                    if k not in ("records", "by_reason")
                },
                "counterfactual_by_reason": results_by_code[code]["counterfactuals"]["by_reason"],
                "lot30_synthetic_summary": results_by_code[code]["lot30_synthetic_summary"],
                "lot30_futures_summary": results_by_code[code]["lot30_futures_summary"],
                "lot30_futures_total_charges": results_by_code[code]["lot30_futures_total_charges"],
                "lot30_risk_budget_skips": results_by_code[code]["lot30_risk_budget_skips"],
                "historical_nse_lot_schedule_25_15_30_futures": results_by_code[code]["historical_nse_lot_schedule_25_15_30_futures"],
                "rejection_breakdown": results_by_code[code]["run"].rejection_breakdown,
            }
            for code in ordered_codes
        },
        "non_promoted_dimensionless_atr_portability_diagnostic": {
            "note": (
                "Diagnostic only (NOT promoted): removes only NIFTY fixed-point hard caps (`min_or_width_points=0`, "
                "`max_or_width_points=0`, `max_entry_extension_points=9999`, `max_stop_distance_points=9999`, `lot_size=15`) "
                "while leaving all dimensionless/ATR parameters (`EMA20`, `0.08x ATR` buffer, `2.0x ATR` extension, `body_ratio`, "
                "`10:15/11:15` timing, `or_midpoint`) 100% frozen, testing structural edge transfer once fixed-point "
                "unit mismatch is isolated."
            ),
            "runs": atr_diag_results,
        },
        "actual_nse_fo_futures_ohlc_study": futures_ohlc_study,
    }
    summary_json_path = out_dir / "orb_banknifty_validation_summary.json"
    summary_json_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    verify_control_immutability()
    print(f"\nCompleted BANKNIFTY validation + NSE_FO futures execution study in {time.perf_counter() - t0:.2f}s.")
    print(f"Exported -> {bn_matrix_path}")
    print(f"Exported -> {bn_trades_path}")
    print(f"Exported -> {bn_cf_path}")
    print(f"Exported -> {summary_json_path}")
    print(f"Exported -> {fut_json_path}")


if __name__ == "__main__":
    main()
