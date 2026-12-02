"""Shared utilities, causal market-context builders, and deterministic I/O helpers.

Strictly READ-ONLY against PostgreSQL. Zero mutations to backend code or DB tables.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import text

from app.schemas.market import CostModel
from app.storage.database import engine

IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc

CODE_DIR = Path(__file__).resolve().parent
PACK_DIR = CODE_DIR.parent
REPO_ROOT = PACK_DIR.parent.parent
BACKEND_DIR = REPO_ROOT / "backend"

REAL_KEY = "NSE_INDEX|Nifty 50"
DEMO_KEY = "DEMO:NIFTY50"

# Exact deployment timestamp of the causal 15m ORB range_candles & MTF label fix:
# Post-fix backtests started at 2026-11-01 18:56:24 UTC (2026-11-02 00:26:24 IST).
ORB_FIX_CUTOFF_UTC = pd.Timestamp("2026-11-01T18:55:00Z")
# Cutoff separating the user's initial 400-row export (DB had 537 runs) from the
# 36 new capital-sensitivity runs (₹1L and ₹10Cr) executed 19:33:08Z - 19:36:24Z:
CAPITAL_ADDENDUM_CUTOFF_UTC = pd.Timestamp("2026-11-01T19:30:00Z")

TF_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "1d": 22500,
}

EXPECTED_BARS_PER_SESSION: dict[str, int] = {
    "3m": 125,
    "5m": 75,
    "15m": 25,
    "30m": 13,
    "1h": 7,
}

REJECTION_STAGE_MAP: dict[str, str] = {
    "RISK_BUDGET_BELOW_MINIMUM_LOT": "RISK_MINIMUM_LOT",
    "INSUFFICIENT_MARGIN_OR_CAPITAL": "RISK_MARGIN",
    "MAX_DAILY_LOSS_REACHED": "RISK_DAILY_LOSS_LIMIT",
    "MAX_CONSECUTIVE_LOSSES_REACHED": "RISK_CONSECUTIVE_LOSS_LIMIT",
    "STOP_DISTANCE_EXCEEDS_MAX": "RISK_STOP_DISTANCE_FILTER",
    "EXCEEDS_MAX_STOP_DISTANCE": "RISK_STOP_DISTANCE_FILTER",
    "STOP_DISTANCE_EXCEEDS_ATR_MULT": "RISK_STOP_DISTANCE_FILTER",
    "STOP_DISTANCE_BELOW_MIN": "RISK_STOP_DISTANCE_FILTER",
    "BELOW_MIN_STOP_DISTANCE": "RISK_STOP_DISTANCE_FILTER",
    "PAST_ENTRY_CUTOFF": "SESSION_CUTOFF_OR_DAILY_TRADE_LIMIT",
    "MAX_TRADES_PER_DAY_REACHED": "SESSION_CUTOFF_OR_DAILY_TRADE_LIMIT",
    "NO_LTF_CONFIRMATION": "LTF_CONFIRMATION_FAILURE",
    "SETUP_INVALIDATED_RETURNED_TO_RANGE": "LTF_CONFIRMATION_FAILURE",
    "RETEST_INVALIDATED_INSIDE_ORB": "STRATEGY_BREAKOUT_OR_PDH_FILTER",
    "RETEST_WINDOW_EXPIRED": "STRATEGY_BREAKOUT_OR_PDH_FILTER",
    "OVEREXTENDED_BREAKOUT": "STRATEGY_BREAKOUT_OR_PDH_FILTER",
    "INSUFFICIENT_ROOM_TO_PDH": "STRATEGY_BREAKOUT_OR_PDH_FILTER",
    "INSUFFICIENT_ROOM_TO_PDL": "STRATEGY_BREAKOUT_OR_PDH_FILTER",
    "RANGE_WIDTH_OUT_OF_BOUNDS": "STRATEGY_BREAKOUT_OR_PDH_FILTER",
    "MISSING_OPENING_RANGE_DATA": "DATA_OR_TIMEFRAME_GUARD",
    "TIMEFRAME_EXCEEDS_ORB_WINDOW": "DATA_OR_TIMEFRAME_GUARD",
}


def sql_df(query: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
    """Execute a read-only SQL query and return a DataFrame."""
    with engine.connect() as conn:
        return pd.read_sql_query(text(query), conn, params=params or {})


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def sha256_json(obj: Any, length: int = 16) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:length]


def epoch_s(series: pd.Series) -> pd.Series:
    """Convert datetime series to UTC epoch seconds reliably under Pandas 3.x (us/ns agnostic)."""
    return pd.to_datetime(series, utc=True).dt.as_unit("s").astype("int64")


def epoch_to_utc_iso(ts_arr: np.ndarray | pd.Series) -> pd.Series:
    ix = ts_arr.index if isinstance(ts_arr, pd.Series) else None
    idx = pd.to_datetime(np.asarray(ts_arr, dtype=np.int64), unit="s", utc=True)
    return pd.Series(idx.strftime("%Y-%m-%dT%H:%M:%SZ"), index=ix)


def epoch_to_ist_iso(ts_arr: np.ndarray | pd.Series) -> pd.Series:
    ix = ts_arr.index if isinstance(ts_arr, pd.Series) else None
    idx = pd.to_datetime(np.asarray(ts_arr, dtype=np.int64), unit="s", utc=True).tz_convert(IST)
    return pd.Series(idx.strftime("%Y-%m-%dT%H:%M:%S+05:30"), index=ix)


def capital_group_label(cap: float) -> str:
    if abs(cap - 100_000.0) < 1.0:
        return "1L (₹1,00,000)"
    if abs(cap - 1_000_000.0) < 1.0:
        return "10L (₹10,00,000)"
    if abs(cap - 100_000_000.0) < 1.0:
        return "10Cr (₹10,00,00,000)"
    return f"OTHER (₹{cap:,.0f})"


def compute_proforma_futures_taxes(
    entry_price: np.ndarray | pd.Series | float,
    exit_price: np.ndarray | pd.Series | float,
    quantity: np.ndarray | pd.Series | int,
    brokerage_per_order: float = 20.0,
    cost_model: CostModel | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized pro-forma NIFTY Futures statutory taxes + brokerage.

    Matches calculate_indian_trading_costs_breakdown(..., execution_model='nifty_futures'):
      - Brokerage: 2 * brokerage_per_order (₹40 flat per round-trip order pair)
      - STT: 0.0125% on sell turnover
      - Exchange turnover: 0.00325% on total turnover
      - GST: 18% on (brokerage + exchange_charges)
      - SEBI fees: 0.0001% on total turnover
      - Stamp duty: 0.003% on buy turnover
    Returns (statutory_other_charges_inr, total_futures_costs_inr).
    """
    cm = cost_model or CostModel(brokerage_per_order=brokerage_per_order)
    ep = np.asarray(entry_price, dtype=np.float64)
    xp = np.asarray(exit_price, dtype=np.float64)
    qty = np.asarray(quantity, dtype=np.float64)

    brokerage = np.round(brokerage_per_order * 2.0, 2)
    buy_to = ep * qty
    sell_to = xp * qty
    tot_to = buy_to + sell_to

    stt = np.round(sell_to * (cm.stt_pct / 100.0), 2)
    exch = np.round(tot_to * (cm.exchange_turnover_pct / 100.0), 2)
    gst = np.round((brokerage + exch) * (cm.gst_pct / 100.0), 2)
    sebi = np.round(tot_to * (cm.sebi_charges_pct / 100.0), 2)
    stamp = np.round(buy_to * (cm.stamp_duty_pct / 100.0), 2)

    other = np.round(stt + exch + gst + sebi + stamp, 2)
    total = np.round(brokerage + other, 2)
    return other, total


