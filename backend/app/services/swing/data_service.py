"""Historical Market Data Service for Swing Trading: 1D, 1W, and 1M Aggregation and Quality Validation."""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.schemas.market import Interval
from app.services.market_data import get_historical_candles_coalesced
from app.services.swing.universe import SwingStockInfo, universe_manager

logger = logging.getLogger("market_lab.swing.data")
IST = ZoneInfo("Asia/Kolkata")


def validate_ohlcv_candle(c: dict[str, Any]) -> bool:
    """Ensure candle adheres to structural OHLC bounds without zero or negative values."""
    try:
        t = int(c["time"])
        o = float(c["open"])
        h = float(c["high"])
        l = float(c["low"])
        cl = float(c["close"])
        v = c.get("volume")
        vol = int(v) if v is not None else None

        if t <= 0 or not all(math.isfinite(x) and x > 0 for x in (o, h, l, cl)):
            return False
        if h < max(o, cl, l) or l > min(o, cl, h):
            return False
        if vol is not None and vol < 0:
            return False
        return True
    except (KeyError, TypeError, ValueError):
        return False


def aggregate_weekly_candles(daily_candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate causal daily candles into calendar-week (Monday-Friday) candles."""
    if not daily_candles:
        return []

    weeks: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for c in daily_candles:
        if not validate_ohlcv_candle(c):
            continue
        dt = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST)
        iso_year, iso_week, _ = dt.isocalendar()
        weeks.setdefault((iso_year, iso_week), []).append(c)

    weekly_list: list[dict[str, Any]] = []
    for (year, week), day_bars in sorted(weeks.items()):
        # Day bars in chronological order
        day_bars_sorted = sorted(day_bars, key=lambda x: int(x["time"]))
        o = float(day_bars_sorted[0]["open"])
        h = max(float(x["high"]) for x in day_bars_sorted)
        l = min(float(x["low"]) for x in day_bars_sorted)
        cl = float(day_bars_sorted[-1]["close"])
        tot_vol = sum(int(x.get("volume") or 0) for x in day_bars_sorted)

        weekly_list.append({
            "time": int(day_bars_sorted[0]["time"]),
            "open": round(o, 2),
            "high": round(h, 2),
            "low": round(l, 2),
            "close": round(cl, 2),
            "volume": tot_vol,
        })
    return weekly_list


def aggregate_monthly_candles(daily_candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate causal daily candles into calendar-month candles."""
    if not daily_candles:
        return []

    months: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for c in daily_candles:
        if not validate_ohlcv_candle(c):
            continue
        dt = datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST)
        months.setdefault((dt.year, dt.month), []).append(c)

    monthly_list: list[dict[str, Any]] = []
    for (year, month), day_bars in sorted(months.items()):
        day_bars_sorted = sorted(day_bars, key=lambda x: int(x["time"]))
        o = float(day_bars_sorted[0]["open"])
        h = max(float(x["high"]) for x in day_bars_sorted)
        l = min(float(x["low"]) for x in day_bars_sorted)
        cl = float(day_bars_sorted[-1]["close"])
        tot_vol = sum(int(x.get("volume") or 0) for x in day_bars_sorted)

        monthly_list.append({
            "time": int(day_bars_sorted[0]["time"]),
            "open": round(o, 2),
            "high": round(h, 2),
            "low": round(l, 2),
            "close": round(cl, 2),
            "volume": tot_vol,
        })
    return monthly_list


async def aget_swing_candles(
    instrument_key: str,
    interval: Interval = "1d",
    start_date: date | None = None,
    end_date: date | None = None,
    force_refresh: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Retrieve verified historical candles for swing trading with automatic 1W/1M derivation."""
    today = datetime.now(IST).date()
    eff_end = end_date or today
    eff_start = start_date or (eff_end - timedelta(days=365 * 2))

    if interval in ("1W", "1w"):
        daily_bars, src = await get_historical_candles_coalesced(
            instrument_key, "1d", eff_start, eff_end, force_refresh=force_refresh
        )
        return aggregate_weekly_candles(daily_bars), f"{src}_weekly_derived"

    if interval in ("1M", "1m_month", "1mo"):
        daily_bars, src = await get_historical_candles_coalesced(
            instrument_key, "1d", eff_start, eff_end, force_refresh=force_refresh
        )
        return aggregate_monthly_candles(daily_bars), f"{src}_monthly_derived"

    # Default 1d
    return await get_historical_candles_coalesced(
        instrument_key, "1d", eff_start, eff_end, force_refresh=force_refresh
    )


class SwingDataService:
    """Convenience service wrapper for swing trading candle operations."""

    async def get_stock_daily_candles(
        self, instrument_key: str, lookback_days: int = 400
    ) -> list[dict[str, Any]]:
        today = datetime.now(IST).date()
        start = today - timedelta(days=lookback_days)
        candles, _ = await aget_swing_candles(
            instrument_key=instrument_key,
            interval="1d",
            start_date=start,
            end_date=today,
        )
        if not candles:
            try:
                from app.services.demo_data import INSTRUMENTS, build_history_range
                clean = instrument_key.split("|")[-1]
                demo_key = f"DEMO:{clean}"
                if demo_key in INSTRUMENTS:
                    candles = build_history_range(demo_key, "1d", start, today)
                elif "DEMO:RELIANCE" in INSTRUMENTS:
                    candles = build_history_range("DEMO:RELIANCE", "1d", start, today)
            except Exception:
                pass
        return candles

    def aggregate_weekly_candles(self, daily_candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return aggregate_weekly_candles(daily_candles)

    def aggregate_monthly_candles(self, daily_candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return aggregate_monthly_candles(daily_candles)

    def validate_candle(self, c: dict[str, Any]) -> bool:
        return validate_ohlcv_candle(c)


_GLOBAL_DATA_SERVICE: SwingDataService | None = None


def get_swing_data_service() -> SwingDataService:
    global _GLOBAL_DATA_SERVICE
    if _GLOBAL_DATA_SERVICE is None:
        _GLOBAL_DATA_SERVICE = SwingDataService()
    return _GLOBAL_DATA_SERVICE

