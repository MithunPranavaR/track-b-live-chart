"""Deterministic synthetic fixtures; none of this data represents market prices."""
from __future__ import annotations

import math
import random
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.schemas.market import CandleOut, InstrumentOut, Interval, LevelOut

IST = ZoneInfo("Asia/Kolkata")
INTERVAL_MINUTES: dict[str, int] = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "1d": 375,
}
INSTRUMENTS: dict[str, dict] = {
    "DEMO:NIFTY50": {
        "instrument_key": "DEMO:NIFTY50", "symbol": "NIFTY 50", "name": "NIFTY 50 Index (Demo)",
        "exchange": "NSE", "segment": "INDEX", "base": 25_240.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:NIFTYBANK": {
        "instrument_key": "DEMO:NIFTYBANK", "symbol": "NIFTY BANK", "name": "NIFTY BANK Index (Demo)",
        "exchange": "NSE", "segment": "INDEX", "base": 55_480.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:SENSEX": {
        "instrument_key": "DEMO:SENSEX", "symbol": "SENSEX", "name": "BSE SENSEX Index (Demo)",
        "exchange": "BSE", "segment": "INDEX", "base": 82_500.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:BANKEX": {
        "instrument_key": "DEMO:BANKEX", "symbol": "BANKEX", "name": "BSE BANKEX Index (Demo)",
        "exchange": "BSE", "segment": "INDEX", "base": 58_200.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:FINNIFTY": {
        "instrument_key": "DEMO:FINNIFTY", "symbol": "FINNIFTY", "name": "NIFTY Financial Services (Demo)",
        "exchange": "NSE", "segment": "INDEX", "base": 24_800.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:MIDCPNIFTY": {
        "instrument_key": "DEMO:MIDCPNIFTY", "symbol": "MIDCPNIFTY", "name": "NIFTY Midcap Select (Demo)",
        "exchange": "NSE", "segment": "INDEX", "base": 13_100.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:DOWJONES": {
        "instrument_key": "DEMO:DOWJONES", "symbol": "DOW JONES", "name": "Dow Jones Industrial Average (Demo)",
        "exchange": "US", "segment": "INDEX", "base": 43_800.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:SP500": {
        "instrument_key": "DEMO:SP500", "symbol": "S&P 500", "name": "S&P 500 Index (Demo)",
        "exchange": "US", "segment": "INDEX", "base": 5_900.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:NASDAQ": {
        "instrument_key": "DEMO:NASDAQ", "symbol": "NASDAQ 100", "name": "Nasdaq 100 Index (Demo)",
        "exchange": "US", "segment": "INDEX", "base": 20_800.0, "decimals": 2,
        "has_meaningful_volume": False, "volume_label": None,
    },
    "DEMO:RELIANCE": {
        "instrument_key": "DEMO:RELIANCE", "symbol": "RELIANCE", "name": "Reliance Industries (Demo)",
        "exchange": "NSE", "segment": "EQUITY", "base": 1_462.0, "decimals": 2,
        "has_meaningful_volume": True, "volume_label": "Synthetic share volume · demo only",
    },
    "DEMO:ICICIBANK": {
        "instrument_key": "DEMO:ICICIBANK", "symbol": "ICICIBANK", "name": "ICICI Bank (Demo)",
        "exchange": "NSE", "segment": "EQUITY", "base": 1_318.0, "decimals": 2,
        "has_meaningful_volume": True, "volume_label": "Synthetic share volume · demo only",
    },
    "DEMO:TCS": {
        "instrument_key": "DEMO:TCS", "symbol": "TCS", "name": "Tata Consultancy Services (Demo)",
        "exchange": "NSE", "segment": "EQUITY", "base": 4_120.0, "decimals": 2,
        "has_meaningful_volume": True, "volume_label": "Synthetic share volume · demo only",
    },
    "DEMO:ITC": {
        "instrument_key": "DEMO:ITC", "symbol": "ITC", "name": "ITC Limited (Demo)",
        "exchange": "NSE", "segment": "EQUITY", "base": 485.0, "decimals": 2,
        "has_meaningful_volume": True, "volume_label": "Synthetic share volume · demo only",
    },
    "DEMO:INFY": {
        "instrument_key": "DEMO:INFY", "symbol": "INFY", "name": "Infosys Limited (Demo)",
        "exchange": "NSE", "segment": "EQUITY", "base": 1_875.0, "decimals": 2,
        "has_meaningful_volume": True, "volume_label": "Synthetic share volume · demo only",
    },
    "DEMO:HDFCBANK": {
        "instrument_key": "DEMO:HDFCBANK", "symbol": "HDFCBANK", "name": "HDFC Bank (Demo)",
        "exchange": "NSE", "segment": "EQUITY", "base": 1_740.0, "decimals": 2,
        "has_meaningful_volume": True, "volume_label": "Synthetic share volume · demo only",
    },
    "DEMO:SBIN": {
        "instrument_key": "DEMO:SBIN", "symbol": "SBIN", "name": "State Bank of India (Demo)",
        "exchange": "NSE", "segment": "EQUITY", "base": 820.0, "decimals": 2,
        "has_meaningful_volume": True, "volume_label": "Synthetic share volume · demo only",
    },
}