def load_candles_df(tf: str, instrument_key: str = REAL_KEY) -> pd.DataFrame:
    """Load cached candles for an interval sorted chronologically with IST date/time columns."""
    df = sql_df(
        """
        SELECT candle_time, open, high, low, close, volume
        FROM chart_candles
        WHERE instrument_key = :k AND interval = :i
        ORDER BY candle_time ASC
        """,
        {"k": instrument_key, "i": tf},
    )
    if df.empty:
        return df
    df["time"] = epoch_s(df["candle_time"])
    dt_ist = pd.to_datetime(df["time"], unit="s", utc=True).dt.tz_convert(IST)
    df["session_date"] = dt_ist.dt.strftime("%Y-%m-%d")
    df["tod_str"] = dt_ist.dt.strftime("%H:%M")
    df["tod_min"] = dt_ist.dt.hour * 60 + dt_ist.dt.minute
    # Causal 14-bar ATR matching strategies.calculate_atr
    h = df["high"].to_numpy(dtype=np.float64)
    l = df["low"].to_numpy(dtype=np.float64)
    c = df["close"].to_numpy(dtype=np.float64)
    tr = np.empty_like(h)
    tr[0] = h[0] - l[0]
    if len(h) > 1:
        prev_c = c[:-1]
        tr[1:] = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - prev_c), np.abs(l[1:] - prev_c)))
    atr = np.empty_like(tr)
    curr = tr[0]
    period = 14
    for i in range(len(tr)):
        if i < period:
            curr = float(np.mean(tr[: i + 1]))
        else:
            curr = (curr * (period - 1) + float(tr[i])) / period
        atr[i] = round(curr, 2)
    df["bar_atr14"] = atr

    # Causal intraday high/low BEFORE bar i (i.e. across bars 0..i-1 of the same session)
    # Used when a trade fills at bar i open so zero future bar-i high/low leaks into entry context.
    cum_high = df.groupby("session_date")["high"].cummax()
    cum_low = df.groupby("session_date")["low"].cummin()
    prev_cum_high = cum_high.groupby(df["session_date"]).shift(1)
    prev_cum_low = cum_low.groupby(df["session_date"]).shift(1)
    df["day_high_before_bar"] = prev_cum_high.fillna(df["open"])
    df["day_low_before_bar"] = prev_cum_low.fillna(df["open"])
    df["day_range_before_bar"] = np.round(df["day_high_before_bar"] - df["day_low_before_bar"], 2)
    return df


