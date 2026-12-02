"""Indian Market Session, Timezone, and Calendar semantics (Asia/Kolkata)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN_TIME = time(9, 15)
MARKET_CLOSE_TIME = time(15, 30)
ORB_END_TIME = time(9, 30)
INTRADAY_SQUAREOFF_TIME = time(15, 15)

# Standard NSE official trading holidays (illustrative core calendar)
NSE_HOLIDAYS = {
    date(2026, 1, 26),  # Republic Day
    date(2026, 3, 3),   # Holi
    date(2026, 3, 20),  # Id-Ul-Fitr
    date(2026, 4, 3),   # Good Friday
    date(2026, 4, 14),  # Dr. Ambedkar Jayanti
    date(2026, 5, 1),   # Maharashtra Day
    date(2026, 8, 15),  # Independence Day
    date(2026, 10, 2),  # Mahatma Gandhi Jayanti
    date(2026, 10, 20), # Dussehra
    date(2026, 11, 8),  # Diwali Laxmi Pujan (Muhurat Trading only)
    date(2026, 11, 10), # Diwali Balipratipada
    date(2026, 11, 24), # Gurunanak Jayanti
    date(2026, 12, 25), # Christmas
}


def is_trading_day(d: date) -> bool:
    """Returns True if the date is a Monday-Friday non-holiday trading session."""
    if d.weekday() >= 5:
        return False
    if d in NSE_HOLIDAYS:
        return False
    return True


def get_trading_days(start_date: date, end_date: date) -> list[date]:
    """Return all valid trading days in [start_date, end_date] inclusive."""
    days = []
    current = start_date
    while current <= end_date:
        if is_trading_day(current):
            days.append(current)
        current += timedelta(days=1)
    return days


def get_previous_trading_day(session_date: date) -> date:
    """Find the immediately preceding completed trading day."""
    candidate = session_date - timedelta(days=1)
    while not is_trading_day(candidate):
        candidate -= timedelta(days=1)
    return candidate


def get_previous_trading_week_days(session_date: date) -> list[date]:
    """Find all trading days of the previous completed Monday-Friday week."""
    # Find Monday of current week
    this_week_monday = session_date - timedelta(days=session_date.weekday())
    prev_week_monday = this_week_monday - timedelta(days=7)
    prev_week_friday = prev_week_monday + timedelta(days=4)
    return get_trading_days(prev_week_monday, prev_week_friday)


def to_ist_datetime(epoch_seconds: int) -> datetime:
    """Convert epoch seconds to timezone-aware IST datetime."""
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).astimezone(IST)


def is_in_opening_range(dt_ist: datetime) -> bool:
    """Return True if timestamp is inside the 09:15 to 09:30 opening range window."""
    t = dt_ist.time()
    return MARKET_OPEN_TIME <= t < ORB_END_TIME


def is_session_open(now_ist: datetime | None = None) -> bool:
    """Check if the market is currently in regular session (09:15 to 15:30 IST on a trading day)."""
    now = now_ist or datetime.now(IST)
    if not is_trading_day(now.date()):
        return False
    return MARKET_OPEN_TIME <= now.time() < MARKET_CLOSE_TIME