def get_instrument(key: str) -> dict:
    try:
        return INSTRUMENTS[key]
    except KeyError as exc:
        raise ValueError(f"Unknown demo instrument: {key}") from exc


def list_instruments() -> list[InstrumentOut]:
    return [InstrumentOut(**{key: value for key, value in item.items() if key not in ("base", "decimals")}, demo_only=True) for item in INSTRUMENTS.values()]


DEMO_EPOCH_DATE = date(2026, 10, 1)


def _stationary_session_shift(session_date: date) -> int:
    """Deterministic stationary day offset anchored to DEMO_EPOCH_DATE."""
    return max(-120, min(120, (session_date - DEMO_EPOCH_DATE).days))


def _make_base_candles(
    instrument: dict, session_date: date, session_shift: int | None = None
) -> list[dict]:
    """Generate 375 1-minute candles for 09:15–15:29 IST on a synthetic session."""
    effective_shift = _stationary_session_shift(session_date) if session_shift is None else session_shift
    symbol_seed = sum(ord(char) for char in instrument["instrument_key"])
    day_seed = session_date.year * 10000 + session_date.month * 100 + session_date.day
    rng = random.Random(symbol_seed + day_seed + effective_shift * 191)
    base = float(instrument["base"]) * (1.0 + effective_shift * 0.0017)
    price = base * (1.0 + effective_shift * 0.0007)
    start = datetime.combine(session_date, time(9, 15), tzinfo=IST)
    candles: list[dict] = []
    trend = rng.choice((-1, 1)) * base * 0.0000009
    for index in range(375):
        # A seeded walk with a low-amplitude intraday wave: stable demo fixtures across runs.
        wave = math.sin(index / 22.0) * base * 0.000032
        drift = trend + wave + rng.gauss(0, base * 0.000085)
        open_price = price
        close_price = max(base * 0.8, open_price + drift)
        spread = max(base * 0.000035, abs(rng.gauss(0, base * 0.000045)))
        high_price = max(open_price, close_price) + spread * rng.uniform(0.35, 1.0)
        low_price = min(open_price, close_price) - spread * rng.uniform(0.35, 1.0)
        candle_start = start + timedelta(minutes=index)
        stamp = int(candle_start.astimezone(timezone.utc).timestamp())
        volume = rng.randint(12_000, 145_000) if instrument["has_meaningful_volume"] else None
        candles.append({
            "time": stamp,
            "open": round(open_price, instrument["decimals"]),
            "high": round(high_price, instrument["decimals"]),
            "low": round(low_price, instrument["decimals"]),
            "close": round(close_price, instrument["decimals"]),
            "volume": volume,
        })
        price = close_price
    return candles