def build_causal_session_context(df_15m: pd.DataFrame) -> pd.DataFrame:
    """Build strictly causal session-level context from 15m NSE_INDEX|Nifty 50 candles.

    Every variable attached to session d is known at or before 09:30 IST on session d:
      - Prior session PDH, PDL, prev_close, prior_daily_atr14_pts/pct (from sessions <= d-1)
      - Trend regime (from sessions <= d-1 daily closes: 20d & 50d SMA)
      - Volatility regime (from prior_daily_atr14_pct using fixed domain-transparent thresholds
        AND causal expanding terciles so zero future session distribution leaks!)
      - Session open at 09:15 IST and opening gap vs prev_close (known at 09:15 IST)
      - 15m Opening Range [09:15, 09:30) ORH, ORL, OR_width_pts/pct (frozen at 09:30 IST)
    """
    g = df_15m.groupby("session_date", sort=True)
    daily = pd.DataFrame({
        "session_date": list(g.groups.keys()),
        "session_open": g["open"].first().to_numpy(),
        "session_high_eod": g["high"].max().to_numpy(),
        "session_low_eod": g["low"].min().to_numpy(),
        "session_close_eod": g["close"].last().to_numpy(),
        "bars_15m": g.size().to_numpy(),
    })

    # Strictly prior-day levels (shifted by 1 session)
    daily["prev_session_date"] = daily["session_date"].shift(1)
    daily["pdh"] = daily["session_high_eod"].shift(1)
    daily["pdl"] = daily["session_low_eod"].shift(1)
    daily["prev_close"] = daily["session_close_eod"].shift(1)
    daily["prev_day_range_pts"] = np.round(daily["pdh"] - daily["pdl"], 2)

    # Daily True Range on each completed session, then shifted by 1 so session d only sees <= d-1
    prev_c_for_tr = daily["session_close_eod"].shift(1)
    daily_tr = np.maximum(
        daily["session_high_eod"] - daily["session_low_eod"],
        np.maximum(
            (daily["session_high_eod"] - prev_c_for_tr).abs().fillna(0.0),
            (daily["session_low_eod"] - prev_c_for_tr).abs().fillna(0.0),
        ),
    )
    daily_atr14_eod = daily_tr.ewm(alpha=1.0 / 14.0, adjust=False, min_periods=1).mean()
    daily["prior_daily_atr14_pts"] = daily_atr14_eod.shift(1).round(2)
    daily["prior_daily_atr14_pct"] = (
        (daily["prior_daily_atr14_pts"] / daily["prev_close"]) * 100.0
    ).round(4)

    # Causal Trend Regime from prior daily closes (SMA20 vs SMA50 on sessions <= d-1)
    sma20_prior = daily["session_close_eod"].rolling(20, min_periods=5).mean().shift(1)
    sma50_prior = daily["session_close_eod"].rolling(50, min_periods=10).mean().shift(1)
    ret5_prior = daily["session_close_eod"].pct_change(5).shift(1) * 100.0
    daily["prior_sma20"] = sma20_prior.round(2)
    daily["prior_sma50"] = sma50_prior.round(2)
    daily["prior_5d_return_pct"] = ret5_prior.round(3)

    trend_regime = []
    for pc, s20, s50 in zip(daily["prev_close"], sma20_prior, sma50_prior):
        if pd.isna(pc) or pd.isna(s20) or pd.isna(s50):
            trend_regime.append("WARMUP")
        elif pc > s20 and s20 > s50:
            trend_regime.append("UPTREND")
        elif pc < s20 and s20 < s50:
            trend_regime.append("DOWNTREND")
        else:
            trend_regime.append("SIDEWAYS")
    daily["trend_regime"] = trend_regime

    # Causal Volatility Regime from prior_daily_atr14_pct (fixed causal cutoffs: <0.85%, 0.85%-1.15%, >1.15%)
    vol_regime = []
    for v in daily["prior_daily_atr14_pct"]:
        if pd.isna(v):
            vol_regime.append("UNKNOWN")
        elif v < 0.85:
            vol_regime.append("LOW_VOL (<0.85% ATR)")
        elif v <= 1.15:
            vol_regime.append("MID_VOL (0.85%-1.15% ATR)")
        else:
            vol_regime.append("HIGH_VOL (>1.15% ATR)")
    daily["volatility_regime"] = vol_regime

    # Causal expanding tercile (uses ONLY sessions 1..d-1)
    exp_vol_tercile = []
    vals = daily["prior_daily_atr14_pct"].to_numpy()
    for idx, v in enumerate(vals):
        hist = vals[1 : idx + 1]
        hist = hist[~np.isnan(hist)]
        if np.isnan(v) or len(hist) < 15:
            exp_vol_tercile.append("WARMUP")
        else:
            q33, q67 = np.quantile(hist, [1.0 / 3.0, 2.0 / 3.0])
            if v <= q33:
                exp_vol_tercile.append("T1_LOW_CAUSAL")
            elif v <= q67:
                exp_vol_tercile.append("T2_MID_CAUSAL")
            else:
                exp_vol_tercile.append("T3_HIGH_CAUSAL")
    daily["volatility_tercile_causal"] = exp_vol_tercile

    # Opening Gap known at 09:15 IST
    daily["opening_gap_pts"] = (daily["session_open"] - daily["prev_close"]).round(2)
    daily["opening_gap_pct"] = ((daily["opening_gap_pts"] / daily["prev_close"]) * 100.0).round(4)

    gap_bucket = []
    for gp in daily["opening_gap_pct"]:
        if pd.isna(gp):
            gap_bucket.append("FIRST_SESSION")
        elif gp < -0.50:
            gap_bucket.append("GAP_DOWN_LARGE (<-0.50%)")
        elif gp < -0.15:
            gap_bucket.append("GAP_DOWN_SMALL (-0.50% to -0.15%)")
        elif gp <= 0.15:
            gap_bucket.append("FLAT_OPEN (-0.15% to +0.15%)")
        elif gp <= 0.50:
            gap_bucket.append("GAP_UP_SMALL (+0.15% to +0.50%)")
        else:
            gap_bucket.append("GAP_UP_LARGE (>+0.50%)")
    daily["gap_bucket"] = gap_bucket

    # 15m Opening Range [09:15, 09:30) IST strictly frozen at 09:30 IST
    or_bars = df_15m[(df_15m["tod_min"] >= 9 * 60 + 15) & (df_15m["tod_min"] < 9 * 60 + 30)]
    or_agg = or_bars.groupby("session_date").agg(
        orh_15m=("high", "max"),
        orl_15m=("low", "min"),
    ).reset_index()
    daily = daily.merge(or_agg, on="session_date", how="left")
    daily["or_width_15m_pts"] = (daily["orh_15m"] - daily["orl_15m"]).round(2)
    daily["or_width_15m_pct"] = ((daily["or_width_15m_pts"] / daily["session_open"]) * 100.0).round(4)
    daily["or_width_over_prior_atr14"] = (
        daily["or_width_15m_pts"] / daily["prior_daily_atr14_pts"]
    ).round(3)

    or_bucket = []
    for w_pct in daily["or_width_15m_pct"]:
        if pd.isna(w_pct):
            or_bucket.append("MISSING_OR")
        elif w_pct < 0.25:
            or_bucket.append("Q1_NARROW (<0.25%)")
        elif w_pct < 0.40:
            or_bucket.append("Q2_MODERATE (0.25%-0.40%)")
        elif w_pct < 0.60:
            or_bucket.append("Q3_WIDE (0.40%-0.60%)")
        else:
            or_bucket.append("Q4_VERY_WIDE (>=0.60%)")
    daily["or_width_bucket"] = or_bucket

    # Drop end-of-day same-session columns so they can NEVER accidentally join onto intraday trades!
    return daily.drop(columns=["session_high_eod", "session_low_eod", "session_close_eod"])


def write_csv_and_parquet(df: pd.DataFrame, csv_path: Path, parquet_path: Path | None = None) -> None:
    """Write DataFrame deterministically to CSV and optionally Parquet (ensuring Arrow-safe types)."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv_path, index=False, encoding="utf-8")
    if parquet_path is not None:
        pq_df = df.copy()
        for col in pq_df.columns:
            if pq_df[col].dtype == "object":
                # Convert any Python date/Timestamp/mixed objects cleanly to strings (preserving None/NaN)
                non_null = pq_df[col].dropna()
                if len(non_null) > 0 and not isinstance(non_null.iloc[0], str):
                    pq_df[col] = pq_df[col].map(lambda x: None if pd.isna(x) else str(x))
                else:
                    pq_df[col] = pq_df[col].astype("string")
        pq_df.to_parquet(parquet_path, index=False)
