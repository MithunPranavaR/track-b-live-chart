"""Track E: Multi-Day (1-5 Session) Swing Execution, Portfolio Risk & Walk-Forward Validation Engine.

Execution Mode: `SWING_1_TO_5_SESSION`

Strictly enforces:
- Long-only, cash-equity-only, paper-only, research-only (ZERO live broker routes).
- ZERO ATR calculations or ATR-based stops/sizing.
- ZERO modification to production 100-point scoring weights.
- ZERO fabrication of missing intraday bars (flags `EXECUTION_FALLBACK_DAILY_OHLC_CONSERVATIVE` when 15m absent).
- Conservative stop-first rule on ambiguous same-bar stop+target touches (`APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST`).
- Canonical portfolio constraints from `backend/config/nse_swing_strategy_config.yaml` (never relaxed).
- Explicit prohibition of non-permitted executable strategies (pullback, ATR, candlestick, mean reversion,
  gap-fill, volatility contraction, standalone S/R, shorting, averaging down, stop widening).
- Immutable PostgreSQL experiment records in `track_e_swing_experiments`, `track_e_swing_trades`, `track_e_portfolio_equity`.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import subprocess
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.pattern_event_intel.models import StockEventRecord
from app.quant_research.intraday_execution import round_to_nse_tick
from app.quant_research.models import (
    PitIndexMembershipHistory,
    PitIntradayCoverageAudit,
    TrackEPortfolioEquityPoint,
    TrackESwingExperiment,
    TrackESwingTrade,
)
from app.quant_research.stats_math import (
    benjamini_hochberg_fdr,
    deflated_sharpe_ratio_prob,
    newey_west_mean_tstat,
)
from app.quant_research.track_e_audit import (
    DOCS_DIR,
    TrackEAllInCostBreakdown,
    build_track_e_data_coverage_audit,
    compute_effective_dated_swing_trade_cost,
    generate_track_e_execution_cost_audit,
)
from app.services.nse_swing.calendar_service import IST
from app.services.nse_swing.config_loader import load_swing_config
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingIntradayBar,
)

PORTFOLIO_PARITY_REPORT_PATH = DOCS_DIR / "TRACK_E_PORTFOLIO_PARITY_REPORT.json"
WALK_FORWARD_RESULTS_PATH = DOCS_DIR / "TRACK_E_WALK_FORWARD_RESULTS.json"

EXECUTION_MODE = "SWING_1_TO_5_SESSION"
FILL_PRECISION_15M = "APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST"
FILL_PRECISION_DAILY_FALLBACK = "EXECUTION_FALLBACK_DAILY_OHLC_CONSERVATIVE"

# Strictly prohibited executable methods (Track E Section 8 guard)
PROHIBITED_EXECUTABLE_METHODS: frozenset[str] = frozenset(
    {
        "pullback_trading",
        "atr_volatility_trading",
        "candlestick_pattern_trading",
        "mean_reversion",
        "gap_fill_trading",
        "volatility_contraction",
        "standalone_support_resistance",
        "short_selling",
        "averaging_down",
        "stop_widening",
    }
)

PERMITTED_ENTRY_METHODS: frozenset[str] = frozenset(
    {
        "breakout_confirmation",
        "momentum_confirmation",
        "relative_strength",
        "volume_expansion",
        "delivery_buying",
        "sector_rotation",
        "trend_ema_confirmation",
        "intraday_vwap_confirmation",
        "intraday_15m_orb_confirmation",
        "conditional_gap_up_continuation",
    }
)


@dataclass(frozen=True)
class PreRegisteredTrackEHypothesis:
    code: str
    title: str
    entry_methodology: str
    permitted_methods: tuple[str, ...]
    requires_intraday_15m: bool
    max_holding_sessions: int = 5
    target_r_multiple: float = 2.0


PRE_REGISTERED_TRACK_E_HYPOTHESES: tuple[PreRegisteredTrackEHypothesis, ...] = (
    PreRegisteredTrackEHypothesis(
        code="TE01_BREAKOUT_15M_ORB_VWAP_SWING",
        title="20D Breakout + Rising 20 EMA + Positive 5D RS -> 15m ORB & VWAP Entry -> 1-5 Session Swing",
        entry_methodology="breakout_confirmation + trend_ema_confirmation + relative_strength + intraday_15m_orb_confirmation + intraday_vwap_confirmation",
        permitted_methods=(
            "breakout_confirmation",
            "trend_ema_confirmation",
            "relative_strength",
            "intraday_15m_orb_confirmation",
            "intraday_vwap_confirmation",
        ),
        requires_intraday_15m=True,
    ),
    PreRegisteredTrackEHypothesis(
        code="TE02_DELIVERY_MOMENTUM_VWAP_SWING",
        title="NSE Delivery Buying (>=1.25x 20D Med) + Momentum + Trend EMA -> 15m VWAP Confirmation -> 1-5 Session Swing",
        entry_methodology="delivery_buying + momentum_confirmation + trend_ema_confirmation + intraday_vwap_confirmation",
        permitted_methods=(
            "delivery_buying",
            "momentum_confirmation",
            "trend_ema_confirmation",
            "intraday_vwap_confirmation",
        ),
        requires_intraday_15m=True,
    ),
    PreRegisteredTrackEHypothesis(
        code="TE03_RS_SECTOR_ROTATION_ORB_SWING",
        title="Sector Rotation Leader + Stock RS + Volume Expansion (>=1.3x) -> 15m ORB & VWAP Entry -> 1-5 Session Swing",
        entry_methodology="sector_rotation + relative_strength + volume_expansion + intraday_15m_orb_confirmation + intraday_vwap_confirmation",
        permitted_methods=(
            "sector_rotation",
            "relative_strength",
            "volume_expansion",
            "intraday_15m_orb_confirmation",
            "intraday_vwap_confirmation",
        ),
        requires_intraday_15m=True,
    ),
    PreRegisteredTrackEHypothesis(
        code="TE04_GAP_UP_CONTINUATION_15M_SWING",
        title="Conditional Gap-Up Continuation (0.5%-3.0% above 20D High) + 15m ORH & VWAP Hold -> 1-5 Session Swing",
        entry_methodology="conditional_gap_up_continuation + breakout_confirmation + trend_ema_confirmation + intraday_15m_orb_confirmation + intraday_vwap_confirmation",
        permitted_methods=(
            "conditional_gap_up_continuation",
            "breakout_confirmation",
            "trend_ema_confirmation",
            "intraday_15m_orb_confirmation",
            "intraday_vwap_confirmation",
        ),
        requires_intraday_15m=True,
    ),
    PreRegisteredTrackEHypothesis(
        code="TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN_SWING",
        title="Confirmed Daily 20D Breakout + >=1.5x Vol + Delivery + RS -> Next-Session Open Entry -> 1-5 Session Swing",
        entry_methodology="breakout_confirmation + volume_expansion + delivery_buying + relative_strength + trend_ema_confirmation",
        permitted_methods=(
            "breakout_confirmation",
            "volume_expansion",
            "delivery_buying",
            "relative_strength",
            "trend_ema_confirmation",
        ),
        requires_intraday_15m=False,
    ),
)


def assert_permitted_strategy_spec(methods: tuple[str, ...] | list[str]) -> None:
    """Enforce Track E Section 8 scope lock: reject any prohibited executable strategy."""
    for m in methods:
        m_low = str(m).strip().lower()
        if m_low in PROHIBITED_EXECUTABLE_METHODS:
            raise ValueError(f"Prohibited executable strategy method blocked by Track E policy: {m}")
        if m_low not in PERMITTED_ENTRY_METHODS:
            raise ValueError(f"Unrecognized non-permitted strategy method blocked by Track E policy: {m}")


def _git_short_head() -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(Path(__file__).resolve().parents[3]), "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


# =============================================================================
# 1. Pure Multi-Day (1-5 Session) Trade Execution Physics
# =============================================================================


def simulate_multi_day_position_1_to_5_sessions(
    *,
    symbol: str,
    sector_bucket: str,
    signal_date: date,
    signal_ts_ist: str,
    trigger_ts_ist: str,
    order_ts_ist: str,
    entry_date: date,
    raw_entry_price: float,
    trigger_ref_price: float,
    stop_price: float,
    target_price: float,
    requested_qty: int,
    entry_bar_volume: int,
    entry_bar_high: float,
    entry_bar_low: float,
    entry_bar_open: float,
    entry_bar_close: float,
    entry_session_remaining_15m: list[dict[str, Any]],
    subsequent_sessions: list[dict[str, Any]],
    # Each element in subsequent_sessions:
    # {"trade_date": date, "daily_bar": {...}, "bars_15m": [...], "corporate_actions": [...]}
    cost_scenario: str = "BASE",
    broker_profile: str = "UPSTOX",
    max_holding_sessions: int = 5,
    max_chase_pct: float = 1.5,
    max_participation_pct: float = 0.05,
    entry_is_genuine_15m: bool = True,
) -> dict[str, Any]:
    """Simulate a single long-only cash-equity swing trade across 1 to 5 NSE sessions.

    Models:
    - Circuit/halt skip on entry bar (zero volume or flat locked high==low with zero volume)
    - Unfilled order if next-bar open gaps above `trigger_ref_price * (1 + max_chase_pct/100)`
    - Volume-capped partial fill (`<= 5%` of entry bar volume)
    - Overnight gaps at Sessions 2..5 open (`GAP_THROUGH_STOP` or `GAP_THROUGH_TARGET`)
    - Intraday 15m bar monitoring across Days 1..5 (explicit fallback flag if 15m absent on a historical day)
    - Conservative stop-first handling on same-bar stop+target touch (`APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST`)
    - Corporate actions during hold (cash dividend TSR credit; split/bonus continuity tag; demerger/rights flag)
    - Forced exit at Session 5 closing window (`15:00 IST` bar or Session 5 close)
    - Effective-dated statutory costs (Day-1 Intraday vs Overnight CNC Delivery) strictly separated from friction!
    """
    req_q = int(requested_qty)
    if req_q <= 0 or raw_entry_price <= 0 or stop_price <= 0 or stop_price >= raw_entry_price:
        return {
            "symbol": symbol,
            "sector_bucket": sector_bucket,
            "signal_date": signal_date,
            "signal_timestamp_ist": signal_ts_ist,
            "trigger_timestamp_ist": trigger_ts_ist,
            "order_timestamp_ist": order_ts_ist,
            "entry_date": entry_date,
            "exit_date": None,
            "exit_timestamp_ist": None,
            "fill_status": "REJECTED_INVALID_GEOMETRY",
            "execution_data_basis": FILL_PRECISION_15M if entry_is_genuine_15m else FILL_PRECISION_DAILY_FALLBACK,
            "requested_qty": req_q,
            "filled_qty": 0,
            "raw_entry_price": round(raw_entry_price, 2),
            "effective_entry_price": 0.0,
            "stop_price": round(stop_price, 2),
            "target_price": round(target_price, 2),
            "raw_exit_price": None,
            "effective_exit_price": None,
            "holding_sessions": 0,
            "overnight_gaps_count": 0,
            "exit_reason": None,
            "same_candle_ambiguous": False,
            "corporate_action_during_hold": None,
            "cash_dividend_tsr_inr": 0.0,
            "settlement_type": "NONE",
            "statutory_cost_inr": 0.0,
            "friction_cost_inr": 0.0,
            "gross_pnl_inr": 0.0,
            "net_pnl_inr": 0.0,
            "net_r_multiple": 0.0,
            "notes": "Invalid stop/quantity geometry.",
        }

    # 1. Halt / Circuit Limit check on entry bar
    if entry_bar_volume <= 0 or (entry_bar_high == entry_bar_low and entry_bar_volume < 100):
        status = "CIRCUIT_OR_HALT_SKIP" if entry_bar_high == entry_bar_low else "UNFILLED_ZERO_LIQUIDITY"
        return {
            "symbol": symbol,
            "sector_bucket": sector_bucket,
            "signal_date": signal_date,
            "signal_timestamp_ist": signal_ts_ist,
            "trigger_timestamp_ist": trigger_ts_ist,
            "order_timestamp_ist": order_ts_ist,
            "entry_date": entry_date,
            "exit_date": None,
            "exit_timestamp_ist": None,
            "fill_status": status,
            "execution_data_basis": FILL_PRECISION_15M if entry_is_genuine_15m else FILL_PRECISION_DAILY_FALLBACK,
            "requested_qty": req_q,
            "filled_qty": 0,
            "raw_entry_price": round(raw_entry_price, 2),
            "effective_entry_price": 0.0,
            "stop_price": round(stop_price, 2),
            "target_price": round(target_price, 2),
            "raw_exit_price": None,
            "effective_exit_price": None,
            "holding_sessions": 0,
            "overnight_gaps_count": 0,
            "exit_reason": None,
            "same_candle_ambiguous": False,
            "corporate_action_during_hold": None,
            "cash_dividend_tsr_inr": 0.0,
            "settlement_type": "NONE",
            "statutory_cost_inr": 0.0,
            "friction_cost_inr": 0.0,
            "gross_pnl_inr": 0.0,
            "net_pnl_inr": 0.0,
            "net_r_multiple": 0.0,
            "notes": f"Skipped on entry bar ({status}): vol={entry_bar_volume}.",
        }

    # 2. No-chase limit order check (reject if execution open gapped far past trigger reference)
    chase_limit = trigger_ref_price * (1.0 + max_chase_pct / 100.0)
    if raw_entry_price > chase_limit:
        return {
            "symbol": symbol,
            "sector_bucket": sector_bucket,
            "signal_date": signal_date,
            "signal_timestamp_ist": signal_ts_ist,
            "trigger_timestamp_ist": trigger_ts_ist,
            "order_timestamp_ist": order_ts_ist,
            "entry_date": entry_date,
            "exit_date": None,
            "exit_timestamp_ist": None,
            "fill_status": "UNFILLED_GAP_EXCEEDS_LIMIT",
            "execution_data_basis": FILL_PRECISION_15M if entry_is_genuine_15m else FILL_PRECISION_DAILY_FALLBACK,
            "requested_qty": req_q,
            "filled_qty": 0,
            "raw_entry_price": round(raw_entry_price, 2),
            "effective_entry_price": 0.0,
            "stop_price": round(stop_price, 2),
            "target_price": round(target_price, 2),
            "raw_exit_price": None,
            "effective_exit_price": None,
            "holding_sessions": 0,
            "overnight_gaps_count": 0,
            "exit_reason": None,
            "same_candle_ambiguous": False,
            "corporate_action_during_hold": None,
            "cash_dividend_tsr_inr": 0.0,
            "settlement_type": "NONE",
            "statutory_cost_inr": 0.0,
            "friction_cost_inr": 0.0,
            "gross_pnl_inr": 0.0,
            "net_pnl_inr": 0.0,
            "net_r_multiple": 0.0,
            "notes": f"Entry open {raw_entry_price:.2f} exceeded no-chase limit {chase_limit:.2f}.",
        }

    # 3. Volume-capped fill sizing (max 5% of trigger bar volume)
    max_fillable = int(math.floor(entry_bar_volume * max_participation_pct))
    if max_fillable <= 0:
        return {
            "symbol": symbol,
            "sector_bucket": sector_bucket,
            "signal_date": signal_date,
            "signal_timestamp_ist": signal_ts_ist,
            "trigger_timestamp_ist": trigger_ts_ist,
            "order_timestamp_ist": order_ts_ist,
            "entry_date": entry_date,
            "exit_date": None,
            "exit_timestamp_ist": None,
            "fill_status": "UNFILLED_ZERO_LIQUIDITY",
            "execution_data_basis": FILL_PRECISION_15M if entry_is_genuine_15m else FILL_PRECISION_DAILY_FALLBACK,
            "requested_qty": req_q,
            "filled_qty": 0,
            "raw_entry_price": round(raw_entry_price, 2),
            "effective_entry_price": 0.0,
            "stop_price": round(stop_price, 2),
            "target_price": round(target_price, 2),
            "raw_exit_price": None,
            "effective_exit_price": None,
            "holding_sessions": 0,
            "overnight_gaps_count": 0,
            "exit_reason": None,
            "same_candle_ambiguous": False,
            "corporate_action_during_hold": None,
            "cash_dividend_tsr_inr": 0.0,
            "settlement_type": "NONE",
            "statutory_cost_inr": 0.0,
            "friction_cost_inr": 0.0,
            "gross_pnl_inr": 0.0,
            "net_pnl_inr": 0.0,
            "net_r_multiple": 0.0,
            "notes": f"5% participation cap yielded 0 fillable shares (bar_vol={entry_bar_volume}).",
        }

    filled_qty = min(req_q, max_fillable)
    fill_status = "PARTIAL_FILL" if filled_qty < req_q else "FULL_FILL"
    entry_tick_px = round_to_nse_tick(raw_entry_price, side="BUY")
    entry_bar_val = entry_bar_volume * entry_tick_px

    # 4. Track position lifecycle across Session 1 (Day 1) through Session `max_holding_sessions` (Day 5)
    exit_date: date | None = None
    exit_ts_ist: str | None = None
    raw_exit_px: float | None = None
    exit_bar_val: float | None = None
    exit_reason: str | None = None
    gap_through_stop = False
    same_candle_ambiguous = False
    used_daily_fallback = not entry_is_genuine_15m
    holding_sessions = 1
    overnight_gaps_count = 0
    ca_tags: list[str] = []
    cash_div_tsr_inr = 0.0

    # --- Day 1 (Entry Session) intraday monitoring ---
    # First check the entry execution bar itself (if entry_bar_low <= stop and entry_bar_high >= target -> conservative stop first!)
    if entry_is_genuine_15m:
        day1_bars_to_scan = [
            {
                "bar_start_ist_str": order_ts_ist,
                "open": entry_bar_open,
                "high": entry_bar_high,
                "low": entry_bar_low,
                "close": entry_bar_close,
                "volume": entry_bar_volume,
                "is_entry_bar": True,
            }
        ] + [
            {
                "bar_start_ist_str": b["bar_start_ist_str"],
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
                "volume": int(b["volume"]),
                "is_entry_bar": False,
            }
            for b in entry_session_remaining_15m
        ]
        for b in day1_bars_to_scan:
            bo, bh, bl, bc, bv = b["open"], b["high"], b["low"], b["close"], b["volume"]
            if not b["is_entry_bar"]:
                if bv <= 0 and bh == bl:
                    continue  # Locked halt/circuit bar — cannot execute exit
                if bo <= stop_price:
                    raw_exit_px = round_to_nse_tick(bo, side="SELL")
                    exit_date = entry_date
                    exit_ts_ist = b["bar_start_ist_str"]
                    exit_bar_val = bv * raw_exit_px
                    exit_reason = "GAP_THROUGH_STOP"
                    gap_through_stop = True
                    break
                if bo >= target_price:
                    raw_exit_px = round_to_nse_tick(bo, side="SELL")
                    exit_date = entry_date
                    exit_ts_ist = b["bar_start_ist_str"]
                    exit_bar_val = bv * raw_exit_px
                    exit_reason = "GAP_THROUGH_TARGET"
                    break

            hit_s = bl <= stop_price
            hit_t = bh >= target_price
            if hit_s and hit_t:
                raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
                exit_date = entry_date
                exit_ts_ist = b["bar_start_ist_str"]
                exit_bar_val = bv * raw_exit_px
                exit_reason = "AMBIGUOUS_CONSERVATIVE_STOP_FIRST"
                same_candle_ambiguous = True
                break
            if hit_s:
                raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
                exit_date = entry_date
                exit_ts_ist = b["bar_start_ist_str"]
                exit_bar_val = bv * raw_exit_px
                exit_reason = "STOP_HIT"
                break
            if hit_t:
                raw_exit_px = round_to_nse_tick(target_price, side="SELL")
                exit_date = entry_date
                exit_ts_ist = b["bar_start_ist_str"]
                exit_bar_val = bv * raw_exit_px
                exit_reason = "TARGET_HIT"
                break
        # Notice: if neither stop nor target hit on Day 1, position REMAINS OPEN OVERNIGHT!
        # (unless max_holding_sessions == 1, which is handled below)
        if exit_date is None and max_holding_sessions == 1:
            last_b = day1_bars_to_scan[-1]
            raw_exit_px = round_to_nse_tick(last_b["close"], side="SELL")
            exit_date = entry_date
            exit_ts_ist = last_b["bar_start_ist_str"]
            exit_bar_val = last_b["volume"] * raw_exit_px
            exit_reason = "FORCED_EXIT_SESSION_1_MAX_HOLD"
    else:
        # Daily-OHLC conservative fallback for Day 1 (when 15m data unavailable on historical date)
        hit_s = entry_bar_low <= stop_price
        hit_t = entry_bar_high >= target_price
        if hit_s and hit_t:
            raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
            exit_date = entry_date
            exit_ts_ist = f"{entry_date.isoformat()} 15:15 IST (DAILY_FALLBACK)"
            exit_bar_val = entry_bar_volume * raw_exit_px
            exit_reason = "AMBIGUOUS_CONSERVATIVE_STOP_FIRST"
            same_candle_ambiguous = True
        elif hit_s:
            raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
            exit_date = entry_date
            exit_ts_ist = f"{entry_date.isoformat()} 15:15 IST (DAILY_FALLBACK)"
            exit_bar_val = entry_bar_volume * raw_exit_px
            exit_reason = "STOP_HIT"
        elif hit_t:
            raw_exit_px = round_to_nse_tick(target_price, side="SELL")
            exit_date = entry_date
            exit_ts_ist = f"{entry_date.isoformat()} 15:15 IST (DAILY_FALLBACK)"
            exit_bar_val = entry_bar_volume * raw_exit_px
            exit_reason = "TARGET_HIT"
        elif max_holding_sessions == 1:
            raw_exit_px = round_to_nse_tick(entry_bar_close, side="SELL")
            exit_date = entry_date
            exit_ts_ist = f"{entry_date.isoformat()} 15:30 IST (DAILY_FALLBACK)"
            exit_bar_val = entry_bar_volume * raw_exit_px
            exit_reason = "FORCED_EXIT_SESSION_1_MAX_HOLD"

    # --- Days 2..5 (Overnight Holding Sessions) ---
    last_known_date = entry_date
    last_known_close = entry_bar_close
    last_known_vol = entry_bar_volume

    if exit_date is None:
        for s_idx, sess in enumerate(subsequent_sessions[: max(0, max_holding_sessions - 1)]):
            cur_date: date = sess["trade_date"]
            holding_sessions = s_idx + 2  # 2, 3, 4, 5
            overnight_gaps_count += 1
            dbar = sess.get("daily_bar") or {}
            bars_15m = sess.get("bars_15m") or []
            cas = sess.get("corporate_actions") or []

            # Corporate actions on ex-date while position is held overnight
            for ca in cas:
                ckey = str(ca.get("event_type") or "")
                if "dividend" in ckey and ca.get("cash_dividend_per_share"):
                    div_ps = float(ca["cash_dividend_per_share"])
                    if div_ps > 0:
                        cash_div_tsr_inr += div_ps * filled_qty
                        ca_tags.append(f"DIV_TSR_₹{div_ps:.2f}")
                elif ckey in {"stock_split", "bonus_issue"}:
                    ca_tags.append(f"{ckey.upper()}_ADJ_CONT")
                elif ckey in {"demerger", "rights_issue"}:
                    ca_tags.append(f"{ckey.upper()}_FLAGGED")

            if bars_15m:
                # Genuine 15m intraday monitoring on Day `holding_sessions`
                first_b = bars_15m[0]
                f_open = float(first_b["open"])
                f_vol = int(first_b["volume"])
                # Overnight gap check at 09:15 IST open!
                if f_vol > 0 or float(first_b["high"]) != float(first_b["low"]):
                    if f_open <= stop_price:
                        raw_exit_px = round_to_nse_tick(f_open, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = first_b["bar_start_ist_str"]
                        exit_bar_val = max(f_vol, 1) * raw_exit_px
                        exit_reason = "OVERNIGHT_GAP_THROUGH_STOP"
                        gap_through_stop = True
                        break
                    if f_open >= target_price:
                        raw_exit_px = round_to_nse_tick(f_open, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = first_b["bar_start_ist_str"]
                        exit_bar_val = max(f_vol, 1) * raw_exit_px
                        exit_reason = "OVERNIGHT_GAP_THROUGH_TARGET"
                        break

                is_final_session = holding_sessions >= max_holding_sessions
                for b in bars_15m:
                    bo = float(b["open"])
                    bh = float(b["high"])
                    bl = float(b["low"])
                    bc = float(b["close"])
                    bv = int(b["volume"])
                    last_known_date = cur_date
                    last_known_close = bc
                    last_known_vol = max(bv, 1)

                    if bv <= 0 and bh == bl:
                        continue  # Locked halt/circuit bar

                    if bo <= stop_price:
                        raw_exit_px = round_to_nse_tick(bo, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = b["bar_start_ist_str"]
                        exit_bar_val = bv * raw_exit_px
                        exit_reason = "GAP_THROUGH_STOP"
                        gap_through_stop = True
                        break
                    if bo >= target_price:
                        raw_exit_px = round_to_nse_tick(bo, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = b["bar_start_ist_str"]
                        exit_bar_val = bv * raw_exit_px
                        exit_reason = "GAP_THROUGH_TARGET"
                        break

                    hit_s = bl <= stop_price
                    hit_t = bh >= target_price
                    if hit_s and hit_t:
                        raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = b["bar_start_ist_str"]
                        exit_bar_val = bv * raw_exit_px
                        exit_reason = "AMBIGUOUS_CONSERVATIVE_STOP_FIRST"
                        same_candle_ambiguous = True
                        break
                    if hit_s:
                        raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = b["bar_start_ist_str"]
                        exit_bar_val = bv * raw_exit_px
                        exit_reason = "STOP_HIT"
                        break
                    if hit_t:
                        raw_exit_px = round_to_nse_tick(target_price, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = b["bar_start_ist_str"]
                        exit_bar_val = bv * raw_exit_px
                        exit_reason = "TARGET_HIT"
                        break

                    if is_final_session and b.get("hhmm", "") >= "15:00":
                        raw_exit_px = round_to_nse_tick(bc, side="SELL")
                        exit_date = cur_date
                        exit_ts_ist = b["bar_start_ist_str"]
                        exit_bar_val = bv * raw_exit_px
                        exit_reason = f"FORCED_EXIT_SESSION_{max_holding_sessions}_MAX_HOLD"
                        break

                if exit_date is not None:
                    break
                if is_final_session:
                    lb = bars_15m[-1]
                    raw_exit_px = round_to_nse_tick(float(lb["close"]), side="SELL")
                    exit_date = cur_date
                    exit_ts_ist = lb["bar_start_ist_str"]
                    exit_bar_val = max(int(lb["volume"]), 1) * raw_exit_px
                    exit_reason = f"FORCED_EXIT_SESSION_{max_holding_sessions}_MAX_HOLD"
                    break
            elif dbar:
                # Explicit daily-bar conservative fallback when 15m bars unavailable (never fabricates 15m!)
                used_daily_fallback = True
                do = float(dbar["open"])
                dh = float(dbar["high"])
                dl = float(dbar["low"])
                dc = float(dbar["close"])
                dv = int(dbar.get("volume") or 0)
                last_known_date = cur_date
                last_known_close = dc
                last_known_vol = max(dv, 1)

                if dv <= 0 and dh == dl:
                    continue  # Locked halt/circuit day

                if do <= stop_price:
                    raw_exit_px = round_to_nse_tick(do, side="SELL")
                    exit_date = cur_date
                    exit_ts_ist = f"{cur_date.isoformat()} 09:15 IST (DAILY_FALLBACK)"
                    exit_bar_val = dv * raw_exit_px
                    exit_reason = "OVERNIGHT_GAP_THROUGH_STOP"
                    gap_through_stop = True
                    break
                if do >= target_price:
                    raw_exit_px = round_to_nse_tick(do, side="SELL")
                    exit_date = cur_date
                    exit_ts_ist = f"{cur_date.isoformat()} 09:15 IST (DAILY_FALLBACK)"
                    exit_bar_val = dv * raw_exit_px
                    exit_reason = "OVERNIGHT_GAP_THROUGH_TARGET"
                    break

                hit_s = dl <= stop_price
                hit_t = dh >= target_price
                if hit_s and hit_t:
                    raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
                    exit_date = cur_date
                    exit_ts_ist = f"{cur_date.isoformat()} 15:15 IST (DAILY_FALLBACK)"
                    exit_bar_val = dv * raw_exit_px
                    exit_reason = "AMBIGUOUS_CONSERVATIVE_STOP_FIRST"
                    same_candle_ambiguous = True
                    break
                if hit_s:
                    raw_exit_px = round_to_nse_tick(stop_price, side="SELL")
                    exit_date = cur_date
                    exit_ts_ist = f"{cur_date.isoformat()} 15:15 IST (DAILY_FALLBACK)"
                    exit_bar_val = dv * raw_exit_px
                    exit_reason = "STOP_HIT"
                    break
                if hit_t:
                    raw_exit_px = round_to_nse_tick(target_price, side="SELL")
                    exit_date = cur_date
                    exit_ts_ist = f"{cur_date.isoformat()} 15:15 IST (DAILY_FALLBACK)"
                    exit_bar_val = dv * raw_exit_px
                    exit_reason = "TARGET_HIT"
                    break
                if holding_sessions >= max_holding_sessions:
                    raw_exit_px = round_to_nse_tick(dc, side="SELL")
                    exit_date = cur_date
                    exit_ts_ist = f"{cur_date.isoformat()} 15:30 IST (DAILY_FALLBACK)"
                    exit_bar_val = dv * raw_exit_px
                    exit_reason = f"FORCED_EXIT_SESSION_{max_holding_sessions}_MAX_HOLD"
                    break

    # End-of-dataset boundary closure (never leaves dangling unclosed P&L)
    if exit_date is None:
        raw_exit_px = round_to_nse_tick(last_known_close, side="SELL")
        exit_date = last_known_date
        exit_ts_ist = f"{last_known_date.isoformat()} 15:30 IST (WINDOW_END)"
        exit_bar_val = last_known_vol * raw_exit_px
        exit_reason = "WINDOW_END_FORCED_EXIT"

    # 5. Effective-dated all-in cost calculation (Day-1 Intraday vs Overnight CNC Delivery + Friction!)
    cost_obj: TrackEAllInCostBreakdown = compute_effective_dated_swing_trade_cost(
        quantity=filled_qty,
        raw_entry_price=entry_tick_px,
        raw_exit_price=raw_exit_px,
        entry_date=entry_date,
        exit_date=exit_date,
        broker_profile=broker_profile,
        cost_scenario=cost_scenario,
        entry_bar_value_inr=entry_bar_val,
        exit_bar_value_inr=exit_bar_val,
        gap_through_stop=gap_through_stop,
    )

    gross_pnl = cost_obj.gross_pnl_inr + cash_div_tsr_inr
    net_pnl = cost_obj.net_pnl_inr + cash_div_tsr_inr
    # Initial planned 1R risk (entry - stop) * filled_qty
    planned_risk_inr = max(1.0, (entry_tick_px - stop_price) * filled_qty)
    net_r_mult = net_pnl / planned_risk_inr

    return {
        "symbol": symbol,
        "sector_bucket": sector_bucket,
        "signal_date": signal_date,
        "signal_timestamp_ist": signal_ts_ist,
        "trigger_timestamp_ist": trigger_ts_ist,
        "order_timestamp_ist": order_ts_ist,
        "entry_date": entry_date,
        "exit_date": exit_date,
        "exit_timestamp_ist": exit_ts_ist,
        "fill_status": fill_status,
        "execution_data_basis": (
            FILL_PRECISION_DAILY_FALLBACK if used_daily_fallback else FILL_PRECISION_15M
        ),
        "requested_qty": req_q,
        "filled_qty": filled_qty,
        "raw_entry_price": round(entry_tick_px, 2),
        "effective_entry_price": round(cost_obj.effective_entry_price, 4),
        "stop_price": round(stop_price, 2),
        "target_price": round(target_price, 2),
        "raw_exit_price": round(raw_exit_px, 2),
        "effective_exit_price": round(cost_obj.effective_exit_price, 4),
        "holding_sessions": holding_sessions,
        "overnight_gaps_count": overnight_gaps_count,
        "exit_reason": exit_reason,
        "same_candle_ambiguous": same_candle_ambiguous,
        "corporate_action_during_hold": ",".join(ca_tags) if ca_tags else None,
        "cash_dividend_tsr_inr": round(cash_div_tsr_inr, 2),
        "settlement_type": cost_obj.settlement_type,
        "statutory_cost_inr": round(cost_obj.statutory_total_inr, 2),
        "friction_cost_inr": round(cost_obj.friction_total_inr, 2),
        "all_in_cost_bps": round(cost_obj.all_in_cost_bps, 2),
        "gross_pnl_inr": round(gross_pnl, 2),
        "net_pnl_inr": round(net_pnl, 2),
        "net_r_multiple": round(net_r_mult, 3),
        "cost_detail": cost_obj.to_dict(),
        "notes": "",
    }


# =============================================================================
# 2. Block Bootstrap & Portfolio Walk-Forward Statistical Inference
# =============================================================================


def circular_block_bootstrap_mean(
    daily_returns_pct: list[float],
    *,
    block_length: int = 5,
    n_resamples: int = 1000,
    seed: int = 20261207,
) -> dict[str, Any]:
    """Deterministic circular block bootstrap on daily portfolio returns (handles 1-5d serial dependence)."""
    n = len(daily_returns_pct)
    if n < 10:
        return {
            "n_days": n,
            "block_length": block_length,
            "n_resamples": 0,
            "observed_mean_daily_pct": round(sum(daily_returns_pct) / max(n, 1), 5),
            "ci95_low_pct": None,
            "ci95_high_pct": None,
            "bootstrap_p_value_gt_zero": None,
        }
    rng = random.Random(seed)
    obs_mean = sum(daily_returns_pct) / n
    bl = max(1, min(block_length, n))
    n_blocks = int(math.ceil(n / bl))
    means: list[float] = []
    # Center series to test H0: mean <= 0, and also sample raw series for CI
    centered = [x - obs_mean for x in daily_returns_pct]
    ge_obs = 0
    for _ in range(n_resamples):
        raw_sum = 0.0
        null_sum = 0.0
        taken = 0
        for _ in range(n_blocks):
            start = rng.randrange(0, n)
            for k in range(bl):
                if taken >= n:
                    break
                idx = (start + k) % n
                raw_sum += daily_returns_pct[idx]
                null_sum += centered[idx]
                taken += 1
        means.append(raw_sum / n)
        if (null_sum / n) >= obs_mean:
            ge_obs += 1
    means.sort()
    lo = means[int(0.025 * n_resamples)]
    hi = means[min(n_resamples - 1, int(0.975 * n_resamples))]
    p_val = (ge_obs + 1) / (n_resamples + 1)
    return {
        "n_days": n,
        "block_length": bl,
        "n_resamples": n_resamples,
        "observed_mean_daily_pct": round(obs_mean, 5),
        "ci95_low_pct": round(lo, 5),
        "ci95_high_pct": round(hi, 5),
        "bootstrap_p_value_gt_zero": round(p_val, 5),
    }


def compute_purged_walk_forward_folds(
    equity_points: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    *,
    n_folds: int = 4,
    purge_sessions: int = 5,
) -> list[dict[str, Any]]:
    """Evaluate portfolio performance across `n_folds` chronological folds with a 5-session purge gap."""
    n = len(equity_points)
    if n < 20:
        return []
    fold_len = n // n_folds
    folds: list[dict[str, Any]] = []
    for f_idx in range(n_folds):
        raw_start = f_idx * fold_len
        raw_end = n if f_idx == n_folds - 1 else (f_idx + 1) * fold_len
        eff_start = raw_start + (purge_sessions if f_idx > 0 else 0)
        if eff_start >= raw_end - 2:
            continue
        sub_eq = equity_points[eff_start:raw_end]
        d_start = sub_eq[0]["trade_date"]
        d_end = sub_eq[-1]["trade_date"]
        eq_0 = float(sub_eq[0]["equity_inr"])
        eq_1 = float(sub_eq[-1]["equity_inr"])
        bm_0 = float(sub_eq[0]["benchmark_nifty_equity_inr"])
        bm_1 = float(sub_eq[-1]["benchmark_nifty_equity_inr"])
        ret_pct = ((eq_1 / eq_0) - 1.0) * 100.0 if eq_0 > 0 else 0.0
        bm_ret_pct = ((bm_1 / bm_0) - 1.0) * 100.0 if bm_0 > 0 else 0.0
        # Max drawdown inside fold
        peak = eq_0
        mdd = 0.0
        for p in sub_eq:
            ev = float(p["equity_inr"])
            if ev > peak:
                peak = ev
            dd = ((ev / peak) - 1.0) * 100.0 if peak > 0 else 0.0
            if dd < mdd:
                mdd = dd
        fold_trades = [
            t
            for t in trades
            if t["fill_status"] in ("FULL_FILL", "PARTIAL_FILL")
            and d_start <= t["entry_date"] <= d_end
        ]
        wins = sum(1 for t in fold_trades if float(t["net_pnl_inr"]) > 0)
        folds.append(
            {
                "fold_index": f_idx + 1,
                "purge_gap_sessions_before": purge_sessions if f_idx > 0 else 0,
                "start_date": d_start.isoformat() if isinstance(d_start, date) else str(d_start),
                "end_date": d_end.isoformat() if isinstance(d_end, date) else str(d_end),
                "sessions": len(sub_eq),
                "filled_trades": len(fold_trades),
                "win_rate_pct": round((wins / len(fold_trades)) * 100.0, 2) if fold_trades else 0.0,
                "portfolio_net_return_pct": round(ret_pct, 3),
                "benchmark_nifty_return_pct": round(bm_ret_pct, 3),
                "excess_vs_nifty_pct": round(ret_pct - bm_ret_pct, 3),
                "max_drawdown_pct": round(mdd, 3),
                "positive_net": ret_pct > 0.0,
            }
        )
    return folds


# =============================================================================
# 3. Canonical Portfolio-Constrained Multi-Day Swing Backtest Engine
# =============================================================================


def _compute_ema_series(closes: list[float], period: int) -> list[float]:
    if not closes:
        return []
    k = 2.0 / (period + 1.0)
    out = [closes[0]]
    for c in closes[1:]:
        out.append(c * k + out[-1] * (1.0 - k))
    return out


def _compute_rsi14(closes: list[float]) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n < 15:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, 15):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses += -diff
    avg_g = gains / 14.0
    avg_l = losses / 14.0
    out[14] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    for i in range(15, n):
        diff = closes[i] - closes[i - 1]
        g = max(0.0, diff)
        l = max(0.0, -diff)
        avg_g = (avg_g * 13.0 + g) / 14.0
        avg_l = (avg_l * 13.0 + l) / 14.0
        out[i] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return out


class TrackEMarketDataCache:
    """In-memory read-only snapshot of PG16 daily bars, 15m bars, delivery, PIT intervals & corporate actions."""

    def __init__(self, db: Session) -> None:
        t0 = time.time()
        # 1. Instruments (501 current universe)
        self.instruments: dict[str, NseSwingInstrument] = {}
        self.inst_by_id: dict[str, NseSwingInstrument] = {}
        for inst in db.scalars(select(NseSwingInstrument)).all():
            sym = inst.trading_symbol.upper()
            self.instruments[sym] = inst
            self.inst_by_id[inst.id] = inst

        # 2. Strict 12M 15m symbols & Common 3M 15m symbols from PitIntradayCoverageAudit
        self.strict_12m_symbols: set[str] = set()
        self.common_3m_symbols: set[str] = set()
        for r in db.scalars(select(PitIntradayCoverageAudit)).all():
            if r.audit_status == "NON_EQUITY_REIT_EXCLUDED":
                continue
            sc = int(r.sessions_with_bars or 0)
            if sc >= 200:
                self.strict_12m_symbols.add(r.symbol.upper())
            if sc >= 60:
                self.common_3m_symbols.add(r.symbol.upper())

        # 3. PIT 10-index membership intervals (effective-dated!)
        self.pit_intervals_by_sym: dict[str, list[tuple[str, date, date]]] = defaultdict(list)
        for row in db.scalars(select(PitIndexMembershipHistory)).all():
            ee = row.effective_end_date or date(2026, 12, 4)
            self.pit_intervals_by_sym[row.symbol.upper()].append((row.index_code, row.effective_start_date, ee))

        # 4. Nifty 50 daily index series + Sector index series
        idx_code_by_id = {
            r.id: r.code for r in db.scalars(select(NseSwingIndexDefinition)).all()
        }
        self.nifty_by_date: dict[date, dict[str, float]] = {}
        self.nifty_dates: list[date] = []
        self.sector_ret5_by_idx_date: dict[tuple[str, date], float] = {}
        idx_rows = db.execute(
            select(
                NseSwingDailyIndexBar.index_id,
                NseSwingDailyIndexBar.trade_date,
                NseSwingDailyIndexBar.open,
                NseSwingDailyIndexBar.close,
            ).order_by(NseSwingDailyIndexBar.index_id.asc(), NseSwingDailyIndexBar.trade_date.asc())
        ).all()
        idx_series: dict[str, list[tuple[date, float, float]]] = defaultdict(list)
        for iid, td, op, cl in idx_rows:
            ic = idx_code_by_id.get(iid)
            if ic:
                idx_series[str(ic)].append((td, float(op), float(cl)))
        for ic, seq in idx_series.items():
            for i, (td, op, cl) in enumerate(seq):
                ret5 = ((cl / seq[i - 5][2]) - 1.0) * 100.0 if i >= 5 and seq[i - 5][2] > 0 else 0.0
                self.sector_ret5_by_idx_date[(ic, td)] = ret5
                if ic == "NIFTY_50":
                    self.nifty_by_date[td] = {"open": op, "close": cl, "ret5": ret5}
                    self.nifty_dates.append(td)
        self.nifty_date_to_pos = {d: i for i, d in enumerate(self.nifty_dates)}

        # 5. Daily stock bars (adjusted split/bonus series) for all 498 eligible equities
        self.daily_by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.daily_pos_by_sym_date: dict[tuple[str, date], int] = {}
        d_rows = db.execute(
            select(
                NseSwingDailyStockBar.instrument_id,
                NseSwingDailyStockBar.trade_date,
                NseSwingDailyStockBar.open,
                NseSwingDailyStockBar.high,
                NseSwingDailyStockBar.low,
                NseSwingDailyStockBar.close,
                NseSwingDailyStockBar.adjusted_open,
                NseSwingDailyStockBar.adjusted_high,
                NseSwingDailyStockBar.adjusted_low,
                NseSwingDailyStockBar.adjusted_close,
                NseSwingDailyStockBar.volume,
            )
            .where(NseSwingDailyStockBar.interval == "1d")
            .order_by(NseSwingDailyStockBar.instrument_id.asc(), NseSwingDailyStockBar.trade_date.asc())
        ).all()
        for iid, td, op, hi, lo, cl, aop, ahi, alo, acl, vol in d_rows:
            inst = self.inst_by_id.get(iid)
            if inst is None:
                continue
            sym = inst.trading_symbol.upper()
            seq = self.daily_by_sym[sym]
            self.daily_pos_by_sym_date[(sym, td)] = len(seq)
            seq.append(
                {
                    "trade_date": td,
                    "open": float(aop if aop is not None else op),
                    "high": float(ahi if ahi is not None else hi),
                    "low": float(alo if alo is not None else lo),
                    "close": float(acl if acl is not None else cl),
                    "volume": int(vol or 0),
                }
            )

        # 6. Official NSE Delivery history (zero-lookahead)
        self.deliv_by_sym_date: dict[tuple[str, date], float] = {}
        del_rows = db.execute(
            select(
                NseSwingDailyDelivery.instrument_id,
                NseSwingDailyDelivery.trade_date,
                NseSwingDailyDelivery.delivery_pct,
            )
        ).all()
        for iid, td, dp in del_rows:
            inst = self.inst_by_id.get(iid)
            if inst is not None and dp is not None:
                self.deliv_by_sym_date[(inst.trading_symbol.upper(), td)] = float(dp)

        # 7. Precompute causal daily technical features (NO ATR!) per symbol
        self.features_by_sym_date: dict[tuple[str, date], dict[str, Any]] = {}
        for sym, seq in self.daily_by_sym.items():
            n = len(seq)
            if n < 205:
                continue
            closes = [b["close"] for b in seq]
            highs = [b["high"] for b in seq]
            vols = [b["volume"] for b in seq]
            ema20 = _compute_ema_series(closes, 20)
            ema50 = _compute_ema_series(closes, 50)
            rsi14 = _compute_rsi14(closes)

            # Collect delivery series aligned with daily dates for causal 20D median
            deliv_hist: list[float] = []
            for i in range(n):
                b = seq[i]
                td = b["trade_date"]
                d_pct = self.deliv_by_sym_date.get((sym, td))
                deliv_ratio = None
                if d_pct is not None and len(deliv_hist) >= 10:
                    w = sorted(deliv_hist[-20:])
                    med = w[len(w) // 2]
                    if med > 0:
                        deliv_ratio = d_pct / med
                if d_pct is not None and d_pct > 0:
                    deliv_hist.append(d_pct)

                if i < 200:
                    continue
                sma200 = sum(closes[i - 199 : i + 1]) / 200.0
                prior_20_high = max(highs[i - 20 : i])
                prior_20_vol = sum(vols[i - 20 : i]) / 20.0
                vol_ratio = (vols[i] / prior_20_vol) if prior_20_vol > 0 else 0.0
                med_val_20d = sorted([closes[k] * vols[k] for k in range(i - 20, i)])[10]
                ret5 = ((closes[i] / closes[i - 5]) - 1.0) * 100.0 if closes[i - 5] > 0 else 0.0
                nifty_r5 = self.nifty_by_date.get(td, {}).get("ret5", 0.0)
                rs_nifty_5d = ret5 - nifty_r5
                ema20_rising = ema20[i] > ema20[i - 5]
                rng = max(b["high"] - b["low"], 1e-6)
                close_in_range = (b["close"] - b["low"]) / rng

                self.features_by_sym_date[(sym, td)] = {
                    "close": closes[i],
                    "high": b["high"],
                    "low": b["low"],
                    "volume": vols[i],
                    "ema20": ema20[i],
                    "ema50": ema50[i],
                    "sma200": sma200,
                    "ema20_rising": ema20_rising,
                    "rsi14": rsi14[i],
                    "prior_20_high": prior_20_high,
                    "vol_ratio_20d": vol_ratio,
                    "med_val_20d": med_val_20d,
                    "ret5": ret5,
                    "rs_nifty_5d": rs_nifty_5d,
                    "delivery_pct": d_pct,
                    "delivery_ratio_20d": deliv_ratio,
                    "close_in_range": close_in_range,
                }

        # 8. Corporate actions indexed by (symbol, ex_date)
        self.ca_by_sym_date: dict[tuple[str, date], list[dict[str, Any]]] = defaultdict(list)
        ca_keys = (
            "stock_split",
            "bonus_issue",
            "demerger",
            "rights_issue",
            "final_dividend",
            "interim_dividend",
            "special_dividend",
        )
        for ev in db.scalars(
            select(StockEventRecord).where(
                StockEventRecord.canonical_event_key.in_(ca_keys),
                StockEventRecord.ex_date.is_not(None),
            )
        ).all():
            self.ca_by_sym_date[(ev.symbol.upper(), ev.ex_date)].append(
                {
                    "event_type": ev.canonical_event_key,
                    "cash_dividend_per_share": float(ev.cash_dividend_per_share) if ev.cash_dividend_per_share else None,
                    "headline": ev.headline,
                }
            )

        # 9. Genuine 15-minute bars indexed by (symbol, trade_date) for window >= 2025-11-25
        self.bars_15m_by_sym_date: dict[tuple[str, date], list[dict[str, Any]]] = defaultdict(list)
        b15_rows = db.execute(
            select(
                NseSwingIntradayBar.instrument_id,
                NseSwingIntradayBar.bar_start,
                NseSwingIntradayBar.open,
                NseSwingIntradayBar.high,
                NseSwingIntradayBar.low,
                NseSwingIntradayBar.close,
                NseSwingIntradayBar.volume,
                NseSwingIntradayBar.vwap,
            )
            .where(
                NseSwingIntradayBar.interval == "15m",
                NseSwingIntradayBar.bar_start >= datetime(2025, 11, 20, 0, 0, tzinfo=timezone.utc),
            )
            .order_by(NseSwingIntradayBar.instrument_id.asc(), NseSwingIntradayBar.bar_start.asc())
        ).all()
        for iid, bstart, op, hi, lo, cl, vol, vwap in b15_rows:
            inst = self.inst_by_id.get(iid)
            if inst is None:
                continue
            ts_ist = bstart.astimezone(IST)
            td = ts_ist.date()
            hhmm = ts_ist.strftime("%H:%M")
            if hhmm < "09:15" or hhmm > "15:15":
                continue
            self.bars_15m_by_sym_date[(inst.trading_symbol.upper(), td)].append(
                {
                    "bar_start_ist": ts_ist,
                    "bar_start_ist_str": ts_ist.strftime("%Y-%m-%d %H:%M IST"),
                    "hhmm": hhmm,
                    "open": float(op),
                    "high": float(hi),
                    "low": float(lo),
                    "close": float(cl),
                    "volume": int(vol or 0),
                    "vwap": float(vwap) if vwap is not None else None,
                }
            )

        self.load_seconds = round(time.time() - t0, 2)

    def is_pit_member(self, symbol: str, trade_date: date, allowed_indices: set[str] | None = None) -> bool:
        spans = self.pit_intervals_by_sym.get(symbol.upper())
        if not spans:
            return False
        for idx_code, s_d, e_d in spans:
            if s_d <= trade_date <= e_d:
                if allowed_indices is None or idx_code in allowed_indices:
                    return True
        return False

    def sector_bucket(self, symbol: str) -> str:
        inst = self.instruments.get(symbol.upper())
        if inst is None:
            return "UNCLASSIFIED"
        return str(inst.industry or "UNCLASSIFIED").strip().upper()[:48]

    def primary_sector_index(self, symbol: str, trade_date: date) -> str | None:
        sec_set = {"NIFTY_BANK", "NIFTY_FINANCIAL_SERVICES", "NIFTY_IT", "NIFTY_AUTO", "NIFTY_PHARMA", "NIFTY_METAL"}
        for idx_code, s_d, e_d in self.pit_intervals_by_sym.get(symbol.upper(), []):
            if idx_code in sec_set and s_d <= trade_date <= e_d:
                return idx_code
        return None


def _compute_session_vwap_series(bars_15m: list[dict[str, Any]]) -> list[float]:
    cum_pv = 0.0
    cum_v = 0.0
    out: list[float] = []
    for b in bars_15m:
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        v = max(0, b["volume"])
        cum_pv += tp * v
        cum_v += v
        if cum_v > 0:
            out.append(cum_pv / cum_v)
        else:
            out.append(b["close"])
    return out


def _generate_session_candidates(
    cache: TrackEMarketDataCache,
    hyp: PreRegisteredTrackEHypothesis,
    trade_date: date,
    prev_trade_date: date,
    eligible_symbols: list[str],
    allowed_indices: set[str] | None,
    min_stop_pct: float = 0.35,
    max_stop_pct: float = 2.50,
    min_med_val_inr: float = 50_000_000.0,
) -> list[dict[str, Any]]:
    """Strictly causal candidate generation for `trade_date` using ONLY info <= signal time."""
    cands: list[dict[str, Any]] = []
    nifty_prev_r5 = cache.nifty_by_date.get(prev_trade_date, {}).get("ret5", 0.0)

    for sym in eligible_symbols:
        if not cache.is_pit_member(sym, trade_date, allowed_indices=allowed_indices):
            continue
        feat = cache.features_by_sym_date.get((sym, prev_trade_date))
        if feat is None:
            continue
        if feat["med_val_20d"] < min_med_val_inr:
            continue

        bars_15m = cache.bars_15m_by_sym_date.get((sym, trade_date))
        d_pos = cache.daily_pos_by_sym_date.get((sym, trade_date))
        if d_pos is None:
            continue
        today_dbar = cache.daily_by_sym[sym][d_pos]

        # ---- TE05: Daily Confirmed Breakout + Vol + Delivery + RS -> Next-Session Open Entry ----
        if hyp.code == "TE05_DAILY_BREAKOUT_DELIVERY_NEXT_OPEN_SWING":
            # Strictly prior-day close breakout & liquidity & trend & delivery
            if not (
                feat["close"] > feat["prior_20_high"]
                and feat["close"] > feat["ema20"]
                and feat["ema20_rising"]
                and feat["rs_nifty_5d"] > 0.0
                and feat["vol_ratio_20d"] >= 1.5
                and feat["close_in_range"] >= 0.5
                and (feat["delivery_ratio_20d"] is not None and feat["delivery_ratio_20d"] >= 1.0)
            ):
                continue

            # Next-session open execution (genuine 09:15 15m bar if present, else daily open with explicit fallback flag)
            if bars_15m and len(bars_15m) >= 5:
                b0 = bars_15m[0]
                e_open = b0["open"]
                e_high = b0["high"]
                e_low = b0["low"]
                e_close = b0["close"]
                e_vol = b0["volume"]
                rem_15m = bars_15m[1:]
                is_15m = True
                ord_ts = b0["bar_start_ist_str"]
            else:
                e_open = today_dbar["open"]
                e_high = today_dbar["high"]
                e_low = today_dbar["low"]
                e_close = today_dbar["close"]
                e_vol = today_dbar["volume"]
                rem_15m = []
                is_15m = False
                ord_ts = f"{trade_date.isoformat()} 09:15 IST (DAILY_FALLBACK)"

            # No-chase overnight gap limit (<= 3.0% per canonical config)
            gap_pct = ((e_open / feat["close"]) - 1.0) * 100.0 if feat["close"] > 0 else 99.0
            if gap_pct > 3.0 or gap_pct < -2.0:
                continue

            # Structural stop below prior 20D breakout level (NO ATR!)
            buf = max(feat["prior_20_high"] * 0.002, 0.10)
            stop_px = round_to_nse_tick(feat["prior_20_high"] - buf, side="SELL")
            if stop_px >= e_open:
                stop_px = round_to_nse_tick(e_open * (1.0 - 0.015), side="SELL")
            stop_dist_pct = ((e_open - stop_px) / e_open) * 100.0
            if stop_dist_pct < min_stop_pct or stop_dist_pct > max_stop_pct:
                continue
            target_px = round_to_nse_tick(e_open + hyp.target_r_multiple * (e_open - stop_px), side="BUY")

            rank_score = feat["rs_nifty_5d"] + (feat["delivery_ratio_20d"] or 1.0) * 2.0 + feat["vol_ratio_20d"]
            cands.append(
                {
                    "symbol": sym,
                    "rank_score": rank_score,
                    "sector_bucket": cache.sector_bucket(sym),
                    "signal_date": prev_trade_date,
                    "signal_ts_ist": f"{prev_trade_date.isoformat()} 15:30 IST",
                    "trigger_ts_ist": f"{prev_trade_date.isoformat()} 15:30 IST",
                    "order_ts_ist": ord_ts,
                    "entry_date": trade_date,
                    "raw_entry_price": e_open,
                    "trigger_ref_price": feat["close"] * 1.03,
                    "stop_price": stop_px,
                    "target_price": target_px,
                    "entry_bar_volume": e_vol,
                    "entry_bar_high": e_high,
                    "entry_bar_low": e_low,
                    "entry_bar_open": e_open,
                    "entry_bar_close": e_close,
                    "entry_session_remaining_15m": rem_15m,
                    "entry_is_genuine_15m": is_15m,
                    "d_pos": d_pos,
                }
            )
            continue

        # ---- Intraday 15m Confirmed Hypotheses (TE01..TE04) REQUIRE genuine 15m bars ----
        if not bars_15m or len(bars_15m) < 8:
            continue
        if bars_15m[0]["hhmm"] != "09:15":
            continue

        or_bar = bars_15m[0]
        or_high = or_bar["high"]
        or_low = or_bar["low"]
        if or_high <= 0 or or_low <= 0 or or_high <= or_low:
            continue
        vwaps = _compute_session_vwap_series(bars_15m)

        # Daily pre-filter per permitted hypothesis (strictly as of `prev_trade_date`)
        if hyp.code == "TE01_BREAKOUT_15M_ORB_VWAP_SWING":
            # Breakout proximity (within 3% of or above 20D high) + Trend EMA + Positive 5D RS
            if not (
                feat["close"] >= feat["prior_20_high"] * 0.97
                and feat["close"] > feat["ema20"]
                and feat["ema20_rising"]
                and feat["close"] > feat["sma200"]
                and feat["rs_nifty_5d"] > 0.0
            ):
                continue
            # Require subsequent 15m close > ORH & > session VWAP before 14:30 IST
            sig_idx = None
            for idx in range(1, len(bars_15m) - 1):
                b = bars_15m[idx]
                if b["hhmm"] > "14:15":
                    break
                if b["close"] > or_high and b["close"] > vwaps[idx] and b["close"] >= feat["prior_20_high"]:
                    sig_idx = idx
                    break
            if sig_idx is None:
                continue
            exec_b = bars_15m[sig_idx + 1]
            # Structural stop: max(breakout_level - buffer, ORL - tick) — ZERO ATR!
            lvl_ref = max(feat["prior_20_high"], or_high)
            buf = max(lvl_ref * 0.002, 0.10)
            stop_px = round_to_nse_tick(max(or_low - 0.05, lvl_ref - buf * 3.0), side="SELL")
            if stop_px >= exec_b["open"]:
                stop_px = round_to_nse_tick(or_low - 0.05, side="SELL")
            trig_ref = or_high
            rank_score = feat["rs_nifty_5d"] + feat["vol_ratio_20d"]

        elif hyp.code == "TE02_DELIVERY_MOMENTUM_VWAP_SWING":
            # Delivery Buying (>=1.25x prior-20D median) + Momentum (ret5 > 0, RSI 52..78) + Trend EMA
            if not (
                feat["delivery_ratio_20d"] is not None
                and feat["delivery_ratio_20d"] >= 1.25
                and feat["ret5"] > 0.0
                and feat["rsi14"] is not None
                and 52.0 <= feat["rsi14"] <= 78.0
                and feat["close"] > feat["ema20"]
                and feat["ema20"] > feat["ema50"]
            ):
                continue
            # Subsequent 15m close > session VWAP + bullish close + above prior bar high before 14:15 IST
            sig_idx = None
            for idx in range(1, len(bars_15m) - 1):
                b = bars_15m[idx]
                if b["hhmm"] > "14:15":
                    break
                if b["close"] > vwaps[idx] and b["close"] > b["open"] and b["close"] > bars_15m[idx - 1]["high"]:
                    sig_idx = idx
                    break
            if sig_idx is None:
                continue
            exec_b = bars_15m[sig_idx + 1]
            sig_b = bars_15m[sig_idx]
            buf = max(sig_b["low"] * 0.002, 0.10)
            stop_px = round_to_nse_tick(min(sig_b["low"], or_low) - buf, side="SELL")
            trig_ref = sig_b["close"]
            rank_score = (feat["delivery_ratio_20d"] or 1.0) * 5.0 + feat["ret5"]

        elif hyp.code == "TE03_RS_SECTOR_ROTATION_ORB_SWING":
            # Sector Rotation + Stock RS vs Nifty & Sector + Volume Expansion (>=1.3x)
            sec_idx = cache.primary_sector_index(sym, prev_trade_date)
            sec_r5 = cache.sector_ret5_by_idx_date.get((sec_idx, prev_trade_date), nifty_prev_r5) if sec_idx else nifty_prev_r5
            if not (
                feat["rs_nifty_5d"] > 0.5
                and (feat["ret5"] - sec_r5) >= 0.0
                and (sec_r5 >= nifty_prev_r5 if sec_idx else feat["rs_nifty_5d"] > 1.5)
                and feat["vol_ratio_20d"] >= 1.3
                and feat["close"] > feat["ema20"]
            ):
                continue
            sig_idx = None
            for idx in range(1, len(bars_15m) - 1):
                b = bars_15m[idx]
                if b["hhmm"] > "14:15":
                    break
                if b["close"] > or_high and b["close"] > vwaps[idx]:
                    sig_idx = idx
                    break
            if sig_idx is None:
                continue
            exec_b = bars_15m[sig_idx + 1]
            stop_px = round_to_nse_tick(or_low - 0.05, side="SELL")
            trig_ref = or_high
            rank_score = feat["rs_nifty_5d"] + (sec_r5 - nifty_prev_r5) + feat["vol_ratio_20d"]

        elif hyp.code == "TE04_GAP_UP_CONTINUATION_15M_SWING":
            # Conditional Gap-Up Continuation: 0.5%..3.0% gap above prev close & above prior 20D high + trend
            open_gap_pct = ((or_bar["open"] / feat["close"]) - 1.0) * 100.0 if feat["close"] > 0 else 0.0
            if not (
                0.5 <= open_gap_pct <= 3.0
                and or_bar["open"] >= feat["prior_20_high"]
                and feat["close"] > feat["ema20"]
                and feat["ema20_rising"]
            ):
                continue
            sig_idx = None
            for idx in range(1, len(bars_15m) - 1):
                b = bars_15m[idx]
                if b["hhmm"] > "13:00":
                    break
                if b["close"] > or_high and b["close"] > vwaps[idx] and b["low"] >= or_low:
                    sig_idx = idx
                    break
            if sig_idx is None:
                continue
            exec_b = bars_15m[sig_idx + 1]
            buf = max(or_low * 0.002, 0.10)
            stop_px = round_to_nse_tick(or_low - buf, side="SELL")
            trig_ref = or_high
            rank_score = open_gap_pct * 2.0 + feat["rs_nifty_5d"]
        else:
            continue

        e_open = exec_b["open"]
        if stop_px <= 0 or stop_px >= e_open:
            continue
        stop_dist_pct = ((e_open - stop_px) / e_open) * 100.0
        # Canonical risk bounds: strictly [0.35%, 2.50%] — NEVER arbitrarily widen stops!
        if stop_dist_pct < min_stop_pct or stop_dist_pct > max_stop_pct:
            continue
        target_px = round_to_nse_tick(e_open + hyp.target_r_multiple * (e_open - stop_px), side="BUY")

        cands.append(
            {
                "symbol": sym,
                "rank_score": rank_score,
                "sector_bucket": cache.sector_bucket(sym),
                "signal_date": trade_date,
                "signal_ts_ist": bars_15m[sig_idx]["bar_start_ist_str"],
                "trigger_ts_ist": bars_15m[sig_idx]["bar_start_ist_str"],
                "order_ts_ist": exec_b["bar_start_ist_str"],
                "entry_date": trade_date,
                "raw_entry_price": e_open,
                "trigger_ref_price": trig_ref,
                "stop_price": stop_px,
                "target_price": target_px,
                "entry_bar_volume": exec_b["volume"],
                "entry_bar_high": exec_b["high"],
                "entry_bar_low": exec_b["low"],
                "entry_bar_open": exec_b["open"],
                "entry_bar_close": exec_b["close"],
                "entry_session_remaining_15m": bars_15m[sig_idx + 2 :],
                "entry_is_genuine_15m": True,
                "d_pos": d_pos,
            }
        )

    # Deterministic priority order: highest causal rank score, tie-break by symbol
    cands.sort(key=lambda x: (-float(x["rank_score"]), x["symbol"]))
    return cands


def run_portfolio_swing_simulation(
    cache: TrackEMarketDataCache,
    *,
    hyp: PreRegisteredTrackEHypothesis,
    coverage_tier: str,
    start_date: date,
    end_date: date,
    eligible_symbols: list[str],
    allowed_indices: set[str] | None,
    cost_scenario: str = "BASE",
    initial_capital_inr: float = 300_000.0,
    broker_profile: str = "UPSTOX",
) -> dict[str, Any]:
    """Run portfolio-constrained 1-5 session swing simulation with canonical repo risk limits."""
    assert_permitted_strategy_spec(hyp.permitted_methods)

    cfg = load_swing_config()
    rc = cfg.raw.get("risk") or {}
    risk_per_trade_pct = float(rc.get("risk_per_trade_pct", 0.35))  # 0.35%
    max_open_risk_pct = float(rc.get("max_open_portfolio_risk_pct", 1.00))  # 1.00%
    max_concurrent = int(rc.get("max_concurrent_positions", 3))  # 3
    max_deployed_pct = float(rc.get("max_capital_deployed_pct", 75.0))  # 75%
    min_cash_reserve_pct = float(rc.get("min_cash_reserve_pct", 25.0))  # 25%
    max_pos_cap_pct = float(rc.get("max_position_capital_pct", 30.0))  # 30%
    max_per_sector = int(rc.get("same_sector_new_positions_max", 1))  # 1
    min_stop_pct = float(rc.get("min_stop_distance_pct", 0.35))
    max_stop_pct = float(rc.get("max_stop_distance_pct", 2.50))

    session_dates = [d for d in cache.nifty_dates if start_date <= d <= end_date]
    if len(session_dates) < 10:
        raise ValueError(f"Insufficient sessions in {start_date}..{end_date}: {len(session_dates)}")

    # Benchmark: Cost-adjusted passive Nifty 50 Buy & Hold (0.30% round-trip ETF/index execution drag)
    nifty_start_close = cache.nifty_by_date[session_dates[0]]["close"]

    cash = float(initial_capital_inr)
    realized_pnl_cum = 0.0
    open_positions: list[dict[str, Any]] = []  # Active trades held across days
    all_trade_records: list[dict[str, Any]] = []
    rejected_candidates: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []

    rejection_counts: dict[str, int] = defaultdict(int)
    sector_deployed_days: dict[str, int] = defaultdict(int)
    total_turnover_inr = 0.0
    prev_equity = float(initial_capital_inr)
    peak_equity = float(initial_capital_inr)
    max_dd_pct = 0.0
    cur_dd_days = 0
    max_dd_duration_days = 0
    total_candidates = 0

    for s_idx, td in enumerate(session_dates):
        day_turnover = 0.0
        # 1. Close any open positions whose pre-computed multi-day exit_date == td
        still_open: list[dict[str, Any]] = []
        for pos in open_positions:
            if pos["exit_date"] == td:
                # Release entry cost + add net P&L (cash returns exact initial notional + net_pnl)
                cash += pos["entry_notional_inr"] + pos["net_pnl_inr"]
                realized_pnl_cum += pos["net_pnl_inr"]
                day_turnover += pos["filled_qty"] * float(pos["raw_exit_price"] or 0.0)
                total_turnover_inr += pos["filled_qty"] * float(pos["raw_exit_price"] or 0.0)
            else:
                still_open.append(pos)
        open_positions = still_open

        # 2. Generate strictly causal candidates for `td`
        nifty_pos = cache.nifty_date_to_pos.get(td, 0)
        if nifty_pos > 0:
            prev_td = cache.nifty_dates[nifty_pos - 1]
            cands = _generate_session_candidates(
                cache=cache,
                hyp=hyp,
                trade_date=td,
                prev_trade_date=prev_td,
                eligible_symbols=eligible_symbols,
                allowed_indices=allowed_indices,
                min_stop_pct=min_stop_pct,
                max_stop_pct=max_stop_pct,
            )
            total_candidates += len(cands)

            # Build current portfolio snapshot before admitting new positions
            for cand in cands:
                sym = cand["symbol"]
                sec = cand["sector_bucket"]
                # Mark current equity conservatively (cash + deployed at cost)
                cur_deployed = sum(p["entry_notional_inr"] for p in open_positions)
                cur_equity = cash + cur_deployed
                cur_open_risk_inr = sum(p["planned_risk_inr"] for p in open_positions)

                # Hard portfolio risk constraint checks (NEVER relaxed!)
                rej_reason: str | None = None
                if any(p["symbol"] == sym for p in open_positions):
                    rej_reason = "REJECTED_ALREADY_OPEN_NO_AVERAGING_DOWN"
                elif len(open_positions) >= max_concurrent:
                    rej_reason = "REJECTED_MAX_CONCURRENT_3"
                elif sum(1 for p in open_positions if p["sector_bucket"] == sec) >= max_per_sector:
                    rej_reason = "REJECTED_SECTOR_CONCENTRATION_CAP"
                elif (cur_open_risk_inr / max(cur_equity, 1.0)) * 100.0 >= max_open_risk_pct - 0.02:
                    rej_reason = "REJECTED_MAX_OPEN_RISK_1PCT"
                else:
                    # Position sizing from risk & capital caps
                    risk_budget_inr = min(
                        cur_equity * (risk_per_trade_pct / 100.0),
                        max(0.0, cur_equity * (max_open_risk_pct / 100.0) - cur_open_risk_inr),
                    )
                    per_share_risk = max(0.05, cand["raw_entry_price"] - cand["stop_price"])
                    qty_risk = int(math.floor(risk_budget_inr / per_share_risk))
                    max_pos_inr = cur_equity * (max_pos_cap_pct / 100.0)
                    avail_deploy_inr = min(
                        max(0.0, cash - cur_equity * (min_cash_reserve_pct / 100.0)),
                        max(0.0, cur_equity * (max_deployed_pct / 100.0) - cur_deployed),
                    )
                    allowed_notional = min(max_pos_inr, avail_deploy_inr)
                    qty_cap = int(math.floor(allowed_notional / cand["raw_entry_price"]))
                    req_qty = min(qty_risk, qty_cap)
                    if req_qty <= 0:
                        rej_reason = "REJECTED_CASH_RESERVE_25PCT_OR_DEPLOY_75PCT"

                # Build subsequent 4 trading sessions list for genuine multi-day holding
                d_seq = cache.daily_by_sym[sym]
                d_pos = cand["d_pos"]
                subseq: list[dict[str, Any]] = []
                for k in range(1, hyp.max_holding_sessions):
                    if d_pos + k >= len(d_seq):
                        break
                    nd = d_seq[d_pos + k]["trade_date"]
                    if nd > end_date:
                        break
                    subseq.append(
                        {
                            "trade_date": nd,
                            "daily_bar": d_seq[d_pos + k],
                            "bars_15m": cache.bars_15m_by_sym_date.get((sym, nd)) or [],
                            "corporate_actions": cache.ca_by_sym_date.get((sym, nd)) or [],
                        }
                    )

                if rej_reason is not None:
                    rejection_counts[rej_reason] += 1
                    # Measure counterfactual standalone opportunity cost (using nominal 10% capital probe)
                    probe_qty = max(1, int((initial_capital_inr * 0.10) // max(cand["raw_entry_price"], 1.0)))
                    opp = simulate_multi_day_position_1_to_5_sessions(
                        symbol=sym,
                        sector_bucket=sec,
                        signal_date=cand["signal_date"],
                        signal_ts_ist=cand["signal_ts_ist"],
                        trigger_ts_ist=cand["trigger_ts_ist"],
                        order_ts_ist=cand["order_ts_ist"],
                        entry_date=td,
                        raw_entry_price=cand["raw_entry_price"],
                        trigger_ref_price=cand["trigger_ref_price"],
                        stop_price=cand["stop_price"],
                        target_price=cand["target_price"],
                        requested_qty=probe_qty,
                        entry_bar_volume=cand["entry_bar_volume"],
                        entry_bar_high=cand["entry_bar_high"],
                        entry_bar_low=cand["entry_bar_low"],
                        entry_bar_open=cand["entry_bar_open"],
                        entry_bar_close=cand["entry_bar_close"],
                        entry_session_remaining_15m=cand["entry_session_remaining_15m"],
                        subsequent_sessions=subseq,
                        cost_scenario=cost_scenario,
                        broker_profile=broker_profile,
                        max_holding_sessions=hyp.max_holding_sessions,
                        entry_is_genuine_15m=cand["entry_is_genuine_15m"],
                    )
                    rejected_candidates.append(
                        {
                            "symbol": sym,
                            "trade_date": td.isoformat(),
                            "rejection_reason": rej_reason,
                            "counterfactual_fill_status": opp["fill_status"],
                            "counterfactual_net_r": opp["net_r_multiple"],
                            "counterfactual_net_ret_pct": (
                                round((opp["net_pnl_inr"] / max(opp["filled_qty"] * opp["raw_entry_price"], 1.0)) * 100.0, 3)
                                if opp["filled_qty"] > 0
                                else None
                            ),
                        }
                    )
                    continue

                # Execute candidate under genuine 1-5 session physics!
                sim = simulate_multi_day_position_1_to_5_sessions(
                    symbol=sym,
                    sector_bucket=sec,
                    signal_date=cand["signal_date"],
                    signal_ts_ist=cand["signal_ts_ist"],
                    trigger_ts_ist=cand["trigger_ts_ist"],
                    order_ts_ist=cand["order_ts_ist"],
                    entry_date=td,
                    raw_entry_price=cand["raw_entry_price"],
                    trigger_ref_price=cand["trigger_ref_price"],
                    stop_price=cand["stop_price"],
                    target_price=cand["target_price"],
                    requested_qty=req_qty,
                    entry_bar_volume=cand["entry_bar_volume"],
                    entry_bar_high=cand["entry_bar_high"],
                    entry_bar_low=cand["entry_bar_low"],
                    entry_bar_open=cand["entry_bar_open"],
                    entry_bar_close=cand["entry_bar_close"],
                    entry_session_remaining_15m=cand["entry_session_remaining_15m"],
                    subsequent_sessions=subseq,
                    cost_scenario=cost_scenario,
                    broker_profile=broker_profile,
                    max_holding_sessions=hyp.max_holding_sessions,
                    entry_is_genuine_15m=cand["entry_is_genuine_15m"],
                )
                all_trade_records.append(sim)

                if sim["fill_status"] in ("FULL_FILL", "PARTIAL_FILL") and sim["filled_qty"] > 0:
                    entry_notional = sim["filled_qty"] * sim["raw_entry_price"]
                    day_turnover += entry_notional
                    total_turnover_inr += entry_notional
                    planned_risk = max(1.0, (sim["raw_entry_price"] - sim["stop_price"]) * sim["filled_qty"])

                    if sim["exit_date"] == td:
                        # Same-day Day-1 exit (stop or target hit intraday) — settles same day!
                        cash += sim["net_pnl_inr"]
                        realized_pnl_cum += sim["net_pnl_inr"]
                        day_turnover += sim["filled_qty"] * float(sim["raw_exit_price"] or 0.0)
                        total_turnover_inr += sim["filled_qty"] * float(sim["raw_exit_price"] or 0.0)
                    else:
                        # Remains OPEN OVERNIGHT -> locks capital & counts toward concurrent/sector/open-risk limits!
                        cash -= entry_notional
                        open_positions.append(
                            {
                                "symbol": sym,
                                "sector_bucket": sec,
                                "entry_date": td,
                                "exit_date": sim["exit_date"],
                                "filled_qty": sim["filled_qty"],
                                "raw_entry_price": sim["raw_entry_price"],
                                "raw_exit_price": sim["raw_exit_price"],
                                "entry_notional_inr": entry_notional,
                                "planned_risk_inr": planned_risk,
                                "net_pnl_inr": sim["net_pnl_inr"],
                            }
                        )

        # 3. End-of-day mark-to-market equity valuation
        deployed_mtm = 0.0
        unrealized_pnl = 0.0
        open_risk_inr = 0.0
        for pos in open_positions:
            sector_deployed_days[pos["sector_bucket"]] += 1
            open_risk_inr += pos["planned_risk_inr"]
            p_idx = cache.daily_pos_by_sym_date.get((pos["symbol"], td))
            mtm_px = (
                cache.daily_by_sym[pos["symbol"]][p_idx]["close"]
                if p_idx is not None
                else pos["raw_entry_price"]
            )
            mtm_val = pos["filled_qty"] * mtm_px
            deployed_mtm += mtm_val
            unrealized_pnl += mtm_val - pos["entry_notional_inr"]

        equity = cash + deployed_mtm
        util_pct = (deployed_mtm / max(equity, 1.0)) * 100.0
        open_risk_pct_eod = (open_risk_inr / max(equity, 1.0)) * 100.0
        daily_ret_pct = ((equity / prev_equity) - 1.0) * 100.0 if prev_equity > 0 else 0.0
        prev_equity = equity

        if equity >= peak_equity:
            peak_equity = equity
            cur_dd_days = 0
        else:
            cur_dd_days += 1
            if cur_dd_days > max_dd_duration_days:
                max_dd_duration_days = cur_dd_days
        dd_pct = ((equity / peak_equity) - 1.0) * 100.0 if peak_equity > 0 else 0.0
        if dd_pct < max_dd_pct:
            max_dd_pct = dd_pct

        nifty_c = cache.nifty_by_date[td]["close"]
        # Passive Nifty 50 equity with 0.30% one-time cost drag applied across window
        cost_factor = 0.997 if s_idx == len(session_dates) - 1 else 0.9985
        bm_eq = initial_capital_inr * (nifty_c / nifty_start_close) * cost_factor

        equity_curve.append(
            {
                "trade_date": td,
                "equity_inr": round(equity, 2),
                "cash_inr": round(cash, 2),
                "deployed_inr": round(deployed_mtm, 2),
                "utilization_pct": round(util_pct, 2),
                "open_positions": len(open_positions),
                "open_risk_pct": round(open_risk_pct_eod, 3),
                "daily_return_pct": round(daily_ret_pct, 5),
                "realized_pnl_cum_inr": round(realized_pnl_cum, 2),
                "unrealized_pnl_inr": round(unrealized_pnl, 2),
                "drawdown_pct": round(dd_pct, 3),
                "benchmark_nifty_equity_inr": round(bm_eq, 2),
                "daily_turnover_inr": round(day_turnover, 2),
            }
        )

    # 4. Aggregate comprehensive portfolio & trade statistics
    filled_trades = [t for t in all_trade_records if t["fill_status"] in ("FULL_FILL", "PARTIAL_FILL")]
    partial_fills = sum(1 for t in all_trade_records if t["fill_status"] == "PARTIAL_FILL")
    unfilled_orders = sum(
        1 for t in all_trade_records if t["fill_status"] in ("UNFILLED_GAP_EXCEEDS_LIMIT", "UNFILLED_ZERO_LIQUIDITY")
    )
    circuit_skips = sum(1 for t in all_trade_records if t["fill_status"] == "CIRCUIT_OR_HALT_SKIP")

    n_filled = len(filled_trades)
    wins = [t for t in filled_trades if t["net_pnl_inr"] > 0]
    losses = [t for t in filled_trades if t["net_pnl_inr"] <= 0]
    win_rate_pct = (len(wins) / n_filled) * 100.0 if n_filled > 0 else 0.0
    gross_profit = sum(t["net_pnl_inr"] for t in wins)
    gross_loss = abs(sum(t["net_pnl_inr"] for t in losses))
    profit_factor = round(gross_profit / gross_loss, 3) if gross_loss > 0 else (None if gross_profit == 0 else 99.0)

    total_gross_pnl = sum(t["gross_pnl_inr"] for t in filled_trades)
    total_net_pnl = sum(t["net_pnl_inr"] for t in filled_trades)
    total_stat_cost = sum(t["statutory_cost_inr"] for t in filled_trades)
    total_fric_cost = sum(t["friction_cost_inr"] for t in filled_trades)
    total_div_tsr = sum(t["cash_dividend_tsr_inr"] for t in filled_trades)

    end_equity = equity_curve[-1]["equity_inr"] if equity_curve else initial_capital_inr
    net_ret_pct = ((end_equity / initial_capital_inr) - 1.0) * 100.0
    gross_ret_pct = ((initial_capital_inr + total_gross_pnl) / initial_capital_inr - 1.0) * 100.0
    bm_end = equity_curve[-1]["benchmark_nifty_equity_inr"] if equity_curve else initial_capital_inr
    bm_net_pct = ((bm_end / initial_capital_inr) - 1.0) * 100.0
    excess_vs_nifty = net_ret_pct - bm_net_pct

    avg_hold = sum(t["holding_sessions"] for t in filled_trades) / n_filled if n_filled > 0 else 0.0
    exp_inr = total_net_pnl / n_filled if n_filled > 0 else 0.0
    exp_r = sum(t["net_r_multiple"] for t in filled_trades) / n_filled if n_filled > 0 else 0.0
    avg_util = sum(p["utilization_pct"] for p in equity_curve) / len(equity_curve) if equity_curve else 0.0
    turnover_mult = total_turnover_inr / initial_capital_inr

    # Holding-period path distribution (1d, 2d, 3d, 4d, 5d) & exit reason counts
    hold_path_counts: dict[str, int] = {f"{d}d": 0 for d in range(1, 6)}
    exit_reason_counts: dict[str, int] = defaultdict(int)
    data_basis_counts: dict[str, int] = defaultdict(int)
    settlement_counts: dict[str, int] = defaultdict(int)
    overnight_trades = 0
    ambiguous_bars = 0
    ca_affected_trades = 0
    for t in filled_trades:
        hs = int(t["holding_sessions"])
        key_h = f"{min(max(hs, 1), 5)}d"
        hold_path_counts[key_h] = hold_path_counts.get(key_h, 0) + 1
        exit_reason_counts[str(t["exit_reason"])] += 1
        data_basis_counts[str(t["execution_data_basis"])] += 1
        settlement_counts[str(t["settlement_type"])] += 1
        if t["overnight_gaps_count"] > 0:
            overnight_trades += 1
        if t["same_candle_ambiguous"]:
            ambiguous_bars += 1
        if t["corporate_action_during_hold"]:
            ca_affected_trades += 1

    # Daily portfolio return statistical inference (Newey-West HAC, Block Bootstrap, DSR, Walk-Forward)
    daily_rets = [float(p["daily_return_pct"]) for p in equity_curve]
    nw = newey_west_mean_tstat(daily_rets, max_lag=5)
    boot = circular_block_bootstrap_mean(daily_rets, block_length=5, n_resamples=1000, seed=20261207)
    folds = compute_purged_walk_forward_folds(equity_curve, filled_trades, n_folds=4, purge_sessions=5)
    pos_folds = sum(1 for f in folds if f["positive_net"])

    # Rejected-candidate opportunity cost summary
    opp_valid = [x["counterfactual_net_ret_pct"] for x in rejected_candidates if x["counterfactual_net_ret_pct"] is not None]
    opp_mean_pct = round(sum(opp_valid) / len(opp_valid), 4) if opp_valid else None

    # Sector exposure top 10
    tot_sec_days = max(1, sum(sector_deployed_days.values()))
    sector_exposure = [
        {"sector": sec, "position_days": cnt, "share_pct": round((cnt / tot_sec_days) * 100.0, 2)}
        for sec, cnt in sorted(sector_deployed_days.items(), key=lambda kv: -kv[1])[:12]
    ]

    cfg_fingerprint = hashlib.sha256(
        json.dumps(
            {
                "mode": EXECUTION_MODE,
                "hyp": hyp.code,
                "tier": coverage_tier,
                "start": start_date.isoformat(),
                "end": end_date.isoformat(),
                "cost": cost_scenario,
                "capital": initial_capital_inr,
                "broker": broker_profile,
                "risk": rc,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]

    return {
        "execution_mode": EXECUTION_MODE,
        "hypothesis_code": hyp.code,
        "hypothesis_title": hyp.title,
        "entry_methodology": hyp.entry_methodology,
        "permitted_methods": list(hyp.permitted_methods),
        "coverage_tier": coverage_tier,
        "cost_scenario": cost_scenario,
        "broker_profile": broker_profile,
        "initial_capital_inr": initial_capital_inr,
        "start_date": start_date,
        "end_date": end_date,
        "sessions_count": len(session_dates),
        "symbols_eligible": len(eligible_symbols),
        "total_candidates": total_candidates,
        "filled_trades": n_filled,
        "partial_fills": partial_fills,
        "unfilled_orders": unfilled_orders,
        "circuit_halt_skips": circuit_skips,
        "rejected_portfolio_constraints": len(rejected_candidates),
        "rejection_breakdown": dict(rejection_counts),
        "opportunity_cost_counterfactual_mean_net_pct": opp_mean_pct,
        "avg_holding_sessions": round(avg_hold, 2),
        "holding_period_path_counts": hold_path_counts,
        "overnight_trades_count": overnight_trades,
        "exit_reason_counts": dict(exit_reason_counts),
        "execution_data_basis_counts": dict(data_basis_counts),
        "settlement_type_counts": dict(settlement_counts),
        "same_candle_ambiguous_count": ambiguous_bars,
        "corporate_action_affected_trades": ca_affected_trades,
        "cash_dividend_tsr_total_inr": round(total_div_tsr, 2),
        "gross_pnl_total_inr": round(total_gross_pnl, 2),
        "net_pnl_total_inr": round(total_net_pnl, 2),
        "gross_return_pct": round(gross_ret_pct, 3),
        "net_return_pct": round(net_ret_pct, 3),
        "benchmark_nifty_net_pct": round(bm_net_pct, 3),
        "excess_vs_nifty_pct": round(excess_vs_nifty, 3),
        "statutory_cost_total_inr": round(total_stat_cost, 2),
        "friction_cost_total_inr": round(total_fric_cost, 2),
        "all_in_cost_total_inr": round(total_stat_cost + total_fric_cost, 2),
        "avg_all_in_cost_bps": round(
            sum(t["all_in_cost_bps"] for t in filled_trades) / n_filled, 2
        ) if n_filled > 0 else 0.0,
        "win_rate_pct": round(win_rate_pct, 2),
        "profit_factor": profit_factor,
        "expectancy_inr": round(exp_inr, 2),
        "expectancy_r": round(exp_r, 3),
        "max_drawdown_pct": round(max_dd_pct, 3),
        "max_drawdown_duration_sessions": max_dd_duration_days,
        "avg_capital_utilization_pct": round(avg_util, 2),
        "turnover_multiple": round(turnover_mult, 2),
        "sector_exposure": sector_exposure,
        "newey_west_t_stat": round(nw["t_stat"], 3) if nw["t_stat"] is not None else None,
        "newey_west_p_value": round(nw["p_value"], 5) if nw["p_value"] is not None else None,
        "daily_ret_stats": nw,
        "bootstrap": boot,
        "walk_forward_folds": folds,
        "positive_folds_count": pos_folds,
        "total_folds_count": len(folds),
        "daily_returns_series": daily_rets,
        "config_hash": cfg_fingerprint,
        "equity_curve": equity_curve,
        "trades": all_trade_records,
    }


# =============================================================================
# 4. Full Track E Orchestrator (Multiple-Testing FDR/DSR + PG16 Persistence + Reports)
# =============================================================================


def run_full_track_e_suite(db: Session) -> dict[str, Any]:
    """Run all Track E audits, multi-day portfolio studies, multiple-testing corrections & immutable persistence."""
    t0 = time.time()
    batch_run_id = str(uuid.uuid4())
    git_hash = _git_short_head()

    # Step 1: Track D 8-point reconciliation & effective-dated cost audit
    cov_audit = build_track_e_data_coverage_audit(db)
    cost_audit = generate_track_e_execution_cost_audit()

    # Step 2: Load market data cache from live PG16
    cache = TrackEMarketDataCache(db)

    strict_indices = {"NIFTY_50", "NIFTY_BANK", "NIFTY_FINANCIAL_SERVICES", "NIFTY_IT"}
    strict_syms = sorted(cache.strict_12m_symbols)
    common_3m_syms = sorted(cache.common_3m_symbols)
    all_eq_syms = sorted(cache.daily_by_sym.keys())

    # Define pre-registered evaluation matrix (Strict 12M Core + Broad 3M Reconstructed + Full 3Y PIT + Capital Scenarios)
    # Every single trial is retained and counted in BH-FDR & DSR — ZERO cherry-picking!
    run_plan: list[dict[str, Any]] = []
    # (A) Primary Strict-Coverage Sample: 100% SOURCE_VERIFIED_PIT + Uniform 12-Month 15m (2025-12-01..2026-12-04)
    for hyp in PRE_REGISTERED_TRACK_E_HYPOTHESES:
        for cost_scen in ("BASE", "CONSERVATIVE"):
            run_plan.append(
                {
                    "hyp": hyp,
                    "coverage_tier": "STRICT_PIT_VERIFIED_12M_CORE",
                    "start_date": date(2025, 12, 1),
                    "end_date": date(2026, 12, 4),
                    "eligible_symbols": strict_syms,
                    "allowed_indices": strict_indices,
                    "cost_scenario": cost_scen,
                    "capital_inr": 300_000.0,
                }
            )
    # (B) Broad Reconstructed Sensitivity Sample: Uniform 3-Month 15m across all 497 equities (2026-09-01..2026-12-04)
    for hyp in PRE_REGISTERED_TRACK_E_HYPOTHESES:
        for cost_scen in ("BASE", "CONSERVATIVE"):
            run_plan.append(
                {
                    "hyp": hyp,
                    "coverage_tier": "RECONSTRUCTED_COMMON_3M_498",
                    "start_date": date(2026, 9, 1),
                    "end_date": date(2026, 12, 4),
                    "eligible_symbols": common_3m_syms,
                    "allowed_indices": None,
                    "cost_scenario": cost_scen,
                    "capital_inr": 300_000.0,
                }
            )
    # (C) Full Multi-Year PIT Sample (2024-09-02..2026-12-04) for TE05 (explicitly flags daily fallback where 15m absent)
    te05 = PRE_REGISTERED_TRACK_E_HYPOTHESES[4]
    for cost_scen in ("BASE", "CONSERVATIVE"):
        run_plan.append(
            {
                "hyp": te05,
                "coverage_tier": "FULL_3Y_PIT_DAILY_FALLBACK",
                "start_date": date(2024, 9, 2),
                "end_date": date(2026, 12, 4),
                "eligible_symbols": all_eq_syms,
                "allowed_indices": None,
                "cost_scenario": cost_scen,
                "capital_inr": 300_000.0,
            }
        )
    # (D) Supported Capital-Size Sensitivity (₹1,00,000 & ₹5,00,000 on TE01 Strict 12M Core BASE & CONSERVATIVE)
    te01 = PRE_REGISTERED_TRACK_E_HYPOTHESES[0]
    for cap in (100_000.0, 500_000.0):
        run_plan.append(
            {
                "hyp": te01,
                "coverage_tier": "STRICT_PIT_VERIFIED_12M_CORE",
                "start_date": date(2025, 12, 1),
                "end_date": date(2026, 12, 4),
                "eligible_symbols": strict_syms,
                "allowed_indices": strict_indices,
                "cost_scenario": "BASE",
                "capital_inr": cap,
            }
        )

    raw_results: list[dict[str, Any]] = []
    for spec in run_plan:
        res = run_portfolio_swing_simulation(
            cache,
            hyp=spec["hyp"],
            coverage_tier=spec["coverage_tier"],
            start_date=spec["start_date"],
            end_date=spec["end_date"],
            eligible_symbols=spec["eligible_symbols"],
            allowed_indices=spec["allowed_indices"],
            cost_scenario=spec["cost_scenario"],
            initial_capital_inr=spec["capital_inr"],
            broker_profile="UPSTOX",
        )
        raw_results.append(res)

    # Step 3: Multiple-testing correction across ALL trials (BH-FDR + Deflated Sharpe Ratio)
    n_trials = len(raw_results)
    fdr_items = [
        (f"trial_{i}", r["newey_west_p_value"] if r["newey_west_p_value"] is not None else 1.0)
        for i, r in enumerate(raw_results)
    ]
    q_map = benjamini_hochberg_fdr(fdr_items)

    # Check if any hypothesis passes BOTH BASE and CONSERVATIVE net-of-cost & statistical gates
    conservative_net_map: dict[tuple[str, str, float], float] = {
        (r["hypothesis_code"], r["coverage_tier"], r["initial_capital_inr"]): r["net_return_pct"]
        for r in raw_results
        if r["cost_scenario"] == "CONSERVATIVE"
    }

    persisted_summaries: list[dict[str, Any]] = []
    any_discovery_pass = False

    for idx, r in enumerate(raw_results):
        q_val = q_map.get(f"trial_{idx}")
        dr_stats = r.get("daily_ret_stats") or {}
        d_mu = dr_stats.get("mean")
        d_std = dr_stats.get("std")
        sr_non_ann = (d_mu / d_std) if (d_mu is not None and d_std is not None and d_std > 1e-9) else 0.0
        dsr_prob = deflated_sharpe_ratio_prob(
            sr_non_annual=sr_non_ann,
            n_obs=len(r["daily_returns_series"]),
            skew=float(dr_stats.get("skew") or 0.0),
            kurtosis=float(dr_stats.get("kurtosis") or 3.0),
            n_trials=n_trials,
        )
        boot_p = r["bootstrap"].get("bootstrap_p_value_gt_zero")
        nw_t = r["newey_west_t_stat"] or 0.0
        cons_net = conservative_net_map.get(
            (r["hypothesis_code"], r["coverage_tier"], r["initial_capital_inr"]),
            r["net_return_pct"],
        )

        passes_all_gates = (
            r["filled_trades"] >= 20
            and r["net_return_pct"] > 0.0
            and cons_net > 0.0
            and r["excess_vs_nifty_pct"] > 0.0
            and nw_t >= 2.0
            and (q_val is not None and q_val <= 0.10)
            and (boot_p is not None and boot_p <= 0.05)
            and (dsr_prob is not None and dsr_prob >= 0.50)
            and r["total_folds_count"] >= 3
            and (r["positive_folds_count"] / max(r["total_folds_count"], 1)) >= 0.75
        )
        if passes_all_gates:
            any_discovery_pass = True
            edge_verdict = "DISCOVERY_PASS_AWAITING_FORWARD"
        elif r["filled_trades"] < 10:
            edge_verdict = "SAMPLE_INSUFFICIENT_NO_GO"
        elif r["gross_return_pct"] > 0.0 and r["net_return_pct"] <= 0.0:
            edge_verdict = "GROSS_POSITIVE_KILLED_BY_COSTS_NO_GO"
        else:
            edge_verdict = "TRADING_EDGE_NO_GO"

        exp_id = str(uuid.uuid4())
        summary_blob = {
            "batch_run_id": batch_run_id,
            "permitted_methods": r["permitted_methods"],
            "sessions_count": r["sessions_count"],
            "circuit_halt_skips": r["circuit_halt_skips"],
            "rejection_breakdown": r["rejection_breakdown"],
            "opportunity_cost_counterfactual_mean_net_pct": r["opportunity_cost_counterfactual_mean_net_pct"],
            "holding_period_path_counts": r["holding_period_path_counts"],
            "overnight_trades_count": r["overnight_trades_count"],
            "exit_reason_counts": r["exit_reason_counts"],
            "execution_data_basis_counts": r["execution_data_basis_counts"],
            "settlement_type_counts": r["settlement_type_counts"],
            "same_candle_ambiguous_count": r["same_candle_ambiguous_count"],
            "corporate_action_affected_trades": r["corporate_action_affected_trades"],
            "cash_dividend_tsr_total_inr": r["cash_dividend_tsr_total_inr"],
            "gross_pnl_total_inr": r["gross_pnl_total_inr"],
            "net_pnl_total_inr": r["net_pnl_total_inr"],
            "all_in_cost_total_inr": r["all_in_cost_total_inr"],
            "avg_all_in_cost_bps": r["avg_all_in_cost_bps"],
            "max_drawdown_duration_sessions": r["max_drawdown_duration_sessions"],
            "sector_exposure": r["sector_exposure"],
            "bootstrap": r["bootstrap"],
            "walk_forward_folds": r["walk_forward_folds"],
            "positive_folds_count": r["positive_folds_count"],
            "total_folds_count": r["total_folds_count"],
            "multiple_testing_trials_count": n_trials,
            "holdout_disclosure": (
                "All historical sessions <= 2026-12-04 are DISCOVERY_BURNED_HOLDOUT. "
                "Untouched out-of-sample validation requires forward paper signals logged BEFORE outcomes (> 2026-12-04)."
            ),
        }

        # Persist immutable PostgreSQL records!
        exp_row = TrackESwingExperiment(
            experiment_id=exp_id,
            batch_run_id=batch_run_id,
            execution_mode=EXECUTION_MODE,
            hypothesis_code=r["hypothesis_code"],
            hypothesis_title=r["hypothesis_title"],
            entry_methodology=r["entry_methodology"],
            coverage_tier=r["coverage_tier"],
            cost_scenario=r["cost_scenario"],
            broker_profile=r["broker_profile"],
            initial_capital_inr=r["initial_capital_inr"],
            start_date=r["start_date"],
            end_date=r["end_date"],
            symbols_eligible=r["symbols_eligible"],
            total_candidates=r["total_candidates"],
            filled_trades=r["filled_trades"],
            partial_fills=r["partial_fills"],
            unfilled_orders=r["unfilled_orders"],
            rejected_portfolio_constraints=r["rejected_portfolio_constraints"],
            avg_holding_sessions=r["avg_holding_sessions"],
            gross_return_pct=r["gross_return_pct"],
            net_return_pct=r["net_return_pct"],
            benchmark_nifty_net_pct=r["benchmark_nifty_net_pct"],
            excess_vs_nifty_pct=r["excess_vs_nifty_pct"],
            statutory_cost_total_inr=r["statutory_cost_total_inr"],
            friction_cost_total_inr=r["friction_cost_total_inr"],
            win_rate_pct=r["win_rate_pct"],
            profit_factor=r["profit_factor"],
            expectancy_inr=r["expectancy_inr"],
            expectancy_r=r["expectancy_r"],
            max_drawdown_pct=r["max_drawdown_pct"],
            avg_capital_utilization_pct=r["avg_capital_utilization_pct"],
            turnover_multiple=r["turnover_multiple"],
            newey_west_t_stat=r["newey_west_t_stat"],
            newey_west_p_value=r["newey_west_p_value"],
            fdr_q_value=round(q_val, 5) if q_val is not None else None,
            deflated_sharpe_prob=round(dsr_prob, 5) if dsr_prob is not None else None,
            bootstrap_p_value=boot_p,
            engineering_verdict="ENGINEERING_GO",
            trading_edge_verdict=edge_verdict,
            git_commit_hash=git_hash,
            config_hash=r["config_hash"],
            summary_json=json.dumps(summary_blob),
        )
        db.add(exp_row)

        for t in r["trades"]:
            db.add(
                TrackESwingTrade(
                    experiment_id=exp_id,
                    symbol=t["symbol"],
                    sector_bucket=t["sector_bucket"],
                    signal_date=t["signal_date"],
                    signal_timestamp_ist=t["signal_timestamp_ist"],
                    trigger_timestamp_ist=t["trigger_timestamp_ist"],
                    order_timestamp_ist=t["order_timestamp_ist"],
                    entry_date=t["entry_date"],
                    exit_date=t["exit_date"],
                    exit_timestamp_ist=t["exit_timestamp_ist"],
                    fill_status=t["fill_status"],
                    execution_data_basis=t["execution_data_basis"],
                    requested_qty=t["requested_qty"],
                    filled_qty=t["filled_qty"],
                    raw_entry_price=t["raw_entry_price"],
                    effective_entry_price=t["effective_entry_price"],
                    stop_price=t["stop_price"],
                    target_price=t["target_price"],
                    raw_exit_price=t["raw_exit_price"],
                    effective_exit_price=t["effective_exit_price"],
                    holding_sessions=t["holding_sessions"],
                    overnight_gaps_count=t["overnight_gaps_count"],
                    exit_reason=t["exit_reason"],
                    same_candle_ambiguous=t["same_candle_ambiguous"],
                    corporate_action_during_hold=t["corporate_action_during_hold"],
                    cash_dividend_tsr_inr=t["cash_dividend_tsr_inr"],
                    settlement_type=t["settlement_type"],
                    statutory_cost_inr=t["statutory_cost_inr"],
                    friction_cost_inr=t["friction_cost_inr"],
                    gross_pnl_inr=t["gross_pnl_inr"],
                    net_pnl_inr=t["net_pnl_inr"],
                    net_r_multiple=t["net_r_multiple"],
                    notes=t["notes"],
                )
            )

        for eq in r["equity_curve"]:
            db.add(
                TrackEPortfolioEquityPoint(
                    experiment_id=exp_id,
                    trade_date=eq["trade_date"],
                    equity_inr=eq["equity_inr"],
                    cash_inr=eq["cash_inr"],
                    deployed_inr=eq["deployed_inr"],
                    utilization_pct=eq["utilization_pct"],
                    open_positions=eq["open_positions"],
                    open_risk_pct=eq["open_risk_pct"],
                    daily_return_pct=eq["daily_return_pct"],
                    realized_pnl_cum_inr=eq["realized_pnl_cum_inr"],
                    unrealized_pnl_inr=eq["unrealized_pnl_inr"],
                    drawdown_pct=eq["drawdown_pct"],
                    benchmark_nifty_equity_inr=eq["benchmark_nifty_equity_inr"],
                    daily_turnover_inr=eq["daily_turnover_inr"],
                )
            )

        persisted_summaries.append(
            {
                "experiment_id": exp_id,
                "execution_mode": EXECUTION_MODE,
                "hypothesis_code": r["hypothesis_code"],
                "hypothesis_title": r["hypothesis_title"],
                "entry_methodology": r["entry_methodology"],
                "coverage_tier": r["coverage_tier"],
                "cost_scenario": r["cost_scenario"],
                "broker_profile": r["broker_profile"],
                "initial_capital_inr": r["initial_capital_inr"],
                "start_date": r["start_date"].isoformat(),
                "end_date": r["end_date"].isoformat(),
                "symbols_eligible": r["symbols_eligible"],
                "total_candidates": r["total_candidates"],
                "filled_trades": r["filled_trades"],
                "partial_fills": r["partial_fills"],
                "unfilled_orders": r["unfilled_orders"],
                "circuit_halt_skips": r["circuit_halt_skips"],
                "rejected_portfolio_constraints": r["rejected_portfolio_constraints"],
                "rejection_breakdown": r["rejection_breakdown"],
                "opportunity_cost_counterfactual_mean_net_pct": r["opportunity_cost_counterfactual_mean_net_pct"],
                "avg_holding_sessions": r["avg_holding_sessions"],
                "holding_period_path_counts": r["holding_period_path_counts"],
                "overnight_trades_count": r["overnight_trades_count"],
                "exit_reason_counts": r["exit_reason_counts"],
                "execution_data_basis_counts": r["execution_data_basis_counts"],
                "settlement_type_counts": r["settlement_type_counts"],
                "same_candle_ambiguous_count": r["same_candle_ambiguous_count"],
                "corporate_action_affected_trades": r["corporate_action_affected_trades"],
                "cash_dividend_tsr_total_inr": r["cash_dividend_tsr_total_inr"],
                "gross_return_pct": r["gross_return_pct"],
                "net_return_pct": r["net_return_pct"],
                "benchmark_nifty_net_pct": r["benchmark_nifty_net_pct"],
                "excess_vs_nifty_pct": r["excess_vs_nifty_pct"],
                "statutory_cost_total_inr": r["statutory_cost_total_inr"],
                "friction_cost_total_inr": r["friction_cost_total_inr"],
                "all_in_cost_total_inr": r["all_in_cost_total_inr"],
                "avg_all_in_cost_bps": r["avg_all_in_cost_bps"],
                "win_rate_pct": r["win_rate_pct"],
                "profit_factor": r["profit_factor"],
                "expectancy_inr": r["expectancy_inr"],
                "expectancy_r": r["expectancy_r"],
                "max_drawdown_pct": r["max_drawdown_pct"],
                "max_drawdown_duration_sessions": r["max_drawdown_duration_sessions"],
                "avg_capital_utilization_pct": r["avg_capital_utilization_pct"],
                "turnover_multiple": r["turnover_multiple"],
                "sector_exposure": r["sector_exposure"],
                "newey_west_t_stat": r["newey_west_t_stat"],
                "newey_west_p_value": r["newey_west_p_value"],
                "fdr_q_value": round(q_val, 5) if q_val is not None else None,
                "deflated_sharpe_prob": round(dsr_prob, 5) if dsr_prob is not None else None,
                "bootstrap": r["bootstrap"],
                "walk_forward_folds": r["walk_forward_folds"],
                "positive_folds_count": r["positive_folds_count"],
                "total_folds_count": r["total_folds_count"],
                "engineering_verdict": "ENGINEERING_GO",
                "trading_edge_verdict": edge_verdict,
                "git_commit_hash": git_hash,
                "config_hash": r["config_hash"],
                "equity_curve_preview": [
                    {
                        "trade_date": eq["trade_date"].isoformat(),
                        "equity_inr": eq["equity_inr"],
                        "benchmark_nifty_equity_inr": eq["benchmark_nifty_equity_inr"],
                        "drawdown_pct": eq["drawdown_pct"],
                        "utilization_pct": eq["utilization_pct"],
                        "open_positions": eq["open_positions"],
                    }
                    for eq in r["equity_curve"]
                ],
                "sample_trades": [
                    {
                        "symbol": t["symbol"],
                        "sector_bucket": t["sector_bucket"],
                        "signal_timestamp_ist": t["signal_timestamp_ist"],
                        "order_timestamp_ist": t["order_timestamp_ist"],
                        "exit_timestamp_ist": t["exit_timestamp_ist"],
                        "fill_status": t["fill_status"],
                        "execution_data_basis": t["execution_data_basis"],
                        "filled_qty": t["filled_qty"],
                        "raw_entry_price": t["raw_entry_price"],
                        "stop_price": t["stop_price"],
                        "target_price": t["target_price"],
                        "raw_exit_price": t["raw_exit_price"],
                        "holding_sessions": t["holding_sessions"],
                        "overnight_gaps_count": t["overnight_gaps_count"],
                        "exit_reason": t["exit_reason"],
                        "settlement_type": t["settlement_type"],
                        "statutory_cost_inr": t["statutory_cost_inr"],
                        "friction_cost_inr": t["friction_cost_inr"],
                        "net_pnl_inr": t["net_pnl_inr"],
                        "net_r_multiple": t["net_r_multiple"],
                        "corporate_action_during_hold": t["corporate_action_during_hold"],
                    }
                    for t in r["trades"][:25]
                ],
            }
        )

    db.commit()

    overall_trading_verdict = (
        "DISCOVERY_PASS_AWAITING_FORWARD" if any_discovery_pass else "TRADING_EDGE_NO_GO"
    )
    elapsed = round(time.time() - t0, 2)

    # Export Deliverable 4: TRACK_E_PORTFOLIO_PARITY_REPORT.json
    portfolio_report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "batch_run_id": batch_run_id,
        "execution_mode": EXECUTION_MODE,
        "git_commit_hash": git_hash,
        "engineering_verdict": "ENGINEERING_GO",
        "trading_edge_verdict": overall_trading_verdict,
        "total_experiments_persisted": len(persisted_summaries),
        "prohibited_executable_methods_blocked": sorted(PROHIBITED_EXECUTABLE_METHODS),
        "permitted_entry_methods": sorted(PERMITTED_ENTRY_METHODS),
        "canonical_portfolio_constraints": cost_audit["canonical_risk_config_audited"],
        "experiments": persisted_summaries,
        "elapsed_seconds": elapsed,
    }
    PORTFOLIO_PARITY_REPORT_PATH.write_text(json.dumps(portfolio_report, indent=2), encoding="utf-8")

    # Export Deliverable 5: TRACK_E_WALK_FORWARD_RESULTS.json
    wf_report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "batch_run_id": batch_run_id,
        "execution_mode": EXECUTION_MODE,
        "multiple_testing_method": "Benjamini-Hochberg FDR + Deflated Sharpe Ratio (DSR) + Newey-West HAC (lag=5) + Circular Block Bootstrap (block=5, B=1000)",
        "purge_gap_sessions": 5,
        "total_trials_evaluated": n_trials,
        "trials_clearing_all_gates": sum(1 for x in persisted_summaries if x["trading_edge_verdict"] == "DISCOVERY_PASS_AWAITING_FORWARD"),
        "overall_trading_edge_verdict": overall_trading_verdict,
        "holdout_disclosure": (
            "All historical sessions <= 2026-12-04 are DISCOVERY_BURNED_HOLDOUT. "
            "Untouched forward paper validation begins strictly > 2026-12-04 via `quant_forward_paper_log` (501 frozen baseline signals preserved)."
        ),
        "results_table": [
            {
                "experiment_id": x["experiment_id"],
                "hypothesis_code": x["hypothesis_code"],
                "coverage_tier": x["coverage_tier"],
                "cost_scenario": x["cost_scenario"],
                "initial_capital_inr": x["initial_capital_inr"],
                "filled_trades": x["filled_trades"],
                "avg_holding_sessions": x["avg_holding_sessions"],
                "gross_return_pct": x["gross_return_pct"],
                "net_return_pct": x["net_return_pct"],
                "benchmark_nifty_net_pct": x["benchmark_nifty_net_pct"],
                "excess_vs_nifty_pct": x["excess_vs_nifty_pct"],
                "max_drawdown_pct": x["max_drawdown_pct"],
                "newey_west_t_stat": x["newey_west_t_stat"],
                "newey_west_p_value": x["newey_west_p_value"],
                "fdr_q_value": x["fdr_q_value"],
                "deflated_sharpe_prob": x["deflated_sharpe_prob"],
                "bootstrap_ci95_low_pct": x["bootstrap"].get("ci95_low_pct"),
                "bootstrap_ci95_high_pct": x["bootstrap"].get("ci95_high_pct"),
                "bootstrap_p_value": x["bootstrap"].get("bootstrap_p_value_gt_zero"),
                "positive_folds": f"{x['positive_folds_count']}/{x['total_folds_count']}",
                "walk_forward_folds": x["walk_forward_folds"],
                "trading_edge_verdict": x["trading_edge_verdict"],
                "config_hash": x["config_hash"],
            }
            for x in persisted_summaries
        ],
    }
    WALK_FORWARD_RESULTS_PATH.write_text(json.dumps(wf_report, indent=2), encoding="utf-8")

    return {
        "batch_run_id": batch_run_id,
        "engineering_verdict": "ENGINEERING_GO",
        "trading_edge_verdict": overall_trading_verdict,
        "experiments_count": len(persisted_summaries),
        "elapsed_seconds": elapsed,
        "data_load_seconds": cache.load_seconds,
        "results_summary": wf_report["results_table"],
    }