def _aggregate(candles: list[dict], minutes: int) -> list[dict]:
    if minutes == 1:
        return candles
    if not candles:
        return []
    grouped: dict[int, list[dict]] = {}
    first_time = candles[0]["time"]
    for candle in candles:
        bucket = first_time + ((candle["time"] - first_time) // (minutes * 60)) * minutes * 60
        grouped.setdefault(bucket, []).append(candle)
    output = []
    for stamp, bars in sorted(grouped.items()):
        item = {
            "time": stamp,
            "open": bars[0]["open"],
            "high": max(bar["high"] for bar in bars),
            "low": min(bar["low"] for bar in bars),
            "close": bars[-1]["close"],
            "volume": sum(bar["volume"] for bar in bars) if bars[0]["volume"] is not None else None,
        }
        output.append(item)
    return output


def build_history(instrument_key: str, interval: Interval, session_date: date) -> list[dict]:
    instrument = get_instrument(instrument_key)
    base = _make_base_candles(instrument, session_date)
    return _aggregate(base, INTERVAL_MINUTES[interval])


def build_history_range(
    instrument_key: str, interval: Interval, start_date: date, end_date: date
) -> list[dict]:
    """Generate multi-session synthetic candles for range backtesting."""
    instrument = get_instrument(instrument_key)
    all_base_candles: list[dict] = []
    current = start_date
    while current <= end_date:
        if current.weekday() < 5:  # skip weekends
            day_candles = _make_base_candles(instrument, current)
            all_base_candles.extend(day_candles)
        current += timedelta(days=1)
    return _aggregate(all_base_candles, INTERVAL_MINUTES[interval])


def build_levels(instrument_key: str, session_date: date) -> tuple[list[LevelOut], str]:
    instrument = get_instrument(instrument_key)
    today = _make_base_candles(instrument, session_date)
    previous_date = session_date - timedelta(days=1)
    while previous_date.weekday() >= 5:
        previous_date -= timedelta(days=1)
    previous = _make_base_candles(instrument, previous_date)
    this_week_monday = session_date - timedelta(days=session_date.weekday())
    previous_week_monday = this_week_monday - timedelta(days=7)
    week_dates = [previous_week_monday + timedelta(days=offset) for offset in range(5)]
    week_sessions = [
        _make_base_candles(instrument, day)
        for day in week_dates
    ]
    opening_bars = [bar for bar in today if datetime.fromtimestamp(bar["time"], timezone.utc).astimezone(IST).time() < time(9, 30)]
    opening_high = max(bar["high"] for bar in opening_bars) if opening_bars else today[0]["high"]
    opening_low = min(bar["low"] for bar in opening_bars) if opening_bars else today[0]["low"]
    places = instrument["decimals"]
    levels = [
        LevelOut(id="pdh", label="PDH", price=round(max(bar["high"] for bar in previous), places), status="illustrative", basis="Synthetic prior-session high"),
        LevelOut(id="pdl", label="PDL", price=round(min(bar["low"] for bar in previous), places), status="illustrative", basis="Synthetic prior-session low"),
        LevelOut(id="prev-close", label="PREV CLOSE", price=round(previous[-1]["close"], places), status="illustrative", basis="Synthetic prior-session close"),
        LevelOut(id="pwh", label="PWH", price=round(max(bar["high"] for session in week_sessions for bar in session), places), status="illustrative", basis="Synthetic previous-week high"),
        LevelOut(id="pwl", label="PWL", price=round(min(bar["low"] for session in week_sessions for bar in session), places), status="illustrative", basis="Synthetic previous-week low"),
        LevelOut(id="orh", label="ORH", price=round(opening_high, places), status="complete", basis="Synthetic 09:15–09:30 IST opening range"),
        LevelOut(id="orl", label="ORL", price=round(opening_low, places), status="complete", basis="Synthetic 09:15–09:30 IST opening range"),
    ]
    return levels, "complete"


def get_session_previous_closes(instrument_key: str, session_date: date) -> tuple[float, float]:
    """Returns (first_session_previous_close, previous_close) for a 2-day view ending at session_date."""
    instrument = get_instrument(instrument_key)
    d1 = session_date - timedelta(days=1)
    while d1.weekday() >= 5:
        d1 -= timedelta(days=1)
    d0 = d1 - timedelta(days=1)
    while d0.weekday() >= 5:
        d0 -= timedelta(days=1)
    d0_candles = _make_base_candles(instrument, d0)
    d1_candles = _make_base_candles(instrument, d1)
    places = instrument["decimals"]
    return round(d0_candles[-1]["close"], places), round(d1_candles[-1]["close"], places)


def validate_candles(candles: list[dict]) -> None:
    last_time: int | None = None
    for candle in candles:
        prices = [candle[name] for name in ("open", "high", "low", "close")]
        if not all(math.isfinite(value) for value in prices):
            raise ValueError("OHLC values must be finite")
        if candle["high"] < max(candle["open"], candle["close"], candle["low"]):
            raise ValueError("Candle high is invalid")
        if candle["low"] > min(candle["open"], candle["close"], candle["high"]):
            raise ValueError("Candle low is invalid")
        if last_time is not None and candle["time"] <= last_time:
            raise ValueError("Candle timestamps must be unique and ascending")
        last_time = candle["time"]
